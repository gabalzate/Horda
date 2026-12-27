"""Almacén de T029 en la misma base que los comprobantes de La Horda."""

from django.db import transaction
from django.db.models import Exists, OuterRef, Subquery

from kit.nucleo.envios import DeliveryRef, DeliveryScope
from servidor.investigacion.models import Delivery
from servidor.telemetria.models import QuestionEvent
from .contrato import Rejected, _text
from .models import DeliveryBinding
from .pendientes import PendingDelivery, check_registration, check_repeat


def _record(row, *, expected_key):
    # La autorización se comprueba con los campos persistidos antes de validar
    # o reconstruir la referencia, para no revelar si una entrega ajena está dañada.
    event_id, expected_scope, delivery_id = expected_key
    if (row.event_id != event_id or row.delivery_id != delivery_id
            or row.agent_id != expected_scope.agent_id
            or row.task_id != expected_scope.task_id
            or row.event.project_id != expected_scope.project_id
            or row.event.question_id != expected_scope.question_id):
        raise Rejected("permission_denied")
    try:
        scope = DeliveryScope(row.agent_id, row.event.project_id, row.event.question_id, row.task_id)
        ref = DeliveryRef(scope, row.delivery_id, row.session_id, row.delivery_sha256)
    except ValueError:
        raise Rejected("outcome_unavailable") from None
    # No reconstruir un acuse con el identificador literal "None".
    if row.acknowledged and row.receipt_id is None:
        raise Rejected("outcome_unavailable")
    return PendingDelivery(row.event_id, ref, str(row.receipt_id) if row.acknowledged else None)


def _record_for_ref(row, event_id, ref):
    # Solo lookup recupera la sesión original sin recibirla del llamante.
    if row.session_id != ref.session_id:
        raise Rejected("permission_denied")
    return _record(row, expected_key=(event_id, ref.scope, ref.delivery_id))


class DatabasePendingStore:
    """El titular se fija al preparar O09. No se guardan la oferta ni los permisos."""

    @transaction.atomic
    def register(self, event_id, ref):
        check_registration(event_id, ref)
        scope = ref.scope
        if not QuestionEvent.objects.filter(pk=event_id, project_id=scope.project_id,
                                            question_id=scope.question_id).exists():
            raise Rejected("permission_denied")
        # La clave primaria arbitra también entre proyectos y procesos distintos.
        # En un reintento nunca se actualiza el original.
        row, created = DeliveryBinding.objects.select_for_update().get_or_create(
            pk=ref.delivery_id, defaults=dict(event_id=event_id, task_id=scope.task_id,
                                             agent_id=scope.agent_id, session_id=ref.session_id,
                                             delivery_sha256=ref.delivery_sha256))
        if created:
            if Delivery.objects.filter(delivery_id=ref.delivery_id).exists():
                raise Rejected("permission_denied")
        else:
            check_repeat(_record_for_ref(row, event_id, ref), PendingDelivery(event_id, ref))

    def lookup(self, event_id, scope, delivery_id):
        # Una lectura, incluso si O09 confirma en otra conexión. Una relación
        # incongruente no equivale a una recepción todavía pendiente.
        actual = Delivery.objects.filter(delivery_id=OuterRef("delivery_id"))
        matching = actual.filter(pk=OuterRef("receipt_id"), agent_id=OuterRef("agent_id"),
                                 event_id=OuterRef("event_id"))
        row = (DeliveryBinding.objects.select_related("event")
               .annotate(recorded=Subquery(actual.values("pk")), matching=Exists(matching))
               .filter(pk=delivery_id).first())
        if row is None:
            return None
        record = _record(row, expected_key=(event_id, scope, delivery_id))
        if (row.recorded != row.receipt_id
                or (row.receipt_id is not None and not row.matching)):
            raise Rejected("outcome_unavailable")
        return record

    @transaction.atomic
    def acknowledge(self, event_id, ref, receipt_id):
        check_registration(event_id, ref)
        if not _text(receipt_id):
            raise Rejected("invalid_input")
        row = DeliveryBinding.objects.select_for_update().filter(
            pk=ref.delivery_id, receipt__delivery_id=ref.delivery_id, receipt__event_id=event_id,
            receipt__agent_id=ref.scope.agent_id).first()
        if (row is None or row.receipt_id is None or str(row.receipt_id) != receipt_id
                or _record_for_ref(row, event_id, ref).ref != ref):
            raise Rejected("permission_denied")
        if not row.acknowledged:
            row.acknowledged = True
            row.save(update_fields=["acknowledged"])

    def outstanding(self, event_id, scope, session_id):
        rows = DeliveryBinding.objects.filter(
            event_id=event_id, event__project_id=scope.project_id, event__question_id=scope.question_id,
            agent_id=scope.agent_id, task_id=scope.task_id, session_id=session_id, acknowledged=False)
        return tuple(rows.order_by("delivery_id").values_list("delivery_id", flat=True))


def bind_receipt(receipt, body):
    """Cerrar la reserva privada dentro de la transacción de entrega y tarea."""
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("Falta la transacción de entrega")
    row = DeliveryBinding.objects.select_for_update().filter(pk=receipt.delivery_id).first()
    if row is None:
        # Las entregas internas sin anuncio del kit no habilitan consultas entre sesiones.
        return
    ref = DeliveryRef.from_delivery(receipt.agent_id, body)
    check_repeat(_record_for_ref(row, receipt.event_id, ref), PendingDelivery(receipt.event_id, ref))
    if row.receipt_id is not None and row.receipt_id != receipt.pk:
        raise Rejected("permission_denied")
    row.receipt = receipt
    row.save(update_fields=["receipt"])
