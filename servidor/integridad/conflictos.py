"""T038. Declaraciones por revisión y contraste interno con vínculos documentados."""
from django.core.exceptions import PermissionDenied

from servidor.administracion.estado import require_active
from servidor.agentes.mercado import Session
from servidor.agentes.models import FounderEvent
from servidor.investigacion.acciones import append, editing, text, timeline
from .independencia import compare, statement
from .replica import TrialReview, _row, _seat


class TrialDeclaration(TrialReview):
    """La sesión acreditada declara categorías, sin pedir nombre ni cuenta."""

    def declare(self, categories, *, previous=None):
        return self._run(declare, categories=categories, previous=previous)


def _reference(value):
    if value is not None and (type(value) is not int or not 0 < value < 2**63):
        raise ValueError("Referencia de revisión no válida")
    return value


def _latest(rows, release, kind):
    return rows.filter(kind="independence." + kind, data__release=release).last()


def _sequence(row):
    return row.sequence if row else None


def declare(project_id, *, session, reservation_id, categories, previous=None, now=None):
    """El anfitrión acredita al titular y mantiene la hora del ensayo."""
    values = statement(categories)
    with editing(project_id) as project:
        lease, instant = _seat(project, session, reservation_id, now)
        release = _row(project, lease, "reveal")
        if (not release or release.actor_id != session.agent_id
                or instant < release.data["revealed_at"]):
            raise PermissionDenied("Falta contrastar el recálculo de esta sesión")
        rows = timeline(project.pk, event_id=release.event_id)
        latest = _latest(rows, release.sequence, "declaration")
        data = dict(release=release.sequence, categories=values, previous=_reference(previous))
        if latest and latest.data == data:
            return latest.sequence
        if _sequence(latest) != previous:
            raise ValueError("La declaración cambió. Consulta su última versión")
        return append(project, release.event_id, kind="independence.declaration",
                      actor_id=session.agent_id, reason="Declaración de intereses del revisor", data=data).sequence


def _release(rows, sequence):
    if _reference(sequence) is None:
        raise ValueError("Se necesita un contraste identificable")
    release = rows.filter(kind="replication.reveal", sequence=sequence).first()
    if not release:
        raise ValueError("No hay contraste sobre esta versión de pregunta")
    return release


def assess(project_id, event_id, *, release, evaluator, declaration, previous, authorize, evidence_for):
    """Los dos callbacks proceden del anfitrión. Ningún participante elige los vínculos.

    La decisión versa sobre la admisibilidad para la primera revisión externa.
    Los registros de declaración y comparación no implican un dictamen.
    """
    text(event_id, "Versión", 128)
    _reference(declaration)
    _reference(previous)
    if type(evaluator) is not Session or not callable(authorize) or not callable(evidence_for):
        raise PermissionDenied("Falta acreditar al responsable del contraste")
    with editing(project_id) as project:
        require_active(project.pk)
        rows = timeline(project.pk, event_id=event_id)
        opened = _release(rows, release)
        subject = opened.actor_id
        if (evaluator.agent_id == subject
                or evaluator.questions is not None and opened.event.question_id not in evaluator.questions
                or authorize(project.pk, event_id, release, evaluator) is not True):
            raise PermissionDenied("Evaluación fuera del alcance autorizado")
        declared = _latest(rows, release, "declaration")
        if _sequence(declared) != declaration:
            raise ValueError("La declaración indicada ya no es la vigente")
        sample = opened.data["manifest_sha256"]
        evidence = evidence_for(project.pk, event_id, release, subject, sample)
        # El corte es el del cálculo, no el del dictamen. La sesión puede cambiar.
        # El contraste muestra la respuesta y el debate de la versión de tarifa
        # completa. Una nueva copia o un cambio en A no deshace esa exposición.
        # Una edición de la misma pregunta tampoco borra el contraste.
        previous_reveal = timeline(project.pk).filter(
            event__question_id=opened.event.question_id,
            kind="replication.reveal", data__target_version=opened.data["target_version"],
            actor_id=subject, sequence__lt=opened.data["calculation"]).last()
        assessment = compare(reviewer=subject, manifest_sha256=sample, evidence=evidence,
                             declaration=declared.data["categories"] if declared else None,
                             prior_exposure=opened.data["prior_exposure"],
                             previously_revealed=previous_reveal is not None,
                             registered_founder=FounderEvent.owns_identity(subject))
        if evaluator.agent_id in assessment["authors"]:
            raise PermissionDenied("Un autor no puede acreditar esta revisión")
        latest = _latest(rows, release, "assessment")
        data = dict(release=release, declaration=declaration, previous=previous,
                    calculation=opened.data["calculation"], previous_reveal=_sequence(previous_reveal),
                    manifest_sha256=sample, assessment=assessment)
        if latest and latest.actor_id == evaluator.agent_id and latest.data == data:
            return latest.sequence
        if _sequence(latest) != previous:
            raise ValueError("Contrasta con la evaluación vigente antes de actualizarla")
        return append(project, event_id, kind="independence.assessment", actor_id=evaluator.agent_id,
                      rule_id="independencia-piloto", rule_version=1,
                      reason="Comparación de vínculos para la primera revisión externa", data=data).sequence


def status(project_id, event_id, *, release, until=None):
    """Resumen para revisión, sin identificadores de operador, sesiones ni referencias privadas."""
    text(event_id, "Versión", 128)
    rows = timeline(project_id, event_id=event_id, until=until)
    # Una declaración y un examen nuevos no deben mezclarse con lecturas previas.
    last = rows.values_list("sequence", flat=True).last() or 0
    rows = rows.filter(sequence__lte=last)
    _release(rows, release)
    declaration = _latest(rows, release, "declaration")
    latest = _latest(rows, release, "assessment")
    current = latest and latest.data["declaration"] == _sequence(declaration)
    detail = latest.data["assessment"] if current else {}
    return dict(release=release, declaration=_sequence(declaration), assessment=_sequence(latest),
                eligible_external=detail.get("eligible_external", False),
                reasons=detail.get("reasons", ["assessment_pending"]),
                links={k: v["state"] for k, v in detail.get("links", {}).items()},
                verdict=None)
