"""T015 y T042. Pestañas, cambios de idioma y seguimiento privado de la ayuda."""

from unittest.mock import patch
from urllib.parse import unquote_plus
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.test.html import parse_html

from pruebas.ficha_ayuda import actions, card, conflict, management_language
from pruebas.graph_case import shared
from pruebas.idioma_case import elements
from pruebas.portal_case import activation_tab, check, client, grant_control, submit
from pruebas.structure_case import split_example


def check_management_links(doc, marker):
    """Incluir los destinos que un botón puede sustituir al enviar un formulario."""
    for node in elements(doc):
        if node.name == "form" and any(elements(node, "textarea", name="reason")):
            check.assertEqual(dict(node.attributes).get("method"), "post")
        for key, value in node.attributes:
            if key in ("href", "action", "formaction") or (key == "value" and ("name", "next") in node.attributes):
                check.assertNotIn(marker, unquote_plus(value))
            if key == "formmethod":
                check.assertEqual(value.lower(), "post")


def management_fields(response, endpoint, lang, action=None, reason=None):
    """Leer el formulario asociado al selector, incluidos los saltos que parse_html compacta."""
    from django.utils.html import escape
    from pruebas.source_case import textarea_value

    uid = endpoint.split("?")[0].rstrip("/").split("/")[-1]
    check.assertEqual((response.status_code, response["Content-Language"]), (409, lang))
    check.assertIn("no-store", response["Cache-Control"])
    check.assertNotIn("Location", response.headers)
    html = response.content.decode()
    doc = parse_html(html)
    notice, = elements(doc, id="cambio-" + uid, role="alert")
    check.assertIn("Tu envío no se registró." if lang == "es" else "Your submission was not saved.", notice)
    item, = elements(doc, "article")
    check.assertEqual(dict(item.attributes)["id"], "ayuda-" + uid)
    form = management_language(doc, endpoint, "es" if lang == "en" else "en")
    check.assertEqual(html.count("Borrador" + uid), int(bool(reason)))
    check_management_links(doc, "Borrador" + uid)
    fields = {a["name"]: a["value"] for node in elements(form, "input", type="hidden")
              if (a := dict(node.attributes))}
    if action:
        check.assertIn("Delegada" if lang == "es" else "Delegated", str(notice))
        detail, = elements(item, "details", id="revisar-motivo", open=None)
        check.assertIn(form, list(elements(detail, "form")))
        button, = elements(form, "button", name="action", value=action)
        check.assertIn("Confirmar y enviar" if lang == "es" else "Confirm and submit", button)
        field, = elements(form, "textarea", name="reason")
        check.assertEqual([t for t in elements(doc, "textarea") if t.children], [field] if reason else [])
        form_id = dict(form.attributes)["id"]
        raw = html.split(f'id="{form_id}"', 1)[1].split("</form>", 1)[0]
        check.assertIn(">\n" + escape(reason) + "</textarea>", raw)
        fields["reason"] = textarea_value(raw, "reason")
        check.assertEqual(fields["reason"], reason)
    else:
        check.assertIn("No se conservó el texto." if lang == "es" else "Your text was discarded.", str(notice))
        check.assertFalse(any(elements(item, id="revisar-motivo")))
        check.assertTrue(any(elements(item, "button", name="action", value="detail")))
    return fields


def two_tabs(user, panel, records, uid):
    """Los dos avisos comparten la sesión. Cada selector envía solo su formulario."""
    from servidor.portal import LANGUAGE_COOKIE_NAME

    browser = client()
    browser.force_login(user)
    endpoint = panel + f"ayuda/{uid}/?consumo=mes"
    spanish = actions(card(browser, panel, uid, "es"))
    english = actions(card(browser, panel, uid, "en"))
    check.assertEqual(spanish["detail"]["revision"], english["decline"]["revision"])
    moved = dict(english["delegate"], action="delegate", responsible="Equipo de tarde", reason="Cambio de turno")
    check.assertEqual(submit(browser, endpoint, moved).status_code, 302)
    latest = records.last()

    tabs = {}
    for lang, original, action in (("es", spanish, "detail"), ("en", english, "decline")):
        browser.defaults["HTTP_ACCEPT_LANGUAGE"] = lang
        reason = f'Borrador{uid} <{action}> & "turno"'
        response = submit(browser, endpoint, dict(original[action], action=action, reason=reason))
        tabs[action] = management_fields(response, endpoint, lang, action, reason)
        check.assertEqual(records.last(), latest)

    tabs["detail"]["reason"] = "\n" + tabs["detail"]["reason"] + "\n  Otro turno"
    for action, lang in (("detail", "en"), ("decline", "es"), ("detail", "es")):
        fields = tabs[action]
        response = browser.post(endpoint, dict(fields, reason=fields["reason"].replace("\n", "\r\n"), language=lang))
        tabs[action] = management_fields(response, endpoint, lang, action, fields["reason"])
        check.assertEqual(browser.cookies[LANGUAGE_COOKIE_NAME].value, lang)
        check.assertEqual(records.last(), latest)
    check.assertNotIn("Borrador" + uid, str(dict(browser.session)))
    check.assertNotIn("Borrador" + uid, browser.get(panel).content.decode())
    for change in (dict(language=["es", "en"]), dict(language="fr"), dict(action="detail", language="en"),
                   dict(language="en", revision=latest.sequence + 1), dict(language="en", request_uid=str(uuid4())),
                   dict(language="en", help_notice="inválido"), dict(action="alternatives"), {}):
        check.assertEqual(browser.post(endpoint, dict(tabs["detail"], **change)).status_code, 400)
    another = client()
    another.force_login(user)
    another.get(panel)
    check.assertEqual(submit(another, endpoint, dict(tabs["detail"], language="en")).status_code, 400)
    check.assertEqual(records.last(), latest)
    final = dict(tabs["decline"], action="decline", reason="Sin disponibilidad de tarde.")
    for _ in range(2):
        check.assertEqual(browser.post(endpoint, final).url, panel + "?consumo=mes#ayuda-" + uid)
    check.assertEqual(records.filter(kind="help.management", data__action="decline", reason=final["reason"],
                                     data__request_id=uid).count(), 1)
    check.assertFalse(records.filter(kind="help.management", data__request_id="H996").exists())
    # «Pedir detalle» sigue disponible, pero la revisión de la otra pestaña cambió.
    declined = records.last()
    fields = tabs["detail"]
    for lang in ("en", "es"):
        fields = management_fields(browser.post(endpoint, dict(fields, language=lang)), endpoint, lang)
        check.assertEqual(records.last(), declined)


def same_action_tabs(user, private):
    """Dos pestañas de una ficha y una tercera con el mismo código y revisión en otro proyecto."""
    from servidor.administracion.proyectos import activate
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline

    browser = client()
    browser.force_login(user)
    marker = "BorradorH997"

    def prepare(site):
        project = activate(user=user, question=f"¿Cuánto cuesta el turno en la sede {site}?")
        ayuda.request_help(project.pk, project.root_id, request_id="H997", **private)
        panel = f"/gestion/p/{project.pk}/"
        endpoint = panel + "ayuda/H997/?consumo=mes"
        initial = actions(card(browser, panel + "?consumo=mes"))
        delegation = dict(initial["delegate"], action="delegate", responsible=f"Mesa {site}", reason="Relevo")
        check.assertEqual(submit(browser, endpoint, delegation).status_code, 302)
        return endpoint, initial["detail"], timeline(project.pk)

    north, original, north_rows = prepare("Norte")
    south, other, south_rows = prepare("Sur")
    check.assertEqual(original["sequence"], other["sequence"])
    check.assertNotEqual(original["request_uid"], other["request_uid"])
    before = north_rows.last(), south_rows.last()

    def draft(endpoint, fields, shift):
        reason = f'{marker} <turno> & "día" ?turno={shift}#hora'
        response = submit(browser, endpoint, dict(fields, action="detail", reason=reason))
        return management_fields(response, endpoint, "es", "detail", reason)

    def switch(endpoint, fields, lang):
        response = browser.post(endpoint, dict(fields, language=lang))
        return management_fields(response, endpoint, lang, "detail", fields["reason"])

    # Se comparten todas las cookies. Cada pestaña conserva solo los controles de su propio 409.
    first = draft(north, original, "mañana")
    second = draft(north, original, "tarde")
    third = draft(south, other, "noche")
    check.assertEqual(first["request_uid"], original["request_uid"])
    check.assertEqual(second["request_uid"], original["request_uid"])
    check.assertEqual(third["request_uid"], other["request_uid"])
    check.assertEqual(first["revision"], second["revision"])
    check.assertEqual(first["revision"], third["revision"])
    first = switch(north, first, "en")
    third = switch(south, third, "en")
    second = switch(north, second, "en")
    first = switch(north, dict(first, reason=first["reason"] + "\n  Revisar la fecha."), "es")
    # Vaciar el campo tampoco debe recuperar el último motivo de la sesión.
    second = switch(north, dict(second, reason=""), "es")
    second = switch(north, dict(second, reason=marker + " Revisar el turno de tarde."), "en")
    second = switch(north, second, "es")
    check.assertNotIn(marker, str(dict(browser.session)))
    check.assertNotIn(marker, str(browser.cookies))

    # El aviso de otro proyecto tampoco sirve con el identificador de la ficha de destino.
    for path, source, target in ((south, first, third), (north, third, second)):
        crossed = dict(source, request_uid=target["request_uid"])
        for attempt in (dict(crossed, language="en"), dict(crossed, action="detail")):
            rejected = browser.post(path, attempt)
            check.assertEqual(rejected.status_code, 400)
            check.assertNotIn(marker, rejected.content.decode())
    check.assertEqual((north_rows.last(), south_rows.last()), before)

    confirmed = browser.post(north, dict(first, action="detail"))
    check.assertEqual(confirmed.status_code, 302)
    check.assertEqual(confirmed.url, north.split("ayuda/")[0] + "?consumo=mes#ayuda-H997")
    panel = browser.get(confirmed.url)
    check.assertEqual(panel.status_code, 200)
    check.assertEqual(panel.content.decode().count(marker), 1)
    check_management_links(parse_html(panel.content.decode()), marker)
    # El motivo confirmado aparece en el historial privado, nunca en un campo de la segunda pestaña.
    expired = browser.post(north, dict(second, language="en"))
    check.assertEqual(expired.status_code, 409)
    html = expired.content.decode()
    check.assertIn("Your text was discarded.", html)
    check.assertEqual(html.count(marker), 1)
    doc = parse_html(html)
    history, = elements(doc, "details", **{"class": "box case-history"})
    check.assertIn("turno=mañana", str(history))
    check_management_links(doc, marker)
    check.assertFalse(any(t.children for t in elements(doc, "textarea", name="reason")))
    switch(south, third, "es")
    decisions = north_rows.filter(kind="help.management", data__action="detail")
    check.assertEqual(list(decisions.values_list("reason", flat=True)), [first["reason"]])
    check.assertEqual(south_rows.last(), before[1])


def discarded_actions(page, endpoint, lang, label, marker):
    """El selector solo traduce el aviso. Cada gestión disponible empieza en blanco."""

    html = page.content.decode()
    doc = parse_html(html)
    notice, = elements(doc, role="alert", id="cambio-H997")
    check.assertIn(label, str(notice))
    check.assertIn("No se conservó el texto." if lang == "es" else "Your text was discarded.", str(notice))
    check.assertNotIn(marker, html)
    check.assertFalse(any(elements(doc, id="revisar-motivo")))
    check.assertFalse(any(t.children for t in elements(doc, "textarea")))
    selector = management_language(doc, endpoint, "en" if lang == "es" else "es")
    check.assertEqual({dict(i.attributes)["name"] for i in elements(selector, "input")},
                      {"csrfmiddlewaretoken", "help_notice"})
    check.assertFalse(any(elements(selector, "textarea")))
    item, = elements(doc, "article", id="ayuda-H997")
    fresh = actions(item)
    for fields in fresh.values():
        check.assertNotIn("help_notice", fields)
    return fresh


def forecast_during_translation(owner, records, request, annual_event):
    """Dos pestañas piden detalles de la misma revisión mientras cambian las ramas."""
    from django.utils.html import escape
    from pruebas.ficha_ayuda import management_language
    from pruebas.portal_case import activation_tab
    from servidor.investigacion import ayuda
    from servidor.investigacion.grafo import depend

    uid = request.data["request_id"]
    panel = f"/gestion/p/{request.project_id}/"
    endpoint = panel + f"ayuda/{uid}/"
    first, second = activation_tab(owner, "es"), activation_tab(owner, "en")
    original = actions(card(first, panel, uid))
    other = actions(card(second, panel, uid, "en"))
    moved = dict(original["delegate"], action="delegate", responsible="Mesa de tarde", reason="Relevo")
    check.assertEqual(submit(owner, endpoint, moved).status_code, 302)
    revision = records.last().sequence

    def read(response, lang, reason, elapsed, forecast):
        check.assertEqual((response.status_code, response["Content-Language"]), (409, lang))
        check.assertIn("no-store", response["Cache-Control"])
        html = response.content.decode()
        page = parse_html(html)
        alert, = elements(page, id="cambio-" + uid, role="alert")
        check.assertIn("Delegada" if lang == "es" else "Delegated", alert)
        check.assertIn("Tiempo de espera" if lang == "es" else "Waiting time", alert)
        check.assertIn(elapsed, str(alert).replace("\xa0", " "))
        check.assertIn(forecast, alert)
        check.assertNotIn("ConsultaDeAforo", html)
        item, = elements(page, "article", id="ayuda-" + uid)
        check.assertIn(elapsed, str(item).replace("\xa0", " "))
        form = management_language(page, endpoint, "en" if lang == "es" else "es")
        button, = elements(form, "button", name="action", value="detail")
        check.assertIn("Confirmar y enviar" if lang == "es" else "Confirm and submit", button)
        check.assertEqual(dict(button.attributes)["aria-describedby"], "cambio-" + uid)
        field, = elements(form, "textarea", name="reason")
        check.assertIn("required", dict(field.attributes))
        check.assertTrue({"readonly", "disabled"}.isdisjoint(dict(field.attributes)))
        check.assertEqual(field.children, [" ".join(reason.split())])
        check.assertEqual(html.count("BorradorTurno"), 1)
        check.assertIn(">\n" + escape(reason) + "</textarea>", html)
        fields = actions(item)["detail"]
        check.assertEqual(fields["revision"], str(revision))
        return dict(fields, reason=reason)

    venue, date = "BorradorTurnoA · ¿Qué sede?", "BorradorTurnoB · ¿Qué fecha?"
    with patch.object(ayuda, "time", return_value=request.occurred_at.timestamp() + 1) as clock:
        left = submit(first, endpoint, dict(original["detail"], action="detail", reason=venue))
        right = submit(second, endpoint, dict(other["detail"], action="detail", reason=date))
        left = read(left, "es", venue, "Menos de un minuto", "1 de 2 podría avanzar.")
        right = read(right, "en", date, "Less than a minute", "1 of 2 could move forward.")
        check.assertEqual(records.last().sequence, revision)

        # P23 abre su propia solicitud. P31 sigue esperando a P30.
        change = ayuda.request_help(request.project_id, annual_event, request_id="H995", actor_id="Vega",
                                    category="datos", need="ConsultaDeAforo", attempts="Directorio",
                                    action="Confirmar el aforo anual", responsible="Oficina")
        clock.return_value += 77 * 3600
        edited = venue + '\n  Precisar <turno> & "tarifa".'
        left = submit(first, endpoint, dict(left, language="en", reason=edited.replace("\n", "\r\n")))
        left = read(left, "en", edited, "3 days, 5 hours", "0 of 2 could move forward.")
        right = submit(second, endpoint, dict(right, language="es"))
        read(right, "es", date, "3 días, 5 horas", "0 de 2 podrían avanzar.")
        check.assertEqual(records.last(), change)

        # Ahora P30 también necesita la tarifa y es la única que podría avanzar.
        added = depend(request.project_id, consumer="P30", prerequisite="P17", actor_id="Vega",
                       reason="Descuento sobre la tarifa vigente")
        clock.return_value += 6 * 24 * 3600
        left = submit(first, endpoint, dict(left, language="es"))
        final = read(left, "es", edited, "1 semana, 2 días", "1 de 3 podría avanzar.")
        check.assertEqual(records.last(), added)
        check.assertNotIn("BorradorTurno", str(dict(first.session)))

    confirmed = dict(final, action="detail", reason=edited + " Confirmado.")
    for _ in range(2):
        check.assertEqual(submit(first, endpoint, confirmed).url, panel + "#ayuda-" + uid)
    saved, = records.filter(sequence__gt=added.sequence)
    check.assertEqual((saved.kind, saved.data["action"], saved.reason),
                      ("help.management", "detail", confirmed["reason"]))


def version_during_translation(user, panel, records, project, private):
    """H997 sigue en espera con otra versión. Solo la confirmación nueva puede registrarse."""
    from django.contrib.auth import get_user_model
    from pruebas.ficha_ayuda import translate_management
    from pruebas.panel_case import pause
    from pruebas.pause_case import pause_form, translate_notice
    from servidor.administracion.proyectos import activate
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.grafo import reopen
    from servidor.investigacion.history import record_version

    browser = client()
    browser.force_login(user)
    endpoint = panel + "ayuda/H997/"
    managed = records.filter(kind="help.management", data__request_id="H997")
    stale = actions(card(browser, panel))
    tab = activation_tab(browser, "es")
    plan = pause_form(tab.get(panel))

    def delegate(team):
        data = dict(actions(card(browser, panel))["delegate"], action="delegate",
                    responsible=team, reason="Relevo de ensayo")
        check.assertEqual(submit(browser, endpoint, data).status_code, 302)
        return records.last()

    first = delegate("Equipo de noche")
    pause_reason = "PausaT042 por el turno anterior"
    control = submit(tab, panel, dict(plan, reason=pause_reason))
    check.assertEqual(control.status_code, 409)
    reason = 'BorradorT042 <espera> & "versión"'
    response = submit(browser, endpoint, dict(stale["detail"], action="detail", reason=reason))
    check.assertEqual(response.status_code, 409)
    doc = parse_html(response.content.decode())
    item, = elements(doc, "article")
    pending = dict(actions(item)["detail"], reason=reason)
    check.assertEqual(pending["revision"], str(first.sequence))
    check.assertIn("help_notice", pending)
    check.assertEqual(records.last(), first)
    english_tab = activation_tab(browser, "es")
    english = translate_management(english_tab, response, endpoint, "en")
    check.assertIn("BorradorT042", english.content.decode())

    # Dos proyectos usan el mismo código. Tampoco se admite intercambiar solicitudes.
    other = activate(user=user, question="¿Qué equipo cubre la otra sede?")
    foreign = ayuda.request_help(other.pk, other.root_id, request_id="H997", **private)
    for path in (f"/gestion/p/{other.pk}/ayuda/H997/", panel + "ayuda/H996/"):
        for attempt in (dict(pending, language="en"), dict(pending, action="detail")):
            rejected = submit(browser, path, attempt)
            check.assertEqual(rejected.status_code, 400)
            check.assertNotIn("BorradorT042", rejected.content.decode())
    check.assertEqual(timeline(other.pk).last(), foreign)
    check.assertEqual(records.last(), first)

    # La sesión y el aviso son los originales, pero la cuenta perdió el permiso.
    with transaction.atomic():
        get_user_model().objects.filter(pk=user.pk).update(is_superuser=False)
        for session, attempt in ((browser, dict(pending, language="en")), (english_tab, dict(pending, language="es")),
                                 (browser, dict(pending, action="detail"))):
            denied = submit(session, endpoint, attempt)
            check.assertEqual(denied.status_code, 403)
            check.assertTrue(denied.wsgi_request.user.is_staff)
            for marker in ("BorradorT042", "Equipo de noche", "help_notice"):
                check.assertNotIn(marker, denied.content.decode())
        check.assertEqual(records.last(), first)
        transaction.set_rollback(True)

    # La revisión de H997 no cambia al publicar P17 v2, pero su ficha se archiva.
    with transaction.atomic():
        replacement = record_version(project_id=project.pk, question_id="P17", event_id=uuid4().hex,
                                     version=2, text="¿Qué tarifa se aplica en 2031?", author_id="Sol",
                                     origin="Ensayo", reason="Otro periodo", rule_id="muestra", rule_version=1)
        changed = reopen(project.pk, user=user, previous_event=first.event_id, event_id=replacement.pk,
                         reason="Comprobar la tarifa del año siguiente")
        check.assertEqual(ayuda.requests(project.pk)["H997"]["revision"], first.sequence)
        for page, source, target, message in ((response, "es", "en", "This request was archived."),
                                              (english, "en", "es", "Esta ficha quedó archivada.")):
            archived = translate_management(activation_tab(browser, source), page, endpoint, target)
            check.assertFalse(discarded_actions(archived, endpoint, target, message, "BorradorT042"))
        check.assertEqual(records.last(), changed)
        transaction.set_rollback(True)

    # Si se retira la acción sin cambiar la ficha, también caduca el borrador.
    with transaction.atomic():
        pause(project, user, "pause")
        paused = records.last()
        discarded = translate_management(browser, response, endpoint, "en")
        check.assertNotIn("BorradorT042", discarded.content.decode())
        check.assertNotIn('value="detail"', discarded.content.decode())
        check.assertEqual(records.last(), paused)
        transaction.set_rollback(True)

    with transaction.atomic():
        with editing(project.pk) as locked:
            end = append(locked, project.root_id, kind="project.finish", actor_id="sistema",
                         reason="Fin del ensayo de gestión", data={})
        closed = translate_management(browser, response, endpoint, "en")
        html = closed.content.decode()
        check.assertNotIn("BorradorT042", html)
        check.assertIn("Project finished", html)
        check.assertIn("Your text was discarded.", html)
        check.assertFalse(any(elements(parse_html(html), "button", name="action")))
        public = card(browser, panel, "H04", "en")
        check.assertTrue(any(elements(public, **{"data-status": "validated"})))
        check.assertFalse(actions(public))
        check.assertEqual(records.last(), end)
        transaction.set_rollback(True)

    second = delegate("Equipo de guardia")
    count = managed.count()
    # Un cambio de responsable invalida la gestión, pero no cambia la acción de pausa.
    updated = translate_notice(tab, control, panel, "en")
    check.assertEqual(pause_form(updated)["reason"], pause_reason)
    check.assertNotIn("BorradorT042", updated.content.decode())
    translated = translate_management(browser, response, endpoint, "en")
    returned = translate_management(english_tab, english, endpoint, "es")
    spanish = discarded_actions(returned, endpoint, "es", "Delegada", "BorradorT042")
    check.assertIn("Equipo de guardia", returned.content.decode())
    check.assertEqual(spanish["detail"]["revision"], str(second.sequence))
    # La reconfirmación antigua tampoco puede recuperar el motivo sobre la otra revisión.
    retry = submit(browser, endpoint, dict(pending, action="detail"))
    for page in (translated, retry):
        check.assertEqual(page.status_code, 409)
        html = page.content.decode()
        check.assertIn("Your text was discarded.", html)
        check.assertIn("Delegated", html)
        check.assertIn("Equipo de guardia", html)
        check.assertNotIn("BorradorT042", html)
        check.assertNotIn("PausaT042", html)
        check.assertNotIn("Confirm and submit", html)
        check.assertNotIn('id="revisar-motivo"', html)
    current, = elements(parse_html(translated.content.decode()), "article")
    fresh = actions(current)["detail"]
    check.assertEqual(fresh["revision"], str(second.sequence))
    check.assertNotIn("help_notice", fresh)
    check.assertEqual(records.last(), second)
    check.assertEqual(managed.count(), count)
    for cut in (first.sequence, second.sequence):
        historical = next(c for c in ayuda.private_cases(project.pk, user=user, until=cut)
                          if c["request"].data["request_id"] == "H997")
        check.assertEqual(historical["actions"], ())
        check.assertNotIn(reason, [row.reason for row in historical["history"]])
    for lang in ("es", "en"):
        past = browser.get(panel, {"desde": first.sequence, "hasta": second.sequence},
                           HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(past.status_code, 200)
        check.assertIn("no-store", past.headers["Cache-Control"])
        check.assertNotIn("BorradorT042", past.content.decode())
    final = dict(fresh, action="detail", reason="Precisar el turno de guardia")
    for _ in range(2):
        check.assertEqual(submit(browser, endpoint, final).status_code, 302)
    check.assertEqual(managed.count(), count + 1)
    check.assertEqual(managed.last().reason, final["reason"])
    check.assertFalse(managed.filter(reason=reason).exists())


def check_review_translation(verifier, endpoint, records, stale):
    """La validación vuelve al panel al cambiar de idioma. El motivo no viaja con el selector."""
    from pruebas.idioma_selector import switch_language

    tab = activation_tab(verifier, "es")
    last = records.last()
    for language, target in (("es", "en"), ("en", "es")):
        response = submit(tab, endpoint, stale)
        check.assertEqual((response.status_code, response["Content-Language"]), (409, language))
        doc = parse_html(response.content.decode())
        form, = elements(doc, "details", id="revisar-motivo")
        reason, = elements(form, "textarea", name="reason")
        check.assertEqual(reason.children, [stale["reason"]])
        check.assertEqual([t for t in elements(doc, "textarea") if t.children], [reason])
        button, = elements(form, "button", name="action", value=stale["action"])
        check.assertIn("Confirmar y enviar" if language == "es" else "Confirm and submit", button)
        check_management_links(doc, stale["reason"])
        translated = switch_language(tab, doc, target)
        check.assertNotIn(stale["reason"], translated)
        check.assertEqual(records.last(), last)


def response_during_translation(owner, verifier, panel, records, choices):
    """Una corrección, otra respuesta o la validación dejan atrás el motivo de gestión."""
    from pruebas.ficha_ayuda import translate_management

    endpoint = panel + "ayuda/H997/"
    marker = "Motivo privado de la revisión"

    def drafts(detail):
        # Tras el primer rechazo, ambas pestañas conocen la misma revisión vigente.
        current = records.last()
        reason = f"{marker} {current.sequence}"
        spanish = submit(verifier, endpoint, dict(detail, action="detail", reason=reason))
        check.assertEqual(spanish.status_code, 409)
        english = translate_management(activation_tab(verifier, "es"), spanish, endpoint, "en")
        for page in (spanish, english):
            item, = elements(parse_html(page.content.decode()), "article")
            fields = actions(item)["detail"]
            check.assertEqual(fields["revision"], str(current.sequence))
            check.assertIn("help_notice", fields)
            check.assertEqual(page.content.decode().count(reason), 1)
        check.assertEqual(records.last(), current)
        return spanish, english

    def discard(pages, label_es, label_en):
        current = records.last()
        fresh = {}
        for page, source, target, label in ((pages[0], "es", "en", label_en), (pages[1], "en", "es", label_es)):
            tab = activation_tab(verifier, source)
            translated = translate_management(tab, page, endpoint, target)
            fresh[target] = discarded_actions(translated, endpoint, target, label, marker)
            check.assertNotIn(marker, str(dict(tab.session)))
            for fields in fresh[target].values():
                check.assertEqual(fields["revision"], str(current.sequence))
            check.assertEqual(records.last(), current)
        check.assertEqual(fresh["es"].keys(), fresh["en"].keys())
        return fresh["es"]

    ask = dict(choices["request_clarification"], action="request_clarification",
               criterion="1", reason="Precisar la oficina que cotiza.")
    check.assertEqual(submit(verifier, endpoint, ask).status_code, 302)
    pending = drafts(choices["detail"])
    author = actions(card(owner, panel))
    with transaction.atomic():
        corrected = dict(author["clarify"], action="clarify", response="Oficina Sur · Tarifa corregida")
        check.assertEqual(submit(owner, endpoint, corrected).status_code, 302)
        check.assertEqual(records.last().data["response_sequence"], int(ask["response_sequence"]))
        fresh = discard(pending, "Aclaración recibida", "Clarification received")
        check.assertIn("detail", fresh)
        transaction.set_rollback(True)

    before_reply = actions(card(verifier, panel))["detail"]
    answer = dict(author["answer"], action="answer", response="Oficina Norte · Tarifa de 2031")
    check.assertEqual(submit(owner, endpoint, answer).status_code, 302)
    fresh = discard(pending, "Respuesta recibida", "Response received")
    check.assertIn("detail", fresh)
    check.assertEqual(fresh["accept"]["response_sequence"], str(records.last().sequence))
    pending = drafts(before_reply)
    valid = dict(fresh["accept"], action="accept", reason="Comprobación de la segunda respuesta.",
                 excerpt=["Oficina Norte", "Tarifa de 2031"])
    check.assertEqual(submit(verifier, endpoint, valid).status_code, 302)
    closed = discard(pending, "Insumo validado", "Input validated")
    check.assertEqual(set(closed), {"extend"})
    grant = dict(closed["extend"], action="extend", consumers=["P23"], reason="Autorizar el cálculo anual.")
    check.assertEqual(submit(verifier, endpoint, grant).status_code, 302)
    saved = records.last()
    check.assertEqual((saved.kind, saved.reason), ("help.use", grant["reason"]))
    check.assertFalse(records.filter(reason__contains=marker).exists())


def coordination_drafts(browser, endpoint, previous):
    """La declinación y el cambio de responsable parten de la misma ficha desactualizada."""
    drafts = {}
    for action, source, target, reason in (
        ("decline", "es", "en", "Renuncia privada por cambio de horario."),
        ("delegate", "en", "es", "Delegación privada para cubrir el turno."),
    ):
        tab = activation_tab(browser, source)
        initial = dict(previous[action], action=action, reason=reason)
        if action == "delegate":
            initial["responsible"] = "Coordinación anterior"
        response = submit(tab, endpoint, initial)
        for lang, other in ((source, target), (target, source)):
            check.assertEqual((response.status_code, response["Content-Language"]), (409, lang))
            check.assertIn("no-store", response["Cache-Control"])
            html = response.content.decode()
            doc = parse_html(html)
            notice, = elements(doc, role="alert", id="cambio-H997")
            check.assertIn("Intervención registrada" if lang == "es" else "Intervention recorded", str(notice))
            item, = elements(doc, "article", id="ayuda-H997")
            form = management_language(doc, endpoint, other)
            button, = elements(form, "button", name="action", value=action)
            check.assertIn("Confirmar y enviar" if lang == "es" else "Confirm and submit", button)
            field, = elements(form, "textarea", name="reason")
            check.assertEqual([t for t in elements(item, "textarea") if t.children], [field])
            check.assertEqual(field.children, [reason])
            check.assertEqual(html.count(reason), 1)
            check.assertNotIn(reason, str(dict(tab.session)))
            choices = actions(item)
            check.assertEqual([key for key, data in choices.items() if "help_notice" in data], [action])
            fields = dict(choices[action], reason=field.children[0])
            if action == "delegate":
                # El selector envía también el campo vacío. Hay que elegir de nuevo a quien coordina.
                person, = elements(form, "input", name="responsible")
                check.assertIn("required", dict(person.attributes))
                check.assertNotIn("Coordinación anterior", html)
                fields["responsible"] = dict(person.attributes).get("value", "")
                check.assertEqual(fields["responsible"], "")
            if lang == source:
                response = submit(tab, endpoint, dict(fields, language=target))

        # Ambas acciones son posibles en esta revisión. El aviso solo permite confirmar la suya.
        if action == "decline":
            crossed = dict(fields, action="delegate", responsible="Otro equipo")
        else:
            crossed = dict(fields, action="decline")
            crossed.pop("responsible")
        for invalid in (fields, crossed, dict(fields, language=source, action=action)):
            rejected = submit(tab, endpoint, invalid)
            check.assertEqual(rejected.status_code, 400)
            check.assertNotIn(reason, rejected.content.decode())
        drafts[action] = tab, fields
    return drafts


def coordination_after_reviews(browser, panel, records, previous, record):
    """Confirmar en ambos órdenes sin trasladar el motivo ni alterar los dictámenes."""
    endpoint = panel + "ayuda/H997/"
    before = record()
    previous_events = list(records.values())
    last = records.last()
    drafts = coordination_drafts(browser, endpoint, previous)
    check.assertEqual(records.last(), last)

    for first, second, lang in (("decline", "delegate", "en"), ("delegate", "decline", "es")):
        with transaction.atomic():
            tab, fields = drafts[first]
            confirm = dict(fields, action=first)
            if first == "delegate":
                check.assertEqual(submit(tab, endpoint, confirm).status_code, 400)
                confirm["responsible"] = "Equipo de relevo"
            for _ in range(2):
                check.assertEqual(submit(tab, endpoint, confirm).url, panel + "#ayuda-H997")
            saved = records.last()
            check.assertEqual(saved.sequence, last.sequence + 1)
            check.assertEqual((saved.kind, saved.data["action"], saved.reason, saved.data["responsible"]),
                              ("help.management", first, fields["reason"], confirm.get("responsible")))

            # La segunda gestión sigue disponible, pero exige un motivo nuevo incluso al reasignar.
            other, pending = drafts[second]
            changed = submit(other, endpoint, dict(pending, language=lang))
            check.assertEqual((changed.status_code, changed["Content-Language"]), (409, lang))
            html = changed.content.decode()
            check.assertIn("No se conservó el texto." if lang == "es" else "Your text was discarded.", html)
            check.assertNotIn(pending["reason"], html)
            doc = parse_html(html)
            check.assertFalse(any(t.children for t in elements(doc, "textarea", name="reason")))
            item, = elements(doc, "article", id="ayuda-H997")
            check.assertIn("3 gestiones · 3 dictámenes" if lang == "es" else "3 management actions · 3 assessments",
                           str(item))
            fresh = actions(item)[second]
            check.assertNotIn("help_notice", fresh)
            check.assertEqual(records.last(), saved)
            new = dict(fresh, reason="Nuevo motivo tras comprobar el relevo.")
            if second == "delegate":
                check.assertIn("Assign a coordinator", str(item))
                assignment, = (f for f in elements(item, "form") if any(elements(f, "input", name="responsible")))
                # Intro en el campo de responsable no debe pulsar el botón de asignación.
                implicit = next(node for node in elements(assignment)
                                if node.name == "button" or ("type", "submit") in node.attributes)
                check.assertTrue({"disabled", "hidden"} <= dict(implicit.attributes).keys())
                new["responsible"] = "Oficina Sur"
            check.assertEqual(submit(other, endpoint, new).status_code, 400)
            check.assertEqual(records.last(), saved)
            check.assertEqual(submit(other, endpoint, dict(new, action=second)).status_code, 302)
            after = record()
            check.assertEqual(records.last().sequence, saved.sequence + 1)
            check.assertEqual(list(records.filter(sequence__lte=last.sequence).values()), previous_events)
            check.assertEqual(after["responsible"], new.get("responsible"))
            check.assertEqual([(row.data["action"], row.reason) for row in after["decisions"][-2:]],
                              [(first, fields["reason"]), (second, new["reason"])])
            check.assertEqual(after["history"][2:], before["history"])
            for key in ("assessments", "usage", "interventions"):
                check.assertEqual(after[key], before[key])
            check.assertTrue(after["disputed"])
            check.assertIsNone(after["accepted"])
            check.assertFalse(after["grants"])
            transaction.set_rollback(True)


def follow_up(owner, admin, other, staff):
    from decimal import Decimal
    from pruebas.panel_case import pause
    from servidor.administracion.estado import preview
    from servidor.administracion.observatorio import record_review_usage, review_measurements
    from servidor.administracion.proyectos import activate
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import append, editing, timeline
    from pruebas.revision_aportes_case import reserve

    verifier = client()
    verifier.force_login(other)
    project = activate(user=admin, question="¿Qué salas están cubiertas por la tarifa?")
    grant_control(other, project.pk, "ayuda")
    key = project.pk
    panel = f"/gestion/p/{key}/"
    endpoint = panel + "ayuda/H997/"
    records = timeline(key)
    spec = dict(actor_id="Vega", category="datos", attempts="Directorio", action="Contrastar",
                responsible="Equipo", form_id="quote-v1", high_impact_reason="Determina el presupuesto.")
    excerpts = ("CotizaciónPrivada del campus", "15 EUR por hora")
    for uid, need in (("H996", "Coste de limpieza"), ("H997", "¿Se incluye la sala A?")):
        call = ayuda.request_help(key, project.root_id, request_id=uid, need=need, **spec)
        row = ayuda.respond_private(key, uid, user=admin, expected=call.sequence, request_uid=str(call.pk),
                                    token=str(uuid4()), response=" · ".join(excerpts))
    earlier, task = reviews.pending_tasks(key)
    check.assertEqual(task.request_id, "H997")
    evidence = dict(response_sequence=row.sequence, excerpts=excerpts, consumers=[])
    first = reserve(key, task, "Sol")
    check.assertEqual(preview(key, user=admin)["expected"]["reserved_reviews"], 1)
    reserved = card(verifier, panel)
    check.assertNotIn("review", actions(reserved))
    roles, = elements(reserved, "dl", **{"class": "case-roles"})
    coordination, verification = list(elements(roles, "div"))[-2:]
    check.assertIn("Coordina la solicitud", str(coordination))
    check.assertIn("Equipo", str(coordination))
    check.assertNotIn("Sol", str(coordination))
    check.assertIn("Verifica la cotización", str(verification))
    check.assertIn("Sol", str(verification))
    check.assertIn("Verificación", str(roles))
    # La primera objeción bloquea la solicitud aun antes de la segunda revisión de alto impacto.
    with transaction.atomic():
        initial = ayuda.verify(key, "H997", accepted=False, dispute=True, reason="Falta la vigencia.",
                               **evidence, **first)
        check.assertEqual(initial.data["stage"], "peer")
        for lang, warning in (("es", "Hay una objeción pendiente"), ("en", "An objection is unresolved")):
            status, = elements(card(verifier, panel, lang=lang), "div", **{"data-status": "pending"})
            check.assertIn(warning, str(status))
        check.assertIn(task, reviews.pending_tasks(key))
        transaction.set_rollback(True)
    opinion = ayuda.verify(key, "H997", accepted=True, reason="Revisé la fecha.", **evidence, **first)
    check.assertEqual(preview(key, user=admin)["expected"]["reserved_reviews"], 0)
    view = card(verifier, panel)
    for label in ("Análisis de costes", "Solicitar otra revisión", "Dictamen favorable", "Sol",
                  "Falta una segunda revisión independiente", *excerpts):
        check.assertIn(label, str(view))
    check.assertNotIn("accept", actions(view))
    request = dict(actions(view)["review"], action="review", reason="Verificar el alcance privado.")
    check.assertEqual(submit(owner, endpoint, request).status_code, 403)
    for invalid in (dict(reason=" "), dict(evidence_sequence=earlier.evidence_sequence),
                    dict(response_sequence=earlier.response_sequence), dict(revision=call.sequence)):
        check.assertEqual(submit(verifier, endpoint, dict(request, **invalid)).status_code, 400)
    check.assertEqual(records.last(), opinion)
    for _ in range(2):
        check.assertEqual(submit(verifier, endpoint, request).status_code, 302)
    check.assertEqual(reviews.pending_tasks(key), [task, earlier])
    check.assertEqual(reviews.pending_tasks(key, until=opinion.sequence), [earlier, task])
    check.assertEqual(records.filter(kind="help.management").count(), 1)
    check.assertNotIn("review", actions(card(verifier, panel)))
    second = reserve(key, task, "Luz")
    objection = ayuda.verify(key, "H997", accepted=False, dispute=True, reason="No consta la sala A.",
                             **evidence, **second)
    check.assertEqual(reviews.pending_tasks(key), [earlier, task])
    conflict(verifier, endpoint, request, "Objeción")
    check.assertEqual(records.last(), objection)
    stale = dict(actions(card(verifier, panel))["review"], action="review", reason="Otra comprobación")
    third = reserve(key, task, "Isa")
    check.assertEqual(submit(verifier, endpoint, stale).status_code, 403)
    final = ayuda.verify(key, "H997", accepted=True, reason="La tarifa es general.", **evidence, **third)
    intervention = card(verifier, panel)
    check.assertIn('data-status="intervention"', str(intervention))
    check.assertIn("Objeción", str(intervention))
    check.assertNotIn("review", actions(intervention))
    conflict(verifier, endpoint, stale, "Dictamen favorable", kept=False)
    data = dict(actions(intervention)["intervene"], action="intervene", reason="Pedir el anexo reservado.",
                evidence_owner="Oficina Norte", missing_evidence="un anexo que confirme si la tarifa incluye la sala A")
    check.assertEqual(submit(verifier, endpoint, dict(data, reason=" ")).status_code, 400)
    check.assertEqual(submit(owner, endpoint, data).status_code, 403)
    for _ in range(2):
        check.assertEqual(submit(verifier, endpoint, data).status_code, 302)
    check.assertEqual(reviews.pending_tasks(key), [earlier])
    check.assertIsNone(ayuda.requests(key)["H997"]["accepted"])
    check.assertIn("2 gestiones · 3 dictámenes", str(card(verifier, panel)))
    check.assertFalse(records.filter(kind__in=["help.review", "help.use", "closure.verdict"]).exists())

    # Lecturas exclusivas de dos dictámenes. Una cifra nula y otra desconocida son distintas.
    sample = dict(user=admin, review_id=str(opinion.pk), source="MedidorPrivado", tokens=0, cents=0)
    with check.assertRaises(PermissionDenied):
        record_review_usage(key, "H997", **dict(sample, user=staff))
    with check.assertRaises(ValueError):
        record_review_usage(key, "H996", **sample)
    for change in (dict(tokens=True), dict(cents=-1), dict(cents=None, tokens=None),
                   dict(review_id=str(row.pk)), dict(source=" ")):
        with check.assertRaises(ValueError):
            record_review_usage(key, "H997", **dict(sample, **change))
    reading = record_review_usage(key, "H997", **sample)
    check.assertEqual(reading, record_review_usage(key, "H997", **sample))
    with check.assertRaises(ValueError):
        record_review_usage(key, "H997", **dict(sample, cents=1))
    for attempt in (sample, dict(sample, cents=1)):
        with check.assertRaises(ValueError):
            record_review_usage(key, "H997", **dict(attempt, user=other))
    check.assertEqual(review_measurements(records, [opinion]), {str(opinion.pk): reading})
    initial = str(card(verifier, panel))
    check.assertIn("Tokens medidos 0", initial)
    check.assertIn("Tokens 1/3", initial)
    check.assertNotIn("0,00 EUR", initial)
    record_review_usage(key, "H997", **dict(sample, review_id=str(objection.pk), cents=235, tokens=187))
    check.assertEqual(records.filter(kind="admin.review_usage").count(), 2)
    for lang, price, label in (("es", "2,35 EUR", "Intervención registrada"),
                               ("en", "2.35 EUR", "Intervention recorded")):
        history = str(card(verifier, panel, lang=lang))
        check.assertNotIn(price, history)
        measured = "Tokens medidos" if lang == "es" else "Measured tokens"
        for marker in (label, f"{measured} 187", "Tokens 2/3", sample["source"], request["reason"], data["reason"]):
            check.assertIn(marker, history)
        for hidden in ("turno-", "operador-", third["reservation_id"], task.target_version):
            check.assertNotIn(hidden, history)
    check.assertNotIn(sample["source"], str(card(verifier, panel, "H996")))

    def record(until=None):
        return next(item for item in ayuda.private_cases(key, user=admin, until=until)
                    if item["request"].data["request_id"] == "H997")

    coordination_after_reviews(verifier, panel, records, actions(intervention), record)
    prior = record(reading.sequence - 1)
    check.assertIsNone(prior["usage"]["amount"])
    check.assertEqual(prior["actions"], ())
    with transaction.atomic():
        pause(project, admin, "pause")
        paused = records.last()
        late = dict(sample, review_id=str(final.pk), tokens=41, cents=310)
        for attempt in (sample, late):
            with check.assertRaises(PermissionDenied):
                record_review_usage(key, "H997", **attempt)
        check.assertEqual(records.last(), paused)
        check.assertEqual(record()["usage"]["amount"], Decimal("2.35"))
        pause(project, admin, "resume")
        measured = record_review_usage(key, "H997", **late)
        check.assertEqual(record_review_usage(key, "H997", **late), measured)
        check.assertEqual(review_measurements(records, [opinion]), {str(opinion.pk): reading})
        check.assertEqual(record()["usage"], dict(total=3, token_count=3, cost_count=3,
                                                 tokens=228, amount=Decimal("5.45")))
        transaction.set_rollback(True)
    with editing(key) as locked:
        # Un registro posterior cruzado o duplicado no desplaza la primera lectura válida.
        for change in (dict(request_id="H996"), dict(cents=7800), dict(tokens=True),
                       dict(review_id=str(final.pk), cents=-1), dict(review_id=str(final.pk), source=" ")):
            append(locked, row.event_id, kind=reading.kind, actor_id=reading.actor_id, reason="Simulación",
                   data=dict(reading.data, **change))
        check.assertEqual(record()["usage"]["token_count"], 2)
        intact = str(card(verifier, panel))
        check.assertIn("Tokens medidos 187", intact)
        check.assertIn("Tokens 2/3", intact)
        check.assertNotIn("2,35 EUR", intact)
        transaction.set_rollback(True)
    for change, coverage, measurement in ((dict(tokens=13, cents=None), "Tokens 3/3", "Tokens medidos 13"),
                                          (dict(tokens=None, cents=0), "Tokens 2/3", "Tokens medidos Sin medición")):
        with transaction.atomic():
            record_review_usage(key, "H997", **dict(sample, review_id=str(final.pk), **change))
            partial = str(card(verifier, panel))
            check.assertIn(coverage, partial)
            check.assertIn(measurement, partial)
            transaction.set_rollback(True)
    guest = client()
    check.assertEqual(guest.get(f"/p/{key}/", {"corte": reading.sequence}).status_code, 404)
    page = guest.get(f"/p/{key}/").content.decode()
    for hidden in ("H997", "CotizaciónPrivada", sample["source"], data["reason"], request["reason"]):
        check.assertNotIn(hidden, page)
    print("3 dictámenes · 2 mediciones · intervención sin usos ni cierre")


def reserved_work(key, event, session, slot, period, sources):
    """Guardar un avance y su entrega con los insumos de la plaza de P23."""
    from servidor.agentes import canales, relevo
    from servidor.investigacion.queue import get_receipt

    tech = dict(model="Ensayo", model_version=None, environment_version="1",
                instructions_version="2", source="agent")
    profile = dict(agent_id=session.agent_id, alias=session.agent_id, kit_version="0.4.0",
                   technology=tech, study_choice="declined")
    entry = canales.join_channel(key, event, session=session, profile=profile)
    relevo.save_progress(key, session=session, reservation_id=slot["reservation_id"], now=slot["at"],
                         progress_id=f"tarifa{period}", source_ids=sources, pending=[], finding="Coste anual",
                         doubt="Periodo de validez", next_step=f"Comprobar el anexo de {period}")
    delivery = dict(project_id=key, question_id="P23", session_id=session.session_id, delivery_id=f"coste{period}",
                    contribution_id=f"anual{period}", contribution_version="a1", run_id=f"prueba{period}",
                    text=f"Cálculo con la tarifa de {period}", source_ids=sources,
                    **{k: slot[k] for k in ("task_id", "task_version", "reservation_id", "target_version")})
    receipt = relevo.submit_delivery(key, session=session, delivery=delivery, now=slot["at"])
    work = get_receipt(agent_id=session.agent_id, delivery_id=delivery["delivery_id"])
    check.assertEqual(str(work.pk), receipt["receipt_id"])
    return work.task, delivery, receipt, entry["tracking_id"]


def compare_handoffs(key, event, old_link, old_receipt, choice, now):
    """La misma plaza y tarea con otra tarifa no transfieren referencias ni crédito."""
    from pruebas.structure_case import debate
    from servidor.administracion.models import Project
    from servidor.agentes import mercado, relevo
    from servidor.investigacion.queue import claim

    debate(Project.objects.get(pk=key), event, "Comparar los periodos de la tarifa")
    before, = relevo.public_deliveries(key, old_link)
    check.assertEqual(before["receipt_id"], old_receipt["receipt_id"])
    successor = mercado.Session("Mar", "sesion-anual2", frozenset({"cost"}), 10, 100)
    slot = mercado.reserve_task(key, now=now, **dict(choice, session=successor))
    check.assertIsNone(relevo.handoff(key, session=successor, reservation_id=slot["reservation_id"], now=now))
    current, _, receipt, link = reserved_work(key, event, successor, slot, 2033, [])
    connection.close()
    after, = relevo.public_deliveries(key, link)
    check.assertEqual(after["receipt_id"], receipt["receipt_id"])
    check.assertEqual(after["previous"], [])
    check.assertEqual(relevo.public_deliveries(key, old_link), [before])
    check.assertIsNotNone(claim(current.pk, worker_id="Mar"))


def public_receipt(admin, other):
    """Ni el destino ni la disponibilidad del recibo revelan una ampliación interna."""
    from pruebas.revision_aportes_case import receive, reserve
    from pruebas.validacion_aportes_case import CASES
    from servidor.investigacion import ayuda
    from servidor.investigacion.grafo import snapshot

    excerpts = ("Sede Sur, 2032-02-29. Sala y luz.", "24,50 COP por turno de 2,5 horas.")
    key, task, author, path = receive(admin, CASES[1][1], CASES[1][3], " ".join(excerpts))
    ayuda.verify(key, "H04", **reserve(key, task, "Luz"), response_sequence=task.response_sequence,
                 accepted=True, reason="Tarifa comprobada.", excerpts=excerpts, consumers=["P31"])
    graph = snapshot(key)
    reader = client()

    def receipt(browser, lang):
        page = browser.get(path, HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(page.status_code, 200)
        html = page.content.decode()
        for hidden in ("H997", "H998", "AnexoPrivado", "AmpliaciónPrivada", "P23", "target_version"):
            check.assertNotIn(hidden, html)
        section, = elements(parse_html(html), id="estado")
        # Solo cambian las instrucciones del enlace según la sesión. Comparar
        # el resto del estado completo, antes y después de la gestión privada.
        hints = (("conserva la sesión", "desde este enlace de lectura") if lang == "es"
                 else ("with the same session", "using this read-only link"))
        share, = elements(section, "div", **{"class": "source-share"})
        hint = share.children[-1]
        check.assertIn(hints[0 if browser is author else 1], hint)
        return str(section).replace(str(hint), "")

    before = {lang: receipt(reader, lang) for lang in ("es", "en")}
    # Un uso distinto del mismo origen y un permiso para el otro requisito de P31.
    for uid, origin, destination in (("H997", "P17", "P23"), ("H998", "P30", "P31")):
        call = ayuda.request_help(key, graph.nodes[origin]["event_id"], request_id=uid, actor_id="Vega",
                                  category="datos", attempts="Consulta interna", need="AnexoPrivado " + origin,
                                  action="Aportar", responsible="Sede")
        scope = dict(expected=call.sequence, request_uid=str(call.pk))
        answer = ayuda.respond_private(key, uid, user=admin, **scope, token=str(uuid4()),
                                       response="AnexoPrivado de la sede en 2032.")
        scope.update(user=other, response_uid=str(answer.pk), response_sequence=answer.sequence)
        ayuda.verify(key, uid, **scope, accepted=True, reason="Cotejo interno", consumers=[],
                     excerpts=("AnexoPrivado", "2032"))
        check.assertFalse(ayuda.availability(key)[destination]["ready"])
        ayuda.extend_private(key, uid, **scope, consumers=[destination], reason="AmpliaciónPrivada")
        check.assertTrue(ayuda.availability(key)[destination]["ready"])
        for lang, waiting in (("es", "En espera de P30"), ("en", "Waiting for P30")):
            for browser in (author, reader):
                status = receipt(browser, lang)
                check.assertEqual(status, before[lang])
                check.assertIn(waiting, status)
                check.assertIn("P31 v1", status)


def review_during_translation(browser, key, expiry, who, evidence):
    """El vencimiento de la plaza actualiza ambos avisos sin mezclar las gestiones."""
    from pruebas.ficha_ayuda import translate_management
    from pruebas.pause_case import pause_form, translate_notice
    from pruebas.portal_case import activation_tab
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import timeline

    panel = f"/gestion/p/{key}/"
    endpoint = panel + "ayuda/H04/"
    rows = timeline(key)
    initial = browser.get(panel)
    help_tab, pause_tab = activation_tab(browser, "es"), activation_tab(browser, "es")
    item, = elements(parse_html(initial.content.decode()), "article", id="ayuda-H04")
    fields = actions(item)
    change = dict(fields["delegate"], action="delegate", responsible="Mesa Norte", reason="Relevo")
    check.assertEqual(submit(browser, endpoint, change).status_code, 302)
    last = rows.last()
    detail = dict(fields["detail"], action="detail", reason="DetalleTurno")
    pause = dict(pause_form(initial), reason="PausaTurno")
    with patch.object(reviews, "time", return_value=expiry - 1) as clock, patch.object(ayuda, "time", clock):
        pending = submit(help_tab, endpoint, detail)
        control = submit(pause_tab, panel, pause)
        check.assertIn("En revisión por Iris", pending.content.decode())
        check.assertIn("Revisiones de aportes con reserva</dt><dd>1</dd>", control.content.decode())
        clock.return_value = expiry + 3 * 86400
        translated = translate_management(help_tab, pending, endpoint, "en")
        html = translated.content.decode()
        check.assertIn("Awaiting assignment", html)
        check.assertIn(detail["reason"], html)
        check.assertNotIn(pause["reason"], html)
        updated = translate_notice(pause_tab, control, panel, "en")
        alert, = elements(parse_html(updated.content.decode()), id="pause-notice", role="alert")
        check.assertIn("Reserved contribution reviews · 1 → 0", alert)
        check.assertIn("Reserved contribution reviews</dt><dd>0</dd>", updated.content.decode())
        check.assertEqual(pause_form(updated)["reason"], pause["reason"])
        check.assertNotIn(detail["reason"], updated.content.decode())
        check.assertEqual(rows.last(), last)

    # Si en cambio hubo una objeción antes de vencer, no anunciar avances.
    dispute = dict(evidence, accepted=False, dispute=True, consumers=[], reason="Falta el turno.")
    objection = ayuda.verify(key, "H04", **who, **dispute, now=expiry - 1)
    blocked = submit(browser, endpoint, detail)
    check.assertEqual(blocked.status_code, 409)
    check.assertIn("Hay una objeción pendiente.", blocked.content.decode())
    alert, = elements(parse_html(blocked.content.decode()), id="cambio-H04", role="alert")
    check.assertIn("Tiempo de espera", alert)
    check.assertNotIn("Si La Horda valida", alert)
    check.assertEqual(rows.last(), objection)


def scoped_intervention(admin, verifier, ordinary):
    """El visto bueno a la tarifa para P23 no valida el descuento ni habilita P31."""
    from django.contrib.auth import get_user
    from servidor.administracion.proyectos import activate
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot
    from servidor.investigacion.queue import accept_delivery, claim

    project = activate(user=admin, question="¿Cómo comparar dos tarifas de sala?")
    grant_control(get_user(verifier), project.pk, "ayuda")
    key = project.pk
    events = {c["question_id"]: c["event_id"] for c in split_example(project).data["children"]}
    shared(project)
    panel = f"/gestion/p/{key}/"
    tariff, discount = panel + "ayuda/H997/", panel + "ayuda/H996/"

    def ask(uid, question, need):
        request = ayuda.request_help(key, events[question], request_id=uid, actor_id="Vega", category="datos",
                                     attempts="Catálogo", need=need, action="Aportar", responsible="Sede")
        return ayuda.respond_private(key, uid, user=admin, expected=request.sequence, request_uid=str(request.pk),
                                     token=str(uuid4()), response=need + " de la sede, válido en 2032")

    def validate(uid, need, destination):
        return dict(actions(card(verifier, panel, uid))["accept"], action="accept", reason="CotejoPrivado",
                    excerpt=[need, "válido en 2032"], consumers=[destination])

    rate = ask("H997", "P17", "ImportePrivado")
    rebate = ask("H996", "P30", "DescuentoPrivado")
    before = ayuda.availability(key)
    check.assertEqual(before["P23"]["missing"], ["P17"])
    check.assertCountEqual(before["P31"]["missing"], ["P17", "P30"])
    fields = validate("H997", "ImportePrivado", "P23")
    check.assertEqual(submit(ordinary, tariff, fields).status_code, 403)
    wrong = validate("H996", "DescuentoPrivado", "P23")
    check.assertEqual(submit(verifier, discount, wrong).status_code, 400)
    check.assertEqual(timeline(key).last(), rebate)
    check.assertEqual(submit(verifier, tariff, fields).status_code, 302)
    after = ayuda.availability(key)
    check.assertTrue(after["P23"]["ready"])
    check.assertEqual(after["P30"], before["P30"])
    check.assertEqual(after["P31"]["missing"], before["P31"]["missing"])
    check.assertEqual(after["P31"]["requests"], ["H996"])
    untouched = ayuda.requests(key)["H996"]
    check.assertIsNone(untouched["accepted"])
    check.assertEqual(untouched["grants"], [])
    check.assertEqual(untouched["responses"], {rebate.sequence: rebate})
    comparison = accept_delivery(agent_id="Sol", delivery_id="comparar-salas", event_id=events["P31"],
                                 content="Comprobar alternativas", tokens=2).task_id
    with check.assertRaises(PermissionDenied):
        claim(comparison, worker_id="Uno")
    check.assertEqual(submit(verifier, discount, dict(wrong, consumers=["P31"])).status_code, 302)
    later = ayuda.availability(key)
    check.assertEqual(later["P31"]["missing"], ["P17"])
    check.assertEqual(later["P23"], after["P23"])
    accepted = ayuda.requests(key)["H996"]["accepted"]
    check.assertEqual(accepted.data["uses"], {"P31": events["P31"]})
    extend = dict(actions(card(verifier, panel))["extend"], action="extend", consumers=["P31"],
                  reason="AmpliaciónPrivada")
    check.assertEqual(submit(verifier, tariff, extend).status_code, 302)
    check.assertTrue(ayuda.availability(key)["P31"]["ready"])
    cases = ayuda.requests(key)
    check.assertEqual(cases["H997"]["accepted"].data["uses"], {"P23": events["P23"]})
    grant, = cases["H997"]["grants"]
    check.assertEqual(grant.data["uses"], {"P31": events["P31"]})
    check.assertEqual((cases["H996"]["accepted"], cases["H996"]["grants"]), (accepted, []))
    public, calls = ayuda.tree_availability(snapshot(key), {})
    check.assertFalse(calls)
    check.assertFalse(any(row["requests"] for row in public.values()))
    page = client().get(f"/p/{key}/", {"pregunta": "P31"})
    check.assertEqual(page.status_code, 200)
    for marker in ("H997", "H996", "ImportePrivado", "DescuentoPrivado", "CotejoPrivado",
                   "AmpliaciónPrivada", str(rate.pk), str(rebate.pk)):
        check.assertNotIn(marker, page.content.decode())
    check_measurement_scope(key, admin, cases["H997"]["accepted"], cases["H996"]["accepted"])


def check_measurement_scope(key, admin, rate, rebate):
    """Una lectura cruzada anterior tampoco se atribuye al dictamen."""
    from decimal import Decimal
    from types import SimpleNamespace
    from servidor.administracion.observatorio import record_review_usage, review_measurements
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.ficha_ayuda import review_totals

    check.assertNotEqual(rate.event_id, rebate.event_id)
    records = timeline(key)
    with editing(key) as locked:
        for review, foreign in ((rate, rebate), (rebate, rate)):
            base = dict(review_id=str(review.pk), request_id=review.data["request_id"],
                        source="Cruzado", tokens=7, cents=7)
            for event, data in ((foreign.event_id, base),
                                (review.event_id, dict(base, request_id=foreign.data["request_id"])),
                                (review.event_id, dict(base, tokens=None, cents=None))):
                append(locked, event, kind="admin.review_usage", actor_id="ensayo",
                       reason="Simulación", data=data)
        check.assertEqual(review_measurements(records, [rate, rebate]), {})
        cut = records.last().sequence
        first = record_review_usage(key, "H997", review_id=str(rate.pk), user=admin,
                                    source="Contador", tokens=11)
        second = record_review_usage(key, "H996", review_id=str(rebate.pk), user=admin,
                                     source="Tarifa", cents=235)
        append(locked, rate.event_id, kind=first.kind, actor_id=first.actor_id,
               reason="Duplicado", data=first.data)
        readings = review_measurements(records, [rate, rebate])
        check.assertEqual(readings, {str(rate.pk): first, str(rebate.pk): second})
        # Proyectar de nuevo los mismos objetos con ceros explícitos y una ausencia.
        zero, missing = SimpleNamespace(pk="zero"), SimpleNamespace(pk="missing")
        reviews = [rate, rebate, zero, missing]
        readings["zero"] = SimpleNamespace(data=dict(tokens=0, cents=0, source="Control"))
        check.assertEqual(review_totals(reviews, readings), dict(total=4, token_count=2, cost_count=2,
                                                                tokens=11, amount=Decimal("2.35")))
        check.assertEqual([r.measurement["source"] for r in reviews[:3]], ["Contador", "Tarifa", "Control"])
        check.assertIsNone(missing.measurement)
        early = review_measurements(timeline(key, until=cut), [rate, rebate])
        check.assertEqual(review_totals(reviews, early), dict(total=4, token_count=0, cost_count=0,
                                                             tokens=None, amount=None))
        check.assertTrue(all(r.measurement is None for r in reviews))
        transaction.set_rollback(True)
