"""Aporte documental público y seguimiento sin abrir enlaces ni descargar archivos."""

from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from hmac import compare_digest, digest
from html import unescape
import time
from urllib.parse import unquote, urlsplit
from uuid import UUID

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import ProhibitNullCharactersValidator, validate_email
from django.db import transaction
from django.utils.text import normalize_newlines
from django.utils.translation import gettext_lazy, gettext_noop
from django.views.decorators.debug import sensitive_variables

from servidor.investigacion.acciones import append, editing, text, timeline
from servidor.investigacion.grafo import snapshot
from servidor.investigacion.models import ResearchEvent
from servidor.investigacion.validacion_aportes import (
    DETAIL, DOCUMENT, DOCUMENT_ERROR, REVIEW_LABELS, AnswerError, Field, disputed, document_url,
    excerpt_discrepancies, form_for, review_stage, same_clarification, validate_clarification,
)
from servidor.telemetria.models import QuestionEvent
from .estado import pause_state
from .models import PublicSource, SourceAuthor, SourceClarification, SourceReportConsent, SourceReview, SourceReviewNote
from .proyectos import require_administrator


STATES = {
    "examining": "En revisión",
    "more_information": "Hace falta una aclaración",
    "referred": "Enviada a evaluación científica",
    "unavailable": "No se pudo consultar la fuente",
}
NOTICE = "Aviso editorial"
REPORT_COPY_ERROR = gettext_noop("Quita el correo privado de los campos públicos del aporte.")
PREVIEW_SECONDS = 15 * 60
CLARIFICATION_LABELS = {
    "pending": gettext_noop("Aclaración pendiente de revisión"),
    "validated": gettext_noop("Aclaración validada"),
    "superseded": gettext_noop("Aclaración sustituida"),
    "closed": gettext_noop("Aclaración sin validar · Solicitud cerrada"),
}


class SourceInputError(ValueError):
    """Campo que se debe corregir antes de volver a enviar el aporte."""

    def __init__(self, field, message):
        super().__init__(message)
        self.field = field


@sensitive_variables()
def _copies_contact(value, address):
    """Comparar sin alterar el original. Una URL puede incluir otra URL o entidades HTML."""
    value = value or ""
    address = address.casefold()
    if address in value.casefold():
        return True
    for _ in range(2):
        decoded = unquote(value)
        plain = unescape(decoded)
        if plain == value:
            break
        if address in decoded.casefold() or address in plain.casefold():
            return True
        value = plain
    return False


@sensitive_variables()
def report_address(report, public_fields, answers):
    """Validar una solicitud de ensayo sin incorporarla a la identidad pública ni al recibo."""
    if report["monthly_report"] not in ("", "1"):
        raise SourceInputError("monthly_report", "Indica una sola vez si quieres recibir el informe mensual.")
    if not report["monthly_report"]:
        return None
    address = (report["report_email"] or "").strip()
    domain = address.rpartition("@")[2].lower()
    try:
        validate_email(address)
        if len(address) > 254 or not (domain in {"example.org", "example.com", "example.net"}
                                     or domain.endswith((".example", ".test", ".invalid"))):
            raise ValidationError("dominio")
    except ValidationError:
        raise SourceInputError(
            "report_email", "Usa un correo ficticio como nombre@example.org o desmarca la casilla.") from None
    # Evitar que se publique la propia dirección privada al copiarla en el alias u otro campo.
    if any(_copies_contact(value, address) for value in (*public_fields.values(), *answers.values())):
        raise SourceInputError("report_email", REPORT_COPY_ERROR)
    return address


@sensitive_variables()
def switch_quote_unit(request, draft_id, answers, fields, report):
    """Sin JavaScript, cambiar de unidad conserva el borrador y nunca publica."""
    previous = request.POST.getlist("amount_unit")
    selected = answers.get("billing_unit")
    if request.POST.getlist("select_unit") not in ([], ["1"]):
        raise ValueError
    if previous == [""] and "billing_unit" not in answers and answers.get("amount", "") == "":
        return "select_unit" in request.POST
    if (len(previous) != 1 or previous[0] not in ("", "hour", "shift")
            or selected not in ("hour", "shift") or len(request.POST.getlist("answer_amount")) > 1):
        raise ValueError
    applied = previous[0]
    if selected == applied:
        return "select_unit" in request.POST

    # Solo los campos de la unidad que se abandona. Nunca el contacto o el alias.
    inactive = {}
    address = (report["report_email"] or "").strip().casefold()
    for field in fields:
        if field.name != "amount" and not (field.shift_only and applied == "shift"):
            continue
        value = answers.get(field.name, "")
        if value is None or "\0" in value or len(normalize_newlines(value)) > field.limit:
            raise ValueError
        if applied and value:
            if "@" in address and _copies_contact(value, address):
                # Conservar la unidad visible para que el autor pueda corregir el campo.
                answers["billing_unit"] = applied
                raise AnswerError({field.name: REPORT_COPY_ERROR})
            inactive[applied if field.name == "amount" else field.name] = value

    drafts = request.session.get("quote_drafts", {}).copy()
    saved = drafts.pop(draft_id, {})
    if inactive:
        drafts[draft_id] = inactive
    request.session["quote_drafts"] = dict(list(drafts.items())[-12:])
    answers["amount"] = saved.get(selected, "")
    for field in fields:
        if field.shift_only:
            if selected == "hour":
                answers.pop(field.name, None)
            elif not answers.get(field.name):
                answers[field.name] = saved.get(field.name, "")
    return True


def _metadata(name, value):
    if not isinstance(value, str) or len(value) > 240 or not value.isprintable():
        raise SourceInputError(name, "Usa una sola línea de hasta 240 caracteres.")
    return value.strip() or None


def _source_data(contribution_id, citation, passage, credit_mode, public_credit, document_title="", issuer=""):
    try:
        uid = UUID(str(contribution_id))
        if uid.version != 4:
            raise ValueError
    except ValueError:
        raise SourceInputError("contribution_id", "Identificador de envío no válido.") from None
    # El navegador cuenta un salto en el textarea y puede enviarlo como CRLF.
    if isinstance(citation, str):
        citation = normalize_newlines(citation)
    if isinstance(passage, str):
        passage = normalize_newlines(passage)
    if not isinstance(citation, str) or not citation.strip() or len(citation) > 2000 or "\0" in citation:
        raise SourceInputError("citation", DOCUMENT_ERROR)
    if not isinstance(passage, str) or len(passage) > 4000 or "\0" in passage:
        raise SourceInputError("passage", "Revisa la explicación o el contexto. Puedes escribir hasta 4000 caracteres.")
    if credit_mode == "anonymous":
        public_credit = ""
    elif credit_mode != "named":
        raise SourceInputError(
            "credit_mode", "Elige si quieres aparecer como anónimo o con tu nombre o alias.")
    elif (not isinstance(public_credit, str) or not public_credit.strip()
          or len(public_credit) > 80 or "\0" in public_credit):
        raise SourceInputError(
            "public_credit", "Indica el nombre o alias que quieres mostrar, de hasta 80 caracteres.")
    # Conservar también la sangría y las líneas en blanco del pasaje citado.
    # Un campo opcional con solo espacios sigue siendo una omisión.
    return uid, dict(citation=citation.strip(), passage=passage if passage.strip() else "",
                     document_title=_metadata("document_title", document_title), issuer=_metadata("issuer", issuer),
                     public_credit=public_credit.strip())


def _check_retry(source, event_id, data):
    # Los reintentos siguen comparando sin espacios exteriores, también
    # para las filas antiguas que se guardaron sin ellos. Nunca reescribirlas.
    if (source.event_id != event_id or source.public_credit.strip() != data["public_credit"]
            or source.document_title != data["document_title"] or source.issuer != data["issuer"]
            or normalize_newlines(source.citation).strip() != data["citation"]
            or normalize_newlines(source.passage).strip() != data["passage"].strip()):
        raise SourceInputError(
            "contribution_id", "El envío ya se registró con otro contenido. Abre un formulario nuevo.")


def _previous_source(uid, event_id, data):
    previous = PublicSource.objects.filter(pk=uid).first()
    if previous:
        _check_retry(previous, event_id, data)
    return previous


def check_source_draft(*, event_id, **fields):
    """Revalidar un formulario corregido al traducirlo, sin registrar un aporte."""
    uid, data = _source_data(**fields)
    previous = _previous_source(uid, event_id, data)
    if not previous and not document_url(data["citation"]):
        raise SourceInputError("citation", DOCUMENT_ERROR)
    return previous


def submit_source(**fields):
    return receive_source(**fields)[0]


def _author_digest(key, uid):
    # No guardar en el expediente una clave reutilizable ni un identificador común entre aportes.
    return digest(key.encode(), uid.bytes, "sha256").hex()


def is_source_author(source, key):
    if not key:
        return False
    saved = SourceAuthor.objects.filter(source=source).values_list("digest", flat=True).first()
    return bool(saved and compare_digest(saved, _author_digest(key, source.pk)))


@transaction.atomic
def receive_source(*, project_id, event_id, contribution_id, citation, passage="", document_title="", issuer="",
                   credit_mode="anonymous", public_credit="", author_key=None, require_document=False):
    """Distinguir un alta de un reintento sin usar el enlace público como prueba de autoría."""
    uid, data = _source_data(contribution_id, citation, passage, credit_mode, public_credit, document_title, issuer)
    event = QuestionEvent.objects.get(project_id=project_id, event_id=event_id)
    if require_document and not document_url(data["citation"]):
        # Los formularios antiguos admitían una referencia textual. Un reintento
        # exacto conserva el comprobante original, sin admitir nuevas altas así.
        previous = _previous_source(uid, event.pk, data)
        if not previous:
            raise SourceInputError("citation", DOCUMENT_ERROR)
        return previous, False
    source, created = PublicSource.objects.get_or_create(
        contribution_id=uid, defaults=dict(event_id=event.pk, **data))
    if not created:
        _check_retry(source, event.pk, data)
    elif author_key:
        SourceAuthor.objects.create(source=source, digest=_author_digest(author_key, uid))
    return source, created


class EditorialConflict(ValueError):
    """La intervención ya no corresponde a la ficha que se previsualizó."""

    def __init__(self, cause, message=None):
        super().__init__(cause)
        self.cause = cause
        self.message = message


def _preview_salt(user, source, session_key):
    author = require_administrator(user)
    if not session_key:
        raise PermissionDenied
    return f"source.preview.v1:{author}:{source.pk}:{session_key}"


def _editorial_text(value, label):
    if not isinstance(value, str):
        raise ValueError(label)
    return text(normalize_newlines(value), label, 2000).strip()


def _check_destination(tracking, revision, context, status, message):
    if status not in tracking["states"]:
        raise EditorialConflict("unavailable", message)
    if revision != tracking["revision"] or context != tracking["context"]:
        raise EditorialConflict("changed", message)


def _preview_data(ticket, revision, context, status, message):
    # Usar el segundo exacto firmado por TimestampSigner, también al cambiar de idioma.
    issued = signing.b62_decode(ticket.rsplit(":", 2)[1])
    expires = issued + PREVIEW_SECONDS
    return dict(ticket=ticket, revision=revision, context=context, status=status, message=message,
                label=NOTICE if status == "notice" else STATES[status],
                expires=datetime.fromtimestamp(expires, UTC))


def preview_remaining_ms(preview):
    # El segundo que se muestra como vencimiento ya queda fuera del plazo.
    remaining = preview["expires"].timestamp() - time.time()
    if remaining <= 0:
        raise EditorialConflict("expired", preview["message"])
    return int(remaining * 1000)


def _read_preview(ticket, salt):
    try:
        payload = signing.loads(ticket, salt=salt, max_age=PREVIEW_SECONDS)
    except signing.SignatureExpired:
        # La firma sigue vinculando el texto a esta fuente, persona y sesión.
        # Nunca entregar una autorización caducada al camino de escritura.
        message = signing.loads(ticket, salt=salt)[3]
        raise EditorialConflict("expired", message) from None
    except signing.BadSignature:
        raise EditorialConflict("invalid") from None
    preview = _preview_data(ticket, *payload)
    preview_remaining_ms(preview)
    return preview


def preview_follow_up(*, user, session_key, source, status, message, expected_revision, expected_context=None):
    """Firmar solo el texto público y su destino. El motivo se pide después."""
    salt = _preview_salt(user, source, session_key)
    message = _editorial_text(message, "Mensaje público")
    if (status not in (*STATES, "notice") or type(expected_revision) is not int
            or not 0 <= expected_revision < 2**31 - 1):
        raise ValueError("Estado o versión no válidos.")
    tracking = source_tracking(source)
    context = tracking["context"] if expected_context is None else expected_context
    payload = [expected_revision, context, status, message]
    _check_destination(tracking, *payload)
    return _preview_data(signing.dumps(payload, salt=salt), *payload)


def reopen_preview(*, user, session_key, source, ticket):
    """Volver a leer la vista previa sin renovarla, publicarla ni trasladar el motivo privado."""
    return _read_preview(ticket, _preview_salt(user, source, session_key))


def check_preview(tracking, preview):
    """La reconstrucción de la ficha y la espera del bloqueo también consumen plazo."""
    preview_remaining_ms(preview)
    _check_destination(tracking, preview["revision"], preview["context"], preview["status"], preview["message"])


class PrivateReasonError(ValueError):
    """El aviso puede volver a mostrarse si la vista previa sigue vigente."""

    messages = {
        "empty": gettext_lazy("Escribe el motivo privado antes de publicar el aviso."),
        "blank": gettext_lazy("El motivo privado no puede contener solo espacios o saltos de línea."),
        "null": ProhibitNullCharactersValidator.message,
        "length": gettext_lazy("Revisa la longitud y envía un único valor para este campo."),
        "repeat": gettext_lazy("El motivo privado repite el mensaje público. Explica por qué intervienes."),
    }

    def __init__(self, code):
        if code not in self.messages:
            raise ValueError("Aviso de validación desconocido")
        self.code = code
        super().__init__(self.messages[code])


@sensitive_variables("value", "reason")
def _private_reason(value, message):
    if not isinstance(value, str):
        raise ValueError("Motivo privado")
    if value == "":
        raise PrivateReasonError("empty")
    if value.isspace():
        raise PrivateReasonError("blank")
    if "\0" in value:
        raise PrivateReasonError("null")
    if len(normalize_newlines(value)) > 2000:
        raise PrivateReasonError("length")
    reason = _editorial_text(value, "Motivo privado")
    # El espaciado no justifica la intervención. Conservar el original al guardar.
    if reason.split() == message.split():
        raise PrivateReasonError("repeat")
    return reason


@sensitive_variables("session_key", "preview", "ticket", "private_reason")
def record_follow_up(*, user, session_key, source, ticket, private_reason):
    """Confirmar una excepción sin emitir un dictamen ni cambiar permisos."""
    preview = reopen_preview(user=user, session_key=session_key, source=source, ticket=ticket)
    private_reason = _private_reason(private_reason, preview["message"])
    with editing(source.event.project_id):
        data = dict(source=source, revision=preview["revision"] + 1, reviewer_id=require_administrator(user),
                    status=preview["label"], reason=preview["message"])
        # Recuperar un 302 perdido incluso si el expediente avanzó después.
        previous = SourceReview.objects.filter(**data).first()
        if previous and SourceReviewNote.objects.filter(review=previous, private_reason=private_reason).exists():
            return previous
        check_preview(source_tracking(source), preview)
        review = SourceReview.objects.create(**data)
        SourceReviewNote.objects.create(review=review, private_reason=private_reason)
        return review


@dataclass
class Clarification:
    key: str
    review: SourceReview | ResearchEvent
    fields: tuple[Field, ...]
    unit: str | None = None
    saved: dict | None = None
    closed: bool = False

    @property
    def pending(self):
        return not self.closed and self.saved is None

    @property
    def request_status(self):
        if self.saved is not None:
            return gettext_noop("Petición respondida")
        if self.closed:
            return gettext_noop("Petición sustituida")
        return gettext_noop("Pendiente de respuesta")


def _editorial_history(reviews, history, prompts, standalone, linked):
    # Un aviso de tramitación no sustituye el documento. Otro pedido de
    # enlace sí retira el anterior del resumen, aunque falte la respuesta.
    last_link = next((r for r in reversed(reviews) if r.status == STATES["unavailable"]), None)
    document = None
    for review in reviews:
        event = dict(date=review.registered_at, label=review.status, editorial=True,
                     actor="Administración", reason=review.reason)
        history.append(event)
        key = f"editorial-{review.pk}"
        # Una convocatoria toma el relevo incluso si se acepta otra respuesta.
        if review.status == STATES["more_information"]:
            closed = linked or review != reviews[-1]
            prompt = prompts[key] = Clarification(key, review, (DETAIL,), closed=closed)
            event["asked"] = prompt
            if hasattr(review, "clarification"):
                note = review.clarification
                prompt.saved = {"detail": note.text}
                status = "superseded" if closed else "pending"
                history.append(dict(date=note.received_at, label="Aclaración recibida",
                                    actor="Autor del aporte", reason=note.text, outcome=CLARIFICATION_LABELS[status]))
        elif review.status == STATES["unavailable"] and standalone:
            closed = linked or review != last_link
            prompt = prompts[key] = Clarification(key, review, (DOCUMENT,), closed=closed)
            event["asked"] = prompt
            if change := standalone.corrections.get(review.pk):
                prompt.saved = {"document": change.data["document"]}
                status = "superseded" if closed else "pending"
                if status == "pending":
                    document = prompt.saved["document"]
                history.append(dict(date=change.occurred_at, label="Aclaración recibida",
                                    actor="Autor del aporte", prompt=prompt, outcome=CLARIFICATION_LABELS[status]))
    return document


def _assessment_history(case, entry, history, prompts, active, status):
    from servidor.investigacion.ayuda import assessment_fields, assessment_label

    request = case["request"].data
    uid = request["request_id"]
    opinions = case["opinions"].get(entry.sequence, [])
    review = case["reviews"].get(entry.sequence)
    latest = case["clarifications"].get(entry.sequence)
    stage = review_stage(request, opinions)
    for row in case["assessment_history"]:
        if row.data["response_sequence"] != entry.sequence:
            continue
        event = dict(date=row.occurred_at, label=assessment_label(row, public=True),
                     sequence=row.sequence, uid=uid)
        if row.kind == "help.clarification":
            prompt = prompts[row.data["review_id"]]
            prompt.saved = row.data["answers"]
            outcome = status if row == latest else "superseded"
            history.append(dict(event, actor="Autor del aporte", prompt=prompt, version=row.sequence,
                                outcome=CLARIFICATION_LABELS[outcome]))
            continue
        event["version"] = row.data.get("clarification_sequence") or entry.sequence
        event["reviewer"] = row.actor_id
        if row.kind == "help.opinion":
            # No anticipar el razonamiento a quien todavía tiene que contrastar la fuente.
            show = row not in opinions or stage == "intervention" or review and review.data["accepted"]
            history.append(dict(event, next_step=REVIEW_LABELS[row.data["stage"]], withheld=not show,
                                reason=row.reason if show else None, checks=row.data["checks"] if show else []))
            continue
        if row.data["accepted"]:
            # Se resolvieron en el grafo del dictamen, antes de posibles reaperturas.
            event["uses"] = getattr(row, "use_versions", ())
        else:
            fields = assessment_fields(case, row)
            key = str(row.pk)
            prompts[key] = Clarification(key, row, fields, request.get("unit"),
                                         closed=bool(case["accepted"]) or not active)
            event["asked"] = prompts[key]
        history.append(dict(event, reason=row.reason, checks=row.data.get("checks", [])))


def _source_assignment(records, task):
    """La secuencia solo interviene en la vigencia, nunca identifica al revisor en público."""
    from servidor.investigacion.asignacion_aportes import active

    if not task:
        return False, None
    selection = records.filter(kind="validation.selection", data__task_id=task.task_id,
                               data__target_version=task.target_version).last()
    return active(selection, int(time.time())), selection.sequence if selection else None


def _progress(pending, assessments, validations, responses, current, assigned, answered):
    if pending:
        if isinstance(pending.review, SourceReview) and pending.fields == (DOCUMENT,):
            return "clarify", pending.review.status
        return "clarify", "Necesitamos una aclaración"
    if assessments:
        first = assessments[0]
        if first["stage"] == "review":
            if first["answered"]:
                return "answered", first["label"]
            return ("review" if assigned else "receive"), first["label"]
        return "assess", first["label"]
    if validations:
        authorized = any(item["branches"] for item in validations)
        return ("incorporate" if authorized else "validate"), REVIEW_LABELS["validated"]
    if responses:
        return "closed", "Solicitud cerrada"
    if assigned:
        return "review", STATES["examining"]
    if current:
        if answered:
            return "answered", "Aclaración recibida"
        if current.status == STATES["unavailable"]:
            return "unavailable", current.status
        return "review", current.status
    return "receive", "Pendiente de revisión"


def tracking_snapshot(project_id):
    """Ambas fichas de una comparación leen el mismo corte científico."""
    from servidor.investigacion.ayuda import requests

    graph = snapshot(project_id)
    return graph, requests(project_id, until=graph.cut)


def source_tracking(source, *, projection=None):
    """Reunir solo los sucesos públicos de esta fuente, sin inferir permisos del comprobante."""
    from servidor.investigacion.asignacion_aportes import source_versions
    from servidor.investigacion.ayuda import contribution_uses, response_document

    reviews = list(SourceReview.objects.filter(source=source).select_related("clarification").order_by("revision"))
    current = reviews[-1] if reviews else None
    history, responses, prompts, assessments = [], [], {}, []
    project_id = source.event.project_id
    graph, cases = projection or tracking_snapshot(project_id)
    active = graph.nodes.get(source.event.question_id, {}).get("event_id") == source.event_id
    versions, validations, updates, facts = [], [], [], []
    initial_task = None
    for uid, case in cases.items():
        request = case["request"]
        if request.data.get("public") is not True or request.event_id != source.event_id:
            continue
        for seq, entry in case["responses"].items():
            if entry.data["source_id"] != str(source.pk):
                continue
            responses.append((uid, request.data, entry.data.get("answers", {})))
            accepted = case["accepted"]
            validated = accepted and accepted.data["response_sequence"] == seq
            latest = case["clarifications"].get(seq)
            version = latest.sequence if latest else seq
            versions.append((uid, seq, version, case["revision"]))
            # La validación de otra respuesta cierra la solicitud sin validar
            # esta versión. Una reapertura no revoca un dictamen ya emitido.
            if accepted:
                status = "validated" if validated else "closed"
            else:
                status = "pending" if active else "superseded"
            # La corrección y el dictamen pertenecen a la respuesta, no a
            # todas las solicitudes que comparten el mismo original.
            form = form_for(request.data)
            answers = (case["current_answers"].get(seq) or {}) if form else {}
            link = response_document(case, entry, source)
            fact = dict(uid=uid, version=version, status=status, document=link,
                        corrected=bool(case["documents"].get(seq)), origin=answers.get("origin"))
            facts.append(fact)
            if latest:
                # Comparar la última versión recibida con el original inmutable.
                documents = case["documents"].get(seq)
                updates.append(dict(uid=uid, data=request.data, version=version, before=entry.data.get("answers", {}),
                                    after=case["current_answers"].get(seq, {}),
                                    document=documents[-1] if documents else None,
                                    detail=latest.data["answers"].get("detail"), status=status))
            _assessment_history(case, entry, history, prompts, active, status)
            if validated:
                branches = contribution_uses(graph, cases, accepted)
                validation = dict(uid=uid, version=version, branches=branches,
                                  historical=not active or bool(accepted.data["uses"] and not branches))
                validations.append(validation)
                fact.update(validation, validity=answers.get("validity"),
                            rows=_validated_rows(form, answers))
            elif active and not accepted and seq not in case["reviews"]:
                opinions = case["opinions"].get(seq, [])
                stage = review_stage(request.data, opinions)
                answered = latest is not None
                if not assessments and stage == "review" and not answered:
                    initial_task = case["validations"].get(seq)
                label = "Aclaración recibida" if stage == "review" and answered else REVIEW_LABELS[stage]
                fact.update(review=REVIEW_LABELS[stage], disputed=disputed(opinions))
                assessments.append(dict(uid=uid, stage=stage, label=label, version=version,
                                        disputed=disputed(opinions), answered=answered))
            elif status == "pending":
                fact["review"] = gettext_noop("Aclaración pendiente de respuesta")

    records = timeline(project_id, event_id=source.event_id, until=graph.cut)
    standalone = None
    if not responses or any(review.status == STATES["unavailable"] for review in reviews):
        standalone = source_versions(records.filter(data__source_id=str(source.pk))).get(str(source.pk))
    document = _editorial_history(reviews, history, prompts, standalone, linked=bool(responses))
    reply = prompts.get(f"editorial-{current.pk}") if current else None
    if document:
        updates.append(dict(uid=None, document=document, status="pending"))
    targets = [(a["uid"], a["version"]) for a in assessments if a["stage"] == "intervention"]
    for change in updates:
        change["label"] = (gettext_noop("Aclaración recibida") if (change["uid"], change.get("version")) in targets
                           else CLARIFICATION_LABELS[change["status"]])
    # Una pregunta editorial más reciente se responde antes del enlace pendiente.
    pending = max((p for p in reversed(prompts.values()) if p.pending),
                  key=lambda p: getattr(p.review, "sequence", 0), default=None)
    # Ante fechas idénticas, el aviso excepcional sigue al dictamen que permite emitirlo.
    history.sort(key=lambda item: (item["date"], item["label"] == NOTICE, item.get("sequence", 0)))
    # Distinguir revisores dentro del aporte sin publicar identidades del anfitrión.
    reviewers = {}
    for event in history:
        if asked := event.pop("asked", None):
            event["outcome"] = asked.request_status
        if "reviewer" in event:
            event["number"] = reviewers.setdefault(event.pop("reviewer"), len(reviewers) + 1)

    pending_reviewer, discrepancies = None, {}
    if pending and isinstance(pending.review, ResearchEvent):
        pending_reviewer = reviewers[pending.review.actor_id]
        data = pending.review.data
        if pending.fields:
            answers = cases[data["request_id"]]["current_answers"].get(data["response_sequence"], {})
            try:
                discrepancies = excerpt_discrepancies(pending.fields, answers, source.passage, data.get("excerpt_values"))
            except ValueError:
                # Una pista que ya no se puede contrastar nunca modifica la petición ni la evidencia.
                discrepancies = {}
    # Igual que en el panel, una intervención humana prima sobre las revisiones
    # automáticas. La aclaración del autor sigue siendo la primera acción.
    assessments.sort(key=lambda item: item["stage"] != "intervention")
    if not responses and active and standalone:
        initial_task = standalone.task
    assigned, assignment = _source_assignment(records, initial_task)
    editorial_answered = bool(reply and reply.saved is not None)
    stage, label = _progress(pending, assessments, validations, responses, current, assigned, editorial_answered)
    states = {}
    paused, pause_revision = pause_state(project_id, until=graph.cut)
    if not paused:
        # Al sustituir la pregunta se retira la tarea del aporte espontáneo.
        # Las referencias sin tarea de aporte conservan su gestión editorial.
        if not responses and not assigned and (active or not standalone):
            states = STATES
        elif not pending and targets:
            states = {"notice": NOTICE}
    # El aviso se dirige solo a las solicitudes en intervención. Una aclaración,
    # una gestión o un cambio de uso pueden modificar la ficha sin una nueva nota.
    scope = (source.event_id, source.event.question_id, source.event.version, active, pause_revision,
             assignment, editorial_answered, document, versions, targets, validations)
    context = sha256(repr(scope).encode()).hexdigest()
    # Las peticiones editoriales se presentan una sola vez con su acción. Un aviso
    # sustituido por una respuesta o un dictamen se puede consultar en el historial.
    latest_notice = None
    if (current and not reply and history[-1].get("editorial")
            and (bool(targets) if current.status == NOTICE else not responses)):
        latest_notice = dict(message=current.reason, date=current.registered_at)
    return dict(revision=current.revision if current else 0, context=context, states=states, paused=paused,
                targets=targets, latest_notice=latest_notice,
                can_request_document=bool(standalone and "unavailable" in states),
                responses=responses, facts=facts, updates=updates, history=history, prompts=prompts, assessments=assessments,
                pending=pending, pending_reviewer=pending_reviewer, discrepancies=discrepancies, stage=stage, label=label,
                editorial=bool(current and not responses and (pending or not assigned)),
                validations=validations, uses=[branch for item in validations for branch in item["branches"]])


def _validated_rows(form, answers):
    """Conservar juntos cantidad, unidad y condiciones que cambian su interpretación."""
    if not form:
        return None
    fields = {"information", "amount", "currency", "billing_unit", "duration", "billing_rule",
              "result", "measurement", "precision", "unit", "choice", "verdict"}
    return [dict(label=None if f.name == "information" else f.label,
                 display=f.display(answers[f.name]), choice=bool(f.choices))
            for f in form.fields if f.name in fields and answers.get(f.name) not in (None, "")]


def document_identity(source):
    """Un dominio describe dónde está el enlace. No identifica al emisor."""
    document = document_url(source.citation)
    return dict(title=source.document_title, document=document, host=urlsplit(document).hostname if document else None,
                description=None if document else source.citation, issuer=source.issuer)


def source_summary(source, tracking):
    """Proyección de lectura sin formularios, motivos, sesiones ni claves de revisión."""
    identity = document_identity(source)
    facts = tracking["facts"]
    origins = {fact["origin"] for fact in facts}
    if not identity["issuer"] and len(origins) == 1:
        identity["issuer"] = origins.pop()
    if not facts:
        correction = next((c["document"] for c in tracking["updates"] if c["uid"] is None), None)
        facts = [dict(document=correction or identity["document"], corrected=bool(correction),
                      status="pending", review=gettext_noop("Aclaración pendiente de respuesta")
                      if tracking["pending"] else gettext_noop("Verificación pendiente"))]
    facts = [dict(fact, host=urlsplit(fact["document"]).hostname if fact["document"] else None)
             for fact in facts]
    return dict(**identity, facts=facts, missing=all(not fact["document"] for fact in facts),
                verified=bool(tracking["validations"]), passage=source.passage, key=str(source.pk))


class ClarificationConflict(ValueError):
    """La petición cambió desde que el autor abrió la ficha."""


@sensitive_variables()
def check_public_clarification(source, prompt, answers):
    """Aplicar a la aclaración pública la separación de datos del alta y del informe."""
    clean = validate_clarification(prompt.fields, answers, prompt.unit)
    if any("@" in value or "%" in value or "&" in value for value in clean.values()):
        address = SourceReportConsent.objects.filter(author_id=source.pk).values_list("email", flat=True).first()
        if address:
            errors = {name: REPORT_COPY_ERROR for name, value in clean.items()
                      if _copies_contact(value, address)}
            if errors:
                raise AnswerError(errors)
    return clean


def complete_source(*, source, author_key, review_key, answers):
    """Una respuesta por petición, serializada con la gestión y el dictamen del proyecto."""
    if not is_source_author(source, author_key):
        raise PermissionDenied
    with editing(source.event.project_id) as project:
        tracking = source_tracking(source)
        prompt = tracking["prompts"].get(review_key)
        if not prompt or not prompt.fields or (prompt.saved is None and prompt is not tracking["pending"]):
            raise ClarificationConflict
        clean = check_public_clarification(source, prompt, answers)
        if prompt.saved is not None:
            if not same_clarification(prompt.fields, prompt.saved, clean):
                raise ClarificationConflict
            return
        review = prompt.review
        if isinstance(review, SourceReview) and prompt.fields == (DOCUMENT,):
            # La nota editorial no cambia la evidencia. La respuesta sí crea
            # una versión de la tarea, sin reutilizar la reserva anterior.
            append(project, source.event_id, kind="validation.document", actor_id="visitante",
                   reason="Enlace corregido pendiente de verificación.",
                   data=dict(source_id=str(source.pk), review_id=review.pk, document=clean["document"]))
        elif isinstance(review, SourceReview):
            SourceClarification.objects.create(review=review, text=clean["detail"])
        else:
            append(project, source.event_id, kind="help.clarification", actor_id="visitante",
                   reason="Aclaración del autor pendiente de verificación.",
                   data=dict(request_id=review.data["request_id"], response_sequence=review.data["response_sequence"],
                             source_id=str(source.pk), review_id=review_key, answers=clean))
