"""Lectura pública de La Horda. Investigación, canal, red y hallazgos."""

from datetime import UTC, datetime
from urllib.parse import urlencode
from uuid import UUID

from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.cache import add_never_cache_headers
from django.utils.translation import get_language, gettext, ngettext, pgettext
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from servidor.agentes.canales import public_channel
from servidor.agentes.publicaciones import DEBATE_RECORDS, PUBLICATIONS
from servidor.conocimiento import hallazgos
from servidor.integridad.desacuerdo import from_channel, misma_hipotesis
from servidor.investigacion import ayuda
from servidor.investigacion.grafo import snapshot
from servidor.investigacion.navegacion import date_options, navigation, public_cut, without_filters
from servidor.investigacion.objeciones import debate_summary, link_evidence
from servidor.investigacion.red import NETWORK_PAGES, agent_mark, conversation_labels, network
from servidor.investigacion.rondas import compare_proposals, public_round
from servidor.investigacion.validacion_aportes import form_for

from . import actividad
from .estado import is_paused
from .fuentes import document_url
from .fundadores import project_start
from .models import Project, PublicSource
from .proyectos import INITIAL_CRITERIA
from .temas import project_topic


def _localize(questions, *, identify_original=False, until=None):
    """Añadir traducciones de muestra a las instancias de lectura de esta petición."""
    from servidor.investigacion.models import ResearchEvent

    by_id = {item.pk: item for item in questions}
    # Los rótulos pertenecen a esta lectura. La misma instancia puede
    # consultarse de nuevo en otro idioma o antes de publicarse el título.
    for item in by_id.values():
        item.__dict__.pop("translation", None)
        item.__dict__.pop("original_language", None)
    language = get_language()
    translations = ResearchEvent.objects.filter(event_id__in=by_id, kind="trial.translation")
    if until is not None:
        translations = translations.filter(sequence__lte=until)
    if not identify_original:
        translations = translations.filter(data__language=language)
    for event_id, data in translations.order_by("sequence").values_list("event_id", "data"):
        item = by_id[event_id]
        if data.get("language") == language:
            item.translation = data["text"]
            item.original_language = data["original"]
        elif not hasattr(item, "translation"):
            # Portada y seguimiento rotulan también el título sin traducir.
            item.original_language = data.get("original")


def _localize_root(project, cut):
    """La biblioteca y la síntesis solo conocen traducciones publicadas hasta su corte."""
    root = project.root
    _localize([root], identify_original=True, until=cut)
    if not getattr(root, "translation", None):
        # El ejemplo de calendarios tiene el título traducido en el catálogo del ensayo.
        title = pgettext("hallazgo", root.text)
        if title != root.text:
            root.translation = title
            root.original_language = "es"


def _describe_link(edge):
    """El diagrama y los dos listados comparten dirección, tipo y recuento."""
    citations = edge["citations"]
    replies = edge["count"] - citations
    totals = []
    if replies:
        totals.append(ngettext("%(total)s respuesta", "%(total)s respuestas", replies) % {"total": replies})
    if citations:
        totals.append(ngettext("%(total)s cita", "%(total)s citas", citations) % {"total": citations})
    if replies and citations:
        title = gettext("Respuestas y citas de %(author)s a %(recipient)s")
    elif citations:
        title = gettext("Citas de %(author)s a %(recipient)s")
    else:
        title = gettext("Respuestas de %(author)s a %(recipient)s")
    edge["title"] = title % {"author": edge["start"]["label"], "recipient": edge["end"]["label"]}
    edge["summary"] = " · ".join(totals)


def _network_context(project_id, context, channel, params):
    """Conservar la selección validada al compartir, traducir y recorrer el tiempo."""
    controls = ("agente", "vinculo", "desde", "alcance", "grupo", *NETWORK_PAGES)
    if (any(len(params.getlist(k)) > 1 for k in controls) or params.get("agente") and params.get("vinculo")
            or params.get("alcance") not in (None, "proyecto")):
        raise Http404
    project = params.get("alcance") == "proyecto"
    graph = network(project_id, selected=context["selected"], until=context["cut"],
                    debate=context["round"], channel=channel, agent=params.get("agente"),
                    link=params.get("vinculo"), since=params.get("desde"), since_date=context["since_date"],
                    questions=context["rows"] if project else None, group=params.get("grupo"), params=params)
    for edge in (*graph["bonds"], *graph["drawn"], *graph["connections"]):
        if "title" not in edge:
            _describe_link(edge)
    graph["dates"], graph["compact"] = date_options(dict(graph["dates"]), graph["since"], context["full_history"])
    period = {"desde": graph["since"]} if graph["since"] else {}
    scope = {"alcance": "proyecto"} if project else {}
    if graph["group"]:
        scope["grupo"] = graph["group"]["key"]
    focus = {}
    if graph["node"]:
        focus["agente"] = graph["node"]["key"]
    elif graph["edge"]:
        focus["vinculo"] = graph["edge"]["key"]
    # Con una selección en otra página, el 1 explícito también fija la lectura.
    pages = {key: page["number"] for key, page in graph["pages"].items()
             if page["number"] > 1 or page["focus"] > 1}
    # Al entrar en un grupo, sus listas tienen otro orden y tamaño.
    retained = ("paggrupos", "pagagentes", "pagvinculos") if graph["group"] else ("paggrupos",)
    lists = {k: v for k, v in pages.items() if v > 1 and k in retained}
    query = context["query"]
    context.update(network=graph, scope_query=dict(query, **period),
                   network_query=dict(query, **period, **scope, **lists),
                   position_query=dict(query, **period, **scope, **focus, **pages),
                   present_query=dict(context["present_query"], **period, **scope, **focus),
                   period_query=dict(query, **scope, **focus),
                   unfiltered=dict(context["unfiltered"], **period, **scope, **focus))
    # La red del proyecto sigue siendo la misma al cambiar de pregunta.
    # Entre dos redes locales solo se comparte el periodo.
    context["question_query"] = context["position_query"] if project else context["scope_query"]
    if project:
        for step in graph["events"]:
            if step["question"] != context["selected"]["question_id"]:
                # Ningún par de propuestas de otra pregunta pasa al canal de destino.
                step["channel_url"] = "?" + urlencode(dict(context["position_query"], pregunta=step["question"]))


def _network_pages(context):
    """Preparar los saltos solo después de validar la comparación de propuestas."""
    # Una selección nueva sitúa su propia lista sin mover la otra del grupo.
    query = context["network_query"]
    context["agent_query"] = {k: v for k, v in query.items() if k != "pagagentes"}
    context["link_query"] = {k: v for k, v in query.items() if k != "pagvinculos"}
    for key, page in context["network"]["pages"].items():
        for delta, direction in ((-1, "previous"), (1, "next")):
            number = page["number"] + delta
            if 1 <= number <= page["count"]:
                page[direction] = dict(context["position_query"], **{key: number})


def _mark_authors(context, channel):
    """Al seguir una cita, conservar la marca y el nombre de esa intervención."""
    labels = conversation_labels(channel, context["round"])
    anchors = {member["tracking_url"]: f"#relevo-{i}"
               for i, member in enumerate(context["handoff_credits"], 1)}
    for post in channel:
        post["handoff_anchor"] = anchors.get(post["tracking_url"])
    if graph := context.get("network"):
        for step in graph["events"]:
            labels[step["origin"]] = step["label"]
            for original in step["recipients"]:
                labels[original["sequence"]] = original["label"]
            if original := step.get("original"):
                labels[original["sequence"]] = original["label"]
            if step["objection"]:
                labels[step["objection"]] = step["cited"]["label"]
    _debate_labels(context["round"], channel, labels)
    return labels


def _debate_labels(debate, channel, labels):
    for post in channel:
        post["label"] = labels[post["sequence"]]
    if debate:
        for item in (*debate["proposals"], *debate["comments"]):
            item["mark"] = agent_mark(item["actor"])
            item["label"] = labels[item["sequence"]]
        for acceptance in debate.get("corrections", {}).values():
            acceptance["label"] = labels[acceptance["sequence"]]
        if record := debate.get("synthesis"):
            record["label"] = labels[record["sequence"]]
    for item in (*channel, *(debate["comments"] if debate else ())):
        if (status := item.get("objection_status")) and status["sequence"]:
            status["label"] = labels[status["sequence"]]


def _link_objections(channel, links, *, project_id=None, query=None):
    for entry in channel:
        link = links.get(entry["sequence"])
        if "objection_status" not in entry or not link:
            continue
        entry.update(link)
        if project_id and entry["help_requests"]:
            # Seguimiento y los incrementos pueden no tener la tarjeta en la misma página.
            destination = dict(query)
            destination.setdefault("corte", entry["help_sequence"])
            entry["help_url"] = reverse("project", args=[project_id], query=destination)


def _debate_context(debate, channel, *, after=None):
    """Incluir respuestas sin mensaje nuevo en el cursor del seguimiento en vivo."""
    summary = debate_summary(debate, channel)
    cursor = channel[-1]["sequence"] if channel else 0
    changes = []
    if summary:
        cursor = max(cursor, debate["opening"]["sequence"], summary["record"].get("sequence", 0))
        if summary["decision"]:
            cursor = max(cursor, summary["decision"]["sequence"])
        for _, acceptance in summary["accepted"]:
            cursor = max(cursor, acceptance["sequence"])
        for item in (*channel, *debate["comments"]):
            if status := item.get("objection_status"):
                number = max(status["sequence"] or 0, item.get("help_sequence", 0))
                cursor = max(cursor, number, item["sequence"])
                if after is not None and number > after and ("action" in item or item["sequence"] <= after):
                    changes.append(item)
    return dict(debate_synthesis=summary, channel_cursor=cursor, status_updates=changes)


def _proposal_selection(debate, params):
    """El par de regreso debe existir en esta versión y proceder de dos campos únicos."""
    names = ("primera", "segunda")
    requested = ()
    if any(name in params for name in names):
        requested = tuple(params[name] if len(params.getlist(name)) == 1 else None for name in names)
    comparison = compare_proposals(debate, requested)
    if comparison and requested and not comparison["invalid"]:
        return comparison, dict(zip(names, requested, strict=True))
    return comparison, {}


def _compare_round(context, params):
    """Conservar un par público solo en los enlaces de la misma pregunta."""
    comparison, pair = _proposal_selection(context["round"], params)
    if not comparison:
        return {}
    # El formulario ya envía ambas selecciones. Los campos ocultos conservan
    # solo la posición anterior y nunca duplican los nombres de los selectores.
    context.update(comparison=comparison, pair_query=context["position_query"],
                   show_comparison=bool(pair or comparison["invalid"]), proposal_query=urlencode(pair))
    if pair:
        for key in ("position_query", "time_query", "present_query", "browse_query",
                    "network_query", "period_query", "scope_query"):
            if key in context:
                context[key] = dict(context[key], **pair)
    return pair


def _debate_navigation(context, channel):
    """Conservar sin JavaScript solo fragmentos públicos del corte mostrado."""
    context.update(_debate_context(context["round"], channel))
    targets = {post["sequence"]: f"publicacion-{post['sequence']}" for post in channel}
    context["language_targets"] = targets
    summary = context["debate_synthesis"]
    if not summary or not context.get("comparison"):
        context["debate_synthesis"] = None
        return
    anchors = {item["sequence"]: item["anchor"] for _, group in summary["groups"] for item in group}
    anchors["sintesis"] = "sintesis-debate"
    targets.update(anchors)
    # El movimiento puede citar una objeción anterior. Se conserva su propio corte.
    ref = context["movement_reference"]
    if ref and ref["question"] == context["selected"]["question_id"] and ref["anchor"] in anchors.values():
        ref["query"] = dict(context["time_query"], corte=ref["sequence"])


def _message_sources(project_id, entries, originals, since):
    """Comprobar también el original de una cita recibida en una actualización parcial."""
    visible = {post["sequence"] for post in entries}
    for post in entries:
        visible.update((post["message_sequence"], post["target_sequence"]))
        visible.update(post.get("dispute", {}).get("addresses", ()))
    references = {}
    for number in visible:
        post = originals.get(number)
        if not post or not post["source_id"] or since and number < since:
            continue
        try:
            references[number] = UUID(str(post["source_id"]))
        except ValueError:
            continue
    sources = PublicSource.objects.filter(event__project_id=project_id, pk__in=references.values())
    by_id = {s.pk: s for s in sources.only("citation", "passage", "received_at")}
    return {number: by_id[uid] for number, uid in references.items()
            if uid in by_id and by_id[uid].received_at <= datetime.fromisoformat(originals[number]["received_at"])}


def _messages(project_id, query, entries, originals, *, labels, network=None, network_query=None):
    """Preparar solo la lectura. Las citas se resuelven en el mismo canal y corte."""
    since = network["since"] if network else None
    actors = {a["key"]: a for a in network["actors"]} if network and entries else {}
    by_sequence = {post["sequence"]: post for post in originals}
    sources = _message_sources(project_id, entries, by_sequence, since)
    project_url = reverse("project", args=[project_id])
    for post in entries:
        mark = agent_mark(post["author"]["agent_id"])
        # Un original citado puede ser anterior al periodo y su autor seguir en la red.
        # Fuera de la selección, abrir su perfil en la pregunta que contiene el mensaje.
        if actor := actors.get(mark["key"]):
            params = dict(network_query, agente=mark["key"])
            if "group" in actor:
                params["grupo"] = actor["group"]
        else:
            params = dict(query, vista="red", agente=mark["key"])
            if since and post["sequence"] >= since:
                params["desde"] = since
        source = sources.get(post["sequence"])
        citation = source.citation if source else None
        post.update(mark=mark, label=labels[post["sequence"]], instant=datetime.fromisoformat(post["received_at"]),
                    profile_url=project_url + "?" + urlencode(params) + "#seleccion-red",
                    source=source, citation=citation, document=document_url(citation))
        target = post["message_sequence"] or post["target_sequence"]
        targets = post.get("dispute", {}).get("addresses", [target] if target else [])
        post["quotes"] = []
        for number in targets:
            if number in by_sequence and number < post["sequence"]:
                original = by_sequence[number]
                argument = original.get("dispute", {})
                post["quotes"].append(dict(
                    sequence=number, kind=original["kind"], version=original["version"],
                    label=labels[number],
                    statement=argument.get("statement") or argument.get("counterexample"),
                    body=original["body"], language=original["language"],
                    has_source=number in sources))


@never_cache
@require_safe
def channel_updates(request, project_id, question_id, version):
    """Solo el presente. Recortar después de reconstruir la apertura, las citas y los exámenes."""
    from servidor.investigacion.acciones import timeline

    raw = request.GET.get("despues", "")
    if (set(request.GET) != {"despues"} or len(request.GET.getlist("despues")) != 1
            or not raw.isascii() or not raw.isdigit() or len(raw) > 19 or int(raw) >= 2**63):
        raise Http404
    after = int(raw)
    try:
        graph = snapshot(project_id)
    except Project.DoesNotExist as error:
        raise Http404 from error
    selected = graph.nodes.get(question_id)
    if not selected or selected["version"] != version:
        raise Http404
    rows = timeline(project_id, event_id=selected["event_id"], until=graph.cut)
    changes = Q(kind__in=(*PUBLICATIONS, *DEBATE_RECORDS)) | Q(kind="round.comment", data__action="refutar")
    linked = Q(kind="help.request", data__public=True, data__objection_sequence__isnull=False)
    changes |= linked | Q(kind="help.review", data__accepted=True)
    # El sondeo inicial de un canal vacío no descarga la estructura del proyecto.
    # Quien ya leyó la ronda abierta sigue los cambios desde su publicación conjunta.
    if after:
        changes |= Q(kind__in=("tree.decision", "trial.correction"))
    if not rows.filter(changes, sequence__gt=after).exists():
        return HttpResponse(status=204)
    channel = public_channel(project_id, selected["event_id"], until=graph.cut)
    if channel and rows.filter(linked).exists():
        cases = ayuda.requests(project_id, until=graph.cut)
        links = ayuda.objection_links(cases).get(selected["event_id"], {})
        _link_objections(channel, links, project_id=project_id, query={"pregunta": question_id})
    entries = [post for post in channel if post["sequence"] > after]
    debate = public_round(project_id, selected["event_id"], until=graph.cut, with_milestones=True)
    link_evidence(project_id, selected["event_id"], debate, channel)
    labels = conversation_labels(channel, debate)
    _debate_labels(debate, channel, labels)
    extra = _debate_context(debate, channel, after=after)
    if extra["channel_cursor"] <= after:
        return HttpResponse(status=204)
    _messages(project_id, {"pregunta": question_id}, entries, channel, labels=labels)
    return render(request, "portal/mensajes.html", {
        "entries": entries, "total": len(channel), "disputes": from_channel(channel),
        "updates": request.path, "batch": True, **extra,
    })


@require_safe
def project(request, project_id):
    project = get_object_or_404(Project.objects.select_related("root", "classification__topic"), pk=project_id)
    try:
        context = navigation(project, request.GET)
    except ValueError as error:
        raise Http404 from error
    live = not context["history"]
    channel = public_channel(project_id, context["selected"]["event_id"], until=context["cut"])
    # Preparar los saltos entre preguntas antes de añadir el par de propuestas de la actual.
    context["question_query"] = context["query"]
    if context["view"] == "red":
        _network_context(project_id, context, channel, request.GET)
    context["time_query"] = context["position_query"] if context["view"] == "red" else context["query"]
    # Si no hay coincidencias, H04 ofrece una salida a las ramas que quedaron fuera del filtro.
    destination = context["question_query"]
    context["forecast_query"] = destination if context["total_matches"] else without_filters(destination)
    labels = _mark_authors(context, channel)
    link_evidence(project_id, context["selected"]["event_id"], context["round"], channel)
    pair = _compare_round(context, request.GET)
    if context.get("network"):
        _network_pages(context)
    share = request.path
    if request.GET:
        share += "?" + urlencode(context["time_query"])
    _messages(project_id, dict(context["query"], **pair), channel, channel, labels=labels,
              network=context.get("network"), network_query=context.get("agent_query"))
    selected = context["selected"]
    if (live and selected["event_id"] == project.root_id
            and request.user.is_active and request.user.is_superuser):
        context["research_start"] = project_start(project, request.user)
    _link_objections(channel, selected["objection_links"])
    _debate_navigation(context, channel)
    # Los saltos dentro de la pregunta conservan el regreso privado.
    # La URL para compartir ya se calculó sin el identificador de sesión del panel.
    actividad.panel_return(request, project, context)
    for call in context["calls"]:
        call.form = form_for(call.data)
        same_question = call.event_id == selected["event_id"]
        call.question_query = context["position_query"] if same_question else context["question_query"]
    response = render(request, "portal/proyecto.html", {
        **context, "project": project, "topic": project_topic(project),
        "reading_url": request.build_absolute_uri(share),
        "initial_criteria": INITIAL_CRITERIA,
        "findings": hallazgos.library(project_id, event_id=context["selected"]["event_id"],
                                      until=context["cut"]),
        # Al retroceder al origen solo viajan los filtros de lectura del árbol.
        "finding_filters": urlencode({k: v for k, v in context["question_query"].items()
                                      if k in request.GET and k in (
                                          "vista", "estado", "ayuda", "buscar", "orden", "zoom", "historial")}),
        "channel": channel, "disputes": from_channel(channel),
        "updates": reverse("channel_updates", args=[project_id, selected["question_id"],
                                                   selected["version"]]) if live else None,
        "paused": live and is_paused(project.pk),
        "sources": PublicSource.objects.select_related("event").filter(
            event__project_id=project_id).order_by("-received_at") if live else [],
    })
    if "research_start" in context:
        add_never_cache_headers(response)
    return response


_CALENDAR_OBSERVATION = ("El calendario A tenía cuatro horas libres en bloques separados de una hora. "
                         "Por eso no se pudo reservar un turno de tres horas seguidas.")
_CALENDAR_OUTCOME = "A no admite el bloque. En B cabe si el horario sirve."


def _needs_rejection_counts(plan, observed_period):
    """El ejemplo de los calendarios ilustra un rechazo, pero no su frecuencia."""
    hypothesis = dict(claim_id="P31-turnos", version="V1", assumption_id="continuidad")
    return (
        plan["stage"] == "exploratory" and plan["period"] == observed_period
        and misma_hipotesis(plan["claim"], hypothesis)
        and plan["prediction"] == "Habrá más rechazos por fragmentación que por horas totales insuficientes."
        and any(test["outcome"] == _CALENDAR_OUTCOME for test in plan["tests"])
    )


def _calendar_note(project_id, item, test):
    """La aclaración aprobada cita dos registros de la muestra. Los números se repiten entre proyectos."""
    if ((item["question"], item["version"], item["origin"], test["sequence"]) != ("P31", 1, 43, 49)
            or item["observed"] != _CALENDAR_OBSERVATION or test["outcome"] != _CALENDAR_OUTCOME
            or test["reserved"]):
        return False
    channel = public_channel(project_id, item["event_id"], until=item["origin"])
    return any(entry["sequence"] == item["origin"] and entry["kind"] == "contribution"
               and entry["source_id"] == item["source_id"]
               and entry["body"] == "A tiene cuatro franjas de una hora y B un intervalo de cuatro horas."
               for entry in channel)


def _finding_title(observed):
    """El enlace de seguimiento y la ficha comparten el mismo título editorial o la observación."""
    if observed == _CALENDAR_OBSERVATION:
        return gettext("Cuatro horas libres en bloques separados impidieron reservar tres seguidas")
    return pgettext("hallazgo", observed)


@require_safe
def findings(request, project_id, finding_id=None):
    project = get_object_or_404(Project.objects.select_related("root"), pk=project_id)
    try:
        cut, dates, _, history = public_cut(project, request.GET)
    except ValueError as error:
        raise Http404 from error
    # El selector de idioma debe volver al mismo corte público de la ficha o biblioteca.
    context = dict(project=project, cut=cut, cut_date=dates[cut], history=history,
                   query={"corte": cut} if history else {})
    if finding_id is None:
        if not history:
            context["consulted"] = datetime.now(UTC)
        _localize_root(project, cut)
        context["findings"] = hallazgos.library(project_id, until=cut)
        return render(request, "portal/biblioteca.html", context)
    item = hallazgos.card(project_id, finding_id, until=cut)
    if not item:
        raise Http404
    from servidor.conocimiento.publicacion import revision
    context["reuse"] = revision(project, finding_id=finding_id, until=cut if history else None)
    # Comparar y recortar texto antes de que la plantilla lo escape para HTML.
    context["expected"] = pgettext("hallazgo", item["expected"])
    context["observation"] = pgettext("hallazgo", item["observed"])
    context["headline"] = _finding_title(item["observed"])
    for plan in item["predictions"]:
        plan["needs_counts"] = _needs_rejection_counts(plan, item["period"])
        for test in plan["tests"]:
            test["calendar_note"] = _calendar_note(project_id, item, test)
            test["translated_outcome"] = pgettext("hallazgo", test["outcome"])
            test["translated_exclusions"] = pgettext("hallazgo", test["exclusions"])
    context["item"] = item
    return render(request, "portal/hallazgo.html", context)


def _question_window(question, *, channel=False):
    """Destino público y último registro de la versión antes de una fusión o reformulación."""
    from servidor.investigacion.acciones import timeline

    params = {"pregunta": question.question_id}
    rows = timeline(question.project_id, event_id=question.pk)
    end = rows.filter(kind__in=("tree.merge", "tree.revision")).values_list("sequence", flat=True).first()
    if end is None:
        return params, None
    if channel:
        last = rows.filter(
            sequence__lt=end, kind__in=("round.reveal", "round.comment", "trial.review", "trial.correction",
                                       *PUBLICATIONS, *DEBATE_RECORDS, *hallazgos.FINDINGS),
        ).values_list("sequence", flat=True).last()
        if last is not None:
            return dict(params, corte=last), end - 1
    # La secuencia previa puede ser privada o pertenecer a la apertura de la nueva ronda.
    project = get_object_or_404(Project, pk=question.project_id)
    _, dates, _, _ = public_cut(project, {})
    # Una publicación posterior de una hermana no fecha esta versión.
    # Si no tuvo actividad pública propia, conservar el corte del árbol.
    own = rows.filter(sequence__lt=end).order_by("-sequence").values_list("sequence", flat=True)
    last = next((number for number in own if number in dates), None)
    if last is None:
        last = max(number for number in dates if number < end)
    return dict(params, corte=last), end - 1


def _return_to_question(question):
    params, _ = _question_window(question)
    return params


def _delivery_context(receipt, deliveries):
    """Usar la misma referencia que Red para distinguir los alias de ambos lados."""
    from servidor.agentes.relevo import public_handoffs
    from servidor.investigacion.red import participant_labels

    items = [item for delivery in deliveries for item in (*delivery["previous"], delivery)]
    names = {item["tracking_url"]: (item["author"]["agent_id"], item["author"]["alias"])
             for item in [receipt, *items]}
    labels = participant_labels(names)
    if not receipt.get("label") or labels[receipt["tracking_url"]] != receipt["author"]["alias"]:
        receipt["label"] = labels[receipt["tracking_url"]]
    for item in items:
        item["mark"] = agent_mark(item["author"]["agent_id"])
        item["label"] = labels[item["tracking_url"]]
    for delivery in deliveries:
        delivery["instant"] = datetime.fromisoformat(delivery["received_at"])
    return list(public_handoffs(deliveries))


def _tracking_entries(question, entries, params, selection):
    """El comprobante solo lista intervenciones propias. Los originales pertenecen al canal completo."""
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.red import reviews_by_post

    project_id, cut = question.project_id, params.get("corte")
    originals = public_channel(project_id, question.pk, until=cut)
    debate = public_round(project_id, question.pk, until=cut, with_milestones=True)
    comparison, pair = _proposal_selection(debate, selection)
    query = dict(params, **pair)
    labels = conversation_labels(originals, debate)
    _debate_labels(debate, entries, labels)
    _messages(project_id, query, entries, originals, labels=labels)
    objections = [item for item in entries if "objection_status" in item]
    if objections:
        link_evidence(project_id, question.pk, debate, objections)
        summary = debate_summary(debate, originals) if comparison else None
        if summary:
            summarized = {item["sequence"] for _, group in summary["groups"] for item in group}
            back = reverse("project", args=[project_id], query=query, fragment="sintesis-debate")
            for item in objections:
                if item["sequence"] in summarized:
                    item["summary_url"] = back
        rows = timeline(project_id, event_id=question.pk, until=cut)
        if rows.filter(kind="help.request", data__public=True, data__objection_sequence__isnull=False).exists():
            cases = ayuda.requests(project_id, until=cut)
            links = ayuda.objection_links(cases).get(question.pk, {})
            _link_objections(objections, links, project_id=project_id, query=query)
    decisions = reviews_by_post(project_id, question.pk, originals, cut, debate=debate)
    for entry in entries:
        entry["reviews"] = decisions.get(entry["sequence"], [])
        for review in entry["reviews"]:
            destination = dict(query, vista="red", corte=review["sequence"])
            review["url"] = reverse("project", args=[project_id], query=destination, fragment=review["anchor"])
            if review["open"]:
                review["open_label"] = pgettext("dictamen", review["open"])
    return pair
