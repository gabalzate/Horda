"""T015/T024/T027/T038. Ofertas y permisos ficticios del anfitrión local."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import sys
from threading import Barrier
from time import time
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import connections

from pruebas.graph_case import shared
from pruebas.portal_case import administrator, check, client, grant_control, setup, submit
from pruebas.structure_case import split_example


def candidate(task, agent, **changes):
    from servidor.agentes.mercado import Session
    from servidor.integridad.independencia import Evidence, Observation
    from servidor.investigacion.asignacion_aportes import Reviewer

    session = Session(agent, "turno-" + agent, frozenset({task.skill}), 10, 200, delegated=True)
    links = dict(author_operator=Observation("distinct", "L1"), founder_operator=Observation("distinct", "L2"),
                 conflict=Observation("none_found", "L3"), exposure=Observation("none_found", "L4"))
    evidence = Evidence(task.target_version, agent, frozenset({"Autor"}), frozenset({"Fundador"}), links)
    return replace(Reviewer(session, "local", evidence, [], False, Observation("distinct", "L5")), **changes)


def permission(task, reviewer):
    from servidor.investigacion.asignacion_aportes import Access
    return Access(reviewer.session.agent_id, reviewer.session.session_id, reviewer.environment, task.target_version)


def simultaneous(operation, values):
    barrier = Barrier(len(values), timeout=8)

    def run(value):
        try:
            barrier.wait()
            return operation(value)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=len(values)) as pool:
        return list(pool.map(run, values))


def public_call(admin):
    from pruebas.validacion_aportes_case import CASES, draft
    from servidor.administracion.models import PublicSource
    from servidor.administracion.proyectos import activate
    from servidor.agentes.mercado import recommendations
    from servidor.agentes.models import FounderEvent
    from servidor.integridad.independencia import Observation
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import timeline

    project = activate(user=admin, question="¿Qué tarifa se aplica?")
    key = project.pk
    event = next(c["event_id"] for c in split_example(project).data["children"] if c["question_id"] == "P17")
    shared(project)
    call = ayuda.request_help(key, event, actor_id="Vega", request_id="H04", category="datos", public=True,
                              form_id="quote-v1", attempts="Catálogo", need="Precio", action="Cotización",
                              responsible="Equipo")
    url = f"/p/{key}/ayuda/H04/{event}/"
    author = client()
    data = draft(author.get(url))
    data.update(citation="https://campus.example.org/cotizaciones/sede-sur.pdf",
                passage="Sede Sur, 2032. Sala y luz. Turno completo de 3 horas.",
                **{"answer_" + k: v for k, v in CASES[1][3].items()})
    records = timeline(key)
    previous = records.count()

    def failure(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("Corte tras guardar la tarea")

    original = ayuda._receive
    with patch.object(ayuda, "_receive", failure), check.assertRaises(RuntimeError):
        submit(author, url, data)
    check.assertEqual(records.count(), previous)
    check.assertFalse(PublicSource.objects.filter(event_id=event).exists())

    def send(fields):
        browser = client()
        browser.cookies.update(author.cookies)
        return submit(browser, url, fields).url

    path, repeated = simultaneous(send, [data, data])
    check.assertEqual(path, repeated)
    check.assertEqual(records.count(), previous + 1)
    check.assertEqual(PublicSource.objects.filter(event_id=event).count(), 1)
    response = records.get(kind="help.response")
    case = ayuda.requests(key)["H04"]
    task, = case["validations"].values()
    check.assertEqual((task.skill, task.task_id), ("cost_analysis", str(response.pk)))
    check.assertEqual(ayuda.requests(key, until=call.sequence)["H04"]["validations"], {})
    check.assertTrue(ayuda.availability(key)["P30"]["ready"])
    check.assertFalse(ayuda.availability(key)["P23"]["ready"])
    check.assertEqual(recommendations(key, session=candidate(task, "Iris").session), [])
    # El modo de ensayo sin selección tampoco acredita a un fundador ni a un alias ambiguo.
    direct = dict(response_sequence=response.sequence, accepted=True, reason="Sin comprobar", consumers=[])
    with patch.object(FounderEvent, "owns_identity", return_value=True), check.assertRaises(PermissionDenied):
        ayuda.verify(key, "H04", actor_id="Atlas", **direct)
    with check.assertRaises(PermissionDenied):
        ayuda.verify(key, "H04", actor_id="Vega ", **direct)
    empty = reviews.assign(key, task, candidates=[], now=1)
    check.assertIsNone(empty.data["agent_id"])
    check.assertEqual(reviews.assign(key, task, candidates=[], now=2).pk, empty.pk)
    check.assertIsNone(ayuda.requests(key)["H04"]["accepted"])

    def modified(agent, **changes):
        person = candidate(task, agent)
        return replace(person, session=replace(person.session, **changes))

    unseen = candidate(task, "SinContraste")
    del unseen.evidence.links["exposure"]
    shared_operator = candidate(task, "MismoOperador")
    shared_operator.evidence.links["author_operator"] = Observation("shared", "L8")
    wrong = candidate(task, "OtraVersión")
    rejected = [
        candidate(task, "Autor"), candidate(task, "Vega"), candidate(task, "Fundador"),
        candidate(task, "Declarado", declaration=["financial"]), candidate(task, "Omisión", declaration=None),
        candidate(task, "Expuesto", prior_exposure=True), candidate(task, "Visitante", requester_operator=None),
        candidate(task, "Común", requester_operator=Observation("shared", "L6")),
        modified("OtraRama", questions=frozenset({"P30"})), modified("SinSaldo", tokens=0),
        modified("SinTiempo", minutes=0), modified("SinDelegar", delegated=False),
        modified("SinEspecialidad", skills=frozenset({"document_review"})),
        replace(wrong, evidence=replace(wrong.evidence, manifest_sha256="0"*64)), unseen, shared_operator,
    ]
    denied = reviews.assign(key, task, candidates=rejected, now=3)
    check.assertIsNone(denied.data["agent_id"])
    check.assertEqual(reviews.assign(key, task, candidates=reversed(rejected), now=4).pk, denied.pk)
    reasons = {x["agent_id"]: x["reasons"] for x in denied.data["denied"]}
    check.assertEqual(len(reasons), len(rejected))
    for agent, reason in (("Autor", "self_check"), ("Vega", "requester_conflict"),
                          ("Fundador", "internal_review"), ("Expuesto", "prior_exposure"),
                          ("SinContraste", "exposure_unchecked"), ("Común", "requester_operator_shared")):
        check.assertIn(reason, reasons[agent])
    # Un cambio de sesión no deshace ni la exposición registrada ni la autoría acreditada.
    returning = modified("Expuesto", session_id="nueva")
    author_again = candidate(task, "Autor")
    author_again = replace(author_again, evidence=replace(author_again.evidence, authors=frozenset({"Otro"})))
    retry = reviews.assign(key, task, candidates=[returning, author_again], now=4)
    check.assertIsNone(retry.data["agent_id"])
    options = [candidate(task, "Iris"), candidate(task, "Nara")]
    attempts = simultaneous(lambda person: reviews.assign(key, task, candidates=[person], now=5), options)
    lease = attempts[0]
    check.assertEqual(lease.pk, attempts[1].pk)
    check.assertEqual(records.filter(kind="validation.selection").count(), 4)
    for offers in (options, list(reversed(options))):
        connections.close_all()
        kept = reviews.assign(key, task, candidates=offers, now=lease.data["at"])
        check.assertEqual((kept.pk, kept.data["agent_id"], kept.data["at"], kept.data["expires_at"]),
                          (lease.pk, lease.data["agent_id"], lease.data["at"], lease.data["expires_at"]))
    check.assertEqual(records.filter(kind="validation.selection").count(), 4)
    graph = reviews.snapshot(key)
    expiry = lease.data["expires_at"]
    for instant, occupied in ((expiry - 1, [(str(lease.pk), expiry)]), (expiry, [])):
        with patch.object(reviews, "time", return_value=instant):
            check.assertEqual(reviews.occupied_reviews(graph), occupied)
            check.assertEqual(reviews.selections(key)[task.target_version], lease)
    winner, = [person for person in options if person.session.agent_id == lease.data["agent_id"]]
    chosen = dict(reviewer=winner, reservation_id=str(lease.pk), now=6)
    check.assertEqual(reviews.read_evidence(key, task, **chosen)["answers"], CASES[1][3])
    decision = dict(response_sequence=response.sequence, accepted=False, reason="Confirma la duración",
                    consumers=[], pending_fields=["duration"])
    with check.assertRaises(PermissionDenied):
        ayuda.verify(key, "H04", actor_id=winner.session.agent_id, **decision)
    review = ayuda.verify(key, "H04", **chosen, **decision)
    check.assertEqual(reviews.pending_tasks(key), [])
    check.assertEqual(review.data["target_version"], task.target_version)
    # El dictamen ya cerró la versión anterior en ambos órdenes del cruce.
    def cross(operation):
        if operation == "clarify":
            return submit(author, path + "completar/",
                          dict(review=str(review.pk), answer_duration="3")).status_code
        with check.assertRaisesRegex(ValueError, "La tarea ya no está abierta"):
            reviews.assign(key, task, candidates=options, now=7)

    status, _ = simultaneous(cross, ["clarify", "assign"])
    check.assertEqual(status, 302)
    updated = ayuda.requests(key)["H04"]["validations"][response.sequence]
    check.assertEqual(updated.task_id, task.task_id)
    check.assertNotEqual(updated.target_version, task.target_version)
    check.assertEqual(reviews.pending_tasks(key), [updated])
    check.assertEqual(ayuda.requests(key, until=review.sequence)["H04"]["validations"][response.sequence], task)
    check.assertEqual(reviews.pending_tasks(key, until=lease.sequence), [task])
    check.assertEqual(reviews.pending_tasks(key, until=review.sequence), [])
    check.assertEqual(reviews.pending_tasks(key, until=updated.evidence_sequence), [updated])
    with patch.object(reviews, "time", return_value=expiry - 1):
        for cut, occupied in ((lease.sequence, [(str(lease.pk), expiry)]), (updated.evidence_sequence, [])):
            check.assertEqual(reviews.selections(key, until=cut), {task.target_version: lease})
            check.assertEqual(reviews.occupied_reviews(reviews.snapshot(key, until=cut)), occupied)
    # La aclaración invalida la plaza, pero no permite sustituir la sesión por un nombre.
    with check.assertRaises(PermissionDenied):
        ayuda.verify(key, "H04", actor_id=winner.session.agent_id,
                     clarification_sequence=updated.evidence_sequence, **direct)
    with check.assertRaises(ValueError):
        reviews.assign(key, task, candidates=options, now=7)
    with check.assertRaises(ValueError):
        reviews.read_evidence(key, task, **chosen)
    with check.assertRaises(PermissionDenied):
        reviews.read_evidence(key, updated, **chosen)
    check.assertIsNone(reviews.assign(key, updated, candidates=options, now=7).data["agent_id"])
    # Una oferta con la huella corregida tampoco borra un conflicto ya documentado.
    prior = reviews.assign(key, updated, candidates=[candidate(updated, "Expuesto"),
                                                     candidate(updated, "Declarado")], now=7)
    check.assertIsNone(prior.data["agent_id"])
    check.assertCountEqual([entry["reasons"] for entry in prior.data["denied"]],
                           [["prior_exposure"], ["declared_conflict"]])
    fresh = candidate(updated, "Luz")
    new = reviews.assign(key, updated, candidates=[fresh], now=8)
    revision = dict(reviewer=fresh, reservation_id=str(new.pk), now=9)
    check.assertEqual(reviews.read_evidence(key, updated, **revision)["answers"]["duration"], "3")
    final = dict(response_sequence=response.sequence, clarification_sequence=updated.evidence_sequence,
                 accepted=True, reason="La fuente confirma la duración.", consumers=["P23", "P31"])
    with check.assertRaises(ValueError):
        ayuda.verify(key, "H04", **revision, **final)
    final["excerpts"] = ("Sede Sur, 2032. Sala y luz.", "Turno completo de 3 horas.")
    with check.assertRaises(PermissionDenied):
        ayuda.verify(key, "H04", **dict(chosen, now=9), **final)
    result = ayuda.verify(key, "H04", **revision, **final)
    check.assertEqual(ayuda.verify(key, "H04", **revision, **final), result)
    check.assertEqual(reviews.pending_tasks(key), [])
    check.assertEqual(ayuda.availability(key)["P31"]["missing"], ["P30"])
    check.assertTrue(ayuda.availability(key)["P23"]["ready"])
    with check.assertRaises(ValueError):
        reviews.assign(key, updated, candidates=[fresh], now=10)
    check.assertEqual(submit(author, url, data).url, path)
    check.assertEqual(records.filter(kind="help.response").count(), 1)
    public = author.get(path).content.decode() + author.get(f"/p/{key}/").content.decode()
    for entry in (str(new.pk), "SinEspecialidad", "turno-Luz", task.target_version, updated.target_version):
        check.assertNotIn(entry, public)
    print("H04 · 1 tarea · 2 versiones · 16 exclusiones · 1 plaza concurrente")

    interrupted_selection(project, event)


def interrupted_selection(project, event):
    """El corte de la selección deja pendiente el aporte espontáneo ya confirmado."""
    from servidor.administracion.fuentes import submit_source
    from servidor.investigacion import asignacion_aportes as reviews
    from servidor.investigacion.acciones import timeline

    key = project.pk
    source = submit_source(project_id=key, event_id=event, contribution_id=str(uuid4()),
                           citation="https://campus.example.org/fuente.pdf")
    task = reviews.record_source(source)
    check.assertEqual(reviews.pending_tasks(key), [task])
    rows = timeline(key).filter(kind="validation.selection", data__task_id=task.task_id)
    offer = candidate(task, "Luz")
    original_append = reviews.append

    def fail_selection(*args, **fields):
        record = original_append(*args, **fields)
        if fields["kind"] == "validation.selection":
            check.assertEqual(record.data["agent_id"], "Luz")
            raise RuntimeError("Corte al anexar la selección")
        return record

    with patch.object(reviews, "append", side_effect=fail_selection):
        with check.assertRaisesRegex(RuntimeError, "Corte al anexar la selección"):
            reviews.assign(key, task, candidates=[offer], now=11)
    connections.close_all()
    check.assertEqual(reviews.pending_tasks(key), [task])
    check.assertFalse(rows.exists())
    check.assertNotIn(task.target_version, reviews.selections(key))
    assigned = reviews.assign(key, task, candidates=[offer], now=12)
    check.assertEqual(assigned.data["agent_id"], "Luz")
    check.assertEqual(reviews.assign(key, task, candidates=[offer], now=12), assigned)
    check.assertEqual(rows.get(), assigned)


def conflicting_offers(key, task, author, requester, instant):
    """Las restricciones de una sesión no deben ocultar conflictos de la identidad."""
    from servidor.integridad.independencia import Observation
    from servidor.investigacion import asignacion_aportes as reviews

    unknown = candidate(task, "Mixta")
    unknown = replace(unknown, evidence=replace(unknown.evidence, authors=frozenset({"Autor", "visitante"})))
    financial = candidate(task, "SinSaldo", declaration=["financial"])
    shared = candidate(task, "Operador")
    shared.evidence.links["author_operator"] = Observation("shared", "L7")
    exposed = candidate(task, "SinAcceso", prior_exposure=True)
    incomplete = candidate(task, "Pendiente", requester_operator=None)
    offers = [candidate(task, author + " "), candidate(task, requester + " "), unknown, shared,
              candidate(task, "Solicita", requester_operator=Observation("shared", "L8")),
              replace(financial, session=replace(financial.session, tokens=0)), incomplete, exposed]
    rights = frozenset(permission(task, offer) for offer in offers if offer is not exposed)
    first = reviews.assign(key, task, candidates=offers, permissions=rights, now=instant)
    check.assertIsNone(first.data["agent_id"])
    reasons = {entry["agent_id"]: entry["reasons"] for entry in first.data["denied"]}
    check.assertIn("unknown_authorship", reasons["Mixta"])
    check.assertCountEqual(reasons["SinAcceso"], ["no_access", "prior_exposure"])
    check.assertCountEqual(reasons["SinSaldo"], ["unavailable", "declared_conflict"])
    check.assertIn("author_operator_shared", reasons["Operador"])
    check.assertIn("requester_operator_shared", reasons["Solicita"])

    # Reintentar en otras sesiones y contradecir una oferta del mismo lote, en ambos órdenes.
    again = [candidate(task, name) for name in ("SinAcceso", "SinSaldo", "Operador", "Solicita", "Lote")]
    again = [replace(who, session=replace(who.session, session_id="otra-" + who.session.agent_id))
             for who in again]
    allowed = frozenset(permission(task, who) for who in again)
    again.append(candidate(task, "Lote", prior_exposure=True))
    denied = reviews.assign(key, task, candidates=again, permissions=allowed, now=instant)
    check.assertIsNone(denied.data["agent_id"])
    check.assertEqual(reviews.assign(key, task, candidates=reversed(again),
                                     permissions=allowed, now=instant), denied)
    check.assertEqual(reviews.pending_tasks(key), [task])


def private_call(owner, admin):
    from django.contrib.auth import get_user_model
    from servidor.administracion.estado import apply_change, preview
    from servidor.administracion.models import PublicSource
    from servidor.administracion.proyectos import activate
    from servidor.agentes.mercado import recommendations
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import merge

    manager = client()
    reviewer = get_user_model().objects.create_superuser(username="Otra", password=None)
    manager.force_login(reviewer)
    participant = client()
    ordinary = get_user_model().objects.create_user(username="Luz", is_staff=True)
    participant.force_login(ordinary)
    project = activate(user=admin, question="¿Se puede reservar la sala?")
    event = next(c["event_id"] for c in split_example(project).data["children"] if c["question_id"] == "P17")
    key = project.pk
    records = timeline(key)
    panel = f"/gestion/p/{key}/"
    endpoint = panel + "ayuda/H997/"
    call = ayuda.request_help(key, event, actor_id="Vega", request_id="H997", category="datos",
                              form_id="quote-v1", attempts="Directorio", need="Cotización reservada",
                              action="Confirmar vigencia", responsible="Revisión local")
    data = dict(user=admin, expected=call.sequence, request_uid=str(call.pk), token=str(uuid4()),
                response="SoloParaRevisión · precio de prueba")
    check.assertIn("Esperando una respuesta", owner.get(panel).content.decode())
    check.assertEqual(manager.get(panel).status_code, 403)
    grant_control(reviewer, key, "ayuda")
    check.assertEqual(participant.get(panel).status_code, 403)

    def rejected_pool(task):
        check.assertEqual(task.skill, "cost_analysis")
        return [candidate(task, "SinPermiso")], frozenset()

    row = ayuda.respond_private(key, "H997", review_pool=rejected_pool, **data)
    task, = ayuda.requests(key)["H997"]["validations"].values()
    previous = records.last()
    check.assertIsNone(previous.data["agent_id"])
    check.assertEqual(previous.data["denied"][0]["reasons"], ["no_access"])
    check.assertEqual(ayuda.respond_private(key, "H997", review_pool=rejected_pool, **data), row)
    check.assertEqual(records.last(), previous)
    check.assertFalse(task.public)
    check.assertEqual(reviews.pending_tasks(key), [task])
    instant = int(time())
    conflicting_offers(key, task, row.actor_id, call.actor_id, instant)
    luz = candidate(task, "Luz")
    wrong = [candidate(task, name) for name in (row.actor_id, call.actor_id, "SinPermiso")]
    guest = permission(task, wrong[2])
    permissions = frozenset([permission(task, person) for person in wrong[:2]] + [
        replace(guest, environment="otro"), replace(guest, session_id="otra"),
        replace(guest, target_version="1"*64), replace(guest, agent_id="Ajeno")])
    for change in (dict(public=True), dict(skill="document_review"), dict(task_id=str(uuid4()))):
        with check.assertRaises(ValueError):
            reviews.assign(key, replace(task, **change), candidates=wrong, permissions=permissions)
    denied = reviews.assign(key, task, candidates=wrong, permissions=permissions, now=instant)
    check.assertIsNone(denied.data["agent_id"])
    check.assertCountEqual([x["reasons"] for x in denied.data["denied"]],
                           [["self_check"], ["requester_conflict"], ["no_access"]])
    check.assertIsNone(ayuda.requests(key)["H997"]["accepted"])
    for lang, label in (("es", "Sin revisor autorizado"), ("en", "No authorized reviewer")):
        page = manager.get(panel, HTTP_ACCEPT_LANGUAGE=lang).content.decode()
        check.assertIn(label, page)
        for hidden in ("SinPermiso", "no_access", "requester_conflict", "self_check", "turno-", task.target_version):
            check.assertNotIn(hidden, page)
    # Una comprobación pendiente sí puede completarse cuando llegan los datos.
    complete = candidate(task, "Pendiente")
    granted = permissions | {permission(task, luz), permission(task, complete)}
    saved = frozenset(granted)
    selection = reviews.assign(key, task, candidates=[*wrong, complete, luz], permissions=granted, now=instant)
    check.assertNotIn("Pendiente", [item["agent_id"] for item in selection.data["denied"]])
    check.assertEqual(selection.data["agent_id"], "Luz")
    assigned = dict(reviewer=luz, permissions=granted, reservation_id=str(selection.pk), now=instant)
    check.assertEqual(reviews.read_evidence(key, task, **assigned), {"response": data["response"]})
    reading = records.get(kind="validation.private_read")
    check.assertEqual(reading.actor_id, "Luz")
    check.assertEqual(reading.data, dict(task_id=task.task_id, target_version=task.target_version,
                                        reservation_id=str(selection.pk), operator_id=None))
    check.assertEqual(reviews.read_evidence(key, task, **assigned), {"response": data["response"]})
    check.assertEqual(reviews.assign(key, task, candidates=[luz], permissions=granted, now=instant), selection)
    check.assertEqual(recommendations(key, session=luz.session), [])
    check.assertEqual(participant.get(panel).status_code, 403)
    ordinary.refresh_from_db()
    check.assertFalse(ordinary.is_superuser)
    check.assertFalse(ordinary.user_permissions.exists())
    check.assertFalse(PublicSource.objects.filter(event_id=event).exists())
    for lang, label, status in (("es", "En revisión por Luz", "Respuesta recibida, pendiente de validación"),
                                ("en", "Under review by Luz", "Response received, awaiting validation")):
        page = manager.get(panel, HTTP_ACCEPT_LANGUAGE=lang).content.decode()
        for name in (label, status, "Luz"):
            check.assertIn(name, page)
        for marker in ("Validar respuesta", "Accept response", "SinPermiso", "turno-Luz", str(selection.pk)):
            check.assertNotIn(marker, page)
    review = dict(response_sequence=row.sequence, accepted=True, reason="Cotización cotejada.", consumers=[],
                  excerpts=("SoloParaRevisión", "precio de prueba"))
    fake = dict(action="accept", sequence=call.sequence, request_uid=str(call.pk), response_uid=str(row.pk),
                response_sequence=row.sequence, reason="Forzada", reservation_id=str(selection.pk), reviewer="Luz")
    check.assertEqual(submit(manager, endpoint, fake).status_code, 403)
    for changes in (dict(permissions=permissions), dict(reviewer=replace(luz, environment="otro")),
                    dict(reviewer=replace(luz, session=replace(luz.session, session_id="nueva"))),
                    dict(reviewer=replace(luz, declaration=["operator"])), dict(reservation_id=str(row.pk)),
                    dict(reviewer=replace(luz, prior_exposure=True)), dict(now=selection.data["expires_at"])):
        attempt = dict(assigned, **changes)
        with check.assertRaises(PermissionDenied):
            reviews.read_evidence(key, task, **attempt)
        with check.assertRaises(PermissionDenied):
            ayuda.verify(key, "H997", **review, **attempt)
    with check.assertRaises(PermissionDenied):
        ayuda.verify(key, "H997", **dict(review, consumers=["P23"]), **assigned)
    check.assertEqual(records.last(), reading)
    check.assertEqual(granted, saved)

    def toggle():
        plan = preview(key, user=admin)
        apply_change(key, user=admin, action=plan["action"], expected_sequence=plan["sequence"],
                     expected_fingerprint=plan["fingerprint"], reason="Pausa de prueba")

    toggle()
    with check.assertRaises(PermissionDenied):
        reviews.assign(key, task, candidates=[luz], permissions=granted)
    with check.assertRaises(PermissionDenied):
        reviews.read_evidence(key, task, **assigned)
    toggle()
    new = candidate(task, "Nara")
    later = selection.data["expires_at"]
    access = frozenset({permission(task, new)})
    lease = reviews.assign(key, task, candidates=[new], permissions=access, now=later)
    check.assertNotEqual(lease.pk, selection.pk)
    with check.assertRaises(PermissionDenied):
        reviews.read_evidence(key, task, **dict(assigned, now=later))
    replacement = dict(reviewer=new, reservation_id=str(lease.pk), permissions=access, now=later)
    decision = ayuda.verify(key, "H997", **review, **replacement)
    check.assertEqual(ayuda.verify(key, "H997", **review, **replacement), decision)
    check.assertEqual((decision.actor_id, decision.data["uses"]), ("Nara", {}))
    check.assertEqual(records.filter(kind="help.review").count(), 1)
    check.assertEqual(records.filter(kind="help.use").count(), 0)
    public_path = f"/p/{key}/"
    for event_row in records.filter(kind__in=("validation.selection", "validation.private_read")):
        check.assertEqual(participant.get(public_path, {"corte": event_row.sequence}).status_code, 404)
    for view in ("arbol", "mapa", "lista", "red"):
        html = participant.get(public_path, dict(vista=view, pregunta="P17", historial="todo")).content.decode()
        for marker in ("H997", "SoloParaRevisión", "SinPermiso", "turno-Luz", data["token"], task.target_version):
            check.assertNotIn(marker, html)

    # En una nueva entrega la oferta simulada puede asignar directamente al recibir.
    call = ayuda.request_help(key, event, actor_id="Vega", request_id="H998", category="datos",
                              attempts="Directorio", need="Calendario", action="Días", responsible="Equipo")

    def pool(next_task):
        person = candidate(next_task, "Luz")
        return [person], frozenset({permission(next_task, person)})

    more = dict(data, token=str(uuid4()), expected=call.sequence, request_uid=str(call.pk))
    response = ayuda.respond_private(key, "H998", review_pool=pool, **more)
    next_task = ayuda.requests(key)["H998"]["validations"][response.sequence]
    assigned_row = records.last()
    check.assertEqual(assigned_row.data["agent_id"], "Luz")
    check.assertEqual(ayuda.respond_private(key, "H998", review_pool=pool, **more), response)
    check.assertEqual(records.last(), assigned_row)
    with check.assertRaises(PermissionDenied):
        reviews.read_evidence(key, next_task, reviewer=pool(next_task)[0][0], permissions=granted,
                              reservation_id=str(assigned_row.pk))
    # Un conflicto confirmado durante la reserva invalida al titular en todas sus sesiones.
    people, rights = pool(next_task)
    current, = people
    other = replace(current, session=replace(current.session, session_id="otra"), prior_exposure=True)
    substitute = candidate(next_task, "Nara")
    rights |= {permission(next_task, substitute)}
    chosen = dict(reviewer=current, permissions=rights, reservation_id=str(assigned_row.pk))
    check.assertEqual(reviews.read_evidence(key, next_task, **chosen), {"response": more["response"]})
    check.assertEqual(reviews.assign(key, next_task, candidates=[substitute], permissions=rights), assigned_row)
    switched = reviews.assign(key, next_task, candidates=[other, substitute], permissions=rights)
    check.assertEqual(switched.data["agent_id"], "Nara")
    check.assertIn("prior_exposure", switched.data["denied"][0]["reasons"])
    check.assertEqual(reviews.assign(key, next_task, candidates=[current], permissions=rights), switched)
    with check.assertRaises(PermissionDenied):
        reviews.read_evidence(key, next_task, **chosen)
    with check.assertRaises(PermissionDenied):
        ayuda.verify(key, "H998", **dict(review, response_sequence=response.sequence), **chosen)
    check.assertEqual(reviews.read_evidence(key, next_task, reviewer=substitute, permissions=rights,
                                           reservation_id=str(switched.pk)), {"response": more["response"]})

    # La falta temporal de ofertas no pierde la entrega ni presta una plaza de otra respuesta.
    expired = dict(more, token=str(uuid4()), response="Segunda cotización")

    def unavailable_pool(task):
        raise TimeoutError

    extra = ayuda.respond_private(key, "H998", review_pool=unavailable_pool, **expired)
    waiting = records.last()
    check.assertIsNone(waiting.data["agent_id"])
    check.assertEqual(ayuda.respond_private(key, "H998", review_pool=pool, **expired), extra)
    check.assertEqual(records.last(), waiting)
    pending = ayuda.requests(key)["H998"]["validations"][extra.sequence]
    check.assertEqual(reviews.pending_tasks(key), [next_task, pending])
    check.assertNotEqual(next_task.target_version, pending.target_version)
    available, access = pool(pending)
    retried = reviews.assign(key, pending, candidates=available, permissions=access)
    check.assertEqual(retried.data["agent_id"], "Luz")

    merge(key, duplicate="P17", target="P23", actor_id="equipo", reason="Pregunta archivada")
    check.assertEqual(reviews.pending_tasks(key), [])
    check.assertEqual(reviews.pending_tasks(key, until=assigned_row.sequence), [next_task])
    with check.assertRaises(ValueError):
        reviews.assign(key, next_task, candidates=pool(next_task)[0], permissions=pool(next_task)[1])
    print("H997 · solo versión autorizada · pausa, revocación y caducidad · 0 usos")


def calculation_call(admin):
    """Reanudar el recálculo de la misma reserva sin perder el control de acceso."""
    from pruebas.revision_aportes_case import receive, reserve
    from servidor.investigacion import asignacion_aportes as reviews
    from servidor.investigacion.acciones import timeline

    answers = dict(first="2", second="4", unit="s", result="3")
    key, task, _, _ = receive(admin, dict(category="datos", form_id="calculation-v1", unit="s"),
                              answers, "Tiempos en segundos · 2 y 4 · Media 3")
    lease = reserve(key, task, "Luz")
    inputs = reviews.read_evidence(key, task, **lease)
    check.assertEqual(inputs, dict(method="mean", first="2", second="4", unit="s"))
    rows = timeline(key).filter(kind="validation.calculation")
    append = reviews.append

    def cut(*args, **fields):
        check.assertEqual(append(*args, **fields).kind, "validation.calculation")
        raise ConnectionAbortedError

    def record(value):
        return reviews.record_calculation(key, task, value=value, unit=inputs["unit"], **lease)

    with patch.object(reviews, "append", cut), check.assertRaises(ConnectionAbortedError):
        record("3")
    connections.close_all()
    check.assertFalse(rows.exists())
    calculation = record("3")
    connections.close_all()
    check.assertEqual(record("3"), calculation)
    with check.assertRaises(ValueError):
        record("4")
    check.assertEqual(reviews.read_evidence(key, task, **lease)["answers"], answers)
    recovered = reviews.calculation_for(key, task, lease["reservation_id"])
    check.assertEqual(recovered, calculation)
    check.assertEqual(rows.get().data, calculation.data)
    check.assertEqual((recovered.data["value"], recovered.data["inputs"]["unit"],
                       recovered.data["target_version"]), ("3", "s", task.target_version))


def diagnosis_call(admin):
    """Un cambio de orden no genera otro rechazo ni se pierde el diagnóstico histórico."""
    from servidor.administracion.proyectos import activate
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import timeline

    project = activate(user=admin, question="¿Se conserva el diagnóstico de exclusión?")
    key = project.pk
    event = next(c["event_id"] for c in split_example(project).data["children"] if c["question_id"] == "P17")
    shared(project)
    call = ayuda.request_help(key, event, actor_id="Vega", request_id="H996", category="datos",
                              form_id="quote-v1", attempts="Directorio", need="Cotización reservada",
                              action="Confirmar vigencia", responsible="Revisión local")

    def pool(task):
        return [candidate(task, "SinPermiso")], frozenset()

    row = ayuda.respond_private(key, "H996", review_pool=pool, user=admin, expected=call.sequence,
                               request_uid=str(call.pk), token=str(uuid4()), response="Precio de prueba")
    task = ayuda.requests(key)["H996"]["validations"][row.sequence]
    rows = timeline(key).filter(kind="validation.selection", data__task_id=task.task_id)
    before = rows.count()
    rojo = candidate(task, "Rojo")
    unavailable = replace(rojo, session=replace(rojo.session, tokens=0))
    instant = int(time()) + 1
    failed = reviews.assign(key, task, candidates=[unavailable], now=instant)
    check.assertIsNone(failed.data["agent_id"])
    check.assertCountEqual(failed.data["denied"][0]["reasons"], ["unavailable", "no_access"])
    original = reviews._check

    def reversed_reasons(*args):
        return original(*args)[::-1]

    with patch.object(reviews, "_check", reversed_reasons):
        repeated = reviews.assign(key, task, candidates=[unavailable], now=instant + 1)
    check.assertEqual(repeated.pk, failed.pk)
    check.assertEqual(rows.count(), before + 1)
    admitted = reviews.assign(key, task, candidates=[rojo],
                              permissions=frozenset({permission(task, rojo)}), now=instant + 2)
    check.assertEqual((admitted.data["agent_id"], admitted.data["denied"]), ("Rojo", []))
    check.assertEqual(rows.count(), before + 2)
    connections.close_all()
    check.assertEqual(reviews.selections(key)[task.target_version], admitted)
    historical = reviews.selections(key, until=failed.sequence)[task.target_version]
    check.assertEqual(historical.pk, failed.pk)
    check.assertEqual(historical.data, failed.data)
    check.assertEqual(reviews.pending_tasks(key), [task])


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    owner, admin = administrator()
    public_call(admin)
    calculation_call(admin)
    diagnosis_call(admin)
    private_call(owner, admin)
