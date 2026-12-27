"""Idioma, publicación simultánea, créditos e historial de dos proyectos de muestra."""

from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, urljoin, urlsplit

from django.template.defaultfilters import date
from django.test.html import parse_html

from pruebas.idioma_selector import (check_help_language, check_live_language, check_management_navigation,
                                     check_start_language, elements, language_destination, switch_language)
from pruebas.salas import examples
from pruebas.portal_case import administrator, check, client, setup, submit


def check_page(document, locale, title, heading=None):
    check.assertIn(("lang", locale), document.attributes)
    tab, = elements(document, "title")
    head, = elements(document, "h1")
    check.assertEqual(tab.children, [title + " · La Horda"])
    check.assertEqual(head.children, [heading or title])
    viewport, = elements(document, "meta", name="viewport")
    options = dict(viewport.attributes)["content"].lower().replace(" ", "").split(",")
    check.assertIn("width=device-width", options)
    check.assertTrue({"user-scalable=no", "user-scalable=0"}.isdisjoint(options))
    for option in options:
        if option.startswith("maximum-scale="):
            check.assertGreaterEqual(float(option.split("=")[1]), 2)


def check_resources(document):
    # Los enlaces a fuentes científicas no son descargas del navegador.
    for node in elements(document):
        for key, value in node.attributes:
            if key in ("src", "srcset", "poster", "xlink:href") or (key == "href" and node.name != "a"):
                check.assertNotRegex(value, r"(?i)(?:^|[,\s])(?:https?:)?//")
            if key == "style":
                check.assertNotRegex(value, r"""(?i)url\(\s*['"]?(?:https?:)?//""")
    # La hoja del portal se incluye en la propia respuesta de Django.
    check.assertFalse(any(elements(document, "link", rel="stylesheet")))
    css = " ".join(text for style in elements(document, "style") for text in style.children)
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    check.assertNotRegex(css, r"""(?i)@import|@font-face|url\(\s*['"]?(?:https?:)?//""")
    check.assertRegex(css, r":focus-visible\s*\{[^}]*outline:\s*[1-9]\d*px solid")


def check_identity(manager, route):
    for locale, other, language, access, enter, back, logout in (
        ("es", "en", "English", "Administrar", "Entrar", "Ver investigaciones", "Salir"),
        ("en", "es", "Español", "Manage", "Sign in", "View research projects", "Sign out"),
    ):
        guest = client()

        def visit(browser, path):
            response = browser.get(path, HTTP_ACCEPT_LANGUAGE=locale)
            check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, locale))
            page = response.content.decode()
            document = parse_html(page)
            check.assertIn(("lang", locale), document.attributes)
            check_resources(document)
            header, = elements(document, "header")
            brand, = elements(header, "a", href="/")
            check.assertIn("La Horda", brand)
            check.assertTrue(any(elements(brand, "svg", **{"aria-hidden": "true"})))
            switch, = elements(header, "button", name="language", value=other, lang=other, type="submit")
            check.assertEqual(switch.children[-1], language)
            check.assertIn(language.casefold(), dict(switch.attributes)["aria-label"].casefold())
            if path == "/nueva/":
                # La vista 19 necesita enviar el borrador al cambiar de idioma.
                form, = elements(document, "form", method="post", action=path)
                check.assertEqual(dict(switch.attributes)["form"], dict(form.attributes)["id"])
                check.assertIn("formnovalidate", dict(switch.attributes))
                check.assertFalse(any(elements(document, "form", action="/idioma/")))
            else:
                check.assertEqual(urlsplit(language_destination(document)).path, path)
            signed_in = browser is manager
            access_links = [link.children for link in elements(header, "a", href="/entrar/")]
            check.assertEqual(access_links, [[access]] if not signed_in and path != "/entrar/" else [])
            check.assertEqual(any(elements(header, "a", href="/nueva/")), signed_in and path != "/nueva/")
            exits = [b.children for f in elements(header, "form", action="/salir/", method="post")
                     for b in elements(f, "button")]
            check.assertEqual(exits, [[logout]] if signed_in else [])
            return document

        for path in ("/", route):
            visit(guest, path)
            visit(manager, path)
        visit(manager, "/nueva/")
        visit(manager, "/entrar/")
        login = visit(guest, "/entrar/")
        main, = elements(login, "main", id="contenido")
        form, = elements(main, "form", method="post")
        for name, autocomplete in (("username", "username"), ("password", "current-password")):
            field, = elements(form, "input", name=name, autocomplete=autocomplete)
            check.assertTrue(any(elements(form, "label", **{"for": dict(field.attributes)["id"]})))
        button, = elements(form, "button", type="submit")
        check.assertIn(enter, button)
        home, = elements(main, "a", href="/")
        check.assertIn(back, home)
        csrf, = elements(form, "input", name="csrfmiddlewaretoken")
        invalid = guest.post("/entrar/", {"csrfmiddlewaretoken": dict(csrf.attributes)["value"]},
                             HTTP_ACCEPT_LANGUAGE=locale).content.decode()
        check.assertIn(f'<html lang="{locale}">', invalid)
        check.assertIn('role="alert"', invalid)
        error_page = parse_html(invalid)
        error_form, = elements(error_page, "form", **{"aria-describedby": "login-error"})
        alert, = elements(error_form, "p", role="alert", id="login-error")
        for name in ("username", "password"):
            field, = elements(error_form, "input", name=name)
            ref = dict(field.attributes)["aria-describedby"]
            check.assertEqual(ref, f"id_{name}_error")
            error, = elements(error_page, id=ref)
            check.assertTrue(error.children)
        wrong = guest.post("/entrar/", {"username": "ficticio", "password": "clave-de-ensayo",
                                         "csrfmiddlewaretoken": dict(csrf.attributes)["value"]},
                           HTTP_ACCEPT_LANGUAGE=locale)
        check.assertEqual(wrong.status_code, 200)
        check.assertNotIn("clave-de-ensayo", wrong.content.decode())
        rejected, = elements(parse_html(wrong.content.decode()), "p", role="alert", id="login-error")
        check.assertEqual(rejected.children, alert.children)
        redirect = submit(guest, "/idioma/", dict(language=other, next=language_destination(login)))
        check.assertEqual((redirect.status_code, redirect.url), (302, "/entrar/"))
        check.assertEqual(guest.get(redirect.url).headers["Content-Language"], other)


def check_historical_network(html):
    check.assertNotRegex(html, r"sesion-|session_key|study_choice|in_sample|/seguimiento/|/fuentes/")


def check_suggestion(doc, lang):
    """El boletín respalda la sugerencia, no la propuesta a la que responde."""
    item, = elements(doc, "li", id="actividad-5", **{"class": "event-ampliar"})
    quoted, = elements(item, "div", **{"class": "reply"})
    proposal, suggestion = elements(item, "p", **{"class": "statement-label"})
    check.assertEqual(proposal.children, ["Propuesta de Lira" if lang == "es" else "Lira’s proposal"])
    check.assertEqual(suggestion.children, ["Sugerencia de Vega" if lang == "es" else "Vega’s suggestion"])
    original, = elements(quoted, "p", **{"class": "muted"})
    check.assertEqual(quoted.children[:2], [proposal, original])
    check.assertEqual(original.children, ["Explorar ofertas"])
    check.assertNotIn("Boletín mensual", quoted)
    body, = elements(item, "p", **{"class": "event-body"})
    evidence, = elements(item, "p", **{"class": "evidence"})
    start = item.children.index(suggestion)
    check.assertEqual(item.children[start:start + 3], [suggestion, body, evidence])
    check.assertEqual(body.children, ["Incluir el periodo"])
    label = "Evidencia citada" if lang == "es" else "Cited evidence"
    check.assertEqual(evidence.children, [label + " · Boletín mensual"])
    for area, anchor, text in ((quoted, "propuesta-3", "Explorar ofertas"),
                               (item, "comentario-5", "Incluir el periodo")):
        link, = elements(area, "a", href="#" + anchor)
        target, = elements(doc, id=anchor)
        check.assertTrue(link.children)
        check.assertIn(text, target)


def check_network_selection(route, opening, contribution, objection, review):
    """Seguir los enlaces reales del SVG, la lista, el periodo y el selector de idioma."""
    guest = client()
    params = dict(vista="red", pregunta="P1", corte=review.sequence, buscar="campus")

    def read(**query):
        response = guest.get(route, query)
        check.assertEqual(response.status_code, 200)
        html = response.content.decode()
        check_historical_network(html)
        return parse_html(html)

    def destination(link):
        href = dict(link.attributes)["href"]
        check.assertEqual(urlsplit(href).fragment, "seleccion-red")
        return {k: v for k, (v,) in parse_qs(urlsplit(href).query).items()}

    def mark(node):
        circle, = elements(node, "circle")
        path, = elements(node, "path")
        return dict(circle.attributes)["fill"], dict(path.attributes)["d"]

    def actions(doc):
        activity, = elements(doc, "ol", **{"class": "activity"})
        return [dict(row.attributes)["class"] for row in elements(activity, "li")]

    def selected(doc):
        panel, = elements(doc, id="seleccion-red")
        return panel

    doc = read(**params)
    diagram, = elements(doc, "svg", **{"class": "social"})
    roster, = elements(doc, "ul", **{"class": "inline roster"})
    nodes, marks = {}, {}
    for entry in elements(roster, "li"):
        link, = elements(entry, "a")
        alias = link.children[0]
        vertex, = elements(diagram, "a", **{"aria-label": alias})
        check.assertEqual(destination(vertex), destination(link))
        nodes[alias] = destination(link)
        marks[alias] = mark(entry)
        check.assertEqual(mark(vertex), marks[alias])
    check.assertEqual(len(set(marks.values())), 5)
    check.assertNotIn("var(--green)", str(marks))
    check.assertEqual(len({symbol for _, symbol in marks.values()}), 5)

    bonds, = elements(doc, "ul", **{"class": "bonds"})
    pairs = {a.children[0].children[0]: destination(a) for a in elements(bonds, "a")}
    check.assertCountEqual(pairs, ["Vega → Lira", "Río → Sol", "Nadir → Sol"])
    check.assertCountEqual([destination(a) for a in elements(diagram, "a", **{"class": "bond"})],
                           pairs.values())
    person = read(**nodes["Sol"])
    check.assertEqual(actions(person), ["event-review", "event-objection", "event-contribution", "event-message"])
    check.assertIn("Modelo de prueba A", selected(person))
    check.assertNotIn("Modelo de prueba B", selected(person))
    check.assertIn("Nadir → Sol", selected(person))
    check.assertIn("Río → Sol", selected(person))
    check.assertNotIn("Vega", selected(person))
    vega = read(**pairs["Vega → Lira"])
    activity, = elements(vega, "ol", **{"class": "activity"})
    check.assertEqual(actions(vega), ["event-ampliar", "event-proposal"])
    check_suggestion(vega, "es")
    for text in ("Vega propone ampliar la propuesta de Lira.", "Explorar ofertas",
                 "Incluir el periodo", "Evidencia citada · Boletín mensual",
                 "Evidencia citada · Convocatoria pública", "Ver propuesta original", "Ver conversación"):
        check.assertIn(text, activity)

    pair = pairs["Río → Sol"]
    focused = read(**pair)
    check.assertEqual(actions(focused), ["event-objection", "event-contribution"])
    for model in ("Modelo de prueba A", "Modelo de prueba B"):
        check.assertIn(model, selected(focused))
    check.assertIn("Catálogo ficticio del campus, 2029", focused)
    check.assertEqual(parse_qs(urlsplit(language_destination(focused)).query),
                      {k: [v] for k, v in pair.items()})
    shared, = elements(focused, "input", id="share")
    check.assertEqual(urlsplit(dict(shared.attributes)["value"]).query,
                      urlsplit(language_destination(focused)).query)
    # El original anterior queda enlazado, sin computar su modelo ni su fuente en el periodo.
    recent = dict(pair, desde=str(objection.sequence))
    narrow = read(**recent)
    check.assertEqual(actions(narrow), ["event-objection"])
    check.assertIn("Original anterior al periodo", narrow)
    check.assertNotIn("Modelo de prueba A", narrow)
    check.assertNotIn("Catálogo ficticio del campus, 2029", narrow)
    check.assertIn("Modelo de prueba B", narrow)
    for previous, excluded in ((opening.sequence - 1, ("Vega", "Lira", "Calcular el coste")),
                               (contribution.sequence, ("Río", "Nadir", "Modelo de prueba B"))):
        for chosen in (pair, nodes["Río"], nodes["Vega"] if previous < opening.sequence else recent):
            older = read(**dict(chosen, corte=previous))
            for value in (*excluded, chosen.get("agente") or chosen.get("vinculo")):
                check.assertNotIn(value, str(older))
    check.assertNotIn("privado", str(read(**params, agente="privado", desde="privado")))
    for invalid in (dict(agente=["uno", "dos"]), dict(agente="uno", vinculo="dos"),
                    dict(corte=[review.sequence, opening.sequence - 1])):
        check.assertEqual(guest.get(route, dict(params, **invalid)).status_code, 404)

    # El vínculo ya existe en el instante de la objeción, antes del dictamen.
    previous = dict(recent, corte=str(objection.sequence))
    page = read(**previous)
    for lang in ("en", "es"):
        html = switch_language(guest, page, lang)
        check_historical_network(html)
        page = parse_html(html)
        check.assertEqual(parse_qs(urlsplit(language_destination(page)).query),
                          {k: [v] for k, v in previous.items()})
        check.assertEqual(actions(page), ["event-objection"])
        check.assertIn(objection.reason, page)
        check.assertNotIn("Nadir", page)

    target = language_destination(narrow)
    check.assertEqual(parse_qs(urlsplit(target).query), {k: [v] for k, v in recent.items()})
    translated = switch_language(guest, narrow, "en")
    check_historical_network(translated)
    english = parse_html(translated)
    check.assertEqual(language_destination(english), target)
    check.assertEqual(actions(english), ["event-objection"])
    check.assertEqual(mark(next(elements(english, "a", **{"aria-label": "Río"}))), marks["Río"])
    for label in ("Connection details", "Declared technology", "Replies from Río to Sol",
                  "Original posted before this period", "P1 · v1", "Spanish original"):
        check.assertIn(label, english)
    # El aporte anterior no cuenta en el periodo. Su autor sí está en el vínculo por la objeción.
    for locale in ("en", "es"):
        doc = english if locale == "en" else parse_html(switch_language(guest, english, "es"))
        activity, = elements(doc, "ol", **{"class": "activity"})
        anchor = f"publicacion-{contribution.sequence}"
        original, = elements(activity, "a", href="#" + anchor)
        check.assertEqual(urljoin(language_destination(doc), dict(original.attributes)["href"]), target + "#" + anchor)
        post, = elements(doc, "li", id=anchor)
        check.assertIn(contribution.reason, post)
        author, = elements(post, "a", **{"class": "speaker"})
        profile = destination(author)
        check.assertEqual(profile, dict(nodes["Sol"], desde=str(objection.sequence)))
        focused = read(**profile)
        check.assertIn(("lang", locale), focused.attributes)
        check.assertEqual(actions(focused), ["event-review", "event-objection"])
        check.assertNotIn("Modelo de prueba A", selected(focused))


def check_partial_verdicts(project):
    """No completar otro dictamen con datos del ensayo de Nube y Río."""
    from servidor.investigacion.acciones import append, editing, timeline

    claim = timeline(project.pk).get(kind="channel.contribution")
    with editing(project.pk) as locked:
        def review(**fields):
            return append(locked, project.root_id, kind="trial.review", actor_id="Nadir",
                          reason="Consultar la tabla de horarios.",
                          data=dict(target=claim.sequence, language="es", **fields))

        result = review(discarded="<b>9,50 EUR/h</b>", open="   ")
        pending = review(discarded=False, open="Horario <extra> de 2031")
        empty = review(discarded=["12 EUR/h"], open=10)

    for lang in ("es", "en"):
        response = client().get(f"/p/{project.pk}/", dict(pregunta="P1", vista="red", corte=empty.sequence),
                                HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(response.status_code, 200)
        activity, = elements(parse_html(response.content.decode()), "ol", **{"class": "activity"})
        check.assertEqual(len(list(elements(activity, "div", **{"class": "verdict-summary"}))), 2)
        for event, label in ((result, "Resultado simulado" if lang == "es" else "Simulated result"),
                             (pending, "Pendiente" if lang == "es" else "Pending")):
            row, = elements(activity, id=f"actividad-{event.sequence}")
            summary, = elements(row, "div", **{"class": "verdict-summary"})
            heading, = elements(summary, "strong")
            check.assertEqual(heading.children, [label])
            check.assertFalse(any(elements(summary, "b")))
            if event == result:
                amount, = elements(summary, "span", **{"class": "amount"})
                check.assertEqual(amount.children, ["9,50 EUR/h"])
                check.assertIn("<b>", summary)
            else:
                original, = elements(summary, "span", lang="es")
                check.assertEqual(original.children, [pending.data["open"]])


def exercise():
    manager, admin = administrator()
    _, project = examples(admin=admin)
    check_original_labels()
    check_identity(manager, f"/p/{project.pk}/")
    check_public_navigation(project)
    check_management_navigation(manager, project)
    check_help_language(manager, project)
    check_partial_verdicts(project)
    check_single_question()
    check_live_language(manager, project)
    check_start_language(manager, admin)


def check_single_question():
    """Con una sola pregunta el portal abre la ficha. Comprobar la forma de catálogo."""
    from django.utils.translation import ngettext, override

    for matches in (0, 1):
        for lang, label in (("es", f"{matches} de 1 pregunta"), ("en", f"{matches} of 1 question")):
            with override(lang):
                message = ngettext("%(matches)s de %(total)s pregunta", "%(matches)s de %(total)s preguntas", 1)
            check.assertEqual(message % dict(matches=matches, total=1), label)


def check_original_labels():
    """El rótulo sigue al lector. La lengua indicada corresponde al original."""
    from django.template.loader import render_to_string
    from django.utils.translation import override

    for code, es, en in (
        ("es", "Original en español", "Spanish original"),
        ("en", "Original en inglés", "English original"),
        ("und", "Texto original · Idioma sin declarar", "Original text · Language unspecified"),
    ):
        for lang, expected in (("es", es), ("en", en)):
            with override(lang):
                label = render_to_string("portal/idioma.html", {"language": code})
                check.assertEqual(label.strip(), expected)


def check_channel_numbers(route, cuts, contribution, source):
    """Mismo canal en cuatro cortes y una cita que vuelve a la publicación original."""
    from django.template.loader import render_to_string
    from django.utils.translation import override

    for total, cut in enumerate(cuts):
        browser = client()
        url = f"{route}?vista=arbol&pregunta=P1&corte={cut.sequence}"
        page = parse_html(browser.get(url, HTTP_ACCEPT_LANGUAGE="es").content.decode())
        for lang, noun in (("es", "publicación" if total == 1 else "publicaciones"),
                           ("en", "post" if total == 1 else "posts")):
            if lang == "en":
                page = parse_html(switch_language(browser, page, lang, fragment="canal"))
            check.assertEqual(language_destination(page), url)
            counter, = elements(page, id="contador-canal")
            messages, = elements(page, id="mensajes")
            check.assertEqual(len(list(elements(messages, "li", **{"class": "post wrap"}))), total)
            check.assertEqual(counter.children, [f"{total} {noun}"])
            # La actualización parcial lleva el recuento acumulado, no el tamaño del lote.
            with override(lang):
                batch = render_to_string("portal/mensajes.html", dict(batch=True, updates=route, total=total))
            listing, = elements(parse_html(batch), id="mensajes")
            check.assertEqual(dict(listing.attributes)["data-summary"], counter.children[0])

    url = f"/fuentes/{source.pk}/?mensaje={contribution.sequence}"
    browser = client()
    page = parse_html(browser.get(url, HTTP_ACCEPT_LANGUAGE="en").content.decode())
    for lang in ("es", "en"):
        page = parse_html(switch_language(browser, page, lang, fragment="original"))
        check.assertEqual(language_destination(page), url)
        original, = elements(page, id="original")
        heading, = elements(page, "h1", **{"class": "source-title"})
        check.assertEqual(heading.children, [source.citation])
        check.assertIn(source.event.text, original)
        check.assertIn("Pregunta de origen" if lang == "es" else "Original question", original)
        passage, = elements(original, "div", **{"class": "source-message"})
        check.assertEqual(passage.children, [source.passage])
        check.assertIn(source.public_credit, original)
        check.assertTrue(any(elements(page, "a", href=f"{route}?pregunta=P1#publicacion-{contribution.sequence}")))


def check_public_navigation(project):
    """Recorrer la muestra de tarifas como visitante, sin depender de una sesión administrativa."""
    from pruebas.valoracion_case import check_share
    from servidor.investigacion.acciones import timeline
    from servidor.administracion.models import PublicSource

    guest = client()
    route = f"/p/{project.pk}/"
    rows = timeline(project.pk)
    root_history = rows.filter(event_id=project.root_id)
    opening = root_history.get(kind="round.reveal")
    note = rows.get(kind="channel.message")
    contribution = rows.get(kind="channel.contribution")
    objection = rows.get(kind="channel.objection")
    review = rows.get(kind="trial.review")
    request = rows.get(kind="help.request")
    title = "How much does it cost to share the campus room?"
    original = project.root.text

    def language(page, locale, expected):
        document = parse_html(page)
        destination = language_destination(document)
        check.assertEqual(urlsplit(destination).path, route)
        check.assertEqual(parse_qs(urlsplit(destination).query), {k: [str(v)] for k, v in expected.items()})
        return switch_language(guest, document, locale)

    check.assertEqual(guest.post("/idioma/", {"language": "en"}).status_code, 403)
    views = ("arbol", "mapa", "lista", "red")
    params = dict(pregunta="P23", estado="help", buscar="Coste", zoom="detalle", corte=request.sequence)
    stamp = date(request.occurred_at, "Y-m-d H:i:s")
    page = guest.get(route, dict(params, vista=views[0], nota="campo-privado")).content.decode()
    for view, following in zip(views, (*views[1:], views[0])):
        for locale in ("es", "en"):
            early = client().get(route, {"vista": view, "corte": opening.sequence - 1},
                                 HTTP_ACCEPT_LANGUAGE=locale)
            check.assertEqual((early.status_code, early.headers["Content-Language"]), (200, locale))
            for hidden in (title, "Vega", "Lira", "Equipo del campus", "Río", "Nadir", "/seguimiento/", "sesion-"):
                check.assertNotIn(hidden, early.content.decode())
        query = dict(params, vista=view)
        check.assertNotIn("campo-privado", page)
        english = language(page, "en", query)
        for label in (title, original, "Human assistance", "Read the Spanish original",
                      "How much does it cost to use the venue per year?", "P23 · v1",
                      "¿Qué coste anual tiene el uso de la sede?", "1 match ·", "H04"):
            check.assertIn(label, english)
        check.assertNotIn("Nadir", english)
        spanish = language(english, "es", query)
        check.assertIn(original, spanish)
        check.assertIn("1 coincidencia ·", spanish)
        check.assertNotIn(title, spanish)
        if view == "lista":
            # Una coincidencia, pero el sustantivo corresponde a las cinco preguntas.
            check.assertIn("<strong>1 de 5 preguntas</strong>", spanish)
            check.assertIn("<strong>1 of 5 questions</strong>", english)
        for html, label in ((spanish, "Bloqueada"), (english, "Blocked")):
            document = parse_html(html)
            selected, = elements(document, "aside", id="ficha")
            check.assertIn("P23 · v1", selected)
            state, = elements(selected, "span", **{"class": "blocked flag"})
            check.assertIn(label, state)
            symbol, = elements(state, "b")
            check.assertEqual(symbol.children, ["[#]"])
            history, = elements(document, "select", id="corte")
            active, = elements(history, "option", selected=None)
            check.assertEqual(dict(active.attributes)["value"], str(request.sequence))
            check.assertEqual(active.children, [f"{request.sequence} · {stamp}"])
            current, = elements(document, "a", **{"aria-current": "page"})
            check.assertEqual(parse_qs(urlsplit(dict(current.attributes)["href"]).query)["vista"], [view])
            modes, = elements(document, "div", **{"class": "modes"})
            links = {}
            for link in elements(modes, "a"):
                href = dict(link.attributes)["href"]
                target = urlsplit(urljoin(route, href))
                check.assertEqual((target.path, target.fragment), (route, "explorar"))
                mode, = parse_qs(target.query)["vista"]
                check.assertNotIn(mode, links)
                check.assertEqual(parse_qs(target.query), {k: [str(v)] for k, v in dict(params, vista=mode).items()})
                links[mode] = href
            check.assertEqual(set(links), set(views))
        page = guest.get(urljoin(route, links[following])).content.decode()
    check.assertEqual(parse_qs(urlsplit(language_destination(parse_html(page))).query),
                      {k: [str(v)] for k, v in dict(params, vista=views[0]).items()})

    guest = client()
    english_reader = client()

    def network(number, **params):
        pages = {}
        for lang, reader in (("en", english_reader), ("es", guest)):
            response = reader.get(route, {"corte": number, "vista": "red", **params}, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, lang))
            html = response.content.decode()
            check_historical_network(html)
            ids = re.findall(r'\sid="([^"]+)"', html)
            check.assertEqual(len(ids), len(set(ids)))
            for link in re.findall('href="#([^"]+)"', html):
                check.assertIn(link, ids)
            pages[lang] = html
        return pages

    secret = network(opening.sequence - 1)
    public = network(opening.sequence)
    visible = network(note.sequence)
    contributed = network(contribution.sequence)
    contested = network(objection.sequence)
    checked = network(review.sequence)
    check_network_selection(route, opening, contribution, objection, review)
    early = rows.filter(kind="round.comment", event__question_id="P23").get()
    filtered = network(early.sequence, pregunta="P23", estado="help", buscar="Coste")
    for lang in ("es", "en"):
        for word in ("Vega", "Lira", "Calcular el coste", "Calculate the total cost", "Equipo del campus", "Nadir"):
            check.assertNotIn(word, secret[lang])
        for word in ("Vega", "Lira", "Calcular el coste"):
            check.assertIn(word, public[lang])
        check.assertNotIn("Incluir el periodo", public[lang])
        check.assertIn("Equipo del campus", visible[lang])
        check.assertNotIn(contribution.reason, visible[lang])
        check.assertNotIn("Río", contributed[lang])
        event, = elements(parse_html(contributed[lang]), "li", **{"class": "event-contribution"})
        check.assertIn("Sol", event)
        check.assertIn("El último importe publicado fue de 12 euros.", event)
        check.assertIn("Río", contested[lang])
        check.assertNotIn("Nadir", contested[lang])
        check.assertIn("Nadir", checked[lang])
        check.assertIn(review.reason, checked[lang])
        check.assertIn("0 coincidencias" if lang == "es" else "0 matches", filtered[lang])
        check.assertIn("Cronología" if lang == "es" else "Timeline", filtered[lang])

    english = language(checked["es"], "en", dict(vista="red", pregunta="P1", corte=review.sequence))
    for word in ("Agent network", "Timeline", "Simulated verdict", "Contribution", "Spanish original",
                 'lang="es"', "Nadir", "Río", "Equipo del campus"):
        check.assertIn(word, english)
    source = PublicSource.objects.get(event_id=project.root_id)
    check_channel_numbers(route, (opening, note, contribution, objection), contribution, source)
    joined = rows.get(sequence=note.data["join_sequence"])
    tracking = f"{route}seguimiento/{joined.pk}/"
    for url in ("/", f"/fuentes/{source.pk}/"):
        page = guest.get(url).content.decode()
        check.assertIn(title, page)
        if url != "/":
            check.assertIn(original, page)
            check.assertIn("Equipo del campus", page)
    guest = client()
    guest.defaults["HTTP_ACCEPT_LANGUAGE"] = "en"
    document = parse_html(guest.get(tracking).content.decode())
    for locale, label, question, other in (("en", "Tracking", title, "es"), ("es", "Seguimiento", original, "en")):
        check_page(document, locale, f"{label} · Sol · P1 v1",
                   "Seguimiento del aporte de Sol" if locale == "es" else "Tracking Sol’s contribution")
        context, = elements(document, "a", href=route + "?pregunta=P1#ficha")
        check.assertEqual(context.children, [question])
        check.assertIn("Equipo del campus", document)
        check.assertEqual(language_destination(document), tracking)
        check_share(document, tracking, locale)
        if locale == "en":
            details, = elements(document, "details", **{"class": "original wrap"})
            text, = elements(details, "p", lang="es")
            check.assertEqual(text.children, [original])
        document = parse_html(switch_language(guest, document, other))
    check.assertIn("P17", guest.get(route, {"buscar": "hourly rate"}).content.decode())
    for html, labels in ((checked["es"], ("Aporte con fuente", "Objeción", "Dictamen simulado")),
                         (english, ("Contribution with a source", "Objection", "Simulated verdict"))):
        document = parse_html(html)
        check_suggestion(document, dict(document.attributes)["lang"])
        # Este otro ensayo de P1 revisa a Sol sin descartar una estimación ni citar a Río.
        check.assertFalse(any(elements(document, "div", **{"class": "verdict-summary"})))
        roster, = elements(document, "ul", **{"class": "inline roster"})
        authors = [a.children[0] for a in elements(roster, "a")]
        check.assertCountEqual(authors, ["Vega", "Lira", "Sol", "Río", "Nadir"])
        for action, actor, label in zip(("contribution", "objection", "review"), ("Sol", "Río", "Nadir"), labels):
            event, = elements(document, "li", **{"class": f"event-{action}"})
            author, = elements(event, "strong")
            check.assertEqual(author.children, [actor])
            check.assertTrue(any(span.children == [label] for span in elements(event, "span")))
    print(f"{len(views)} vistas · 2 idiomas · {len(authors)} autores · P23 y corte conservados")


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise()
