"""K30. Dos plazas de P30, dos bandejas privadas y un mismo historial de La Horda."""
from contextlib import closing
import json
from multiprocessing import get_context
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace
from uuid import uuid4

from django.db import connection

from kit import ensayo
from kit.nucleo.envios import DeliveryScope, Outbox
from pruebas.paquete_case import approved_tariff
from pruebas.participacion_case import Participant
from pruebas.portal_case import check, reconnect, setup
from pruebas.replica_case import project_sample


CONTRIBUTIONS = (("clausula", "E124", "slot_1", "rest"), ("tabla", "TAB", "slot_2", "mcp"))


def admit(person, project, event, transport, clock, *, recovery=False):
    from servidor.agentes.mercado import Session
    from servidor.agentes.participacion import ConnectedTrial

    person.host = ConnectedTrial(project, event, clock=clock)
    person.transport = transport
    sid = person.open_session()
    person.session = Session(person.agent_id, sid, frozenset({"cost"}), 60, 0 if recovery else 5000,
                             questions=frozenset({"P30"}))
    operations = {"join_channel", "get_outcome"}
    if not recovery:
        operations.update({"select_task", "reserve_task", "submit_delivery"})
    person.allowed = lambda op, **effort: op in operations
    person.host.admit(person.session, task_id="tarifas", authorize=person.allowed, recovery_only=recovery)
    return sid


def contribute(root, resources, trust, project, event, name, source, slot, transport, ready):
    reconnect(root)
    from servidor.investigacion.models import Delivery

    now = 3600
    person = Participant(resources, trust, root / name, alias="Nube")
    sid = admit(person, project, event, transport, lambda: now)
    offer = person.action("select_task", task_id="tarifas", known_task_version="t1")
    check.assertIn(slot, offer["slot_ids"])
    lease = person.action("reserve_task", task_id="tarifas", task_version="t1", role="check", slot_id=slot)
    box = Outbox.create(person.key.parent / "envios.sqlite")
    owner = dict(agent_id=person.agent_id, session_id=sid)

    def send(op, body):
        nonlocal now
        check.assertEqual(op, "submit_delivery")
        # Ambos originales ya están registrados antes de cada pareja de O09.
        ready.wait()
        receipt = person.call(op, body)
        check.assertFalse(receipt["late"])

        # Duplicar la petición en el transporte antes de responder al kit.
        # El duplicado de la corrección llega cuando la plaza ya venció.
        now = lease["expires_at"] + 1 if "supersedes" in body else now + 30
        check.assertEqual(person.call(op, body), receipt)
        record = Delivery.objects.get(delivery_id=body["delivery_id"])
        check.assertEqual((str(record.pk), record.received_at.isoformat()),
                          (receipt["receipt_id"], receipt["received_at"]))
        if "supersedes" in body:
            raise ConnectionAbortedError("Corte antes de guardar la corrección")
        return receipt

    def submit(body):
        uid = box.stage(agent_id=person.agent_id, delivery=body)
        box.deliver(**owner, delivery_id=uid, authorized=person.allowed, dispatch=send,
                    register=lambda ref: person.host.expect(person.session, ref))

    first = dict(project_id=project, question_id="P30", session_id=sid, reservation_id=lease["reservation_id"],
                 task_id="tarifas", task_version="t1", target_version="V1", source_ids=[source],
                 delivery_id=f"{name}-1", contribution_id=name, contribution_version=f"{name}-v1",
                 run_id=f"lectura-{name}", text=f"{name} indica un precio por hora.")
    correction = dict(first, delivery_id=f"{name}-2", contribution_version=f"{name}-v2",
                      supersedes=first["contribution_version"], run_id=f"revision-{name}",
                      text=f"{name} indica un precio por turno.")
    submit(first)
    with check.assertRaisesRegex(ConnectionAbortedError, "Corte"):
        submit(correction)
    connection.close()


def reconstruct(person, name, source, booking):
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery

    sid = person.session.session_id
    scope = DeliveryScope(person.agent_id, booking.project_id, "P30", "tarifas")
    access = dict(scope=scope, session_id=sid, authorized=person.allowed)
    box = Outbox(person.key.parent / "envios.sqlite")
    check.assertEqual(box.awaiting_ack(**access), [f"{name}-1"])
    check.assertEqual(box.awaiting_outcome(**access), [f"{name}-2"])
    # El comprobante identifica el cuerpo por huella. Contrastar también el
    # original local completo con el historial, sin depender de esa huella.
    with closing(sqlite3.connect(box.path.as_uri() + "?mode=ro", uri=True)) as db:
        saved = [json.loads(row[0]) for row in db.execute("SELECT original FROM requests ORDER BY rowid")]
    rows = timeline(booking.project_id, event_id=booking.event_id).filter(
        kind="handoff.delivery", data__input__contribution_id=name)
    check.assertEqual(len(saved), 2)
    check.assertEqual([row.actor_id for row in rows], [person.agent_id] * 2)
    check.assertEqual(saved, [row.data["input"] for row in rows])
    previous = None
    for number, body in enumerate(saved, 1):
        uid = f"{name}-{number}"
        check.assertEqual(body["reservation_id"], booking.data["reservation_id"])
        check.assertEqual(body["session_id"], booking.data["session_id"])
        check.assertEqual(body["delivery_id"], uid)
        check.assertEqual(body["contribution_version"], f"{name}-v{number}")
        check.assertEqual(body.get("supersedes"), previous)
        check.assertEqual(body["source_ids"], [source])
        previous = body["contribution_version"]
        owner = dict(agent_id=person.agent_id, session_id=body["session_id"], delivery_id=uid)
        ref = box.reference(**owner)
        check.assertEqual(ref.scope, scope)
        if number == 2:
            box.recover(**access, agent_id=person.agent_id, delivery_id=uid, attempt=ref, dispatch=person.call)
        cached = Outbox(box.path).deliver(**owner, authorized=check.fail, dispatch=check.fail)
        record = Delivery.objects.get(delivery_id=uid)
        check.assertEqual(record.agent_id, person.agent_id)
        check.assertEqual((cached["agent_id"], cached["session_id"], cached["delivery_sha256"]),
                          (person.agent_id, ref.session_id, ref.delivery_sha256))
        check.assertEqual((cached["receipt_id"], cached["received_at"]),
                          (str(record.pk), record.received_at.isoformat()))
        person.acknowledge(box, ref)
    check.assertFalse(box.awaiting_outcome(**access))
    check.assertFalse(box.awaiting_ack(**access))


def exercise(root):
    from servidor.administracion.fuentes import submit_source
    from servidor.agentes.mercado import publish_task
    from servidor.agentes.models import DeliveryBinding
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery, Task

    admin = SimpleNamespace(pk=1, is_authenticated=True, is_active=True, is_superuser=True)
    project, events = project_sample(admin)
    key, event = project.pk, events["P30"]
    publish_task(key, event, actor_id="equipo", task_id="tarifas", role="check", skill="cost", slots=2,
                 estimated_minutes=10, estimated_tokens=5000, priority=1, target_version="V1",
                 reason="Cotejar la cláusula y la tabla de precios")
    manifest = json.loads(approved_tariff(key, event).manifest)
    sources = {}
    for item in manifest["document"]["inputs"]:
        source = submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                               citation=f"{item['reference']} · v{item['version']}")
        sources[item["artifact_id"]] = str(source.pk)
    check.assertNotEqual(sources["E124"], sources["TAB"])
    resources, trust = ensayo.publish(root, ensayo.artifacts())
    connection.close()
    context = get_context("spawn")
    ready = context.Barrier(2, timeout=10)
    children = []
    try:
        for name, artifact, slot, transport in CONTRIBUTIONS:
            process = context.Process(target=contribute, args=(
                root, resources, trust, key, event, name, sources[artifact], slot, transport, ready))
            process.start()
            children.append(process)
        for process in children:
            process.join(15)
            check.assertEqual(process.exitcode, 0)
    finally:
        for process in children:
            if process.is_alive():
                process.kill()
                process.join()
            process.close()

    # Denegar ambos cruces mientras las dos correcciones aún esperan acuse.
    rows = timeline(key, event_id=event)
    people = {}
    for name, artifact, slot, transport in CONTRIBUTIONS:
        booking = rows.get(kind="market.reserve", data__slot_id=slot)
        person = Participant(resources, trust, root / name, alias="Nube", expected_agent_id=booking.actor_id)
        admit(person, key, event, "mcp" if transport == "rest" else "rest", lambda: 7200, recovery=True)
        people[name] = person, sources[artifact], booking
    for name, other in (("clausula", "tabla"), ("tabla", "clausula")):
        person, _, _ = people[name]
        peer, _, _ = people[other]
        check.assertNotEqual(person.agent_id, peer.agent_id)
        uid = f"{other}-2"
        with check.assertRaises(PermissionError):
            Outbox(peer.key.parent / "envios.sqlite").recover(
                agent_id=person.agent_id, session_id=person.session.session_id, delivery_id=uid,
                authorized=person.allowed, dispatch=check.fail)
        person.action("get_outcome", delivery_id=uid, expected="permission_denied")
    for name, (person, source, booking) in people.items():
        reconstruct(person, name, source, booking)
    check.assertEqual(rows.filter(kind="handoff.delivery").count(), 4)
    check.assertEqual(DeliveryBinding.objects.filter(acknowledged=True).count(), 4)
    check.assertEqual((Delivery.objects.count(), Task.objects.count()), (4, 4))
    print("2 titulares · 2 correcciones simultáneas · 4 comprobantes con su hora original")


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    setup(folder)
    exercise(folder)
