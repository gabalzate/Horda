"""T040. Fechas de vigencia, reapertura y conservación de la edición de ensayo."""
from dataclasses import replace
from datetime import date
from pathlib import Path
import sys

from django.core.exceptions import PermissionDenied
from django.db import connection

from kit.nucleo.paquetes import Artifact, approval, prepare
from pruebas.cierre_case import exercise as first_verdict
from pruebas.paquete_case import tariff
from pruebas.portal_case import administrator, check, setup
from pruebas.replica_case import sample_packet
from pruebas.test_independencia import facts


def correction(key, event, previous, *, start="2030-01-01", end="2030-12-31", output=None, amend=None):
    doc, files = tariff(key, event, previous=previous)
    doc["inputs"][1]["version"] = "5"
    doc["claims"][0]["value"] = "85"
    doc["incidents"] = [dict(kind="limitation", reason="Se utilizó la tarifa de otra categoría.",
                             effect="Hay que revisar el importe de B y la comparación.")]
    doc["run"].update(run_id="calculo-02", started_at="2030-06-07T14:00:00Z",
                      finished_at="2030-06-07T14:02:00Z")
    doc["inputs"].extend([
        dict(artifact_id="E123", reference="Tarifa de A", units="EUR por hora", version="4", provenance="declared"),
        dict(artifact_id="E125", reference="Tarifa de B", units="EUR por turno", version="1", provenance="declared"),
    ])
    files[1] = replace(files[1], version="5", content=files[1].content.replace(b"240", b"340"))
    files[2] = replace(files[2], content=output or b"horas,EUR_por_hora\n4,85\n2,170\n")
    files.extend([
        Artifact("E123", "document", "4", "oferta-A.txt", "declared", True,
                 "Cláusula 1. Se facturan 80 EUR por hora.\n".encode()),
        Artifact("E125", "document", "1", "categoria.txt", "declared", True,
                 f"Categoría de ensayo. {start} / {end}. 340 EUR por turno.\n".encode()),
    ])
    if amend:
        amend(doc, files)
    approved = frozenset(approval(doc["target"], f) for f in files)
    preview = prepare(doc, files, approved=approved)
    raw = preview.release(confirmed_sha256=preview.sha256)
    return dict(raw=raw, expected_target=doc["target"], confirmed_sha256=preview.sha256,
                as_of="2030-06-07T19:00:00Z")


def check_convergence(key, event, options, original):
    """Contrastar una cita ficticia con dos rutas y un aviso del orden anterior."""
    from django.db import transaction
    from unittest.mock import patch
    from kit.nucleo.paquetes import digest, encode
    from servidor.integridad import correccion
    from servidor.investigacion.acciones import append, editing, timeline

    price = original["price"]
    rate, _, comparison, edition, _ = original["uses"]
    control = dict(price, part="control")
    uses = [dict(comparison, source=price), rate, dict(comparison, target=control),
            dict(comparison, source=control), edition]
    check.assertEqual(correccion.comparison_event(dict(original, uses=uses)), comparison["target"]["event"])
    with editing(key) as project:
        # Dos destinos de eventos diferentes no pueden compartir la clave de conclusión.
        other = dict(control, event="otro")
        content = {k: v for k, v in original.items() if k != "edition"}
        content["uses"] = uses + [dict(comparison, target=other)]
        uid = digest(encode(content))
        append(project, event, kind="correction.edition", actor_id="Atlas",
               reason="Partes homónimas", data=dict(content, edition=uid))
        with check.assertRaisesRegex(ValueError, "parte propia"):
            correccion.question(key, event, **dict(options, edition=uid))
        check.assertFalse(timeline(key).filter(kind="correction.notice", data__edition=uid).exists())
        transaction.set_rollback(True)

    for legacy in (False, True):
        with editing(key) as project:
            content = {k: v for k, v in original.items() if k != "edition"}
            content["uses"] = uses + uses
            uid = digest(encode(content))
            append(project, event, kind="correction.edition", actor_id="Atlas",
                   reason="Cita con dos caminos", data=dict(content, edition=uid))
            params = dict(options, edition=uid)
            if legacy:
                origin = correccion.Reference(**price)
                edges = [correccion.Use(correccion.Reference(**u["source"]), correccion.Reference(**u["target"]),
                                        u["conditions"]) for u in uses]
                ordered = correccion.affected(origin, edges)
                with patch.object(correccion, "affected", return_value=[ordered[i] for i in (0, 3, 1, 4, 2)]):
                    notice = correccion.question(key, event, **params)
            else:
                notice = correccion.question(key, event, **params)
            rows = timeline(key).filter(kind="correction.notice", data__edition=uid)
            saved = rows.get()
            targets = saved.data["affected"]
            expected = (["TAB/B/importe", "P31", "c1", "edición", "control"] if legacy else
                        ["TAB/B/importe", "c1", "control", "P31", "edición"])
            check.assertEqual([entry["target"]["part"] for entry in targets], expected)
            p31, = [entry for entry in targets if entry["target"]["part"] == "P31"]
            check.assertEqual([edge["source"]["part"] for edge in p31["inputs"]], ["TAB/B/importe", "control"])
            check.assertEqual(correccion.question(key, event, **params), notice)
            with check.assertRaisesRegex(ValueError, "original"):
                correccion.question(key, event, **dict(params, reason="Motivo distinto"))
            other_actor = replace(params["session"], agent_id="Alba", session_id="otra-objeción")
            with check.assertRaisesRegex(ValueError, "original"):
                correccion.question(key, event, **dict(params, session=other_actor,
                                                       permission=lambda *a: a[-1] == "question"))
            check.assertEqual(rows.get().data, saved.data)
            transaction.set_rollback(True)


def check_relist(key, event, assignment, other_project):
    """La publicación de P30 y P31 es indivisible, incluso al reconectar."""
    from unittest.mock import patch
    from django.db import transaction
    from kit.nucleo.paquetes import digest, encode
    from servidor.agentes import mercado
    from servidor.integridad import correccion
    from servidor.investigacion.acciones import append, editing, timeline

    decision = assignment["decision"]
    published = timeline(key).filter(kind="market.publish", data__target_version="V5")
    publish = mercado.publish_task

    def interrupted(*args, **kwargs):
        if kwargs["task_id"] == f"revision-P31-{decision}":
            check.assertEqual(published.get().data["task_id"], f"revision-P30-{decision}")
            raise RuntimeError("Corte entre P30 y P31")
        return publish(*args, **kwargs)

    with patch.object(mercado, "publish_task", interrupted), check.assertRaisesRegex(RuntimeError, "Corte entre"):
        correccion.relist(key, event, **assignment)
    connection.close()
    check.assertFalse(published.exists())
    saved = correccion.read(key, event, edition=assignment["edition"])
    original = saved["original"]
    comparison, = [u for u in original["uses"] if u["target"]["part"] == "P31"]
    for change in (dict(edition="2.0"), dict(project=str(other_project))):
        foreign = dict(comparison, target=comparison["target"] | change)
        with check.assertRaisesRegex(ValueError, "otra edición"):
            correccion.comparison_event(dict(original, uses=[foreign]))
        mixed = {k: v for k, v in original.items() if k != "edition"}
        mixed["uses"] = original["uses"] + [foreign]
        uid = digest(encode(mixed))
        with editing(key) as locked:
            append(locked, event, kind="correction.edition", actor_id="Atlas",
                   reason="Dos destinos de P31", data=dict(mixed, edition=uid))
            exam = timeline(key).get(sequence=decision)
            row = append(locked, event, kind=exam.kind, actor_id=exam.actor_id,
                         reason=exam.reason, data=dict(exam.data, edition=uid))
            before = correccion.read(key, event, edition=uid)
            with check.assertRaisesRegex(ValueError, "única versión"):
                correccion.relist(key, event, **dict(assignment, edition=uid, decision=row.sequence))
            check.assertFalse(published.exists())
            check.assertEqual(correccion.read(key, event, edition=uid), before)
            check.assertEqual(correccion.read(key, event, edition=assignment["edition"]), saved)
            transaction.set_rollback(True)


def exercise(*, admin, later=False, visible=False, reviewer=None, successive=False, on_confirmed=None, question=None):
    from servidor.administracion.proyectos import activate
    from servidor.agentes.mercado import Session
    from servidor.integridad import correccion, dictamen
    from servidor.investigacion.acciones import timeline

    project, events, seq = first_verdict(admin=admin, confirmed_only=True, question=question)
    if on_confirmed:
        on_confirmed(project)
    key, event = project.pk, events["P30"]
    args = key, event
    other = activate(user=admin, question="¿Cómo aplicar la fórmula de coste por hora a otra sala?")
    initial = list(timeline(other.pk).values_list("sequence", flat=True))
    editor = Session("Atlas", "edicion", frozenset({"costes"}), 45, 2000)
    detector = replace(editor, agent_id="Vega", session_id="correccion")
    independent = replace(editor, agent_id="Nora", session_id="revision")

    clock = None
    if reviewer:
        independent, clock = reviewer(key, event)

    def permit(pid, eid, session, operation):
        target = (other.pk, other.root_id) if operation == "reference" else args
        return (pid, eid) == target and session == {
            "reference": editor, "edition": editor, "question": detector, "review": independent}[operation]

    source = sample_packet(*args, "60", changes={"OUT": b"horas,EUR_por_hora\r4,60\r2,120\r"})
    cite = dict(verdict=seq, session=editor, permission=permit, source=source, method_project=other.pk,
                study_date=date(2030, 6, 5))
    with check.assertRaises(PermissionDenied):
        correccion.cite(*args, **dict(cite, permission=lambda *_: False))
    with check.assertRaises(ValueError):
        correccion.cite(*args, **dict(cite, source=sample_packet(*args, "60")))
    for invalid in (dict(study_date=date(2100, 1, 1)), dict(source=dict(source, as_of="2000-01-01T00:00:00Z"))):
        with check.assertRaises(ValueError):
            correccion.cite(*args, **(cite | invalid))
    edition = correccion.cite(*args, **cite)
    check.assertEqual(edition, correccion.cite(*args, **cite))
    if visible:
        publish(project, events, edition, source=source)
    before = timeline(key).last().sequence
    original = correccion.read(*args, edition=edition)
    check.assertEqual(original["state"], "cited")
    previous = original["original"]["manifest_sha256"]
    boundary = correction(*args, previous, end="2030-06-05")
    check.assertTrue(correccion._check(original["original"], boundary)["applicable"])
    for bad in (correction(*args, "0"*64), correction(key, events["P31"], previous),
                correction(*args, previous, output=b"horas,EUR_por_hora\n4,85\n2,120\n"),
                correction(*args, previous, start="2031-01-01")):
        with check.assertRaises(ValueError):
            correccion.question(*args, edition=edition, session=detector, permission=permit, source=bad,
                                reason="Ensayo de expediente incorrecto")
    for amend in (lambda d, f: d["inputs"].pop(), lambda d, f: d["inputs"][-1].update(units="USD"),
                  lambda d, f: d["inputs"][-1].update(provenance="unavailable"),
                  lambda d, f: d["run"].update(status="failed"),
                  lambda d, f: d["run"].update(finished_at="2040-01-01T00:00:00Z"),
                  lambda d, f: d["plan"].update(criterion="Comparar seis días"),
                  lambda d, f: f.__setitem__(-1, replace(f[-1], role="figure")),
                  lambda d, f: d["claims"].append(dict(d["claims"][0], claim_id="c3", value="444"))):
        with check.assertRaises(ValueError):
            correccion.question(*args, edition=edition, session=detector, permission=permit,
                                source=correction(*args, previous, amend=amend), reason="Entrada incompatible")
    with check.assertRaises(ValueError):
        correccion.read(key, None, edition=edition)
    check.assertEqual(timeline(key).last().sequence, before)
    change = correction(*args, previous, start="2030-06-06" if later else "2030-06-05")
    options = dict(edition=edition, session=detector, permission=permit, source=change,
                   reason="Revisar categoría y vigencia de la oferta B.")
    if not visible and not later:
        check_convergence(key, event, options, original["original"])
    if successive:
        first = dict(options, source=correction(*args, previous, start="2030-06-06"))
        prior = correccion.question(*args, **first)
        prior_sha = correccion.read(*args, edition=edition)["notice"]["manifest_sha256"]
        prior_facts = replace(facts(independent.agent_id, prior_sha), authors=frozenset({"Atlas", "Vega", "Lira"}))
        keep = dict(session=independent, study_clock=clock, permission=permit, edition=edition, notice=prior,
                    reason="La oferta es posterior.", declaration=[], evidence_for=lambda *_: (prior_facts, False),
                    conclusions={part: dict(action="keep", reason="Sin cambio en el periodo.")
                                 for part in ("TAB/B/importe", "c1", "P31", "edición", "c2", "método")})
        kept = correccion.review(*args, **keep)
        check.assertEqual(dictamen.state(*args)["state"], "confirmed")
    notice = correccion.question(*args, **options)
    check.assertEqual(notice, correccion.question(*args, **options))
    with check.assertRaises(ValueError):
        correccion.question(*args, **dict(options, source=boundary))
    if visible:
        publish(project, events, edition)
    challenged = timeline(key).last().sequence
    check.assertEqual(dictamen.state(*args)["state"], "open")
    other_bytes = sample_packet(*args, "60")
    check.assertNotEqual(other_bytes["confirmed_sha256"], previous)
    from kit.nucleo.paquetes import digest, encode
    rewrapped = dict(manifest_sha256=other_bytes["confirmed_sha256"],
                     target_sha256=digest(encode(other_bytes["expected_target"])))
    check.assertEqual(dictamen._revision(timeline(key, event_id=event), rewrapped), "price_under_review")
    alert = correccion.read(*args, edition=edition)
    check.assertEqual(alert["state"], "review")

    def history():
        return list(timeline(key).values_list("sequence", "kind", "actor_id", "reason", "data"))

    if successive:
        check.assertIsNone(alert["outcomes"])
        check.assertIsNone(alert["reviewed_by"])
        saved = history()
        connection.close()
        check.assertEqual(correccion.question(*args, **first), prior)
        with check.assertRaisesRegex(ValueError, "original"):
            correccion.question(*args, **dict(first, reason="Motivo distinto al reintentar."))
        check.assertEqual(history(), saved)
        check.assertEqual(correccion.read(*args, edition=edition), alert)
        check.assertEqual(timeline(key).filter(kind="correction.notice", data__edition=edition).count(), 2)
        check.assertEqual(correccion.review(*args, **keep), kept)
        check.assertEqual(correccion.read(*args, edition=edition, until=kept)["state"], "keep")
        check.assertEqual(dictamen.state(*args, until=kept)["state"], "confirmed")
    check.assertEqual([r["target"]["part"] for r in alert["notice"]["affected"]],
                      ["TAB/B/importe", "c1", "P31", "edición"])
    check.assertEqual([[i["source"]["part"] for i in r["inputs"]] for r in alert["notice"]["affected"]],
                      [[], ["TAB/B/importe"], ["c1"], ["P31"]])
    check.assertEqual(alert["notice"]["values"]["two_hours"], 170)
    check.assertEqual(alert["notice"]["values"]["four_hours"], 85)
    check.assertEqual(alert["notice"]["valid_from"], "2030-06-06" if later else "2030-06-05")
    check.assertEqual(alert["notice"]["valid_until"], "2030-12-31")
    check.assertEqual(alert["notice"]["applicable"], not later)
    check.assertEqual(alert["notice"]["values"]["b"], 340)
    check.assertEqual(alert["notice"]["values"]["choice"], "A")
    change_sha = alert["notice"]["manifest_sha256"]
    evidence = replace(facts(independent.agent_id, change_sha), authors=frozenset({"Atlas", "Vega", "Lira"}))

    def explain(action, reason):
        if later:
            return dict(action="keep", reason="El importe corregido entró en vigor después del periodo.")
        return dict(action=action, reason=reason)

    conclusions = {
        "TAB/B/importe": explain("correct", "E125 corresponde a la categoría estudiada."),
        "c1": explain("reopen", "Revisar la división con el nuevo importe."),
        "P31": explain("reopen", "Para cuatro horas pasa a convenir A."),
        "edición": explain("reopen", "La conclusión de la síntesis depende de P31."),
        "c2": dict(action="keep", reason="E124 mantiene el cobro por turno."),
        "método": dict(action="keep", reason="El otro proyecto usa la fórmula con sus propios datos."),
    }
    review = dict(session=independent, study_clock=clock, permission=permit, edition=edition, notice=notice,
                  reason="Confirmar la fecha y la categoría.", declaration=[], conclusions=conclusions,
                  evidence_for=lambda *_: (evidence, False))
    for invalid in (dict(declaration=["operator"]), dict(evidence_for=lambda *_: (evidence, True)),
                    dict(evidence_for=lambda *_: (replace(evidence, links={}), False)),
                    dict(session=detector), dict(permission=lambda *_: False)):
        with check.assertRaises(PermissionDenied):
            correccion.review(*args, **(review | invalid))
    for invalid in (dict(notice="otro"), dict(conclusions={}),
                    dict(conclusions=dict(conclusions, método=dict(action="reopen", reason="No procede.")))):
        with check.assertRaises(ValueError):
            correccion.review(*args, **(review | invalid))
    for absent in evidence.authors:
        incomplete = replace(evidence, authors=evidence.authors - {absent})
        with check.assertRaises(PermissionDenied):
            correccion.review(*args, **dict(review, evidence_for=lambda *_: (incomplete, False)))
    signer = replace(independent, agent_id="Iris", session_id="nueva")
    for participant in (signer, detector, editor):
        proof = replace(evidence, reviewer=participant.agent_id)
        with check.assertRaises(PermissionDenied):
            correccion.review(*args, **dict(review, session=participant, permission=lambda *_: True,
                                          evidence_for=lambda *_: (proof, False)))
    check.assertEqual(timeline(key).last().sequence, challenged)
    sequence = correccion.review(*args, **review)
    saved = history()
    examined = correccion.read(*args, edition=edition)
    check.assertEqual(examined["reviewed_by"], independent.agent_id)
    connection.close()
    check.assertEqual(correccion.review(*args, **review), sequence)
    check.assertEqual(history(), saved)
    if successive:
        with check.assertRaises(ValueError):
            correccion.question(*args, **dict(options, source=boundary))
    if clock:
        later_at = timeline(key).get(sequence=sequence).data["at"] + 1000
        check.assertEqual(correccion.review(*args, **dict(review, study_clock=lambda: later_at)), sequence)
        check.assertEqual(history(), saved)
        check.assertEqual(correccion.read(*args, edition=edition), examined)
        changed_session = replace(independent, session_id="otra")
        with check.assertRaisesRegex(ValueError, "otra sesión"):
            correccion.review(*args, **dict(review, session=changed_session, permission=lambda *_: True,
                                            evidence_for=lambda *_: check.fail("Sesión ajena al examen")))
    elif reviewer:
        check.assertEqual(correccion.review(*args, **dict(review, study_clock=lambda: 1000)), sequence)
        check.assertNotIn("session_key", timeline(key).get(sequence=sequence).data)
    with check.assertRaises(PermissionDenied):
        correccion.review(*args, **dict(review, evidence_for=lambda *_: (evidence, True)))
    with check.assertRaises(PermissionDenied):
        correccion.review(*args, **dict(review, declaration=["operator"]))
    with check.assertRaises(ValueError):
        correccion.review(*args, **dict(review, reason="Modificar la decisión"))
    check.assertEqual(history(), saved)
    final = correccion.read(*args, edition=edition)
    check.assertEqual(final, examined)
    check.assertEqual(final["original"], original["original"])
    check.assertEqual(final["original"]["values"],
                      dict(a=320, b=240, four_hours=60, two_hours=120, unit="EUR por turno", choice="B"))
    check.assertEqual(final["outcomes"], conclusions)
    check.assertEqual(final["state"], "keep" if later else "reopen")
    check.assertEqual(correccion.read(*args, edition=edition, until=before), original)
    check.assertEqual(correccion.read(*args, edition=edition, until=challenged), alert)
    check.assertEqual(dictamen.state(*args, until=seq)["state"], "confirmed")
    check.assertEqual(dictamen.state(*args)["state"], "confirmed" if later else "open")
    check.assertEqual(list(timeline(other.pk).values_list("sequence", flat=True)), initial)
    assignment = dict(session=editor, edition=edition, decision=sequence, permission=lambda *a: a[-1] == "relist")
    if later:
        with check.assertRaises(ValueError):
            correccion.relist(*args, **assignment)
    else:
        from servidor.agentes.mercado import recommendations
        with check.assertRaises(PermissionDenied):
            correccion.relist(*args, **dict(assignment, session=replace(editor, questions=frozenset({"P30"}))))
        if not visible and not reviewer:
            check_relist(key, event, assignment, other.pk)
        jobs = correccion.relist(*args, **assignment)
        connection.close()
        check.assertEqual(jobs, correccion.relist(*args, **assignment))
        reader = Session("Lector", "consulta", frozenset({"costes"}), 45, 20000)
        offers = recommendations(key, session=reader, now=1000)
        check.assertEqual(sorted(t["question_id"] for t in offers if t["target_version"] == "V5"), ["P30", "P31"])
        check.assertEqual(timeline(key).filter(kind="market.publish", data__target_version="V5").count(), 2)
    if visible:
        publish(project, events, edition)
    if later:
        print("Cambio posterior · La tarifa histórica conserva su vigencia.")
    else:
        print("Edición 1.0 · A 320 EUR, B 240 EUR · Conviene B.")
        print("Corrección · A 320 EUR, B 340 EUR · Conviene A con cuatro horas.")
        print("P30 y P31 requieren revisión · El método del otro proyecto sigue vigente.")
    return project, events, edition


def publish(project, events, edition, *, source=None, historical=True):
    """Reproducir la 1.0 histórica de la muestra o emitir una primera edición nueva."""
    from servidor.conocimiento.publicacion import prepare_first_edition
    from servidor.integridad.correccion import comparison_event, read
    from servidor.investigacion.acciones import append, editing
    with editing(project.pk) as locked:
        case = read(project.pk, events["P30"], edition=edition)
        original = case["original"]
        if comparison_event(original) != events["P31"] or original["event"] != events["P30"]:
            raise ValueError("La edición identifica otras preguntas")
        phase = case["state"]
        info = dict(edition=edition, phase=phase, study=original["study_date"],
                    original=original["values"])
        if phase in ("reopen", "keep"):
            notice = case["notice"]
            info.update(valid_from=notice["valid_from"], valid_until=notice["valid_until"], change=notice["values"])
        if phase == "cited":
            from servidor.conocimiento import descargas
            from pruebas.informe_unicode import render_pdf
            from pruebas.valoracion_case import example
            # El anfitrión de la demostración autoriza exactamente estos dos CSV ficticios.
            approved = frozenset((
                descargas.approval(edition, "TAB", "4", b"oferta,importe,horas,unidad\nA,80,1,EUR\nB,240,4,EUR\n"),
                descargas.approval(edition, "OUT", "1", b"horas,EUR_por_hora\r4,60\r2,120\r"),
            ))
            prepared = prepare_first_edition(locked, original, source, approved=approved,
                                             unicode_pdf=render_pdf, historical=historical)
            if prepared is None:
                return
            example(project.pk, events["P30"], prepared["article"])
            info.update(prepared)
        for key, event in (("P30", events["P30"]), ("P31", events["P31"]), ("P1", project.root_id)):
            if phase in ("cited", "keep"):
                stage = "confirmed" if key == "P30" else "provisional"
                label = "Edición 1.0 de ensayo. Se aplicó un turno de 240 EUR."
            elif phase == "review":
                stage = "review"
                label = "Una objeción cuestiona el importe de B."
            else:
                stage = "working"
                label = "Reapertura por cambio de tarifa. Nueva síntesis pendiente."
            append(locked, event, kind="trial.result", actor_id="muestra",
                   reason="Comparación publicada en la demostración local.",
                   data=dict(state=stage, agreement="Una reserva de cuatro horas.", validation=label,
                             reviewing=phase in ("review", "reopen"), comparison=info))


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    _, user = administrator()
    exercise(admin=user)
    exercise(admin=user, later=True)
