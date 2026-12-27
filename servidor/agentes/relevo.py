"""T029 de La Horda. Avances privados, relevo de plaza y comprobantes de entrega."""

from copy import deepcopy
from hashlib import sha256
from uuid import UUID

from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, IntegrityError

from kit.nucleo.contadores import execution_id
from kit.nucleo.envios import DeliveryRef, delivery_digest
from servidor.administracion.models import PublicSource
from servidor.investigacion import queue
from servidor.investigacion.acciones import append, editing, timeline
from . import canales, mercado
from .almacen_pendientes import DatabasePendingStore, bind_receipt
from .contrato import Rejected, _authorize_evidence, _text, _validate
from .models import DeliveryBinding


_TASK = ("task_id", "task_version", "target_version")
_SLOT = (*_TASK, "role", "slot_id")
_DELIVERY = ("delivery_id", "session_id", *_TASK,
             "contribution_id", "contribution_version", "objection_id", "evidence_ref")
_PUBLIC = ("receipt_id", "received_at", *_TASK,
           "contribution_id", "contribution_version", "late", "reception", "tracking_url")


def _owner(session):
    # La sesión activa y sus permisos se acreditan fuera de la petición.
    if type(session) is not mercado.Session:
        raise Rejected("permission_denied")
    return session.agent_id, session.session_id


def _sources(project_id, ids, *, questions=None):
    try:
        requested = {UUID(value) for value in ids}
    except ValueError:
        raise Rejected("unknown_source") from None
    sources = PublicSource.objects.filter(event__project_id=project_id, pk__in=requested)
    if questions is not None:
        sources = sources.filter(event__question_id__in=questions)
    if sources.count() != len(requested):
        raise Rejected("unknown_source")


def _join(project_id, session, reservation):
    rows = timeline(project_id, event_id=reservation["event_id"])
    try:
        _, joined = canales._membership(rows, session)
    except PermissionDenied:
        raise Rejected("permission_denied") from None
    if not joined:
        raise Rejected("permission_denied")
    return joined


def _metadata(reservation, joined, instant):
    return dict({k: reservation[k] for k in _SLOT}, join_sequence=joined.sequence, at=instant)


def _validate_write(project, task, row, session, *, reserved_leaf=False):
    """O08, el envío local y O09 comprueban la misma plaza bajo el bloqueo del proyecto.

    Con reserved_leaf, la plaza se reservó sobre una hoja atómica y debe seguir siéndolo.
    """
    graph = mercado._validate_task(project, task, row["task_version"])
    atomic = mercado._atomic_check(task, graph)
    if reserved_leaf and not atomic:
        raise Rejected("task_no_longer_open")
    if atomic:
        if any(row[k] != task[k] for k in ("task_id", "event_id", "target_version", "role")):
            raise Rejected("task_no_longer_open")
        if not session.offers(task["question_id"], task["skill"]):
            raise Rejected("permission_denied")


def save_progress(project_id, *, session, reservation_id, progress_id, source_ids, pending,
                  finding, doubt, next_step, reason=None, now=None):
    """O08. El avance mantiene abierta la revisión y no renueva el compromiso."""
    from .memoria import source_revisions

    actor, sid = _owner(session)
    data = dict(session_id=sid, reservation_id=reservation_id, progress_id=progress_id,
                source_ids=deepcopy(source_ids), pending=deepcopy(pending), finding=finding,
                doubt=doubt, next_step=next_step)
    if reason is not None:
        data["reason"] = reason
    _validate("save_progress", data)
    with editing(project_id) as project:
        tasks, reservations, instant = mercado._state(project.pk, now)
        row = mercado._owned(reservations, reservation_id, session, instant)
        if row["released"]:
            raise Rejected("reservation_released")
        joined = _join(project.pk, session, row)
        previous = timeline(project.pk).filter(
            kind="handoff.progress", data__input__progress_id=progress_id,
        ).first()
        if previous:
            if previous.actor_id != actor or previous.data["input"] != data:
                raise Rejected("progress_conflict")
        else:
            _validate_write(project, tasks.get(row["task_id"]), row, session)
            ids = data["source_ids"] + data["pending"]
            _sources(project.pk, ids, questions=session.questions)
            revisions = source_revisions({str(UUID(uid)) for uid in ids})
            append(project, row["event_id"], kind="handoff.progress", actor_id=actor,
                   reason="Avance guardado para relevo",
                   data=dict(_metadata(row, joined, instant), input=data, source_revisions=revisions))
        return dict(progress_id=progress_id, agent_id=actor, review="open", verdict=None)


def handoff(project_id, *, session, reservation_id, now=None):
    """O05. Solo el relevo acreditado de la misma plaza recibe un extracto."""
    return _handoff(project_id, session, reservation_id, now, historical=False)


def original_progress(project_id, *, session, reservation_id, now=None):
    """Consultar el paso recomendado en su momento con los permisos actuales."""
    return _handoff(project_id, session, reservation_id, now, historical=True)


def _handoff(project_id, session, reservation_id, now, *, historical):
    from .memoria import _ordinary, _protected_questions, handoff_sources
    from servidor.investigacion.grafo import snapshot

    _owner(session)
    if not _text(reservation_id):
        raise Rejected("invalid_input")
    with editing(project_id) as project:
        tasks, reservations, instant = mercado._state(project.pk, now)
        row = mercado._owned(reservations, reservation_id, session, instant)
        if row["released"]:
            raise Rejected("reservation_released")
        task = tasks[row["task_id"]]
        mercado._validate_task(project, task, row["task_version"])
        if not session.allows(task, renewal=True):
            raise Rejected("permission_denied")
        rows = timeline(project.pk, event_id=row["event_id"])
        graph = snapshot(project.pk)
        protected = _protected_questions(graph, tasks, reservations, session.agent_id, instant)
        ordinary = (_ordinary(task) and task["question_id"] not in protected
                    and rows.filter(kind="round.reveal").exists())
        # Las cesiones de T026 incluyen texto libre. Solo se entrega al sucesor
        # designado en una comprobación ordinaria tras la apertura del debate.
        if ordinary:
            grant = rows.filter(kind="market.handoff", data__successor_id=reservation_id).first()
            if grant:
                original = reservations[grant.data["reservation_id"]]
                if (original["founder"] and not original.get("stale_inputs")
                        and all(original[k] == row[k] for k in _SLOT)):
                    return dict(progress=grant.data["progress"])
        previous = rows.filter(kind="handoff.progress", **{"data__" + k: row[k] for k in _SLOT})
        last = previous.exclude(data__input__reservation_id=reservation_id).last()
        if not last:
            return None
        saved = last.data["input"]
        origin = reservations[saved["reservation_id"]]
        if origin.get("stale_inputs"):
            return None
        references = {k: [str(UUID(uid)) for uid in saved[k]] for k in ("source_ids", "pending")}
        requested = set(references["source_ids"] + references["pending"])
        allowed, clarified = handoff_sources(graph, session, protected, requested,
                                             event_id=row["event_id"], ordinary=ordinary)
        extract = {k: [uid for uid in ids if uid in allowed] for k, ids in references.items()}
        # El texto libre, incluido el identificador, puede repetir una referencia
        # excluida o anticipar el resultado a quien debe reproducir el cálculo.
        if ordinary and allowed.keys() == requested:
            extract.update({k: saved[k] for k in ("progress_id", "reason", "next_step") if k in saved})
            # En registros antiguos sin revisión guardada, cualquier revisión
            # editorial impide afirmar que el paso recomendado sigue vigente.
            baseline = last.data.get("source_revisions", {})
            # La vigencia, el importe o el enlace pueden corregirse sin una
            # nueva revisión editorial. Solo cuenta una aclaración de esa respuesta.
            changed = [uid for uid in sorted(allowed)
                       if clarified.get(uid, 0) > last.sequence or allowed[uid] != baseline.get(uid, 0)]
            if changed:
                extract["source_changes"] = changed
                if not historical:
                    extract.pop("next_step", None)
                    extract["omitted"] = ["next_step"]
            # El crédito se fija por entrada, incluso al volver el mismo titular
            # con otra sesión. Un extracto filtrado no enlaza el seguimiento.
            if (last.actor_id, saved["session_id"]) != (session.agent_id, session.session_id):
                joined = rows.filter(kind="channel.join", actor_id=last.actor_id,
                                     data__session_key=sha256(origin["session_id"].encode()).hexdigest(),
                                     sequence=last.data["join_sequence"], sequence__lt=last.sequence).first()
                if (not joined or joined.data["author"]["agent_id"] != last.actor_id
                        or origin["agent_id"] != last.actor_id or saved["session_id"] != origin["session_id"]):
                    raise Rejected("outcome_unavailable")
                receipt = canales._receipt(joined)
                extract["previous"] = {k: receipt[k] for k in ("author", "tracking_url")}
        return extract


def release_task(project_id, *, session, reservation_id, progress_id, now=None):
    """O11. Verificar el último avance y ceder bajo el mismo bloqueo de proyecto."""
    _, sid = _owner(session)
    _validate("release_task", dict(session_id=sid, reservation_id=reservation_id, progress_id=progress_id))
    with editing(project_id) as project:
        _, reservations, instant = mercado._state(project.pk, now)
        reservation = mercado._owned(reservations, reservation_id, session, instant, releasing=True)
        _join(project.pk, session, reservation)
        latest = timeline(project.pk).filter(kind="handoff.progress",
                                              data__input__reservation_id=reservation_id).last()
        if not latest or latest.data["input"]["progress_id"] != progress_id:
            raise Rejected("progress_mismatch")
        row = mercado.release_task(project.pk, session=session, reservation_id=reservation_id,
                                   reason="Cesión tras guardar el avance " + progress_id, now=instant)
        return dict(slot_id=row["slot_id"], status="released", session_status="open")


def _reservation_inputs(project_id, rows, reservations, until):
    booked = rows.filter(kind="market.reserve", data__reservation_id__in=reservations)
    bookings = {cut: (uid, question) for cut, uid, question in booked.values_list(
        "sequence", "data__reservation_id", "event__question_id")}
    return mercado.reservation_inputs(project_id, bookings, until=until)


def stale_receipts(project_id, receipt_ids, *, until):
    """Una entrega tardía conserva su comprobante y los insumos de su reserva original."""
    rows = timeline(project_id, until=until)
    delivered = rows.filter(kind="handoff.delivery", data__receipt_id__in=receipt_ids)
    origins = dict(delivered.values_list("data__receipt_id", "data__input__reservation_id"))
    if not origins:
        return set()
    bases, stale = _reservation_inputs(project_id, rows, set(origins.values()), until)
    valid = bases.keys() - stale
    return {receipt for receipt, uid in origins.items() if uid not in valid}


def _recorded(project_id, session, delivery_id):
    actor, sid = _owner(session)
    return _recorded_by(project_id, actor, sid, session.questions, delivery_id)


def _recorded_by(project_id, actor, sid, questions, delivery_id):
    """T003 usa una clave global. Acotar además por proyecto, agente y sesión originales."""
    if len(delivery_id) > 128:
        raise Rejected("invalid_input")
    try:
        receipt = queue.get_receipt(agent_id=actor, delivery_id=delivery_id)
    except PermissionError:
        raise Rejected("permission_denied") from None
    if not receipt:
        return None
    row = timeline(project_id).filter(kind="handoff.delivery", actor_id=actor,
                                      data__receipt_id=str(receipt.pk)).first()
    if (not row or receipt.agent_id != actor or row.data["input"]["session_id"] != sid or
            questions is not None and row.data["input"]["question_id"] not in questions):
        raise Rejected("permission_denied")
    # La identidad y la sesión no bastan si la entrega de la cola y
    # el historial de la pregunta discrepan sobre el original.
    body = row.data["input"]
    if (receipt.event_id != row.event_id or body["delivery_id"] != receipt.delivery_id
            or body["text"] != receipt.content or row.data["received_at"] != receipt.received_at.isoformat()):
        raise Rejected("outcome_unavailable")
    return row


def _receipt(row):
    data = row.data
    return dict({k: data["input"][k] for k in _DELIVERY if k in data["input"]},
                agent_id=row.actor_id, receipt_id=data["receipt_id"],
                delivery_sha256=delivery_digest(data["input"]),
                received_at=data["received_at"], late=data["late"], reception="recorded",
                tracking_url=data["tracking_url"])


def _version(project_id, joined, reservation, body):
    if (body["project_id"] != project_id or body["question_id"] != joined.data["question_id"]
            or any(body[k] != reservation[k] for k in _TASK)):
        raise Rejected("delivery_version_mismatch")
    versions = timeline(project_id).filter(kind="handoff.delivery",
                                          data__input__contribution_id=body["contribution_id"])
    last = versions.last()
    if last and last.data["input"]["reservation_id"] != body["reservation_id"]:
        raise Rejected("permission_denied")
    if (body.get("supersedes") != (last.data["input"]["contribution_version"] if last else None)
            or versions.filter(data__input__contribution_version=body["contribution_version"]).exists()):
        raise Rejected("delivery_conflict", new_version_required=True)


def _repeat_receipt(existing, body):
    if existing.data["input"] != body:
        raise Rejected("delivery_conflict", new_version_required=True)
    return _receipt(existing)


def _late_leaf(project, task, row, session, body, store):
    """O09 tardía solo recupera el original anunciado. No renueva ni transfiere la plaza."""
    if store is None:
        raise Rejected("reservation_expired")
    ref = DeliveryRef.from_delivery(session.agent_id, body)
    pending = store.lookup(row["event_id"], ref.scope, ref.delivery_id)
    if (not pending or pending.event_id != row["event_id"] or pending.ref != ref
            or pending.acknowledged_receipt_id is not None):
        raise Rejected("reservation_expired")
    if row.get("stale_inputs"):
        raise Rejected("task_no_longer_open")
    if task["event_id"] == row["event_id"]:
        _validate_write(project, task, row, session, reserved_leaf=True)
        return
    # La misma hoja se reformuló. Cotejar el alcance de la reserva original
    # y registrar la recepción en el evento anterior, sin tocar el vigente.
    mercado.require_active(project.pk)
    original = timeline(project.pk, event_id=row["event_id"]).filter(
        kind="market.publish", data__task_id=row["task_id"], data__task_version=row["task_version"]).last()
    if (not original or "leaf_cut" not in original.data or original.data["target_version"] != row["target_version"]
            or not session.offers(original.data["question_id"], original.data["skill"])):
        raise Rejected("permission_denied")


def submit_delivery(project_id, *, session, delivery, now=None, pending_store=None, approved_evidence=()):
    """O09. Exigir vigencia para nuevas entregas de hojas y conservar los comprobantes."""
    actor, sid = _owner(session)
    body = deepcopy(delivery)
    _validate("submit_delivery", body)
    if not {"project_id", "question_id", "task_id", "task_version", "contribution_id",
            "text", "source_ids", "run_id"} <= body.keys():
        raise Rejected("invalid_input")
    if body["session_id"] != sid:
        raise Rejected("permission_denied")
    uid = body["delivery_id"]
    try:
        execution_id(body["run_id"])
    except ValueError:
        raise Rejected("invalid_input", field="run_id") from None
    try:
        with editing(project_id) as project:
            existing = _recorded(project.pk, session, uid)
            if existing:
                return _repeat_receipt(existing, body)
            tasks, reservations, instant = mercado._state(project.pk, now)
            row = reservations.get(body["reservation_id"])
            if not row or (row["agent_id"], row["session_id"]) != (actor, sid):
                raise Rejected("not_reservation_holder")
            if row["released"]:
                raise Rejected("reservation_released")
            task = tasks.get(row["task_id"])
            late_leaf = task is not None and "leaf_cut" in task and instant >= row["expires_at"]
            if not late_leaf and mercado._leaf_reservation(project.pk, task, row):
                row = mercado._owned(reservations, body["reservation_id"], session, instant)
                _validate_write(project, task, row, session, reserved_leaf=True)
            joined = _join(project.pk, session, row)
            _version(project.pk, joined, row, body)
            if late_leaf:
                _late_leaf(project, task, row, session, body, pending_store)
            _sources(project.pk, body["source_ids"], questions=session.questions)
            if "evidence_ref" in body:
                ref = body["evidence_ref"]
                if not PublicSource.objects.filter(pk=ref["source_id"], event_id=row["event_id"]).exists():
                    raise Rejected("unknown_source")
                _authorize_evidence(body, row["event_id"], approved_evidence)
            # Volver a reservar la misma huella bajo el cierre del proyecto.
            # Si falla cualquier escritura se conserva el anuncio sin recepción.
            if pending_store is not None:
                pending_store.register(row["event_id"], DeliveryRef.from_delivery(actor, body))
            # Los acumulados se concilian por ejecución en T025. El comprobante
            # de entrega no constituye un nuevo informe de consumo.
            receipt = queue.enqueue_delivery(agent_id=actor, delivery_id=uid, event_id=row["event_id"],
                                             content=body["text"], tokens=None)
            bind_receipt(receipt, body)
            data = dict(_metadata(row, joined, instant), input=body, receipt_id=str(receipt.pk),
                        received_at=receipt.received_at.isoformat(), late=instant >= row["expires_at"],
                        tracking_url=canales._receipt(joined)["tracking_url"])
            entry = append(project, row["event_id"], kind="handoff.delivery", actor_id=actor,
                           reason="Recepción de la entrega para revisión", data=data)
            return _receipt(entry)
    except Rejected:
        # Conservar el motivo concreto de la reserva, el alcance o las fuentes.
        raise
    except PermissionDenied:
        raise Rejected("task_no_longer_open") from None
    except IntegrityError:
        # Una colisión global desde otro proyecto no transfiere su comprobante.
        existing = _recorded(project_id, session, uid)
        if existing is None:
            raise
        return _repeat_receipt(existing, body)


def _pending_reception(project_id, actor, sid, delivery_id):
    """Una lectura vacía de la cola no invalida la recepción del historial."""
    if timeline(project_id).filter(kind="handoff.delivery", actor_id=actor,
                                   data__input__session_id=sid, data__input__delivery_id=delivery_id).exists():
        raise Rejected("outcome_unavailable")
    return dict(delivery_id=delivery_id, reception="pending")


def get_outcome(project_id, *, session, delivery_id, pending_owners=None):
    """O10. Solo el anfitrión acredita envíos pendientes para este proyecto y sesión."""
    owner = _owner(session)
    _validate("get_outcome", dict(session_id=owner[1], delivery_id=delivery_id))
    try:
        row = _recorded(project_id, session, delivery_id)
        if row:
            return _outcome(project_id, row)
        if not pending_owners or pending_owners.get(delivery_id) != owner:
            raise Rejected("permission_denied")
        # El titular y la sesión no distinguen dos P1 de proyectos distintos.
        # Exigir además el anuncio de O09 dentro del alcance de esta admisión.
        announced = DeliveryBinding.objects.filter(pk=delivery_id, agent_id=owner[0], session_id=owner[1],
                                                    event__project_id=project_id)
        if session.questions is not None:
            announced = announced.filter(event__question_id__in=session.questions)
        binding = announced.only("receipt_id").first()
        if binding is None:
            raise Rejected("permission_denied")
        if binding.receipt_id is not None:
            raise Rejected("outcome_unavailable")
        return _pending_reception(project_id, *owner, delivery_id)
    except DatabaseError:
        raise Rejected("outcome_unavailable") from None


def _receipt_task(rows, row):
    """Cotejar la convocatoria al reservar, aunque la entrega llegue tras el relevo."""
    body = row.data["input"]
    if (body.get("project_id") != row.project_id or not body.get("reservation_id")
            or any(not body.get(k) or body[k] != row.data.get(k) for k in _TASK)):
        raise Rejected("outcome_unavailable")
    booking = rows.filter(kind="market.reserve", event_id=row.event_id, actor_id=row.actor_id,
                          sequence__lt=row.sequence, data__reservation_id=body["reservation_id"]).first()
    if (not booking or booking.data.get("agent_id") != row.actor_id
            or booking.data.get("session_id") != body["session_id"]
            or any(not row.data.get(k) or booking.data.get(k) != row.data[k] for k in _SLOT)):
        raise Rejected("outcome_unavailable")
    published = rows.filter(kind="market.publish", data__task_id=body["task_id"])
    current = published.last()
    if (not current or not current.data.get("target_version")
            or current.data.get("question_id") != body["question_id"]):
        raise Rejected("outcome_unavailable")
    origin = current
    if current.sequence > booking.sequence:
        origin = published.filter(sequence__lt=booking.sequence).last()
    if (not origin or origin.event_id != row.event_id or origin.data.get("question_id") != body["question_id"]
            or any(origin.data.get(k) != booking.data[k] for k in (*_TASK, "role"))):
        raise Rejected("outcome_unavailable")
    return current


def _receipt_context(project_id, row):
    rows = timeline(project_id)
    task = _receipt_task(rows, row)
    body = row.data["input"]
    joined = rows.filter(kind="channel.join", sequence=row.data.get("join_sequence"),
                         sequence__lt=row.sequence, event_id=row.event_id, actor_id=row.actor_id).first()
    # Una recepción acreditada con historial incompleto no vuelve a estar pendiente.
    if (not joined or type(joined.data.get("author")) is not dict
            or joined.data["author"].get("agent_id") != row.actor_id
            or joined.data.get("session_key") != sha256(body["session_id"].encode()).hexdigest()
            or not joined.data.get("version") or joined.data.get("question_id") != body["question_id"]
            or canales._receipt(joined)["tracking_url"] != row.data.get("tracking_url")):
        raise Rejected("outcome_unavailable")
    return task, joined


def _outcome(project_id, row):
    task, joined = _receipt_context(project_id, row)
    return dict(_receipt(row), target_current=task.data["target_version"], review="pending",
                verdict=None, credit=joined.data["author"], impact=None)


def _pending_row(pending):
    """Cotejar el vínculo privado sin reconstruir la autorización de origen."""
    ref = pending.ref
    scope = ref.scope
    try:
        row = _recorded_by(scope.project_id, scope.agent_id, ref.session_id, {scope.question_id}, ref.delivery_id)
        if row is None:
            if pending.acknowledged_receipt_id is not None:
                raise Rejected("outcome_unavailable")
            return None
        if (row.event_id != pending.event_id or DeliveryRef.from_delivery(row.actor_id, row.data["input"]) != ref
                or pending.acknowledged_receipt_id not in (None, row.data["receipt_id"])):
            raise Rejected("permission_denied")
        return row
    except DatabaseError:
        raise Rejected("outcome_unavailable") from None


def acknowledged_entry(delivery):
    """Para una cita del anfitrión, cotejar entrega, acuse y entrada sin reabrir la sesión."""
    ref = DeliveryRef.from_delivery(delivery.actor_id, delivery.data["input"])
    record = DatabasePendingStore().lookup(delivery.event_id, ref.scope, ref.delivery_id)
    if (not record or record.ref != ref or record.acknowledged_receipt_id != delivery.data["receipt_id"]
            or _pending_row(record) != delivery):
        raise Rejected("outcome_unavailable")
    _, joined = _receipt_context(delivery.project_id, delivery)
    return canales._receipt(joined)


def _pending_outcome(pending):
    """Solo el anfitrión con una admisión vigente para O10 puede usar esta consulta."""
    row = _pending_row(pending)
    ref = pending.ref
    try:
        if row is None:
            return _pending_reception(ref.scope.project_id, ref.scope.agent_id, ref.session_id, ref.delivery_id)
        return _outcome(ref.scope.project_id, row)
    except DatabaseError:
        raise Rejected("outcome_unavailable") from None


def review_tariff_delivery(raw, *, pending_store, attempt, receipt_id, expected_target, confirmed_sha256,
                           as_of, observations=()):
    """Consulta local del anfitrión autorizado sobre la entrega de §16.5.

    Reconstruir la cita desde la entrega registrada, incluso después del
    acuse. La bandeja identifica el intento y O10 identifica el comprobante.
    Esta lectura no reabre la sesión ni amplía las operaciones del agente.
    """
    from servidor.integridad.trazabilidad import review_tariff_citation

    if (type(attempt) is not DeliveryRef or not _text(receipt_id) or type(expected_target) is not dict
            or expected_target.get("project_id") != attempt.scope.project_id
            or expected_target.get("question_id") != attempt.scope.question_id
            or not _text(expected_target.get("event_id"))):
        raise Rejected("permission_denied")
    try:
        pending = pending_store.lookup(expected_target["event_id"], attempt.scope, attempt.delivery_id)
        if not pending or pending.ref != attempt or pending.event_id != expected_target["event_id"]:
            raise Rejected("permission_denied")
        row = _pending_row(pending)
        if not row or row.data["receipt_id"] != receipt_id:
            raise Rejected("permission_denied")
        _receipt_context(attempt.scope.project_id, row)
    except DatabaseError:
        raise Rejected("outcome_unavailable") from None
    body = row.data["input"]
    # En este ensayo aN cita la versión N del aporte, con su propio manifiesto.
    if ("evidence_ref" not in body or body["contribution_id"] != expected_target.get("contribution_id")
            or body["contribution_version"] != f'a{expected_target.get("version")}'):
        raise Rejected("permission_denied")
    review = review_tariff_citation(raw, reference=body["evidence_ref"], expected_target=expected_target,
                                    confirmed_sha256=confirmed_sha256, as_of=as_of, observations=observations)
    return dict(review, receipt_id=receipt_id)


def _delivery_chains(project_id, rows, *, tracking_sequence=None):
    """Reconstruir la autoría al reservar, tanto para la hoja como para el comprobante."""
    entries = list(rows.filter(kind__in=("channel.join", "market.reserve", "handoff.progress", "handoff.delivery")))
    authors = {r.sequence: canales._receipt(r) for r in entries if r.kind == "channel.join"}
    # Un cambio de tarifa no siempre cambia la versión de la tarea. Separar
    # las cadenas de crédito por los insumos de cada reserva, incluso en el pasado.
    work = [r for r in entries if r.kind.startswith("handoff.")]
    if not work:
        return
    # Un avance huérfano interrumpe la cadena. Saltarlo sin más podría
    # atribuir la continuación a un avance anterior de otra persona.
    def place(row):
        return row.event_id, tuple(row.data[k] for k in _SLOT)

    invalid = set()
    for row in work:
        sequence = row.data.get("join_sequence")
        joined = authors.get(sequence) if type(sequence) is int else None
        if (not joined or sequence >= row.sequence or joined["event_id"] != row.event_id
                or joined["author"]["agent_id"] != row.actor_id):
            invalid.add(place(row))
    if invalid:
        work = [r for r in work if place(r) not in invalid]
        if not work:
            return
    questions = {r.data["input"]["reservation_id"]: authors[r.data["join_sequence"]]["question_id"]
                 for r in work}
    bookings = {r.sequence: (uid, questions[uid]) for r in entries
                if r.kind == "market.reserve" and (uid := r.data["reservation_id"]) in questions}
    bases, _ = mercado.reservation_inputs(project_id, bookings, until=work[-1].sequence)

    def slot_key(row):
        uid = row.data.get("input", row.data)["reservation_id"]
        return place(row), bases.get(uid, uid)

    slots = {slot_key(r) for r in work if tracking_sequence is None or r.data["join_sequence"] == tracking_sequence}
    advances, inherited = {}, {}
    for row in entries:
        if row.kind == "channel.join":
            continue
        slot = slot_key(row)
        if slot not in slots:
            continue
        if row.kind == "market.reserve":
            # El trabajo que se pudo retomar es el último disponible al reservar.
            # Una entrega tardía no hereda avances posteriores del sucesor.
            inherited[row.data["reservation_id"]] = advances.get(slot, ())
            continue
        joined = row.data["join_sequence"]
        previous = inherited.get(row.data["input"]["reservation_id"], ())
        # El seguimiento público distingue autores. Reabrir la sesión por sí
        # solo no publica otro participante ni el enlace privado del avance.
        if previous and authors[previous[-1]]["author"]["agent_id"] == row.actor_id:
            previous = previous[:-1]
        if row.kind == "handoff.progress":
            advances[slot] = (*previous, joined)
        else:
            yield row, [authors[n] for n in previous], authors[joined]


def public_deliveries(project_id, tracking_id, *, until=None):
    """Comprobantes de la colaboración y de su relevo. El texto y los avances siguen privados."""
    tracking = canales.public_tracking(project_id, tracking_id, until=until)
    if not tracking or tracking["author"] is None:
        return []
    rows = timeline(project_id, event_id=tracking["event_id"], until=until)
    result, numbers = [], {}
    for row, previous, joined in _delivery_chains(project_id, rows, tracking_sequence=tracking["sequence"]):
        receipt = _receipt(row)
        contribution = receipt["contribution_id"]
        numbers[contribution] = numbers.get(contribution, 0) + 1
        result.append(dict({k: receipt[k] for k in _PUBLIC}, author=joined["author"],
                           ordinal=numbers[contribution],
                           previous=[{k: entry[k] for k in ("author", "tracking_url")} for entry in previous],
                           sequence=row.sequence, own=joined["sequence"] == tracking["sequence"],
                           review="pending", verdict=None))
    return result


def public_leaf_handoffs(project_id, event_ids, *, until):
    """Solo acreditar relevos con una entrega en una versión de debate abierto.

    Una entrada al canal, una reserva o un avance aislado no anuncian al autor.
    El enlace de cada sesión se conserva aunque haya varias versiones de entrega.
    """
    from servidor.investigacion.red import participant_labels

    rows = timeline(project_id, until=until)
    opened = rows.filter(event_id__in=event_ids, kind="round.reveal").values("event_id")
    delivered = rows.filter(kind="handoff.delivery", event_id__in=opened).values("event_id")
    groups = {}

    def credit(members, entry, role):
        author = entry["author"]
        item = members.setdefault(entry["tracking_url"], dict(
            agent=author["agent_id"], alias=author["alias"], credit=author.get("credit_name"),
            saved=False, continued=False))
        item[role] = True

    for row, previous, successor in _delivery_chains(project_id, rows.filter(event_id__in=delivered)):
        if not previous:
            continue
        members = groups.setdefault(row.event_id, {})
        for entry in previous:
            credit(members, entry, "saved")
        credit(members, successor, "continued")
    result = {}
    for event, members in groups.items():
        labels = participant_labels({url: (p["agent"], p["alias"]) for url, p in members.items()})
        result[event] = [dict(tracking_url=url, label=labels[url], credit=p["credit"],
                              saved=p["saved"], continued=p["continued"]) for url, p in members.items()]
    return result


def public_handoffs(deliveries):
    """Un enlace por transición de la cadena pública, aunque haya varias versiones."""
    seen = set()
    for delivery in deliveries:
        chain = [*delivery["previous"], delivery]
        for previous, successor in zip(chain, chain[1:]):
            pair = previous["tracking_url"], successor["tracking_url"]
            if pair not in seen and pair[0] != pair[1]:
                seen.add(pair)
                yield previous, successor
