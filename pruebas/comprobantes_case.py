"""T029 y T031. Recuperar el comprobante por otra vía, sin heredar la sesión."""
from multiprocessing import get_context
import json
from pathlib import Path
import sys
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import connection

from kit import ensayo
from kit.nucleo import instalar
from kit.nucleo.envios import DeliveryScope, Outbox
from pruebas.paquete_case import trial_reference
from pruebas.paridad_local_case import Visitor
from pruebas.participacion_case import read_only
from pruebas.portal_case import administrator, check, reconnect, setup
from pruebas.relevo_portal_case import check_extract, save, stage
from pruebas.replica_case import project_sample


def visitor(resources, trust, path, identity=None):
    person = Visitor(resources, trust, path, "Sol", expected_agent_id=identity)
    # Solo las tuberías locales del ensayo, sin servidor HTTP.
    person.trace, person.cut, person.server = [], False, None
    return person


def interrupted(root, sender, version, late, *, evidence_ref=None):
    from servidor.investigacion.models import Delivery

    box, owner, body = stage(root, sender, sender.selection, version, evidence_ref=evidence_ref)
    sender.trace.clear()
    sender.cut = True
    try:
        with check.assertRaises(ConnectionAbortedError):
            box.deliver(**owner, authorized=sender.allowed, dispatch=sender.call,
                        register=lambda ref: sender.host.expect(sender.session, ref))
    finally:
        sender.cut = False
    (operation, envelope, reply), = sender.trace
    check.assertEqual((operation, envelope["input"]), ("submit_delivery", body))
    receipt = reply["result"]
    check.assertEqual(receipt.get("evidence_ref"), evidence_ref)
    row = Delivery.objects.get(delivery_id=owner["delivery_id"])
    check.assertEqual(receipt["receipt_id"], str(row.pk))
    check.assertEqual(receipt["received_at"], row.received_at.isoformat())
    check.assertIs(receipt["late"], late)
    check.assertEqual(receipt["tracking_url"], sender.link)
    return box.path, box.reference(**owner), receipt


def consult(person, attempt, *, permitted):
    path, ref, receipt = attempt
    box, uid = Outbox(path), ref.delivery_id
    scope = DeliveryScope(person.agent_id, person.host.project_id, person.host.service.question, person.task)
    access = dict(scope=scope, session_id=person.session.session_id, authorized=person.allowed)
    owner = dict(agent_id=ref.scope.agent_id, session_id=ref.session_id)
    check.assertEqual(box.pending(**owner), [uid])
    person.trace.clear()
    args = dict(**access, agent_id=person.agent_id, delivery_id=uid)
    if not permitted:
        before = path.read_bytes()
        check.assertEqual(box.awaiting_outcome(**access), [])
        with check.assertRaises(PermissionError):
            box.recover(**args, dispatch=check.fail)
        person.action("get_outcome", delivery_id=uid, expected="permission_denied")
        with check.assertRaises(PermissionDenied):
            person.host.acknowledge(person.session, uid, receipt["receipt_id"])
        check.assertEqual(path.read_bytes(), before)
        return
    check.assertEqual(box.awaiting_outcome(**access), [uid])
    saved = box.recover(**args, dispatch=person.call)
    if saved["contribution_version"] == "a2":
        check.assertEqual(saved["evidence_ref"]["version"], "2029-v4")
    else:
        check.assertNotIn("evidence_ref", saved)
    (operation, envelope, reply), = person.trace
    check.assertEqual((operation, envelope["input"]), ("get_outcome", dict(
        session_id=person.session.session_id, delivery_id=uid)))
    check.assertEqual({key: reply["result"][key] for key in receipt}, receipt)
    check.assertEqual(reply["result"]["credit"]["credit_name"], "Sede Norte")
    check.assertEqual(saved, {key: value for key, value in receipt.items() if key != "tracking_url"})
    reopened = Outbox(path)
    check.assertFalse(reopened.pending(**owner))
    check.assertEqual(reopened.awaiting_ack(**access), [uid])
    person.acknowledge(reopened, ref)
    check.assertFalse(reopened.awaiting_ack(**access))
    record = person.host.service.pending_store.lookup(person.host.event_id, scope, uid)
    check.assertEqual((record.ref, record.acknowledged_receipt_id), (ref, receipt["receipt_id"]))


def restarted(root, resources, trust, profile, transport, events, version, now, attempts):
    reconnect(root)
    from servidor.agentes.mercado import Session
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery, Task

    _, ref, receipt = attempts[0]
    scope, uid = ref.scope, ref.delivery_id
    event, key = events["P30"], scope.project_id
    host = ConnectedTrial(key, event, clock=lambda: now)
    guest = visitor(resources, trust, profile, scope.agent_id)
    other = visitor(resources, trust, root / ("otra-" + transport))
    check.assertEqual(guest.name, other.name)
    check.assertNotEqual(guest.agent_id, other.agent_id)
    public = read_only(key, receipt["tracking_url"])
    for text in (guest.name, guest.agent_id, "Sede Norte", receipt["receipt_id"]):
        check.assertIn(text, public)
    for text in (ref.delivery_sha256, ref.session_id, "Texto reservado"):
        check.assertNotIn(text, public)
    check.assertFalse(host.authorized_sessions(version))

    def enter(person, server, task, *, closing=False):
        person.host, person.transport, person.task = server, transport, task
        sid = person.open_session(minutes=10)
        check.assertNotEqual(sid, ref.session_id)
        check.assertNotIn("credit_name", server.session_profile(sid, person.agent_id))
        check.assertNotIn(sid, server.authorized_sessions(version))
        person.session = Session(person.agent_id, sid, frozenset({"cost"}), 10, 0,
                                 questions=frozenset({server.service.question}))
        person.action("get_outcome", delivery_id=uid, expected="permission_denied")
        permissions = {"join_channel", "close_session" if closing else "get_outcome"}
        person.allowed = lambda op: op in permissions
        server.admit(person.session, task_id=task, authorize=person.allowed, recovery_only=not closing)
        return sid

    guest.host, guest.transport = host, transport
    guest.call("get_outcome", dict(session_id=ref.session_id, delivery_id=uid), expected="session_mismatch")
    closed = enter(guest, host, scope.task_id, closing=True)
    guest.action("get_outcome", delivery_id=uid, expected="permission_denied")
    guest.action("close_session", tokens=dict(confirmed=0, pending=0, source="kit"))
    guest.call("get_outcome", dict(session_id=closed, delivery_id=uid), expected="session_closed")
    enter(other, host, scope.task_id)
    other.call("get_outcome", dict(session_id=receipt["tracking_url"], delivery_id=uid), expected="session_mismatch")
    consult(other, attempts[0], permitted=False)
    for question, task, permitted in (("P31", scope.task_id, False), ("P30", "otra", False),
                                      ("P30", scope.task_id, True)):
        server = host if question == "P30" else ConnectedTrial(key, events[question], clock=lambda: now)
        sid = enter(guest, server, task)
        check.assertNotEqual(sid, closed)
        for attempt in attempts:
            consult(guest, attempt, permitted=permitted)
    check.assertNotIn("credit_name", host.session_profile(sid, guest.agent_id))
    check.assertFalse(host.authorized_sessions(version))
    check.assertEqual(host.public_credit(uid)["credit_name"], "Sede Norte")
    check.assertEqual(timeline(key).filter(kind="study.decision").count(), 1)
    check.assertEqual(timeline(key).filter(kind="handoff.delivery").count(), 2)
    check.assertEqual(Delivery.objects.filter(event_id=event).count(), 2)
    check.assertEqual(Task.objects.filter(receipt__event_id=event).count(), 2)
    connection.close()


def exercise(root):
    from servidor.administracion.fuentes import submit_source
    from servidor.agentes import relevo
    from servidor.agentes.mercado import publish_task
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.acciones import timeline
    from servidor.telemetria.protocolo import example_protocol
    from servidor.telemetria.registro import register_protocol

    _, admin = administrator()
    files = ensayo.artifacts()
    resources, trust = ensayo.publish(root, files)
    profile = instalar.select_kit(json.loads(files[instalar.BASE + "catalogo.json"]), instalar.PROFILE)
    for send, read in (("rest", "mcp"), ("mcp", "rest")):
        project, events = project_sample(admin, context=send)
        key, event = project.pk, events["P30"]
        publish_task(key, event, actor_id="equipo", task_id="unidades", role="check", skill="cost",
                     priority=1, estimated_minutes=10, estimated_tokens=5000,
                     reason="Verificar la unidad", target_version="V1")
        document = example_protocol()
        document["population"]["event_ids"] = [event]
        study = register_protocol(project_id=key, document=document, author_id="ensayo",
                                  reason="Reinicio", changed_analyses="Cobertura", expected_revision=0)
        now = 3600
        clock = lambda: now
        origin = visitor(resources, trust, root / send)
        origin.enter(ConnectedTrial(key, event, clock=clock), send, clock, profile, "unidades",
                     credit_name="Sede Sur")
        last = save(origin, 1)
        origin.close(0)
        connection.close()
        sender = visitor(resources, trust, root / send, origin.agent_id)
        source = submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                               citation="Tarifa B de 2029", passage="240 EUR por turno")
        evidence = trial_reference(source)
        host = ConnectedTrial(key, event, clock=clock, approved_evidence=(evidence,))
        lease = sender.enter(host, send, clock, profile, "unidades", study_version=study.version,
                             credit_name="Sede Norte")
        check.assertNotEqual(origin.session.session_id, sender.session.session_id)
        check.assertNotEqual(origin.link, sender.link)
        check_extract(lease["handoff"], last, origin)
        check.assertEqual(host.authorized_sessions(study.version), {sender.session.session_id})
        now = lease["expires_at"] - 1
        first = interrupted(root, sender, 1, late=False)
        rows = timeline(key, event_id=event)
        check.assertEqual(rows.filter(kind="handoff.delivery").count(), 1)
        check.assertEqual(relevo.public_leaf_handoffs(key, [event], until=rows.last().sequence), {})
        delivery, = relevo.public_deliveries(key, sender.link.rstrip("/").split("/")[-1])
        check.assertEqual(delivery["previous"], [])
        check.assertEqual(delivery["tracking_url"], sender.link)
        check.assertEqual(delivery["receipt_id"], first[2]["receipt_id"])
        now += 1
        second = interrupted(root, sender, 2, late=True, evidence_ref=evidence)
        connection.close()
        process = get_context("spawn").Process(target=restarted, args=(
            root, resources, trust, sender.root, read, events, study.version, now, (first, second)))
        process.start()
        process.join()
        check.assertEqual(process.exitcode, 0)
        print(f"{send} -> {read} · 1 en plazo · 1 tardía · 0 reenvíos")


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    setup(folder)
    exercise(folder)
