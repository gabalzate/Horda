"""Vista 26. Gestión editorial y pruebas de seguimiento con una base de ensayo."""

from datetime import UTC, datetime
from html import unescape
import re
from time import time
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.db import IntegrityError
from django.test.html import parse_html
from django.utils.html import escape

from pruebas.asignacion_aportes_case import simultaneous
from pruebas.idioma_case import elements
from pruebas.idioma_selector import check_language_button
from pruebas.portal_case import activation_tab, check, client, submit
from servidor.portal import LANGUAGE_COOKIE_NAME


def editorial_state(admin, path, revision, spanish, english):
    for locale, label in (("es", spanish), ("en", english)):
        html = admin.get(path, HTTP_ACCEPT_LANGUAGE=locale).content.decode()
        check.assertIn(f"<h2>{label}</h2>", html)
        page = parse_html(html)
        current, = elements(page, "input", name="revision")
        check.assertEqual(dict(current.attributes)["value"], str(revision))
        details, = elements(page, "details", **{"class": "box source-exception"})
        check.assertNotIn("open", dict(details.attributes))
        form, = elements(details, "form", id="editorial")
        options = list(elements(form, "input", type="radio", name="status"))
        check.assertEqual(len(options), 4)
        check.assertFalse(any("checked" in dict(o.attributes) for o in options))
        check.assertNotIn('name="private_reason"', html)
        check.assertNotIn('name="ticket"', html)
        check.assertNotIn("admin-1", html)
        status, = elements(page, "div", **{"class": "source-status"})
        prepare, = elements(status, "a", href=path + "?aviso=1#editorial")
        check.assertIn("Preparar aviso público" if locale == "es" else "Prepare public notice", prepare)
        opened = parse_html(admin.get(path + "?aviso=1", HTTP_ACCEPT_LANGUAGE=locale).content.decode())
        details, = elements(opened, "details", **{"class": "box source-exception"})
        check.assertIn("open", dict(details.attributes))
        check.assertTrue(any(elements(details, "form", id="editorial")))


def restored_draft(response, message, *hidden, cause=None, readonly=False):
    """Solo queda el mensaje escapado. La revisión anterior no sirve de confirmación."""
    from pruebas.source_case import textarea_value

    html = response.content.decode()
    page = parse_html(html)
    check.assertIn("no-store", response.headers["Cache-Control"])
    if cause:
        check.assertEqual(response.status_code, 409)
        error, = elements(page, "p", role="alert", id="editorial-error")
        check.assertIn(cause, error)
    else:
        check.assertEqual(response.status_code, 200)
        check.assertNotIn('id="editorial-error"', html)
    for value in ('name="ticket"', 'name="private_reason"', 'id="confirm-editorial"', 'id="edit-editorial"',
                  'id="private-error"', 'class="preview-expiry"', 'data-remaining-ms=', *hidden):
        check.assertNotIn(value, html)
    clean = message.replace("\r\n", "\n").strip()
    if readonly:
        check.assertNotIn('id="editorial"', html)
        check.assertNotIn('name="context"', html)
        kept, = elements(page, "textarea", id="draft-message", readonly=None)
        check.assertNotIn("name", dict(kept.attributes))
        check.assertIn(f"\n{escape(clean)}</textarea>", html)
        return
    details, = elements(page, "details", **{"class": "box source-exception"})
    check.assertIn("open", dict(details.attributes))
    form, = elements(details, "form", id="editorial", method="post")
    check.assertTrue(any(elements(form, "input", name="action", value="preview")))
    check.assertFalse(any(elements(form, "input", type="radio", checked=None)))
    check.assertEqual(textarea_value(html, "message"), clean)
    return form


def inputs(form):
    """Campos únicos del aviso. El cliente aporta el token de su sesión."""
    values = {}
    for field in elements(form, "input"):
        attrs = dict(field.attributes)
        name = attrs["name"]
        if name != "csrfmiddlewaretoken":
            check.assertNotIn(name, values)
            values[name] = attrs["value"]
    return values


def editorial_preview(admin, path, *, status, message, revision=0, context=None, expect=(), absent=()):
    """Usar el comprobante del HTML. Previsualizar no crea ni una nota ni una revisión."""
    from servidor.administracion.models import SourceReview, SourceReviewNote

    def counts():
        return SourceReview.objects.count(), SourceReviewNote.objects.count()

    before = counts()
    fields = dict(action="preview", status=status, message=message, revision=revision)
    if context is not None:
        fields["context"] = context
    response = submit(admin, "/gestion" + path, fields)
    check.assertEqual(response.status_code, 200)
    check.assertEqual(counts(), before)
    check.assertIn("no-store", response.headers["Cache-Control"])
    html = response.content.decode()
    page = parse_html(html)
    form, = elements(page, "form", id="confirm-editorial", method="post", action="/gestion" + path)
    # El error de campo lo traduce el servidor, aun si el navegador está en otro idioma.
    check.assertIn("novalidate", dict(form.attributes))
    check.assertFalse(any(elements(form, name="message")))
    check.assertFalse(any(elements(form, name="status")))
    area, = elements(form, "textarea", name="private_reason", maxlength="2000")
    check.assertIn("required", dict(area.attributes))
    check.assertEqual(dict(area.attributes)["aria-describedby"], "private-hint")
    check.assertEqual(len(list(elements(page, id="private-hint"))), 1)
    check.assertNotIn("aria-invalid", dict(area.attributes))
    check.assertFalse(any(elements(page, id="private-error")))
    check.assertFalse(area.children)
    hidden = {dict(i.attributes)["name"]: dict(i.attributes)["value"] for i in elements(form, "input")}
    check.assertEqual(set(hidden), {"action", "ticket", "csrfmiddlewaretoken"})
    check.assertEqual(hidden["action"], "confirm")
    check.assertTrue(hidden.pop("csrfmiddlewaretoken"))
    rendered, = re.findall(r'<div class="source-preview">.*?<p class="source-message">(.*?)</p>', html, re.S)
    check.assertEqual(unescape(rendered), message.replace("\r\n", "\n").strip())
    check.assertNotIn("<script>", rendered)
    box, = elements(page, "section", **{"aria-labelledby": "preview-heading"})
    for text in expect:
        check.assertIn(text, str(box))
    for text in absent:
        check.assertNotIn(text, str(box))
    expiry, = elements(box, "time", **{"class": "preview-expiry"})
    check.assertIsNotNone(datetime.fromisoformat(dict(expiry.attributes)["datetime"]).tzinfo)
    edit, = elements(box, "form", id="edit-editorial", method="post", action="/gestion" + path)
    values = {dict(i.attributes)["name"]: dict(i.attributes)["value"] for i in elements(edit, "input")}
    check.assertTrue(values.pop("csrfmiddlewaretoken"))
    check.assertEqual(values, dict(action="edit", ticket=hidden["ticket"]))
    button, = elements(box, "button", form="edit-editorial")
    check.assertIn("Editar mensaje" if response.headers["Content-Language"] == "es" else "Edit message", button)
    return hidden


def private_reason_errors(admin, url, confirm, message):
    """Corregir únicamente el motivo, sin ampliar el plazo ni publicar."""
    from django.core import signing
    from servidor.administracion.models import SourceReview, SourceReviewNote
    from pruebas.source_case import textarea_value

    ticket = confirm["ticket"]
    deadline = signing.b62_decode(ticket.split(":")[-2]) + 900
    clean = message.replace("\r\n", "\n")
    private = confirm["private_reason"]
    counts = SourceReview.objects.count(), SourceReviewNote.objects.count()
    cases = (
        (("",), "Escribe el motivo privado", "Enter a private reason"),
        (("   ", "\n\n", " \r\n\t", "\u3000\n"), "solo espacios", "only of spaces"),
        ((message, clean, clean.replace("\n", "\r"), " " + message + "\n",
          clean.replace("\n", " "), clean.replace("\n", " \r\n\r\n\t"), clean.replace(" ", "\u00a0  ")),
         "repite el mensaje público", "repeats the public message"),
        ((private + "\0fin",), "caracteres nulos", "Null characters"),
        ((private.ljust(2001, "X"),), "Revisa la longitud", "Check the length"),
    )
    for lang in ("es", "en"):
        tab = activation_tab(admin, lang)
        for reasons, es, en in cases:
            for reason in reasons:
                with patch("django.core.signing.time.time", return_value=deadline - 1):
                    response = submit(tab, url, dict(confirm, private_reason=reason))
                check.assertEqual((response.status_code, response.headers["Content-Language"]), (400, lang))
                check.assertIn("no-store", response.headers["Cache-Control"])
                html = response.content.decode()
                check.assertNotIn(private, unescape(html))
                doc = parse_html(html)
                panel, = elements(doc, "section", **{"aria-labelledby": "preview-heading"})
                preview = f'<p class="source-message">{escape(clean)}</p>'
                check.assertIn(preview, html)
                rest = unescape(html.replace(preview, "", 1))
                check.assertNotIn(" ".join(clean.split()), " ".join(rest.split()))
                expiry, = elements(panel, "time", **{"class": "preview-expiry"})
                check.assertEqual(datetime.fromisoformat(dict(expiry.attributes)["datetime"]).timestamp(), deadline)
                form, = elements(panel, "form", id="confirm-editorial", action=url)
                check.assertEqual(dict(form.attributes)["data-remaining-ms"], "1000")
                field, = elements(form, "textarea", id="private_reason", name="private_reason", autofocus=None)
                check.assertEqual(textarea_value(html, "private_reason"), "")
                check.assertEqual(list(elements(doc, name="private_reason")), [field])
                attrs = dict(field.attributes)
                check.assertEqual(attrs["autocomplete"], "off")
                check.assertEqual(attrs["aria-invalid"], "true")
                check.assertEqual(attrs["aria-describedby"], "private-error private-hint")
                for name in attrs["aria-describedby"].split():
                    check.assertEqual(len(list(elements(doc, id=name))), 1)
                public, = elements(panel, "p", **{"class": "source-message"})
                check.assertNotIn("aria-invalid", dict(public.attributes))
                check.assertNotIn("aria-describedby", dict(public.attributes))
                alert, = elements(form, role="alert", id="private-error")
                check.assertIn(es if lang == "es" else en, alert)
                edit, = elements(panel, "form", id="edit-editorial", action=url)
                for owner in (form, edit):
                    token, = elements(owner, "input", name="ticket")
                    check.assertEqual(dict(token.attributes)["value"], ticket)
                button, = elements(panel, "button", form="edit-editorial")
                check.assertIn("Editar mensaje" if lang == "es" else "Edit message", button)
                check.assertEqual((SourceReview.objects.count(), SourceReviewNote.objects.count()), counts)
        edit = dict(action="edit", ticket=ticket)
        edited = submit(tab, url, edit)
        restored_draft(edited, message, 'id="private-error"')
        # El segundo indicado como vencimiento ya no autoriza editar ni confirmar.
        with patch("django.core.signing.time.time", return_value=deadline):
            for data in (edit, dict(edit, language=lang), dict(confirm, private_reason=""),
                         dict(confirm, private_reason=message), confirm):
                late = submit(tab, url, data)
                restored_draft(late, message, ticket, 'id="private-error"', confirm["private_reason"],
                               cause="caducó" if lang == "es" else "expired")
        check.assertEqual((SourceReview.objects.count(), SourceReviewNote.objects.count()), counts)


def foreign_correction(admin, user, reader, path, confirm, message):
    """Una corrección vigente pertenece a la cuenta y al mensaje de la vista previa."""
    from django.contrib.auth import get_user_model
    from django.db import transaction
    from servidor.administracion.models import SourceReview, SourceReviewNote
    from servidor.administracion.proyectos import require_administrator

    url = "/gestion" + path
    other_message = "La segunda administración revisa el anexo 4."
    other_reason = "Revisar la unidad del anexo privado"
    corrected = "Motivo corregido por la primera administración"
    with transaction.atomic():
        second = get_user_model().objects.create_superuser(username="administracion-b")
        other = client()
        other.force_login(second)
        other.get(path)
        foreign = editorial_preview(other, path, status="referred", message=other_message)
        hidden = (confirm["private_reason"], corrected, other_reason, confirm["ticket"], foreign["ticket"])
        unpublished = message.splitlines()[0]
        for browser, fields in ((other, dict(confirm, private_reason=corrected)),
                                (other, dict(action="edit", ticket=confirm["ticket"])),
                                (activation_tab(other, "en"), dict(action="edit", ticket=confirm["ticket"],
                                                                   language="es", reason_error="repeat")),
                                (admin, dict(foreign, private_reason=corrected))):
            refused = submit(browser, url, fields)
            check.assertEqual(refused.status_code, 409)
            for value in (*hidden, unpublished, other_message, 'name="ticket"', 'name="private_reason"'):
                check.assertNotIn(value, refused.content.decode())
        check.assertFalse(SourceReview.objects.exists())
        check.assertFalse(SourceReviewNote.objects.exists())
        with transaction.atomic():
            check.assertEqual(submit(admin, url, dict(confirm, private_reason=corrected)).url, path)
            own = SourceReview.objects.get()
            check.assertEqual((own.reviewer_id, own.reason),
                              (require_administrator(user), message.replace("\r\n", "\n")))
            check.assertEqual(SourceReviewNote.objects.get(review=own).private_reason, corrected)
            transaction.set_rollback(True)

        check.assertEqual(submit(other, url, dict(foreign, private_reason=other_reason)).url, path)
        for lang, cause in (("es", "La ficha cambió"), ("en", "The record changed")):
            for reason in (corrected, other_reason):
                conflict = submit(activation_tab(admin, lang), url, dict(confirm, private_reason=reason))
                restored_draft(conflict, message, *hidden, cause=cause)
            for browser in (reader, admin, other):
                public = browser.get(path, HTTP_ACCEPT_LANGUAGE=lang).content.decode()
                check.assertIn(other_message, public)
                for value in (*hidden, unpublished):
                    check.assertNotIn(value, public)
        review = SourceReview.objects.get()
        check.assertEqual((review.reviewer_id, review.reason), (require_administrator(second), other_message))
        check.assertEqual(SourceReviewNote.objects.get(review=review).private_reason, other_reason)
        transaction.set_rollback(True)


def competing_notices(manager, admin, path, source_id, version, internal):
    """Dos sesiones confirman avisos distintos para H22 en la misma revisión."""
    from django.contrib.auth import get_user_model
    from servidor.administracion.models import SourceReview, SourceReviewNote
    from servidor.administracion.proyectos import require_administrator

    url = "/gestion" + path
    other = client()
    second_admin = get_user_model().objects.create_superuser(username="gestion-h22")
    other.force_login(second_admin)
    target = {"es": f"P17 · Versión 1 · H22 · Versión del aporte #{version}",
              "en": f"P17 · Version 1 · H22 · Contribution version #{version}"}

    def prepare(browser, user, lang, message, reason):
        page = parse_html(browser.get(path + "?aviso=1", HTTP_ACCEPT_LANGUAGE=lang).content.decode())
        editor, = elements(page, "form", id="editorial", action=url)
        fields = inputs(editor)
        check.assertTrue(fields["context"])
        check.assertEqual(fields.pop("action"), "preview")
        check.assertEqual((fields["status"], fields["revision"]), ("notice", "0"))
        tab = activation_tab(browser, lang)
        label = "Aviso editorial" if lang == "es" else "Editorial notice"
        preview = editorial_preview(tab, path, **fields, message=message, expect=(target[lang], label),
                                    absent=("H04", "H12"))
        rejected = submit(tab, url, dict(preview, private_reason=""))
        check.assertEqual(rejected.status_code, 400)
        page = parse_html(rejected.content.decode())
        confirm, = elements(page, "form", id="confirm-editorial", action=url)
        edit, = elements(page, "form", id="edit-editorial", action=url)
        confirmation, editing = inputs(confirm), inputs(edit)
        check.assertEqual(confirmation, preview)
        check.assertEqual(editing, dict(action="edit", ticket=preview["ticket"], reason_error=editing["reason_error"]))
        check.assertNotEqual(editing["reason_error"], "empty")
        return SimpleNamespace(tab=tab, reviewer=require_administrator(user), lang=lang, message=message,
                               fields=fields, edit=editing, confirm=dict(confirmation, private_reason=reason))

    first = prepare(manager, admin, "es", "La decisión está en manos del equipo de la sala.", "Acta interna de aforo")
    second = prepare(other, second_admin, "en", "The campus will review the booking request.", "Private room schedule")
    check.assertEqual(first.fields, second.fields)
    check.assertNotEqual(first.confirm["ticket"], second.confirm["ticket"])
    hidden = tuple(value for attempt in (first, second) for value in
                   (attempt.confirm["private_reason"], attempt.confirm["ticket"], attempt.edit["reason_error"]))

    def publish(attempt):
        response = submit(attempt.tab, url, attempt.confirm)
        return response.status_code, (attempt, response)

    results = dict(simultaneous(publish, (first, second)))
    check.assertEqual(set(results), {302, 409})
    published, receipt = results[302]
    stale, refused = results[409]
    check.assertEqual(receipt.url, path)

    def conflict(response, lang):
        cause = "La ficha cambió" if lang == "es" else "The record changed"
        check.assertEqual(response.headers["Content-Language"], lang)
        draft = restored_draft(response, stale.message, *hidden, internal, cause=cause)
        destination, = elements(draft, "p", **{"class": "eyebrow"})
        check.assertEqual(destination.children, [target[lang]])
        check.assertEqual(inputs(draft), dict(stale.fields, action="preview", revision="1"))

    conflict(refused, stale.lang)
    for lang in ("es", "en"):
        retry = submit(activation_tab(published.tab, lang), url, published.confirm)
        check.assertEqual((retry.status_code, retry.url), (302, path))
        tab = activation_tab(stale.tab, lang)
        for fields in (stale.confirm, dict(stale.confirm, private_reason=""), stale.edit):
            conflict(submit(tab, url, fields), lang)
        translated = "en" if lang == "es" else "es"
        conflict(submit(tab, url, dict(stale.edit, language=translated)), translated)

    review = SourceReview.objects.get(source_id=source_id)
    check.assertEqual((review.revision, review.reviewer_id, review.status, review.reason),
                      (1, published.reviewer, "Aviso editorial", published.message))
    check.assertEqual(SourceReviewNote.objects.get(review=review).private_reason, published.confirm["private_reason"])
    return published.message, (*hidden, stale.message)


def exceptional_changes(admin, user, project, author, reader, path):
    from django.contrib.auth import get_user_model
    from django.db import transaction
    from servidor.administracion.models import Project, SourceReview, SourceReviewNote
    from servidor.administracion.estado import apply_change, is_paused, preview as project_preview

    url = "/gestion" + path
    private = "Justificación privada XYZ\n  Pendiente  del acta interna"
    message = "Consulta del acta\r\nFila <script> & 17"
    draft = dict(status="examining", message=message, revision="0")
    preview = dict(draft, action="preview")
    editorial_state(admin, path, 0, "Pendiente de revisión", "Pending review")
    stale = editorial_preview(admin, path, **dict(draft, status="referred"))
    confirm = dict(editorial_preview(admin, path, **draft), private_reason=private)
    private_reason_errors(admin, url, confirm, message)
    edit = dict(action="edit", ticket=confirm["ticket"])
    restored_draft(submit(admin, url, edit), message, confirm["ticket"], private)
    editorial_preview(admin, path, **draft)
    foreign_correction(admin, user, reader, path, confirm, message)
    for change in (dict(reason=message, status="examining", revision=0), draft, dict(preview, private_reason=private),
                   dict(preview, status=["unavailable", "examining"]), dict(preview, message=" " * 3),
                   dict(preview, revision="-1"), dict(preview, message="X" * 2001), dict(preview, status="validated"),
                   dict(confirm, private_reason="a\0b"), dict(confirm, private_reason="X" * 2001),
                   dict(confirm, message="Otro"), dict(confirm, status="referred"), dict(confirm, reason_error="empty"),
                   dict(confirm, ticket=[confirm["ticket"]] * 2), dict(confirm, revision="1"),
                   dict(action="confirm", private_reason=private), dict(confirm, language="en"),
                   dict(edit, private_reason=private), dict(edit, message="Otro"), dict(edit, ticket=[edit["ticket"]] * 2),
                   dict(edit, language="es", reason_error=private),
                   dict(edit, language="es", reason_error=["empty", "blank"]),
                   dict(edit, language="zz"), dict(action="edit")):
        browser = activation_tab(admin, "en") if "language" in change else admin
        response = submit(browser, url, change)
        check.assertEqual(response.status_code, 400)
        check.assertNotIn(private, response.content.decode())
    check.assertEqual(admin.post(url, confirm).status_code, 403)
    check.assertEqual(admin.post(url, edit).status_code, 403)
    with patch("django.core.signing.time.time", return_value=time() + 901):
        for fields in (confirm, edit):
            restored_draft(submit(admin, url, fields), message, private, confirm["ticket"], cause="caducó")
    another_session = client()
    another_session.force_login(user)
    another_session.get(path)
    for fields in (confirm, edit):
        for invalid in (submit(another_session, url, fields), submit(admin, url, dict(fields, ticket=fields["ticket"] + "x"))):
            check.assertEqual(invalid.status_code, 409)
            for value in ("Consulta del acta", private, confirm["ticket"], 'name="ticket"', 'name="private_reason"'):
                check.assertNotIn(value, invalid.content.decode())
    with transaction.atomic():
        pause = project_preview(project.pk, user=user)
        apply_change(project.pk, user=user, action="pause", reason="Ensayo de pausa",
                     expected_sequence=pause["sequence"], expected_fingerprint=pause["fingerprint"])
        check.assertNotIn('id="editorial"', admin.get(path).content.decode())
        for fields in (preview, confirm, dict(confirm, private_reason=""), edit):
            refusal = submit(admin, url, fields)
            restored_draft(refusal, message, private, confirm["ticket"], cause="ya no admite este aviso", readonly=True)
            check.assertIn("Proyecto en pausa", refusal.content.decode())
        resume = project_preview(project.pk, user=user)
        apply_change(project.pk, user=user, action="resume", reason="Fin de la pausa",
                     expected_sequence=resume["sequence"], expected_fingerprint=resume["fingerprint"])
        restored_draft(submit(admin, url, confirm), message, private, confirm["ticket"], cause="La ficha cambió")
        check.assertFalse(SourceReview.objects.exists())
        transaction.set_rollback(True)
    with transaction.atomic():
        staff = client()
        staff.force_login(get_user_model().objects.create_user(username="personal", is_staff=True))
        for browser in (staff, reader, author):
            page = browser.get(path + "?aviso=1").content.decode()
            for hidden in ('id="editorial"', "Preparar aviso público", 'name="context"'):
                check.assertNotIn(hidden, page)
            for fields in (preview, confirm, edit):
                check.assertEqual(submit(browser, url, fields).status_code, 403)
            for target, action in (("/nueva/", "activate"), (f"/gestion/p/{project.pk}/", "pause"),
                                   (f"/gestion/p/{project.pk}/", "budget")):
                check.assertEqual(submit(browser, target, dict(confirm, action=action,
                                  daily_founder_tokens=1, question="Ajena")).status_code, 403)
        check.assertFalse(is_paused(project.pk))
        check.assertEqual(Project.objects.get(pk=project.pk).settings_snapshot, project.settings_snapshot)
        check.assertEqual(Project.objects.count(), 2)
        transaction.set_rollback(True)
    with patch.object(SourceReviewNote.objects, "create", side_effect=RuntimeError("corte")):
        with check.assertRaises(RuntimeError):
            submit(admin, url, confirm)
    check.assertFalse(SourceReview.objects.exists())
    check.assertFalse(SourceReviewNote.objects.exists())
    def publish(fields):
        browser = client()
        browser.cookies.update(admin.cookies)
        return submit(browser, url, fields)

    for result in simultaneous(publish, [confirm, confirm]):
        check.assertEqual(result.url, path)
    editorial_state(admin, path, 1, "En revisión", "Under review")
    check.assertEqual(SourceReviewNote.objects.get().private_reason, private)
    check.assertEqual(SourceReview.objects.get().reason, message.replace("\r\n", "\n"))
    # La recuperación de la redirección también respeta el límite de I20.
    from django.core import signing
    deadline = signing.b62_decode(confirm["ticket"].split(":")[-2]) + 900
    with patch("django.core.signing.time.time", return_value=deadline - 1):
        check.assertEqual(submit(admin, url, confirm).url, path)
    for instant in (deadline, deadline + 1):
        with patch("django.core.signing.time.time", return_value=instant):
            restored_draft(submit(admin, url, confirm), message, private, confirm["ticket"], cause="caducó")
    check.assertEqual((SourceReview.objects.count(), SourceReviewNote.objects.count()), (1, 1))
    restored_draft(submit(admin, url, dict(stale, private_reason=private)), message,
                   private, stale["ticket"], cause="La ficha cambió")
    check.assertEqual(submit(admin, url, dict(confirm, private_reason="Cambio")).status_code, 409)
    check.assertEqual(submit(admin, url, preview).status_code, 409)
    for browser in (author, reader, admin):
        browser.cookies.pop(LANGUAGE_COOKIE_NAME, None)
        for lang in ("es", "en"):
            response = browser.get(path, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual(response.headers["Content-Language"], lang)
            report = response.content.decode()
            check.assertNotIn(private, report)
            check.assertIn("Consulta del acta\nFila &lt;script&gt; &amp; 17", report)
            check.assertNotIn(confirm["ticket"], report)
            notice, = elements(parse_html(report), "div", id="ultimo-aviso")
            for text in ("Consulta del acta", "La Horda", "Debe actuar" if lang == "es" else "Who needs to act"):
                check.assertIn(text, notice)
            check.assertEqual(("conserva la sesión" if lang == "es" else "with the same session") in report,
                              browser is author)
            check.assertEqual(("desde este enlace de lectura" if lang == "es" else "using this read-only link") in report,
                              browser is not author)
    second = editorial_preview(admin, path, revision=1, status="referred", message="Contraste independiente")
    results = simultaneous(publish, [dict(second, private_reason=reason) for reason in ("Otra opinión", "Incidencia")])
    check.assertEqual(sorted(r.status_code for r in results), [302, 409])
    check.assertEqual(submit(admin, url, confirm).url, path)
    editorial_state(admin, path, 2, "Enviada a evaluación científica", "Sent for scientific review")
    page = parse_html(reader.get(path).content.decode())
    notice, = elements(page, "div", id="ultimo-aviso")
    check.assertIn("Contraste independiente", notice)
    check.assertNotIn("Consulta del acta", notice)
    history, = elements(page, "ol")
    check.assertIn("Consulta del acta", history)
    check.assertIn("Contraste independiente", history)
    check.assertEqual(SourceReviewNote.objects.count(), 2)
    with check.assertRaises(IntegrityError):
        SourceReviewNote.objects.update(private_reason="Alterado")
    with check.assertRaises(IntegrityError):
        SourceReviewNote.objects.all().delete()
    return confirm


NOTICE_TEXT = ("El campus debe confirmar si la tarifa incluye la sala A. "
               "Por ahora, no necesitas enviar nada más.")


def superseded_previews(manager, admin, request, path, confirm, internal):
    """La nueva P17 sustituye el destino de H04 y el de un aporte espontáneo de la misma versión."""
    from pruebas.validacion_aportes_case import draft
    from servidor.administracion.models import SourceReview, SourceReviewNote
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import reopen
    from servidor.investigacion.history import record_version

    key, event = request.project_id, request.event_id
    author, reader = client(), client()
    url = f"/p/{key}/aportar/{event}/"
    fields = dict(draft(author.get(url)), citation="https://campus.example.org/sala.pdf")
    receipt = submit(author, url, fields).url
    message = "Falta el tarifario de la sala."
    free = editorial_preview(manager, receipt, status="unavailable", message=message)
    private = confirm["private_reason"]
    hidden = (private, internal, confirm["ticket"], free["ticket"])
    newer = record_version(project_id=key, question_id="P17", event_id=uuid4().hex, version=2,
                           text="¿Cuál es la tarifa del próximo curso?", author_id="Sol", origin="Ensayo",
                           reason="Cambio de periodo", rule_id="muestra", rule_version=1)
    reopen(key, user=admin, previous_event=event, event_id=newer.pk, reason="Cambio de periodo")
    before = list(timeline(key).values())
    for lang, cause in (("es", "ya no admite este aviso"), ("en", "no longer accepts this notice")):
        tab = activation_tab(manager, lang)
        for source, ticket, text, status in ((path, confirm["ticket"], NOTICE_TEXT, "notice"),
                                             (receipt, free["ticket"], message, "unavailable")):
            # Ni el error de campo ni un formulario anterior sin contexto reactivan la gestión.
            for data in (dict(action="preview", revision=0, status=status, message=text),
                         dict(action="confirm", ticket=ticket, private_reason=private + "\0"),
                         dict(action="confirm", ticket=ticket, private_reason=private),
                         dict(action="edit", ticket=ticket)):
                response = submit(tab, "/gestion" + source, data)
                check.assertEqual(response.headers["Content-Language"], lang)
                restored_draft(response, text, *hidden, cause=cause, readonly=True)
            for browser in (tab, reader):
                response = browser.get(source + "?aviso=1", HTTP_ACCEPT_LANGUAGE=lang)
                check.assertEqual(response.status_code, 200)
                html = response.content.decode()
                for value in (*hidden, text, 'id="editorial"', 'name="private_reason"'):
                    check.assertNotIn(value, html)
    check.assertFalse(SourceReview.objects.filter(source__event_id=event).exists())
    check.assertFalse(SourceReviewNote.objects.filter(review__source__event_id=event).exists())
    check.assertEqual(list(timeline(key).values()), before)


def editorial_tracking(manager, admin):
    """Vista 26. Dos lecturas de la misma tarifa aclarada, sin autorización de uso."""
    from django.core import signing
    from django.db import transaction
    from django.shortcuts import render
    from pruebas.revision_aportes_case import no_closure, receive, reserve
    from pruebas.validacion_aportes_case import CASES
    from servidor.administracion.fuentes import source_tracking
    from servidor.administracion.models import SourceReview, SourceReviewNote
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline

    excerpts = ("Oficina del campus, 2030-01-15. Vigente en 2030, limpieza incluida.",
                "Turno completo de 2,5 horas por 30 EUR. No se reserva por horas.")
    answers = dict(origin="Oficina del campus", validity="2030", issued_on="2030-01-15", amount="30",
                   currency="EUR", billing_unit="shift", duration="2", billing_rule="Turno completo", services="Limpieza")
    key, task, author, path = receive(admin, CASES[1][1], answers, " ".join(excerpts))
    records, reader, pages = timeline(key), client(), {}
    original = records.get(kind="help.response")
    seq, endpoint = task.response_sequence, "/gestion" + path
    reviews = SourceReview.objects.filter(source_id=original.data["source_id"])
    clarification = ayuda.verify(key, "H04", **reserve(key, task, "Iris"), response_sequence=seq, accepted=False,
                                 consumers=[], pending_fields=["duration"], reason="¿Cuánto dura el turno?")
    check.assertNotIn('id="editorial"', manager.get(path + "?aviso=1").content.decode())
    answer = dict(review=str(clarification.pk), answer_duration="2,5")
    check.assertEqual(submit(author, path + "completar/", answer).url, path)
    corrected = ayuda.requests(key)["H04"]["validations"][seq]
    version = corrected.evidence_sequence
    check.assertNotEqual(seq, version)
    proof = dict(response_sequence=seq, clarification_sequence=version, consumers=[], excerpts=excerpts)
    objection = ayuda.verify(key, "H04", **reserve(key, corrected, "Sol"), **proof, accepted=False, dispute=True,
                             reason="No consta que la tarifa incluya la sala A.")
    debate = manager.get(path + "?aviso=1").content.decode()
    for hidden in ('id="editorial"', "Preparar aviso público", objection.reason):
        check.assertNotIn(hidden, debate)
    second = ayuda.verify(key, "H04", **reserve(key, corrected, "Luz"), **proof, accepted=True,
                          reason="El tarifario general incluye las salas del campus.")
    check.assertEqual(second.data["stage"], "intervention")
    private, internal = "Justificación reservada del aviso", "Anexo solicitado por vía interna"
    first_text = "El campus debe confirmar el alcance de la tarifa."

    def form(response, name):
        result, = elements(parse_html(response.content.decode()), "form", id=name)
        return result

    def public_reading(language):
        page = reader.get(path, HTTP_ACCEPT_LANGUAGE=language)
        check.assertEqual(page.status_code, 200)
        # Solo varía la máscara CSRF de los formularios públicos.
        return re.sub(r'(<input [^>]*name="csrfmiddlewaretoken" value=")[^"]*', r'\1', page.content.decode())

    # Leer el formulario real, sin inventar el destino ni el comprobante.
    public_before = {lang: public_reading(lang) for lang in ("es", "en")}
    for lang in ("es", "en"):
        pages["gestion", lang] = manager.get(path, HTTP_ACCEPT_LANGUAGE=lang)
        pages["preparar", lang] = manager.get(path + "?aviso=1", HTTP_ACCEPT_LANGUAGE=lang)
    initial = inputs(form(pages["preparar", "es"], "editorial"))
    check.assertEqual((initial["action"], initial["status"]), ("preview", "notice"))
    start = int(time())
    with patch("django.core.signing.TimestampSigner.timestamp", return_value=signing.b62_encode(start)):
        preview = submit(manager, endpoint, dict(initial, message=first_text))
    old = inputs(form(preview, "edit-editorial"))

    def switch_error(rejected, edit, lang, code):
        # El selector exterior usa la edición y nunca envía el motivo ni confirma.
        tab = activation_tab(manager, lang)
        other = "es" if lang == "en" else "en"
        button, = elements(parse_html(rejected.content.decode()), "button", name="language",
                           form="edit-editorial", value=other)
        check_language_button(button, other)
        with patch("django.core.signing.time.time", return_value=start + 899):
            switched = submit(tab, endpoint, dict(edit, language=other))
        check.assertEqual((switched.status_code, switched["Content-Language"]), (400, other))
        check.assertIn("no-store", switched["Cache-Control"])
        check.assertNotIn(private, switched.content.decode())
        check.assertEqual(inputs(form(switched, "edit-editorial")), edit)
        confirmation = form(switched, "confirm-editorial")
        check.assertEqual(inputs(confirmation), dict(action="confirm", ticket=old["ticket"]))
        check.assertEqual(dict(confirmation.attributes)["data-remaining-ms"], "1000")
        reason_field, = elements(confirmation, "textarea", name="private_reason")
        check.assertFalse(reason_field.children)
        alert, = elements(confirmation, id="private-error", role="alert")
        expected = {
            ("empty", "es"): "Escribe el motivo privado antes de publicar el aviso.",
            ("empty", "en"): "Enter a private reason before publishing the notice.",
            ("blank", "es"): "El motivo privado no puede contener solo espacios o saltos de línea.",
            ("blank", "en"): "The private reason cannot consist only of spaces or line breaks.",
            ("null", "es"): "Los caracteres nulos no están permitidos.",
            ("null", "en"): "Null characters are not allowed.",
            ("length", "es"): "Revisa la longitud y envía un único valor para este campo.",
            ("length", "en"): "Check the length and submit a single value for this field.",
            ("repeat", "es"): "El motivo privado repite el mensaje público. Explica por qué intervienes.",
            ("repeat", "en"): "The private reason repeats the public message. Explain why you are intervening.",
        }
        check.assertEqual(alert.children, [expected[code, other]])
        with patch("django.core.signing.time.time", return_value=start + 900):
            expired = submit(tab, endpoint, dict(inputs(form(switched, "edit-editorial")), language=lang))
        restored_draft(expired, first_text, private, old["ticket"], 'name="reason_error"', 'id="private-error"',
                       cause="caducó" if lang == "es" else "expired")

    # La traducción usa el formulario de edición. No renueva la firma ni incluye el motivo.
    for lang in ("en", "es"):
        translated = pages["previa", lang] = submit(manager, endpoint, dict(old, language=lang))
        check.assertEqual(translated.headers["Content-Language"], lang)
        box, = elements(parse_html(translated.content.decode()), "section", **{"aria-labelledby": "preview-heading"})
        label = "Versión del aporte" if lang == "es" else "Contribution version"
        for text in ("P17", f"H04 · {label} #{version}", first_text, "15 minutos" if lang == "es" else "15 minutes"):
            check.assertIn(text, str(box))
        check.assertNotIn(f"#{seq}", str(box))
        check.assertEqual(inputs(form(translated, "edit-editorial")), old)
        deadline, = elements(box, "time")
        check.assertEqual(datetime.fromisoformat(dict(deadline.attributes)["datetime"]),
                          datetime.fromtimestamp(start + 900, UTC))
        # Cada reintento parte del último formulario devuelto por el servidor.
        rejected = translated
        for seconds, reason, code in ((600, "", "empty"), (810, " \n", "blank"), (840, first_text, "repeat"),
                                      (850, private + "\0", "null"), (860, private.ljust(2001), "length"),
                                      (899, "  ", "blank"), (899.875, private + "\0", "null")):
            with patch("django.core.signing.time.time", return_value=start + seconds):
                rejected = submit(manager, endpoint, dict(
                    inputs(form(rejected, "confirm-editorial")), private_reason=reason))
            check.assertEqual(rejected.status_code, 400)
            if reason in ("", first_text):
                pages["motivo" if reason else "vacio", lang] = rejected
            check.assertNotIn(private, rejected.content.decode())
            check.assertIn(first_text, rejected.content.decode())
            edit = inputs(form(rejected, "edit-editorial"))
            check.assertEqual(edit, dict(old, reason_error=edit["reason_error"]))
            check.assertNotEqual(edit["reason_error"], code)
            check.assertIn("no-store", rejected["Cache-Control"])
            retry = form(rejected, "confirm-editorial")
            check.assertEqual(inputs(retry), {"action": "confirm", "ticket": old["ticket"]})
            check.assertEqual(int(dict(retry.attributes)["data-remaining-ms"]), (900 - seconds) * 1000)
            field, = elements(retry, "textarea", name="private_reason")
            check.assertFalse(field.children)
            expiry, = elements(parse_html(rejected.content.decode()), "time", **{"class": "preview-expiry"})
            check.assertEqual(dict(expiry.attributes)["datetime"], dict(deadline.attributes)["datetime"])
            if seconds < 899:
                switch_error(rejected, edit, lang, code)
        with patch("django.core.signing.time.time", return_value=start + 899.875):
            edited = pages["editar", lang] = submit(manager, endpoint, edit)
        editable = restored_draft(edited, first_text, old["ticket"])
        check.assertIn(f"H04 · {label} #{version}", str(editable))
        for seconds in (900, 901):
            with patch("django.core.signing.time.time", return_value=start + seconds):
                for data in (edit, dict(inputs(retry), private_reason=first_text),
                             dict(inputs(retry), private_reason=private)):
                    late = submit(manager, endpoint, data)
                    restored_draft(late, first_text, private, old["ticket"], edit["reason_error"],
                                   cause="caducó" if lang == "es" else "expired")
        pages["caducada", lang] = late
    # Puede vencer durante la espera del bloqueo o la reconstrucción de la ficha.
    with patch("django.core.signing.time.time", return_value=start + 899) as clock:
        def delayed_read(*args, **kwargs):
            tracking = source_tracking(*args, **kwargs)
            clock.return_value = start + 901
            return tracking

        def delayed_render(*args, **kwargs):
            page = render(*args, **kwargs)
            clock.return_value = start + 900
            return page

        with patch("servidor.administracion.fuentes.source_tracking", side_effect=delayed_read):
            delayed = submit(manager, endpoint, dict(inputs(form(preview, "confirm-editorial")), private_reason=private))
        restored_draft(delayed, first_text, private, old["ticket"], cause="caducó")
        # También puede caducar al preparar la respuesta de error, edición o traducción.
        for data in (dict(inputs(form(rejected, "confirm-editorial")), private_reason=first_text),
                     dict(inputs(form(rejected, "confirm-editorial")), private_reason=""), old,
                     dict(old, language="en")):
            clock.return_value = start + 899
            with patch("servidor.administracion.vistas.source_tracking", side_effect=delayed_read):
                delayed = submit(manager, endpoint, data)
            restored_draft(delayed, first_text, old["ticket"], 'id="private-error"',
                           cause="expired" if "language" in data else "caducó")
        clock.return_value = start + 899
        with patch("servidor.administracion.vistas.render", side_effect=delayed_render):
            delayed = submit(manager, endpoint, dict(inputs(form(rejected, "confirm-editorial")), private_reason=""))
        restored_draft(delayed, first_text, old["ticket"], 'id="private-error"', cause="expired")
    manager.cookies.pop(LANGUAGE_COOKIE_NAME, None)
    check.assertFalse(reviews.exists())
    for lang, page in public_before.items():
        check.assertEqual(public_reading(lang), page)
    # Una gestión concurrente deja obsoletos tanto el formulario como la vista previa.
    case = ayuda.requests(key)["H04"]
    request = case["request"]
    ayuda.manage(key, "H04", user=admin, expected=request.sequence, request_uid=str(request.pk),
                 revision=case["revision"], action="intervene", reason=internal,
                 response_sequence=seq, evidence_sequence=version)
    before, availability = list(records.values()), ayuda.availability(key)
    for stale in (dict(initial, message=first_text), dict(initial, message=first_text, language="es"), old,
                  dict(inputs(form(rejected, "confirm-editorial")), private_reason=first_text),
                  dict(inputs(form(rejected, "confirm-editorial")), private_reason=""),
                  dict(inputs(form(preview, "confirm-editorial")), private_reason=private)):
        updated = restored_draft(submit(manager, endpoint, stale), first_text, private, internal, old["ticket"],
                                 cause="La ficha cambió")
    fresh = dict(inputs(updated), message=NOTICE_TEXT)
    check.assertNotEqual(initial["context"], fresh["context"])
    for lang in ("en", "es"):
        switched = submit(manager, endpoint, dict(fresh, language=lang))
        check.assertEqual(switched.headers["Content-Language"], lang)
        restored_draft(switched, NOTICE_TEXT, private, internal, old["ticket"])
    confirm_page = submit(manager, endpoint, fresh)
    rejected = submit(manager, endpoint, dict(inputs(form(confirm_page, "confirm-editorial")), private_reason=""))
    check.assertEqual(rejected.status_code, 400)
    confirm = dict(inputs(form(rejected, "confirm-editorial")), private_reason=private)
    check.assertNotEqual(old["ticket"], confirm["ticket"])
    # El error anterior no describe esta vista previa, aunque ambas sean de la misma cuenta.
    for code in ("repeat", edit["reason_error"]):
        refusal = submit(manager, endpoint, dict(action="edit", ticket=confirm["ticket"],
                                                 reason_error=code, language="en"))
        check.assertEqual(refusal.status_code, 400)
        for hidden in (private, confirm["ticket"], 'id="private-error"', 'id="confirm-editorial"'):
            check.assertNotIn(hidden, refusal.content.decode())
    with transaction.atomic():
        superseded_previews(manager, admin, request, path, confirm, internal)
        transaction.set_rollback(True)
    check.assertFalse(reviews.exists())
    for browser in (author, reader):
        check.assertNotIn("Preparar aviso público", browser.get(path + "?aviso=1").content.decode())
        check.assertEqual(submit(browser, endpoint, confirm).status_code, 403)
    for _ in range(2):
        check.assertEqual(submit(manager, endpoint, confirm).url, path)
    note = SourceReviewNote.objects.get(review=reviews.get())
    check.assertEqual((note.private_reason, note.review.reason), (private, NOTICE_TEXT))
    check.assertEqual(list(records.values()), before)
    check.assertEqual(ayuda.availability(key), availability)
    check.assertIsNone(ayuda.requests(key)["H04"]["accepted"])
    check.assertFalse(availability["P23"]["ready"] or availability["P31"]["ready"])
    no_closure(key)
    manager.cookies.pop(LANGUAGE_COOKIE_NAME, None)
    for lang in ("es", "en"):
        for name, browser in (("autor", author), ("lectura", reader), ("aviso", manager)):
            response = pages[name, lang] = browser.get(path, HTTP_ACCEPT_LANGUAGE=lang)
            html = response.content.decode()
            for hidden in (internal, private, first_text, confirm["ticket"], "operador-", 'id="clarification"',
                           'id="preview-expired"', 'id="private-error"', 'name="private_reason"'):
                check.assertNotIn(hidden, html)
            page = parse_html(html)
            state, = elements(page, "section", id="estado")
            history, = elements(page, "section", id="historial")
            check.assertEqual(str(state).count(NOTICE_TEXT), 1)
            check.assertEqual(str(history).count(NOTICE_TEXT), 1)
            check.assertIn(objection.reason, history)
            check.assertIn(second.reason, history)
            check.assertIn("Hay una objeción pendiente" if lang == "es" else "An objection remains unresolved", str(state))
            check.assertNotIn("En espera de verificación" if lang == "es" else "Awaiting verification", str(state))
            check.assertNotIn("Aclaración pendiente de revisión" if lang == "es" else "Clarification awaiting review",
                              str(state))
    print(f"P17 · H04 · Aporte #{seq} · Aclaración #{version} · Objeción abierta · Un aviso público")
    return path, pages
