"""K24. Actualizar La Horda con una entrega pendiente y perder el cliente, sin reiniciar el anfitrión."""

from datetime import UTC, datetime
import json
import os
from pathlib import Path
import signal
import sys
from unittest.mock import patch

from django.db import connection

from kit import ensayo
from kit.nucleo import instalar, limites
from kit.nucleo.avisos import Notices
from kit.nucleo.envios import Outbox
from kit.nucleo.reservas import SharedBudget
from pruebas.comprobantes_case import interrupted, visitor
from pruebas.margen_case import tariff_project
from pruebas.portal_case import check, setup
from pruebas.test_kit_update import release


TASK = "unidades"


def reserve(book, owner, local, run, tokens):
    # Limitador independiente ficticio. La consola por sí sola solo mide al terminar.
    env = limites.Environment(frozenset({"one_off", "duration_limit", "hard_token_cap"}))
    return book.reserve(**owner, task_id=TASK, session=local, env=env, run_id=run,
                        maximum=limites.Amount(tokens), expires_at=local.grant.ends_at)


def crash_after_update(server, leaf, guest, transport):
    """Detener el proceso tras la activación, mientras espera el reto de O02."""
    from pruebas import reserva_local

    with reserva_local._client(server, leaf, guest.root, "es", transport, reserva_local.RECOVERY_STEPS) as (
            pipe, root, trust):
        opening = pipe.read()
        check.assertEqual(opening["op"], "open_session")
        check.assertEqual(opening["envelope"]["kit_version"], "0.5.0")
        check.assertEqual(opening["envelope"]["input"]["agent_id"], guest.agent_id)
        current = (root / "programa/vigente").read_text().strip()
        check.assertNotEqual(current, guest.info["package_sha256"])
        check.assertEqual(current, guest.client.verify_origin()["package_sha256"])
        check.assertEqual(trust, guest.trust)
        child = pipe.child
        check.assertIsNone(child.poll())
        # El gestor del ensayo termina el proceso al salir sin responder.
    check.assertEqual(child.returncode, -signal.SIGKILL)
    check.assertTrue(child.stdin.closed and child.stdout.closed)
    return current


def pause(guest, book, owner, profile):
    """El adaptador de ensayo guarda el cursor y las preferencias junto al perfil privado."""
    env = limites.Environment.from_profile(profile, {"one_off", "duration_limit"})
    notices = Notices(TASK, cursor=40)
    check.assertEqual(notices.receive([41], session=guest.local, env=env)["applied"], [41])
    guest.local.pause()
    book.control(**owner, action="pause")
    guest.host.availability(guest.session, remaining_minutes=0)
    check.assertEqual(guest.local.check(env, TASK).reason, "paused")
    grant = guest.local.grant
    state = instalar.encode(dict(cursor=notices.cursor, paused=True, resources=["cpu"],
                                 starts_at=grant.starts_at.isoformat(), ends_at=grant.ends_at.isoformat(),
                                 save_seconds=int(grant.save_time.total_seconds())))
    with (guest.key.parent / "sesion").open("xb") as saved:
        os.fchmod(saved.fileno(), 0o600)
        saved.write(state)
    return state


def check_pause(guest, owner, path, book, state):
    root = guest.root
    session_file = guest.key.parent / "sesion"
    for folder in (root, guest.key.parent, guest.key, path.parent):
        check.assertEqual(folder.stat().st_mode & 0o777, 0o700)
    for file in (root / ".perfiles.json", guest.key / "agente.pem", session_file, book.path, path):
        check.assertEqual(file.stat().st_mode & 0o777, 0o600)
    restored = session_file.read_bytes()
    check.assertEqual(restored, state)
    profile = instalar.select_kit(guest.client.verified_catalog(), instalar.PROFILE)
    env = limites.Environment.from_profile(profile, {"one_off", "duration_limit", "gpu"})
    notices = Notices(TASK, cursor=json.loads(restored)["cursor"])
    check.assertEqual(notices.receive([42], session=guest.local, env=env)["cursor"], 41)
    check.assertNotIn(owner["session_id"], guest.host.service.offers)
    # Otra instancia desconoce la pausa en memoria. El registro debe impedir el gasto.
    other = limites.Session(guest.local.grant, book.clock)
    check.assertTrue(other.start(env, trigger="person").allowed)
    other.select(TASK)
    check.assertTrue(other.check(env, TASK).allowed)
    check.assertIn("gpu", env.checked)
    check.assertEqual(other.check(env, TASK, needs={"gpu"}).reason, "permission_denied")
    with check.assertRaises(PermissionError):
        book.control(**owner, action="resume")
    check.assertEqual(reserve(book, owner, other, "otro", 1).reason, "paused")
    return other


def check_queries(host, dispatch, ref):
    calls = [call.args for call in dispatch.call_args_list]
    check.assertEqual([(op, body["kit_version"]) for op, body in calls],
                      [("open_session", "0.5.0"), ("get_outcome", "0.5.0")] * 2)
    sessions = []
    for _, body in calls[1::2]:
        sid = body["input"]["session_id"]
        check.assertNotEqual(sid, ref.session_id)
        check.assertEqual(body["input"], dict(session_id=sid, delivery_id=ref.delivery_id))
        check.assertNotIn(sid, host.service.offers)
        admission = host.service.admissions[sid]
        check.assertEqual(admission.session.agent_id, ref.scope.agent_id)
        check.assertEqual(admission.session.tokens, 0)
        check.assertFalse(admission.authorize("submit_delivery"))
        sessions.append(sid)
    denied, recovered = sessions
    check.assertNotEqual(denied, recovered)
    return recovered


def exercise(directory):
    server = instalar.private(directory / "anfitrion")
    setup(server)
    from django.contrib.auth import get_user_model

    admin = get_user_model().objects.create_superuser(username="ensayo", password=None)
    for send, read in (("rest", "mcp"), ("mcp", "rest")):
        journey(server, instalar.private(directory / send), admin, send, read)
    connection.close()


def journey(server, directory, admin, send, read):
    from pruebas import reserva_local
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery, Task

    now = 3600

    def clock():
        return now

    project, source = tariff_project(admin, "¿Qué unidad indica la tarifa de ensayo?", TASK)
    event = project.root_id
    host = ConnectedTrial(project.pk, event, clock=clock, kit_versions=("0.4.0", "0.5.0"))
    root = directory / "cliente"
    resources, trust = ensayo.publish(directory, ensayo.artifacts())
    guest = visitor(resources, trust, root)
    profile = instalar.select_kit(guest.client.verified_catalog(), instalar.PROFILE)
    guest.enter(host, send, clock, profile, TASK, credit_name="Sede Norte")
    owner = dict(agent_id=guest.agent_id, session_id=guest.session.session_id)
    book = SharedBudget.create(root / "saldo.sqlite", limit=16000, margin=1000,
                               agents=[guest.agent_id], clock=guest.local.clock)
    check.assertTrue(reserve(book, owner, guest.local, "avance", 5000).allowed)
    guest.save("avance", str(source.pk))
    path, ref, receipt = interrupted(instalar.private(root / "entregas"), guest, 1, late=False)
    check.assertEqual(guest.trace[0][1]["kit_version"], "0.4.0")
    check.assertFalse(connection.in_atomic_block)
    check.assertEqual(Outbox(path).pending(**owner), [ref.delivery_id])
    before = path.read_bytes()

    state = pause(guest, book, owner, profile)
    balance = book.balance()
    check.assertEqual((balance["limit"], balance["margin"], balance["reserved"], balance["available"]),
                      (16000, 1000, 5000, 10000))
    candidate = release("0.5.0")
    foreign, _ = ensayo.publish(instalar.private(directory / "otro-editor"), candidate)
    with check.assertRaisesRegex(ValueError, "firma"):
        instalar.open_profile(foreign, instalar.MANUAL, trust, root, expected_agent_id=guest.agent_id)
    check.assertEqual((root / "programa/vigente").read_text().strip(), guest.info["package_sha256"])
    check.assertEqual(path.read_bytes(), before)

    published = ensayo.publish(directory, candidate)
    check.assertEqual(published, (resources, trust))
    leaf = dict(guest.selection, event_id=event, skill="cost")
    # El lanzador suele crear un editor y un anfitrión por invocación. Mantener
    # ambos durante la transición sin sustituir la verificación ni el transporte.
    with (patch.object(ensayo, "publish", return_value=published),
          patch.object(reserva_local, "ConnectedTrial", return_value=host),
          patch.object(host, "dispatch", wraps=host.dispatch) as dispatch):
        digest = crash_after_update(server, leaf, guest, read)
        dispatch.assert_not_called()
        check.assertEqual(path.read_bytes(), before)
        book = SharedBudget(book.path, clock=lambda: datetime.fromtimestamp(now, UTC))
        other = check_pause(guest, owner, path, book, state)
        check.assertEqual(book.balance(), balance)
        with check.assertRaises(PermissionError):
            Outbox(path).deliver(**owner, delivery_id=ref.delivery_id, authorized=guest.allowed, dispatch=check.fail)

        # Otra admisión no sustituye a la original mientras aún esté vigente.
        now = guest.local.grant.ends_at.timestamp() - 1
        with check.assertRaises(Rejected) as denied:
            reserva_local.recover(server, leaf, root, "es", transport=read)
        check.assertEqual(denied.exception.error["code"], "permission_denied")
        check.assertEqual(path.read_bytes(), before)
        store = host.service.pending_store
        check.assertEqual(store.outstanding(event, ref.scope, ref.session_id), (ref.delivery_id,))
        now += 1
        result = reserva_local.recover(server, leaf, root, "es", transport=read)
        sid = check_queries(host, dispatch, ref)

    box = Outbox(path)
    check.assertEqual(box.pending(**owner), [])
    check.assertEqual(box.reference(**owner, delivery_id=ref.delivery_id), ref)
    check.assertEqual(box.awaiting_ack(scope=ref.scope, session_id=sid, authorized=lambda op: op == "get_outcome"), [])
    cached = box.deliver(**owner, delivery_id=ref.delivery_id, authorized=check.fail, dispatch=check.fail)
    check.assertEqual(dict(cached, tracking_url=result["tracking_url"]), receipt)
    fields = ("reception", "receipt_id", "received_at", "late", "tracking_url",
              "task_id", "task_version", "target_version")
    check.assertEqual(result, {key: receipt[key] for key in fields})
    check.assertEqual(host.public_credit(ref.delivery_id)["credit_name"], "Sede Norte")
    binding = store.lookup(event, ref.scope, ref.delivery_id)
    check.assertEqual((binding.ref, binding.acknowledged_receipt_id), (ref, receipt["receipt_id"]))
    check.assertEqual(store.outstanding(event, ref.scope, ref.session_id), ())
    check.assertEqual(Delivery.objects.get(event_id=event).delivery_id, ref.delivery_id)
    check.assertEqual(str(Task.objects.get(receipt__event_id=event).receipt_id), receipt["receipt_id"])
    check.assertEqual(timeline(project.pk).filter(kind="handoff.delivery").count(), 1)
    check.assertEqual((root / "programa/vigente").read_text().strip(), digest)
    check.assertEqual((guest.key.parent / "sesion").read_bytes(), state)
    check.assertFalse(guest.allowed("get_outcome"))
    check.assertEqual(reserve(book, owner, other, "otro", 1).reason, "paused")
    check.assertEqual(book.balance(), dict(balance, reserved=0, pending=5000))


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
    print("REST y MCP · actualización con pausa · 2 comprobantes recuperados · 0 reenvíos")
