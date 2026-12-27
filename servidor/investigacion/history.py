"""Versiones de preguntas y lectura de los movimientos de La Horda."""

from django.db.models import Case, F, When

from servidor.telemetria.models import QuestionEvent
from .models import ResearchEvent


def record_version(*, event_id, project_id, question_id, version, text, author_id,
                   origin, rule_id, rule_version, reason, run_id=None):
    """Un reintento idéntico recupera incluso la fecha del primer registro."""
    values = dict(project_id=project_id, question_id=question_id, version=version,
                  text=text, author_id=author_id, origin=origin, rule_id=rule_id,
                  rule_version=rule_version, reason=reason, run_id=run_id)
    for key, value in dict(values, event_id=event_id).items():
        if key in ("version", "rule_version"):
            if type(value) is not int or value < 1:
                raise ValueError(key)
        elif key == "run_id" and value is None:
            continue
        elif not isinstance(value, str) or not value.strip():
            raise ValueError(key)

    event, created = QuestionEvent.objects.get_or_create(event_id=event_id, defaults=values)
    if not created and any(getattr(event, k) != v for k, v in values.items()):
        raise ValueError("El identificador ya corresponde a otro evento")
    return event


def history(project_id, question_id):
    return QuestionEvent.objects.filter(
        project_id=project_id, question_id=question_id,
    ).order_by("version")


def movement_records(project_id, public_steps, *, until):
    """Proyectar solo las claves de lectura de los cortes públicos solicitados.

    El selector de navegación decide qué secuencias son públicas, incluidas
    las ayudas. El enlace a la pregunta comprueba también su proyecto. No
    cargar textos, motivos, autores ni los archivos de una edición.
    """
    rows = ResearchEvent.objects.filter(
        project_id=project_id, event__project_id=project_id,
        sequence__in=public_steps, sequence__lte=until,
    ).order_by("sequence")
    return rows.annotate(
        question=F("event__question_id"),
        decision=Case(When(kind="tree.decision", then=F("data__decision"))),
        action=Case(When(kind="round.comment", then=F("data__action"))),
        state=Case(When(kind="trial.result", then=F("data__state"))),
        target=F("data__target"),
        request=Case(When(kind__startswith="help.", then=F("data__request_id"))),
        phase=Case(When(kind="trial.result", then=F("data__comparison__phase"))),
    ).values_list("sequence", "event_id", "kind", "question", "decision", "action",
                  "state", "target", "request", "phase", named=True)
