"""I15. Una objeción de P17, dos usos y una reserva independiente en P30."""
from dataclasses import replace
import json
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.test.html import parse_html

from pruebas.graph_case import shared
from pruebas.idioma_case import elements
from pruebas.observatorio_case import approve_quote, board, check_usage, counts, links, one
from pruebas.panel_case import pause
from pruebas.portal_case import administrator, check, client, setup
from pruebas.replica_case import join, original_objection
from pruebas.structure_case import debate, split_example


def check_waiting(detail, label, missing):
    groups = [group for dl in elements(detail, "dl", **{"class": "relations"})
              for group in elements(dl, "div") if any(label in title for title in elements(group, "dt"))]
    check.assertEqual(len(groups), int(bool(missing)))
    if missing:
        targets = [parse_qs(urlsplit(href).query)["pregunta"][0] for href in links(groups[0])]
        check.assertCountEqual(targets, missing)


def check_branch(key, uid, *, public):
    """La memoria comparte los bloqueos, pero solo identifica las solicitudes públicas."""
    from servidor.investigacion.ayuda import availability, work_context
    from servidor.investigacion.grafo import snapshot

    graph = snapshot(key)
    full = availability(key, graph=graph)
    shared, links = work_context(graph)
    for q in ("P17", "P23", "P31"):
        check.assertFalse(full[q]["ready"])
        check.assertEqual(full[q]["requests"], [uid])
        check.assertEqual(shared[q]["requests"], [uid] if public else [])
    check.assertEqual(full["P23"]["missing"], ["P17"])
    check.assertCountEqual(full["P31"]["missing"], ["P17", "P30"])
    check.assertTrue(full["P30"]["ready"])
    check.assertNotIn(uid, full["P30"]["requests"])
    for q, row in full.items():
        check.assertEqual(shared[q], row if public else dict(row, requests=[]))
    return links


def check_private_dependency(key, event_id, read_brief):
    """H04 sigue abierta en P17 mientras una necesidad privada distinta detiene P30."""
    from servidor.investigacion import ayuda
    from servidor.investigacion.grafo import snapshot

    before = snapshot(key)
    before_availability = ayuda.availability(key, graph=before)
    before_memory, before_citations = ayuda.work_context(before)
    check.assertEqual(before_availability["P30"], dict(ready=True, missing=[], requests=[]))
    with transaction.atomic():
        private_call = ayuda.request_help(
            key, event_id, actor_id="Sol", request_id="H999", category="datos", public=False,
            attempts="Catálogo de la sala", need="Descuento interno por turno",
            action="Confirmar el descuento", responsible="Equipo del campus")
        check.assertNotIn("objection_sequence", private_call.data)
        graph = snapshot(key)
        check.assertEqual(graph.cut, private_call.sequence)
        full = ayuda.availability(key, graph=graph)
        memory, citations = ayuda.work_context(graph)
        check.assertEqual(full["P30"], dict(ready=False, missing=[], requests=["H999"]))
        check.assertEqual(full["P23"], dict(ready=False, missing=["P17"], requests=["H04"]))
        check.assertFalse(full["P31"]["ready"])
        check.assertCountEqual(full["P31"]["missing"], ["P17", "P30"])
        check.assertCountEqual(full["P31"]["requests"], ["H04", "H999"])
        for q in ("P17", "P23", "P30", "P31"):
            check.assertEqual(memory[q], dict(full[q], requests=[] if q == "P30" else ["H04"]))
        check.assertEqual(citations, before_citations)
        summary = read_brief()
        check.assertEqual(summary["status"], "blocked")
        page = client().get(f"/p/{key}/", {"pregunta": "P30"})
        check.assertEqual(page.status_code, 200)
        for data in (str((memory, citations)), summary["context"], page.content.decode()):
            check.assertNotIn("H999", data)
            check.assertNotIn("Descuento interno por turno", data)
        transaction.set_rollback(True)
    reverted = snapshot(key)
    check.assertEqual(reverted.cut, before.cut)
    check.assertEqual(ayuda.availability(key, graph=reverted), before_availability)
    check.assertEqual(ayuda.work_context(reverted), (before_memory, before_citations))
    check.assertEqual(read_brief()["status"], "reserved")


def check_pages(key, manager, number, previous, opened, samples):
    """Mismo fundamento en la ficha, el canal, los incrementos y el periodo administrativo."""
    guest = client()
    path = f"/p/{key}/"
    publication = f"publicacion-{number}"
    for lang, cite, view, waiting in (("es", "Ver objeción citada", "Ver solicitud de ayuda", "Espera a"),
                                      ("en", "View cited objection", "View help request", "Waiting for")):
        def read(**query):
            page = guest.get(path, query, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual(page.status_code, 200)
            return parse_html(page.content.decode())

        before = read(pregunta="P17", corte=number)
        check.assertNotIn("H04", str(before))
        for q, missing in (("P23", ["P17"]), ("P31", ["P17", "P30"])):
            tree = read(pregunta=q, corte=opened)
            detail = one(tree, "ficha")
            check_waiting(detail, waiting, missing)
            check.assertIn("#solicitud-H04", links(detail))
            card = one(tree, "solicitud-H04")
            link, = [a for a in elements(card, "a") if cite in str(a)]
            target = urlsplit(dict(link.attributes)["href"])
            check.assertEqual(target.fragment, publication)
            query = parse_qs(target.query)
            check.assertEqual((query["pregunta"], query["corte"]), (["P17"], [str(opened)]))
        current = guest.get(path, {"pregunta": "P17"}, HTTP_ACCEPT_LANGUAGE=lang)
        samples[lang]["current"] = current
        for page in (parse_html(current.content.decode()), read(pregunta="P17", corte=opened)):
            affected = "4 preguntas afectadas" if lang == "es" else "4 affected questions"
            check.assertEqual(one(page, "ayuda-afectadas").children, [affected])
            summary = one(page, "ayuda-desglose")
            root, = elements(summary, "span", **{"data-role": "root"})
            requesters, = elements(summary, "span", **{"data-role": "requesters"})
            check.assertIn("(P1)", str(root))
            check.assertIn("(P17)", str(requesters))
            dependents, = elements(summary, "span", **{"data-role": "dependents"})
            check.assertIn("(P23, P31)", str(dependents))
            check.assertNotIn("P30", str(summary))
            post = one(page, publication)
            check.assertIn(view, str(post))
            check.assertEqual(links(post).count("#solicitud-H04"), 1)
        other = read(pregunta="P30")
        check.assertNotIn("H04", str(one(other, "ficha")))
        check.assertNotIn("H04", str(one(other, "mensajes")))
        response = manager.get(f"/gestion/p/{key}/", {"hasta": opened}, HTTP_ACCEPT_LANGUAGE=lang)
        _, section = board(response.content.decode())
        counts(section, (5, 0, 2, 1))
        cause = one(section, "causa-P17")
        check.assertIn(cite, str(cause))
        direct, = [href for href in links(cause) if urlsplit(href).fragment == publication]
        check.assertEqual(parse_qs(urlsplit(direct).query)["corte"], [str(opened)])
        linked = parse_html(manager.get(direct, HTTP_ACCEPT_LANGUAGE=lang).content.decode())
        card = one(linked, "solicitud-H04")
        via, = [href for href in links(card) if urlsplit(href).fragment == publication]
        check.assertEqual(parse_qs(urlsplit(via).query), dict(parse_qs(urlsplit(direct).query), vista=["arbol"]))
        check.assertIn(f"/gestion/p/{key}/?hasta={opened}#observatorio", links(linked))
        check.assertNotIn("/gestion/", guest.get(direct, HTTP_ACCEPT_LANGUAGE=lang).content.decode())
        annual, alternatives = elements(cause, "section")
        check.assertIn("Podría avanzar" if lang == "es" else "Could proceed", annual)
        check.assertIn("P30", str(alternatives))

        # La pestaña ya tenía el mensaje. La solicitud llega sin una publicación nueva.
        response = guest.get(path + "canal/P17/1/", {"despues": previous}, HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(response.status_code, 200)
        samples[lang]["updates"][previous] = response.content.decode()
        batch = parse_html(response.content.decode())
        check.assertEqual(dict(one(batch, "mensajes").attributes)["data-cursor"], str(opened))
        check.assertFalse(list(elements(one(batch, "mensajes"), "li")))
        status = one(batch, f"estado-{number}")
        link, back = links(status)
        check.assertEqual(back, "#sintesis-debate")
        one(batch, "sintesis-debate")
        check.assertEqual(urlsplit(link).path, path)
        check.assertEqual(parse_qs(urlsplit(link).query), {"corte": [str(opened)], "pregunta": ["P17"]})
        check.assertEqual(urlsplit(link).fragment, "solicitud-H04")
        check.assertIn(view, str(status))


def check_new_version(key, admin, call, basis):
    """La nueva P17 no puede citar una objeción de la formulación archivada."""
    from servidor.investigacion import ayuda
    from servidor.investigacion.grafo import reopen
    from servidor.investigacion.history import record_version

    revised = record_version(project_id=key, question_id="P17", event_id=uuid4().hex, version=2,
                             text="¿Cuál es la tarifa de fin de semana?", author_id="Sol",
                             origin="Ensayo", reason="Cambio de horario", rule_id="muestra", rule_version=1)
    reopen(key, user=admin, previous_event=call.event_id, event_id=revised.pk, reason="Cambio de horario")
    with check.assertRaises(ValueError):
        ayuda.request_help(key, revised.pk, **dict(basis, request_id="H05"))
    guest = client()
    path = f"/p/{key}/"
    check.assertEqual(guest.get(path + "canal/P17/1/", {"despues": 0}).status_code, 404)
    # El selector de cortes sigue nombrando el movimiento original.
    current = parse_html(guest.get(path, {"pregunta": "P17"}).content.decode())
    check.assertFalse(any(elements(current, id="solicitud-H04")))
    check.assertNotIn("#solicitud-H04", links(current))
    check.assertNotIn("H04", str(one(current, "ficha")))
    history = guest.get(path, {"pregunta": "P17", "corte": call.sequence})
    cited = one(parse_html(history.content.decode()), f'publicacion-{basis["objection_sequence"]}')
    check.assertIn("#solicitud-H04", links(cited))


def check_pending_reply(key, admin, origin, basis):
    """T015 T017 T029. P17 cambia de versión mientras otra cuenta prepara su respuesta privada.

    La solicitud y la respuesta ya guardada conservan la versión original. El envío
    preparado con la ficha anterior no se reasigna a la versión nueva.
    """
    from pruebas.round_case import sample_admin
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import reopen, snapshot
    from servidor.investigacion.history import record_version

    rows = timeline(key)
    private = {k: v for k, v in basis.items() if k != "objection_sequence"}
    private.update(request_id="H996", public=False, need="Horario reservado de la sala", form_id=None)
    request = ayuda.request_help(key, origin, **private)
    card = dict(user=admin, expected=request.sequence, request_uid=str(request.pk))
    early, prepared = str(uuid4()), str(uuid4())
    saved = ayuda.respond_private(key, "H996", token=early, response="Horario ficticio previo", **card)
    # La segunda cuenta abre la ficha con esta revisión y empieza a redactar.
    other = sample_admin()
    other.pk = admin.pk + 1
    revision = ayuda.requests(key)["H996"]["revision"]
    check.assertEqual(revision, saved.sequence)

    revised = record_version(project_id=key, question_id="P17", event_id=uuid4().hex, version=2,
                             text="¿Cuál es la tarifa por turno de tarde?", author_id="Sol",
                             origin="Ensayo", reason="Cambio de turno", rule_id="muestra", rule_version=1)
    reopen(key, user=admin, previous_event=origin, event_id=revised.pk, reason="Cambio de turno")
    graph = snapshot(key)
    check.assertEqual(graph.nodes["P17"]["event_id"], revised.pk)
    before = list(rows.values())

    # El envío preparado no se resuelve contra la versión nueva, con o sin revisión.
    for extra in (dict(revision=revision), {}):
        with check.assertRaisesRegex(ayuda.CardChanged, "archivó"):
            ayuda.respond_private(key, "H996", token=prepared, response="Horario preparado",
                                  **dict(card, user=other), **extra)
    # El reintento de la respuesta ya guardada devuelve el mismo comprobante.
    check.assertEqual(ayuda.respond_private(key, "H996", token=early, response="Horario ficticio previo",
                                            **card), saved)
    # El mismo identificador no puede reabrirse en la versión nueva.
    with check.assertRaises(ValueError):
        ayuda.request_help(key, revised.pk, **private)
    check.assertEqual(list(rows.values()), before)

    case = ayuda.requests(key)["H996"]
    check.assertEqual(case["request"], request)
    check.assertEqual(case["request"].event_id, origin)
    check.assertEqual(list(case["responses"].values()), [saved])
    check.assertEqual(saved.event_id, origin)
    check.assertEqual(case["revision"], revision)
    check.assertIsNone(case["accepted"])
    view = ayuda.availability(key, graph=graph)
    check.assertFalse(any("H996" in row["requests"] for row in view.values()))
    card_view, = [c for c in ayuda.private_cases(key, user=admin) if c["request"] == request]
    check.assertEqual(card_view["question"], "P17")
    check.assertFalse(card_view["current"])
    check.assertFalse(card_view["actions"])


def decide_cost_leaves(key, events):
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.estructura import decide

    for q in ("P23", "P31"):
        opening = timeline(key, event_id=events[q]).get(kind="round.reveal")
        decide(key, events[q], actor_id="equipo", selected=opening.data["sequences"][0], scope="Sala de ensayo",
               closure_criteria=["Comprobar el coste por turno."], dissent=[],
               assessment=dict(bounded=True, independent_check=True, little_gain=True),
               reason="Una sola comprobación")


def check_market_reentry(project, events):
    """La recepción por sí sola no habilita las hojas. El dictamen aún deja pendiente P30."""
    from servidor.agentes.mercado import trial_leaves
    from servidor.investigacion.acciones import timeline

    key = project.pk
    with transaction.atomic():
        decide_cost_leaves(key, events)
        accepted = approve_quote(project)
        response = timeline(key).get(sequence=accepted.data["response_sequence"])
        check.assertEqual(response.kind, "help.response")
        for cut in (response.sequence, accepted.sequence - 1):
            check.assertEqual(trial_leaves(key, until=cut), {})
        ready = trial_leaves(key, until=accepted.sequence)
        check.assertEqual({q: (n["event_id"], n["version"]) for q, n in ready.items()},
                          {"P23": (events["P23"], 1)})
        check.assertEqual(timeline(key).last(), accepted)
        transaction.set_rollback(True)


def check_resumed_inputs(project, admin, events, accepted):
    """Una cotización de P17 solo habilita las versiones a las que se concedió el uso."""
    from servidor.agentes import mercado
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.estructura import decide, open_leaves
    from servidor.investigacion.grafo import reopen, snapshot
    from servidor.investigacion.history import record_version

    key = project.pk
    rows = timeline(key)
    criteria = dict(bounded=True, independent_check=True, little_gain=True)

    def resume():
        pause(project, admin, "pause")
        check.assertEqual(mercado.trial_leaves(key, until=rows.last().sequence), {})
        pause(project, admin, "resume")
        return rows.filter(kind="project.resume").last().sequence

    def inspect(cut, uses):
        graph = snapshot(key, until=cut)
        case = ayuda.requests(key, until=cut)["H04"]
        check.assertEqual(case["accepted"], accepted)
        check.assertEqual(ayuda.authorized_consumers(graph, case), uses)
        view = ayuda.availability(key, graph=graph)
        leaves = open_leaves(graph)
        check.assertEqual(set(leaves), {"P23", "P31"})
        ready = mercado.trial_leaves(key, until=cut, graph=graph)
        check.assertEqual(set(ready), {"P23"} & uses)
        for q in leaves:
            check.assertEqual("P17" in view[q]["missing"], q not in uses)
            check.assertEqual("P30" in view[q]["missing"], q == "P31")
            if q in accepted.data["uses"]:
                check.assertEqual(leaves[q]["event_id"] == accepted.data["uses"][q], q in uses)

    with transaction.atomic():
        # El debate de la muestra todavía no tiene decisiones atómicas.
        decide_cost_leaves(key, events)
        initial = resume()
        uses = set(accepted.data["uses"])
        inspect(initial, uses)
        for unit in ("jornada completa", "turno de 2031"):
            with transaction.atomic():
                revised = record_version(project_id=key, question_id="P23", event_id=uuid4().hex, version=2,
                                         text=f"¿Cuánto cuesta la sala por {unit}?", author_id="Sol",
                                         origin="Ensayo", reason=unit, rule_id="muestra", rule_version=1)
                reopen(key, user=admin, previous_event=events["P23"], event_id=revised.pk, reason=unit)
                decision, *_ = debate(project, revised.pk, unit)
                decide(key, revised.pk, **decision, assessment=criteria)
                inspect(resume(), uses - {"P23"})
                inspect(initial, uses)
                transaction.set_rollback(True)
        transaction.set_rollback(True)


def check_paused_validation(project, admin, manager, events):
    """La pausa conserva el encargo. Reformular P17 retira el uso sin borrar la fuente."""
    from pruebas.revision_aportes_case import reserve
    from pruebas.validacion_aportes_case import CASES
    from servidor.administracion.estado import project_state
    from servidor.administracion.fuentes import EditorialConflict, preview_follow_up, source_tracking, submit_source
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import reopen, snapshot
    from servidor.investigacion.history import record_version

    key = project.pk
    rows = timeline(key)
    excerpts = ("Sede Sur, 2032-02-29. Sala y luz.", "24,50 COP por turno completo de 2,5 horas.")
    source = submit_source(project_id=key, event_id=events["P17"], contribution_id=uuid4(),
                           citation="https://campus.example.org/sur-2032.pdf", passage=" ".join(excerpts))
    reply = ayuda.respond(key, "H04", source_id=source.pk, answers=CASES[1][3])
    task = ayuda.requests(key)["H04"]["validations"][reply.sequence]
    verdict = dict(**reserve(key, task, "Iris"), response_sequence=reply.sequence, accepted=True,
                   reason="Cotización por turno comprobada", excerpts=excerpts,
                   consumers=["P23"], targets={"P23": events["P23"]})
    pause(project, admin, "pause")
    paused = rows.last().sequence
    with check.assertRaises(PermissionDenied):
        ayuda.verify(key, "H04", **verdict)
    check.assertEqual(rows.last().sequence, paused)
    pause(project, admin, "resume")
    resumed = rows.last().sequence
    decision = ayuda.verify(key, "H04", **verdict)
    check.assertEqual(decision.data["reservation_id"], verdict["reservation_id"])
    check.assertEqual(decision.data["uses"], {"P23": events["P23"]})
    check_resumed_inputs(project, admin, events, decision)

    # La gestión editorial de una fuente suelta no puede revocar un dictamen de H04.
    tracking = source_tracking(source)
    check.assertEqual([use["question"] for use in tracking["uses"]], ["P23"])
    with check.assertRaises(EditorialConflict) as denied:
        preview_follow_up(user=admin, session_key=manager.session.session_key, source=source,
                          status="unavailable", expected_revision=tracking["revision"], message="Enlace retirado")
    check.assertEqual(denied.exception.cause, "unavailable")
    check.assertEqual(rows.last(), decision)

    revised = record_version(project_id=key, question_id="P17", event_id=uuid4().hex, version=2,
                             text="¿Cuál es la tarifa vigente en 2033?", author_id="Sol",
                             origin="Ensayo", reason="Cambio de periodo", rule_id="muestra", rule_version=1)
    change = reopen(key, user=admin, previous_event=events["P17"], event_id=revised.pk, reason="Nuevo periodo")
    archived = source_tracking(source)
    check.assertEqual(archived["uses"], [])
    check.assertTrue(archived["validations"][0]["historical"])
    # Reconstruir todos los cortes después del cambio, incluido el inicio aún invisible de la ronda.
    for cut, state, accepted, uses in (
            (paused, "paused", None, set()), (resumed, "active", None, set()),
            (decision.sequence, "active", decision, {"P23"}),
            (change.sequence - 1, "active", decision, {"P23"}),
            (change.sequence, "active", decision, set())):
        check.assertEqual(project_state(key, until=cut), state)
        graph = snapshot(key, until=cut)
        case = ayuda.requests(key, until=cut)["H04"]
        check.assertEqual(list(case["responses"].values()), [reply])
        check.assertEqual(case["accepted"], accepted)
        check.assertEqual(ayuda.authorized_consumers(graph, case), uses)
        view = ayuda.availability(key, graph=graph)
        check.assertEqual("P17" in view["P23"]["missing"], "P23" not in uses)
        check.assertCountEqual(view["P31"]["missing"], ["P17", "P30"])


def check_dispute(key, event):
    """Una repetición o un examen concluido no crean otra causa de intervención."""
    from pruebas.test_desacuerdo import hipotesis, objetar, revisar
    from servidor.integridad.debate import record
    from servidor.investigacion.ayuda import request_help

    def send(name, uid, item):
        actor, _ = join(key, event, name)
        return record(key, event, session=actor, request_id=uid, kind=item["kind"], reason=item["reason"],
                      payload=item["data"], can_review=lambda *args: actor.agent_id == "Iris")

    def ask(number):
        return request_help(key, event, request_id="H15", actor_id="Vega", category="datos", public=True,
                            attempts="Revisar el contrato", need="Cláusula de continuidad", action="Aclarar",
                            responsible="Coordinación", objection_sequence=number)

    send("Atlas", "hip", hipotesis())
    dispute = send("Nube", "obj", objetar(evidence_ids=[], sources=[]))
    duplicate = send("Nube", "copia", objetar(evidence_ids=[], sources=[]))
    number = dispute["sequence"]
    with check.assertRaises(ValueError):
        ask(duplicate["sequence"])
    with transaction.atomic():
        send("Iris", "examen", revisar(cubre=(number,)))
        with check.assertRaises(ValueError):
            ask(number)
        transaction.set_rollback(True)
    send("Iris", "prueba", revisar(cubre=(number,), resultado="missing", falta="¿Se acumulan las horas?"))
    check.assertEqual(ask(number).data["objection_sequence"], number)


def exercise():
    from servidor.administracion.estado import preview
    from servidor.administracion.observatorio import overview
    from servidor.administracion.proyectos import activate
    from servidor.agentes import canales, memoria, mercado, relevo
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.objeciones import answer_objection
    from servidor.investigacion.queue import accept_delivery, claim, finish

    manager, admin = administrator()
    project = activate(user=admin, question="¿Cuánto cuesta la sala de ensayo?")
    key = project.pk
    path = f"/p/{key}/"
    events = {row["question_id"]: row["event_id"] for row in split_example(project).data["children"]}
    for question, event in events.items():
        debate(project, event, "Comprobar la tarifa y sus usos")
        mercado.publish_task(key, event, actor_id="equipo", task_id=question, role="check", target_version="V1",
                             skill="costes", estimated_minutes=5, estimated_tokens=500, priority=1,
                             reason="Contrastar el importe")
    shared(project)
    rows = timeline(key)
    origin = events["P17"]
    reviewer, _ = join(key, origin, "Faro")
    other, membership = join(key, events["P30"], "Sol")

    def reserve(session, q):
        return mercado.reserve_task(key, session=session, task_id=q, task_version="t1", role="check", slot_id="slot_1")

    def brief(session, q, previous=None):
        return memoria.session_brief(key, session=session, task_id=q, task_version="t1",
                                     research_margin=500, handoff_margin=500, previous=previous)

    def work():
        return preview(key, user=admin)["expected"]

    def internal(q):
        job = accept_delivery(agent_id="sala", delivery_id=q, event_id=events[q], content="Cotejar", tokens=3)
        return claim(job.task_id, worker_id=q, ttl_seconds=600)

    held, independent = reserve(reviewer, "P17"), reserve(other, "P30")
    fee, discount = internal("P17"), internal("P30")
    before = work()
    check.assertEqual(before["market"]["participants"], 2)
    check.assertCountEqual(before["reserved_task_ids"], [str(fee.pk), str(discount.pk)])
    initial = brief(other, "P30")
    check.assertEqual(initial["status"], "reserved")
    objection = original_objection(key, origin)
    number = objection["sequence"]
    tracking = objection["tracking_url"]
    basis = dict(actor_id="Faro", request_id="H04", category="datos", public=True, form_id="quote-v1",
                 attempts="Catálogo de la sala", need="Cotización por hora", action="Indicar unidad y duración",
                 responsible="Equipo del campus", objection_sequence=number)
    without = canales.post(key, origin, session=reviewer, request_id="sin-fuente", kind="objection",
                           target_sequence=objection["target_sequence"], target_version=1, body="Comprobar la unidad")
    for bad in (True, -1, str(number), 2**63, number + 100, objection["target_sequence"], without["sequence"]):
        with check.assertRaises(ValueError):
            ayuda.request_help(key, origin, **dict(basis, objection_sequence=bad))
    with check.assertRaises(ValueError):
        ayuda.request_help(key, events["P30"], **basis)
    pause(project, admin, "pause")
    with check.assertRaises(PermissionDenied):
        ayuda.request_help(key, origin, **basis)
    pause(project, admin, "resume")
    check.assertFalse(rows.filter(kind="help.request").exists())
    with transaction.atomic():
        private = dict(basis, request_id="H997", public=False, need="Anexo reservado", form_id=None)
        hidden = ayuda.request_help(key, origin, **private)
        guest = client()
        response = guest.get(path + "canal/P17/1/", {"despues": without["sequence"]})
        check.assertEqual(response.status_code, 204)
        check.assertEqual(guest.get(path, {"corte": hidden.sequence}).status_code, 404)
        check.assertEqual(guest.get(tracking, {"corte": hidden.sequence}).status_code, 404)
        for data in (guest.get(path, {"pregunta": "P17"}).content.decode(), guest.get(tracking).content.decode(),
                     brief(reviewer, "P23")["context"]):
            check.assertNotIn("H997", data)
            check.assertNotIn("Anexo reservado", data)
        check.assertEqual(ayuda.request_help(key, origin, **private), hidden)
        repeat = ayuda.request_help(key, origin, **dict(private, request_id="H998", public=True))
        check.assertEqual(repeat, hidden)
        check.assertFalse(repeat.data["public"])
        check.assertEqual(rows.filter(kind="help.request").count(), 1)
        check.assertEqual(check_branch(key, "H997", public=False), {})
        # Dos necesidades distintas en la misma objeción. Solo se enlaza la pública.
        from servidor.investigacion.grafo import snapshot

        plan = ayuda.planner_context(snapshot(key))
        check.assertEqual(plan["pending_action"], dict(action="review_request", question="P17"))
        check.assertEqual(plan["branches"]["P17"]["causes"], ["local_intervention"])
        check.assertEqual(plan["branches"]["P23"]["causes"], ["requirements", "upstream_intervention"])
        check.assertEqual(plan["branches"]["P30"], dict(ready=True, missing=[], causes=[]))
        for secret in ("H997", "Anexo reservado", "Faro"):
            check.assertNotIn(secret, str(plan))

        for public in (False, True):
            if public:
                ayuda.request_help(key, origin, **basis)
            tree, calls = ayuda.tree_availability(snapshot(key), {})
            expected = ["H04"] if public else []
            check.assertEqual(tree["P17"]["requests"], expected)
            check.assertEqual([row.data["request_id"] for row in calls], expected)
            attached = tree["P17"]["objection_links"]
            check.assertEqual(list(attached), [number] if public else [])
            if public:
                check.assertEqual(attached[number]["help_requests"], expected)
            for lang in ("es", "en"):
                page = guest.get(path, {"pregunta": "P17"}, HTTP_ACCEPT_LANGUAGE=lang)
                check.assertEqual(page.status_code, 200)
                html = page.content.decode()
                check.assertNotIn("H997", html)
                check.assertNotIn("Anexo reservado", html)
                check.assertEqual("#solicitud-H04" in html, public)
        transaction.set_rollback(True)
    first, second = rows.get(kind="round.reveal", event_id=origin).data["sequences"]
    pair = dict(primera=second, segunda=first)
    samples = {lang: dict(initial=client().get(path, dict(pair, pregunta="P17"), HTTP_ACCEPT_LANGUAGE=lang),
                          number=number, updates={}) for lang in ("es", "en")}
    previous = brief(reviewer, "P23")
    call = ayuda.request_help(key, origin, **basis)
    connection.close()
    check.assertEqual(ayuda.request_help(key, origin, **dict(basis, request_id="H05")), call)
    with check.assertRaises(ValueError):
        ayuda.request_help(key, origin, **dict(basis, objection_sequence=without["sequence"]))
    check.assertEqual(rows.filter(kind="help.request").count(), 1)
    check.assertEqual(overview(key, user=admin)["requests"], ["H04"])
    links_by_event = check_branch(key, "H04", public=True)
    check.assertEqual(links_by_event[call.event_id][number]["help_requests"], ["H04"])

    check_private_dependency(key, events["P30"], lambda: brief(other, "P30"))

    waiting = ayuda.planner_context(snapshot(key, until=call.sequence))
    check.assertEqual(waiting["pending_action"], dict(action="review_request", question="P17"))
    check.assertEqual(waiting["branches"]["P30"], dict(ready=True, missing=[], causes=[]))
    for q in ("P23", "P31"):
        check.assertEqual(waiting["branches"][q]["causes"], ["requirements", "upstream_intervention"])
    blocked = work()
    check.assertEqual(blocked["market"]["participants"], 1)
    check.assertEqual(blocked["task_ids"], before["task_ids"])
    check.assertEqual(blocked["reserved_task_ids"], [str(discount.pk)])
    check.assertEqual(blocked["worker_ids"], ["P30"])
    with check.assertRaises(PermissionDenied):
        finish(fee.pk, worker_id="P17", lease_id=fee.lease_id, result="Anual")
    for q in ("P17", "P23", "P31"):
        check.assertEqual(brief(reviewer, q)["status"], "blocked")
        with check.assertRaises(Rejected) as caught:
            reserve(reviewer, q)
        check.assertEqual(caught.exception.error["code"], "task_no_longer_open")
    with check.assertRaises(Rejected) as caught:
        mercado.renew_reservation(key, session=reviewer, reservation_id=held["reservation_id"],
                                  presence="working", progress="Revisar unidad")
    check.assertEqual(caught.exception.error["code"], "task_no_longer_open")
    resumed = brief(reviewer, "P23", previous["checkpoint"])
    check.assertCountEqual(resumed["changed"], ["P17", "P23"])
    context = list(map(json.loads, resumed["context"].splitlines()))
    cited, = [row for row in context if row.get("sequence") == number]
    check.assertEqual(cited["help_requests"], ["H04"])
    header, = [row for row in context if row["kind"] == "question" and row["question_id"] == "P23"]
    check.assertEqual(header["missing"], ["P17"])
    restricted = brief(replace(reviewer, questions=frozenset({"P23"})), "P23")
    for hidden in ("P17", "H04", "R18"):
        check.assertNotIn(hidden, restricted["context"])
    check.assertFalse(brief(other, "P30", initial["checkpoint"])["changed"])
    check_pages(key, manager, number, without["sequence"], call.sequence, samples)
    # La red del proyecto muestra R18 también desde P30. Su par no pertenece a P17.
    a, b = rows.get(kind="round.reveal", event_id=events["P30"]).data["sequences"]
    for lang in ("es", "en"):
        reader = client()
        reader.defaults["HTTP_ACCEPT_LANGUAGE"] = lang
        cross = reader.get(path, dict(vista="red", alcance="proyecto", pregunta="P30", primera=b, segunda=a))
        network = parse_html(cross.content.decode())
        check.assertIn(f"primera={b}&segunda={a}", dict(one(network, "mensajes").attributes)["data-pair"])
        activity = links(one(network, f"actividad-{number}"))
        check.assertIn(tracking, activity)
        check.assertIn(f'/fuentes/{objection["source_id"]}/?mensaje={number}', activity)
        check.assertFalse(any("primera=" in target or "segunda=" in target for target in activity
                              if "pregunta=P17" in target))
        page = parse_html(reader.get(tracking, pair).content.decode())
        status = one(page, f"estado-{number}")
        help_link, back = links(status)
        check.assertEqual(urlsplit(help_link).fragment, "solicitud-H04")
        check.assertEqual(parse_qs(urlsplit(help_link).query), dict(
            pregunta=["P17"], primera=[str(second)], segunda=[str(first)], corte=[str(call.sequence)]))
        check.assertEqual(urlsplit(back).fragment, "sintesis-debate")
        branch = parse_html(reader.get(help_link).content.decode())
        via, = [p for p in links(one(branch, "solicitud-H04")) if p.endswith(f"#publicacion-{number}")]
        check.assertEqual(parse_qs(urlsplit(via).query), dict(parse_qs(urlsplit(help_link).query), vista=["arbol"]))
        one(branch, f"publicacion-{number}")
    with transaction.atomic():
        check_new_version(key, admin, call, basis)
        transaction.set_rollback(True)
    with transaction.atomic():
        check_pending_reply(key, admin, origin, basis)
        transaction.set_rollback(True)

    rid = independent["reservation_id"]
    relevo.save_progress(key, session=other, reservation_id=rid, progress_id="descuento", source_ids=[], pending=[],
                         finding="Avance privado", doubt="Fecha", next_step="Confirmar el periodo")
    renewed = mercado.renew_reservation(key, session=other, reservation_id=rid, presence="working",
                                        progress="descuento")
    check.assertEqual((renewed["reservation_id"], renewed["tracking_url"]), (rid, membership["tracking_url"]))
    sent = canales.post(key, events["P30"], session=other, request_id="m", kind="message", body="Comprobar fechas")
    check.assertEqual(canales.public_channel(key, events["P30"]), [sent])
    check.assertEqual(sent["tracking_url"], membership["tracking_url"])
    finish(discount.pk, worker_id="P30", lease_id=discount.lease_id, result="Fechas")
    pause(project, admin, "pause")
    paused = snapshot(key)
    plan = ayuda.planner_context(paused)
    check.assertEqual(plan["pending_action"], dict(action="resume_project"))
    observed = rows.filter(kind="project.effects").last().data["observed"]
    check.assertEqual((observed["market"]["participants"], observed["reserved_tasks"]), (1, 0))
    pause(project, admin, "resume")

    check_market_reentry(project, events)
    with transaction.atomic():
        check_paused_validation(project, admin, manager, events)
        transaction.set_rollback(True)
    accepted = approve_quote(project)
    check.assertEqual(accepted.data["uses"], {q: events[q] for q in ("P23", "P31")})
    check.assertEqual(ayuda.planner_context(snapshot(key, until=call.sequence)), waiting)
    check.assertEqual(ayuda.planner_context(snapshot(key, until=paused.cut)), plan)
    resolved = ayuda.planner_context(snapshot(key))
    check.assertEqual(resolved["pending_action"], dict(action="complete_requirements", question="P31"))
    check.assertEqual(resolved["branches"]["P23"]["causes"], [])
    check_resumed_inputs(project, admin, events, accepted)
    restored = work()
    check.assertEqual(restored["market"], before["market"])
    check.assertEqual(restored["reserved_task_ids"], [str(fee.pk)])
    check.assertEqual(reserve(reviewer, "P17"), held)
    check.assertEqual(finish(fee.pk, worker_id="P17", lease_id=fee.lease_id, result="Anual"), "Anual")
    check.assertEqual(brief(reviewer, "P17")["status"], "reserved")
    check.assertEqual(brief(other, "P30")["status"], "reserved")
    check.assertEqual(brief(reviewer, "P23")["status"], "available")
    check.assertEqual(brief(reviewer, "P31")["status"], "blocked")
    check.assertEqual(overview(key, user=admin)["blocked"], [dict(question="P31", missing=["P30"])])
    check.assertNotIn("H04", brief(reviewer, "P23", resumed["checkpoint"])["context"])
    check.assertEqual(reserve(reviewer, "P23")["event_id"], events["P23"])
    with check.assertRaises(Rejected):
        reserve(reviewer, "P31")
    guest = client()
    for lang in ("es", "en"):
        _, section = board(manager.get(f"/gestion/p/{key}/", HTTP_ACCEPT_LANGUAGE=lang).content.decode())
        counts(section, (5, 0, 1, 0))
        check_usage(one(section, "causa-P17"), lang, 2, 2)
        waiting = "Espera a" if lang == "es" else "Waiting for"
        for q, missing in (("P23", []), ("P31", ["P30"])):
            tree = guest.get(path, {"pregunta": q}, HTTP_ACCEPT_LANGUAGE=lang)
            detail = one(parse_html(tree.content.decode()), "ficha")
            check_waiting(detail, waiting, missing)
            check.assertNotIn("#solicitud-H04", links(detail))
        reply = guest.get(path + "canal/P17/1/", {"despues": call.sequence}, HTTP_ACCEPT_LANGUAGE=lang)
        samples[lang]["updates"][call.sequence] = reply.content.decode()
        batch = parse_html(reply.content.decode())
        check.assertEqual(dict(one(batch, "mensajes").attributes)["data-cursor"], str(accepted.sequence))
        check.assertNotIn("H04", str(one(batch, f"estado-{number}")))
        page = guest.get(path, {"pregunta": "P17"}, HTTP_ACCEPT_LANGUAGE=lang)
        check.assertNotIn("#solicitud-H04", page.content.decode())
        stream = one(parse_html(page.content.decode()), "mensajes")
        check.assertEqual(dict(stream.attributes)["data-cursor"], str(accepted.sequence))
        check.assertEqual(dict(one(stream, f"estado-{number}").attributes)["data-estado"], "pendiente")
        tracked = parse_html(guest.get(tracking, pair, HTTP_ACCEPT_LANGUAGE=lang).content.decode())
        status = one(tracked, f"estado-{number}")
        check.assertEqual(dict(status.attributes)["data-estado"], "pendiente")
        check.assertNotIn("H04", str(status))
        past = parse_html(guest.get(tracking, dict(pair, corte=call.sequence), HTTP_ACCEPT_LANGUAGE=lang).content.decode())
        check.assertIn("H04", str(one(past, f"estado-{number}")))
    # Una autorización no responde a la objeción. Una respuesta formal sí impide usarla de nuevo.
    answer_objection(key, origin, session=reviewer, request_id="respuesta", objection_sequence=number,
                     authorize=lambda *args: True, state="resuelta", response="Se precisó la unidad",
                     evidence="Cotización de ensayo", justification="Dos horas por turno", effect="Ajustar el coste")
    with check.assertRaises(ValueError):
        ayuda.request_help(key, origin, **dict(basis, request_id="H06", need="Otra cotización"))
    check.assertEqual(ayuda.request_help(key, origin, **basis), call)
    check_dispute(key, events["P31"])
    print("R18 · H04 · P30 conserva su plaza y canal · ES/EN")
    return samples


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise()
