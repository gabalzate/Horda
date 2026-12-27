"""Escenario ficticio de T003. Cada invocación usa una conexión distinta."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from unittest.mock import patch

import django
from django.conf import settings
from django.core.management import call_command
from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.models.deletion import ProtectedError

T0 = datetime(2030, 1, 1, tzinfo=timezone.utc)
DELIVERY = dict(agent_id="Vega", delivery_id="D1", event_id="E1",
                content="Una hora cuesta 15.", tokens=420)
OWNER = dict(agent_id="Vega", delivery_id="D1")
check = TestCase()


def prepare():
    from servidor.investigacion.history import record_version

    call_command("makemigrations", "investigacion", check=True, dry_run=True, verbosity=0)
    call_command("migrate", verbosity=0)
    for version in (1, 2):
        record_version(project_id="01", question_id="P17", event_id=f"E{version}",
                       version=version, text=f"Tarifa V{version}", author_id="Ana",
                       origin="acta", rule_id="R", rule_version=1, reason="Ejemplo")


def recovery(action):
    from servidor.investigacion.models import Delivery, Task
    from servidor.investigacion.queue import accept_delivery, claim, finish, get_receipt, pending_deliveries

    if action == "crash":
        entry = accept_delivery(**DELIVERY)
        check.assertIsNotNone(claim(entry.task_id, worker_id="A", ttl_seconds=10, now=T0))
        # Sin cerrar conexión, entregar comprobante ni liberar la reserva.
        os._exit(73)

    entry = get_receipt(**OWNER)
    task = entry.task_id
    retry = accept_delivery(**DELIVERY)
    check.assertEqual((entry.receipt_id, task, entry.received_at),
                      (retry.receipt_id, retry.task_id, retry.received_at))
    check.assertEqual(entry.event.version, 1)
    check.assertEqual(entry.tokens, 420)
    check.assertEqual(Delivery.objects.count(), 1)
    check.assertEqual(Task.objects.count(), 1)
    if action == "recover":
        old = entry.task
        pending, = pending_deliveries("01", 1)
        check.assertEqual((pending.pk, pending.task_id, pending.task.lease_id),
                          (entry.pk, task, old.lease_id))
        check.assertEqual(old.expires_at, T0 + timedelta(seconds=10))
        before = old.expires_at - timedelta(microseconds=1)
        check.assertIsNone(claim(task, worker_id="B", now=before))
        with check.assertRaises(PermissionError):
            finish(task, worker_id="A", lease_id=old.lease_id, result="tarde", now=old.expires_at)
        new = claim(task, worker_id="B", now=old.expires_at)
        check.assertNotEqual(new.lease_id, old.lease_id)
        for worker, lease in (("A", old.lease_id), ("A", new.lease_id), ("B", old.lease_id)):
            with check.assertRaises(PermissionError):
                finish(task, worker_id=worker, lease_id=lease, result="ajeno", now=new.claimed_at)
        auth = dict(worker_id="B", lease_id=new.lease_id)
        finish(task, **auth, result="resultado único", now=new.claimed_at)
        for instant in (new.claimed_at, new.expires_at):
            with check.assertRaises(PermissionError):
                finish(task, worker_id="A", lease_id=old.lease_id, result="resultado único", now=instant)
        check.assertEqual(finish(task, **auth, result="resultado único", now=new.expires_at),
                          "resultado único")
        saved = Task.objects.get(pk=task)
        check.assertEqual((saved.result, saved.completed_at, saved.lease_id),
                          ("resultado único", new.claimed_at, new.lease_id))
        with check.assertRaises(ValueError):
            finish(task, **auth, result="cambio", now=new.expires_at)
        old.result = "intento anterior"
        old.completed_at = old.claimed_at + timedelta(seconds=1)
        with check.assertRaises(IntegrityError):
            old.save()
        with check.assertRaises(IntegrityError):
            Delivery.objects.filter(pk=entry.pk).update(tokens=888)
        with check.assertRaises(IntegrityError):
            Task.objects.filter(pk=task).delete()
        entry.refresh_from_db()
        check.assertEqual(entry.tokens, 420)
        check.assertIsNone(claim(task, worker_id="A", now=new.expires_at))
    check.assertFalse(pending_deliveries("01", 1).exists())
    final = Task.objects.get(pk=task)
    check.assertEqual(final.result, "resultado único")
    print(entry.receipt_id, entry.received_at, task, final.completed_at, final.result)


def rollback():
    from servidor.investigacion.models import Delivery, Task
    from servidor.investigacion.queue import accept_delivery, claim, finish, get_receipt

    with patch.object(Task.objects, "create", side_effect=IntegrityError("fallo ficticio")):
        with check.assertRaises(IntegrityError):
            accept_delivery(**DELIVERY)
    check.assertIsNone(get_receipt(**OWNER))
    with patch.object(Delivery.objects, "select_related", side_effect=OperationalError("lectura fallida")):
        with check.assertRaisesRegex(OperationalError, "lectura fallida"):
            get_receipt(**OWNER)
    with check.assertRaises(IntegrityError):
        accept_delivery(**dict(DELIVERY, event_id="ausente"))
    check.assertEqual((Delivery.objects.count(), Task.objects.count()), (0, 0))
    entry = accept_delivery(**dict(DELIVERY, tokens=None))
    check.assertIsNone(entry.tokens)
    for fields in (dict(content="otra"), dict(event_id="E2"), dict(tokens=0),
                   dict(tokens=True), dict(tokens=-1), dict(content=" ")):
        with check.assertRaises(ValueError):
            accept_delivery(**(DELIVERY | fields))
    with check.assertRaises(PermissionError):
        get_receipt(agent_id="otra", delivery_id="D1")
    with check.assertRaises(PermissionError):
        accept_delivery(**dict(DELIVERY, agent_id="otra"))
    with check.assertRaises(ProtectedError):
        entry.event.delete()
    check.assertEqual((Delivery.objects.count(), Task.objects.count()), (1, 1))
    other = accept_delivery(**dict(DELIVERY, delivery_id="D2", tokens=0))
    check.assertEqual(other.tokens, 0)
    with check.assertRaises(ValueError):
        claim(other.task_id, worker_id="A", ttl_seconds=0)
    active = claim(other.task_id, worker_id="A")
    check.assertEqual(active.expires_at - active.claimed_at, timedelta(seconds=60))
    finish(other.task_id, worker_id="A", lease_id=active.lease_id, result="ok")
    rollback_other_question()
    from servidor.investigacion.queue import pending_deliveries

    # La planificación usa eventos. El esquema exige comprobante en cada Task.
    with check.assertRaises(IntegrityError), transaction.atomic():
        Task.objects.create()
    with transaction.atomic():
        Delivery.objects.create(**dict(DELIVERY, delivery_id="sin-tarea"))
        check.assertFalse(pending_deliveries("01", 1).filter(delivery_id="sin-tarea").exists())
        transaction.set_rollback(True)
    for invalid in (0, -1, True, "1"):
        with check.assertRaises(ValueError):
            pending_deliveries("01", invalid)
    pending = get_receipt(agent_id="Vega", delivery_id="D3")
    task = pending.task_id
    reserved = claim(task, worker_id="B", ttl_seconds=13, now=T0)
    check.assertIsNotNone(reserved)
    snapshot = Task.objects.values(
        "worker_id", "lease_id", "claimed_at", "expires_at").get(pk=task)
    rows = list(pending_deliveries("01", 1))
    check.assertEqual({row.delivery_id for row in rows}, {"D1", "D3"})
    check.assertEqual(len(rows), 2)
    check.assertEqual(Task.objects.values(
        "worker_id", "lease_id", "claimed_at", "expires_at").get(pk=task), snapshot)
    check.assertIsNone(claim(task, worker_id="C",
                             now=snapshot["expires_at"] - timedelta(microseconds=1)))
    reclaimed = claim(task, worker_id="C", now=snapshot["expires_at"])
    check.assertIsNotNone(reclaimed)
    check.assertNotEqual(reclaimed.lease_id, snapshot["lease_id"])
    check.assertEqual(list(pending_deliveries("01", 2)), [])
    check.assertEqual(list(pending_deliveries("02", 1)), [])
    check_commit_recovery()
    print("ok")


def rollback_other_question():
    """Un fallo al encolar P17 revierte solo su punto de restauración."""
    from servidor.investigacion.history import record_version
    from servidor.investigacion.models import Delivery, Task
    from servidor.investigacion.queue import enqueue_delivery, get_receipt

    record_version(project_id="01", question_id="P18", event_id="E3", version=1,
                   text="Otra pregunta", author_id="Ana", origin="acta",
                   rule_id="R", rule_version=1, reason="Ejemplo")
    with transaction.atomic():
        stable = enqueue_delivery(**dict(DELIVERY, delivery_id="D3", event_id="E3", tokens=7))
        # Fallar en la escritura SQL, una vez insertada la segunda entrega.
        with connection.cursor() as cursor:
            cursor.execute("""
                CREATE TEMP TRIGGER impedir_tarea BEFORE INSERT ON investigacion_task
                WHEN EXISTS (SELECT 1 FROM investigacion_delivery
                             WHERE receipt_id = NEW.receipt_id AND delivery_id = 'D4')
                BEGIN SELECT RAISE(ABORT, 'No se pudo encolar D4'); END
            """)
        with check.assertRaisesRegex(IntegrityError, "No se pudo encolar D4"):
            with transaction.atomic():
                enqueue_delivery(**dict(DELIVERY, delivery_id="D4", event_id="E2"))
        check.assertFalse(Delivery.objects.filter(delivery_id="D4").exists())
        stamp = (stable.receipt_id, stable.task_id, stable.received_at)
    connection.close()
    saved = get_receipt(agent_id="Vega", delivery_id="D3")
    check.assertEqual((saved.receipt_id, saved.task_id, saved.received_at), stamp)
    check.assertEqual((saved.event_id, saved.event.question_id, saved.tokens, saved.task.result),
                      ("E3", "P18", 7, None))
    check.assertIsNone(get_receipt(agent_id="Vega", delivery_id="D4"))
    check.assertEqual((Delivery.objects.count(), Task.objects.count()), (3, 3))


def rendezvous(root, worker):
    def barrier(stage):
        (root / f"{stage}-{worker}").touch()
        deadline = time.monotonic() + 8
        while not all((root / f"{stage}-{w}").exists() for w in ("uno", "dos")):
            if time.monotonic() >= deadline:
                raise TimeoutError(stage)
            time.sleep(0.01)
    return barrier


def race(root, worker, *, expired=False):
    from servidor.investigacion.models import Task
    from servidor.investigacion.queue import accept_delivery, claim, finish

    barrier = rendezvous(root, worker)
    barrier("entrega")
    entry = accept_delivery(**DELIVERY)
    instant = T0
    if expired:
        if worker == "uno":
            check.assertIsNotNone(claim(entry.task_id, worker_id="anterior", ttl_seconds=10, now=T0))
        barrier("primera")
        old = Task.objects.get(pk=entry.task_id)
        instant = old.expires_at
        check.assertEqual(instant, T0 + timedelta(seconds=10))
    barrier("reserva")
    active = claim(entry.task_id, worker_id=worker, now=instant)
    barrier("lectura")
    task = Task.objects.get(pk=entry.task_id)
    if expired:
        def reject_old(result):
            with check.assertRaises(PermissionError):
                finish(task.pk, worker_id=old.worker_id, lease_id=old.lease_id, result=result, now=instant)

        check.assertNotEqual(task.lease_id, old.lease_id)
        reject_old("tardío")
        barrier("resultado")
        finished = active is not None
        if active:
            finish(task.pk, worker_id=worker, lease_id=active.lease_id, result=worker, now=instant)
        else:
            with check.assertRaises(PermissionError):
                finish(task.pk, worker_id=worker, lease_id=old.lease_id, result=worker, now=instant)
        barrier("guardado")
        task.refresh_from_db()
        check.assertEqual((task.result, task.completed_at), (task.worker_id, instant))
        check.assertEqual(task.worker_id == worker, finished)
        reject_old("tardío")
        reject_old(task.result)
        check.assertIsNone(claim(task.pk, worker_id="otro", now=instant + timedelta(minutes=2)))
    else:
        # Dos cálculos del mismo intento, con resultados distintos.
        barrier("resultado")
        try:
            finish(task.pk, worker_id=task.worker_id, lease_id=task.lease_id,
                   result=worker, now=T0)
            finished = True
        except ValueError:
            finished = False
        task.refresh_from_db()
    print(json.dumps(dict(receipt=str(entry.receipt_id), task=str(task.pk),
                          claimed=active is not None, finished=finished, result=task.result)))


def check_commit_recovery():
    """Probar cada caída y su reinicio desde procesos y bases independientes."""
    for code, operation in ((74, "accept"), (76, "finish")):
        for offset, stage in enumerate(("before", "after")):
            with TemporaryDirectory(prefix="confirmacion-") as folder:
                command = [sys.executable, "-B", "-W", "error", "-m", "pruebas.queue_case", folder]
                for action, expected in ((f"{operation}-{stage}", code + offset),
                                         (f"{operation}-recover-{stage}", 0)):
                    child = subprocess.run([*command, action], capture_output=True, text=True, timeout=10)
                    check.assertEqual(child.returncode, expected, (action, child.stderr))


def crash_at_commit(operation, stage, code, *, before_commit=None):
    # Cada operación abre su propia transacción durable. Interrumpirla
    # después de las escrituras, sin envolverla en otra transacción.
    if stage == "before":
        def interrupt():
            if before_commit is not None:
                before_commit()
            os._exit(code)

        with patch.object(transaction.get_connection(), "commit", side_effect=interrupt):
            operation()
        check.fail("La operación no intentó confirmar la transacción")
    operation()
    os._exit(code + 1)


def accept_crash(stage):
    from servidor.investigacion.queue import accept_delivery

    crash_at_commit(lambda: accept_delivery(**DELIVERY), stage, 74)


def check_delivery(entry):
    """El comprobante sigue ligado a V1 aunque ya exista V2 de P17."""
    check.assertIsNotNone(entry)
    check.assertEqual({field: getattr(entry, field) for field in DELIVERY}, DELIVERY)
    event = entry.event
    check.assertEqual((event.project_id, event.question_id, event.version, event.text),
                      ("01", "P17", 1, "Tarifa V1"))
    versions = type(event).objects.filter(project_id="01", question_id="P17").order_by("version")
    check.assertEqual(list(versions.values_list("event_id", "version", "text")),
                      [("E1", 1, "Tarifa V1"), ("E2", 2, "Tarifa V2")])


def accept_recovery(stage):
    from servidor.investigacion.models import Delivery, Task
    from servidor.investigacion.queue import accept_delivery, get_receipt, pending_deliveries

    entry = get_receipt(**OWNER)
    if stage == "before":
        check.assertIsNone(entry)
        check.assertEqual((Delivery.objects.count(), Task.objects.count()), (0, 0))
    else:
        check_delivery(entry)
        check.assertEqual((Delivery.objects.count(), Task.objects.count()), (1, 1))
    retry = accept_delivery(**DELIVERY)
    check_delivery(retry)
    if stage == "after":
        check.assertEqual((retry.receipt_id, retry.task_id, retry.received_at),
                          (entry.receipt_id, entry.task_id, entry.received_at))
    check.assertEqual((Delivery.objects.count(), Task.objects.count()), (1, 1))
    pending, = pending_deliveries("01", 1)
    check.assertEqual((pending.pk, pending.task_id), (retry.pk, retry.task_id))
    check.assertFalse(pending_deliveries("01", 2).exists())
    print(retry.receipt_id, retry.received_at, retry.task_id)


def finish_crash(stage):
    from servidor.investigacion.queue import accept_delivery, claim, finish

    entry = accept_delivery(**DELIVERY)
    task = claim(entry.task_id, worker_id="A", ttl_seconds=10, now=T0)
    check.assertIsNotNone(task)
    auth = dict(worker_id="A", lease_id=task.lease_id)
    crash_at_commit(lambda: finish(task.pk, **auth, result="definitivo", now=T0), stage, 76)


def finish_recovery(stage):
    from servidor.investigacion.models import Delivery, Task
    from servidor.investigacion.queue import finish, get_receipt, pending_deliveries

    entry = get_receipt(**OWNER)
    check_delivery(entry)
    task = Task.objects.get(pk=entry.task_id)
    check.assertEqual((Delivery.objects.count(), Task.objects.count()), (1, 1))
    check.assertEqual((task.receipt_id, task.worker_id, task.expires_at),
                      (entry.pk, "A", T0 + timedelta(seconds=10)))
    auth = dict(worker_id="A", lease_id=task.lease_id)
    if stage == "before":
        check.assertIsNone(task.result)
        check.assertIsNone(task.completed_at)
        check.assertEqual(pending_deliveries("01", 1).count(), 1)
    else:
        check.assertEqual((task.result, task.completed_at), ("definitivo", T0))
        check.assertFalse(pending_deliveries("01", 1).exists())
    check.assertEqual(finish(task.pk, **auth, result="definitivo", now=T0), "definitivo")
    with check.assertRaises(ValueError):
        finish(task.pk, **auth, result="distinto", now=T0)
    check.assertFalse(pending_deliveries("01", 1).exists())
    check.assertEqual((Delivery.objects.count(), Task.objects.count()), (1, 1))
    receipt = get_receipt(**OWNER)
    check_delivery(receipt)
    check.assertEqual((receipt.pk, receipt.received_at, receipt.task_id),
                      (entry.pk, entry.received_at, entry.task_id))
    saved = Task.objects.get(pk=entry.task_id)
    check.assertEqual((saved.result, saved.completed_at), ("definitivo", T0))
    print(entry.receipt_id, entry.received_at, saved.pk, saved.completed_at, saved.result)


def attempt_race(root, engine, phase, worker):
    """Dos procesos independientes. Solo el ganador representa la salida de la llamada."""
    from pruebas.portal_case import _configure

    _configure(root, engine=engine)
    from servidor.agentes import intentos, mercado, planificacion
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderAttempt, FounderEvent
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.queue import pending_attempts

    deposit_kinds = ("round.initial", "planning.receipt")

    def deposit_events(project_id):
        return timeline(project_id).filter(kind__in=deposit_kinds)

    def deposit_movements(project_id):
        # Forma canónica de todas las columnas, incluidos identificadores y datos.
        rows = list(deposit_events(project_id).order_by("pk").values())
        return json.loads(json.dumps(rows, sort_keys=True, default=str))

    def assert_single_deposit(movements):
        # Multiplicidad exacta: un movimiento de cada tipo por proyecto.
        # Un conjunto aceptaría dos depósitos concurrentes duplicados.
        check.assertCountEqual([row["kind"] for row in movements], deposit_kinds, movements)

    barrier = rendezvous(root, worker)
    projects = json.loads((root / "projects.json").read_text())
    if phase == "interrupt":
        projects = [projects[0 if worker == "uno" else 1]]
    elif phase != "start":
        projects.reverse()
    results = []
    for item in projects:
        name, scope = item["profile"], item["scope"]
        key = scope["project_id"]
        session = mercado.Session("perfil-" + name, name, frozenset({"planning"}), 60, 100)
        auth = dict(session=session, request_id="solicitud-" + name)
        charges = FounderEvent.objects.filter(kind="settle", data__run_id="turno-" + name)

        if phase == "start":
            barrier("inicio-" + name)
            attempt = intentos.iniciar_intento(**scope, **auth, run_id="turno-" + name, slot_id="slot_1")
            if worker == "uno":
                expires = timeline(key).get(kind="market.reserve").data["expires_at"]
                clock = iter((expires - 1, expires))
                with check.assertRaisesRegex(Rejected, "reservation_expired"):
                    intentos.reclamar_intento(key, **auth, now=lambda: next(clock))
                check.assertEqual(pending_attempts(key, 1).get()["state"], "reservado")
            barrier("reclamar-" + name)
            claimed = intentos.reclamar_intento(key, **auth)
            check.assertFalse(connection.in_atomic_block)
            if claimed:
                # Salida de ensayo conservada fuera de la transacción. Ningún proveedor.
                response = dict(scope, request_id=claimed.request_id, run_id=claimed.run_id,
                                reservation_id=claimed.reservation_id, proposal=dict(
                                    general_objective="Medir la espera en la sala de " + name,
                                    specific_objectives=["Contar turnos"], assumptions=[], sources=[]))
                with (root / name).open("x") as file:
                    json.dump(response, file)
                if name == "Atlas":
                    intentos.marcar_incierto(key, **auth)
            results.append([attempt.reservation_id, bool(claimed)])
        elif phase == "interrupt":
            # Un proceso por depósito. Los dos usan la salida ya registrada.
            response = json.loads((root / name).read_text())
            if name == "Nara":
                # El siguiente proceso no dispondrá de esta copia local.
                (root / name).rename(root / "salida-archivada")

            def submit():
                ack = intentos.depositar_respuesta(key, **auth, response=response)
                if name == "Nara":
                    # Depósito confirmado: conservar el original y el acuse completos.
                    movements = deposit_movements(key)
                    assert_single_deposit(movements)
                    (root / "movimientos-original").write_text(json.dumps(movements, sort_keys=True))
                    (root / "acuse-original").write_text(json.dumps(ack, sort_keys=True))
                return ack

            if name == "Atlas":
                # La validación del mercado terminó justo al vencer la plaza.
                expires = timeline(key).get(kind="market.reserve").data["expires_at"]
                with (patch.object(intentos, "time", return_value=expires),
                      patch.object(planificacion, "deposit", wraps=planificacion.deposit) as deposit):
                    with check.assertRaisesRegex(Rejected, "reservation_expired"):
                        submit()
                    deposit.assert_not_called()
                # La plaza también puede vencer mientras se escribe O07.
                # Al volver a conectar no debe quedar ni original ni acuse.
                with (patch.object(intentos, "time", side_effect=(expires - 1, expires)),
                      patch.object(planificacion, "deposit", wraps=planificacion.deposit) as deposit):
                    with check.assertRaisesRegex(Rejected, "reservation_expired"):
                        submit()
                    deposit.assert_called_once()
                connection.close()
                check.assertFalse(deposit_events(key).exists())
                check.assertIsNone(intentos.recuperar_acuse(key, **auth))
                check.assertEqual(pending_attempts(key, 1).get()["state"], "incierto")
                # La reversión tampoco deja un cargo consolidado.
                check.assertFalse(charges.exists())

                def check_uncommitted():
                    # Fallar si interceptamos una confirmación anterior
                    # a la escritura del depósito completo.
                    assert_single_deposit(deposit_movements(key))
                    attempt = FounderAttempt.objects.get(request_id=response["request_id"])
                    check.assertEqual(attempt.reservation_id, response["reservation_id"])
                    check.assertTrue(attempt.receipt)
                    check.assertIsNone(attempt.reconciled_at)
                    check.assertFalse(charges.exists())

                crash_at_commit(submit, "before", 78, before_commit=check_uncommitted)
            else:
                crash_at_commit(submit, "after", 78)
        elif phase == "recover":
            pending, = pending_attempts(key, 1)
            # Contrato de la cola: cinco campos, versión V1 y sin conciliados.
            check.assertEqual(set(pending), {"request_id", "run_id", "execution_id",
                                             "event_id", "state"})
            check.assertEqual((pending["execution_id"], pending["event_id"]),
                              (scope["execution_id"], scope["event_id"]))
            check.assertEqual((pending["request_id"], pending["run_id"]),
                              ("solicitud-" + name, "turno-" + name))
            check.assertEqual(list(pending_attempts(key, 2)), [])
            auth["request_id"] = pending["request_id"]
            # Leer antes de cualquier reintento que pudiera ocultar un depósito parcial.
            saved = FounderAttempt.objects.get(request_id=pending["request_id"])
            check.assertEqual(saved.run_id, pending["run_id"])
            check.assertIsNone(saved.reconciled_at)
            check.assertFalse(charges.exists())
            if name == "Atlas":
                check.assertEqual(pending["state"], "incierto")
                check.assertFalse(saved.receipt)
                check.assertFalse(deposit_events(key).exists())
                original = None
            else:
                # Un depósito parcial con acuse y sin algún movimiento no basta.
                check.assertEqual(pending["state"], "completado")
                original = json.loads((root / "acuse-original").read_text())
                check.assertTrue(original)
                check.assertEqual(saved.receipt, original)
                original_movements = json.loads((root / "movimientos-original").read_text())
                assert_single_deposit(original_movements)
                check.assertEqual(deposit_movements(key), original_movements)
            check.assertEqual(intentos.recuperar_acuse(key, **auth), original)
            check.assertIsNone(intentos.reclamar_intento(key, **auth))
            previous = intentos.recuperar_acuse(key, **auth)
            check.assertEqual(previous, original)
            if name == "Nara":
                # Tras confirmar basta el acuse, incluso sin la salida del ejecutor.
                check.assertEqual(deposit_movements(key), original_movements)
                results.append(previous)
                continue
            response = json.loads((root / name).read_text())
            for field in ("request_id", "run_id", "execution_id", "event_id"):
                check.assertEqual(response[field], pending[field])
            check.assertEqual(response["reservation_id"], saved.reservation_id)
            barrier("depositar-" + name)
            ack = intentos.depositar_respuesta(key, **auth, response=response)
            connection.close()
            saved.refresh_from_db()
            check.assertEqual(saved.receipt, ack)
            check.assertEqual(intentos.recuperar_acuse(key, **auth), ack)
            # Depósito tras el reinicio: también deja original y acuse.
            movements = deposit_movements(key)
            assert_single_deposit(movements)
            if worker == "uno":
                (root / f"acuse-{name}").write_text(json.dumps(ack, sort_keys=True))
                (root / f"movimientos-{name}").write_text(json.dumps(movements, sort_keys=True))
            results.append(ack)
        elif phase == "settle":
            counts = dict(input_tokens=4, cache_tokens=1, output_tokens=7)
            expected_file = "acuse-original" if name == "Nara" else f"acuse-{name}"
            original = json.loads((root / expected_file).read_text())
            check.assertIsNotNone(original)
            attempts = FounderAttempt.objects.filter(request_id=auth["request_id"]).values()
            unsettled = attempts.get()
            check.assertEqual(unsettled["receipt"], original)
            check.assertIsNone(unsettled["reconciled_at"])
            events = list(deposit_events(key).order_by("pk").values())
            check.assertTrue(events)
            # Cotejar en otro proceso los movimientos persistidos de ambos proyectos.
            movements_file = "movimientos-original" if name == "Nara" else f"movimientos-{name}"
            persisted = deposit_movements(key)
            # La referencia también se valida: si ya contuviera duplicados,
            # la igualdad posterior los aceptaría.
            reference = json.loads((root / movements_file).read_text())
            assert_single_deposit(reference)
            assert_single_deposit(persisted)
            check.assertEqual(persisted, reference)
            if worker == "uno":
                # Corte tras anotar el cargo, antes de guardar la medición del intento.
                def interrupt(*, update_fields):
                    check.assertTrue(connection.in_atomic_block)
                    check.assertIn("reconciled_at", update_fields)
                    check.assertEqual(charges.count(), 1)
                    raise InterruptedError("corte de conciliación")

                with patch.object(FounderAttempt, "save", side_effect=interrupt):
                    with check.assertRaisesRegex(InterruptedError, "corte de conciliación"):
                        intentos.conciliar_intento(key, **auth, **counts)
                connection.close()
            barrier("corte-" + name)
            # Comprobar la reversión antes de que un reintento pueda repararla.
            check.assertFalse(charges.exists())
            check.assertEqual(attempts.get(), unsettled)
            check.assertEqual(deposit_movements(key), reference)
            pending, = pending_attempts(key, 1)
            check.assertEqual((pending["request_id"], pending["state"]), (auth["request_id"], "completado"))
            check.assertEqual(intentos.recuperar_acuse(key, **auth), original)
            check.assertIsNone(attempts.get()["reconciled_at"])
            barrier("conciliar-" + name)
            results.append(intentos.conciliar_intento(key, **auth, **counts))
            # Si se pierde la confirmación del cargo, repetir en otra conexión
            # debe conservar su fecha, su acuse y los pendientes del otro proyecto.
            barrier("medido-" + name)
            connection.close()
            saved = attempts.get()
            check.assertIsNotNone(saved["reconciled_at"])
            check.assertFalse(pending_attempts(key, 1).exists())
            receipt = intentos.recuperar_acuse(key, **auth)
            check.assertEqual(receipt, original)
            check.assertEqual(receipt, saved["receipt"])
            # get() exige un único cargo. Incluir su clave detecta sustituciones.
            movement = charges.values().get()
            check.assertIs(intentos.conciliar_intento(key, **auth, **counts), False)
            with check.assertRaisesRegex(ValueError, "medición final"):
                intentos.conciliar_intento(key, **auth, **dict(counts, output_tokens=8))
            connection.close()
            check.assertEqual(attempts.get(), saved)
            check.assertEqual(intentos.recuperar_acuse(key, **auth), receipt)
            check.assertEqual(charges.values().get(), movement)
            check.assertEqual(list(deposit_events(key).order_by("pk").values()), events)
            check.assertFalse(pending_attempts(key, 1).exists())
            if name == "Nara":
                other = projects[1]["scope"]
                check.assertEqual(pending_attempts(other["project_id"], 1).get()["execution_id"],
                                  other["execution_id"])
    connection.close()
    print(json.dumps(results))


if __name__ == "__main__":
    root, action = Path(sys.argv[1]), sys.argv[2]
    if action == "attempt":
        attempt_race(root, *sys.argv[3:])
        sys.exit(0)
    settings.configure(INSTALLED_APPS=["servidor.investigacion", "servidor.telemetria"],
                       DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3",
                                              "NAME": root / "queue.db"}},
                       USE_TZ=True, TIME_ZONE="UTC")
    django.setup()
    if action in ("prepare", "crash", "rollback", "accept-before", "accept-after",
                  "finish-before", "finish-after"):
        prepare()
    if action in ("crash", "recover", "read"):
        recovery(action)
    elif action == "rollback":
        rollback()
    elif action in ("accept-before", "accept-after"):
        accept_crash(action.rsplit("-", 1)[1])
    elif action in ("accept-recover-before", "accept-recover-after"):
        accept_recovery(action.rsplit("-", 1)[1])
    elif action in ("finish-before", "finish-after"):
        finish_crash(action.rsplit("-", 1)[1])
    elif action in ("finish-recover-before", "finish-recover-after"):
        finish_recovery(action.rsplit("-", 1)[1])
    elif action in ("race", "expiry"):
        race(root, sys.argv[3], expired=action == "expiry")
