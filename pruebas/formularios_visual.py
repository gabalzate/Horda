"""Comprueba la solicitud, los dos formularios y los recibos en Firefox con y sin JavaScript.

Ejecutar con .venv/bin/python -B -m pruebas.formularios_visual
Usa una base temporal y ejemplos ficticios. El navegador solo abre
documentos locales sin permisos de envío, conexión o descargas.
"""

from html import escape
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from zlib import crc32
from tempfile import TemporaryDirectory
from types import SimpleNamespace


from django.test.html import parse_html
from pruebas.salas import sample
from pruebas.idioma_case import check_resources, elements
from pruebas.portal_case import check, client, setup, submit
from pruebas.validacion_aportes_case import draft

CSS_JS = (
    "default-src 'none'; frame-src 'self' about:; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "form-action 'none'; connect-src 'none'; base-uri 'none'; object-src 'none'"
)
POLICY = f'<meta http-equiv="Content-Security-Policy" content="{CSS_JS}">'
MARK = "LA_HORDA_FORMULARIOS "
WIDTHS = (320, 390, 768, 1366)
URL = "https://campus.example.org/registro.pdf?test=1&v=2#p17"


def public_page(response, language, *, form=False):
    check.assertEqual(response.headers["Content-Language"], language)
    page = response.content.decode()
    parsed = parse_html(page)
    check_resources(parsed)
    if form:
        check.assertIn("no-store", response.headers["Cache-Control"])
        check.assertEqual(len(list(elements(parsed, "form", id="contribution"))), 1)
    page = re.sub(r'(<input [^>]*name="csrfmiddlewaretoken" value=")[^"]*', r'\1', page)
    # También las copias con atributos en la cabecera necesitan la política local.
    page, inserted = re.subn(r"""<head(?:\s(?:[^"'>]|"[^"]*"|'[^']*')*)?>""",
                             lambda match: match[0] + POLICY, page, count=1, flags=re.I)
    check.assertEqual(inserted, 1, "Falta la cabecera de la copia local")
    return page


def public_form(response, language):
    return public_page(response, language, form=True)


def samples():
    """Producir formularios desde Django y comprobar también POST sin JS."""
    from servidor.administracion.estado import apply_change, preview
    from servidor.administracion.models import PublicSource
    from servidor.investigacion.acciones import timeline

    user = SimpleNamespace(pk=1, is_authenticated=True, is_active=True, is_superuser=True)
    project = sample(user, waiting=True)
    records = timeline(project.pk)
    call = records.get(kind="help.request")
    base = f"/p/{project.pk}/"
    urls = {"06": f"{base}aportar/{project.root_id}/", "10": f"{base}ayuda/H04/{call.event_id}/"}

    def check_omitted(response):
        html = response.content.decode()
        for omitted in ("Brisa", "2,5", "Se cobra el turno completo."):
            check.assertNotIn(omitted, html)

    def save(browser, url, values, credit, language):
        before = PublicSource.objects.count()
        created = submit(browser, url, values)
        check.assertEqual(created.status_code, 302)
        check.assertEqual(created.url, f'/fuentes/{values["contribution_id"]}/')
        check.assertEqual(submit(browser, url, values).url, created.url)
        record = PublicSource.objects.get(pk=values["contribution_id"])
        check.assertEqual(PublicSource.objects.count(), before + 1)
        check.assertEqual((record.public_credit, record.citation, record.passage), (credit, URL, "Ficha 7"))
        receipt = browser.get(created.url)
        reader = client().get(created.url, HTTP_ACCEPT_LANGUAGE=language)
        for page in (receipt, reader):
            check.assertEqual(page.status_code, 200)
            check.assertIn("no-store", page.headers["Cache-Control"])
            html = page.content.decode()
            check.assertNotIn("informe.privado@example.org", html)
            check.assertEqual("informe/retirar/" in html, page is receipt and "monthly_report" in values)
            check.assertIn(credit or ("Aporte anónimo" if language == "es" else "Anonymous contribution"), html)
            if not credit:
                check_omitted(page)
            check.assertNotIn('id="editorial"', html)
            check.assertNotIn('id="clarification"', html)
        check.assertIn("la-horda:aporte-inactivo", receipt.content.decode())
        check.assertNotIn("la-horda:aporte-inactivo", reader.content.decode())
        if url == urls["10"]:
            response = records.get(kind="help.response", data__source_id=str(record.pk))
            expected = {name.removeprefix("answer_"): value for name, value in values.items()
                        if name.startswith("answer_") and value}
            check.assertEqual(response.data["answers"], expected)
            check.assertEqual(response.event_id, call.event_id)
        return public_page(receipt, language)

    for language, other in (("es", "en"), ("en", "es")):
        browser = client()
        browser.defaults["HTTP_ACCEPT_LANGUAGE"] = language
        for view, params in (("09", {}), ("09-corte", {"corte": call.sequence})):
            page = browser.get(base, {"pregunta": "P17", **params})
            check.assertEqual(page.status_code, 200)
            yield view, language, public_page(page, language)
        for view, url in urls.items():
            before = PublicSource.objects.count()
            page = browser.get(url)
            check.assertEqual(page.status_code, 200)
            yield view, language, public_form(page, language)
            data = dict(draft(page), citation=URL, passage="Ficha 7", credit_mode="named", public_credit="Brisa")
            if view == "10":
                data.update(answer_origin="Sede", answer_issued_on="2030-01-17", answer_validity="2030",
                            answer_currency="EUR", answer_services="Sala", answer_amount="36,40",
                            answer_billing_unit="shift", answer_duration="2,5",
                            answer_billing_rule="Se cobra el turno completo.")
                incomplete = dict(data, answer_duration="", answer_billing_rule="",
                                  credit_mode="anonymous", public_credit="")
                invalid = submit(browser, url, incomplete)
                check.assertEqual(invalid.status_code, 400)
                check.assertEqual(draft(invalid), dict(incomplete, retry="1"))
                yield "10-turno", language, public_form(invalid, language)

            invalid_email = dict(data, monthly_report="1", report_email="sin-arroba")
            if view == "10":
                invalid_email["answer_amount"] = "-1"
            email_error = submit(browser, url, invalid_email)
            check.assertEqual(email_error.status_code, 400)
            check.assertEqual(draft(email_error), dict(invalid_email, retry="1"))
            yield view + "-correo", language, public_form(email_error, language)

            # Cambiar a Anónimo resuelve la falta de alias, incluso con otro error pendiente.
            missing = dict(data, public_credit="")
            if view == "10":
                missing["answer_amount"] = "-1"
            invalid = submit(browser, url, missing)
            check.assertEqual(invalid.status_code, 400)
            check.assertEqual(draft(invalid), dict(missing, retry="1"))
            yield view + "-alias", language, public_form(invalid, language)
            retry = dict(draft(invalid), language=language, credit_mode="anonymous", public_credit="Brisa")
            anonymous_page = submit(browser, url, retry)
            check.assertEqual(anonymous_page.status_code, 200)
            check.assertNotIn("Brisa", anonymous_page.content.decode())
            check.assertNotIn('href="#public_credit"', anonymous_page.content.decode())
            check.assertEqual('role="alert"' in anonymous_page.content.decode(), view == "10")

            bad = dict(data, citation="Anexo 17")
            rejected = submit(browser, url, bad)
            check.assertEqual(rejected.status_code, 400)
            check.assertEqual(draft(rejected), dict(bad, retry="1"))
            if view == "06":
                yield "06-enlace", language, public_form(rejected, language)
                anonymous = dict(draft(rejected), credit_mode="anonymous")
                del anonymous["public_credit"]
                hidden = submit(browser, url, dict(anonymous, language=other))
                check.assertEqual((hidden.status_code, draft(hidden)), (200, dict(anonymous, public_credit="")))
                check.assertNotIn("Brisa", hidden.content.decode())
                yield "06-anonimo", other, public_form(hidden, other)
            translated = submit(browser, url, dict(draft(rejected), language=other))
            check.assertEqual(translated.status_code, 200)
            check.assertEqual(draft(translated), draft(rejected))
            check.assertIn('aria-invalid="true"', public_form(translated, other))
            corrected = submit(browser, url, dict(draft(translated), language=language, citation=URL))
            check.assertNotIn('role="alert"', public_form(corrected, language))
            check.assertEqual(draft(corrected), data)
            check.assertEqual(PublicSource.objects.count(), before)
            named = save(browser, url, draft(corrected), "Brisa", language)

            if view == "10":
                yield "11-nombre", language, named
                new_id = draft(browser.get(url))["contribution_id"]
                hour = dict(data, contribution_id=new_id, answer_billing_unit="hour", answer_amount="18.75",
                            credit_mode="anonymous")
                last = records.last()
                rejected = submit(browser, url, hour)
                check.assertEqual(rejected.status_code, 400)
                check.assertEqual(draft(rejected), dict(hour, retry="1", public_credit=""))
                check.assertNotIn("Brisa", rejected.content.decode())
                translated = submit(browser, url, dict(draft(rejected), language=other))
                check.assertEqual((translated.status_code, draft(translated)), (200, draft(rejected)))
                check.assertNotIn("Brisa", translated.content.decode())
                for name in ("duration", "billing_rule"):
                    check.assertIn(f'id="error_{name}"', translated.content.decode())
                    check.assertIn(f'href="#answer_{name}"', translated.content.decode())
                yield "10-hora", other, public_form(translated, other)

                # Con JS la hora viaja sin los dos campos del turno ni el alias anónimo.
                active = draft(translated)
                for name in ("answer_duration", "answer_billing_rule", "public_credit"):
                    del active[name]
                negative = dict(active, answer_amount="-1")
                back = submit(browser, url, dict(negative, language=language))
                check.assertEqual(back.status_code, 200)
                check.assertEqual(draft(back), dict(negative, answer_duration="", answer_billing_rule="",
                                                    public_credit=""))
                check_omitted(back)
                yield "10-importe", language, public_form(back, language)
                for attempt in (negative, dict(negative, public_credit="Brisa")):
                    invalid = submit(browser, url, attempt)
                    check.assertEqual(invalid.status_code, 400)
                    check.assertEqual(draft(invalid), draft(back))
                    check_omitted(invalid)
                check.assertEqual(records.last(), last)
                check.assertFalse(PublicSource.objects.filter(pk=new_id).exists())
                subscribed = dict(active, monthly_report="1", report_email="informe.privado@example.org")
                yield "11-anonimo", language, save(browser, url, subscribed, "", language)
                receipt = f"/fuentes/{new_id}/"
                withdrawn = submit(browser, receipt + "informe/retirar/", {"withdraw": "1"})
                check.assertEqual((withdrawn.status_code, withdrawn.url), (302, receipt + "#informe"))
                after = browser.get(receipt)
                check.assertNotIn("informe/retirar/", after.content.decode())
                check.assertNotIn(subscribed["report_email"], after.content.decode())
                check.assertNotIn('id="informe"', client().get(receipt).content.decode())
                yield "11-retirado", language, public_page(after, language)
                # Sin JS, vaciar esos dos campos recupera el mismo comprobante.
                empty = dict(draft(translated), answer_duration="", answer_billing_rule="")
                check.assertEqual(submit(browser, url, empty).url, f"/fuentes/{new_id}/")

    # Una visita directa a la rama o al formulario puede empezar durante la pausa.
    plan = preview(project.pk, user=user, action="pause")
    apply_change(project.pk, user=user, action="pause", reason="Pausa de ensayo",
                 expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])
    for language in ("es", "en"):
        browser = client()
        browser.defaults["HTTP_ACCEPT_LANGUAGE"] = language
        yield "09-pausa", language, public_page(browser.get(base, {"pregunta": "P23"}), language)
        page = browser.get(urls["10"])
        yield "10-pausa", language, public_form(page, language)
        data = dict(draft(page), citation=URL, passage="Ficha 7", answer_origin="Sede",
                    answer_issued_on="2030-01-17", answer_validity="2030", answer_currency="EUR",
                    answer_services="Sala", answer_billing_unit="hour", answer_amount="18.75")
        yield "11-pausa", language, save(browser, urls["10"], data, "", language)


def build(pages, destination):
    js = Path(__file__).with_suffix(".js").read_text(encoding="utf-8")
    check.assertNotIn("</script", js.lower())
    source = Path(__file__).resolve().parents[1] / "servidor/administracion/templates/portal/aportar.js"
    contribution = source.read_text(encoding="utf-8")
    check.assertNotIn("</script", contribution.lower())
    output = ["<!doctype html><meta charset=utf-8>", POLICY, "<script>", js,
              "\nfunction initializeForm() {\n", contribution, "\n}\n", """
function report(id, result) {
  window.dump("LA_HORDA_FORMULARIOS " + JSON.stringify({id, ...result}) + "\\n")
}
addEventListener("message", event => {
  const node = [...document.querySelectorAll("iframe[data-js]")].find(f => f.contentWindow === event.source)
  if (node && event.data?.probe) report(node.id, event.data.probe)
})
addEventListener("load", () => {
  for (const node of document.querySelectorAll("iframe:not([data-js])"))
    report(node.id, exercise(node.contentDocument, node.contentWindow, JSON.parse(node.dataset.test)))
  for (const lang of ["es", "en"])
    report("borrador/" + lang, exerciseDraft(lang, initializeForm))
})
</script>"""]
    tests = {f"borrador/{lang}": dict(js=True) for lang in ("es", "en")}
    for view, language, html in pages:
        for width in WIDTHS:
            for enabled in (False, True):
                test = dict(view=view, lang=language, width=width, js=enabled)
                uid = f'{view}/{language}/{width}/' + ("JS" if enabled else "sin-JS")
                spec = json.dumps(test, separators=(",", ":"))
                tests[uid] = test
                if enabled:
                    # El marco ejecuta el JS real de la respuesta, separado del documento de prueba.
                    script = "\n<script>\n" + js + (
                        "\naddEventListener('load', () => parent.postMessage({probe: "
                        "exercise(document, window, " + spec + ")}, '*'))\n</script>\n")
                    content = html.replace("</body>", script + "</body>", 1)
                    flags = 'sandbox="allow-scripts" data-js'
                else:
                    # Ningún script del marco puede ejecutarse. El padre solo examina el DOM.
                    content = html
                    flags = 'sandbox="allow-same-origin"'
                output.append(f'<iframe {flags} id="{uid}" width="{width}" height="844" '
                              f'data-test="{escape(spec)}" srcdoc="{escape(content)}"></iframe>')
    destination.write_text("\n".join(output), encoding="utf-8")
    return tests


def _complete_png(path):
    """Detectar cortes de escritura incluso cuando Firefox ya creó control.png."""
    if not path.is_file():
        return False
    data = path.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"):
        return False
    pos, pixels = 8, False
    while pos + 12 <= len(data):
        length = int.from_bytes(data[pos:pos + 4], "big")
        kind = data[pos + 4:pos + 8]
        end = pos + 8 + length
        if end + 4 > len(data) or crc32(data[pos + 4:end]) != int.from_bytes(data[end:end + 4], "big"):
            return False
        pos = end + 4
        if kind == b"IEND":
            return pixels and length == 0 and pos == len(data)
        if kind == b"IDAT" and length:
            pixels = True
    return False


def firefox(root, page, tests):
    profile = root / "firefox"
    profile.mkdir()
    prefs = {
        "browser.dom.window.dump.enabled": True, "browser.startup.page": 0,
        "network.captive-portal-service.enabled": False, "network.connectivity-service.enabled": False,
        "network.prefetch-next": False, "network.dns.disablePrefetch": True,
        "datareporting.policy.dataSubmissionEnabled": False, "app.update.enabled": False,
    }
    (profile / "user.js").write_text("".join(
        f'user_pref("{key}", {json.dumps(value)});\n' for key, value in prefs.items()), encoding="utf-8")
    screenshot = root / "control.png"
    env = dict(os.environ, TMPDIR=str(root), MOZ_CRASHREPORTER_DISABLE="1", MOZ_CRASHREPORTER_NO_REPORT="1",
               GSETTINGS_BACKEND="memory", XDG_CACHE_HOME=str(root / "cache"), HOME=str(root))
    command = ["timeout", "--kill-after=2s", "20s", "firefox", "--headless", "--no-remote",
               "--profile", str(profile), "--window-size", "1440,900", "--screenshot", str(screenshot), page.as_uri()]
    process = subprocess.run(command, capture_output=True, text=True, errors="replace", env=env)
    results = {}
    for line in process.stdout.splitlines():
        if not line.startswith(MARK):
            continue
        row = json.loads(line.removeprefix(MARK))
        check.assertIn(row["id"], tests)
        check.assertNotIn(row["id"], results)
        results[row["id"]] = row
    if not results:
        raise RuntimeError(f"Firefox terminó con código {process.returncode} sin resultados.\n" +
                           (process.stdout + process.stderr)[-650:])
    errors = [f'{uid} · {results.get(uid, {}).get("error", "falta respuesta del navegador")}'
              for uid in tests if uid not in results or results[uid].get("error")]
    if errors:
        raise AssertionError("\n".join(errors))
    summary = []
    invalid = []
    for mode, status in ((True, "JS"), (False, "sin JS")):
        cases = [row for uid, row in results.items() if tests[uid]["js"] is mode]
        if any(type(row.get("count")) is not int or row["count"] < 0 for row in cases):
            invalid.append(f"Firefox {status} · recuento inválido")
        else:
            summary.append(f"Firefox {status} · {len(cases)} escenarios · "
                           f"{sum(row['count'] for row in cases)} comprobaciones")
    if not _complete_png(screenshot):
        raise AssertionError("\n".join(["Firefox no llegó a completar la captura local", *summary, *invalid]))
    if invalid:
        raise AssertionError("\n".join(invalid))
    if process.returncode == 124:
        print("Firefox completó las comprobaciones y la captura. Se agotó la espera para cerrar el proceso.")
    elif process.returncode:
        raise RuntimeError(f"Firefox terminó con código {process.returncode}")
    print("\n".join(summary))


if __name__ == "__main__":
    for command in ("firefox", "timeout"):
        if not shutil.which(command):
            raise SystemExit(f"No se encuentra el ejecutable {command}.")
    with TemporaryDirectory(prefix="la-horda-formularios-") as scratch:
        root = Path(scratch)
        setup(root)
        path = root / "control.html"
        tests = build(samples(), path)
        check.assertEqual(len(tests), 19 * 2 * len(WIDTHS) * 2 + 2)
        print("Django · 06, 09, 10 y 11 · ES y EN · borrador, idioma, enlace, anonimato, unidad, importe, pausa y reintentos",
              flush=True)
        firefox(root, path, tests)
        print("OK · 320, 390, 768 y 1366 px · ES y EN")
