"""T017 y T027. Intervenciones administrativas y reservas de ensayo de La Horda."""

from datetime import timedelta
import json
from pathlib import Path
import sys
from unittest.mock import patch
from urllib.parse import unquote_plus, urlencode

from django.core.exceptions import PermissionDenied
from django.db import connection
from django.test.html import parse_html
from django.utils.html import escape

from pruebas.idioma_case import elements
from pruebas.idioma_selector import notice_form
from pruebas.portal_case import activation_tab, administrator, check, client, grant_control, setup, submit
from pruebas.source_case import textarea_value


def pause_panel(response):
    check.assertIn("no-store", response.headers["Cache-Control"])
    panel, = elements(parse_html(response.content.decode()), id="pauses")
    return panel


def pause_form(response):
    """Usar la previsión que recibió el navegador, incluido el borrador del 409."""
    form, = elements(pause_panel(response), "form")
    reason, = elements(form, "textarea", name="reason")
    check.assertIn("required", dict(reason.attributes))
    fields = {a["name"]: a["value"] for i in elements(form, "input", type="hidden")
              if (a := dict(i.attributes))["name"] != "csrfmiddlewaretoken"}
    check.assertEqual(set(fields), {"sequence", "fingerprint", "summary"})
    button, = elements(form, "button", name="action", type="submit")
    descriptions = dict(button.attributes)["aria-describedby"].split()
    if "pause-notice" in descriptions:
        alert, = elements(pause_panel(response), role="alert", id="pause-notice")
        check.assertTrue("confirma de nuevo" in alert or "confirm again" in alert)
    fields["action"] = dict(button.attributes)["value"]
    # parse_html compacta espacios. Leer el valor literal solo del formulario de pausa.
    raw = response.content.decode().split('id="pauses"', 1)[1].split("</form>", 1)[0]
    value = textarea_value(raw, "reason")
    check.assertEqual("pause-notice" in descriptions, bool(value))
    return dict(fields, reason=value)


def language_fields(response, path, language, reason=None):
    """Leer solo los campos del formulario enlazado por el selector exterior."""
    doc = parse_html(response.content.decode())
    form = notice_form(doc, path + "#pauses", language)
    fields = {dict(node.attributes)["name"]: dict(node.attributes)["value"]
              for node in elements(form, "input", type="hidden")}
    check.assertNotIn("action", fields)
    reason = pause_form(response)["reason"] if reason is None else reason
    return dict(fields, reason=reason.replace("\n", "\r\n"), language=language)


def translate_notice(browser, response, path, language, *, reason=None):
    fields = language_fields(response, path, language, reason)
    reason = fields["reason"].replace("\r\n", "\n")
    changed = browser.post(path, fields)
    check.assertEqual((changed.status_code, changed.headers["Content-Language"]), (409, language))
    check.assertIn("no-store", changed.headers["Cache-Control"])
    check.assertNotIn("Location", changed.headers)
    check.assertIn(f'<html lang="{language}">', changed.content.decode())
    if reason:
        page = parse_html(changed.content.decode())
        for node in (*elements(page, "a"), *elements(page, "form"), *elements(page, "input", type="hidden")):
            attrs = dict(node.attributes)
            check.assertNotIn(reason, unquote_plus(attrs.get("href") or attrs.get("action") or attrs.get("value", "")))
        check.assertNotIn(reason, str(dict(browser.session)))
    return changed


def expired_notice_fields(doc, endpoint, language):
    """Una intervención descartada solo ofrece traducir su aviso firmado."""
    form = notice_form(doc, endpoint, language)
    check.assertIn("hidden", dict(form.attributes))
    fields = {dict(node.attributes)["name"]: dict(node.attributes)["value"]
              for node in elements(form, "input", type="hidden")}
    check.assertEqual(set(fields), {"csrfmiddlewaretoken", "pause_notice"})
    return fields


def check_language_retry(browser, admin, capture):
    """Una tarea nueva cambia la previsión sin mover la secuencia del proyecto."""
    from django.db import transaction
    from servidor.administracion.estado import intervention_history, preview
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.queue import enqueue_delivery

    with transaction.atomic():
        project = activate(user=admin, question="¿Qué idioma usa la sala?")
        path = f"/gestion/p/{project.pk}/"
        tab = activation_tab(browser, "es")
        seen = pause_form(tab.get(path))
        enqueue_delivery(agent_id="Sala", delivery_id="D-idioma", event_id=project.root_id,
                        content="Turno ficticio.", tokens=50)
        plan = preview(project.pk, user=admin)
        check.assertEqual(plan["sequence"], int(seen["sequence"]))
        check.assertNotEqual(plan["fingerprint"], seen["fingerprint"])
        check.assertEqual(len(plan["expected"]["task_ids"]), 1)
        draft = dict(seen, reason="Turno <nuevo> & idioma")
        response = submit(tab, path, draft)
        check.assertEqual(response.status_code, 409)
        check.assertIn("confirma de nuevo", response.content.decode())
        capture("cambio-idioma", path, draft)
        # Misma previsión, otra pestaña y otro motivo. Los formularios viajan por separado.
        second = activation_tab(browser, "en")
        other_reason = "BorradorTurnoB <otro> & revisión"
        other_notice = submit(second, path, dict(seen, reason=other_reason))
        check.assertEqual(other_notice.status_code, 409)
        other_notice = translate_notice(second, other_notice, path, "es")
        check.assertEqual(pause_form(other_notice)["reason"], other_reason)
        check.assertNotIn("Turno &lt;nuevo&gt;", other_notice.content.decode())
        for lang, label in (("en", "confirm again"), ("es", "confirma de nuevo"), ("en", "confirm again")):
            response = translate_notice(tab, response, path, lang)
            html = response.content.decode()
            check.assertIn(label, html)
            check.assertIn("0 → 1", html)
            check.assertEqual(html.count("Turno &lt;nuevo&gt; &amp; idioma"), 1)
            check.assertNotIn("BorradorTurnoB", html)
            retry = pause_form(response)
            check.assertEqual((retry["reason"], retry["fingerprint"]), (draft["reason"], plan["fingerprint"]))
            check.assertNotIn(draft["reason"], str(dict(tab.session)))
        rows = timeline(project.pk)
        check.assertEqual(submit(tab, path, dict(retry, language="es")).status_code, 400)
        change = {k: v for k, v in retry.items() if k != "action"}
        for invalid in (dict(language=["es", "en"]), dict(language="xx"), dict(language="es", reason="A\0B"),
                        dict(language="es", reason=["uno", "dos"]), dict(language="es", help_notice="ajeno")):
            check.assertEqual(submit(tab, path, dict(change, **invalid)).status_code, 400)
        elsewhere = activate(user=admin, question="¿Qué horarios tiene la biblioteca?")
        foreign = f"/gestion/p/{elsewhere.pk}/"
        colleague = client()
        colleague.force_login(admin)
        colleague.get(path)
        for session, target in ((tab, foreign), (colleague, path)):
            for payload in (dict(change, language="es"), retry):
                wrong = submit(session, target, payload)
                check.assertEqual(wrong.status_code, 409)
                check.assertNotIn("Turno &lt;nuevo&gt;", wrong.content.decode())
                check.assertEqual(pause_form(wrong)["reason"], "")
        check.assertFalse(intervention_history(elsewhere.pk, user=admin))
        check.assertEqual(rows.last().sequence, plan["sequence"])
        check.assertEqual(submit(tab, path, retry).url, path + "#pauses")
        expired = translate_notice(second, other_notice, path, "en")
        check.assertNotIn("BorradorTurnoB", expired.content.decode())
        check.assertEqual(pause_form(expired)["action"], "resume")
        check.assertEqual(pause_form(expired)["reason"], "")
        for lang, label in (("es", "El proyecto ya está en pausa."), ("en", "The project is already paused.")):
            fields = expired_notice_fields(parse_html(expired.content.decode()), path + "#pauses", lang)
            expired = second.post(path, dict(fields, language=lang))
            check.assertEqual((expired.status_code, expired["Content-Language"]), (409, lang))
            check.assertIn(label, expired.content.decode())
            check.assertIn("No se conservó el motivo de la intervención." if lang == "es" else
                           "The reason for the intervention was not kept.", expired.content.decode())
            check.assertNotIn("BorradorTurnoB", expired.content.decode())
            check.assertEqual(pause_form(expired)["reason"], "")
        denied = dict(pause_form(expired), reason=other_reason, **fields)
        check.assertEqual(second.post(path, denied).status_code, 400)
        check.assertEqual(second.post(path, dict(denied, language="es")).status_code, 400)
        for fields in (draft, retry):
            repeated = submit(tab, path, fields)
            check.assertEqual(repeated.status_code, 409)
            check.assertEqual(pause_form(repeated)["reason"], "")
        entry, = intervention_history(project.pk, user=admin)
        check.assertEqual(entry["change"].reason, draft["reason"])
        check.assertEqual(entry["change"].data["fingerprint"], plan["fingerprint"])
        check.assertEqual(rows.last().sequence, plan["sequence"] + 2)
        transaction.set_rollback(True)


def check_historical_retry(browser, admin, project, paused_cut):
    """Cambian las plazas mientras se traduce el aviso, sin cambiar el periodo consultado."""
    from django.db import transaction
    from servidor.administracion.estado import preview, project_state
    from servidor.agentes.mercado import Session, publish_task, reserve_task
    from servidor.investigacion.acciones import timeline

    key = project.pk
    rows = timeline(key)
    control = f"/gestion/p/{key}/"
    deadlines = {}

    def reserve(slot):
        guest = Session(f"Visita-{slot}", f"Turno-{slot}", frozenset({"cost"}), 60, 900)
        clock.return_value += 1
        place = reserve_task(key, session=guest, task_id="horario", task_version="t1",
                             role="check", slot_id=f"slot_{slot}")
        deadlines[slot] = place["expires_at"]

    def expire(slot):
        clock.return_value = deadlines[slot]

    def read_panel(response, params):
        check.assertIn("no-store", response.headers["Cache-Control"])
        doc = parse_html(response.content.decode())
        activity, = elements(doc, id="observatorio")
        for name, value in params.items():
            if name == "consumo":
                continue
            attrs = {"checked": None} if name in ("desde", "hasta") else {"type": "date"}
            selected, = elements(activity, "input", name=name, **attrs)
            check.assertEqual(dict(selected.attributes)["value"], str(value))
        query = "?" + urlencode(params)
        usage, = elements(doc, id="participacion")
        active, = elements(usage, "a", **{"aria-current": "page"})
        check.assertEqual(dict(active.attributes)["href"], query + "#participacion")
        panel, = elements(doc, id="pauses")
        form, = elements(panel, "form", method="post", action=control + query + "#pauses")
        return panel, form

    def confirm_fields(response, form):
        csrf, = elements(form, "input", name="csrfmiddlewaretoken")
        return dict(pause_form(response), csrfmiddlewaretoken=dict(csrf.attributes)["value"])

    def intervene(action, cut, change_slots, **params):
        pausing = action == "pause"
        original, other = ("es", "en") if pausing else ("en", "es")
        tab = activation_tab(browser, original)
        path = control + "?" + urlencode(params)
        reason = "Revisar <horario> & aforo" if pausing else "Continuar <turno> & revisión"
        initial = tab.get(path)
        _, form = read_panel(initial, params)
        seen = dict(confirm_fields(initial, form), reason=reason)
        check.assertEqual(seen["action"], action)
        change_slots(1)
        conflict = tab.post(path, seen)
        check.assertEqual(conflict.status_code, 409)
        _, form = read_panel(conflict, params)
        rejected = confirm_fields(conflict, form)
        previous = preview(key, user=admin)
        check.assertEqual(previous["expected"]["market"]["participants"], 1)
        check.assertEqual(rejected["fingerprint"], previous["fingerprint"])

        # La segunda reserva avanza el historial. Su vencimiento solo cambia la huella.
        change_slots(2)
        current = preview(key, user=admin)
        participants = current["expected"]["market"]["participants"]
        check.assertEqual(participants, 2 if pausing else 0)
        check.assertNotEqual(current["fingerprint"], rejected["fingerprint"])
        check.assertEqual(current["sequence"], previous["sequence"] + (1 if pausing else 0))
        historical = project_state(key, until=cut)
        check.assertNotEqual(historical, current["before"])
        for lang in (other, original):
            conflict = translate_notice(tab, conflict, path, lang)
            panel, form = read_panel(conflict, params)
            alert, = elements(panel, role="alert")
            es = lang == "es"
            if pausing:
                check.assertIn("El proyecto sigue activo." if es else "The project is still active.", alert)
                check.assertIn("Plazas de participantes · 0 → 2" if es else "Slots held by participants · 0 → 2", alert)
            else:
                check.assertIn("El proyecto sigue en pausa." if es else "It is still paused.", alert)
                check.assertIn("Vencieron 2 reservas de participantes." if es else
                               "2 participant reservations expired.", alert)
            check.assertIn("confirma de nuevo" if es else "confirm again", alert)
            note, = elements(panel, role="note")
            check.assertIn(f"Estado en el movimiento #{cut}" if es else f"Status at event #{cut}", note)
            check.assertTrue(any(elements(note, **{"data-state": historical})))
            slots = "Plazas de participantes" if es else "Slots held by participants"
            check.assertIn(f"<dt>{slots}</dt><dd>{participants}</dd>", conflict.content.decode())
            now, = elements(form, id="pause-now")
            check.assertTrue(any(elements(now, **{"data-state": current["before"]})))
            scope, = elements(form, id="pause-scope")
            check.assertIn("Esta acción afecta al estado actual del proyecto." if es else
                           "This action affects the current state of the project.", scope)
            button, = elements(form, "button", name="action", value=action)
            check.assertEqual(set(dict(button.attributes)["aria-describedby"].split()), {"pause-now", "pause-scope", "pause-notice"})
            if not pausing:
                check.assertTrue(any(elements(form, "a", href=f"#intervencion-{current['reverses']}")))
            retry = confirm_fields(conflict, form)
            check.assertEqual(retry["reason"], reason)
            check.assertEqual(int(retry["sequence"]), current["sequence"])
            check.assertEqual(retry["fingerprint"], current["fingerprint"])
            check.assertEqual(rows.last().sequence, current["sequence"])

        # Solo la confirmación de la última previsión interviene sobre el presente.
        check.assertEqual(tab.post(path, rejected).status_code, 409)
        result = tab.post(path, retry)
        check.assertEqual((result.status_code, result.url), (302, path + "#pauses"))
        change, effects = rows.filter(sequence__gt=current["sequence"])
        check.assertEqual((change.kind, change.reason, change.data), ("project." + action, reason, current))
        check.assertEqual((effects.kind, effects.data["reference"]), ("project.effects", change.sequence))
        check.assertEqual(project_state(key, until=cut), historical)
        check.assertEqual(project_state(key), current["after"])
        returned = tab.get(result.url)
        check.assertEqual((returned.status_code, returned["Content-Language"]), (200, original))
        panel, form = read_panel(returned, params)
        check.assertFalse(any(elements(panel, role="alert")))
        check.assertTrue(any(elements(panel, id=f"intervencion-{change.sequence}")))
        check.assertEqual(pause_form(returned)["action"], "resume" if pausing else "pause")
        return change

    with transaction.atomic(), patch("servidor.agentes.mercado.time", return_value=10) as clock:
        publish_task(key, project.root_id, actor_id="sistema", task_id="horario", role="check", skill="cost",
                     target_version="V1", priority=1, estimated_minutes=10, estimated_tokens=1, slots=2,
                     reason="Comprobar los horarios")
        pause = intervene("pause", paused_cut, reserve, desde=1, hasta=paused_cut, consumo="mes")
        # Dos días completos sin movimientos. El corte cero también es histórico.
        day = rows.first().occurred_at.date() - timedelta(days=1)
        resume = intervene("resume", 0, expire, fecha_desde=day - timedelta(days=1),
                           fecha_hasta=day, consumo="semana")
        check.assertEqual(resume.data["reverses"], pause.sequence)

        transaction.set_rollback(True)


def check_project_tabs(browser, paused, active, resume_notice):
    """Una pausa y una reanudación en dos pestañas con la misma sesión."""
    from django.contrib.auth import get_user_model
    from django.db import transaction
    from servidor.administracion.estado import intervention_history
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.queue import enqueue_delivery

    paths = [f"/gestion/p/{p.pk}/" for p in (paused, active)]
    first, second = (activation_tab(browser, lang) for lang in ("es", "en"))
    reasons = ["Comprobar avance", "Revisar el calendario de la otra sede"]
    with transaction.atomic():
        before = pause_form(second.get(paths[1]))
        enqueue_delivery(agent_id="Sede", delivery_id="D-calendario", event_id=active.root_id,
                         content="Turno de ensayo.", tokens=20)
        stopped, running = timeline(paused.pk), timeline(active.pk)
        initial = stopped.last(), running.last()
        pause_notice = submit(second, paths[1], dict(before, reason=reasons[1]))
        check.assertEqual(pause_notice.status_code, 409)
        for a, b in (("en", "es"), ("es", "en")):
            resume_notice = translate_notice(first, resume_notice, paths[0], a)
            pause_notice = translate_notice(second, pause_notice, paths[1], b)
            for index, (page, action) in enumerate(((resume_notice, "resume"), (pause_notice, "pause"))):
                fields = pause_form(page)
                check.assertEqual((fields["action"], fields["reason"]), (action, reasons[index]))
                check.assertEqual(page.content.decode().count(reasons[index]), 1)
                check.assertNotIn(reasons[1-index], page.content.decode())

        resume, pause = pause_form(resume_notice), pause_form(pause_notice)
        switch_resume = language_fields(resume_notice, paths[0], "en")
        switch_pause = language_fields(pause_notice, paths[1], "es")
        for tab, path, fields in ((first, paths[1], switch_resume), (second, paths[0], pause)):
            wrong = submit(tab, path, fields)
            check.assertEqual(wrong.status_code, 409)
            check.assertEqual(pause_form(wrong)["reason"], "")
            check.assertNotIn(fields["reason"], wrong.content.decode())

        # La acción cambia únicamente en la primera pestaña.
        with transaction.atomic():
            done = submit(browser, paths[0], dict(resume, reason="Reanudación en otro turno"))
            check.assertEqual(done.url, paths[0] + "#pauses")
            expired = translate_notice(first, resume_notice, paths[0], "en")
            kept = translate_notice(second, pause_notice, paths[1], "es")
            for page, expected in ((expired, ""), (kept, reasons[1])):
                current = pause_form(page)
                check.assertEqual((current["action"], current["reason"]), ("pause", expected))
                check.assertNotIn(reasons[0], page.content.decode())
            check.assertEqual(running.last(), initial[1])
            transaction.set_rollback(True)

        session = first.session
        session.set_expiry(-1)
        session.save()
        for tab, path, fields in ((first, paths[0], switch_resume), (second, paths[1], pause)):
            denied = submit(tab, path, fields)
            check.assertEqual(denied.status_code, 403)
            check.assertFalse(denied.wsgi_request.user.is_authenticated)
            check.assertNotIn(fields["reason"], denied.content.decode())
            check.assertEqual(tab.get(path).status_code, 403)
            login = tab.get("/entrar/")
            check.assertEqual(login.status_code, 200)
            check.assertNotIn(fields["reason"], login.content.decode())

        relief = get_user_model().objects.create_superuser(username="turno-calendario")
        for project in (paused, active):
            grant_control(relief, project.pk, "pausas")
        first.force_login(relief)
        for path, previous, translated in ((paths[0], resume, switch_resume), (paths[1], pause, switch_pause)):
            for status, response in ((200, first.get(path)), (409, submit(first, path, translated)),
                                     (409, submit(first, path, previous))):
                check.assertEqual(response.status_code, status)
                current = pause_form(response)
                check.assertEqual((current["action"], current["reason"]), (previous["action"], ""))
                for reason in reasons:
                    check.assertNotIn(reason, response.content.decode())
                    check.assertNotIn(reason, str(dict(first.session)))
        check.assertEqual((stopped.last(), running.last()), initial)
        past = first.get(paths[1], {"hasta": 0})
        check.assertIn("Estado en el movimiento #0", str(pause_panel(past)))
        check.assertIn(f'href="{paths[1]}#pauses"', str(pause_panel(past)))
        fresh = dict(pause_form(first.get(paths[1])), reason="Cambio de horario")
        with transaction.atomic():
            relief.groups.remove(relief.groups.get(name=f"lahorda:{active.pk}:pausas"))
            check.assertEqual(first.get(paths[1]).status_code, 403)
            check.assertEqual(submit(first, paths[1], fresh).status_code, 403)
            check.assertEqual(running.last(), initial[1])
            transaction.set_rollback(True)
        check.assertEqual(submit(first, paths[1], fresh).url, paths[1] + "#pauses")
        entry, = intervention_history(active.pk, user=relief)
        check.assertEqual((entry["change"].actor_id, entry["change"].reason),
                          (f"admin-{relief.pk}", fresh["reason"]))
        check.assertEqual(stopped.last(), initial[0])
        transaction.set_rollback(True)


def check_between_renders(key, other, browser, confirm, capture, draft):
    """Otro operador reanuda y vuelve a pausar mientras se traduce la previsión."""
    from django.contrib.auth import get_user_model
    from django.db import transaction
    from servidor.administracion.estado import intervention_history, preview
    from servidor.investigacion.acciones import timeline

    with transaction.atomic():
        path = f"/gestion/p/{key}/"
        relief = get_user_model().objects.create_superuser(username="relevo")
        relay = client()
        grant_control(relief, key, "pausas")
        relay.force_login(relief)
        relay.get(path)
        tab = activation_tab(browser, "es")
        draft = dict(draft, reason="Motivo de la pausa anterior")
        check.assertEqual(draft["action"], "resume")
        conflict = submit(tab, path, draft)
        check.assertEqual(conflict.status_code, 409)
        check.assertEqual(pause_form(conflict)["reason"], draft["reason"])
        translated = translate_notice(tab, conflict, path, "en")
        pending = pause_form(translated)
        first = preview(key, user=relief)
        check.assertEqual((pending["action"], pending["reason"]), ("resume", draft["reason"]))
        check.assertEqual(int(pending["sequence"]), first["sequence"])
        confirm(first, user=relief, reason="Fin de la pausa")
        renewed = confirm(preview(key, user=relief), user=relief, reason="Otra pausa")
        second = preview(key, user=relief)
        check.assertEqual((first["action"], first["expected"]), (second["action"], second["expected"]))
        check.assertNotEqual(first["reverses"], second["reverses"])
        rows = timeline(key)
        last = rows.last()
        for response, text in ((submit(tab, path, pending), "This is a different pause."),
                               (translate_notice(tab, translated, path, "es"), "Esta pausa es distinta."),
                               (submit(tab, path, draft), "Esta pausa es distinta."),
                               (translate_notice(tab, conflict, path, "en"), "This is a different pause.")):
            check.assertEqual(response.status_code, 409)
            locale = "es" if response.headers["Content-Language"] == "en" else "en"
            selector = notice_form(parse_html(response.content.decode()), path + "#pauses", locale)
            check.assertIn("hidden", dict(selector.attributes))
            check.assertIn(text, response.content.decode())
            check.assertNotIn(draft["reason"], response.content.decode())
            retry = pause_form(response)
            check.assertEqual((retry["action"], retry["reason"]), ("resume", ""))
            form, = elements(pause_panel(response), "form")
            check.assertIn(f'href="#intervencion-{renewed.sequence}"', str(form))
            check.assertNotIn(f'href="#intervencion-{first["reverses"]}"', str(form))
            check.assertNotEqual(retry["fingerprint"], pending["fingerprint"])
            check.assertEqual(int(retry["sequence"]), second["sequence"])
        capture("otra-pausa", rejected=draft)
        for who, url in ((relay, path), (tab, f"/gestion/p/{other.pk}/")):
            rejected = submit(who, url, dict(retry, reason=draft["reason"]))
            check.assertEqual(rejected.status_code, 409)
            check.assertNotIn(draft["reason"], rejected.content.decode())
            check.assertEqual(pause_form(rejected)["reason"], "")
        check.assertEqual(submit(tab, path, retry).status_code, 409)
        check.assertEqual(rows.last(), last)
        new_reason = "Reanudar tras el relevo"
        check.assertEqual(submit(tab, path, dict(retry, reason=new_reason)).status_code, 302)
        resumed = intervention_history(key, user=relief)[-1]
        check.assertEqual((resumed["reverses"]["sequence"], resumed["change"].reason), (renewed.sequence, new_reason))
        check.assertEqual(rows.last().sequence, last.sequence + 2)

        # Con el proyecto activo se puede volver a proponer una pausa.
        # Dos intervenciones ajenas invalidan la previsión, pero el motivo sigue siendo propio.
        tab = activation_tab(browser, "es")
        proposal = dict(pause_form(tab.get(path)), reason="Revisar el segundo turno")
        check.assertEqual(proposal["action"], "pause")
        confirm(preview(key, user=relief), user=relief, reason="Inspección del relevo")
        confirm(preview(key, user=relief), user=relief, reason="Inspección terminada")
        last = rows.last()
        conflict = submit(tab, path, proposal)
        check.assertEqual(conflict.status_code, 409)
        check.assertIn("No se aplicó la pausa. El proyecto sigue activo.", conflict.content.decode())
        check.assertIn("confirma de nuevo", conflict.content.decode())
        for response in (conflict, translate_notice(tab, conflict, path, "en")):
            current = pause_form(response)
            check.assertEqual((current["action"], current["reason"]), ("pause", proposal["reason"]))
            check.assertNotEqual(current["fingerprint"], proposal["fingerprint"])
            check.assertEqual(int(current["sequence"]), last.sequence)
        check.assertNotIn(proposal["reason"], str(dict(tab.session)))
        for page in (relay.get(path), tab.get(f"/gestion/p/{other.pk}/"), tab.get(path)):
            check.assertNotIn(proposal["reason"], page.content.decode())
        check.assertEqual(rows.last(), last)
        transaction.set_rollback(True)


def check_cuts(key, admin, pause, resume, progress):
    """Volver a cada frontera después de abrir otra fase de la ronda."""
    from servidor.administracion.estado import intervention_history, preview

    for cut in range(pause.sequence - 1, resume.sequence + 2):
        before = preview(key, user=admin, until=cut)
        check.assertEqual(before["last_progress"], progress.sequence)
        check.assertEqual(before["before"], "paused" if pause.sequence <= cut < resume.sequence else "active")
        check.assertFalse(before["expected"]["live_queue"])
        for field in ("task_ids", "worker_ids", "reserved_task_ids", "reserved_reviews", "market"):
            check.assertIsNone(before["expected"][field])
        history = intervention_history(key, user=admin, until=cut)
        check.assertEqual([row["change"].sequence for row in history],
                          [n for n in (pause.sequence, resume.sequence) if n <= cut])
        for row in history:
            check.assertEqual(row["observed"] is None, cut == row["change"].sequence)
            check.assertEqual(row["counts"] is None, row["observed"] is None)
            if row["change"].sequence == pause.sequence:
                check.assertEqual(row["resumed_by"], resume.sequence if cut >= resume.sequence else None)
            else:
                check.assertEqual(row["reverses"]["last_progress"], progress.sequence if cut > resume.sequence else None)


def check_legacy(project, admin, browser):
    """Conservar como desconocidos el avance y los recuentos que no se midieron."""
    from django.db import transaction
    from servidor.administracion.estado import intervention_history, preview
    from servidor.investigacion.acciones import append, editing

    with transaction.atomic(), editing(project.pk) as locked:
        def record(kind, data):
            return append(locked, locked.root_id, kind=kind, actor_id="sistema", reason="Ensayo antiguo", data=data)

        original = preview(project.pk, user=admin)
        original["expected"]["task_ids"] = None
        pause = record("project.pause", original)
        record("project.effects", dict(reference=pause.sequence, observed=dict(new_assignments_allowed=False)))
        resume = record("project.resume", preview(project.pk, user=admin))
        record("project.effects", dict(reference=resume.sequence, observed=dict(new_assignments_allowed=True)))
        first, second = intervention_history(project.pk, user=admin)
        check.assertIsNone(first["counts"])
        for field in ("tasks", "reservations", "last_progress"):
            check.assertIsNone(second["reverses"][field])
        panel = str(pause_panel(browser.get(f"/gestion/p/{project.pk}/")))
        check.assertIn("Sin recuento de tareas.", panel)
        check.assertIn("Faltan mediciones", panel)
        check.assertEqual(panel.count("Sin recuento posterior de reservas."), 2)
        check.assertNotIn("se mantuvieron durante la pausa", panel)
        transaction.set_rollback(True)


def check_simultaneous(admin):
    """Una sola intervención por previsión aunque dos sesiones confirmen a la vez."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from servidor.administracion.estado import StalePreview, apply_change, intervention_history, preview
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline

    key = activate(user=admin, question="¿Cuánto dura el ensayo paralelo?").pk
    barrier = Barrier(2, timeout=8)

    def confirm(plan, reason):
        try:
            barrier.wait()
            return apply_change(key, user=admin, action=plan["action"], reason=reason,
                                expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])
        except StalePreview:
            return None
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        for action in ("pause", "resume"):
            plan = preview(key, user=admin, action=action)
            attempts = [pool.submit(confirm, plan, reason) for reason in ("Mesa A", "Mesa B")]
            results = [future.result(timeout=15) for future in attempts]
            check.assertEqual(results.count(None), 1)
            check.assertEqual(timeline(key).last().sequence, plan["sequence"] + 2)
    pause, resume = intervention_history(key, user=admin)
    check.assertEqual(pause["resumed_by"], resume["change"].sequence)
    check.assertEqual(resume["reverses"]["sequence"], pause["change"].sequence)


def expire_review(browser, admin, key, task, who, evidence, expiry):
    """Pausar con la plaza de H04 vigente y reanudar justo cuando caduca."""
    from pruebas.asignacion_aportes_case import candidate
    from servidor.administracion.estado import intervention_history, is_paused, preview
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import timeline

    panel = f"/gestion/p/{key}/"

    def confirm(plan):
        return submit(browser, panel, dict(action=plan["action"], sequence=plan["sequence"],
                      fingerprint=plan["fingerprint"], reason="Comprobar la plaza de revisión"))

    with patch.object(reviews, "time", return_value=expiry - 1) as clock, patch.object(ayuda, "time", clock):
        busy = preview(key, user=admin)
        check.assertIsNone(preview(key, user=admin, until=busy["sequence"])["expected"]["reserved_reviews"])
        check.assertEqual(busy["expected"]["reserved_reviews"], 1)
        for private in (who["reservation_id"], who["reviewer"].session.session_id, task.target_version):
            check.assertNotIn(private, json.dumps(busy))
        for language, label in (("es", "Revisiones de aportes con reserva"), ("en", "Reserved contribution reviews")):
            page = browser.get(panel, HTTP_ACCEPT_LANGUAGE=language).content.decode()
            check.assertIn(label + "</dt><dd>1</dd>", page)
            for private in (who["reservation_id"], who["reviewer"].session.session_id, task.target_version):
                check.assertNotIn(private, page)
        check.assertEqual(confirm(busy).status_code, 302)
        stopped = preview(key, user=admin)
        pending = pause_form(browser.get(panel))
        with check.assertRaises(PermissionDenied):
            ayuda.verify(key, "H04", **who, **evidence)
        with check.assertRaises(PermissionDenied):
            reviews.assign(key, task, candidates=[candidate(task, "Nara")])
        clock.return_value = expiry
        stale = submit(browser, panel, dict(pending, reason="Revisar H04"))
        check.assertEqual(stale.status_code, 409)
        check.assertIn("Revisiones de aportes con reserva</dt><dd>0</dd>", stale.content.decode())
        check.assertIn("Venció una reserva de revisión.", stale.content.decode())
        check.assertEqual(pause_form(stale)["reason"], "Revisar H04")
        check.assertTrue(is_paused(key))
        check.assertEqual(timeline(key).last().sequence, stopped["sequence"])
        fresh = preview(key, user=admin)
        check.assertNotEqual(stopped["fingerprint"], fresh["fingerprint"])
        check.assertEqual(submit(browser, panel, pause_form(stale)).status_code, 302)
        check.assertFalse(is_paused(key))
        history = intervention_history(key, user=admin)
        check.assertEqual([r["change"].data["expected"]["reserved_reviews"] for r in history], [1, 0])
        check.assertEqual([r["observed"]["reserved_reviews"] for r in history], [1, 0])
        check.assertEqual([r["observed"]["new_assignments_allowed"] for r in history], [False, True])
        check.assertEqual(history[1]["reverses"]["reservations"],
                          [dict(field="reserved_reviews", before=1, after=0)])
        for lang, label in (("es", "Reservas antes y después de la intervención"),
                            ("en", "Reservations before and after the action")):
            page = browser.get(panel, HTTP_ACCEPT_LANGUAGE=lang).content.decode()
            check.assertEqual(page.count(label), 2)
            check.assertIn("<dd>1 → 1</dd>", page)
            check.assertIn("<dd>0 → 0</dd>", page)
        check.assertNotIn(who["reservation_id"], str([item["observed"] for item in history]))


def exercise(save=None):
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import AnonymousUser

    from servidor.administracion.estado import (apply_change, intervention_history, is_paused,
                                                 preview, project_state, require_active)
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.queue import accept_delivery, claim, finish
    from servidor.investigacion.rondas import propose, public_round, reveal

    browser, admin = administrator()
    project = activate(user=admin, question="¿Cuánto cuesta una hora en la sala?")
    other = activate(user=admin, question="¿Qué días abre la otra sede?")
    key = project.pk
    args = (key, project.root_id)
    control = f"/gestion/p/{key}/"

    def capture(phase, path=control, rejected=None):
        if save:
            for language in ("es", "en"):
                with patch.dict(browser.defaults, HTTP_ACCEPT_LANGUAGE=language):
                    response = submit(browser, path, rejected) if rejected else browser.get(path)
                    check.assertEqual(response.status_code, 409 if rejected else 200)
                    save(phase, language, response)

    def confirm(plan, *, user=admin, reason="Revisar el alcance del encargo", **changes):
        fields = dict(user=user, action=plan["action"], reason=reason,
                      expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])
        return apply_change(key, **(fields | changes))

    first = preview(key, user=admin, action="pause")
    check_legacy(other, admin, browser)
    first_form = pause_form(browser.get(control))
    blank = submit(browser, control, dict(first_form, reason="  "))
    check.assertEqual(blank.status_code, 409)
    check.assertIn("Comprueba el motivo", blank.content.decode())
    check.assertEqual(pause_form(blank)["reason"], "")
    capture("sin-motivo", rejected=dict(first_form, reason=" "))
    staff = get_user_model().objects.create_user(username="equipo", is_staff=True)
    for invalid in (staff, AnonymousUser()):
        with check.assertRaises(PermissionDenied):
            preview(key, user=invalid, action="pause")
        with check.assertRaises(PermissionDenied):
            confirm(first, user=invalid)
        with check.assertRaises(PermissionDenied):
            intervention_history(key, user=invalid)
    for change in (dict(reason=" \t"), dict(expected_sequence=True),
                   dict(expected_fingerprint="otra"), dict(action="resume")):
        with check.assertRaises(ValueError):
            confirm(first, **change)
    with check.assertRaises(ValueError):
        confirm(preview(other.pk, user=admin, action="pause"))
    check.assertEqual(timeline(key).count(), first["sequence"])

    proposal = dict(general_objective="Comparar tarifas", specific_objectives=["Precisar horarios"],
                    assumptions=[], sources=["Boletín ficticio"])
    progress = propose(*args, actor_id="Vega", proposal=proposal)
    with check.assertRaises(ValueError):
        confirm(first)
    changed = submit(browser, control, dict(first_form, reason="Revisar la ronda"))
    check.assertEqual(changed.status_code, 409)
    check.assertIn(f"#{progress.sequence} · Propuesta registrada", changed.content.decode())
    check.assertIn(f"#{first['last_progress']} → #{progress.sequence}", changed.content.decode())
    check.assertNotIn("Comparar tarifas", changed.content.decode())
    check.assertEqual(pause_form(changed)["reason"], "Revisar la ronda")
    before_task = preview(key, user=admin, action="pause")
    entry = accept_delivery(agent_id="M", delivery_id="D1", event_id=project.root_id,
                            content="Una hora.", tokens=420)
    with check.assertRaises(ValueError):
        confirm(before_task)
    before_claim = preview(key, user=admin, action="pause")
    lease = claim(entry.task_id, worker_id="Trabajador", ttl_seconds=600)
    with check.assertRaises(ValueError):
        confirm(before_claim)
    queued = submit(browser, control, pause_form(changed))
    check.assertEqual(queued.status_code, 409)
    for label in ("Tareas pendientes", "Agentes con reserva interna", "Reservas de la cola interna"):
        check.assertIn(label + " · 0 → 1", queued.content.decode())
    check.assertNotIn(str(lease.lease_id), queued.content.decode())
    capture("activa")
    plan = preview(key, user=admin, action="pause")
    check.assertEqual(before_task["sequence"], plan["sequence"])
    check.assertEqual(plan["expected"]["reserved_task_ids"], [str(entry.task_id)])
    check.assertEqual(plan["expected"]["worker_ids"], ["Trabajador"])
    for private in ("Vega", "Comparar tarifas", "Boletín ficticio", str(lease.lease_id)):
        check.assertNotIn(private, json.dumps(plan, ensure_ascii=False))
    past = preview(key, user=admin, action="pause", until=first["sequence"])
    check.assertIsNone(past["expected"]["task_ids"])
    with patch("servidor.administracion.estado.require_active", return_value=None):
        with check.assertRaises(RuntimeError):
            confirm(plan)
    check.assertFalse(is_paused(key))
    check.assertEqual(timeline(key).count(), plan["sequence"])

    pause = confirm(plan)
    connection.close()
    check.assertTrue(is_paused(key))
    check.assertFalse(is_paused(key, until=pause.sequence - 1))
    check.assertFalse(is_paused(other.pk))
    require_active(other.pk)
    with check.assertRaises(PermissionDenied):
        require_active(key)
    check.assertEqual(propose(*args, actor_id="Vega", proposal=proposal).pk, progress.pk)
    with check.assertRaises(PermissionDenied):
        propose(*args, actor_id="Nara", proposal=proposal)
    with check.assertRaises(PermissionDenied):
        claim(entry.task_id, worker_id="Otro")
    check.assertEqual(accept_delivery(agent_id="M", delivery_id="D1", event_id=project.root_id,
                                     content="Una hora.", tokens=420).pk, entry.pk)
    with check.assertRaises(PermissionDenied):
        accept_delivery(agent_id="M", delivery_id="D2", event_id=project.root_id,
                        content="Otra hora.", tokens=420)
    before_finish = pause_form(browser.get(control))
    capture("en-pausa")
    check.assertEqual(finish(entry.task_id, worker_id="Trabajador", lease_id=lease.lease_id,
                            result="Avance guardado"), "Avance guardado")
    completed = submit(browser, control, dict(before_finish, reason="Comprobar avance"))
    check.assertEqual(completed.status_code, 409)
    check.assertIn("Reservas de la cola interna · 1 → 0", completed.content.decode())
    check.assertIn("Tareas pendientes · 1 → 0", completed.content.decode())
    check.assertNotIn("Venció", str(pause_panel(completed)))
    check.assertNotIn("Avance guardado", completed.content.decode())
    check.assertEqual(pause_form(completed)["reason"], "Comprobar avance")
    check_project_tabs(browser, project, other, completed)
    with check.assertRaises(ValueError):
        confirm(plan)
    cut, = intervention_history(key, user=admin, until=pause.sequence)
    check.assertIsNone(cut["observed"])
    check.assertIsNone(cut["check"])
    reviewed, = intervention_history(key, user=admin)
    check.assertEqual(reviewed["change"].actor_id, f"admin-{admin.pk}")
    check.assertEqual(reviewed["change"].reason, "Revisar el alcance del encargo")
    check.assertEqual(reviewed["change"].data, plan)
    check.assertEqual(reviewed["check"].data["reference"], pause.sequence)
    check.assertFalse(reviewed["observed"]["new_assignments_allowed"])
    check.assertEqual(reviewed["observed"]["reserved_tasks"], 1)
    check.assertEqual(reviewed["observed"]["last_progress"], progress.sequence)
    check.assertEqual(public_round(*args)["proposals"], [])

    resume = preview(key, user=admin, action="resume")
    check.assertEqual(resume["reverses"], pause.sequence)
    resumed = confirm(resume, reason="Alcance comprobado")
    connection.close()
    require_active(key)
    check.assertTrue(is_paused(key, until=resumed.sequence - 1))
    check.assertFalse(is_paused(key, until=resumed.sequence))
    history = intervention_history(key, user=admin)
    check.assertEqual(len(history), 2)
    check.assertTrue(history[1]["observed"]["new_assignments_allowed"])
    check.assertEqual(history[1]["observed"]["last_progress"], progress.sequence)
    check.assertEqual(history[0]["resumed_by"], resumed.sequence)
    check.assertIsNone(intervention_history(key, user=admin, until=resumed.sequence - 1)[0]["resumed_by"])
    linked = history[1]["reverses"]
    check.assertEqual((linked["sequence"], linked["tasks"], linked["last_progress"]),
                      (pause.sequence, 1, progress.sequence))
    check.assertEqual(linked["reservations"], [dict(field="reserved_tasks", before=1, after=0)])
    check.assertIsNone(intervention_history(key, user=admin, until=resumed.sequence)[1]["reverses"]["last_progress"])
    check.assertEqual(propose(*args, actor_id="Vega", proposal=proposal).pk, progress.pk)
    proposal["general_objective"] = "Desglosar las tasas"
    second = propose(*args, actor_id="Nara", proposal=proposal)
    opening = reveal(*args, actor_id="coordinador", reason="Perspectivas complementarias")
    check.assertEqual(opening.data["sequences"], [progress.sequence, second.sequence])
    check_cuts(key, admin, pause, resumed, progress)
    from servidor.administracion.estado import _duration
    check.assertEqual(_duration(pause.occurred_at, pause.occurred_at + timedelta(days=1, seconds=3723)), "25:02:03")
    check.assertEqual(_duration(pause.occurred_at, pause.occurred_at), "< 1 s")
    reader = client()
    reader.get("/entrar/")
    check.assertEqual(reader.get(control).status_code, 403)
    check.assertEqual(submit(reader, control, {"action": "pause", "role": "admin"}).status_code, 403)
    for lang, question, state in (
        ("es", "¿Qué pasará si pausas el proyecto?", "Proyecto activo"),
        ("en", "What happens if you pause the project?", "Project active"),
    ):
        html = browser.get(control, HTTP_ACCEPT_LANGUAGE=lang).content.decode()
        check.assertIn(f'<html lang="{lang}">', html)
        check.assertIn(question, html)
        check.assertIn(state, html)
        check.assertIn(f'href="#intervencion-{pause.sequence}"', html)
        check.assertIn(f'href="#intervencion-{resumed.sequence}"', html)
        check.assertIn('data-state="active"', html)
        check.assertNotIn('id="pause-scope"', html)
        for label in (("Se detiene", "Sigue disponible", "Tareas pendientes hoy", "Al intervenir",
                       "Duración de la pausa", "Tareas afectadas por la pausa", "Último avance recuperado")
                      if lang == "es" else
                      ("What stops", "What remains available", "Tasks pending today", "At the time of the action",
                       "Pause duration", "Tasks affected by the pause", "Last progress restored")):
            check.assertIn(label, html)
        check.assertIn("Se previó 1 tarea pendiente." if lang == "es" else "The forecast showed 1 pending task.", html)
        check.assertLess(html.index("Alcance comprobado"), html.index("Revisar el alcance del encargo"))
    past_path = control + f"?desde=0&hasta={pause.sequence}&consumo=semana"
    capture("historica", past_path)
    historical = browser.get(past_path)
    panel = pause_panel(historical)
    check.assertEqual([dict(node.attributes)["data-state"] for node in elements(panel, "span")
                       if "data-state" in dict(node.attributes)], ["paused", "active"])
    check.assertIn("Posterior al momento consultado", str(panel))
    check.assertIn("Esta acción afecta al estado actual del proyecto.", str(panel))
    check.assertEqual(pause_form(historical)["fingerprint"], preview(key, user=admin)["fingerprint"])
    check.assertEqual(pause_form(historical)["action"], "pause")
    check.assertEqual(project_state(key, until=pause.sequence), "paused")
    check_historical_retry(browser, admin, project, pause.sequence)
    check.assertEqual(project_state(key), "active")
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.mercado import Session, publish_task, release_task, renew_reservation, reserve_task

    guest = Session("externa", "sesion-privada", frozenset({"cost"}), 60, 900)
    from pruebas.mercado_case import join_session, save_work
    join_session(*args, guest)
    publish_task(*args, actor_id="sistema", task_id="tarifa", role="check", skill="cost",
                 target_version="V4", priority=1, estimated_minutes=10, estimated_tokens=1,
                 reason="Comprobar la tarifa")
    place = reserve_task(key, session=guest, task_id="tarifa", task_version="t1",
                         role="check", slot_id="slot_1", now=10)
    save_work(key, guest, place, "avance privado", "Importe por turno", 10)
    with patch("servidor.agentes.mercado.time", return_value=10):
        before_renew = pause_form(browser.get(control))
    renewed = renew_reservation(key, session=guest, reservation_id=place["reservation_id"],
                                presence="working", progress="avance privado", now=20)
    # Vence sin que cambie la secuencia. La renovación cuenta como una sola plaza.
    with patch("servidor.agentes.mercado.time", return_value=renewed["expires_at"] - 1) as clock:
        busy = preview(key, user=admin)
        pending = browser.get(control)
        page = pending.content.decode()
        previous = dict(pause_form(pending), reason="Revisar la ocupación")
        check.assertIn(busy["fingerprint"], page)
        renewed_page = submit(browser, control, dict(before_renew, reason="Reserva renovada en otra sesión"))
        check.assertEqual(renewed_page.status_code, 409)
        check.assertIn("· Reserva renovada", renewed_page.content.decode())
        check.assertNotIn("Venció la reserva", renewed_page.content.decode())
        clock.return_value += 1
        stale = submit(browser, control, previous)
        check.assertEqual(stale.status_code, 409)
        check.assertIn('role="alert"', stale.content.decode())
        check.assertIn("Venció la reserva de un participante.", stale.content.decode())
        check.assertIn("No se aplicó la pausa. El proyecto sigue activo.", stale.content.decode())
        check.assertEqual(pause_form(stale)["reason"], previous["reason"])
        capture("vencio-activa", rejected=previous)
        for wrong in ("", previous["summary"] + "X", first_form["summary"]):
            invalid = submit(browser, control, dict(previous, summary=wrong))
            check.assertEqual(invalid.status_code, 409)
            check.assertIn("No se pudo recuperar la previsión anterior", invalid.content.decode())
            check.assertNotIn("Venció la reserva", invalid.content.decode())
        check.assertNotIn(previous["reason"], browser.get(control).content.decode())
        check.assertFalse(is_paused(key))
        free = preview(key, user=admin)
        check.assertEqual(free["sequence"], busy["sequence"])
        check.assertNotEqual(free["fingerprint"], busy["fingerprint"])
        check.assertEqual(busy["expected"]["market"], {"participants": 1, "founders": 0})
        check.assertEqual(free["expected"]["market"]["participants"], 0)
        check.assertIn("Plazas de participantes</dt><dd>1</dd>", page)
        check.assertIn("Plazas de participantes</dt><dd>0</dd>", stale.content.decode())
        for private in (guest.session_id, place["reservation_id"], "avance privado"):
            check.assertNotIn(private, page + json.dumps(busy))
        check.assertIsNone(preview(key, user=admin, until=busy["sequence"])["expected"]["market"])
    from django.db import transaction
    with transaction.atomic(), patch("servidor.agentes.mercado.time", return_value=30):
        release_task(key, session=guest, reservation_id=place["reservation_id"], reason="Fin anticipado", now=30)
        released = submit(browser, control, previous)
        check.assertEqual(released.status_code, 409)
        check.assertIn("· Reserva liberada", released.content.decode())
        check.assertIn("Plazas de participantes · 1 → 0", released.content.decode())
        check.assertNotIn("Venció la reserva", released.content.decode())
        transaction.set_rollback(True)
    # El bloqueo del proyecto no detiene el reloj entre las dos lecturas.
    with transaction.atomic():
        expiry = renewed["expires_at"]
        with patch("servidor.agentes.mercado.time", side_effect=[expiry - 1, expiry]):
            confirm(busy, reason="Vencimiento durante la intervención")
        last = intervention_history(key, user=admin)[-1]
        check.assertEqual(last["change"].data["expected"]["market"]["participants"], 1)
        check.assertEqual(last["observed"]["market"]["participants"], 0)
        check.assertNotIn(place["reservation_id"], json.dumps(last["observed"]))
        page = browser.get(control).content.decode()
        check.assertIn("Plazas de participantes</dt><dd>1 → 0</dd>", page)
        confirm(preview(key, user=admin))
        # El vencimiento ya estaba registrado al terminar de aplicar
        # la pausa. No se debe atribuir otra vez al intervalo entre ambas.
        check.assertEqual(intervention_history(key, user=admin)[-1]["reverses"]["reservations"], [])
        capture("vencio-al-pausar")
        transaction.set_rollback(True)
    # La pausa no prolonga la renovación ni convierte una reserva caducada en un avance.
    with transaction.atomic(), patch("servidor.agentes.mercado.time", return_value=renewed["expires_at"] - 1) as clock:
        stopped = confirm(preview(key, user=admin), reason="Comprobar la plaza activa")
        check.assertEqual(stopped.data["expected"]["market"]["participants"], 1)
        resume = preview(key, user=admin)
        drafted = dict(pause_form(browser.get(past_path)), reason="Plaza <vencida> & revisión")
        details = dict(session=guest, reservation_id=place["reservation_id"], presence="working",
                       progress="intento pendiente")
        with check.assertRaises(Rejected) as unavailable:
            renew_reservation(key, **details)
        check.assertEqual(unavailable.exception.error["code"], "task_no_longer_open")
        with check.assertRaises(Rejected) as blocked:
            reserve_task(key, session=guest, task_id="tarifa", task_version="t1", role="check", slot_id="slot_1")
        check.assertEqual(blocked.exception.error["code"], "task_no_longer_open")
        # Una reserva liberada cambia la previsión, pero sigue siendo la misma pausa.
        with transaction.atomic():
            release_task(key, session=guest, reservation_id=place["reservation_id"], reason="Fin del turno")
            tab = activation_tab(browser, "es")
            released = submit(tab, past_path, drafted)
            check.assertEqual(released.status_code, 409)
            current = pause_form(translate_notice(tab, released, past_path, "en"))
            check.assertGreater(int(current["sequence"]), int(drafted["sequence"]))
            check.assertEqual(preview(key, user=admin)["reverses"], stopped.sequence)
            check.assertEqual((current["action"], current["reason"]), ("resume", drafted["reason"]))
            transaction.set_rollback(True)
        clock.return_value += 1
        capture("vencio-en-pausa", past_path, drafted)
        check_between_renders(key, other, browser, confirm, capture, drafted)
        for lang, warning in (("es", "Las reservas vencidas"), ("en", "Reservations that expired")):
            with patch.dict(browser.defaults, HTTP_ACCEPT_LANGUAGE=lang):
                response = submit(browser, past_path, drafted)
            check.assertEqual(response.status_code, 409)
            html = response.content.decode()
            check.assertIn(warning, html)
            for label in (("Venció la reserva de un participante.", "El proyecto sigue en pausa.",
                           "confirma de nuevo", "Esta acción afecta al estado actual del proyecto.")
                          if lang == "es" else
                          ("A participant’s reservation expired.", "It is still paused.", "confirm again",
                           "This action affects the current state of the project.")):
                check.assertIn(label, html)
            check.assertIn("Plaza &lt;vencida&gt; &amp; revisión", html)
            for private in (guest.session_id, place["reservation_id"], "avance privado", drafted["reason"]):
                check.assertNotIn(private, html)
            retry = pause_form(response)
            check.assertEqual(retry["reason"], drafted["reason"])
            check.assertNotEqual(retry["fingerprint"], drafted["fingerprint"])
            check.assertNotIn(drafted["reason"], str(dict(browser.session)))
            check.assertEqual(timeline(key).last().sequence, resume["sequence"])
        # Cada pestaña vuelve al idioma inicial y conserva la misma pausa y el periodo.
        reason = f'\n  {drafted["reason"]}\n\n    Sala "Ñ" · turno de O\'Neil + 2\n'
        attempts = []
        for initial, target in (("es", "en"), ("en", "es")):
            tab = activation_tab(browser, initial)
            translated = submit(tab, past_path, dict(drafted, reason=reason.replace("\n", "\r\n")))
            for lang in (target, initial):
                translated = translate_notice(tab, translated, past_path, lang)
                label = "Venció la reserva de un participante." if lang == "es" else "A participant’s reservation expired."
                check.assertIn(label, translated.content.decode())
                check.assertEqual(translated.content.decode().count(escape(reason)), 1)
                current = pause_form(translated)
                check.assertEqual(current["reason"], reason)
                for field in ("action", "sequence", "fingerprint"):
                    check.assertEqual(current[field], retry[field])
                check.assertIn(f'href="#intervencion-{stopped.sequence}"', str(pause_panel(translated)))
                check.assertTrue(is_paused(key))
                check.assertEqual(timeline(key).last().sequence, resume["sequence"])
            attempts.append((tab, current))
        fresh = preview(key, user=admin)
        check.assertEqual(fresh["sequence"], resume["sequence"])
        check.assertEqual(fresh["expected"]["market"]["participants"], 0)
        tab, current = attempts[0]
        check.assertEqual(submit(tab, past_path, current).url, past_path + "#pauses")
        for tab, current in attempts:
            repeated = submit(tab, past_path, current)
            check.assertEqual(repeated.status_code, 409)
            check.assertEqual(pause_form(repeated)["reason"], "")
        resumed, effects = timeline(key).filter(sequence__gt=resume["sequence"])
        check.assertEqual((resumed.kind, effects.kind), ("project.resume", "project.effects"))
        check.assertEqual(effects.data["reference"], resumed.sequence)
        check.assertEqual(resumed.reason, reason)
        check.assertEqual(resumed.data["reverses"], stopped.sequence)
        check.assertEqual(resumed.data["last_progress"], opening.sequence)
        public = reader.get(f"/p/{key}/").content.decode()
        check.assertNotIn(drafted["reason"], public)
        check.assertNotIn(escape(drafted["reason"]), public)
        with check.assertRaises(Rejected) as expired:
            renew_reservation(key, **details)
        check.assertEqual(expired.exception.error["code"], "reservation_expired")
        check.assertEqual(timeline(key).filter(kind="market.renew").count(), 1)
        last = intervention_history(key, user=admin)[-2:]
        check.assertEqual([item["change"].reason for item in last], ["Comprobar la plaza activa", reason])
        check.assertEqual([item["observed"]["new_assignments_allowed"] for item in last], [False, True])
        check.assertEqual(last[1]["reverses"]["reservations"], [dict(field="participants", before=1, after=0)])
        capture("reanudada", past_path)
        transaction.set_rollback(True)
    plan = preview(key, user=admin, action="pause")
    form = dict(sequence=plan["sequence"], fingerprint=plan["fingerprint"],
                action="pause", reason="Inspección del avance")
    check.assertEqual(submit(browser, control, form).status_code, 302)
    repeated = submit(browser, control, dict(form, reason="Motivo descartado"))
    check.assertEqual(repeated.status_code, 409)
    check.assertIn("No se aplicó la pausa. El proyecto ya está en pausa.", repeated.content.decode())
    check.assertNotIn("Motivo descartado", repeated.content.decode())
    check.assertEqual(pause_form(repeated)["reason"], "")
    capture("doble", rejected=dict(form, reason="Motivo descartado"))
    check.assertIn("Proyecto en pausa", reader.get(f"/p/{key}/").content.decode())
    check.assertIn("Inspección del avance", browser.get(control).content.decode())
    check.assertNotIn("Inspección del avance", reader.get(f"/p/{key}/").content.decode())
    plan = preview(key, user=admin, action="resume")
    form.update(sequence=plan["sequence"], fingerprint=plan["fingerprint"],
                action="resume", reason="Inspección terminada")
    check.assertEqual(submit(browser, control, form).status_code, 302)
    check.assertFalse(is_paused(key))
    check.assertEqual(public_round(*args)["count"], 2)
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    barrier = Barrier(2, timeout=8)

    def simultaneous():
        try:
            barrier.wait()
            return accept_delivery(agent_id="M", delivery_id="D2", event_id=project.root_id,
                                   content="Otra hora.", tokens=420).pk
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        one, two = (pool.submit(simultaneous) for _ in range(2))
        check.assertEqual(one.result(timeout=15), two.result(timeout=15))

    # La referencia de una reanudación importa aunque la acción vuelva
    # a llamarse igual tras otra pareja de intervenciones.
    from servidor.investigacion.acciones import append, editing
    path = f"/gestion/p/{other.pk}/"
    outsider = accept_delivery(agent_id="Otra sede", delivery_id="D3", event_id=other.root_id,
                               content="Calendario privado", tokens=100)
    foreign_lease = claim(outsider.task_id, worker_id="Agente del calendario", ttl_seconds=600)
    other_form = pause_form(browser.get(path))
    wrong = submit(browser, control, dict(other_form, reason="Formulario de otra sede"))
    check.assertEqual(wrong.status_code, 409)
    check.assertIn("No se pudo recuperar la previsión anterior", wrong.content.decode())
    check.assertNotIn("Formulario de otra sede", wrong.content.decode())
    colleague = get_user_model().objects.create_superuser(username="colega")
    independent = client()
    grant_control(colleague, other.pk, "pausas")
    independent.force_login(colleague)
    independent.get(path)
    wrong_user = submit(independent, path, dict(other_form, reason="Otro administrador"))
    check.assertEqual(wrong_user.status_code, 409)
    check.assertIn("No se pudo recuperar la previsión anterior", wrong_user.content.decode())
    check.assertNotIn("Otro administrador", wrong_user.content.decode())
    old = None
    for action in ("pause", "resume", "pause"):
        data = pause_form(browser.get(path))
        check.assertEqual(data["action"], action)
        if action == "resume":
            old = dict(data, reason="Solo para la primera pausa")
        check.assertEqual(submit(browser, path, dict(data, reason="Segundo proyecto")).status_code, 302)
    obsolete = submit(browser, path, old)
    check.assertEqual(obsolete.status_code, 409)
    check.assertIn("Esta pausa es distinta.", obsolete.content.decode())
    check.assertNotIn(old["reason"], obsolete.content.decode())
    # Registro explícito de ensayo en la raíz, sin publicar ni ofrecer una acción de cierre.
    pending = pause_form(browser.get(path))
    with editing(other.pk) as locked:
        end = append(locked, locked.root_id, kind="project.finish", actor_id="sistema",
                     reason="Final del ensayo", data={})
    check.assertEqual(project_state(other.pk, until=end.sequence - 1), "paused")
    check.assertEqual(project_state(other.pk), "finished")
    check.assertIsNone(preview(other.pk, user=admin)["action"])
    with check.assertRaises(PermissionDenied):
        require_active(other.pk)
    with check.assertRaises(ValueError):
        preview(other.pk, user=admin, action="resume")
    capture("finalizada", path + "?hasta=1")
    for lang, title in (("es", "Proyecto finalizado"), ("en", "Project finished")):
        final = pause_panel(browser.get(path, HTTP_ACCEPT_LANGUAGE=lang))
        check.assertIn(title, str(final))
        check.assertFalse(list(elements(final, "form")))
    rejected = submit(browser, path, dict(pending, reason="Descartar al finalizar"))
    check.assertEqual(rejected.status_code, 409)
    check.assertIn("El proyecto ya ha finalizado.", rejected.content.decode())
    check.assertNotIn("Descartar al finalizar", rejected.content.decode())
    check.assertEqual(timeline(other.pk).last().sequence, end.sequence)
    check.assertEqual(project_state(key), "active")
    for result in (browser.get(control), browser.get(past_path), reader.get(f"/p/{key}/")):
        for hidden in (str(outsider.task_id), str(foreign_lease.lease_id), "Agente del calendario", "Segundo proyecto"):
            check.assertNotIn(hidden, result.content.decode())
    check.assertNotIn("Inspección del avance", browser.get(path).content.decode())
    check_language_retry(browser, admin, capture)
    check_simultaneous(admin)
    print("2 pausas · 2 reanudaciones · 4 comprobaciones · 2 propuestas conservadas")


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise()
