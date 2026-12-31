"""Vista 25. Solicitudes H997 ficticias, permisos por versión y cortes aislados."""

from copy import deepcopy
from dataclasses import replace
from html import unescape
from pathlib import Path
import sys
from unittest.mock import patch
from urllib.parse import unquote_plus
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.test.html import parse_html

from pruebas.asignacion_aportes_case import candidate, permission, simultaneous
from pruebas.ficha_ayuda import DISCOUNT, actions, card, conflict, translate_management
from pruebas.graph_case import shared
from pruebas.idioma_case import elements
from pruebas.portal_case import activation_tab, administrator, check, client, grant_control, setup, submit
from pruebas.revision_aportes_case import no_closure, reserve
from pruebas.salas import QUOTE_EFFECTS
from pruebas.structure_case import split_example


ORIGINAL = "Tarifa preliminar privada · 12 EUR por turno."
EXCERPTS = ("Cotización Norte, sala A con limpieza, vigente en 2030.", "15 EUR por hora")
CORRECTED = " ".join(EXCERPTS)
PROOF = "un anexo que confirme si la tarifa incluye la sala A"
REFERENCE = "Archivo privado · anexo B, apartado 4"
ATTACHMENT = "El turno incluye la sala A <Norte> y la limpieza."
RECEIPT = {"es": "Prueba recibida · Pendiente de revisión", "en": "Proof received · Awaiting review"}


def project_with_quote(admin, *, high=False):
    from servidor.administracion.proyectos import activate
    from servidor.investigacion import ayuda

    project = activate(user=admin, question="¿Cuánto cuesta reservar la sala A?")
    event = next(c["event_id"] for c in split_example(project).data["children"] if c["question_id"] == "P17")
    shared(project)
    call = ayuda.request_help(project.pk, event, actor_id="Vega", request_id="H997", category="datos",
                              form_id="quote-v1", attempts="Consultar el tarifario privado.",
                              need="Confirmar la tarifa de la sala A.", action="Contrastar la cotización.",
                              responsible="Coordinación del campus", branch_effects=QUOTE_EFFECTS,
                              high_impact_reason="Determina el coste anual." if high else None)
    panel = f"/gestion/p/{project.pk}/"
    return project, call, panel, panel + "ayuda/H997/"


def _post(browser, endpoint, data):
    result = submit(browser, endpoint, data)
    check.assertEqual(result.status_code, 302)
    check.assertEqual(result.url, endpoint.split("ayuda/")[0] + "#ayuda-H997")


def _uses(browser, panel, count, label):
    for lang in ("es", "en"):
        view = card(browser, panel, lang=lang)
        entry, = elements(view, "div", **{"class": "case-entry"})
        expected = f"{count} de 2 usos autorizados" if lang == "es" else f"{count} of 2 uses authorized"
        check.assertIn(expected, str(entry))
        check.assertEqual(len(list(elements(entry, "input", name="consumers"))), 2 - count)
        buttons = list(elements(entry, "button", value="extend"))
        if label:
            english = "Extend permissions" if count else "Authorize uses"
            check.assertEqual(buttons[0].children, [label if lang == "es" else english])
        else:
            check.assertFalse(buttons)
        annual, offers = elements(view, "div", **{"class": "branch-effect"})
        effect = QUOTE_EFFECTS["P23"] if lang == "es" else "We can now calculate the annual cost of the room."
        check.assertEqual(effect in str(annual), bool(count))
        if not count:
            check.assertIn("Estimar el coste anual" if lang == "es" else "Estimate the annual cost", str(annual))
        check.assertIn(DISCOUNT if lang == "es" else "we still need to confirm the discount", str(offers))
        check.assertIn("?pregunta=P30#ficha", str(offers))


def _without_private_data(page, markers):
    """Incluir texto escapado, campos ocultos y destinos de enlaces en la comprobación."""
    html = unescape(page.content.decode())
    decoded = unquote_plus(html)
    for marker in markers:
        check.assertNotIn(marker, html)
        check.assertNotIn(marker, decoded)


def _reviewer_markup(view):
    """Buscar nombres también en atributos y campos ocultos sin confundirlos con el valor aleatorio de CSRF."""
    copy = deepcopy(view)
    for field in elements(copy, "input", type="hidden", name="csrfmiddlewaretoken"):
        field.attributes = [(key, value) for key, value in field.attributes if key != "value"]
    return str(copy)


def _public_isolation(key, call, markers):
    from servidor.administracion.models import PublicSource
    from servidor.investigacion.acciones import timeline

    visitor = client()
    path = f"/p/{key}/"
    private_data = ("H997", str(call.pk), "Coordinación del campus", *markers)
    check.assertFalse(PublicSource.objects.filter(event_id=call.event_id).exists())
    for lang in ("es", "en"):
        for mode in ("lista", "mapa", "arbol", "red"):
            page = visitor.get(path, dict(vista=mode, pregunta="P17", historial="todo"), HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((page.status_code, page["Content-Language"]), (200, lang))
            _without_private_data(page, private_data)
        denied = visitor.get(path + f"ayuda/H997/{call.event_id}/", HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(denied.status_code, 404)
        _without_private_data(denied, private_data)
    private = timeline(key).filter(Q(kind__startswith="help.") | Q(kind__startswith="validation.")
                                   | Q(kind="admin.review_usage"))
    for seq in private.values_list("sequence", flat=True):
        denied = visitor.get(path, {"corte": seq})
        check.assertEqual(denied.status_code, 404)
        _without_private_data(denied, private_data)
    no_closure(key)


def public_forecast(admin, other):
    """El permiso privado de P17 no puede anunciarse en una convocatoria pública de P30."""
    from servidor.investigacion import ayuda
    from servidor.investigacion.grafo import snapshot

    project, private, panel, _ = project_with_quote(admin)
    key = project.pk
    request = dict(expected=private.sequence, request_uid=str(private.pk))
    answer = ayuda.respond_private(key, "H997", user=admin, **request, token=str(uuid4()), response=CORRECTED)
    scope = dict(user=other, response_uid=str(answer.pk), response_sequence=answer.sequence, **request)
    ayuda.verify(key, "H997", **scope, accepted=True, reason="Tarifa vigente.", consumers=[], excerpts=EXCERPTS)
    discount = snapshot(key).nodes["P30"]["event_id"]
    public = dict(actor_id="Sol", category="datos", public=True, attempts="Catálogo", responsible="Campus",
                  action="Consultar descuentos", forecast_summary="Falta la cotización de P17.")
    call = ayuda.request_help(key, discount, request_id="H04", need="Descuento anual", **public)
    visitor = client()
    path = f"/p/{key}/"

    def impacts():
        for lang in ("es", "en"):
            for url in (path, path + f"ayuda/H04/{discount}/"):
                page = visitor.get(url, HTTP_ACCEPT_LANGUAGE=lang)
                check.assertEqual(page.status_code, 200)
                impact, = elements(parse_html(page.content.decode()), "div", **{"class": "request-impact"})
                forecast, = elements(impact, "span", **{"class": "forecast"})
                check.assertIn("P17", str(forecast))
                check.assertNotIn("H997", page.content.decode())
                yield str(impact)

    before = list(impacts())
    grant = ayuda.extend_private(key, "H997", **scope, consumers=["P31"], reason="Solo para comparar.")
    check.assertEqual(ayuda.availability(key)["P31"]["missing"], ["P30"])
    check.assertFalse(ayuda.availability(key)["P23"]["ready"])
    for cut in (call.sequence, grant.sequence):
        graph = snapshot(key, until=cut)
        check.assertEqual(graph.cut, cut)
        # En el mismo corte, la concesión solo cambia los insumos de trabajo de P31.
        internal = ayuda.availability(key, graph=graph)
        missing = ["P17", "P30"] if cut == call.sequence else ["P30"]
        check.assertCountEqual(internal["P31"]["missing"], missing)
        view, calls = ayuda.tree_availability(graph, {"P30": ["P31"]})
        check.assertCountEqual(view["P31"]["missing"], ["P17", "P30"])
        check.assertEqual(calls[0].impact, [("P31", ["P17"])])
        check.assertEqual(calls[0].forecast_summary, public["forecast_summary"])
    check.assertEqual(list(impacts()), before)
    later = ayuda.request_help(key, discount, request_id="H05", need="Descuento de grupo", **public)
    check.assertEqual(later.data["forecast_scope"], call.data["forecast_scope"])
    check.assertEqual(visitor.get(panel).status_code, 403)
    no_closure(key)


def revoked_access(key, task, assigned, browser, panel, user):
    """Una oferta alternativa no desplaza la reserva mientras se conserve el permiso."""
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import timeline

    other = candidate(task, "Nora", operator_id="operador-Nora")
    rights = frozenset({permission(task, other)})
    first = reviews.assign(key, task, candidates=[other], permissions=rights | assigned["permissions"])
    check.assertEqual(str(first.pk), assigned["reservation_id"])
    second = reviews.assign(key, task, candidates=[other], permissions=rights)
    check.assertEqual(second.data["agent_id"], "Nora")
    check.assertEqual(reviews.assign(key, task, candidates=[other], permissions=rights), second)
    with check.assertRaises(PermissionDenied):
        reviews.read_evidence(key, task, **assigned)
    with check.assertRaises(PermissionDenied):
        ayuda.verify(key, "H997", **assigned, response_sequence=task.response_sequence, accepted=True,
                     clarification_sequence=task.evidence_sequence, consumers=[], excerpts=EXCERPTS, reason="Caducó")
    prior, = ayuda.private_cases(key, user=user, until=first.sequence)
    check.assertEqual(prior["pending"][0]["agent"], "Luz")
    check.assertIn("En revisión por Nora", str(card(browser, panel)))
    empty = reviews.assign(key, task, candidates=[other], permissions=frozenset())
    check.assertIsNone(empty.data["agent_id"])
    check.assertEqual(timeline(key).last(), empty)
    for lang, label in (("es", "Sin revisor autorizado"), ("en", "No authorized reviewer")):
        html = browser.get(panel, HTTP_ACCEPT_LANGUAGE=lang).content.decode()
        check.assertIn(label, html)
        markup = _reviewer_markup(parse_html(html))
        for name in ("Nora", "Luz"):
            check.assertNotIn(name, markup)
        for marker in ("no_access", task.target_version, str(first.pk), str(second.pk)):
            check.assertNotIn(marker, html)
    check.assertFalse(ayuda.requests(key)["H997"]["accepted"])
    # La falta temporal de permiso no es un conflicto permanente.
    restored = reviews.assign(key, task, candidates=[other], permissions=rights)
    check.assertNotEqual(restored.pk, second.pk)
    check.assertEqual(restored.data["agent_id"], "Nora")
    unavailable = replace(other, session=replace(other.session, tokens=0))
    withdrawn = reviews.assign(key, task, candidates=[unavailable], permissions=rights)
    check.assertIsNone(withdrawn.data["agent_id"])


def offer_correction(key, admin, params, previous):
    """Las ofertas se piden una vez, con la versión nueva y sin el texto del expediente."""
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import timeline

    fields = dict(user=admin, expected=int(params["sequence"]), request_uid=params["request_uid"],
                  revision=int(params["revision"]), response_sequence=previous.response_sequence,
                  response_uid=params["response_uid"], evidence_sequence=previous.evidence_sequence,
                  review_uid=params["review_uid"], response=params["response"])
    rows = timeline(key)
    offers = []

    def pool(task):
        offers.append(task)
        check.assertNotEqual(task.target_version, previous.target_version)
        check.assertNotIn(CORRECTED, repr(task))
        old, new = candidate(task, "Ariel"), candidate(task, "Zoe")
        return (old, new), frozenset({permission(previous, old), permission(task, new)})

    def timeout(task):
        raise TimeoutError

    with transaction.atomic():
        correction = ayuda.clarify_private(key, "H997", **fields, review_pool=pool)
        task, = offers
        check.assertEqual(reviews.pending_tasks(key), [task])
        check.assertEqual(task.evidence_sequence, correction.sequence)
        selected = rows.last()
        check.assertEqual(selected.data["agent_id"], "Zoe")
        check.assertEqual(selected.data["denied"], [dict(agent_id="Ariel", reasons=["no_access"])])
        check.assertEqual(ayuda.clarify_private(key, "H997", **fields, review_pool=pool), correction)
        check.assertEqual(offers, [task])
        check.assertEqual(rows.last(), selected)
        transaction.set_rollback(True)
    with transaction.atomic():
        with (patch.object(reviews, "assign", side_effect=RuntimeError("Fallo de escritura")),
              check.assertRaises(RuntimeError)):
            ayuda.clarify_private(key, "H997", **fields, review_pool=pool)
        check.assertFalse(rows.filter(kind="help.clarification").exists())
        saved = ayuda.clarify_private(key, "H997", **fields, review_pool=timeout)
        pending, = reviews.pending_tasks(key)
        check.assertEqual(pending.evidence_sequence, saved.sequence)
        check.assertIsNone(rows.last().data["agent_id"])
        check.assertEqual(rows.last().data["denied"], [])
        transaction.set_rollback(True)


def check_assignment(key, old, current, author, response, verifier, panel, *, proof=False):
    """Una oferta no acredita independencia ni permiso para leer otra versión."""
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import timeline

    empty = reviews.assign(key, current, candidates=[])
    check.assertIsNone(empty.data["agent_id"])
    check.assertEqual(empty.data["denied"], [])
    check.assertEqual(reviews.assign(key, current, candidates=[]), empty)
    check.assertEqual(reviews.pending_tasks(key), [current])
    check.assertFalse(ayuda.availability(key)["P23"]["ready"])
    for lang, label in (("es", "Pendiente de asignación"), ("en", "Awaiting assignment")):
        view = card(verifier, panel, lang=lang)
        check.assertIn(label, str(view))
        check.assertFalse({"accept", "extend"} & actions(view).keys())

    # La cuenta autora y los revisores en conflicto tienen permiso para
    # la versión nueva. Ariel y Zoe solo tienen acceso a la anterior.
    people = {name: candidate(current, name, operator_id="operador-" + name) for name in (author, "Ariel", "Zoe")}
    if proof:
        people["Luz"] = candidate(current, "Luz", operator_id="operador-Luz")
        people["OtraCuenta"] = candidate(current, "OtraCuenta", operator_id="operador-Luz")
    offers = list(people.values())
    reviewer = people["Zoe"]
    grant = permission(current, reviewer)
    previous = frozenset(permission(old if name in ("Ariel", "Zoe") else current, person)
                         for name, person in people.items())
    limited = previous | {replace(grant, session_id="otro-turno"), replace(grant, environment="otro-entorno")}
    waiting = reviews.assign(key, current, candidates=offers, permissions=limited)
    check.assertIsNone(waiting.data["agent_id"])
    check.assertEqual(waiting.data["expires_at"], 0)
    reasons = {item["agent_id"]: item["reasons"] for item in waiting.data["denied"]}
    check.assertEqual(reasons[author].count("self_check"), 1)
    check.assertEqual(reasons["Ariel"], ["no_access"])
    check.assertEqual(reasons["Zoe"], ["no_access"])
    if proof:
        check.assertIn("already_reviewed", reasons["Luz"])
        check.assertEqual(reasons["OtraCuenta"], ["reviewer_operator_shared"])
    check.assertEqual(reviews.pending_tasks(key), [current])
    for lang, label in (("es", "Sin revisor autorizado"), ("en", "No authorized reviewer")):
        view = card(verifier, panel, lang=lang)
        check.assertIn(label, str(view))
        check.assertFalse({"accept", "extend"} & actions(view).keys())
        markup = _reviewer_markup(view)
        for name in ("Ariel", "Zoe", "OtraCuenta"):
            check.assertNotIn(name, markup)
        for hidden in ("self_check", "no_access", "operador-", current.target_version):
            check.assertNotIn(hidden, str(view))
        if proof:
            status, = elements(view, "div", **{"data-status": "evidence"})
            check.assertIn("Revisión independiente solicitada" if lang == "es" else "Independent review requested",
                           str(status))
            check.assertIn("P23, P31", str(status))

    # Las ofertas no cambian. Solo se incorpora el permiso para esta versión.
    rights = limited | {grant}
    with check.assertRaises(PermissionDenied):
        reviews.read_evidence(key, current, reviewer=reviewer, permissions=rights, reservation_id=str(waiting.pk))
    chosen = reviews.assign(key, current, candidates=offers, permissions=rights)
    check.assertEqual(chosen.data["agent_id"], "Zoe")
    check.assertEqual(chosen.data["denied"], [item for item in waiting.data["denied"] if item["agent_id"] != "Zoe"])
    check.assertEqual(reviews.assign(key, current, candidates=reversed(offers), permissions=rights), chosen)
    lease = dict(reviewer=reviewer, permissions=rights, reservation_id=str(chosen.pk))
    decision = dict(response_sequence=current.response_sequence, consumers=[], accepted=True,
                    reason="Cotización cotejada", excerpts=EXCERPTS)
    if not proof:
        decision["clarification_sequence"] = current.evidence_sequence
    for invalid in (dict(lease, reviewer=people[author]), dict(lease, reviewer=people["Ariel"]),
                    dict(lease, permissions=limited), dict(lease, reservation_id=str(waiting.pk)),
                    dict(lease, reservation_id=str(empty.pk))):
        with check.assertRaises(PermissionDenied):
            reviews.read_evidence(key, current, **invalid)
        with check.assertRaises(PermissionDenied):
            ayuda.verify(key, "H997", **decision, **invalid)
    with check.assertRaises(ValueError):
        reviews.read_evidence(key, old, **lease)
    check.assertEqual(timeline(key).last(), chosen)
    expected = dict(response=response)
    if proof:
        expected.update(reference=REFERENCE, evidence=ATTACHMENT)
    check.assertEqual(reviews.read_evidence(key, current, **lease), expected)
    if proof:
        with check.assertRaises(PermissionDenied):
            ayuda.verify(key, "H997", **decision, **lease)
        with check.assertRaises(PermissionDenied):
            reviews.read_evidence(key, current, now=chosen.data["expires_at"], **lease)
        for lang, label in (("es", "En revisión por Zoe"), ("en", "Under review by Zoe")):
            view = card(verifier, panel, lang=lang)
            check.assertNotIn("extend", actions(view))
            status, = elements(view, "div", **{"data-status": "evidence"})
            check.assertIn(label, str(status))
            check.assertIn("P23, P31", str(status))
    else:
        accepted = ayuda.verify(key, "H997", **decision, **lease)
        check.assertEqual(accepted.data["target_version"], current.target_version)
        check.assertEqual(accepted.data["uses"], {})
        check.assertEqual(reviews.pending_tasks(key), [])
        check.assertIn("extend", actions(card(verifier, panel)))
    check.assertFalse(ayuda.availability(key)["P23"]["ready"])


def exercise(*, save=lambda *args: None):
    from django.contrib.auth import get_user_model
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import append, editing, timeline
    from pruebas.panel_case import pause

    owner, admin = administrator()
    other = get_user_model().objects.create_superuser(username="verificacion", password=None)
    staff = get_user_model().objects.create_user(username="personal", is_staff=True)
    verifier, ordinary, guest = client(), client(), client()
    verifier.force_login(other)
    ordinary.force_login(staff)
    public_forecast(admin, other)
    project, call, panel, endpoint = project_with_quote(admin)
    key = project.pk
    second, high, other_panel, other_endpoint = project_with_quote(admin, high=True)
    grant_control(other, key, "ayuda")
    grant_control(other, second.pk, "ayuda")
    rows = timeline(key)
    payload = dict(actions(card(owner, panel))["answer"], action="answer", response=ORIGINAL)
    _post(owner, endpoint, payload)
    row = rows.get(kind="help.response")
    task, = reviews.pending_tasks(key)
    check.assertEqual(task.response_sequence, row.sequence)
    check.assertNotIn("request_clarification", actions(card(owner, panel)))
    view = card(verifier, panel)
    check.assertIn("Pendiente de asignación", str(view))
    check.assertIn("Awaiting assignment", str(card(verifier, panel, lang="en")))
    save("pendiente", verifier, panel)
    denied = reviews.assign(key, task, candidates=[candidate(task, "CandidatoOculto")])
    check.assertEqual(denied.data["denied"][0]["reasons"], ["no_access"])
    view = card(verifier, panel)
    check.assertIn("Sin revisor autorizado", str(view))
    check.assertNotIn("CandidatoOculto", str(view))
    save("sin-acceso", verifier, panel)
    ask = dict(actions(view)["request_clarification"], action="request_clarification", criterion="2",
               reason="Precisar la unidad del precio reservado.")
    radios = list(elements(view, "input", name="criterion"))
    check.assertEqual([dict(r.attributes)["value"] for r in radios], ["1", "2"])
    check.assertTrue(all("required" in dict(r.attributes) for r in radios))
    check.assertEqual(submit(owner, endpoint, ask).status_code, 403)
    check.assertEqual(submit(verifier, endpoint + "?pregunta=P1", ask).status_code, 403)
    # Un formulario abierto no mantiene el permiso al retirarlo del proyecto.
    with transaction.atomic():
        other.groups.remove(other.groups.get(name=f"lahorda:{key}:ayuda"))
        check.assertEqual(verifier.get(panel).status_code, 403)
        check.assertEqual(submit(verifier, endpoint, ask).status_code, 403)
        check.assertEqual(verifier.get(other_panel).status_code, 200)
        check.assertEqual(rows.last(), denied)
        transaction.set_rollback(True)
    check.assertEqual(submit(verifier, other_endpoint, ask).status_code, 400)
    for change in (dict(criterion="0"), dict(criterion="3"), dict(criterion=["2", "1"]),
                   dict(reason=" "), dict(response_uid=str(uuid4())), dict(consumers=["P23"])):
        check.assertEqual(submit(verifier, endpoint, dict(ask, **change)).status_code, 400)
    check.assertEqual(rows.last(), denied)
    with transaction.atomic():
        _post(verifier, endpoint, dict(actions(view)["detail"], action="detail", reason="Hace falta la fecha."))
        changed = conflict(verifier, endpoint, ask, "Detalle solicitado")
        chosen, = elements(changed, "input", name="criterion", checked=None)
        check.assertEqual(dict(chosen.attributes)["value"], "2")
        transaction.set_rollback(True)
    for _ in range(2):
        _post(verifier, endpoint, ask)
    review = rows.get(kind="help.review")
    check.assertEqual(review.data["pending_criterion"], ayuda.form_for(call.data).criteria[1])
    check.assertEqual(review.data["target_version"], task.target_version)
    check.assertEqual(reviews.pending_tasks(key), [])
    check.assertNotIn("clarify", actions(card(verifier, panel)))
    check.assertIn("Aclarar la respuesta privada", owner.get("/").content.decode())
    author_view = card(owner, panel)
    check.assertIn("Aclaración privada solicitada", str(author_view))
    check.assertIn("0 de 2 usos autorizados", str(author_view))
    check.assertNotIn("Respuesta rechazada", str(author_view))
    check.assertIn("Private clarification requested", str(card(owner, panel, lang="en")))
    save("aclaracion-privada", owner, panel)
    correction = dict(actions(author_view)["clarify"], action="clarify", response=CORRECTED)
    check.assertEqual(owner.post(endpoint, correction).status_code, 403)
    for browser in (guest, ordinary, verifier):
        browser.get("/entrar/")
        check.assertEqual(submit(browser, endpoint, correction).status_code, 403)
    for change in (dict(response=" "), dict(review_uid=str(uuid4())), dict(response_uid=str(uuid4())),
                   dict(response_sequence=call.sequence), dict(evidence_sequence=call.sequence),
                   dict(request_uid=str(high.pk)), dict(consumers="P23"), dict(response=["Uno", "Dos"])):
        check.assertEqual(submit(owner, endpoint, dict(correction, **change)).status_code, 400)
    check.assertEqual(submit(owner, other_endpoint, correction).status_code, 400)
    check.assertEqual(rows.last(), review)
    pause(project, admin, "pause")
    check.assertEqual(actions(card(owner, panel)), {})
    check.assertEqual(submit(owner, endpoint, correction).status_code, 403)
    pause(project, admin, "resume")
    change = dict(actions(card(verifier, panel))["delegate"], action="delegate", responsible="Sede Central",
                  reason="Coordinar la consulta.")
    _post(verifier, endpoint, change)
    updated = conflict(owner, endpoint, correction, "Delegada")
    correction.update(actions(updated)["clarify"])
    check.assertNotIn(CORRECTED, owner.get(panel).content.decode())
    offer_correction(key, admin, correction, task)
    with editing(key) as locked:
        # Probar el enlace mientras todavía hay una petición que podría contestarse.
        data = dict(response_id=str(row.pk), response_sequence=row.sequence, request_id="H997",
                    evidence_sequence=row.sequence, revision=int(correction["revision"]), review_id=str(review.pk),
                    criterion=review.data["pending_criterion"], response="Versión cruzada")
        for invalid in (dict(response_id=str(uuid4())), dict(criterion="Otro"), dict(review_id=str(uuid4())),
                        dict(revision=review.sequence), dict(evidence_sequence=review.sequence), dict(response=" ")):
            append(locked, row.event_id, kind="help.clarification", actor_id=row.actor_id,
                   reason="Simulación de cruce", data=dict(data, **invalid))
        append(locked, row.event_id, kind="help.clarification", actor_id=review.actor_id,
               reason="Otra cuenta", data=data)
        case = ayuda.requests(key)["H997"]
        check.assertFalse(case["clarifications"])
        check.assertEqual(case["revision"], data["revision"])
        transaction.set_rollback(True)

    def send(text):
        browser = client()
        browser.cookies.update(owner.cookies)
        return text, submit(browser, endpoint, dict(correction, response=text)).status_code

    # Dos pestañas de la misma cuenta. Solo una respuesta completa gana el turno.
    results = simultaneous(send, (CORRECTED, CORRECTED + " Anexo 2."))
    check.assertCountEqual([code for _, code in results], [302, 409])
    winner = next(text for text, code in results if code == 302)
    _post(owner, endpoint, dict(correction, response=winner))
    conflict(owner, endpoint, dict(correction, response="Otra corrección descartada."), kept=False)
    saved = rows.get(kind="help.clarification")
    check.assertEqual(saved.data["response"], winner)
    check.assertEqual(saved.data["criterion"], review.data["pending_criterion"])
    check.assertEqual(saved.data["review_id"], str(review.pk))
    check.assertEqual(rows.get(kind="help.response").data["response"], ORIGINAL)
    check.assertEqual(rows.get(kind="help.review").data, review.data)
    prior, = ayuda.private_cases(key, user=admin, until=review.sequence)
    check.assertEqual(prior["status"], "clarification")
    check.assertFalse(prior["entries"][0]["operations"])
    check.assertIsNone(prior["entries"][0]["correction"])
    current, = reviews.pending_tasks(key)
    check.assertEqual((current.task_id, current.evidence_sequence), (task.task_id, saved.sequence))
    check.assertNotEqual(task.target_version, current.target_version)
    check.assertEqual(reviews.pending_tasks(key, until=row.sequence), [task])
    check.assertEqual(reviews.pending_tasks(key, until=review.sequence), [])
    corrected = card(verifier, panel)
    for label in (winner, ORIGINAL, "Respuesta corregida", "Pendiente de asignación"):
        check.assertIn(label, str(corrected))
    for stale in ("Sin revisor autorizado", 'value="accept"', 'value="clarify"', 'value="extend"'):
        check.assertNotIn(stale, str(corrected))
    conflict(verifier, endpoint, dict(ask, reason="Petición obsoleta"), "Aclaración recibida", kept=False)
    save("corregida-privada", verifier, panel)
    check.assertFalse(ayuda.availability(key)["P23"]["ready"])
    with check.assertRaises(ValueError):
        reviews.assign(key, task, candidates=[])
    reviewer = candidate(current, "Luz", operator_id="operador-Luz")
    old = frozenset({permission(task, reviewer)})
    denied = reviews.assign(key, current, candidates=[reviewer], permissions=old)
    check.assertIsNone(denied.data["agent_id"])
    check.assertNotIn("Luz", _reviewer_markup(card(verifier, panel)))
    manual = dict(ask, action="accept", revision=saved.sequence, clarification_sequence=saved.sequence,
                  excerpt=list(EXCERPTS))
    check.assertEqual(submit(verifier, endpoint, manual).status_code, 403)
    with transaction.atomic():
        check_assignment(key, task, current, saved.actor_id, winner, verifier, panel)
        transaction.set_rollback(True)
    who = reserve(key, current, "Luz")
    with transaction.atomic():
        revoked_access(key, current, who, verifier, panel, other)
        transaction.set_rollback(True)
    save("asignada-privada", verifier, panel)
    check.assertIn("En revisión por Luz", str(card(verifier, panel)))
    with patch.object(ayuda, "time", return_value=rows.last().data["expires_at"]):
        expired = card(verifier, panel)
        check.assertIn("Pendiente de asignación", str(expired))
        check.assertNotIn("En revisión por Luz", str(expired))
        check.assertNotIn("accept", actions(expired))
    with check.assertRaises(PermissionDenied):
        reviews.authorize(key, current, row, call, reviewer=None, reservation_id=None,
                          permissions=frozenset(), now=rows.last().data["expires_at"])
    evidence = reviews.read_evidence(key, current, **who)
    check.assertEqual(evidence, {"response": winner})
    # La lectura dentro de la reserva no la invalida al recibir otra oferta
    # de la misma identidad. Tampoco transfiere la plaza a la otra sesión.
    alternate = replace(reviewer, session=replace(reviewer.session, session_id="otra-sesion"))
    rights = who["permissions"] | {permission(current, alternate)}
    for offers in ((reviewer, alternate), (alternate, reviewer)):
        kept = reviews.assign(key, current, candidates=offers, permissions=rights)
        check.assertEqual(str(kept.pk), who["reservation_id"])
        with check.assertRaises(PermissionDenied):
            reviews.read_evidence(key, current, reviewer=alternate, permissions=rights, reservation_id=str(kept.pk))
    with transaction.atomic():
        changed = reviews.assign(key, current, candidates=[alternate], permissions={permission(current, alternate)})
        check.assertIsNone(changed.data["agent_id"])
        check.assertIn("prior_exposure", changed.data["denied"][0]["reasons"])
        transaction.set_rollback(True)
    with check.assertRaises(ValueError):
        reviews.read_evidence(second.pk, current, **who)
    valid = dict(response_sequence=row.sequence, accepted=True, reason="Cotización cotejada.",
                 consumers=[], excerpts=EXCERPTS, clarification_sequence=saved.sequence)
    for invalid in (dict(permissions=old), dict(permissions=frozenset()),
                    dict(reviewer=replace(reviewer, environment="laboratorio"))):
        stale = dict(who, **invalid)
        with check.assertRaises(PermissionDenied):
            reviews.read_evidence(key, current, **stale)
        with check.assertRaises(PermissionDenied):
            ayuda.verify(key, "H997", **valid, **stale)
    for invalid in (dict(clarification_sequence=None), dict(clarification_sequence=row.sequence),
                    dict(excerpts=(EXCERPTS[0], "12 EUR por turno"))):
        with check.assertRaises(ValueError):
            ayuda.verify(key, "H997", **dict(valid, **invalid), **who)
    with check.assertRaises(PermissionDenied):
        ayuda.verify(key, "H997", **dict(valid, consumers=["P23"]), **who)
    with transaction.atomic():
        # Quien revisa con reserva puede pedir otra aclaración, sin prestar su acceso.
        question = ayuda.verify(key, "H997", **who, **dict(valid, accepted=False, pending_criterion=1,
                                reason="Identificar a la entidad emisora.", excerpts=None))
        check.assertEqual(reviews.pending_tasks(key), [])
        another = dict(actions(card(owner, panel))["clarify"], action="clarify", response="Nueva oficina. " + winner)
        check.assertEqual(another["review_uid"], str(question.pk))
        _post(owner, endpoint, another)
        newest, = reviews.pending_tasks(key)
        check.assertNotEqual(newest.target_version, current.target_version)
        check.assertEqual(rows.filter(kind="help.clarification").count(), 2)
        with check.assertRaises(ValueError):
            reviews.read_evidence(key, current, **who)
        with check.assertRaises(PermissionDenied):
            ayuda.verify(key, "H997", **who, **valid)
        new_person = candidate(newest, "Luz", operator_id="operador-Luz")
        old_lease = reviews.assign(key, newest, candidates=[new_person], permissions=who["permissions"])
        check.assertIsNone(old_lease.data["agent_id"])
        # Un permiso nuevo no borra una lectura conocida. La última
        # petición de aclaración no era un dictamen sobre el contenido.
        same = candidate(newest, "OtraCuenta", operator_id="operador-Luz")
        people = (new_person, same, candidate(newest, "SinOperador"))
        denied = reviews.assign(key, newest, candidates=people,
                                permissions=frozenset(permission(newest, p) for p in people))
        check.assertIsNone(denied.data["agent_id"])
        check.assertEqual({d["agent_id"]: d["reasons"] for d in denied.data["denied"]},
                          {"Luz": ["prior_exposure"], "OtraCuenta": ["prior_exposure"],
                           "SinOperador": ["unknown_operator"]})
        renewed = reserve(key, newest, "Sol")
        check.assertEqual(reviews.read_evidence(key, newest, **renewed), {"response": another["response"]})
        check.assertEqual(rows.get(kind="help.response").data["response"], ORIGINAL)
        transaction.set_rollback(True)
    accepted = ayuda.verify(key, "H997", **valid, **who)
    check.assertEqual(accepted.data["uses"], {})
    check.assertEqual(accepted.data["target_version"], current.target_version)
    check.assertNotIn("extend", actions(card(owner, panel)))
    _uses(verifier, panel, 0, "Autorizar usos")
    save("sin-usos", verifier, panel)
    with editing(key) as locked:
        # Un alta sintética con el dictamen correcto pero sobre el original no cuenta.
        targets = actions(card(verifier, panel))["extend"]
        append(locked, row.event_id, kind="help.use", actor_id=other.username, reason="Versión anterior",
               data=dict(request_id="H997", revision=accepted.sequence, accepted=accepted.sequence,
                         uses={"P23": targets["target_P23"]}, clarification_sequence=row.sequence))
        check.assertFalse(ayuda.requests(key)["H997"]["grants"])
        check.assertFalse(ayuda.availability(key)["P23"]["ready"])
        transaction.set_rollback(True)
    for count, question in enumerate(("P23", "P31"), 1):
        grant = dict(actions(card(verifier, panel))["extend"], action="extend", consumers=[question],
                     reason="Usar la tarifa comprobada para " + question)
        for version in (None, row.sequence, saved.sequence + 1):
            stale = dict(grant, clarification_sequence=version)
            if version is None:
                del stale["clarification_sequence"]
            check.assertEqual(submit(verifier, endpoint, stale).status_code, 400)
        check.assertEqual(grant["clarification_sequence"], str(saved.sequence))
        check.assertEqual(submit(owner, endpoint, grant).status_code, 403)
        for _ in range(2):
            _post(verifier, endpoint, grant)
        # Aun después del alta, el acuse solo sirve para la aclaración validada.
        last = rows.last()
        for wrong in (row.sequence, saved.sequence + 1):
            stale = dict(grant, clarification_sequence=wrong)
            check.assertEqual(submit(verifier, endpoint, stale).status_code, 400)
            check.assertEqual(rows.last(), last)
        _uses(verifier, panel, count, "Ampliar usos" if count == 1 else None)
        save("uso-" + question, verifier, panel)
        check.assertEqual(rows.filter(kind="help.use").count(), count)
        check.assertEqual(rows.last().data["clarification_sequence"], saved.sequence)
        check.assertTrue(ayuda.availability(key)["P23"]["ready"])
    check.assertEqual(ayuda.availability(key)["P31"]["missing"], ["P30"])
    _public_isolation(key, call, (ORIGINAL, winner, who["reservation_id"], current.target_version,
                                  ask["reason"], "CandidatoOculto", "Cotización Norte"))
    check.assertNotIn("Cotización Norte", owner.get(other_panel).content.decode())
    # Las dos H997 comparten código y administrador. Solo una recibe la prueba.
    previous = rows.last()
    earlier_tasks = reviews.pending_tasks(key)
    intervention(owner, verifier, other, second.pk, high, other_panel, other_endpoint, save, endpoint)
    check.assertEqual(rows.last(), previous)
    check.assertEqual(reviews.pending_tasks(key), earlier_tasks)
    check.assertFalse(ayuda.requests(key)["H997"]["proofs"])
    proof_isolation(owner, ordinary, guest, high, other_panel, validated_response=row, validated_panel=panel)
    human_decision(owner, admin, verifier)
    print("H997 · dos proyectos · 0/2, 1/2 y 2/2 · tres dictámenes conservados · decisión humana independiente")


def proof_isolation(owner, ordinary, guest, call, panel, *, validated_response, validated_panel):
    """Las dos H997 comparten autor y número de respuesta, pero solo una recibió un anexo."""
    from servidor.investigacion import ayuda

    case = ayuda.requests(call.project_id)["H997"]
    proof, = case["proofs"].values()
    seq = proof.data["response_sequence"]
    response = case["responses"][seq]
    check.assertEqual((response.actor_id, seq), (validated_response.actor_id, validated_response.sequence))
    check.assertNotEqual(response.pk, validated_response.pk)
    intervention = case["followups"][seq]
    markers = (PROOF, REFERENCE, ATTACHMENT, "El turno incluye", intervention.data["evidence_owner"],
               intervention.reason, *(opinion.reason for opinion in case["opinions"][seq]),
               "Medidor Luz", "En revisión por Zoe", "Under review by Zoe",
               response.data["response"], str(call.pk), str(response.pk), str(intervention.pk),
               str(proof.pk), case["validations"][seq].target_version, *RECEIPT.values())
    _public_isolation(call.project_id, call, markers)
    for lang in ("es", "en"):
        for browser in (guest, ordinary):
            denied = browser.get(panel, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual(denied.status_code, 403)
            _without_private_data(denied, markers)
        home = guest.get("/", HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(home.status_code, 200)
        _without_private_data(home, ("H997", *markers))
        # Inspeccionar la página completa de la otra solicitud, incluso fuera de la tarjeta.
        page = owner.get(validated_panel, HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual((page.status_code, page["Content-Language"]), (200, lang))
        _without_private_data(page, markers)
        untouched, = elements(parse_html(page.content.decode()), "article", id="ayuda-H997")
        no_proof_offer(untouched)
        check.assertIn(ORIGINAL, untouched)
        check.assertIn("2 de 2 usos autorizados" if lang == "es" else "2 of 2 uses authorized", untouched)
    with transaction.atomic():
        public_homonym(owner, guest, markers)
        transaction.set_rollback(True)


def public_homonym(owner, guest, markers):
    """El código H997 sí se puede publicar en otro proyecto, sin mezclar sus expedientes."""
    from django.contrib.auth import get_user
    from pruebas.validacion_aportes_case import CASES, open_call
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate
    from servidor.investigacion import ayuda

    project = activate(user=get_user(owner), question="¿Cuál es la tarifa de la sede Sur?")
    call = open_call(project, ("H997", *CASES[1][1:]))
    source = submit_source(project_id=project.pk, event_id=call.event_id, contribution_id=uuid4(),
                           citation="https://campus.example.org/sur.pdf", passage="Tarifa pública de la sede Sur.")
    ayuda.respond(project.pk, "H997", source_id=source.pk, answers=CASES[1][3])
    for lang in ("es", "en"):
        for url in (f"/p/{project.pk}/ayuda/H997/{call.event_id}/", f"/fuentes/{source.pk}/"):
            page = guest.get(url, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((page.status_code, page["Content-Language"]), (200, lang))
            check.assertIn("H997", page.content.decode())
            _without_private_data(page, markers)


def high_impact_correction(owner, verifier, key, task, panel, endpoint, excerpts, dispute):
    """La corrección descarta apoyos, conserva objeciones y exige otros revisores y operadores."""
    from servidor.investigacion import asignacion_aportes as reviews, ayuda

    scope = dict(response_sequence=task.response_sequence, consumers=[])
    first = ayuda.verify(key, "H997", **scope, **reserve(key, task, "Mara"), accepted=not dispute,
                         dispute=dispute, reason="Comprobar el alcance.", excerpts=excerpts)
    ayuda.verify(key, "H997", **scope, **reserve(key, task, "Sol"), accepted=False,
                 pending_criterion=2, reason="Identificar la unidad.")
    _post(owner, endpoint, dict(actions(card(owner, panel))["clarify"], action="clarify", response=CORRECTED))
    latest, = reviews.pending_tasks(key)
    check.assertNotEqual(latest.target_version, task.target_version)
    check.assertEqual(bool(ayuda.requests(key)["H997"]["opinions"]), dispute)
    for name in ("Mara", "DescartadaB"):
        person = candidate(latest, name, operator_id="operador-Mara")
        denied = reviews.assign(key, latest, candidates=[person], permissions=frozenset({permission(latest, person)}))
        check.assertIsNone(denied.data["agent_id"])
    for lang, label in (("es", "Sin revisor autorizado"), ("en", "No authorized reviewer")):
        view = card(verifier, panel, lang=lang)
        check.assertIn(label, str(view))
        for private in ("DescartadaB", "operador-Mara", "reviewer_operator_shared", "already_reviewed"):
            check.assertNotIn(private, str(view))
        entry, = elements(view, "div", **{"class": "case-entry"})
        check.assertNotIn("Mara", _reviewer_markup(entry))
    for name in ("Iris", "Luz"):
        review = dict(scope, **reserve(key, latest, name), clarification_sequence=latest.evidence_sequence,
                      accepted=True, excerpts=EXCERPTS, reason="Verificación de la corrección.")
        result = ayuda.verify(key, "H997", **review)
        if name == "Iris":
            check.assertFalse(result.data["accepted"])
    case = ayuda.requests(key)["H997"]
    check.assertEqual(case["assessment_history"][0], first)
    check.assertEqual(result.data["stage"], "intervention" if dispute else "validated")
    check.assertEqual(case["accepted"] is None, dispute)
    check.assertFalse(ayuda.availability(key)["P23"]["ready"])
    if dispute:
        # Conservar una objeción anterior no pide automáticamente la prueba de la corrección.
        no_proof_offer(card(owner, panel))
        intervention = dict(actions(card(verifier, panel))["intervene"], action="intervene",
                            reason="Contrastar la corrección", missing_evidence="Pendiente de " + PROOF,
                            evidence_owner="Responsable del anexo")
        check.assertEqual(int(intervention["evidence_sequence"]), latest.evidence_sequence)
        stale = dict(intervention, evidence_sequence=task.evidence_sequence)
        check.assertEqual(submit(verifier, endpoint, stale).status_code, 400)
        _post(verifier, endpoint, intervention)
        state = card(verifier, panel)
        status, = elements(state, "div", **{"data-status": "evidence"})
        check.assertIn("Pendiente de " + PROOF, str(status))
        check.assertNotIn("Pendiente de Pendiente", str(status))
        check.assertIn("Responsable del anexo", str(status))
        check.assertIn("P23, P31", str(status))
        check.assertNotIn("extend", actions(state))
        log, = elements(state, "details", **{"class": "box case-history"})
        for entry in ("Mara", "Iris", "Luz", "Objeción", "Identificar la unidad.", CORRECTED):
            check.assertIn(entry, str(log))
        # Dos solicitudes en una misma página. El enlace, el rótulo y la respuesta
        # de H997 deben ser únicos y pertenecer a la misma tarjeta.
        with transaction.atomic():
            ayuda.request_help(key, ayuda.requests(key)["H997"]["request"].event_id,
                               request_id="H998", actor_id="Vega", category="decisión",
                               need="Elegir oficina", attempts="Consulta", action="Decidir", responsible="Sede")
            page = parse_html(owner.get(panel, HTTP_ACCEPT_LANGUAGE="es").content.decode())
            view, = elements(page, "article", id="ayuda-H997")
            other, = elements(page, "article", id="ayuda-H998")
            transaction.set_rollback(True)
        original, = (d for d in elements(view, "details") if "Respuesta original" in str(d))
        no_proof_offer(original)
        no_proof_offer(other)
        check.assertNotEqual(latest.evidence_sequence, task.response_sequence)
        anchor = f"anexo-H997-{task.response_sequence}"
        description = f"respuesta-H997-{task.response_sequence}"
        link, = elements(view, "a", href="#" + anchor)
        target, = elements(view, "summary", id=anchor)
        check.assertIn(("aria-describedby", description), link.attributes)
        label_id = "rotulo-" + anchor
        check.assertIn(("aria-labelledby", f"{label_id} {description}"), target.attributes)
        label, = elements(target, "span", id=label_id)
        check.assertEqual(label.children, link.children)
        entry, = (box for box in elements(view, "div", **{"class": "case-entry"})
                  if any(elements(box, id=anchor)))
        for ref in (anchor, label_id, description):
            check.assertEqual(len(list(elements(page, id=ref))), 1)
            check.assertTrue(any(elements(entry, id=ref)))
            check.assertNotIn(ref, str(other))
        with transaction.atomic():
            proof_after_correction(owner, verifier, key, panel, endpoint, latest)
            transaction.set_rollback(True)
        offer = actions(view)["provide_evidence"]
        check.assertEqual(int(offer["evidence_sequence"]), latest.evidence_sequence)
        proof = dict(offer, action="provide_evidence", reference=REFERENCE, evidence=ATTACHMENT)
        check.assertEqual(submit(owner, endpoint, dict(proof, evidence_sequence=task.evidence_sequence)).status_code, 400)
        proof_version_change(owner, verifier, key, panel, endpoint, proof, latest, review)


def proof_version_change(owner, verifier, key, panel, endpoint, proof, corrected, review):
    """La ficha aún abierta y las dos reservas anteriores no sirven al reabrir P17."""
    from django.contrib.auth import get_user
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import timeline

    # Recuperar la confirmación real tras un cambio de gestión que no sustituye la respuesta.
    _post(verifier, endpoint, dict(actions(card(verifier, panel))["detail"], action="detail", reason="Indicar sala."))
    updated = conflict(owner, endpoint, proof, "Detalle solicitado")
    confirmation = dict(proof, **actions(updated)["provide_evidence"])
    check.assertNotEqual(confirmation["revision"], proof["revision"])
    _post(owner, endpoint, confirmation)
    saved = ayuda.requests(key)["H997"]
    received = saved["proofs"][corrected.response_sequence]
    check.assertEqual(received.data["target_version"], corrected.target_version)
    for lang in ("es", "en"):
        check_pending_proof(card(owner, panel, lang=lang), lang, corrected.evidence_sequence)
    pending, = reviews.pending_tasks(key)
    check.assertEqual(pending.evidence_sequence, received.sequence)
    lease = reserve(key, pending, "Zoe")
    check.assertEqual(reviews.read_evidence(key, pending, **lease),
                      dict(response=CORRECTED, reference=REFERENCE, evidence=ATTACHMENT))
    with check.assertRaises(PermissionDenied):
        ayuda.verify(key, "H997", **review)

    rows = timeline(key)
    cut = rows.last().sequence
    new = reopen_quote(key, get_user(verifier), saved["request"])
    check.assertEqual(reviews.pending_tasks(key, until=cut), [pending])
    check.assertEqual(reviews.pending_tasks(key), [])
    with check.assertRaises(ValueError):
        reviews.read_evidence(key, pending, **lease)

    # Misma cuenta, formulario, texto y extractos. Solo vale una revisión de la nueva solicitud.
    call = ayuda.request_help(key, new.pk, request_id="H998", actor_id="Vega", category="datos",
                              form_id="quote-v1", need="Tarifa nocturna", attempts="Catálogo",
                              action="Confirmar la tarifa", responsible="Coordinación del campus")
    answer = ayuda.respond_private(key, "H998", user=get_user(owner), expected=call.sequence,
                                   request_uid=str(call.pk), token=str(uuid4()), response=CORRECTED)
    current, = reviews.pending_tasks(key)
    check.assertEqual(current.response_sequence, answer.sequence)
    for lang, notice, objection in (("es", "Esta ficha quedó archivada.", "Objeción"),
                                    ("en", "This request was archived.", "Objection")):
        # Incluso el reintento idéntico debe detectar el cambio de versión.
        result = submit(activation_tab(owner, lang), endpoint, confirmation)
        check.assertEqual((result.status_code, result["Content-Language"]), (409, lang))
        check.assertIn("no-store", result["Cache-Control"])
        document = parse_html(result.content.decode())
        alert, = elements(document, role="alert", id="cambio-H997")
        check.assertIn(notice, str(alert))
        archived, = elements(document, "article")
        check.assertFalse(actions(archived))
        history, = elements(archived, "details", **{"class": "box case-history"})
        for marker in (objection, REFERENCE, f"#{corrected.evidence_sequence}"):
            check.assertIn(marker, str(history))
        fresh = card(owner, panel, "H998", lang=lang)
        check.assertTrue(any(elements(fresh, "div", **{"data-status": "pending"})))
        check.assertNotIn(REFERENCE, str(fresh))
        no_proof_offer(fresh)

    stale = dict(review, response_sequence=answer.sequence, clarification_sequence=None)
    for attempt in (stale, dict(stale, **lease)):
        with check.assertRaises(PermissionDenied):
            ayuda.verify(key, "H998", **attempt)
    check.assertEqual(rows.last(), answer)
    cases = ayuda.requests(key)
    for field in ("opinions", "proofs", "followups", "assessment_history"):
        check.assertEqual(cases["H997"][field], saved[field])
    check.assertTrue(ayuda.blocked_by_dispute(cases["H997"]))
    check.assertIsNone(cases["H998"]["accepted"])
    check.assertEqual(reviews.pending_tasks(key), [current])
    check.assertEqual(reviews.read_evidence(key, current, **reserve(key, current, "Nora")), dict(response=CORRECTED))
    availability = ayuda.availability(key)
    for question in ("P23", "P31"):
        check.assertIn("P17", availability[question]["missing"])
        check.assertFalse(availability[question]["ready"])
    no_closure(key)


def proof_after_correction(owner, verifier, key, panel, endpoint, task):
    """Dos respuestas de la misma cuenta en H997. Solo la corregida tiene una petición de prueba."""
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import timeline

    _post(owner, endpoint, dict(actions(card(owner, panel))["answer"], action="answer", response=ORIGINAL))
    case = ayuda.requests(key)["H997"]
    seq = task.response_sequence
    response = case["responses"][seq]
    other, = (row for n, row in case["responses"].items() if n != seq)
    check.assertEqual(other.actor_id, response.actor_id)
    intervention = case["followups"][seq]
    offer = actions(card(owner, panel))["provide_evidence"]
    check.assertEqual(int(offer["revision"]), case["revision"])
    check.assertEqual(int(offer["evidence_sequence"]), task.evidence_sequence)
    proof = dict(offer, action="provide_evidence", reference=REFERENCE, evidence=ATTACHMENT)
    rows = timeline(key)
    last = rows.last()
    for lang, reference, evidence, message in (
        ("es", "Referencia del documento", "Prueba aportada", "Completa este campo."),
        ("en", "Document reference", "Submitted proof", "Complete this field."),
    ):
        tab = activation_tab(owner, lang)
        for change in (dict(evidence_sequence=seq), dict(response_uid=str(other.pk)),
                       dict(response_sequence=other.sequence, response_uid=str(other.pk),
                            evidence_sequence=other.sequence)):
            error = ("No se pudo registrar la prueba. Revisa la solicitud y la versión de la respuesta."
                     if lang == "es" else "The proof could not be recorded. Check the request and the response version.")
            check_private_error(tab, endpoint, dict(proof, **change), lang, error)
        for name, label, limit in (("reference", reference, 600), ("evidence", evidence, 4000)):
            missing = proof.copy()
            del missing[name]
            for invalid in (missing, dict(proof, **{name: " \t "})):
                check_private_error(tab, endpoint, invalid, lang, f"{label} · {message}")
            too_long = dict(proof, **{name: proof[name].ljust(limit + 1, "X")})
            length = f"Usa como máximo {limit} caracteres." if lang == "es" else f"Use at most {limit} characters."
            check_private_error(tab, endpoint, too_long, lang, f"{label} · {length}")
    check.assertEqual(rows.last(), last)
    check.assertFalse(ayuda.requests(key)["H997"]["proofs"])

    _post(owner, endpoint, proof)
    received = rows.get(kind="help.evidence")
    check.assertEqual(received.actor_id, response.actor_id)
    check.assertEqual(received.data, dict(
        request_id="H997", request_uid=str(case["request"].pk), revision=case["revision"],
        response_id=str(response.pk), response_sequence=seq, evidence_sequence=task.evidence_sequence,
        target_version=task.target_version, intervention_id=str(intervention.pk),
        reference=REFERENCE, evidence=ATTACHMENT))
    after = ayuda.requests(key)["H997"]
    check.assertEqual(after["proofs"], {seq: received})
    check.assertEqual(after["responses"], case["responses"])
    check.assertEqual(after["clarifications"], case["clarifications"])
    pending = after["validations"][seq]
    check.assertCountEqual(reviews.pending_tasks(key), [pending, case["validations"][other.sequence]])
    check.assertEqual(reviews.read_evidence(key, pending, **reserve(key, pending, "Zoe")),
                      dict(response=CORRECTED, reference=REFERENCE, evidence=ATTACHMENT))
    for lang, author, reference, answer, version in (
        ("es", "Autoría", "Referencia del documento", "Respuesta", "Versión"),
        ("en", "Author", "Document reference", "Answer", "Version"),
    ):
        view = card(verifier, panel, lang=lang)
        entry, alternate = elements(view, "div", **{"class": "case-entry"})
        check.assertIn(f"{author} · {response.actor_id}", str(entry))
        check.assertIn(f"{reference} · {REFERENCE}", str(entry))
        check.assertNotIn(REFERENCE, str(alternate))
        check.assertNotIn("El turno incluye", str(alternate))
        history, = elements(view, "details", **{"class": "box case-history"})
        event, = (str(li) for li in elements(history, "li") if REFERENCE in str(li))
        for marker in (response.actor_id, f"{answer} #{seq}", f"{version} #{task.evidence_sequence}",
                       f"{reference} · {REFERENCE}", "El turno incluye"):
            check.assertIn(marker, event)


def check_private_error(tab, endpoint, fields, lang, expected):
    """El rechazo devuelve únicamente el aviso traducido, sin datos del formulario."""
    response = submit(tab, endpoint, fields)
    check.assertEqual((response.status_code, response["Content-Language"]), (400, lang))
    check.assertIn("no-store", response["Cache-Control"])
    check.assertNotIn("Location", response)
    check.assertTrue(response.content.decode() == expected, "El rechazo debe contener solo el mensaje del catálogo")


def human_decision(owner, admin, verifier):
    """Una decisión reservada a personas sigue requiriendo otra cuenta al corregirse."""
    from django.contrib.auth import get_user
    from servidor.administracion.proyectos import activate
    from servidor.investigacion import asignacion_aportes as reviews, ayuda

    project = activate(user=admin, question="¿Qué modalidad elegimos?")
    grant_control(get_user(verifier), project.pk, "ayuda")
    ayuda.request_help(project.pk, project.root_id, request_id="H998", actor_id="Vega", category="decisión",
                       need="Elegir turno", attempts="Comparación previa", action="Decidir", responsible="Oficina")
    panel = f"/gestion/p/{project.pk}/"
    endpoint = panel + "ayuda/H998/"

    def send(browser, action, **fields):
        data = actions(card(browser, panel, "H998"))[action]
        check.assertEqual(submit(browser, endpoint, dict(data, action=action, **fields)).status_code, 302)

    send(owner, "answer", response="Primera elección")
    send(verifier, "request_clarification", criterion=1, reason="¿Qué opciones?")
    send(owner, "clarify", response="Hora o turno. Elijo hora por presupuesto.")
    check.assertEqual(reviews.pending_tasks(project.pk), [])
    check.assertNotIn("accept", actions(card(owner, panel, "H998")))
    manual = dict(actions(card(verifier, panel, "H998"))["accept"], action="accept",
                  reason="Contraste independiente", excerpt=["Hora o turno", "Elijo hora"])
    check.assertEqual(submit(verifier, endpoint, dict(manual, excerpt=["Primera", "elección"])).status_code, 400)
    check.assertEqual(submit(owner, endpoint, manual).status_code, 403)
    check.assertEqual(submit(verifier, endpoint, manual).status_code, 302)
    check.assertTrue(ayuda.requests(project.pk)["H998"]["accepted"])


def intervention(owner, verifier, user, key, call, panel, endpoint, save, other_endpoint):
    from servidor.administracion.observatorio import record_review_usage
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import timeline

    rows = timeline(key)
    excerpts = ("Tarifario interno del campus.", "15 EUR por hora")
    _post(owner, endpoint, dict(actions(card(owner, panel))["answer"], action="answer", response=" ".join(excerpts)))
    task, = reviews.pending_tasks(key)
    for dispute in (False, True):
        with transaction.atomic():
            high_impact_correction(owner, verifier, key, task, panel, endpoint, excerpts, dispute)
            transaction.set_rollback(True)
    reasons = ("La tarifa sigue vigente.", "No consta la sala A.", "La tarifa es general.")
    for name, reason in zip(("Sol", "Luz", "Isa"), reasons, strict=True):
        ayuda.verify(key, "H997", response_sequence=task.response_sequence, consumers=[],
                     accepted=name != "Luz", dispute=name == "Luz", reason=reason,
                     excerpts=excerpts, **reserve(key, task, name))
    before = card(verifier, panel)
    check.assertIn("Se necesita intervención humana", str(before))
    save("intervencion", verifier, panel)
    form = dict(actions(before)["intervene"], action="intervene", reason="Solicitar al archivo privado.",
                missing_evidence=PROOF, evidence_owner="Oficina de Tarifas")
    for lang, error in (
        ("es", "Revisa el motivo, la prueba pendiente y quién debe conseguirla."),
        ("en", "Check the reason, what evidence is needed and who should obtain it."),
    ):
        tab = activation_tab(verifier, lang)
        for invalid in (dict(missing_evidence=" "), dict(missing_evidence="Pendiente de"),
                        dict(missing_evidence="Awaiting "), dict(evidence_owner=""), dict(evidence_owner=["A", "B"])):
            check_private_error(tab, endpoint, dict(form, **invalid), lang, error)
    check.assertEqual(submit(owner, endpoint, form).status_code, 403)
    with transaction.atomic():
        _post(verifier, endpoint, dict(form, missing_evidence="Awaiting the annex"))
        item = card(verifier, panel, lang="en")
        check.assertIn("Awaiting the annex", str(item))
        check.assertNotIn("Awaiting Awaiting", str(item))
        transaction.set_rollback(True)
    for _ in range(2):
        _post(verifier, endpoint, form)
    record = rows.get(kind="help.management")
    check.assertEqual(record.data["missing_evidence"], PROOF)
    check.assertEqual(record.data["evidence_owner"], form["evidence_owner"])
    check.assertEqual(record.data["responsible"], call.data["responsible"])
    first, objection, final = rows.filter(kind="help.opinion")
    for opinion, tokens, cents in ((first, 0, 0), (objection, 187, 19)):
        record_review_usage(key, "H997", user=user, review_id=str(opinion.pk),
                            source="Medidor " + opinion.actor_id, tokens=tokens, cents=cents)
    save("prueba", verifier, panel)
    for lang, label, blocked, stale in (("es", "Pendiente de ", "Usos bloqueados", "Se necesita intervención humana"),
                                        ("en", "Awaiting ", "Blocked uses", "Human intervention is needed")):
        item = card(verifier, panel, lang=lang)
        no_proof_offer(item)
        entry, = elements(item, "div", **{"class": "case-entry"})
        check.assertIn("0 de 2 usos autorizados" if lang == "es" else "0 of 2 uses authorized", str(entry))
        status, = elements(item, "div", **{"data-status": "evidence"})
        for marker in (label + PROOF, form["evidence_owner"], blocked, "P23, P31"):
            check.assertIn(marker, str(status))
        check.assertNotIn(stale, str(item))
        check.assertNotIn("intervene", actions(item))
        history, = elements(item, "details", **{"class": "box case-history"})
        for marker in (*reasons, "Sol", "Luz", "Isa", "Objeción" if lang == "es" else "Objection"):
            check.assertIn(marker, str(history))
        usage, = elements(item, "div", **{"class": "case-usage"})
        check.assertIn("Dictámenes con medición" if lang == "es" else "Assessments with measurements", str(usage))
        check.assertIn("Tokens 2/3", str(usage))
        check.assertNotIn("EUR", str(usage))
        total, = elements(usage, "strong")
        check.assertEqual(total.children, ["187"])
        measured = "Tokens medidos" if lang == "es" else "Measured tokens"
        for opinion, tokens in ((first, 0), (objection, 187), (final, None)):
            line, = (str(li) for li in elements(history, "li") if opinion.reason in str(li))
            if tokens is not None:
                check.assertIn("Medidor " + opinion.actor_id, line)
                check.assertIn(f"{measured} {tokens}", line)
            else:
                check.assertNotIn("Medidor", line)
                check.assertIn("Sin medición" if lang == "es" else "Not measured", line)
    prior = ayuda.requests(key, until=record.sequence - 1)["H997"]
    check.assertEqual(prior["followups"], {})
    check.assertEqual(len(prior["opinions"][task.response_sequence]), 3)
    check.assertFalse(rows.filter(kind__in=["help.review", "help.use", "closure.verdict"]).exists())
    for q in ("P23", "P31"):
        check.assertFalse(ayuda.availability(key)[q]["ready"])
    _public_isolation(key, call, (PROOF, form["evidence_owner"], form["reason"], "Medidor Luz", *reasons))
    received_proof(owner, verifier, user, key, call, task, record, panel, endpoint, other_endpoint, save)


def offer_proof(owner, key, call, task, record, response):
    """El anfitrión ofrece la versión del anexo sin revelar el contenido antes de asignarlo."""
    from django.contrib.auth import get_user
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import timeline

    rows = timeline(key)
    fields = dict(user=get_user(owner), expected=call.sequence, request_uid=str(call.pk), revision=record.sequence,
                  response_sequence=response.sequence, response_uid=str(response.pk),
                  evidence_sequence=task.evidence_sequence, intervention_uid=str(record.pk),
                  reference=REFERENCE, evidence=ATTACHMENT)
    offered = []

    def pool(current):
        offered.append(current)
        check.assertNotEqual(current.target_version, task.target_version)
        for private in (REFERENCE, ATTACHMENT, PROOF, response.data["response"]):
            check.assertNotIn(private, repr(current))
        previous = candidate(current, "Luz", operator_id="operador-Luz")
        other = candidate(current, "Zoe", operator_id="operador-Zoe")
        return [previous, other], frozenset({permission(current, previous), permission(current, other)})

    def timeout(current):
        raise TimeoutError

    # El servicio también exige referencia si no se pasa por el formulario.
    with check.assertRaisesRegex(ValueError, "Referencia del documento"):
        ayuda.provide_evidence(key, "H997", **dict(fields, reference=" "), review_pool=pool)
    check.assertFalse(offered)
    check.assertFalse(rows.filter(kind="help.evidence").exists())
    with transaction.atomic():
        saved = ayuda.provide_evidence(key, "H997", **fields, review_pool=pool)
        selected = rows.last()
        current, = offered
        check.assertEqual((selected.kind, selected.data["agent_id"]), ("validation.selection", "Zoe"))
        check.assertEqual((selected.data["target_version"], current.evidence_sequence),
                          (current.target_version, saved.sequence))
        check.assertEqual(ayuda.provide_evidence(key, "H997", **fields, review_pool=pool), saved)
        check.assertEqual(offered, [current])
        check.assertEqual(rows.last(), selected)
        transaction.set_rollback(True)
    with transaction.atomic():
        with (patch.object(reviews, "assign", side_effect=RuntimeError("Fallo de escritura")),
              check.assertRaises(RuntimeError)):
            ayuda.provide_evidence(key, "H997", **fields, review_pool=pool)
        check.assertFalse(rows.filter(kind="help.evidence").exists())
        saved = ayuda.provide_evidence(key, "H997", **fields, review_pool=timeout)
        pending, = reviews.pending_tasks(key)
        check.assertEqual(pending.evidence_sequence, saved.sequence)
        check.assertIsNone(rows.last().data["agent_id"])
        transaction.set_rollback(True)


def no_proof_offer(item):
    """Ni acceso desde el aviso ni formulario, aunque esté plegado."""
    check.assertFalse(any(elements(item, "button", value="provide_evidence")))
    check.assertFalse(any(elements(item, "input", name="intervention_uid")))
    for tag, attr, prefix in (("a", "href", "#anexo-"), ("summary", "id", "anexo-")):
        check.assertFalse(any(dict(node.attributes).get(attr, "").startswith(prefix) for node in elements(item, tag)))


def reopen_quote(key, user, call):
    from servidor.investigacion.grafo import reopen
    from servidor.investigacion.history import record_version

    new = record_version(project_id=key, question_id="P17", event_id=uuid4().hex, version=call.event.version + 1,
                         text="¿Cuánto cuesta el turno nocturno?", author_id="Sol", origin="Ensayo",
                         reason="Cambio de turno", rule_id="muestra", rule_version=1)
    reopen(key, user=user, previous_event=call.event_id, event_id=new.pk, reason="Cambio de turno")
    return new


def proof_scope(owner, user, key, call, panel, endpoint, proof, history):
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import append, editing

    with transaction.atomic():
        # Una gestión iniciada en un corte también puede devolver la ficha de conflicto.
        detail = dict(actions(card(owner, panel + history))["detail"], action="detail",
                      reason="Precisar el turno de la sala A.")
        _post(owner, endpoint, dict(actions(card(owner, panel))["answer"], action="answer", response=CORRECTED))
        tab = client()
        tab.cookies.update(owner.cookies)
        changed = submit(tab, endpoint + history, detail)
        check.assertEqual(changed.status_code, 409)
        translated = translate_management(tab, changed, endpoint + history, "en")
        for notice in (changed, translated):
            item, = elements(parse_html(notice.content.decode()), "article", id="ayuda-H997")
            check.assertIn(PROOF, str(item))
            no_proof_offer(item)

        # Misma pregunta y misma cuenta autora en las dos solicitudes.
        ayuda.request_help(key, call.event_id, request_id="H998", actor_id="Vega", category="datos",
                           form_id="quote-v1", attempts="Catálogo", need="Tarifa del turno de tarde",
                           action="Confirmar el turno", responsible="Coordinación del campus")
        answer = dict(actions(card(owner, panel, "H998"))["answer"], action="answer", response=CORRECTED)
        check.assertEqual(submit(owner, panel + "ayuda/H998/", answer).status_code, 302)
        seq = proof["response_sequence"]
        for lang in ("es", "en"):
            page = owner.get(panel, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual(page.status_code, 200)
            document = parse_html(page.content.decode())
            view, = elements(document, "article", id="ayuda-H997")
            other, = elements(document, "article", id="ayuda-H998")
            original, alternate = elements(view, "div", **{"class": "case-entry"})
            links = [dict(a.attributes)["href"] for a in elements(document, "a")
                     if dict(a.attributes).get("href", "").startswith("#anexo-")]
            check.assertEqual(links, [f"#anexo-H997-{seq}"])
            check.assertEqual(actions(original)["provide_evidence"]["response_uid"], proof["response_uid"])
            check.assertTrue(any(elements(original, "summary", id=f"anexo-H997-{seq}")))
            no_proof_offer(alternate)
            no_proof_offer(other)

        # El mismo anexo es válido antes de la reapertura, pero no después,
        # aunque la revisión interna de H997 no haya cambiado.
        current = dict(proof, **actions(original)["provide_evidence"])
        with transaction.atomic():
            _post(owner, endpoint, current)
            saved = ayuda.requests(key)["H997"]["proofs"][int(seq)]
            transaction.set_rollback(True)
        reopen_quote(key, user, call)
        for lang in ("es", "en"):
            archived = card(owner, panel, lang=lang)
            check.assertTrue(any(elements(archived, "div", **{"data-status": "archived"})))
            no_proof_offer(archived)
        no_proof_offer(conflict(owner, endpoint, proof, kept=False))
        no_proof_offer(conflict(owner, endpoint, current, "quedó archivada", kept=False))
        with editing(key) as project:
            append(project, call.event_id, kind=saved.kind, actor_id=saved.actor_id,
                   reason=saved.reason, data=saved.data)
        with check.assertLogs("servidor.investigacion.ayuda", level="WARNING"):
            case = ayuda.requests(key)["H997"]
        check.assertFalse(case["proofs"])
        check.assertEqual(case["revision"], int(current["revision"]))
        transaction.set_rollback(True)


def check_proof_entry(entry, lang, received, task):
    """La referencia identifica la respuesta original y la versión que se objetó."""
    es = lang == "es"
    for marker in ("Prueba aportada" if es else "Submitted proof", f"#{received.sequence} ·",
                   ("Respuesta" if es else "Answer") + f" #{task.response_sequence}",
                   ("Versión" if es else "Version") + f" #{task.evidence_sequence}",
                   received.actor_id, REFERENCE, ATTACHMENT):
        check.assertIn(marker, entry)


def check_pending_proof(item, lang, version):
    """El último dictamen favorable corresponde a la respuesta anterior al anexo."""
    es = lang == "es"
    status, = elements(item, "div", **{"data-status": "evidence"})
    label = RECEIPT[lang]
    receipt, = (line for line in elements(status, "p") if label in str(line))
    check.assertIn(f"#{version} ·", str(receipt))
    for marker in ("Revisión independiente solicitada" if es else "Independent review requested",
                   "Se necesita intervención humana" if es else "Human intervention is needed",
                   "Hay una objeción pendiente." if es else "An objection is unresolved.",
                   "Usos bloqueados" if es else "Blocked uses", "P23, P31"):
        check.assertIn(marker, str(status))
    check.assertNotIn(PROOF, str(status))
    entry, = elements(item, "div", **{"class": "case-entry"})
    check.assertIn(REFERENCE, str(entry))
    check.assertIn("0 de 2 usos autorizados" if es else "0 of 2 uses authorized", str(entry))
    favorable = "Dictamen favorable" if es else "Favorable assessment"
    check.assertNotIn(favorable, str(entry))
    check.assertIn("El dato aún no puede usarse." if es else "The data cannot be used yet.", str(entry))
    log, = elements(item, "details", **{"class": "box case-history"})
    for marker in (favorable, "Objeción" if es else "Objection", REFERENCE):
        check.assertIn(marker, str(log))
    for question, branch in zip(("P23", "P31"), elements(item, "div", **{"class": "dependency"}), strict=True):
        check.assertIn(f"?pregunta={question}#ficha", str(branch))
        check.assertIn("Uso bloqueado" if es else "Use blocked", str(branch))
    check.assertFalse({"provide_evidence", "intervene", "accept", "extend"} & actions(item).keys())


def received_proof(owner, verifier, user, key, call, task, record, panel, endpoint, other_endpoint, save):
    from pruebas.panel_case import pause
    from servidor.administracion.models import Project
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.grafo import snapshot

    rows = timeline(key)
    seq = task.response_sequence
    before = ayuda.requests(key)["H997"]
    response = before["responses"][seq]
    check.assertEqual(reviews.requested_proof(before, seq, task.evidence_sequence), record)
    # El receptor sigue esperando el anexo. Ni la revisión ni los usos pueden adelantarse.
    last = rows.last()
    private, = ayuda.private_cases(key, user=user)
    for branch in private["branches"]:
        code = branch["question"]
        grant = dict(action="extend", sequence=call.sequence, request_uid=str(call.pk), revision=before["revision"],
                     response_sequence=seq, response_uid=str(response.pk), consumers=[code],
                     reason="Solicitar el uso antes de aportar la prueba")
        grant["target_" + code] = branch["event_id"]
        check.assertEqual(submit(verifier, endpoint, grant).status_code, 400)
    check.assertEqual(rows.last(), last)
    check.assertFalse(ayuda.requests(key)["H997"]["grants"])
    for invalid in ((seq, record.sequence), (seq, True), (str(seq), seq), (record.sequence, seq)):
        check.assertIsNone(reviews.requested_proof(before, *invalid))
    no_proof_offer(card(verifier, panel))
    save("aportar-prueba", owner, panel)
    for lang, label in (("es", "Aportar la prueba solicitada"), ("en", "Provide the requested proof")):
        view = card(owner, panel, lang=lang)
        entry, = elements(view, "div", **{"class": "case-entry"})
        check.assertNotIn("Prueba recibida" if lang == "es" else "Proof received", str(view))
        button, = elements(entry, "button", value="provide_evidence")
        check.assertEqual(button.children, [label])
        status, = elements(view, "div", **{"data-status": "evidence"})
        pending, = (p for p in elements(status, "p") if PROOF in str(p))
        link, = elements(pending, "a", href=f"#anexo-H997-{seq}")
        summary, = elements(entry, "summary", id=f"anexo-H997-{seq}")
        title, = elements(summary, "span", id=f"rotulo-anexo-H997-{seq}")
        check.assertEqual(link.children, title.children)
        description = f"respuesta-H997-{seq}"
        check.assertIn(("aria-labelledby", f"rotulo-anexo-H997-{seq} {description}"), summary.attributes)
        check.assertIn(("aria-describedby", description), button.attributes)
        check.assertTrue(any(elements(entry, id=description)))
        check.assertEqual(link.children, [label])
        offer = actions(view)["provide_evidence"]
        check.assertEqual(offer["response_uid"], str(response.pk))
        check.assertEqual(offer["evidence_sequence"], str(task.evidence_sequence))
        check.assertEqual(offer["intervention_uid"], str(record.pk))
    proof = dict(offer, action="provide_evidence", reference=REFERENCE, evidence=ATTACHMENT)
    last = rows.last()
    wrong_links = (dict(evidence_sequence=call.sequence), dict(response_sequence=record.sequence),
                   dict(intervention_uid=str(uuid4())), dict(response_uid=str(uuid4())), dict(request_uid=str(uuid4())))
    for changes in (dict(reference=" "), dict(reference="x"*601), dict(evidence=" "), dict(evidence=["A", "B"]),
                    dict(evidence="x"*4001), dict(revision=[proof["revision"]]*2), dict(action=["provide_evidence"]*2),
                    *wrong_links,
                    dict(consumers=["P23"]), dict(revision=call.sequence), dict(reviewer="Zoe"),
                    dict(actor_id=record.actor_id)):
        check.assertEqual(submit(owner, endpoint, dict(proof, **changes)).status_code, 400, changes.keys())
    check.assertEqual(submit(verifier, endpoint, proof).status_code, 403)
    check.assertEqual(submit(owner, other_endpoint, proof).status_code, 400)
    history = f"?hasta={record.sequence}"
    day = record.occurred_at.date().isoformat()
    for query in (history, f"?fecha_desde={day}&fecha_hasta={day}"):
        for lang in ("es", "en"):
            no_proof_offer(card(owner, panel + query, lang=lang))
        check.assertEqual(submit(owner, endpoint + query, proof).status_code, 400)
    proof_scope(owner, user, key, call, panel, endpoint, proof, history)
    offer_proof(owner, key, call, task, record, response)
    with transaction.atomic():
        pause(Project.objects.get(pk=key), user, "pause")
        no_proof_offer(card(owner, panel))
        check.assertEqual(submit(owner, endpoint, proof).status_code, 403)
        transaction.set_rollback(True)
    with transaction.atomic():
        _post(verifier, endpoint, dict(actions(card(verifier, panel))["detail"], action="detail", reason="Otro dato"))
        for lang, label in (
            ("es", "Revisa la referencia y la prueba antes de confirmar el envío de nuevo."),
            ("en", "Review the reference and the proof before confirming the submission again."),
        ):
            conflict(activation_tab(owner, lang), endpoint, proof, label)
        check.assertFalse(rows.filter(kind="help.evidence").exists())
        transaction.set_rollback(True)
    # Ningún registro cruzado debe consumir la petición, ni siquiera al reconstruir la ficha.
    with editing(key) as project:
        data = dict(request_id="H997", request_uid=str(call.pk), response_id=str(response.pk),
                    revision=record.sequence, response_sequence=seq, evidence_sequence=task.evidence_sequence,
                    intervention_id=str(record.pk), target_version=task.target_version,
                    reference=REFERENCE, evidence=ATTACHMENT)
        for change in (dict(response_id=str(uuid4())), dict(request_uid=str(uuid4())),
                       dict(target_version="ajena"), dict(reference=""), dict(intervention_id=str(uuid4()))):
            append(project, call.event_id, kind="help.evidence", actor_id=response.actor_id,
                   reason="Anexo cruzado", data=dict(data, **change))
        append(project, call.event_id, kind="help.evidence", actor_id=record.actor_id,
               reason="Otra cuenta", data=data)
        case = ayuda.requests(key)["H997"]
        check.assertFalse(case["proofs"])
        check.assertEqual(case["revision"], record.sequence)
        check.assertEqual(reviews.pending_tasks(key), [])
        transaction.set_rollback(True)
    check.assertEqual(rows.last(), last)

    def send(fields):
        browser = client()
        browser.cookies.update(owner.cookies)
        return submit(browser, endpoint, fields).status_code

    check.assertEqual(simultaneous(send, (proof, proof)), [302, 302])
    for changes in wrong_links:
        check.assertEqual(submit(owner, endpoint, dict(proof, **changes)).status_code, 400, changes.keys())
    check.assertEqual(submit(verifier, endpoint, proof).status_code, 403)
    for lang, label in (("es", "Prueba aportada"), ("en", "Submitted proof")):
        tab = activation_tab(owner, lang)
        _post(tab, endpoint, proof)
        rejected = conflict(tab, endpoint, dict(proof, reference="Otra referencia", evidence="Otro texto"),
                            label, kept=False)
        no_proof_offer(rejected)
        check.assertNotIn("Otra referencia", str(rejected))
        check.assertIn(REFERENCE, str(rejected))
    received = rows.get(kind="help.evidence")
    check.assertEqual(received.actor_id, response.actor_id)
    check.assertEqual(received.data["target_version"], task.target_version)
    check.assertEqual(received.data["intervention_id"], str(record.pk))
    check.assertEqual(received.event_id, record.event_id)
    check.assertEqual(reviews.pending_tasks(key, until=received.sequence - 1), [])
    check.assertFalse(ayuda.requests(key, until=received.sequence - 1)["H997"]["proofs"])
    pending, = reviews.pending_tasks(key)
    check.assertNotEqual(pending.target_version, task.target_version)
    check.assertEqual((pending.task_id, pending.evidence_sequence), (task.task_id, received.sequence))
    check.assertEqual(rows.filter(kind="validation.selection", data__target_version=pending.target_version).count(), 1)
    save("prueba-recibida", owner, panel)
    for lang in ("es", "en"):
        item = card(owner, panel, lang=lang)
        check_pending_proof(item, lang, task.evidence_sequence)
        log, = elements(item, "details", **{"class": "box case-history"})
        entry, request, *assessments = elements(log, "li")
        check_proof_entry(entry, lang, received, task)
        for marker in (PROOF, record.data["evidence_owner"], record.reason):
            check.assertIn(marker, request)
        for entry, opinion in zip(assessments, reversed(before["opinions"][seq]), strict=True):
            check.assertIn(opinion.actor_id, entry)
            check.assertIn(opinion.reason, entry)
        no_proof_offer(item)
        usage, = elements(item, "div", **{"class": "case-usage"})
        check.assertIn("Tokens 2/3", str(usage))
        check.assertNotIn("EUR", str(usage))
        total, = elements(usage, "strong")
        check.assertEqual(total.children, ["187"])
        check.assertFalse(list(elements(item, "norte")))
    check_assignment(key, task, pending, response.actor_id, response.data["response"], verifier, panel, proof=True)
    save("revision-anexo", verifier, panel)
    for lang in ("es", "en"):
        check_pending_proof(card(verifier, panel, lang=lang), lang, task.evidence_sequence)
    # En el corte de recepción y tras la lectura independiente, la espera de P30
    # no debe ocultar un permiso indebido para usar la tarifa de P17 en P31.
    for cut in (received.sequence, None):
        graph = snapshot(key, until=cut)
        after = ayuda.requests(key, until=graph.cut)["H997"]
        check.assertEqual(after["proofs"], {seq: received})
        for field in ("responses", "clarifications", "opinions", "followups"):
            check.assertEqual(after[field], before[field], field)
        check.assertTrue(reviews.needs_person(after, seq))
        check.assertIsNone(after["accepted"])
        check.assertFalse(after["grants"])
        check.assertFalse(ayuda.authorized_consumers(graph, after))
        available = ayuda.availability(key, graph=graph)
        for question, missing in (("P23", ["P17"]), ("P31", ["P17", "P30"])):
            check.assertIn("H997", available[question]["requests"])
            check.assertCountEqual(available[question]["missing"], missing)
            check.assertFalse(available[question]["ready"])
    # Reconstruir ambos cortes después de asignar la revisión. La versión anterior
    # conserva la petición original sin anticipar el documento ni su revisor.
    prior, = ayuda.private_cases(key, user=user, until=received.sequence - 1)
    at_receipt, = ayuda.private_cases(key, user=user, until=received.sequence)
    check.assertEqual(prior["history"], [record, *reversed(before["opinions"][seq])])
    check.assertEqual(at_receipt["history"], [received, *prior["history"]])
    for card_state, document in ((prior, None), (at_receipt, received)):
        status, = card_state["interventions"]
        check.assertEqual(status["proof"], document)
        check.assertIsNone(status["agent"])
        check.assertTrue(card_state["disputed"])
        check.assertEqual(card_state["remaining"], ["P23", "P31"])
        check.assertEqual(card_state["authorized_count"], 0)
        check.assertFalse(card_state["entries"][0]["operations"])

    # Ni siquiera la cuenta que concedió usos en la otra H997 puede habilitar estas ramas.
    last = rows.last()
    for branch in at_receipt["branches"]:
        question = branch["question"]
        grant = dict(action="extend", sequence=call.sequence, request_uid=str(call.pk), revision=after["revision"],
                     response_sequence=seq, response_uid=str(response.pk), consumers=[question],
                     reason="Usar la tarifa en " + question)
        grant["target_" + question] = branch["event_id"]
        check.assertEqual(submit(verifier, endpoint, grant).status_code, 400)
    check.assertEqual(rows.last(), last)
    # El campo de respuesta general sigue disponible. Una entrega nueva no liquida
    # la discrepancia sobre la anterior aunque reciba dos valoraciones favorables.
    with transaction.atomic():
        _post(owner, endpoint, dict(actions(card(owner, panel))["answer"], action="answer", response=CORRECTED))
        alternate = rows.filter(kind="help.response").last()
        case = ayuda.requests(key)["H997"]
        check.assertEqual(case["proofs"], {seq: received})
        target = case["validations"][alternate.sequence]
        decision = dict(response_sequence=alternate.sequence, accepted=True, consumers=[],
                        reason="Tarifa de la nueva respuesta", excerpts=EXCERPTS)
        ayuda.verify(key, "H997", **decision, **reserve(key, target, "Violeta"))
        independent = reserve(key, target, "Jade")
        with check.assertRaisesRegex(ValueError, "discrepancia decisiva"):
            ayuda.verify(key, "H997", **decision, **independent)
        check.assertFalse(ayuda.requests(key)["H997"]["accepted"])
        for question in ("P23", "P31"):
            check.assertFalse(ayuda.availability(key)[question]["ready"])
        transaction.set_rollback(True)
    check.assertFalse(rows.filter(kind__in=["help.review", "help.use", "closure.verdict"]).exists())
    for q in ("P23", "P31"):
        check.assertFalse(ayuda.availability(key)[q]["ready"])
    _public_isolation(key, call, (REFERENCE, "El turno incluye", pending.target_version, str(received.pk)))


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise()
