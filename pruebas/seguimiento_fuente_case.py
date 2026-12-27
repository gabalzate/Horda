"""T011 y T015. Resumen y seguimiento de una fuente compartida entre ramas."""

from datetime import datetime

from django.test.html import parse_html

from pruebas.aviso_publico_case import competing_notices, editorial_preview, restored_draft
from pruebas.idioma_case import elements
from pruebas.portal_case import check, client, submit


def summary_box(page):
    original, = elements(page, id="original")
    summary, = elements(original, "aside", id="resumen-fuente")
    return summary


def check_legacy(page, locale):
    original, = elements(page, id="original")
    summary = summary_box(page)
    missing = "Falta el enlace al documento" if locale == "es" else "Document link missing"
    check.assertEqual(str(original).count(missing), 1)
    for label in (missing, "Sin dato validado" if locale == "es" else "No validated data",
                  "Sin usos autorizados" if locale == "es" else "No authorized uses"):
        check.assertIn(label, summary)
    check.assertFalse(any(elements(original, "a", target="_blank")))
    check.assertFalse(any(elements(page, "div", **{"class": "source-validations"})))


def shared_tracking(manager, admin):
    """Los usos de una respuesta y la acción de otra comparten fuente, nunca permisos."""
    from pruebas.revision_aportes_case import receive, reserve
    from pruebas.validacion_aportes_case import CASES
    from servidor.administracion.models import SourceReview, SourceReviewNote
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline

    excerpts = ("Secretaría, primer semestre de 2031.", "Turno de tres horas.")
    key, task, author, path = receive(admin, CASES[0][1], CASES[0][3], " ".join(excerpts))
    rows = timeline(key)
    original = rows.get(kind="help.response")
    accepted = ayuda.verify(key, "H04", response_sequence=task.response_sequence, accepted=True,
                            consumers=["P23", "P31"], reason="Horario confirmado.", excerpts=excerpts,
                            **reserve(key, task, "Iris"))
    check.assertTrue(ayuda.availability(key)["P23"]["ready"])

    def link(case):
        uid, spec, need, answers = case[:4]
        ayuda.request_help(key, original.event_id, actor_id="Vega", public=True, request_id=uid,
                           need=need, attempts="Consulta", action="Comprobar", responsible="Equipo", **spec)
        return ayuda.respond(key, uid, source_id=original.data["source_id"], answers=answers)

    quote = link(CASES[1])
    check.assertEqual(ayuda.availability(key)["P23"]["missing"], ["P17"])
    prompt = ayuda.verify(key, "H12", response_sequence=quote.sequence, accepted=False, consumers=[],
                          actor_id="Luz", pending_fields=["duration"], reason="¿Cuántas horas dura el turno?")
    reader = client()
    for locale, agent, field, waiting, ready in (
        ("es", "Agente revisor 2", "Duración del turno en horas", "En espera de", "Ya se puede usar el aporte"),
        ("en", "Reviewing agent 2", "Length of a booked session in hours", "Waiting for", "can now help answer"),
    ):
        for browser in (author, reader, manager):
            page = parse_html(browser.get(path, HTTP_ACCEPT_LANGUAGE=locale).content.decode())
            verified, waiting_for_reply = elements(summary_box(page), "dl", **{"class": "source-facts"})
            for value in ("H04", "Secretaría", "P23 v1", "P31 v1"):
                check.assertIn(value, verified)
                check.assertNotIn(value, waiting_for_reply)
            for value in ("H12", "Sede Sur", "Sin usos autorizados" if locale == "es" else "No authorized uses"):
                check.assertIn(value, waiting_for_reply)
                check.assertNotIn(value, verified)
            box, = elements(page, "div", **{"class": "source-status"})
            for text in ("H12", agent, prompt.reason, field, "H04", "P23", "P31", waiting + " P17", "P30"):
                check.assertIn(text, str(box))
            check.assertNotIn(ready, str(box))
            check.assertIn("¿Qué coste anual tiene el uso de la sede?", str(box))
            check.assertIn("¿Qué alternativas hay?", str(box))
            check.assertFalse(any(elements(page, "p", **{"class": "source-discrepancy"})))
            check.assertEqual(bool(list(elements(page, "form", id="clarification"))), browser is author)
            check.assertFalse(any(elements(page, "form", id="editorial")))
    reply = dict(review=str(prompt.pk), answer_duration="3")
    check.assertEqual(submit(reader, path + "completar/", reply).status_code, 403)
    check.assertEqual(submit(author, path + "completar/", reply).url, path)
    html = author.get(path).content.decode()
    check.assertNotIn("Solicitud H04 · En espera de verificación", html)
    check.assertIn("<h2>Aclaración recibida</h2>", html)

    # La decisión reservada permite avisar. Una objeción concurrente invalida la vista previa
    # aunque todavía se permita un aviso y no haya cambiado la revisión editorial.
    decision = link(CASES[4])
    check.assertIn("<h2>Se necesita intervención humana</h2>", author.get(path).content.decode())
    preview = editorial_preview(manager, path, status="notice", message="Estamos revisando la reserva.")
    private = "Reunión privada del equipo"
    current = ayuda.requests(key)["H12"]["validations"][quote.sequence]
    opinion = ayuda.verify(key, "H12", response_sequence=quote.sequence, accepted=False, consumers=[],
                           dispute=True, reason="Falta comprobar la sede.", excerpts=excerpts,
                           clarification_sequence=current.evidence_sequence, **reserve(key, current, "Sol"))
    refused = submit(manager, "/gestion" + path, dict(preview, private_reason=private))
    restored_draft(refused, "Estamos revisando la reserva.", private, preview["ticket"], cause="La ficha cambió")
    check.assertFalse(SourceReview.objects.filter(source_id=original.data["source_id"]).exists())
    check.assertFalse(SourceReviewNote.objects.filter(private_reason=private).exists())
    for browser in (author, reader, manager):
        page = browser.get(path).content.decode()
        for hidden in (private, opinion.reason, "operador-Sol", "Estamos revisando la reserva."):
            check.assertNotIn(hidden, page)
        for visible in ("Discrepancia en deliberación", "Se necesita intervención humana", "P23", "P31"):
            check.assertIn(visible, page)
    check.assertEqual(ayuda.requests(key)["H04"]["accepted"], accepted)
    check.assertEqual(rows.last(), opinion)

    # Una gestión privada y un aviso público tienen motivos y efectos independientes.
    case = ayuda.requests(key)["H22"]
    request = case["request"]
    internal = "Detalle de gestión reservado"
    management = ayuda.manage(key, "H22", user=admin, expected=request.sequence, request_uid=str(request.pk),
                              revision=case["revision"], action="intervene", reason=internal,
                              response_sequence=decision.sequence, evidence_sequence=decision.sequence)
    before = ayuda.availability(key)
    message, unpublished = competing_notices(
        manager, admin, path, original.data["source_id"], decision.sequence, internal)
    check.assertEqual(rows.last(), management)
    check.assertEqual(ayuda.availability(key), before)
    cases = ayuda.requests(key)
    check.assertEqual(cases["H04"]["accepted"], accepted)
    check.assertIsNone(cases["H22"]["accepted"])
    for locale in ("es", "en"):
        panel = manager.get(f"/gestion/p/{key}/", HTTP_ACCEPT_LANGUAGE=locale).content.decode()
        check.assertIn(internal, panel)
        for value in (private, *unpublished):
            check.assertNotIn(value, panel)
        version_label = "Versión del aporte" if locale == "es" else "Contribution version"
        target = f"H22 · {version_label} #{decision.sequence}"
        for browser in (author, reader, manager):
            response = browser.get(path, HTTP_ACCEPT_LANGUAGE=locale)
            check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, locale))
            html = response.content.decode()
            page = parse_html(html)
            status, = elements(page, "div", **{"class": "source-status"})
            notice, = elements(status, "div", id="ultimo-aviso")
            check.assertEqual(str(status).count(message), 1)
            check.assertIn(message, notice)
            check.assertEqual([node.children for node in elements(status, "strong")].count([target]), 1)
            check.assertIn("La persona responsable de la solicitud" if locale == "es"
                           else "The person in charge of the request", notice)
            check.assertNotIn("En espera de verificación" if locale == "es" else "Awaiting verification", str(status))
            for hidden in (private, internal, *unpublished, opinion.reason):
                check.assertNotIn(hidden, html)
            history, = elements(page, "ol")
            check.assertEqual(str(history).count(message), 1)
            label = "Objeción" if locale == "es" else "Objection"
            objection, = (row for row in elements(history, "li")
                          if any(title.children == [label] for title in elements(row, "strong")))
            check.assertIn("H12", objection)
            check.assertIn("Agente revisor 3" if locale == "es" else "Reviewing agent 3", str(objection))
            instant, = elements(objection, "time")
            check.assertEqual(datetime.fromisoformat(dict(instant.attributes)["datetime"]), opinion.occurred_at)
