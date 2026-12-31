"""Seleccionar un paso local y aplicar decisiones acreditadas sin invocar modelos."""

from dataclasses import dataclass
from hashlib import sha256
import json

from kit.nucleo.propuestas import validate_proposal
from .criterios import validate_atomicity


@dataclass(frozen=True)
class Decision:
    step: str
    reason: str
    cut: int
    request_id: str
    digest: str = ""
    dissent: tuple[str, ...] = ()
    previous: str = ""

    def receipt(self):
        """Referencia interna del paso. Solo el integrador puede confirmar que se aplicó."""
        if self.step in ("wait", "retry"):
            return {}
        return {self.request_id: dict(cut=self.cut, digest=self.digest, step=self.step)}


def read_round(project_id, event_id, *, user):
    """Leer solo datos acreditados. Los originales privados permanecen ocultos."""
    from servidor.agentes import ejecucion, planificacion
    from .acciones import timeline
    from .ayuda import availability
    from .rondas import public_round

    state = ejecucion.status(project_id, event_id, user=user)
    cut = state["cut"]
    if (state["status"] in ("debate", "awaiting_reveal")
            and not availability(project_id, until=cut)[state["question_id"]]["ready"]):
        state["status"] = "waiting_inputs"
    rows = timeline(project_id, event_id=event_id, until=cut)
    return dict(state=state, verified=planificacion.receipts_match(rows),
                debate=public_round(project_id, event_id, until=cut, with_milestones=True))


def _text(value):
    return type(value) is str and bool(value.strip()) and "\0" not in value


def _texts(values):
    return type(values) is list and bool(values) and all(map(_text, values))


def _originals(debate, cut):
    """Validar O07 con el contrato del kit, sin atribuir una actividad a una hija."""
    originals = {}
    actors = set()
    opening = debate.get("opening")
    if type(opening) is not dict or type(opening.get("sequence")) is not int or not 0 < opening["sequence"] <= cut:
        raise ValueError("Falta la apertura conjunta de la ronda.")
    proposals = debate.get("proposals")
    if type(proposals) is not list or len(proposals) < 2:
        raise ValueError("Faltan dos originales independientes.")
    for item in proposals:
        if type(item) is not dict:
            raise ValueError("Original incompleto.")
        actor, seq = item.get("actor"), item.get("sequence")
        if (not _text(actor) or actor in actors or type(seq) is not int
                or not 0 < seq < opening["sequence"] or seq in originals):
            raise ValueError("Cada original requiere una identidad y una secuencia propias.")
        originals[seq] = validate_proposal(item.get("proposal"))
        actors.add(actor)
    return originals


def _reviewed(debate, originals, cut):
    comments = debate.get("comments")
    if type(comments) is not list:
        raise ValueError("Falta el historial de la crítica.")
    last = debate["opening"]["sequence"]
    for comment in comments:
        if (type(comment) is not dict or type(comment.get("sequence")) is not int
                or not last < comment["sequence"] <= cut or not _text(comment.get("actor"))
                or type(comment.get("target")) is not int or comment["target"] not in originals
                or comment.get("action") not in ("refutar", "corregir", "ampliar")
                or not _text(comment.get("reason")) or not _text(comment.get("evidence"))):
            raise ValueError("Se requiere una crítica del original con motivo y evidencia.")
        last = comment["sequence"]
    return bool(comments)


def _decision_step(data, originals, comments):
    """Comprobar el acuerdo propuesto. La última validación corresponde a estructura.decide."""
    if (type(data) is not dict or type(data.get("selected")) is not int
            or data["selected"] not in originals or not _text(data.get("scope"))
            or not _text(data.get("reason")) or type(data.get("dissent")) is not list
            or not all(map(_text, data["dissent"])) or not _texts(data.get("closure_criteria"))):
        raise ValueError("Faltan selección, alcance, motivo, disensos o criterios de cierre.")
    if data.keys() - {"selected", "reason", "dissent", "scope", "closure_criteria", "children",
                      "assessment", "assessment_reasons"}:
        raise ValueError("Campos inesperados en la decisión.")
    for comment in comments:
        if comment["action"] != "refutar":
            continue
        status = comment.get("objection_status")
        if isinstance(status, dict) and status.get("state") in ("resuelta", "descartada"):
            continue
        if not data["dissent"]:
            raise ValueError("Registra el disenso de las refutaciones abiertas antes de decidir.")
    if "children" in data:
        children = data["children"]
        if (type(children) is not list or len(children) < 2
                or "assessment" in data or "assessment_reasons" in data):
            raise ValueError("La división necesita al menos dos hijas y su propia justificación.")
        branches = originals[data["selected"]].get("branches", [])
        taken = set()
        required = {"scope", "general_objective", "specific_objectives", "assumptions", "closure_criteria"}
        for child in children:
            if (type(child) is not dict or child.keys() - required not in ({"branch_index"}, {"text", "contribution"})
                    or not _text(child.get("scope")) or not _text(child.get("general_objective"))
                    or not _texts(child.get("specific_objectives"))
                    or type(child.get("assumptions")) is not list or not all(map(_text, child["assumptions"]))
                    or not _texts(child.get("closure_criteria"))):
                raise ValueError("Cada hija necesita criterios y recibe su identidad al publicarse.")
            if "branch_index" in child:
                index = child["branch_index"]
                if type(index) is not int or not 0 <= index < len(branches) or index in taken:
                    raise ValueError("La rama debe proceder una sola vez del original elegido.")
                taken.add(index)
            elif not _text(child.get("text")) or not _text(child.get("contribution")):
                raise ValueError("Explica la pregunta y el aporte de cada hija.")
        return "split"
    checks, reasons = validate_atomicity(data.get("assessment"), data.get("assessment_reasons"))
    if not reasons:
        raise ValueError("Justifica cada condición de atomicidad.")
    return "atomic" if all(checks.values()) else "reconsider"


def advance(project_id, event_id, *, reading, target_version, request_id, cut, decision=None, receipts=None):
    """Elegir un solo paso con la lectura interna de read_round y el corte del solicitante.

    Los acuses son los pasos ya aplicados de esta ejecución. El resultado no
    concede permisos, no certifica una respuesta científica ni publica tareas.
    """
    state = reading.get("state") if type(reading) is dict else None
    required = {"project_id", "event_id", "target_version", "execution_id", "origin", "inference_authorized",
                "cut", "pending_runs", "proposals", "status"}
    if (type(state) is not dict or not required <= state.keys()
            or any(type(state[k]) is not int or state[k] < 0 for k in ("cut", "pending_runs", "proposals"))):
        return Decision("wait", "Falta la lectura vigente de la ejecución.", 0, request_id)
    current = state["cut"]

    def wait(reason):
        return Decision("wait", reason, current, request_id)

    if not all(map(_text, (project_id, event_id, target_version, request_id))) or type(cut) is not int or cut < 1:
        return wait("Faltan la versión, el identificador del intento o el corte.")
    if (project_id, event_id, target_version) != (state["project_id"], state["event_id"], state["target_version"]):
        return wait("El permiso no corresponde al proyecto, la pregunta o su versión.")
    origin = state["origin"]
    if (not _text(state["execution_id"]) or type(origin) is not dict
            or origin.get("kind") not in ("administrator", "division") or state["inference_authorized"] is not False):
        return wait("Falta el permiso explícito de ejecución local para esta versión.")
    try:
        content = [project_id, event_id, target_version, state["execution_id"], request_id, cut, decision]
        digest = sha256(json.dumps(content, sort_keys=True, allow_nan=False).encode()).hexdigest()
    except (TypeError, ValueError):
        return wait("La decisión debe contener datos JSON válidos.")
    prior = (receipts or {}).get(request_id)
    if prior is not None:
        if prior.get("digest") != digest or prior.get("cut") != cut or cut > current:
            return wait("El intento ya identifica otro contenido o corte.")
        return Decision("retry", "Paso ya registrado.", cut, request_id, digest, previous=prior["step"])
    if cut != current:
        return wait("La ronda cambió. Vuelve a leer el corte vigente.")
    if state["pending_runs"]:
        return wait("Hay una llamada pendiente de conciliación. Se conserva su reserva.")
    if reading.get("verified") is not True:
        return wait("Falta acreditar un original con su reserva y su acuse.")
    phase = state["status"]
    if phase == "open" and state["proposals"] < 2 and decision is None:
        return Decision("kit_proposals", "Faltan originales independientes.", cut, request_id, digest)
    if phase == "awaiting_reveal" and state["proposals"] >= 2 and decision is None:
        return Decision("reveal", "Abrir conjuntamente los originales acreditados.", cut, request_id, digest)
    if phase != "debate":
        reasons = {
            "paused": "El proyecto está en pausa.",
            "waiting_inputs": "Faltan datos o dependencias de esta rama.",
            "token_limit": "Los tokens disponibles no cubren el encargo y su margen.",
            "fund_not_configured": "Falta conectar el fondo de los fundadores.",
            "cap_not_guaranteed": "El fondo no puede garantizar el límite de gasto.",
            "atomic": "La pregunta ya tiene una decisión de atomicidad.",
            "split": "La pregunta ya se dividió. Consulta el permiso de cada hija.",
            "reconsider": "Revisa los criterios y motivos pendientes de esta rama.",
        }
        return wait(reasons.get(phase, f"La rama no admite este paso en su estado actual ({phase})."))
    debate = reading.get("debate")
    if type(debate) is not dict or debate.get("decision") is not None:
        return wait("Falta un debate abierto sin decisión previa.")
    try:
        originals = _originals(debate, cut)
        if len(originals) != state["proposals"]:
            return wait("El debate no contiene todos los originales acreditados.")
        if not _reviewed(debate, originals, cut):
            if decision is not None:
                return wait("Se requiere una crítica fundamentada antes de decidir.")
            return Decision("discuss", "Falta contrastar los originales.", cut, request_id, digest)
        if decision is None:
            return Decision("decide", "Falta una decisión motivada.", cut, request_id, digest)
        step = _decision_step(decision, originals, debate["comments"])
    except ValueError as exc:
        return wait(str(exc))
    return Decision(step, decision["reason"], cut, request_id, digest, tuple(decision["dissent"]))


def _branches(project_id, row, state, user):
    """Una rama compartida conserva la autoridad de su primera división."""
    from servidor.agentes import ejecucion
    from servidor.agentes.contrato import Rejected

    grants, pending = [], []
    for child in row.data["children"]:
        event = child["event_id"]
        ref = dict(question_id=child["question_id"], event_id=event)
        reused = child.get("reused", False)
        if reused:
            result = ejecucion.status(project_id, event, user=user)
        elif not state["allow_children"]:
            result = dict(status="authorization_required")
        else:
            try:
                result = ejecucion.delegate(project_id, event, parent_event_id=row.event_id)
            except Rejected as exc:
                if exc.error["code"] != "depth_limit":
                    raise
                result = dict(status="depth_limit")
        if result.get("execution_id"):
            grants.append(dict(ref, reused=reused, execution_id=result["execution_id"], origin=result["origin"]))
        else:
            pending.append(dict(ref, reused=reused, reason=result["status"]))
    return grants, pending


def prior_action(rows, actor, action, data):
    """Conservar la huella de las intervenciones del panel, incluidas las anteriores al motor."""
    from servidor.agentes.contrato import Rejected

    digest = sha256(json.dumps([action, data], sort_keys=True, allow_nan=False).encode()).hexdigest()
    previous = rows.filter(kind="planning.action", actor_id=actor, data__request_id=data["request_id"]).first()
    if previous and previous.data["digest"] != digest:
        raise Rejected("request_conflict")
    return digest, previous


def apply_step(project_id, event_id, *, user, request_id, cut, target_version, decision):
    """Una transacción para decidir, delegar y acusar, también al entrar sin la web."""
    from servidor.administracion.proyectos import require_administrator
    from servidor.agentes.contrato import Rejected
    from .acciones import append, editing, text, timeline
    from .estructura import decide, proposed_children

    actor = require_administrator(user)
    text(request_id, "Referencia", 128)
    text(event_id, "Versión", 128)
    payload = dict(event_id=event_id, request_id=request_id, cut=cut, input=decision)
    with editing(project_id) as project:
        rows = timeline(project.pk, event_id=event_id)
        grant = rows.filter(kind="execution.start").first()
        if not grant or grant.data["target_version"] != target_version:
            raise Rejected("authorization_required")
        digest, previous = prior_action(rows, actor, "decide", payload)
        if previous:
            return previous.data["result"]
        reading = read_round(project.pk, event_id, user=user)
        step = advance(project.pk, event_id, reading=reading, target_version=target_version,
                       request_id=request_id, cut=cut, decision=decision)
        if step.step not in ("atomic", "reconsider", "split"):
            raise Rejected("decision_pending", reason=step.reason)
        fields = decision.copy()
        if step.step == "split":
            fields["children"] = proposed_children(project.pk, event_id, fields["selected"], fields["children"])
        row = decide(project.pk, event_id, actor_id=actor, reuse_equal=True, **fields)
        if row.data["decision"] != step.step:
            raise ValueError("La estructura no coincide con el paso solicitado.")
        grants, pending = _branches(project.pk, row, reading["state"], user)
        children = [dict(question_id=c["question_id"], event_id=c["event_id"]) for c in row.data["children"]]
        ack = dict(request_id=request_id, sequence=row.sequence, kind=row.kind, decision=step.step,
                   dissent=row.data["dissent"], children=children, grants=grants, pending=pending)
        append(project, event_id, kind="planning.action", actor_id=actor, reason="Acuse de la decisión local",
               data=dict(request_id=request_id, digest=digest, result=ack, execution_id=grant.pk.hex, cut=cut))
        return ack


def _lista_publica(value, *, optional=False):
    """La ficha de una ronda puede conservar el texto original en un solo campo."""
    if type(value) is str:
        if optional and not value.strip():
            return []
        value = [value]
    if optional and value == []:
        return []
    if not _texts(value):
        raise ValueError("La ficha requiere una lista de textos.")
    return value.copy()


def contexto_real(version, *, debate=None, cut, critic=None, session_budget=False):
    """Proyectar solo el contenido de la ronda. Antes de abrir no se leen originales."""
    context = dict(question=version["text"], general=version.get("general_objective", version["text"]),
                   specific=_lista_publica(version.get("specific_objectives", []), optional=True),
                   criteria=_lista_publica(version["criteria"]),
                   background=_lista_publica(version["background"], optional=True))
    if debate is None:
        return context
    originals = _originals(debate, cut)
    if ((session_budget is not True and len(originals) != 2)
            or any(p.get("schema_version") != 2 for p in originals.values())):
        raise ValueError("Se requieren dos originales O07 v2.")
    context["proposals"] = [dict(sequence=k, proposal=v) for k, v in originals.items()]
    reviewed = _reviewed(debate, originals, cut)
    if critic is not None:
        own = [p["sequence"] for p in debate["proposals"] if p["actor"] == critic]
        if reviewed or len(own) != 1:
            raise ValueError("La crítica requiere un autor de la ronda abierta.")
        context["own_sequence"] = own[0]
    else:
        if not reviewed:
            raise ValueError("Falta contrastar los originales.")
        context["comments"] = [{k: c[k] for k in ("target", "action", "reason", "evidence")}
                               for c in debate["comments"]]
    return context


def validar_aporte(phase, data, context, *, session_budget=False):
    """Validación independiente en el servidor, antes de modificar el historial."""
    if type(data) is not dict:
        raise ValueError("Se requiere un aporte estructurado.")
    if phase == "proponer":
        if type(data.get("schema_version")) is not int or data["schema_version"] != 2:
            raise ValueError("Se requiere un original O07 v2.")
        validate_proposal(data)
        return
    originals = {p["sequence"]: p["proposal"] for p in context["proposals"]}
    if (len(context["proposals"]) != len(originals) or len(originals) < 2
            or (session_budget is not True and len(originals) != 2)
            or any(type(seq) is not int or seq <= 0 for seq in originals)):
        raise ValueError("Se requieren dos originales distintos.")
    if phase == "criticar":
        own = context.get("own_sequence")
        if (data.keys() != {"target", "action", "reason", "evidence"}
                or type(own) is not int or own not in originals
                or type(data["target"]) is not int or data["target"] not in originals or data["target"] == own
                or data["action"] not in ("refutar", "corregir", "ampliar")
                or not _text(data["reason"]) or not _text(data["evidence"])):
            raise ValueError("La crítica debe justificar el contraste del otro original.")
        return
    if phase != "decidir":
        raise ValueError("Fase desconocida.")
    return _decision_step(data, originals, context["comments"])


def registrar_ayuda_real(project, turno, reservation_id, data):
    """Dejar a P12 una solicitud durable por request_id, dentro del depósito.

    La petición procede del intérprete de la fase. El historial fija la
    atribución. P12 puede recuperar el asiento sin volver a invocar al modelo.
    """
    from .acciones import append, timeline

    help_data = data.get("human_help")
    if (data.keys() != {"human_help"} or not (_text(help_data) or type(help_data) is dict and help_data)
            or turno["phase"] not in ("proponer", "criticar", "decidir")):
        raise ValueError("Solicitud de ayuda inválida.")
    json.dumps(help_data, allow_nan=False)
    event, actor = turno["event_id"], turno["agent_id"]
    fields = ("execution_id", "permission_sequence", "request_id", "run_id", "phase",
              "question_id", "target_version", "cut")
    record = {k: turno[k] for k in fields}
    record.update(reservation_id=reservation_id, human_help=help_data)
    matches = list(timeline(project.pk).filter(
        kind="real.human_help", data__request_id=turno["request_id"])[:2])
    if matches:
        previous = matches[0]
        if (len(matches) != 1 or previous.event_id != event
                or previous.actor_id != actor or previous.data != record):
            raise ValueError("La solicitud de ayuda ya tiene otro contenido.")
        return previous
    return append(project, event, kind="real.human_help", actor_id=actor,
                  reason="Solicitud de ayuda humana durante la deliberación.", data=record)


def _hijas_decision(row):
    return [dict(event_id=c["event_id"], question_id=c["question_id"]) for c in row.data.get("children", [])]


def comprobar_acuse_decision(row, result, *, cut):
    """El acuse identifica la fila de la decisión y las versiones de sus hijas.

    El formato depende del corte del acuse, nunca de los campos que falten.
    El acuse breve, fijado al corte de la propia fila, remite a ella y puede
    omitir hijas y disensos. Si los declara, deben coincidir con la fila.
    El acuse de la deliberación, anterior a la fila, los copia siempre.
    """
    data = row.data
    if type(cut) is not int or type(row.sequence) is not int or not 0 < cut <= row.sequence:
        raise PermissionError("Corte de decisión inválido.")
    full = cut < row.sequence
    expected = dict(sequence=row.sequence, kind=row.kind, decision=data["decision"],
                    children=_hijas_decision(row), dissent=data.get("dissent"))
    if (type(result) is not dict or type(result.get("sequence")) is not int
            or any(result.get(k) != expected[k] for k in ("sequence", "kind", "decision"))
            or any((full or k in result) and result.get(k) != expected[k] for k in ("children", "dissent"))):
        raise PermissionError("El acuse no acredita la decisión de la rama.")


def registrar_debate(project, turno, reservation_id, context, data, *, session_budget=False):
    """Con el proyecto bloqueado, registrar un único aporte y su atribución.

    Las hijas se consultan después en P04. Nunca se delega un permiso del
    piloto ni se crea una plaza de original para comentar o decidir.
    """
    from . import rondas
    from .acciones import append, timeline
    from .estructura import decide, proposed_children

    event, actor = turno["event_id"], turno["agent_id"]
    phase, uid = turno["phase"], turno["request_id"]
    rows = timeline(project.pk, event_id=event)
    payload = dict(event_id=event, request_id=uid, cut=turno["cut"], input=data)
    digest, previous = prior_action(rows, actor, phase, payload)
    if previous or phase not in ("criticar", "decidir"):
        raise ValueError("El paso ya tiene un acuse o la fase no es válida.")
    step = validar_aporte(phase, data, context, session_budget=session_budget)
    if phase == "criticar":
        rondas.discuss(project.pk, event, actor_id=actor, target=data["target"], action=data["action"],
                       comment=data["reason"], evidence=data["evidence"])
        debate = rondas.public_round(project.pk, event, until=rows.last().sequence, with_milestones=True)
        comment, = debate["comments"]
        if comment["actor"] != actor or any(comment[k] != v for k, v in data.items()):
            raise ValueError("El comentario no coincide con la crítica acreditada.")
        row = rows.get(sequence=comment["sequence"], actor_id=actor)
        result = dict(sequence=row.sequence, kind=row.kind)
        state = "discussed"
    else:
        fields = data.copy()
        if step == "split":
            fields["children"] = proposed_children(project.pk, event, fields["selected"], fields["children"])
        row = decide(project.pk, event, actor_id=actor, reuse_equal=True, **fields)
        if row.data["decision"] != step:
            raise ValueError("La decisión no coincide con la estructura.")
        result = dict(sequence=row.sequence, kind=row.kind, decision=step, dissent=row.data["dissent"],
                      children=_hijas_decision(row))
        state = step if step != "reconsider" else "waiting"
    append(project, event, kind="planning.action", actor_id=actor, reason="Acuse de deliberación",
           data=dict(request_id=uid, digest=digest, result=dict(result, request_id=uid),
                     execution_id=turno["execution_id"], cut=turno["cut"], phase=phase,
                     run_id=turno["run_id"], reservation_id=reservation_id,
                     permission_sequence=turno["permission_sequence"]))
    return state
