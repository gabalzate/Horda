"""T042, T044 y T045. La interfaz cambia de idioma y la descarga conserva la cita."""
from base64 import b64encode
from copy import deepcopy
import csv
from dataclasses import replace
from io import BytesIO, StringIO
import json
from pathlib import Path
import re
import sys
from unittest.mock import patch
from zipfile import ZipFile

from django.db import transaction
from django.test.html import parse_html

from kit.nucleo.paquetes import digest, encode
from pruebas import correccion_case
from pruebas.idioma_case import elements
from pruebas.portal_case import check, client, setup
from pruebas.round_case import sample_admin


def check_downloads(screen, path, lang, snapshots):
    """Seguir los enlaces de la 1.0 tal como los recibió el lector."""
    from servidor.conocimiento import descargas

    web = client()
    edition = path.rstrip("/").split("/")[-1]
    block, = elements(screen, id="descargas")
    check.assertIn("Descargar la edición 1.0 en español" if lang == "es" else
                   "Download edition 1.0 in Spanish", block)
    check.assertTrue(any(elements(block, "a", href="#documentos")))
    labels = {"pdf": "PDF", "md": "Markdown", "tex": "LaTeX", "json": "JSON",
              "zip": "Paquete de evidencias · ZIP" if lang == "es" else "Evidence package · ZIP"}
    for fmt, label in labels.items():
        link, = elements(block, "a", href=f"{path}descarga/{fmt}/")
        check.assertEqual(link.children, [label])
        attrs = dict(link.attributes)
        mime = descargas.TYPES[fmt]
        check.assertEqual((attrs["hreflang"], attrs["type"]), ("es", mime))
        response = web.get(attrs["href"], HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(response.status_code, 200)
        check.assertEqual((response["Content-Type"], response["Content-Language"]), (mime, "es"))
        check.assertEqual(response["X-Content-Type-Options"], "nosniff")
        check.assertEqual(response["Content-Disposition"], f'attachment; filename="la-horda-1.0-{edition[:12]}.{fmt}"')
        check.assertEqual(response.content, snapshots.setdefault(fmt, response.content), (lang, fmt))

    return check_historical_files(snapshots, path)["inventory"]


def check_historical_files(snapshots, path):
    return check_package(snapshots, path, "1.0")


def check_package(snapshots, path, version, csv=None):
    """Contrastar los bytes individuales y el inventario en el orden de publicación."""
    from servidor.conocimiento import descargas

    edition = path.rstrip("/").split("/")[-1]
    doc = json.loads(snapshots["json"])
    check.assertEqual((doc["url"], doc["edition"], doc["version"], doc["language"]), (path, edition, version, "es"))
    if csv is not None:
        check.assertEqual({e["code"]: e["file"] for e in doc["inventory"] if e["file"]}, csv)
    with ZipFile(BytesIO(snapshots["zip"])) as archive:
        inventory = json.loads(archive.read("inventario.json"))
        check.assertEqual((inventory["edition"], inventory["version"]), (edition, version))
        check.assertEqual(inventory["inventory"], doc["inventory"])
        hashes = {}
        for fmt in ("pdf", "json", "md", "tex"):
            name = "sintesis." + fmt
            check.assertEqual(archive.read(name), snapshots[fmt])
            hashes[name] = digest(snapshots[fmt])
        for entry in doc["inventory"]:
            if entry["file"]:
                name = entry["file"]
                check.assertNotIn(name, hashes)
                original_version, original_name, data = descargas._FILES[entry["code"]]
                check.assertEqual((entry["version"], name), (original_version, original_name))
                check.assertEqual(archive.read(name), data)
                hashes[name] = digest(data)
                check.assertEqual(entry["sha256"], hashes[name])
            else:
                check.assertNotIn("sha256", entry)
        check.assertEqual(archive.namelist(), [*hashes, "inventario.json"])
        check.assertEqual(inventory["sha256"], hashes)
    return inventory


def saved_pdf(document, binary):
    return dict(content=digest(encode(document)), sha256=digest(binary),
                data=b64encode(binary).decode("ascii"))


def check_isolated_editions(reference):
    """Solo el PDF y su entrada en el ZIP cambian al fijar el archivo de la 1.0."""
    from servidor.conocimiento import descargas

    def documents(pdf):
        return {fmt: descargas._download(reference, fmt, pdf) for fmt in descargas.TYPES}

    original = deepcopy(reference)
    binary = b"%PDF-1.4\n% Documento de ensayo 1.0\n%%EOF\n"
    stored = saved_pdf(reference, binary)
    plain, fixed = documents(None), documents(stored)
    check.assertEqual(fixed["pdf"], binary)
    check.assertEqual({fmt for fmt in plain if plain[fmt] != fixed[fmt]}, {"pdf", "zip"})
    a, b = [check_historical_files(files, reference["url"]) for files in (plain, fixed)]
    check.assertEqual(a["inventory"], b["inventory"])
    check.assertEqual({k for k, v in a["sha256"].items() if b["sha256"][k] != v}, {"sintesis.pdf"})

    newer = deepcopy(reference)
    uid = "2" * 64
    newer.update(edition=uid, version="1.1", url=f"/p/{reference['project']}/ediciones/{uid}/",
                 presentation=2)
    newer["credits"].append(dict(label="李 Bautista", role="observation"))
    for entry in newer["inventory"]:
        entry.update(file=None)
        entry.pop("sha256", None)
    newer["inventory"].append(dict(code="E125", version="1", excerpt="Extracto ficticio", file=None))
    linked = deepcopy(newer)
    linked.update(presentation=3, period="2026-01-01 – 2026-12-31", cut=7)
    for claim in linked["claims"]:
        claim["support"] = descargas.support(claim["evidence"], linked["inventory"],
                                             period=linked["period"], cut=linked["cut"])
    editions = [(reference, stored)]
    for revision in (newer, linked):
        alternate = descargas.prepare_pdf(revision, unicode_pdf=lambda *_: b"%PDF-1.4\n% Ensayo 1.1\n%%EOF")
        check.assertIsNotNone(alternate)
        for fmt in descargas.TYPES:
            check.assertTrue(descargas._download(revision, fmt, alternate))
        # Ni siquiera con la misma versión se heredan los permisos de la 1.0.
        for item in reference["inventory"]:
            if not item["file"]:
                continue
            for fields, error in (({"sha256": item["sha256"]}, "extracto"), (item, "edición")):
                leaked = deepcopy(revision)
                next(e for e in leaked["inventory"] if e["code"] == item["code"]).update(fields)
                for fmt in descargas.TYPES:
                    with check.assertRaisesRegex(ValueError, error):
                        descargas._download(leaked, fmt, alternate)
        # También entre dos presentaciones de la misma edición 1.1.
        for previous, pdf in editions:
            for doc, wrong in ((previous, alternate), (revision, pdf)):
                for fmt in ("pdf", "zip"):
                    with check.assertRaisesRegex(ValueError, "no corresponde"):
                        descargas._download(doc, fmt, wrong)
        editions.append((revision, alternate))
    check.assertEqual(documents(None), plain)
    check.assertEqual(documents(stored), fixed)
    check.assertEqual(reference, original)


def check_review_only(context, original, source, receipt, inputs):
    """Una recepción íntegra no concede por sí sola permiso para redistribuir."""
    from pruebas.replica_case import sample_packet
    from servidor.conocimiento import descargas
    from servidor.integridad.recepcion import checked_inputs

    edition = context["edition"]
    rows = {item.artifact_id: item for item in receipt.rows}
    for code in ("E124", "TAB", "OUT"):
        row = rows[code]
        check.assertEqual((row.availability, row.integrity, row.omission), ("available", "match", None))
        check.assertEqual(row.expected_sha256, digest(inputs[code]))
    # E124 es siempre extracto. TAB sí admite descarga y aquí solo se autoriza OUT.
    grant = descargas.approval(edition, "OUT", rows["OUT"].version, inputs["OUT"])
    selected = descargas.select_files(original, source, approved=frozenset({grant}))
    check.assertEqual(selected["accepted"], {"OUT": grant})
    # Otra recepción con los mismos archivos y evento, en otro proyecto.
    target = source["expected_target"]
    other = sample_packet("02", target["event_id"], "60", changes={"OUT": inputs["OUT"]})
    other_receipt, other_inputs = checked_inputs(**other)
    check.assertEqual(other_inputs, inputs)
    check.assertNotEqual(other_receipt.manifest_sha256, receipt.manifest_sha256)
    other_edition = dict(original=other["expected_target"], manifest_sha256=other_receipt.manifest_sha256,
                         edition=digest(other["raw"]))
    own_grants = frozenset(context["files"]["accepted"].values())
    check.assertEqual(descargas.select_files(other_edition, other, approved=own_grants)["accepted"], {})
    other_grant = descargas.approval(other_edition["edition"], "OUT", rows["OUT"].version, other_inputs["OUT"])
    foreign = descargas.select_files(other_edition, other, approved=frozenset({other_grant}))
    check.assertEqual(foreign["accepted"], {"OUT": other_grant})
    check.assertEqual(descargas.select_files(original, source, approved=frozenset({other_grant}))["accepted"], {})
    with check.assertRaisesRegex(ValueError, "autorización"):
        descargas._public(dict(context, files=dict(foreign, edition=edition)))
    restricted = dict(context, files=selected)
    copies = {fmt: descargas.download(restricted, fmt) for fmt in descargas.TYPES}
    path = f"/p/{context['project'].pk}/ediciones/{edition}/"
    inventory = check_package(copies, path, "1.0", {"OUT": "datos/resultado.csv"})
    for code in ("E124", "TAB"):
        entry, = (item for item in inventory["inventory"] if item["code"] == code)
        check.assertEqual(entry["version"], rows[code].version)
        check.assertTrue(entry["excerpt"])
        check.assertIsNone(entry["file"])
        check.assertNotIn("sha256", entry)
        check.assertNotIn(rows[code].expected_sha256.encode(), copies["json"])
    # Autorizar únicamente la tabla en la misma edición no arrastra el resultado.
    table = descargas.approval(edition, "TAB", rows["TAB"].version, inputs["TAB"])
    selection = descargas.select_files(original, source, approved=frozenset({table}))
    check.assertEqual(selection["accepted"], {"TAB": table})
    with ZipFile(BytesIO(descargas.download(dict(context, files=selection), "zip"))) as archive:
        check.assertEqual(archive.read("datos/tarifas.csv"), inputs["TAB"])
        check.assertNotIn("datos/resultado.csv", archive.namelist())
    # La aprobación de otras versiones tampoco vale para estos mismos bytes.
    shifted = frozenset(descargas.approval(edition, code, version, inputs[code])
                        for code, version in (("TAB", "5"), ("OUT", "2")))
    selection = descargas.select_files(original, source, approved=shifted)
    check.assertEqual(selection["accepted"], {})
    copies = {fmt: descargas.download(dict(context, files=selection), fmt) for fmt in descargas.TYPES}
    check_package(copies, path, "1.0", {})
    check.assertEqual(checked_inputs(**source), (receipt, inputs))


def check_received_versions(source, inputs):
    """El manifiesto recibido y el CSV autorizado deben citar la misma versión."""
    from pruebas import replica_case
    from servidor.conocimiento import descargas
    from servidor.integridad.recepcion import checked_inputs

    target = source["expected_target"]
    args = target["project_id"], target["event_id"]
    for code, version in (("TAB", "5"), ("OUT", "2")):
        document, files = replica_case.review_tariff(*args)
        for row in document["inputs"]:
            if row["artifact_id"] == code:
                row["version"] = version
        files = [replace(f, version=version) if f.artifact_id == code else f for f in files]
        with patch.object(replica_case, "review_tariff", return_value=(document, files)):
            changed = replica_case.sample_packet(*args, "60", changes={"OUT": inputs["OUT"]})
        receipt, data = checked_inputs(**changed)
        check.assertEqual(data, inputs)
        check.assertEqual([r.version for r in receipt.rows if r.artifact_id == code], [version])
        # Vincular la nueva edición al manifiesto cambiado para aislar el cotejo de versión.
        edition = digest(changed["raw"])
        original = dict(edition=edition, original=target, manifest_sha256=receipt.manifest_sha256)
        grant = descargas.approval(edition, code, descargas._FILES[code][0], data[code])
        with check.assertRaisesRegex(ValueError, "versión"):
            descargas.select_files(original, changed, approved=frozenset({grant}))


def check_file_permissions(context):
    """Los permisos de la primera edición no sirven en otra, ni siquiera por separado."""
    from servidor.conocimiento import descargas

    other = deepcopy(context)
    uid = "4" * 64
    other["edition"] = other["article"]["edition"] = other["files"]["edition"] = uid
    grants = context["files"]["accepted"]
    other["files"]["accepted"] = {}
    files = {fmt: descargas.download(other, fmt) for fmt in descargas.TYPES}
    check_package(files, f"/p/{context['project'].pk}/ediciones/{uid}/", "1.0", {})
    received = {code: digest(encode(dict(operation="receive", edition=uid, code=code, version=v,
                                        sha256=digest(data))))
                for code, (v, _, data) in descargas._FILES.items()}
    for accepted in (grants, {"TAB": grants["TAB"]}, {"OUT": grants["OUT"]}, received):
        other["files"]["accepted"] = accepted
        for fmt in descargas.TYPES:
            with check.assertRaisesRegex(ValueError, "autorización"):
                descargas.download(other, fmt)
    other["files"] = context["files"]
    for fmt in descargas.TYPES:
        with check.assertRaisesRegex(ValueError, "no corresponde a la edición"):
            descargas.download(other, fmt)

    doc = descargas._public(context)
    for fmt in descargas.TYPES:
        check.assertEqual(descargas._download(doc, fmt, None), descargas.download(context, fmt))
    for code, fields in (("TAB", dict(file="datos/resultado.csv")), ("OUT", dict(file="sintesis.json")),
                         ("TAB", dict(sha256="0" * 64)), ("TAB", dict(version="5")),
                         ("E123", dict(sha256=digest(b""))), ("OUT", dict(code="E123")),
                         ("OUT", {})):
        invalid = deepcopy(doc)
        item = next(row for row in invalid["inventory"] if row["code"] == code)
        if fields:
            item.update(fields)
        else:
            del item["sha256"]
        error = "extracto" if code == "E123" else "edición" if "code" in fields else "inventario"
        for fmt in descargas.TYPES:
            with check.assertRaisesRegex(ValueError, error):
                descargas._download(invalid, fmt, None)
    repeated = dict(doc, inventory=[*doc["inventory"], next(e for e in doc["inventory"] if e["file"])])
    for bad in (repeated, dict(doc, version="1.1")):
        with check.assertRaises(ValueError):
            descargas._download(bad, "zip", None)


def check_retries(project, events, edition, inputs, publish):
    """Un pasaje o una versión distintos de E124 no pueden sustituir la cita."""
    from pruebas import replica_case
    from servidor.investigacion.acciones import timeline

    args = project.pk, events["P30"]
    document, files = replica_case.review_tariff(*args)
    check.assertEqual(files[0].artifact_id, "E124")
    document["inputs"][0]["version"] = "5"
    files[0] = replace(files[0], version="5")
    with patch.object(replica_case, "review_tariff", return_value=(document, files)):
        updated = replica_case.sample_packet(*args, "60", changes={"OUT": inputs["OUT"]})
    manifest = json.loads(updated["raw"])["manifest"]
    for entries in (manifest["document"]["inputs"], manifest["inventory"]):
        check.assertEqual([item["version"] for item in entries if item["artifact_id"] == "E124"], ["5"])
    changed = replica_case.sample_packet(*args, "60", changes={
        "OUT": inputs["OUT"], "E124": inputs["E124"] + b"Otro periodo.\n"})
    last = timeline(project.pk).last().sequence
    for source in (updated, changed):
        with check.assertRaisesRegex(ValueError, "otra edición"):
            publish(project, events, edition, source=source)
        check.assertEqual(timeline(project.pk).last().sequence, last)


def check_initial_retry(project, events, edition, source, publish, *, historical):
    """La preferencia de una emisión nueva no cambia la cita que ya existe."""
    from servidor.conocimiento import descargas
    from servidor.conocimiento.publicacion import prepare_first_edition, published
    from servidor.integridad.correccion import read
    from servidor.investigacion.acciones import editing, timeline

    current = published(project, edition=edition)
    last = timeline(project.pk).last()
    files = {fmt: descargas.download(current, fmt) for fmt in descargas.TYPES}
    # Al reintentar no hay que disponer del generador que produjo el original.
    with patch.object(descargas, "prepare", side_effect=check.fail):
        publish(project, events, edition, source=source, historical=not historical)
    check.assertEqual(timeline(project.pk).last(), last)
    check.assertEqual(published(project, edition=edition), current)
    path = f"/p/{project.pk}/ediciones/{edition}/"
    check_historical_files(files, path)
    web = client()
    for fmt, data in files.items():
        for lang in ("es", "en"):
            response = web.get(path + f"descarga/{fmt}/", {"presentation": "2" if historical else "1"},
                               HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((response.status_code, response["Content-Language"]), (200, "es"))
            check.assertEqual(response.content, data, (fmt, lang))
    with editing(project.pk) as locked:
        original = read(project.pk, events["P30"], edition=edition)["original"]
        with check.assertRaisesRegex(ValueError, "otros datos o permisos"):
            prepare_first_edition(locked, original, source, approved=frozenset(), unicode_pdf=None)
    check.assertEqual(timeline(project.pk).last(), last)
    check.assertEqual(published(project, edition=edition), current)


def check_literal_marker(doc, literals):
    """Las citas, criterios y nombres con [P] siguen siendo texto en las dos ediciones nuevas."""
    from servidor.conocimiento import descargas

    sections = dict(descargas._sections(doc))
    check.assertEqual(sections["Comparación de tarifas"][1],
                      f"Resultado provisional · La comparación favorece a {doc['choice']} para este caso.")
    for item in doc["claims"]:
        title = f"{item['code']} · Pregunta v{item['question_version']}"
        if item["status"] == "[P]":
            check.assertIn("Resultado provisional · " + title, sections)
        else:
            check.assertIn(title + " · Respuesta " + item["answer"], sections)
    if doc.get("finding"):
        check.assertTrue(sections["Método y revisión"][-1].endswith(" · P30 V5 y P31 (Resultado provisional)"))
    files = {fmt: descargas.render(doc, fmt) for fmt in ("json", "md", "tex", "pdf")}
    check.assertEqual(json.loads(files["json"]), doc)
    for fmt in ("md", "tex", "pdf"):
        check.assertEqual(files[fmt].count(b"Resultado provisional"), 3 if doc.get("finding") else 2)
        check.assertEqual(files[fmt].count(b"[P]"), 0 if fmt == "md" else len(literals))
    for literal in literals:
        check.assertIn(descargas._markdown(literal).encode(), files["md"])
        check.assertIn(descargas._latex(literal).encode(), files["tex"])
        check.assertIn(literal.encode("cp1252"), files["pdf"])
    return files


def check_stored_pdf(fetch, stored):
    """Las dos descargas deben funcionar con los bytes fijados, sin un generador."""
    from servidor.conocimiento import descargas

    error = AssertionError("Se intentó regenerar el PDF")
    with (patch.object(descargas, "pdf", side_effect=error),
          patch.object(descargas, "prepare_pdf", side_effect=error),
          patch("subprocess.Popen", side_effect=error)):
        check.assertEqual(fetch("pdf"), stored)
        with ZipFile(BytesIO(fetch("zip"))) as archive:
            check.assertEqual(archive.read("sintesis.pdf"), stored)


def check_presentation_pdfs(context):
    """Comparar el texto de los generadores aunque falte el programa Unicode."""
    from servidor.conocimiento import descargas

    def unicode_pdf(doc, sections):
        seen.append((doc.get("presentation"), sections))
        return b"%PDF-1.4\n" + json.dumps(sections, ensure_ascii=False).encode() + b"\n%%EOF"

    sample = deepcopy(context)
    article, files = sample["article"], sample["files"]
    credit = article["credits"][0]
    # Los respaldos solo acompañan al formato vigente.
    supports = [claim.pop("support") for claim in article["claims"]]
    for expanded in (False, True):
        files.pop("pdf", None)
        article.pop("presentation", None)
        if expanded:
            article.update(descargas.presentation())
            for claim, links in zip(article["claims"], supports):
                claim["support"] = links
        seen = []
        credit["name"] = "Bautista"
        check.assertIsNone(descargas.prepare(sample, unicode_pdf=unicode_pdf))
        check.assertFalse(seen)
        simple = descargas.download(sample, "pdf")
        if expanded:
            titled = dict(descargas._public(sample), heading="Ω · Tarifas")
            with check.assertRaises(descargas.NeedsRenderer):
                descargas.render(titled, "pdf")
            check.assertIsNotNone(descargas.prepare_pdf(titled, unicode_pdf=unicode_pdf))
            check.assertEqual(seen.pop(), (titled["presentation"], list(descargas._sections(titled))))
        credit["name"] = "Ω Bautista" if expanded else "李 Bautista"
        doc = descargas._public(sample)
        with check.assertRaises(descargas.NeedsRenderer):
            descargas.render(doc, "pdf")
        with check.assertRaisesRegex(ValueError, "presentación"):
            descargas.prepare_pdf(dict(doc, presentation=descargas.PRESENTATION + 1), unicode_pdf=unicode_pdf)
        with check.assertRaisesRegex(ValueError, "incompleto"):
            descargas.prepare_pdf(doc, unicode_pdf=lambda *_: None)
        files["pdf"] = descargas.prepare(sample, unicode_pdf=unicode_pdf)
        check.assertEqual(seen, [(article.get("presentation"), list(descargas._sections(doc)))])
        binary = descargas.download(sample, "pdf")
        check.assertIn(credit["name"].encode(), binary)
        for pdf in (simple, binary):
            check.assertEqual(pdf.count(b"Resultado provisional"), 2 if expanded else 0)
            check.assertEqual(pdf.count(b"[P]"), 0 if expanded else 2)
        check_stored_pdf(lambda fmt: descargas.download(sample, fmt), binary)
    article.pop("presentation")
    for fmt in ("pdf", "zip"):
        with check.assertRaisesRegex(ValueError, "no corresponde"):
            descargas.download(sample, fmt)


def check_presentation_record(current, files):
    """No deducir la presentación del idioma, la fecha ni una marca desconocida."""
    from datetime import timedelta
    from django.utils import timezone, translation
    from servidor.conocimiento import descargas

    stamp = {"presentation": descargas.PRESENTATION}
    check.assertEqual(descargas.presentation(), stamp)
    check.assertEqual(descargas.presentation({}), {})
    check.assertEqual(descargas.presentation(stamp), stamp)
    for value in (descargas.PRESENTATION + 1, 0, -1, False, 2.0, "2", None, [2], {"version": 2}):
        with check.assertRaisesRegex(ValueError, "presentación"):
            descargas.presentation(dict(presentation=value))
    original = deepcopy(current["article"])
    later = timezone.now() + timedelta(days=400)
    for lang in ("en", "es"):
        with translation.override(lang), patch.object(timezone, "now", return_value=later):
            for fmt, blob in files.items():
                check.assertEqual(descargas.download(current, fmt), blob, (lang, fmt))
    check.assertEqual(current["article"], original)


def check_support_links(current, files):
    """T044 y T045. Cada afirmación descargable enlaza documento, campo, periodo, unidad y corte."""
    from servidor.conocimiento import descargas

    data = json.loads(files["json"])
    inventory = {entry["code"]: entry for entry in data["inventory"]}
    from pruebas.informe_unicode import local_text
    from servidor.investigacion.acciones import timeline

    citation = timeline(current["project"].pk).get(kind="correction.edition", data__edition=current["edition"])
    check.assertEqual(data["cut"], citation.sequence)
    check.assertLess(citation.sequence, current["cited"])
    check.assertGreater(files["pdf"].count(b"/Type /Page "), 1)
    complete = local_text(files["pdf"])
    check.assertIn("Créditos de la edición".encode(), complete)
    check.assertIn("cláusula 1".encode(), complete)
    first, second, *_ = re.findall(rb"/Contents [0-9]+ 0 R", files["pdf"])
    with check.assertRaisesRegex(ValueError, "Lectura imposible"):
        local_text(files["pdf"].replace(second, first, 1))
    cuts = set()
    for claim in data["claims"]:
        links = claim["support"]
        check.assertEqual([link["code"] for link in links], claim["evidence"])
        for link in links:
            check.assertEqual(set(link), {"code", "version", "field", "unit", "period", "cut"})
            check.assertEqual(link["version"], inventory[link["code"]]["version"])
            check.assertEqual((link["field"], link["unit"]), descargas.FIELDS[link["code"]])
            check.assertEqual(link["period"], str(current["article"]["study"]))
            check.assertIs(type(link["cut"]), int)
            cuts.add(link["cut"])
            document = inventory[link["code"]]["file"] or "solo extracto"
            line = f"Respaldo · {link['code']} versión {link['version']} · {document}"
            check.assertIn(line.encode(), files["tex"])
            check.assertIn(line.encode("cp1252"), files["pdf"])
            check.assertIn(f"corte \\#{link['cut']}".encode(), files["tex"])
    # Un único corte por edición, anterior a la publicación citada.
    check.assertEqual(cuts, {citation.sequence})
    wrong = deepcopy(current)
    for claim in wrong["article"]["claims"]:
        for link in claim["support"]:
            link["cut"] = citation.sequence - 1
    for fmt in descargas.TYPES:
        with check.assertRaisesRegex(ValueError, "respaldo"):
            descargas.download(wrong, fmt)
    check.assertIn(b"Respaldo", files["md"])
    # Los respaldos no sustituyen límites, disenso ni objeción.
    # El PDF parte las líneas largas. Allí solo se buscan inicios de párrafo.
    for fmt, kept in (("md", (b"No acreditan la validez", b"Vega prefiere A", b"R18")),
                      ("tex", (b"No acreditan la validez", b"Vega prefiere A", b"R18")),
                      ("pdf", (b"Vega prefiere A", b"R18"))):
        for text in kept:
            check.assertIn(text, files[fmt], (fmt, text))
    check.assertEqual(files["pdf"].count(b"/Type /Page "), files["pdf"].count(b"/Contents "))
    with ZipFile(BytesIO(files["zip"])) as archive:
        listing = json.loads(archive.read("inventario.json"))
    check.assertEqual(listing["claims"], [dict(code=c["code"], status=c["status"], support=c["support"])
                                          for c in data["claims"]])

    doc = descargas._public(current)
    # El generador alternativo tampoco debe recibir un documento que
    # sobrepasa las veinte páginas, aunque la primera línea requiera Unicode.
    for title in ("Tarifas", "Ω · Tarifas"):
        long = dict(doc, heading=title, limit="Límite del ensayo. " * 4500)
        with check.assertRaisesRegex(ValueError, "excede las páginas"):
            descargas.render(long, "pdf")
        with check.assertRaisesRegex(ValueError, "excede las páginas"):
            descargas.prepare_pdf(long, unicode_pdf=check.fail)
    changes = (lambda c: c.pop("support"), lambda c: c["support"].pop(),
               lambda c: c["support"].reverse(), lambda c: c["support"][0].update(version="9"),
               lambda c: c["support"][0].update(cut=0), lambda c: c["support"][0].update(cut=True),
               lambda c: c["support"][0].update(unit=" "), lambda c: c["support"][0].update(unit="kg"),
               lambda c: c["support"][0].update(period="2029"),
               lambda c: c["support"][0].pop("period"),
               lambda c: c["support"][0].update(extra="x"), lambda c: c["support"][0].update(field="a\nb"))
    for change in changes:
        broken = deepcopy(doc)
        change(broken["claims"][0])
        for fmt in ("json", "md", "tex", "pdf"):
            with check.assertRaisesRegex(ValueError, "espaldo"):
                descargas.render(broken, fmt)
    for change in (dict(limit=" "), dict(dissent=""), dict(credits=[doc["credits"][0]])):
        with check.assertRaisesRegex(ValueError, "límites y objeciones"):
            descargas.render(dict(doc, **change), "json")
    # Un respaldo no puede aparecer en una edición de otro formato.
    legacy = dict(doc)
    legacy.pop("presentation")
    for variant in (legacy, dict(doc, presentation=2)):
        with check.assertRaisesRegex(ValueError, "no corresponde al formato"):
            descargas.render(variant, "md")

    # El inventario es común a ambas afirmaciones. Solo P31 cita E123.
    repeated = deepcopy(doc)
    entry = next(e for e in repeated["inventory"] if e["code"] == "E123")
    repeated["inventory"].append(dict(entry, version="5"))
    incomplete = deepcopy(doc)
    del incomplete["inventory"][0]["version"]
    for fmt in descargas.TYPES:
        for invalid in (repeated, incomplete):
            with check.assertRaisesRegex(ValueError, "ambiguo"):
                descargas._download(invalid, fmt, None)
    for version in (True, 1, None, "", " ", "4\n5"):
        broken = deepcopy(doc)
        next(e for e in broken["inventory"] if e["code"] == "E123")["version"] = version
        for claim in broken["claims"]:
            for link in claim["support"]:
                if link["code"] == "E123":
                    link["version"] = version
            with check.assertRaisesRegex(ValueError, "ambiguo"):
                descargas.support(claim["evidence"], broken["inventory"], period=doc["period"], cut=doc["cut"])
        for fmt in descargas.TYPES:
            with check.assertRaisesRegex(ValueError, "ambiguo"):
                descargas._download(broken, fmt, None)


def issue_as_v2():
    """Simular solo el formato que se elegía al emitir una edición anterior."""
    from servidor.conocimiento import descargas

    current = descargas.presentation

    def previous(record=None):
        return {"presentation": 2} if record is None else current(record)

    return patch.object(descargas, "presentation", previous)


def check_new_edition(project, events, edition, source, publish):
    """Emitir una primera edición nueva en una rama descartable del ensayo."""
    from servidor.conocimiento import descargas
    from servidor.conocimiento.publicacion import published

    # Reintentar una edición del formato intermedio con la selección actual.
    with transaction.atomic():
        with issue_as_v2():
            publish(project, events, edition, source=source, historical=False)
        article = published(project, edition=edition)["article"]
        check.assertEqual(article["presentation"], 2)
        check.assertFalse(any("support" in c for c in article["claims"]))
        check_initial_retry(project, events, edition, source, publish, historical=False)
        transaction.set_rollback(True)

    with transaction.atomic():
        publish(project, events, edition, source=source, historical=False)
        check_initial_retry(project, events, edition, source, publish, historical=False)
        current = published(project, edition=edition)
        check.assertEqual(current["article"]["presentation"], descargas.PRESENTATION)
        files = {fmt: descargas.download(current, fmt) for fmt in descargas.TYPES}
        check_presentation_record(current, files)
        marked = check_status_markers(descargas._public(current))
        for fmt in ("json", "md", "tex"):
            check.assertEqual(marked[fmt], files[fmt], fmt)
        check_original_states(current)
        data = json.loads(files["json"])
        check.assertEqual([claim["status"] for claim in data["claims"]], ["confirmed", "[P]"])
        with ZipFile(BytesIO(files["zip"])) as archive:
            for fmt in ("md", "tex", "pdf"):
                check.assertEqual(archive.read("sintesis." + fmt), files[fmt])
                check.assertEqual(files[fmt].count(b"Resultado provisional"), 2)
                check.assertNotIn(b"[P]", files[fmt])
                check.assertIn(b"240 / 4 = 60", files[fmt])
            check.assertEqual(archive.read("sintesis.json"), files["json"])
        check_presentation_pdfs(current)
        quoted = deepcopy(current)
        article = quoted["article"]
        passage = next(e for e in article["evidence"] if e["code"] == "E123")
        passage["passage"] = "Cláusula 1. [P] Se facturan 80 EUR por hora."
        article["claims"][0]["criterion"] = "[P] Cita textual del criterio de P30"
        objection = next(c for c in article["credits"] if c["role"] == "objection")
        objection["name"] = "[P]"
        literals = [passage["passage"], article["claims"][0]["criterion"], "[P] · " + objection["alias"]]
        rendered = check_literal_marker(descargas._public(quoted), literals)
        with ZipFile(BytesIO(descargas.download(quoted, "zip"))) as archive:
            for fmt, blob in rendered.items():
                check.assertEqual(descargas.download(quoted, fmt), blob)
                check.assertEqual(archive.read("sintesis." + fmt), blob)
        check_support_links(current, files)
        for value in (1, None, "2", 2.0, True, descargas.PRESENTATION + 1):
            current["article"]["presentation"] = value
            for fmt in descargas.TYPES:
                with check.assertRaisesRegex(ValueError, "presentación"):
                    descargas.download(current, fmt)
        transaction.set_rollback(True)
    check.assertIsNone(published(project, edition=edition))


def check_room_export(project, address, publication, other):
    """T044 y T045. Leer la sala publicada por el anfitrión sin sustituir la recuperación."""
    from pruebas.informe_unicode import pdf_text
    from servidor.conocimiento import descargas, publicacion

    uid, cut = publication.data["edition"], publication.sequence
    check.assertIsNone(descargas.room_download(project, "zip", until=cut - 1))
    check.assertIsNone(descargas.room_download(other, "zip", edition=uid))
    check.assertIsNone(descargas.room_download(project, "zip", edition="0" * 64))
    saved = publicacion.room_synthesis(project, edition=uid, until=cut)
    article = saved["article"]
    files = {fmt: descargas.room_download(project, fmt, edition=uid, until=cut) for fmt in descargas.TYPES}
    check_package(files, address, "1.0", csv={})
    doc = json.loads(files["json"])
    check.assertEqual(doc, descargas.room_document(project, saved))
    # P1 se publicó por primera vez con el rótulo completo de provisionalidad.
    check.assertEqual(doc["presentation"], 2)
    check.assertNotIn("presentation", article)
    check.assertNotIn("pdf", saved)
    for fmt in ("md", "tex", "pdf"):
        check.assertEqual(files[fmt], descargas.render(dict(doc, presentation=2), fmt))
    for version in (None, 2, 3, 99):
        variant = dict(article)
        variant.pop("presentation", None)
        if version is not None:
            variant["presentation"] = version
        snapshot = dict(saved, article=variant, edition=digest(encode(variant)))
        if version in (3, 99):
            with check.assertRaisesRegex(ValueError, "presentación"):
                descargas.room_document(project, snapshot)
        else:
            check.assertEqual(descargas.room_document(project, snapshot)["presentation"], 2)
    claim, = doc["claims"]
    check.assertEqual((claim["code"], claim["status"], claim["formula"]),
                      ("P1", "[P]", publication.data["agreement"]))
    check.assertEqual(doc["verdict"], article["verdict"])
    ref = article["refutation"]
    check.assertIs(doc["independent"], False)
    check.assertIn(ref["claim"], doc["method"])
    check.assertIn(ref["reply"], doc["dissent"])
    check.assertIn("Sin dictamen independiente", doc["review"])
    check.assertIn("Atlas", doc["review"])
    check.assertIn("Sol", doc["review"])
    check.assertIn("Sede Norte", doc["review"])
    check.assertIn("Nadir", doc["review"])
    with check.assertRaisesRegex(ValueError, "refutación"):
        descargas.room_document(project, dict(saved, agreement="12 EUR / 1 h = 12 EUR/h · 2029"))
    for change in (dict(independent=True), dict(independent=0), dict(target=ref["objection"]),
                   dict(reply_source=ref["claim_source"]),
                   dict(objection=article["cut"]), dict(reply=ref["claim"])):
        broken = dict(article, refutation=dict(ref, **change))
        with check.assertRaisesRegex(ValueError, "refutación"):
            descargas.room_document(project, dict(saved, article=broken, edition=digest(encode(broken))))
    check.assertEqual(claim["evidence"], [entry["code"] for entry in doc["inventory"]])
    check.assertEqual([dict(source=i["source"], citation=i["citation"], passage=i["excerpt"])
                       for i in doc["inventory"]], article["evidence"])
    check.assertEqual([credit["role"] for credit in doc["credits"]], ["original", "objection"])
    check.assertNotIn(b"Resultado provisional", files["json"])
    for fmt in ("md", "tex", "pdf"):
        check.assertEqual(files[fmt].count(b"Resultado provisional"), 2)
        content = pdf_text(files[fmt]) if fmt == "pdf" else files[fmt]
        for expected in (b"12 EUR / 2 h = 6 EUR/h", b"2029", b"solo extracto", b"Nube", b"Refutaci", uid.encode(),
                         b"Sin dictamen independiente", b"Si un turno dura una hora", b"El anexo de H04"):
            check.assertIn(expected, content, (fmt, expected))
    for fmt, data in files.items():
        for absent in ("P30", "P31", "E124", "Comparaci", article["receipt"], "/seguimiento/",
                       "session_id", "delivery_id", "reservation_id", "run_id"):
            check.assertNotIn(absent.encode(), data, (fmt, absent))
    check.assertEqual(descargas.room_download(project, "zip"), files["zip"])

    # Aislar la proyección sin importes. Este documento no se publica.
    reduced = {k: v for k, v in article.items() if k not in ("price", "hours", "hourly")}
    sample = dict(saved, article=reduced, edition=digest(encode(reduced)))
    standalone = descargas.room_document(project, sample)
    check.assertEqual(list(descargas._sections(standalone)), list(descargas._sections(doc)))
    # Un acuerdo cualitativo usa los mismos cinco formatos, sin la comparación de tarifas.
    previous = dict(reduced)
    previous.pop("refutation")
    for source in (previous, article):
        invalid = ["Sol", {}, *(dict(source["contributor"], alias=value)
                                for value in (42, " ", "Sol\0", "S" * 2049))]
        if "refutation" in source:
            invalid.extend([dict(alias="Sol"), dict(alias="Sol", name=12)])
        for contributor in invalid:
            broken = dict(source, contributor=contributor)
            with check.assertRaisesRegex(ValueError, "Crédito"):
                descargas.room_document(project, dict(saved, article=broken, edition=digest(encode(broken))))
    qualitative = dict(previous, discarded="el primer recuento", pending="la asistencia",
                       evidence=[dict(source="acta", citation="Acta de sala", passage="Dos lecturas coinciden.")])
    document = descargas.room_document(project, dict(saved, article=qualitative, edition=digest(encode(qualitative)),
                                                     agreement="Dos lecturas coinciden"))
    for fmt in descargas.TYPES:
        content = descargas._download(document, fmt, None)
        check.assertIn(b"Dos lecturas coinciden", content)
        check.assertNotIn(b"EUR", content)
    first = article["evidence"][0]
    for change in (dict(confirmed=True), dict(simulated=False), dict(project=other.pk), dict(validation=None),
                   dict(verdict=article["verdict"].replace(project.pk, other.pk)), dict(reviewer="Nube"),
                   dict(pending="Resuelta"), dict(evidence=article["evidence"][::-1]),
                   dict(validation=ref["objection"]), dict(period=2030), dict(hourly=12),
                   dict(evidence=[first, dict(article["evidence"][1], passage="Una hora por turno.")]),
                   dict(evidence=[]), dict(evidence=["S1"]), dict(evidence=[first, first]), dict(credits=[])):
        broken = dict(article, **change)
        with check.assertRaises(ValueError):
            descargas.room_document(project, dict(saved, article=broken, edition=digest(encode(broken))))
    for broken in (dict(saved, edition="0" * 64), dict(saved, agreement=None), dict(saved, agreement="  ")):
        with check.assertRaises(ValueError):
            descargas.room_document(project, broken)
    return files["zip"]


def check_absent_tools(context):
    """Separar la lectura del documento de la entrega de bytes fijados."""
    from servidor.conocimiento import descargas
    from pruebas import informe_unicode

    fake = b"%PDF-1.4\n% Ensayo 1.1\n%%EOF\n"
    copy = deepcopy(context)
    copy["files"].pop("pdf", None)
    credit = copy["article"]["credits"][0]
    credit["name"] = "李 Bautista"

    with patch.object(informe_unicode, "renderer", return_value=None):
        with check.assertRaisesRegex(ValueError, "WeasyPrint"):
            descargas.prepare(copy, unicode_pdf=informe_unicode.render_pdf)
        check.assertNotIn("pdf", copy["files"])

    plain = deepcopy(context)
    plain["files"].pop("pdf", None)
    plain["article"]["credits"][0]["name"] = "W" * 70
    page = descargas.download(plain, "pdf")
    spaced = descargas.render(dict(descargas._public(plain), heading="Río  Ámbar"), "pdf")
    check.assertIn("Río  Ámbar".encode(), informe_unicode.local_text(spaced))
    with patch.object(informe_unicode, "reader", return_value=None):
        check.assertIn("Río Ámbar".encode(), informe_unicode.pdf_text(spaced))
        text = informe_unicode.pdf_text(page)
        check.assertIn(b"240 / 4 = 60", text)
        check.assertIn(b"W" * 70, b"".join(text.split()))
        for invalid in (page.replace(b"ENSAYO LOCAL", br"\303YO LOCAL", 1),
                        page.replace(b"ENSAYO LOCAL", b"\x81NSAYO LOCAL", 1),
                        fake, b"20 700 Td (texto) Tj", page.replace(b") Tj ET", b")    ET", 1),
                        page.replace(b"(ENSAYO LOCAL)", b"()            ", 1),
                        page.replace(b"(ENSAYO LOCAL)", b"(            )", 1)):
            with check.assertRaisesRegex(ValueError, "Lectura imposible"):
                informe_unicode.pdf_text(invalid)
    if informe_unicode.reader():
        check.assertIn("Río Ámbar".encode(), informe_unicode.pdf_text(spaced))
        external = informe_unicode.pdf_text(page)
        for fragment in (b"240 / 4 = 60", b"ENSAYO LOCAL", b"W" * 70):
            for reading in (text, external):
                check.assertIn(b"".join(fragment.split()), b"".join(reading.split()))

    # Sin renderizador se fija un PDF de ensayo y se comprueba su entrega.
    stored = descargas.prepare(copy, unicode_pdf=lambda *_: fake)
    check.assertEqual(stored["sha256"], digest(fake))
    copy["files"]["pdf"] = stored
    binary = descargas.download(copy, "pdf")
    check.assertEqual(binary, fake)
    with ZipFile(BytesIO(descargas.download(copy, "zip"))) as archive:
        check.assertEqual(archive.read("sintesis.pdf"), binary)
    credit["name"] = "Otra persona"
    error = AssertionError("Se intentó regenerar el PDF incompatible")
    with (patch.object(descargas, "pdf", side_effect=error),
          patch.object(descargas, "prepare_pdf", side_effect=error),
          patch("subprocess.Popen", side_effect=error)):
        for fmt in ("pdf", "zip"):
            with check.assertRaisesRegex(ValueError, "no corresponde"):
                descargas.download(copy, fmt)
        with check.assertRaisesRegex(ValueError, "no corresponde"):
            descargas.stored_pdf(descargas._public(copy), stored)


def exercise(admin):
    from servidor.conocimiento import descargas
    from pruebas import informe_unicode
    from servidor.conocimiento.publicacion import published
    from servidor.integridad.correccion import read
    from servidor.integridad.recepcion import checked_inputs
    from servidor.investigacion.acciones import timeline
    from servidor.administracion.models import Project

    web = client()
    publish = correccion_case.publish
    snapshots = {}
    phases = []

    def verify(project, events, edition, *, source=None):
        path = f"/p/{project.pk}/ediciones/{edition}/"
        base = path + "descarga/"
        if source:
            original = read(project.pk, events["P30"], edition=edition)["original"]
            stale = descargas.approval("0"*64, "TAB", "4", descargas._FILES["TAB"][2])
            wrong = descargas.approval(edition, "TAB", "4", b"otras cifras")
            restricted = descargas.select_files(original, source, approved=frozenset({stale, wrong}))
            check.assertEqual(restricted["accepted"], {})
            with check.assertRaises(ValueError):
                descargas.select_files(dict(original, manifest_sha256="0"*64), source)
            check.assertEqual(web.get(base + "zip/").status_code, 404)
            check_new_edition(project, events, edition, source, publish)
        publish(project, events, edition, source=source)
        last = timeline(project.pk).last().sequence
        context = published(project)
        phases.append(context["phase"])
        for lang in ("es", "en"):
            page = web.get(path, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((page.status_code, page["Content-Language"]), (200, lang))
            inventory = check_downloads(parse_html(page.content.decode()), path, lang, snapshots)
        for fmt, blob in snapshots.items():
            url = base + fmt + "/"
            head = web.head(url, HTTP_ACCEPT_LANGUAGE="en")
            check.assertEqual((head.status_code, head.content, head["Content-Language"]), (200, b"", "es"))
            check.assertEqual(web.options(url).status_code, 405)
            for secret in (b"sesion-", b"tracking_id", b"session_key", b"author_operator", b"run_id",
                           b"evidence_sha256", b"assessment", b"manifest_sha256", b"340 EUR", b"E125", b"V5"):
                check.assertNotIn(secret, blob)
            for expected in (edition, "P30", "P31", "[P]", "E124", "Luna", "Vega", "Atlas", "R18"):
                check.assertIn(expected.encode(), blob)
            if fmt in ("md", "pdf", "tex"):
                check.assertIn(b"240 / 4 = 60", blob)
                check.assertIn(b"solo extracto", blob)
        check.assertEqual(web.get(base + "csv/").status_code, 404)
        check.assertEqual(web.get(base.replace(edition, "0"*64) + "zip/").status_code, 404)
        other = Project.objects.exclude(pk=project.pk).first()
        check.assertEqual(web.get(base.replace(project.pk, other.pk) + "zip/").status_code, 404)
        check.assertEqual(last, timeline(project.pk).last().sequence)
        if source:
            # Contrastar con los archivos recibidos antes de la publicación.
            receipt, inputs = checked_inputs(**source)
            check_review_only(context, original, source, receipt, inputs)
            check_received_versions(source, inputs)
            check.assertCountEqual([(e["code"], e["version"]) for e in inventory],
                                   [(row.artifact_id, row.version) for row in receipt.rows])
            paths = {"TAB": "datos/tarifas.csv", "OUT": "datos/resultado.csv"}
            with ZipFile(BytesIO(snapshots["zip"])) as archive:
                for entry in inventory:
                    code = entry["code"]
                    check.assertEqual(entry["file"], paths.get(code))
                    if code in paths:
                        check.assertEqual(archive.read(paths[code]), inputs[code])
                    else:
                        check.assertEqual(entry["excerpt"].encode() + b"\n", inputs[code])
                check.assertEqual(archive.read(paths["OUT"]), b"horas,EUR_por_hora\r4,60\r2,120\r")
                for code, ending in (("TAB", "\n"), ("OUT", "\r")):
                    raw = archive.read(paths[code]).decode()
                    check.assertEqual(raw.count(ending), 3)
                    header, first, second = csv.reader(StringIO(raw, newline=""))
                    check.assertEqual(len(header), 4 if code == "TAB" else 2)
                    check.assertEqual([len(first), len(second)], [len(header)] * 2)
            check_retries(project, events, edition, inputs, publish)
            check_initial_retry(project, events, edition, source, publish, historical=True)
            check_file_permissions(context)
            check.assertEqual(web.get(base + "zip/", {"edition": "1.1"}, HTTP_ACCEPT_LANGUAGE="en").content,
                              snapshots["zip"])
            copy = deepcopy(context)
            copy["files"] = restricted
            with ZipFile(BytesIO(descargas.download(copy, "zip"))) as archive:
                check.assertEqual(len(archive.namelist()), 5)
                check.assertTrue(all(item["file"] is None for item in json.loads(archive.read("inventario.json"))["inventory"]))
            for key, value in (("TAB", "bad"), ("../archivo", "ignored")):
                copy = deepcopy(context)
                copy["files"]["accepted"][key] = value
                for fmt in descargas.TYPES:
                    with check.assertRaises(ValueError):
                        descargas.download(copy, fmt)
            copy = deepcopy(context)
            copy["article"]["credits"][0]["role"] = "unknown"
            for fmt in descargas.TYPES:
                with check.assertRaises(ValueError):
                    descargas.download(copy, fmt)
            copy = deepcopy(context)
            copy["article"]["credits"][0]["name"] = r"<img> \input{otro} (A) & 50% #1"
            check.assertIn(br"\textbackslash{}input\{otro\}", descargas.download(copy, "tex"))
            check.assertIn(br"&lt;img&gt;", descargas.download(copy, "md"))
            check.assertIn(br"\(A\)", descargas.download(copy, "pdf"))

            hostile = deepcopy(context)
            hostile["article"]["claims"][0]["criterion"] = "# Otro\n[enlace](prueba)"
            hostile["article"]["evidence"][0]["passage"] = "<img> & otro"
            markdown = descargas.download(hostile, "md")
            check.assertIn(br"\# Otro \[enlace\]\(prueba\)", markdown)
            check.assertIn(b"&lt;img&gt; &amp; otro", markdown)

            check_absent_tools(context)
            credit = copy["article"]["credits"][0]
            credit["name"] = "- Grupo\nMontaña $x$"
            check.assertIn(br"\- Grupo", descargas.download(copy, "md"))
            check.assertIn(br"\$x\$", descargas.download(copy, "md"))
            for fmt in descargas.TYPES:
                check.assertTrue(descargas.download(copy, fmt))
            credit["name"] = "李 Bautista"
            with check.assertRaises(ValueError):
                descargas.prepare(copy, unicode_pdf=lambda *_: b"incompleto")
            copy["files"]["pdf"] = descargas.prepare(copy, unicode_pdf=lambda *_: b"%PDF-ensayo%%EOF")
            copy["files"]["pdf"]["data"] = "YWJj"
            for fmt in ("pdf", "zip"):
                with check.assertRaises(ValueError):
                    descargas.download(copy, fmt)
            copy["files"]["pdf"] = descargas.prepare(copy, unicode_pdf=lambda *_: b"%PDF-ensayo%%EOF")
            del copy["files"]["pdf"]["sha256"]
            for fmt in ("pdf", "zip"):
                with check.assertRaises(ValueError):
                    descargas.download(copy, fmt)
            if informe_unicode.renderer() and informe_unicode.reader():
                copy["files"]["pdf"] = descargas.prepare(copy, unicode_pdf=informe_unicode.render_pdf)
                binary = descargas.download(copy, "pdf")
                check.assertIn("李Bautista".encode(), b"".join(informe_unicode.pdf_text(binary).split()))
                with patch.object(informe_unicode, "reader", return_value=None):
                    with check.assertRaisesRegex(ValueError, "Lectura imposible"):
                        informe_unicode.pdf_text(binary)
                with ZipFile(BytesIO(descargas.download(copy, "zip"))) as archive:
                    check.assertEqual(archive.read("sintesis.pdf"), binary)
                credit["name"] = "Otra persona"
                with check.assertRaises(ValueError):
                    descargas.download(copy, "pdf")

    with patch.object(correccion_case, "publish", verify):
        correccion_case.exercise(admin=admin, visible=True)
    check.assertEqual(phases, ["cited", "review", "reopen"])
    doc = json.loads(snapshots["json"])
    check.assertNotIn("presentation", doc)
    check.assertEqual({(e["code"], e["version"]) for e in doc["inventory"] if not e["file"]},
                      {("E123", "4"), ("E124", "4")})
    check.assertEqual({(e["code"], e["version"]) for e in doc["inventory"] if e["file"]},
                      {("TAB", "4"), ("OUT", "1")})
    check.assertEqual([entry["status"] for entry in doc["claims"]], ["confirmed", "[P]"])
    # ZIP de la revisión 04. Fijar solo los dos identificadores aleatorios y su URL
    # en una copia para detectar cambios del generador entre ejecuciones.
    project, edition = "0" * 32, "1" * 64
    reference = dict(doc, project=project, edition=edition, url=f"/p/{project}/ediciones/{edition}/")
    check_isolated_editions(reference)
    historical = check_status_markers(reference)
    for fmt, blob in historical.items():
        check.assertEqual(blob, descargas._download(reference, fmt, None), fmt)
    check.assertNotIn("presentation", reference)
    labelled = check_status_markers(dict(reference, presentation=2))
    check.assertEqual(json.loads(labelled["json"])["claims"], json.loads(historical["json"])["claims"])
    historical["zip"] = descargas._download(reference, "zip", None)
    check.assertEqual(digest(historical["zip"]),
                      "2a2e1b727790a5f4f248e723c451ee76312f5cc58f4654a71ac0246e34affdb5")
    check_historical_package(reference, historical)
    print("5 descargas · 3 cortes · 2 originales autorizados · 2 ofertas omitidas")


def check_historical_package(reference, historical):
    """Las presentaciones posteriores conservan archivos y referencias de la 1.0."""
    from datetime import timedelta
    from django.utils import timezone, translation
    from servidor.conocimiento import descargas

    def package(doc):
        return {fmt: descargas._download(doc, fmt, None) for fmt in descargas.TYPES}

    listing = check_historical_files(historical, reference["url"])
    for layout in (2, descargas.PRESENTATION):
        marked = deepcopy(reference)
        marked["presentation"] = layout
        if layout == descargas.PRESENTATION:
            marked.update(period=marked["study"], cut=7)
            for claim in marked["claims"]:
                claim["support"] = descargas.support(claim["evidence"], marked["inventory"],
                                                     period=marked["period"], cut=marked["cut"])
        files = package(marked)
        current = check_historical_files(files, reference["url"])
        check.assertEqual(current["inventory"], listing["inventory"])
        for name, sha in listing["sha256"].items():
            if name.startswith("datos/"):
                check.assertEqual(current["sha256"][name], sha)
        check.assertNotEqual(files["zip"], historical["zip"])
        check.assertEqual(descargas._download(marked, "zip", None), files["zip"])
    later = timezone.now() + timedelta(days=400)
    with patch.object(timezone, "now", return_value=later), translation.override("en"):
        check.assertEqual(package(reference), historical)


def check_original_states(context):
    """Comprobar la edición de origen antes de construir el JSON público."""
    from servidor.conocimiento import descargas

    article = context["article"]
    first, second = article["claims"]
    variants = [
        {k: v for k, v in article.items() if k != "claims"},
        *(dict(article, claims=value) for value in (None, {}, [], [None, second])),
        *(dict(article, claims=[bad, second]) for bad in (
            dict(first, confirmed=1), dict(first, confirmed="true"), dict(first, confirmed=False),
            {k: v for k, v in first.items() if k != "confirmed"},
            {k: v for k, v in first.items() if k != "answer"},
        )),
        dict(article, claims=[first, dict(second, confirmed=0)]),
        dict(article, claims=[first, dict(second, confirmed=True)]),
        dict(article, claims=[first, {k: v for k, v in second.items() if k != "answer"}]),
    ]
    for variant in variants:
        broken = dict(context, article=variant)
        for fmt in descargas.TYPES:
            with check.assertRaisesRegex(ValueError, "Estado de afirmación"):
                descargas.download(broken, fmt)
        with check.assertRaisesRegex(ValueError, "Estado de afirmación"):
            descargas.prepare(broken, unicode_pdf=check.fail)


def check_status_markers(doc):
    """Las muestras de tarifas no contienen citas literales de la marca."""
    from servidor.conocimiento import descargas

    original = deepcopy(doc)
    expanded = "presentation" in doc
    files = {fmt: descargas.render(doc, fmt) for fmt in ("json", "md", "tex", "pdf")}
    claims = json.loads(files["json"])["claims"]
    check.assertEqual(claims, doc["claims"])
    check.assertEqual([item["status"] for item in claims], ["confirmed", "[P]"])
    check.assertNotIn(b"Resultado provisional", files["json"])
    marks = 3 if doc.get("finding") else 2
    for fmt in ("md", "tex", "pdf"):
        check.assertEqual(files[fmt].count(b"Resultado provisional"), marks if expanded else 0, fmt)
        # Markdown escapa los corchetes en el párrafo del hallazgo.
        legacy = 2 if fmt == "md" else marks
        check.assertEqual(files[fmt].count(b"[P]"), 0 if expanded else legacy, fmt)
    lines = files["md"].decode().splitlines()
    prefix = "Resultado provisional · " if expanded else "[P] "
    check.assertEqual(sum(line.startswith(prefix) for line in lines), 1)
    for item in claims:
        title = f"{item['code']} · Pregunta v{item['question_version']}"
        if item["status"] == "[P]":
            title = prefix + title + ("" if expanded else " · Comparación provisional")
        else:
            title += " · Respuesta " + item["answer"]
        check.assertIn("## " + title, lines)

    confirmed, pending = doc["claims"]
    for index, replacement in (
        (0, dict(confirmed, answer=None)), (0, dict(confirmed, answer=" ")),
        (0, dict(confirmed, answer="")), (0, dict(confirmed, status="[P]")),
        (0, dict(confirmed, status="Confirmada")),
        (1, None), (1, dict(pending, status="confirmed", answer=" ")),
        *((1, dict(pending, answer=value)) for value in ("V9", " ", "", 0, False)),
        *((1, dict(pending, status=value)) for value in (
            "provisional", "Resultado provisional", "[p]", "P", "", " [P]", None, 1, True, [], ["[P]"], "confirmed")),
        (1, {k: v for k, v in pending.items() if k != "answer"}),
        (1, {k: v for k, v in pending.items() if k != "status"}),
    ):
        broken = deepcopy(doc)
        broken["claims"][index] = replacement
        for fmt in descargas.TYPES:
            with check.assertRaisesRegex(ValueError, "Estado de afirmación"):
                descargas._download(broken, fmt, None)
        with check.assertRaisesRegex(ValueError, "Estado de afirmación"):
            descargas.prepare_pdf(broken, unicode_pdf=check.fail)
    missing = deepcopy(doc)
    del missing["claims"][1]["status"]
    with check.assertRaisesRegex(ValueError, "Estado de afirmación"):
        descargas.render(missing, "md")
    check.assertEqual({fmt: descargas.render(doc, fmt) for fmt in files}, files)
    check.assertEqual(doc, original)
    return files


def check_unicode_room(directory):
    """La sala fija el PDF complejo en el mismo asiento que el acuerdo."""
    from pruebas import informe_unicode
    from pruebas.participacion_case import exercise as participate
    from pruebas.portal_case import administrator
    from pruebas.salas import intervention, publish_room, simulated_review
    from servidor.conocimiento import descargas, publicacion
    from servidor.investigacion.acciones import append, editing, timeline

    _, admin = administrator()
    visits = participate(directory, admin=admin, before_handoff=intervention,
                         credit_name="李 Sede", decline_study=True)
    previous_pdf = None
    for _, project, link in visits:
        verdict = simulated_review(project)
        key = project.pk
        rows = timeline(key)
        previous = rows.last()
        with check.assertRaisesRegex(ValueError, "generador"):
            publicacion.publish_room_edition(key, user=admin, verdict=verdict, tracking=link)
        check.assertEqual(rows.last(), previous)
        # Una marca añadida al artículo no forma parte del historial original.
        with editing(key) as locked:
            article = dict(publicacion._room_article(project, verdict, link), presentation=2)
            data = dict(room=article, edition=digest(encode(article)), state="working", reviewing=False,
                        agreement=publicacion._room_formula(article), validation="La tarifa vigente sigue abierta.")
            append(locked, project.root_id, kind="trial.result", actor_id=f"admin-{admin.pk}",
                   reason="Marca sin respaldo", data=data, rule_id="sala-p1", rule_version=2)
            with check.assertRaisesRegex(ValueError, "historial"):
                publicacion.room_synthesis(project)
            transaction.set_rollback(True)
        # El PDF queda fuera de la huella del artículo. Alterar solo ese campo
        # no debe propagar metadatos inválidos ni permitir una nueva publicación.
        article = publicacion._room_article(project, verdict, link)
        uid = digest(encode(article))
        data = dict(room=article, edition=uid, state="working", reviewing=False,
                    agreement=publicacion._room_formula(article), validation="La tarifa vigente sigue abierta.")
        saved = dict(article=article, edition=uid, cited=previous.sequence + 1, agreement=data["agreement"])
        doc = descargas.room_document(project, saved)
        stored = saved_pdf(doc, b"%PDF-1.4\n% Ensayo\n%%EOF")
        invalid = [dict(stored, sha256="0" * 64), dict(stored, content="0" * 64),
                   dict(stored, edition="f" * 64), dict(stored, data="!"), None]
        if previous_pdf is not None:
            invalid.append(previous_pdf)
        for altered in invalid:
            with editing(key) as locked:
                record = append(locked, project.root_id, kind="trial.result", actor_id=f"admin-{admin.pk}",
                                reason="PDF alterado", data=dict(data, room_pdf=altered),
                                rule_id="sala-p1", rule_version=2)
                check.assertEqual(publicacion.published_room(project)["article"], article)
                with check.assertRaises(ValueError):
                    publicacion.room_synthesis(project, edition=uid)
                for fmt in ("pdf", "zip"):
                    with check.assertRaises(ValueError):
                        descargas.room_download(project, fmt, edition=uid)
                with check.assertRaises(ValueError):
                    publish_room(project, verdict, link, admin=admin)
                check.assertEqual(rows.last(), record)
                transaction.set_rollback(True)
        address = publish_room(project, verdict, link, admin=admin)
        row = rows.get(kind="trial.result")
        files = {fmt: descargas.room_download(project, fmt, until=row.sequence) for fmt in descargas.TYPES}
        check_package(files, address, "1.0", {})
        doc = json.loads(files["json"])
        check.assertNotIn("presentation", row.data["room"])
        check.assertEqual(doc["presentation"], 2)
        check.assertIn("李Sede".encode(), b"".join(informe_unicode.pdf_text(files["pdf"]).split()))
        with patch.object(informe_unicode, "reader", return_value=None):
            with check.assertRaisesRegex(ValueError, "Lectura imposible del PDF local"):
                informe_unicode.pdf_text(files["pdf"])
        check.assertEqual(row.data["room_pdf"], saved_pdf(doc, files["pdf"]))
        check.assertEqual(publicacion.room_synthesis(project, edition=uid)["pdf"], row.data["room_pdf"])
        previous_pdf = row.data["room_pdf"]
        check_stored_pdf(lambda fmt: descargas.room_download(project, fmt), files["pdf"])
        with patch.object(descargas, "prepare_pdf", side_effect=check.fail):
            check.assertEqual(publish_room(project, verdict, link, admin=admin), address)
        check.assertEqual(descargas.room_download(project, "zip"), files["zip"])
        check.assertEqual(rows.last(), row)
    print("P1 · REST y MCP · 2 créditos Unicode · PDF y ZIP conservados")


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    if sys.argv[2:] == ["--sala-unicode"]:
        check_unicode_room(Path(sys.argv[1]))
    else:
        exercise(sample_admin())
