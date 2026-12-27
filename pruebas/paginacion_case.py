"""T016, T042. Navegar por resultados y por preguntas con un enlace estable."""
from datetime import datetime
from html import unescape
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, urljoin, urlsplit

from django.test.html import parse_html

from pruebas.arbol_sintetico import build, build_map
from pruebas.idioma_case import elements, language_destination
from pruebas.portal_case import administrator, check, client, setup, submit


def one(doc, tag=None, **attrs):
    result, = elements(doc, tag, **attrs)
    return result


def href(link):
    return dict(link.attributes)["href"]


def query(url):
    return parse_qs(urlsplit(url).query)


def network_pages(doc, target, field):
    """Cada paginador de Red cambia solo su lista en la posición validada."""
    position = query(language_destination(doc))
    controls = list(elements(doc, "div", role="group", **{"aria-labelledby": target}))
    check.assertEqual(len(controls), 2 if target == "cronologia" else 1)
    links = [href(a) for a in elements(controls[0], "a")]
    check.assertTrue(links)
    if len(controls) == 2:
        check.assertEqual([href(a) for a in elements(controls[1], "a")], links)
    current = int(position.get(field, ["1"])[0])
    urls = {}
    for link in links:
        check.assertEqual(urlsplit(link).fragment, target)
        number, = query(link)[field]
        check.assertEqual(query(link), dict(position, **{field: [number]}))
        check.assertEqual(abs(int(number) - current), 1)
        urls[int(number)] = link
    check.assertEqual(len(links), len(urls))
    return urls


def switch(doc, mode):
    modes = one(doc, "div", **{"class": "modes"})
    return next(href(a) for a in elements(modes, "a") if query(href(a))["vista"] == [mode])


def table_codes(doc):
    body = one(one(doc, "table"), "tbody")
    return [s.children[0] for s in elements(body, "span", **{"class": "code"})]


def check_order(project):
    from fractions import Fraction
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.navegacion import navigation

    # Los códigos de una misma categoría quedan en orden numérico, también P9 y P10.
    rows = navigation(project, dict(vista="lista"))["rows"]
    check.assertEqual([r["question_id"] for r in rows], [f"P{i}" for i in range(1, 32)])
    for field, key in (
        ("estado", lambda r: ["working", "review", "provisional", "confirmed", "blocked"].index(r["state"])),
        ("ayuda", lambda r: len(r["requests"])),
        ("cobertura", lambda r: Fraction(r["solved"], r["total"])),
    ):
        for prefix in ("", "-"):
            ordered = navigation(project, dict(vista="lista", orden=prefix + field))["rows"]
            check.assertEqual(ordered, sorted(rows, key=key, reverse=bool(prefix)))
    # Al resolverse la primera hoja aún hay ramas sin hojas definidas.
    cut = str(timeline(project.pk).filter(kind="trial.result").first().sequence)
    for order in ("cobertura", "-cobertura"):
        early = navigation(project, dict(vista="lista", orden=order, corte=cut))["rows"]
        defined = [bool(r["total"]) for r in early]
        check.assertEqual(set(defined), {True, False})
        check.assertEqual(defined, sorted(defined, reverse=True))


def check_table(project):
    from servidor.investigacion.acciones import timeline

    guest = client()
    path = f"/p/{project.pk}/"
    cut = str(timeline(project.pk).last().sequence)

    def visit(url=path, **params):
        response = guest.get(urljoin(path, url), params or None)
        check.assertEqual(response.status_code, 200)
        return parse_html(response.content.decode())

    params = dict(vista="lista", corte=cut, pregunta="P200", buscar="CUANTO")
    doc = visit(**params, pagina=2)
    table = one(doc, "table")
    check.assertIn("Lista de preguntas", one(table, "caption"))
    check.assertEqual(len(list(elements(table, "th", scope="row"))), 50)
    headers = list(elements(table, "th", scope="col"))
    check.assertEqual(len(headers), 4)
    check.assertEqual(one(table, "th", **{"aria-sort": "ascending"}), headers[0])
    check.assertFalse(list(elements(table, id="fila")))
    jump = next(a for a in elements(doc, "a") if "Ver P200 en la página 4" in a)
    check.assertEqual(urlsplit(href(jump)).fragment, "fila")
    check.assertIn("P200", one(visit(href(jump)), id="fila"))
    back = next(a for a in elements(one(doc, id="ficha"), "a") if "Volver a la vista" in a)
    check.assertEqual(href(back), href(jump))
    forward, repeated = elements(doc, "a", rel="next")
    check.assertEqual(href(forward), href(repeated))
    check.assertEqual(urlsplit(href(forward)).fragment, "resultados")
    check.assertEqual(table_codes(visit(href(forward))), [f"P{i}" for i in range(102, 152)])

    # La cabecera ordena todas las coincidencias antes de dividirlas en páginas.
    for header, order in zip(headers, ("-codigo", "estado", "cobertura", "ayuda"), strict=True):
        link = href(one(header, "a"))
        check.assertEqual(query(link), {k: [v] for k, v in dict(params, orden=order).items()})
        sorted_doc = visit(link)
        check.assertIn("P200", one(sorted_doc, id="fila"))
        direction = "descending" if order.startswith("-") else "ascending"
        active = one(sorted_doc, "th", **{"aria-sort": direction})
        opposite = order[1:] if order.startswith("-") else "-" + order
        check.assertEqual(query(href(one(active, "a")))["orden"], [opposite])
        if order == "-codigo":
            check.assertEqual(table_codes(sorted_doc), [f"P{i}" for i in range(205, 155, -1)])
            # El anterior de la primera fila está en la página anterior.
            row = next(a for a in elements(one(sorted_doc, "tbody"), "a") if "P205" in a)
            sheet = one(visit(href(row)), id="ficha")
            previous = next(a for a in elements(one(sheet, "nav"), "a") if "P206" in a)
            first = visit(href(previous))
            check.assertEqual(table_codes(first)[-1], "P206")
            check.assertIn("P206", one(first, id="fila"))

    # Igual estado en varias páginas. El número desempata incluso en orden inverso.
    codes = []
    for n in range(1, 4):
        page = visit(**params, estado="confirmed", orden="-estado", pagina=n)
        codes.extend(table_codes(page))
    check.assertEqual(codes, [f"P{i}" for i in range(62, 170)])
    for invalid in (dict(orden="--codigo"), dict(orden="privado"), dict(ayuda="2")):
        check.assertEqual(guest.get(path, dict(params, **invalid)).status_code, 404)

    filters = dict(params, estado="blocked", ayuda="1", orden="-codigo")
    blocked = visit(**filters)
    check.assertEqual(table_codes(blocked), ["P255", "P254"])
    check.assertIn("La pregunta seleccionada queda fuera del filtro.", blocked)
    check.assertNotIn("Resultado 0 de", str(blocked))
    form = one(blocked, "form", **{"class": "search"})
    check.assertIn("checked", dict(one(form, "input", name="ayuda", type="checkbox").attributes))
    check.assertIn("selected", dict(one(form, "option", value="blocked").attributes))
    check.assertNotIn("help", [dict(o.attributes)["value"] for o in elements(form, "option")])
    check.assertCountEqual([dict(f.attributes)["name"] for f in elements(form, "input", type="hidden")],
                           ["vista", "pregunta", "corte", "orden"])
    for row in elements(one(blocked, "tbody"), "tr"):
        check.assertIn("H04", row)
        check.assertIn("[#]", row)
        check.assertNotIn("[H]", str(row))
    first = next(a for a in elements(blocked, "a") if "Primer resultado" in a)
    selected = visit(href(first))
    check.assertIn("P255", one(selected, id="fila"))
    for view in ("arbol", "mapa", "lista"):
        link = switch(selected, view)
        expected = dict(filters, vista=view, pregunta="P255")
        check.assertEqual(query(link), {k: [v] for k, v in expected.items()})
        selected = visit(link)
        check.assertIn("P255 · v1", one(selected, id="ficha"))
    check.assertEqual(table_codes(selected), ["P255", "P254"])

    paths = visit(**params, ayuda="1", orden="-ayuda")
    check.assertEqual(table_codes(paths), table_codes(visit(**params, estado="help")))
    check.assertEqual(len(list(elements(one(paths, "tbody"), "span", **{"class": "flag help"}))), 1)
    empty = visit(**dict(filters, estado="confirmed"), pagina=999)
    check.assertIn("No hay preguntas con estos filtros.", empty)
    check.assertIn("P200 · v1", one(empty, id="ficha"))
    check.assertFalse(list(elements(empty, "table")))
    check.assertFalse(list(elements(empty, "nav", **{"class": "pages"})))
    check.assertNotIn("Primer resultado", str(empty))
    clear = next(a for a in elements(empty, "a") if "Quitar filtros" in a)
    check.assertEqual(query(href(clear)), dict(vista=["lista"], pregunta=["P200"], corte=[cut], orden=["-codigo"]))
    check.assertIn("P200", one(visit(href(clear)), id="fila"))
    check_jumps(guest, visit, cut)


def check_jumps(guest, visit, cut):
    """El código exacto y la selección tienen destinos distintos al hojear."""
    params = dict(vista="lista", pregunta="P255", corte=cut, buscar="p2", orden="-codigo")
    doc = visit(**params, pagina=1)
    for lang, other, jump, show, back, change in (
        ("es", "en", "Ir a P2", "Ver P255 en la página 2", "Volver a la vista", "Cambiar de vista"),
        ("en", "es", "Go to P2", "Show P255 on page 2", "Back to the view", "Switch views"),
    ):
        check.assertEqual(dict(doc.attributes)["lang"], lang)
        check.assertEqual(table_codes(doc), [f"P{i}" for i in range(255, 205, -1)])
        check.assertIn("P255", one(doc, id="fila"))
        # P2 es la última de las 67 coincidencias. No reordenar ni cambiar
        # la pregunta actual hasta que se siga el enlace al código exacto.
        for mode in ("lista", "arbol", "mapa"):
            page = doc if mode == "lista" else visit(switch(doc, mode))
            link, = [href(a) for a in elements(page, "a") if jump in a]
            target = dict(params, vista=mode, pregunta="P2")
            check.assertEqual(query(link), {k: [v] for k, v in target.items()})
            chosen = visit(link)
            check.assertIn("P2 · v1", one(chosen, id="ficha"))
            check.assertFalse(any(jump in a for a in elements(chosen, "a")))
            if mode == "mapa":
                check.assertEqual(urlsplit(link).fragment, "mapa")
                check.assertIn("P2", one(one(chosen, **{"data-group": "focus"}), "a"))
            else:
                check.assertEqual(urlsplit(link).fragment, "fila")
                check.assertEqual(one(one(chosen, id="fila"), "span", **{"class": "code"}).children, ["P2"])
                sheet = one(chosen, id="ficha")
                check.assertTrue(any(change in a for a in elements(sheet, "a", href="#explorar")))
                if mode == "lista":
                    check.assertEqual(table_codes(chosen), [f"P{i}" for i in range(205, 199, -1)] +
                                      [f"P{i}" for i in range(29, 19, -1)] + ["P2"])

        # Solo el nivel Proyecto necesita pasar a Ramas para centrar P2.
        for zoom in ("proyecto", "detalle"):
            page = visit(**dict(params, vista="mapa", zoom=zoom))
            link, = [href(a) for a in elements(page, "a") if jump in a]
            check.assertEqual(query(link).get("zoom"), ["detalle"] if zoom == "detalle" else None)
            center = one(visit(link), **{"data-group": "focus"})
            check.assertEqual(one(center, "span", **{"class": "code"}).children, ["P2"])

        # Un código excluido por cualquiera de los filtros no tiene atajo,
        # incluso si hay coincidencias parciales o no queda ninguna.
        for filters in (dict(estado="blocked"), dict(ayuda="1"), dict(estado="confirmed")):
            filtered = visit(**params, **filters)
            check.assertFalse(any(jump in a for a in elements(filtered, "a")))

        # P255 está en la sexta página de Lista y en la segunda de Árbol.
        browsing = visit(vista="lista", pregunta="P255", corte=cut, pagina=1)
        tree = visit(switch(browsing, "arbol"))
        upper, lower = [href(a) for a in elements(tree, "a") if show in a]
        link, = [href(a) for a in elements(one(tree, id="ficha"), "a") if back in a]
        check.assertEqual((upper, lower), (link, link))
        check.assertEqual(query(link), dict(vista=["arbol"], pregunta=["P255"], corte=[cut]))
        check.assertEqual(urlsplit(link).fragment, "fila")
        focused = visit(link)
        check.assertIn("P255", one(focused, id="fila", **{"aria-current": "true"}))
        check.assertEqual([href(a) for a in elements(focused, "a") if show in a], ["#fila", "#fila"])
        again = visit(switch(visit(switch(focused, "mapa")), "lista"))
        check.assertEqual(table_codes(again), [f"P{i}" for i in range(251, 256)])
        check.assertIn("P255", one(again, id="fila"))
        destination = language_destination(doc)
        redirect = submit(guest, "/idioma/", dict(language=other, next=destination))
        doc = visit(redirect.url)


def check_merge(project):
    """Una fusión entre dos clics cambia el presente, pero no la lectura histórica."""
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import merge

    path = f"/p/{project.pk}/"
    guest = client()
    cut = str(timeline(project.pk).last().sequence)
    params = dict(vista="lista", pregunta="P90", orden="-cobertura", buscar="CUANTO")

    def read(url=path, **fields):
        response = guest.get(urljoin(path, url), fields or None)
        check.assertEqual(response.status_code, 200)
        return parse_html(response.content.decode())

    live = read(**params)
    frozen = read(**params, corte=cut)
    check.assertIn("Página 2 de 2", frozen)
    check.assertIn("P90", one(frozen, id="fila"))
    merge(project.pk, duplicate="P90", target="P98", actor_id="equipo", reason="Dos rutas de ensayo")
    current = read(switch(live, "arbol"))
    check.assertIn("La selección cambió", current)
    check.assertIn("P98 · v1", one(current, id="ficha"))
    check.assertEqual(one(current, id="fila"), one(current, "a", **{"aria-current": "true"}))
    for mode, locale in (("arbol", "en"), ("mapa", "es"), ("lista", "en")):
        link = switch(frozen, mode)
        expected = dict(params, vista=mode, corte=cut)
        check.assertEqual(query(link), {k: [v] for k, v in expected.items()})
        destination = language_destination(read(link))
        redirect = submit(guest, "/idioma/", dict(language=locale, next=destination))
        frozen = read(redirect.url)
        check.assertEqual(dict(frozen.attributes)["lang"], locale)
        check.assertEqual(query(language_destination(frozen)), query(link))
        check.assertIn("P90 · v1", one(frozen, id="ficha"))
    check.assertIn("Page 2 of 2", frozen)
    check.assertIn("P90", one(frozen, id="fila"))
    form = one(frozen, id="presente")
    values = [dict(field.attributes) for field in elements(form, "input")]
    returned = read(**{v["name"]: v["value"] for v in values})
    check.assertIn("The selection changed", returned)
    check.assertIn("P98", one(returned, id="fila"))


def check_round_trip(project):
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.grafo import snapshot

    item = snapshot(project.pk).nodes["P2000"]
    translation = "How much does it cost to measure sample 2000?"
    future = "Question updated after this snapshot"
    with editing(project.pk) as locked:
        def translate(text):
            return append(locked, item["event_id"], kind="trial.translation", actor_id="muestra",
                          reason="Ensayo de navegación", data=dict(original="es", language="en", text=text))

        cut = str(translate(translation).sequence)
        translate(future)

    guest = client()
    path = f"/p/{project.pk}/"
    params = dict(vista="lista", pregunta="P2000", corte=cut, pagina="40")
    response = guest.get(path, params)
    for lang, other, tree_page, list_page in (
        ("es", "en", "Página 3 de 40", "Página 40 de 40"),
        ("en", "es", "Page 3 of 40", "Page 40 of 40"),
    ):
        for mode, following in (("lista", "arbol"), ("arbol", "mapa"), ("mapa", "lista"), ("lista", None)):
            check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, lang))
            doc = parse_html(response.content.decode())
            check.assertEqual(dict(doc.attributes)["lang"], lang)
            check.assertIn("P2000 · v1", one(doc, id="ficha"))
            check.assertIn(item["text"], doc)
            check.assertEqual(translation in str(doc), lang == "en")
            check.assertNotIn(future, str(doc))
            if lang == "en":
                check.assertIn(item["text"], one(one(doc, id="ficha"), "p", lang="es"))
            if mode == "lista":
                check.assertIn(list_page, doc)
                current = one(doc, id="fila", **{"aria-current": "true"})
                check.assertIn("P2000", current)
                check.assertIn("Selección" if lang == "es" else "Selection", current)
                check.assertEqual(table_codes(doc), [f"P{i}" for i in range(1951, 2001)])
            elif mode == "arbol":
                check.assertIn(tree_page, doc)
                check.assertIn("P2000", one(doc, "a", **{"aria-current": "true"}))
            else:
                center = one(doc, **{"data-group": "focus"})
                check.assertIn("P2000", one(center, "a", **{"aria-current": "true"}))
            check.assertEqual(query(language_destination(doc)), {k: [v] for k, v in params.items()})
            if following:
                link = switch(doc, following)
                params = dict(vista=following, pregunta="P2000", corte=cut)
                check.assertEqual(query(link), {k: [v] for k, v in params.items()})
                response = guest.get(urljoin(path, link))
        # El formulario de idioma conserva una página explícita, a diferencia del selector de vistas.
        params["pagina"] = "40"
        explicit = parse_html(guest.get(path, params).content.decode())
        destination = language_destination(explicit)
        check.assertEqual(query(destination), {k: [v] for k, v in params.items()})
        redirect = submit(guest, "/idioma/", dict(language=other, next=destination))
        check.assertEqual(redirect.url, destination)
        response = guest.get(redirect.url)
    check.assertEqual(response.headers["Content-Language"], "es")
    check.assertIn("P2000", one(parse_html(response.content.decode()), id="fila"))


def check_delivery_view(project, views, private):
    """T042. Cambiar de idioma conserva el seguimiento y las versiones de los dos autores."""
    from servidor.investigacion.acciones import append, editing

    title = "How is use of the room billed?"
    with editing(project.pk) as locked:
        append(locked, project.root_id, kind="trial.translation", actor_id="muestra",
               reason="Pregunta ficticia en inglés", data=dict(original="es", language="en", text=title))
    for link, receipts in views:
        check_delivery_page(project, link, receipts, title, private)


def check_delivery_page(project, link, receipts, title, private):
    from servidor.investigacion.red import agent_mark

    def label(author):
        return "Nube · " + agent_mark(author["agent_id"])["key"][:6]

    previous, successor = [label(item["author"]) for item in receipts[:2]]
    leaving = receipts[0]["own"]
    other = receipts[1 if leaving else 0]["tracking_url"]
    browser = client()
    path = link["tracking_url"]
    for lang, next_lang in (("es", "en"), ("en", "es"), ("es", None)):
        response = browser.get(path)
        check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, lang))
        page = response.content.decode()
        for value in private:
            check.assertNotIn(value, page)
        doc = parse_html(page)
        check.assertIn(("lang", lang), doc.attributes)
        check.assertIn(f'P1 · v{link["version"]}', doc)
        check.assertEqual(language_destination(doc), path)
        activity, = elements(doc, "section", id="colaboracion")
        deliveries, = elements(doc, "section", id="entregas")
        agent, = elements(doc, "aside", id="agente")
        check.assertFalse(any(elements(doc, id="impacto")))
        check.assertFalse(any(elements(doc, "a", href="#impacto")))
        check.assertIn("Esta colaboración aún no tiene publicaciones visibles." if lang == "es"
                       else "This collaboration has no public posts yet.", activity)
        for box in (activity, deliveries, agent):
            attrs = dict(box.attributes)
            check.assertTrue(any(elements(box, id=attrs["aria-labelledby"])))
            check.assertTrue(any(elements(doc, "a", href="#" + attrs["id"])))
            check.assertFalse(any(el.name in ("aside", "section") for el in elements(box)))
        field, = elements(agent, "input", id="url", type="url")
        caption, = elements(agent, "label", **{"for": "url"})
        check.assertIn("Enlace de seguimiento" if lang == "es" else "Tracking link", caption)
        check.assertIn("readonly", dict(field.attributes))
        check.assertEqual(dict(field.attributes)["value"], "http://localhost" + path)
        check.assertIn(label(link["author"]), agent)
        check.assertEqual("Luna" in agent, leaving)
        check.assertIn("0.4.0", agent)
        check.assertIn("Entregas y relevos" if lang == "es" else "Submissions and handoffs", deliveries)
        es = lang == "es"
        story = (f"{successor} retomó el trabajo de {previous} en P1." if es else
                 f"{successor} took over {previous}’s work on P1.")
        handoff, = elements(deliveries, "div", **{"class": "handoff wrap"})
        check.assertEqual(page.count(story), 1)
        check.assertIn(story, handoff)
        check.assertEqual(("dejó un avance privado" if es else "left a private progress note") in handoff, leaving)
        check.assertEqual("Luna" in handoff, not leaving)
        onward, = elements(handoff, "a")
        check.assertEqual(dict(onward.attributes)["href"], other + ("#entregas" if leaving else ""))
        check.assertFalse(any(dict(a.attributes)["href"].split("#")[0] == path for a in elements(deliveries, "a")))
        rows = list(elements(deliveries, "li"))
        check.assertEqual([dict(row.attributes)["id"] for row in rows],
                          ["comprobante-" + r["receipt_id"] for r in receipts])
        for row, receipt in zip(rows, receipts, strict=True):
            identifier = receipt["receipt_id"]
            check.assertNotIn(identifier, str(activity) + str(agent))
            direct, = elements(row, "a", href="#comprobante-" + identifier)
            check.assertIn(identifier, direct)
            clock, = elements(row, "time")
            check.assertEqual(dict(clock.attributes)["datetime"], receipt["received_at"])
            check.assertIsNotNone(datetime.fromisoformat(receipt["received_at"]).tzinfo)
            check.assertTrue(clock.children)
            check.assertIn(receipt["contribution_id"] + " · " + receipt["contribution_version"], row)
            check.assertIn("Versión examinada" if es else "Version examined", row)
            check.assertIn("V3", row)
            check.assertNotIn("V4", row)
            check.assertIn("Revisión pendiente · Sin dictamen" if lang == "es"
                           else "Review pending · No assessment yet", row)
            check.assertEqual(("Entrega tardía" if lang == "es" else "Late submission") in row, receipt["late"])
            check.assertNotIn(story, row)
            author = label(receipt["author"])
            number = receipt["ordinal"]
            version = receipt["contribution_version"]
            ordinal = (("Primera", "Segunda") if es else ("First", "Second"))[number - 1]
            title_row, = elements(row, "h3")
            check.assertIn(f"{ordinal} entrega de {author} ({version})" if es else
                           f"{ordinal} submission by {author} ({version})", title_row)
        heading, = elements(doc, "h1")
        name = label(link["author"])
        check.assertEqual(heading.children, [f"Seguimiento del aporte de {name}" if es else
                                             f"Tracking {name}’s contribution"])
        question, = elements(doc, "a", href=f"/p/{project.pk}/?pregunta=P1#ficha")
        if lang == "es":
            check.assertIn(project.root.text, question)
        else:
            check.assertIn(title, question)
            original, = [p for box in elements(doc, "details") for p in elements(box, "p", lang="es")]
            check.assertIn(project.root.text, original)
        if next_lang:
            changed = submit(browser, "/idioma/", dict(language=next_lang, next=language_destination(doc)))
            check.assertEqual((changed.status_code, changed.url), (302, path))


def exercise():
    from servidor.investigacion.navegacion import navigation
    from servidor.investigacion.grafo import snapshot

    _, admin = administrator()
    guest = client()

    def get(project, **params):
        response = guest.get(f"/p/{project.pk}/", params)
        check.assertEqual(response.status_code, 200)
        return response.content.decode()

    def cards(html):
        return re.findall(r'<span class="code">(P[0-9]+)</span>', html)

    small = build(admin, 31)
    check_order(small)
    html = get(small)
    check.assertNotIn('class="pages"', html)
    check.assertEqual(len(cards(html)), 31)
    medium = build(admin, 255)
    check_table(medium)
    check_merge(build_map(admin))
    gathered = []
    for n in range(1, 7):
        html = get(medium, vista="lista", pagina=n)
        check.assertIn(f"Página {n} de 6", html)
        gathered.extend(cards(html))
    check.assertEqual(gathered, [f"P{n}" for n in range(1, 256)])
    for invalid in ("-1", "0", "12.3", "５", "9" * 30):
        response = guest.get(f"/p/{medium.pk}/", dict(pagina=invalid))
        check.assertEqual(response.status_code, 404)

    short = get(medium, pregunta="P200", buscar="P180")
    check.assertIn("1 coincidencia", short)
    check.assertIn("Contexto", short)
    check.assertTrue({"P180", "P200"} <= set(cards(short)))
    second = get(medium, vista="lista", pregunta="P200", pagina="2")

    def follow(body, caption):
        link = re.search(r'<a href="([^"]+)"[^>]*>' + caption, body)
        check.assertIsNotNone(link)
        query = unescape(link[1]).split("#", 1)[0]
        check.assertIn("pagina=2", query)
        result = guest.get(f"/p/{medium.pk}/" + query)
        check.assertEqual(result.status_code, 200)
        next_html = result.content.decode()
        check.assertIn("Página 2 de 6", next_html)
        check.assertIn("P200 · v1", next_html)
        return next_html

    again = follow(follow(second, "Árbol"), "Lista")
    check.assertEqual(cards(again), cards(second))
    brief = follow(follow(again, "Mostrar todos los movimientos"), "Volver al historial breve")
    check.assertEqual(cards(brief), cards(second))

    full = build(admin, 2000)
    # En el árbol P2000 sigue a su padre P480, dentro de la rama de P4.
    # La lista mantiene su propio orden numérico.
    for view, page in (("arbol", 3), ("lista", 40)):
        html = get(full, vista=view, pregunta="P2000")
        check.assertIn(f"Página {page} de 40", html)
        check.assertIn("P2000", cards(html))
        check.assertIn("846 de 1520", html.replace("\u00a0", "").replace(".", ""))
        check.assertIn("P2000 · v1", html)
        check.assertEqual(html.count("<details"), html.count("</details>"))
        check.assertLess(len(html.encode()), 150_000)

    branch = get(full, pregunta="P320")
    check.assertIn("Contexto", branch)
    check.assertTrue(set(snapshot(full.pk).children["P320"]) <= set(cards(branch)))
    check.assertIn("P1", cards(branch))
    check.assertIn("P320", cards(branch))
    for question, page in (("P2000", 3), ("P581", 40)):
        fallback = get(full, pregunta=question, pagina=999)
        check.assertIn(f"Página {page} de 40", fallback)
        check.assertIn(question, cards(fallback))
    check.assertIn("8 coincidencias", get(full, estado="help"))
    check.assertEqual(len(navigation(full, dict(estado="help"))["calls"]), 1)
    check.assertFalse(cards(get(full, buscar="Ningún resultado")))
    check.assertNotIn('class="pages"', get(full, vista="mapa", pregunta="P320"))
    cut = navigation(full, {})["cut"]
    filtered = get(full, vista="lista", pregunta="P1326", estado="confirmed", pagina=17, corte=cut)
    check.assertIn("846 coincidencias", filtered)
    check.assertEqual(len(cards(filtered)), 46)
    check.assertIn("Página 17 de 17", filtered)
    check.assertNotIn("pagina=", re.search('id="share"[^>]+', filtered)[0])
    destination = unescape(re.search('name="next" value="([^"]+)"', filtered)[1])
    check.assertIn("pagina=17", destination)
    check.assertIn(f"corte={cut}", destination)
    check.assertIn("estado=confirmed", destination)
    check.assertIn("pregunta=P1326", destination)
    redirect = submit(guest, "/idioma/", dict(language="en", next=destination))
    check.assertEqual(redirect.url, destination)
    changed = guest.get(destination).content.decode()
    check.assertIn("Page 17 of 17", changed)
    check.assertIn("P1326 · v1", changed)
    check.assertEqual(cards(filtered), cards(changed))
    check_round_trip(full)
    print("2.000 preguntas · 40 páginas · 846 resueltas · 2 idiomas")


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise()
