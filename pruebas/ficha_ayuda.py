"""Vista 24. Controles y efectos de la ficha compartidos por los recorridos de ayuda."""
from unittest.mock import patch

from django.db import transaction
from django.test.html import parse_html

from pruebas.idioma_case import elements, language_destination
from pruebas.idioma_selector import notice_form
from pruebas.portal_case import check, submit
from pruebas.salas import QUOTE_EFFECTS


DISCOUNT = "Para comparar alternativas falta confirmar el descuento"


def card(browser, panel, uid="H997", lang="es"):
    page = browser.get(panel, HTTP_ACCEPT_LANGUAGE=lang)
    check.assertEqual(page.status_code, 200)
    item, = elements(parse_html(page.content.decode()), "article", id="ayuda-" + uid)
    return item


def actions(item):
    result = {}
    for form in elements(item, "form"):
        button, = elements(form, "button", name="action")
        action = dict(button.attributes)["value"]
        check.assertNotIn(action, result)
        check.assertEqual(bool(list(elements(form, "input", name="responsible"))), action == "delegate")
        if action == "provide_evidence":
            for tag, name in (("textarea", "evidence"), ("input", "reference")):
                field, = elements(form, tag, name=name)
                check.assertIn("required", dict(field.attributes))
            check.assertTrue(any(elements(form, "input", name="intervention_uid", type="hidden")))
            check.assertFalse(any(dict(field.attributes).get("name", "").startswith("target_")
                                  for field in elements(form, "input")))
        elif action not in ("answer", "clarify"):
            reason, = elements(form, "textarea", name="reason")
            check.assertIn("required", dict(reason.attributes))
        else:
            response, = elements(form, "textarea", name="response")
            check.assertIn("required", dict(response.attributes))
        if action not in ("accept", "extend"):
            check.assertFalse(list(elements(form, "input", name="consumers")))
        excerpts = list(elements(form, "textarea", name="excerpt"))
        check.assertEqual(len(excerpts), 2 if action == "accept" else 0)
        for field in excerpts:
            check.assertIn("required", dict(field.attributes))
        result[action] = {attrs["name"]: attrs["value"] for node in elements(form, "input", type="hidden")
                          if (attrs := dict(node.attributes))["name"] != "csrfmiddlewaretoken"}
        check.assertIn("revision", result[action])
    if "provide_evidence" in result:
        check.assertTrue({"accept", "extend"}.isdisjoint(result))
    return result


def management_language(page, endpoint, lang):
    form = notice_form(page, endpoint, lang)
    check.assertTrue(any(elements(form, "input", type="hidden", name="help_notice")))
    return form


def translate_management(browser, response, endpoint, lang):
    form = management_language(parse_html(response.content.decode()), endpoint, lang)
    fields = {a["name"]: a["value"] for node in elements(form, "input", type="hidden")
              if (a := dict(node.attributes))}
    reason, = elements(form, "textarea", name="reason")
    result = browser.post(endpoint, dict(fields, reason="".join(reason.children), language=lang))
    check.assertEqual((result.status_code, result.headers["Content-Language"]), (409, lang))
    check.assertIn("no-store", result.headers["Cache-Control"])
    return result


def conflict(browser, endpoint, fields, *changes, kept=True):
    """Solo se devuelve el borrador de la operación y la respuesta que siguen vigentes."""
    response = submit(browser, endpoint, fields)
    check.assertEqual(response.status_code, 409)
    check.assertIn("no-store", response.headers["Cache-Control"])
    page = parse_html(response.content.decode())
    uid = endpoint.split("?")[0].rstrip("/").split("/")[-1]
    notice, = elements(page, id="cambio-" + uid, role="alert")
    for label in changes:
        check.assertIn(label, str(notice))
    item, = elements(page, "article", id="ayuda-" + uid)
    panel = endpoint.split("ayuda/")[0]
    query = "?" + endpoint.split("?", 1)[1] if "?" in endpoint else ""
    if fields["action"] in ("delegate", "alternatives", "detail", "decline"):
        selected = management_language(page, endpoint, "en")
        check.assertEqual(any(elements(selected, "button", name="action", value=fields["action"])), kept)
    else:
        check.assertEqual(language_destination(page), panel + query)
    check.assertTrue(list(elements(page, "a", href=panel + query + "#ayuda-" + uid)))
    check.assertEqual(len(list(elements(page, "article"))), 1)
    check.assertFalse(list(elements(page, "input", type="checkbox", checked=None)))
    check.assertFalse(any(t.children for t in elements(item, "textarea", name="excerpt")))
    name = "response" if fields["action"] in ("answer", "clarify") else "reason"
    if fields["action"] == "provide_evidence":
        name = "evidence"
        check.assertEqual(any(elements(item, "input", name="reference", value=fields["reference"])), kept)
    filled = [t for t in elements(item, "textarea") if t.children]
    if kept:
        detail, = elements(item, "details", id="revisar-motivo")
        check.assertIn("open", dict(detail.attributes))
        button, = elements(detail, "button", value=fields["action"])
        check.assertIn("Confirmar y enviar" if response["Content-Language"] == "es" else "Confirm and submit", button)
        field, = elements(detail, "textarea", name=name)
        check.assertEqual(filled, [field])
        check.assertEqual(field.children, [fields[name]])
        form, = elements(detail, "form", action=endpoint)
        for key in ("response_sequence", "evidence_sequence"):
            if key in fields:
                check.assertTrue(list(elements(form, "input", name=key, value=str(fields[key]))))
        check.assertFalse(list(elements(detail, "input", name="responsible", value=fields.get("responsible", ""))))
    else:
        check.assertNotIn(fields[name], response.content.decode())
        check.assertFalse(filled)
        check.assertNotIn("revisar-motivo", [dict(node.attributes).get("id") for node in elements(page)])
    check.assertNotIn(fields[name], str(dict(browser.session)))
    return item


def check_waiting(owner, panel, original, path, source):
    from servidor.investigacion import ayuda

    with patch.object(ayuda, "time", return_value=original.occurred_at.timestamp() + 2 * 3600 + 15 * 60 + 1):
        waiting = card(owner, panel)
        english = card(owner, panel, lang="en")
    check.assertIn("2 horas, 15 minutos", str(waiting).replace("\xa0", " "))
    check.assertIn("2 hours, 15 minutes", str(english).replace("\xa0", " "))
    for label in ("Esperando una respuesta", "Revisión documental", "Criterios de aceptación",
                  "La referencia permite localizar", "La solicitud seguirá abierta y quedará sin responsable.",
                  "Tiempo de espera", "Debe actuar ahora", "Coordinación", "Verifica la respuesta",
                  "P23 ·", "P31 ·", DISCOUNT, "Validar este dato y autorizar su uso"):
        check.assertIn(label, str(waiting))
    for label in ("Waiting time", "Request coordinator", "Response reviewer", "Who acts next",
                  "To compare alternatives, we still need to confirm the discount"):
        check.assertIn(label, str(english))
    check.assertNotIn("También espera a", str(waiting))
    for item in (waiting, english):
        annual, offers = elements(item, "div", **{"class": "branch-effect"})
        check.assertFalse(list(elements(annual, "a")))
        link, = elements(offers, "a", href=path + "?pregunta=P30#ficha")
        check.assertEqual(owner.get(dict(link.attributes)["href"]).status_code, 200)
    check.assertNotIn("pendiente de validación", str(waiting))
    check.assertNotIn("/fuentes/", str(waiting))
    public_card = str(card(owner, panel, "H04"))
    for label in (f"/fuentes/{source.pk}/", "Iris", "Cotización completa.", "Uso autorizado",
                  "Quedan solicitudes abiertas", "P17", "P30"):
        check.assertIn(label, public_card)
    check.assertNotIn("Insumos disponibles", public_card)
    return waiting


def check_declined(owner, panel, path, original, guest):
    unassigned = owner.get(panel).content.decode()
    for label in ("Sin asignar", "Sigue abierta · Sin responsable", "Asignar responsable",
                  "4 gestiones · 0 dictámenes", DISCOUNT):
        check.assertIn(label, unassigned)
    live, = elements(card(owner, panel, "H04"), "a", href=path + f"ayuda/H04/{original.event_id}/")
    check.assertEqual(guest.get(dict(live.attributes)["href"]).status_code, 200)


def check_validated(owner, panel, path, url):
    for lang, effect, discount_text, counts in (
        ("es", QUOTE_EFFECTS["P23"], DISCOUNT,
         "4 gestiones · 3 dictámenes"),
        ("en", "We can now calculate the annual cost of the room.", "we still need to confirm the discount",
         "4 management actions · 3 assessments"),
    ):
        item = card(owner, panel, "H04", lang)
        annual, alternatives = elements(item, "div", **{"class": "branch-effect"})
        check.assertFalse(list(elements(item, "a", href=url)))
        check.assertIn(effect, str(annual))
        check.assertIn(discount_text, str(alternatives))
        check.assertTrue(list(elements(alternatives, "a", href=path + "?pregunta=P30#ficha")))
        check.assertIn(counts, str(item))
        check.assertNotIn("Tiempo de espera", str(item))


def check_reassignment(owner, panel, endpoint, decline):
    declined = card(owner, panel)
    for label in ("Declinada", "DelegadoPrivado → Sin asignar", decline["reason"], "Esperando una respuesta",
                  "Sigue abierta · Sin responsable", "Asignar responsable", "Administración",
                  "Historial privado · 2 gestiones · 0 dictámenes"):
        check.assertIn(label, str(declined))
    english = card(owner, panel, lang="en")
    for label in ("Still open · Unassigned", "Assign a coordinator",
                  "Private history · 2 management actions · 0 assessments"):
        check.assertIn(label, str(english))
    check.assertNotIn("decline", actions(declined))
    check.assertTrue(list(elements(declined, "a", href="#asignar-H997")))
    check.assertTrue(list(elements(declined, "input", id="asignar-H997", name="responsible")))
    with transaction.atomic():
        assignment = dict(actions(declined)["delegate"], action="delegate", responsible="Sede Norte",
                          reason="Atención de la consulta.")
        check.assertEqual(submit(owner, endpoint, assignment).status_code, 302)
        assigned = card(owner, panel)
        check.assertIn("Sede Norte", str(assigned))
        check.assertIn("decline", actions(assigned))
        check.assertNotIn("Sigue abierta", str(assigned))
        transaction.set_rollback(True)
