"""B16 · Revisión de evidencia ficticia con sesiones y operadores del anfitrión local."""
from dataclasses import replace
from html import unescape
import json
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.test.html import parse_html

from pruebas.asignacion_aportes_case import candidate, permission, simultaneous
from pruebas.graph_case import shared
from pruebas.idioma_case import elements
from pruebas.portal_case import administrator, check, client, setup, submit
from pruebas.salas import QUOTE_EFFECTS
from pruebas.source_case import document_form, editorial_preview
from pruebas.structure_case import split_example
from pruebas.validacion_aportes_case import CASES, draft


def receive(admin, spec, answers, passage, *, impact=None):
    from servidor.administracion.proyectos import activate
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.validacion_aportes import review_mode

    project = activate(user=admin, question="¿Cómo organizar el uso de la sala?")
    key = project.pk
    event = next(c["event_id"] for c in split_example(project).data["children"] if c["question_id"] == "P17")
    shared(project)
    fields = dict(actor_id="Vega", request_id="H04", attempts="Catálogo", need="Los datos de la sala.",
                  action="Contrastar con el registro.", responsible="Equipo", public=True, **spec)
    call = ayuda.request_help(key, event, high_impact_reason=impact, **fields)
    check.assertEqual(ayuda.request_help(key, event, **fields), call)
    with check.assertRaises(ValueError):
        ayuda.request_help(key, event, high_impact_reason="Otro impacto", **fields)
    author = client()
    url = f"/p/{key}/ayuda/H04/{event}/"
    page = author.get(url)
    if spec.get("form_id") == "calculation-v1":
        check.assertIn("Reported mean", author.get(url, HTTP_ACCEPT_LANGUAGE="en").content.decode())
    data = draft(page)
    data.update(citation="https://campus.example.org/anexo-2.pdf", passage=passage,
                **{"answer_" + key: value for key, value in answers.items()})
    path = submit(author, url, data).url
    row = timeline(key).get(kind="help.response")
    task = ayuda.requests(key)["H04"]["validations"][row.sequence]
    check.assertFalse(ayuda.availability(key)["P23"]["ready"])
    check.assertTrue(ayuda.availability(key)["P30"]["ready"])
    no_closure(key)
    # La especialidad de costes también admite un contraste documental sencillo.
    if impact or review_mode(call.data) != "document":
        with check.assertRaises(PermissionDenied):
            ayuda.verify(key, "H04", actor_id="Iris", response_sequence=row.sequence,
                         reason="Sin contrastar", accepted=True, consumers=[])
    return key, task, author, path


def reserve(key, task, name, *, operator=None):
    from servidor.investigacion import asignacion_aportes as reviews

    person = candidate(task, name, operator_id=operator or "operador-" + name)
    rights = frozenset() if task.public else frozenset({permission(task, person)})
    lease = reviews.assign(key, task, candidates=[person], permissions=rights)
    check.assertEqual(lease.data["agent_id"], name)
    return dict(reviewer=person, permissions=rights, reservation_id=str(lease.pk))


def no_closure(key):
    from servidor.integridad.dictamen import state
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot

    check.assertFalse(timeline(key).filter(kind__in=("trial.result", "closure.proposal", "closure.verdict")).exists())
    for question in ("P17", "P23", "P31"):
        check.assertIsNone(state(key, snapshot(key).nodes[question]["event_id"]))


def versioned_receipt(admin):
    """La autorización identifica el aporte y ambos extremos de la dependencia."""
    from pruebas.source_case import language_round_trip
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import reopen, snapshot
    from servidor.investigacion.history import record_version

    excerpts = ("Secretaría. Primer semestre de 2031.", "Lunes a viernes, 9 a 15 h.")
    key, task, author, path = receive(admin, CASES[0][1], CASES[0][3], " ".join(excerpts))
    reader = client()
    rows = timeline(key)

    def revise(question):
        old = snapshot(key).nodes[question]
        new = record_version(project_id=key, question_id=question, event_id=uuid4().hex, version=old["version"] + 1,
                             text="¿Cuál es el nuevo horario?", author_id="Sol", origin="Ensayo",
                             reason="Cambio de horario", rule_id="muestra", rule_version=1)
        reopen(key, user=admin, previous_event=old["event_id"], event_id=new.pk, reason="Cambio de periodo")
        return new.pk

    for lang, page in language_round_trip(reader, path):
        step, = elements(page, "li", **{"aria-current": "step"})
        check.assertIn("1 · Recepción" if lang == "es" else "1 · Receipt", step)
        history, = elements(page, "ol")
        first, = elements(history, "li")
        check.assertIn("Fuente recibida" if lang == "es" else "Source received", first)
        check.assertFalse(any(elements(page, "div", **{"class": "source-validations"})))
    who = reserve(key, task, "Sol")
    step, = elements(parse_html(author.get(path).content.decode()), "li", **{"aria-current": "step"})
    check.assertIn("2 · Revisión inicial", step)
    # Si cambia la pregunta con otra petición en curso, el comprobante se
    # recupera, pero ni el borrador ni el permiso de uso pasan a la nueva.
    with transaction.atomic():
        ask = dict(response_sequence=task.response_sequence, accepted=False, consumers=[])
        first = ayuda.verify(key, "H04", **who, **ask, reason="Aclara el horario.")
        data = dict(review=str(first.pk), answer_detail="Turno <mañana>.")
        endpoint = path + "completar/"
        check.assertEqual(submit(author, endpoint, data).url, path)
        latest = ayuda.requests(key)["H04"]["validations"][task.response_sequence]
        second = ayuda.verify(key, "H04", **reserve(key, latest, "Luz"), **ask, pending_fields=["validity"],
                              clarification_sequence=latest.evidence_sequence, reason="¿En qué semestre?")
        stale = dict(review=str(second.pk), answer_validity="Segundo semestre")
        revise("P17")
        before = list(rows.values())
        check.assertEqual(submit(author, endpoint, data).url, path)
        check.assertEqual(submit(author, endpoint, stale).status_code, 409)
        for extra in ({}, {"language": "en"}, {"language": "es"}):
            conflict = submit(author, endpoint, dict(data, answer_detail="Turno de tarde.", **extra))
            check.assertEqual(conflict.status_code, 409)
            check.assertNotIn("Turno de tarde.", conflict.content.decode())
        check.assertEqual(submit(reader, endpoint, stale).status_code, 403)
        for lang, page in language_round_trip(author, path):
            check.assertFalse(any(elements(page, "form", id="clarification")))
            check.assertNotIn(str(second.pk), str(page))
            update, = elements(page, "div", **{"class": "source-update"})
            check.assertIn("Aclaración sustituida" if lang == "es" else "Clarification superseded", update)
            check.assertIn("Turno <mañana>.", update)
            check.assertIn("Petición sustituida" if lang == "es" else "Request superseded", page)
            check.assertNotIn("Segundo semestre", str(page))
        check.assertEqual(list(rows.values()), before)
        transaction.set_rollback(True)
    version = revise("P23")
    approval = dict(who, response_sequence=task.response_sequence, accepted=True,
                    reason="Horario confirmado.", excerpts=excerpts, consumers=["P23", "P31"],
                    targets={"P23": version, "P31": snapshot(key).nodes["P31"]["event_id"]})
    decision = ayuda.verify(key, "H04", **approval)

    def check_uses(expected):
        from servidor.investigacion.navegacion import projection
        tree, _ = projection(snapshot(key))
        current = {label.split()[0] for label in expected}
        check.assertEqual(tree["P17"]["validated_uses"], {"H04": current} if expected else {})
        for lang, page in language_round_trip(reader, path):
            status, = elements(page, "div", **{"class": "source-validations"})
            check.assertIn(f"H04 · {'Versión del aporte' if lang == 'es' else 'Contribution version'} "
                           f"#{task.response_sequence}", str(status))
            check.assertEqual([name.children[0] for name in elements(status, "strong")], expected)
            check.assertEqual("¿Cuál es el nuevo horario?" in str(status), "P23 v2" in expected)
            check.assertEqual("¿Qué descuento está disponible?" in str(status), "P31 v1" in expected)
            step, = elements(page, "li", **{"aria-current": "step"})
            check.assertIn("5 · " if expected else "4 · ", step)
            if not expected:
                check.assertIn("Sin usos vigentes" if lang == "es" else "No current permissions", status)
            history, = elements(page, id="historial")
            check.assertEqual([dict(a.attributes)["href"] for a in elements(status, "a")],
                              [f"/p/{key}/?pregunta={name.split()[0]}#ficha" for name in expected])
            for branch in ("P23 v2", "P31 v1"):
                url = f"/p/{key}/?pregunta={branch.split()[0]}&corte={decision.sequence}#ficha"
                link, = elements(history, "a", href=url)
                check.assertIn(branch, link)
                target = reader.get(url)
                check.assertEqual((target.status_code, target.headers["Content-Language"]), (200, lang))
                card, = elements(parse_html(target.content.decode()), id="ficha")
                check.assertIn(branch.replace(" ", " · "), str(card))
                check.assertIn("H04 · Uso autorizado" if lang == "es" else "H04 · Use authorized", card)
            check.assertNotIn("Incorporado" if lang == "es" else "Incorporated", str(page))
            check.assertNotIn(who["reservation_id"], str(page))

    check_uses(["P23 v2", "P31 v1"])
    revise("P23")
    before = list(rows.values())
    with check.assertRaisesRegex(ValueError, "versiones de las preguntas"):
        ayuda.verify(key, "H04", **approval)
    check.assertEqual(list(rows.values()), before)
    check.assertFalse(ayuda.availability(key)["P23"]["ready"])
    check_uses(["P31 v1"])
    revise("P17")
    check_uses([])
    check.assertEqual(rows.get(kind="help.review"), decision)
    check.assertFalse(ayuda.availability(key)["P23"]["ready"])


def corrected_document(admin, manager):
    """El enlace de H04 pertenece a una versión concreta y no basta para autorizar P23."""
    from servidor.administracion.models import PublicSource
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import timeline

    excerpts = ("Sede Sur, 2032-02-29. Sala y luz.", "24,50 COP por turno completo de 3 horas.")
    key, original, author, path = receive(admin, CASES[1][1], CASES[1][3], " ".join(excerpts),
                                          impact="El precio afecta a dos ramas.")
    rows = timeline(key)
    entry = rows.get(kind="help.response")
    source = PublicSource.objects.filter(pk=entry.data["source_id"])
    before = source.values().get()
    endpoint = path + "completar/"
    first = reserve(key, original, "Iris")
    ask = dict(response_sequence=entry.sequence, accepted=False, consumers=[],
               reason="La cotización no se puede consultar. Corrige el enlace.")
    for names in (["document", "duration"], ["document", "document"], ["citation"]):
        with check.assertRaises(ValueError):
            ayuda.verify(key, "H04", **first, **ask, pending_fields=names)
    review = ayuda.verify(key, "H04", **first, **ask, pending_fields=["document"])
    check.assertEqual(reviews.pending_tasks(key), [])
    corrected = "https://campus.example.org/cotizaciones/C-17.pdf?anexo=1&fila=2#page=7"
    data = document_form(author, manager, path, corrected)
    check.assertEqual(data["review"], str(review.pk))
    check.assertFalse(rows.filter(kind="help.clarification").exists())
    for _ in range(2):
        check.assertEqual(submit(author, endpoint, data).url, path)
    check.assertEqual(submit(author, endpoint, dict(data, answer_document=corrected + "b")).status_code, 409)
    saved = rows.get(kind="help.clarification")
    check.assertEqual(saved.data["answers"], {"document": corrected})
    task, = reviews.pending_tasks(key)
    check.assertNotEqual(task.target_version, original.target_version)
    check.assertEqual(task.evidence_sequence, saved.sequence)
    check.assertFalse(ayuda.requests(key, until=review.sequence)["H04"]["documents"])
    with check.assertRaisesRegex(ValueError, "La tarea ya no está abierta"):
        reviews.read_evidence(key, original, **first)

    def check_status(version=saved.sequence, *, validated=False):
        for lang, pending, valid in (("es", "Aclaración pendiente de revisión", "Aclaración validada"),
                                     ("en", "Clarification awaiting review", "Clarification validated")):
            html = client().get(path, HTTP_ACCEPT_LANGUAGE=lang).content.decode()
            page = parse_html(html)
            status, = elements(page, "div", **{"class": "source-update"})
            check.assertIn(valid if validated else pending, status)
            check.assertNotIn(pending if validated else valid, status)
            check.assertNotIn("Incorporado" if lang == "es" else "Incorporated", html)
            anchor, = elements(status, "a", href=corrected)
            check.assertEqual(set(dict(anchor.attributes)["rel"].split()), {"noopener", "noreferrer", "nofollow", "ugc"})
            original_card, = elements(page, id="original")
            check.assertTrue(any(elements(original_card, "a", href=before["citation"])))
            check.assertFalse(any(elements(original_card, "a", href=corrected)))
            history, = elements(page, id="historial")
            log = list(elements(history, "li"))
            check.assertIn("C-17.pdf", log[2])
            if version != saved.sequence:
                check.assertIn("Aclaración sustituida" if lang == "es" else "Clarification superseded", log[2])
                check.assertIn(valid if validated else pending, log[4])
                check.assertIn("Duración del turno en horas · 3" if lang == "es" else
                               "Length of a booked session in hours · 3", str(log[4]))
            else:
                check.assertIn(pending, log[2])
            check.assertIn(f"#{version}", str(status))
            if validated:
                permissions, = elements(page, "div", **{"class": "source-validations"})
                check.assertIn(f"#{version}", str(permissions))
                check.assertIn("P23 v1", permissions)
            for hidden in (str(review.pk), first["reservation_id"], task.target_version):
                check.assertNotIn(hidden, html)
        check.assertEqual(ayuda.availability(key)["P23"]["ready"], validated)
        check.assertEqual(source.values().get(), before)
        check.assertEqual(rows.get(kind="help.response").data, entry.data)

    check_status()
    second = reserve(key, task, "Mar")
    evidence = reviews.read_evidence(key, task, **second)
    check.assertEqual(evidence, dict(citation=before["citation"], passage=before["passage"],
                                     answers=entry.data["answers"], clarifications=[{"document": corrected}]))
    # El resumen ofrece el último enlace. El historial conserva todos los anteriores.
    with transaction.atomic():
        other = ayuda.verify(key, "H04", **second, **ask, pending_fields=["document"],
                             clarification_sequence=task.evidence_sequence)
        latest = "https://campus.example.org/C-17-revisada.pdf"
        check.assertEqual(submit(author, endpoint, dict(review=str(other.pk), answer_document=latest)).url, path)
        page = parse_html(client().get(path).content.decode())
        status, = elements(page, "div", **{"class": "source-update"})
        check.assertTrue(any(elements(status, "a", href=latest)))
        check.assertFalse(any(elements(status, "a", href=corrected)))
        history, = elements(page, id="historial")
        old, new = list(elements(history, "li"))[2::2]
        check.assertIn("C-17.pdf", old)
        check.assertIn("Aclaración sustituida", old)
        check.assertIn("C-17-revisada.pdf", new)
        check.assertIn("Aclaración pendiente de revisión", new)
        transaction.set_rollback(True)
    more = ayuda.verify(key, "H04", **second, response_sequence=entry.sequence, accepted=False, consumers=[],
                        reason="¿Cuántas horas dura el turno?", pending_fields=["duration"],
                        clarification_sequence=task.evidence_sequence)
    check_status()
    check.assertEqual(submit(author, endpoint, data).url, path)
    check.assertEqual(submit(author, endpoint, dict(data, answer_document=corrected + "b")).status_code, 409)
    check.assertEqual(rows.last(), more)
    check.assertEqual(submit(author, endpoint, dict(review=str(more.pk), answer_duration="3")).url, path)
    current, = reviews.pending_tasks(key)
    third = reserve(key, current, "Sol")
    evidence = reviews.read_evidence(key, current, **third)
    check.assertEqual(evidence["clarifications"], [{"document": corrected}, {"duration": "3"}])
    check.assertEqual(evidence["answers"], dict(entry.data["answers"], duration="3"))
    accept = dict(response_sequence=entry.sequence, accepted=True, consumers=["P23"], excerpts=excerpts,
                  clarification_sequence=current.evidence_sequence, reason="Coinciden documento y aclaración.")
    for change in (dict(clarification_sequence=saved.sequence), dict(excerpts=(corrected, corrected))):
        with check.assertRaises(ValueError):
            ayuda.verify(key, "H04", **third, **dict(accept, **change))
    opinion = ayuda.verify(key, "H04", **third, **accept)
    check.assertEqual(opinion.kind, "help.opinion")
    check_status(current.evidence_sequence)
    last = reserve(key, current, "Luz")
    accepted = ayuda.verify(key, "H04", **last, **accept)
    check.assertEqual(accepted.kind, "help.review")
    check_status(current.evidence_sequence, validated=True)
    check.assertEqual(submit(author, endpoint, data).url, path)
    check.assertEqual(rows.filter(kind="help.clarification").count(), 2)
    author.session.flush()
    check.assertEqual(submit(author, endpoint, data).status_code, 403)
    no_closure(key)


def unreviewed_document(admin):
    """Una URL sin pasaje no acredita el dato ni habilita un dictamen anterior a las reservas."""
    from servidor.administracion.fuentes import submit_source
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import append, editing, timeline

    key, task, author, path = receive(admin, CASES[0][1], CASES[0][3], "")
    seq = task.response_sequence
    ask = ayuda.verify(key, "H04", actor_id="Iris", response_sequence=seq, accepted=False, consumers=[],
                       reason="El enlace no abre.", pending_fields=["document"])
    corrected = "https://campus.example.org/anexo-3.pdf"
    answer = dict(review=str(ask.pk), answer_document=corrected)
    check.assertEqual(submit(author, path + "completar/", answer).url, path)
    current, = reviews.pending_tasks(key)
    accept = dict(response_sequence=seq, clarification_sequence=current.evidence_sequence,
                  accepted=True, consumers=["P23"], reason="Sin comprobar")
    with check.assertRaises(PermissionDenied):
        ayuda.verify(key, "H04", actor_id="Iris", **accept)
    # Tampoco se admite como dictamen histórico al reconstruir el expediente.
    with transaction.atomic():
        with editing(key) as project:
            append(project, ask.event_id, kind="help.review", actor_id="Iris", reason="Sin comprobar",
                   data=dict(request_id="H04", response_sequence=seq, source_id=ask.data["source_id"],
                             clarification_sequence=current.evidence_sequence, accepted=True, uses={}))
        with check.assertLogs("servidor.investigacion.ayuda", level="WARNING"):
            check.assertIsNone(ayuda.requests(key)["H04"]["accepted"])
        transaction.set_rollback(True)
    reviewer = reserve(key, current, "Mar")
    evidence = reviews.read_evidence(key, current, **reviewer)
    for quote in (corrected, evidence["citation"], "campus"):
        with check.assertRaisesRegex(ValueError, "pasaje"):
            ayuda.verify(key, "H04", **reviewer, **accept, excerpts=(quote, quote))
    check.assertFalse(ayuda.availability(key)["P23"]["ready"])
    check.assertEqual(timeline(key).filter(kind="help.clarification").count(), 1)

    # Otro documento puede resolver la solicitud sin validar esta corrección.
    other = submit_source(project_id=key, event_id=ask.event_id, contribution_id=uuid4(),
                          citation="https://campus.example.org/horario.pdf", passage="Secretaría. Enero de 2031.")
    entry = ayuda.respond(key, "H04", source_id=other.pk, answers=CASES[0][3])
    another = ayuda.requests(key)["H04"]["validations"][entry.sequence]
    ayuda.verify(key, "H04", **reserve(key, another, "Luz"), response_sequence=entry.sequence,
                 accepted=True, consumers=["P23"], excerpts=("Secretaría", "Enero de 2031"), reason="Otro anexo.")
    check.assertTrue(ayuda.availability(key)["P23"]["ready"])
    page = parse_html(author.get(path).content.decode())
    update, = elements(page, "div", **{"class": "source-update"})
    check.assertIn("Aclaración sin validar · Solicitud cerrada", update)
    stage, = elements(page, "li", **{"aria-current": "step"})
    check.assertIn("Solicitud cerrada", stage)
    check.assertNotIn("Uso autorizado", page)
    check.assertNotIn("Aclaración validada", page)
    check.assertFalse(list(elements(page, "div", **{"class": "source-validations"})))
    check.assertTrue(any(elements(update, "a", href=corrected)))
    check.assertNotIn(other.citation, page)


def high_impact(admin, manager):
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import append, editing, timeline

    excerpts = ("Sede Sur, 2032-02-29. Sala y luz.", "24,50 COP por turno completo de 3 horas.")
    spec = dict(CASES[1][1], branch_effects=QUOTE_EFFECTS)
    key, original, author, path = receive(admin, spec, CASES[1][3], " ".join(excerpts),
                                          impact="El coste determina el presupuesto de dos ramas.")
    rows = timeline(key)
    first = reserve(key, original, "Iris")
    seq = original.response_sequence
    question = ayuda.verify(key, "H04", **first, response_sequence=seq, accepted=False,
                            pending_fields=["duration"], reason="¿Cuántas horas cubre el turno?", consumers=[],
                            excerpt_values={"duration": "3"})
    for lang, action, missing, detail in (
        ("es", "Acción pendiente", "Qué falta", "Duración del turno en horas"),
        ("en", "Action needed", "Missing information", "Length of a booked session in hours"),
    ):
        page = parse_html(author.get(path, HTTP_ACCEPT_LANGUAGE=lang).content.decode())
        box, = elements(page, "div", **{"class": "source-next"})
        note, = elements(box, id="discrepancy_duration")
        check.assertIn("indicaste 2,5 horas" if lang == "es" else "entered 2.5 hours", note)
        check.assertIn("figuran 3" if lang == "es" else "excerpt says 3", note)
        field, = elements(box, "textarea", name="answer_duration")
        check.assertFalse(field.children)
        check.assertFalse(any(elements(page, "div", **{"class": "source-validations"})))
        for item in (action, missing, detail, "COMPLETAR MI APORTE" if lang == "es" else "COMPLETE MY CONTRIBUTION"):
            check.assertIn(item, str(box))
        check.assertNotIn('id="editorial"', manager.get(path, HTTP_ACCEPT_LANGUAGE=lang).content.decode())
    check.assertEqual(submit(author, path + "completar/", dict(review=str(question.pk), answer_duration="3")).url, path)
    task, = reviews.pending_tasks(key)
    check.assertNotEqual(original.target_version, task.target_version)
    valid = dict(response_sequence=seq, accepted=True, reason="El anexo y la aclaración acreditan tres horas.",
                 excerpts=excerpts, clarification_sequence=task.evidence_sequence, consumers=["P23", "P31"])
    with check.assertRaises(PermissionDenied):
        ayuda.verify(key, "H04", **first, **valid)
    who = reserve(key, task, "Sol")
    check.assertEqual(reviews.read_evidence(key, task, **who)["answers"]["duration"], "3")
    for invalid in (None, excerpts[:1], ("Otra fuente", excerpts[1])):
        with check.assertRaises(ValueError):
            ayuda.verify(key, "H04", **who, **dict(valid, excerpts=invalid))
    with check.assertRaises(PermissionDenied):
        ayuda.verify(key, "H04", **dict(who, reviewer=replace(who["reviewer"], operator_id="otro")), **valid)

    def assess(_):
        return ayuda.verify(key, "H04", **who, **valid)

    opinion, retry = simultaneous(assess, range(2))
    check.assertEqual(opinion, retry)
    check.assertEqual((opinion.kind, opinion.data["stage"], opinion.data["uses"]), ("help.opinion", "peer", {}))
    check.assertEqual(opinion.data["target_version"], task.target_version)
    evidence = opinion.data["independence"]
    check.assertEqual(evidence["declared"], [])
    check.assertIs(evidence["prior_exposure"], False)
    check.assertEqual(evidence["requester_operator"], dict(state="distinct", reference="L5"))
    check.assertEqual(evidence["links"]["exposure"], dict(state="none_found", reference="L4"))
    check.assertNotIn("authors", evidence)
    check.assertIsNone(ayuda.requests(key)["H04"]["accepted"])
    check.assertFalse(ayuda.availability(key)["P23"]["ready"])
    with check.assertRaises(PermissionDenied):
        reviews.read_evidence(key, task, **who)
    public = author.get(path).content.decode()
    check.assertIn("Falta una segunda revisión independiente", public)
    check.assertNotIn(valid["reason"], public)
    # Ni una copia de otra versión ni una fuente cruzada deben integrarse al reconstruir el historial.
    with transaction.atomic():
        with editing(key) as project:
            for change in (dict(target_version=original.target_version), dict(source_id=str(uuid4())),
                           dict(operator_id="operador-Sol"), dict(previous_opinions=[]),
                           dict(reservation_id=str(uuid4())), dict(reservation_id=who["reservation_id"])):
                copied = dict(opinion.data, accepted=True, previous_opinions=[opinion.sequence],
                              stage="validated", operator_id="operador-Otra")
                append(project, opinion.event_id, actor_id="Otra", kind="help.review",
                       data=copied | change, reason="Copia ajena")
        with check.assertLogs("servidor.investigacion.ayuda", level="WARNING") as warnings:
            page = author.get(path).content.decode()
        check.assertEqual(len(warnings.records), 6)
        check.assertNotIn("Copia ajena", page)
        check.assertNotIn("Insumo validado", page)
        transaction.set_rollback(True)
    denied = reviews.assign(key, task, candidates=[
        candidate(task, "Sol", operator_id="nuevo"),
        candidate(task, "Otra", operator_id="operador-Sol"), candidate(task, "SinOperador")])
    check.assertIsNone(denied.data["agent_id"])
    check.assertCountEqual([e["reasons"] for e in denied.data["denied"]],
                           [["already_reviewed"], ["reviewer_operator_shared"], ["unknown_operator"]])
    final = reserve(key, task, "Luz")
    with check.assertRaises(PermissionDenied):
        assess(None)
    # El primer dictamen propone ambos usos. Solo el último decide cuáles concede.
    check.assertEqual(set(opinion.data["proposed_uses"]), {"P23", "P31"})
    with transaction.atomic():
        decision = dict(valid, consumers=[], reason="Valido la tarifa sin autorizar usos.")
        saved = ayuda.verify(key, "H04", **final, **decision)
        check.assertEqual(ayuda.verify(key, "H04", **final, **decision), saved)
        with check.assertRaisesRegex(ValueError, "Ya se registró un dictamen"):
            ayuda.verify(key, "H04", **final, **valid)
        check.assertEqual(rows.last(), saved)
        check.assertEqual(ayuda.requests(key)["H04"]["accepted"], saved)
        check.assertEqual(saved.data["uses"], {})
        check.assertEqual(reviews.pending_tasks(key), [])
        view = ayuda.availability(key)
        check.assertEqual(view["P23"]["missing"], ["P17"])
        check.assertCountEqual(view["P31"]["missing"], ["P17", "P30"])
        transaction.set_rollback(True)
    result = ayuda.verify(key, "H04", **final, **dict(valid, reason="La tarifa exige pagar todo el turno."))
    check.assertEqual(result.data["previous_opinions"], [opinion.sequence])
    check.assertEqual(result.data["source_id"], opinion.data["source_id"])
    check.assertEqual(rows.filter(kind="help.opinion").count(), 1)
    check.assertEqual(reviews.pending_tasks(key), [])
    check.assertEqual(reviews.pending_tasks(key, until=opinion.sequence), [task])
    check.assertFalse(ayuda.availability(key, until=opinion.sequence)["P23"]["ready"])
    check.assertTrue(ayuda.availability(key)["P23"]["ready"])
    check.assertEqual(ayuda.availability(key)["P31"]["missing"], ["P30"])
    for lang, title in (("es", "Insumo validado"), ("en", "Input validated")):
        page = author.get(path, HTTP_ACCEPT_LANGUAGE=lang).content.decode()
        check.assertIn(title, page)
        check.assertIn(valid["reason"], page)
        parsed = parse_html(page)
        step, = elements(parsed, "li", **{"aria-current": "step"})
        check.assertIn("5 · Uso autorizado" if lang == "es" else "5 · Use authorized", str(step))
        check.assertNotIn("Incorporado" if lang == "es" else "Incorporated", page)
        check.assertIn("Aclaración validada" if lang == "es" else "Clarification validated", page)
        summary, = elements(parsed, "div", **{"class": "source-status"})
        check.assertIn("P23 v1", str(summary))
        check.assertIn(QUOTE_EFFECTS["P23"] if lang == "es" else "We can now calculate the annual cost of the room.",
                       str(summary))
        check.assertIn("P31 v1", str(summary))
        check.assertIn(QUOTE_EFFECTS["P31"] if lang == "es" else "we still need to confirm the discount in P30.",
                       str(summary))
        history, = elements(parsed, "ol")
        events = list(elements(history, "li"))
        check.assertEqual(len(events), 5)
        for idx, number in ((1, 1), (3, 2), (4, 3)):
            agent = "Agente revisor" if lang == "es" else "Reviewing agent"
            check.assertIn(f"{agent} {number}", str(events[idx]))
        check.assertIn("Dictamen favorable" if lang == "es" else "Favorable assessment", str(events[3]))
        for private in ("operador-Sol", "requester_operator", "none_found", "turno-Luz"):
            check.assertNotIn(private, page)
        panel = manager.get(f"/gestion/p/{key}/", HTTP_ACCEPT_LANGUAGE=lang).content.decode()
        for item in ("Sol", "Luz", *excerpts):
            check.assertIn(item, panel)
    no_closure(key)
    print("2 dictámenes independientes · P23 disponible · P31 espera P30")


def private_dependency(admin, manager):
    """Un requisito privado cambia la disponibilidad, sin añadir su expediente al seguimiento."""
    from pruebas.ayuda_rama_case import check_waiting
    from servidor.investigacion import ayuda
    from servidor.investigacion.grafo import reopen, snapshot
    from servidor.investigacion.history import record_version

    excerpts = ("Sala Sur, 2032-02-29. Sala y luz.", "24,50 COP por turno de 2,5 horas.")
    key, task, author, path = receive(admin, dict(CASES[1][1], branch_effects=QUOTE_EFFECTS),
                                     CASES[1][3], " ".join(excerpts))
    accepted = ayuda.verify(key, "H04", **reserve(key, task, "Iris"), response_sequence=task.response_sequence,
                            accepted=True, reason="La cotización identifica el turno.", excerpts=excerpts,
                            consumers=["P23", "P31"])
    check.assertTrue(ayuda.availability(key)["P23"]["ready"])
    with transaction.atomic():
        # Mismo código pendiente, pero ahora se pide otro dato. P23 no depende de P30.
        old = snapshot(key).nodes["P30"]["event_id"]
        revised = record_version(project_id=key, question_id="P30", event_id=uuid4().hex, version=2,
                                 text="¿Qué seguro se exige?", author_id="Sol", origin="Ensayo",
                                 reason="Cambio de requisito", rule_id="muestra", rule_version=1)
        reopen(key, user=admin, previous_event=old, event_id=revised.pk, reason="Cambio de requisito")
        for lang, allowed, old_text in (("es", QUOTE_EFFECTS["P23"], "confirmar el descuento"),
                                        ("en", "We can now calculate", "confirm the discount")):
            page = parse_html(client().get(path, HTTP_ACCEPT_LANGUAGE=lang).content.decode())
            effects, = elements(page, "div", **{"class": "source-validations"})
            check.assertIn(allowed, effects)
            check.assertIn("P30 (¿Qué seguro se exige?)", effects)
            check.assertNotIn(old_text, effects)
        transaction.set_rollback(True)
    private = ayuda.request_help(key, accepted.event_id, request_id="H997", category="datos", actor_id="Vega",
                                 need="Anexo reservado", attempts="Directorio interno", action="Cotejar el acta",
                                 responsible="Unidad de contratos", public=False)
    check.assertEqual(ayuda.availability(key)["P23"]["requests"], ["H997"])
    for locale, waiting, ready in (("es", "En espera de", "Ya se puede"), ("en", "Waiting for", "We can now")):
        panel = manager.get(f"/gestion/p/{key}/", HTTP_ACCEPT_LANGUAGE=locale).content.decode()
        check.assertIn(private.reason, panel)
        tree = client().get(f"/p/{key}/", {"pregunta": "P23"}, HTTP_ACCEPT_LANGUAGE=locale).content.decode()
        sheet, = elements(parse_html(tree), id="ficha")
        check.assertIn("H04 · Uso autorizado" if locale == "es" else "H04 · Use authorized", sheet)
        check_waiting(sheet, "Espera a" if locale == "es" else "Waiting for", ["P17"])
        check.assertIn("[#]", sheet)
        check.assertNotIn("H997", tree)
        check.assertNotIn(private.reason, tree)
        for browser in (author, client(), manager):
            html = browser.get(path, HTTP_ACCEPT_LANGUAGE=locale).content.decode()
            status, = elements(parse_html(html), "div", **{"class": "source-status"})
            for visible in ("H04", "P23", "P31", waiting + " P17", "P30"):
                check.assertIn(visible, str(status))
            for hidden in (ready, "can now help", "Para comparar alternativas", "To compare alternatives",
                           "H997", str(private.pk), private.reason, "Directorio interno",
                           "Cotejar el acta", "Unidad de contratos"):
                check.assertNotIn(hidden, html)
    check.assertEqual(ayuda.requests(key)["H04"]["accepted"], accepted)


def excerpt_discrepancy(admin):
    """Solo se comparan los datos señalados del pasaje y los declarados en esta versión."""
    from servidor.administracion.fuentes import source_tracking, tracking_snapshot
    from servidor.administracion.models import PublicSource
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.validacion_aportes import excerpt_discrepancies

    passage = "Sede <Sur>. Turno de 2,5 horas. En otro periodo, 2.00 horas. Precio 24,50 COP."
    original = dict(CASES[1][3], duration="2", origin="Sede Norte")
    key, task, author, path = receive(admin, CASES[1][1], original, passage)
    source = PublicSource.objects.get(event__project_id=key)
    seq = task.response_sequence
    rows = timeline(key)
    ask = dict(response_sequence=seq, accepted=False, consumers=[], pending_fields=["duration", "origin", "amount"],
               reason="Comprueba la sede, el importe y la duración del turno.", **reserve(key, task, "Iris"))
    before = list(rows.values())
    with transaction.atomic():
        # Dos duraciones no identifican cuál leyó el revisor.
        ayuda.verify(key, "H04", **ask)
        form, = elements(parse_html(author.get(path).content.decode()), "form", id="clarification")
        check.assertFalse(any(elements(form, "p", **{"class": "source-discrepancy"})))
        fields = source_tracking(source)["pending"].fields
        for ambiguous in ("Turno de 3 horas y media.", "Cada turno dura 3 h 30 min.",
                          "Each session lasts 3 hours or more.", "Turno de 3 a 4 horas."):
            check.assertEqual(excerpt_discrepancies(fields, original, ambiguous, None), {})
        for explicit in ("Turno completo de 2,5 horas por 30 EUR.", "Each session lasts 2,5 hours."):
            check.assertEqual(excerpt_discrepancies(fields, original, explicit, None),
                              {"duration": {"declared": "2", "observed": "2,5"}})
        transaction.set_rollback(True)
    for invalid in ({}, ["2,5"], {"duration": "1,5"}, {"duration": "2.00"}, {"duration": "5"},
                    {"duration": " 2,5"}, {"duration": "horas"}, {"duration": 2.5}, {"amount": "24,50"},
                    {"document": "Sede"}, {"validity": "otro periodo"}, {"duration": "2,5", "origin": "Ajena"}):
        with check.assertRaises(ValueError):
            ayuda.verify(key, "H04", **ask, excerpt_values=invalid)
    observed = {"duration": "2,5", "origin": "Sede <Sur>"}
    for change in ({"pending_fields": None}, {"accepted": True}, {"pending_fields": ["billing_unit"]}):
        with check.assertRaises(ValueError):
            ayuda.verify(key, "H04", **dict(ask, **change), excerpt_values=observed)
    check.assertEqual(list(rows.values()), before)
    review = ayuda.verify(key, "H04", **ask, excerpt_values=observed)
    check.assertEqual(ayuda.verify(key, "H04", **ask, excerpt_values=observed), review)
    with check.assertRaises(ValueError):
        ayuda.verify(key, "H04", **ask, excerpt_values={"duration": "2,5"})
    check.assertEqual(review.data["uses"], {})
    check.assertNotIn("checks", review.data)
    projection = tracking_snapshot(key)
    projection[1]["H04"]["reviews"][seq].data["excerpt_values"] = {"duration": "12"}
    check.assertFalse(source_tracking(source, projection=projection)["discrepancies"])
    page = author.get(path).content.decode()
    check.assertIn("Sede &lt;Sur&gt;", page)
    check.assertNotIn("Sede <Sur>", page)
    form, = elements(parse_html(page), "form", id="clarification")
    for name in ("duration", "origin", "amount"):
        field, = elements(form, "textarea", name="answer_" + name)
        check.assertFalse(field.children)
        if name in observed:
            hint, = elements(form, id="discrepancy_" + name)
            check.assertIn(original[name], hint)
            check.assertIn(observed[name], hint)
            check.assertEqual(dict(field.attributes)["aria-describedby"], "discrepancy_" + name)
        else:
            check.assertNotIn("aria-describedby", dict(field.attributes))
    endpoint = path + "completar/"
    draft = dict(review=str(review.pk), answer_duration="0", answer_origin="Aún lo compruebo", answer_amount="24.50")
    for change, status in (({}, 400), ({"language": "en", "retry": "1"}, 200)):
        reply = submit(author, endpoint, dict(draft, **change))
        check.assertEqual(reply.status_code, status)
        form, = elements(parse_html(reply.content.decode()), "form", id="clarification")
        field, = elements(form, "textarea", name="answer_duration")
        check.assertEqual(field.children, ["0"])
        check.assertCountEqual(dict(field.attributes)["aria-describedby"].split(),
                               ["error_duration", "discrepancy_duration"])
        check.assertIn(draft["answer_origin"], form)
    check.assertEqual(rows.last(), review)
    corrected = dict(draft, answer_duration="2.25", answer_origin=observed["origin"])
    check.assertEqual(submit(author, endpoint, corrected).url, path)
    saved = rows.get(kind="help.clarification")
    check.assertEqual(saved.data["answers"]["duration"], "2.25")
    # La segunda petición parte de la última respuesta y no hereda la pista del otro campo.
    task = ayuda.requests(key)["H04"]["validations"][seq]
    ayuda.verify(key, "H04", **reserve(key, task, "Luz"), response_sequence=seq, accepted=False, consumers=[],
                 reason="Confirma la duración.", pending_fields=["duration"], excerpt_values={"duration": "2,5"},
                 clarification_sequence=saved.sequence)
    form, = elements(parse_html(author.get(path).content.decode()), "form", id="clarification")
    check.assertIn("You entered 2.25 hours in the form, but the excerpt says 2.5.", form)
    field, = elements(form, "textarea", name="answer_duration")
    check.assertFalse(field.children)
    check.assertEqual(submit(author, endpoint, dict(draft, language="es")).status_code, 409)
    check.assertEqual(rows.filter(kind="help.clarification").count(), 1)
    check.assertEqual(rows.get(pk=review.pk).data["excerpt_values"], observed)
    check.assertEqual(ayuda.requests(key)["H04"]["responses"][seq].data["answers"], original)
    check.assertFalse(ayuda.availability(key)["P23"]["ready"])
    no_closure(key)


def measurement(admin):
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import append, editing

    for i, value, unit in ((2, "-3.50", "ms"), (3, "8,24", "m")):
        excerpts = ("Tabla 2", value + " " + unit)
        key, task, author, path = receive(admin, CASES[i][1], CASES[i][3], " · ".join(excerpts))
        check.assertIn("Contraste experimental pendiente", author.get(path).content.decode())
        who = reserve(key, task, "Luz")
        proof = dict(reference="Cuaderno de contraste C-1, fila 4", value=value, unit=unit)
        review = dict(response_sequence=task.response_sequence, accepted=True, consumers=[], excerpts=excerpts,
                      reason="La lectura independiente coincide con la tabla.", **who)
        # Ni una selección real ni una cita sustituyen el registro de contraste.
        case = ayuda.requests(key)["H04"]
        response = case["responses"][task.response_sequence]
        if i == 3:
            # El anexo corregido sigue siendo la misma fuente para el contraste independiente.
            with transaction.atomic():
                prompt = ayuda.verify(key, "H04", **who, response_sequence=response.sequence,
                                      accepted=False, consumers=[], pending_fields=["document"],
                                      reason="El registro no está accesible.")
                corrected = "https://campus.example.org/registro-M2.pdf"
                answer = dict(review=str(prompt.pk), answer_document=corrected)
                check.assertEqual(submit(author, path + "completar/", answer).url, path)
                current = ayuda.requests(key)["H04"]["validations"][response.sequence]
                fresh = dict(review, **reserve(key, current, "Sol"), clarification_sequence=current.evidence_sequence)
                with check.assertRaisesRegex(ValueError, "referencia independiente"):
                    ayuda.verify(key, "H04", **fresh, contrast=dict(proof, reference=corrected))
                result = ayuda.verify(key, "H04", **fresh, contrast=proof)
                check.assertEqual(ayuda.requests(key)["H04"]["accepted"], result)
                transaction.set_rollback(True)
        with transaction.atomic():
            with editing(key) as project:
                append(project, response.event_id, kind="help.review", actor_id="Luz", reason="Sin contraste",
                       data=dict(request_id="H04", source_id=response.data["source_id"], accepted=True, uses={},
                                 response_sequence=response.sequence, target_version=task.target_version,
                                 evidence_sequence=task.evidence_sequence, reservation_id=who["reservation_id"]))
            with check.assertLogs("servidor.investigacion.ayuda", level="WARNING"):
                check.assertIsNone(ayuda.requests(key)["H04"]["accepted"])
            transaction.set_rollback(True)
        for bad in (None, dict(proof, unit="s"), dict(proof, value="8.25"), dict(proof, reference=""),
                    dict(proof, reference=" HTTPS://campus.example.org/anexo-2.pdf "),
                    dict(proof, reference="  https://campus.example.org/anexo-2.pdf\n")):
            with check.assertRaises(ValueError):
                ayuda.verify(key, "H04", contrast=bad, **review)
        result = ayuda.verify(key, "H04", contrast=proof, **review)
        check.assertEqual(result.data["contrast"], proof)
        check.assertFalse(ayuda.availability(key)["P23"]["ready"])
        no_closure(key)


def private_measurement(admin):
    from servidor.administracion.proyectos import activate
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import timeline

    for unit, agrees in (("m", True), (None, False)):
        project = activate(user=admin, question="¿Cuánto mide la sala?")
        key = project.pk
        call = ayuda.request_help(key, project.root_id, actor_id="Vega", request_id="H997", category="instrumento",
                                  unit=unit, attempts="Plano", need="Longitud", action="Medir", responsible="Equipo")
        row = ayuda.respond_private(key, "H997", user=admin, expected=call.sequence, request_uid=str(call.pk),
                                    token=str(uuid4()), response="Medidor M-8 · 18,24 m · precisión de 0,01 m.")
        task, = reviews.pending_tasks(key)
        lease = reserve(key, task, "Sol")
        check.assertEqual(reviews.read_evidence(key, task, **lease)["response"], row.data["response"])
        proof = dict(reference="Cuaderno de control, folio B", value="18.240", unit="m")
        review = dict(response_sequence=row.sequence, accepted=True, consumers=[], reason="Coincide la lectura.",
                      excerpts=("Medidor M-8", "18,24 m"), contrast=proof, **lease)
        for change in (dict(contrast=dict(proof, unit="mm")), dict(contrast=dict(proof, value="99")),
                       dict(excerpts=("Medidor M-8", "8,24 m"), contrast=dict(proof, value="8,24")),
                       dict(excerpts=("Medidor M-8", "precisión"))):
            with check.assertRaises(ValueError):
                ayuda.verify(key, "H997", **(review | change))
        if not agrees:
            review.update(accepted=False, dispute=True, reason="El control no coincide con la lectura.",
                          contrast=dict(proof, value="99"))
        result = ayuda.verify(key, "H997", **review)
        check.assertEqual(result.data["response_id"], str(row.pk))
        check.assertEqual(result.data["contrast"], review["contrast"])
        case = ayuda.requests(key)["H997"]
        check.assertEqual(case["accepted"], result if agrees else None)
        if not agrees:
            check.assertEqual(case["opinions"][row.sequence][-1].data["stage"], "debate")
        check.assertFalse(timeline(key).filter(kind__in=("trial.result", "closure.proposal", "closure.verdict")).exists())
        page = client().get(f"/p/{key}/").content.decode()
        for marker in ("H997", "Medidor M-8", "folio B", review["reason"]):
            check.assertNotIn(marker, page)


def computation(admin):
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import append, editing, timeline

    for declared in ("4,25", "4.25000000000000000000000000001"):
        answers = dict(first="2,5", second="6", unit="s", result=declared)
        excerpts = ("Tiempos en segundos", "2,5 y 6")
        key, task, author, path = receive(admin, dict(category="datos", form_id="calculation-v1", unit="s"),
                                         answers, " · ".join(excerpts) + " · Media " + declared)
        rows = timeline(key)
        check.assertIn("Reproducción y verificación pendientes", author.get(path).content.decode())
        who = reserve(key, task, "Nara")
        review = dict(response_sequence=task.response_sequence, accepted=True, consumers=[],
                      reason="La media exacta coincide.", excerpts=excerpts, **who)
        with check.assertRaises(ValueError):
            reviews.record_calculation(key, task, value="4.25", unit="s", **who)
        packet = reviews.read_evidence(key, task, **who)
        check.assertEqual(packet, dict(method="mean", first="2,5", second="6", unit="s"))
        card, = ayuda.private_cases(key, user=admin, include_public=True)
        pending, = card["pending"]
        check.assertEqual(set(pending), {"version", "stage", "agent", "label"})
        check.assertEqual(card["assessments"], [])
        check.assertNotIn(declared, str(pending))
        with check.assertRaises(ValueError):
            ayuda.verify(key, "H04", **review)
        # Programa fijo del ensayo. Solo recibe el método, la unidad y los operandos.
        calculator = """from decimal import Decimal
import json, sys
values = json.load(sys.stdin)
print(sum(Decimal(values[k].replace(',', '.')) for k in ('first', 'second')) / 2)
"""
        value = subprocess.run([sys.executable, "-I", "-S", "-c", calculator], input=json.dumps(packet),
                               env={}, text=True, capture_output=True, timeout=5, check=True).stdout.strip()
        for wrong, unit in ((value, "ms"), ("4.25000000000000000000000000001", "s")):
            with check.assertRaises(ValueError):
                reviews.record_calculation(key, task, value=wrong, unit=unit, **who)
        # Copiar el resultado correcto de otro agente no abre la cifra declarada.
        with transaction.atomic():
            origin = rows.get(kind="validation.inputs")
            with editing(key) as project:
                append(project, origin.event_id, kind="validation.calculation", actor_id="Otra",
                       data=dict(origin.data, origin=origin.sequence, value=value), reason="Copia cruzada")
            with check.assertRaises(ValueError):
                reviews.read_evidence(key, task, **who)
            check.assertFalse(rows.filter(kind="validation.contrast").exists())
            transaction.set_rollback(True)
        calculation = reviews.record_calculation(key, task, value=value, unit="s", **who)
        check.assertEqual(reviews.record_calculation(key, task, value=value, unit="s", **who), calculation)
        with check.assertRaises(ValueError):
            ayuda.verify(key, "H04", **review)
        evidence = reviews.read_evidence(key, task, **who)
        check.assertEqual(evidence["answers"], answers)
        check.assertEqual(reviews.read_evidence(key, task, **who), evidence)
        check.assertLess(rows.get(kind="validation.inputs").sequence, calculation.sequence)
        check.assertLess(calculation.sequence, rows.get(kind="validation.contrast").sequence)
        if declared == "4,25":
            result = ayuda.verify(key, "H04", **review)
            check.assertEqual(result.data["calculation"], calculation.sequence)
        else:
            with check.assertRaises(ValueError):
                ayuda.verify(key, "H04", **review)
            clarification = ayuda.verify(key, "H04", **dict(review, accepted=False, excerpts=None,
                                        pending_fields=["result"], reason="Comprueba la media sin redondear."))
            check.assertEqual(submit(author, path + "completar/", dict(
                review=str(clarification.pk), answer_result="4.25")).url, path)
            updated, = reviews.pending_tasks(key)
            exposed = candidate(updated, "Nara", operator_id="otro")
            same_operator = candidate(updated, "Otro", operator_id="operador-Nara")
            blocked = reviews.assign(key, updated, candidates=[exposed, same_operator])
            check.assertIsNone(blocked.data["agent_id"])
            check.assertEqual([d["reasons"] for d in blocked.data["denied"]], [["prior_exposure"]] * 2)
            fresh = reserve(key, updated, "Isa")
            check.assertEqual(reviews.read_evidence(key, updated, **fresh), packet)
            with check.assertRaises(ValueError):
                ayuda.verify(key, "H04", **dict(review, **fresh, clarification_sequence=updated.evidence_sequence))
            new = reviews.record_calculation(key, updated, value=value, unit="s", **fresh)
            check.assertNotEqual(new.sequence, calculation.sequence)
            amended = reviews.read_evidence(key, updated, **fresh)
            check.assertEqual(amended["answers"]["result"], "4.25")
            result = ayuda.verify(key, "H04", **dict(review, **fresh, clarification_sequence=updated.evidence_sequence))
            check.assertEqual(result.data["calculation"], new.sequence)
            check.assertIsNone(ayuda.requests(key, until=new.sequence)["H04"]["accepted"])
        check.assertEqual(ayuda.requests(key)["H04"]["accepted"], result)
        no_closure(key)
    print("Recálculo anterior al contraste · diferencia exacta · segunda reproducción tras aclarar")


def dispute(admin, manager):
    from django.contrib.auth import get_user_model
    from servidor.administracion.proyectos import activate
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import timeline

    project = activate(user=admin, question="¿Qué sala se puede utilizar en el ensayo?")
    key = project.pk
    call = ayuda.request_help(key, project.root_id, actor_id="Vega", request_id="H997", category="datos",
                              attempts="Consulta", need="Tarifa", action="Cotejar", responsible="Dirección",
                              high_impact_reason="Afecta al presupuesto del campus.")
    scope = dict(expected=call.sequence, request_uid=str(call.pk))
    excerpts = ("Anexo reservado", "15 EUR por hora")
    row = ayuda.respond_private(key, "H997", user=admin, **scope, token=str(uuid4()), response=" · ".join(excerpts))
    task, = reviews.pending_tasks(key)
    with check.assertRaises(PermissionDenied):
        ayuda.verify(key, "H997", **scope, user=get_user_model().objects.create_superuser(
            username="otra", password=None), response_sequence=row.sequence, accepted=True,
            response_uid=str(row.pk), reason="Atajo", consumers=[])
    history = []
    for agent, disagrees, reason, stage in (
        ("Sol", False, "La tarifa se aplica al campus.", "peer"),
        ("Luz", True, "La sala A está excluida del anexo.", "debate"),
        ("Isa", False, "La tabla menciona todo el campus.", "intervention"),
    ):
        who = reserve(key, task, agent)
        check.assertEqual(reviews.read_evidence(key, task, **who), {"response": row.data["response"]})
        decision = dict(response_sequence=row.sequence, accepted=not disagrees, dispute=disagrees,
                        reason=reason, excerpts=excerpts, consumers=[], **who)
        with check.assertRaises(PermissionDenied):
            ayuda.verify(key, "H997", **dict(decision, permissions=frozenset()))
        opinion = ayuda.verify(key, "H997", **decision)
        check.assertEqual(ayuda.verify(key, "H997", **decision), opinion)
        check.assertEqual(opinion.data["previous_opinions"], history)
        history.append(opinion.sequence)
        check.assertEqual(opinion.data["stage"], stage)
        check.assertIsNone(ayuda.requests(key)["H997"]["accepted"])
        check.assertFalse(ayuda.availability(key)["P1"]["ready"])
        card, = ayuda.private_cases(key, user=admin, until=opinion.sequence)
        check.assertEqual(card["pending"][0]["stage"], stage)
        check.assertIsNone(card["pending"][0]["agent"])
        check.assertNotIn("H997", client().get(f"/p/{key}/").content.decode())
        for lang, label in (("es", "Se necesita intervención humana"), ("en", "Human intervention is needed")):
            page = manager.get(f"/gestion/p/{key}/", HTTP_ACCEPT_LANGUAGE=lang).content.decode()
            check.assertIn(reason, page)
            check.assertEqual(label in page, stage == "intervention")
            for value in ("operador-", "turno-", who["reservation_id"], 'value="accept"'):
                check.assertNotIn(value, page)
    check.assertEqual(reviews.pending_tasks(key), [])
    check.assertEqual(reviews.pending_tasks(key, until=history[1]), [task])
    with check.assertRaises(ValueError):
        reserve(key, task, "Otro")
    check.assertFalse(timeline(key).filter(kind__in=("help.review", "help.use", "trial.result", "closure.verdict")).exists())
    print("3 dictámenes · intervención humana · 0 cierres")


def check_disputed_uses(key, uid, manager, *hidden):
    """La intervención mantiene los dos usos bloqueados, incluso con un aviso o anexo."""
    from servidor.agentes import mercado
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot

    graph = snapshot(key)
    case = ayuda.requests(key)[uid]
    check.assertIsNone(case["accepted"])
    check.assertFalse(ayuda.authorized_consumers(graph, case))
    check.assertFalse(timeline(key).filter(kind__in=("help.review", "help.use")).exists())
    for lang, waiting, blocked in (("es", "Se necesita intervención humana", "Uso bloqueado"),
                                   ("en", "Human intervention is needed", "Use blocked")):
        panel = manager.get(f"/gestion/p/{key}/", HTTP_ACCEPT_LANGUAGE=lang).content.decode()
        check.assertIn(waiting, panel)
        check.assertEqual(panel.count(blocked), 2)
        page = client().get(f"/p/{key}/", {"pregunta": "P17"}, HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual((page.status_code, page["Content-Language"]), (200, lang))
        tree = unescape(page.content.decode())
        for value in hidden:
            check.assertNotIn(value, tree)
    for question in ("P17", "P23", "P30", "P31"):
        mercado.publish_task(key, graph.nodes[question]["event_id"], actor_id="equipo", task_id=question,
                             role="check", target_version="V1", skill="costes", estimated_minutes=5,
                             estimated_tokens=100, priority=1, reason="Contrastar el horario.")
    operator = mercado.Session("Mar", "sesion-Mar", frozenset({"costes"}), 10, 500)
    offer, = mercado.recommendations(key, session=operator)
    check.assertEqual(offer["question_id"], "P30")
    slot = dict(session=operator, task_version="t1", role="check", slot_id="slot_1")
    for q in ("P17", "P23", "P31"):
        with check.assertRaises(Rejected) as denied:
            mercado.reserve_task(key, task_id=q, **slot)
        check.assertEqual(denied.exception.error["code"], "task_no_longer_open")
    check.assertEqual(mercado.reserve_task(key, task_id="P30", **slot)["event_id"], graph.nodes["P30"]["event_id"])


def public_dispute(admin, manager):
    from servidor.administracion.fuentes import source_tracking, submit_source
    from servidor.administracion.models import PublicSource
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot

    excerpts = ("Secretaría, primer semestre de 2031.", "Lunes a viernes, 9 a 15 h.")
    key, task, author, path = receive(admin, CASES[0][1], CASES[0][3], " ".join(excerpts))
    review = dict(response_sequence=task.response_sequence, excerpts=excerpts, consumers=[])
    reason = "El anexo no identifica el edificio."
    first = reserve(key, task, "Sol")
    objection = ayuda.verify(key, "H04", accepted=False, dispute=True, reason=reason, **review, **first)
    check.assertEqual(objection.data["stage"], "debate")
    page = author.get(path).content.decode()
    check.assertIn("Discrepancia en deliberación", page)
    check.assertNotIn(reason, page)
    check.assertNotIn("COMPLETAR MI APORTE", page)
    second = reserve(key, task, "Luz")
    nodes = snapshot(key).nodes
    proposed = {q: nodes[q]["event_id"] for q in ("P23", "P31")}
    final = ayuda.verify(key, "H04", accepted=True, reason="El horario general abarca todas las sedes.",
                         **dict(review, consumers=list(proposed), targets=proposed), **second)
    check.assertEqual(final.data["stage"], "intervention")
    check.assertEqual(final.data["proposed_uses"], proposed)
    check.assertEqual(final.data["uses"], {})
    page = author.get(path).content.decode()
    check.assertIn("Se necesita intervención humana", page)
    check.assertIn(reason, page)
    check.assertIn(final.reason, page)
    for hidden in (task.target_version, "operador-", first["reservation_id"], "COMPLETAR MI APORTE"):
        check.assertNotIn(hidden, page)
    message = "Se autoriza el uso del horario en P23 y P31."
    private = "Nota interna del archivo de horarios."
    preview = editorial_preview(manager, path, status="notice", message=message)
    for _ in range(2):
        check.assertEqual(submit(manager, "/gestion" + path, dict(preview, private_reason=private)).url, path)
    check.assertEqual(timeline(key).last(), final)
    tracking = source_tracking(PublicSource.objects.get(pk=final.data["source_id"]))
    check.assertEqual((tracking["revision"], tracking["validations"], tracking["uses"]), (1, [], []))
    for lang, label in (("es", "Se necesita intervención humana"), ("en", "Human intervention is needed")):
        page = author.get(path, HTTP_ACCEPT_LANGUAGE=lang).content.decode()
        check.assertIn(f"<h2>{label}</h2>", page)
        check.assertIn(message, page)
        check.assertNotIn(private, page)
    check_disputed_uses(key, "H04", manager, private, preview["ticket"])
    # Una copia de la misma evidencia no permite eludir una objeción decisiva.
    event = ayuda.requests(key)["H04"]["request"].event_id
    other = submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                          citation="https://campus.example.org/duplicado.pdf", passage=" ".join(excerpts))
    extra = ayuda.respond(key, "H04", source_id=other.pk, answers=CASES[0][3])
    with check.assertRaises(ValueError):
        ayuda.verify(key, "H04", actor_id="Iris", response_sequence=extra.sequence, accepted=True,
                     consumers=["P23"], reason="Es el mismo anexo.")
    check.assertFalse(ayuda.availability(key)["P23"]["ready"])
    no_closure(key)


def private_proof_dispute(admin, manager):
    """La prueba cambia la versión que hay que revisar y mantiene la discrepancia."""
    from django.contrib.auth import get_user_model
    from pruebas.validacion_privada_case import ATTACHMENT, CORRECTED, EXCERPTS, PROOF, REFERENCE, project_with_quote
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import timeline

    project, call, _, _ = project_with_quote(admin)
    key = project.pk
    author = get_user_model().objects.create_superuser(username="archivo", password=None)
    scope = dict(expected=call.sequence, request_uid=str(call.pk))
    row = ayuda.respond_private(key, "H997", **scope, user=author, token=str(uuid4()), response=CORRECTED)
    task, = reviews.pending_tasks(key)
    review = dict(response_sequence=row.sequence, excerpts=EXCERPTS, consumers=[])
    first = ayuda.verify(key, "H997", **review, **reserve(key, task, "Luz"), accepted=False,
                         dispute=True, reason="Falta confirmar la sede del anexo.")
    second = ayuda.verify(key, "H997", **review, **reserve(key, task, "Sol"), accepted=True,
                          reason="El anexo menciona la sala A.")
    check.assertEqual(second.data["stage"], "intervention")
    check.assertEqual(second.data["previous_opinions"], [first.sequence])
    check.assertNotEqual(first.data["operator_id"], second.data["operator_id"])
    check.assertEqual(reviews.pending_tasks(key), [])
    # Hay otra respuesta pendiente cuando se solicita el contraste del anexo.
    other = ayuda.respond_private(key, "H997", **scope, user=author, token=str(uuid4()),
                                  response="Otra tarifa pendiente de comprobación.")
    ordinary, = reviews.pending_tasks(key)
    check.assertEqual(ordinary.response_sequence, other.sequence)
    version = dict(scope, response_sequence=row.sequence, evidence_sequence=task.evidence_sequence)
    intervention = ayuda.manage(key, "H997", **version, user=admin, revision=other.sequence, action="intervene",
                                reason="Pedir la referencia.", missing_evidence=PROOF, evidence_owner="Archivo de tarifas")
    fields = dict(version, user=author, revision=intervention.sequence, response_uid=str(row.pk),
                  intervention_uid=str(intervention.pk), reference=REFERENCE, evidence=ATTACHMENT)
    offers = []

    def pool(current):
        offers.append(current)
        person = candidate(current, "Zoe", operator_id="operador-Zoe")
        return [person], frozenset({permission(current, person)})

    # Se confirma la escritura, pero se pierde el acuse. Solo queda el envío original.
    ayuda.provide_evidence(key, "H997", **fields, review_pool=pool)
    connection.close()
    movements = timeline(key).filter(sequence__gt=intervention.sequence)
    received, selection = movements
    check.assertEqual((received.kind, selection.kind), ("help.evidence", "validation.selection"))
    check.assertEqual(received.data["target_version"], task.target_version)
    check.assertEqual(reviews.pending_tasks(key, until=intervention.sequence), [ordinary])
    pending, waiting = reviews.pending_tasks(key)
    check.assertEqual(waiting, ordinary)
    check.assertEqual((pending.response_sequence, pending.evidence_sequence), (row.sequence, received.sequence))
    check.assertNotEqual(pending.target_version, task.target_version)
    check.assertEqual((selection.data["task_id"], selection.data["target_version"], selection.data["agent_id"]),
                      (pending.task_id, pending.target_version, "Zoe"))
    before = list(movements.values())
    check.assertEqual(ayuda.provide_evidence(key, "H997", **fields, review_pool=pool), received)
    for change in (dict(reference="Archivo privado · anexo C"), dict(evidence="El turno excluye la sala A.")):
        with check.assertRaises(ayuda.CardChanged):
            ayuda.provide_evidence(key, "H997", **dict(fields, **change), review_pool=pool)
    # Un reenvío desde la ficha, sin ofertas del anfitrión, tampoco retira la reserva.
    check.assertEqual(ayuda.provide_evidence(key, "H997", **fields), received)
    check.assertEqual(offers, [pending])
    check.assertEqual(list(movements.values()), before)
    check.assertEqual(timeline(key).filter(kind="help.evidence").count(), 1)
    case = ayuda.requests(key)["H997"]
    check.assertEqual(case["followups"][row.sequence], intervention)
    check.assertEqual(case["opinions"][row.sequence], [first, second])
    with check.assertRaisesRegex(ValueError, "insumo validado"):
        ayuda.extend_private(key, "H997", **scope, user=admin, response_uid=str(row.pk),
                             consumers=["P23", "P31"], reason="Prueba recibida.")
    check_disputed_uses(key, "H997", manager, "H997", PROOF, REFERENCE, ATTACHMENT,
                        intervention.data["evidence_owner"], intervention.reason, first.reason, second.reason)


def disputed_revision(admin, manager):
    """Una aclaración puede informar el contraste, pero la objeción sigue abierta."""
    from servidor.administracion.fuentes import submit_source
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import timeline

    excerpts = ("Secretaría, primer semestre de 2031.", "Lunes a viernes, 9 a 15 h.")
    passage = " ".join(excerpts)
    key, task, author, path = receive(admin, CASES[0][1], CASES[0][3], passage, impact="Afecta a dos sedes.")
    rows = timeline(key)
    review = dict(response_sequence=task.response_sequence, excerpts=excerpts, consumers=[])
    objection = ayuda.verify(key, "H04", accepted=False, dispute=True, reason="La sede no consta en el anexo.",
                             **review, **reserve(key, task, "Sol"))
    check.assertEqual(objection.data["stage"], "peer")
    for locale, state, notice in (
        ("es", "Falta una segunda revisión independiente", "Hay una objeción pendiente."),
        ("en", "A second independent review is needed", "An objection remains unresolved."),
    ):
        public = author.get(path, HTTP_ACCEPT_LANGUAGE=locale).content.decode()
        check.assertIn(f"<h2>{state}</h2>", public)
        check.assertIn(notice, public)
        check.assertNotIn(objection.reason, public)
        check.assertNotIn("operador-Sol", public)
        check.assertNotIn('id="editorial"', manager.get(path, HTTP_ACCEPT_LANGUAGE=locale).content.decode())
    # Incluso antes del segundo dictamen, la objeción impide validar otra copia para la misma solicitud.
    copy = submit_source(project_id=key, event_id=objection.event_id, contribution_id=uuid4(),
                         citation="https://campus.example.org/copia.pdf", passage=passage)
    duplicate = ayuda.respond(key, "H04", source_id=copy.pk, answers=CASES[0][3])
    copied = ayuda.requests(key)["H04"]["validations"][duplicate.sequence]
    decision = dict(accepted=True, consumers=["P23"], reason="Anexo general.", excerpts=excerpts,
                    response_sequence=duplicate.sequence)
    ayuda.verify(key, "H04", **decision, **reserve(key, copied, "Eva"))
    with check.assertRaisesRegex(ValueError, "discrepancia"):
        ayuda.verify(key, "H04", **decision, **reserve(key, copied, "Tina"))
    check.assertFalse(ayuda.availability(key)["P23"]["ready"])

    second = ayuda.verify(key, "H04", accepted=True, reason="El horario general abarca todas las sedes.",
                          **review, **reserve(key, task, "Luz"))
    check.assertEqual(second.data["stage"], "debate")
    query = dict(accepted=False, pending_fields=["validity"], response_sequence=task.response_sequence,
                 reason="¿A qué semestre se aplica?", consumers=[])
    prompt = ayuda.verify(key, "H04", **query, **reserve(key, task, "Nara"))
    html = author.get(path).content.decode()
    check.assertIn("COMPLETAR MI APORTE", html)
    check.assertNotIn(objection.reason, html)
    data = dict(review=str(prompt.pk), answer_validity=CASES[0][3]["validity"])
    for _ in range(2):
        check.assertEqual(submit(author, path + "completar/", data).url, path)
    changed = ayuda.requests(key)["H04"]["validations"][task.response_sequence]
    check.assertNotEqual(changed.target_version, task.target_version)
    for lang, state, pending, same in (
        ("es", "Discrepancia en deliberación", "Aclaración pendiente de revisión",
         "Los valores coinciden con el aporte original."),
        ("en", "Disagreement under discussion", "Clarification awaiting review",
         "The values match the original contribution."),
    ):
        html = author.get(path, HTTP_ACCEPT_LANGUAGE=lang).content.decode()
        check.assertIn(state, html)
        update, = elements(parse_html(html), "div", **{"class": "source-update"})
        for marker in (pending, same, f"#{changed.evidence_sequence}"):
            check.assertIn(marker, update)
        check.assertNotIn(objection.reason, html)
    rejected = reviews.assign(key, changed, candidates=[
        candidate(changed, "Sol", operator_id="alterno"), candidate(changed, "Otra", operator_id="operador-Luz")])
    check.assertIsNone(rejected.data["agent_id"])
    fresh = reserve(key, changed, "Isa")
    current = dict(clarification_sequence=changed.evidence_sequence, **fresh)
    final = ayuda.verify(key, "H04", accepted=True, reason="El semestre coincide.", **review, **current)
    check.assertEqual(final.data["previous_opinions"], [objection.sequence, second.sequence])
    check.assertEqual(final.data["stage"], "intervention")
    with check.assertRaises((PermissionDenied, ValueError)):
        ayuda.verify(key, "H04", **query, **current)
    check.assertEqual(rows.last(), final)
    check.assertEqual(rows.filter(kind="help.clarification").count(), 1)
    check.assertEqual(reviews.pending_tasks(key), [copied])
    check.assertIn(task, reviews.pending_tasks(key, until=second.sequence))
    check.assertIn(changed, reviews.pending_tasks(key, until=changed.evidence_sequence))
    html = author.get(path).content.decode()
    check.assertIn("Se necesita intervención humana", html)
    check.assertIn(objection.reason, html)
    check.assertNotIn("COMPLETAR MI APORTE", html)
    # Una excepción puede informar. Nunca sustituye el dictamen ni concede usos.
    url = "/gestion" + path
    before = list(rows.values())
    message = "Seguimos contrastando la sede del anexo."
    private = "Incidencia interna del campus XYZ"
    check.assertEqual(submit(manager, url, dict(action="preview", revision=0, status="more_information",
                                                message=message)).status_code, 409)
    preview = editorial_preview(manager, path, status="notice", message=message)
    confirm = dict(preview, private_reason=private)
    check.assertEqual(submit(author, url, confirm).status_code, 403)
    for _ in range(2):
        check.assertEqual(submit(manager, url, confirm).url, path)
    for locale, state, label in (("es", "Se necesita intervención humana", "Objeción"),
                                 ("en", "Human intervention is needed", "Objection")):
        for browser in (author, client(), manager):
            public = browser.get(path, HTTP_ACCEPT_LANGUAGE=locale).content.decode()
            check.assertIn(f"<h2>{state}</h2>", public)
            history, = elements(parse_html(public), "ol")
            check.assertIn(label, str(history))
            check.assertEqual(str(history).count(message), 1)
            check.assertIn(message, str(list(elements(history, "li"))[-1]))
            for hidden in (private, confirm["ticket"], "turno-Sol", "operador-Isa", "requester_operator",
                           'id="clarification"', "admin-1", "reservation_id", "target_version"):
                check.assertNotIn(hidden, public)
    check.assertEqual(list(rows.values()), before)
    check.assertIsNone(ayuda.requests(key)["H04"]["accepted"])
    check.assertFalse(ayuda.availability(key)["P23"]["ready"])
    no_closure(key)


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    manager, admin = administrator()
    versioned_receipt(admin)
    high_impact(admin, manager)
    corrected_document(admin, manager)
    unreviewed_document(admin)
    private_dependency(admin, manager)
    excerpt_discrepancy(admin)
    measurement(admin)
    private_measurement(admin)
    computation(admin)
    dispute(admin, manager)
    public_dispute(admin, manager)
    private_proof_dispute(admin, manager)
    disputed_revision(admin, manager)
