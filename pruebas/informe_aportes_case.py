"""T011 y T042. Consentimiento para el informe desde las vistas 06 y 10."""

from types import SimpleNamespace
from unittest.mock import patch

from django.test.html import parse_html

from pruebas.idioma_case import elements
from pruebas.portal_case import check, client, submit
from servidor.portal import LANGUAGE_COOKIE_NAME


def private_clarifications(admin, author, reader, records, receipts, address):
    """Ni la nota editorial ni la respuesta científica pueden publicar el contacto del informe."""
    from pruebas.source_case import clarification_form, editorial_preview
    from servidor.administracion.fuentes import REPORT_COPY_ERROR, check_public_clarification
    from servidor.administracion.models import PublicSource, SourceClarification
    from servidor.investigacion.ayuda import verify
    from servidor.investigacion.validacion_aportes import DOCUMENT, AnswerError

    (_, free, _), (_, quote, _) = receipts
    source = PublicSource.objects.get(pk=receipts[0][2]["contribution_id"])
    prompt = SimpleNamespace(fields=(DOCUMENT,), unit=None)
    link = "https://sala.example.org/acta?contacto="
    with check.assertRaises(AnswerError) as error:
        check_public_clarification(source, prompt, {"document": link + address.replace("@", "%40")})
    check.assertEqual(error.exception.errors, {"document": REPORT_COPY_ERROR})
    unrelated = {"document": link + "archivo%40example.org"}
    check.assertEqual(check_public_clarification(source, prompt, unrelated), unrelated)
    change = editorial_preview(admin, free, status="more_information", message="¿En qué página figura?")
    result = submit(admin, "/gestion" + free, dict(change, private_reason="Completar referencia de ensayo"))
    check.assertEqual(result.url, free)
    verify(records.get(kind="help.request").project_id, "H04", actor_id="Nara",
           response_sequence=records.get(kind="help.response").sequence, accepted=False,
           consumers=[], pending_fields=["services"], reason="¿Qué otros servicios incluye?")
    for receipt, field, correction in ((free, "detail", "Página 3"), (quote, "services", "Sala y limpieza")):
        endpoint = receipt + "completar/"
        review = clarification_form(author.get(receipt), receipt, ["answer_" + field])
        data = {"review": review, "answer_" + field: "Contacto " + address.upper()}
        before = records.count(), SourceClarification.objects.count()
        check.assertEqual(submit(reader, endpoint, data).status_code, 403)
        rejected = submit(author, endpoint, data)
        check.assertEqual(rejected.status_code, 400)
        for encoded in ("%40", "&#64;", "&commat;", "%26%2364%3B"):
            value = "https://sala.example/acta?contacto=" + address.replace("@", encoded)
            rejected = submit(author, endpoint, {"review": review, "answer_" + field: value})
            check.assertEqual(rejected.status_code, 400)
            check.assertTrue(any(elements(parse_html(rejected.content.decode()), id="error_" + field)))
        for language, message in (("es", "Quita el correo privado"), ("en", "Remove your private email")):
            translated = submit(author, endpoint, dict(data, retry="1", language=language))
            check.assertEqual(translated.status_code, 200)
            check.assertIn("no-store", translated.headers["Cache-Control"])
            page = parse_html(translated.content.decode())
            error, = elements(page, id="error_" + field, role="alert")
            check.assertIn(message, error)
            check.assertTrue(any(elements(page, id="answer_" + field, **{"aria-invalid": "true"})))
        check.assertEqual((records.count(), SourceClarification.objects.count()), before)
        fixed = {"review": review, "answer_" + field: correction}
        for _ in range(2):
            check.assertEqual(submit(author, endpoint, fixed).url, receipt)
        check.assertNotIn(address, reader.get(receipt).content.decode().casefold())
        check.assertNotIn(address, repr(list(records.values())).casefold())
        check.assertNotIn(address, repr(list(SourceClarification.objects.values())).casefold())


@patch("django.core.mail.get_connection", side_effect=AssertionError("Ensayo sin correo"))
def report_subscription(admin, user, mail):
    """La solicitud y la baja son privadas e independientes del aporte y su revisión."""
    from pruebas.salas import sample
    from pruebas.validacion_aportes_case import draft as response_draft
    from servidor.administracion.models import PublicSource, SourceAuthor, SourceReportConsent
    from servidor.investigacion.acciones import timeline

    project = sample(user, waiting=True)
    records = timeline(project.pk)
    call = records.get(kind="help.request")
    path = f"/p/{project.pk}/"
    address = "lectora.privada@example.org"
    other_address = "otra.lectora@example.org"
    sources = PublicSource.objects.filter(event__project_id=project.pk)
    contacts = SourceReportConsent.objects.filter(author__source__event__project_id=project.pk)
    free = path + f"aportar/{project.root_id}/"
    quote = path + f"ayuda/H04/{call.event_id}/"
    author, reader = client(), client()
    reader.get(path)
    before = records.count(), sources.count()
    receipts = []
    for url in (free, quote):
        author.cookies.pop(LANGUAGE_COOKIE_NAME, None)
        for language in ("es", "en"):
            page = author.get(url, HTTP_ACCEPT_LANGUAGE=language)
            check.assertEqual(page.headers["Content-Language"], language)
            initial = response_draft(page)
            check.assertTrue({"monthly_report", "report_email"}.isdisjoint(initial))
            form, = elements(parse_html(page.content.decode()), "form", id="contribution")
            box, = elements(form, "input", name="monthly_report", type="checkbox", value="1")
            check.assertNotIn("checked", dict(box.attributes))
            check.assertNotIn("required", dict(box.attributes))
            scope, = elements(form, id="report-scope")
            for phrase in (("anónima", "agente externo", "no se envían correos") if language == "es"
                           else ("anonymously", "external agent", "sends no email")):
                check.assertIn(phrase, scope)
        base = dict(initial, citation="https://campus.example.org/cotizacion.pdf", passage="Página 2")
        if url == quote:
            base.update(answer_origin="Oficina de ensayo", answer_issued_on="2030-01-17", answer_validity="2030",
                        answer_services="Sala", answer_currency="EUR", answer_billing_unit="hour", answer_amount="15",
                        credit_mode="named", public_credit="Alba")
        opted = dict(base, monthly_report="1", report_email=address)
        for change, field in (
            (dict(monthly_report=["1", "1"]), "monthly_report"),
            (dict(monthly_report="yes"), "monthly_report"),
            (dict(report_email=""), "report_email"),
            (dict(report_email="sin-arroba"), "report_email"),
            (dict(report_email="a" * 243 + "@example.org"), "report_email"),
            (dict(report_email=[address, other_address]), "report_email"),
            (dict(credit_mode="named", public_credit=address.upper()), "report_email"),
            (dict(credit_mode="named", public_credit=address.upper().replace("@", "%40")), "report_email"),
            (dict(citation=base["citation"] + "?contacto=" + address.replace("@", "%2540")), "report_email"),
            (dict(passage=address.replace("@", "&#x40;")), "report_email"),
            (dict(passage="Dirección " + address), "report_email"),
        ):
            invalid = submit(author, url, dict(opted, **change))
            check.assertEqual(invalid.status_code, 400)
            check.assertIn("no-store", invalid.headers["Cache-Control"])
            control, = elements(parse_html(invalid.content.decode()), **{"aria-invalid": "true"})
            check.assertEqual(dict(control.attributes)["name"], field)
            check.assertIn("contribution-error", dict(control.attributes)["aria-describedby"])
            if field == "monthly_report":
                check.assertNotIn(address, invalid.content.decode())
                check.assertNotIn("monthly_report", response_draft(invalid))
        failed = submit(author, url, dict(opted, report_email="sin-arroba"))
        english = submit(author, url, dict(response_draft(failed), language="en"))
        check.assertIn("Use a fictional email address", str(next(elements(
            parse_html(english.content.decode()), id="contribution-error"))))
        translated = submit(author, url, dict(opted, language="es", retry="1"))
        check.assertEqual(response_draft(translated), opted)
        check.assertNotIn('role="alert"', translated.content.decode())
        ignored = submit(author, url, dict(base, citation="", report_email=address))
        check.assertEqual(ignored.status_code, 400)
        check.assertNotIn(address, ignored.content.decode())
        if url == quote:
            invalid = submit(author, url, dict(opted, answer_amount=["15", "30"]))
            check.assertEqual(invalid.status_code, 400)
            check.assertFalse(contacts.filter(author_id=base["contribution_id"]).exists())
        # Si falla la última escritura también se deshacen la autoría, la fuente y su tarea.
        with patch.object(SourceReportConsent.objects, "create", side_effect=RuntimeError("corte")):
            with check.assertRaisesRegex(RuntimeError, "corte"):
                submit(author, url, opted)
        check.assertEqual((records.count(), sources.count()), before)
        check.assertFalse(SourceAuthor.objects.filter(pk=base["contribution_id"]).exists())

        result = submit(author, url, opted)
        check.assertEqual((result.status_code, result.url), (302, f'/fuentes/{base["contribution_id"]}/'))
        receipts.append((url, result.url, opted))
        original = contacts.get(author_id=base["contribution_id"])
        check.assertEqual(original.email, address)
        check.assertEqual(sources.get(pk=original.pk).public_credit, "Alba" if url == quote else "")
        before = records.count(), sources.count()
        for browser, attempt in ((author, opted), (author, base), (reader, dict(opted, report_email=other_address))):
            check.assertEqual(submit(browser, url, attempt).url, result.url)
        original.refresh_from_db()
        check.assertEqual(original.email, address)
        check.assertEqual((records.count(), sources.count()), before)
        for browser in (author, reader, admin):
            browser.cookies.pop(LANGUAGE_COOKIE_NAME, None)
            for language in ("es", "en"):
                receipt = browser.get(result.url, HTTP_ACCEPT_LANGUAGE=language)
                check.assertEqual(receipt.headers["Content-Language"], language)
                html = receipt.content.decode()
                check.assertIn("no-store", receipt.headers["Cache-Control"])
                check.assertNotIn(address, html)
                check.assertNotIn(other_address, html)
                check.assertIn("Alba" if url == quote else
                               ("Aporte anónimo" if language == "es" else "Anonymous contribution"), html)
                check.assertEqual("informe/retirar/" in html, browser is author)
                check.assertEqual(("Retirar mi consentimiento" if language == "es" else "Withdraw my consent")
                                  in html, browser is author)
            check.assertNotIn(address, browser.get(path).content.decode())
    check.assertEqual(contacts.count(), 2)
    private_clarifications(admin, author, reader, records, receipts, address)
    public = list(sources.values()), list(records.values()), list(SourceAuthor.objects.values())
    for email in (address, other_address):
        check.assertNotIn(email, repr((public, dict(author.session), dict(reader.session))))
    for index, (url, receipt, opted) in enumerate(receipts):
        endpoint = receipt + "informe/retirar/"
        check.assertEqual(author.get(endpoint).status_code, 405)
        check.assertEqual(author.post(endpoint, {"withdraw": "1"}).status_code, 403)
        for browser in (reader, admin):
            check.assertEqual(submit(browser, endpoint, {"withdraw": "1"}).status_code, 403)
        for attempt in ({}, dict(withdraw=["1", "1"]), dict(withdraw="1", report_email=address)):
            check.assertEqual(submit(author, endpoint, attempt).status_code, 400)
        check.assertEqual(contacts.count(), 2 - index)
        for _ in range(2):
            withdrawn = submit(author, endpoint, {"withdraw": "1"})
            check.assertEqual((withdrawn.status_code, withdrawn.url), (302, receipt + "#informe"))
        check.assertEqual(submit(author, url, opted).url, receipt)
        check.assertNotIn("informe/retirar/", author.get(receipt).content.decode())
        check.assertEqual(contacts.count(), 1 - index)
        check.assertEqual((list(sources.values()), list(records.values()), list(SourceAuthor.objects.values())), public)
    # Un campo residual sin selección tampoco da permiso. El reintento no permite el alta tardía.
    no_report = dict(response_draft(author.get(free)), citation="https://campus.example.org/acta.pdf",
                     report_email=[address, other_address])
    result = submit(author, free, no_report)
    check.assertEqual(result.status_code, 302)
    check.assertEqual(submit(author, free, dict(no_report, monthly_report="1", report_email=address)).url, result.url)
    check.assertFalse(contacts.exists())
    author.session.flush()
    check.assertEqual(submit(author, endpoint, {"withdraw": "1"}).status_code, 403)
    mail.assert_not_called()
