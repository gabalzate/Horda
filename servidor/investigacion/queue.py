"""Cola local de La Horda. El llamante acredita al agente y al trabajador."""

from datetime import datetime, timedelta
from hashlib import sha256
from uuid import uuid4

from django.apps import apps
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.db.models.functions import Now

from .models import Delivery, Task


def _coordinate(*, event_id=None, task_id=None, allow_progress=False):
    """Bloquear el proyecto antes de su cola. T003 también se ensaya sin administración."""
    if not apps.is_installed("servidor.administracion"):
        return
    from servidor.administracion.estado import require_active
    from servidor.administracion.models import Project
    from servidor.telemetria.models import QuestionEvent
    if task_id is not None:
        event_id = Task.objects.filter(pk=task_id).values_list("receipt__event_id", flat=True).first()
        if event_id is None:
            return
    project_id = QuestionEvent.objects.values_list("project_id", flat=True).get(pk=event_id)
    project = Project.objects.select_for_update().get(pk=project_id)
    if not allow_progress:
        require_active(project_id)
    return project, event_id


def _inputs(context):
    if context is None:
        return None, {}
    from .ayuda import require_ready
    project, event_id = context
    return require_ready(project.pk, event_id)


def _reservation(task, inputs):
    # Vincular el corte a este intento sin guardar la clave de la reserva en el historial.
    return dict(task_id=str(task.pk), lease_hash=sha256(task.lease_id.bytes).hexdigest(), inputs=inputs)


def _pending_in_project(project_id):
    _validate(project_id=project_id)
    return Delivery.objects.filter(event__project_id=project_id, task__isnull=False, task__result__isnull=True)


def pending_deliveries(project_id, version):
    """Comprobantes pendientes por versión, incluso si la tarea ya tiene reserva."""
    if type(version) is not int or version < 1:
        raise ValueError("version")
    return (_pending_in_project(project_id).filter(event__version=version)
            .select_related("event", "task").order_by("received_at", "pk"))


def pending_attempts(project_id, version):
    """Localizar reservas O07 pendientes de medición sin exponer ni reclamar originales."""
    if type(version) is not int or version < 1:
        raise ValueError("version")
    _validate(project_id=project_id)
    from servidor.agentes.models import FounderAttempt

    return (FounderAttempt.objects.filter(project_id=project_id, target_version=f"V{version}",
                                          reconciled_at__isnull=True)
            .order_by("pk").values("request_id", "event_id", "execution_id", "run_id", "state"))


def pending_tasks(graph, now):
    """Tareas internas vigentes y reservas que todavía pueden producir un resultado."""
    from servidor.agentes.relevo import stale_receipts
    from .acciones import timeline
    from .ayuda import availability

    questions = {node["event_id"]: q for q, node in graph.nodes.items()}
    deliveries = (_pending_in_project(graph.project_id).filter(event_id__in=questions)
                  .select_related("task").only("event_id", "task__worker_id", "task__lease_id",
                                               "task__expires_at", "task__receipt_id")
                  .order_by("task__task_id"))
    tasks = [delivery.task for delivery in deliveries]
    dependent = {str(t.receipt_id) for t in tasks if graph.requirements[questions[t.receipt.event_id]]}
    if dependent:
        stale = stale_receipts(graph.project_id, dependent, until=graph.cut)
        tasks = [t for t in tasks if str(t.receipt_id) not in stale]
    active = [t for t in tasks if t.expires_at and t.expires_at > now]
    if active:
        # finish exige los mismos insumos. Mantener la tarea pendiente
        # y su plazo aunque su titular no pueda guardar aún el resultado.
        ready = availability(graph.project_id, graph=graph)
        active = [t for t in active if ready[questions[t.receipt.event_id]]["ready"]]
    bound = [str(t.pk) for t in active if str(t.receipt_id) in dependent]
    if bound:
        rows = timeline(graph.project_id, until=graph.cut).filter(kind="queue.inputs", data__task_id__in=bound)
        bases = {r.data["task_id"]: r.data for r in rows}
        active = [t for t in active if str(t.receipt_id) not in dependent or
                  bases.get(str(t.pk)) == _reservation(t, graph.input_versions(questions[t.receipt.event_id]))]
    return tasks, active


def _validate(**fields):
    for name, value in fields.items():
        if not isinstance(value, str) or not value.strip() or "\0" in value:
            raise ValueError(name)
        if name.endswith("_id") and len(value) > 128:
            raise ValueError(name)


def get_receipt(*, agent_id, delivery_id):
    """None indica ausencia. Una consulta fallida propaga el error."""
    _validate(agent_id=agent_id, delivery_id=delivery_id)
    try:
        entry = Delivery.objects.select_related("task").get(delivery_id=delivery_id)
    except Delivery.DoesNotExist:
        return None
    if entry.agent_id != agent_id:
        raise PermissionError("Comprobante ajeno")
    return entry


def enqueue_delivery(*, agent_id, delivery_id, event_id, content, tokens):
    """Crear entrega y tarea dentro de la misma transacción del comprobante."""
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("Falta una transacción para registrar la entrega")
    _validate(agent_id=agent_id, delivery_id=delivery_id, event_id=event_id, content=content)
    if tokens is not None and (type(tokens) is not int or not 0 <= tokens < 2**63):
        raise ValueError("tokens")
    if apps.is_installed("servidor.administracion"):
        existing = get_receipt(agent_id=agent_id, delivery_id=delivery_id)
        if existing is not None:
            if (existing.event_id, existing.content, existing.tokens) != (event_id, content, tokens):
                raise ValueError("Entrega modificada. Hace falta otro identificador")
            return existing
        _coordinate(event_id=event_id)
    entry = Delivery.objects.create(agent_id=agent_id, delivery_id=delivery_id,
                                    event_id=event_id, content=content, tokens=tokens)
    Task.objects.create(receipt=entry)
    return entry


def accept_delivery(*, agent_id, delivery_id, event_id, content, tokens):
    """Confirma tras persistir entrega y tarea. None indica consumo desconocido."""
    try:
        with transaction.atomic(durable=True):
            return enqueue_delivery(agent_id=agent_id, delivery_id=delivery_id,
                                    event_id=event_id, content=content, tokens=tokens)
    except IntegrityError:
        entry = get_receipt(agent_id=agent_id, delivery_id=delivery_id)
        if entry is None:
            raise
        if (entry.event_id, entry.content, entry.tokens) != (event_id, content, tokens):
            raise ValueError("Entrega modificada. Hace falta otro identificador") from None
        return entry


def _clock(now):
    if now is None:
        return Now()
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("Se requiere un instante con zona horaria")
    return now


def claim(task_id, *, worker_id, ttl_seconds=60, now=None):
    """Reserva interna. 60 s es un valor de ensayo. now solo se inyecta en pruebas."""
    _validate(worker_id=worker_id)
    if type(ttl_seconds) is not int or ttl_seconds <= 0:
        raise ValueError("ttl_seconds")
    instant = _clock(now)
    with transaction.atomic(durable=True):
        context = _coordinate(task_id=task_id)
        cut, inputs = _inputs(context)
        available = Task.objects.filter(pk=task_id, result__isnull=True).filter(
            Q(expires_at__isnull=True) | Q(expires_at__lte=instant))
        if not available.update(worker_id=worker_id, lease_id=uuid4(), claimed_at=instant,
                                expires_at=instant + timedelta(seconds=ttl_seconds)):
            return None
        task = Task.objects.get(pk=task_id)
        if inputs:
            from servidor.agentes.relevo import stale_receipts
            from .acciones import append
            project, event_id = context
            if stale_receipts(project.pk, [str(task.receipt_id)], until=cut):
                raise PermissionDenied("La entrega corresponde a otros insumos.")
            append(project, event_id, kind="queue.inputs", actor_id="sistema",
                   reason="Versiones de los requisitos al reservar la tarea.",
                   data=_reservation(task, inputs))
        return task


def finish(task_id, *, worker_id, lease_id, result, now=None):
    """Guarda una vez. El mismo intento recupera su resultado tras perder la respuesta."""
    _validate(worker_id=worker_id, result=result)
    instant = _clock(now)
    with transaction.atomic(durable=True):
        context = _coordinate(task_id=task_id, allow_progress=True)
        own = Task.objects.filter(pk=task_id, worker_id=worker_id, lease_id=lease_id)
        active = own.filter(result__isnull=True, claimed_at__lte=instant, expires_at__gt=instant)
        # La pausa permite guardar avances. Un requisito pendiente o sustituido
        # impide el primer resultado, incluso si la nueva versión ya tiene permiso.
        task = active.first() if context else None
        if task:
            _, inputs = _inputs(context)
            if inputs:
                from .acciones import timeline
                project, event_id = context
                record = timeline(project.pk, event_id=event_id).filter(
                    kind="queue.inputs", data__task_id=str(task.pk)).last()
                if not record or record.data != _reservation(task, inputs):
                    raise PermissionDenied("Los insumos cambiaron desde la reserva.")
        if (not context or task) and active.update(result=result, completed_at=instant):
            return result
        previous = own.values_list("result", flat=True).first()
        if previous is None:
            raise PermissionError("Reserva ajena o vencida")
        if previous != result:
            raise ValueError("La tarea ya tiene un resultado distinto")
        return previous
