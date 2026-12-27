"""T027. Selección y reservas simultáneas con una base temporal de La Horda."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import sys
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import connection, transaction

from kit import ensayo
from kit.nucleo import instalar, limites
from pruebas.asignacion_aportes_case import simultaneous
from pruebas.graph_case import shared
from pruebas.participacion_case import Participant, read_only
from pruebas.portal_case import administrator, check, setup
from pruebas.structure_case import debate, split_example


def join_session(key, event, session):
    from servidor.agentes.canales import join_channel

    technology = dict(model="Ensayo", model_version=None, environment_version="1",
                      instructions_version="2", source="agent")
    profile = dict(agent_id=session.agent_id, alias="Sol", technology=technology, kit_version="0.4.0")
    return join_channel(key, event, session=session, profile=profile)


def save_work(key, session, lease, uid, finding, now):
    from servidor.agentes.relevo import save_progress

    return save_progress(key, session=session, reservation_id=lease["reservation_id"],
                         progress_id=uid, source_ids=[], pending=[], finding=finding, now=now,
                         doubt="Vigencia de la tarifa", next_step="Contrastar el anexo")


def check_trial_sweep(admin):
    """Una nueva formulación pide su propia estimación. H04 habilita solo parte del árbol."""
    from pruebas.observatorio_case import approve_quote
    from pruebas.round_case import sample_admin
    from pruebas.salas import sample
    from servidor.agentes import mercado
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.participacion import leaf_offers
    from servidor.investigacion import ayuda, estructura, grafo
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.history import record_version

    project = sample(admin, waiting=True)
    key = project.pk
    records = timeline(key)
    publications = records.filter(kind="market.publish")
    graph = grafo.snapshot(key)
    events = {q: node["event_id"] for q, node in graph.nodes.items()}
    old = events["P30"]
    original = mercado.LeafWork("cost_analysis", 15, 1200)
    first = mercado.publish_trial_tasks(key, user=admin, cut=graph.cut, work={old: original})
    check.assertEqual(set(first), {"P30"})

    revised = record_version(project_id=key, question_id="P30", version=2, event_id=uuid4().hex,
                             text="¿Qué cláusula fija la vigencia del descuento?", author_id="Lira",
                             origin="Ensayo", reason="Precisar la fecha", rule_id="muestra", rule_version=7)
    grafo.reopen(key, user=admin, previous_event=old, event_id=revised.pk, reason="Revisar el contrato")
    events["P30"] = revised.pk
    options, *_ = debate(project, revised.pk, "Documentar el periodo del descuento")
    assessment = dict(bounded=True, independent_check=True, little_gain=True)
    pending = estructura.decide(key, revised.pk, **dict(options, closure_criteria=[]), assessment=assessment)
    check.assertEqual(pending.data["decision"], "reconsider")
    check.assertTrue(ayuda.availability(key)["P30"]["ready"])
    check.assertEqual(mercado.trial_leaves(key, until=pending.sequence), {})
    check.assertEqual(mercado.publish_trial_tasks(key, user=admin, cut=pending.sequence, work={}), {})
    check.assertEqual(mercado.open_task_ids(key, old, now=0), [])

    decision = estructura.decide(key, revised.pk, **options, assessment=assessment)
    work = {revised.pk: mercado.LeafWork("document_review", 10, 800, priority=3)}

    def sweep(cut, estimates):
        return mercado.publish_trial_tasks(key, user=admin, cut=cut, work=estimates, reuse_published=True)

    # La raíz, la versión sustituida y las tres esperas de H04 quedan fuera del lote.
    for event in (project.root_id, old, events["P17"], events["P23"], events["P31"]):
        with check.assertRaisesRegex(ValueError, "estimaciones"):
            sweep(decision.sequence, {**work, event: original})
    with check.assertRaisesRegex(ValueError, "estimaciones"):
        sweep(decision.sequence, {})
    check.assertEqual(records.last(), decision)
    available = sweep(decision.sequence, work)
    check.assertEqual(set(available), {"P30"})
    check.assertEqual(available["P30"].data["task_id"], first["P30"].data["task_id"])
    check.assertEqual(first["P30"].data["skill"], original.skill)
    check.assertEqual(available["P30"].data["priority"], 3)

    review = approve_quote(project)
    check.assertEqual(ayuda.availability(key)["P31"]["missing"], ["P30"])
    additions = {events["P23"]: mercado.LeafWork("computational_review", 20, 1800),
                 events["P17"]: mercado.LeafWork("cost_analysis", 12, 900)}
    with check.assertRaisesRegex(ValueError, "estimaciones"):
        mercado.publish_trial_tasks(key, user=admin, cut=review.sequence, work=additions)
    # Interrumpir la confirmación con las dos publicaciones nuevas ya escritas.
    previous = list(publications.values())
    with transaction.atomic():
        pending_batch = sweep(review.sequence, additions)
        check.assertEqual(pending_batch["P30"], available["P30"])
        check.assertCountEqual(publications.filter(sequence__gt=review.sequence),
                               [pending_batch["P17"], pending_batch["P23"]])
        transaction.set_rollback(True)
    connection.close()
    check.assertEqual(list(publications.values()), previous)
    check.assertEqual(records.last(), review)
    issued = sweep(review.sequence, additions)
    check.assertEqual(set(issued), {"P17", "P23", "P30"})
    check.assertEqual(issued["P30"], available["P30"])
    check.assertCountEqual(publications.values_list("event_id", flat=True),
                           [old, revised.pk, events["P17"], events["P23"]])
    check.assertEqual(records.last().sequence, review.sequence + 2)
    check.assertEqual(set(additions), {events["P17"], events["P23"]})
    saved = list(publications.values())
    connection.close()
    # Al recuperar el lote solo se puede reutilizar lo visible en el corte de partida.
    with check.assertRaisesRegex(ValueError, "estimaciones"):
        sweep(review.sequence, {})
    check.assertEqual(sweep(review.sequence, additions), issued)
    cut = records.last().sequence
    check.assertEqual(sweep(cut, {}), issued)
    with check.assertRaises(Rejected):
        sweep(cut, {revised.pk: replace(work[revised.pk], skill=original.skill)})
    with check.assertRaises(ValueError):
        mercado.publish_trial_tasks(key, user=admin, cut=cut, work={}, reuse_published="false")
    other = sample_admin()
    other.pk = admin.pk + 1
    with check.assertRaisesRegex(ValueError, "estimaciones"):
        mercado.publish_trial_tasks(key, user=other, cut=cut, work={}, reuse_published=True)
    other.is_superuser = False
    with check.assertRaises(PermissionDenied):
        mercado.publish_trial_tasks(key, user=other, cut=cut, work={}, reuse_published=True)
    check.assertEqual(list(publications.values()), saved)
    check.assertEqual(records.last().sequence, cut)
    estimates = work | additions
    for q, row in issued.items():
        estimate = estimates[events[q]]
        session = mercado.Session("Sol", "lectura", frozenset({estimate.skill}), 30, 2000)
        previous = leaf_offers(key, session=session, now=0, until=cut - 1)["leaves"]
        check.assertEqual([item["question_id"] for item in previous], ["P30"] if q == "P30" else [])
        offer, = leaf_offers(key, session=session, now=0)["leaves"]
        check.assertEqual((offer["question_id"], offer["event_id"], offer["target_version"]),
                          (q, events[q], "V2" if q == "P30" else "V1"))
        check.assertEqual((offer["skill"], offer["estimated_minutes"], offer["estimated_tokens"]),
                          (estimate.skill, estimate.estimated_minutes, estimate.estimated_tokens))
        check.assertEqual(offer["task_id"], row.data["task_id"])
    check.assertFalse(records.filter(kind="market.reserve").exists())


def last_slot(key, a, b, fields):
    """Ambas sesiones reenvían su O05 exacta tras perder la primera respuesta."""
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.mercado import reserve_task
    from servidor.investigacion.acciones import timeline

    def attempt(session):
        try:
            return reserve_task(key, session=session, now=0, **fields)
        except Rejected as exc:
            check.assertEqual(exc.error["code"], "slot_taken")
            return None

    rows = timeline(key)
    before = rows.last().sequence
    results = simultaneous(attempt, (a, b))
    winner, = [item for item in results if item]
    owner, other = (a, b) if results[0] else (b, a)
    check.assertEqual((winner["agent_id"], winner["session_id"]), (owner.agent_id, owner.session_id))
    connection.close()
    check.assertEqual(simultaneous(attempt, (b, a)), results[::-1])
    only = rows.get(sequence__gt=before)
    check.assertEqual((only.kind, only.actor_id, only.data), ("market.reserve", owner.agent_id, winner))
    return winner, owner, other


def check_leaf_distribution(admin):
    """Dos hojas de igual prioridad. Al autorizar la tarifa, solo falta el descuento."""
    from django.contrib.auth import get_user_model
    from pruebas.observatorio_case import approve_quote
    from servidor.administracion.proyectos import activate
    from servidor.agentes import mercado
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.estructura import decide

    project = activate(user=admin, question="¿Qué descuento se aplica a la tarifa de la sala?")
    key = project.pk
    rows = timeline(key)
    events = {c["question_id"]: c["event_id"] for c in split_example(project).data["children"]}
    for q in ("P17", "P30"):
        options, *_ = debate(project, events[q], "Comprobar el importe de " + q)
        decide(key, events[q], **options, assessment=dict(bounded=True, independent_check=True, little_gain=True))
    links = shared(project)
    work = {events["P17"]: mercado.LeafWork("tarifas", 20, 2400),
            events["P30"]: mercado.LeafWork("descuentos", 10, 1200)}
    tasks = mercado.publish_trial_tasks(key, user=admin, cut=links.sequence, work=work)
    fee, discount = (tasks[q].data["task_id"] for q in ("P17", "P30"))
    auto = mercado.Session("Sol", "turno-sol", frozenset({"tarifas", "descuentos"}), 20, 2400, delegated=True)
    manual = replace(auto, agent_id="Luz", session_id="turno-luz", delegated=False)

    def offers(until=None):
        return [t["task_id"] for t in mercado.recommendations(key, session=auto, now=0, until=until)]

    cut = rows.last().sequence
    check.assertEqual(cut, links.sequence + 2)
    check.assertEqual({row.data["visible_from"] for row in tasks.values()}, {cut})
    check.assertEqual(offers(cut - 1), [])
    check.assertEqual(offers(cut), [fee, discount])
    check.assertEqual(mercado.publish_trial_tasks(key, user=admin, cut=links.sequence, work=work), tasks)
    check.assertEqual(offers(cut - 1), [])
    check.assertEqual(offers(), [fee, discount])
    check.assertEqual(mercado.select_task(key, session=auto, now=0)["task_id"], fee)
    for limit in (dict(skills=frozenset({"descuentos"})), dict(minutes=19), dict(tokens=2399),
                  dict(questions=frozenset({"P30"}))):
        check.assertEqual(mercado.select_task(key, session=replace(auto, **limit), now=0)["task_id"], discount)
    check.assertEqual(rows.last().sequence, cut)
    request = dict(actor_id="Vega", category="datos", attempts="Catálogo", action="Cotizar", responsible="Sede")
    wait = ayuda.request_help(key, events["P17"], request_id="H04", public=True, form_id="quote-v1",
                              need="Tarifa", **request)
    accepted = approve_quote(project)
    check.assertEqual(offers(cut), [fee, discount])
    check.assertEqual(offers(wait.sequence), [discount])
    check.assertEqual(offers(accepted.sequence), [discount, fee])
    for session in (manual, auto):
        chosen = mercado.select_task(key, session=session, task_id=fee, known_task_version="t1", now=0)
        check.assertEqual(chosen["task_id"], fee)
        check.assertEqual(chosen["benefits"], ["P23", "P31"])

    # Autorizar un uso privado permite trabajar en P31 sin anunciar el permiso en la lista.
    with transaction.atomic():
        call = ayuda.request_help(key, events["P30"], request_id="H05", need="Descuento", **request)
        check.assertEqual(offers(), [fee])
        scope = dict(expected=call.sequence, request_uid=str(call.pk))
        answer = ayuda.respond_private(key, "H05", user=admin, **scope, token=str(uuid4()),
                                       response="Descuento anual del 5 % en la sede.")
        reviewer = get_user_model().objects.create_superuser(username="revisora-usos")
        ayuda.verify(key, "H05", user=reviewer, **scope, response_sequence=answer.sequence,
                     response_uid=str(answer.pk), accepted=True, consumers=["P31"],
                     reason="Descuento comprobado", excerpts=("Descuento anual", "5 %"))
        check.assertTrue(ayuda.availability(key)["P31"]["ready"])
        check.assertEqual(offers(), [discount, fee])
        transaction.set_rollback(True)

    # Mismo evento, versión objetivo y competencia. Las réplicas tienen otra función.
    replicas = mercado.publish_task(
        key, events["P30"], actor_id="equipo", task_id="replicas", role="independent_reproducer",
        target_version=tasks["P30"].data["target_version"], skill="descuentos", priority=0, slots=2,
        estimated_minutes=10, estimated_tokens=1200, reason="Repetir el cálculo por separado")
    suggested = mercado.select_task(key, session=auto, now=0)
    explicit = mercado.select_task(key, session=manual, task_id=discount, known_task_version="t1", now=0)
    check.assertEqual(suggested, explicit)
    check.assertEqual((suggested["benefits"], suggested["slot_ids"]), (["P31"], ["slot_1"]))
    check.assertEqual(rows.last(), replicas)
    fields = {k: suggested[k] for k in ("task_id", "task_version", "role", "previous_reservation_id")}
    winner, _, other = last_slot(key, manual, auto, dict(fields, slot_id="slot_1"))
    check.assertEqual((winner["event_id"], winner["role"]), (events["P30"], "check"))
    check.assertEqual(mercado.occupancy(key, until=rows.last().sequence, now=30),
                      ({"participants": 1, "founders": 0}, [(winner["reservation_id"], winner["expires_at"])]))
    check.assertEqual(mercado.open_task_ids(key, events["P30"], now=30), ["replicas"])
    remaining = mercado.select_task(key, session=other, task_id="replicas", now=30)
    check.assertEqual(remaining["slot_ids"], ["slot_1", "slot_2"])
    check.assertEqual(rows.filter(kind="market.reserve").count(), 1)
    expires = check_role_conflict(key, suggested, remaining, winner["expires_at"])
    check_role_conflict(key, suggested, remaining, expires, reverse=True)


def check_role_conflict(key, leaf, replica, now, *, reverse=False):
    """Al vencer la plaza de P30, una identidad intenta ocupar los dos papeles a la vez."""
    from servidor.agentes import mercado
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion.acciones import timeline

    rows = timeline(key)
    agent, peer = ("Sol", "Luna") if reverse else ("Nube", "Río")
    first = mercado.Session(agent, f"{agent}-1", frozenset({"descuentos"}), 20, 2400)
    second = replace(first, session_id=f"{agent}-2")
    other = replace(first, agent_id=peer, session_id=f"{peer}-1")
    check.assertEqual(leaf["target_version"], replica["target_version"])
    check.assertEqual(leaf["event_id"], replica["event_id"])
    check.assertCountEqual([t["task_id"] for t in mercado.recommendations(key, session=first, now=now)],
                           [leaf["task_id"], replica["task_id"]])

    def fields(task):
        return dict(task_id=task["task_id"], task_version=task["task_version"], role=task["role"], slot_id="slot_1")

    def attempt(pair):
        session, task = pair
        try:
            return mercado.reserve_task(key, session=session, now=now, **fields(task))
        except Rejected as exc:
            check.assertEqual(exc.error, {"code": "task_no_longer_open", "next_op": "explore"})
            return None

    before = rows.last().sequence
    pairs = ((first, leaf), (second, replica))
    if reverse:
        pairs = pairs[::-1]
    results = simultaneous(attempt, pairs)
    winner, = [result for result in results if result]
    index = results.index(winner)
    owner, held = pairs[index]
    rejected, lost = pairs[1 - index]
    check.assertEqual((winner["agent_id"], winner["session_id"]), (owner.agent_id, owner.session_id))
    check.assertEqual((winner["task_id"], winner["role"]), (held["task_id"], held["role"]))
    connection.close()
    check.assertEqual(simultaneous(attempt, pairs[::-1]), results[::-1])
    only = rows.get(sequence__gt=before)
    check.assertEqual((only.kind, only.actor_id, only.data), ("market.reserve", owner.agent_id, winner))
    for session in (first, second):
        check.assertEqual(mercado.recommendations(key, session=session, now=now), [])
        with check.assertRaises(Rejected) as caught:
            mercado.select_task(key, session=session, task_id=lost["task_id"], now=now)
        check.assertEqual(caught.exception.error["code"], "task_no_longer_open")

    # Invertir la adjudicación sin depender del orden de ejecución de los hilos.
    mercado.release_task(key, session=owner, reservation_id=winner["reservation_id"], now=now, reason="Ceder")
    opposite = attempt((rejected, lost))
    check.assertEqual(opposite["role"], lost["role"])
    check.assertIsNone(attempt((owner, held)))
    check.assertEqual(mercado.recommendations(key, session=owner, now=now), [])
    check.assertEqual(attempt((other, held))["agent_id"], other.agent_id)
    check.assertEqual(mercado.occupancy(key, until=rows.last().sequence, now=now)[0],
                      {"participants": 2, "founders": 0})
    return opposite["expires_at"]


def check_leaf_revision(admin):
    """T013–T015 y T027. Reformular P17 entre el anuncio de la hoja y la reserva."""
    from pruebas.observatorio_case import approve_quote
    from pruebas.replica_case import original_objection
    from servidor.administracion.proyectos import activate
    from servidor.agentes import canales, mercado
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion import ayuda, estructura, grafo, rondas
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.history import record_version

    project = activate(user=admin, question="¿Cómo comparar las tarifas de la sala?")
    key = project.pk
    rows = timeline(key)
    children = split_example(project).data["children"]
    first = next(c["event_id"] for c in children if c["question_id"] == "P17")
    shared(project)
    atomic = dict(bounded=True, independent_check=True, little_gain=True)
    options, *_ = debate(project, first, "Identificar la tarifa por hora")
    estructura.decide(key, first, **options, assessment=atomic)
    original_objection(key, first)
    original_round = rondas.public_round(key, first)
    entries = canales.public_channel(key, first)
    message, contribution, objection = entries
    check.assertEqual([post["kind"] for post in entries], ["message", "contribution", "objection"])
    check.assertEqual((objection["target_sequence"], objection["target_version"]), (contribution["sequence"], 1))
    check.assertEqual(contribution["message_sequence"], message["sequence"])
    check.assertEqual([post["version"] for post in entries], [1, 1, 1])

    work = mercado.LeafWork("costes", 10, 500)
    initial = dict(user=admin, cut=objection["sequence"], work={first: work})
    published = mercado.publish_trial_tasks(key, **initial)["P17"]
    task = published.data["task_id"]
    session = mercado.Session("Sol", "turno-sala", frozenset({"costes"}), 30, 2000)
    choice = dict(session=session, task_id=task, now=100)
    offer = mercado.select_task(key, **choice, event_id=first)
    check.assertEqual((offer["task_version"], offer["target_version"]), ("t1", "V1"))

    def reserve(selected):
        return mercado.reserve_task(key, **choice, task_version=selected["task_version"],
                                    role=selected["role"], slot_id=selected["slot_ids"][0])

    # Registrar el texto aún no sustituye la oferta. Publicar la revisión sí.
    revised = record_version(project_id=key, question_id="P17", event_id=uuid4().hex, version=2,
                             text="¿Qué tarifa horaria resulta del turno completo?", author_id="equipo",
                             origin="Ensayo de sala", reason="Precisar la unidad de cobro",
                             rule_id=project.root.rule_id, rule_version=project.root.rule_version)
    check.assertEqual(mercado.select_task(key, **choice), offer)
    change = grafo.reopen(key, user=admin, previous_event=first, event_id=revised.pk,
                          reason="Distinguir la hora del turno facturado")
    with check.assertRaisesRegex(ValueError, "corte"):
        mercado.publish_trial_tasks(key, **initial)
    updated = {revised.pk: replace(work, estimated_minutes=15)}

    def check_withdrawn():
        check.assertEqual(mercado.recommendations(key, session=session, now=100), [])
        for event in (first, revised.pk):
            check.assertEqual(mercado.open_task_ids(key, event, now=100), [])
        with check.assertRaisesRegex(Rejected, "task_no_longer_open"):
            reserve(offer)

    def unavailable(cut):
        check_withdrawn()
        check.assertEqual(mercado.trial_leaves(key, until=cut), {})
        with check.assertRaisesRegex(ValueError, "estimaciones"):
            mercado.publish_trial_tasks(key, user=admin, cut=cut, work=updated)
        check.assertEqual(mercado.publish_trial_tasks(key, user=admin, cut=cut, work={}), {})
        check.assertEqual(rows.last().sequence, cut)

    unavailable(change.sequence)
    options, *_ = debate(project, revised.pk, "Comprobar importe y duración del turno")
    pending = estructura.decide(key, revised.pk, **options, assessment=dict(atomic, little_gain=False))
    check.assertEqual(pending.data["decision"], "reconsider")
    unavailable(pending.sequence)
    ayuda.request_help(key, revised.pk, request_id="H04", actor_id="Faro", category="datos", public=True,
                       form_id="quote-v1", attempts="Lectura del catálogo", need="Duración del turno",
                       action="Aportar la cotización completa", responsible="Sede")
    decided = estructura.decide(key, revised.pk, **options, assessment=atomic)
    check.assertEqual(decided.data["decision"], "atomic")
    check.assertEqual(ayuda.availability(key)["P17"]["requests"], ["H04"])
    unavailable(decided.sequence)

    # H04 habilita la hoja. Hace falta estimar y anunciar el trabajo de esta versión.
    approved = approve_quote(project)
    check.assertEqual(mercado.trial_leaves(key, until=approved.sequence)["P17"]["event_id"], revised.pk)
    check_withdrawn()
    with check.assertRaisesRegex(ValueError, "estimaciones"):
        mercado.publish_trial_tasks(key, user=admin, cut=approved.sequence, work={first: work})
    publication = dict(user=admin, cut=approved.sequence, work=updated)
    current = mercado.publish_trial_tasks(key, **publication)["P17"]
    check.assertEqual(mercado.publish_trial_tasks(key, **publication), {"P17": current})
    check.assertEqual(current.data["previous_version"], "t1")
    check.assertEqual(mercado.open_task_ids(key, first, now=100), [])
    check.assertEqual(mercado.open_task_ids(key, revised.pk, now=100), [task])
    with check.assertRaises(Rejected) as stale:
        reserve(offer)
    check.assertEqual(stale.exception.error, dict(code="task_version_changed", task_version="t2",
                                                  recheck_required=True))
    with check.assertRaises(Rejected) as old_channel:
        mercado.select_task(key, **choice, event_id=first, known_task_version="t2")
    check.assertEqual(old_channel.exception.error["code"], "task_no_longer_open")
    with check.assertRaises(Rejected) as unnamed:
        mercado.select_task(key, session=replace(session, delegated=True), known_task_version="t1", now=100)
    check.assertEqual(unnamed.exception.error["code"], "invalid_input")
    check.assertFalse(rows.filter(kind="market.reserve").exists())
    fresh = mercado.select_task(key, **choice, event_id=revised.pk,
                                known_task_version=stale.exception.error["task_version"])
    check.assertEqual(fresh["estimated_minutes"], 15)
    check.assertEqual((fresh["task_id"], fresh["question_id"], fresh["event_id"]), (task, "P17", revised.pk))
    lease = reserve(fresh)
    check.assertEqual((lease["event_id"], lease["task_version"], lease["target_version"]),
                      (revised.pk, "t2", "V2"))

    connection.close()
    check.assertEqual(list(rows.filter(kind="market.publish")), [published, current])
    booked = rows.get(kind="market.reserve", data__reservation_id=lease["reservation_id"])
    for cut, expected in ((booked, []), (current, [fresh]), (published, [offer])):
        check.assertEqual(mercado.recommendations(key, session=session, now=100, until=cut.sequence), expected)
    check.assertEqual(rondas.public_round(key, first), original_round)
    check.assertEqual(canales.public_channel(key, first), entries)
    check.assertEqual(canales.public_channel(key, revised.pk), [])
    tracking = canales.public_tracking(key, contribution["tracking_id"])
    check.assertEqual((tracking["event_id"], tracking["version"]), (first, 1))
    check.assertEqual(tracking["entries"], [message, contribution])


def check_leaf_expiry(directory, admin):
    """La presencia no retiene P30 ni traslada un avance privado al relevo de otra versión."""
    from servidor.administracion.proyectos import activate
    from servidor.agentes import mercado
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion import estructura, grafo
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.ayuda import request_help
    from servidor.investigacion.history import record_version

    project = activate(user=admin, question="¿Qué descuento aplica la sala?")
    key = project.pk
    rows = timeline(key)
    events = {c["question_id"]: c["event_id"] for c in split_example(project).data["children"]}
    shared(project)
    request_help(key, events["P17"], actor_id="Iris", request_id="H04", category="datos",
                 attempts="Catálogo", action="Aportar tarifa", need="Tarifa", responsible="Sede")

    def publish(event):
        options, *_ = debate(project, event, "Verificar el descuento")
        decision = estructura.decide(key, event, **options,
                                     assessment=dict(bounded=True, independent_check=True, little_gain=True))
        work = {event: mercado.LeafWork("cost", 10, 1500)}
        return mercado.publish_trial_tasks(key, user=admin, cut=decision.sequence, work=work)["P30"].data

    first = publish(events["P30"])
    task = first["task_id"]
    now = 100
    directory.mkdir(mode=0o700)
    artifacts = ensayo.artifacts()
    resources, trust = ensayo.publish(directory, artifacts)
    profile = instalar.select_kit(json.loads(artifacts[instalar.BASE + "catalogo.json"]), instalar.PROFILE)

    def enter(event, name, transport):
        person = Participant(resources, trust, directory / name, alias="Nube")
        host = ConnectedTrial(key, event, clock=lambda: now)
        lease = person.enter(host, transport, lambda: now, profile, task, known_task_version=first["task_version"])
        return person, lease

    def note(person, uid, month):
        person.action("save_progress", reservation_id=person.rid, progress_id=uid, source_ids=[], pending=[],
                      finding="Descuento de " + month, doubt="Vigencia", next_step="Contrastar el anexo")

    origin, initial = enter(events["P30"], "norte", "rest")
    deadline = initial["expires_at"]
    check.assertEqual(deadline, now + 600)
    now = deadline - 1
    renew = dict(reservation_id=origin.rid, presence="working", progress="norte-v1")
    origin.action("renew_reservation", **renew, expected="activity_required")
    check.assertEqual(mercado.open_task_ids(key, events["P30"], now=now), [])
    note(origin, "norte-v1", "enero")
    connection.close()
    check_work = origin.host.service._check_work

    def delayed(*args, **kwargs):
        nonlocal now
        check_work(*args, **kwargs)
        now = deadline

    with patch.object(origin.host.service, "_check_work", side_effect=delayed):
        origin.action("renew_reservation", **renew, expected="reservation_expired")
    check.assertEqual(now, deadline)
    origin.action("renew_reservation", **renew, expected="reservation_expired")
    check.assertEqual(mercado.open_task_ids(key, events["P30"], now=now), [task])
    check.assertFalse(rows.filter(kind="market.renew").exists())

    revised = record_version(project_id=key, question_id="P30", event_id=uuid4().hex, version=2,
                             text="¿Qué descuento se aplica en febrero?", author_id="equipo", origin="Ensayo",
                             rule_id=project.root.rule_id, rule_version=project.root.rule_version,
                             reason="Precisar el mes")
    grafo.reopen(key, user=admin, previous_event=events["P30"], event_id=revised.pk, reason="Otro mes")
    check.assertEqual(mercado.open_task_ids(key, events["P30"], now=now), [])
    current = publish(revised.pk)
    check.assertEqual((current["task_id"], current["task_version"], current["target_version"]), (task, "t2", "V2"))
    successor, lease = enter(revised.pk, "sur", "mcp")
    check.assertEqual(successor.selection["channel_id"], revised.pk)
    check.assertIsNone(lease["handoff"])
    old, new = rows.filter(kind="market.reserve")
    for field in ("task_id", "task_version", "target_version"):
        check.assertEqual((lease[field], new.data[field]), (current[field], current[field]))
    for field in ("agent_id", "session_id", "reservation_id", "tracking_url"):
        check.assertNotEqual(new.data[field], old.data[field])
        check.assertNotIn(old.data[field], str(lease))
    check.assertEqual((new.actor_id, new.data["session_id"]), (successor.agent_id, successor.session.session_id))
    check.assertIsNone(new.data["previous_reservation_id"])
    renew["reservation_id"] = successor.rid
    successor.action("renew_reservation", **renew, expected="activity_required")
    origin.action("renew_reservation", **renew, expected="not_reservation_holder")
    now += 30
    note(successor, "sur-v2", "febrero")
    updated = successor.action("renew_reservation", **dict(renew, progress="sur-v2"))
    check.assertEqual(updated["expires_at"], now + 600)
    proof = rows.get(kind="handoff.progress", actor_id=successor.agent_id)
    renewal = rows.get(kind="market.renew")
    check.assertEqual((renewal.actor_id, renewal.event_id, renewal.data["progress_sequence"]),
                      (successor.agent_id, revised.pk, proof.sequence))
    check.assertEqual(rows.get(kind="handoff.progress", actor_id=origin.agent_id).event_id, events["P30"])


def check_local_reservation(directory, project, event, spot):
    """El pasaporte permite elegir P30. Solo el equipo puede autorizar el trabajo."""
    from servidor.agentes import mercado, relevo
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.ayuda import request_help

    key = project.pk
    now = 1000.25
    host = ConnectedTrial(key, event, clock=lambda: now)
    artifacts = ensayo.artifacts()
    resources, trust = ensayo.publish(directory, artifacts)
    profile = instalar.select_kit(json.loads(artifacts[instalar.BASE + "catalogo.json"]), instalar.PROFILE)
    end_only = limites.Environment.from_profile(
        profile, {"one_off", "duration_limit", "token_measurement_end_only", "hard_token_cap"})
    notices = []

    def announce(link, *, closed):
        notices.append((link, closed))

    guest = Participant(resources, trust, directory / "equipo", "Sol", on_tracking=announce)
    receipts = guest.key.parent / "recibos"
    guest.host, guest.transport = host, "rest"
    records = timeline(key, event_id=event)
    entries = records.filter(kind="channel.join", actor_id=guest.agent_id)
    leases = records.filter(kind="market.reserve")
    before = leases.count()
    task = spot["task_id"]
    selection = dict(task_id=task, known_task_version=spot["task_version"])

    def open_session(minutes=60, *, credit_name=None):
        skill = "cost_analysis"
        sid = guest.open_session(specialty=skill, minutes=minutes, credit_name=credit_name)
        guest.session = mercado.Session(guest.agent_id, sid, frozenset({skill}), minutes, 30000,
                                        questions=frozenset({"P30"}))

    def clock():
        return datetime.fromtimestamp(now, UTC)

    # Retrasar la admisión no puede reiniciar una oferta de O02.
    open_session(1)
    now += 60
    with check.assertRaises(PermissionDenied):
        guest.join_channel(task_id=task, authorize=lambda op: True)
    check.assertNotIn(guest.session.session_id, host.service.offers)
    check.assertFalse(entries.exists())

    grant = limites.Grant(mode="one_off", selection="manual", tasks=frozenset({task}),
                          starts_at=clock(), ends_at=clock() + timedelta(hours=1), authorized=True,
                          token_limit=13000, save=limites.Amount(1000), save_time=timedelta(minutes=2))
    proposal = grant.duration_alternative()
    credit = "Sede Norte"
    open_session(credit_name=credit)
    for terms, reason in ((grant, "tokens_end_only"), (proposal, "not_authorized")):
        denied = limites.Session(terms, clock)
        check.assertEqual(denied.start(end_only, trigger="person").reason, reason)
        with check.assertRaises(PermissionDenied):
            guest.join_channel(task_id=task, authorize=lambda op: denied.permits(end_only, task, op))
    check.assertFalse(entries.exists())

    # Con un limitador de ensayo independiente se puede iniciar. Perderlo
    # o gastar parte del saldo entre O04 y O05 impide adquirir la plaza.
    limited = limites.Environment(end_only.checked | {"hard_token_cap"})
    env = limited
    strict = limites.Session(grant, clock)
    check.assertTrue(strict.start(env, trigger="person").allowed)
    strict.select(task)
    check.assertFalse(notices)
    check.assertFalse(receipts.exists())
    guest.local = strict
    first = guest.join_channel(task_id=task, closing_seconds=120,
                               authorize=lambda op, **kw: strict.permits(env, task, op, **kw))
    first_session = guest.session
    check.assertEqual(notices, [(first, False)])
    check.assertEqual([p.read_text() for p in receipts.iterdir()], [first + "\n"])
    check.assertEqual(leases.count(), before)
    check.assertNotIn(credit, read_only(key, first))
    debate(project, event, "Contrastar el descuento")
    chosen = guest.action("select_task", **selection)
    check.assertEqual(chosen["estimated_tokens"], 12000)
    message = dict(channel_id=event, question_id="P30", target_version=chosen["target_version"],
                   kind="resource_need")
    text_a, text_b = "Falta la tarifa por hora", "Falta el calendario de la sala"
    guest.action("collaborate", **message, resource=text_a)
    env = end_only
    guest.action("reserve_task", **spot, expected="permission_denied")
    env = limited
    check.assertTrue(strict.take(env, task, limites.Amount(1)).allowed)
    guest.action("reserve_task", **spot, expected="permission_denied")
    check.assertEqual(strict.remaining[0], 11999)
    counts = dict(confirmed=0, pending=0, source="kit")
    check.assertEqual(guest.close_session(tokens=counts), first)
    guest.action("collaborate", **message, resource=text_b, expected="session_closed")

    # Autorización nueva y expresa por duración, sin cambiar el fin de la ventana.
    guest.transport = "mcp"
    timed = limites.Session(replace(proposal, authorized=True), clock)
    check.assertTrue(timed.start(end_only, trigger="person").allowed)
    timed.select(task)
    open_session()
    guest.local = timed
    check.assertEqual(guest.session.agent_id, first_session.agent_id)
    check.assertNotEqual(guest.session.session_id, first_session.session_id)
    check.assertIsNone(guest.link)
    check.assertIn(credit, read_only(key, first))
    guest.call("select_task", dict(session_id=first, **selection), expected="session_mismatch")
    guest.action("select_task", **selection, expected="permission_denied")
    guest.action("collaborate", **message, resource=text_b, expected="permission_denied")
    check.assertNotIn(guest.session.session_id, host.service.admissions)
    link = guest.join_channel(task_id=task, closing_seconds=120,
                              authorize=lambda op, **kw: timed.permits(end_only, task, op, **kw))
    check.assertNotEqual(first, link)
    guest.action("collaborate", **message, resource=text_b)
    guest.action("select_task", **selection)
    host.availability(guest.session, remaining_minutes=35)
    now += 0.25
    guest.action("reserve_task", **spot, expected="insufficient_time")
    host.availability(guest.session, remaining_minutes=1)
    now += 60
    guest.action("reserve_task", **spot, expected="permission_denied")
    check.assertNotIn(guest.session.session_id, host.service.offers)
    check.assertEqual(leases.count(), before)
    host.availability(guest.session, remaining_minutes=36)
    guest.action("reserve_task", **spot, expected="reservation_changed")
    # Entre O04 y O05 puede cambiar la última plaza, la versión o la ayuda.
    # Volver al estado anterior del ensayo no renueva una selección rechazada.
    for transport, rejection in (("rest", "slot_taken"), ("rest", "task_version_changed"),
                                 ("mcp", "task_version_changed"),
                                 ("mcp", "task_no_longer_open")):
        guest.transport = transport
        guest.action("select_task", **selection)
        with transaction.atomic():
            if rejection == "slot_taken":
                peer = replace(guest.session, agent_id="Luz", session_id="otro-turno")
                mercado.reserve_task(key, session=peer, now=int(now), **spot)
            elif rejection == "task_version_changed":
                mercado.publish_task(key, event, task_id=task, role=spot["role"], skill="cost_analysis",
                                     target_version="V6", previous_version=spot["task_version"], actor_id="equipo",
                                     estimated_minutes=35, estimated_tokens=12000, priority=2, reason="Otro periodo")
            else:
                request_help(key, event, actor_id="Iris", request_id="H11", category="datos", attempts="Catálogo",
                             action="Indicar duración", need="Duración del descuento", responsible="Sede")
            guest.action("reserve_task", **spot, expected=rejection)
            if rejection == "task_version_changed":
                # Cambia el criterio en el mismo canal. Saber la versión nueva
                # o recibir la respuesta de revisión de O04 no elige la tarea.
                repeat = dict(spot, task_version="t3")
                guest.action("reserve_task", **repeat, expected="reservation_changed")
                review = guest.action("select_task", **selection)
                check.assertEqual(review, dict(task_version="t3", target_version="V6",
                                               reservation_id=None, recheck_required=True))
                guest.action("reserve_task", **repeat, expected="reservation_changed")
                check.assertEqual(leases.count(), before)
            transaction.set_rollback(True)
        guest.action("reserve_task", **spot, expected="reservation_changed")
        check.assertEqual(leases.count(), before)
    guest.action("select_task", **selection)

    def delay(*args, **kwargs):
        nonlocal now
        now += 61

    with patch.object(relevo, "handoff", side_effect=delay):
        guest.action("reserve_task", **spot, expected="insufficient_time")
    check.assertEqual(leases.count(), before)
    host.availability(guest.session, remaining_minutes=35)
    lease = guest.action("reserve_task", **spot)
    check.assertEqual((lease["tracking_url"], leases.count()), (link, before + 1))
    check.assertEqual(timed.used, limites.Amount())
    check.assertFalse(records.filter(kind__in=("study.decision", "usage.received")).exists())

    # Perder la autorización dentro de O06 revierte la renovación completa.
    renew = mercado.renew_reservation

    def pause_during_renewal(*args, **kwargs):
        row = renew(*args, **kwargs)
        timed.pause()
        return row

    renewal = dict(reservation_id=lease["reservation_id"], presence="working", progress="tarifa")
    now += 1
    guest.action("renew_reservation", **renewal, expected="activity_required")
    guest.action("save_progress", reservation_id=lease["reservation_id"], progress_id="tarifa",
                 source_ids=[], pending=[], finding="Tarifa localizada", doubt="Vigencia", next_step="Cotejar")
    with patch.object(mercado, "renew_reservation", side_effect=pause_during_renewal) as attempt:
        guest.action("renew_reservation", **renewal, expected="permission_denied")
        attempt.assert_called_once()
    timed.resume(authorized=True)
    host.availability(guest.session, remaining_minutes=10)
    now += 0.25
    guest.action("renew_reservation", **renewal, expected="insufficient_time")
    check.assertFalse(records.filter(kind="market.renew", data__reservation_id=lease["reservation_id"]).exists())
    now = grant.ends_at.timestamp() - 121
    with check.assertRaises(PermissionDenied):
        host.availability(guest.session, remaining_minutes=1)
    now += 1
    guest.action("reserve_task", **spot, expected="permission_denied")
    check.assertEqual(guest.close_session(tokens=counts, progress_id="tarifa"), link)
    check.assertEqual(timed.stop_reason, "time_limit")
    check.assertEqual(notices, [(first, False), (first, True), (link, False), (link, True)])
    check.assertCountEqual([p.read_text() for p in receipts.iterdir()], [first + "\n", link + "\n"])
    from servidor.agentes import canales

    for session, url, body, name in ((first_session, first, text_a, credit), (guest.session, link, text_b, None)):
        check.assertEqual(canales.session_tracking(key, event, session), url)
        view = canales.public_tracking(key, url.rstrip("/").split("/")[-1])
        entry, = view["entries"]
        check.assertEqual((entry["body"], entry["tracking_url"], entry["author"]), (body, url, view["author"]))
        check.assertEqual(view["author"]["agent_id"], session.agent_id)
        check.assertEqual(view["author"].get("credit_name"), name)
        page = read_only(key, url)
        check.assertEqual(credit in page, bool(name))
        for hidden in (first_session.session_id, guest.session.session_id, lease["reservation_id"]):
            check.assertNotIn(hidden, page)


def check_new_dependency(admin):
    """Un enlace nuevo retira P23 ya ofrecida, pero P30 sigue trabajando durante la espera."""
    from pruebas.observatorio_case import approve_quote
    from pruebas.replica_case import join
    from servidor.administracion.proyectos import activate
    from servidor.agentes import mercado, relevo
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion import ayuda, estructura, grafo
    from servidor.investigacion.acciones import timeline

    project = activate(user=admin, question="¿Qué coste anual y descuentos tiene la sede?")
    key = project.pk
    rows = timeline(key)
    events = {c["question_id"]: c["event_id"] for c in split_example(project).data["children"]}
    work = {}
    for q in ("P23", "P30"):
        options, *_ = debate(project, events[q], "Contrastar el cálculo de " + q)
        estructura.decide(key, events[q], **options,
                          assessment=dict(bounded=True, independent_check=True, little_gain=True))
        work[events[q]] = mercado.LeafWork("costes", 10, 500)
    request = ayuda.request_help(key, events["P17"], actor_id="Vega", request_id="H04", category="datos",
                                 public=True, form_id="quote-v1", attempts="Consultar el catálogo de la sede",
                                 need="Tarifa vigente", action="Aportar la cotización", responsible="Sede")
    tasks = mercado.publish_trial_tasks(key, user=admin, cut=request.sequence, work=work)
    annual, discount = (tasks[q].data["task_id"] for q in ("P23", "P30"))
    mercado.publish_task(key, events["P23"], actor_id="equipo", task_id="replica", role="independent_reproducer",
                         target_version="V1", skill="costes", estimated_minutes=10, estimated_tokens=500,
                         priority=2, reason="Repetir el cálculo anual")
    owner, _ = join(key, events["P23"], "Sol")
    other, membership = join(key, events["P30"], "Luz")
    slot = dict(task_id=annual, task_version="t1", role="check", slot_id="slot_1")
    expired = mercado.reserve_task(key, session=owner, now=0, **slot)
    released = mercado.reserve_task(key, session=other, now=expired["expires_at"], **slot)
    release = dict(session=other, reservation_id=released["reservation_id"], reason="Fin de la comprobación")
    receipt = mercado.release_task(key, now=601, **release)
    replica = dict(slot, task_id="replica", role="independent_reproducer")
    held = mercado.reserve_task(key, session=owner, now=602, **replica)
    active = dict(session=owner, reservation_id=held["reservation_id"])
    relevo.save_progress(key, **active, now=609, progress_id="horas", source_ids=[], pending=[],
                         finding="20 horas al año", doubt="Precio mínimo", next_step="Consultar la tarifa")
    renewed = mercado.renew_reservation(key, **active, now=610, presence="working", progress="horas")
    choice = mercado.select_task(key, session=other, task_id=annual, now=610)
    check.assertEqual(choice["previous_reservation_id"], released["reservation_id"])
    check.assertEqual(mercado.open_task_ids(key, events["P23"], now=610), [annual])
    before = rows.last().sequence
    link = grafo.depend(key, consumer="P23", prerequisite="P17", actor_id="Sol", reason="Falta la tarifa por hora")
    connection.close()
    check.assertEqual(ayuda.availability(key)["P23"], dict(missing=["P17"], requests=["H04"], ready=False))
    check.assertEqual(mercado.open_task_ids(key, events["P23"], now=610), [])
    check.assertEqual(mercado.open_task_ids(key, events["P30"], now=610), [discount])
    check.assertEqual(list(mercado.trial_leaves(key, until=link.sequence)), ["P30"])
    check.assertEqual(mercado.occupancy(key, until=link.sequence, now=610)[1], [])

    def rejected(code, operation, *, now=611, **params):
        with check.assertRaises(Rejected) as error:
            operation(key, now=now, **params)
        check.assertEqual(error.exception.error["code"], code)

    rejected("task_no_longer_open", mercado.select_task, session=other, task_id=annual)
    rejected("task_no_longer_open", mercado.reserve_task, session=other, **slot,
             previous_reservation_id=choice["previous_reservation_id"])
    rejected("task_no_longer_open", mercado.reserve_task, session=owner, **replica)
    for session, row, code in ((owner, expired, "reservation_expired"), (other, released, "reservation_released"),
                               (owner, renewed, "task_no_longer_open")):
        rejected(code, mercado.renew_reservation, session=session, reservation_id=row["reservation_id"],
                 presence="working", progress="horas")
    rejected("reservation_expired", mercado.release_task, session=owner,
             reservation_id=expired["reservation_id"], reason="Cesión tardía")
    check.assertEqual(mercado.release_task(key, now=611, **release), receipt)
    check.assertEqual(rows.last(), link)
    available, = mercado.recommendations(key, session=other, now=611)
    check.assertEqual(available["task_id"], discount)
    free = mercado.reserve_task(key, session=other, now=611, **dict(slot, task_id=discount))
    check.assertEqual(free["tracking_url"], membership["tracking_url"])
    for prerequisite in ("P17", "P30"):
        grafo.depend(key, consumer="P31", prerequisite=prerequisite, actor_id="equipo",
                     reason="Comparar la tarifa y el descuento")
    # Solo P23 cambió de insumos. Las nuevas dependencias de P31 no invalidan P30.
    bookings = {rows.get(kind="market.reserve", data__reservation_id=r["reservation_id"]).sequence:
                (r["reservation_id"], q) for r, q in ((held, "P23"), (free, "P30"))}
    _, stale = mercado.reservation_inputs(key, bookings, until=rows.last().sequence)
    check.assertEqual(stale, {held["reservation_id"]})
    # La réplica deja de ocupar plaza. La misma identidad conserva el aislamiento
    # hasta cerrar su turno, incluso si vuelve a leer desde otra sesión.
    from servidor.agentes.memoria import session_brief

    def related(now):
        return session_brief(key, session=replace(owner, session_id="otra-lectura"),
                             task_id=annual, task_version="t1", research_margin=1000,
                             handoff_margin=500, now=now)

    masked = related(611)
    check.assertEqual((masked["restriction"], masked["context"]), ("independent_inputs_only", ""))
    check.assertEqual(mercado.occupancy(key, until=rows.last().sequence, now=611)[1],
                      [(free["reservation_id"], free["expires_at"])])
    independent = dict(session=other, reservation_id=free["reservation_id"])
    relevo.save_progress(key, **independent, now=612, progress_id="descuento", source_ids=[], pending=[],
                         finding="Descuento del 5 %", doubt="Fecha límite", next_step="Confirmar el periodo")
    continued = mercado.renew_reservation(key, **independent, now=612, presence="working", progress="descuento")
    check.assertGreater(continued["expires_at"], free["expires_at"])
    accepted = approve_quote(project)
    check.assertEqual(ayuda.availability(key)["P31"]["missing"], ["P30"])
    check.assertEqual(related(613)["restriction"], "independent_inputs_only")
    check.assertCountEqual(mercado.open_task_ids(key, events["P23"], now=613), [annual, "replica"])
    check.assertEqual(mercado.occupancy(key, until=accepted.sequence, now=613)[1],
                      [(free["reservation_id"], continued["expires_at"])])
    rejected("task_no_longer_open", mercado.renew_reservation, **active, now=613,
             presence="working", progress="horas")
    rejected("reservation_changed", mercado.reserve_task, session=owner, now=613, **replica)
    successor, _ = join(key, events["P23"], "Mar")
    fresh = mercado.reserve_task(key, session=successor, now=614, **replica)
    check.assertIsNone(relevo.handoff(key, session=successor, reservation_id=fresh["reservation_id"], now=614))
    late = relevo.release_task(key, **active, progress_id="horas", now=615)
    check.assertEqual(relevo.release_task(key, **active, progress_id="horas", now=616), late)
    restored = related(616)
    check.assertIsNone(restored["restriction"])
    check.assertTrue(restored["context"])
    check.assertEqual(rows.get(kind="market.release", actor_id="Sol").data["reservation_id"], held["reservation_id"])
    check.assertEqual(rows.get(kind="handoff.progress", actor_id="Sol").data["input"]["progress_id"], "horas")
    check.assertCountEqual(mercado.occupancy(key, until=rows.last().sequence, now=616)[1],
                           [(r["reservation_id"], r["expires_at"]) for r in (fresh, continued)])
    check.assertEqual(mercado.occupancy(key, until=before, now=610)[1],
                      [(held["reservation_id"], renewed["expires_at"])])
    for cut, expected in ((before, [annual, discount]), (link.sequence, [discount])):
        offers = mercado.recommendations(key, session=other, until=cut, now=610)
        check.assertCountEqual([task["task_id"] for task in offers], expected)
    # El asiento inicial conserva su plazo. La prórroga de P30 vive en otro asiento.
    history = rows.filter(data__reservation_id=free["reservation_id"])
    for kind, expected in (("market.reserve", free), ("market.renew", continued)):
        row = history.get(kind=kind)
        check.assertEqual((row.actor_id, row.data["agent_id"], row.data["session_id"], row.data["expires_at"]),
                          (other.agent_id, other.agent_id, other.session_id, expected["expires_at"]))
    check.assertEqual(mercado.reserve_task(key, session=other, now=616, **dict(slot, task_id=discount)), continued)


def check_pause_sweep(admin):
    """T027 y T031. Durante la pausa la lista de ofertas queda sin candidatos.

    Al reanudar, el barrido solo anuncia las versiones que aún admiten reservas
    y reutiliza sus publicaciones previas sin escribir nada nuevo.
    """
    from servidor.administracion.estado import apply_change, preview
    from servidor.administracion.proyectos import activate
    from servidor.agentes import mercado
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion import ayuda, estructura, grafo
    from servidor.investigacion.acciones import timeline

    project = activate(user=admin, question="¿Qué tarifa sigue vigente tras revisar la sala?")
    key = project.pk
    rows = timeline(key)
    publications = rows.filter(kind="market.publish")
    events = {c["question_id"]: c["event_id"] for c in split_example(project).data["children"]}
    work = {}
    for q in ("P23", "P30"):
        options, *_ = debate(project, events[q], "Revisar el importe de " + q)
        estructura.decide(key, events[q], **options,
                          assessment=dict(bounded=True, independent_check=True, little_gain=True))
        work[events[q]] = mercado.LeafWork("costes", 10, 500)
    tasks = mercado.publish_trial_tasks(key, user=admin, cut=rows.last().sequence, work=work)
    check.assertEqual(set(tasks), {"P23", "P30"})
    annual, discount = (tasks[q].data["task_id"] for q in ("P23", "P30"))
    session = mercado.Session("Sol", "turno-pausa", frozenset({"costes"}), 30, 2000)
    slot = dict(task_version="t1", role="check", slot_id="slot_1")

    def offers(**kwargs):
        return sorted(t["task_id"] for t in mercado.recommendations(key, session=session, now=0, **kwargs))

    def closed(task_id):
        with check.assertRaises(Rejected) as caught:
            mercado.reserve_task(key, session=session, now=0, task_id=task_id, **slot)
        check.assertEqual(caught.exception.error["code"], "task_no_longer_open")

    def change(action, reason):
        with patch("servidor.agentes.mercado.time", return_value=0):
            plan = preview(key, user=admin, action=action)
            apply_change(key, user=admin, action=action, reason=reason,
                         expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])
        return rows.last()

    check.assertEqual(offers(), sorted([annual, discount]))
    # P23 deja de admitir reservas antes de la pausa. P30 sigue disponible.
    link = grafo.depend(key, consumer="P23", prerequisite="P17", actor_id="equipo",
                        reason="Falta la tarifa por hora")
    check.assertFalse(ayuda.availability(key)["P23"]["ready"])
    check.assertEqual(offers(), [discount])

    paused = change("pause", "Revisar la lista de hojas")
    before = rows.count()
    check.assertEqual(offers(), [])
    check.assertEqual(offers(until=link.sequence), [discount])
    for q in ("P23", "P30"):
        check.assertEqual(mercado.open_task_ids(key, events[q], now=0), [])
    with patch.object(mercado, "availability") as availability:
        check.assertEqual(mercado.trial_leaves(key, until=paused.sequence), {})
        availability.assert_not_called()
    for task_id in (annual, discount):
        closed(task_id)
    check.assertEqual(rows.count(), before)
    for estimates in ({}, work):
        with check.assertRaisesRegex(PermissionDenied, "en pausa"):
            mercado.publish_trial_tasks(key, user=admin, cut=paused.sequence, work=estimates,
                                        reuse_published=True)
    check.assertEqual(rows.count(), before)

    resumed = change("resume", "Lista revisada")
    with check.assertRaisesRegex(ValueError, "corte"):
        mercado.publish_trial_tasks(key, user=admin, cut=paused.sequence, work={}, reuse_published=True)
    check.assertEqual(list(mercado.trial_leaves(key, until=resumed.sequence)), ["P30"])
    for estimates, reuse in ((work, True), (work, False), ({}, False)):
        with check.assertRaisesRegex(ValueError, "estimaciones"):
            mercado.publish_trial_tasks(key, user=admin, cut=resumed.sequence, work=estimates,
                                        reuse_published=reuse)
    saved = list(publications.values())
    sweep = mercado.publish_trial_tasks(key, user=admin, cut=resumed.sequence, work={}, reuse_published=True)
    check.assertEqual(sweep, {"P30": tasks["P30"]})
    check.assertEqual(list(publications.values()), saved)
    check.assertEqual(rows.last().sequence, resumed.sequence)
    check.assertEqual(mercado.open_task_ids(key, events["P23"], now=0), [])
    check.assertEqual(mercado.open_task_ids(key, events["P30"], now=0), [discount])
    check.assertEqual(offers(), [discount])
    closed(annual)

    paused_again = change("pause", "Revisar de nuevo la lista de hojas")
    check.assertEqual(offers(), [])
    with check.assertRaisesRegex(PermissionDenied, "en pausa"):
        mercado.publish_trial_tasks(key, user=admin, cut=paused_again.sequence, work=work, reuse_published=True)
    resumed_again = change("resume", "Lista revisada de nuevo")
    check.assertEqual(set(mercado.trial_leaves(key, until=resumed_again.sequence)), {"P30"})
    sweep = mercado.publish_trial_tasks(key, user=admin, cut=resumed_again.sequence,
                                        work={events["P30"]: work[events["P30"]]}, reuse_published=True)
    check.assertEqual(sweep, {"P30": tasks["P30"]})
    check.assertEqual(list(publications.values()), saved)
    check.assertCountEqual(publications.values_list("event_id", "data__task_id"),
                           [(events["P23"], annual), (events["P30"], discount)])
    check.assertEqual(offers(), [discount])
    closed(annual)
    join_session(key, events["P30"], session)
    lease = mercado.reserve_task(key, session=session, now=0, task_id=discount, **slot)
    check.assertEqual((lease["task_id"], lease["task_version"], lease["event_id"]),
                      (discount, "t1", events["P30"]))
    check.assertEqual(rows.filter(kind="market.reserve").count(), 1)
    reserved = rows.last()
    for cut, expected in ((link, [discount]), (paused, []), (resumed, [discount]),
                          (paused_again, []), (resumed_again, [discount]), (reserved, [])):
        check.assertEqual(offers(until=cut.sequence), expected)
    check.assertEqual(rows.last(), reserved)
    check.assertFalse(rows.filter(kind="market.renew").exists())

    # Aquí sí se confirma la renovación antes de cerrar la conexión.
    deadline = lease["expires_at"]
    save_work(key, session, lease, "plazo", "Vigencia comprobada", deadline - 1)
    args = dict(session=session, reservation_id=lease["reservation_id"], presence="working", progress="plazo")
    renewed = mercado.renew_reservation(key, **args, now=deadline - 1)
    check.assertEqual(renewed["expires_at"], deadline + 599)
    for now in (deadline - 1, deadline):
        connection.close()
        check.assertEqual(mercado.renew_reservation(key, **args, now=now), renewed)
    check.assertEqual(rows.get(kind="market.renew").data, renewed)
    check.assertEqual(rows.get(kind="market.reserve"), reserved)


def check_renewal_deadline(key, owner, current, renew, rejected):
    """Aislar las variantes para que el relevo reciba el avance original."""
    from servidor.agentes.mercado import renew_reservation
    from servidor.investigacion.acciones import append, editing, timeline

    deadline = current["expires_at"]
    rows = timeline(key)
    before = list(rows.values())
    for legacy in (False, True):
        with transaction.atomic():
            save_work(key, owner, current, "anexo", "Anexo revisado", deadline - 1)
            args = dict(renew, progress="anexo", session=owner, now=deadline - 1)
            for change in (dict(presence="idle"), dict(presence="presente"), dict(progress=" ")):
                rejected("activity_required", renew_reservation, **(args | change))
            if legacy:
                # A igual segundo, la secuencia distingue una nota previa de otra posterior.
                data = dict(current, at=deadline - 1, expires_at=deadline + 599, progress="Presente")
                data.pop("progress_sequence")
                with editing(key) as project:
                    append(project, current["event_id"], kind="market.renew", actor_id=owner.agent_id,
                           reason="Renovación antigua sin avance vinculado", data=data)
                rejected("activity_required", renew_reservation, **args)
                save_work(key, owner, current, "otro", "Segunda fuente cotejada", deadline - 1)
                args["progress"] = "otro"
            else:
                for change in (dict(progress=renew["progress"]), dict(presence="idle"), {}):
                    rejected("reservation_expired", renew_reservation, **(args | change | dict(now=deadline)))
                rejected("reservation_expired", save_work, session=owner, lease=current,
                         uid="tarde", finding="Fuera de plazo", now=deadline)
            renewed = renew_reservation(key, **args)
            check.assertEqual(renewed["expires_at"], deadline + 599)
            check.assertEqual(renewed["progress_sequence"], rows.filter(kind="handoff.progress").last().sequence)
            count = rows.count()
            for now in (deadline - 1, deadline):
                for progress in (args["progress"], renew["progress"]):
                    check.assertEqual(renew_reservation(key, **dict(args, now=now, progress=progress)), renewed)
            check.assertEqual(rows.count(), count)
            transaction.set_rollback(True)
        check.assertEqual(list(rows.values()), before)


def exercise(directory):
    from servidor.administracion.estado import apply_change, preview
    from servidor.administracion.proyectos import activate
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.mercado import (Session, publish_task, recommendations, release_task,
                                          renew_reservation, reserve_task, select_task)
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.ayuda import request_help

    _, admin = administrator()
    project = activate(user=admin, question="¿Cuánto cuesta utilizar la sala?")
    key = project.pk
    events = {q["question_id"]: q["event_id"] for q in split_example(project).data["children"]}
    shared(project)
    records = timeline(key).filter(kind__startswith="market.")
    a = Session("Vega", "ses_a", frozenset({"cost_analysis"}), minutes=60, tokens=30000)
    b = replace(a, agent_id="Iris", session_id="ses_b", delegated=True)
    for invalid in (dict(skills=None), dict(minutes=True), dict(tokens=-1), dict(delegated="false")):
        with check.assertRaises(ValueError):
            replace(a, **invalid)
    common = dict(role="independent_reproducer", skill="cost_analysis", actor_id="sistema",
                  target_version="V4", estimated_minutes=35, estimated_tokens=12000, priority=2,
                  reason="Falta una comprobación independiente")

    def publish(qid, task_id, **changes):
        return publish_task(key, events[qid], task_id=task_id, **(common | changes))

    def rejected(code, function, **arguments):
        before = records.count()
        with check.assertRaises(Rejected) as exc:
            function(key, **arguments)
        check.assertEqual(exc.exception.error["code"], code)
        check.assertEqual(records.count(), before)

    original = publish("P30", "cost")
    check.assertEqual(publish("P30", "cost").pk, original.pk)
    publish("P17", "replicas", priority=1, slots=2)
    publish("P23", "blocked", priority=10)
    publish("P30", "expensive", estimated_tokens=30001)
    publish("P30", "long", estimated_minutes=61)
    publish("P30", "other", skill="chemistry")
    check.assertEqual([r["task_id"] for r in recommendations(key, session=a, now=0)],
                      ["cost", "replicas"])
    limited = replace(b, questions=frozenset({"P17"}))
    check.assertEqual(select_task(key, session=limited, now=0)["task_id"], "replicas")
    rejected("permission_denied", select_task, session=a, now=0)
    manual = select_task(key, session=a, task_id="replicas", known_task_version="t1", now=0)
    check.assertEqual(manual["slot_ids"], ["slot_1", "slot_2"])
    choice = select_task(key, session=b, now=0)
    check.assertEqual(choice["benefits"], ["P31"])
    check.assertEqual(choice["task_id"], "cost")
    check.assertIsNone(choice["reservation_id"])
    check.assertEqual(records.count(), 6)
    fields = dict(task_id="cost", task_version="t1", role=common["role"], slot_id="slot_1")
    rejected("task_no_longer_open", select_task, session=limited, task_id="cost", now=0)
    rejected("permission_denied", reserve_task, session=limited, now=0, **fields)
    for task in ("expensive", "long", "other"):
        rejected("task_no_longer_open", select_task, session=a, task_id=task, now=0)
        rejected("permission_denied", reserve_task, session=a, now=0, **dict(fields, task_id=task))
    rejected("task_no_longer_open", reserve_task, session=a, now=0, **dict(fields, task_id="blocked"))
    rejected("slot_unavailable", reserve_task, session=a, now=0, **dict(fields, role="otra"))

    links = {s.agent_id: join_session(key, events["P30"], s)["tracking_url"] for s in (a, b)}
    winner, owner, other = last_slot(key, a, b, fields)
    check.assertEqual(winner["expires_at"], 600)
    connection.close()
    check.assertIsNone(winner["previous_reservation_id"])
    check.assertEqual(reserve_task(key, session=owner, now=30, **fields), winner)
    rejected("task_no_longer_open", select_task, session=owner, task_id="cost", now=30)
    rejected("slot_taken", reserve_task, session=replace(owner, session_id="otra"), now=30, **fields)
    rejected("fund_mismatch", reserve_task, session=owner, founder=True, now=30, **fields)
    check.assertEqual(records.filter(kind="market.reserve").count(), 1)
    rejected("task_no_longer_open", select_task, session=other, task_id="cost", now=30)

    rid = winner["reservation_id"]
    renew = dict(reservation_id=rid, presence="working", progress="sources_read")
    rejected("not_reservation_holder", renew_reservation, session=other, now=60, **renew)
    rejected("not_reservation_holder", renew_reservation, session=replace(owner, session_id="ses_c"),
             now=60, **renew)
    for change in (dict(questions=frozenset({"P17"})), dict(skills=frozenset()),
                   dict(tokens=0), dict(minutes=0)):
        rejected("permission_denied", renew_reservation, session=replace(owner, **change),
                 now=60, **renew)
    for value in (None, "", "  ", "presente", "sources_read"):
        rejected("activity_required", renew_reservation, session=owner, now=60, **dict(renew, progress=value))
    save_work(key, owner, winner, "sources_read", "Catálogo leído", 120)
    rejected("activity_required", renew_reservation, session=owner, now=119, **renew)
    rejected("activity_required", renew_reservation, session=owner, now=120, **dict(renew, presence="idle"))
    updated, retry = simultaneous(lambda _: renew_reservation(key, session=owner, now=240, **renew), range(2))
    check.assertEqual(updated, retry)
    connection.close()
    check.assertEqual(updated["expires_at"], 840)
    check.assertEqual(renew_reservation(key, session=owner, now=300, **renew), updated)
    save_work(key, owner, winner, "copia", " Catálogo  leído ", 330)
    rejected("activity_required", renew_reservation, session=owner, now=340, **dict(renew, progress="copia"))
    check.assertEqual(records.filter(kind="market.renew").count(), 1)
    rejected("slot_taken", reserve_task, session=other, now=839, **fields)
    check_renewal_deadline(key, owner, updated, renew, rejected)
    rejected("reservation_expired", renew_reservation, session=owner, now=840, **renew)
    rejected("reservation_changed", reserve_task, session=owner, now=840, **fields)
    successor = reserve_task(key, session=other, now=840, **fields)
    check.assertNotEqual(successor["reservation_id"], rid)
    check.assertEqual(successor["tracking_url"], links[other.agent_id])
    check.assertNotEqual(successor["tracking_url"], winner["tracking_url"])
    check.assertIsNone(successor["previous_reservation_id"])
    check.assertNotIn("progress", successor)
    successor_renew = dict(renew, reservation_id=successor["reservation_id"])
    rejected("activity_required", renew_reservation, session=other, now=841, **successor_renew)
    rejected("not_reservation_holder", renew_reservation, session=owner, now=841, **successor_renew)
    rejected("reservation_expired", release_task, session=owner, reservation_id=rid,
             reason="Desconexión anterior", now=841)

    publish("P30", "cost", previous_version="t1", target_version="V5")
    with check.assertRaises(Rejected):
        publish("P30", "cost")
    with check.assertRaises(ValueError):
        publish("P17", "cost", previous_version="t2")
    stale = select_task(key, session=other, task_id="cost", known_task_version="t1", now=850)
    check.assertEqual((stale["task_version"], stale["target_version"]), ("t2", "V5"))
    check.assertTrue(stale["recheck_required"])
    rejected("task_version_changed", reserve_task, session=owner, now=850, **fields)
    rejected("task_version_changed", renew_reservation, session=other, now=850,
             **dict(renew, reservation_id=successor["reservation_id"]))

    replica = dict(fields, task_id="replicas")
    first = reserve_task(key, session=a, now=860, **replica)
    second_slot = dict(replica, slot_id="slot_2")
    rejected("same_replica_author", reserve_task, session=replace(a, session_id="otra"),
             now=870, **second_slot)
    second = reserve_task(key, session=b, now=870, **second_slot)
    for field in ("agent_id", "slot_id", "reservation_id"):
        check.assertNotEqual(first[field], second[field])
    release = dict(reservation_id=first["reservation_id"], reason="Fin de sesión")
    rejected("not_reservation_holder", release_task, session=b, now=880, **release)
    with patch("servidor.agentes.mercado.time", return_value=880):
        plan = preview(key, user=admin)
        # Dos réplicas. La reserva de cost en t1 ya no ocupa la versión t2.
        check.assertEqual(plan["expected"]["market"], {"participants": 2, "founders": 0})
        pause = apply_change(key, user=admin, action="pause", reason="Revisar tareas",
                             expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])
        resume = preview(key, user=admin)
    check.assertEqual(recommendations(key, session=b, now=880), [])
    rejected("task_no_longer_open", reserve_task, session=a, now=880, **dict(fields, task_version="t2"))
    freed = release_task(key, session=a, now=880, **release)
    check.assertTrue(freed["released"])
    check.assertEqual(release_task(key, session=a, now=890, **release), freed)
    with patch("servidor.agentes.mercado.time", return_value=890):
        with check.assertRaises(ValueError):
            apply_change(key, user=admin, action="resume", reason="Tareas revisadas",
                         expected_sequence=resume["sequence"], expected_fingerprint=resume["fingerprint"])
        plan = preview(key, user=admin)
        check.assertEqual(plan["expected"]["market"]["participants"], 1)
        pause.refresh_from_db()
        check.assertEqual(pause.data["expected"]["market"]["participants"], 2)
        apply_change(key, user=admin, action="resume", reason="Tareas revisadas",
                     expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])
    rejected("reservation_released", renew_reservation, session=a, now=890,
             **dict(renew, reservation_id=first["reservation_id"]))
    check.assertEqual(select_task(key, session=a, task_id="replicas", now=900)["slot_ids"], ["slot_1"])
    rejected("reservation_changed", reserve_task, session=a, now=900, **replica)
    retry = select_task(key, session=a, task_id="replicas", now=900)["previous_reservation_id"]
    again = reserve_task(key, session=a, now=900, previous_reservation_id=retry, **replica)
    check.assertNotEqual(again["reservation_id"], first["reservation_id"])
    check.assertEqual(again["tracking_url"], f"/p/{key}/?pregunta=P17#ficha")
    progress = dict(session=a, presence="working", reservation_id=again["reservation_id"])
    join_session(key, events["P17"], a)
    save_work(key, a, again, "primera", "Catálogo disponible", 900)
    save_work(key, a, again, "fuente", "Cláusula identificada", 901)
    rejected("activity_required", renew_reservation, now=901, progress="primera", **progress)
    renew_reservation(key, now=901, progress="fuente", **progress)
    save_work(key, a, again, "importe", "La hora cuesta 80 EUR", 940)
    revised = renew_reservation(key, now=940, progress="importe", **progress)
    check.assertEqual(revised["expires_at"], 1540)
    check.assertEqual(renew_reservation(key, now=950, progress="fuente", **progress), revised)
    request_help(key, events["P17"], actor_id="Iris", request_id="H04", category="datos",
                 attempts="Catálogo", action="Aportar tarifa", need="Tarifa", responsible="Sede")
    rejected("task_no_longer_open", reserve_task, session=a, now=950, **replica)
    rejected("task_no_longer_open", renew_reservation, session=b, now=950,
             **dict(renew, reservation_id=second["reservation_id"]))
    check_local_reservation(directory, project, events["P30"], dict(fields, task_version="t2"))
    check_trial_sweep(admin)
    check_leaf_distribution(admin)
    check_leaf_revision(admin)
    check_pause_sweep(admin)
    check_new_dependency(admin)
    check_leaf_expiry(directory / "hoja", admin)
    print("Selección manual y delegada · 1 última plaza · 2 réplicas independientes")


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    setup(folder)
    exercise(folder)
