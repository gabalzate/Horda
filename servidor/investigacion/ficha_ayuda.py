"""Ficha administrativa de una solicitud. Se proyecta desde el corte autorizado por ayuda."""

from decimal import Decimal
import re

from django.utils.translation import gettext_noop

from . import asignacion_aportes as validation
from .validacion_aportes import REVIEW_LABELS, clarification_fields, disputed, requested_fields, review_stage


ACTIONS = {
    "delegate": gettext_noop("Delegar"), "alternatives": gettext_noop("Pedir alternativas"),
    "detail": gettext_noop("Pedir detalle"), "decline": gettext_noop("Declinar"),
}
FOLLOW_UP = {
    "review": gettext_noop("Solicitar otra revisión"),
    "intervene": gettext_noop("Registrar intervención"),
}
_DECISIONS = {
    "delegate": gettext_noop("Delegada"), "decline": gettext_noop("Declinada"),
    "detail": gettext_noop("Detalle solicitado"), "alternatives": gettext_noop("Alternativas solicitadas"),
    "review": gettext_noop("Revisión independiente solicitada"),
    "intervene": gettext_noop("Intervención registrada"),
}
SPECIALTIES = {
    "document_review": gettext_noop("Revisión documental"),
    "cost_analysis": gettext_noop("Análisis de costes"),
    "experimental_review": gettext_noop("Contraste experimental"),
    "measurement_review": gettext_noop("Verificación de mediciones"),
    "computational_review": gettext_noop("Reproducción de cálculos"),
    "decision_review": gettext_noop("Decisión humana"),
    "scientific_review": gettext_noop("Revisión científica"),
}


def blocked_by_dispute(case):
    return any(disputed(entries) for entries in case["opinions"].values())


def evidence_description(proof):
    """El encabezado añade el prefijo en el idioma del lector. El historial conserva el original."""
    return re.sub(r"^(?:pendiente\s+de|awaiting)(?:\s+|$)", "", proof.strip(), flags=re.IGNORECASE)


def follow_up_action(case, seq, actor, selection, instant):
    """La gestión solo puede priorizar una revisión pendiente o documentar una excepción."""
    request = case["request"]
    if (seq not in case["validations"] or seq in case["reviews"] or seq in case["followups"]
            or case["accepted"] or actor in (request.actor_id.strip(), case["responses"][seq].actor_id.strip())):
        return None
    opinions = case["opinions"].get(seq, [])
    if validation.active(selection, instant) and not validation.spent(selection, opinions):
        return None
    if validation.needs_person(case, seq):
        # En las decisiones privadas sencillas ya existe la vía de dictamen humano.
        return "intervene" if opinions or request.data["public"] or request.data.get("high_impact_reason") else None
    return "review"


def review_totals(assessments, measurements):
    """Contar dictámenes con lectura, incluso cuando se midieron cero tokens o céntimos."""
    tokens, costs = [], []
    for review in assessments:
        row = measurements.get(str(review.pk))
        if not row:
            # Al volver a un corte anterior no arrastrar la lectura de uno posterior.
            review.measurement = None
            continue
        count, cents = row.data.get("tokens"), row.data.get("cents")
        amount = Decimal(cents) / 100 if cents is not None else None
        review.measurement = dict(tokens=count, amount=amount, source=row.data["source"])
        if count is not None:
            tokens.append(count)
        if amount is not None:
            costs.append(amount)
    return dict(tokens=sum(tokens) if tokens else None, amount=sum(costs) if costs else None,
                token_count=len(tokens), cost_count=len(costs), total=len(assessments))


def case_status(case, current, pending):
    if not current:
        return "archived"
    if case["accepted"]:
        return "validated"
    if any(task["stage"] == "intervention" and not task.get("intervention") for task in pending):
        return "intervention"
    if any(task.get("intervention") for task in pending):
        return "evidence"
    if pending:
        return "pending"
    if not case["responses"]:
        return "waiting"
    if case["request"].data["public"] or any(r.data.get("pending_criterion") for r in case["reviews"].values()):
        return "clarification"
    return "rejected"


def case_history(case):
    """Reconstruir la auditoría privada sin añadir motivos de gestión al seguimiento público."""
    responsible = case["request"].data["responsible"]
    public_origin = case["request"].data["public"]
    for decision in case["decisions"]:
        action = decision.data.get("action")
        decision.label = (_DECISIONS.get(action) if isinstance(action, str) else None) or gettext_noop("Acción no reconocida")
        decision.previous_responsible = responsible
        if action in ("delegate", "decline"):
            decision.previous_is_public = public_origin
            public_origin = False
            responsible = decision.data["responsible"]
    for row in case["assessment_history"]:
        row.label = assessment_label(row, public=case["request"].data["public"])
    for index, grant in enumerate(case["grants"]):
        grant.label = (gettext_noop("Usos adicionales autorizados") if index or case["accepted"].data["uses"]
                       else gettext_noop("Usos autorizados"))
    return sorted([*case["decisions"], *case["assessment_history"], *case["grants"]],
                  key=lambda row: row.sequence, reverse=True)


def assessment_label(row, *, public):
    """El mismo suceso tiene el mismo nombre en el panel y en el seguimiento."""
    if row.kind == "help.evidence":
        return gettext_noop("Prueba aportada")
    if row.kind == "help.clarification":
        return gettext_noop("Aclaración recibida")
    if row.kind == "help.opinion":
        return gettext_noop("Objeción") if row.data["dispute"] else gettext_noop("Dictamen favorable")
    if row.data["accepted"]:
        return REVIEW_LABELS["validated"]
    if row.data.get("pending_criterion"):
        return gettext_noop("Aclaración privada solicitada")
    return gettext_noop("Necesitamos una aclaración") if public else gettext_noop("Respuesta rechazada")


def assessment_fields(case, review):
    """Recuperar los campos solicitados sin reinterpretar los del historial con la unidad actual."""
    request = case["request"].data
    sequence = review.data["response_sequence"]
    names = review.data.get("pending_fields")
    try:
        if case["reviews"].get(sequence) == review:
            return clarification_fields(request, case["current_answers"].get(sequence, {}), names)
        return requested_fields(request, names)
    except ValueError:
        return ()  # Una versión desconocida no admite una respuesta libre en su lugar.


def case_responses(case, actor, current, editable, remaining, selections, instant):
    request = case["request"]
    responses, pending = [], []
    blocked = blocked_by_dispute(case)
    for seq, row in case["responses"].items():
        review = case["reviews"].get(seq)
        task = case["validations"].get(seq)
        correction = case["clarifications"].get(seq)
        proof = case["proofs"].get(seq)
        # La asignación apunta al anexo. La ficha identifica la respuesta que recibió la objeción.
        version = proof.data["evidence_sequence"] if proof else (task.evidence_sequence if task else seq)
        may_provide = editable and actor == row.actor_id and validation.requested_proof(case, seq, version)
        selection = selections.get(task.target_version) if task else None
        if selection and (selection.event_id != row.event_id or selection.data["task_id"] != task.task_id
                          or selection.sequence <= task.evidence_sequence):
            selection = None
        opinions = case["opinions"].get(seq, [])
        # Una objeción anterior puede mantener el bloqueo, pero su dictamen
        # no se atribuye a la versión corregida.
        opinion = opinions[-1] if opinions and opinions[-1].data.get("evidence_sequence", seq) == version else None
        assigned = validation.active(selection, instant) and not validation.spent(selection, opinions)
        stage = review_stage(request.data, opinions)
        requested = case["followups"].get(seq)
        if current and not review and not case["accepted"]:
            summary = dict(version=version, stage=stage, label=REVIEW_LABELS.get(stage),
                           agent=selection.data["agent_id"] if assigned else None)
            if stage == "intervention" and requested and requested.data["action"] == "intervene":
                missing = requested.data.get("missing_evidence")
                summary["proof"] = proof
                if may_provide:
                    summary["proof_response"] = seq
                summary["intervention"] = dict(missing_evidence=evidence_description(missing) if missing else None,
                                               evidence_owner=requested.data.get("evidence_owner"))
            # Una plaza vencida o consumida vuelve a la espera. Un intento sin ofertas
            # no demuestra que se haya descartado a ningún candidato.
            if selection and not selection.data["agent_id"] and selection.data["denied"]:
                summary["denied"] = True
            pending.append(summary)
        follow_up = follow_up_action(case, seq, actor, selection, instant) if editable else None
        follow_up_label = FOLLOW_UP.get(follow_up)
        if follow_up == "review" and not opinions and seq not in case["clarifications"]:
            follow_up_label = gettext_noop("Solicitar revisión independiente")
        eligible = (editable and not request.data["public"]
                    and actor not in (request.actor_id.strip(), row.actor_id.strip()))
        manual = (eligible and not assigned and not opinions and not review and not case["accepted"]
                  and not (task and task.requires_private_reservation)
                  and not request.data.get("high_impact_reason") and stage not in ("contrast", "reproduce"))
        extend = bool(eligible and remaining and review and review == case["accepted"])
        operations = ("extend",) if extend else ()
        if manual:
            operations = ("reject",) if blocked else ("accept", "reject")
            if task:
                operations = (*operations, "request_clarification")
        if (editable and not request.data["public"] and actor == row.actor_id
                and not case["accepted"] and review and review.data.get("pending_criterion")):
            operations = ("clarify",)
        if may_provide:
            operations = ("provide_evidence",)
        needs_detail = current and request.data["public"] and review and not case["accepted"]
        fields = assessment_fields(case, review) if needs_detail else ()
        responses.append(dict(row=row, version=version, review=review, opinion=opinion,
                              follow_up=follow_up, label=follow_up_label,
                              missing_fields=fields, conditional=any(f.name == "billing_unit" for f in fields),
                              requested=requested, correction=correction, proof=proof, may_review=manual, may_extend=extend,
                              operations=operations))
    return responses, pending


def private_branch(graph, request, q, authorized, available, open_by, titles, reasons, effect):
    """Separar el permiso para este dato de la disponibilidad real de la rama."""
    origin = request.event.question_id
    node = graph.nodes[q]
    other_requests = open_by[origin] - {request.data["request_id"]}
    missing = sorted(p for p in available[q]["missing"] if p != origin or other_requests)
    dependencies = []
    for p in missing:
        target = graph.nodes[p]
        # Una misma pregunta puede pedir otro dato al reabrirse. El motivo
        # del enlace solo describe las dos versiones que se conectaron.
        reason = (gettext_noop("Quedan solicitudes abiertas") if p == origin else
                  reasons.get((node["event_id"], target["event_id"])))
        dependencies.append(dict(question=p, title=titles.get(target["event_id"], target["text"]),
                                 reason=reason))
    # Al reabrir una pregunta, el objetivo previo espera a la nueva decisión.
    objective = node.get("general_objective") if node["version"] == 1 or node["decision"] else None
    return dict(question=q, version=node["version"], event_id=node["event_id"], objective=objective,
                title=titles.get(node["event_id"], node["text"]), authorized=authorized,
                ready=available[q]["ready"], missing=missing, dependencies=dependencies,
                blocked=bool(open_by[q] or other_requests), effect=effect)


def next_actor(status, unassigned):
    if status == "clarification":
        return gettext_noop("Autor del aporte")
    if status == "intervention" or (unassigned and status in ("waiting", "rejected")):
        return gettext_noop("Administración")
    if status == "pending":
        return gettext_noop("Verificación")
    if status in ("waiting", "rejected"):
        return gettext_noop("Coordinación")
