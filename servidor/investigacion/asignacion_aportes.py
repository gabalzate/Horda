"""Revisión interna de aportes. Solo el anfitrión aporta sesiones, vínculos y permisos.

La entrega inmutable registra la tarea. Su UUID identifica la plaza
y el de cada aclaración fija una versión nueva. Ninguna de estas tareas
se anuncia en el mercado general ni exige que la pregunta esté lista.
"""
from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256
import json
from time import time
from typing import TYPE_CHECKING

from django.core.exceptions import PermissionDenied
from django.db.models import Q

from servidor.administracion.estado import require_active
from servidor.integridad.independencia import Evidence, Observation, review_conflicts
from .acciones import append, editing, text, timeline
from .grafo import snapshot
from .validacion_aportes import check_mean, disputed, document_url, form_for, review_stage

if TYPE_CHECKING:
    from servidor.agentes.mercado import Session
    from .models import ResearchEvent


CALCULATION_PHASES = ("validation.inputs", "validation.calculation", "validation.contrast")


def skill_for(request):
    form = form_for(request.data)
    if not form:
        raise ValueError("No se puede identificar el formulario de la respuesta")
    return form.skill


@dataclass(frozen=True)
class Validation:
    task_id: str
    target_version: str
    question_id: str
    skill: str
    public: bool
    request_id: str | None
    response_sequence: int
    evidence_sequence: int

    @property
    def requires_private_reservation(self):
        """Toda corrección privada para agentes exige su propia reserva. Las decisiones son humanas."""
        return (not self.public and self.evidence_sequence != self.response_sequence
                and self.skill != "decision_review")


def task_for(row, request=None, clarification=None):
    """Solo referencias a registros inmutables, sin texto privado ni claves de autor."""
    evidence = clarification or row
    skill = row.data["validation_skill"]
    scope = [row.project_id, row.event_id, str(request.pk) if request else None,
             str(row.pk), row.data.get("source_id"), str(evidence.pk), skill]
    version = sha256(json.dumps(scope, separators=(",", ":")).encode()).hexdigest()
    return Validation(str(row.pk), version, row.event.question_id, skill,
                      request is None or request.data.get("public") is True,
                      row.data.get("request_id"), row.sequence, evidence.sequence)


@dataclass
class SourceVersion:
    """La entrega y sus enlaces posteriores conservan una única tarea de revisión."""
    original: "ResearchEvent"
    corrections: dict[int, "ResearchEvent"] = field(default_factory=dict)

    @property
    def task(self):
        latest = next(reversed(self.corrections.values()), None)
        return task_for(self.original, clarification=latest)


def source_versions(records):
    """Aplicar una corrección por petición y solo a la fuente y versión que la recibieron."""
    from servidor.administracion.fuentes import STATES
    from servidor.administracion.models import SourceReview

    sources = {}
    rows = records.filter(kind__in=("validation.source", "validation.document")).select_related("event")
    review_ids = {row.data["review_id"] for row in rows if row.kind == "validation.document"
                  and type(row.data.get("review_id")) is int and 0 < row.data["review_id"] < 2**63}
    reviews = SourceReview.objects.filter(pk__in=review_ids, status=STATES["unavailable"])
    requested = {review.pk: review for review in reviews.select_related("source").only(
        "registered_at", "source__event_id")}
    for row in rows:
        uid = row.data.get("source_id")
        if not isinstance(uid, str):
            continue
        if row.kind == "validation.source":
            sources.setdefault(uid, SourceVersion(row))
            continue
        source = sources.get(uid)
        review_id = row.data.get("review_id")
        review = requested.get(review_id) if type(review_id) is int else None
        document = row.data.get("document")
        if (not source or not review or str(review.source_id) != uid or row.actor_id != "visitante"
                or not row.event_id == source.original.event_id == review.source.event_id
                or row.occurred_at < review.registered_at or not document or document_url(document) != document):
            continue
        source.corrections.setdefault(review_id, row)
    return sources


def record_source(source):
    """Aporte humano espontáneo. Las respuestas con fuente tienen su propia alta."""
    with editing(source.event.project_id) as project:
        records = timeline(project.pk, event_id=source.event_id).filter(data__source_id=str(source.pk))
        previous = source_versions(records).get(str(source.pk))
        if previous:
            return previous.task
        row = append(project, source.event_id, kind="validation.source", actor_id="visitante",
                     reason="Fuente recibida para revisión independiente.",
                     data=dict(source_id=str(source.pk), validation_skill=form_for({"category": "datos"}).skill))
        return task_for(row)


def pending_tasks(project_id, *, until=None):
    """Inventario interno de versiones pendientes de dictamen, incluidas las ya asignadas."""
    return [task for task, _ in _pending(snapshot(project_id, until=until))]


def _pending(graph):
    """Conservar las opiniones de cada versión para distinguir las plazas ya utilizadas."""
    from .ayuda import requests

    current = {node["event_id"] for node in graph.nodes.values()}
    sources = source_versions(timeline(graph.project_id, until=graph.cut).filter(event_id__in=current))
    tasks = [(source.task, ()) for source in sources.values()]
    priority = set()
    for case in requests(graph.project_id, until=graph.cut).values():
        if (case["request"].event_id in current and not case["accepted"]
                and form_for(case["request"].data)):
            # Una petición motivada adelanta la versión existente. No crea
            # otra plaza ni sustituye la acreditación del anfitrión.
            priority.update(row.data["evidence_sequence"] for row in case["followups"].values()
                            if row.data["action"] == "review")
            # La entrega del anexo solicita revisión de su propia versión.
            # La intervención permanece vinculada a la versión objetada.
            priority.update(proof.sequence for proof in case["proofs"].values())
            tasks.extend((task, case["opinions"].get(seq, ())) for seq, task in case["validations"].items()
                         if seq not in case["reviews"] and (seq in case["proofs"] or not needs_person(case, seq)))
    return sorted(tasks, key=lambda pair: (pair[0].evidence_sequence not in priority, pair[0].evidence_sequence))


def occupied_reviews(graph):
    """Solo para la huella de pausa. Una opinión consume su plaza, aunque todavía falte otra."""
    latest = selections(graph.project_id, until=graph.cut)
    if not latest:
        return []
    pending = _pending(graph)
    instant = int(time())
    leases = []
    for task, opinions in pending:
        selection = latest.get(task.target_version)
        if active(selection, instant) and not spent(selection, opinions):
            leases.append((str(selection.pk), selection.data["expires_at"]))
    return sorted(leases)


@dataclass(frozen=True)
class Reviewer:
    session: "Session"
    environment: str
    evidence: Evidence
    declaration: list[str] | None
    prior_exposure: bool | None
    requester_operator: Observation | None = None
    # Clave opaca que aporta el anfitrión, nunca el formulario ni el crédito público.
    operator_id: str | None = None


@dataclass(frozen=True)
class Access:
    """Permiso de lectura preexistente del anfitrión. No se almacena en la asignación."""
    agent_id: str
    session_id: str
    environment: str
    target_version: str

    @classmethod
    def for_reviewer(cls, reviewer, task):
        return cls(reviewer.session.agent_id, reviewer.session.session_id, reviewer.environment, task.target_version)


def needs_person(case, seq):
    return review_stage(case["request"].data, case["opinions"].get(seq, [])) == "intervention"


def requested_proof(case, seq, version):
    """La intervención identifica una sola petición de prueba sobre una versión objetada."""
    if (type(seq) is not int or type(version) is not int or case["accepted"]
            or seq in case["reviews"] or seq in case["proofs"]):
        return None
    task = case["validations"].get(seq)
    intervention = case["followups"].get(seq)
    opinions = case["opinions"].get(seq, [])
    if (not task or task.public or task.evidence_sequence != version
            or not intervention or intervention.data.get("action") != "intervene"
            or not intervention.data.get("missing_evidence")
            or type(intervention.data.get("evidence_sequence")) is not int
            or intervention.data["evidence_sequence"] != version
            or not disputed(opinions) or not needs_person(case, seq)
            or opinions[-1].data.get("evidence_sequence", seq) != version
            or opinions[-1].sequence >= intervention.sequence):
        return None
    return intervention


def _check(task, row, request, reviewer, permissions):
    from servidor.agentes.mercado import Session
    from servidor.agentes.models import FounderEvent

    session = reviewer.session
    if type(session) is not Session:
        raise ValueError("Se necesita una sesión acreditada")
    text(reviewer.environment, "Entorno de revisión", 128)
    # El anfitrión comprueba vínculos sin abrir el aporte. Perder el permiso
    # o agotar la oferta no borra un conflicto en otra sesión del mismo agente.
    reasons = []
    operator = reviewer.operator_id
    if operator is not None:
        text(operator, "Operador de la sesión", 128)
        if operator.strip() != operator:
            raise ValueError("Identificador de operador ambiguo")
    if request and (request.data.get("high_impact_reason") or task.skill == "computational_review") and not operator:
        reasons.append("unknown_operator")
    if not session.delegated or not session.offers(task.question_id, task.skill) or not session.tokens:
        reasons.append("unavailable")
    if not task.public and Access.for_reviewer(reviewer, task) not in permissions:
        reasons.append("no_access")
    facts = reviewer.evidence
    if type(facts) is not Evidence or type(facts.links) is not dict:
        return [*reasons, "unconfirmed"]
    try:
        conflicts = review_conflicts(
            reviewer=session.agent_id, author=row.actor_id, requester=request.actor_id if request else None,
            requester_operator=reviewer.requester_operator, manifest_sha256=task.target_version,
            evidence=replace(facts, links=facts.links.copy()), declaration=reviewer.declaration,
            prior_exposure=reviewer.prior_exposure, registered_founder=FounderEvent.owns_identity(session.agent_id))
    except ValueError:
        return [*reasons, "unconfirmed"]
    return reasons + conflicts


def _current(project, task):
    """Reconstruir bajo bloqueo. No confiar en la visibilidad, competencia o versión recibidas."""
    from .ayuda import requests

    graph = snapshot(project.pk)
    source = None
    if task.request_id is None:
        records = timeline(project.pk, until=graph.cut)
        row = records.filter(kind="validation.source", sequence=task.response_sequence).first()
        case = None
        if row:
            uid = row.data["source_id"]
            source = source_versions(records.filter(data__source_id=uid)).get(uid)
        current = source.task if source else None
    else:
        case = requests(project.pk, until=graph.cut).get(task.request_id)
        current = case and case["validations"].get(task.response_sequence)
        row = case and case["responses"].get(task.response_sequence)
    if (not current or current != task or graph.nodes.get(task.question_id, {}).get("event_id") != row.event_id
            or case and (case["accepted"] or not form_for(case["request"].data)
                         or task.response_sequence in case["reviews"]
                         or (needs_person(case, task.response_sequence) and task.response_sequence not in case["proofs"])
                         or case["request"].event_id != row.event_id)):
        raise ValueError("La tarea ya no está abierta para esa versión.")
    return row, case, source


def selections(project_id, *, until=None):
    """Última selección de cada versión. Solo para coordinación y gestión privada."""
    rows = timeline(project_id, until=until).filter(kind="validation.selection")
    return {row.data["target_version"]: row for row in rows}


def _attempts(project_id, task):
    return timeline(project_id).filter(kind="validation.selection", data__task_id=task.task_id,
                                       data__target_version=task.target_version)


def _latest(project_id, task, now):
    last = _attempts(project_id, task).last()
    instant = int(time()) if now is None else now
    if type(instant) is not int or instant < (last.data["at"] if last else 0):
        raise ValueError("Reloj de revisión inválido")
    return last, instant


def active(selection, instant):
    return bool(selection and selection.data["expires_at"] > instant)


def spent(selection, opinions):
    return bool(selection and any(item.data["reservation_id"] == str(selection.pk) for item in opinions))


def _conflicts(attempts):
    """La exposición y la autoría son de la identidad, no de cada conexión."""
    permanent = {"self_check", "prior_exposure", "internal_review", "documented_conflict", "declared_conflict",
                 "author_operator_shared", "founder_operator_shared", "requester_operator_shared",
                 "already_reviewed", "reviewer_operator_shared"}
    exclusions = {}
    for items in attempts:
        for item in items:
            reasons = permanent.intersection(item["reasons"])
            if reasons:
                exclusions.setdefault(item["agent_id"], set()).update(reasons)
    return exclusions


def _diagnoses(denied):
    """Comparar motivos sin depender de su orden ni fusionar ofertas de un agente."""
    return sorted((item["agent_id"], sorted(set(item["reasons"]))) for item in denied)


def assign(project_id, task, *, candidates, permissions=frozenset(), now=None):
    """El anfitrión aporta las ofertas y el conjunto vigente de permisos, incluido el del titular."""
    with editing(project_id) as project:
        require_active(project.pk)
        row, case, _ = _current(project, task)
        last, instant = _latest(project.pk, task, now)
        request = case["request"] if case else None
        offers = [(candidate, _check(task, row, request, candidate, permissions)) for candidate in candidates]
        # La lista de permisos es completa. Las ofertas pueden ser parciales
        # y llegar en cualquier orden, incluso dos sesiones del mismo agente.
        keep = active(last, instant)
        if keep and not task.public:
            holder = Access(last.data["agent_id"], last.data["session_id"], last.data["environment"],
                            task.target_version)
            keep = holder in permissions and all(
                not reasons and candidate.operator_id == last.data.get("operator_id")
                for candidate, reasons in offers if Access.for_reviewer(candidate, task) == holder)
        # La aclaración renueva las pruebas exigidas, pero no la independencia
        # de quienes ya opinaron sobre esta misma respuesta.
        assessments = case["assessment_history"] if case else ()
        opinions = [item for item in assessments
                    if item.kind == "help.opinion" and item.data["response_sequence"] == row.sequence]
        exposed, exposed_operators = set(), set()
        if not task.public or task.skill == "computational_review":
            kind = "validation.contrast" if task.public else "validation.private_read"
            reveals = timeline(project.pk).filter(kind=kind, data__task_id=task.task_id)
            for actor, operator in reveals.values_list("actor_id", "data__operator_id"):
                exposed.add(actor)
                if operator:
                    exposed_operators.add(operator)
        denied, eligible = [], []
        for candidate, reasons in offers:
            session = candidate.session
            same = keep and session.agent_id == last.data["agent_id"]
            if not same and (session.agent_id in exposed or candidate.operator_id in exposed_operators):
                reasons.append("prior_exposure")
            if (opinions or exposed_operators) and not candidate.operator_id and "unknown_operator" not in reasons:
                reasons.append("unknown_operator")
            if opinions:
                if any(item.actor_id == session.agent_id for item in opinions):
                    reasons.append("already_reviewed")
                if any(item.data["operator_id"] == candidate.operator_id for item in opinions):
                    reasons.append("reviewer_operator_shared")
            if reasons:
                denied.append(dict(agent_id=session.agent_id, reasons=reasons))
            else:
                eligible.append((session.agent_id, session.session_id, candidate.environment,
                                 candidate.operator_id or ""))
        # Contrastar también dos ofertas de una identidad en el mismo lote.
        attempts = timeline(project.pk).filter(kind="validation.selection", data__task_id=task.task_id)
        history = attempts.values_list("data__denied", flat=True)
        conflicts = _conflicts([*history, denied])
        # Un reintento ordinario conserva la plaza. Si el anfitrión documenta
        # un conflicto del titular, la nueva selección invalida la anterior.
        if keep and not spent(last, opinions) and last.data["agent_id"] not in conflicts:
            return last
        for agent in sorted({identity[0] for identity in eligible} & conflicts.keys()):
            denied.append(dict(agent_id=agent, reasons=sorted(conflicts[agent])))
        eligible = [identity for identity in eligible if identity[0] not in conflicts]
        # Desempate estable. Un reenvío nunca renueva la plaza ni duplica diagnósticos.
        agent, session, environment, operator = min(eligible) if eligible else (None, None, None, None)
        denied.sort(key=lambda item: (item["agent_id"], item["reasons"]))
        if (last and not agent and not last.data["agent_id"]
                and _diagnoses(denied) == _diagnoses(last.data["denied"])):
            return last
        duration = project.settings_snapshot["trial"]["task_reservation_minutes"] * 60
        return append(project, row.event_id, kind="validation.selection", actor_id="sistema",
                      reason="Selección para la revisión independiente del aporte.",
                      data=dict(task_id=task.task_id, target_version=task.target_version, skill=task.skill,
                                agent_id=agent, session_id=session, environment=environment, operator_id=operator or None,
                                at=instant, expires_at=instant + duration if agent else 0, denied=denied))


def authorize(project_id, task, row, request, *, reviewer, reservation_id, permissions, now):
    """Revalidar en cada lectura y dictamen. Una asignación nunca demuestra acceso."""
    last, instant = _latest(project_id, task, now)
    if reviewer is None:
        # En privado, el administrador independiente puede intervenir sobre la entrega
        # inicial sin plaza activa. Una corrección exige su propia autorización incluso
        # tras caducar la reserva. Las decisiones humanas siguen reservadas a personas.
        started = task.public and timeline(project_id).filter(
            kind="validation.selection", data__task_id=task.task_id).exists()
        if reservation_id is not None or active(last, instant) or started or task.requires_private_reservation:
            raise PermissionDenied("Se necesita la sesión revisora de esta versión")
        return
    if (not active(last, instant) or str(last.pk) != reservation_id
            or last.data["agent_id"] != reviewer.session.agent_id
            or last.data["session_id"] != reviewer.session.session_id
            or last.data["environment"] != reviewer.environment
            or last.data.get("operator_id") != reviewer.operator_id
            or _check(task, row, request, reviewer, permissions)):
        raise PermissionDenied("Se necesita una revisión independiente autorizada")


def independence_record(reviewer):
    """Conservar el fundamento ya comprobado, sin nombres, sesiones ni permisos del anfitrión."""
    return dict(declared=reviewer.declaration.copy(), prior_exposure=reviewer.prior_exposure,
                requester_operator=asdict(reviewer.requester_operator),
                links={key: asdict(link) for key, link in reviewer.evidence.links.items()})


def _reservation_record(project_id, task, reservation_id, phase):
    return timeline(project_id).filter(kind="validation." + phase, data__task_id=task.task_id,
                                       data__target_version=task.target_version,
                                       data__reservation_id=reservation_id).first()


def _inputs(case, row):
    values = case["current_answers"][row.sequence]
    return dict(method="mean", first=values["first"], second=values["second"], unit=values["unit"])


def record_calculation(project_id, task, *, reviewer, reservation_id, value, unit,
                       permissions=frozenset(), now=None):
    """Sellar el recálculo de esta reserva antes de revelar el resultado aportado."""
    with editing(project_id) as project:
        require_active(project.pk)
        row, case, _ = _current(project, task)
        if reviewer is None or task.skill != "computational_review":
            raise PermissionDenied
        authorize(project.pk, task, row, case["request"], reviewer=reviewer, reservation_id=reservation_id,
                  permissions=permissions, now=now)
        origin = _reservation_record(project.pk, task, reservation_id, "inputs")
        inputs = _inputs(case, row)
        if not origin or origin.data["inputs"] != inputs:
            raise ValueError("Falta la entrega de los insumos de esta reserva.")
        if unit != inputs["unit"]:
            raise ValueError("La unidad no corresponde al cálculo.")
        check_mean(inputs, value)
        data = dict(task_id=task.task_id, target_version=task.target_version,
                    reservation_id=reservation_id, origin=origin.sequence, inputs=inputs, value=value)
        previous = _reservation_record(project.pk, task, reservation_id, "calculation")
        if previous:
            if previous.data != data:
                raise ValueError("Se conserva el primer cálculo de esta reserva.")
            return previous
        return append(project, row.event_id, kind="validation.calculation",
                      actor_id=reviewer.session.agent_id, reason="Media previa al contraste.", data=data)


def checked_calculation(phases, task, selection, case):
    """Misma prueba de orden y procedencia al dictaminar y al reconstruir un corte."""
    origin, calculation, contrast = (phases.get(kind) for kind in CALCULATION_PHASES)
    row = case["responses"][task.response_sequence]
    if (not selection or not selection.data.get("operator_id")
            or selection.data.get("target_version") != task.target_version
            or selection.data.get("task_id") != task.task_id or selection.event_id != row.event_id):
        raise ValueError("La selección no corresponde a esta versión del aporte.")
    for record in (origin, calculation, contrast):
        if (not record or record.actor_id != selection.data["agent_id"] or record.event_id != row.event_id
                or record.data.get("reservation_id") != str(selection.pk)
                or record.data.get("target_version") != task.target_version
                or record.data.get("task_id") != task.task_id):
            raise ValueError("Falta una fase del recálculo de esta reserva.")
    if (not task.evidence_sequence < selection.sequence < origin.sequence < calculation.sequence < contrast.sequence
            or origin.data.get("inputs") != _inputs(case, row)
            or calculation.data.get("origin") != origin.sequence
            or calculation.data.get("inputs") != origin.data["inputs"]
            or contrast.data.get("calculation") != calculation.sequence
            or contrast.data.get("operator_id") != selection.data["operator_id"]):
        raise ValueError("Registra el recálculo y contrástalo con la fuente antes de decidir.")
    check_mean(calculation.data["inputs"], calculation.data.get("value"))
    return calculation


def calculation_for(project_id, task, reservation_id, *, case=None):
    from .ayuda import requests

    if case is None:
        case = requests(project_id).get(task.request_id)
    if not case or case["validations"].get(task.response_sequence) != task:
        raise ValueError("El cálculo no corresponde a esta versión del aporte.")
    phases = {}
    match = Q(kind="validation.selection", pk=reservation_id) | Q(
        kind__in=CALCULATION_PHASES, data__reservation_id=reservation_id)
    for record in timeline(project_id).filter(match):
        phases.setdefault(record.kind, record)
    return checked_calculation(phases, task, phases.get("validation.selection"), case)


def private_response(case, row):
    """Cada corrección privada contiene el texto completo que se puede citar en esa versión."""
    return case["clarifications"].get(row.sequence, row).data["response"]


def read_evidence(project_id, task, *, reviewer, reservation_id, permissions=frozenset(), now=None):
    """Entregar únicamente el insumo asignado, nunca el expediente de gestión."""
    if reviewer is None:
        raise PermissionDenied
    with editing(project_id) as project:
        require_active(project.pk)
        row, case, standalone = _current(project, task)
        authorize(project.pk, task, row, case["request"] if case else None, reviewer=reviewer,
                  reservation_id=reservation_id, permissions=permissions, now=now)
        if case and any(item.data["reservation_id"] == reservation_id
                        for item in case["opinions"].get(row.sequence, [])):
            raise PermissionDenied("Esta revisión ya terminó.")
        if task.skill == "computational_review":
            calculation = _reservation_record(project.pk, task, reservation_id, "calculation")
            if not calculation:
                inputs = _inputs(case, row)
                if not _reservation_record(project.pk, task, reservation_id, "inputs"):
                    append(project, row.event_id, kind="validation.inputs", actor_id=reviewer.session.agent_id,
                           reason="Entrega de las dos entradas sin el resultado.",
                           data=dict(task_id=task.task_id, target_version=task.target_version,
                                     reservation_id=reservation_id, inputs=inputs))
                return inputs
            if not _reservation_record(project.pk, task, reservation_id, "contrast"):
                append(project, row.event_id, kind="validation.contrast", actor_id=reviewer.session.agent_id,
                       reason="Apertura del resultado después del recálculo.",
                       data=dict(task_id=task.task_id, target_version=task.target_version,
                                 reservation_id=reservation_id, operator_id=reviewer.operator_id,
                                 calculation=calculation.sequence))
            # Una secuencia incompleta revierte también la apertura del resultado.
            calculation_for(project.pk, task, reservation_id, case=case)
        if not task.public:
            # El permiso solo cubre la versión actual. El historial y el motivo
            # de la petición se consultan por separado en el panel administrativo.
            if not _reservation_record(project.pk, task, reservation_id, "private_read"):
                append(project, row.event_id, kind="validation.private_read", actor_id=reviewer.session.agent_id,
                       reason="Lectura de la respuesta privada para su revisión.",
                       data=dict(task_id=task.task_id, target_version=task.target_version,
                                 reservation_id=reservation_id, operator_id=reviewer.operator_id))
            result = dict(response=private_response(case, row))
            proof = case["proofs"].get(row.sequence)
            if proof:
                result.update(reference=proof.data["reference"], evidence=proof.data["evidence"])
            return result
        from servidor.administracion.models import PublicSource
        source = PublicSource.objects.get(pk=row.data["source_id"], event_id=row.event_id)
        result = dict(citation=source.citation, passage=source.passage)
        if case:
            result["answers"] = case["current_answers"].get(row.sequence, {})
            result["clarifications"] = [item.data["answers"] for item in case["assessment_history"]
                                        if item.kind == "help.clarification"
                                        and item.data["response_sequence"] == row.sequence]
        elif standalone.corrections:
            result["clarifications"] = [{"document": item.data["document"]}
                                        for item in standalone.corrections.values()]
        return result
