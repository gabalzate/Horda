"""Solicitudes humanas compartidas e insumos validados para una versión de pregunta."""

import logging
import re
from collections import Counter
from datetime import UTC, datetime
from time import time
from uuid import UUID, uuid4
from graphlib import TopologicalSorter

from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.utils.translation import get_language, gettext_noop

from servidor.administracion.estado import is_paused, project_state, require_active
from servidor.administracion.fuentes import SourceInputError
from servidor.administracion.models import PublicSource
from .acciones import append, editing, text, timeline
from . import asignacion_aportes as validation
from .ficha_ayuda import (
    ACTIONS, FOLLOW_UP, SPECIALTIES, blocked_by_dispute, case_history, case_responses, case_status,
    evidence_description, follow_up_action, next_actor, private_branch, review_totals, assessment_fields,
    assessment_label,
)
from .grafo import snapshot, walk_cuts
from .validacion_aportes import (
    AnswerError, check_mean, checked_contrast, clarification_fields, clarified_answers, form_for, next_stage,
    disputed, document_url, excerpt_discrepancies, request_form, requested_fields, review_mode, review_stage,
    source_checks, validate_answers, validate_clarification,
)


logger = logging.getLogger(__name__)


class CardChanged(ValueError):
    """Una revisión válida se adelantó a este envío dentro de la transacción."""


def _check_revision(case, revision, *, evidence=0):
    if type(revision) is not int or revision < max(evidence, case["request"].sequence):
        raise ValueError("Comprueba la revisión de la ficha")
    if revision == case["revision"]:
        return
    # Un número futuro o tomado de otra solicitud no identifica una ficha anterior.
    rows = [case["request"], *case["responses"].values(), *case["decisions"],
            *case["assessment_history"], *case["grants"]]
    if revision < case["revision"] and any(row.sequence == revision for row in rows):
        raise CardChanged("La tarjeta ha cambiado")
    raise ValueError("Comprueba la revisión de la ficha")


def _normalize(value):
    return " ".join(text(value, "Necesidad").casefold().split())


def _matches_review(case, row):
    """Un evento huérfano o cruzado no puede contestar ni divulgar una petición ajena."""
    seq = row.data.get("response_sequence")
    if not case or case["accepted"] or type(seq) is not int:
        return False
    request, response, review = case["request"], case["responses"].get(seq), case["reviews"].get(seq)
    if (not response or not review
            or not (row.event_id == review.event_id == response.event_id == request.event_id)
            or row.data.get("review_id") != str(review.pk)):
        return False
    if request.data.get("public") is False:
        task = case["validations"].get(seq)
        try:
            text(row.data.get("response"), "Respuesta corregida", 4000)
        except ValueError:
            return False
        return (task is not None and row.actor_id == response.actor_id
                and row.data.get("response_id") == str(response.pk)
                and type(row.data.get("revision")) is int and row.data["revision"] == case["revision"]
                and type(row.data.get("evidence_sequence")) is int
                and row.data["evidence_sequence"] == task.evidence_sequence
                and review.data.get("pending_criterion") is not None
                and row.data.get("criterion") == review.data["pending_criterion"])
    if (request.data.get("public") is not True or row.actor_id != "visitante"
            or not row.data.get("source_id") or row.data["source_id"] != response.data.get("source_id")
            or row.data["source_id"] != review.data.get("source_id")
            or not isinstance(row.data.get("answers"), dict)):
        return False
    names = review.data.get("pending_fields")
    if form_for(request.data) is None:
        return True  # Conservar el evento fechado sin interpretar una versión no disponible.
    try:
        fields = requested_fields(request.data, names)
        answers = row.data["answers"]
        return validate_clarification(fields, answers, request.data.get("unit")) == answers
    except ValueError:
        return False


def _proof_data(case, actor, *, revision, response_sequence, response_id, evidence_sequence,
                intervention_id, reference, evidence):
    """Comprobar también al reconstruir el historial, antes de abrir una plaza de lectura."""
    request = case["request"]
    intervention = validation.requested_proof(case, response_sequence, evidence_sequence)
    if (not intervention or str(intervention.pk) != intervention_id or request.data["public"] is not False
            or not form_for(request.data)):
        raise ValueError("La petición no corresponde a esta versión.")
    response = case["responses"][response_sequence]
    if str(response.pk) != response_id:
        raise ValueError("Comprueba la respuesta original.")
    if actor != response.actor_id:
        raise PermissionDenied("Solo la cuenta autora puede aportar la prueba.")
    _check_revision(case, revision, evidence=intervention.sequence)
    return dict(request_id=request.data["request_id"], request_uid=str(request.pk), revision=revision,
                response_sequence=response_sequence, response_id=response_id, evidence_sequence=evidence_sequence,
                target_version=case["validations"][response_sequence].target_version, intervention_id=intervention_id,
                reference=text(reference, "Referencia del documento", 600),
                evidence=text(evidence, "Prueba aportada", 4000))


def _matches_attachment(case, row):
    try:
        fields = {key: row.data.get(key) for key in ("revision", "response_sequence", "response_id",
                                                     "evidence_sequence", "intervention_id", "reference", "evidence")}
        return row.data == _proof_data(case, row.actor_id, **fields)
    except (ValueError, PermissionDenied):
        return False


def response_document(case, response, source):
    """El enlace corregido pertenece solo a esta respuesta y a este corte."""
    if not source or source.event_id != response.event_id or str(source.pk) != response.data.get("source_id"):
        return None
    documents = case["documents"].get(response.sequence)
    return document_url(documents[-1] if documents else source.citation)


def _source_evidence(case, response, source):
    """Un enlace corregido no es un pasaje ni una fuente independiente para el contraste."""
    documents = case["documents"].get(response.sequence, ())
    original = source.passage or source.citation
    if documents and not source.passage and document_url(source.citation):
        original = ""
    return original, (source.passage, source.citation, *documents)


def _matches_proof(case, response, row, sources):
    """Comprobar las citas contra la fuente de la respuesta, también en cortes históricos."""
    request, data = case["request"], row.data
    if request.data["public"]:
        source = sources.get(response.data["source_id"])
        if not source or source.event_id != response.event_id:
            return False
        original, originals = _source_evidence(case, response, source)
    else:
        if data.get("response_id") != str(response.pk):
            return False
        original = validation.private_response(case, response)
        originals = (original,)
    checks = data.get("checks")
    if not isinstance(checks, list) or not checks or not all(isinstance(item, dict) for item in checks):
        return False
    form = form_for(request.data)
    if not form:
        return True  # Preservar la versión histórica sin aplicar criterios de otro formulario.
    excerpts = tuple(item.get("excerpt") for item in checks)
    try:
        if source_checks(form, original, excerpts, required=True) != checks:
            return False
        if review_mode(request.data) == "contrast":
            checked_contrast(request.data, case["current_answers"].get(response.sequence, {}),
                             data.get("contrast"), originals, dispute=data.get("dispute") is True,
                             excerpts=excerpts)
    except ValueError:
        return False
    return True


def _check_clarified_answers(case, seq):
    """Una aclaración puede ser parcial. Una opinión favorable necesita el formulario completo."""
    if seq in case["clarifications"] and seq in case["current_answers"]:
        validate_answers(case["request"].data, case["current_answers"][seq])


def _matches_assessment(case, row, selections, calculations, sources):
    """Una opinión cruzada no puede publicarse ni contar para la segunda revisión."""
    data = row.data
    seq = data.get("response_sequence")
    response = case["responses"].get(seq) if type(seq) is int else None
    request = case["request"]
    latest = case["clarifications"].get(seq) if response else None
    if (not response or case["accepted"] or seq in case["reviews"] or seq in case["proofs"]
            or row.actor_id in (request.actor_id.strip(), response.actor_id, "visitante")
            or data.get("source_id") != response.data.get("source_id")
            or data.get("clarification_sequence") != (latest.sequence if latest else None)
            or type(data.get("accepted")) is not bool or type(data.get("uses")) is not dict
            or not data["accepted"] and data["uses"]
            or data["accepted"] and blocked_by_dispute(case)):
        return False
    favorable = data["accepted"] or row.kind == "help.opinion" and not data.get("dispute")
    if favorable:
        try:
            _check_clarified_answers(case, seq)
        except AnswerError:
            return False
    task = case["validations"].get(seq)
    opinions = case["opinions"].get(seq, [])
    high = request.data.get("high_impact_reason")
    reserved = data.get("reservation_id")
    selection = selections.get(task.task_id) if task else None
    if (opinions and opinions[-1].data["stage"] == "intervention"
            or "target_version" in data and (not task or data["target_version"] != task.target_version)
            or "evidence_sequence" in data and (not task or data["evidence_sequence"] != task.evidence_sequence)):
        return False
    stage = review_stage(request.data, [])
    if "pending_criterion" in data or (latest and not request.data["public"]):
        # Ningún dictamen heredado sin versión puede validar una corrección privada.
        if (request.data["public"] or not task or data.get("response_id") != str(response.pk)
                or data.get("target_version") != task.target_version
                or data.get("evidence_sequence") != task.evidence_sequence
                or not reserved and ("revision" not in data or task.requires_private_reservation)):
            return False
        if "pending_criterion" in data:
            form = form_for(request.data)
            if (not form or data["pending_criterion"] not in form.criteria or row.kind != "help.review"
                    or data["accepted"] or data.get("dispute") or data.get("checks")):
                return False
    # Las correcciones de enlace son posteriores a la revisión por reserva.
    # No admitir para ellas un dictamen de ensayo sin pruebas de esta versión.
    if seq in case["documents"] and (not reserved or "evidence_sequence" not in data):
        return False
    # Una referencia textual permite pedir el enlace, nunca conceder usos.
    if (request.data["public"] and data["accepted"]
            and not response_document(case, response, sources.get(data.get("source_id")))):
        return False
    if not reserved:
        # Los dictámenes anteriores al control de revisión siguen siendo legibles.
        if "revision" in data and (
                request.data["public"] or type(data["revision"]) is not int or data["revision"] != case["revision"]
                or data["accepted"] and not _matches_proof(case, response, row, sources)):
            return False
        return (row.kind == "help.review" and not high and not opinions
                and stage in ("review", "intervention")
                and not (request.data["public"] and (selection or stage == "intervention")))
    if (not selection or selection.sequence <= task.evidence_sequence
            or reserved != str(selection.pk) or selection.event_id != response.event_id
            or selection.data["agent_id"] != row.actor_id or selection.data["skill"] != task.skill
            or selection.data["target_version"] != task.target_version
            or data.get("target_version") != task.target_version or stage == "intervention"
            or not task.public and data["uses"]
            or validation.spent(selection, opinions)):
        return False
    if stage == "reproduce":
        try:
            calculation = validation.checked_calculation(calculations.get(reserved, {}), task, selection, case)
            if data.get("calculation") != calculation.sequence:
                return False
            if favorable:
                check_mean(calculation.data["inputs"], case["current_answers"][seq]["result"])
        except ValueError:
            return False
    if row.kind == "help.review" and not data["accepted"]:
        return not opinions or bool(data.get("pending_fields") or data.get("pending_criterion"))
    single = not opinions and not high and row.kind == "help.review"
    legacy = single and stage == "review" and "evidence_sequence" not in data and "checks" not in data
    if not legacy and not _matches_proof(case, response, row, sources):
        return False
    if single:
        return not data.get("dispute")
    if (data.get("previous_opinions") != [item.sequence for item in opinions]
            or not data.get("operator_id") or data["operator_id"] != selection.data.get("operator_id")
            or type(data.get("dispute")) is not bool or not data.get("checks")
            or any(r.actor_id == row.actor_id or r.data["operator_id"] == data["operator_id"] for r in opinions)):
        return False
    stage = next_stage(request.data, opinions, data["dispute"])
    return (data.get("stage") == stage and data["accepted"] == (stage == "validated")
            and data["accepted"] == (row.kind == "help.review"))


def _uses(case):
    """Los permisos son pares de pregunta y versión, nunca alias de la pregunta."""
    pairs = set(case["accepted"].data["uses"].items()) if case["accepted"] else set()
    for grant in case["grants"]:
        pairs.update(grant.data["uses"].items())
    return pairs


def _validated_at(case, cut):
    return case["accepted"] is not None and case["accepted"].sequence <= cut


def _current_uses(graph, decision):
    """Comprobar el movimiento y las dos versiones del enlace en el corte solicitado."""
    if decision.project_id != graph.project_id or decision.sequence > graph.cut:
        return set()
    origin = decision.event.question_id
    if graph.nodes.get(origin, {}).get("event_id") != decision.event_id:
        return set()
    return {q for q, event in decision.data["uses"].items()
            if origin in graph.requirements.get(q, ()) and graph.nodes[q]["event_id"] == event}


def authorized_consumers(graph, case):
    """Destinos directos con permiso de esta respuesta en el corte consultado."""
    if not _validated_at(case, graph.cut):
        return set()
    consumers = _current_uses(graph, case["accepted"])
    for grant in case["grants"]:
        consumers.update(_current_uses(graph, grant))
    return consumers


def _valid_graph_references(project_id, records):
    """Comprobar la pregunta de cada anexo y los destinos de cada uso en el corte de su registro."""
    movements = [r for r in records if r.kind == "help.evidence"
                 or (r.kind in ("help.review", "help.use") and r.data.get("uses"))]
    graphs = walk_cuts(project_id, [r.sequence for r in movements])
    valid = set()
    for row, graph in zip(movements, graphs, strict=True):
        origin = row.event.question_id
        if graph.nodes.get(origin, {}).get("event_id") != row.event_id:
            continue
        if row.kind == "help.evidence":
            valid.add(row.sequence)
            continue
        uses = row.data["uses"]
        if (isinstance(uses, dict)
                and all(origin in graph.requirements.get(q, ()) and graph.nodes[q]["event_id"] == event
                        for q, event in uses.items())):
            valid.add(row.sequence)
            row.use_versions = [(q, graph.nodes[q]["version"]) for q in sorted(uses)]
    return valid


def _matches_grant(case, row):
    """Una ampliación pertenece al dictamen privado vigente y no puede sustituir otro permiso."""
    request, accepted = case["request"], case["accepted"]
    data = row.data
    uses = data.get("uses")
    if (not accepted or request.data["public"] or type(data.get("accepted")) is not int
            or data["accepted"] != accepted.sequence or not isinstance(uses, dict) or not uses
            or "clarification_sequence" in data and (
                type(data["clarification_sequence"]) is not int
                or data["clarification_sequence"] != accepted.data.get("clarification_sequence"))
            or not all(q and type(target) is str and target for q, target in uses.items())
            or "revision" in data and (type(data["revision"]) is not int or data["revision"] != case["revision"])):
        return False
    answer = case["responses"][accepted.data["response_sequence"]]
    return (row.actor_id not in (request.actor_id.strip(), answer.actor_id.strip(), "visitante")
            and _uses(case).isdisjoint(uses.items()))


def requests(project_id, *, until=None):
    """Proyectar avisos, respuestas y revisiones. Cada necesidad conserva un historial."""
    items, selections, calculations = {}, {}, {}
    # Recorrer también las reservas en orden. Una selección o un recálculo
    # posteriores al dictamen nunca pueden acreditarlo retroactivamente.
    kinds = Q(kind__startswith="help.") | Q(kind__in=("validation.selection", *validation.CALCULATION_PHASES))
    records = timeline(project_id, until=until).filter(kinds).select_related("event")
    valid = _valid_graph_references(project_id, records)
    # Las referencias se obtienen de las respuestas del proyecto en una sola consulta.
    reviewed = {row.data["response_sequence"] for row in records
                if row.kind in ("help.opinion", "help.review")
                and (row.data.get("reservation_id") or row.data.get("accepted"))
                and type(row.data.get("response_sequence")) is int}
    cited = {row.data["source_id"] for row in records
             if row.sequence in reviewed and row.kind == "help.response" and "source_id" in row.data}
    sources = {str(s.pk): s for s in PublicSource.objects.filter(event__project_id=project_id, pk__in=cited)}
    for row in records:
        if row.kind == "validation.selection":
            selections[row.data["task_id"]] = row
            continue
        if row.kind in validation.CALCULATION_PHASES:
            calculations.setdefault(row.data["reservation_id"], {}).setdefault(row.kind, row)
            continue
        uid = row.data.get("request_id")
        if row.kind == "help.request":
            items[uid] = dict(request=row, responses={}, reviews={}, accepted=None, grants=[],
                              assessment_history=[], clarifications={}, documents={}, current_answers={}, opinions={},
                              validations={}, decisions=[], followups={}, proofs={}, responsible=row.data["responsible"])
        elif not isinstance(uid, str) or uid not in items or items[uid]["request"].event_id != row.event_id:
            logger.warning("Intervención sin solicitud en esta versión (%s)", row.pk)
            continue
        elif row.kind in ("help.review", "help.use") and row.data.get("uses") and row.sequence not in valid:
            logger.warning("Uso sin dependencia vigente en esa versión (%s)", row.pk)
            continue
        elif row.kind == "help.management":
            case = items[uid]
            case["decisions"].append(row)
            if row.data.get("action") in ("delegate", "decline"):
                case["responsible"] = row.data["responsible"]
            elif row.data.get("action") in ("review", "intervene"):
                seq = row.data.get("response_sequence")
                task = case["validations"].get(seq) if type(seq) is int else None
                if task and task.evidence_sequence == row.data.get("evidence_sequence"):
                    case["followups"][seq] = row
        elif row.kind == "help.response":
            items[uid]["responses"][row.sequence] = row
            if "validation_skill" in row.data:
                items[uid]["validations"][row.sequence] = validation.task_for(row, items[uid]["request"])
            if "answers" in row.data:
                items[uid]["current_answers"][row.sequence] = row.data["answers"].copy()
        elif row.kind == "help.evidence":
            case = items[uid]
            if row.sequence not in valid or not _matches_attachment(case, row):
                logger.warning("Anexo sin intervención correspondiente (%s)", row.pk)
                continue
            seq = row.data["response_sequence"]
            case["proofs"][seq] = row
            case["assessment_history"].append(row)
            # La nueva plaza permite contrastar el anexo. Se conservan la versión
            # objetada, las opiniones y la intervención que impide autorizar usos.
            case["validations"][seq] = validation.task_for(case["responses"][seq], case["request"], row)
        elif row.kind in ("help.opinion", "help.review"):
            case = items[uid]
            if not _matches_assessment(case, row, selections, calculations, sources):
                logger.warning("Evaluación sin correspondencia con su aporte (%s)", row.pk)
                continue
            seq = row.data["response_sequence"]
            case["assessment_history"].append(row)
            case["followups"].pop(seq, None)
            if row.kind == "help.opinion":
                case["opinions"].setdefault(seq, []).append(row)
            else:
                case["reviews"][seq] = row
                if row.data["accepted"]:
                    case["accepted"] = row
        elif row.kind == "help.clarification":
            # La petición contestada sigue en la cronología. La nueva evidencia
            # queda sin evaluar hasta que se examine expresamente esa versión.
            if not isinstance(uid, str) or not _matches_review(items.get(uid), row):
                logger.warning("Aclaración sin correspondencia con su revisión (%s)", row.pk)
                continue
            seq = row.data["response_sequence"]
            case = items[uid]
            case["assessment_history"].append(row)
            case["followups"].pop(seq, None)
            case["clarifications"][seq] = row
            if case["request"].data["public"] and case["reviews"][seq].data.get("pending_fields") == ["document"]:
                document = document_url(row.data["answers"].get("document"))
                if document:
                    case["documents"].setdefault(seq, []).append(document)
            # Una versión nueva necesita apoyos propios. Si hay una objeción,
            # se conserva la deliberación y ninguna de sus opiniones concede usos.
            if not disputed(case["opinions"].get(seq, [])):
                case["opinions"].pop(seq, None)
            if seq in case["validations"]:
                case["validations"][seq] = validation.task_for(case["responses"][seq], case["request"], row)
            if case["request"].data["public"] and seq in case["current_answers"]:
                case["current_answers"][seq] = clarified_answers(
                    case["request"].data, case["current_answers"][seq], row.data["answers"])
            del case["reviews"][seq]
        elif row.kind == "help.use":
            if not _matches_grant(items[uid], row):
                logger.warning("Ampliación sin correspondencia con su dictamen (%s)", row.pk)
                continue
            items[uid]["grants"].append(row)
        items[uid]["revision"] = row.sequence
    return items


def _branch_scope(graph, view, origin, q):
    return {"event": graph.nodes[q]["event_id"], "inputs": graph.input_versions(q),
            "remaining": sorted(set(view[q]["missing"]) - {origin})}


def _forecast_scope(graph, view, origin, consumers):
    """Vincular la explicación pública a los usos previstos al pedir ayuda."""
    return {q: _branch_scope(graph, view, origin, q) for q in consumers}


def _check_objection(channel, sequence):
    """La referencia debe abrir una objeción fundamentada en el canal de esta versión."""
    from servidor.integridad.desacuerdo import from_channel
    from .objeciones import OPEN_STATES

    post = next((p for p in channel if p["sequence"] == sequence), None)
    if (not post or post.get("objection_status", {}).get("state") not in OPEN_STATES
            or post["target_version"] != post["version"]):
        raise ValueError("La objeción debe seguir abierta en el canal de esta versión.")
    if post["kind"] == "objection" and post["source_id"]:
        return
    if post["kind"] == "dispute.objection":
        argument = post["dispute"]
        if (argument["sources"] or argument["evidence_ids"] or argument["counterexample"]) and any(
                sequence in group["pendientes"] or any(p["objecion"] == sequence for p in group["pruebas_pendientes"])
                for group in from_channel(channel)):
            return
    raise ValueError("Falta una objeción pendiente con fuente, prueba o contraejemplo.")


def _check_references(graph, event_id, fields):
    """Citar solo intervenciones públicas de la misma versión anteriores a la solicitud."""
    from servidor.agentes.canales import public_channel

    channel = public_channel(graph.project_id, event_id, until=graph.cut)
    if "objection_sequence" in fields:
        _check_objection(channel, fields["objection_sequence"])
    if "attempt_sequences" in fields:
        cited = set(fields["attempt_sequences"])
        sources = {post["sequence"]: post["source_id"] for post in channel
                   if post["sequence"] in cited and post["kind"] == "contribution" and post["source_id"]}
        if sources.keys() != cited:
            raise ValueError("Cada intento debe citar un aporte con fuente de esta versión.")
        ids = set(sources.values())
        if PublicSource.objects.filter(event__project_id=graph.project_id, pk__in=ids).count() != len(ids):
            raise ValueError("Falta una fuente de las consultas previas en este proyecto.")


def request_help(project_id, event_id, *, actor_id, request_id, category, attempts, need,
                 action, responsible, public=False, form_id=None, unit=None, title=None,
                 high_impact_reason=None, forecast_summary=None, branch_effects=None, objection_sequence=None,
                 attempt_sequences=None):
    if not re.fullmatch(r"H[0-9]+", text(request_id, "Identificador", 128)) or type(public) is not bool:
        raise ValueError("Identificador o categoría de intervención inválida")
    form = request_form(category, form_id, unit)
    if form_id == "calculation-v1" and (not public or not unit):
        raise ValueError("El recálculo de la media requiere un formulario público con unidad fijada.")
    fields = dict(request_id=request_id, category=category, public=public, need=text(need, "Necesidad"),
                  attempts=text(attempts, "Intentos"), action=text(action, "Acción requerida"),
                  responsible=text(responsible, "Responsable"))
    fields.update(form)
    if objection_sequence is not None:
        if type(objection_sequence) is not int or not 0 < objection_sequence < 2**63:
            raise ValueError("Referencia de objeción inválida")
        fields["objection_sequence"] = objection_sequence
    if attempt_sequences is not None:
        if (type(attempt_sequences) not in (list, tuple) or not attempt_sequences
                or any(type(n) is not int or not 0 < n < 2**63 for n in attempt_sequences)
                or len(set(attempt_sequences)) != len(attempt_sequences)):
            raise ValueError("Referencias de intentos inválidas")
        fields["attempt_sequences"] = sorted(attempt_sequences)
    if high_impact_reason is not None:
        fields["high_impact_reason"] = text(high_impact_reason, "Motivo del alto impacto", 600)
    if title is not None:
        fields["title"] = text(title, "Título de la solicitud", 200)
    if forecast_summary is not None:
        if not public:
            raise ValueError("La previsión pública requiere una convocatoria pública")
        fields["forecast_summary"] = text(forecast_summary, "Efecto previsto del aporte", 600)
    if branch_effects is not None:
        if type(branch_effects) is not dict or not branch_effects:
            raise ValueError("Indica el efecto por rama de la solicitud.")
        fields["branch_effects"] = {q: text(effect, "Efecto en la rama", 300)
                                    for q, effect in branch_effects.items()}
    with editing(project_id) as project:
        index = requests(project.pk)
        if request_id in index:
            current = index[request_id]["request"]
            if (current.event_id != event_id or current.data["category"] != category
                    or _normalize(current.data["need"]) != _normalize(need)):
                raise ValueError("La solicitud ya corresponde a otra necesidad")
        for case in index.values():
            row = case["request"]
            if (row.event_id == event_id and row.data["category"] == category
                    and _normalize(row.data["need"]) == _normalize(need)):
                # Una repetición puede omitir detalles de la petición original,
                # pero no cambiar su contrato ni volver pública una petición privada.
                if objection_sequence is not None and row.data.get("objection_sequence") != objection_sequence:
                    raise ValueError("La solicitud ya tiene otro fundamento")
                if attempt_sequences is not None and row.data.get("attempt_sequences") != fields["attempt_sequences"]:
                    raise ValueError("La solicitud ya tiene otras consultas previas")
                if high_impact_reason is not None and row.data.get("high_impact_reason") != high_impact_reason:
                    raise ValueError("La solicitud ya tiene otro criterio de impacto")
                if forecast_summary is not None and row.data.get("forecast_summary") != forecast_summary:
                    raise ValueError("La solicitud ya tiene otra previsión")
                if branch_effects is not None and row.data.get("branch_effects") != branch_effects:
                    raise ValueError("La solicitud ya tiene otros efectos por rama")
                if public and row.data["public"] and (
                    (form_id is not None and form_for(row.data) is not form_for(fields))
                    or (unit is not None and row.data.get("unit") != unit)
                ):
                    raise ValueError("La solicitud ya tiene otro formulario o unidad")
                return row
        require_active(project.pk)
        graph = snapshot(project.pk)
        origin = next((q for q, node in graph.nodes.items() if node["event_id"] == event_id), None)
        if origin is None:
            raise ValueError("La petición necesita una versión vigente")
        if objection_sequence is not None or attempt_sequences is not None:
            _check_references(graph, event_id, fields)
        if forecast_summary is not None or branch_effects is not None:
            view, _ = _public_availability(graph, index) if public else _availability(graph, index)
            consumers = [q for q, inputs in graph.requirements.items() if origin in inputs]
            if branch_effects and branch_effects.keys() - set(consumers):
                raise ValueError("El efecto requiere una rama que use este dato.")
            fields["forecast_scope"] = _forecast_scope(graph, view, origin, consumers)
        return append(project, event_id, kind="help.request", actor_id=actor_id, reason=need, data=fields)


def _case(project_id, request_id):
    case = requests(project_id).get(request_id)
    if not case:
        raise ValueError("Solicitud desconocida")
    return case


def public_calls(graph):
    return _public_calls(graph, requests(graph.project_id, until=graph.cut))


def work_context(graph):
    """Compartir un corte de disponibilidad y solicitudes públicas con la memoria de la sesión."""
    cases = requests(graph.project_id, until=graph.cut)
    view, _ = _availability(graph, cases)
    # Calcular antes de ocultar los identificadores para conservar el bloqueo de cada rama.
    public = {uid for uid, case in cases.items() if case["request"].data.get("public") is True}
    for row in view.values():
        row["requests"] = [uid for uid in row["requests"] if uid in public]
    return view, objection_links(cases)


def objection_links(cases):
    """Enlaces públicos por versión y publicación. Validar retira solo el enlace de esa solicitud."""
    links = {}
    for uid, case in cases.items():
        call = case["request"]
        number = call.data.get("objection_sequence")
        if call.data.get("public") is not True or type(number) is not int or not 0 < number < call.sequence:
            continue
        entry = links.setdefault(call.event_id, {}).setdefault(number, dict(help_requests=[], help_sequence=0))
        if not case["accepted"]:
            entry["help_requests"].append(uid)
        # Una pestaña abierta debe retirar el enlace después de la validación
        # sin contarla como otra publicación ni exponer movimientos privados.
        entry["help_sequence"] = max(entry["help_sequence"], (case["accepted"] or call).sequence)
    return links


def _public_calls(graph, cases):
    current = {v["event_id"] for v in graph.nodes.values()}
    return [item["request"] for item in cases.values()
            if item["request"].data.get("public") is True and item["request"].event_id in current
            and item["request"].sequence <= graph.cut and not _validated_at(item, graph.cut)]


def check_response(case, source, answers, *, retry_only=False):
    """Solo se puede recuperar una entrega pública con el mismo contenido y destino."""
    previous = next((row for row in case["responses"].values()
                     if source and row.data["source_id"] == str(source.pk)), None)
    if previous and "answers" not in previous.data and not answers:
        return previous, {}  # Comprobante anterior a los formularios por tipo.
    recorded = previous.data.get("answers") if previous else None
    clean = validate_answers(case["request"].data, answers if answers is not None else {}, recorded=recorded)
    if (retry_only and not previous) or (previous and recorded != clean):
        raise SourceInputError(
            "contribution_id", "El envío ya se registró con otro contenido. Abre un formulario nuevo.")
    return previous, clean


def _receive(project, request, actor, reason, data, review_pool):
    # La tarea comparte la identidad y la transacción de la respuesta.
    row = append(project, request.event_id, kind="help.response", actor_id=actor, reason=reason,
                 data=dict(data, validation_skill=validation.skill_for(request)))
    _offer_review(project, request, row, review_pool)
    return row


def _offer_review(project, request, row, review_pool, *, clarification=None):
    """Solo el anfitrión puede aportar ofertas y permisos para la versión recién guardada."""
    # En pausa se admite el aporte público. La consulta de ofertas, igual que la reserva,
    # espera a la reanudación y la tarea sigue disponible en el inventario.
    if review_pool is not None and review_mode(request.data) != "human" and not is_paused(project.pk):
        task = validation.task_for(row, request, clarification)
        try:
            candidates, permissions = review_pool(task)
            candidates = tuple(candidates)
        except TimeoutError:
            # Sin oferta confirmada se conserva la entrega pendiente. Los errores
            # de escritura sí deben revertir toda la recepción.
            candidates, permissions = (), frozenset()
        validation.assign(project.pk, task, candidates=candidates, permissions=permissions)


def respond(project_id, request_id, *, source_id, answers=None, retry_only=False, review_pool=None):
    with editing(project_id) as project:
        case = _case(project.pk, request_id)
        request = case["request"]
        if request.data.get("public") is not True:
            raise PermissionDenied("La solicitud no admite respuestas públicas")
        source = PublicSource.objects.filter(pk=source_id, event_id=request.event_id).first()
        if not source:
            raise ValueError("La fuente no pertenece a la versión solicitada")
        previous, clean = check_response(case, source, answers, retry_only=retry_only)
        if previous:
            return previous
        if case["accepted"]:
            raise ValueError("La petición ya fue atendida")
        if request.event_id not in {v["event_id"] for v in snapshot(project.pk).nodes.values()}:
            raise ValueError("La versión de la pregunta ya no está vigente")
        return _receive(project, request, "visitante", "Fuente recibida. Pendiente de verificación.",
                        dict(request_id=request_id, source_id=str(source.pk), answers=clean), review_pool)


def _actor(user):
    from servidor.administracion.proyectos import require_administrator
    if user is None:
        raise PermissionDenied("Se necesita acceso de gestión")
    return require_administrator(user)


def manage(project_id, request_id, *, user, expected, request_uid, revision, action, reason, responsible=None,
           response_sequence=None, evidence_sequence=None, missing_evidence=None, evidence_owner=None):
    """Registrar una decisión interna sin cambiar visibilidad, permisos ni usos."""
    actor = _actor(user)
    if type(action) is not str or action not in (*ACTIONS, *FOLLOW_UP) or type(revision) is not int:
        raise ValueError("Decisión inválida")
    text(reason, "Motivo", 4000)
    with editing(project_id) as project:
        require_active(project.pk)
        case = _case(project.pk, request_id)
        request = case["request"]
        _match_request(request, expected, request_uid)
        target = case["responsible"]
        if action == "delegate":
            target = text(responsible, "Responsable", 128).strip()
        elif action == "decline":
            target = None
        data = dict(request_id=request_id, action=action, revision=revision, responsible=target)
        if action in FOLLOW_UP:
            if type(response_sequence) is not int or type(evidence_sequence) is not int:
                raise ValueError("Falta la versión del aporte")
            data.update(response_sequence=response_sequence, evidence_sequence=evidence_sequence)
        if action == "intervene" and not request.data["public"]:
            data.update(missing_evidence=text(missing_evidence, "Prueba pendiente", 600).strip(),
                        evidence_owner=text(evidence_owner, "Responsable de conseguir la prueba", 128).strip())
            if not evidence_description(data["missing_evidence"]):
                raise ValueError("Indica qué prueba falta.")
        elif missing_evidence is not None or evidence_owner is not None:
            raise ValueError("Solo se identifica la prueba de una intervención privada.")
        if case["revision"] != revision:
            last = case["decisions"][-1] if case["decisions"] else None
            if (last and last.sequence == case["revision"] and last.actor_id == actor
                    and last.data == data and last.reason == reason):
                return last
            _check_revision(case, revision, evidence=evidence_sequence if action in FOLLOW_UP else 0)
        graph = snapshot(project.pk)
        if graph.nodes.get(request.event.question_id, {}).get("event_id") != request.event_id:
            raise CardChanged("La versión de la solicitud se archivó")
        if case["accepted"]:
            raise ValueError("La solicitud ya no está abierta")
        if not form_for(request.data):
            raise ValueError("No se puede comprobar esta versión del formulario.")
        if action == "decline" and not case["responsible"]:
            raise ValueError("La solicitud ya está sin responsable")
        if action in FOLLOW_UP:
            task = case["validations"].get(response_sequence)
            if not task or task.evidence_sequence != evidence_sequence:
                raise ValueError("La evidencia ha cambiado")
            selection = validation.selections(project.pk).get(task.target_version)
            if action != follow_up_action(case, response_sequence, actor, selection, int(time())):
                raise PermissionDenied("Esta versión no admite la intervención solicitada")
        return append(project, request.event_id, kind="help.management", actor_id=actor,
                      reason=reason, data=data)


def _branch_effect(graph, available, pending, request, q):
    """La explicación editorial solo vale para los requisitos y versiones previstos."""
    origin = request.event.question_id
    effect = request.data.get("branch_effects", {}).get(q)
    if (effect and not pending[origin] and not pending[q] and
            request.data.get("forecast_scope", {}).get(q) == _branch_scope(graph, available, origin, q)):
        return effect


def _public_cases(cases, cut):
    """Una espera sigue bloqueando, pero solo un permiso público permite anunciar un uso."""
    return {uid: item for uid, item in cases.items()
            if not _validated_at(item, cut) or item["request"].data.get("public") is True}


def _public_availability(graph, cases):
    return _availability(graph, _public_cases(cases, graph.cut))


def contribution_uses(graph, cases, accepted):
    """Mostrar solo usos expresos de este dictamen público en las versiones vigentes."""
    case = cases.get(accepted.data["request_id"])
    if not case or case["request"].data.get("public") is not True or case["accepted"] != accepted:
        return []
    uses = _current_uses(graph, accepted)
    if not uses:
        return []
    available, pending = _public_availability(graph, cases)
    branches = []
    for q in sorted(uses):
        effect = _branch_effect(graph, available, pending, case["request"], q)
        branches.append(dict(question=q, version=graph.nodes[q]["version"], effect=effect,
                             missing=available[q]["missing"], ready=available[q]["ready"]))
    return branches


def authorized_findings(source, cases, findings):
    """Un dictamen posterior no autoriza retroactivamente el uso de una respuesta pública."""
    responses = []
    decisions = []
    for case in cases.values():
        request = case["request"]
        if request.event_id != source.event_id or request.data["public"] is not True:
            continue
        for sequence, response in case["responses"].items():
            if response.data.get("source_id") != str(source.pk):
                continue
            responses.append(sequence)
            accepted = case["accepted"]
            if accepted and accepted.data["response_sequence"] == sequence and accepted.data["uses"]:
                decisions.append(accepted)
    if not responses:
        yield from findings  # Los aportes espontáneos no dependen de una solicitud.
        return
    first = min(responses)
    graphs = walk_cuts(source.event.project_id, [row.sequence for row in findings])
    for row, graph in zip(findings, graphs, strict=True):
        if row.sequence < first or any(
            decision.sequence < row.sequence and _current_uses(graph, decision)
            for decision in decisions
        ):
            yield row


def private_cases(project_id, *, user, until=None, include_public=False):
    """Solo para administración. Conservar también expedientes de preguntas archivadas."""
    actor = _actor(user)
    graph = snapshot(project_id, until=until)
    state = project_state(project_id, until=graph.cut)
    return _cards(graph, actor, include_public, historical=until is not None, instant=int(time()),
                  paused=state == "paused", finished=state == "finished")


def open_cases(graph, *, user, instant):
    """Expedientes del inicio, con las mismas acciones que ofrece la ficha privada."""
    cards = _cards(graph, _actor(user), True, historical=False, instant=instant,
                   paused=is_paused(graph.project_id, until=graph.cut))
    return [card for card in cards if card["current"] and not card["accepted"]]


def _cards(graph, actor, include_public, *, historical, instant, paused, finished=False):
    from servidor.administracion.observatorio import review_measurements

    project_id = graph.project_id
    cases = requests(project_id, until=graph.cut)
    available, open_by = _availability(graph, cases)
    reasons = {(row.data.get("source_event"), row.data.get("target_event")): row.reason
               for row in graph.changes if row.kind == "tree.requires"}
    selections = validation.selections(project_id, until=graph.cut)
    records = timeline(project_id, until=graph.cut)
    measurements = review_measurements(records, (row for case in cases.values() for row in case["assessment_history"]))
    titles = dict(records.filter(kind="trial.translation", data__language=get_language())
                  .values_list("event_id", "data__text"))
    if historical and graph.cut:
        instant = int(records.last().occurred_at.timestamp())
    cards = []
    for item in cases.values():
        request = item["request"]
        if not include_public and request.data.get("public") is not False:
            continue
        question = request.event.question_id
        current = graph.nodes.get(question, {}).get("event_id") == request.event_id
        consumers = sorted(q for q, links in graph.requirements.items() if current and question in links)
        authorized = authorized_consumers(graph, item)
        remaining = [q for q in consumers if q not in authorized]
        branches = [private_branch(graph, request, q, q not in remaining, available, open_by, titles, reasons,
                                    _branch_effect(graph, available, open_by, request, q) if q not in remaining else None)
                    for q in consumers]
        form = form_for(request.data)
        editable = current and not (paused or finished or historical) and form is not None
        entries, pending = case_responses(item, actor, current, editable, remaining, selections, instant)
        assessments = [row for row in item["assessment_history"] if row.kind in ("help.opinion", "help.review")]
        history = case_history(item)
        status = case_status(item, current, pending)
        opened = current and not finished and not item["accepted"]
        unassigned = opened and not item["responsible"]
        actions = ()
        if editable and opened:
            actions = [(key, gettext_noop("Asignar responsable") if unassigned and key == "delegate" else label)
                       for key, label in ACTIONS.items() if not unassigned or key != "decline"]
        # El relevo entre responsables no reinicia la espera de la solicitud.
        waiting_until = datetime.fromtimestamp(instant, UTC) if opened else None
        cards.append(dict(request=request, question=question, current=current, consumers=consumers,
                          branches=branches, pending=pending, received=bool(item["responses"]),
                          authorized_count=len(authorized),
                          interventions=[p for p in pending if p.get("intervention")],
                          status=status, paused=paused, finished=finished,
                          waiting_until=waiting_until, unassigned=unassigned,
                          just_opened=opened and (waiting_until - request.occurred_at).total_seconds() < 60,
                          next_actor=next_actor(status, unassigned) if editable else None,
                          verification_label=(gettext_noop("Verifica la cotización")
                                              if form and form.skill == "cost_analysis"
                                              else gettext_noop("Verifica la respuesta")),
                          disputed=current and blocked_by_dispute(item),
                          form=form, specialty=SPECIALTIES.get(form.skill) if form else None,
                          actions=actions,
                          accepted=item["accepted"], responses=[] if request.data["public"] else entries,
                          entries=entries, token=str(uuid4()), history=history,
                          other_movements=len(history) - len(item["decisions"]) - len(assessments),
                          assessments=assessments, usage=review_totals(assessments, measurements),
                          grants=item["grants"], remaining=remaining, revision=item["revision"],
                          original_responsible=not any(d.data.get("action") in ("delegate", "decline")
                                                       for d in item["decisions"]),
                          responsible=item["responsible"], decisions=item["decisions"]))
    return cards


def _private(request, expected, request_uid):
    if request.data.get("public") is not False:
        raise PermissionDenied("Este canal solo admite expedientes privados")
    _match_request(request, expected, request_uid)


def _match_request(request, expected, request_uid):
    if type(expected) is not int or expected != request.sequence or str(request.pk) != request_uid:
        raise ValueError("La versión de la solicitud no coincide")


def respond_private(project_id, request_id, *, user, expected, request_uid, token, response, review_pool=None,
                    revision=None):
    """Guardar la respuesta interna sin crear una fuente pública ni una convocatoria."""
    actor = _actor(user)
    if type(token) is not str or str(UUID(token)) != token:
        raise ValueError("Falta la referencia de envío")
    data = dict(request_id=request_id, token=token, response=text(response, "Respuesta interna", 4000))
    with editing(project_id) as project:
        require_active(project.pk)
        case = _case(project.pk, request_id)
        request = case["request"]
        _private(request, expected, request_uid)
        for row in case["responses"].values():
            if row.data.get("token") == token:
                if row.actor_id != actor or any(row.data.get(k) != v for k, v in data.items()):
                    raise ValueError("Esta referencia corresponde a otra respuesta")
                return row
        if revision is not None:
            _check_revision(case, revision)
        if request.event_id not in {n["event_id"] for n in snapshot(project.pk).nodes.values()}:
            raise CardChanged("La versión de la solicitud se archivó")
        if case["accepted"]:
            raise ValueError("La solicitud ya no está abierta")
        return _receive(project, request, actor, "Respuesta privada pendiente de verificación", data, review_pool)


def clarify_private(project_id, request_id, *, user, expected, request_uid, revision, response_sequence,
                    response_uid, evidence_sequence, review_uid, response, review_pool=None):
    """Cada petición admite una versión completa de la cuenta que hizo la entrega."""
    actor = _actor(user)
    if any(type(number) is not int for number in (revision, response_sequence, evidence_sequence)):
        raise ValueError("Falta la versión de la respuesta.")
    data = dict(request_id=request_id, revision=revision, response_sequence=response_sequence,
                response_id=response_uid, evidence_sequence=evidence_sequence, review_id=review_uid,
                response=text(response, "Respuesta corregida", 4000))
    with editing(project_id) as project:
        require_active(project.pk)
        case = _case(project.pk, request_id)
        request = case["request"]
        _private(request, expected, request_uid)
        original = case["responses"].get(response_sequence)
        if not original or str(original.pk) != response_uid:
            raise ValueError("Comprueba la respuesta original.")
        if actor != original.actor_id:
            raise PermissionDenied("Solo puede corregir la respuesta quien la aportó.")
        # El identificador de la petición sirve también de comprobante para un reintento.
        for saved in case["assessment_history"]:
            if saved.kind == "help.clarification" and saved.data.get("review_id") == review_uid:
                if saved.actor_id == actor and all(saved.data.get(k) == v for k, v in data.items()):
                    return saved
                raise CardChanged("La aclaración ya se recibió.")
        _check_revision(case, revision, evidence=evidence_sequence)
        if request.event_id != snapshot(project.pk).nodes.get(request.event.question_id, {}).get("event_id"):
            raise CardChanged("La versión de la solicitud se archivó")
        review = case["reviews"].get(response_sequence)
        task = case["validations"].get(response_sequence)
        if (case["accepted"] or not review or str(review.pk) != review_uid
                or not task or task.evidence_sequence != evidence_sequence
                or not review.data.get("pending_criterion") or not form_for(request.data)):
            raise ValueError("No hay una aclaración pendiente para esta versión.")
        data["criterion"] = review.data["pending_criterion"]
        correction = append(project, request.event_id, kind="help.clarification", actor_id=actor,
                            reason="Versión corregida para revisión independiente.", data=data)
        _offer_review(project, request, original, review_pool, clarification=correction)
        return correction


def provide_evidence(project_id, request_id, *, user, expected, request_uid, revision, response_sequence,
                     response_uid, evidence_sequence, intervention_uid, reference, evidence, review_pool=None):
    """La intervención identifica un único anexo de la versión objetada y su solicitud de revisión."""
    actor = _actor(user)
    if any(type(value) is not int for value in (revision, response_sequence, evidence_sequence)):
        raise ValueError("Falta la versión de la respuesta.")
    with editing(project_id) as project:
        require_active(project.pk)
        case = _case(project.pk, request_id)
        request = case["request"]
        _private(request, expected, request_uid)
        if request.event_id != snapshot(project.pk).nodes.get(request.event.question_id, {}).get("event_id"):
            raise CardChanged("La versión de la solicitud se archivó")
        target = dict(response_sequence=response_sequence, response_id=response_uid,
                      evidence_sequence=evidence_sequence, intervention_id=intervention_uid)
        submission = dict(revision=revision, reference=reference, evidence=evidence)
        saved = case["proofs"].get(response_sequence)
        if saved:
            if saved.actor_id != actor:
                raise PermissionDenied
            # La plaza ya apunta al anexo. Cotejar el destino original con el
            # comprobante antes de consultar ofertas o la revisión actual.
            if any(saved.data[key] != value for key, value in target.items()):
                raise ValueError("La petición no corresponde a esta versión.")
            if any(saved.data[key] != value for key, value in submission.items()):
                raise CardChanged("La prueba ya se recibió.")
            return saved
        data = _proof_data(case, actor, **target, **submission)
        row = append(project, request.event_id, kind="help.evidence", actor_id=actor,
                     reason="Prueba recibida para revisión independiente", data=data)
        response = case["responses"][response_sequence]
        if review_pool is None:
            validation.assign(project.pk, validation.task_for(response, request, row), candidates=())
        else:
            _offer_review(project, request, response, review_pool, clarification=row)
        return row


def _assessment(project, case, response, task, data, reviewer, excerpts, contrast, dispute):
    """Aplicar la política del encargo a la versión reconstruida bajo bloqueo."""
    request = case["request"]
    seq = response.sequence
    mode = review_mode(request.data)
    opinions = case["opinions"].get(seq, [])
    high = bool(request.data.get("high_impact_reason"))
    if mode == "human" and (reviewer is not None or request.data["public"]):
        raise PermissionDenied("La decisión está reservada a una persona.")
    if reviewer is None and (high or opinions or dispute or mode in ("contrast", "reproduce")
                             or seq in case["documents"]):
        raise PermissionDenied("Se necesita una sesión independiente para este contraste.")
    if task:
        data.update(target_version=task.target_version, evidence_sequence=task.evidence_sequence)
    if mode == "reproduce":
        calculation = validation.calculation_for(project.pk, task, data["reservation_id"], case=case)
        data["calculation"] = calculation.sequence
    if not data["accepted"] and not dispute:
        if opinions and opinions[-1].data["stage"] == "intervention":
            raise PermissionDenied("La discrepancia requiere intervención humana.")
        if excerpts is not None or contrast is not None:
            raise ValueError("Una aclaración no acredita pruebas superadas.")
        if opinions and not (data.get("pending_fields") or data.get("pending_criterion")):
            raise ValueError("Identifica el dato pendiente o documenta la discrepancia.")
        return "help.review"

    if request.data["public"]:
        source = PublicSource.objects.get(pk=response.data["source_id"], event_id=request.event_id)
        if data["accepted"] and not response_document(case, response, source):
            raise ValueError("Falta el enlace al documento")
        original, originals = _source_evidence(case, response, source)
    else:
        original = validation.private_response(case, response)
        originals = (original,)
        data["response_id"] = str(response.pk)
    form = form_for(request.data)
    data["checks"] = source_checks(form, original, excerpts, required=reviewer is not None)
    answers = case["current_answers"].get(seq, {})
    if mode == "contrast":
        data["contrast"] = checked_contrast(request.data, answers, contrast, originals, dispute=dispute,
                                            excerpts=excerpts)
    elif contrast is not None:
        raise ValueError("Este formulario no pide un contraste experimental.")
    if mode == "reproduce" and not dispute:
        check_mean(calculation.data["inputs"], answers["result"])

    # Una repetición de la última valoración se compara con el mismo historial.
    if opinions and opinions[-1].data["reservation_id"] == data.get("reservation_id"):
        opinions = opinions[:-1]
    if opinions and opinions[-1].data["stage"] == "intervention":
        raise PermissionDenied("La discrepancia requiere intervención humana.")
    if high or opinions or dispute:
        operator = reviewer.operator_id
        if not operator or any(r.actor_id == reviewer.session.agent_id or r.data["operator_id"] == operator
                               for r in opinions):
            raise PermissionDenied("Se necesita otro revisor y otro operador acreditado.")
        data.update(operator_id=operator, dispute=dispute, previous_opinions=[r.sequence for r in opinions])
        data["stage"] = next_stage(request.data, opinions, dispute)
        if data["stage"] != "validated":
            data["proposed_uses"], data["uses"] = data["uses"], {}
            data["accepted"] = False
            return "help.opinion"
    return "help.review"


def _destinations(graph, request, consumers, targets, revision, *, retry=False):
    """El panel identifica las versiones consultadas. El servidor comprueba cada enlace."""
    origin = request.event.question_id
    if graph.nodes.get(origin, {}).get("event_id") != request.event_id:
        if revision is not None and type(revision) is int and revision >= request.sequence:
            raise CardChanged("La versión de la solicitud se archivó")
        raise ValueError("La solicitud necesita revisar su vigencia")
    uses = {}
    for q in consumers:
        if origin in graph.requirements.get(q, ()):
            node = graph.nodes[q]
        elif retry and q in graph.archived:
            # Una fusión permite recuperar el comprobante, nunca conceder otro uso al alias.
            node = graph.archived[q]
        else:
            raise ValueError("La pregunta no usa este requisito")
        # El servicio de ensayo original solo nombraba preguntas en su primera versión.
        if targets is None and (revision is not None or node["version"] != 1):
            raise ValueError("Identifica la versión de cada destino")
        uses[q] = node["event_id"]
    if targets is not None and targets != uses:
        raise ValueError("Comprueba las versiones de las preguntas seleccionadas")
    return uses


def verify(project_id, request_id, *, actor_id=None, response_sequence, accepted, reason,
           consumers, user=None, expected=None, request_uid=None, response_uid=None,
           revision=None, pending_fields=None, clarification_sequence=None, reviewer=None, reservation_id=None,
           permissions=frozenset(), now=None, excerpts=None, contrast=None, dispute=False, targets=None,
           excerpt_values=None, pending_criterion=None):
    """Una valoración puede requerir otra. Solo la validación final habilita usos expresos."""
    if (type(response_sequence) is not int or type(accepted) is not bool
            or type(dispute) is not bool or dispute and (accepted or pending_fields is not None)
            or type(consumers) is not list or any(type(q) is not str for q in consumers)
            or len(set(consumers)) != len(consumers) or (not accepted and consumers)):
        raise ValueError("Dictamen o usos inválidos")
    with editing(project_id) as project:
        require_active(project.pk)
        case = _case(project.pk, request_id)
        request = case["request"]
        if reviewer is not None:
            if user is not None or actor_id is not None or (not request.data["public"] and consumers):
                raise PermissionDenied("La asignación no autoriza usos privados ni otra identidad")
            actor_id = reviewer.session.agent_id
        elif request.data.get("public") is not True:
            actor_id = _actor(user)
            _private(request, expected, request_uid)
        else:
            from servidor.agentes.models import FounderEvent
            text(actor_id, "Autor de la revisión", 128)
            if actor_id != actor_id.strip() or FounderEvent.owns_identity(actor_id):
                raise PermissionDenied("Se requiere verificación independiente")
        if request.data.get("public") is not True:
            text(reason, "Motivo de revisión", 4000)
        if actor_id in (request.actor_id.strip(), "visitante"):
            raise PermissionDenied("Se requiere verificación independiente")
        response = case["responses"].get(response_sequence)
        if response is None:
            raise ValueError("No hay respuesta para ese dictamen")
        if response.actor_id == actor_id:
            raise PermissionDenied("Otra persona debe verificar la respuesta")
        if response_sequence in case["proofs"]:
            raise PermissionDenied("La revisión del anexo no resuelve la objeción.")
        latest = case["clarifications"].get(response_sequence)
        if request.data.get("public") is False and reviewer is None:
            if str(response.pk) != response_uid:
                raise ValueError("La referencia no corresponde a esta respuesta")
            if latest and revision is not None and revision != case["revision"]:
                if clarification_sequence != latest.sequence:
                    _check_revision(case, revision, evidence=response_sequence)
        task = case["validations"].get(response_sequence)
        if task:
            validation.authorize(project.pk, task, response, request, reviewer=reviewer,
                                 reservation_id=reservation_id, permissions=permissions, now=now)
        elif reviewer is not None or reservation_id is not None:
            raise PermissionDenied("Falta la tarea de esta versión")
        if (clarification_sequence is not None and type(clarification_sequence) is not int
                or clarification_sequence != (latest.sequence if latest else None)):
            raise ValueError("La revisión debe identificar la última aclaración.")
        if pending_criterion is not None:
            form = form_for(request.data)
            if (request.data["public"] or accepted or dispute or not task or not form
                    or type(pending_criterion) is not int or not 1 <= pending_criterion <= len(form.criteria)
                    or reviewer is None and revision is None):
                raise ValueError("Elige un criterio pendiente de la respuesta privada.")
        if latest and not request.data["public"] and reviewer is None and revision is None:
            raise PermissionDenied("Se requiere una revisión de la nueva versión.")
        if pending_fields is not None:
            if accepted or request.data["public"] is not True:
                raise ValueError("Solo se puede pedir una aclaración de una respuesta pública pendiente.")
            current = case["current_answers"].get(response_sequence, {})
            fields = clarification_fields(request.data, current, pending_fields)
            if excerpt_values is not None:
                source = PublicSource.objects.get(pk=response.data["source_id"], event_id=request.event_id)
                excerpt_discrepancies(fields, current, source.passage, excerpt_values)
        elif excerpt_values is not None:
            raise ValueError("El dato del extracto solo acompaña a una petición de aclaración.")
        if accepted:
            _check_clarified_answers(case, response_sequence)
        uses = _destinations(snapshot(project.pk), request, consumers, targets, revision)
        data = dict(request_id=request_id, response_sequence=response_sequence, accepted=accepted, uses=uses)
        if revision is not None:
            if (user is None or request.data["public"] or type(revision) is not int or revision < 1
                    or accepted and not excerpts):
                raise ValueError("Comprueba la revisión de la ficha y las pruebas")
            data["revision"] = revision
        if reviewer is not None:
            data.update(reservation_id=reservation_id, independence=validation.independence_record(reviewer))
        if latest:
            data["clarification_sequence"] = latest.sequence
        if not request.data["public"] and (latest or pending_criterion is not None):
            data["response_id"] = str(response.pk)
        if pending_criterion is not None:
            data["pending_criterion"] = form.criteria[pending_criterion - 1]
        if request.data.get("public") is True:
            data["source_id"] = response.data["source_id"]
            if pending_fields is not None:
                data["pending_fields"] = pending_fields
                if excerpt_values is not None:
                    data["excerpt_values"] = dict(excerpt_values)
        kind = _assessment(project, case, response, task, data, reviewer, excerpts, contrast, dispute)
        previous = case["reviews"].get(response_sequence)
        opinions = case["opinions"].get(response_sequence, [])
        if opinions and opinions[-1].data["reservation_id"] == reservation_id:
            previous = opinions[-1]
        if previous and (previous.kind, previous.actor_id, previous.reason, previous.data) == (
                kind, actor_id, reason, data):
            return previous
        if revision is not None:
            _check_revision(case, revision, evidence=response_sequence)
        if previous or case["accepted"]:
            raise ValueError("Ya se registró un dictamen")
        if data["accepted"] and blocked_by_dispute(case):
            raise ValueError("La solicitud conserva una discrepancia decisiva pendiente.")
        return append(project, request.event_id, kind=kind,
                      actor_id=actor_id, reason=reason, data=data)


def extend_private(project_id, request_id, *, user, expected, request_uid, response_uid, consumers, reason,
                   response_sequence=None, revision=None, targets=None, clarification_sequence=None):
    """Habilitar usos adicionales sin reescribir la revisión ni hacer público el insumo."""
    actor = _actor(user)
    if (type(consumers) is not list or not consumers or any(type(q) is not str for q in consumers)
            or len(consumers) != len(set(consumers))):
        raise ValueError("Elige al menos un uso pendiente")
    text(reason, "Motivo de la ampliación", 4000)
    with editing(project_id) as project:
        require_active(project.pk)
        case = _case(project.pk, request_id)
        request = case["request"]
        _private(request, expected, request_uid)
        accepted = case["accepted"]
        if not accepted:
            raise ValueError("Todavía no hay un insumo validado")
        answer = case["responses"][accepted.data["response_sequence"]]
        if response_sequence is not None and (type(response_sequence) is not int or response_sequence != answer.sequence):
            raise ValueError("La versión de la respuesta no coincide")
        if str(answer.pk) != response_uid or actor in (request.actor_id.strip(), answer.actor_id.strip()):
            raise PermissionDenied("Se necesita verificación independiente de la respuesta validada")
        if (clarification_sequence is not None and type(clarification_sequence) is not int
                or clarification_sequence != accepted.data.get("clarification_sequence")):
            raise ValueError("Identifica la versión validada de la respuesta.")
        graph = snapshot(project.pk)
        uses = _destinations(graph, request, consumers, targets, revision, retry=True)
        for previous in case["grants"]:
            if (previous.actor_id == actor and previous.reason == reason
                    and previous.data["accepted"] == accepted.sequence
                    and previous.data.get("revision") == revision
                    and previous.data["uses"] == uses):
                return previous
        if revision is not None:
            _check_revision(case, revision, evidence=accepted.sequence)
        if not form_for(request.data):
            raise ValueError("No se puede comprobar esta versión del formulario.")
        if not graph.archived.keys().isdisjoint(uses) or not _uses(case).isdisjoint(uses.items()):
            raise ValueError("Elige únicamente usos nuevos de ramas vigentes")
        data = dict(request_id=request_id, accepted=accepted.sequence, uses=uses)
        if clarification_sequence is not None:
            data["clarification_sequence"] = clarification_sequence
        if revision is not None:
            data["revision"] = revision
        return append(project, request.event_id, kind="help.use", actor_id=actor, reason=reason, data=data)


def availability(project_id, *, until=None, graph=None):
    """Disponibilidad de insumos para trabajar, separada del estado científico."""
    if graph is None:
        graph = snapshot(project_id, until=until)
    elif graph.project_id != project_id or (until is not None and graph.cut != until):
        raise ValueError("El grafo debe corresponder al mismo proyecto y corte")
    view, _ = _availability(graph, requests(project_id, until=graph.cut))
    return view


def planner_context(graph):
    """Explicar las esperas del panel sin copiar solicitudes ni identificar a sus autores."""
    inputs, local = _availability(graph, requests(graph.project_id, until=graph.cut))
    state = project_state(graph.project_id, until=graph.cut)
    branches = {}
    for key, item in inputs.items():
        causes = []
        if item["missing"]:
            causes.append("requirements")
        if local[key]:
            causes.append("local_intervention")
        if set(item["requests"]) - local[key]:
            causes.append("upstream_intervention")
        # Una solicitud heredada es contexto. Solo la regla de disponibilidad bloquea.
        branches[key] = dict(ready=item["ready"], missing=item["missing"], causes=causes)
    action = None
    if state == "paused":
        action = dict(action="resume_project")
    elif state == "active":
        for code, affected in (("review_request", local),
                               ("complete_requirements", {q: row["missing"] for q, row in inputs.items()})):
            origin = min((q for q in affected if affected[q]), default=None, key=lambda q: (len(q), q))
            if origin:
                action = dict(action=code, question=origin)
                break
    return dict(state=state, branches=branches, pending_action=action)


def market_context(graph):
    """Los permisos privados habilitan trabajo sin anunciarse en el orden de las sugerencias."""
    cases = requests(graph.project_id, until=graph.cut)
    ready, _ = _availability(graph, cases)
    visible = _public_cases(cases, graph.cut)
    public = ready if len(visible) == len(cases) else _availability(graph, visible)[0]
    return ready, Counter(q for branch in public.values() for q in branch["missing"])


def tree_availability(graph, affected):
    """Prever el efecto de una sola convocatoria sobre sus usos directos."""
    cases = requests(graph.project_id, until=graph.cut)
    view, pending = _availability(graph, _public_cases(cases, graph.cut), show_uses=True)
    calls = _public_calls(graph, cases)
    public = {call.data["request_id"] for call in calls}
    links = objection_links(cases)
    for question, row in view.items():
        row["objection_links"] = links.get(graph.nodes[question]["event_id"], {})
        row["requests"] = [uid for uid in row["requests"] if uid in public]
    for call in calls:
        origin = call.event.question_id
        consumers = sorted({q for q in affected.get(origin, ()) if origin in graph.requirements.get(q, ())})
        # El árbol solo necesita los nombres de los requisitos pendientes.
        # No exponer qué otra solicitud impide descontar el origen.
        clears_origin = len(pending[origin]) == 1
        call.impact = [(q, [p for p in view[q]["missing"] if p != origin or not clears_origin])
                       for q in consumers]
        # El resumen editorial nunca decide el desbloqueo. Si cambian los
        # requisitos, sus versiones o las esperas, usar la previsión calculada.
        call.forecast_summary = None
        if (clears_origin and call.data.get("forecast_summary")
                and not any(pending[q] for q in consumers)
                and call.data.get("forecast_scope") == _forecast_scope(graph, view, origin, consumers)):
            call.forecast_summary = call.data["forecast_summary"]
    return view, calls


def _availability(graph, cases, *, show_uses=False):
    open_by_question = {qid: set() for qid in graph.nodes}
    satisfied = set()
    uses = {}
    by_event = {v["event_id"]: k for k, v in graph.nodes.items()}
    for uid, case in cases.items():
        origin = by_event.get(case["request"].event_id)
        if origin is None or case["request"].sequence > graph.cut:
            continue
        if not _validated_at(case, graph.cut):
            open_by_question[origin].add(uid)
        else:
            consumers = authorized_consumers(graph, case)
            if show_uses and case["request"].data.get("public") is True:
                uses.setdefault(origin, {})[uid] = consumers
            satisfied.update((consumer, origin) for consumer in consumers)
    links = {q: set(graph.children[q]) | set(graph.requirements[q]) for q in graph.nodes}
    view = {}
    for q in TopologicalSorter(links).static_order():
        active = set(open_by_question[q])
        for child in links[q]:
            active.update(view[child]["requests"])
        missing = [p for p in graph.requirements[q] if (q, p) not in satisfied or open_by_question[p]]
        view[q] = dict(missing=missing, requests=sorted(active), ready=not missing and not open_by_question[q])
        if show_uses:
            view[q]["validated_uses"] = uses.get(q, {})
    return view, open_by_question


def require_ready(project_id, event_id):
    """Exigir disponibilidad y devolver el corte y las versiones de sus insumos."""
    graph = snapshot(project_id)
    key = next((k for k, n in graph.nodes.items() if n["event_id"] == event_id), None)
    if key is None or not availability(project_id, graph=graph)[key]["ready"]:
        raise PermissionDenied("La tarea sigue esperando un requisito de la pregunta")
    return graph.cut, graph.input_versions(key)
