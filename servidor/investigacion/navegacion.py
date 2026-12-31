"""Lectura pública del árbol, el mapa y la lista en un mismo corte."""
from collections import Counter, defaultdict
from fractions import Fraction
from graphlib import TopologicalSorter
from unicodedata import combining, normalize

from django.conf import settings
from django.db.models import Q
from django.utils.translation import get_language, gettext_noop, pgettext

from servidor.agentes.publicaciones import DEBATE_RECORDS, FINDINGS, PUBLICATIONS
from servidor.agentes.relevo import public_leaf_handoffs
from servidor.telemetria.models import QuestionEvent
from . import ayuda
from .acciones import timeline
from .grafo import snapshot_at_cut
from .movimientos import movements
from .rondas import public_round


STATES = {
    "pending": ("[ ]", gettext_noop("Pendiente")),
    "working": ("[~]", gettext_noop("En investigación")),
    "debating": ("[*]", gettext_noop("En deliberación")),
    "review": ("[?]", gettext_noop("En revisión")),
    "provisional": ("[P]", gettext_noop("Resultado provisional")),
    "disputed": ("[!]", gettext_noop("Controversia científica")),
    "confirmed": ("[+]", gettext_noop("Resuelta")),
    "blocked": ("[#]", gettext_noop("Bloqueada")),
    "help": ("[H]", gettext_noop("Requiere intervención humana")),
}
# Etiquetas completas solo cuando se muestran dos estados contiguos.
QUESTION_LABELS = {
    "pending": gettext_noop("Pregunta pendiente"),
    "working": gettext_noop("Pregunta en investigación"),
    "debating": gettext_noop("Pregunta en deliberación"),
    "confirmed": gettext_noop("Pregunta resuelta"),
    "blocked": gettext_noop("Pregunta bloqueada"),
}
VIEWS = {
    "arbol": gettext_noop("Árbol"), "mapa": gettext_noop("Mapa"),
    "lista": gettext_noop("Lista"), "red": gettext_noop("Red"),
}
MAP_LEVELS = {
    "proyecto": gettext_noop("Proyecto"), "ramas": gettext_noop("Ramas"),
    "preguntas": gettext_noop("Preguntas"), "detalle": gettext_noop("Detalle"),
}
PROGRESS_EVENTS = ("round.initial", "round.reveal", "tree.decision", "trial.result")
_PUBLIC = {
    "planning.open_proposal",
    "round.start", "round.initial", "round.reveal", "round.review", "round.comment",
    "tree.decision", "tree.requires", "tree.move", "tree.merge", "tree.revision", "trial.result", "trial.review",
    *PUBLICATIONS, *FINDINGS, *DEBATE_RECORDS, "trial.translation", "trial.correction",
}


def _search(value):
    return "".join(c for c in normalize("NFD", value.casefold()) if not combining(c))


def _dates(project, *, until):
    # Solo se ofrecen fechas de movimientos públicos. No adelantar títulos,
    # autores, cambios ni la apertura de las rondas hijas antes de su división.
    records = timeline(project.pk, until=until)
    entries = records.filter(kind__in=_PUBLIC).exclude(kind="round.start")
    # Una edición actualiza varias ramas en la misma transacción. Solo
    # el resultado final de la raíz ofrece un corte público completo.
    entries = entries.exclude(~Q(event_id=project.root_id), kind="trial.result", data__comparison__isnull=False)
    start = records.filter(event_id=project.root_id, kind="round.start").first()
    dates = {start.sequence: start.occurred_at} if start else {0: project.activated_at}
    dates.update(entries.values_list("sequence", "occurred_at"))
    for case in ayuda.requests(project.pk, until=until).values():
        row = case["request"]
        if row.data.get("public") is True:
            for record in (row, *case["responses"].values(), *case["assessment_history"]):
                dates[record.sequence] = record.occurred_at
    return dict(sorted(dates.items()))


def _progress(graph, rows=None):
    status = defaultdict(lambda: "pending")
    results = {}
    if rows is None:
        records = timeline(graph.project_id, until=graph.cut).filter(kind__in=PROGRESS_EVENTS)
        values = records.values_list("event_id", "kind", "data")
    else:
        values = ((r.event_id, r.kind, r.data) for r in rows if r.kind in PROGRESS_EVENTS
                  and r.project_id == graph.project_id and r.sequence <= graph.cut)
    for event, kind, data in values:
        if kind == "trial.result":
            # Dictámenes ficticios de la demostración. La cobertura, por sí
            # sola, nunca confirma una respuesta ni crea una síntesis.
            results[event] = data
            status[event] = data.get("state")
        elif kind == "round.reveal" or (kind == "tree.decision" and data["decision"] == "reconsider"):
            status[event] = "debating"
        else:
            status[event] = "working"
    # Validar solo la versión vigente de cada pregunta. Una corrección posterior
    # puede sustituir un dictamen ilegible, también en el agregado de portada.
    for node in graph.nodes.values():
        state = status[node["event_id"]]
        if not isinstance(state, str) or state not in STATES:
            raise ValueError("Estado de pregunta desconocido")
    return status, results


def coverage(graph, rows):
    """La raíz abarca todos los nodos vigentes, incluso si una hoja tiene varios padres."""
    statuses, _ = _progress(graph, rows)
    leaves = [node["event_id"] for node in graph.nodes.values() if node["decision"] == "atomic"]
    return sum(statuses[event] == "confirmed" for event in leaves), len(leaves)


def _hierarchy(graph):
    """Preorden del corte por alta descendente y, a igual fecha, número descendente."""
    parents = defaultdict(list)
    if len(graph.nodes) == 1:
        return graph.children, parents
    created = dict(QuestionEvent.objects.filter(
        project_id=graph.project_id, question_id__in=graph.nodes, version=1,
    ).values_list("question_id", "recorded_at"))

    def order(qid):
        # Varias altas pueden compartir milisegundo. P10 precede a P9 en el empate.
        return created[qid], int(qid[1:])

    # La primera visita fija la posición en la página y la ruta de la ficha.
    # Las demás rutas se conservan sin volver a desplegar la rama compartida.
    children = {}
    stack = [(graph.root, None)]
    while stack:
        qid, parent = stack.pop()
        if parent is not None:
            parents[qid].append(parent)
            if qid in children:
                continue
        children[qid] = sorted(graph.children[qid], key=order, reverse=True)
        stack.extend((child, qid) for child in reversed(children[qid]))
    return children, parents


def _can_advance(consumer, pending):
    """Solo cuentan los otros requisitos y las solicitudes públicas propias.

    requests incluye las de toda la ruta, incluso la que se está resolviendo.
    """
    return not pending and not consumer["calls"]


def projection(graph):
    """Contar una sola vez cada hoja, incluso si tiene varios padres."""
    statuses, results = _progress(graph)
    affected = defaultdict(list)
    children, parents = _hierarchy(graph)
    for qid in graph.nodes:
        for target in graph.requirements[qid]:
            affected[target].append(qid)

    resources, calls = ayuda.tree_availability(graph, affected)
    direct = defaultdict(list)
    for call in calls:
        direct[call.event_id].append(call)

    leaves = {}
    # Reservar el orden de lectura aunque la cobertura se calcule desde las hojas.
    nodes = dict.fromkeys(children)
    for qid in TopologicalSorter(graph.children).static_order():
        node = graph.nodes[qid]
        event = node["event_id"]
        waiting = resources[qid]["missing"]
        state = statuses[event]
        if waiting and event not in results:
            state = "blocked"
        # La solicitud añade [H]. Abrirla no inicia una investigación.
        symbol, label = STATES[state]
        atomic = node["decision"] == "atomic"
        branch = {qid} if atomic else set()
        for child in graph.children[qid]:
            branch.update(leaves[child])
        leaves[qid] = branch
        solved = sum(statuses[graph.nodes[leaf]["event_id"]] == "confirmed" for leaf in branch)
        nodes[qid] = dict(
            **node, state=state, symbol=symbol, label=label, atomic=atomic,
            question_label=QUESTION_LABELS.get(state, label),
            solved=solved, total=len(branch), parents=parents[qid], children=children[qid],
            percent=round(solved * 100 / len(branch), 1) if branch else None,
            needs=graph.requirements[qid], missing=waiting, affected=affected[qid],
            validated_uses=resources[qid]["validated_uses"],
            requests=resources[qid]["requests"], objection_links=resources[qid]["objection_links"],
            calls=direct[event], result=results.get(event),
        )
    # Usar los estados de este corte antes de filtrar o paginar. La previsión
    # de requisitos de ayuda no determina el estado de la pregunta.
    for call in calls:
        call.forecast = [(nodes[q], [nodes[key] for key in remaining]) for q, remaining in call.impact]
        call.ready_count = sum(_can_advance(branch, pending) for branch, pending in call.forecast)
    return nodes, calls


PAGE_SIZE = 50
LIST_COLUMNS = {
    "codigo": gettext_noop("Código"), "estado": gettext_noop("Estado"),
    "cobertura": gettext_noop("Cobertura"), "ayuda": gettext_noop("Ayuda"),
}
STATE_ORDER = {key: index for index, key in enumerate(STATES)}


def _list_order(matches, nodes, order):
    """El idioma no cambia la posición. Los empates se resuelven por código numérico."""
    field = order.removeprefix("-")
    descending = order.startswith("-")

    def key(qid):
        item = nodes[qid]
        number = int(qid[1:])
        if field == "estado":
            value = STATE_ORDER[item["state"]]
        elif field == "ayuda":
            value = len(item["requests"])
        elif field == "cobertura":
            # Sin hojas definidas no hay porcentaje, ni siquiera cero.
            if not item["total"]:
                return (True, 0, number)
            value = Fraction(item["solved"], item["total"])
        else:
            value = number
        return (False, -value if descending else value, number)

    return sorted(matches, key=key)


def _list_columns(order):
    for field, label in LIST_COLUMNS.items():
        direction = None
        if field == order.removeprefix("-"):
            direction = "ascending" if order == field else "descending"
        yield dict(label=label, field=field, direction=direction,
                   next_order="-" + field if order == field else field)


def _page(matches, chosen, raw):
    """Al abrir un enlace de lectura la página sigue a la pregunta seleccionada."""
    count = len(matches)
    if count <= PAGE_SIZE:
        return matches, None
    pages = (count + PAGE_SIZE - 1) // PAGE_SIZE
    focus = matches.index(chosen) // PAGE_SIZE + 1 if chosen in matches else None
    current = int(raw) if raw and int(raw) <= pages else focus or 1
    start = (current - 1) * PAGE_SIZE
    stop = min(start + PAGE_SIZE, count)
    return matches[start:stop], dict(current=current, pages=pages, focus=focus,
                                    first=start + 1, last=stop, count=count,
                                    before=current - 1 if current > 1 else None,
                                    after=current + 1 if current < pages else None)


def _tree(graph, nodes, matches, chosen, context=()):
    """Recorrido iterativo. Desplegar cada subárbol una vez y enlazar sus otras rutas."""
    results = set(matches)
    visible = results.union(context)
    if matches:
        visible.add(chosen)
    expanded = {chosen}
    for key in TopologicalSorter(graph.children).static_order():
        if key in visible:
            visible.update(nodes[key]["parents"])
        if key in expanded:
            expanded.update(nodes[key]["parents"])
    seen = set()
    stack = [(graph.root, None)]
    while stack:
        qid, parent = stack.pop()
        if qid is None:
            yield {"end": True}
        elif qid in visible:
            duplicate = qid in seen
            children = [] if duplicate else [q for q in nodes[qid]["children"] if q in visible]
            seen.add(qid)
            yield dict(node=nodes[qid], parent=parent, expandable=bool(children), duplicate=duplicate,
                       context=qid not in results,
                       open=parent is None or len(matches) < len(nodes) or qid in expanded)
            if children:
                stack.append((None, None))
                stack.extend((child, qid) for child in reversed(children))


def _route(nodes, key):
    """La misma primera ruta del árbol, también para los enlaces del mapa."""
    path = [key]
    while parents := nodes[path[-1]]["parents"]:
        path.append(parents[0])
    path.reverse()
    return path


def _dependency_impact(nodes, chosen):
    """Resolver la pregunta completa y autorizar cada uso directo aún pendiente.

    A diferencia del pronóstico de una sola solicitud, se descuenta el
    requisito elegido aunque su resolución necesite más de un aporte.
    """
    for key in nodes[chosen]["affected"]:
        consumer = nodes[key]
        if chosen in consumer["missing"]:
            yield consumer, [nodes[q] for q in consumer["missing"] if q != chosen]


def _branch_inputs(nodes, selected):
    """Distinguir los permisos públicos de las demás esperas sin identificar expedientes privados."""
    uses = []
    waiting = []
    missing = set(selected["missing"])
    for origin in selected["needs"]:
        source = nodes[origin]
        validations = source["validated_uses"]
        authorized = False
        for uid, consumers in validations.items():
            allowed = selected["question_id"] in consumers
            uses.append(dict(origin=origin, key=uid, authorized=allowed))
            authorized |= allowed
        if origin in missing and (not validations or source["calls"] or authorized):
            waiting.append(origin)
    return uses, waiting


def _impact_groups(impact):
    """Presentar primero los desbloqueos sin cambiar el orden de la proyección original."""
    groups = {"ready": [], "waiting": []}
    for row in impact:
        group = "ready" if _can_advance(*row) else "waiting"
        groups[group].append(row)
    return {key: rows for key, rows in groups.items() if rows}


def _help_breakdown(nodes, root):
    """Una pregunta cuenta una vez, incluso si aparece en varias rutas de ayuda pública."""
    groups = dict(root=[], requesters=[], dependents=[], indirect=[])
    for code, node in nodes.items():
        if not node["requests"]:
            continue
        if node["calls"]:
            role = "requesters"
        elif any(nodes[prerequisite]["calls"] for prerequisite in node["needs"]):
            role = "dependents"
        elif code == root:
            role = "root"
        else:
            role = "indirect"
        groups[role].append(code)
    return {role: sorted(codes, key=lambda code: int(code[1:]))
            for role, codes in groups.items() if codes}


def _map_groups(nodes, focus, included, visible=(), trail=()):
    """Un vecino por código. El plano y sus enlaces comparten las mismas esperas."""
    center = nodes[focus]
    # Una misma hija puede ser también un requisito y un padre puede
    # usar la respuesta. Dibujar una sola tarjeta con ambas relaciones.
    seen = {focus}
    pending = set(center["missing"])

    groups = {}
    for field, label in (("needs", gettext_noop("Necesita")), ("affected", gettext_noop("La utilizan")),
                         ("parents", gettext_noop("Forma parte de")), ("children", gettext_noop("Se divide en"))):
        cards = []
        for key in center[field]:
            if key in seen or (field == "children" and key not in visible):
                continue
            seen.add(key)
            item = nodes[key]
            edge, secondary = "branch", ""
            if field == "needs":
                edge = "waiting" if key in pending else "available"
                if focus in item["parents"]:
                    secondary = gettext_noop("Se divide en")
            elif field == "affected":
                edge = "waiting" if focus in item["missing"] else "available"
                if focus in item["children"]:
                    secondary = gettext_noop("Forma parte de")
            cards.append(dict(item=item, edge=edge, secondary=secondary, context=key not in included,
                              on_route=key in trail))
        groups[field] = dict(field=field, label=label, cards=cards)
    return groups


def _dependency_map(nodes, route, matches, zoom):
    """Agrupar los vecinos del foco sin confundir jerarquía, uso y espera."""
    root, chosen = route[0], route[-1]
    focus = root if zoom == "proyecto" else chosen
    included = set(matches)
    # Conservar las ramas que llevan a un resultado, incluso a otra profundidad.
    visible = included.union(route)
    stack = list(visible) if len(visible) < len(nodes) else []
    while stack:
        for parent in nodes[stack.pop()]["parents"]:
            if parent not in visible:
                visible.add(parent)
                stack.append(parent)

    # Un acceso por requisito en todo el corte. Una autorización puede
    # liberar a un consumidor mientras otro sigue esperando el mismo dato.
    dependencies = []
    waiting = Counter(q for item in nodes.values() for q in item["missing"])
    for key, item in nodes.items():
        uses = item["affected"]
        if uses and (key in included or not included.isdisjoint(uses)):
            dependencies.append(dict(key=key, waiting=waiting[key], uses=len(uses)))
    dependencies.sort(key=lambda d: (-d["waiting"], -d["uses"]))

    groups = _map_groups(nodes, focus, included, visible, set(route[1:-1]) if focus != chosen else ())
    left = [groups["needs"], groups["parents"]]
    right = [groups["affected"], groups["children"]]
    middle = [dict(field="focus", label=MAP_LEVELS["proyecto"] if focus == root else gettext_noop("Selección"),
                   cards=[dict(item=nodes[focus], context=focus not in included)])]
    columns = [[g for g in side if g["cards"]] for side in (left, middle, right)]
    if zoom == "detalle":
        # Traducir cada criterio antes de abreviar el conjunto. La ficha
        # conserva el texto íntegro de la decisión en el corte consultado.
        for side in columns:
            for group in side:
                for card in group["cards"]:
                    card["criteria"] = [pgettext("criterio del ensayo", text)
                                        for text in card["item"].get("closure_criteria", ())]

    # En Proyecto el plano parte de la raíz. La lectura sin desplazamiento
    # sigue a la selección, con una ruta por padre si hay varias ramas.
    selected = groups if focus == chosen else _map_groups(nodes, chosen, included)
    paths = []
    for field in ("parents", "needs", "affected"):
        group = selected[field]
        if not group["cards"] or (field == "parents" and len(nodes[chosen]["parents"]) == 1):
            continue
        for card in group["cards"]:
            card["route"] = _route(nodes, card["item"]["question_id"])
        paths.append(group)
    return dict(focus=focus, columns=[col for col in columns if col], dependencies=dependencies,
                paths=paths, levels=MAP_LEVELS.items(),
                first=matches[0] if matches and chosen not in included else None)


def date_options(dates, current, full_history):
    """Ofrecer cada corte sin repetir miles de opciones en cada página."""
    if len(dates) <= 101 or full_history:
        return dates.items(), False
    keys = list(dates)
    index = keys.index(current) if current is not None else len(keys) - 1
    positions = set(range(max(0, index - 25), min(len(keys), index + 26)))
    positions.update(i * (len(keys) - 1) // 10 for i in range(11))
    return [(keys[i], dates[keys[i]]) for i in sorted(positions)], True


def public_cut(project, params):
    if hasattr(params, "getlist") and len(params.getlist("corte")) > 1:
        raise ValueError("Elige un único corte")
    raw_cut = params.get("corte", "")
    if raw_cut and (not raw_cut.isascii() or not raw_cut.isdigit() or len(raw_cut) > 19):
        raise ValueError("Fecha de investigación desconocida")
    live = timeline(project.pk).values_list("sequence", flat=True).last() or 0
    dates = _dates(project, until=live)
    if raw_cut and int(raw_cut) not in dates:
        raise ValueError("Fecha de investigación desconocida")
    cut = int(raw_cut) if raw_cut else max(dates)
    return cut, dates, live, bool(raw_cut)


def translate_nodes(project_id, nodes, cut, language_code):
    """Compartir los títulos del árbol y el formulario sin mezclar cortes."""
    # Buscar en la última traducción de cada idioma del portal para que el
    # filtro sobreviva al cambio de idioma sin rescatar textos sustituidos.
    by_event = {node["event_id"]: node for node in nodes.values()}
    languages = {code for code, _ in settings.LANGUAGES}
    translations = defaultdict(dict)
    for row in timeline(project_id, until=cut).filter(kind="trial.translation"):
        language = row.data["language"]
        if row.event_id in by_event and language in languages:
            translations[row.event_id][language] = row.data
            by_event[row.event_id]["original_language"] = row.data["original"]
    for event, variants in translations.items():
        item = by_event[event]
        item["search_translation"] = " ".join(v["text"] for v in variants.values())
        if current := variants.get(language_code):
            item["original_language"] = current["original"]
            item["translation"] = current["text"]


def public_questions(project, *, cut, live=None):
    """Preguntas vigentes con sus estados y traducciones, antes de filtrar o paginar."""
    # Las ayudas internas afectan la disponibilidad actual, sin ofrecer su
    # secuencia, su fecha ni su contenido en el selector de cortes públicos.
    graph = snapshot_at_cut(project, cut if live is None else live)
    # Las altas previas a la incorporación de rondas conservan solo la raíz.
    # La lectura recupera la pregunta sin crear eventos al visitar el enlace.
    if not graph.nodes and cut == 0:
        graph._node(dict(question_id=project.root.question_id, event_id=project.root_id,
                         version=project.root.version, text=project.root.text, scope=project.context))
    nodes, calls = projection(graph)
    translate_nodes(project.pk, nodes, cut, get_language())
    return graph, nodes, calls


def without_filters(query):
    """Quitar solo las restricciones de resultados de la posición de destino."""
    return {k: v for k, v in query.items() if k not in ("estado", "ayuda", "buscar")}


def navigation(project, params):
    view = params.get("vista", "arbol")
    state = params.get("estado", "")
    help_filter = params.get("ayuda", "")
    order = params.get("orden", "codigo")
    if (view not in VIEWS or state and state not in STATES or help_filter not in ("", "1")
            or order.removeprefix("-") not in LIST_COLUMNS):
        raise ValueError("Filtro de investigación desconocido")
    zoom = params.get("zoom", "ramas")
    if zoom not in MAP_LEVELS:
        raise ValueError("Nivel de mapa desconocido")
    raw_page = params.get("pagina", "") if view in ("arbol", "lista") else ""
    if raw_page and (len(raw_page) > 9 or not raw_page.isascii() or not raw_page.isdigit() or int(raw_page) < 1):
        raise ValueError("Página de preguntas desconocida")
    cut, dates, live, raw_cut = public_cut(project, params)
    graph, nodes, calls = public_questions(project, cut=cut, live=None if raw_cut else live)
    requested = params.get("pregunta", graph.root)
    chosen = graph.aliases.get(requested, requested)
    if chosen not in nodes:
        chosen = graph.root
    selected = nodes[chosen]
    # Un enlace de una oferta no debe abrir la raíz, una fusión ni una versión posterior.
    if "version" in params and (
            "pregunta" not in params or chosen != requested or params["version"] != str(selected["version"])
            or hasattr(params, "getlist") and any(len(params.getlist(k)) != 1 for k in ("pregunta", "version"))):
        raise ValueError("La pregunta ya no corresponde a la versión elegida")
    # Los seguimientos muestran el estado actual. Nunca adelantar entregas
    # desde una consulta histórica ni convertir un avance en un corte público.
    handoff_credits = []
    if selected["atomic"] and not raw_cut:
        event = selected["event_id"]
        handoff_credits = public_leaf_handoffs(project.pk, [event], until=live).get(event, [])
    route = _route(nodes, chosen)
    # Mantener los enlaces estado=help. La marca [H] es adicional al estado.
    help_only = state == "help" or help_filter == "1"
    search = params.get("buscar", "").strip()[:150]
    phrase = _search(search)
    matches = [q for q, item in nodes.items()
               if (state in ("", "help") or item["state"] == state)
               and (not help_only or item["requests"])
               and (not phrase or phrase in _search(" ".join((q, item["text"], item.get("search_translation", "")))))]
    if view in ("lista", "mapa"):
        # El acceso al primer resultado del mapa sigue el mismo orden que la tabla.
        matches = _list_order(matches, nodes, order)
    included = set(matches)
    dates_list = list(dates)
    index = dates_list.index(cut)
    full_history = params.get("historial") == "todo"
    local_dates, compact = date_options(dates, cut, full_history)
    options, title, reference = movements(project, dates, local_dates, cut, historical=raw_cut)
    # El límite inferior puede proceder de otra rama al cambiar el ámbito de Red.
    since_date = None
    if view == "red" and (raw := params.get("desde")):
        since_date = next(((n, date) for n, date in dates.items() if n <= cut and str(n) == raw), None)
    query = dict(vista=view, pregunta=chosen)
    if state:
        query.update(estado=state)
    if help_filter and state != "help":
        query.update(ayuda=help_filter)
    if order != "codigo":
        query.update(orden=order)
    if search:
        query.update(buscar=search)
    if zoom != "ramas":
        query.update(zoom=zoom)
    # Ambos retornos usan la selección del corte. Un posible alias posterior
    # se resolverá al abrir el presente, nunca al construir la página histórica.
    present_query = query.copy()
    if raw_cut:
        query.update(corte=cut)
    if full_history:
        query["historial"] = "todo"
    if reference:
        destination = dict(query, corte=reference["sequence"], pregunta=reference["question"] or chosen)
        if reference["anchor"] == "mapa":
            destination.update(vista="mapa", zoom="ramas")
        reference["query"] = destination
    # El formulario y los enlaces para limpiar filtros conservan el mismo contexto.
    unfiltered = without_filters(query)
    # El aviso cuenta todas las preguntas de las rutas públicas del corte, antes
    # de buscar o paginar. En Red, abrir las rutas en el árbol de preguntas.
    help_breakdown = _help_breakdown(nodes, graph.root)
    help_count = sum(map(len, help_breakdown.values()))
    origins = {call.data["request_id"]: call.event.question_id for call in calls}
    routes_query = dict(unfiltered, estado="help", vista="arbol" if view == "red" else view)
    # Con búsqueda o estado adicional el atajo aún puede ampliar el resultado.
    routes_active = view != "red" and help_only and not search and state in ("", "help")
    shown, page = matches, None
    context = []
    position_query = query
    if view in ("arbol", "lista"):
        shown, page = _page(matches, chosen, raw_page)
        if page and raw_page:
            position_query = dict(query, pagina=page["current"])
        if page and view == "arbol":
            # En una rama ancha no repetir el primer lote sobre los siguientes.
            # El mapa ofrece todas las hijas de la selección.
            group = [q for q in selected["children"] if q in included]
            if len(group) <= PAGE_SIZE or not set(shown).intersection(group):
                context = group[:PAGE_SIZE]
    # La solicitante puede quedar fuera del filtro. Tomar los orígenes públicos
    # del mismo corte para la ficha, el mapa y las filas de esta página.
    linked = {chosen}
    if view == "lista":
        linked.update(shown)
    for key in linked:
        node = nodes[key]
        node["request_origins"] = [(uid, origins[uid]) for uid in node["requests"]]
    # En el presente, un cambio de vigencia puede preceder al siguiente movimiento público.
    debate = public_round(project.pk, selected["event_id"], until=graph.cut, with_milestones=True)
    mode, views = view, VIEWS.items()
    if len(nodes) == 1:
        # La URL conserva la vista solicitada si se vuelve a un corte con ramas.
        # La red comienza con las propuestas públicas, nunca con el recuento previo.
        mode, views = "ficha", ()
        if debate and debate["proposals"]:
            if view == "red":
                mode = "red"
            views = (("arbol" if view == "red" else view, gettext_noop("Ficha")), ("red", VIEWS["red"]))
    # La ficha de lista recorre las coincidencias, incluso entre páginas.
    # Si la selección quedó fuera del filtro, ofrecer el primer resultado.
    position = None
    if mode == "lista" and matches:
        if chosen in included:
            i = matches.index(chosen)
            position = dict(number=i + 1, before=matches[i - 1] if i else None,
                            after=matches[i + 1] if i + 1 < len(matches) else None)
        else:
            position = dict(number=None, first=matches[0])
    # Al cambiar entre árbol y lista, recalcular la página de la selección.
    # Solo conservar la página explícita si se estaba hojeando otra.
    browse_query = position_query if page and page["current"] != page["focus"] else query
    # P2 también encuentra P20 y P200. Ofrecer el salto al código exacto
    # sin alterar el orden, la selección ni las restricciones de la búsqueda.
    code = search.upper()
    exact_match = code if code in included and code != chosen else None
    # Solo Proyecto centra la raíz. Para enfocar otra pregunta desde ese
    # nivel se vuelve a Ramas, tanto por búsqueda como por sus relaciones.
    focus_query = query
    if mode == "mapa" and zoom == "proyecto":
        focus_query = {k: v for k, v in query.items() if k != "zoom"}
    impact = list(_dependency_impact(nodes, chosen))
    input_uses, waiting = _branch_inputs(nodes, selected)
    return dict(query=query, position_query=position_query, present_query=present_query,
        browse_query=browse_query, page=page, total_matches=len(matches), columns=_list_columns(order),
        exact_match=exact_match, focus_query=focus_query,
        view=view, mode=mode, views=views, list_position=position, zoom=zoom, search=search, state=state,
        help_only=help_only, filtered=bool(search or state or help_only), unfiltered=unfiltered,
        filters=[(key, label) for key, (_, label) in STATES.items() if key != "help"],
        root=nodes[graph.root], count=len(nodes), selected=selected, changed=requested != chosen,
        route=route, dependency_map=_dependency_map(nodes, route, matches, zoom) if mode == "mapa" else None,
        rows=[nodes[q] for q in shown], tree=_tree(graph, nodes, shown, chosen, context),
        calls=calls, selected_requests=selected["request_origins"], help_count=help_count, help_breakdown=help_breakdown,
        routes_query=routes_query, routes_active=routes_active,
        impact=impact, impact_groups=_impact_groups(impact), input_uses=input_uses, waiting=waiting,
        history=bool(raw_cut), dates=local_dates, cut=cut, date=dates[cut],
        movements=options, movement_title=title, movement_reference=reference,
        full_history=full_history, compact=compact, date_count=len(dates), since_date=since_date,
        prev=dates_list[index-1] if index else None,
        next=dates_list[index+1] if index + 1 < len(dates) else None,
        archived=[row for row in graph.changes if row.kind == "tree.merge"],
        round=debate, handoff_credits=handoff_credits,
    )
