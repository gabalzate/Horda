"""La Horda · I31. Duplicados de O09 y contadores de dos titulares de la misma plaza."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, connection, transaction

from kit import ensayo
from kit.nucleo import instalar
from kit.nucleo.envios import DeliveryRef, Outbox
from kit.nucleo.paquetes import Preview
from pruebas.evidencia_relevo_case import tariff_leaf
from pruebas.paquete_case import handoff_tariff
from pruebas.participacion_case import Participant
from pruebas.portal_case import administrator, check, reconnect, setup


START = 3600
HANDOFF = START + 60


@dataclass(frozen=True)
class Submission:
    person: Participant
    body: dict
    counters: dict
    box: Outbox
    attempt: DeliveryRef
    receipt: dict
    target: dict
    preview: Preview

    def retry(self, *, transport=None):
        # Duplicado en tránsito. La bandeja con recibo nunca reenvía O09.
        return self.person.call("submit_delivery", self.body, transport=transport)

    def report(self):
        return self.person.report_usage(self.attempt.delivery_id, self.counters)


def _postgres_pair(first, second):
    """La primera operación retiene su bloqueo hasta ver a la segunda esperando por ella."""
    from time import monotonic, sleep

    ready = Barrier(2, timeout=8)
    pids = [None, None]

    def run(index, operation):
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute("SET LOCAL statement_timeout = '12s'")
                cursor.execute("SELECT pg_backend_pid()")
                pids[index], = cursor.fetchone()
                if index:
                    ready.wait()
                    return operation()
                result = operation()
                ready.wait()
                check.assertNotEqual(*pids)
                deadline = monotonic() + 6
                while monotonic() < deadline:
                    cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [pids[1]])
                    if cursor.fetchone()[0]:
                        return result
                    sleep(0.02)
                check.fail(
                    f"PostgreSQL no mostró en 6 s que {getattr(first, '__name__', 'primera operación')} "
                    f"(PID {pids[0]}) bloqueara a {getattr(second, '__name__', 'segunda operación')} "
                    f"(PID {pids[1]})"
                )
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        return tuple(pool.map(run, (0, 1), (first, second)))


def together(first, second):
    """Verificar el bloqueo en PostgreSQL o sincronizar dos BEGIN IMMEDIATE en SQLite."""
    if connection.vendor == "postgresql":
        return _postgres_pair(first, second)
    ready = Barrier(2, timeout=8)

    def run(operation, lead):
        started = False

        def synchronize(execute, sql, params, many, context):
            nonlocal started
            if started or sql != "BEGIN IMMEDIATE":
                return execute(sql, params, many, context)
            started = True
            if not lead:
                ready.wait()
            result = execute(sql, params, many, context)
            if lead:
                ready.wait()
            return result

        try:
            with connection.execute_wrapper(synchronize):
                result = operation()
            check.assertTrue(started, "La operación no llegó a su transacción SQLite")
            return result
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(run, first, True)
        b = pool.submit(run, second, False)
        return a.result(), b.result()


def expired_handoff(folder):
    """D06. Dos instalaciones con el mismo alias retoman P30 sin cesión explícita."""
    from servidor.administracion.fuentes import preview_follow_up, record_follow_up, submit_source
    from servidor.agentes import mercado
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.acciones import timeline

    browser, admin = administrator()
    key, events, task = tariff_leaf(admin)
    event = events["P30"]
    rows = timeline(key, event_id=event)

    def source(question, title):
        return submit_source(project_id=key, event_id=events[question], contribution_id=uuid4(), citation=title)

    current = str(source("P30", "Tarifa vigente").pk)
    old = source("P30", "Anexo retirado")
    foreign = str(source("P31", "Calendario de otra rama").pk)
    files = ensayo.artifacts()
    resources, trust = ensayo.publish(folder, files)
    profile = instalar.select_kit(json.loads(files[instalar.BASE + "catalogo.json"]), instalar.PROFILE)
    now = START

    def enter(team, transport):
        person = Participant(resources, trust, folder / team, "Sol")
        host = ConnectedTrial(key, event, clock=lambda: now)
        lease = person.enter(host, transport, lambda: now, profile, task["task_id"],
                             known_task_version=task["task_version"])
        return person, lease

    origin, first = enter("norte", "rest")
    check.assertIsNone(first["handoff"])
    origin.save("borrador", current)
    now = first["expires_at"] - 1
    origin.action("save_progress", reservation_id=origin.rid, progress_id="otra-rama",
                  source_ids=[current], pending=[foreign], finding="Calendario", doubt="¿Qué sede?",
                  next_step="Leer el calendario", expected="unknown_source")
    origin.save("ultimo", current, str(old.pk), finding="Cálculo con el anexo retirado")
    scope = dict(user=admin, session_key=browser.session.session_key, source=old)
    draft = preview_follow_up(**scope, status="unavailable", expected_revision=0, message="Anexo sustituido")
    record_follow_up(**scope, ticket=draft["ticket"], private_reason="Corrección ficticia")
    check.assertEqual(mercado.open_task_ids(key, event, now=now), [])
    connection.close()

    now += 1
    successor, second = enter("sur", "mcp")
    check.assertNotEqual(origin.agent_id, successor.agent_id)
    check.assertNotEqual(origin.link, successor.link)
    check.assertNotEqual(origin.rid, successor.rid)
    for field in ("task_id", "task_version", "target_version", "slot_id"):
        check.assertEqual(second[field], first[field])
    # No sustituir el último avance por el borrador ni propagar texto sobre la fuente retirada.
    check.assertEqual(second["handoff"], dict(source_ids=[current], pending=[]))
    cut = rows.last().sequence
    with patch.object(origin, "host", successor.host):
        origin.call("reserve_task", dict(successor.spot, session_id=successor.session.session_id),
                    expected="session_mismatch")
    check.assertEqual(successor.action("reserve_task", **successor.spot), second)
    check.assertEqual(rows.last().sequence, cut)
    check.assertEqual(rows.filter(kind="market.reserve").count(), 2)
    check.assertFalse(rows.filter(kind="market.release").exists())
    check.assertEqual(list(rows.filter(kind="handoff.progress").values_list("data__input__progress_id", flat=True)),
                      ["borrador", "ultimo"])
    print("P30 · caducidad sin cesión · 2 instalaciones · 1 fuente vigente")


def prepare(folder, key, event, task, *, retry_first=True):
    from servidor.administracion.fuentes import submit_source
    from servidor.agentes import relevo
    from servidor.agentes.participacion import ConnectedTrial

    source = submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                           citation="Oferta B y contraste A", document_title="tarifas.csv",
                           passage="Fila B · importe en EUR y duración en horas.")
    uid = str(source.pk)
    files = ensayo.artifacts()
    resources, trust = ensayo.publish(folder, files)
    profile = instalar.select_kit(json.loads(files[instalar.BASE + "catalogo.json"]), instalar.PROFILE)
    now = START

    def clock():
        return now

    def submit(name, transport, tokens):
        contribution = "tarifas-" + name.lower()
        target, preview = handoff_tariff(key, event, uid, contribution_id=contribution)
        ref = preview.source_reference(uid, confirmed_sha256=preview.sha256)
        person = Participant(resources, trust, folder / "equipo", name)
        host = ConnectedTrial(key, event, clock=clock, approved_evidence=(ref,))
        lease = person.enter(host, transport, clock, profile, task["task_id"],
                             known_task_version=task["task_version"])
        person.save("avance-" + name, uid)
        owner = dict(agent_id=person.agent_id, session_id=person.session.session_id)
        # Cada equipo numera sus ejecuciones por separado.
        run = json.loads(preview.manifest)["document"]["run"]["run_id"]
        counters = dict(run_id=run, revision=1, state="measured", tokens=tokens,
                        source="environment", final=True, corrected=False)
        body = {k: task[k] for k in ("question_id", "task_id", "task_version", "target_version")}
        body.update(project_id=key, session_id=owner["session_id"], reservation_id=person.rid,
                    contribution_id=contribution, contribution_version="a1", delivery_id="envio-" + name,
                    run_id=run, source_ids=[uid], evidence_ref=ref,
                    text=f"{name} obtiene 60 EUR/h al dividir 240 EUR entre cuatro horas.")
        box = Outbox.create(folder / (name + ".sqlite"))
        delivery = box.stage(agent_id=person.agent_id, delivery=body)
        receipt = box.deliver(**owner, delivery_id=delivery, authorized=person.allowed, dispatch=person.call,
                              register=lambda attempt: host.expect(person.session, attempt))
        attempt = box.reference(**owner, delivery_id=delivery)
        return Submission(person, body, counters, box, attempt, receipt, target, preview), lease

    maia, first = submit("Maia", "rest", 80)
    check.assertIsNone(first["handoff"])
    # Ceder la plaza con la entrega ya registrada. La sesión sigue autorizada para conciliarla.
    def release():
        return maia.person.action("release_task", reservation_id=maia.person.rid, progress_id=maia.person.progress)

    def retry():
        return relevo.submit_delivery(key, session=maia.person.session, delivery=maia.body, now=now)

    if retry_first:
        repeated, released = together(retry, release)
    else:
        released, repeated = together(release, retry)
    check.assertEqual(repeated, dict(maia.receipt, tracking_url=maia.person.link))
    check.assertEqual(released["session_status"], "open")
    now = HANDOFF
    sol, second = submit("Sol", "mcp", 120)
    check.assertEqual(first["slot_id"], second["slot_id"])
    check.assertEqual(second["handoff"]["source_ids"], [uid])
    check.assertEqual(second["handoff"]["progress_id"], maia.person.progress)
    check.assertNotEqual(first["reservation_id"], second["reservation_id"])
    check.assertNotEqual(maia.person.agent_id, sol.person.agent_id)
    check.assertNotEqual(maia.attempt.session_id, sol.attempt.session_id)
    check.assertNotEqual(maia.preview.sha256, sol.preview.sha256)
    check.assertEqual(maia.body["run_id"], sol.body["run_id"])
    for own, other in ((maia, sol), (sol, maia)):
        own.person.call("submit_delivery", dict(own.body, delivery_id=other.attempt.delivery_id),
                        expected="permission_denied")
        own.person.action("get_outcome", delivery_id=other.attempt.delivery_id, expected="permission_denied")
        with check.assertRaises(PermissionDenied):
            own.person.report_usage(other.attempt.delivery_id, other.counters)
    return maia, sol


def attribution(rows, submission):
    """Contrastar la reserva original, la copia local, O10, la cita y el asiento de consumo."""
    from servidor.agentes.models import UsageReport
    from servidor.agentes.relevo import review_tariff_delivery
    from servidor.investigacion.models import Delivery

    person, attempt = submission.person, submission.attempt
    uid = attempt.delivery_id
    booking = rows.get(kind="market.reserve", actor_id=person.agent_id)
    check.assertEqual((booking.data["reservation_id"], booking.data["session_id"]),
                      (person.rid, attempt.session_id))
    entry = rows.get(kind="handoff.delivery", actor_id=person.agent_id)
    check.assertEqual(entry.data["input"], submission.body)
    stored = Delivery.objects.get(delivery_id=uid)
    saved = submission.box.local_receipt(scope=attempt.scope, session_id=attempt.session_id, delivery_id=uid)
    outcome = person.action("get_outcome", delivery_id=uid)
    check.assertEqual(saved, submission.receipt)
    check.assertEqual({k: outcome[k] for k in saved}, saved)
    check.assertEqual((str(stored.pk), stored.received_at.isoformat(), stored.agent_id, stored.tokens),
                      (saved["receipt_id"], saved["received_at"], person.agent_id, None))
    check.assertEqual((entry.data["receipt_id"], saved["delivery_sha256"], outcome["tracking_url"]),
                      (saved["receipt_id"], attempt.delivery_sha256, person.link))
    preview = submission.preview
    review = review_tariff_delivery(
        preview.release(confirmed_sha256=preview.sha256), pending_store=person.host.service.pending_store,
        attempt=attempt, receipt_id=saved["receipt_id"], expected_target=submission.target,
        confirmed_sha256=preview.sha256, as_of="2030-06-05T19:00:00Z")
    row, = review["receipt"].rows
    claim, = review["claims"]
    check.assertEqual((row.integrity, row.observed_sha256, review["receipt"].manifest),
                      ("match", saved["evidence_ref"]["sha256"], preview.manifest))
    check.assertEqual((claim["estado"], claim["obtenido"], claim["unit"], review["pending_claims"]),
                      ("respaldada", "60", "EUR/h", []))
    report = UsageReport.objects.get(reservation=booking, agent_id=person.agent_id)
    counters = {k: getattr(report, k) for k in submission.counters}
    check.assertEqual(counters, submission.counters)
    check.assertEqual(rows.get(kind="usage.received", actor_id=person.agent_id).data["report"], report.pk)
    return dict(booking=booking.data, receipt=outcome, task=stored.task_id,
                reservation=report.reservation_id, counters=counters)


def check_withdrawn_access(key, maia, sol):
    """La autorización de O10 depende del permiso local de cada titular."""
    from servidor.agentes.models import DeliveryBinding
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery, Task

    def records():
        return tuple(list(model.objects.order_by("pk").values()) for model in (Delivery, DeliveryBinding, Task))

    cut = timeline(key).last().sequence
    original = records()
    check.assertEqual(tuple(map(len, original)), (2, 2, 2))
    for own, other in ((maia, sol), (sol, maia)):
        person, uid = own.person, own.attempt.delivery_id
        other_id = other.attempt.delivery_id
        before = person.action("get_outcome", delivery_id=uid)
        check.assertEqual(before["receipt_id"], own.receipt["receipt_id"])
        person.local.pause()
        check.assertFalse(person.allowed("get_outcome"))
        connection.close()
        for delivery_id in (uid, other_id):
            person.action("get_outcome", delivery_id=delivery_id, expected="permission_denied")
        person.call("get_outcome", dict(session_id=other.attempt.session_id, delivery_id=other_id),
                    expected="session_mismatch")
        person.action("get_outcome", delivery_id=other_id, agent_id=other.person.agent_id,
                      project_id=key, task_id=other.attempt.scope.task_id, expected="invalid_input")
        check.assertEqual(other.person.action("get_outcome", delivery_id=other_id)["receipt_id"],
                          other.receipt["receipt_id"])
        person.local.resume(authorized=True)
        person.action("get_outcome", delivery_id=other_id, expected="permission_denied")
        check.assertEqual(person.action("get_outcome", delivery_id=uid), before)
        check.assertEqual(records(), original)
        check.assertEqual(timeline(key).last().sequence, cut)


def retry_with_progress(key, event, maia, sol, *, retry_first):
    """O09 de la titular anterior y un avance nuevo de Sol sobre la misma plaza."""
    from servidor.agentes import mercado, relevo
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import DeliveryBinding
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery

    rows = timeline(key, event_id=event)
    cut = timeline(key).last().sequence
    active = mercado.occupancy(key, until=cut, now=HANDOFF)
    check.assertEqual([rid for rid, _ in active[1]], [sol.person.rid])
    source, = sol.body["source_ids"]

    def advance():
        sol.person.save("segundo-avance-Sol", source)

    if retry_first:
        retry, _ = together(maia.retry, advance)
    else:
        _, retry = together(advance, maia.retry)
    check.assertEqual(retry, dict(maia.receipt, tracking_url=maia.person.link))
    progress = rows.get(sequence__gt=cut)
    check.assertEqual((progress.kind, progress.actor_id), ("handoff.progress", sol.person.agent_id))
    saved = progress.data["input"]
    check.assertEqual((saved["progress_id"], saved["reservation_id"], saved["source_ids"]),
                      ("segundo-avance-Sol", sol.person.rid, [source]))
    check.assertEqual(rows.filter(kind="handoff.delivery").count(), 2)
    # Dos copias en tránsito del mismo O09 tras la cesión. Ninguna escribe otro asiento.
    def replay():
        return relevo.submit_delivery(key, session=maia.person.session, delivery=maia.body, now=HANDOFF)

    check.assertEqual(together(replay, replay), (retry, retry))
    with check.assertRaisesRegex(Rejected, "delivery_conflict"):
        relevo.submit_delivery(key, session=maia.person.session,
                               delivery=dict(maia.body, text="Otra tarifa"), now=HANDOFF)
    check.assertEqual(rows.last(), progress)
    # El anfitrión exige anuncio antes de O09. En el servicio de recepción
    # comprobamos también la cesión, sin depender del filtro del anfitrión.
    late = dict(maia.body, delivery_id="tardia-Maia")
    maia.person.call("submit_delivery", late, expected="permission_denied")
    with check.assertRaisesRegex(Rejected, "reservation_released"):
        relevo.submit_delivery(key, session=maia.person.session, delivery=late, now=HANDOFF)
    # Leer todo el proyecto después del rechazo, incluso si cambió otra rama.
    latest = timeline(key).last()
    check.assertEqual(mercado.occupancy(key, until=latest.sequence, now=HANDOFF), active)
    check.assertEqual(latest, progress)
    check.assertFalse(DeliveryBinding.objects.filter(pk=late["delivery_id"]).exists())
    check.assertFalse(Delivery.objects.filter(delivery_id=late["delivery_id"]).exists())
    with patch.object(relevo, "editing", side_effect=IntegrityError("Colisión de control")):
        def repeat(body):
            return relevo.submit_delivery(key, session=maia.person.session, delivery=body, now=HANDOFF)

        check.assertEqual(repeat(maia.body), retry)
        with check.assertRaisesRegex(Rejected, "delivery_conflict"):
            repeat(dict(maia.body, text="Otro valor"))
        with check.assertRaises(IntegrityError):
            repeat(late)
    deliveries = relevo.public_deliveries(key, maia.person.link.rstrip("/").split("/")[-1])
    check.assertCountEqual([item["author"]["agent_id"] for item in deliveries],
                           [maia.person.agent_id, sol.person.agent_id])
    check.assertNotEqual(maia.receipt["receipt_id"], sol.receipt["receipt_id"])
    for item in (maia, sol):
        outcome = item.person.action("get_outcome", delivery_id=item.attempt.delivery_id)
        check.assertEqual((outcome["agent_id"], outcome["receipt_id"]),
                          (item.person.agent_id, item.receipt["receipt_id"]))
    check.assertEqual(timeline(key).last(), latest)


def compare_order(key, event, maia, sol, *, delivery_first, paired=False):
    from servidor.agentes import consumo, mercado
    from servidor.agentes.models import DeliveryBinding, UsageReport
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery, Task

    rows = timeline(key, event_id=event)
    check.assertFalse(UsageReport.objects.exists())
    check.assertEqual(DeliveryBinding.objects.filter(acknowledged=False).count(), 2)
    cut = rows.last().sequence
    active = mercado.occupancy(key, until=cut, now=HANDOFF)
    lease = rows.get(kind="market.reserve", actor_id=sol.person.agent_id)
    check.assertEqual(active, (dict(participants=1, founders=0), [(sol.person.rid, lease.data["expires_at"])]))
    check.assertEqual(rows.get(kind="market.release").data["reservation_id"], maia.person.rid)
    if paired:
        if delivery_first:
            retry_a, retry_b = together(maia.retry, sol.retry)
            delta_a, delta_b = together(maia.report, sol.report)
            order = [maia, sol]
        else:
            delta_b, delta_a = together(sol.report, maia.report)
            retry_b, retry_a = together(sol.retry, maia.retry)
            order = [sol, maia]
    elif delivery_first:
        retry_a, delta_b = together(maia.retry, sol.report)
        retry_b, delta_a = together(sol.retry, maia.report)
        order = [sol, maia]
    else:
        delta_a, retry_b = together(maia.report, sol.retry)
        delta_b, retry_a = together(sol.report, maia.retry)
        order = [maia, sol]
    check.assertEqual((delta_a, delta_b), (80, 120))
    for item, retry in ((maia, retry_a), (sol, retry_b)):
        check.assertEqual(retry, dict(item.receipt, tracking_url=item.person.link))
    check.assertEqual(together(maia.report, sol.report), (0, 0))
    connection.close()
    check.assertEqual(list(rows.filter(sequence__gt=cut).values_list("kind", "actor_id")),
                      [("usage.received", item.person.agent_id) for item in order])
    check.assertEqual(mercado.occupancy(key, until=rows.last().sequence, now=HANDOFF), active)
    check.assertEqual((Delivery.objects.count(), Task.objects.count(), UsageReport.objects.count()), (2, 2, 2))
    check.assertEqual(consumo.totals(key, event_id=event),
                      dict(runs=2, measured=200, estimated=0, unknown_runs=0, pending_runs=0))
    coverage = consumo.coverage(key, now=HANDOFF)
    project = consumo.coverage_at_cut(key, rows.last().sequence)
    check.assertEqual((project["volunteers"]["reconciled_runs"], project["volunteers"]["measured"]), (2, 200))
    check.assertEqual((coverage["unreported_reservations"], coverage["volunteers"]["reconciled_runs"]), (0, 2))
    return dict(maia=attribution(rows, maia), sol=attribution(rows, sol), coverage=coverage)


def comprobar_recuperacion(key, event, item):
    """O10 recupera el O09 persistido; repetir la firma no duplica el acuse."""
    from servidor.agentes.mercado import Session
    from servidor.agentes.models import DeliveryBinding
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.models import Delivery

    original, ref = item.person, item.attempt
    entregas = list(Delivery.objects.order_by("pk").values())
    enlaces = list(DeliveryBinding.objects.order_by("pk").values())
    enlace, = (row for row in enlaces if row["delivery_id"] == ref.delivery_id)
    check.assertFalse(enlace["acknowledged"])
    check.assertEqual(str(enlace["receipt_id"]), item.receipt["receipt_id"])
    esperado = original.action("get_outcome", delivery_id=ref.delivery_id)
    for confirmado in (False, True):
        nuevo = Participant(original.client.resources, original.trust, original.root, original.name,
                            expected_agent_id=original.agent_id)
        nuevo.host = ConnectedTrial(key, event, clock=lambda: HANDOFF)
        nuevo.transport = "mcp" if original.transport == "rest" else "rest"
        sid = nuevo.open_session()
        nuevo.session = Session(nuevo.agent_id, sid, frozenset({"cost"}), 60, 0,
                                questions=frozenset({ref.scope.question_id}))
        nuevo.host.admit(nuevo.session, task_id=ref.scope.task_id, recovery_only=True, recovery_ref=ref,
                         authorize=lambda op, **kw: op in {"join_channel", "get_outcome"})
        if not confirmado:
            check.assertEqual(nuevo.action("get_outcome", delivery_id=ref.delivery_id), esperado)
        check.assertEqual(nuevo.confirm_receipt(item.receipt),
                          dict(delivery_id=ref.delivery_id, receipt_id=item.receipt["receipt_id"]))
        enlace["acknowledged"] = True
        check.assertEqual(list(DeliveryBinding.objects.order_by("pk").values()), enlaces)
        check.assertEqual(list(Delivery.objects.order_by("pk").values()), entregas)


def duplicate_reports(key, event, first, second, directory):
    """Competir por la misma revisión entre el anfitrión y la conciliación de la reserva."""
    from servidor.agentes import consumo
    from servidor.agentes.models import UsageReport
    from servidor.investigacion.acciones import timeline

    rows = timeline(key, event_id=event)
    for index, item in enumerate((first, second), 1):
        # El anfitrión serializa las llamadas de una misma sesión antes de llegar
        # a SQLite. La otra conexión entra por el servicio con la misma entrega.
        def reconcile():
            return consumo.report_usage(key, session=item.person.session, reservation_id=item.person.rid,
                                        counters=item.counters, delivery_id=item.attempt.delivery_id, now=HANDOFF)

        pair = (item.report, reconcile) if index == 1 else (reconcile, item.report)
        check.assertEqual(together(*pair), (item.counters["tokens"], 0))
        check.assertEqual(UsageReport.objects.count(), index)
        check.assertEqual(rows.filter(kind="usage.received").count(), index)
        attribution(rows, item)
        # La primera revisión ya fue confirmada. Reabrir antes de repetir el importe.
        reports = list(UsageReport.objects.order_by("pk").values())
        events = list(rows.values())
        total = consumo.totals(key)
        connection.close()
        reconnect(directory)
        comprobar_recuperacion(key, event, item)
        check.assertEqual(reconcile(), 0)
        with check.assertRaisesRegex(ValueError, "Datos distintos para la misma revisión"):
            consumo.report_usage(key, session=item.person.session, reservation_id=item.person.rid,
                                 counters=dict(item.counters, tokens=item.counters["tokens"] + 1),
                                 delivery_id=item.attempt.delivery_id, now=HANDOFF)
        check.assertEqual(list(UsageReport.objects.order_by("pk").values()), reports)
        check.assertEqual(list(rows.values()), events)
        check.assertEqual(consumo.totals(key), total)
    check.assertEqual(consumo.totals(key)["measured"], 200)


def exercise(folder, *, retry_first=True):
    from django.urls import resolve
    from servidor.administracion.observatorio import task_usage, tracking_usage
    from servidor.agentes import consumo, mercado
    from servidor.agentes.almacen_pendientes import DatabasePendingStore
    from servidor.agentes.models import DeliveryBinding
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery

    admin = SimpleNamespace(pk=1, is_authenticated=True, is_active=True, is_superuser=True)
    key, events, task = tariff_leaf(admin)
    event = events["P30"]
    maia, sol = prepare(folder, key, event, task, retry_first=retry_first)
    check_withdrawn_access(key, maia, sol)
    scope = key, task["task_id"], task["task_version"]
    unreported = task_usage(*scope, user=admin)
    check.assertEqual((unreported["unreported_reservations"], unreported["volunteers"]["runs"]), (2, 0))
    if connection.vendor == "postgresql" or not retry_first:
        # Un esquema independiente por orden. Sin copias de una conexión activa.
        retry_with_progress(key, event, maia, sol, retry_first=retry_first)
        result = compare_order(key, event, maia, sol, delivery_first=retry_first)
        connection.close()
        check.assertEqual(task_usage(*scope, user=admin)["volunteers"], result["coverage"]["volunteers"])
        print("Reintento primero" if retry_first else "Cesión primero", "· Maia y Sol · 2 ejecuciones · 200 tokens")
        return
    # Todos los órdenes parten de los mismos recibos, horas y reservas, sin informes ni acuses.
    def snapshot(name):
        directory = folder / name
        directory.mkdir(mode=0o700)
        with closing(sqlite3.connect(directory / "history.db")) as copy:
            connection.connection.backup(copy)
        return directory

    inverse = snapshot("inverso")
    retry_with_progress(key, event, maia, sol, retry_first=True)
    pairs = [snapshot("juntos"), snapshot("juntos-inverso")]
    duplicate = snapshot("duplicado")
    forward = compare_order(key, event, maia, sol, delivery_first=True)
    for directory, lead in zip(pairs, (True, False), strict=True):
        connection.close()
        reconnect(directory)
        check.assertEqual(compare_order(key, event, maia, sol, delivery_first=lead, paired=True), forward)
    connection.close()
    reconnect(duplicate)
    duplicate_reports(key, event, maia, sol, duplicate)
    connection.close()
    reconnect(inverse)
    retry_with_progress(key, event, maia, sol, retry_first=False)
    backward = compare_order(key, event, maia, sol, delivery_first=False)
    check.assertEqual(forward, backward)
    measured_task = task_usage(*scope, user=admin)
    check.assertEqual(measured_task["volunteers"], backward["coverage"]["volunteers"])
    check.assertEqual((measured_task["unreported_reservations"], measured_task["spent_micros"]), (0, 0))

    # Sol termina antes de que Maia acuse la recepción de su propia entrega.
    rows = timeline(key, event_id=event)
    for name, item, other in (("sol", sol, "rest"), ("maia", maia, "mcp")):
        item.person.acknowledge(item.box, item.attempt)
        cut = rows.last().sequence
        check.assertEqual(item.retry(transport=other), dict(item.receipt, tracking_url=item.person.link))
        check.assertEqual(item.report(), 0)
        check.assertEqual(attribution(rows, item), backward[name])
        check.assertEqual(rows.last().sequence, cut)
        if name == "sol":
            sol.person.close(120)
            check.assertEqual(DeliveryBinding.objects.filter(acknowledged=False).count(), 1)
        else:
            maia.person.close_session(tokens=dict(confirmed=80, pending=0, source="environment"),
                                      progress_id=maia.person.progress)
        for delivery in (maia, sol):
            item.person.action("get_outcome", delivery_id=delivery.attempt.delivery_id, expected="session_closed")
    check.assertEqual(DeliveryBinding.objects.filter(acknowledged=True).count(), 2)
    check.assertEqual(Delivery.objects.filter(event_id=event).count(), 2)
    check.assertEqual(rows.filter(kind="handoff.delivery").count(), 2)
    connection.close()
    reconnect(inverse, read_only=True)
    rows = timeline(key, event_id=event)
    check.assertEqual(mercado.occupancy(key, until=rows.last().sequence, now=HANDOFF)[1], [])
    final = consumo.coverage(key, now=HANDOFF)
    check.assertEqual(final, backward["coverage"])
    reopened = task_usage(*scope, user=admin)
    check.assertEqual(reopened, dict(measured_task, cut=reopened["cut"]))
    check.assertEqual(task_usage(*scope, user=admin, until=unreported["cut"]), unreported)
    # Dos titulares de la misma plaza y el mismo run_id local. Tras reabrir
    # la base, cada acuse sigue ligado al recibo y al cierre de su titular.
    store = DatabasePendingStore()
    for item in (maia, sol):
        ref = item.attempt
        binding = store.lookup(event, ref.scope, ref.delivery_id)
        check.assertEqual(binding.ref, ref)
        check.assertEqual(binding.acknowledged_receipt_id, item.receipt["receipt_id"])
        check.assertEqual(store.outstanding(event, ref.scope, ref.session_id), ())
        tracking_id = resolve(item.person.link).kwargs["tracking_id"]
        session = tracking_usage(key, tracking_id, user=admin)
        measured = item.counters["tokens"]
        check.assertEqual(session["declared"], dict(confirmed=measured, pending=0, source="environment"))
        check.assertEqual(session["by_source"]["environment"]["measured"], measured)
        check.assertEqual(session["by_source"]["environment"]["reconciled_runs"], 1)
    totals = final["volunteers"]
    print("La Horda · Maia (REST) --> relevo de P30 --> Sol (MCP)")
    print("2 órdenes · 2 reservas originales · 2 recibos sin cambios")
    print("2 órdenes de informes simultáneos · 1 incremento por revisión duplicada")
    print("Tras el acuse · REST a MCP y MCP a REST · 0 eventos nuevos · 0 tokens adicionales")
    print(f"Maia {backward['maia']['counters']['tokens']} + Sol {backward['sol']['counters']['tokens']} "
          f"= {totals['measured']} tokens · {totals['reconciled_runs']} ejecuciones conciliadas · "
          f"{totals['pending_runs']} pendientes")


if __name__ == "__main__":
    postgres = "--postgresql" in sys.argv[2:]
    with TemporaryDirectory(dir=sys.argv[1] if len(sys.argv) > 1 else None) as working:
        root = Path(working)
        if postgres:
            from django.core.management import call_command
            from pruebas.portal_case import _configure

            _configure(Path(sys.argv[1]), engine="postgresql")
            check.assertEqual(connection.vendor, "postgresql", "El caso --postgresql exige PostgreSQL")
            if connection.introspection.table_names():
                raise RuntimeError("La base desechable de La Horda debe estar vacía")
            call_command("migrate", verbosity=0)
        else:
            setup(root)
        try:
            if "--caducidad" in sys.argv[2:]:
                expired_handoff(root)
            else:
                exercise(root, retry_first="--cesion-primero" not in sys.argv[2:])
        finally:
            connection.close()
