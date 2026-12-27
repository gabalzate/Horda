"""T039–T045. Dictamen, genealogía y descargas al corregir el turno de B."""
from copy import deepcopy
from dataclasses import replace
import json
from io import BytesIO
from pathlib import Path
import re
import subprocess
import sys
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.test.html import parse_html

from kit.nucleo.paquetes import digest, encode
from pruebas.correccion_case import correction, exercise as reopen, publish
from pruebas.descarga_case import (
    check_historical_files, check_literal_marker, check_package, check_stored_pdf, issue_as_v2, saved_pdf,
)
from pruebas.idioma_case import elements
from pruebas.paginacion_case import href, one
from pruebas.portal_case import administrator, check, client, setup
from pruebas.replica_case import join, reviewer, sample_packet
from pruebas.test_independencia import facts


def check_reuse(project, base, revised, read, tracking_link, target):
    """Seguir R18 en los cortes inmediatamente anterior y posterior a la edición 1.1."""
    from pruebas.publicacion_case import check_usage
    from servidor.agentes.canales import public_tracking
    from servidor.conocimiento.contribuciones import edition_credits, impact
    from servidor.conocimiento.descargas import revised_document
    from servidor.investigacion.acciones import timeline

    key = project.pk
    credit = base["article"]["credits"][1]
    receipt = public_tracking(key, credit["tracking"])
    cut = timeline(key, event_id=project.root_id).get(kind="trial.revision").sequence
    first = impact(project, receipt, until=base["cited"])
    opening = impact(project, receipt, until=base["updated"])
    signed = impact(project, receipt, until=revised["verdict"])
    reopened = impact(project, receipt, until=cut - 1)
    latest = impact(project, receipt, until=cut)
    check.assertEqual((reopened["updated"], latest["updated"]), (base["updated"], cut))
    # La secuencia del dictamen de V5 precede a la publicación de la 1.1.
    from servidor.conocimiento.valoracion import quality
    number = credit["number"]
    expected = dict(credit, quality=quality(key, [number], until=base["cited"])[number])
    check.assertEqual(expected["tracking"], receipt["tracking_id"])
    check.assertEqual(expected["role"], "objection")
    check.assertEqual(str(expected["quality"][0]["score"]), "4.7")
    # La 1.1 cita por número y reconstruye el enlace. Si viene explícito debe coincidir.
    compact = next(item for item in revised["credits"] if item["number"] == number)
    check.assertNotIn("tracking", compact)
    for item in (compact, dict(compact, tracking=credit["tracking"])):
        check.assertEqual(edition_credits(project, dict(revised, credits=[item]), cited=cut), [expected])
    wrong_link = dict(compact, tracking=base["article"]["credits"][0]["tracking"])
    check.assertEqual(edition_credits(project, dict(revised, credits=[wrong_link]), cited=cut), [])
    check.assertEqual([s["standing"]["current"] for s in (first, opening, signed, reopened, latest)], [1, 0, 1, 1, 1])
    check.assertEqual([q["status"] for q in opening["standing"]["questions"]], ["open", "provisional"])
    check.assertEqual([q["status"] for q in signed["standing"]["questions"]], ["later", "provisional"])
    check.assertEqual([q["status"] for q in latest["standing"]["questions"]], ["confirmed", "provisional"])
    check.assertIsNone(signed["latest"])
    for stage, count, versions in ((first, 1, ["1.0"]), (reopened, 0, ["1.0"]), (latest, 1, ["1.0", "1.1"])):
        check.assertEqual(stage["questions"], ["P30", "P31"])
        check.assertEqual(stage["corrected"], ["P30"])
        check.assertEqual((stage["confirmed"], stage["published_count"]), (1, count))
        check.assertEqual([item["version"] for item in stage["editions"]], versions)
        check.assertEqual(stage["selected"], [expected])
    check.assertIsNone(reopened["revised"])
    check.assertTrue(reopened["later"])  # El mensaje de Ariel es anterior a 1.1.
    check.assertFalse(latest["later"])
    check.assertEqual([item["edition"] for item in latest["editions"]], [base["edition"], revised["edition"]])
    cited, again = latest["citations"]
    check.assertEqual((cited["edition"], cited["cut"]), (base["edition"], base["cited"]))
    check.assertEqual((again["edition"], again["cut"]), (revised["edition"], cut))
    check.assertEqual(cited["credits"], again["credits"])
    grade, = cited["credits"][credit["number"]]
    check.assertEqual(grade["reason"], first["selected"][0]["quality"][0]["reason"])
    check.assertEqual(reopened["citations"], [cited])
    # El mismo número con otro seguimiento no acredita la cita en la 1.1.
    wrong = [dict(item, tracking=base["article"]["credits"][0]["tracking"])
             if item["number"] == credit["number"] else item for item in revised["credits"]]
    with patch("servidor.conocimiento.publicacion.revision", return_value=dict(revised, credits=wrong)):
        mismatch = impact(project, receipt, until=cut)
        check.assertEqual(mismatch["citations"], [cited])
        check.assertEqual(mismatch["selected"], first["selected"])
    for lang in ("es", "en"):
        page = read(tracking_link, lang).decode()
        check_usage(page, lang, base, revised=revised)
        check.assertEqual(page.count("4,7 sobre 5" if lang == "es" else "4.7 out of 5"), 1)
        check.assertNotIn("Hay intervenciones posteriores" if lang == "es" else "newer contributions", page)
        for private in ("Nota privada de categoría", "session_id", "manifest_sha256", "H501", "L403"):
            check.assertNotIn(private, page)
    # Dos rutas hacia la misma pregunta no multiplican el alcance ni la nota.
    document = revised_document(project, revised)
    repeated = dict(document, claims=list(reversed(document["claims"])) * 2)
    with patch("servidor.conocimiento.descargas.revised_document", return_value=repeated):
        check.assertEqual(impact(project, receipt, until=cut), latest)
        check_usage(read(tracking_link).decode(), "es", base, revised=revised)
    # Simular una revisión que conserva E124 pero no acredita esta objeción.
    others = [item for item in revised["credits"] if item["number"] != credit["number"]]
    with patch("servidor.conocimiento.publicacion.revision", return_value=dict(revised, credits=others)):
        omitted = impact(project, receipt, until=cut)
        check.assertEqual(omitted["editions"], reopened["editions"])
        check.assertEqual(omitted["selected"], first["selected"])
        check.assertEqual(omitted["published_count"], 0)
        check.assertIsNone(omitted["standing"])
        page = read(tracking_link).decode()
        check.assertNotIn(target + "#resultado-", page)
        check.assertIn("La última edición no acredita el uso de esta corrección.", page)
        check.assertIn("Uso histórico", page)
        check.assertNotIn("Uso vigente", page)
        check.assertIn(f'/ediciones/{base["edition"]}/#evidencia-E124', page)
        check.assertEqual(page.count("4,7 sobre 5"), 1)


def check_reassessment(grade, edition, tracking, read, editions):
    """Después de publicar 1.1, reevaluar R18 desde esa edición sin cambiar ninguna cita."""
    from pruebas.publicacion_case import cited_markup
    from pruebas.valoracion_case import GRADES, check_breakdown, sample_review
    from servidor.conocimiento.valoracion import record

    args = grade.project_id, grade.event_id
    number = grade.data["number"]
    costs = sample_review(*args, edition, number, reviewer="Olmo")
    documents = sample_review(*args, edition, number, skill="document_review")
    with transaction.atomic():
        pending = record(*args, **dict(costs, previous=grade.sequence, grades=dict(GRADES, utility=None),
                                       reason="Falta comprobar el efecto en la comparación."))
        other = record(*args, **dict(documents, grades=dict(rigor=5, evidence=4, utility=5),
                                     inapplicable={"reproducibility": "La revisión solo examina el texto."},
                                     reason="Se contrastó el pasaje citado."))
        # La única nota completa posterior es documental. La de costes sigue pendiente.
        for lang in ("es", "en"):
            impact = one(parse_html(read(tracking, lang).decode()), id="impacto")
            prior = one(impact, "details", id=f"evaluacion-{grade.sequence}")
            one(prior, "a", href=f"#evaluacion-{pending}")
            check.assertIn("4,70" if lang == "es" else "4.70", prior)
            check.assertNotIn("grade-change", str(one(impact, id=f"evaluacion-{other}")))
            check.assertFalse(any(elements(impact, "p", **{"class": "net-change"})))
            check.assertFalse(any(elements(impact, "small", **{"class": "contribution"})))

        updated = dict(costs, previous=pending, grades=dict(GRADES, utility=4),
                       reason="Se verificó la utilidad para un turno.")
        current = record(*args, **updated)
        check.assertEqual(record(*args, **updated), current)
        for lang in ("es", "en"):
            impact = one(parse_html(read(tracking, lang).decode()), id="impacto")
            check_breakdown(impact, grade.sequence, pending, current, other, lang)
            for path, snapshots, _ in editions:
                page = read(path, lang).decode()
                check.assertEqual(cited_markup(page).encode(), snapshots[lang])
                link = one(parse_html(page), "a", href=f"{tracking}#evaluacion-{grade.sequence}")
                check.assertIn("4,7 sobre 5" if lang == "es" else "4.7 out of 5", link)
                for later in (pending, other, current):
                    check.assertNotIn(f"{tracking}#evaluacion-{later}", page)
        for path, _, files in editions:
            for fmt, original in files.items():
                check.assertEqual(read(path + f"descarga/{fmt}/"), original, (path, fmt))
        transaction.set_rollback(True)


def check_revised_page(screen, lang, base, revised, target, signed, publication, *, changed):
    """Separar el historial citable de la vigencia y los importes de las dos ediciones."""
    from django.utils.timezone import localtime
    from pruebas.publicacion_case import check_cost_table
    from servidor.conocimiento.descargas import TYPES

    es = lang == "es"
    home = f'/p/{base["project"].pk}/'
    previous = home + f'ediciones/{base["edition"]}/'
    one(screen, "a", href=home + "borrador/")
    cited = one(screen, "article", id="sintesis")
    comparison = one(screen, id="comparacion")
    check.assertNotIn("240 EUR", cited)
    check.assertNotIn("[P]", cited)
    table, headers, _ = check_cost_table(comparison, [base["original"], revised["values"]], es, previous=True)
    check.assertIn("1.1", headers[2])
    check.assertIn("E125", headers[2])
    check.assertEqual(dict(table.attributes)["aria-describedby"], "cambio-oferta")
    one(comparison, "a", href=previous + "#comparacion")
    change = one(comparison, id="cambio-oferta")
    check.assertIn("B → A", change)
    check.assertIn("Antes, B costaba 80 EUR menos. Ahora, A costaría 20 EUR menos." if es else
                   "Previously, B cost 80 EUR less. Now, A would cost 20 EUR less.", change)
    check.assertIn("E125 cambia el precio de B. Se conserva el cobro por turno de E124." if es else
                   "E125 changes B’s price. The per-shift billing rule in E124 still applies.", change)

    history = one(screen, id="historial")
    r18 = one(history, "a", href=home + f'?pregunta=P30&corte={base["cited"]}#publicacion-{base["article"]["objection"]}')
    check.assertIn("unidad de cobro" if es else "billing unit", r18)
    check.assertIn("R18", r18)
    after = one(screen, "aside", id="tras-publicarse")
    check.assertFalse(any(elements(cited, "aside")))
    check.assertIn("Tras publicarse" if es else "After publication", after)
    if changed:
        status = "P30 requiere otro dictamen." if es else "P30 needs a new verdict."
    else:
        status = "P30 conserva el dictamen para un turno." if es else "The verdict for P30 still applies to one shift."
    check.assertEqual(one(after, id="tras-P30").children, [status])
    check.assertIn("P31 sigue pendiente de revisión." if es else "P31 is still awaiting review.", one(after, id="tras-P31"))
    milestone_links = one(screen, **{"class": "edition-links inline milestones"})
    for code, record, title in (
        ("P30", signed, "Dictamen de P30" if es else "P30 verdict"),
        ("P31", publication, "Publicación de la edición 1.1" if es else "Publication of edition 1.1"),
    ):
        ident = f"movimiento-{record.sequence}"
        link = one(milestone_links, "a", href="#" + ident)
        check.assertEqual(link.children, [f"{title} · #{record.sequence}"])
        row = one(history, id=ident)
        check.assertEqual(one(row, "h3").children, link.children)
        check.assertEqual(dict(one(row, "time").attributes)["datetime"], localtime(record.occurred_at).isoformat())
        one(row, "a", href="#criterio-" + code)
        result = one(cited, id="resultado-" + code)
        notice = one(screen, "aside", id="aviso-" + code)
        check.assertEqual(dict(notice.attributes)["aria-label"], code)
        antecedent = one(notice, "a", href="#historial")
        check.assertIn("Objeción al precio" if es else "Objection to the price", antecedent)
        check.assertIn("Reapertura" if es else "Reopened", antecedent)
        check.assertEqual(any(elements(notice, "a", href="#tras-publicarse")), changed)
        if changed:
            anchor = one(notice, "a", href="#tras-publicarse")
            if code == "P30":
                check.assertIn("P30 perdió la confirmación tras publicarse." if es else
                               "P30 lost its confirmed status after publication.", anchor)
            else:
                check.assertIn(status, anchor)
                check.assertIn("P31 sigue pendiente de revisión." if es else "P31 is still awaiting review.", anchor)
        one(result, id="criterio-" + code)
        one(result, "a", href="#tras-" + code)
        one(after, "a", href="#resultado-" + code)
        decision = one(result, id="dictamen-" + code)
        if code == "P31":
            # La fecha citada es la de publicación. P31 carece de dictamen.
            check.assertIn("Sin dictamen independiente" if es else "No independent verdict", decision)
            check.assertIn(title, decision)
            check.assertFalse(any(elements(decision, "a", href="#" + ident)))
            check.assertIn(f'P31 v{revised["versions"]["P31"]}', row)
        one(decision, "time", datetime=localtime(record.occurred_at).date().isoformat())
        sources = one(result, **{"class": "edition-links inline result-sources"})
        check.assertTrue(all(href(a).startswith("#evidencia-") for a in elements(sources, "a")))
        permanent = one(result, **{"class": "edition-links inline result-permalinks"})
        check.assertEqual(href(one(permanent, "a")), target + "#resultado-" + code)
    p30 = one(cited, id="resultado-P30")
    check.assertIn("B cobra 340 EUR por el turno completo. Si usas dos horas, cada hora te cuesta 170 EUR. "
                   "Si usas cuatro, cada hora te cuesta 85 EUR." if es else
                   "B charges 340 EUR for the full shift. If you use two hours, each hour costs you 170 EUR. "
                   "If you use four, each hour costs you 85 EUR.", p30)
    check.assertIn("un solo turno" if es else "a single shift", one(p30, id="dictamen-P30"))
    check.assertIn("340 / 2 = 170 EUR/h · 340 / 4 = 85 EUR/h", p30)
    p31 = one(cited, id="resultado-P31")
    check.assertIn("Resultado provisional" if es else "Provisional result", p31)
    check.assertIn("Sin dictamen independiente" if es else "No independent verdict", p31)
    check.assertIn("4 × 80 = 320 EUR", p31)
    check.assertIn("1 × 340 EUR", p31)

    downloads = one(screen, id="descargas")
    check.assertEqual(one(downloads, "h2").children, [
        "Descargar la edición 1.1 en español" if es else "Download edition 1.1 in Spanish"])
    check.assertNotIn("/descarga/", str(one(screen, id="revisiones")))
    for fmt, mime in TYPES.items():
        link = one(downloads, "a", href=target + f"descarga/{fmt}/", hreflang="es", type=mime)
        if fmt == "zip":
            check.assertEqual(dict(link.attributes)["aria-describedby"], "contenido-zip")
    note = one(downloads, id="contenido-zip")
    check.assertIn("Cuatro formatos de la síntesis e inventario con cinco extractos." if es else
                   "Four summary formats and an inventory with five excerpts.", note)
    check.assertIn("Los dos CSV de la edición 1.0 corresponden al precio anterior." if es else
                   "The two CSV files from edition 1.0 use the previous price.", note)
    archive = one(note, "a", href=previous + "descarga/zip/", hreflang="es", type=TYPES["zip"])
    check.assertEqual(archive.children, [
        "Paquete histórico de la edición 1.0 · ZIP" if es else "Historical package for edition 1.0 · ZIP"])
    marker = one(note, "p", id="marca-provisional")
    check.assertEqual(marker.children, ["En los archivos de la edición 1.0, «[P]» significa «Resultado provisional»."
                                       if es else "In the edition 1.0 files, “[P]” means “Provisional result”."])
    label, = one(one(screen, id="resultado-P31"), "p", **{"class": "tag trial"}).children
    check.assertIn(label, marker.children[0])
    check.assertEqual(screen.count("[P]"), 1)
    check.assertEqual(len([a for a in elements(screen, "a") if "/descarga/" in href(a)]), 6)


def check_download_legend(path, previous=None):
    """Entrada directa sin scripts. El fragmento lo resuelve el navegador."""
    from servidor.conocimiento.descargas import TYPES

    expected = {path + f"descarga/{fmt}/": mime for fmt, mime in TYPES.items()}
    historical = [previous + "descarga/zip/"] if previous else []
    if previous:
        expected[historical[0]] = TYPES["zip"]
    for lang in ("es", "en"):
        response = client().get(path + "#descargas", HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual((response.status_code, response["Content-Language"]), (200, lang))
        check.assertIn("no-store", response["Cache-Control"])
        page = parse_html(response.content.decode())
        section = one(page, id="descargas")
        note = one(section, id="contenido-zip")
        button = one(section, "a", href=path + "descarga/zip/")
        check.assertEqual(dict(button.attributes)["aria-describedby"], "contenido-zip")
        check.assertEqual([href(a) for a in elements(note, "a") if "/descarga/" in href(a)], historical)
        check.assertEqual([href(a) for a in elements(section, "a")
                           if "marca-provisional" in dict(a.attributes).get("aria-describedby", "").split()],
                          historical)
        check.assertEqual(len(list(elements(page, id="marca-provisional"))), len(historical))
        if previous:
            one(page, "a", href="#descargas")
            marker = one(note, "p", id="marca-provisional")
            check.assertIn("[P]", marker)
            check.assertIn("Resultado provisional" if lang == "es" else "Provisional result", marker)
        else:
            check.assertNotIn("[P]", note)
        for foreign in ('id="evidencia-', "/seguimiento/", "/hallazgos/", 'id="revisiones"', 'id="documentos"'):
            check.assertNotIn(foreign, str(note))
        for block in ("documentos", "revisiones"):
            check.assertFalse(any(elements(one(page, id=block), id="descargas")))
        links = [a for a in elements(section, "a") if "/descarga/" in href(a)]
        check.assertCountEqual([href(a) for a in links], expected.keys())
        for link in links:
            attrs = dict(link.attributes)
            check.assertEqual((attrs["hreflang"], attrs["type"]), ("es", expected[href(link)]))


def check_printed_support(doc, files):
    """Comparar en orden los respaldos de P30 y P31 en los tres formatos de lectura."""
    from pruebas.informe_unicode import pdf_text

    lines = []
    for claim in doc["claims"]:
        for item in claim["support"]:
            lines.append(f"Respaldo · {item['code']} versión {item['version']} · solo extracto"
                         f" · campo {item['field']} · unidad {item['unit']}"
                         f" · periodo {item['period']} · corte #{item['cut']}")
    for fmt in ("md", "tex", "pdf"):
        binary = pdf_text(files[fmt]) if fmt == "pdf" else files[fmt]
        text = "".join(binary.decode().split()).replace("\\", "")
        check.assertEqual(text.count("Respaldo·"), len(lines), fmt)
        for label in (doc["dissent"], doc["limit"], "Luna · Vega"):
            check.assertIn("".join(label.split()), text, fmt)
        for line in lines:
            _, found, text = text.partition("".join(line.split()))
            check.assertTrue(found, (fmt, line))


def check_quoted_marker(project, fixed):
    """Comprobar la 1.1 con una cita en P31 y un nombre que coinciden con el código."""
    from servidor.conocimiento.descargas import revised_document

    content = deepcopy(fixed)
    content.pop("edition")
    for credit in content["credits"]:
        if credit["role"] == "objection":
            credit["name"] = "[P]"
        elif credit["role"] == "observation":
            credit["name"] = "Mar"
    criterion = "[P] Cita textual del criterio de P31"
    content["comparison_criteria"] = [criterion]
    quoted = revised_document(project, dict(content, edition=digest(encode(content))))
    check.assertEqual([c["label"] for c in quoted["credits"]], ["Atlas", "[P] · Vega", "Mar · Ariel"])
    check_literal_marker(quoted, [criterion, "[P] · Vega"])


def check_inventory(screen, lang, document):
    names = {"E123": ("Tarifa por hora de A", "A’s hourly rate"),
             "E124": ("Cobro por turno completo de B", "B’s full-shift billing rule"),
             "E125": ("Precio revisado del turno de B", "B’s revised price per shift"),
             "TAB": ("Tabla de tarifas de A y B", "Rate table for A and B"),
             "OUT": ("Coste efectivo de B por hora utilizada", "Effective cost of B per hour used")}
    check.assertCountEqual([i["code"] for i in document["inventory"]], names)
    for item in document["inventory"]:
        code = item["code"]
        row = one(screen, id="evidencia-" + code)
        label = names[code][0 if lang == "es" else 1]
        check.assertIn(label, row)
        check.assertEqual(one(row, "span", lang="es").children, [item["excerpt"]])
        check.assertIn(f'{code} v{item["version"]}', row)
        one(row, "a", href=document["url"] + "#evidencia-" + code)
        for link in elements(screen, "a", href="#evidencia-" + code):
            check.assertIn(label, link)
        if code == "E124":
            sources = one(row, **{"class": "edition-links evidence-sources inline"})
            check.assertEqual(len(list(elements(sources, "a"))), 1)
            check.assertEqual("Full shift" in row, lang == "en")


def check_history(project, base, url, signed_fields, downloads, hashes):
    """Volver a leer lo firmado y los cinco documentos de la 1.0 desde la web."""
    from servidor.conocimiento import descargas
    from servidor.conocimiento.publicacion import published
    from servidor.investigacion.acciones import timeline

    current = published(project, edition=base["edition"])
    for context in (current, base):
        check.assertEqual({k: context[k] for k in signed_fields}, signed_fields)
    check.assertFalse(timeline(project.pk).filter(kind="trial.revision_pdf", data__edition=base["edition"]).exists())
    web = client()
    files = {}
    for fmt, mime in descargas.TYPES.items():
        response = web.get(url + f"descarga/{fmt}/", HTTP_ACCEPT_LANGUAGE="en")
        check.assertEqual((response.status_code, response["Content-Type"], response["Content-Language"]),
                          (200, mime, "es"))
        files[fmt] = response.content
        check.assertEqual(digest(files[fmt]), hashes[fmt], fmt)
        check.assertEqual(files[fmt], downloads[fmt], fmt)
    index = check_historical_files(files, url)
    check.assertEqual(index["inventory"], descargas._public(current)["inventory"])


def check_historical_package(base, target, url, revised_zip):
    """La autorización de un CSV antiguo solo afecta al enlace y al inventario de 1.0."""
    from pruebas.publicacion_case import edition_pages
    from servidor.conocimiento import descargas, publicacion

    web = client()
    published = publicacion.published
    files = base["files"]
    package = url + "descarga/zip/"

    # La presentación de los créditos puede faltar sin alterar los permisos firmados.
    with patch("servidor.conocimiento.contribuciones.edition_credits", return_value=[]):
        for _, _, screen in edition_pages(target):
            check.assertFalse(any(elements(screen, id="revisiones")))
            one(one(screen, id="descargas"), "a", href=target + "descarga/zip/")
            check.assertEqual(web.get(target + "descarga/zip/").content, revised_zip)

    # Un ZIP anterior con CSV también puede usar la presentación nueva.
    # En ese caso se conserva el enlace, sin atribuirle el código de lectura antiguo.
    if not files.get("pdf"):
        modern = dict(base, article=dict(base["article"], presentation=2))

        def modern_base(project, *, edition, until=None):
            if edition == base["edition"]:
                return modern
            return published(project, edition=edition, until=until)

        with patch.object(publicacion, "published", modern_base):
            for _, _, screen in edition_pages(target):
                note = one(screen, id="contenido-zip")
                link = one(note, "a", href=package)
                check.assertNotIn("aria-describedby", dict(link.attributes))
                check.assertNotIn("[P]", one(screen, id="descargas"))
            check.assertEqual(web.get(package).content, descargas.download(modern, "zip"))

    def restrict(project, *, edition, until=None):
        if edition == base["edition"]:
            return dict(base, files=limited)
        return published(project, edition=edition, until=until)

    grants = files["accepted"]
    for permissions in ({"TAB": grants["TAB"]}, {"OUT": grants["OUT"]}, {}, None):
        limited = dict(files, accepted=permissions) if permissions is not None else None
        if limited and limited.get("pdf"):
            # Al cambiar los CSV, el PDF guardado pertenece a otro inventario.
            with patch.object(publicacion, "published", restrict):
                check.assertEqual(web.get(package).status_code, 404)
            limited = dict(limited, pdf=None)
        with patch.object(publicacion, "published", restrict):
            for lang, _, screen in edition_pages(target):
                note = one(screen, id="contenido-zip")
                check.assertEqual(any(elements(note, "a", href=package)), bool(permissions))
                check.assertEqual(any(elements(note, id="marca-provisional")), bool(permissions))
                check.assertEqual("[P]" in screen, bool(permissions))
                check.assertNotIn("dos CSV" if lang == "es" else "two CSV", note)
                check.assertEqual("CSV" in note, bool(permissions))
                if permissions:
                    check.assertIn("El CSV de la edición 1.0 corresponde al precio anterior." if lang == "es" else
                                   "The CSV file from edition 1.0 uses the previous price.", note)
            response = web.get(package, {"edition": "1.1"})
            if limited:
                check.assertEqual(response.status_code, 200)
                variant = dict(base, files=limited)
                snapshots = {fmt: descargas.download(variant, fmt) for fmt in descargas.TYPES}
                check.assertEqual(response.content, snapshots["zip"])
                expected = {code: descargas._FILES[code][1] for code in permissions}
                check_package(snapshots, url, "1.0", expected)
                for code in grants.keys() - permissions.keys():
                    check.assertNotIn(descargas._FILES[code][1].encode(), snapshots["md"])
            else:
                check.assertEqual(response.status_code, 404)
            check.assertEqual(web.get(target + "descarga/zip/").content, revised_zip)


def check_original_permissions(project, fixed, base, downloads):
    """Una autorización histórica no habilita otro código ni la edición revisada."""
    from servidor.conocimiento import descargas

    signed = base["files"]["accepted"]
    for invalid in (set(signed.values()), list(signed.values()), tuple(signed.values()), None):
        with check.assertRaisesRegex(ValueError, "Lista de permisos"):
            descargas.select_files({}, {}, approved=invalid)
    for code, (version, path, data) in descargas._FILES.items():
        other, = signed.keys() - {code}
        for value in (signed[other], descargas.approval(base["edition"], code, version, data + b"\n"),
                      descargas.approval(base["edition"], code, version + "0", data)):
            files = dict(base["files"], accepted={code: value}, pdf=None)
            for fmt in descargas.TYPES:
                with check.assertRaisesRegex(ValueError, "autorización"):
                    descargas.download(dict(base, files=files), fmt)
        for change in (dict(file=path, sha256=digest(data)), dict(file=path), dict(sha256=digest(data))):
            document = descargas.revised_document(project, fixed)
            next(item for item in document["inventory"] if item["code"] == code).update(change)
            with patch.object(descargas, "revised_document", return_value=document):
                for fmt in descargas.TYPES:
                    with check.assertRaisesRegex(ValueError, "archivo|extracto", msg=(code, fmt)):
                        descargas.revised_download(project, fixed, fmt)
    for fmt, blob in downloads.items():
        check.assertEqual(descargas.download(base, fmt), blob)


def check_public_links(lang, previous, latest, downloads, files):
    """Recorrer las dos páginas finales y el borrador, incluidos los enlaces a la investigación."""
    from pruebas.recorrido_case import Journey, destination

    walk = Journey(lang)
    documents = {f"{path}descarga/{ext}/": data for path, package in ((previous, downloads), (latest, files))
                 for ext, data in package.items()}
    seen = set()
    links = fragments = 0
    for path in (previous, latest, previous.split("ediciones/")[0] + "borrador/"):
        page = walk.read(path)
        walk.pages[path] = page
        for link in elements(page, "a"):
            target = destination(path, href(link))
            check.assertIsNotNone(target, href(link))
            url, anchor = target
            links += 1
            if url in documents:
                check.assertFalse(anchor)
                response = walk.browser.get(url)
                check.assertEqual((response.status_code, response["Content-Language"]), (200, "es"))
                check.assertEqual(response.content, documents[url])
                seen.add(url)
            else:
                walk.follow(path, link, anchor)
                fragments += bool(anchor)
    check.assertEqual(seen, set(documents))
    print(f"{lang} · {links} enlaces · {fragments} fragmentos · {len(seen)} archivos")


def check_direct_reading(path, lang, frozen, status, *, revised):
    """Dos entradas sin sesión ni referente. El fragmento lo resuelve el navegador."""
    from pruebas.publicacion_case import cited_markup

    for code in ("P30", "P31"):
        response = client().get(path + "#resultado-" + code, HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(response.status_code, 200)
        check.assertIn("no-store", response["Cache-Control"])
        html = response.content.decode()
        check.assertEqual(cited_markup(html).encode(), frozen)
        page = parse_html(html)
        result = one(page, id="resultado-" + code)
        notice = one(page, "aside", id="aviso-" + code)
        check.assertEqual(dict(notice.attributes)["aria-label"], code)
        check.assertIn(code, one(result, "h2"))
        if revised:
            one(notice, "a", href="#tras-publicarse")
            check.assertIn(status, one(page, id="tras-P30"))
        else:
            check.assertIn(status, notice)
        for private in ("Nota privada", "H501", "operator", '"assessment"', "&quot;assessment&quot;",
                        "session_id", "manifest_sha256", "independence.declaration"):
            check.assertNotIn(private, html)


def check_publication_inputs(project, event, review, cite, finding, base):
    """Variantes desechables que no alteran las secuencias de los hitos del ensayo."""
    from servidor.conocimiento import publicacion
    from servidor.integridad import correccion, dictamen
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import append, timeline

    key = project.pk
    rows = timeline(key, event_id=event)
    with transaction.atomic():
        ayuda.request_help(key, event, request_id="H502", actor_id="Vega", category="datos",
                           attempts="Consulta", need="Contrastar fecha", action="Revisar", responsible="Equipo")
        with check.assertRaisesRegex(ValueError, "Las pruebas han cambiado"):
            dictamen.verdict(key, event, **review)
        check.assertFalse(rows.filter(kind="closure.verdict", data__proposal=review["proposal"]).exists())
        check.assertIsNone(dictamen.state(key, event)["verdict_sequence"])
        transaction.set_rollback(True)

    with transaction.atomic():
        # Un crédito discordante en una copia no puede llegar al artículo ni a los archivos.
        copied = append(project, event, kind=finding.kind, actor_id=finding.actor_id, reason="Copia de ensayo",
                        data=dict(finding.data, author=dict(finding.data["author"], credit_name="Nombre ajeno")))
        signed = dictamen.verdict(key, event, **review)
        check.assertEqual(dictamen.verdict(key, event, **review), signed)
        with check.assertRaisesRegex(ValueError, "original se conserva"):
            dictamen.verdict(key, event, **dict(review, outcome="controversy", reason="Otra decisión"))
        for invalid in (str(signed), f"#{signed}", True):
            with check.assertRaisesRegex(ValueError, "secuencia exacta"):
                publicacion.revised_edition(key, verdict=invalid, **cite)
        check.assertEqual(list(rows.filter(kind="closure.verdict", data__proposal=review["proposal"])
                               .values_list("sequence", flat=True)), [signed])
        with check.assertRaisesRegex(ValueError, "crédito del hallazgo"):
            publicacion.revised_edition(key, verdict=signed, finding_id=copied.pk, **cite)
        # Incluso si ambas copias del importe coinciden, hay que comprobar el cálculo.
        original = correccion.read(key, event, edition=base["edition"])
        for field, value in (("a", 310), ("four_hours", 60), ("two_hours", 120), ("unit", "EUR por hora")):
            values = dict(base["change"], **{field: value})
            case = dict(original, notice=dict(original["notice"], values=values))
            with patch.object(correccion, "read", return_value=case), \
                    patch.object(publicacion, "published", return_value=dict(base, change=values)), \
                    check.assertRaisesRegex(ValueError, "paquete corregido"):
                publicacion.revised_edition(key, verdict=signed, **cite)
        check.assertFalse(timeline(key).filter(kind="trial.revision").exists())
        transaction.set_rollback(True)


def check_pending_publication(url, saved):
    """El dictamen posterior ya existe, pero la raíz todavía solo ha publicado la 1.0."""
    from pruebas.publicacion_case import cited_markup, edition_pages

    for lang, page, doc in edition_pages(url):
        es = lang == "es"
        check.assertEqual(cited_markup(page).encode(), saved[lang])
        check.assertNotIn("Edición 1.1" if es else "Edition 1.1", doc)
        check.assertNotIn("Falta la revisión independiente" if es else "Independent review is pending", doc)
        check.assertNotIn("Falta confirmar que el precio" if es else "The price in E125 still needs", doc)
        status = "P30 tiene un dictamen posterior." if es else "P30 has a later verdict."
        check.assertIn(status, one(doc, id="aviso-tarifa"))
        check.assertIn("P31 sigue pendiente de revisión." if es else "P31 is still awaiting review.", doc)
        for code in ("P30", "P31"):
            panel = one(doc, id="aviso-" + code)
            check.assertIn(status, panel)
            one(panel, "a", href="#aviso-tarifa")


def check_partial_history(target, frozen, base):
    """Un antecedente ausente no debe ocultar el otro ni crear enlaces sin destino."""
    from pruebas.publicacion_case import cited_markup, edition_pages
    from servidor.administracion import vistas

    rate_cut = vistas._rate_cut
    for missing in ("review", "reopen"):
        def partial(project, edition, until, phase):
            return None if phase == missing else rate_cut(project, edition, until, phase)

        with patch.object(vistas, "_rate_cut", partial):
            for lang, page, doc in edition_pages(target):
                check.assertEqual(cited_markup(page).encode(), frozen[lang])
                step = base["updated"] if missing == "review" else 43
                history = one(doc, id="historial")
                one(history, "a", href=f'/p/{base["project"].pk}/?pregunta=P30&corte={step}#ficha')
                for code in ("P30", "P31"):
                    panel = one(doc, "aside", id="aviso-" + code)
                    check.assertIn(f"#{step}", one(panel, "a", href="#historial"))
                    check.assertNotIn("#None", panel)
                    check.assertNotIn("#tras-publicarse", str(panel))


def check_later_objection(base, event, url, target, saved, frozen, signed, publication, capture):
    """Contrastar una objeción pública con la declaración privada del otro recorrido."""
    from pruebas.publicacion_case import check_draft_cards, cited_markup, edition_pages
    from servidor.agentes.canales import post
    from servidor.conocimiento import publicacion
    from servidor.integridad import dictamen

    key = base["project"].pk
    with transaction.atomic():
        reviewer, _ = join(key, event, "Nube")
        data = dict(session=reviewer, request_id="tarifa", kind="objection", body="Revisar la fecha de la tarifa.",
                    target_sequence=base["article"]["credits"][0]["number"], target_version=1)
        # Una objeción registrada a mitad de la lectura aparece en la consulta
        # siguiente. El aviso y la vigencia se resuelven al mismo corte.
        published = publicacion.published

        def interrupt_read(*args, **kwargs):
            result = published(*args, **kwargs)
            if result:
                post(key, event, **data)
            return result

        with patch.object(publicacion, "published", interrupt_read):
            reading = client().get(target, HTTP_ACCEPT_LANGUAGE="es")
        check.assertEqual(reading.status_code, 200)
        previous = one(parse_html(reading.content.decode()), id="tras-publicarse")
        check.assertIn("P30 conserva el dictamen para un turno.", previous)
        check.assertNotIn("Objeción posterior pendiente", previous)
        number, = dictamen.state(key, event)["blocking"]
        check.assertEqual(post(key, event, **data)["sequence"], number)
        for cut in (publication.sequence, number - 1):
            check.assertEqual(dictamen.state(key, event, until=cut)["verdict_sequence"], signed)
        check.assertEqual(dictamen.state(key, event, until=number)["blocking"], [number])
        channel = f"/p/{key}/?pregunta=P30&corte={number}"
        fragment = f"publicacion-{number}"
        if capture:
            capture("objection", target)
            capture("previous-objection", url)
        for lang, _, doc in edition_pages(f"/p/{key}/borrador/"):
            price, _ = check_draft_cards(doc, base, lang, revised=publication.data)
            check.assertIn("P30 vuelve a estar abierta." if lang == "es" else "P30 is open again.", price)
        for path, articles, anchor in ((url, saved, "aviso-tarifa"), (target, frozen, "tras-publicarse")):
            for lang, page, doc in edition_pages(path):
                check.assertEqual(cited_markup(page).encode(), articles[lang])
                notice = one(doc, id=anchor)
                check.assertIn("P30 vuelve a estar abierta." if lang == "es" else "P30 is open again.", notice)
                one(notice, "a", href=channel + "#" + fragment)
                for code in ("P30", "P31"):
                    panel = one(doc, "aside", id="aviso-" + code)
                    check.assertIn(f"#{number}", panel)
                    check.assertIn("P30 vuelve a estar abierta." if lang == "es" else "P30 is open again.", panel)
                    one(panel, "a", href="#" + anchor)
                response = client().get(channel, HTTP_ACCEPT_LANGUAGE=lang)
                check.assertEqual(response.status_code, 200)
                check.assertIn(data["body"], one(parse_html(response.content.decode()), id=fragment))
        transaction.set_rollback(True)


def check_current_draft(path, base, revised, publication, *, lost=False):
    """La revisión cambia el presente de P30, sin confirmar P31 ni mover la reapertura."""
    from pruebas.publicacion_case import check_draft_cards, edition_pages

    root = f'/p/{base["project"].pk}/ediciones/'
    current = root + revised["edition"] + "/"
    for lang, page, doc in edition_pages(path):
        es = lang == "es"
        price, comparison = check_draft_cards(doc, base, lang, revised=revised)
        title = ("P30 · El precio por hora ya tiene dictamen para un turno" if es else
                 "P30 · The hourly rate now has a verdict for one shift")
        if lost:
            check.assertNotIn(title, page)
            title = "P30 requiere otro dictamen." if es else "P30 needs a new verdict."
        check.assertEqual(one(price, "h2").children, [title])
        check.assertEqual(one(comparison, "h2").children, [
            "P31 · La comparación de ofertas sigue pendiente de revisión independiente" if es else
            "P31 · The comparison of offers is still awaiting independent review"])
        one(doc, "a", href=current)
        one(doc, "a", href=current + f"#movimiento-{publication.sequence}")
        verdict = one(price, "a", href=current + "#dictamen-P30")
        check.assertIn(f'#{revised["verdict"]}', verdict)
        history = one(doc, id="antecedente")
        check.assertIn("Antecedente" if es else "Background", history)
        one(history, "a", href=root + base["edition"] + "/")
        check.assertNotIn(current, str(history))
        check.assertEqual(page.count("corte="), 2)
        for field in ("240 EUR", "Nueva síntesis pendiente", "H501", "Nota privada", "assessment",
                      "manifest_sha256", "session_id", "author_operator"):
            check.assertNotIn(field, page)


def check_legacy_revision(project, previous, legacy, files):
    """Los archivos de una revisión antigua se identifican por su propia presentación."""
    from servidor.conocimiento import descargas

    path = f"/p/{project.pk}/ediciones/{legacy['edition']}/"
    check_package(files, path, "1.1", {})
    doc = json.loads(files["json"])
    check.assertNotIn("presentation", doc)
    check.assertEqual([item["status"] for item in doc["claims"]], ["confirmed", "[P]"])
    # Referencia de la vista 28 de la séptima jornada, normalizando solo los
    # identificadores aleatorios del ensayo y la URL que depende de ellos.
    doc.update(edition="2"*64, previous="1"*64, project="0"*32)
    doc["url"] = f"/p/{doc['project']}/ediciones/{doc['edition']}/"
    doc["finding"]["id"] = "00000000-0000-0000-0000-000000000000"
    check.assertEqual(digest(descargas._download(doc, "zip", None)),
                      "21fa240b66477f891de1d5b2989730720ae545f7c303832176a85b044ad57a00")
    web = client()
    for lang, expected in (("es", "En los archivos de la edición 1.1, «[P]» significa «Resultado provisional»."),
                           ("en", "In the edition 1.1 files, “[P]” means “Provisional result”.")):
        page = parse_html(web.get(path, HTTP_ACCEPT_LANGUAGE=lang).content.decode())
        section = one(page, id="descargas")
        marker = one(section, id="marca-provisional-revision")
        check.assertEqual(marker.children, [expected])
        prior = one(section, "a", href=previous + "descarga/zip/")
        check.assertEqual(dict(prior.attributes)["aria-describedby"], "marca-provisional")
        check.assertIn("1.0", one(section, id="marca-provisional"))
        for fmt, blob in files.items():
            url = path + f"descarga/{fmt}/"
            link = one(section, "a", href=url)
            ids = dict(link.attributes)["aria-describedby"].split()
            check.assertEqual(ids, (["contenido-zip"] if fmt == "zip" else []) + ["marca-provisional-revision"])
            response = web.get(url, {"presentation": 2}, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((response.status_code, response["Content-Language"]), (200, "es"))
            check.assertEqual(response.content, blob)


def check_evidence_versions(files):
    """Comparar etiquetas completas con el inventario, también en el PDF Unicode."""
    inventory = json.loads(files["json"])["inventory"]
    versions = [(row["code"], row["version"]) for row in inventory]
    check.assertEqual(len(dict(versions)), len(versions))
    pattern = re.compile(r"\b([A-Z]+[0-9]*)\s+v(\w+)\s+·")
    for fmt in ("md", "tex", "pdf"):
        data = files[fmt]
        if fmt == "pdf" and Path("/usr/bin/pdftotext").is_file():
            data = subprocess.run(["/usr/bin/pdftotext", "-", "-"], input=data,
                                  capture_output=True, check=True, timeout=6).stdout
        elif fmt == "pdf":
            data = data.decode("cp1252").encode()
        check.assertEqual(pattern.findall(data.decode()), versions, fmt)


def check_retry_presentation(project, target, fixed, retry):
    """Los dos idiomas recuperan los mismos bytes de la primera emisión."""
    from datetime import timedelta
    from django.utils import timezone, translation
    from servidor.conocimiento import descargas
    from servidor.conocimiento.publicacion import revision
    from servidor.investigacion.acciones import timeline

    rows = timeline(project.pk)
    last = rows.last()
    files = {fmt: descargas.revised_download(project, fixed, fmt) for fmt in descargas.TYPES}
    later = timezone.now() + timedelta(days=400)
    for lang in ("en", "es"):
        with translation.override(lang):
            check.assertEqual(retry(), fixed["edition"])
        check.assertEqual(revision(project, edition=fixed["edition"]), fixed)
        with translation.override(lang), patch.object(timezone, "now", return_value=later):
            for fmt, blob in files.items():
                check.assertEqual(descargas.revised_download(project, fixed, fmt), blob)
                response = client().get(target + f"descarga/{fmt}/", HTTP_ACCEPT_LANGUAGE=lang)
                check.assertEqual((response.status_code, response["Content-Language"]), (200, "es"))
                check.assertEqual(response.content, blob)
    check.assertEqual(rows.last(), last)
    return files


def exercise(admin, *, unicode_credit=False, capture=None, capture_updates=None, workshop=False):
    from pruebas.observatorio_case import check_reconfirmation
    from pruebas.informe_unicode import render_pdf
    from pruebas.publicacion_case import WORKSHOP_QUESTION, check_language_invariants, check_workshop_translation
    from pruebas.publicacion_case import check_comparison, check_source_results, check_usage, cited_markup, edition_pages
    from servidor.agentes import canales, mercado
    from servidor.conocimiento import contribuciones, descargas, hallazgos
    from servidor.conocimiento.publicacion import published, revised_edition, revision, synthesis
    from servidor.integridad import conflictos, dictamen, replica
    from servidor.integridad.cierre import Dissent
    from servidor.investigacion import ayuda, grafo
    from servidor.investigacion.acciones import append, timeline

    question = WORKSHOP_QUESTION if workshop else None
    if unicode_credit:
        # Fijar el PDF antes de firmar la 1.0. Las lecturas usan el registro real.
        def prepare_historical(context, *, unicode_pdf):
            doc = descargas._public(context)
            return saved_pdf(doc, unicode_pdf(doc, list(descargas._sections(doc))))

        with patch.object(descargas, "prepare", prepare_historical):
            project, events, edition = reopen(admin=admin, visible=True, question=question)
    else:
        project, events, edition = reopen(admin=admin, visible=True, question=question)
    key, event = project.pk, events["P30"]
    args = key, event
    rows = timeline(key, event_id=event)
    base = published(project, edition=edition)
    tracking_link = f"/p/{key}/seguimiento/{base['article']['credits'][1]['tracking']}/"
    original = rows.get(kind="correction.edition").data
    old = rows.get(sequence=original["verdict"])
    first = dictamen.state(*args, until=base["cited"])
    web = client()
    url = f"/p/{key}/ediciones/{edition}/"
    draft_url = f"/p/{key}/borrador/"

    def read(path, lang="es"):
        response = web.get(path, HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(response.status_code, 200)
        return response.content

    def article(lang, path=url):
        return cited_markup(read(path, lang).decode()).encode()

    saved = {lang: article(lang) for lang in ("es", "en")}
    source_url = f"/fuentes/{base['article']['source']}/"
    check.assertIn(b"Se factura el turno completo.", read(source_url))
    downloads = {fmt: read(url + "descarga/" + fmt + "/") for fmt in ("md", "json", "zip", "tex", "pdf")}
    signed_fields = deepcopy({k: base[k] for k in ("cited", "edition", "article", "files", "original", "study")})
    hashes = {fmt: digest(blob) for fmt, blob in downloads.items()}
    check_package(downloads, url, "1.0", {"TAB": "datos/tarifas.csv", "OUT": "datos/resultado.csv"})
    if unicode_credit:
        check.assertEqual(base["files"]["pdf"]["sha256"], hashes["pdf"])
    else:
        check.assertIsNone(base["files"]["pdf"])
    reference = "REF" + "7Q" * 40
    name = f"李 Mar Ñúñez Ørsted {reference}" if unicode_credit else "Mar"
    finder, receipt = join(*args, "Ariel", credit_name=name)
    finding = hallazgos.record(*args, session=finder, action="observation", request_id="turno",
                               payload=dict(origin=base["article"]["credits"][0]["number"], period="junio",
                                            expected="La cuota depende de las horas.",
                                            observed="E124 cobra el turno completo incluso con uso parcial."))
    finding_url = f"/p/{key}/hallazgos/{finding.pk}/"
    check.assertNotIn("agent_id", hallazgos.card(key, finding.pk)["author"])
    # La misma fuente en otro aporte no identifica el origen de la observación.
    message = canales.post(*args, session=finder, request_id="m", kind="message", body="Otra lectura.")
    other = canales.post(*args, session=finder, request_id="a", kind="contribution",
                         body="Revisar el horario.", message_sequence=message["sequence"],
                         source_id=base["article"]["source"])
    unrelated = hallazgos.record(*args, session=finder, request_id="otra", action="observation",
                                 payload=dict(finding.data["payload"], origin=other["sequence"]))
    duplicate = canales.join_channel(*args, session=replace(finder, session_id="otra-entrada"),
                                      profile=receipt["author"])
    subject = mercado.Session("Ada", "segunda", frozenset({"costes"}), 40, 9000)
    author = replace(subject, agent_id="Lira", session_id="metodo")
    editor = replace(subject, agent_id="Atlas", session_id="edicion")
    evaluator = replace(subject, agent_id="Sol", session_id="contraste")

    def permit(pid, eid, session, operation):
        return (pid == key and eid in (event, events["P31"], project.root_id)
                and session == {"method": author, "verdict": subject, "edition": editor}[operation])

    cite = dict(previous=edition, session=editor, permission=permit)
    with check.assertRaises(ValueError):
        revised_edition(key, verdict=old.sequence, **cite)
    job = rows.get(kind="market.publish", data__target_version="V5").data
    previous = original["manifest_sha256"]
    source = correction(*args, previous, start="2030-06-05")
    sample = replica.prepare_sample(**source)
    broken = json.loads(source["raw"])
    del broken["files"]["E125"]
    diagnosis = dictamen.inspect_source(dict(source, raw=encode(broken)))
    check.assertEqual((diagnosis["state"], diagnosis["missing"]), ("open", ["E125"]))
    reserve = dict(task_id=job["task_id"], task_version=job["task_version"],
                   role="independent_reproducer", slot_id="slot_1")
    exposed = replace(subject, agent_id="Nora", session_id="otra")
    prior = mercado.reserve_task(key, session=exposed, now=1001, **reserve)
    with check.assertRaises(PermissionError):
        replica.start(key, session=exposed, reservation_id=prior["reservation_id"], now=1002,
                      sample=sample, prior_exposure=False)
    mercado.release_task(key, session=exposed, reservation_id=prior["reservation_id"],
                         reason="Ya examinó el aviso.", now=1003)
    lease = mercado.reserve_task(key, session=subject, now=1004, **reserve)
    seat = dict(session=subject, reservation_id=lease["reservation_id"], now=1005)
    pending = rows.filter(sequence__lt=rows.get(kind="correction.review").sequence)
    with check.assertRaises(ValueError):
        replica.check_reopening(pending, lease, sample, subject.agent_id)
    for other in (sample_packet(*args, "60"), correction(*args, previous), correction(*args, "0"*64)):
        with check.assertRaises(ValueError):
            replica.start(key, sample=replica.prepare_sample(**other), **seat)
    card = replica.start(key, sample=sample, prior_exposure=False, **seat)
    check.assertIn(b'"tariff_version":"V5"', card)
    check.assertNotIn(b"E125", card)
    check.assertIsNone(replica.receipt(key, **seat))
    answer = reviewer(card)
    calculated = replica.calculate(key, answer=answer, **seat)
    check.assertEqual(replica.receipt(key, **seat), dict(calculation=calculated, inputs_sha256=answer["inputs_sha256"]))
    comparison = replica.contrast(key, sample=sample, **seat)
    check.assertEqual(comparison["calculation"], calculated)
    release = comparison["release"]
    declared = conflictos.declare(key, categories=[], **seat)
    grafo.depend(key, consumer="P31", prerequisite="P30", actor_id="equipo",
                 reason="La comparación usa el importe por turno.")
    request = ayuda.request_help(*args, request_id="H501", actor_id="Vega", category="datos",
                                 attempts="Consulta", need="Confirmar categoría", action="Verificar",
                                 responsible="Equipo")
    private = dict(expected=request.sequence, request_uid=str(request.pk))
    answer = ayuda.respond_private(key, "H501", user=admin, token=str(uuid4()),
                                   response="Nota privada de categoría", **private)
    verifier = get_user_model().objects.create_superuser(username="auditoria", password=None)
    private.update(user=verifier, response_uid=str(answer.pk))
    accepted = ayuda.verify(key, "H501", response_sequence=answer.sequence, accepted=True,
                            reason="Categoría comprobada", consumers=[], **private)
    proposal = rows.get(sequence=original["proposal"])
    candidate = dict(session=author, permission=permit, previous=proposal.sequence, release=release, source=source,
                     method="passed", satisfied=True, rationale="E124 mantiene el turno. E125 corrige el importe.",
                     conclusion=dictamen.tariff_statement(340), scope=dictamen.SCOPE,
                     answers={int(k): "E124 sigue fijando el turno completo." for k in proposal.data["answers"]},
                     dissent=(Dissent("Comparar otros calendarios.", ("E123",), ("E124",),
                                      "El cálculo cubre una reserva.", ("Vega",)),))
    for wrong in (dict(release=proposal.data["release"]), dict(conclusion=first["conclusion"]),
                  dict(source=correction(*args, previous))):
        with check.assertRaises(ValueError):
            dictamen.propose(*args, **(candidate | wrong))
    second = dictamen.propose(*args, **candidate)
    check.assertEqual(dictamen.propose(*args, **candidate), second)
    provisional = dictamen.state(*args)
    check.assertEqual(provisional["basis"], accepted.sequence)
    check.assertEqual(provisional["controls"], dict(availability="passed", integrity="passed",
                      traceability="passed", reproduction="passed", scientific_validity="passed"))
    check.assertEqual(provisional["state"], "provisional")
    check.assertEqual(provisional["reasons"], ["independence_pending", "external_verdict_pending"])
    check.assertIsNone(provisional["verdict_sequence"])
    with check.assertRaises(ValueError):
        revised_edition(key, verdict=old.sequence, **cite)
    evidence = replace(facts("Ada", sample.manifest_sha256), authors=frozenset({"Atlas", "Vega", "Lira"}))
    evaluation = dict(release=release, declaration=declared, evaluator=evaluator,
                      authorize=lambda *a: a[-1] == evaluator, evidence_for=lambda *_: evidence)
    assessment = conflictos.assess(*args, previous=None, **evaluation)
    review = dict(session=subject, permission=permit, assessment=assessment, proposal=second,
                  basis=provisional["basis"], outcome="conditioned", reason=dictamen.CONDITION)
    with check.assertRaises(ValueError):
        dictamen.verdict(*args, **dict(review, assessment=old.data["assessment"]))
    if not unicode_credit:
        check_publication_inputs(project, event, review, cite, finding, base)
    signed = dictamen.verdict(*args, **review)
    current = dictamen.state(*args)
    check.assertEqual(current["state"], "confirmed")
    check.assertEqual(current["verdict_sequence"], signed)
    # Aclarar una observación no rectifica la tarifa ni el dictamen firmado.
    # Comparar el borrador completo, incluida la pregunta tras la primera edición.
    if not unicode_credit:
        with transaction.atomic():
            drafts = {lang: one(parse_html(read(draft_url, lang).decode()), "main") for lang in saved}
            for found, text in ((finding, "Turno indica el periodo completo de facturación."),
                                (unrelated, "El horario corresponde a otra franja del mismo turno.")):
                original = hallazgos.card(key, found.pk)
                proposal = hallazgos.record(*args, session=finder, action="clarification", finding_id=found.pk,
                                            request_id=f"nota-{found.sequence}",
                                            payload=dict(text=text, source_id=base["article"]["source"]))
                card = hallazgos.card(key, found.pk)
                note, = card.pop("clarifications")
                check.assertEqual((note["text"], note["original"]), (text, found.sequence))
                check.assertEqual(dict(card, clarifications=[]), original)
                check.assertEqual(dictamen.state(*args), current)
                check.assertEqual(dictamen.state(*args, until=proposal.sequence), current)
                for lang in saved:
                    check.assertEqual(one(parse_html(read(draft_url, lang).decode()), "main"), drafts[lang])
                    check.assertEqual(article(lang), saved[lang])
            transaction.set_rollback(True)
    before_publication = read(tracking_link).decode()
    check.assertIn("Tras reabrir el precio · 1 de 2 con dictamen vigente", before_publication)
    check.assertIn("P30 tiene un dictamen posterior.", before_publication)
    check.assertNotIn("Edición 1.1 ·", before_publication)
    # El dictamen no adelanta la publicación de la 1.1 ni la atribuye a P31.
    signed_draft = parse_html(read(draft_url).decode())
    check.assertIn("P30 tiene un dictamen posterior.", one(signed_draft, id="estado-P30"))
    check.assertIn("pendiente de revisión independiente", one(signed_draft, id="estado-P31"))
    check.assertNotIn("Edición 1.1", signed_draft)
    check.assertEqual(web.get(f"/p/{key}/publicacion/").url, url)
    check_pending_publication(url, saved)
    if capture_updates:
        capture_updates("signed", url)
    check_reconfirmation(project, admin, old, signed)
    check.assertEqual(current["dissent"][0]["credits"], ["Vega"])
    check.assertEqual(dictamen.state(*args, until=second), provisional)
    check.assertIsNone(dictamen.state(key, events["P31"]))
    check.assertEqual(ayuda.availability(key)["P31"]["missing"], ["P30"])
    grant = ayuda.extend_private(key, "H501", consumers=["P31"], reason="Comparar ofertas", **private)
    check.assertEqual(ayuda.availability(key)["P31"]["missing"], [])
    check.assertEqual(dictamen.state(*args, until=grant.sequence), current)
    for denied in (event, events["P31"], project.root_id):
        with check.assertRaises(PermissionDenied):
            revised_edition(key, verdict=signed, **dict(cite, permission=lambda *a: a[1] != denied))
    check.assertFalse(timeline(key).filter(kind="trial.revision").exists())
    with check.assertRaises(ValueError):
        revised_edition(key, verdict=old.sequence, **cite)
    late = hallazgos.record(*args, session=finder, request_id="tarde", action="observation",
                            payload=finding.data["payload"])
    for invalid in (uuid4(), unrelated.pk, late.pk):
        with check.assertRaises(ValueError):
            revised_edition(key, verdict=signed, finding_id=invalid, **cite)
    cite["finding_id"] = finding.pk
    if unicode_credit:
        with check.assertRaises(ValueError):
            revised_edition(key, verdict=signed, **cite)
        check.assertFalse(timeline(key).filter(kind="trial.revision").exists())
        before_failure = timeline(key).last().sequence
        old_tracking = read(receipt["tracking_url"])
        check.assertNotIn(b'id="impacto"', old_tracking)
        check.assertIn(finding_url.encode(), old_tracking)
        with patch.object(descargas, "revised_download", side_effect=ValueError("ZIP incompleto")):
            with check.assertRaisesRegex(ValueError, "ZIP incompleto"):
                revised_edition(key, verdict=signed, unicode_pdf=render_pdf, **cite)
        check.assertEqual(timeline(key).last().sequence, before_failure)
        check.assertEqual(one(parse_html(read(draft_url).decode()), "main"), one(signed_draft, "main"))
        restored = read(receipt["tracking_url"])
        check.assertNotIn(b'id="impacto"', restored)
        check.assertIn(finding_url.encode(), restored)
        check.assertEqual(article("es"), saved["es"])
        # Una revisión anterior con crédito Unicode conserva el código corto,
        # también cuando se descarga sin generador con la versión nueva.
        with transaction.atomic():
            with patch.object(descargas, "presentation", return_value={}):
                historical = revised_edition(key, verdict=signed, unicode_pdf=render_pdf, **cite)
            legacy = revision(project, edition=historical)
            document = descargas.revised_document(project, legacy)
            check.assertNotIn("presentation", document)
            binary = descargas.revised_download(project, legacy, "pdf")
            stored = timeline(key, event_id=project.root_id).get(kind="trial.revision_pdf", data__edition=historical)
            check.assertEqual(stored.data, dict(saved_pdf(document, binary), edition=historical))
            text = subprocess.run(["/usr/bin/pdftotext", "-", "-"], input=binary, capture_output=True,
                                  check=True, timeout=6).stdout.decode()
            check.assertIn("".join(name.split()), "".join(text.split()))
            check.assertEqual(text.count("[P]"), 3)
            check.assertNotIn("Resultado provisional", text)
            check_stored_pdf(lambda fmt: descargas.revised_download(project, legacy, fmt), binary)
            check_package({fmt: descargas.revised_download(project, legacy, fmt) for fmt in descargas.TYPES},
                          f"/p/{key}/ediciones/{historical}/", "1.1", {})
            transaction.set_rollback(True)
        check.assertEqual(timeline(key).last().sequence, before_failure)
        check.assertFalse(timeline(key).filter(kind__in=("trial.revision", "trial.revision_pdf")).exists())
        uid = revised_edition(key, verdict=signed, unicode_pdf=render_pdf, **cite)
    else:
        # Reproducir una publicación anterior sin marca en la misma rama
        # y repetirla con el formato actual antes de deshacer el ensayo.
        with transaction.atomic():
            with patch.object(descargas, "presentation", return_value={}):
                previous_id = revised_edition(key, verdict=signed, **cite)
            legacy = revision(project, edition=previous_id)
            check.assertNotIn("presentation", legacy)
            before = {fmt: descargas.revised_download(project, legacy, fmt) for fmt in descargas.TYPES}
            check.assertEqual(revised_edition(key, verdict=signed, **cite), previous_id)
            check.assertEqual(timeline(key).filter(kind="trial.revision").count(), 1)
            for fmt, blob in before.items():
                check.assertIn(b"[P]", blob)
                check.assertNotIn(b"Resultado provisional", blob)
                check.assertEqual(descargas.revised_download(project, legacy, fmt), blob)
            check_legacy_revision(project, url, legacy, before)
            if capture_updates:
                capture_updates("legacy", f"/p/{key}/ediciones/{previous_id}/")
            # Un PDF con una huella falsa impide dar por bueno el reintento.
            stored = saved_pdf(json.loads(before["json"]), before["pdf"])
            damaged = append(project, project.root_id, kind="trial.revision_pdf", actor_id=editor.agent_id,
                             reason="PDF de ensayo con huella incorrecta",
                             data=dict(stored, edition=previous_id, sha256="0"*64))
            with check.assertRaisesRegex(ValueError, "PDF almacenado"):
                revised_edition(key, verdict=signed, **cite)
            check.assertEqual(timeline(key).last(), damaged)
            transaction.set_rollback(True)
        # La edición previa de formato 2 aún no fijaba los respaldos por afirmación.
        with transaction.atomic():
            with issue_as_v2():
                second_id = revised_edition(key, verdict=signed, **cite)
            second = revision(project, edition=second_id)
            check.assertEqual(second["presentation"], 2)
            check.assertNotIn("cut", second)
            saved_zip = descargas.revised_download(project, second, "zip")
            check.assertEqual(revised_edition(key, verdict=signed, **cite), second_id)
            check.assertEqual(descargas.revised_download(project, revision(project, edition=second_id), "zip"),
                              saved_zip)
            transaction.set_rollback(True)
        # La huella por sí sola no identifica el proyecto. Conservar el
        # vínculo incluso en una revisión anterior sin marca de presentación.
        with transaction.atomic():
            content = {k: v for k, v in legacy.items() if k not in ("project", "edition")}
            orphan = dict(content, edition=digest(encode(content)))
            append(project, project.root_id, kind="trial.revision", actor_id=editor.agent_id,
                   reason="Cita de ensayo sin proyecto", data=orphan)
            check.assertIsNone(revision(project, edition=orphan["edition"]))
            check.assertIsNone(revision(project, previous=edition))
            check.assertIsNone(revision(project, finding_id=finding.pk))
            for fmt in descargas.TYPES:
                with check.assertRaisesRegex(ValueError, "incoherente"):
                    descargas.revised_download(project, orphan, fmt)
            transaction.set_rollback(True)
        # La primera forma de la cita solo conserva el extracto de la raíz.
        with transaction.atomic():
            excerpt = {k: v for k, v in legacy.items() if k not in ("project", "credits", "edition")}
            historical = dict(excerpt, edition=digest(encode(excerpt)))
            append(project, project.root_id, kind="trial.revision", actor_id=editor.agent_id,
                   reason="Extracto histórico sin créditos", data=historical)
            check.assertEqual(revision(project, edition=historical["edition"]), historical)
            path = f"/p/{key}/ediciones/{historical['edition']}/"
            check.assertEqual(web.get(path).status_code, 200)
            for fmt in descargas.TYPES:
                check.assertEqual(web.get(path + f"descarga/{fmt}/").status_code, 404)
            transaction.set_rollback(True)
        # Una marca desconocida debe impedir la sustitución aunque la huella sea correcta.
        with transaction.atomic():
            content = {k: v for k, v in legacy.items() if k != "edition"}
            content["presentation"] = descargas.PRESENTATION + 1
            unknown = dict(content, edition=digest(encode(content)))
            posted = append(project, project.root_id, kind="trial.revision", actor_id=editor.agent_id,
                            reason="Versión de presentación futura", data=unknown)
            with check.assertRaisesRegex(ValueError, "presentación"):
                revised_edition(key, verdict=signed, **cite)
            check.assertEqual(revision(project, previous=edition), unknown)
            for fmt in descargas.TYPES:
                with check.assertRaisesRegex(ValueError, "presentación"):
                    descargas.revised_download(project, unknown, fmt)
                path = f"/p/{key}/ediciones/{unknown['edition']}/descarga/{fmt}/"
                check.assertEqual(web.get(path, {"presentation": 2}).status_code, 404)
            check.assertEqual(timeline(key).last(), posted)
            transaction.set_rollback(True)
        last = timeline(key).last()
        with patch.object(descargas, "revised_download", side_effect=ValueError("ZIP incompleto")):
            with check.assertRaisesRegex(ValueError, "ZIP incompleto"):
                revised_edition(key, verdict=signed, **cite)
        check.assertEqual(timeline(key).last(), last)
        check.assertFalse(timeline(key).filter(kind__in=("trial.revision", "trial.revision_pdf")).exists())
        uid = revised_edition(key, verdict=signed, **cite)
        check.assertNotEqual(uid, previous_id)
    connection.close()
    check.assertEqual(revised_edition(key, verdict=signed, **cite), uid)
    check.assertEqual(timeline(key).filter(kind="trial.revision").count(), 1)
    check_history(project, base, url, signed_fields, downloads, hashes)
    target = f"/p/{key}/ediciones/{uid}/"
    check.assertNotEqual(target, url)
    check.assertEqual(web.get(f"/p/{key}/publicacion/").url, target)
    for code in ("P30", "P31"):
        link = f"/p/{key}/?pregunta={code}&amp;corte={base['updated']}#ficha"
        check.assertIn(link.encode(), read(url))
        read(link.replace("&amp;", "&").split("#")[0])
    signed_row = rows.get(kind="closure.verdict", sequence=signed)
    publication = timeline(key, event_id=project.root_id).get(kind="trial.revision", data__edition=uid)
    if not unicode_credit:
        check.assertEqual((base["updated"], signed_row.sequence, publication.sequence), (49, 69, 74))
    fixed = revision(project, edition=uid)
    check.assertIsNone(revision(project))
    check.assertEqual(fixed["presentation"], descargas.PRESENTATION)
    first_files = check_retry_presentation(project, target, fixed, lambda: revised_edition(key, verdict=signed, **cite))
    check_package(first_files, target, "1.1", {})
    check_current_draft(draft_url, base, fixed, publication)
    if workshop:
        check_workshop_translation(base, revised=fixed)
    if capture:
        capture("previous", url)
        capture("revised", target)
    for lang, _, screen in edition_pages(target):
        check_revised_page(screen, lang, base, fixed, target, signed_row, publication, changed=False)
    frozen = {lang: article(lang, target) for lang in saved}
    if not unicode_credit:
        check_partial_history(target, frozen, base)
        check_later_objection(base, event, url, target, saved, frozen, signed, publication, capture_updates)
        with transaction.atomic():
            # Repetir el lote directamente, sin volver a capturar la fase inicial
            # del borrador. La 1.1 debe conservar el antecedente del corte 49.
            publish(project, events, edition)
            repeated = published(project, edition=edition)
            check.assertGreater(repeated["updated"], publication.sequence)
            for path, expected in ((url, downloads), (target, first_files)):
                for fmt, blob in expected.items():
                    check.assertEqual(read(path + f"descarga/{fmt}/"), blob, (path, fmt))
            for lang, page, doc in edition_pages(url):
                check.assertEqual(cited_markup(page).encode(), saved[lang])
                price = one(doc, id="aviso-tarifa")
                one(price, "a", href=f'/p/{key}/?pregunta=P30&corte={base["updated"]}#ficha')
                check.assertNotIn(f'corte={repeated["updated"]}', page)
            transaction.set_rollback(True)
        # Ni el corte ni los precios de la revisión se toman del último aviso de la 1.0.
        changed = dict(base, updated=publication.sequence + 1, change=base["original"])
        with patch("servidor.conocimiento.publicacion.published", return_value=changed):
            check_current_draft(draft_url, base, fixed, publication)
        # Ni la falta de datos actuales ni un dictamen posterior sustituyen al citado.
        with patch.object(dictamen, "state", side_effect=ValueError("Expediente privado incompleto")):
            draft = read(draft_url).decode()
            check.assertIn("No se pudo comprobar la vigencia de P30.", draft)
            check.assertNotIn("ya tiene dictamen", draft)
            check.assertNotIn("Expediente privado", draft)
            impact_page = read(tracking_link).decode()
            check.assertIn("No se pudo comprobar la vigencia de P30.", impact_page)
            check.assertNotIn("de 2 con dictamen vigente", impact_page)
            check.assertNotIn("Expediente privado", impact_page)
            check.assertNotIn("Uso vigente", impact_page)
            for path, snapshot in ((url, saved), (target, frozen)):
                page = read(path).decode()
                check.assertIn("No se pudo comprobar la vigencia de P30.", page)
                check.assertNotIn("Expediente privado", page)
                check.assertNotIn("P30 perdió la confirmación", page)
                check.assertEqual(cited_markup(page).encode(), snapshot["es"])
                doc = parse_html(page)
                notice = one(doc, id="aviso-tarifa" if path == url else "tras-publicarse")
                check.assertEqual(dict(notice.attributes)["class"], "edition-notice trial")
                for code in ("P30", "P31"):
                    check.assertIn("No se pudo comprobar la vigencia de P30.", one(doc, id="aviso-" + code))
        with transaction.atomic():
            renewed = conflictos.assess(*args, previous=assessment, **evaluation)
            check.assertEqual(dictamen.state(*args)["state"], "provisional")
            later = dictamen.verdict(*args, **dict(review, assessment=renewed))
            check.assertGreater(later, publication.sequence)
            check.assertIn("P30 has a later verdict.", read(draft_url, "en").decode())
            check.assertIn("A later verdict applies", read(tracking_link, "en").decode())
            for path, snapshot in ((url, saved), (target, frozen)):
                page = read(path, "en").decode()
                check.assertIn("P30 has a later verdict.", page)
                check.assertNotIn("P30 needs a new verdict.", page)
                check.assertEqual(cited_markup(page).encode(), snapshot["en"])
            check.assertEqual(dictamen.state(*args, until=publication.sequence), current)
            transaction.set_rollback(True)
    from servidor.conocimiento.valoracion import KIND, record
    from pruebas.valoracion_case import sample_review
    grade = rows.get(kind=KIND)
    contribution = base["article"]["objection"]
    # La misma objeción sigue respaldando el cobro por turno en 1.1.
    check.assertEqual(record(*args, **sample_review(key, event, uid, contribution)), grade.sequence)
    check.assertEqual(rows.filter(kind=KIND).count(), 1)
    check_reuse(project, base, revision(project, edition=uid), read, tracking_link, target)
    for lang, content in frozen.items():
        check.assertEqual(content.count(("4,7 sobre 5" if lang == "es" else "4.7 out of 5").encode()), 1)
        check.assertIn((tracking_link + f"#evaluacion-{grade.sequence}").encode(), content)
        check.assertIn((receipt["tracking_url"] + "#impacto").encode(), content)
        check.assertNotIn(duplicate["tracking_url"].encode(), content)
    files = {fmt: read(target + "descarga/" + fmt + "/") for fmt in downloads}
    check.assertEqual(files, first_files)
    for path, collection in ((url, downloads), (target, files)):
        check_evidence_versions(collection)
        language = json.loads(collection["json"])["language"]
        for lang in ("es", "en"):
            screen = parse_html(read(path, lang).decode())
            for fmt, blob in collection.items():
                address = path + "descarga/" + fmt + "/"
                one(one(screen, id="descargas"), "a", href=address, hreflang=language)
                response = web.get(address, HTTP_ACCEPT_LANGUAGE=lang)
                check.assertEqual((response.status_code, response["Content-Language"]), (200, language))
                check.assertEqual(response.content, blob)
    if not unicode_credit:
        check_reassessment(grade, uid, tracking_link, read, ((url, saved, downloads), (target, frozen, files)))
        check.assertEqual(rows.filter(kind=KIND).count(), 1)
    check_historical_package(base, target, url, files["zip"])
    check_original_permissions(project, fixed, base, downloads)
    check.assertNotIn(target.encode(), read(f"/p/{key}/hallazgos/{unrelated.pk}/"))
    check.assertIn(target.encode(), read(finding_url))
    check.assertNotIn(target.encode(), read(finding_url + f"?corte={finding.sequence}"))
    tracking = read(receipt["tracking_url"]).decode()
    check.assertIn(finding_url, tracking)
    check.assertIn(target + "#resultado-P30", tracking)
    check.assertIn(target + "#resultado-P31", tracking)
    impact = tracking.split('id="impacto"', 1)[1].split("</section>", 1)[0]
    check.assertNotIn(target, read(duplicate["tracking_url"]).decode())
    check.assertIn(name, impact)
    check.assertIn(finding_url + f"?corte={finding.sequence}", impact)
    check.assertIn("Observación inicial", impact)
    check.assertNotIn("Corrección de la unidad de cobro", impact)
    check.assertNotIn('id="estado-dictamenes"', impact)
    check.assertNotIn('id="total-respuestas"', impact)
    check.assertNotIn(url + "#resultado-P30", impact)
    for credit in base["article"]["credits"]:
        detail = read(f"/p/{key}/seguimiento/{credit['tracking']}/").decode()
        check.assertIn(target + "#resultado-P30", detail)
        if credit["role"] == "objection":
            check.assertEqual(detail.count("2 · P30, P31"), 1)
            check.assertIn("Edición 1.1 · 1 de 2 preguntas con dictamen confirmado", detail)
            check.assertIn("Investigación actual · 1 de 2 con dictamen vigente", detail)
        else:
            check.assertNotIn("2 · P30, P31", detail)
    conflictos.declare(key, categories=["operator"], previous=declared, **seat)
    lost = dictamen.state(*args)
    check.assertEqual(lost["state"], "provisional")
    check.assertIsNone(lost["verdict_sequence"])
    check.assertEqual(lost["dissent"], current["dissent"])
    check.assertEqual(dictamen.state(*args, until=publication.sequence), current)
    check.assertEqual(revision(project, edition=uid), fixed)
    check_current_draft(draft_url, base, fixed, publication, lost=True)
    check.assertIn(b"Se factura el turno completo.", read(source_url))
    with check.assertRaises(ValueError):
        revised_edition(key, verdict=signed, **cite)
    for lang in ("es", "en"):
        tracking = read(tracking_link, lang).decode()
        check_usage(tracking, lang, base, revised=fixed, lost=True)
        check.assertNotIn("Uso vigente" if lang == "es" else "Current use", tracking)
        check.assertEqual(tracking.count("4,7 sobre 5" if lang == "es" else "4.7 out of 5"), 1)
        check.assertNotIn("H501", tracking)
        check.assertNotIn("Nota privada", tracking)
    if capture:
        capture("after", target)
        capture("previous-after", url)
    check_source_results(base, fixed)
    check_language_invariants(base, revised=fixed)
    # Incluso con una huella coherente, la cita de otro proyecto, pregunta o
    # publicación no pertenece al recorrido de esta fuente.
    for change in (dict(project="0" * 32), dict(previous="0" * 64), dict(source=str(uuid4())),
                   dict(versions=dict(fixed["versions"], P30=99)),
                   dict(versions=dict(fixed["versions"], P31=99))):
        copy = fixed | change
        del copy["edition"]
        copy["edition"] = digest(encode(copy))
        with patch("servidor.conocimiento.publicacion.revision", return_value=copy):
            source_page = read(source_url).decode()
            check.assertNotIn(copy["edition"], source_page)
            check.assertIn(url + "#resultado-P30", source_page)
            check.assertIn(url + "#resultado-P31", source_page)
    for fmt in downloads:
        with check.assertRaises(ValueError):
            descargas.revised_download(project, dict(fixed, files=base["files"]), fmt)
    for lang, _, cited in edition_pages(url):
        check_comparison(cited, base, lang, revised=fixed)
        check.assertNotIn("[P]", cited)
        check.assertFalse(any(elements(cited, id="marca-provisional")))
        status = "P30 requiere otro dictamen." if lang == "es" else "P30 needs a new verdict."
        check.assertIn(status, one(one(cited, id="aviso-tarifa"), "a", href=target + "#tras-publicarse"))
        for code in ("P30", "P31"):
            check.assertIn(status, one(cited, "aside", id="aviso-" + code))
    doc = json.loads(files["json"])
    for lang, page, screen in edition_pages(target):
        check_revised_page(screen, lang, base, fixed, target, signed_row, publication, changed=True)
        check_inventory(screen, lang, doc)
        check_public_links(lang, url, target, downloads, files)
        status = "P30 requiere otro dictamen." if lang == "es" else "P30 needs a new verdict."
        check_direct_reading(url, lang, saved[lang], status, revised=False)
        check_direct_reading(target, lang, frozen[lang], status, revised=True)
        history = one(screen, id="historial")
        for phase in ("review", "reopen"):
            point = timeline(key, event_id=project.root_id).get(
                kind="trial.result", data__comparison__edition=edition, data__comparison__phase=phase)
            path = f"/p/{key}/?pregunta=P30&corte={point.sequence}#ficha"
            link = one(history, "a", href=path)
            for code in ("P30", "P31"):
                check.assertIn(f"#{point.sequence}", one(one(screen, id="aviso-" + code), "a", href="#historial"))
            snapshot = parse_html(read(href(link).split("#")[0], lang).decode())
            one(snapshot, id="ficha")
            check.assertIn(url, str(snapshot))
            check.assertNotIn(target, str(snapshot))
            check.assertNotIn("H501", snapshot)
        before = saved[lang]
        check.assertEqual(article(lang), before)
        check.assertEqual(article(lang, target), frozen[lang])
        for content in (before, frozen[lang]):
            check.assertIn(f'href="{source_url}"'.encode(), content)
            check.assertNotIn(b"Nota privada", content)
        check.assertTrue(any(elements(screen, "a", href=url)))
        verdict, = elements(screen, id="dictamen-P30")
        check.assertIn(f"#{signed}", verdict)
        result, = elements(screen, id="resultado-P31")
        check.assertIn("Menor coste A" if lang == "es" else "Lowest cost A", result)
        for value in (finding_url, "Ariel", name, "Atlas", "Vega", "R18"):
            check.assertIn(value, page)
        for code in ("P30", "P31"):
            check.assertIn(target + "#resultado-" + code, page)
            check.assertIn(f'id="resultado-{code}"', page)
            card, = elements(screen, id="resultado-" + code)
            for evidence in ("E123", "E124", "E125", "TAB", "OUT"):
                block, = elements(screen, id="evidencia-" + evidence)
                used = (code, evidence) not in (("P30", "E123"), ("P31", "OUT"))
                check.assertEqual(any(elements(card, "a", href="#evidencia-" + evidence)), used)
                check.assertEqual(any(elements(block, "a", href="#resultado-" + code)), used)
                check.assertEqual(any(elements(block, "a", href=source_url)), evidence == "E124")
        for value in (url, "P30 · V5", "E125 v1", "TAB v5", "OUT v2", "340 / 4 = 85",
                      "340 / 2 = 170", "320 EUR", f"#{signed}", base["article"]["source"]):
            check.assertIn(value, page)
        for private in ("assessment", "session_id", "manifest_sha256", "H501", "L403", "Ada", "Nota privada"):
            check.assertNotIn(private, page)
    check_download_legend(target, previous=url)
    check_download_legend(url)
    for fmt, data in downloads.items():
        if fmt in ("md", "tex", "json"):
            check.assertIn(b"[P]", data)
            check.assertNotIn(b"Resultado provisional", data)
        check.assertEqual(read(url + "descarga/" + fmt + "/"), data)
        check.assertEqual(read(url + "descarga/" + fmt + "/?edition=1.1", "en"), data)
        path = target + "descarga/" + fmt + "/"
        response = web.get(path, HTTP_ACCEPT_LANGUAGE="en")
        check.assertEqual((response.status_code, response["Content-Language"], response["Content-Type"]),
                          (200, "es", descargas.TYPES[fmt]))
        check.assertEqual(response.content, files[fmt])
        check.assertEqual(web.head(path)["Content-Disposition"],
                          f'attachment; filename="la-horda-1.1-{uid[:12]}.{fmt}"')
        check.assertEqual(web.get(path.replace(key, "0" * 32)).status_code, 404)
        visible = files[fmt]
        if unicode_credit and fmt == "pdf":
            visible = subprocess.run(["/usr/bin/pdftotext", "-", "-"], input=visible,
                                     capture_output=True, check=True, timeout=6).stdout
        if unicode_credit and fmt == "pdf":
            check.assertIn("".join((name + " · Ariel").split()), "".join(visible.decode().split()))
        else:
            check.assertIn(name.encode(), visible)
        for value in (uid, "Ariel", "Atlas", "Vega", "R18", "V5", "E125", "340 / 4 = 85"):
            check.assertIn(value.encode(), visible)
        if fmt in ("md", "pdf", "tex"):
            check.assertNotIn(b"[P]", visible)
            check.assertEqual(visible.count(b"Resultado provisional"), 3)
        else:
            check.assertIn(b"[P]", visible)
        for value in ("Nota privada", "H501", "L403", "tracking", "agent_id", "session", "datos/", "240 EUR", "manifest_sha256"):
            check.assertNotIn(value.encode(), visible)
    check.assertEqual((doc["previous"], doc["edition"], doc["version"]), (edition, uid, "1.1"))
    check.assertEqual([c["label"] for c in doc["credits"]], ["Atlas", "Luna · Vega", name + " · Ariel"])
    if Path("/usr/bin/pdftotext").is_file():
        result = subprocess.run(["/usr/bin/pdftotext", "-", "-"], input=files["pdf"],
                                capture_output=True, check=True, timeout=6)
        check.assertIn("".join((name + " · Ariel").split()), "".join(result.stdout.decode().split()))
        for label in ("Luna · Vega", "Atlas", "Hallazgo", "Edición 1.1"):
            check.assertIn(label, result.stdout.decode())
    check.assertEqual(doc["finding"]["id"], str(finding.pk))
    check.assertEqual(doc["finding"]["destinations"], ["P30", "P31"])
    check.assertEqual([c["role"] for c in doc["credits"]], ["original", "objection", "observation"])
    check.assertEqual([c["status"] for c in doc["claims"]], ["confirmed", "[P]"])
    check.assertEqual(fixed["presentation"], descargas.PRESENTATION)
    check.assertEqual(doc["presentation"], fixed["presentation"])
    # El corte de cada respaldo debe ser la firma de V5 incluso si se recalcula la huella.
    signature = timeline(key, event_id=event).get(kind="closure.verdict", sequence=signed)
    check.assertEqual((doc["cut"], fixed["cut"]), (signature.sequence, signature.sequence))
    period = f"{fixed['valid_from']} – {fixed['valid_until']}"
    check_printed_support(doc, files)
    for claim in doc["claims"]:
        check.assertEqual([link["code"] for link in claim["support"]], claim["evidence"])
        for link in claim["support"]:
            check.assertEqual((link["cut"], link["period"]), (signed, period))
            entry, = [item for item in doc["inventory"] if item["code"] == link["code"]]
            check.assertEqual(link["version"], entry["version"])
            check.assertEqual((link["field"], link["unit"]), descargas.FIELDS[entry["code"]])
    with ZipFile(BytesIO(files["zip"])) as archive:
        index = json.loads(archive.read("inventario.json"))
        check.assertEqual([item["support"] for item in index["claims"]],
                          [item["support"] for item in doc["claims"]])
    for changes in (dict(cut=signed - 1), dict(cut=signed - 1, verdict=signed - 1)):
        content = {k: v for k, v in fixed.items() if k != "edition"}
        content.update(changes)
        wrong = dict(content, edition=digest(encode(content)))
        for fmt in descargas.TYPES:
            with check.assertRaisesRegex(ValueError, "corte"):
                descargas.revised_download(project, wrong, fmt)
    # La vista de evidencias y los cinco formatos deben rechazar la misma
    # revisión sin crédito de objeción aun con un dictamen y una huella válidos.
    content = {k: v for k, v in fixed.items() if k != "edition"}
    content["credits"] = [item for item in fixed["credits"] if item["role"] != "objection"]
    missing = dict(content, edition=digest(encode(content)))
    for fmt in descargas.TYPES:
        with check.assertRaisesRegex(ValueError, "límites y objeciones"):
            descargas.revised_download(project, missing, fmt)
    with check.assertRaisesRegex(ValueError, "límites y objeciones"):
        descargas.revised_document(project, missing)
    check.assertNotIn("presentation", json.loads(downloads["json"]))
    check_quoted_marker(project, fixed)
    for invalid in (None, 2.0, "2", 99):
        content = {k: v for k, v in fixed.items() if k != "edition"}
        content["presentation"] = invalid
        with check.assertRaisesRegex(ValueError, "presentación"):
            descargas.revised_download(project, dict(content, edition=digest(encode(content))), "json")
    check.assertTrue(all(item["file"] is None for item in doc["inventory"]))
    check.assertEqual([(e["code"], e["version"]) for e in doc["inventory"]],
                      [("E123", "4"), ("E124", "4"), ("E125", "1"), ("TAB", "5"), ("OUT", "2")])
    check_package(files, target, "1.1", {})
    check.assertEqual(synthesis(key, edition), base["article"])
    check.assertEqual(dictamen.state(*args, until=base["cited"]), first)
    # La observación se acredita en 1.1. Una evaluación posterior enlaza
    # su propia evidencia sin cambiar la nota de R18 ni las ediciones.
    observation = sample_review(key, event, uid, finding.sequence, author="Ariel", skill="document_review")
    observation.update(reason="Se contrastó el pasaje citado.", grades=dict.fromkeys(observation["grades"], 3))
    with check.assertRaises(ValueError):
        record(*args, **dict(observation, edition=edition))
    evaluated = record(*args, **observation)
    observed = contribuciones.impact(project, canales.public_tracking(key, receipt["tracking_id"]))
    only, = observed["citations"]
    check.assertEqual((only["edition"], only["credits"]), (uid, {finding.sequence: []}))
    check.assertEqual(observed["selected"][0]["quality"][0]["sequence"], evaluated)
    tracking = read(receipt["tracking_url"]).decode()
    check.assertIn(f'id="evaluacion-{evaluated}"', tracking)
    check.assertIn(f'{target}#resultado-P30">Cálculo corregido · P30 V5', tracking)
    check.assertIn("3,0 sobre 5", tracking)
    check.assertNotIn("4,7 sobre 5", tracking)
    check.assertNotIn("3,0 sobre 5", read(tracking_link).decode())
    check.assertNotIn("3,0 sobre 5", read(duplicate["tracking_url"]).decode())
    check.assertEqual(article("es", target), frozen["es"])
    canales.post(*args, session=finder, request_id="despues", kind="message",
                 body="¿Cuál es el siguiente periodo de la comparación?")
    after = read(tracking_link).decode()
    check.assertIn("Hay intervenciones posteriores en P30", after)
    check.assertIn("Edición 1.1 · 1 de 2 preguntas con dictamen confirmado", after)
    check.assertIn("Investigación actual · 0 de 2 con dictamen vigente", after)
    check.assertEqual(after.count("4,7 sobre 5"), 1)
    check_history(project, base, url, signed_fields, downloads, hashes)
    if unicode_credit:
        stored = timeline(key, event_id=project.root_id).get(kind="trial.revision_pdf", data__edition=uid)
        check.assertEqual(stored.data, dict(saved_pdf(doc, files["pdf"]), edition=uid))
        check.assertNotEqual(uid, historical)
        check.assertNotEqual(hashes["pdf"], stored.data["sha256"])
        check_stored_pdf(lambda fmt: descargas.revised_download(project, fixed, fmt), files["pdf"])
    return project, base, fixed, downloads, files


def check_edition_isolation(project, base, fixed, downloads, files):
    """Un PDF de una edición no entra en el ZIP ni en la descarga suelta de la otra."""
    from servidor.conocimiento import descargas
    from servidor.investigacion.acciones import append, editing, timeline

    previous = descargas._public(base)
    current = descargas.revised_document(project, fixed)
    for doc, foreign in ((current, saved_pdf(previous, downloads["pdf"])),
                         (previous, saved_pdf(current, files["pdf"]))):
        for alternate in (foreign, dict(foreign, edition=doc["edition"])):
            for fmt in ("pdf", "zip"):
                with check.assertRaisesRegex(ValueError, "PDF", msg=(doc["version"], fmt)):
                    descargas._download(doc, fmt, alternate)
    # Contenido correcto con la marca de la otra edición.
    own = saved_pdf(current, files["pdf"])
    check.assertEqual(descargas._download(current, "pdf", own), files["pdf"])
    for fmt in ("pdf", "zip"):
        with check.assertRaisesRegex(ValueError, "PDF"):
            descargas._download(current, fmt, dict(own, edition=base["edition"]))
    for current_files, other in ((downloads, fixed), (files, base)):
        with ZipFile(BytesIO(current_files["zip"])) as archive:
            for name in archive.namelist():
                data = archive.read(name)
                if name == "sintesis.json":
                    doc = json.loads(data)
                    check.assertEqual(doc.pop("previous", None), base["edition"] if current_files is files else None)
                    data = encode(doc)
                check.assertNotIn(other["edition"].encode(), data, name)

    # Solo en la base desechable de este caso. Confirmar antes de reconectar.
    saved = dict(own, edition=fixed["edition"])
    for batch in ((saved, saved), (dict(saved, note="Copia de ensayo"),)):
        with editing(project.pk) as locked:
            for data in batch:
                append(locked, project.root_id, kind="trial.revision_pdf", actor_id="Atlas",
                       reason="Reintento de la misma edición", data=data)
        connection.close()
        for fmt in ("pdf", "zip"):
            check.assertEqual(descargas.revised_download(project, fixed, fmt), files[fmt])
    rows = timeline(project.pk)
    last = rows.last()
    for altered in (saved_pdf(previous, downloads["pdf"]), dict(own, data="YWJj"),
                    dict(own, content="0" * 64), dict(own, sha256="0" * 64)):
        with editing(project.pk) as locked:
            append(locked, project.root_id, kind="trial.revision_pdf", actor_id="Atlas",
                   reason="PDF incompatible con la edición", data=dict(altered, edition=fixed["edition"]))
            for fmt in descargas.TYPES:
                if fmt in ("pdf", "zip"):
                    with check.assertRaisesRegex(ValueError, "PDF almacenado", msg=fmt):
                        descargas.revised_download(project, fixed, fmt)
                else:
                    check.assertEqual(descargas.revised_download(project, fixed, fmt), files[fmt], fmt)
            transaction.set_rollback(True)
    check.assertEqual(rows.last(), last)
    for fmt, blob in files.items():
        check.assertEqual(descargas.revised_download(project, fixed, fmt), blob, fmt)
    for fmt, blob in downloads.items():
        check.assertEqual(descargas.download(base, fmt), blob, fmt)


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    _, user = administrator()
    unicode_credit = sys.argv[2:] == ["unicode"]
    check_edition_isolation(*exercise(user, unicode_credit=unicode_credit, workshop=not unicode_credit))
    print("P30 V5 · Edición 1.1 · 1.0 intacta")
