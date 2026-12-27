"""T015. Cotizaciones de ensayo, pausas, versiones y uso por rama."""

from datetime import datetime
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.test.html import parse_html

from pruebas.graph_case import shared
from pruebas.idioma_case import elements
from pruebas.portal_case import check, client, submit
from pruebas.salas import QUOTE_EFFECTS
from pruebas.source_case import clarification_form
from pruebas.structure_case import split_example


def open_quote(browser, path, url, branch, language):
    """Seguir el atajo de la rama bloqueada y el botón de su tarjeta."""
    from pruebas.navigation_case import check_impact
    from pruebas.validacion_aportes_case import draft

    browser.defaults["HTTP_ACCEPT_LANGUAGE"] = language
    page = browser.get(path, dict(vista="mapa", pregunta=branch, zoom="detalle"))
    doc = parse_html(page.content.decode())
    selected, = elements(doc, id="ficha")
    check.assertIn(branch + " · v1", selected)
    check.assertIn("[#]", selected)
    jump, = elements(selected, "a", href="#solicitud-H04")
    card, = elements(doc, "article", id=dict(jump.attributes)["href"][1:])
    check_impact(card, language)
    support, = elements(card, "a", href=url)
    check.assertEqual(support.children, ["APOYAR" if language == "es" else "HELP"])
    form = browser.get(dict(support.attributes)["href"])
    check.assertEqual((form.status_code, form.headers["Content-Language"]), (200, language))
    check_impact(parse_html(form.content.decode()), language)
    check.assertNotIn('id="review-pause"', form.content.decode())
    return draft(form)


def submit_twice(browser, target, fields, receipt):
    """Dos pestañas de la misma sesión, cada una con su conexión a la base."""
    from pruebas.asignacion_aportes_case import simultaneous

    def send(_):
        tab = client()
        tab.cookies.update(browser.cookies)
        result = submit(tab, target, fields)
        return result.status_code, result.get("Location")

    check.assertEqual(simultaneous(send, range(2)), [(302, receipt)] * 2)


def check_paused_access(browser, path, submissions, language):
    """Ni la lectura ni recuperar un envío propio o ajeno otorgan permisos."""
    panel = "/gestion" + path
    for target, action in (("/nueva/", "activate"), (panel, "resume"), (panel, "pause"),
                           (panel, "budget"), (panel + "ayuda/H04/", "accept")):
        forged = dict(action=action, question="Otra", daily_founder_tokens=1, is_superuser=True)
        denial = submit(browser, target, forged)
        check.assertTrue(denial.wsgi_request.csrf_processing_done)
        check.assertEqual(denial.status_code, 403)
    for tracking, data in submissions.items():
        check.assertEqual(submit(browser, tracking, data).status_code, 405)
        response = browser.get(tracking)
        check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, language))
        html = response.content.decode()
        for link, contribution in submissions.items():
            check.assertEqual(contribution["citation"] in html, link == tracking)
        check.assertNotIn("MotivoReservado", html)
        check.assertIn("Project paused" if language == "en" else "Proyecto en pausa", html)
        check.assertIn("Awaiting verification" if language == "en" else "En espera de verificación", html)
        step, = elements(parse_html(html), "li", **{"aria-current": "step"})
        check.assertIn("1 · Receipt" if language == "en" else "1 · Recepción", step)


def check_authorized_receipt(browser, receipt, dates, hidden):
    """Cambiar de idioma y volver desde el comprobante, sin perder versión ni historial."""
    from pruebas.idioma_case import switch_language
    from pruebas.source_case import copy_field, session_id

    session = session_id(browser)
    page = parse_html(browser.get(receipt).content.decode())
    initial = dict(page.attributes)["lang"]
    for language in ("es" if initial == "en" else "en", initial):
        html = switch_language(browser, page, language)
        for value in hidden:
            check.assertNotIn(value, html)
        page = parse_html(html)
        check.assertEqual(session_id(browser), session)
        copy_field(page, receipt)
        spanish = language == "es"
        status, = elements(page, id="estado")
        original, = elements(page, id="original")
        check.assertIn("P17 · Versión 1" if spanish else "P17 · Version 1", status)
        check.assertIn("¿Cuál es la tarifa por hora?", original)
        if not spanish:
            check.assertIn("What is the hourly rate?", original)
        check.assertIn("Aclaración validada" if spanish else "Clarification validated", status)
        check.assertIn("2 horas" if spanish else "2 hours", status)
        check.assertIn("2,5 horas" if spanish else "2.5 hours", status)
        effects = QUOTE_EFFECTS if spanish else {
            "P23": "We can now calculate the annual cost of the room.",
            "P31": "To compare alternatives, we still need to confirm the discount in P30."}
        validation, = elements(status, "div", **{"class": "source-validations"})
        branches = [p for p in elements(validation, "p") if any(elements(p, "a"))]
        for paragraph, (question, effect) in zip(branches, effects.items(), strict=True):
            link, = elements(paragraph, "a")
            check.assertIn(question + " v1", link)
            check.assertIn(effect, paragraph)
            target = dict(link.attributes)["href"]
            check.assertTrue(target.endswith(f"/?pregunta={question}#ficha"))
            card, = elements(parse_html(browser.get(target).content.decode()), id="ficha")
            check.assertIn(question + " · v1", card)
        step, = elements(status, "li", **{"aria-current": "step"})
        check.assertIn("5 · Uso autorizado" if spanish else "5 · Use authorized", step)
        check.assertFalse(any(elements(page, id="incorporaciones")))
        history, = elements(page, id="historial")
        check.assertIn("2,5", history)
        contributor = "Autor del aporte" if spanish else "Contributor"
        reviewer = "Agente revisor" if spanish else "Reviewing agent"
        roles = (contributor, reviewer + " 1", contributor, reviewer + " 2")
        for item, role, date in zip(elements(history, "li"), roles, dates, strict=True):
            check.assertIn(role, item)
            stamp, = elements(item, "time")
            check.assertEqual(datetime.fromisoformat(dict(stamp.attributes)["datetime"]), date)


def paused_route():
    """T011/T042. Dos ramas, una H04 y dos autores sin cuenta en la muestra del campus."""
    from django.contrib.auth import get_user_model
    from pruebas.salas import sample
    from pruebas.revision_aportes_case import reserve
    from pruebas.round_case import sample_admin
    from pruebas.source_case import session_id
    from pruebas.validacion_aportes_case import draft
    from servidor.administracion.estado import apply_change, is_paused, preview
    from servidor.administracion.models import Project, PublicSource, SourceAuthor
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import timeline

    admin = sample_admin()
    project = sample(admin, waiting=True)
    key = project.pk
    records = timeline(key)
    call = records.get(kind="help.request")
    path = f"/p/{key}/"
    url = f"{path}ayuda/H04/{call.event_id}/"
    baseline = ayuda.availability(key)
    check.assertEqual(baseline["P23"]["missing"], ["P17"])
    check.assertCountEqual(baseline["P31"]["missing"], ["P17", "P30"])

    def change(action):
        plan = preview(key, user=admin, action=action)
        apply_change(key, user=admin, action=action, reason="MotivoReservado",
                     expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])
        check.assertEqual(is_paused(key), action == "pause")

    author, other = client(), client()
    first = open_quote(author, path, url, "P23", "es")
    second = open_quote(other, path, url, "P31", "en")
    check.assertNotEqual(session_id(author), session_id(other))
    check.assertNotEqual(first["contribution_id"], second["contribution_id"])
    excerpts = ("Campus, 2030-01-15. Vigente en 2030, limpieza incluida.",
                "Turno completo de 2,5 horas por 30 EUR. No se reserva por horas.")
    for data, name in ((first, "A"), (second, "B")):
        data.update(citation=f"https://campus.example.org/cotizaciones/{name}.pdf",
                    passage=" ".join(excerpts), answer_origin="Campus", answer_issued_on="2030-01-15",
                    answer_validity="2030", answer_services="Limpieza", answer_currency="EUR",
                    answer_amount="30", answer_billing_unit="shift", answer_duration="2",
                    answer_billing_rule="Solo turnos completos.")
    receipt = f"/fuentes/{first['contribution_id']}/"
    alternative = f"/fuentes/{second['contribution_id']}/"
    submissions = {receipt: first, alternative: second}

    # La pausa empieza con los dos borradores abiertos. Traducir no publica.
    change("pause")
    before = records.last().sequence
    for browser, data, language, notice in (
        (author, first, "en", "You can submit your contribution during the pause."),
        (other, second, "es", "Puedes enviar tu aporte durante la pausa."),
    ):
        translated = submit(browser, url, dict(data, language=language))
        check.assertEqual((translated.status_code, translated.headers["Content-Language"]), (200, language))
        check.assertEqual(draft(translated), data)
        form, = elements(parse_html(translated.content.decode()), "form", id="contribution")
        message, = elements(form, id="review-pause")
        check.assertIn(notice, message)
        button, = elements(form, "button", type="submit")
        check.assertEqual(dict(button.attributes)["aria-describedby"].split(),
                          ["publication-note", "review-pause", "submit-hint"])
        registration, = elements(parse_html(browser.get(path).content.decode()), id="registro-H04")
        check.assertIn(notice, registration)
        check.assertNotIn("MotivoReservado", translated.content.decode())
        past = browser.get(path, {"corte": call.sequence}).content.decode()
        check.assertNotIn(notice, past)
        check.assertNotIn(url, past)
    check.assertFalse(PublicSource.objects.exists())
    check.assertEqual(records.last().sequence, before)

    submit_twice(author, url, first, receipt)
    check.assertEqual(submit(other, url, first).url, receipt)
    check.assertEqual(records.filter(kind="help.response").count(), 1)
    submit_twice(other, url, second, alternative)
    for browser, language in ((author, "en"), (other, "es")):
        check.assertEqual(submit(browser, url, dict(first, answer_duration="4")).status_code, 400)
        check_paused_access(browser, path, submissions, language)
    check.assertEqual(Project.objects.get().settings_snapshot, project.settings_snapshot)
    check.assertEqual((PublicSource.objects.count(), SourceAuthor.objects.count()), (2, 2))
    check.assertEqual(ayuda.availability(key), baseline)
    check.assertTrue(is_paused(key))
    tasks = reviews.pending_tasks(key)
    check.assertEqual([t.request_id for t in tasks], ["H04", "H04"])
    task, remaining = tasks
    check.assertEqual(reviews.pending_tasks(key, until=task.response_sequence), [task])
    ask = dict(response_sequence=task.response_sequence, accepted=False, consumers=[],
               pending_fields=["duration"], reason="¿Cuántas horas dura el turno?")
    with check.assertRaisesRegex(PermissionDenied, "en pausa"):
        reviews.assign(key, task, candidates=[])
    with check.assertRaisesRegex(PermissionDenied, "en pausa"):
        ayuda.verify(key, "H04", actor_id="Sol", **ask)
    with check.assertRaisesRegex(PermissionDenied, "en pausa"):
        ayuda.manage(key, "H04", user=admin, expected=call.sequence, request_uid=str(call.pk),
                     revision=remaining.response_sequence, action="detail", reason="Otra consulta")
    arrivals = list(records.filter(sequence__gt=before))
    for row, data in zip(arrivals, submissions.values(), strict=True):
        check.assertEqual((row.kind, row.event_id, row.data["source_id"]),
                          ("help.response", call.event_id, data["contribution_id"]))

    change("resume")
    resumed = author.get(url)
    check.assertEqual(resumed.status_code, 200)
    check.assertNotIn('id="review-pause"', resumed.content.decode())
    check.assertEqual(submit(author, url, first).url, receipt)
    check.assertEqual(reviews.pending_tasks(key), tasks)
    check.assertFalse(records.filter(kind="validation.selection").exists())
    first_review = reserve(key, task, "Sol")
    step, = elements(parse_html(author.get(receipt).content.decode()), "li", **{"aria-current": "step"})
    check.assertIn("2 · Initial review", step)
    prompt = ayuda.verify(key, "H04", **ask, **first_review)
    endpoint = receipt + "completar/"
    pending = author.get(receipt)
    review = clarification_form(pending, receipt, ["answer_duration"])
    check.assertNotIn("excerpt_values", prompt.data)
    check.assertIn("You entered 2 hours in the form, but the excerpt says 2.5.", pending.content.decode())
    check.assertEqual(review, str(prompt.pk))
    answer = dict(review=review, answer_duration="2,5")

    # Tampoco se pierde una aclaración al pausar. El enlace ajeno solo da lectura.
    change("pause")
    before = records.last().sequence
    reader = other.get(receipt).content.decode()
    check.assertIn("Solo lectura", reader)
    check.assertNotIn(review, reader)
    check.assertNotIn(endpoint, reader)
    check.assertEqual(submit(other, endpoint, answer).status_code, 403)
    submit_twice(author, endpoint, answer, receipt)
    check.assertEqual(submit(author, endpoint, dict(answer, answer_duration="3")).status_code, 409)
    saved = records.get(sequence__gt=before)
    check.assertEqual(saved.kind, "help.clarification")
    check.assertEqual(saved.data["answers"], {"duration": "2,5"})
    check.assertIn("Aclaración pendiente de revisión", other.get(receipt).content.decode())
    untouched, current = reviews.pending_tasks(key)
    check.assertEqual(untouched, remaining)
    check.assertEqual(current.task_id, task.task_id)
    check.assertEqual(current.evidence_sequence, saved.sequence)
    check.assertNotEqual(current.target_version, task.target_version)
    check.assertEqual(ayuda.availability(key), baseline)
    case = ayuda.requests(key)["H04"]
    check.assertIsNone(case["accepted"])
    check.assertEqual(case["responses"][task.response_sequence].data["answers"]["duration"], "2")
    check.assertEqual(case["current_answers"][task.response_sequence]["duration"], "2,5")

    change("resume")
    final_review = reserve(key, current, "Luz")
    accepted = ayuda.verify(key, "H04", **final_review, response_sequence=task.response_sequence,
                            clarification_sequence=saved.sequence, accepted=True, consumers=["P23", "P31"],
                            reason="El turno coincide con la cotización.", excerpts=excerpts)
    check.assertTrue(ayuda.availability(key)["P23"]["ready"])
    check.assertEqual(ayuda.availability(key)["P31"]["missing"], ["P30"])
    check.assertFalse(reviews.pending_tasks(key))
    hidden = ("MotivoReservado", first_review["reservation_id"], final_review["reservation_id"],
              task.target_version, current.target_version, "operador-", second["citation"])
    source = PublicSource.objects.get(pk=first["contribution_id"])
    dates = (source.received_at, prompt.occurred_at, saved.occurred_at, accepted.occurred_at)
    for browser in (author, other):
        check.assertEqual(submit(browser, url, first).url, receipt)
        for changed in (dict(passage="Tarifa cambiada."), dict(credit_mode="named", public_credit="Otro"),
                       dict(answer_amount="15")):
            rejected = submit(browser, url, dict(first, **changed, monthly_report="1",
                                                 report_email="tarde@example.org"))
            check.assertEqual(rejected.status_code, 400)
            check.assertNotIn("tarde@example.org", rejected.content.decode())
            closed_form, = elements(parse_html(rejected.content.decode()), "form", id="contribution")
            check.assertIn("¿Cuál es la tarifa por hora?", closed_form)
            check.assertFalse(any(elements(closed_form, "button")))
            check.assertFalse(any(elements(closed_form, "input", name="contribution_id")))
            check.assertEqual(any(elements(closed_form, "details", **{"class": "original wrap"})),
                              rejected.headers["Content-Language"] == "en")
        check_authorized_receipt(browser, receipt, dates, hidden)
        closed = browser.get(alternative).content.decode()
        check.assertIn("Request closed" if browser is author else "Solicitud cerrada", closed)
        check.assertNotIn('class="source-validations"', closed)
        check.assertNotIn(first["citation"], closed)
    check.assertEqual(submit(author, endpoint, answer).url, receipt)
    check.assertEqual(submit(other, endpoint, answer).status_code, 403)
    check.assertEqual(records.last(), accepted)
    change("pause")
    for lang, pause, active, waiting in (
        ("es", "Al reanudar el proyecto se podrá usar el aporte", QUOTE_EFFECTS["P23"], QUOTE_EFFECTS["P31"]),
        ("en", "When the project resumes, the contribution can help", "We can now calculate",
         "To compare alternatives, we still need to confirm the discount in P30."),
    ):
        html = client().get(receipt, HTTP_ACCEPT_LANGUAGE=lang).content.decode()
        check.assertIn(pause, html)
        check.assertNotIn(active, html)
        check.assertIn(waiting, html)
    change("resume")
    check.assertIn(QUOTE_EFFECTS["P23"], client().get(receipt).content.decode())
    check.assertFalse(get_user_model().objects.exists())
    print("H04 en pausa · 2 sesiones sin cuenta · 2 comprobantes · 1 aclaración · P31 espera a P30")


def quote_tracking():
    """Recorrer el ejemplo de la vista 11 desde el extracto de la sala hasta el hallazgo."""
    from pruebas.replica_case import join
    from pruebas.revision_aportes_case import reserve
    from pruebas.round_case import sample_admin
    from pruebas.salas import sample
    from pruebas.validacion_aportes_case import draft
    from servidor.agentes.canales import post
    from servidor.conocimiento.hallazgos import record
    from servidor.investigacion import asignacion_aportes, ayuda
    from servidor.investigacion.acciones import timeline

    project = sample(sample_admin(), waiting=True)
    key = project.pk
    rows = timeline(key)
    call = rows.get(kind="help.request")
    url = f"/p/{key}/ayuda/H04/{call.event_id}/"
    author, pages = client(), {}
    excerpts = ("Oficina del campus, 2030-01-15. Vigente en 2030, limpieza incluida.",
                "Turno completo de 2,5 horas por 30 EUR. No se reserva por horas.")
    data = dict(draft(author.get(url)), citation="https://campus.example.org/cotizaciones/C-17.pdf",
                passage=" ".join(excerpts), answer_origin="Oficina del campus", answer_issued_on="2030-01-15",
                answer_validity="2030", answer_services="Limpieza", answer_currency="EUR", answer_amount="30",
                answer_billing_unit="shift", answer_duration="2", answer_billing_rule="Solo turnos completos.")
    receipt = submit(author, url, data).url
    task, = asignacion_aportes.pending_tasks(key)
    review = ayuda.verify(key, "H04", **reserve(key, task, "Iris"), response_sequence=task.response_sequence,
                          accepted=False, consumers=[], reason="¿Cuántas horas dura el turno?",
                          pending_fields=["duration"], excerpt_values={"duration": "2,5"})
    endpoint = receipt + "completar/"
    answer = dict(review=str(review.pk), answer_duration="2,5")
    for lang in ("es", "en"):
        pages["lectura", lang] = client().get(receipt, HTTP_ACCEPT_LANGUAGE=lang)
        pages["vacio", lang] = submit(author, endpoint, dict(answer, language=lang, answer_duration=""))
        pages["autor", lang] = submit(author, endpoint, dict(answer, language=lang))
        pages["error", lang] = submit(author, endpoint, dict(answer, answer_duration="0"))
        check.assertEqual(pages["error", lang].status_code, 400)
    check.assertEqual(rows.last(), review)
    submit_twice(author, endpoint, answer, receipt)
    saved = rows.get(kind="help.clarification")
    task, = asignacion_aportes.pending_tasks(key)
    ayuda.verify(key, "H04", **reserve(key, task, "Luz"), response_sequence=task.response_sequence,
                 accepted=True, consumers=["P23", "P31"], clarification_sequence=saved.sequence,
                 reason="La duración aclarada coincide con la cotización.", excerpts=excerpts)
    for lang in ("es", "en"):
        pages["autorizado", lang] = client().get(receipt, HTTP_ACCEPT_LANGUAGE=lang)
    session, _ = join(key, call.event_id, "Mar")
    args = key, call.event_id
    message = post(*args, session=session, request_id="m", kind="message", body="¿Se admiten reservas por hora?")
    citation = post(*args, session=session, request_id="c", kind="contribution", source_id=data["contribution_id"],
                    message_sequence=message["sequence"], body="El precio corresponde al turno completo.")
    for lang in ("es", "en"):
        pages["citado", lang] = client().get(receipt, HTTP_ACCEPT_LANGUAGE=lang)
        for step in ("autorizado", "citado"):
            check.assertNotIn('id="incorporaciones"', pages[step, lang].content.decode())
    observed = "La sala solo admite turnos completos de 2,5 horas por 30 EUR."
    finding = record(*args, session=session, request_id="h", action="observation",
                     payload=dict(origin=citation["sequence"], period="2030", observed=observed,
                                  expected="Poder reservar una sola hora y pagar solo ese tiempo."))
    reader = client()
    for lang, title in (("es", observed), ("en", "The room can only be booked for a full 2.5-hour session at 30 EUR.")):
        reader.defaults["HTTP_ACCEPT_LANGUAGE"] = lang
        pages["incorporado", lang] = reader.get(receipt)
        page = parse_html(pages["incorporado", lang].content.decode())
        uses, = elements(page, id="incorporaciones")
        link, = elements(uses, "a", href=f"/p/{key}/hallazgos/{finding.pk}/")
        check.assertIn(f"{'Hallazgo' if lang == 'es' else 'Finding'} {finding.sequence} ·", link)
        check.assertIn(title, link)
        detail = parse_html(reader.get(dict(link.attributes)["href"]).content.decode())
        heading, = elements(detail, "h1")
        check.assertEqual(heading.children, [title])
        back, = elements(detail, "a", href=receipt)
        check.assertEqual(reader.get(dict(back.attributes)["href"]).status_code, 200)
    print(f"H04 · Aclaración {saved.sequence} · Cita {citation['sequence']} · Hallazgo {finding.sequence}")
    return receipt, pages


def documented_request(manager, admin):
    """Dos consultas de P17 justifican una sola cotización para P23 y P31."""
    from pruebas.asignacion_aportes_case import simultaneous
    from pruebas.replica_case import join
    from pruebas.structure_case import debate
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate
    from servidor.agentes import canales, mercado
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion import ayuda, grafo
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.estructura import decide
    from servidor.investigacion.history import record_version

    project = activate(user=admin, question="¿Cuánto cuesta alquilar la sala del campus en 2030?")
    key = project.pk
    events = {row["question_id"]: row["event_id"] for row in split_example(project).data["children"]}
    for event in events.values():
        choice, *_ = debate(project, event, "Comprobar los importes publicados")
        decide(key, event, **choice, assessment=dict(bounded=True, independent_check=True, little_gain=True))
    links = shared(project)
    work = {events[q]: mercado.LeafWork("costes", 5, 500) for q in ("P17", "P30")}
    tasks = mercado.publish_trial_tasks(key, user=admin, cut=links.sequence, work=work)
    origin = events["P17"]
    rows = timeline(key)

    def consult(name, citation, result):
        session, _ = join(key, origin, name)
        source = submit_source(project_id=key, event_id=origin, contribution_id=uuid4(),
                               citation=citation, passage=result)
        message = canales.post(key, origin, session=session, request_id="consulta", kind="message", language="es",
                               body="Buscar la cotización de 2030 en " + citation)
        return canales.post(key, origin, session=session, request_id="resultado", kind="contribution",
                            message_sequence=message["sequence"], source_id=str(source.pk), body=result, language="es")

    catalogue = consult("Vega", "Catálogo del campus", "La sala figura sin tarifa para 2030.")
    rates = consult("Lira", "Tarifario de 2029", "Solo figura un precio por turno, sin duración.")
    attempts = [catalogue["sequence"], rates["sequence"]]
    details = dict(actor_id="Vega", request_id="H04", category="datos", public=True, form_id="quote-v1",
                   need="una cotización ficticia del alquiler de la sala del campus para 2030.",
                   attempts="El tarifario anterior indica el precio por turno, pero no dice cuánto dura.",
                   action="Incluye una cotización fechada.", responsible="Coordinación del ensayo")
    for field in ("need", "attempts", "action", "form_id"):
        with check.assertRaises(ValueError):
            ayuda.request_help(key, origin, attempt_sequences=attempts, **{**details, field: " "})
    for invalid in ([], attempts[0], [True], [str(attempts[0])], [2**63], attempts * 2,
                    [catalogue["message_sequence"]], [attempts[0], attempts[1] + 1]):
        with check.assertRaises(ValueError):
            ayuda.request_help(key, origin, attempt_sequences=invalid, **details)
    with check.assertRaises(ValueError):
        ayuda.request_help(key, events["P30"], attempt_sequences=attempts, **details)
    check.assertEqual(rows.last().sequence, attempts[-1])
    check.assertEqual(ayuda.requests(key), {})

    # Una pérdida de la confirmación puede repetir la apertura en dos conexiones.
    def open_call(numbers):
        return ayuda.request_help(key, origin, attempt_sequences=numbers, **details)

    call, duplicate = simultaneous(open_call, (attempts, attempts[::-1]))
    check.assertEqual(call, duplicate)
    connection.close()
    retry = dict(details, actor_id="Lira", request_id="H05", need="  " + details["need"].upper())
    check.assertEqual(ayuda.request_help(key, origin, attempt_sequences=attempts, **retry), call)
    check.assertEqual(ayuda.request_help(key, origin, **retry), call)
    with check.assertRaises(ValueError):
        ayuda.request_help(key, origin, attempt_sequences=attempts[:1], **retry)
    check.assertEqual(rows.get(kind="help.request").data["attempt_sequences"], attempts)
    check.assertEqual(ayuda.requests(key, until=attempts[-1]), {})
    cases = ayuda.requests(key)
    check.assertEqual(list(cases), ["H04"])
    check.assertFalse(cases["H04"]["responses"])
    check.assertFalse(ayuda.authorized_consumers(grafo.snapshot(key), cases["H04"]))
    view = ayuda.availability(key)
    for q in ("P17", "P23", "P31"):
        check.assertEqual(view[q]["requests"], ["H04"])
        check.assertFalse(view[q]["ready"])
    check.assertEqual(view["P23"]["missing"], ["P17"])
    check.assertCountEqual(view["P31"]["missing"], ["P17", "P30"])
    check.assertEqual(view["P30"], dict(missing=[], requests=[], ready=True))

    agent = mercado.Session("Sol", "sesion-sol", frozenset({"costes"}), 30, 3000)
    before = mercado.recommendations(key, session=agent, until=attempts[-1])
    check.assertCountEqual([item["question_id"] for item in before], ["P17", "P30"])
    offer, = mercado.recommendations(key, session=agent)
    check.assertEqual(offer["question_id"], "P30")

    def reserve(q):
        task = tasks[q].data
        return mercado.reserve_task(key, session=agent, task_id=task["task_id"], task_version=task["task_version"],
                                   role=task["role"], slot_id="slot_1")

    with check.assertRaises(Rejected) as denied:
        reserve("P17")
    check.assertEqual(denied.exception.error["code"], "task_no_longer_open")
    check.assertEqual(reserve("P30")["event_id"], events["P30"])
    check_document_pages(manager, call, attempts)

    # Las consultas de P17 v1 no justifican la nueva petición de P17 v2.
    revised = record_version(project_id=key, question_id="P17", event_id=uuid4().hex, version=2,
                             text="¿Qué tarifa se aplica de noche?", author_id="Lira",
                             origin="Ensayo", reason="Otro horario", rule_id="ensayo", rule_version=1)
    grafo.reopen(key, user=admin, previous_event=origin, event_id=revised.pk, reason="Otro horario")
    with check.assertRaisesRegex(ValueError, "aporte con fuente"):
        ayuda.request_help(key, revised.pk, attempt_sequences=attempts, **retry)
    check.assertEqual(ayuda.public_calls(grafo.snapshot(key)), [])
    check.assertEqual(ayuda.public_calls(grafo.snapshot(key, until=call.sequence)), [call])


def check_document_pages(manager, call, attempts):
    """Del panel a la causa común y de la solicitud a las consultas, en el mismo corte."""
    from pruebas.observatorio_case import board, counts, links, one

    path = f"/p/{call.project_id}/"
    guest = client()
    for lang in ("es", "en"):
        es = lang == "es"
        panel = manager.get("/gestion" + path, {"hasta": call.sequence}, HTTP_ACCEPT_LANGUAGE=lang)
        _, section = board(panel.content.decode())
        counts(section, (5, 0, 2, 1))
        cause = one(section, "causa-P17")
        check.assertIn("Se necesita ayuda humana" if es else "Human help needed", cause)
        first, second = elements(cause, "section")
        check.assertEqual([dict(row.attributes)["data-question"] for row in (first, second)], ["P23", "P31"])
        check.assertIn("Podría avanzar" if es else "Could proceed", first)
        check.assertIn("Seguiría esperando a" if es else "Would still wait for", second)
        check.assertIn("P30", second)
        href, = links(one(cause, "bloqueo-H04"))
        check.assertEqual(urlsplit(href).fragment, "solicitud-H04")
        tree = parse_html(manager.get(href, HTTP_ACCEPT_LANGUAGE=lang).content.decode())
        card = one(tree, "solicitud-H04")
        check.assertIn("4 preguntas afectadas" if es else "4 affected questions", one(tree, "ayuda-afectadas"))
        for spanish, english in (
            ("una cotización ficticia", "a fictional quote"),
            ("Incluye una cotización fechada.", "Include a dated quote."),
            ("El tarifario anterior", "The previous price list"), ("Aporte con fuente", "Contribution with a source"),
            ("Enlace al documento", "Document link"), ("Fecha de emisión (AAAA-MM-DD)", "Issue date (YYYY-MM-DD)"),
            ("Periodo de vigencia", "Period of validity"), ("Moneda", "Currency"),
            ("Importe por unidad de cobro", "Amount per billing unit"),
            ("Unidad de cobro", "Billing unit"), ("Servicios incluidos", "Services included"),
            ("La cotización fechada identifica la sala", "The dated quote identifies the room"),
            ("Se puede comprobar el coste de una hora", "We can verify the cost of one hour"),
        ):
            check.assertIn(spanish if es else english, card)
        targets = [urlsplit(link) for link in links(card) if "#publicacion-" in link]
        check.assertEqual([link.fragment for link in targets], [f"publicacion-{n}" for n in attempts])
        originals = (("Vega", "Catálogo del campus"), ("Lira", "Tarifario de 2029"))
        for link, (author, source) in zip(targets, originals, strict=True):
            query = parse_qs(link.query)
            check.assertEqual((query["pregunta"], query["corte"]), (["P17"], [str(call.sequence)]))
            post = one(tree, link.fragment)
            check.assertIn(author, post)
            check.assertIn(source, post)
        current = parse_html(guest.get(path, {"pregunta": "P31"}, HTTP_ACCEPT_LANGUAGE=lang).content.decode())
        check.assertIn("#solicitud-H04", links(one(current, "ficha")))
        live = [link for link in links(one(current, "solicitud-H04")) if "#publicacion-" in link]
        check.assertEqual([urlsplit(link).fragment for link in live], [link.fragment for link in targets])
        linked = parse_html(guest.get(path + live[0], HTTP_ACCEPT_LANGUAGE=lang).content.decode())
        check.assertIn("La sala figura sin tarifa para 2030.", one(linked, targets[0].fragment))
        form = guest.get(f"{path}ayuda/H04/{call.event_id}/", HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(form.status_code, 200)
        check.assertNotIn("#publicacion-", form.content.decode())


def check_quote_progress(key, manager, cut, *, validated=False):
    """Vistas 02 y 20. Distinguir la previsión de los usos ya autorizados."""
    from pruebas.navigation_case import check_impact, check_quote_alert
    from pruebas.observatorio_case import board, check_usage, counts, one

    path = f"/p/{key}/"
    for lang in ("es", "en"):
        tree = client().get(path, {"corte": cut, "pregunta": "P17"}, HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(tree.status_code, 200)
        page = parse_html(tree.content.decode())
        panel = manager.get("/gestion" + path, {"hasta": cut}, HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(panel.status_code, 200)
        _, section = board(panel.content.decode())
        cause = one(section, "causa-P17")
        annual, alternatives = elements(cause, "section")
        check.assertIn("P30", str(alternatives))
        if validated:
            check.assertFalse(any(elements(page, id="solicitud-H04")))
            counts(section, (5, 0, 1, 0))
            check_usage(cause, lang, 2, 2)
            check.assertIn("Puede avanzar" if lang == "es" else "Can proceed", annual)
        else:
            check_quote_alert(page, lang)
            check_impact(one(page, "solicitud-H04"), lang, history=True)
            counts(section, (5, 0, 2, 1))
            check.assertIn("H04", one(cause, "bloqueo-H04"))
            check.assertFalse(any(elements(cause, "strong", **{"class": "obs-good"})))
            check.assertIn("Podría avanzar" if lang == "es" else "Could proceed", annual)


def incomplete_quote(admin, manager):
    """H04. La aclaración de la unidad deja pendiente el precio de una hora."""
    from pruebas.revision_aportes_case import reserve
    from pruebas.salas import sample
    from pruebas.validacion_aportes_case import draft
    from servidor.agentes.mercado import trial_leaves
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.grafo import snapshot
    from servidor.investigacion.validacion_aportes import AnswerError, form_for, source_checks

    key = sample(admin, waiting=True).pk
    rows = timeline(key)
    call = rows.get(kind="help.request")
    url = f"/p/{key}/ayuda/H04/{call.event_id}/"
    author = client()
    excerpts = ("Sala del campus, 2030-01-15. Limpieza incluida durante 2030.",
                "Dos horas cuestan 30 EUR. Se factura por hora a 15 EUR.")
    fields = dict(draft(author.get(url)), citation="https://campus.example.org/sala-17.pdf",
                  passage=" ".join(excerpts), answer_origin="Campus", answer_validity="2030",
                  answer_issued_on="2030-01-15", answer_services="Limpieza", answer_currency="EUR",
                  answer_amount="30", answer_billing_unit="shift", answer_duration="2",
                  answer_billing_rule="Falta precisar cómo se cobra una sola hora.")
    receipt = submit(author, url, fields).url
    endpoint = receipt + "completar/"
    response = rows.get(kind="help.response")
    seq = response.sequence
    original, = reviews.pending_tasks(key)
    first = reserve(key, original, "Iris")
    ask = dict(response_sequence=seq, accepted=False, consumers=[])
    unit = ayuda.verify(key, "H04", **first, **ask, pending_fields=["billing_unit"],
                        reason="¿Se factura por hora o por turno?")
    check.assertEqual(reviews.pending_tasks(key), [])
    check.assertEqual(clarification_form(author.get(receipt), receipt, ["answer_billing_unit"]), str(unit.pk))
    check.assertEqual(submit(author, endpoint, dict(review=str(unit.pk), answer_billing_unit="hour")).url, receipt)
    partial, = reviews.pending_tasks(key)
    second = reserve(key, partial, "Mar")
    evidence = reviews.read_evidence(key, partial, **second)
    check.assertEqual(evidence["answers"]["billing_unit"], "hour")
    check.assertNotIn("amount", evidence["answers"])
    accept = dict(response_sequence=seq, accepted=True, consumers=["P23", "P31"], excerpts=excerpts,
                  reason="El precio por hora coincide con el documento.")
    with check.assertRaises(AnswerError) as missing:
        ayuda.verify(key, "H04", **second, **accept, clarification_sequence=partial.evidence_sequence)
    check.assertEqual(set(missing.exception.errors), {"amount"})

    # Una reconstrucción debe exigir el mismo dato incluso con plaza y citas válidas.
    with editing(key) as project:
        nodes = snapshot(key).nodes
        append(project, call.event_id, kind="help.review", actor_id="Mar", reason="Falta el importe.",
               data=dict(request_id="H04", source_id=response.data["source_id"], response_sequence=seq,
                         accepted=True, uses={q: nodes[q]["event_id"] for q in accept["consumers"]},
                         target_version=partial.target_version, evidence_sequence=partial.evidence_sequence,
                         clarification_sequence=partial.evidence_sequence, reservation_id=second["reservation_id"],
                         checks=source_checks(form_for(call.data), fields["passage"], excerpts, required=True)))
        with check.assertLogs("servidor.investigacion.ayuda", level="WARNING"):
            check.assertIsNone(ayuda.requests(key)["H04"]["accepted"])
        transaction.set_rollback(True)

    price = ayuda.verify(key, "H04", **second, **ask, clarification_sequence=partial.evidence_sequence,
                         pending_fields=["amount"], reason="¿Cuál es la tarifa por hora?")
    check.assertEqual(clarification_form(author.get(receipt), receipt, ["answer_amount"]), str(price.pk))
    correction = dict(review=str(price.pk), answer_amount="15")
    for _ in range(2):
        check.assertEqual(submit(author, endpoint, correction).url, receipt)
    current, = reviews.pending_tasks(key)
    check.assertEqual({t.task_id for t in (original, partial, current)}, {str(response.pk)})
    check.assertEqual(len({t.target_version for t in (original, partial, current)}), 3)
    check.assertEqual(list(rows.filter(kind="help.clarification").values_list("sequence", flat=True)),
                      [partial.evidence_sequence, current.evidence_sequence])
    with check.assertRaises(PermissionDenied):
        ayuda.verify(key, "H04", **second, **accept, clarification_sequence=current.evidence_sequence)
    last = reserve(key, current, "Luz")
    check.assertEqual(reviews.read_evidence(key, current, **last)["answers"], dict(evidence["answers"], amount="15"))
    with check.assertRaises(ValueError):
        ayuda.verify(key, "H04", **last, **accept, clarification_sequence=partial.evidence_sequence)
    final = ayuda.verify(key, "H04", **last, **accept, clarification_sequence=current.evidence_sequence)
    for task, review in ((original, unit), (partial, price), (current, final)):
        check.assertEqual(review.data["target_version"], task.target_version)
        check.assertEqual(review.data["evidence_sequence"], task.evidence_sequence)
    check.assertEqual(final.data["reservation_id"], last["reservation_id"])
    connection.close()
    check.assertEqual(ayuda.verify(key, "H04", **last, **accept, clarification_sequence=current.evidence_sequence),
                      final)
    check.assertEqual(rows.last(), final)
    case = ayuda.requests(key)["H04"]
    check.assertEqual(case["responses"], {seq: response})
    check.assertEqual(case["accepted"], final)
    check.assertEqual(case["responses"][seq].data["answers"]["amount"], "30")
    check.assertEqual(reviews.pending_tasks(key), [])
    for cut in (seq, unit.sequence, partial.evidence_sequence, price.sequence, current.evidence_sequence):
        check.assertEqual(set(trial_leaves(key, until=cut)), {"P30"})
    for task in (original, partial, current):
        check.assertEqual(reviews.pending_tasks(key, until=task.evidence_sequence), [task])
        check_quote_progress(key, manager, task.evidence_sequence)
    check_quote_progress(key, manager, final.sequence, validated=True)
    check.assertEqual(set(trial_leaves(key, until=final.sequence)), {"P17", "P23", "P30"})
    check.assertEqual(ayuda.availability(key)["P31"]["missing"], ["P30"])


def check_partial_history(manager, admin, accepted):
    """Reconstruir los permisos de cada corte aun con un índice de solicitudes posterior."""
    from django.contrib.auth import get_user_model
    from pruebas.observatorio_case import board, one
    from servidor.administracion.observatorio import overview
    from servidor.agentes.mercado import trial_leaves
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import depend, snapshot

    key = accepted.project_id
    rows = timeline(key)
    start = rows.filter(kind="tree.requires").last().sequence
    opened = rows.get(kind="help.request").sequence
    response = accepted.data["response_sequence"]
    selection = rows.get(kind="validation.selection").sequence
    private = ayuda.request_help(key, accepted.event_id, actor_id="Vega", request_id="H997", category="datos",
                                 attempts="Consultar el contrato", need="Anexo privado", action="Aportar el anexo",
                                 responsible="Equipo de contratos")
    waiting = ayuda.requests(key)
    scope = dict(expected=private.sequence, request_uid=str(private.pk))
    excerpts = ("Anexo ficticio de la sala.", "Tarifa válida en 2030.")
    answer = ayuda.respond_private(key, "H997", **scope, user=admin, token=str(uuid4()), response=" ".join(excerpts))
    reviewer = get_user_model().objects.create_superuser(username="revisora-anexo", password=None)
    scope.update(user=reviewer, response_uid=str(answer.pk), response_sequence=answer.sequence)
    checked = ayuda.verify(key, "H997", **scope, accepted=True, consumers=[], reason="Anexo comprobado.",
                           excerpts=excerpts)
    grant = ayuda.extend_private(key, "H997", **scope, consumers=["P31"], reason="Comparar alternativas.")
    depend(key, consumer="P30", prerequisite="P17", actor_id="Sol", reason="El descuento depende de la tarifa")
    all_cases = ayuda.requests(key)
    saved = list(rows.values())
    for cut, pending, annual in (
        (start, None, False), (opened, "H04", False), (response, "H04", False),
        (selection, "H04", False), (accepted.sequence, None, True), (private.sequence, "H997", False),
        (checked.sequence, None, True), (grant.sequence, None, True),
    ):
        graph = snapshot(key, until=cut)
        status = ayuda.availability(key, graph=graph)
        activity = overview(key, user=admin, since=start, until=cut)
        check.assertEqual(activity["requests"], [pending] if pending else [])
        check.assertEqual({q for q, data in status.items() if data["requests"]},
                          {"P1", "P17", "P23", "P31"} if pending else set())
        missing = {"P31": ["P30"] if cut >= grant.sequence else ["P17", "P30"]}
        if not annual:
            missing["P23"] = ["P17"]
        check.assertEqual({item["question"]: item["missing"] for item in activity["blocked"]}, missing)
        leaves = {"P30"} if pending else {"P17", "P30"}
        if annual:
            leaves.add("P23")
        check.assertEqual(set(trial_leaves(key, until=cut, graph=graph)), leaves)
        approved = cut >= accepted.sequence
        check.assertEqual(ayuda.authorized_consumers(graph, all_cases["H04"]), {"P23"} if approved else set())
        check.assertEqual(ayuda.authorized_consumers(graph, all_cases["H997"]),
                          {"P31"} if cut >= grant.sequence else set())
        uses = ayuda.contribution_uses(graph, all_cases, accepted)
        check.assertEqual([(item["question"], item["ready"]) for item in uses], [("P23", annual)] if approved else [])
        if cut == accepted.sequence:
            check.assertEqual(ayuda.contribution_uses(graph, waiting, accepted), uses)
        if pending == "H04":
            _, calls = ayuda.tree_availability(graph, {"P17": ["P23", "P31", "P23", "P30"]})
            check.assertEqual(calls[0].impact, [("P23", []), ("P31", ["P30"])])
        for lang, label, permission in (("es", "Respuesta validada", "Uso autorizado"),
                                        ("en", "Response validated", "Use authorized")):
            page = manager.get(f"/gestion/p/{key}/", dict(desde=start, hasta=cut), HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual(page.status_code, 200)
            _, panel = board(page.content.decode())
            check.assertEqual(label in str(one(panel, f"hito-{accepted.sequence}")), approved)
            check.assertEqual(permission in str(one(panel, f"hito-{grant.sequence}")), cut >= grant.sequence)
            check.assertNotIn("P30 → P17", str(panel))
            if cut < opened:
                check.assertNotIn("H04", str(panel))
            if not approved:
                check.assertNotIn("Tras validar H04" if lang == "es" else "After validating H04", str(panel))
    check.assertEqual(list(rows.values()), saved)


def check_branch_uses(manager, admin):
    """Un dictamen de H04, dos permisos posibles y el descuento aún pendiente."""
    from pruebas.ayuda_rama_case import check_waiting
    from pruebas.observatorio_case import approve_quote, board, check_usage, counts, one
    from pruebas.salas import sample
    from servidor.agentes.mercado import trial_leaves
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot

    project = sample(admin, waiting=True)
    key = project.pk
    rows = timeline(key)
    before = rows.last().sequence
    check.assertEqual(set(trial_leaves(key, until=before)), {"P30"})
    visitor = client()
    path = f"/p/{key}/"

    def detail(q, lang, cut):
        page = visitor.get(path, dict(pregunta=q, corte=cut), HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual((page.status_code, page.headers["Content-Language"]), (200, lang))
        return one(parse_html(page.content.decode()), "ficha")

    # El mismo total de permisos da resultados distintos según la rama autorizada.
    for uses in ((), ("P23",), ("P31",), ("P23", "P31")):
        with transaction.atomic():
            accepted = approve_quote(project, uses=uses)
            graph = snapshot(key)
            case = ayuda.requests(key)["H04"]
            check.assertEqual(case["accepted"], accepted)
            check.assertEqual(ayuda.authorized_consumers(graph, case), set(uses))
            available = ayuda.availability(key, graph=graph)
            annual = "P23" in uses
            check.assertEqual(available["P23"]["missing"], [] if annual else ["P17"])
            check.assertCountEqual(available["P31"]["missing"], ["P30"] if "P31" in uses else ["P17", "P30"])
            check.assertFalse(any(item["requests"] for item in available.values()))
            check.assertEqual(set(trial_leaves(key, until=graph.cut)),
                              {"P17", "P30", "P23"} if annual else {"P17", "P30"})
            for lang, granted, pending, waiting, ready in (
                ("es", "Uso autorizado", "Uso pendiente de autorización", "Espera a", "Puede avanzar"),
                ("en", "Use authorized", "Use awaiting authorization", "Waiting for", "Can proceed"),
            ):
                page = manager.get("/gestion" + path, {"hasta": graph.cut}, HTTP_ACCEPT_LANGUAGE=lang)
                check.assertEqual((page.status_code, page.headers["Content-Language"]), (200, lang))
                _, section = board(page.content.decode())
                counts(section, (5, 0, 1 if annual else 2, 0))
                cause = one(section, "causa-P17")
                check_usage(cause, lang, len(uses), 2)
                summary, = elements(cause, "strong", **{"class": "obs-good"})
                origin = detail("P17", lang, graph.cut)
                check.assertIn("H04 · " + summary.children[0], origin)
                check.assertIn("Validar el aporte no cierra la pregunta." if lang == "es" else
                               "Validating the contribution does not resolve the question.", origin)
                check.assertNotIn("[+]", origin)
                for branch in elements(cause, "section"):
                    q = dict(branch.attributes)["data-question"]
                    label = granted if q in uses else pending
                    check.assertIn(f"{q} · {label}", origin)
                    check.assertEqual(granted in branch, q in uses)
                    check.assertEqual(ready in branch, q == "P23" and annual)
                    check.assertEqual("P30" in str(branch), q == "P31")
                    sheet = detail(q, lang, graph.cut)
                    check.assertIn("H04 · " + label, sheet)
                    check_waiting(sheet, waiting, ["P30"] if q == "P31" else [])
                    check.assertEqual("[#]" in sheet, not (q == "P23" and annual))
                    check.assertNotIn("[+]", sheet)
                    check.assertNotIn("#solicitud-H04", str(sheet))
            check.assertEqual(rows.last(), accepted)
            check.assertFalse(rows.filter(kind__in=("closure.proposal", "closure.verdict")).exists())
            if uses == ("P23",):
                check_partial_history(manager, admin, accepted)
            transaction.set_rollback(True)
    check.assertEqual(rows.last().sequence, before)
    print("H04 · 0/2, 1/2 en cada rama y 2/2 · P31 espera a P30 · ES/EN")
