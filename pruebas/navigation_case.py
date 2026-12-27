"""La misma pregunta en cada modo, antes y después de abrir el debate."""
from html import unescape
from pathlib import Path
import re
import sys
from types import SimpleNamespace
from urllib.parse import parse_qs, urljoin, urlsplit
from uuid import uuid4

from django.test.html import parse_html

from pruebas.salas import QUOTE_FORECAST, examples
from pruebas.idioma_case import elements, language_destination, switch_language
from pruebas.portal_case import check, client, setup, submit


def check_explorer(guest, path, opening_event):
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.models import PublicSource

    opening = opening_event.sequence

    def visit(params, locale="es"):
        response = guest.get(path, params, HTTP_ACCEPT_LANGUAGE=locale)
        check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, locale))
        return parse_html(response.content.decode())

    def modes(doc, labels, active):
        selector, = elements(doc, "div", **{"class": "modes"})
        links = [(a.children[0], dict(a.attributes)) for a in elements(selector, "a")]
        check.assertEqual([label for label, _ in links], labels)
        check.assertEqual([label for label, a in links if a.get("aria-current") == "page"], [active])
        return {label: a["href"] for label, a in links}

    # Una pregunta en el corte, incluso desde un enlace al mapa o la lista.
    for locale, labels in (("es", ["Ficha", "Red"]), ("en", ["Overview", "Network"])):
        for view in ("arbol", "mapa", "lista", "red"):
            params = dict(vista=view, corte=opening - 1, pregunta="P1")
            early = visit(params, locale)
            check.assertFalse(any(elements(early, **{"class": "modes"})))
            check.assertFalse(any(elements(early, "svg", **{"class": "social"})))
            params["corte"] = opening
            visible = visit(params, locale)
            for doc in (early, visible):
                check.assertTrue(any(elements(doc, id="ficha")))
                check.assertTrue(any(elements(doc, "select", id="corte")))
                check.assertFalse(any(elements(doc, "input", name="buscar")))
                check.assertFalse(any(elements(doc, "select", name="estado")))
                check.assertFalse(any(elements(doc, "span", **{"class": "code"})))
                check.assertFalse(any(elements(doc, **{"class": "inline scale"})))
                check.assertFalse(any(elements(doc, **{"class": "sources"})))
                check.assertNotIn("/fuentes/", str(doc))
            links = modes(visible, labels, labels[1] if view == "red" else labels[0])
            for label, href in links.items():
                target = guest.get(urljoin(path, href), HTTP_ACCEPT_LANGUAGE=locale).content.decode()
                check.assertIn("P1 · v1", target)
                check.assertEqual('class="network wrap"' in target, label == labels[1])
                saved = parse_qs(urlsplit(language_destination(parse_html(target))).query)
                check.assertEqual((saved["corte"], saved["pregunta"]), ([str(opening)], ["P1"]))

    first = PublicSource.objects.get(event_id=opening_event.event_id)
    # El sufijo, fuera de los primeros 120 caracteres, distingue los anexos.
    items = [first]
    for suffix in ("A", "B"):
        items.append(submit_source(project_id=opening_event.project_id, event_id=first.event_id,
                                   contribution_id=uuid4(), citation="X" * 1999 + suffix,
                                   passage="Pasaje ficticio", credit_mode="named", public_credit="Y" * 80))
    expected = {f"/fuentes/{item.pk}/": item for item in items}
    labels = ["Árbol", "Mapa", "Lista", "Red"]
    for view, active, panels in (("arbol", "Árbol", [True, True]), ("mapa", "Mapa", [False, False]),
                                 ("lista", "Lista", [True, False]), ("red", "Red", [False, False])):
        doc = visit(dict(vista=view, buscar="campus", estado="working"))
        check.assertIn("1 coincidencia ·", doc)
        check.assertTrue(any(elements(doc, **{"data-mode": view})))
        modes(doc, labels, active)
        context = [dict(d.attributes) for d in elements(doc, "details")
                   if any(elements(d, id="canal")) or any(elements(d, id="debate"))]
        check.assertEqual(["open" in d for d in context], panels)
        sources, = elements(doc, "details", **{"class": "sources"})
        check.assertNotIn("open", dict(sources.attributes))
        summary, = elements(sources, "summary")
        check.assertIn("Fuentes recibidas", summary)
        counter, = elements(summary, "span", **{"class": "tag"})
        links = list(elements(sources, "a"))
        check.assertEqual(counter.children, [str(len(links))])
        check.assertCountEqual([dict(a.attributes)["href"] for a in links], expected.keys())
        for a in links:
            item = expected[dict(a.attributes)["href"]]
            label, = elements(a, "strong")
            check.assertEqual(label.children, [item.citation])
            question, = elements(a, "span", **{"class": "eyebrow"})
            check.assertEqual(question.children, [f"{item.event.question_id} · v{item.event.version}"])
            if item.public_credit:
                credit, = elements(a, "span", **{"class": "muted"})
                check.assertEqual(credit.children, [item.public_credit])
        channel, = elements(doc, id="canal")
        source_link, = [dict(a.attributes)["href"] for a in elements(channel, "a")
                        if dict(a.attributes).get("href", "").startswith(f"/fuentes/{first.pk}/?mensaje=")]
        number = parse_qs(urlsplit(source_link).query)["mensaje"][0]
        check.assertTrue(any(elements(channel, id=f"publicacion-{number}")))
    for url, item in expected.items():
        page = guest.get(url).content.decode()
        for value in (item.citation, item.public_credit, item.passage):
            check.assertIn(value, page)


def check_coverage(project):
    # Una hoja confirmada y el proyecto con síntesis provisional tienen el mismo porcentaje.
    browser = client()
    path = f"/p/{project.pk}/"
    query = dict(vista="mapa", pregunta="P17", estado="confirmed", buscar="tarifa", zoom="detalle")
    doc = parse_html(browser.get(path, query).content.decode())
    for locale, total, branch, coverage, pending, confirmed in (
        ("es", "4 de 4 preguntas atómicas resueltas", "1 de 1 pregunta atómica resuelta",
         "Cobertura", "Resultado provisional", "Resuelta"),
        ("en", "4 of 4 atomic questions resolved", "1 of 1 atomic question resolved",
         "Coverage", "Provisional result", "Resolved"),
    ):
        if locale == "en":
            destination = language_destination(doc)
            check.assertEqual(parse_qs(urlsplit(destination).query), {k: [v] for k, v in query.items()})
            redirect = submit(browser, "/idioma/", dict(language=locale, next=destination))
            check.assertEqual((redirect.status_code, redirect.url), (302, destination))
            doc = parse_html(browser.get(redirect.url).content.decode())
        metrics, = elements(doc, "div", **{"class": "metrics"})
        check.assertIn(total + " · 100 %", metrics)
        state, = elements(metrics, "span", **{"class": "flag provisional"})
        check.assertIn("[P]", state)
        check.assertIn(pending, state)
        selected, = elements(doc, id="ficha")
        check.assertIn("P17 · v1", selected)
        check.assertIn(coverage + " · P17", selected)
        check.assertIn(branch, selected)
        state, = elements(selected, "span", **{"class": "confirmed flag"})
        check.assertIn("[+]", state)
        check.assertIn(confirmed, state)
        if locale == "en":
            original, = elements(selected, "details", **{"class": "original wrap"})
            check.assertIn("¿Cuál es la tarifa por hora?", original)


def check_review_status(complete, waiting):
    """El estado de la pregunta y la revisión de su resultado pueden coexistir."""
    guest = client()
    for project, code, symbols in ((complete, "P1", ["[P]", "[?]"]), (waiting, "P30", ["[?]"])):
        for locale, label, result_label in (("es", "En revisión", "Resultado en revisión"),
                                             ("en", "Under review", "Result under review")):
            for view in ("arbol", "mapa", "lista"):
                page = guest.get(f"/p/{project.pk}/", dict(vista=view, pregunta=code),
                                 HTTP_ACCEPT_LANGUAGE=locale)
                check.assertEqual((page.status_code, page.headers["Content-Language"]), (200, locale))
                doc = parse_html(page.content.decode())
                browser, = elements(doc, id="resultados")
                if view == "lista":
                    item, = [row for row in elements(browser, "tr") if any(elements(row, id="fila"))]
                else:
                    item, = elements(browser, "a", **{"class": "node wrap", "aria-current": "true"})
                check.assertEqual([b.children[0] for b in elements(item, "b")], symbols)
                check.assertIn(result_label if len(symbols) == 2 else label, item)
                # La ficha distingue la cabecera de la validación del resultado.
                sheet, = elements(doc, id="ficha")
                heading, = elements(sheet, **{"class": "question"})
                validation, = elements(sheet, "dl", **{"class": "indicators"})
                check.assertIn(symbols[0], heading)
                check.assertIn("[?]", validation)
                check.assertIn(label, validation)


def check_comparison_history(admin):
    """Vista 14. Recorrer los movimientos del ejemplo de tarifas desde la ficha de P31."""
    from django.db import transaction
    from pruebas.correccion_case import exercise as tariffs
    from pruebas.paginacion_case import href, one, query
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.navegacion import navigation, public_cut

    project, _, _ = tariffs(admin=admin, visible=True)
    path = f"/p/{project.pk}/"
    records = timeline(project.pk)
    before = records.count()
    dates = public_cut(project, {})[1]
    check.assertEqual(list(dates), [1, 2, 3, 4, 5, *range(8, 18), 20, 21, 22, 39, 43, 49])
    check_brief_reference(project, dates)
    check_branch_origin(project, dates)
    guest = client()
    params = dict(vista="arbol", pregunta="P31", buscar="P31")

    def read(url=path, **fields):
        response = guest.get(urljoin(path, url), fields or None, HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, lang))
        return parse_html(response.content.decode())

    def follow(page):
        original = one(one(page, id="movimiento"), "a")
        target = href(original)
        doc = read(target)
        one(doc, id=urlsplit(target).fragment)
        return query(target), doc

    for lang, publication, objection, reopening, working, reviewing in (
        ("es", "Se publicó la comparación provisional", "Se cuestionó el precio de B",
         "Se reabrieron P30 y P31", "Pregunta en investigación", "Resultado en revisión"),
        ("en", "The provisional comparison was published", "The price of B was challenged",
         "P30 and P31 were reopened", "Question under investigation", "Result under review"),
    ):
        live = read(**params)
        check.assertFalse(any(elements(live, id="movimiento")))
        menu = one(live, "form", **{"class": "movements"})
        fields = {dict(i.attributes)["name"]: dict(i.attributes)["value"] for i in elements(menu, "input")}
        check.assertEqual(fields, params)
        buttons = {int(dict(b.attributes)["value"]): b for b in elements(menu, "button", name="corte")}
        check.assertEqual(list(buttons), list(reversed(dates)))
        for number, button in buttons.items():
            check.assertRegex(button.children[0], rf"^{number} · \S")
            check.assertIn(dates[number].strftime("%Y-%m-%d %H:%M:%S UTC"), one(button, "time"))
            check.assertNotIn("Movimiento público", button)
            check.assertNotIn("Public event", button)
        for n, title in ((39, publication), (43, objection), (49, reopening)):
            check.assertEqual(buttons[n].children[0], f"{n} · {title}")

        page = read(**fields, corte=49)
        check.assertIn("49 · " + reopening, one(page, id="movimiento"))
        check.assertIn("43 · " + objection, one(page, id="movimiento"))
        check.assertIn("P31 · v1", one(page, id="ficha"))
        check.assertEqual(dict(one(page, "button", **{"aria-current": "step"}).attributes)["value"], "49")
        for view in ("arbol", "mapa", "lista"):
            doc = read(**dict(params, vista=view, corte=49))
            browser = one(doc, id="resultados")
            if view == "lista":
                node, = [tr for tr in elements(browser, "tr") if any(elements(tr, id="fila"))]
            else:
                node = one(browser, "a", **{"class": "node wrap", "aria-current": "true"})
            for css, symbol, label in (("flag working", "[~]", working), ("flag review", "[?]", reviewing)):
                flag = one(node, "span", **{"class": css})
                check.assertEqual(one(flag, "b").children, [symbol])
                check.assertIn(label, flag)
        for n, hidden in ((43, reopening), (39, objection)):
            target, page = follow(page)
            check.assertEqual(target, {k: [v] for k, v in dict(params, corte=str(n)).items()})
            check.assertNotIn(hidden, str(page))
            check.assertIn(buttons[n].children[0], one(page, id="movimiento"))
        # La edición cita la objeción 22 sobre la unidad, distinta de la del precio.
        check.assertIn("Objeción sobre la unidad" if lang == "es" else "Objection to the billing unit",
                       one(page, id="movimiento"))
        target, original = follow(page)
        check.assertEqual((target["corte"], target["pregunta"]), (["22"], ["P30"]))
        check.assertIn("Corregir la unidad", one(original, id="publicacion-22"))
        # El aporte y su mensaje tienen referencias propias.
        for start, destination, anchor in ((22, 21, "publicacion-21"), (21, 20, "publicacion-20"),
                                           (17, 17, "decision-17"), (12, 12, "propuesta-10")):
            page = read(**params, corte=start)
            link = one(one(page, id="movimiento"), "a")
            check.assertEqual(urlsplit(href(link)).fragment, anchor)
            target, _ = follow(page)
            check.assertEqual((target["corte"], target["pregunta"]), ([str(destination)], ["P30"]))
        for start in (9, 13):
            target, source = follow(read(**params, corte=start))
            check.assertEqual((target["corte"], target["pregunta"]), (["8"], ["P1"]))
            one(source, id="decision-8")
        # La máscara aleatoria del formulario de idioma puede contener «P17».
        # Conservar el resto del HTML, incluidos los destinos de navegación.
        first = re.sub(r'(<input name="csrfmiddlewaretoken" type="hidden" value=")[A-Za-z0-9]{64}(">)',
                       r'\1\2', str(read(corte=1)))
        for hidden in ("P31", "P30", "Vega", "P17", objection, reopening, publication):
            check.assertNotIn(hidden, first)
    for n in (6, 7, 18, 37, 38, 40, 41, 42, 44, 47, 48):
        check.assertEqual(guest.get(path, dict(corte=n)).status_code, 404)
    check.assertEqual(submit(guest, path + "?corte=49", {"pregunta": "P31"}).status_code, 405)
    check.assertEqual(records.count(), before)

    # Una objeción más reciente de otra edición no sustituye la cita del
    # precio. Sin fase pública de revisión de esa edición no hay enlace.
    with editing(project.pk) as locked:
        def phase(name, edition):
            row = append(locked, project.root_id, kind="trial.result", actor_id="muestra",
                         reason="Motivo no publicable", data=dict(state="working", reviewing=True,
                         comparison=dict(phase=name, edition=edition)))
            return navigation(project, {"corte": str(row.sequence)})["movement_reference"]

        original = records.get(sequence=49).data["comparison"]["edition"]
        check.assertIsNone(phase("review", "a" * 64))
        check.assertEqual(phase("reopen", original)["sequence"], 43)
        check.assertIsNone(phase("reopen", "b" * 64))
        transaction.set_rollback(True)


def check_brief_reference(project, dates):
    """La causa fuera de las opciones conserva su referencia pública."""
    from servidor.investigacion.movimientos import movements

    cut, cause = 39, 22
    complete, heading, cited = movements(project, dates, dates, cut, historical=True)
    check.assertEqual((cited["sequence"], cited["anchor"], cited["question"]),
                      (cause, f"publicacion-{cause}", "P30"))
    options = {n: at for n, at in dates.items() if n != cause}
    visible, title, reference = movements(project, dates, options, cut, historical=True)
    check.assertEqual(visible, [step for step in complete if step[0] != cause])
    check.assertTrue(all(n <= cut for n, _, _ in visible))
    check.assertEqual(title, heading)
    check.assertEqual(reference, cited)
    check.assertEqual(reference["title"], next(label for n, label, _ in complete if n == cause))
    _, _, fallback = movements(project, options, options, cut, historical=True)
    check.assertEqual((fallback["sequence"], fallback["anchor"]), (cut, "comparacion"))
    check.assertIsNone(movements(project, dates, options, cut, historical=False)[2])


def check_branch_origin(project, dates):
    """La división pública crea la versión de la hija tras el alta interna de la ronda."""
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.movimientos import movements

    records = timeline(project.pk)
    division = records.get(sequence=8, kind="tree.decision", data__decision="split")
    children = {child["event_id"] for child in division.data["children"]}
    for cut in (9, 13):
        row = records.get(sequence=cut, kind="round.initial")
        check.assertIn(row.event_id, children)
        start = records.get(kind="round.start", event_id=row.event_id)
        check.assertNotIn(start.sequence, dates)
        check.assertEqual(start.data["visible_from"], division.sequence)
        _, _, reference = movements(project, dates, dates, cut, historical=True)
        check.assertEqual((reference["sequence"], reference["anchor"], reference["question"]),
                          (8, "decision-8", "P1"))
        without_split = {n: at for n, at in dates.items() if n != division.sequence}
        _, _, fallback = movements(project, without_split, without_split, cut, historical=True)
        check.assertEqual((fallback["sequence"], fallback["anchor"]), (cut, "debate"))


def check_merge_reference(project):
    """El motivo de la fusión conserva su corte y destino tras otro cambio en P23."""
    from django.db import transaction
    from django.utils.translation import gettext
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.grafo import snapshot
    from servidor.investigacion.movimientos import movements
    from servidor.investigacion.navegacion import public_cut

    cut = timeline(project.pk).get(kind="tree.merge").sequence
    dates = public_cut(project, {})[1]
    check.assertIn(cut, dates)
    _, heading, first = movements(project, dates, dates, cut, historical=True)
    check.assertEqual((first["sequence"], first["anchor"], first["question"]),
                      (cut, f"fusion-{cut}", "P23"))
    check.assertEqual(first["label"], gettext("Ver motivo de la fusión"))
    check.assertIn("P31", heading)
    check.assertIn("P23", heading)
    with transaction.atomic():
        event = snapshot(project.pk).nodes["P23"]["event_id"]
        with editing(project.pk) as locked:
            second = append(locked, event, kind="trial.translation", actor_id="muestra",
                            reason="Ensayo posterior sobre la rama destino",
                            data=dict(original="es", language="en", text="Annual cost of the venue"))
        check.assertLess(cut, second.sequence)
        extended = public_cut(project, {})[1]
        check.assertIn(second.sequence, extended)
        brief = {n: at for n, at in extended.items() if n <= cut}
        for options in (extended, brief):
            _, later_heading, again = movements(project, extended, options, cut, historical=True)
            check.assertEqual(again, first)
            check.assertEqual(later_heading, heading)
        page = client().get(f"/p/{project.pk}/", dict(vista="arbol", pregunta="P31", corte=cut))
        check.assertEqual(page.status_code, 200)
        doc = parse_html(page.content.decode())
        check.assertIn("La misma cuenta anual", str(doc))
        check.assertNotIn("Annual cost of the venue", str(doc))
        movement, = elements(doc, id="movimiento")
        link, = elements(movement, "a")
        target = urlsplit(dict(link.attributes)["href"])
        check.assertEqual(target.fragment, f"fusion-{cut}")
        saved = parse_qs(target.query)
        check.assertEqual((saved["corte"], saved["pregunta"]), ([str(cut)], ["P23"]))
        transaction.set_rollback(True)


def check_present(project, cut):
    """Volver desde antes de la fusión sin codificar el alias futuro en el HTML."""
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.history import record_version

    path = f"/p/{project.pk}/"
    # La activación sigue vinculada a P1 v1. Registrar otra versión no la publica.
    future = record_version(project_id=project.pk, event_id=uuid4().hex, question_id="P1",
                            version=2, text="Pregunta posterior", author_id="equipo",
                            origin="Ensayo", rule_id="posterior", rule_version=87,
                            reason="Comprobar el aislamiento de la cabecera")
    with editing(project.pk) as locked:
        append(locked, project.root_id, kind="trial.translation", actor_id="muestra",
               reason="Traducción posterior del mismo original",
               data=dict(original="es", language="en", text="Updated campus question"))

    for question, current in (("P23", "P23"), ("P31", "P23")):
        for view in ("arbol", "mapa", "lista", "red"):
            guest = client()
            params = dict(vista=view, pregunta=question, buscar="COSTE", estado="help", zoom="detalle")
            historic = dict(params, corte=str(cut), historial="todo")
            response = guest.get(path, dict(historic, pagina=7, otro="descartar"))
            for locale, back, title, notice in (
                ("es", "Volver al presente", project.root.text, "La selección cambió"),
                ("en", "Return to the present", "How much does it cost to share the campus room?",
                 "The selection changed"),
            ):
                check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, locale))
                doc = parse_html(response.content.decode())
                check.assertEqual(dict(doc.attributes)["lang"], locale)
                heading, = elements(doc, "h1")
                check.assertEqual(heading.children, [title])
                header, = elements(doc, "span", **{"class": "eyebrow wrap"})
                check.assertIn(f"#{project.pk} · P1 · v1", header)
                for hidden in (future.text, "Posterior · v87", future.pk, "Updated campus question",
                               "La misma cuenta anual", "H997", "descartar"):
                    check.assertNotIn(hidden, str(doc))
                sheet, = elements(doc, id="ficha")
                check.assertIn(f"{question} · v1", sheet)
                status, = elements(sheet, "a", href="#tiempo")
                check.assertIn(f"Historial · Corte {cut} · Solo lectura" if locale == "es" else
                               f"History · Snapshot {cut} · Read-only", status)
                check.assertTrue(any(elements(doc, "summary", id="tiempo")))
                check.assertFalse(any(elements(doc, **{"class": "sources"})))
                controls, = elements(doc, **{"class": "history-controls"})
                moment, = elements(controls, "form", **{"class": "box"}, action="#explorar")
                kept = [dict(field.attributes) for field in elements(moment, "input", type="hidden")]
                check.assertCountEqual([(f["name"], f["value"]) for f in kept], params.items())
                note, = elements(doc, **{"class": "history-note"})
                form, = elements(controls, "form", id="presente", method="get", action="#explorar")
                above, = elements(form, "button", type="submit")
                below, = elements(note, "button", type="submit", form="presente")
                check.assertEqual([b for b in elements(doc, "button") if back in b], [above, below])
                fields = [dict(field.attributes) for field in elements(form, "input", type="hidden")]
                check.assertCountEqual([(f["name"], f["value"]) for f in fields], params.items())
                for button in (above, below):
                    check.assertFalse({"name", "disabled", "formaction", "formmethod"} &
                                      dict(button.attributes).keys())
                    live = guest.get(path, {f["name"]: f["value"] for f in fields})
                    check.assertEqual((live.status_code, live.headers["Content-Language"]), (200, locale))
                    now = parse_html(live.content.decode())
                    check.assertIn(f"{current} · v1", next(elements(now, id="ficha")))
                    check.assertFalse(any(elements(now, id="presente")))
                    check.assertFalse(any(elements(now, **{"class": "history-status"})))
                    check.assertEqual(parse_qs(urlsplit(language_destination(now)).query),
                                      {k: [v] for k, v in dict(params, pregunta=current).items()})
                    check.assertEqual(notice in str(now), question != current)
                    if locale == "en":
                        check.assertIn("Updated campus question", now)
                if locale == "es":
                    destination = language_destination(doc)
                    check.assertEqual(parse_qs(urlsplit(destination).query),
                                      {k: [v] for k, v in historic.items()})
                    redirect = submit(guest, "/idioma/", dict(language="en", next=destination))
                    check.assertEqual(redirect.url, destination)
                    response = guest.get(redirect.url)


def check_translated_branch(admin):
    """Un filtro por la traducción sigue encontrando la rama al cambiar de idioma."""
    from pruebas.structure_case import child, debate
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.estructura import decide

    project = activate(user=admin, question="When is the room available?")
    options, *_ = debate(project, project.root_id, "Comparar horarios")
    original = "Which time slot is free?"
    split = decide(project.pk, project.root_id, **options, children=[
        child("P2", original, "Comprobar el horario"), child("P3", "Which day?", "Verificar el día"),
    ])
    event = split.data["children"][0]["event_id"]
    with editing(project.pk) as locked:
        def translate(language, text):
            return append(locked, event, kind="trial.translation", actor_id="muestra",
                          reason="Ensayo bilingüe", data=dict(original="en", language=language, text=text))

        first = translate("es", "¿Qué franja está libre?")
        other = translate("fr", "Quel créneau est libre ?")
        translate("es", "¿Qué horario está disponible?")

    path = f"/p/{project.pk}/"
    for mode in ("arbol", "mapa", "lista"):
        guest = client()
        params = dict(vista=mode, pregunta="P2", buscar="franja")
        for cut in (first.sequence, other.sequence):
            query = dict(params, corte=str(cut))
            doc = parse_html(guest.get(path, query).content.decode())
            check.assertIn("1 coincidencia", doc)
            browser, = elements(doc, id="resultados")
            marker = {"data-key": "P2"} if mode == "mapa" else {"id": "fila"}
            current, = elements(browser, "a", **marker, **{"aria-current": "true"})
            check.assertIn("Original en inglés", current)
            check.assertIn("¿Qué franja está libre?", current)
            sheet, = elements(doc, id="ficha")
            details, = elements(sheet, "details", **{"class": "original wrap"})
            check.assertIn("original en inglés", str(details).lower())
            check.assertIn(original, next(elements(details, "p", lang="en")))
            check.assertNotIn("horario está disponible", str(doc))
            check.assertNotIn("créneau", str(doc))
            destination = language_destination(doc)
            check.assertEqual(parse_qs(urlsplit(destination).query), {k: [v] for k, v in query.items()})
        changed = switch_language(guest, doc, "en")
        for text in ("P2 · v1", original, "1 match ·"):
            check.assertIn(text, changed)
        translated = parse_html(changed)
        selected, = elements(translated, id="ficha")
        heading, = elements(selected, "h2", lang="en")
        check.assertEqual(heading.children, [original])
        # Al volver, la nueva traducción reemplaza la anterior, incluso en la búsqueda.
        present, = elements(translated, "form", id="presente")
        fields = [dict(field.attributes) for field in elements(present, "input")]
        target = {f["name"]: f["value"] for f in fields}
        check.assertEqual(target, params)
        live = guest.get(path, target).content.decode()
        check.assertIn("P2 · v1", live)
        check.assertIn("0 matches", live)
        check.assertIn("1 match ·", guest.get(path, dict(target, buscar="horario")).content.decode())
        spanish = switch_language(guest, parse_html(live), "es")
        check.assertIn("¿Qué horario está disponible?", spanish)
        check.assertIn("0 coincidencias", spanish)
        check.assertNotIn("¿Qué franja está libre?", spanish)


def check_moment_link(guest, href, question, cut, locale, status):
    """Abrir la versión pública de la ficha, sin recuperar controles del panel."""
    target = urlsplit(href)
    check.assertEqual(target.fragment, "ficha")
    params = parse_qs(target.query)
    check.assertEqual((params["pregunta"], params["corte"]), ([question], [str(cut)]))
    response = guest.get(href, HTTP_ACCEPT_LANGUAGE=locale)
    check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, locale))
    doc = parse_html(response.content.decode())
    sheet, = elements(doc, id="ficha")
    check.assertIn(f"{question} · v1", sheet)
    check.assertIn({"flag", status}, [set(dict(tag.attributes).get("class", "").split())
                                       for tag in elements(sheet, "span")])
    saved = parse_qs(urlsplit(language_destination(doc)).query)
    check.assertEqual((saved["corte"], saved["pregunta"]), (params["corte"], params["pregunta"]))
    check.assertNotIn("panel", saved)
    check.assertNotIn("/gestion/p/", str(doc))


def check_unknown_state(project):
    """Un estado de ensayo inválido no debe romper los demás cortes."""
    from servidor.investigacion.acciones import append, editing, timeline

    path = f"/p/{project.pk}/"
    guest = client()
    before = timeline(project.pk).last().sequence
    invalid = []
    with editing(project.pk) as locked:
        for data in ({"state": "desconocido"}, {}, {"state": []}, {"state": "confirmed"}):
            row = append(locked, project.root_id, kind="trial.result", actor_id="muestra",
                         reason="Ensayo de corrección del estado", data=data)
            if data.get("state") != "confirmed":
                invalid.append(row.sequence)
    for cut in invalid:
        check.assertEqual(guest.get(path, {"corte": cut}).status_code, 404)
    for params, symbol in (({"corte": before}, "[P]"), ({}, "[+]")):
        doc = parse_html(guest.get(path, params).content.decode())
        root, = elements(doc, "a", **{"aria-current": "true"})
        check.assertIn("P1", root)
        check.assertIn(symbol, root)


def check_finding_chain(project, admin):
    """Dos fichas de P17 comparten versión, pero no sus predicciones."""
    from django.db import transaction
    from servidor.conocimiento.hallazgos import library
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.grafo import reopen, snapshot
    from servidor.investigacion.history import record_version
    from servidor.investigacion.movimientos import movements
    from servidor.investigacion.navegacion import public_cut

    with transaction.atomic():
        event = snapshot(project.pk).nodes["P17"]["event_id"]
        with editing(project.pk) as locked:
            def add(kind, **data):
                return append(locked, event, kind=kind, actor_id="Sol", reason="Ensayo de navegación", data=data)

            first, second, idle = [
                add("finding.observation", author={"alias": "Sol"}, publisher={"alias": "Sol"},
                    payload={"period": period}) for period in ("semana-1", "semana-2", "semana-3")]
            pairs = []
            for card in (first, second):
                uid = str(card.pk)
                hypothesis = add("dispute.hypothesis", text="Se factura por turno")
                prediction = add("finding.prediction", finding_id=uid, payload={"hypothesis": hypothesis.sequence})
                trial = add("finding.test", finding_id=uid, payload={"plan": prediction.sequence}, reserved=False)
                pairs.append((trial, prediction, hypothesis))
            progress = {item["id"]: item["progress"] for item in library(project.pk, event_id=event)}
            check.assertEqual([progress[c.pk]["tests"] for c in (first, second, idle)], [1, 1, 0])
            # Inyectar citas incoherentes que el registro normal de hallazgos rechaza.
            invalid = [
                add("finding.test", finding_id=str(first.pk), payload={"plan": pairs[1][1].sequence}),
                add("finding.test", finding_id=str(second.pk), payload={"plan": pairs[0][1].sequence}),
                add("finding.test", finding_id=str(first.pk), payload={}),
                add("finding.test", finding_id=str(first.pk), payload={"plan": pairs[0][2].sequence}),
            ]
        version = record_version(project_id=project.pk, question_id="P17", event_id=uuid4().hex, version=2,
                                 text="¿Qué tarifa por hora se aplica?", author_id="Sol", origin="Ensayo",
                                 reason="Revisar tarifa", rule_id="muestra", rule_version=1)
        reopen(project.pk, user=admin, previous_event=event, event_id=version.pk, reason="Nueva tarifa")
        with editing(project.pk) as locked:
            invalid.append(append(locked, version.pk, kind="finding.test", actor_id="Sol",
                                  reason="Cita de otra versión",
                                  data=dict(finding_id=str(first.pk), payload={"plan": pairs[0][1].sequence})))
        dates = public_cut(project, {})[1]
        for trial, prediction, hypothesis in pairs:
            for row, origin, anchor in ((trial, prediction, "movimiento"),
                                        (prediction, hypothesis, f"publicacion-{hypothesis.sequence}")):
                _, _, cited = movements(project, dates, dates, row.sequence, historical=True)
                check.assertEqual((cited["sequence"], cited["anchor"], cited["question"]),
                                  (origin.sequence, anchor, "P17"))
        for row in invalid:
            _, heading, missing = movements(project, dates, dates, row.sequence, historical=True)
            check.assertIsNotNone(heading)
            check.assertIsNone(missing)
        transaction.set_rollback(True)


def check_retry_title():
    """Un identificador de reintento con forma de código de ayuda conserva la clase del envío."""
    from django.utils.translation import gettext, override
    from servidor.investigacion.movimientos import _title

    retry, token = "H04", "reintento-9f1c2d3e"
    for locale in ("es", "en"):
        with override(locale):
            for kind, template in (("channel.contribution", "Se publicó un aporte en %(question)s"),
                                   ("channel.message", "Nuevo mensaje en %(question)s")):
                row = SimpleNamespace(kind=kind, question="P17", target=None, request=retry)
                title = _title(row)
                check.assertEqual(title, gettext(template) % dict(question="P17"))
                check.assertNotIn(retry, title)
                check.assertNotEqual(title, gettext("Se pidió ayuda humana · %(request)s") % dict(request=retry))
                for fallback in ("Movimiento público", "Intervención humana"):
                    check.assertNotEqual(title, gettext(fallback))
            row = SimpleNamespace(kind="help.request", question="P17", target=None, request=retry)
            check.assertEqual(_title(row), gettext("Se pidió ayuda humana · %(request)s") % dict(request=retry))
            row.request = token
            check.assertEqual(_title(row), gettext("Intervención humana"))


def check_matches(guest, admin):
    from pruebas.arbol_sintetico import build
    from servidor.investigacion.acciones import timeline

    project = build(admin, 120)
    path = f"/p/{project.pk}/"
    params = dict(vista="lista", buscar="muestra", corte=str(timeline(project.pk).last().sequence))
    # La raíz no coincide. Las 119 hijas y descendientes empiezan en P2.
    for locale, first, second in (("es", "Página 1 de 3", "Página 2 de 3"),
                                  ("en", "Page 1 of 3", "Page 2 of 3")):
        def follow(page, question, number):
            nav, = elements(parse_html(page), "nav", **{"class": "matches"})
            href, = [dict(a.attributes)["href"] for a in elements(nav, "a") if question in a]
            check.assertEqual(urlsplit(href).fragment, "ficha")
            expected = dict(params, pregunta=question)
            check.assertEqual(parse_qs(urlsplit(href).query), {k: [v] for k, v in expected.items()})
            response = guest.get(urljoin(path, href), HTTP_ACCEPT_LANGUAGE=locale)
            check.assertEqual(response.status_code, 200)
            result = response.content.decode()
            check.assertIn(question + " · v1", result)
            check.assertIn(number, result)
            return result

        outside = guest.get(path, dict(params, pregunta="P1"), HTTP_ACCEPT_LANGUAGE=locale).content.decode()
        follow(outside, "P2", first)
        current = guest.get(path, dict(params, pregunta="P51", pagina=1), HTTP_ACCEPT_LANGUAGE=locale)
        page_two = follow(current.content.decode(), "P52", second)
        follow(page_two, "P51", first)


FORECAST = {
    "es": QUOTE_FORECAST,
    "en": ("If La Horda validates the quote and authorises its use, we can calculate the annual cost of the room. "
           "To compare alternatives, we’ll still need to confirm the discount."),
}


def check_impact(container, locale, *, history=False):
    """P23 y P31 aún esperan a P17. Solo P31 seguiría esperando tras la autorización."""
    impact, = elements(container, **{"class": "request-impact"})
    spanish = locale == "es"
    titles = {
        "P23": "¿Qué coste anual tiene el uso de la sede?" if spanish else "How much does it cost to use the venue per year?",
        "P31": "¿Qué alternativas hay?" if spanish else "What are the alternatives?",
        "P30": "¿Qué descuento está disponible?" if spanish else "What discount is available?",
    }
    check.assertEqual(impact.count("¿Qué podría avanzar" if spanish else "What could move forward"), 1)
    check.assertEqual(impact.count(FORECAST[locale]), int(not history))
    check.assertIn("¿Qué descuento" if spanish else "What discount", impact)
    if history:
        status = "Estado en este corte" if spanish else "Status at this point in time"
    else:
        status = "Estado en este momento" if spanish else "Status at this point"
    check.assertNotIn("Ya puede usar" if spanish else "Can already use", impact)
    for row, question in zip(elements(impact, "li"), ("P23", "P31"), strict=True):
        present, = elements(row, **{"class": "inline present"})
        forecast, = elements(row, **{"class": "forecast"})
        check.assertLess(row.children.index(present), row.children.index(forecast))
        check.assertIn(status, present)
        flag, = elements(present, "span", **{"class": "blocked flag"})
        check.assertIn("[#]", flag)
        check.assertIn("Bloqueada" if spanish else "Blocked", flag)
        waiting = "P17" if question == "P23" else "P17, P30"
        check.assertIn(("Espera a " if spanish else "Waiting for ") + waiting, present)
        check.assertNotIn("[#]", forecast)
        check.assertIn("Si se autoriza el uso del aporte" if spanish else "If use is authorised", forecast)
        if question == "P23":
            check.assertIn("Podría avanzar" if spanish else "Could move forward", forecast)
        else:
            check.assertIn("Seguiría esperando a" if spanish else "Would still wait for", forecast)
            check.assertEqual([a.children for a in elements(forecast, "a")], [["P30"]])
        check.assertNotIn("P17", forecast)
        for anchor in elements(row, "a"):
            code, = anchor.children
            check.assertIn(titles[code], row)
            check.assertEqual(dict(anchor.attributes)["aria-label"], f"{code} · {titles[code]}")
    return impact


def check_help_alert(doc, requests, affected, *, target="#solicitud-H04", active=False):
    """Un acceso al aviso del corte y, si hay árbol, otro al filtro completo."""
    summary, = elements(doc, **{"class": "help-summary"})
    alert, = elements(summary, "a", href=target, **{"class": "help-alert"})
    label, = elements(alert, "span", **{"class": "help-requests"})
    number, = elements(alert, "strong", **{"class": "help-affected"})
    check.assertEqual(alert.children, [label, "·", number])
    check.assertEqual((label.children, number.children), ([requests], [affected]))
    detail, = elements(summary, id="ayuda-desglose")
    check.assertEqual(dict(alert.attributes)["aria-describedby"], "ayuda-desglose")
    counts = [int(part.children[0].split()[0]) for part in elements(detail, "span")]
    check.assertEqual(sum(counts), int(affected.split()[0]))
    destination, = elements(doc, id=target[1:])
    check.assertIn(("tabindex", "-1"), destination.attributes)
    routes = list(elements(summary, "a", **{"class": "help-routes"}))
    if active is None:
        check.assertFalse(routes)
        return
    link, = routes
    check.assertIn(link, summary.children)
    check.assertTrue(any(elements(link, "svg", **{"aria-hidden": "true"})))
    attrs = dict(link.attributes)
    check.assertEqual(attrs["aria-describedby"], dict(number.attributes)["id"])
    check.assertEqual(attrs.get("aria-current"), "true" if active else None)
    check.assertEqual(urlsplit(attrs["href"]).fragment, "explorar")
    check.assertEqual(parse_qs(urlsplit(attrs["href"]).query)["estado"], ["help"])
    return attrs["href"]


def check_help_breakdown(doc, **expected):
    detail, = elements(doc, id="ayuda-desglose")
    check.assertEqual([(dict(part.attributes)["data-role"], part.children)
                       for part in elements(detail, "span")],
                      [(role, [sentence]) for role, sentence in expected.items()])
    codes = re.findall(r"\bP[0-9]+\b", str(detail))
    check.assertEqual(len(codes), len(set(codes)))


def check_quote_alert(doc, locale, *, active=False):
    if locale == "es":
        labels = "1 solicitud de ayuda humana", "4 preguntas afectadas"
        check_help_breakdown(doc, root="1 raíz (P1)", requesters="1 solicita ayuda (P17)",
                             dependents="2 dependen de la ayuda (P23, P31)")
    else:
        labels = "1 request for human help", "4 affected questions"
        check_help_breakdown(doc, root="1 root question (P1)", requesters="1 requests help (P17)",
                             dependents="2 depend on this help (P23, P31)")
    return check_help_alert(doc, *labels, active=active)


def return_to_present(guest, path, doc, params):
    """Usar los controles de la página y comprobar que solo se abandona el corte."""
    form, = elements(doc, "form", id="presente", method="get", action="#explorar")
    fields = [dict(i.attributes) for i in elements(form, "input", type="hidden")]
    check.assertCountEqual([(f["name"], f["value"]) for f in fields], params.items())
    locale = dict(doc.attributes)["lang"]
    page = guest.get(path, {f["name"]: f["value"] for f in fields}, HTTP_ACCEPT_LANGUAGE=locale)
    check.assertEqual((page.status_code, page.headers["Content-Language"]), (200, locale))
    now = parse_html(page.content.decode())
    check.assertFalse(any(elements(now, id="presente")))
    check.assertEqual(parse_qs(urlsplit(language_destination(now)).query), {k: [v] for k, v in params.items()})
    return now


def check_requesters(doc, mode, *expected):
    """Solo las preguntas con petición propia llevan [H] en los resultados."""
    browser, = elements(doc, id="resultados")
    rows = elements(browser, "tr") if mode == "lista" else elements(browser, "a", **{"class": "node wrap"})
    marked = [next(elements(row, **{"class": "code"})).children[0] for row in rows if "[H]" in row]
    check.assertCountEqual(marked, expected)


def check_hidden_request(doc, hidden):
    """Ni los campos internos ni la fecha de la petición ofrecen accesos públicos."""
    html = str(doc)
    for field in ("request_id", "attempts", "need", "action", "responsible"):
        check.assertNotIn(hidden.data[field], html)
    check.assertNotIn(hidden.actor_id, html)
    check.assertNotIn(str(hidden.pk), html)
    check.assertFalse(any(elements(doc, "option", value=str(hidden.sequence))))
    check.assertFalse(any(elements(doc, "button", name="corte", value=str(hidden.sequence))))


def check_root_request(admin):
    """La raíz solicita ayuda dos veces y hereda otra solicitud por rutas convergentes."""
    from pruebas.structure_case import split_example
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.ayuda import request_help
    from servidor.investigacion.grafo import depend

    project = activate(user=admin, question="¿Cuánto cuesta alquilar la sala?")
    path = f"/p/{project.pk}/"
    request = dict(actor_id="Sol", category="datos", public=True, attempts="Consultar el catálogo",
                   action="Indicar el periodo", responsible="Equipo")
    first = request_help(project.pk, project.root_id, request_id="H01", need="la fecha de apertura.", **request)
    split = split_example(project)
    request_help(project.pk, project.root_id, request_id="H02", need="la fecha de cierre.", **request)
    guest = client()
    for locale, singular, plural, affected, description in (
        ("es", "1 solicitud de ayuda humana", "2 solicitudes de ayuda humana",
         "1 pregunta afectada", "1 solicita ayuda (P1, pregunta raíz)"),
        ("en", "1 request for human help", "2 requests for human help",
         "1 affected question", "1 requests help (P1, root question)"),
    ):
        guest.defaults["HTTP_ACCEPT_LANGUAGE"] = locale
        single = parse_html(guest.get(path, dict(corte=first.sequence)).content.decode())
        check_help_alert(single, singular, affected, target="#solicitud-H01", active=None)
        check_help_breakdown(single, requesters=description)
        page = parse_html(guest.get(path, dict(vista="lista", pregunta="P17")).content.decode())
        routes = check_help_alert(page, plural, affected, target="#ayuda")
        check_help_breakdown(page, requesters=description)
        check.assertNotIn("[H]", next(elements(page, id="ficha")))
        filtered = parse_html(guest.get(urljoin(path, routes)).content.decode())
        table, = elements(filtered, "table")
        check.assertEqual([code.children for code in elements(table, **{"class": "code"})], [["P1"]])
        check.assertEqual(table.count("[H]"), 1)

    actor = dict(actor_id="Sol", reason="Calcular la tarifa con y sin descuento")
    for branch in ("P23", "P30"):
        depend(project.pk, consumer=branch, prerequisite="P17", **actor)
        depend(project.pk, consumer="P31", prerequisite=branch, **actor)
    leaf = next(child for child in split.data["children"] if child["question_id"] == "P17")
    request_help(project.pk, leaf["event_id"], request_id="H03", need="la tarifa por hora.", **request)
    visitor = client()
    doc = parse_html(visitor.get(path, dict(pregunta="P31", estado="help")).content.decode())
    for page, requests, affected, roles in (
        (doc, "3 solicitudes de ayuda humana", "5 preguntas afectadas", dict(
            requesters="2 solicitan ayuda (P1, pregunta raíz, P17)", dependents="2 dependen de la ayuda (P23, P30)",
            indirect="1 se ve afectada indirectamente (P31)")),
        (parse_html(switch_language(visitor, doc, "en")), "3 requests for human help", "5 affected questions", dict(
            requesters="2 request help (P1, root question, P17)", dependents="2 depend on this help (P23, P30)",
            indirect="1 is indirectly affected (P31)")),
    ):
        check_help_alert(page, requests, affected, target="#ayuda", active=True)
        check_help_breakdown(page, **roles)
        sheet, = elements(page, id="ficha")
        check.assertNotIn("[H]", sheet)
        jump, = elements(sheet, "a", **{"class": "request-link"})
        check.assertEqual(dict(jump.attributes)["href"], "#solicitud-H03")
        check.assertIn("H03 · P17", jump)


def impact_groups(doc):
    """Leer cada grupo con su rótulo y los enlaces a las preguntas del corte."""
    effect, = elements(doc, "section", **{"class": "dependency-impact"})
    groups = {}
    for heading, listing in zip(elements(effect, "h4"), elements(effect, "ul"), strict=True):
        uid = dict(heading.attributes)["id"]
        check.assertEqual(dict(listing.attributes)["aria-labelledby"], uid)
        group = uid.removeprefix("efecto-")
        check.assertIn(group, ("ready", "waiting"))
        check.assertNotIn(group, groups)
        rows = []
        for item in elements(listing, "li"):
            links = [urlsplit(dict(a.attributes)["href"]) for a in elements(item, "a")]
            check.assertEqual(links[0].fragment, "ficha")
            rows.append([parse_qs(link.query)["pregunta"][0] if link.fragment == "ficha"
                         else link.fragment for link in links])
        check.assertTrue(rows)
        check.assertTrue(heading.children[0].startswith(f"{len(rows)} "))
        groups[group] = rows
    check.assertTrue(groups)
    return effect, groups


def check_resolution(project):
    """Reconstruir la espera de H04 y volver a los dos usos autorizados."""
    from django.db import transaction
    from pruebas.observatorio_case import approve_quote
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.ayuda import availability, request_help
    from servidor.investigacion.grafo import snapshot

    path = f"/p/{project.pk}/"
    with transaction.atomic():
        hidden = request_help(project.pk, snapshot(project.pk).nodes["P31"]["event_id"],
                              request_id="H997", public=False, category="datos", actor_id="AutorInterno",
                              attempts="IntentoInterno", need="DatoInterno", action="AcciónInterna",
                              responsible="ResponsableInterno")
        accepted = approve_quote(project)
        # El historial enlaza la evaluación con su respuesta y la convocatoria
        # pública. Ni la reserva ni la identidad privada son destinos válidos.
        response = accepted.data["response_sequence"]
        request = timeline(project.pk).get(kind="help.request", data__request_id="H04")
        guest = client()
        check.assertEqual(guest.get(path, dict(corte=hidden.sequence)).status_code, 404)
        for sequence, origin, anchor in ((accepted.sequence, response, "movimiento"),
                                         (response, request.sequence, "solicitud-H04")):
            page = parse_html(guest.get(path, dict(corte=sequence)).content.decode())
            movement, = elements(page, id="movimiento")
            link, = elements(movement, "a")
            url = urlsplit(dict(link.attributes)["href"])
            check.assertEqual((parse_qs(url.query)["corte"], url.fragment), ([str(origin)], anchor))
            target = parse_html(guest.get(path + "?" + url.query).content.decode())
            check.assertTrue(any(elements(target, id=anchor)))
        available = availability(project.pk, until=accepted.sequence)
        check.assertTrue(available["P23"]["ready"])
        check.assertEqual(available["P31"]["missing"], ["P30"])
        check.assertTrue(available["P30"]["ready"])
        check.assertEqual(available["P31"]["requests"], ["H997"])
        count = timeline(project.pk).count()
        for mode in ("arbol", "mapa", "lista", "red"):
            guest = client()
            params = dict(vista=mode, pregunta="P17", ayuda="1")
            historic = dict(params, corte=str(response))
            doc = parse_html(guest.get(path, historic).content.decode())
            for locale in ("es", "en"):
                if locale == "en":
                    doc = parse_html(switch_language(guest, doc, locale))
                check.assertEqual(parse_qs(urlsplit(language_destination(doc)).query),
                                  {k: [v] for k, v in historic.items()})
                check_quote_alert(doc, locale, active=mode != "red")
                check.assertIn("P17 · v1", next(elements(doc, id="ficha")))
                card, = elements(doc, id="solicitud-H04")
                check_impact(card, locale, history=True)
                check.assertFalse(any(elements(card, "a", **{"class": "button"})))
                if mode != "red":
                    check_requesters(doc, mode, "P17")
                effect, groups = impact_groups(doc)
                check.assertEqual(groups, {"ready": [["P23"]], "waiting": [["P31", "P30"]]})
                for link, target in zip(elements(effect, "a"), ("P23", "P31", "P30"), strict=True):
                    query = parse_qs(urlsplit(dict(link.attributes)["href"]).query)
                    check.assertEqual(query, dict(vista=[mode], corte=[str(response)], ayuda=["1"],
                                                  pregunta=[target]))
                current = return_to_present(guest, path, doc, params)
                check_hidden_request(doc, hidden)
                check_hidden_request(current, hidden)
                check.assertIn("Sin solicitudes públicas" if locale == "es" else "No public requests", current)
                check.assertIn("0 coincidencias" if locale == "es" else "0 matches", current)
                check.assertFalse(any(elements(current, **{"class": "flag help"})))
                check.assertFalse(any(elements(current, id="ayuda-desglose")))
                check.assertFalse(any(elements(current, href="#solicitud-H04")))
                check.assertFalse(any(elements(current, id="efecto")))
                sheet, = elements(current, id="ficha")
                check.assertIn("P17 · v1", sheet)
                check.assertNotIn("[#]", next(elements(sheet, **{"class": "question"})))
                check.assertNotIn("Espera a" if locale == "es" else "Waiting for", sheet)
            for question, pending in (("P23", []), ("P31", ["P30"])):
                current = parse_html(guest.get(path, dict(params, pregunta=question)).content.decode())
                check_hidden_request(current, hidden)
                check.assertFalse(any(elements(current, **{"class": "help-alert"})))
                check.assertFalse(any(elements(current, id="ayuda")))
                check.assertIn("0 matches", current)
                sheet, = elements(current, id="ficha")
                check.assertIn(f"{question} · v1", sheet)
                check.assertFalse(any(elements(sheet, id="efecto")))
                status, = elements(sheet, **{"class": "question"})
                check.assertEqual("[#]" in status, bool(pending))
                waits = [row for row in elements(sheet, "dt") if "Waiting for" in row]
                check.assertEqual(len(waits), int(bool(pending)))
                if pending:
                    relations, = elements(sheet, "dl", **{"class": "relations"})
                    row, = [item for item in elements(relations, "div") if "Waiting for" in item]
                    check.assertEqual([a.children[0] for a in elements(row, "a")], pending)
        check.assertEqual(timeline(project.pk).count(), count)
        transaction.set_rollback(True)


def check_help_reference_scope(project):
    """Una respuesta y una revisión de P23 no heredan la cadena de H04 en P17."""
    from django.db import transaction
    from pruebas.observatorio_case import approve_quote
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.grafo import snapshot
    from servidor.investigacion.movimientos import movements
    from servidor.investigacion.navegacion import public_cut

    with transaction.atomic():
        accepted = approve_quote(project)
        response = accepted.data["response_sequence"]
        request = timeline(project.pk).get(kind="help.request", data__request_id="H04")
        other = snapshot(project.pk).nodes["P23"]["event_id"]
        with editing(project.pk) as locked:
            internal = append(locked, other, kind="help.request", actor_id="muestra",
                              reason="Referencia de reintento",
                              data=dict(request.data, request_id="retry-7", public=False))
            crossed = append(locked, other, kind="help.review", actor_id="muestra",
                             reason="Ensayo de referencia cruzada",
                             data=dict(request_id="H04", response_sequence=response))
            wrong = append(locked, request.event_id, kind="help.review", actor_id="muestra",
                           reason="Ensayo de clase incorrecta",
                           data=dict(request_id="H04", response_sequence=request.sequence))
            stray = append(locked, other, kind="help.response", actor_id="muestra",
                           reason="Ensayo de respuesta sin solicitud propia",
                           data=dict(request_id="H04"))
        with check.assertLogs("servidor.investigacion.ayuda", level="WARNING"):
            dates = public_cut(project, {})[1]
        for row in (crossed, wrong, stray, internal):
            check.assertNotIn(row.sequence, dates)
            # Incluso un selector ampliado por error debe rechazar la cita.
            options = dates | {row.sequence: row.occurred_at}
            _, heading, reference = movements(project, dates, options, row.sequence, historical=True)
            check.assertIsNotNone(heading)
            check.assertIsNone(reference)
        transaction.set_rollback(True)


def check_other_request(project):
    """Una solicitud propia mantiene la espera aunque se retire el último requisito."""
    from django.db import transaction
    from pruebas.observatorio_case import approve_quote
    from servidor.investigacion.ayuda import request_help
    from servidor.investigacion.grafo import depend, snapshot

    with transaction.atomic():
        event = snapshot(project.pk).nodes["P23"]["event_id"]
        depend(project.pk, consumer="P31", prerequisite="P23", actor_id="Sol",
               reason="Comparar con el coste anual")
        request_help(project.pk, event, actor_id="Sol", request_id="H05", category="datos",
                     public=True, attempts="Revisar el calendario", need="el número de días de uso.",
                     action="Indicar las fechas", responsible="Equipo")
        for locale in ("es", "en"):
            page = client().get(f"/p/{project.pk}/", {"pregunta": "P17"}, HTTP_ACCEPT_LANGUAGE=locale)
            doc = parse_html(page.content.decode())
            labels = (("2 solicitudes de ayuda humana", "4 preguntas afectadas") if locale == "es"
                      else ("2 requests for human help", "4 affected questions"))
            check_help_alert(doc, *labels, target="#ayuda")
            if locale == "es":
                check_help_breakdown(doc, root="1 raíz (P1)", requesters="2 solicitan ayuda (P17, P23)",
                                     dependents="1 depende de la ayuda (P31)")
            else:
                check_help_breakdown(doc, root="1 root question (P1)", requesters="2 request help (P17, P23)",
                                     dependents="1 depends on this help (P31)")
            single, = elements(doc, id="solicitud-H05")
            check.assertIn("Pregunta que depende de este dato (1)" if locale == "es"
                           else "Question that depends on this information (1)", single)
            for code in ("P23", "P31"):
                mixed = client().get(f"/p/{project.pk}/", {"pregunta": code}, HTTP_ACCEPT_LANGUAGE=locale)
                sheet, = elements(parse_html(mixed.content.decode()), id="ficha")
                check.assertEqual("[H]" in next(elements(sheet, **{"class": "question"})), code == "P23")
                for uid, origin in (("H04", "P17"), ("H05", "P23")):
                    link, = elements(sheet, href="#solicitud-" + uid)
                    check.assertIn(f"{uid} · {origin}", link)
            effect, groups = impact_groups(doc)
            check.assertEqual(groups, {"waiting": [["P23", "solicitud-H05"], ["P31", "P30", "P23"]]})
            check.assertIn("2 preguntas seguirían esperando" if locale == "es"
                           else "2 questions would still be waiting", effect)
            card, = elements(doc, id="solicitud-H04")
            check.assertIn("0 de 2 podrían avanzar" if locale == "es" else "0 of 2 could move forward", card)
            check.assertNotIn(FORECAST[locale], card)
            check.assertIn("Esta pregunta también tiene solicitudes abiertas." if locale == "es"
                           else "This question also has open requests.", card)
        check_mixed_requests(project, approve_quote(project).data["response_sequence"])
        transaction.set_rollback(True)


def check_mixed_requests(project, cut):
    """P23 pide H05 y hereda H04 de P17 hasta que se valida la cotización."""
    from pruebas.paginacion_case import switch, table_codes

    path = f"/p/{project.pk}/"
    params = dict(vista="mapa", pregunta="P23", zoom="detalle", estado="help")
    for locale, help_label, requests, affected, roles in (
        ("es", "Ayuda humana", "1 solicitud de ayuda humana", "3 preguntas afectadas",
         dict(root="1 raíz (P1)", requesters="1 solicita ayuda (P23)", dependents="1 depende de la ayuda (P31)")),
        ("en", "Human assistance", "1 request for human help", "3 affected questions",
         dict(root="1 root question (P1)", requesters="1 requests help (P23)", dependents="1 depends on this help (P31)")),
    ):
        guest = client()
        guest.defaults["HTTP_ACCEPT_LANGUAGE"] = locale
        previous = parse_html(guest.get(path, dict(params, corte=cut)).content.decode())
        now = return_to_present(guest, path, previous, params)
        check_help_alert(now, requests, affected, active=True, target="#solicitud-H05")
        check_help_breakdown(now, **roles)
        check.assertFalse(any(elements(now, id="solicitud-H04")))
        for doc, origins in ((previous, [("H04", "P17"), ("H05", "P23")]), (now, [("H05", "P23")])):
            listing = parse_html(guest.get(urljoin(path, switch(doc, "lista"))).content.decode())
            check.assertEqual(next(elements(listing, id="ayuda-desglose")), next(elements(doc, id="ayuda-desglose")))
            check_requesters(listing, "lista", *(origin for _, origin in origins))
            columns = dict(zip(table_codes(listing), elements(listing, **{"class": "list-help"}), strict=True))
            if doc is previous:
                check.assertEqual(set(columns), {"P1", "P17", "P23", "P31"})
                for code in ("P23", "P31"):
                    check.assertIn("H04 · P17", columns[code])
                    check.assertIn("H05 · P23", columns[code])
            else:
                check.assertEqual(set(columns), {"P1", "P23", "P31"})
                check.assertNotIn("H04", next(elements(listing, "table")))
            diagram, = elements(doc, id="mapa")
            selected, = elements(diagram, **{"data-key": "P23"})
            label, = elements(selected, **{"class": "map-help"})
            check.assertEqual(label.children, [f"{help_label} · H05"])
            for container in (diagram, next(elements(doc, id="ficha"))):
                links = elements(container, "a", **{"class": "request-link"})
                for link, (uid, origin) in zip(links, origins, strict=True):
                    check.assertEqual(dict(link.attributes)["href"], "#solicitud-" + uid)
                    check.assertIn(f"{uid} · {origin}", link)


def check_forecast_versions(project, admin, call):
    """Aunque el recuento siga siendo 1 de 2, un nuevo P30 ya no es el descuento citado."""
    from django.db import transaction
    from servidor.investigacion.grafo import reopen, snapshot
    from servidor.investigacion.history import record_version

    with transaction.atomic():
        key = project.pk
        old = snapshot(key).nodes["P30"]
        new = record_version(project_id=key, question_id="P30", event_id=uuid4().hex, version=2,
                             text="¿Qué días abre la sala?", author_id="Sol", origin="Ensayo",
                             reason="Cambio de requisito", rule_id="muestra", rule_version=1)
        revision = reopen(key, user=admin, previous_event=old["event_id"], event_id=new.pk,
                          reason="Revisar el horario")
        path = f"/p/{key}/"
        for locale, summary in FORECAST.items():
            for view in ("arbol", "mapa", "lista"):
                for number, version in ((call.sequence, 1), (revision.sequence, 2)):
                    page = client().get(path, dict(corte=number, pregunta="P30", vista=view),
                                        HTTP_ACCEPT_LANGUAGE=locale)
                    check.assertEqual(page.status_code, 200)
                    document = parse_html(page.content.decode())
                    check.assertIn(f"P30 · v{version}", next(elements(document, id="ficha")))
                    check.assertEqual(new.text in str(document), version == 2)
                    check.assertNotIn("Revisar el horario", str(document))
            for url in (path, f"{path}ayuda/H04/{call.event_id}/"):
                page = client().get(url, HTTP_ACCEPT_LANGUAGE=locale)
                impact, = elements(parse_html(page.content.decode()), **{"class": "request-impact"})
                check.assertNotIn(summary, impact)
                check.assertIn(new.text, impact)
                if url == path:
                    check.assertIn("1 de 2 podría avanzar" if locale == "es" else "1 of 2 could move forward", impact)
        transaction.set_rollback(True)


def check_help_links(project, call):
    """La alerta, el formulario y el regreso corresponden al mismo H04 público."""
    from servidor.investigacion.acciones import timeline

    path = f"/p/{project.pk}/"
    url = f"{path}ayuda/H04/{call.event_id}/"
    records = timeline(project.pk)
    count = records.count()
    labels = {
        "es": ("Ver solicitud de ayuda · H04",
         "Necesitamos que un investigador humano aporte una cotización ficticia del alquiler de la sala del campus para 2030.",
         "la fecha, la moneda y el precio por hora o por turno tal como figura en la cotización", "APOYAR", "Sin registro",
         ("Qué necesitamos", "Cómo entregarlo", "Cómo se evaluará")),
        "en": ("View help request · H04",
         "We need a human researcher to provide a fictional quote for renting the campus room in 2030.",
         "the date, currency and price per hour or per session as shown in the quote", "HELP", "No sign-up required",
         ("What we need", "How to submit it", "How we’ll assess it")),
    }
    for locale, (link, message, detail, button, note, sections) in labels.items():
        guest = client()
        guest.defaults["HTTP_ACCEPT_LANGUAGE"] = locale

        def read(url):
            response = guest.get(url)
            check.assertEqual(response.status_code, 200)
            return parse_html(response.content.decode())

        for mode, question in (("arbol", "P17"), ("mapa", "P23"), ("lista", "P31"), ("red", "P1")):
            doc = read(f"{path}?vista={mode}&pregunta={question}")
            direct = check_quote_alert(doc, locale)
            view = "arbol" if mode == "red" else mode
            check.assertEqual(parse_qs(urlsplit(direct).query), dict(vista=[view], pregunta=[question], estado=["help"]))
            check.assertIn("Filtrar rutas" if locale == "es" else "Filter paths", next(elements(doc, href=direct)))
            selected, = elements(doc, id="ficha")
            jump, = elements(selected, "a", href="#solicitud-H04")
            check.assertIn(link, jump)
            section, = elements(doc, id="ayuda")
            card, = elements(section, "article")
            check.assertIn(("id", "solicitud-H04"), card.attributes)
            direct_count = ("Preguntas que dependen de este dato (2)" if locale == "es"
                            else "Questions that depend on this information (2)")
            check.assertIn(direct_count, card)
            heading, = elements(card, "h3")
            check.assertIn(message, heading)
            check.assertTrue(any(elements(heading, "svg", **{"aria-hidden": "true"})))
            check.assertIn(detail, card)
            check.assertIn(note, card)
            support, = elements(card, "a", href=url)
            check.assertEqual(support.children, [button])
            check.assertIn("button", dict(support.attributes)["class"].split())
            check.assertEqual(dict(support.attributes)["aria-describedby"], "necesidad-H04 prevision-H04 registro-H04")
            check.assertEqual(dict(heading.attributes)["id"], "necesidad-H04")
            registration, = elements(card, id="registro-H04")
            check.assertIn(note, registration)
            check.assertIn("Qué debes incluir" if locale == "es" else "What to include", card)
            check.assertIn("Ejemplo ficticio" if locale == "es" else "Fictional example", card)
            check.assertIn(sections[-1], card)
            summary, = elements(card, "p", **{"class": "forecast-summary"})
            count_text = "1 de 2 podría avanzar" if locale == "es" else "1 of 2 could move forward"
            check.assertEqual(dict(summary.attributes)["id"], "prevision-H04")
            check.assertEqual(summary.children, [FORECAST[locale]])
            check.assertNotIn(count_text, card)
            check.assertLess(str(card).index(FORECAST[locale]), str(card).index(f'href="{url}"'))
            # El estado procede del corte completo aunque el filtro o la página oculten la fila.
            history = read(f"{path}?vista={mode}&pregunta={question}&corte={call.sequence}"
                           "&zoom=detalle&estado=confirmed&buscar=ausente")
            # El contador y el acceso a H04 sobreviven incluso a una búsqueda vacía.
            route = check_quote_alert(history, locale)
            check.assertEqual(parse_qs(urlsplit(route).query), dict(
                vista=[view], pregunta=[question], estado=["help"],
                zoom=["detalle"], corte=[str(call.sequence)]))
            filtered = read(urljoin(path, route))
            check.assertIn("4 coincidencias" if locale == "es" else "4 matches", filtered)
            check_quote_alert(filtered, locale, active=True)
            check.assertIn(f"{question} · v1", next(elements(filtered, id="ficha")))
            if question == "P17":
                for page in (doc, history, filtered):
                    effect, groups = impact_groups(page)
                    check.assertEqual(groups, {"ready": [["P23"]], "waiting": [["P31", "P30"]]})
                    check.assertIn("1 pregunta se desbloquearía" if locale == "es"
                                   else "1 question would be unblocked", effect)
                    check.assertIn("1 pregunta seguiría esperando" if locale == "es"
                                   else "1 question would still be waiting", effect)
                    pending, = elements(effect, **{"class": "still-waiting"})
                    check.assertIn("Necesita" if locale == "es" else "Requires", pending)
                    check.assertIn("¿Qué descuento está disponible?" if locale == "es"
                                   else "What discount is available?", pending)
                    targets = [urlsplit(dict(a.attributes)["href"]) for a in elements(effect, "a")]
                    check.assertEqual([parse_qs(url.query)["pregunta"][0] for url in targets],
                                      ["P23", "P31", "P30"])
                    for target in targets:
                        check.assertEqual(target.fragment, "ficha")
                        check.assertEqual(parse_qs(target.query).get("corte"),
                                          None if page is doc else [str(call.sequence)])
            historic, = elements(history, "article", id="solicitud-H04")
            check.assertIn(direct_count, historic)
            check.assertFalse(any(elements(historic, "a", href=url)))
            check.assertFalse(any(elements(historic, **{"class": "forecast-summary"})))
            for request_card, extra in ((card, {}), (historic, dict(corte=[str(call.sequence)], zoom=["detalle"]))):
                impact = check_impact(request_card, locale, history=bool(extra))
                for q, row in zip(("P23", "P31"), elements(impact, "li"), strict=True):
                    for target, anchor in zip([q] if q == "P23" else [q, "P30"], elements(row, "a"), strict=True):
                        check.assertEqual(anchor.children, [target])
                        destination = urlsplit(dict(anchor.attributes)["href"])
                        check.assertEqual(destination.fragment, "ficha")
                        expected = dict(vista=[mode], pregunta=[target], **extra)
                        check.assertEqual(parse_qs(destination.query), expected)

        questions = ("P23", "P31", "P30")
        links = [f"{path}?pregunta={q}#ficha" for q in questions]

        def check_form(doc, language):
            _, need, instructions, _, _, headings = labels[language]
            check.assertIn(need, doc)
            check.assertIn(instructions, doc)
            rendered = str(doc)
            for section in headings:
                check.assertLess(rendered.index(section), rendered.index('id="citation"'))
            example, = elements(doc, "details", **{"class": "answer-example"})
            check.assertIn("https://campus.example.org/cotizaciones/C-17.pdf", example)
            check.assertIn("2030-01-15", example)
            contribution, = elements(doc, "form", id="contribution")
            publish, = elements(contribution, "button", type="submit")
            check.assertIn("Publicar mi aporte" if language == "es" else "Publish my contribution",
                           publish)
            check.assertFalse(any(elements(doc, **{"class": "forecast-summary"})))
            impact = check_impact(doc, language)
            check.assertIn("Preguntas que dependen de este dato (2)" if language == "es"
                           else "Questions that depend on this information (2)", impact)
            check.assertEqual([dict(a.attributes)["href"] for a in elements(impact, "a")], links)

        form = read(dict(support.attributes)["href"])
        check_form(form, locale)
        back, = elements(form, "a", href=f"{path}?pregunta=P17#solicitud-H04")
        selected, = elements(read(dict(back.attributes)["href"]), id="ficha")
        check.assertIn("P17 · v1", selected)
        for q, href in zip(questions, links):
            branch, = elements(read(href), id="ficha")
            check.assertIn(q + " · v1", branch)
            check.assertIn("[?]" if q == "P30" else "[#]", branch)
            if locale == "en":
                original, = elements(branch, "details", **{"class": "original wrap"})
                check.assertTrue(any(elements(original, "p", lang="es")))
        past = read(f"{path}?pregunta=P17&corte={call.sequence}")
        check.assertIn(message, past)
        check.assertNotIn(button, past)
        check.assertFalse(any(elements(past, "a", href=url)))
        token, = elements(form, "input", name="contribution_id")
        draft = dict(contribution_id=dict(token.attributes)["value"], passage="Anexo 17")
        invalid = submit(guest, url, draft)
        check.assertEqual((invalid.status_code, invalid.headers["Content-Language"]), (400, locale))
        other = "en" if locale == "es" else "es"
        changed = submit(guest, url, dict(draft, language=other, retry="1"))
        check.assertEqual((changed.status_code, changed.headers["Content-Language"]), (200, other))
        for response in (invalid, changed):
            doc = parse_html(response.content.decode())
            check.assertIn("Anexo 17", doc)
            check_form(doc, response.headers["Content-Language"])
            check.assertTrue(any(elements(doc, id="contribution-error")))
            check.assertTrue(any(elements(doc, "input", name="contribution_id", value=draft["contribution_id"])))
    check.assertEqual(records.count(), count)


def check_independent_call(project):
    """Mismo código en otro proyecto, sin consumidores y con dictamen previo."""
    from servidor.administracion.models import PublicSource
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.ayuda import request_help
    from servidor.investigacion.grafo import merge
    from servidor.investigacion.navegacion import navigation

    original = navigation(project, {"pregunta": "P17"})["selected"]
    check.assertEqual(original["state"], "confirmed")
    request_help(project.pk, original["event_id"], actor_id="Vega", request_id="H04",
                 category="datos", public=True, responsible="Sede", attempts="Consulta del catálogo.",
                 need="el horario del centro.", action="Indica qué días abre.")
    path = f"/p/{project.pk}/"
    browser = client()
    doc = parse_html(browser.get(path, {"pregunta": "P17"}).content.decode())
    selected, = elements(doc, id="ficha")
    confirmed, = elements(selected, "span", **{"class": "confirmed flag"})
    check.assertIn("[+]", confirmed)
    check.assertIn("Resuelta", confirmed)
    help_flag, = elements(selected, "span", **{"class": "flag help"})
    check.assertIn("[H]", help_flag)
    card, = elements(doc, id="solicitud-H04")
    check.assertIn("aporte el horario del centro.", card)
    check.assertNotIn("cotización", card)
    support, = elements(card, "a", href=f"{path}ayuda/H04/{original['event_id']}/")
    url = dict(support.attributes)["href"]
    form = browser.get(url)
    check.assertEqual(form.status_code, 200)
    check.assertIn("aporte el horario del centro.", form.content.decode())
    check.assertNotIn("Preguntas afectadas", form.content.decode())
    for container in (card, parse_html(form.content.decode())):
        check.assertFalse(any(elements(container, **{"class": "request-impact"})))
        check.assertFalse(any(elements(container, **{"class": "forecast-summary"})))
    current = navigation(project, {"pregunta": "P17"})["selected"]
    for key in ("state", "symbol", "label", "result", "solved", "total"):
        check.assertEqual(current[key], original[key])
    token, = elements(parse_html(form.content.decode()), "input", name="contribution_id")
    draft = dict(contribution_id=dict(token.attributes)["value"], citation="https://campus.example.org/horario.pdf")
    merge(project.pk, duplicate="P17", target="P23", actor_id="equipo", reason="Retirar la versión de ensayo")
    before = timeline(project.pk).count()
    check.assertEqual(browser.get(url).status_code, 404)
    late = submit(browser, url, draft)
    check.assertEqual(late.status_code, 400)
    check.assertIn("La versión de la pregunta ya no está vigente", late.content.decode())
    check.assertNotIn("La petición ya fue atendida", late.content.decode())
    check.assertNotIn("Publicar mi aporte", late.content.decode())
    # Una segunda sesión puede leer su copia del borrador, sin reabrir la petición.
    reader = client()
    reader.get(path)
    translated = submit(reader, url, dict(draft, language="en", retry="1"))
    check.assertEqual(translated.status_code, 404)
    check.assertIn("This version of the question is no longer current", translated.content.decode())
    closed, = elements(parse_html(translated.content.decode()), "form", id="contribution")
    field, = elements(closed, "textarea", name="citation")
    check.assertIn("readonly", dict(field.attributes))
    check.assertIn(draft["citation"], field)
    check.assertFalse(any(elements(closed, "button")))
    check.assertEqual(timeline(project.pk).count(), before)
    check.assertFalse(PublicSource.objects.filter(pk=draft["contribution_id"]).exists())


def exercise():
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.ayuda import request_help
    from servidor.investigacion.grafo import merge, snapshot
    from servidor.investigacion.navegacion import navigation

    # Solo se necesita un autor ficticio para preparar los proyectos públicos.
    admin = SimpleNamespace(pk=1, is_authenticated=True, is_active=True, is_superuser=True)
    complete, waiting = examples(admin=admin)
    guest = client()
    check_coverage(complete)
    check_review_status(complete, waiting)
    for view in ("arbol", "mapa", "lista"):
        page = guest.get(f"/p/{complete.pk}/", {"vista": view}).content.decode()
        check.assertIn("4 de 4 preguntas atómicas resueltas", page)
        check.assertIn('class="flag provisional"><b>[P]</b> Resultado provisional', page)
        check.assertIn('class="flag review"><b>[?]</b> Resultado en revisión', page)
        check.assertIn("Falta revisión independiente de la síntesis.", page)
        check.assertIn("100 %", page)
        check.assertIn("flag confirmed", page)

    key = waiting.pk
    path = f"/p/{key}/"
    records = timeline(key)
    opening = records.filter(kind="round.reveal").first()
    split = records.filter(kind="tree.decision").first()
    call = records.get(kind="help.request")
    check_help_links(waiting, call)
    check_forecast_versions(waiting, admin, call)
    check_resolution(waiting)
    check_help_reference_scope(waiting)
    check_finding_chain(waiting, admin)
    check_other_request(waiting)
    check_root_request(admin)
    check_explorer(guest, path, opening)
    before = guest.get(path, {"corte": opening.sequence-1}).content.decode()
    check.assertNotIn("Vega", before)
    check.assertNotIn("Calcular el coste", before)
    check.assertNotIn(call.data["need"], before)
    check.assertNotIn("H04", before)
    check.assertNotIn("P17", before)
    check.assertNotIn(f"{path}aportar/", before)
    check.assertEqual(guest.get(path, {"corte": split.sequence-1}).status_code, 404)
    check.assertIn("Calcular el coste", guest.get(path, {"corte": opening.sequence}).content.decode())
    check.assertEqual(navigation(waiting, {"corte": str(split.sequence)})["root"]["total"], 0)

    query = dict(vista="arbol", pregunta="P23", estado="help", buscar="COSTE", corte=str(call.sequence))
    for next_view in ("mapa", "lista", "arbol"):
        page = guest.get(path, query).content.decode()
        check.assertIn("P23 · v1", page)
        check.assertIn("H04", page)
        check.assertNotIn("APOYAR", page)
        check.assertIn("flag blocked", page)
        check.assertIn("1 coincidencia", page)
        check.assertNotIn("Falta comprobar el periodo de aplicación.", page)
        link = next(unescape(href) for href in re.findall(r'href="([^"]+)#explorar"', page)
                    if f"vista={next_view}" in href)
        query["vista"] = next_view
        check.assertEqual(parse_qs(urlsplit(link).query), {k: [v] for k, v in query.items()})
    rows = navigation(waiting, {"estado": "help"})
    check.assertEqual(rows["root"]["total"], 4)
    check.assertEqual(rows["root"]["requests"], ["H04"])
    check.assertEqual(rows["help_breakdown"], dict(root=["P1"], requesters=["P17"], dependents=["P23", "P31"]))
    check.assertCountEqual([qid for group in rows["help_breakdown"].values() for qid in group],
                           [r["question_id"] for r in rows["rows"]])
    check.assertEqual([r["question_id"] for r in rows["rows"]], ["P1", "P31", "P23", "P17"])
    check.assertEqual(navigation(waiting, {"buscar": "QUE DESCUENTO"})["rows"][0]["question_id"], "P30")
    page = guest.get(path, {"vista": "mapa", "pregunta": "P17"}).content.decode()
    for token in ("P23", "P31", "flag help", "APOYAR", "La utilizan"):
        check.assertIn(token, page)
    check.assertNotIn("P30 · v1", page)
    for invalid in [{"corte": "0"}, {"corte": "-1"}, {"corte": "99"*100},
                    {"corte": [call.sequence, call.sequence]}, {"corte": ["", call.sequence]},
                    {"vista": "pegar"}, {"estado": "ocultar"}, {"zoom": "400"}]:
        check.assertEqual(guest.get(path, invalid).status_code, 404)

    event = snapshot(key).nodes["P30"]["event_id"]
    hidden = request_help(key, event, actor_id="Vega", request_id="H997", category="datos",
                          attempts="Detalle interno", need="Tarifa interna", action="Decisión interna",
                          responsible="Responsable interno")
    current = guest.get(path).content.decode()
    for word in ("H997", "Detalle interno", "Tarifa interna", "Responsable interno"):
        check.assertNotIn(word, current)
    check.assertEqual(guest.get(path, {"corte": hidden.sequence}).status_code, 404)
    merge(key, duplicate="P31", target="P23", actor_id="equipo", reason="La misma cuenta anual")
    after = guest.get(path, {"pregunta": "P31"}).content.decode()
    merged = parse_html(after)
    check_help_alert(merged, "1 solicitud de ayuda humana", "3 preguntas afectadas")
    check_help_breakdown(merged, root="1 raíz (P1)", requesters="1 solicita ayuda (P17)",
                         dependents="1 depende de la ayuda (P23)")
    check.assertIn("[X] P31", after)
    check.assertIn("La misma cuenta anual", after)
    check.assertIn("P23 · v1", after)
    earlier = guest.get(path, {"pregunta": "P31", "corte": call.sequence}).content.decode()
    check.assertNotIn("La misma cuenta anual", earlier)
    check.assertIn("P31 · v1", earlier)
    check_merge_reference(waiting)
    check_present(waiting, call.sequence)
    check_unknown_state(complete)
    check_retry_title()
    check_independent_call(complete)
    from unittest.mock import patch
    from servidor.administracion.proyectos import activate
    check_translated_branch(admin)
    check_matches(guest, admin)
    check_comparison_history(admin)
    with patch("servidor.administracion.proyectos.begin_round"):
        legacy = activate(user=admin, question="¿Cuánto costó la obra?")
    old = guest.get(f"/p/{legacy.pk}/?nota=filtro-interno").content.decode()
    check.assertIn(legacy.root.text, old)
    check.assertNotIn("filtro-interno", old)
    check.assertNotIn('class="modes"', old)
    check.assertNotIn('class="search"', old)
    check.assertNotIn('class="sources"', old)
    check.assertIn('id="ficha"', old)
    check.assertFalse(timeline(legacy.pk).exists())
    print("3 vistas · 4 atómicas únicas · síntesis provisional")


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise()
