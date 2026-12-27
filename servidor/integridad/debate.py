"""T037. Historial por versión. Solo el anfitrión llama a este servicio interno.

El anfitrión acredita la sesión, identifica los argumentos y los documentos
originales y proporciona el permiso de examinar. Una objeción no requiere
plaza. Una revisión del argumento no decide la validez ni la independencia.
"""
from copy import deepcopy
import json

from django.core.exceptions import PermissionDenied

from servidor.agentes import canales
from servidor.investigacion.acciones import append, editing, text, timeline
from servidor.investigacion.objeciones import check_scope
from .desacuerdo import DISPUTES, misma_hipotesis, proyectar


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True).encode("utf-8")


def _target(kind, payload, history):
    if kind == "dispute.hypothesis":
        return None
    if kind == "dispute.position":
        return payload.get("review_sequence")
    if kind == "dispute.review":
        addresses = payload.get("addresses")
        if type(addresses) is list and addresses:
            return addresses[0]
        raise ValueError("El examen necesita una objeción")
    return next((row["sequence"] for row in history if misma_hipotesis(row["data"], payload)), None)


def record(project_id, event_id, *, session, request_id, kind, reason, payload,
           language=None, can_review=None, scope=None):
    """Publicar o recuperar el comprobante por entrada al canal y solicitud."""
    text(event_id, "Versión", 128)
    text(request_id, "Solicitud", 128)
    text(reason, "Motivo")
    if kind not in DISPUTES or language not in (None, "es", "en") or type(payload) is not dict:
        raise ValueError("Intervención desconocida")
    check_scope(scope, objection=kind == "dispute.objection")
    request_id.encode("utf-8")
    payload = deepcopy(payload)
    if json.loads(_canonical(payload)) != payload:
        raise ValueError("Se necesitan referencias y campos JSON")
    with editing(project_id) as project:
        rows = timeline(project.pk, event_id=event_id)
        joined, previous = canales._publication(rows, session, request_id)
        if previous:
            if (previous.kind != kind or previous.reason != reason
                    or previous.data.get("scope") != scope
                    or previous.data["language"] != language
                    or _canonical(previous.data["payload"]) != _canonical(payload)):
                raise ValueError("La solicitud ya identifica otra intervención")
            return canales.public_channel(project.pk, event_id, until=previous.sequence)[-1]
        canales._can_publish(project, event_id, session, rows)
        if kind == "dispute.review" and (not callable(can_review) or can_review(
                project.pk, event_id, session, payload.get("claim_id"), payload.get("version")) is not True):
            raise PermissionDenied("Hace falta permiso para examinar esta afirmación")
        history = [dict(sequence=row.sequence, kind=row.kind, actor_id=row.actor_id,
                        reason=row.reason, data=row.data["payload"])
                   for row in rows.filter(kind__in=DISPUTES)]
        data = dict(join_sequence=joined.sequence, request_id=request_id, language=language,
                    payload=payload, target_sequence=_target(kind, payload, history),
                    target_version=joined.data["version"])
        if scope is not None:
            data["scope"] = scope
        row = append(project, event_id, kind=kind, actor_id=session.agent_id, reason=reason, data=data)
        # Una referencia, autoría o transición inválida revierte toda la escritura.
        history.append(dict(sequence=row.sequence, kind=kind, actor_id=session.agent_id,
                            reason=reason, data=payload))
        proyectar(history)
        return canales.public_channel(project.pk, event_id, until=row.sequence)[-1]
