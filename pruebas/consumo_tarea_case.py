"""I16. Una tarea de La Horda en dos sesiones por participante y dos procesos locales."""

from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import json
from multiprocessing import get_context
from pathlib import Path
import sqlite3
import tempfile
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.core.exceptions import PermissionDenied
from django.db import connection, transaction

from kit import ensayo
from kit.nucleo import instalar, limites
from kit.nucleo.contadores import counters
from kit.nucleo.reservas import SharedBudget
from pruebas.participacion_case import Participant
from pruebas.portal_case import check, reconnect, setup
from pruebas.round_case import sample_admin
from pruebas.test_kit_reservas import FULL, reserve


TASK = "task_cost"
# El domingo termina el día, la semana, el mes y la autorización del fondo.
START = datetime(2030, 3, 31, 23, 59, tzinfo=UTC)
NOW = int(START.timestamp())
MIDNIGHT = NOW + 60
GRANT = limites.Grant(mode="one_off", selection="autonomous", authorized=True, token_limit=2000,
                      starts_at=START, ends_at=START + timedelta(hours=1), tasks=frozenset({TASK}))
PROBE_SPOT = dict(role="check", slot_id="slot_1", task_version="t1")


def founder_run():
    from servidor.agentes.participacion import FounderRun

    return FounderRun(TASK, "t1", "check", "slot_1", "local-1", 400, 100, "Verificar la unidad")


def publish(project, task=TASK, previous=None, *, skill="cost"):
    from servidor.agentes.mercado import publish_task

    return publish_task(project.pk, project.root_id, task_id=task, actor_id="ensayo", role="check",
                        skill=skill, priority=1, estimated_minutes=10, estimated_tokens=5000,
                        reason="Contrastar la unidad de la tarifa", target_version="V1", previous_version=previous)


def read(key, until=None):
    from servidor.administracion.observatorio import task_usage

    return task_usage(key, TASK, "t1", user=sample_admin(), until=until)


def costs(key, until=None):
    from servidor.administracion.observatorio import overview

    data = overview(key, user=sample_admin(), until=until)["resources"]
    check.assertIsNone(data["average"])
    check.assertTrue(data["complete"])
    check.assertEqual(len(data["charges"]), 2)
    return data["amount"]


def check_observation(key, reference):
    """Las lecturas del corte sobreviven a las correcciones, sin consultar la muestra."""
    from servidor.administracion.observatorio import observe

    def read_only(execute, sql, params, many, context):
        check.assertTrue(sql.lstrip().upper().startswith("SELECT"), sql)
        for name in ("studyprotocol", "studychoice", "trialstart", "agentreportconsent"):
            check.assertNotIn(name, sql.lower())
        return execute(sql, params, many, context)

    with connection.execute_wrapper(read_only):
        report = observe(key, cut=reference["cut"])
    check.assertEqual(report["coverage"], {k: reference[k] for k in report["coverage"]})
    groups = reference["founders"], reference["volunteers"]
    if any(group["measured_runs"] for group in groups):
        check.assertEqual(report["measured_tokens"], sum(group["measured"] for group in groups))
    else:
        check.assertIsNone(report["measured_tokens"])
    for private in ("study", "session_id", "agent_id", "run_id", "reservation_id", "request_id"):
        check.assertNotIn(private, json.dumps(report))
    return report


def close(person, progress, measured, pending):
    person.action("save_progress", reservation_id=person.rid, progress_id=progress, pending=[],
                  finding="Tarifa de 2029", doubt="¿Sigue vigente?", source_ids=[],
                  next_step="Comprobar el calendario", reason="Fin del turno")
    person.action("release_task", reservation_id=person.rid, progress_id=progress)
    person.close_session(tokens=dict(confirmed=measured, pending=pending, source="agent"), progress_id=progress)


def exercise(folder):
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import AnonymousUser
    from pruebas.observatorio_case import sample
    from pruebas.structure_case import debate
    from servidor.administracion.observatorio import task_usage
    from servidor.administracion.proyectos import activate
    from servidor.agentes import consumo, fundadores
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.telemetria.protocolo import example_protocol
    from servidor.telemetria.registro import register_protocol

    # Crear el titular antes de registrar las cuentas sin privilegios.
    # Tras reiniciar hay que recuperar la misma identidad administrativa.
    admin = get_user_model().objects.create_superuser(username="titular-consumo")
    check.assertEqual(admin.pk, sample_admin().pk)
    project = activate(user=admin, question="¿Cuánto cuesta un turno de ensayo?")
    key, event = project.pk, project.root_id
    protocol = example_protocol()
    protocol["population"]["event_ids"] = [event]
    study = register_protocol(project_id=key, document=protocol, author_id="ensayo",
                              reason="Relevo en P1", changed_analyses="Consumo", expected_revision=0)
    debate(project, event, "Distinguir el turno de la hora")
    task = publish(project)
    with check.assertRaises(PermissionDenied):
        task_usage(key, TASK, "t1", user=AnonymousUser())
    check.assertIsNone(read(key, task.sequence - 1))
    check.assertIsNone(task_usage(key, TASK, "t2", user=admin))
    check.assertIsNone(task_usage(key, "otra", "t1", user=admin))
    # La lectura de proyecto trae dos cargos y una copia del primero.
    check.assertEqual(sample(project, admin), sample(project, admin))
    check.assertEqual(costs(key), Decimal("12.00"))
    with check.assertRaisesRegex(ValueError, "Cargo contradictorio"):
        sample(project, admin, charges=[dict(ref="a", category="hosting", cents=n, basis="Sala") for n in (1, 2)])

    files = ensayo.artifacts()
    resources, trust = ensayo.publish(folder, files)
    profile = instalar.select_kit(json.loads(files[instalar.BASE + "catalogo.json"]), instalar.PROFILE)
    atlas = Participant(resources, trust, folder / "atlas", "Atlas")
    sol = Participant(resources, trust, folder / "sol", "Sol")
    check.assertNotEqual(atlas.agent_id, sol.agent_id)
    identities = {name: "sim-" + name for name in fundadores.PROFILES}
    identities["Atlas"] = atlas.agent_id
    rates = {fundadores.PROFILES["Atlas"]: dict(version="ensayo", input=1, cache=0, output=2)}
    fundadores.connect(user=admin, identities=identities, daily_tokens=2000, period_start=NOW,
                       period_end=MIDNIGHT, included_micros=4000, rates=rates,
                       included_only=True, reason="Presupuesto ficticio", now=NOW)
    clock = lambda: NOW
    host = ConnectedTrial(key, event, clock=clock)
    run = founder_run()
    atlas.enter(host, "rest", clock, profile, TASK, run=run)
    first = dict(session=atlas.session, run_id=run.run_id, input_tokens=240, cache_tokens=10, output_tokens=50)
    check.assertTrue(fundadores.settle(key, **first, now=NOW))
    # Otra llamada sobre la misma plaza sigue sin liquidar al cerrar la sesión.
    held = fundadores.start(key, **atlas.spot, session=atlas.session, run_id="pendiente", maximum_tokens=90,
                            margin=10, reason="Revisar la duración", now=NOW)
    check.assertEqual(held["reservation_id"], atlas.rid)
    # Reservar en el segundo proyecto mientras cada sesión sigue abierta.
    twin, twin_founder = prepare_twin(project, admin, atlas)
    close(atlas, "atlas-1", 300, 100)

    lease = sol.enter(host, "mcp", clock, profile, TASK, study_version=study.version)
    check.assertEqual(lease["handoff"]["progress_id"], "atlas-1")
    owner = dict(agent_id=sol.agent_id, session_id=sol.session.session_id)
    book = SharedBudget.create(folder / "sol-uso.db", limit=2000, margin=100,
                               agents=[sol.agent_id], clock=lambda: START)
    local = limites.Session(GRANT, book.clock)
    check.assertTrue(local.start(FULL, trigger="person").allowed)
    for uid, maximum, state, tokens, source in (
        ("local-1", 800, "measured", 640, "environment"),
        ("aproximada", 200, "estimated", 150, "kit"),
        ("sin-dato", 180, "unknown", None, None),
    ):
        check.assertTrue(reserve(book, uid, maximum, owner, session=local,
                                 expiry=START + timedelta(minutes=10)).allowed)
        book.report(uid, **owner, revision=1, state=state, tokens=tokens, source=source, final=state == "measured")
        data = counters(book.history(uid, **owner)[0])
        check.assertEqual(consumo.report_usage(key, session=sol.session, reservation_id=sol.rid,
                                              counters=data, now=NOW), 640 if uid == "local-1" else 0)
    guest = reserve_twin_guest(twin, sol)
    close(sol, "sol-1", 640, 380)
    sol_counters = counters(book.history("local-1", **owner)[0])
    check_pause_isolation(project, admin, atlas, sol, sol_counters, twin, twin_founder, guest)
    twin_reference = twin_snapshot(twin.pk, admin)
    before = read(key)
    check.assertEqual((before["task_id"], before["task_version"], before["question_id"]), (TASK, "t1", "P1"))
    check.assertEqual((before["spent_micros"], before["reserved_micros"], before["founder_reserved_tokens"]),
                      (340, 200, 100))
    check.assertEqual((before["founders"]["measured"], before["founders"]["pending_runs"]), (300, 1))
    check.assertEqual(before["volunteers"], dict(runs=3, measured=640, measured_runs=1, estimated=150,
                                                estimated_runs=1, unknown_runs=1, reconciled_runs=1, pending_runs=2))
    check.assertEqual(before["unreported_reservations"], 0)
    original_reading = check_observation(key, before)
    check.assertEqual((book.balance()["pending"], book.balance()["available"]), (380, 880))
    for value in (atlas.agent_id, sol.agent_id, sol.session.session_id, atlas.rid, sol.rid, "local-1"):
        check.assertNotIn(value, str(before))
    connection.close()
    child = get_context("spawn").Process(target=restart, args=(
        folder, resources, trust, key, event, study.version, before["cut"], twin.pk, twin_reference))
    child.start()
    child.join(timeout=30)
    if child.is_alive():
        child.kill()
        child.join()
        check.fail("La reconexión no terminó")
    check.assertEqual(child.exitcode, 0)
    child.close()
    check.assertEqual(check_observation(key, before), original_reading)
    check.assertEqual(read(key, before["cut"]), before)
    check.assertEqual(costs(key), costs(key, before["cut"]))
    # La reconexión y las conciliaciones del principal no alteran el homónimo.
    check.assertEqual(twin_snapshot(twin.pk, admin), twin_reference)
    check_shared_leaf_usage(admin)


def restart(folder, resources, trust, key, event, version, cut, twin_key, twin_expected=None):
    """Reabrir desde disco sin heredar la memoria del anfitrión ni los participantes."""
    reconnect(folder)
    from django.urls import resolve
    from servidor.administracion.observatorio import tracking_usage
    from servidor.agentes import consumo, fundadores, mercado
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.acciones import timeline
    from servidor.telemetria import muestra

    admin = sample_admin()
    # La reanudación persiste en disco: ambos proyectos siguen activos en el proceso nuevo.
    check.assertIs(project_active(key), True)
    check.assertIs(project_active(twin_key), True)
    rows = timeline(key)
    now = NOW + 30
    host = ConnectedTrial(key, event, clock=lambda: now)
    clock = lambda: datetime.fromtimestamp(now, UTC)
    book = SharedBudget(folder / "sol-uso.db", clock=clock)
    before = read(key, cut)
    fund = fundadores.summary(user=admin, now=now)
    local = book.balance()
    sample = muestra.report(key, user=admin, version=version, until=cut)["groups"]
    check.assertEqual(sample["fundadores"]["measured_tokens"], 300)
    check.assertEqual(sample["voluntarios"]["by_source"], before["by_source"])
    check.assertEqual(sample["voluntarios"]["partial"], 1)
    check.assertEqual(before["volunteers"], consumo.coverage(key, now=now)["volunteers"])
    check.assertEqual((fund["spent_micros"], fund["reserved_micros"]), (340, 400))
    check.assertEqual((local["measured"], local["estimated"], local["pending"]), (640, 150, 380))
    # El homónimo ya existía antes del corte: su reserva de fundador sigue retenida.
    twin_reference = twin_snapshot(twin_key, admin)
    check_twin(twin_reference)
    if twin_expected is not None:
        check.assertEqual(twin_reference, twin_expected)

    def resume(lease, name, transport, founder=None):
        old = lease.data
        person = Participant(resources, trust, folder / name.lower(), alias=name, expected_agent_id=lease.actor_id)
        person.host, person.transport = host, transport
        sid = person.open_session()
        check.assertNotEqual(sid, old["session_id"])
        person.session = mercado.Session(person.agent_id, sid, frozenset({"cost"}), 60, 16000,
                                         questions=frozenset({"P1"}))
        grant = replace(GRANT, selection="manual", starts_at=clock(), token_limit=None)
        person.local = limites.Session(grant, clock)
        env = limites.Environment(frozenset({"one_off", "duration_limit", "token_measurement_end_only"}))
        check.assertTrue(person.local.start(env, trigger="person").allowed)
        person.local.select(TASK)
        person.join_channel(task_id=TASK, founder=founder,
                            authorize=lambda op, **kw: person.local.permits(env, TASK, op, **kw))
        check.assertNotEqual(person.link, old["tracking_url"])
        offer = person.action("select_task", task_id=TASK, known_task_version="t1")
        check.assertEqual((offer["task_id"], offer["task_version"], offer["channel_id"]), (TASK, "t1", event))
        original = tracking_usage(key, resolve(old["tracking_url"]).kwargs["tracking_id"], user=admin)
        current = tracking_usage(key, resolve(person.link).kwargs["tracking_id"], user=admin)
        check.assertEqual(original["declared"]["confirmed"], 300 if founder else 640)
        check.assertIsNone(current["declared"])
        check.assertEqual(current["by_source"], {})
        return person, replace(person.session, session_id=old["session_id"])

    own, guest = rows.filter(kind="market.reserve")
    check_booking_cuts(key, rows, own, guest)

    def check_tracking(reference):
        # Cada enlace original conserva el cierre O12 aunque después cambie el consumo medido.
        for lease, group, declared in ((own, "founders", 300), (guest, "volunteers", 640)):
            uid = resolve(lease.data["tracking_url"]).kwargs["tracking_id"]
            usage = tracking_usage(key, uid, user=admin, until=reference["cut"])
            check.assertEqual((usage["cut"], usage["declared"]["confirmed"]), (reference["cut"], declared))
            for field in ("measured", "estimated", "pending_runs", "unknown_runs"):
                check.assertEqual(sum(row[field] for row in usage["by_source"].values()), reference[group][field])
            if group == "volunteers":
                check.assertEqual(usage["by_source"], reference["by_source"])

    check_tracking(before)
    run = founder_run()
    atlas, original = resume(own, "Atlas", "mcp", run)
    sol, previous = resume(guest, "Sol", "rest")
    check.assertFalse(host.authorized_sessions(version))
    decision = sol.action("set_study_choice", study_protocol_version=version, decision="declined")
    check.assertFalse(decision["in_sample"])
    after = read(key)
    check.assertGreater(after["cut"], cut)
    check.assertEqual(after, dict(before, cut=after["cut"]))
    check.assertEqual(costs(key, cut), costs(key))
    check.assertEqual(muestra.report(key, user=admin, version=version)["groups"], sample)
    check.assertEqual((fundadores.summary(user=admin, now=now), book.balance()), (fund, local))
    check.assertEqual(rows.filter(kind="usage.declared").count(), 2)
    show_comparison(key, before, after, local, book.balance())

    owner = dict(agent_id=sol.agent_id, session_id=previous.session_id)
    booking = dict(session=previous, reservation_id=guest.data["reservation_id"], now=now)
    check_replays(key, atlas, original, sol, booking, book, owner)
    check.assertEqual((fundadores.summary(user=admin, now=now), book.balance()), (fund, local))
    close(sol, "sol-2", 0, 0)

    check_period_cuts(key, now, before)
    now = MIDNIGHT + 60
    booking["now"] = now
    closing = fundadores.summary(user=admin, now=now)["closing"]
    check.assertEqual((closing["spent_micros"], closing["reserved_micros"], closing["available_micros"]),
                      (340, 400, 3260))
    check.assertEqual((closing["confirmed_tokens"], closing["reserved_tokens"]), (300, 200))
    # Ya venció el fondo, pero no han llegado ni la liquidación ni la revisión externa.
    check_period_cuts(key, MIDNIGHT, before)

    # Una medición posterior sustituye la estimación. El máximo retenido de
    # la otra llamada externa queda pendiente en el equipo de Sol.
    settlement = dict(session=original, run_id="pendiente", input_tokens=50, cache_tokens=10, output_tokens=10)
    check.assertTrue(fundadores.settle(key, **settlement, now=now))
    settled = read(key)
    check.assertFalse(fundadores.settle(key, **settlement, now=now))
    with check.assertRaises(ValueError):
        fundadores.settle(key, **dict(settlement, output_tokens=11), now=now)
    check.assertEqual(read(key), settled)
    # Las dos conciliaciones tienen la misma hora UTC, pero cortes distintos.
    check.assertEqual((settled["spent_micros"], settled["reserved_micros"], settled["founder_reserved_tokens"]),
                      (410, 0, 0))
    check.assertEqual((settled["volunteers"], settled["by_source"]), (before["volunteers"], before["by_source"]))
    check_period_cuts(key, now, settled)
    check.assertEqual(book.report("aproximada", **owner, revision=2, state="measured", tokens=123,
                                  source="adapter", final=True), 123)
    estimate, measured = [counters(row) for row in book.history("aproximada", **owner)]
    for payload, delta in ((measured, 123), (estimate, 0), (measured, 0)):
        check.assertEqual(consumo.report_usage(key, **booking, counters=payload), delta)
    final = read(key)
    check.assertEqual(final["cut"], settled["cut"] + 1)
    check.assertEqual(final["founders"], settled["founders"])
    check.assertEqual(read(key, settled["cut"]), settled)
    check_observation(key, settled)
    check.assertEqual((final["spent_micros"], final["reserved_micros"], final["founder_reserved_tokens"]),
                      (410, 0, 0))
    check.assertEqual((final["founders"]["measured"], final["founders"]["pending_runs"]), (370, 0))
    check.assertEqual(final["volunteers"], dict(runs=3, measured=763, measured_runs=2, estimated=0,
                                               estimated_runs=0, unknown_runs=1, reconciled_runs=2, pending_runs=1))
    check.assertEqual((book.balance()["pending"], book.balance()["available"]), (180, 957))
    check.assertEqual(final["volunteers"], consumo.coverage(key, now=now)["volunteers"])
    check_period_cuts(key, now, final)
    check_period_panel(key, now)
    expired = fundadores.summary(user=admin, now=now)
    check.assertEqual(expired["closing"], closing)
    # Saldo agregado: el principal conciliado y la reserva intacta del homónimo.
    check.assertEqual((expired["spent_micros"], expired["reserved_micros"], expired["pending_runs"]),
                      (410, 200, 1))
    check.assertEqual((expired["available_micros"], expired["available_tokens"]), (0, 0))
    check_observation(key, final)
    # Las conciliaciones de ambos orígenes no reescriben la primera medición.
    check_booking_cuts(key, rows, own, guest)
    groups = muestra.report(key, user=admin, version=version)["groups"]
    check.assertEqual(groups["voluntarios"]["sessions"], 1)
    check.assertEqual(groups["voluntarios"]["by_source"], final["by_source"])
    check.assertEqual(groups["fundadores"]["measured_tokens"], 370)
    for reference in (before, after, settled, final):
        check_tracking(reference)
    check.assertEqual(muestra.report(key, user=admin, version=version, until=cut)["groups"], sample)
    check.assertEqual(read(key, cut), before)
    check.assertEqual(read(key, after["cut"]), after)
    check.assertEqual(costs(key), Decimal("12.00"))
    check.assertEqual(twin_snapshot(twin_key, admin), twin_reference)
    # Las reservas de control de t1 y t2 añaden eventos en los proyectos. Revertir
    # solo ese escenario para que el padre vea las conciliaciones reales de t1.
    with transaction.atomic():
        check_isolation(key, now, final, twin_key)
        transaction.set_rollback(True)
    check.assertEqual(read(key), final)
    check.assertEqual(fundadores.summary(user=admin, now=now), expired)
    print("2 agentes reconectados · 0 cargos adicionales · 370 propios y 763 externos tras conciliar")


def check_shared_leaf_usage(admin):
    """Dos aportes de la misma ejecución en una hoja con dos ramas de origen."""
    from django.urls import resolve
    from pruebas.arbol_sintetico import build
    from pruebas.mercado_case import join_session
    from servidor.administracion.observatorio import task_usage, tracking_usage
    from servidor.agentes import consumo, mercado, relevo
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import merge, snapshot

    key = build(admin, 31, with_help=False).pk
    merge(key, duplicate="P25", target="P21", actor_id="equipo", reason="Misma tarifa de ensayo")
    graph = snapshot(key)
    check.assertCountEqual([q for q, children in graph.children.items() if "P21" in children], ["P5", "P6"])
    leaves = mercado.trial_leaves(key, until=graph.cut, graph=graph)
    work = {node["event_id"]: mercado.LeafWork("costes", 10, 500) for node in leaves.values()}
    mercado.publish_trial_tasks(key, user=admin, cut=graph.cut, work=work)
    actor = mercado.Session("Sol", "compartida", frozenset({"costes"}), 30, 1000,
                            questions=frozenset({"P21"}))
    offer, = mercado.recommendations(key, session=actor, now=NOW)
    check.assertEqual(offer["question_id"], "P21")
    link = join_session(key, offer["event_id"], actor)["tracking_url"]
    tracking = resolve(link).kwargs["tracking_id"]
    task = {field: offer[field] for field in ("task_id", "task_version")}
    lease = mercado.reserve_task(key, session=actor, role=offer["role"], slot_id="slot_1", now=NOW, **task)
    rid = lease["reservation_id"]
    report = dict(run_id="medicion-p21", state="measured", revision=1, tokens=73,
                  source="environment", final=True, corrected=False)
    rows = timeline(key)
    receipts = set()
    for branch, delta in (("P5", 73), ("P6", 0)):
        body = dict(project_id=key, question_id="P21", session_id=actor.session_id, reservation_id=rid,
                    **task, target_version=offer["target_version"], delivery_id="entrega-" + branch,
                    contribution_id="aporte-" + branch, contribution_version="a1", run_id=report["run_id"],
                    text="Cotejo de la tarifa para " + branch, source_ids=[])
        receipt = relevo.submit_delivery(key, session=actor, delivery=body, now=NOW)
        receipts.add(receipt["receipt_id"])
        check.assertEqual(consumo.report_usage(key, session=actor, reservation_id=rid, counters=report,
                                              delivery_id=body["delivery_id"], now=NOW), delta)
        view = task_usage(key, **task, user=admin)
        session = tracking_usage(key, tracking, user=admin)
        check.assertEqual((session["level"], session["by_source"]), ("measured", view["by_source"]))
        check.assertEqual(view["by_source"], {"environment": view["volunteers"]})
        for totals in (view["volunteers"], consumo.coverage_at_cut(key, view["cut"])["volunteers"]):
            check.assertEqual((totals["runs"], totals["measured"]), (1, 73))
    check.assertEqual(len(receipts), 2)
    check.assertEqual(rows.filter(kind="usage.received").count(), 1)


def check_period_cuts(key, now, reference):
    """La última revisión se atribuye al periodo inicial. El corte por secuencia queda intacto."""
    from servidor.agentes import consumo

    previous = min(now, MIDNIGHT - 1)
    # Los informes tardíos siguen a la autorización, sin adelantar su inicio.
    earlier = consumo.coverage(key, now=NOW - 1)
    check.assertEqual((earlier["founders"]["runs"], earlier["volunteers"]["runs"],
                       earlier["founder_reserved_tokens"], earlier["unreported_reservations"]), (0, 0, 0, 0))
    at_start = consumo.coverage(key, now=NOW)
    fields = ("founders", "volunteers", "by_source", "founder_reserved_tokens")
    for field in fields:
        check.assertEqual(at_start[field], reference[field], field)
    for period in ("dia", "semana", "mes", "acumulado"):
        view = consumo.coverage(key, period=period, now=previous)
        start = view["period_start"]
        if period == "acumulado":
            check.assertIsNone(start)
        else:
            check.assertEqual(consumo.period_start(period, start), start)
        for field in fields:
            check.assertEqual(view[field], reference[field], (period, field))
    check.assertEqual(consumo.external_today([key], now=previous), reference["volunteers"])
    if now < MIDNIGHT:
        return

    for period in ("dia", "semana", "mes"):
        view = consumo.coverage(key, period=period, now=now)
        check.assertEqual(consumo.coverage(key, period=period, now=MIDNIGHT), view)
        check.assertEqual(view["period_start"], MIDNIGHT)
        check.assertEqual((view["founders"]["runs"], view["volunteers"]["runs"],
                           view["founder_reserved_tokens"], view["unreported_reservations"]), (0, 0, 0, 0))
    check.assertEqual(consumo.external_today([key], now=now)["runs"], 0)


def check_period_panel(key, now):
    from django.contrib.auth import get_user_model
    from pruebas.portal_case import administrator, client
    from servidor.agentes import fundadores, mercado

    bogota = ZoneInfo("America/Bogota")
    check.assertEqual([datetime.fromtimestamp(t, bogota).strftime("%Y-%m-%d %H:%M") for t in (NOW, now)],
                      ["2030-03-31 18:59", "2030-03-31 19:01"])
    other, _ = administrator()
    browser = client()
    browser.force_login(get_user_model().objects.get(username="titular-consumo"))
    with patch.object(fundadores, "time", return_value=now), patch.object(mercado, "time", return_value=now):
        check.assertEqual(other.get(f"/gestion/p/{key}/").status_code, 403)
        for period in ("dia", "acumulado"):
            page = browser.get(f"/gestion/p/{key}/", {"consumo": period})
            check.assertEqual(page.status_code, 200)
            body = page.content.decode()
            check.assertIn("2030-04-01 00:01:00 UTC", body)
            check.assertIn("Consumo al cierre", body)
            if period == "acumulado":
                check.assertIn("Total de tokens medidos · 1.133", body)
            else:
                check.assertNotIn("Total de tokens medidos", body)


def check_booking_cuts(key, rows, own, guest):
    """Sin informe cuenta plazas de ambos orígenes, incluso dentro del mismo segundo."""
    from servidor.agentes.models import UsageReport

    check.assertTrue(own.data["founder"])
    check.assertFalse(guest.data["founder"])
    # Cortes del historial. El alta y la retención del fondo se confirman juntas.
    reserved = read(key, own.sequence)
    check_observation(key, reserved)
    check.assertEqual((reserved["unreported_reservations"], reserved["founders"]["runs"],
                       reserved["volunteers"]["runs"], reserved["reserved_micros"]), (1, 0, 0, 0))
    started = read(key, rows.filter(kind="usage.founder").first().sequence)
    check_observation(key, started)
    check.assertEqual((started["unreported_reservations"], started["founders"]["pending_runs"],
                       started["founders"]["measured"], started["founder_reserved_tokens"],
                       started["reserved_micros"]), (0, 1, 0, 500, 1000))
    waiting = read(key, guest.sequence)
    check.assertEqual((waiting["unreported_reservations"], waiting["founders"]["measured"],
                       waiting["volunteers"]["runs"], waiting["spent_micros"]), (1, 300, 0, 340))
    received = rows.filter(kind="usage.received").first()
    receipt = UsageReport.objects.get(pk=received.data["report"])
    check.assertEqual((receipt.reservation_id, receipt.agent_id, receipt.tokens), (guest.pk, guest.actor_id, 640))
    previous = rows.filter(sequence__lt=received.sequence).last()
    check.assertLessEqual(guest.sequence, previous.sequence)
    reports = UsageReport.objects.filter(reservation__project_id=key).order_by("pk")
    history = list(rows.values()), list(reports.values())
    snapshots = {}
    # El corte incluye su propio evento. No depender de una revisión posterior.
    for cut, tokens in ((received.sequence, 640), (previous.sequence, 0)) * 2:
        view = read(key, cut)
        public = check_observation(key, view)
        external = view["volunteers"]
        check.assertEqual((view["cut"], external["measured"], external["measured_runs"],
                           view["unreported_reservations"]), (cut, tokens, int(bool(tokens)), int(not tokens)))
        check.assertEqual((view["founders"], view["spent_micros"]), (waiting["founders"], 340))
        check.assertEqual(public["measured_tokens"], 300 + tokens)
        for field in ("measured", "estimated", "pending_runs", "unknown_runs"):
            check.assertEqual(sum(row[field] for row in view["by_source"].values()), external[field], field)
        check.assertEqual((view, public), snapshots.setdefault(cut, (view, public)))
    check.assertEqual(read(key, own.sequence), reserved)
    check.assertEqual((list(rows.values()), list(reports.values())), history)


def show_comparison(key, before, after, local, resumed):
    def column(view, balance):
        external = view["volunteers"]
        return (costs(key, view["cut"]), view["founders"]["measured"], view["spent_micros"],
                view["founder_reserved_tokens"], view["reserved_micros"], external["measured"],
                external["estimated"], external["unknown_runs"], balance["pending"], balance["available"])

    titles = ("Proyecto (EUR)", "Fundador (tokens medidos)", "Fondo (microcreditos gastados)",
              "Fondo (tokens retenidos)", "Fondo (microcreditos retenidos)", "Aporte externo (tokens)",
              "Estimacion externa (tokens)", "Sin dato (ejecuciones externas)", "Pendiente local (tokens)",
              "Disponible local (tokens)")
    print("La Horda / P1 / task_cost t1        Antes    Al reconectar")
    for title, left, right in zip(titles, column(before, local), column(after, resumed), strict=True):
        print(f"  {title:32} {left:>6} {right:>16}")


def check_replays(key, atlas, original, sol, booking, book, owner):
    from servidor.agentes import consumo, fundadores
    from servidor.agentes.models import FounderEvent, UsageReport
    from servidor.investigacion.acciones import timeline

    rows = timeline(key)
    after = read(key)
    now = booking["now"]

    def records():
        return FounderEvent.objects.count(), UsageReport.objects.count(), rows.count()

    spot = dict(task_id=TASK, task_version="t1", role="check", slot_id="slot_1")
    counts = records()
    atlas.action("reserve_task", **spot, expected="run_already_started")
    settled = dict(run_id=founder_run().run_id, input_tokens=240, cache_tokens=10, output_tokens=50, now=now)
    check.assertFalse(fundadores.settle(key, session=original, **settled))
    with check.assertRaises(ValueError):
        fundadores.settle(key, session=original, **dict(settled, input_tokens=241))
    with check.assertRaises(PermissionDenied):
        fundadores.settle(key, session=atlas.session, **settled)
    for uid in ("aproximada", "sin-dato", "local-1"):
        report = counters(book.history(uid, **owner, task_id=TASK)[0])
        check.assertEqual(consumo.report_usage(key, **booking, counters=report), 0)
    data = counters(book.history("local-1", **owner)[0])
    with check.assertRaises(ValueError):
        consumo.report_usage(key, **booking, counters=dict(data, tokens=641))
    for session in (atlas.session, sol.session):
        with check.assertRaises(PermissionDenied):
            consumo.report_usage(key, **dict(booking, session=session), counters=data)
    check.assertEqual(records(), counts)
    check.assertEqual(read(key), after)

    # Una reserva nueva sin informes no equivale a otra ejecución ni transfiere la anterior.
    sol.rid = sol.action("reserve_task", **spot)["reservation_id"]
    check.assertNotEqual(sol.rid, booking["reservation_id"])
    with check.assertRaisesRegex(ValueError, "otra operación"):
        consumo.report_usage(key, session=sol.session, reservation_id=sol.rid, counters=data, now=now)
    empty = read(key)
    check.assertEqual(empty, dict(after, cut=empty["cut"], unreported_reservations=1))


def twin_snapshot(key, admin):
    """Reservas, titulares y mediciones del homónimo, ajenos al corte del principal."""
    from servidor.administracion.observatorio import task_usage
    from servidor.investigacion.acciones import timeline

    rows = timeline(key)
    own = task_usage(key, TASK, "t1", user=admin)
    other = task_usage(key, "otra", "t1", user=admin)
    return dict(holders=[(row.actor_id, row.pk, row.data.get("founder"))
                         for row in rows.filter(kind="market.reserve")],
                founders=own["founders"], spent_micros=own["spent_micros"], reserved_micros=own["reserved_micros"],
                founder_reserved_tokens=own["founder_reserved_tokens"],
                unreported=own["unreported_reservations"], volunteers=other["volunteers"],
                events=rows.count())


def check_twin(reference):
    """Retención de fundador ya iniciada (sin informe pendiente, como el principal) y aporte medido."""
    check.assertEqual(reference["spent_micros"], 0)
    check.assertEqual((reference["reserved_micros"], reference["founder_reserved_tokens"],
                       reference["unreported"], reference["founders"]["pending_runs"]), (200, 100, 0, 1))
    check.assertEqual((reference["volunteers"]["runs"], reference["volunteers"]["measured"]), (1, 120))


def project_active(key):
    """La historia de intervenciones determina si se admiten nuevas reservas."""
    from servidor.administracion.estado import project_state as status

    state = status(key)
    check.assertIn(state, ("active", "paused"))
    return state == "active"


def unauthorized_users():
    """Identidades sin autorización administrativa: anónima y registrada sin privilegios."""
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import AnonymousUser

    model = get_user_model()
    plain, _ = model.objects.get_or_create(**{model.USERNAME_FIELD: "r12-sin-permiso"})
    check.assertFalse(getattr(plain, "is_staff", False) or getattr(plain, "is_superuser", False))
    return AnonymousUser(), plain


def project_switch(key, user, action, reason, *, reviewer):
    """Aplicar la intervención sobre la previsión del mismo corte y reloj."""
    from servidor.administracion.estado import apply_change, preview

    with patch("servidor.agentes.mercado.time", return_value=NOW):
        plan = preview(key, user=reviewer, action=action)
        apply_change(key, user=user, action=action, reason=reason,
                     expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])


def project_state(key):
    """Estado propio del proyecto, independiente del saldo compartido."""
    from servidor.administracion.models import Project
    from servidor.agentes.models import UsageReport
    from servidor.investigacion.acciones import timeline

    rows = timeline(key)
    history = list(rows.values())
    reports = UsageReport.objects.filter(reservation__project_id=key).order_by("pk")
    return dict(project=Project.objects.values().get(pk=key), active=project_active(key),
                events=len(history), history=history,
                reservations=list(rows.filter(kind="market.reserve").values_list("pk", "actor_id")),
                reports=list(reports.values()), usage=read(key))


def work_state(key, admin):
    """Estado del proyecto y saldo del fondo común en el mismo instante de ensayo."""
    from servidor.agentes import fundadores

    return dict(project_state(key), fund=fundadores.summary(user=admin, now=NOW))


def admits_work(key, admin, session, task_id, *, other_key=None):
    """Reserva válida de trabajo nuevo, aceptada y revertida sin dejar rastro."""
    from servidor.agentes import mercado
    from servidor.investigacion.acciones import timeline

    prior = work_state(key, admin)
    if other_key is not None:
        other = work_state(other_key, admin)
    with transaction.atomic():
        lease = mercado.reserve_task(key, session=session, now=NOW, task_id=task_id, **PROBE_SPOT)
        check.assertTrue(lease["reservation_id"], (key, task_id))
        reservations = list(timeline(key).filter(kind="market.reserve"))
        check.assertEqual(len(reservations), len(prior["reservations"]) + 1, (key, task_id))
        check.assertEqual([(row.pk, row.actor_id) for row in reservations[:-1]],
                          prior["reservations"], (key, task_id))
        created = reservations[-1]
        check.assertEqual((created.actor_id, created.data["session_id"], created.data["reservation_id"]),
                          (session.agent_id, session.session_id, lease["reservation_id"]), (key, task_id))
        # Una escritura cruzada también se revertiría al salir de la transacción.
        if other_key is not None:
            check.assertEqual(work_state(other_key, admin), other, (key, task_id, other_key))
        transaction.set_rollback(True)
    check.assertEqual(work_state(key, admin), prior, (key, task_id))


def refuses_work(key, admin, session, task_id):
    """La misma reserva se rechaza sin alterar proyecto, reservas, historial ni saldo."""
    from servidor.agentes import mercado

    prior = work_state(key, admin)
    check.assertIs(project_active(key), False)
    with check.assertRaises(mercado.Rejected, msg=("reserva durante la pausa", key, task_id)) as caught:
        mercado.reserve_task(key, session=session, now=NOW, task_id=task_id, **PROBE_SPOT)
    check.assertEqual(caught.exception.error, {"code": "task_no_longer_open", "next_op": "explore"})
    check.assertEqual(work_state(key, admin), prior, (key, task_id))


@contextmanager
def settlement_copy():
    """Las liquidaciones durables necesitan su propia transacción en una copia de ensayo."""
    from pruebas.temporal8 import sqlite_de_ensayo

    check.assertTrue(sqlite_de_ensayo(connection))
    original = Path(connection.settings_dict["NAME"])
    with tempfile.TemporaryDirectory(dir=original.parent, prefix="orden-") as folder:
        target = Path(folder) / "history.db"
        with closing(sqlite3.connect(target)) as copy:
            connection.connection.backup(copy)
        connection.close()
        with patch.dict(connection.settings_dict, NAME=target):
            try:
                yield
            finally:
                connection.close()


def check_twin_settlement(key, twin_key, admin, settlement):
    """Liquidar el homónimo durante la pausa y restaurar su retención antes de reconectar."""
    from servidor.agentes import fundadores

    paused = project_state(key)
    before = twin_snapshot(twin_key, admin)
    with settlement_copy():
        check.assertTrue(fundadores.settle(twin_key, **settlement))
        paid = twin_snapshot(twin_key, admin)
        for field in ("holders", "volunteers", "unreported"):
            check.assertEqual(paid[field], before[field], field)
        check.assertEqual((paid["founders"]["measured"], paid["founders"]["pending_runs"],
                           paid["spent_micros"], paid["reserved_micros"],
                           paid["founder_reserved_tokens"]), (70, 0, 70, 0, 0))
        settled = work_state(twin_key, admin)
        balance = settled["fund"]
        check.assertEqual((balance["spent_micros"], balance["reserved_micros"],
                           balance["pending_runs"]), (410, 200, 1))
        check.assertEqual(project_state(key), paused)
        check.assertIs(project_active(key), False)
        check.assertIs(project_active(twin_key), True)
        check.assertIs(fundadores.settle(twin_key, **settlement), False)
        check.assertEqual(work_state(twin_key, admin), settled)
        check.assertEqual(project_state(key), paused)
        with check.assertRaises(ValueError):
            fundadores.settle(twin_key, **dict(settlement, output_tokens=11))
        check.assertEqual(twin_snapshot(twin_key, admin), paid)
        check.assertEqual(work_state(twin_key, admin), settled)
        check.assertEqual(project_state(key), paused)
        # Reanudar en la misma copia debe conservar el cargo hecho durante la pausa.
        project_switch(key, admin, "resume", "Reanudar tras conciliar el homónimo", reviewer=admin)
        check.assertIs(project_active(key), True)
        current = read(key)
        check.assertEqual(current, dict(paused["usage"], cut=current["cut"]))
        check.assertEqual(work_state(twin_key, admin), settled)
        check.assertEqual(twin_snapshot(twin_key, admin), paid)


def prepare_twin(project, admin, atlas):
    """Atlas retiene otros 100 tokens en la misma tarea del proyecto homónimo."""
    from servidor.administracion.proyectos import activate
    from servidor.agentes import canales, fundadores

    twin = activate(user=admin, question=project.root.text)
    check.assertNotEqual(twin.pk, project.pk)
    publish(twin)
    publish(twin, task="otra")
    # El mismo agente necesita otra sesión para trabajar en un segundo proyecto.
    founder = replace(atlas.session, session_id="ses-atlas-homonimo")
    canales.join_channel(twin.pk, twin.root_id, session=founder,
                         profile=atlas.host.session_profile(atlas.session.session_id, atlas.agent_id))
    held = fundadores.start(twin.pk, task_id=TASK, **PROBE_SPOT, session=founder, run_id="homonimo-1",
                            maximum_tokens=90, margin=10, reason="Reserva del homónimo sobre el mismo fondo", now=NOW)
    check.assertNotEqual(held["reservation_id"], atlas.rid)
    return twin, founder


def twin_guest_session(sol):
    """Sol conserva su identidad y abre una sesión propia para el homónimo."""
    return replace(sol.session, session_id="ses-sol-homonimo")


def reserve_twin_guest(twin, sol):
    """La tarea de Sol exige la misma habilidad que ya usó en el principal."""
    from servidor.agentes import canales, mercado

    volunteer = twin_guest_session(sol)
    canales.join_channel(twin.pk, twin.root_id, session=volunteer,
                         profile=sol.host.session_profile(sol.session.session_id, sol.agent_id))
    return mercado.reserve_task(twin.pk, session=volunteer, task_id="otra", now=NOW, **PROBE_SPOT)


def check_pause_isolation(project, admin, atlas, sol, sol_counters, twin, twin_founder, guest):
    """Dos proyectos activos antes del corte: detener y reanudar solo el principal."""
    from servidor.agentes import consumo, fundadores, mercado
    from servidor.investigacion.acciones import timeline

    key = project.pk
    founder = atlas.session
    volunteer = sol.session
    twin_volunteer = twin_guest_session(sol)
    for original, counterpart in ((founder, twin_founder), (volunteer, twin_volunteer)):
        check.assertEqual(original.agent_id, counterpart.agent_id)
        check.assertNotEqual(original.session_id, counterpart.session_id)
    # Contrastar los titulares persistidos antes de cambiar solo el proyecto de destino.
    for room, owner, contributor in ((key, founder, volunteer), (twin.pk, twin_founder, twin_volunteer)):
        leases = list(timeline(room).filter(kind="market.reserve"))
        check.assertCountEqual([(row.actor_id, row.data["session_id"]) for row in leases],
                               [(person.agent_id, person.session_id) for person in (owner, contributor)], room)
    check.assertNotEqual(sol.rid, guest["reservation_id"])
    report = dict(run_id="homonimo-vol", tokens=120, source="environment", state="measured",
                  revision=1, final=True, corrected=False)
    twin_booking = dict(session=twin_volunteer, reservation_id=guest["reservation_id"], now=NOW)
    check.assertEqual(consumo.report_usage(twin.pk, **twin_booking, counters=report), 120)
    reference = twin_snapshot(twin.pk, admin)
    check_twin(reference)
    shared = fundadores.summary(user=admin, now=NOW)
    check.assertEqual((shared["spent_micros"], shared["reserved_micros"], shared["pending_runs"]),
                      (340, 400, 2))
    main = read(key)
    measure = dict(input_tokens=50, cache_tokens=10, output_tokens=10, now=NOW)
    twin_state = project_state(twin.pk)
    check.assertIs(project_active(key), True)
    check.assertIs(project_active(twin.pk), True)

    def check_shared_state(context):
        check.assertEqual(project_state(twin.pk), twin_state, context)
        check.assertEqual(twin_snapshot(twin.pk, admin), reference, context)
        check.assertEqual(fundadores.summary(user=admin, now=NOW), shared, context)

    # Sesión ajena a ambos proyectos. Con el principal activo, la plaza libre de t1
    # admite una reserva válida (revertida): es la operación que la pausa debe impedir.
    probe = mercado.Session("testigo-pausa", "ses-pausa", frozenset({"cost"}), 60, 16000)
    admits_work(key, admin, probe, TASK, other_key=twin.pk)
    check_shared_state("control previo a la pausa")

    intruders = unauthorized_users()
    for action, reason, active in (("pause", "Corte de control del principal", False),
                                   ("resume", "Reanudar el principal", True)):
        # Sin autorización la transición se rechaza y no altera ni el proyecto ni su lectura.
        prior = project_state(key)
        for intruder in intruders:
            with check.assertRaises(PermissionDenied, msg=(action, intruder)):
                project_switch(key, intruder, action, reason, reviewer=admin)
            check.assertEqual(project_state(key), prior, (action, intruder))
            check.assertIs(project_active(key), not active, (action, intruder))
            check_shared_state((action, intruder))
        project_switch(key, admin, action, reason, reviewer=admin)
        # Efecto verificado: el principal cambia de estado y el homónimo sigue activo e intacto.
        check.assertIs(project_active(key), active, action)
        changed = project_state(key)
        check.assertNotEqual(changed["active"], prior["active"], action)
        check.assertEqual(changed["project"], prior["project"], action)
        check.assertEqual(changed["reservations"], prior["reservations"], action)
        check.assertEqual(changed["reports"], prior["reports"], action)
        check.assertEqual(changed["history"][:prior["events"]], prior["history"], action)
        current = changed["usage"]
        check.assertEqual(current, dict(main, cut=current["cut"]), action)
        check.assertIs(project_active(twin.pk), True, action)
        check_shared_state(action)
        if active:
            # Tras reanudar, la misma reserva vuelve a admitirse en el principal.
            admits_work(key, admin, probe, TASK, other_key=twin.pk)
        else:
            # Durante la pausa el principal rechaza trabajo nuevo sin efectos laterales.
            refuses_work(key, admin, probe, TASK)
            # El homónimo admite trabajo nuevo en esa misma pausa, sin tocar el principal.
            paused_work = work_state(key, admin)
            with transaction.atomic():
                publish(twin, "pausa")
                admits_work(twin.pk, admin, probe, "pausa", other_key=key)
                check.assertEqual(work_state(key, admin), paused_work, "homónimo durante la pausa")
                transaction.set_rollback(True)
            check.assertEqual(work_state(key, admin), paused_work, action)
            # El rechazo persiste después de la actividad del homónimo.
            refuses_work(key, admin, probe, TASK)
        check_shared_state((action, "trabajo nuevo"))
        # El principal conserva su lectura y su retención; el homónimo sigue conciliando.
        check.assertEqual(project_state(key), changed, action)
        check.assertEqual(consumo.report_usage(twin.pk, **twin_booking, counters=report), 0)
        with check.assertRaises(ValueError):
            consumo.report_usage(twin.pk, **twin_booking, counters=dict(report, tokens=121))
        if not active:
            settlement = dict(session=twin_founder, run_id="homonimo-1", **measure)
            check_twin_settlement(key, twin.pk, admin, settlement)
        check_shared_state(action)
        check.assertEqual(project_state(key), changed, action)

    # En cada par solo cambia el destino. Cada medición es válida en su proyecto de origen.
    resumed = project_state(key)

    def check_unchanged(context):
        check.assertEqual(project_state(key), resumed, context)
        check_shared_state(context)

    runs = ((key, founder, "pendiente", twin.pk), (twin.pk, twin_founder, "homonimo-1", key))

    def check_settlements(order):
        """Un cargo por intento, con independencia del orden de conciliación."""
        with settlement_copy():
            for index, (home, owner, run_id, other) in enumerate(order, start=1):
                untouched = project_state(other)
                settlement = dict(session=owner, run_id=run_id, **measure)
                check.assertTrue(fundadores.settle(home, **settlement), run_id)
                check.assertEqual(project_state(other), untouched, run_id)
                settled = work_state(home, admin)
                prior = resumed if home == key else twin_state
                for field in ("active", "reservations", "reports"):
                    check.assertEqual(settled[field], prior[field], (run_id, field))
                own = settled["usage"]
                check.assertEqual((own["spent_micros"], own["reserved_micros"], own["founder_reserved_tokens"],
                                   own["founders"]["measured"], own["founders"]["pending_runs"]),
                                  (410, 0, 0, 370, 0) if home == key else (70, 0, 0, 70, 0), run_id)
                fund = settled["fund"]
                check.assertEqual((fund["spent_micros"], fund["reserved_micros"], fund["pending_runs"]),
                                  (410, 200, 1) if index == 1 else (480, 0, 0), run_id)
                # Un intento ya cobrado tampoco se puede conciliar en el proyecto ajeno.
                with check.assertRaises(PermissionDenied, msg=("settle tras conciliar", home, other)):
                    fundadores.settle(other, **settlement)
                check.assertEqual(work_state(home, admin), settled, run_id)
                check.assertEqual(project_state(other), untouched, run_id)
                check.assertIs(fundadores.settle(home, **settlement), False, run_id)
                check.assertEqual(work_state(home, admin), settled, run_id)
                check.assertEqual(project_state(other), untouched, run_id)
                with check.assertRaises(ValueError, msg=("medición contradictoria", home, run_id)):
                    fundadores.settle(home, **dict(settlement, output_tokens=11))
                check.assertEqual(work_state(home, admin), settled, run_id)
                check.assertEqual(project_state(other), untouched, run_id)
        check_unchanged("conciliaciones en copia")

    check_settlements(runs)
    usage = ((key, dict(session=volunteer, reservation_id=sol.rid, now=NOW), sol_counters, twin.pk),
             (twin.pk, twin_booking, report, key))
    for home, booking, data, other in usage:
        check.assertEqual(consumo.report_usage(home, **booking, counters=data), 0, home)
        check_unchanged(("repetición", home))
        with check.assertRaises(PermissionDenied, msg=("report_usage", home, other)):
            consumo.report_usage(other, **booking, counters=data)
        check_unchanged(("report_usage", home, other))
        # En el proyecto correcto se distinguen la identidad y la sesión del titular.
        other_volunteer = twin_volunteer if home == key else volunteer
        for stranger in (founder, other_volunteer, replace(volunteer, session_id="ses-ajena")):
            with check.assertRaises(PermissionDenied, msg=("titular de consumo", home)):
                consumo.report_usage(home, **dict(booking, session=stranger), counters=data)
            check_unchanged(("titular de consumo", home))

    for home, owner, run_id, other in runs:
        with check.assertRaises(PermissionDenied, msg=("settle", home, other)):
            fundadores.settle(other, session=owner, run_id=run_id, **measure)
        check_unchanged(("settle", home, other))
        other_founder = twin_founder if home == key else founder
        for stranger in (other_founder, replace(owner, session_id="ses-ajena")):
            with check.assertRaises(PermissionDenied, msg=("titular de intento", home)):
                fundadores.settle(home, session=stranger, run_id=run_id, **measure)
            check_unchanged(("titular de intento", home))

    # Tras los rechazos ambos intentos siguen pendientes. El homónimo cobra primero.
    check_settlements(reversed(runs))


def check_isolation(key, now, final, twin_key):
    """Otra versión, otra tarea y el mismo identificador en otro proyecto."""
    from pruebas.replica_case import join
    from servidor.administracion.models import Project
    from servidor.administracion.observatorio import task_usage
    from servidor.administracion.proyectos import activate
    from servidor.agentes import consumo, fundadores, mercado
    from servidor.investigacion.acciones import append, editing, timeline

    admin = sample_admin()
    project = Project.objects.get(pk=key)
    fund = fundadores.summary(user=admin, now=now)
    lease = timeline(key).filter(kind="market.reserve").first()
    with transaction.atomic(), editing(key) as locked:
        append(locked, lease.event_id, kind=lease.kind, actor_id=lease.actor_id,
               reason="Duplicado de control", data=lease.data)
        with check.assertRaisesRegex(ValueError, "Reserva duplicada"):
            read(key)
        transaction.set_rollback(True)
    check.assertEqual(read(key), final)

    # Repetir TASK/t1 en un homónimo sin la plaza retenida por Atlas.
    other_project = activate(user=admin, question=project.root.text)
    witness, _ = join(other_project.pk, other_project.root_id, "testigo-2")
    twin = Project.objects.get(pk=twin_key)
    visitor, _ = join(twin.pk, twin.root_id, "testigo-3")
    control = mercado.Session("testigo", "ses-control", frozenset({"cost"}), 60, 16000)
    readings = {}
    # El homónimo va primero: la actividad posterior del principal no debe alterarlo.
    for room, actor, task, previous, version in ((other_project, witness, TASK, None, "t1"),
                                                 (twin, visitor, TASK, "t1", "t2"),
                                                 (project, control, TASK, "t1", "t2"),
                                                 (project, control, "otra", None, "t1")):
        # min() en lugar de next(iter()) evita depender del orden de hash entre ejecuciones.
        publish(room, task, previous, skill=min(actor.skills))
        extra = mercado.reserve_task(room.pk, session=actor, now=now, role="check", slot_id="slot_1",
                                     task_id=task, task_version=version)
        report = dict(run_id="adicional-" + task, tokens=999, source="environment", state="measured",
                      revision=1, final=True, corrected=False)
        booking = dict(session=actor, reservation_id=extra["reservation_id"], now=now)
        check.assertEqual(consumo.report_usage(room.pk, **booking, counters=report), 999)
        other = task_usage(room.pk, task, version, user=admin)
        check.assertEqual(other["volunteers"]["measured"], 999)
        check.assertEqual(other["spent_micros"], 0)
        # Conciliación repetida sobre la reserva ajena: idéntica no recarga y distinta se rechaza.
        check.assertEqual(consumo.report_usage(room.pk, **booking, counters=report), 0)
        with check.assertRaises(ValueError):
            consumo.report_usage(room.pk, **booking, counters=dict(report, tokens=1000))
        again = task_usage(room.pk, task, version, user=admin)
        check.assertEqual(again, dict(other, cut=again["cut"]))
        readings[room.pk, task, version] = other
        current = read(key)
        check.assertEqual(current, dict(final, cut=current["cut"]))
        # Ninguna conciliación voluntaria toca el fondo compartido de fundadores.
        check.assertEqual(fundadores.summary(user=admin, now=now), fund)

    # El nuevo periodo ya tiene actividad propia. Las revisiones tardías del
    # anterior y los datos del proyecto homónimo siguen fuera de estos totales.
    today = consumo.external_today([key], now=now)
    check.assertEqual((today["runs"], today["measured"]), (2, 1998))
    for period in ("dia", "semana", "mes"):
        view = consumo.coverage(key, period=period, now=now)
        check.assertEqual(view["volunteers"], today)
        check.assertEqual(view["founders"]["runs"], 0)
        previous = consumo.coverage(key, period=period, now=MIDNIGHT - 1)
        for field in ("founders", "volunteers", "by_source", "founder_reserved_tokens"):
            check.assertEqual(previous[field], final[field], (period, field))
    # El fondo del proyecto principal queda intacto tras la actividad del homónimo.
    check.assertEqual(fundadores.summary(user=admin, now=now), fund)
    closing = read(key)
    check.assertEqual(closing, dict(final, cut=closing["cut"]))
    # Cada lectura ajena, incluida la del homónimo, sobrevive a la actividad posterior.
    for (room, task, version), other in readings.items():
        later = task_usage(room, task, version, user=admin)
        check.assertEqual(later, dict(other, cut=later["cut"]), (room, task, version))


if __name__ == "__main__":
    # El árbol sintético requiere una base SQLite desechable, incluso si TMPDIR está en el proyecto.
    with tempfile.TemporaryDirectory(prefix="consumo-", dir="/tmp") as directory:
        root = Path(directory)
        setup(root)
        exercise(root)
