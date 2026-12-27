"""Registro del estudio de ensayo. El servicio administrativo acredita al autor."""

import json

from django.apps import apps
from django.db import transaction

from .models import QuestionEvent, StudyProtocol
from .protocolo import canonical_protocol


def first_expiry(records, deadline):
    """Primera actividad registrada fuera de plazo en la población y el corte indicados."""
    return records.filter(kind__in=("market.reserve", "handoff.progress", "handoff.delivery",
                                    "usage.founder", "usage.received", "study.decision", "study.expiry",
                                    "study.specialty", "correction.review"),
                          data__at__gte=deadline).first()


def _population(project_id, document):
    event_ids = json.loads(document)["population"]["event_ids"]
    rows = QuestionEvent.objects.filter(project_id=project_id, pk__in=event_ids)
    questions = set(rows.values_list("question_id", flat=True))
    if len(questions) != len(event_ids):
        raise ValueError("Se requiere una versión por pregunta del proyecto")
    return questions


def register_protocol(*, project_id, document, author_id, reason, changed_analyses,
                      expected_revision):
    """Solo anexar en la revisión esperada. Un reintento idéntico conserva la fecha."""
    for name, value in (("project_id", project_id), ("author_id", author_id),
                        ("reason", reason), ("changed_analyses", changed_analyses)):
        if type(value) is not str or not value.strip() or "\0" in value:
            raise ValueError(name)
    if max(len(project_id), len(author_id)) > 128:
        raise ValueError("Identificador demasiado largo")
    if type(expected_revision) is not int or expected_revision < 0:
        raise ValueError("Revisión inválida")

    payload = canonical_protocol(document).decode("utf-8")
    version = json.loads(payload)["study_protocol_version"]
    with transaction.atomic():
        # T046 también se ensaya con preguntas aisladas, antes de activar un proyecto.
        project = None
        if apps.is_installed("servidor.administracion"):
            from servidor.administracion.models import Project
            project = Project.objects.select_for_update().filter(pk=project_id).first()
        records = StudyProtocol.objects.filter(project_id=project_id)
        affected = _population(project_id, payload)
        if expected_revision:
            previous = records.filter(revision=expected_revision).first()
            if previous is None:
                raise ValueError("Falta la revisión de partida")
            # Una exclusión también altera la población del análisis.
            affected |= _population(project_id, previous.document)
        values = dict(version=version, document=payload, author_id=author_id, reason=reason,
                      affected_questions=json.dumps(sorted(affected), ensure_ascii=False),
                      changed_analyses=changed_analyses)
        row, created = StudyProtocol.objects.get_or_create(
            project_id=project_id, revision=expected_revision + 1, defaults=values,
        )
        if not created and any(getattr(row, key) != value for key, value in values.items()):
            raise ValueError("Ya se registró otra modificación sobre esa revisión")
        if created and project is not None and expected_revision:
            from servidor.investigacion.acciones import append, timeline
            if timeline(project.pk).filter(kind="study.start").exists():
                append(project, project.root_id, kind="study.revision", actor_id=author_id,
                       reason="Cambio del protocolo de observación", data=dict(revision=row.revision))
        return row
