"""T013, T027 y T031. De la apertura de la vista 19 al kit instalado en el ensayo de senderos."""
from dataclasses import asdict, replace
import json
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import connection, transaction

from kit import cliente, ensayo
from kit.nucleo import instalar
from pruebas.asignacion_aportes_case import simultaneous
from pruebas.participacion_case import Participant
from pruebas.portal_case import check, client
from servidor.administracion.proyectos import activate_trial, open_trial_debate
from servidor.agentes import canales, mercado
from servidor.agentes.contrato import Rejected, VERSIONS
from servidor.agentes.memoria import session_brief
from servidor.agentes.participacion import ConnectedTrial, FounderRun, leaf_offers
from servidor.investigacion import ayuda, estructura, grafo, rondas
from servidor.investigacion.acciones import append, editing, timeline
from servidor.investigacion.history import record_version


def split(project, event, selected):
    """El ensayo adopta las dos ramas de una propuesta revelada."""
    debate = rondas.public_round(project.pk, event)
    choice, = [p["proposal"] for p in debate["proposals"] if p["sequence"] == selected]
    specs = [
        dict(branch_index=index, scope=project.context,
             general_objective=branch["contribution"], specific_objectives=["Precisar el tramo y el horario"],
             assumptions=choice["assumptions"], closure_criteria=["Citar un registro fechado del tramo"])
        for index, branch in enumerate(choice["branches"])
    ]
    with editing(project.pk):
        children = estructura.proposed_children(project.pk, event, selected, specs)
        return estructura.decide(project.pk, event, actor_id="equipo de ensayo", selected=selected,
                                 children=children, scope=project.context, closure_criteria=["Contrastar las rutas"],
                                 reason="Distinguir la observación de las condiciones para repetirla.",
                                 dissent=["Queda por acordar el horario del recorrido."])


def deliberate(project, node, *, divide=False, pending=False):
    args = project.pk, node["event_id"]
    first, second = rondas.simulate_proposals(*args, version=node["version"])
    rondas.simulate_reveal(*args, version=node["version"])
    if divide:
        return split(project, node["event_id"], second)
    return estructura.decide(
        *args, actor_id="equipo de ensayo", selected=first, scope=project.context,
        closure_criteria=node["closure_criteria"], dissent=[],
        assessment=dict(bounded=True, independent_check=True, little_gain=not pending),
        reason=("Falta separar los recursos por tramo." if pending else
                "Un tramo acotado, verificable en otro registro, sin ventaja al subdividir."))


def prepare_tree(project, selected):
    key = project.pk
    root = split(project, project.root_id, selected)
    first, branch = root.data["children"]
    check.assertEqual(mercado.trial_leaves(key, until=root.sequence), {})
    check.assertFalse(timeline(key).filter(kind="market.publish").exists())
    nested = deliberate(project, branch, divide=True)
    second, pending = nested.data["children"]
    deliberate(project, first)
    reconsider = deliberate(project, pending, pending=True)
    check.assertEqual(list(mercado.trial_leaves(key, until=reconsider.sequence)), [first["question_id"]])
    decision = deliberate(project, second)
    return decision, first, second, pending


def check_same_cut(admin, project, cut, work, tasks):
    """Mismos códigos, título y secuencia en una copia descartable. Los eventos son propios."""
    with transaction.atomic():
        other, choices = activate_trial(user=admin, attempt=uuid4(), question=project.root.text,
                                        context="Sendero de la ribera")
        open_trial_debate(other.pk, user=admin)
        decision, *_ = prepare_tree(other, choices[0])
        check.assertEqual(decision.sequence, cut)
        leaves = mercado.trial_leaves(other.pk, until=cut)
        check.assertEqual(leaves.keys(), tasks.keys())
        with check.assertRaisesRegex(ValueError, "estimaciones"):
            mercado.publish_trial_tasks(other.pk, user=admin, cut=cut, work=work)
        check.assertFalse(timeline(other.pk).filter(kind="market.publish").exists())
        own = {node["event_id"]: work[tasks[q].event_id] for q, node in leaves.items()}
        issued = mercado.publish_trial_tasks(other.pk, user=admin, cut=cut, work=own)
        session = mercado.Session("Sol", "ensayo", frozenset({"observación"}), 30, 3000, delegated=True)
        for current, foreign in ((project, other), (other, project)):
            split = timeline(current.pk, event_id=current.root_id).get(kind="tree.decision", data__decision="split")
            pick = mercado.select_split_leaf(current.pk, split.pk, session=session, now=100)
            check.assertEqual(pick["project_id"], current.pk)
            with check.assertRaises(ValueError):
                mercado.select_split_leaf(foreign.pk, split.pk, session=session, now=100)
        for q, task in issued.items():
            check.assertNotEqual(task.data["task_id"], tasks[q].data["task_id"])
            check.assertEqual(task.event_id, leaves[q]["event_id"])
        transaction.set_rollback(True)


def check_market(directory, admin, project, other, selected):
    key = project.pk
    rows = timeline(key)
    original = list(timeline(other.pk))
    decision, first, second, pending = prepare_tree(project, selected)
    graph = grafo.snapshot(key)
    cut = decision.sequence
    check.assertEqual(graph.cut, cut)
    check.assertEqual(graph.nodes[pending["question_id"]]["decision"], "reconsider")
    leaves = mercado.trial_leaves(key, until=cut, graph=graph)
    expected = {node["question_id"]: node["event_id"] for node in (first, second)}
    check.assertEqual({q: node["event_id"] for q, node in leaves.items()}, expected)
    work = {first["event_id"]: mercado.LeafWork("observación", 10, 1700),
            second["event_id"]: mercado.LeafWork("metodología", 15, 2400)}

    def missing_estimates(tree):
        required = mercado.estimates_required(tree, user=admin, context=ayuda.planner_context(tree))
        return {row["question_id"]: row["event_id"] for row in required}

    check.assertEqual(missing_estimates(graph), expected)

    def publish():
        return mercado.publish_trial_tasks(key, user=admin, cut=cut, work=work)

    for pid, number in ((other.pk, cut), (key, cut - 1), (key, cut + 1)):
        with check.assertRaises(ValueError):
            mercado.trial_leaves(pid, until=number, graph=graph)
        with check.assertRaises(ValueError):
            mercado.publish_trial_tasks(pid, user=admin, cut=number, work=work)
    for wrong in ({}, {**work, pending["event_id"]: work[first["event_id"]]}):
        with check.assertRaises(ValueError):
            mercado.publish_trial_tasks(key, user=admin, cut=cut, work=wrong)

    # Un fallo antes de completar el lote descarta también la primera convocatoria.
    publish_one = mercado._publish

    def interrupt(*args, **kwargs):
        row = publish_one(*args, **kwargs)
        if row.sequence == cut + 2:
            raise RuntimeError("Interrumpir la segunda publicación")
        return row

    with patch.object(mercado, "_publish", interrupt), check.assertRaisesRegex(RuntimeError, "segunda"):
        publish()
    connection.close()
    check.assertEqual(rows.last(), decision)
    tasks, concurrent = simultaneous(lambda _: publish(), range(2))
    check.assertEqual(tasks, concurrent)
    connection.close()
    check.assertEqual(publish(), tasks)
    check.assertEqual({q: row.event_id for q, row in tasks.items()}, expected)
    check.assertEqual(rows.filter(kind="market.publish").count(), len(leaves))
    check_same_cut(admin, project, cut, work, tasks)
    for q, row in tasks.items():
        check.assertEqual(row.data["leaf_cut"], cut)
        check.assertEqual(row.data["skill"], work[expected[q]].skill)
        check.assertEqual(row.data["target_version"], f"V{leaves[q]['version']}")
    market_cut = rows.last().sequence
    check.assertEqual(missing_estimates(grafo.snapshot(key, until=market_cut - 1)), expected)
    check.assertEqual(missing_estimates(grafo.snapshot(key)), {})
    check.assertEqual(mercado.publish_trial_tasks(key, user=admin, cut=market_cut, work=work), tasks)
    # Antes de hacerse visible el lote, el reintento todavía requiere las estimaciones.
    with check.assertRaisesRegex(ValueError, "estimaciones"):
        mercado.publish_trial_tasks(key, user=admin, cut=cut, work={}, reuse_published=True)
    with check.assertRaisesRegex(ValueError, "corte"):
        mercado.publish_trial_tasks(key, user=admin, cut=market_cut - 1, work={}, reuse_published=True)
    check.assertEqual(mercado.publish_trial_tasks(key, user=admin, cut=market_cut, work={},
                                                 reuse_published=True), tasks)
    check.assertEqual(rows.last().sequence, market_cut)
    altered = dict(work)
    altered[first["event_id"]] = replace(work[first["event_id"]], estimated_minutes=20)
    with check.assertRaises(Rejected):
        mercado.publish_trial_tasks(key, user=admin, cut=cut, work=altered)
    check.assertEqual(rows.last().sequence, market_cut)
    available = mercado.Session("Ensayo", "lectura", frozenset(w.skill for w in work.values()), 60, 5000)

    def offers(until=None):
        tasks = mercado.recommendations(key, session=available, until=until, now=100)
        by_question = {task["question_id"]: task["task_id"] for task in tasks}
        check.assertEqual(len(by_question), len(tasks))
        return by_question

    def closed(task, session=available, now=100):
        """Seleccionar y reservar aplican la misma elegibilidad que la recomendación."""
        with check.assertRaises(Rejected) as denied:
            mercado.select_task(key, session=session, task_id=task["task_id"],
                                known_task_version=task["task_version"], now=now)
        check.assertEqual(denied.exception.error["code"], "task_no_longer_open")
        with check.assertRaises(Rejected) as denied:
            mercado.reserve_task(key, session=session, task_id=task["task_id"], task_version=task["task_version"],
                                 role=task["role"], slot_id="slot_1", now=now)
        check.assertEqual(denied.exception.error["code"], "task_no_longer_open")

    def selectable(task, session=available, now=100):
        picked = mercado.select_task(key, session=session, task_id=task["task_id"],
                                     known_task_version=task["task_version"], now=now)
        check.assertEqual((picked["task_id"], picked["task_version"]), (task["task_id"], task["task_version"]))
        return picked

    expected_ids = {q: row.data["task_id"] for q, row in tasks.items()}
    check.assertEqual(offers(cut), {})
    check.assertEqual(offers(market_cut - 1), {})
    check.assertEqual(offers(market_cut), expected_ids)
    check.assertEqual(set(mercado.trial_leaves(key, until=market_cut)), set(offers(market_cut)))
    check.assertEqual(mercado.recommendations(other.pk, session=available), [])
    check.assertEqual(mercado.recommendations(key, session=replace(available, tokens=1)), [])
    for q, node in graph.nodes.items():
        host = ConnectedTrial(key, node["event_id"])
        result = host.dispatch("explore", dict(VERSIONS, input={"scope": "public"}))["result"]
        check.assertEqual(result["open_task_ids"], [expected_ids[q]] if q in expected_ids else [])
    # El enlace público usa el corte de la decisión. Las publicaciones son internas.
    for lang in ("es", "en"):
        page = client().get(f"/p/{key}/", dict(corte=cut, pregunta=graph.root), HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual((page.status_code, page["Content-Language"]), (200, lang))
        check.assertIn("Se decidió dividir" if lang == "es" else "The decision was to split", page.content.decode())
    single = {second["question_id"]: expected_ids[second["question_id"]]}
    with transaction.atomic():
        wait = ayuda.request_help(key, first["event_id"], actor_id="equipo", request_id="H7", category="datos",
                                  attempts="Lectura del inventario", action="Aportar el registro",
                                  need="Fecha del recorrido", responsible="Archivo")
        check.assertEqual(offers(), single)
        check.assertEqual(mercado.open_task_ids(key, first["event_id"], now=100), [])
        # Hoja bloqueada por una solicitud de ayuda: tampoco se selecciona ni se reserva.
        closed(tasks[first["question_id"]].data)
        selectable(tasks[second["question_id"]].data)
        check.assertEqual(set(mercado.trial_leaves(key, until=wait.sequence)), set(single))
        check.assertEqual(mercado.publish_trial_tasks(key, user=admin, cut=wait.sequence,
                                                     work={second["event_id"]: work[second["event_id"]]}),
                          {second["question_id"]: tasks[second["question_id"]]})
        check.assertEqual(mercado.publish_trial_tasks(key, user=admin, cut=wait.sequence, work={},
                                                     reuse_published=True),
                          {second["question_id"]: tasks[second["question_id"]]})
        for extra in (work, {first["event_id"]: work[first["event_id"]]}):
            with check.assertRaisesRegex(ValueError, "estimaciones"):
                mercado.publish_trial_tasks(key, user=admin, cut=wait.sequence, work=extra, reuse_published=True)
        check.assertEqual(rows.last(), wait)
        scope = dict(expected=wait.sequence, request_uid=str(wait.pk))
        answer = ayuda.respond_private(key, "H7", user=admin, **scope, token=str(uuid4()),
                                       response="Registro del tramo fechado el 15 de abril de 2029.")
        check.assertEqual(offers(), single)
        review = dict(scope, response_sequence=answer.sequence, response_uid=str(answer.pk), accepted=True,
                      consumers=[], reason="La fecha consta en el registro.", excerpts=("Registro del tramo", "15 de abril"))
        with check.assertRaisesRegex(PermissionDenied, "Otra persona"):
            ayuda.verify(key, "H7", user=admin, **review)
        reviewer = get_user_model().objects.create_superuser(pk=admin.pk + 1, username="revisora-tramo")
        accepted = ayuda.verify(key, "H7", user=reviewer, **review)
        for estimates in ({}, work):
            check.assertEqual(mercado.publish_trial_tasks(key, user=admin, cut=accepted.sequence,
                                                         work=estimates, reuse_published=True), tasks)
        check.assertEqual(rows.last(), accepted)
        check.assertEqual(offers(wait.sequence), single)
        check.assertEqual(offers(), expected_ids)
        selectable(tasks[first["question_id"]].data)
        transaction.set_rollback(True)
    check_revision(key, tasks, first, work, available)
    with transaction.atomic():
        grafo.depend(key, consumer=first["question_id"], prerequisite=pending["question_id"],
                     actor_id="equipo", reason="Falta el registro de este tramo")
        check.assertEqual(offers(), single)
        check.assertEqual(offers(market_cut), expected_ids)
        # Hoja bloqueada por un requisito pendiente.
        closed(tasks[first["question_id"]].data)
        selectable(tasks[second["question_id"]].data)
        with check.assertRaises(ValueError):
            publish()
        blocked = rows.last().sequence
        check.assertEqual(mercado.publish_trial_tasks(key, user=admin, cut=blocked, work={}, reuse_published=True),
                          {second["question_id"]: tasks[second["question_id"]]})
        check.assertEqual(rows.last().sequence, blocked)
        transaction.set_rollback(True)
    with transaction.atomic():
        # La última plaza se revalida bajo el bloqueo, aunque otra sesión la viera libre.
        last = tasks[second["question_id"]].data
        rival = replace(available, agent_id="Brisa", session_id="relevo")
        seen = selectable(last, rival)
        check.assertEqual(seen["slot_ids"], ["slot_1"])
        lease = mercado.reserve_task(key, session=available, task_id=last["task_id"],
                                     task_version=last["task_version"], role=last["role"], slot_id="slot_1", now=100)
        check.assertEqual(offers(), {first["question_id"]: expected_ids[first["question_id"]]})
        with check.assertRaises(Rejected) as denied:
            mercado.select_task(key, session=rival, task_id=last["task_id"], now=100)
        check.assertEqual(denied.exception.error["code"], "task_no_longer_open")
        with check.assertRaises(Rejected) as denied:
            mercado.reserve_task(key, session=rival, task_id=seen["task_id"], task_version=seen["task_version"],
                                 role=seen["role"], slot_id=seen["slot_ids"][0], now=100)
        check.assertEqual(denied.exception.error["code"], "slot_taken")
        # El reintento de la misma sesión conserva su reserva.
        again = mercado.reserve_task(key, session=available, task_id=last["task_id"],
                                     task_version=last["task_version"], role=last["role"], slot_id="slot_1", now=100)
        check.assertEqual(again["reservation_id"], lease["reservation_id"])
        # Al vencer, la plaza queda libre para otra identidad y deja de estar libre para la primera.
        expired = lease["expires_at"]
        relay = mercado.reserve_task(key, session=rival, task_id=last["task_id"], task_version=last["task_version"],
                                     role=last["role"], slot_id="slot_1", now=expired)
        check.assertNotEqual(relay["reservation_id"], lease["reservation_id"])
        check.assertNotIn(last["task_id"], [item["task_id"] for item in
                                            mercado.recommendations(key, session=available, now=expired)])
        with check.assertRaises(Rejected) as denied:
            mercado.reserve_task(key, session=available, task_id=last["task_id"], task_version=last["task_version"],
                                 role=last["role"], slot_id="slot_1", now=expired)
        check.assertEqual(denied.exception.error["code"], "slot_taken")
        transaction.set_rollback(True)
    check.assertFalse(rows.filter(kind="market.reserve").exists())
    for kind, data in (("trial.result", {"state": "confirmed"}), ("project.pause", {}), ("project.finish", {})):
        with editing(key) as locked:
            event = first["event_id"] if data else project.root_id
            latest = append(locked, event, kind=kind, actor_id="equipo", reason="Control del ensayo", data=data)
            check.assertEqual(offers(), single if data else {})
            # Encargo cumplido o proyecto en pausa o terminado: la misma exclusión al elegir y reservar.
            closed(tasks[first["question_id"]].data)
            if data:
                selectable(tasks[second["question_id"]].data)
            else:
                closed(tasks[second["question_id"]].data)
            check.assertEqual(offers(market_cut), expected_ids)
            task = tasks[first["question_id"]].data
            params = dict(session=available, task_id=task["task_id"], task_version=task["task_version"],
                          now=100, research_margin=500, handoff_margin=200)
            if kind == "project.pause":
                check.assertEqual(session_brief(key, **params)["status"], "paused")
            else:
                with check.assertRaises(Rejected) as denied:
                    session_brief(key, **params)
                check.assertEqual(denied.exception.error["code"], "task_no_longer_open")
            if not data:
                with check.assertRaises(PermissionDenied):
                    mercado.publish_trial_tasks(key, user=admin, cut=latest.sequence, work={})
            transaction.set_rollback(True)
    print("2 hojas disponibles · 2 convocatorias · 1 rama en reconsideración")
    check_kit(directory, admin, project, tasks, first, second, work)
    check.assertEqual(list(timeline(other.pk)), original)


def check_revision(key, tasks, first, work, session):
    """El panel revisa una estimación libre. El kit exige una elección nueva."""
    from pruebas.portal_case import administrator
    from servidor.portal import CSRF_COOKIE_NAME

    rows = timeline(key)
    q, event = first["question_id"], first["event_id"]
    early = tasks[q].data

    def menu(until=None):
        return leaf_offers(key, session=session, until=until, now=100)

    chosen = cliente.LeafList(key, menu())
    spot = dict(session=session, task_id=early["task_id"], role=early["role"], slot_id="slot_1", now=100)
    change = {event: asdict(replace(work[event], estimated_minutes=20))}
    with transaction.atomic(), patch.object(mercado, "time", return_value=100):
        browser, _ = administrator()

        def publish(cut, estimates, status=200):
            reply = browser.post(f"/gestion/p/{key}/", dict(action="publish_leaves",
                                 data=dict(cut=cut, work=estimates)), content_type="application/json",
                                 HTTP_X_CSRFTOKEN=browser.cookies[CSRF_COOKIE_NAME].value)
            check.assertEqual(reply.status_code, status, reply.content[:200])
            return reply.json()

        lease = mercado.reserve_task(key, task_version="t1", **spot)
        occupied = rows.last()
        check.assertEqual(publish(occupied.sequence, change, 409)["error"]["code"], "slot_taken")
        check.assertEqual(rows.last(), occupied)
        mercado.release_task(key, session=session, reservation_id=lease["reservation_id"], reason="Fin", now=100)
        base = rows.last().sequence
        result = publish(base, change)
        check.assertEqual(result["tasks"], {k: row.data["task_id"] for k, row in tasks.items()})
        late = rows.last().data
        check.assertEqual((late["task_version"], late["previous_version"], late["leaf_cut"], late["visible_from"]),
                          ("t2", "t1", base, base + 1))
        check.assertEqual(publish(base, change), result)
        check.assertEqual(publish(base + 1, {}), result)
        check.assertEqual(publish(base, {event: asdict(work[event])}, 409)["error"]["code"], "task_version_changed")
        check.assertEqual(rows.last().sequence, base + 1)
        check.assertEqual({leaf["question_id"] for leaf in menu(occupied.sequence)["leaves"]}, set(tasks) - {q})
        with check.assertRaises(cliente.LeafChanged):
            chosen.choose(q, refresh=menu)
        stale = mercado.select_task(key, session=session, task_id=early["task_id"], known_task_version="t1", now=100)
        check.assertEqual((stale["task_version"], stale["reservation_id"], stale["recheck_required"]),
                          ("t2", None, True))
        with check.assertRaisesRegex(Rejected, "task_version_changed"):
            mercado.reserve_task(key, task_version="t1", **spot)
        refreshed = menu()
        check.assertEqual({leaf["question_id"] for leaf in refreshed["leaves"]}, set(tasks))
        current = cliente.LeafList(key, refreshed).choose(q, refresh=menu)
        check.assertEqual((current.task_version, current.estimated_minutes), ("t2", 20))
        picked = mercado.select_task(key, session=session, task_id=early["task_id"],
                                     known_task_version=current.task_version, now=100)
        check.assertEqual((picked["estimated_minutes"], picked["slot_ids"]), (20, [spot["slot_id"]]))
        held = mercado.reserve_task(key, task_version=current.task_version, **spot)
        check.assertEqual(held["task_version"], "t2")
        check.assertNotEqual(held["reservation_id"], lease["reservation_id"])
        transaction.set_rollback(True)
    check.assertFalse(rows.filter(kind="market.reserve").exists())


def check_kit(directory, admin, project, tasks, first, second, work):
    """Elegir antes y después de reformular una hoja. La otra conserva su convocatoria."""
    from servidor.agentes.hoja_local import _review_leaf

    clock_now = [100]

    def clock():
        return clock_now[0]

    key = project.pk
    rows = timeline(key)
    artifacts = ensayo.artifacts()
    resources, trust = ensayo.publish(directory, artifacts)
    profile = instalar.select_kit(json.loads(artifacts[instalar.BASE + "catalogo.json"]), instalar.PROFILE)
    participants = directory / "participantes"
    q = first["question_id"]
    old = tasks[q].data
    observer = Participant(resources, trust, participants, "Nube")
    observer.host = ConnectedTrial(key, first["event_id"], clock=clock)
    observer.transport = "rest"
    sid = observer.open_session(specialty=old["skill"])
    observer.session = mercado.Session(observer.agent_id, sid, frozenset({old["skill"]}), 60, 4000,
                                       questions=frozenset({q}))

    def menu():
        return leaf_offers(key, session=observer.session, now=clock())

    allowed = {"join_channel", "reserve_task", "session_brief", "close_session"}
    reserve_until = None
    expired_checks = []

    def authorize(op, **kw):
        if op == "reserve_task" and reserve_until is not None and clock() >= reserve_until:
            expired_checks.append(clock())
            return False
        return op in allowed

    def admit(leaf, **options):
        return observer.host.admit(observer.session, task_id=old["task_id"], leaf=leaf,
                                   authorize=authorize, **options)

    chosen = asdict(cliente.LeafList(key, menu()).choose(q, refresh=menu))
    reader = client()
    initial = cliente.LeafOffer(**chosen)
    context = _review_leaf(initial, observer.agent_id, 60, 4000)
    for field in ("tree_url", "channel_url"):
        check.assertEqual(reader.get(context[field]).status_code, 200)
    check.assertIsNone(rows.get(kind="study.start").data["version"])
    run = FounderRun(old["task_id"], old["task_version"], old["role"], "slot_1",
                     "ensayo", old["estimated_tokens"], 10, "Control")
    with check.assertRaises(PermissionDenied):
        admit(chosen, founder=run)
    with check.assertRaises(PermissionDenied):
        admit(dict(chosen, estimated_tokens=chosen["estimated_tokens"] + 1))
    with check.assertRaises(PermissionDenied):
        admit(dict(chosen, project_id="otro"))
    with transaction.atomic():
        with editing(key) as locked:
            append(locked, project.root_id, kind="project.pause", actor_id="equipo", reason="Pausa del ensayo",
                   data={})
        with check.assertRaises(PermissionDenied):
            admit(chosen)
        transaction.set_rollback(True)
    check.assertIsNone(canales.session_tracking(key, first["event_id"], observer.session))
    link = admit(chosen)
    check.assertTrue(link)
    check.assertEqual(link, canales.session_tracking(key, first["event_id"], observer.session))
    choice = dict(task_id=old["task_id"], known_task_version=old["task_version"])
    observer.action("select_task", **choice, expected="permission_denied")
    allowed.add("select_task")
    # La elección admitida antes de revisar la estimación sigue ligada a t1.
    with transaction.atomic():
        event = first["event_id"]
        revised = replace(work[event], estimated_tokens=work[event].estimated_tokens + 1)
        published = mercado.publish_trial_tasks(key, user=admin, cut=rows.last().sequence,
                                               work={event: revised}, reuse_published=True)
        check.assertEqual((published[q].data["task_id"], published[q].data["task_version"]),
                          (chosen["task_id"], "t2"))
        for version in ("t1", "t2"):
            observer.action("select_task", task_id=chosen["task_id"], known_task_version=version,
                            expected="permission_denied")
        check.assertNotIn(sid, observer.host.service.selected)
        check.assertEqual(canales.session_tracking(key, event, observer.session), link)
        transaction.set_rollback(True)
    # Incluso si el mercado devuelve otra versión bajo el mismo evento e identificador,
    # la sesión no puede aceptar sus condiciones ni pasar a planificación.
    offer = mercado.select_task(key, session=observer.session, task_id=chosen["task_id"], now=clock())
    chosen["task_version"] = "t2"
    for changed in (dict(offer, task_version="t2"), dict(offer, planning_start=1)):
        with patch.object(mercado, "select_task", return_value=changed):
            observer.action("select_task", task_id=changed["task_id"], known_task_version=changed["task_version"],
                            expected="permission_denied")
        check.assertNotIn(sid, observer.host.service.selected)
    # R19. Solo el permiso de reserva de esta hoja vence un segundo después de elegir.
    reserve_until = clock() + 1
    picked = observer.action("select_task", **choice)
    check.assertIn(sid, observer.host.service.selected)
    check.assertEqual(picked["channel_id"], first["event_id"])
    check.assertEqual(picked["slot_ids"], ["slot_1"])
    spot = dict(task_id=picked["task_id"], task_version=picked["task_version"],
                role=picked["role"], slot_id=picked["slot_ids"][0])
    rival = replace(observer.session, agent_id="Brisa", session_id="relevo")
    clock_now[0] = reserve_until
    for _ in range(2):
        expired_checks.clear()
        observer.action("reserve_task", **spot, expected="permission_denied")
        check.assertIn(reserve_until, expired_checks)
        check.assertFalse(rows.filter(kind="market.reserve").exists())
        # Otra sesión comprueba la disponibilidad en el instante del rechazo.
        visible = mercado.select_task(key, session=rival, now=clock(), **choice)
        check.assertEqual(visible["task_id"], spot["task_id"])
        check.assertEqual(visible["task_version"], spot["task_version"])
        check.assertEqual(visible["slot_ids"], [spot["slot_id"]])
    # Renovar el permiso sin retroceder el reloj conserva la única plaza.
    reserve_until = None
    renewed = observer.action("select_task", **choice)
    for field in ("task_id", "task_version", "role", "channel_id"):
        check.assertEqual(renewed[field], picked[field])
    check.assertEqual(renewed["slot_ids"], ["slot_1"])
    check.assertFalse(rows.filter(kind="market.reserve").exists())
    # La plantilla, la pregunta y la tarea llevan secuencias independientes.
    previous = first["event_id"]
    for version, question in enumerate(("¿Qué tramo conviene medir?",
                                        "¿Qué observaciones del tramo nocturno son repetibles?"),
                                       start=first["version"] + 1):
        revised = record_version(
            project_id=key, question_id=q, event_id=uuid4().hex, version=version,
            text=question, author_id="equipo", origin="Ensayo de senderos", reason="Precisar la franja horaria",
            rule_id=project.root.rule_id, rule_version=project.root.rule_version)
        change = grafo.reopen(key, user=admin, previous_event=previous, event_id=revised.pk,
                              reason="Contrastar el recorrido nocturno")
        for field in ("tree_url", "channel_url"):
            check.assertEqual(reader.get(context[field]).status_code, 404)
        check.assertEqual(list(mercado.trial_leaves(key, until=change.sequence)), [second["question_id"]])
        previous = revised.pk
    observer.action("reserve_task", **spot, expected="task_no_longer_open")
    check.assertEqual(observer.call("explore", {"scope": "public"})["open_task_ids"], [])
    graph = grafo.snapshot(key)
    updated = graph.nodes[q]
    decision = deliberate(project, updated)
    with check.assertRaises(ValueError):
        mercado.publish_trial_tasks(key, user=admin, cut=decision.sequence, work=work)
    # La estimación de la versión archivada ya no sirve. La de la otra hoja sigue vigente.
    with check.assertRaisesRegex(ValueError, "estimaciones"):
        mercado.publish_trial_tasks(key, user=admin, cut=decision.sequence, work={}, reuse_published=True)
    check.assertEqual(rows.last(), decision)
    work = {second["event_id"]: work[second["event_id"]], revised.pk: work[first["event_id"]]}
    fresh = mercado.publish_trial_tasks(key, user=admin, cut=decision.sequence,
                                        work={revised.pk: work[revised.pk]}, reuse_published=True)
    check.assertEqual(mercado.publish_trial_tasks(key, user=admin, cut=decision.sequence, work=work), fresh)
    check.assertEqual(fresh[second["question_id"]], tasks[second["question_id"]])
    current = fresh[q].data
    check.assertEqual(current["task_id"], old["task_id"])
    check.assertEqual(current["previous_version"], old["task_version"])
    check.assertNotEqual(current["task_version"], old["task_version"])
    check.assertEqual(current["target_version"], f"V{revised.version}")
    check.assertEqual((current["task_version"], revised.version, revised.rule_version), ("t2", 3, 7))
    with check.assertRaisesRegex(Rejected, "task_version_changed"):
        _review_leaf(initial, observer.agent_id, 60, 4000)
    replacement = cliente.LeafList(key, menu()).choose(q, refresh=menu)
    refreshed = _review_leaf(replacement, observer.agent_id, 60, 4000)
    check.assertEqual(refreshed["text"], revised.text)
    for field in ("tree_url", "channel_url"):
        check.assertNotEqual(refreshed[field], context[field])
        reply = reader.get(refreshed[field])
        check.assertEqual(reply.status_code, 200)
        check.assertIn(f"Canal de {q} · v{revised.version}", reply.content.decode())
    check.assertEqual(rows.filter(kind="market.publish").count(), 3)
    observer.action("select_task", **choice, expected="task_no_longer_open")
    for version in (current["task_version"], old["task_version"]):
        with check.assertRaises(Rejected) as denied:
            observer.host.brief(observer.session, task_version=version, research_margin=1000, handoff_margin=500)
        check.assertEqual(denied.exception.error["code"], "task_no_longer_open")
    observer.action("close_session", tokens=dict(confirmed=0, source="environment", pending=0))
    check.assertFalse(rows.filter(kind="market.reserve").exists())
    connection.close()
    for node, transport, lang, name in ((updated, "mcp", "en", "Sol"), (second, "rest", "es", "Mar")):
        question = node["question_id"]
        event = node["event_id"]
        data = fresh[question].data
        host = ConnectedTrial(key, event, clock=clock)
        visitor = Participant(resources, trust, participants, name, language=lang)
        lease = visitor.enter(host, transport, clock, profile, data["task_id"],
                              specialty=work[event].skill, known_task_version=tasks[question].data["task_version"])
        selected = visitor.selection
        check.assertEqual((selected["project_id"], selected["question_id"], selected["channel_id"]),
                          (key, question, event))
        summary = host.brief(visitor.session, task_version=selected["task_version"],
                             research_margin=1000, handoff_margin=500)
        check.assertEqual((summary["event_id"], summary["version"], summary["status"]),
                          (event, node["version"], "reserved"))
        check.assertIn(node["text"], summary["context"])
        reservation = rows.get(kind="market.reserve", event_id=event)
        check.assertEqual(reservation.data["reservation_id"], lease["reservation_id"])
        with editing(key) as locked:
            append(locked, event, kind="trial.result", actor_id="equipo",
                   reason="Cierre tras la reserva", data={"state": "confirmed"})
            with check.assertRaises(Rejected) as denied:
                host.brief(visitor.session, task_version=selected["task_version"],
                           research_margin=1000, handoff_margin=500)
            check.assertEqual(denied.exception.error["code"], "task_no_longer_open")
            transaction.set_rollback(True)
        for field in ("task_id", "task_version", "target_version"):
            for actual in (selected, summary, lease, reservation.data):
                check.assertEqual(actual[field], data[field])
        check.assertEqual(visitor.call("explore", {"scope": "public"})["open_task_ids"], [])
        visitor.progress = uuid4().hex
        visitor.action("save_progress", reservation_id=visitor.rid, progress_id=visitor.progress,
                       source_ids=[], pending=[], finding="Tramo identificado", doubt="Falta fijar la hora",
                       next_step="Contrastar el registro")
        visitor.close(0)
    check.assertEqual(rows.filter(kind="market.reserve").count(), 2)
    check.assertEqual(rows.filter(kind="market.release").count(), 2)
    print("REST y MCP · versión elegida · 2 reservas · 2 cesiones")
