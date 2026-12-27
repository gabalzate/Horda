"""T011. Campos, validación y reintentos del formulario de aportes."""
from html import unescape
import re
from uuid import uuid4

from django.db import transaction
from django.test.html import parse_html
from django.utils.html import escape

from pruebas.idioma_case import check_page, elements
from pruebas.portal_case import check, client, submit


INVITATION = {"es": "Colabora en la investigación aportando información",
              "en": "Help with the research by sharing information"}


def textarea_value(html, name):
    # parse_html compacta espacios. HTML quita el primer salto de un textarea.
    raw, = re.findall(fr'<textarea [^>]*name="{name}"[^>]*>(.*?)</textarea>', html, re.S)
    return unescape(raw.replace("\r\n", "\n").replace("\r", "\n")).removeprefix("\n")


def check_passage(html, passage):
    """Comparar el bloque completo, incluidos sangría, líneas vacías y caracteres escapados."""
    check.assertEqual(html.count(f'<div class="source-message">{escape(passage)}</div>'), 1)


def draft(response, locale):
    """Recuperar del HTML los valores que reenviaría el visitante."""
    check.assertEqual(response.headers["Content-Language"], locale)
    check.assertIn("no-store", response.headers["Cache-Control"])
    html = response.content.decode()
    page = parse_html(html)
    check_page(page, locale, INVITATION[locale])
    switch, = elements(page, "button", name="language", type="submit")
    attrs = dict(switch.attributes)
    check.assertIn("formnovalidate", attrs)
    check.assertEqual(attrs["value"], "en" if locale == "es" else "es")
    check.assertEqual(attrs["form"], "contribution")
    form, = elements(page, "form", id=attrs["form"], method="post")
    check.assertNotIn("action", dict(form.attributes))
    credit, report = elements(form, "fieldset")
    legend, = elements(credit, "legend")
    check.assertEqual(legend.children, ["Reconocimiento público" if locale == "es" else "Public recognition"])
    check.assertFalse(any(elements(credit, "input", name="report_email")))
    check.assertTrue(any(elements(report, "input", name="report_email", inputmode="email")))
    check.assertTrue(any(elements(report, "input", name="monthly_report", type="checkbox")))
    for expression in (("Enlace al documento", "Explicación o contexto", "(opcional)", "la ficha 7 indica")
                       if locale == "es" else ("Document link", "Explanation or context", "(optional)", "record 7 states")):
        check.assertIn(expression, form)
    label, = elements(form, "label", **{"for": "citation"})
    required, = elements(label, "span")
    check.assertEqual(required.children, ["Obligatorio" if locale == "es" else "Required"])
    check.assertIn("sin solicitar permisos" if locale == "es" else "without requesting access", str(form))
    check.assertTrue(any(elements(form, "textarea", name="citation", inputmode="url")))
    button, = elements(form, "button", type="submit")
    check.assertEqual(button.children, ["Publicar mi aporte" if locale == "es" else "Publish my contribution"])
    check.assertEqual(dict(button.attributes)["aria-describedby"].split(), ["publication-note", "submit-hint"])
    after, = elements(form, "p", id="submit-hint")
    check.assertIn("enlace de seguimiento" if locale == "es" else "tracking link", after)
    check.assertIn("después de publicarlo" if locale == "es" else "after publication", after)
    notice, = elements(form, "p", id="publication-note")
    for mode, spanish, english in (("anonymous", "de forma anónima", "published anonymously"),
                                   ("named", "junto a tu nombre o alias", "with your name or alias")):
        message, = elements(notice, "span", **{"class": "publish-" + mode})
        check.assertIn(spanish if locale == "es" else english, message)
        check.assertIn("el enlace al documento" if locale == "es" else "the document link", message)
    check.assertEqual(len(list(elements(form, "input", name="credit_mode", checked=None))), 1)
    values = {}
    for field in elements(form, "input"):
        data = dict(field.attributes)
        if data.get("type") not in ("radio", "checkbox") or "checked" in data:
            values[data["name"]] = data["value"]
    for name, limit, spanish, english in (
        ("citation", "2000", "Incluye el enlace completo", "Enter the full link"),
        ("passage", "4000", "Por ejemplo, la ficha 7 indica", "For example, record 7 states"),
    ):
        area, = elements(form, "textarea", name=name, maxlength=limit)
        attrs = dict(area.attributes)
        check.assertEqual("required" in attrs, name == "citation")
        hint_id = name + "-hint"
        hint, = elements(form, "p", id=hint_id)
        check.assertIn(spanish if locale == "es" else english, hint)
        expected = ["contribution-error", hint_id] if attrs.get("aria-invalid") == "true" else [hint_id]
        check.assertEqual(attrs["aria-describedby"].split(), expected)
        values[name] = textarea_value(html, name)
    check.assertTrue(values.pop("csrfmiddlewaretoken"))
    if "monthly_report" not in values:
        check.assertEqual(values.pop("report_email"), "")
    return values


def invalid_entries(visitor, url, fields, locale):
    errors = {
        "document_title": ("Usa una sola línea", "Use a single line"),
        "issuer": ("Usa una sola línea", "Use a single line"),
        "contribution_id": ("Identificador de envío no válido.", "Invalid submission ID."),
        "citation": ("Escribe el enlace al documento", "Enter a document link"),
        "passage": ("Revisa la explicación o el contexto", "Check the explanation or context"),
        "credit_mode": ("Elige si quieres aparecer", "Choose whether to stay anonymous"),
        "public_credit": ("Indica el nombre o alias", "Enter the name or alias"),
    }
    for name, value in (
        ("contribution_id", ""), ("contribution_id", "mal"),
        ("contribution_id", "00000000-0000-1000-8000-000000000001"),
        ("citation", "Anexo 17, página 3"), ("citation", "ftp://sala.example/acta"),
        ("citation", "https://nombre@sala.example/acta"),
        ("citation", " "), ("citation", "X" * 2001), ("citation", "a\0b"),
        ("citation", "https://sala.example/acta?a=1&b=2#fila".ljust(2001, "x")),
        ("passage", "X" * 4001), ("passage", "a\0b"), ("credit_mode", "other"),
        ("public_credit", " "), ("public_credit", "X" * 81), ("public_credit", "a\0b"),
        ("credit_mode", ["anonymous", "named"]), ("credit_mode", ["named", "anonymous"]),
        ("public_credit", ["Uno", "Dos"]), ("citation", ["A", "B"]), ("passage", ["A", "B"]),
        ("document_title", "T" * 241), ("document_title", ["Uno", "Dos"]), ("issuer", "A\nB"),
        ("issuer", ["Uno", "Dos"]),
        ("contribution_id", [str(uuid4()), fields["contribution_id"]]),
    ):
        data = dict(fields)
        if name == "public_credit":
            data["credit_mode"] = "named"
        data[name] = value
        response = submit(visitor, url, data)
        check.assertEqual(response.status_code, 400)
        page = parse_html(response.content.decode())
        alert, = elements(page, role="alert", id="contribution-error")
        spanish, english = errors[name]
        check.assertIn(english if locale == "en" else spanish, str(alert))
        if name == "contribution_id":
            check.assertTrue(any(elements(alert, "a", href=url)))
        else:
            control, = elements(page, **{"aria-invalid": "true"})
            if name == "credit_mode":
                check.assertEqual(control.name, "fieldset")
            else:
                check.assertEqual(dict(control.attributes)["name"], name)
            check.assertIn("contribution-error", dict(control.attributes)["aria-describedby"].split())
            check.assertEqual(draft(response, locale)["contribution_id"], fields["contribution_id"])
        if name != "public_credit":
            check.assertNotIn(fields["public_credit"], response.content.decode())


def named_retry(visitor, form_url, token):
    """Corregir una referencia sin perder el alias elegido. El pasaje es opcional."""
    from servidor.administracion.models import PublicSource

    original = draft(visitor.get(form_url), "es")
    check.assertNotEqual(original["contribution_id"], token)
    data = dict(original, citation="Acta de la sala", credit_mode="named", public_credit="Luna")
    error = submit(visitor, form_url, data)
    check.assertEqual(error.status_code, 400)
    again = draft(error, "es")
    check.assertEqual(again, dict(data, retry="1"))
    changed = submit(visitor, form_url, dict(again, language="en"))
    check.assertEqual(changed.status_code, 200)
    retry = draft(changed, "en")
    check.assertEqual(retry, again)
    check.assertIn("Enter a document link", changed.content.decode())
    invalid = submit(visitor, form_url, retry)
    check.assertEqual(invalid.status_code, 400)
    check.assertIn("Enter a document link", invalid.content.decode())
    check.assertEqual(PublicSource.objects.count(), 1)
    reference = "https://sala.example/anexo?a=1&b=2#p17".ljust(2000, "x")
    corrected = dict(draft(invalid, "en"), citation=reference)
    fixed = submit(visitor, form_url, dict(corrected, language="es"))
    check.assertNotIn('role="alert"', fixed.content.decode())
    check.assertEqual(PublicSource.objects.count(), 1)
    check.assertEqual(draft(fixed, "es"), dict(data, citation=corrected["citation"]))
    named = submit(visitor, form_url, draft(fixed, "es"))
    check.assertEqual(submit(visitor, form_url, corrected).url, named.url)
    source = PublicSource.objects.get(pk=corrected["contribution_id"])
    check.assertEqual(source.citation, reference)
    # Una fila de ensayo sin normalizar conserva sus espacios incluso al recuperar el recibo.
    with transaction.atomic():
        legacy = PublicSource.objects.create(contribution_id=uuid4(), event=source.event,
                                             citation="  " + reference + "\r\n", public_credit=" Luna ")
        attempt = dict(corrected, contribution_id=str(legacy.pk))
        check.assertEqual(submit(visitor, form_url, attempt).url, f"/fuentes/{legacy.pk}/")
        check.assertEqual(submit(visitor, form_url, dict(attempt, public_credit="Lu na")).status_code, 400)
        legacy.refresh_from_db()
        check.assertEqual((legacy.citation, legacy.public_credit), ("  " + reference + "\r\n", " Luna "))
        transaction.set_rollback(True)
    # Intentar cambiar el crédito tras publicar no modifica el original ni lo copia al error.
    conflict = submit(visitor, form_url, dict(corrected, credit_mode="anonymous"))
    check.assertEqual(conflict.status_code, 400)
    check.assertNotIn("Luna", conflict.content.decode())
    check.assertEqual(draft(conflict, "es"), dict(corrected, credit_mode="anonymous", public_credit=""))
    detail = parse_html(visitor.get(named.url).content.decode())
    check.assertIn("Luna", detail)
    check.assertNotIn("Pasaje y contexto", detail)
    document, = elements(detail, "a", href=corrected["citation"])
    check.assertIn("Abrir documento", str(document))
    check.assertIn("noreferrer", dict(document.attributes)["rel"])
    check.assertIn("Copiar enlace de seguimiento", str(detail))
    return named.url, corrected


def source_metadata_retry(project):
    """Reenviar los metadatos y el pasaje sin reescribir el original."""
    from servidor.administracion.fuentes import SourceInputError, _check_retry
    from servidor.administracion.models import PublicSource
    from servidor.investigacion.acciones import timeline

    visitor = client()
    entry = f"/p/{project.pk}/aportar/{project.root_id}/"
    citation = "https://sala.example/acta-metadatos.pdf"
    passage = "\n  Fila 1\n\n  Fila 2  \n"
    data = dict(public_credit="", document_title="Acta de la sala", issuer="Secretaría",
                citation=citation, passage=passage)
    fields = dict(draft(visitor.get(entry), "es"), **data)
    wire = dict(fields, citation="  " + citation + "\r\n", passage=passage.replace("\n", "\r\n"))
    receipt = submit(visitor, entry, wire)
    check.assertEqual(receipt.status_code, 302)
    source = PublicSource.objects.get(pk=fields["contribution_id"])
    before = list(timeline(project.pk).values())
    _check_retry(source, project.root_id, data)
    check.assertEqual(submit(visitor, entry, fields).url, receipt.url)
    for change in ({"document_title": "Otro título"}, {"issuer": "Otra secretaría"}):
        with check.assertRaisesRegex(SourceInputError, "otro contenido"):
            _check_retry(source, project.root_id, dict(data, **change))
        check.assertEqual(submit(visitor, entry, dict(fields, **change)).status_code, 400)
    source.refresh_from_db()
    check.assertEqual({name: getattr(source, name) for name in data}, data)
    check.assertEqual(list(timeline(project.pk).values()), before)
    html = visitor.get(receipt.url).content.decode()
    check.assertIn(data["document_title"], html)
    check.assertIn(data["issuer"], html)
    check_passage(html, passage)
