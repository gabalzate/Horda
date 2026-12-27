"""Escrituras de investigación. Los servicios acreditan al actor y autorizan la operación."""
from contextlib import contextmanager

from django.db import transaction

from servidor.administracion.models import Project
from servidor.telemetria.models import QuestionEvent
from .models import ResearchEvent


def text(value, name, limit=None):
    if (type(value) is not str or not value.strip() or "\0" in value
            or limit and len(value) > limit):
        raise ValueError(name)
    return value


def timeline(project_id, *, event_id=None, until=None):
    records = ResearchEvent.objects.filter(project_id=project_id)
    if event_id is not None:
        records = records.filter(event_id=event_id)
    if until is not None:
        if type(until) is not int or until < 0:
            raise ValueError("Corte inválido")
        records = records.filter(sequence__lte=until)
    return records.order_by("sequence")


@contextmanager
def editing(project_id):
    """En PostgreSQL, serializar cambios del mismo proyecto hasta confirmar el lote."""
    with transaction.atomic():
        project = Project.objects.select_for_update().get(pk=project_id)
        yield project


def _event_fields(project, event, sequence, *, kind, actor_id, reason, data, rule_id=None, rule_version=None):
    template = project.settings_snapshot["template"]
    if rule_id is None:
        rule_id = template["id"]
    if rule_version is None:
        rule_version = template["version"]
    if type(rule_version) is not int or rule_version <= 0 or type(data) is not dict:
        raise ValueError("Falta la versión de la regla o los datos de la acción")
    return dict(
        project_id=project.pk, sequence=sequence, event=event,
        kind=text(kind, "acción", 64), actor_id=text(actor_id, "autor", 128),
        rule_id=text(rule_id, "regla", 128), rule_version=rule_version,
        reason=text(reason, "motivo"), data=data,
    )


def _last_sequence(project):
    return timeline(project.pk).values_list("sequence", flat=True).last() or 0


def append(project, event_id, *, kind, actor_id, reason, data, rule_id=None, rule_version=None):
    """Llamar dentro de editing o de la activación inicial del proyecto."""
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("Falta la transacción del proyecto")
    event = QuestionEvent.objects.get(pk=event_id, project_id=project.pk)
    fields = _event_fields(project, event, _last_sequence(project) + 1, kind=kind, actor_id=actor_id,
                           reason=reason, data=data, rule_id=rule_id, rule_version=rule_version)
    return ResearchEvent.objects.create(**fields)


@contextmanager
def append_batch(project, event_ids):
    """Dentro de editing, guardar un lote consecutivo sin intercalar otras escrituras.

    Las fechas de los asientos solo están disponibles al salir del bloque.
    """
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("Falta la transacción del proyecto")
    events = QuestionEvent.objects.filter(project_id=project.pk).in_bulk(event_ids)
    last = _last_sequence(project) if events else 0
    rows = []

    def add(owner, event_id, **fields):
        if owner is not project or event_id not in events:
            raise QuestionEvent.DoesNotExist("La versión no pertenece al lote del proyecto")
        row = ResearchEvent(**_event_fields(project, events[event_id], last + len(rows) + 1, **fields))
        rows.append(row)
        return row

    try:
        yield add
        if rows:
            ResearchEvent.objects.bulk_create(rows)
    finally:
        events.clear()
