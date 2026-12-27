"""T011, T015 y T042. Aporte sin registro, seguimiento bilingüe y gestión editorial separada."""

from datetime import datetime
from html import unescape
from pathlib import Path
import re
import sys
from unittest.mock import patch
from uuid import UUID, uuid4

from django.db import IntegrityError, connection, transaction
from django.test.html import parse_html

from pruebas.aviso_publico_case import (editorial_preview, editorial_state, editorial_tracking,
                                       exceptional_changes, restored_draft)
from pruebas.formulario_fuente import (INVITATION, textarea_value, check_passage, draft, invalid_entries,
                                       named_retry, source_metadata_retry)
from pruebas.idioma_case import check_page, elements, language_destination, switch_language
from pruebas.portal_case import administrator, check, client, setup, submit
from pruebas.seguimiento_fuente_case import check_legacy, shared_tracking, summary_box
from servidor.portal import SESSION_COOKIE_NAME


TRACKING = {"es": "Seguimiento de los aportes humanos", "en": "Track human contributions"}


def copy_field(page, path):
    """La copia manual de una fuente siempre comparte el recibo público."""
    box, = elements(page, "div", **{"class": "copy-link"})
    field, = elements(box, "input", id="share", type="url")
    attrs = dict(field.attributes)
    check.assertIn("readonly", attrs)
    check.assertEqual(attrs["value"], "http://localhost" + path)
    help_text, = elements(box, "p", id=attrs["aria-describedby"])
    button, = elements(box, "button", type="button")
    check.assertIn("hidden", dict(button.attributes))
    spanish = dict(page.attributes)["lang"] == "es"
    check.assertEqual(button.children, ["Copiar enlace de seguimiento" if spanish else "Copy tracking link"])
    check.assertIn("Selecciona el enlace" if spanish else "Select the link", help_text)
    status, = elements(box, role="status")
    check.assertFalse(status.children)
    messages = dict(status.attributes)
    check.assertEqual(messages["data-done"], "Enlace copiado." if spanish else "Link copied.")
    check.assertIn("Enlace seleccionado." if spanish else "Link selected.", messages["data-select"])


def session_id(browser):
    # Consultar browser.session crearía una sesión también para quien solo lee.
    cookie = browser.cookies.get(SESSION_COOKIE_NAME)
    return cookie.value if cookie else None


def language_round_trip(browser, target):
    """Usar el destino y el idioma del selector real sin cambiar de sesión."""
    before = session_id(browser)
    page = parse_html(browser.get(target).content.decode())
    for locale in ("en", "es"):
        switch, = elements(page, "button", type="submit", name="language", value=locale)
        destination = language_destination(page)
        check.assertEqual(destination, target)
        change = submit(browser, "/idioma/", dict(language=dict(switch.attributes)["value"], next=destination))
        check.assertEqual((change.status_code, change.url), (302, target))
        response = browser.get(change.url)
        check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, locale))
        check.assertTrue(session_id(browser) == before)
        page = parse_html(response.content.decode())
        check.assertIn(("lang", locale), page.attributes)
        check.assertEqual(language_destination(page), target)
        yield locale, page


def reading_languages(follow, path):
    from servidor.administracion.models import PublicSource, SourceReview

    received = PublicSource.objects.get().received_at
    dates = [received, *SourceReview.objects.order_by("revision").values_list("registered_at", flat=True)]

    for locale, page in language_round_trip(follow, path):
        state = "Sent for scientific review" if locale == "en" else "Enviada a evaluación científica"
        report = str(page)
        status, = elements(page, "div", **{"class": "source-status"})
        subtitle, = elements(status, "h2")
        check.assertEqual(subtitle.children, [state])
        check_page(page, locale, TRACKING[locale])
        copy_field(page, path)
        history, = elements(page, "ol")
        times = list(elements(history, "time"))
        check.assertEqual([datetime.fromisoformat(dict(t.attributes)["datetime"]) for t in times], dates)
        for time in times:
            check.assertIn("UTC", str(time))
        initial, first, second = elements(history, "li")
        check.assertIn("Contributor" if locale == "en" else "Autor del aporte", str(initial))
        for event in (first, second):
            check.assertIn("Administration" if locale == "en" else "Administración", str(event))
        check.assertNotIn("admin-1", report)
        if locale == "en":
            original, = elements(page, "details", **{"class": "original wrap"})
            text, = elements(original, "p", lang="es")
            check.assertEqual(text.children, ["Tarifa de ensayo"])
            check.assertIn("Read the Spanish original", original)
            check.assertNotIn("Tarifa para el nuevo año", report)
            for label in ("P1 · Version 1", "Trial rate", "Tarifa de ensayo", "Anonymous contribution",
                          "Public recognition", "Under review", "Consulta del acta", "Fila 17"):
                check.assertIn(label, report)
        check.assertEqual(PublicSource.objects.count(), 1)


def clarification_form(response, path, fields, *, message=None):
    """El formulario de respuesta nunca vuelve a enviar la referencia ni el crédito."""
    check.assertIn("no-store", response.headers["Cache-Control"])
    page = parse_html(response.content.decode())
    copy_field(page, path)
    if not message:
        language = response.headers["Content-Language"]
        check_page(page, language, TRACKING[language])
    action = path + "completar/" + (f"?mensaje={message}" if message else "")
    form, = elements(page, "form", id="clarification", method="post", action=action)
    switch, = elements(page, "button", name="language", form="clarification")
    check.assertIn("formnovalidate", dict(switch.attributes))
    request, = elements(form, "input", name="review", type="hidden")
    names = [dict(field.attributes)["name"] for field in elements(form)
             if field.name in ("input", "textarea", "select") and dict(field.attributes).get("type") != "radio"]
    for group in elements(form, "fieldset"):
        name = dict(group.attributes)["id"]
        legend, = elements(group, "legend")
        check.assertTrue(legend.children)
        options = [dict(field.attributes) for field in elements(group, "input")]
        check.assertGreaterEqual(len(options), 2)
        check.assertTrue(all(o["type"] == "radio" and o["name"] == name and "required" in o for o in options))
        check.assertEqual(len({o["value"] for o in options}), len(options))
        names.append(name)
    check.assertCountEqual(names, ["review", "csrfmiddlewaretoken", *fields])
    check.assertEqual(len(list(elements(page, **{"aria-current": "step"}))), 1)
    return dict(request.attributes)["value"]


def editorial_clarification(visitor, admin, path):
    from servidor.administracion.models import PublicSource, SourceAuthor, SourceClarification, SourceReview

    endpoint = path + "completar/"
    original = list(PublicSource.objects.order_by("pk").values())
    previous = list(SourceReview.objects.order_by("pk").values())
    page = visitor.get(path)
    review = clarification_form(page, path, ["answer_detail"])
    check.assertIn("COMPLETAR MI APORTE", page.content.decode())
    status, = elements(parse_html(page.content.decode()), "div", **{"class": "source-status"})
    check.assertIn("Seguimiento editorial · Administración", str(status))
    data = dict(review=review, answer_detail="\r\n\r\nAnexo <17>\r\nFila 2.")
    for browser in (client(), admin):
        doc = browser.get(path).content.decode()
        check.assertNotIn('id="clarification"', doc)
        check.assertNotIn(review, doc)
        check.assertEqual(submit(browser, endpoint, data).status_code, 403)
    check.assertEqual(submit(visitor, endpoint, dict(data, citation="Otra")).status_code, 400)
    check.assertEqual(submit(visitor, endpoint, dict(data, answer_detail=" ")).status_code, 400)
    translated = submit(visitor, endpoint, dict(data, language="en"))
    check.assertEqual(translated.status_code, 200)
    check.assertEqual(clarification_form(translated, path, ["answer_detail"]), review)
    check.assertIn("COMPLETE MY CONTRIBUTION", translated.content.decode())
    check.assertIn("\n\n\nAnexo &lt;17&gt;\nFila 2.", translated.content.decode().replace("\r\n", "\n"))
    check.assertFalse(SourceClarification.objects.exists())
    for text in (data["answer_detail"], "Anexo <17>\nFila 2."):
        check.assertEqual(submit(visitor, endpoint, dict(data, answer_detail=text)).url, path)
    conflict = submit(visitor, endpoint, dict(data, answer_detail="Otra"))
    check.assertEqual(conflict.status_code, 409)
    check.assertEqual(language_destination(parse_html(conflict.content.decode())), path)
    check.assertEqual(SourceClarification.objects.get().text, "Anexo <17>\nFila 2.")
    for browser in (client(), visitor):
        html = browser.get(path).content.decode()
        check.assertIn("Anexo &lt;17&gt;", html)
        check.assertIn("Luna", html)
        check.assertNotIn('id="clarification"', html)
    check.assertEqual(list(PublicSource.objects.order_by("pk").values()), original)
    check.assertEqual(list(SourceReview.objects.order_by("pk").values()), previous)
    check.assertEqual(SourceAuthor.objects.count(), 2)
    with check.assertRaises(IntegrityError):
        SourceAuthor.objects.update(digest="x" * 64)
    with check.assertRaises(IntegrityError):
        SourceClarification.objects.update(text="Otra")
    return data


def document_form(author, manager, path, corrected):
    """El mismo control en ambos recorridos. Traducir el borrador nunca envía una corrección."""
    endpoint = path + "completar/"
    for language, label, hint in (("es", "Enlace corregido al documento", "sin contraseñas"),
                                  ("en", "Corrected document link", "without passwords")):
        response = author.get(path, HTTP_ACCEPT_LANGUAGE=language)
        review = clarification_form(response, path, ["answer_document"])
        form, = elements(parse_html(response.content.decode()), "form", id="clarification")
        field, = elements(form, "textarea", name="answer_document", maxlength="2000", inputmode="url")
        check.assertIn("required", dict(field.attributes))
        check.assertEqual(dict(field.attributes)["aria-describedby"], "hint_document")
        check.assertFalse(field.children)
        check.assertIn(label, form)
        check.assertIn(hint, form)
    data = dict(review=review, answer_document=corrected)
    for browser in (client(), manager):
        html = browser.get(path).content.decode()
        check.assertNotIn('id="clarification"', html)
        check.assertNotIn(review, html)
        check.assertEqual(submit(browser, endpoint, data).status_code, 403)
    check.assertEqual(author.post(endpoint, data).status_code, 403)
    for extra in (dict(answer_detail="Texto"), dict(answer_duration="3"), dict(citation=corrected),
                  dict(answer_document=[corrected, corrected]), dict(answer_document=""),
                  dict(answer_document=corrected.ljust(2001, "x")), dict(answer_document="file:///registro"),
                  dict(answer_document="https://alias@campus.example.org/registro"), dict(answer_document="Anexo 7")):
        error = submit(author, endpoint, dict(data, **extra))
        check.assertEqual(error.status_code, 400)
        if "answer_document" in extra:
            check.assertIn('id="error_document"', error.content.decode())
    bad = "https://campus.example.org/anexo con espacio?a=1&b=2#p17".ljust(2000, "x")
    for language, message in (("en", "Enter a document link"), ("es", "Escribe el enlace al documento")):
        translated = submit(author, endpoint, dict(data, answer_document=bad, language=language, retry="1"))
        check.assertEqual((translated.status_code, translated.headers["Content-Language"]), (200, language))
        check.assertEqual(clarification_form(translated, path, ["answer_document", "retry"]), review)
        html = translated.content.decode()
        page = parse_html(html)
        field, = elements(page, "textarea", id="answer_document", maxlength="2000", inputmode="url")
        check.assertEqual(dict(field.attributes)["aria-invalid"], "true")
        check.assertCountEqual(dict(field.attributes)["aria-describedby"].split(), ["error_document", "hint_document"])
        alert, = elements(page, "p", id="error_document", role="alert")
        check.assertIn(message, alert)
        hint, = elements(page, "p", id="hint_document")
        check.assertIn("sin contraseñas" if language == "es" else "without passwords", hint)
        check.assertEqual(textarea_value(html, "answer_document"), bad)
    fixed = submit(author, endpoint, dict(data, language="es", retry="1"))
    check.assertEqual(clarification_form(fixed, path, ["answer_document"]), review)
    check.assertEqual(textarea_value(fixed.content.decode(), "answer_document"), corrected)
    check.assertNotIn('id="error_document"', fixed.content.decode())
    check.assertNotIn(corrected, unescape(client().get(path).content.decode()))
    return data


def editorial_document(manager, admin):
    """Una petición de enlace y un comentario editorial tienen efectos distintos."""
    from django.db import transaction
    from pruebas.asignacion_aportes_case import candidate
    from pruebas.portal_case import activation_tab
    from pruebas.validacion_aportes_case import simultaneous as send_both
    from servidor.administracion.models import PublicSource, SourceReview
    from servidor.administracion.proyectos import activate
    from servidor.investigacion import asignacion_aportes as reviews
    from servidor.investigacion.acciones import append, editing, timeline

    project = activate(user=admin, question="¿Cuándo abre la sala?")
    key = project.pk
    url = f"/p/{key}/aportar/{project.root_id}/"
    author = client()
    values = dict(draft(author.get(url), "es"), citation="https://campus.example.org/horas.pdf",
                  passage="Horario de la sala", credit_mode="named", public_credit="Brisa")
    path = submit(author, url, values).url
    original, = reviews.pending_tasks(key)
    records = timeline(key)
    source = PublicSource.objects.filter(pk=values["contribution_id"])
    before = source.values().get()
    endpoint = path + "completar/"
    note = "https://campus.example.org/nota"
    ticket = editorial_preview(manager, path, status="more_information", message="¿Qué horario?")
    check.assertEqual(submit(manager, "/gestion" + path, dict(ticket, private_reason="Motivo reservado")).url, path)
    review = clarification_form(author.get(path), path, ["answer_detail"])
    check.assertEqual(submit(author, endpoint, dict(review=review, answer_document=note)).status_code, 400)
    check.assertEqual(submit(author, endpoint, dict(review=review, answer_detail=note)).url, path)
    public = client().get(path).content.decode()
    check.assertIn(note, public)
    check.assertFalse(any(elements(parse_html(public), "a", href=note)))
    check.assertEqual(reviews.pending_tasks(key), [original])

    for language, hint in (("es", "Si el enlace no funciona"), ("en", "If the link does not work")):
        check.assertIn(hint, manager.get(path, HTTP_ACCEPT_LANGUAGE=language).content.decode())
        check.assertNotIn(hint, author.get(path, HTTP_ACCEPT_LANGUAGE=language).content.decode())
    ticket = editorial_preview(manager, path, status="unavailable", revision=1, message="El documento no abre.")
    check.assertEqual(submit(manager, "/gestion" + path, dict(ticket, private_reason="Motivo reservado")).url, path)
    stale = editorial_preview(manager, path, status="referred", revision=2, message="Todavía sin enlace.")
    corrected = "https://campus.example.org/horarios?turno=1&curso=3#sala".ljust(2000, "x")
    data = document_form(author, manager, path, corrected)
    check.assertFalse(records.filter(kind="validation.document").exists())
    # Derivar la fuente no resuelve la petición de enlace que sigue abierta.
    with transaction.atomic():
        check.assertEqual(submit(manager, "/gestion" + path, dict(stale, private_reason="Derivación")).url, path)
        check.assertEqual(clarification_form(author.get(path), path, ["answer_document"]), data["review"])
        preview = editorial_preview(manager, path, status="examining", revision=3, message="Revisando.")
        check.assertEqual(submit(author, endpoint, data).url, path)
        check.assertEqual(records.get(kind="validation.document").data["document"], corrected)
        check.assertEqual(source.values().get(), before)
        check.assertIn("Aclaración pendiente de revisión", author.get(path).content.decode())
        check.assertEqual(submit(manager, "/gestion" + path, dict(preview, private_reason="Anterior")).status_code, 409)
        transaction.set_rollback(True)
    # Una anotación cruzada o ajena no debe consumir la petición ni cambiar la tarea.
    with transaction.atomic():
        uid = values["contribution_id"]
        other = "https://campus.example.org/otro"
        event_data = dict(source_id=uid, review_id=SourceReview.objects.get(source_id=uid, revision=2).pk,
                          document=other)
        with editing(key) as locked:
            for actor, change in (("Mar", {}), ("visitante", {"source_id": str(uuid4())}),
                                  ("visitante", {"review_id": SourceReview.objects.get(source_id=uid, revision=1).pk}),
                                  ("visitante", {"document": "file:///otro"})):
                append(locked, project.root_id, kind="validation.document", actor_id=actor,
                       reason="Evento sin correspondencia", data=dict(event_data, **change))
        check.assertEqual(reviews.pending_tasks(key), [original])
        page = author.get(path)
        check.assertEqual(clarification_form(page, path, ["answer_document"]), data["review"])
        check.assertNotIn(other, page.content.decode())
        transaction.set_rollback(True)
    # El reintento del alta recupera el recibo sin transferir la sesión autora.
    reader = client()
    reader.get(url)
    check.assertEqual(submit(reader, url, values).url, path)
    check.assertEqual(submit(reader, endpoint, data).status_code, 403)
    check.assertEqual(send_both(author, endpoint, [data, data]), [302, 302])
    check.assertEqual(submit(author, endpoint, dict(data, answer_document=note)).status_code, 409)
    check.assertEqual(submit(manager, "/gestion" + path, dict(stale, private_reason="Anterior")).status_code, 409)
    check.assertEqual(submit(author, url, dict(values, citation=corrected)).status_code, 400)
    event = records.get(kind="validation.document")
    check.assertEqual(event.data["document"], corrected)
    check.assertEqual(reviews.pending_tasks(key, until=event.sequence - 1), [original])
    task, = reviews.pending_tasks(key)
    check.assertEqual(task.task_id, original.task_id)
    check.assertNotEqual(task.target_version, original.target_version)
    check.assertEqual(task.evidence_sequence, event.sequence)
    check.assertEqual(reviews.record_source(source.get()), task)
    with transaction.atomic():
        sent = editorial_preview(manager, path, status="referred", revision=2, message="En evaluación.")
        check.assertEqual(submit(manager, "/gestion" + path, dict(sent, private_reason="Nota interna")).url, path)
        update, = elements(parse_html(reader.get(path).content.decode()), "div", **{"class": "source-update"})
        check.assertIn("Aclaración pendiente de revisión", update)
        check.assertTrue(any(elements(update, "a", href=corrected)))
        later = editorial_preview(manager, path, status="unavailable", revision=3, message="Enlace caducado.")
        check.assertEqual(submit(manager, "/gestion" + path, dict(later, private_reason="Otra nota")).url, path)
        waiting = parse_html(reader.get(path).content.decode())
        check.assertFalse(any(elements(waiting, "a", href=corrected)))
        check.assertIn("Aclaración sustituida", waiting)
        message = "Aún esperamos el segundo enlace."
        pending = editorial_preview(manager, path, status="examining", revision=4, message=message)
        latest = "https://campus.example.org/nuevo.pdf"
        prompt = clarification_form(author.get(path), path, ["answer_document"])
        check.assertEqual(submit(author, endpoint, dict(review=prompt, answer_document=latest)).url, path)
        check.assertEqual(submit(author, endpoint, data).url, path)
        for lang, page in language_round_trip(reader, path):
            # La revisión editorial sigue en 4, pero ya se recibió otra versión del documento.
            tab = activation_tab(manager, lang)
            reason = "Motivo de la consulta anterior"
            for value in (message, reason):
                conflict = submit(tab, "/gestion" + path, dict(pending, private_reason=value))
                form = restored_draft(conflict, message, pending["ticket"], reason, "Otra nota", "Motivo reservado",
                                      cause="La ficha cambió" if lang == "es" else "The record changed")
                check.assertTrue(any(elements(form, "input", name="revision", value="4")))
            update, = elements(page, "div", **{"class": "source-update"})
            link, = elements(update, "a", href=latest)
            check.assertEqual(set(dict(link.attributes)["rel"].split()), {"noopener", "noreferrer", "nofollow", "ugc"})
            check.assertFalse(any(elements(page, "a", href=corrected)))
            history, = elements(page, "ol")
            entries = list(elements(history, "li"))
            old, new = entries[4], entries[-1]
            check.assertIn("horarios?turno", old)
            check.assertIn("Aclaración sustituida" if lang == "es" else "Clarification superseded", old)
            check.assertIn(latest, new)
            check.assertIn("Aclaración pendiente de revisión" if lang == "es" else "Clarification awaiting review", new)
            for private in ("Nota interna", "Otra nota", "Motivo reservado", prompt, data["review"],
                            message, reason, pending["ticket"]):
                check.assertNotIn(private, str(page))
        transaction.set_rollback(True)
    with check.assertRaisesRegex(ValueError, "La tarea ya no está abierta"):
        reviews.assign(key, original, candidates=[candidate(original, "Río")])
    person = candidate(task, "Mar")
    selection = reviews.assign(key, task, candidates=[person])
    evidence = reviews.read_evidence(key, task, reviewer=person, reservation_id=str(selection.pk))
    check.assertEqual(evidence, dict(citation=before["citation"], passage=before["passage"],
                                     clarifications=[{"document": corrected}]))
    check.assertNotIn('id="editorial"', manager.get(path).content.decode())
    check.assertEqual(source.values().get(), before)
    public = reader.get(path).content.decode()
    update, = elements(parse_html(public), "div", **{"class": "source-update"})
    check.assertIn("Aclaración pendiente de revisión", update)
    check.assertTrue(any(elements(update, "a", href=corrected)))
    for hidden in ("Motivo reservado", "Aclaración validada", "Insumo validado", task.target_version):
        check.assertNotIn(hidden, public)
    check.assertTrue(any(elements(parse_html(public), "a", href=before["citation"])))
    check.assertFalse(records.filter(kind__startswith="help.").exists())


def document_links(project):
    """La forma del enlace se comprueba sin descargarse el documento."""
    from servidor.administracion.fuentes import document_url, submit_source
    from servidor.administracion.models import PublicSource, SourceAuthor
    from servidor.investigacion.acciones import timeline

    for url in ("http://sala.example/archivo.pdf", "https://catálogo.example/Ficha%207?pais=CO&part=1#pág-3",
                "https://doi.example/12.3456/rev.2", "https://sala.example:443/a", "https://[2001:db8::1]/doc",
                "https://192.0.2.3/doc"):
        check.assertEqual(document_url("  " + url + "\n"), url)
    for text in (None, [], "", "Anexo 7", "//sala.example", "/registro.pdf", "www.sala.example/página",
                 "file:///registro.pdf", "mailto:alguien@example.org", "https://sin-dominio", "https:///registro",
                 "https://sala.example:70000/", "https://sala.example:/", "https://sala.example:0/",
                 "https://nombre:clave@sala.example/", "https://sala.example/Acta 17",
                 "https://sala.example/\nacta", "https://sala.example/\0acta", "https://sala.example\\acta",
                 "https://[incompleto", "https://sala..example/", "http://999.0.0.1/",
                 "https://sala.example/" + "A" * 2000):
        check.assertIsNone(document_url(text), text)

    # Una cita textual ya registrada conserva su enlace y no acredita a una nueva sesión.
    entry = f"/p/{project.pk}/aportar/{project.root_id}/"
    visitor = client()
    fields = dict(draft(visitor.get(entry), "es"), citation="Acta histórica, anexo 7", passage="Fila 2")
    legacy = submit_source(project_id=project.pk, event_id=project.root_id, **fields)
    reports = PublicSource.objects.count(), timeline(project.pk).count()
    receipt = f"/fuentes/{legacy.pk}/"
    check.assertIn(legacy.citation, visitor.get(receipt).content.decode())
    for locale, page in language_round_trip(visitor, receipt):
        check_legacy(page, locale)
    for language in ("en", "es"):
        old = submit(visitor, entry, dict(fields, language=language, retry="1"))
        check.assertNotIn('role="alert"', old.content.decode())
        check.assertEqual(draft(old, language), fields)
        check.assertEqual(submit(visitor, entry, fields).url, receipt)
    check.assertEqual(submit(visitor, entry, dict(fields, passage="\r\n  Fila 2  \r\n")).url, receipt)
    legacy.refresh_from_db()
    check.assertEqual(legacy.passage, "Fila 2")
    check.assertFalse(SourceAuthor.objects.filter(source=legacy).exists())
    for changes in (dict(contribution_id=str(uuid4())), dict(passage="Fila 3")):
        check.assertEqual(submit(visitor, entry, dict(fields, **changes)).status_code, 400)
    check.assertEqual((PublicSource.objects.count(), timeline(project.pk).count()), reports)


def interrupted_reception(project):
    """Un corte al guardar la autoría revierte también la fuente recién creada."""
    from servidor.administracion.fuentes import is_source_author, receive_source
    from servidor.administracion.models import PublicSource, SourceAuthor

    uid = uuid4()
    author_key = "clave-inicial"
    data = dict(project_id=project.pk, event_id=project.root_id, contribution_id=str(uid),
                citation="https://sala.example/acta.pdf", passage="Fila 2",
                credit_mode="named", public_credit="Luna", author_key=author_key)
    counts = PublicSource.objects.count(), SourceAuthor.objects.count()
    create_author = SourceAuthor.objects.create

    def fail_author(**fields):
        check.assertTrue(PublicSource.objects.filter(pk=uid).exists())
        create_author(**fields)
        raise RuntimeError("Interrupción al guardar autoría")

    with patch.object(SourceAuthor.objects, "create", side_effect=fail_author):
        with check.assertRaisesRegex(RuntimeError, "Interrupción al guardar autoría"):
            receive_source(**data)
    connection.close()
    check.assertEqual((PublicSource.objects.count(), SourceAuthor.objects.count()), counts)
    check.assertFalse(PublicSource.objects.filter(pk=uid).exists())
    check.assertFalse(SourceAuthor.objects.filter(source_id=uid).exists())
    source, created = receive_source(**data)
    check.assertTrue(created)
    check.assertEqual(source.pk, uid)
    connection.close()
    source.refresh_from_db()
    check.assertEqual((source.event_id, source.citation, source.passage, source.public_credit),
                      (project.root_id, data["citation"], data["passage"], data["public_credit"]))
    binding = SourceAuthor.objects.get(source=source)
    for key in (author_key, "otra-clave"):
        repeated, created = receive_source(**dict(data, author_key=key))
        check.assertFalse(created)
        check.assertEqual(repeated.pk, uid)
        check.assertEqual(SourceAuthor.objects.get(source=source).digest, binding.digest)
    check.assertEqual((PublicSource.objects.count(), SourceAuthor.objects.count()),
                      (counts[0] + 1, counts[1] + 1))
    check.assertTrue(is_source_author(source, author_key))
    check.assertFalse(is_source_author(source, "otra-clave"))


def linked_contribution(manager, admin):
    """La evaluación sustituye una petición manual antigua sin perder su mensaje."""
    from servidor.administracion.models import PublicSource, SourceReview
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.ayuda import respond, verify
    from pruebas.validacion_aportes_case import CASES, open_call

    project = activate(user=admin, question="¿Abre la sala durante el semestre?")
    author = client()
    entry = f"/p/{project.pk}/aportar/{project.root_id}/"
    fields = draft(author.get(entry), "es")
    path = submit(author, entry, dict(fields, citation="https://campus.example.org/anexos/1.pdf")).url
    source = PublicSource.objects.get(pk=fields["contribution_id"])
    url = "/gestion" + path
    old = editorial_preview(manager, path, status="more_information", message="Adjunta el horario.")
    check.assertEqual(submit(manager, url, dict(old, private_reason="Incidencia A")).url, path)
    manual = clarification_form(author.get(path), path, ["answer_detail"])
    stale = editorial_preview(manager, path, revision=1, status="referred", message="Otra consulta")
    open_call(project, CASES[0])
    response = respond(project.pk, "H04", source_id=source.pk, answers=CASES[0][3])
    check.assertEqual(submit(manager, url, dict(stale, private_reason="Incidencia B")).status_code, 409)
    check.assertEqual(submit(author, path + "completar/", dict(review=manual, answer_detail="Obsoleta")).status_code, 409)
    for status in ("unavailable", "more_information", "notice"):
        blocked = dict(action="preview", status=status, message="Interferencia", revision=1)
        check.assertEqual(submit(manager, url, blocked).status_code, 409)
    check.assertNotIn('id="editorial"', manager.get(path).content.decode())
    check.assertIn("<h2>En espera de verificación</h2>", author.get(path).content.decode())
    scope = dict(actor_id="Iris", response_sequence=response.sequence, consumers=[])
    prompt = verify(project.pk, "H04", **scope, accepted=False, pending_fields=["validity"], reason="¿Qué periodo?")
    check.assertEqual(clarification_form(author.get(path), path, ["answer_validity"]), str(prompt.pk))
    reply = dict(review=str(prompt.pk), answer_validity="Primer semestre")
    check.assertEqual(submit(author, path + "completar/", reply).url, path)
    clarification = timeline(project.pk).get(kind="help.clarification")
    answered = author.get(path).content.decode()
    check.assertIn("<h2>Aclaración recibida</h2>", answered)
    check.assertNotIn('id="clarification"', answered)
    validation = verify(project.pk, "H04", **scope, accepted=True,
                        clarification_sequence=clarification.sequence, reason="Periodo comprobado.")
    check.assertEqual(submit(manager, url, blocked).status_code, 409)
    note = SourceReview.objects.get(source=source)
    dates = [source.received_at, note.registered_at, prompt.occurred_at,
             clarification.occurred_at, validation.occurred_at]
    for browser in (manager, author, client()):
        html = browser.get(path).content.decode()
        check.assertIn("<h2>Insumo validado</h2>", html)
        page = parse_html(html)
        summary = summary_box(page)
        check.assertIn("Primer semestre", summary)
        check.assertNotIn("Primer semestre de 2031", summary)
        check.assertIn("Uso pendiente de autorización", summary)
        current, = elements(page, "li", **{"aria-current": "step"})
        check.assertIn("4 · Validación", str(current))
        history, = elements(page, "ol")
        events = list(elements(history, "li"))
        check.assertEqual(len(events), 5)
        check.assertEqual([datetime.fromisoformat(dict(t.attributes)["datetime"]) for t in elements(history, "time")],
                          dates)
        check.assertIn("Administración", str(events[1]))
        check.assertIn("Petición sustituida", events[1])
        for index in (2, 4):
            check.assertIn("Agente revisor 1", str(events[index]))
        for event, expected in zip(events, ("Fuente recibida", "Adjunta el horario.", "¿Qué periodo?",
                                            "Primer semestre", "Periodo comprobado.")):
            check.assertIn(expected, str(event))
        for hidden in ('id="editorial"', 'id="clarification"', "Incidencia", "Interferencia", "Obsoleta"):
            check.assertNotIn(hidden, html)


def cited_clarification(admin):
    """Conservar el regreso al mensaje y el estado de aclaraciones sucesivas."""
    from servidor.administracion.proyectos import activate
    from servidor.agentes.canales import post
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.ayuda import verify
    from pruebas.replica_case import join
    from pruebas.structure_case import debate
    from pruebas.validacion_aportes_case import CASES, draft as response_draft, open_call

    project = activate(user=admin, question="¿Cuánto cuesta el turno?")
    key, event = project.pk, project.root_id
    author = client()
    session, _ = join(key, event, "vega")
    debate(project, event, "Comprobar tarifa")
    call = open_call(project, CASES[1])
    path = f"/p/{key}/ayuda/H12/{call.event_id}/"
    data = dict(response_draft(author.get(path)), citation="https://campus.example.org/tarifa.pdf",
                **{"answer_" + k: v for k, v in CASES[1][3].items()})
    receipt = submit(author, path, data).url
    entry = timeline(key).get(kind="help.response")
    message = post(key, event, session=session, kind="message", request_id="m", body="Revisar precio.")
    channel = post(key, event, session=session, kind="contribution", request_id="c",
                   body="Precio de prueba.", message_sequence=message["sequence"], source_id=data["contribution_id"])
    number = channel["sequence"]
    target = receipt + "?mensaje=" + str(number)
    home = parse_html(author.get(f"/p/{key}/?pregunta=P1").content.decode())
    bubble, = elements(home, id=f"publicacion-{number}")
    actor, = elements(bubble, "a", **{"class": "speaker"})
    args = dict(actor_id="Nara", response_sequence=entry.sequence, consumers=[], accepted=False)
    review = verify(key, "H12", **args, pending_fields=["duration"], reason="¿Duración?")

    def check_return(page):
        back, = elements(page, "a", **{"class": "source-back"})
        check.assertIn(actor.children[0], str(back))
        check.assertEqual(dict(back.attributes)["href"], f"/p/{key}/?pregunta=P1#publicacion-{number}")

    response = author.get(target)
    original_session = session_id(author)
    check.assertTrue(original_session)

    def duration_page(response, *, retry=False):
        check.assertTrue(session_id(author) == original_session)
        fields = ["answer_duration", "retry"] if retry else ["answer_duration"]
        check.assertEqual(clarification_form(response, receipt, fields, message=number), str(review.pk))
        page = parse_html(response.content.decode())
        check.assertEqual(any(elements(page, id="error_duration", role="alert")), retry)
        check_return(page)
        return page

    page = duration_page(response)
    form, = elements(page, "form", id="clarification")
    field, = elements(form, "textarea", name="answer_duration")
    check.assertFalse(field.children)
    check.assertFalse(any(elements(form, id="discrepancy_duration")))
    endpoint = dict(form.attributes)["action"]
    invalid = dict(review=str(review.pk), answer_duration="0")
    refused = submit(author, endpoint, invalid)
    check.assertEqual(refused.status_code, 400)
    page = duration_page(refused, retry=True)
    answer = dict(review=str(review.pk), answer_duration="3,5")
    for locale, values in (("en", invalid), ("es", answer), ("en", answer), ("es", answer)):
        switch, = elements(page, "button", name="language", form="clarification", value=locale)
        fields = dict(values, language=dict(switch.attributes)["value"])
        if any(elements(page, "input", name="retry", value="1")):
            fields["retry"] = "1"
        response = submit(author, endpoint, fields)
        check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, locale))
        page = duration_page(response, retry=values == invalid)
        field, = elements(page, "textarea", name="answer_duration")
        check.assertEqual(field.children, [values["answer_duration"]])
    check.assertFalse(timeline(key).filter(kind="help.clarification").exists())
    check.assertEqual(submit(author, endpoint, answer).url, target)

    # Al terminar la aclaración, el selector vuelve a usar /idioma/ en ambas sesiones.
    reader = client()
    for browser in (author, reader):
        for _, page in language_round_trip(browser, target):
            check_return(page)
            copy_field(page, receipt)
            check.assertFalse(any(elements(page, "form", id="clarification")))
    check.assertTrue(session_id(author) == original_session)
    check.assertIsNone(session_id(reader))
    next_review = verify(key, "H12", **args, pending_fields=["billing_rule"], reason="¿Se cobra por hora?",
                         clarification_sequence=timeline(key).get(kind="help.clarification").sequence)
    # Seguir al agente y volver a abrir la cita tampoco cambia la sesión autora.
    for _, page in language_round_trip(author, channel["tracking_url"]):
        bubble, = elements(page, id=f"publicacion-{number}")
        check.assertTrue(any(elements(bubble, "a", href=target)))
    check.assertEqual(clarification_form(author.get(target), receipt, ["answer_billing_rule"], message=number),
                      str(next_review.pk))
    for lang, page in language_round_trip(reader, target):
        check_return(page)
        copy_field(page, receipt)
        check.assertFalse(any(elements(page, "form", id="clarification")))
        check.assertNotIn(str(next_review.pk), str(page))
        history, = elements(page, "ol")
        initial, requested, clarified, waiting = elements(history, "li")
        check.assertIn("Fuente recibida" if lang == "es" else "Source received", initial)
        check.assertIn("Petición respondida" if lang == "es" else "Request answered", requested)
        check.assertIn("3,5", clarified)
        check.assertIn("Aclaración pendiente de revisión" if lang == "es" else "Clarification awaiting review", clarified)
        check.assertIn("Pendiente de respuesta" if lang == "es" else "Awaiting a reply", waiting)
        check.assertIn("Agente revisor 1" if lang == "es" else "Reviewing agent 1", str(waiting))
    public = reader.get(receipt).content.decode()
    check.assertNotIn("Solicitud cerrada", public)
    check.assertIn("Aclaración pendiente de revisión", public)
    check.assertIn("3,5 horas", public)
    check.assertNotIn('id="clarification"', public)
    check.assertEqual(submit(reader, endpoint, answer).status_code, 403)


def compared_sources(guest, source, twin, receipt, cited):
    """Una URL idéntica no traslada verificación, uso ni autoría a otra fuente."""
    from servidor.administracion.models import PublicSource

    for path in (receipt, cited):
        joiner = "&" if "?" in path else "?"
        target = f"{path}{joiner}comparar={twin.pk}"
        initial = parse_html(guest.get(path).content.decode())
        check.assertTrue(any(elements(initial, "a", href=target + "#comparacion")))
        check.assertFalse(any(elements(initial, "article", **{"class": "source-column"})))
        for lang, page in language_round_trip(guest, target):
            section, = elements(page, id="comparacion")
            current, related = elements(section, "article")
            for text in ("H04", "P23 v1", "P31 v1", "Secretaría", "Primer semestre de 2031",
                         "Lunes a viernes, 9 a 15 h.", "Uso autorizado" if lang == "es" else "Use authorized"):
                check.assertIn(text, current)
            for text in ("H04", "P23", "P31", "Use authorized", "Uso autorizado"):
                check.assertNotIn(text, related)
            check.assertIn("Sin dato validado" if lang == "es" else "No validated data", related)
            check.assertTrue(any(elements(section, "a", href=path + "#comparacion")))
            check.assertTrue(any(elements(related, "a", href=f"/fuentes/{twin.pk}/#original")))
            check.assertFalse(any(elements(section, "form")))
            copy_field(page, receipt)
            if path == cited:
                identity, = elements(initial, "dl", **{"class": "source-identity"})
                issuer, agent = elements(identity, "dd")
                check.assertIn("Secretaría", issuer)
                check.assertIn("Mar", agent)
                check.assertNotIn("Mar", issuer)
                title, = elements(page, "h1")
                check.assertIn("campus.example.org", title)
                check.assertNotIn("Mar", title)
    reverse = f"/fuentes/{twin.pk}/?comparar={source.pk}"
    page = parse_html(guest.get(reverse).content.decode())
    current, related = elements(page, "article", **{"class": "source-column"})
    check.assertNotIn("P23", current)
    check.assertNotIn("P23", summary_box(page))
    check.assertIn("P23", related)
    check.assertFalse(any(elements(page, "div", **{"class": "source-validations"})))
    elsewhere = PublicSource.objects.exclude(event__project_id=source.event.project_id).first()
    for value in ("", "x", str(source.pk), twin.pk.hex, "{" + str(twin.pk) + "}",
                  f"{twin.pk}&comparar={twin.pk}", f"{twin.pk}&corte=1", str(uuid4()), str(elsewhere.pk)):
        check.assertEqual(guest.get(receipt + "?comparar=" + value).status_code, 404)
    check.assertEqual(submit(guest, reverse, {"action": "activate"}).status_code, 405)
    check.assertEqual(submit(guest, receipt + f"completar/?comparar={twin.pk}", {}).status_code, 403)
    check.assertEqual(submit(guest, "/gestion" + reverse, {"action": "preview"}).status_code, 403)


def document_usage(admin):
    """Ni el permiso de H04 ni la cita en el canal acreditan un resultado."""
    from pruebas.replica_case import join
    from pruebas.revision_aportes_case import receive, reserve
    from pruebas.structure_case import debate
    from pruebas.validacion_aportes_case import CASES
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.models import Project, PublicSource
    from servidor.agentes.canales import post
    from servidor.conocimiento.hallazgos import record
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import reopen, snapshot
    from servidor.investigacion.history import record_version

    excerpts = ("Secretaría.\n  Primer semestre de 2031.", "Lunes a viernes, 9 a 15 h.")
    passage = "\n  " + "\n\n".join(excerpts) + "  \n"
    key, task, _, receipt = receive(admin, CASES[0][1], CASES[0][3], passage)
    source = PublicSource.objects.get(event__project_id=key)
    check.assertEqual(source.passage, passage)
    args = key, source.event_id
    twin = submit_source(project_id=key, event_id=source.event_id, contribution_id=uuid4(),
                         citation=source.citation, passage=source.passage)
    approval = dict(response_sequence=task.response_sequence, accepted=True, reason="Horario confirmado.",
                    excerpts=excerpts, **reserve(key, task, "Sol"))
    debate(Project.objects.get(pk=key), source.event_id, "Verificar el horario")
    session, _ = join(*args, "Mar")
    message = post(*args, session=session, request_id="m", kind="message", body="¿Abre el sábado?")
    entry = post(*args, session=session, request_id="a", kind="contribution", source_id=str(source.pk),
                 message_sequence=message["sequence"], body="Solo abre entre semana.")
    cited = receipt + f'?mensaje={entry["sequence"]}'
    guest = client()
    payload = dict(origin=entry["sequence"], period="2031", expected="Abrir el sábado.",
                   observed="Solo abrió entre semana.")

    # Una observación anterior al permiso nunca se convierte en un uso autorizado.
    early = record(*args, session=session, request_id="previo", action="observation",
                   payload=dict(payload, observed="Observación anterior al permiso."))
    for path in (receipt, cited):
        check.assertFalse(any(elements(parse_html(guest.get(path).content.decode()), id="incorporaciones")))
    with transaction.atomic():
        ayuda.verify(key, "H04", consumers=[], **approval)
        unchecked = record(*args, session=session, request_id="sin-permiso", action="observation", payload=payload)
        for path in (receipt, cited):
            for lang, page in language_round_trip(guest, path):
                check.assertNotIn("Incorporado" if lang == "es" else "Incorporated", str(page))
                check.assertNotIn(str(unchecked.pk), str(page))
                check.assertFalse(any(elements(page, id="incorporaciones")))
        transaction.set_rollback(True)
    ayuda.verify(key, "H04", consumers=["P23", "P31"], **approval)
    for path in (receipt, cited):
        for lang, page in language_round_trip(guest, path):
            step, = elements(page, "li", **{"aria-current": "step"})
            check.assertIn("5 · ", step)
            check.assertNotIn("Incorporado" if lang == "es" else "Incorporated", str(page))
            check.assertNotIn("#resultado-", str(page))
            # El selector de idioma también menciona el fragmento en su script.
            check.assertFalse(any(elements(page, id="incorporaciones")))
            check.assertFalse(any(elements(page, "a", href="#incorporaciones")))
    compared_sources(guest, source, twin, receipt, cited)

    finding = record(*args, session=session, request_id="h", action="observation", payload=payload)
    for path in (receipt, cited):
        for lang, page in language_round_trip(guest, path):
            copy_field(page, receipt)
            original, = elements(page, id="original")
            check.assertTrue(any(elements(original, "a", href="#incorporaciones")))
            uses, = elements(page, id="incorporaciones")
            check.assertIn("Incorporado" if lang == "es" else "Incorporated", uses)
            check.assertNotIn("/ediciones/", str(uses))
            check.assertNotIn(str(early.pk), str(page))
            check.assertNotIn(early.data["payload"]["observed"], str(page))
            link, = elements(uses, "a", href=f"/p/{key}/hallazgos/{finding.pk}/")
            check.assertIn(f"{'Hallazgo' if lang == 'es' else 'Finding'} {finding.sequence} ·", link)
            title, = elements(link, "bdi")
            check.assertEqual(title.children, [payload["observed"]])
            result = parse_html(guest.get(dict(link.attributes)["href"]).content.decode())
            heading, = elements(result, "h1")
            check.assertEqual(heading.children, title.children)
            back, = elements(result, "a", href=receipt)
            html = guest.get(dict(back.attributes)["href"]).content.decode()
            check_passage(html, passage)
            check.assertEqual(re.findall(r"<blockquote>(.*?)</blockquote>", html, re.S), list(excerpts))
            returned = parse_html(html)
            original, = elements(returned, id="original")
            document, = elements(original, "a", href=source.citation)
            check.assertIn("Abrir documento" if lang == "es" else "Open document", document)
    other = guest.get(f'/fuentes/{twin.pk}/?mensaje={entry["sequence"]}').content.decode()
    check.assertNotIn("Incorporado", other)
    check.assertNotIn(str(finding.pk), other)
    check.assertNotIn(payload["observed"], other)
    check.assertEqual(timeline(key).last(), finding)
    # Una reapertura no borra el uso registrado ni autoriza el siguiente.
    for q in ("P23", "P31"):
        old = snapshot(key).nodes[q]["event_id"]
        new = record_version(project_id=key, question_id=q, event_id=uuid4().hex, version=2,
                             text="¿Qué horario rige este verano?", author_id="Sol", origin="Ensayo",
                             reason="Cambio de periodo", rule_id="muestra", rule_version=1)
        reopen(key, user=admin, previous_event=old, event_id=new.pk, reason="Cambio de periodo")
    later = record(*args, session=session, request_id="posterior", action="observation",
                   payload=dict(payload, observed="Cambio de horario en verano."))
    for lang, page in language_round_trip(guest, receipt):
        check.assertIn("Sin usos vigentes" if lang == "es" else "No current permissions", page)
        uses, = elements(page, id="incorporaciones")
        check.assertIn(str(finding.pk), str(uses))
        check.assertNotIn(str(later.pk), str(uses))
        check.assertNotIn(later.data["payload"]["observed"], uses)


def version_returns(admin):
    """Las vistas 06 y 11 vuelven a la ficha, la 04 a la cita y la 05 al canal de la misma versión."""
    from pruebas.salas import sample
    from pruebas.replica_case import original_objection
    from pruebas.valoracion_case import check_share
    from servidor.administracion.models import PublicSource, SourceAuthor, SourceReportConsent, SourceReview
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import reopen, snapshot
    from servidor.investigacion.history import record_version

    project = sample(admin, waiting=True)
    key = project.pk
    event = snapshot(key).nodes["P17"]["event_id"]
    post = original_objection(key, event)
    number = post["sequence"]
    source = f'/fuentes/{post["source_id"]}/'
    tracking = post["tracking_url"]
    question = f"/p/{key}/?pregunta=P17"
    reader = client()
    form_url = f"/p/{key}/aportar/{event}/"
    form = reader.get(form_url)
    fields = draft(form, "es")
    invalid = submit(reader, form_url, dict(fields, citation="Acta"))
    check.assertEqual(invalid.status_code, 400)
    retry = dict(draft(invalid, "es"), citation="https://sala.example/acta.pdf")
    back, = elements(parse_html(form.content.decode()), "a", **{"class": "source-back"})
    check.assertEqual(dict(back.attributes)["href"], question + "#ficha")
    live = parse_html(reader.get(source).content.decode())
    back, = elements(live, "a", **{"class": "source-back"})
    check.assertEqual(dict(back.attributes)["href"], question + "#ficha")
    newer = record_version(event_id=uuid4().hex, project_id=key, question_id="P17", version=2,
                           text="¿Cuál es la nueva tarifa?", author_id="Ana", origin="acta",
                           rule_id="R", rule_version=1, reason="Cambio de periodo")
    reopen(key, user=admin, previous_event=event, event_id=newer.pk, reason="Nueva tarifa")
    other = client()
    url = f"/p/{key}/aportar/{newer.pk}/"
    current = dict(draft(other.get(url), "es"), citation="https://sala.example/acta-v2.pdf")
    receipt = submit(other, url, current).url
    second = PublicSource.objects.get(pk=current["contribution_id"])
    check.assertEqual(second.event_id, newer.pk)
    # Un reintento desde el formulario de V1 nunca recupera el recibo de V2 ni da de alta el informe.
    models = (PublicSource, SourceAuthor, SourceReview, SourceReportConsent)
    before = [model.objects.count() for model in models], timeline(key).count()
    for browser in (reader, other):
        attempt = dict(current, retry="1", monthly_report="1", report_email="otra.version@example.org")
        rejected = submit(browser, form_url, attempt)
        check.assertEqual(rejected.status_code, 400)
        check.assertNotIn("Location", rejected.headers)
        check.assertNotIn(receipt, rejected.content.decode())
        check.assertIn("El envío ya se registró con otro contenido.", rejected.content.decode())
    check.assertEqual(([model.objects.count() for model in models], timeline(key).count()), before)
    check.assertEqual(reader.get(f"{source}?comparar={second.pk}").status_code, 404)
    check.assertNotIn(second.citation, reader.get(source).content.decode())
    count = timeline(key).count(), PublicSource.objects.count()
    check.assertIn("P17 · v2", reader.get(question).content.decode())
    for language in ("en", "es"):
        translated = submit(reader, form_url, dict(fields, language=language))
        check.assertEqual(draft(translated, language), fields)
        corrected = submit(reader, form_url, dict(retry, language=language))
        check.assertEqual(draft(corrected, language), dict(fields, citation=retry["citation"]))
        check.assertEqual((timeline(key).count(), PublicSource.objects.count()), count)
        link, = elements(parse_html(translated.content.decode()), "a", **{"class": "source-back"})
        destination = dict(link.attributes)["href"]
        check.assertEqual(destination, f"{question}&corte={number}#ficha")
        check.assertIn("P17 · v1", reader.get(destination).content.decode())
    for path, anchor in ((source, "ficha"), (source + f"?mensaje={number}", f"publicacion-{number}"),
                         (tracking, "canal")):
        for locale, page in language_round_trip(reader, path):
            if path == tracking:
                check_share(page, tracking, locale)
                head, = elements(page, "div", **{"class": "tracking-head"})
                link, = elements(head, "a")
            else:
                copy_field(page, source)
                link, = elements(page, "a", **{"class": "source-back"})
            destination = dict(link.attributes)["href"]
            check.assertEqual(destination, f"{question}&corte={number}#{anchor}")
            response = reader.get(destination)
            check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, locale))
            project_page = parse_html(response.content.decode())
            card, = elements(project_page, id="ficha")
            check.assertIn("P17 · v1", str(card))
            check.assertNotIn(newer.text, str(card))
            check.assertEqual(len(list(elements(project_page, id=anchor))), 1)
            bubble, = elements(project_page, id=f"publicacion-{number}")
            check.assertIn(post["body"], str(bubble))


def anonymous_contribution(project, other, visitor, follow):
    """La misma elección rige el formulario, el reintento y el enlace de lectura."""
    from servidor.administracion.fuentes import is_source_author
    from servidor.administracion.models import Project, PublicSource, SourceAuthor, SourceReview
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.history import record_version

    with editing(project.pk) as locked:
        append(locked, project.root_id, kind="trial.translation", actor_id="muestra",
               reason="Traducción de ensayo", data={"original": "es", "language": "en", "text": "Trial rate"})
    url = f"/p/{project.pk}/"
    form_url = f"{url}aportar/{project.root_id}/"
    for locale, invitation in INVITATION.items():
        project_page = parse_html(visitor.get(url, HTTP_ACCEPT_LANGUAGE=locale).content.decode())
        button, = elements(project_page, "a", href=form_url)
        check.assertEqual(button.children, [invitation])
    page = visitor.get(form_url)
    initial = draft(page, "es")
    token = initial["contribution_id"]
    check.assertEqual(UUID(token).version, 4)
    check.assertEqual((initial["credit_mode"], initial["public_credit"]), ("anonymous", ""))
    fields = dict(initial, citation="https://sala.example/acta.pdf?seccion=17&estudio=1#fila-17",
                  passage="Acta <script> de la sala. Fila 17, tarifa por hora",
                  public_credit="Dato que debe descartarse")
    check.assertEqual(visitor.post(form_url, fields).status_code, 403)
    invalid_entries(visitor, form_url, fields, "es")
    ambiguous = dict(fields, credit_mode=["anonymous", "named"], language="en")
    translated_error = submit(visitor, form_url, ambiguous)
    check.assertNotIn(fields["public_credit"], translated_error.content.decode())
    check.assertEqual(draft(translated_error, "en")["credit_mode"], "anonymous")
    invalid_entries(visitor, form_url, fields, "en")
    check.assertEqual(visitor.post(form_url, dict(fields, language="en")).status_code, 403)
    for unsupported in ("", "fr", ["en", "es"]):
        check.assertEqual(submit(visitor, form_url, dict(fields, language=unsupported)).status_code, 400)
    check.assertEqual(submit(visitor, f"{url}aportar/{other.root_id}/", fields).status_code, 404)
    check.assertEqual(submit(visitor, f"{url}aportar/{uuid4().hex}/", fields).status_code, 404)
    check.assertEqual(PublicSource.objects.count(), 0)
    newer = record_version(event_id=uuid4().hex, project_id=project.pk, question_id="P1",
                           version=2, text="Tarifa para el nuevo año", author_id="Ana",
                           origin="acta", rule_id="R", rule_version=1, reason="Ajustar el periodo")

    def anonymous_draft(response, locale):
        html = response.content.decode()
        check.assertNotIn(fields["public_credit"], html)
        check.assertIn("P1 · Versión 1" if locale == "es" else "P1 · Version 1", html)
        check.assertNotIn("Tarifa para el nuevo año", html)
        values = draft(response, locale)
        check.assertEqual((values["credit_mode"], values["public_credit"]), ("anonymous", ""))
        return values

    # Sin JS puede llegar el alias que se escribió antes de elegir Anónimo.
    named = dict(fields, credit_mode="named", citation="Anexo sin enlace")
    rejected = submit(visitor, form_url, named)
    check.assertEqual(rejected.status_code, 400)
    retry = draft(rejected, "en")
    check.assertEqual(retry, dict(named, retry="1"))
    retry["credit_mode"] = "anonymous"
    for locale, other_locale in (("en", "es"), ("es", "en")):
        rejected = submit(visitor, form_url, retry)
        check.assertEqual(rejected.status_code, 400)
        check.assertEqual(anonymous_draft(rejected, locale), dict(retry, public_credit=""))
        translated = submit(visitor, form_url, dict(retry, language=other_locale))
        check.assertEqual(translated.status_code, 200)
        check.assertEqual(anonymous_draft(translated, other_locale), dict(retry, public_credit=""))
    unset = dict(retry)
    del unset["credit_mode"]
    missing = submit(visitor, form_url, unset)
    check.assertEqual(missing.status_code, 400)
    check.assertEqual(anonymous_draft(missing, "en"), dict(retry, public_credit=""))
    check.assertFalse(PublicSource.objects.exists())
    check.assertFalse(SourceAuthor.objects.exists())
    # Dos saltos iniciales, espacios, marcado escapado y un salto interior justo al límite.
    fields["citation"] = ("\n\n" + fields["citation"]).ljust(2000, "A")
    fields["passage"] = ("\n\n" + fields["passage"] + "\n  ").ljust(3997, "P") + "  \n"
    wire = dict(fields, citation=fields["citation"].replace("\n", "\r\n"),
                passage=fields["passage"].replace("\n", "\r\n"))
    # V2 ya existe. Cambiar el idioma del borrador completo de V1 no lo publica.
    english = submit(visitor, form_url, dict(wire, language="en"))
    check.assertEqual(english.status_code, 200)
    translated = anonymous_draft(english, "en")
    check.assertEqual(translated, dict(fields, public_credit=""))
    for label in ("Trial rate", "Read the Spanish original", "Tarifa de ensayo"):
        check.assertIn(label, english.content.decode())
    check.assertEqual(PublicSource.objects.count(), 0)
    # El evento procede de la ruta. El campo adicional del cuerpo no lo sustituye.
    result = submit(visitor, form_url, dict(wire, event_id=other.root_id))
    check.assertEqual(result.status_code, 302)
    check.assertEqual(result.url, f"/fuentes/{token}/")
    # Si se pierde el 302, repetir desde el borrador en español devuelve la misma fuente.
    spanish = anonymous_draft(submit(visitor, form_url, dict(translated, language="es")), "es")
    check.assertEqual(spanish, translated)
    check.assertEqual(submit(visitor, form_url, spanish).url, result.url)
    check.assertEqual(submit(visitor, form_url, fields).url, result.url)
    check.assertEqual(submit(visitor, form_url, dict(fields, passage=fields["passage"].strip())).url, result.url)
    conflict = submit(visitor, form_url, dict(fields, citation="Otra"))
    check.assertEqual(conflict.status_code, 400)
    english = submit(visitor, form_url, dict(anonymous_draft(conflict, "es"), language="en"))
    check.assertIn("already recorded with different content", english.content.decode())
    check.assertTrue(any(elements(parse_html(english.content.decode()), "a", href=form_url)))
    fixed = dict(anonymous_draft(english, "en"), citation=fields["citation"], language="es")
    corrected = submit(visitor, form_url, fixed)
    retry = anonymous_draft(corrected, "es")
    check.assertEqual(retry, translated)
    check.assertEqual(submit(visitor, form_url, retry).url, result.url)
    for changes in (dict(passage="Otra"), dict(credit_mode="named", public_credit="Luna")):
        check.assertEqual(submit(visitor, form_url, dict(fields, **changes)).status_code, 400)
    check.assertEqual(submit(visitor, f"/p/{other.pk}/aportar/{other.root_id}/", fields).status_code, 400)
    # Un identificador ya publicado en V1 tampoco autoriza el alta en V2.
    cross_version = dict(fields, monthly_report="1", report_email="otra.version@example.org")
    check.assertEqual(submit(visitor, f"{url}aportar/{newer.pk}/", cross_version).status_code, 400)
    record = PublicSource.objects.get()
    check.assertEqual((record.event_id, record.event.version), (project.root_id, 1))
    check.assertEqual((record.citation, record.passage), (fields["citation"].strip(), fields["passage"]))
    check.assertEqual(record.public_credit, "")
    check.assertNotIn(result.url, visitor.get(f"/p/{other.pk}/").content.decode())
    public = visitor.get(url).content.decode()
    check.assertIn(result.url, public)
    check.assertNotIn(fields["public_credit"], public)
    report = follow.get(result.url).content.decode()
    check_passage(report, fields["passage"])
    for expected in ("Pendiente de revisión", "Aporte anónimo", "Acta &lt;script&gt;", "Fila 17",
                     "Reconocimiento público", "Seguimiento de los aportes humanos"):
        check.assertIn(expected, report)
    for denied in ("Dato que debe descartarse", "Gestión editorial", "admin-1"):
        check.assertNotIn(denied, report)
    # Con CSRF válido, recuperar el comprobante desde otra sesión no transfiere la autoría.
    before = list(timeline(project.pk).values())
    check.assertEqual(submit(follow, form_url, dict(fields, credit_mode="named")).status_code, 400)
    check.assertEqual(submit(follow, form_url, fields).url, result.url)
    binding = SourceAuthor.objects.get()
    check.assertTrue(is_source_author(record, visitor.session["source_author"]))
    check.assertFalse(is_source_author(record, follow.session["source_author"]))
    check.assertEqual(submit(follow, result.url + "completar/").status_code, 403)
    for browser in (visitor, follow):
        html = browser.get(result.url).content.decode()
        for locale, credit in (("en", "Anonymous contribution"), ("es", "Aporte anónimo")):
            html = switch_language(browser, parse_html(html), locale)
            check.assertIn(credit, html)
            check_passage(html, fields["passage"])
            for hidden in (fields["public_credit"], binding.digest, browser.session["source_author"],
                           'id="editorial"', 'id="clarification"'):
                check.assertNotIn(hidden, html)
        check.assertEqual(submit(browser, url, dict(action="pause")).status_code, 405)
        for action, target in (("activate", "/nueva/"), ("pause", f"/gestion/p/{project.pk}/"),
                               ("budget", f"/gestion/p/{project.pk}/")):
            forged = dict(action=action, daily_founder_tokens=100, is_superuser=True,
                          role="admin", question="Proyecto falso", contribution_id=token)
            check.assertEqual(submit(browser, result.url, forged).status_code, 405)
            check.assertEqual(browser.get(target).status_code, 403)
            check.assertEqual(submit(browser, target, forged).status_code, 403)
        check.assertEqual(submit(browser, "/gestion" + result.url, dict(
            action="preview", status="examining", message="Consulta del acta", revision="0")).status_code, 403)
    check.assertEqual(list(timeline(project.pk).values()), before)
    check.assertFalse(SourceReview.objects.exists())
    check.assertEqual(Project.objects.count(), 2)
    check.assertEqual(Project.objects.get(pk=project.pk).settings_snapshot, project.settings_snapshot)
    return form_url, token, result.url


def editorial_order(manager, admin):
    """Confirmar la segunda vista previa deja la primera fuera de revisión."""
    from servidor.administracion.fuentes import source_tracking
    from servidor.administracion.models import PublicSource, SourceReview, SourceReviewNote
    from servidor.administracion.proyectos import activate

    project = activate(user=admin, question="¿Qué revisión editorial prevalece?")
    author = client()
    entry = f"/p/{project.pk}/aportar/{project.root_id}/"
    values = dict(draft(author.get(entry), "es"), citation="https://campus.example.org/orden.pdf")
    path = submit(author, entry, values).url
    source_id = values["contribution_id"]
    before = source_tracking(PublicSource.objects.get(pk=source_id))
    check.assertEqual(before["revision"], 0)
    first = editorial_preview(manager, path, status="examining", message="Primera revisión")
    second = editorial_preview(manager, path, status="referred", message="Segunda revisión")
    check.assertEqual(submit(manager, "/gestion" + path, dict(second, private_reason="Segundo motivo")).url, path)
    connection.close()
    current = source_tracking(PublicSource.objects.get(pk=source_id))
    check.assertEqual((current["revision"], current["context"]), (1, before["context"]))
    check.assertEqual([(item["reason"], item["label"]) for item in current["history"] if item.get("editorial")],
                      [("Segunda revisión", "Enviada a evaluación científica")])
    stale = submit(manager, "/gestion" + path, dict(first, private_reason="Primer motivo"))
    check.assertEqual(stale.status_code, 409)
    connection.close()
    source = PublicSource.objects.get(pk=source_id)
    review = SourceReview.objects.get(source=source)
    check.assertEqual((review.revision, review.status, review.reason),
                      (1, "Enviada a evaluación científica", "Segunda revisión"))
    check.assertEqual(SourceReviewNote.objects.get(review=review).private_reason, "Segundo motivo")
    check.assertEqual(source_tracking(source), current)


def projection_coherence(manager, admin):
    """El aviso de una fuente y la respuesta de otra se reconstruyen por separado."""
    from pruebas.validacion_aportes_case import CASES, open_call
    from servidor.administracion import vistas
    from servidor.administracion.fuentes import source_tracking, tracking_snapshot
    from servidor.administracion.models import PublicSource
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.asignacion_aportes import pending_tasks
    from servidor.investigacion.ayuda import respond

    project = activate(user=admin, question="¿Abre la sala durante el semestre?")
    key = project.pk
    entry = f"/p/{key}/aportar/{project.root_id}/"

    def publish(name):
        author = client()
        fields = dict(draft(author.get(entry), "es"), citation=f"https://campus.example.org/{name}.pdf",
                      passage=f"Fuente {name} del mismo evento.")
        path = submit(author, entry, fields).url
        return PublicSource.objects.get(pk=fields["contribution_id"]), path, author

    first, path, author = publish("primera")
    second, _, _ = publish("segunda")
    open_call(project, CASES[0])
    message = "El enlace de la primera fuente no abre."
    notice = editorial_preview(manager, path, status="unavailable", message=message)
    check.assertEqual(submit(manager, "/gestion" + path, dict(notice, private_reason="Motivo reservado")).url, path)
    respond(key, "H04", source_id=second.pk, answers=CASES[0][3])
    connection.close()

    def only_read(execute, sql, params, many, context):
        check.assertEqual(sql.lstrip().split()[0].upper(), "SELECT", sql)
        return execute(sql, params, many, context)

    with connection.execute_wrapper(only_read):
        projection = tracking_snapshot(key)
        for source, notices, responses in ((first, [message], []), (second, [], ["H04"])):
            expected = source_tracking(source, projection=projection)
            check.assertEqual([item["reason"] for item in expected["history"] if item.get("editorial")], notices)
            check.assertEqual([uid for uid, _, _ in expected["responses"]], responses)
            check.assertEqual(source_tracking(source), expected)
            check.assertEqual(source_tracking(source, projection=projection), expected)

    # Perder la respuesta HTTP una vez confirmada la corrección de la primera fuente.
    endpoint = path + "completar/"
    data = dict(review=clarification_form(author.get(path), path, ["answer_document"]),
                answer_document="https://campus.example.org/primera-corregida.pdf")
    complete = vistas.complete_source

    def disconnect(**fields):
        complete(**fields)
        check.assertFalse(connection.in_atomic_block)
        raise ConnectionAbortedError

    with patch.object(vistas, "complete_source", disconnect), check.assertRaises(ConnectionAbortedError):
        submit(author, endpoint, data)
    connection.close()
    events = timeline(key)
    confirmed = events.get(kind="validation.document")
    check.assertEqual(confirmed.data["document"], data["answer_document"])
    tasks = pending_tasks(key)
    check.assertEqual(sum(item.evidence_sequence == confirmed.sequence for item in tasks), 1)
    history = list(events.values())
    check.assertEqual(submit(author, endpoint, data).url, path)
    check.assertEqual(submit(author, endpoint, dict(data, answer_document=second.citation)).status_code, 409)
    check.assertEqual(list(events.values()), history)
    check.assertEqual(pending_tasks(key), tasks)


def exercise():
    from pruebas.documento_case import document_metadata, legacy_verification
    from pruebas.informe_aportes_case import report_subscription
    from django.contrib.auth import get_user_model
    from servidor.administracion.models import PublicSource, SourceReview
    from servidor.administracion.proyectos import activate

    admin, user = administrator()
    project = activate(user=user, question="Tarifa de ensayo")
    other = activate(user=user, question="Horario")
    visitor, follow = client(), client()
    form_url, token, receipt = anonymous_contribution(project, other, visitor, follow)
    check.assertEqual(get_user_model().objects.count(), 1)
    confirm = exceptional_changes(admin, user, project, visitor, follow, receipt)
    check.assertEqual(SourceReview.objects.count(), 2)
    connection.close()
    report = client().get(receipt).content.decode()
    check.assertIn("En revisión", report)
    check.assertIn("<h2>Enviada a evaluación científica</h2>", report)
    check.assertNotIn("Pendiente de revisión", report)
    reading_languages(follow, receipt)
    with check.assertRaises(IntegrityError):
        SourceReview.objects.update(reason="Corrección")
    with check.assertRaises(IntegrityError):
        PublicSource.objects.update(public_credit="Otro")
    second, named = named_retry(visitor, form_url, token)
    for fields in (confirm, dict(action="edit", ticket=confirm["ticket"])):
        foreign = submit(admin, "/gestion" + second, fields)
        check.assertEqual(foreign.status_code, 409)
        for hidden in ("Consulta del acta", confirm["ticket"], confirm["private_reason"]):
            check.assertNotIn(hidden, foreign.content.decode())
    for revision, (status, spanish, english) in enumerate((
        ("more_information", "Necesitamos una aclaración", "We need a clarification"),
        ("unavailable", "No se pudo consultar la fuente", "Unable to access the source"),
    )):
        change = editorial_preview(admin, second, status=status, message="Revisión de la referencia", revision=revision)
        update = dict(change, private_reason="Prueba editorial")
        check.assertEqual(submit(admin, "/gestion" + second, update).url, second)
        editorial_state(admin, second, revision + 1, spanish, english)
        if status == "more_information":
            stale = editorial_preview(admin, second, revision=1, status="unavailable", message="Sin el anexo")
            clarification = editorial_clarification(visitor, admin, second)
            check.assertEqual(submit(admin, "/gestion" + second, dict(stale, private_reason="Anterior")).status_code, 409)
    check.assertEqual(submit(visitor, second + "completar/", clarification).url, second)
    # Tras perder la sesión incluso un reenvío exacto de la aclaración requiere autoría.
    visitor.session.flush()
    check.assertEqual(submit(visitor, second + "completar/", clarification).status_code, 403)
    check.assertEqual(submit(visitor, form_url, named).url, second)
    check.assertEqual(submit(visitor, second + "completar/", clarification).status_code, 403)
    check.assertEqual(PublicSource.objects.count(), 2)
    for source in PublicSource.objects.all():
        check.assertEqual(SourceReview.objects.filter(source=source).count(), 2)
    check.assertEqual(get_user_model().objects.count(), 1)
    print("2 fuentes · 2 seguimientos editoriales por fuente · 1 cuenta administrativa")
    linked_contribution(admin, user)
    shared_tracking(admin, user)
    editorial_tracking(admin, user)
    document_links(project)
    cited_clarification(user)
    editorial_document(admin, user)
    document_usage(user)
    version_returns(user)
    document_metadata(user)
    legacy_verification(user)
    report_subscription(admin, user)
    interrupted_reception(project)
    source_metadata_retry(project)
    editorial_order(admin, user)
    projection_coherence(admin, user)


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise()
