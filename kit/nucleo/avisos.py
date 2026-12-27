"""Las notificaciones son posiciones en el flujo autorizado, nunca órdenes de ejecución."""
from contextlib import contextmanager
from dataclasses import asdict
import fcntl
from hashlib import sha256
import os

from . import instalar
from .envios import DeliveryScope
from .instalar import LocalProfile, encode, private, read_private_json, write_private_json
from .limites import Environment, Session


def _allowed(session, env, task_id):
    if type(session) is not Session or type(env) is not Environment:
        raise ValueError("Faltan la sesión y el entorno local")
    return session.check(env, task_id).allowed


def _positions(values):
    if type(values) is not list or any(type(n) is not int or not 0 < n < 2**63 for n in values):
        raise ValueError("Posiciones de aviso inválidas")


class Notices:
    """Una secuencia por tarea y destinatario. El adaptador conserva el último cursor procesado."""

    def __init__(self, task_id, *, cursor=0):
        if (type(task_id) is not str or not task_id.strip() or type(cursor) is not int
                or not 0 <= cursor < 2**63):
            raise ValueError("Se requieren una tarea y una posición inicial")
        self.task_id = task_id
        self.cursor = cursor
        self.waiting = set()

    def receive(self, received, *, session, env):
        """Agrupa novedades consecutivas sin activar sesiones ni llamar al modelo."""
        if not _allowed(session, env, self.task_id):
            return dict(cursor=self.cursor, applied=[], missing=None)
        return self._apply(received)

    @property
    def missing(self):
        return [self.cursor + 1, min(self.waiting) - 1] if self.waiting else None

    def _apply(self, received, through=None):
        _positions(received)
        if through is not None and any(n > through and n not in self.waiting for n in received):
            raise ValueError("El lote excede el tramo solicitado")
        self.waiting.update(n for n in received if n > self.cursor)
        applied = []
        while self.cursor + 1 in self.waiting:
            self.cursor += 1
            self.waiting.remove(self.cursor)
            applied.append(self.cursor)
        return dict(cursor=self.cursor, applied=applied, missing=self.missing)


def _load(path, scope):
    try:
        data = read_private_json(path)
    except FileNotFoundError:
        return Notices(scope.task_id)
    if (type(data) is not dict or data.keys() != {"scope", "cursor", "waiting"}
            or data["scope"] != asdict(scope)):
        raise ValueError("Registro de avisos ajeno o incompleto")
    stream = Notices(scope.task_id, cursor=data["cursor"])
    waiting = data["waiting"]
    _positions(waiting)
    if waiting != sorted(set(waiting)) or (waiting and waiting[0] <= stream.cursor + 1):
        raise ValueError("El tramo pendiente no corresponde al cursor")
    stream.waiting.update(waiting)
    return stream


def _received(reply, scope):
    if (type(reply) is not dict or reply.keys() != {"scope", "received"}
            or type(reply["scope"]) is not DeliveryScope or reply["scope"] != scope):
        raise ValueError("Lote de avisos ajeno o incompleto")
    return reply["received"]


def assignment_scope(profile, reference):
    """Traducir la referencia del paquete local sin conceder acceso ni mover el cursor."""
    reference = instalar.check_assignment(reference)
    if (type(profile) is not LocalProfile or type(profile.info) is not dict
            or profile.info.get("agent_id") != profile.agent_id
            or profile.info.get("package_sha256") != reference["installation"]
            or profile.info.get("kit_version") != reference["kit_version"]):
        raise PermissionError("La referencia no corresponde a la instalación del perfil")
    return DeliveryScope(profile.agent_id, reference["project_id"], reference["question_id"], reference["task_id"])


def pending_action(profile, *, scope, session, env, transports, refresh, _assignment=None, _notices=None):
    """Reunir lecturas REST y MCP del mismo ámbito antes de pedir un único resumen.

    Cada lector recibe el mismo intervalo de posiciones que en rejoin.
    El ámbito se comprueba incluso si hay huecos y no se obtendrá resumen.
    """
    if (type(transports) is not dict or not transports or not transports.keys() <= {"mcp", "rest"}
            or not all(callable(read) for read in transports.values())):
        raise ValueError("Se necesitan lectores de avisos REST o MCP")

    def fetch(scope, *, after, through):
        positions = []
        for read in transports.values():
            if not _allowed(session, env, scope.task_id):
                raise PermissionError("La sesión no permite consultar avisos")
            batch = _received(read(scope, after=after, through=through), scope)
            _positions(batch)
            positions.extend(batch)
        return dict(scope=scope, received=positions)

    result = rejoin(profile, scope=scope, session=session, env=env, fetch=fetch, refresh=refresh,
                    _assignment=_assignment, _notices=_notices)
    return dict(cursor=result["cursor"], missing=result["missing"], action=result["brief"])


def _notice_cut(path, scope, cursor, brief):
    """Comparar posiciones del flujo de avisos, independientes del corte del árbol."""
    review = brief.get("review", "open")
    if review not in ("open", "pending") or "review_pending" in brief:
        raise ValueError("Estado de revisión no válido")
    cut = dict(scope=asdict(scope), cursor=cursor, task_version=brief["task_version"],
               phase=brief["status"], review_pending=review == "pending")
    try:
        last = read_private_json(path)
    except FileNotFoundError:
        last = None
    else:
        if (type(last) is not dict or last.keys() != cut.keys() or last["scope"] != cut["scope"]
                or type(last["cursor"]) is not int or not 0 <= last["cursor"] < 2**63
                or not all(type(last[k]) is str and last[k].strip() for k in ("task_version", "phase"))
                or type(last["review_pending"]) is not bool):
            raise ValueError("Registro de corte ajeno o incompleto")
        # El resumen puede cambiar sin recibir otro evento. El llamante
        # recibe la acción actual, pero un duplicado no altera el último aviso.
        if last["cursor"] >= cursor:
            return None, []

    kinds = []
    changed = last is not None and last["task_version"] != cut["task_version"]
    if last is not None and last["phase"] != cut["phase"]:
        kinds.append("phase_changed")
    if cut["review_pending"] and (last is None or changed or not last["review_pending"]):
        kinds.append("review_pending")
    if changed:
        kinds.append("new_version")
    notices = [dict(event=sha256(encode([cut["scope"], cursor, kind])).hexdigest(),
                    kind=kind, task_id=scope.task_id, cursor=cursor, task_version=cut["task_version"],
                    phase=cut["phase"], review_pending=cut["review_pending"]) for kind in kinds]
    return cut, notices


def pending_notices(profile, *, scope, session, env, transports, refresh, _assignment=None):
    """Consultar la acción y los cambios de estado de la tarea en una sola lectura.

    El primer resumen fija la referencia y solo anuncia revisiones pendientes.
    Una sesión sin permiso de trabajo queda en reposo, sin iniciar otra.
    """
    if (type(profile) is not LocalProfile or type(scope) is not DeliveryScope
            or scope.agent_id != profile.agent_id):
        raise PermissionError("Se requiere el ámbito del titular del perfil")
    notices = []
    try:
        result = pending_action(profile, scope=scope, session=session, env=env, transports=transports,
                                refresh=refresh, _assignment=_assignment, _notices=notices)
    except PermissionError:
        if _allowed(session, env, scope.task_id):
            raise
        return dict(cursor=None, missing=None, action=None, notices=[])
    return dict(result, notices=notices)


def resume_assignment(profile, root, *, project_id, session, env, transports, refresh,
                      event_id=None, task_version=None, include_notices=False):
    """Recuperar el enlace de lectura y consultar la acción solo si la sesión lo permite."""
    if type(session) is not Session or type(env) is not Environment:
        raise ValueError("Faltan la sesión y el entorno local")
    filters = dict(project_id=project_id, event_id=event_id, task_version=task_version)
    reference = instalar.restore_assignment(root, profile, **filters)
    if reference is None:
        return None
    scope = assignment_scope(profile, reference)
    idle = dict(reference=reference, cursor=None, missing=None, action=None, current=None)
    if include_notices:
        idle["notices"] = []
    if not _allowed(session, env, scope.task_id):
        return idle

    def read_brief():
        brief = refresh()
        if isinstance(brief, dict) and any(
                field in brief and brief[field] != reference["event_id"] for field in ("event_id", "channel_id")):
            raise ValueError("El resumen no corresponde al evento")
        return brief

    try:
        read = pending_notices if include_notices else pending_action
        result = read(profile, scope=scope, session=session, env=env, transports=transports,
                      refresh=read_brief, _assignment=(root, filters, reference))
    except PermissionError:
        if _allowed(session, env, scope.task_id):
            raise
        return idle
    action = result["action"]
    current = None if action is None else action["task_version"] == reference["task_version"]
    return dict(result, reference=reference, current=current)


@contextmanager
def _confirm_destination(profile, assignment):
    if assignment is None:
        yield
        return
    root, filters, reference = assignment
    # Repetir la selección original. Fijar aquí una versión que el llamante
    # dejó abierta ocultaría una nueva elección guardada durante la lectura.
    with instalar._current_assignment(root, profile, **filters) as current:
        if current != reference:
            raise ValueError("El destino cambió durante la consulta")
        yield


def rejoin(profile: LocalProfile, *, scope: DeliveryScope, session: Session, env: Environment,
           fetch, refresh, _assignment=None, _notices=None):
    """Leer un lote del proyecto ya admitido. No abre sesión ni solicita una plaza.

    El anfitrión entrega posiciones visibles para el ámbito acreditado en
    {scope, received}, posteriores a after y hasta through inclusive. Si falta
    un tramo, la siguiente consulta pide solo ese tramo. Un lote vacío no lo
    cierra. Sin huecos, refresh consulta la versión y el compromiso vigentes
    en esa misma admisión. El resumen conserva sus restricciones de lectura.
    """
    if (type(profile) is not LocalProfile or type(scope) is not DeliveryScope
            or scope.agent_id != profile.agent_id
            or not all(type(v) is str and v.strip() and v.isprintable() and len(v) <= 128
                       for v in (scope.project_id, scope.question_id, scope.task_id))):
        raise PermissionError("Se requiere el ámbito del titular del perfil")

    def require_access():
        if not _allowed(session, env, scope.task_id):
            raise PermissionError("La sesión no permite consultar avisos")

    require_access()
    folder = private(profile.key.parent / "avisos")
    path = folder / (sha256(encode(asdict(scope))).hexdigest() + ".json")
    stream = _load(path, scope)
    before = stream.cursor, stream.waiting.copy()
    gap = stream.missing
    through = gap[1] if gap else None
    require_access()
    reply = fetch(scope, after=stream.cursor, through=through)
    require_access()
    result = stream._apply(_received(reply, scope), through)
    brief = None
    if not result["missing"]:
        require_access()
        brief = refresh()
        if (type(brief) is not dict or brief.get("task_id") != scope.task_id
                or brief.get("question_id") != scope.question_id
                or brief.get("project_id") != scope.project_id
                or brief.get("agent_id") != scope.agent_id
                or not all(type(brief.get(k)) is str and brief[k].strip() for k in ("task_version", "status"))):
            raise ValueError("El resumen no corresponde a la tarea")

    # Ninguna lectura del anfitrión retiene los cerrojos locales. Un regreso
    # concurrente obliga a consultar de nuevo desde la posición que ganó.
    fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        current = _load(path, scope)
        if (current.cursor, current.waiting) != before:
            raise ValueError("El cursor cambió durante la consulta")
        with _confirm_destination(profile, _assignment), session._lock:
            require_access()
            cut = None
            if _notices is not None and brief is not None:
                # El mismo cerrojo protege ambos archivos. Mantener el formato
                # original de avisos permite volver a una instalación anterior.
                destination = private(profile.key.parent / "novedades") / path.name
                cut, changes = _notice_cut(destination, scope, stream.cursor, brief)
                require_access()
            if (stream.cursor, stream.waiting) != before:
                write_private_json(path, dict(scope=asdict(scope), cursor=stream.cursor,
                                              waiting=sorted(stream.waiting)))
                os.fsync(fd)
            if cut is not None:
                require_access()
                directory = os.open(destination.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    write_private_json(destination, cut)
                    os.fsync(directory)
                finally:
                    os.close(directory)
                _notices.extend(changes)
    finally:
        os.close(fd)
    return dict(result, brief=brief)
