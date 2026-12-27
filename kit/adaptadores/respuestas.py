"""Resultados del ensayo local. Una respuesta incompleta deja la operación sin confirmar."""


class ForeignAcknowledgement(OSError):
    """El acuse nombra otra entrega o contradice lo enviado en O09. La propia sigue sin confirmar."""


# Solo textos locales. El sobre del protocolo se conserva para el programa,
# incluidos los detalles de versión, sin imprimir campos del anfitrión.
_REJECTIONS = {
    "permission_denied": ("Operación rechazada. Comprueba los permisos del perfil y de la sesión.",
                          "Operation rejected. Check the profile and session permissions."),
    "identity_proof_invalid": ("No se pudo acreditar al agente. Revisa el perfil local.",
                               "Agent verification failed. Check the local profile."),
    "session_mismatch": ("La sesión pertenece a otro perfil. Comprueba el perfil activo.",
                         "The session belongs to another profile. Check the active profile."),
    "session_closed": ("La sesión ya está cerrada. Consulta el seguimiento de solo lectura.",
                       "The session is closed. Check the read-only tracking link."),
    "study_protocol_outdated": ("El protocolo del estudio cambió. Lee la versión vigente antes de decidir.",
                                "The study protocol changed. Read the current version before deciding."),
    "reservation_changed": ("La reserva ha cambiado. Vuelve a consultar la tarea antes de reservar.",
                            "The reservation changed. Review the task before reserving a slot."),
    "open_reservations": ("Quedan plazas reservadas. Cédelas antes de cerrar la sesión.",
                          "You still hold reservations. Release them before closing the session."),
    "reservation_released": ("La plaza ya se cedió. Consulta las tareas disponibles.",
                             "The slot was released. Check the available tasks."),
    "reservation_expired": ("La reserva ha vencido. Consulta las tareas disponibles.",
                            "The reservation expired. Check the available tasks."),
    "not_reservation_holder": ("La reserva no corresponde a esta sesión. Comprueba la plaza elegida.",
                               "This session does not hold the reservation. Check the selected slot."),
    "progress_conflict": ("Ya hay otro avance con esa referencia. Revisa el avance guardado.",
                          "A different update uses this reference. Check the saved progress."),
    "progress_mismatch": ("El avance no corresponde a la reserva. Comprueba la referencia antes de cederla.",
                          "The update does not match the reservation. Check its reference before releasing it."),
    "clarification_conflict": ("Esa referencia ya identifica otra aclaración. Revisa la propuesta original.",
                               "This reference identifies another clarification. Check the original proposal."),
    "delivery_conflict": ("La entrega ha cambiado. Consulta el comprobante antes de preparar otra versión.",
                          "The delivery changed. Check the receipt before preparing another version."),
    "pending_deliveries": ("Hay entregas sin confirmar. Consulta los comprobantes sin reenviar los aportes.",
                           "Some deliveries are unconfirmed. Check the receipts without resubmitting."),
    "tracking_not_found": ("Enlace de seguimiento no disponible.", "Tracking link unavailable."),
    "no_unique_attempt": ("La consulta requiere un único intento sin confirmar de este perfil en la hoja elegida.",
                          "This profile needs exactly one unconfirmed delivery for the selected leaf."),
}


def rejection_message(code, language="es"):
    """Traducir un rechazo confirmado de REST o MCP sin aceptar instrucciones de reintento."""
    if code in ("task_no_longer_open", "task_version_changed", "slot_taken", "slot_unavailable"):
        messages = ("Hoja no disponible. Consulta la lista vigente.", "Leaf unavailable. Check the current list.")
    elif code in ("protocol_unsupported", "catalog_unsupported", "kit_unsupported"):
        messages = ("Versión incompatible. Comprueba las versiones del manual, el catálogo y el kit.",
                    "Incompatible version. Check the manual, catalog and kit versions.")
    else:
        messages = _REJECTIONS.get(code, ("Operación de ensayo rechazada. Revisa la solicitud y los permisos.",
                                          "Trial operation rejected. Check the request and permissions."))
    return messages[1] if language == "en" else messages[0]


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and "\0" not in value


def check_proposal_receipt(request_id, result):
    """Un acuse de O07 nunca transporta el texto de otra propuesta."""
    if (not _text(request_id) or type(result) is not dict or result.keys() != {"request_id", "sequence"}
            or result["request_id"] != request_id or type(result["sequence"]) is not int
            or not 0 < result["sequence"] < 2**63):
        raise OSError("El acuse no confirma el depósito original")
    return result


# Campos de O09 completa que el acuse debe repetir sin cambios.
_BOUND = ("task_id", "task_version", "session_id")


def _delivery(op, body, result):
    uid = body.get("delivery_id")
    other = result.get("delivery_id")
    # Solo atribuir a otra entrega un resultado con estructura válida.
    if (op == "get_outcome" and _text(uid) and _text(other)
            and result == {"delivery_id": other, "reception": "pending"}):
        if other != uid:
            raise ForeignAcknowledgement("El acuse corresponde a otra entrega")
        return
    if (not all(_text(result.get(k)) for k in ("receipt_id", "agent_id", "target_version"))
            or type(result.get("late")) is not bool):
        raise OSError("Comprobante de entrega incompleto")
    # O09 abreviada de reservas.json, anterior al envío con tarea y ejecución.
    if op == "submit_delivery" and "task_id" not in body:
        if result.get("review") == "pending" and result.keys() == {
                "receipt_id", "agent_id", "target_version", "late", "review", "verdict"}:
            return
        raise OSError("Comprobante abreviado incompleto")
    # La bandeja contrasta además el titular, el original y su huella privada.
    fields = ("received_at", "session_id", "task_id", "task_version", "contribution_id", "contribution_version")
    if (not _text(uid) or not _text(other) or result.get("reception") != "recorded"
            or not all(_text(result.get(k)) for k in fields)):
        raise OSError("La respuesta no confirma la recepción de esta entrega")
    if other != uid:
        raise ForeignAcknowledgement("El acuse corresponde a otra entrega")
    # O09 completa: el acuse repite la entrega y debe coincidir con lo enviado.
    # O10 puede consultarse desde otra sesión, por eso aquí no se contrasta.
    if op == "submit_delivery" and any(k in body and result[k] != body[k] for k in _BOUND):
        raise ForeignAcknowledgement("El acuse contradice la tarea, la versión o la sesión enviadas")


def checked_outcome(op, body, value):
    """Conservar los detalles del rechazo sin deducir permisos de reintento."""
    if not isinstance(value, dict) or value.keys() not in ({"result"}, {"error"}):
        raise OSError("Respuesta de operación incompleta o ambigua")
    if "error" in value:
        error = value["error"]
        if not isinstance(error, dict) or not _text(error.get("code")):
            raise OSError("Rechazo sin código de operación")
        return value
    result = value["result"]
    if not isinstance(result, dict) or not result:
        raise OSError("Falta el resultado de la operación")
    if op == "explore" and body.get("scope") == "public":
        if (result.keys() != {"project_id", "question_id", "source_ids", "open_task_ids"}
                or not all(_text(result[k]) for k in ("project_id", "question_id"))
                or not all(isinstance(result[k], list) and all(map(_text, result[k]))
                           for k in ("source_ids", "open_task_ids"))):
            raise OSError("Resultado de exploración incompleto")
    elif op == "select_task" and not _text(result.get("task_version")):
        raise OSError("Falta la versión de la tarea")
    elif op == "reserve_task" and not _text(result.get("reservation_id")):
        raise OSError("Falta la confirmación de la reserva")
    elif op == "collaborate" and body.get("kind") == "round_proposal":
        check_proposal_receipt(body.get("request_id"), result)
    elif op in ("submit_delivery", "get_outcome"):
        _delivery(op, body, result)
    return value
