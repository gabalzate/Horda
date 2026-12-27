"""T042/T044. Calendario, cotización y publicación en una sola base de La Horda."""
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from django.test.html import parse_html

from pruebas import correccion_case, hallazgo_case, revision_case, salas
from pruebas.demo_case import check_edition_credit
from pruebas.help_case import open_quote
from pruebas.idioma_case import elements, language_destination
from pruebas.navigation_case import check_impact
from pruebas.paginacion_case import href, one, query
from pruebas.portal_case import check, client, setup, submit
from pruebas.recorrido_case import destination
from pruebas.revision_aportes_case import reserve
from pruebas.round_case import sample_admin


def campus_quote(admin):
    """Luna elige este nombre también en H04. El permiso de uso no acredita una incorporación."""
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline

    campus = salas.sample(admin, waiting=True)
    rows = timeline(campus.pk)
    call = rows.get(kind="help.request")
    home = f"/p/{campus.pk}/"
    url = home + f"ayuda/H04/{call.event_id}/"
    author = client()
    data = open_quote(author, home, url, "P31", "es")
    open_quote(client(), home, url, "P23", "en")
    excerpts = ("Campus, 2030-01-15. Vigente en 2030, limpieza incluida.",
                "Turno completo de 2,5 horas por 30 EUR. No se reserva por horas.")
    data.update(credit_mode="named", public_credit="Luna", citation="https://campus.example.org/cotizaciones/B.pdf",
                passage=" ".join(excerpts), answer_origin="Campus", answer_issued_on="2030-01-15",
                answer_validity="2030", answer_services="Limpieza", answer_currency="EUR", answer_amount="30",
                answer_billing_unit="shift", answer_duration="2,5", answer_billing_rule="Solo turnos completos.")
    receipt = submit(author, url, data)
    response = rows.get(kind="help.response")
    check.assertEqual((receipt.status_code, receipt.url), (302, f'/fuentes/{response.data["source_id"]}/'))
    task = ayuda.requests(campus.pk)["H04"]["validations"][response.sequence]
    decision = ayuda.verify(campus.pk, "H04", **reserve(campus.pk, task, "Luz"), response_sequence=response.sequence,
                            accepted=True, consumers=["P23", "P31"], excerpts=excerpts,
                            reason="La duración coincide con la cotización.")
    prior = rows.filter(kind="tree.requires", sequence__lt=call.sequence).last()
    return prior, call, response, decision


def examples():
    from servidor.administracion.models import Project
    from servidor.conocimiento.publicacion import published
    from servidor.investigacion.models import ResearchEvent

    admin = sample_admin()
    campus = campus_quote(admin)
    revision_case.exercise(admin=admin)
    finding = ResearchEvent.objects.get(kind="finding.observation")
    calendar = Project.objects.get(pk=finding.project_id)
    tariffs, _, edition = correccion_case.exercise(admin=admin, visible=True)
    comparison = published(tariffs, edition=edition)
    _, call, _, _ = campus
    check.assertEqual(len({call.project_id, calendar.pk, tariffs.pk}), 3)
    check.assertEqual(calendar.root.text, tariffs.root.text)
    check.assertEqual(call.sequence, comparison["cited"])
    return campus, finding, comparison


def check_cut(page, path, home, cut, lang, *, findings=(), edition=None):
    """Revisar la página entera. Solo los controles de tiempo permiten abandonar el corte."""
    live = "Ver información vigente" if lang == "es" else "View current information"
    forward = "Movimiento siguiente" if lang == "es" else "Next event"
    controls = [link for panel in elements(page, "div", **{"class": "history-controls"})
                for link in elements(panel, "a", **{"aria-label": forward})]
    check.assertEqual(query(language_destination(page)).get("corte"), [str(cut)])
    starts = {home + f"hallazgos/{row.pk}/": row.sequence for row in findings if row.sequence <= cut}
    allowed = {home, home + "biblioteca/", *starts}
    count = 0
    for link in elements(page, "a"):
        count += 1
        target = destination(path, href(link))
        check.assertIsNotNone(target, href(link))
        address, anchor = target
        route = urlsplit(address).path
        if address == "/" and anchor in ("", "investigaciones"):
            continue
        if address in ("/entrar/", edition):
            check.assertFalse(anchor, href(link))
            continue
        check.assertIn(route, allowed, href(link))
        if address == urlsplit(path).path and route != home:
            check.assertEqual((link.children, anchor), ([live], ""))
            continue
        values = query(address).get("corte", [])
        check.assertEqual(len(values), 1, href(link))
        limit = int(values[0])
        if any(link is item for item in controls):
            check.assertEqual((route, anchor), (home, "explorar"))
            selector = one(page, "select", name="corte")
            dates = [int(value) for item in elements(selector, "option") if (value := dict(item.attributes)["value"])]
            check.assertEqual(limit, dates[dates.index(cut) + 1])
            continue
        check.assertLessEqual(limit, cut, f"{path} → {href(link)}")
        if route in starts:
            check.assertGreaterEqual(limit, starts[route], href(link))
        if match := re.fullmatch(r"(?:publicacion|comentario|propuesta|antecedente|prediccion|prueba)-(\d+)", anchor):
            check.assertLessEqual(int(match[1]), limit, href(link))
        if anchor and address == path:
            one(page, id=anchor)
    return count


def check_revised_finding(project, revised):
    """El hallazgo se incorporó a la 1.1 después de su registro y de la revisión de P30."""
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.navegacion import public_cut

    home = f"/p/{project.pk}/"
    finding = revised["finding"]
    detail = home + f'hallazgos/{finding["id"]}/'
    edition = home + f'ediciones/{revised["edition"]}/'
    rows = timeline(project.pk)
    update = rows.get(event_id=project.root_id, kind="trial.revision", data__edition=revised["edition"])
    observations = list(rows.filter(kind="finding.observation", sequence__lt=update.sequence))
    cards = {home + f"hallazgos/{row.pk}/": row.sequence for row in observations}
    check.assertEqual(cards[detail], finding["sequence"])
    dates = public_cut(project, {})[1]
    earlier = [n for n in dates if finding["sequence"] <= n < update.sequence]
    check.assertIn(finding["sequence"], earlier)
    for lang in ("es", "en"):
        browser = client()
        browser.defaults["HTTP_ACCEPT_LANGUAGE"] = lang
        for cut in earlier:
            visible = [path for path, start in cards.items() if start <= cut]
            for path in [home + "biblioteca/", *visible]:
                url = path + f"?corte={cut}"
                response = browser.get(url)
                check.assertEqual((response.status_code, response.headers.get("Content-Language")), (200, lang), url)
                check_cut(parse_html(response.content.decode()), url, home, cut, lang, findings=observations)
        for path in cards:
            response = browser.get(path)
            check.assertEqual(response.status_code, 200, path)
            page = parse_html(response.content.decode())
            if path == detail:
                for code in ("P30", "P31"):
                    one(page, "a", href=edition + "#resultado-" + code)
            else:
                check.assertFalse(any(href(a).startswith(edition) for a in elements(page, "a")))


def check_campus(campus, lang, read, snapshot):
    prior, call, response, decision = campus
    help_home = f"/p/{call.project_id}/"
    receipt = f'/fuentes/{response.data["source_id"]}/'
    tracking = parse_html(read(receipt))
    check.assertIn("Información vigente" if lang == "es" else "Current information", one(tracking, id="estado"))
    original = one(tracking, id="original")
    label = "Reconocimiento público" if lang == "es" else "Public recognition"
    credit, = [box for box in elements(original, "div", **{"class": "source-field"}) if label in box]
    check.assertEqual(one(credit, "bdi").children, ["Luna"])
    check.assertIn("5 · ", one(tracking, "li", **{"aria-current": "step"}))
    check.assertFalse(any(elements(tracking, id="incorporaciones")))
    history = one(tracking, id="historial")
    for question in ("P23", "P31"):
        one(history, "a", href=help_home + f"?pregunta={question}&corte={decision.sequence}#ficha")
    for cut in (prior.sequence, call.sequence, response.sequence, decision.sequence):
        page = snapshot(help_home, cut, "?pregunta=P31")
        cards = list(elements(page, id="solicitud-H04"))
        check.assertEqual(len(cards), int(call.sequence <= cut < decision.sequence))
        if cards:
            check_impact(cards[0], lang, history=True)
        check.assertNotIn("E124", page)
        relations = one(one(page, id="ficha"), "dl", **{"class": "relations"})
        waiting = "Espera a" if lang == "es" else "Waiting for"
        granted = "Uso autorizado" if lang == "es" else "Use authorized"
        groups = [(one(row, "dt").children, [a.children for a in elements(row, "a")])
                  for row in elements(relations, "div")]
        if cut < decision.sequence:
            check.assertEqual(groups, [([waiting], [["P17"], ["P30"]])])
        else:
            check.assertEqual(groups, [(["H04 · " + granted], [["P17"]]), ([waiting], [["P30"]])])


def check_editorial(card, lang, origin, *, result, proposal):
    """La voz de Vega, la aclaración y la propuesta de raíz tienen ubicaciones distintas."""
    spanish = lang == "es"
    note = ("El calendario A ofrece cuatro franjas separadas de una hora. El B ofrece cuatro horas seguidas. "
            "Para reservar tres en B falta conocer el horario que acepta la persona solicitante." if spanish else
            "Schedule A offers four separate one-hour slots. Schedule B offers four consecutive hours. "
            "To book three hours in B, we still need to know which times the requester can accept.")
    original = "A no admite el bloque. En B cabe si el horario sirve."
    doubts = "Sin horarios declarados, la compatibilidad queda sin clasificar."
    heading = "Aclaración editorial · Resultado #49" if spanish else "Editorial note · Result #49"
    check.assertEqual(card.count(heading), int(result))
    check.assertEqual(card.count(note), int(result))
    check.assertEqual(card.count(original), int(result))
    check.assertEqual(len(list(elements(card, id="aclaracion-49"))), int(result))
    if result:
        plan = one(card, "article", id="prediccion-48")
        counts = one(card, id="recuentos-48")
        one(counts, "a", href="#prediccion-48")
        check.assertIn("falta contar los rechazos" if spanish else "we still need separate counts", counts)
        proof = one(plan, "article", id="prueba-49")
        aside = one(plan, "aside", id="aclaracion-49")
        check.assertEqual(plan.children[plan.children.index(proof) + 1], aside)
        check.assertEqual(one(proof, "strong").children, ["Vega"])
        check.assertEqual(href(one(proof, "a")), "#prediccion-48")
        check.assertIn(original, proof)
        check.assertIn(doubts, proof)
        check.assertNotIn(note, proof)
        if not spanish:
            check.assertIn("Schedule A has no slot long enough.", proof)
            check.assertIn("If no time window was specified, compatibility remains unknown.", proof)
            verbatim = one(proof, "details", **{"class": "original"})
            check.assertEqual(one(verbatim, "p", lang="und").children, [original])
            check.assertEqual(one(verbatim, "span", lang="und").children, [doubts])
        check.assertEqual(one(aside, id=dict(aside.attributes)["aria-labelledby"]).children, [heading])
        check.assertIn(note, aside)
        check.assertNotIn("Vega", aside)
        check.assertEqual(href(one(aside, "a")), origin)
    known = one(card, "section", **{"aria-labelledby": "que-sabemos"})
    proposals = one(card, "section", **{"aria-labelledby": "propuestas"})
    check.assertEqual(len(list(elements(card, "a", href="#propuesta-51"))), int(proposal))
    check.assertEqual(len(list(elements(card, id="propuesta-51"))), int(proposal))
    if proposal:
        label = "Propuesta #51" if spanish else "Proposal #51"
        check.assertEqual(one(known, "a", href="#propuesta-51").children, [label])
        detail = one(proposals, "article", id="propuesta-51")
        check.assertIn(label, detail)
        check.assertIn("Nueva pregunta raíz pendiente de activación administrativa" if spanish else
                       "New root question awaiting administrator activation", detail)


def check_calendar(finding, read, snapshot, browser, lang):
    from servidor.investigacion.acciones import timeline

    calendar = f"/p/{finding.project_id}/"
    detail = calendar + f"hallazgos/{finding.pk}/"
    agenda = f'/fuentes/{finding.data["source_id"]}/'
    uses = one(parse_html(read(agenda)), id="incorporaciones")
    check.assertEqual([href(link) for link in elements(uses, "a")], ["#original", detail])
    current = parse_html(read(detail))
    one(current, "a", href=agenda)
    rows = timeline(finding.project_id)
    origin = finding.data["payload"]["origin"]
    source = snapshot(calendar, origin, "?pregunta=P31")
    post = one(source, id=f"publicacion-{origin}")
    check.assertEqual(one(post, "a", **{"class": "speaker"}).children, ["Luna"])
    check.assertIn("A tiene cuatro franjas de una hora y B un intervalo de cuatro horas.", post)
    before = rows.get(kind="trial.result", event_id=finding.event_id).sequence
    check.assertEqual(browser.get(detail + f"?corte={before}").status_code, 404)
    last = rows.get(kind="finding.proposal").sequence
    check.assertEqual((origin, finding.sequence, rows.get(kind="finding.test").sequence, last), (43, 45, 49, 51))
    link = calendar + "?pregunta=P31&corte=43#publicacion-43"
    check_editorial(current, lang, link, result=True, proposal=True)
    moments = rows.filter(sequence__range=(before, last), kind__in=(
        "trial.result", "finding.observation", "finding.search", "dispute.hypothesis",
        "finding.prediction", "finding.test", "finding.proposal"))
    for cut in moments.values_list("sequence", flat=True):
        shelf = snapshot(calendar, cut, "biblioteca/", findings=[finding])
        project = snapshot(calendar, cut, "?pregunta=P31", findings=[finding])
        if cut >= finding.sequence:
            card = snapshot(calendar, cut, f"hallazgos/{finding.pk}/", findings=[finding])
            check.assertNotIn("E124", card)
            check_editorial(card, lang, link, result=cut >= 49, proposal=cut >= 51)
            url = detail + f"?corte={cut}"
            for section in (shelf, one(project, id="ficha"), one(project, id="canal")):
                summary = hallazgo_case.summary(section, url)
                hallazgo_case.check_badge(summary, lang, cut >= 49)
                credits = one(summary, "dl", **{"class": "credits"})
                check.assertEqual([s.children for s in elements(credits, "strong")], [["Ariel"], ["Luna"]])
                one(credits, "a", href=calendar + f"?pregunta=P31&corte={origin}#publicacion-{origin}")


def check_other_calendar(finding):
    """Otra P31 v1 tiene los mismos números y autores, pero el aporte 43 describe otro horario."""
    from pruebas import desacuerdo_case, replica_case
    from servidor.investigacion.acciones import timeline

    project, events = replica_case.exercise(admin=sample_admin())
    desacuerdo_case.publish(project, events)
    other = hallazgo_case.exercise(project, events, contribution="En B solo constan dos horas consecutivas.")
    records = timeline(project.pk, event_id=events["P31"])
    check.assertEqual(records.get(kind="channel.contribution").sequence, 43)
    check.assertEqual(records.get(kind="finding.test").sequence, 49)
    browser = client()
    check.assertEqual(browser.get(f"/p/{project.pk}/hallazgos/{finding.pk}/").status_code, 404)
    for lang in ("es", "en"):
        response = browser.get(other, HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(response.status_code, 200)
        card = parse_html(response.content.decode())
        one(card, "article", id="prueba-49")
        check.assertFalse(any(elements(card, "aside", id="aclaracion-49")))


def check_publication(comparison, finding, lang, read, snapshot, browser):
    from servidor.administracion.models import PublicSource
    from servidor.investigacion.acciones import timeline

    tariffs = comparison["project"]
    calendar = f"/p/{finding.project_id}/"
    home = f"/p/{tariffs.pk}/"
    edition = home + f'ediciones/{comparison["edition"]}/'
    article = comparison["article"]
    check_edition_credit(read, edition, read(edition), lang)
    # Dos P30 v1, el mismo pasaje y la misma firma de Vega. Solo una cita publicada.
    twin = PublicSource.objects.get(event__project_id=finding.project_id, event__question_id="P30")
    cited = PublicSource.objects.get(event__project_id=tariffs.pk, pk=article["source"])
    check.assertEqual((twin.citation, twin.passage), (cited.citation, cited.passage))
    for source, project in ((twin, calendar), (cited, home)):
        rows = timeline(source.event.project_id, event_id=source.event_id)
        objection = rows.get(kind="channel.objection", data__source_id=str(source.pk))
        check.assertEqual(objection.actor_id, "Vega")
        path = f"/fuentes/{source.pk}/"
        for suffix in ("", f"?mensaje={objection.sequence}"):
            page = parse_html(read(path + suffix))
            check.assertEqual(language_destination(page), path + suffix)
            back = one(page, "a", **{"class": "source-back"})
            anchor = f"publicacion-{objection.sequence}" if suffix else "ficha"
            check.assertEqual(href(back), project + "?pregunta=P30#" + anchor)
            if source == twin:
                check.assertFalse(any(elements(page, id="incorporaciones")))
                check.assertNotIn(edition, str(page))
            else:
                uses = one(page, id="incorporaciones")
                check.assertEqual([href(link) for link in elements(uses, "a")],
                                  ["#original", edition + "#evidencia-E124",
                                   edition + "#resultado-P30", edition + "#resultado-P31"])
    check.assertEqual(browser.get(home + f"hallazgos/{finding.pk}/").status_code, 404)
    check.assertEqual(browser.get(edition.replace(home, calendar)).status_code, 404)
    for credit in article["credits"]:
        check.assertEqual(browser.get(calendar + f'seguimiento/{credit["tracking"]}/').status_code, 404)
    records = timeline(tariffs.pk)
    cut = comparison["cited"]
    check.assertLess(records.get(kind="correction.edition").sequence, cut)
    phases = records.filter(event_id=tariffs.root_id, kind="trial.result", data__comparison__isnull=False)
    for n in (article["credits"][0]["number"], article["objection"], *(row.sequence for row in phases)):
        for code in ("P30", "P31"):
            page = snapshot(home, n, "?pregunta=" + code, edition=edition if n >= cut else None)
            check.assertEqual(len(list(elements(page, "a", href=edition))), int(n >= cut))
            check.assertEqual(any(elements(page, id=f'publicacion-{article["objection"]}')),
                              code == "P30" and n >= article["objection"])
            check.assertNotIn("Ariel", page)


def check_examples(campus, finding, comparison, lang):
    browser = client()
    browser.defaults["HTTP_ACCEPT_LANGUAGE"] = lang
    pages = links = 0

    def read(path):
        response = browser.get(path)
        check.assertEqual((response.status_code, response.headers.get("Content-Language")), (200, lang), path)
        return response.content.decode()

    def snapshot(home, cut, suffix, **options):
        nonlocal pages, links
        path = home + suffix + ("&" if "?" in suffix else "?") + f"corte={cut}"
        page = parse_html(read(path))
        links += check_cut(page, path, home, cut, lang, **options)
        pages += 1
        return page

    check_campus(campus, lang, read, snapshot)
    check_calendar(finding, read, snapshot, browser, lang)
    check_publication(comparison, finding, lang, read, snapshot, browser)
    print(f"{lang} · {pages} páginas históricas · {links} enlaces")


if __name__ == "__main__":
    from django.contrib.auth import get_user_model

    setup(Path(sys.argv[1]))
    cases = examples()
    check_other_calendar(cases[1])
    for language in ("es", "en"):
        check_examples(*cases, language)
    check.assertFalse(get_user_model().objects.exists())
    print("T042 y T044 · H04, calendario y tarifas · 2 idiomas · 0 cuentas")
