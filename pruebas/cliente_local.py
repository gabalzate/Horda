"""Cliente privado del ensayo de §17.2. No recibe la base ni importa el servidor."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
import sys
from uuid import uuid4

from kit.adaptadores import entrada, informe
from kit.adaptadores.recursos import MAX_REPLY
from kit.adaptadores.tuberias import decode, encode
from kit.cliente import LeafList, LeafOffer, NoLeavesAvailable
from kit.nucleo import identidad, instalar, limites


class LostDeliveryReply(ConnectionAbortedError):
    """El anfitrión recibió O09 y simuló la pérdida de la respuesta."""


def _receive():
    line = sys.stdin.buffer.readline(MAX_REPLY + 1)
    if len(line) > MAX_REPLY or not line.endswith(b"\n"):
        raise OSError("Intercambio privado interrumpido")
    return decode(line)


def _send(frame):
    sys.stdout.buffer.write(encode(frame) + b"\n")
    sys.stdout.buffer.flush()


def _acknowledge(box, attempt, sid, sign, allowed):
    def confirm(receipt):
        body = dict(session_id=sid, receipt=receipt)
        _send(body)
        sign("acknowledge_delivery", body)
        return _receive()

    box.acknowledge(scope=attempt.scope, session_id=sid, delivery_id=attempt.delivery_id, attempt=attempt,
                    authorized=allowed, confirm=confirm)


def _tracking(identity, project_id, *, recovery=False):
    """El anfitrión comunica la ruta aparte de O02. No forma parte de los permisos."""
    notice = _receive()
    if (type(notice) is not dict or notice.keys() != {"tracking_url", "access"}
            or notice["access"] != "read_only"):
        raise ValueError("Falta el enlace público del canal")
    if recovery and notice["tracking_url"] is None:
        # En pausa O10 solo consulta la entrega original, sin otra entrada al canal.
        return None
    return entrada.save_tracking(identity, project_id, notice["tracking_url"])


def _deliver(destination, leaf, lease, opened, call, sign, allowed):
    """Ensayo con una medición ficticia y un corte en la respuesta de O09."""
    from kit.nucleo.contadores import counters
    from kit.nucleo.envios import DeliveryScope, Outbox

    sid = opened["session_id"]
    uid = uuid4().hex
    owner = dict(agent_id=opened["agent_id"], session_id=sid, delivery_id=uid)
    original = dict(session_id=sid, reservation_id=lease["reservation_id"], delivery_id=uid,
                    project_id=leaf["project_id"], question_id=leaf["question_id"],
                    task_id=lease["task_id"], task_version=lease["task_version"],
                    target_version=lease["target_version"], contribution_id=uuid4().hex,
                    contribution_version="a1", run_id=uuid4().hex, source_ids=[],
                    text="El inventario ficticio debe cotejarse con los turnos de la misma semana.")
    box = Outbox.create(instalar.private(destination / "entregas") / f"{uid}.sqlite")
    box.stage(agent_id=owner["agent_id"], delivery=original)

    def register(ref):
        announcement = dict(delivery_id=ref.delivery_id, delivery_sha256=ref.delivery_sha256)
        _send(announcement)
        if _receive() != {"registered": announcement}:
            raise ValueError("El anfitrión no confirmó el anuncio de esta entrega")

    def report(usage, expected):
        if not allowed("report_delivery_usage"):
            raise PermissionError("No hay autorización para informar del consumo")
        body = dict(session_id=sid, delivery_id=uid, counters=usage)
        _send(body)
        sign("report_delivery_usage", body)
        if _receive() != {"delta": expected}:
            raise ValueError("Incremento de consumo inesperado")

    try:
        box.deliver(**owner, authorized=allowed, dispatch=call, register=register)
    except LostDeliveryReply:
        box = Outbox(box.path)
        scope = DeliveryScope(opened["agent_id"], leaf["project_id"], leaf["question_id"], lease["task_id"])
        run = box.delivery_run(scope=scope, session_id=sid, delivery_id=uid)
    else:
        raise ValueError("Se esperaba un corte antes de recibir el comprobante")
    usage = counters(dict(run_id=run, tokens=1234, revision=1, state="measured",
                          source="environment", final=True, reason=""))
    report(usage, usage["tokens"])
    # La bandeja consulta O10 antes de considerar cualquier reenvío.
    box.deliver(**owner, authorized=allowed, dispatch=call)
    report(usage, 0)
    _acknowledge(box, box.reference(**owner), sid, sign, allowed)
    return dict(confirmed=usage["tokens"], source=usage["source"], pending=0)


def _recover(destination, leaf, identity, opened, call, sign, allowed):
    """Otra sesión solo consulta el intento de esta hoja. Nunca llama a deliver."""
    from kit.nucleo.envios import DeliveryScope, Outbox, OutcomeQuery

    agent, sid = opened["agent_id"], opened["session_id"]
    scope = DeliveryScope(agent, leaf["project_id"], leaf["question_id"], leaf["task_id"])
    boxes = (Outbox(path) for path in (destination / "entregas").glob("*.sqlite"))
    query = OutcomeQuery.find(boxes, scope=scope, session_id=sid, authorized=allowed, include_saved=True)
    # Solo se entra al canal si la elección identifica un único intento.
    if query is None:
        _send({"can_query": False, "saved": False})
        return
    with instalar.active_profile(destination, agent):
        _send({"can_query": True, "saved": query.saved})
        _tracking(identity, leaf["project_id"], recovery=True)
        if query.saved or query.recover(authorized=allowed, dispatch=call) is not None:
            _acknowledge(query.box, query.attempt, sid, sign, allowed)


def participate(config):
    """El anfitrión recibe la prueba aparte y solo pasa los argumentos al adaptador instalado."""
    leaf = config["leaf"]
    task = leaf["task_id"]
    client = instalar.TrialClient(config["manual"], resources=Path(config["resources"]),
                                  trust=config["publisher"].encode("ascii"))
    catalog = client.verified_catalog()
    operations = {row["op"]: row["result_field"] for row in catalog["operations"]}
    transport = config["transport"]
    routes = {"mcp": "lahorda_{op}", "rest": "POST /api/v1/{op}"}
    if (transport not in routes or catalog.get(transport) != routes[transport]
            or len(operations) != len(catalog["operations"])
            or not set(config["operations"]).issubset(operations)):
        raise ValueError("El manual no describe el recorrido solicitado")
    profile = instalar.select_kit(catalog, instalar.PROFILE)
    destination = Path(config["destination"])
    permitted = set(config["operations"])
    recovering = "reserve_task" not in permitted
    if recovering and permitted != {"open_session", "get_outcome"}:
        raise PermissionError("La consulta solo admite la apertura y la lectura del comprobante")
    if not recovering:
        menu = LeafList(leaf["project_id"], config["offers"])
        if not menu.leaves:
            raise NoLeavesAvailable("No hay tareas disponibles para esta instalación")
        if menu.confirm(LeafOffer(**leaf)) is None:
            raise ValueError("La elección ya no corresponde a la lista de hojas")
    if "submit_delivery" in permitted:
        permitted.add("report_delivery_usage")
    if recovering and not all((destination / name).is_file() for name in (".la-horda", ".perfiles.json")):
        raise PermissionError("La consulta requiere el perfil de la instalación original")
    identity = client.open_profile(destination)
    info = identity.info
    # La comprobación inicial del paquete usa stdio incluso al elegir REST para las operaciones.
    if (info["kit_version"] != profile["kit_version"] or info["connection"] != "mcp-stdio"
            or info["constitution"]["version"] != catalog["constitution_version"]):
        raise ValueError("La instalación no corresponde al manual")
    versions = dict(protocol_version=catalog["protocol_version"], catalog_version=catalog["catalog_version"],
                    kit_version=info["kit_version"])
    env = limites.Environment.from_profile(profile, {"one_off", "duration_limit", "token_measurement_end_only"})
    start = datetime.now(UTC)
    grant = limites.Grant(mode="one_off", selection="manual", tasks=frozenset({task}), authorized=True,
                          starts_at=start, ends_at=start + timedelta(hours=1), save_time=timedelta(minutes=2))
    local = limites.Session(grant, lambda: datetime.now(UTC))
    if not local.start(env, trigger="person").allowed:
        raise PermissionError("El kit no puede cumplir los límites del ensayo")
    local.select(task)

    def sign(op, envelope):
        nonce = _receive()["nonce"]
        payload = identidad.operation_payload(leaf["project_id"], leaf["event_id"], nonce, op, envelope)
        _send(dict(public=identity.public.decode("ascii"), signature=identity.sign(payload).hex()))

    def allowed(op):
        if op not in permitted:
            return False
        if op == "reserve_task":
            return local.permits(env, task, op, minutes=leaf["estimated_minutes"],
                                 estimated_tokens=leaf["estimated_tokens"])
        return local.permits(env, task, op)

    def call(op, body, *, kit_version=None, reviewed_open=None):
        if kit_version is not None and kit_version != info["kit_version"]:
            raise PermissionError("Cambió el kit tras la vista previa")
        if not allowed(op):
            raise PermissionError("Fin de la autorización puntual")
        envelope = dict(versions, input=body)
        informe.check_exchange(op, (envelope, reviewed_open))
        _send(dict(op=op, envelope=envelope, reviewed_open=reviewed_open))
        if op != "explore":
            sign(op, envelope)
        reply = _receive()
        if op == "submit_delivery" and reply == {"disconnected": True}:
            raise LostDeliveryReply("Se perdió la respuesta del adaptador")
        result = reply["result"]
        if operations[op] not in result:
            raise ValueError("Falta el resultado indicado en el manual")
        return result

    if not recovering:
        public = call("explore", {"scope": "public"})
        if (public["project_id"] != leaf["project_id"] or public["question_id"] != leaf["question_id"]
                or task not in public["open_task_ids"]):
            raise ValueError("La oferta dejó de estar disponible")

    def review(preview):
        # La orden explícita de ensayo autoriza solo este perfil ficticio sin crédito personal.
        return (info["agent_id"] in preview and info["constitution"]["version"] in preview
                and "Nube" in preview and leaf["skill"] in preview)

    opened = entrada.open_session(info, alias="Nube", specialty=leaf["skill"], minutes=60,
                                  language=config["language"], review=review, call=call)
    if opened["agent_id"] != identity.agent_id or opened["in_sample"] is not False:
        raise PermissionError("Apertura inesperada")
    if recovering:
        _recover(destination, leaf, identity, opened, call, sign, allowed)
        local.finish()
        return

    def action(op, **fields):
        return call(op, dict(session_id=opened["session_id"], **fields))

    link = _tracking(identity, leaf["project_id"])
    offer = action("select_task", task_id=task, known_task_version=leaf["task_version"])
    if (offer.get("recheck_required") or offer["channel_id"] != leaf["event_id"]
            or any(offer[k] != leaf[k] for k in ("project_id", "question_id", "task_id", "task_version",
                                                  "target_version", "role", "estimated_minutes", "estimated_tokens"))):
        raise ValueError("Se requiere una nueva elección")
    lease = action("reserve_task", task_id=task, task_version=offer["task_version"],
                   role=offer["role"], slot_id=offer["slot_ids"][0])
    if (lease.get("tracking_url") != link
            or any(lease[k] != offer[k] for k in ("task_id", "task_version", "target_version", "role"))):
        raise ValueError("La reserva no corresponde a la elección")
    progress = uuid4().hex
    saved = action("save_progress", reservation_id=lease["reservation_id"], progress_id=progress,
                   source_ids=[], pending=[], finding="Avance privado de la sala de ensayo",
                   doubt="Falta cotejar el horario.", next_step="Consultar el registro semanal de las salas.")
    if saved["progress_id"] != progress:
        raise ValueError("Avance sin confirmar")
    tokens = dict(confirmed=0, source="kit", pending=0)
    if "submit_delivery" in config["operations"]:
        tokens = _deliver(destination, leaf, lease, opened, call, sign, allowed)
    released = action("release_task", reservation_id=lease["reservation_id"], progress_id=progress)
    if released["status"] != "released":
        raise ValueError("Cesión sin confirmar")
    # O12 resume lo ya informado. Nunca equivale a otro cargo.
    closed = action("close_session", tokens=tokens)
    local.finish()
    entrada.confirm_tracking(link, closed, progress_id=progress)


if __name__ == "__main__":
    participate(_receive())
