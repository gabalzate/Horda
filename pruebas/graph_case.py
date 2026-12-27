"""T014. Una tarifa compartida y su historial en el ensayo local."""

from dataclasses import replace
from datetime import timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from django.db import connection, transaction
from django.test.html import parse_html

from pruebas.portal_case import administrator, check, client, reconnect, setup
from pruebas.structure_case import child, debate, split_example


def shared(project):
    from servidor.investigacion.grafo import depend

    actor = dict(actor_id="equipo", reason="Necesita la tarifa vigente de la sede")
    depend(project.pk, consumer="P23", prerequisite="P17", **actor)
    depend(project.pk, consumer="P31", prerequisite="P17", **actor)
    return depend(project.pk, consumer="P31", prerequisite="P30", actor_id="equipo",
                  reason="Para comparar alternativas falta confirmar el descuento")


def read_merged_notices(key, previous):
    """Recuperar el corte anterior y continuar la lectura de P31 tras la fusión."""
    from servidor.agentes import memoria, mercado
    from servidor.investigacion import grafo

    point = memoria.Checkpoint.from_json(previous)
    before = grafo.snapshot(key, until=point.cut)
    check.assertEqual(set(before.invalidated), {("P31", "P17"), ("P31", "P30")})
    current = grafo.snapshot(key)
    source = before.invalidated["P31", "P17"]
    check.assertEqual(current.invalidated, {
        ("P31", "P30"): grafo.InvalidatedInput("P17", source.previous_event, source.since, current.cut)})
    options = dict(task_id="sala", task_version="t1", now=0, research_margin=6000, handoff_margin=1000,
                   session=mercado.Session("Sol", "sala", frozenset({"costes"}), 60, 12000))
    updated = memoria.session_brief(key, previous=point, **options)
    check.assertEqual(updated["checkpoint"].cut, current.cut)
    again = memoria.Checkpoint.from_json(updated["checkpoint"].to_json())
    check.assertEqual(memoria.session_brief(key, previous=again, **options)["invalidated"], [])
    return updated["invalidated"]


def check_invalidated_inputs(project, admin):
    """P31 usa dos antecedentes. Tras fusionarlos conserva la primera invalidación."""
    from servidor.agentes import memoria, mercado
    from servidor.investigacion import grafo
    from servidor.investigacion.history import record_version

    key = project.pk
    events = {c["question_id"]: c["event_id"] for c in split_example(project).data["children"]}
    actor = dict(actor_id="equipo", reason="Comparar horarios de ambas salas")
    for prerequisite in ("P17", "P30"):
        grafo.depend(key, consumer="P31", prerequisite=prerequisite, **actor)
    for task, question, role in (("sala", "P31", "check"), ("anual", "P23", "check"),
                                 ("replica", "P31", "independent_reproducer")):
        mercado.publish_task(key, events[question], task_id=task, role=role, target_version="V1",
                             skill="costes", estimated_minutes=10, estimated_tokens=400, priority=1, **actor)
    session = mercado.Session("Sol", "sala", frozenset({"costes"}), 60, 12000)

    def read(task="sala", *, previous=None, questions=None, shared_tokens=None):
        return memoria.session_brief(key, task_id=task, task_version="t1", previous=previous,
                                     session=replace(session, questions=questions), now=0,
                                     research_margin=6000, handoff_margin=1000, shared_tokens=shared_tokens)

    def revise(question, previous=None, reason=actor["reason"]):
        version = record_version(project_id=key, question_id=question, event_id=uuid4().hex,
                                 version=3 if previous else 2,
                                 text=f"¿Qué horarios cubre {question}?", author_id="equipo",
                                 origin="Ensayo", reason=reason, rule_id=project.root.rule_id,
                                 rule_version=project.root.rule_version)
        row = grafo.reopen(key, user=admin, previous_event=previous or events[question], event_id=version.pk,
                           reason=reason)
        return row.sequence, version.pk

    initial = read()
    check.assertEqual(initial["invalidated"], [])
    # P31 consume P17. Al fusionar P17 con P30 su requisito P23
    # pasa a P30 y la revisión no borra la marca anterior de P31.
    with transaction.atomic():
        grafo.depend(key, consumer="P17", prerequisite="P23", **actor)
        fusion = grafo.merge(key, duplicate="P17", target="P30", **actor)
        changed, _ = revise("P23")
        graph = grafo.snapshot(key)
        check.assertEqual(graph.requirements["P30"], ["P23"])
        check.assertEqual(graph.invalidated["P31", "P30"].since, fusion.sequence)
        check.assertEqual(graph.invalidated["P30", "P23"].since, changed)
        transaction.set_rollback(True)
    first, fee = revise("P17")
    notice = dict(question_id="P31", prerequisite="P17", since=first,
                  previous_event=events["P17"], event_id=fee, reason=actor["reason"])
    after = read(previous=initial["checkpoint"])
    check.assertEqual(after["invalidated"], [notice])
    check.assertEqual(read(previous=after["checkpoint"])["invalidated"], [])
    check.assertEqual(read(questions=frozenset({"P31", "P30"}))["invalidated"], [])
    check.assertEqual(read("anual")["invalidated"], [])
    check.assertEqual(read("replica")["invalidated"], [])
    with transaction.atomic():
        reason = "Revisar la tarifa nocturna"
        _, latest = revise("P17", fee, reason)
        for point in (initial["checkpoint"], after["checkpoint"]):
            delta = read(previous=point, shared_tokens=0)
            check.assertEqual((delta["context"], delta["estimated_tokens"]), ("", 0))
            check.assertEqual(delta["invalidated"], [dict(notice, event_id=latest, reason=reason)])
            check.assertEqual(read(previous=delta["checkpoint"])["invalidated"], [])
        check.assertEqual(read(questions=frozenset({"P31", "P30"}))["invalidated"], [])
        transaction.set_rollback(True)
    second, discount = revise("P30")
    both = read()
    check.assertEqual(both["invalidated"], [notice, dict(question_id="P31", prerequisite="P30", since=second,
                                                        previous_event=events["P30"], event_id=discount,
                                                        reason=actor["reason"])])
    check_rejected_structure(key, both["checkpoint"], read, actor)
    merged = grafo.merge(key, duplicate="P17", target="P30", **actor)
    folder = Path(connection.settings_dict["NAME"]).parent
    connection.close()
    reader = subprocess.run(
        [sys.executable, "-B", "-W", "error", "-m", "pruebas.graph_case", str(folder), "--avisos", key],
        input=both["checkpoint"].to_json(), capture_output=True, text=True, timeout=10,
        env={"PATH": os.defpath, "TMPDIR": str(folder)})
    check.assertEqual(reader.returncode, 0, reader.stderr)
    check.assertEqual(grafo.snapshot(key, until=first - 1).invalidated, {})
    check.assertEqual(len(grafo.snapshot(key, until=merged.sequence - 1).invalidated), 2)
    check.assertEqual(grafo.snapshot(key).invalidated, {
        ("P31", "P30"): grafo.InvalidatedInput("P17", events["P17"], first, merged.sequence)})
    updated = read(previous=both["checkpoint"])
    check.assertEqual(updated["invalidated"], [dict(notice, prerequisite="P30", event_id=discount)])
    check.assertEqual(json.loads(reader.stdout), updated["invalidated"])
    check.assertEqual(read()["invalidated"], updated["invalidated"])
    check.assertEqual(read(previous=updated["checkpoint"])["invalidated"], [])
    check.assertEqual(read(questions=frozenset({"P31", "P30"}))["invalidated"], [])
    check.assertEqual(read("anual")["invalidated"], [])
    revise("P31")
    check.assertEqual(grafo.snapshot(key).invalidated, {})


def check_rejected_structure(key, checkpoint, read, actor):
    """Los rechazos conservan ambos avisos sin volver a emitirlos al lector."""
    from servidor.agentes.memoria import Checkpoint
    from servidor.investigacion import grafo
    from servidor.investigacion.acciones import timeline

    stored = checkpoint.to_json()
    expected = read(previous=checkpoint)
    graph = grafo.snapshot(key)
    check.assertEqual(len(graph.invalidated), 2)
    check.assertEqual((expected["changed"], expected["invalidated"], expected["checkpoint"].cut),
                      ([], [], graph.cut))
    records = list(timeline(key).values())
    for change in (lambda: grafo.merge(key, duplicate="P31", target="P30", **actor),
                   lambda: grafo.merge(key, duplicate="P17", target="P31", **actor),
                   lambda: grafo.depend(key, consumer="P17", prerequisite="P31", **actor),
                   lambda: grafo.move(key, question="P31", from_parent="P1", to_parent="P30", **actor)):
        with check.assertRaisesRegex(ValueError, "ciclo"):
            change()
        connection.close()
        check.assertEqual(list(timeline(key).values()), records)
        check.assertEqual(grafo.snapshot(key), graph)
        check.assertEqual(read(previous=Checkpoint.from_json(stored)), expected)


def check_atomic_dependency(project, admin):
    """La misma tarifa conserva una hoja aunque dos cálculos la necesiten."""
    from django.core.exceptions import PermissionDenied
    from pruebas.panel_case import pause
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.estructura import decide, open_leaves
    from servidor.investigacion.grafo import depend, snapshot
    from servidor.investigacion.history import history
    from servidor.investigacion.navegacion import coverage, projection

    key = project.pk
    split_example(project)
    event = snapshot(key).nodes["P17"]["event_id"]
    options, *_ = debate(project, event, "Identificar la tarifa por hora")
    decide(key, event, **options, assessment=dict(bounded=True, independent_check=True, little_gain=True))
    before = snapshot(key)
    link = dict(prerequisite="P17", actor_id="equipo", reason="Usar la tarifa de esta sede")
    first = depend(key, consumer="P23", **link)
    pause(project, admin, "pause")
    paused = snapshot(key)
    with check.assertRaisesRegex(PermissionDenied, "pausa"):
        depend(key, consumer="P31", **link)
    check.assertEqual(snapshot(key), paused)
    pause(project, admin, "resume")
    second = depend(key, consumer="P31", **link)
    depend(key, consumer="P30", prerequisite="P23", actor_id="equipo", reason="Descuento por coste anual")
    graph = snapshot(key)
    check.assertEqual(graph.nodes, before.nodes)
    check.assertEqual(graph.children, before.children)
    for consumer, row in (("P23", first), ("P31", second)):
        check.assertEqual(row.data["source_event"], graph.nodes[consumer]["event_id"])
        check.assertEqual(row.data["target_event"], event)
        check.assertEqual(graph.input_versions(consumer), {"P17": event})
    # Dos ciclos directos y el retorno indirecto por P30 y P23.
    saved = list(timeline(key).values())
    for target in ("P23", "P31", "P30"):
        with check.assertRaisesRegex(ValueError, "ciclo"):
            depend(key, consumer="P17", prerequisite=target, actor_id="equipo", reason="Validar la tarifa")
    connection.close()
    check.assertEqual(snapshot(key), graph)
    check.assertEqual(list(timeline(key).values()), saved)
    check.assertEqual(list(history(key, "P17").values_list("event_id", flat=True)), [event])

    with editing(key) as locked:
        result = append(locked, event, kind="trial.result", actor_id="muestra",
                        reason="Tarifa ficticia contrastada", data={"state": "confirmed"})
    rows = list(timeline(key))
    for cut, consumers, solved in ((before.cut, [], 0), (first.sequence, ["P23"], 0),
                                   (second.sequence, ["P23", "P31"], 0), (result.sequence, ["P23", "P31"], 1)):
        tree = snapshot(key, until=cut)
        nodes, _ = projection(tree)
        root = nodes[tree.root]
        check.assertCountEqual(nodes["P17"]["affected"], consumers)
        check.assertEqual(list(open_leaves(tree)), [] if solved else ["P17"])
        check.assertEqual((len(nodes), root["solved"], root["total"]), (5, solved, 1))
        check.assertEqual(coverage(tree, rows), (solved, 1))


def check_tree(project):
    """El orden de lectura se basa en el alta original, incluso tras mover y fusionar."""
    from pruebas.idioma_case import elements
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.estructura import decide
    from servidor.investigacion.grafo import merge, move, snapshot
    from servidor.telemetria.models import QuestionEvent

    key = project.pk
    guest = client()
    actor = dict(actor_id="equipo", reason="Agrupar periodos del mismo año")
    first = split_example(project)

    def split(parent, codes, day):
        event = snapshot(key).nodes[parent]["event_id"]
        options, *_ = debate(project, event, "Separar periodos")
        parts = [child(q, f"¿Tarifa de {q}?", "Contrastar el periodo") for q in codes]
        # Una misma fecha para todas las hermanas. El orden de entrada no es numérico.
        stamp = (first.occurred_at + timedelta(days=day)).strftime("%Y-%m-%d %H:%M:%S.000")
        connection.connection.create_function("strftime", -1, lambda fmt, when: stamp)
        try:
            return decide(key, event, **options, children=parts)
        finally:
            connection.close()

    split("P23", ["P8", "P50", "P11"], 1)
    split("P30", ["P9", "P6"], 2)
    check.assertEqual(QuestionEvent.objects.filter(project_id=key, question_id__in=[
        "P8", "P50", "P11"]).values("recorded_at").distinct().count(), 1)
    moved = move(key, question="P31", from_parent="P1", to_parent="P23", **actor)
    merged = merge(key, duplicate="P9", target="P8", **actor)
    merged_graph = snapshot(key, until=merged.sequence)
    nodes = merged_graph.nodes
    walk, cursor = merged_graph.walk(limit=100, max_depth=10)
    check.assertIsNone(cursor)
    check.assertEqual(len(nodes), 9)
    check.assertCountEqual([q for _, q in walk], list(nodes))
    check.assertNotIn("P9", nodes)
    check.assertCountEqual([q for q, children in merged_graph.children.items() if "P8" in children], ["P23", "P30"])
    event = nodes["P8"]["event_id"]
    options, *_ = debate(project, event, "Confirmar el periodo")
    atomic = decide(key, event, **options, assessment=dict(
        bounded=True, independent_check=True, little_gain=True))
    with editing(key) as locked:
        append(locked, event, kind="trial.result", data=dict(state="confirmed"), **actor)
        append(locked, nodes["P30"]["event_id"], kind="trial.result",
               data=dict(state="provisional"), **actor)
        append(locked, locked.root_id, kind="trial.result", data=dict(state="provisional"), **actor)

    def read(cut, expected, **params):
        if cut:
            params["corte"] = cut
        response = guest.get(f"/p/{key}/", params)
        check.assertEqual(response.status_code, 200)
        doc = parse_html(response.content.decode())
        tree, = elements(doc, "div", **{"class": "box browser"})
        codes = [c.children[0] for c in elements(tree, "span", **{"class": "code"})]
        check.assertEqual(codes, expected.split())
        return tree, doc

    read(first.sequence, "P1 P31 P30 P23 P17")
    read(moved.sequence, "P1 P30 P9 P6 P23 P50 P11 P8 P31 P17")
    order = "P1 P30 P6 P8 P23 P50 P11 P8 P31 P17"
    tree, _ = read(merged.sequence, order)
    check.assertFalse(any(elements(tree, "progress")))
    tree, _ = read(atomic.sequence, order)
    check.assertNotIn("[+]", tree)
    check.assertEqual([dict(p.attributes)["value"] for p in elements(tree, "progress")], ["0"] * 3)
    for _ in range(2):
        tree, doc = read(None, order, pregunta="P8")
        check.assertEqual(tree.count("Compartida"), 1)
        selected, = elements(tree, "a", **{"aria-current": "true"})
        check.assertIn("P8", selected)
        check.assertNotIn("Compartida", selected)
        check.assertIn("[P]", tree)
        check.assertIn("[+]", tree)
        # La misma hoja cuenta una vez en cada rama y solo una en el proyecto.
        bars = [dict(p.attributes) for p in elements(tree, "progress")]
        check.assertEqual([(p["value"], p["max"]) for p in bars], [("1", "1")] * 3)
        branches = list(elements(tree, "details"))
        check.assertEqual(len(branches), 3)
        check.assertTrue(all("open" in dict(b.attributes) for b in branches))
        # P30 tiene su propia síntesis provisional aun con cobertura completa.
        summary = next(elements(branches[1], "summary"))
        check.assertIn("P30", summary)
        check.assertIn("Resultado provisional", summary)
        check.assertIn("1 de 1 pregunta atómica resuelta", summary)
        sheet, = elements(doc, id="ficha")
        route, = elements(sheet, "p", **{"class": "eyebrow"})
        check.assertEqual([a.children[0] for a in elements(route, "a")], ["P1", "P30"])
        connection.close()
    read(atomic.sequence, "P1 P30 P8 P23 P8", buscar="P8")
    # Declarar P11 atómica cambia el denominador. Solo el dictamen cambia el numerador.
    second = nodes["P11"]["event_id"]
    options, *_ = debate(project, second, "Comprobar otro periodo")
    pending = decide(key, second, **options, assessment=dict(
        bounded=True, independent_check=True, little_gain=True))
    with editing(key) as locked:
        append(locked, second, kind="trial.result", data=dict(state="confirmed"), **actor)
    tree, _ = read(pending.sequence, order, pregunta="P11")
    bars = [dict(p.attributes) for p in elements(tree, "progress")]
    check.assertEqual([(b["aria-label"], b["value"], b["max"]) for b in bars], [
        ("Cobertura · P1", "1", "2"), ("Cobertura · P30", "1", "1"),
        ("Cobertura · P23", "1", "2"),
    ])
    tree, _ = read(None, order, pregunta="P11")
    check.assertEqual([dict(p.attributes)["value"] for p in elements(tree, "progress")], ["2", "1", "2"])


def check_levels(project):
    from servidor.investigacion.acciones import editing, timeline
    from servidor.investigacion.estructura import decide
    from servidor.investigacion.grafo import depend, merge, move, snapshot
    from servidor.investigacion.rondas import begin_round

    key = project.pk
    split_example(project)

    def split(parent, numbers):
        event = snapshot(key).nodes[parent]["event_id"]
        options, _, _ = debate(project, event, "Comparar tarifas por periodo")
        parts = [child(f"P{i}", f"¿Tarifa del periodo {i}?", f"Documentar periodo {i}")
                 for i in numbers]
        decide(key, event, **options, children=parts)

    split("P23", [100, 101, 102])
    split("P31", [103, 104, 105])
    split("P100", range(200, 290))
    actor = dict(actor_id="equipo", reason="El periodo 105 coincide con el 100")
    # Adelantar el reloj de la conexión SQLite solo durante la fusión.
    # En un segundo exacto SQLite guarda .000 y Django omite la fracción al consultar.
    future = timeline(key).last().occurred_at.replace(microsecond=0) + timedelta(days=1)
    stamp = future.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    connection.connection.create_function("strftime", -1, lambda fmt, when: stamp)
    try:
        change = merge(key, duplicate="P105", target="P100", **actor)
    finally:
        connection.close()
    check.assertEqual(change.occurred_at, future)
    event = snapshot(key).nodes["P17"]["event_id"]
    options, _, _ = debate(project, event, "Recuperar la tarifa")
    decide(key, event, **options, assessment=dict(
        bounded=True, independent_check=True, little_gain=True))
    depend(key, consumer="P17", prerequisite="P200", actor_id="equipo",
           reason="Hace falta el dato del primer periodo")
    graph = snapshot(key)
    check.assertEqual(graph.nodes["P17"]["decision"], "atomic")
    check.assertEqual(graph.children["P31"], ["P103", "P104", "P100"])
    check.assertEqual(graph.requirements["P17"], ["P200"])
    check.assertNotIn("P105", graph.requirements)
    check.assertEqual(len(graph.nodes), 100)
    starts = timeline(key).filter(kind="round.start").values_list("event_id", flat=True)
    check.assertCountEqual(starts, [node["event_id"] for node in graph.nodes.values()]
                           + [graph.archived["P105"]["event_id"]])
    with check.assertRaisesRegex(ValueError, "ya tiene una ronda inicial"):
        with editing(key) as locked:
            begin_round(locked, graph.nodes["P100"]["event_id"], actor_id="sistema",
                        reason="Segundo padre", criteria="Repetición de ensayo")
    expected = ([(0, "P1")] + [(1, q) for q in ("P17", "P23", "P30", "P31")]
                + [(2, f"P{i}") for i in range(100, 105)]
                + [(3, f"P{i}") for i in range(200, 290)])
    check.assertEqual(graph.walk(limit=100, max_depth=3), (expected, None))
    root, start = graph.walk(limit=100, max_depth=0)
    check.assertEqual(root, [(0, "P1")])
    check.assertEqual(graph.walk(limit=100, max_depth=3, cursor=start), (expected[1:], None))
    check.assertEqual(snapshot(key, until=0).walk(limit=1, max_depth=0), ([], None))
    for limit, depth in [(0, 1), (True, 2), (2, -1), (1, False), (1, None)]:
        with check.assertRaises(ValueError):
            graph.walk(limit=limit, max_depth=depth)

    # P100 ya está en cola al interrumpir antes de su segundo padre.
    seen, cursor = graph.walk(limit=4, max_depth=1)
    check.assertEqual(seen, expected[:4])
    with check.assertRaises(ValueError):
        graph.walk(limit=7, max_depth=1, cursor=replace(cursor, project_id="otro"))
    connection.close()
    restored = snapshot(key, until=cursor.cut)
    next_batch = restored.walk(limit=7, max_depth=1, cursor=cursor)
    check.assertEqual(next_batch, graph.walk(limit=7, max_depth=1, cursor=cursor))
    batch, paused = next_batch
    check.assertEqual(batch, [(1, "P31")])
    check.assertEqual(restored.walk(limit=7, max_depth=1, cursor=paused), ([], paused))
    seen.extend(batch)
    while paused is not None:
        batch, paused = restored.walk(limit=7, max_depth=3, cursor=paused)
        check.assertTrue(0 < len(batch) <= 7)
        seen.extend(batch)
        check.assertLessEqual(len(seen), 100)
    check.assertEqual(seen, expected)
    check.assertEqual(timeline(key).last().sequence, graph.cut)
    before = snapshot(key, until=change.sequence - 1)
    check.assertEqual(len(before.walk(limit=110, max_depth=3)[0]), 101)
    # El reloj retrocedió. La lectura por fecha debe ser reproducible por secuencia.
    dated = snapshot(key, at=timeline(key).last().occurred_at)
    check.assertIn("P105", dated.nodes)
    check.assertEqual(dated.cut, before.cut)
    prefix, checkpoint = dated.walk(limit=4, max_depth=1)
    suffix, end = snapshot(key, until=checkpoint.cut).walk(
        limit=100, max_depth=3, cursor=checkpoint)
    check.assertEqual((prefix + suffix, end), before.walk(limit=101, max_depth=3))
    check.assertEqual(snapshot(key, at=future - timedelta(microseconds=1)), before)
    check.assertEqual(snapshot(key, at=future).cut, graph.cut)
    check.assertEqual(snapshot(key, at=future), graph)
    with check.assertRaises(ValueError):
        before.walk(limit=7, max_depth=3, cursor=cursor)

    # El segundo padre aparece ahora después de visitar P100.
    move(key, question="P31", from_parent="P1", to_parent="P30",
         actor_id="equipo", reason="Agrupar alternativas por descuento")
    moved = snapshot(key)
    with check.assertRaises(ValueError):
        moved.walk(limit=7, max_depth=3, cursor=cursor)
    first, resume = moved.walk(limit=7, max_depth=3)
    check.assertEqual(first, expected[:4] + expected[5:8])
    rest, end = moved.walk(limit=100, max_depth=3, cursor=resume)
    check.assertIsNone(end)
    check.assertEqual(rest, [(2, "P31")] + expected[10:] + [(3, "P103"), (3, "P104")])
    check.assertEqual(snapshot(key, until=cursor.cut).walk(limit=100, max_depth=3, cursor=cursor),
                      (expected[4:], None))

    # El orden por niveles de walk no limita la lectura pública de las 90 hermanas.
    from pruebas.idioma_case import elements
    guest = client()
    sisters = [f"P{i}" for i in range(289, 199, -1)]

    def pages(cut, expected, shared):
        for start in range(0, len(expected), 50):
            params = dict(pregunta="P100", pagina=start // 50 + 1, corte=cut)
            response = guest.get(f"/p/{key}/", params)
            check.assertEqual(response.status_code, 200)
            html = response.content.decode()
            check.assertEqual(html.count("<details"), html.count("</details>"))
            tree, = elements(parse_html(html), "div", **{"class": "box browser"})
            cards = list(elements(tree, "a", **{"class": "node wrap"}))
            codes = [next(elements(a, "span", **{"class": "code"})).children[0] for a in cards]
            check.assertEqual(codes[0], "P1")
            check.assertEqual(codes.count("P100"), 2 if shared else 1)
            check.assertEqual(tree.count("Compartida"), int(shared))
            parents = [next(elements(a, "small", **{"class": "tree-parent"})).children[0]
                       for q, a in zip(codes, cards) if q == "P100"]
            check.assertEqual(parents, ["Forma parte de P31", "Forma parte de P23"] if shared
                              else ["Forma parte de P23"])
            selected, = elements(tree, "a", **{"aria-current": "true"})
            check.assertIn("P100", selected)
            # El contexto y los enlaces a otras rutas no consumen resultados.
            results = [q for q, a in zip(codes, cards) if "Contexto" not in a and "Compartida" not in a]
            check.assertEqual(results, expected[start:start + 50])

    pages(before.cut, "P1 P31 P105 P104 P103 P30 P23 P102 P101 P100".split() + sisters + ["P17"], False)
    pages(graph.cut, "P1 P31 P104 P103 P100".split() + sisters + "P30 P23 P102 P101 P17".split(), True)
    pages(moved.cut, "P1 P30 P31 P104 P103 P100".split() + sisters + "P23 P102 P101 P17".split(), True)


def check_leaf_cuts(project, admin):
    """T013, T014, T027, T029 y T030. Hojas y decisiones al fusionar P25 con P30 y reabrir P17."""
    from servidor.investigacion import grafo
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.estructura import decide
    from servidor.investigacion.history import record_version

    key = project.pk
    split = split_example(project)
    event = grafo.snapshot(key).nodes["P23"]["event_id"]
    options, _, _ = debate(project, event, "Separar horas e importe")
    annual = decide(key, event, **options, children=[
        child("P24", "¿Cuántas horas se reservan?", "Contar horas de uso"),
        child("P25", "¿Qué descuento se aplica?", "Calcular el descuento"),
    ])
    events = {c["question_id"]: c["event_id"] for c in split.data["children"] + annual.data["children"]}
    p25 = events["P25"]
    actor = dict(actor_id="equipo", reason="P25 repite el descuento de P30")
    # Una dependencia no es una subpregunta. P31 sigue siendo hoja.
    grafo.depend(key, consumer="P31", prerequisite="P25", **actor)
    options, _, _ = debate(project, events["P17"], "Acotar una única tarifa")
    decide(key, events["P17"], **options, assessment=dict(
        bounded=True, independent_check=True, little_gain=True))
    options, _, _ = debate(project, events["P30"], "Reconsiderar el descuento")
    options["assessment_reasons"] = dict(
        bounded="Solo se estudia el descuento anual.",
        independent_check="Se puede cotejar la tarifa publicada.",
        little_gain="Falta distinguir los descuentos por duración y por volumen.")
    decide(key, events["P30"], **options, assessment=dict(
        bounded=True, independent_check=True, little_gain=False))
    merged = grafo.merge(key, duplicate="P25", target="P30", **actor)
    p17 = grafo.snapshot(key).nodes["P17"]["event_id"]
    version = record_version(project_id=key, question_id="P17", event_id=uuid4().hex, version=2,
                             text="¿Qué tarifa por hora rige en 2030?", author_id="equipo",
                             origin="Ensayo", reason="Precisar el año", rule_id=project.root.rule_id,
                             rule_version=project.root.rule_version)
    from servidor.investigacion.rondas import public_round
    change = grafo.reopen(key, user=admin, previous_event=p17, event_id=version.pk, reason="Precisar el año")
    start = timeline(key, event_id=version.pk).get(kind="round.start")
    check.assertEqual((start.sequence, start.data["visible_from"]), (change.sequence - 1, change.sequence))
    for cut in (start.sequence - 1, start.sequence):
        check.assertIsNone(public_round(key, version.pk, until=cut))
        check.assertEqual(grafo.snapshot(key, until=cut).nodes["P17"]["event_id"], p17)
    check.assertIsNotNone(public_round(key, version.pk, until=change.sequence))
    check.assertEqual(grafo.snapshot(key, until=change.sequence).nodes["P17"]["event_id"], version.pk)
    connection.close()
    last = timeline(key).last().sequence
    saved = list(timeline(key).values())

    cuts = [0, split.sequence, annual.sequence, merged.sequence, last]
    views = grafo.leaf_cuts(key, cuts)
    check.assertEqual([view.cut for view in views], cuts)
    for view in views:
        # La pasada única coincide con la reconstrucción aislada de cada corte.
        check.assertEqual((list(view.order), None), grafo.snapshot(key, until=view.cut).walk(limit=100, max_depth=10))
    first = [(0, "P1")] + [(1, q) for q in ("P17", "P23", "P30", "P31")]
    check.assertEqual([list(view.order) for view in views], [
        [], first, first + [(2, "P24"), (2, "P25")], first + [(2, "P24")], first + [(2, "P24")]])
    # P30 tiene dos padres tras la fusión y cuenta una sola vez.
    check.assertEqual([[q for q, _, _ in view.leaves] for view in views], [
        [], ["P17", "P23", "P30", "P31"], ["P17", "P30", "P31", "P24", "P25"],
        ["P17", "P30", "P31", "P24"], ["P17", "P30", "P31", "P24"]])
    check.assertEqual([view.aliases for view in views], [(), (), (), (("P25", "P30"),), (("P25", "P30"),)])
    decision_views = grafo.decision_cuts(key, cuts)

    def rows(*names):
        return tuple((q, events[q], 1) for q in names)

    root = ("P1", project.root_id, project.root.version)
    branches = (root,) + rows("P23")
    check.assertEqual([view.cut for view in decision_views], cuts)
    check.assertEqual([view.order for view in decision_views], [view.order for view in views])
    check.assertEqual([view.pending for view in decision_views], [
        (), rows("P17", "P23", "P30", "P31"),
        rows("P17", "P30", "P31", "P24", "P25"), rows("P31", "P24"),
        (("P17", version.pk, 2),) + rows("P31", "P24"),
    ])
    check.assertEqual([view.reconsidered for view in decision_views],
                      [(), (), (), rows("P30"), rows("P30")])
    check.assertEqual([view.split for view in decision_views], [(), (root,), branches, branches, branches])
    check.assertEqual([view.atomic for view in decision_views], [(), (), (), rows("P17"), ()])
    for view in decision_views:
        check.assertEqual(grafo.decision_cuts(key, [view.cut]), [view])
    # P17 sigue sin hijas tanto pendiente como declarada atómica.
    for cut in (annual.sequence, merged.sequence):
        check.assertEqual(grafo.snapshot(key, until=cut).children["P17"], [])
    hidden, published = grafo.decision_cuts(key, [start.sequence, change.sequence])
    check.assertEqual(hidden, replace(decision_views[3], cut=start.sequence))
    check.assertEqual(published, decision_views[4])
    check.assertEqual(views[3].leaves[0], ("P17", p17, 1))
    check.assertEqual(views[4].leaves[0], ("P17", version.pk, 2))
    invalidated = {("P31", "P30"): grafo.InvalidatedInput("P25", p25, merged.sequence, merged.sequence)}
    check.assertEqual(grafo.snapshot(key, until=merged.sequence).invalidated, invalidated)
    current = grafo.snapshot(key)
    check.assertCountEqual([q for q, children in current.children.items() if "P30" in children], ["P1", "P23"])
    check.assertEqual(current.archived["P25"]["event_id"], p25)
    check.assertEqual(current.invalidated, invalidated)

    empty = grafo.contrast_leaves(key, 0, split.sequence)
    check.assertEqual(empty["only_current"], ["P17", "P23", "P30", "P31"])
    check.assertEqual(empty["only_historical"], [])
    contrast = grafo.contrast_leaves(key, annual.sequence)
    check.assertEqual((contrast["historical"], contrast["current"]), (views[2], views[4]))
    check.assertEqual((contrast["only_historical"], contrast["only_current"]), (["P25"], []))
    check.assertEqual(contrast["merged"], {"P25": "P30"})
    check.assertEqual(contrast["revised"], [("P17", p17, version.pk)])
    # Una división no es una fusión. P23 deja de ser hoja sin alias.
    divided = grafo.contrast_leaves(key, split.sequence, merged.sequence)
    check.assertEqual((divided["only_historical"], divided["only_current"]), (["P23"], ["P24"]))
    check.assertEqual((divided["merged"], divided["revised"]), ({}, []))
    check.assertIn("P23", [q for _, q in divided["current"].order])
    same = grafo.contrast_leaves(key, last)
    check.assertEqual((same["historical"], same["only_historical"], same["only_current"], same["revised"]),
                      (views[4], [], [], []))
    for args in ((key, last + 1), (key, merged.sequence, split.sequence), (key, True), (key, -1),
                 (key, 0, last + 1)):
        with check.assertRaises(ValueError):
            grafo.contrast_leaves(*args)
    for wrong in ([merged.sequence, split.sequence], [0, last + 1], [-1], [False]):
        with check.assertRaises(ValueError):
            grafo.leaf_cuts(key, wrong)
        with check.assertRaises(ValueError):
            grafo.decision_cuts(key, wrong)
    connection.close()
    check.assertEqual(grafo.snapshot(key).invalidated, invalidated)
    check.assertEqual(grafo.leaf_cuts(key, cuts), views)
    check.assertEqual(grafo.decision_cuts(key, cuts), decision_views)
    check.assertEqual(list(timeline(key).values()), saved)


def check_simulation_batches(project):
    """El lote cuenta debates que avanzan, incluso si una hija tiene dos padres."""
    from servidor.investigacion import estructura, grafo, rondas
    from servidor.investigacion.acciones import append, editing, timeline

    key = project.pk
    records = timeline(key)
    children = split_example(project).data["children"]

    def open_branch(branch):
        event = branch["event_id"]
        _, selected = rondas.simulate_proposals(key, event, version=branch["version"])
        rondas.simulate_reveal(key, event, version=branch["version"])
        return selected

    choices = {branch["question_id"]: open_branch(branch) for branch in children}
    tariff, annual, discounts, duplicate = children
    estructura.decide(key, tariff["event_id"], actor_id="Equipo de ensayo", selected=choices["P17"],
                      scope=tariff["scope"], reason="Se puede comprobar una única tarifa.", dissent=[],
                      assessment=dict(bounded=True, independent_check=True, little_gain=True),
                      closure_criteria=tariff["closure_criteria"])
    actor = dict(actor_id="equipo", reason="Contrastar con la tarifa de ensayo")
    grafo.depend(key, consumer="P23", prerequisite="P17", **actor)
    before = records.last().sequence
    for limit, depth in ((True, 1), (0, 1), (-1, 1), (1, False), (1, -1)):
        with check.assertRaises(ValueError):
            rondas.simulate_walk(key, limit=limit, max_depth=depth)
    check.assertEqual(records.last().sequence, before)

    def advance(depth, level, question):
        cut = records.last().sequence
        check.assertEqual(rondas.simulate_walk(key, limit=1, max_depth=depth),
                          [(level, question, (cut + 1, cut + 2, cut + 3))])
        check.assertEqual(records.last().sequence, cut + 3)

    advance(1, 1, "P30")
    # El resultado de P31 impide nuevos turnos y no se hereda al fusionarla.
    with editing(key) as locked:
        confirmed = append(locked, duplicate["event_id"], kind="trial.result", data=dict(state="confirmed"),
                           actor_id="equipo", reason="Comparación ficticia completada")
    check.assertEqual(rondas.simulate_walk(key, limit=1, max_depth=1), [])
    check.assertEqual(records.last(), confirmed)
    split = estructura.simulate_split(key, discounts["event_id"], version=1, selected=choices["P30"])
    for branch in split.data["children"]:
        open_branch(branch)
    # P2 pertenece a P30 y a la raíz. La ruta más corta determina su nivel.
    grafo.merge(key, duplicate="P31", target="P2", **actor)
    advance(1, 1, "P2")
    cut = records.last().sequence
    check.assertEqual(rondas.simulate_walk(key, limit=1, max_depth=1), [])
    check.assertEqual(records.last().sequence, cut)
    advance(2, 2, "P3")
    cut = records.last().sequence
    check.assertEqual(rondas.simulate_walk(key, limit=10, max_depth=10), [])
    check.assertEqual(records.last().sequence, cut)
    for branch in (tariff, annual, duplicate):
        check.assertFalse(rondas.public_round(key, branch["event_id"])["comments"])


def check_wide_shared_batches(project):
    """T014, T015 y T027. Una tarifa sirve a tres ramas; otra sigue esperando datos."""
    from servidor.administracion.fuentes import submit_source
    from servidor.investigacion import ayuda, estructura, grafo, rondas
    from servidor.investigacion.acciones import append, editing, timeline

    key = project.pk
    tariff, annual, discounts, duplicate = split_example(project).data["children"]

    def open_branch(branch):
        rondas.simulate_proposals(key, branch["event_id"], version=branch["version"])
        rondas.simulate_reveal(key, branch["event_id"], version=branch["version"])

    options, *_ = debate(project, tariff["event_id"], "Acotar la tarifa compartida")
    reasons = dict(bounded="Una tarifa por hora en una sede.",
                   independent_check="Otro equipo puede leer el tarifario.",
                   little_gain="La tarifa tiene una sola unidad de cobro.")
    estructura.decide(key, tariff["event_id"], **options, assessment=dict.fromkeys(reasons, True),
                      assessment_reasons=reasons)

    def divide(branch, codes):
        options, *_ = debate(project, branch["event_id"], "Separar los datos de cada periodo")
        decision = estructura.decide(key, branch["event_id"], **options, children=[
            child(code, f"¿Qué dato corresponde a {code}?", f"Contrastar el dato de {code}")
            for code in codes])
        for node in decision.data["children"]:
            open_branch(node)
        return [node["question_id"] for node in decision.data["children"]]

    left = divide(annual, [f"P{i}" for i in range(100, 110)])
    right = divide(discounts, [f"P{i}" for i in range(200, 210)])
    open_branch(duplicate)
    actor = dict(actor_id="equipo", reason="Compartir la tarifa ficticia")
    consumers = ["P31", "P100", "P200"]
    for consumer in consumers:
        grafo.depend(key, consumer=consumer, prerequisite="P17", **actor)
    grafo.depend(key, consumer="P101", prerequisite="P200", actor_id="equipo",
                 reason="Esta rama aún espera el dato del periodo 200")
    before = grafo.snapshot(key)
    check.assertCountEqual([q for q, inputs in before.requirements.items() if "P17" in inputs], consumers)
    check.assertEqual(before.requirements["P101"], ["P200"])
    saved = list(timeline(key).values())
    # Tres retornos directos y uno indirecto por P101 y P200.
    for prerequisite in ("P100", "P200", "P31", "P101"):
        with check.assertRaisesRegex(ValueError, "ciclo"):
            grafo.depend(key, consumer="P17", prerequisite=prerequisite, actor_id="equipo",
                         reason="Comprobar que la tarifa no dependa de sus consumidores")
    connection.close()
    check.assertEqual(list(timeline(key).values()), saved)
    check.assertEqual(grafo.snapshot(key), before)

    order = ([(0, "P1")] + [(1, q) for q in ("P17", "P23", "P30", "P31")]
             + [(2, q) for q in left + right])
    check.assertEqual(before.walk(limit=100, max_depth=2), (order, None))
    prefix, cursor = before.walk(limit=6, max_depth=2)
    check.assertIsNotNone(cursor)
    connection.close()
    restored = grafo.snapshot(key, until=cursor.cut)
    suffix, end = restored.walk(limit=100, max_depth=2, cursor=cursor)
    check.assertEqual((prefix + suffix, end), (order, None))

    records = timeline(key)

    def advance(ready, waiting):
        # Cada lote nuevo recorre el árbol desde la raíz. Ninguna rama ocupa dos turnos.
        initial = records.last().sequence
        status = ayuda.availability(key)
        check.assertEqual({q: v["missing"] for q, v in status.items() if v["missing"]}, waiting)
        for level, question in ready:
            cut = records.last().sequence
            check.assertEqual(rondas.simulate_walk(key, limit=1, max_depth=2),
                              [(level, question, (cut + 1, cut + 2, cut + 3))])
        cut = records.last().sequence
        check.assertEqual(rondas.simulate_walk(key, limit=100, max_depth=2), [])
        check.assertEqual(records.last().sequence, cut)
        check.assertEqual(list(records.filter(sequence__gt=initial).values_list("event_id", flat=True)),
                          [before.nodes[q]["event_id"] for _, q in ready for _ in range(3)])

    def confirm(question):
        with editing(key) as locked:
            append(locked, before.nodes[question]["event_id"], kind="trial.result",
                   data=dict(state="confirmed"), actor_id="equipo", reason="Resultado ficticio confirmado")

    def authorize(question, request, uses, datum):
        event = before.nodes[question]["event_id"]
        ayuda.request_help(key, event, actor_id="Sol", request_id=request, category="datos", public=True,
                           attempts="Consulta al catálogo local", need=f"Fuente para {question}",
                           action="Documentar el dato y su vigencia", responsible="Sede")
        source = submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                               citation=f"https://sede.example/{question}.pdf", passage=datum)
        answer = ayuda.respond(key, request, source_id=str(source.pk),
                               answers=dict(origin="Sede", validity="2030", information=datum))
        ayuda.verify(key, request, actor_id="Iris", response_sequence=answer.sequence,
                     accepted=True, reason="Coincide con la fuente de la sede", consumers=uses)

    waiting = {q: ["P17"] for q in consumers} | {"P101": ["P200"]}
    advance([(2, q) for q in left + right if q not in waiting], waiting)
    # Confirmar un resultado no concede permisos de uso a sus consumidores.
    confirm("P17")
    advance([], waiting)
    authorize("P17", "H17", consumers, "10 unidades por hora")
    advance([(1, "P31"), (2, "P100"), (2, "P200")], {"P101": ["P200"]})
    confirm("P200")
    advance([], {"P101": ["P200"]})
    authorize("P200", "H200", ["P101"], "Dos horas por turno")
    advance([(2, "P101")], {})
    check.assertEqual(grafo.snapshot(key, until=before.cut), before)
    check.assertEqual(ayuda.availability(key, graph=before)["P101"]["missing"], ["P200"])


def check_inactivity(admin):
    """El mismo barrido debe respetar la pausa y revisar solo la ronda abierta."""
    from pruebas.panel_case import pause
    from servidor.administracion.estado import project_state
    from servidor.administracion.proyectos import activate, activate_trial, open_trial_debate
    from servidor.investigacion import rondas
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.estructura import simulate_split
    from servidor.investigacion.grafo import snapshot
    from servidor.investigacion.navegacion import projection

    paused, _ = activate_trial(user=admin, attempt=uuid4(), question="¿Qué sala se reserva el lunes?")
    open_trial_debate(paused.pk, user=admin)
    pause(paused, admin, "pause")
    stopped = list(timeline(paused.pk).values())
    finished = activate(user=admin, question="¿Qué sala se reservó el martes?")
    with editing(finished.pk) as locked:
        end = append(locked, locked.root_id, kind="project.finish", actor_id="sistema",
                     reason="Final del ensayo", data={})

    project, (_, selected) = activate_trial(user=admin, attempt=uuid4(), question="¿Qué sala tiene más turnos?")
    key, root = project.pk, project.root_id
    open_trial_debate(key, user=admin)
    rondas.simulate_discussion(key, root, version=project.root.version)
    split = simulate_split(key, root, version=project.root.version, selected=selected)
    branch, sibling = split.data["children"]
    with editing(key) as locked:
        append(locked, sibling["event_id"], kind="trial.result", actor_id="equipo",
               reason="Respuesta de ensayo ya confirmada", data={"state": "confirmed"})
    args = key, branch["event_id"]
    rondas.simulate_proposals(*args, version=branch["version"])
    records = timeline(key)
    start = records.get(event_id=branch["event_id"], kind="round.start")
    check.assertEqual(start.data["review_hours"], 24)

    # Separar depósito, apertura y actividad posterior también en el reloj de SQLite.
    now = records.last().occurred_at + timedelta(hours=1)
    connection.connection.create_function("strftime", -1,
                                          lambda fmt, when: now.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3])
    try:
        opening = rondas.simulate_reveal(*args, version=branch["version"])
        due = opening.occurred_at + timedelta(hours=start.data["review_hours"])
        now = due - timedelta(hours=1)
        rondas.simulate_discussion(*args, version=branch["version"])
        before = snapshot(key)
        original = rondas.public_round(*args, with_milestones=True)
        check.assertIsNone(original["diagnosis"])
        tick = timedelta(microseconds=1)
        now = due - tick
        rondas.review_due_rounds(now=now)
        check.assertEqual(records.last().sequence, before.cut)
        now = due
        rondas.review_due_rounds(now=now)
    finally:
        connection.close()

    review = records.get(kind="round.review")
    check.assertEqual((review.event_id, review.sequence, review.occurred_at),
                      (branch["event_id"], before.cut + 1, due))
    check.assertEqual(review.data, dict(
        proposal_count=2, reference=opening.sequence, review_due_at=due.isoformat(),
        cause="debate_sin_avance",
        last_event=dict(sequence=opening.sequence, kind="round.reveal",
                        occurred_at=opening.occurred_at.isoformat()),
        reason="Hay varias propuestas. Falta determinar qué impide avanzar.",
        next_action="Revisar las perspectivas disponibles, las pruebas pendientes y los desacuerdos.",
    ))
    check.assertEqual(snapshot(key, at=due - tick), before)
    check.assertEqual(rondas.public_round(*args, until=before.cut, with_milestones=True), original)
    # Repetir la misma comprobación sin conservar la conexión del intento anterior.
    for _ in range(2):
        connection.close()
        rondas.review_due_rounds(now=due)
        check.assertEqual(records.get(kind="round.review"), review)
    check.assertEqual(rondas.review_progress(*args, now=due + tick), review)
    check.assertEqual(rondas.public_round(*args, with_milestones=True), dict(original, diagnosis=review.data))
    after = snapshot(key)
    check.assertEqual(after, replace(before, cut=review.sequence))
    check.assertEqual(snapshot(key, at=due), after)
    nodes, _ = projection(after)
    check.assertEqual(nodes[branch["question_id"]]["state"], "debating")
    check.assertEqual(list(timeline(paused.pk).values()), stopped)
    check.assertEqual(project_state(paused.pk), "paused")
    check.assertEqual(timeline(finished.pk).last(), end)


def exercise():
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.estructura import decide
    from servidor.investigacion.grafo import depend, merge, move, snapshot
    from servidor.investigacion.rondas import discuss, public_round, review_progress
    from servidor.telemetria.models import QuestionEvent

    _, admin = administrator()
    check_inactivity(admin)
    project = activate(user=admin, question="¿Cuánto cuesta la sala?")
    key = project.pk
    other = activate(user=admin, question="Otro proyecto")
    split = split_example(project)
    before = snapshot(key, until=split.sequence - 1)
    check.assertEqual(list(before.nodes), ["P1"])
    check.assertEqual(before.children["P1"], [])
    after = snapshot(key, until=split.sequence)
    check.assertEqual(after.children["P1"], ["P17", "P23", "P30", "P31"])
    check.assertEqual(after.nodes["P1"]["decision"], "split")
    check.assertFalse(snapshot(key, until=0).nodes)
    check.assertFalse(snapshot(key, at=project.activated_at - timedelta(days=1)).nodes)
    with check.assertRaises(ValueError):
        snapshot(key, at=split.occurred_at.replace(tzinfo=None))
    with check.assertRaises(ValueError):
        snapshot(key, until=split.sequence, at=split.occurred_at)
    check.assertEqual(snapshot(key, at=split.occurred_at).nodes, after.nodes)

    link = shared(project)
    original = snapshot(key)
    check.assertEqual(original.requirements["P23"], ["P17"])
    check.assertEqual(original.requirements["P31"], ["P17", "P30"])
    check.assertEqual(original.children["P23"], [])
    check.assertEqual(QuestionEvent.objects.filter(project_id=key, question_id="P17").count(), 1)
    check.assertEqual(original.changes[-1].data["source_event"], original.nodes["P31"]["event_id"])
    check.assertEqual(original.changes[-1].data["target_event"], original.nodes["P30"]["event_id"])
    actor = dict(actor_id="equipo", reason="Revisar la relación")
    records = timeline(key)
    for consumer, target in (("P17", "P17"), ("P17", "P23"), ("P17", "P1"),
                             ("P23", "P17"), ("P30", "P99")):
        with check.assertRaises(ValueError):
            depend(key, consumer=consumer, prerequisite=target, **actor)
    with check.assertRaises(ValueError):
        depend(other.pk, consumer="P1", prerequisite="P17", **actor)
    with check.assertRaises(ValueError):
        move(key, question="P31", from_parent="P1", to_parent="P17", **actor)
    with check.assertRaises(ValueError):
        merge(key, duplicate="P31", target="P17", **actor)
    check.assertEqual(records.last().sequence, link.sequence)
    check.assertEqual(snapshot(key), original)

    moved = move(key, question="P30", from_parent="P1", to_parent="P23", **actor)
    moved_view = snapshot(key)
    check.assertEqual(moved_view.nodes["P30"], original.nodes["P30"])
    check.assertEqual(moved_view.children["P23"], ["P30"])
    with check.assertRaises(ValueError):
        depend(key, consumer="P30", prerequisite="P23", **actor)
    check.assertEqual(snapshot(key, until=moved.sequence - 1), original)
    p23 = original.nodes["P23"]["event_id"]
    choices, _, _ = debate(project, p23, "Calcular el coste anual")
    atomic = dict(bounded=True, independent_check=True, little_gain=True)
    with check.assertRaises(ValueError):
        decide(key, p23, **choices, assessment=atomic)
    p17 = original.nodes["P17"]["event_id"]
    selection, _, _ = debate(project, p17, "Recuperar la tarifa")
    decide(key, p17, **selection, assessment=atomic)
    with check.assertRaises(ValueError):
        move(key, question="P30", from_parent="P23", to_parent="P17", **actor)
    move(key, question="P30", from_parent="P23", to_parent="P1", **actor)
    # Segundo proyecto ficticio con preguntas realmente duplicadas.
    options, _, _ = debate(other, other.root_id, "Identificar tarifas")
    parts = [child("P17", "¿Tarifa por hora?", "Identificar el precio"),
             child("P40", "¿Cuánto vale una hora?", "Obtener la tarifa"),
             child("P42", "¿Qué incluye?", "Documentar condiciones")]
    decide(other.pk, other.root_id, **options, children=parts)
    depend(other.pk, consumer="P42", prerequisite="P40", **actor)
    before_merge = snapshot(other.pk)
    duplicate_event = before_merge.nodes["P40"]["event_id"]
    options, _, _ = debate(other, duplicate_event, "Precisar la tarifa")
    old_debate = public_round(other.pk, duplicate_event)
    change = merge(other.pk, duplicate="P40", target="P17", actor_id="equipo",
                   reason="Misma unidad, misma sede y mismo periodo")
    connection.close()
    current = snapshot(other.pk)
    check.assertEqual(current.resolve("P40"), "P17")
    check.assertEqual(current.requirements["P42"], ["P17"])
    check.assertEqual(current.children["P1"], ["P17", "P42"])
    check.assertEqual(current.archived["P40"]["event_id"], duplicate_event)
    check.assertEqual(before_merge.invalidated, {})
    replaced = current.invalidated["P42", "P17"]
    check.assertEqual((replaced.previous_event, replaced.since), (duplicate_event, change.sequence))
    check.assertEqual(snapshot(key).invalidated, {})
    check.assertEqual(public_round(other.pk, duplicate_event), old_debate)
    with check.assertRaises(ValueError):
        discuss(other.pk, duplicate_event, actor_id="Vega", target=options["selected"],
                action="ampliar", comment="Revisar tarifa", evidence="Boletín")
    check.assertIsNone(review_progress(other.pk, duplicate_event,
                                       now=change.occurred_at + timedelta(days=2)))
    check.assertEqual(snapshot(other.pk, until=change.sequence - 1).nodes, before_merge.nodes)
    check.assertEqual(snapshot(other.pk, until=change.sequence - 1).requirements["P42"], ["P40"])
    with check.assertRaises(ValueError):
        decide(other.pk, duplicate_event, **options, assessment={
            "bounded": True, "independent_check": True, "little_gain": True})
    check.assertEqual(snapshot(key).requirements, original.requirements)
    with check.assertRaisesRegex(ValueError, "ciclo"):
        merge(other.pk, duplicate="P42", target="P17", **actor)
    check.assertEqual(snapshot(other.pk), current)
    check_invalidated_inputs(activate(user=admin, question="¿Qué horarios se pueden comparar?"), admin)
    check_atomic_dependency(activate(user=admin, question="¿Qué cálculos usan la tarifa horaria?"), admin)
    check_tree(activate(user=admin, question="¿Qué periodos se comparten?"))
    check_simulation_batches(activate(user=admin, question="¿Qué tarifas debemos comparar?"))
    check_wide_shared_batches(activate(user=admin, question="¿Qué ramas comparten datos confirmados?"))
    check_levels(activate(user=admin, question="¿Cuánto cuesta cada periodo?"))
    check_leaf_cuts(activate(user=admin, question="¿Qué hojas quedan tras fusionar y reabrir?"), admin)
    print("P17 compartida · sin ciclos · corte anterior recuperado · 100 preguntas por niveles")


if __name__ == "__main__":
    if sys.argv[2:3] == ["--avisos"]:
        reconnect(Path(sys.argv[1]), read_only=True)
        print(json.dumps(read_merged_notices(sys.argv[3], sys.stdin.read())))
    else:
        setup(Path(sys.argv[1]))
        exercise()
