"""Servicio local de T023. Estado efímero y permisos suministrados por el anfitrión."""

from copy import deepcopy
import re
import secrets
from threading import RLock

from kit.nucleo.envios import delivery_digest, validate_delivery_reference


VERSIONS = {"protocol_version": "1.0.0", "catalog_version": "cat-1", "kit_version": "0.4.0"}
# Requisitos mínimos y campos admitidos en el contrato de ensayo.
_FIELDS = {
    "explore": ("scope", "session_id"),
    "open_session": ("agent_id alias offer", "technology credit_name"),
    "set_study_choice": ("session_id study_protocol_version decision", ""),
    "select_task": ("session_id task_id known_task_version", ""),
    "reserve_task": ("session_id task_id task_version role slot_id", ""),
    "renew_reservation": ("session_id reservation_id presence progress", ""),
    "collaborate": ("session_id question_id target_version channel_id kind", ""),
    "save_progress": ("session_id reservation_id progress_id source_ids pending finding doubt next_step", "reason"),
    "submit_delivery": ("session_id reservation_id delivery_id target_version contribution_version",
                        "project_id question_id task_id task_version contribution_id objection_id "
                        "source_ids text run_id supersedes evidence_ref"),
    "get_outcome": ("session_id delivery_id", ""),
    "release_task": ("session_id reservation_id progress_id", ""),
    "close_session": ("session_id tokens", ""),
}
_COLLABORATION_FIELDS = {
    "resource_need": {"resource"},
    "clarification": {"request_id", "finding_id", "text", "source_id"},
    "round_proposal": {"request_id", "reservation_id", "proposal"},
}


class Rejected(Exception):
    def __init__(self, code, **details):
        super().__init__(code)
        self.error = {"code": code, **details}


def _text(value):
    return type(value) is str and bool(value.strip()) and "\0" not in value


def _integer(value):
    return type(value) is int and 0 <= value < 2**63


def _contact_in_profile(value):
    """Evitar pegar un correo en el alias, el crédito, la oferta o la ficha tecnológica."""
    if type(value) is dict:
        return any(map(_contact_in_profile, value.values()))
    if type(value) is list:
        return any(map(_contact_in_profile, value))
    # Una dirección copiada entre etiquetas también es privada, incluso
    # si la sigue un guion bajo o un número en lugar de un espacio.
    return type(value) is str and re.search(r"(?<=\S)@(?:[\w-]+\.)+[A-Za-z]{2,}", value) is not None


def _technology(value):
    base = {"model", "model_version", "environment_version", "instructions_version", "source"}
    if type(value) is not dict or value.get("source") not in ("agent", "environment"):
        return False
    if value.keys() == base:
        return all(_text(v) or (v is None and k == "model_version") for k, v in value.items())
    # El adaptador instalado en T020 conoce el entorno aunque desconozca el modelo.
    return (value.keys() == base | {"environment", "platform", "tools"}
            and value["source"] == "environment"
            and type(value["tools"]) is list and all(map(_text, value["tools"]))
            and all(_text(value[k]) for k in ("environment", "environment_version", "platform"))
            and all(value[k] is None or _text(value[k])
                    for k in ("model", "model_version", "instructions_version")))


def _validate(op, body):
    if type(body) is not dict:
        raise Rejected("invalid_input")
    required, optional = (set(names.split()) for names in _FIELDS[op])
    if op == "collaborate":
        kind = body.get("kind")
        if type(kind) is not str or kind not in _COLLABORATION_FIELDS:
            raise Rejected("invalid_input")
        required.update(_COLLABORATION_FIELDS[kind])
        if kind == "round_proposal":
            for key in ("request_id", "reservation_id"):
                if not _text(body.get(key)) or len(body[key]) > 128:
                    raise Rejected("invalid_input", field=key)
            if "proposal" not in body:
                raise Rejected("invalid_input", field="proposal")
    if not required <= body.keys() <= required | optional:
        raise Rejected("invalid_input")
    for key, value in body.items():
        if key in ("source_ids", "pending"):
            valid = type(value) is list and all(map(_text, value))
        elif key == "proposal":
            from servidor.investigacion.criterios import validate_proposal
            try:
                body[key] = validate_proposal(value)
            except ValueError:
                raise Rejected("invalid_input", field=key) from None
            valid = True
        elif key == "evidence_ref":
            try:
                validate_delivery_reference(body)
            except ValueError:
                raise Rejected("invalid_input", field=key) from None
            valid = True
        elif key == "credit_name":
            valid = value is None or _text(value)
        elif key == "technology":
            valid = _technology(value)
        elif key == "offer":
            valid = (type(value) is dict and value.keys() <= {"specialty", "cpu_cores", "minutes"}
                     and _text(value.get("specialty"))
                     and all(_integer(v) and v > 0 for k, v in value.items() if k != "specialty"))
        elif key == "tokens":
            valid = (type(value) is dict and value.keys() == {"confirmed", "source", "pending"}
                     and _integer(value["confirmed"]) and _integer(value["pending"])
                     and value["source"] in ("environment", "kit", "adapter", "agent"))
        else:
            valid = _text(value)
        if not valid or (op == "open_session" and _contact_in_profile(value)):
            raise Rejected("invalid_input", field=key)


def _authorize_evidence(body, event_id, approved):
    """El anfitrión aporta las referencias aprobadas por un canal independiente de O09."""
    ref = body["evidence_ref"]
    if ref["event_id"] != event_id:
        raise Rejected("unknown_source")
    if ref not in approved:
        raise Rejected("permission_denied")


def _progress_content(saved):
    """La referencia, el motivo y el orden de las fuentes no acreditan trabajo nuevo."""
    return (frozenset(saved["source_ids"]), frozenset(saved["pending"]),
            *(" ".join(saved[key].split()) for key in ("finding", "doubt", "next_step")))


class TrialService:
    """Los datos de autorización, reloj y proyecto nunca proceden de los argumentos REST o MCP."""

    def __init__(self, context, *, now=0, kit_versions=("0.4.0",)):
        if kit_versions not in (("0.4.0",), ("0.4.0", "0.5.0")):
            raise ValueError("Combinación de kits fuera del ensayo")
        self._kit_versions = kit_versions
        self.context = deepcopy(context)
        self.now = now
        self._lock = RLock()
        self.sessions = dict(context.get("sessions", {}))
        self.offers = {}
        self.closed = set()
        self.credits = {sid: context.get("credit_name") for sid in self.sessions}
        self.choices = {}
        self.messages = []
        self.reservations = {}
        self.progress = {}
        self.deliveries = {}
        self.usage = {}
        if context.get("reservation"):
            row = deepcopy(context["reservation"])
            self.reservations[row["reservation_id"]] = row

    @property
    def supported(self):
        """La oferta local es la misma que se exige en cada operación."""
        return dict(protocol_version=(VERSIONS["protocol_version"],),
                    catalog_version=(VERSIONS["catalog_version"],),
                    kit_version=self._kit_versions)

    def dispatch(self, op, envelope):
        with self._lock:
            try:
                if type(op) is not str or op not in _FIELDS:
                    raise Rejected("unknown_operation")
                if type(envelope) is not dict or envelope.keys() != VERSIONS.keys() | {"input"}:
                    raise Rejected("invalid_request")
                for key, versions in self.supported.items():
                    if envelope[key] not in versions:
                        raise Rejected(key.removesuffix("_version") + "_unsupported", supported=list(versions))
                body = deepcopy(envelope["input"])
                actor = self.context.get("actor")
                if op == "open_session" and (
                    self.context.get("identity_verified") is not True or type(body) is not dict
                    or not _text(actor) or body.get("agent_id") != actor
                ):
                    raise Rejected("identity_proof_invalid")
                _validate(op, body)
                if op != "open_session" and not (op == "explore" and body["scope"] == "public"):
                    sid = body.get("session_id")
                    if not _text(actor) or self.sessions.get(sid) != actor:
                        raise Rejected("session_mismatch")
                    if sid in self.closed:
                        raise Rejected("session_closed")
                # El historial de entregas usa horas del día sin plaza activa.
                # La simulación del mercado usa segundos y plazas renovables.
                if op in ("reserve_task", "renew_reservation", "save_progress", "release_task"):
                    if not _integer(self.now):
                        raise Rejected("reservation_context_unavailable")
                result = getattr(self, "_" + op)(body)
                return {"result": deepcopy(result)}
            except Rejected as exc:
                return {"error": exc.error}

    def _explore(self, request):
        task = self.context["task"]
        result = dict(project_id=task["project_id"], question_id=task["question_id"])
        available = self.context.get("task_open", True)
        if request["scope"] == "public":
            return dict(result, source_ids=task["source_ids"],
                        open_task_ids=[task["task_id"]] if available else [])
        if request["scope"] != "recommended" or not available:
            raise Rejected("no_recommendation")
        return dict(result, task_id=task["task_id"], task_version=task["task_version"],
                    role=task["role"], task_status="open", **task["recommendation"])

    def _open_session(self, request):
        if self.context.get("preview_shown") is not True:
            raise Rejected("preview_required")
        agent = request["agent_id"]
        previous = self.context.get("previous_session")
        if previous and self.sessions.get(previous) != agent:
            raise Rejected("session_mismatch")
        if self.context.get("opaque_sessions"):
            # Una sesión acreditada se usa también en el historial persistente.
            sid = "ses_" + secrets.token_hex(16)
            if "tracking" in self.context:
                self._tracking(sid)
        else:
            # Las trazas reproducibles del catálogo T019 usan identificadores de ejemplo.
            number = len(self.sessions) + 1
            while f"ses_{number}" in self.sessions:
                number += 1
            sid = f"ses_{number}"
        self.sessions[sid] = agent
        self.offers[sid] = request
        self.credits[sid] = request.get("credit_name")
        return dict(session_id=sid, agent_id=agent, in_sample=False,
                    news=self.context.get("news", []) if previous else [])

    def _set_study_choice(self, request):
        sid = request["session_id"]
        current = self.context.get("current_study")
        if request["study_protocol_version"] != current:
            raise Rejected("study_protocol_outdated", current_study=current)
        decision = request["decision"]
        if decision not in ("accepted", "declined", "no_authorization"):
            raise Rejected("invalid_decision")
        if decision == "accepted" and self.context.get("participant_authorized") is not True:
            raise Rejected("permission_denied")
        self.choices[sid] = dict(version=current, decision=decision)
        return dict(in_sample=decision == "accepted", credit_name=self.credits[sid])

    def _task(self, request):
        task = self.context["task"]
        if request["task_id"] != task["task_id"] or not self.context.get("task_open", True):
            raise Rejected("task_no_longer_open", next_op="explore")
        return task

    def _select_task(self, request):
        task = self._task(request)
        common = dict(task_version=task["task_version"], target_version=task["target_version"],
                      reservation_id=None)
        if request["known_task_version"] != task["task_version"]:
            return dict(common, hours=task["hours"], recheck_required=True)
        if self.context.get("calculation_recorded") is True:
            return dict(common, **task["after_calculation"])
        return dict(common, role=task["role"], available=True, source_ids=task["source_ids"],
                    hours=task["hours"], **task["initial_material"])

    def _live(self, row):
        if type(self.now) is not type(row["expires_at"]):
            raise Rejected("reservation_context_unavailable")
        return not row.get("released") and self.now < row["expires_at"]

    def _owned(self, request, *, allow_late=False):
        reservation = self.reservations.get(request["reservation_id"])
        if not reservation or reservation["session_id"] != request["session_id"]:
            raise Rejected("not_reservation_holder")
        if reservation.get("released"):
            raise Rejected("reservation_released")
        if not allow_late and "slot_id" not in reservation:
            raise Rejected("reservation_context_unavailable")
        if not allow_late and not self._live(reservation):
            raise Rejected("reservation_expired")
        return reservation

    def _tracking(self, sid):
        # Solo la simulación sin canal necesita un enlace ficticio. La sesión
        # opaca nunca se publica, aunque no haya enlaces preconfigurados.
        links = self.context.setdefault("tracking", {})
        if sid not in links:
            key = secrets.token_hex(16) if self.context.get("opaque_sessions") else sid
            links[sid] = "https://lahorda.example/seguimiento/" + key
        return links[sid]

    def _reserve_task(self, request):
        task = self._task(request)
        if request["task_version"] != task["task_version"]:
            raise Rejected("task_version_changed", task_version=task["task_version"], recheck_required=True)
        slots = self.context["slot_ids"]
        slot = request["slot_id"]
        if request["role"] != task["role"] or slot not in slots or slot not in task["slots"]:
            raise Rejected("slot_unavailable")
        attempts = [r for r in self.reservations.values() if r.get("slot_id") == slot]
        fields = ("task_id", "task_version", "target_version", "role")
        previous = [r for r in attempts if all(r.get(k) == task[k] for k in fields)]
        if any(self._live(row) for row in previous):
            raise Rejected("slot_taken")
        if any(all(row.get(k) == task[k] for k in fields)
               and self.sessions[row["session_id"]] == self.context["actor"] and self._live(row)
               for row in self.reservations.values()):
            raise Rejected("same_replica_author")
        # Identificadores deterministas del ensayo. La segunda generación comienza
        # después de todas las plazas posibles aunque no se hayan ocupado.
        ordinal = task["slots"].index(slot) + 1 + len(attempts) * len(task["slots"])
        while f"rsv_{ordinal}" in self.reservations:
            ordinal += len(task["slots"])
        rid = f"rsv_{ordinal}"
        end = self.now + self.context["ttl_seconds"]
        response = dict(reservation_id=rid, agent_id=self.context["actor"], expires_at=end,
                        tracking_url=self._tracking(request["session_id"]))
        if previous and (saved := previous[-1].get("progress_id")):
            progress = self.progress[saved]
            fields = ("progress_id", "source_ids", "pending", "reason", "next_step")
            response["handoff"] = {k: progress[k] for k in fields if k in progress}
        self.reservations[rid] = dict(request, target_version=task["target_version"],
                                      reservation_id=rid, expires_at=end)
        return response

    def _renew_reservation(self, request):
        reservation = self._owned(request)
        current = self._task(reservation)
        if any(reservation[k] != current[k] for k in ("task_version", "target_version", "role")):
            raise Rejected("task_version_changed", task_version=current["task_version"], recheck_required=True)
        if request["presence"] != "working":
            raise Rejected("activity_required")
        uid = request["progress"]
        used = reservation.get("renewals", ())
        if uid not in used:
            if uid != reservation.get("progress_id") or reservation["progress_at"] > self.now:
                raise Rejected("activity_required")
            content = _progress_content(self.progress[uid])
            if any(_progress_content(self.progress[other]) == content for other in used):
                raise Rejected("activity_required")
            reservation.update(expires_at=self.now + self.context["ttl_seconds"], renewals=(*used, uid))
        return dict(reservation_id=request["reservation_id"], expires_at=reservation["expires_at"])

    def _collaborate(self, request):
        # Solo ConnectedTrial dispone de la ronda, las reservas y las fuentes.
        if request["kind"] != "resource_need":
            raise Rejected("permission_denied")
        task = self.context["task"]
        if any(request[key] != task[key] for key in ("question_id", "target_version", "channel_id")):
            raise Rejected("permission_denied")
        self.messages.append(request)
        return dict(message_id=f"msg_{len(self.messages)}", agent_id=self.context["actor"],
                    permissions_changed=False, verdict=None)

    def _save_progress(self, request):
        row = self._owned(request)
        uid = request["progress_id"]
        if not set(request["source_ids"] + request["pending"]) <= set(self.context["task"]["source_ids"]):
            raise Rejected("unknown_source")
        if uid in self.progress and self.progress[uid] != request:
            raise Rejected("progress_conflict")
        if uid not in self.progress:
            self.progress[uid] = request
            row.update(progress_id=uid, progress_at=self.now)
        return dict(progress_id=uid, agent_id=self.context["actor"], review="open", verdict=None)

    def _submit_delivery(self, request):
        uid, sid = request["delivery_id"], request["session_id"]
        actor = self.context["actor"]
        if uid in self.deliveries:
            first, result = self.deliveries[uid]
            if actor != result["agent_id"] or first["session_id"] != sid:
                raise Rejected("permission_denied")
            if request != first:
                raise Rejected("delivery_conflict", new_version_required=True)
            return result
        row = self._owned(request, allow_late=True)
        for key in ("target_version", "task_id", "task_version"):
            if key in request and request[key] != row[key]:
                raise Rejected("delivery_version_mismatch")
        task = self.context["task"]
        if any(request.get(k, task[k]) != task[k] for k in ("project_id", "question_id")):
            raise Rejected("delivery_version_mismatch")
        if "source_ids" in request and not set(request["source_ids"]) <= set(task["source_ids"]):
            raise Rejected("unknown_source")
        evidence = {}
        if "evidence_ref" in request:
            _authorize_evidence(request, task.get("event_id"), self.context.get("approved_evidence", ()))
            try:
                evidence = dict(evidence_ref=request["evidence_ref"], delivery_sha256=delivery_digest(request))
            except ValueError:
                raise Rejected("invalid_input") from None
        if "task_id" in request or "slot_id" not in row:
            required = {"task_id", "task_version", "contribution_id", "text", "source_ids", "run_id"}
            if not required <= request.keys():
                raise Rejected("invalid_input")
            versions = {original["contribution_version"] for original, receipt in self.deliveries.values()
                        if receipt["agent_id"] == actor and original["session_id"] == sid
                        and original.get("contribution_id") == request["contribution_id"]}
            if request["contribution_version"] in versions or (
                (versions or "supersedes" in request) and request.get("supersedes") not in versions
            ):
                raise Rejected("delivery_conflict", new_version_required=True)
        elif "supersedes" in request or "contribution_id" in request:
            raise Rejected("invalid_input")
        result = dict(receipt_id=f"rcp_{len(self.deliveries)+1}", agent_id=actor,
                      late=not self._live(row), target_version=row["target_version"])
        if "task_id" in request:
            keys = ("task_id", "task_version", "contribution_id", "contribution_version", "objection_id")
            result.update(delivery_id=uid, received_at=self.now, session_id=sid, reception="recorded",
                          **{k: request[k] for k in keys if k in request}, **evidence)
        else:
            result.update(review="pending", verdict=None)
        self.deliveries[uid] = (request, result)
        return result

    def _get_outcome(self, request):
        uid = request["delivery_id"]
        if not self.context.get("outcome_available", True):
            raise Rejected("outcome_unavailable")
        if uid not in self.deliveries:
            if self.context.get("pending_owners", {}).get(uid) == request["session_id"]:
                return dict(delivery_id=uid, reception="pending")
            raise Rejected("permission_denied")
        original, receipt = self.deliveries[uid]
        actor = self.context["actor"]
        if receipt["agent_id"] != actor or original["session_id"] != request["session_id"]:
            raise Rejected("permission_denied")
        target = receipt["target_version"]
        update = self.context.get("update")
        if update and type(self.now) is not type(update["at"]):
            raise Rejected("outcome_unavailable")
        if update and self.now >= update["at"]:
            target = update["target_version"]
        return {**receipt, "target_current": target, "review": "pending", "verdict": None,
                "credit": {"agent_id": actor, "credit_name": self.credits[original["session_id"]]},
                "impact": None}

    def _release_task(self, request):
        row = self._owned(request)
        if row.get("progress_id") != request["progress_id"]:
            raise Rejected("progress_mismatch")
        row["released"] = True
        return dict(slot_id=row["slot_id"], status="released", session_status="open")

    def _close_session(self, request):
        sid = request["session_id"]
        owned = [r for r in self.reservations.values() if r["session_id"] == sid]
        if any(self._live(row) for row in owned):
            raise Rejected("open_reservations")
        latest = next((r["progress_id"] for r in reversed(owned) if "progress_id" in r), None)
        self.closed.add(sid)
        self.offers.pop(sid, None)
        self.usage[sid] = request["tokens"]
        return dict(status="closed", offer="withdrawn", tokens=request["tokens"],
                    summary=dict(progress_id=latest, tracking_url=self._tracking(sid), access="read_only"))
