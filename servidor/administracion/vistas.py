"""Páginas de lectura pública y alta administrativa para el ensayo."""

import json
import re
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from secrets import token_hex
from urllib.parse import urlencode
from uuid import UUID, uuid4

from django.conf import settings
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.core.paginator import InvalidPage, Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.db import transaction
from django.http import Http404, HttpResponse
from django.urls import reverse
from django.utils.text import capfirst, normalize_newlines
from django.utils.translation import get_language, gettext, gettext_noop, ngettext_lazy, override, pgettext
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods, require_safe
from django.views.i18n import set_language
from servidor.investigacion.navegacion import public_cut, public_questions, translate_nodes
from servidor.conocimiento import hallazgos, ontologia
from servidor.investigacion.red import agent_mark, conversation_labels, has_public_activity
from servidor.investigacion.rondas import public_round
from servidor.investigacion import ayuda
from servidor.investigacion.grafo import snapshot
from servidor.investigacion.validacion_aportes import AnswerError, form_for, validate_answers
from servidor.agentes.canales import contribution_effects, public_channel, public_links, public_tracking
from servidor.agentes.publicaciones import PUBLICATIONS

from . import actividad, ediciones
from .configuracion import FIELD_PREFIX, OPTIONS, effective_settings, parse_settings, setting_names, variant_form_data
from .estado import (StalePreview, apply_change, compare_previews, intervention_history, is_paused,
                     preview, preview_summary, project_state)
from .fuentes import (ClarificationConflict, EditorialConflict, PrivateReasonError, SourceInputError, check_preview,
                      check_public_clarification, check_source_draft,
                      complete_source, is_source_author, preview_follow_up, receive_source, record_follow_up,
                      document_identity, preview_remaining_ms, reopen_preview, report_address, source_summary, source_tracking,
                      switch_quote_unit, tracking_snapshot)
from .lectura import (
    _delivery_context, _finding_title, _localize, _localize_root, _proposal_selection,
    _question_window, _return_to_question, _tracking_entries, channel_updates, findings, project,
)
from .models import Project, PublicSource, SourceReportConsent
from .proyectos import (NEW_TOPIC, ActivationError, activate, check_activation_draft, completed_activation,
                        contrast_activation, control_access, require_administrator, require_owner, reusable_settings)
from .temas import directory, distinguish_titles, topic_choices


def _tracking_groups(links):
    """Ordenar las colaboraciones públicas de una tarjeta, sin combinar alias repetidos."""
    groups = {}
    for tracking, participant in sorted(links.items(), key=lambda item: item[1]["first_post"]):
        groups.setdefault(participant["question"], []).append((tracking, participant))
    # Los códigos de pregunta son P seguida de un entero positivo, sin ceros iniciales.
    return sorted(groups.items(), key=lambda item: (len(item[0]), item[0]))


@require_safe
def home(request):
    if len(request.GET.getlist("tema")) > 1:
        raise Http404
    selected = request.GET.get("tema", "")
    all_projects = Project.objects.select_related("root", "classification__topic").order_by("-activated_at", "pk")
    prefixes = Counter(p.pk[:8] for p in all_projects)
    topics, projects = directory(all_projects, selected)
    if selected and selected not in topics:
        raise Http404
    try:
        require_administrator(request.user)
    except PermissionDenied:
        admin = False
    else:
        admin = True
    # Los avisos de otros temas siguen accesibles con el registro filtrado.
    roots = [p.root for p in (all_projects if admin else projects)]
    for topic in topics.values():
        counts = topic["indicators"]
        if counts and counts.requests > 1:
            roots.extend(call.root for call in counts.calls)
    _localize(roots, identify_original=True)
    distinguish_titles(all_projects if admin else projects)
    for project in all_projects:
        prefix = project.pk[:8]
        project.reference = prefix if prefixes[prefix] == 1 else project.pk
    links = public_links([p.pk for p in projects])
    for project in projects:
        participants = links.get(project.pk, {})
        project.tracking_count = len(participants)
        project.tracking_groups = _tracking_groups(participants)
    context = {
        "projects": projects, "topics": topics.values(),
        "selected_topic": topics.get(selected), "query": {"tema": selected} if selected else {},
    }
    if admin:
        return _administration_home(request, context, all_projects)
    return render(request, "portal/inicio.html", context)


@never_cache
def _administration_home(request, context, all_projects):
    from .observatorio import dashboard

    panel = dashboard(all_projects, user=request.user)
    now = int(panel["now"].timestamp())
    active, paused = [], []
    for project in context["projects"]:
        # Las tarjetas administrativas usan los mismos dictámenes vigentes
        # del resumen. Las etiquetas de ensayo solo ilustran la portada.
        if project.indicators:
            solved, total = panel["progress"][project.pk]
            project.indicators = replace(project.indicators, solved=solved, total=total)
        (paused if project.pk in panel["paused"] else active).append(project)
    return render(request, "portal/panel.html", {
        **context, "panel": panel, "projects": active, "paused_projects": paused,
        "fund": _fund_context(request.user, now), "usage_end": _utc(now),
    })


@never_cache
@require_safe
def ontology(request):
    require_administrator(request.user)
    params = request.GET
    if any(len(params.getlist(key)) > 1 for key in ("concepto", "pagina")):
        raise Http404
    code, number = params.get("concepto", "raiz"), params.get("pagina", "1")
    if code not in ontologia.CONCEPTS or not (number.isascii() and number.isdigit() and len(number) <= 9):
        raise Http404
    try:
        context = ontologia.catalog(code, int(number))
    except InvalidPage as error:
        raise Http404 from error
    questions = [item["question"] for item in context["questions"]]
    _localize(questions, identify_original=True)
    for question in questions:
        if not getattr(question, "translation", None):
            title = pgettext("hallazgo", question.text)
            if title != question.text:
                question.translation = title
                question.original_language = "es"
    return render(request, "portal/ontologia.html", {
        **context, "consulted": datetime.now(UTC),
        "query": {key: params[key] for key in ("concepto", "pagina") if key in params},
    })


def _settings_groups(snapshot, config, errors):
    """Compartir el orden y los valores entre los controles y su resumen."""
    headings = {
        "template": gettext("Proyecto y publicación"),
        "initial_depth": gettext("Árbol y deliberación"),
        "founders": gettext("Fundadores"),
    }
    groups = []
    for option in OPTIONS:
        if option.key in {"max_credits", "daily_tokens"}:
            continue
        if option.key in headings:
            groups.append((headings[option.key], []))
        value = snapshot
        for key in option.path:
            value = value[key]
        if option.key == "template":
            value = f'{capfirst(gettext(value["id"]))} · v{value["version"]}'
        elif option.key == "founders" and value and snapshot["trial"]["simulated_agents"]:
            value = gettext("Simulados") + " · " + gettext(value)
        elif option.kind == "forecast" and value == "automatic":
            value = gettext("Automático")
        elif not option.editable and isinstance(value, str):
            value = capfirst(gettext(value))
        groups[-1][1].append(dict(option=option, label=gettext(option.label), value=value,
                                   help=option.help_text(), raw=config.get(option.name, ""),
                                   error=errors.get(option.name)))
    return groups


def _setting_changes(contrast):
    """Usar las etiquetas del formulario también al traducir el aviso."""
    if not contrast:
        return []
    changes = []
    for option in OPTIONS:
        if option.name not in contrast["differences"]:
            continue
        section, key = option.path
        values = []
        for side in ("confirmed", "draft"):
            value = contrast[side]["overrides"].get(section, {}).get(key)
            if option.choices:
                label = dict(option.choices).get("" if value is None else str(value))
                if label is not None:
                    value = gettext(label)
            values.append(value if value is not None else gettext("Por definir"))
        changes.append((option.name, gettext(option.label), *values))
    return changes


def _activation_page(request, fields, activation_id, error=None, *, config=None, validate=False, status=200):
    config = config or {}
    overrides, problems = parse_settings(config)
    snapshot = effective_settings(overrides)
    forecast = snapshot["budget"]["token_forecast"]
    errors = {name: exc.text() for name, exc in problems.items()} if validate else {}
    first = next(iter(errors), None)
    if not error and errors:
        error = ActivationError(first, gettext_noop("Revisa los ajustes señalados."))
    changes = []
    if error and error.field == "activation_id" and not problems:
        changes = _setting_changes(contrast_activation(
            user=request.user, form_id=activation_id, overrides=overrides, **fields))
    visible_budget = {k: snapshot["budget"][k] for k in (
        "token_forecast", "individual_limits", "token_exhaustion")}
    topics = topic_choices()
    choice = fields["topic"]
    return render(request, "portal/nueva.html", {
        **fields, "language_form": "activation", "activation_id": activation_id, "topics": topics, "new_topic": NEW_TOPIC,
        "missing_topic": choice not in ("", NEW_TOPIC) and not any(t["code"] == choice for t in topics),
        "error": str(error) if error else None, "error_field": error.field if error else None,
        "settings_link": first if error and error.field != first else None,
        "settings_groups": _settings_groups(snapshot, config, errors),
        "changes": changes, "selected_variant": request.POST.get("variant", ""),
        "variants": Project.objects.exclude(settings_snapshot__overrides={}).select_related("root").only(
            "project_id", "root__text", "root__rule_version").order_by("-activated_at", "pk"),
        "settings_open": bool(changes or errors) or any(config.values())
                         or "preview" in request.POST or "reuse" in request.POST,
        "consumption": {None: "pending", 0: "zero", "automatic": "automatic"}.get(forecast, "exact"),
        "parameters": json.dumps(snapshot | {"budget": visible_budget}, ensure_ascii=False, indent=2),
    }, status=status)


def _translated_page(request, view, *args, **kwargs):
    """Cambiar el idioma al volver a mostrar el formulario. No confirmar la acción."""
    language = request.POST["language"]
    if request.POST.getlist("language") != [language] or language not in dict(settings.LANGUAGES):
        return HttpResponse(status=400)
    with override(language):
        response = view(request, *args, **kwargs)
    response.headers["Content-Language"] = language
    response.cookies.update(set_language(request).cookies)
    return response


@never_cache
@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def new_project(request):
    author = require_administrator(request.user)
    signer = signing.Signer(salt=f"administracion.activacion.v1.{author}")
    post = request.POST
    names = ("question", "context", "topic", "topic_title", "topic_title_en")
    buttons = ("preview", "restore", "reuse", "copy_draft")
    actions = ("language", *buttons)
    setting_fields = setting_names()
    if (request.FILES or sum(key in post for key in actions) > 1
            or any(post.getlist(key) not in ([], ["1"]) for key in ("retry", *buttons))
            or any(key.startswith(FIELD_PREFIX) and key not in setting_fields for key in post)
            or any(len(post.getlist(key)) > 1 for key in (*names, *setting_fields, "language", "activation_id", "variant"))):
        return HttpResponse(status=400)
    fields = {name: normalize_newlines(post.get(name, "")) for name in names}
    if request.method == "GET":
        return _activation_page(request, fields, signer.sign(uuid4().hex))
    activation_id = post.get("activation_id", "")
    config = {} if "restore" in post else {key: post.get(key, "") for key in setting_fields}
    overrides, problems = parse_settings(config)
    redraw = any(key in post for key in actions)

    def failed(exc=None):
        status = 409 if exc and exc.field == "activation_id" else 400
        return _activation_page(request, fields, activation_id, exc, config=config, validate=True, status=status)

    # El acuse permite recuperar un alta previa incluso tras rotar la clave.
    # Nunca redirigir antes de validar todos los ajustes del reenvío.
    if not redraw and not problems:
        try:
            prior = completed_activation(user=request.user, form_id=activation_id, overrides=overrides, **fields)
        except ActivationError as exc:
            return failed(exc)
        if prior:
            return redirect("project", project_id=prior.pk)
    try:
        attempt = UUID(signer.unsign(activation_id))
    except (signing.BadSignature, ValueError):
        return HttpResponse(gettext("Identificador de envío no válido."), status=400)
    if "copy_draft" in post:
        # Solo renovar el formulario. El alta exige otro envío explícito.
        return _activation_page(request, fields, signer.sign(uuid4().hex), config=config, validate=True)
    if "reuse" in post:
        try:
            source = post.get("variant", "")
            if not source or "\0" in source:
                raise ValueError
            copied = variant_form_data(reusable_settings(source, user=request.user))
        except (Project.DoesNotExist, ValueError):
            return failed(ActivationError("variant", gettext_noop("Elige una plantilla disponible.")))
        return _activation_page(request, fields, activation_id, config=copied)
    if redraw or problems:
        error = None
        if "retry" in post or not redraw:
            try:
                check_activation_draft(user=request.user, attempt=attempt, overrides=overrides, **fields)
            except ActivationError as exc:
                # Un ajuste inválido no puede determinar si el contenido cambió.
                if not problems or exc.field != "activation_id":
                    error = exc
        if not redraw:
            return failed(error)
        options = dict(config=config, validate="retry" in post or "preview" in post)
        if "language" in post:
            return _translated_page(request, _activation_page, fields, activation_id, error, **options)
        return _activation_page(request, fields, activation_id, error, **options)
    try:
        project = activate(user=request.user, attempt=attempt, form_id=activation_id, overrides=overrides, **fields)
    except ActivationError as exc:
        return failed(exc)
    return redirect("project", project_id=project.pk)


def _tracking_window(project_id, tracking_id, requested_cut):
    """Fijar el registro y la pregunta antes de preparar los enlaces públicos."""
    from servidor.telemetria.models import QuestionEvent

    receipt = public_tracking(project_id, tracking_id, until=requested_cut)
    if receipt is None:
        raise Http404
    question = get_object_or_404(QuestionEvent, project_id=project_id, pk=receipt["event_id"])
    if requested_cut is not None:
        node = snapshot(project_id, until=requested_cut).nodes.get(question.question_id)
        if not node or node["event_id"] != question.pk:
            raise Http404
        params = dict(pregunta=question.question_id, corte=requested_cut)
        return receipt, question, params, requested_cut
    params, version_cut = _question_window(question, channel=True)
    if version_cut is not None:
        # El comprobante puede ser posterior a la última intervención pública.
        # El límite interno de esta versión nunca se usa como destino del canal.
        receipt = public_tracking(project_id, tracking_id, until=version_cut) or dict(receipt, author=None, entries=[])
    return receipt, question, params, version_cut


@require_safe
def tracking(request, project_id, tracking_id):
    from servidor.agentes.relevo import public_deliveries
    from servidor.conocimiento.contribuciones import impact

    project = get_object_or_404(Project, pk=project_id)
    requested_cut = None
    if "corte" in request.GET:
        try:
            requested_cut, _, _, historical = public_cut(project, request.GET)
        except ValueError as exc:
            raise Http404 from exc
        if not historical:
            raise Http404
    receipt, question, params, version_cut = _tracking_window(project_id, tracking_id, requested_cut)
    query = {"corte": requested_cut} if requested_cut is not None else {}
    _localize([question], identify_original=True, until=version_cut)
    deliveries, handoffs = [], []
    profile_url = None
    pair = {}
    if receipt["author"]:
        deliveries = public_deliveries(project_id, tracking_id, until=version_cut)
        agent_id = receipt["author"]["agent_id"]
        receipt["mark"] = agent_mark(agent_id)
        if entries := receipt["entries"]:
            pair = _tracking_entries(question, entries, params, request.GET)
            params.update(pair)
            query.update(pair)
            receipt["label"] = entries[0]["label"]
        if entries or has_public_activity(project_id, question.pk, agent_id, until=params.get("corte")):
            selection = dict(params, vista="red", agente=receipt["mark"]["key"])
            profile_url = reverse("project", args=[project_id], query=selection, fragment="seleccion-red")
        if deliveries:
            handoffs = _delivery_context(receipt, deliveries)
        receipt.setdefault("label", receipt["author"]["alias"])
    open_originals = False
    if not receipt["author"]:
        from servidor.investigacion.propuestas_abiertas import listar
        limit = snapshot(project_id).cut if version_cut is None else version_cut
        open_originals = bool(listar(project_id, question.pk, until=limit))
    return render(request, "portal/seguimiento.html", {
        "open_originals": open_originals,
        "tracking": receipt, "question": question,
        "effects": contribution_effects(receipt["entries"]),
        "impact": impact(project, receipt, until=requested_cut),
        "findings": hallazgos.library(project_id, event_id=question.pk, tracking=tracking_id, until=version_cut)
                    if receipt["author"] else [],
        "deliveries": deliveries, "handoffs": handoffs,
        "history": requested_cut is not None, "cut": requested_cut, "query": query,
        "proposal_query": urlencode(pair),
        "reading_url": request.build_absolute_uri(reverse("tracking", args=[project_id, tracking_id], query=query)),
        "channel_url": reverse("project", args=[project_id], query=params), "profile_url": profile_url,
    })


def _contribution_fields(post, *, spontaneous):
    """No elegir el último valor de un campo repetido, en especial el reconocimiento."""
    fields = {}
    metadata = ("document_title", "issuer") if spontaneous else ()
    for name in ("contribution_id", "citation", "passage", "credit_mode", "public_credit", *metadata):
        values = post.getlist(name)
        default = "anonymous" if name == "credit_mode" else ""
        fields[name] = post.get(name, default) if len(values) <= 1 else None
    if fields["credit_mode"] != "named":
        fields["public_credit"] = ""
    return fields


@sensitive_variables()
def _report_draft(post):
    # Sin JavaScript puede llegar el valor de un campo oculto. Solo una
    # aceptación inequívoca permite conservarlo en la respuesta al borrador.
    choices = post.getlist("monthly_report")
    choice = post.get("monthly_report", "") if len(choices) <= 1 else None
    address = ""
    if choice == "1":
        address = post.get("report_email", "") if len(post.getlist("report_email")) <= 1 else None
    return {"monthly_report": choice, "report_email": address}


def _response_context(call, event, language):
    """Distinguir una convocatoria abierta sin ramas de una que ya se retiró."""
    from servidor.investigacion.navegacion import projection, translate_nodes

    graph = snapshot(event.project_id)
    if graph.nodes.get(event.question_id, {}).get("event_id") != event.pk:
        return {"closed": "La versión de la pregunta ya no está vigente"}
    nodes, calls = projection(graph)
    current = next((row for row in calls if row.pk == call.pk), None)
    if not current:
        return {"closed": "La petición ya fue atendida"}
    translate_nodes(event.project_id, nodes, graph.cut, language or get_language())
    return {"branches": current.forecast, "forecast_summary": current.forecast_summary,
            "paused": is_paused(event.project_id, until=graph.cut)}


def _posted_answers(post):
    return {name.removeprefix("answer_"): values[0] if len(values) == 1 else None
            for name, values in post.lists() if name.startswith("answer_")}


def _answer_rows(form, answers, errors=None, unit=None):
    if form is None:
        return None
    return _field_rows(form.fields, answers, errors, unit)


def _field_rows(fields, answers, errors=None, unit=None):
    rows = []
    for field in fields:
        value = answers.get(field.name) or ""
        rows.append(dict(field=field, value=value, display=field.display(value),
                         unit=unit if field.kind in ("unit", "decimal", "positive") else None,
                         example=field.example_label, hour_example=field.display(field.hour_example),
                         error=(errors or {}).get(field.name)))
    return rows


def _contribution_error(context, exc, answers):
    context["error"] = str(exc)
    if isinstance(exc, SourceInputError):
        context["error_field"] = exc.field
        # La referencia y los datos solicitados pueden faltar a la vez.
        if context["call"] and exc.field != "contribution_id":
            try:
                validate_answers(context["call"].data, answers)
            except AnswerError as invalid:
                context["answer_errors"] = invalid.errors
    elif isinstance(exc, AnswerError):
        context.update(error_field="answers", answer_errors=exc.errors)


@never_cache
@sensitive_post_parameters("report_email")
@sensitive_variables()
@require_http_methods(["GET", "POST"])
def contribute(request, project_id, event_id, request_id=None):
    from servidor.telemetria.models import QuestionEvent

    project = get_object_or_404(Project, pk=project_id)
    event = get_object_or_404(QuestionEvent, pk=event_id, project_id=project.pk)
    language = request.POST.get("language")
    call = None
    answers = {}
    if request_id is not None:
        case = ayuda.requests(project.pk).get(request_id)
        if not case or case["request"].data.get("public") is not True or case["request"].event_id != event.pk:
            raise Http404
        call = case["request"]
        call.form = form_for(call.data)
        answers = _posted_answers(request.POST)
    fields = _contribution_fields(request.POST, spontaneous=call is None)
    report = _report_draft(request.POST)
    # Establecer la sesión al abrir el formulario. Aunque se pierda el 302,
    # el navegador original puede volver al comprobante público como autor.
    if "source_author" not in request.session:
        request.session["source_author"] = token_hex(32)
    if request.method == "GET":
        fields["contribution_id"] = uuid4()
        # Referencia editable, nunca una cita, permiso o vínculo validado.
        branch = request.GET.get("rama", "")
        if call is None and re.fullmatch(r"[1-9][0-9]{0,18}\.[1-9][0-9]{0,8}", branch):
            label = "Suggested branch" if get_language() == "en" else "Rama sugerida"
            fields["passage"] = f"{label} #{branch} ({event.question_id} v{event.version}): "
            focus = {"apoyo": ("Evidencia a favor", "Supporting evidence"),
                     "objecion": ("Objeción", "Objection"),
                     "pregunta": ("Pregunta pendiente", "Open question")}.get(request.GET.get("enfoque"))
            if focus:
                fields["passage"] += focus[1 if get_language() == "en" else 0] + ": "
    context = {"project": project, "event": event, "draft": fields, "report": report,
               "call": call, "language_form": "contribution"}
    unavailable = call is not None and call.form is None
    if language is not None and (language not in dict(settings.LANGUAGES)
                                 or len(request.POST.getlist("language")) != 1):
        return HttpResponse(status=400)
    switching = False
    status = 200
    if not unavailable and ("amount_unit" in request.POST or "select_unit" in request.POST):
        try:
            if not call or call.data.get("form_id") != "quote-v1":
                raise ValueError
            quote_id = f'{request.path}:{UUID(str(fields["contribution_id"]))}'
            switching = switch_quote_unit(request, quote_id, answers, call.form.fields, report)
            context["review_unit"] = switching and language is None and "select_unit" not in request.POST
        except AnswerError as exc:
            switching = True
            _contribution_error(context, exc, answers)
            status = 400
        except ValueError:
            return HttpResponse(gettext("Hay campos que no corresponden a esta solicitud."), status=400)
    mode = answers.get("billing_unit")
    context["billing_unit"] = mode if mode in ("hour", "shift") else ""
    if request.method == "POST" and language is None and not unavailable and not switching:
        # Un reintento idéntico puede recuperar el comprobante incluso tras el cierre.
        try:
            with transaction.atomic():
                source, created = receive_source(
                    project_id=project.pk, event_id=event.pk, author_key=request.session["source_author"],
                    require_document=True, **fields)
                address = report_address(report, fields, answers)
                if call:
                    ayuda.respond(project.pk, request_id, source_id=source.pk,
                                  answers=answers, retry_only=not created)
                elif created:
                    from servidor.investigacion.asignacion_aportes import record_source
                    record_source(source)
                # Un reintento, aun con el mismo UUID y otra dirección, solo recupera el recibo.
                if created and address:
                    SourceReportConsent.objects.create(author_id=source.pk, email=address)
        except ValueError as exc:
            _contribution_error(context, exc, answers)
            status = 400
        else:
            quote_id = f"{request.path}:{source.pk}"
            if quote_id in request.session.get("quote_drafts", {}):
                del request.session["quote_drafts"][quote_id]
                request.session.modified = True
            return redirect("source", source_id=source.pk)
    if call:
        context.update(_response_context(call, event, language))
        if "closed" in context and request.method == "GET":
            raise Http404
        if unavailable:
            status = 409
            context.update(closed="Esta versión del formulario no está disponible.",
                           notice_title="Formulario no disponible", unformatted=answers.items())
        elif "closed" in context:
            context["notice_title"] = "Solicitud cerrada"
            if language is not None:
                status = 404
        if "closed" in context:
            context["has_draft"] = bool(answers or fields["citation"] or fields["passage"])
    if language is not None:
        # Traducir sin publicar ni guardar el contacto en la sesión.
        # Un borrador incompleto no es un error. Tras un intento fallido, volver
        # a comprobar los campos para traducir solo los avisos que sigan vigentes.
        if "closed" not in context and "error" not in context and (
                "retry" in request.POST or None in fields.values() or None in answers.values() or None in report.values()):
            try:
                previous = check_source_draft(event_id=event.pk, **fields)
                report_address(report, fields, answers)
                if call:
                    ayuda.check_response(case, previous, answers, retry_only=previous is not None)
            except (SourceInputError, AnswerError) as exc:
                _contribution_error(context, exc, answers)
    if call:
        rows = _answer_rows(call.form, answers, context.get("answer_errors"), call.data.get("unit"))
        # Elegir primero cómo se cobra. Conservar el orden de los comprobantes y borradores cerrados.
        if rows and "closed" not in context:
            rows.sort(key=lambda row: row["field"].name != "billing_unit")
            for row in rows:
                # Si llegó un valor contradictorio, dejar que se corrija incluso sin JavaScript.
                row["inactive"] = (row["field"].shift_only and mode != "shift"
                                   and not row["value"] and not row["error"])
        context["answer_rows"] = rows
    if not call or "closed" in context:
        context["return_query"] = _return_to_question(event)
    if language is not None:
        with override(language):
            _localize([event], identify_original=True)
            response = render(request, "portal/aportar.html", context, status=status)
        response.headers["Content-Language"] = language
        response.cookies.update(set_language(request).cookies)
        return response
    _localize([event], identify_original=True)
    return render(request, "portal/aportar.html", context, status=status)


def _citing_post(source, selection):
    """Resolver el regreso desde la publicación visible, sin aceptar destinos externos."""
    from servidor.investigacion.acciones import timeline

    values = selection.getlist("mensaje")
    if (len(values) != 1 or not values[0].isascii() or not values[0].isdigit()
            or len(values[0]) > 19 or int(values[0]) >= 2**63):
        return None
    number = int(values[0])
    project_id = source.event.project_id
    row = timeline(project_id).filter(sequence=number, kind__in=PUBLICATIONS,
                                      data__source_id=str(source.pk)).select_related("event").first()
    if not row:
        return None
    question = row.event.question_id
    params = {"pregunta": question}
    if snapshot(project_id).nodes.get(question, {}).get("event_id") != row.event_id:
        params["corte"] = number
    channel = public_channel(project_id, row.event_id, until=params.get("corte"))
    entry = next((post for post in channel if post["sequence"] == number
                  and post["source_id"] == str(source.pk)), None)
    if entry is None:
        return None
    debate = public_round(project_id, row.event_id, until=params.get("corte"))
    _, pair = _proposal_selection(debate, selection)
    url = reverse("project", args=[project_id], query={**params, **pair}, fragment=f"publicacion-{number}")
    return dict(sequence=number, kind=entry["kind"], author=conversation_labels(channel, debate)[number],
                question=question, version=row.event.version, href=url, pair=pair)


def _duration_number(value):
    """Cambiar solo el separador en el resumen, sin redondear el dato ni modificar el original."""
    return value.replace(".", ",") if get_language() == "es" else value.replace(",", ".")


def _amendments(updates):
    for item in updates:
        if item["uid"] is None:
            yield dict(item, rows=[])
            continue
        form = form_for(item["data"])
        if not form:
            continue
        rows = []
        for field in form.fields:
            before, after = (item[key].get(field.name, "") for key in ("before", "after"))
            if before == after:
                continue
            if field.name == "duration":
                before, after = _duration_number(before), _duration_number(after)
            rows.append(dict(field=field, before=field.display(before), after=field.display(after)))
        # Una confirmación con el mismo valor o un detalle libre también
        # crean una versión que espera su propio dictamen.
        yield dict(uid=item["uid"], version=item["version"], status=item["status"], label=item["label"], rows=rows,
                   document=item["document"], detail=item["detail"])


def _source_results(source, projection):
    """Solo enlazar resultados que citen expresamente este aporte."""
    from servidor.investigacion.acciones import timeline
    from servidor.conocimiento.publicacion import source_editions

    project = get_object_or_404(Project, pk=source.event.project_id)
    graph, cases = projection
    records = timeline(project.pk, event_id=source.event_id, until=graph.cut).filter(
        data__source_id=str(source.pk), kind__in=("channel.contribution", "finding.observation"))
    origins, findings = set(), []
    for record in records:
        if record.kind == "channel.contribution":
            origins.add(record.sequence)
            continue
        payload = record.data.get("payload")
        if (isinstance(payload, dict) and type(payload.get("origin")) is int and payload["origin"] in origins
                and record.data.get("citation") == source.citation
                and isinstance(payload.get("observed"), str) and payload["observed"].strip()):
            findings.append(record)
    for record in ayuda.authorized_findings(source, cases, findings):
        yield dict(kind="finding", sequence=record.sequence, title=_finding_title(record.data["payload"]["observed"]),
                   url=reverse("finding", args=[project.pk, record.pk]))
    for item in source_editions(project, source):
        yield dict(item, kind="edition", url=reverse("edition", args=[project.pk, item["edition"]]))


def _branch_effects(graph, validations, paused):
    """Para solicitudes anteriores o con otros requisitos, explicar la espera con las preguntas del corte."""
    branches = []
    for result in validations:
        for branch in result["branches"]:
            if branch["effect"] and not (paused and branch["ready"]):
                branch["effect"] = pgettext("efecto del aporte", branch["effect"])
            else:
                branches.append(branch)
    if not branches:
        return
    nodes = {q: graph.nodes[q].copy() for branch in branches for q in (branch["question"], *branch["missing"])}
    translate_nodes(graph.project_id, nodes, graph.cut, get_language())
    titles = {q: node.get("translation") or node["text"] for q, node in nodes.items()}
    for branch in branches:
        title = titles[branch["question"]]
        if branch["ready"]:
            effect = (gettext("Al reanudar el proyecto se podrá usar el aporte para responder «%(title)s».")
                      if paused else gettext("Ya se puede usar el aporte para responder «%(title)s»."))
            branch["effect"] = effect % {"title": title}
        elif branch["missing"]:
            missing = ", ".join(f"{q} ({titles[q]})" for q in branch["missing"])
            branch["effect"] = gettext("En espera de %(missing)s para responder «%(title)s».") % {
                "missing": missing, "title": title}
        else:
            branch["effect"] = gettext("Para responder «%(title)s» aún faltan otros requisitos.") % {"title": title}


def _clarification_hint(field, difference, author):
    if field.name == "duration":
        singular = any(Decimal(value.replace(",", ".")) == 1 for value in difference.values())
        difference = {key: _duration_number(value) for key, value in difference.items()}
        if author and not singular:
            return gettext("En el formulario indicaste %(declared)s horas y en el extracto figuran %(observed)s. "
                           "Comprueba la cotización e indica cuánto dura el turno.") % difference
    if author:
        return gettext("En el formulario indicaste «%(declared)s» y en el extracto figura «%(observed)s». "
                       "Comprueba la fuente e indica el dato correcto.") % difference
    return gettext("En el formulario figura «%(declared)s» y en el extracto, «%(observed)s».") % difference


def _source_selection(item, params):
    """Delimitar la pareja antes de leer otra ficha o procesar una aclaración."""
    others = PublicSource.objects.filter(event_id=item.event_id).exclude(pk=item.pk)
    selected, query = None, {}
    citing = _citing_post(item, params)
    if citing:
        query["mensaje"] = citing["sequence"]
        query.update(citing["pair"])
    if "comparar" in params:
        try:
            value, = params.getlist("comparar")
            key = UUID(value)
        except ValueError as error:
            raise Http404 from error
        if str(key) != value or "corte" in params:
            raise Http404
        selected = get_object_or_404(others.select_related("event"), pk=key)
        query["comparar"] = value
    try:
        number, = params.getlist("pagina") or ["1"]
        page = Paginator(others.order_by("received_at", "pk"), 8).page(number)
    except (ValueError, InvalidPage) as error:
        raise Http404 from error
    if page.number > 1:
        query["pagina"] = page.number
    return citing, query, selected, page


def _source_comparison(item, summary, selected, page, projection, citing):
    """Solo pasar datos de lectura de la otra fuente, incluso ante la sesión autora."""
    related = []
    pair = []
    if page or selected:
        graph, _ = projection
        project_id = item.event.project_id
        channel = public_channel(project_id, item.event_id, until=graph.cut)
        labels = conversation_labels(channel, public_round(project_id, item.event_id, until=graph.cut))
        # Última cita pública de esta versión. Para la ficha de entrada se
        # respeta siempre el mensaje que abrió el lector.
        citations = {post["source_id"]: dict(author=labels[post["sequence"]], sequence=post["sequence"])
                     for post in channel if post["source_id"]}
        for index, row in enumerate(page, page.start_index()):
            related.append(dict(**document_identity(row), key=str(row.pk), number=index,
                                citing=citations.get(str(row.pk)), received_at=row.received_at))
        if selected:
            other = source_summary(selected, source_tracking(selected, projection=projection))
            pair = [dict(summary, citing=citing or citations.get(summary["key"])),
                    dict(other, citing=citations.get(other["key"]))]
    return dict(related=related, comparison=pair, related_page=page)


@never_cache
@require_safe
def source(request, source_id):
    item = get_object_or_404(PublicSource.objects.select_related("event"), pk=source_id)
    return _source_page(request, item)


@never_cache
@require_http_methods(["POST"])
def withdraw_report(request, source_id):
    item = get_object_or_404(PublicSource, pk=source_id)
    if not is_source_author(item, request.session.get("source_author")):
        raise PermissionDenied
    if (request.FILES or request.POST.getlist("withdraw") != ["1"]
            or set(request.POST) - {"csrfmiddlewaretoken", "withdraw"}):
        return HttpResponse(status=400)
    SourceReportConsent.objects.filter(author_id=item.pk).delete()
    return redirect(reverse("source", args=[item.pk]) + "#informe")


def _reason_signer(ticket):
    # Vincular el código de error a su vista previa. Solo el comprobante fija la caducidad.
    return signing.Signer(salt=f"source.reason.v1:{ticket}")


def _source_page(request, item, *, review_key=None, draft=None, errors=None, status=200,
                 editorial_preview=None, editorial_error=None, editorial_draft=None, edit_message=False, selection=None,
                 private_error=None):
    citing, query, selected, page = selection or _source_selection(item, request.GET)
    _localize([item.event], identify_original=True)
    projection = tracking_snapshot(item.event.project_id)
    tracking = source_tracking(item, projection=projection)
    signed_preview = editorial_preview
    if signed_preview:
        check_preview(tracking, signed_preview)
        if edit_message:
            editorial_draft, editorial_preview = signed_preview["message"], None
    elif editorial_draft is not None and not editorial_error:
        # Traducir un borrador tampoco debe trasladarlo en silencio a otro destino.
        if not tracking["states"]:
            raise EditorialConflict("unavailable", editorial_draft)
        if (request.POST["revision"] != str(tracking["revision"])
                or request.POST.get("context", tracking["context"]) != tracking["context"]):
            raise EditorialConflict("changed", editorial_draft)
    summary = source_summary(item, tracking)
    pending = tracking["pending"]
    author = is_source_author(item, request.session.get("source_author"))
    if review_key is not None and (not pending or pending.key != review_key or not pending.fields):
        status = 409
    conflict = status == 409 and not editorial_error
    if conflict:
        draft, errors = None, None
    elif draft is not None and errors is None and ("retry" in request.POST or None in draft.values()):
        try:
            check_public_clarification(item, pending, draft)
        except AnswerError as exc:
            errors = exc.errors
    rows = _field_rows(pending.fields, draft or {}, errors, pending.unit) if pending else []
    change_unit = any(row["field"].name == "billing_unit" for row in rows)
    for row in rows:
        field = row["field"]
        row["conditional"] = change_unit and field.shift_only
        if difference := tracking["discrepancies"].get(field.name):
            row["discrepancy"] = _clarification_hint(field, difference, author)
    _branch_effects(projection[0], tracking["validations"], tracking["paused"])
    for event in tracking["history"]:
        if prompt := event.pop("prompt", None):
            event["rows"] = [row for row in _field_rows(prompt.fields, prompt.saved) if row["value"]]
            event["unavailable"] = not event["rows"]
    evaluations = [(uid, _answer_rows(form_for(data), answers)) for uid, data, answers in tracking["responses"]]
    try:
        require_administrator(request.user)
    except PermissionDenied:
        states = {}
    else:
        states = tracking["states"]
    open_editorial = bool(states) and (editorial_draft is not None or request.GET.getlist("aviso") == ["1"])
    language_form = "clarification" if author and rows else None
    if editorial_preview:
        # El selector nunca envía el formulario que contiene el motivo privado.
        language_form = "edit-editorial"
    elif open_editorial:
        language_form = "editorial"
    path = reverse("source", args=[item.pk])
    response = render(request, "portal/fuente.html", {
        "citing": citing, "query": query, "summary": summary,
        **_source_comparison(item, summary, selected, page, projection, citing),
        "return_query": None if citing else _return_to_question(item.event),
        "document": summary["document"], "changes": list(_amendments(tracking["updates"])),
        "results": list(_source_results(item, projection)),
        "source": item, "revision": tracking["revision"], "states": states, "evaluations": evaluations,
        "editorial_preview": editorial_preview,
        "editorial_error": editorial_error,
        "reason_error": _reason_signer(editorial_preview["ticket"]).sign(private_error) if private_error else None,
        "private_error": PrivateReasonError.messages.get(private_error),
        "editorial_draft": editorial_draft, "open_editorial": open_editorial,
        "editorial_context": tracking["context"] if states else None, "targets": tracking["targets"],
        "latest_notice": tracking["latest_notice"],
        "assessments": tracking["assessments"], "validations": tracking["validations"], "paused": tracking["paused"],
        "editorial": tracking["editorial"], "can_request_document": tracking["can_request_document"],
        "history": tracking["history"], "stage": tracking["stage"], "label": tracking["label"], "author": author,
        "report_requested": author and not citing and SourceReportConsent.objects.filter(author_id=item.pk).exists(),
        "pending": pending and dict(key=pending.key if author else None, reason=pending.review.reason,
                                    number=tracking["pending_reviewer"],
                                    uid=getattr(pending.review, "data", {}).get("request_id")),
        "clarification_rows": rows, "errors": errors, "conflict": conflict,
        "language_form": language_form,
        "language_path": path, "reading_url": request.build_absolute_uri(path),
        "preview_ms": preview_remaining_ms(editorial_preview) if editorial_preview else None,
    }, status=status)
    if signed_preview:
        # No entregar controles vencidos durante la preparación del HTML, tampoco al editar.
        preview_remaining_ms(signed_preview)
    return response


@never_cache
@require_http_methods(["POST"])
@sensitive_post_parameters()
@sensitive_variables()
def clarify(request, source_id):
    item = get_object_or_404(PublicSource.objects.select_related("event"), pk=source_id)
    key = request.session.get("source_author")
    if not is_source_author(item, key):
        raise PermissionDenied
    post = request.POST
    language = post.get("language")
    if (request.FILES or len(post.getlist("review")) != 1
            or language is not None and (language not in dict(settings.LANGUAGES) or len(post.getlist("language")) != 1)
            or any(k not in {"csrfmiddlewaretoken", "review", "language", "retry"}
                   and not k.startswith("answer_") for k in post)):
        return HttpResponse(gettext("Hay campos que no corresponden a esta solicitud."), status=400)
    review_key = post["review"]
    answers = _posted_answers(post)
    selection = _source_selection(item, request.GET)
    if language is not None:
        # Cambiar de idioma conserva el borrador sin crear evidencia ni trasladarlo a otra petición.
        return _translated_page(request, _source_page, item, review_key=review_key, draft=answers, selection=selection)
    try:
        complete_source(source=item, author_key=key, review_key=review_key, answers=answers)
    except ClarificationConflict:
        return _source_page(request, item, status=409, selection=selection)
    except AnswerError as exc:
        return _source_page(request, item, review_key=review_key, draft=answers, errors=exc.errors,
                            status=400, selection=selection)
    response = redirect("source", source_id=item.pk)
    if query := selection[1]:
        response["Location"] += "?" + urlencode(query)
    return response


@never_cache
@require_http_methods(["POST"])
@sensitive_post_parameters("private_reason", "ticket", "reason_error")
def follow_up(request, source_id):
    require_administrator(request.user)
    item = get_object_or_404(PublicSource.objects.select_related("event"), pk=source_id)
    post = request.POST
    if "language" in post:
        if post.get("action") not in {"edit", "preview"}:
            return HttpResponse(status=400)
        return _translated_page(request, _follow_up, item, switching=True)
    return _follow_up(request, item)


@sensitive_variables()
def _follow_up(request, item, *, switching=False):
    post = request.POST
    scope = dict(user=request.user, session_key=request.session.session_key, source=item)
    fields = {"preview": {"revision", "status", "message"}, "edit": {"ticket"},
              "confirm": {"ticket", "private_reason"}}
    action = post.get("action")
    if "context" in post:
        fields["preview"].add("context")
    if "reason_error" in post:
        fields["edit"].add("reason_error")
    if switching and "status" not in post:
        fields["preview"].discard("status")
    try:
        if (request.FILES or action not in fields
                or set(post) - {"csrfmiddlewaretoken", "action", "language"} != fields[action]
                or any(len(values) != 1 for _, values in post.lists())):
            raise ValueError
        if action == "edit":
            existing = reopen_preview(**scope, ticket=post["ticket"])
            # Solo se traduce el código del aviso. El motivo queda en blanco.
            issue = None
            if "reason_error" in post:
                code = _reason_signer(existing["ticket"]).unsign(post["reason_error"])
                if code not in PrivateReasonError.messages:
                    raise ValueError
                if switching:
                    issue = code
            return _source_page(request, item, editorial_preview=existing, edit_message=not switching,
                                private_error=issue, status=400 if issue else 200)
        if action == "preview":
            if not post["revision"].isascii() or not post["revision"].isdecimal() or len(post["revision"]) > 10:
                raise ValueError
            if switching:
                message = normalize_newlines(post["message"])
                if len(message) > 2000 or "\0" in message:
                    raise ValueError
                return _source_page(request, item, editorial_draft=message)
            draft = preview_follow_up(**scope, status=post["status"], message=post["message"],
                                      expected_revision=int(post["revision"]), expected_context=post.get("context"))
            return _source_page(request, item, editorial_preview=draft)
        try:
            record_follow_up(**scope, ticket=post["ticket"], private_reason=post["private_reason"])
        except PrivateReasonError as exc:
            # Conservar la firma original. Si caducó o cambió el destino, prevalece el conflicto.
            existing = reopen_preview(**scope, ticket=post["ticket"])
            return _source_page(request, item, status=400, editorial_preview=existing, private_error=exc.code)
    except EditorialConflict as exc:
        errors = {
            "expired": gettext("La vista previa caducó. El aviso no se publicó."),
            "changed": gettext("La ficha cambió. Revisa el estado y el destino del aviso antes de continuar."),
            "unavailable": gettext("La ficha cambió y ya no admite este aviso."),
            "invalid": gettext("La vista previa ya no es válida. Revisa el seguimiento antes de intervenir."),
        }
        return _source_page(request, item, status=409, editorial_draft=exc.message,
                            editorial_error=errors[exc.cause])
    except (ValueError, signing.BadSignature):
        return _source_page(request, item, status=400, editorial_error=gettext(
            "Revisa los campos. El mensaje público y el motivo privado deben ser distintos."))
    return redirect("source", source_id=item.pk)


def _utc(seconds):
    if seconds is None:
        return None
    try:
        return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    except (OverflowError, OSError, ValueError):
        return gettext("Fecha fuera del intervalo representable")


def _fund_context(user, now):
    from servidor.agentes import fundadores

    fund = fundadores.summary(user=user, now=now)
    fund.update(start=_utc(fund["period_start"]), end=_utc(fund["period_end"]))
    return fund


def _usage_context(project_id, user, params):
    from servidor.agentes import fundadores
    from servidor.agentes.consumo import coverage

    periods = {"dia": gettext("Día"), "semana": gettext("Semana"),
               "mes": gettext("Mes"), "acumulado": gettext("Acumulado")}
    period = params.get("consumo", "acumulado")
    # El periodo del proyecto es independiente del corte de actividad. Tanto
    # el fondo como las reservas usan el mismo segundo del reloj operativo.
    now = int(fundadores.time())
    fund = _fund_context(user, now)
    usage = coverage(project_id, period=period, now=now)
    for counts in usage["by_source"].values():
        # Solo una medición definitiva está conciliada (también con cero tokens).
        counts["provisional"] = counts["measured_runs"] - counts["reconciled_runs"]
    return {
        "fund": fund, "coverage": usage, "periods": periods, "usage_period": period,
        "usage_label": periods[period], "usage_start": _utc(usage["period_start"]), "usage_end": _utc(now),
        "measured_total": usage["founders"]["measured"] + usage["volunteers"]["measured"],
        "position_query": params,
    }


_EXPIRATIONS = {
    "participants": ngettext_lazy("Venció la reserva de un participante.",
                                  "Vencieron %(count)s reservas de participantes.", "count"),
    "founders": ngettext_lazy("Venció la reserva de un fundador.",
                              "Vencieron %(count)s reservas de fundadores.", "count"),
    "reserved_reviews": ngettext_lazy("Venció una reserva de revisión.",
                                      "Vencieron %(count)s reservas de revisión.", "count"),
}


def _preview_changes(seen, plan):
    """Explicar solo lo comprobable. Una tarea interna puede terminar sin crear un movimiento."""
    def reference(prefix, value):
        return f"{prefix}{value}" if value is not None else "—"

    diff = compare_previews(seen, plan)
    labels = dict(tasks=gettext("Tareas pendientes"), workers=gettext("Agentes con reserva interna"),
                  reserved_tasks=gettext("Reservas de la cola interna"),
                  reserved_reviews=gettext("Revisiones de aportes con reserva"),
                  participants=gettext("Plazas de participantes"), founders=gettext("Plazas de fundadores"))
    lines = []
    for row in diff["counts"]:
        key, before, after = row["field"], row["before"], row["after"]
        if not diff["events"] and before > after and key in _EXPIRATIONS:
            lines.append(_EXPIRATIONS[key] % {"count": before - after})
        else:
            lines.append(f"{labels[key]} · {before} → {after}")
    for key in diff["replaced"]:
        lines.append(gettext("%(group)s · Cambió la composición, se mantiene el total.") % {"group": labels[key]})
    for question, old, new in diff["questions"]:
        lines.append(f"{question} · {reference('v', old)} → {reference('v', new)}")
    old, new = diff["progress"]
    if new != old:
        lines.append(gettext("Último avance de la ronda") + f" · {reference('#', old)} → {reference('#', new)}")
    movements = {
        "round.start": gettext("Ronda iniciada"), "round.initial": gettext("Propuesta registrada"),
        "round.comment": gettext("Nuevo comentario"), "market.publish": gettext("Tarea publicada"),
        "market.reserve": gettext("Plaza reservada"), "market.renew": gettext("Reserva renovada"),
        "market.release": gettext("Reserva liberada"), "validation.selection": gettext("Asignación de revisión"),
        "project.effects": gettext("Comprobación de la intervención"),
    }
    for number, kind in diff["events"]:
        label = movements.get(kind) or gettext(actividad.MILESTONES.get(kind, "Movimiento"))
        lines.append(f"#{number} · {label}")
    if not lines and seen["fingerprint"] != plan["fingerprint"]:
        # Con los mismos movimientos y recuentos, solo puede cambiar el
        # intento de reserva de una tarea interna, incluso con el mismo agente.
        lines.append(gettext("Cambió la reserva de una tarea interna. Los recuentos siguen iguales."))
    return lines


@sensitive_variables("form", "signer")
def _read_notice(form, signer, field, *references):
    """Cotejar los campos de esta pestaña con el aviso firmado. El motivo viaja aparte."""
    notice = signer.unsign_object(form.get(field, ""))
    if "language" in form:
        if "action" in form:
            raise ValueError
    elif not notice["action"] or form.get("action") != notice["action"]:
        raise ValueError
    if notice["action"] and any(form.get(key) != str(notice[key]) for key in references):
        raise ValueError
    return notice


@sensitive_variables("form")
def _recover_reason(form, *, action, available, version, current):
    """Recuperar únicamente el texto enviado por el selector o el intento rechazado."""
    if action not in available or version != current:
        return None
    return normalize_newlines(form["reason"])


@sensitive_variables("form", "reason", "signer")
def _pause_conflict(form, plan, signer, stale):
    """Al traducir, comparar con la previsión rechazada sin volver a intentar la intervención."""
    if not stale:
        return dict(outcome=gettext_noop("No se aplicó la intervención. Comprueba el motivo y la previsión actualizada."))
    if plan["before"] == "finished":
        return dict(outcome=gettext_noop("No se aplicó la intervención. El proyecto ya ha finalizado."))
    action = form.get("action")
    switching = "language" in form
    if switching or action == plan["action"]:
        try:
            if "pause_notice" in form:
                # La acción caducó. Este selector solo traduce el aviso, aun si vuelve a ser posible pausar.
                expired = _read_notice(form, signer, "pause_notice")
                if expired["action"] is not None or expired["before"] != plan["before"]:
                    raise ValueError
                return dict(outcome=expired["outcome"])
            seen = _read_notice(form, signer, "summary", "sequence", "fingerprint")
            previous = seen.pop("previous", None)
            if switching:
                if (previous is None or previous["action"] != seen["action"]
                        or previous["reverses"] != seen["reverses"]):
                    raise ValueError
                seen = previous
                action = seen["action"]
        except (signing.BadSignature, ValueError):
            return dict(outcome=gettext_noop("No se pudo recuperar la previsión anterior. Revisa los recuentos actuales."))
    if action != plan["action"]:
        return dict(outcome=(gettext_noop("No se aplicó la pausa. El proyecto ya está en pausa.") if action == "pause"
                             else gettext_noop("No se aplicó la reanudación. El proyecto ya está activo.")))
    lines = _preview_changes(seen, plan)
    # Un cambio de recuentos exige otra confirmación, pero no identifica otra pausa.
    reason = _recover_reason(form, action=action, available=(plan["action"],),
                             version=seen["reverses"], current=plan["reverses"])
    if reason is None:
        return dict(lines=lines, outcome=gettext_noop("No se aplicó la reanudación. Esta pausa es distinta."))
    return dict(lines=lines, draft=reason, previous=seen,
                outcome=(gettext_noop("No se aplicó la pausa. El proyecto sigue activo.") if action == "pause"
                         else gettext_noop("No se aplicó la reanudación. El proyecto sigue en pausa.")))


@never_cache
@sensitive_post_parameters("reason", "summary", "pause_notice")
@require_http_methods(["GET", "POST"])
def control(request, project_id):
    actor = require_administrator(request.user)
    project = get_object_or_404(Project.objects.select_related("root"), pk=project_id)
    if request.method == "POST" and request.content_type == "application/json":
        from .ronda_local import operate
        require_owner(request.user, project)
        return operate(request, project)
    access = control_access(request.user, project)
    if not access or (request.method == "POST" and "pausas" not in access):
        raise PermissionDenied
    if "titular" not in access and "pregunta" in request.GET:
        raise PermissionDenied
    try:
        params, since, until = actividad.period(project, request.GET)
    except actividad.ReversedPeriod as exc:
        if "titular" not in access:
            raise Http404 from exc
        if request.method != "GET":
            raise
        # Mostrar solo los controles, sin calcular ni guardar una comparación.
        params = exc.query
        _localize([project.root], until=exc.until)
        picker = actividad.milestones(project, exc.since, exc.until,
                                     ayuda.requests(project.pk).values())
        return render(request, "portal/control.html", {
            "project": project, "position_query": params, "period_error": exc.kind,
            "board": dict(picker, live=False, project_url=reverse("project", args=[project.pk])),
        })
    signer = signing.TimestampSigner(salt=f"administracion.pausa.v2.{project.pk}.{actor}.{request.session.session_key}")
    stale = False
    if request.method == "POST":
        form = request.POST
        if request.FILES or any(len(values) != 1 for _, values in form.lists()):
            return HttpResponse(status=400)
        if "language" in form or "pause_notice" in form:
            fields = {"pause_notice"} if "pause_notice" in form else {"sequence", "fingerprint", "summary", "reason"}
            if set(form) - {"csrfmiddlewaretoken"} != fields | {"language"} or "\0" in form.get("reason", ""):
                return HttpResponse(status=400)
            return _translated_page(request, _activity_page, project, params, since, until, signer, access, stale=True)
        if "summary" in form:
            # Dos sesiones del mismo administrador pueden ver idénticos recuentos.
            # Una reconfirmación firmada pertenece a la sesión que recibió el aviso.
            try:
                _read_notice(form, signer, "summary", "sequence", "fingerprint")
            except (signing.BadSignature, ValueError):
                return _activity_page(request, project, params, since, until, signer, access, stale=True)
        try:
            apply_change(
                project.pk, user=request.user, action=request.POST.get("action"),
                reason=request.POST.get("reason", ""),
                expected_sequence=int(request.POST.get("sequence", "")),
                expected_fingerprint=request.POST.get("fingerprint"),
            )
        except ValueError as exc:
            stale = isinstance(exc, StalePreview)
        else:
            return redirect(reverse("control", args=[project.pk], query=params, fragment="pauses"))
    return _activity_page(request, project, params, since, until, signer, access, stale=stale)


@sensitive_variables("notice", "signer")
def _pause_context(request, project, until, signer, stale):
    # El corte de actividad no sustituye la previsión actual. La etiqueta,
    # el botón y el historial comparten la misma secuencia del proyecto.
    plan = preview(project.pk, user=request.user)
    notice = _pause_conflict(request.POST, plan, signer, stale) if request.method == "POST" else None
    summary = preview_summary(plan) if plan["action"] else None
    pause_notice = None
    if notice and "previous" in notice:
        # Solo dos previsiones, incluso tras varias traducciones. El motivo viaja en el textarea.
        summary["previous"] = notice.pop("previous")
    elif notice:
        # Firmar solo el mensaje de catálogo y el estado. El formulario de la acción actual queda separado.
        pause_notice = signer.sign_object(dict(action=None, outcome=notice["outcome"], before=plan["before"]))
    return {
        "notice": notice, "plan": plan,
        "summary": signer.sign_object(summary, compress=True) if summary else None,
        "language_form": "pausa-pendiente" if notice else None, "pause_notice": pause_notice,
        "consulted_state": project_state(project.pk, until=until) if until is not None else None,
        "history": intervention_history(project.pk, user=request.user, until=plan["sequence"]),
    }


@sensitive_variables("context", "signer")
def _activity_page(request, project, params, since, until, signer, access, *, stale):
    from .observatorio import InvalidComparison, input_changes, overview

    context = {"project": project}
    cases = []
    if "ayuda" in access:
        cases = ayuda.private_cases(project.pk, user=request.user, include_public=True)
        context["private_cases"] = cases
    if "pausas" in access:
        context.update(_pause_context(request, project, until, signer, stale))
    if "titular" in access:
        try:
            activity = overview(project.pk, user=request.user, since=since, until=until)
        except InvalidComparison as exc:
            raise Http404 from exc
        _localize([project.root], until=activity["cut"])
        board = actividad.board(request, project, activity, params, cases)
        if board["live"] and board["pregunta"]:
            params = dict(params, pregunta=board["pregunta"])
        context.update(activity=activity, **_usage_context(project.pk, request.user, params))
    else:
        # El relevo trabaja sobre las fichas autorizadas. No crear un periodo
        # privado, calcular saldos ni preparar el sondeo de los fundadores.
        board = dict(live=actividad.live_period(params), project_url=reverse("project", args=[project.pk]),
                     present_url=reverse("control", args=[project.pk], fragment="pauses"))
        _localize([project.root], until=until)
        context["delegated"] = True
        if until is not None:
            context.update(change={"since": since}, activity={"cut": until})
            if "ayuda" in access:
                board["inputs"] = input_changes(project.pk, since=since, until=until)
    context.update(board=board, position_query=params)
    return render(request, "portal/control.html", context, status=409 if context.get("notice") else 200)


def _help_signer(request, project, request_id):
    return signing.Signer(salt=f"administracion.ayuda.v1.{project.pk}.{request_id}."
                               f"{request.user.pk}.{request.session.session_key}")


@sensitive_variables("form", "reason")
def _management_notice(request, project, request_id):
    """El comprobante describe el aviso y la acción ofrecida. Nunca contiene el motivo."""
    form = request.POST
    notice = _read_notice(form, _help_signer(request, project, request_id), "help_notice",
                          "sequence", "request_uid", "revision")
    action = notice["action"]
    fields = {"help_notice", "language" if "language" in form else "action"}
    if action:
        fields.update(("sequence", "request_uid", "revision", "reason"))
        if action == "delegate":
            fields.add("responsible")
        reason = normalize_newlines(form.get("reason", ""))
        if len(reason) > 4000 or "\0" in reason:
            raise ValueError
    if request.FILES or set(form) - {"csrfmiddlewaretoken"} != fields:
        raise ValueError
    return notice


@sensitive_variables("form", "draft", "reason")
def _changed_help(request, project, request_id, params, *, notice=None):
    """Devolver solo la ficha afectada. El borrador no pasa por la sesión ni por la URL."""
    form = request.POST
    cards = ayuda.private_cases(project.pk, user=request.user, include_public=True)
    card = next((c for c in cards if c["request"].data["request_id"] == request_id), None)
    if card is None or (notice and notice["request_uid"] != str(card["request"].pk)):
        raise Http404
    # Mostrar los cambios desde el envío rechazado. Comparar el borrador con
    # la revisión de la ficha que recibió la persona después del rechazo.
    revision, action = (notice["since"], notice["action"]) if notice else (int(form["revision"]), form["action"])
    changes = [row for row in card["history"] if row.sequence > revision]
    for entry in card["entries"]:
        row = entry["row"]
        if row.sequence > revision:
            row.label = gettext("Respuesta recibida")
            changes.append(row)
    changes.sort(key=lambda row: row.sequence)

    draft = None
    if action == "answer" and card["actions"] and not card["request"].data["public"]:
        # El mismo comprobante impide duplicar la respuesta si se reenvía desde otra pestaña.
        card["token"] = form["token"]
        draft = dict(action=action, response=form["response"])
    elif action in ayuda.ACTIONS:
        # En el primer rechazo se ofrece la ficha actual. Al traducir o reconfirmar
        # se exige la revisión exacta que recibió esa pestaña en el aviso.
        reason = _recover_reason(form, action=action, available=dict(card["actions"]),
                                 version=notice["revision"] if notice else card["revision"], current=card["revision"])
        if reason is not None:
            draft = dict(action=action, reason=reason)
            # La previsión puede cambiar sin otra revisión de la solicitud. Usar el
            # mismo corte que el detalle por rama, sin dar por autorizado ningún uso.
            if card["branches"] and not (card["disputed"] or card["interventions"]):
                card["ready_count"] = sum(not b["missing"] and not b["blocked"] for b in card["branches"])
    elif action in ("accept", "reject", "extend", "review", "intervene", "request_clarification", "clarify",
                    "provide_evidence"):
        for entry in card["entries"]:
            if entry["row"].sequence != int(form["response_sequence"]):
                continue
            if action == entry["follow_up"] and entry["version"] == int(form["evidence_sequence"]):
                draft = dict(action=action, reason=form["reason"])
                if action == "intervene" and not card["request"].data["public"]:
                    draft.update(missing_evidence=form["missing_evidence"], evidence_owner=form["evidence_owner"])
            elif action in entry["operations"] and str(entry["row"].pk) == form.get("response_uid"):
                if action == "provide_evidence":
                    if (str(entry["requested"].pk) == form["intervention_uid"]
                            and entry["version"] == int(form["evidence_sequence"])):
                        draft = dict(action=action, reference=form["reference"], evidence=form["evidence"])
                elif action == "clarify":
                    if (str(entry["review"].pk) == form.get("review_uid")
                            and entry["version"] == int(form["evidence_sequence"])):
                        draft = dict(action=action, response=form["response"])
                elif form.get("clarification_sequence") == (
                        str(entry["correction"].sequence) if entry["correction"] else None):
                    draft = dict(action=action, reason=form["reason"])
                    if action == "request_clarification":
                        draft["criterion"] = int(form["criterion"])
            entry["draft"] = draft
            break
    context = {}
    if action in ayuda.ACTIONS or notice:
        context["language_form"] = "gestion-pendiente"
        context["help_notice"] = _help_signer(request, project, request_id).sign_object(dict(
            since=revision, action=action if draft else None, sequence=card["request"].sequence,
            request_uid=str(card["request"].pk), revision=card["revision"]))
    return render(request, "portal/control.html", {
        **context, "project": project, "private_cases": [card], "position_query": params, "draft": draft,
        # El aviso de conflicto conserva el periodo aunque se renderice sin el resto del panel.
        "board": {"live": actividad.live_period(params)},
        "conflict": request_id, "changes": changes, "language_path": reverse("control", args=[project.pk]),
    }, status=409)


@never_cache
@sensitive_post_parameters()
@require_http_methods(["POST"])
def private_help(request, project_id, request_id):
    from django.http import HttpResponseBadRequest

    require_administrator(request.user)
    project = get_object_or_404(Project.objects.select_related("root"), pk=project_id)
    access = control_access(request.user, project)
    if "ayuda" not in access or ("titular" not in access and "pregunta" in request.GET):
        raise PermissionDenied
    params, _, _ = actividad.period(project, request.GET)
    form = request.POST
    notice = None
    try:
        if any(len(values) != 1 for key, values in form.lists() if key not in ("consumers", "excerpt")):
            raise ValueError("Campo de gestión repetido")
        if "language" in form or "help_notice" in form:
            notice = _management_notice(request, project, request_id)
            if "language" in form:
                return _translated_page(request, _changed_help, project, request_id, params, notice=notice)
        expected = int(form.get("sequence", ""))
        request_uid = form.get("request_uid")
        action = form.get("action")
        consumers = form.getlist("consumers") if action in ("accept", "extend") else []
        targets = {q: form.get(f"target_{q}") for q in consumers}
        correction = int(form["clarification_sequence"]) if "clarification_sequence" in form else None
        if "excerpt" in form and action != "accept":
            raise ValueError("Solo se citan pruebas al validar")
        if action in ("clarify", "request_clarification") and "consumers" in form:
            raise ValueError("Una aclaración no autoriza usos")
        if action in ("delegate", "alternatives", "detail", "decline", "review", "intervene"):
            version = {}
            if action in ("review", "intervene"):
                version = dict(response_sequence=int(form.get("response_sequence", "")),
                               evidence_sequence=int(form.get("evidence_sequence", "")))
            ayuda.manage(project.pk, request_id, user=request.user, expected=expected,
                         request_uid=request_uid, revision=int(form.get("revision", "")),
                         action=action, reason=form.get("reason"), responsible=form.get("responsible"),
                         missing_evidence=form.get("missing_evidence"), evidence_owner=form.get("evidence_owner"),
                         **version)
        elif action == "answer":
            ayuda.respond_private(project.pk, request_id, user=request.user, expected=expected,
                                  revision=int(form.get("revision", "")),
                                  token=form.get("token"), response=form.get("response"), request_uid=request_uid)
        elif action == "provide_evidence":
            evidence = normalize_newlines(form.get("evidence", ""))
            for value, label in ((form.get("reference", ""), gettext("Referencia del documento")),
                                 (evidence, gettext("Prueba aportada"))):
                if not value.strip():
                    return HttpResponseBadRequest(f'{label} · {gettext("Completa este campo.")}')
            fields = {"action", "sequence", "request_uid", "revision", "response_uid", "response_sequence",
                      "evidence_sequence", "intervention_uid", "reference", "evidence"}
            if (request.FILES or set(form) - {"csrfmiddlewaretoken"} != fields or not actividad.live_period(params)
                    or any(not form[name].isascii() or not form[name].isdecimal()
                           for name in ("sequence", "revision", "response_sequence", "evidence_sequence"))):
                raise ValueError("Comprueba los datos del anexo.")
            ayuda.provide_evidence(project.pk, request_id, user=request.user, expected=expected,
                                   request_uid=request_uid, revision=int(form["revision"]),
                                   response_uid=form["response_uid"], response_sequence=int(form["response_sequence"]),
                                   evidence_sequence=int(form["evidence_sequence"]),
                                   intervention_uid=form["intervention_uid"], reference=form["reference"],
                                   evidence=evidence)
        elif action == "clarify":
            ayuda.clarify_private(project.pk, request_id, user=request.user, expected=expected,
                                  revision=int(form.get("revision", "")), request_uid=request_uid,
                                  response_uid=form.get("response_uid"), review_uid=form.get("review_uid"),
                                  response_sequence=int(form.get("response_sequence", "")),
                                  evidence_sequence=int(form.get("evidence_sequence", "")),
                                  response=form.get("response"))
        elif action == "extend":
            ayuda.extend_private(project.pk, request_id, user=request.user, expected=expected,
                                 revision=int(form.get("revision", "")),
                                 request_uid=request_uid, response_uid=form.get("response_uid"),
                                 response_sequence=int(form.get("response_sequence", "")),
                                 clarification_sequence=correction,
                                 consumers=consumers, targets=targets, reason=form.get("reason"))
        elif action in ("accept", "reject", "request_clarification"):
            ayuda.verify(project.pk, request_id, user=request.user, expected=expected,
                         revision=int(form.get("revision", "0")),
                         request_uid=request_uid, response_uid=form.get("response_uid"),
                         response_sequence=int(form.get("response_sequence", "")),
                         accepted=action == "accept", reason=form.get("reason"),
                         pending_criterion=(int(form.get("criterion", "")) if action == "request_clarification" else None),
                         clarification_sequence=correction,
                         excerpts=tuple(form.getlist("excerpt")) if action == "accept" else None,
                         consumers=consumers, targets=targets)
        else:
            raise ValueError("Decisión desconocida")
    except ayuda.CardChanged:
        return _changed_help(request, project, request_id, params, notice=notice)
    except (ValueError, signing.BadSignature):
        if form.get("action") == "provide_evidence":
            for name, label, limit in (("reference", gettext("Referencia del documento"), 600),
                                       ("evidence", gettext("Prueba aportada"), 4000)):
                if len(normalize_newlines(form.get(name, ""))) > limit:
                    return HttpResponseBadRequest(gettext("%(field)s · Usa como máximo %(limit)s caracteres.") %
                                                  {"field": label, "limit": limit})
            return HttpResponseBadRequest(gettext(
                "No se pudo registrar la prueba. Revisa la solicitud y la versión de la respuesta."))
        if form.get("action") == "intervene" and ("missing_evidence" in form or "evidence_owner" in form):
            return HttpResponseBadRequest(gettext(
                "Revisa el motivo, la prueba pendiente y quién debe conseguirla."))
        return HttpResponseBadRequest(gettext("Comprueba el estado, la versión y el motivo."))
    return redirect(reverse("control", args=[project.pk], query=params, fragment="ayuda-" + request_id))


def _rate_cut(project, edition, until, phase):
    """Corte de la raíz que hizo pública esta fase, sin enlazar movimientos parciales."""
    from servidor.investigacion.acciones import timeline

    return timeline(project.pk, event_id=project.root_id, until=until).filter(
        kind="trial.result", actor_id="muestra", data__comparison__edition=edition,
        data__comparison__phase=phase).values_list("sequence", flat=True).last()


def _revised_context(project, base, revised, *, until):
    from servidor.conocimiento.contribuciones import edition_credits
    from servidor.conocimiento.descargas import TYPES

    history = ediciones.history(project, base, revised, until=until)
    cut = history["publication"]["sequence"]
    context = dict(project=project, revised=revised, result_codes=("P30", "P31"), **history,
                   credits=edition_credits(project, revised, cited=cut), hourly_a=revised["values"]["a"] // 4)
    if base:
        # La segunda columna de la 1.1 procede de la revisión citada, nunca del borrador.
        context.update(ediciones.comparison(base["original"], revised["values"]))
        context["cited"] = base["cited"]
        context["objection"] = next((c for c in context["credits"] if c["role"] == "objection"
                                     and c["number"] == base["article"]["objection"]), None)
        context["price_objection"] = _rate_cut(project, base["edition"], cut, "review")
        context["reopened"] = _rate_cut(project, base["edition"], cut, "reopen")
        context["evidence"] = ediciones.evidence(project, base, revised)
        if base["files"]:
            context["historical_csv"] = sum(bool(item["file"]) for item in ediciones.evidence(project, base))
            if context["historical_csv"]:
                context["previous_version"] = "1.0"
                context["previous_marker"] = ediciones.provisional_legend(base["article"], context["previous_version"])
    # Las primeras revisiones sin créditos no tienen documentos descargables.
    if revised.get("credits") and context.get("evidence"):
        context["download_types"] = TYPES
        context["revision_marker"] = ediciones.provisional_legend(revised, revised["version"])
    return context


def _current_publication(request, project, *, draft, cut):
    """Resolver el enlace general y el borrador con un único corte de lectura."""
    from servidor.conocimiento.publicacion import initial_draft, published, revision

    base = published(project, until=cut)
    if not base:
        room = ediciones.room(project, until=cut)
        if room and not draft:
            return redirect("edition", project.pk, room["edition"])
        try:
            preview = initial_draft(project, until=cut)
        except ValueError as error:
            raise Http404 from error
        context = dict(project=project, preview=preview, root=preview["root"])
        if room:
            context.update(latest=room["edition"], version=room["article"]["version"])
        return render(request, "portal/borrador.html", context)

    revised = revision(project, previous=base["edition"], until=cut)
    latest = revised or base
    if not draft:
        return redirect("edition", project.pk, latest["edition"])

    history = ediciones.history(project, base, revised, until=cut)
    versions = {c["code"]: c["question_version"] for c in base["article"]["claims"]}
    # La reapertura pertenece al historial anterior a la revisión, aunque
    # se publique otro movimiento después. Los importes de la 1.1 son propios.
    if revised:
        historical = _rate_cut(project, base["edition"], history["publication"]["sequence"], "reopen")
        prices = revised["values"]
        versions = revised.get("versions", versions)
    else:
        historical = base["updated"]
        prices = base["change"] if base["phase"] == "reopen" else base["original"]
    graph, nodes, _ = public_questions(project, cut=cut)
    return render(request, "portal/borrador.html", dict(
        project=project, root=nodes[graph.root], edition=base["edition"], phase=base["phase"], study=latest["study"],
        valid_from=latest["valid_from"], valid_until=latest["valid_until"], revised=revised,
        latest=latest["edition"], version=latest.get("version", "1.0"), versions=versions,
        historical=historical, prices=ediciones.display_prices(prices), **history))


@never_cache
@require_safe
def edition(request, project_id, edition_id=None, *, draft=False):
    """La edición enlaza el texto citado con un aviso separado de las novedades."""
    from servidor.conocimiento.contribuciones import edition_credits
    from servidor.conocimiento.descargas import TYPES
    from servidor.conocimiento.publicacion import published, revision
    from servidor.investigacion.acciones import timeline

    project = get_object_or_404(Project.objects.select_related("root"), pk=project_id)
    # La cita, la posible revisión y su vigencia deben leerse en el mismo instante.
    cut = timeline(project.pk).values_list("sequence", flat=True).last() or 0
    if edition_id is None:
        return _current_publication(request, project, draft=draft, cut=cut)
    context = published(project, edition=edition_id, until=cut)
    if not context:
        room = ediciones.room(project, edition=edition_id, until=cut)
        if room:
            _localize_root(project, room["article"]["cut"])
            return render(request, "portal/edicion_sala.html", dict(project=project, **room))
        revised = revision(project, edition=edition_id, until=cut)
        if not revised:
            raise Http404
        base = published(project, edition=revised["previous"], until=cut)
        return render(request, "portal/revision.html", _revised_context(project, base, revised, until=cut))
    revised = revision(project, previous=context["edition"], until=cut)
    history = ediciones.history(project, context, revised, until=cut)
    # Un reintento de la reapertura posterior a la 1.1 no mueve su antecedente.
    if revised and context["updated"] > history["publication"]["sequence"]:
        context = published(project, edition=edition_id, until=history["publication"]["sequence"])
        if not context:
            raise Http404
    context["revised"] = revised
    context["price_warning"] = bool(revised) or context["phase"] in ("review", "reopen")
    _localize_root(project, context["cited"])
    context["credits"] = edition_credits(project, context["article"], cited=context["cited"])
    context["evidence"] = ediciones.evidence(project, context)
    if context["files"]:
        # Resumir el mismo inventario que validó las versiones y los permisos del ZIP.
        context.update(download_types=TYPES, zip_originals=[], zip_excerpts=[])
        for item in context["evidence"]:
            group = "zip_originals" if item["file"] else "zip_excerpts"
            context[group].append(f'{item["code"]} v{item["version"]}')
    context["objection"] = next((c for c in context["credits"] if c["role"] == "objection"
                                 and c["number"] == context["article"]["objection"]), None)
    context["price_objection"] = _rate_cut(project, context["edition"], context["updated"], "review")
    if context["phase"] == "reopen":
        context["reopened"] = _rate_cut(project, context["edition"], context["updated"], "reopen")
    context.update(ediciones.comparison(context["original"], revised["values"] if revised else context["change"]))
    # La reapertura ya explica por qué sigue abierta P30. Mostrar también un
    # dictamen posterior o una nueva objeción sin adelantar una publicación.
    if (revised or not context["price_warning"] or not history.get("open_question")
            or history.get("later_objections")):
        for field in ("confirmed", "same_verdict", "status", "later_objections"):
            context[field] = history.get(field)
    return render(request, "portal/edicion.html", context)


@require_safe
def download(request, project_id, edition_id, fmt):
    from django.http import HttpResponse
    from servidor.conocimiento import descargas
    from servidor.conocimiento.publicacion import published, revision

    if fmt not in descargas.TYPES:
        raise Http404
    project = get_object_or_404(Project, pk=project_id)
    context = published(project, edition=edition_id)
    try:
        if context and context["files"] and context["article"]:
            data = descargas.download(context, fmt)
            version = "1.0"
        else:
            revised = revision(project, edition=edition_id)
            if not revised or not revised.get("credits"):
                raise Http404
            data = descargas.revised_download(project, revised, fmt)
            version = "1.1"
    except ValueError as error:
        raise Http404 from error
    filename = f"la-horda-{version}-{edition_id[:12]}.{fmt}"
    response = HttpResponse(data, content_type=descargas.TYPES[fmt], headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "X-Content-Type-Options": "nosniff",
    })
    # Las dos ediciones se descargan en español incluso desde la interfaz inglesa.
    response["Content-Language"] = "es"
    return response
