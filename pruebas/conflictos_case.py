"""T038 · Verificar el registro privado de intereses mediante una sesión local del kit."""
from dataclasses import replace
import json
from pathlib import Path
import sys

from django.core.exceptions import PermissionDenied
from django.db import connection

from kit import ensayo
from kit.nucleo import instalar
from pruebas.participacion_case import Participant
from pruebas.portal_case import administrator, check, client, setup
from pruebas.replica_case import notify, original_objection, project_sample, reviewer, sample
from pruebas.test_independencia import facts
from servidor.integridad.independencia import Observation


def exercise(directory):
    from servidor.agentes import mercado
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.integridad.conflictos import TrialDeclaration, assess, status
    from servidor.investigacion.acciones import timeline

    _, admin = administrator()
    project, events = project_sample(admin)
    key, event = project.pk, events["P30"]
    original_objection(key, event)
    resources, trust = ensayo.publish(directory, ensayo.artifacts())
    profile = instalar.select_kit(json.loads(ensayo.artifacts()[instalar.BASE + "catalogo.json"]), instalar.PROFILE)
    now = 1800
    clock = lambda: now
    task = "cotejo"
    mercado.publish_task(key, event, actor_id="equipo", task_id=task, role="independent_reproducer",
                         target_version="V4", skill="cost", estimated_minutes=10,
                         estimated_tokens=5000, priority=1, reason="Revisar los importes")
    host = ConnectedTrial(key, event, clock=clock)
    guest = Participant(resources, trust, directory / "equipo", "Iris")
    guest.enter(host, "rest", clock, profile, task)
    packet = sample(key, event, "60")
    trial = TrialDeclaration(host, guest.session, guest.rid, packet, can_process=lambda: True)
    with check.assertRaises(PermissionDenied):
        trial.declare([])
    inputs = trial.inputs(prior_exposure=False)
    with check.assertRaises(PermissionError):
        trial.compare()
    brief = host.brief(guest.session, task_version="t1", research_margin=5000, handoff_margin=1000)
    check.assertEqual(brief["restriction"], "independent_inputs_only")
    for field in ("context", "changed", "removed", "pending", "reason"):
        check.assertFalse(brief[field])
    check.assertEqual(brief["checkpoint"].progress, ())
    check.assertEqual(notify(task), dict(cursor=3, applied=[1, 2, 3], missing=None))
    check.assertNotIn(b"R18", inputs)
    check.assertNotIn(b"60", inputs)
    calculation = trial.submit(reviewer(inputs))
    comparison = trial.compare()
    release = comparison["release"]
    check.assertLess(calculation, release)
    check.assertEqual(comparison["calculation"], calculation)
    check.assertIn("R18", str(comparison["channel"]))
    check.assertEqual(comparison["declared"], "60")
    check.assertIsNone(comparison["verdict"])
    scope = dict(release=release)
    auditor = mercado.Session("Lira", "privada", frozenset({"cost"}), 30, 6000, questions=frozenset({"P30"}))
    report = facts(guest.agent_id, packet.manifest_sha256)

    def evaluate(*, declaration, previous, **kwargs):
        values = dict(release=release, evaluator=auditor, authorize=lambda *a: a[-1] == auditor,
                      evidence_for=lambda *_: report)
        return assess(key, event, declaration=declaration, previous=previous, **(values | kwargs))

    original = evaluate(declaration=None, previous=None)
    check.assertEqual(status(key, event, **scope)["reasons"], ["missing_declaration"])
    guest.local.pause()
    with check.assertRaises(PermissionError):
        trial.declare([])
    guest.local.resume(authorized=True)
    with check.assertRaises(ValueError):
        trial.declare(["Nombre propio"])
    declared = trial.declare([])
    connection.close()
    check.assertEqual(trial.declare([]), declared)
    check.assertEqual(status(key, event, **scope)["reasons"], ["assessment_pending"])
    for invalid in (dict(authorize=lambda *_: 1), dict(evaluator=guest.session, authorize=lambda *_: True),
                    dict(evaluator=replace(auditor, questions=frozenset({"P31"})), authorize=lambda *_: True),
                    dict(evaluator=replace(auditor, agent_id="Atlas"), authorize=lambda *_: True)):
        with check.assertRaises(PermissionDenied):
            evaluate(declaration=declared, previous=original, **invalid)
    with check.assertRaises(ValueError):
        evaluate(declaration=None, previous=original)
    with check.assertRaises(ValueError):
        evaluate(declaration=declared, previous=original, evidence_for=lambda *_: facts("Otra"))
    accepted = evaluate(declaration=declared, previous=original)
    check.assertEqual(evaluate(declaration=declared, previous=original), accepted)
    eligible = status(key, event, **scope)
    check.assertTrue(eligible["eligible_external"])
    check.assertIsNone(eligible["verdict"])
    # La pertenencia del revisor a la autoría o al equipo fundador basta para excluirlo.
    previous = accepted
    for role, reason in (("founders", "internal_review"), ("authors", "self_check")):
        team = replace(report, **{role: frozenset({guest.agent_id})})
        previous = evaluate(declaration=declared, previous=previous, evidence_for=lambda *_: team)
        current = status(key, event, **scope)
        check.assertEqual(current["reasons"], [reason])
        check.assertFalse(current["eligible_external"])
        check.assertIsNone(current["verdict"])
    report = facts(guest.agent_id, packet.manifest_sha256, author_operator=Observation("shared", "L65"))
    with check.assertRaises(ValueError):
        evaluate(declaration=declared, previous=original)
    challenged = evaluate(declaration=declared, previous=previous)
    check.assertEqual(status(key, event, **scope)["reasons"], ["author_operator_shared"])
    with check.assertRaises(ValueError):
        trial.declare(["collaboration"])
    updated = trial.declare(["collaboration"], previous=declared)
    check.assertFalse(status(key, event, **scope)["eligible_external"])
    evaluate(declaration=updated, previous=challenged)
    final = status(key, event, **scope)
    check.assertCountEqual(final["reasons"], ["author_operator_shared", "declared_conflict"])
    check.assertEqual(status(key, event, **scope, until=accepted), eligible)
    check.assertEqual(status(key, event, **scope, until=challenged)["reasons"], ["author_operator_shared"])
    check.assertEqual(status(key, event, **scope, until=updated)["reasons"], ["assessment_pending"])
    with check.assertRaises(ValueError):
        evaluate(declaration=declared, previous=original)
    check.assertEqual(status(key, event, **scope), final)
    with check.assertRaises(ValueError):
        status(key, events["P31"], **scope)
    pages = client().get(guest.link).content.decode() + client().get(f"/p/{key}/?pregunta=P30").content.decode()
    for private in (guest.session.session_id, "L65", "declared_conflict", "author_operator_shared"):
        check.assertNotIn(private, pages)
    check.assertNotIn("L65", str(final))
    rows = timeline(key, event_id=event)
    check.assertEqual(rows.filter(kind="independence.assessment").count(), 6)
    check.assertEqual(rows.filter(kind="independence.declaration").count(), 2)
    check.assertFalse(rows.filter(kind__in=("trial.result", "closure.verdict")).exists())
    with check.assertRaises(ValueError):
        status(key, None, **scope)
    now += 600
    with check.assertRaises(Rejected):
        trial.declare([], previous=updated)
    print("P30 · 2 declaraciones · 6 evaluaciones · vínculo corregido · 0 dictámenes")
    from servidor.integridad import replica
    from servidor.integridad.conflictos import declare

    # El mismo agente entra con otra sesión, en otra tarea del mismo aporte.
    who = replace(guest.session, session_id="nueva-sesion")
    role = "independent_reproducer"
    mercado.publish_task(key, event, actor_id="equipo", task_id="segundo", role=role, target_version="V4",
                         skill="cost", estimated_minutes=10, estimated_tokens=5000, priority=1,
                         reason="Otro recálculo")
    second = mercado.reserve_task(key, session=who, task_id="segundo", task_version="t1", role=role,
                                  slot_id="slot_1", now=now)
    from pruebas.replica_case import sample_packet

    def punctuation(doc):
        doc["incidents"][0]["reason"] += "."

    amended = replica.prepare_sample(**sample_packet(key, event, "60", amend=punctuation))
    check.assertEqual(packet.inputs, amended.inputs)
    check.assertNotEqual(packet.manifest_sha256, amended.manifest_sha256)
    packet = amended
    params = dict(session=who, reservation_id=second["reservation_id"], now=now)
    inputs = replica.start(key, sample=packet, prior_exposure=False, **params)
    replica.calculate(key, answer=reviewer(inputs), **params)
    second_release = replica.contrast(key, sample=packet, **params)["release"]
    second_declaration = declare(key, categories=[], **params)
    report = facts(guest.agent_id, packet.manifest_sha256)
    seq = evaluate(release=second_release, declaration=second_declaration, previous=None)
    checked = status(key, event, release=second_release)
    check.assertFalse(checked["eligible_external"])
    check.assertCountEqual(checked["reasons"], ["prior_exposure", "contradictory_exposure"])
    assessment = rows.get(sequence=seq).data
    check.assertEqual(assessment["previous_reveal"], release)
    check.assertEqual(assessment["manifest_sha256"], amended.manifest_sha256)
    check.assertEqual(assessment["release"], second_release)
    check.assertEqual(status(key, event, **scope), final)
    print("La exposición documentada sobrevive al cambio de sesión.")

    # El grafo de ensayo no reedita nodos. Simular el historial de otra
    # edición para probar la evaluación sin cambiar la tarea activa.
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.history import record_version

    edition = "P30-edicion-2"
    record_version(project_id=key, event_id=edition, question_id="P30", version=2,
                   text="¿Cuánto cuesta la hora usada en la oferta B?", author_id="equipo",
                   origin="manual", rule_id="ensayo", rule_version=1, reason="Ajuste editorial")
    packet = sample(key, edition, "60")
    report = facts(guest.agent_id, packet.manifest_sha256)
    with editing(key) as locked:
        def register(eid, kind, **data):
            return append(locked, eid, actor_id=guest.agent_id, kind=kind,
                          reason="Historial sintético de exposición", data=data).sequence

        register(events["P31"], "replication.reveal", target_version="V4")
        register(event, "replication.reveal", target_version="V5")
        calculation = register(edition, "replication.calculation", target_version="V4")
        register(event, "replication.reveal", target_version="V4")
        third = register(edition, "replication.reveal", calculation=calculation, target_version="V4",
                         prior_exposure=False, manifest_sha256=packet.manifest_sha256)
        declaration = register(edition, "independence.declaration", release=third, categories=[])
    seq = assess(key, edition, release=third, evaluator=auditor, declaration=declaration,
                 previous=None, authorize=lambda *a: a[-1] == auditor, evidence_for=lambda *_: report)
    assessed = status(key, edition, release=third)
    check.assertFalse(assessed["eligible_external"])
    check.assertCountEqual(assessed["reasons"], ["prior_exposure", "contradictory_exposure"])
    check.assertEqual(timeline(key).get(sequence=seq).data["previous_reveal"], second_release)
    check.assertEqual(status(key, event, release=second_release), checked)
    print("P30 · Otra edición de la pregunta conserva la exposición previa a V4.")


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    setup(folder)
    exercise(folder)
