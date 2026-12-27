"""T029. Contrato privado del anfitrión, independiente de REST y MCP."""

from dataclasses import dataclass, replace
from threading import RLock
from typing import Protocol

from kit.nucleo.envios import DeliveryRef, DeliveryScope
from .contrato import Rejected, _text


@dataclass(frozen=True, slots=True)
class PendingDelivery:
    event_id: str
    ref: DeliveryRef
    acknowledged_receipt_id: str | None = None


class PendingStore(Protocol):
    """Una referencia por delivery_id global. Ninguna lectura concede acceso.

    Las escrituras repetidas deben ser atómicas e idénticas. Conservar el
    acuse para poder repetirlo sin reabrir el acceso entre sesiones.
    """

    def register(self, event_id: str, ref: DeliveryRef) -> None: ...

    def lookup(self, event_id: str, scope: DeliveryScope, delivery_id: str) -> PendingDelivery | None: ...

    def acknowledge(self, event_id: str, ref: DeliveryRef, receipt_id: str) -> None: ...

    def outstanding(self, event_id: str, scope: DeliveryScope, session_id: str) -> tuple[str, ...]: ...


def check_registration(event_id, ref):
    if not _text(event_id) or len(event_id) > 128 or type(ref) is not DeliveryRef:
        raise Rejected("invalid_input")


def check_repeat(prior, record):
    if prior == record:
        return
    if (prior.event_id != record.event_id or prior.ref.scope != record.ref.scope
            or prior.ref.session_id != record.ref.session_id):
        raise Rejected("permission_denied")
    raise Rejected("delivery_conflict", new_version_required=True)


class MemoryPendingStore:
    """Implementación de referencia para el ensayo de un único anfitrión."""

    def __init__(self):
        self._rows = {}
        self._lock = RLock()

    def register(self, event_id, ref):
        check_registration(event_id, ref)
        with self._lock:
            record = PendingDelivery(event_id, ref)
            prior = self._rows.setdefault(ref.delivery_id, record)
            check_repeat(prior, record)

    def lookup(self, event_id, scope, delivery_id):
        with self._lock:
            row = self._rows.get(delivery_id)
            if row and (row.event_id != event_id or row.ref.scope != scope):
                raise Rejected("permission_denied")
            return row

    def acknowledge(self, event_id, ref, receipt_id):
        if not _text(receipt_id) or type(ref) is not DeliveryRef:
            raise Rejected("invalid_input")
        with self._lock:
            row = self.lookup(event_id, ref.scope, ref.delivery_id)
            if not row or row.ref != ref or row.acknowledged_receipt_id not in (None, receipt_id):
                raise Rejected("permission_denied")
            self._rows[ref.delivery_id] = replace(row, acknowledged_receipt_id=receipt_id)

    def outstanding(self, event_id, scope, session_id):
        with self._lock:
            return tuple(uid for uid, row in self._rows.items()
                         if row.acknowledged_receipt_id is None and row.event_id == event_id
                         and row.ref.scope == scope and row.ref.session_id == session_id)
