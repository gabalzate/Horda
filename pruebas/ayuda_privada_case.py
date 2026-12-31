"""T011, T015, T017, T027, T042 y T048 · Gestión privada, validaciones, reservas y usos del ensayo."""
from pathlib import Path
import sys
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.test.html import parse_html

from pruebas.ficha_ayuda import DISCOUNT, actions, card, check_reassignment, check_waiting, conflict
from pruebas.gestion_privada_case import (
    check_review_translation, compare_handoffs, follow_up, forecast_during_translation, public_receipt, reserved_work,
    response_during_translation, review_during_translation, same_action_tabs, scoped_intervention, two_tabs,
    version_during_translation,
)
from pruebas.graph_case import shared
from pruebas.idioma_case import elements
from pruebas.portal_case import administrator, check, client, grant_control, setup, submit
from pruebas.structure_case import split_example


def versioned_uses(admin, other, staff):
    """Una ampliación solo afecta al destino consultado, incluso al reconstruirla."""
    from pruebas.asignacion_aportes_case import candidate, simultaneous
    from pruebas.pause_case import expire_review
    from pruebas.revision_aportes_case import no_closure, receive, reserve
    from pruebas.validacion_aportes_case import CASES
    from servidor.administracion.estado import preview
    from servidor.agentes import mercado, relevo
    from servidor.investigacion import asignacion_aportes as reviews, ayuda, validacion_aportes as forms
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.grafo import depend, reopen, snapshot
    from servidor.investigacion.history import record_version
    from servidor.investigacion.queue import accept_delivery, claim, finish
    from servidor.investigacion.rondas import propose

    verifier = client()
    verifier.force_login(other)
    excerpts = ("Sede Sur, 2032-02-29. Sala y luz.", "24,50 COP por turno completo de 2,5 horas.")
    key, task, reader, tracking = receive(admin, CASES[1][1], CASES[1][3], " ".join(excerpts))
    grant_control(other, key, "ayuda", "pausas")
    rows = timeline(key)
    panel = f"/gestion/p/{key}/"
    endpoint = panel + "ayuda/H997/"
    events = {q: n["event_id"] for q, n in snapshot(key).nodes.items()}
    who = reserve(key, task, "Iris")
    evidence = dict(response_sequence=task.response_sequence, accepted=True,
                    reason="Comprobé el turno.", consumers=["P31"], excerpts=excerpts)
    lease = rows.last()
    expiry = lease.data["expires_at"]
    check.assertEqual((task.request_id, task.question_id, task.skill), ("H04", "P17", "cost_analysis"))
    with transaction.atomic():
        review_during_translation(verifier, key, expiry, who, evidence)
        transaction.set_rollback(True)
    expire_review(verifier, other, key, task, who, evidence, expiry)
    resumed = rows.last()
    with check.assertRaises(PermissionDenied):
        ayuda.verify(key, "H04", **who, **evidence, now=expiry)
    check.assertEqual(rows.last(), resumed)
    successor = candidate(task, "Nara")
    replacement = reviews.assign(key, task, candidates=[successor], now=expiry)
    with check.assertRaises(PermissionDenied):
        ayuda.verify(key, "H04", **who, **evidence, now=expiry)
    who = dict(reviewer=successor, reservation_id=str(replacement.pk), now=expiry)
    with check.assertRaises(ValueError):
        ayuda.verify(key, "H04", **who, **evidence, targets={"P31": events["P23"]})
    public = ayuda.verify(key, "H04", **who, **evidence, targets={"P31": events["P31"]})
    check.assertEqual(ayuda.availability(key)["P31"]["missing"], ["P30"])
    with transaction.atomic():
        # El mismo código ya no describe el descuento de la versión anterior.
        replacement = record_version(project_id=key, question_id="P30", event_id=uuid4().hex, version=2,
                                     text="¿Qué seguro se exige?", author_id="Sol", origin="Ensayo",
                                     reason="Otro requisito", rule_id="muestra", rule_version=1)
        reopen(key, user=admin, previous_event=events["P30"], event_id=replacement.pk, reason="Seguro")
        for lang in ("es", "en"):
            updated = card(verifier, panel, "H04", lang)
            check.assertIn("P30 · ¿Qué seguro se exige?", str(updated))
            check.assertNotIn("confirmar el descuento", str(updated))
            check.assertNotIn("confirm the discount", str(updated))
        transaction.set_rollback(True)
    call = ayuda.request_help(key, events["P17"], request_id="H997", actor_id="Vega", category="datos",
                              attempts="Consulta interna", need="AnexoPrivado", action="Aportar", responsible="Sede")
    answer = ayuda.respond_private(key, "H997", user=admin, expected=call.sequence, request_uid=str(call.pk),
                                   token=str(uuid4()), response="AnexoPrivado de la sede, válido en 2032")
    pending, _ = ayuda.tree_availability(snapshot(key), {})
    check.assertFalse(any(r["requests"] for r in pending.values()))
    check.assertEqual(pending["P23"]["missing"], ["P17"])
    check.assertCountEqual(pending["P31"]["missing"], ["P17", "P30"])
    validate = dict(actions(card(verifier, panel))["accept"], action="accept", reason="CotejoPrivado",
                    excerpt=["AnexoPrivado", "válido en 2032"])
    with transaction.atomic():
        added = depend(key, consumer="P30", prerequisite="P17", actor_id="Sol", reason="Otro uso")
        check.assertEqual(submit(verifier, endpoint, dict(validate, consumers=["P30"])).status_code, 400)
        check.assertEqual(rows.last(), added)
        transaction.set_rollback(True)
    check.assertEqual(submit(verifier, endpoint, validate).status_code, 302)
    accepted = rows.last()
    check.assertEqual(accepted.data["uses"], {})

    def authorize():
        return dict(actions(card(verifier, panel))["extend"], action="extend",
                    consumers=["P23"], reason="AmpliaciónPrivada")

    first = authorize()
    check.assertEqual(first["target_P23"], events["P23"])
    with patch.dict(forms._FORMS):
        del forms._FORMS[call.data["form_id"]]
        check.assertEqual(submit(verifier, endpoint, first).status_code, 400)
        check.assertEqual(rows.last(), accepted)
        check.assertFalse(ayuda.availability(key)["P23"]["ready"])
    with editing(key) as locked:
        # No vale un permiso que se anticipó al enlace ni uno que mezcla dos versiones.
        for uses in ({"P30": events["P30"]}, {"P23": events["P23"], "P31": events["P30"]}):
            append(locked, events["P17"], kind="help.use", actor_id=accepted.actor_id, reason="Cruce",
                   data=dict(request_id="H997", accepted=accepted.sequence, uses=uses))
        depend(key, consumer="P30", prerequisite="P17", actor_id="Sol", reason="Otro uso")
        check.assertEqual(ayuda.requests(key)["H997"]["grants"], [])
        check.assertEqual(ayuda.availability(key)["P30"]["missing"], ["P17"])
        transaction.set_rollback(True)

    def work(q, delivery=None):
        return accept_delivery(agent_id="Sol", delivery_id=delivery or q, event_id=snapshot(key).nodes[q]["event_id"],
                               content="Comprobar el dato", tokens=2).task_id

    annual, comparison = work("P23"), work("P31")
    for job in (annual, comparison):
        with check.assertRaises(PermissionDenied):
            claim(job, worker_id="Uno")
    for _ in range(2):
        check.assertEqual(submit(verifier, endpoint, first).status_code, 302)
    grant = rows.get(kind="help.use")
    leases = simultaneous(lambda worker: claim(annual, worker_id=worker), ("Uno", "Dos"))
    winner, = [lease for lease in leases if lease]
    basis = rows.get(kind="queue.inputs")
    check.assertEqual(basis.data["inputs"], {"P17": events["P17"]})
    check.assertEqual(basis.data["task_id"], str(annual))
    check.assertNotIn(str(winner.lease_id), str(basis.data))
    check.assertEqual(reader.get(f"/p/{key}/?corte={basis.sequence}").status_code, 404)
    check.assertTrue(ayuda.availability(key, until=basis.sequence)["P23"]["ready"])
    for _ in range(2):
        check.assertEqual(finish(annual, worker_id=winner.worker_id, lease_id=winner.lease_id,
                                 result="Anual"), "Anual")
    check.assertIsNone(claim(annual, worker_id="Otro"))
    with check.assertRaises(PermissionDenied):
        claim(comparison, worker_id="Otro")

    def edition(q):
        return record_version(project_id=key, question_id=q, event_id=uuid4().hex, version=2,
                              text=f"¿Qué cubre {q} en 2032?", author_id="Sol", origin="Ensayo",
                              reason="Precisar el año", rule_id="muestra", rule_version=1)

    revised = edition("P23")
    check.assertTrue(ayuda.availability(key)["P23"]["ready"])
    market = dict(actor_id="Sol", task_id="anual", role="check", skill="cost", priority=1,
                  target_version="V4", estimated_minutes=4, estimated_tokens=1, reason="Cálculo anual")
    mercado.publish_task(key, events["P23"], **market)
    session = mercado.Session("Lira", "sesion-anual", frozenset({"cost"}), 10, 100)
    slot = mercado.reserve_task(key, session=session, task_id="anual", task_version="t1",
                                role="check", slot_id="slot_1")
    check.assertEqual(preview(key, user=admin)["expected"]["market"]["participants"], 1)
    change = dict(previous_event=events["P23"], event_id=revised.pk, reason="Precisar el periodo")
    with check.assertRaises(PermissionDenied):
        reopen(key, user=staff, **change)
    with check.assertRaises(ValueError):
        reopen(key, user=admin, **dict(change, previous_event=events["P31"]))
    stale = claim(work("P23", "pendiente-v1"), worker_id="Nube")
    published = reopen(key, user=admin, **change)
    with check.assertRaises(PermissionDenied):
        finish(stale.pk, worker_id=stale.worker_id, lease_id=stale.lease_id, result="Versión sustituida")
    check.assertEqual(finish(annual, worker_id=winner.worker_id, lease_id=winner.lease_id,
                             result="Anual"), "Anual")
    check.assertEqual(snapshot(key, until=published.sequence - 1).nodes["P23"]["event_id"], events["P23"])
    check.assertEqual(mercado.recommendations(key, session=session), [])
    planned = preview(key, user=admin)["expected"]
    check.assertNotIn(str(stale.pk), planned["task_ids"])
    check.assertNotIn(stale.worker_id, planned["worker_ids"])
    check.assertEqual(planned["market"]["participants"], 0)
    check.assertEqual([q["version"] for q in planned["questions"] if q["question_id"] == "P23"], [2])
    with check.assertRaises(mercado.Rejected):
        mercado.renew_reservation(key, session=session, reservation_id=slot["reservation_id"],
                                  presence="working", progress="Otro periodo")
    with check.assertRaises(ValueError):
        propose(key, events["P23"], actor_id="Sol", proposal=dict(
            general_objective="Anterior", specific_objectives=["Calcular"], assumptions=[], sources=["Tarifa"]))
    check.assertEqual(submit(verifier, endpoint, first).status_code, 400)
    with check.assertRaises(ValueError):
        ayuda.extend_private(key, "H997", user=other, expected=call.sequence, request_uid=str(call.pk),
                             response_uid=str(answer.pk), consumers=["P23"], reason=first["reason"])
    second = authorize()
    check.assertEqual(second["target_P23"], revised.pk)
    for target in ("", events["P23"], events["P31"], [revised.pk, events["P23"]]):
        check.assertEqual(submit(verifier, endpoint, dict(second, target_P23=target)).status_code, 400)
    check.assertEqual(rows.last(), published)
    check.assertEqual(submit(verifier, endpoint, second).status_code, 302)
    another = rows.last()
    check.assertEqual(another.data["uses"], {"P23": revised.pk})
    check.assertEqual(mercado.recommendations(key, session=session), [])
    connection.close()
    case = ayuda.requests(key)["H997"]
    check.assertEqual(case["grants"], [grant, another])
    check.assertEqual(case["accepted"], accepted)
    check.assertEqual(case["responses"][answer.sequence], answer)
    for event, ready in ((public, False), (accepted, False), (grant, True), (published, False), (another, True)):
        view = ayuda.availability(key, until=event.sequence)
        check.assertEqual(view["P23"]["ready"], ready)
        check.assertEqual(view["P31"]["missing"], ["P30"])
    no_closure(key)

    def check_history():
        for lang, before, after in (("es", "Espera a P17", "Insumos disponibles"),
                                    ("en", "Waiting for P17", "All inputs available")):
            history = card(verifier, panel, lang=lang)
            for q in ("P23 v1", "P23 v2", "AnexoPrivado", "CotejoPrivado", "AmpliaciónPrivada"):
                check.assertIn(q, str(history))
            link, = elements(history, "a", href=f"?desde={published.sequence}&hasta={another.sequence}#observatorio")
            page = verifier.get(panel + dict(link.attributes)["href"], HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual(page.status_code, 200)
            diff, = elements(parse_html(page.content.decode()), id="availability")
            annual_row, alternatives = elements(diff, "div", **{"class": "branch-inputs"})
            check.assertIn("P23", str(annual_row))
            check.assertLess(str(annual_row).index(before), str(annual_row).index(after))
            check.assertEqual(str(alternatives).count("P30"), 2)
            pages = [str(diff)]
            for path in (tracking, f"/p/{key}/?pregunta=P23"):
                response = reader.get(path, HTTP_ACCEPT_LANGUAGE=lang)
                check.assertEqual(response.status_code, 200)
                pages.append(response.content.decode())
            for private in ("H997", "H998", "Anexo actualizado", "AnexoPrivado", "CotejoPrivado", "AmpliaciónPrivada",
                            slot["reservation_id"], str(annual), str(winner.lease_id), basis.data["lease_hash"], who["reservation_id"]):
                check.assertNotIn(private, "".join(pages))

    check_history()
    # La versión de P23 se mantiene, pero cambia la de su insumo P17.
    pending = claim(work("P23", "pendiente-v2"), worker_id="Nube")
    mercado.publish_task(key, revised.pk, previous_version="t1", **market)
    choice = dict(session=session, task_id="anual", task_version="t2", role="check", slot_id="slot_1")
    original = mercado.reserve_task(key, **choice)
    renewal = dict(session=session, reservation_id=original["reservation_id"], presence="working")
    work_v1, delivery, receipt, link = reserved_work(key, revised.pk, session, original, 2032,
                                                    [public.data["source_id"]])
    renewed = mercado.renew_reservation(key, **renewal, progress="tarifa2032")
    plan = preview(key, user=admin)["expected"]
    check.assertIn(str(work_v1.pk), plan["task_ids"])
    check.assertIn(str(pending.pk), plan["reserved_task_ids"])
    check.assertIn(pending.worker_id, plan["worker_ids"])
    origin = edition("P17")
    reopen(key, user=admin, previous_event=events["P17"], event_id=origin.pk, reason="Nueva tarifa")
    check.assertEqual(ayuda.availability(key)["P23"]["missing"], ["P17"])
    check.assertCountEqual(ayuda.availability(key)["P31"]["missing"], ["P17", "P30"])
    check.assertEqual(actions(card(verifier, panel)), {})
    archived = conflict(verifier, endpoint, dict(second, reason="Uso tardío"), "quedó archivada", kept=False)
    check.assertNotIn("Tiempo de espera", str(archived))
    check.assertNotIn("Debe actuar ahora", str(archived))
    check.assertFalse(actions(archived))
    check.assertTrue(ayuda.availability(key, until=another.sequence)["P23"]["ready"])
    attempt = dict(worker_id=pending.worker_id, lease_id=pending.lease_id, result="Con la tarifa anterior")
    with check.assertRaises(PermissionDenied):
        finish(pending.pk, **attempt)
    # Una segunda validación vuelve a habilitar la misma rama, sin revivir su reserva anterior.
    current = ayuda.request_help(key, origin.pk, request_id="H998", actor_id="Vega", category="datos",
                                 attempts="Catálogo", need="Anexo actualizado", action="Aportar", responsible="Sede")
    ayuda.respond_private(key, "H998", user=admin, expected=current.sequence, request_uid=str(current.pk),
                          token=str(uuid4()), response="Anexo actualizado de la sede en 2033")
    fresh = dict(actions(card(verifier, panel, "H998"))["accept"], action="accept", reason="Otra tarifa",
                 excerpt=["Anexo actualizado", "sede en 2033"], consumers=["P23", "P31"])
    check.assertEqual(submit(verifier, panel + "ayuda/H998/", fresh).status_code, 302)
    connection.close()
    check.assertTrue(ayuda.availability(key)["P23"]["ready"])
    check.assertEqual(ayuda.availability(key)["P31"]["missing"], ["P30"])
    # La validación posterior no reescribe el expediente de la primera P17.
    cases = ayuda.requests(key)
    kept, updated = cases["H997"], cases["H998"]
    check.assertEqual((kept["request"], kept["accepted"], kept["grants"]), (call, accepted, [grant, another]))
    check.assertEqual(kept["request"].event_id, events["P17"])
    check.assertEqual(kept["responses"][answer.sequence], answer)
    check.assertEqual([g.data["uses"] for g in kept["grants"]], [{"P23": events["P23"]}, {"P23": revised.pk}])
    check.assertEqual((updated["request"].event_id, updated["grants"]), (origin.pk, []))
    check.assertEqual(updated["accepted"].data["uses"]["P23"], revised.pk)
    earlier, = ayuda.private_cases(key, user=other, until=another.sequence)
    check.assertEqual((earlier["accepted"], earlier["grants"]), (accepted, [grant, another]))
    for seq in (another.sequence, updated["accepted"].sequence):
        check.assertEqual(reader.get(f"/p/{key}/?corte={seq}").status_code, 404)
    check_history()
    with check.assertRaises(PermissionDenied):
        finish(pending.pk, **attempt)
    pending.refresh_from_db()
    check.assertIsNone(pending.result)
    plan = preview(key, user=admin)["expected"]
    check.assertEqual(plan["market"]["participants"], 0)
    check.assertNotIn(str(work_v1.pk), plan["task_ids"])
    check.assertIn(str(pending.pk), plan["task_ids"])
    check.assertNotIn(str(pending.pk), plan["reserved_task_ids"])
    check.assertNotIn(pending.worker_id, plan["worker_ids"])
    # La entrega previa se conserva sin que se pueda tratar como un cálculo con la nueva tarifa.
    before = rows.last()
    check.assertEqual(relevo.submit_delivery(key, session=session, delivery=delivery), receipt)
    with check.assertRaises(PermissionDenied):
        claim(work_v1.pk, worker_id="Nara")
    work_v1.refresh_from_db()
    check.assertIsNone(work_v1.lease_id)
    check.assertEqual(rows.last(), before)
    with check.assertRaises(mercado.Rejected):
        mercado.renew_reservation(key, **renewal, progress="tarifa2032")
    with check.assertRaises(mercado.Rejected):
        mercado.reserve_task(key, **choice)
    available, = mercado.recommendations(key, session=session)
    check.assertEqual(available["previous_reservation_id"], original["reservation_id"])
    new_slot = mercado.reserve_task(key, **choice, previous_reservation_id=available["previous_reservation_id"],
                                   now=renewed["at"] + 1)
    check.assertNotEqual(new_slot["reservation_id"], original["reservation_id"])
    # Al vencer la plaza original tampoco deben reaparecer sus referencias en el relevo.
    for instant in (new_slot["at"], renewed["expires_at"]):
        check.assertIsNone(relevo.handoff(key, session=session, reservation_id=new_slot["reservation_id"],
                                          now=instant))
    with check.assertRaises(PermissionError):
        finish(pending.pk, **attempt, now=pending.expires_at)
    successor = claim(pending.pk, worker_id="Nara", now=pending.expires_at)
    check.assertNotEqual(successor.lease_id, pending.lease_id)
    check.assertEqual(rows.last().data["inputs"], {"P17": origin.pk})
    with check.assertRaises(PermissionError):
        finish(pending.pk, **attempt, now=successor.claimed_at)
    compare_handoffs(key, revised.pk, link, receipt, choice, new_slot["expires_at"])
    no_closure(key)
    print("P23 · 2 versiones · 1 resultado · P31 espera P30")


def exercise():
    from django.contrib.auth import get_user_model
    from servidor.administracion.estado import apply_change, preview
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.models import PublicSource
    from servidor.administracion.proyectos import activate
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.grafo import merge
    from servidor.investigacion.navegacion import navigation

    owner, admin = administrator()
    other = get_user_model().objects.create_superuser(username="auditoria", password=None)
    staff = get_user_model().objects.create_user(username="DelegadoPrivado", is_staff=True)
    verifier, ordinary, guest = client(), client(), client()
    verifier.force_login(other)
    ordinary.force_login(staff)
    project = activate(user=admin, question="¿Cómo comparar tarifas de sala?")
    grant_control(other, project.pk, "ayuda", "pausas")
    key = project.pk
    events = {c["question_id"]: c["event_id"] for c in split_example(project).data["children"]}
    event = events["P17"]
    shared(project)
    records = timeline(key)
    path = f"/p/{key}/"
    panel = f"/gestion/p/{key}/"
    endpoint = panel + "ayuda/H997/"
    public_url = path + f"ayuda/H997/{event}/"

    def toggle():
        plan = preview(key, user=admin)
        apply_change(key, user=admin, action=plan["action"], expected_sequence=plan["sequence"],
                     expected_fingerprint=plan["fingerprint"], reason="Ensayo de pausa")

    spec = dict(actor_id="Vega", category="datos", attempts="Directorio", need="Tarifa vigente",
                action="Solicitar la tarifa", responsible="Secretaría")
    call = ayuda.request_help(key, event, request_id="H04", public=True, **spec)
    with transaction.atomic():
        forecast_during_translation(owner, records, call, events["P23"])
        transaction.set_rollback(True)
    with transaction.atomic():
        two_tabs(other, panel, records, "H04")
        transaction.set_rollback(True)
    source = submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                           citation="https://oficina.example/tarifa.pdf", passage="Tarifa general de ensayo")
    # La recepción pública en pausa conserva el comprobante. La búsqueda y la reserva esperan.
    toggle()
    offers = []

    def pool(task):
        offers.append(task)
        return (), frozenset()

    public_data = dict(source_id=str(source.pk), review_pool=pool, answers=dict(
        origin="Oficina pública", validity="2029", information="10 EUR por hora"))
    public = ayuda.respond(key, "H04", **public_data)
    check.assertEqual(ayuda.respond(key, "H04", retry_only=True, **public_data), public)
    check.assertEqual(offers, [])
    task, = reviews.pending_tasks(key)
    with check.assertRaises(PermissionDenied):
        reviews.assign(key, task, candidates=[])
    check.assertEqual(records.last(), public)
    paused_public = card(owner, panel, "H04")
    check.assertEqual(actions(paused_public), {})
    check.assertNotIn("busca un revisor independiente", str(paused_public))
    toggle()
    check.assertEqual(reviews.pending_tasks(key), [task])
    baseline = ayuda.verify(key, "H04", actor_id="Iris", response_sequence=public.sequence,
                            accepted=True, reason="Cotización completa.", consumers=["P23"])

    def state(cut=None):
        page = navigation(project, dict(pregunta="P23", corte=str(cut) if cut else ""))
        return page["selected"]["missing"]

    check.assertEqual(state(), [])
    check.assertCountEqual(ayuda.availability(key)["P31"]["missing"], ["P17", "P30"])
    private = dict(spec, actor_id="AutorPrivado", attempts="ConsultaPrivada", need="TarifaPrivada",
                   responsible="ResponsablePrivado", action="AccionPrivada")
    original = ayuda.request_help(key, event, request_id="H997", **private)
    with transaction.atomic():
        forecast_during_translation(owner, records, original, events["P23"])
        transaction.set_rollback(True)
    with transaction.atomic():
        same_action_tabs(other, private)
        transaction.set_rollback(True)
    with transaction.atomic():
        ayuda.request_help(key, event, request_id="H996", **dict(private, need="Otro turno"))
        two_tabs(other, panel, records, "H997")
        transaction.set_rollback(True)
    with transaction.atomic():
        ayuda.request_help(key, event, request_id="H996", **dict(private, need="Otro turno"))
        version_during_translation(other, panel, records, project, private)
        transaction.set_rollback(True)
    repeat = ayuda.request_help(key, event, request_id="H998", public=True, **private)
    check.assertEqual(repeat.pk, original.pk)
    check.assertFalse(repeat.data["public"])
    check.assertEqual(state(), ["P17"])
    check.assertEqual(state(baseline.sequence), [])
    # El selector permite regresar al último movimiento público sin
    # atribuirle la disponibilidad posterior a la solicitud privada.
    for cut in ("", str(baseline.sequence), ""):
        page = guest.get(path, {"pregunta": "P23", "corte": cut}).content.decode()
        check.assertEqual("Disponibilidad en vivo" in page, not cut)
        check.assertEqual(f'<option value="{baseline.sequence}" selected' in page, bool(cut))
        check.assertNotIn("H997", page)
    check.assertEqual(guest.get(panel).status_code, 403)
    check.assertEqual(ordinary.get(panel).status_code, 403)
    for visitor in (owner, guest):
        check.assertEqual(visitor.get(public_url).status_code, 404)
        visitor.get(path)
        check.assertEqual(submit(visitor, public_url).status_code, 404)
    check.assertEqual(owner.post(endpoint, {}).status_code, 403)
    control = owner.get(panel)
    check.assertIn("no-store", control.headers["Cache-Control"])
    check.assertIn("ResponsablePrivado", control.content.decode())
    waiting = check_waiting(owner, panel, original, path, source)
    initial = actions(waiting)
    check.assertCountEqual(initial, ["answer", "delegate", "decline", "detail", "alternatives"])
    with editing(key) as locked:
        append(locked, event, kind="help.management", actor_id="Prueba", reason="Acción futura",
               data=dict(request_id="H997", action="unknown", responsible="Otro"))
        unknown = str(card(owner, panel))
        check.assertIn("Acción no reconocida", unknown)
        check.assertIn("ResponsablePrivado", unknown)
        check.assertNotIn("Alternativas solicitadas", unknown)
        transaction.set_rollback(True)
    token = initial["answer"]["token"]
    payload = dict(action="answer", sequence=original.sequence, request_uid=str(original.pk), token=token,
                   revision=original.sequence,
                   response="RespuestaPrivada <prueba>", actor_id="AdministradorFalso")
    ordinary.get(path)
    check.assertEqual(submit(ordinary, endpoint, payload).status_code, 403)
    check.assertEqual(submit(owner, panel + "ayuda/H04/", payload).status_code, 403)
    check.assertEqual(submit(owner, endpoint, dict(payload, sequence=1)).status_code, 400)

    check.assertIn(f'name="request_uid" value="{original.pk}"', control.content.decode())
    check.assertEqual(submit(owner, endpoint, dict(payload, request_uid=str(uuid4()))).status_code, 400)

    delegation = dict(payload, action="delegate", revision=original.sequence,
                      responsible=staff.username, reason="ConsultaPrivada")
    for change in (dict(responsible="  "), dict(reason=" "), dict(action=["decline", "delegate"])):
        check.assertEqual(submit(owner, endpoint, dict(delegation, **change)).status_code, 400)
    toggle()
    check.assertEqual(actions(card(owner, panel)), {})
    check.assertEqual(submit(owner, endpoint, delegation).status_code, 403)
    check.assertEqual(submit(owner, endpoint, payload).status_code, 403)
    toggle()
    check.assertEqual(submit(owner, endpoint, delegation).url, panel + "#ayuda-H997")
    check.assertEqual(ordinary.get(panel).status_code, 403)
    check.assertEqual(submit(ordinary, endpoint, delegation).status_code, 403)
    check.assertIn("DelegadoPrivado", owner.get(panel).content.decode())
    check.assertIn("Request alternatives", verifier.get(panel, HTTP_ACCEPT_LANGUAGE="en").content.decode())
    newer = records.last()
    detail = dict(initial["detail"], action="detail", reason="Revisar <detalle> & fecha.")
    recovered = conflict(verifier, endpoint + "?consumo=mes", detail, "Delegada", "DelegadoPrivado")
    check.assertEqual(actions(recovered)["detail"]["revision"], str(newer.sequence))
    check.assertEqual(records.last(), newer)
    check.assertNotIn("Revisar &lt;detalle&gt;", verifier.get(panel).content.decode())
    for change in (dict(revision=0), dict(revision=newer.sequence + 1), dict(revision=baseline.sequence),
                   dict(reason=["Doble", "Motivo"]), dict(request_uid=str(uuid4()))):
        check.assertEqual(submit(verifier, endpoint, dict(detail, **change)).status_code, 400)
    with transaction.atomic():
        confirmed = dict(actions(recovered)["detail"], action="detail", reason="Motivo revisado.")
        for _ in range(2):
            check.assertEqual(submit(verifier, endpoint, confirmed).status_code, 302)
        check.assertEqual(records.filter(kind="help.management", reason=confirmed["reason"]).count(), 1)
        transaction.set_rollback(True)
    decline = dict(actions(card(owner, panel))["decline"], action="decline", reason="Falta disponibilidad privada.")
    check.assertEqual(submit(ordinary, endpoint, decline).status_code, 403)
    check.assertEqual(submit(owner, endpoint, dict(decline, reason=" ")).status_code, 400)
    for _ in range(2):
        check.assertEqual(submit(owner, endpoint, decline).status_code, 302)
    conflict(owner, endpoint, delegation, "Delegada", "Declinada", "DelegadoPrivado → Sin asignar")
    conflict(verifier, endpoint, dict(decline, reason="Otro motivo"), "Declinada", kept=False)
    check.assertIsNone(ayuda.requests(key)["H997"]["responsible"])
    check_reassignment(owner, panel, endpoint, decline)
    current = conflict(owner, endpoint, payload, "Declinada")
    check.assertEqual(actions(current)["answer"]["token"], token)
    payload.update(actions(current)["answer"])
    for _ in range(2):
        check.assertEqual(submit(owner, endpoint, payload).status_code, 302)
    check.assertEqual(submit(owner, endpoint, dict(payload, response="Otra")).status_code, 400)
    case = ayuda.requests(key)["H997"]
    response, = case["responses"].values()
    check.assertEqual(response.actor_id, f"admin-{admin.pk}")
    check.assertNotIn("source_id", response.data)
    check.assertEqual(state(), ["P17"])
    data = dict(sequence=original.sequence, request_uid=str(original.pk), revision=response.sequence, action="reject",
                reason="InsuficientePrivada", response_uid=str(response.pk),
                response_sequence=response.sequence)
    check.assertEqual(submit(owner, endpoint, data).status_code, 403)
    with check.assertRaises(PermissionDenied):
        ayuda.verify(key, "H997", actor_id="Iris", response_sequence=response.sequence,
                     accepted=True, reason="Supuesto", consumers=["P23"])
    page = verifier.get(panel).content.decode()
    check.assertIn("RespuestaPrivada &lt;prueba&gt;", page)
    check.assertIn("Validar respuesta", page)
    check.assertIn(f'name="response_uid" value="{response.pk}"', page)
    check.assertNotIn("accept", actions(card(owner, panel)))
    pending = card(verifier, panel)
    check.assertIn("Respuesta recibida, pendiente de validación", str(pending))
    check.assertIn("Sin medición", str(pending))
    check.assertIn("Tokens medidos", str(pending))
    check.assertNotIn("Coste medido", str(pending))
    choices = actions(pending)
    check.assertIn("reject", choices)
    check.assertIn("accept", choices)
    with transaction.atomic():
        response_during_translation(owner, verifier, panel, records, choices)
        transaction.set_rollback(True)
    with transaction.atomic():
        changed = dict(choices["delegate"], action="delegate", responsible="Sede B", reason="Segunda sede.")
        check.assertEqual(submit(owner, endpoint, changed).status_code, 302)
        last = records.last()
        for action in ("accept", "reject"):
            stale = dict(choices[action], action=action, reason="Ficha anterior")
            if action == "accept":
                stale.update(excerpt=["RespuestaPrivada", "<prueba>"], consumers=["P31"])
            conflict(verifier, endpoint, stale, "Delegada", "Sede B")
            check_review_translation(verifier, endpoint, records, stale)
        check.assertEqual(records.last(), last)
        check.assertEqual(ayuda.requests(key)["H997"]["responsible"], "Sede B")
        transaction.set_rollback(True)
    toggle()
    before = records.last()
    paused = card(verifier, panel)
    check.assertIn("Proyecto en pausa", str(paused))
    check.assertEqual(actions(paused), {})
    check.assertNotIn("Debe actuar ahora", str(paused))
    for action in ("accept", "reject", "review", "detail"):
        direct = dict(choices[action], action=action, reason="Decisión en pausa")
        check.assertEqual(submit(verifier, endpoint, direct).status_code, 403)
    check.assertEqual(records.last(), before)
    toggle()
    check.assertEqual(submit(verifier, endpoint, dict(data, reason=" ")).status_code, 400)
    check.assertEqual(submit(verifier, endpoint, dict(data, request_uid=str(uuid4()))).status_code, 400)
    check.assertEqual(submit(verifier, endpoint, dict(data, response_uid=str(uuid4()))).status_code, 400)
    check.assertEqual(submit(verifier, endpoint, {k: v for k, v in data.items() if k != "revision"}).status_code, 400)
    for _ in range(2):
        check.assertEqual(submit(verifier, endpoint, dict(data, consumers=["P23"])).status_code, 302)
    check.assertEqual(records.filter(kind="help.review", reason=data["reason"]).count(), 1)
    check.assertEqual(records.last().data["uses"], {})
    rejected = records.last()
    conflict(verifier, endpoint, dict(data, reason="Motivo descartado"), "Respuesta rechazada", kept=False)
    after = str(card(owner, panel))
    check.assertIn("Respuesta rechazada", after)
    check.assertNotIn("Esperando una respuesta", after)
    check.assertIn("InsuficientePrivada", after)
    check.assertIn("Response rejected", str(card(verifier, panel, lang="en")))
    check.assertEqual(state(), ["P17"])
    next_answer = dict(actions(card(owner, panel))["answer"], action="answer",
                       response="CompletaPrivada · Oficina A · Vigente en 2030")
    check.assertEqual(submit(owner, endpoint, next_answer).status_code, 302)
    complete = records.last()
    check.assertIn('data-status="pending"', str(card(verifier, panel)))
    valid = dict(actions(card(verifier, panel))["accept"], action="accept", reason="VerificacionPrivada",
                 excerpt=["Oficina A", "Vigente en 2030"], consumers=[])
    premature = dict(valid, action="extend", consumers=["P23"])
    check.assertEqual(submit(verifier, endpoint, premature).status_code, 400)
    check.assertEqual(records.last(), complete)
    check.assertEqual(submit(owner, endpoint, dict(valid, consumers=["P23"])).status_code, 403)
    check.assertEqual(state(), ["P17"])
    check.assertEqual(submit(verifier, endpoint, dict(valid, consumers=["P30"])).status_code, 400)
    for change in (dict(revision=original.sequence), dict(excerpt=[]), dict(excerpt=["Oficina A"]),
                   dict(excerpt=["Oficina A", "2031"]), dict(excerpt=[*valid["excerpt"], "2030"])):
        check.assertEqual(submit(verifier, endpoint, dict(valid, **change)).status_code, 400)
    check.assertEqual(records.last(), complete)
    for _ in range(2):
        check.assertEqual(submit(verifier, endpoint, valid).status_code, 302)
    check.assertEqual(records.filter(kind="help.review", reason=valid["reason"]).count(), 1)
    accepted = records.last()
    check.assertEqual([entry["excerpt"] for entry in accepted.data["checks"]], valid["excerpt"])
    check.assertEqual(accepted.data["revision"], complete.sequence)
    # P23 ya contaba con la cotización pública. P31 todavía necesita un uso.
    check.assertEqual(state(), [])
    check.assertCountEqual(ayuda.availability(key)["P31"]["missing"], ["P17", "P30"])
    check.assertIn("Autorizar usos", verifier.get(panel).content.decode())
    extra = dict(actions(card(verifier, panel))["extend"], action="extend", consumers=["P23", "P31"],
                 reason="UsosPrivados")
    with transaction.atomic():
        single = dict(extra, consumers=["P23"])
        for _ in range(2):
            check.assertEqual(submit(verifier, endpoint, single).status_code, 302)
        conflict(verifier, endpoint, dict(extra, consumers=["P31"]), "Usos autorizados")
        check.assertEqual(records.filter(kind="help.use").count(), 1)
        check.assertIn("P17", ayuda.availability(key)["P31"]["missing"])
        current = dict(actions(card(verifier, panel))["extend"], action="extend", consumers=["P31"],
                       reason="Ampliación tras comprobar el uso vigente")
        check.assertEqual(submit(verifier, endpoint, current).status_code, 302)
        check.assertEqual(ayuda.availability(key)["P31"]["missing"], ["P30"])
        transaction.set_rollback(True)
    with editing(key) as locked:
        for actor, linked in ((accepted.actor_id, rejected.sequence), (complete.actor_id, accepted.sequence),
                              (original.actor_id, accepted.sequence)):
            append(locked, event, kind="help.use", actor_id=actor, reason="Cruce de prueba",
                   data=dict(request_id="H997", accepted=linked, uses={"P31": events["P31"]}))
        check.assertEqual(ayuda.requests(key)["H997"]["grants"], [])
        check.assertIn("P17", ayuda.availability(key)["P31"]["missing"])
        transaction.set_rollback(True)
    call = ayuda.requests(key)["H04"]["request"]
    public_extra = dict(extra, request_uid=str(call.pk), sequence=call.sequence,
                        response_uid=str(public.pk), consumers=["P31"])
    check.assertEqual(submit(verifier, panel + "ayuda/H04/", public_extra).status_code, 403)
    check.assertEqual(records.last(), accepted)
    check.assertEqual(submit(owner, endpoint, extra).status_code, 403)
    check.assertEqual(submit(verifier, endpoint, dict(extra, response_sequence=response.sequence)).status_code, 400)
    check.assertEqual(submit(verifier, endpoint, dict(extra, consumers=["P30"])).status_code, 400)
    check.assertEqual(submit(verifier, endpoint, dict(extra, reason=" ")).status_code, 400)
    toggle()
    check.assertEqual(actions(card(verifier, panel)), {})
    check.assertEqual(submit(verifier, endpoint, extra).status_code, 403)
    check.assertFalse(records.filter(kind="help.use").exists())
    toggle()
    for _ in range(2):
        check.assertEqual(submit(verifier, endpoint, extra).status_code, 302)
    check.assertEqual(records.filter(kind="help.use").count(), 1)
    check.assertEqual(records.get(kind="help.use").data["uses"], {q: events[q] for q in ("P23", "P31")})
    finished = card(verifier, panel)
    check.assertEqual(actions(finished), {})
    check.assertIn('data-status="validated"', str(finished))
    for label in ("Usos autorizados", "UsosPrivados", "Insumos disponibles", DISCOUNT, "P30",
                  "2 gestiones · 2 dictámenes · 1 movimiento adicional", "5 movimientos en total"):
        check.assertIn(label, str(finished))
    check.assertNotIn("Tiempo de espera", str(finished))
    check.assertNotIn("Sigue abierta", str(finished))
    connection.close()
    check.assertIn("P17", ayuda.availability(key, until=accepted.sequence)["P31"]["missing"])
    check.assertEqual(state(), [])
    check.assertEqual(ayuda.availability(key)["P31"]["missing"], ["P30"])
    check.assertEqual(ayuda.availability(key, until=complete.sequence)["P23"]["missing"], ["P17"])
    earlier = ayuda.private_cases(key, user=other, until=rejected.sequence)[0]
    check.assertIsNone(earlier["accepted"])
    check.assertEqual(earlier["actions"], ())
    check.assertIsNone(earlier["next_actor"])
    check.assertEqual(earlier["waiting_until"].timestamp(), int(rejected.occurred_at.timestamp()))
    check.assertEqual([row.sequence for row in earlier["history"]],
                      [rejected.sequence, int(payload["revision"]), newer.sequence])
    check.assertEqual((len(earlier["entries"]), len(earlier["assessments"]), earlier["grants"]), (1, 1, []))
    case = ayuda.private_cases(key, user=other)[0]
    check.assertEqual(len(case["responses"]), 2)
    check.assertTrue(case["accepted"])
    check.assertEqual(PublicSource.objects.filter(event_id=event).count(), 1)
    late = dict(payload, token=str(uuid4()), response="Respuesta tardía")
    conflict(owner, endpoint, late, "Usos autorizados", kept=False)
    check.assertEqual(submit(owner, endpoint, dict(late, revision=case["revision"])).status_code, 400)
    private_rows = list(records.filter(kind__startswith="help.", data__request_id="H997"))
    check.assertCountEqual([row.kind for row in private_rows],
                           ["help.request", "help.management", "help.management", "help.response",
                            "help.review", "help.response", "help.review", "help.use"])
    for row in private_rows:
        check.assertEqual(guest.get(path, {"corte": row.sequence}).status_code, 404)
    merge(key, duplicate="P31", target="P23", actor_id="equipo", reason="Misma cuenta anual")
    # La fusión retira P31 de los usos nuevos. El reintento identifica el ya concedido.
    check.assertEqual(submit(verifier, endpoint, extra).status_code, 302)
    conflict(verifier, endpoint, dict(extra, consumers=["P31"], reason="Motivo nuevo"), kept=False)
    check.assertEqual(submit(verifier, endpoint, dict(extra, consumers=["P23", "P30"])).status_code, 400)
    check.assertEqual(records.filter(kind="help.use").count(), 1)
    merged = ayuda.availability(key)
    check.assertNotIn("P31", merged)
    check.assertEqual(merged["P23"]["missing"], ["P30"])
    pages = [guest.get(f"/fuentes/{source.pk}/").content.decode()]
    for view in ("arbol", "mapa", "lista", "red"):
        for filters in ({}, dict(estado="help", historial="todo")):
            response = guest.get(path, dict(vista=view, pregunta="P17", **filters))
            check.assertEqual(response.status_code, 200)
            pages.append(response.content.decode())
    for marker in ("Privada", "Privado", "H997", token, "AdministradorFalso"):
        check.assertNotIn(marker, "".join(pages))
    submit(verifier, "/idioma/", dict(language="en", next=panel))
    english = verifier.get(panel).content.decode()
    check.assertNotIn("Request alternatives", english)
    for label in ("Validation tracking", "Delegated"):
        check.assertIn(label, english)
    print("H997 privada · 2 respuestas · 2 revisiones · sin fuente pública adicional")
    follow_up(owner, admin, other, staff)
    public_receipt(admin, other)
    versioned_uses(admin, other, staff)
    scoped_intervention(admin, verifier, ordinary)


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise()
