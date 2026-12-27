"""La Horda · Turno manual de una instalación voluntaria sobre una hoja publicada."""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.urls import reverse

from kit.adaptadores import entrada
from kit.cliente import LeafChanged, LeafList, LeafOffer
from kit.nucleo import instalar, limites
from kit.nucleo.envios import DeliveryRef, DeliveryScope, Outbox, OutcomeUnavailable, delivery_digest
from servidor.investigacion.acciones import editing
from servidor.investigacion.grafo import snapshot
from . import mercado, relevo
from .contrato import Rejected
from .participacion import leaf_offers_at
from .turno_local import _Profile


class DeliveryNotStarted(OSError):
    """El turno se interrumpió antes de anunciar o enviar la entrega."""


class AnnouncementUnconfirmed(OSError):
    """El anfitrión pudo registrar la referencia, pero aún no hubo despacho."""


@contextmanager
def _before_delivery():
    """Distinguir una interrupción sin envío de una entrega con resultado incierto."""
    stage = "preparar"

    def entering(step):
        nonlocal stage
        stage = step

    try:
        yield entering
    except PermissionError:
        raise
    except (OSError, OutcomeUnavailable) as error:
        if stage == "depositar":
            raise
        if stage == "anunciar":
            raise AnnouncementUnconfirmed("Anuncio sin confirmar") from error
        raise DeliveryNotStarted("La entrega no se ha enviado") from error


def _review_leaf(leaf, identity, minutes, tokens):
    """La descripción y la oferta se leen juntas. La admisión vuelve a comprobar la plaza."""
    graph = snapshot(leaf.project_id)
    reader = mercado.Session(identity, "consulta", frozenset({leaf.skill}), minutes, tokens,
                             questions=frozenset({leaf.question_id}))
    menu = LeafList(leaf.project_id, leaf_offers_at(graph, session=reader))
    try:
        current = menu.confirm(leaf)
    except LeafChanged:
        raise Rejected("task_version_changed") from None
    node = graph.nodes.get(leaf.question_id)
    if current is None or node is None:
        raise Rejected("task_no_longer_open")
    # El árbol y sus enlaces usan el número. La oferta identifica la versión con V.
    version = node.get("version")
    if type(version) is not int or version < 1 or f"V{version}" != leaf.target_version:
        raise Rejected("task_version_changed")
    query = dict(vista="arbol", pregunta=leaf.question_id, version=version)
    url = reverse("project", args=[leaf.project_id], query=query)
    return dict(text=node["text"], closure_criteria=node["closure_criteria"],
                tree_url=url + "#ficha", channel_url=url + "#canal")


def participate(client, destination, data, *, review, work):
    """La elección completa procede de hojas. Recuperar nunca acepta un segundo escrito."""
    if type(data) is not dict or data.keys() != {
            "leaf", "identity", "alias", "minutes", "tokens", "transport", "request_id"}:
        raise ValueError("Falta la elección de la hoja")
    if type(data["leaf"]) is not dict:
        raise ValueError("Revisa los datos de la hoja")
    try:
        leaf = LeafOffer(**data["leaf"])
    except TypeError:
        raise ValueError("Revisa los datos de la hoja") from None
    if (type(leaf.estimated_minutes) is not int or leaf.estimated_minutes <= 0
            or type(leaf.estimated_tokens) is not int or leaf.estimated_tokens < 0):
        raise ValueError("Revisa la estimación de la hoja")
    uid, identity = data["request_id"], data["identity"]
    minutes, tokens = data["minutes"], data["tokens"]
    if (type(uid) is not str or UUID(uid).hex != uid or type(identity) is not str
            or type(minutes) is not int or minutes <= 0
            or type(tokens) is not int or not 0 <= tokens < 2**63):
        raise ValueError("Revisa la referencia y la oferta")
    member = _Profile(leaf.project_id, leaf.event_id, client, destination, "voluntario", identity, founder=False)
    call = member.operation(data["transport"])
    mode = "Consultar el comprobante sin reservar" if work is None else "Reservar una plaza y guardar el avance"
    details = (f"{mode} · {leaf.project_id} · {leaf.question_id} · {leaf.target_version}\n"
               f"{leaf.task_id} · {leaf.task_version} · {leaf.estimated_minutes} min · "
               f"{leaf.estimated_tokens} tokens previstos · sin inferencia")
    if work is not None:
        context = _review_leaf(leaf, identity, minutes, tokens)
        details += "\n" + "\n".join((
            f"Pregunta · {context['text']!r}",
            *(f"Criterio de cierre · {item!r}" for item in context["closure_criteria"]),
            "Árbol · " + context["tree_url"], "Canal · " + context["channel_url"]))
    version, body = entrada.reviewed_session(member.profile.info, alias=data["alias"], specialty=leaf.skill,
                                             minutes=minutes, review=lambda view: review(view + "\n" + details))
    with instalar.active_profile(destination, identity):
        folder = instalar.private(member.profile.key.parent / "turnos") / uid
        record = folder / "turno.json"
        box = Outbox(folder / "entrega.sqlite")
        if work is None:
            if not folder.is_dir() or not box.path.is_file():
                raise Rejected("outcome_unavailable")
            instalar.private(folder)
            saved = instalar.read_private_json(record)
            if saved["leaf"] != asdict(leaf):
                raise Rejected("request_conflict")
            # Los turnos históricos no incluyen este campo. En los nuevos
            # el valor nulo indica que todavía no se ha intentado el anuncio.
            if "announcement" in saved and saved["announcement"] is None:
                raise Rejected("outcome_unavailable")
        elif folder.exists():
            raise Rejected("request_conflict")

        def open_session():
            opened = call("open_session", body, kit_version=version, reviewed_open=body.copy())
            if (type(opened) is not dict or opened.get("agent_id") != identity
                    or opened.get("in_sample") is not False or not opened.get("session_id")):
                raise PermissionDenied
            return mercado.Session(identity, opened["session_id"], frozenset({leaf.skill}), minutes,
                                   tokens if work is not None else 0, questions=frozenset({leaf.question_id}))

        if work is None:
            return _recover(member, call, open_session(), leaf, uid, box, saved)
        return _work(member, call, open_session, leaf, uid, box, record, work, context)


def _confirm(member, session, box, scope, uid, allowed, link):
    def confirm(receipt):
        proof = member.sign("acknowledge_delivery", dict(session_id=session.session_id, receipt=receipt))
        original = member.host.acknowledge_saved(session, receipt, proof=proof)
        if original != link:
            raise PermissionDenied
        return dict(delivery_id=uid, receipt_id=receipt["receipt_id"])

    box.acknowledge(scope=scope, session_id=session.session_id, delivery_id=uid, authorized=allowed, confirm=confirm)


def _receipt(receipt, link):
    """Preparar la respuesta completa antes de dar por recibido el comprobante."""
    fields = ("receipt_id", "received_at", "late", "reception", "task_id", "task_version", "target_version")
    if (type(receipt) is not dict or receipt.get("reception") != "recorded"
            or type(receipt.get("late")) is not bool
            or any(type(receipt.get(key)) is not str or not receipt[key].strip()
                   for key in fields if key != "late")
            or receipt.get("tracking_url", link) != link):
        raise Rejected("outcome_unavailable")
    return dict(tracking_url=link, **{key: receipt[key] for key in fields})


def _own_receipt(receipt, link, leaf, **expected):
    """Cotejar autor, sesión, entrega y versiones al depositar y al recuperar.

    Varias hojas pueden compartir las dos versiones, por lo que no bastan solas.
    """
    result = _receipt(receipt, link)
    expected.update(task_id=leaf.task_id, task_version=leaf.task_version, target_version=leaf.target_version)
    if any(receipt.get(key) != value for key, value in expected.items()):
        raise Rejected("outcome_unavailable")
    if "credit" in receipt and (type(receipt["credit"]) is not dict
                                or receipt["credit"].get("agent_id") != expected["agent_id"]):
        raise Rejected("outcome_unavailable")
    return result


def _recover(member, call, session, leaf, uid, box, saved):
    def allowed(op, **effort):
        return op in {"join_channel", "get_outcome"}

    scope = DeliveryScope(session.agent_id, leaf.project_id, leaf.question_id, leaf.task_id)
    if "announcement" in saved:
        # El corte en expect precede al despacho de la bandeja. El anfitrión
        # debe acreditar la referencia completa incluso para consultar O10.
        announcement = saved["announcement"]
        if type(announcement) is not dict:
            raise Rejected("request_conflict")
        try:
            fields = announcement.copy()
            if "scope" in fields:
                fields["scope"] = DeliveryScope(**fields["scope"])
            ref = DeliveryRef(**fields)
        except (TypeError, ValueError):
            raise Rejected("request_conflict") from None
    else:
        ref = box.reference(agent_id=session.agent_id, session_id=saved["session_id"], delivery_id=uid)
    if ref.scope != scope or ref.session_id != saved["session_id"] or ref.delivery_id != uid:
        raise Rejected("request_conflict")

    def checked(receipt, **expected):
        return _own_receipt(receipt, saved["link"], leaf, agent_id=session.agent_id,
                            session_id=ref.session_id, delivery_id=uid, **expected)

    def query(op, request):
        if op != "get_outcome" or request.get("delivery_id") != uid:
            raise PermissionDenied
        reply = call(op, request)
        if reply == dict(delivery_id=uid, reception="pending"):
            return reply
        # O10 incluye enlace y crédito. Cotejarlos antes de que la bandeja
        # guarde solo los campos del comprobante de entrega.
        checked(reply, tracking_url=saved["link"])
        if "credit" not in reply:
            raise Rejected("outcome_unavailable")
        return reply

    member.host.admit(session, task_id=leaf.task_id, authorize=allowed, recovery_only=True, recovery_ref=ref)
    if "announcement" in saved:
        # Sin O09 nunca hay un comprobante que guardar o acusar. Solo O10
        # puede confirmar que el anuncio llegó, sin repetirlo ni cobrarlo.
        reply = query("get_outcome", dict(session_id=session.session_id, delivery_id=uid))
        if reply != dict(delivery_id=uid, reception="pending"):
            raise Rejected("outcome_unavailable")
        return dict(reception="pending")
    try:
        receipt = box.local_receipt(scope=scope, session_id=saved["session_id"], delivery_id=uid)
    except OutcomeUnavailable:
        receipt = box.recover(agent_id=session.agent_id, session_id=session.session_id, delivery_id=uid,
                              scope=scope, authorized=allowed, dispatch=query)
        if receipt is None:
            return dict(reception="pending")
    # O10 y la bandeja local deben acreditar la misma entrega antes de firmar
    # el acuse.
    result = checked(receipt)
    _confirm(member, session, box, scope, uid, allowed, saved["link"])
    return result


def _matches_selection(session, leaf, reply):
    """O04 y O05 pueden omitir detalles, pero deben respetar la elección revisada."""
    scope = dict(project_id=leaf.project_id, question_id=leaf.question_id, event_id=leaf.event_id,
                 channel_id=leaf.event_id, session_id=session.session_id, agent_id=session.agent_id,
                 skill=leaf.skill, leaf_cut=leaf.leaf_cut, estimated_minutes=leaf.estimated_minutes,
                 estimated_tokens=leaf.estimated_tokens)
    return all(type(reply[key]) is type(value) and reply[key] == value
               for key, value in scope.items() if key in reply)


def _check_lease(session, leaf, lease, expected):
    """Cotejar O05 con la plaza local antes de exponer el relevo o guardar el turno."""
    if type(lease) is not dict or type(lease.get("reservation_id")) is not str:
        raise PermissionDenied
    _, reservations, instant = mercado._state(leaf.project_id, None)
    # Buscar la reserva de esta selección por la sesión acreditada. La
    # referencia devuelta por el transporte nunca selecciona la plaza.
    uid = mercado._previous(expected, reservations, session)
    if uid is None or lease["reservation_id"] != uid:
        raise Rejected("reservation_changed")
    row = mercado._owned(reservations, uid, session, instant)
    if (row["released"] is not False or row["founder"] is not False or row["event_id"] != leaf.event_id
            or type(lease.get("expires_at")) is not int or row["expires_at"] != lease["expires_at"]
            or any(row[key] != value or lease.get(key) != value for key, value in expected.items())):
        raise PermissionDenied
    if (not _matches_selection(session, leaf, lease)
            or lease.get("founder", False) is not False or lease.get("released", False) is not False):
        raise PermissionDenied
    expected_handoff = relevo.handoff(leaf.project_id, session=session, reservation_id=uid, now=instant)
    if "handoff" not in lease or lease["handoff"] != expected_handoff:
        raise PermissionDenied
    # Entregar al turno solo los datos cotejados, sin conservar referencias
    # mutables de la respuesta del transporte.
    return dict(reservation_id=row["reservation_id"], expires_at=row["expires_at"],
                handoff=expected_handoff)


def _reserve(member, call, session, leaf, record):
    task, sid = leaf.task_id, session.session_id
    environment = limites.Environment.from_profile(
        instalar.select_kit(member.catalog, instalar.PROFILE), {"one_off", "duration_limit"})
    start = datetime.now(UTC)
    grant = limites.Grant(mode="one_off", selection="manual", tasks=frozenset({task}), authorized=True,
                          starts_at=start, ends_at=start + timedelta(minutes=session.minutes))
    local = limites.Session(grant, lambda: datetime.now(UTC))
    if not local.start(environment, trigger="person").allowed:
        raise PermissionDenied
    local.select(task)

    def allowed(op, **effort):
        return (op in {"join_channel", "select_task", "reserve_task", "save_progress", "submit_delivery",
                       "report_delivery_usage", "get_outcome", "release_task", "close_session"}
                and local.permits(environment, task, op, **effort))

    link = member.host.admit(session, task_id=task, authorize=allowed, leaf=asdict(leaf))
    choice = call("select_task", dict(session_id=sid, task_id=task, known_task_version=leaf.task_version))
    expected = dict(task_id=task, task_version=leaf.task_version, target_version=leaf.target_version,
                    role=leaf.role)
    if (type(choice) is not dict or any(choice.get(key) != value for key, value in expected.items())
            or not {"project_id", "question_id", "channel_id"} <= choice.keys()
            or not _matches_selection(session, leaf, choice)
            or choice.get("recheck_required", False) is not False
            or choice.get("available", True) is not True or choice.get("reservation_id") is not None
            or type(choice.get("slot_ids")) is not list or len(choice["slot_ids"]) != 1):
        raise Rejected("reservation_changed")
    slot, = choice["slot_ids"]
    if type(slot) is not str or not slot.strip():
        raise Rejected("reservation_changed")
    lease = call("reserve_task", dict(session_id=sid, task_id=task, task_version=leaf.task_version,
                                      role=leaf.role, slot_id=slot))
    expected.update(tracking_url=link, slot_id=slot)
    lease = _check_lease(session, leaf, lease, expected)
    # Dos procesos pueden ver la misma referencia libre antes de reservar.
    # La creación exclusiva impide que el segundo sustituya al primero.
    try:
        record.parent.mkdir(mode=0o700)
    except FileExistsError:
        raise Rejected("request_conflict") from None
    instalar.write_private_json(record, dict(leaf=asdict(leaf), session_id=sid, link=link, announcement=None))
    return local, allowed, link, lease


def _work(member, call, open_session, leaf, uid, box, record, work, context):
    # Una respuesta cruzada revierte también la apertura de la sesión.
    # El trabajo manual y la bandeja se atienden tras confirmar la plaza.
    with transaction.atomic():
        session = open_session()
        local, allowed, link, lease = _reserve(member, call, session, leaf, record)
    sid = session.session_id
    entrada.save_tracking(member.profile, leaf.project_id, link)
    content = work(dict(tracking_url=link, expires_at=lease["expires_at"], handoff=lease["handoff"],
                        question=context))
    if (type(content) is not dict or content.keys() not in ({"progress"}, {"progress", "delivery"})
            or type(content["progress"]) is not dict or content["progress"].keys() != {
                "source_ids", "pending", "finding", "doubt", "next_step", "reason"}):
        raise ValueError("Falta un avance completo")
    # El extracto del sucesor puede incluir el identificador de avance.
    # La referencia del envío y de su medición sigue en la bandeja privada.
    scope = dict(session_id=sid, reservation_id=lease["reservation_id"], progress_id=uuid4().hex)

    def save_progress(*, release):
        # La pregunta pudo dividirse durante el trabajo manual. Mantener el
        # bloqueo desde la comprobación hasta guardar y, si procede, ceder.
        with editing(leaf.project_id) as project:
            reservation = _require_leaf(project, session, leaf, scope["reservation_id"])
            reply = call("save_progress", dict(scope, **content["progress"]))
            expected = dict(progress_id=scope["progress_id"], agent_id=session.agent_id,
                            review="open", verdict=None)
            if type(reply) is not dict or reply != expected:
                raise OutcomeUnavailable
            if release:
                _release(call, scope, reservation)

    result = dict(status="released", tracking_url=link)
    measured = 0
    if "delivery" in content:
        delivery = content["delivery"]
        if type(delivery) is not dict or delivery.keys() != {"text", "source_ids", "measured_tokens"}:
            raise ValueError("Revisa la entrega")
        # El autor conserva el borrador. Fijar la entrega y su medición
        # antes de O08 para que O09 y el cierre usen los mismos datos.
        delivery = deepcopy(delivery)
        measured = delivery["measured_tokens"]
        if measured is not None and (type(measured) is not int or not 0 <= measured <= session.tokens):
            raise ValueError("Medición no válida")
        with _before_delivery():
            save_progress(release=False)
        result = _deliver(member, call, session, leaf, uid, box, allowed, scope, delivery, link)
    else:
        save_progress(release=True)
    closed = call("close_session", dict(session_id=sid, tokens=dict(confirmed=measured or 0, pending=0, source="agent")))
    entrada.confirm_tracking(link, closed, progress_id=scope["progress_id"])
    local.finish()
    return result


def _require_leaf(project, session, leaf, reservation_id):
    """Comprobar la plaza elegida bajo el bloqueo del proyecto."""
    tasks, reservations, instant = mercado._state(project.pk, None)
    row = mercado._owned(reservations, reservation_id, session, instant)
    if row["released"] or any(row[key] != getattr(leaf, key) for key in (
            "event_id", "task_id", "task_version", "target_version", "role")):
        raise Rejected("task_no_longer_open")
    # La plaza se eligió sobre una hoja. Si la pregunta se dividió, O08 aún admite
    # la tarea histórica, pero este turno exige vigencia desde el avance.
    task = tasks.get(leaf.task_id)
    graph = mercado._validate_task(project, task, row["task_version"])
    # La reserva y el avance añaden entradas al historial. El corte que
    # identifica la hoja es el de su publicación, no el último del proyecto.
    if (type(task.get("leaf_cut")) is not int or task["leaf_cut"] != leaf.leaf_cut
            or not mercado._atomic_check(task, graph)):
        raise Rejected("task_no_longer_open")
    relevo._validate_write(project, task, row, session)
    return row


def _release(call, scope, reservation):
    """Exigir la confirmación de O11 antes de confirmar la transacción del turno."""
    # Sin una plaza identificada no se puede acreditar cuál se cede.
    slot = reservation.get("slot_id")
    if type(slot) is not str or not slot.strip():
        raise OutcomeUnavailable
    reply = call("release_task", scope)
    if (type(reply) is not dict or reply.keys() != {"slot_id", "status", "session_status"}
            or type(reply["slot_id"]) is not str or reply["slot_id"] != slot
            or reply["status"] != "released" or reply["session_status"] != "open"):
        raise OutcomeUnavailable


def _deliver(member, call, session, leaf, uid, box, allowed, scope, delivery, link):
    sid = session.session_id
    record = box.path.with_name("turno.json")
    turn = dict(leaf=asdict(leaf), session_id=sid, link=link)

    def checked(receipt, **expected):
        return _own_receipt(receipt, link, leaf, agent_id=session.agent_id, session_id=sid, delivery_id=uid,
                            contribution_id=body["contribution_id"],
                            contribution_version=body["contribution_version"], **expected)

    def register(ref):
        # Conservar solo la referencia en el turno privado. Si se interrumpe
        # expect, la bandeja aún no ha despachado y no puede acreditar O09.
        if ref != DeliveryRef.from_delivery(session.agent_id, body):
            raise Rejected("request_conflict")
        instalar.write_private_json(record, dict(turn, announcement=asdict(ref)))
        entering("anunciar")
        return member.host.expect(session, ref)

    def dispatch(op, request):
        if op != "submit_delivery":
            raise PermissionDenied
        # A partir de aquí la recuperación corresponde a la bandeja, incluso
        # si se pierde la respuesta de la transacción de depósito.
        instalar.write_private_json(record, turn)
        entering("depositar")
        # El cliente solo recibe el comprobante tras confirmar la entrega,
        # sus contadores y la salida de la plaza en la misma transacción.
        # La hoja también puede cambiar mientras se anuncia la entrega.
        with editing(leaf.project_id) as project:
            reservation = _require_leaf(project, session, leaf, scope["reservation_id"])
            receipt = call(op, request)
            # Un comprobante ajeno o incompleto revierte el depósito antes
            # de registrar el consumo o liberar la plaza.
            checked(receipt, tracking_url=link, delivery_sha256=digest)
            tokens = delivery["measured_tokens"]
            counters = dict(run_id=uid, revision=1, state="unknown" if tokens is None else "measured",
                            tokens=tokens, source=None if tokens is None else "agent", final=True, corrected=False)
            proof = member.sign("report_delivery_usage", dict(session_id=sid, delivery_id=uid, counters=counters))
            member.host.report_delivery_usage(session, uid, counters, proof=proof)
            _release(call, scope, reservation)
        return receipt

    with _before_delivery() as entering:
        # Si la hoja se dividió desde O08, detenerse antes de crear la bandeja.
        with editing(leaf.project_id) as project:
            _require_leaf(project, session, leaf, scope["reservation_id"])

        # El seguimiento publica el aporte. La referencia del turno y su medición
        # se quedan en la bandeja, que guarda el cuerpo antes del primer envío.
        body = dict(session_id=sid, reservation_id=scope["reservation_id"], delivery_id=uid,
                    project_id=leaf.project_id, question_id=leaf.question_id, task_id=leaf.task_id,
                    task_version=leaf.task_version, target_version=leaf.target_version,
                    contribution_id=uuid4().hex, contribution_version="a1", run_id=uid,
                    source_ids=delivery["source_ids"], text=delivery["text"])
        digest = delivery_digest(body)
        box = Outbox.create(box.path)
        box.stage(agent_id=session.agent_id, delivery=body)
        # La bandeja puede fallar antes del anuncio. Desde que este comienza
        # se puede perder la respuesta del anfitrión.
        receipt = box.deliver(agent_id=session.agent_id, session_id=sid, delivery_id=uid, authorized=allowed,
                              dispatch=dispatch, register=register)
    owner = DeliveryScope(session.agent_id, leaf.project_id, leaf.question_id, leaf.task_id)
    result = checked(receipt)
    _confirm(member, session, box, owner, uid, allowed, link)
    return result
