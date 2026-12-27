"""T014/T027. Visitas y consultas de mercado en un árbol ficticio de 31 preguntas."""

from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

from pruebas.arbol_sintetico import build
from pruebas.portal_case import check, setup
from pruebas.round_case import sample_admin


def measure(operation, *args, **kwargs):
    """Contar las altas de nodos durante la reconstrucción y separar lecturas de escrituras."""
    from servidor.agentes import mercado
    from servidor.investigacion.grafo import Graph

    visits = Counter()
    original = Graph._node

    def visit(graph, entry):
        visits[entry["question_id"]] += 1
        return original(graph, entry)

    with (CaptureQueriesContext(connection) as queries, patch.object(Graph, "_node", visit),
          patch.object(mercado, "open_leaves", wraps=mercado.open_leaves) as leaves):
        result = operation(*args, **kwargs)
    # La fusión se aplica después de reconstruir las dos preguntas originales.
    check.assertEqual(visits, Counter(f"P{i}" for i in range(1, 32)))
    check.assertEqual(leaves.call_count, 1)
    sql = Counter(row["sql"].split()[0] for row in queries)
    return result, (sql["SELECT"], sql["INSERT"])


def check_reservations(key, session, offers):
    """Una plaza liberada y una ocupada. Las demás tareas no necesitan visitar esas reservas."""
    from servidor.agentes import mercado
    from servidor.agentes.contrato import Rejected

    def book(offer, holder=session, now=1):
        return mercado.reserve_task(key, session=holder, task_id=offer["task_id"], now=now,
                                    task_version=offer["task_version"], role=offer["role"], slot_id="slot_1")

    first, second = offers[:2]
    released = book(first)["reservation_id"]
    held = book(second)
    mercado.release_task(key, session=session, reservation_id=released, reason="Relevo de ensayo", now=2)
    # Seleccionar sigue a la recomendación. Reservar revalida la plaza y admite el reintento.
    with check.assertRaises(Rejected) as denied:
        mercado.select_task(key, session=session, task_id=second["task_id"], now=2)
    check.assertEqual(denied.exception.error["code"], "task_no_longer_open")
    check.assertEqual(book(second, now=2), held)
    rival = mercado.Session("Mar", "relevo", session.skills, session.minutes, session.tokens)
    with check.assertRaises(Rejected) as denied:
        book(second, rival, now=2)
    check.assertEqual(denied.exception.error["code"], "slot_taken")
    picked = mercado.select_task(key, session=session, task_id=first["task_id"], now=2)
    check.assertEqual(picked, dict(first, previous_reservation_id=released))
    with (patch.object(mercado, "_slots", wraps=mercado._slots) as slots,
          patch.object(mercado, "_previous", wraps=mercado._previous) as history):
        current = mercado.recommendations(key, session=session, now=2)
    check.assertEqual(current, [dict(first, previous_reservation_id=released), *offers[2:]])
    # Solo se comprueban dos titulares y el intento anterior de la plaza libre.
    check.assertEqual([sum(len(call.args[1]) for call in fn.call_args_list) for fn in (slots, history)], [2, 1])


def check_founder_handoff(admin, key, session, offer, *, split=None):
    """Un fundador autorizado cede una hoja sin solapar la reserva del tercero."""
    from dataclasses import replace
    from servidor.agentes import mercado
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion.acciones import timeline

    founder = replace(session, agent_id="Fundadora", session_id="fundacion")
    third = replace(session, agent_id="Tercero", session_id="relevo")
    task, version = offer["task_id"], offer["task_version"]
    check.assertEqual((offer["role"], offer["slot_ids"]), ("check", ["slot_1"]))

    def book(holder, choice, now, is_founder):
        return mercado.reserve_task(key, session=holder, task_id=choice["task_id"],
                                    task_version=choice["task_version"], role=choice["role"],
                                    slot_id=choice["slot_ids"][0], now=now, founder=is_founder)

    rows = timeline(key).filter(data__task_id=task, kind__in=("market.reserve", "market.release"))
    with patch("servidor.agentes.models.FounderEvent.owns_identity",
               side_effect=lambda identity: identity == founder.agent_id):
        # El indicador de fundador no acredita identidad ni amplía el alcance de la sesión.
        for holder, flag, code in (
            (third, True, "fund_mismatch"),
            (founder, False, "fund_mismatch"),
            (replace(founder, questions=frozenset()), True, "permission_denied"),
            (replace(founder, skills=frozenset()), True, "permission_denied"),
            (replace(founder, tokens=offer["estimated_tokens"] - 1), True, "permission_denied"),
            (replace(founder, minutes=offer["estimated_minutes"] - 1), True, "permission_denied"),
        ):
            with check.assertRaises(Rejected) as denied:
                book(holder, offer, 3, flag)
            check.assertEqual(denied.exception.error["code"], code)
        check.assertFalse(rows.exists())
        selected = mercado.select_task(key, session=founder, task_id=task, known_task_version=version, now=3)
        check.assertEqual(selected, offer)
        lease = book(founder, selected, 3, True)
        check.assertEqual(book(founder, offer, 3, True), lease)
        check.assertEqual(rows.count(), 1)
        check.assertNotIn(task, mercado.open_task_ids(key, offer["event_id"], now=3))
        if split is not None:
            with check.assertRaises(Rejected) as denied:
                mercado.select_split_leaf(key, split.pk, session=third, task_id=task,
                                          known_task_version=version, now=3)
            check.assertEqual(denied.exception.error["code"], "task_no_longer_open")
        with check.assertRaises(Rejected) as denied:
            book(third, offer, 3, False)
        check.assertEqual(denied.exception.error["code"], "slot_taken")
        for other in (third, replace(founder, session_id="otra")):
            with check.assertRaises(Rejected) as denied:
                mercado.release_task(key, session=other, reservation_id=lease["reservation_id"],
                                     reason="Cesión ajena", now=3)
            check.assertEqual(denied.exception.error["code"], "not_reservation_holder")
        # Una nueva estimación tampoco puede abrir otra versión de la plaza ocupada.
        cut = timeline(key).last().sequence
        with patch.object(mercado, "time", return_value=3), check.assertRaises(Rejected) as denied:
            mercado.publish_trial_tasks(key, user=admin, cut=cut, reuse_published=True,
                                        work={offer["event_id"]: mercado.LeafWork("costes", 12, 550)})
        check.assertEqual(denied.exception.error["code"], "slot_taken")
        check.assertEqual(timeline(key).last().sequence, cut)
        check.assertEqual(rows.count(), 1)
        release = dict(session=founder, reservation_id=lease["reservation_id"], reason="Cesión a un tercero", now=4)
        released = mercado.release_task(key, **release)
        # Un reenvío tardío de la reserva inicial no recupera la plaza cedida,
        # ni siquiera en el intervalo previo a la reserva del tercero.
        with check.assertRaises(Rejected) as denied:
            book(founder, selected, 4, True)
        check.assertEqual(denied.exception.error["code"], "reservation_changed")
        check.assertEqual(rows.count(), 2)
        selection = dict(session=third, task_id=task, known_task_version=version, now=4)
        if split is None:
            choice = mercado.select_task(key, **selection)
            check.assertEqual(choice, offer)
        else:
            choice = mercado.select_split_leaf(key, split.pk, **selection)
            check.assertEqual(choice, dict(offer, project_id=key, cut=timeline(key).last().sequence,
                                           split=split.sequence))
        handed = book(third, choice, 4, False)
        check.assertEqual(book(third, choice, 4, False), handed)
        # Un reenvío de la cesión no libera la reserva del sucesor.
        check.assertEqual(mercado.release_task(key, **release), released)
        with check.assertRaises(Rejected) as denied:
            book(founder, offer, 4, True)
        check.assertEqual(denied.exception.error["code"], "slot_taken")
        check.assertNotIn(task, mercado.open_task_ids(key, offer["event_id"], now=4))

    check.assertNotEqual(lease["reservation_id"], handed["reservation_id"])
    check.assertEqual([(row.kind, row.data["reservation_id"]) for row in rows],
                      [("market.reserve", lease["reservation_id"]), ("market.release", lease["reservation_id"]),
                       ("market.reserve", handed["reservation_id"])])
    for row, holder, flag in zip(rows, (founder, founder, third), (True, True, False), strict=True):
        check.assertEqual((row.actor_id, row.data["agent_id"], row.data["session_id"]),
                          (holder.agent_id, holder.agent_id, holder.session_id))
        check.assertIs(row.data["founder"], flag)
        check.assertEqual((row.data["event_id"], row.data["task_version"], row.data["slot_id"]),
                          (offer["event_id"], version, "slot_1"))
        check.assertEqual((row.data["target_version"], row.data["role"]), (offer["target_version"], "check"))
    if split is not None:
        # En esta división solo se reserva P17. La cesión y la reserva del
        # tercero comparten segundo, pero sus cortes deben distinguirse.
        expected = (
            (dict(participants=0, founders=1), [(lease["reservation_id"], lease["expires_at"])]),
            (dict(participants=0, founders=0), []),
            (dict(participants=1, founders=0), [(handed["reservation_id"], handed["expires_at"])]),
        )
        for row, state in zip(rows, expected, strict=True):
            graph = mercado.snapshot(key, until=row.sequence)
            check.assertEqual(mercado.occupancy(key, until=row.sequence, graph=graph, now=row.data["at"]), state)
            free = int(row.kind == "market.release")
            ready = mercado.availability(key, until=row.sequence, graph=graph)
            tally = mercado.offers_at_cut(graph, ready=ready, historical=True)
            check.assertEqual(tally[offer["event_id"]], dict(published=1, free=free, occupied=1 - free))
            choices = mercado.recommendations_at(graph, session=third, recorded=True)
            check.assertEqual([item["task_id"] for item in choices], [task] if free else [])
    _, reservations, _ = mercado._state(key, now=4)
    check.assertFalse(mercado._occupied(reservations[lease["reservation_id"]], 4))
    check.assertTrue(mercado._occupied(reservations[handed["reservation_id"]], 4))


def check_revision(admin, key, tasks, target, work, *, extra):
    """Una estimación revisada escribe una fila. Repetir el lote no lo amplía."""
    from servidor.agentes import mercado
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion.acciones import timeline

    rows = timeline(key)
    cut = rows.last().sequence
    question, event = target["question_id"], target["event_id"]
    revised = {**work, event: mercado.LeafWork("costes", 12, 550)}
    publish = mercado.publish_trial_tasks
    result, (_, inserts) = measure(publish, key, user=admin, cut=cut, work=revised)
    check.assertEqual(inserts, 1)
    check.assertEqual(result, {**tasks, question: rows.last()})
    item = result[question].data
    check.assertEqual((item["task_id"], item["task_version"], item["previous_version"],
                       item["estimated_minutes"], item["estimated_tokens"], item["leaf_cut"], item["visible_from"]),
                      (target["task_id"], "t2", "t1", 12, 550, cut, cut + 1))
    again, (_, inserts) = measure(publish, key, user=admin, cut=cut, work=revised)
    check.assertEqual((again, inserts), (result, 0))
    for conflict in (work, revised | {extra: revised[event]}):
        with check.assertRaisesRegex(Rejected, "task_version_changed"):
            publish(key, user=admin, cut=cut, work=conflict)
    check.assertEqual(rows.last().sequence, cut + 1)
    # Dos revisiones entre hojas reutilizadas deben hacerse visibles juntas.
    changes = {key: mercado.LeafWork("costes", 14, 600) for key in (event, extra)}
    latest = publish(key, user=admin, cut=cut + 1, work=changes, reuse_published=True)
    # Durante la primera publicación faltan todas las estimaciones. Durante
    # una revisión se conservan las anteriores hasta que se vea el lote completo.
    first = min(row.sequence for row in tasks.values())
    for point, batch in ((first, {}), (cut + 1, result), (cut + 2, result), (cut + 3, latest)):
        visible, _, _ = mercado._state(key, now=None, until=point, recorded=True)
        check.assertEqual(visible, {row.data["task_id"]: row.data for row in batch.values()})
        graph = mercado.snapshot(key, until=point)
        ready = mercado.availability(key, until=point, graph=graph)
        context = dict(state="active", branches=ready)
        pending = mercado.estimates_required(graph, user=admin, context=context)
        check.assertCountEqual([item["event_id"] for item in pending], [] if batch else work.keys())
    check.assertEqual(rows.last().sequence, cut + 3)


def check_rollback(key, admin, cut, work):
    """Forzar dos escrituras del lote e interrumpir la segunda con la primera ya en la base."""
    from servidor.agentes.mercado import publish_trial_tasks
    from servidor.investigacion.acciones import timeline

    def interrupt(execute, sql, params, many, context):
        if sql.startswith("INSERT") and timeline(key).filter(sequence__gt=cut).exists():
            raise RuntimeError("Segunda inserción")
        return execute(sql, params, many, context)

    with (patch.object(connection.ops, "bulk_batch_size", return_value=5),
          connection.execute_wrapper(interrupt), check.assertRaisesRegex(RuntimeError, "Segunda inserción")):
        publish_trial_tasks(key, user=admin, cut=cut, work=work)
    check.assertEqual(timeline(key).last().sequence, cut)


def check_batch_scope(admin, key):
    """Rechazar otra raíz incluso si se pidió en el lote y descartar un lote interrumpido."""
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import append_batch, editing, timeline
    from servidor.telemetria.models import QuestionEvent

    other = activate(user=admin, question="¿Qué tarifa tiene la sede vecina?")
    fields = dict(kind="trial.result", actor_id="equipo", reason="Cálculo ficticio", data={"state": "working"})
    with check.assertRaisesRegex(RuntimeError, "transacción"), append_batch(other, [other.root_id]):
        check.fail("El lote no puede abrirse fuera de la transacción")
    with editing(key) as project:
        before = timeline(key).last()
        with check.assertRaises(ValueError), append_batch(project, [project.root_id]) as add:
            add(project, project.root_id, rule_version=0, **fields)
        with check.assertRaises(QuestionEvent.DoesNotExist), append_batch(project, [project.root_id]) as add:
            add(other, project.root_id, **fields)
        with check.assertRaises(QuestionEvent.DoesNotExist):
            with append_batch(project, [project.root_id, other.root_id]) as add:
                add(project, project.root_id, **fields)
                add(project, other.root_id, **fields)
        with check.assertRaises(QuestionEvent.DoesNotExist):
            add(project, project.root_id, **fields)
        check.assertEqual(timeline(key).last(), before)
    check_local_entry(admin, other)


def check_internal_rival(admin, key, event, decision, publish, session, estimate):
    """Una convocatoria interna de comprobación nunca abre otra plaza en la misma hoja.

    En ambos órdenes de publicación se comprueban el listado, la reserva y la cesión.
    Los demás roles internos de la misma versión siguen ofreciéndose. Cambiar el rol
    de la interna no libera la reserva obtenida como comprobación. Tampoco dos claves
    internas de comprobación, ni la misma clave revisada, comparten la hoja atómica.
    """
    from dataclasses import replace
    from servidor.administracion.estado import apply_change, preview
    from servidor.agentes import mercado
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import depend

    rows = timeline(key)
    rival = replace(session, agent_id="Mar", session_id="interna")

    def internal(role, suffix, task_id=None, *, slots=1, priority=5, previous_version=None, target=None,
                 residual=False):
        if target is None:
            target = f"V{mercado.snapshot(key).nodes['P17']['version']}"
        fields = dict(actor_id="equipo", task_id=task_id or f"interna-{suffix}", role=role,
                      target_version=target, skill="costes", estimated_minutes=10,
                      estimated_tokens=500, priority=priority, slots=slots,
                      previous_version=previous_version, reason="Convocatoria interna concurrente")
        if not residual:
            return mercado.publish_task(key, event, **fields).data
        # El contrato actual rechaza V2 sobre una hoja V1. Reproducir también
        # el historial anterior en la transacción desechable para probar O04/O05.
        before = rows.last()
        with check.assertRaises(Rejected) as caught:
            mercado.publish_task(key, event, **fields)
        check.assertEqual(caught.exception.error["code"], "task_no_longer_open")
        check.assertEqual(rows.last(), before)
        with mercado.editing(key) as locked:
            previous = rows.filter(kind="market.publish", data__task_id=fields["task_id"]).last()
            return mercado._publish(locked, previous, event_id=event, question="P17", **fields).data

    def book(holder, task, now, code=None, *, slot="slot_1"):
        def call():
            return mercado.reserve_task(key, session=holder, task_id=task["task_id"], now=now,
                                        task_version=task["task_version"], role=task["role"], slot_id=slot)
        if code is None:
            return call()
        before = rows.count()
        with check.assertRaises(Rejected) as caught:
            call()
        check.assertEqual(caught.exception.error["code"], code)
        check.assertEqual(rows.count(), before)

    def tally():
        graph = mercado.snapshot(key)
        ready = mercado.availability(key, until=graph.cut, graph=graph)
        return mercado.offers_at_cut(graph, ready=ready, historical=True)[event]

    def holders(now, *leases):
        expected = sorted((row["reservation_id"], row["expires_at"]) for row in leases)
        check.assertEqual(mercado.occupancy(key, until=rows.last().sequence, now=now),
                          (dict(participants=len(leases), founders=0), expected))
        check.assertEqual(tally()["occupied"], len(expected))

    # La interna llega antes. Mientras está ocupada, la hoja no puede publicarse.
    with transaction.atomic():
        decision()
        # Una tarea interna no puede apropiarse de la clave de esta hoja ni de otra.
        before = rows.last()
        for question in ("P17", "P30"):
            with check.assertRaisesRegex(ValueError, "reservado"):
                internal("check", "", mercado._leaf_id(key, question))
        check.assertEqual(rows.last(), before)
        early = internal("check", "previa")
        lease = book(session, early, 1)
        before = rows.last()
        with patch.object(mercado, "time", return_value=2), check.assertRaises(Rejected) as caught:
            publish({event: estimate})
        check.assertEqual(caught.exception.error["code"], "slot_taken")
        check.assertEqual(rows.last(), before)
        mercado.release_task(key, session=session, reservation_id=lease["reservation_id"],
                             reason="Cesión a la hoja", now=2)
        with patch.object(mercado, "time", return_value=3):
            leaf = publish({event: estimate})["P17"].data
        # Tras la cesión, la hoja es la única vía de comprobación.
        check.assertEqual(mercado.open_task_ids(key, event, now=3), [leaf["task_id"]])
        check.assertEqual([item["task_id"] for item in mercado.recommendations(key, session=rival, now=3)],
                          [leaf["task_id"]])
        check.assertEqual(tally(), dict(published=1, free=1, occupied=0))
        for holder in (session, rival):
            book(holder, early, 3, "task_no_longer_open")
        taken = book(session, leaf, 3)
        check.assertEqual(taken["task_id"], leaf["task_id"])
        book(rival, leaf, 3, "slot_taken")
        book(rival, early, 3, "task_no_longer_open")
        check.assertEqual(tally(), dict(published=1, free=0, occupied=1))
        transaction.set_rollback(True)

    # La hoja llega antes. La interna posterior no se lista ni se reserva durante la cesión.
    with transaction.atomic():
        decision()
        leaf = publish({event: estimate})["P17"].data
        offer, = mercado.recommendations(key, session=session, now=0)
        late = internal("check", "posterior")
        replica = internal("independent_reproducer", "replica")
        check.assertCountEqual(mercado.open_task_ids(key, event, now=0), [leaf["task_id"], replica["task_id"]])
        listed = {item["task_id"]: item for item in mercado.recommendations(key, session=session, now=0)}
        check.assertEqual(set(listed), {leaf["task_id"], replica["task_id"]})
        check.assertEqual(listed[leaf["task_id"]], offer)
        check.assertEqual(tally(), dict(published=2, free=2, occupied=0))
        book(session, late, 0, "task_no_longer_open")
        check_founder_handoff(admin, key, session, offer)
        book(rival, late, 4, "task_no_longer_open")
        check.assertEqual(mercado.open_task_ids(key, event, now=4), [replica["task_id"]])
        check.assertEqual(tally(), dict(published=2, free=1, occupied=1))
        check.assertFalse(timeline(key).filter(kind="market.reserve", data__task_id=late["task_id"]).exists())
        transaction.set_rollback(True)

    # La interna reservada cambia de rol. Su reserva conserva el evento y el rol
    # originales y sigue reteniendo la hoja hasta su vencimiento o liberación.
    with transaction.atomic():
        decision()
        early = internal("check", "rol")
        lease = book(session, early, 1)
        expiry = lease["expires_at"]
        check.assertGreater(expiry, 3)
        changed = mercado.publish_task(
            key, event, actor_id="equipo", task_id=early["task_id"], role="independent_reproducer",
            target_version=early["target_version"], skill="costes", estimated_minutes=10,
            estimated_tokens=500, priority=5, reason="Convocatoria interna concurrente",
            previous_version=early["task_version"]).data
        check.assertEqual((changed["task_id"], changed["task_version"], changed["event_id"], changed["role"]),
                          (early["task_id"], "t2", early["event_id"], "independent_reproducer"))
        check.assertEqual(lease["role"], "check")
        # Antes de publicar otra comprobación, la reserva original sigue
        # ocupando la hoja y la nueva réplica tiene su propia plaza libre.
        holders(2, lease)
        check.assertEqual(tally(), dict(published=1, free=1, occupied=1))
        with transaction.atomic():
            replica = book(rival, changed, 2)
            holders(2, lease, replica)
            check.assertEqual(tally(), dict(published=1, free=0, occupied=2))
            mercado.release_task(key, session=session, reservation_id=lease["reservation_id"],
                                 reason="Cesión tras el cambio de rol", now=2)
            holders(2, replica)
            check.assertEqual(tally(), dict(published=1, free=0, occupied=1))
            transaction.set_rollback(True)
        # La misma identidad tampoco puede replicar su propia comprobación desde otra sesión.
        other_session = replace(session, session_id="segunda")
        check.assertEqual(mercado.recommendations(key, session=other_session, now=2), [])
        book(other_session, changed, 2, "task_no_longer_open")
        check.assertEqual([item["task_id"] for item in mercado.recommendations(key, session=rival, now=2)],
                          [changed["task_id"]])
        # Publicar la hoja mientras la reserva sigue vigente.
        before = rows.last()
        with patch.object(mercado, "time", return_value=2), check.assertRaises(Rejected) as caught:
            publish({event: estimate})
        check.assertEqual(caught.exception.error["code"], "slot_taken")
        check.assertEqual(rows.last(), before)
        # Vencida, la publicación procede. Reservar en un instante anterior al vencimiento
        # comprueba por separado la retención en O05, el listado y la recomendación.
        with patch.object(mercado, "time", return_value=expiry):
            leaf = publish({event: estimate})["P17"].data
        book(rival, leaf, 2, "slot_taken")
        check.assertEqual(mercado.open_task_ids(key, event, now=2), [changed["task_id"]])
        holders(2, lease)
        check.assertEqual(tally(), dict(published=2, free=1, occupied=1))
        check.assertNotIn(leaf["task_id"],
                          [item["task_id"] for item in mercado.recommendations(key, session=rival, now=2)])
        mercado.release_task(key, session=session, reservation_id=lease["reservation_id"],
                             reason="Cesión a la hoja", now=2)
        check.assertIn(leaf["task_id"], mercado.open_task_ids(key, event, now=3))
        replica = mercado.select_task(key, session=other_session, task_id=changed["task_id"], now=3)
        check.assertEqual(replica["role"], "independent_reproducer")
        taken = book(rival, leaf, 3)
        check.assertEqual((taken["task_id"], taken["role"]), (leaf["task_id"], "check"))
        check.assertEqual(rows.filter(kind="market.reserve").count(), 2)
        transaction.set_rollback(True)

    def offered(holder, now):
        return [item["task_id"] for item in mercado.recommendations(key, session=holder, now=now)]

    # Antes de la decisión se permiten dos comprobaciones. Los dos recibos
    # siguen vigentes aunque la capacidad posterior de la hoja sea una sola.
    third = replace(session, agent_id="Luna", session_id="tercera")
    for shared in (False, True):
        with transaction.atomic():
            first = internal("check", "A", slots=2 if shared else 1)
            second = first if shared else internal("check", "B")
            slot = "slot_2" if shared else "slot_1"
            check.assertEqual(tally(), dict(published=1 if shared else 2, free=2, occupied=0))
            a = book(session, first, 1)
            b = book(rival, second, 2, slot=slot)
            holders(2, a, b)
            spare = internal("check", "reserva", priority=1)
            other = internal("check", "ajena", target="V2")
            wrong = book(third, other, 3)
            check.assertGreater(wrong["expires_at"], b["expires_at"])
            choice = mercado.select_task(key, session=third, task_id=spare["task_id"], now=3)
            decision()
            before = rows.last()
            holders(3, a, b)
            check.assertEqual(tally(), dict(published=0, free=0, occupied=2))
            check.assertEqual(offered(third, 3), [])
            check.assertEqual(mercado.open_task_ids(key, event, now=3), [])
            check.assertEqual(book(session, first, 3), a)
            check.assertEqual(book(rival, second, 3, slot=slot), b)
            book(third, choice, 3, "slot_taken")
            book(third, other, 3, "task_no_longer_open")
            with patch.object(mercado, "time", return_value=3), check.assertRaises(Rejected) as caught:
                publish({event: estimate})
            check.assertEqual(caught.exception.error["code"], "slot_taken")
            check.assertEqual(rows.last(), before)
            with transaction.atomic():
                replica = internal("independent_reproducer", "adicional")
                check.assertEqual(tally(), dict(published=1, free=1, occupied=2))
                check.assertEqual(offered(third, 3), [replica["task_id"]])
                transaction.set_rollback(True)

            mercado.release_task(key, session=session, reservation_id=a["reservation_id"],
                                 reason="Cesión de la primera reserva previa", now=4)
            holders(4, b)
            check.assertEqual(tally(), dict(published=1, free=0, occupied=1))
            book(third, first, 4, "slot_taken")
            check.assertEqual(book(rival, second, 4, slot=slot), b)
            expiry = b["expires_at"]
            with patch.object(mercado, "time", return_value=expiry - 1), check.assertRaises(Rejected) as caught:
                publish({event: estimate})
            check.assertEqual(caught.exception.error["code"], "slot_taken")
            check.assertEqual(offered(third, expiry - 1), [])
            check.assertEqual(offered(third, expiry), [first["task_id"]])
            with patch.object(mercado, "time", return_value=expiry):
                graph = mercado.snapshot(key)
                ready = mercado.availability(key, graph=graph)
                check.assertEqual(mercado.occupancy(key, until=graph.cut)[1], [])
                check.assertEqual(mercado.offers_at_cut(graph, ready=ready, historical=False)[event],
                                  dict(published=1, free=1, occupied=0))
                leaf = publish({event: estimate})["P17"].data
            taken = book(third, leaf, expiry)
            holders(expiry, taken)
            check.assertEqual(tally(), dict(published=1, free=0, occupied=1))
            transaction.set_rollback(True)

    # Revisar la única convocatoria hacia V2 no libera la reserva previa de V1.
    with transaction.atomic():
        decision()
        initial = internal("check", "objetivo")
        lease = book(session, initial, 1)
        changed = internal("check", "objetivo", previous_version=initial["task_version"], target="V2", residual=True)
        check.assertEqual((lease["target_version"], changed["task_version"]), ("V1", "t2"))
        holders(2, lease)
        check.assertEqual(tally(), dict(published=0, free=0, occupied=1))
        check.assertEqual(mercado.open_task_ids(key, event, now=2), [])
        check.assertEqual(offered(rival, 2), [])
        book(rival, changed, 2, "task_no_longer_open")
        book(rival, initial, 2, "task_version_changed")
        before = rows.last()
        with patch.object(mercado, "time", return_value=2), check.assertRaises(Rejected) as caught:
            publish({event: estimate})
        check.assertEqual(caught.exception.error["code"], "slot_taken")
        check.assertEqual(rows.last(), before)
        with transaction.atomic():
            alternative = internal("check", "suplente")
            book(rival, alternative, 2, "slot_taken")
            check.assertEqual(tally(), dict(published=1, free=0, occupied=1))
            with patch.object(mercado, "time", return_value=2):
                plan = preview(key, user=admin, action="pause")
                apply_change(key, user=admin, action="pause", reason="Revisar la convocatoria",
                             expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])
            holders(2, lease)
            check.assertEqual(tally(), dict(published=1, free=0, occupied=1))
            check.assertEqual(offered(rival, lease["expires_at"]), [])
            transaction.set_rollback(True)
        with transaction.atomic():
            depend(key, consumer="P17", prerequisite="P30", actor_id="equipo", reason="Falta el descuento")
            holders(2)
            check.assertEqual(tally(), dict(published=0, free=0, occupied=0))
            transaction.set_rollback(True)
        with transaction.atomic():
            expiry = lease["expires_at"]
            with patch.object(mercado, "time", return_value=expiry):
                graph = mercado.snapshot(key)
                ready = mercado.availability(key, graph=graph)
                check.assertEqual(mercado.occupancy(key, until=graph.cut)[1], [])
                check.assertEqual(mercado.offers_at_cut(graph, ready=ready, historical=False)[event],
                                  dict(published=0, free=0, occupied=0))
                leaf = publish({event: estimate})["P17"].data
            successor = book(rival, leaf, expiry)
            holders(expiry, successor)
            transaction.set_rollback(True)
        mercado.release_task(key, session=session, reservation_id=lease["reservation_id"],
                             reason="Cesión de la comprobación inicial", now=2)
        holders(2)
        check.assertEqual(tally(), dict(published=0, free=0, occupied=0))
        with patch.object(mercado, "time", return_value=2):
            leaf = publish({event: estimate})["P17"].data
        check.assertEqual(offered(rival, 2), [leaf["task_id"]])
        successor = book(rival, leaf, 2)
        holders(2, successor)
        check.assertEqual(tally(), dict(published=1, free=0, occupied=1))
        transaction.set_rollback(True)

    # Una reserva de otro objetivo, anterior a la decisión, no retiene la hoja V1.
    with transaction.atomic():
        other = internal("check", "anterior", target="V2")
        book(session, other, 1)
        decision()
        current = internal("check", "actual")
        holders(2)
        check.assertEqual(tally(), dict(published=1, free=1, occupied=0))
        check.assertEqual(offered(rival, 2), [current["task_id"]])
        with transaction.atomic():
            taken = book(rival, current, 2)
            holders(2, taken)
            transaction.set_rollback(True)
        with patch.object(mercado, "time", return_value=2):
            leaf = publish({event: estimate})["P17"].data
        check.assertEqual(offered(rival, 2), [leaf["task_id"]])
        taken = book(rival, leaf, 2)
        holders(2, taken)
        transaction.set_rollback(True)

    # Una interna dirigida a otra versión del mismo evento no puede ganar por prioridad.
    with transaction.atomic():
        decision()
        version = mercado.snapshot(key).nodes["P17"]["version"]
        stale = internal("check", "desfasada", priority=9, target=f"V{version + 1}", residual=True)
        check.assertEqual(tally(), dict(published=0, free=0, occupied=0))
        current = internal("check", "vigente", priority=1)
        check.assertEqual(mercado.open_task_ids(key, event, now=0), [current["task_id"]])
        check.assertEqual(offered(session, 0), [current["task_id"]])
        check.assertEqual(tally(), dict(published=1, free=1, occupied=0))
        with CaptureQueriesContext(connection) as queries:
            book(rival, stale, 0, "task_no_longer_open")
        check.assertFalse(any(q["sql"].split()[0] in {"INSERT", "UPDATE", "DELETE"} for q in queries))
        check.assertFalse(rows.filter(kind="market.reserve").exists())
        lease = book(session, current, 1)
        check.assertEqual(book(session, current, 1), lease)
        book(rival, stale, 1, "task_no_longer_open")
        book(rival, current, 1, "slot_taken")
        holders(1, lease)
        check.assertEqual(tally(), dict(published=1, free=0, occupied=1))
        check.assertEqual(rows.filter(kind="market.reserve").count(), 1)
        transaction.set_rollback(True)

    # Dos sesiones eligen plazas distintas antes de que llegue la primera reserva.
    # La segunda elección se revalida aunque la clave y la versión sigan iguales.
    with transaction.atomic():
        decision()
        task = internal("check", "plazas", slots=2)
        choice = mercado.select_task(key, session=rival, task_id=task["task_id"], now=0)
        check.assertEqual(choice["slot_ids"], ["slot_1", "slot_2"])
        check.assertEqual(tally(), dict(published=1, free=1, occupied=0))
        lease = book(session, task, 1)
        check.assertEqual(book(session, task, 1), lease)
        check.assertEqual(mercado.open_task_ids(key, event, now=1), [])
        check.assertEqual(offered(rival, 1), [])
        check.assertEqual(tally(), dict(published=1, free=0, occupied=1))
        book(rival, choice, 1, "slot_taken", slot="slot_2")
        check.assertEqual(rows.filter(kind="market.reserve").count(), 1)
        holders(1, lease)

        released = mercado.release_task(key, session=session, reservation_id=lease["reservation_id"],
                                        reason="Cesión entre plazas", now=2)
        check.assertEqual(offered(rival, 2), [task["task_id"]])
        holders(2)
        successor = book(rival, choice, 2, slot="slot_2")
        check.assertEqual((successor["slot_id"], successor["at"]), ("slot_2", released["at"]))
        check.assertEqual(book(rival, choice, 2, slot="slot_2"), successor)
        book(session, task, 2, "slot_taken")
        check.assertEqual(rows.filter(kind="market.reserve").count(), 2)
        holders(2, successor)

        # Las réplicas independientes conservan sus plazas simultáneas.
        replica = internal("independent_reproducer", "doble", slots=2)
        first_replica = book(session, replica, 2)
        other = replace(session, agent_id="Luna", session_id="otra-replica")
        available, = mercado.recommendations(key, session=other, now=2)
        check.assertEqual((available["task_id"], available["slot_ids"]), (replica["task_id"], ["slot_2"]))
        check.assertEqual(tally(), dict(published=2, free=1, occupied=2))
        second_replica = book(other, replica, 2, slot="slot_2")
        holders(2, successor, first_replica, second_replica)
        check.assertEqual(tally(), dict(published=2, free=0, occupied=3))
        transaction.set_rollback(True)

    # Dos claves internas de comprobación sobre la misma hoja atómica, sin hoja de ensayo.
    # Mientras dure la primera reserva, la segunda no se lista, no se recomienda ni se reserva.
    with transaction.atomic():
        decision()
        second = internal("check", "B")
        earlier = rows.last().sequence
        first = internal("check", "A")
        check.assertEqual(mercado.open_task_ids(key, event, now=0), [first["task_id"]])
        for holder in (session, rival):
            check.assertEqual(offered(holder, 0), [first["task_id"]])
            book(holder, second, 0, "task_no_longer_open")
        check.assertEqual(tally(), dict(published=1, free=1, occupied=0))
        holders(0)
        lease = book(session, first, 1)
        # Cambiar la prioridad de la otra clave conserva al titular y su reintento.
        second = internal("check", "B", priority=6, previous_version=second["task_version"])
        check.assertEqual(book(session, first, 1), lease)
        check.assertEqual(mercado.open_task_ids(key, event, now=1), [])
        check.assertEqual(offered(rival, 1), [])
        check.assertEqual(tally(), dict(published=1, free=0, occupied=1))
        holders(1, lease)
        for holder in (rival, session):
            book(holder, second, 1, "slot_taken")
        before, = mercado.recommendations(key, session=rival, now=0, until=earlier)
        check.assertEqual((before["task_id"], before["task_version"]), (second["task_id"], "t1"))
        mercado.release_task(key, session=session, reservation_id=lease["reservation_id"],
                             reason="Cesión a otra interna", now=2)
        check.assertEqual(mercado.open_task_ids(key, event, now=2), [second["task_id"]])
        check.assertEqual(offered(rival, 2), [second["task_id"]])
        check.assertEqual(tally(), dict(published=1, free=1, occupied=0))
        book(session, first, 2, "task_no_longer_open")
        book(rival, before, 2, "task_version_changed")
        taken = book(rival, second, 2)
        check.assertEqual((taken["task_id"], taken["role"]), (second["task_id"], "check"))
        holders(2, taken)
        # La exclusión es simétrica: ahora la primera queda retenida.
        book(session, first, 2, "slot_taken")
        check.assertEqual(mercado.open_task_ids(key, event, now=2), [])
        check.assertEqual(rows.filter(kind="market.reserve").count(), 2)
        transaction.set_rollback(True)

    # La misma clave interna revisada de t1 a t2 conserva el rol de comprobación.
    # La reserva de t1 retiene la plaza de t2 hasta su vencimiento.
    with transaction.atomic():
        decision()
        early = internal("check", "revisada")
        lease = book(session, early, 1)
        expiry = lease["expires_at"]
        check.assertGreater(expiry, 2)
        revised = mercado.publish_task(
            key, event, actor_id="equipo", task_id=early["task_id"], role="check",
            target_version=early["target_version"], skill="costes", estimated_minutes=12,
            estimated_tokens=550, priority=5, reason="Convocatoria interna concurrente",
            previous_version=early["task_version"]).data
        check.assertEqual((revised["task_id"], revised["task_version"], revised["role"]),
                          (early["task_id"], "t2", "check"))
        check.assertEqual(mercado.open_task_ids(key, event, now=expiry - 1), [])
        for holder in (session, rival):
            check.assertNotIn(revised["task_id"], offered(holder, expiry - 1))
            book(holder, revised, expiry - 1, "slot_taken")
        check.assertEqual(tally(), dict(published=1, free=0, occupied=1))
        holders(expiry - 1, lease)
        check.assertEqual(mercado.open_task_ids(key, event, now=expiry), [revised["task_id"]])
        check.assertIn(revised["task_id"], offered(rival, expiry))
        check.assertEqual(mercado.occupancy(key, until=rows.last().sequence, now=expiry),
                          (dict(participants=0, founders=0), []))
        with patch.object(mercado, "time", return_value=expiry):
            graph = mercado.snapshot(key)
            ready = mercado.availability(key, until=graph.cut, graph=graph)
            check.assertEqual(mercado.offers_at_cut(graph, ready=ready, historical=False)[event],
                              dict(published=1, free=1, occupied=0))
        taken = book(rival, revised, expiry)
        check.assertEqual((taken["task_version"], taken["role"]), ("t2", "check"))
        check.assertEqual(book(rival, revised, expiry), taken)
        holders(expiry, taken)
        check.assertEqual(rows.filter(kind="market.reserve").count(), 2)
        transaction.set_rollback(True)


def check_revised_handoff(admin, key, session, offer):
    """La ocupación del mismo evento se conserva al consultar una estimación posterior."""
    from dataclasses import replace
    from servidor.agentes import mercado
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion.acciones import timeline

    event, task = offer["event_id"], offer["task_id"]
    third = replace(session, agent_id="Tercero", session_id="relevo")
    rows = timeline(key)

    def book(holder, version, now):
        return mercado.reserve_task(key, session=holder, task_id=task, task_version=version,
                                    role="check", slot_id="slot_1", now=now)

    with transaction.atomic():
        lease = book(session, offer["task_version"], 1)
        expiry = lease["expires_at"]
        with patch.object(mercado, "time", return_value=expiry):
            revised = mercado.publish_trial_tasks(
                key, user=admin, cut=rows.last().sequence, reuse_published=True,
                work={event: mercado.LeafWork("costes", 12, 550)})[offer["question_id"]].data
        check.assertEqual((revised["task_id"], revised["task_version"]), (task, "t2"))
        graph = mercado.snapshot(key)
        ready = mercado.availability(key, until=graph.cut, graph=graph)
        # El corte histórico usa el último movimiento registrado, anterior al vencimiento.
        check.assertEqual(mercado.offers_at_cut(graph, ready=ready, historical=True)[event],
                          dict(published=1, free=0, occupied=1))
        check.assertEqual(mercado.open_task_ids(key, event, now=expiry - 1), [])
        check.assertEqual(mercado.recommendations(key, session=third, now=expiry - 1), [])
        with patch.object(mercado, "time", return_value=expiry - 1), check.assertRaises(Rejected) as caught:
            mercado.publish_trial_tasks(key, user=admin, cut=graph.cut, reuse_published=True,
                                        work={event: mercado.LeafWork("costes", 14, 600)})
        check.assertEqual(caught.exception.error["code"], "slot_taken")
        for holder in (session, third):
            with check.assertRaises(Rejected) as caught:
                book(holder, "t2", expiry - 1)
            check.assertEqual(caught.exception.error["code"], "slot_taken")
        with check.assertRaises(Rejected) as caught:
            book(third, "t1", expiry)
        check.assertEqual(caught.exception.error["code"], "task_version_changed")
        check.assertEqual(rows.last().sequence, graph.cut)
        check.assertEqual(mercado.open_task_ids(key, event, now=expiry), [task])
        successor = book(third, "t2", expiry)
        check.assertEqual(successor["at"], lease["expires_at"])
        check.assertEqual(book(third, "t2", expiry), successor)
        check.assertEqual(rows.filter(kind="market.reserve", data__task_id=task).count(), 2)
        transaction.set_rollback(True)


def check_offer_eligibility(project, event, choice, estimate, publish, *, admin):
    """Variar una condición de la decisión y revalidar incluso una oferta residual."""
    from dataclasses import replace
    from servidor.agentes import mercado
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.estructura import decide
    from servidor.investigacion.grafo import depend

    key = project.pk
    rows = timeline(key)
    reasons = dict(bounded="Una tarifa de la sede.", independent_check="Otro lector coteja el boletín.",
                   little_gain="Separar fecha y precio pierde la unidad de comparación.")
    checks = dict.fromkeys(reasons, True)
    session = mercado.Session("Sol", "elegibilidad", frozenset({"costes"}), 30, 1000,
                              questions=frozenset({"P17"}))

    def denied(task, holder=session, code="task_no_longer_open"):
        check.assertEqual(mercado.recommendations(key, session=holder, now=0), [])
        if code == "task_no_longer_open":
            check.assertEqual(mercado.open_task_ids(key, event, now=0), [])
        before = rows.count()
        with check.assertRaises(Rejected) as caught:
            mercado.reserve_task(key, session=holder, task_id=task["task_id"], task_version=task["task_version"],
                                 role=task["role"], slot_id="slot_1", now=0)
        check.assertEqual(caught.exception.error["code"], code)
        check.assertEqual(rows.count(), before)
        check.assertFalse(rows.filter(kind="market.reserve").exists())

    with transaction.atomic():
        decide(key, event, **choice, assessment=checks, assessment_reasons=reasons)
        batch = publish({event: estimate})
        check.assertEqual(publish({}), batch)
        task = batch["P17"].data
        check.assertEqual(rows.filter(kind="market.publish").count(), 1)
        offer, = mercado.recommendations(key, session=session, now=0)
        check.assertEqual(offer["task_id"], task["task_id"])
        denied(task, replace(session, questions=frozenset()), "permission_denied")
        graph = mercado.snapshot(key)
        with check.assertRaises(ValueError):
            mercado.trial_leaves(key, until=graph.cut - 1, graph=graph)
        # Una segunda clave para la misma hoja no crea otra plaza.
        duplicate = dict(task, task_id=task["task_id"] + "-otra")
        with editing(key) as locked:
            append(locked, event, kind="market.publish", data=duplicate,
                   actor_id="equipo", reason="Convocatoria duplicada de ensayo")
        check.assertEqual(mercado.open_task_ids(key, event, now=0), [task["task_id"]])
        check.assertEqual(mercado.recommendations(key, session=session, now=0), [offer])
        graph = mercado.snapshot(key)
        ready = mercado.availability(key, until=graph.cut, graph=graph)
        check.assertEqual(mercado.offers_at_cut(graph, ready=ready, historical=True)[event],
                          dict(published=1, free=1, occupied=0))
        with check.assertRaises(Rejected) as caught:
            mercado.reserve_task(key, session=session, task_id=duplicate["task_id"],
                                 task_version=task["task_version"], role=task["role"], slot_id="slot_1", now=0)
        check.assertEqual(caught.exception.error["code"], "task_no_longer_open")
        depend(key, consumer="P17", prerequisite="P30", actor_id="equipo", reason="Falta el descuento.")
        denied(task)
        transaction.set_rollback(True)

    next_version = int(task["target_version"][1:]) + 1
    residual = dict(target_version=f"V{next_version}", slots=2, role="independent_reproducer",
                    visible_from=task["visible_from"] + 1)
    for field in (*checks, "closure_criteria", *residual):
        with transaction.atomic():
            assessment = checks | {field: False} if field in checks else checks
            grounds = reasons | {field: "Falta contrastar esta condición."} if field in checks else reasons
            options = dict(choice, closure_criteria=[]) if field == "closure_criteria" else choice
            decision = decide(key, event, **options, assessment=assessment, assessment_reasons=grounds)
            stale = task
            if field in residual:
                check.assertEqual(decision.data["decision"], "atomic")
                stale = task | {field: residual[field]}
            else:
                check.assertEqual(decision.data["decision"], "reconsider")
                check.assertEqual(mercado.trial_leaves(key, until=rows.last().sequence), {})
                check.assertEqual(publish({}), {})
            # Reproducir una fila desfasada en la base desechable. El filtro
            # de lectura y la reserva deben rechazarla aunque siga almacenada.
            with editing(key) as locked:
                append(locked, event, kind="market.publish", data=stale,
                       actor_id="equipo", reason="Publicación residual de ensayo")
            check.assertIn(task["task_id"], mercado._state(key, now=0)[0])
            denied(stale)
            if field in residual:
                graph = mercado.snapshot(key)
                ready = mercado.availability(key, until=graph.cut, graph=graph)
                tally = mercado.offers_at_cut(graph, ready=ready, historical=True)
                check.assertEqual(tally[event], dict(published=0, free=0, occupied=0), field)
            transaction.set_rollback(True)

    check_internal_rival(admin, key, event,
                         lambda: decide(key, event, **choice, assessment=checks, assessment_reasons=reasons),
                         publish, session, estimate)


def check_batch_visibility(key, work, publish):
    """La oferta interna de P17 se conserva hasta que P17 y P30 se publican juntas."""
    from servidor.agentes import mercado

    with transaction.atomic():
        node = mercado.snapshot(key).nodes["P17"]
        internal = mercado.publish_task(
            key, node["event_id"], actor_id="equipo", task_id="interna-lote", role="check",
            target_version=f"V{node['version']}", skill="costes", estimated_minutes=10,
            estimated_tokens=500, priority=5, reason="Comprobación previa al lote")
        cut = internal.sequence
        batch = publish(work)
        check.assertEqual((batch["P17"].sequence, batch["P30"].sequence), (cut + 1, cut + 2))
        for row in batch.values():
            check.assertEqual(row.data["visible_from"], cut + 2)
        session = mercado.Session("Sol", "lote", frozenset({"costes"}), 30, 1000)
        previous = [internal.data["task_id"]]
        current = [row.data["task_id"] for row in batch.values()]
        for at, expected in ((cut, previous), (cut + 1, previous), (cut + 2, current)):
            graph = mercado.snapshot(key, until=at)
            ready = mercado.availability(key, until=at, graph=graph)
            options = mercado.recommendations_at(graph, session=session, recorded=True)
            tally = mercado.offers_at_cut(graph, ready=ready, historical=True)
            check.assertCountEqual([option["task_id"] for option in options], expected)
            for question, row in batch.items():
                visible = int(question == "P17" or at == cut + 2)
                check.assertEqual(tally[row.event_id], dict(published=visible, free=visible, occupied=0))
        transaction.set_rollback(True)


def check_local_entry(admin, project):
    """La activación ordinaria conserva la plantilla local y empieza sin hojas."""
    from django.core.exceptions import PermissionDenied
    from pruebas.structure_case import debate, split_example
    from servidor.administracion.proyectos import activate
    from servidor.agentes import mercado
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.estructura import decide
    from servidor.investigacion.grafo import depend

    key = project.pk
    rows = timeline(key)
    start = rows.get(kind="round.start")
    check.assertIs(project.settings_snapshot["trial"]["simulated_agents"], True)
    estimate = mercado.LeafWork("costes", 10, 500)

    def publish(work, *, reuse=True):
        return mercado.publish_trial_tasks(key, user=admin, cut=rows.last().sequence,
                                           work=work, reuse_published=reuse)

    for reuse in (False, True):
        with check.assertRaisesRegex(ValueError, "estimaciones"):
            publish({project.root_id: estimate}, reuse=reuse)
    check.assertEqual(publish({}), {})
    check.assertEqual(rows.last(), start)

    split = split_example(project)
    children = split.data["children"]
    for child in children[:3]:
        event = child["event_id"]
        choice, *_ = debate(project, event, child["text"])
        if child["question_id"] == "P17":
            check_offer_eligibility(project, event, choice, estimate, publish, admin=admin)
        grounds = dict(bounded="Se comprueba una sola tarifa de la sede.",
                       independent_check="Otro lector puede cotejar la tarifa con el boletín.",
                       little_gain="Separar el precio y la fecha impediría comparar la misma tarifa.")
        decide(key, event, **choice, assessment=dict.fromkeys(grounds, True), assessment_reasons=grounds)
    dependency = depend(key, consumer="P23", prerequisite="P17", actor_id="equipo", reason="Falta la tarifa")
    work = {child["event_id"]: estimate for child in children[:3]}
    with check.assertRaisesRegex(ValueError, "estimaciones"):
        publish(work)
    check.assertEqual(rows.last(), dependency)
    del work[children[1]["event_id"]]
    check_batch_visibility(key, work, publish)
    tasks = publish(work)
    check.assertEqual(set(tasks), {"P17", "P30"})
    check.assertEqual(publish({}), tasks)
    check.assertEqual(rows.last().sequence, dependency.sequence + 2)
    session = mercado.Session("Sol", "division", frozenset({"costes"}), 30, 1000,
                              questions=frozenset({"P17"}))
    offer, = mercado.recommendations(key, session=session, now=0)
    check.assertEqual(offer["task_id"], tasks["P17"].data["task_id"])
    check_revised_handoff(admin, key, session, offer)
    with transaction.atomic():
        check_founder_handoff(admin, key, session, offer, split=split)
        transaction.set_rollback(True)

    # No basta con que la configuración actual permita simulación.
    settings = project.settings_snapshot
    disabled = dict(settings, trial=dict(settings["trial"], simulated_agents=False))
    with patch("servidor.administracion.proyectos.effective_settings", return_value=disabled):
        other = activate(user=admin, question="¿Qué costes siguen sin estimarse?")
    before = timeline(other.pk).last()
    with check.assertRaises(PermissionDenied):
        mercado.publish_trial_tasks(other.pk, user=admin, cut=before.sequence, work={})
    check.assertEqual(timeline(other.pk).last(), before)


def sweep(admin, key, expected, benefits):
    """Revertir solo el ensayo de publicación para comparar sobre los mismos identificadores."""
    from servidor.agentes import mercado
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot

    graph = snapshot(key)
    cut = graph.cut
    nodes = mercado.trial_leaves(key, until=cut, graph=graph)
    check.assertEqual(list(nodes), expected)
    work = {node["event_id"]: mercado.LeafWork("costes", 10, 500) for node in nodes.values()}
    session = mercado.Session("Sol", "ensayo", frozenset({"costes"}), 30, 1000)
    check_rollback(key, admin, cut, work)
    with transaction.atomic():
        tasks, writes = measure(mercado.publish_trial_tasks, key, user=admin, cut=cut, work=work)
        check.assertEqual(list(tasks), expected)
        end = cut + len(expected)
        rows = list(timeline(key).filter(sequence__gt=cut))
        check.assertEqual(rows, list(tasks.values()))
        check.assertEqual([row.sequence for row in rows], list(range(cut + 1, end + 1)))
        for row in rows:
            task = tasks[row.data["question_id"]]
            check.assertEqual((task.data, task.event_id, task.occurred_at), (row.data, row.event_id, row.occurred_at))
        check.assertEqual(mercado.recommendations(key, session=session, now=0, until=end - 1), [])
        offers, reads = measure(mercado.recommendations, key, session=session, now=0, until=end)
        check.assertCountEqual([item["question_id"] for item in offers], expected)
        retry, repeated = measure(mercado.publish_trial_tasks, key, user=admin, cut=cut, work=work)
        check.assertEqual(retry, tasks)
        check.assertEqual(repeated[1], 0)
        check_reservations(key, session, offers)
        check_founder_handoff(admin, key, session, offers[2])
        for item in offers:
            question = item["question_id"]
            check.assertEqual(item["event_id"], graph.nodes[question]["event_id"])
            check.assertEqual(item["benefits"], benefits.get(question, []))
            check.assertEqual((item.pop("leaf_cut"), item.pop("visible_from")), (cut, end))
        # Revisar dos hojas libres sin hacer caducar las reservas con el reloj real.
        with patch.object(mercado, "time", return_value=4):
            check_revision(admin, key, tasks, offers[-1], work, extra=offers[-2]["event_id"])
        transaction.set_rollback(True)
    return offers, (writes, reads, repeated)


def exercise():
    from servidor.investigacion.grafo import depend, merge, snapshot

    admin = sample_admin()
    key = build(admin, 31, with_help=False).pk
    check_batch_scope(admin, key)
    available = [f"P{i}" for i in range(21, 32)]
    plain, first = sweep(admin, key, available, {})
    reason = dict(actor_id="equipo", reason="Contrastar la misma tarifa de ensayo")
    depend(key, consumer="P22", prerequisite="P21", **reason)
    depend(key, consumer="P31", prerequisite="P25", **reason)
    free = [q for q in available if q not in ("P22", "P31")]
    separate, second = sweep(admin, key, free, {"P21": ["P22"], "P25": ["P31"]})
    merge(key, duplicate="P25", target="P21", **reason)
    graph = snapshot(key)
    check.assertEqual([q for q, children in graph.children.items() if "P21" in children], ["P5", "P6"])
    shared, third = sweep(admin, key, [q for q in free if q != "P25"], {"P21": ["P22", "P31"]})
    # Solo cambia la necesidad de P21, se elimina P25 y siguen bloqueadas P22 y P31.
    check.assertEqual(shared[0]["question_id"], "P21")
    check.assertEqual(shared, [dict(item, benefits=["P22", "P31"]) if item["question_id"] == "P21" else item
                               for item in separate if item["question_id"] != "P25"])
    check.assertEqual(shared[1:], [item for item in plain if item["question_id"] not in ("P21", "P22", "P25", "P31")])
    check.assertEqual([first, second, third], [first] * 3)
    for (reads, writes), limit, expected in zip(first, (11, 7, 9), (1, 0, 0), strict=True):
        check.assertLessEqual(reads, limit)
        check.assertEqual(writes, expected)
    print("31 preguntas · 11, 9 y 8 ofertas · P21 compartida · consultas", first)


if __name__ == "__main__":
    # La muestra sintética requiere una base desechable reconocida incluso
    # cuando el supervisor conserva la copia de fuentes fuera de /tmp.
    with TemporaryDirectory(prefix="ofertas-", dir="/tmp") as directory:
        setup(Path(directory))
        try:
            exercise()
        finally:
            connection.close()
