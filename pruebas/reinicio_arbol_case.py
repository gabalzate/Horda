"""T012–T014, T027, T029 y T050. Recuperar la deliberación y sus ofertas en otro proceso."""

import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection, transaction

from pruebas import recorrido_local
from pruebas.portal_case import check, reconnect, setup
from pruebas.round_case import sample_admin


def prepare_tree(*, split_requests=None):
    from servidor.administracion.proyectos import activate_trial, open_trial_debate
    from servidor.agentes import mercado
    from servidor.investigacion import estructura, grafo, rondas
    from servidor.investigacion.acciones import timeline

    admin = sample_admin()
    project, (_, selected) = activate_trial(user=admin, attempt=uuid4(), question=recorrido_local.QUESTION,
                                           context=recorrido_local.CONTEXT)
    key = project.pk
    open_trial_debate(key, user=admin)

    def divide(event, version, choice):
        rondas.simulate_discussion(key, event, version=version)
        request = dict(event_id=event, version=version, selected=choice)
        if split_requests is None:
            split = estructura.simulate_split(key, **request)
        else:
            # El cliente conserva solo lo enviado. El ensayo continúa desde
            # la decisión persistida aunque se haya perdido el acuse.
            split_requests[event] = request
            estructura.simulate_split(key, **request)
            connection.close()
            split = timeline(key, event_id=event).get(kind="tree.decision")
            check.assertEqual(split.data["selected"], choice)
        check.assertTrue(split.data["dissent"])
        return split.data["children"]

    def debate(node):
        event, version = node["event_id"], node["version"]
        pair = rondas.simulate_proposals(key, event, version=version)
        rondas.simulate_reveal(key, event, version=version)
        return pair

    observation, resources = divide(project.root_id, project.root.version, selected)
    _, choice = debate(resources)
    pending, inventory = divide(resources["event_id"], resources["version"], choice)
    for node, stop in ((observation, True), (pending, False), (inventory, True)):
        first, _ = debate(node)
        reasons = dict(bounded="Una semana en las salas A y B.",
                       independent_check="Se puede cotejar el registro de cada sala por separado.",
                       little_gain=("Dividir por día repetiría la misma consulta." if stop else
                                    "Falta distinguir los turnos reservados de los utilizados."))
        estructura.decide(
            key, node["event_id"], actor_id="Equipo de ensayo", selected=first, scope=node["scope"],
            closure_criteria=node["closure_criteria"], dissent=[], reason=reasons["little_gain"],
            assessment=dict(bounded=True, independent_check=True, little_gain=stop), assessment_reasons=reasons)

    work = {observation["event_id"]: mercado.LeafWork("observación", 10, 1700),
            inventory["event_id"]: mercado.LeafWork("inventario", 15, 2400)}
    tasks = mercado.publish_trial_tasks(key, user=admin, cut=grafo.snapshot(key).cut, work=work)
    check.assertEqual(set(tasks), {"P2", "P5"})
    return project, tasks


def read_tree(key, *, until=None):
    """Todos los campos se leen al mismo corte, incluidas las condiciones para dejar de dividir."""
    from servidor.agentes import mercado
    from servidor.investigacion import grafo, rondas

    graph = grafo.snapshot(key, until=until)
    rounds = {}
    for code, node in graph.nodes.items():
        debate = rondas.public_round(key, node["event_id"], until=graph.cut, with_milestones=True)
        decision = debate["decision"]
        check.assertEqual(decision["kind"], node["decision"])
        check.assertEqual(decision["closure_criteria"], node["closure_criteria"])
        check.assertTrue(node["closure_criteria"])
        if decision["kind"] == "reconsider":
            check.assertFalse(decision["adopted"])
        else:
            selected, = [p["proposal"] for p in debate["proposals"] if p["sequence"] == decision["selected"]]
            for field in ("general_objective", "specific_objectives"):
                check.assertTrue(node[field])
                check.assertEqual(node[field], selected[field])
            adopted = dict(decision["adopted"])
            check.assertEqual(adopted["Objetivo general"], [node["general_objective"]])
            check.assertEqual(adopted["Objetivos específicos"], node["specific_objectives"])
        if decision["kind"] == "split":
            objection, = [c for c in debate["comments"] if c["action"] == "refutar"]
            check.assertEqual(objection["target"], decision["selected"])
            check.assertIn(objection["reason"], decision["dissent"][0])
        else:
            check.assertEqual(decision["assessment"], dict(bounded=True, independent_check=True,
                                                           little_gain=decision["kind"] == "atomic"))
            check.assertEqual(decision["assessment_reasons"].keys(), decision["assessment"].keys())
        rounds[code] = debate
    ready = mercado.trial_leaves(key, until=graph.cut, graph=graph)
    offers = recorrido_local.offers(key, until=graph.cut)["leaves"]
    check.assertCountEqual([(item["question_id"], item["event_id"]) for item in offers],
                           [(code, node["event_id"]) for code, node in ready.items()])
    return dict(cut=graph.cut, root=graph.root, nodes=graph.nodes, children=graph.children,
                requirements=graph.requirements, rounds=rounds, available=list(ready), offers=offers)


@transaction.atomic
def current_state():
    from servidor.administracion.models import Project
    from servidor.investigacion.acciones import timeline
    from servidor.telemetria.models import QuestionEvent

    project = Project.objects.select_related("root").get()
    tree = read_tree(project.pk)
    # Contrastar la identidad persistida antes y después de abrir otro proceso.
    node = tree["nodes"]["P4"]
    versions = QuestionEvent.objects.filter(project_id=project.pk, question_id="P4")
    check.assertEqual(list(versions.values_list("version", "event_id")), [(node["version"], node["event_id"])])
    view = recorrido_local.available(project, "es")
    check.assertEqual(view["cut"], tree["cut"])
    check.assertEqual(view["root"], dict(question_id=tree["root"], event_id=project.root_id,
                                         text=project.root.text, version=project.root.version))
    check.assertEqual([leaf["task_id"] for leaf in view["leaves"]], [item["task_id"] for item in tree["offers"]])
    choices = [recorrido_local.select_leaf(view, leaf["question_id"]) for leaf in view["leaves"]]
    records = list(timeline(project.pk).values_list("sequence", "uid"))
    check.assertEqual(records[-1][0], tree["cut"])
    return dict(tree=tree, view=view, choices=choices, records=records)


def check_reading(expected, actual, path):
    """Señalar el primer campo que difiere en lugar de volcar toda la deliberación."""
    check.assertIs(type(actual), type(expected), path)
    if isinstance(expected, dict):
        check.assertEqual(actual.keys(), expected.keys(), path)
        for field, value in expected.items():
            check_reading(value, actual[field], f"{path}.{field}")
    elif isinstance(expected, list):
        check.assertEqual(len(actual), len(expected), path)
        for index, value in enumerate(expected):
            check_reading(value, actual[index], f"{path}[{index}]")
    else:
        check.assertEqual(actual, expected, path)


def check_restart(folder):
    """El lector solo recibe el directorio. No hereda preguntas, ofertas ni el último corte."""
    before = current_state()
    connection.close()
    reader = subprocess.run(
        [sys.executable, "-B", "-W", "error", "-m", "pruebas.reinicio_arbol_case", str(folder), "--leer"],
        env={"PATH": os.defpath, "TMPDIR": str(folder)}, capture_output=True, text=True, timeout=10)
    check.assertEqual(reader.returncode, 0, reader.stderr)
    after = json.loads(reader.stdout)
    # Normalizar fechas, tuplas y UUID igual que en el proceso de lectura.
    expected = json.loads(json.dumps(before, cls=DjangoJSONEncoder))
    check.assertEqual(after.pop("records"), expected.pop("records"), "Cambió el historial al reiniciar")
    check_reading(expected, after, f'Cambió la lectura sin movimientos nuevos en el corte {before["tree"]["cut"]}')
    return before["tree"]


def check_batch(folder, key, current):
    """Dos ramas necesitan P4. El segundo asiento fallido tampoco publica el primero."""
    from servidor.investigacion import acciones, grafo
    from servidor.investigacion.history import record_version
    from servidor.telemetria.models import QuestionEvent

    foreign = record_version(project_id=uuid4().hex, question_id="P5", event_id=uuid4().hex, version=1,
                             text="¿Qué turnos quedan?", author_id="Sol", origin="Ensayo",
                             reason="Otra sala", rule_id="muestra", rule_version=1)
    events = {q: current["nodes"][q]["event_id"] for q in ("P2", "P5", "P4")}
    base = current["cut"]

    before = current_state()
    history = list(acciones.timeline(key).values())
    expected = [(base + 1, events["P2"]), (base + 2, events["P5"])]

    class InterruptedBatch(Exception):
        pass

    def written():
        rows = acciones.timeline(key).filter(sequence__gt=base)
        return list(rows.values_list("sequence", "event_id"))

    def batch(second, *, interrupt=False):
        with acciones.editing(key) as project:
            with acciones.append_batch(project, [*events.values(), second]) as add:
                for source, uid in (("P2", events["P2"]), ("P5", second)):
                    add(project, uid, kind="tree.requires", actor_id="Equipo de ensayo",
                        reason="Distinguir turnos reservados y utilizados.",
                        data=dict(source=source, source_event=uid, target="P4", target_event=events["P4"]))
            if interrupt:
                # append_batch ya insertó ambos asientos. editing aún no confirmó.
                check.assertEqual(written(), expected)
                raise InterruptedBatch()

    with check.assertRaises(InterruptedBatch):
        batch(events["P5"], interrupt=True)
    check.assertEqual(current_state(), before)
    check.assertEqual(check_restart(folder), current)
    check.assertEqual(list(acciones.timeline(key).values()), history)
    with check.assertRaises(QuestionEvent.DoesNotExist):
        batch(foreign.pk)
    check.assertEqual(current_state(), before)
    check.assertEqual(check_restart(folder), current)
    check.assertEqual(list(acciones.timeline(key).values()), history)
    batch(events["P5"])
    check.assertEqual(written(), expected)
    check.assertEqual(read_tree(key, until=base), current)
    requirements = dict(current["requirements"], P2=["P5", "P4"], P5=["P4"])
    check.assertEqual(grafo.snapshot(key).requirements, requirements)
    recovered = check_restart(folder)
    check.assertEqual(list(acciones.timeline(key, until=base).values()), history)
    check.assertEqual(recovered["cut"], base + 2)
    check.assertEqual(recovered["requirements"], requirements)


def check_merge(folder):
    """La fusión conserva las referencias del destino y no reescribe el pasado."""
    from servidor.investigacion import grafo
    from servidor.investigacion.history import movement_records
    from servidor.investigacion.movimientos import movements

    project, _ = prepare_tree()
    key = project.pk
    current = read_tree(key)
    source, target = "P2", "P5"
    source_event = current["nodes"][source]["event_id"]
    target_event = current["nodes"][target]["event_id"]
    before = current["cut"]
    merge = grafo.merge(key, duplicate=source, target=target, actor_id="Equipo de ensayo",
                        reason="Unificar las dos comprobaciones del inventario de la misma sala.")
    check.assertEqual(merge.data, dict(source=source, source_event=source_event,
                                       target=target, target_event=target_event))
    check.assertEqual(merge.sequence, before + 1)
    check.assertEqual(merge.event_id, source_event)
    after = check_restart(folder)
    check.assertEqual(read_tree(key, until=before), current)
    check.assertEqual(after["cut"], merge.sequence)
    check.assertEqual(after["nodes"], {q: n for q, n in current["nodes"].items() if q != source})
    check.assertEqual(after["offers"], [o for o in current["offers"] if o["question_id"] == target])
    check.assertEqual(after["available"], [target])
    graph = grafo.snapshot(key)
    check.assertEqual(graph.resolve(source), target)
    check.assertEqual(graph.archived[source]["event_id"], source_event)
    row = movement_records(key, [merge.sequence], until=merge.sequence).get()
    check.assertEqual((row.question, row.target, row.event_id),
                      (source, target, source_event))
    visible, title, reference = movements(
        project, {merge.sequence}, [(merge.sequence, None)], merge.sequence, historical=True)
    check.assertEqual(visible, [(merge.sequence, title, None)])
    check.assertIn(source, title)
    check.assertIn(target, title)
    check.assertEqual(reference["anchor"], f"fusion-{merge.sequence}")
    check.assertEqual(reference["sequence"], merge.sequence)
    check.assertEqual(reference["question"], target)
    print("P2 fusionada en P5 · 1 reinicio · enlace y cortes conservados")
    check_shared_move(folder, project, after)


def check_shared_move(folder, project, merged):
    """La pausa retira la oferta de P5 sin alterar su posición en las dos ramas."""
    from django.core.exceptions import PermissionDenied
    from pruebas.panel_case import pause
    from servidor.investigacion import grafo
    from servidor.investigacion.acciones import timeline

    key = project.pk
    actor = dict(actor_id="Equipo de ensayo", reason="Conservar el requisito al mover la pregunta")
    link = grafo.depend(key, consumer="P4", prerequisite="P5", **actor)
    shared = read_tree(key)
    check.assertEqual(link.sequence, merged["cut"] + 1)
    check.assertEqual(shared["requirements"], dict(merged["requirements"], P4=["P5"]))
    check.assertEqual(shared["available"], ["P5"])
    admin = sample_admin()
    pause(project, admin, "pause")
    halted = current_state()
    check.assertEqual(halted["tree"], dict(shared, cut=halted["tree"]["cut"], available=[], offers=[]))
    check.assertEqual(halted["choices"], [])
    history = list(timeline(key).values())
    move = dict(question="P5", from_parent="P1", to_parent="P4", **actor)
    with check.assertRaisesRegex(PermissionDenied, "pausa"):
        grafo.move(key, **move)
    connection.close()
    check.assertEqual(list(timeline(key).values()), history)
    check.assertEqual(current_state(), halted)
    check.assertEqual(check_restart(folder), halted["tree"])

    pause(project, admin, "resume")
    before = read_tree(key)
    check.assertEqual(before, dict(shared, cut=before["cut"]))
    moved = grafo.move(key, **move)
    rows = timeline(key).filter(sequence__gt=before["cut"])
    check.assertEqual(list(rows.values_list("sequence", "kind")), [(before["cut"] + 1, "tree.move")])
    children = dict(shared["children"], P1=["P3"], P4=["P5"])
    settled = dict(before, cut=moved.sequence, children=children)
    check.assertEqual(check_restart(folder), settled)
    history = list(timeline(key).values())
    # Desde P3 sí se puede trasladar P5. Deshacer el control positivo
    # para aislar la causa del rechazo de su antiguo identificador P2.
    valid = dict(move, from_parent="P3", to_parent="P1")
    with transaction.atomic():
        control = grafo.move(key, **valid)
        check.assertEqual(control.sequence, moved.sequence + 1)
        transaction.set_rollback(True)
    for obsolete, reason in ((move, "dos padres"), (dict(valid, question="P2"), "fusión")):
        with check.assertRaisesRegex(ValueError, reason):
            grafo.move(key, **obsolete)
        check.assertEqual(list(timeline(key).values()), history)
    connection.close()
    check.assertEqual(current_state()["tree"], settled)
    check.assertEqual(list(timeline(key).values()), history)
    for tree in (shared, halted["tree"], before):
        check.assertEqual(read_tree(key, until=tree["cut"]), tree)
    graph = grafo.snapshot(key)
    check.assertEqual(graph.resolve("P2"), "P5")
    check.assertEqual(graph.children["P3"], ["P4", "P5"])
    check.assertEqual(graph.children["P4"], ["P5"])
    print("P5 compartida · pausa sin traslado parcial · 2 reinicios · cortes y relaciones conservados")


def check_decision(project, event):
    """La reconsideración se puede repetir tras la pausa y resolver después."""
    from django.core.exceptions import PermissionDenied
    from pruebas.panel_case import pause
    from servidor.administracion.estado import intervention_history, project_state
    from servidor.investigacion import estructura
    from servidor.investigacion.acciones import timeline

    rows = timeline(project.pk)
    prior = rows.get(event_id=event, kind="tree.decision")
    check.assertEqual(prior.data["decision"], "reconsider")
    request = {k: prior.data[k] for k in ("selected", "scope", "closure_criteria", "dissent",
                                          "assessment", "assessment_reasons")}
    request.update(actor_id=prior.actor_id, reason=prior.reason)
    admin = sample_admin()
    pause(project, admin, "pause")
    with check.assertRaisesRegex(PermissionDenied, "pausa"):
        estructura.decide(project.pk, event, **request)
    pause(project, admin, "resume")
    connection.close()
    check.assertEqual(project_state(project.pk), "active")
    paused, resumed = intervention_history(project.pk, user=admin)[-2:]
    check.assertEqual(paused["resumed_by"], resumed["change"].sequence)
    check.assertEqual(resumed["reverses"]["sequence"], paused["change"].sequence)
    before = list(rows.values())
    repeated = estructura.decide(project.pk, event, **request)
    check.assertEqual((repeated.uid, repeated.sequence), (prior.uid, prior.sequence))
    check.assertEqual(list(rows.values()), before)

    reason = "Los turnos reservados y los utilizados ya se distinguen en el registro."
    request.update(reason=reason, assessment=dict(request["assessment"], little_gain=True),
                   assessment_reasons=dict(request["assessment_reasons"], little_gain=reason))
    decision = estructura.decide(project.pk, event, **request)
    check.assertEqual((decision.sequence, decision.data["decision"]), (before[-1]["sequence"] + 1, "atomic"))
    check.assertNotEqual(decision.uid, prior.uid)
    check.assertEqual(list(rows.filter(sequence__gt=before[-1]["sequence"])), [decision])


def repeat_split(requests):
    """Repetir simulate_split en un proceso nuevo con los argumentos originales de la solicitud."""
    from servidor.administracion.models import Project
    from servidor.investigacion import estructura

    key = Project.objects.get().pk
    repeated = {}
    for code, request in requests.items():
        decision = estructura.simulate_split(key, request["event_id"], version=request["version"],
                                             selected=request["selected"])
        repeated[code] = dict(uid=decision.uid, sequence=decision.sequence, data=decision.data)
    return repeated


def check_split_repeat(folder, project, original, split_requests=None):
    """T013 · Perder el acuse y repetir en un proceso nuevo devuelve la división original sin duplicar nada."""
    from servidor.investigacion import estructura
    from servidor.investigacion.acciones import timeline
    from servidor.telemetria.models import QuestionEvent

    key = project.pk
    history = list(timeline(key).values())
    # Las hojas nacen como QuestionEvent y no figuran en la línea temporal.
    questions = QuestionEvent.objects.filter(project_id=key).order_by("pk")
    versions = list(questions.values())

    def unchanged():
        check.assertEqual(list(timeline(key).values()), history)
        check.assertEqual(list(questions.values()), versions)
        check.assertEqual(recorrido_local.offers(key, until=original["cut"])["leaves"], original["offers"])

    codes = ("P1", "P3")
    if split_requests is not None:
        check.assertCountEqual(split_requests, [original["nodes"][code]["event_id"] for code in codes])
    for code in codes:
        node = original["nodes"][code]
        prior = timeline(key, event_id=node["event_id"]).get(kind="tree.decision")
        check.assertEqual(prior.data["decision"], "split")
        if split_requests is None:
            # Compatibilidad con ensayos que solo conservan la lectura del árbol.
            request = dict(event_id=node["event_id"], version=node["version"],
                           selected=original["rounds"][code]["decision"]["selected"])
        else:
            request = split_requests[node["event_id"]]
        connection.close()
        replay = subprocess.run(
            [sys.executable, "-B", "-W", "error", "-m", "pruebas.reinicio_arbol_case", str(folder), "--repetir"],
            input=json.dumps({code: request}, cls=DjangoJSONEncoder),
            env={"PATH": os.defpath, "TMPDIR": str(folder)},
            capture_output=True, text=True, timeout=10)
        check.assertEqual(replay.returncode, 0, replay.stderr)
        repeated = json.loads(replay.stdout)[code]
        expected = json.loads(json.dumps(dict(uid=prior.uid, sequence=prior.sequence, data=prior.data),
                                         cls=DjangoJSONEncoder))
        check_reading(expected, repeated, f"División recuperada de {code}")
        check.assertEqual(repeated["data"]["general_objective"], node["general_objective"])
        check.assertEqual(repeated["data"]["specific_objectives"], node["specific_objectives"])
        check.assertTrue(repeated["data"]["dissent"])
        check.assertEqual([c["question_id"] for c in repeated["data"]["children"]], original["children"][code])
        unchanged()

        # La misma solicitud por la API general también devuelve el acuerdo original.
        request = {k: prior.data[k] for k in ("selected", "scope", "closure_criteria", "dissent")}
        request["children"] = [{k: v for k, v in spec.items() if k not in ("event_id", "version")}
                               for spec in prior.data["children"]]
        connection.close()
        direct = estructura.decide(key, node["event_id"], actor_id=prior.actor_id, reason=prior.reason, **request)
        check.assertEqual((direct.uid, direct.sequence), (prior.uid, prior.sequence))
        check.assertEqual(direct.data, prior.data)
        unchanged()

        # Una repetición con otra propuesta no es la misma solicitud y no escribe nada.
        other, = prior.data["alternatives"]
        connection.close()
        with check.assertRaisesRegex(ValueError, "ya tiene una decisión"):
            estructura.simulate_split(key, node["event_id"], version=node["version"], selected=other)
        unchanged()
    check.assertEqual(check_restart(folder), original)
    unchanged()
    print("Divisiones P1 y P3 repetidas en procesos nuevos · mismo acuerdo, sin duplicar hojas ni ofertas")


def exercise(folder):
    from servidor.investigacion import grafo
    from servidor.investigacion.acciones import timeline

    split_requests = {}
    project, tasks = prepare_tree(split_requests=split_requests)
    original = check_restart(folder)
    check.assertEqual(original["root"], "P1")
    check.assertEqual(original["nodes"]["P1"]["text"], recorrido_local.QUESTION)
    check.assertEqual(original["children"], {"P1": ["P2", "P3"], "P3": ["P4", "P5"],
                                             "P2": [], "P4": [], "P5": []})
    check.assertEqual(original["nodes"]["P4"]["decision"], "reconsider")
    check.assertEqual(original["cut"], max(row.sequence for row in tasks.values()))
    check.assertCountEqual(original["available"], tasks.keys())
    for item in original["offers"]:
        published = tasks[item["question_id"]].data
        check.assertEqual(item, {field: published[field] for field in item})

    check_split_repeat(folder, project, original, split_requests)

    # Solo este movimiento retira P2. P5 conserva su convocatoria y el corte anterior sigue recuperable.
    link = grafo.depend(project.pk, consumer="P2", prerequisite="P5", actor_id="Equipo de ensayo",
                        reason="Contrastar los turnos con el inventario de cada sala.")
    check.assertEqual(link.sequence, original["cut"] + 1)
    current = check_restart(folder)
    expected = dict(original, cut=link.sequence, requirements=dict(original["requirements"], P2=["P5"]),
                    available=["P5"], offers=[item for item in original["offers"] if item["question_id"] == "P5"])
    check.assertEqual(current, expected)
    check.assertEqual(read_tree(project.pk, until=original["cut"]), original)
    check_batch(folder, project.pk, current)
    # Fusionar después de publicar P2 -> P5 crearía una dependencia de P5 consigo misma.
    final = read_tree(project.pk)
    history = list(timeline(project.pk).values())
    with check.assertRaisesRegex(ValueError, "ciclo"):
        grafo.merge(project.pk, duplicate="P2", target="P5", actor_id="Equipo", reason="Unir comprobaciones")
    check.assertEqual(list(timeline(project.pk).values()), history)
    check.assertEqual(read_tree(project.pk, until=original["cut"]), original)
    check.assertEqual(read_tree(project.pk), final)
    check_decision(project, final["nodes"]["P4"]["event_id"])
    print("5 preguntas · 2 reinicios · 1 dependencia nueva · de 2 tareas a 1")
    print("Lote P2 y P5 · 3 reinicios adicionales · 2 reversiones y 1 confirmación")


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    if sys.argv[2:] == ["--leer"]:
        reconnect(directory, read_only=True)
        try:
            print(json.dumps(current_state(), cls=DjangoJSONEncoder))
        finally:
            connection.close()
    elif sys.argv[2:] == ["--repetir"]:
        reconnect(directory, read_only=False)
        try:
            print(json.dumps(repeat_split(json.load(sys.stdin)), cls=DjangoJSONEncoder))
        finally:
            connection.close()
    else:
        setup(directory)
        if sys.argv[2:] == ["--fusion"]:
            check_merge(directory)
        else:
            exercise(directory)
