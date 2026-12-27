"""I04–I06. Corte después de confirmar O09 y recuperación en otro proceso."""
from copy import copy
from dataclasses import asdict, replace
import json
from multiprocessing import get_context
import os
from pathlib import Path
import sys
from unittest.mock import patch

from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor

from kit import ensayo
from kit.nucleo import instalar
from kit.nucleo.envios import DeliveryScope, Outbox
from pruebas.participacion_case import Participant
from pruebas.portal_case import administrator, check, reconnect, setup
from pruebas.replica_case import project_sample
from servidor.agentes.pendientes import MemoryPendingStore


CRASH_AFTER_COMMIT = 73


def delivery_snapshot():
    from servidor.agentes.models import DeliveryBinding
    from servidor.investigacion.models import Delivery, Task

    return ({row["delivery_id"]: row for row in DeliveryBinding.objects.values()},
            list(Delivery.objects.order_by("pk").values()), list(Task.objects.order_by("pk").values()))


def check_active_bindings(*, acknowledged):
    """Proteger dos comprobantes distintos y un anuncio aún sin recepción."""
    from servidor.agentes.models import DeliveryBinding
    from servidor.investigacion.models import Delivery

    before = delivery_snapshot()
    expected = {uid: (Delivery.objects.get(delivery_id=uid).pk, acknowledged)
                for uid in ("primera", "segunda")}
    expected["tercera"] = (None, False)
    check.assertEqual({uid: (row["receipt_id"], row["acknowledged"]) for uid, row in before[0].items()},
                      expected)
    first = DeliveryBinding.objects.get(pk="primera")
    check.assertIsNotNone(first.receipt_id)
    with check.assertRaises(IntegrityError), transaction.atomic():
        DeliveryBinding.objects.filter(pk="tercera").update(receipt_id=first.receipt_id)
    with check.assertRaises(IntegrityError), transaction.atomic():
        DeliveryBinding.objects.filter(pk="tercera").update(receipt_id="0" * 32)
    # Volver a 0007 perdería también al titular del anuncio sin comprobante.
    with check.assertRaisesRegex(IrreversibleError, "vínculos de entrega"):
        MigrationExecutor(connection).migrate([("agentes", "0007_agent_report_prompt")])
    connection.close()
    connection.check_constraints()
    check.assertIn(("agentes", "0008_delivery_binding"), MigrationExecutor(connection).loader.applied_migrations)
    check.assertEqual(delivery_snapshot(), before)
    for uid, state in expected.items():
        binding = DeliveryBinding.objects.get(pk=uid)
        check.assertEqual((binding.delivery_id, binding.receipt_id, binding.acknowledged), (uid, *state))


def prepare(directory):
    setup(directory)
    from servidor.agentes import mercado, relevo
    from servidor.agentes.models import DeliveryBinding
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.models import Delivery, Task

    _, admin = administrator()
    project, events = project_sample(admin)
    key, event, task = project.pk, events["P30"], "unidades"
    mercado.publish_task(key, event, actor_id="equipo", task_id=task, role="check", skill="cost",
                         priority=1, estimated_minutes=10, estimated_tokens=5000,
                         reason="Verificar la unidad", target_version="V1")
    files = ensayo.artifacts()
    resources, trust = ensayo.publish(directory, files)
    profile = instalar.select_kit(json.loads(files[instalar.BASE + "catalogo.json"]), instalar.PROFILE)
    clock = lambda: 3600
    host = ConnectedTrial(key, event, clock=clock)
    store = host.service.pending_store
    guest = Participant(resources, trust, directory / "equipo", "uno", alias="Nube")
    guest.enter(host, "rest", clock, profile, task, credit_name="Sede Norte")
    owner = dict(agent_id=guest.agent_id, session_id=guest.session.session_id)
    box = Outbox.create(directory / "envios.sqlite")
    for uid, transport in (("primera", "rest"), ("tercera", None), ("segunda", "mcp")):
        body = dict(session_id=guest.session.session_id, reservation_id=guest.rid, project_id=key,
                    question_id="P30", task_id=task, task_version="t1", target_version="V1",
                    delivery_id=uid, contribution_id="aporte-" + uid, contribution_version="a1",
                    run_id="externa", source_ids=[], text="Tarifa de ensayo por turno.")
        box.stage(agent_id=guest.agent_id, delivery=body)
        ref = box.reference(**owner, delivery_id=uid)
        with check.assertRaises(PermissionDenied):
            host.expect(guest.session, replace(ref, scope=replace(ref.scope, task_id="otra")))
        check.assertIsNone(store.lookup(event, ref.scope, uid))
        with transaction.atomic():
            host.expect(guest.session, ref)
            check.assertEqual(store.lookup(event, ref.scope, uid).ref, ref)
            transaction.set_rollback(True)
        check.assertIsNone(store.lookup(event, ref.scope, uid))
        host.expect(guest.session, ref)
        connection.close()
        host.expect(guest.session, ref)
        with check.assertRaises(ValueError):
            host.expect(guest.session, replace(ref, delivery_sha256="0" * 64))
        guest.call("submit_delivery", dict(body, text="Borrador cambiado"), expected="delivery_conflict")
        check.assertFalse(Delivery.objects.filter(delivery_id=uid).exists())
        if uid == "primera":
            # El vínculo al comprobante ya existe al escribir el historial.
            # Un corte en ese punto revierte las tres escrituras juntas.
            def interrupt_history(*args, **kwargs):
                binding = DeliveryBinding.objects.get(pk=uid)
                check.assertEqual(binding.receipt_id, Delivery.objects.get().pk)
                check.assertEqual(binding.receipt_id, Task.objects.get().receipt_id)
                raise failure("Corte al registrar el historial")

            for failure in (RuntimeError, IntegrityError):
                with patch.object(relevo, "append", interrupt_history), check.assertRaisesRegex(failure, "Corte"):
                    relevo.submit_delivery(key, session=guest.session, delivery=body, now=clock(), pending_store=store)
                connection.close()
                check.assertFalse(Delivery.objects.exists() or Task.objects.exists())
                check.assertIsNone(DeliveryBinding.objects.get(pk=uid).receipt_id)
                check.assertEqual(store.lookup(event, ref.scope, uid).ref, ref)

        if uid == "segunda":
            # El adaptador debe quedarse sin respuesta aunque la base ya
            # haya confirmado entrega, tarea, vínculo e historial.
            append = relevo.append

            def disconnect():
                check.assertFalse(connection.in_atomic_block)
                raise ConnectionError("Corte al confirmar O09")

            def after_history(*args, **kwargs):
                entry = append(*args, **kwargs)
                check.assertEqual(entry.kind, "handoff.delivery")
                check.assertTrue(connection.in_atomic_block)
                transaction.on_commit(disconnect)
                return entry

            def crash(op, data):
                check.assertEqual((op, data), ("submit_delivery", body))
                with patch.object(relevo, "append", after_history), check.assertRaisesRegex(
                        ConnectionError, "Corte al confirmar O09"):
                    guest.call(op, data, transport=transport)
                # Ya terminó el adaptador. Salir sin cerrar la bandeja ni
                # ejecutar la escritura local de la respuesta.
                os._exit(CRASH_AFTER_COMMIT)

            box.deliver(**owner, delivery_id=uid, authorized=guest.allowed, dispatch=crash,
                        register=lambda ref: host.expect(guest.session, ref))
            check.fail("El anfitrión confirmó la entrega al cliente")

        def interrupt(op, data):
            check.assertEqual((op, data), ("submit_delivery", body))
            if transport:
                guest.call(op, data, transport=transport)
            raise ConnectionError("Corte antes de guardar la respuesta")

        with check.assertRaises(ConnectionError):
            box.deliver(**owner, delivery_id=uid, authorized=guest.allowed, dispatch=interrupt,
                        register=lambda ref: host.expect(guest.session, ref))
        record = store.lookup(event, ref.scope, uid)
        check.assertEqual(asdict(record), {
            "event_id": event, "acknowledged_receipt_id": None,
            "ref": {"delivery_id": uid, "session_id": owner["session_id"], "delivery_sha256": ref.delivery_sha256,
                    "scope": {"agent_id": guest.agent_id, "project_id": key, "question_id": "P30", "task_id": task}},
        })
        binding = DeliveryBinding.objects.values().get(pk=uid)
        check.assertEqual(set(binding), {"delivery_id", "agent_id", "event_id", "session_id", "task_id",
                                         "delivery_sha256", "receipt_id", "acknowledged"})
        check.assertFalse(binding["acknowledged"])
        if transport:
            check.assertEqual(binding["receipt_id"], Delivery.objects.get(delivery_id=uid).pk)
        else:
            check.assertIsNone(binding["receipt_id"])


def recover(directory):
    reconnect(directory)
    from django.contrib.auth import get_user_model
    from servidor.agentes.almacen_pendientes import DatabasePendingStore
    from servidor.agentes.contrato import Rejected, VERSIONS
    from servidor.agentes.mercado import Session
    from servidor.agentes.models import DeliveryBinding, UsageReport
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion import queue
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery, Task
    from servidor.telemetria.models import QuestionEvent

    # El proceso anterior terminó. Contrastar la base con los originales del cliente.
    check_active_bindings(acknowledged=False)
    check.assertEqual((Delivery.objects.count(), Task.objects.count()), (2, 2))
    check.assertEqual(DeliveryBinding.objects.filter(acknowledged=False, receipt__isnull=False).count(), 2)
    store = DatabasePendingStore()
    box = Outbox(directory / "envios.sqlite")
    row = DeliveryBinding.objects.get(pk="primera")
    owner = dict(agent_id=row.agent_id, session_id=row.session_id)
    first, second, third = (box.reference(**owner, delivery_id=uid) for uid in ("primera", "segunda", "tercera"))
    scope, event = first.scope, row.event_id
    for ref in (first, second, third):
        prior = store.lookup(event, scope, ref.delivery_id)
        check.assertEqual(prior.ref, ref)
        store.register(event, ref)
        with check.assertRaises(Rejected) as conflict:
            store.register(event, replace(ref, delivery_sha256="0" * 64))
        check.assertEqual(conflict.exception.error, dict(code="delivery_conflict", new_version_required=True))
        check.assertEqual(store.lookup(event, scope, ref.delivery_id), prior)
    check.assertEqual(DeliveryBinding.objects.count(), 3)
    key, task, old = scope.project_id, scope.task_id, first.session_id
    resources, trust = ensayo.publish(directory, ensayo.artifacts())
    now = 3610

    def restart(project=key, question=event, *, profile="uno", assignment=task, backend=None, extra=()):
        connection.close()
        host = ConnectedTrial(project, question, clock=lambda: now, pending_store=backend)
        check.assertFalse(host.service.admissions or host.service.sessions or host.decisions())
        expected = scope.agent_id if profile == "uno" else None
        guest = Participant(resources, trust, directory / "equipo", profile, alias="Nube", expected_agent_id=expected)
        guest.host, guest.transport = host, "mcp"
        guest.call("get_outcome", dict(session_id=old, delivery_id=first.delivery_id), expected="session_mismatch")
        sid = guest.open_session(minutes=10)
        check.assertNotEqual(sid, old)
        check.assertNotIn("credit_name", host.session_profile(sid, guest.agent_id))
        guest.session = Session(guest.agent_id, sid, frozenset({"cost"}), 10, 0,
                                questions=frozenset({host.service.question}))
        guest.action("get_outcome", delivery_id=first.delivery_id, expected="permission_denied")
        guest.allowed = lambda op: op in {"join_channel", "get_outcome", *extra}
        host.admit(guest.session, task_id=assignment, authorize=guest.allowed)
        guest.scope = DeliveryScope(guest.agent_id, project, host.service.question, assignment)
        return guest

    def awaiting(guest):
        # El cliente solo necesita la nueva sesión y los datos de la tarea elegida.
        return box.awaiting_outcome(scope=guest.scope, session_id=guest.session.session_id, authorized=guest.allowed)

    other, questions = project_sample(get_user_model().objects.get(username="admin"), context="Otro proyecto")
    sibling = QuestionEvent.objects.get(project_id=key, question_id="P31").pk
    receipt = Delivery.objects.get(delivery_id=first.delivery_id)
    altered = MemoryPendingStore()
    altered.register(event, replace(first, delivery_sha256="0" * 64))
    for guest in (restart(profile="dos"), restart(assignment="otra"), restart(question=sibling),
                  restart(other.pk, questions["P30"]), restart(backend=MemoryPendingStore()),
                  restart(backend=altered)):
        if guest.scope != scope:
            check.assertEqual(awaiting(guest), [])
            with check.assertRaises(PermissionError):
                box.recover(agent_id=guest.agent_id, session_id=guest.session.session_id, scope=guest.scope,
                            delivery_id=second.delivery_id, authorized=guest.allowed, dispatch=check.fail)
        guest.call("get_outcome", dict(session_id=guest.session.session_id, delivery_id=second.delivery_id),
                   transport="rest", expected="permission_denied")
        guest.action("get_outcome", delivery_id=first.delivery_id, expected="permission_denied")
        with check.assertRaises(PermissionDenied):
            guest.host.acknowledge(guest.session, first.delivery_id, str(receipt.pk))

    calls = []

    def consult(guest, uid, transport):
        def dispatch(op, body):
            calls.append((op, uid, transport))
            check.assertEqual(body, dict(session_id=guest.session.session_id, delivery_id=uid))
            check.assertEqual(op, "get_outcome")
            envelope = dict(VERSIONS, input=body)
            proof = guest.proof(op, envelope)
            with patch.object(guest, "proof", return_value=proof):
                result = guest.call(op, body, transport=transport)
            check.assertEqual(guest.host.dispatch(op, envelope, proof=proof), {
                "error": {"code": "identity_proof_invalid"}})
            return result

        return box.recover(agent_id=guest.agent_id, session_id=guest.session.session_id, scope=guest.scope,
                           delivery_id=uid, authorized=guest.allowed, dispatch=dispatch)

    guest = restart()
    check.assertEqual(guest.scope, scope)
    check.assertEqual(awaiting(guest), ["primera", "tercera", "segunda"])
    guest.call("get_outcome", dict(session_id=old, delivery_id=second.delivery_id),
               transport="rest", expected="session_mismatch")
    valid = dict(VERSIONS, input=dict(session_id=guest.session.session_id, delivery_id=second.delivery_id))
    check.assertEqual(guest.host.dispatch("get_outcome", valid), {"error": {"code": "identity_proof_invalid"}})
    with check.assertRaises(PermissionDenied):
        guest.host.acknowledge(replace(guest.session, session_id=old), first.delivery_id, str(receipt.pk))
    guest.action("get_outcome", delivery_id=first.delivery_id, agent_id=scope.agent_id, expected="invalid_input")
    guest.action("get_outcome", delivery_id=first.delivery_id, receipt_id=str(receipt.pk), expected="invalid_input")
    with check.assertRaises(PermissionDenied):
        guest.host.expect(guest.session, replace(first, session_id=guest.session.session_id))
    before_reads = delivery_snapshot()
    with patch.object(guest.host.service.pending_store, "lookup", side_effect=DatabaseError):
        guest.action("get_outcome", delivery_id=first.delivery_id, expected="outcome_unavailable")
    check.assertEqual(delivery_snapshot(), before_reads)
    with patch("servidor.agentes.participacion.timeline", side_effect=DatabaseError):
        guest.action("get_outcome", delivery_id=first.delivery_id, expected="outcome_unavailable")
        with check.assertRaises(PermissionDenied):
            guest.host.acknowledge(guest.session, first.delivery_id, str(receipt.pk))
    check.assertEqual(delivery_snapshot(), before_reads)
    check.assertIsNone(store.lookup(event, scope, first.delivery_id).acknowledged_receipt_id)
    check.assertEqual(awaiting(guest), ["primera", "tercera", "segunda"])
    # Ni un vínculo incompleto ni uno con huella ajena pueden producir
    # una confirmación, un permiso de reenvío o un acuse.
    def rejected_receipt(code):
        guest.action("get_outcome", delivery_id=first.delivery_id, expected=code)
        with check.assertRaises(PermissionDenied):
            guest.host.acknowledge(guest.session, first.delivery_id, str(receipt.pk))

    for change, code in ((dict(receipt_id=None), "outcome_unavailable"),
                         (dict(agent_id="otro-titular"), "permission_denied"),
                         (dict(delivery_sha256="f" * 64), "permission_denied")):
        with transaction.atomic():
            DeliveryBinding.objects.filter(pk=first.delivery_id).update(**change)
            rejected_receipt(code)
            transaction.set_rollback(True)
    # T003 protege la fila. Simular aparte una lectura incoherente, sin
    # desactivar los controles ni sobrescribir el original.
    for field, value in (("agent_id", "otro-titular"), ("event_id", sibling), ("content", "Otra cifra")):
        with check.assertRaises(IntegrityError), transaction.atomic():
            Delivery.objects.filter(pk=receipt.pk).update(**{field: value})
        wrong = copy(receipt)
        setattr(wrong, field, value)
        with patch.object(queue, "get_receipt", return_value=wrong):
            rejected_receipt("permission_denied" if field == "agent_id" else "outcome_unavailable")
    check.assertEqual(box.pending(**owner), ["primera", "tercera", "segunda"])
    connection.close()
    recovered = consult(guest, awaiting(guest)[0], "rest")
    check.assertEqual((recovered["receipt_id"], recovered["received_at"], recovered["session_id"],
                       recovered["delivery_sha256"]),
                      (str(receipt.pk), receipt.received_at.isoformat(), old, first.delivery_sha256))
    check.assertFalse(recovered["late"])
    check.assertEqual(awaiting(guest), ["tercera", "segunda"])
    check.assertEqual(delivery_snapshot(), before_reads)
    check.assertEqual(store.lookup(event, scope, first.delivery_id).ref, first)
    check.assertEqual(guest.host.public_credit(first.delivery_id)["credit_name"], "Sede Norte")
    # Consultar el recibo en otra sesión no permite cargar allí la ejecución original.
    usage = dict(run_id="externa", revision=1, tokens=1234, state="measured",
                 source="environment", final=True, corrected=False)
    with check.assertRaises(PermissionDenied):
        guest.report_usage(first.delivery_id, usage)

    # El cliente guardó el recibo y perdió el proceso antes del acuse.
    box = Outbox(box.path)
    check.assertEqual(box.pending(**owner), ["tercera", "segunda"])
    guest = restart(extra=("report_delivery_usage",))
    check.assertEqual(consult(guest, first.delivery_id, "mcp"), recovered)
    check.assertEqual(awaiting(guest), ["tercera", "segunda"])
    with check.assertRaisesRegex(PermissionDenied, "no transfiere"):
        guest.report_usage(first.delivery_id, usage)
    check.assertFalse(UsageReport.objects.filter(agent_id=scope.agent_id).exists())
    with check.assertRaises(PermissionDenied):
        guest.host.acknowledge(guest.session, second.delivery_id, recovered["receipt_id"])
    pending_second = store.lookup(event, scope, second.delivery_id)
    check.assertEqual((pending_second.ref, pending_second.acknowledged_receipt_id), (second, None))
    second_binding = DeliveryBinding.objects.values().get(pk=second.delivery_id)
    guest.host.acknowledge(guest.session, first.delivery_id, recovered["receipt_id"])
    guest = restart()
    check.assertEqual(store.lookup(event, scope, first.delivery_id).acknowledged_receipt_id,
                      recovered["receipt_id"])
    with check.assertRaises(Rejected):
        store.register(event, first)
    check.assertEqual(store.lookup(event, scope, second.delivery_id), pending_second)
    store.register(event, second)
    check.assertEqual(store.lookup(event, scope, second.delivery_id), pending_second)
    check.assertEqual(DeliveryBinding.objects.values().get(pk=second.delivery_id), second_binding)
    check.assertEqual(store.lookup(event, scope, first.delivery_id).acknowledged_receipt_id,
                      recovered["receipt_id"])
    guest.host.acknowledge(guest.session, first.delivery_id, recovered["receipt_id"])
    guest.action("get_outcome", delivery_id=first.delivery_id, expected="permission_denied")
    check.assertCountEqual(store.outstanding(event, scope, old), ["segunda", "tercera"])
    missing, interrupted = awaiting(guest)
    check.assertEqual((missing, interrupted), (third.delivery_id, second.delivery_id))
    second_receipt = consult(guest, interrupted, "rest")
    original = Delivery.objects.get(delivery_id=second.delivery_id)
    check.assertEqual((second_receipt["receipt_id"], second_receipt["received_at"], second_receipt["session_id"],
                       second_receipt["delivery_sha256"], second_receipt["late"]),
                      (str(original.pk), original.received_at.isoformat(), old, second.delivery_sha256, False))
    check.assertNotEqual(second_receipt["receipt_id"], recovered["receipt_id"])
    check.assertEqual(awaiting(guest), [third.delivery_id])

    # El recibo ya está en la bandeja. Interrumpir solo la escritura del acuse.
    check.assertEqual(box.reference(**owner, delivery_id=interrupted), second)
    before = delivery_snapshot()
    bindings, deliveries, tasks = before
    check.assertFalse(bindings[interrupted]["acknowledged"])
    expected = bindings.copy()
    expected[interrupted] = dict(bindings[interrupted], acknowledged=True)
    with transaction.atomic():
        guest.host.acknowledge(guest.session, interrupted, second_receipt["receipt_id"])
        check.assertEqual(delivery_snapshot(), (expected, deliveries, tasks))
        transaction.set_rollback(True)
    connection.close()
    check.assertEqual(delivery_snapshot(), before)
    check.assertEqual(store.lookup(event, scope, interrupted), pending_second)
    check.assertEqual(box.reference(**owner, delivery_id=interrupted), second)
    check.assertEqual(awaiting(guest), [third.delivery_id])
    guest.host.acknowledge(guest.session, second.delivery_id, second_receipt["receipt_id"])
    check.assertEqual(delivery_snapshot(), (expected, deliveries, tasks))
    check.assertEqual(store.lookup(event, scope, interrupted).acknowledged_receipt_id,
                      second_receipt["receipt_id"])
    check.assertEqual(box.reference(**owner, delivery_id=interrupted), second)
    check.assertEqual(awaiting(guest), [third.delivery_id])
    connection.close()
    check.assertIsNone(consult(guest, missing, "mcp"))
    check.assertEqual(awaiting(guest), [third.delivery_id])
    with check.assertRaises(PermissionDenied):
        guest.host.acknowledge(guest.session, third.delivery_id, recovered["receipt_id"])
    check.assertEqual(store.outstanding(event, scope, old), ("tercera",))
    check.assertEqual(box.pending(**owner), ["tercera"])
    check.assertEqual(calls, [("get_outcome", "primera", "rest"), ("get_outcome", "primera", "mcp"),
                              ("get_outcome", "segunda", "rest"), ("get_outcome", "tercera", "mcp")])
    now += 600
    guest.action("get_outcome", delivery_id=third.delivery_id, expected="permission_denied")
    with check.assertRaises(PermissionDenied):
        guest.host.acknowledge(guest.session, first.delivery_id, recovered["receipt_id"])
    check.assertEqual((Delivery.objects.count(), Task.objects.count()), (2, 2))
    check.assertEqual(timeline(key).filter(kind="handoff.delivery").count(), 2)
    check_active_bindings(acknowledged=True)
    print("O09 interrumpida al confirmar · O10 con otra admisión · dos transportes")
    print("0008 protegida antes y después de los acuses")
    print("2 procesos · 2 comprobantes · 1 pendiente sin recepción · 0 reenvíos")


if __name__ == "__main__":
    root = Path(sys.argv[1])
    context = get_context("spawn")
    process = context.Process(target=prepare, args=(root,))
    process.start()
    process.join()
    check.assertEqual(process.exitcode, CRASH_AFTER_COMMIT)
    recover(root)
