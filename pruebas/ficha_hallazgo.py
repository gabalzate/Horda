"""T041 y T042. Lectura de la ficha de un hallazgo y sus predicciones."""

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.test.html import parse_html

from pruebas.idioma_case import elements, language_destination, switch_language
from pruebas.portal_case import check, client, submit
from pruebas.replica_case import join
from pruebas.round_case import sample_admin


def check_calendar():
    """En el ejemplo cada franja empieza en una hora entera y dura una hora."""
    def blocks(hours, accepted=range(24)):
        longest = run = 0
        for hour in accepted:
            run = run + 1 if hour in hours else 0
            longest = max(longest, run)
        return len(hours), longest

    check.assertEqual(blocks({8, 10, 12, 15}), (4, 1))
    check.assertEqual(blocks({9, 10, 11, 12}), (4, 4))
    check.assertEqual(blocks({9, 10, 11, 12}, range(11, 17)), (4, 2))
    check.assertEqual(blocks({8, 9, 10, 15}), (4, 3))


def check_instant(instant, row):
    check.assertEqual(dict(instant.attributes)["datetime"], row.occurred_at.isoformat())
    check.assertIn(row.occurred_at.strftime("%H:%M:%S UTC"), instant)


def current_library(read, library, lang):
    """La consulta se fecha una sola vez, incluso antes de la primera observación."""
    start = datetime.now(UTC)
    page = parse_html(read(library, lang=lang))
    end = datetime.now(UTC)
    line, = elements(page, id="consulta")
    check.assertEqual(page.count("Información vigente" if lang == "es" else "Current information"), 1)
    check.assertIn("Información vigente" if lang == "es" else "Current information", line)
    check.assertIn("Fecha de consulta" if lang == "es" else "Date viewed", line)
    instant, = elements(line, "time")
    moment = datetime.fromisoformat(dict(instant.attributes)["datetime"])
    check.assertLessEqual(start, moment)
    check.assertLessEqual(moment, end)
    check.assertIn(moment.strftime("%H:%M:%S UTC"), instant)
    check.assertIn(str(moment.year), instant)
    check.assertFalse(any(elements(page, "time", **{"class": "cut-date"})))
    main, = elements(page, "main")
    check.assertFalse(any(node.name in ("form", "input", "select") for node in elements(main)))
    check.assertNotIn("/gestion/ontologia/", str(main))
    return page


def check_badge(block, lang, expected):
    """La etiqueta sigue al título de la tarjeta y queda fuera del texto registrado."""
    label = ("Resultado exploratorio · Sin revisión independiente concluida" if lang == "es"
             else "Exploratory result · No completed independent review")
    heading, = (node for node in elements(block) if node.name in ("h2", "h3"))
    check.assertEqual(block.count(label), int(expected))
    if expected:
        sibling = block.children[block.children.index(heading) + 1]
        check.assertEqual((sibling.name, sibling.children), ("p", [label]))
        check.assertEqual(set(dict(sibling.attributes)["class"].split()), {"tag", "trial", "finding-badge"})


def check_activity(block, lang, verdict):
    state, = elements(block, "dl", **{"class": "state"})
    review, = elements(block, "dl", **{"class": "finding-review inline"})
    check.assertIn(state, block.children)
    check.assertIn(review, block.children)
    check.assertIn("Actividad registrada" if lang == "es" else "Recorded activity", state)
    check.assertNotIn("Estado científico" if lang == "es" else "Scientific status", block)
    check.assertNotIn(verdict, state)
    check.assertIn("Revisión independiente" if lang == "es" else "Independent review", review)
    decision, = elements(review, "dd")
    check.assertEqual(decision.children, [verdict])
    return state, review


def summary(place, target):
    """Una tarjeta por ubicación. En el proyecto hay una en el canal y otra en el resultado."""
    block, = (a for a in elements(place, "article")
              if "finding-summary" in dict(a.attributes).get("class", "").split()
              and any(elements(a, "a", href=target)))
    return block


def article(document, kind, row):
    block, = elements(document, "article", id=f"{kind}-{row.sequence}")
    # La firma propia precede a las pruebas que pudieran estar anidadas.
    author = next(elements(block, "strong"))
    check.assertEqual(author.children, [row.data["author"]["alias"]])
    times = elements(block, "time")
    if kind == "antecedente":
        declared = next(times)
        check.assertEqual(dict(declared.attributes)["datetime"], row.data["payload"]["when"])
        check.assertTrue(declared.children)
    check_instant(next(times), row)
    return block


def check_counts(page, lang, prediction=None):
    """El aviso de la semana observada identifica una sola predicción, también al cambiar de idioma."""
    label, week, text, causes = (
        ("Predicción", "Semana 1", "falta contar los rechazos", "por horas dispersas y por horas insuficientes")
        if lang == "es" else
        ("Prediction", "Week 1", "we still need separate counts",
         "because free hours were split up or because there were too few")
    )
    check.assertEqual(page.count(text), int(prediction is not None))
    references = []
    for block in elements(page, "article"):
        attrs = dict(block.attributes)
        for reference in attrs.get("aria-describedby", "").split():
            if reference.startswith("recuentos-"):
                references.append((attrs["id"], reference))
    if prediction is None:
        check.assertEqual(references, [])
        return
    missing, = elements(page, "section", **{"aria-labelledby": "que-falta"})
    note, = elements(missing, id=f"recuentos-{prediction.sequence}")
    explanation, = elements(note, "p")
    check.assertIn(text, explanation)
    check.assertIn(causes, explanation)
    link, = elements(note, "a")
    check.assertEqual(dict(link.attributes)["href"], f"#prediccion-{prediction.sequence}")
    check.assertEqual(link.children, [f"{label} #{prediction.sequence} · {week}"])
    check.assertEqual(references, [(f"prediccion-{prediction.sequence}", dict(note.attributes)["id"])])


def prediction_links(page, plans):
    """Cada enlace pendiente identifica un único artículo del periodo indicado."""
    missing, = elements(page, "section", **{"aria-labelledby": "que-falta"})
    links = list(elements(missing, "a"))
    check.assertEqual([dict(a.attributes)["href"] for a in links],
                      [f"#prediccion-{p.sequence}" for p in plans])
    for link, plan in zip(links, plans, strict=True):
        target, = elements(page, id=f"prediccion-{plan.sequence}")
        check.assertEqual(target.name, "article")
        period, = elements(target, "data", value=plan.data["payload"]["period"])
        check.assertIn(f"#{plan.sequence} · {period.children[0]}", link)
    return links


def check_prediction_period(url, send, params, report, before, exploratory, plan):
    """Volver al corte anterior y al de junio cuando su resultado ya está publicado."""
    from django.db import transaction

    with transaction.atomic():
        prediction = "En junio habrá más rechazos por horas dispersas."
        outcome = "En junio hubo cinco rechazos por horas dispersas."
        monthly = send("prediction", "plan-junio", dict(params, period="junio", prediction=prediction))
        later = send("test", "resultado-junio", dict(report, plan=monthly.sequence, outcome=outcome))
        current = parse_html(client().get(url).content.decode())
        check.assertIn(outcome, article(article(current, "prediccion", monthly), "prueba", later))
        prediction_links(current, [exploratory, plan])

        for cut, visible in ((before, [exploratory, plan]), (monthly, [exploratory, plan, monthly])):
            address = f"{url}?corte={cut.sequence}"
            browser = client()
            page = parse_html(browser.get(address).content.decode())
            for lang, other in (("es", "en"), ("en", "es"), ("es", None)):
                check.assertEqual(language_destination(page), address)
                check_counts(page, lang, exploratory)
                links = prediction_links(page, visible)
                check.assertNotIn(f"prueba-{later.sequence}", str(page))
                check.assertNotIn(outcome, page)
                if cut == before:
                    check.assertNotIn(f"prediccion-{monthly.sequence}", str(page))
                    check.assertNotIn(prediction, page)
                    check.assertFalse(any(elements(page, "data", value="junio")))
                    link = links[0]  # La predicción con recuentos pendientes sigue disponible.
                else:
                    link = links[-1]
                    label, month, pending = (("Predicción", "junio", "Prueba pendiente") if lang == "es"
                                             else ("Prediction", "June", "Test pending"))
                    check.assertIn(f"{label} #{monthly.sequence} · {month} · {pending}", link)
                    block = article(page, "prediccion", monthly)
                    check.assertIn(prediction, block)
                    check.assertIn(pending, block)
                    check.assertFalse(any(elements(block, "article")))
                if other:
                    fragment = urlsplit(dict(link.attributes)["href"]).fragment
                    page = parse_html(switch_language(browser, page, other, fragment=fragment))
        transaction.set_rollback(True)


def check_pending_tests(read, library, url, exploratory, cut, waiting):
    """Contrastar los planes sin prueba con la biblioteca tras la prueba reservada de la semana 2."""
    suffix = f"?corte={cut.sequence}"
    for lang, reserved, pending, single, several in (
        ("es", "Prueba del periodo reservado", "Prueba pendiente", "1 prueba pendiente", "2 pruebas pendientes"),
        ("en", "Test on data from the reserved period", "Test pending", "1 pending test", "2 pending tests"),
    ):
        page = parse_html(read(url + suffix, lang=lang))
        check_counts(page, lang, exploratory)
        stage, = elements(page, "div", **{"class": "finding-stage inline"})
        check.assertIn(reserved, stage)
        prediction_links(page, [exploratory, *waiting])
        for plan in waiting:
            check.assertIn(pending, article(page, "prediccion", plan))
        shelf = parse_html(read(library + suffix, lang=lang))
        state, = elements(summary(shelf, url + suffix), "dl", **{"class": "state"})
        check.assertIn(single if len(waiting) == 1 else several, state)


def check_links(read, question, library, url, first, entry, source, result):
    """La biblioteca y las dos entradas de P31 llevan a la misma ficha y al aporte de Luna."""
    origin = f"{question}&corte={entry['sequence']}#publicacion-{entry['sequence']}"
    expected, observed = first.data["payload"]["expected"], first.data["payload"]["observed"]
    check.assertIn("El calendario A tenía cuatro horas libres en bloques separados de una hora", observed)
    check.assertIn("no se pudo reservar un turno de tres horas seguidas", observed)
    for lang, title, before, after, empty in (
        ("es", "¿Cómo influye el calendario en la elección?", "Se esperaba", "Se observó",
         "Todavía no hay hallazgos públicos en esta fecha."),
        ("en", "How does the schedule affect the choice?", "Expected", "Observed",
         "No findings were public at this date."),
    ):
        original, = elements(parse_html(read(origin, lang=lang)), id=f"publicacion-{entry['sequence']}")
        check.assertIn(entry["body"], original)
        speaker, = elements(original, "a", **{"class": "speaker"})
        check.assertIn(entry["author"]["alias"], speaker)
        published, = elements(original, "time")
        check.assertEqual(dict(published.attributes)["datetime"], entry["received_at"])
        earlier = parse_html(read(library + f"?corte={result.sequence}", lang=lang))
        check.assertIn(empty, earlier)
        check.assertFalse(any(elements(earlier, id="consulta")))
        check.assertNotIn(url, str(earlier))
        check.assertNotIn("Ariel", earlier)
        check.assertFalse(any(elements(earlier, "dl", **{"class": "state"})))
        cut, = elements(earlier, "time", **{"class": "cut-date"})
        check_instant(cut, result)
        project = parse_html(read(question, lang=lang))
        filters = "&vista=mapa&buscar=P31&historial=todo"
        filtered = parse_html(read(question + filters + "&panel=privado", lang=lang))
        channel, = elements(filtered, id="canal")
        links = [urlsplit(dict(a.attributes)["href"]) for a in elements(summary(channel, url), "a")]
        for point, fragment in ((first.sequence, "ficha"), (entry["sequence"], f"publicacion-{entry['sequence']}")):
            target, = (a for a in links if a.fragment == fragment)
            check.assertEqual(parse_qs(target.query), dict(pregunta=["P31"], corte=[str(point)], vista=["mapa"],
                                                          buscar=["P31"], historial=["todo"]))
            check.assertTrue(any(elements(parse_html(read(target.geturl(), lang=lang)), id=fragment)))
        shelf = current_library(read, library, lang)
        block = summary(shelf, url)
        check_badge(block, lang, True)
        check.assertIn("El dictamen independiente se muestra aparte." if lang == "es" else
                       "The independent assessment is shown separately.", shelf)
        check.assertCountEqual([dict(link.attributes)["href"] for link in elements(block, "a")],
                               [f"{question}&corte={first.sequence}#ficha", url + "#observacion", origin, url])
        card = parse_html(read(url, lang=lang))
        for page in (shelf, card):
            check.assertIn("Información vigente" if lang == "es" else "Current information", page)
            check.assertFalse(any(elements(page, "time", **{"class": "cut-date"})))
        for section in ("canal", "ficha"):
            place, = elements(project, id=section)
            check.assertEqual(len(list(elements(place, "a", href=url))), 1)
        check.assertTrue(any(elements(shelf, "a", href=url)))
        check.assertTrue(any(elements(card, "a", href=f"/fuentes/{source.pk}/")))
        contrast, = elements(card, "dl", **{"class": "contrast"})
        check.assertEqual([dt.children[0] for dt in elements(contrast, "dt")], [before, after])
        initial, = elements(card, "section", **{"aria-labelledby": "observacion"})
        check.assertIn("Hallazgo registrado por" if lang == "es" else "Finding recorded by", initial)
        check.assertIn("Aporte original de" if lang == "es" else "Original contribution by", initial)
        check.assertEqual([s.children for s in elements(initial, "strong")], [["Ariel"], ["Luna"]])
        registered, = elements(initial, "time")
        check_instant(registered, first)
        originals = list(elements(initial, "details", **{"class": "original"}))
        check.assertEqual(len(originals), int(lang == "en"))
        if originals:
            original_text, = originals
            for text in (expected, observed):
                check.assertIn(text, original_text)
        for page in (card, shelf):
            check.assertTrue(any(elements(page, "a", href=origin)))
            check.assertTrue(any(elements(page, "a", href=f"{question}&corte={first.sequence}#ficha")))
            for text in (title, "P31 v1", before, after,
                         expected if lang == "es" else "With four hours free, it should be possible to book "
                                                      "three consecutive hours.",
                         observed if lang == "es" else "Schedule A had four free hours in separate one-hour slots. "
                                                      "That made it impossible to book three consecutive hours."):
                check.assertIn(text, page)


def check_clarification_tracking(first, publisher, receipt, observer, other_event):
    """La autora del aporte inicial puede aclarar una observación de otra persona."""
    from uuid import uuid4
    from django.db import transaction
    from servidor.administracion.fuentes import submit_source
    from servidor.conocimiento import hallazgos
    from servidor.conocimiento.contribuciones import credit, _verified_credits

    key = first.project_id
    with transaction.atomic():
        source = submit_source(project_id=key, event_id=other_event, contribution_id=uuid4(),
                               citation="Glosario de la otra sala", issuer="Sede B",
                               credit_mode="named", public_credit="Sol")
        text = "Libre significa sin reserva."
        note = hallazgos.record(key, first.event_id, session=publisher, request_id="nota-del-aporte",
                                action="clarification", finding_id=first.pk,
                                payload=dict(text=text, source_id=source.pk))

        def tracked(entry, cut):
            items = hallazgos.library(key, tracking=entry["tracking_id"], until=cut)
            item, = [row for row in items if row["id"] == first.pk]
            check.assertEqual((item["author"]["alias"], item["publisher"]["alias"]), ("Ariel", "Luna"))
            check.assertEqual(item["author"], first.data["author"])
            check.assertEqual(item["publisher"], first.data["publisher"])
            return item["clarifications"]

        check.assertEqual(tracked(receipt, note.sequence - 1), [])
        check.assertEqual(tracked(observer, note.sequence), [])
        expected = dict(sequence=note.sequence, date=note.occurred_at, original=first.sequence,
                        author=dict(alias="Luna"), tracking_id=receipt["tracking_id"],
                        source_question="P30", source_version=source.event.version, source_id=str(source.pk),
                        source_issuer="Sede B", source_credit="Sol", citation=source.citation, text=text)
        check.assertEqual(tracked(receipt, note.sequence), [expected])
        check.assertEqual(hallazgos.card(key, first.pk)["clarifications"], [expected])
        check.assertFalse(any("clarifications" in item for item in hallazgos.library(key)))
        actual = credit(dict(observer, sequence=first.sequence), "observation")
        forged = credit(dict(receipt, sequence=note.sequence), "observation")
        check.assertEqual(_verified_credits(key, [forged, actual], note.sequence), [actual])
        # En la edición 1.1 falta el enlace, pero solo la observación recibe crédito.
        unlinked = [{k: v for k, v in item.items() if k != "tracking"} for item in (forged, actual)]
        check.assertEqual(_verified_credits(key, unlinked, note.sequence, revision=True), [actual])
        transaction.set_rollback(True)


def check_snapshot(library, url, exploratory, trial, plan):
    """El formulario de idioma conserva el corte incluso cuando ya hay pruebas posteriores."""
    suffix = f"?corte={plan.sequence}"
    for path in (library, url):
        browser = client()
        for lang, other in (("es", "en"), ("en", "es"), ("es", None)):
            response = browser.get(path + suffix)
            check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, lang))
            page = parse_html(response.content.decode())
            check.assertEqual(language_destination(page), path + suffix)
            cut, = elements(page, "time", **{"class": "cut-date"})
            check_instant(cut, plan)
            check.assertFalse(any(elements(page, id="consulta")))
            present, = elements(page, "a", href=path)
            check.assertEqual(present.children, ["Ver información vigente" if lang == "es"
                                                 else "View current information"])
            check.assertIn("P31 v1", page)
            check.assertNotIn("/fuentes/", str(page))
            if path == library:
                check.assertTrue(any(elements(page, "a", href=url + suffix)))
            else:
                check.assertTrue(any(elements(page, "a", href=library + suffix)))
                check_counts(page, lang, exploratory)
                first = article(page, "prediccion", exploratory)
                second = article(page, "prediccion", plan)
                missing, = elements(page, "section", **{"aria-labelledby": "que-falta"})
                label = "Predicción" if lang == "es" else "Prediction"
                pending = "Prueba pendiente" if lang == "es" else "Test pending"
                for i, (block, row) in enumerate(((first, exploratory), (second, plan)), 1):
                    hypothesis = row.data["payload"]["hypothesis"]
                    link = f"/p/{row.project_id}/?pregunta=P31&corte={hypothesis}#publicacion-{hypothesis}"
                    check.assertTrue(any(elements(block, "a", href=link)))
                    check.assertIn("Planificación de turnos" if lang == "es" else "Shift scheduling", block)
                    period, = elements(block, "data", value=row.data["payload"]["period"])
                    week = f"Semana {i}" if lang == "es" else f"Week {i}"
                    check.assertIn(week, period)
                    prediction_link, = elements(missing, "a", href="#" + dict(block.attributes)["id"])
                    status = f" · {pending}" if row == plan else ""
                    check.assertEqual(prediction_link.children, [f"{label} #{row.sequence} · {week}{status}"])
                check.assertIn("Exploración" if lang == "es" else "Exploration", first)
                check.assertIn("Periodo reservado" if lang == "es" else "Period set aside", second)
                check.assertIn(pending, second)
                outcome = article(first, "prueba", trial)
                check.assertTrue(any(elements(outcome, "a", href=f"#prediccion-{exploratory.sequence}")))
                check.assertFalse(any(elements(second, "article")))
                check.assertNotIn('id="propuesta-', str(page))
            if other:
                switched = submit(browser, "/idioma/", dict(language=other, next=language_destination(page)))
                check.assertEqual((switched.status_code, switched.url), (302, path + suffix))


def check_editor_scope(read, first, evidence):
    """Una misma sesión puede publicar en P31 y tener una medida vigente en P30."""
    from servidor.administracion import moderacion
    from servidor.agentes import canales
    from servidor.conocimiento import hallazgos
    from servidor.investigacion.acciones import timeline

    key, event = first.project_id, evidence.event_id
    session, original_entry = join(key, first.event_id, "Faro")
    same, other_entry = join(key, event, "Faro", credit_name="Cielo")
    check.assertEqual(same, session)
    message = canales.post(key, event, session=session, request_id="pregunta", kind="message",
                           body="¿Cuándo termina el turno?")
    contribution = canales.post(key, event, session=session, request_id="aporte", kind="contribution",
                                message_sequence=message["sequence"], source_id=evidence.pk,
                                body="La tabla usa la hora de salida.")
    second = hallazgos.record(key, event, session=session, request_id="turno", action="observation",
                              payload=dict(origin=contribution["sequence"], period="junio",
                                           expected="La tabla muestra el inicio.", observed="Indica el final."))

    def propose(version, original):
        return hallazgos.record(key, version, session=session, request_id="aclarar", action="clarification",
                                finding_id=original.pk, payload=dict(text="El horario es local.", source_id=evidence.pk))

    # El permiso y la evidencia del proyecto no permiten citar otra versión como original.
    with check.assertRaises(ValueError):
        propose(event, first)
    incident = moderacion.report(key, event, target=message["sequence"], serious=True,
                                 reason="Interferencia en el debate", evidence="Aviso ficticio")
    measure = moderacion.measure(key, incident.sequence, user=sample_admin(), reason="Revisar la intervención",
                                 evidence="Acta de ensayo", impact="Interrupción", recurrence="Primera vez",
                                 review_at=datetime.now(UTC) + timedelta(days=1))
    before = hallazgos.card(key, second.pk)
    with check.assertRaises(PermissionDenied):
        propose(event, second)
    check.assertEqual(timeline(key).last(), measure)
    check.assertEqual(hallazgos.card(key, second.pk), before)
    allowed = propose(first.event_id, first)
    check.assertEqual(allowed.data["join_sequence"], original_entry["sequence"])
    check.assertEqual(allowed.data["author"], {"alias": "Faro"})
    moderacion.revisit(key, incident.sequence, expected_sequence=measure.sequence, user=sample_admin(),
                       reason="Se levanta la medida", evidence="Acta de revisión")
    accepted = propose(event, second)
    note, = hallazgos.card(key, second.pk)["clarifications"]
    check.assertEqual((note["original"], note["tracking_id"]), (second.sequence, other_entry["tracking_id"]))
    check.assertEqual(note["author"], {"alias": "Faro", "credit_name": "Cielo"})
    path = f"/p/{key}/hallazgos/{second.pk}/"
    for lang, credit in (("es", "Agradecimientos a"), ("en", "Thanks to")):
        block = article(parse_html(read(path, lang=lang)), "aclaracion", accepted)
        check.assertIn(f"{credit} Cielo", block)
        check.assertIn(note["text"], block)
        check.assertTrue(any(elements(block, "a", href=f"/fuentes/{evidence.pk}/")))
    browser = client()
    snapshot = path + f"?corte={accepted.sequence}"
    page = parse_html(browser.get(snapshot, HTTP_ACCEPT_LANGUAGE="es").content.decode())
    for lang in ("en", "es"):
        page = parse_html(switch_language(browser, page, lang, fragment=f"aclaracion-{accepted.sequence}"))
        check.assertEqual(language_destination(page), snapshot)
        block = article(page, "aclaracion", accepted)
        check.assertIn(note["text"], block)
        check.assertIn(evidence.citation, block)
        check.assertTrue(any(elements(block, "a", href="#observacion")))


def check_editorial_view(old, page, lang, original, proposal, evidence):
    """La propuesta se lee junto al original, fuera del dictamen y de las pruebas."""
    from pruebas.paginacion_case import one

    def section(doc, name):
        return one(doc, "section", **{"aria-labelledby": name})

    for anchor in ("observacion", "etapa", "revision"):
        check.assertEqual(one(page, id=anchor), one(old, id=anchor))
    for name in ("que-sabemos", "que-falta", "predicciones", "propuestas"):
        check.assertEqual(section(page, name), section(old, name))
    initial = section(page, "observacion")
    notes = section(page, "aclaraciones")
    finding = one(page, "div", **{"class": "findings stack wrap"})
    check.assertEqual(finding.children[finding.children.index(initial) + 1], notes)
    contrast = one(initial, "dl", **{"class": "contrast"})
    check.assertEqual(contrast, one(section(old, "observacion"), "dl", **{"class": "contrast"}))
    if lang == "en":
        verbatim = one(initial, "details", **{"class": "original"})
        check.assertIn("open", dict(verbatim.attributes))
    else:
        verbatim = contrast
    check.assertEqual([field.children for field in elements(verbatim, "dd")],
                      [[original.data["payload"][key]] for key in ("expected", "observed")])

    spanish = lang == "es"
    title = "Propuesta · Aclaración editorial" if spanish else "Proposal · Editorial note"
    scope = ("Estas propuestas conservan el original y no cambian el dictamen científico." if spanish else
             "These proposals preserve the original text and do not change the scientific assessment.")
    block = article(notes, "aclaracion", proposal)
    attrs = dict(block.attributes)
    check.assertEqual(one(block, "h3", id=attrs["aria-labelledby"]).children, [f"{title} #{proposal.sequence}"])
    check.assertEqual(one(notes, id=attrs["aria-describedby"]).children, [scope])
    check.assertEqual(one(block, "p", lang="und").children, [proposal.data["payload"]["text"]])
    check.assertFalse(any(elements(block, "sin")))
    check.assertEqual([dt.children for dt in elements(block, "dt")],
                      [["Evidencia"], ["Procedencia"]] if spanish else [["Evidence"], ["Provenance"]])
    citation, origin, credit = elements(block, "dd")
    check.assertIn(evidence.citation, citation)
    check.assertIn(f"{evidence.event.question_id} v{evidence.event.version}", origin)
    if evidence.issuer:
        check.assertIn(evidence.issuer, origin)
    source = evidence.public_credit or ("Aporte anónimo" if spanish else "Anonymous contribution")
    check.assertIn(source, credit)
    link = one(block, "a", href="#observacion")
    reference = f"#{original.sequence} · {original.event.question_id} v{original.event.version}"
    check.assertIn(reference, link)
    # Los valores de estas muestras son distintos. Detectar mezclas incluso sin agradecimiento.
    for field, excluded in ((citation, (source, reference)), (origin, (source, reference, evidence.citation)),
                            (credit, (reference, evidence.citation, original.data["publisher"]["alias"],
                                      proposal.data["author"]["alias"])), (link, (source, evidence.citation))):
        for value in excluded:
            check.assertNotIn(value, field)
    label = "Agradecimientos a" if spanish else "Thanks to"
    if name := proposal.data["author"].get("credit_name"):
        check.assertIn(f"{label} {name}", block)
        check.assertNotIn(f"{label} {source}", block)
        check.assertNotIn(name, credit)
    else:
        check.assertNotIn(label, block)
    return block


def check_clarification_history(path, note, receipt, extra, tracking):
    """Tras publicar ambas firmas, cambiar de idioma en la ficha y en el corte de la primera."""
    pair = ((note, receipt), (extra, tracking))
    for suffix, visible, focus in ((f"?corte={note.sequence}", pair[:1], note), ("", pair, extra)):
        browser = client()
        page = parse_html(browser.get(path + suffix).content.decode())
        for lang, label in (("es", "Agradecimientos a"), ("en", "Thanks to")):
            if lang == "en":
                fragment = f"aclaracion-{focus.sequence}"
                page = parse_html(switch_language(browser, page, lang, fragment=fragment))
            check.assertIn(("lang", lang), page.attributes)
            check.assertEqual(language_destination(page), path + suffix)
            section, = elements(page, "section", **{"aria-labelledby": "aclaraciones"})
            check.assertEqual([dict(a.attributes)["id"] for a in elements(section, "article")],
                              [f"aclaracion-{row.sequence}" for row, _ in visible])
            for row, signer in visible:
                block = article(section, "aclaracion", row)
                body, = elements(block, "p", lang="und")
                check.assertEqual(body.children, [row.data["payload"]["text"]])
                source_path = f'/fuentes/{row.data["payload"]["source_id"]}/'
                if suffix:
                    check.assertIn(row.data["citation"], block)
                    check.assertFalse(any(elements(block, "a", href=source_path)))
                else:
                    evidence, = elements(block, "a", href=source_path)
                    check.assertEqual(evidence.children, [row.data["citation"]])
                link, = elements(block, "a", href=signer["tracking_url"] + f"?corte={row.sequence}")
                check.assertIn(signer["author"]["alias"], link)
                if credit := signer["author"].get("credit_name"):
                    check.assertIn(f"{label} {credit}", block)
                else:
                    check.assertNotIn(label, block)
            if suffix:
                for hidden in (extra.data["payload"]["text"], extra.data["citation"], tracking["tracking_id"],
                               tracking["author"]["alias"], tracking["author"]["credit_name"]):
                    check.assertNotIn(hidden, str(page))
            for hidden in (note.data["request_id"], "Versión alterada"):
                check.assertNotIn(hidden, str(page))


def check_clarification_places(read, home, path, previous_cut, proposal, lang):
    """Las tres tarjetas conservan la actividad y apuntan a la ficha en su propio corte."""
    verdict = "Sin dictamen independiente" if lang == "es" else "No independent assessment"
    states = []
    for cut in (previous_cut, proposal.sequence):
        target = f"{path}?corte={cut}"
        shelf = parse_html(read(f"{home}biblioteca/?corte={cut}", lang=lang))
        project = parse_html(read(f"{home}?pregunta=P31&corte={cut}", lang=lang))
        channel, = elements(project, id="canal")
        result, = elements(project, id="ficha")
        states.append([check_activity(summary(place, target), lang, verdict)
                       for place in (shelf, channel, result)])
        page = parse_html(read(target, lang=lang))
        if cut < proposal.sequence:
            check.assertFalse(any(elements(page, id="aclaraciones")))
            old = page
    check.assertEqual(states[0], states[1])
    return old, page


def check_clarifications(read, project, first, second, editor, receipt, source, other_event):
    """Dos observaciones de la misma pregunta conservan historiales independientes."""
    from dataclasses import replace
    from django.db import transaction
    from servidor.administracion.fuentes import source_tracking, submit_source
    from servidor.administracion.proyectos import activate
    from servidor.agentes import canales
    from servidor.conocimiento import hallazgos
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.navegacion import public_questions

    key, event = first.project_id, first.event_id
    home = f"/p/{key}/"
    rows = timeline(key)
    paths = [home + f"hallazgos/{row.pk}/" for row in (first, second)]
    payload = dict(text="En A, «libre» significa <sin reserva> & disponible.", source_id=source.pk)

    def propose(**changes):
        data = dict(session=editor, request_id="nota-privada", action="clarification",
                    finding_id=first.pk, payload=payload)
        return hallazgos.record(key, event, **dict(data, **changes))

    def assessment(cut):
        _, nodes, _ = public_questions(project, cut=cut)
        question = nodes[first.event.question_id]
        return {name: question[name] for name in ("state", "result", "validated_uses")}

    with transaction.atomic():
        other = activate(user=sample_admin(), question="¿Cuánto mide la sala?")
        foreign = submit_source(project_id=other.pk, event_id=other.root_id, contribution_id=uuid4(),
                                citation=source.citation)
        local = submit_source(project_id=key, event_id=other_event, contribution_id=uuid4(),
                              citation="Glosario de la sala B · apartado 3", issuer="Archivo de la sede B",
                              credit_mode="named", public_credit="Sol")
        peer, tracking = join(key, event, "Nieve", credit_name="Brisa")
        before = list(rows.values())
        prior = rows.last().sequence
        additions = rows.filter(sequence__gt=prior)
        for invalid in (None, replace(editor, session_id="sin-entrada"), replace(editor, agent_id="Nieve"),
                        replace(editor, questions=frozenset({"P30"}))):
            with check.assertRaises(PermissionDenied):
                propose(session=invalid)
        for invalid in (dict(source_id=foreign.pk), dict(source_id=uuid4()), dict(source_id=""), dict(source_id=True),
                        dict(text=" "), dict(text="x" * 2001), dict(author="Otra"), dict(citation="Inventada")):
            with check.assertRaises(ValueError):
                propose(payload=payload | invalid)
        for invalid in (None, uuid4(), rows.filter(kind="finding.prediction").first().pk):
            with check.assertRaises(ValueError):
                propose(finding_id=invalid)
        with check.assertRaises(ValueError):
            propose(payload={"text": "Sin referencia"})
        check.assertEqual(list(rows.values()), before)
        cards = [hallazgos.card(key, item.pk) for item in (first, second)]
        check.assertEqual({p["stage"] for p in cards[0]["predictions"]}, {"exploratory", "reserved", "pending"})
        verdict = assessment(second.sequence)
        check.assertEqual(verdict["result"]["validation"], "Sin dictamen independiente")
        for evidence in (source, local):
            check.assertEqual(source_tracking(evidence)["validations"], [])
        shelf = hallazgos.library(key)
        note = propose()
        check.assertEqual(note.actor_id, editor.agent_id)
        original_note, = additions.values()
        check.assertEqual(note, propose())
        check.assertEqual(note, propose(payload=dict(payload, source_id=str(source.pk))))
        for changes in (dict(payload=dict(payload, text="Versión alterada")), dict(finding_id=second.pk),
                        dict(payload=dict(payload, source_id=local.pk))):
            with check.assertRaises(ValueError):
                propose(**changes)
        with check.assertRaises(ValueError):
            canales.post(key, event, session=editor, request_id="nota-privada", kind="message", body="Reutilizada")
        check.assertEqual(list(additions.values()), [original_note])
        another = propose(session=peer, request_id="otra-ficha", finding_id=second.pk,
                          payload=dict(source_id=str(local.pk), text="La semana corresponde a la sede B."))
        check.assertEqual(list(additions), [note, another])
        check.assertEqual(list(rows.filter(sequence__lte=prior).values()), before)
        check.assertEqual(hallazgos.library(key), shelf)
        for original, proposal, signer, evidence, previous, path in zip(
                (first, second), (note, another), (receipt, tracking), (source, local), cards, paths, strict=True):
            check.assertEqual(assessment(proposal.sequence), verdict)
            check.assertEqual(source_tracking(evidence)["validations"], [])
            current = hallazgos.card(key, original.pk)
            item, = current["clarifications"]
            check.assertEqual(dict(current, clarifications=[]), previous)
            check.assertEqual((item["original"], item["tracking_id"], item["source_id"], item["citation"]),
                              (original.sequence, signer["tracking_id"], str(evidence.pk), evidence.citation))
            check.assertEqual((item["source_question"], item["source_version"]),
                              (evidence.event.question_id, evidence.event.version))
            earlier = hallazgos.card(key, original.pk, until=proposal.sequence - 1)
            check.assertEqual(earlier, previous)
            suffix = f"?corte={proposal.sequence}"
            reader = client()
            at = parse_html(reader.get(path + suffix, HTTP_ACCEPT_LANGUAGE="es").content.decode())
            for lang, heading in (("en", "Proposed editorial clarifications"),
                                  ("es", "Propuestas de aclaración editorial")):
                # La entrada al canal justo antes de la nota no es un corte público.
                previous_cut = second.sequence if proposal == note else note.sequence
                if proposal == note:
                    read(path + f"?corte={proposal.sequence - 1}", status=404, lang=lang)
                old, linked_page = check_clarification_places(read, home, path, previous_cut, proposal, lang)
                page = parse_html(read(path, lang=lang))
                block = check_editorial_view(old, page, lang, original, proposal, evidence)
                section, = elements(page, "section", **{"aria-labelledby": "aclaraciones"})
                check.assertIn(heading, section)
                check.assertEqual(len(list(elements(section, "article"))), 1)
                check.assertIn(signer["author"]["alias"], block)
                if "credit_name" in signer["author"]:
                    check.assertIn(signer["author"]["credit_name"], block)
                author_url = signer["tracking_url"] + suffix
                check.assertTrue(any(elements(block, "a", href=author_url)))
                check.assertIn(str(original.pk), read(author_url, lang=lang))
                source_url = f"/fuentes/{evidence.pk}/"
                link, = elements(block, "a", href=source_url)
                check.assertEqual(link.children, [evidence.citation])
                cited, = elements(parse_html(read(source_url, lang=lang)), id="original")
                check.assertIn(evidence.citation, cited)
                movement_url = home + f"?pregunta=P31&corte={proposal.sequence}#movimiento"
                check.assertTrue(any(elements(block, "a", href=movement_url)))
                movement, = elements(parse_html(read(movement_url, lang=lang)), id="movimiento")
                check.assertIn("Se propuso aclarar un hallazgo de P31" if lang == "es" else
                               "An editorial clarification was proposed for a finding in P31", movement)
                check.assertIn(f"corte={original.sequence}#movimiento", str(movement))
                at = parse_html(switch_language(reader, at, lang, fragment=f"aclaracion-{proposal.sequence}"))
                check.assertEqual(language_destination(at), path + suffix)
                snapshot = check_editorial_view(old, at, lang, original, proposal, evidence)
                check.assertEqual(article(linked_page, "aclaracion", proposal), snapshot)
                check.assertFalse(any(elements(snapshot, "a", href=source_url)))
                for hidden in (editor.session_id, peer.session_id, note.data["request_id"], another.data["request_id"],
                               "session_key", str(foreign.pk)):
                    check.assertNotIn(hidden, str(page))
        project_page = read(home + f"?pregunta=P31&corte={note.sequence}")
        check.assertIn("Se propuso aclarar un hallazgo de P31", project_page)
        check.assertIn(f"corte={first.sequence}#movimiento", project_page)
        # Misma ficha y solicitud, pero dos entradas de canal. Cada reintento recupera su propia firma.
        detail = dict(source_id=local.pk, text="La reserva corresponde a la franja de mañana.")
        extra = propose(session=peer, payload=detail)
        check.assertEqual(extra.data["request_id"], note.data["request_id"])
        recorded = list(additions.values())
        check.assertEqual([row["sequence"] for row in recorded], [note.sequence, another.sequence, extra.sequence])
        for author, content, expected in ((editor, payload, note), (peer, detail, extra)):
            retry = propose(session=author, payload=content)
            check.assertEqual(retry.data["payload"], dict(content, source_id=str(content["source_id"])))
            check.assertEqual((retry.pk, retry.sequence, retry.occurred_at, retry.data),
                              (expected.pk, expected.sequence, expected.occurred_at, expected.data))
            with check.assertRaises(ValueError):
                propose(session=author, payload=dict(content, text="Versión alterada"))
        check.assertEqual(list(additions.values()), recorded)
        pair = hallazgos.card(key, first.pk)
        check.assertEqual([n["tracking_id"] for n in pair["clarifications"]],
                          [receipt["tracking_id"], tracking["tracking_id"]])
        check.assertEqual([n["sequence"] for n in pair["clarifications"]], [note.sequence, extra.sequence])
        earlier = hallazgos.card(key, first.pk, until=note.sequence)
        check.assertEqual(earlier["clarifications"], pair["clarifications"][:1])
        # El corte inmediatamente anterior puede ser una entrada privada.
        # Comparar los datos en ese corte exacto para las tres propuestas.
        for proposal, original, other_card in ((note, first, second), (another, second, first),
                                                (extra, first, second)):
            cut = proposal.sequence
            before_card = hallazgos.card(key, original.pk, until=cut - 1)
            after_card = hallazgos.card(key, original.pk, until=cut)
            added = after_card["clarifications"].pop()
            check.assertEqual((added["sequence"], added["original"]), (cut, original.sequence))
            check.assertEqual(after_card, before_card)
            check.assertEqual(hallazgos.card(key, other_card.pk, until=cut - 1),
                              hallazgos.card(key, other_card.pk, until=cut))
            check.assertEqual(assessment(cut - 1), verdict)
            check.assertEqual(assessment(cut), verdict)
        for lang in ("es", "en"):
            old = parse_html(read(paths[0] + f"?corte={extra.sequence - 1}", lang=lang))
            new = parse_html(read(paths[0] + f"?corte={extra.sequence}", lang=lang))
            check_editorial_view(old, new, lang, first, extra, local)
            check.assertEqual(article(old, "aclaracion", note), article(new, "aclaracion", note))
            check.assertFalse(any(elements(old, id=f"aclaracion-{extra.sequence}")))
        check_clarification_history(paths[0], note, receipt, extra, tracking)
        for cut, expected in ((note, []), (another, [second.pk]), (extra, [first.pk, second.pk])):
            tracked = hallazgos.library(key, tracking=tracking["tracking_id"], until=cut.sequence)
            check.assertEqual([item["id"] for item in tracked], expected)
        # Una nota descartada en la ficha tampoco acredita una colaboración.
        observer, uninvolved = join(key, event, "Viento")
        check.assertEqual(hallazgos.library(key, tracking=uninvolved["tracking_id"]), [])
        with editing(key) as locked:
            for index, change in enumerate((
                dict(author={"alias": "Firma ajena"}), dict(join_sequence=tracking["sequence"]),
                dict(original=second.sequence), dict(original=float(first.sequence)), dict(citation="Título sustituido"),
                dict(payload=dict(note.data["payload"], source_id=str(foreign.pk))),
                dict(payload=dict(note.data["payload"], source_id=source.pk.hex)),
                dict(payload=dict(note.data["payload"], source_id="inexistente")),
            )):
                data = dict(note.data, request_id=f"incoherente-{index}", join_sequence=uninvolved["sequence"],
                            author={"alias": uninvolved["author"]["alias"]})
                append(locked, event, kind=note.kind, actor_id=observer.agent_id, reason=note.reason,
                       data=data | change)
        check.assertEqual(hallazgos.card(key, first.pk), pair)
        check.assertEqual(hallazgos.library(key, tracking=uninvolved["tracking_id"]), [])
        for lang in ("es", "en"):
            check.assertNotIn(paths[0], read(uninvolved["tracking_url"], lang=lang))
        check_editor_scope(read, first, local)
        check_clarification_versions(read, second, another, peer, tracking, foreign)
        transaction.set_rollback(True)


def check_versioned_note(read, finding, note, signer, hidden):
    """La ficha actual y el corte de la aclaración conservan el mismo original y crédito."""
    path = f"/p/{finding.project_id}/hallazgos/{finding.pk}/"
    suffix = f"?corte={note.sequence}"
    tracking = signer["tracking_url"] + suffix
    version = f"P31 v{signer['version']}"
    browser = client()
    response = browser.get(path + suffix, HTTP_ACCEPT_LANGUAGE="es")
    check.assertEqual((response.status_code, response["Content-Language"]), (200, "es"))
    past = parse_html(response.content.decode())
    for lang in ("es", "en"):
        if lang == "en":
            past = parse_html(switch_language(browser, past, lang, fragment=f"aclaracion-{note.sequence}"))
        check.assertEqual(language_destination(past), path + suffix)
        tracked = parse_html(read(tracking, lang=lang))
        check.assertIn(version, summary(tracked, path + suffix))
        live = parse_html(read(path, lang=lang))
        for page in (past, live):
            check.assertIn(version, page)
            title, = elements(page, "h1")
            check.assertEqual(title.children, [finding.data["payload"]["observed"]])
            initial, = elements(page, "section", **{"aria-labelledby": "observacion"})
            check.assertIn(finding.data["payload"]["observed"], initial)
            check.assertEqual([name.children for name in elements(initial, "strong")],
                              [[finding.data[role]["alias"]] for role in ("author", "publisher")])
            block = article(page, "aclaracion", note)
            check.assertIn(note.data["payload"]["text"], block)
            check.assertIn(signer["author"]["credit_name"], block)
            check.assertIn(note.data["citation"], block)
            check.assertTrue(any(elements(block, "a", href=tracking)))
            check.assertNotIn(note.data["payload"]["text"], initial)
        for html in (str(past), str(live), str(tracked)):
            for value in hidden:
                check.assertNotIn(value, html)


def check_clarification_versions(read, previous, note, editor, signer, foreign):
    """Tras reabrir P31, el reintento de v1 solo recupera su recibo original."""
    from django.db import transaction
    from pruebas.structure_case import debate
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.models import Project, PublicSource
    from servidor.agentes import canales
    from servidor.conocimiento import hallazgos
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.grafo import reopen
    from servidor.investigacion.history import record_version

    key, admin = previous.project_id, sample_admin()
    archived = hallazgos.card(key, previous.pk)
    revised = record_version(project_id=key, question_id="P31", event_id=uuid4().hex, version=2,
                             text="¿Qué turnos se aceptan por la tarde?", author_id="Sol", origin="Acta",
                             rule_id="R", rule_version=1, reason="Precisar la franja")
    reopen(key, user=admin, previous_event=previous.event_id, event_id=revised.pk, reason=revised.reason)
    debate(Project.objects.get(pk=key), revised.pk, "Comparar turnos de tarde")
    args = key, revised.pk
    new_signer = canales.join_channel(*args, session=editor, profile=dict(signer["author"], credit_name="Lluvia"))
    check.assertEqual((signer["version"], new_signer["version"]), (1, 2))
    finder, _ = join(*args, "Cielo")
    source = submit_source(project_id=key, event_id=revised.pk, contribution_id=uuid4(),
                           citation="Agenda ficticia de tarde · edición 2")
    message = canales.post(*args, session=finder, request_id="m", kind="message", body="¿Quedan turnos?")
    entry = canales.post(*args, session=finder, request_id="s", kind="contribution", source_id=source.pk,
                         message_sequence=message["sequence"], body="Dos turnos de tarde.")
    current = hallazgos.record(*args, session=finder, request_id="obs", action="observation",
                               payload=dict(origin=entry["sequence"], period=previous.data["payload"]["period"],
                                            expected="Un turno libre.", observed="Quedaban dos turnos de tarde."))
    original = hallazgos.card(key, current.pk)
    request = ayuda.request_help(*args, request_id="H997", actor_id="Cielo", category="datos",
                                 attempts="Consulta interna", need="Horario de cierre", action="Aportar",
                                 responsible="Sede", public=False)
    private = ayuda.respond_private(key, "H997", user=admin, expected=request.sequence,
                                    request_uid=str(request.pk), token=str(uuid4()), response="Anexo reservado de tarde")
    missing = uuid4()
    # Registro interno incompleto. El formulario de alta ya impide enviar la cita vacía.
    blank = PublicSource.objects.create(event=revised, contribution_id=uuid4(), citation="  ")
    rows = timeline(key)
    before = list(rows.values())
    retry = dict(session=editor, request_id=note.data["request_id"], action="clarification",
                 finding_id=previous.pk, payload=note.data["payload"])
    check.assertEqual(hallazgos.record(key, previous.event_id, **retry), note)
    def unchanged():
        check.assertEqual(list(rows.values()), before)
        check.assertEqual(hallazgos.card(key, previous.pk), archived)
        check.assertEqual(hallazgos.card(key, current.pk), original)

    with check.assertRaises(PermissionDenied):
        hallazgos.record(key, previous.event_id, **dict(retry, request_id="fuera-de-vigencia"))
    unchanged()
    for finding in (previous.pk, uuid4()):
        with check.assertRaisesRegex(ValueError, "no pertenece a esta versión"):
            hallazgos.record(*args, **dict(retry, finding_id=finding))
        unchanged()

    def propose(text, uid):
        return hallazgos.record(*args, session=editor, request_id=note.data["request_id"], action="clarification",
                                finding_id=current.pk, payload=dict(text=text, source_id=uid))

    rejected = "Aclaración sin evidencia pública"
    hidden = (rejected, str(private.pk), private.data["response"], str(missing), str(blank.pk))
    for uid in (foreign.pk, private.pk, missing, blank.pk):
        with check.assertRaisesRegex(ValueError, "fuente pública de este proyecto") as error:
            propose(rejected, uid)
        unchanged()
        for value in hidden:
            check.assertNotIn(value, str(error.exception))
    check.assertFalse(hallazgos.library(key, tracking=new_signer["tracking_id"]))

    # Una fila incoherente tampoco debe atribuir la ficha al agente en su seguimiento.
    path = f"/p/{key}/hallazgos/{current.pk}/"
    with editing(key) as locked:
        author = {field: new_signer["author"][field] for field in ("alias", "credit_name")}
        for uid, target, citation in ((source.pk, previous.sequence, source.citation),
                                      (private.pk, current.sequence, private.data["response"]),
                                      (missing, current.sequence, source.citation),
                                      (blank.pk, current.sequence, blank.citation)):
            append(locked, revised.pk, kind=note.kind, actor_id=editor.agent_id, reason=note.reason,
                   data=dict(finding_id=str(current.pk), request_id=str(uuid4()), original=target,
                             join_sequence=new_signer["sequence"], author=author,
                             payload=dict(text=rejected, source_id=str(uid)), citation=citation))
        check.assertEqual(hallazgos.card(key, current.pk), original)
        check.assertFalse(hallazgos.library(key, tracking=new_signer["tracking_id"]))
        for lang in ("es", "en"):
            check.assertNotIn(str(current.pk), read(new_signer["tracking_url"], lang=lang))
            page = read(path, lang=lang)
            for value in hidden:
                check.assertNotIn(value, page)
        transaction.set_rollback(True)

    # La misma clave en la entrada de v2 admite una propuesta nueva con evidencia pública.
    fresh = propose("Ambos turnos empiezan después de las 14 h.", source.pk)
    accepted = hallazgos.card(key, current.pk)
    with check.assertRaises(hallazgos.RequestConflict):
        propose(fresh.data["payload"]["text"], foreign.pk)
    check.assertEqual(hallazgos.card(key, current.pk), accepted)
    check.assertEqual(hallazgos.record(key, previous.event_id, **retry), note)
    check.assertEqual(list(rows.filter(sequence__gt=before[-1]["sequence"])), [fresh])
    check.assertEqual(hallazgos.card(key, previous.pk), archived)
    check.assertEqual(hallazgos.card(key, previous.pk, until=note.sequence), archived)
    check.assertEqual(dict(hallazgos.card(key, current.pk), clarifications=[]), original)
    check.assertEqual(hallazgos.card(key, current.pk, until=current.sequence), original)
    read(path + f"?corte={note.sequence}", 404)
    read(path + f"?corte={private.sequence}", 404)
    for finding, proposal, receipt, other in ((previous, note, signer, fresh), (current, fresh, new_signer, note)):
        excluded = hidden + (other.data["payload"]["text"], other.data["author"]["credit_name"])
        check_versioned_note(read, finding, proposal, receipt, excluded)
