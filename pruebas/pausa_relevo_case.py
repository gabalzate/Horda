"""La Horda. Reinicio en pausa y vencimiento durante una operación del kit."""
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import connection, transaction

from kit import ensayo
from kit.nucleo import instalar
from pruebas import recorrido_local as local
from pruebas.idioma_selector import elements
from pruebas.paginacion_case import href, one
from pruebas.panel_case import pause
from pruebas.participacion_case import Participant
from pruebas.portal_case import (
    activation_counts, activation_tab, administrator, check, client, inspect_activation, submit,
)
from pruebas.recorrido_local_case import run
from pruebas.relevo_portal_case import check_extract, deliver, page, read, save, stage
from servidor.agentes.contrato import Rejected


def check_recovery(person, leaf, uid, receipt, *, owner):
    """Ni la entrada ordinaria ni una sesión limitada a O10 conceden trabajo en pausa."""
    from servidor.agentes import mercado
    from servidor.agentes.participacion import ConnectedTrial

    permitted = True
    now = int(time.time())
    host = ConnectedTrial(leaf["project_id"], leaf["event_id"], clock=lambda: now)
    person.host, person.transport = host, "rest"
    sid = person.open_session(specialty=leaf["skill"])
    person.session = mercado.Session(person.agent_id, sid, frozenset({leaf["skill"]}), 60, 0,
                                     questions=frozenset({leaf["question_id"]}))
    options = dict(task_id=leaf["task_id"], authorize=lambda op, **kw: permitted)
    with check.assertRaises(PermissionDenied):
        host.admit(person.session, **options)
    with check.assertRaises(PermissionDenied):
        host.admit(replace(person.session, tokens=1), recovery_only=True, **options)
    check.assertIsNone(host.admit(person.session, recovery_only=True, **options))
    check.assertNotIn(sid, host.service.offers)
    with check.assertRaises(PermissionDenied):
        host.availability(person.session, remaining_minutes=1)
    person.action("explore", scope="recommended", expected="permission_denied")
    if owner:
        check.assertEqual(person.action("get_outcome", delivery_id=uid), receipt)
        permitted = False
    person.action("get_outcome", delivery_id=uid, expected="permission_denied")
    with check.assertRaises(PermissionDenied):
        host.acknowledge(person.session, uid, receipt["receipt_id"])
    if owner:
        permitted = True
        now += person.session.minutes * 60
        person.action("get_outcome", delivery_id=uid, expected="permission_denied")


def check_private_branch(key):
    from servidor.investigacion.ayuda import availability, work_context
    from servidor.investigacion.grafo import snapshot

    graph = snapshot(key)
    full = availability(key, graph=graph)
    shared, _ = work_context(graph)
    check.assertEqual(full["P3"]["requests"], ["H04"])
    check.assertFalse(full["P3"]["ready"])
    check.assertFalse(shared["P3"]["ready"])
    check.assertTrue(shared["P2"]["ready"])
    check.assertEqual(shared["P2"], full["P2"])
    check.assertFalse(any("H04" in row["requests"] for row in shared.values()))


def check_pending_response(key, received):
    from servidor.investigacion.ayuda import authorized_consumers, requests
    from servidor.investigacion.grafo import snapshot

    case = requests(key)["H04"]
    check.assertEqual(list(case["responses"].values()), [received])
    check.assertEqual((case["accepted"], case["reviews"], case["opinions"], case["grants"]),
                      (None, {}, {}, []))
    check.assertEqual(authorized_consumers(snapshot(key), case), set())
    check_private_branch(key)


def check_deadline(base, leaf, resources, trust, profile):
    """La espera del bloqueo puede consumir el último segundo de una plaza."""
    from servidor.administracion.models import Project
    from servidor.agentes import memoria, mercado, relevo
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.acciones import timeline

    key, event = leaf["project_id"], leaf["event_id"]
    rows = timeline(key, event_id=event)
    now = int(time.time())
    budget = dict(task_version=leaf["task_version"], research_margin=2000, handoff_margin=1000)

    def enter(name, transport):
        person = Participant(resources, trust, base / name, alias=name)
        host = ConnectedTrial(key, event, clock=lambda: now)
        lease = person.enter(host, transport, lambda: now, profile, leaf["task_id"],
                             specialty=leaf["skill"], known_task_version=leaf["task_version"])
        return person, lease

    @contextmanager
    def wait_until_expiry(target=Project.objects, method="select_for_update", *, holder=None):
        # Cada intento empieza con el mismo segundo restante en el kit.
        # Solo avanza el reloj del servidor durante la espera simulada.
        observed = now
        original = getattr(target, method)

        def delayed(*args, **kwargs):
            nonlocal observed
            result = original(*args, **kwargs)
            observed = deadline
            return result

        check.assertEqual(now, deadline - 1)
        service = (holder or first).host.service
        with patch.object(service, "clock", lambda: observed), patch.object(target, method, delayed):
            yield
        check.assertEqual(observed, deadline)

    first, lease = enter("Vega", "rest")
    deadline = lease["expires_at"]
    now = deadline - 1
    note = save(first, 4)
    renewal = dict(reservation_id=first.rid, presence="working", progress=first.progress)
    history = list(rows.values())
    progress = rows.get(kind="handoff.progress")
    renewals = rows.filter(kind="market.renew")
    check.assertFalse(renewals.exists())
    with transaction.atomic():
        tentative = first.action("renew_reservation", **renewal)
        check.assertEqual(renewals.get().data["progress_sequence"], progress.sequence)
        check.assertEqual(tentative["expires_at"], now + 600)
        transaction.set_rollback(True)
    connection.close()
    check.assertEqual(first.host.brief(first.session, **budget)["status"], "reserved")
    check.assertEqual(list(rows.values()), history)
    check.assertEqual(rows.get(kind="handoff.progress").data["input"]["progress_id"], first.progress)
    check.assertEqual(mercado.open_task_ids(key, event, now=now), [])
    check.assertEqual(mercado.open_task_ids(key, event, now=deadline), [leaf["task_id"]])
    extended = first.action("renew_reservation", **renewal)
    check.assertEqual(extended, tentative)
    now = deadline
    check.assertEqual(first.action("renew_reservation", **renewal), extended)
    check.assertEqual(renewals.get().data["progress_sequence"], progress.sequence)
    check.assertEqual(first.action("reserve_task", **first.spot)["reservation_id"], first.rid)
    check.assertEqual(mercado.open_task_ids(key, event, now=now), [])
    timely = deliver(base, first, leaf, 1, contribution="inventario")
    receipt = first.action("get_outcome", delivery_id=timely["delivery_id"])
    check.assertFalse(receipt["late"])
    deadline = extended["expires_at"]
    now = deadline - 1
    last = save(first, 5)
    before = list(rows.values())
    for op, fields in (
            ("renew_reservation", dict(renewal, progress=first.progress)),
            ("save_progress", last),
            ("save_progress", dict(note, progress_id="otro")),
            ("release_task", dict(reservation_id=first.rid, progress_id=first.progress))):
        with wait_until_expiry():
            first.action(op, **fields, expected="reservation_expired")
        check.assertEqual(list(rows.values()), before)

    # La lectura empezó con plaza. El kit debe volver a consultar al vencer.
    check.assertEqual(first.host.brief(first.session, **budget)["status"], "reserved")
    with wait_until_expiry(memoria, "session_brief"), check.assertRaises(Rejected) as stale:
        first.host.brief(first.session, **budget)
    check.assertEqual(stale.exception.error, dict(code="context_changed", recheck_required=True))
    with wait_until_expiry():
        first.action("reserve_task", **first.spot, expected="reservation_changed")
    check.assertEqual(list(rows.values()), before)

    # O09 conserva la plaza histórica. El primer acuse no cambia de fecha y
    # la versión siguiente se recibe justo al vencer la prórroga.
    box, owner, body = stage(base, first, leaf, 2, contribution="inventario")

    def dispatch(op, data):
        with wait_until_expiry():
            return first.call(op, data)

    saved = box.deliver(**owner, authorized=first.allowed, dispatch=dispatch,
                        register=lambda ref: first.host.expect(first.session, ref))
    now = deadline
    check.assertTrue(saved["late"])
    check.assertEqual(first.host.brief(first.session, **budget)["status"], "available")
    check.assertEqual(first.action("get_outcome", delivery_id=timely["delivery_id"]), receipt)
    second, replacement = enter("Iris", "mcp")
    check.assertEqual(replacement["slot_id"], lease["slot_id"])
    check.assertNotEqual(second.rid, first.rid)
    check.assertEqual(replacement["expires_at"], deadline + 600)
    check.assertEqual(rows.filter(kind="market.reserve").last().data["at"], deadline)
    check_extract(replacement["handoff"], last, first)
    check.assertEqual(second.host.brief(second.session, **budget)["status"], "reserved")
    next_note = save(second, 6)
    now += 1
    # Una entrega nueva de la reserva caducada también llega a su titular,
    # sin desplazar a quien ya ocupó la plaza ni cambiar su avance.
    third = deliver(base, first, leaf, 3, contribution="inventario")
    check.assertTrue(first.action("get_outcome", delivery_id=third["delivery_id"])["late"])
    check.assertEqual(second.host.brief(second.session, **budget)["status"], "reserved")
    after = list(rows.values())
    repeated = first.call("submit_delivery", body)
    check.assertEqual({k: repeated[k] for k in saved}, saved)
    second.action("get_outcome", delivery_id=body["delivery_id"], expected="permission_denied")
    first.action("renew_reservation", **renewal, expected="reservation_expired")
    check.assertEqual(relevo.handoff(key, session=second.session, reservation_id=second.rid, now=now),
                      replacement["handoff"])
    check.assertEqual(list(rows.values()), after)
    check.assertEqual(rows.filter(kind="market.reserve").count(), 2)
    check.assertEqual(rows.filter(kind="market.renew").count(), 1)
    check.assertEqual(rows.filter(kind="handoff.progress").last().data["input"]["progress_id"],
                      next_note["progress_id"])
    check.assertEqual([(row.data["at"], row.data["late"], row.data["input"]["reservation_id"])
                       for row in rows.filter(kind="handoff.delivery")],
                      [(lease["expires_at"], False, first.rid), (deadline, True, first.rid),
                       (deadline + 1, True, first.rid)])
    first.acknowledge(box, box.reference(**owner))
    # Al vencer solo la plaza durante la espera, O12 sigue autorizado.
    deadline = replacement["expires_at"]
    now = deadline - 1
    tokens = dict(confirmed=0, source="environment", pending=0)
    second.action("close_session", tokens=tokens, expected="open_reservations")
    with wait_until_expiry(holder=second):
        second.close_session(tokens=tokens, progress_id=second.progress)
    closed = rows.get(kind="usage.declared", actor_id=second.agent_id)
    check.assertEqual(closed.data["at"], deadline)
    # Sin plaza ni acuses pendientes, O12 aún requiere una sesión vigente
    # al obtener el bloqueo. El permiso inicial no sobrevive a la espera.
    deadline = first.host.service.admissions[first.session.session_id].expires_at
    now = deadline - 1
    before = list(rows.values())
    with wait_until_expiry():
        first.action("close_session", tokens=tokens, expected="permission_denied")
    check.assertEqual(list(rows.values()), before)
    check.assertNotIn(first.session.session_id, first.host.service.closed)


@contextmanager
def reversible_fund():
    """Como en TestCase, permitir operaciones duraderas y revertir todo el caso."""
    from django.test import TestCase

    atomics = TestCase._enter_atomics()
    try:
        yield
    finally:
        TestCase._rollback_atomics(atomics)


def check_usage_after_reconnect(key, original, counters):
    """El primer acuse del canal puede corresponder al segundo acumulado."""
    from servidor.agentes import consumo
    from servidor.investigacion.acciones import timeline

    rows = timeline(key)
    rid = original["reservation_id"]
    lease = rows.get(kind="market.reserve", data__reservation_id=rid)
    reservations = {rid: lease}
    with reversible_fund():
        # Simular solo la ausencia de canal al recibir el primer informe.
        # La reserva, la entrega, los informes y el acuse son persistidos.
        with patch.object(consumo, "tracks_usage", return_value=False):
            first = dict(counters, tokens=40, final=False)
            check.assertEqual(consumo.report_usage(key, counters=first, **original), 40)
        cut = rows.last().sequence
        final = dict(counters, revision=2)
        check.assertEqual(consumo.report_usage(key, counters=final, **original), 60)
        check.assertEqual(consumo.report_usage(key, counters=final, **original), 0)
        check.assertEqual(rows.filter(kind="usage.received", sequence__gt=cut).count(), 1)
        before = consumo.task_totals(key, timeline(key, until=cut), reservations)
        check.assertEqual((before["volunteers"]["runs"], before["unreported_reservations"]), (0, 1))
        current = consumo.task_totals(key, rows, reservations)
        volunteers = current["volunteers"]
        check.assertEqual((volunteers["runs"], volunteers["measured"], volunteers["reconciled_runs"],
                           current["unreported_reservations"]), (1, 100, 1, 0))
        # El estudio no puede incorporar los 40 tokens sin acuse previo.
        check.assertEqual(consumo.runs_at_cut(key, rows, reservations, after={rid: cut}), {rid: {}})


def check_usage_during_pause(key, original, counters):
    """Conciliar una entrega en pausa sin reabrir la plaza cedida."""
    from servidor.agentes import consumo
    from servidor.investigacion.acciones import timeline

    rows = timeline(key)
    rid = original["reservation_id"]
    leases = {rid: rows.get(kind="market.reserve", data__reservation_id=rid)}
    cut = rows.last().sequence
    with reversible_fund():
        first = dict(counters, tokens=40, final=False)
        check.assertEqual(consumo.report_usage(key, counters=first, **original), 40)
        with patch.object(consumo, "tracks_usage", return_value=False):
            middle = dict(first, revision=2, tokens=70)
            check.assertEqual(consumo.report_usage(key, counters=middle, **original), 30)
        before_final = rows.last().sequence
        final = dict(counters, revision=3)
        check.assertEqual(consumo.report_usage(key, counters=final, **original), 30)
        check.assertEqual(consumo.report_usage(key, counters=final, **original), 0)
        check.assertEqual(list(rows.filter(sequence__gt=cut).values_list("kind", flat=True)),
                          ["usage.received", "usage.received"])

        # El corte anterior conserva 40. El operativo ve el acumulado de 100
        # y el estudio solo conserva la serie continua anterior al hueco.
        before = consumo.task_totals(key, timeline(key, until=before_final), leases)["volunteers"]
        current = consumo.task_totals(key, rows, leases)["volunteers"]
        check.assertEqual((before["measured"], before["pending_runs"]), (40, 1))
        check.assertEqual((current["runs"], current["measured"], current["reconciled_runs"]), (1, 100, 1))
        study = consumo.runs_at_cut(key, rows, leases, after={rid: cut})
        check.assertEqual(study[rid], {counters["run_id"]: consumo.Observation("measured", 40, False, "kit")})


def check_founder_budget(project, event, other, admin):
    """J31. Perder la plaza durante la llamada no devuelve el saldo retenido."""
    from servidor.agentes import consumo, fundadores, mercado
    from servidor.investigacion.acciones import append, editing, timeline

    # Empezar otro día y otra factura sin cambiar las identidades del ensayo.
    book = fundadores._Book(None)
    config = book.config or {}
    day = fundadores.DAY
    now = (max(book.now, config.get("period_end", 0)) // day + 1) * day
    models = fundadores.PROFILES
    identities = config.get("identities", {name: f"j31-{i}" for i, name in enumerate(models)})
    first, second, third = list(identities.values())[:3]
    a = mercado.Session(first, "sesion-j31-a", frozenset({"inventario"}), 60, 200)
    b = mercado.Session(second, "sesion-j31-b", frozenset({"inventario"}), 60, 200)
    rates = {model: dict(input=2, cache=2, output=2, version="j31") for model in models.values()}
    fundadores.connect(user=admin, identities=identities, daily_tokens=160, individual={first: 110},
                       period_start=now, period_end=now + day, included_micros=320, rates=rates,
                       included_only=True, now=now, reason="Fondo ficticio de dos proyectos")

    # Simular la asignación y retirada de plazas. El libro y las consultas de
    # vigencia y consumo leen los movimientos persistidos en la transacción.
    events = {project.pk: event, other.pk: other.root_id}

    def movement(key, kind, data):
        with editing(key) as target:
            append(target, events[key], kind=kind, actor_id=data["agent_id"],
                   reason="Plaza de ensayo J31", data=data)

    def reserve(key, *, session, founder, now, **fields):
        check.assertTrue(founder)
        data = dict(fields, event_id=events[key], agent_id=session.agent_id, session_id=session.session_id,
                    reservation_id=str(uuid4()), at=now, expires_at=now + 600,
                    released=False, founder=founder)
        movement(key, "market.reserve", data)
        return data

    def start(key, session, run_id, maximum):
        return fundadores.start(key, session=session, task_id="j31", task_version=1,
                                role="round_proposal", slot_id="j31", run_id=run_id,
                                maximum_tokens=maximum, margin=10, reason="Llamada ficticia", now=now)

    def usage(key):
        report = consumo.coverage(key, period="dia", now=now)
        return report["founder_reserved_tokens"], report["founders"]["measured"]

    with patch.object(fundadores, "reserve_task", reserve):
        lease = start(project.pk, a, "j31-a", 100)
        pending = dict(run_id="j31-a", reservation_id=lease["reservation_id"])
        check.assertEqual(fundadores.require_pending_run(project.pk, a, now=now, **pending), now + day)
        with check.assertRaises(PermissionDenied):
            fundadores.require_pending_run(other.pk, a, now=now, **pending)
        with check.assertRaises(Rejected) as duplicate:
            start(project.pk, a, "j31-a", 100)
        check.assertEqual(duplicate.exception.error["code"], "run_already_started")
        # La renovación por otra sesión revoca el depósito durante la llamada.
        revoked = replace(a, session_id="sesion-j31-a-revocada")
        movement(project.pk, "market.renew", dict(lease, session_id=revoked.session_id, at=now))
        with check.assertRaises(PermissionDenied):
            fundadores.require_pending_run(project.pk, a, now=now, **pending)
        # La sesión que renovó la plaza no hereda el turno ni la liquidación.
        with check.assertRaises(PermissionDenied):
            fundadores.require_pending_run(project.pk, revoked, now=now, **pending)
        with check.assertRaises(PermissionDenied):
            fundadores.settle(project.pk, session=revoked, run_id="j31-a", input_tokens=90,
                              cache_tokens=10, output_tokens=10, now=now)
        check.assertEqual((usage(project.pk), usage(other.pk)), ((110, 0), (0, 0)))
        now += 1
        # Comprobar también la liberación y volver a la renovación ajena.
        # Así la liberación no puede ocultar una sesión contada de más.
        with transaction.atomic():
            movement(project.pk, "market.release", dict(lease, released=True, at=now))
            with check.assertRaises(PermissionDenied):
                fundadores.require_pending_run(project.pk, a, now=now, **pending)
            check.assertEqual((usage(project.pk), usage(other.pk)), ((110, 0), (0, 0)))
            transaction.set_rollback(True)
        with check.assertRaises(Rejected) as pending_call:
            start(project.pk, a, "j31-c", 1)
        check.assertEqual(pending_call.exception.error["code"], "request_in_flight")
        with check.assertRaises(Rejected) as blocked:
            start(project.pk, replace(a, session_id="otra-j31"), "j31-c", 1)
        check.assertEqual(blocked.exception.error["code"], "token_limit")
        # El límite individual es del fundador en el fondo compartido, no por
        # proyecto. Con 110 tokens retenidos en el original, otra sesión del
        # mismo fundador en el segundo proyecto tampoco admite 1 + 10 tokens.
        retained = fundadores.summary(user=admin, now=now)
        other_rows = list(timeline(other.pk).values())
        with check.assertRaises(Rejected) as crossed:
            start(other.pk, replace(a, session_id="sesion-j31-a-otro-proyecto"), "j31-e", 1)
        check.assertEqual(crossed.exception.error["code"], "token_limit")
        check.assertEqual((usage(project.pk), usage(other.pk)), ((110, 0), (0, 0)))
        check.assertEqual(fundadores.summary(user=admin, now=now), retained)
        check.assertEqual((retained["reserved_tokens"], retained["reserved_micros"],
                           retained["pending_runs"]), (110, 220, 1))
        check.assertEqual(list(timeline(other.pk).values()), other_rows)
        check.assertNotIn("j31-e", fundadores._Book(now).runs)
        sibling = start(other.pk, b, "j31-b", 40)
        check.assertEqual((usage(project.pk), usage(other.pk)), ((110, 0), (50, 0)))
        held = fundadores.summary(user=admin, now=now)
        check.assertEqual(held["active_sessions"], 2)
        check.assertEqual((held["reserved_tokens"], held["reserved_micros"], held["pending_runs"],
                           held["token_zero_reason"], held["credit_zero_reason"]),
                          (160, 320, 2, "reserved", "reserved"))

        measurement = dict(session=a, run_id="j31-a", input_tokens=90, cache_tokens=10,
                           output_tokens=10, now=now)
        with check.assertRaises(PermissionDenied):
            fundadores.settle(other.pk, **measurement)
        check.assertTrue(fundadores.settle(project.pk, **measurement))
        check.assertFalse(fundadores.settle(project.pk, **measurement))
        with check.assertRaises(ValueError):
            fundadores.settle(project.pk, **dict(measurement, output_tokens=11))
        check.assertEqual((usage(project.pk), usage(other.pk)), ((0, 110), (50, 0)))
        balance = fundadores.summary(user=admin, now=now)
        check.assertEqual((balance["active_sessions"], balance["pending_runs"],
                           balance["spent_micros"], balance["reserved_micros"]), (1, 1, 220, 100))
        # Queda una plaza y el tercer fundador no ha gastado nada. Los 50
        # tokens retenidos en B agotan el saldo común también para A.
        c = replace(a, agent_id=third, session_id="sesion-j31-c")
        with check.assertRaises(Rejected) as reserved:
            start(project.pk, c, "j31-f", 1)
        check.assertEqual(reserved.exception.error["code"], "token_limit")
        check.assertEqual(fundadores.summary(user=admin, now=now), balance)
        fundadores.require_pending_run(other.pk, b, run_id="j31-b",
                                       reservation_id=sibling["reservation_id"], now=now)
        check.assertTrue(fundadores.settle(other.pk, session=b, run_id="j31-b", input_tokens=30,
                                           cache_tokens=10, output_tokens=10, now=now))
        with check.assertRaises(Rejected) as exhausted:
            start(other.pk, b, "j31-d", 1)
        check.assertEqual(exhausted.exception.error["code"], "token_limit")
        check.assertEqual((usage(project.pk), usage(other.pk)), ((0, 110), (0, 50)))
        final = fundadores.summary(user=admin, now=now)
        check.assertEqual(final["active_sessions"], 1)  # Solo B conserva su plaza.
        check.assertEqual((final["status"], final["confirmed_tokens"], final["spent_micros"],
                           final["reserved_tokens"], final["reserved_micros"], final["pending_runs"]),
                          ("exhausted", 160, 320, 0, 0, 0))
        check.assertEqual((final["token_zero_reason"], final["credit_zero_reason"]), ("spent", "spent"))


def exercise(base):
    folder, kit = base / "salas", base / "kit"
    initial = run(folder, "--iniciar", "--json")
    artifacts = ensayo.artifacts()
    resources, trust = ensayo.publish(base, artifacts)
    profile = instalar.select_kit(json.loads(artifacts[instalar.BASE + "catalogo.json"]), instalar.PROFILE)
    with local.open_trial(folder, write=True) as project:
        from django.contrib.auth import get_user_model
        from servidor.administracion.estado import intervention_history, project_state
        from servidor.administracion.models import Project
        from servidor.administracion.observatorio import overview
        from servidor.agentes import canales, consumo, memoria, mercado, relevo
        from servidor.agentes.models import DeliveryBinding, FounderEvent, UsageReport
        from servidor.agentes.participacion import ConnectedTrial
        from servidor.investigacion.acciones import timeline
        from servidor.investigacion.ayuda import request_help, requests, respond_private, verify
        from servidor.investigacion.models import Delivery, Task

        manager, admin = administrator()
        key = project.pk
        rows = timeline(key)
        first, other = initial["leaves"]
        check.assertEqual([first["question_id"], other["question_id"]], ["P2", "P3"])
        leaf = local.select_leaf(initial, "P2")
        event = leaf["event_id"]
        url, panel = f"/p/{key}/?pregunta=P2", f"/gestion/p/{key}/"
        budget = dict(task_version=leaf["task_version"], research_margin=2000, handoff_margin=1000)
        private = []

        def enter(root, alias, credit, transport):
            person = Participant(resources, trust, root, alias=alias)
            now = int(time.time())
            host = ConnectedTrial(key, event, clock=lambda: now)
            lease = person.enter(host, transport, lambda: now, profile, leaf["task_id"], credit_name=credit,
                                 specialty=leaf["skill"], known_task_version=leaf["task_version"])
            sid = person.session.session_id
            private.extend((sid, sha256(sid.encode()).hexdigest(), person.rid))
            check.assertEqual(host.brief(person.session, **budget)["status"], "reserved")
            return person, lease["handoff"]

        origin, extract = enter(kit, "Maia", "Sede Norte", "rest")
        check.assertIsNone(extract)
        last = save(origin, 1)
        private.extend(last[k] for k in ("progress_id", "finding", "doubt", "next_step", "reason"))
        box, owner, body = stage(instalar.private(kit / "entregas"), origin, leaf, 1, contribution="calendario")
        uid = owner["delivery_id"]
        private.extend((uid, body["text"], body["run_id"]))

        def interrupt(op, data):
            check.assertEqual(op, "submit_delivery")
            origin.call(op, data)
            raise ConnectionAbortedError

        with check.assertRaises(ConnectionAbortedError):
            box.deliver(**owner, authorized=origin.allowed, dispatch=interrupt,
                        register=lambda ref: origin.host.expect(origin.session, ref))
        receipt = origin.action("get_outcome", delivery_id=uid)
        check.assertEqual(receipt["tracking_url"], origin.link)
        check.assertFalse(DeliveryBinding.objects.get(pk=uid).acknowledged)
        call = request_help(key, other["event_id"], actor_id="Equipo", request_id="H04", category="datos",
                            attempts="Lectura del registro", need="Detalle privado de inventario",
                            action="Revisar la semana", responsible="Sede")
        check_private_branch(key)
        answer = "Inventario semanal ficticio de la sala"
        hidden = ["Detalle privado de inventario", answer]
        received = respond_private(key, "H04", user=admin, expected=call.sequence, request_uid=str(call.pk),
                                   token=str(uuid4()), response=answer)
        reviewer = get_user_model().objects.create_superuser(username="revisora", password=None)
        decision = dict(expected=call.sequence, request_uid=str(call.pk), response_sequence=received.sequence,
                        response_uid=str(received.pk), accepted=True, reason="Semana comprobada", consumers=[])
        check_pending_response(key, received)
        tab = activation_tab(manager, "es")
        draft = inspect_activation(tab.get("/nueva/"), {}, "es")
        draft.update(question="¿Qué turnos faltan?", context="Inventario de ensayo")
        pause(project, admin, "pause")
        paused_usage = (FounderEvent.objects.count(), UsageReport.objects.count())
        before = list(rows.values())
        with check.assertRaisesRegex(PermissionDenied, "pausa"):
            verify(key, "H04", user=reviewer, **decision)
        check.assertEqual(list(rows.values()), before)
        check_pending_response(key, received)
        # La admisión de consulta no genera un enlace en pausa. El comprobante
        # y la entrada original siguen resolviendo el mismo seguimiento.
        profile_at_join = origin.host.session_profile(origin.session.session_id, origin.agent_id)
        check.assertIsNone(canales.recovery_tracking(key, event, session=origin.session, profile=profile_at_join))
        check.assertEqual(canales.session_tracking(key, event, origin.session), origin.link)
        check.assertEqual(list(rows.values()), before)
        paused = rows.get(kind="project.pause").sequence
        observed = rows.last().data["observed"]
        check.assertFalse(observed["new_assignments_allowed"])
        check.assertEqual(observed["reserved_tasks"], 0)
        check.assertEqual(observed["market"]["participants"], 1)
        deadline = rows.get(kind="market.reserve").data["expires_at"]
        check.assertEqual(mercado.open_task_ids(key, event, now=deadline), [])
        check.assertEqual(origin.host.brief(origin.session, **budget)["status"], "paused")
        origin.action("renew_reservation", reservation_id=origin.rid, presence="working",
                      progress="Lectura de la semana", expected="task_no_longer_open")
        origin.action("reserve_task", **origin.spot, expected="task_no_longer_open")
        origin.action("explore", scope="recommended", expected="task_no_longer_open")
        check.assertEqual(origin.call("explore", {"scope": "public"})["open_task_ids"], [])
        # Consultar el acuse no confirma su recepción en el kit.
        queried = list(rows.values())
        for attempt in range(3):
            if attempt == 2:
                connection.close()
            check.assertEqual(origin.action("get_outcome", delivery_id=uid), receipt)
            check.assertFalse(DeliveryBinding.objects.get(pk=uid).acknowledged)
            check.assertEqual(list(rows.values()), queried)
        origin.action("release_task", reservation_id=origin.rid, progress_id=origin.progress)
        candidate = mercado.Session("Sol", "consulta", frozenset({"observación", "inventario"}), 60, 16000)
        check.assertEqual(mercado.recommendations(key, session=candidate), [])
        check.assertEqual(mercado.trial_leaves(key, until=paused), {})
        with check.assertRaises(Rejected) as denied:
            mercado.reserve_task(key, session=candidate, **origin.spot)
        check.assertEqual(denied.exception.error["code"], "task_no_longer_open")
        with check.assertRaises(Rejected):
            local.select_leaf(initial, "P2")
        check.assertEqual(rows.filter(kind="market.reserve").count(), 1)
        check.assertFalse(rows.filter(kind="market.renew").exists())
        check.assertEqual(list(rows.filter(sequence__gt=paused).values_list("kind", flat=True)),
                          ["project.effects", "market.release"])
        counters = dict(run_id=body["run_id"], revision=1, state="measured",
                        tokens=100, source="kit", final=True, corrected=False)
        original_report = dict(session=origin.session, reservation_id=origin.rid, delivery_id=uid)
        check_usage_during_pause(key, original_report, counters)
        progress = rows.get(kind="handoff.progress")
        check.assertEqual(overview(key, user=admin, since=paused)["progress"], {"P2": progress.occurred_at})
        history = list(rows.values())
        guest = Participant(resources, trust, base / "otro", alias="Maia")
        check.assertNotEqual(guest.agent_id, origin.agent_id)
        check_recovery(guest, leaf, uid, receipt, owner=False)
        holder = Participant(resources, trust, kit, alias="Nube", expected_agent_id=origin.agent_id)
        check_recovery(holder, leaf, uid, receipt, owner=True)
        check.assertFalse(DeliveryBinding.objects.get(pk=uid).acknowledged)
        check.assertEqual((FounderEvent.objects.count(), UsageReport.objects.count()), paused_usage)
        samples = {}
        projects = Project.objects.count()
        for lang in ("es", "en"):
            public = client().get(url, HTTP_ACCEPT_LANGUAGE=lang)
            control = manager.get(panel, HTTP_ACCEPT_LANGUAGE=lang)
            # Revalidar el borrador al volver desde el panel. Django no restaura
            # el historial del navegador. Conservar explícitamente el intento.
            check.assertEqual(tab.get(panel).status_code, 200)
            back = submit(tab, "/nueva/", dict(draft, language=lang))
            check.assertEqual(back.status_code, 200)
            check.assertEqual(inspect_activation(back, draft, lang), draft)
            fresh = tab.get("/nueva/", HTTP_REFERER=panel)
            check.assertEqual(fresh.status_code, 200)
            check.assertNotEqual(inspect_activation(fresh, {}, lang)["activation_id"], draft["activation_id"])
            check.assertEqual(Project.objects.count(), projects)
            check.assertEqual(list(rows.values()), history)
            samples[lang] = dict(paused=public, panel=control)
            doc = read(public, lang, private + hidden)
            check.assertIn("Proyecto en pausa" if lang == "es" else "Project paused", str(doc))
            one(doc, id="ficha")
            one(doc, id="canal")
            check.assertFalse(any(elements(doc, id="relevo")))
            advances = one(read(control, lang, private), id="avances")
            check.assertEqual(urlsplit(href(one(advances, "a"))).fragment, "ficha")

        # N9-M27. Conservar el intento al consultar el corte anterior a la pausa.
        counts = activation_counts()
        with transaction.atomic():
            created = submit(tab, "/nueva/", draft)
            check.assertEqual(created.status_code, 302)
            check.assertEqual(tuple(a - b for a, b in zip(activation_counts(), counts)), (1, 1, 1, 0, 0))
            check.assertEqual(submit(tab, "/nueva/", draft).url, created.url)
            conflict = submit(tab, "/nueva/", dict(draft, context="Otro inventario"))
            check.assertEqual(conflict.status_code, 409)
            check.assertEqual(Project.objects.count(), projects + 1)
            control_project = Project.objects.get(pk=created.url.split("/")[2])
            control_rows = timeline(control_project.pk)
            start = control_rows.get()
            check.assertEqual((start.kind, start.event_id), ("round.start", control_project.root_id))
            pause(control_project, admin, "pause")
            saved = list(control_rows.values())
            paused_counts = activation_counts()
            historical = f"{created.url}?corte={start.sequence}"
            response = tab.get(historical)
            check.assertEqual((response.status_code, response["Content-Language"]), (200, "en"))
            switched = submit(tab, "/idioma/", dict(language="es", next=historical))
            check.assertEqual((switched.status_code, switched.url), (302, historical))
            response = tab.get(switched.url)
            check.assertEqual((response.status_code, response["Content-Language"]), (200, "es"))
            back = submit(tab, "/nueva/", dict(draft, language="es"))
            check.assertEqual(back.status_code, 200)
            restored = inspect_activation(back, draft, "es")
            check.assertEqual(restored, draft)
            retry = submit(tab, "/nueva/", restored)
            check.assertEqual((retry.status_code, retry.url), (302, created.url))
            check.assertEqual(activation_counts(), paused_counts)
            check.assertEqual(Project.objects.get(pk=control_project.pk).root_id, start.event_id)
            check.assertEqual(project_state(control_project.pk), "paused")
            check.assertEqual(list(control_rows.values()), saved)
            check.assertEqual(list(rows.values()), history)
            transaction.set_rollback(True)
        check.assertEqual(activation_counts(), counts)
        check.assertEqual(Project.objects.count(), projects)

    waiting = run(folder, "--iniciar", "--json")
    check.assertEqual((waiting["project_id"], waiting["leaves"], waiting["waiting"]), (key, [], True))
    check.assertIn("Hoja no disponible", run(folder, "--hoja", "P2", "--reservar", str(base / "nunca"), status=2))
    check.assertFalse((base / "nunca").exists())
    links = {p: p.read_bytes() for p in kit.glob("agentes/*/recibos/*.txt")}
    check.assertEqual(list(links.values()), [(origin.link + "\n").encode("ascii")])
    recovered = run(folder, "--hoja", "P2", "--recuperar", str(kit), "--transporte", "mcp",
                    "--idioma", "en", "--json")
    fields = ("reception", "receipt_id", "received_at", "late", "tracking_url", "task_id",
              "task_version", "target_version")
    check.assertEqual(recovered, {k: receipt[k] for k in fields})
    check.assertEqual({p: p.read_bytes() for p in kit.glob("agentes/*/recibos/*.txt")}, links)
    check.assertEqual(box.pending(agent_id=owner["agent_id"], session_id=owner["session_id"]), [])
    saved = box.deliver(**owner, authorized=lambda _: False, dispatch=check.fail)
    with local.open_trial(folder, write=True) as project:
        check.assertEqual(list(rows.values()), history)
        original = relevo._receipt(rows.get(kind="handoff.delivery"))
        check.assertEqual(saved, {k: v for k, v in original.items() if k != "tracking_url"})
        check.assertTrue(DeliveryBinding.objects.get(pk=uid).acknowledged)
        check.assertEqual((Delivery.objects.count(), Task.objects.count()), (1, 1))
        check.assertEqual(mercado.recommendations(key, session=candidate), [])
        check_pending_response(key, received)
        pause(project, admin, "resume")
        resumed = rows.get(kind="project.resume")
        check.assertEqual(resumed.data["reverses"], paused)
        check.assertEqual(set(mercado.trial_leaves(key, until=resumed.sequence)), {"P2"})
        check.assertEqual(rows.last().data["observed"]["market"]["participants"], 0)
        with check.assertRaisesRegex(PermissionDenied, "Otra persona"):
            verify(key, "H04", user=admin, **decision)
        check_pending_response(key, received)

    current = run(folder, "--iniciar", "--json")
    check.assertEqual(current["leaves"], [first])
    with local.open_trial(folder, write=True) as project:
        check.assertEqual([o["question_id"] for o in local.available(project, "en")["leaves"]], ["P2"])
        with check.assertRaises(Rejected):
            local.select_leaf(initial, "P3")
        for offer, state in ((first, "available"), (other, "blocked")):
            brief = memoria.session_brief(key, session=candidate, task_id=offer["task_id"],
                                          **dict(budget, task_version=offer["task_version"]))
            check.assertEqual(brief["status"], state)
        successor, extract = enter(base / "sur", "Sol", "Sede Sur", "mcp")
        check_extract(extract, last, origin)
        second = save(successor, 2)
        private.extend(second[k] for k in ("progress_id", "finding", "doubt", "next_step", "reason"))
        deliver(base, successor, leaf, 1)
        before, after = rows.filter(kind="market.reserve")
        check.assertLess(before.sequence, paused)
        check.assertGreater(after.sequence, resumed.sequence)
        # Otra pausa, esta vez sin cesión. El plazo de la plaza sigue corriendo.
        pause(project, admin, "pause")
        deadline = after.data["expires_at"]
        check.assertEqual(mercado.recommendations(key, session=candidate, now=deadline), [])
        pause(project, admin, "resume")
        check.assertEqual(rows.last().data["observed"]["market"]["participants"], 1)
        check.assertEqual(mercado.recommendations(key, session=candidate, now=deadline - 1), [])
        available, = mercado.recommendations(key, session=candidate, now=deadline)
        check.assertEqual((available["question_id"], available["task_version"]), ("P2", leaf["task_version"]))
        check.assertEqual(mercado.open_task_ids(key, event, now=deadline), [leaf["task_id"]])
        check.assertFalse(rows.filter(kind__in=("market.reserve", "market.renew"),
                                      sequence__gt=after.sequence).exists())
        successor.close(0)
        check.assertEqual(rows.filter(kind="channel.join").count(), 2)
        check.assertEqual(rows.filter(kind="handoff.delivery").count(), 2)
        for lang in ("es", "en"):
            advances = one(page(manager, panel, lang, private), id="avances")
            path = href(one(advances, "a"))
            check.assertEqual(urlsplit(path).fragment, "relevo")
            samples[lang]["leaf"] = client().get(path, HTTP_ACCEPT_LANGUAGE=lang)
            doc = read(samples[lang]["leaf"], lang, private + hidden)
            one(one(doc, id="ficha"), "a", href="#relevo")
            chain = one(one(doc, id="canal"), id="relevo")
            for person, credit in ((origin, "Sede Norte"), (successor, "Sede Sur")):
                check.assertIn(credit, str(chain))
                one(chain, "a", href=person.link + "#entregas")
        check_pending_response(key, received)
        reservations = rows.filter(kind__in=("market.reserve", "market.renew"))
        saved_reservations = list(reservations.values())
        delivery = Delivery.objects.get(delivery_id=uid)
        with transaction.atomic():
            review = verify(key, "H04", user=reviewer, **decision)
            check.assertEqual(rows.get(kind="help.review"), review)
            check.assertIn("P3", mercado.trial_leaves(key, until=review.sequence))
            transaction.set_rollback(True)
        connection.close()
        check.assertFalse(rows.filter(kind="help.review").exists())
        check_pending_response(key, received)
        check.assertEqual(Delivery.objects.get(delivery_id=uid), delivery)
        check.assertEqual(list(reservations.values()), saved_reservations)
        accepted = verify(key, "H04", user=reviewer, **decision)
        check.assertEqual(requests(key)["H04"]["accepted"], accepted)
        check.assertEqual(verify(key, "H04", user=reviewer, **decision), accepted)
        check.assertEqual(rows.filter(kind="help.review").count(), 1)
        check.assertEqual(list(reservations.values()), saved_reservations)
        check.assertEqual(accepted.data["uses"], {})
        check.assertEqual(set(mercado.trial_leaves(key, until=accepted.sequence)), {"P2", "P3"})
        check.assertEqual(set(mercado.trial_leaves(key, until=resumed.sequence)), {"P2"})
        # J31. Los contadores externos y el fondo se concilian por separado.
        held = list(rows.values())
        held_projects = Project.objects.count()
        movements = FounderEvent.objects.count()
        reports = UsageReport.objects.count()
        check_usage_after_reconnect(key, original_report, counters)
        with reversible_fund():
            check.assertEqual(consumo.report_usage(key, counters=counters, **original_report), 100)
            check.assertEqual(consumo.report_usage(key, counters=counters, **original_report), 0)
            with check.assertRaises(ValueError):
                consumo.report_usage(key, counters=dict(counters, tokens=101), **original_report)
            with check.assertRaises(ValueError):
                consumo.report_usage(key, counters=dict(counters, revision=3), **original_report)
            isolate = submit(tab, "/nueva/", draft)
            check.assertEqual(isolate.status_code, 302)
            control = Project.objects.get(pk=isolate.url.split("/")[2])
            check.assertNotEqual(control.pk, key)
            with check.assertRaises(PermissionDenied):
                consumo.report_usage(control.pk, counters=counters, **original_report)
            check.assertEqual(consumo.totals(control.pk)["runs"], 0)
            leases = {origin.rid: rows.get(kind="market.reserve", data__reservation_id=origin.rid)}
            check.assertEqual(consumo.task_totals(key, rows, leases)["volunteers"]["measured"], 100)
            check.assertEqual(consumo.task_totals(control.pk, rows, leases)["volunteers"]["runs"], 0)
            check.assertEqual(UsageReport.objects.count(), reports + 1)
            check_founder_budget(project, event, control, admin)
            # Un alta de periodo, dos inicios y exactamente dos liquidaciones.
            check.assertEqual(FounderEvent.objects.count(), movements + 5)
        connection.close()
        check.assertEqual(list(rows.values()), held)
        check.assertEqual(Project.objects.count(), held_projects)
        check.assertEqual(FounderEvent.objects.count(), movements)
        check.assertEqual(UsageReport.objects.count(), reports)
        check_deadline(base, other, resources, trust, profile)
    with local.open_trial(folder):
        # La hoja es elegible al reanudar aunque la segunda reserva todavía la ocupe.
        first_pause, first_resume, second_pause, second_resume = intervention_history(key, user=admin)
        for start, end in ((first_pause, first_resume), (second_pause, second_resume)):
            check.assertEqual(end["reverses"]["sequence"], start["change"].sequence)
            check.assertEqual(start["resumed_by"], end["change"].sequence)
        for entry, leaves, participants in ((second_resume, {"P2"}, 1), (second_pause, set(), 1),
                                             (first_resume, {"P2"}, 0), (first_pause, set(), 1)):
            cut = entry["change"].sequence
            check.assertEqual(set(mercado.trial_leaves(key, until=cut)), leaves)
            check.assertIsNone(intervention_history(key, user=admin, until=cut)[-1]["observed"])
            observed = intervention_history(key, user=admin, until=entry["check"].sequence)[-1]
            check.assertEqual(observed["change"].sequence, cut)
            check.assertEqual(observed["observed"]["market"]["participants"], participants)
            check.assertEqual(observed["reverses"], entry["reverses"])
    print("P2 en relevo · P3 en espera · 0 reservas nuevas en pausa · ES/EN")
    print("P3 tras validar · 1 renovación · 2 reservas · 1 entrega a tiempo y 2 tardías")
    return samples


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
