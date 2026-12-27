"""T011/T015/T042. Solicitud compartida, cotizaciones y seguimiento sin cuenta."""

from pathlib import Path
import sys
from uuid import uuid4

from django.db import connection
from django.core.exceptions import PermissionDenied
from django.test.html import parse_html

from pruebas.cotizacion_case import (
    check_branch_uses, documented_request, incomplete_quote, open_quote, paused_route, quote_tracking,
)
from pruebas.ficha_ayuda import (actions, card as private_card, check_declined, check_validated,
                                 conflict as private_conflict)
from pruebas.graph_case import shared
from pruebas.idioma_case import elements
from pruebas.portal_case import administrator, check, client, setup, submit
from pruebas.salas import QUOTE_EFFECTS
from pruebas.source_case import clarification_form
from pruebas.structure_case import split_example


def clarify_shift(author, manager, project, url, response, path, entry):
    from servidor.administracion.models import Project, PublicSource, SourceAuthor
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.ayuda import requests, verify

    records = timeline(project.pk)
    endpoint = path + "completar/"
    panel = f"/gestion/p/{project.pk}/"
    previous = actions(private_card(manager, panel, "H04"))["review"]
    request = dict(actor_id="Iris", response_sequence=entry.sequence, accepted=False, consumers=[],
                   reason="¿Cuántas horas dura el turno?", excerpt_values={"duration": "2,5"})
    no_request = dict(review=str(entry.pk), answer_duration="2,5")
    check.assertEqual(submit(author, endpoint, no_request).status_code, 409)
    for fields in ([], ["duration", "duration"], ["status"], ["answer_duration"], ["precision"]):
        with check.assertRaises(ValueError):
            verify(project.pk, "H04", pending_fields=fields, **request)
    question = verify(project.pk, "H04", pending_fields=["duration"], **request)
    current = private_card(manager, panel, "H04")
    check.assertIn("Autor del aporte", str(current))
    check.assertIn("Debe actuar ahora", str(current))
    check.assertEqual(verify(project.pk, "H04", pending_fields=["duration"], **request).pk, question.pk)
    original = list(PublicSource.objects.order_by("pk").values())
    records_before = list(records.values())
    page = author.get(path)
    review = clarification_form(page, path, ["answer_duration"])
    check.assertEqual(review, str(question.pk))
    form, = elements(parse_html(page.content.decode()), "form", id="clarification")
    note, = elements(form, "p", id="discrepancy_duration")
    check.assertIn("En el formulario indicaste 2 horas y en el extracto figuran 2,5. "
                   "Comprueba la cotización e indica cuánto dura el turno.", note)
    field, = elements(form, "textarea", name="answer_duration")
    check.assertFalse(field.children)
    check.assertEqual(dict(field.attributes)["aria-describedby"], "discrepancy_duration")
    for label in ("Necesitamos una aclaración", "P17 · Versión 1", "COMPLETAR MI APORTE",
                  "Duración del turno en horas", request["reason"]):
        check.assertIn(label, page.content.decode())
    data = dict(review=review, answer_duration="2,5")
    visitor = client()
    visitor.get(url)
    # Reenviar toda la evidencia pública desde otra sesión recupera solo la lectura.
    check.assertEqual(submit(visitor, url, response).url, path)
    for browser in (visitor, manager):
        for language in ("es", "en"):
            html = browser.get(path, HTTP_ACCEPT_LANGUAGE=language).content.decode()
            check.assertIn(request["reason"], html)
            check.assertIn("En el formulario figura «2» y en el extracto, «2,5»." if language == "es" else
                           "The form says “2” and the excerpt says “2.5”.", html)
            for private in ('id="clarification"', 'name="answer_duration"', endpoint, review, "MotivoReservado"):
                check.assertNotIn(private, html)
        check.assertEqual(submit(browser, path, data).status_code, 405)
        check.assertEqual(browser.get(endpoint).status_code, 405)
        check.assertEqual(submit(browser, endpoint, data).status_code, 403)
        check.assertEqual(submit(browser, endpoint, dict(data, language="en")).status_code, 403)
    check.assertEqual(SourceAuthor.objects.filter(source_id=entry.data["source_id"]).count(), 1)
    projects = list(Project.objects.values())
    for browser in (visitor, author):
        for target in ("/nueva/", "/gestion" + path, f"/gestion/p/{project.pk}/"):
            forged = dict(data, action="pause", daily_founder_tokens=1, is_superuser=True)
            check.assertEqual(submit(browser, target, forged).status_code, 403)
    check.assertEqual(list(Project.objects.values()), projects)
    check.assertEqual(list(records.values()), records_before)
    # Sin CSRF también se rechaza al autor. Los intentos anteriores sí lo incluían.
    check.assertEqual(author.post(endpoint, data).status_code, 403)
    changed = dict(response, answer_duration="2,5")
    check.assertEqual(submit(author, url, changed).status_code, 400)
    for extra in (dict(answer_amount="0"), dict(credit_mode="named"), dict(status="referred"),
                  dict(citation="Otra"), dict(answer_billing_rule="Otro"), dict(review=[review, review]),
                  dict(answer_duration=["2,5", "2,5"]), dict(language=["en", "es"]), dict(language="fr")):
        check.assertEqual(submit(author, endpoint, dict(data, **extra)).status_code, 400)
    for invalid in ("0", "-1", "", "2 h", "2,000.5", "2" * 33):
        refusal = submit(author, endpoint, dict(data, answer_duration=invalid))
        check.assertEqual(refusal.status_code, 400)
        check.assertIn('aria-describedby="error_duration discrepancy_duration"', refusal.content.decode())
    english = submit(author, endpoint, dict(data, language="en", retry="1"))
    check.assertEqual(english.status_code, 200)
    check.assertEqual(clarification_form(english, path, ["answer_duration"]), review)
    for text in ("COMPLETE MY CONTRIBUTION", "P17 · Version 1", "2,5</textarea>", response["citation"],
                 "You entered 2 hours in the form, but the excerpt says 2.5. "
                 "Check the quote and tell us how long a session lasts."):
        check.assertIn(text, english.content.decode())
    check.assertNotIn('role="alert"', english.content.decode())
    spanish = submit(author, endpoint, dict(data, language="es"))
    check.assertEqual(clarification_form(spanish, path, ["answer_duration"]), review)
    check.assertEqual(list(records.values()), records_before)
    for duration in ("2,5", "2,5", "2.50"):
        check.assertEqual(submit(author, endpoint, dict(data, answer_duration=duration)).url, path)
    check.assertEqual(submit(author, endpoint, dict(data, answer_duration="4")).status_code, 409)
    clarification = records.get(kind="help.clarification")
    # La acción vuelve a estar disponible, pero ahora verifica otra evidencia.
    old = dict(previous, action="review", reason="Motivo de la versión anterior")
    updated = private_conflict(manager, panel + "ayuda/H04/", old, "Aclaración recibida", kept=False)
    check.assertEqual(actions(updated)["review"]["evidence_sequence"], str(clarification.sequence))
    check.assertEqual(records.last(), clarification)
    check.assertEqual(clarification.data, dict(source_id=entry.data["source_id"], request_id="H04",
                      response_sequence=entry.sequence, review_id=review, answers={"duration": "2,5"}))
    check.assertEqual(list(records.values())[:-1], records_before)
    check.assertEqual(list(PublicSource.objects.order_by("pk").values()), original)
    receipt = visitor.get(path).content.decode()
    check.assertNotIn('id="clarification"', receipt)
    check.assertFalse(any(elements(parse_html(receipt), "p", **{"class": "source-discrepancy"})))
    check.assertIn("En espera de verificación", receipt)
    history, = elements(parse_html(receipt), "ol")
    check.assertEqual(len(list(elements(history, "time"))), 3)
    check.assertIn("Duración del turno en horas · 2,5", str(history))
    check.assertIn("Autor del aporte", str(history))
    check.assertEqual(requests(project.pk, until=question.sequence)["H04"]["reviews"][entry.sequence], question)
    case = requests(project.pk)["H04"]
    check.assertIsNone(case["accepted"])
    check.assertNotIn(entry.sequence, case["reviews"])
    check.assertEqual(case["responses"][entry.sequence].data["answers"]["duration"], "2")
    check.assertEqual(case["current_answers"][entry.sequence]["duration"], "2,5")
    return question, clarification, data


def exercise():
    from pruebas.navigation_case import FORECAST
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.ayuda import availability, request_help, respond, verify
    from servidor.investigacion.navegacion import navigation
    from servidor.investigacion.rondas import propose, public_round
    from servidor.investigacion.queue import accept_delivery, claim

    from servidor.administracion.models import PublicSource
    from servidor.investigacion.ayuda import requests

    owner, admin = administrator()
    project = activate(user=admin, question="¿Cuánto cuesta utilizar la sala?")
    key = project.pk
    split = split_example(project)
    events = {item["question_id"]: item["event_id"] for item in split.data["children"]}
    links = shared(project)
    records = timeline(key)

    def question_states():
        return {row["question_id"]: (row["event_id"], row["state"], row["symbol"], row["result"])
                for row in navigation(project, {})["rows"]}

    baseline = question_states()
    check.assertEqual(baseline["P17"], (events["P17"], "pending", "[ ]", None))
    details = dict(category="datos", public=True, attempts="Catálogo de la sede y tarifario publicado.",
                   need="una cotización con la tarifa vigente de la sala 17.", responsible="Responsable del proyecto",
                   action="Indica la fecha de la cotización, la moneda, la unidad y los servicios incluidos.")
    original = request_help(key, events["P17"], actor_id="Vega", request_id="H04", form_id="quote-v1",
                            forecast_summary=FORECAST["es"], branch_effects=QUOTE_EFFECTS, **details)
    for effects in ({}, {"P23": ""}, {"P31": "Otra previsión"}, {"P23": "x" * 301}):
        with check.assertRaises(ValueError):
            request_help(key, events["P17"], actor_id="Vega", request_id="H04",
                         branch_effects=effects, **details)
    for public in (True, False):
        with check.assertRaises(ValueError):
            request_help(key, events["P17"], actor_id="Vega", request_id="H99", branch_effects={"P30": "Otro"},
                         **dict(details, public=public, need="Otra petición"))
    count = records.count()
    for invalid in (" ", "Otro efecto", "x" * 601):
        with check.assertRaises(ValueError):
            request_help(key, events["P17"], actor_id="Vega", request_id="H04", form_id="quote-v1",
                         forecast_summary=invalid, **details)
    with check.assertRaises(ValueError):
        request_help(key, events["P17"], actor_id="Vega", request_id="H99", forecast_summary=FORECAST["es"],
                     **dict(details, public=False, need="Otro dato"))
    repeated = request_help(key, events["P17"], actor_id="Lira", request_id="H05",
                            **dict(details, need="  UNA COTIZACIÓN con la TARIFA   vigente de la sala 17.  "))
    check.assertEqual(repeated.pk, original.pk)
    check.assertEqual(repeated.data["form_id"], "quote-v1")
    # Omitir el formato reutiliza la petición. Pedir otro expresamente es incompatible.
    for uid in ("H04", "H05"):
        with check.assertRaises(ValueError):
            request_help(key, events["P17"], actor_id="Lira", request_id=uid, form_id="document-v1", **details)
    check.assertEqual(records.count(), count)
    check.assertEqual(question_states(), baseline)
    check.assertEqual(original.event_id, events["P17"])
    check.assertEqual(availability(key, until=links.sequence)["P17"]["requests"], [])
    tasks = {q: accept_delivery(agent_id="Vega", event_id=events[q], delivery_id=q,
                                content="Revisar importe", tokens=20).task_id for q in ("P23", "P31", "P30")}
    for q in ("P23", "P31"):
        with check.assertRaises(PermissionDenied):
            claim(tasks[q], worker_id="costes")
    check.assertIsNotNone(claim(tasks["P30"], worker_id="descuentos"))

    def waiting(until=None):
        view = availability(key, until=until)
        for question in ("P17", "P23", "P31"):
            check.assertEqual(view[question]["requests"], ["H04"])
            check.assertFalse(view[question]["ready"])
        check.assertEqual(view["P23"]["missing"], ["P17"])
        check.assertCountEqual(view["P31"]["missing"], ["P17", "P30"])
        check.assertEqual(view["P30"]["requests"], [])
        check.assertTrue(view["P30"]["ready"])

    quote = dict(origin="Oficina de la sede", issued_on="2030-01-15", validity="2030", amount="15",
                 currency="EUR", billing_unit="hour", services="Limpieza")

    def contribution(text):
        source = submit_source(project_id=key, event_id=events["P17"], contribution_id=uuid4(),
                               citation="Oficina de la sede, cotización ficticia", passage=text)
        check.assertEqual(source.event_id, original.event_id)
        with check.assertRaises(ValueError):
            respond(key, "H04", source_id=str(source.pk))
        # Un formulario completo no garantiza que la fuente respalde lo declarado.
        return respond(key, "H04", source_id=str(source.pk), answers=quote)

    for q in ("P23", "P31"):
        check.assertEqual(baseline[q], (events[q], "blocked", "[#]", None))
    path = f"/p/{key}/"
    panel = f"/gestion/p/{key}/"
    endpoint = panel + "ayuda/H04/"
    guest = client()
    page = guest.get(path).content.decode()
    check.assertIn("Disponibilidad en vivo", page)
    check.assertEqual(page.count("[H] · H04 · P17"), 1)
    card, = elements(parse_html(page), "article", id="solicitud-H04")
    check.assertIn("Necesitamos que un investigador humano aporte " + details["need"], card)
    check.assertIn(details["action"], card)
    check.assertIn(details["attempts"], card)
    check.assertIn(FORECAST["es"], card)
    check.assertNotIn("1 de 2 podría avanzar.", card)
    impact, = elements(card, **{"class": "request-impact"})
    messages = (("P23", "Podría avanzar con este aporte."), ("P31", "Seguiría esperando a"))
    for row, (q, message) in zip(elements(impact, "li"), messages, strict=True):
        link = next(elements(row, "a"))
        check.assertEqual(link.children, [q])
        forecast, = elements(row, **{"class": "forecast"})
        check.assertIn(message, forecast)
        check.assertEqual([a.children for a in elements(forecast, "a")], [["P30"]] if q == "P31" else [])
        check.assertIn(q + " · v1", guest.get(path + dict(link.attributes)["href"]).content.decode())
    check.assertEqual(question_states(), baseline)

    english = client().get(path, HTTP_ACCEPT_LANGUAGE="en").content.decode()
    for label in (FORECAST["en"], "Would still wait for", "Live availability"):
        check.assertIn(label, english)

    decision = dict(sequence=original.sequence, request_uid=str(original.pk), revision=original.sequence,
                    action="delegate", responsible="EquipoReservado", reason="MotivoReservado", actor_id="Falso")
    check.assertEqual(submit(guest, endpoint, decision).status_code, 403)
    for invalid in (dict(responsible=" "), dict(request_uid=str(uuid4())), dict(action="decline", reason=" ")):
        check.assertEqual(submit(owner, endpoint, dict(decision, **invalid)).status_code, 400)
    for action in ("delegate", "alternatives", "detail", "decline"):
        panel_html = owner.get(panel).content.decode()
        check.assertIn(f'name="revision" value="{decision["revision"]}"', panel_html)
        decision["action"] = action
        for _ in range(2):
            check.assertEqual(submit(owner, endpoint, decision).status_code, 302)
        row = records.last()
        check.assertEqual(row.actor_id, f"admin-{admin.pk}")
        check.assertEqual(row.kind, "help.management")
        check.assertEqual(guest.get(path, {"corte": row.sequence}).status_code, 404)
        private_conflict(owner, endpoint, dict(decision, reason="Cambio"), kept=action != "decline")
        decision["revision"] = row.sequence
        waiting()
    connection.close()
    case = requests(key)["H04"]
    check.assertEqual(len(case["decisions"]), 4)
    check.assertIsNone(case["responsible"])
    check.assertEqual(case["decisions"][1].data["responsible"], "EquipoReservado")
    stale = dict(decision, action="delegate", revision=original.sequence)
    check.assertEqual(submit(owner, endpoint, stale).status_code, 409)
    check.assertEqual(records.last().sequence, decision["revision"])
    check_declined(owner, panel, path, original, guest)
    for view in ("arbol", "mapa", "lista", "red"):
        html = guest.get(path, {"vista": view, "historial": "todo"}).content.decode()
        check.assertNotIn("Reservado", html)
        check.assertEqual(html.count("[H] · H04 · P17"), 1)
    waiting()
    partial = contribution("Sala 17, importe 15. Pendiente precisar la unidad.")
    waiting()
    insufficient = verify(key, "H04", actor_id="Iris", response_sequence=partial.sequence,
                          accepted=False, reason="Faltan fecha, moneda, unidad y servicios.", consumers=[])
    waiting()

    # P30 registra trabajo efectivo durante la espera. Su propuesta deja abierto el descuento.
    discount = propose(key, events["P30"], actor_id="Nara", proposal={
        "general_objective": "Identificar descuentos aplicables a la sala.",
        "specific_objectives": ["Comprobar cuándo se aplica la tarifa reducida."],
        "assumptions": [], "sources": ["Catálogo ficticio de descuentos"],
    })
    check.assertGreater(discount.sequence, insufficient.sequence)
    check.assertEqual(public_round(key, events["P30"])["count"], 1)
    waiting()

    url = f"/p/{key}/ayuda/H04/{events['P17']}/"
    doc = parse_html(guest.get(path).content.decode())
    # La gestión, el aporte insuficiente y su rechazo no generan más solicitudes.
    card, = elements(doc, "article", id="solicitud-H04")
    metrics, = elements(doc, **{"class": "metrics"})
    check.assertIn("1 solicitud", metrics)
    support, = elements(card, "a", href=url)
    check.assertEqual(support.children, ["APOYAR"])
    check.assertEqual(guest.get(url.replace("/H04/", "/H05/")).status_code, 404)
    form = guest.get(dict(support.attributes)["href"])
    check.assertEqual(form.status_code, 200)
    check.assertIn("tarifario publicado", form.content.decode())
    beneficiaries, = elements(parse_html(form.content.decode()), **{"class": "request-impact"})
    check.assertEqual([link.children for link in elements(beneficiaries, "a")], [["P23"], ["P31"], ["P30"]])
    token, = elements(parse_html(form.content.decode()), "input", name="contribution_id")
    check.assertEqual(guest.get(url.replace(events["P17"], events["P23"])).status_code, 404)
    response = dict(contribution_id=dict(token.attributes)["value"],
                    citation="https://campus.example.org/cotizaciones/C-17.pdf",
                    passage="Sala 17. Emitida el 2030-01-15, vigente en 2030. "
                            "Turno de 2,5 horas por 30 EUR, limpieza incluida. "
                            "Reserva de una hora por separado a 15 EUR.",
                    **{"answer_" + name: value for name, value in quote.items()})
    before_response = question_states()
    incomplete = submit(guest, url, dict(response, answer_billing_unit="shift"))
    check.assertEqual(incomplete.status_code, 400)
    for field in ("duration", "billing_rule"):
        check.assertIn(f'id="error_{field}"', incomplete.content.decode())
    # Pasar a cobro por hora no debe publicar las condiciones del turno anterior.
    for extra in (dict(answer_duration="2"), dict(answer_billing_rule="Turno completo"),
                  dict(answer_duration="abc", answer_billing_rule="Tarifa por turno")):
        refused = submit(guest, url, dict(response, **extra))
        check.assertEqual(refused.status_code, 400)
        for name in extra:
            check.assertIn(f'href="#{name}"', refused.content.decode())
        check.assertIn("Deja este campo vacío si se cobra por hora.", refused.content.decode())
    check.assertFalse(PublicSource.objects.filter(pk=response["contribution_id"]).exists())
    check.assertEqual(records.last().pk, discount.pk)
    waiting()
    response.update(answer_billing_unit="shift", answer_duration="2", answer_amount="30",
                    answer_billing_rule="Se puede reservar una hora por 15 EUR.")
    tracking = submit(guest, url, response).url
    check.assertEqual(question_states(), before_response)
    complete = records.filter(kind="help.response").last()
    check.assertIn("En espera de verificación", guest.get(tracking).content.decode())
    # Ni siquiera un envío directo al formulario privado debe evaluar H04 pública.
    private = dict(sequence=original.sequence, request_uid=str(original.pk),
                   response_uid=str(complete.pk), response_sequence=complete.sequence,
                   consumers=["P23"], reason="Motivo reservado del panel")
    for action in ("accept", "reject"):
        check.assertEqual(submit(owner, endpoint, dict(private, action=action)).status_code, 400)
    pending = guest.get(tracking).content.decode()
    check.assertIn("En espera de verificación", pending)
    check.assertNotIn(private["reason"], pending)
    waiting()
    question, clarification, replay = clarify_shift(guest, owner, project, url, response, tracking, complete)
    waiting()
    review = dict(response_sequence=complete.sequence, accepted=True, consumers=["P23", "P31"])
    reason = ("La aclaración coincide con la cotización. El turno de 2,5 horas cuesta 30 EUR "
              "(12 EUR por hora de uso). Reservar una sola hora cuesta 15 EUR.")
    with check.assertRaises(ValueError):
        verify(key, "H04", actor_id="Iris", reason=reason, **review)
    review["clarification_sequence"] = clarification.sequence
    review["excerpts"] = ("Sala 17. Emitida el 2030-01-15, vigente en 2030.",
                          "Turno de 2,5 horas por 30 EUR, limpieza incluida. Reserva de una hora por separado a 15 EUR.")
    with check.assertRaises(ValueError):
        verify(key, "H04", actor_id="Iris", reason=reason, **dict(review, consumers=["P23", "P30"]))
    waiting()
    for actor, note, error in ((None, reason, ValueError), ("Iris", " ", ValueError),
                               ("Vega", reason, PermissionDenied), ("visitante", reason, PermissionDenied)):
        with check.assertRaises(error):
            verify(key, "H04", actor_id=actor, reason=note, **review)
        check.assertEqual(records.last().pk, clarification.pk)
    before_review = list(records.values())
    sources = list(PublicSource.objects.order_by("pk").values())
    accepted = verify(key, "H04", actor_id="Iris", reason=reason, **review)
    repeated = verify(key, "H04", actor_id="Iris", reason=reason, **review)
    check.assertEqual(repeated.pk, accepted.pk)
    check.assertEqual(records.last().pk, accepted.pk)
    connection.close()
    check.assertEqual(submit(guest, tracking + "completar/", replay).url, tracking)
    check.assertEqual(records.last().pk, accepted.pk)
    check.assertEqual(accepted.data["clarification_sequence"], clarification.sequence)
    check.assertEqual(accepted.data["evidence_sequence"], clarification.sequence)
    check.assertEqual(accepted.data["source_id"], complete.data["source_id"])
    check_validated(owner, panel, path, url)
    check.assertEqual(accepted.data["checks"][1]["excerpt"], review["excerpts"][1])
    check.assertEqual(list(records.values())[:-1], before_review)
    check.assertEqual(list(PublicSource.objects.order_by("pk").values()), sources)
    case = requests(key)["H04"]
    check.assertEqual(case["responses"][complete.sequence].data["answers"]["duration"], "2")
    check.assertEqual(case["current_answers"][complete.sequence]["duration"], "2,5")
    history, = elements(parse_html(guest.get(tracking).content.decode()), "ol")
    check.assertEqual(len(list(elements(history, "time"))), 4)
    check.assertIn("Duración del turno en horas · 2,5", str(history))
    check.assertIn(reason, str(history))
    check.assertIn("Insumo validado", client().get(tracking).content.decode())
    check.assertEqual(guest.get(url).status_code, 404)
    check.assertNotIn(url, guest.get(f"/p/{key}/").content.decode())
    check.assertEqual(submit(guest, url, response).url, tracking)
    check.assertNotIn("Reservado", guest.get(tracking).content.decode())
    count = PublicSource.objects.count()
    late = dict(response, contribution_id=str(uuid4()), passage="Otra tarifa <ficticia>.")
    for fields, status, message in (
        (late, 400, "La petición ya fue atendida"),
        (dict(late, language="en"), 404, "This request has already been handled"),
        (dict(late, language="es"), 404, "La petición ya fue atendida"),
    ):
        refusal = submit(guest, url, fields)
        check.assertEqual(refusal.status_code, status)
        html = refusal.content.decode()
        check.assertIn(message, html)
        check.assertIn("Otra tarifa &lt;ficticia&gt;.", html)
        check.assertIn("2030-01-15", html)
        check.assertIn("Limpieza", html)
        check.assertNotIn("#solicitud-H04", html)
        check.assertNotIn('class="request-message"', html)
        draft, = elements(parse_html(html), "form", id="contribution")
        check.assertFalse(any(elements(draft, "button")))
        check.assertFalse(any(elements(draft, "input", name="contribution_id")))
        for name in ("citation", "passage"):
            field, = elements(draft, "textarea", name=name)
            check.assertIn("readonly", dict(field.attributes))
        check.assertEqual(records.last().pk, accepted.pk)
    check.assertEqual(PublicSource.objects.count(), count)
    decision["revision"] = accepted.sequence
    check.assertEqual(submit(owner, endpoint, decision).status_code, 400)
    history = guest.get(path, {"corte": original.sequence}).content.decode()
    check.assertIn("Preguntas que dependen de este dato (2)", history)
    check.assertNotIn("Disponibilidad en vivo", history)
    check.assertNotIn("APOYAR", history)
    check.assertNotIn(url, history)
    check.assertNotIn("Reservado", history)
    impact, = elements(parse_html(history), **{"class": "request-impact"})
    for q, anchor in zip(("P23", "P31", "P30"), elements(impact, "a"), strict=True):
        check.assertEqual(anchor.children, [q])
        link = dict(anchor.attributes)["href"]
        check.assertIn(f"corte={original.sequence}", link)
        check.assertIn(q + " · v1", guest.get(path + link).content.decode())
    check.assertIsNotNone(claim(tasks["P23"], worker_id="costes"))
    with check.assertRaises(PermissionDenied):
        claim(tasks["P31"], worker_id="costes")
    for cut in (original, partial, insufficient, discount, complete, question, clarification):
        waiting(until=cut.sequence)

    view = availability(key, until=accepted.sequence)
    for question in ("P17", "P23", "P31"):
        check.assertEqual(view[question]["requests"], [])
    check.assertTrue(view["P23"]["ready"])
    check.assertEqual(view["P23"]["missing"], [])
    check.assertFalse(view["P31"]["ready"])
    check.assertEqual(view["P31"]["missing"], ["P30"])
    # La disponibilidad cambia, pero la validación del insumo no dicta un resultado científico.
    after = question_states()
    check.assertEqual(after["P31"], baseline["P31"])
    check.assertEqual(after["P17"], baseline["P17"])
    check.assertEqual(after["P23"], (events["P23"], "pending", "[ ]", None))

    annual = propose(key, events["P23"], actor_id="Vega", proposal={
        "general_objective": "Estimar el coste anual de las reservas individuales de una hora a 15 EUR.",
        "specific_objectives": ["Precisar las horas previstas para 2030."],
        "assumptions": ["Se reserva una hora cada vez, sin contratar el turno completo."],
        "sources": ["Cotización de la sala 17"],
    })
    check.assertGreater(annual.sequence, accepted.sequence)
    check.assertEqual(public_round(key, events["P23"])["count"], 1)
    check.assertEqual(availability(key)["P31"]["missing"], ["P30"])
    # P31 ya puede usar P17, pero el descuento de P30 es todavía una previsión.
    request_help(key, events["P30"], actor_id="Vega", request_id="H07",
                 **dict(details, need="las condiciones de P30 <ensayo>."))
    for locale, usable, pending in (("es", "Ya puede usar el dato de P17", "Espera a P30"),
                                    ("en", "Can already use data from P17", "Waiting for P30")):
        for target in (path, f"{path}ayuda/H07/{events['P30']}/"):
            doc = parse_html(client().get(target, HTTP_ACCEPT_LANGUAGE=locale).content.decode())
            impact, = elements(doc, **{"class": "request-impact"})
            present, = elements(impact, **{"class": "inline present"})
            forecast, = elements(impact, **{"class": "forecast"})
            check.assertIn("P31", impact)
            check.assertIn(usable, present)
            check.assertIn(pending, present)
            check.assertNotIn(usable, forecast)
            check.assertIn("Podría avanzar" if locale == "es" else "Could move forward", forecast)
    # Dos necesidades distintas sobre la misma versión. Atender solo una
    # no basta, aunque la otra no tenga una tarjeta pública.
    second = request_help(key, events["P17"], actor_id="Vega", request_id="H06",
                          **dict(details, need="el recargo por horario."))
    check.assertEqual(second.data["form_id"], "document-v1")
    hidden = request_help(key, events["P17"], actor_id="Vega", request_id="H997",
                          **dict(details, public=False, need="RecargoReservado"))
    for view in ("arbol", "mapa", "lista", "red"):
        html = guest.get(path, {"vista": view, "pregunta": "P17"}).content.decode()
        check.assertNotIn("H997", html)
        check.assertNotIn("Reservado", html)
        doc = parse_html(html)
        card, = elements(doc, id="solicitud-H06")
        check.assertEqual(card.count("[H] · H06 · P17"), 1)
        check.assertIn("0 de 2 podrían avanzar.", card)
        check.assertNotIn("Ya puede usar el dato de P17", doc)
        for forecast, questions in zip(elements(card, **{"class": "forecast"}),
                                       (["P17"], ["P17", "P30"]), strict=True):
            check.assertCountEqual([link.children[0] for link in elements(forecast, "a")], questions)
    check.assertEqual(guest.get(path, {"corte": hidden.sequence}).status_code, 404)
    earlier = guest.get(path, {"corte": second.sequence}).content.decode()
    check.assertIn("Podría avanzar con este aporte.", earlier)
    count, before = records.count(), availability(key)
    check.assertEqual(verify(key, "H04", actor_id="Iris", reason=reason, **review), accepted)
    check.assertEqual(submit(guest, url, response).url, tracking)
    check.assertEqual((records.count(), availability(key)), (count, before))
    annex = submit_source(project_id=key, event_id=events["P17"], contribution_id=uuid4(),
                          citation="https://sede.example/recargos.pdf", passage="2030. Sin recargo por horario.")
    extra = respond(key, "H06", source_id=annex.pk, answers=dict(
        origin="Oficina de la sede", validity="2030", information="Sin recargo"))
    verify(key, "H06", actor_id="Iris", response_sequence=extra.sequence,
           accepted=True, reason="Recargo comprobado.", consumers=["P23", "P31"],
           excerpts=("2030", "Sin recargo por horario."))
    still_waiting = availability(key)
    check.assertEqual(still_waiting["P23"]["missing"], ["P17"])
    check.assertCountEqual(still_waiting["P31"]["missing"], ["P17", "P30"])
    # Dos tarjetas públicas y una necesidad privada. Cada atajo lleva a su propia tarjeta.
    request_help(key, events["P17"], actor_id="Vega", request_id="H08",
                 **dict(details, need="las condiciones de P17 <ensayo>."))
    # Una previsión de espera no sustituye el resultado de la rama.
    with editing(key) as locked:
        append(locked, events["P23"], kind="trial.result", actor_id="muestra",
               reason="A la espera de contrastar la tarifa", data=dict(state="provisional"))
    page = guest.get(path, {"pregunta": "P31", "vista": "mapa", "zoom": "detalle"}).content.decode()
    check.assertNotIn("H997", page)
    check.assertNotIn("<ensayo>", page)
    doc = parse_html(page)
    from pruebas.navigation_case import check_help_alert
    check_help_alert(doc, "2 solicitudes de ayuda humana", "5 preguntas afectadas", target="#ayuda")
    selected, = elements(doc, id="ficha")
    for uid, question in (("H07", "P30"), ("H08", "P17")):
        jump, = elements(selected, "a", href="#solicitud-" + uid)
        check.assertIn("Ver solicitud de ayuda · " + uid, jump)
        card, = elements(doc, "article", id="solicitud-" + uid)
        support, = elements(card, "a", href=f"{path}ayuda/{uid}/{events[question]}/")
        check.assertEqual(support.children, ["APOYAR"])
    shared_card, = elements(doc, id="solicitud-H08")
    impact, = elements(shared_card, **{"class": "request-impact"})
    first, second = elements(impact, "li")
    check.assertIn("P23", first)
    check.assertIn("[P]", first)
    check.assertIn("Resultado provisional", first)
    check.assertIn("P31", second)
    check.assertIn("[#]", second)
    past, = elements(parse_html(guest.get(path, {"corte": original.sequence}).content.decode()),
                     id="solicitud-H04")
    check.assertEqual(len(list(elements(past, "span", **{"class": "blocked flag"}))), 2)
    check.assertNotIn("[P]", past)
    print("H04 única · P30 trabaja durante la espera · P23 avanza · P31 espera a P30")


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    if sys.argv[2:] == ["pausa"]:
        paused_route()
        quote_tracking()
    elif sys.argv[2:] == ["versiones"]:
        owner, admin = administrator()
        documented_request(owner, admin)
        incomplete_quote(admin, owner)
        check_branch_uses(owner, admin)
    else:
        exercise()
