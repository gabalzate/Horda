"""T050. Inicio, fusión, ejecución simultánea y aclaraciones del kit en el ensayo."""

from copy import copy
from dataclasses import asdict, replace
from unittest.mock import patch
from uuid import uuid4

from pruebas.portal_case import check
from pruebas.recorrido_case import Journey


def check_trial_start(directory):
    """Inicio de §17.2 en una base nueva, sin las salas ni el catálogo de tarifas."""
    from django.core.exceptions import PermissionDenied
    from django.db import connection, transaction
    from pruebas.portal_case import activation_counts
    from pruebas.round_case import sample_admin
    from servidor.administracion import proyectos
    from servidor.administracion.configuracion import effective_settings
    from servidor.administracion.estado import apply_change, preview
    from servidor.agentes.contrato import VERSIONS
    from servidor.agentes.models import FounderEvent, UsageReport
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion import rondas
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot
    from servidor.investigacion.models import Task

    admin = sample_admin()
    request = dict(user=admin, attempt=uuid4(), question="¿Qué recorrido conviene estudiar?",
                   context="Sendero del lago", topic="+", topic_title="Senderos", topic_title_en="Trails")
    other = dict(request, attempt=uuid4(), context="Sendero del valle")
    empty = activation_counts()
    for invalid in (None, str(request["attempt"])):
        with check.assertRaises(ValueError):
            proyectos.activate_trial(**dict(request, attempt=invalid))
    disabled = effective_settings()
    disabled["trial"]["simulated_agents"] = False
    with patch.object(proyectos, "effective_settings", return_value=disabled), check.assertRaises(PermissionDenied):
        proyectos.activate_trial(**request)
    check.assertEqual(activation_counts(), empty)

    # Cortar después de persistir tanto la ronda como el tema. No importa
    # cuál se escriba primero dentro de la transacción de activación.
    def after_activation(project_id, **kwargs):
        check.assertEqual(timeline(project_id).get().kind, "round.start")
        check.assertEqual(proyectos.ProjectTopic.objects.get(project_id=project_id).topic_id, "senderos")
        raise RuntimeError("Corte antes de los depósitos")

    with (patch.object(proyectos, "start_trial_round", after_activation),
          check.assertRaisesRegex(RuntimeError, "antes de los depósitos")):
        proyectos.activate_trial(**request)
    connection.close()
    check.assertEqual(activation_counts(), empty)

    # Aislar el identificador del formulario manteniendo idénticos los
    # demás campos. Deshacer el ensayo para probar luego los dos contextos.
    with transaction.atomic():
        twin = dict(request, attempt=uuid4())
        a, b = (proyectos.activate_trial(**data) for data in (request, twin))
        check.assertNotEqual(a[0].pk, b[0].pk)
        check.assertNotEqual(a[0].root_id, b[0].root_id)
        for data, result in ((request, a), (twin, b)):
            history = timeline(result[0].pk)
            saved = list(history.values())
            check.assertEqual([r["kind"] for r in saved], ["round.start", "round.initial", "round.initial"])
            check.assertEqual(proyectos.activate_trial(**data), result)
            check.assertEqual(list(history.values()), saved)
        transaction.set_rollback(True)
    check.assertEqual(activation_counts(), empty)

    propose = rondas.propose

    def interrupt(*args, **kwargs):
        original = propose(*args, **kwargs)
        if timeline(args[0], event_id=args[1]).filter(kind="round.initial").count() == 2:
            raise RuntimeError("Corte tras el segundo depósito")
        return original

    with patch.object(rondas, "propose", interrupt), check.assertRaisesRegex(RuntimeError, "segundo depósito"):
        proyectos.activate_trial(**request)
    connection.close()
    check.assertEqual(activation_counts(), empty)

    # La versión de plantilla puede ser distinta de la versión de la pregunta.
    settings = effective_settings()
    settings["template"]["version"] = 7
    with (patch.object(proyectos, "effective_settings", return_value=settings),
          patch.object(proyectos, "simulate_proposals", wraps=rondas.simulate_proposals) as simulate):
        left, first = proyectos.activate_trial(**request)
        simulate.assert_called_once_with(left.pk, left.root_id, version=left.root.version)
        left.root.refresh_from_db()
        check.assertEqual((left.root.version, left.root.rule_version), (1, 7))
        right = proyectos.activate(**other)
        check.assertEqual(simulate.call_count, 1)
    check.assertEqual(left.root.text, right.root.text)
    check.assertNotEqual(left.pk, right.pk)
    check.assertNotEqual(left.root_id, right.root_id)
    check.assertEqual(timeline(right.pk).get().kind, "round.start")
    before = list(timeline(left.pk))
    connection.close()
    check.assertEqual(proyectos.activate_trial(**request), (left, first))
    with check.assertRaises(proyectos.ActivationError):
        proyectos.activate_trial(**dict(request, context=right.context))
    check.assertEqual(list(timeline(left.pk)), before)

    def change(action):
        plan = preview(right.pk, user=admin, action=action)
        apply_change(right.pk, user=admin, action=action, reason="Control del recorrido",
                     expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])

    change("pause")
    with check.assertRaises(PermissionDenied):
        proyectos.activate_trial(**other)
    check.assertFalse(timeline(right.pk).filter(kind="round.initial").exists())
    change("resume")
    resumed, second = proyectos.activate_trial(**other)
    check.assertEqual(resumed, right)
    check.assertNotEqual(second, first)
    connection.close()
    for own, other_project, numbers in ((left, right, first), (right, left, second)):
        root = own.root
        history = timeline(own.pk)
        start = history.get(kind="round.start")
        check.assertEqual((start.event_id, start.data["background"]), (root.pk, own.context))
        originals = list(history.filter(kind="round.initial"))
        check.assertEqual([row.actor_id for row in originals], ["Atlas (simulado)", "Nara (simulada)"])
        check.assertEqual(numbers, tuple(row.sequence for row in originals))
        for row in originals:
            check.assertEqual((row.event_id, row.event.version), (root.pk, root.version))
            check.assertIn(own.context, " ".join(row.data["sources"]))
            check.assertNotIn(other_project.context, str(row.data))
        check.assertEqual(proyectos.start_trial_round(own.pk, user=admin), numbers)
        check.assertEqual(list(history.filter(kind="round.initial")), originals)
        public = rondas.public_round(own.pk, root.pk)
        check.assertEqual((public["count"], public["proposals"]), (2, []))
        graph = snapshot(own.pk)
        check.assertEqual(list(graph.nodes), [root.question_id])
        check.assertIsNone(graph.nodes[graph.root]["decision"])
        host = ConnectedTrial(own.pk, root.pk)
        result = host.dispatch("explore", dict(VERSIONS, input={"scope": "public"}))
        check.assertEqual(result, dict(result=dict(project_id=own.pk, question_id=root.question_id,
                                                   source_ids=[], open_task_ids=[])))
        check.assertFalse(history.filter(kind__startswith="market.").exists())
    for model in (FounderEvent, UsageReport, Task):
        check.assertFalse(model.objects.exists())

    # La apertura de una ronda es otro paso y no cambia la reserva de la homónima.
    opened = proyectos.open_trial_debate(left.pk, user=admin)
    check.assertEqual(opened.data["sequences"], list(first))
    visible = rondas.public_round(left.pk, left.root_id)
    check.assertEqual(visible["count"], 2)
    check.assertEqual([item["sequence"] for item in visible["proposals"]], list(first))
    check.assertEqual(proyectos.activate_trial(**request), (left, first))
    check.assertEqual(rondas.public_round(left.pk, left.root_id), visible)
    check.assertEqual(list(timeline(left.pk)), [*before, opened])
    check.assertEqual(rondas.public_round(right.pk, right.root_id)["proposals"], [])
    from servidor.agentes import mercado
    saved = [list(timeline(own.pk).values()) for own in (left, right)]
    check.assertEqual(mercado.planning_pass(limit=8), (0, None))
    for invalid in (0, True, None):
        with check.assertRaises(ValueError):
            mercado.planning_pass(limit=invalid)
    check.assertEqual([list(timeline(own.pk).values()) for own in (left, right)], saved)
    print("2 proyectos homónimos · 2 rondas · 4 originales · 1 apertura explícita · 0 tareas")
    from pruebas.hojas_case import check_market
    check_market(directory, admin, left, right, first[0])
    for model in (FounderEvent, UsageReport, Task):
        check.assertFalse(model.objects.exists())


def check_trial_leaf(admin, view):
    """Seguir la elección del cliente desde los originales hasta la convocatoria del mismo árbol."""
    from django.db import transaction
    from pruebas import recorrido_local as local
    from servidor.administracion.models import Project
    from servidor.agentes import mercado
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion import grafo, rondas
    from servidor.investigacion.acciones import timeline

    key = view["project_id"]
    project = Project.objects.select_related("root").get(pk=key)
    root = project.root
    check.assertEqual((root.project_id, root.question_id, root.pk), (key, "P1", view["root"]["event_id"]))
    rows = timeline(key)
    history = rows.filter(event_id=root.pk)
    start = history.get(kind="round.start")
    opening = history.get(kind="round.reveal")
    method, resources = history.filter(kind="round.initial")
    check.assertLess(start.sequence, method.sequence)
    check.assertNotEqual(method.actor_id, resources.actor_id)
    hidden = rondas.public_round(key, root.pk, until=opening.sequence - 1)
    check.assertEqual((hidden["count"], hidden["proposals"]), (2, []))
    debate = rondas.public_round(key, root.pk, until=opening.sequence)
    check.assertEqual([p["sequence"] for p in debate["proposals"]], [method.sequence, resources.sequence])
    split = history.get(kind="tree.decision", data__decision="split")
    objection = history.get(kind="round.comment", data__target=resources.sequence, data__action="refutar")
    # El debate ya continuó, pero el par original se puede leer en el corte de apertura.
    node = grafo.snapshot(key, until=opening.sequence).nodes["P1"]
    pair, comments = rondas.trial_originals(node, start, until=opening.sequence)
    check.assertEqual(pair, debate["proposals"])
    check.assertEqual(comments, [])
    check.assertEqual(debate["comments"], comments)
    latest, comments = rondas.trial_originals(node, start)
    check.assertEqual(latest, pair)
    check.assertEqual(comments, rondas.public_round(key, root.pk)["comments"])
    check.assertIn(objection.sequence, [row["sequence"] for row in comments])
    check.assertIn(objection.sequence, split.data["discussion"])
    check.assertIn(objection.reason, split.data["dissent"])
    check.assertEqual((split.data["selected"], split.data["alternatives"]), (resources.sequence, [method.sequence]))
    check.assertEqual([dict(text=c["text"], contribution=c["contribution"]) for c in split.data["children"]],
                      resources.data["branches"])
    check.assertEqual(list(grafo.snapshot(key, until=split.sequence - 1).nodes), [root.question_id])
    graph = grafo.snapshot(key, until=split.sequence)
    check.assertEqual(graph.children[graph.root], [child["question_id"] for child in split.data["children"]])

    # Elegir la rama de recursos aunque no encabece la lista.
    _, child = split.data["children"]
    code, event = child["question_id"], child["event_id"]
    leaf, = [item for item in view["leaves"] if item["question_id"] == code]
    decision = rows.get(kind="tree.decision", event_id=event, data__decision="atomic")
    task = rows.select_related("event").get(kind="market.publish", data__task_id=leaf["task_id"])
    check.assertEqual((task.project_id, task.event.project_id, task.event_id, task.event.question_id,
                       task.event.version), (key, key, event, code, child["version"]))
    check.assertLess(split.sequence, decision.sequence)
    check.assertLessEqual(decision.sequence, task.data["leaf_cut"])
    check.assertLess(task.data["leaf_cut"], task.sequence)
    check.assertLessEqual(task.sequence, task.data["visible_from"])
    check.assertLessEqual(task.data["visible_from"], view["cut"])
    session = mercado.Session("visitante", "lectura", frozenset({leaf["skill"]}), 60, 5000)
    before = list(rows.values())
    chosen = local.select_leaf(view, code)
    recovery = local._recovery_leaf(project, code)
    pick = mercado.select_split_leaf(key, split.pk, session=session, task_id=leaf["task_id"])
    check.assertEqual((pick["project_id"], pick["cut"], pick["split"], pick["reservation_id"]),
                      (key, view["cut"], split.sequence, None))
    check.assertEqual((chosen["project_id"], chosen["event_id"], chosen["question_id"]), (key, event, code))
    for field in ("event_id", "question_id", "task_id", "task_version", "target_version", "leaf_cut"):
        check.assertEqual(chosen[field], task.data[field], field)
        check.assertEqual(pick[field], chosen[field], field)
        check.assertEqual(recovery[field], chosen[field], field)

    # Control descartable con las mismas secuencias, códigos, versiones y textos.
    with transaction.atomic():
        other = local.start_tree(admin=admin, attempt=uuid4())
        twin = local.available(other, "es")
        foreign, = [item for item in twin["leaves"] if item["question_id"] == code]
        check.assertEqual((twin["cut"], foreign["text"]), (view["cut"], leaf["text"]))
        for a, b in ((key, other.pk), (root.pk, other.root_id), (event, foreign["event_id"]),
                     (leaf["task_id"], foreign["task_id"])):
            check.assertNotEqual(a, b)
        with check.assertRaises(ValueError):
            mercado.select_split_leaf(other.pk, split.pk, session=session, task_id=foreign["task_id"])
        with check.assertRaises(Rejected):
            mercado.select_split_leaf(key, split.pk, session=session, task_id=foreign["task_id"])
        with check.assertRaisesRegex(ValueError, "Hoja ajena"):
            local.select_leaf(dict(view, project_id=other.pk), code)
        for change in (dict(leaves=[]), dict(root=twin["root"]), dict(root=dict(view["root"], version=True)),
                       dict(root=dict(view["root"], question_id=code)),
                       dict(leaves=[dict(leaf, event_id=foreign["event_id"])]),
                       dict(leaves=[dict(leaf, task_id=foreign["task_id"])]),
                       dict(leaves=[dict(leaf, version=leaf["version"] + 1)]),
                       dict(public_cut=opening.sequence), dict(public_cut=split.sequence),
                       dict(public_cut=task.sequence), dict(cut=task.data["visible_from"] - 1)):
            with check.assertRaises(Rejected, msg=change.keys()):
                local.select_leaf(view | change, code)
        check.assertEqual(local.select_leaf(twin, code)["task_id"], foreign["task_id"])
        check.assertEqual(local._recovery_leaf(other, code)["task_id"], foreign["task_id"])
        # La recuperación debe funcionar sin oferta, pero nunca combinar identidades.
        mixed = copy(project)
        mixed.root = other.root
        with check.assertRaises(Rejected):
            local._recovery_leaf(mixed, code)
        from kit.cliente import LeafOffer
        offer = LeafOffer.from_row(key, recovery)
        for change in (dict(task_id=foreign["task_id"]), dict(event_id=foreign["event_id"]),
                       dict(task_version="t0"), dict(leaf_cut=split.sequence), dict(project_id=other.pk)):
            with check.assertRaises(Rejected):
                local._check_leaf_reference(view, replace(offer, **change), child["version"])
        check.assertEqual(list(rows.values()), before)
        transaction.set_rollback(True)
    check.assertEqual(list(rows.values()), before)
    print("P1 · 2 propuestas · 1 división · 1 hoja elegida · cruces rechazados · 0 reservas")


def check_leaf_catalog(directory):
    """Una convocatoria por hoja. La fusión cambia los usos, no resuelve el requisito."""
    from django.db import connection
    from kit import cliente, ensayo
    from pruebas import recorrido_local as local
    from pruebas.recorrido_local_case import fingerprint, run
    from pruebas.reinicio_arbol_case import check_decision, prepare_tree
    from pruebas.round_case import sample_admin
    from servidor.agentes import mercado
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion import ayuda, grafo
    from servidor.investigacion.acciones import timeline

    project, _ = prepare_tree()
    key = project.pk
    rows = timeline(key)
    # P4 sale de reconsideración. Las tres hojas tienen convocatoria antes del bloqueo.
    event = grafo.snapshot(key).nodes["P4"]["event_id"]
    check_decision(project, event)
    tasks = mercado.publish_trial_tasks(key, user=sample_admin(), cut=rows.last().sequence,
                                        work={event: mercado.LeafWork("observación", 10, 1700)},
                                        reuse_published=True)
    with connection.cursor() as cursor:
        cursor.execute(f"PRAGMA application_id = {local.APPLICATION_ID}")
    database = directory / "history.db"
    database.chmod(0o600)
    initial = local.available(project, "es")
    check.assertCountEqual([leaf["question_id"] for leaf in initial["leaves"]], ["P2", "P4", "P5"])
    actor = "Equipo de ensayo"
    link = grafo.depend(key, consumer="P5", prerequisite="P4", actor_id=actor,
                        reason="Contar equipos solo tras contrastar los turnos de uso.")
    before = local.available(project, "es")
    check.assertEqual(before["cut"], link.sequence)
    check.assertEqual(local.select_leaf(before, "P4")["event_id"], event)
    merge = grafo.merge(key, duplicate="P4", target="P2", actor_id=actor,
                        reason="Las dos ramas verifican el mismo registro de turnos.")
    check.assertEqual(merge.sequence, link.sequence + 1)
    connection.close()
    after = local.available(project, "es")
    check.assertEqual(after["cut"], merge.sequence)
    contrast = grafo.contrast_leaves(key, link.sequence, merge.sequence)
    check.assertEqual(contrast["merged"], {"P4": "P2"})
    check.assertEqual(contrast["only_historical"], ["P4"])
    check.assertEqual([code for code, _, _ in contrast["current"].leaves], ["P2", "P5"])
    saved = list(rows.values())
    resources, trust = ensayo.publish(directory, ensayo.artifacts())
    client = cliente.TrialClient(cliente.MANUAL, resources=resources, trust=trust)
    menus = []
    stamp = fingerprint(database)
    for view, expected, required in ((before, ["P2", "P4"], "P4"), (after, ["P2"], "P2")):
        cut = view["cut"]
        graph = grafo.snapshot(key, until=cut)
        check.assertEqual(graph.requirements["P5"], [required])
        parents = [parent for parent, children in graph.children.items() if "P2" in children]
        check.assertCountEqual(parents, ["P1"] if cut == link.sequence else ["P1", "P3"])
        check.assertEqual(ayuda.availability(key, graph=graph)["P5"]["missing"], [required])
        check.assertCountEqual(mercado.trial_leaves(key, until=cut, graph=graph), expected)
        check.assertEqual(local.available(project, "es", until=cut), view)
        check.assertEqual(view["public_cut"], cut)
        check.assertEqual(run(directory, "--corte", str(cut), "--json"), dict(view, selected=None))
        _, menu = cliente.discover_leaves(client, key, lambda pid: local.offers(pid, until=cut))
        check.assertEqual(menu.leaves, cliente.LeafList(key, view).leaves)
        check.assertCountEqual([leaf.question_id for leaf in menu.leaves], expected)
        for leaf in menu.leaves:
            row = tasks[leaf.question_id]
            check.assertEqual((leaf.event_id, leaf.task_id, leaf.leaf_cut),
                              (row.event_id, row.data["task_id"], row.data["leaf_cut"]))
        menus.append(menu)
    old, current = menus
    shared, = current.leaves
    check.assertEqual(old.choose("P2", refresh=lambda: after), shared)
    check.assertIsNone(old.choose("P4", refresh=lambda: after))
    check.assertEqual(local.select_leaf(after, "P2")["task_id"], shared.task_id)
    check.assertEqual(local._recovery_leaf(project, "P2"), asdict(shared))
    with check.assertRaises(Rejected) as archived:
        local._recovery_leaf(project, "P4")
    check.assertEqual(archived.exception.error["code"], "task_version_changed")
    with check.assertRaises(Rejected):
        local.select_leaf(dict(after, public_cut=before["public_cut"]), "P2")
    for view, code in ((initial, "P5"), (before, "P4")):
        with check.assertRaises(Rejected) as stale:
            local.select_leaf(view, code)
        check.assertEqual(stale.exception.error["code"], "task_no_longer_open")
        check.assertEqual(mercado.open_task_ids(key, tasks[code].event_id, now=0), [])
    for cut in (0, -1, True, merge.sequence + 1):
        with check.assertRaises(ValueError):
            local.available(project, "es", until=cut)
    with check.assertRaises(ValueError):
        local.offers(key, until=merge.sequence + 1)
    run(directory, "--corte", str(merge.sequence + 1), status=1)
    run(directory, "--corte", str(link.sequence), "--hoja", "P4", status=2)
    check.assertEqual(list(rows.values()), saved)
    check.assertFalse(rows.filter(kind__in=("market.reserve", "channel.join", "usage.declared")).exists())
    check.assertEqual(fingerprint(database), stamp)
    print(f"Cortes {link.sequence} y {merge.sequence} · P2 compartida una vez · P4 retirada · P5 en espera")
    print("P5 -> P4   |   P5 -> P2   |   0 reservas")


def check_leaf_merge():
    """T012–T014, T027 y T050. Dos ramas del sendero piden la misma observación."""
    from django.db import connection
    from pruebas.hojas_case import prepare_tree
    from pruebas.round_case import sample_admin
    from servidor.administracion.proyectos import activate_trial, open_trial_debate
    from servidor.agentes import mercado
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.participacion import leaf_offers
    from servidor.investigacion import grafo, rondas
    from servidor.investigacion.acciones import timeline

    check_equivalent_branches()
    check_split_withdrawal()
    admin = sample_admin()
    project, (selected, _) = activate_trial(
        user=admin, attempt=uuid4(), question="¿Qué recorrido medir?", context="Sendero del lago, tramo A, de 8 a 9")
    key = project.pk
    open_trial_debate(key, user=admin)
    atomic, first, second, _ = prepare_tree(project, selected)
    target, duplicate = first["question_id"], second["question_id"]
    events = {node["question_id"]: node["event_id"] for node in (first, second)}
    work = {event: mercado.LeafWork("observación", 10, 1200) for event in events.values()}
    tasks = mercado.publish_trial_tasks(key, user=admin, cut=atomic.sequence, work=work)
    session = mercado.Session("Sol", "ensayo", frozenset({"observación"}), 30, 3000)

    def offers(until=None):
        return leaf_offers(key, session=session, until=until, now=0)["leaves"]

    before = grafo.snapshot(key)
    original = offers()
    root_split, nested = timeline(key).filter(kind="tree.decision", data__decision="split")
    check.assertEqual(root_split.event_id, project.root_id)
    root_task = tasks[target].data["task_id"]
    nested_task = tasks[duplicate].data["task_id"]

    def select(split, *, session=session, **options):
        return mercado.select_split_leaf(key, split.pk, now=0, session=session, **options)

    delegated = replace(session, delegated=True)
    pick = select(root_split, session=delegated)
    check.assertEqual((pick["project_id"], pick["cut"], pick["split"], pick["event_id"], pick["task_id"]),
                      (key, before.cut, root_split.sequence, events[target], root_task))
    check.assertEqual(select(root_split, task_id=root_task), pick)
    with check.assertRaises(Rejected) as denied:
        select(root_split)
    check.assertEqual(denied.exception.error["code"], "permission_denied")
    for options in (dict(task_id=nested_task), dict(task_id=root_task, until=atomic.sequence)):
        with check.assertRaises(Rejected) as unavailable:
            select(root_split, **options)
        check.assertEqual(unavailable.exception.error["code"], "task_no_longer_open")
    for decision, cut in ((root_split, root_split.sequence - 1), (atomic, before.cut)):
        with check.assertRaises(ValueError):
            select(decision, until=cut, session=delegated)
    again = select(root_split, task_id=root_task, known_task_version="t0")
    check.assertTrue(again["recheck_required"])
    check.assertEqual((again["cut"], again["reservation_id"]), (before.cut, None))
    old_pick = select(nested, task_id=nested_task)
    check.assertEqual(old_pick["event_id"], events[duplicate])
    check.assertCountEqual([(offer["question_id"], offer["event_id"], offer["task_id"]) for offer in original],
                           [(q, event, tasks[q].data["task_id"]) for q, event in events.items()])
    debates = {event: rondas.public_round(key, event, with_milestones=True) for event in events.values()}
    chosen = mercado.select_task(key, session=session, task_id=tasks[duplicate].data["task_id"], now=0)
    reason = "Ambas ramas comprueban el mismo registro del tramo A de 8 a 9."
    change = grafo.merge(key, duplicate=duplicate, target=target, actor_id="Vega", reason=reason)
    connection.close()

    # Antes de la fusión, el lote ya era visible en el mercado. Su alta no creó un corte público.
    check.assertEqual(grafo.snapshot(key, until=before.cut), before)
    check.assertEqual(set(mercado.trial_leaves(key, until=before.cut)), {target, duplicate})
    check.assertEqual(offers(atomic.sequence), [])
    check.assertEqual(offers(before.cut), original)
    for event, debate in debates.items():
        check.assertEqual(rondas.public_round(key, event, with_milestones=True), debate)

    current = grafo.snapshot(key)
    check.assertEqual(current.resolve(duplicate), target)
    with check.assertRaises(Rejected):
        select(nested, session=delegated)
    check.assertEqual(select(nested, task_id=nested_task, until=before.cut), old_pick)
    check.assertEqual(current.archived[duplicate], before.nodes[duplicate])
    check.assertCountEqual([p for p, children in current.children.items() if target in children],
                           [p for p, children in before.children.items() if target in children or duplicate in children])
    check.assertEqual(set(mercado.trial_leaves(key, until=change.sequence)), {target})
    remaining = [offer for offer in original if offer["question_id"] == target]
    check.assertEqual(offers(change.sequence), remaining)
    check.assertEqual(offers(), remaining)
    check.assertEqual(mercado.open_task_ids(key, events[duplicate], now=0), [])
    check.assertEqual(mercado.open_task_ids(key, events[target], now=0), [tasks[target].data["task_id"]])
    with check.assertRaises(Rejected) as denied:
        mercado.reserve_task(key, session=session, task_id=chosen["task_id"], task_version=chosen["task_version"],
                             role=chosen["role"], slot_id=chosen["slot_ids"][0], now=0)
    check.assertEqual(denied.exception.error["code"], "task_no_longer_open")
    with check.assertRaisesRegex(ValueError, "corte"):
        mercado.publish_trial_tasks(key, user=admin, cut=atomic.sequence, work=work)
    repeated = mercado.publish_trial_tasks(key, user=admin, cut=change.sequence, work={}, reuse_published=True)
    check.assertEqual(repeated, {target: tasks[target]})

    # La fusión es una decisión distinta de las dos declaraciones de atomicidad.
    merged = timeline(key).get(sequence__gt=before.cut)
    check.assertEqual((merged.kind, merged.sequence, merged.event_id, merged.actor_id, merged.reason),
                      ("tree.merge", change.sequence, events[duplicate], "Vega", reason))
    check.assertEqual(merged.data, dict(source=duplicate, source_event=events[duplicate],
                                        target=target, target_event=events[target]))
    check_merge_history(key, atomic, merged)
    live, = mercado.recommendations(key, session=session, now=0)
    check.assertEqual((live["task_id"], live["slots"], live["slot_ids"]), (root_task, 1, ["slot_1"]))
    fields = dict(task_id=root_task, task_version=live["task_version"], role=live["role"], slot_id="slot_1")
    lease = mercado.reserve_task(key, session=session, now=0, **fields)
    rival = replace(session, agent_id="Luna", session_id="otro-turno")
    with check.assertRaises(Rejected) as denied:
        mercado.reserve_task(key, session=rival, now=0, **fields)
    check.assertEqual(denied.exception.error["code"], "slot_taken")
    check.assertEqual(mercado.reserve_task(key, session=session, now=0, **fields), lease)
    check.assertEqual(mercado.recommendations(key, session=rival, now=0), [])
    check.assertEqual(mercado.open_task_ids(key, events[target], now=0), [])
    check.assertEqual(timeline(key).filter(kind="market.reserve").count(), 1)
    # La reserva no modifica la fecha pública. Leer después del vencimiento
    # no debe convertir la plaza ocupada del corte anterior en una oferta.
    from pruebas import recorrido_local as local
    reserved = timeline(key).last().sequence
    with patch.object(mercado, "time", return_value=lease["expires_at"]):
        history = local.available(project, "es", until=reserved)
        check.assertEqual((history["public_cut"], history["leaves"], history["waiting"]),
                          (change.sequence, [], True))
        check.assertEqual(local.offers(key, until=reserved)["leaves"], history["leaves"])
        check.assertEqual(leaf_offers(key, session=session, until=reserved, now=lease["expires_at"])["leaves"],
                          remaining)
        actual, = local.available(project, "es")["leaves"]
        check.assertEqual(actual["task_id"], root_task)
    check.assertEqual(timeline(key).last().sequence, reserved)
    for event, debate in debates.items():
        check.assertEqual(rondas.public_round(key, event, with_milestones=True), debate)
    print("2 ofertas históricas · 1 vigente · fusión documentada · ES/EN · 1 plaza")


def check_split_withdrawal():
    """T012, T013 y T027. Retirar una subdivisión cuya hoja ya tiene una plaza reservada.

    El historial conserva la convocatoria, la reserva y el debate de la hoja retirada.
    Los cortes posteriores ya no la ofrecen, no la cuentan como ocupada ni permiten
    renovarla. Su titular aún puede liberarla.
    """
    from django.db import connection
    from pruebas.hojas_case import prepare_tree
    from pruebas.round_case import sample_admin
    from servidor.administracion.proyectos import activate_trial, open_trial_debate
    from servidor.agentes import mercado
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.participacion import leaf_offers
    from servidor.investigacion import grafo, rondas
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.estructura import open_leaves

    admin = sample_admin()
    project, (selected, _) = activate_trial(
        user=admin, attempt=uuid4(), question="¿Qué tramo conviene medir?",
        context="Sendero del bosque, tramo C, de 7 a 8")
    key = project.pk
    open_trial_debate(key, user=admin)
    atomic, first, second, _ = prepare_tree(project, selected)
    kept, retired = first["question_id"], second["question_id"]
    events = {kept: first["event_id"], retired: second["event_id"]}
    work = {event: mercado.LeafWork("observación", 10, 1200) for event in events.values()}
    tasks = mercado.publish_trial_tasks(key, user=admin, cut=atomic.sequence, work=work)
    kept_id, retired_id = (tasks[q].data["task_id"] for q in (kept, retired))
    rows = timeline(key)
    root, nested = rows.filter(kind="tree.decision", data__decision="split")
    check.assertEqual(root.event_id, project.root_id)
    check.assertIn(retired, [child["question_id"] for child in nested.data["children"]])
    opened = max(tasks[q].data["visible_from"] for q in (kept, retired))

    holder = mercado.Session("Sol", "ensayo", frozenset({"observación"}), 30, 3000)
    rival = replace(holder, agent_id="Luna", session_id="otro-turno")

    def offers(session, until=None):
        return {item["question_id"]: item["task_id"]
                for item in leaf_offers(key, session=session, until=until, now=0)["leaves"]}

    def rejected(code, call, *args, **kwargs):
        before = list(rows.values())
        with check.assertRaises(Rejected) as denied:
            call(*args, **kwargs)
        check.assertEqual(denied.exception.error["code"], code)
        check.assertEqual(list(rows.values()), before)

    # Reservar la hoja de la subdivisión anidada antes de retirarla.
    check.assertEqual(offers(rival), {kept: kept_id, retired: retired_id})
    pick = mercado.select_split_leaf(key, nested.pk, session=holder, task_id=retired_id, now=0)
    check.assertEqual(pick["event_id"], events[retired])
    fields = dict(task_id=retired_id, task_version=pick["task_version"], role=pick["role"],
                  slot_id=pick["slot_ids"][0])
    lease = mercado.reserve_task(key, session=holder, now=0, **fields)
    reserved = rows.last()
    check.assertEqual((reserved.kind, reserved.event_id, reserved.data["reservation_id"]),
                      ("market.reserve", events[retired], lease["reservation_id"]))
    check.assertLess(opened, reserved.sequence)
    occupied = ({"participants": 1, "founders": 0}, [(lease["reservation_id"], lease["expires_at"])])
    check.assertEqual(mercado.occupancy(key, until=reserved.sequence, now=0), occupied)
    check.assertEqual(offers(rival), {kept: kept_id})
    check.assertEqual(mercado.open_task_ids(key, events[retired], now=0), [])
    from servidor.administracion.observatorio import observe

    partial = observe(key, cut=opened - 1)
    for step in partial["steps"]:
        if step["question_id"] in events:
            check.assertEqual(step["offers"]["published"], 0)
            check.assertNotEqual(step["activity"]["last"]["kind"], "market.publish")
    plan = observe(key, cut=reserved.sequence)
    steps = {step["question_id"]: step for step in plan["steps"]}
    check.assertEqual((steps[kept]["action"], steps[kept]["offers"]["free"]), ("await_reservation", 1))
    check.assertEqual((steps[retired]["action"], steps[retired]["offers"]["occupied"]), ("await_result", 1))
    check.assertEqual(rows.last(), reserved)
    debates = {event: rondas.public_round(key, event, with_milestones=True) for event in events.values()}
    saved = list(rows.values())

    reason = "El tramo C ya se mide en la rama conservada."
    change = grafo.merge(key, duplicate=retired, target=kept, actor_id="Vega", reason=reason)
    connection.close()
    check.assertEqual(observe(key, cut=reserved.sequence), plan)
    check.assertNotIn(retired, [s["question_id"] for s in observe(key, cut=change.sequence)["steps"]])
    current = grafo.snapshot(key)
    check.assertEqual(current.cut, change.sequence)
    check.assertEqual(current.resolve(retired), kept)

    # Trabajo histórico: los cortes anteriores a la retirada no cambian.
    check.assertEqual(list(rows.filter(sequence__lt=change.sequence).values()), saved)
    check.assertEqual(set(open_leaves(grafo.snapshot(key, until=reserved.sequence))), {kept, retired})
    check.assertEqual(set(mercado.trial_leaves(key, until=reserved.sequence)), {kept, retired})
    check.assertEqual(mercado.occupancy(key, until=reserved.sequence, now=0), occupied)
    check.assertEqual(offers(rival, until=opened), {kept: kept_id, retired: retired_id})
    check.assertEqual(offers(rival, until=reserved.sequence), {kept: kept_id})
    historical = mercado.select_split_leaf(key, nested.pk, session=rival, task_id=retired_id,
                                           until=opened, now=0)
    check.assertEqual((historical["event_id"], historical["cut"]), (events[retired], opened))
    for event, debate in debates.items():
        check.assertEqual(rondas.public_round(key, event, with_milestones=True), debate)

    # Ofertas vigentes: solo la hoja conservada, y la plaza retirada no acredita ocupación.
    check.assertEqual(set(open_leaves(current)), {kept})
    check.assertEqual(set(mercado.trial_leaves(key, until=change.sequence)), {kept})
    check.assertEqual(mercado.occupancy(key, until=current.cut, now=0), ({"participants": 0, "founders": 0}, []))
    for session in (holder, rival):
        check.assertEqual(offers(session), {kept: kept_id})
    check.assertEqual(mercado.open_task_ids(key, events[retired], now=0), [])
    check.assertEqual(mercado.open_task_ids(key, events[kept], now=0), [kept_id])
    rejected("task_no_longer_open", mercado.select_split_leaf, key, nested.pk,
             session=replace(holder, delegated=True), now=0)
    rejected("task_no_longer_open", mercado.select_split_leaf, key, nested.pk,
             session=rival, task_id=retired_id, now=0)
    for session in (rival, holder):
        rejected("task_no_longer_open", mercado.reserve_task, key, session=session, now=0, **fields)
    rejected("task_no_longer_open", mercado.renew_reservation, key, session=holder,
             reservation_id=lease["reservation_id"], presence="working", progress="Conteo parcial", now=0)
    rejected("not_reservation_holder", mercado.release_task, key, session=rival,
             reservation_id=lease["reservation_id"], reason="Ajena", now=0)

    # El titular libera la plaza retirada. El comprobante no arrastra la proyección.
    note = "La subdivisión se retiró por fusión."
    freed = mercado.release_task(key, session=holder, reservation_id=lease["reservation_id"], reason=note, now=0)
    release = rows.last()
    check.assertEqual((release.kind, release.event_id, release.data), ("market.release", events[retired], freed))
    check.assertNotIn("stale_inputs", freed)
    check.assertEqual(freed, dict(lease, released=True, reason=note))
    after_release = list(rows.values())
    check.assertEqual(mercado.release_task(key, session=holder, reservation_id=lease["reservation_id"],
                                           reason=note, now=1), freed)
    check.assertEqual(list(rows.values()), after_release)
    check.assertEqual(rows.get(kind="market.release", data__reservation_id=lease["reservation_id"]), release)
    rejected("reservation_released", mercado.release_task, key, session=holder,
             reservation_id=lease["reservation_id"], reason="Otro motivo", now=1)

    # La rama conservada sigue disponible y la plaza retirada no bloquea a su titular.
    live, = mercado.recommendations(key, session=holder, now=0)
    check.assertEqual((live["task_id"], live["slot_ids"], live["previous_reservation_id"]), (kept_id, ["slot_1"], None))
    kept_lease = mercado.reserve_task(key, session=holder, now=1, task_id=kept_id,
                                      task_version=live["task_version"], role=live["role"], slot_id="slot_1")
    check.assertEqual(mercado.occupancy(key, until=rows.last().sequence, now=1),
                      ({"participants": 1, "founders": 0}, [(kept_lease["reservation_id"], kept_lease["expires_at"])]))
    check.assertEqual(mercado.occupancy(key, until=reserved.sequence, now=0), occupied)
    check.assertEqual(list(rows.filter(sequence__lt=change.sequence).values()), saved)
    check.assertEqual(rows.filter(kind="market.reserve").count(), 2)
    print("1 subdivisión retirada · 1 reserva histórica liberada · 1 oferta vigente · 1 plaza")


def check_equivalent_branches():
    """Las sugerencias de fusión no cambian las coincidencias literales ni las objeciones."""
    from copy import deepcopy
    from servidor.investigacion.rondas import compare_proposals

    counted = ("¿Cuántas personas cruzan el tramo A entre las 8 y las 9?", "Base del aforo")
    rewritten = ("¿cuantas  personas cruzan el tramo a, entre las 8 y las 9 ?", "Contraste manual")
    works = ("¿Hubo obras en el sendero?", "Explica cierres")

    def proposal(sequence, actor, branch, measure, term):
        branches = [dict(text=text, contribution=reason) for text, reason in
                    (branch, works, (measure, "Longitud"), (term, "Duración"))]
        content = dict(general_objective="Medir el paso", specific_objectives=["Contar personas"],
                       branches=branches, assumptions=["Registro completo"], sources=[actor])
        return dict(sequence=sequence, actor=actor, proposal=content)

    debate = dict(proposals=[proposal(4, "Atlas", counted, "¿Mide 1,5 metros?", "¿Un año?"),
                             proposal(5, "Nara", rewritten, "¿Mide 1-5 metros?", "¿Un ano?")],
                  comments=[dict(sequence=7, actor="Lira", reason="Faltan ciclistas", target=5,
                                 action="refutar", evidence="Hoja ficticia de ciclistas")])
    before = deepcopy(debate)
    for order, left, right in (((), counted, rewritten), (("5", "4"), rewritten, counted)):
        result = compare_proposals(debate, order)
        rows = {row["label"]: row for row in result["rows"]}
        check.assertEqual(rows["Subpreguntas"]["status"], "partial")
        check.assertEqual(rows["Subpreguntas"]["equivalent"], [dict(left=left, right=right)])
        check.assertEqual([k for k, row in rows.items() if "equivalent" in row], ["Subpreguntas"])
        check.assertTrue(result["has_objection"])
        check.assertEqual({group["card"]["sequence"]: [c["sequence"] for c in group["against"]]
                           for group in result["evidence"]}, {4: [], 5: [7]})
    check.assertEqual(debate, before)


def check_minority_resume():
    """Recuperar un turno confirmado y las pruebas de ambas propuestas tras la pausa."""
    from django.core.exceptions import PermissionDenied
    from django.db import connection
    from pruebas.panel_case import pause
    from pruebas.round_case import sample_admin
    from servidor.administracion.proyectos import activate_trial, open_trial_debate
    from servidor.investigacion import estructura, rondas
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.objeciones import OPEN_STATES

    admin = sample_admin()
    project, (method, resources) = activate_trial(
        user=admin, attempt=uuid4(), question="¿Cómo comparar los turnos de las salas?",
        context="Inventario de ensayo de dos sedes")
    key, event, version = project.pk, project.root_id, project.root.version
    open_trial_debate(key, user=admin)
    rows = timeline(key)
    objection = rondas.discuss(key, event, actor_id="Lira", target=resources, action="refutar", scope="metodo",
                               comment="La división omite los equipos en revisión.",
                               evidence="Registro de ensayo E4 · Un equipo de A está en revisión.")
    # Confirmar el primer turno fuera de la transacción que simula la ronda completa.
    with rondas.trial_debate(key, event, version) as (_, _, proposals, _):
        first = rondas.trial_discussion(*proposals)[0]
    turn = rondas.discuss(key, event, language="es", **first)
    connection.close()
    check.assertEqual(rows.get(sequence=turn.sequence).data["target"], method)
    saved = list(rows.values())

    def visible():
        debate = rondas.public_round(key, event, with_milestones=True)
        check.assertEqual([p["sequence"] for p in debate["proposals"]], [method, resources])
        for original in (objection, turn):
            item, = [c for c in debate["comments"] if c["sequence"] == original.sequence]
            check.assertEqual((item["target"], item["actor"], item["evidence"], item["reason"]),
                              (original.data["target"], original.actor_id, original.data["evidence"], original.reason))
            if original == objection:
                check.assertIn(item["objection_status"]["state"], OPEN_STATES)
        return debate

    initial = visible()
    pause(project, admin, "pause")
    stopped = list(rows.values())
    visible()
    with check.assertRaises(PermissionDenied):
        rondas.simulate_discussion(key, event, version=version)
    check.assertEqual(list(rows.values()), stopped)
    pause(project, admin, "resume")
    turns = rondas.simulate_discussion(key, event, version=version)
    check.assertEqual(turns[0], turn.sequence)
    check.assertEqual(rondas.simulate_discussion(key, event, version=version), turns)
    check.assertEqual(rows.filter(kind="round.comment").count(), 1 + len(set(turns)))
    check.assertEqual(list(rows.filter(sequence__lte=turn.sequence).values()), saved)
    check.assertEqual(rondas.public_round(key, event, until=turn.sequence, with_milestones=True), initial)
    for order in ((), (str(resources), str(method))):
        comparison = rondas.compare_proposals(visible(), order)
        against = {group["card"]["sequence"]: [c["sequence"] for c in group["against"]]
                   for group in comparison["evidence"]}
        check.assertIn(objection.sequence, against[resources])
        check.assertNotIn(objection.sequence, against[method])
    split = estructura.simulate_split(key, event, version=version, selected=resources)
    check.assertEqual(split.data["alternatives"], [method])
    for original in (turn, objection):
        check.assertIn(original.sequence, split.data["discussion"])
    check.assertTrue(any("Lira" in note and objection.reason in note for note in split.data["dissent"]))
    connection.close()
    check.assertEqual(visible()["decision"]["dissent"], split.data["dissent"])
    check.assertFalse(rows.filter(kind__startswith="market.").exists())


def check_split_rounds():
    """El supervisor publica solo las hijas autorizadas con insumos y fondo."""
    from time import time
    from pruebas.round_case import sample_admin
    from pruebas.structure_case import split_example
    from servidor.administracion.proyectos import activate
    from servidor.agentes import fundadores, mercado, planificacion
    from servidor.investigacion import grafo
    from servidor.investigacion.acciones import timeline
    from servidor.tareas import supervise_rounds

    admin = sample_admin()
    project = activate(user=admin, question="¿Cuánto cuesta la sala?", context="Sede del bosque")
    key = project.pk
    split = split_example(project)
    events = {child["question_id"]: child["event_id"] for child in split.data["children"]}
    tariff, annual, discount, alternatives = events
    rows = timeline(key)
    offers = rows.filter(kind="market.publish")
    grafo.depend(key, consumer=annual, prerequisite=tariff, actor_id="Vega",
                 reason="Calcular el coste anual con la tarifa comprobada")

    def permit(question):
        return planificacion.enable(key, events[question], user=admin, estimated_minutes=6,
                                    estimated_tokens=90, margin=10)

    check.assertEqual(permit(annual)["status"], "waiting_inputs")
    check.assertEqual(permit(discount)["status"], "fund_not_configured")
    supervise_rounds(review=False)
    check.assertFalse(offers.exists())
    identities = {name: "perfil-" + name for name in fundadores.PROFILES}
    rates = {model: dict(version="manual", input=0, cache=0, output=0)
             for model in fundadores.PROFILES.values()}
    now = int(time())
    fundadores.connect(user=admin, identities=identities, daily_tokens=100, rates=rates,
                       period_start=now, period_end=now + 3600, included_micros=0, included_only=True,
                       reason="Planificación local de las ramas de la sede")
    session = mercado.Session(identities["Atlas"], "lectura", frozenset({"planning"}), 6, 100)

    def assignment(question):
        return planificacion.assignment(key, events[question], session.agent_id)

    def check_pass(*available):
        saved = list(rows.values())
        supervise_rounds(review=False)
        listed = mercado.recommendations(key, session=session)
        check.assertCountEqual([task["question_id"] for task in listed], available)
        for task in listed:
            brief = assignment(task["question_id"])
            check.assertEqual((brief["status"], brief["task_id"], brief["task_version"], brief["margin"]),
                              ("open", task["task_id"], "t1", 10))
        check.assertEqual(list(rows.values()), saved)

    before = grafo.snapshot(key).cut
    supervise_rounds(review=False)
    offer = offers.get()
    start = rows.get(event_id=events[discount], kind="round.start")
    check.assertEqual(start.data["visible_from"], split.sequence)
    check.assertEqual((offer.sequence, offer.event_id, offer.data["planning_start"]),
                      (before + 1, start.event_id, start.sequence))
    check.assertEqual(grafo.snapshot(key).cut, offer.sequence)
    check.assertEqual(assignment(annual)["status"], "waiting_inputs")
    for pending in (tariff, alternatives):
        check.assertEqual(assignment(pending)["status"], "authorization_required")
    check_pass(discount)

    check.assertEqual(permit(alternatives)["status"], "open")
    check_pass(discount, alternatives)
    grafo.depend(key, consumer=discount, prerequisite=annual, actor_id="Vega",
                 reason="Aplicar el descuento sobre el coste anual")
    check.assertEqual(assignment(discount)["status"], "waiting_inputs")
    check_pass(alternatives)
    check.assertEqual(list(offers.values_list("data__task_version", flat=True)), ["t1", "t1"])
    check.assertEqual(fundadores.summary(user=admin)["available_tokens"], 100)


def check_merge_history(key, atomic, merged):
    """Seguir la flecha pública desde la hoja original hasta el motivo de la fusión."""
    from pruebas.paginacion_case import one, query, table_codes

    source, target = merged.data["source"], merged.data["target"]
    path = f"/p/{key}/?vista=lista&pregunta={source}"
    for lang, forward, title in (("es", "Movimiento siguiente", f"Se fusionó {source} con {target}"),
                                 ("en", "Next event", f"{source} was merged into {target}")):
        walk = Journey(lang)
        start = f"{path}&corte={atomic.sequence}"
        previous = walk.read(start)
        codes = table_codes(one(previous, id="resultados"))
        check.assertIn(source, codes)
        check.assertIn(target, codes)
        check.assertIn(source, one(previous, id="fila"))
        check.assertIn(atomic.reason, one(previous, id=f"decision-{atomic.sequence}"))
        check.assertNotIn(title, previous)
        check.assertNotIn(merged.reason, previous)

        step = one(previous, "a", **{"aria-label": forward})
        url, history = walk.follow(start, step, "explorar")
        check.assertEqual(query(url)["corte"], [str(merged.sequence)])
        movement = one(history, id="movimiento")
        check.assertIn(f"{merged.sequence} · {title}", one(movement, "strong"))
        anchor = f"fusion-{merged.sequence}"
        url, detail = walk.follow(url, one(movement, "a"), anchor)
        check.assertEqual(query(url)["pregunta"], [target])
        check.assertEqual(query(url)["corte"], [str(merged.sequence)])
        check.assertIn(merged.reason, one(detail, id=anchor))
        live = walk.read(path)
        check.assertEqual(table_codes(one(live, id="resultados")), [q for q in codes if q != source])
        check.assertIn(target, one(live, id="fila"))


def check_supervised_isolation():
    """Un plazo ilegible no interrumpe el siguiente lote ni da una recuperación ficticia."""
    from contextlib import redirect_stderr
    from datetime import UTC, datetime, timedelta
    from io import StringIO
    from types import SimpleNamespace
    from django.db import transaction
    from pruebas.round_case import sample_admin
    from servidor.administracion.proyectos import activate
    from servidor.agentes.planificacion import enable
    from servidor.investigacion import rondas
    from servidor.investigacion.acciones import timeline
    from servidor.tareas import LOTE_RONDAS, deadline_reporter

    for value in (None, 0, -1, "24", True, 1.5, float("nan"), float("inf"), 10**400):
        with check.assertRaises(rondas.RoundConfigurationError):
            rondas._review_deadline(SimpleNamespace(data=dict(review_hours=value), occurred_at=datetime.now(UTC)))
    admin = sample_admin()
    report = deadline_reporter()
    messages = StringIO()
    with transaction.atomic(), redirect_stderr(messages):
        projects = [activate(user=admin, question=f"¿Qué salas tiene la sede {i}?")
                    for i in range(LOTE_RONDAS + 1)]
        for project in projects:
            enable(project.pk, project.root_id, user=admin, estimated_minutes=1, estimated_tokens=20, margin=5)
        broken = projects[0]
        saved = list(timeline(broken.pk).values())
        later = datetime.now(UTC) + timedelta(days=2)
        valid = rondas._review_hours

        def incomplete(row):
            # Simular una lectura heredada sin alterar el registro protegido.
            return valid(SimpleNamespace(data={}) if row.project_id == broken.pk else row)

        def scan():
            cursor = rondas.review_due_rounds(now=later, local_limit=LOTE_RONDAS, report=report)
            check.assertIsNotNone(cursor)
            check.assertIsNone(rondas.review_due_rounds(now=later, local_limit=LOTE_RONDAS,
                                                        after=cursor, report=report))

        with patch.object(rondas, "_review_hours", incomplete):
            scan()
            scan()
            with check.assertRaises(rondas.RoundConfigurationError):
                rondas.review_due_rounds(now=later)
            check.assertEqual(list(timeline(broken.pk).values()), saved)
            for project in projects[1:]:
                check.assertEqual(timeline(project.pk).filter(kind="round.review").count(), 1)
            with patch.object(rondas, "planning_batch", return_value=({}, None)):
                rondas.review_due_rounds(now=later, local_limit=LOTE_RONDAS, report=report)
            scan()
            check.assertEqual(len(messages.getvalue().splitlines()), 1)
            check.assertIn("Plazo de revisión sin configurar", messages.getvalue())
        scan()
        scan()
        notices = messages.getvalue().splitlines()
        check.assertEqual(len(notices), 2)
        check.assertIn("Plazo de revisión recuperado", notices[1])
        for notice in notices:
            check.assertIn(broken.root_id, notice)
        for project in projects:
            rows = timeline(project.pk)
            check.assertEqual(rows.get(kind="round.review").data["reference"], rows.get(kind="round.start").sequence)
        transaction.set_rollback(True)


def check_parallel_trials():
    """Dos árboles homónimos. Solo la primera sede necesita una decisión humana."""
    from datetime import timedelta
    from django.core.exceptions import PermissionDenied
    from django.db import connection
    from pruebas.asignacion_aportes_case import simultaneous
    from pruebas.hojas_case import deliberate
    from pruebas.panel_case import pause
    from pruebas.round_case import sample_admin
    from pruebas.structure_case import split_example
    from servidor.administracion import estado, proyectos
    from servidor.agentes import consumo, mercado
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion import ayuda, estructura, grafo, rondas
    from servidor.investigacion.acciones import timeline

    admin = sample_admin()
    verifier = sample_admin()
    verifier.pk = 2
    session = mercado.Session("Sol", "turno", frozenset({"costes"}), 20, 1500)

    def prepare(context):
        project = proyectos.activate(user=admin, question="¿Cuánto cuesta la sala?", context=context)
        tariff, annual, discount, empty = split_example(project).data["children"]
        for branch in (annual, discount):
            rondas.simulate_proposals(project.pk, branch["event_id"], version=1)
            rondas.simulate_reveal(project.pk, branch["event_id"], version=1)
        decision = deliberate(project, tariff)
        work = {tariff["event_id"]: mercado.LeafWork("costes", 10, 800)}
        task = mercado.publish_trial_tasks(project.pk, user=admin, cut=decision.sequence, work=work)["P17"]
        start = timeline(project.pk, event_id=empty["event_id"]).get()
        return project, annual["event_id"], start, task

    left, annual, empty, task = prepare("Sede del lago")
    shorter = proyectos.effective_settings()
    shorter["trial"].update(no_progress_review_hours=12, task_reservation_minutes=5)
    with patch.object(proyectos, "effective_settings", return_value=shorter):
        right, other_annual, other_empty, other_task = prepare("Sede del valle")
    a, b = left.pk, right.pk
    rows, other_rows = timeline(a), timeline(b)
    check.assertEqual((empty.sequence, task.sequence), (other_empty.sequence, other_task.sequence))
    check.assertNotEqual(task.data["task_id"], other_task.data["task_id"])
    check.assertNotEqual(annual, other_annual)

    def offers(key, cut=None, now=100):
        return {item["question_id"]: item["task_id"]
                for item in mercado.recommendations(key, session=session, until=cut, now=now)}

    # P23 ya tenía un disenso al surgir la dependencia. Debe conservarlo durante la espera.
    opening = rows.get(event_id=annual, kind="round.reveal")
    selected = opening.data["sequences"][1]
    objection = rondas.discuss(a, annual, actor_id="Lira", target=selected, action="refutar", scope="metodo",
                               comment="Falta distinguir horas de turnos.", evidence="Tabla de precios de ensayo")
    grafo.depend(a, consumer="P23", prerequisite="P17", actor_id="Vega", reason="Calcular el coste anual")
    request = ayuda.request_help(a, task.event_id, actor_id="Vega", request_id="H04", category="decisión",
                                 need="Elegir unidad de cobro", attempts="Comparación de dos tarifas",
                                 action="Decidir entre hora y turno", responsible="Sede")
    version = dict(expected=request.sequence, request_uid=str(request.pk))
    response = ayuda.respond_private(a, "H04", user=admin, **version, token=str(uuid4()),
                                     response="Hora o turno. Elegimos hora para evitar pagar tiempo sin uso.")
    card, = ayuda.private_cases(a, user=verifier)
    check.assertEqual(card["status"], "intervention")
    check.assertEqual(ayuda.private_cases(b, user=verifier), [])
    check.assertEqual(ayuda.availability(a)["P23"]["missing"], ["P17"])
    check.assertTrue(ayuda.availability(b)["P23"]["ready"])
    check.assertEqual(offers(a), {})
    valley_offer, = mercado.recommendations(b, session=session, now=100)
    check.assertEqual((valley_offer["question_id"], valley_offer["task_id"], valley_offer["task_version"],
                       valley_offer["role"], valley_offer["slot_ids"], valley_offer["previous_reservation_id"]),
                      ("P17", other_task.data["task_id"], "t1", "check", ["slot_1"], None))

    # P31 no recibió propuestas en ninguna sede. El barrido común usa el plazo de cada alta.
    due = other_empty.occurred_at + timedelta(hours=12)
    rondas.review_due_rounds(now=due - timedelta(microseconds=1))
    check.assertEqual((rows.last(), other_rows.last()), (response, other_task))

    # El límite cuenta debates que avanzan. En la primera sede se salta P23 y en la segunda se atiende.
    def walk(key):
        return rondas.simulate_walk(key, limit=1, max_depth=1)

    check.assertEqual(rondas.simulate_walk(b, limit=1, max_depth=0), [])
    (first,), (second,) = simultaneous(walk, (a, b))
    check.assertEqual([(level, q, len(turns)) for level, q, turns in (first, second)],
                      [(1, "P30", 3), (1, "P23", 3)])
    check.assertEqual(rondas.simulate_discussion(b, other_annual, version=1), second[2])
    with check.assertRaises(PermissionDenied):
        rondas.simulate_discussion(a, annual, version=1)
    with check.assertRaises(PermissionDenied):
        estructura.simulate_split(a, annual, version=1, selected=selected)

    # La pausa retira la oferta independiente de P30. Los avances de la otra sede
    # no invalidan la previsión de reanudación ni se contabilizan en sus efectos.
    decision = deliberate(left, grafo.snapshot(a).nodes["P30"])
    work = {decision.event_id: mercado.LeafWork("costes", 5, 300)}
    discount = mercado.publish_trial_tasks(a, user=admin, cut=decision.sequence, work=work)["P30"]
    available = {"P30": discount.data["task_id"]}
    check.assertEqual(offers(a), available)
    pause(left, admin, "pause")
    stopped = list(rows.values())
    plan = estado.preview(a, user=admin, action="resume")
    check.assertEqual(plan["last_progress"], decision.sequence)
    with check.assertRaises(PermissionDenied):
        walk(a)
    check.assertEqual(offers(a), {})
    rondas.review_due_rounds(now=due)
    review = other_rows.get(kind="round.review", event_id=other_empty.event_id)
    check.assertEqual((review.data["proposal_count"], review.data["reference"], review.data["review_due_at"]),
                      (0, other_empty.sequence, due.isoformat()))
    check.assertEqual([(level, q) for level, q, _ in walk(b)], [(1, "P30")])
    last = other_rows.last()
    check.assertEqual(walk(b), [])
    check.assertEqual(other_rows.last(), last)
    later = last.occurred_at + timedelta(hours=24)
    rondas.review_due_rounds(now=later)

    def reserve(key, offer, *, holder=session, now=100):
        return mercado.reserve_task(key, session=holder, task_id=offer.data["task_id"],
                                    task_version="t1", role="check", slot_id="slot_1", now=now)

    lease = reserve(b, other_task)
    check.assertEqual(lease["expires_at"], 400)
    saved = list(other_rows.values())
    rival = replace(session, agent_id="Luna", session_id="otro-turno")

    def check_valley_lease():
        # Ver la oferta al vencer no basta para detectar que la plaza se perdió antes.
        for now in (100, 399):
            check.assertEqual(offers(b, now=now), {})
        with check.assertRaises(Rejected) as denied:
            reserve(b, other_task, holder=rival, now=399)
        check.assertEqual(denied.exception.error["code"], "slot_taken")
        check.assertEqual(reserve(b, other_task, now=399), lease)
        check.assertEqual(mercado.recommendations(b, session=session, now=400),
                          [dict(valley_offer, previous_reservation_id=lease["reservation_id"])])
        for now, status in ((399, "active"), (400, "expired")):
            report = consumo.coverage(b, now=now)
            check.assertEqual((report["unreported_reservations"], report["unreported"][status],
                               report["volunteers"]["runs"]), (1, 1, 0))
        check.assertEqual(list(other_rows.values()), saved)

    connection.close()
    check_valley_lease()
    check.assertEqual(list(rows.values()), stopped)
    check.assertEqual(estado.intervention_history(b, user=admin), [])
    estado.apply_change(a, user=admin, action="resume", reason="Retomar el ensayo",
                        expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])
    paused, resumed = estado.intervention_history(a, user=admin)
    check.assertEqual(resumed["reverses"]["sequence"], paused["change"].sequence)
    check.assertEqual(resumed["reverses"]["last_progress"], plan["last_progress"])
    check.assertEqual(walk(a), [])
    check.assertEqual(offers(a), available)
    for _ in range(2):
        rondas.review_due_rounds(now=later)
    own = rows.get(kind="round.review", event_id=empty.event_id)
    check.assertEqual((own.data["proposal_count"], own.data["reference"], own.data["review_due_at"]),
                      (0, empty.sequence, (empty.occurred_at + timedelta(hours=24)).isoformat()))
    check.assertEqual(rows.get(kind="round.review", event_id=annual).data["reference"], opening.sequence)
    check.assertIsNone(rondas.public_round(a, empty.event_id, until=plan["sequence"])["diagnosis"])
    check.assertEqual(rondas.public_round(b, other_empty.event_id)["diagnosis"], review.data)

    # Solo la verificación de la respuesta y el uso explícito habilitan el trabajo de esta sede.
    approved = ayuda.verify(a, "H04", user=verifier, **version, response_sequence=response.sequence,
                            response_uid=str(response.pk), revision=card["revision"], accepted=True,
                            reason="La opción elegida evita el pago de horas ociosas.",
                            excerpts=("Hora o turno", "Elegimos hora para evitar pagar tiempo sin uso"),
                            consumers=["P23"], targets={"P23": annual})
    check.assertEqual(offers(a), {**available, "P17": task.data["task_id"]})
    (level, question, turns), = walk(a)
    check.assertEqual((level, question), (1, "P23"))
    check.assertEqual(rondas.simulate_discussion(a, annual, version=1), turns)
    check.assertEqual(walk(a), [])
    check.assertEqual(reserve(a, task)["expires_at"], 700)

    # Un requisito posterior no obliga a repetir el trabajo ya publicado.
    split = estructura.simulate_split(a, annual, version=1, selected=selected)
    check.assertEqual(split.data["discussion"], [objection.sequence, *turns])
    check.assertIn(objection.reason, split.data["dissent"][0])
    link = grafo.depend(a, consumer="P23", prerequisite="P31", actor_id="Vega", reason="Contrastar alternativas")
    connection.close()
    check_valley_lease()
    check.assertEqual(estructura.simulate_split(a, annual, version=1, selected=selected), split)
    check.assertEqual(rows.last(), link)
    check.assertEqual(list(other_rows.values()), saved)
    check.assertEqual(list(rows.filter(sequence__lte=plan["sequence"]).values()), stopped)
    before = rondas.public_round(a, annual, until=approved.sequence - 1)
    check.assertEqual([item["sequence"] for item in before["comments"]], [objection.sequence])
    check.assertEqual(offers(a, task.sequence), {"P17": task.data["task_id"]})
    check.assertEqual(offers(a, plan["sequence"]), {})
    check.assertEqual(offers(a, resumed["check"].sequence), available)
    check.assertEqual(offers(a, now=400), available)
    print("2 proyectos · 1 intervención · plazos de 12 y 24 horas")


def open_editor(directory, host, version, transport):
    """Dos instalaciones de ensayo pueden compartir el alias, cada una con su propia identidad."""
    from kit import ensayo
    from pruebas.participacion_case import Participant
    from pruebas.test_kit_update import release
    from servidor.agentes import mercado

    directory.mkdir(mode=0o700)
    files = ensayo.artifacts() if version == "0.4.0" else release(version)
    resources, trust = ensayo.publish(directory, files)
    editor = Participant(resources, trust, directory / "cliente", "Nieve")
    editor.host, editor.transport = host, transport
    check.assertEqual(editor.info["kit_version"], version)
    sid = editor.open_session(specialty="calendarios", credit_name="Brisa")
    editor.session = mercado.Session(editor.agent_id, sid, frozenset({"calendarios"}), 60, 1000,
                                     questions=frozenset({"P31"}))
    return editor


def check_editor_channels(editor, first, source, task, work, options):
    """La misma identidad firma en dos canales con seguimientos y créditos distintos."""
    from kit.adaptadores import entrada
    from pruebas.replica_case import join
    from servidor.agentes import canales, mercado
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.conocimiento import hallazgos
    from servidor.investigacion.acciones import timeline

    key, event = first.project_id, source.event_id
    rows = timeline(key)
    session, _ = join(key, event, "Hielo")
    message = canales.post(key, event, session=session, request_id="pregunta", kind="message",
                           body="¿Cuándo empieza el turno?")
    origin = canales.post(key, event, session=session, request_id="aporte", kind="contribution",
                          message_sequence=message["sequence"], source_id=source.pk, body="Horario local")
    second = hallazgos.record(key, event, session=session, request_id="turno", action="observation",
                              payload=dict(origin=origin["sequence"], period="junio",
                                           expected="Horario completo.", observed="Solo figura el inicio."))
    another = mercado.publish_task(key, event, target_version="V1", **dict(work, task_id="turno"))
    bindings = []
    for channel, original, other, transport, name in (
            (task, first, second, "rest", "Sede A"), (another, second, first, "mcp", "Sede B")):
        person = copy(editor)
        person.host = ConnectedTrial(key, original.event_id, clock=lambda: 100, **options)
        person.transport = transport
        sid = person.open_session(alias="Faro", specialty="calendarios", credit_name=name)
        card = hallazgos.card(key, original.pk)
        person.session = replace(editor.session, session_id=sid, questions=frozenset({card["question"]}))
        person.join_channel(task_id=channel.data["task_id"],
                            authorize=lambda op: op in {"join_channel", "select_task", "collaborate"})
        offer = person.action("select_task", task_id=channel.data["task_id"],
                              known_task_version=channel.data["task_version"])
        before = list(rows.values())
        wrong = dict(session_id=sid, channel_id=other.event_id, question_id=card["question"],
                     target_version=offer["target_version"], kind="clarification", finding_id=str(original.pk),
                     source_id=str(source.pk), text="Hora local.", request_id="misma-referencia")
        person.call("collaborate", wrong, expected="permission_denied")
        check.assertEqual(list(rows.values()), before)
        reply = entrada.clarify(person.identity, session_id=sid, offer=offer, tracking_url=person.link,
                                finding=card, source_id=source.pk, request_id=wrong["request_id"],
                                text=wrong["text"], call=person.call)
        check.assertEqual(reply["agent_id"], editor.agent_id)
        bindings.append((original, person.link, name, card, reply))
    check.assertNotEqual(bindings[0][1], bindings[1][1])
    for original, link, name, before, reply in bindings:
        tracking = link.rstrip("/").split("/")[-1]
        item, = hallazgos.library(key, tracking=tracking)
        note, = item["clarifications"]
        check.assertEqual(item["id"], original.pk)
        check.assertEqual((note["tracking_id"], note["author"]), (tracking, dict(alias="Faro", credit_name=name)))
        check.assertEqual((note["source_id"], str(note["sequence"])), (str(source.pk), reply["message_id"]))
        current = hallazgos.card(key, original.pk)
        check.assertEqual(current["clarifications"].pop(), note)
        check.assertEqual(current, before)


def check_clarification(directory, *, version, transport, retry):
    """O07 en un proyecto de P31 independiente del arranque y de las salas de P1."""
    from functools import partial
    from django.db import connection, transaction
    from kit.adaptadores import entrada
    from pruebas import intercambio
    from pruebas.contract_case import clarification_examples
    from pruebas.hallazgo_case import exercise
    from pruebas.portal_case import client
    from pruebas.replica_case import join, project_sample
    from pruebas.round_case import sample_admin
    from servidor.administracion.fuentes import source_tracking, submit_source
    from servidor.administracion.proyectos import activate
    from servidor.agentes import canales, mercado
    from servidor.agentes.contrato import VERSIONS
    from servidor.agentes.models import UsageReport
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.conocimiento import hallazgos
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.navegacion import public_questions
    from servidor.investigacion.red import reviews_by_post

    project, events = project_sample(sample_admin())
    key, event = project.pk, events["P31"]
    path = exercise(project, events)
    rows = timeline(key)
    first = rows.get(kind="finding.observation")
    # El dictamen sobre el aporte de Luna no decide el hallazgo de Ariel.
    origin = first.data["payload"]["origin"]
    with editing(key) as locked:
        review = append(locked, event, kind="trial.review", actor_id="Nadir",
                        reason="La agenda confirma las franjas de la sede A.",
                        data=dict(target=origin, language="es"))
    finder, _ = join(key, event, "Gemma")
    twin = hallazgos.record(key, event, session=finder, request_id="gemela", action="observation",
                            payload=first.data["payload"])
    untouched = hallazgos.card(key, twin.pk)
    # La aclaración puede citar otra fuente pública del proyecto. La
    # observación de Ariel conserva la agenda original de P31.
    source = submit_source(project_id=key, event_id=events["P30"], contribution_id=uuid4(),
                           citation="Anexo de la agenda · semana 1", issuer="Sede A",
                           credit_mode="named", public_credit="Estela")
    other = activate(user=sample_admin(), question=project.root.text)
    foreign = submit_source(project_id=other.pk, event_id=other.root_id, contribution_id=uuid4(),
                            citation=source.citation)
    work = dict(actor_id="equipo", task_id="agenda", role="check", skill="calendarios",
                estimated_minutes=5, estimated_tokens=100, priority=1, reason="Comprobar el horario")
    task = mercado.publish_task(key, event, target_version="V1", **work)
    options = {} if version == "0.4.0" else dict(kit_versions=("0.4.0", "0.5.0"))
    host = ConnectedTrial(key, event, clock=lambda: 100, **options)
    editor = open_editor(directory / "editorial", host, version, transport)
    peer = open_editor(directory / "anterior", host, "0.4.0", retry)
    check.assertNotEqual(editor.agent_id, peer.agent_id)
    valid, invalid = clarification_examples()
    op = valid["op"]
    refs = dict(finding_id=str(first.pk), source_id=str(source.pk))
    body = dict(valid["input"], session_id=editor.session.session_id, channel_id=event, **refs)
    envelope = dict(VERSIONS, kit_version=version, input=body)
    check.assertEqual(host.dispatch(op, envelope), {"error": {"code": "identity_proof_invalid"}})
    editor.call(op, body, expected="permission_denied")
    for person in (editor, peer):
        person.join_channel(task_id=task.data["task_id"],
                            authorize=lambda name: name in {"join_channel", "select_task", "collaborate", "close_session"})
    check.assertNotEqual(editor.link, peer.link)
    offer = editor.action("select_task", task_id=task.data["task_id"], known_task_version=task.data["task_version"])
    check.assertEqual(offer["channel_id"], event)
    # El cliente 0.4.0 conserva exactamente sus campos y su acuse en ambos anfitriones.
    legacy = dict(session_id=peer.session.session_id, channel_id=event, question_id="P31", target_version="V1",
                  kind="resource_need", resource="Hace falta la agenda de la sede.")
    with patch.object(host, "dispatch", wraps=host.dispatch) as received:
        for via in (retry, transport):
            received.reset_mock()
            response = peer.call(op, legacy, transport=via)
            received.assert_called_once()
            check.assertEqual(received.call_args.args, (op, dict(VERSIONS, kit_version="0.4.0", input=legacy)))
            if via == retry:
                message = dict(message_id=str(rows.last().sequence), agent_id=peer.agent_id,
                               permissions_changed=False, verdict=None)
            check.assertEqual(response, message)
    check.assertEqual(rows.filter(kind="channel.message", actor_id=peer.agent_id).count(), 1)

    before = list(rows.values())
    card = hallazgos.card(key, first.pk)
    check.assertEqual(card["author"]["alias"], "Ariel")

    def assessment(cut):
        _, questions, _ = public_questions(project, cut=cut)
        channel = canales.public_channel(key, event, until=cut)
        question = questions["P31"]
        return dict(state=question["state"], result=question["result"], validated_uses=question["validated_uses"],
                    reviews=reviews_by_post(key, event, channel, cut))

    previous_cut = before[-1]["sequence"]
    verdict = assessment(previous_cut)
    check.assertEqual(verdict["result"]["validation"], "Sin dictamen independiente")
    decision, = verdict["reviews"][origin]
    check.assertEqual((decision["sequence"], decision["target"], decision["text"]),
                      (review.sequence, origin, review.reason))
    check.assertNotIn(first.sequence, verdict["reviews"])
    check.assertEqual(source_tracking(source)["validations"], [])
    shelf = hallazgos.library(key)
    signer = editor.link.rstrip("/").split("/")[-1]
    neighbour = peer.link.rstrip("/").split("/")[-1]
    check.assertEqual(hallazgos.library(key, tracking=signer), [])
    unsupported = dict(protocol_version="1.1.0", catalog_version="cat-2",
                       kit_version="0.5.0" if version == "0.4.0" else "0.6.0")
    for field, value in unsupported.items():
        wrong = dict(envelope, **{field: value})
        error = host.dispatch(op, wrong, proof=editor.proof(op, wrong))
        check.assertEqual(error, {"error": {"code": field.removesuffix("_version") + "_unsupported",
                                          "supported": list(host.service.supported[field])}})
    for field in ("request_id", "finding_id", "source_id", "text"):
        wrong = dict(envelope, input=body | {field: " "})
        for via in (transport, retry):
            proof = editor.proof(op, wrong)
            reply = editor.exchange(via, op, wrong, lambda name, data: host.dispatch(name, data, proof=proof))
            check.assertEqual(reply, {"error": {"code": "invalid_input", "field": field}})
            check.assertEqual(list(rows.values()), before)
    for change in (invalid["changes"], dict(alias="Ariel"), dict(author={"agent_id": peer.agent_id}),
                   dict(actor_id=peer.agent_id), dict(credit_name="Sol"), dict(publisher="Luna"),
                   dict(finding_id=str(task.pk)), dict(source_id=str(foreign.pk)),
                   dict(source_id="agenda"), dict(finding_id="45"), dict(source_id=str(uuid4())),
                   dict(request_id="i" * 129), dict(text="x" * 2001), dict(text=" Con espacios")):
        for via in (transport, retry):
            editor.call(op, body | change, expected=invalid["error"]["code"], transport=via)
            check.assertEqual(list(rows.values()), before)
    for change in (dict(channel_id=events["P30"]), dict(question_id="P30"), dict(target_version="V2")):
        for via in (transport, retry):
            editor.call(op, body | change, expected="permission_denied", transport=via)
            check.assertEqual(list(rows.values()), before)
    peer.call(op, body, expected="session_mismatch")
    check.assertEqual(list(rows.values()), before)

    def check_scope(expected_rows):
        # Una convocatoria incoherente con la versión real tampoco
        # habilita el envío aunque el cliente repita su versión literal.
        with transaction.atomic():
            newer = mercado.publish_task(key, event, previous_version=task.data["task_version"],
                                         target_version="V2", **work)
            check.assertEqual(newer.event.version, 1)
            for via in (transport, retry):
                editor.call(op, dict(body, target_version="V2"), expected="permission_denied", transport=via)
                check.assertEqual(rows.last(), newer)
            transaction.set_rollback(True)
        check.assertEqual(list(rows.values()), expected_rows)
        sid = editor.session.session_id
        admitted = host.service.admissions[sid]
        for via in (transport, retry):
            with patch.dict(host.service.admissions, {sid: replace(admitted, tracking_url=peer.link)}):
                editor.call(op, body, expected="permission_denied", transport=via)
            check.assertEqual(list(rows.values()), expected_rows)

    def check_clarification_author(repeated, expected_rows):
        # Perturbar solo la entrada leída dentro de la transacción, sin modificar el historial.
        publication = hallazgos.canales._publication

        def read_entry(*args):
            joined, previous = publication(*args)
            check.assertEqual(previous is not None, repeated)
            if variant == "actor":
                joined.actor_id = peer.agent_id
            elif variant == "absent":
                del joined.data["author"]
            elif variant == "null":
                joined.data["author"] = None
            elif variant == "foreign":
                joined.data["author"]["agent_id"] = peer.agent_id
            elif variant == "version":
                joined.data["version"] = 2
            elif variant == "question":
                joined.data["question_id"] = "P30"
            elif variant == "receipt":
                previous.actor_id = peer.agent_id
            elif variant == "credit":
                previous.data["author"] = {"alias": "Otra"}
            elif variant == "original":
                previous.data["original"] = twin.sequence
            elif variant == "tracking":
                previous.data["join_sequence"] = rows.get(pk=neighbour).sequence
            elif variant == "citation":
                previous.data["citation"] = card["citation"]
            elif variant == "request":
                previous.data["request_id"] = "otra-peticion"
            return joined, previous

        variants = ["actor", "absent", "null", "foreign", "version", "question"]
        if repeated:
            variants.extend(["receipt", "credit", "original", "tracking", "citation", "request"])
        for variant in variants:
            with patch.object(hallazgos.canales, "_publication", side_effect=read_entry) as read:
                editor.call(op, body, expected="permission_denied", transport=retry if repeated else transport)
                read.assert_called_once()
            check.assertEqual(list(rows.values()), expected_rows)

    check_scope(before)
    check_clarification_author(False, before)
    with transaction.atomic():
        check_editor_channels(editor, first, source, task, work, options)
        check.assertEqual(assessment(rows.last().sequence), verdict)
        transaction.set_rollback(True)
    check.assertEqual(list(rows.values()), before)

    wrong_version = "0.5.0" if version == "0.4.0" else "0.4.0"
    for via in (transport, retry):
        for name, request in (("explore", {"scope": "public"}), (op, body)):
            with check.assertRaisesRegex(ValueError, "programa instalado"):
                editor.exchange(via, name, dict(envelope, input=request, kit_version=wrong_version),
                                lambda *_: check.fail("Se transmitió una versión distinta de la instalada"))
            check.assertEqual(list(rows.values()), before)

    def send(via, *, tracking=editor.link, request_id=body["request_id"]):
        return entrada.clarify(editor.identity, session_id=editor.session.session_id, offer=offer,
                               tracking_url=tracking, finding=card, source_id=source.pk,
                               request_id=request_id, text=body["text"],
                               call=lambda *args, **kw: editor.call(*args, transport=via, **kw))

    # Un enlace local ajeno no viaja en O07. El kit detecta la discordancia
    # al recibir la respuesta. Recuperar el acuse con la misma referencia.
    with transaction.atomic():
        with check.assertRaisesRegex(OSError, "acuse"):
            send(transport, tracking=peer.link)
        created = rows.get(kind="finding.clarification")
        check.assertEqual(created.actor_id, editor.agent_id)
        check.assertEqual(send(retry)["message_id"], str(created.sequence))
        check.assertEqual(hallazgos.library(key, tracking=neighbour), [])
        check.assertEqual(rows.last(), created)
        transaction.set_rollback(True)
    check.assertEqual(list(rows.values()), before)
    # La primera consola se desconecta tras publicar. Reabrir la instalación
    # y cambiar de transporte manteniendo la misma entrada acreditada de O07.
    disconnect = partial(intercambio.call, disconnect_after_request=True)
    with patch.object(intercambio, "call", disconnect), check.assertRaises(ConnectionAbortedError):
        send(transport)
    note = rows.get(kind="finding.clarification")
    check.assertEqual(note.actor_id, editor.agent_id)
    connection.close()
    # Reiniciar también el anfitrión: solo la instalación y la base sobreviven.
    from pruebas.participacion_case import Participant
    from servidor.investigacion.models import Delivery

    historial = list(rows.values())

    def cuentas():
        return [list(m.objects.order_by("pk").values()) for m in (Delivery, UsageReport)]

    previas = cuentas()
    nuevo = Participant(editor.client.resources, editor.trust, editor.root, "Nieve",
                        expected_agent_id=editor.agent_id)
    nuevo.host = ConnectedTrial(key, event, clock=lambda: 100, **options)
    # No abrir otro canal: su entrada no sería la que originó esta propuesta.
    firma = nuevo.proof(op, envelope)
    rechazo = nuevo.exchange(retry, op, envelope, lambda name, data: nuevo.host.dispatch(name, data, proof=firma))
    check.assertEqual(rows.get(kind=note.kind), note)
    check.assertEqual(list(rows.values()), historial)
    check.assertEqual(cuentas(), previas)
    # El anfitrión nuevo no conoce la sesión anterior; aún no se evalúan permisos.
    check.assertEqual(rechazo, {"error": {"code": "session_mismatch"}})
    editor.identity = editor.client.open_profile(editor.root, expected_agent_id=editor.agent_id)
    result = send(retry)
    check.assertEqual(result, dict(valid["result"], message_id=str(note.sequence), agent_id=editor.agent_id,
                                  original=first.sequence, tracking_url=editor.link, **refs))
    saved = list(rows.values())
    check.assertEqual(saved[:-1], before)
    with transaction.atomic():
        from django.core.exceptions import PermissionDenied
        # Una entrada nueva, aun con la misma identidad, no sustituye al
        # seguimiento de la sesión que publicó la propuesta.
        new_session = replace(editor.session, session_id=uuid4().hex)
        profile = host.session_profile(editor.session.session_id, editor.agent_id)
        other_entry = canales.join_channel(key, event, session=new_session,
                                           profile=dict(profile, alias="Sol", credit_name="Otra firma"))
        check.assertNotEqual(other_entry["tracking_url"], editor.link)
        for session in (new_session, peer.session):
            with check.assertRaises(PermissionDenied):
                hallazgos.clarification_receipt(key, event, session=session, note=note)
        transaction.set_rollback(True)
    with transaction.atomic():
        # Una petición nueva es otra propuesta aunque se repita literalmente el texto.
        extra = send(retry, request_id="otra-aclaracion")
        check.assertNotEqual(extra["message_id"], result["message_id"])
        check.assertEqual(rows.filter(kind=note.kind).count(), 2)
        check.assertEqual(assessment(rows.last().sequence), verdict)
        transaction.set_rollback(True)
    with transaction.atomic():
        same_title = submit_source(project_id=key, event_id=events["P30"], contribution_id=uuid4(),
                                   citation=source.citation, issuer="Sede B")
        changed = copy(note)
        changed.data = dict(note.data, payload=dict(note.data["payload"], source_id=str(same_title.pk)))
        with check.assertRaisesRegex(PermissionDenied, "registrada"):
            hallazgos.clarification_receipt(key, event, session=editor.session, note=changed)
        original_note, = hallazgos.card(key, first.pk)["clarifications"]
        check.assertEqual(original_note["source_id"], result["source_id"])
        check.assertEqual(assessment(rows.last().sequence), verdict)
        transaction.set_rollback(True)
    check_scope(saved)
    check_clarification_author(True, saved)
    foreign_note = copy(note)
    foreign_note.actor_id = peer.agent_id
    with patch.object(hallazgos, "record", return_value=foreign_note):
        editor.call(op, body, expected="permission_denied", transport=retry)
    connection.close()
    check.assertEqual(send(retry), result)
    for change in (dict(text="Otro texto"), dict(source_id=first.data["source_id"]), dict(finding_id=str(twin.pk))):
        for via in (transport, retry):
            editor.call(op, body | change, expected="clarification_conflict", transport=via)
    check.assertEqual(list(rows.values()), saved)
    tokens = dict(confirmed=0, source="environment", pending=0)
    for person in (editor, peer):
        person.action("close_session", tokens=tokens)
    editor.call(op, body, expected="session_closed")
    check.assertEqual(list(rows.filter(sequence__lte=note.sequence).values()), saved)
    closures = list(rows.filter(sequence__gt=note.sequence))
    check.assertEqual([(row.kind, row.actor_id, row.data["tokens"]) for row in closures],
                      [("usage.declared", person.agent_id, tokens) for person in (editor, peer)])
    check.assertFalse(UsageReport.objects.exists())
    current = hallazgos.card(key, first.pk)
    proposal, = current.pop("clarifications")
    check.assertEqual(dict(current, clarifications=[]), card)
    check.assertEqual(proposal["author"], dict(alias="Nieve", credit_name="Brisa"))
    check.assertEqual(proposal["text"], body["text"])
    check.assertEqual((proposal["source_id"], proposal["citation"], proposal["source_issuer"],
                       proposal["source_credit"], proposal["source_question"], proposal["source_version"]),
                      (str(source.pk), source.citation, "Sede A", "Estela", "P30", source.event.version))
    check.assertEqual((proposal["original"], proposal["tracking_id"]), (first.sequence, signer))
    check.assertEqual(hallazgos.card(key, first.pk, until=previous_cut), card)
    check.assertEqual(hallazgos.card(key, twin.pk), untouched)
    check.assertEqual(hallazgos.library(key), shelf)
    check.assertEqual(hallazgos.library(key, tracking=signer, until=previous_cut), [])
    tracked, = hallazgos.library(key, tracking=signer)
    check.assertEqual(tracked["id"], first.pk)
    check.assertEqual(tracked["clarifications"], [proposal])
    check.assertTrue(all("clarifications" not in item for item in shelf))
    observer = rows.get(sequence=first.data["join_sequence"], kind="channel.join")
    check.assertNotEqual(str(observer.pk), signer)
    observed, = [item for item in hallazgos.library(key, tracking=observer.pk) if item["id"] == first.pk]
    check.assertEqual(observed["clarifications"], [])
    for field in ("author", "publisher"):
        check.assertEqual(observed[field], card[field])
        check.assertEqual(tracked[field], card[field])
    from servidor.conocimiento.contribuciones import _verified_credits, credit
    actual = credit(dict(author=observer.data["author"], sequence=first.sequence, tracking_id=str(observer.pk)),
                    "observation")
    forged = credit(dict(author=proposal["author"], sequence=note.sequence, tracking_id=signer), "observation")
    check.assertEqual(_verified_credits(key, [actual, forged], note.sequence), [actual])
    check.assertEqual(hallazgos.library(key, tracking=neighbour), [])
    check.assertEqual(canales.public_tracking(key, signer)["author"]["agent_id"], editor.agent_id)
    check.assertEqual(source_tracking(source)["validations"], [])
    for cut in (note.sequence, rows.last().sequence):
        check.assertEqual(assessment(cut), verdict)
    web = client()
    for lang in ("es", "en"):
        for participant in (editor, peer):
            response = web.get(participant.link, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual(response.status_code, 200)
            check.assertEqual(path in response.content.decode(), participant is editor)
        page = web.get(path, HTTP_ACCEPT_LANGUAGE=lang).content.decode()
        check.assertIn(f'id="aclaracion-{note.sequence}"', page)
        check.assertIn(editor.link, page)
        check.assertIn(source.citation, page)
        check.assertIn(card["observed"], page)
        check.assertNotIn(peer.link, page)
    print("P31 · seguimiento propio · fuente P30 · original y dictamen intactos")
    print(f"O07 · kit {version} · {transport} -> {retry} · 1 mensaje · 1 aclaración")


if __name__ == "__main__":
    from pathlib import Path
    import sys
    from pruebas.portal_case import setup

    root = Path(sys.argv[1])
    setup(root)
    check_supervised_isolation()
    check_minority_resume()
    for version, transport, retry in (("0.4.0", "rest", "mcp"), ("0.5.0", "mcp", "rest")):
        directory = root / version
        directory.mkdir(mode=0o700)
        check_clarification(directory, version=version, transport=transport, retry=retry)
    # La conexión del fondo confirma su propia transacción en la base desechable.
    check_split_rounds()
