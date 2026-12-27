"""T029. Verificar la reserva privada en bases desechables con conexiones independientes."""

from dataclasses import replace
from pathlib import Path
import sys
from threading import Barrier
from unittest.mock import patch

from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor

from kit.nucleo.envios import DeliveryRef
from pruebas.asignacion_aportes_case import simultaneous
from pruebas.portal_case import administrator, check, setup
from pruebas.protocol_examples import examples
from servidor.agentes.contrato import Rejected
from servidor.agentes.pendientes import PendingDelivery


BASE = "0005_founder_usage"
CONSENT = "0006_agent_report_consent"
PROMPT = "0007_agent_report_prompt"
BINDING = "0008_delivery_binding"


def migrate(version):
    """Cambiar de esquema y verificar lo que encuentra una conexión nueva."""
    state = MigrationExecutor(connection).migrate([("agentes", version)])
    connection.close()
    connection.check_constraints()
    tables = connection.introspection.table_names()
    for name, since in (("AgentReportConsent", CONSENT), ("AgentReportPrompt", PROMPT),
                        ("DeliveryBinding", BINDING)):
        check.assertEqual(f"agentes_{name.lower()}" in tables, version >= since)
    return state.apps


def check_schema():
    """Comprobar el esquema instalado incluso tras recrear la tabla."""
    from servidor.agentes.models import DeliveryBinding

    with connection.cursor() as cursor:
        constraints = connection.introspection.get_constraints(cursor, DeliveryBinding._meta.db_table)
    keys = {tuple(c["columns"]) for c in constraints.values() if c["unique"] or c["primary_key"]}
    check.assertEqual(keys, {("delivery_id",), ("receipt_id",)})
    references = {tuple(c["columns"]): c["foreign_key"] for c in constraints.values() if c["foreign_key"]}
    check.assertEqual(references, {("receipt_id",): ("investigacion_delivery", "receipt_id"),
                                   ("event_id",): ("telemetria_questionevent", "event_id")})
    check.assertTrue(constraints["pending_ack_requires_receipt"]["check"])
    check.assertFalse(DeliveryBinding.objects.exists())


def migration(project, store, agent_id, body):
    """Conservar el proyecto, las decisiones y los comprobantes anteriores a 0008."""
    from servidor.administracion.models import Project
    from servidor.agentes.models import DeliveryBinding
    from servidor.investigacion.models import Delivery, ResearchEvent, Task
    from servidor.investigacion.queue import accept_delivery
    from servidor.telemetria.models import QuestionEvent

    def rows(model):
        return list(model.objects.order_by("pk").values())

    def history():
        return [rows(model) for model in (Project, QuestionEvent, ResearchEvent, Delivery, Task)]

    # El proyecto y sus entregas existen antes de ofrecer el informe mensual.
    legacy = []
    for uid, author, tokens in (("anterior", agent_id, None), ("anterior-2", "sin-informe", 0)):
        content = f"Aporte de ensayo {uid}"
        receipt = accept_delivery(agent_id=author, event_id=project.root_id, delivery_id=uid,
                                  content=content, tokens=tokens)
        previous = DeliveryRef.from_delivery(author, dict(body, delivery_id=uid, text=content))
        legacy.append((previous, str(receipt.pk)))
    original = history()
    check.assertEqual([len(records) for records in original], [1, 1, 1, 2, 2])
    apps = migrate(CONSENT)
    check.assertEqual(history(), original)
    consent = apps.get_model("agentes", "AgentReportConsent")
    check.assertEqual(rows(consent), [])
    # Incluso el consentimiento del propio autor es ajeno al permiso de O10.
    consent.objects.create(agent_id=agent_id, email="ensayo@example.org")
    saved = rows(consent)
    with check.assertRaises(IntegrityError), transaction.atomic():
        consent.objects.create(agent_id=agent_id, email="otro@example.org")

    # Partir directamente de 0006. Ensayar también la vuelta a 0007 con
    # una consulta anterior que no puede autorizar el acceso a un aporte.
    prompts = []
    for version in (BINDING, CONSENT, PROMPT, BINDING, PROMPT, BINDING):
        apps = migrate(version)
        check.assertEqual(history(), original)
        check.assertEqual(rows(apps.get_model("agentes", "AgentReportConsent")), saved)
        if version >= PROMPT:
            prompt = apps.get_model("agentes", "AgentReportPrompt")
            check.assertEqual(rows(prompt), prompts)
            if version == PROMPT and not prompts:
                prompt.objects.create(agent_id=agent_id)
                prompts = rows(prompt)
        if version == BINDING:
            check_schema()
            for previous, receipt_id in legacy:
                with check.assertRaises(Rejected) as denied:
                    store.register(project.root_id, previous)
                check.assertEqual(denied.exception.error["code"], "permission_denied")
                check.assertIsNone(store.lookup(project.root_id, previous.scope, previous.delivery_id))
                with check.assertRaises(Rejected):
                    store.acknowledge(project.root_id, previous, receipt_id)
            check.assertFalse(DeliveryBinding.objects.exists())
    check.assertEqual(history(), original)


def check_repeated_receipt(store, event, ref, body):
    """Dos conexiones reciben la misma entrega. El acuse no vuelve a abrir la reserva."""
    from servidor.agentes.almacen_pendientes import bind_receipt
    from servidor.investigacion.models import Delivery, Task
    from servidor.investigacion.queue import accept_delivery, enqueue_delivery

    payload = dict(agent_id=ref.scope.agent_id, event_id=event, delivery_id=ref.delivery_id,
                   content=body["text"], tokens=None)

    def receive():
        connection.close()
        with transaction.atomic():
            receipt = enqueue_delivery(**payload)
            bind_receipt(receipt, body)
        return str(receipt.pk)

    foreign = replace(ref.scope, agent_id="otro-titular")
    # Un comprobante ajeno con la clave global tomada no es un envío pendiente.
    with transaction.atomic():
        enqueue_delivery(**dict(payload, agent_id=foreign.agent_id))
        with check.assertRaises(Rejected) as conflict:
            store.lookup(event, ref.scope, ref.delivery_id)
        check.assertEqual(conflict.exception.error["code"], "outcome_unavailable")
        transaction.set_rollback(True)

    first = receive()

    def check_owner(acknowledged):
        connection.close()
        with check.assertRaises(PermissionError):
            accept_delivery(**dict(payload, agent_id=foreign.agent_id))
        with check.assertRaises(Rejected) as denied:
            store.lookup(event, foreign, ref.delivery_id)
        check.assertEqual(denied.exception.error["code"], "permission_denied")
        check.assertEqual(store.lookup(event, ref.scope, ref.delivery_id),
                          PendingDelivery(event, ref, first if acknowledged else None))

    check_owner(False)
    check.assertEqual(receive(), first)
    for _ in range(2):
        connection.close()
        store.acknowledge(event, ref, first)
    check_owner(True)
    # Tras el acuse el anfitrión recupera el comprobante, sin volver a vincularlo.
    connection.close()
    check.assertEqual(str(accept_delivery(**payload).pk), first)
    with check.assertRaises(ValueError):
        accept_delivery(**dict(payload, content="Texto distinto"))
    connection.close()
    check.assertEqual(store.lookup(event, ref.scope, ref.delivery_id), PendingDelivery(event, ref, first))
    check.assertEqual(Delivery.objects.filter(delivery_id=ref.delivery_id).count(), 1)
    check.assertEqual(Task.objects.filter(receipt_id=first).count(), 1)
    check.assertNotIn(ref.delivery_id, store.outstanding(event, ref.scope, ref.session_id))
    with check.assertRaises(Rejected):
        store.register(event, ref)
    with check.assertRaises(Rejected):
        store.acknowledge(event, replace(ref, session_id="ajena"), first)


def check_interrupted_confirmation(store, event, author, body):
    from servidor.agentes.almacen_pendientes import bind_receipt
    from servidor.agentes.models import DeliveryBinding
    from servidor.investigacion.models import Delivery, Task
    from servidor.investigacion.queue import accept_delivery, claim, enqueue_delivery, finish

    ref = DeliveryRef.from_delivery(author, body)
    uid = ref.delivery_id
    initial_tasks = Task.objects.count()

    def pending(receipt_id):
        connection.close()
        check.assertEqual(store.lookup(event, ref.scope, uid), PendingDelivery(event, ref))
        check.assertIn(uid, store.outstanding(event, ref.scope, ref.session_id))
        row = DeliveryBinding.objects.get(pk=uid)
        check.assertEqual(row.receipt_id, receipt_id)
        check.assertFalse(row.acknowledged)
        check.assertEqual(Delivery.objects.filter(delivery_id=uid).count(), int(receipt_id is not None))
        check.assertEqual(Task.objects.count(), initial_tasks + int(receipt_id is not None))

    store.register(event, ref)
    pending(None)
    store.register(event, ref)
    for abort in (True, False):
        with transaction.atomic():
            receipt = enqueue_delivery(agent_id=author, event_id=event, delivery_id=uid,
                                       content=body["text"], tokens=None)
            bind_receipt(receipt, body)
            check.assertEqual(Task.objects.filter(receipt=receipt).count(), 1)
            if abort:
                transaction.set_rollback(True)
        pending(None if abort else receipt.pk)

    confirmed = str(receipt.pk)
    with transaction.atomic():
        store.acknowledge(event, ref, confirmed)
        check.assertTrue(DeliveryBinding.objects.get(pk=uid).acknowledged)
        transaction.set_rollback(True)
    pending(receipt.pk)

    # La segunda conexión lee después de la escritura y antes de su commit.
    gate = Barrier(2, timeout=5)

    def race(ack):
        if ack:
            with transaction.atomic():
                store.acknowledge(event, ref, confirmed)
                gate.wait()
                gate.wait()
            return store.lookup(event, ref.scope, uid)
        gate.wait()
        result = store.lookup(event, ref.scope, uid)
        gate.wait()
        return result

    reading, acknowledged = simultaneous(race, [False, True])
    check.assertEqual(acknowledged, PendingDelivery(event, ref, confirmed))
    check.assertEqual(reading, PendingDelivery(event, ref))
    task = claim(receipt.task_id, worker_id="ensayo")
    check.assertIsNotNone(task)
    outcome = dict(worker_id=task.worker_id, lease_id=task.lease_id, result="Una hora de ensayo")
    check.assertEqual(finish(task.pk, **outcome), outcome["result"])
    completed = Task.objects.get(pk=task.pk).completed_at
    for _ in range(2):
        store.acknowledge(event, ref, confirmed)
        connection.close()
        check.assertEqual(store.lookup(event, ref.scope, uid), PendingDelivery(event, ref, confirmed))
        check.assertNotIn(uid, store.outstanding(event, ref.scope, ref.session_id))
        retry = accept_delivery(agent_id=author, event_id=event, delivery_id=uid, content=body["text"], tokens=None)
        check.assertEqual((retry.pk, retry.task_id, retry.task.completed_at), (receipt.pk, task.pk, completed))
        check.assertEqual(finish(retry.task_id, **outcome), outcome["result"])
        check.assertIsNone(claim(retry.task_id, worker_id="otro"))
    check.assertEqual(Delivery.objects.get(delivery_id=uid).pk, receipt.pk)
    check.assertEqual(Task.objects.filter(receipt=receipt).count(), 1)


def check_absent_and_failed_read(store, event, ref):
    """La ausencia devuelve None y una lectura fallida propaga el error."""
    from servidor.agentes.models import DeliveryBinding
    from servidor.investigacion.models import Delivery, Task

    uid = "lectura"
    receipts, tasks = Delivery.objects.count(), Task.objects.count()
    check.assertIsNone(store.lookup(event, ref.scope, uid))
    check.assertNotIn(uid, store.outstanding(event, ref.scope, ref.session_id))
    with patch.object(DeliveryBinding.objects, "select_related",
                      side_effect=OperationalError("lectura fallida")):
        with check.assertRaisesRegex(OperationalError, "lectura fallida"):
            store.lookup(event, ref.scope, uid)
    check.assertFalse(DeliveryBinding.objects.filter(pk=uid).exists())
    check.assertEqual((Delivery.objects.count(), Task.objects.count()), (receipts, tasks))


def check_receipt_identity(store, event, ref, body, revision, foreign_root):
    """Detectar vínculos incongruentes antes y después del acuse."""
    from servidor.agentes.models import DeliveryBinding
    from servidor.investigacion.queue import enqueue_delivery

    uid = "identidad"
    owner = DeliveryRef.from_delivery(ref.scope.agent_id, dict(body, delivery_id=uid))
    for agent_id, target_event, target_uid in (
            ("otro-titular", event, uid),
            (owner.scope.agent_id, revision, uid),
            (owner.scope.agent_id, foreign_root, uid),
            (owner.scope.agent_id, event, "identidad-otra")):
        with transaction.atomic():
            store.register(event, owner)
            receipt = enqueue_delivery(agent_id=agent_id, event_id=target_event,
                                       delivery_id=target_uid, content=body["text"], tokens=None)
            for acknowledged in (False, True):
                DeliveryBinding.objects.filter(pk=uid).update(receipt=receipt, acknowledged=acknowledged)
                with check.assertRaises(Rejected) as denied:
                    store.lookup(event, owner.scope, uid)
                check.assertEqual(denied.exception.error["code"], "outcome_unavailable")
            transaction.set_rollback(True)


def exercise(admin=None):
    from servidor.administracion.proyectos import activate
    from servidor.agentes.almacen_pendientes import DatabasePendingStore
    from servidor.agentes.models import DeliveryBinding
    from servidor.telemetria.models import QuestionEvent

    check_schema()
    migrate(BASE)
    if admin is None:
        _, admin = administrator()
    project = activate(user=admin, question="¿Cuánto cuesta la sala de ensayo?")
    key, event = project.pk, project.root_id
    question = QuestionEvent.objects.get(pk=event).question_id
    example = next(row for row in examples() if row.id == "O09-first")
    body = dict(example.envelope["input"], project_id=key, question_id=question, delivery_id="pendiente")
    ref = DeliveryRef.from_delivery("agente-uno", body)
    store = DatabasePendingStore()
    migration(project, store, ref.scope.agent_id, body)
    other = activate(user=admin, question="¿Cuánto cuesta otra sala de ensayo?")

    def reserve(args):
        try:
            DatabasePendingStore().register(*args)
        except Rejected as exc:
            return exc.error["code"]
        return "ok"

    # Dos conexiones registran el mismo original a la vez.
    reordered = DeliveryRef.from_delivery(ref.scope.agent_id, dict(reversed(body.items())))
    check.assertEqual(simultaneous(reserve, [(event, ref), (event, reordered)]), ["ok", "ok"])
    connection.close()
    check.assertEqual(store.lookup(event, ref.scope, ref.delivery_id), PendingDelivery(event, ref))
    check.assertEqual(DeliveryBinding.objects.count(), 1)
    # El identificador es global incluso fuera de register y con otro agente.
    original = DeliveryBinding.objects.values().get()
    with check.assertRaises(IntegrityError), transaction.atomic():
        DeliveryBinding.objects.create(**dict(original, agent_id="segundo"))
    # Un solo anuncio sin recepción ya necesita la referencia privada.
    with check.assertRaises(IrreversibleError):
        migrate(PROMPT)
    connection.close()
    check.assertEqual(DeliveryBinding.objects.values().get(), original)
    for fields in (dict(text="Otro turno"), dict(source_ids=["distinta"]), dict(run_id="otra"),
                   dict(task_version="otra"), dict(target_version="otra"), dict(reservation_id="otra")):
        different = DeliveryRef.from_delivery(ref.scope.agent_id, body | fields)
        with check.assertRaises(Rejected) as error:
            store.register(event, different)
        check.assertEqual(error.exception.error, dict(code="delivery_conflict", new_version_required=True))
    for name in ("project_id", "question_id", "agent_id", "task_id"):
        scope = replace(ref.scope, **{name: "otro"})
        check.assertEqual(reserve((event, replace(ref, scope=scope))), "permission_denied")
        with check.assertRaises(Rejected):
            store.lookup(event, scope, ref.delivery_id)
        check.assertEqual(store.outstanding(event, scope, ref.session_id), ())
    check.assertEqual(reserve((event, replace(ref, session_id="otra"))), "permission_denied")
    check.assertEqual(store.outstanding(event, ref.scope, "otra"), ())
    with check.assertRaises(Rejected):
        store.acknowledge(event, ref, "inventado")
    with check.assertRaises(IntegrityError), transaction.atomic():
        DeliveryBinding.objects.filter(pk=ref.delivery_id).update(acknowledged=True)

    # En una carrera sin registro previo solo se conserva el original ganador.
    for uid, code in (("contenido", "delivery_conflict"), ("titular", "permission_denied"),
                      ("proyecto", "permission_denied")):
        a = dict(body, delivery_id=uid)
        left = DeliveryRef.from_delivery(ref.scope.agent_id, a)
        right = DeliveryRef.from_delivery("otro" if uid == "titular" else ref.scope.agent_id,
                                          dict(a, project_id=other.pk) if uid == "proyecto" else
                                          dict(a, text="Otra tarifa"))
        pair = [(event, left), (other.root_id if uid == "proyecto" else event, right)]
        results = simultaneous(reserve, pair)
        check.assertCountEqual(results, ["ok", code])
        winner_event, winner = pair[results.index("ok")]
        connection.close()
        check.assertEqual(store.lookup(winner_event, winner.scope, uid), PendingDelivery(winner_event, winner))
    check.assertEqual(DeliveryBinding.objects.count(), 4)
    check.assertEqual(store.lookup(event, ref.scope, ref.delivery_id), PendingDelivery(event, ref))
    check_repeated_receipt(store, event, ref, body)
    check.assertEqual(DeliveryBinding.objects.count(), 4)
    check_interrupted_confirmation(store, event, ref.scope.agent_id, dict(body, delivery_id="corte"))
    check_absent_and_failed_read(store, event, ref)
    with transaction.atomic():
        from servidor.investigacion.history import record_version
        revision = record_version(project_id=key, question_id=question, event_id="segunda-version",
                                  version=2, text="¿Cuánto cuesta una hora de ensayo?", author_id="editor",
                                  origin="Ensayo local", rule_id="revisión", rule_version=1, reason="Fijar unidad")
        check_receipt_identity(store, event, ref, body, revision.pk, other.root_id)
        transaction.set_rollback(True)
    check.assertEqual(DeliveryBinding.objects.count(), 5)
    print("0005, 0006, 0007 y 0008 · 2 entregas anteriores · 5 carreras · 3 cortes · 5 vínculos únicos")


if __name__ == "__main__":
    root = Path(sys.argv[1])
    if sys.argv[2:] == ["--postgresql"]:
        from django.core.management import call_command
        from pruebas.history_case import configure
        from pruebas.round_case import sample_admin

        configure("postgresql", root, additional_apps=[
            "servidor.conocimiento", "servidor.administracion", "servidor.agentes", "servidor.integridad"])
        if connection.introspection.table_names():
            raise RuntimeError("La base de ensayo debe estar vacía")
        call_command("migrate", verbosity=0)
        exercise(sample_admin())
    else:
        setup(root)
        exercise()
