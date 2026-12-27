"""T022 y T031. Retirar la oferta durante una entrega y volver solo para cerrar."""
from contextlib import closing
from copy import copy
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import sys
from unittest.mock import patch
from uuid import uuid4

from kit import ensayo
from kit.nucleo import identidad, instalar, limites
from kit.nucleo.avisos import Notices
from kit.nucleo.envios import Outbox, delivery_digest
from pruebas import intercambio
from pruebas.participacion_case import Participant, read_only
from pruebas.test_kit_update import release, URL
from pruebas.portal_case import administrator, check, client, setup
from pruebas.structure_case import debate


def check_outboxes(directory, expected):
    """Contrastar todas las bandejas, incluidas las que aún esperan recepción."""
    paths = sorted(directory.glob("cola-*.sqlite"))
    check.assertEqual(len(paths), expected)
    for path in paths:
        check.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            columns = [column[1] for column in db.execute("PRAGMA table_info(requests)")]
            check.assertEqual(columns, ["delivery_id", "agent_id", "session_id", "original", "attempted",
                                        "receipt", "delivery_sha256", "acknowledged"])
            (original, digest, saved, acknowledged), = db.execute(
                "SELECT original, delivery_sha256, receipt, acknowledged FROM requests")
            check.assertEqual(acknowledged, int(saved is not None))
            check.assertEqual(digest, delivery_digest(json.loads(original)))
            check.assertEqual(set(json.loads(original)), {
                "delivery_id", "session_id", "reservation_id", "project_id", "question_id", "task_id",
                "task_version", "target_version", "contribution_id", "contribution_version", "text",
                "source_ids", "run_id"})
        raw = path.read_bytes()
        for private in (b"PRIVATE KEY", b"PUBLIC KEY", b"@example.", b"Sede Norte", b"report_email",
                        b"authorized", b"technology", b"study_protocol_version", b"signature", b"nonce"):
            check.assertFalse(private in raw, path.name)


def update_pending(directory, guest, host, transport, uid):
    """La candidata falla después de recibir la respuesta de O10."""
    from servidor.agentes.contrato import TrialService, VERSIONS

    files = release("0.5.0")
    url = instalar.BASE + "kits/universal/0.5.0"
    bundle = json.loads(files[url])
    code = bundle["files"]["consola.py"]
    bundle["files"]["consola.py"] = code.replace(
        "    _send(dict(outcome=reply))",
        "    if op == 'get_outcome' and 'result' in reply: sys.exit(1)\n    _send(dict(outcome=reply))")
    files[url] = instalar.encode(bundle)
    resources, trust = ensayo.publish(directory, files)
    args = (resources, URL, trust, guest.root, guest.name.lower())
    legacy = TrialService({})
    with check.assertRaisesRegex(ValueError, "kit_version"):
        instalar.install(*args, supported=legacy.supported)
    current = guest.root / "programa/vigente"
    check.assertEqual(current.read_text().strip(), guest.info["package_sha256"])
    updated = instalar.install(*args, supported=host.service.supported)
    check.assertEqual(updated["kit_version"], "0.5.0")
    check.assertEqual(updated["agent_id"], guest.agent_id)
    guest.info = updated
    envelope = dict(VERSIONS, kit_version="0.5.0", input=dict(scope="public"))
    reply = intercambio.call(guest.root, trust, transport, "explore", envelope, legacy.dispatch)
    check.assertEqual(reply, {"error": {"code": "kit_unsupported", "supported": ["0.4.0"]}})
    guest.call("explore", envelope["input"])

    # Las dos versiones se admiten, pero la firma de una no acredita la otra.
    from servidor.agentes.acreditacion import Proof, payload
    nonce = host.challenge()
    op = "get_outcome"
    body = dict(session_id=guest.session.session_id, delivery_id=uid)
    signed = payload(host.project_id, host.event_id, nonce, op, dict(VERSIONS, input=body))
    proof = Proof(nonce, guest.public, identidad.sign(guest.key, signed))
    reply = intercambio.call(guest.root, trust, transport, op, dict(envelope, input=body),
                             lambda name, request: host.dispatch(name, request, proof=proof))
    check.assertEqual(reply, {"error": {"code": "identity_proof_invalid"}})
    return args


def blocked_rollback(guest, args, initial, damage, uid):
    """Ni el aviso de fallo ni otra apertura permiten usar una copia inválida."""
    from servidor.agentes.contrato import VERSIONS

    programs = guest.root / "programa"
    failed = guest.info["package_sha256"]
    if damage == "program":
        source = programs / initial["package_sha256"] / "consola.py"
        source.write_bytes(source.read_bytes() + b"\n# Cambio posterior a la firma\n")
        error = "anterior fue modificado"
    else:
        check.assertEqual(damage, "pointer")
        (programs / "respaldos" / failed).write_text("referencia incompleta\n")
        error = "Huella de instalación"
    with patch.object(instalar, "_installed", side_effect=AssertionError("Se ejecutó una copia inválida")):
        for report in (failed, None):
            with check.assertRaisesRegex(ValueError, error):
                instalar.install(*args, failed_package=report, supported=guest.host.service.supported)
    check.assertEqual(instalar._pointer(programs / "vigente"), failed)
    check.assertEqual(instalar._failures(programs), {failed})
    envelope = dict(VERSIONS, kit_version=guest.info["kit_version"],
                    input=dict(session_id=guest.session.session_id, delivery_id=uid))
    with check.assertRaisesRegex(ValueError, "Reversión pendiente"):
        intercambio.call(guest.root, guest.trust, guest.transport, "get_outcome", envelope, check.fail)


def reconcile(guest, stranger, previous, host, box, delivery, original_receipt, expire):
    """Comprobar la consulta a ambos lados del vencimiento de la sesión original."""
    from django.core.exceptions import PermissionDenied
    from django.db import DatabaseError
    from servidor.investigacion import queue

    uid, sid = delivery["delivery_id"], delivery["session_id"]
    task = delivery["task_id"]
    owner = dict(agent_id=guest.agent_id, session_id=sid)
    revoked = set()

    def admit(person, scope):
        person.host, person.transport = host, guest.transport
        new = person.open_session(minutes=10, credit_name="Sede Norte")
        person.session = replace(guest.session, session_id=new, agent_id=person.agent_id, minutes=10)
        person.allowed = lambda op: new not in revoked and op in ("join_channel", "get_outcome")
        host.admit(person.session, task_id=scope, authorize=person.allowed)
        host.availability(person.session, remaining_minutes=0)
        return person

    # Un segundo antes de vencer, la sesión nueva aún no puede consultar.
    admit(copy(guest), task).action("get_outcome", delivery_id=uid, expected="permission_denied")
    expire()
    # La sesión más antigua comparte clave, tarea y pregunta y aún no vence.
    # No es una nueva acreditación para este pendiente.
    check.assertGreater(host.service.admissions[previous.session.session_id].expires_at, host._clock())
    previous.action("get_outcome", delivery_id=uid, expected="permission_denied")
    if original_receipt:
        with check.assertRaises(PermissionDenied):
            host.acknowledge(previous.session, uid, original_receipt["receipt_id"])
    current = admit(copy(guest), task)
    guest.action("get_outcome", delivery_id=uid, expected="permission_denied")
    stranger.action("get_outcome", delivery_id=uid, expected="permission_denied")
    admit(copy(guest), "otra").action("get_outcome", delivery_id=uid, expected="permission_denied")
    new = current.session.session_id
    stranger.call("get_outcome", dict(session_id=new, delivery_id=uid), expected="session_mismatch")
    current.action("get_outcome", delivery_id="desconocida", expected="permission_denied")
    current.call("submit_delivery", dict(delivery, session_id=new), expected="permission_denied")
    ref = box.reference(**owner, delivery_id=uid)
    store = host.service.pending_store
    announced = store.lookup(host.event_id, ref.scope, uid)
    before = box.path.read_bytes()
    revoked.add(new)
    current.action("get_outcome", delivery_id=uid, expected="permission_denied")
    revoked.clear()
    with patch.object(queue, "get_receipt", side_effect=DatabaseError):
        current.action("get_outcome", delivery_id=uid, expected="outcome_unavailable")
    if original_receipt:
        # El historial ya acredita la recepción, aunque falle la lectura de la cola.
        with patch.object(queue, "get_receipt", return_value=None):
            current.action("get_outcome", delivery_id=uid, expected="outcome_unavailable")
    else:
        with check.assertRaises(PermissionDenied):
            host.acknowledge(current.session, uid, "sin-comprobante")
    calls = []

    def consult(op, body):
        calls.append(op)
        check.assertEqual(body, dict(session_id=new, delivery_id=uid))
        reply = current.call(op, body)
        if original_receipt:
            check.assertEqual({k: reply[k] for k in original_receipt}, original_receipt)
        else:
            check.assertEqual(reply, dict(delivery_id=uid, reception="pending"))
        if len(calls) == 1:
            raise ConnectionError("Se perdió la respuesta de O10")
        return reply

    def recover():
        return Outbox(box.path).recover(agent_id=current.agent_id, session_id=new, delivery_id=uid,
                                        scope=ref.scope, authorized=current.allowed, dispatch=consult)

    with check.assertRaises(ConnectionError):
        recover()
    check.assertEqual(box.path.read_bytes(), before)
    check.assertEqual(store.lookup(host.event_id, ref.scope, uid), announced)
    check.assertEqual(box.pending(**owner), [uid])
    result = recover()
    check.assertEqual(calls, ["get_outcome"] * 2)
    check.assertEqual(store.lookup(host.event_id, ref.scope, uid).ref, ref)
    check.assertEqual(store.outstanding(host.event_id, ref.scope, sid), (uid,))
    if original_receipt is None:
        check.assertIsNone(result)
        check.assertEqual(box.path.read_bytes(), before)
        check.assertEqual(box.pending(**owner), [uid])
        return
    check.assertEqual(result["receipt_id"], original_receipt["receipt_id"])
    check.assertEqual(result["session_id"], sid)
    check.assertEqual(box.pending(**owner), [])
    # Corte tras guardar el recibo y antes de avisar al anfitrión.
    check.assertEqual(recover(), result)
    check.assertEqual(calls, ["get_outcome"] * 3)
    access = dict(scope=ref.scope, session_id=new, authorized=current.allowed)
    check.assertEqual(box.awaiting_ack(**access), [uid])
    with check.assertRaises(PermissionDenied):
        current.confirm_receipt(result, signer=stranger)
    changed = dict(result, late=not result["late"])
    with check.assertRaises(PermissionDenied):
        current.confirm_receipt(changed, signed=result)
    with check.assertRaises(PermissionDenied):
        current.confirm_receipt(changed)
    for session, receipt in ((guest.session, result["receipt_id"]), (stranger.session, result["receipt_id"]),
                             (current.session, "incorrecto")):
        with check.assertRaises(PermissionDenied):
            host.acknowledge(session, uid, receipt)
    revoked.add(new)
    current.action("get_outcome", delivery_id=uid, expected="permission_denied")
    with check.assertRaises(PermissionDenied):
        host.acknowledge(current.session, uid, result["receipt_id"])
    with check.assertRaises(PermissionDenied):
        current.confirm_receipt(result)
    with check.assertRaises(PermissionError):
        current.acknowledge(box, ref)
    revoked.clear()
    current.acknowledge(box, ref)
    check.assertEqual(box.awaiting_ack(**access), [])
    host.acknowledge(current.session, uid, result["receipt_id"])
    current.action("get_outcome", delivery_id=uid, expected="permission_denied")
    check.assertEqual(store.outstanding(host.event_id, ref.scope, sid), ())


def interrupt_preparation(box, guest, ref, delivery):
    """Simular el corte antes y después de confirmar el anuncio. Todavía no ha salido O09."""
    from django.db import connection, transaction
    from servidor.investigacion.models import Delivery

    host = guest.host
    store = host.service.pending_store
    uid = ref.delivery_id
    owner = dict(agent_id=guest.agent_id, session_id=ref.session_id, delivery_id=uid)

    def interrupted(saved):
        check.assertEqual(saved, ref)
        with transaction.atomic():
            host.expect(guest.session, saved)
            if not commit:
                raise ConnectionError("Anuncio sin confirmar")
        raise ConnectionError("Confirmación perdida")

    for commit in (False, True):
        with check.assertRaises(ConnectionError):
            box.deliver(**owner, authorized=guest.allowed, register=interrupted, dispatch=check.fail)
        connection.close()
        pending = store.lookup(host.event_id, ref.scope, uid)
        check.assertEqual(pending.ref if pending else None, ref if commit else None)
        check.assertFalse(Delivery.objects.filter(delivery_id=uid).exists())
        check.assertEqual(Outbox(box.path).reference(**owner), ref)
        check.assertEqual(box.awaiting_outcome(scope=ref.scope, session_id="otra", authorized=guest.allowed), [])
    for name, value in (("text", "Otra tarifa"), ("source_ids", []), ("run_id", "otro-calculo")):
        other = Outbox.create(box.path.with_name(f"colision-{name}-{uid}.sqlite"))
        other.stage(agent_id=guest.agent_id, delivery=delivery | {name: value})
        with check.assertRaisesRegex(ValueError, "ya está en uso"):
            other.deliver(**owner, authorized=guest.allowed, register=lambda item: host.expect(guest.session, item),
                          dispatch=check.fail)
        check.assertEqual(store.lookup(host.event_id, ref.scope, uid), pending)
        check.assertFalse(Delivery.objects.filter(delivery_id=uid).exists())


def tariff_project(admin, title, task):
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate
    from servidor.agentes import mercado

    project = activate(user=admin, question=title)
    debate(project, project.root_id, "Verificar la tarifa por turno")
    source = submit_source(project_id=project.pk, event_id=project.root_id,
                           contribution_id=uuid4(), citation="Tarifa ficticia")
    mercado.publish_task(project.pk, project.root_id, actor_id="sistema", task_id=task, role="check", skill="cost",
                         priority=1, estimated_minutes=10, estimated_tokens=5000,
                         reason="Verificar la unidad", target_version="V1")
    return project, source


def project_recovery(directory):
    """Dos P1 del mismo titular en la misma bandeja, con recepción en una sola."""
    from django.core.exceptions import PermissionDenied
    from django.db import connection
    from servidor.agentes import memoria
    from servidor.agentes.mercado import Session
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery, Task

    _, admin = administrator()
    files = ensayo.artifacts()
    resources, trust = ensayo.publish(directory, files)
    profile = instalar.select_kit(json.loads(files[instalar.BASE + "catalogo.json"]), instalar.PROFILE)
    root = directory / "equipo"
    guest = Participant(resources, trust, root, "Sol")
    box = Outbox.create(directory / "proyectos.sqlite")
    task = "unidades"
    calls = []

    def attempt(uid, transport, received):
        now = 3600
        clock = lambda: now
        project, source = tariff_project(admin, "¿Qué unidad indica la tarifa de prueba?", task)
        host = ConnectedTrial(project.pk, project.root_id, clock=clock)
        lease = guest.enter(host, transport, clock, profile, task)
        owner = dict(agent_id=guest.agent_id, session_id=guest.session.session_id)
        body = dict(session_id=owner["session_id"], reservation_id=guest.rid, project_id=project.pk,
                    question_id="P1", task_id=task, task_version="t1", target_version="V1", delivery_id=uid,
                    contribution_id="aporte", contribution_version="a1", run_id=uid,
                    source_ids=[str(source.pk)], text="Se cobra por turno.")
        box.stage(agent_id=guest.agent_id, delivery=body)
        ref = box.reference(**owner, delivery_id=uid)
        budget = dict(research_margin=5000, handoff_margin=1000)
        # Secuencias ficticias del destinatario, independientes del historial del proyecto.
        pages = {(0, None): list(range(1, 42)), (41, None): [41, 42, 42, 47], (42, 46): [46, 44, 43, 45]}

        def read(scope, *, after, through):
            check.assertEqual(scope, ref.scope)
            return pages.pop((after, through))

        with check.assertRaises(PermissionDenied):
            host.notices(guest.session, replace(ref.scope, project_id="ajeno"),
                         after=0, through=None, read=check.fail)
        for after, through in ((True, None), (-1, None), (42, 42), (42, 41), (42, 2**63)):
            with check.assertRaises(ValueError):
                host.notices(guest.session, ref.scope, after=after, through=through, read=check.fail)
        initial = guest.rejoin(read, **budget)
        check.assertEqual(initial["cursor"], 41)
        check.assertEqual(initial["brief"]["status"], "reserved")
        budget["previous"] = initial["brief"]["checkpoint"]
        receipt = None

        def cut(op, data):
            nonlocal receipt
            calls.append((op, uid))
            check.assertEqual((op, data), ("submit_delivery", body))
            if received:
                receipt = guest.call(op, data)
                check.assertEqual(receipt["tracking_url"], guest.link)
            raise ConnectionError("Corte antes de guardar la respuesta")

        with check.assertRaises(ConnectionError):
            box.deliver(**owner, delivery_id=uid, authorized=guest.allowed, dispatch=cut,
                        register=lambda ref: host.expect(guest.session, ref))
        connection.close()
        before = timeline(project.pk).count(), set(host.service.sessions), box.path.read_bytes()
        gap = guest.rejoin(read, **budget)
        check.assertEqual(gap, dict(cursor=42, applied=[42], missing=[43, 46], brief=None))
        connection.close()
        # La plaza del segundo proyecto vence durante el corte. Leer no la renueva.
        now = lease["expires_at"] - 1 if received else lease["expires_at"]
        resumed = guest.rejoin(read, **budget)
        check.assertFalse(pages)
        check.assertEqual(resumed["applied"], [43, 44, 45, 46, 47])
        check.assertEqual((resumed["cursor"], resumed["missing"]), (47, None))
        check.assertEqual(resumed["brief"]["status"], "reserved" if received else "available")
        check.assertEqual(resumed["brief"]["task_version"], lease["task_version"])
        admission = host.service.admissions[owner["session_id"]]

        def delayed(scope, *, after, through):
            nonlocal now
            check.assertEqual((after, through), (47, None))
            if not received:
                now = admission.work_until
            return [48]

        if received:
            # La oferta abreviada vence durante la lectura del resumen, antes del límite local.
            host.availability(guest.session, remaining_minutes=1)
            original = memoria.session_brief

            def late_brief(*args, **kwargs):
                nonlocal now
                result = original(*args, **kwargs)
                now += 60
                return result

            with patch.object(memoria, "session_brief", late_brief), check.assertRaises(PermissionDenied):
                guest.rejoin(delayed, **budget)
            check.assertTrue(guest.allowed("session_brief"))
        else:
            with check.assertRaises(PermissionDenied):
                guest.rejoin(delayed, **budget)
        for now in (admission.work_until, admission.expires_at):
            with check.assertRaises(PermissionError):
                guest.rejoin(check.fail, **budget)
            check.assertFalse(guest.allowed("reserve_task"))
            check.assertEqual(guest.allowed("get_outcome"), now < admission.expires_at)
        check.assertEqual((timeline(project.pk).count(), set(host.service.sessions), box.path.read_bytes()), before)
        check.assertEqual(box.pending(**owner), [uid])
        return project, ref, receipt

    first, recorded, receipt = attempt("recibida", "rest", True)
    second, missing, absent = attempt("ausente", "mcp", False)
    check.assertIsNone(absent)
    check.assertNotEqual(first.pk, second.pk)
    check.assertNotEqual(recorded.session_id, missing.session_id)
    check.assertEqual(replace(recorded.scope, project_id=second.pk), missing.scope)

    def visit(project, own, foreign, transport, *, acknowledged=False):
        connection.close()
        host = ConnectedTrial(project.pk, project.root_id, clock=lambda: 7200)
        current = Participant(resources, trust, root, "Sol", expected_agent_id=guest.agent_id)
        current.host, current.transport = host, transport
        sid = current.open_session(minutes=10)
        current.session = Session(current.agent_id, sid, frozenset({"cost"}), 10, 0, questions=frozenset({"P1"}))
        allowed = lambda op: op in {"join_channel", "get_outcome"}
        host.admit(current.session, task_id=task, authorize=allowed, recovery_only=True)
        with check.assertRaises(PermissionDenied):
            host.notices(current.session, own.scope, after=47, through=None, read=check.fail)
        access = dict(scope=own.scope, session_id=sid, authorized=allowed)
        reopened = Outbox(box.path)
        uid = own.delivery_id
        check.assertEqual(reopened.awaiting_outcome(**access), [] if acknowledged else [uid])
        check.assertIsNone(host.public_credit(foreign.delivery_id))
        current.action("get_outcome", delivery_id=foreign.delivery_id, expected="permission_denied")
        with check.assertRaises(PermissionDenied):
            host.acknowledge(current.session, foreign.delivery_id, receipt["receipt_id"])
        if acknowledged:
            current.action("get_outcome", delivery_id=uid, expected="permission_denied")
            return

        def consult(op, data):
            calls.append((op, uid))
            check.assertEqual((op, data), ("get_outcome", dict(session_id=sid, delivery_id=uid)))
            result = current.call(op, data)
            if own == recorded:
                check.assertEqual({k: result[k] for k in receipt}, receipt)
                check.assertEqual(result["credit"], host.public_credit(uid))
            else:
                check.assertEqual(result, dict(delivery_id=uid, reception="pending"))
            return result

        saved = reopened.recover(**access, agent_id=current.agent_id, delivery_id=uid, dispatch=consult)
        if own == recorded:
            check.assertEqual(saved["receipt_id"], receipt["receipt_id"])
            host.acknowledge(current.session, uid, saved["receipt_id"])
        else:
            check.assertIsNone(saved)
            with check.assertRaises(PermissionDenied):
                host.acknowledge(current.session, uid, receipt["receipt_id"])
        store = host.service.pending_store
        binding = store.lookup(project.root_id, own.scope, uid)
        check.assertEqual(binding.ref, own)
        check.assertEqual(binding.acknowledged_receipt_id, receipt["receipt_id"] if own == recorded else None)
        check.assertEqual(store.outstanding(project.root_id, own.scope, own.session_id), () if own == recorded else (uid,))

    visit(second, missing, recorded, "rest")
    visit(first, recorded, missing, "mcp")
    visit(second, missing, recorded, "mcp")
    visit(first, recorded, missing, "rest", acknowledged=True)
    check.assertEqual(calls, [("submit_delivery", "recibida"), ("submit_delivery", "ausente"),
                              ("get_outcome", "ausente"), ("get_outcome", "recibida"), ("get_outcome", "ausente")])
    check.assertEqual(Delivery.objects.get().event_id, first.root_id)
    check.assertEqual(str(Task.objects.get().receipt_id), receipt["receipt_id"])
    for ref in (recorded, missing):
        owner = dict(agent_id=guest.agent_id, session_id=ref.session_id)
        check.assertEqual(box.reference(**owner, delivery_id=ref.delivery_id), ref)
        check.assertEqual(box.pending(**owner), [] if ref == recorded else [ref.delivery_id])
    print("2 proyectos · 1 titular · 1 comprobante · 1 pendiente sin recepción · 0 reenvíos")


def resume_without_timer(guest, admission):
    """El perfil instalado no basta para acreditar el temporizador al reconectar."""
    from django.core.exceptions import PermissionDenied

    host, task, sid = guest.host, admission.task_id, guest.session.session_id
    updated = instalar.select_kit(guest.client.verified_catalog(), instalar.PROFILE)
    initial = guest.env.checked
    guest.env = limites.Environment.from_profile(updated, {"one_off", "token_measurement_end_only"})
    check.assertEqual(guest.env.checked, initial - {"duration_limit"})
    guest.local.resume(authorized=True)
    check.assertEqual(guest.local.check(guest.env, task).reason, "duration_unavailable")
    for op in ("resume", "explore", "select_task", "reserve_task", "renew_reservation",
               "collaborate", "session_brief", "submit_delivery"):
        check.assertFalse(guest.allowed(op), op)
    for op in ("get_outcome", "save_progress", "release_task", "close_session"):
        check.assertTrue(guest.allowed(op), op)

    # Incluso antes de sincronizar la oferta, la admisión consulta el entorno actual.
    guest.action("explore", scope="recommended", expected="permission_denied")
    with check.assertRaises(PermissionDenied):
        host.availability(guest.session, remaining_minutes=50)
    check.assertIs(host.service.admissions[sid], admission)
    check.assertNotIn(sid, host.service.offers)
    check.assertNotIn(sid, host.service.offer_until)
    check.assertNotIn(sid, host.service.selected)
    check.assertEqual(guest.call("explore", dict(scope="public"))["project_id"], host.project_id)
    guest.action("select_task", task_id=task, known_task_version="t1", expected="permission_denied")
    guest.action("reserve_task", **guest.spot, expected="permission_denied")
    guest.action("renew_reservation", reservation_id=guest.rid, presence="working",
                 progress=guest.progress, expected="permission_denied")
    with check.assertRaises(PermissionDenied):
        host.brief(guest.session, task_version="t1", research_margin=5000, handoff_margin=1000)


def local_pause(directory):
    """Perder el control de duración antes del margen, con la misma admisión aún vigente."""
    from django.core.exceptions import PermissionDenied
    from django.db import connection
    from pruebas.relevo_portal_case import stage
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.models import Delivery

    _, admin = administrator()
    task = "unidades"
    for transport, received in (("rest", True), ("mcp", False)):
        now = 3600
        clock = lambda: now
        project, source = tariff_project(admin, f"¿Qué tarifa corresponde al turno {transport}?", task)
        host = ConnectedTrial(project.pk, project.root_id, clock=clock, kit_versions=("0.4.0", "0.5.0"))
        resources, trust = ensayo.publish(directory, ensayo.artifacts())
        guest = Participant(resources, trust, directory / transport, "Sol")
        profile = instalar.select_kit(guest.client.verified_catalog(), instalar.PROFILE)
        lease = guest.enter(host, transport, clock, profile, task)
        sid, link = guest.session.session_id, guest.link
        admission = host.service.admissions[sid]
        guest.save("antes-de-pausar", str(source.pk))
        notices = Notices(task, cursor=40)
        check.assertEqual(notices.receive([41], session=guest.local, env=guest.env)["applied"], [41])
        box, owner, body = stage(instalar.private(guest.root / "entregas"), guest, guest.selection, 1)
        ref = box.reference(**owner)
        uid = ref.delivery_id
        calls, original = [], {}

        def dispatch(op, data):
            calls.append(op)
            if op == "submit_delivery":
                check.assertEqual(data, body)
                if received:
                    original.update(guest.call(op, data))
                raise ConnectionError("Corte del transporte")
            check.assertEqual((op, data), ("get_outcome", dict(session_id=sid, delivery_id=uid)))
            outcome = guest.call(op, data)
            if not received:
                check.assertEqual(outcome, dict(delivery_id=uid, reception="pending"))
            return outcome

        def retry():
            return Outbox(box.path).deliver(**owner, authorized=guest.allowed, dispatch=dispatch,
                                            register=lambda saved: host.expect(guest.session, saved))

        with check.assertRaises(ConnectionError):
            retry()
        if received:
            # La aprobación de reanudar llega al vencimiento exacto de la oferta.
            check.assertTrue(guest.allowed("resume"))
            with patch.object(host, "_clock", side_effect=(now, now + 60)), check.assertRaises(PermissionDenied):
                host.availability(guest.session, remaining_minutes=1)
            check.assertNotIn(sid, host.service.offers)
            check.assertNotIn(sid, host.service.selected)
        guest.local.pause()
        if received:
            host.availability(guest.session, remaining_minutes=0)
        # En el segundo corte tampoco llegó la retirada de la oferta.
        check.assertEqual(sid in host.service.offers, not received)
        check.assertEqual(sid in host.service.selected, not received)
        connection.close()
        now += 60
        check.assertLess(now, lease["expires_at"])
        check.assertLess(now + 600, admission.work_until)
        ensayo.publish(directory, release("0.5.0"))
        guest.info = guest.client.install(guest.root, expected_agent_id=guest.agent_id,
                                          supported=host.service.supported)
        check.assertEqual(guest.info["kit_version"], "0.5.0")
        saved_link, = (guest.key.parent / "recibos").glob(f"{project.pk}-*.txt")
        check.assertEqual(saved_link.read_text(), link + "\n")
        guest.local.resume()
        check.assertEqual(guest.local.check(guest.env, task).reason, "paused")
        check.assertEqual(notices.receive([42], session=guest.local, env=guest.env)["cursor"], 41)
        with check.assertRaises(PermissionError):
            retry()
        check.assertEqual(calls, ["submit_delivery"])
        guest.action("get_outcome", delivery_id=uid, expected="permission_denied")
        read_only(project.pk, link)

        resume_without_timer(guest, admission)
        check.assertEqual(notices.receive([42], session=guest.local, env=guest.env),
                          dict(cursor=41, applied=[], missing=None))
        check.assertEqual(Outbox(box.path).reference(**owner), ref)
        store = host.service.pending_store
        check.assertEqual(store.outstanding(project.root_id, ref.scope, sid), (uid,))
        if received:
            receipt = retry()
            check.assertEqual(receipt, {k: v for k, v in original.items() if k != "tracking_url"})
            check.assertEqual(original["tracking_url"], link)
            guest.save("al-salir", str(source.pk))
            guest.close(0, pending=(box, ref))
        else:
            with check.assertRaises(PermissionError):
                retry()
            check.assertEqual(box.pending(agent_id=guest.agent_id, session_id=sid), [uid])
            guest.action("release_task", reservation_id=guest.rid, progress_id=guest.progress,
                         expected="pending_deliveries")
            now = admission.expires_at
            with check.assertRaises(PermissionError):
                retry()
            guest.action("get_outcome", delivery_id=uid, expected="permission_denied")
        check.assertEqual(calls, ["submit_delivery", "get_outcome"])
        check.assertEqual(box.pending(agent_id=guest.agent_id, session_id=sid), [] if received else [uid])
        check.assertEqual(store.outstanding(project.root_id, ref.scope, sid), () if received else (uid,))
        check.assertEqual(Delivery.objects.filter(event_id=project.root_id).count(), int(received))
        check.assertEqual(guest.local.used, limites.Amount())
        page = read_only(project.pk, link)
        check.assertNotIn(sid, page)
        if received:
            check.assertIn(original["receipt_id"], page)
    print("Pausa local · sin control de duración · 1 acuse · 1 pendiente · 0 reenvíos")


def exercise(directory):
    from django.core.exceptions import PermissionDenied
    from servidor.agentes import mercado
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.models import Delivery

    _, admin = administrator()
    profile = instalar.select_kit(json.loads(ensayo.artifacts()[instalar.BASE + "catalogo.json"]), instalar.PROFILE)
    scenarios = (
        ("rest", 3480, True, None), ("mcp", 3599, True, None),
        ("rest", 3570, False, None), ("mcp", 3570, False, None),
        ("rest", 3600, True, None), ("mcp", 3600, True, None),
        ("rest", 3600, False, None), ("mcp", 3600, False, None),
        ("rest", 3480, True, "program"), ("mcp", 3599, True, "pointer"),
    )
    for index, (transport, elapsed, received, damage) in enumerate(scenarios, 1):
        now = 3600
        task = "unidades"
        project, source = tariff_project(admin, f"¿Qué unidad indica la tarifa de prueba {index}?", task)
        key, event = project.pk, project.root_id
        clock = lambda: now
        host = ConnectedTrial(key, event, clock=clock, kit_versions=("0.4.0", "0.5.0"))
        resources, trust = ensayo.publish(directory, ensayo.artifacts())
        guest = Participant(resources, trust, directory / f"equipo-{index}", "Sol")
        if elapsed == 3600:
            previous = copy(guest)
            previous.host, previous.transport = host, transport
            initial_sid = previous.open_session(minutes=61)
            previous.session = mercado.Session(previous.agent_id, initial_sid, frozenset({"cost"}), 61, 0,
                                               questions=frozenset({"P1"}))
            consult_only = lambda op: op in {"join_channel", "get_outcome"}
            if transport == "rest":
                host.admit(previous.session, task_id=task, authorize=consult_only)
        lease = guest.enter(host, transport, clock, profile, task)
        sid = guest.session.session_id
        uid = f"original-{index}"
        owner = dict(agent_id=guest.agent_id, session_id=sid)
        delivery = dict(session_id=sid, reservation_id=guest.rid, project_id=key, question_id="P1",
                        delivery_id=uid, task_id=task, task_version="t1", target_version="V1",
                        contribution_id="aporte", contribution_version="a1", run_id="externa",
                        source_ids=[str(source.pk)], text="Se cobra por turno.")
        box = Outbox.create(directory / f"cola-{index}.sqlite")
        box.stage(agent_id=guest.agent_id, delivery=delivery)
        guest.call("submit_delivery", delivery, expected="permission_denied")
        check.assertFalse(Delivery.objects.filter(event_id=event).exists())
        ref = box.reference(**owner, delivery_id=uid)
        if index <= 2:
            interrupt_preparation(box, guest, ref, delivery)
        sent = []
        original_receipt = None

        def call(op, body):
            nonlocal original_receipt
            sent.append((op, guest.info["kit_version"]))
            if op == "submit_delivery":
                check.assertEqual(host.service.pending_store.lookup(event, ref.scope, uid).ref, ref)
                if received:
                    original_receipt = guest.call(op, body)
                raise ConnectionError("Respuesta perdida")
            check.assertEqual((op, body), ("get_outcome", dict(session_id=sid, delivery_id=uid)))
            return guest.call(op, body)

        def retry():
            return Outbox(box.path).deliver(**owner, delivery_id=uid, authorized=guest.allowed, dispatch=call,
                                            register=lambda saved: host.expect(guest.session, saved))

        with check.assertRaises(ConnectionError):
            retry()
        if elapsed == 3600:
            if received:
                # La sesión aún permite cerrar, pero la plaza vence mientras
                # el anfitrión espera la comprobación local de O08 u O11.
                now = lease["expires_at"] - 1
                guest.save("vigente", str(source.pk))
                local_check = guest.local.closing_allowed

                def delay(env, task):
                    nonlocal now
                    check.assertTrue(local_check(env, task))
                    now += 1
                    return True

                with patch.object(guest.local, "closing_allowed", delay):
                    if transport == "rest":
                        guest.action("save_progress", reservation_id=guest.rid, progress_id="tarde",
                                     finding="Otra unidad", doubt="Periodo", next_step="Revisar",
                                     source_ids=[str(source.pk)], pending=[], expected="reservation_expired")
                    else:
                        guest.action("release_task", reservation_id=guest.rid, progress_id=guest.progress,
                                     expected="reservation_expired")
                check.assertEqual(now, lease["expires_at"])
            if transport == "mcp":
                # Admitir tarde una sesión abierta antes de la original
                # tampoco equivale a una nueva acreditación O02.
                host.admit(previous.session, task_id=task, authorize=consult_only)
            # Sin pausa la oferta sigue visible. El reloj del anfitrión manda.
            admission = host.service.admissions[sid]
            host.service.admissions[sid] = replace(admission, authorize=lambda *a, **kw: True)
            budget = dict(task_version="t1", research_margin=5000, handoff_margin=1000)
            now = admission.work_until - 1
            host.brief(guest.session, **budget)

            def delayed_read(op):
                nonlocal now
                check.assertEqual(op, "session_brief")
                check.assertTrue(admission.authorize(op))
                now = admission.work_until
                return True

            # La lectura comienza con oferta y termina justo al entrar al margen.
            with patch.dict(host.service.admissions, {sid: replace(admission, authorize=delayed_read)}):
                with check.assertRaises(PermissionDenied):
                    host.brief(guest.session, **budget)
            check.assertEqual(now, admission.work_until)

            def expire():
                nonlocal now
                now = admission.expires_at
                with check.assertRaises(PermissionDenied):
                    host.brief(guest.session, **budget)

            for now in (admission.work_until, admission.expires_at - 1):
                with check.assertRaises(PermissionDenied):
                    host.brief(guest.session, **budget)
            stranger = Participant(resources, trust, directory / f"ajeno-{index}", "Luz")
            stranger.enter(host, transport, clock, profile, task)
            check.assertNotEqual(stranger.rid, guest.rid)
            check.assertEqual(original_receipt is not None, received)
            reconcile(guest, stranger, previous, host, box, delivery, original_receipt, expire)
            check.assertEqual(sent, [("submit_delivery", "0.4.0")])
            check.assertEqual(Delivery.objects.filter(event_id=event).count(), int(received))
            continue
        guest.local.pause()
        host.availability(guest.session, remaining_minutes=0)
        initial = guest.info
        pending = box.path.read_bytes()
        args = update_pending(directory, guest, host, transport, uid)
        check.assertEqual(box.pending(**owner), [uid])
        check.assertFalse(guest.allowed("get_outcome"))
        now += elapsed
        check.assertNotIn(sid, host.service.offers)
        guest.action("get_outcome", delivery_id=uid, expected="permission_denied")
        with check.assertRaises(PermissionError):
            retry()
        guest.local.resume(authorized=True)
        check.assertTrue(guest.allowed("get_outcome"))
        check.assertFalse(guest.allowed("submit_delivery"))
        with check.assertRaises(PermissionDenied):
            host.availability(guest.session, remaining_minutes=60)
        # El anfitrión también debe acotar a un cliente que aprueba todo.
        admission = host.service.admissions[sid]
        check.assertLessEqual(admission.work_until, now)
        check.assertLess(now, admission.expires_at)
        host.service.admissions[sid] = replace(admission, authorize=lambda *a, **kw: True)
        with check.assertRaises(PermissionDenied):
            host.availability(guest.session, remaining_minutes=60)
        with check.assertRaises(PermissionDenied):
            host.availability(guest.session, remaining_minutes=1)
        check.assertNotIn(sid, host.service.offers)
        host.service.admissions[sid] = admission
        guest.action("explore", scope="recommended", expected="permission_denied")
        guest.call("submit_delivery", delivery, expected="permission_denied")
        counts = dict(confirmed=0, source="environment", pending=0)
        guest.action("close_session", tokens=counts, expected="pending_deliveries")
        with check.assertRaisesRegex(OSError, "respuesta completa"):
            retry()
        before_rollback = [("submit_delivery", "0.4.0"), ("get_outcome", "0.5.0")]
        check.assertEqual(sent, before_rollback)
        check.assertEqual(box.path.read_bytes(), pending)
        if not received:
            # El catálogo ya no sirve. El respaldo conserva sus recursos firmados.
            ensayo.publish(directory, {URL: b"Manual sin catalogo"})
        if damage:
            blocked_rollback(guest, args, initial, damage, uid)
        else:
            guest.info = instalar.install(*args, failed_package=guest.info["package_sha256"],
                                          supported=host.service.supported)
            check.assertEqual(guest.info, initial | {"recovered": True})
        reopened = Outbox(box.path)
        check.assertEqual(reopened.pending(**owner), [uid])
        check.assertEqual(reopened.reference(**owner, delivery_id=uid), ref)
        check.assertEqual(reopened.path.read_bytes(), pending)
        check.assertEqual(host.service.pending_store.outstanding(event, ref.scope, sid), (uid,))
        check.assertEqual(Delivery.objects.filter(event_id=event).count(), int(received))
        check.assertEqual(sent, before_rollback)
        if damage:
            check.assertEqual(str(Delivery.objects.get(event_id=event).pk), original_receipt["receipt_id"])
            continue
        if received:
            receipt = retry()
            check.assertEqual(receipt, {k: v for k, v in original_receipt.items() if k != "tracking_url"})
            check.assertEqual(box.pending(**owner), [])
            guest.acknowledge(box, ref)
            closed = guest.action("close_session", tokens=counts)
            check.assertEqual(closed["summary"]["access"], "read_only")
            guest.local.finish()
            check.assertEqual(client().get(guest.link).status_code, 200)
        else:
            with check.assertRaises(PermissionError):
                retry()
            check.assertEqual(box.pending(**owner), [uid])
            check.assertEqual(host.service.pending_store.outstanding(event, ref.scope, sid), (uid,))
            now = 7200
            with check.assertRaises(PermissionDenied):
                host.expect(guest.session, replace(ref, delivery_id="fuera-de-plazo"))
            guest.action("get_outcome", delivery_id=uid, expected="permission_denied")
            guest.action("close_session", tokens=counts, expected="permission_denied")
        check.assertEqual(sent, before_rollback + [("get_outcome", "0.4.0")])
        check.assertNotIn(sid, host.service.offers)
        check.assertEqual(Delivery.objects.filter(event_id=event).count(), int(received))
    check_outboxes(directory, len(scenarios))
    print("Otra sesión · 2 recibos recuperados · 2 pendientes · sin reenvíos")
    print("Margen de cierre · 2 recibos recuperados · 2 pendientes · sin reenvíos")
    print("Reversión bloqueada · 2 pendientes intactos · sin reenvíos")


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    setup(folder)
    if sys.argv[2:] == ["--proyectos"]:
        project_recovery(folder)
    elif sys.argv[2:] == ["--pausa-local"]:
        local_pause(folder)
    else:
        exercise(folder)
