"""I21 de La Horda. Un tema, una hoja común y dos clases de interacción en el mismo corte."""
from pathlib import Path
import sys
from urllib.parse import urlencode, urlsplit

from django.test.html import parse_html

from pruebas.comunidades_case import check_bridge_access, check_position, exchange_sample, visit_network
from pruebas.graph_case import shared
from pruebas.idioma_selector import elements, language_destination, switch_language
from pruebas.navigation_case import check_quote_alert
from pruebas.paginacion_case import href, one, query, switch
from pruebas.portal_case import check, client, setup
from pruebas.round_case import sample_admin
from pruebas.salas import conversation
from pruebas.structure_case import child, debate
from pruebas.temas_case import check_filtered_cards, check_indicator, check_topics, project_card, topic_row


def shared_project():
    """P23 y P31 son padres y consumidores de la misma tarifa tras la fusión."""
    from servidor.administracion.proyectos import activate, assign_topic
    from servidor.investigacion.ayuda import request_help
    from servidor.investigacion.estructura import decide
    from servidor.investigacion.grafo import merge

    admin = sample_admin()
    title = "¿Cuánto cuesta reservar la sala?"
    project = activate(user=admin, question=title, context="Tarifas de ensayo")
    other = activate(user=admin, question=title, context="Horarios de ensayo")
    assign_topic(user=admin, projects=[project], code="salas", title="Salas de ensayo", title_en="Test rooms")
    assign_topic(user=admin, projects=[other], code="horarios", title="Horarios", title_en="Schedules")
    events = {"P1": project.root_id}

    def split(parent, children):
        event = events[parent]
        choice, *_ = debate(project, event, "Comparar presupuestos")
        decision = decide(project.pk, event, **choice,
                          children=[child(key, text, goal) for key, text, goal in children])
        events.update((item["question_id"], item["event_id"]) for item in decision.data["children"])

    split("P1", [("P23", "¿Cuánto cuesta un año?", "Estimar el coste anual"),
                 ("P31", "¿Qué alternativas hay?", "Comparar alternativas")])
    split("P23", [("P17", "¿Cuál es la tarifa por hora?", "Verificar la tarifa"),
                  ("P18", "¿Cuántas horas se reservan?", "Estimar el uso")])
    split("P31", [("P19", "¿Cuál es la tarifa horaria?", "Obtener la tarifa"),
                  ("P30", "¿Qué descuento hay?", "Verificar el descuento")])
    merge(project.pk, duplicate="P19", target="P17", actor_id="equipo", reason="Una sola tarifa")
    for key in ("P17", "P18", "P30"):
        event = events[key]
        choice, *_ = debate(project, event, "Cotejar la cifra")
        decide(project.pk, event, **dict(choice, reason="Basta un cotejo"),
               assessment=dict(bounded=True, independent_check=True, little_gain=True))
    shared(project)
    request_help(project.pk, events["P17"], actor_id="Vega", request_id="H04", category="datos",
                 public=True, attempts="El catálogo omite la unidad.", need="una cotización por hora.",
                 action="Cita la tarifa.", responsible="Sede")
    conversation(project)
    return project, other


def check_directory(guest, project, other, lang):
    path = f"/p/{project.pk}/"
    listing = visit_network(guest, "/", lang=lang)
    route = href(one(topic_row(listing, "salas"), "a", **{"class": "topic-card"}))
    filtered = visit_network(guest, "/", route, lang)
    check_topics(filtered, "salas", "horarios", active="salas")
    check_filtered_cards(filtered, listing, [project], lang)
    check.assertFalse(any(elements(filtered, id=f"project-{other.pk}")))
    check.assertEqual(query(language_destination(filtered)), {"tema": ["salas"]})
    card = project_card(filtered, project)
    need = "1 solicitud de ayuda humana" if lang == "es" else "1 request for human help"
    for block in (topic_row(filtered, "salas"), card):
        check_indicator(block, ("0", "3"), "0 %", need)
        one(block, "a", href=path + "?pregunta=P17#solicitud-H04")
    detail = visit_network(guest, "/", path + "?pregunta=P17#solicitud-H04", lang)
    back = one(one(detail, **{"class": "project-path"}), "a", href=route)
    returned = visit_network(guest, path, href(back), lang)
    check.assertEqual(project_card(returned, project), card)
    for view in ("mapa", "red"):
        shortcut = one(card, "a", href=path + f"?vista={view}#explorar")
        opened = visit_network(guest, "/", href(shortcut), lang)
        one(opened, id=view)
        one(opened, "a", href=route)
    return route


def check_questions(doc, expected, *, current=None):
    """Seguir los enlaces de datos sin confundirlos con «Filtrar rutas»."""
    card = one(doc, id="solicitud-H04")
    check.assertFalse(any(elements(card, "a", **{"class": "button"})))
    one(one(doc, id="ficha"), "a", href="#solicitud-H04")
    targets = {}
    for section in (card, one(doc, id="ficha")):
        for link in elements(section, "a"):
            address = href(link)
            if urlsplit(address).fragment == "ficha":
                question, = query(address)["pregunta"]
                params = current if current and question == "P17" else dict(expected, pregunta=[question])
                check.assertEqual(query(address), params, address)
                targets[question] = address
    check.assertEqual(set(targets), {"P1", "P17", "P23", "P30", "P31"})
    return targets


def check_map(visit, doc, expected, lang):
    check_quote_alert(doc, lang)
    targets = check_questions(doc, expected)
    diagram = one(doc, id="mapa")
    index = one(diagram, "nav", **{"class": "map-index"})
    shared_link, = (a for a in elements(index, "a") if "P17" in a)
    check.assertIn("Compartida · 2 de 2 en espera" if lang == "es" else "Shared · 2 of 2 waiting", shared_link)
    check.assertEqual(query(href(shared_link)), expected)
    paths = one(diagram, "details", **{"class": "map-paths"})
    check.assertEqual([a.children[0] for a in elements(paths, "a")], ["P1 / P23", "P1 / P31"])
    for code in ("P23", "P31"):
        link = one(diagram, "a", **{"data-key": code, "data-edge": "waiting"})
        branch = dict(expected, pregunta=[code])
        check.assertEqual(query(href(link)), branch)
        check.assertEqual(query(targets[code]), branch)
        parent = visit(href(link), branch)
        back = one(one(parent, id="mapa"), "a", **{"data-key": "P17", "data-edge": "waiting"})
        check.assertEqual(href(back), href(shared_link))
        visit(href(back), expected)
    # P30 sigue siendo accesible como contexto aunque no esté en las rutas de H04.
    visit(targets["P30"], dict(expected, pregunta=["P30"]))


def check_local(visit, doc, expected):
    """El par y el perfil de P17 son propios de esa red. El periodo sí se comparte con P23."""
    profile = next(href(a) for a in elements(one(doc, id="red"), "a") if "agente" in query(href(a)))
    current = dict(expected, agente=query(profile)["agente"])
    focused = visit(profile, current)
    branch = {key: value for key, value in expected.items() if key not in ("primera", "segunda")}
    targets = check_questions(focused, branch, current=current)
    visit(targets["P17"], current)
    visit(targets["P23"], dict(branch, pregunta=["P23"]))
    # Sin coincidencias, la previsión de ayuda ofrece la rama sin filtros
    # y sin arrastrar el agente ni la comparación de otra red.
    empty = dict(current, buscar=["ausente"])
    card = one(visit("?" + urlencode(empty, doseq=True), empty), id="solicitud-H04")
    jump, = (href(a) for a in elements(card, "a") if query(href(a)).get("pregunta") == ["P23"])
    unfiltered = {key: value for key, value in branch.items() if key not in ("ayuda", "buscar")}
    check.assertEqual(query(jump), dict(unfiltered, pregunta=["P23"]))
    visit(jump, dict(unfiltered, pregunta=["P23"]))


def check_network(visit, doc, expected, lang, numbers):
    check_quote_alert(doc, lang)
    check_bridge_access(doc)
    check_questions(doc, expected)
    panel = one(doc, "details", **{"class": "group-connections"})
    summary = "2 objeciones · 1 cita" if lang == "es" else "2 objections · 1 citation"
    check.assertIn(summary, one(panel, "strong"))
    check.assertIn(summary, one(one(doc, **{"class": "bridge-link"}), "title"))
    cards = [href(a) for a in elements(doc, "a", **{"class": "community"})]
    nodes = [href(a) for a in elements(doc, "a", **{"class": "group-node"})]
    check.assertCountEqual(nodes, cards)
    check.assertEqual(len(cards), 2)
    for address in cards:
        group = query(address)["grupo"]
        group_page = visit(address, dict(expected, grupo=group))
        one(group_page, id="red")
    contribution, first, second, review = numbers
    exchanges = elements(panel, "div", **{"class": "exchange inline"})
    for row, number, original in zip(exchanges, (first, second, review), (contribution, contribution, first), strict=True):
        address = href(one(row, "a", **{"class": "exchange-link"}))
        params = query(address)
        check.assertEqual(urlsplit(address).fragment, f"actividad-{number}")
        detail = visit(address, dict(expected, grupo=params["grupo"], vinculo=params["vinculo"]))
        targets = check_questions(detail, params)
        # El cambio de rama conserva el intercambio seleccionado en la red del proyecto.
        branch = visit(targets["P23"], dict(params, pregunta=["P23"]))
        one(branch, id=f"actividad-{number}")
        source = href(one(row, "a", **{"class": "exchange-original"}))
        check.assertEqual(urlsplit(source).fragment, f"publicacion-{original}")
        visit(source, dict(expected, pregunta=["P1"]))


def exercise():
    from servidor.agentes.canales import post
    from servidor.investigacion.acciones import timeline
    from pruebas.replica_case import join

    project, other = shared_project()
    params, contribution, first, second, review = exchange_sample(project)
    path = f"/p/{project.pk}/"
    common = dict(pregunta="P17", corte=str(review), ayuda="1", buscar="P", zoom="detalle", orden="-codigo")
    position = {key: [value] for key, value in common.items()}
    network = dict(position, vista=["red"], desde=[str(params["desde"])], alcance=["proyecto"])
    # Publicar primero el movimiento posterior. El corte de ensayo debe seguir siendo reproducible.
    session, _ = join(project.pk, project.root_id, "Vega")
    post(project.pk, project.root_id, session=session, kind="objection", request_id="R4",
         target_sequence=contribution, target_version=1, body="Objeción posterior al corte.")
    rows = timeline(project.pk)
    last = rows.last()
    left, right = rows.get(kind="round.reveal", event__question_id="P17").data["sequences"]
    for lang in ("es", "en"):
        guest = client()
        topic = check_directory(guest, project, other, lang)

        def visit(address, expected):
            doc = visit_network(guest, path, address, lang)
            check_position(doc, path, expected)
            one(one(doc, **{"class": "project-path"}), "a", href=topic)
            check.assertNotIn("Objeción posterior al corte.", str(doc))
            return doc

        overview = visit_network(guest, path, lang=lang, **(params | common))
        check_position(overview, path, network)
        mode = dict(position, vista=["mapa"])
        diagram = visit(switch(overview, "mapa"), mode)
        check_map(visit, diagram, mode, lang)
        red = visit(switch(diagram, "red"), dict(position, vista=["red"]))
        scope = one(red, **{"class": "inline network-scope scale"})
        whole, = (a for a in elements(scope, "a") if query(href(a)).get("alcance") == ["proyecto"])
        visit(href(whole), dict(position, vista=["red"], alcance=["proyecto"]))
        check_network(visit, overview, network, lang, (contribution, first, second, review))
        local = dict(common, vista="red", desde=params["desde"], primera=right, segunda=left)
        page = visit_network(guest, path, lang=lang, **local)
        expected = {key: [str(value)] for key, value in local.items()}
        check_position(page, path, expected)
        check_local(visit, page, expected)
        translated = parse_html(switch_language(guest, overview, "en" if lang == "es" else "es",
                                                fragment="vinculos-grupos"))
        check_position(translated, path, network)
        check_bridge_access(translated)
        check_questions(translated, network)
    check.assertEqual(rows.last(), last)
    print("1 tema activo · 1 hoja compartida · 2 objeciones y 1 cita · mismo corte · ES/EN")


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise()
