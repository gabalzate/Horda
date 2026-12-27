"""T016 y T042. Recorrido de La Horda hasta la edición 1.0, sin cuentas ni servidor."""
from pathlib import Path
import sys
from urllib.parse import urljoin, urlsplit

from django.test.html import parse_html

from pruebas.demo import populate
from pruebas.idioma_case import check_public_navigation, check_resources, elements, language_destination, switch_language
from pruebas.paginacion_case import href, one, query
from pruebas.portal_case import check, client, setup, submit
from pruebas.recorrido_case import public_rooms
from pruebas.round_case import sample_admin
from pruebas.salas import research_examples
from pruebas.source_case import clarification_form, textarea_value
from pruebas.temas_case import check_filtered_cards
from pruebas.validacion_aportes_case import draft


def counts():
    from servidor.administracion.models import PublicSource, SourceClarification
    from servidor.investigacion.models import ResearchEvent

    return ResearchEvent.objects.count(), PublicSource.objects.count(), SourceClarification.objects.count()


def read(path):
    """Usar el selector de la página y volver en la misma sesión, sin perder el corte."""
    reader = client()
    response = reader.get(path, HTTP_ACCEPT_LANGUAGE="es")
    check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, "es"))
    page = parse_html(response.content.decode())
    before = counts()
    for lang in ("en", "es"):
        target = language_destination(page)
        check.assertEqual(urlsplit(target).path, urlsplit(path).path)
        check.assertEqual(query(target), query(path))
        html = switch_language(reader, page, lang)
        page = parse_html(html)
        check.assertEqual(language_destination(page), target)
        check.assertEqual(counts(), before)
        yield lang, page, html


def translate_form(author, path, response, values, *, clarification=False, errors=False):
    """Enviar el formulario asociado al botón, incluido su CSRF, sin pulsar publicar."""
    before = counts()
    for lang in ("en", "es"):
        page = parse_html(response.content.decode())
        button = one(page, "button", name="language", type="submit", value=lang, lang=lang)
        attrs = dict(button.attributes)
        check.assertIn("formnovalidate", attrs)
        check.assertEqual(attrs["form"], "clarification" if clarification else "contribution")
        form = one(page, "form", method="post", id=attrs["form"])
        action = dict(form.attributes).get("action", path)
        check.assertEqual(action, path + "completar/" if clarification else path)
        hidden = {attrs["name"]: attrs["value"] for field in elements(form, "input", type="hidden")
                  if "name" in (attrs := dict(field.attributes))}
        # El borrador de esta prueba usa el cambio de unidad con JS. El control
        # de noscript solo viaja en el recorrido por pasos de quote_without_scripts.
        hidden.pop("amount_unit", None)
        key = "review" if clarification else "contribution_id"
        check.assertEqual(hidden[key], values[key])
        check.assertTrue(hidden["csrfmiddlewaretoken"])
        response = author.post(action, {**values, **hidden, "language": lang})
        check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, lang))
        html = response.content.decode()
        result = parse_html(html)
        check.assertIn(("lang", lang), result.attributes)
        check.assertEqual(any(elements(result, role="alert")), errors)
        if clarification:
            rendered = dict(review=clarification_form(response, path, ["answer_duration"]),
                            answer_duration=textarea_value(html, "answer_duration"))
        else:
            rendered = draft(response)
        check.assertEqual(rendered, values)
        check.assertEqual(counts(), before)
        values = rendered
        yield lang, result, response


def contribute(pages, path, back, *, quote=False):
    author = client()
    initial = author.get(path)
    check.assertEqual(initial.status_code, 200)
    values = dict(draft(initial), citation="https://campus.example.org/ficha.pdf?a=1&b=2#p17",
                  passage="Ficha 7\n  Cada turno dura 2,5 horas.", credit_mode="named", public_credit="Brisa")
    if quote:
        values.update(answer_origin="Campus", answer_issued_on="2030-01-15", answer_validity="2030",
                      answer_services="Limpieza", answer_currency="EUR", answer_amount="30",
                      answer_billing_unit="shift", answer_duration="2", answer_billing_rule="Solo turnos completos.")
    partial = dict(values, answer_duration="") if quote else dict(values, public_credit="")
    for lang, page, response in translate_form(author, path, initial, partial):
        code = "P17" if quote else "P1"
        check.assertIn(f"{code} · " + ("Versión 1" if lang == "es" else "Version 1"), page)
    invalid = submit(author, path, draft(response))
    check.assertEqual(invalid.status_code, 400)
    for lang, page, response in translate_form(author, path, invalid, dict(partial, retry="1"), errors=True):
        if quote:
            error = one(page, id="error_duration")
            check.assertIn("Indica cuántas horas" if lang == "es" else "Specify how many hours", error)
        else:
            error = one(page, id="contribution-error")
            check.assertIn("Indica el nombre o alias" if lang == "es" else "Enter the name or alias", error)
    for lang, page, response in translate_form(author, path, response, values):
        check.assertIn("Enlace al documento" if lang == "es" else "Document link", page)
        check.assertIn("Explicación o contexto" if lang == "es" else "Explanation or context", page)
        one(page, "a", href=back, **{"class": "source-back"})
        if lang == "en":
            original = one(page, "details", **{"class": "original wrap"})
            check.assertIn("¿Cuál es la tarifa por hora?" if quote else "¿Cuánto cuesta usar la sala de ensayo 2?",
                           one(original, "p", lang="es"))
        pages[10 if quote else 6, lang] = response.content.decode()
    if quote:
        data = draft(response)
        before = counts()
        receipt = submit(author, path, data)
        check.assertEqual((receipt.status_code, receipt.url), (302, f'/fuentes/{data["contribution_id"]}/'))
        after = counts()
        check.assertEqual(after[1], before[1] + 1)
        check.assertEqual(submit(author, path, data).url, receipt.url)
        check.assertEqual(counts(), after)
        return author, receipt.url, data["contribution_id"]


def clarify(pages, campus, author, path, source_id):
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.ayuda import verify

    rows = timeline(campus.pk)
    entry = rows.get(kind="help.response", data__source_id=source_id)
    review = verify(campus.pk, "H04", actor_id="Iris", response_sequence=entry.sequence, accepted=False,
                    consumers=[], pending_fields=["duration"], reason="¿Cuántas horas dura el turno?")
    initial = author.get(path)
    key = clarification_form(initial, path, ["answer_duration"])
    check.assertEqual(key, str(review.pk))
    check.assertEqual(textarea_value(initial.content.decode(), "answer_duration"), "")
    values = dict(review=key, answer_duration="2,5")
    for lang, page, _ in translate_form(author, path, initial, values, clarification=True):
        check.assertIn("P17 · Versión 1" if lang == "es" else "P17 · Version 1", page)
        note = one(page, id="discrepancy_duration")
        check.assertIn("indicaste 2 horas y en el extracto figuran 2,5" if lang == "es" else
                       "entered 2 hours in the form, but the excerpt says 2.5", note)
    for lang, page, html in read(path):
        check.assertNotIn(key, html)
        check.assertFalse(any(elements(page, id="clarification")))
        check.assertIn("Necesitamos una aclaración" if lang == "es" else "We need a clarification", page)
        pages[11, lang] = html
    before = counts()
    for _ in range(2):
        check.assertEqual(submit(author, path + "completar/", values).url, path)
    check.assertEqual(counts()[0], before[0] + 1)
    for lang, page, _ in read(path):
        status = one(page, id="estado")
        check.assertIn("2 horas" if lang == "es" else "2 hours", status)
        check.assertIn("2,5 horas" if lang == "es" else "2.5 hours", status)
        check.assertIn("2,5", one(page, id="historial"))
        check.assertIn("Cada turno dura 2,5 horas.", one(page, id="original"))
        check.assertIn("Aclaración pendiente de revisión" if lang == "es" else "Clarification awaiting review", status)


def check_titles(complete, campus):
    from servidor.investigacion.acciones import timeline

    for project, code, phrases in (
        (complete, "P1", ("Two proposals agree on the annual cost.", "The summary still needs an independent review.")),
        (complete, "P31", ("Two reviewers agree on the unit and the period.", "The criteria were checked in the sample.")),
        (campus, "P30", ("Two proposals address the seasonal discount.",
                         "The dates when the discount applies still need to be checked.")),
    ):
        for lang, page, _ in read(f"/p/{project.pk}/?vista=arbol&pregunta={code}"):
            result = one(page, "dl", **{"class": "indicators"})
            for phrase in phrases:
                check.assertEqual(phrase in result, lang == "en")
            check.assertEqual("Fictional data · Annual rates for 2030." in page, lang == "en")
    # El título de la portada actual no se adelanta a la biblioteca histórica.
    rows = timeline(campus.pk, event_id=campus.root_id)
    title = rows.get(kind="trial.translation")
    early = rows.get(kind="round.reveal")
    for step in (early, title):
        for lang, page, _ in read(f"/p/{campus.pk}/biblioteca/?corte={step.sequence}"):
            link = one(page, "a", href=f"/p/{campus.pk}/?corte={step.sequence}")
            translated = lang == "en" and step == title
            check.assertIn(title.data["text"] if translated else campus.root.text, link)
            check.assertEqual(title.data["text"] in page, translated)
            if translated:
                check.assertIn(campus.root.text, one(page, "p", lang="es"))


def check_home_headings(page, lang):
    topics, questions = (("Investigaciones generales", "Preguntas de investigación") if lang == "es"
                         else ("Research topics", "Research questions"))
    check.assertEqual([(dict(h.attributes).get("id"), h.children) for h in elements(page, "h2")],
                      [("temas", [topics]), ("registro", [questions])])


def check_library_tags(finding):
    """Aislar los pendientes de cada tarjeta, incluidos los estados sin esperas."""
    from django.template.loader import render_to_string
    from django.utils.translation import override
    from pruebas.hallazgo_case import check_badge, check_library_labels
    from servidor.conocimiento.hallazgos import library

    base, = library(finding.project_id, until=finding.sequence)
    tested = dict(base, test_counts=dict(base["test_counts"], exploratory=1))
    cards = [
        dict(base, progress=dict(base["progress"], searches=1)),
        dict(tested, progress=dict(searches=1, predictions=1, tests=1, pending=0, proposals=2)),
        dict(tested, progress=dict(searches=0, predictions=2, tests=1, pending=1, proposals=1)),
    ]
    for lang, search_due, search, plan_due, plan, plans, result, waiting, proposal, proposals in (
        ("es", "Búsqueda pendiente", "1 búsqueda de antecedentes", "Predicción pendiente", "1 predicción",
         "2 predicciones", "1 resultado registrado", "1 prueba pendiente", "1 propuesta pública",
         "2 propuestas públicas"),
        ("en", "Search pending", "1 background search", "Prediction pending", "1 prediction",
         "2 predictions", "1 recorded result", "1 pending test", "1 public proposal", "2 public proposals"),
    ):
        with override(lang):
            html = render_to_string("portal/hallazgos.html", dict(findings=cards, library=True))
        expected = (
            ([search, plan_due], False),
            ([search, plan, result, proposals], True),
            ([search_due, plans, result, waiting, proposal], True),
        )
        for article, (labels, explored) in zip(elements(parse_html(html), "article"), expected, strict=True):
            check_library_labels(article, labels, {search_due, plan_due, waiting})
            check_badge(article, lang, explored)


def check_prediction_navigation(page, path, lang, plans):
    """Seguir cada enlace local sin salir del corte de la ficha."""
    section = one(page, "section", **{"aria-labelledby": "que-falta"})
    links = list(elements(section, "a"))
    if not plans:
        check.assertIn("Predicción pendiente" if lang == "es" else "Prediction pending", section)
        check.assertFalse(links)
        return
    for link, plan in zip(links, plans, strict=True):
        target = urlsplit(urljoin(path, href(link)))
        check.assertFalse(target.scheme or target.netloc)
        check.assertEqual(query(target.geturl()).get("corte"), query(path).get("corte"))
        number = plan["sequence"]
        check.assertEqual(target.fragment, f"prediccion-{number}")
        destination = page
        url = target._replace(fragment="").geturl()
        if url != path:
            response = client().get(url, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((response.status_code, response["Content-Language"]), (200, lang))
            destination = parse_html(response.content.decode())
        article = one(destination, id=target.fragment)
        check.assertEqual(article.name, "article")
        period = one(one(article, "h3"), "data", value=plan["period"])
        check.assertIn(f"#{number} ·", article)
        check.assertIn(f"#{number} · {period.children[0]}", link)


def public_home(directory):
    """Generar la vista 01 en una transacción aislada, antes de preparar la regresión."""
    from django.contrib.auth import get_user_model
    from django.db import transaction
    from servidor.administracion.models import Project
    from servidor.investigacion.models import ResearchEvent

    pages = {}
    with transaction.atomic():
        links = populate(directory)
        projects = list(Project.objects.select_related("root", "classification__topic"))
        check.assertEqual(len(projects), 7)
        check.assertEqual([url for _, url in links],
                          ["/?tema=la-horda#investigaciones", "/?tema=metabolomica#investigaciones"])
        listings = {}
        for lang, page, html in read("/"):
            listings[lang] = page
            check_home_headings(page, lang)
            titles = (["Cómo funciona La Horda", "Laboratorio de metabolómica no dirigida de bajo costo"]
                      if lang == "es" else ["How La Horda works", "Low-cost untargeted metabolomics laboratory"])
            topics = list(elements(page, "a", **{"class": "topic-card"}))
            check.assertEqual([one(a, "h3").children[0] for a in topics], titles)
            check.assertEqual([href(a) for a in topics], [url for _, url in links])
            check.assertEqual(len(list(elements(page, **{"class": "project-entry"}))), 7)
            statuses = list(elements(page, **{"class": "directory-status"}))
            check.assertEqual(len(statuses), 9)
            for status in statuses:
                check.assertIn("En planificación" if lang == "es" else "In planning", one(status, "strong"))
                check.assertIn("Sin solicitudes de ayuda" if lang == "es" else "No requests for help", status)
                check.assertFalse(any(elements(status, "progress")))
                info = one(status, "button", **{"class": "progress-info"})
                detail = one(status, id=dict(info.attributes)["popovertarget"])
                check.assertIn("una sola vez" if lang == "es" else "counts once", detail)
                check.assertIn("Llegar al 100 %" if lang == "es" else "Reaching 100%", detail)
            for section in elements(page, "section"):
                check.assertNotRegex(str(section), r"(?i)H04|44[,.]4 %|campus|tarifas?|salas? de ensayo|"
                                                  r"room rates|test rooms|espacios de investigación")
            pages[1, lang] = html
        for (_, url), total in zip(links, (2, 5), strict=True):
            code, = query(url)["tema"]
            members = [project for project in projects if project.classification.topic_id == code]
            check.assertEqual(len(members), total)
            for lang, page, _ in read(url):
                check_home_headings(page, lang)
                one(page, "a", href=url, **{"aria-current": "true"})
                topic = members[0].classification.topic
                heading = one(page, **{"class": "active-topic"})
                check.assertEqual(one(heading, "strong", lang=lang).children,
                                  [topic.title if lang == "es" else topic.title_en])
                check_filtered_cards(page, listings[lang], members, lang)
                grid = one(page, **{"class": "project-grid"})
                rows = list(elements(grid, "li"))
                check.assertEqual(len(rows), total)
                one(page, "a", href="/#investigaciones")
                if total == 5:
                    terms = (("capacidades mínimas", "instrumentación", "recursos e infraestructura",
                              "costos anuales", "software libre") if lang == "es" else
                             ("minimum capabilities", "instrument options", "resources and infrastructure",
                              "annual costs", "free and open-source software"))
                    for card, term in zip(rows, terms, strict=True):
                        check.assertIn(term, one(card, "h3"))
        for project in projects:
            event = ResearchEvent.objects.get(project_id=project.pk)
            check.assertEqual((event.kind, event.event_id), ("trial.translation", project.root_id))
            path = f"/p/{project.pk}/?vista=arbol&pregunta=P1&corte={event.sequence}"
            for lang, page, _ in read(path):
                check.assertIn(event.data["text"] if lang == "en" else project.root.text, one(page, "h1"))
                check.assertIn(project.root.text, page)
                check.assertIn("P1 · v1", one(page, id="ficha"))
                check.assertFalse(any(elements(page, id="debate")))
                check.assertFalse(any(elements(page, "a", href="#debate")))
        check.assertEqual(counts(), (7, 0, 0))
        check.assertFalse(get_user_model().objects.exists())
        transaction.set_rollback(True)
    check.assertFalse(Project.objects.exists())
    check.assertEqual(counts(), (0, 0, 0))
    return pages


def exercise(directory):
    from django.contrib.auth import get_user_model
    from servidor.administracion.models import Project
    from servidor.conocimiento import hallazgos
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import ResearchEvent

    pages = public_home(directory)
    complete, campus, links = research_examples(sample_admin(), review=True)
    _, room = public_rooms()
    check.assertEqual(Project.objects.count(), 7)
    check_public_navigation(campus)
    check_titles(complete, campus)
    home = f"/p/{campus.pk}/"
    room_home = f"/p/{room.pk}/"
    call = timeline(campus.pk).get(kind="help.request")
    objection = timeline(room.pk).get(kind="channel.objection")
    finding = ResearchEvent.objects.get(kind="finding.observation")
    for lang, page, html in read("/"):
        check.assertEqual(len(list(elements(page, "li", **{"class": "project-entry"}))), 7)
        one(page, "a", id=f"project-{room.pk}", href=room_home)
        one(page, "a", id=f"project-{campus.pk}", href=home)
        check.assertIn("Cómo funciona La Horda" if lang == "es" else "How La Horda works", page)
        check.assertNotIn("metabolom", html)
        check.assertIn("44,4 %" if lang == "es" else "44.4 %", page)
    for lang, page, html in read(home + f"?vista=mapa&pregunta=P17&zoom=detalle&corte={call.sequence}"):
        card = one(page, id="ficha")
        check.assertIn("P17 · v1", card)
        objective = "Confirmar la tarifa vigente"
        check.assertTrue(any((objective if lang == "es" else "Confirm the current rate") in summary
                             for summary in elements(card, "summary")))
        if lang == "en":
            check.assertIn("Document amounts and units", card)
            check.assertTrue(any(objective in text for text in elements(card, "p", lang="es")))
        node = one(one(page, id="mapa"), "a", **{"data-key": "P17", "aria-current": "true"})
        check.assertIn(objective if lang == "es" else "Confirm the current rate", node)
        criterion = "Cifras fechadas y trazables"
        check.assertIn(criterion if lang == "es" else "Dated figures with traceable sources", node)
        check.assertIn(criterion, card)
        if lang == "en":
            check.assertNotIn(criterion, node)
            check.assertTrue(any(criterion in original for original in elements(card, "span", lang="es")))
        check.assertFalse(any(elements(one(page, id="solicitud-H04"), "a", **{"class": "button"})))
        pages[2, lang] = html
    for lang, page, html in read(room_home + "?vista=arbol&pregunta=P1"):
        check.assertIn("Conversación pública" if lang == "es" else "Public conversation", one(page, id="titulo-canal"))
        check.assertIn("Debate" if lang == "es" else "Debate on how to investigate", one(page, id="titulo-debate"))
        post = one(page, id=f"publicacion-{objection.sequence}")
        check.assertIn(objection.reason, one(post, "p", lang="es", **{"class": "post-text"}))
        line = one(post, "div", **{"class": "source-line"})
        document = href(one(line, "a", **{"class": "debate-document"}))
        check.assertEqual(urlsplit(document).hostname, "campus.example.org")
        source = f"/fuentes/{objection.data['source_id']}/?mensaje={objection.sequence}"
        one(line, "a", href=source)
        tracking = href(one(post, "a", **{"class": "follow-up"}))
        form = href(one(page, "a", href=room_home + f"aportar/{room.root_id}/"))
        pages[3, lang] = html
    for lang, page, html in read(source):
        heading = one(page, "h1")
        check.assertIn("campus.example.org", heading)
        check.assertNotIn("Río", heading)
        identity = one(page, "dl", **{"class": "source-identity"})
        issuer, agent = elements(identity, "dd")
        check.assertIn("Río", agent)
        check.assertIn("Oficina del campus", issuer)
        one(page, "a", href=room_home + f"?pregunta=P1#publicacion-{objection.sequence}")
        check.assertIn("Cada turno dura dos horas.", one(page, id="original"))
        summary = one(page, id="resumen-fuente")
        for value in ("2 horas", "2029", "Uso pendiente de autorización" if lang == "es" else
                      "Use awaiting authorization"):
            check.assertIn(value, summary)
        choices = one(page, "ul", **{"class": "source-choices"})
        price, = (a for a in elements(choices, "a") if "Nube" in a)
        comparison = href(price).split("#")[0]
        pages[4, lang] = html
    for lang, page, html in read(comparison):
        duration, tariff = elements(one(page, id="comparacion"), "article")
        check.assertIn("Río", duration)
        check.assertIn("2 horas", duration)
        check.assertIn("Nube", tariff)
        check.assertIn("12 euros por turno", tariff)
        check.assertIn("Falta el enlace al documento" if lang == "es" else "Document link missing", tariff)
        check.assertNotIn("2 horas", tariff)
        check.assertNotIn("6 EUR", html)
    for lang, page, html in read(tracking):
        post = one(page, id=f"publicacion-{objection.sequence}")
        check.assertIn("Qué pasó con este aporte" if lang == "es" else "What happened to this contribution", post)
        check.assertIn("Nadir", post)
        pages[5, lang] = html
    contribute(pages, form, room_home + "?pregunta=P1#ficha")
    library = f"/p/{finding.project_id}/biblioteca/?corte={finding.sequence}"
    for lang, page, html in read(library):
        check.assertIn("Hallazgo registrado por" if lang == "es" else "Finding recorded by", page)
        pending = list(elements(one(page, "dl", **{"class": "state"}), "li"))
        check.assertEqual([dict(item.attributes)["class"] for item in pending], ["tag trial", "tag trial"])
        check.assertEqual([item.children[0] for item in pending],
                          ["Búsqueda pendiente", "Predicción pendiente"] if lang == "es" else
                          ["Search pending", "Prediction pending"])
        for name in ("Ariel", "Luna"):
            check.assertIn(name, page)
        detail = href(one(page, "a", **{"class": "button"}))
        pages[7, lang] = html
    check_library_tags(finding)
    for lang, page, html in read(detail):
        check.assertIn("Qué falta comprobar" if lang == "es" else "What remains to be checked", page)
        one(page, "a", href=library)
        check.assertIn(f"#{finding.sequence}", page)
        check_prediction_navigation(page, detail, lang, [])
        pages[8, lang] = html
    # En el ejemplo actual sigue faltando el recuento de rechazos de la predicción exploratoria.
    current = urlsplit(detail).path
    plans = hallazgos.card(finding.project_id, finding.pk)["predictions"]
    check.assertTrue(any(p["stage"] == "exploratory" for p in plans))
    for lang, page, _ in read(current):
        check_prediction_navigation(page, current, lang, plans)
    for lang, page, html in read(home + "?vista=arbol&pregunta=P17"):
        card = one(page, id="solicitud-H04")
        button = one(card, "a", **{"class": "button"})
        check.assertIn("APOYAR" if lang == "es" else "HELP", button)
        for code in ("P23", "P30", "P31"):
            check.assertIn(code, card)
        pages[9, lang] = html
    receipt = contribute(pages, href(button), home + "?pregunta=P17#solicitud-H04", quote=True)
    clarify(pages, campus, *receipt)
    for lang, page, html in read(dict(links)["Edición 1.0"]):
        check.assertIn("Cálculo en revisión" if lang == "es" else "Calculation under review", one(page, id="comparacion"))
        one(one(page, id="aviso-tarifa"), "a", href="#comparacion")
        check.assertEqual(len(list(elements(one(page, id="descargas"), "a", hreflang="es"))), 5)
        summary = one(page, id="sintesis")
        check.assertIn("¿Cómo comparar dos tarifas de salas?", summary)
        check.assertEqual("How can we compare two room rates?" in summary, lang == "en")
        pages[12, lang] = html
    check.assertFalse(get_user_model().objects.exists())
    check.assertEqual(set(pages), {(n, lang) for n in range(1, 13) for lang in ("es", "en")})
    for html in pages.values():
        check_resources(parse_html(html))
    print("La Horda · 01–12 · 7 proyectos de planificación y 7 de regresión · 24 lecturas · 0 cuentas")
    return pages


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise(Path(sys.argv[1]))
