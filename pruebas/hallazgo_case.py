"""T041 y T042. Una misma ficha desde el canal, el resultado y la biblioteca."""
from pathlib import Path
import sys
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.test.html import parse_html

from pruebas.ficha_hallazgo import (
    article, check_activity, check_badge, check_calendar, check_clarification_tracking, check_clarifications,
    check_counts, check_instant, check_links,
    check_pending_tests, check_prediction_period, check_snapshot, current_library, prediction_links, summary,
)
from pruebas.idioma_case import elements, language_destination, switch_language
from pruebas.portal_case import check, client, setup, submit
from pruebas.replica_case import join, project_sample
from pruebas.round_case import sample_admin


def check_history(read, url, first, antecedent, exploratory, trial, plan):
    """Cada corte muestra solo lo registrado hasta entonces, sin adelantar pruebas ni resultados."""
    def sections(page):
        known, = elements(page, "section", **{"aria-labelledby": "que-sabemos"})
        missing, = elements(page, "section", **{"aria-labelledby": "que-falta"})
        return known, missing

    def links(node):
        return [dict(a.attributes)["href"] for a in elements(node, "a")]

    def title(page, row):
        heading, = elements(article(page, "prediccion", row), "h3")
        return heading

    observation, search = "#observacion", f"#antecedente-{antecedent.sequence}"
    observed = first.data["payload"]["observed"]
    for lang, text, known_label, missing_label, header in (
        ("es", "Cuatro horas libres en bloques separados impidieron reservar tres seguidas", "Qué sabemos", "Qué falta comprobar", "Explorar hallazgo"),
        ("en", "Four free hours in separate slots prevented a three-hour booking", "What we know",
         "What remains to be checked", "Explore finding"),
    ):
        page = parse_html(read(url + f"?corte={first.sequence}", lang=lang))
        # El título es el hallazgo. «Explorar hallazgo» queda como referencia secundaria.
        heading = list(elements(page, "h1"))[-1]
        check.assertIn(text, heading)
        check.assertNotIn(header, heading)
        check.assertIn(header, page)
        known, missing = sections(page)
        check.assertIn(known_label, known)
        check.assertIn(missing_label, missing)
        check.assertEqual(links(known), [observation])
        prediction_links(page, [])
        check.assertIn("Predicción pendiente" if lang == "es" else "Prediction pending", missing)
        check.assertFalse(any(elements(page, "article", id=f"prediccion-{exploratory.sequence}")))
        detail, = elements(page, "section", **{"aria-labelledby": "predicciones"})
        check.assertFalse(any(elements(detail, "article")))
        check_counts(page, lang)
        before = parse_html(read(url + f"?corte={exploratory.sequence}", lang=lang))
        check_counts(before, lang)
        prediction_links(before, [exploratory])
    observed_page = parse_html(read(url + f"?corte={first.sequence}"))
    _, missing = sections(observed_page)
    for text in ("Búsqueda pendiente", "Predicción pendiente", "Sin dictamen independiente"):
        check.assertIn(text, missing)
    page = parse_html(read(url + f"?corte={antecedent.sequence}"))
    check_counts(page, "es")
    known, missing = sections(page)
    check.assertEqual(links(known), [observation, search])
    check.assertNotIn("Búsqueda pendiente", missing)
    check.assertIn("Predicción pendiente", missing)
    # Con el primer resultado exploratorio aún no existe la predicción de la semana 2.
    page = parse_html(read(url + f"?corte={trial.sequence}"))
    check_counts(page, "es", exploratory)
    known, missing = sections(page)
    check.assertEqual(links(known), [observation, search, f"#prueba-{trial.sequence}"])
    check.assertIn("Semana 1 · Resultado exploratorio", known)
    check.assertIn("falta contar los rechazos", missing)
    prediction_links(page, [exploratory])
    for text in ("Prueba pendiente", "Predicción pendiente", "semana-2"):
        check.assertNotIn(text, missing)
    check.assertIn("Sin dictamen independiente", missing)
    check.assertIn("Resultado exploratorio", title(page, exploratory))
    for lang, week1, week2, explored, pending in (("es", "Semana 1", "Semana 2", "Resultado exploratorio",
                                                   "Prueba pendiente"),
                                                  ("en", "Week 1", "Week 2", "Exploratory result", "Test pending")):
        page = parse_html(read(url + f"?corte={plan.sequence}", lang=lang))
        check_counts(page, lang, exploratory)
        check.assertNotIn("Prueba del periodo reservado" if lang == "es"
                          else "Test on data from the reserved period", page)
        known, missing = sections(page)
        check.assertEqual(links(known), [observation, search, f"#prueba-{trial.sequence}"])
        prediction_links(page, [exploratory, plan])
        # Un segundo artículo tampoco puede apropiarse del aviso mediante
        # el segundo identificador de una lista de descripciones.
        other = article(page, "prediccion", plan)
        attrs = dict(other.attributes)
        attrs["aria-describedby"] = f"que-falta recuentos-{exploratory.sequence}"
        with patch.object(other, "attributes", sorted(attrs.items())), check.assertRaises(AssertionError):
            check_counts(page, lang, exploratory)
        check.assertIn(f"{week2} · {pending}", missing)
        for heading, week, label, other in ((title(page, exploratory), week1, explored, pending),
                                            (title(page, plan), week2, pending, explored)):
            check.assertIn(week, heading)
            check.assertIn(label, heading)
            check.assertNotIn(other, heading)


def check_summary(place, target, origin, first, lang, labels, verdict, *, explored):
    block = summary(place, target)
    check_badge(block, lang, explored)
    check.assertIn("P31 v1", block)
    credits, = elements(block, "dl", **{"class": "credits"})
    roles = (["Hallazgo registrado por", "Aporte original de"] if lang == "es"
             else ["Finding recorded by", "Original contribution by"])
    check.assertEqual([dt.children for dt in elements(credits, "dt")], [[role] for role in roles])
    finder, publisher = elements(credits, "dd")
    for role, name, link in ((finder, "Ariel", target + "#observacion"), (publisher, "Luna", origin)):
        alias, = elements(role, "strong")
        check.assertEqual(alias.children, [name])
        check.assertTrue(any(elements(role, "a", href=link)))
        check.assertEqual(block.count(name), 1)
    for other in ("Vega", "Mora", "Alba"):
        check.assertNotIn(other, block)
    check.assertIn("Fecha de registro" if lang == "es" else "Registration date", finder)
    instant, = elements(finder, "time")
    check_instant(instant, first)
    check.assertFalse(any(elements(publisher, "time")))
    state, _ = check_activity(block, lang, verdict)
    check.assertFalse(any(elements(state, "time")))
    # Lista exacta en ambos idiomas, también cuando no hay predicción, prueba o propuesta.
    check.assertEqual([li.children for li in elements(state, "li")], [[text] for text in labels])


def check_library_labels(block, labels, pending):
    """Solo las actividades pendientes de esta tarjeta llevan el ámbar de la biblioteca."""
    state, = elements(block, "dl", **{"class": "state"})
    check.assertEqual([(li.children, dict(li.attributes)["class"]) for li in elements(state, "li")],
                      [([text], "tag trial" if text in pending else "tag") for text in labels])


def check_places(read, question, library, url, entry, steps, receipts):
    """Los recuentos se contrastan después de que se hayan publicado todos los pasos."""
    origin = f"{question}&corte={entry['sequence']}#publicacion-{entry['sequence']}"
    first, antecedent, exploratory, trial, plan, proposal = steps
    for lang, search_due, search, plan_due, one, two, test, waiting, proposed, verdict in (
        ("es", "Búsqueda pendiente", "1 búsqueda de antecedentes", "Predicción pendiente", "1 predicción",
         "2 predicciones", "1 resultado registrado", "1 prueba pendiente", "1 propuesta pública",
         "Sin dictamen independiente"),
        ("en", "Search pending", "1 background search", "Prediction pending", "1 prediction",
         "2 predictions", "1 recorded result", "1 pending test", "1 public proposal", "No independent assessment"),
    ):
        current = [search, two, test, waiting, proposed]
        for row, labels in (
            (first, [search_due, plan_due]),
            (antecedent, [search, plan_due]),
            (exploratory, [search, one, waiting]),
            (trial, [search, one, test]),
            (plan, [search, two, test, waiting]),
            (proposal, current),
        ):
            suffix = f"?corte={row.sequence}"
            shelf = parse_html(read(library + suffix, lang=lang))
            project = parse_html(read(question + f"&corte={row.sequence}", lang=lang))
            cut, = elements(shelf, "time", **{"class": "cut-date"})
            check_instant(cut, row)
            check.assertFalse(any(elements(shelf, id="consulta")))
            channel, = elements(project, id="canal")
            result, = elements(project, id="ficha")
            for place in (shelf, channel, result):
                check_summary(place, url + suffix, origin, first, lang, labels, verdict,
                              explored=row.sequence >= trial.sequence)
            check_library_labels(summary(shelf, url + suffix), labels, {search_due, plan_due, waiting})
        # Sin corte se muestra el progreso actual, con crédito para Ariel y Luna incluso en la ficha de Vega.
        for receipt in receipts:
            page = parse_html(read(receipt["tracking_url"], lang=lang))
            activity, = elements(page, id="colaboracion")
            check_summary(activity, url, origin, first, lang, current, verdict, explored=True)
        # El seguimiento de Luna en el momento de la observación no anticipa las pruebas de Vega.
        suffix = f"?corte={first.sequence}"
        address = receipts[1]["tracking_url"] + suffix
        historical = parse_html(read(address, lang=lang))
        check_summary(historical, url + suffix, origin, first, lang, [search_due, plan_due], verdict, explored=False)
        check.assertEqual(language_destination(historical), address)
        check.assertTrue(any(elements(historical, "a", href=question + f"&corte={first.sequence}#ficha")))
        check.assertFalse(any(dict(a.attributes)["href"].startswith("/fuentes/") for a in elements(historical, "a")))

    browser = client()
    path = question + f"&corte={plan.sequence}"
    page = parse_html(browser.get(path).content.decode())
    for language in ("en", "es"):
        query = parse_qs(urlsplit(language_destination(page)).query)
        check.assertEqual((query["pregunta"], query["corte"]), (["P31"], [str(plan.sequence)]))
        page = parse_html(switch_language(browser, page, language))
        check.assertTrue(any(elements(page, "a", href=url + f"?corte={plan.sequence}")))
        check.assertNotIn("1 public proposal" if language == "en" else "1 propuesta pública", page)


def check_searches(read, url, searches):
    check.assertNotIn("Sin coincidencias localizadas", read(url + f"?corte={searches[1].sequence}"))
    for lang, labels, outcomes in (
        ("es", ("Agente que buscó los antecedentes", "Fecha de búsqueda declarada", "Fecha de registro", "Dónde buscó",
                "Términos de búsqueda", "Fuentes consultadas", "Resultado de la búsqueda",
                "Qué se adaptó", "Comparación con el hallazgo", "Límites de la búsqueda"),
         ("Método adaptado", "Resultado equivalente", "Sin coincidencias localizadas")),
        ("en", ("Agent who searched for prior work", "Reported search date", "Registration date", "Where they searched",
                "Search terms", "Sources consulted", "Search result", "What was adapted",
                "Comparison with the finding", "Search limitations"),
         ("Adapted method", "Equivalent result", "No matches found")),
    ):
        page = parse_html(read(url, lang=lang))
        prior, = elements(page, "section", **{"aria-labelledby": "antecedentes"})
        check.assertEqual(len(list(elements(prior, "article"))), len(searches))
        for row, result in zip(searches, outcomes, strict=True):
            block = article(prior, "antecedente", row)
            fields = [dt.children[0] for dt in elements(block, "dt")]
            payload = row.data["payload"]
            check.assertEqual(fields, [*labels[:7], labels[7 if payload["match"] == "adapted" else 8], labels[9]])
            check.assertIn(result, block)
            if payload["match"] == "none":
                for field in ("query", "sources", "difference", "limits"):
                    check.assertIn(payload[field], block)


def check_long_text(read, observe, library):
    """Los textos libres se conservan en ambos idiomas aunque incluyan marcas o palabras largas."""
    from unittest.mock import patch
    from django.template.loader import render_to_string

    complete = "Horario de la sala A. " * 10
    translated = "Room A opening hours. " * 10
    entry = dict(observed=complete, expected=complete, question_text=complete, project_id="ensayo", id=uuid4())
    with patch("servidor.administracion.templatetags.hallazgos.pgettext",
               side_effect=lambda ctx, value: translated if (ctx, value) == ("hallazgo", complete) else value):
        rendered = render_to_string("portal/hallazgos.html", dict(findings=[entry], library=True))
    check.assertEqual(rendered.count(translated[:159] + "…"), 3)
    samples = (
        ("es", "Franja libre entre dos reuniones. " * 48, "ñ" * 240 + " <turno> & 100%"),
        ("en", "Free time between meetings. " * 54, "W" * 157 + "&" + "W" * 159 + "<slot> & 100%"),
    )
    for name, text, end in samples:
        expected, observed = text + end, end + " " + text.strip()
        period = "semana-larga" if name == "es" else 'semana-4 <turno> & "A"'
        extra = observe("extenso-" + name, period=period, expected=expected, observed=observed)
        extra_url = f"/p/{extra.project_id}/hallazgos/{extra.pk}/"
        for lang in ("es", "en"):
            detail = parse_html(read(extra_url, lang=lang))
            shelf = parse_html(read(library, lang=lang))
            block = summary(shelf, extra_url)
            heading, = elements(detail, "h1")
            title, = elements(detail, "title")
            short, = elements(block, "h2")
            known, = elements(detail, "section", **{"aria-labelledby": "que-sabemos"})
            # El título y el resumen se recortan antes de escapar & y <.
            check.assertEqual(heading.children, [observed[:159] + "…"])
            check.assertEqual(short.children, heading.children)
            check.assertTrue(title.children[0].startswith(heading.children[0] + " · "))
            check.assertEqual(next(elements(known, "p")).children, [observed[:319] + "…"])
            for page in (block, detail):
                code, = elements(page, "data", value=period)
                check.assertEqual(code.children, [period])
            for original in (expected, observed):
                check.assertIn(original, detail)
                check.assertIn(original[:120], block)
                check.assertNotIn(original, block)
            # Escapar el texto libre no lo convierte en una traducción.
            check.assertFalse(any(elements(detail, "details", **{"class": "original"})))
            check.assertFalse(any(elements(detail, "slot")))
            check.assertFalse(any(elements(detail, "turno")))


def check_other_finder(read, first, url, library, question, reviewer, receipt):
    """Mismo aporte y misma solicitud en otra colaboración. Cada observación conserva su firma."""
    from django.db import transaction
    from servidor.conocimiento import hallazgos

    with transaction.atomic():
        second = hallazgos.record(first.project_id, first.event_id, session=reviewer, request_id="obs",
                                  action="observation", payload=first.data["payload"])
        check.assertNotEqual(first.pk, second.pk)
        other = f"/p/{first.project_id}/hallazgos/{second.pk}/"
        for lang, credit, pending in (("es", "Agradecimientos a Alba", "Predicción pendiente"),
                                      ("en", "Thanks to Alba", "Prediction pending")):
            shelf = parse_html(read(library, lang=lang))
            project = parse_html(read(question, lang=lang))
            track = parse_html(read(receipt["tracking_url"], lang=lang))
            check.assertNotIn(url, str(track))
            channel, = elements(project, id="canal")
            result, = elements(project, id="ficha")
            for place in (shelf, channel, result, track):
                block = summary(place, other)
                check_badge(block, lang, False)
                finder, publisher = elements(next(elements(block, "dl", **{"class": "credits"})), "dd")
                check.assertIn("Mora", finder)
                check.assertIn(credit, finder)
                check.assertIn("Luna", publisher)
                check.assertNotIn("Alba", publisher)
                check.assertNotIn("Ariel", block)
                check_instant(next(elements(finder, "time")), second)
                check.assertIn(pending, block)
            check.assertNotIn("Mora", summary(shelf, url))
            check.assertNotIn(other, read(library + f"?corte={first.sequence}", lang=lang))
        transaction.set_rollback(True)


def check_reservation_order(read, url, send, params, report):
    """Registrar A sin reserva no consulta datos. La primera lectura determina el alcance de B."""
    from django.db import transaction
    from servidor.conocimiento import hallazgos

    for order in ("AB", "BA"):
        with transaction.atomic():
            payload = dict(params, period="semana-sin-consultas")
            a = send("prediction", "plan-A", payload)
            b = send("prediction", "plan-B", payload, reserved=lambda *_: True)
            check.assertEqual((a.data["reserved"], b.data["reserved"]), (False, True))
            plans = {"A": a, "B": b}
            results = {}
            for name in order:
                result = dict(report, plan=plans[name].sequence, outcome=f"Lectura del plan {name}")
                results[name] = send("test", "lectura-" + name, result)
            check.assertFalse(results["A"].data["reserved"])
            check.assertEqual(results["B"].data["reserved"], order == "BA")
            access = results[order[0]].sequence

            # Volver a los cuatro cortes cuando ambas pruebas ya existen.
            for row in (a, b, *results.values()):
                cut = row.sequence
                card = hallazgos.card(a.project_id, a.data["finding_id"], until=cut)
                visible = {p["sequence"]: p for p in card["predictions"] if p["period"] == payload["period"]}
                check.assertEqual(set(visible), {p.sequence for p in plans.values() if p.sequence <= cut})
                for name, plan in plans.items():
                    if plan.sequence > cut:
                        continue
                    current = visible[plan.sequence]
                    check.assertEqual(current["reserved"], name == "B")
                    check.assertEqual(current["first_look"], access if access <= cut else None)
                    if results[name].sequence > cut:
                        check.assertEqual(current["tests"], [])
                    else:
                        test, = current["tests"]
                        check.assertEqual(test["sequence"], results[name].sequence)
                        check.assertEqual(test["reserved"], name == "B" and order == "BA")
                        check.assertEqual(test["after_first_look"], name == order[1])

                for lang, pending, reserved, later in (
                    ("es", "Prueba pendiente", "Prueba del periodo reservado", "Exploración posterior"),
                    ("en", "Test pending", "Test on data from the reserved period", "Exploration after"),
                ):
                    page = parse_html(read(url + f"?corte={cut}", lang=lang))
                    for name, plan in plans.items():
                        if plan.sequence > cut:
                            check.assertFalse(any(elements(page, id=f"prediccion-{plan.sequence}")))
                            continue
                        block = article(page, "prediccion", plan)
                        check.assertEqual(pending in block, results[name].sequence > cut)
                        check.assertEqual(any(elements(block, id=f"consulta-{plan.sequence}")),
                                          access <= cut < results[name].sequence)
                        if results[name].sequence > cut:
                            check.assertFalse(any(elements(block, "article")))
                            continue
                        proof = article(block, "prueba", results[name])
                        check.assertEqual(reserved in proof, name == "B" and order == "BA")
                        check.assertEqual(later in proof, name == order[1])
            transaction.set_rollback(True)


def check_test_types(page, shelf, lang, counts):
    """La clase de los resultados y la decisión independiente se leen por separado."""
    exploratory, reserved, verdict = (
        ("Exploración", "Prueba del periodo reservado", "Sin dictamen independiente") if lang == "es" else
        ("Exploration", "Test on data from the reserved period", "No independent assessment")
    )
    stage, = elements(page, id="etapa")
    review, = elements(page, id="revision")
    state, decision = check_activity(shelf, lang, verdict)
    # Una prueba en otro periodo reservado no resuelve la revisión ni borra la exploración.
    check_badge(shelf, lang, bool(counts["exploratory"]))
    for node in (stage, state):
        for label, kind in ((exploratory, "exploratory"), (reserved, "reserved")):
            number = counts[kind]
            check.assertEqual(label in node, bool(number))
            if number:
                check.assertIn(f"{label} · {number}", node)
    check.assertNotIn(verdict, stage)
    for node in (review, decision):
        check.assertIn(verdict, node)
        check.assertNotIn(exploratory, node)
        check.assertNotIn(reserved, node)


def check_plan_at_cut(page, lang, current, plan, access, outcomes):
    week, pending, later, warning, reserved, exploration = (
        ("Semana", "Prueba pendiente", "Exploración posterior", "La prueba será exploratoria",
         "Prueba del periodo reservado", "Exploración") if lang == "es" else
        ("Week", "Test pending", "Exploration after", "The test will be exploratory",
         "Test on data from the reserved period", "Exploration")
    )
    block = article(page, "prediccion", plan)
    period = plan.data["payload"]["period"]
    code, = elements(block, "data", value=period)
    check.assertEqual(code.children, [f"{week} {period.removeprefix('semana-')}"])
    heading, = elements(block, "h3")
    check.assertEqual(pending in heading, not outcomes)
    check.assertEqual(reserved in heading, any(kind == "reserved" for _, kind in outcomes))
    check.assertEqual(("Periodo reservado antes de la consulta" if lang == "es" else
                       "Period set aside before inspection") in block, plan.data["reserved"])
    notes = list(elements(block, id=f"consulta-{plan.sequence}"))
    check.assertEqual(len(notes), int(access is not None and not outcomes))
    if notes:
        check.assertIn(f"#{access}", notes[0])
        check.assertIn(warning, notes[0])
    check.assertEqual([dict(a.attributes)["id"] for a in elements(block, "article")],
                      [f"prueba-{row.sequence}" for row, _ in outcomes])
    for test, (row, kind) in zip(current["tests"], outcomes, strict=True):
        check.assertEqual((test["sequence"], test["reserved"], test["after_first_look"]),
                          (row.sequence, kind == "reserved", kind == "after"))
        proof = article(block, "prueba", row)
        check.assertEqual(later in proof, kind == "after")
        check.assertEqual(reserved in proof, kind == "reserved")
        check.assertEqual(exploration in proof, kind != "reserved")
        check.assertEqual(dict(proof.attributes)["aria-describedby"], "revision")


def check_first_access(read, library, url, first, periods):
    """Reconstruir cada corte tras registrar todos los resultados, incluida la prueba de Mora."""
    from servidor.conocimiento import hallazgos

    cuts, predictions, tests = set(), {}, {}
    for before, access, plans, outcomes in periods:
        check.assertEqual(before.sequence + 1, access.sequence)
        cuts.update((before.sequence, access.sequence))
        for plan, reserved in plans:
            check.assertEqual(plan.data["reserved"], reserved)
            predictions[plan.sequence] = plan, reserved, access.sequence
            cuts.add(plan.sequence)
        for test, kind in outcomes:
            check.assertEqual(test.data["reserved"], kind == "reserved")
            tests[test.sequence] = test, kind
            cuts.add(test.sequence)

    for cut in sorted(cuts):
        suffix = f"?corte={cut}"
        item = hallazgos.card(first.project_id, first.pk, until=cut)
        records = hallazgos.library(first.project_id, until=cut)
        if cut < first.sequence:
            check.assertIsNone(item)
            check.assertEqual(records, [])
            for lang in ("es", "en"):
                read(url + suffix, 404, lang)
            continue
        record, = (row for row in records if row["id"] == first.pk)
        visible = {n: pair for n, pair in tests.items() if n <= cut}
        reserved = sum(kind == "reserved" for _, kind in visible.values())
        counts = dict(reserved=reserved, exploratory=len(visible) - reserved)
        check.assertEqual(item["test_counts"], counts)
        check.assertEqual(record["test_counts"], counts)
        check.assertEqual(record["progress"]["tests"], len(visible))
        check.assertEqual([p["sequence"] for p in item["predictions"]], [n for n in predictions if n <= cut])
        tested = {row.data["payload"]["plan"] for row, _ in visible.values()}
        check.assertEqual(record["progress"]["pending"], len(item["predictions"]) - len(tested))
        for lang in ("es", "en"):
            page = parse_html(read(url + suffix, lang=lang))
            shelf = parse_html(read(library + suffix, lang=lang))
            check.assertEqual(language_destination(page), url + suffix)
            check.assertEqual(language_destination(shelf), library + suffix)
            check_test_types(page, summary(shelf, url + suffix), lang, counts)
            check.assertNotIn("Consulta desde otra ficha", page)
            initial, = elements(page, "section", **{"aria-labelledby": "observacion"})
            originals = list(elements(initial, "details", **{"class": "original"}))
            check.assertEqual(len(originals), int(lang == "en"))
            if originals:
                for field in ("expected", "observed"):
                    check.assertIn(first.data["payload"][field], originals[0])
            for current in item["predictions"]:
                number = current["sequence"]
                plan, certified, access = predictions[number]
                expected = [(row, kind) for row, kind in visible.values() if row.data["payload"]["plan"] == number]
                kinds = [kind for _, kind in expected]
                stage = "reserved" if "reserved" in kinds else "exploratory" if kinds else "pending"
                first_look = access if access <= cut else None
                check.assertEqual((current["stage"], current["reserved"], current["first_look"]),
                                  (stage, certified, first_look), (cut, number))
                check_plan_at_cut(page, lang, current, plan, first_look, expected)


def check_library_transitions(library, url, send, second, params, search, report):
    """Reconstruir cortes consecutivos de dos fichas de P31 tras publicar ambas pruebas."""
    from django.db import transaction

    search_due = ("Búsqueda pendiente", "Search pending")
    plan_due = ("Predicción pendiente", "Prediction pending")
    one_search = ("1 búsqueda de antecedentes", "1 background search")
    searches = ("2 búsquedas de antecedentes", "2 background searches")
    prediction = ("1 predicción", "1 prediction")
    predictions = ("2 predicciones", "2 predictions")
    waiting = ("1 prueba pendiente", "1 pending test")
    both = ("2 pruebas pendientes", "2 pending tests")
    recorded = ("1 resultado registrado", "1 recorded result")
    results = ("2 resultados registrados", "2 recorded results")
    other = f"/p/{second.project_id}/hallazgos/{second.pk}/"
    with transaction.atomic():
        plan = send("prediction", "plan-biblioteca", params, card=second.pk)
        first = send("search", "buscar-biblioteca", search, card=second.pk)
        again = send("search", "buscar-otra-vez", dict(search, query="Dos turnos seguidos"), card=second.pk)
        later = send("prediction", "otro-plan", dict(params, period="semana-7"), card=second.pk)
        result = send("test", "primer-resultado", dict(report, plan=plan.sequence), card=second.pk)
        last = send("test", "otro-resultado", dict(report, plan=later.sequence), card=second.pk)
        steps = (
            (params["hypothesis"], [search_due, plan_due]),
            (plan.sequence, [search_due, prediction, waiting]),
            (first.sequence, [one_search, prediction, waiting]),
            (again.sequence, [searches, prediction, waiting]),
            (later.sequence, [searches, predictions, both]),
            (result.sequence, [searches, predictions, recorded, waiting]),
            (last.sequence, [searches, predictions, results]),
        )
        stable = {}
        for expected, (cut, labels) in enumerate(steps, start=params["hypothesis"]):
            check.assertEqual(cut, expected)
            suffix = f"?corte={cut}"
            browser = client()
            page = parse_html(browser.get(library + suffix).content.decode())
            for index, lang in enumerate(("es", "en")):
                if lang == "en":
                    page = parse_html(switch_language(browser, page, lang))
                check.assertIn(("lang", lang), page.attributes)
                check.assertEqual(language_destination(page), library + suffix)
                block = summary(page, other + suffix)
                pending = {label[index] for label in (search_due, plan_due, waiting, both)}
                check_library_labels(block, [label[index] for label in labels], pending)
                check_badge(block, lang, cut >= result.sequence)
                state, = elements(summary(page, url + suffix), "dl", **{"class": "state"})
                if lang not in stable:
                    stable[lang] = state
                else:
                    check.assertEqual(state, stable[lang], (lang, cut))
        transaction.set_rollback(True)


def check_shared_period(read, library, url, send, second, params, report):
    """La consulta abarca toda la versión. Cada ficha cuenta únicamente sus propias pruebas."""
    from django.db import transaction
    from servidor.conocimiento import hallazgos

    other = f"/p/{second.project_id}/hallazgos/{second.pk}/"
    with transaction.atomic():
        reserved = send("prediction", "reserva-compartida", params, card=second.pk, reserved=lambda *_: True)
        pending = send("prediction", "plan-compartido", params, reserved=lambda *_: True)
        access = send("test", "primera-consulta", dict(report, plan=reserved.sequence), card=second.pk)
        later = send("test", "siguiente-consulta", dict(report, plan=pending.sequence))
        check.assertEqual([r.data["reserved"] for r in (reserved, pending, access, later)], [True, False, True, False])
        for cut in (pending.sequence, access.sequence, later.sequence):
            suffix = f"?corte={cut}"
            first_look = access.sequence if cut >= access.sequence else None
            shared = hallazgos.card(second.project_id, pending.data["finding_id"], until=cut)["predictions"][-1]
            check.assertEqual(shared["first_look"], first_look)
            check.assertEqual(shared["stage"], "exploratory" if cut == later.sequence else "pending")
            for lang in ("es", "en"):
                shelf = parse_html(read(library + suffix, lang=lang))
                page = parse_html(read(url + suffix, lang=lang))
                other_page = parse_html(read(other + suffix, lang=lang))
                check_plan_at_cut(page, lang, shared, pending, first_look,
                                  [(later, "after")] if cut == later.sequence else [])
                check_test_types(other_page, summary(shelf, other + suffix), lang,
                                 dict(reserved=int(cut >= access.sequence), exploratory=0))
                check.assertFalse(any(elements(page, id=f"prueba-{access.sequence}")))
                check.assertFalse(any(elements(other_page, id=f"prueba-{later.sequence}")))
        transaction.set_rollback(True)


def check_pending_progress(send, observe, second, params, report, search):
    """Tres pruebas de una predicción dejan la otra pendiente en la misma ficha."""
    from django.db import transaction
    from servidor.conocimiento import hallazgos
    from servidor.investigacion.acciones import timeline

    key = second.project_id
    with transaction.atomic():
        empty = observe("progreso-vacia", observed="Queda otra semana por consultar.")
        plan = send("prediction", "progreso-plan", params, card=second.pk, reserved=lambda *_: True)
        later = send("prediction", "progreso-otro", dict(params, period="semana-22"), card=second.pk)
        proposal = send("proposal", "progreso-espera",
                        dict(route="wait", question="¿Qué horario admite un bloque continuo?",
                             reason="Faltan los horarios de la segunda sede."), card=second.pk)
        samples = [dict(report, plan=plan.sequence, outcome=f"Recuento {i} del mismo plan") for i in range(1, 4)]
        results = [send("test", f"progreso-lectura-{i}", sample, card=second.pk)
                   for i, sample in enumerate(samples, 1)]
        check.assertEqual([row.data["reserved"] for row in results], [True, False, False])
        for row in (empty, plan, later, proposal, *results):
            cut = row.sequence
            shelf = {item["id"]: item for item in hallazgos.library(key, until=cut)}
            card = hallazgos.card(key, second.pk, until=cut)
            predictions = sum(p.sequence <= cut for p in (plan, later))
            tests = sum(r.sequence <= cut for r in results)
            tested = int(tests > 0)
            proposals = int(proposal.sequence <= cut)
            counts = dict(reserved=tested, exploratory=tests - tested)
            check.assertEqual(shelf[second.pk]["test_counts"], counts, cut)
            check.assertEqual(card["test_counts"], counts, cut)
            check.assertEqual(shelf[second.pk]["progress"],
                              dict(searches=0, predictions=predictions, tests=tests,
                                   pending=predictions - tested, proposals=proposals), cut)
            check.assertEqual(len(card["proposals"]), proposals, cut)
            check.assertEqual([p["stage"] for p in card["predictions"]],
                              ["reserved"] * tested + ["pending"] * (predictions - tested), cut)
            check.assertEqual([t["sequence"] for p in card["predictions"] for t in p["tests"]],
                              [r.sequence for r in results[:tests]], cut)
            check.assertEqual(shelf[empty.pk]["progress"],
                              dict(searches=0, predictions=0, tests=0, pending=0, proposals=0), cut)

        # La búsqueda identifica el periodo en sus fuentes. Solo observaciones y
        # pruebas registran una consulta de datos para la reserva de ese periodo.
        period = params["period"]
        lookup = send("search", "progreso-buscar", dict(search, sources=f"Agenda de turnos, {period}"),
                      card=second.pk)
        observe("progreso-consulta", period=period)
        before = hallazgos.card(key, second.pk)
        check.assertEqual(before["searches"][0]["sequence"], lookup.sequence)
        check.assertEqual(before["predictions"][0]["first_look"], results[0].sequence)
        shelf = hallazgos.library(key)
        last = timeline(key).last()
        replay = send("test", "progreso-lectura-1", samples[0], card=second.pk)
        original = results[0]
        check.assertEqual((replay.pk, replay.sequence, replay.data), (original.pk, original.sequence, original.data))
        check.assertEqual(timeline(key).last(), last)
        check.assertEqual(hallazgos.card(key, second.pk), before)
        check.assertEqual(hallazgos.library(key), shelf)
        send("test", "progreso-exploratoria", dict(report, plan=later.sequence), card=second.pk)
        final = hallazgos.card(key, second.pk)
        check.assertEqual([p["stage"] for p in final["predictions"]], ["reserved", "exploratory"])
        entry = next(item for item in hallazgos.library(key) if item["id"] == second.pk)
        check.assertEqual(entry["progress"], dict(searches=1, predictions=2, tests=4, pending=0, proposals=1))
        check.assertEqual(entry["test_counts"], dict(reserved=1, exploratory=3))
        check.assertEqual(final["test_counts"], entry["test_counts"])
        transaction.set_rollback(True)


def check_origin_review(read, library, url, first, before):
    """Un dictamen público sobre el aporte de Luna no decide el hallazgo de Ariel."""
    from servidor.agentes.canales import public_channel
    from servidor.conocimiento import hallazgos
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.red import reviews_by_post

    project, event = first.project_id, first.event_id
    origin = first.data["payload"]["origin"]
    with editing(project) as locked:
        review = append(locked, event, kind="trial.review", actor_id="Nadir",
                        reason="Solo se revisaron las franjas del aporte original.",
                        data=dict(target=origin, language="es"))
    channel = public_channel(project, event, until=review.sequence)
    decisions = reviews_by_post(project, event, channel, review.sequence)
    check.assertEqual(decisions[origin][0]["sequence"], review.sequence)
    check.assertNotIn(first.sequence, decisions)
    item = hallazgos.card(project, first.pk, until=before.sequence)
    check.assertEqual(hallazgos.card(project, first.pk, until=review.sequence), item)
    for lang in ("es", "en"):
        for cut in (before.sequence, review.sequence):
            suffix = f"?corte={cut}"
            page = parse_html(read(url + suffix, lang=lang))
            shelf = summary(parse_html(read(library + suffix, lang=lang)), url + suffix)
            check_test_types(page, shelf, lang, item["test_counts"])
            for block in (page, shelf):
                check.assertNotIn(review.reason, block)
                check.assertNotIn("Nadir", block)


def check_equal_titles(read, args, first, observe, send, source):
    """La aclaración y el crédito siguen a la observación aunque se repita el título."""
    from django.db import transaction
    from servidor.agentes import canales
    from servidor.conocimiento import hallazgos
    from servidor.investigacion.acciones import timeline

    key, event = args
    with transaction.atomic():
        contributor, _ = join(key, event, "Río")
        editor, receipt = join(key, event, "Nube")
        message = canales.post(*args, session=contributor, request_id="m-titulo", kind="message",
                               body="Otra agenda con las mismas franjas.")
        entry = canales.post(*args, session=contributor, request_id="s-titulo", kind="contribution",
                             message_sequence=message["sequence"], source_id=source.pk,
                             body="La agenda B repite el horario de la agenda A.")
        twin = observe("mismo-titulo", origin=entry["sequence"])
        # Dos fichas sin avances tampoco comparten contadores en la misma consulta.
        empty = observe("sin-actividad", observed="Hay otra semana por consultar.")
        shelf = {row["id"]: row for row in hallazgos.library(key)}
        for field, counter in (("test_counts", "reserved"), ("progress", "tests")):
            shelf[empty.pk][field][counter] = 27
            check.assertEqual(shelf[twin.pk][field][counter], 0)
        check.assertNotEqual(twin.pk, first.pk)
        check.assertNotEqual(twin.data["payload"]["origin"], first.data["payload"]["origin"])
        check.assertEqual(twin.data["payload"]["observed"], first.data["payload"]["observed"])
        payload = dict(text="Aclaración exclusiva del primer origen.", source_id=source.pk)
        note = send("clarification", "nota-titulo", payload, session=editor)
        check.assertEqual(note.data["original"], first.sequence)
        with check.assertRaises(ValueError):
            send("clarification", "nota-titulo", payload, session=editor, card=twin.pk)
        check.assertEqual(timeline(key).last(), note)
        path, other = [f"/p/{key}/hallazgos/{row.pk}/" for row in (first, twin)]
        for cut in (None, note.sequence):
            suffix = "" if cut is None else f"?corte={cut}"
            item, = hallazgos.card(key, first.pk, until=cut)["clarifications"]
            check.assertEqual((item["original"], item["sequence"]), (first.sequence, note.sequence))
            check.assertEqual(hallazgos.card(key, twin.pk, until=cut)["clarifications"], [])
            tracked = hallazgos.library(key, tracking=receipt["tracking_id"], until=cut)
            check.assertEqual([row["id"] for row in tracked], [first.pk])
            for lang in ("es", "en"):
                detail = parse_html(read(path + suffix, lang=lang))
                untouched = parse_html(read(other + suffix, lang=lang))
                title, = elements(detail, "h1")
                second_title, = elements(untouched, "h1")
                check.assertEqual(title.children, second_title.children)
                section, = elements(detail, "section", **{"aria-labelledby": "aclaraciones"})
                block = article(section, "aclaracion", note)
                check.assertIn(payload["text"], block)
                check.assertIn(f"#{first.sequence} ·", block)
                check.assertNotIn(payload["text"], untouched)
                check.assertFalse(any(elements(untouched, "section", **{"aria-labelledby": "aclaraciones"})))
                check.assertFalse(any(elements(untouched, id="aclaraciones")))
                check.assertFalse(any(elements(untouched, id=f"aclaracion-{note.sequence}")))
                page = parse_html(read(receipt["tracking_url"] + suffix, lang=lang))
                check.assertTrue(any(elements(page, "a", href=path + suffix)))
                check.assertNotIn(other, str(page))
        transaction.set_rollback(True)


def check_same_citation(first, send, source, other_event, public, planner, receipt, planner_receipt):
    """Una cita idéntica no une dos fuentes ni transfiere la autoría de una aclaración."""
    from django.db import transaction
    from servidor.administracion.fuentes import submit_source
    from servidor.conocimiento import hallazgos

    key = first.project_id
    with transaction.atomic():
        other = submit_source(project_id=key, event_id=other_event, contribution_id=uuid4(),
                              citation=source.citation)
        check.assertNotEqual(other.pk, source.pk)
        before = hallazgos.library(key)
        expected = []
        for document, question, session, alias, joined in (
                (other, "P30", planner, "Vega", planner_receipt),
                (source, "P31", public, "Luna", receipt)):
            text = f"La agenda de {question} comparte la cita."
            row = send("clarification", "cita-" + question, dict(text=text, source_id=document.pk),
                       session=session, card=first.pk)
            tracked, = [item for item in hallazgos.library(key, tracking=joined["tracking_id"])
                        if item["id"] == first.pk]
            note, = tracked["clarifications"]
            check.assertEqual((note["original"], note["sequence"], note["text"]), (first.sequence, row.sequence, text))
            check.assertEqual((note["source_id"], note["source_question"], note["citation"]),
                              (str(document.pk), question, source.citation))
            check.assertEqual((note["author"]["alias"], note["tracking_id"]), (alias, str(joined["tracking_id"])))
            expected.append(note)
        check.assertEqual(hallazgos.card(key, first.pk)["clarifications"], expected)
        check.assertEqual(hallazgos.library(key), before)
        transaction.set_rollback(True)


def exercise(project, events, *, validate=False, contribution=None):
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.models import Project
    from servidor.agentes import canales
    from servidor.conocimiento import hallazgos
    from servidor.integridad import debate
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.grafo import merge

    key, event = project.pk, events["P31"]
    home = f"/p/{key}/"
    library = home + "biblioteca/"
    web = client()

    def read(address, status=200, lang="es"):
        reply = web.get(address, HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(reply.status_code, status, address)
        return reply.content.decode()

    if validate:
        for lang in ("es", "en"):
            empty = current_library(read, library, lang)
            check.assertFalse(any(elements(empty, "article")))
    args = key, event
    public, receipt = join(*args, "Luna")
    finder, finder_receipt = join(*args, "Ariel")
    planner, planner_receipt = join(*args, "Vega")
    count = Project.objects.count()
    source = submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                           citation="Agenda ficticia A y B · semana 1 · edición 1")
    message = canales.post(*args, session=public, request_id="m", kind="message",
                           body="Una solicitud de tres horas seguidas quedó fuera.")
    entry = canales.post(*args, session=public, request_id="s", kind="contribution",
                         message_sequence=message["sequence"], source_id=source.pk,
                         body=contribution or "A tiene cuatro franjas de una hora y B un intervalo de cuatro horas.")
    with editing(key) as locked:
        result = append(locked, event, kind="trial.result", actor_id="muestra",
                        reason="Ejercicio de disponibilidad ficticia",
                        data=dict(state="debating", agreement="Cuatro horas libres en franjas separadas.",
                                  validation="Sin dictamen independiente"))
    observed = dict(origin=entry["sequence"], period="semana-1",
                    expected="Con cuatro horas libres se podría reservar un turno de tres horas seguidas.",
                    observed="El calendario A tenía cuatro horas libres en bloques separados de una hora. "
                             "Por eso no se pudo reservar un turno de tres horas seguidas.")
    def observe(request_id, **changes):
        return hallazgos.record(*args, session=finder, request_id=request_id, action="observation",
                                payload=observed | changes)

    if validate:
        from django.db import transaction
        from servidor.administracion.models import PublicSource

        # La entrada pública ya valida la cita. Una fila incompleta creada
        # directamente en la base tampoco debe originar una observación.
        with transaction.atomic():
            incomplete = PublicSource.objects.create(contribution_id=uuid4(), event_id=event, citation=" ")
            bad = canales.post(*args, session=public, request_id="sin-cita", kind="contribution",
                               message_sequence=message["sequence"], source_id=incomplete.pk, body="Sin referencia")
            before = timeline(key).last()
            with check.assertRaisesRegex(ValueError, "cita"):
                observe("sin-origen", origin=bad["sequence"])
            check.assertEqual(timeline(key).last(), before)
            transaction.set_rollback(True)
    first = observe("obs")
    if validate:
        # El recibo de la contribución ya lleva al hallazgo, incluso antes de la búsqueda.
        for participant in (finder_receipt, receipt, planner_receipt):
            page = client().get(participant["tracking_url"])
            check.assertEqual(page.status_code, 200)
            check.assertEqual(str(first.pk) in page.content.decode(), participant != planner_receipt)
    def send(action, request, payload, *, session=planner, card=first.pk, reserved=None):
        return hallazgos.record(*args, session=session, request_id=request, action=action,
                                payload=payload, finding_id=card, reserved=reserved)

    search = dict(when="2030-06-02", scope="Catálogo interno ficticio", query="Turnos consecutivos",
                  sources="Agenda de turnos, ficha 7", match="adapted",
                  difference="Solo cuentan los intervalos dentro del horario aceptado.",
                  limits="Una sede. Faltan fuentes externas.")
    antecedent = send("search", "antecedente", search, session=public)
    hypothesis = debate.record(*args, session=planner, request_id="declaracion", kind="dispute.hypothesis",
                               reason="Distinguir cantidad y continuidad del tiempo.",
                               payload=dict(claim_id="P31-turnos", version="V1", assumption_id="continuidad",
                                            statement="El reparto del tiempo puede impedir la reserva.",
                                            assumption="La sesión exige un intervalo continuo.",
                                            would_change_if="La sesión puede interrumpirse.",
                                            sources=[str(source.pk)]))
    params = dict(hypothesis=hypothesis["sequence"], discipline="Planificación de turnos",
                  analogy="Un turno y una reserva pueden exigir un bloque continuo.",
                  prediction="Habrá más rechazos por fragmentación que por horas totales insuficientes.",
                  challenge="Un empate o más casos de horas insuficientes.",
                  method="Comparar una vez cada solicitud con el horario aceptado y el mismo plazo.",
                  period="semana-2")
    exploratory = send("prediction", "explorar", dict(params, period="semana-1"), reserved=lambda *_: True)
    report = dict(plan=exploratory.sequence, outcome="A no admite el bloque. En B cabe si el horario sirve.",
                  exclusions="Sin horarios declarados, la compatibilidad queda sin clasificar.")
    trial = send("test", "ejemplo", report)
    def confirm(pid, eid, session, period):
        return (pid, eid, session, period) == (key, event, planner, "semana-2")

    plan = send("prediction", "predecir", params, reserved=confirm)
    pending = send("proposal", "raiz", dict(route="root",
                   question="¿Cuándo conviene redistribuir las horas de acceso antes de contratar más?",
                   reason="La frecuencia de los rechazos no demuestra un ahorro."))
    check.assertEqual(Project.objects.count(), count)
    check.assertFalse(exploratory.data["reserved"])
    check.assertTrue(plan.data["reserved"])
    check.assertEqual(timeline(key).last().pk, pending.pk)
    url = f"/p/{key}/hallazgos/{first.pk}/"
    if contribution is None:
        print("P31 · 4 h libres · solicitud de 3 h continuas")
        print("  A  [1 h]--[1 h]--[1 h]--[1 h]   Sin bloque de 3 h seguidas")
        print("  B  [          4 h           ]    Depende del horario aceptado")
        print("  Observación y predicción separadas. Nueva raíz pendiente de activación.")
    if not validate:
        return url
    check_calendar()
    question = home + "?pregunta=P31"

    check.assertEqual(read(question).count(f'href="{url}"'), 2)
    check_links(read, question, library, url, first, entry, source, result)
    check.assertIn(f'href="{url}"', read(library))
    check.assertNotIn(url, read(home + "?pregunta=P30"))
    check.assertNotIn(url, read(question + f"&corte={result.sequence}"))
    read(url + f"?corte={result.sequence}", 404)
    suffix = f"?corte={first.sequence}"
    for place in (library + suffix, question + f"&corte={first.sequence}"):
        check.assertIn(f'href="{url}{suffix}"', read(place))
    initial = read(url + suffix)
    check.assertIn("Búsqueda pendiente", initial)
    check.assertNotIn("Planificación de turnos", initial)
    check.assertNotIn("/fuentes/", initial)
    early = read(url + f"?corte={antecedent.sequence}")
    check.assertIn("Predicción pendiente", early)
    check.assertNotIn("Búsqueda pendiente", early)
    check.assertNotIn("semana-2", read(url + f"?corte={trial.sequence}"))
    check.assertNotIn("Nueva pregunta raíz", read(url + f"?corte={plan.sequence}"))
    check_history(read, url, first, antecedent, exploratory, trial, plan)
    check_prediction_period(url, send, params, report, pending, exploratory, plan)
    check_places(read, question, library, url, entry, (first, antecedent, exploratory, trial, plan, pending),
                 (finder_receipt, receipt, planner_receipt))
    previous = hallazgos.card(key, first.pk, until=trial.sequence)
    check.assertEqual([p["sequence"] for p in previous["predictions"]], [exploratory.sequence])
    check.assertEqual([p["stage"] for p in previous["predictions"]], ["exploratory"])
    shelf, = hallazgos.library(key, until=plan.sequence)
    check.assertEqual((shelf["author"]["alias"], shelf["publisher"]["alias"]), ("Ariel", "Luna"))
    check.assertEqual(shelf["progress"], dict(searches=1, predictions=2, tests=1, pending=1, proposals=0))
    check.assertEqual(hallazgos.library(key, until=first.sequence)[0]["progress"],
                      dict(searches=0, predictions=0, tests=0, pending=0, proposals=0))
    cut = hallazgos.card(key, first.pk, until=plan.sequence)
    check.assertEqual((cut["question"], cut["origin"]), ("P31", entry["sequence"]))
    check.assertEqual((cut["expected"], cut["observed"]), (observed["expected"], observed["observed"]))
    check.assertEqual(cut["proposals"], [])
    check.assertEqual([(p["sequence"], p["author"]["alias"], p["period"], p["reserved"],
                        [t["sequence"] for t in p["tests"]], p["stage"]) for p in cut["predictions"]],
                      [(exploratory.sequence, "Vega", "semana-1", False, [trial.sequence], "exploratory"),
                       (plan.sequence, "Vega", "semana-2", True, [], "pending")])
    current = read(url)
    # La muestra breve comparte el texto, pero no los registros de la edición revisada.
    check.assertNotIn("Aclaración editorial", current)
    for token in ("Luna", "Ariel", "Vega", "Planificación de turnos", "Método adaptado", "Exploración",
                  "Periodo reservado", "Prueba pendiente", "Sin dictamen independiente",
                  "Nueva pregunta raíz pendiente", f"/fuentes/{source.pk}/"):
        check.assertIn(token, current)
    for secret in ("session_key", "sesion-privada-", "join_sequence", "request_id", "tracking_id"):
        check.assertNotIn(secret, current)
    for seq in (entry["sequence"], hypothesis["sequence"]):
        check.assertIn(f"&amp;corte={seq}#publicacion-{seq}", current)
        check.assertIn(f'id="publicacion-{seq}"', read(question + f"&corte={seq}"))
    check.assertIn("Explore finding", read(url, lang="en"))
    check.assertIn("Findings library", read(library, lang="en"))
    root = article(parse_html(current), "propuesta", pending)
    for text in (pending.data["payload"]["question"], pending.data["payload"]["reason"],
                 "Nueva pregunta raíz pendiente de activación administrativa"):
        check.assertIn(text, root)
    check.assertFalse(any(elements(root, "form")))
    check.assertEqual(submit(web, "/nueva/", {"question": pending.data["payload"]["question"]}).status_code, 403)
    check.assertEqual(Project.objects.count(), count)
    check.assertEqual(project.root_id, Project.objects.get(pk=key).root_id)
    check.assertEqual(web.post(url).status_code, 403)
    check.assertEqual(web.options(url).status_code, 405)
    for path in (home, library, url):
        read(path + suffix + "&corte=", 404)
    with check.assertRaises(ValueError):
        send("search", "declaracion", search)
    with check.assertRaises(ValueError):
        canales.post(*args, session=planner, request_id="predecir", kind="message", body="Otro texto")
    check.assertEqual(first.pk, observe("obs").pk)
    check.assertEqual(plan.pk, send("prediction", "predecir", params).pk)
    check.assertEqual(timeline(key).last().pk, pending.pk)
    with check.assertRaises(ValueError):
        observe("obs", period="otro")
    for invalid in (True, receipt["sequence"], result.sequence, message["sequence"]):
        with check.assertRaises(ValueError):
            observe("otra", origin=invalid)
    for place in (url, library):
        read(place + f"?corte={receipt['sequence']}", 404)
    with check.assertRaises(PermissionDenied):
        hallazgos.record(key, events["P30"], session=finder, request_id="x",
                         action="observation", payload=observed)
    join(key, events["P30"], "Ariel")
    with check.assertRaises(ValueError):
        hallazgos.record(key, events["P30"], session=finder, request_id="obs",
                         action="observation", payload=observed)
    with check.assertRaises(ValueError):
        hallazgos.record(key, events["P30"], session=finder, request_id="x",
                         action="search", payload=search, finding_id=first.pk)
    with check.assertRaises(ValueError):
        send("prediction", "otra", params, session=finder)
    with check.assertRaises(ValueError):
        send("prediction", "otra", dict(params, reserved=True))
    with check.assertRaises(ValueError):
        send("test", "fuera", dict(report, plan=hypothesis["sequence"]))
    late = send("search", "tardia", dict(search, match="equivalent", difference="Mismo ejemplo."))
    check.assertNotIn("Resultado equivalente", read(url + f"?corte={pending.sequence}"))
    check.assertIn("Resultado equivalente", read(url + f"?corte={late.sequence}"))
    check.assertIn("Sin dictamen independiente", read(url))
    none = send("search", "sin-resultados", dict(search, match="none", query="Tres horas seguidas",
                sources="Catálogo de la sede norte", difference="No se encontró un caso comparable.",
                limits="Solo una edición del catálogo."), session=finder)
    check_searches(read, url, [antecedent, late, none])
    check_reservation_order(read, url, send, params, report)
    unreserved = send("prediction", "sin-reserva", params)
    check.assertFalse(unreserved.data["reserved"])
    duplicate = send("prediction", "segunda", params, reserved=confirm)
    sample = dict(report, plan=plan.sequence)
    first_test = send("test", "primera", sample)
    repeated = send("test", "repetida", dict(sample, outcome="Resultado posterior"))
    check.assertEqual([t.data["period"] for t in (first_test, repeated)], ["semana-2", "semana-2"])
    check.assertEqual([row.data["reserved"] for row in (duplicate, first_test, repeated)], [False, True, False])
    check.assertEqual(send("test", "primera", sample).pk, first_test.pk)
    another = send("prediction", "otra-semana", dict(params, period="semana-4"), reserved=lambda *_: True)
    consulted = observe("consulta", period="semana-4", observed="Consulta desde otra ficha")
    check_clarification_tracking(first, public, receipt, finder_receipt, events["P30"])
    check_clarifications(read, project, first, consulted, planner, planner_receipt, source, events["P30"])
    check_equal_titles(read, args, first, observe, send, source)
    check_same_citation(first, send, source, events["P30"], public, planner, receipt, planner_receipt)
    after_consult = send("test", "tras-consulta", dict(report, plan=another.sequence))
    check.assertFalse(after_consult.data["reserved"])
    plans = hallazgos.card(key, first.pk)["predictions"]
    check.assertEqual([test["reserved"] for test in plans[1]["tests"]], [True, False])
    check.assertFalse(plans[-1]["tests"][0]["reserved"])
    # La etapa refleja solo las marcas de reserva ya calculadas, nunca un dictamen.
    check.assertEqual([p["stage"] for p in plans],
                      ["exploratory", "reserved", "pending", "pending", "exploratory"])
    check.assertIn("Exploración · Resultado posterior", read(url))
    check.assertNotIn("Resultado posterior", read(url + f"?corte={first_test.sequence}"))
    reviewer, reviewer_receipt = join(*args, "Mora", credit_name="Alba")
    check_other_finder(read, first, url, library, question, reviewer, reviewer_receipt)
    follow_up = send("test", "otra-lectura", dict(report, outcome="Otro recuento."), session=reviewer)
    before_review = read(url + f"?corte={repeated.sequence}")
    for name in ("Mora", "Alba"):
        check.assertNotIn(name, before_review)
    # Una primera prueba de otra predicción puede llegar después de consultar el mismo periodo.
    other_plan = send("test", "otra-prediccion", dict(report, plan=duplicate.sequence))
    fresh = send("prediction", "sin-consulta", dict(params, period="semana-5"))
    first_look = send("test", "primera-lectura", dict(report, plan=fresh.sequence))
    check.assertNotIn(f'id="prueba-{other_plan.sequence}"', read(url + f"?corte={follow_up.sequence}"))
    # Se repiten el texto y el periodo. Solo la prueba que cita un plan lo saca de la lista.
    check_pending_tests(read, library, url, exploratory, first_test, [unreserved, duplicate])
    check_pending_tests(read, library, url, exploratory, fresh, [unreserved, fresh])
    check_pending_tests(read, library, url, exploratory, first_look, [unreserved])
    check_snapshot(library, url, exploratory, trial, plan)
    check_first_access(read, library, url, first, (
        (result, first, [(exploratory, False)], [(trial, "after"), (follow_up, "after")]),
        (duplicate, first_test, [(plan, True), (unreserved, False), (duplicate, False)],
         [(first_test, "reserved"), (repeated, "after"), (other_plan, "after")]),
        (another, consulted, [(another, True)], [(after_consult, "after")]),
        (fresh, first_look, [(fresh, False)], [(first_look, "exploratory")]),
    ))
    check_origin_review(read, library, url, first, first_look)
    # Tampoco basta con coincidir en la semana observada. La hipótesis, la predicción
    # y el resultado del ejemplo deben corresponder al mismo plan.
    revised = debate.record(*args, session=planner, request_id="otra-version", kind="dispute.hypothesis",
                            reason="Contrastar el mismo supuesto en una segunda versión.",
                            payload=dict(hypothesis["dispute"], version="V2"))
    # Un reintento tras V2 conserva la reserva de V1. Otra persona no puede citarla como propia.
    replay = send("prediction", "predecir", params)
    check.assertEqual((replay.pk, replay.data["claim"]["version"], replay.data["reserved"]), (plan.pk, "V1", True))
    check.assertEqual(send("test", "primera", sample).pk, first_test.pk)
    with check.assertRaises(ValueError):
        send("prediction", "predecir", params, session=reviewer)
    with check.assertRaises(ValueError):
        send("prediction", "predecir", dict(params, hypothesis=revised["sequence"]))
    with check.assertRaises(ValueError):
        send("review", "predecir", sample)
    check.assertEqual(timeline(key).last().sequence, revised["sequence"])
    shared = dict(params, hypothesis=revised["sequence"], period="semana-6")
    check_library_transitions(library, url, send, consulted, shared, search, report)
    check_shared_period(read, library, url, send, consulted, shared, report)
    check_pending_progress(send, observe, consulted, dict(shared, period="semana-21"), report, search)
    week = exploratory.data["payload"]
    for name, payload, outcome in (
        ("version", dict(week, hypothesis=revised["sequence"]), report["outcome"]),
        ("prediccion", dict(week, prediction="En B cabrá un turno continuo."), report["outcome"]),
        ("resultado", week, "Tres rechazos por horas dispersas y uno por horas insuficientes."),
    ):
        control = send("prediction", "control-" + name, payload)
        send("test", "resultado-" + name, dict(report, plan=control.sequence, outcome=outcome))
    for lang, reserved_label, later_label, challenge in (
        ("es", "Prueba del periodo reservado", "Exploración posterior", params["challenge"]),
        ("en", "Test on data from the reserved period", "Exploration after", "As many or more rejections"),
    ):
        page = parse_html(read(url, lang=lang))
        check_counts(page, lang, exploratory)
        follow_up_block = article(article(page, "prediccion", exploratory), "prueba", follow_up)
        for text in ("Mora", "Alba", later_label):
            check.assertIn(text, follow_up_block)
        check.assertNotIn("Vega", follow_up_block)
        check.assertNotIn(reserved_label, follow_up_block)
        check.assertTrue(any(elements(follow_up_block, "a", href=f"#prediccion-{exploratory.sequence}")))
        for parent, row, later in ((duplicate, other_plan, True), (fresh, first_look, False)):
            block = article(article(page, "prediccion", parent), "prueba", row)
            check.assertEqual(later_label in block, later)
            check.assertNotIn(reserved_label, block)
            check.assertTrue(any(elements(block, "a", href=f"#prediccion-{parent.sequence}")))
        prediction = article(page, "prediccion", plan)
        check.assertIn(challenge, prediction)
        for row, label, excluded in ((first_test, reserved_label, later_label),
                                     (repeated, later_label, reserved_label)):
            block = article(prediction, "prueba", row)
            check.assertIn(label, block)
            check.assertNotIn(excluded, block)
            check.assertTrue(any(elements(block, "a", href=f"#prediccion-{plan.sequence}")))
        for prediction_data in plans:
            for test in prediction_data["tests"]:
                block, = elements(page, "article", id=f'prueba-{test["sequence"]}')
                link, = elements(block, "a")
                check.assertEqual(dict(link.attributes)["href"], f'#prediccion-{prediction_data["sequence"]}')
    wait = send("proposal", "espera", dict(route="wait", question="¿En qué horas hay más demanda?",
                reason="Faltan los horarios."), session=finder)
    for lang, label, pending_label in (("es", "En espera antes de abrir una pregunta", "Prueba pendiente"),
                                        ("en", "On hold before opening a question", "Test pending")):
        page = parse_html(read(url, lang=lang))
        block = article(page, "propuesta", wait)
        check.assertIn(label, block)
        check.assertNotIn(pending_label, block)
        check.assertFalse(any(elements(block, "form")))
        check.assertIn("activación administrativa" if lang == "es" else "administrator activation",
                       article(page, "propuesta", pending))
    check.assertEqual(project.root_id, Project.objects.get(pk=key).root_id)
    for period in ("true", "false", "null", "semana-3"):
        other = observe("caso-" + period, period=period)
        check.assertFalse(send("prediction", "prueba-" + period, dict(params, period=period),
                               reserved=lambda *_: True).data["reserved"])
        with check.assertRaises(ValueError):
            send("test", "otro-" + period, report, card=other.pk)
        p = send("prediction", "control-" + period, dict(params, period=period + "-control"))
        send("test", "test-" + period, dict(report, plan=p.sequence))
        check.assertFalse(send("prediction", "repetir-" + period, dict(params, period=period + "-control"),
                               reserved=lambda *_: True).data["reserved"])
    check_long_text(read, observe, library)
    check.assertEqual(Project.objects.count(), count)
    _, third = join(*args, "SinParticipar")
    check.assertNotIn(url, read(third["tracking_url"]))
    check.assertIn(url, read(receipt["tracking_url"]))
    before_merge = summary(parse_html(read(planner_receipt["tracking_url"])), url)
    original_entry = next(row for row in hallazgos.library(key) if row["id"] == first.pk)
    end = timeline(key).filter(kind__in=hallazgos.FINDINGS).last().sequence
    merge(key, duplicate="P31", target="P30", actor_id="equipo", reason="Ejemplo de archivo")
    archived = read(planner_receipt["tracking_url"])
    check.assertIn(url, archived)
    check.assertIn(f"pregunta=P31&amp;corte={end}", archived)
    check.assertEqual(summary(parse_html(archived), url), before_merge)
    tracked_entry = next(row for row in hallazgos.library(key, tracking=planner_receipt["tracking_id"])
                         if row["id"] == first.pk)
    for field in ("question", "question_text", "version", "date", "author", "publisher"):
        check.assertEqual(tracked_entry[field], original_entry[field], field)
    past = parse_html(read(receipt["tracking_url"] + suffix))
    original = summary(past, url + suffix)
    check.assertIn("P31 v1", original)
    check.assertIn("Búsqueda pendiente", original)
    check.assertNotIn("semana-2", past)
    read(receipt["tracking_url"] + f"?corte={end}", 200)
    archived_summary = summary(parse_html(read(library)), url)
    for field in ("credits", "state"):
        check.assertEqual(next(elements(archived_summary, "dl", **{"class": field})),
                          next(elements(before_merge, "dl", **{"class": field})))
    check.assertEqual(initial.split("<h1>")[-1], read(url + suffix).split("<h1>")[-1])
    check.assertEqual(first.pk, observe("obs").pk)
    with check.assertRaises(PermissionDenied):
        observe("posterior")
    with check.assertRaises(PermissionDenied):
        send("clarification", "nota-archivada", dict(source_id=source.pk, text="Llegó otra agenda."))
    print("3 accesos · 1 ficha · 0 proyectos abiertos")


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise(*project_sample(sample_admin()), validate=True)
