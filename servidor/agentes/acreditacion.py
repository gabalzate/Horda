"""T024. Acreditación local para el ensayo T023, con el protocolo registrado de T046.

El anfitrión aporta la prueba fuera de los argumentos REST y MCP. La identidad
firma cada operación privada. El permiso de la persona tiene un canal separado.
Un ensayo cubre una versión de pregunta, con sesiones en memoria como en T023.
"""

from copy import copy, deepcopy
from dataclasses import dataclass
import json
import secrets
import time

from kit.nucleo import identidad
from kit.nucleo.identidad import operation_payload as payload
from servidor.telemetria.models import QuestionEvent, StudyProtocol, TrialStart
from .ensayo import trial


@dataclass(frozen=True)
class Proof:
    nonce: str
    public_key: bytes
    signature: bytes


def _encode(value):
    return json.dumps(value, allow_nan=False, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


class AccreditedTrial:
    def __init__(self, project_id, event_id, *, clock=time.time):
        event = QuestionEvent.objects.get(pk=event_id, project_id=project_id)
        self.project_id = event.project_id
        self.event_id = event.pk
        self.service = trial({"project_id": event.project_id, "question_id": event.question_id,
                              "opaque_sessions": True, "tracking": {}})
        self._clock = clock
        self._pending = {}
        self._started = None
        self._initial_version = None
        self._profiles = {}
        self._history = []

    def challenge(self, *, reviewed_open=None, authorized_study=None):
        """Solo para el anfitrión de confianza, sin ruta pública.

        reviewed_open es la entrada O02 previsualizada con oferta y crédito autorizados.
        authorized_study es el par (sesión, versión) aceptado por la persona para O03.
        Se concede como máximo uno de los dos permisos para una única invocación.
        """
        if reviewed_open is not None and authorized_study is not None:
            raise ValueError("La apertura y el estudio requieren decisiones separadas")
        if authorized_study is not None:
            if (type(authorized_study) is not tuple or len(authorized_study) != 2
                    or any(type(v) is not str or not v for v in authorized_study)):
                raise ValueError("Se requiere la sesión y la versión autorizadas")
        preview = _encode(reviewed_open) if reviewed_open is not None else None
        with self.service._lock:
            if authorized_study is not None:
                sid, version = authorized_study
                if sid not in self.service.sessions or sid in self.service.closed:
                    raise ValueError("Se requiere una sesión abierta para autorizar el estudio")
                current = self._protocol()
                if current is None or current.version != version:
                    raise ValueError("La persona debe conocer la versión vigente del estudio")
            now = self._clock()
            self._pending = {k: v for k, v in self._pending.items() if now < v[0]}
            nonce = secrets.token_urlsafe(32)
            self._pending[nonce] = (now + 60, preview, authorized_study)
            return nonce

    def _prove(self, op, envelope, proof):
        if type(proof) is not Proof or type(proof.nonce) is not str:
            return None
        grant = self._pending.pop(proof.nonce, None)
        if not grant or self._clock() >= grant[0]:
            return None
        try:
            message = payload(self.project_id, self.event_id, proof.nonce, op, envelope)
        except (TypeError, ValueError, RecursionError):
            return None
        if not identidad.verify(proof.public_key, message, proof.signature):
            return None
        return identidad.fingerprint(proof.public_key), grant[1], grant[2]

    def verify_read(self, op, data, *, proof, identity):
        """Solo se admite un reto ordinario. Cada intento agota el reto presentado."""
        if op not in ("planning_assignment", "proposal_receipt", "founder_progress"):
            return False
        with self.service._lock:
            return self._prove(op, data, proof) == (identity, None, None)

    def _protocol(self):
        return StudyProtocol.objects.filter(project_id=self.project_id).order_by("revision").last()

    def _first_session(self, now, registered):
        # El reloj del estudio debe ser comparable entre procesos. La clave
        # única conserva la primera apertura también entre varias instancias.
        anchor, _ = TrialStart.objects.get_or_create(
            project_id=self.project_id,
            defaults=dict(started_at=now, preregistered=registered is not None,
                          initial_version=registered.version if registered else None),
        )
        self._started = anchor.started_at
        self._initial_version = anchor.initial_version if anchor.preregistered else None

    def _record_decision(self, actor, session_id, version, decision, now):
        self._history.append(dict(session_id=session_id, agent_id=actor, version=version,
                                  decision=decision, at=now))

    def _within_period(self, now, deadline, population):
        active = TrialStart.objects.filter(pk=self.project_id, expired=False)
        if now >= deadline:
            active.update(expired=True)
            return False
        return self._started <= now and active.exists()

    def _study(self, now):
        record = self._protocol()
        if record is None:
            return None, False
        if self._initial_version is None:
            return record.version, False
        # La enmienda puede restringir el estudio inaugural. El consentimiento
        # siempre corresponde a la versión vigente, incluso si el alcance coincide.
        initial = StudyProtocol.objects.filter(project_id=self.project_id,
                                               version=self._initial_version).first()
        if initial is None:
            return record.version, False
        original = json.loads(initial.document)
        current = json.loads(record.document)
        population = original["population"]["event_ids"]
        duration = min(original["period"]["duration_days"], current["period"]["duration_days"])
        eligible = (self.event_id in population and self.event_id in current["population"]["event_ids"]
                    and self._within_period(now, self._started + duration * 86400, population))
        return record.version, eligible

    def dispatch(self, op, envelope, *, proof=None):
        """El anfitrión vincula una prueba por llamada al mismo servicio para REST y MCP."""
        request = deepcopy(envelope)
        body = request.get("input") if type(request) is dict else None
        if op == "explore" and type(body) is dict and body.get("scope") == "public":
            return self.service.dispatch(op, request)
        with self.service._lock:
            verified = self._prove(op, request, proof)
            if not verified:
                return {"error": {"code": "identity_proof_invalid"}}
            actor, preview, consent = verified
            # Un reto reservado para una decisión no sirve de firma genérica.
            # Un rechazo se firma por sí mismo, sin reutilizar un permiso de alta.
            if preview is not None and op != "open_session":
                return {"error": {"code": "permission_denied"}}
            if consent is not None and (
                op != "set_study_choice" or type(body) is not dict or body.get("decision") != "accepted"
                or consent != (body.get("session_id"), body.get("study_protocol_version"))
            ):
                return {"error": {"code": "permission_denied"}}
            # La copia comparte solo el estado operativo y el cerrojo de T023.
            # No se cambia el actor de otra invocación, ni siquiera al fallar.
            call = copy(self.service)
            call.context = dict(self.service.context, actor=actor, identity_verified=True,
                                participant_authorized=False, preview_shown=False)
            now = self._clock()
            call.now = int(now)
            if op == "open_session" and type(body) is dict:
                if self._started is None:
                    preregistered = self._protocol()
                call.context["preview_shown"] = preview == _encode(body) and "technology" in body
                call.context["previous_session"] = next(
                    (s for s in reversed(call.sessions) if call.sessions[s] == actor), None)
            if op == "set_study_choice" and type(body) is dict:
                version, eligible = self._study(now)
                call.context["current_study"] = version
                call.context["participant_authorized"] = (
                    eligible and consent == (body.get("session_id"), version))
            reply = call.dispatch(op, request)
            if "error" in reply:
                return reply
            result = reply["result"]
            if op == "open_session":
                # En este ensayo una apertura satisfactoria inicia la primera sesión.
                if self._started is None:
                    self._first_session(now, preregistered)
                sid = result["session_id"]
                profile = dict(agent_id=actor, alias=body["alias"], kit_version=request["kit_version"],
                               technology=body["technology"])
                if body.get("credit_name") is not None:
                    profile["credit_name"] = body["credit_name"]
                self._profiles[sid] = profile
            elif op == "set_study_choice":
                self._record_decision(actor, body["session_id"], version, body["decision"], now)
                # Una nueva decisión descarta autorizaciones pendientes del mismo ámbito.
                scope = (body["session_id"], version)
                self._pending = {k: v for k, v in self._pending.items() if v[2] != scope}
            elif op == "close_session":
                # El cierre confirmado retira los permisos de estudio de esta
                # sesión, incluso los emitidos antes de un cambio de versión.
                closed = body["session_id"]
                self._pending = {k: v for k, v in self._pending.items()
                                 if v[2] is None or v[2][0] != closed}
            return reply

    def decisions(self):
        """Registro operativo privado, en orden. La ausencia de O03 no implica rechazo."""
        with self.service._lock:
            return deepcopy(self._history)

    def session_profile(self, session_id, agent_id):
        """Para el anfitrión del canal. La identidad proviene de una llamada verificada."""
        with self.service._lock:
            if (session_id not in self._profiles or session_id in self.service.closed
                    or self.service.sessions.get(session_id) != agent_id):
                raise PermissionError("Se requiere la sesión abierta del agente")
            return deepcopy(self._profiles[session_id])

    def authorized_sessions(self, version):
        """Última decisión de cada sesión para esta versión. El análisis compete a T047."""
        with self.service._lock:
            latest = {row["session_id"]: row["decision"] for row in self._history
                      if row["version"] == version}
            return {sid for sid, value in latest.items() if value == "accepted"}

    def public_credit(self, delivery_id):
        """Atribución del aporte original. La oferta y la decisión del estudio son privadas."""
        with self.service._lock:
            original, _ = self.service.deliveries[delivery_id]
            sid = original["session_id"]
            profile = deepcopy(self._profiles[sid])
            if sid in self.service.usage:
                # La cantidad pendiente sigue en el registro operativo del titular.
                usage = self.service.usage[sid]
                profile["session_usage"] = {k: usage[k] for k in ("confirmed", "source")}
            return profile
