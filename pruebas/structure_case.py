"""Acuerdos de formulación de una investigación ficticia sobre costes."""

from datetime import timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from django.db import connection
from django.test.html import parse_html

from pruebas.portal_case import administrator, check, client, reconnect, setup


def child(question_id, question, contribution):
    return dict(question_id=question_id, text=question, contribution=contribution,
                scope="Sede de ensayo, año 2030", general_objective=contribution,
                specific_objectives=["Comprobar la unidad y la fecha de cada dato"],
                assumptions=["La tarifa se aplica a esta sede"],
                closure_criteria=["Citar la fuente y especificar el periodo y la unidad"])


def debate(project, event, label):
    from servidor.investigacion.rondas import discuss, propose, reveal

    a = dict(general_objective=label, specific_objectives=["Documentar importes y unidades"],
             assumptions=["Un solo edificio"], sources=["Catálogo de la sede"])
    b = dict(general_objective="Explorar ofertas", specific_objectives=["Comparar proveedores"],
             assumptions=[], sources=["Convocatoria pública"],
             branches=[{"text": "¿Quién ofrece descuentos?", "contribution": "Listar proveedores"},
                       {"text": "¿Hay alternativas?", "contribution": "Comparar tarifas"}])
    args = project.pk, event
    original = propose(*args, actor_id="Vega", proposal=a)
    other = propose(*args, actor_id="Lira", proposal=b)
    reveal(*args, actor_id="equipo", reason="Dos perspectivas disponibles")
    extension = discuss(*args, actor_id="Vega", target=other.sequence, action="ampliar",
                        comment="Incluir el periodo", evidence="Boletín mensual")
    return dict(actor_id="equipo", selected=original.sequence, scope="Sede de ensayo",
                reason="Separamos el precio y los cálculos derivados.",
                dissent=["Lira propone incluir otros proveedores"],
                closure_criteria=["Cifras fechadas y trazables"]), other, extension


def split_example(project):
    from servidor.investigacion.estructura import decide

    args = project.pk, project.root_id
    submissions, other, extension = debate(project, project.root_id, "Calcular el coste total")
    children = [
        child("P17", "¿Cuál es la tarifa por hora?", "Identificar la tarifa vigente"),
        child("P23", "¿Qué coste anual tiene el uso de la sede?", "Estimar el coste anual"),
        child("P30", "¿Qué descuento está disponible?", "Verificar los descuentos"),
        child("P31", "¿Qué alternativas hay?", "Comparar alternativas"),
    ]
    record = decide(*args, **submissions, children=children)
    check.assertEqual(record.data["alternatives"], [other.sequence])
    check.assertEqual(record.data["discussion"], [extension.sequence])
    return record


def recover_division(project, choices, alternative):
    """Perder la respuesta y repetir únicamente la entrada de la simulación."""
    from servidor.investigacion import estructura, rondas
    from servidor.investigacion.acciones import timeline
    from servidor.telemetria.models import QuestionEvent

    args = project.pk, project.root_id
    estructura.simulate_split(*args, **choices)
    connection.close()
    records = timeline(project.pk)
    confirmed = records.get(kind="tree.decision")
    history = list(records.values())
    versions = QuestionEvent.objects.filter(project_id=project.pk).order_by("question_id")
    questions = list(versions.values())
    decision = estructura.simulate_split(*args, **choices)
    check.assertEqual((decision.pk, decision.sequence, decision.occurred_at, decision.data),
                      (confirmed.pk, confirmed.sequence, confirmed.occurred_at, confirmed.data))
    with check.assertRaisesRegex(ValueError, "ya tiene una decisión de estructura"):
        estructura.simulate_split(*args, version=choices["version"], selected=alternative)
    with check.assertRaises(ValueError):
        estructura.simulate_split(*args, version=choices["version"] + 1, selected=choices["selected"])
    for step in (rondas.simulate_proposals, rondas.simulate_reveal, rondas.simulate_discussion):
        with check.assertRaises(ValueError):
            step(*args, version=choices["version"])
    connection.close()
    check.assertEqual(list(records.values()), history)
    check.assertEqual(list(versions.values()), questions)
    return decision


def division_request(decision):
    """Reenviar solo los campos del acuerdo que recibió el servidor."""
    request = {k: decision.data[k] for k in ("selected", "dissent", "scope", "closure_criteria")}
    children = [{k: v for k, v in spec.items() if k not in ("event_id", "version")}
                for spec in decision.data["children"]]
    return dict(request, actor_id=decision.actor_id, reason=decision.reason, children=children)


def retry_original(project, decision, *, simulation=None):
    """Repetir un acuerdo después de otras divisiones y de reabrir una hija."""
    from servidor.investigacion import estructura, grafo, rondas
    from servidor.investigacion.acciones import timeline
    from servidor.telemetria.models import QuestionEvent

    key = project.pk
    connection.close()
    records = timeline(key)
    versions = QuestionEvent.objects.filter(project_id=key).order_by("pk")
    history, questions = list(records.values()), list(versions.values())
    args = key, decision.event_id
    expected = decision.pk, decision.sequence, decision.data
    if simulation is not None:
        repeated = estructura.simulate_split(*args, **simulation)
        check.assertEqual((repeated.pk, repeated.sequence, repeated.data), expected)
    again = estructura.decide(*args, **division_request(decision))
    check.assertEqual((again.pk, again.sequence, again.data), expected)
    connection.close()
    check.assertEqual(list(records.values()), history)
    check.assertEqual(list(versions.values()), questions)

    cut = decision.sequence
    graph = grafo.snapshot(key, until=cut)
    parent = next(q for q, node in graph.nodes.items() if node["event_id"] == decision.event_id)
    children = decision.data["children"]
    ids = [spec["question_id"] for spec in children]
    check.assertEqual(graph.children[parent], ids)
    check.assertEqual(grafo.snapshot(key).children[parent], ids)
    for spec in children:
        node = graph.nodes[spec["question_id"]]
        check.assertEqual((node["event_id"], node["version"]), (spec["event_id"], spec["version"]))
        check.assertIsNone(rondas.public_round(key, spec["event_id"], until=cut - 1))
        check.assertIsNotNone(rondas.public_round(key, spec["event_id"], until=cut))


def retry_after_review(project, admin, choices, decision, objection):
    """Respetar la pausa vigente y el disenso que existía al decidir."""
    from django.core.exceptions import PermissionDenied
    from pruebas.panel_case import pause
    from pruebas.replica_case import join
    from servidor.investigacion import estructura, rondas
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.objeciones import answer_objection

    args = project.pk, project.root_id
    original = rondas.public_round(*args, with_milestones=True)
    pause(project, admin, "pause")
    with check.assertRaises(PermissionDenied):
        estructura.simulate_split(*args, **choices)
    pause(project, admin, "resume")
    reviewer, _ = join(*args, "Luz")
    answer = answer_objection(
        *args, session=reviewer, request_id="horario", objection_sequence=objection.sequence,
        authorize=lambda *call: call == (*args, reviewer, "debate.answer", objection.sequence),
        state="resuelta", response="Se midió de 9 a 10.", evidence="Registro de turnos, fila 1",
        justification="El registro identifica el tramo A.", effect="Se conserva el intervalo.")
    connection.close()
    current = rondas.public_round(*args, with_milestones=True)
    check.assertEqual(current["comments"][0]["objection_status"]["state"], "resuelta")
    check.assertEqual(estructura.simulate_split(*args, **choices), decision)
    check.assertEqual(timeline(project.pk).last().sequence, answer)
    check.assertEqual(rondas.public_round(*args, until=decision.sequence, with_milestones=True), original)


def simulated_divisions(admin):
    """El disenso no decide la respuesta. Solo se publican las ramas adoptadas."""
    from servidor.administracion.proyectos import activate_trial, open_trial_debate
    from servidor.integridad.dictamen import state
    from servidor.investigacion import estructura, grafo, navegacion, rondas
    from servidor.investigacion.acciones import timeline
    from servidor.telemetria.models import QuestionEvent

    for index, focus in enumerate(("réplica", "recursos")):
        project, pair = activate_trial(user=admin, attempt=uuid4(), question="¿Cómo comparar los recorridos?",
                                       context="Sendero de los olmos, tramo A, de 9 a 10")
        args = project.pk, project.root_id
        choices = dict(version=project.root.version, selected=pair[index])
        with check.assertRaisesRegex(ValueError, "dos propuestas"):
            estructura.simulate_split(*args, **choices)
        open_trial_debate(project.pk, user=admin)
        with check.assertRaisesRegex(ValueError, "objeción"):
            estructura.simulate_split(*args, **choices)
        objection = rondas.discuss(*args, actor_id="Vega", target=pair[index], action="refutar",
                                   comment="Falta acordar el horario.", evidence="Registro de turnos", scope="metodo")
        for invalid in ({"version": 2}, {"selected": True}, {"selected": pair[1-index]}):
            with check.assertRaises(ValueError):
                estructura.simulate_split(*args, **(choices | invalid))
        # Ambas opciones serían admisibles antes de decidir.
        rondas.discuss(*args, actor_id="Sol", target=pair[1-index], action="refutar",
                       comment="Falta delimitar el tramo.", evidence="Plano de ensayo", scope="metodo")
        before = rondas.public_round(*args)
        adopted, rejected = [before["proposals"][i]["proposal"] for i in (index, 1-index)]
        decision = recover_division(project, choices, pair[1-index])
        after = rondas.public_round(*args, with_milestones=True)
        check.assertEqual(after["proposals"], before["proposals"])
        check.assertEqual(after["comments"][0]["objection_status"]["state"], "pendiente")
        check.assertEqual(after["decision"]["scope"], project.context)
        check.assertIn(objection.reason, after["decision"]["dissent"][0])
        check.assertEqual(after["decision"]["reason"], decision.reason)
        check.assertEqual(list(grafo.snapshot(project.pk, until=decision.sequence - 1).nodes), ["P1"])
        graph = grafo.snapshot(project.pk)
        check.assertEqual(QuestionEvent.objects.filter(project_id=project.pk).count(), 3)
        check.assertEqual(graph.nodes["P1"]["specific_objectives"], adopted["specific_objectives"])
        children = decision.data["children"]
        check.assertEqual([dict(text=c["text"], contribution=c["contribution"]) for c in children],
                          adopted["branches"])
        check.assertIn(focus, children[1]["specific_objectives"][0])
        for child in children:
            check.assertTrue(child["closure_criteria"] and child["specific_objectives"])
            check.assertTrue(set(rejected["specific_objectives"]).isdisjoint(child["specific_objectives"]))
            check.assertEqual(graph.nodes[child["question_id"]]["event_id"], child["event_id"])
        # Un reenvío del acuerdo por el mismo autor recupera las hijas ya asignadas.
        request = division_request(decision)
        check.assertEqual(estructura.decide(*args, **request), decision)
        for change in (dict(selected=pair[1-index]), dict(children=request["children"][::-1]),
                       dict(actor_id="Otro"), dict(dissent=[])):
            with check.assertRaises(ValueError):
                estructura.decide(*args, **(request | change))
        check.assertEqual(timeline(project.pk).last(), decision)
        check.assertEqual(QuestionEvent.objects.filter(project_id=project.pk).count(), 3)
        retry_after_review(project, admin, choices, decision, objection)

    leaf = children[0]
    args = project.pk, leaf["event_id"]
    first, _ = rondas.simulate_proposals(*args, version=leaf["version"])
    rondas.simulate_reveal(*args, version=leaf["version"])
    comment = rondas.discuss(*args, actor_id="Nara", target=first, action="ampliar",
                             comment="Anotar la hora local.", evidence="Ficha ficticia del tramo A")
    reasons = dict(bounded="Un solo tramo y una franja horaria.",
                   independent_check="Otro agente puede cotejar el registro fechado.",
                   little_gain="Separar la fecha de la hora duplicaría la consulta.")
    options = dict(selected=first, scope=leaf["scope"], closure_criteria=leaf["closure_criteria"],
                   actor_id="Equipo de ensayo", reason=" ".join(reasons.values()), dissent=[],
                   assessment=dict.fromkeys(reasons, True))
    for invalid in ({}, [], dict(reasons, bounded=" "), dict(reasons, other="otro")):
        with check.assertRaises(ValueError):
            estructura.decide(*args, **options, assessment_reasons=invalid)
    check.assertEqual(timeline(project.pk).last(), comment)
    pending = dict(options, assessment=dict(options["assessment"], little_gain=False))
    revised = estructura.decide(*args, **pending, assessment_reasons=dict(reasons, little_gain="Falta comprobarlo."))
    check.assertEqual(revised.data["decision"], "reconsider")
    check.assertFalse(estructura.open_leaves(grafo.snapshot(project.pk)))
    decision = estructura.decide(*args, **options, assessment_reasons=reasons)
    connection.close()
    visible = rondas.public_round(*args, with_milestones=True)["decision"]
    check.assertEqual((visible["assessment_reasons"], visible["assessment"]), (reasons, options["assessment"]))
    check.assertEqual(decision.data["discussion"], [comment.sequence])
    graph = grafo.snapshot(project.pk)
    check.assertEqual(list(estructura.open_leaves(graph)), [leaf["question_id"]])
    nodes, _ = navegacion.projection(graph)
    check.assertEqual((nodes[graph.root]["solved"], nodes[graph.root]["total"]), (0, 1))
    check.assertIsNone(state(*args))


def proposed_branch_history(admin):
    """La espera y la procedencia se conservan al convertir ramas en hijas."""
    from servidor.administracion.proyectos import activate
    from servidor.investigacion import estructura, grafo
    from servidor.investigacion.acciones import timeline
    from servidor.telemetria.models import QuestionEvent

    project = activate(user=admin, question="¿Qué alternativas de sala conviene comparar?")
    key = project.pk
    read = debate_reader(key)
    args = key, project.root_id
    plan, other, extension = debate(project, project.root_id, "Calcular el coste total")

    def spec(index, criteria):
        return dict(branch_index=index, scope="Sede de ensayo, año 2030",
                    general_objective="Explorar ofertas",
                    specific_objectives=["Comprobar la fuente y el periodo de cada tarifa"],
                    assumptions=["Las ramas proceden de la propuesta revelada"],
                    closure_criteria=criteria)

    records = timeline(key)
    versions = QuestionEvent.objects.filter(project_id=key).order_by("pk")
    history, questions = list(records.values()), list(versions.values())
    invalid = (
        [dict(branch_index=0), dict(branch_index=0)],
        [dict(branch_index=-1)],
        [dict(branch_index=True)],
        [dict(branch_index=0, text="Texto sustituido")],
        [dict(branch_index=0, contribution="Aporte sustituido")],
        [dict(question_id="P90")],
    )
    for specs in invalid:
        with check.assertRaises(ValueError):
            estructura.proposed_children(*args, other.sequence, specs)
    with check.assertRaises(ValueError):
        estructura.proposed_children(*args, plan["selected"], [dict(branch_index=0)])
    check.assertEqual(list(records.values()), history)
    check.assertEqual(list(versions.values()), questions)

    request = dict(plan, selected=other.sequence)
    parts = estructura.proposed_children(
        *args, other.sequence,
        [spec(1, ["Citar la tarifa y su periodo"]), spec(0, [])])
    check.assertEqual([part["question_id"] for part in parts], ["P2", "P3"])
    pending = estructura.decide(*args, **request, children=parts)
    check.assertEqual((pending.data["decision"], pending.data["children"]), ("reconsider", []))
    check.assertTrue(pending.data["missing_criteria"])
    check.assertIn("la hija propuesta P3", pending.reason)
    check.assertEqual(pending.data["proposed_children"], parts)
    check.assertEqual(list(versions.values()), questions)
    check.assertFalse(estructura.open_leaves(grafo.snapshot(key)))
    check.assertEqual(estructura.decide(*args, **request, children=parts), pending)
    check.assertEqual(records.last(), pending)

    parts = estructura.proposed_children(
        *args, other.sequence,
        [spec(1, ["Citar la tarifa y su periodo"]),
         spec(0, ["Contrastar el proveedor y la vigencia"])])
    split = estructura.decide(*args, **request, children=parts)
    check.assertEqual(split.data["decision"], "split")
    check.assertEqual(split.data["selected"], other.sequence)
    check.assertEqual(split.data["alternatives"], [plan["selected"]])
    check.assertEqual(split.data["discussion"], [extension.sequence])
    check.assertEqual(split.data["dissent"], plan["dissent"])
    check.assertEqual(split.data["general_objective"], "Explorar ofertas")
    check.assertEqual(split.data["specific_objectives"], ["Comparar proveedores"])
    check.assertEqual(split.data["scope"], "Sede de ensayo")
    check.assertEqual([part["text"] for part in split.data["children"]],
                      ["¿Hay alternativas?", "¿Quién ofrece descuentos?"])
    check.assertEqual([part["contribution"] for part in split.data["children"]],
                      ["Comparar tarifas", "Listar proveedores"])
    check.assertEqual({part["scope"] for part in split.data["children"]}, {"Sede de ensayo, año 2030"})
    check.assertEqual(versions.count(), 3)

    graph = grafo.snapshot(key)
    check.assertEqual(graph.children["P1"], ["P2", "P3"])
    check.assertFalse(estructura.open_leaves(graph))
    historical = grafo.snapshot(key, until=pending.sequence)
    check.assertEqual(historical.nodes["P1"]["decision"], "reconsider")
    check.assertEqual(historical.children["P1"], [])
    # Dos P1 en el mismo corte deben mostrar exclusivamente sus propios motivos.
    neighbor = activate(user=admin, question="¿Qué proveedores ofrecen transporte?")
    options, *_ = debate(neighbor, neighbor.root_id, "Contrastar los horarios")
    options.update(reason="Falta confirmar los horarios.", closure_criteria=[])
    waiting = estructura.decide(neighbor.pk, neighbor.root_id, **options)
    check.assertEqual(waiting.sequence, pending.sequence)
    local = read("P1", pending.sequence)
    foreign = debate_reader(neighbor.pk)("P1", pending.sequence)
    check.assertIn(pending.reason, local)
    check.assertNotIn(waiting.reason, local)
    check.assertIn(waiting.reason, foreign)
    check.assertNotIn(pending.reason, foreign)
    retry_original(project, split)

    atomic_agreements(project, split.data["children"][0], read)
    check.assertEqual(list(estructura.open_leaves(grafo.snapshot(key))), ["P2"])


def incomplete_division(project, branch):
    """Si a una hija le falta el criterio, la división entera espera la corrección."""
    from servidor.investigacion import estructura, grafo
    from servidor.investigacion.acciones import timeline
    from servidor.telemetria.models import QuestionEvent

    key = project.pk
    args = key, branch["event_id"]
    plan, *_ = debate(project, branch["event_id"], "Separar descuentos por periodo")
    parts = [child("P40", "¿Hay descuento anual?", "Calcular el descuento anual"),
             child("P41", "¿Hay descuento mensual?", "Calcular el descuento mensual")]
    criterion = parts[1].pop("closure_criteria")
    incomplete = parts[0].copy()
    del incomplete["contribution"]
    before = timeline(key).count()
    with check.assertRaisesRegex(ValueError, "definición de una subpregunta"):
        estructura.decide(*args, **plan, children=[incomplete, parts[1]])
    check.assertEqual(timeline(key).count(), before)
    check.assertNotIn("P40", grafo.snapshot(key).nodes)
    check.assertNotIn("P41", grafo.snapshot(key).nodes)
    for duplicate in ("P17", "P40"):
        with check.assertRaisesRegex(ValueError, "ya existe"):
            estructura.decide(*args, **plan, children=[parts[0], dict(parts[1], question_id=duplicate)])
    partial = estructura.decide(*args, **plan, children=parts)
    check.assertEqual((partial.data["decision"], partial.data["children"]), ("reconsider", []))
    check.assertIn("P41", partial.reason)
    check.assertEqual(estructura.decide(*args, **plan, children=parts), partial)
    check.assertEqual(QuestionEvent.objects.filter(project_id=key).count(), 5)
    check.assertEqual(timeline(key).filter(kind="round.start").count(), 5)
    check.assertEqual(grafo.snapshot(key).nodes["P30"], dict(branch, decision="reconsider"))
    parts[1]["closure_criteria"] = criterion
    split = estructura.decide(*args, **plan, children=parts)
    check.assertEqual(split.data["decision"], "split")
    check.assertEqual(grafo.snapshot(key).children["P30"], ["P40", "P41"])
    check.assertEqual(grafo.snapshot(key, until=partial.sequence).children["P30"], [])


def missing_closure_criteria(admin):
    """Un criterio anterior o tres valoraciones favorables no completan una propuesta."""
    from servidor.administracion.proyectos import activate
    from servidor.agentes.mercado import trial_leaves
    from servidor.integridad.dictamen import state
    from servidor.investigacion import estructura, grafo, navegacion, rondas
    from servidor.investigacion.acciones import timeline

    project = activate(user=admin, question="¿Cuánto cuesta reservar la sala del parque?")
    key = project.pk
    root_split = split_example(project)
    blocked, sibling, branch, _ = root_split.data["children"]
    args = key, blocked["event_id"]
    first, second = rondas.simulate_proposals(*args, version=1)
    assessment = dict(bounded=True, independent_check=True, little_gain=True)
    request = dict(actor_id="Equipo de ensayo", selected=second, scope=blocked["scope"],
                   reason="Se puede cotejar una sola tarifa.", dissent=["Falta precisar el periodo."],
                   assessment=assessment)
    with check.assertRaisesRegex(ValueError, "propuesta del debate"):
        estructura.decide(*args, **request)
    rondas.simulate_reveal(*args, version=1)
    turns = rondas.simulate_discussion(*args, version=1)
    before = rondas.public_round(*args, with_milestones=True)
    for invalid in ("Citar la fuente", False, [None], ["Citar la fuente", " "]):
        with check.assertRaises(ValueError):
            estructura.decide(*args, **request, closure_criteria=invalid)
    check.assertEqual(timeline(key).last().sequence, turns[-1])
    unassessed = estructura.decide(*args, **dict(request, assessment=None))
    check.assertEqual((unassessed.data["decision"], unassessed.data["assessment"]), ("reconsider", None))
    with check.assertRaises(ValueError):
        estructura.decide(*args, **dict(request, assessment=None), closure_criteria=blocked["closure_criteria"])
    stopped = estructura.decide(*args, **request)
    check.assertEqual(stopped.data["decision"], "reconsider")
    check.assertEqual(stopped.data["alternatives"], [first])
    check.assertEqual(stopped.data["discussion"], list(turns))
    check.assertIn("criterio de cierre", stopped.reason)
    connection.close()
    for absent in (None, [], ["  \t"]):
        check.assertEqual(estructura.decide(*args, **request, closure_criteria=absent), stopped)
    check.assertEqual(timeline(key).last(), stopped)
    visible = rondas.public_round(*args, with_milestones=True)
    check.assertEqual(visible["phase"], "Debate abierto")
    check.assertEqual(visible["proposals"], before["proposals"])
    check.assertEqual(visible["decision"]["selected"], second)
    check.assertEqual(visible["decision"]["closure_criteria"], [])
    check.assertEqual(visible["decision"]["adopted"], [])
    check.assertEqual(visible["decision"]["dissent"], request["dissent"])
    check.assertFalse(trial_leaves(key, until=stopped.sequence))
    with check.assertRaises(ValueError):
        estructura.simulate_split(*args, version=1, selected=second)
    note = rondas.discuss(*args, target=second, actor_id="Lira", action="ampliar",
                          comment="Precisar la fecha del boletín.", evidence="Índice del archivo municipal")
    check.assertEqual(estructura.decide(*args, **request), stopped)
    check.assertEqual(timeline(key).last(), note)

    # Mientras P17 espera, P30 se divide y P23 pasa a ser la única hoja disponible.
    incomplete_division(project, branch)
    retry_original(project, root_split)
    other = key, sibling["event_id"]
    choice, *_ = debate(project, sibling["event_id"], "Calcular el coste anual")
    active = estructura.decide(*other, **choice, assessment=assessment)
    due = stopped.occurred_at + timedelta(hours=24)
    check.assertIsNone(rondas.review_progress(*args, now=due - timedelta(microseconds=1)))
    review = rondas.review_progress(*args, now=due)
    check.assertEqual(review.data["reference"], stopped.sequence)
    check.assertEqual(review.data["reason"], "Criterio pendiente")
    check.assertEqual(review.data["next_action"], "Revisar la propuesta de referencia antes de decidir.")
    check.assertEqual(rondas.review_progress(*args, now=due + timedelta(hours=1)), review)
    check.assertIsNone(rondas.review_progress(*other, now=active.occurred_at + timedelta(days=2)))
    connection.close()
    graph = grafo.snapshot(key)
    check.assertEqual(graph.nodes["P17"], dict(blocked, decision="reconsider"))
    check.assertEqual(list(trial_leaves(key, until=graph.cut)), ["P23"])
    nodes, _ = navegacion.projection(graph)
    check.assertEqual((nodes[graph.root]["solved"], nodes[graph.root]["total"]), (0, 1))
    check.assertIsNone(state(*args))

    # La corrección explícita permite avanzar y deja intactos los cortes anteriores.
    fixed = estructura.decide(*args, **request, closure_criteria=["Contrastar la tarifa con el boletín fechado."])
    check.assertEqual(fixed.data["decision"], "atomic")
    check.assertIn(note.sequence, fixed.data["discussion"])
    with check.assertRaisesRegex(ValueError, "ya tiene una decisión"):
        estructura.decide(*args, **request)
    check.assertEqual(timeline(key).last(), fixed)
    check.assertIsNone(rondas.public_round(*args)["diagnosis"])
    check.assertEqual(rondas.public_round(*args, until=review.sequence)["diagnosis"], review.data)
    check.assertEqual(rondas.public_round(*args, until=stopped.sequence, with_milestones=True), visible)
    check.assertEqual(rondas.public_round(*args, until=turns[-1], with_milestones=True), before)
    check.assertEqual(set(trial_leaves(key, until=fixed.sequence)), {"P17", "P23"})
    for language, label in (("es", "Criterio pendiente"), ("en", "Outstanding criterion")):
        page = client().get(f"/p/{key}/", dict(pregunta="P17", corte=review.sequence),
                            HTTP_ACCEPT_LANGUAGE=language)
        check.assertEqual(page.status_code, 200)
        check.assertIn(label, page.content.decode())
        check.assertIn(stopped.reason, page.content.decode())


def interrupted_division(admin):
    """Interrumpir el lote tras el alta y la ronda de la primera de dos hijas."""
    from unittest.mock import patch

    from django.core.exceptions import PermissionDenied
    from servidor.administracion.estado import apply_change, preview
    from servidor.administracion.proyectos import activate_trial, open_trial_debate
    from servidor.investigacion import estructura, grafo, navegacion, rondas
    from servidor.investigacion.acciones import timeline
    from servidor.telemetria.models import QuestionEvent

    project, (_, selected) = activate_trial(user=admin, attempt=uuid4(), question="¿Qué sala ofrece más turnos?")
    key, root = project.pk, project.root_id
    opening = open_trial_debate(key, user=admin)
    turns = rondas.simulate_discussion(key, root, version=project.root.version)
    choice = dict(version=project.root.version, selected=selected)
    original = rondas.public_round(key, root, with_milestones=True)
    before = list(timeline(key))
    versions = QuestionEvent.objects.filter(project_id=key)

    def interrupt(locked, event_id, **fields):
        start = rondas.begin_round(locked, event_id, **fields)
        check.assertEqual(list(timeline(key)), [*before, start])
        check.assertCountEqual(versions.values_list("pk", flat=True), [root, event_id])
        check.assertEqual(list(grafo.snapshot(key).nodes), ["P1"])
        # Incluso en la conexión que escribe, la secuencia prevista aún no publica la hija.
        for cut in (start.sequence, None, start.data["visible_from"]):
            check.assertIsNone(rondas.public_round(key, event_id, until=cut), f"Corte {cut}")
        raise RuntimeError("Interrupción tras la primera hija")

    with patch.object(estructura, "begin_round", interrupt):
        with check.assertRaisesRegex(RuntimeError, "Interrupción tras la primera hija"):
            estructura.simulate_split(key, root, **choice)
    connection.close()
    check.assertEqual(list(timeline(key)), before)
    check.assertEqual(versions.get().pk, root)
    check.assertEqual(rondas.public_round(key, root, with_milestones=True), original)

    def change(action):
        plan = preview(key, user=admin, action=action)
        check.assertEqual(plan["last_progress"], opening.sequence)
        apply_change(key, user=admin, action=action, reason="Revisar el ensayo interrumpido",
                     expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])

    change("pause")
    with check.assertRaises(PermissionDenied):
        estructura.simulate_split(key, root, **choice)
    change("resume")
    connection.close()
    checkpoint = timeline(key).last().sequence
    result = estructura.simulate_split(key, root, **choice)
    connection.close()
    records = timeline(key)
    decision = records.get(kind="tree.decision")
    check.assertEqual(decision, result)
    check.assertEqual((decision.event_id, decision.data["decision"], decision.data["selected"]),
                      (root, "split", selected))
    check.assertEqual(decision.data["discussion"], list(turns))
    children = decision.data["children"]
    ids = [child["event_id"] for child in children]
    check.assertCountEqual(versions.values_list("pk", flat=True), [root, *ids])
    first, second, final = records.filter(sequence__gt=checkpoint)
    check.assertEqual(final, decision)
    check.assertEqual([(r.kind, r.event_id, r.data["visible_from"]) for r in (first, second)],
                      [("round.start", event, decision.sequence) for event in ids])
    cut, dates, *_ = navegacion.public_cut(project, {})
    check.assertEqual(cut, decision.sequence)
    for start in (first, second):
        check.assertNotIn(start.sequence, dates)
        check.assertEqual(list(grafo.snapshot(key, until=start.sequence).nodes), ["P1"])
        check.assertEqual(rondas.public_round(key, root, until=start.sequence, with_milestones=True), original)
        for event in ids:
            check.assertIsNone(rondas.public_round(key, event, until=start.sequence))
    graph = grafo.snapshot(key, until=cut)
    check.assertEqual(graph.children["P1"], ["P2", "P3"])
    for child in children:
        check.assertEqual(graph.nodes[child["question_id"]]["event_id"], child["event_id"])
        visible = rondas.public_round(key, child["event_id"], until=cut)
        check.assertEqual(visible["criteria"], " · ".join(child["closure_criteria"]))


def restart_walk(admin):
    """Un proceso nuevo solo recibe el proyecto y los límites del recorrido."""
    from django.core.exceptions import PermissionDenied
    from pruebas.panel_case import pause
    from servidor.administracion.proyectos import activate_trial, open_trial_debate
    from servidor.investigacion import estructura, grafo, rondas
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.criterios import trial_discussion
    from servidor.telemetria.models import QuestionEvent

    project, (_, selected) = activate_trial(user=admin, attempt=uuid4(), question="¿Cómo comparar dos salas?")
    key = project.pk
    records = timeline(key)
    versions = QuestionEvent.objects.filter(project_id=key).order_by("question_id", "version")
    directory = Path(connection.settings_dict["NAME"]).parent

    def restart():
        connection.close()
        result = subprocess.run(
            [sys.executable, "-B", "-W", "error", "-m", "pruebas.structure_case", str(directory),
             "--recorrer", key],
            env={"PATH": os.defpath, "TMPDIR": str(directory)}, timeout=10, capture_output=True, text=True)
        check.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    opening = open_trial_debate(key, user=admin)
    check.assertEqual(rondas.simulate_walk(key, limit=1, max_depth=0),
                      [(0, "P1", tuple(range(opening.sequence + 1, opening.sequence + 4)))])
    split = estructura.simulate_split(key, project.root_id, version=1, selected=selected)
    left, right = split.data["children"]
    first, second = left["event_id"], right["event_id"]
    pair = rondas.simulate_proposals(key, first, version=1)
    rondas.simulate_reveal(key, first, version=1)
    stopped = estructura.decide(key, first, actor_id="Equipo de ensayo", selected=pair[0],
                               reason="Falta delimitar el periodo.", scope=left["scope"], dissent=[])
    check.assertEqual(stopped.data["decision"], "reconsider")
    rondas.simulate_proposals(key, second, version=1)
    before = list(records.values())
    check.assertEqual(rondas.simulate_walk(key, limit=1, max_depth=1), [])
    check.assertEqual(list(records.values()), before)
    check.assertFalse(rondas.public_round(key, second)["proposals"])

    # Ya se publicó el primer turno. Ni la rama anterior ni el corte de
    # profundidad deben consumir trabajo o provocar una división.
    rondas.simulate_reveal(key, second, version=1)
    script = trial_discussion(*rondas.public_round(key, second)["proposals"])
    comment = rondas.discuss(key, second, language="es", **script[0])
    check.assertEqual(rondas.simulate_walk(key, limit=1, max_depth=0), [])
    check.assertEqual(records.last(), comment)
    limited = grafo.snapshot(key)
    check.assertIsNone(limited.nodes[right["question_id"]]["decision"])
    check.assertNotIn(right["question_id"], estructura.open_leaves(limited))
    check.assertEqual(limited.walk(limit=3, max_depth=0)[1].pending,
                      ((1, left["question_id"]), (1, right["question_id"])))
    pause(project, admin, "pause")
    with check.assertRaises(PermissionDenied):
        rondas.simulate_walk(key, limit=1, max_depth=1)
    pause(project, admin, "resume")
    graph = grafo.snapshot(key)
    old = list(records.values())
    questions = list(versions.values())
    # En ambos reinicios sobra margen para más niveles y más debates.
    check.assertEqual(restart(), [[1, "P3", [graph.cut + 1, graph.cut + 2]]])
    saved = list(records.values())
    check.assertEqual(saved[:-2], old)
    check.assertEqual([(r["kind"], r["event_id"]) for r in saved[-2:]], [("round.comment", second)] * 2)
    turns = rondas.public_round(key, second)["comments"]
    check.assertEqual([turn["sequence"] for turn in turns], [comment.sequence, graph.cut + 1, graph.cut + 2])
    check.assertEqual([turn["reason"] for turn in turns], [step["comment"] for step in script])
    check.assertEqual(restart(), [])
    check.assertEqual(list(records.values()), saved)
    check.assertEqual(list(versions.values()), questions)
    current = grafo.snapshot(key)
    check.assertEqual(current.nodes, graph.nodes)
    check.assertEqual(current.walk(limit=10, max_depth=10), ([(0, "P1"), (1, "P2"), (1, "P3")], None))
    check.assertEqual([current.nodes[q]["decision"] for q in ("P1", "P2", "P3")],
                      ["split", "reconsider", None])
    check.assertFalse(rondas.public_round(key, first)["comments"])


def paused_simulation(admin):
    """R12. P23 acaba de abrir el debate y P17 ya podría dividirse."""
    from django.core.exceptions import PermissionDenied
    from pruebas.panel_case import pause
    from servidor.administracion.estado import intervention_history
    from servidor.administracion.proyectos import activate
    from servidor.investigacion import estructura, grafo, navegacion, rondas
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.history import record_version
    from servidor.telemetria.models import QuestionEvent

    project = activate(user=admin, question="¿Cuánto cuesta el uso anual de la sala?")
    key = project.pk
    split = split_example(project)
    tariff, annual, *_ = split.data["children"]
    old, annual_id = tariff["event_id"], annual["event_id"]
    _, previous = rondas.simulate_proposals(key, old, version=1)
    rondas.simulate_reveal(key, old, version=1)
    rondas.simulate_discussion(key, old, version=1)
    original = rondas.public_round(key, old, with_milestones=True)
    objection = original["comments"][-1]
    check.assertEqual((objection["action"], objection["target"], objection["objection_status"]["state"]),
                      ("refutar", previous, "pendiente"))
    check.assertTrue(objection["reason"].strip())
    agreement = dict(actor_id="equipo", selected=previous, scope=tariff["scope"],
                     closure_criteria=tariff["closure_criteria"], dissent=[objection["reason"]],
                     reason="Comprobar por separado la unidad y el periodo de la tarifa.",
                     children=[child("P40", "¿Qué periodo cubre?", "Verificar el periodo de vigencia"),
                               child("P41", "¿Cuánto dura un turno?", "Convertir el precio a horas")])
    # Registrar el texto de P17 v2 aún no lo publica ni sustituye la ronda de v1.
    draft = record_version(project_id=key, question_id="P17", version=2, event_id=uuid4().hex,
                           text="¿Cuál es la tarifa por hora nocturna?", author_id="Sol",
                           origin="Ensayo", reason="Precisar el horario",
                           rule_id=split.rule_id, rule_version=split.rule_version)
    revision = dict(user=admin, previous_event=old, event_id=draft.pk, reason=draft.reason)
    pair = rondas.simulate_proposals(key, annual_id, version=1)
    opening = rondas.simulate_reveal(key, annual_id, version=1)
    opened = rondas.public_round(key, annual_id, with_milestones=True)
    check.assertEqual([p["sequence"] for p in opened["proposals"]], list(pair))
    check.assertEqual(opened["comments"], [])
    before = grafo.snapshot(key)
    records = timeline(key)
    annual_round = records.filter(event_id=annual_id)
    versions = QuestionEvent.objects.filter(project_id=key).order_by("pk")
    saved = list(versions.values())

    pause(project, admin, "pause")
    for _ in range(2):
        connection.close()
        with check.assertRaisesRegex(PermissionDenied, "pausa"):
            rondas.simulate_discussion(key, annual_id, version=1)
        with check.assertRaisesRegex(PermissionDenied, "pausa"):
            estructura.simulate_split(key, annual_id, version=1, selected=pair[1])
        with check.assertRaisesRegex(PermissionDenied, "pausa"):
            estructura.simulate_split(key, old, version=1, selected=previous)
        with check.assertRaisesRegex(PermissionDenied, "pausa"):
            estructura.decide(key, old, **agreement)
        with check.assertRaisesRegex(PermissionDenied, "pausa"):
            grafo.reopen(key, **revision)
        cut, _, live, _ = navegacion.public_cut(project, {})
        check.assertEqual(cut, opening.sequence)
        graph, nodes, _ = navegacion.public_questions(project, cut=cut, live=live)
        check.assertEqual(graph.nodes, before.nodes)
        check.assertEqual(graph.children, before.children)
        check.assertEqual(nodes["P17"]["event_id"], old)
        check.assertIsNone(rondas.public_round(key, draft.pk))
        check.assertEqual(rondas.public_round(key, annual_id, with_milestones=True), opened)
        check.assertEqual(list(versions.values()), saved)
    check.assertEqual(list(records.filter(sequence__gt=opening.sequence).values_list("kind", flat=True)),
                      ["project.pause", "project.effects"])

    pause(project, admin, "resume")
    connection.close()
    stopped, resumed = intervention_history(key, user=admin)
    check.assertEqual(resumed["reverses"]["sequence"], stopped["change"].sequence)
    check.assertEqual(records.last(), resumed["check"])
    progress = records.select_related("event").get(sequence=resumed["reverses"]["last_progress"])
    check.assertEqual(progress, opening)
    # Recuperar la ronda del avance auditado, sin volver a depositar ni revelar.
    turns = rondas.simulate_discussion(key, progress.event_id, version=progress.event.version)
    decision = estructura.simulate_split(key, progress.event_id, version=progress.event.version,
                                         selected=pair[1])
    check.assertEqual(decision.data["discussion"], list(turns))
    check.assertEqual(decision.data["alternatives"], [pair[0]])
    start = annual_round.get(kind="round.start")
    check.assertEqual(list(annual_round.values_list("sequence", flat=True)),
                      [start.sequence, *pair, opening.sequence, *turns, decision.sequence])
    check.assertEqual(grafo.snapshot(key, until=decision.sequence - 1).nodes, before.nodes)
    check.assertEqual(len(grafo.snapshot(key).children["P23"]), 2)
    paused_cut = stopped["check"].sequence
    check.assertEqual(rondas.public_round(key, annual_id, until=paused_cut, with_milestones=True), opened)

    # La decisión pendiente de P17 no se puede trasladar a la ronda nueva.
    change = grafo.reopen(key, **revision)
    connection.close()
    with check.assertRaisesRegex(ValueError, "no está vigente"):
        estructura.simulate_split(key, old, version=1, selected=previous)
    with check.assertRaisesRegex(ValueError, "no está vigente"):
        estructura.decide(key, old, **agreement)
    check.assertEqual(records.last(), change)
    _, selected = rondas.simulate_proposals(key, draft.pk, version=2)
    rondas.simulate_reveal(key, draft.pk, version=2)
    fresh = rondas.simulate_discussion(key, draft.pk, version=2)
    with check.assertRaisesRegex(ValueError, "propuestas de ensayo de esta versión"):
        estructura.simulate_split(key, draft.pk, version=2, selected=previous)
    with check.assertRaisesRegex(ValueError, "propuesta del debate de esta versión"):
        estructura.decide(key, draft.pk, **agreement)
    check.assertEqual(records.last().sequence, fresh[-1])
    check.assertEqual(grafo.snapshot(key).children["P17"], [])
    check.assertEqual(versions.count(), len(saved) + 2)
    valid = estructura.simulate_split(key, draft.pk, version=2, selected=selected)
    check.assertEqual(valid.data["discussion"], list(fresh))
    check.assertEqual(rondas.public_round(key, old, with_milestones=True), original)
    check.assertEqual(grafo.snapshot(key, until=paused_cut).nodes, before.nodes)

    # P17 v2 ya se dividió. Recuperar también la división anterior de P23 y la raíz.
    check.assertEqual(records.last(), valid)
    retry_original(project, decision, simulation=dict(version=1, selected=pair[1]))
    retry_original(project, valid, simulation=dict(version=2, selected=selected))
    retry_original(project, split)
    ids = [spec["question_id"] for record in (split, decision, valid) for spec in record.data["children"]]
    check.assertEqual(len(ids), len(set(ids)))
    nested_division(project, valid, old, agreement, original)


def nested_division(project, parent, old, agreement, original):
    """Una hija de P17 v2 se divide mientras su hermana espera el resultado."""
    from django.core.exceptions import PermissionDenied
    from servidor.investigacion import estructura, grafo, rondas
    from servidor.investigacion.acciones import timeline
    from servidor.telemetria.models import QuestionEvent

    key = project.pk
    records = timeline(key)
    versions = QuestionEvent.objects.filter(project_id=key).order_by("pk")
    leaf, sibling = parent.data["children"]
    branch, consumer = leaf["question_id"], sibling["question_id"]
    upper = grafo.snapshot(key, until=parent.sequence)
    check.assertEqual(upper.children["P17"], [branch, consumer])
    check.assertEqual(upper.nodes["P17"]["event_id"], parent.event_id)
    check.assertEqual(upper.input_versions(consumer), {})
    check.assertEqual(upper.children[branch], [])

    args = key, leaf["event_id"]
    version = leaf["version"]
    alternative, selected = rondas.simulate_proposals(*args, version=version)
    rondas.simulate_reveal(*args, version=version)
    turns = rondas.simulate_discussion(*args, version=version)
    history, questions = list(records.values()), list(versions.values())

    def unchanged():
        check.assertEqual(list(records.values()), history)
        check.assertEqual(list(versions.values()), questions)
        check.assertEqual(rondas.public_round(key, old, with_milestones=True), original)

    # El acuerdo de v1 no sirve en la versión retirada, su sustituta ni la hija.
    for event, message in ((old, "no está vigente"), (parent.event_id, "propuesta del debate de esta versión"),
                           (leaf["event_id"], "propuesta del debate de esta versión")):
        with check.assertRaisesRegex(ValueError, message):
            estructura.decide(key, event, **agreement)
        unchanged()

    # Una dependencia reutiliza la versión publicada. Una división no puede duplicarla.
    check.assertFalse(versions.filter(question_id="P90").exists())
    for existing in (consumer, branch, "P17", "P1"):
        with check.assertRaisesRegex(ValueError, "ya existe"):
            estructura.decide(*args, actor_id="equipo", selected=selected, scope=leaf["scope"],
                              reason="Contrastar el horario", dissent=[], closure_criteria=leaf["closure_criteria"],
                              children=[child(existing, "¿Qué turno se repite?", "Reutilizar la rama"),
                                        child("P90", "¿Qué turno es nuevo?", "Separar el turno nuevo")])
        unchanged()
    link = dict(consumer=consumer, prerequisite=branch, actor_id="equipo", reason="Usar el horario de la hermana")
    dependency = grafo.depend(key, **link)
    check.assertEqual(list(versions.values()), questions)
    history = list(records.values())
    with check.assertRaisesRegex(ValueError, "Ya existe esta dependencia"):
        grafo.depend(key, **link)
    with check.assertRaisesRegex(ValueError, "ciclo"):
        grafo.depend(key, **dict(link, consumer=branch, prerequisite=consumer))
    with check.assertRaisesRegex(PermissionDenied, "esperando un requisito"):
        rondas.simulate_proposals(key, sibling["event_id"], version=sibling["version"])
    unchanged()
    before = grafo.snapshot(key, until=dependency.sequence)
    check.assertEqual(before.input_versions(consumer), {branch: leaf["event_id"]})

    deeper = estructura.simulate_split(*args, version=version, selected=selected)
    check.assertEqual((deeper.event_id, deeper.data["decision"], deeper.data["selected"]),
                      (leaf["event_id"], "split", selected))
    check.assertEqual(deeper.data["discussion"], list(turns))
    check.assertEqual(deeper.data["alternatives"], [alternative])
    check.assertTrue(deeper.data["dissent"])
    grandchildren = [spec["question_id"] for spec in deeper.data["children"]]
    check.assertEqual(versions.count(), len(questions) + len(grandchildren))
    check.assertTrue(set(grandchildren).isdisjoint(upper.nodes))
    check.assertEqual(grafo.snapshot(key, until=deeper.sequence - 1).nodes, before.nodes)
    lower = grafo.snapshot(key, until=deeper.sequence)
    check.assertEqual(lower.children["P17"], [branch, consumer])
    check.assertEqual(lower.children[branch], grandchildren)
    check.assertEqual(lower.input_versions(consumer), before.input_versions(consumer))
    walk, cursor = lower.walk(limit=len(lower.nodes), max_depth=3)
    check.assertIsNone(cursor)
    check.assertCountEqual([qid for _, qid in walk], lower.nodes.keys())
    check.assertIn((2, branch), walk)
    for qid in grandchildren:
        check.assertIn((3, qid), walk)

    retry_original(project, deeper, simulation=dict(version=version, selected=selected))
    retry_original(project, parent, simulation=dict(version=2, selected=parent.data["selected"]))
    check.assertEqual(records.last(), deeper)
    check.assertEqual(rondas.public_round(key, old, with_milestones=True), original)
    for cut in (upper, before, lower):
        check.assertEqual(grafo.snapshot(key, until=cut.cut), cut)


def depth_limit(admin):
    """Una hija puede dividirse en el último nivel sin habilitar ni resolver sus hijas."""
    from time import time
    from kit import planificar
    from servidor.administracion.proyectos import activate
    from servidor.agentes import ejecucion, fundadores
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion import estructura, grafo, rondas
    from servidor.investigacion.acciones import timeline

    project = activate(user=admin, question="¿Cuánto cuesta cada sede?",
                       overrides={"tree": {"initial_depth": 1}})
    key = project.pk
    folder = Path(connection.settings_dict["NAME"]).parent / "perfiles"
    identities = planificar.install(folder)
    now = int(time())
    rates = {m: dict(version="manual", input=0, cache=0, output=0) for m in fundadores.PROFILES.values()}
    fundadores.connect(user=admin, identities=identities, daily_tokens=900, period_start=now - 10,
                       period_end=now + 86400, included_micros=0, included_only=True, rates=rates,
                       reason="Dos niveles de planificación manual")
    root = ejecucion.start(key, project.root_id, user=admin, target_version="V1", allow_children=True,
                           estimated_minutes=6, estimated_tokens=90, margin=10)

    def divide(event, parts):
        for author, topic in (("Atlas", "Precio por hora"), ("Nara", "Duración de los turnos")):
            payload = dict(project_id=key, event_id=event, agent=author.lower(), identity=identities[author],
                           alias=author, minutes=60, transport="rest", request_id=uuid4().hex,
                           proposal=dict(general_objective=topic, specific_objectives=["Verificar la fecha"],
                                         assumptions=[], sources=[]))
            planificar.execute(folder, "proponer", payload, review=lambda _: True)
        opening = rondas.reveal(key, event, actor_id="equipo", reason="Contrastar los dos originales")
        return estructura.decide(key, event, actor_id="equipo", selected=opening.data["sequences"][0],
                                 reason="Separar las tarifas", dissent=[], scope="Dos sedes",
                                 closure_criteria=["Comparar precios por hora"], children=parts)

    split = divide(project.root_id, [child("P2", "¿Cuánto cuesta la sede A?", "Precio en A"),
                                     child("P3", "¿Cuánto cuesta la sede B?", "Precio en B")])
    event = split.data["children"][0]["event_id"]
    grant = ejecucion.delegate(key, event, parent_event_id=project.root_id)
    check.assertEqual(grant["origin"]["execution_id"], root["execution_id"])
    check.assertEqual(grant["origin"]["depth"], 1)
    second = divide(event, [child("P4", "¿Qué cuesta la mañana?", "Tarifa de mañana"),
                            child("P5", "¿Qué cuesta la tarde?", "Tarifa de tarde")])
    before = grafo.snapshot(key)
    balance = FounderEvent.objects.count()
    for part in second.data["children"]:
        with check.assertRaisesRegex(Rejected, "depth_limit"):
            ejecucion.delegate(key, part["event_id"], parent_event_id=event)
        check.assertIsNone(before.nodes[part["question_id"]]["decision"])
        check.assertEqual(list(timeline(key, event_id=part["event_id"]).values_list("kind", flat=True)),
                          ["round.start"])
    check.assertEqual(grafo.snapshot(key), before)
    check.assertEqual(FounderEvent.objects.count(), balance)
    check.assertFalse(estructura.open_leaves(before))


def debate_reader(project_id):
    from pruebas.idioma_case import elements

    def read(question, cut, locale="es"):
        response = client().get(f"/p/{project_id}/", dict(pregunta=question, corte=cut),
                                HTTP_ACCEPT_LANGUAGE=locale)
        check.assertEqual(response.status_code, 200)
        debate_panel, = elements(parse_html(response.content.decode()), id="debate")
        return debate_panel

    return read


def exercise():
    from pruebas.idioma_case import elements
    from pruebas.round_case import check_evidence
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.estructura import decide, simulate_split
    from servidor.investigacion.rondas import discuss, public_round, review_progress
    from servidor.telemetria.models import QuestionEvent

    _, admin = administrator()
    project = activate(user=admin, question="¿Cuánto cuesta usar la sala?")
    read = debate_reader(project.pk)
    records = timeline(project.pk)
    args = project.pk, project.root_id
    candidate = child("P17", "¿Cuál es la tarifa?", "Fijar el precio")
    with check.assertRaises(ValueError):
        decide(*args, actor_id="equipo", selected=1, scope="Ensayo", closure_criteria=["Citar"],
               reason="Sin debate", dissent=[], children=[candidate, candidate])
    split = split_example(project)
    # La propuesta seleccionada por otro equipo no es un reenvío del simulador.
    with check.assertRaisesRegex(ValueError, "ya tiene una decisión de estructura"):
        simulate_split(*args, version=project.root.version, selected=split.data["selected"])
    extension = records.get(sequence=split.data["discussion"][0])
    early = read("P1", extension.sequence)
    check.assertIn("Vega propone ampliar la propuesta de Lira.", early)
    check.assertNotIn(split.reason, early)
    check.assertNotIn(split.data["dissent"][0], early)
    for language in ("es", "en"):
        panel = read("P1", split.sequence, language)
        summary, = elements(panel, id="sintesis-debate")
        check.assertIn(split.data["dissent"][0], summary)
        check.assertNotIn("Sin desacuerdos pendientes" if language == "es" else
                          "No outstanding disagreements", summary)
        check.assertIn("Contrastar los disensos" if language == "es" else "Check the dissent", summary)
        check.assertIn("Calcular el coste total", summary)
        check.assertNotIn("Boletín mensual", summary)
        check.assertIn("Se decidió dividir" if language == "es" else "The decision was to split", panel)
        for text in (split.reason, split.data["dissent"][0], split.data["closure_criteria"][0],
                     "Explorar ofertas", "¿Quién ofrece descuentos?", "Listar proveedores", "Boletín mensual"):
            check.assertIn(text, panel)
        pair = (split.data["selected"], *split.data["alternatives"])
        for number in pair:
            check.assertTrue(any(elements(panel, "a", href=f"#propuesta-{number}")))
            check.assertTrue(any(elements(panel, id=f"propuesta-{number}")))
        # La división conserva el boletín como cita de la ampliación a la otra propuesta.
        section, = elements(panel, id="comentarios-par")
        check_evidence(section, pair, [extension], english=language == "en")
        check.assertIn("No se registraron objeciones" if language == "es" else "No objections were recorded", section)
        check.assertNotIn("Corrección aceptada" if language == "es" else "Accepted correction", panel)
    check.assertEqual(QuestionEvent.objects.count(), 5)
    check.assertEqual(split.data["general_objective"], "Calcular el coste total")
    check.assertEqual(len(split.data["children"]), 4)
    check.assertEqual(public_round(*args, until=split.sequence - 1)["phase"], "Debate abierto")
    check.assertEqual(public_round(*args)["phase"], "Decisión de estructura")
    check.assertIsNone(review_progress(*args, now=split.occurred_at + timedelta(days=3)))
    check.assertEqual(len(public_round(*args)["proposals"]), 2)
    check.assertEqual(public_round(*args)["proposals"][1]["proposal"]["branches"][0]["text"],
                      "¿Quién ofrece descuentos?")
    for spec in split.data["children"]:
        check.assertIsNone(public_round(project.pk, spec["event_id"], until=split.sequence - 1))
        check.assertIsNotNone(public_round(project.pk, spec["event_id"], until=split.sequence))
    check.assertEqual(records.filter(kind="round.start").count(), 5)
    first, annual, third, fourth = split.data["children"]
    event = first["event_id"]
    proposal, _, _ = debate(project, event, "Identificar la tarifa vigente")
    border = records.count()
    with check.assertRaises(ValueError):
        decide(project.pk, event, **proposal, children=[
            child("P40", "¿Cuál es el periodo?", "Precisar el corte"), candidate])
    check.assertFalse(QuestionEvent.objects.filter(question_id="P40").exists())
    check.assertEqual(records.count(), border)
    assessment = dict(bounded=True, independent_check=True, little_gain=True)
    with check.assertRaises(ValueError):
        decide(project.pk, event, **proposal, assessment=dict(assessment, bounded=1))
    proposal["reason"] = "Una cotización fechada y verificable basta. Falta obtenerla."
    atomic = decide(project.pk, event, **proposal, assessment=assessment)
    atomic_panel = read("P17", atomic.sequence)
    check.assertIn("sin dividirla", atomic_panel)
    check.assertIn(atomic.reason, atomic_panel)
    check.assertNotIn(split.reason, atomic_panel)
    check.assertEqual(atomic.data["decision"], "atomic")
    check.assertNotIn("result", atomic.data)
    check.assertEqual(decide(project.pk, event, **proposal, assessment=assessment), atomic)
    with check.assertRaisesRegex(ValueError, "ya tiene una decisión"):
        decide(project.pk, event, **dict(proposal, reason="Otra cotización"), assessment=assessment)
    check.assertEqual(records.last(), atomic)
    next_id = third["event_id"]
    other, _, _ = debate(project, next_id, "Precisar descuentos")
    stale = review_progress(project.pk, next_id, now=records.last().occurred_at + timedelta(days=2))
    other["reason"] = "Es útil separar las condiciones de elegibilidad del cálculo"
    pending = decide(project.pk, next_id, **other, assessment=dict(assessment, little_gain=False))
    check.assertEqual(pending.data["decision"], "reconsider")
    projected = public_round(project.pk, next_id, with_milestones=True)
    check.assertEqual(projected["phase"], "Debate abierto")
    check.assertEqual(projected["decision"]["kind"], "reconsider")
    check.assertIsNone(projected["diagnosis"])
    repeated = decide(project.pk, next_id, **other, assessment=dict(assessment, little_gain=False))
    check.assertEqual(pending.pk, repeated.pk)
    current = review_progress(project.pk, next_id, now=pending.occurred_at + timedelta(days=2))
    check.assertNotEqual(current.pk, stale.pk)
    check.assertEqual(current.data["reference"], pending.sequence)
    comment = discuss(project.pk, next_id, actor_id="Lira", target=other["selected"],
                      action="ampliar", comment="Precisar el descuento", evidence="Tarifario")
    # La actividad por sí sola no acredita un avance verificable (§§23.4 y 25.4).
    check.assertEqual(public_round(project.pk, next_id)["diagnosis"], current.data)
    check.assertEqual(review_progress(project.pk, next_id, now=comment.occurred_at + timedelta(days=2)), current)
    retry = decide(project.pk, next_id, **other, assessment=dict(assessment, little_gain=False))
    check.assertEqual(retry.pk, pending.pk)
    check.assertEqual(records.last().pk, comment.pk)
    check.assertNotIn(comment.sequence, retry.data["discussion"])
    other["reason"] = "El tarifario exige distinguir dos periodos"
    revised = decide(project.pk, next_id, **other, assessment=dict(assessment, little_gain=False))
    historical = read("P30", pending.sequence)
    summary, = elements(historical, id="sintesis-debate")
    check.assertIn("Propuesta en reconsideración", summary)
    check.assertIn("Revisar la propuesta de referencia", summary)
    check.assertNotIn("Incorporado en la decisión", summary)
    check.assertNotIn("Precisar descuentos", summary)
    check.assertTrue(any(elements(summary, "a", href=f"#decision-{pending.sequence}")))
    check.assertIn("Se pidió reconsiderar", historical)
    check.assertIn(pending.reason, historical)
    check.assertNotIn(revised.reason, historical)
    check.assertNotIn(comment.reason, historical)
    english = read("P30", pending.sequence, "en")
    summary, = elements(english, id="sintesis-debate")
    check.assertIn("Review the reference proposal", summary)
    check.assertIn("Proposal under reconsideration", summary)
    check.assertIn("The proposal is up for reconsideration. The discussion remains open.", english)
    check.assertIn(pending.reason, english)
    check.assertNotIn("no recorded decision", english)
    check.assertIn(revised.reason, read("P30", revised.sequence))
    check.assertGreater(revised.sequence, comment.sequence)
    check.assertIn(comment.sequence, revised.data["discussion"])
    print("4 hijas · 1 atómica abierta · 1 pendiente de nueva deliberación")
    atomic_agreements(project, fourth, read)
    identical_proposals(project, annual, split.data["selected"], read)
    simulated_divisions(admin)
    missing_closure_criteria(admin)
    proposed_branch_history(admin)
    interrupted_division(admin)
    restart_walk(admin)
    paused_simulation(admin)
    depth_limit(admin)


def atomic_agreements(project, question, read):
    """Corregir una valoración parcial y recuperar el acuerdo sin sustituirlo."""
    from servidor.investigacion import estructura, grafo, rondas
    from servidor.investigacion.acciones import timeline
    from servidor.telemetria.models import QuestionEvent

    key, event = project.pk, question["event_id"]
    qid = question["question_id"]
    plan, alternative, _ = debate(project, event, "Comparar alternativas")
    reasons = dict(bounded="Una sola sede y un año.",
                   independent_check="Otro equipo puede cotejar el tarifario.",
                   little_gain="Separar proveedores repetiría la misma consulta.")
    full = dict.fromkeys(reasons, True)
    partial = dict(bounded=True, independent_check=True)
    partial_reasons = {name: reasons[name] for name in partial}
    records = timeline(key)
    versions = QuestionEvent.objects.filter(project_id=key)

    def decide(**changes):
        return estructura.decide(key, event, **(plan | changes))

    before = records.count()
    for invalid in ({}, dict(full, bounded="sí"), dict(partial, bounded=1), dict(partial, extra=True)):
        with check.assertRaises(ValueError):
            decide(assessment=invalid, assessment_reasons=reasons)
    for invalid in ({"bounded": reasons["bounded"]}, dict(partial_reasons, bounded=" "), []):
        with check.assertRaises(ValueError):
            decide(assessment=partial, assessment_reasons=invalid)
    check.assertEqual(records.count(), before)

    both = decide(assessment={"little_gain": True}, assessment_reasons={"little_gain": reasons["little_gain"]},
                  closure_criteria=[])
    check.assertEqual(both.data["missing_conditions"], ["bounded", "independent_check"])
    check.assertTrue(both.data["missing_criteria"])
    check.assertIn("criterio de cierre", both.reason)
    check.assertIn("verificación independiente", both.reason)
    omitted = decide(assessment=partial, assessment_reasons=partial_reasons)
    check.assertEqual(omitted.data["decision"], "reconsider")
    check.assertEqual(omitted.data["missing_conditions"], ["little_gain"])
    check.assertIn("valor de subdividir", omitted.reason)
    check.assertTrue(omitted.reason.endswith(plan["reason"]))
    check.assertEqual(decide(assessment=partial, assessment_reasons=partial_reasons), omitted)
    check.assertEqual(records.last(), omitted)
    check.assertNotIn(qid, estructura.open_leaves(grafo.snapshot(key)))

    unmet = decide(assessment=dict(full, little_gain=False),
                   assessment_reasons=dict(reasons, little_gain="Falta comprobarlo."))
    check.assertEqual(unmet.data["decision"], "reconsider")
    check.assertNotIn("missing_conditions", unmet.data)
    check.assertEqual(unmet.reason, plan["reason"])
    request = dict(assessment=full, assessment_reasons=reasons)
    atomic = decide(**request)
    check.assertEqual(atomic.data["decision"], "atomic")
    check.assertEqual((atomic.data["assessment"], atomic.data["assessment_reasons"]), (full, reasons))
    check.assertIn(qid, estructura.open_leaves(grafo.snapshot(key)))
    connection.close()
    earlier = rondas.public_round(key, event, until=omitted.sequence, with_milestones=True)
    check.assertEqual(earlier["phase"], "Debate abierto")
    observed = earlier["decision"]
    check.assertEqual((observed["assessment"], observed["assessment_reasons"]), (partial, partial_reasons))
    check.assertIn(omitted.reason, read(qid, omitted.sequence))
    check.assertNotIn(omitted.reason, read(qid, atomic.sequence))

    history, questions = list(records.values()), list(versions.order_by("pk").values())
    again = decide(**request)
    check.assertEqual((again.pk, again.sequence, again.data), (atomic.pk, atomic.sequence, atomic.data))
    rivals = (dict(actor_id="Lira"), dict(selected=alternative.sequence), dict(reason="Otro motivo"),
              dict(dissent=[]), dict(scope="Dos sedes"), dict(closure_criteria=["Otra cifra"]),
              dict(closure_criteria=None), dict(assessment_reasons=dict(reasons, bounded="Dos sedes.")),
              dict(assessment=dict(full, little_gain=False)),
              dict(assessment=partial, assessment_reasons=partial_reasons))
    for change in rivals:
        with check.assertRaisesRegex(ValueError, "ya tiene una decisión"):
            decide(**(request | change))
    with check.assertRaisesRegex(ValueError, "ya tiene una decisión"):
        decide(children=[child("P60", "¿Qué proveedor es más barato?", "Comparar precios"),
                         child("P61", "¿Qué proveedor tiene disponibilidad?", "Comparar agendas")])
    connection.close()
    check.assertEqual(list(records.values()), history)
    check.assertEqual(list(versions.order_by("pk").values()), questions)
    check.assertEqual(grafo.snapshot(key).nodes[qid]["decision"], "atomic")
    print("Valoración parcial corregida · 1 acuerdo atómico recuperado · 11 acuerdos rivales rechazados")


def identical_proposals(project, question, parent_choice, read):
    """Elegir entre dos textos idénticos sin registrar disensos no acredita consenso."""
    from pruebas.idioma_case import elements
    from pruebas.round_case import check_evidence
    from servidor.investigacion.estructura import decide
    from servidor.investigacion.rondas import propose, reveal

    args = project.pk, question["event_id"]
    identical = dict(general_objective="Calcular el importe anual", specific_objectives=["Sumar los turnos"],
                     assumptions=["Una reserva semanal"], sources=["Anuario de ensayo"])
    pair = [propose(*args, actor_id=actor, proposal=identical).sequence for actor in ("Lira", "Vega")]
    opening = reveal(*args, actor_id="equipo", reason="Publicación simultánea")
    choice = dict(actor_id="equipo", scope="Un año", closure_criteria=["Contrastar el total"],
                  reason="Un cálculo anual basta para esta rama.", dissent=[],
                  assessment=dict(bounded=True, independent_check=True, little_gain=True))
    with check.assertRaisesRegex(ValueError, "propuesta del debate de esta versión"):
        decide(*args, selected=parent_choice, **choice)
    decision = decide(*args, selected=pair[1], **choice)
    for language in ("es", "en"):
        earlier = read(question["question_id"], opening.sequence, language)
        check.assertFalse(any(elements(earlier, "dl", **{"class": "decision-record"})))
        check.assertNotIn(decision.reason, earlier)
        panel = read(question["question_id"], decision.sequence, language)
        summary, = elements(panel, id="sintesis-debate")
        check.assertIn("Sin acuerdos registrados." if language == "es" else "No agreements recorded.", summary)
        check.assertIn("solicitar una revisión independiente" if language == "es" else
                       "request an independent review", summary)
        for number in pair:
            card, = elements(summary, **{"data-propuesta": str(number)})
            check.assertEqual(identical["general_objective"] in card, number == pair[1])
        section, = elements(panel, id="comentarios-par")
        check_evidence(section, pair, [], english=language == "en")
        check.assertIn("Coincidencias completas" if language == "es" else "Full matches", panel)
        check.assertIn("Grado de acuerdo científico sin evaluar" if language == "es" else
                       "Scientific agreement has not been assessed", section)
        record, = elements(panel, "dl", **{"class": "decision-record"})
        check.assertIn(decision.reason, record)
        check.assertTrue(any(elements(record, "a", href=f"#propuesta-{pair[1]}")))
        check.assertIn("Eso no indica que hubiera consenso." if language == "es" else
                       "This does not imply consensus.", record)
    print("2 propuestas idénticas · 1 decisión sin disensos registrados · acuerdo científico sin evaluar")


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    if sys.argv[2:3] == ["--recorrer"]:
        reconnect(directory)
        from servidor.investigacion.rondas import simulate_walk
        print(json.dumps(simulate_walk(sys.argv[3], limit=10, max_depth=10)))
    else:
        setup(directory)
        exercise()
