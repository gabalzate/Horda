"""T018. Expedientes de conducta del ensayo, separados del dictamen científico."""

from dataclasses import dataclass
from datetime import UTC, datetime

from django.core.exceptions import PermissionDenied

from servidor.agentes.publicaciones import PUBLICATIONS as _CHANNEL
from servidor.investigacion.acciones import append, editing, text, timeline
from .proyectos import require_administrator


@dataclass(frozen=True, eq=False)
class TrialAgent:
    actor_id: str


# Solo el proceso interno entrega estas referencias. Los nombres, atributos
# o copias enviados por un visitante nunca acreditan un rol ni una identidad.
MODERATORS = (TrialAgent("Roble"), TrialAgent("Pino"))
PARTICIPANT = TrialAgent("Vega")
_AGENTS = (*MODERATORS, PARTICIPANT)
_PARTICIPATION = ("round.initial", "round.comment", *_CHANNEL)


def _identity(agent, allowed=_AGENTS):
    if not any(agent is member for member in allowed):
        raise PermissionDenied("Identidad de ensayo sin acreditar")
    return agent.actor_id


def _record(project, incident, previous, action, actor, reason, **data):
    return append(project, incident.event_id, kind=f"moderation.{action}", actor_id=actor,
                  reason=reason, rule_id=incident.rule_id, rule_version=incident.rule_version,
                  data={"incident": incident.sequence, "previous": previous.sequence,
                        "subject": incident.data["subject"], **data})


def _case(project, case_id, expected):
    if type(case_id) is not int or case_id <= 0:
        raise ValueError("Expediente inválido")
    records = timeline(project.pk)
    incident = records.filter(sequence=case_id, kind="moderation.incident").first()
    last = records.filter(kind__startswith="moderation.", data__incident=case_id).last()
    states = (expected,) if isinstance(expected, str) else expected
    if not incident or not last or last.kind not in {f"moderation.{s}" for s in states}:
        raise ValueError("El expediente no admite esta operación")
    return incident, last


def _conflicts(project, incident):
    # En el ensayo, la controversia abarca todo el debate de esta versión.
    rows = timeline(project.pk, event_id=incident.event_id).filter(kind__in=_PARTICIPATION)
    return {incident.actor_id, incident.data["subject"], *rows.values_list("actor_id", flat=True)}


def _route(project, incident, previous):
    if incident.data["serious"]:
        return _record(project, incident, previous, "escalated", "sistema", "Caso grave")
    conflicts = _conflicts(project, incident)
    excluded = set(timeline(project.pk).filter(
        kind="moderation.recused", data__incident=incident.sequence,
    ).values_list("data__moderator", flat=True))
    for agent in MODERATORS:
        if agent.actor_id in excluded:
            continue
        if agent.actor_id not in conflicts:
            return _record(project, incident, previous, "assigned", "sistema",
                           "Revisión ordinaria", moderator=agent.actor_id)
        previous = _record(project, incident, previous, "recused", "sistema",
                           "Participó en la controversia", moderator=agent.actor_id)
    return _record(project, incident, previous, "escalated", "sistema", "Sin relevo apto")


def report(project_id, event_id, *, target, reason, evidence, reporter=None, serious=False):
    """Aviso interno o del agente simulado. La secuencia devuelta identifica el expediente."""
    actor = "sistema" if reporter is None else _identity(reporter)
    if type(target) is not int or type(serious) is not bool:
        raise ValueError("Referencia o gravedad inválida")
    with editing(project_id) as project:
        rows = timeline(project.pk, event_id=event_id)
        source = rows.filter(sequence=target, kind__in=_PARTICIPATION).first()
        if not source or (source.kind not in _CHANNEL and not any(source.actor_id == a.actor_id for a in _AGENTS)):
            raise ValueError("Falta una intervención de un participante del ensayo")
        incident = append(project, event_id, kind="moderation.incident", actor_id=actor,
                          rule_id="conducta-ensayo", rule_version=1, reason=reason,
                          data={"target": target, "subject": source.actor_id, "serious": serious,
                                "evidence": text(evidence, "Pruebas del aviso")})
        _route(project, incident, incident)
        return incident


def review(project_id, case_id, *, moderator, reason, evidence, escalate=False):
    """Un conflicto sobrevenido desvía la revisión antes de aceptar un dictamen de conducta."""
    actor = _identity(moderator, MODERATORS)
    if type(escalate) is not bool:
        raise ValueError("Decisión de escalado inválida")
    with editing(project_id) as project:
        incident, last = _case(project, case_id, "assigned")
        if actor != last.data["moderator"]:
            raise PermissionDenied("El expediente tiene otro moderador")
        if actor in _conflicts(project, incident):
            return _route(project, incident, last)
        return _record(project, incident, last, "escalated" if escalate else "closed",
                       actor, reason, evidence=text(evidence, "Pruebas y alegaciones"))


def _review_date(date):
    if (not isinstance(date, datetime) or date.utcoffset() is None
            or date <= datetime.now(UTC)):
        raise ValueError("La revisión requiere una fecha futura con zona horaria")
    return date.astimezone(UTC).isoformat()


def dismiss(project_id, case_id, *, user, reason, evidence):
    actor = require_administrator(user)
    with editing(project_id) as project:
        incident, last = _case(project, case_id, "escalated")
        return _record(project, incident, last, "closed", actor, reason,
                       evidence=text(evidence, "Pruebas del archivo"))


def measure(project_id, case_id, *, user, reason, evidence, impact, recurrence, review_at):
    """Única medida del ensayo. Restringe publicar en el canal de esta versión."""
    actor = require_administrator(user)
    with editing(project_id) as project:
        incident, last = _case(project, case_id, "escalated")
        return _record(project, incident, last, "measure", actor, reason,
                       evidence=text(evidence, "Pruebas"), impact=text(impact, "Efecto"),
                       recurrence=text(recurrence, "Antecedentes documentados"),
                       scope="channel.publish", review_at=_review_date(review_at))


def appeal(project_id, case_id, *, agent, reason, evidence):
    return _appeal(project_id, case_id, _identity(agent), reason, evidence)


def appeal_from_channel(project_id, case_id, *, session, reason, evidence):
    """El anfitrión aporta la sesión ya acreditada, no un identificador del mensaje."""
    from servidor.agentes.mercado import Session

    if type(session) is not Session:
        raise PermissionDenied("Falta la sesión acreditada")
    return _appeal(project_id, case_id, session.agent_id, reason, evidence, channel=True, questions=session.questions)


def _appeal(project_id, case_id, actor, reason, evidence, *, channel=False, questions=None):
    with editing(project_id) as project:
        incident, last = _case(project, case_id, ("measure", "modified"))
        if channel and questions is not None and incident.event.question_id not in questions:
            raise PermissionDenied("La pregunta está fuera del alcance de la sesión")
        if channel and not timeline(project.pk, event_id=incident.event_id).filter(
                sequence=incident.data["target"], kind__in=_CHANNEL, actor_id=actor).exists():
            raise PermissionDenied("La medida no corresponde a una publicación propia del canal")
        if actor != incident.data["subject"]:
            raise PermissionDenied("Solo puede apelar el afectado")
        if timeline(project.pk).filter(kind="moderation.appeal", data__incident=case_id).exists():
            raise ValueError("La apelación de esta medida ya se registró")
        measure_id = last.sequence if last.kind == "moderation.measure" else last.data["measure"]
        return _record(project, incident, last, "appeal", actor, reason,
                       evidence=text(evidence, "Pruebas de la apelación"), measure=measure_id)


def decide(project_id, case_id, *, user, decision, reason, evidence, review_at=None):
    """Modificar permite ajustar la fecha de revisión. La revocación levanta esta medida."""
    actor = require_administrator(user)
    if decision not in ("confirmed", "modified", "revoked"):
        raise ValueError("Decisión desconocida")
    changes = {}
    if decision == "modified":
        changes["review_at"] = _review_date(review_at)
    elif review_at is not None:
        raise ValueError("La fecha solo cambia al modificar la medida")
    with editing(project_id) as project:
        incident, last = _case(project, case_id, "appeal")
        return _record(project, incident, last, decision, actor, reason, **changes,
                       evidence=text(evidence, "Pruebas de la decisión"), measure=last.data["measure"])


def revisit(project_id, case_id, *, user, reason, evidence, expected_sequence, review_at=None):
    """Tras la apelación, levantar la medida o justificar una próxima revisión."""
    actor = require_administrator(user)
    with editing(project_id) as project:
        incident, last = _case(project, case_id, ("confirmed", "modified", "measure"))
        if type(expected_sequence) is not int or last.sequence != expected_sequence:
            raise ValueError("El expediente ha cambiado")
        measure_id = last.sequence if last.kind == "moderation.measure" else last.data["measure"]
        changes = {"review_at": _review_date(review_at)} if review_at is not None else {}
        return _record(project, incident, last, "modified" if changes else "revoked", actor, reason,
                       evidence=text(evidence, "Pruebas de revisión"), measure=measure_id, **changes)


def channel_restricted(project_id, event_id, actor_id, *, until=None):
    """La fecha obliga a revisar la medida. No es un vencimiento automático."""
    rows = timeline(project_id, event_id=event_id, until=until).filter(
        kind__in=("moderation.measure", "moderation.revoked"), data__subject=actor_id,
    )
    active = set()
    for row in rows:
        if row.kind == "moderation.measure":
            active.add(row.sequence)
        else:
            active.discard(row.data["measure"])
    return bool(active)
