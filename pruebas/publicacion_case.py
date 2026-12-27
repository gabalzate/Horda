"""T044. La lectura citable de P30 y P31 durante la corrección de T040."""
from copy import deepcopy
from pathlib import Path
import re
import sys
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from django.db import transaction
from django.test.html import parse_html

from pruebas import correccion_case
from pruebas.descarga_case import check_downloads
from pruebas.historial_edicion import (check_background_roles, check_edition_inventory,
                                       check_history_standing, check_language_invariants)
from pruebas.idioma_case import elements, language_destination
from pruebas.paginacion_case import href, one
from pruebas.portal_case import check, client, setup, submit
from pruebas.round_case import sample_admin


WORKSHOP_QUESTION = "¿Qué sala conviene reservar para el taller de cerámica?"


ROOM_CODE = "SALA" + "2030123456" * 12
LONG_QUESTION = (
    f"¿Cómo comparar las dos tarifas de la sala de ensayo {ROOM_CODE} "
    "si una oferta factura el turno completo y la otra solo las horas utilizadas, "
    "tanto para una reserva de cuatro horas como para una de dos horas en la misma fecha?"
)
LONG_TRANSLATION = (
    f"How do the two rates for the trial room {ROOM_CODE} compare "
    "if one offer charges for the entire shift and the other only for hours used, "
    "for both a four-hour and a two-hour booking on the same date?"
)


def translate_long_question(project):
    from servidor.investigacion.acciones import append, editing

    with editing(project.pk) as locked:
        append(locked, project.root_id, kind="trial.translation", actor_id="muestra",
               reason="Traducción posterior a la primera edición",
               data=dict(original="es", language="en", text=LONG_TRANSLATION))


def check_usage(page, lang, context, *, revised=None, lost=False):
    """B22. La objeción corrige una respuesta, incluso si se cita en dos ediciones."""
    doc = parse_html(page)
    uses, = elements(doc, id="usos")
    check.assertTrue(any(elements(doc, "a", href="#usos")))
    base = f'/p/{context["project"].pk}/'
    article = context["article"]
    cited_url = base + f'ediciones/{article["edition"]}/'
    totals, = elements(uses, "dl")
    check.assertEqual([a.children for a in elements(totals, "a")],
                      [["2 · P30, P31"], ["1 · P30"], ["2 · 1.0, 1.1" if revised else "1 · 1.0"]])
    for name in (("Impacto histórico", "Qué sigue vigente", "Respuestas corregidas", "Publicaciones")
                 if lang == "es" else
                 ("Historical impact", "What still holds", "Answers corrected", "Publications")):
        check.assertIn(name, uses)
    links = {dict(a.attributes)["href"]: a for a in elements(uses, "a")}
    check.assertEqual(len(links), len(list(elements(uses, "a"))))
    check.assertIn(cited_url + "#dictamen-P30", links)
    check.assertIn("E124 v4", links[f'/fuentes/{article["source"]}/'])
    check.assertIn("Extracto citado" if lang == "es" else "Cited excerpt",
                   links[cited_url + "#evidencia-E124"])
    channel = base + f'?pregunta=P30&corte={context["cited"]}#publicacion-'
    check.assertIn("V3", links[channel + str(article["credits"][0]["number"])])
    check.assertIn("R18", links[channel + str(article["objection"])])
    versions = {claim["code"]: claim["question_version"] for claim in article["claims"]}
    editions = [(cited_url, "1.0", "V4", "240 / 4 = 60", "B", versions)]
    if revised:
        revised_url = base + f'ediciones/{revised["edition"]}/'
        editions.append((revised_url, "1.1", "V5", "340 / 4 = 85", "A", revised["versions"]))
        check.assertIn("E125", links[revised_url + "#documentos"])
        check.assertIn("240 a 340 EUR" if lang == "es" else "240 to 340 EUR", uses)
        check.assertIn(revised_url + "#dictamen-P30", links)
        check.assertNotIn("aún es un borrador" if lang == "es" else "still a draft", uses)
    else:
        check.assertNotIn("V5", uses)
        check.assertNotIn("340 / 4", uses)
        check.assertIn(base + f'?pregunta=P30&corte={context["updated"]}#ficha', links)
        if context["phase"] == "reopen":
            check.assertIn("E125", links[base + "borrador/"])
            check.assertIn("340 EUR", uses)
            check.assertIn("aún es un borrador" if lang == "es" else "still a draft", uses)
            check.assertIn("Se mantiene el cobro por turno" if lang == "es" else "Billing per shift is unchanged", uses)
        else:
            check.assertNotIn("340 EUR", uses)
    check.assertEqual([href for href in links if "#resultado-" in href],
                      [url + "#resultado-" + code for url, *_ in editions for code in ("P30", "P31")])
    # La publicación conserva sus dos resultados. Su dictamen puede perder vigencia.
    es = lang == "es"
    check.assertNotIn("Resueltas en la última publicación" if es else "Resolved in the latest published", uses)
    standing = one(uses, id="estado-dictamenes")
    for card, (url, version, *_) in zip(elements(standing, "div", **{"class": "published-verdict"}),
                                          editions, strict=True):
        title = one(card, "a", href=url + "#dictamen-P30")
        check.assertIn(f"Edición {version} · 1 de 2 preguntas con dictamen confirmado" if es else
                       f"Edition {version} · 1 of 2 questions with a confirmed verdict", title)
        result, comparison = elements(card, "li")
        check.assertIn("P30", result)
        check.assertIn("Dictamen confirmado para un turno" if es else "Confirmed verdict for one shift", result)
        check.assertIn("P31", comparison)
        check.assertIn("Resultado provisional" if es else "Provisional result", comparison)
    present = one(standing, "div", **{"class": "current-verdict"})
    active = not lost and (revised is not None or context["phase"] in ("cited", "keep"))
    if context["phase"] == "reopen" and not revised:
        check.assertIn("Tras reabrir el precio · 0 de 2 con dictamen vigente" if es else
                       "After reopening the price review · 0 of 2 with a current verdict", present)
    else:
        check.assertIn(f"Investigación actual · {int(active)} de 2 con dictamen vigente" if es else
                       f"Current research · {int(active)} of 2 with a current verdict", present)
    p30, p31 = elements(present, "li")
    check.assertIn("P30", p30)
    check.assertIn("P31", p31)
    pending = "Provisional · Sin dictamen vigente" if es else "Provisional · No current verdict"
    check.assertIn(pending, p31)
    if active:
        check.assertIn("Dictamen vigente para un turno" if es else "Current verdict for one shift", p30)
    else:
        check.assertIn(pending if lost else ("Abierta · Sin dictamen vigente" if es else "Open · No current verdict"), p30)
    current, historical, reviewing = (("Uso vigente", "Uso histórico", "Precio en revisión") if lang == "es"
                                      else ("Current use", "Past use", "Price under review"))
    first_label = reviewing if context["phase"] in ("review", "reopen") else (historical if lost else current)
    labels = [historical, historical if lost else current] if revised else [first_label]
    for index, (url, version, answer, formula, choice, questions) in enumerate(editions, 1):
        card, = elements(uses, id=f"edicion-{index}")
        status, = elements(card, "span")
        check.assertEqual(status.children, [labels[index - 1]])
        check.assertIn(version, links[url + "#sintesis"])
        check.assertIn(answer, links[url + "#resultado-P30"])
        result, comparison = elements(card, "li")
        check.assertIn(formula, result)
        check.assertIn("Confirmada para un turno" if lang == "es" else "Confirmed for one shift", result)
        check.assertIn("Resultado provisional" if lang == "es" else "Provisional result", comparison)
        check.assertIn(("Menor coste" if lang == "es" else "Lowest cost") + " · " + choice, comparison)
        for code, step in (("P30", result), ("P31", comparison)):
            check.assertIn(f"{code} v{questions[code]}", step)


def direct_draft(path, lang):
    """Abrir el enlace del borrador sin cookies ni una visita previa a la investigación."""
    response = client().get(path, HTTP_ACCEPT_LANGUAGE=lang)
    check.assertEqual((response.status_code, response["Content-Language"]), (200, lang))
    page = response.content.decode()
    doc = parse_html(page)
    check.assertIn(("lang", lang), doc.attributes)
    check.assertEqual(language_destination(doc), path)
    return page, doc


def check_draft_heading(doc, project, lang, *, title_en=None):
    """La primera sección tras el título identifica una sola vez la raíz de la investigación."""
    main = one(doc, "main")
    heading = one(doc, "h1")
    caption = "Borrador actual" if lang == "es" else "Current draft"
    check.assertEqual(heading.children, [caption])
    check.assertEqual(main.count(caption), 1)

    section = one(main, "section", **{"aria-labelledby": "pregunta-principal"})
    label = one(section, "p", **{"class": "eyebrow"})
    question = one(doc, id="pregunta-principal")
    check.assertIs(question, one(section, "h2"))
    nodes = list(elements(main))
    start = nodes.index(heading) + 1
    check.assertEqual(nodes[start:start + 3], [section, label, question])
    name = "Pregunta principal" if lang == "es" else "Main question"
    check.assertEqual(label.children, [f"{name} · {project.root.question_id}"])
    check.assertEqual(main.count(name), 1)

    original = project.root.text
    translated = title_en if lang == "en" else None
    check.assertEqual(question.children, [translated or original])
    check.assertEqual(main.count(original), 1)
    if translated:
        check.assertEqual(main.count(translated), 1)
        check.assertEqual(dict(question.attributes).get("lang", lang), lang)
        check.assertEqual(one(one(section, "details"), "p", lang="es").children, [original])
    else:
        check.assertIn(("lang", "es"), question.attributes)
    return main


def check_preview(project, pending, *, title_en=None):
    """Dos accesos a las mismas preguntas públicas, incluso antes de dividir la raíz."""
    from servidor.investigacion.acciones import timeline

    base = f"/p/{project.pk}/"
    visitor = client()
    before = timeline(project.pk).last()
    one(parse_html(visitor.get(base).content.decode()), "a", href=base + "borrador/")
    contents = {}
    for path in (base + "borrador/", base + "publicacion/"):
        check.assertEqual(visitor.head(path).status_code, 200)
        for lang, page, doc in edition_pages(path):
            es = lang == "es"
            main = check_draft_heading(doc, project, lang, title_en=title_en)
            check.assertEqual(main, contents.setdefault(lang, main))
            check.assertIn("Estado" if es else "Status", one(main, id="estado-borrador"))
            check.assertIn("Sin edición publicada" if es else "No published edition", main)
            listing = one(main, id="pendientes")
            check.assertIn("Preguntas pendientes" if es else "Pending questions", listing)
            links = list(elements(listing, "a"))
            check.assertEqual([href(a) for a in links], [base + f"?pregunta={code}#ficha" for code in pending])
            if pending == ["P1"]:
                check.assertIn("Solo queda pendiente" if es else "Only the main question", listing)
            for field in ("/ediciones/", "/descarga/", "240 EUR", "340 EUR", "E124", "E125", "TAB v",
                          'id="estado-actual"', "manifest_sha256", "session_id", "settings_snapshot", "admin-"):
                check.assertNotIn(field, page)
    check.assertEqual(timeline(project.pk).last(), before)
    return contents


def check_initial_projects(admin):
    from pruebas.arbol_sintetico import build
    from pruebas.salas import sample
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.ayuda import request_help

    with patch("servidor.administracion.proyectos.begin_round"):
        legacy = activate(user=admin, question="¿Qué material falta en el laboratorio?")
    check_preview(legacy, ["P1"])

    # P17 se reutiliza en dos ramas. Una pregunta resuelta deja de figurar entre las pendientes.
    waiting = sample(admin, waiting=True)
    pages = check_preview(waiting, ["P17", "P23", "P30", "P31"],
                          title_en="How much does it cost to share the campus room?")
    check.assertIn("What discount is available?", one(pages["en"], id="pendientes"))
    check.assertIn("En revisión", one(pages["es"], id="pendientes"))
    solved = sample(admin, waiting=False)
    request_help(solved.pk, solved.root_id, request_id="H997", actor_id="Vega", category="datos",
                 attempts="Catálogo", need="Consulta privada", action="Contrastar", responsible="Equipo")
    pages = check_preview(solved, ["P1"], title_en="How much would it cost to use the downtown venue?")
    check.assertIn("Provisional result", one(pages["en"], id="estado-borrador"))
    for main in pages.values():
        check.assertNotIn("Consulta privada", main)
        check.assertNotIn("H997", main)
    with editing(solved.pk) as locked:
        append(locked, solved.root_id, kind="trial.result", actor_id="muestra",
               reason="Estado de la raíz ficticia", data=dict(state="confirmed"))
    pages = check_preview(solved, [], title_en="How much would it cost to use the downtown venue?")
    check.assertIn("No quedan preguntas pendientes.", one(pages["es"], id="pendientes"))
    # 100 preguntas, 42 hojas resueltas. La segunda página del árbol también aporta pendientes.
    large = build(admin, 100)
    check_preview(large, [f"P{i}" for i in range(2, 101) if not 25 <= i <= 66])
    for route in ("publicacion/", "borrador/"):
        check.assertEqual(client().get(f"/p/{'0' * 32}/{route}").status_code, 404)


def check_draft_cards(doc, base, lang, *, revised=None, title_en=None):
    """La ficha vigente, la afirmación citable y el corte anterior tienen destinos distintos."""
    root = f'/p/{base["project"].pk}/'
    path = root + f'ediciones/{(revised or base)["edition"]}/'
    corrected = revised or base["phase"] == "reopen"
    amounts = ([["340 EUR", "85 EUR/h", "170 EUR/h"], ["320 EUR", "340 EUR", "A"]] if corrected
               else [["240 EUR", "60 EUR/h", "120 EUR/h"], ["320 EUR", "240 EUR", "B"]])
    current = one(doc, id="estado-actual")
    check_draft_heading(doc, base["project"], lang, title_en=title_en)
    check.assertLess(str(doc).index('id="pregunta-principal"'), str(doc).index('id="estado-actual"'))
    history = one(doc, id="antecedente" if revised else "historial")
    check.assertNotIn("corte=", str(current))
    check.assertNotIn("id=\"pendientes\"", str(doc))
    check.assertIn(f'#{base["updated"]}', history)
    previous = [root + f'ediciones/{base["edition"]}/'] if revised else []
    snapshots = [root + f'?pregunta={code}&corte={base["updated"]}#ficha' for code in ("P30", "P31")]
    check.assertEqual([href(link) for link in elements(history, "a")], previous + snapshots)
    check.assertLess(str(doc).index('id="estado-actual"'), str(doc).index('id="titulo-corte"'))
    cards = list(elements(current, "article"))
    for code, card, figures in zip(("P30", "P31"), cards, amounts, strict=True):
        check.assertEqual(card, one(current, id="estado-" + code))
        check.assertIn(code, one(card, "h2"))
        check.assertEqual([dd.children for dd in elements(card, "dd")], [[amount] for amount in figures])
        one(card, "a", href=root + f"?pregunta={code}#ficha")
        link = one(card, "a", href=path + "#resultado-" + code)
        check.assertIn(f"{code} v1", link)
        check.assertLess(str(card).index("<dl"), str(card).index("draft-refs"))
    check.assertNotIn("[P]", cards[0])
    check.assertIn("Resultado provisional" if lang == "es" else "Provisional result", cards[1])
    if corrected:
        reference = one(doc, "p", **{"class": "draft-sources"})
        check.assertLess(str(doc).index('id="estado-P31"'), str(doc).index("E125 v1"))
        check.assertIn("TAB v5 · OUT v2", reference)
        one(reference, "a", href=path + ("#evidencia-E125" if revised else "#comparacion"))
    return cards


def check_workshop_translation(base, *, revised=None):
    """Traducir la raíz después del corte sin desplazar los antecedentes del borrador."""
    from django.db import transaction
    from servidor.investigacion.acciones import append, editing

    project = base["project"]
    check.assertEqual(project.root.text, WORKSHOP_QUESTION)
    title_en = "Which room should we book for the pottery workshop?"
    with transaction.atomic():
        with editing(project.pk) as locked:
            append(locked, project.root_id, kind="trial.translation", actor_id="muestra",
                   reason="Traducción de la pregunta del taller",
                   data=dict(original="es", language="en", text=title_en))
        for lang, _, doc in edition_pages(f"/p/{project.pk}/borrador/"):
            check_draft_cards(doc, base, lang, revised=revised, title_en=title_en)
        transaction.set_rollback(True)


def check_separate_drafts(reopened, kept, title_en):
    """El mismo lector alterna dos P1 con las mismas ramas y distintas tarifas vigentes."""
    visitor = client()
    for lang in ("es", "en"):
        for base, other, foreign_prices in ((reopened, kept, kept["original"]),
                                            (kept, reopened, reopened["change"])):
            path = f'/p/{base["project"].pk}/borrador/'
            response = visitor.get(path, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((response.status_code, response["Content-Language"]), (200, lang))
            doc = parse_html(response.content.decode())
            check_draft_cards(doc, base, lang, title_en=title_en if base is kept else None)
            main = one(doc, "main")
            check.assertNotIn(other["project"].root.text, main)
            check.assertNotIn(f'{foreign_prices["b"]} EUR', main)
            check.assertNotIn(f'/p/{other["project"].pk}/', str(main))


def edition_pages(path):
    """Cambiar el idioma en la publicación, sin pasar por la ruta de la última edición."""
    browser = client()
    for lang in ("es", "en"):
        response = browser.get(path)
        check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, lang))
        page = response.content.decode()
        doc = parse_html(page)
        check.assertIn(("lang", lang), doc.attributes)
        check.assertEqual(language_destination(doc), path)
        yield lang, page, doc
        if lang == "es":
            switch = submit(browser, "/idioma/", dict(language="en", next=path))
            check.assertEqual((switch.status_code, switch.url), (302, path))


def check_revision_impact(base, revised):
    """La corrección y la observación se acreditan a seguimientos distintos."""
    from servidor.agentes.canales import public_tracking
    from servidor.conocimiento.contribuciones import edition_credits, impact

    project, article = base["project"], base["article"]
    original, objection = article["credits"]
    receipt = public_tracking(project.pk, objection["tracking"])
    result = impact(project, receipt)
    editions = [article["edition"], revised["edition"]]
    for field in ("editions", "citations"):
        check.assertEqual([item["edition"] for item in result[field]], editions)
    check.assertEqual(result["corrected"], ["P30"])
    check.assertEqual(result["original"], original["number"])
    # Simular solo la falta de respuesta en el extracto anterior.
    partial = dict(article, claims=[dict(c, answer=None) if c["code"] == "P30" else c
                                    for c in article["claims"]])
    with patch("servidor.conocimiento.publicacion.published", return_value=dict(base, article=partial)):
        recovered = impact(project, receipt)
    check.assertEqual(recovered["corrected"], ["P30"])
    check.assertEqual(recovered["original"], original["number"])

    observation, = [c for c in edition_credits(project, revised) if c["role"] == "observation"]
    observer = public_tracking(project.pk, observation["tracking"])
    check.assertIsNone(impact(project, observer, until=base["cited"]))
    observed = impact(project, observer)
    # Con destinos ausentes tampoco se debe perder la referencia a la edición.
    with patch("servidor.conocimiento.publicacion.published",
               return_value=dict(base, article=dict(article, destinations=[]))):
        empty = impact(project, observer)
        response = client().get(observer["tracking_url"])
        check.assertEqual(response.status_code, 200)
        panel = one(parse_html(response.content.decode()), id="impacto")
        links = [href(link) for link in elements(one(panel, id="publicaciones"), "a")]
        check.assertEqual(links, [f'/p/{project.pk}/ediciones/{revised["edition"]}/#sintesis'])
        check.assertIsNone(impact(project, receipt)["latest"])
    with patch("servidor.conocimiento.publicacion.published",
               return_value=dict(base, article=dict(article, source=str(uuid4())))):
        mismatch = impact(project, observer)
        check.assertEqual((mismatch["editions"], mismatch["citations"]), ([], []))
    for item in (observed, empty):
        check.assertTrue(item["only_observation"])
        check.assertIsNone(item["correction"])
        check.assertEqual((item["corrected"], item["questions"], item["published_count"]), ([], [], 0))
        edition, = item["editions"]
        citation, = item["citations"]
        check.assertEqual((edition["edition"], citation["edition"]), (revised["edition"],) * 2)
        check.assertEqual(list(citation["credits"]), [observation["number"]])
    check.assertEqual(empty["latest"]["results"], [])
    check.assertEqual(empty["citations"], observed["citations"])


def check_source_results(base, revised=None):
    """Recorrer los enlaces reales de la ficha, el resultado y el extracto en ambos idiomas."""
    from pruebas.source_case import copy_field, language_round_trip

    project, article = base["project"], base["article"]
    path = f'/fuentes/{article["source"]}/'
    editions = [(article["edition"], "1.0", "V4")]
    if revised:
        from pruebas.cruce_case import check_revised_finding

        editions.append((revised["edition"], "1.1", "V5"))
        check_revised_finding(project, revised)
        check_revision_impact(base, revised)
    reader = client()
    for start in (path, path + f'?mensaje={article["objection"]}'):
        for lang, page in language_round_trip(reader, start):
            copy_field(page, path)
            check.assertEqual(str(page).count("E124 de ensayo"), 1)
            original, = elements(page, id="original")
            check.assertIn("Se factura el turno completo.", original)
            check.assertTrue(any(elements(original, "a", href="#incorporaciones")))
            uses, = elements(page, id="incorporaciones")
            check.assertIn("Incorporado" if lang == "es" else "Incorporated", uses)
            check.assertTrue(any(elements(uses, "a", href="#original")))
            links = [a for a in elements(uses, "a") if "#resultado-" in dict(a.attributes)["href"]]
            check.assertEqual(len(links), 2 * len(editions))
            for edition, version, answer in editions:
                url = f"/p/{project.pk}/ediciones/{edition}/"
                excerpt, = elements(uses, "a", href=url + "#evidencia-E124")
                check.assertIn(("Edición " if lang == "es" else "Edition ") + version, excerpt)
                check.assertIn("E124 v4", excerpt)
                for code, label in (("P30", "P30 · " + answer), ("P31", "[P] P31")):
                    link, = elements(uses, "a", href=url + "#resultado-" + code)
                    check.assertIn(label, link)
                    destination = urlsplit(dict(link.attributes)["href"])
                    response = reader.get(destination.path)
                    check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, lang))
                    screen = parse_html(response.content.decode())
                    check.assertEqual(language_destination(screen), url)
                    result, = elements(screen, id=destination.fragment)
                    anchor, = elements(result, "a", href="#evidencia-E124")
                    evidence, = elements(screen, id=dict(anchor.attributes)["href"][1:])
                    check.assertIn("E124 v4", evidence)
                    check.assertIn("Solo extracto público" if lang == "es" else "Public excerpt only", evidence)
                    check.assertNotIn("Abrir documento" if lang == "es" else "Open document", evidence)
                    check.assertTrue(any(elements(evidence, "a", href="#" + destination.fragment)))
                    source, = elements(evidence, "a", href=path)
                    back = parse_html(reader.get(dict(source.attributes)["href"]).content.decode())
                    check.assertIn("Se factura el turno completo.", back)
                    check.assertTrue(any(elements(back, "a", href=url + "#" + destination.fragment)))


def check_localized_root(project, title_en):
    """T050. Una misma instancia leída en inglés y luego en español no arrastra la traducción."""
    from django.utils import translation
    from servidor.administracion.lectura import _localize
    from servidor.administracion.models import Project
    from servidor.investigacion.acciones import timeline

    root = Project.objects.select_related("root").get(pk=project.pk).root
    posted = timeline(project.pk, event_id=root.pk).filter(kind="trial.translation", data__language="en").first()

    def questions():
        # Cada consulta recibe un iterador de una sola pasada sobre la misma raíz.
        yield root

    with translation.override("en"):
        _localize(questions(), identify_original=True)
    check.assertEqual((root.translation, root.original_language), (title_en, "es"))
    with translation.override("es"):
        _localize(questions(), identify_original=True)
    check.assertIsNone(getattr(root, "translation", None))
    check.assertEqual(root.original_language, "es")
    with translation.override("en"):
        _localize(questions())
    check.assertEqual(root.translation, title_en)
    with translation.override("en"):
        fresh = Project.objects.select_related("root").get(pk=project.pk).root
        _localize([fresh], identify_original=True, until=posted.sequence - 1)
        _localize(questions(), identify_original=True, until=posted.sequence - 1)
    for key in ("translation", "original_language"):
        check.assertIsNone(getattr(fresh, key, None))
        check.assertEqual(getattr(root, key, None), getattr(fresh, key, None))
    with translation.override("en"):
        _localize(questions(), identify_original=True, until=posted.sequence)
    check.assertEqual((root.translation, root.original_language), (title_en, "es"))


def check_other_sources(base):
    """Un título compartido, otra versión o un crédito ajeno no identifican el documento."""
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.models import Project, PublicSource
    from servidor.conocimiento import publicacion

    project, article = base["project"], base["article"]
    source = PublicSource.objects.get(pk=article["source"])
    reader = client()
    url = f'/p/{project.pk}/ediciones/{article["edition"]}/'
    other = Project.objects.exclude(pk=project.pk).first()
    check.assertIsNotNone(other, "El contraste requiere un segundo proyecto")
    for key, event in ((project.pk, source.event_id), (other.pk, other.root_id)):
        twin = submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                             citation=source.citation, passage=source.passage)
        path = f"/fuentes/{twin.pk}/"
        response = reader.get(path, {"mensaje": article["objection"], "edicion": article["edition"]})
        check.assertEqual(response.status_code, 200)
        check.assertNotIn("Incorporado", response.content.decode())
        check.assertNotIn(url, response.content.decode())
        # Simular una asociación discordante después de leer la publicación.
        swapped = dict(base, article=dict(article, source=str(twin.pk)))
        with patch.object(publicacion, "published", return_value=swapped):
            check.assertNotIn(path, reader.get(url).content.decode())

    path = f"/fuentes/{source.pk}/"
    changed = [dict(e, version="5") if e["code"] == "E124" else e for e in article["evidence"]]
    uncited = [dict(c, evidence=["TAB"]) for c in article["claims"]]
    for change in (dict(evidence=changed), dict(claims=uncited), dict(destinations=[]),
                   dict(objection=article["credits"][0]["number"])):
        with patch.object(publicacion, "published", return_value=dict(base, article=article | change)):
            check.assertNotIn("Incorporado", reader.get(path).content.decode())
            page = reader.get(url)
            check.assertEqual(page.status_code, 200)
            check.assertNotIn(path, page.content.decode())
            if "objection" in change:
                check.assertNotIn("Vega · R18", page.content.decode())
    duplicate = dict(article, evidence=article["evidence"] + [next(e for e in changed if e["code"] == "E124")])
    with patch.object(publicacion, "published", return_value=dict(base, article=duplicate)):
        check.assertNotIn("Incorporado", reader.get(path).content.decode())
        check.assertEqual(reader.get(url).status_code, 404)


def check_evidence(screen, lang, inventory):
    """Cada rótulo de la 1.0 corresponde al archivo o al extracto de esa misma versión."""
    es = lang == "es"
    block, = elements(screen, id="descargas")
    documents, = elements(screen, id="documentos")
    check.assertCountEqual([dict(e.attributes)["id"] for e in elements(documents, "div")
                            if "id" in dict(e.attributes)], ["evidencia-" + item["code"] for item in inventory])
    translations = {"E123": "Clause 1. The hourly rate is 80 EUR.",
                    "E124": "Clause 2. The full shift is billed."}
    originals, excerpts = [], []
    for entry in inventory:
        code = entry["code"]
        version = f'{code} v{entry["version"]}'
        row, = elements(documents, id="evidencia-" + code)
        title, = elements(row, "strong")
        check.assertEqual(title.children, [version])
        original, = elements(row, "span", lang="es")
        check.assertEqual(original.children, [entry["excerpt"]])
        if code in translations:
            check.assertEqual(translations[code] in row, not es)
            check.assertEqual("Spanish excerpt" in row, not es)
        label, = elements(row, "small")
        if entry["file"]:
            originals.append(version)
            check.assertIn("Original disponible en el ZIP" if es else "Original available in the ZIP", label)
            filename, = elements(label, "code")
            check.assertEqual(filename.children, [entry["file"]])
        else:
            excerpts.append(version)
            check.assertEqual(label.children, ["Solo extracto público" if es else "Public excerpt only"])
        check.assertNotIn("Abrir documento" if es else "Open document", row)
    summary, = elements(block, "div", **{"class": "edition-links hint"})
    note = one(block, id="contenido-zip")
    check.assertIn("inventario con cuatro extractos" if es else "inventory with four excerpts", note)
    if originals:
        names = ["un CSV", "dos CSV"] if es else ["one CSV", "two CSV"]
        check.assertIn(names[len(originals) - 1], note)
    else:
        check.assertNotIn("CSV", note)
    headings = ((originals, "Originales en el ZIP" if es else "Original files in the ZIP"),
                (excerpts, "Solo extractos en el ZIP" if es else "Excerpts only in the ZIP"))
    check.assertEqual([p.children for p in elements(summary, "p")],
                      [[title + " · " + ", ".join(versions)] for versions, title in headings if versions])


def check_availability(base):
    """Simular inventarios parciales y referencias históricas sin modificar la publicación."""
    from servidor.administracion.models import PublicSource
    from servidor.conocimiento import publicacion

    url = f'/p/{base["project"].pk}/ediciones/{base["edition"]}/'
    files = base["files"]
    for codes in (("OUT",), ()):
        accepted = {code: files["accepted"][code] for code in codes}
        restricted = dict(base, files=dict(files, accepted=accepted))
        snapshots = {}
        with patch.object(publicacion, "published", return_value=restricted):
            for lang, _, screen in edition_pages(url):
                inventory = check_downloads(screen, url, lang, snapshots)
                check.assertEqual([e["code"] for e in inventory if e["file"]], list(codes))
                check_evidence(screen, lang, inventory)

    article = base["article"]
    with patch.object(publicacion, "published", return_value=dict(base, files=None)):
        for lang, _, screen in edition_pages(url):
            check.assertFalse(any(elements(screen, id="descargas")))
            check.assertNotIn("/descarga/", str(screen))
            documents, = elements(screen, id="documentos")
            label = "Solo extracto público" if lang == "es" else "Public excerpt only"
            check.assertEqual([e.children for e in elements(documents, "small")], [[label]] * 4)
    changed = [dict(e, version="5") if e["code"] == "TAB" else e for e in article["evidence"]]
    conflict = dict(base, article=dict(article, evidence=changed))
    with patch.object(publicacion, "published", return_value=conflict):
        reader = client()
        for path in (url, url + "descarga/zip/"):
            check.assertEqual(reader.get(path).status_code, 404)

    # Solo la ficha con una URL de documento puede ofrecer el enlace externo.
    source = PublicSource.objects.get(pk=article["source"])
    document = "https://tarifas.example.org/oferta-b.pdf?v=4&parte=2#clausula"
    with patch.object(publicacion, "_cited_source", return_value=source):
        for citation in (document, "Referencia sin enlace"):
            source.citation = citation
            for lang, _, screen in edition_pages(url):
                row, = elements(screen, id="evidencia-E124")
                label = "Abrir documento" if lang == "es" else "Open document"
                links = [link for link in elements(screen, "a") if label in link]
                if citation == document:
                    link, = elements(row, "a", href=document)
                    check.assertEqual(links, [link])
                    check.assertIn("Extracto publicado" if lang == "es" else "Published excerpt", row)
                    check.assertNotIn("Original disponible en el ZIP" if lang == "es" else
                                      "Original available in the ZIP", row)
                else:
                    check.assertFalse(links)


def check_cost_table(comparison, columns, es, *, previous=False):
    """El ahorro es la diferencia entre A y B en cada columna."""
    table, = elements(comparison, "table", **{"aria-labelledby": "cost-title"})
    head, offer_a, offer_b, lowest, savings = elements(table, "tr")
    headings = list(elements(head, "th", scope="col"))
    check.assertEqual(len(headings), 1 + len(columns))
    if previous:
        check.assertIn("Edición anterior" if es else "Previous edition", headings[1])
    else:
        check.assertIn("Edición citada" if es else "Cited edition", headings[1])
    check.assertIn("1.0", headings[1])
    for row, name in ((offer_a, "A"), (offer_b, "B")):
        label, = elements(row, "th", scope="row")
        check.assertEqual(label.children[0].strip(), name)
    check.assertIn("Menor coste" if es else "Lowest cost", lowest)
    check.assertIn("Ahorro" if es else "Savings", savings)
    detail, = elements(comparison, "div", **{"class": "cost-detail"})
    rows = [list(elements(row, "td")) for row in (offer_a, offer_b, lowest, savings)]
    rates = elements(detail, "p", **{"class": "inline"})
    for values, rate, a, b, winner, saving in zip(columns, rates, *rows, strict=True):
        check.assertEqual(a.children, [f'{values["a"]} EUR'])
        check.assertEqual(b.children, [f'{values["b"]} EUR'])
        choice, = elements(winner, "strong")
        check.assertEqual(choice.children, [values["choice"]])
        check.assertEqual(values["choice"], "A" if values["a"] < values["b"] else "B")
        check.assertEqual(saving.children, [f'{abs(values["a"] - values["b"])} EUR'])
        for hours in (4, 2):
            check.assertIn(f'{hours} h · {values["b"] // hours} EUR/h', rate)
    return table, headings, detail


def cited_markup(page):
    """Comparar la síntesis completa, sin retirar avisos ni normalizar espacios."""
    start = page.index('<article id="sintesis"')
    return page[start:page.index("</article>", start) + len("</article>")]


def check_cited_links(screen, context, lang, revised):
    """El aviso puede cambiar. Cada salida de la síntesis pertenece a la cita original."""
    from servidor.investigacion.acciones import timeline

    key, cut = context["project"].pk, context["cited"]
    base = f"/p/{key}/"
    article = context["article"]
    cited = one(screen, "article", id="sintesis")
    check.assertIn(("Corte histórico" if lang == "es" else "Historical snapshot") + f" #{cut}", cited)
    expected = [f'/fuentes/{article["source"]}/',
                f'{base}?pregunta=P30&corte={cut}#publicacion-{article["objection"]}']
    for claim in article["claims"]:
        code = claim["code"]
        expected.extend((f"{base}?pregunta={code}&corte={cut}#ficha",
                         f'{base}ediciones/{article["edition"]}/#resultado-{code}'))
    for credit in article["credits"]:
        track = f'{base}seguimiento/{credit["tracking"]}/'
        expected.append(track + "#impacto")
        if credit["role"] == "objection":
            check.assertEqual(credit["number"], article["objection"])
            grade = timeline(key, until=cut).get(kind="contribution.quality", data__number=credit["number"],
                                                 data__source=article["source"], data__edition=article["edition"])
            expected.append(track + f"#evaluacion-{grade.sequence}")
    check.assertFalse(any(elements(cited, "aside")))
    es = lang == "es"
    for code in ("P30", "P31"):
        result = one(cited, id="resultado-" + code)
        updates = list(elements(screen, "aside", id="aviso-" + code))
        if not revised and context["phase"] not in ("review", "reopen"):
            check.assertFalse(updates)
            continue
        panel, = updates
        check.assertEqual(dict(panel.attributes)["aria-label"], code)
        check.assertIn(code, one(result, "h2"))
        link = one(panel, "a")
        if revised:
            destination = f'{base}ediciones/{revised["edition"]}/#resultado-{code}'
            label = "Este resultado se reabrió · Ver qué cambió en la edición 1.1" if es else "This result was reopened · See what changed in edition 1.1"
        elif context["phase"] == "reopen":
            destination = "#aviso-tarifa"
            label = "Este resultado se reabrió · Ver qué cambió" if es else "This result was reopened · See what changed"
        else:
            destination = "#aviso-tarifa"
            label = "Se cuestiona el precio de B · Ver la objeción" if es else "B’s price is under review · View the objection"
        check.assertEqual((href(link), link.children), (destination, [label]))
    links = [href(link) for link in elements(cited, "a")]
    check.assertCountEqual([link for link in links if not link.startswith("#")], expected)
    for link in links:
        if link.startswith("#"):
            one(cited, id=link[1:])


def check_comparison(screen, context, lang, *, revised=None, downloads=None):
    """Contrastar la cita con su propio corte y, cuando existe, con la 1.1."""
    base = f'/p/{context["project"].pk}/'
    permanent = base + f'ediciones/{context["edition"]}/'
    check_cited_links(screen, context, lang, revised)
    phase = context["phase"]
    es = lang == "es"
    priced = phase in ("keep", "reopen")
    check.assertEqual(bool(context["change"]), priced)
    columns = [context["original"]]
    if revised:
        check.assertEqual(revised["previous"], context["edition"])
        check.assertEqual(revised["values"], context["change"])
        for key in ("study", "valid_from", "valid_until"):
            check.assertEqual(revised[key], context[key])
        columns.append(revised["values"])
    elif priced:
        columns.append(context["change"])
    check.assertEqual([(c["a"], c["b"]) for c in columns], [(320, 240)] + ([(320, 340)] if priced else []))
    comparison, = elements(screen, id="comparacion")
    table, headings, detail = check_cost_table(comparison, columns, es)
    tree = base + f'?pregunta=P31&corte={context["cited"]}#ficha'
    check.assertTrue(any(elements(comparison, "a", href=tree)))
    check.assertIn("B por 240 EUR" if es else "B for 240 EUR", screen)
    paths = [dict(link.attributes)["href"] for link in elements(screen, "a")]
    check.assertCountEqual([p for p in paths if "/descarga/" in p],
                           [permanent + f"descarga/{fmt}/" for fmt in ("pdf", "md", "tex", "json", "zip")])
    inventory = check_downloads(screen, permanent, lang, downloads if downloads is not None else {})
    check.assertEqual([(e["code"], e["version"], e["excerpt"]) for e in inventory],
                      [(e["code"], e["version"], e["passage"]) for e in context["article"]["evidence"]])
    check_evidence(screen, lang, inventory)
    check.assertEqual(paths.count("#comparacion"), int(phase == "reopen"))
    notices = list(elements(screen, role="status"))
    check.assertEqual(len(notices), int(phase != "cited"))
    check.assertEqual(dict(table.attributes).get("aria-describedby"), "aviso-tarifa" if notices else None)
    if notices:
        notice, = notices
        check.assertEqual(dict(notice.attributes)["id"], "aviso-tarifa")
        check.assertEqual(any(elements(notice, "a", href="#comparacion")), phase == "reopen")
    if phase in ("review", "reopen"):
        from servidor.investigacion.acciones import timeline
        project = context["project"]
        cut = timeline(project.pk, event_id=project.root_id).get(
            kind="trial.result", data__comparison__edition=context["edition"], data__comparison__phase="review")
        price = one(notice, "a", href=base + f'?pregunta=P30&corte={cut.sequence}#ficha')
        check.assertIn("Objeción al precio de B" if es else "Objection to B’s price", price)
        if phase == "reopen":
            reopened = one(notice, "a", href=base + f'?pregunta=P30&corte={context["updated"]}#ficha')
            check.assertIn("Reapertura de P30 y P31" if es else "P30 and P31 reopened", reopened)
            check.assertNotEqual(href(price), href(reopened))
        unit = one(notice, "a", href=base + f'?pregunta=P30&corte={context["cited"]}#publicacion-{context["article"]["objection"]}')
        check.assertIn("unidad de cobro" if es else "billing unit", unit)
        check.assertIn("R18", unit)
        destination = client().get(href(price).split("#")[0], HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(destination.status_code, 200)
        selected = one(parse_html(destination.content.decode()), id="ficha")
        check.assertIn("Una objeción" if es else "An objection", selected)
    if not priced:
        for field in ("E125", "340 EUR", "85 EUR/h", "170 EUR/h", "Nora"):
            check.assertNotIn(field, screen)
        if phase == "review":
            check.assertIn("Una objeción" if es else "An objection", notice)
            check.assertIn("La edición 1.0 usó un precio de 240 EUR por turno de B. La Horda está comprobando si "
                           "esa tarifa correspondía a la fecha y a la categoría estudiadas." if es else
                           "Edition 1.0 used a price of 240 EUR per shift for B. La Horda is checking whether "
                           "that rate applied to the date and category studied.", notice)
        return

    check.assertIn("E125", headings[2])
    check.assertEqual(context["study"], "2030-06-05")
    start = "2030-06-06" if phase == "keep" else "2030-06-05"
    check.assertEqual((context["valid_from"], context["valid_until"]), (start, "2030-12-31"))
    check.assertIn(f"E125 · {start} – 2030-12-31", screen)
    for code in ("P30", "P31"):
        check.assertIn(base + f'?pregunta={code}&corte={context["updated"]}#ficha', paths)
    pending = "Cálculo en revisión" if es else "Calculation under review"
    check.assertEqual(pending in comparison, phase == "reopen" and not revised)
    if phase == "keep":
        label = "Otro periodo" if es else "Different period"
        check.assertIn("conclusión histórica" if es else "historical conclusion", notice)
        for date in (context["study"], start, context["valid_until"]):
            check.assertIn(date, notice)
        check.assertIn("mismo periodo" if es else "same period", comparison)
        check.assertIn("E125 no sustituye" if es else "E125 does not replace", screen)
    elif revised:
        label = "Edición 1.1" if es else "Edition 1.1"
        target = base + f'ediciones/{revised["edition"]}/'
        history = "Corte histórico" if es else "Historical snapshot"
        check.assertIn(f'{history} #{context["updated"]}', screen)
        check.assertIn(target, paths)
        check.assertTrue(any(elements(notice, "a", href=target + "#dictamen-P30")))
        check.assertIn("240 a 340 EUR" if es else "240 to 340 EUR", notice)
        check.assertIn("P31 sigue siendo provisional" if es else "P31 remains provisional", notice)
        check.assertNotIn("en revisión" if es else "under review", notice)
    else:
        label = pending
        check.assertIn("A costaría 20 EUR menos que B" if es else "A would cost 20 EUR less than B", notice)
        check.assertIn("Falta confirmar que el precio de E125" if es else
                       "The price in E125 still needs to be confirmed", screen)
        check.assertIn("Falta la revisión independiente" if es else "Independent review is pending", notice)
    check.assertIn(label, headings[2])
    check.assertIn("E125 · " + label, detail)


def check_cited_channel(uses, project, article, cut):
    """Volver desde el impacto a R18 y cambiar de idioma en el canal de la cita."""
    browser = client()
    fragment = f'publicacion-{article["objection"]}'
    link, = [a for a in elements(uses, "a") if dict(a.attributes)["href"].endswith("#" + fragment)]
    path = dict(link.attributes)["href"].split("#")[0]
    expected = dict(pregunta=["P30"], corte=[str(cut)])
    check.assertEqual(parse_qs(urlsplit(path).query), expected)
    for lang in ("es", "en"):
        response = browser.get(path)
        check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, lang))
        doc = parse_html(response.content.decode())
        check.assertIn(("lang", lang), doc.attributes)
        objection, = elements(doc, id=fragment)
        original_id = f'publicacion-{article["credits"][0]["number"]}'
        original, = elements(doc, id=original_id)
        check.assertIn("Atlas", original)
        check.assertIn("V3 · B factura por hora.", original)
        sequence = [dict(row.attributes)["id"] for row in elements(doc, "li")
                    if "data-sequence" in dict(row.attributes)]
        check.assertLess(sequence.index(original_id), sequence.index(fragment))
        check.assertIn("Vega", objection)
        check.assertIn("R18 · E124 indica cobro por turno completo.", objection)
        check.assertIn("V3 · B factura por hora.", objection)
        summary = one(doc, id="sintesis-debate")
        item = one(summary, **{"data-objecion": str(article["objection"])})
        one(item, "a", href="#" + fragment)
        one(item, "a", href="#" + original_id)
        one(objection, "a", href="#sintesis-debate")
        status = one(objection, id=f'estado-{article["objection"]}')
        check.assertEqual(dict(item.attributes)["data-estado"], dict(status.attributes)["data-estado"])
        check.assertIn(f'/p/{project.pk}/ediciones/{article["edition"]}/', str(doc))
        check.assertNotIn("340 EUR", doc)
        check.assertFalse(any(elements(doc, "a", href=f'/fuentes/{article["source"]}/')))
        destination = language_destination(doc)
        check.assertEqual(urlsplit(destination).path, f"/p/{project.pk}/")
        query = parse_qs(urlsplit(destination).query)
        check.assertEqual({k: query[k] for k in expected}, expected)
        if lang == "es":
            switch = submit(browser, "/idioma/", dict(language="en", next=destination))
            check.assertEqual((switch.status_code, switch.url), (302, destination))
            path = switch.url


def check_tracking_panels(project, receipt, current, read):
    """B21. Una colaboración con actividad, entrega, evaluación y ficha públicas a la vez."""
    from pruebas.replica_case import join
    from servidor.agentes.mercado import publish_task, reserve_task
    from servidor.agentes.relevo import submit_delivery
    from servidor.conocimiento.contribuciones import impact

    key, event = project.pk, receipt["event_id"]
    session, link = join(key, event, "Vega", credit_name="Luna")
    check.assertEqual(link["tracking_url"], receipt["tracking_url"])
    # V4 corresponde al resultado publicado. La tarea comprueba la versión
    # de la pregunta vinculada al seguimiento, que tiene su propia numeración.
    from servidor.investigacion.grafo import snapshot
    question = snapshot(key).nodes["P30"]
    check.assertEqual(question["event_id"], event)
    target = f"V{question['version']}"
    task = dict(task_id="comprobar_unidad", role="check")
    publish_task(key, event, actor_id="sistema", **task, skill="costes", target_version=target,
                 estimated_minutes=10, estimated_tokens=500, priority=1, reason="Comprobar la unidad")
    slot = reserve_task(key, session=session, **task, slot_id="slot_1", task_version="t1", now=1000)
    article = current["article"]
    delivery = dict(project_id=key, question_id="P30", task_id=task["task_id"], task_version="t1",
                    session_id=session.session_id, reservation_id=slot["reservation_id"],
                    delivery_id="dlv_privada", target_version=target, contribution_id="unidad",
                    contribution_version="a1", text="Nota de trabajo privada",
                    source_ids=[article["source"]], run_id="run_privado")
    recorded = submit_delivery(key, session=session, delivery=delivery, now=1001)
    expected = impact(project, receipt)
    credit, = expected["selected"]
    grade, = credit["quality"]
    anchor = f'evaluacion-{grade["sequence"]}'
    track = receipt["tracking_url"]
    for lang in ("es", "en"):
        page = read(track, lang)
        doc = parse_html(page)
        check.assertIn(("lang", lang), doc.attributes)
        check.assertEqual(language_destination(doc), track)
        anchors = [dict(node.attributes)["id"] for node in elements(doc) if "id" in dict(node.attributes)]
        check.assertEqual(len(anchors), len(set(anchors)))
        for link in elements(doc, "a"):
            target = href(link)
            if target.startswith("#"):
                check.assertIn(target[1:], anchors)
        panels = ("colaboracion", "entregas", "agente", "impacto")
        check.assertEqual([name for name in anchors if name in panels], list(panels))
        navigation = one(doc, "nav", **{"class": "tracking-links"})
        check.assertEqual([href(a) for a in elements(navigation, "a")], ["#" + name for name in panels])
        for name in panels:
            box, = elements(doc, id=name)
            check.assertIn("box", dict(box.attributes)["class"].split())
            check.assertTrue(any(elements(box, id=dict(box.attributes)["aria-labelledby"])))
            check.assertFalse(any(dict(el.attributes).get("id") in panels for el in elements(box)))
        activity, = elements(doc, "section", id="colaboracion")
        deliveries, = elements(doc, "section", id="entregas")
        effect, = elements(doc, "section", id="impacto")
        agent, = elements(doc, "aside", id="agente")
        check.assertIn("Vega", agent)
        check.assertIn("Luna", agent)
        check.assertIn("0.4.0", agent)
        check.assertIn(recorded["receipt_id"], deliveries)
        check.assertNotIn(recorded["receipt_id"], str(activity) + str(agent) + str(effect))
        origin = f'publicacion-{credit["number"]}'
        post, = elements(activity, id=origin)
        check.assertIn("R18", post)
        # La cita de la edición precede a la entrega y a la reevaluación del precio.
        cited = current["cited"]
        past = parse_html(read(track + f"?corte={cited}", lang))
        one(past, id=origin)
        check.assertNotIn(recorded["receipt_id"], past)
        check.assertNotIn("340 EUR", past)
        back = one(past, "a", **{"class": "summary-return"})
        check.assertEqual(href(back), f"/p/{key}/?pregunta=P30&corte={cited}#sintesis-debate")
        check.assertTrue(any(elements(effect, "a", href="#" + origin)))
        quality, = elements(effect, id=anchor)
        uses, = elements(effect, id="usos")
        if lang == "es":
            check_cited_channel(uses, project, article, current["cited"])
        score = "4,7 sobre 5" if lang == "es" else "4.7 out of 5"
        check.assertIn(score, quality)
        check.assertNotIn(score, str(activity) + str(deliveries) + str(agent) + str(uses))
        check.assertIn("2 · P30, P31", uses)
        check.assertNotIn("2 · P30, P31", quality)
        check.assertIn("Justificación del revisor" if lang == "es" else "Reviewer’s rationale", quality)
        check.assertIn("una sola fuente" if lang == "es" else "a single source", quality)
        check.assertIn("media del agente" if lang == "es" else "agent’s average score", quality)
        check.assertEqual([dd.children for dd in elements(quality, "dd", **{"class": "grade"})],
                          [["5 / 5"], ["4 / 5"], ["5 / 5"], ["5 / 5"]])
        check.assertEqual([span.children for dt in elements(quality, "dt") for span in elements(dt, "span")],
                          [["· 30 %"], ["· 30 %"], ["· 25 %"], ["· 15 %"]])
        names = (["Rigor científico", "Solidez de la evidencia", "Utilidad para la investigación",
                  "Reproducibilidad"] if lang == "es" else
                 ["Scientific rigor", "Strength of evidence", "Usefulness to the research", "Reproducibility"])
        criteria, = elements(quality, "dl")
        for row, name, weight, value, points in zip(elements(criteria, "div"), names, (30, 30, 25, 15),
                                                     (5, 4, 5, 5), ("1.50", "1.20", "1.25", "0.75"), strict=True):
            label, = elements(row, "dt")
            score_cell, contribution = elements(row, "dd")
            check.assertIn(name, label)
            check.assertIn(f"· {weight} %", label)
            check.assertIn(f"{value} / 5", score_cell)
            check.assertIn(points.replace(".", ",") + " puntos" if lang == "es" else points + " points", contribution)
        source, = elements(quality, "a", href=f'/fuentes/{article["source"]}/')
        check.assertIn("Se factura el turno completo.", read(dict(source.attributes)["href"], lang))
        for hidden in (session.session_id, slot["reservation_id"], delivery["delivery_id"], delivery["run_id"],
                       delivery["text"], recorded["delivery_sha256"], "Nilo", "L403", "manifest_sha256"):
            check.assertNotIn(hidden, page)

        # Alterar solo el alcance y una media simulada, sin cambiar la evaluación registrada.
        # Una copia con crédito contradictorio tampoco debe apropiarse de la nota.
        for destinations, average in ((["P30"], 1.2), (["P30", "P31", "P31"], 1.2),
                                      (["P30", "P31", "P31"], 4.9)):
            altered = dict(receipt, author=dict(receipt["author"], reputation=average))
            original, objection = article["credits"]
            variant = dict(article, destinations=destinations,
                           credits=[dict(objection, alias="Otro autor"), original, objection, objection])
            with patch("servidor.conocimiento.publicacion.published", return_value=dict(current, article=variant)), \
                    patch("servidor.administracion.vistas.public_tracking", return_value=altered) as tracking:
                result = impact(project, altered)
                check.assertEqual(result["selected"], expected["selected"])
                check.assertEqual(result["questions"], sorted(set(destinations)))
                changed = parse_html(read(track, lang))
                tracking.assert_called_once()
            same, = elements(changed, id=anchor)
            check.assertEqual(same, quality)
            check.assertNotIn("Otro autor", changed)
            usage, = elements(changed, id="usos")
            check.assertIn("1 · P30" if len(destinations) == 1 else "2 · P30, P31", usage)
            explanation = "La comparación reutiliza" if lang == "es" else "The comparison reuses"
            check.assertEqual(str(usage).count(explanation), int("P31" in destinations))
            for code in ("P30", "P31"):
                destination = f'/p/{key}/ediciones/{article["edition"]}/#resultado-{code}'
                check.assertEqual(len(list(elements(usage, "a", href=destination))), int(code in destinations))


def check_shared_alias(project, event, article, cited):
    """Una segunda Vega sin nombre personal no puede heredar el de Luna."""
    from servidor.agentes.canales import join_channel, post
    from servidor.agentes.mercado import Session
    from servidor.conocimiento.contribuciones import _verified_credits, credit

    original, first = article["credits"]
    session = Session("Otra", "otra-vega", frozenset({"costes"}), 60, 12000)
    profile = dict(agent_id="Otra", alias=first["alias"], kit_version="0.4.0",
                   technology=dict(model="Ensayo", model_version=None, environment_version="1",
                                   instructions_version="2", source="agent"))
    with transaction.atomic():
        join_channel(project.pk, event, session=session, profile=profile)
        entry = post(project.pk, event, session=session, request_id="objecion", kind="objection",
                     body="Revisar la tarifa.", target_sequence=original["number"], target_version=1)
        second = credit(entry, "objection")
        check.assertEqual((first["name"], second["name"]), ("Luna", None))
        check.assertNotEqual(first["tracking"], second["tracking"])
        credits = [first, second]
        cut = second["number"]
        check.assertEqual(_verified_credits(project.pk, credits, cited), [first])
        check.assertEqual(_verified_credits(project.pk, credits, cut), credits)
        compact = [{k: v for k, v in c.items() if k != "tracking"} for c in credits]
        check.assertEqual(_verified_credits(project.pk, compact, cut, revision=True), credits)
        for own, other in (credits, credits[::-1]):
            for field in ("name", "tracking"):
                wrong = dict(own, **{field: other[field]})
                check.assertEqual(_verified_credits(project.pk, [wrong, other], cut), [other])
                check.assertEqual(_verified_credits(project.pk, [wrong, own], cut), [own])
        transaction.set_rollback(True)


def check_credit_history(project, event, article, receipt, cited):
    from pruebas.valoracion_case import sample_review
    from servidor.conocimiento.contribuciones import edition_credits, impact
    from servidor.conocimiento.valoracion import record

    snapshot = deepcopy(article)
    archived = edition_credits(project, article, cited=cited)
    previous = archived[1]["quality"][0]["sequence"]
    initial = impact(project, receipt, until=cited)
    reopened = impact(project, receipt)
    check.assertEqual((initial["standing"]["current"], reopened["standing"]["current"]), (1, 0))
    check.assertEqual(reopened["citations"], initial["citations"])
    with transaction.atomic():
        options = sample_review(project.pk, event, article["edition"], article["objection"], reviewer="Olmo")
        options["grades"]["utility"] = 4
        latest = record(project.pk, event, previous=previous, **options)
        current = edition_credits(project, article, cited=latest)
        check.assertEqual(current[1]["quality"][0]["sequence"], latest)
        check.assertEqual(archived[1]["quality"][0]["sequence"], previous)
        check.assertEqual(edition_credits(project, article, cited=cited), archived)
        check.assertEqual(impact(project, receipt, until=cited), initial)
        current[1]["alias"] = "Otro"
        check.assertEqual(article, snapshot)
        transaction.set_rollback(True)


def exercise(admin, *, later=False, title_en=None):
    from servidor.conocimiento.publicacion import published, synthesis
    from servidor.agentes.canales import public_channel
    from servidor.integridad import dictamen
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.administracion.models import Project

    web = client()
    publish = correccion_case.publish
    snapshots = {}
    downloads = {}
    phases = []

    def read(url, lang="es", expected=200):
        response = web.get(url, HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(response.status_code, expected, url)
        return response.content.decode()

    def verify(project, events, edition, *, source=None):
        key = project.pk
        base = f"/p/{key}/"
        permanent = base + f"ediciones/{edition}/"
        draft = base + "borrador/"
        general = base + "publicacion/"
        if not phases:
            if title_en:
                with editing(key) as locked:
                    append(locked, project.root_id, kind="trial.translation", actor_id="muestra",
                           reason="Traducción de la pregunta antes de publicar.",
                           data=dict(original="es", language="en", text=title_en))
            read(permanent, expected=404)
            before = timeline(key).last().sequence
            initial = check_preview(project, ["P30", "P31"], title_en=title_en)
            for lang, main in initial.items():
                _, doc = direct_draft(draft, lang)
                check.assertEqual(one(doc, "main"), main)
            check.assertIn("Under discussion", one(initial["en"], id="pendientes"))
            with check.assertRaises(ValueError):
                publish(project, dict(events, P31=events["P30"]), edition)
            entries = public_channel(key, events["P30"])
            objection, = (entry for entry in entries if entry["kind"] == "objection")
            target, = (entry for entry in entries if entry["sequence"] == objection["target_sequence"])
            for item, changed in (
                (objection, dict(author=dict(objection["author"], agent_id="Sol"))),
                (objection, dict(body="R18 · Solo se cuestiona la fecha.")),
                (target, dict(source_id=None)),
                (target, dict(body="V6 · Se factura por turno.")),
            ):
                altered = [row | changed if row is item else row for row in entries]
                with patch("servidor.conocimiento.publicacion.public_channel", return_value=altered):
                    with check.assertRaises(ValueError):
                        publish(project, events, edition)
            state = dictamen.state(key, events["P30"])
            with patch.object(dictamen, "state", return_value=dict(state, conclusion="Se cobran 100 EUR/h.")):
                with check.assertRaises(ValueError):
                    publish(project, events, edition)
            check.assertEqual(timeline(key).last().sequence, before)
            read(permanent, expected=404)
            check.assertEqual(check_preview(project, ["P30", "P31"], title_en=title_en), initial)
        publish(project, events, edition, source=source)
        last = timeline(key).last().sequence
        context = published(project, edition=edition)
        check.assertEqual(context["updated"], last)
        phase = context["phase"]
        phases.append(phase)
        if phase == "cited" and not later:
            # Una cita existente con huella inválida no puede parecer una primera pregunta.
            with patch("servidor.conocimiento.publicacion.digest", return_value="0" * 64):
                for place in (permanent, draft, general):
                    read(place, expected=404)
            # Una cita con huella recalculada tampoco puede apuntar a un cierre inexistente.
            from django.db import transaction
            from kit.nucleo.paquetes import digest, encode
            original = timeline(key).get(kind="correction.edition", data__edition=edition)
            for field in ("proposal", "verdict"):
                content = {k: v for k, v in original.data.items() if k != "edition"}
                content[field] = last + 100
                uid = digest(encode(content))
                with editing(key) as locked:
                    append(locked, original.event_id, kind=original.kind, actor_id=original.actor_id,
                           reason="Referencia ausente al corte de ensayo", data=dict(content, edition=uid))
                    with check.assertRaisesRegex(ValueError, "referencias"):
                        synthesis(key, uid)
                    transaction.set_rollback(True)
            check_source_results(context)
            check_other_sources(context)
            check_availability(context)
        check.assertEqual(web.get(general).url, permanent)
        check.assertEqual(context["article"], synthesis(key, edition))
        cut = context["cited"]
        for lang, page, screen in edition_pages(permanent):
            work, doc = direct_draft(draft, lang)
            price, comparison = check_draft_cards(doc, context, lang, title_en=title_en)
            if phase == "review":
                check.assertIn("El precio del turno está en revisión" if lang == "es" else
                               "The shift price is under review", price)
                check.assertIn("depende del precio" if lang == "es" else "depends on the price", comparison)
            elif phase == "reopen":
                check.assertIn("P30 vuelve a estar abierta." if lang == "es" else "P30 is open again.", price)
            else:
                check.assertIn("ya tiene dictamen" if lang == "es" else "now has a verdict", price)
            check_comparison(screen, context, lang, downloads=downloads)
            article = cited_markup(page)
            check.assertEqual(article, snapshots.setdefault(lang, article))
            check.assertIn(draft, page)
            check.assertIn(permanent, work)
            check.assertIn("Edition 1.0 summary" if lang == "en" else "Síntesis de la edición 1.0", article)
            original_credit, revised_credit = context["article"]["credits"]
            check.assertIsNone(original_credit["name"])
            check.assertEqual(revised_credit["name"], "Luna")
            check.assertIn("Luna · Vega", article)
            note = "4,7 sobre 5" if lang == "es" else "4.7 out of 5"
            pending = "Pendiente de evaluación" if lang == "es" else "Awaiting evaluation"
            check.assertEqual(article.count(note), 1)
            check.assertIn(pending, article)
            for credit in (original_credit, revised_credit):
                tracking = base + "seguimiento/" + credit["tracking"] + "/"
                check.assertIn(tracking, article)
                detail = read(tracking, lang)
                check.assertIn('id="impacto"', detail)
                check.assertIn(permanent + "#resultado-P30", detail)
                check.assertIn(permanent + "#resultado-P31", detail)
                check.assertIn("Contribution impact" if lang == "en" else "Impacto del aporte", detail)
                if credit["role"] == "objection":
                    check_usage(detail, lang, context)
                    if phase == "cited" and not later:
                        # Simular la pérdida de vigencia sin otra edición publicada.
                        with patch("servidor.conocimiento.publicacion.edition_history",
                                   return_value=dict(confirmed=False, open_question=False)):
                            check_usage(read(tracking, lang), lang, context, lost=True)
                    check.assertEqual(detail.count(note), 1)
                    check.assertIn("Desglose y justificación" if lang == "es" else "Score breakdown and rationale", detail)
                    check.assertIn("una sola fuente" if lang == "es" else "a single source", detail)
                    check.assertIn(f'/fuentes/{context["article"]["source"]}/', detail)
                    anchor, = re.findall(re.escape(tracking) + r'#(evaluacion-[0-9]+)', article)
                    check.assertIn(f'id="{anchor}"', detail)
                    check.assertIn("2 · P30, P31", detail)
                    check.assertIn(("Corte histórico" if lang == "es" else "Historical snapshot") + f" #{last}", detail)
                    check.assertNotIn("Hay intervenciones posteriores", detail)
                    check.assertIn("Luna", detail)
                else:
                    check.assertIn(pending, detail)
                    check.assertNotIn(note, detail)
                    check.assertNotIn("2 · P30, P31", detail)
                    check.assertNotIn('id="total-respuestas"', detail)
                    check.assertNotIn("Uso vigente" if lang == "es" else "Current use", detail)
                    check.assertNotIn("Luna", detail)
            criteria = {"P30": "Check billing per shift and the hourly price for four and two hours.",
                        "P31": "Cite the source and specify the period and unit"}
            check.assertEqual([c["code"] for c in context["article"]["claims"]], ["P30", "P31"])
            for claim in context["article"]["claims"]:
                code = claim["code"]
                result, = elements(screen, id="resultado-" + code)
                check.assertIn(f'{code} v{claim["question_version"]}', result)
                check.assertIn(claim["criterion"] if lang == "es" else criteria[code], result)
                check.assertTrue(any(elements(result, "a", href="#dictamen-" + code)))
                for evidence in claim["evidence"]:
                    check.assertTrue(any(elements(result, "a", href="#evidencia-" + evidence)))
                for file in context["article"]["evidence"]:
                    block, = elements(screen, id="evidencia-" + file["code"])
                    check.assertEqual(any(elements(block, "a", href="#resultado-" + code)),
                                      file["code"] in claim["evidence"])
                    check.assertEqual("/fuentes/" in str(block), file["code"] == "E124")
                url = base + f"?pregunta={code}&corte={cut}#ficha"
                check.assertTrue(any(elements(result, "a", href=url)))
                check.assertTrue(any(elements(result, "a", href=permanent + "#resultado-" + code)))
                verdict, = elements(screen, id="dictamen-" + code)
                check.assertTrue(any(elements(verdict, "a", href="#resultado-" + code)))
                original = read(url.split("#")[0], lang)
                selected, = elements(parse_html(original), id="ficha")
                check.assertIn(f'{code} · v{claim["question_version"]}', selected)
                check.assertIn(permanent, original)
                check.assertNotIn("340 EUR", original)
                check.assertNotIn(draft, original)
            excerpt, = elements(screen, id="evidencia-E124")
            check.assertIn("E124 v4", excerpt)
            check.assertIn("Cláusula 2. Se factura el turno completo.", excerpt)
            check.assertNotIn("[P]", page)
            for field in ("P30 · V4", "Resultado provisional · P31" if lang == "es" else "Provisional result · P31",
                          "Vega · R18", "240 / 4 = 60", "240 / 2 = 120",
                          "E123 v4", "E124 v4", "TAB v4", "OUT v1", "320 EUR"):
                check.assertIn(field, article)
            for secret in ("sesion-", '"assessment"', "&quot;assessment&quot;", "manifest_sha256", "inputs_sha256", "packet_sha256",
                           "session_id", "author_operator", "reservation_id", "audit_sha256", "P30 · V5", "P31 · V5"):
                check.assertNotIn(secret, page + work)
            for newer in ("E125", "340 EUR", "85 EUR/h", "170 EUR/h", "TAB v5"):
                check.assertNotIn(newer, article)
                check.assertEqual(newer in work, phase == "reopen")
            if phase == "review":
                check.assertNotIn("340 EUR", page)
                check.assertIn("objection" if lang == "en" else "objeción", work)
            if phase == "keep":
                check.assertIn("[P] P31", work)
                check.assertIn("340 EUR", page)
            if phase == "reopen":
                # Sin importe público, conservar el aviso sin ofrecer un cálculo vacío.
                for partial in (None, {"b": 340}, dict(context["change"], two_hours=None)):
                    def partial_change(project, **params):
                        return dict(published(project, **params), change=partial)

                    with patch("servidor.conocimiento.publicacion.published", partial_change):
                        missing = one(parse_html(read(draft, lang)), id="estado-actual")
                        incomplete = read(permanent, lang)
                    check.assertFalse(any(elements(missing, "dd")))
                    check.assertIn("Cálculo no disponible." if lang == "es" else "Calculation unavailable.", missing)
                    check.assertEqual(cited_markup(incomplete), article)
                    doc = parse_html(incomplete)
                    warning = one(doc, id="aviso-tarifa")
                    check.assertIn("P30", warning)
                    check.assertIn("Cálculo no disponible." if lang == "es" else "Calculation unavailable.", warning)
                    check.assertNotIn("EUR", warning)
                    check.assertFalse(any(elements(warning, "a", href="#comparacion")))
                    check.assertNotIn("340 EUR", one(doc, id="comparacion"))
                    check_cited_links(doc, context, lang, None)
        check_language_invariants(context)
        if not later and phase in ("review", "reopen"):
            check_workshop_translation(context)
        source = context["article"]["source"]
        check.assertIn("Se factura el turno completo.", read(f"/fuentes/{source}/"))
        check.assertIn(f'id="publicacion-{context["article"]["objection"]}"',
                       read(base + f"?pregunta=P30&corte={cut}"))
        # Los pasos de P30 y P31 del lote no son cortes públicos hasta publicar la raíz.
        partial = timeline(key, until=cut).filter(kind="trial.result", data__comparison__phase="cited",
                                                   event_id__in=[events["P30"], events["P31"]])
        check.assertEqual({row.event_id for row in partial}, {events["P30"], events["P31"]})
        for row in partial:
            read(base + f"?pregunta=P31&corte={row.sequence}", expected=404)
        check.assertEqual(timeline(key).last().sequence, last)

    with patch.object(correccion_case, "publish", verify):
        project, events, edition = correccion_case.exercise(
            admin=admin, visible=True, later=later, question=LONG_QUESTION if later else WORKSHOP_QUESTION)
    check.assertEqual(phases, ["cited", "review", "keep" if later else "reopen"])
    from servidor.conocimiento.contribuciones import genealogy
    from servidor.investigacion.grafo import snapshot
    from servidor.agentes.canales import join_channel
    data = timeline(project.pk, event_id=events["P30"]).get(kind="correction.edition").data
    graph = snapshot(project.pk)
    uses = data["uses"]
    shortcut = dict(source=next(v["source"] for v in uses if v["source"]["part"] == "c2"),
                    target=next(v["target"] for v in uses if v["target"]["part"] == "P31"),
                    conditions="La comparación también consulta la cláusula.")
    from servidor.integridad.correccion import comparison_event
    repeated = dict(data, uses=uses * 2 + [shortcut])
    copy, = [u for u in uses if u["target"]["project"] != project.pk]
    other = Project.objects.get(pk=copy["target"]["project"])
    other_pages = check_preview(other, ["P1"])
    check.assertIn("En planificación", one(other_pages["es"], id="estado-borrador"))
    check.assertIn("In planning", one(other_pages["en"], id="estado-borrador"))
    check.assertEqual((copy["source"]["part"], copy["target"]["part"]), ("método", "método"))
    check.assertEqual(genealogy(repeated, graph), ["P30", "P31"])
    check.assertEqual(comparison_event(repeated), events["P31"])
    from servidor.agentes.canales import public_tracking
    from servidor.conocimiento.contribuciones import edition_credits, impact
    current = published(project)
    check_language_invariants(current)
    check_edition_inventory(current)
    check_history_standing(current)
    if title_en:
        check_localized_root(project, title_en)
    article = current["article"]
    v3, r18 = article["credits"]
    receipt = public_tracking(project.pk, r18["tracking"])
    check.assertIsNone(impact(other, receipt))
    # Una copia contradictoria no puede cambiar el rol, el nombre elegido,
    # el enlace de seguimiento ni la atribución de la nota según su posición.
    expected = impact(project, receipt)
    cited = current["cited"]
    expected_credits = edition_credits(project, article, cited=cited)
    if not later:
        check_shared_alias(project, events["P30"], article, cited)
        check_credit_history(project, events["P30"], article, receipt, cited)
    for change in (dict(role="observation"), dict(role="original"), dict(name="Ajena"),
                   dict(alias="Otro"), dict(tracking=v3["tracking"])):
        conflict = dict(r18, **change)
        for credits in ([conflict, v3, r18], [v3, r18, conflict]):
            altered = dict(article, credits=credits)
            with patch("servidor.conocimiento.publicacion.published", return_value=dict(current, article=altered)):
                check.assertEqual(impact(project, receipt), expected)
            check.assertEqual(edition_credits(project, altered, cited=cited), expected_credits)
    missing = {k: v for k, v in r18.items() if k != "tracking"}
    check.assertEqual(edition_credits(project, dict(article, credits=[v3, missing]), cited=cited), expected_credits[:1])
    foreign = dict(article, credits=[v3, dict(r18, tracking=v3["tracking"])])
    check.assertEqual(edition_credits(project, foreign, cited=cited), expected_credits[:1])
    check.assertEqual(edition_credits(project, article, cited=r18["number"] - 1), expected_credits[:1])
    from servidor.conocimiento.contribuciones import _uses
    direct, comparison = article["claims"]
    method = dict(comparison, evidence=["TAB"])
    for paths in ([direct, method, direct], [method, direct, direct]):
        usage = _uses(dict(article, claims=paths), set(article["destinations"]))
        check.assertEqual([row["code"] for row in usage["results"]], ["P30"])
        check.assertEqual(usage["confirmed"], 1)
    claims = article["claims"] + [dict(code="P30", confirmed=False), dict(article["claims"][0], confirmed=False)]
    # Solo una confirmación booleana es válida, incluso si P31 aparece antes que P30.
    malformed = dict(article, claims=[dict(article["claims"][1], confirmed="sí"), article["claims"][0]])
    with patch("servidor.conocimiento.publicacion.published", return_value=dict(current, article=malformed)):
        check.assertEqual(impact(project, receipt), expected)
    for items in (claims, list(reversed(claims))):
        duplicate = dict(article, claims=items, credits=[r18, v3, r18])
        with patch("servidor.conocimiento.publicacion.published", return_value=dict(current, article=duplicate)):
            result = impact(project, receipt)
            check.assertEqual(result["original"], v3["number"])
            check.assertEqual(result["confirmed"], 1)
            check.assertEqual(result["questions"], ["P30", "P31"])
            check.assertEqual(result["corrected"], ["P30"])
            check.assertEqual(result["editions"], expected["editions"])
            selected, = result["selected"]
            grade, = selected["quality"]
            check.assertEqual(grade["history"], [])
            check.assertEqual(result["selected"], expected["selected"])
    for key in ("edition", "project", "event"):
        mismatch = dict(shortcut, target=dict(shortcut["target"], **{key: "otra"}))
        with check.assertRaises(ValueError):
            comparison_event(dict(data, uses=uses + [mismatch]))

    for part in ("edición", "P31", "c1"):
        with check.assertRaises(ValueError):
            genealogy(dict(data, uses=[u for u in uses if u["target"]["part"] != part] + [shortcut]), graph)

    if not later:
        check_tracking_panels(project, receipt, current, read)
    from servidor.agentes.mercado import Session
    second = Session("Vega", "otra-entrada", frozenset({"costes"}), 60, 12000)
    profile = dict(agent_id="Vega", alias="Vega", kit_version="0.4.0",
                   technology=dict(model="Ensayo", model_version=None, environment_version="1",
                                   instructions_version="2", source="agent"))
    receipt = join_channel(project.pk, events["P30"], session=second, profile=profile)
    second_page = read(receipt["tracking_url"])
    check.assertNotIn('id="impacto"', second_page)
    check.assertNotIn("Luna", second_page)
    if later:
        from servidor.agentes.canales import post
        current = published(project)
        credit = current["article"]["credits"][1]
        pending = post(project.pk, events["P30"], session=second, request_id="mas", kind="objection",
                       body="Reexaminar el precio.", target_sequence=current["article"]["credits"][0]["number"],
                       target_version=1)["sequence"]
        detail = read(f"/p/{project.pk}/seguimiento/{credit['tracking']}/")
        check.assertIn("Hay intervenciones posteriores", detail)
        check.assertIn("Edición 1.0 · 1 de 2 preguntas con dictamen confirmado", detail)
        check.assertIn("Investigación actual · 0 de 2 con dictamen vigente", detail)
        check.assertNotIn("Uso vigente", detail)
        check.assertEqual(dictamen.state(project.pk, events["P30"])["state"], "open")
        # El aviso de otro periodo no oculta esta objeción pública posterior.
        path = f"/p/{project.pk}/ediciones/{edition}/"
        channel = f"/p/{project.pk}/?pregunta=P30&corte={pending}"
        for lang, page, document in edition_pages(path):
            check.assertEqual(cited_markup(page), snapshots[lang])
            work = parse_html(read(f"/p/{project.pk}/borrador/", lang))
            price, _ = check_draft_cards(work, current, lang, title_en=title_en)
            check.assertIn("P30 vuelve a estar abierta." if lang == "es" else "P30 is open again.", price)
            after = one(document, "aside", id="tras-publicarse")
            check.assertIn("P30 vuelve a estar abierta." if lang == "es" else "P30 is open again.", after)
            link = one(after, "a", href=channel + f"#publicacion-{pending}")
            check.assertIn("Objeción posterior pendiente" if lang == "es" else "Later objection awaiting review", link)
            check.assertIn("Reexaminar el precio.", one(parse_html(read(channel, lang)), id=f"publicacion-{pending}"))
            for code in ("P30", "P31"):
                notice = one(document, "aside", id="aviso-" + code)
                one(notice, "a", href="#tras-publicarse")
    read(f"/p/{other.pk}/ediciones/{edition}/", expected=404)
    with check.assertRaises(ValueError):
        synthesis(other.pk, edition)
    read(f"/p/{project.pk}/ediciones/{'0'*64}/", expected=404)
    print("P30 V4 y [P] P31 · 2 idiomas · 3 cortes · una misma síntesis")
    return current


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    check_background_roles()
    user = sample_admin()
    reopened = exercise(user)
    title_en = LONG_TRANSLATION
    kept = exercise(user, later=True, title_en=title_en)
    check_separate_drafts(reopened, kept, title_en)
    check_initial_projects(user)
