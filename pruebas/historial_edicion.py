"""T044. Procedencia, inventario y vigencia de las ediciones en ambos idiomas."""
from unittest.mock import patch
from uuid import uuid4

from pruebas.portal_case import check


def check_background_roles():
    from servidor.conocimiento.publicacion import cited_role

    for claim in (dict(answer="V4", confirmed=True), dict(answer="V5", status="confirmed")):
        check.assertEqual(cited_role(claim), "answer")
    for claim in ({}, dict(answer=None, confirmed=False), dict(answer=None, confirmed=True),
                  dict(answer="  ", confirmed=True), dict(answer=4, confirmed=True),
                  dict(answer="B", status="provisional"), dict(answer="B", confirmed=False),
                  dict(answer="V4", confirmed="true"), dict(answer="V4", confirmed=1),
                  dict(answer="V4", confirmed=False, status="confirmed")):
        check.assertEqual(cited_role(claim), "reference", claim)


def check_edition_background(base, revised, evidence):
    from copy import deepcopy
    from servidor.conocimiento.publicacion import edition_background

    before = deepcopy((base["article"], revised))
    background = edition_background(base["project"], base, revised=revised)
    check.assertEqual((base["article"], revised), before)
    for item, original in zip(background, evidence, strict=True):
        check.assertEqual((item["code"], item["version"]), (original["code"], original["version"]))
        check.assertEqual(getattr(item["source"], "pk", None), getattr(original["source"], "pk", None))
        check.assertEqual(item["answers"], ["P30"] if "P30" in original["results"] else [])
        check.assertEqual(item["references"], ["P31"] if "P31" in original["results"] else [])
        check.assertCountEqual(item["answers"] + item["references"], original["results"])
    clause, = [item for item in background if item["code"] == "E124"]
    check.assertEqual((str(clause["source"].pk), clause["answers"], clause["references"]),
                      (base["article"]["source"], ["P30"], ["P31"]))


def check_edition_inventory(base, revised=None):
    """Un código ambiguo invalida su edición, sin desplazar las citas de la otra."""
    from django.db import transaction
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.models import PublicSource
    from servidor.conocimiento import descargas, publicacion

    project, article = base["project"], base["article"]
    source = PublicSource.objects.get(pk=article["source"])
    plain = dict(base, files=None)
    clause, = [e for e in publicacion.edition_evidence(project, plain) if e["code"] == "E124"]
    check.assertEqual((clause["version"], clause["source"]), ("4", source))
    original, = [e for e in article["evidence"] if e["code"] == "E124"]
    for version in ("4", "5"):
        entries = article["evidence"] + [dict(original, version=version)]
        with check.assertRaisesRegex(ValueError, "versión única"):
            publicacion.edition_evidence(project, dict(plain, article=dict(article, evidence=entries)))

    def citations():
        result = []
        for row in publicacion.source_editions(project, source):
            item = row["evidence"]
            check.assertEqual((item["code"], item["version"], item["source"]), ("E124", "4", source))
            check.assertEqual(sorted(item["results"]), ["P30", "P31"])
            result.append((row["edition"], row["version"]))
        return result

    expected = [(base["edition"], "1.0")]
    if revised:
        expected.append((revised["edition"], "1.1"))
    check.assertEqual(citations(), expected)
    with transaction.atomic():
        twin = submit_source(project_id=project.pk, event_id=source.event_id, contribution_id=uuid4(),
                             citation=source.citation, passage=source.passage)
        check.assertNotEqual(twin.pk, source.pk)
        check.assertEqual(list(publicacion.source_editions(project, twin)), [])
        check.assertEqual(citations(), expected)
        transaction.set_rollback(True)
    if revised:
        for name, document, kept in (("_public", descargas._public(base), expected[1:]),
                                     ("revised_document", descargas.revised_document(project, revised), expected[:1])):
            inventory = document["inventory"]
            cited, = [item for item in inventory if item["code"] == "E124"]
            ambiguous = dict(document, inventory=inventory + [dict(cited, version="5")])
            with patch.object(descargas, name, return_value=ambiguous):
                check.assertEqual(citations(), kept)


def check_history_standing(base, revised=None):
    """Distinguir el dictamen citado, su vigencia al corte y una reapertura pública."""
    from copy import deepcopy
    from django.core.exceptions import ObjectDoesNotExist
    from django.db import transaction
    from django.utils import translation
    from pruebas.replica_case import join
    from servidor.administracion.ediciones import history
    from servidor.agentes.canales import post
    from servidor.conocimiento.publicacion import edition_history
    from servidor.integridad import dictamen
    from servidor.investigacion.acciones import timeline

    project, article = base["project"], base["article"]
    rows = timeline(project.pk)
    before = deepcopy((article, revised))
    last = rows.last()
    if revised:
        point = rows.get(event_id=project.root_id, kind="trial.revision", data__edition=revised["edition"],
                         data__previous=base["edition"]).sequence
        record, version = revised, revised["versions"]["P30"]
        old = edition_history(project, base, until=point)
        check.assertEqual((old["publication"]["sequence"], old["confirmed"], old["same_verdict"]),
                          (base["cited"], True, False))
    else:
        point = base["cited"]
        record = rows.get(kind="correction.edition", data__edition=base["edition"]).data
        version = next(c["question_version"] for c in article["claims"] if c["code"] == "P30")
        claims = [dict(c, question_version=version + 1) if c["code"] == "P30" else c for c in article["claims"]]
        foreign = edition_history(project, dict(base, article=dict(article, claims=claims)), until=point)
        check.assertIsNone(foreign["confirmed"])
        check.assertNotIn("verdict_date", foreign)
    signed = rows.get(kind="closure.verdict", sequence=record["verdict"], event__question_id="P30",
                      event__version=version, data__proposal=record["proposal"])
    check.assertLess(signed.sequence, point)
    with check.assertRaisesRegex(ValueError, "publicación"):
        edition_history(project, base, revised, until=point - 1)

    def read_status(cut):
        with translation.override("es"):
            info = history(project, base, revised, until=cut)
        check.assertEqual(info["publication"]["sequence"], point)
        check.assertEqual(info["verdict_date"], signed.occurred_at)
        return info

    past = read_status(point)
    check.assertEqual((past["confirmed"], past["same_verdict"], past["status"]),
                      (True, True, "P30 conserva el dictamen para un turno."))
    for failure in (dict(side_effect=ObjectDoesNotExist), dict(side_effect=ValueError),
                    dict(return_value=None), dict(return_value={})):
        with patch.object(dictamen, "state", **failure):
            unknown = read_status(point)
        check.assertIsNone(unknown["confirmed"])
        check.assertFalse(unknown["same_verdict"])
        check.assertNotIn("open_question", unknown)
        check.assertNotIn("later_objections", unknown)
        check.assertEqual(unknown["status"], "No se pudo comprobar la vigencia de P30.")
    if revised:
        # El segundo ciclo ya registró una declaración interna después de publicar la 1.1.
        check.assertEqual(read_status(last.sequence)["status"], "P30 requiere otro dictamen.")
        with transaction.atomic():
            reviewer, _ = join(project.pk, signed.event_id, "Nube")
            number = post(project.pk, signed.event_id, session=reviewer, request_id="fecha",
                          kind="objection", body="¿La tarifa aplica en esa fecha?",
                          target_sequence=article["credits"][0]["number"], target_version=version)["sequence"]
            for edition in (None, revised):
                prior = edition_history(project, base, edition, until=number - 1)
                check.assertFalse(prior.get("later_objections"))
                current = edition_history(project, base, edition, until=number)
                check.assertEqual(current["later_objections"], [number])
            opened = read_status(number)
            check.assertEqual((opened["confirmed"], opened["open_question"], opened["status"]),
                              (False, True, "P30 vuelve a estar abierta."))
            check.assertEqual(read_status(point), past)
            transaction.set_rollback(True)
    check.assertEqual((article, revised), before)
    check.assertEqual(rows.get(pk=signed.pk).data, signed.data)
    check.assertEqual(rows.last(), last)


def check_language_invariants(base, revised=None):
    """T042 · T044 · T050. El idioma solo cambia rótulos. Resultado, versión y evidencia se conservan."""
    from django.utils import translation
    from servidor.administracion import ediciones

    project, article = base["project"], base["article"]
    readings = {}
    for lang in ("es", "en"):
        with translation.override(lang):
            items = ediciones.evidence(project, base, revised=revised)
            titles = [item.pop("title") for item in items]
            state = ediciones.history(project, base, revised, until=None)
            check.assertTrue(state.pop("status"))
            readings[lang] = dict(evidence=items, history=state, titles=titles,
                                  room=ediciones.room(project, until=None))
    es, en = readings["es"], readings["en"]
    for key in ("evidence", "history", "room"):
        check.assertEqual(es[key], en[key], key)
    check.assertNotEqual(es["titles"], en["titles"])
    check_edition_background(base, revised, es["evidence"])
    if revised is not None:
        check_edition_inventory(base, revised)
        check_history_standing(base, revised)
    if revised is None:
        check.assertEqual([(i["code"], i["version"]) for i in es["evidence"]],
                          [(e["code"], e["version"]) for e in article["evidence"]])
        linked, = [i for i in es["evidence"] if i["source"] is not None]
        check.assertEqual((linked["code"], linked["version"], str(linked["source"].pk)),
                          ("E124", "4", article["source"]))
        for item in es["evidence"]:
            expected = {c["code"]: c["question_version"] for c in article["claims"]
                        if item["code"] in c["evidence"]}
            if item["code"] == "E124":
                expected = {k: v for k, v in expected.items() if k in article["destinations"]}
            check.assertEqual({k: v["question_version"] for k, v in item["results"].items()}, expected)
            check.assertEqual({k: v["confirmed"] for k, v in item["results"].items()},
                              {c["code"]: c["confirmed"] for c in article["claims"] if c["code"] in expected})
