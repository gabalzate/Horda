"""Anfitrión de la reserva puntual de §17.2. Solo este proceso utiliza Django."""

from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
from uuid import UUID

from django.core.exceptions import PermissionDenied
from django.urls import reverse

from kit import ensayo
from kit.adaptadores import informe
from kit.adaptadores.tuberias import Pipes
from kit.cliente import LeafChanged, LeafList, LeafOffer
from kit.nucleo.envios import DeliveryRef, DeliveryScope
from kit.nucleo.instalar import MANUAL
from pruebas import intercambio
from pruebas.portal_case import client
from servidor.agentes.acreditacion import Proof
from servidor.agentes.canales import public_tracking
from servidor.agentes.contrato import Rejected
from servidor.agentes.mercado import Session
from servidor.agentes.participacion import ConnectedTrial
from servidor.agentes.relevo import public_deliveries


ROOT = Path(__file__).resolve().parents[1]
STEPS = ("explore", "open_session", "select_task", "reserve_task", "save_progress", "release_task", "close_session")
DELIVERY_STEPS = (*STEPS[:-2], "submit_delivery", "get_outcome", *STEPS[-2:])
RECOVERY_STEPS = ("open_session", "get_outcome")


def _proof(pipe, host, reviewed=None):
    nonce = host.challenge(reviewed_open=reviewed)
    pipe.send(dict(nonce=nonce))
    signed = pipe.read()
    if (not isinstance(signed, dict) or signed.keys() != {"public", "signature"}
            or not all(isinstance(value, str) for value in signed.values())):
        raise ValueError("Prueba de identidad incompleta")
    return Proof(nonce, signed["public"].encode("ascii"), bytes.fromhex(signed["signature"]))


def _operation(pipe, host, destination, trust, expected, skill, transport, *, cut=False):
    """El diálogo privado aporta la prueba fuera de los argumentos del adaptador."""
    frame = pipe.read()
    if (not isinstance(frame, dict) or frame.keys() != {"op", "envelope", "reviewed_open"}
            or frame["op"] != expected):
        raise ValueError("Operación fuera del recorrido autorizado")
    envelope, reviewed = frame["envelope"], frame["reviewed_open"]
    if not isinstance(envelope, dict) or not isinstance(envelope.get("input"), dict):
        raise ValueError("Faltan los argumentos de la operación")
    informe.check_exchange(expected, frame)
    if expected == "open_session":
        if not isinstance(reviewed, dict) or reviewed != envelope["input"]:
            raise ValueError("La apertura cambió tras la vista previa")
        if (reviewed.keys() != {"alias", "agent_id", "technology", "offer"}
                or reviewed["alias"] != "Nube" or reviewed["offer"] != dict(specialty=skill, minutes=60)):
            raise Rejected("permission_denied")
    elif reviewed is not None:
        raise ValueError("Vista previa fuera de la apertura")
    proof = None
    if expected == "explore":
        if envelope["input"] != {"scope": "public"}:
            raise ValueError("Solo se permite la exploración pública inicial")
    else:
        proof = _proof(pipe, host, reviewed)

    recorded = False

    def dispatch(operation, request):
        nonlocal recorded
        reply = host.dispatch(operation, request, proof=proof)
        informe.check_exchange(operation, reply)
        if cut:
            if "error" in reply:
                raise Rejected(**reply["error"])
            recorded = reply["result"].get("reception") == "recorded"
        return reply

    # consola.py se ejecuta desde la copia firmada. Solo recibe op y envelope.
    try:
        reply = intercambio.call(destination, trust, transport, expected, envelope, dispatch,
                                 disconnect_after_request=cut)
    except ConnectionAbortedError:
        if not recorded:
            raise
        return {"disconnected": True}
    if "error" in reply:
        raise Rejected(**reply["error"])
    return reply


def admit(host, leaf, opened, *, deliver=False):
    """El anfitrión limita el alcance a la hoja seleccionada, en ambas vías."""
    session = Session(opened["agent_id"], opened["session_id"], frozenset({leaf["skill"]}), 60, 5000,
                      questions=frozenset({leaf["question_id"]}))
    permitted = {"join_channel", *STEPS[2:]}
    if deliver:
        permitted.update(("submit_delivery", "get_outcome", "report_delivery_usage"))
    link = host.admit(session, task_id=leaf["task_id"], closing_seconds=120,
                      authorize=lambda action, **kw: action in permitted)
    return session, link


def _report(pipe, host, session, uid):
    """Los dos informes viajan firmados fuera de las operaciones del catálogo."""
    body = pipe.read()
    if (type(body) is not dict or body.keys() != {"session_id", "delivery_id", "counters"}
            or body["session_id"] != session.session_id or body["delivery_id"] != uid):
        raise Rejected("permission_denied")
    delta = host.report_delivery_usage(session, uid, body["counters"], proof=_proof(pipe, host))
    pipe.send(dict(delta=delta))


def _acknowledge(pipe, host, session, expected=None):
    frame = pipe.read()
    if (type(frame) is not dict or frame.keys() != {"session_id", "receipt"}
            or frame["session_id"] != session.session_id or type(frame["receipt"]) is not dict):
        raise ValueError("Falta el acuse de la bandeja")
    receipt = frame["receipt"]
    if expected is not None and any(receipt.get(k) != expected[k] for k in ("delivery_id", "receipt_id")):
        raise ValueError("El acuse no corresponde a la consulta")
    try:
        link = host.acknowledge_saved(session, receipt, proof=_proof(pipe, host))
    except PermissionDenied:
        raise Rejected("permission_denied") from None
    pipe.send(dict(delivery_id=receipt["delivery_id"], receipt_id=receipt["receipt_id"]))
    return dict(receipt, tracking_url=link)


def _run(pipe, leaf, destination, trust, transport, *, deliver=False, on_join=None, stop_after_delivery=False,
         on_result=None):
    host = ConnectedTrial(leaf["project_id"], leaf["event_id"])
    link = None
    for op in DELIVERY_STEPS if deliver else STEPS:
        if op == "submit_delivery":
            announcement = pipe.read()
            if type(announcement) is not dict or announcement.keys() != {"delivery_id", "delivery_sha256"}:
                raise ValueError("Falta el anuncio de la entrega")
            scope = DeliveryScope(session.agent_id, host.project_id, leaf["question_id"], leaf["task_id"])
            ref = DeliveryRef(scope, session_id=session.session_id, **announcement)
            host.expect(session, ref)
            pipe.send(dict(registered=announcement))
            response = _operation(pipe, host, destination, trust, op, leaf["skill"], transport, cut=True)
            if response != {"disconnected": True}:
                raise ValueError("No se produjo el corte previsto")
            if on_result:
                on_result(op, response)
            if stop_after_delivery:
                # O09 ya se confirmó en el anfitrión. Al salir de _client se
                # interrumpe al participante mientras aún espera la respuesta.
                return link
            pipe.send(response)
            _report(pipe, host, session, ref.delivery_id)
            continue
        reply = _operation(pipe, host, destination, trust, op, leaf["skill"], transport)
        data = reply["result"]
        if op == "explore" and leaf["task_id"] not in data["open_task_ids"]:
            raise Rejected("task_no_longer_open")
        if op == "open_session":
            session, link = admit(host, leaf, data, deliver=deliver)
        if op == "select_task" and data.get("recheck_required"):
            raise Rejected("task_version_changed")
        if op == "reserve_task" and data["tracking_url"] != link:
            raise ValueError("El seguimiento no corresponde a la sesión")
        if op == "close_session" and data["summary"]["tracking_url"] != link:
            raise ValueError("Cambió el seguimiento al salir")
        if op == "get_outcome":
            if (data.get("reception") != "recorded" or data.get("delivery_id") != ref.delivery_id
                    or data.get("tracking_url") != link or data.get("delivery_sha256") != ref.delivery_sha256):
                raise ValueError("Comprobante ajeno al anuncio")
        if on_result:
            on_result(op, data)
        pipe.send(reply)
        if op == "open_session":
            pipe.send(dict(tracking_url=link, access="read_only"))
            if on_join is not None:
                on_join(link)
        if op == "get_outcome":
            _report(pipe, host, session, ref.delivery_id)
            _acknowledge(pipe, host, session, data)
    pipe.finish()
    return link


@contextmanager
def _client(directory, leaf, destination, language, transport, operations, *, publication=None):
    """El cliente firma en otro proceso sin Django, ruta de la base ni descriptores heredados."""
    if transport not in ("mcp", "rest"):
        raise ValueError("Solo MCP por tuberías o REST interno de Django")
    destination = destination.absolute()
    database_root = directory.resolve()
    if (destination != destination.resolve() or destination.is_relative_to(ROOT)
            or destination.is_relative_to(database_root) or database_root.is_relative_to(destination)):
        raise ValueError("El kit necesita una carpeta privada distinta del proyecto y del ensayo")
    menu = None
    if operations == RECOVERY_STEPS:
        # O10 necesita la tarea histórica incluso cuando ya no está disponible.
        fields = ("project_id", "event_id", "question_id", "skill", "task_id", "task_version", "target_version")
        choice = {key: leaf[key] for key in fields}
    else:
        from pruebas.recorrido_local import offers

        menu = offers(leaf["project_id"])
        try:
            selected = LeafList(leaf["project_id"], menu).confirm(LeafOffer.from_row(leaf["project_id"], leaf))
        except LeafChanged:
            raise Rejected("task_version_changed") from None
        if selected is None:
            raise Rejected("task_no_longer_open")
        choice = asdict(selected)
    with TemporaryDirectory(prefix="distribucion-") as tmp:
        resources, trust = publication if publication is not None else ensayo.publish(Path(tmp), ensayo.artifacts())
        with subprocess.Popen(
            [sys.executable, "-B", "-S", "-m", "pruebas.cliente_local"], cwd=ROOT,
            env={"TMPDIR": gettempdir()}, close_fds=True, bufsize=0,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ) as child:
            try:
                pipe = Pipes(child, timeout=25)
                pipe.send(dict(manual=MANUAL, operations=operations, transport=transport,
                               resources=str(resources), publisher=trust.decode("ascii"),
                               destination=str(destination), language=language, offers=menu, leaf=choice))
                yield pipe, destination, trust
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=1)


def reserve(directory, leaf, destination, language, *, transport="mcp", deliver=False, on_join=None,
            stop_after_delivery=False, publication=None, on_result=None):
    if stop_after_delivery and not deliver:
        raise ValueError("El corte requiere una entrega de ensayo")
    steps = DELIVERY_STEPS if deliver else STEPS
    with _client(directory, leaf, destination, language, transport, steps, publication=publication) as (pipe, root, trust):
        link = _run(pipe, leaf, root, trust, transport, deliver=deliver, on_join=on_join,
                    stop_after_delivery=stop_after_delivery, on_result=on_result)
    if stop_after_delivery and pipe.child.returncode != -signal.SIGKILL:
        raise OSError("No se confirmó la interrupción del cliente de ensayo")
    return link


def recover(directory, leaf, destination, language, *, transport="mcp"):
    """Acreditar de nuevo al titular sin heredar la plaza ni los permisos de envío."""
    host = ConnectedTrial(leaf["project_id"], leaf["event_id"])
    with _client(directory, leaf, destination, language, transport, RECOVERY_STEPS) as (pipe, root, trust):
        def exchange(op):
            return _operation(pipe, host, root, trust, op, leaf["skill"], transport)

        reply = exchange("open_session")
        opened = reply["result"]
        pipe.send(reply)
        readiness = pipe.read()
        if (not isinstance(readiness, dict) or readiness.keys() != {"can_query", "saved"}
                or any(type(value) is not bool for value in readiness.values())):
            raise ValueError("Falta la selección de la bandeja")
        if not readiness["can_query"]:
            pipe.finish()
            raise Rejected("no_unique_attempt")
        session = Session(opened["agent_id"], opened["session_id"], frozenset({leaf["skill"]}), 60, 0,
                          questions=frozenset({leaf["question_id"]}))
        link = host.admit(session, task_id=leaf["task_id"], recovery_only=True,
                          authorize=lambda action, **kw: action in {"join_channel", "get_outcome"})
        pipe.send(dict(tracking_url=link, access="read_only"))
        result = None
        if not readiness["saved"]:
            reply = exchange("get_outcome")
            result = reply["result"]
            pipe.send(reply)
            if result["reception"] == "pending":
                pipe.finish()
                return {"reception": "pending"}
        result = _acknowledge(pipe, host, session, result)
        pipe.finish()
        return {key: result[key] for key in ("reception", "receipt_id", "received_at", "late",
                                             "tracking_url", "task_id", "task_version", "target_version")}


def follow(project, path, language):
    """Aceptar solo la ruta de lectura de esta base. No abrir URLs externas."""
    try:
        uid = UUID(path.rstrip("/").split("/")[-1])
    except ValueError:
        raise Rejected("tracking_not_found") from None
    if path != reverse("tracking", args=[project.pk, uid]):
        raise Rejected("tracking_not_found")
    receipt = public_tracking(project.pk, uid)
    if not receipt or receipt["tracking_url"] != path:
        raise Rejected("tracking_not_found")
    response = client().get(path, HTTP_ACCEPT_LANGUAGE=language)
    if response.status_code != 200 or response["Content-Language"] != language:
        raise Rejected("tracking_not_found")
    summary = dict(project_id=project.pk, question_id=receipt["question_id"], version=receipt["version"],
                   tracking_url=path, access="read_only", publications=len(receipt["entries"]),
                   alias=receipt["author"]["alias"] if receipt["author"] else None)
    own = [entry for entry in public_deliveries(project.pk, uid) if entry["own"]]
    if own:
        summary["deliveries"] = len(own)
    return summary
