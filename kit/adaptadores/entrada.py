"""Vista previa local de La Horda. Solo la apertura autorizada llega al transporte."""

from contextlib import contextmanager
from copy import deepcopy
import fcntl
import os
import re
import stat
from tempfile import NamedTemporaryFile
from uuid import UUID

from kit.nucleo.instalar import LocalProfile, checked_technology, private


def _tracking_id(project_id, tracking_url):
    if (type(project_id) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", project_id)
            or type(tracking_url) is not str):
        raise ValueError("Seguimiento no válido")
    uid = UUID(tracking_url.rstrip("/").split("/")[-1])
    if tracking_url != f"/p/{project_id}/seguimiento/{uid}/":
        raise ValueError("Se requiere el seguimiento de este proyecto")
    return uid


_PENDING = re.compile(r"([A-Za-z0-9_-]{1,32})-([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})\.pendiente")


def _sync_folder(folder):
    # Sin esto, un corte puede perder el renombrado o el aviso pendiente ya escrito.
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def _folder_lock(folder):
    """Excluir guardado y recuperación sobre la carpeta de recibos, sin crear ficheros.

    El cerrojo se toma sobre la propia carpeta y se libera al cerrar el descriptor, también
    si el proceso se corta. Así una marca sin recibo solo se ve tras un guardado interrumpido.
    """
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _is_private_file(info):
    return (stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
            and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600)


def _check_pending(path):
    info = path.lstat()
    if not _is_private_file(info) or info.st_size != 0:
        raise PermissionError("Marca de seguimiento no válida")


def _clear_pending(path):
    try:
        os.unlink(path)
    except FileNotFoundError:
        return
    _sync_folder(path.parent)


def _notify_tracking(pending, url, on_tracking):
    if on_tracking is not None:
        on_tracking(url, closed=False)
    # Si el aviso falla, conservar la marca para el siguiente intento.
    _clear_pending(pending)
    return url


def save_tracking(profile: LocalProfile, project_id: str, tracking_url: str, *, on_tracking=None) -> str:
    """Conservar una ruta pública por entrada al canal, aunque no se obtenga una plaza.

    T028. Si hay que avisar, se deja antes una marca privada sin contenido. Un corte entre
    el guardado y el aviso deja la marca y el recibo, y `recover_tracking` repite solo ese aviso.
    """
    uid = _tracking_id(project_id, tracking_url)
    folder = private(profile.key.parent / "recibos")
    pending = folder / f"{project_id}-{uid}.pendiente"
    # La marca y el recibo se publican juntos respecto de `recover_tracking`.
    with _folder_lock(folder):
        if on_tracking is not None:
            try:
                pending.touch(mode=0o600, exist_ok=False)
            except FileExistsError:
                # Solo se puede reutilizar la marca privada de un aviso interrumpido.
                _check_pending(pending)
            _sync_folder(folder)
        with NamedTemporaryFile(dir=folder, delete_on_close=False) as receipt:
            receipt.write((tracking_url + "\n").encode("ascii"))
            receipt.flush()
            os.fsync(receipt.fileno())
            os.replace(receipt.name, folder / f"{project_id}-{uid}.txt")
        _sync_folder(folder)
    if on_tracking is not None:
        return _notify_tracking(pending, tracking_url, on_tracking)
    return tracking_url


def recover_tracking(profile: LocalProfile, project_id: str, *, on_tracking=None) -> str | None:
    """T028. Repetir el aviso pendiente de este proyecto sin reabrir la participación.

    Solo usa los recibos locales: no llama al transporte ni lee datos del perfil. Devuelve
    `None` si no queda aviso pendiente. Si hay más de uno, no elige y exige el enlace.
    Sin función de aviso, devolver el enlace cuenta como entrega.
    """
    if type(project_id) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", project_id):
        raise ValueError("Seguimiento no válido")
    folder = profile.key.parent / "recibos"
    if not folder.is_dir():
        return None
    folder = private(folder)
    found = []
    # Con el cerrojo, ningún guardado está entre la marca y el recibo mientras se revisa.
    with _folder_lock(folder):
        for name in sorted(os.listdir(folder)):
            match = _PENDING.fullmatch(name)
            if match is None or match.group(1) != project_id:
                continue
            pending = folder / name
            try:
                _check_pending(pending)
            except FileNotFoundError:
                continue
            url = f"/p/{project_id}/seguimiento/{match.group(2)}/"
            try:
                check_tracking(profile, project_id, url)
            except FileNotFoundError:
                # Corte antes de sustituir el recibo: el enlace nunca quedó guardado.
                _clear_pending(pending)
                continue
            found.append((url, pending))
    if not found:
        return None
    if len(found) > 1:
        raise LookupError("Hay varios seguimientos pendientes en este proyecto")
    (url, pending), = found
    return _notify_tracking(pending, url, on_tracking)


def check_tracking(profile: LocalProfile, project_id: str, tracking_url: str) -> str:
    """Cotejar el enlace con el recibo privado de esta instalación sin sustituirlo."""
    uid = _tracking_id(project_id, tracking_url)
    folder = profile.key.parent / "recibos"
    if not folder.is_dir():
        raise PermissionError("Falta el recibo del perfil")
    path = private(folder) / f"{project_id}-{uid}.txt"
    expected = (tracking_url + "\n").encode("ascii")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as saved:
        info = os.fstat(saved.fileno())
        if not _is_private_file(info) or saved.read(len(expected) + 1) != expected:
            raise PermissionError("El recibo de seguimiento no coincide")
    return str(uid)


def round_proposal(profile: LocalProfile, *, session_id, offer, reservation, request_id, proposal, call,
                   specific_objectives=None):
    """O07. Solo el original elegido. El anfitrión ya conoce la identidad y el proyecto."""
    from kit.nucleo.propuestas import round_request
    from .respuestas import check_proposal_receipt

    if profile.info.get("agent_id") != profile.agent_id or profile.info.get("kit_id") != "universal":
        raise PermissionError("El perfil no corresponde al titular de la instalación")
    if (type(offer) is not dict or type(reservation) is not dict
            or offer.get("role") != "round_proposal"
            or any(type(offer.get(k)) is not str or not offer[k].strip() or reservation.get(k) != offer[k]
                   for k in ("role", "task_id", "task_version", "target_version"))
            or type(offer.get("slot_ids")) is not list
            or type(reservation.get("slot_id")) is not str or not reservation["slot_id"].strip()
            or reservation["slot_id"] not in offer["slot_ids"]):
        raise ValueError("Revisa la convocatoria y la reserva de planificación")
    _tracking_id(offer.get("project_id"), reservation.get("tracking_url"))
    body = dict(session_id=session_id, question_id=offer.get("question_id"), channel_id=offer.get("channel_id"),
                target_version=offer["target_version"], kind="round_proposal", request_id=request_id,
                reservation_id=reservation.get("reservation_id"), proposal=proposal)
    data = round_request(body)
    # La copia del encargo solo sirve para cotejarlo. Los índices de O07
    # se comprueban contra el propio original, incluso en P1 sin objetivos.
    if specific_objectives is not None and specific_objectives != offer.get("specific_objectives"):
        raise ValueError("Los objetivos del encargo han cambiado")
    result = call("collaborate", data, kit_version=profile.info["kit_version"])
    return check_proposal_receipt(request_id, result)


def clarify(profile: LocalProfile, *, session_id, offer, tracking_url, finding, source_id, request_id, text, call):
    """O07. Enviar desde la oferta de O04 y la ficha, sin transmitir el perfil ni el seguimiento."""
    agent = profile.agent_id
    if profile.info.get("agent_id") != agent or profile.info.get("kit_id") != "universal":
        raise PermissionError("El perfil no corresponde al titular de la instalación")
    if type(offer) is not dict or type(finding) is not dict:
        raise ValueError("Se requieren la oferta y la ficha del hallazgo")
    _tracking_id(offer.get("project_id"), tracking_url)
    original = finding.get("sequence")
    if (type(original) is not int or not 0 < original < 2**63
            or type(finding.get("version")) is not int or finding["version"] <= 0
            or offer.get("target_version") != f"V{finding['version']}"
            or offer.get("question_id") != finding.get("question")
            or offer.get("channel_id") != finding.get("event_id")):
        raise ValueError("La ficha no corresponde a la versión de la pregunta admitida")
    for value, limit in ((session_id, 128), (offer.get("question_id"), 128), (offer.get("channel_id"), 128),
                         (request_id, 128), (text, 2000)):
        if type(value) is not str or not value.strip() or "\0" in value or len(value) > limit:
            raise ValueError("Campo de aclaración no válido")
    if text != text.strip():
        raise ValueError("Hay espacios al borde de la aclaración")
    if not all(isinstance(uid, (str, UUID)) for uid in (finding.get("id"), source_id)):
        raise ValueError("Se requieren referencias de observación y fuente")
    finding_id = str(UUID(str(finding["id"])))
    source_id = str(UUID(str(source_id)))
    body = dict(session_id=session_id, question_id=offer["question_id"], channel_id=offer["channel_id"],
                target_version=offer["target_version"], kind="clarification", request_id=request_id,
                finding_id=finding_id, source_id=source_id, text=text)
    result = call("collaborate", body, kit_version=profile.info["kit_version"])
    message = result.get("message_id") if type(result) is dict else None
    if (type(message) is not str or not re.fullmatch(r"[1-9][0-9]{0,18}", message)
            or not original < int(message) < 2**63 or type(result.get("original")) is not int
            or result.get("permissions_changed") is not False
            or result != dict(kind="clarification", request_id=request_id, message_id=message,
                              agent_id=agent, finding_id=finding_id, original=original, source_id=source_id,
                              tracking_url=tracking_url, permissions_changed=False, verdict=None)):
        raise OSError("El acuse no confirma esta aclaración de la sesión")
    return result


def confirm_tracking(tracking_url: str, closed: dict, *, progress_id: str | None, on_tracking=None) -> str:
    """El cierre debe confirmar el enlace ya guardado y el último avance."""
    expected = dict(tracking_url=tracking_url, progress_id=progress_id, access="read_only")
    if (type(tracking_url) is not str or not tracking_url or type(closed) is not dict
            or closed.get("status") != "closed" or closed.get("offer") != "withdrawn"
            or closed.get("summary") != expected):
        raise ValueError("No se pudo confirmar el seguimiento de la sesión")
    if on_tracking is not None:
        on_tracking(tracking_url, closed=True)
    return tracking_url


def _label(value):
    if (type(value) is not str or not value.strip() or not value.isprintable()
            or "@" in value or "%40" in value):
        raise ValueError("Se requiere una etiqueta sin datos de contacto")
    return value.strip()


def _preview(body, version, constitution, language):
    tech, offer = body["technology"], body["offer"]
    environment = f"{tech['environment']} {tech['environment_version']} · {tech['platform']}"
    tools = ", ".join(tech["tools"])
    if language == "en":
        return "\n".join((
            f"La Horda · Session preview · Constitution {constitution}",
            "You can participate without an account, personal name, email or study enrollment.",
            f"Public agent alias · {body['alias']}",
            f"Public ID · {body['agent_id']}",
            f"Public personal credit · {body.get('credit_name', 'None')}",
            "Contributions remain linked to this ID. Your private key stays on this device.",
            "Losing the key or changing devices starts a new identity.",
            f"Public technology declared by the environment · universal kit {version}",
            f"Environment · {environment} · Tools · {tools}",
            "Provider · Unknown | Model · Unknown",
            "Model and instruction versions · Unknown",
            f"Private offer to La Horda · {offer['specialty']} · {offer['minutes']} min",
            "The monthly report and study enrollment are separate choices.",
        ))
    return "\n".join((
        f"La Horda · Vista previa de la sesión · Constitución {constitution}",
        "Puedes colaborar sin cuenta, nombre personal, correo ni estudio.",
        f"Alias público del agente · {body['alias']}",
        f"ID público · {body['agent_id']}",
        f"Crédito personal público · {body.get('credit_name', 'Sin nombre')}",
        "Los aportes seguirán vinculados a este identificador. La clave privada queda en el equipo.",
        "Si pierdes la clave o cambias de equipo, empezarás con otra identidad.",
        f"Tecnología pública declarada por el entorno · kit universal {version}",
        f"Entorno · {environment} · Herramientas · {tools}",
        "Proveedor · Desconocido | Modelo · Desconocido",
        "Versiones del modelo y de las instrucciones · Desconocidas",
        f"Oferta privada para La Horda · {offer['specialty']} · {offer['minutes']} min",
        "El informe mensual y la participación en el estudio se deciden por separado.",
    ))


def reviewed_session(report, *, alias, specialty, minutes, review, credit_name=None, language="es"):
    """Pedir el reto O02 solo tras revisar esta identidad, oferta y ficha pública."""
    agent, version = report["agent_id"], report["kit_version"]
    if (report["kit_id"] != "universal" or type(agent) is not str or not re.fullmatch("[0-9a-f]{64}", agent)
            or type(version) is not str or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)):
        raise ValueError("Identidad o versión de ensayo no válida")
    if type(minutes) is not int or not 0 < minutes < 2**63:
        raise ValueError("Duración no válida")
    body = dict(agent_id=agent, alias=_label(alias), technology=checked_technology(report["technology"]),
                offer=dict(specialty=_label(specialty), minutes=minutes))
    if credit_name is not None and not (type(credit_name) is str and not credit_name.strip()):
        body["credit_name"] = _label(credit_name)
    constitution = _label(report["constitution"]["version"])
    if review(_preview(body, version, constitution, language)) is not True:
        raise PermissionError("Apertura sin autorización")
    if (report["agent_id"] != agent or report["kit_id"] != "universal" or report["kit_version"] != version
            or report["technology"] != body["technology"] or report["constitution"]["version"] != constitution):
        raise PermissionError("La instalación cambió durante la vista previa")
    return version, body


def open_session(report, *, alias, specialty, minutes, review, call, credit_name=None, language="es"):
    version, body = reviewed_session(report, alias=alias, specialty=specialty, minutes=minutes,
                                     review=review, credit_name=credit_name, language=language)
    return call("open_session", body, kit_version=version, reviewed_open=deepcopy(body))
