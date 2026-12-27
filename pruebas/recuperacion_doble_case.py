"""I08. Dos clientes desconectados, dos proyectos de salas y un único anfitrión."""
from dataclasses import replace
from pathlib import Path
from shutil import copytree
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from kit.nucleo.envios import Outbox
from kit.nucleo.instalar import private, read_private_json
from pruebas import recorrido_local as local
from pruebas.portal_case import check
from pruebas.recorrido_local_case import fingerprint, run
from pruebas.recuperacion_local_case import inspect_attempt, run_pair
from pruebas.reserva_local_case import client_library
from pruebas.round_case import sample_admin
from servidor.agentes.contrato import Rejected


def rejected(operation, *args):
    with check.assertRaises(Rejected) as failure:
        operation(*args)
    check.assertEqual(failure.exception.error["code"], "permission_denied")


def check_owners(base, projects, acknowledged):
    """Contrastar cada referencia local con la base reabierta y aislar cada dimensión del permiso."""
    from servidor.agentes.almacen_pendientes import DatabasePendingStore
    from servidor.agentes.models import DeliveryBinding, UsageReport
    from servidor.investigacion.models import Delivery, Task

    store = DatabasePendingStore()
    check.assertEqual((DeliveryBinding.objects.count(), Delivery.objects.count(), Task.objects.count()), (2, 2, 2))
    check.assertFalse(UsageReport.objects.exists())
    items = {}
    for name, project in projects.items():
        kit = base / name / "kit"
        profiles = read_private_json(kit / ".perfiles.json")
        agent = profiles["profiles"][profiles["active"]]
        path, = (kit / "entregas").glob("*.sqlite")
        binding = DeliveryBinding.objects.get(event__project_id=project.pk)
        uid = path.stem
        ref = Outbox(path).reference(agent_id=agent, session_id=binding.session_id, delivery_id=uid)
        event = binding.event_id
        receipt = binding.receipt
        check.assertEqual((binding.pk, binding.agent_id, binding.event.question_id), (uid, agent, "P2"))
        check.assertEqual((receipt.delivery_id, receipt.event_id, receipt.agent_id), (uid, event, agent))
        check.assertEqual((ref.scope.project_id, ref.scope.question_id), (project.pk, "P2"))
        record = store.lookup(event, ref.scope, uid)
        check.assertEqual(record.ref, ref)
        check.assertEqual(record.acknowledged_receipt_id, str(receipt.pk) if name in acknowledged else None)
        check.assertEqual(store.outstanding(event, ref.scope, ref.session_id), () if name in acknowledged else (uid,))
        items[name] = (ref, event, str(receipt.pk), receipt.task_id, receipt.received_at)
    first, second = items.values()
    for left, right in ((first, second), (second, first)):
        ref, event, receipt, task, _ = left
        other, other_event, foreign_receipt, other_task, _ = right
        check.assertNotEqual(task, other_task)
        check.assertNotEqual(receipt, foreign_receipt)
        check.assertNotEqual(ref.delivery_id, other.delivery_id)
        check.assertNotEqual(ref.session_id, other.session_id)
        check.assertNotEqual(ref.scope.agent_id, other.scope.agent_id)
        for scope in (replace(ref.scope, agent_id=other.scope.agent_id),
                      replace(ref.scope, project_id=other.scope.project_id)):
            rejected(store.lookup, event, scope, ref.delivery_id)
            rejected(store.acknowledge, event, replace(ref, scope=scope), receipt)
            check.assertEqual(store.outstanding(event, scope, ref.session_id), ())
        rejected(store.lookup, other_event, other.scope, ref.delivery_id)
        rejected(store.acknowledge, event, ref, foreign_receipt)
        rejected(store.acknowledge, event, replace(ref, session_id=other.session_id), receipt)
    return items


def exercise(base):
    folder = base / "salas"
    run(folder, "--iniciar", "--json")
    client_library(base / "cliente-aislado")
    processes = set()
    with local.open_trial(folder, write=True) as north:
        from pruebas.reserva_local import follow
        from servidor.administracion.models import Project
        from servidor.investigacion.acciones import timeline

        with patch.object(local, "CONTEXT", local.CONTEXT + " · Segunda sede"):
            south = local.start_tree(admin=sample_admin(), attempt=uuid4())
        projects = {"norte": north, "sur": south}
        check.assertNotEqual(north.pk, south.pk)
        for name in projects:
            private(base / name)

    def step(name, phase, transport):
        return run_pair(base, processes, phase, "P2", transport, name, projects[name].context)

    traces = {}
    # Cada O09 se interrumpe al salir de la transacción. Nadie ha recibido aún el comprobante.
    traces["norte"], = step("norte", "despues", "rest")
    traces["sur"], = step("sur", "despues", "mcp")

    def inspect(north_queries, south_queries, *, acknowledged=(), waiting=()):
        with local.open_trial(folder, write=True):
            identities = check_owners(base, projects, acknowledged)
            receipts = {}
            for name, queries in (("norte", north_queries), ("sur", south_queries)):
                project = Project.objects.get(pk=projects[name].pk)
                check.assertEqual(project.root_id, projects[name].root_id)
                leaf = local._recovery_leaf(project, "P2")
                item = inspect_attempt(base / name, project, leaf, recorded=True, queries=queries,
                                       acknowledged=name in acknowledged, ack_pending=name in waiting,
                                       original_receipt=traces[name])
                check.assertEqual(item["receipt_id"], traces[name]["receipt_id"])
                check.assertEqual(timeline(project.pk).filter(kind="handoff.delivery").count(), 1)
                receipts[name] = item
            return identities, receipts

    original = inspect(0, 0)
    _, receipts = original
    # Con el mismo alias y la misma hoja de la otra sala, la bandeja
    # no selecciona una entrega ni transmite su identificador.
    for name, other, transport in (("norte", "sur", "mcp"), ("sur", "norte", "rest")):
        box, = (base / name / "kit" / "entregas").glob("*.sqlite")
        before = fingerprint(box)
        check.assertIsNone(run_pair(base, processes, "ajeno", "P2", transport, name, projects[other].context))
        check.assertEqual(fingerprint(box), before)
    check.assertEqual(inspect(0, 0), original)
    # El primer cliente guarda el recibo, pero no llega a comunicar el acuse.
    check.assertIsNone(step("norte", "antes-acuse", "mcp"))
    check.assertEqual(inspect(1, 0, waiting={"norte"}), original)
    # El segundo completa todo el recorrido mientras el primero sigue pendiente.
    check.assertEqual(step("sur", "consultar", "rest"), receipts["sur"])
    check.assertEqual(inspect(1, 1, waiting={"norte"}, acknowledged={"sur"}), original)
    # Copia en frío de la base común. Las dos bandejas permanecen en los clientes.
    database = folder / "history.db"
    check.assertEqual(list(folder.iterdir()), [database])
    digest = fingerprint(database)[2]
    with TemporaryDirectory(dir=base) as previous:
        source = Path(previous) / "origen"
        folder.rename(source)
        copytree(source, folder)
    check.assertFalse(source.exists())
    check.assertEqual(fingerprint(database)[2], digest)
    check.assertEqual(inspect(1, 1, waiting={"norte"}, acknowledged={"sur"}), original)
    # Se pierde la respuesta del acuse ya confirmado. Repetirlo no consulta ni reenvía O09.
    check.assertIsNone(step("norte", "tras-acuse", "mcp"))
    check.assertEqual(inspect(2, 1, waiting={"norte"}, acknowledged=projects), original)
    check.assertEqual(step("norte", "repetir-acuse", "rest"), receipts["norte"])
    check.assertEqual(inspect(3, 1, acknowledged=projects), original)
    check.assertEqual(len(processes), 16)
    with local.open_trial(folder):
        for name, other in (("norte", "sur"), ("sur", "norte")):
            link = receipts[name]["tracking_url"]
            for lang in ("es", "en"):
                view = follow(projects[name], link, lang)
                check.assertEqual((view["project_id"], view["alias"], view["deliveries"]),
                                  (projects[name].pk, "Nube", 1))
                with check.assertRaises(Rejected) as error:
                    follow(projects[other], link, lang)
                check.assertEqual(error.exception.error["code"], "tracking_not_found")
    print("2 proyectos · 2 titulares · 2 comprobantes · 2 acuses · 0 reenvíos")


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
