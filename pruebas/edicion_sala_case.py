"""T039, T044 y T050. Recálculo y publicación de una sola sala ficticia de P1."""
from hashlib import sha256
import json
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

from django.test.html import parse_html

from pruebas.idioma_case import elements
from pruebas.portal_case import administrator, check, client
from pruebas.salas import prepare_rooms, simulated_review


def check_openresearch(directory, project, delivery, validation, objection, other):
    """Releer los sobres depositados antes de O09 con los dos acuses de Sol."""
    from base64 import b64encode
    from kit.nucleo.paquetes import digest, encode
    from pruebas.evidencia_sala import room_key
    from servidor.administracion.models import PublicSource
    from servidor.agentes.relevo import acknowledged_entry
    from servidor.conocimiento.evidence import read_evidence
    from servidor.integridad.recepcion import Pending, checked_inputs
    from servidor.integridad.trazabilidad import comprobar, review_packet
    from servidor.investigacion.acciones import timeline

    rows = timeline(project.pk, event_id=project.root_id)
    first, second = rows.filter(kind="handoff.delivery")
    check.assertEqual(second, delivery)
    check.assertLess(validation.sequence, first.sequence)
    check.assertEqual(validation.data["source_id"], objection.data["source_id"])
    price, duration = (PublicSource.objects.get(pk=uid, event_id=project.root_id) for uid in
                       (delivery.data["input"]["source_ids"][0], validation.data["source_id"]))
    check.assertEqual((price.passage, duration.passage), ("12 euros por turno", "Cada turno dura dos horas."))
    def receive(entry, version, previous):
        body = entry.data["input"]
        ref = body["evidence_ref"]
        check.assertEqual(acknowledged_entry(entry)["tracking_url"], entry.data["tracking_url"])
        check.assertEqual(body["contribution_version"], f"a{version}")
        check.assertEqual((ref["project_id"], ref["event_id"], ref["question_id"]),
                          (project.pk, project.root_id, "P1"))
        check.assertEqual((ref["source_id"], ref["version"], ref["sha256"]),
                          (str(price.pk), "2029-v4", digest(price.passage.encode())))
        target = dict(project_id=project.pk, event_id=project.root_id, question_id="P1",
                      contribution_id=body["contribution_id"], version=version, previous_sha256=previous)
        raw = read_evidence(**room_key(directory, project.pk, version))
        options = dict(expected_target=target, confirmed_sha256=ref["manifest_sha256"], as_of="2030-06-05T19:00:00Z")
        receipt, files = checked_inputs(raw, **options)
        check.assertFalse(receipt.pending)
        check.assertEqual(files[str(price.pk)], price.passage.encode())
        return raw, options, receipt, files

    _, _, original, initial = receive(first, 1, None)
    check.assertEqual(set(initial), {str(price.pk)})
    previous = original.manifest_sha256
    raw, options, receipt, files = receive(second, 2, previous)
    target = options["expected_target"]
    body = second.data["input"]
    check.assertEqual(body["contribution_id"], first.data["input"]["contribution_id"])
    check.assertEqual(body["supersedes"], "a1")
    check.assertNotEqual(previous, receipt.manifest_sha256)
    check.assertEqual(files[str(duration.pk)], duration.passage.encode())
    received = json.loads(receipt.manifest)["document"]
    check.assertEqual((received["run"]["origin"], received["run"]["run_id"]), ("OpenResearch", body["run_id"]))
    for change in (dict(project_id=other.pk), dict(event_id=other.root_id), dict(version=3),
                   dict(contribution_id="otro"), dict(previous_sha256="0" * 64)):
        with check.assertRaises(PermissionError):
            checked_inputs(raw, **dict(options, expected_target=target | change))
    with check.assertRaises(PermissionError):
        checked_inputs(raw, **dict(options, confirmed_sha256=previous))

    # Solo se dañan copias en tránsito. No se sustituye la huella del acuse.
    changed = files["TAB"].replace(b"B,12,2,", b"B,12,1,")
    check.assertNotEqual(changed, files["TAB"])
    for content, action in ((None, "recover_file"), (changed, "clarify_mismatch")):
        envelope = json.loads(raw)
        if content is None:
            del envelope["files"]["TAB"]
        else:
            envelope["files"]["TAB"] = b64encode(content).decode("ascii")
        damaged, (claim,) = review_packet(encode(envelope), **options)
        check.assertEqual(damaged.manifest, receipt.manifest)
        check.assertEqual(damaged.pending, (Pending("TAB", True, action),))
        check.assertEqual((claim["estado"], claim["obtenido"]), ("no_evaluable", None))

    # La extrapolación de Nube es una hipótesis de contraste. No se
    # atribuye a Sol cambiando el manifiesto de su a2 ya recibida.
    unsupported = json.loads(raw)
    unsupported["manifest"]["document"]["claims"][0]["value"] = "12"
    alternative = digest(encode(unsupported["manifest"]))
    unsupported["manifest_sha256"] = alternative
    with check.assertRaises(PermissionError):
        review_packet(encode(unsupported), **options)
    intact, (claim,) = review_packet(encode(unsupported), **dict(options, confirmed_sha256=alternative))
    check.assertEqual(intact.rows, receipt.rows)
    check.assertEqual((claim["estado"], claim["obtenido"]), ("discrepante", "6"))

    restored, (result,) = review_packet(raw, **options)
    check.assertEqual(restored, receipt)
    check.assertEqual(comprobar(received, files), [result])
    check.assertEqual((result["estado"], result["obtenido"], result["unit"]), ("respaldada", "6", "EUR/h"))
    check.assertIn(f'{result["obtenido"]} EUR/h', objection.reason)
    return result


def check_room_page(project, address, article, others):
    """Seguir los enlaces de la cita y comprobar también los destinos de sus fragmentos."""
    from django.urls import reverse

    browser = client()
    path = f"/p/{project.pk}/"
    response = browser.get(path + "publicacion/")
    check.assertEqual((response.status_code, response.url), (302, address))
    missing = path + "ediciones/" + "0" * 64 + "/"
    expected = {article["verdict"], address, path + "borrador/",
                article["contributor"]["tracking"] + "#comprobante-" + article["receipt"]}
    expected.update(item["tracking"] for item in article["previous"])
    sources = {reverse("source", args=[item["source"]]): item for item in article["evidence"]}
    expected.update(sources)
    ref = article["refutation"]
    statements = {ref["target"]: (ref["claim"], ref["claim_source"]),
                  ref["objection"]: (ref["reply"], ref["reply_source"])}
    citations = {}
    for person in article["credits"]:
        expected.add(reverse("tracking", args=[project.pk, person["tracking"]]))
        number = person["number"]
        link = f"{path}?pregunta=P1&corte={article['cut']}#publicacion-{number}"
        citations[link] = (number, person["alias"], *statements[number])
    expected.update(citations)
    for lang, verdict, pending, status in (
            ("es", "Dictamen simulado", "Confirmar la tarifa vigente", "Sin dictamen independiente"),
            ("en", "Simulated verdict", "Confirm the current rate", "No independent assessment")):
        head = browser.head(address, HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual((head.status_code, head["Content-Language"], head.content), (200, lang, b""))
        for absent in [missing, *(address.replace(project.pk, room.pk) for room in others)]:
            for method in (browser.head, browser.get):
                check.assertEqual(method(absent, HTTP_ACCEPT_LANGUAGE=lang).status_code, 404)
        for room in others:
            draft = browser.get(f"/p/{room.pk}/publicacion/", HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((draft.status_code, draft["Content-Language"]), (200, lang))
            check.assertIn("Sin edición publicada" if lang == "es" else "No published edition",
                           draft.content.decode())
            check.assertNotIn(address, draft.content.decode())

        def read(url):
            page = browser.get(url, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual(page.status_code, 200, url)
            if url == address:
                check.assertEqual(page["Content-Language"], lang)
            doc = parse_html(page.content.decode())
            if fragment := urlsplit(url).fragment:
                check.assertTrue(any(elements(doc, id=fragment)), url)
            return doc

        main, = elements(read(address), "main")
        check.assertTrue(any(elements(main, id="resultado-P1")))
        for label in (verdict, pending, status, "2029", "12 EUR / 2 h = 6 EUR/h", "H04",
                      "Sede Norte", "Atlas", "Sol", "Río", "Nadir", "Nube"):
            check.assertIn(label, main)
        for hidden in ("P30", "P31", "E124", "session_id", "reservation_id", "run_id", "Avance reservado"):
            check.assertNotIn(hidden, str(main))
        links = {dict(a.attributes)["href"] for a in elements(main, "a")}
        check.assertTrue(expected <= links, expected - links)
        for link in links:
            check.assertTrue(link.startswith((path, "/fuentes/")), link)
            page = read(link)
            if link == path + "borrador/":
                check.assertTrue(any(elements(page, "a", href=address)))
                check.assertNotIn("Sin edición publicada" if lang == "es" else "No published edition", page)
            if link == article["verdict"]:
                check.assertIn(verdict, page)
            if link in citations:
                number, author, body, source = citations[link]
                post, = elements(page, id=f"publicacion-{number}")
                speaker, = elements(post, "a", **{"class": "speaker"})
                check.assertEqual(speaker.children, [author])
                check.assertIn(body, post)
                # El corte conserva la cita. La edición enlaza a la fuente por separado.
                check.assertIn(sources[reverse("source", args=[source])]["citation"], post)
            if link in sources:
                original, = elements(page, id="original")
                check.assertIn(sources[link]["passage"], original)
    print(f"Edición de P1 · {len(links)} enlaces · ES/EN · {address}")


def check_room_independence(project, admin, verdict, tracking, delivery):
    """Aislar la autoría incluso si todas las demás comparaciones resultan favorables."""
    from kit.nucleo.paquetes import digest, encode
    from django.db import transaction
    from pruebas.salas import publish_room
    from servidor.agentes.relevo import public_deliveries
    from servidor.integridad import dictamen, independencia
    from servidor.investigacion.acciones import append, editing, timeline

    review = dictamen.room_review(project, verdict, tracking)
    receipts = public_deliveries(project.pk, review["tracking_id"], until=review["cut"])
    cited, = (r for r in receipts if r["own"] and r["sequence"] == delivery.sequence)
    authors = independencia.room_authors(review["claim"], review["reply"], cited)
    rows = timeline(project.pk, event_id=project.root_id, until=review["cut"])
    origin = rows.get(kind="handoff.progress", data__input__progress_id="avance-atlas")
    successor = rows.get(kind="handoff.progress", data__input__progress_id="avance-sol")
    simulated = rows.get(sequence=review["cut"])
    check.assertEqual(successor.actor_id, delivery.actor_id)
    check.assertEqual(authors, {"Nube", "Río", origin.actor_id, successor.actor_id})
    check.assertEqual(len(authors), 4)
    check.assertNotIn(review["reviewer"], authors)
    # Cambiar el alias o repetir el mismo crédito no cambia las identidades.
    renamed = dict(cited, author=dict(cited["author"], alias="Nadir"), previous=cited["previous"] * 2)
    check.assertEqual(independencia.room_authors(review["claim"], review["reply"], renamed), authors)
    manifest = digest(encode(dict(project=project.pk, event=project.root_id, cut=review["cut"],
                                  receipt=review["receipt"], evidence=review["evidence"])))
    links = dict(author_operator=independencia.Observation("distinct", "L1"),
                 founder_operator=independencia.Observation("distinct", "L2"))
    for actor in (*sorted(authors), "Externa"):
        proof = independencia.Evidence(manifest, actor, authors, frozenset({origin.actor_id}), links)
        result = independencia.compare(reviewer=actor, manifest_sha256=manifest, evidence=proof,
                                        declaration=[], prior_exposure=False)
        check.assertIsNone(result["verdict"])
        if actor == "Externa":
            check.assertTrue(result["eligible_external"])
            continue
        check.assertFalse(result["eligible_external"])
        check.assertIn("self_check", result["reasons"])
        with editing(project.pk) as locked:
            own = append(locked, locked.root_id, kind="trial.review", actor_id=actor,
                         reason=simulated.reason, data=simulated.data)
            link = f"/p/{project.pk}/?pregunta=P1&vista=red&corte={own.sequence}"
            with check.assertRaisesRegex(ValueError, "dictamen simulado"):
                publish_room(project, link, tracking, admin=admin)
            check.assertFalse(timeline(project.pk).filter(kind="trial.result").exists())
            transaction.set_rollback(True)
        # Ni una atribución errónea después del contraste permite publicar.
        with patch.object(dictamen, "room_review", return_value=dict(review, reviewer=actor)):
            with check.assertRaisesRegex(ValueError, "contribuyó"):
                publish_room(project, verdict, tracking, admin=admin)
    print("P1 · 4 autorías excluidas · 0 dictámenes independientes")


def check_legacy_room(project, admin, verdict, tracking):
    """Una cita previa de P1 conserva su identificador y sus archivos tras el reintento."""
    from django.db import transaction
    from kit.nucleo.paquetes import digest, encode
    from pruebas.salas import publish_room
    from servidor.conocimiento import descargas, publicacion
    from servidor.investigacion.acciones import append, editing, timeline

    current = publicacion._room_article(project, verdict, tracking)
    with editing(project.pk) as locked:
        inconsistent = dict(state="working", agreement="12 EUR / 1 h = 12 EUR/h · 2029",
                            room=current, edition=digest(encode(current)))
        append(locked, locked.root_id, kind="trial.result", actor_id=f"admin-{admin.pk}", data=inconsistent,
               reason="Acuerdo contrario a la refutación", rule_id="sala-p1", rule_version=2)
        with check.assertRaisesRegex(ValueError, "refutación"):
            publicacion.published_room(project)
        transaction.set_rollback(True)
    legacy = dict(current)
    legacy.pop("refutation")
    uid = digest(encode(legacy))
    data = dict(state="working", reviewing=False, agreement="12 EUR / 2 h = 6 EUR/h · 2029",
                validation="La tarifa vigente sigue abierta.", room=legacy, edition=uid)
    for version in (1, 2):
        with editing(project.pk) as locked:
            append(locked, locked.root_id, kind="trial.result", actor_id=f"admin-{admin.pk}", data=data,
                   reason="Edición de ensayo de P1 con dictamen simulado.", rule_id="sala-p1", rule_version=version)
            if version == 1:
                saved = publicacion.published_room(project, edition=uid)
                check.assertEqual(saved["article"], legacy)
                check.assertEqual(saved["article"]["credits"], current["credits"])
                check.assertIsNone(publicacion.published_room(project, edition=digest(encode(current))))
                package = descargas.room_download(project, "zip")
                old = json.loads(descargas.room_download(project, "json"))
                check.assertNotIn("independent", old)
                check.assertEqual(old["method"], "Acuerdo de la sala al publicar la edición.")
                check.assertEqual(publish_room(project, verdict, tracking, admin=admin),
                                  f"/p/{project.pk}/ediciones/{uid}/")
                check.assertEqual(publicacion.published_room(project), saved)
                check.assertEqual(descargas.room_download(project, "zip"), package)
                check.assertEqual(timeline(project.pk).filter(kind="trial.result").count(), 1)
            else:
                with check.assertRaises(ValueError):
                    publicacion.published_room(project)
            transaction.set_rollback(True)


def check_room_history(project, admin, verdict, tracking, foreign):
    """Ni una huella recalculada convierte una copia ajena en evidencia de la sala."""
    from django.db import transaction
    from django.http import Http404
    from kit.nucleo.paquetes import digest, encode
    from servidor.administracion import ediciones
    from servidor.conocimiento import publicacion
    from servidor.investigacion.acciones import append, editing, timeline

    article = publicacion._room_article(project, verdict, tracking)
    other = publicacion._room_article(*foreign)
    # Mantener coherentes las dos menciones de la fuente y los números de las intervenciones.
    annex = other["evidence"][1]
    check.assertNotEqual(annex["source"], article["evidence"][1]["source"])
    source = dict(article["refutation"], reply_source=annex["source"])
    changes = [
        dict(evidence=[article["evidence"][0], annex], refutation=source),
        dict(validation=timeline(project.pk).get(kind="help.response").sequence),
        dict(contributor=other["contributor"]),
        dict(previous=other["previous"]),
        dict(receipt=other["receipt"]),
    ]
    for index, role in enumerate(("original", "objection")):
        credits = list(article["credits"])
        check.assertEqual(credits[index]["role"], role)
        credits[index] = dict(credits[index], tracking=other["credits"][index]["tracking"])
        changes.append(dict(credits=credits))

    def reject(altered, *, version=2, reason="historial", **fields):
        uid = digest(encode(altered))
        data = dict(state="working", reviewing=False, agreement="12 EUR / 2 h = 6 EUR/h · 2029",
                    validation="La tarifa vigente sigue abierta.", room=altered, edition=uid)
        with editing(project.pk) as locked:
            record = append(locked, locked.root_id, kind="trial.result", actor_id=f"admin-{admin.pk}",
                            rule_id="sala-p1", rule_version=version, reason="Copia de ensayo alterada",
                            data=data | fields)
            with check.assertRaisesRegex(ValueError, reason):
                publicacion.room_synthesis(project, edition=uid)
            with check.assertRaises(Http404):
                ediciones.room(project, edition=uid, until=record.sequence)
            transaction.set_rollback(True)

    for change in changes:
        altered = dict(article, **change)
        check.assertNotEqual(altered, article)
        reject(altered)
    reject(dict(article, period=2030), reason="acuerdo contradice")
    # La misma tarifa no autoriza a sustituir los operandos del dictamen.
    reject(dict(article, price=24, hours=4), reason="acuerdo contradice",
           agreement="24 EUR / 4 h = 6 EUR/h · 2029")
    # Estos campos del resultado quedan fuera de la huella de la edición.
    reject(article, validation="La tarifa vigente ha quedado confirmada.")
    reject(article, reviewing=True)
    legacy = dict(article)
    legacy.pop("refutation")
    reject(legacy, version=1, agreement="12 EUR / 1 h = 12 EUR/h · 2029")
    # La regla 1 permite omitir la refutación, pero una huella nueva no sustituye los créditos.
    legacy.pop("credits")
    reject(legacy, version=1)


def check_room_rejections(project, admin, verdict, tracking, review, delivery, foreign):
    """Una referencia cruzada o una fuente sin verificar no puede crear una edición."""
    from copy import copy
    from django.core.exceptions import PermissionDenied
    from django.db import transaction
    from pruebas.panel_case import pause
    from pruebas.salas import publish_room
    from servidor.integridad import dictamen
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import append, editing, timeline

    rows = timeline(project.pk, event_id=project.root_id)
    with check.assertRaisesRegex(ValueError, "única entrega a2"):
        dictamen.room_delivery(project, until=delivery.sequence - 1)
    with editing(project.pk) as locked:
        append(locked, locked.root_id, kind=delivery.kind, actor_id=delivery.actor_id,
               reason="Segunda a2 de ensayo", data=delivery.data)
        with check.assertRaisesRegex(ValueError, "única entrega a2"):
            publish_room(project, verdict, tracking, admin=admin)
        check.assertEqual(dictamen.room_delivery(project, until=review.sequence), delivery)
        transaction.set_rollback(True)
    with transaction.atomic():
        pause(project, admin, "pause")
        with check.assertRaises(PermissionDenied):
            publish_room(project, verdict, tracking, admin=admin)
        transaction.set_rollback(True)

    first = rows.get(kind="handoff.delivery", data__input__contribution_version="a1")
    other = timeline(foreign.pk).get(kind="handoff.delivery", data__input__contribution_version="a2")
    wrong_receipt, wrong_source = copy(delivery), copy(delivery)
    wrong_receipt.data = dict(delivery.data, receipt_id=other.data["receipt_id"])
    wrong_source.data = dict(delivery.data, input=dict(delivery.data["input"], source_ids=other.data["input"]["source_ids"]))
    for candidate in (first, wrong_receipt, wrong_source):
        with patch.object(dictamen, "room_delivery", return_value=candidate), check.assertRaises(ValueError):
            publish_room(project, verdict, tracking, admin=admin)
    channel = dictamen.public_channel(project.pk, project.root_id, until=review.sequence)
    objection, = (post for post in channel if post["sequence"] == review.data["objection"])
    # El alias público de Río por sí solo no identifica al autor de la objeción.
    for replacement in (dict(objection, author=dict(objection["author"], agent_id="Nube")),
                        dict(objection, version=objection["version"] + 1)):
        changed = [replacement if post is objection else post for post in channel]
        with patch.object(dictamen, "public_channel", return_value=changed), check.assertRaisesRegex(
                ValueError, "autoría"):
            publish_room(project, verdict, tracking, admin=admin)
    # Aun después de validar el dictamen, la edición coteja los créditos con las entradas.
    original = dictamen.room_review(project, verdict, tracking)
    cited = dictamen.cited_room_review(project, verdict, original["cut"])
    check.assertEqual(cited["tracking_id"], original["tracking_id"])
    incomplete = delivery.data["input"].copy()
    uid = original["claim"]["source_id"]
    incomplete.pop("source_ids")
    for broken in (incomplete, dict(incomplete, source_ids=uid), dict(incomplete, source_ids=[uid, None])):
        with check.assertRaisesRegex(ValueError, "tarifa de a2"):
            dictamen._room_evidence(project, original["cut"], original["claim"], objection, broken)
    # La tabla de Sol y el anexo de la objeción tienen procedencias distintas.
    # Incluir la referencia del anexo en a2 tampoco suple la validación de H04.
    for ids in ([original["claim"]["source_id"]], [original["claim"]["source_id"], objection["source_id"]]):
        body = dict(delivery.data["input"], source_ids=ids)
        evidence = dictamen._room_evidence(project, original["cut"], original["claim"], objection, body)
        check.assertEqual(evidence["evidence"], original["evidence"])
        check.assertEqual((evidence["period"], evidence["hourly"]), (2029, 6))
    # El importe de 13 EUR no es la tarifa histórica de la entrega a2.
    from servidor.administracion.fuentes import submit_source
    with transaction.atomic():
        wrong = submit_source(project_id=project.pk, event_id=project.root_id, contribution_id=uuid4(),
                              citation="Tarifa alternativa de 2029", passage="13 euros por turno")
        uid = str(wrong.pk)
        ref = dict(body["evidence_ref"], source_id=uid, sha256=sha256(wrong.passage.encode()).hexdigest())
        with check.assertRaisesRegex(ValueError, "tarifa de a2"):
            dictamen._room_evidence(project, original["cut"], dict(original["claim"], source_id=uid), objection,
                                    dict(body, source_ids=[uid], evidence_ref=ref))
        transaction.set_rollback(True)
    for field in ("alias", "credit_name"):
        altered = dict(objection, author=objection["author"] | {field: "Otro equipo"})
        with patch.object(dictamen, "room_review", return_value=dict(original, reply=altered)), check.assertRaisesRegex(
                ValueError, "créditos"):
            publish_room(project, verdict, tracking, admin=admin)
    cases = ayuda.requests(project.pk)
    h04 = cases["H04"]
    sequence = h04["accepted"].data["response_sequence"]
    for change in (dict(validity="2030"), dict(information="0 horas"), dict(information="1 hora"), dict(information="3 horas"),
                   dict(information="5 horas")):
        with patch.dict(h04["current_answers"][sequence], change), patch.object(ayuda, "requests", return_value=cases):
            with check.assertRaisesRegex(ValueError, "duración del turno en 2029"):
                publish_room(project, verdict, tracking, admin=admin)
        check.assertFalse(rows.filter(kind="trial.result").exists())
    cases["H04"]["accepted"] = None
    with patch.object(ayuda, "requests", return_value=cases), check.assertRaises(ValueError):
        publish_room(project, verdict, tracking, admin=admin)
    with patch.object(ayuda, "requests", return_value=cases), check.assertRaisesRegex(ValueError, "anexo"):
        dictamen._room_evidence(project, original["cut"], original["claim"], objection, body)
    with editing(project.pk) as locked:
        append(locked, project.root_id, kind="trial.review", actor_id="Nadir",
               reason=review.reason, data=dict(review.data, objection=review.data["target"]))
        with check.assertRaisesRegex(ValueError, "dictamen simulado"):
            publish_room(project, verdict, tracking, admin=admin)
        check.assertFalse(rows.filter(kind="trial.result").exists())
        transaction.set_rollback(True)


def check_room_calculation(article, result, review, delivery):
    """T039 y T044. El cálculo de 2029 se cita con su refutación. La tarifa vigente sigue abierta."""
    from servidor.integridad import dictamen

    agreement = "12 EUR / 2 h = 6 EUR/h · 2029"
    check.assertEqual((result.data["agreement"], result.data["validation"], result.data["reviewing"]),
                      (agreement, "La tarifa vigente sigue abierta.", False))
    check.assertEqual((article["discarded"], article["pending"], article["reviewer"], article["delivery"]),
                      ("12 EUR/h", "Tarifa vigente", "Nadir", delivery.sequence))
    check.assertEqual((article["discarded"], article["pending"]),
                      (review.data["discarded"], review.data["open"]))
    check.assertEqual([e["passage"] for e in article["evidence"]], [dictamen.ROOM_TARIFF, dictamen.ROOM_ANNEX])
    check.assertIn("2029", article["evidence"][0]["citation"])
    ref = article["refutation"]
    check.assertEqual((ref["claim"], ref["reply"]), (dictamen.ROOM_CLAIM, dictamen.ROOM_REPLY))
    check.assertIn("6 EUR/h", ref["reply"])
    check.assertEqual(article["price"], article["hourly"] * article["hours"])
    check.assertIsNone(dictamen.check_room_refutation(article, agreement))
    tariff, annex = article["evidence"]
    for forged, text in (
            (dict(article, hourly=12), agreement),
            (dict(article, period=2030), agreement),
            (article, "12 EUR / 1 h = 12 EUR/h · 2029"),
            (article, "12 EUR / 2 h = 6 EUR/h · 2030"),
            (dict(article, confirmed=True), agreement),
            (dict(article, simulated=False), agreement),
            (dict(article, pending=None), agreement),
            (dict(article, pending="6 EUR/h"), agreement),
            (dict(article, discarded="6 EUR/h"), agreement),
            (dict(article, refutation=dict(ref, independent=True)), agreement),
            (dict(article, refutation=dict(ref, reply="El turno dura una hora.")), agreement),
            (dict(article, evidence=[annex, tariff]), agreement),
            (dict(article, evidence=[tariff]), agreement)):
        with check.assertRaisesRegex(ValueError, "refutación"):
            dictamen.check_room_refutation(forged, text)
    projection = {k: v for k, v in article.items() if k not in ("confirmed", "simulated", "price", "hours", "hourly")}
    check.assertIsNone(dictamen.check_room_refutation(projection, agreement))


def check_p1_edition(directory, *, selected=2):
    """Camino explícito e independiente del ensayo sin publicación y del de tarifas."""
    from django.contrib.auth.models import AnonymousUser
    from django.core.exceptions import PermissionDenied
    from django.db import IntegrityError, connection, transaction
    from django.urls import resolve
    from pruebas.salas import publish_room
    from servidor.administracion import ediciones
    from servidor.administracion.observatorio import tracking_usage
    from servidor.agentes.models import UsageReport
    from servidor.conocimiento.publicacion import published, published_room, room_synthesis
    from servidor.integridad import dictamen
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.grafo import reopen
    from servidor.investigacion.history import record_version
    from servidor.investigacion.models import Delivery, ResearchEvent, Task

    _, admin = administrator()
    visits = prepare_rooms(directory, admin, repeat_rest=True)
    _, project, tracking = visits[selected - 1]
    with check.assertRaisesRegex(ValueError, "dictamen simulado"):
        publish_room(project, "", tracking, admin=admin)
    pairs = [(room, simulated_review(room), link) for _, room, link in visits]
    _, verdict, _ = pairs[selected - 1]
    check.assertEqual(urlsplit(pairs[0][1]).query, urlsplit(pairs[1][1]).query)
    others = [room for room, _, _ in pairs if room.pk != project.pk]
    history = ResearchEvent.objects.order_by("project_id", "sequence")
    before = list(history.values())
    from servidor.agentes import fundadores
    from servidor.agentes.models import FounderEvent, FounderFund

    # FounderFund serializa el libro; los importes se reconstruyen de FounderEvent.
    config = FounderEvent.objects.filter(kind="connect").latest("sequence").data
    instant = config["period_end"]
    fundadores.connect(user=admin, identities=config["identities"], rates=config["rates"],
                       daily_tokens=18000, period_start=instant, period_end=instant + fundadores.DAY,
                       included_micros=5 * fundadores.MICRO, included_only=True,
                       reason="Saldo ficticio para comprobar la publicación", now=instant)
    def contabilidad():
        return fundadores.summary(user=admin, now=instant)

    saldo = contabilidad()
    check.assertEqual(saldo["available_micros"], 5 * fundadores.MICRO)
    check.assertTrue(FounderFund.objects.filter(pk=1).exists())
    accounts = [Delivery, Task, UsageReport, FounderFund, FounderEvent]
    totals = [list(model.objects.order_by("pk").values()) for model in accounts]
    rows = timeline(project.pk)
    review = rows.get(kind="trial.review")
    delivery = rows.get(sequence=review.data["delivery"])
    with check.assertRaises(PermissionDenied):
        publish_room(project, verdict, tracking, admin=AnonymousUser())
    check_room_rejections(project, admin, verdict, tracking, review, delivery, others[0])
    check_room_independence(project, admin, verdict, tracking, delivery)
    check_legacy_room(project, admin, verdict, tracking)
    check_room_history(project, admin, verdict, tracking, next(pair for pair in pairs if pair[0] != project))
    for room, other_verdict, other_tracking in pairs:
        if room.pk == project.pk:
            continue
        for invalid in ((other_verdict, tracking), (verdict, other_tracking), (other_verdict, other_tracking),
                        (verdict, other_tracking.replace(room.pk, project.pk))):
            with check.assertRaises(ValueError):
                publish_room(project, *invalid, admin=admin)
    with check.assertRaises(ValueError):
        publish_room(project, verdict.replace(f"corte={review.sequence}", f"corte={delivery.sequence}"),
                     tracking, admin=admin)
    check.assertEqual(list(history.values()), before)
    check.assertFalse(history.filter(kind="trial.result").exists())

    calculation = check_openresearch(directory, project, delivery, rows.get(kind="help.review"),
                                     rows.get(sequence=review.data["objection"]), others[0])
    pending_cut = rows.last().sequence
    check.assertIsNone(room_synthesis(project))
    address = publish_room(project, verdict, tracking, admin=admin)
    check.assertEqual(contabilidad(), saldo)
    connection.close()
    saved = published_room(project)
    result = history.get(kind="trial.result")
    check.assertEqual((result.project_id, result.event_id, result.sequence, result.data["state"]),
                      (project.pk, project.root_id, saved["cited"], "working"))
    check.assertEqual(address, f"/p/{project.pk}/ediciones/{saved['edition']}/")
    check.assertIsNone(published_room(project, until=result.sequence - 1))
    check.assertEqual(published_room(project, until=result.sequence), saved)
    check.assertEqual(pending_cut, result.sequence - 1)
    check.assertIsNone(room_synthesis(project, until=pending_cut))
    for cut in (result.sequence, None):
        cited = room_synthesis(project, until=cut)
        check.assertEqual({key: cited[key] for key in saved}, saved)
        check.assertEqual(cited["agreement"], result.data["agreement"])
    check.assertEqual(ediciones.room(project, until=result.sequence), saved)
    check.assertIsNone(ediciones.room(project, edition=uuid4().hex, until=result.sequence))
    check.assertNotIn("comparison", result.data)
    check.assertIsNone(published(project))
    check.assertIsNone(dictamen.state(project.pk, project.root_id))
    check.assertFalse(history.filter(kind__startswith="closure.").exists())
    check.assertFalse(history.filter(kind__in=("correction.edition", "trial.revision")).exists())
    for room in others:
        check.assertIsNone(published_room(room))
    article = saved["article"]
    if selected == 2:
        # Dos salas REST homónimas, ambas con edición válida. Intercambiar solo la referencia.
        twin, twin_verdict, twin_tracking = pairs[0]
        check.assertEqual(twin.root.text, project.root.text)
        with transaction.atomic():
            publish_room(twin, twin_verdict, twin_tracking, admin=admin)
            peer = room_synthesis(twin)
            check.assertEqual(peer["article"]["contributor"]["alias"], article["contributor"]["alias"])
            check.assertEqual(peer["article"]["verdict"], twin_verdict)
            check.assertNotEqual(peer["article"]["receipt"], article["receipt"])
            check.assertIsNone(room_synthesis(twin, edition=saved["edition"]))
            check.assertIsNone(room_synthesis(project, edition=peer["edition"]))
            check.assertEqual(room_synthesis(project, edition=saved["edition"])["article"], article)
            transaction.set_rollback(True)
    check_room_calculation(article, result, review, delivery)
    check.assertEqual((article["hourly"], article["period"]), (int(calculation["obtenido"]), 2029))
    print("P1 · a2 de Sol · mismo comprobante y manifiesto · 6 EUR/h en 2029 · tarifa vigente abierta")
    uid = resolve(article["contributor"]["tracking"]).kwargs["tracking_id"]
    account = tracking_usage(project.pk, uid, user=admin, until=article["cut"])
    check.assertEqual((account["tracking_url"], account["founder"], account["level"]),
                      (tracking, False, "measured"))
    check.assertEqual(account["declared"], dict(confirmed=1234, source="environment", pending=0))
    measured = account["by_source"]["environment"]
    check.assertEqual((measured["runs"], measured["measured"]), (1, 1234))
    for other in others:
        check.assertIsNone(tracking_usage(other.pk, uid, user=admin))
    atlas = rows.get(kind="market.reserve", data__founder=True)
    own_id = resolve(atlas.data["tracking_url"]).kwargs["tracking_id"]
    own = tracking_usage(project.pk, own_id, user=admin, until=article["cut"])
    check.assertTrue(own["founder"])
    check.assertEqual(own["declared"], dict(confirmed=300, source="environment", pending=0))
    check.assertEqual(set(own["by_source"]), {"adapter"})
    check.assertEqual(own["by_source"]["adapter"]["measured"], 300)
    check.assertEqual((article["project"], article["event"], article["verdict"], article["cut"]),
                      (project.pk, project.root_id, verdict, review.sequence))
    check.assertEqual((article["receipt"], article["contributor"]["tracking"], article["contribution_version"]),
                      (delivery.data["receipt_id"], tracking, "a2"))
    check.assertEqual([c["number"] for c in article["credits"]], [review.data["target"], review.data["objection"]])
    check.assertEqual([s["source"] for s in article["evidence"]],
                      [delivery.data["input"]["evidence_ref"]["source_id"], rows.get(kind="help.review").data["source_id"]])
    check.assertEqual((article["period"], article["price"], article["hours"], article["hourly"]), (2029, 12, 2, 6))
    check.assertEqual(article["validation"], rows.get(kind="help.review").sequence)
    check.assertTrue(article["simulated"])
    check.assertFalse(article["confirmed"])
    check.assertEqual((result.rule_id, result.rule_version), ("sala-p1", 2))
    check.assertEqual(article["refutation"], dict(
        target=review.data["target"], claim=rows.get(sequence=review.data["target"]).reason,
        objection=review.data["objection"], reply=rows.get(sequence=review.data["objection"]).reason,
        claim_source=article["evidence"][0]["source"], reply_source=article["evidence"][1]["source"],
        independent=False))
    for hidden in ("agent_id", "session_id", "reservation_id", "run_id", "delivery_id", "technology",
                   "usage.declared", "by_source", "tokens", "session_usage"):
        check.assertNotIn(hidden, json.dumps(article))
    check.assertEqual(publish_room(project, verdict, tracking, admin=admin), address)
    check.assertEqual(contabilidad(), saldo)
    with check.assertRaises(ValueError):
        publish_room(project, verdict, next(link for room, _, link in pairs if room in others), admin=admin)
    check.assertEqual(list(history.exclude(pk=result.pk).values()), before)
    check.assertEqual([list(model.objects.order_by("pk").values()) for model in accounts], totals)
    check_room_page(project, address, article, others)
    from pruebas.descarga_case import check_room_export
    from servidor.conocimiento.descargas import room_download

    package = check_room_export(project, address, result, others[0])
    check.assertEqual(list(history.exclude(pk=result.pk).values()), before)

    def retry_publication():
        # Incluir el historial de las otras salas y las novedades posteriores a la cita.
        frozen = list(history.values())
        check.assertEqual(publish_room(project, verdict, tracking, admin=admin), address)
        check.assertEqual(list(history.values()), frozen)
        check.assertEqual(history.get(kind="trial.result"), result)
        check.assertEqual(published_room(project), saved)
        recovered = room_synthesis(project, edition=saved["edition"])["article"]
        check.assertEqual(recovered, article)
        check.assertIs(recovered["simulated"], True)
        check.assertIs(recovered["confirmed"], False)
        check.assertEqual(room_download(project, "zip", edition=saved["edition"]), package)
        check.assertEqual([list(model.objects.order_by("pk").values()) for model in accounts], totals)

    # La lectura reconstruye la cita. Publicar de nuevo exige el acuse vigente.
    with patch("servidor.agentes.relevo.DatabasePendingStore.lookup", return_value=None):
        with check.assertRaisesRegex(ValueError, "comprobante"):
            publish_room(project, verdict, tracking, admin=admin)
        check.assertEqual(published_room(project, edition=saved["edition"]), saved)
        check.assertEqual(room_download(project, "zip"), package)
    retry_publication()

    # Registrar otra formulación no cambia la raíz. Solo se reabren subpreguntas.
    with transaction.atomic():
        proposed = record_version(project_id=project.pk, question_id="P1", event_id=uuid4().hex, version=2,
                                  text="¿Qué sala conviene en 2030?", author_id="Sol", origin="Ensayo",
                                  reason="Otro periodo", rule_id="muestra", rule_version=1)
        with check.assertRaisesRegex(ValueError, "subpregunta"):
            reopen(project.pk, user=admin, previous_event=project.root_id, event_id=proposed.pk,
                   reason="Ensayo de nueva versión de la raíz")
        project.refresh_from_db()
        check.assertEqual((project.root.version, article["question_version"]), (1, 1))
        check.assertLess(article["cut"], result.sequence)
        check.assertIsNone(published_room(project, until=article["cut"]))
        check.assertEqual(published_room(project, until=result.sequence), saved)
        check.assertEqual(room_download(project, "zip"), package)
        transaction.set_rollback(True)

    forged = dict(article, hourly=12)
    with check.assertRaisesRegex(IntegrityError, "Registro histórico protegido"), transaction.atomic():
        rows.filter(pk=result.pk).update(data=dict(result.data, room=forged))
    with editing(others[0].pk) as locked:
        append(locked, locked.root_id, kind="trial.result", actor_id="muestra",
               reason="Copia alterada en una sala ajena", data=dict(result.data, room=forged))
        with check.assertRaises(ValueError):
            published_room(locked)
        check.assertEqual(client().get(address.replace(project.pk, locked.pk)).status_code, 404)
        check.assertEqual(client().get(f"/p/{locked.pk}/publicacion/").status_code, 404)
        transaction.set_rollback(True)

    with transaction.atomic():
        # Un dictamen posterior no cambia la historia citada ni requiere el acuse privado actual.
        with editing(project.pk) as locked:
            later = append(locked, project.root_id, kind="trial.review", actor_id="Nadir",
                           reason=review.reason, data=review.data)
        with patch("servidor.agentes.relevo.acknowledged_entry", side_effect=AssertionError):
            check.assertEqual(published_room(project), saved)
            check.assertEqual(room_download(project, "zip"), package)
            check.assertEqual(client().get(address).status_code, 200)
        retry_publication()
        frozen = list(history.values())
        # El enlace canónico de la edición forma parte de su huella.
        for link in (verdict.replace(f"corte={review.sequence}", f"corte={later.sequence}"),
                     verdict.replace("pregunta=P1&vista=red", "vista=red&pregunta=P1")):
            check.assertNotEqual(link, verdict)
            with check.assertRaisesRegex(ValueError, "dictamen simulado"):
                publish_room(project, link, tracking, admin=admin)
        check.assertEqual(list(history.values()), frozen)
        transaction.set_rollback(True)
    with transaction.atomic():
        with editing(project.pk) as locked:
            append(locked, project.root_id, kind=delivery.kind, actor_id=delivery.actor_id,
                   reason="Otra a2 después de la edición", data=delivery.data)
        with check.assertRaisesRegex(ValueError, "única entrega a2"):
            dictamen.room_delivery(project)
        retry_publication()
        with patch("servidor.agentes.relevo.DatabasePendingStore.lookup", return_value=None):
            with check.assertRaisesRegex(ValueError, "comprobante"):
                publish_room(project, verdict, tracking, admin=admin)
        transaction.set_rollback(True)
    with transaction.atomic():
        # Una nueva intervención no mueve el corte histórico ni crea otro resultado.
        with editing(project.pk) as locked:
            append(locked, project.root_id, kind="trial.translation", actor_id="muestra",
                   reason="Nueva traducción del título", data=dict(original="es", language="en", text="Later title"))
        retry_publication()
        check.assertNotIn("Later title", client().get(address, HTTP_ACCEPT_LANGUAGE="en").content.decode())
        transaction.set_rollback(True)
    with transaction.atomic():
        claim = rows.get(sequence=review.data["target"])
        with editing(project.pk) as locked:
            later = append(locked, project.root_id, kind=claim.kind, actor_id=claim.actor_id,
                           reason="Aporte posterior al corte de la edición", data=claim.data)
        check.assertGreater(later.sequence, result.sequence)
        retry_publication()
        check.assertEqual(client().get(address).status_code, 200)
        transaction.set_rollback(True)
    print("T050 · P1 · 1 edición de sala · 2 borradores · 0 cierres · 0 cargos adicionales")
