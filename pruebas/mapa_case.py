"""T014/T015/T016 · Recorrido del mapa público con cien preguntas en SQLite desechable."""
from pathlib import Path
import sys
from types import SimpleNamespace
from urllib.parse import parse_qs, urljoin, urlsplit
from uuid import uuid4

from django.test.html import parse_html
from django.utils.dates import MONTHS_3
from django.utils.translation import override

from pruebas.arbol_sintetico import build_map
from pruebas.idioma_case import check_resources, elements, language_destination, switch_language
from pruebas.navigation_case import (check_help_alert, check_help_breakdown, check_requesters,
                                     impact_groups, return_to_present)
from pruebas.portal_case import check, client, setup


def one(parent, **attrs):
    node, = elements(parent, **attrs)
    return node


def cards(doc):
    plane = one(doc, **{"class": "map-plane"})
    links = list(elements(plane, "a"))
    result = {dict(link.attributes)["data-key"]: link for link in links}
    check.assertEqual(len(result), len(links))
    return result


def href(link):
    return dict(link.attributes)["href"]


def query(url):
    return parse_qs(urlsplit(url).query)


def paths(doc):
    return one(doc, **{"class": "map-paths"})


def mode_link(doc, mode):
    modes = one(doc, **{"class": "modes"})
    link, = [href(a) for a in elements(modes, "a") if query(href(a))["vista"] == [mode]]
    return link


def check_depth(read, visit):
    """Una coincidencia a tres niveles de la raíz, con las mismas métricas y distinta presentación."""
    for locale, jump, context, position in (("es", "Ir a P98", "Contexto", "Resultado 1 de 1"),
                                            ("en", "Go to P98", "Context", "Result 1 of 1")):
        start = read("P1", locale=locale, buscar="p98")
        for mode in ("arbol", "lista", "mapa"):
            results = visit(mode_link(start, mode), locale)
            link, = [href(a) for a in elements(results, "a") if jump in a]
            check.assertEqual(urlsplit(link).fragment, "mapa" if mode == "mapa" else "fila")
            page = visit(link, locale)
            sheet = one(page, id="ficha")
            check.assertIn("P98 · v1", sheet)
            check.assertIn("[H]", sheet)
            progress = one(one(page, **{"class": "metrics"}), value="42", max="76")
            check.assertEqual(progress.name, "progress")
            browser = one(page, id="resultados")
            codes = [c.children[0] for c in elements(browser, "span", **{"class": "code"})]
            if mode == "arbol":
                check.assertEqual(codes, ["P1", "P5", "P24", "P98"])
                branches = list(elements(browser, "details", **{"class": "branch"}))
                check.assertEqual(len(branches), 3)
                for branch in branches:
                    check.assertIn("open", dict(branch.attributes))
                    check.assertIn(context, next(elements(branch, "summary")))
                    check.assertIn("P98", one(branch, id="fila"))
            elif mode == "lista":
                check.assertEqual(codes, ["P98"])
                check.assertIn("P98", one(one(browser, **{"class": "questions"}), id="fila"))
                check.assertIn(position, sheet)
            else:
                check.assertEqual(set(cards(page)), {"P24", "P98", "P99", "P100"})
                check.assertIn(context, cards(page)["P24"])
            marker = {"data-key": "P98"} if mode == "mapa" else {"id": "fila"}
            current = one(browser, **marker, **{"aria-current": "true"})
            check.assertNotIn(context, str(current))


def check_dates(visit, records, root):
    """Recorrer la apertura de H04 por las flechas y por el selector de movimientos públicos."""
    # En esta muestra solo las aperturas de las rondas hijas son internas.
    dates = {n: time for n, time, kind, event in records.values_list("sequence", "occurred_at", "kind", "event_id")
             if kind != "round.start" or event == root}
    check.assertGreater(len(dates), 101)
    cut = records.get(kind="help.request").sequence
    steps = list(dates)
    index = steps.index(cut)
    before, after = steps[index - 1], steps[index + 1]

    def options(doc, selected):
        entries = [dict(o.attributes) for o in elements(one(doc, id="corte"), "option")]
        check.assertEqual(entries[0]["value"], "")
        check.assertEqual([o["value"] for o in entries if "selected" in o],
                          [] if selected is None else [str(selected)])
        return [int(o["value"]) for o in entries[1:]]

    for locale, history, live, empty in (
        ("es", "Historial", "Actual · Disponibilidad en vivo", "0 coincidencias"),
        ("en", "History", "Current · Live availability", "0 matches"),
    ):
        with override(locale):
            month = MONTHS_3[dates[cut].month].title()
        stamp = dates[cut].strftime(f"%d {month} %Y · %H:%M:%S UTC")
        for mode in ("arbol", "mapa", "lista"):
            params = dict(vista=mode, pregunta="P98", estado="help", buscar="P98", zoom="detalle")
            doc = visit(locale=locale, **params, corte=cut)
            short = options(doc, cut)
            check.assertLess(len(short), len(dates))
            check.assertEqual(short, sorted(set(short)))
            check.assertLessEqual(set(short), dates.keys())
            panel = one(doc, **{"class": "time"})
            check.assertIn(f"{history} · {cut} · {stamp}", next(elements(panel, "summary")))
            expand, = elements(panel, "a")
            full = visit(href(expand), locale)
            check.assertEqual(options(full, cut), steps)
            controls = one(full, **{"class": "history-controls"})
            check.assertIn("UTC", one(controls, **{"for": "corte"}))
            labels = [o.children[0] for o in elements(controls, "option")][1:]
            check.assertEqual(labels, [f"{n} · {date:%Y-%m-%d %H:%M:%S}" for n, date in dates.items()])
            arrows = [a for a in elements(controls, "a") if "aria-label" in dict(a.attributes)]
            for link, step in zip(arrows, (before, after), strict=True):
                moved = visit(href(link), locale)
                check.assertEqual(options(moved, step), steps)
                expected = dict(params, corte=str(step), historial="todo")
                check.assertEqual(query(language_destination(moved)), {k: [v] for k, v in expected.items()})
                check.assertEqual(empty in str(moved), step == before)
            # Elegir una fecha vuelve al historial breve. Actual usa los mismos filtros.
            form = one(controls, **{"class": "box"})
            fields = [dict(i.attributes) for i in elements(form, "input", type="hidden")]
            check.assertCountEqual([(f["name"], f["value"]) for f in fields], params.items())
            values = {f["name"]: f["value"] for f in fields}
            earlier = visit(locale=locale, **values, corte=before)
            check.assertLess(len(options(earlier, before)), len(dates))
            check.assertIn(empty, earlier)
            current = visit(locale=locale, **values, corte="")
            options(current, None)
            check.assertIn(live, one(current, **{"class": "time"}))
            check.assertNotIn(empty, str(current))
            check.assertEqual(query(language_destination(current)), {k: [v] for k, v in params.items()})


def check_map_jumps(read, visit):
    """Ir al mismo destino por código, resultado o relación conserva el nivel de lectura."""
    for locale, exact, first in (("es", "Ir a P98", "Primer resultado"), ("en", "Go to P98", "First result")):
        for level in ("proyecto", "ramas", "preguntas", "detalle"):
            doc = read("P1", locale=locale, buscar="p98", zoom=level)
            target_level = "ramas" if level == "proyecto" else level
            target = dict(query(language_destination(doc)), pregunta=["P98"])
            if level == "proyecto":
                target.pop("zoom")
            for label in (exact, first):
                link, = [href(a) for a in elements(doc, "a") if label in a]
                check.assertEqual(urlsplit(link).fragment, "mapa")
                page = visit(link, locale)
                check.assertIn("P98 · v1", one(page, id="ficha"))
                check.assertIn("P98", one(page, **{"data-group": "focus"}))
                check.assertEqual(dict(one(page, **{"class": "map"}).attributes)["data-level"], target_level)
                check.assertEqual("Medir el coste 98" in cards(page)["P98"], target_level == "detalle")
                check.assertEqual(query(language_destination(page)), target)
            # El índice, las rutas, las tarjetas y la ficha deben coincidir al centrar otra pregunta.
            detail = read("P100", locale=locale, zoom=level)
            for group in ("map-index", "map-paths", "relations", "map-route", "map-plane"):
                question = "P17" if group == "map-route" else "P98"
                if level == "proyecto" and group == "map-plane":
                    question = "P4"
                links = [href(a) for a in elements(one(detail, **{"class": group}), "a")
                         if query(href(a)).get("pregunta") == [question] and urlsplit(href(a)).fragment != "ficha"]
                check.assertTrue(links)
                for link in links:
                    check.assertEqual(query(link).get("zoom", ["ramas"]), [target_level])


def check_empty_return(path, cut):
    """Tras la fusión, P90 sigue en el corte vacío y solo pasa a P98 al volver al presente."""
    guest = client()
    params = dict(pregunta="P90", estado="help", buscar="ausente", orden="-estado", zoom="detalle")
    start = parse_html(guest.get(path, dict(params, vista="mapa", corte=cut, pagina=7)).content.decode())
    for mode in ("arbol", "lista", "mapa"):
        link = mode_link(start, mode)
        historic = dict(params, vista=mode, corte=str(cut))
        check.assertEqual(query(link), {k: [v] for k, v in historic.items()})
        doc = parse_html(guest.get(urljoin(path, link)).content.decode())
        for locale, other, empty, count, context, notice in (
            ("es", "en", "No hay preguntas con estos filtros.", "0 coincidencias", "Contexto", "La selección cambió"),
            ("en", "es", "No questions match these filters.", "0 matches", "Context", "The selection changed"),
        ):
            check.assertEqual(dict(doc.attributes)["lang"], locale)
            check.assertEqual(query(language_destination(doc)), query(link))
            check.assertIn(count, doc)
            check.assertNotIn(notice, str(doc))
            sheet = one(doc, id="ficha")
            check.assertIn("P90 · v1", sheet)
            check.assertFalse(any(elements(sheet, "nav", **{"class": "matches"})))
            browser = one(doc, id="resultados")
            check.assertIn(empty, browser)
            check.assertFalse(any(elements(browser, **{"class": "pages"})))
            if mode == "mapa":
                check.assertEqual(set(cards(doc)), {"P22", "P90", "P100"})
                for card in cards(doc).values():
                    check.assertIn(context, card)
                check.assertFalse(any(elements(browser, **{"class": "map-index"})))
                check.assertIn("P98, P90", cards(doc)["P100"])
            else:
                check.assertFalse(any(elements(browser, **{"class": "code"})))

            summary, = elements(doc, "p", **{"class": "hint matches"})
            clear, = elements(summary, "a")
            expected = {k: [v] for k, v in historic.items() if k not in ("estado", "buscar")}
            check.assertEqual(query(href(clear)), expected)
            cleared = parse_html(guest.get(urljoin(path, href(clear))).content.decode())
            check.assertNotIn(empty, str(cleared))
            check.assertIn("P90 · v1", one(cleared, id="ficha"))
            # Enviar el formulario en blanco equivale a quitar los filtros.
            blank = guest.get(path, dict(historic, estado="", buscar="  ", ayuda=""))
            check.assertEqual((blank.status_code, blank.headers["Content-Language"]), (200, locale))
            unfiltered = parse_html(blank.content.decode())
            check.assertEqual(query(language_destination(unfiltered)), expected)
            check.assertEqual(one(unfiltered, id="resultados"), one(cleared, id="resultados"))

            fields = [dict(i.attributes) for i in elements(one(doc, id="presente"), "input")]
            check.assertCountEqual([(f["name"], f["value"]) for f in fields], dict(params, vista=mode).items())
            live = guest.get(path, {f["name"]: f["value"] for f in fields})
            check.assertEqual((live.status_code, live.headers["Content-Language"]), (200, locale))
            now = parse_html(live.content.decode())
            check.assertIn(notice, now)
            check.assertIn(empty, one(now, id="resultados"))
            check.assertIn("P98 · v1", one(now, id="ficha"))
            check.assertEqual(query(language_destination(now)),
                              {k: [v] for k, v in dict(params, vista=mode, pregunta="P98").items()})
            if mode == "mapa":
                check.assertNotIn("P90", str(cards(now)["P100"]))
                check.assertIn("P98", cards(now)["P100"])
            doc = parse_html(switch_language(guest, doc, other))


def accept_for_p99(graph):
    """Una sola rama puede usar el aporte ficticio de H04."""
    from servidor.administracion.fuentes import submit_source
    from servidor.investigacion.ayuda import respond, verify

    key = graph.project_id
    source = submit_source(project_id=key, event_id=graph.nodes["P98"]["event_id"], contribution_id=uuid4(),
                           citation="https://sede.example/medicion.pdf", passage="10 unidades por medición")
    answer = respond(key, "H04", source_id=str(source.pk), answers=dict(
        origin="Sede", validity="2029", information="10 unidades por medición"))
    accepted = verify(key, "H04", actor_id="Iris", response_sequence=answer.sequence,
                      accepted=True, reason="Tarifa aplicable a P99", consumers=["P99"])
    return answer, accepted


def check_shared_request(graph, visit):
    """P98 tiene dos padres y P24 es también su consumidor."""
    from servidor.investigacion.ayuda import request_help

    request_help(graph.project_id, graph.nodes["P98"]["event_id"], actor_id="Sol", request_id="H05",
                 category="datos", public=True, attempts="Cotejar mediciones", need="la fecha de medición.",
                 action="Indicar la fecha", responsible="Sede")
    for locale, requests, affected, roles in (
        ("es", "1 solicitud de ayuda humana", "11 preguntas afectadas", dict(
            requesters="1 solicita ayuda (P98)", dependents="4 dependen de la ayuda (P1, pregunta raíz, P24, P99, P100)",
            indirect="6 se ven afectadas indirectamente")),
        ("en", "1 request for human help", "11 affected questions", dict(
            requesters="1 requests help (P98)", dependents="4 depend on this help (P1, root question, P24, P99, P100)",
            indirect="6 are indirectly affected")),
    ):
        doc = visit(locale=locale, vista="mapa", pregunta="P22", buscar="P22")
        link = check_help_alert(doc, requests, affected, target="#solicitud-H05")
        check_help_breakdown(doc, **roles)
        sheet = one(doc, id="ficha")
        check.assertNotIn("[H]", sheet)
        check.assertIn("H05 · P98", one(sheet, href="#solicitud-H05"))
        tree = visit(mode_link(visit(link, locale), "arbol"), locale)
        check_help_breakdown(tree, **roles)
        nodes = [code.children[0] for code in elements(one(tree, id="resultados"), **{"class": "code"})]
        check.assertEqual(nodes.count("P98"), 2)
        check.assertEqual(len(set(nodes)), 11)
        listing = visit(mode_link(tree, "lista"), locale)
        check_help_breakdown(listing, **roles)
        rows = one(listing, **{"class": "questions"})
        check.assertCountEqual([code.children[0] for code in elements(rows, **{"class": "code"})], set(nodes))
        check_requesters(listing, "lista", "P98")


def check_shared_leaf_totals(key, visit):
    """Una hoja compartida avanza en sus dos ramas y una sola vez en la raíz."""
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.grafo import snapshot
    from servidor.investigacion.navegacion import coverage, projection

    with editing(key) as project:
        graph = snapshot(key)
        cuts = [graph.cut]
        for code in ("P98", "P97", "P89"):
            data = dict(state="confirmed", agreement="Ejemplo de cálculo",
                        validation="Resultado ficticio", reviewing=False)
            result = append(project, graph.nodes[code]["event_id"], kind="trial.result", actor_id="muestra",
                            reason="Contraste de cobertura", data=data)
            cuts.append(result.sequence)
    graph = snapshot(key)
    nodes, _ = projection(graph)
    check.assertCountEqual(nodes["P98"]["parents"], ["P24", "P22"])
    check.assertEqual(nodes["P97"]["parents"], ["P24"])
    check.assertEqual(nodes["P89"]["parents"], ["P22"])
    # Releer tras los tres resultados. Solo P98 hace avanzar ambas ramas a la vez.
    expected = [(0, 0, 42, 56), (1, 1, 43, 57.3), (2, 1, 44, 58.7), (2, 2, 45, 60)]
    for cut, (p24, p22, root, percent) in zip(cuts, expected, strict=True):
        historic = snapshot(key, until=cut)
        items, _ = projection(historic)
        for code, totals in (("P24", (p24, 2, p24 * 50)), ("P22", (p22, 4, p22 * 25)), ("P1", (root, 75, percent))):
            item = items[code]
            check.assertEqual((item["solved"], item["total"], item["percent"]), totals, (code, cut))
        check.assertEqual(coverage(historic, timeline(key, until=cut)), (root, 75))
        metrics = one(visit(vista="mapa", pregunta="P98", corte=cut), **{"class": "metrics"})
        check.assertEqual(one(metrics, value=str(root), max="75").name, "progress")
    check.assertEqual(snapshot(key), graph)


def check_measurement_alert(doc, locale, *, active=False):
    if locale == "es":
        labels = "1 solicitud de ayuda humana", "10 preguntas afectadas"
        check_help_breakdown(doc, root="1 raíz (P1)", requesters="1 solicita ayuda (P98)",
                             dependents="2 dependen de la ayuda (P99, P100)", indirect="6 se ven afectadas indirectamente")
    else:
        labels = "1 request for human help", "10 affected questions"
        check_help_breakdown(doc, root="1 root question (P1)", requesters="1 requests help (P98)",
                             dependents="2 depend on this help (P99, P100)", indirect="6 are indirectly affected")
    return check_help_alert(doc, *labels, active=active)


def check_restored_paths(guest, path, visit, restored, locale, cut):
    """Desde la respuesta aún sin validar, recorrer las rutas de una dependiente."""
    doc = visit(href(cards(restored)["P100"]), locale)
    for mode in ("mapa", "lista", "arbol"):
        if mode != "mapa":
            doc = visit(mode_link(doc, mode), locale)
        params = dict(vista=mode, pregunta="P100", estado="help")
        check.assertEqual(query(language_destination(doc)),
                          {k: [v] for k, v in dict(params, corte=str(cut)).items()})
        check_measurement_alert(doc, locale, active=True)
        check.assertEqual(one(doc, id="ayuda-desglose"), one(restored, id="ayuda-desglose"))
        check_requesters(doc, mode, "P98")
        sheet = one(doc, id="ficha")
        check.assertNotIn("[H]", sheet)
        check.assertIn("H04 · P98", one(sheet, href="#solicitud-H04"))

        now = return_to_present(guest, path, doc, params)
        check.assertFalse(any(elements(now, id="ayuda-desglose")))
        check.assertFalse(any(elements(now, href="#solicitud-H04")))
        check_requesters(now, mode)
        # Solo se autorizó el uso de P99. El bloqueo de P100 no reabre H04.
        current = one(now, id="ficha")
        check.assertIn("P100 · v1", current)
        check.assertIn("[#]", current)
        check.assertNotIn("[H]", current)


def exercise():
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import depend, merge, snapshot

    admin = SimpleNamespace(pk=1, is_authenticated=True, is_active=True, is_superuser=True)
    project = build_map(admin)
    key = project.pk
    records = timeline(key)
    path = f"/p/{key}/"
    guest = client()
    graph = snapshot(key)
    actor = dict(actor_id="equipo", reason="Contrastar la relación inversa")
    with check.assertRaisesRegex(ValueError, "ciclo"):
        depend(key, consumer="P98", prerequisite="P99", **actor)
    with check.assertRaisesRegex(ValueError, "ciclo"):
        depend(key, consumer="P90", prerequisite="P100", **actor)
    with check.assertRaisesRegex(ValueError, "ciclo"):
        depend(key, consumer="P98", prerequisite="P5", **actor)
    check.assertEqual(snapshot(key), graph)

    def visit(url=path, locale="es", **params):
        page = guest.get(urljoin(path, url), params or None, HTTP_ACCEPT_LANGUAGE=locale)
        check.assertEqual(page.status_code, 200)
        check.assertEqual(page.headers["Content-Language"], locale)
        return parse_html(page.content.decode())

    def read(question, cut=graph.cut, **params):
        return visit(vista="mapa", pregunta=question, corte=cut, **params)

    # El alta interna de una ronda hija no anuncia la división.
    split = records.filter(kind="tree.decision").first()
    check.assertEqual(list(snapshot(key, until=split.sequence - 1).nodes), ["P1"])
    check.assertEqual(guest.get(path, dict(vista="mapa", corte=split.sequence - 1)).status_code, 404)
    check.assertEqual(set(cards(read("P1", split.sequence))), {"P1", "P2", "P3", "P4", "P5"})
    check_dates(visit, records, project.root_id)

    first, second, extra = records.filter(kind="tree.requires")
    divided = records.get(kind="tree.decision", event_id=graph.nodes["P24"]["event_id"])
    prior = records.filter(kind="round.reveal", sequence__lt=divided.sequence).last()
    check.assertNotIn("P98", snapshot(key, until=prior.sequence).nodes)
    check.assertEqual(set(cards(read("P24", divided.sequence))), {"P5", "P24", "P97", "P98", "P99", "P100"})
    moved, moved_again = records.filter(kind="tree.move")
    for cut, parents in ((moved.sequence - 1, ("P24", "P24")),
                         (moved.sequence, ("P6", "P24")), (moved_again.sequence, ("P6", "P17"))):
        neighbors = cards(read("P98", cut))
        for child, parent in zip(("P99", "P100"), parents):
            check.assertIn("Forma parte de " + parent, neighbors[child])
        check.assertIn("Espera a P98", neighbors["P100"])
        check.assertNotIn("P90", neighbors["P100"])
    before = read("P98", first.sequence)
    check.assertEqual(set(cards(before)), {"P98", "P24", "P99"})
    check.assertNotIn("Compartida", one(before, id="mapa"))
    both = read("P98", second.sequence)
    check.assertIn("2 de 2 en espera", both)
    check.assertNotIn("H04", both)
    for locale, label in (("es", "2 preguntas se desbloquearían"), ("en", "2 questions would be unblocked")):
        effect, groups = impact_groups(read("P98", second.sequence, locale=locale))
        check.assertEqual(groups, {"ready": [["P99"], ["P100"]]})
        check.assertIn(label, effect)
    check.assertIn("Forma parte de P24", cards(both)["P100"])
    check.assertNotIn("P90", cards(read("P98", extra.sequence - 1))["P100"])
    check.assertIn("P90", cards(read("P98", extra.sequence))["P100"])

    # Un filtro conserva el contexto necesario y ofrece el salto aunque
    # la pregunta esté tres niveles por debajo de la raíz.
    results = read("P1", buscar="P98")
    check.assertIn("1 coincidencia", results)
    jump = next(a for a in elements(one(results, id="mapa"), "a") if "Primer resultado" in a)
    located = visit(href(jump))
    check.assertIn("P98", one(one(located, **{"class": "map-plane"}), **{"aria-current": "true"}))
    check.assertIn("Contexto", cards(located)["P99"])
    check.assertNotIn("Contexto", cards(located)["P98"])
    check.assertIn("Contexto", cards(read("P99", estado="blocked"))["P98"])
    check.assertIn("No hay preguntas con estos filtros.", read("P98", buscar="inexistente"))
    check.assertIn("P98 · v1", one(read("P98", buscar="inexistente"), id="ficha"))
    check_depth(read, visit)
    check_map_jumps(read, visit)
    branch = cards(read("P15"))["P15"]
    check.assertIn("4/4 atómicas resueltas", branch)
    check.assertIn("Resultado provisional", branch)
    check.assertIn("[?]", branch)
    check.assertIn("Resultado en revisión", branch)
    check.assertNotIn("[?]", cards(read("P1"))["P1"])

    for locale, shared, waiting, blocked, route in (
        ("es", "Compartida", "2 de 2 en espera", "Bloqueada", "Ruta a P98"),
        ("en", "Shared", "2 of 2 waiting", "Blocked", "Path to P98"),
    ):
        def follow(link):
            return visit(href(link), locale)

        start = read("P1", locale=locale, estado="help", buscar="muestra")
        index = one(start, **{"class": "map-index"})
        common, = [a for a in elements(index, "a") if shared in a]
        check.assertIn(waiting, common)
        doc = follow(common)
        check_resources(doc)
        diagram = one(doc, id="mapa")
        check.assertEqual(dict(one(diagram, role="region").attributes)["tabindex"], "0")
        nodes = cards(doc)
        check.assertEqual(set(nodes), {"P98", "P24", "P99", "P100"})
        check.assertEqual([q for q, a in nodes.items() if ("aria-current", "true") in a.attributes], ["P98"])
        check.assertIn("[H]", nodes["P98"])
        for q, parent in (("P99", "P6"), ("P100", "P17")):
            blocked_card = nodes[q]
            check.assertEqual(dict(blocked_card.attributes)["data-edge"], "waiting")
            for value in (blocked, "[#]", parent, "P98"):
                check.assertIn(value, blocked_card)
        check.assertIn("P98, P90", nodes["P100"])
        # Leer las dos rutas desde la selección sin desplazar el plano.
        paths_panel = paths(doc)
        check.assertIn("Rutas y bloqueos de P98" if locale == "es" else "Paths and blockers for P98", paths_panel)
        check.assertIn("P98, P90", paths_panel)
        for a, expected in zip(elements(paths_panel, "a"), ("P1 / P2 / P6 / P99", "P1 / P4 / P17 / P100"), strict=True):
            check.assertIn(expected, a)
            target = follow(a)
            check.assertIn(expected.split()[-1] + " · v1", one(target, id="ficha"))
            check.assertIn("P1 / P5 / P24 / P98", paths(target))
        check.assertIn("42", one(doc, **{"class": "metrics"}))
        check.assertIn("76", one(doc, **{"class": "metrics"}))
        check.assertIn("100 preguntas" if locale == "es" else "100 questions", one(doc, **{"class": "metrics"}))
        check.assertEqual(len(list(elements(doc, id="ayuda"))), 1)
        route_links = list(elements(one(diagram, **{"class": "map-route"}), "a"))
        check.assertEqual([a.children[0].split()[0] for a in route_links], ["P1", "P5", "P24", "P98"])
        base = dict(vista=["mapa"], pregunta=["P98"], corte=[str(graph.cut)],
                    estado=["help"], buscar=["muestra"])
        check.assertEqual(query(language_destination(doc)), base)
        # La búsqueda excluye la raíz. El aviso cuenta toda la ruta y la recupera.
        link = check_measurement_alert(doc, locale)
        check.assertEqual(query(link), {k: v for k, v in base.items() if k != "buscar"})
        all_paths = visit(link, locale)
        check_measurement_alert(all_paths, locale, active=True)
        check.assertEqual(one(doc, id="ayuda-desglose"), one(all_paths, id="ayuda-desglose"))
        check.assertIn("10 coincidencias" if locale == "es" else "10 matches", all_paths)
        for link in elements(diagram, "a"):
            if href(link).startswith("?"):
                params = query(href(link))
                for k in ("corte", "estado", "buscar"):
                    check.assertEqual(params[k], base[k])
        for link in reversed(route_links[:-1]):
            parent = follow(link)
            check.assertIn(link.children[0] + " · v1", one(parent, id="ficha"))
        scale = one(diagram, **{"class": "inline scale"})
        for level, link in zip(("proyecto", "ramas", "preguntas", "detalle"), elements(scale, "a"), strict=True):
            enlarged = follow(link)
            check.assertEqual(query(href(link)), dict(base, zoom=[level]))
            check.assertIn("P98 · v1", one(enlarged, id="ficha"))
            visible = cards(enlarged)
            if level == "proyecto":
                check.assertIn(route, visible["P5"])
                check.assertIn("P1", one(enlarged, **{"data-group": "focus"}))
                check.assertNotIn("P98", visible)
                continue
            check.assertIn("P98", one(enlarged, **{"data-group": "focus"}))
            branch_label = "Subpreguntas" if locale == "es" else "Subquestions"
            check.assertEqual(branch_label in visible["P24"], level == "ramas")
            atomic = "Atómica" if locale == "es" else "Atomic"
            check.assertEqual(atomic in visible["P98"], level in ("preguntas", "detalle"))
            check.assertEqual("Medir el coste 98" in visible["P98"], level == "detalle")
            check.assertEqual("Repetir la medición" in visible["P98"], level == "detalle")
        for mode in ("lista", "arbol", "mapa"):
            link = mode_link(doc, mode)
            check.assertEqual(query(link), dict(base, vista=[mode]))
            doc = visit(link, locale)
            check.assertIn("P98 · v1", one(doc, id="ficha"))

    # Una autorización cambia la espera de una sola rama, sin borrar la arista.
    answer, accepted = accept_for_p99(graph)
    now = read("P98", accepted.sequence)
    check.assertIn("1 de 2 en espera", now)
    check.assertIn("Requisito disponible", cards(now)["P99"])
    check.assertNotIn("[#]", cards(now)["P99"])
    check.assertIn("[#]", cards(now)["P100"])
    check.assertIn("2 de 2 en espera", read("P98"))
    remaining, groups = impact_groups(now)
    check.assertEqual(groups, {"waiting": [["P100", "P90"]]})
    check.assertIn("1 pregunta seguiría esperando", remaining)
    before, groups = impact_groups(read("P98"))
    check.assertEqual(groups, {"ready": [["P99"]], "waiting": [["P100", "P90"]]})
    check.assertIn("1 pregunta se desbloquearía", before)

    # Al resolver H04, el filtro pierde su última coincidencia. La selección,
    # sus esperas y el recorrido siguen disponibles como contexto del nuevo corte.
    for locale, empty, context, available in (
        ("es", "No hay preguntas con estos filtros.", "Contexto", "Requisito disponible"),
        ("en", "No questions match these filters.", "Context", "Available requirement"),
    ):
        filtered = read("P98", accepted.sequence, estado="help", locale=locale)
        diagram = one(filtered, id="mapa")
        check.assertIn(empty, diagram)
        check.assertFalse(list(elements(diagram, **{"class": "map-index"})))
        check.assertEqual(set(cards(filtered)), {"P24", "P98", "P99", "P100"})
        for card in cards(filtered).values():
            check.assertIn(context, card)
        check.assertIn(available, paths(filtered))
        check.assertIn("P98, P90", paths(filtered))
        check.assertFalse(list(elements(filtered, id="ayuda")))
        clear, = elements(one(diagram, **{"class": "hint matches"}), "a")
        check.assertEqual(query(href(clear)), dict(vista=["mapa"], pregunta=["P98"], corte=[str(accepted.sequence)]))
        check.assertIn(available, cards(visit(href(clear), locale))["P99"])
        previous = next(a for a in elements(one(filtered, **{"class": "history-controls"}), "a")
                        if query(href(a))["corte"] == [str(answer.sequence)])
        restored = visit(href(previous), locale)
        check.assertIn("H04", cards(restored)["P98"])
        check.assertNotIn(context, cards(restored)["P98"])
        check_restored_paths(guest, path, visit, restored, locale, answer.sequence)

    # Misma pregunta por dos rutas de jerarquía. El corte anterior conserva las dos hojas.
    merged = merge(key, duplicate="P90", target="P98", **actor)
    recent = read("P90", merged.sequence)
    check.assertEqual(set(cards(recent)), {"P22", "P24", "P98", "P99", "P100"})
    check.assertIn("99 preguntas", recent)
    check.assertIn("42 de 75", recent)
    check.assertEqual(snapshot(key).requirements["P100"], ["P98"])
    for parent in ("P24", "P22"):
        check.assertIn("P1 / P5 / " + parent, paths(recent))
    check.assertNotIn("P22", paths(read("P98")))
    before_merge = next(a for a in elements(one(recent, **{"class": "history-controls"}), "a")
                        if query(href(a))["corte"] == [str(accepted.sequence)])
    prior_map = visit(href(before_merge))
    check.assertIn("42 de 76", prior_map)
    check.assertIn("P98, P90", cards(prior_map)["P100"])
    check.assertNotIn("P22", cards(prior_map))
    check.assertIn("100 preguntas", read("P90"))
    check.assertIn("P90 · v1", one(read("P90"), id="ficha"))
    count = records.count()
    check_empty_return(path, accepted.sequence)
    check.assertEqual(records.count(), count)
    # Un padre también puede usar a su hija como requisito.
    dual = depend(key, consumer="P24", prerequisite="P98", **actor)
    for zoom in ("proyecto", "ramas"):
        doc = read("P98", dual.sequence, zoom=zoom)
        links = [query(href(a))["pregunta"][0] for a in elements(paths(doc), "a")]
        check.assertCountEqual(links, ["P24", "P22", "P99", "P100"])
        check.assertIn("P98 · Forma parte de P24", paths(doc))
        if zoom == "ramas":
            check.assertIn("P98 · Forma parte de P24", cards(doc)["P24"])
    check.assertIn("P24 · Se divide en P98", cards(read("P24", dual.sequence))["P98"])
    shared = read("P98", dual.sequence, buscar="P99")
    check.assertIn("2 de 3 en espera", one(shared, **{"class": "map-index"}))
    neighbors = cards(shared)
    check.assertNotIn("Contexto", neighbors["P99"])
    for code in ("P98", "P100", "P24", "P22"):
        check.assertIn("Contexto", neighbors[code])
    root_use = depend(key, consumer="P1", prerequisite="P98", **actor)
    fourth = read("P98", root_use.sequence, buscar="P99")
    check.assertNotIn("Forma parte de", cards(fourth)["P1"])
    check.assertIn("3 de 4 en espera", one(fourth, **{"class": "map-index"}))
    check.assertIn("Requisito disponible", cards(fourth)["P99"])
    check_shared_request(snapshot(key), visit)
    # H05 vuelve a detener P99. El filtro histórico conserva su permiso anterior,
    # los dos padres de P98 y el uso de P24 como padre y consumidor.
    latest = records.last().sequence
    count = records.count()
    for locale, waiting in (("es", "{} de 4 en espera"), ("en", "{} of 4 waiting")):
        for cut, blocked in ((latest, 4), (root_use.sequence, 3)):
            doc = read("P98", cut, buscar="P99", locale=locale)
            check.assertIn(waiting.format(blocked), one(doc, **{"class": "map-index"}))
            links = cards(doc)
            check.assertEqual(set(links), {"P1", "P22", "P24", "P98", "P99", "P100"})
            for code in ("P1", "P22", "P24", "P99", "P100"):
                edge = "branch" if code == "P22" else "waiting"
                if code == "P99" and cut == root_use.sequence:
                    edge = "available"
                check.assertEqual(dict(links[code].attributes)["data-edge"], edge)
                check.assertEqual(query(href(links[code]))["corte"], [str(cut)])
            check.assertEqual("[#]" in links["P99"], cut == latest)
    check.assertEqual(records.count(), count)
    check.assertEqual(cards(read("P98", root_use.sequence, buscar="P99")), cards(fourth))
    restored = read("P98", dual.sequence, buscar="P99")
    check.assertEqual(cards(restored), neighbors)
    check.assertIn("2 de 3 en espera", one(restored, **{"class": "map-index"}))
    check.assertIn("Requisito disponible", cards(restored)["P99"])
    check_shared_leaf_totals(key, visit)
    print("100 preguntas · P98 compartida · 2 idiomas")


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise()
