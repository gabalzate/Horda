"""T010, T012, T013, T014, T027, T030 y T050. Trasladar una rama y reabrir el ensayo de La Horda."""
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from django.db import connection, transaction
from django.test.html import parse_html

from pruebas.idioma_selector import elements
from pruebas.paginacion_case import href, one, query
from pruebas.portal_case import check, client, reconnect, setup
from pruebas.recorrido_case import destination
from pruebas.round_case import sample_admin
from pruebas.structure_case import child, debate, split_example


def read_map(url):
    response = client().get(url)
    check.assertEqual(response.status_code, 200)
    return parse_html(response.content.decode())


def decision_link(key, sequence):
    """Guardar la referencia emitida por el portal antes del traslado."""
    url = f"/p/{key}/?vista=mapa&pregunta=P23&corte={sequence}"
    link = one(one(read_map(url), id="movimiento"), "a")
    bookmark, anchor = destination(url, href(link))
    check.assertEqual(anchor, f"decision-{sequence}")
    check.assertEqual(query(bookmark)["corte"], [str(sequence)])
    return bookmark


def offers(key, cut, agent="Sol"):
    from servidor.agentes import mercado

    session = mercado.Session(agent, "consulta-" + agent, frozenset({"costes"}), 30, 2000)
    return mercado.recommendations(key, session=session, until=cut, now=100)


def saved_history(key):
    from servidor.investigacion.acciones import timeline
    from servidor.telemetria.models import QuestionEvent

    versions = QuestionEvent.objects.filter(project_id=key).order_by("question_id", "version")
    return list(timeline(key).values()), list(versions.values())


def prepare():
    from servidor.administracion.proyectos import activate
    from servidor.agentes import mercado
    from servidor.investigacion import estructura, grafo

    admin = sample_admin()
    project = activate(user=admin, question="¿Qué sala conviene alquilar en 2030?")
    key = project.pk
    root = split_example(project)
    events = {item["question_id"]: item["event_id"] for item in root.data["children"]}
    events["P1"] = project.root_id

    def split(parent, goal, children):
        choice, *_ = debate(project, events[parent], goal)
        decision = estructura.decide(key, events[parent], **choice, children=children)
        events.update((item["question_id"], item["event_id"]) for item in decision.data["children"])
        return decision

    annual = split("P23", "Estimar el coste anual", [
        child("P24", "¿Cuántas horas se reservan para cada sala durante el año de ensayo, "
              "descontando los turnos cancelados y los periodos de mantenimiento?", "Contar horas de uso"),
        child("P25", "¿Qué importe se descuenta?", "Calcular el ahorro anual"),
    ])
    split("P31", "Comparar alternativas", [
        child("P32", "¿Qué otras salas hay?", "Enumerar las sedes"),
        child("P33", "¿Qué horarios ofrecen?", "Contrastar la disponibilidad"),
    ])
    for q in ("P17", "P24", "P25"):
        choice, *_ = debate(project, events[q], "Cotejar el dato con el contrato")
        choice["reason"] = "Basta contrastar una cifra con el contrato de ensayo."
        estructura.decide(key, events[q], **choice,
                          assessment=dict(bounded=True, independent_check=True, little_gain=True))

    grafo.depend(key, consumer="P25", prerequisite="P30", actor_id="Vega", reason="Falta el descuento")
    work = {events[q]: mercado.LeafWork("costes", 10, 900) for q in ("P17", "P24")}
    tasks = mercado.publish_trial_tasks(key, user=admin, cut=grafo.snapshot(key).cut, work=work)
    for q in ("P23", "P31"):
        grafo.depend(key, consumer=q, prerequisite="P17", actor_id="Vega", reason="Usar la tarifa horaria")

    bookmark = decision_link(key, annual.sequence)
    original, questions = saved_history(key)
    before = original[-1]["sequence"]
    menu = offers(key, before)
    check.assertCountEqual([(t["question_id"], t["event_id"], t["task_id"]) for t in menu],
                           [(q, events[q], tasks[q].data["task_id"]) for q in ("P17", "P24")])
    check.assertEqual({t["question_id"]: sorted(t["benefits"]) for t in menu},
                      {"P17": ["P23", "P31"], "P24": []})

    moved = grafo.move(key, question="P23", from_parent="P1", to_parent="P31",
                       actor_id="Lira", reason="Comparar el coste anual con las demás alternativas")
    check.assertEqual(moved.sequence, before + 1)
    records, versions = saved_history(key)
    check.assertEqual(records[:-1], original)
    check.assertEqual(versions, questions)
    return dict(key=key, before=before, events=events, decision=annual.sequence, bookmark=bookmark, menu=menu)


def check_references(key, decision, before, bookmark):
    """Los enlaces de la decisión y de sus originales sobreviven en ambas rutas."""
    live = f"/p/{key}/?vista=mapa&pregunta=P23"
    for url, parents in ((bookmark, ["P1"]), (f"{live}&corte={before}", ["P1"]), (live, ["P1", "P31"])):
        page = read_map(url)
        route = one(page, "nav", **{"class": "map-route"})
        check.assertEqual([a.children[0] for a in elements(route, "a") if href(a) != "#ficha"], parents)
        check.assertIn("P23 · v1", one(page, id="ficha"))
        record = one(page, id=f"decision-{decision.sequence}")
        check.assertIn(decision.reason, record)
        one(record, "a", href=f'#propuesta-{decision.data["selected"]}')
        for seq in (decision.data["selected"], *decision.data["alternatives"]):
            one(page, id=f"propuesta-{seq}")
        for seq in decision.data["discussion"]:
            one(page, id=f"comentario-{seq}")


def verify(key, before, events, decision, bookmark, menu):
    from servidor.investigacion import grafo, rondas
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.history import history

    records = timeline(key)
    saved = saved_history(key)
    old = grafo.snapshot(key, until=before)
    current = grafo.snapshot(key)
    moved = records.get(kind="tree.move")
    check.assertEqual((old.cut, current.cut, moved.sequence), (before, before + 1, before + 1))
    check.assertEqual((moved.event_id, moved.actor_id), (events["P23"], "Lira"))
    check.assertEqual(moved.reason, "Comparar el coste anual con las demás alternativas")
    check.assertEqual(moved.data, dict(source="P23", source_event=events["P23"],
                                      from_parent="P1", from_event=events["P1"],
                                      target="P31", target_event=events["P31"]))
    check.assertEqual({q: node["event_id"] for q, node in old.nodes.items()}, events)
    check.assertEqual(list(history(key, "P23").values_list("version", "event_id")), [(1, events["P23"])])
    check.assertEqual(current.nodes, old.nodes)
    check.assertEqual(current.requirements, old.requirements)
    check.assertEqual(current.changes, [*old.changes, moved])
    check.assertEqual(old.children["P1"], ["P17", "P23", "P30", "P31"])
    check.assertEqual(old.children["P23"], ["P24", "P25"])
    check.assertEqual(old.children["P31"], ["P32", "P33"])
    check.assertEqual(current.children, dict(old.children, P1=["P17", "P30", "P31"],
                                             P31=["P32", "P33", "P23"]))

    annual = records.get(kind="tree.decision", event_id=events["P23"], sequence=decision)
    check_references(key, annual, before, bookmark)
    for row in records.filter(kind="tree.requires"):
        check.assertEqual(row.event_id, row.data["source_event"])
        check.assertEqual(row.data["source_event"], events[row.data["source"]])
        check.assertEqual(row.data["target_event"], events[row.data["target"]])
    for graph in (old, current):
        check.assertEqual(graph.invalidated, {})
        public = rondas.public_round(key, events["P23"], until=graph.cut, with_milestones=True)
        check.assertEqual(public["decision"]["sequence"], decision)
        check.assertEqual(public["decision"]["dissent"], annual.data["dissent"])
        inputs = {q: graph.input_versions(q) for q in graph.nodes if graph.requirements[q]}
        check.assertEqual(inputs, {"P23": {"P17": events["P17"]}, "P31": {"P17": events["P17"]},
                                   "P25": {"P30": events["P30"]}})
        check.assertEqual(offers(key, graph.cut), menu)

    check_repeated_moves(key, before, events, decision, bookmark, menu)
    check_rejected_moves(key, menu, current, saved)
    check_reserved_move(key, events, menu)


def check_repeated_moves(key, before, events, decision, bookmark, menu):
    """T014. Tras reiniciar, repetir el traslado aplicado o cerrar un ciclo no deja rastro."""
    from servidor.investigacion import grafo, rondas
    from servidor.investigacion.acciones import timeline

    saved = saved_history(key)
    current = grafo.snapshot(key)
    moved = timeline(key).get(kind="tree.move")
    annual = timeline(key).get(kind="tree.decision", event_id=events["P23"], sequence=decision)
    actor = dict(actor_id="Lira", reason="Comparar el coste anual con las demás alternativas")
    # Precondiciones: cada intento debe fallar por la causa indicada y no por otra.
    check.assertNotIn("P23", current.children["P1"])
    check.assertIn("P23", current.children["P31"])
    check.assertIn("P31", current.children["P1"])
    check.assertNotIn("P31", current.children["P23"])
    check.assertEqual(current.nodes["P23"]["decision"], "split")
    attempts = (
        # El mismo traslado ya publicado: P23 ya no cuelga de P1.
        ("padres", lambda: grafo.move(key, question="P23", from_parent="P1", to_parent="P31", **actor)),
        # Repetirlo desde su nuevo padre: P23 ya es hija de P31.
        ("padres", lambda: grafo.move(key, question="P23", from_parent="P31", to_parent="P31", **actor)),
        # P31 bajo su propia hija P23 cerraría P31 -> P23 -> P31.
        ("ciclo", lambda: grafo.move(key, question="P31", from_parent="P1", to_parent="P23", **actor)),
    )
    for message, attempt in attempts:
        with check.assertRaisesRegex(ValueError, message):
            attempt()
        connection.close()
        check.assertEqual(saved_history(key), saved)
        check.assertEqual(timeline(key).last(), moved)
        after = grafo.snapshot(key)
        check.assertEqual(after, current)
        check.assertEqual(after.children["P31"], ["P32", "P33", "P23"])
        check.assertEqual(after.requirements, current.requirements)
        check.assertEqual(offers(key, after.cut), menu)
        public = rondas.public_round(key, events["P23"], until=after.cut, with_milestones=True)
        check.assertEqual(public["decision"]["sequence"], decision)
        check.assertEqual(public["decision"]["dissent"], annual.data["dissent"])
    check_references(key, annual, before, bookmark)


def check_rejected_moves(key, menu, current, saved):
    """Reabrir una lectura parcial de P24 después de cada intento de crear un ciclo."""
    from servidor.agentes import mercado
    from servidor.agentes.memoria import Checkpoint, session_brief
    from servidor.investigacion import grafo

    task, = [item for item in menu if item["question_id"] == "P24"]
    session = mercado.Session("Luz", "lectura", frozenset({"costes"}), 30, 2000)

    def read(previous=None):
        return session_brief(key, session=session, task_id=task["task_id"], task_version=task["task_version"],
                             research_margin=1280, handoff_margin=500, previous=previous, now=100)

    first = read()
    check.assertIn("P24", first["pending"])
    offset, = [n for qid, _, _, n in first["checkpoint"].progress if qid == "P24"]
    check.assertGreater(offset, 0)
    stored = first["checkpoint"].to_json()
    expected = read(first["checkpoint"])
    fragment = json.loads(expected["context"].splitlines()[0])
    check.assertEqual((fragment["question_id"], fragment["offset"]), ("P24", offset))
    check.assertTrue(fragment["text"])
    check.assertEqual((expected["since"], expected["checkpoint"].cut), (current.cut, current.cut))
    check.assertEqual((expected["changed"], expected["removed"], expected["added"], expected["invalidated"]),
                      ([], [], [], []))
    check.assertFalse(expected["clear_previous"])

    # Tras el traslado hay una ruta P31 -> P23 -> P25 -> P30 que combina hijas y requisitos.
    actor = dict(actor_id="Vega", reason="Revisar el descuento de las alternativas")
    for change in (lambda: grafo.depend(key, consumer="P17", prerequisite="P23", **actor),
                   lambda: grafo.depend(key, consumer="P30", prerequisite="P31", **actor),
                   lambda: grafo.move(key, question="P31", from_parent="P1", to_parent="P30", **actor),
                   lambda: grafo.depend(key, consumer="P24", prerequisite="P31", **actor),
                   lambda: grafo.merge(key, duplicate="P25", target="P30", **actor),
                   lambda: grafo.merge(key, duplicate="P24", target="P31", **actor)):
        with check.assertRaisesRegex(ValueError, "ciclo"):
            change()
        connection.close()
        check.assertEqual(saved_history(key), saved)
        check.assertEqual(grafo.snapshot(key), current)
        check.assertEqual(read(Checkpoint.from_json(stored)), expected)


@transaction.atomic
def check_shared_help(key, event):
    """G16. Una solicitud en P24 alcanza también a P25 por dependencia."""
    from servidor.administracion.models import Project
    from servidor.investigacion import ayuda, grafo, navegacion

    project = Project.objects.get(pk=key)
    grafo.depend(key, consumer="P25", prerequisite="P24", actor_id="Lira",
                 reason="El descuento depende de las horas de uso.")
    call = ayuda.request_help(key, event, actor_id="Lira", request_id="H24", category="datos",
                              public=True, attempts="Consultar el calendario", need="Horas sin cancelaciones",
                              action="Cotejar las reservas", responsible="Oficina de salas")
    moved = grafo.move(key, question="P23", from_parent="P31", to_parent="P1",
                       actor_id="Lira", reason="Separar el coste anual sin retirar la consulta.")
    for cut, under_p31 in ((call.sequence, 2), (moved.sequence, 1)):
        view = navegacion.navigation(project, dict(corte=str(cut), vista="lista", estado="help"))
        check.assertEqual(view["cut"], cut)
        check.assertEqual(view["calls"], [call])
        check.assertEqual(view["help_breakdown"], dict(root=["P1"], requesters=["P24"],
                                                       dependents=["P25"], indirect=["P23", "P31"]))
        check.assertEqual(view["help_count"], 5)
        check.assertEqual(view["root"]["total"], 3)  # P17 queda fuera de la solicitud.
        check.assertCountEqual([row["question_id"] for row in view["rows"] if row["atomic"]], ["P24", "P25"])
        for row in view["rows"]:
            check.assertEqual(row["requests"], ["H24"])
        nodes = {row["question_id"]: row for row in view["rows"]}
        check.assertCountEqual(nodes["P24"]["parents"], ["P23", "P31"])
        check.assertEqual((nodes["P23"]["total"], nodes["P31"]["total"]), (2, under_p31))
    transaction.set_rollback(True)


def check_reserved_move(key, events, menu):
    """Dos rutas a P24, una reserva de réplica y una fuente de la misma versión."""
    from servidor.administracion.fuentes import submit_source
    from servidor.agentes import mercado
    from servidor.agentes.memoria import session_brief
    from servidor.investigacion import grafo
    from servidor.investigacion.acciones import timeline

    actor = dict(actor_id="Lira", reason="P33 repite la disponibilidad de P24.")
    task, = [item for item in menu if item["question_id"] == "P24"]
    event = events["P24"]
    source = submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                           citation="Calendario de ensayo del aula azul", passage="Tres horas disponibles.")
    original_source = (source.pk, source.event_id, source.citation, source.passage)

    def check_source():
        connection.close()
        source.refresh_from_db()
        check.assertEqual((source.pk, source.event_id, source.citation, source.passage), original_source)

    grafo.merge(key, duplicate="P33", target="P24", **actor)
    check_source()
    check_shared_help(key, event)
    replica = mercado.publish_task(key, event, actor_id="Lira", task_id="replicar-horas",
                                   role="independent_reproducer", target_version=task["target_version"],
                                   skill="réplica", estimated_minutes=10, estimated_tokens=900, priority=1,
                                   reason="Reproducir el recuento sin consultar la primera lectura.")
    session = mercado.Session("Sol", "réplica", frozenset({"réplica", "costes"}), 30, 50000)

    def read(now):
        return session_brief(key, session=session, task_id=task["task_id"], task_version=task["task_version"],
                             research_margin=1000, handoff_margin=500, now=now)

    first = read(100)
    check.assertIn(source.citation, first["context"])
    check.assertEqual(first["invalidated"], [])
    booking = dict(session=session, task_id=replica.data["task_id"], task_version=replica.data["task_version"],
                   role=replica.data["role"], slot_id="slot_1")
    lease = mercado.reserve_task(key, now=100, **booking)
    check.assertEqual(lease["event_id"], event)
    before = grafo.snapshot(key)
    saved, versions = saved_history(key)
    moved = grafo.move(key, question="P23", from_parent="P31", to_parent="P1",
                       actor_id="Lira", reason="Devolver el coste anual a la raíz durante la réplica.")
    check_source()
    after = grafo.snapshot(key)
    check.assertEqual(grafo.snapshot(key, until=moved.sequence - 1), before)
    check.assertEqual(after.children, dict(before.children, P1=["P17", "P30", "P31", "P23"], P31=["P32", "P24"]))
    check.assertEqual((after.nodes, after.requirements, after.archived),
                      (before.nodes, before.requirements, before.archived))
    for graph in (before, after):
        check.assertEqual(graph.resolve("P33"), "P24")
        check.assertEqual(graph.nodes["P24"]["event_id"], source.event_id)
        check.assertCountEqual([q for q, children in graph.children.items() if "P24" in children], ["P23", "P31"])
        order, cursor = graph.walk(limit=len(graph.nodes), max_depth=5)
        check.assertIsNone(cursor)
        check.assertCountEqual([q for _, q in order], graph.nodes)
        # La réplica excluye a Sol, incluso en otra sesión. La hoja sigue abierta para Luz.
        direct = mercado.recommendations(key, session=session, until=graph.cut, now=100)
        check.assertNotIn(task["task_id"], [item["task_id"] for item in direct])
        check.assertNotIn("P24", [item["question_id"] for item in offers(key, graph.cut)])
        check.assertEqual([item for item in offers(key, graph.cut, "Luz") if item["question_id"] == "P24"], [task])
        _, leases = mercado.occupancy(key, graph=graph, until=graph.cut, now=100)
        check.assertEqual(leases, [(lease["reservation_id"], lease["expires_at"])])
    check.assertEqual(mercado.reserve_task(key, now=101, **booking), lease)
    protected = read(lease["expires_at"] - 1)
    check.assertEqual(protected["status"], "blocked")
    check.assertEqual((protected["restriction"], protected["context"]), ("independent_inputs_only", ""))
    check.assertEqual(protected["invalidated"], [])
    available = read(lease["expires_at"])
    check.assertEqual(available["status"], "available")
    check.assertIn(source.citation, available["context"])
    with check.assertRaisesRegex(ValueError, "padres"):
        grafo.move(key, question="P24", from_parent="P23", to_parent="P31", **actor)
    with check.assertRaisesRegex(ValueError, "fusión"):
        grafo.move(key, question="P33", from_parent="P31", to_parent="P1", **actor)
    records, current = saved_history(key)
    check.assertEqual((records[:-1], current), (saved, versions))
    check.assertEqual(timeline(key).last(), moved)
    print("P24 compartida · una reserva de réplica · fuente conservada tras el traslado")


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    if sys.argv[2:] == ["--crear"]:
        setup(directory)
        print(json.dumps(prepare()))
    else:
        # El escritor termina antes de abrir la misma base sin repetir el alta.
        writer = subprocess.run(
            [sys.executable, "-B", "-W", "error", "-m", "pruebas.traslado_rama_case", str(directory), "--crear"],
            env={"PATH": os.defpath, "TMPDIR": str(directory)}, capture_output=True, text=True, timeout=20)
        check.assertEqual(writer.returncode, 0, writer.stderr)
        reconnect(directory)
        verify(**json.loads(writer.stdout))
        print("P23 bajo P31 · referencias conservadas · sin ciclos")
