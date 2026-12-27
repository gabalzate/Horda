"""T011/T015. El contrato nace en la solicitud y se comprueba sin JavaScript ni cuenta."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from html import unescape
from pathlib import Path
import re
import sys
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.db import connections, transaction
from django.test.html import parse_html
from django.utils.translation import gettext, override, pgettext

from pruebas.idioma_case import elements
from pruebas.portal_case import administrator, check, client, setup, submit
from pruebas.source_case import clarification_form, editorial_preview


# Dos peticiones documentales diferentes sobre un mismo evento. El código H04
# no identifica un tipo de formulario, una moneda ni un año.
CASES = (
    ("H04", dict(category="datos"), "el horario del centro.",
     dict(origin="Secretaría", validity="Primer semestre de 2031", information="Lunes a viernes, 9 a 15 h."),
     "validity", [("origin", "X" * 601), ("information", "a\0b")]),
    ("H12", dict(category="datos", form_id="quote-v1"), "una tarifa por turno.",
     dict(origin="Sede Sur", validity="2032", issued_on="2032-02-29", amount="24.50", currency="COP",
          billing_unit="shift", duration="2,5", billing_rule="Se paga el turno completo.", services="Sala y luz"),
     "duration", [("billing_rule", ""), ("duration", "0"), ("issued_on", "2031-02-29"),
                  ("issued_on", "20320229"), ("amount", "-1"), ("currency", "xx"), ("billing_unit", "day")]),
    ("H20", dict(category="experimento", unit="ms"), "el resultado de la prueba.",
     dict(result="-3,5", unit="ms", conditions="Diferencia con el control.\nSala <A> vacía."),
     "conditions", [("result", "NaN"), ("result", "1e99"), ("unit", "s")]),
    ("H21", dict(category="instrumento", unit="m"), "una medición de la sala.",
     dict(instrument="Medidor A", measurement="8.24", unit="m", precision="0,01"),
     "precision", [("precision", "-0,02"), ("precision", "0"), ("unit", "mm"), ("measurement", "8 m")]),
    ("H22", dict(category="decisión"), "una decisión sobre la reserva.",
     dict(alternatives="Turno u hora", background="Tarifa del campus", choice="Hora para ahorrar",
          consequences="Habrá que ampliar la reserva si la reunión se alarga."),
     "consequences", [("choice", "  "), ("alternatives", ["A", "B"])]),
    ("H23", dict(category="revisión"), "una revisión de la media.",
     dict(scope="Tabla 2", criteria="Recalcular la media", verdict="inconclusive",
          assessment="Faltan los tiempos de dos ensayos."),
     "criteria", [("verdict", "accepted"), ("assessment", " ")]),
)


def open_call(project, case):
    from servidor.investigacion.ayuda import request_help
    uid, spec, need, *_ = case
    return request_help(project.pk, project.root_id, actor_id="Vega", request_id=uid, public=True,
                        attempts="Consulta del registro de ensayo.", need=need,
                        action="Documenta tu respuesta con la fuente original.", responsible="Iris", **spec)


def draft(response, *, scripted=True):
    """Recuperar el borrador visible, incluso las opciones elegidas y los saltos de línea."""
    html = response.content.decode()
    form, = elements(parse_html(html), "form", id="contribution")
    fields = {}
    for item in elements(form, "input"):
        attrs = dict(item.attributes)
        if attrs["name"] == "csrfmiddlewaretoken" or (scripted and attrs["name"] == "amount_unit"):
            continue
        if attrs.get("type") not in ("radio", "checkbox") or "checked" in attrs:
            fields[attrs["name"]] = attrs["value"]
    for name, value in re.findall(r'<textarea [^>]*name="([^"]+)"[^>]*>(.*?)</textarea>', html, re.S):
        fields[name] = unescape(value.replace("\r\n", "\n")).removeprefix("\n")
    if not scripted:
        for item in elements(form, "textarea", disabled=None):
            fields.pop(dict(item.attributes)["name"])
    if scripted and "monthly_report" not in fields:
        check.assertEqual(fields.pop("report_email", ""), "")
    return fields


def unavailable_version(visitor, path, url, data, receipt):
    """Una copia sin la versión solicitada conserva tarjeta, borrador y comprobante."""
    from servidor.investigacion import validacion_aportes as forms

    with patch.dict(forms._FORMS):
        del forms._FORMS["quote-v1"]
        with check.assertRaises(forms.AnswerError):
            forms.validate_answers(dict(category="datos", form_id="quote-v1"), CASES[1][3])
        for lang, message in (("es", "Esta versión del formulario no está disponible."),
                              ("en", "This version of the form is unavailable.")):
            browser = client()
            browser.defaults["HTTP_ACCEPT_LANGUAGE"] = lang
            cards = parse_html(browser.get(path).content.decode())
            card, = elements(cards, id="solicitud-H12")
            check.assertIn(message, card)
            check.assertFalse(any(elements(card, "a", href=url)))
            check.assertTrue(any(elements(cards, "a", href=url.replace("/H12/", "/H04/"))))
            page = browser.get(url)
            check.assertEqual(page.status_code, 409)
            check.assertIn(message, page.content.decode())
            original = browser.get(receipt)
            check.assertEqual(original.status_code, 200)
            check.assertIn(data["citation"], original.content.decode())
            check.assertIn(message, original.content.decode())
        attempt = dict(data, contribution_id=str(uuid4()), answer_billing_rule="Por <turno>")
        rejected = submit(visitor, url, attempt)
        check.assertEqual(rejected.status_code, 409)
        check.assertNotIn('name="contribution_id"', rejected.content.decode())
        check.assertIn("Por &lt;turno&gt;", rejected.content.decode())
        english = submit(visitor, url, dict(draft(rejected), language="en"))
        check.assertEqual(english.status_code, 409)
        check.assertIn("This version of the form is unavailable.", english.content.decode())
        check.assertEqual(draft(english), draft(rejected))
        check.assertEqual(submit(visitor, url, dict(draft(english), language="es")).status_code, 409)


def quote_without_scripts(admin):
    """Aplicar una unidad sin JavaScript nunca publica ni copia el importe de la anterior."""
    from pruebas.salas import sample
    from servidor.administracion.models import PublicSource, SourceReportConsent
    from servidor.investigacion.acciones import timeline

    project = sample(admin, waiting=True)
    records = timeline(project.pk)
    call = records.get(kind="help.request")
    url = f"/p/{project.pk}/ayuda/H04/{call.event_id}/"
    author, reader = client(), client()
    base = draft(author.get(url), scripted=False)
    check.assertEqual(base["amount_unit"], "")
    check.assertEqual(draft(submit(author, url, dict(base, language="en")), scripted=False), base)
    before = records.count(), PublicSource.objects.count()

    def apply_unit(browser, data, unit, expected, **changes):
        result = submit(browser, url, dict(data, answer_billing_unit=unit, select_unit="1", **changes))
        check.assertEqual(result.status_code, 200)
        check.assertEqual((records.count(), PublicSource.objects.count()), before)
        values = draft(result, scripted=False)
        check.assertEqual((values["answer_amount"], values["amount_unit"]), (expected, unit))
        doc = parse_html(result.content.decode())
        hint, = elements(doc, id="passage-hint")
        active, = (node for node in elements(hint, "span") if "hidden" not in dict(node.attributes))
        check.assertEqual(dict(active.attributes)["data-passage-unit"], unit)
        with override(result.headers["Content-Language"]):
            context = ("La página 2 fija la tarifa en 15 EUR por hora." if unit == "hour" else
                       "La página 2 indica que el turno de dos horas cuesta 30 EUR y que se puede reservar "
                       "una sola hora por 15 EUR.")
            check.assertEqual(active.children, [gettext(context)])
            example, = elements(doc, "details", **{"class": "answer-example"})
            label, amount = (("Hora", "15,00") if unit == "hour" else ("Turno", "30,00"))
            check.assertEqual([row.children for row in elements(example, "dd") if "data-hour" in dict(row.attributes)],
                              [[gettext(label)], [gettext(amount)]])
        return values

    shift = apply_unit(author, base, "shift", "")
    shift.update(citation="https://campus.example.org/precios.pdf", answer_amount="31,20",
                 answer_duration="2,5", answer_billing_rule="Una hora cuesta 15 EUR.",
                 answer_origin="Sede", answer_issued_on="2030-01-17", answer_currency="EUR",
                 answer_validity="2030", answer_services="Sala", monthly_report="1", report_email="sala@example.org")
    for field, separator in (("answer_amount", "@"), ("answer_duration", "@"), ("answer_billing_rule", "@"),
                             ("answer_billing_rule", "%40"), ("answer_billing_rule", "&#64;")):
        copied = dict(shift, answer_billing_unit="hour", select_unit="1")
        copied[field] = shift["report_email"].upper().replace("@", separator)
        refused = submit(author, url, copied)
        check.assertEqual(refused.status_code, 400)
        check.assertIn('id="error_' + field.removeprefix("answer_") + '"', refused.content.decode())
        check.assertEqual(draft(refused, scripted=False)["amount_unit"], "shift")
        check.assertNotIn(copied[field].casefold(), repr(dict(author.session)).casefold())
    for field in ("answer_duration", "answer_billing_rule"):
        invalid_switch = dict(shift, answer_billing_unit="hour", select_unit="1")
        invalid_switch[field] = [shift[field], shift[field]]
        check.assertEqual(submit(author, url, invalid_switch).status_code, 400)
    hour = apply_unit(author, shift, "hour", "", language="es")
    check.assertNotIn("31,20", repr(hour))
    check.assertNotIn(shift["answer_billing_rule"], repr(hour))
    check.assertTrue({"answer_duration", "answer_billing_rule"}.isdisjoint(hour))
    check.assertNotIn("sala@example.org", repr(dict(author.session)))
    check.assertFalse(SourceReportConsent.objects.filter(pk=base["contribution_id"]).exists())
    # El navegador permite cambiar de unidad aunque el importe anterior
    # quede vacío y oculto. Publicar la unidad aplicada sí exige su importe.
    missing = submit(author, url, hour)
    check.assertEqual(missing.status_code, 400)
    check.assertIn('id="error_amount"', missing.content.decode())
    check.assertEqual((records.count(), PublicSource.objects.count()), before)
    empty_switch = submit(author, url, dict(hour, answer_billing_unit="shift"))
    check.assertEqual(empty_switch.status_code, 200)
    check.assertIn("Revisa el importe antes de publicar tu aporte.", empty_switch.content.decode())
    shift_again = draft(empty_switch, scripted=False)
    check.assertEqual(shift_again["answer_amount"], "31,20")
    for field in ("answer_duration", "answer_billing_rule"):
        check.assertEqual(shift_again[field], shift[field])
    hour = apply_unit(author, shift_again, "hour", "")
    reader.get(url)
    other = apply_unit(reader, hour, "shift", "")
    check.assertFalse(other.get("answer_duration") or other.get("answer_billing_rule"))
    fresh = draft(author.get(url), scripted=False)
    apply_unit(author, fresh, "shift", "")
    invalid = submit(author, url, dict(hour, answer_amount="-1"))
    check.assertEqual(invalid.status_code, 400)
    retry = draft(invalid, scripted=False)
    shifted = apply_unit(author, retry, "shift", "31,20", answer_amount="15.75")
    check.assertEqual(shifted["answer_billing_rule"], shift["answer_billing_rule"])
    # Incluso si se pulsa Publicar directamente al cambiar de unidad, hay que revisar el importe propio.
    swapped = submit(author, url, dict(shifted, answer_billing_unit="hour"))
    check.assertEqual(swapped.status_code, 200)
    check.assertIn("Revisa el importe antes de publicar tu aporte.", swapped.content.decode())
    ready = draft(swapped, scripted=False)
    check.assertEqual(ready["answer_amount"], "15.75")
    check.assertNotIn("31,20", repr(ready))
    check.assertEqual(submit(author, url, dict(ready, amount_unit=["hour", "shift"])).status_code, 400)
    check.assertEqual(submit(author, url, dict(ready, answer_amount=["31,20", "15.75"])).status_code, 400)
    check.assertEqual(submit(author, url, dict(ready, answer_billing_unit=["shift", "hour"])).status_code, 400)
    check.assertEqual(submit(author, url, dict(ready, answer_amount_shift="31,20")).status_code, 400)
    check.assertEqual((records.count(), PublicSource.objects.count()), before)
    del ready["monthly_report"]
    published = submit(author, url, ready)
    check.assertEqual(published.status_code, 302)
    check.assertEqual(submit(author, url, ready).url, published.url)
    saved = records.get(kind="help.response").data
    check.assertEqual((saved["answers"]["billing_unit"], saved["answers"]["amount"]), ("hour", "15.75"))
    check.assertNotIn("31,20", repr(saved))
    check.assertTrue({"duration", "billing_rule"}.isdisjoint(saved["answers"]))
    check.assertNotIn("sala@example.org", repr(saved))
    check.assertFalse(SourceReportConsent.objects.filter(pk=base["contribution_id"]).exists())
    check.assertNotIn("31,20", repr(dict(author.session)))
    check.assertNotIn(shift["answer_billing_rule"], repr(dict(author.session)))


def quote_contract(admin):
    """Probar las reglas sin depender del orden visual y conservar los recibos anteriores."""
    from copy import deepcopy
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate
    from servidor.investigacion import validacion_aportes as forms
    from servidor.investigacion.acciones import append, editing, timeline

    project = activate(user=admin, question="¿Qué tarifa se publicó en el ensayo anterior?")
    call = open_call(project, CASES[1])
    form = forms.form_for(call.data)
    shift = CASES[1][3]
    hourly = dict(shift, billing_unit="hour")
    changed = forms.clarified_answers(call.data, hourly, {"billing_unit": "shift"})
    with check.assertRaises(forms.AnswerError) as incomplete:
        forms.validate_answers(call.data, changed)
    check.assertEqual(set(incomplete.exception.errors), {"amount", "duration", "billing_rule"})
    check.assertNotIn("amount", changed)
    check.assertEqual(forms.clarified_answers(call.data, shift, {"billing_unit": "shift"}), shift)
    # El importe lo indica el autor. Volver a turno no recupera la regla anterior.
    back = forms.clarified_answers(call.data, shift, {"billing_unit": "hour", "amount": "10,00"})
    check.assertEqual(forms.validate_answers(call.data, back),
                      dict(changed, billing_unit="hour", amount="10,00"))
    again = forms.clarified_answers(call.data, back, {"billing_unit": "shift", "duration": "3"})
    with check.assertRaises(forms.AnswerError) as rule:
        forms.validate_answers(call.data, again)
    check.assertEqual(set(rule.exception.errors), {"amount", "billing_rule"})
    check.assertEqual(forms.clarified_answers(call.data, again, {"billing_unit": "hour"}),
                      dict(changed, billing_unit="hour"))

    def project_change(recorded, changes):
        inputs = call.data, recorded, changes
        snapshot = deepcopy(inputs)
        result = forms.clarified_answers(*inputs)
        check.assertEqual(inputs, snapshot)
        return result

    # Dos aclaraciones sucesivas y reconstrucción desde la versión más reciente.
    first = project_change(shift, {"billing_unit": "hour", "amount": "15,00"})
    second = project_change(first, {"amount": "16.50"})
    check.assertEqual(first, dict(back, amount="15,00"))
    check.assertEqual(second, dict(back, amount="16.50"))
    restored = project_change(second, {"amount": first["amount"]})
    check.assertEqual(restored, first)
    fields = ("billing_unit", "amount", "duration", "billing_rule")
    check.assertEqual(project_change(restored, {name: shift[name] for name in fields}), shift)
    with check.assertRaises(ValueError):
        forms.clarification_fields(call.data, None, ["duration"])
    with patch.dict(forms._FORMS, {"quote-v1": replace(form, fields=form.fields[::-1])}):
        for answers in (dict(shift, duration="", billing_rule=""), hourly):
            with check.assertRaises(forms.AnswerError) as caught:
                forms.validate_answers(call.data, answers)
            check.assertEqual(set(caught.exception.errors), {"duration", "billing_rule"})

    check.assertEqual(forms.validate_answers(call.data, dict(reversed(list(back.items())))), back)
    conditional = forms.clarification_fields(call.data, back, ["billing_unit", "duration"])
    for answers in ({"billing_unit": "hour", "duration": "2"}, {"duration": "2", "billing_unit": "hour"}):
        with check.assertRaises(forms.AnswerError) as caught:
            forms.validate_clarification(conditional, answers)
        check.assertEqual(set(caught.exception.errors), {"duration"})
        shift_answers = dict(answers, billing_unit="shift")
        check.assertEqual(forms.validate_clarification(conditional, shift_answers), shift_answers)

    source = submit_source(project_id=project.pk, event_id=project.root_id, contribution_id=uuid4(),
                           citation="Cotización histórica")
    with editing(project.pk) as locked:
        old = append(locked, project.root_id, kind="help.response", actor_id="visitante",
                     reason="Respuesta anterior", data=dict(request_id="H12", source_id=str(source.pk),
                                                            answers=hourly))
    url = f"/p/{project.pk}/ayuda/H12/{project.root_id}/"
    visitor = client()
    visitor.get(url)
    previous = dict(contribution_id=str(source.pk), citation=source.citation,
                    **{"answer_" + name: value for name, value in hourly.items()})
    check.assertEqual(submit(visitor, url, previous).url, f"/fuentes/{source.pk}/")
    for change in (dict(answer_duration="3"), dict(answer_duration="", answer_billing_rule=""),
                   dict(answer_amount="24,50"), dict(answer_amount="25.00"),
                   dict(contribution_id=str(uuid4()))):
        check.assertEqual(submit(visitor, url, dict(previous, **change)).status_code, 400)
    check.assertEqual(timeline(project.pk).last().pk, old.pk)
    old.refresh_from_db()
    check.assertEqual(old.data["answers"], hourly)
    # El comprobante anterior a la separación de permisos no permite apropiarse del aporte.
    from servidor.investigacion.ayuda import verify
    review = dict(actor_id="Iris", response_sequence=old.sequence, accepted=False, consumers=[],
                  reason="Confirma la fecha de emisión.")
    with check.assertRaises(ValueError):
        verify(project.pk, "H12", pending_fields=["duration"], **review)
    request = verify(project.pk, "H12", pending_fields=["issued_on"], **review)
    path = f"/fuentes/{source.pk}/"
    check.assertNotIn('id="clarification"', visitor.get(path).content.decode())
    data = dict(review=str(request.pk), answer_issued_on="2032-01-01")
    check.assertEqual(submit(visitor, path + "completar/", data).status_code, 403)


def simultaneous(author, endpoint, data):
    """Dos pestañas con la misma sesión y conexiones independientes a SQLite."""
    ready = Barrier(2, timeout=10)

    def send(fields):
        browser = client()
        browser.cookies.update(author.cookies)
        try:
            ready.wait()
            response = submit(browser, endpoint, fields)
            if response.status_code == 302:
                check.assertEqual(response.url, endpoint.removesuffix("completar/"))
            return response.status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        return sorted(pool.map(send, data))


def unrelated_events(project, path, review, other):
    """Una copia dañada no debe publicar datos de otra fuente ni consumir la petición."""
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.ayuda import requests

    seq = review.data["response_sequence"]
    event = dict(request_id="H12", response_sequence=seq, source_id=review.data["source_id"],
                 review_id=str(review.pk), answers={"duration": "987654,321"})
    changes = (dict(review_id=str(other.pk)), dict(source_id=other.data["source_id"]),
               dict(response_sequence=seq + 100), dict(request_id="H99"),
               dict(answers={"duration": "987654,321", "amount": "0"}))
    with transaction.atomic():
        with editing(project.pk) as locked:
            for change in changes:
                append(locked, project.root_id, kind="help.clarification", actor_id="visitante",
                       reason="Ensayo de integridad", data=dict(event, **change))
        with check.assertLogs("servidor.investigacion.ayuda", level="WARNING") as warnings:
            case = requests(project.pk)["H12"]
        check.assertEqual(len(warnings.records), len(changes))
        check.assertNotIn("987654,321", str(warnings.output))
        check.assertEqual(case["reviews"][seq], review)
        check.assertFalse(case["clarifications"])
        check.assertEqual(case["current_answers"][seq], CASES[1][3])
        with check.assertLogs("servidor.investigacion.ayuda", level="WARNING"):
            page = client().get(path)
        check.assertEqual(page.status_code, 200)
        check.assertNotIn("987654,321", page.content.decode())
        check.assertIn("Necesitamos una aclaración", page.content.decode())
        transaction.set_rollback(True)


def clarification_contract(admin):
    from servidor.administracion import fuentes
    from servidor.administracion.proyectos import activate
    from servidor.investigacion import validacion_aportes as forms
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.ayuda import verify

    project = activate(user=admin, question="¿Cuánto cuesta el turno?")
    call = open_call(project, CASES[1])
    url = f"/p/{project.pk}/ayuda/H12/{call.event_id}/"
    records = timeline(project.pk)
    author, other = client(), client()
    paths, reviews = [], []
    for browser in (author, other):
        browser.get(url)
        fields = dict(contribution_id=str(uuid4()), citation="https://campus.example.org/anexos/1.pdf",
                      **{"answer_" + name: value for name, value in CASES[1][3].items()})
        paths.append(submit(browser, url, fields).url)
        reviews.append(verify(project.pk, "H12", actor_id="Iris", response_sequence=records.last().sequence,
                              accepted=False, consumers=[], pending_fields=["duration"], reason="Precisa la duración."))
    manager = client()
    manager.force_login(admin)
    panel = f"/gestion/p/{project.pk}/"

    def tracking():
        page = manager.get(panel)
        check.assertEqual(page.status_code, 200)
        item, = elements(parse_html(page.content.decode()), "article", id="ayuda-H12")
        for path in paths:
            check.assertTrue(list(elements(item, "a", href=path)))
        for action in ("accept", "reject", "extend", "answer"):
            check.assertFalse(list(elements(item, "button", value=action)))
        return item

    waiting = tracking()
    check.assertIn('data-status="clarification"', str(waiting))
    check.assertEqual(str(waiting).count("Qué falta"), 2)
    check.assertEqual(str(waiting).count("Duración del turno en horas"), 2)
    check.assertNotIn("Respuesta rechazada", str(waiting))
    check.assertFalse(list(elements(waiting, "button", value="review")))
    unrelated_events(project, paths[0], *reviews)
    endpoint = paths[0] + "completar/"
    data = dict(review=str(reviews[0].pk), answer_duration="3,5")
    check.assertEqual(submit(other, endpoint, data).status_code, 403)
    check.assertEqual(submit(author, endpoint, dict(data, review=str(reviews[1].pk))).status_code, 409)
    with patch.dict(forms._FORMS):
        del forms._FORMS["quote-v1"]
        check.assertNotIn('id="clarification"', author.get(paths[0]).content.decode())
        unavailable = tracking()
        check.assertIn("No se puede comprobar esta versión del formulario.", str(unavailable))
        check.assertFalse(list(elements(unavailable, "form")))
        check.assertEqual(submit(author, endpoint, data).status_code, 409)
    append = fuentes.append

    def interrupted(*args, **kwargs):
        append(*args, **kwargs)
        raise RuntimeError("Interrupción simulada")

    with patch.object(fuentes, "append", interrupted), check.assertRaises(RuntimeError):
        submit(author, endpoint, data)
    check.assertEqual(records.last().pk, reviews[1].pk)
    check.assertEqual(simultaneous(author, endpoint, [data, data]), [302, 302])
    first = records.get(kind="help.clarification")
    mixed = tracking()
    check.assertIn('data-status="pending"', str(mixed))
    check.assertEqual(str(mixed).count("Qué falta"), 1)
    check.assertIn("Aclaración recibida", str(mixed))
    check.assertIn("Precisa la duración.", str(mixed))
    version, = elements(mixed, "input", name="evidence_sequence")
    check.assertEqual(dict(version.attributes)["value"], str(first.sequence))
    following = verify(project.pk, "H12", actor_id="Iris", response_sequence=first.data["response_sequence"],
                       clarification_sequence=first.sequence, pending_fields=["billing_rule"], accepted=False,
                       consumers=[], reason="¿Se permite reservar una hora?")
    check.assertEqual(submit(author, endpoint, data).url, paths[0])
    check.assertEqual(submit(author, endpoint, dict(data, language="en")).status_code, 409)
    html = author.get(paths[0]).content.decode()
    check.assertIn('name="answer_billing_rule"', html)
    check.assertNotIn('name="answer_duration"', html)
    check.assertEqual(submit(author, endpoint, dict(data, review=str(following.pk))).status_code, 400)
    options = [dict(review=str(following.pk), answer_billing_rule=answer) for answer in ("Sí", "No")]
    check.assertEqual(simultaneous(author, endpoint, options), [302, 409])
    check.assertEqual(records.filter(kind="help.clarification").count(), 2)
    check.assertEqual(records.filter(kind="help.response").count(), 2)
    check.assertIn('name="answer_duration"', other.get(paths[1]).content.decode())
    # Si se pide también confirmar la unidad, las condiciones del turno
    # solo son aplicables a la tarifa por turno, igual que en el alta.
    joint = verify(project.pk, "H12", actor_id="Iris", response_sequence=first.data["response_sequence"],
                   clarification_sequence=records.last().sequence, pending_fields=["billing_unit", "duration"],
                   accepted=False, consumers=[], reason="Confirma si es por hora o por turno y cuánto dura.")
    page = parse_html(author.get(paths[0]).content.decode())
    duration, = elements(page, "textarea", name="answer_duration")
    check.assertNotIn("required", dict(duration.attributes))
    hourly = dict(review=str(joint.pk), answer_billing_unit="hour", answer_duration="")
    check.assertEqual(submit(author, endpoint, dict(hourly, answer_duration="2")).status_code, 400)
    check.assertEqual(submit(author, endpoint, dict(hourly, answer_billing_unit="shift")).status_code, 400)
    reordered = dict(answer_duration="", answer_billing_unit="hour", review=str(joint.pk))
    check.assertEqual(submit(author, endpoint, dict(reordered, answer_duration="2")).status_code, 400)
    for _ in range(2):
        check.assertEqual(submit(author, endpoint, hourly).url, paths[0])
    check.assertEqual(submit(author, endpoint, reordered).url, paths[0])
    check.assertEqual(records.filter(kind="help.clarification").count(), 3)
    check.assertEqual(records.last().data["answers"], {"billing_unit": "hour"})
    # La unidad vigente es hora, aunque el original y la primera aclaración conserven turnos.
    for name in ("duration", "billing_rule"):
        with check.assertRaises(ValueError):
            verify(project.pk, "H12", actor_id="Iris", response_sequence=first.data["response_sequence"],
                   clarification_sequence=records.last().sequence, pending_fields=[name],
                   accepted=False, consumers=[], reason="Precisa el turno.")
    # El segundo autor aún tiene una tarifa por turno y conserva su propia petición.
    check.assertEqual(clarification_form(other.get(paths[1]), paths[1], ["answer_duration"]), str(reviews[1].pk))
    check.assertEqual(submit(author, endpoint, data).url, paths[0])
    check.assertIn("Length of a booked session in hours · 3,5", author.get(paths[0]).content.decode())
    # Una hora no cuesta necesariamente lo que costaba el turno original.
    latest = records.last()
    with check.assertRaises(ValueError):
        verify(project.pk, "H12", actor_id="Iris", response_sequence=first.data["response_sequence"],
               clarification_sequence=latest.sequence, accepted=True, consumers=[], reason="Falta el precio.")
    check.assertEqual(records.last(), latest)
    price = verify(project.pk, "H12", actor_id="Iris", response_sequence=first.data["response_sequence"],
                   clarification_sequence=latest.sequence, pending_fields=["amount"], accepted=False,
                   consumers=[], reason="¿Cuál es el precio publicado por hora?")
    check.assertEqual(submit(author, endpoint, dict(review=str(price.pk), answer_amount="13")).url, paths[0])
    verify(project.pk, "H12", actor_id="Iris", response_sequence=first.data["response_sequence"],
           clarification_sequence=records.last().sequence, accepted=True, consumers=[], reason="Tarifa por hora comprobada.")
    closed = other.get(paths[1]).content.decode()
    check.assertNotIn('name="answer_duration"', closed)
    check.assertIn("<h2>Solicitud cerrada</h2>", closed)
    panel_closed = tracking()
    check.assertNotIn("Qué falta", str(panel_closed))
    check.assertIn("Solicitud cerrada", str(panel_closed))
    check.assertEqual(submit(other, paths[1] + "completar/", dict(data, review=str(reviews[1].pk))).status_code, 409)


def changed_billing_unit(admin):
    """Las aclaraciones sucesivas se aplican a la cotización de ese autor en cada corte."""
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.ayuda import requests, verify
    from servidor.investigacion import validacion_aportes as forms

    project = activate(user=admin, question="¿Qué tarifa se aplica a una reserva?")
    call = open_call(project, CASES[1])
    records = timeline(project.pk)
    author, reader = client(), client()
    url = f"/p/{project.pk}/ayuda/H12/{call.event_id}/"
    original = dict(CASES[1][3], billing_unit="hour")
    del original["duration"], original["billing_rule"]
    fields = dict(draft(author.get(url)), citation="https://campus.example.org/tarifas/aula-4.pdf",
                  **{"answer_" + name: value for name, value in original.items()})
    path = submit(author, url, fields).url
    endpoint = path + "completar/"
    entry = records.last()
    decision = dict(actor_id="Nara", response_sequence=entry.sequence, consumers=[])

    # Un detalle libre responde también a una revisión de una versión concreta.
    with transaction.atomic():
        review = verify(project.pk, "H12", **decision, accepted=False, reason="¿Qué horario cubre la tarifa?")
        detail = dict(review=str(review.pk), answer_detail="Solo por la mañana.")
        with patch.dict(forms._FORMS):
            del forms._FORMS["quote-v1"]
            check.assertNotIn('id="clarification"', author.get(path).content.decode())
            check.assertEqual(submit(author, endpoint, detail).status_code, 409)
            check.assertEqual(records.last(), review)
        check.assertEqual(submit(author, endpoint, detail).status_code, 302)
        saved_detail = records.last()
        with patch.dict(forms._FORMS):
            del forms._FORMS["quote-v1"]
            case = requests(project.pk)["H12"]
            check.assertEqual(case["clarifications"][entry.sequence], saved_detail)
            check.assertNotIn(detail["answer_detail"], reader.get(path).content.decode())
        check.assertEqual(submit(author, endpoint, detail).status_code, 302)
        check.assertEqual(records.last(), saved_detail)
        transaction.set_rollback(True)

    def ask(names, reason):
        review = verify(project.pk, "H12", **decision, accepted=False, pending_fields=names, reason=reason)
        key = clarification_form(author.get(path), path, ["answer_" + name for name in names])
        check.assertEqual(key, str(review.pk))
        return key

    def answer(key, **values):
        data = dict(review=key, **{"answer_" + name: value for name, value in values.items()})
        check.assertEqual(submit(author, endpoint, data).url, path)
        decision["clarification_sequence"] = records.last().sequence
        return data

    def missing(*names):
        last = records.last()
        with check.assertRaises(forms.AnswerError) as error:
            verify(project.pk, "H12", **decision, accepted=True, reason="Validación prematura.")
        check.assertEqual(set(error.exception.errors), set(names))
        check.assertEqual(records.last().pk, last.pk)

    unit = ask(["billing_unit"], "¿Se cobra por hora o por turno?")
    answer(unit, billing_unit="shift")
    missing("amount", "duration", "billing_rule")
    duration = ask(["duration"], "¿Cuántas horas dura el turno?")
    for lang, label in (("es", "Solo lectura"), ("en", "Read-only")):
        html = reader.get(path, HTTP_ACCEPT_LANGUAGE=lang).content.decode()
        check.assertIn(label, html)
        check.assertEqual(html.count('id="share"'), 1)
        for private in ('id="clarification"', 'name="answer_duration"', endpoint, duration):
            check.assertNotIn(private, html)
    data = dict(review=duration, answer_duration="3,5")
    check.assertEqual(submit(reader, endpoint, data).status_code, 403)
    check.assertEqual(simultaneous(author, endpoint, [data, dict(data, answer_duration="3.50")]), [302, 302])
    saved = records.last()
    decision["clarification_sequence"] = saved.sequence
    missing("amount", "billing_rule")
    rule = ask(["billing_rule"], "¿Cuánto se cobra por una hora?")
    answer(rule, billing_rule="Se paga todo el turno.")
    check.assertEqual(records.filter(kind="help.clarification").count(), 3)
    # Al volver a hora, la tarifa ya no incluye lo que solo se aplica al turno.
    key = ask(["billing_unit", "amount", "duration", "billing_rule"], "Confirma la unidad y el precio.")
    extra = dict(review=key, answer_billing_unit="hour", answer_amount="12,75",
                 answer_duration="2", answer_billing_rule="Cobro por turno.")
    check.assertEqual(submit(author, endpoint, extra).status_code, 400)
    for lang in ("en", "es"):
        page = submit(author, endpoint, dict(extra, retry="1", language=lang))
        check.assertEqual((page.status_code, page.headers["Content-Language"]), (200, lang))
        form, = elements(parse_html(page.content.decode()), "form", id="clarification")
        check.assertCountEqual([dict(node.attributes)["id"] for node in elements(form, role="alert")],
                               ["error_duration", "error_billing_rule"])
        check.assertTrue(any(elements(form, "input", name="answer_billing_unit", value="hour", checked=None)))
        for name in ("answer_amount", "answer_duration", "answer_billing_rule"):
            area, = elements(form, "textarea", name=name)
            check.assertIn(extra[name], area)
        check.assertEqual(str(records.last().pk), key)
    hourly = dict(billing_unit="hour", amount="12,75")
    update = answer(key, **hourly)
    current = records.last()
    check.assertEqual(current.data["answers"], hourly)
    connections.close_all()
    current.refresh_from_db()
    requested = forms.requested_fields(call.data, ["billing_unit", "amount", "duration", "billing_rule"])
    for amount, same in (("12.750", True), ("13", False)):
        clean = forms.validate_clarification(requested, dict(hourly, amount=amount))
        check.assertIs(forms.same_clarification(requested, current.data["answers"], clean), same)
    check.assertEqual(submit(author, endpoint, dict(update, answer_amount="12.750")).url, path)
    check.assertEqual(submit(author, endpoint, dict(update, answer_amount="13")).status_code, 409)
    check.assertEqual(records.last(), current)
    check.assertEqual(records.filter(kind="help.clarification").count(), 4)
    check.assertEqual(records.last().data["answers"], hourly)
    check.assertEqual(submit(author, endpoint, data).url, path)
    check.assertEqual(submit(author, endpoint, dict(data, answer_duration="4")).status_code, 409)
    case = requests(project.pk, until=saved.sequence)["H12"]
    check.assertEqual(case["responses"][entry.sequence].data["answers"], original)
    expected = dict(original, billing_unit="shift", duration=saved.data["answers"]["duration"])
    del expected["amount"]
    check.assertEqual(case["current_answers"][entry.sequence], expected)
    check.assertEqual(requests(project.pk)["H12"]["current_answers"][entry.sequence], original | hourly)
    # No recuperar la duración ni la regla del turno anterior si se cambia de nuevo.
    joint = ask(["billing_unit", "duration"], "Si es por turno, precisa su duración.")
    for lang, hint in (("es", "(solo si se cobra por turno)"), ("en", "(only when billed per session)")):
        # El selector ya fijó una preferencia, que prevalece sobre Accept-Language.
        check.assertEqual(submit(author, endpoint, dict(review=joint, language=lang)).status_code, 200)
        for browser in (author, reader):
            page = browser.get(path, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual(page.headers["Content-Language"], lang)
            html = page.content.decode()
            check.assertEqual(html.count(hint), 1)
            check.assertEqual(joint in html, browser == author)
    for lang in ("en", "es"):
        draft_unit = dict(review=joint, answer_billing_unit="shift", answer_duration="2", language=lang)
        page = submit(author, endpoint, draft_unit)
        check.assertEqual(clarification_form(page, path, ["answer_billing_unit", "answer_duration"]), joint)
        chosen, = (dict(o.attributes)["value"] for o in elements(parse_html(page.content.decode()),
                    "input", name="answer_billing_unit") if "checked" in dict(o.attributes))
        check.assertEqual(chosen, "shift")
        check.assertEqual(str(records.last().pk), joint)
    with patch.dict(forms._FORMS):
        del forms._FORMS["quote-v1"]
        unavailable = author.get(path).content.decode()
        check.assertIn("Esta versión del formulario no está disponible.", unavailable)
        check.assertNotIn('id="clarification"', unavailable)
        check.assertEqual(submit(author, endpoint, data).status_code, 409)
    answer(joint, billing_unit="shift", duration="2")
    missing("amount", "billing_rule")
    answer(ask(["billing_rule"], "¿Admite fracciones?"), billing_rule="Se cobra por hora iniciada.")
    missing("amount")
    price = ask(["amount"], "¿Qué precio figura para el turno completo?")
    for lang in ("es", "en"):
        page = submit(author, endpoint, dict(review=price, language=lang))
        amount, = elements(parse_html(page.content.decode()), "textarea", name="answer_amount")
        check.assertEqual(amount.children, [])
    answer(price, amount="31,20")
    verify(project.pk, "H12", **decision, accepted=True, reason="El anexo permite verificar la tarifa.")
    current = requests(project.pk)["H12"]["current_answers"][entry.sequence]
    check.assertEqual((current["billing_unit"], current["amount"]), ("shift", "31,20"))
    check.assertEqual(submit(author, url, fields).url, path)
    check.assertEqual(records.get(kind="help.response").data["answers"], original)
    for lang, actor, label in (("es", "Autor del aporte", "Duración del turno en horas"),
                               ("en", "Contributor", "Length of a booked session in hours")):
        html = reader.get(path, HTTP_ACCEPT_LANGUAGE=lang).content.decode()
        history, = elements(parse_html(html), "ol")
        check.assertEqual(str(history).count(actor), 8)
        check.assertEqual(len(list(elements(history, "time"))), 16)
        check.assertIn(label + " · " + saved.data["answers"]["duration"], str(history))
        check.assertIn(label + " · 2", str(history))
        check.assertIn("12,75", str(history))
        check.assertIn("31,20", str(history))
        check.assertIn(original["amount"], html)
        check.assertNotIn('id="clarification"', html)


def review_history_contract():
    """Releer el primer desacuerdo tras la respuesta y el nuevo contraste."""
    from types import SimpleNamespace
    from servidor.investigacion.validacion_aportes import disputed, next_stage, review_stage

    data = dict(category="experimento", unit="ms", high_impact_reason="Requiere segunda opinión")
    history = []
    check.assertEqual(review_stage(data, history), "contrast")
    for dispute, expected in ((True, "peer"), (False, "debate"), (False, "intervention")):
        stage = next_stage(data, history, dispute)
        check.assertEqual(stage, expected)
        history.append(SimpleNamespace(data=dict(stage=stage, dispute=dispute)))
        check.assertEqual(review_stage(data, history), expected)
        check.assertTrue(disputed(history))
    with check.assertRaises(ValueError):
        next_stage(data, history, False)
    for end, current, following in ((2, "debate", "intervention"), (1, "peer", "debate")):
        prefix = history[:end]
        check.assertTrue(disputed(prefix))
        check.assertEqual((review_stage(data, prefix), next_stage(data, prefix, False)), (current, following))


def private_contrast_contract():
    """La cifra, la unidad y las demás citas deben corresponder a la misma entrega."""
    from servidor.investigacion.validacion_aportes import checked_contrast

    data = dict(category="experimento", public=False, unit="s")
    deliveries = ("La lectura fue 4,2 s en la sala vacía.",
                  "La lectura fue 5,7 s con la puerta abierta.")
    for value, context, other, originals in (("4,2", "sala vacía", "puerta abierta", deliveries),
                                             ("5,7", "puerta abierta", "sala vacía", deliveries[::-1])):
        reading = dict(reference="Registro independiente", value=value, unit="s")
        quote = value + " s"
        for excerpts in ((quote,), (quote, context), (context, quote)):
            check.assertEqual(checked_contrast(data, {}, reading, originals, dispute=False,
                                                excerpts=excerpts), reading)
        # Aunque la cifra coincida con la declarada, la entrega contrastada es la primera.
        with check.assertRaises(ValueError):
            checked_contrast(data, {}, reading, originals[::-1], dispute=False, excerpts=(quote,))
        for excerpts in ((), (quote, ""), (" ", quote), (quote, other), (other, quote),
                         ("4,2 s", "5,7 s"), ("5,7 s", "4,2 s")):
            with check.assertRaises(ValueError):
                checked_contrast(data, {}, reading, originals, dispute=False, excerpts=excerpts)
        for excerpts in ((quote, context), (context, quote)):
            with check.assertRaises(ValueError):
                checked_contrast(data, {}, reading, originals[::-1], dispute=False, excerpts=excerpts)
        for request in (data, dict(category="experimento", public=False)):
            with check.assertRaises(ValueError):
                checked_contrast(request, {}, dict(reading, unit="ms"), originals,
                                 dispute=False, excerpts=(quote,))


def exercise():
    from pruebas.asignacion_aportes_case import candidate
    from django.contrib.auth import get_user_model
    from servidor.administracion.estado import is_paused
    from servidor.administracion.fuentes import document_url
    from servidor.administracion.models import Project, PublicSource, SourceReview
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion import asignacion_aportes as reviews
    from servidor.investigacion.ayuda import availability, requests, verify
    from servidor.investigacion.validacion_aportes import form_for, next_stage, validate_answers

    manager, admin = administrator()
    project = activate(user=admin, question="¿Cómo organizar las reservas?")
    key = project.pk
    path = f"/p/{key}/"
    event = project.root_id
    visitor = client()
    records = timeline(key)
    for spec in (dict(category="desconocida"), dict(category="decisión", form_id="quote-v1"),
                 dict(category="datos", form_id="quote-v1", unit="hora"),
                 dict(category="datos", unit="s"), dict(category="instrumento", unit=" ")):
        with check.assertRaises(ValueError):
            open_call(project, ("H99", spec, "una solicitud inválida."))
    check.assertFalse(requests(key))

    calls = [open_call(project, case) for case in CASES]
    for case, change in ((CASES[2], "s"), (CASES[3], "mm")):
        with check.assertRaises(ValueError):
            open_call(project, (case[0], dict(case[1], unit=change), case[2]))
    check.assertEqual(records.filter(kind="help.request").count(), len(calls))
    check.assertIs(form_for(dict(category="datos")), form_for(calls[0].data))
    for invalid in ("", None, [], "review-v1", "document-v99"):
        check.assertIsNone(form_for(dict(category="datos", form_id=invalid)))
    cards = {language: parse_html(visitor.get(path, HTTP_ACCEPT_LANGUAGE=language).content.decode())
             for language in ("es", "en")}
    spontaneous = path + f"aportar/{event}/"
    generic = draft(visitor.get(spontaneous))
    check.assertEqual(set(generic), {"citation", "passage", "contribution_id", "credit_mode", "public_credit",
                                    "document_title", "issuer"})
    generic.update(citation="https://campus.example.org/registro.pdf", credit_mode="named", public_credit="Luna")
    free = submit(visitor, spontaneous, dict(generic, answer_origin="Inyectado", answer_verdict="supports"))
    check.assertEqual(free.status_code, 302)
    check.assertNotIn("Inyectado", visitor.get(free.url).content.decode())
    check.assertFalse(records.filter(kind="help.response").exists())
    check.assertEqual(submit(visitor, spontaneous, generic).url, free.url)
    standalone = records.get(kind="validation.source")
    check.assertEqual(standalone.data["source_id"], generic["contribution_id"])
    check.assertEqual(standalone.data["validation_skill"], "document_review")
    free_task, = reviews.pending_tasks(key)
    check.assertEqual(reviews.record_source(PublicSource.objects.get(pk=generic["contribution_id"])), free_task)
    external = candidate(free_task, "Revisor")
    before_assignment = editorial_preview(manager, free.url, status="unavailable", message="No se localizó.")
    selection = reviews.assign(key, free_task, candidates=[external])
    check.assertEqual(submit(manager, "/gestion" + free.url, dict(
        before_assignment, private_reason="Incidencia antes de asignar")).status_code, 409)
    for browser in (manager, visitor):
        html = browser.get(free.url, HTTP_ACCEPT_LANGUAGE="en").content.decode()
        check.assertIn("<h2>Under review</h2>", html)
        for hidden in ('id="editorial"', "turno-Revisor", "Revisor", str(selection.pk), "Incidencia antes de asignar"):
            check.assertNotIn(hidden, html)
    evidence = reviews.read_evidence(key, free_task, reviewer=external, reservation_id=str(selection.pk))
    check.assertEqual(evidence, dict(citation=generic["citation"], passage=""))
    versions = {free_task.target_version}
    for case, call in zip(CASES, calls, strict=True):
        uid, spec, need, answers, missing, malformed = case
        url = path + f"ayuda/{uid}/{event}/"
        form = form_for(call.data)
        for language in ("es", "en"):
            browser = client()
            page = browser.get(url, HTTP_ACCEPT_LANGUAGE=language)
            check.assertEqual(page.status_code, 200)
            doc = parse_html(page.content.decode())
            card, = elements(cards[language], "article", id="solicitud-" + uid)
            example, = elements(doc, **{"class": "answer-example"})
            with override(language):
                intro = ("Indica la fecha, la moneda y el precio por hora o por turno tal como figura en la "
                         "cotización. Si se cobra por turno, indica cuánto dura, si se puede reservar una sola "
                         "hora y cuánto cuesta hacerlo." if language == "es" else
                         "Include the date, currency and price per hour or per session as shown in the quote. "
                         "For a session rate, state how long a session lasts, whether you can book a single hour "
                         "and how much that costs.")
                for page_part in (doc, card):
                    check.assertEqual(page_part.count(intro), int(uid == "H12"))
                    check.assertIn(pgettext("solicitud", call.data["action"]), page_part)
                check.assertIn("Enlace al documento · Obligatorio" if language == "es" else "Document link · Required",
                               card)
                check.assertEqual(any("data-passage-unit" in dict(item.attributes)
                                      for item in elements(doc, "span")), uid == "H12")
                for message in (form.title, form.instructions, *form.criteria):
                    check.assertIn(gettext(message), doc)
                    check.assertIn(gettext(message), card)
                    if language == "en":
                        check.assertNotEqual(gettext(message), message)
                check.assertEqual(document_url(form.citation), form.citation)
                check.assertIn(form.citation, example)
                check.assertIn("Enlace al documento" if language == "es" else "Document link", example)
                jump, = elements(doc, "a", href="#contribution")
                check.assertIn("Ir al formulario" if language == "es" else "Go to form", jump)
                if uid == "H12":
                    group, = elements(doc, **{"class": "response-fields"})
                    for name in ("citation", "answer_origin", "answer_amount"):
                        check.assertLess(str(doc).index('id="answer_billing_unit"'), str(doc).index(f'id="{name}"'))
                    check.assertEqual(sum("data-session-field" in dict(item.attributes) for item in elements(group)), 2)
                sample = {}
                for field in form.fields:
                    if language == "en":
                        check.assertNotEqual(gettext(field.missing), field.missing)
                    check.assertTrue(any(elements(doc, name="answer_" + field.name,
                                                  **{"data-required": gettext(field.missing)})))
                    if field.choices:
                        group, = elements(doc, "fieldset", id="answer_" + field.name)
                        label, = elements(group, "legend")
                    else:
                        label, = elements(doc, "label", **{"for": "answer_" + field.name})
                    check.assertIn(gettext(field.label), label)
                    if field.kind in {"unit", "decimal", "positive"} and "unit" in spec:
                        check.assertIn(spec["unit"], label)
                    if field.example:
                        value = spec["unit"] if field.kind == "unit" else gettext(field.display(field.example))
                        check.assertIn(value, example)
                        sample[field.name] = field.example if field.choices else value
                check.assertEqual(validate_answers(call.data, sample), sample)
            names = {dict(node.attributes)["name"] for node in elements(doc)
                     if dict(node.attributes).get("name", "").startswith("answer_")}
            check.assertEqual(names, {"answer_" + name for name in answers})
            check.assertFalse(any(value for name, value in draft(page).items() if name.startswith("answer_")))
            check.assertEqual("answer_amount" in draft(page), uid == "H12")

        data = dict(draft(visitor.get(url)), citation="https://campus.example.org/registro.pdf",
                    credit_mode="named", public_credit="Luna",
                    **{"answer_" + name: value for name, value in answers.items()})
        before = records.count(), PublicSource.objects.count()
        check.assertEqual(visitor.post(url, data).status_code, 403)
        # El UUID y la referencia de un aporte ajeno no autorizan a añadirle otra respuesta.
        reused = dict(data, contribution_id=generic["contribution_id"])
        check.assertEqual(submit(visitor, url, reused).status_code, 400)
        check.assertEqual(submit(visitor, url, dict(data, answer_unexpected="otro")).status_code, 400)
        check.assertEqual(submit(visitor, url, dict(data, citation="")).status_code, 400)
        incomplete_link = dict(data, citation="Anexo 17, página 3")
        correction = submit(visitor, url, incomplete_link)
        check.assertEqual(correction.status_code, 400)
        check.assertIn('href="#citation"', correction.content.decode())
        check.assertEqual(draft(correction), dict(incomplete_link, retry="1"))
        check.assertEqual(submit(visitor, url, dict(data, citation=["A", "B"])).status_code, 400)
        for name, value in [*malformed, (missing, ["primero", "último"])]:
            rejected = submit(visitor, url, dict(data, **{"answer_" + name: value}))
            check.assertEqual(rejected.status_code, 400)
            check.assertIn(f'id="error_{name}"', rejected.content.decode())
            if name in ("amount", "unit"):
                error_text = ("The amount cannot be negative." if name == "amount"
                              else "Use the unit specified in the request.")
                failed = dict(data, retry="1", **{"answer_" + name: value})
                check.assertEqual(draft(rejected), failed)
                english = submit(visitor, url, dict(failed, language="en"))
                check.assertEqual((english.status_code, draft(english)), (200, failed))
                error, = elements(parse_html(english.content.decode()), id="error_" + name)
                check.assertIn(error_text, error)
                fixed = submit(visitor, url, dict(draft(english), language="es",
                                                  **{"answer_" + name: answers[name]}))
                check.assertEqual((fixed.status_code, draft(fixed)), (200, data))
                check.assertNotIn('role="alert"', fixed.content.decode())

        incomplete = dict(data)
        incomplete.pop("answer_" + missing)
        incomplete.update(category="datos", form_id="document-v1", accepted="true")
        expected_error = {
            "validity": "State when the document is valid.",
            "duration": "Specify how many hours a session lasts.",
            "conditions": "Describe the method and test conditions.",
            "precision": "Specify the precision in the same unit as the measurement.",
            "consequences": "Describe the consequences of the decision.",
            "criteria": "Describe the criteria used to assess the evidence.",
        }[missing]
        combined = submit(visitor, url, dict(incomplete, citation=" "))
        check.assertEqual(combined.status_code, 400)
        for field in ("citation", "answer_" + missing):
            check.assertIn(f'href="#{field}"', combined.content.decode())
        translated = submit(visitor, url, dict(draft(combined), language="en"))
        check.assertEqual(translated.status_code, 200)
        error, = elements(parse_html(translated.content.decode()), id="error_" + missing)
        check.assertIn(expected_error, error)
        check.assertIn(f'href="#answer_{missing}"', translated.content.decode())
        back = submit(visitor, url, dict(draft(translated), language="es"))
        check.assertEqual((back.status_code, draft(back)), (200, draft(combined)))
        rejected = submit(visitor, url, incomplete)
        check.assertEqual(rejected.status_code, 400)
        check.assertNotIn("<A>", rejected.content.decode())
        saved = draft(rejected)
        check.assertEqual(saved, dict(data, retry="1", **{"answer_" + missing: ""}))
        translated = submit(visitor, url, dict(saved, language="en"))
        check.assertEqual((translated.status_code, draft(translated)), (200, saved))
        invalid, = elements(parse_html(translated.content.decode()), **{"aria-invalid": "true"})
        check.assertEqual(dict(invalid.attributes)["aria-describedby"], "error_" + missing)
        error, = elements(parse_html(translated.content.decode()), id="error_" + missing)
        check.assertIn(expected_error, error)
        saved["answer_" + missing] = answers[missing]
        fixed = submit(visitor, url, dict(saved, language="es"))
        check.assertNotIn('role="alert"', fixed.content.decode())
        check.assertEqual(draft(fixed), data)
        check.assertEqual((records.count(), PublicSource.objects.count()), before)

        sent = submit(visitor, url, draft(fixed))
        check.assertEqual(sent.status_code, 302)
        original, = requests(key)[uid]["validations"].values()
        check.assertEqual(submit(visitor, url, data).url, sent.url)
        changed = dict(data, **{"answer_" + missing: "3"})
        check.assertEqual(submit(visitor, url, changed).status_code, 400)
        check.assertEqual((records.count(), PublicSource.objects.count()), (before[0] + 1, before[1] + 1))
        response = records.last()
        check.assertEqual(response.kind, "help.response")
        check.assertEqual(response.data["answers"], answers)
        case = requests(key)[uid]
        check.assertIsNone(case["accepted"])
        task, = case["validations"].values()
        check.assertEqual(task.task_id, str(response.pk))
        check.assertEqual(task.question_id, "P1")
        check.assertEqual(task.skill, response.data["validation_skill"])
        check.assertEqual(task, original)
        check.assertNotIn(task.target_version, versions)
        versions.add(task.target_version)
        check.assertEqual(records.filter(kind="validation.source").count(), 1)
        check.assertFalse(availability(key)["P1"]["ready"])
        receipt = visitor.get(sent.url).content.decode()
        check.assertIn("En espera de verificación", receipt)
        check.assertIn("Luna", receipt)
        check.assertNotIn("<A>", receipt)
        check.assertIn(answers[missing].splitlines()[0], receipt)
        check.assertEqual(submit(visitor, sent.url, data).status_code, 405)
        # El mismo cliente y token CSRF acaban de obtener un comprobante válido.
        for target, action in (("/nueva/", "activate"), ("/gestion" + path, "pause"),
                               ("/gestion" + path, "budget"), ("/gestion" + sent.url, "examining")):
            forged = dict(data, action=action, question="Alta ajena", daily_founder_tokens=999,
                          status="examining", reason="Cambio ajeno", revision="0", is_superuser=True)
            check.assertEqual(submit(visitor, target, forged).status_code, 403)
        check.assertEqual(Project.objects.get().settings_snapshot, project.settings_snapshot)
        check.assertFalse(is_paused(key))
        check.assertFalse(SourceReview.objects.exists())
        check.assertEqual(records.last().pk, response.pk)
        if uid == "H12":
            # El alta conserva la grafía original incluso al repetir el mismo valor con coma.
            for amount in ("24,50", "25.00"):
                conflict = submit(visitor, url, dict(data, answer_amount=amount))
                check.assertEqual(conflict.status_code, 400)
                check.assertIn('href="' + url + '"', conflict.content.decode())
            check.assertEqual(records.last().data["answers"], answers)
            unavailable_version(visitor, path, url, data, sent.url)
            check.assertEqual((records.count(), PublicSource.objects.count()), (before[0] + 1, before[1] + 1))
            verify(key, uid, actor_id="Iris", response_sequence=response.sequence, accepted=True,
                   consumers=[], reason="El anexo aclara el cobro por turno.")
            check.assertEqual(submit(visitor, url, data).url, sent.url)
            check.assertEqual(submit(visitor, url, changed).status_code, 400)
            late = submit(visitor, url, dict(data, contribution_id=str(uuid4())))
            check.assertEqual(late.status_code, 400)
            check.assertEqual(draft(late)["answer_billing_unit"], "shift")
            check.assertIn("Se paga el turno completo.", late.content.decode())

    check.assertEqual(PublicSource.objects.count(), 7)
    check.assertEqual(records.filter(kind="help.response").count(), 6)
    # Una fuente y cuatro respuestas para agentes. La decisión exige una persona.
    check.assertCountEqual([t.request_id for t in reviews.pending_tasks(key)], [None, "H04", "H20", "H21", "H23"])
    decision, = requests(key)["H22"]["validations"].values()
    with check.assertRaises(ValueError):
        reviews.assign(key, decision, candidates=[candidate(decision, "Sol")])
    from servidor.investigacion.ayuda import private_cases
    card, = [c for c in private_cases(key, user=admin, include_public=True) if c["request"].data["request_id"] == "H22"]
    check.assertEqual(card["pending"][0]["stage"], "intervention")
    with check.assertRaises(ValueError):
        next_stage(card["request"].data, [], False)
    check.assertFalse(any(elements(parse_html(visitor.get(spontaneous).content.decode()), id="answer_origin")))
    check.assertEqual(get_user_model().objects.get().pk, admin.pk)
    quote_contract(admin)
    quote_without_scripts(admin)
    clarification_contract(admin)
    changed_billing_unit(admin)
    review_history_contract()
    private_contrast_contract()
    print("5 tipos · 6 formularios · 6 respuestas · 1 aporte espontáneo")


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise()
