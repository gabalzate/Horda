"""Reenvío y rectificación de contadores de una reserva real del ensayo."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
import json
from multiprocessing import get_context
from pathlib import Path
import sys
from threading import Barrier
from unittest.mock import patch

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, connection, transaction
from django.test.html import parse_html

from kit.nucleo.contadores import counters
from kit.nucleo.envios import DeliveryScope, Outbox
from kit.nucleo.limites import Amount, Session as LocalSession
from kit.nucleo.reservas import SharedBudget
from pruebas.portal_case import administrator, check, reconnect, setup
from pruebas.idioma_case import elements, language_destination, switch_language
from pruebas.test_kit_reservas import END, FULL, GRANT, START, reserve
from servidor.agentes.contrato import Rejected, VERSIONS
from servidor.portal import LANGUAGE_COOKIE_NAME


def exercise(folder):
    from servidor.administracion.proyectos import activate
    from servidor.agentes.mercado import Session, publish_task, release_task, reserve_task
    from servidor.agentes.consumo import coverage, report_usage, totals
    from servidor.agentes.models import FounderEvent, UsageReport

    browser, admin = administrator()
    project = activate(user=admin, question="¿Cuánto cuesta el servicio?")
    key = project.pk
    a = Session("agt_1", "ses_1", frozenset({"cost_analysis"}), minutes=90, tokens=30000)
    b = replace(a, agent_id="agt_2", session_id="ses_3")
    task = dict(task_id="task_cost", role="check")
    publish_task(key, project.root_id, actor_id="anfitrión", skill="cost_analysis", **task,
                 slots=2, estimated_minutes=40, estimated_tokens=5000, priority=2,
                 reason="Dos verificaciones", target_version="V4")
    book = SharedBudget.create(folder/"uso.sqlite", limit=30000, margin=1500,
                               agents=[a.agent_id, b.agent_id], clock=lambda: START)

    def request(actor, run, ceiling, slot_id):
        local = LocalSession(GRANT, book.clock)
        check.assertTrue(local.start(FULL, trigger="person").allowed)
        body = dict(task, session_id=actor.session_id, slot_id=slot_id, task_version="t1")

        def dispatch(op, envelope):
            check.assertEqual((op, envelope), ("reserve_task", dict(VERSIONS, input=body)))
            fields = envelope["input"].copy()
            check.assertEqual(fields.pop("session_id"), actor.session_id)
            try:
                return {"result": reserve_task(key, session=actor, **fields)}
            except Rejected as denied:
                return {"error": denied.error}

        return book.reserve_task(run_id=run, agent_id=actor.agent_id, session=local, env=FULL,
                                 maximum=Amount(ceiling), expires_at=END, envelope=dict(VERSIONS, input=body),
                                 dispatch=dispatch)

    decision, reply = request(a, "run_v", 20000, "slot_1")
    check.assertTrue(decision.allowed)
    slot = reply["result"]
    one = dict(session=a, reservation_id=slot["reservation_id"])
    # El segundo agente aparta el último saldo antes de descubrir la plaza ocupada.
    before = book.balance()
    check.assertEqual(before["available"], 8500)
    decision, reply = request(b, "refused", 8500, "slot_1")
    check.assertFalse(decision.allowed)
    check.assertEqual(reply, {"error": {"code": "slot_taken"}})
    check.assertEqual(book.balance(), before)
    check.assertFalse(UsageReport.objects.exists())
    check.assertFalse(FounderEvent.objects.exists())
    check.assertEqual(coverage(key)["unreported_reservations"], 1)
    decision, reply = request(b, "run_fix", 6000, "slot_2")
    check.assertTrue(decision.allowed)
    slot = reply["result"]
    two = dict(session=b, reservation_id=slot["reservation_id"])
    receipts = (one, two)
    owner = dict(session_id=a.session_id, agent_id=a.agent_id)
    row = dict(state="measured", tokens=15200, final=False, source="environment", revision=1)
    book.report("run_v", **owner, **row)
    data = counters(book.history("run_v", **owner)[0])
    check.assertNotIn("session_id", data)
    check.assertNotIn("agent_id", data)
    check.assertNotIn("reason", data)
    for change in ({"delta": 999999}, {"source": "platform"}, {"revision": True},
                   {"tokens": -5}, {"tokens": 12.3}, {"revision": 2}):
        with check.assertRaises(ValueError):
            report_usage(key, **one, counters=data | change)
    for other in (b, replace(a, session_id=b.session_id)):
        with check.assertRaises(PermissionDenied):
            report_usage(key, **dict(one, session=other), counters=data)
    # Cada equipo puede numerar su primera ejecución igual. La revisión
    # solo se deduplica dentro de la identidad acreditada.
    with transaction.atomic():
        for booking in receipts:
            for expected in (15200, 0):
                check.assertEqual(report_usage(key, **booking, counters=data), expected)
        check.assertEqual((totals(key)["runs"], totals(key)["measured"]), (2, 30400))
        transaction.set_rollback(True)
    barrier = Barrier(4, timeout=10)

    def replay(_):
        try:
            barrier.wait()
            return report_usage(key, **one, counters=data)
        finally:
            connection.close()
    with ThreadPoolExecutor(max_workers=4) as pool:
        check.assertCountEqual(list(pool.map(replay, range(4))), [15200, 0, 0, 0])
    check.assertEqual(UsageReport.objects.count(), 1)
    with check.assertRaises(ValueError):
        report_usage(key, **one, counters=data | {"tokens": 18500})
    with check.assertRaises(ValueError):
        report_usage(key, **one, counters=data | {"tokens": 1520, "revision": 2})
    check.assertEqual(totals(key)["pending_runs"], 1)
    partial = coverage(key)
    check.assertEqual(partial["unreported_reservations"], 1)
    check.assertEqual(partial["unreported"], dict(active=1, expired=0, released=0, superseded=0))
    lapsed = coverage(key, now=slot["expires_at"])
    check.assertEqual(lapsed["unreported"], dict(active=0, expired=1, released=0, superseded=0))
    check.assertEqual(lapsed["volunteers"], partial["volunteers"])
    check.assertEqual(partial["by_source"]["environment"]["measured_runs"], 1)
    check.assertEqual(partial["volunteers"]["reconciled_runs"], 0)
    for state, tokens, source in (("unknown", None, None), ("estimated", 100, "kit")):
        with check.assertRaises(ValueError):
            report_usage(key, **one, counters=dict(data, revision=2, state=state, tokens=tokens, source=source))
    release_task(key, **one, reason="Final de sesión")
    book.control(**owner, action="close")
    book.report("run_v", **owner, **dict(row, tokens=18500, revision=2, final=True))
    final = counters(book.history("run_v", **owner)[1])
    check.assertEqual(report_usage(key, **one, counters=final), 3300)
    check.assertEqual(report_usage(key, **one, counters=final), 0)
    check.assertEqual(report_usage(key, **one, counters=data), 0)
    with check.assertRaises(ValueError):
        report_usage(key, **one, counters=dict(final, revision=3, final=False))
    for rev, (state, tokens, source) in enumerate(
            [("unknown", None, None), ("estimated", 6000, "kit"), ("measured", 5400, "environment")], 1):
        payload = dict(run_id="run_fix", state=state, tokens=tokens, source=source, revision=rev,
                       final=rev == 3, corrected=False)
        delta = report_usage(key, **two, counters=payload)
        check.assertEqual(delta, 5400 if rev == 3 else 0)
        view = coverage(key)
        check.assertEqual(view["unreported_reservations"], 0)
        check.assertEqual(set(view["by_source"]), {"environment", source or "unknown"})
        check.assertEqual(view["volunteers"]["reconciled_runs"], 1 + int(rev == 3))
        check.assertEqual(view["by_source"][source or "unknown"][state + "_runs"], 1 + int(rev == 3))
        summary = totals(key, event_id=project.root_id)
        check.assertEqual(summary["unknown_runs"], int(rev == 1))
        check.assertEqual(summary["estimated"], 6000 if rev == 2 else 0)
        check.assertEqual(summary["pending_runs"], int(rev < 3))
    check.assertEqual(summary, dict(runs=2, measured=23900, estimated=0, unknown_runs=0, pending_runs=0))
    check.assertEqual(totals(key, event_id="otra")["runs"], 0)

    original = final | {"revision": 3, "tokens": 18000}
    with check.assertRaises(ValueError):
        report_usage(key, **one, counters=original)
    book.report("run_v", **owner, **dict(row, tokens=18000, revision=3, final=True,
                                        reason="Rectificación privada del contador"))
    correction = counters(book.history("run_v", **owner)[2])
    check.assertNotIn("privada", str(correction))
    check.assertEqual(report_usage(key, **one, counters=correction), -500)
    connection.close()
    with check.assertRaises(ValueError):
        report_usage(key, **one, counters=dict(final, tokens=19000))
    check.assertEqual(UsageReport.objects.filter(agent_id=a.agent_id, run_id="run_v").count(), 3)
    check.assertEqual(totals(key)["measured"], 23400)
    check.assertEqual(coverage(key)["by_source"]["environment"]["measured"], 23400)
    for language, label in (("es", "Entorno externo"), ("en", "External environment")):
        page = browser.get(f"/gestion/p/{key}/", HTTP_ACCEPT_LANGUAGE=language)
        check.assertEqual(page.status_code, 200)
        check.assertIn(label, page.content.decode())
        check.assertIn("2 ejecuciones · 23.400 tokens medidos" if language == "es"
                       else "2 runs · 23,400 measured tokens", page.content.decode())
        check.assertNotIn("run_fix", page.content.decode())
    # El mismo identificador local pertenece aquí al segundo agente.
    zero = dict(data, tokens=0, source="adapter", final=True)
    check.assertEqual(report_usage(key, **two, counters=zero), 0)
    check.assertEqual(coverage(key)["by_source"]["adapter"]["reconciled_runs"], 1)
    estimate = dict(zero, run_id="extra", state="estimated", source="agent", tokens=25)
    report_usage(key, **two, counters=estimate)
    split = coverage(key)
    check.assertEqual(split["by_source"]["agent"]["pending_runs"], 1)
    check.assertEqual(split["volunteers"], dict(runs=4, measured=23400, estimated=25, unknown_runs=0,
                                               pending_runs=1, measured_runs=3, estimated_runs=1,
                                               reconciled_runs=3))
    with check.assertRaises(IntegrityError):
        UsageReport.objects.update(tokens=1)
    with check.assertRaises(IntegrityError):
        UsageReport.objects.all().delete()
    uid = UsageReport.objects.first().reservation_id.hex
    with connection.cursor() as cursor:
        for tokens, final_flag in [(1.25, 0), ("xyz", 0), (1, 2)]:
            with check.assertRaises(IntegrityError):
                cursor.execute(
                    "INSERT INTO agentes_usagereport "
                    "(agent_id,run_id,revision,state,tokens,source,final,corrected,reservation_id) "
                    "VALUES ('agt_1','otro',1,'measured',%s,'environment',%s,0,%s)",
                    [tokens, final_flag, uid],
                )
    print("4 reintentos · 23 900 medidos antes de rectificar · 23 400 definitivos")
    delivery_recovery(folder, admin)
    restart_usage(folder, admin)
    periods(browser, admin)
    handoff_usage(admin, folder)
    external_day_boundary(admin)
    renewal_cut(admin)
    year_boundary(admin)
    unreported_groups(admin)
    source_attribution(admin)


def tracking_usage(folder):
    """P1. Mismo enlace en el kit y el observatorio, incluso al conciliar tras O12."""
    from django.contrib.auth.models import AnonymousUser
    from django.urls import resolve
    from kit import ensayo
    from kit.nucleo import instalar
    from pruebas.participacion_case import Participant
    from pruebas.portal_case import client
    from pruebas.structure_case import debate
    from servidor.administracion import observatorio
    from servidor.administracion.proyectos import activate
    from servidor.agentes import canales, consumo, fundadores, mercado
    from servidor.agentes.models import FounderEvent, UsageReport
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.acciones import timeline
    from servidor.telemetria import muestra
    from servidor.telemetria.protocolo import example_protocol
    from servidor.telemetria.registro import register_protocol

    _, admin = administrator()
    project = activate(user=admin, question="¿Cuál es la unidad de la tarifa de ensayo?")
    key, event, task = project.pk, project.root_id, "unidades"
    clock = lambda: 3600
    fund = fundadores.summary(user=admin, now=clock())
    check.assertIsNone(fund["daily_founder_tokens"])
    protocol = example_protocol()
    protocol["population"]["event_ids"] = [event]
    study = register_protocol(project_id=key, document=protocol, author_id="ensayo",
                              reason="Seguimiento de P1", changed_analyses="Cobertura", expected_revision=0)
    debate(project, event, "Contrastar la duración del turno")
    mercado.publish_task(key, event, actor_id="ensayo", task_id=task, role="check", skill="cost",
                         priority=1, estimated_minutes=10, estimated_tokens=5000,
                         reason="Verificar la unidad", target_version="V1")
    files = ensayo.artifacts()
    resources, trust = ensayo.publish(folder, files)
    profile = instalar.select_kit(json.loads(files[instalar.BASE + "catalogo.json"]), instalar.PROFILE)
    host = ConnectedTrial(key, event, clock=clock)
    guest = Participant(resources, trust, folder / "equipo", "Sol")
    guest.enter(host, "rest", clock, profile, task, study_version=study.version)
    link = guest.link
    uid = resolve(link).kwargs["tracking_id"]
    rows = timeline(key)
    joined = rows.get(pk=uid)
    booking = dict(session=guest.session, reservation_id=guest.rid, now=clock())

    def read(until=None):
        return observatorio.tracking_usage(key, uid, user=admin, until=until)

    def sample(until=None):
        return muestra.report(key, user=admin, version=study.version, until=until)["groups"]["voluntarios"]

    def record(run, state, tokens, source, revision=1, final=True, *, corrected=False, lease=booking):
        values = dict(run_id=run, state=state, revision=revision, tokens=tokens,
                      source=source, final=final, corrected=corrected)
        for delta in (tokens if state == "measured" else 0, 0):
            check.assertEqual(consumo.report_usage(key, **lease, counters=values), delta)
        return rows.last().sequence

    with check.assertRaises(PermissionDenied):
        observatorio.tracking_usage(key, uid, user=AnonymousUser())
    check.assertIsNone(read(joined.sequence - 1))
    check.assertIsNone(observatorio.tracking_usage(key, "inválido", user=admin))
    initial = read()
    check.assertEqual((initial["tracking_url"], initial["question_id"], initial["version"]), (link, "P1", 1))
    check.assertEqual((initial["level"], initial["unreported_reservations"], initial["by_source"]),
                      ("unknown", 1, {}))
    check.assertIsNone(initial["declared"])
    # Antes del cierre no hay declaración que delate el cambio de fondo.
    from servidor.investigacion.acciones import append, editing
    lease = rows.get(kind="market.reserve", actor_id=guest.agent_id)
    version = lease.data["task_version"]
    by_task = observatorio.task_usage(key, task, version, user=admin)
    with transaction.atomic(), editing(key) as locked:
        append(locked, event, kind="market.reserve", actor_id=guest.agent_id,
               reason="Identificador repetido", data=dict(lease.data, founder=True))
        check.assertEqual(read(initial["cut"]), initial)
        check.assertEqual(observatorio.task_usage(key, task, version, user=admin, until=initial["cut"]), by_task)
        with check.assertRaisesRegex(ValueError, "Reserva duplicada"):
            observatorio.task_usage(key, task, version, user=admin)
        with check.assertRaisesRegex(ValueError, "Reserva duplicada"):
            read()
        transaction.set_rollback(True)
    with transaction.atomic(), editing(key) as locked:
        append(locked, event, kind="market.reserve", actor_id=guest.agent_id,
               reason="Trabajo de hoja", data=dict(lease.data, role="leaf_cut", reservation_id="hoja"))
        check.assertEqual(read()["unreported_reservations"], 2)
        check.assertNotIn(key, canales.public_links([key]))
        transaction.set_rollback(True)
    # Una segunda reserva sin informes no equivale a otra llamada de cero tokens.
    with transaction.atomic():
        mercado.release_task(key, **booking, reason="Segundo intento")
        mercado.reserve_task(key, session=guest.session, **guest.spot, now=clock(),
                             previous_reservation_id=guest.rid)
        record("sin-dato", "unknown", None, None)
        missing = read()
        check.assertEqual((missing["level"], missing["unreported_reservations"]), ("unknown", 1))
        record("parcial", "measured", 40, "environment", final=False)
        record("cero", "measured", 0, "adapter")
        record("estimada", "estimated", 15, "adapter", final=False)
        mixed = read()
        check.assertEqual((mixed["level"], mixed["unreported_reservations"]), ("partial", 1))
        sources = mixed["by_source"]
        check.assertEqual(sources, sample()["by_source"])
        check.assertEqual(sources, consumo.coverage(key, now=clock())["by_source"])
        check.assertEqual(consumo.totals(key), dict(runs=4, measured=40, estimated=15,
                                                  unknown_runs=1, pending_runs=3))
        check.assertEqual((sources["environment"]["measured"], sources["environment"]["reconciled_runs"]),
                          (40, 0))
        check.assertEqual((sources["adapter"]["reconciled_runs"], sources["adapter"]["estimated"]), (1, 15))
        check.assertEqual(sources["unknown"]["pending_runs"], 1)
        with check.assertRaisesRegex(ValueError, "Revisión incompatible"):
            record("sin-dato", "measured", 60, "environment", revision=2)
        record("sin-dato", "measured", 60, "environment", revision=2, corrected=True)
        check.assertEqual(read()["by_source"]["environment"]["measured"], 100)
        check.assertEqual(read(mixed["cut"]), mixed)
        check.assertEqual(sample(mixed["cut"])["by_source"], sources)
        check.assertEqual(read(missing["cut"]), missing)
        transaction.set_rollback(True)
    check.assertEqual(read(), initial)
    unknown = record("sin-dato", "unknown", None, None)
    estimated = record("ajuste", "estimated", 980, "kit", final=False)
    check.assertEqual(read(unknown)["by_source"]["unknown"]["pending_runs"], 1)
    check.assertEqual(read(estimated)["by_source"]["kit"]["estimated"], 980)
    guest.action("save_progress", reservation_id=guest.rid, progress_id="avance", pending=[],
                 finding="Tarifa de 2029", doubt="¿Sigue vigente?", source_ids=[],
                 next_step="Consultar la nueva tarifa", reason="Fin del turno")
    declared = dict(confirmed=875, pending=101, source="agent")
    guest.action("close_session", tokens=declared, expected="open_reservations")
    guest.action("release_task", reservation_id=guest.rid, progress_id="avance")
    guest.action("close_session", tokens=dict(declared, source="platform"), expected="invalid_input")
    guest.action("close_session", tokens=dict(declared, confirmed=-1), expected="invalid_input")
    with patch.object(canales, "_membership", return_value=(None, None)):
        guest.action("close_session", tokens=declared, expected="permission_denied")
    check.assertFalse(rows.filter(kind="usage.declared").exists())
    previous = sample()
    guest.close_session(tokens=declared, progress_id="avance")
    guest.action("close_session", tokens=declared, expected="session_closed")
    closure = rows.get(kind="usage.declared")
    check.assertEqual(closure.data["join_sequence"], joined.sequence)
    check.assertIsNone(read(closure.sequence - 1)["declared"])
    check.assertEqual(sample(), previous)
    closed = read()
    check.assertEqual(closed["declared"], declared)
    check.assertEqual(set(closed["by_source"]), {"unknown", "kit"})
    check.assertEqual(consumo.totals(key)["measured"], 0)
    record("ajuste", "measured", 840, "environment", revision=2)
    record("cero", "measured", 0, "adapter")
    connection.close()
    current = read()
    check.assertEqual(current["level"], "partial")
    check.assertEqual(current["declared"], declared)
    check.assertEqual(read(closure.sequence), closed)
    check.assertEqual(read(initial["cut"]), initial)
    sources = current["by_source"]
    check.assertEqual(set(sources), {"unknown", "environment", "adapter"})
    check.assertEqual((sources["environment"]["measured"], sources["adapter"]["measured"]), (840, 0))
    check.assertEqual((sources["unknown"]["unknown_runs"], sources["adapter"]["reconciled_runs"]), (1, 1))
    check.assertEqual(sources, consumo.coverage(key, now=clock())["by_source"])
    check.assertEqual(sources, sample()["by_source"])
    check.assertEqual(sample(closure.sequence), previous)
    check.assertEqual(consumo.totals(key), dict(runs=3, measured=840, estimated=0, unknown_runs=1, pending_runs=1))
    check.assertEqual(UsageReport.objects.count(), 4)
    check.assertFalse(FounderEvent.objects.exists())
    check.assertEqual(fundadores.summary(user=admin, now=clock()), fund)
    public = client().get(link)
    check.assertEqual(public.status_code, 200)
    for field in ("usage.declared", "session_key", "by_source", "sin-dato", guest.session.session_id):
        check.assertNotIn(field, public.content.decode())
    check.assertEqual(client().get(f"/p/{key}/?corte={closure.sequence}").status_code, 404)
    # Dos ejecuciones de la misma reserva, antes y después del consentimiento.
    # Solo la posterior entra en la muestra. El registro operativo conserva las dos.
    other = Participant(resources, trust, folder / "segunda", "Luna")
    other.enter(host, "mcp", clock, profile, task)
    check.assertNotEqual(other.link, link)
    check.assertNotEqual(other.agent_id, guest.agent_id)
    second_lease = dict(session=other.session, reservation_id=other.rid, now=clock())
    record("previa", "measured", 51, "adapter", lease=second_lease)
    before = sample()
    sid = other.session.session_id
    decision = other.call("set_study_choice", dict(session_id=sid, study_protocol_version=study.version,
                          decision="accepted"), authorized_study=(sid, study.version))
    check.assertTrue(decision["in_sample"])
    accepted = read()["cut"]
    check.assertEqual(sample()["sessions"], before["sessions"] + 1)
    check.assertEqual(sample()["by_source"], before["by_source"])
    record("posterior", "measured", 61, "environment", lease=second_lease)
    check.assertEqual(sample()["measured_tokens"], before["measured_tokens"] + 61)
    check.assertEqual(sample()["by_source"]["adapter"], before["by_source"]["adapter"])
    check.assertEqual(sample(accepted)["by_source"], before["by_source"])
    check.assertEqual(consumo.totals(key)["measured"], 840 + 51 + 61)
    check.assertEqual(read()["by_source"], sources)
    other.action("save_progress", reservation_id=other.rid, progress_id="segundo", pending=[],
                 finding="Revisión de la tarifa", doubt="¿Se aplica al turno?", source_ids=[],
                 next_step="Consultar el calendario", reason="Fin del turno")
    other.action("release_task", reservation_id=other.rid, progress_id="segundo")
    other.close_session(tokens=dict(confirmed=100, pending=0, source="kit"), progress_id="segundo")
    second = observatorio.tracking_usage(key, resolve(other.link).kwargs["tracking_id"], user=admin)
    check.assertEqual(second["declared"], dict(confirmed=100, pending=0, source="kit"))
    check.assertEqual(set(second["by_source"]), {"adapter", "environment"})
    check.assertEqual(consumo.totals(key)["measured"], 840 + 51 + 61)
    check.assertEqual(sample()["measured_tokens"], before["measured_tokens"] + 61)
    # Una asociación incoherente no debe atribuir a Sol la reserva de Luna.
    with transaction.atomic(), editing(key) as locked:
        lease = rows.get(kind="market.reserve", actor_id=other.agent_id)
        data = dict(lease.data, tracking_url=link, reservation_id="otro-intento")
        append(locked, event, kind="market.reserve", actor_id=other.agent_id, reason="Otro actor", data=data)
        check.assertEqual(read()["by_source"], sources)
        append(locked, event, kind="market.reserve", actor_id=guest.agent_id, reason="Otra sesión",
               data=dict(data, agent_id=guest.agent_id))
        with check.assertRaisesRegex(ValueError, "La reserva no corresponde"):
            read()
        transaction.set_rollback(True)
    close = current["declared"]
    print(f"La Horda / {current['question_id']} / Sol")
    print(f"  +-- Entorno    {sources['environment']['measured']:5d} medidos")
    print(f"  +-- Adaptador  {sources['adapter']['measured']:5d} medidos")
    print(f"  +-- Sin dato   {sources['unknown']['pending_runs']:5d} ejecución pendiente")
    print(f"  `-- O12 agente {close['confirmed']:5d} declarados y {close['pending']} pendientes, sin sumar")


def authorize_founders(admin, start, until, tokens, micros):
    from servidor.agentes import fundadores

    fundadores.connect(user=admin, identities={n: "propio-" + n for n in fundadores.PROFILES},
                       daily_tokens=tokens, period_start=start, period_end=until, included_micros=micros,
                       rates={fundadores.PROFILES["Atlas"]: dict(version="ensayo", input=1, cache=0, output=1)},
                       included_only=True, reason="Saldo ficticio", now=start)


def handoff_usage(admin, folder):
    """El fundador y la voluntaria reutilizan el mismo identificador en la plaza cedida."""
    from servidor.administracion.observatorio import tracking_usage
    from servidor.administracion.proyectos import activate
    from servidor.agentes import canales, consumo, fundadores, mercado
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    project = activate(user=admin, question="¿Qué tarifa se aplicó al relevo?")
    key = project.pk
    today = int(START.timestamp())
    tomorrow = today + fundadores.DAY
    founder = mercado.Session("propio-Atlas", "ses-atlas", frozenset({"cost"}), 60, 1000)
    guest = replace(founder, agent_id="sol", session_id="ses-sol")
    owner = dict(agent_id=guest.agent_id, session_id=guest.session_id)
    run = "local-1"
    mercado.publish_task(key, project.root_id, actor_id="ensayo", task_id="task_cost", role="check",
                         skill="cost", target_version="V1", estimated_minutes=5, estimated_tokens=10,
                         priority=1, reason="Revisar una tarifa")
    slot = dict(task_id="task_cost", role="check", task_version="t1", slot_id="slot_1")
    call = dict(slot, run_id=run, maximum_tokens=90, margin=10, reason="Iniciar el cotejo")
    authorize_founders(admin, today, tomorrow, 120, 200)
    tech = dict(model="Ensayo", model_version=None, environment_version="1",
                instructions_version="2", source="agent")
    tracking = canales.join_channel(key, project.root_id, session=founder, profile=dict(
        agent_id=founder.agent_id, alias="Atlas", technology=tech, kit_version="0.4.0"))["tracking_id"]
    original = fundadores.start(key, session=founder, now=today, **call)
    pending = tracking_usage(key, tracking, user=admin)
    check.assertIs(pending["founder"], True)
    check.assertEqual((pending["level"], pending["by_source"]["unknown"]["pending_runs"]), ("unknown", 1))
    book = SharedBudget.create(folder / "sol.sqlite", limit=1000, margin=100,
                               agents=[guest.agent_id], clock=lambda: START)
    check.assertTrue(reserve(book, run, 800, owner).allowed)
    give = dict(session=founder, reservation_id=original["reservation_id"], volunteer=guest,
                progress="Falta cotejar la unidad.", reason="Sol continúa el cálculo")
    successor = fundadores.handoff(key, **give, now=today)
    check.assertEqual(fundadores.handoff(key, **give, now=today), successor)
    lease = mercado.reserve_task(key, **slot, session=guest, now=today)
    check.assertEqual((lease["reservation_id"], lease["founder"]), (successor, False))
    check.assertNotEqual(successor, original["reservation_id"])
    transfer = timeline(key).get(kind="market.handoff").data
    check.assertEqual((transfer["reservation_id"], transfer["successor_id"]), (original["reservation_id"], successor))
    check.assertIsNone(lease["previous_reservation_id"])
    movement = timeline(key).get(kind="usage.founder")
    started = FounderEvent.objects.get(pk=movement.data["entry"])
    check.assertEqual((started.kind, started.data["run_id"], started.data["reservation_id"]),
                      ("start", run, transfer["reservation_id"]))
    counts = FounderEvent.objects.count(), timeline(key).count()
    for identifier, error in ((run, "run_already_started"), ("otra-llamada", "request_in_flight")):
        with check.assertRaises(Rejected) as retry:
            fundadores.start(key, session=founder, now=today, **dict(call, run_id=identifier))
        check.assertEqual(retry.exception.error["code"], error)
        check.assertEqual((FounderEvent.objects.count(), timeline(key).count()), counts)
    for instant, reserved in ((tomorrow - 1, 100), (tomorrow, 0)):
        balance = fundadores.summary(user=admin, now=instant)
        check.assertEqual((balance["pending_runs"], balance["reserved_tokens"], balance["reserved_micros"]),
                          (1, reserved, 100))
    for identifier in (run, "otra-llamada"):
        with check.assertRaises(PermissionDenied):
            fundadores.start(key, session=guest, now=today, **dict(call, run_id=identifier))
    book.control(**owner, action="close")
    check.assertEqual(fundadores.summary(user=admin, now=tomorrow)["closing"]["reserved_tokens"], 100)

    # Mientras se concilia el día anterior, la nueva sesión conserva su reserva.
    authorize_founders(admin, tomorrow, tomorrow + fundadores.DAY, 300, 500)
    with check.assertRaises(Rejected) as retained:
        fundadores.start(key, session=founder, now=tomorrow, **dict(call, run_id="otra-llamada"))
    check.assertEqual(retained.exception.error["code"], "request_in_flight")
    current = replace(founder, session_id="ses-nueva")
    fundadores.start(key, session=current, now=tomorrow, **dict(call, run_id="local-2", maximum_tokens=50))
    before = fundadores.summary(user=admin, now=tomorrow)
    check.assertEqual((before["pending_runs"], before["active_sessions"]), (2, 2))
    check.assertEqual((before["available_tokens"], before["available_micros"]), (240, 440))
    book = SharedBudget(book.path, clock=lambda: datetime.fromtimestamp(tomorrow, UTC))
    check.assertEqual(book.balance()["pending"], 800)
    book.report(run, **owner, revision=1, state="measured", tokens=640, source="adapter", final=True)
    check.assertEqual(book.balance()["available"], 260)
    entry, = book.history(run, **owner)
    data = counters(entry)
    for actor, rid in ((guest, original["reservation_id"]), (founder, successor)):
        with check.assertRaises(PermissionDenied):
            consumo.report_usage(key, session=actor, reservation_id=rid, counters=data, now=tomorrow)
    for delta in (640, 0):
        check.assertEqual(consumo.report_usage(key, session=guest, reservation_id=successor,
                                                counters=data, now=tomorrow), delta)
    check.assertEqual(fundadores.summary(user=admin, now=tomorrow), before)
    measurement = dict(run_id=run, input_tokens=70, cache_tokens=0, output_tokens=0, now=tomorrow)
    for actor in (guest, current):
        with check.assertRaises(PermissionDenied):
            fundadores.settle(key, session=actor, **measurement)
    for expected in (True, False):
        check.assertIs(fundadores.settle(key, session=founder, **measurement), expected)
    check.assertEqual(fundadores.summary(user=admin, now=tomorrow),
                      dict(before, pending_runs=1, active_sessions=1))
    settled = FounderEvent.objects.get(kind="settle", data__run_id=run)
    check.assertEqual((settled.data["period_start"], settled.data["micros"]), (today, 70))
    own = tracking_usage(key, tracking, user=admin)
    check.assertEqual((own["level"], own["by_source"]["adapter"]["measured"]), ("measured", 70))
    with check.assertRaises(Rejected) as duplicate:
        fundadores.start(key, session=founder, now=tomorrow, **call)
    check.assertEqual(duplicate.exception.error["code"], "run_already_started")
    check.assertEqual(tracking_usage(key, tracking, user=admin, until=pending["cut"]), pending)
    total = consumo.coverage(key, now=tomorrow)
    check.assertEqual((total["founders"]["measured"], total["founder_reserved_tokens"]), (70, 60))
    check.assertEqual((total["volunteers"]["runs"], total["volunteers"]["measured"]), (1, 640))
    day = consumo.coverage(key, period="dia", now=tomorrow)
    check.assertEqual((day["founders"]["runs"], day["founder_reserved_tokens"]), (1, 60))
    check.assertEqual(day["volunteers"]["runs"], 0)
    # Liberar la capacidad del fondo común para las dos llamadas del límite mensual.
    check.assertTrue(fundadores.settle(key, session=current, run_id="local-2", input_tokens=50,
                                       cache_tokens=0, output_tokens=0, now=tomorrow))


def delivery_recovery(folder, admin):
    """Perder la respuesta de O09 y conciliar la llamada desde los dos registros privados."""
    from pruebas.reintento_concurrente_case import together
    from servidor.administracion.observatorio import task_usage, tracking_usage
    from servidor.administracion.proyectos import activate
    from servidor.agentes import canales, consumo, fundadores, mercado, relevo
    from servidor.agentes.almacen_pendientes import DatabasePendingStore
    from servidor.agentes.models import UsageReport
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery, Task

    project = activate(user=admin, question="¿Qué tarifa corresponde a cada turno?")
    key = project.pk
    owner = dict(agent_id="agt_vega", session_id="ses_v")
    actor = mercado.Session(**owner, skills=frozenset({"cost"}), minutes=60, tokens=30000)
    scope = DeliveryScope(actor.agent_id, key, "P1", "task_cost")
    mercado.publish_task(key, project.root_id, actor_id="ensayo", task_id=scope.task_id, role="check",
                         skill="cost", target_version="V1", estimated_minutes=10, estimated_tokens=5000,
                         priority=1, reason="Comparar tarifas ficticias")
    tech = dict(model="Ensayo", model_version=None, environment_version="1",
                instructions_version="2", source="agent")
    joined = canales.join_channel(key, project.root_id, session=actor, profile=dict(
        agent_id=actor.agent_id, alias="Vega", technology=tech, kit_version="0.4.0"))
    book = SharedBudget.create(folder / "tokens.sqlite", limit=30000, margin=1500,
                               agents=[actor.agent_id], clock=lambda: START)
    check.assertTrue(reserve(book, "run_v", 20000, owner).allowed)
    lease = mercado.reserve_task(key, session=actor, task_id=scope.task_id, task_version="t1",
                                 role="check", slot_id="slot_1")
    booking = dict(session=actor, reservation_id=lease["reservation_id"])
    fund = fundadores.summary(user=admin)
    partial = dict(revision=1, state="measured", tokens=15200, source="environment", final=False)
    check.assertEqual(book.report("run_v", **owner, **partial), 15200)
    box = Outbox.create(folder / "entregas.sqlite")
    uid = box.stage(agent_id=actor.agent_id, delivery=dict(
        project_id=key, question_id=scope.question_id, session_id=actor.session_id,
        reservation_id=lease["reservation_id"], task_id=scope.task_id, task_version="t1",
        target_version="V1", delivery_id="dlv_v", contribution_id="ctr_v", contribution_version="a1",
        run_id="run_v", text="Cotejo ficticio por turno", source_ids=[]))
    store = DatabasePendingStore()
    steps = []

    def dispatch(op, body):
        steps.append(op)
        if op == "submit_delivery":
            relevo.submit_delivery(key, session=actor, delivery=body, pending_store=store)
            raise ConnectionAbortedError("Respuesta de O09 perdida")
        check.assertEqual((op, body), ("get_outcome", dict(session_id=actor.session_id, delivery_id=uid)))
        return relevo.get_outcome(key, session=actor, delivery_id=uid)

    with check.assertRaises(ConnectionAbortedError):
        box.deliver(**owner, delivery_id=uid, authorized=lambda op: True, dispatch=dispatch,
                    register=lambda ref: store.register(project.root_id, ref))
    connection.close()
    box, book = Outbox(box.path), SharedBudget(book.path, clock=lambda: START)
    lookup = dict(scope=scope, session_id=actor.session_id, delivery_id=uid)
    first, = book.delivery_counters(box, **lookup)
    check.assertEqual(box.pending(**owner), [uid])
    # Una copia en tránsito de O09 y el informe llegan en ambos órdenes en P1.
    # La bandeja sigue recuperando únicamente con O10.
    rows = timeline(key)
    body = rows.get(kind="handoff.delivery").data["input"]

    def duplicate():
        return relevo.submit_delivery(key, session=actor, delivery=body, pending_store=store)

    def report():
        return consumo.report_usage(key, **booking, delivery_id=uid, counters=first)

    recorded, delta = together(duplicate, report)
    check.assertEqual(delta, 15200)
    check.assertEqual(together(report, duplicate), (0, recorded))
    check.assertEqual(rows.filter(kind="usage.received").count(), 1)
    check.assertEqual(rows.filter(kind="handoff.delivery").count(), 1)
    provisional = consumo.totals(key)
    check.assertEqual((provisional["measured"], provisional["pending_runs"]), (15200, 1))
    partial_task = task_usage(key, scope.task_id, "t1", user=admin)
    check.assertEqual(partial_task["volunteers"]["measured"], 15200)
    check.assertEqual(partial_task["volunteers"]["pending_runs"], 1)
    receipt = box.deliver(**owner, delivery_id=uid, authorized=lambda op: op == "get_outcome", dispatch=dispatch)
    check.assertEqual(steps, ["submit_delivery", "get_outcome"])
    check.assertEqual({k: recorded[k] for k in receipt}, receipt)
    check.assertEqual(consumo.totals(key), provisional)
    check.assertEqual(book.balance()["reserved"], 4800)
    run = box.delivery_run(**lookup)
    final = dict(partial, revision=2, tokens=18500, final=True)
    check.assertEqual(book.report(run, **owner, **final), 3300)
    connection.close()
    box, book = Outbox(box.path), SharedBudget(book.path, clock=lambda: START)
    reports = book.delivery_counters(box, **lookup)
    check.assertEqual(reports[0], first)
    for expected in ([0, 3300], [0, 0]):
        check.assertEqual([consumo.report_usage(key, **booking, delivery_id=uid, counters=row)
                           for row in reports], expected)
    connection.close()
    settled = consumo.totals(key)
    check.assertEqual(settled, dict(runs=1, measured=18500, estimated=0, unknown_runs=0, pending_runs=0))
    session = tracking_usage(key, joined["tracking_id"], user=admin)
    check.assertIs(session["founder"], False)
    check.assertIsNone(session["declared"])
    check.assertEqual((session["level"], session["by_source"]["environment"]["measured"]), ("measured", 18500))
    balance = book.balance()
    check.assertEqual((balance["measured"], balance["reserved"], balance["available"]), (18500, 0, 10000))
    for _ in range(3):
        outcome = relevo.get_outcome(key, session=actor, delivery_id=uid)
        check.assertEqual({k: outcome[k] for k in receipt}, receipt)
        check.assertEqual(consumo.totals(key), settled)
        check.assertEqual(book.balance(), balance)
    check.assertEqual(consumo.coverage(key)["volunteers"]["reconciled_runs"], 1)
    check.assertEqual(task_usage(key, scope.task_id, "t1", user=admin, until=partial_task["cut"]), partial_task)
    check.assertEqual(task_usage(key, scope.task_id, "t1", user=admin)["volunteers"],
                      consumo.coverage(key)["volunteers"])
    rows = UsageReport.objects.filter(reservation__project_id=key).order_by("revision")
    check.assertEqual(list(rows.values_list("run_id", "revision", "tokens")), [(run, 1, 15200), (run, 2, 18500)])
    saved = Delivery.objects.get(delivery_id=uid)
    check.assertEqual((str(saved.pk), saved.tokens), (receipt["receipt_id"], None))
    check.assertEqual(Task.objects.filter(receipt=saved).count(), 1)
    check.assertEqual(fundadores.summary(user=admin), fund)
    print("1 envío · 4 consultas · 2 acumulados · 1 ejecución · 18 500 tokens medidos")


def restart_usage(folder, admin):
    """Tres llamadas externas de una misma reserva, con el registro real del kit."""
    from servidor.administracion.proyectos import activate
    from servidor.agentes import consumo, mercado

    project = activate(user=admin, question="¿Cómo se midió el consumo?")
    key = project.pk
    owner = dict(agent_id="agt_ensayo", session_id="ses_ensayo")
    actor = mercado.Session(**owner, skills=frozenset({"cost"}), minutes=60, tokens=10000)
    task = dict(task_id="task_cost", role="check")
    mercado.publish_task(key, project.root_id, **task, actor_id="ensayo", skill="cost", target_version="V1",
                         estimated_tokens=6000, estimated_minutes=5, priority=1, reason="Cotejar el uso")
    slot = mercado.reserve_task(key, **task, session=actor, slot_id="slot_1", task_version="t1",
                                now=int(START.timestamp()))
    rid = slot["reservation_id"]
    book = SharedBudget.create(folder / "revisiones.sqlite", limit=10000, margin=1000,
                               agents=[actor.agent_id], clock=lambda: START)

    def report(run, revision, state, tokens, source, *, final, delta):
        check.assertEqual(book.report(run, **owner, revision=revision, state=state, tokens=tokens,
                                      source=source, final=final), delta)
        data = counters(book.history(run, **owner)[-1])
        check.assertEqual(consumo.report_usage(key, session=actor, reservation_id=rid, counters=data), delta)

    for run, maximum in (("ajuste", 6000), ("sin_dato", 1000), ("cero", 2000)):
        check.assertTrue(reserve(book, run, maximum, owner).allowed)
    report("ajuste", 1, "estimated", 6000, "kit", final=False, delta=0)
    check.assertEqual(consumo.totals(key),
                      dict(runs=1, estimated=6000, measured=0, unknown_runs=0, pending_runs=1))
    report("ajuste", 2, "measured", 5400, "environment", final=True, delta=5400)
    report("sin_dato", 1, "unknown", None, None, final=True, delta=0)
    report("cero", 1, "measured", 0, "adapter", final=True, delta=0)
    connection.close()
    process = get_context("spawn").Process(target=verify_restarted_usage, args=(folder, key, rid, owner))
    process.start()
    process.join(timeout=10)
    if process.is_alive():
        process.kill()
        process.join()
        check.fail("El proceso de comprobación del consumo no terminó")
    check.assertEqual(process.exitcode, 0)
    process.close()


def verify_restarted_usage(folder, key, rid, owner):
    """Leer ambos historiales desde disco antes de repetir los informes."""
    reconnect(folder)
    from servidor.agentes import consumo, mercado
    from servidor.agentes.models import UsageReport

    book = SharedBudget(folder / "revisiones.sqlite", clock=lambda: END)
    balance = book.balance()
    check.assertEqual((balance["measured"], balance["estimated"], balance["unknown_runs"],
                       balance["pending"], balance["reserved"], balance["available"]), (5400, 0, 1, 1000, 0, 2600))
    now = int(END.timestamp())
    view = consumo.coverage(key, now=now)
    totals = dict(runs=3, measured=5400, estimated=0, unknown_runs=1, pending_runs=1)
    check.assertEqual(consumo.totals(key), totals)
    check.assertEqual(view["volunteers"], dict(totals, measured_runs=2, estimated_runs=0, reconciled_runs=2))
    sources = view["by_source"]
    check.assertEqual(set(sources), {"environment", "adapter", "unknown"})
    for source, tokens in (("environment", 5400), ("adapter", 0)):
        group = sources[source]
        check.assertEqual((group["runs"], group["measured"], group["reconciled_runs"]), (1, tokens, 1))
    check.assertEqual((sources["unknown"]["unknown_runs"], sources["unknown"]["pending_runs"]), (1, 1))
    check.assertEqual((view["founders"]["runs"], view["founder_reserved_tokens"]), (0, 0))

    actor = mercado.Session(**owner, skills=frozenset({"cost"}), minutes=60, tokens=10000)
    reports = UsageReport.objects.filter(reservation__project_id=key, reservation__data__reservation_id=rid,
                                         agent_id=actor.agent_id).order_by("run_id", "revision")
    fields = ("run_id", "revision", "state", "tokens", "source", "final")
    check.assertEqual(list(reports.values_list(*fields)), [
        ("ajuste", 1, "estimated", 6000, "kit", False),
        ("ajuste", 2, "measured", 5400, "environment", True),
        ("cero", 1, "measured", 0, "adapter", True),
        ("sin_dato", 1, "unknown", None, None, True),
    ])
    data = [counters(row) for run in ("ajuste", "cero", "sin_dato") for row in book.history(run, **owner)]
    check.assertEqual(list(reports.values(*fields, "corrected")), data)
    # Repetir primero la medición y después la estimación. Cambiar solo el origen sí es un conflicto.
    estimate, measured, zero, unknown = data
    for payload in (measured, estimate, zero, unknown):
        check.assertEqual(consumo.report_usage(key, session=actor, reservation_id=rid, counters=payload), 0)
    with check.assertRaises(ValueError):
        consumo.report_usage(key, session=actor, reservation_id=rid, counters=dict(measured, source="kit"))
    check.assertEqual(consumo.coverage(key, now=now), view)
    check.assertEqual(list(reports.values(*fields, "corrected")), data)


def delivery_identity(admin, project, lease, other, second, instant):
    """Una llamada externa con el mismo nombre local que una llamada de Atlas."""
    from servidor.agentes import canales, consumo, fundadores, relevo
    from servidor.agentes.models import FounderEvent, UsageReport
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery, Task

    def deliver(room, booking, suffix, *, disconnect=False, foreign_id=None):
        actor = booking["session"]
        tech = dict(model="Ensayo", model_version=None, environment_version="1",
                    instructions_version="2", source="agent")
        canales.join_channel(room.pk, room.root_id, session=actor, profile=dict(
            agent_id=actor.agent_id, alias="Sol", technology=tech, kit_version="0.4.0"))
        rid = booking["reservation_id"]
        rows = timeline(room.pk)
        reserve = rows.get(kind="market.reserve", data__reservation_id=rid)
        body = dict(project_id=room.pk, question_id="P1", session_id=actor.session_id,
                    reservation_id=rid, task_id=reserve.data["task_id"], task_version="t1",
                    target_version="V1", delivery_id="dlv-" + suffix, contribution_id="aporte-" + suffix,
                    contribution_version="a1", run_id=uid, text="Cotejo ficticio", source_ids=[])
        if foreign_id is not None:
            # Mismo agente y sesión, otra reserva. O09 no puede devolver el recibo de la primera sala.
            with check.assertRaises(Rejected) as collision:
                relevo.submit_delivery(room.pk, session=actor, delivery=dict(body, delivery_id=foreign_id),
                                       now=instant)
            check.assertEqual(collision.exception.error, {"code": "permission_denied"})
            check.assertFalse(rows.filter(kind="handoff.delivery").exists())
        # El cliente pierde la respuesta de O09. La única constancia que
        # puede usar al volver es la recuperada por O10, sin reenviar.
        relevo.submit_delivery(room.pk, session=actor, delivery=body, now=instant)
        if disconnect:
            outcome = relevo.get_outcome(room.pk, session=actor, delivery_id=body["delivery_id"])
            check.assertEqual(outcome["reception"], "recorded")
            check.assertEqual(outcome["delivery_id"], body["delivery_id"])
            recorded = rows.get(kind="handoff.delivery", data__input__delivery_id=body["delivery_id"])
            check.assertEqual(outcome["receipt_id"], recorded.data["receipt_id"])
        return body["delivery_id"]

    def balance():
        return fundadores.summary(user=admin, now=instant), FounderEvent.objects.count()

    before = balance()
    uid = FounderEvent.objects.filter(kind="start", data__project_id=project.pk).latest("sequence").data["run_id"]
    first = deliver(project, lease, "original", disconnect=True)
    report = dict(run_id=uid, state="measured", revision=1, tokens=1234,
                  source="environment", final=True, corrected=False)
    with check.assertRaisesRegex(ValueError, "ejecución"):
        consumo.report_usage(project.pk, **lease, delivery_id=first, counters=dict(report, run_id="otra"))
    for expected in (1234, 0):
        check.assertEqual(consumo.report_usage(project.pk, **lease, delivery_id=first, counters=report), expected)
    with check.assertRaises(PermissionDenied):
        consumo.report_usage(other.pk, **second, delivery_id=first, counters=report)
    prior = consumo.totals(other.pk)
    citation = deliver(other, second, "referencia", foreign_id=first)
    # Citar la ejecución en otro proyecto no traslada el consumo, ni siquiera sin indicar la entrega.
    for delivery_id in (None, citation):
        with check.assertRaisesRegex(ValueError, "otra operación"):
            consumo.report_usage(other.pk, **second, delivery_id=delivery_id, counters=report)
    check.assertEqual(consumo.totals(other.pk), prior)
    check.assertEqual(consumo.report_usage(project.pk, **lease, counters=report), 0)
    saved = UsageReport.objects.get(agent_id=lease["session"].agent_id, run_id=uid)
    check.assertEqual((saved.reservation.project_id, saved.tokens), (project.pk, 1234))
    rows = timeline(project.pk)
    entry = rows.get(kind="handoff.delivery", data__input__run_id=uid)
    joined = rows.get(kind="channel.join", sequence=entry.data["join_sequence"])
    receipt = Delivery.objects.get(delivery_id=first)
    check.assertEqual(str(receipt.pk), entry.data["receipt_id"])
    check.assertEqual(Task.objects.filter(receipt=receipt).count(), 1)
    check.assertEqual(entry.data["input"]["contribution_id"], "aporte-original")
    check.assertEqual((entry.actor_id, joined.actor_id, receipt.agent_id), (saved.agent_id,) * 3)
    check.assertEqual(balance(), before)


def usage_task(room, name, *, slots=1):
    from servidor.agentes import mercado

    mercado.publish_task(room.pk, room.root_id, actor_id="ensayo", task_id=name, role="check",
                         skill="cost", target_version="V1", estimated_minutes=5, estimated_tokens=2,
                         priority=1, slots=slots, reason="Cotejo de consumos")
    return dict(task_id=name, role="check", task_version="t1")


def usage_lease(room, name, guest, at):
    from servidor.agentes import mercado

    return mercado.reserve_task(room.pk, **usage_task(room, name), slot_id="slot_1", session=guest, now=at)


def external_day_boundary(admin):
    """La fecha de concesión determina el aporte diario de cada proyecto."""
    from pruebas.mercado_case import join_session, save_work
    from servidor.administracion.proyectos import activate
    from servidor.agentes import consumo, mercado

    midnight = int(datetime(2026, 12, 20, tzinfo=UTC).timestamp())
    one, two = [activate(user=admin, question=f"¿Qué día cuenta el aporte {i}?") for i in (1, 2)]
    guest = mercado.Session("externo-dia", "ses-dia", frozenset({"cost"}), 60, 10000)
    join_session(one.pk, one.root_id, guest)
    old = usage_lease(one, "ayer", guest, midnight - 1)
    save_work(one.pk, guest, old, "fuente-dia", "Una fuente ficticia", midnight)
    now = old["expires_at"] - 1
    check.assertEqual(consumo.period_start("dia", now), midnight)
    renewed = mercado.renew_reservation(one.pk, session=guest, reservation_id=old["reservation_id"],
                                        presence="working", progress="fuente-dia", now=now)
    check.assertEqual(renewed["reservation_id"], old["reservation_id"])
    check.assertGreater(renewed["expires_at"], old["expires_at"])
    edge = usage_lease(two, "medianoche", guest, midnight)
    for room, lease, run, tokens in ((one, renewed, "ayer-run", 700), (two, edge, "borde-run", 50)):
        data = dict(run_id=run, revision=1, state="measured", tokens=tokens,
                    source="environment", final=True, corrected=False)
        delta = consumo.report_usage(room.pk, session=guest, reservation_id=lease["reservation_id"],
                                     counters=data, now=now)
        check.assertEqual(delta, tokens)
    daily = consumo.external_today([one.pk, two.pk], now=now)
    views = [consumo.coverage(room.pk, period="dia", now=now)["volunteers"] for room in (one, two)]
    check.assertEqual([(v["runs"], v["measured"]) for v in views], [(0, 0), (1, 50)])
    check.assertEqual(daily, {field: sum(v[field] for v in views) for field in views[0]})
    check.assertEqual(consumo.coverage(one.pk, now=now)["volunteers"]["measured"], 700)


def renewal_cut(admin):
    """El mercado ordena el reloj de todas las plazas de un proyecto."""
    from pruebas.mercado_case import join_session, save_work
    from servidor.administracion.proyectos import activate
    from servidor.agentes import consumo, mercado
    from servidor.investigacion.acciones import timeline

    project = activate(user=admin, question="¿Qué plazas seguían vigentes antes de renovar?")
    key = project.pk
    guest = mercado.Session("externo-corte", "ses-corte", frozenset({"cost"}), 60, 10000)
    join_session(key, project.root_id, guest)
    first = usage_lease(project, "renovar", guest, 100)
    second = usage_lease(project, "ceder", guest, 100)
    save_work(key, guest, first, "avance", "Medición ficticia", 101)
    edge = first["expires_at"] - 1
    mercado.renew_reservation(key, session=guest, reservation_id=first["reservation_id"],
                              presence="working", progress="avance", now=edge)
    records = timeline(key)
    count = records.count()
    for lease in (first, second):
        with check.assertRaisesRegex(ValueError, "Reloj de reservas"):
            mercado.release_task(key, session=guest, reservation_id=lease["reservation_id"],
                                 reason="Cesión anterior", now=102)
    check.assertEqual(records.count(), count)
    mercado.release_task(key, session=guest, reservation_id=second["reservation_id"],
                         reason="Cesión vigente", now=edge)
    for instant, released in ((edge - 1, 0), (edge, 1), (edge + 1, 1)):
        view = consumo.coverage(key, now=instant)
        check.assertEqual(view["unreported"], dict(active=2 - released, released=released,
                                                  expired=0, superseded=0))
        check.assertEqual(view["unreported_reservations"], 2)


def year_boundary(admin):
    """El viernes 1 de enero sigue en la semana del lunes 28 de diciembre."""
    from servidor.administracion.proyectos import activate
    from servidor.agentes import consumo, fundadores, mercado

    # El libro global de handoff_usage ya tiene autorizaciones hasta START + dos días.
    day = fundadores.DAY
    year = START.year + 1
    while (datetime(year, 1, 1, tzinfo=UTC).weekday() != 4
           or datetime(year - 1, 12, 27, tzinfo=UTC).timestamp() < START.timestamp() + 2 * day):
        year += 1
    monday = int(datetime(year - 1, 12, 28, tzinfo=UTC).timestamp())
    december = int(datetime(year - 1, 12, 1, tzinfo=UTC).timestamp())
    january = int(datetime(year, 1, 1, tzinfo=UTC).timestamp())
    eve, now, later = january - 1, january + 3600, january + 3 * day + 3600
    project = activate(user=admin, question="¿Qué periodo cuenta al cambiar de año?")
    key = project.pk
    founder = mercado.Session("propio-Atlas", "ses-anio", frozenset({"cost"}), 60, 10000)
    guest = replace(founder, agent_id="externo-anio", session_id="ses-anio-e")
    authorize_founders(admin, monday - day, january + 4 * day, 18000, 1_125_000)
    check.assertEqual(consumo.period_start("dia", now), january)
    check.assertEqual(consumo.period_start("semana", now), monday)
    check.assertEqual(consumo.period_start("mes", now), january)
    check.assertIsNone(consumo.period_start("acumulado", now))
    check.assertEqual(consumo.period_start("semana", eve), monday)
    check.assertEqual(consumo.period_start("mes", eve), december)
    check.assertEqual(consumo.period_start("dia", eve), january - day)
    check.assertEqual(consumo.period_start("semana", january + 3 * day), january + 3 * day)
    with check.assertRaises(ValueError):
        consumo.period_start("anio", now)

    def pair(name, at, tokens):
        fields = usage_task(project, name, slots=2)
        operator = replace(founder, session_id="ses-anio-" + name)
        own = fundadores.start(key, **fields, slot_id="slot_1", session=operator, run_id=name,
                               maximum_tokens=tokens, margin=1, reason="Comprobar el calendario", now=at)
        lease = mercado.reserve_task(key, **fields, slot_id="slot_2", session=guest, now=at)
        fundadores.settle(key, session=operator, run_id=name, input_tokens=tokens,
                          cache_tokens=0, output_tokens=0, now=at + 1)
        mercado.release_task(key, session=operator, reservation_id=own["reservation_id"],
                             reason="Verificación terminada", now=at + 1)
        data = dict(run_id=name, revision=1, state="measured", tokens=tokens,
                    source="environment", final=True, corrected=False)
        delta = consumo.report_usage(key, session=guest, reservation_id=lease["reservation_id"],
                                     counters=data, now=at + 1)
        check.assertEqual(delta, tokens)

    for name, at, tokens in (("domingo", monday - 1, 10), ("lunes", monday, 20),
                             ("jueves", january - day, 30), ("viernes", january, 40),
                             ("fin", january + 2 * day, 50), ("siguiente", january + 3 * day, 60)):
        pair(name, at, tokens)

    def view(period, instant, runs, measured):
        totals = consumo.coverage(key, now=instant, period=period)
        check.assertEqual(totals["period_start"], consumo.period_start(period, instant))
        for group in ("founders", "volunteers"):
            counts = totals[group]
            check.assertEqual((counts["runs"], counts["measured"], counts["reconciled_runs"]),
                              (runs, measured, runs))
            check.assertEqual(counts["pending_runs"], 0)
        check.assertEqual(totals["unreported_reservations"], 0)
        check.assertEqual(totals["unreported"], dict(active=0, expired=0, released=0, superseded=0))

    for period, runs, measured in (("dia", 1, 30), ("semana", 2, 50), ("mes", 3, 60), ("acumulado", 3, 60)):
        view(period, eve, runs, measured)
    for period, runs, measured in (("dia", 1, 40), ("semana", 3, 90), ("mes", 1, 40), ("acumulado", 4, 100)):
        view(period, now, runs, measured)
    check.assertEqual(consumo.external_today([key], now=now)["measured"], 40)
    for period, runs, measured in (("dia", 1, 60), ("semana", 1, 60), ("mes", 3, 150), ("acumulado", 6, 210)):
        view(period, later, runs, measured)
    founder_month_boundary(admin, year)


def founder_month_boundary(admin, year):
    """La liquidación de diciembre conserva la retención abierta en enero."""
    from servidor.administracion.proyectos import activate
    from servidor.agentes import consumo, fundadores, mercado

    # Usar el diciembre siguiente para evitar el solapamiento de autorizaciones.
    december = int(datetime(year, 12, 1, tzinfo=UTC).timestamp())
    january = int(datetime(year + 1, 1, 1, tzinfo=UTC).timestamp())
    old_at, now = january - 1, january + 3600
    project = activate(user=admin, question="¿Qué mes cuenta la liquidación tardía?")
    key = project.pk
    founder = mercado.Session("propio-Atlas", "ses-mes-vieja", frozenset({"cost"}), 60, 10000)
    current = replace(founder, session_id="ses-mes-nueva")
    authorize_founders(admin, december, january + 2 * fundadores.DAY, 18000, 1_125_000)
    fundadores.start(key, **usage_task(project, "cierre"), slot_id="slot_1", session=founder, run_id="vieja",
                     maximum_tokens=40, margin=1, reason="Llamada de diciembre", now=old_at)
    fundadores.start(key, **usage_task(project, "inicio"), slot_id="slot_1", session=current, run_id="nueva",
                     maximum_tokens=50, margin=1, reason="Llamada de enero", now=now)
    month = consumo.coverage(key, period="mes", now=now)
    check.assertEqual(month["period_start"], january)
    check.assertEqual((month["founders"]["runs"], month["founders"]["measured"],
                       month["founders"]["pending_runs"]), (1, 0, 1))
    check.assertEqual(month["founder_reserved_tokens"], 51)
    check.assertEqual(consumo.coverage(key, period="mes", now=old_at)["founder_reserved_tokens"], 41)
    check.assertTrue(fundadores.settle(key, session=founder, run_id="vieja", input_tokens=40,
                                       cache_tokens=0, output_tokens=0, now=now))
    check.assertEqual(consumo.coverage(key, period="mes", now=now), month)
    total = consumo.coverage(key, now=now)
    check.assertEqual((total["founders"]["runs"], total["founders"]["measured"],
                       total["founders"]["reconciled_runs"], total["founders"]["pending_runs"]),
                      (2, 40, 1, 1))
    check.assertEqual(total["founder_reserved_tokens"], 51)


def unreported_groups(admin):
    """Las reservas sin parte pertenecen a un solo grupo incluso al vencer."""
    from servidor.administracion.proyectos import activate
    from servidor.agentes import consumo, mercado

    base = int(datetime(2026, 12, 20, tzinfo=UTC).timestamp())
    project = activate(user=admin, question="¿Cómo se reparten las reservas sin parte?")
    key = project.pk
    guest = mercado.Session("externo-grupos", "ses-grupos", frozenset({"cost"}), 60, 10000)
    liberada = usage_lease(project, "liberada", guest, base)
    vencida = usage_lease(project, "vencida", guest, base)
    sustituida = usage_lease(project, "sustituida", guest, base + 1)
    vigente = usage_lease(project, "vigente", guest, base + 1)
    edge = vencida["expires_at"]
    check.assertGreater(edge, base + 3)
    check.assertEqual(liberada["expires_at"], edge)
    check.assertEqual((sustituida["expires_at"], vigente["expires_at"]), (edge + 1, edge + 1))

    def groups(now, active, expired, released, superseded):
        view = consumo.coverage(key, now=now)
        check.assertEqual(view["unreported"], dict(active=active, expired=expired,
                                                  released=released, superseded=superseded))
        check.assertEqual(view["unreported_reservations"], 4)
        check.assertEqual(sum(view["unreported"].values()), view["unreported_reservations"])
        check.assertEqual(view["volunteers"]["runs"], 0)

    mercado.release_task(key, session=guest, reservation_id=liberada["reservation_id"],
                         reason="Sin llamada", now=base + 1)
    groups(base + 1, active=3, expired=0, released=1, superseded=0)
    mercado.publish_task(key, project.root_id, actor_id="ensayo", task_id="sustituida", role="check",
                         skill="cost", target_version="V2", estimated_minutes=5, estimated_tokens=2,
                         priority=1, reason="Actualización", previous_version="t1")
    groups(base + 2, active=2, expired=0, released=1, superseded=1)
    groups(edge - 1, active=2, expired=0, released=1, superseded=1)
    groups(edge, active=1, expired=1, released=1, superseded=1)
    groups(edge + 1, active=0, expired=3, released=1, superseded=0)


def source_attribution(admin):
    """La rectificación cambia el origen vigente y conserva el corte previo."""
    from pruebas.mercado_case import join_session
    from servidor.administracion.proyectos import activate
    from servidor.agentes import consumo, mercado
    from servidor.agentes.models import UsageReport
    from servidor.investigacion.acciones import timeline

    base = int(datetime(2026, 12, 20, tzinfo=UTC).timestamp())
    project = activate(user=admin, question="¿Qué procedencia cuenta tras rectificar?")
    key = project.pk
    guest = mercado.Session("externo-origen", "ses-origen", frozenset({"cost"}), 60, 10000)
    join_session(key, project.root_id, guest)
    one = usage_lease(project, "entorno", guest, base)
    two = usage_lease(project, "kit", guest, base)
    first = dict(run_id="uno", revision=1, state="measured", tokens=900,
                 source="environment", final=True, corrected=False)
    second = dict(first, run_id="dos", tokens=40, source="kit")

    def report(lease, data, at):
        return consumo.report_usage(key, session=guest, reservation_id=lease["reservation_id"],
                                    counters=data, now=at)

    def verify(now, source, tokens):
        cut = timeline(key).last().sequence
        snapshot = consumo.coverage_at_cut(key, cut)
        view = consumo.coverage(key, now=now)
        sources = view["by_source"]
        check.assertEqual(set(sources), {source, "kit"})
        check.assertEqual((sources[source]["measured"], sources[source]["reconciled_runs"]), (tokens, 1))
        check.assertEqual(sources["kit"]["measured"], 40)
        total = tokens + 40
        check.assertEqual(sum(group["measured"] for group in sources.values()), total)
        check.assertEqual(view["volunteers"], dict(runs=2, measured=total, estimated=0, unknown_runs=0,
                                                   pending_runs=0, measured_runs=2, estimated_runs=0,
                                                   reconciled_runs=2))
        check.assertEqual(snapshot["by_source"], sources)
        check.assertEqual(snapshot["volunteers"], view["volunteers"])
        check.assertEqual(consumo.totals(key), dict(runs=2, measured=total, estimated=0,
                                                   unknown_runs=0, pending_runs=0))
        check.assertEqual(consumo.external_today([key], now=now), view["volunteers"])
        check.assertEqual(consumo.coverage(key, period="dia", now=now)["volunteers"], view["volunteers"])
        return cut, snapshot, view

    check.assertEqual(report(one, first, base + 1), 900)
    check.assertEqual(report(two, second, base + 1), 40)
    cut, before, _ = verify(base + 1, "environment", 900)
    correction = dict(first, revision=2, tokens=700, source="adapter", corrected=True)
    check.assertEqual(report(one, correction, base + 2), -200)
    current = verify(base + 2, "adapter", 700)
    check.assertEqual(consumo.coverage_at_cut(key, cut), before)
    check.assertEqual(report(one, first, base + 2), 0)
    check.assertEqual(UsageReport.objects.filter(reservation__project_id=key).count(), 3)
    check.assertEqual(verify(base + 2, "adapter", 700), current)


def periods(browser, admin, *, capture=None):
    """Vista 22. Autorizaciones en ambos lados de tres límites de calendario."""
    from servidor.administracion.observatorio import dashboard, record_sample
    from servidor.administracion.proyectos import activate
    from servidor.agentes import consumo, fundadores, mercado
    from servidor.investigacion.acciones import timeline

    today = int(datetime(2026, 12, 17, tzinfo=UTC).timestamp())
    week, month = today - 3 * fundadores.DAY, today - 16 * fundadores.DAY
    end = today + 2 * fundadores.DAY + 123
    project, other = [activate(user=admin, question=f"¿Qué recursos requiere el ensayo {i}?") for i in (1, 2)]
    key = project.pk
    url = f"/gestion/p/{key}/"
    founder = mercado.Session("propio-Atlas", "ses-f", frozenset({"cost"}), 60, 10000)
    guest = replace(founder, agent_id="externo", session_id="ses-e")

    def panel(phase, now, period="dia"):
        pages = {}
        with patch.object(fundadores, "time", return_value=now), patch.object(mercado, "time", return_value=now):
            for lang in ("es", "en"):
                response = browser.get(url, {"desde": 0, "hasta": 1, "consumo": period},
                                       HTTP_ACCEPT_LANGUAGE=lang)
                check.assertEqual(response.status_code, 200)
                check.assertIn("no-store", response["Cache-Control"])
                page = response.content.decode()
                check.assertIn("Participación externa" if lang == "es" else "External participation", page)
                check.assertIn("Cobertura de tokens del proyecto" if lang == "es" else "Project token coverage", page)
                for private in ("propio-Atlas", "ses-e", "medicion-privada"):
                    check.assertNotIn(private, page)
                if capture:
                    capture(phase, lang, response)
                pages[lang] = page
        return pages

    def task(room, uid):
        mercado.publish_task(room.pk, room.root_id, actor_id="ensayo", task_id=uid, role="check",
                             skill="cost", target_version="V1", estimated_minutes=5, estimated_tokens=2,
                             priority=1, reason="Comparar dos orígenes", slots=2)
        return dict(task_id=uid, role="check", task_version="t1")

    def pair(room, uid, at, own):
        fields = task(room, uid)
        operator = replace(founder, session_id="ses-f-" + uid)
        own_lease = fundadores.start(room.pk, **fields, slot_id="slot_1", session=operator, run_id=uid,
                                     maximum_tokens=own, margin=1, reason="Comprobar una fuente", now=at)
        lease = mercado.reserve_task(room.pk, **fields, slot_id="slot_2", session=guest, now=at)
        fundadores.settle(room.pk, session=operator, run_id=uid, input_tokens=own,
                          cache_tokens=0, output_tokens=0, now=at+1)
        mercado.release_task(room.pk, session=operator, reservation_id=own_lease["reservation_id"],
                             reason="Verificación terminada", now=at+1)
        return dict(session=guest, reservation_id=lease["reservation_id"])

    def report(room, lease, run, tokens, *, state="measured", final=True, source="environment", revision=1):
        data = dict(run_id=run, revision=revision, state=state, tokens=tokens, source=source,
                    final=final, corrected=False)
        return consumo.report_usage(room.pk, **lease, counters=data)

    check.assertIsNone(project.settings_snapshot["budget"]["daily_founder_tokens"])
    check.assertIsNone(fundadores.summary(user=admin, now=month-2)["daily_founder_tokens"])
    panel("empty", month-2)
    authorize_founders(admin, month-2, end, 18000, 1_125_000)
    # Si la liquidación a medianoche desplazara la llamada, cambiarían ambos totales.
    for i, at in enumerate((month-1, month, week-1, week, today-1, today)):
        lease = pair(project, f"par-{i}", at, 300 if i == 5 else 10 * (i+1))
        if i < 5:
            report(project, lease, f"otra-{i}", i+1, source="adapter")
    second = pair(other, "extranjera", today+2, 300)
    report(other, second, "externa-otra", 888)
    with check.assertRaises(PermissionDenied):
        report(other, lease, "otra-sala", 1)
    check.assertEqual(consumo.coverage(other.pk, now=today+4, period="dia")["volunteers"]["measured"], 888)
    check.assertEqual(fundadores.summary(user=admin, now=today+4)["confirmed_tokens"], 600)

    if capture is None:
        with transaction.atomic():
            delivery_identity(admin, project, lease, other, second, today + 4)
            transaction.set_rollback(True)

    uid = "medicion-privada"
    report(project, lease, uid, 6000, state="estimated", source="kit", final=False)
    estimate = panel("estimate", today+4)
    check.assertIn("1 ejecución · Sin medición · 6.000 tokens estimados", estimate["es"])
    check.assertIn("Tokens estimados</dt><dd>6.000", estimate["es"])
    check.assertIn("Estimated tokens</dt><dd>6,000", estimate["en"])
    report(project, lease, uid, 5400, revision=2, final=False)
    provisional = panel("provisional", today+5)
    check.assertIn("1 ejecución · 5.400 tokens medidos", provisional["es"])
    check.assertIn("De ellas, con medición provisional</dt><dd>1", provisional["es"])
    check.assertIn("Por conciliar</dt><dd>1", provisional["es"])
    check.assertNotIn("Kit externo", provisional["es"])
    for _ in range(2):
        check.assertEqual(report(project, lease, uid, 5400, revision=3), 0)
    settled = consumo.coverage(key, now=today+6, period="dia")["volunteers"]
    check.assertEqual((settled["runs"], settled["measured"], settled["pending_runs"]), (1, 5400, 0))
    correction = dict(run_id=uid, revision=4, state="measured", source="environment", tokens=1234,
                      final=True, corrected=True)
    for delta in (-4166, 0):
        check.assertEqual(consumo.report_usage(key, **lease, counters=correction), delta)
    instant = datetime.fromtimestamp(today + 6, UTC)
    combined = dashboard([project, other], user=admin, now=instant)["external"]
    check.assertEqual((combined["measured"], combined["reconciled_runs"]), (1234 + 888, 2))
    # Una factura de infraestructura no modifica ninguno de los dos contadores.
    def tokens():
        fund = fundadores.summary(user=admin, now=today + 6)
        room = consumo.coverage(key, now=today + 6, period="dia")
        return fund["confirmed_tokens"], room["volunteers"]["measured"]

    check.assertEqual(tokens(), (600, 1234))
    with transaction.atomic():
        record_sample(key, user=admin, reading_id="infra-prueba", start=datetime.fromtimestamp(month, UTC),
                      source="Lectura local ficticia", storage=dict(quota_mib=1024, used_mib=256),
                      charges=[dict(ref="aloj-1", category="hosting", cents=12500,
                                    basis="Prorrateo ficticio del alojamiento")], complete=True)
        board = dashboard([project, other], user=admin, now=instant)
        check.assertEqual(tokens(), (600, 1234))
        check.assertEqual(board["external"], combined)
        infrastructure, = board["resources"]
        check.assertEqual(infrastructure["project"].pk, key)
        detail = infrastructure["report"]
        check.assertEqual((detail["complete"], detail["partial"]), (True, False))
        check.assertEqual((detail["amount"], detail["average"]), (Decimal("125"), None))
        check.assertEqual([line["euros"] for line in detail["lines"]], [Decimal("125")])
        transaction.set_rollback(True)
    check.assertEqual(dashboard([project, other], user=admin, now=instant)["resources"], [])
    check.assertFalse(timeline(key).filter(kind="admin.resources").exists())
    for room in (project, other):
        check.assertEqual(consumo.coverage(room.pk, now=today + 6, period="dia")["founders"]["measured"], 300)
    for period, start, runs, own, external in (
            ("dia", today, 1, 300, 1234), ("semana", week, 3, 390, 1243),
            ("mes", month, 5, 440, 1248), ("acumulado", None, 6, 450, 1249)):
        totals = consumo.coverage(key, now=today+6, period=period)
        check.assertEqual(totals["period_start"], start)
        for group, value in (("founders", own), ("volunteers", external)):
            counts = totals[group]
            check.assertEqual((counts["runs"], counts["measured"], counts["reconciled_runs"]),
                              (runs, value, runs))
            check.assertEqual(counts["pending_runs"], 0)
        check.assertEqual(sum(v["measured"] for v in totals["by_source"].values()), external)
        pages = panel(period, today+6, period)
        check.assertIn(f"Total de tokens medidos · {own + external:,}".replace(",", "."), pages["es"])
        check.assertIn(f"Total measured tokens · {own + external:,}", pages["en"])
        check.assertIn("600 medidos", pages["es"])
        check.assertNotIn("17.400</strong> / 18.000", pages["es"])
        check.assertNotIn("17,400</strong> / 18,000", pages["en"])
        check.assertNotIn('<strong>1.125</strong>', pages["en"])
        check.assertNotIn('Credits for the period', pages["en"])
        check.assertIn('Provider availability', pages['en'])
        check.assertIn('Disponibilidad del proveedor', pages['es'])
        check.assertNotIn('Disponibilidad del proveedor', pages['en'])
        doc = parse_html(pages["es"])
        check.assertEqual(language_destination(doc), url + f"?desde=0&hasta=1&consumo={period}")
        nav, = elements(doc, "nav", **{"class": "usage-period"})
        check.assertEqual({dict(link.attributes)["href"] for link in elements(nav, "a")},
                          {f"?desde=0&hasta=1&consumo={p}#participacion"
                           for p in ("dia", "semana", "mes", "acumulado")})
        selected, = elements(nav, "a", **{"aria-current": "page"})
        check.assertIn(f"consumo={period}#", dict(selected.attributes)["href"])
    check.assertEqual(consumo.totals(key)["measured"], 1249)
    for values in ("anual", "dia&consumo=mes", ""):
        check.assertEqual(browser.get(url + "?consumo=" + values).status_code, 404)

    def reserve(name, instant):
        return mercado.reserve_task(key, **task(project, name), slot_id="slot_1", session=guest, now=instant)

    def ref(lease):
        return dict(session=guest, reservation_id=lease["reservation_id"])

    # No confundir la fecha de renovación con la de la reserva original.
    from pruebas.mercado_case import join_session, save_work
    join_session(key, project.root_id, guest)
    first = reserve("renovar", today+10)
    save_work(key, guest, first, "fuente", "Una fuente revisada", today+11)
    renewed = mercado.renew_reservation(key, **ref(first), presence="working",
                                        progress="fuente", now=first["expires_at"]-1)
    check.assertEqual(renewed["reservation_id"], first["reservation_id"])
    check.assertGreater(renewed["expires_at"], first["expires_at"])
    check.assertEqual(consumo.coverage(key, now=first["expires_at"])["unreported"]["active"], 1)
    expires = renewed["expires_at"]
    # La misma plaza sigue ocupada en el límite original y se libera en el nuevo.
    with transaction.atomic():
        retry = dict(task_id="renovar", role="check", task_version="t1", slot_id="slot_1",
                     session=guest, previous_reservation_id=first["reservation_id"])
        with check.assertRaises(Rejected) as taken:
            mercado.reserve_task(key, **retry, now=first["expires_at"])
        check.assertEqual(taken.exception.error["code"], "slot_taken")
        replacement = mercado.reserve_task(key, **retry, now=expires)
        check.assertNotEqual(replacement["reservation_id"], first["reservation_id"])
        transaction.set_rollback(True)
    released = reserve("liberar", expires)
    mercado.release_task(key, **ref(released), reason="Sin llamada", now=expires)
    reserve("activa", expires+1)
    states = consumo.coverage(key, now=expires+1, period="dia")
    check.assertEqual(states["unreported"], dict(active=1, expired=1, released=1, superseded=0))
    check.assertEqual(states["unreported_reservations"], 3)
    check.assertEqual(states["volunteers"]["runs"], 1)
    check.assertEqual(states["volunteers"]["measured"], 1234)
    for _ in range(2):
        check.assertEqual(report(project, ref(first), "tardia", None, state="unknown", source=None, final=False), 0)
        late = consumo.coverage(key, now=expires+2, period="dia")
        check.assertEqual(late["unreported"], dict(states["unreported"], expired=0))
        check.assertEqual(late["unreported_reservations"], 2)
        check.assertEqual(late["by_source"]["unknown"]["pending_runs"], 1)
        counts = late["volunteers"]
        check.assertEqual((counts["runs"], counts["unknown_runs"], counts["pending_runs"], counts["measured"]),
                          (2, 1, 1, 1234))
    report(project, lease, "cero", 0, source="adapter")
    report(project, lease, "calculo", 33, state="estimated", source="agent")
    report(project, lease, "local", 1, source="kit")
    reserve("sustituida", expires+2)
    mercado.publish_task(key, project.root_id, actor_id="ensayo", task_id="sustituida", role="check",
                         skill="cost", target_version="V2", estimated_minutes=5, estimated_tokens=2,
                         priority=1, reason="Actualización", previous_version="t1")
    mixed = panel("mixed", expires+2)
    check.assertIn("Activas</dt><dd>1", mixed["es"])
    check.assertIn("Con tarea o insumos sustituidos</dt><dd>1", mixed["es"])
    sources = consumo.coverage(key, now=expires+2, period="dia")["by_source"]
    for source, value in (("adapter", 0), ("kit", 1)):
        check.assertEqual((sources[source]["runs"], sources[source]["measured"]), (1, value))
        check.assertIn(f"1 run · {value} measured token", mixed["en"])
        check.assertIn(f"1 ejecución · {value} token", mixed["es"])
    check.assertEqual(fundadores.summary(user=admin, now=end-fundadores.DAY-1)["status"], "active")
    check.assertEqual(fundadores.summary(user=admin, now=end-fundadores.DAY)["status"], "expiring")
    panel("expiring", end-1, "acumulado")
    expired = panel("expired", end, "acumulado")
    check.assertIn("Consumo al cierre", expired["es"])
    check.assertIn("Usage at close", expired["en"])
    closing = fundadores.summary(user=admin, now=end)["closing"]
    for lang, separator, obsolete in (("es", ".", "1,12425"), ("en", ",", "1.12425")):
        amounts = "{available_tokens:,}</strong> / {daily_founder_tokens:,}".format(**closing)
        check.assertNotIn(amounts.replace(",", separator), expired[lang])
        check.assertNotIn(obsolete, expired[lang])
    before = timeline(key).count()
    with patch.object(fundadores, "time", return_value=end), patch.object(mercado, "time", return_value=end):
        english = switch_language(browser, parse_html(expired["es"]), "en")
        spanish = switch_language(browser, parse_html(english), "es")
        check.assertIn("Consumo al cierre", spanish)
        check.assertEqual(language_destination(parse_html(spanish)), url+"?desde=0&hasta=1&consumo=acumulado")
    check.assertEqual(timeline(key).count(), before)

    # El límite de prueba se retiene entero, después se gasta. Un exceso
    # posterior se lee por su valor real aunque la barra ya esté llena.
    browser.cookies.pop(LANGUAGE_COOKIE_NAME)
    external = consumo.totals(key)
    for i, (run, final) in enumerate(((uid, 100), ("tope-1", 101))):
        at = end + i * fundadores.DAY
        authorize_founders(admin, at, at + fundadores.DAY, 100, 100)
        name = f"tope-{i}"
        operator = replace(founder, session_id=name)
        fundadores.start(key, **task(project, name), session=operator, run_id=run, slot_id="slot_1",
                         maximum_tokens=99, margin=1, reason="Consumo pendiente", now=at)
        if i == 0:
            held = panel("held", at)
            check.assertIn("100 reservados", held["es"])
            check.assertIn("Tokens reservados sin medición · 100", held["es"])
            check.assertIn("0 medidos", held["es"])
            check.assertIn("Las llamadas por conciliar no dejan margen para nuevos cargos", held["es"])
        fundadores.settle(key, session=operator, run_id=run, input_tokens=final, output_tokens=0,
                          cache_tokens=0, now=at+1)
        phase = "suspended" if i else "exhausted"
        pages = panel(phase, at+1)
        check.assertIn(f'data-status="{phase}"', pages["es"])
        check.assertIn(f"{final} measured", pages["en"])
        check.assertEqual(consumo.totals(key), external)
    authorize_founders(admin, end + 2 * fundadores.DAY, end + 3 * fundadores.DAY, 0, 0)
    zero = panel("zero", end + 2 * fundadores.DAY)
    check.assertNotIn("El tope diario autorizado es cero", zero["es"])
    check.assertNotIn("<meter ", zero["es"])


if __name__ == "__main__":
    root = Path(sys.argv[1])
    setup(root)
    if sys.argv[2:] == ["--seguimiento"]:
        tracking_usage(root)
    else:
        exercise(root)
