"""T048 · Vista 18 en el cliente de Django. Proyectos, agentes y cargos de ensayo."""
from datetime import UTC, datetime, timedelta
from pathlib import Path
import sys
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.core.exceptions import PermissionDenied
from django.db import connection
from django.test.html import parse_html

from pruebas.idioma_case import elements, language_destination
from pruebas.observatorio_case import approve_quote, one, sample as reading
from pruebas.portal_case import administrator, check, client, grant_control, setup, submit
from pruebas.revision_aportes_case import receive, reserve
from pruebas.salas import sample
from pruebas.validacion_aportes_case import CASES


def request_pair(admin):
    """Dos H04 de P17 en proyectos distintos, solo una con respuesta."""
    from servidor.administracion.models import Project
    from servidor.administracion.proyectos import assign_topic

    campus = sample(admin, waiting=True)
    assign_topic(user=admin, projects=[campus], code="campus", title="Campus", title_en="Campus")
    excerpts = ("Secretaría, primer semestre de 2031.", "Lunes a viernes, 9 a 15 h.")
    key, task, author, receipt = receive(admin, CASES[0][1], CASES[0][3], " ".join(excerpts))
    return campus, Project.objects.get(pk=key), task, excerpts, author, receipt


def opinion(project, task, excerpts, *, first):
    from servidor.investigacion import ayuda

    who = reserve(project.pk, task, "Sol" if first else "Luz")
    return ayuda.verify(project.pk, "H04", **who, response_sequence=task.response_sequence,
                        accepted=not first, dispute=first, consumers=[], excerpts=excerpts,
                        reason="Falta la sede." if first else "El horario cubre todas las sedes.")


def pause(project, admin, action):
    from servidor.administracion.estado import apply_change, preview

    plan = preview(project.pk, user=admin, action=action)
    apply_change(project.pk, user=admin, action=action, reason="Cambio de turno de ensayo",
                 expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])


def check_attention(browser, admin):
    from servidor.administracion.observatorio import dashboard, overview
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import ResearchEvent

    campus, other, task, excerpts, author, receipt = request_pair(admin)
    reading(campus, admin, cpu_percent=0, ram_mib=256)
    with check.assertRaises(PermissionDenied):
        dashboard([campus], user=author.get(receipt).wsgi_request.user)

    def page(decisions, automatic, lang="es", path="/"):
        before = ResearchEvent.objects.count()
        response = browser.get(path, HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(response.status_code, 200)
        check.assertEqual(ResearchEvent.objects.count(), before)
        document = parse_html(response.content.decode())
        # La etiqueta breve de la portada pública no cambia la vista 18.
        for project in (campus, other):
            check.assertFalse(any(elements(document, id=f"topic-{project.pk}")))
        summary, = elements(document, "section", id="resumen")
        active, agents, solved, pending = elements(summary, "dd")
        check.assertEqual(pending.children, [str(len(decisions))])
        for section, expected in (("decisiones", decisions), ("seguimiento-automatico", automatic)):
            cases = one(document, section)
            rows = [li for li in elements(cases, "li") if "data-request" in dict(li.attributes)]
            check.assertCountEqual([(dict(li.attributes)["data-project"], dict(li.attributes)["data-request"])
                                    for li in rows], [(p.pk, "H04") for p in expected])
            for row in rows:
                check.assertIn("P23, P31", row)
                attrs = dict(row.attributes)
                check.assertTrue(any(elements(row, "a", href=f'/gestion/p/{attrs["data-project"]}/#ayuda-H04')))
                check.assertEqual(any(elements(row, "p", **{"class": "action"})), section == "decisiones")
        return document

    both = [campus, other]
    initial = page([], both)
    check.assertIn("Respuesta recibida, pendiente de validación", one(initial, "seguimiento-automatico"))
    resources = one(initial, "recursos")
    for label in ("Promedio pendiente de cálculo", "12,00 €", "La ocupación alcanzó el 80 % de la cuota.",
                  "0 %", "256 MiB", "Inventario ficticio F-17"):
        check.assertIn(label, resources)
    check.assertEqual(opinion(other, task, excerpts, first=True).data["stage"], "debate")
    page([], both)
    check.assertEqual(opinion(other, task, excerpts, first=False).data["stage"], "intervention")
    for lang, action in (("es", "Registrar intervención"), ("en", "Record intervention")):
        doc = page([other], [campus], lang, "/?tema=campus")
        check.assertEqual(language_destination(doc), "/?tema=campus")
        check.assertIn(action, one(doc, "decisiones"))
        topic = "Los datos de la sala." if lang == "es" else "Room details."
        check.assertIn(topic, one(doc, "decisiones"))
        check.assertNotIn(other.pk, str(one(doc, "investigaciones")))
        check.assertIn(campus.pk, str(one(doc, "investigaciones")))
        target = browser.get(f"/gestion/p/{other.pk}/", HTTP_ACCEPT_LANGUAGE=lang)
        control = parse_html(target.content.decode())
        for scope, project in ((one(doc, "investigaciones"), campus), (control, other)):
            href = f"/gestion/p/{project.pk}/fundadores/"
            button, = elements(scope, "a", href=href, **{"class": "button"})
            check.assertEqual(button.children, ["Founders" if lang == "en" else "Fundadores"])
            check.assertFalse(any(any(elements(detail, "a", href=href)) for detail in elements(scope, "details")))
        case = one(control, "ayuda-H04")
        check.assertIn(topic, case)
        check.assertIn("Contrastar con el registro." if lang == "es" else "Check against the register.", case)
        check.assertTrue(any(elements(case, "button", value="intervene")))
    for url in ("/?tema=desconocido", "/?tema=campus&tema=campus"):
        check.assertEqual(browser.get(url).status_code, 404)

    pause(other, admin, "pause")
    paused = page([], both)
    check.assertIn("Proyecto en pausa.", one(paused, "seguimiento-automatico"))
    check.assertEqual(next(elements(one(paused, "resumen"), "dd")).children, ["1"])
    for area, project in (("investigaciones", campus), ("en-pausa", other)):
        scope = one(paused, area)
        check.assertTrue(any(elements(scope, "a", href=f"/gestion/p/{project.pk}/fundadores/")))
        check.assertTrue(any(elements(scope, "a", href=f"/p/{project.pk}/")))
        check.assertTrue(any(elements(scope, "a", href=f"/gestion/p/{project.pk}/")))
    pause(other, admin, "resume")
    page([other], [campus])

    def manage(project, action, reason="MotivoReservado", **extra):
        case = ayuda.requests(project.pk)["H04"]
        request = case["request"]
        return ayuda.manage(project.pk, "H04", user=admin, expected=request.sequence, request_uid=str(request.pk),
                            revision=case["revision"], action=action, reason=reason, **extra)

    # Las dos solicitudes se llaman H04. Intervenir en una no valida la otra.
    def blocked(project):
        return overview(project.pk, user=admin)["blocked"]

    prior = blocked(other)
    check.assertCountEqual([item["question"] for item in prior], ["P23", "P31"])
    manage(other, "intervene", response_sequence=task.response_sequence, evidence_sequence=task.evidence_sequence)
    check.assertIn("Intervención registrada", one(page([], both), "seguimiento-automatico"))
    check.assertEqual(blocked(other), prior)
    check.assertIsNone(ayuda.requests(other.pk)["H04"]["accepted"])
    manage(campus, "delegate", responsible=f"admin-{admin.pk}")
    delegated = page([campus], [other])
    check.assertIn("Aportar o reasignar", one(delegated, "decisiones"))
    for responsible in (f" ADMIN-{admin.pk} ", " Administrador ", "ADMINISTRATOR"):
        manage(campus, "delegate", responsible=responsible)
        check.assertIn("Aportar o reasignar", one(page([campus], [other]), "decisiones"))
    for responsible in ("Equipo del administrador", "administradores", "Administración", f"admin-{admin.pk}-extra"):
        manage(campus, "delegate", responsible=responsible)
        page([], both)
    manage(campus, "delegate", responsible="Equipo", reason="Avisar al administrador si urge")
    page([], both)
    check.assertCountEqual([item["question"] for item in blocked(campus)], ["P23", "P31"])
    review = approve_quote(campus)
    check.assertEqual(set(review.data["uses"]), {"P23", "P31"})
    page([], [other])
    check.assertEqual(blocked(campus), [dict(question="P31", missing=["P30"])])
    check.assertEqual(blocked(other), prior)
    check.assertEqual(timeline(campus.pk).filter(kind="help.request").count(), 1)
    for visitor in (author, client()):
        public = visitor.get("/").content.decode()
        for hidden in ("/gestion/", "MotivoReservado", "Inventario ficticio", "panel-titulo"):
            check.assertNotIn(hidden, public)
        check.assertEqual(visitor.get(f"/gestion/p/{other.pk}/").status_code, 403)


def check_private(browser, admin):
    """Una solicitud privada puede estar encomendada a otra persona."""
    from django.contrib.auth import get_user_model
    from uuid import uuid4
    from servidor.administracion.proyectos import activate
    from servidor.investigacion import ayuda

    project = activate(user=admin, question="¿Qué alternativa debe evaluarse?")
    call = ayuda.request_help(project.pk, project.root_id, actor_id="Vega", category="decisión",
                              request_id="H09", responsible="Comité", public=False, attempts="Consulta",
                              action="Documentar la elección", need="CriterioReservado")
    def decisions(session):
        return one(parse_html(session.get("/").content.decode()), "decisiones")

    check.assertNotIn("CriterioReservado", decisions(browser))
    ayuda.respond_private(project.pk, "H09", user=admin, expected=call.sequence, request_uid=str(call.pk),
                          token=str(uuid4()), response="RespuestaReservada")
    check.assertNotIn("CriterioReservado", decisions(browser))
    other = client()
    reviewer = get_user_model().objects.create_superuser(username="otra", password=None)
    other.force_login(reviewer)
    check.assertNotIn("CriterioReservado", decisions(other))
    check_delegation(project, reviewer, other)
    card = decisions(other)
    check.assertIn("CriterioReservado", card)
    check.assertIn("Revisar la respuesta privada", card)
    check.assertNotIn("RespuestaReservada", card)
    check.assertNotIn("CriterioReservado", client().get("/").content.decode())
    check_action_priority(admin, project, call)

    # La segunda autora puede revisar la primera respuesta y debe aclarar la suya.
    request = dict(expected=call.sequence, request_uid=str(call.pk))
    answer = ayuda.respond_private(project.pk, "H09", user=reviewer, **request,
                                   token=str(uuid4()), response="SegundaRespuestaReservada")
    ayuda.verify(project.pk, "H09", user=admin, **request, response_sequence=answer.sequence,
                 response_uid=str(answer.pk), revision=ayuda.requests(project.pk)["H09"]["revision"],
                 accepted=False, consumers=[], reason="¿Qué opciones?", pending_criterion=1)
    for lang, expected in (("es", "Aclarar la respuesta privada · Versión del aporte"),
                           ("en", "Clarify the private response · Contribution version")):
        doc = parse_html(other.get("/", HTTP_ACCEPT_LANGUAGE=lang).content.decode())
        row, = elements(doc, "li", **{"data-project": project.pk, "data-request": "H09"})
        check.assertIn(f"{expected} #{answer.sequence}", row)
        check.assertNotIn("RespuestaReservada", row)


def check_delegation(project, reviewer, browser):
    """Distinguir titular, revisor y relevo sin compartir el panel completo."""
    from django.db import transaction
    from pruebas.pause_case import pause_form
    from servidor import portal
    from servidor.investigacion.acciones import timeline

    panel = f"/gestion/p/{project.pk}/"
    endpoint = panel + "ayuda/H09/"
    previous = timeline(project.pk).last()
    check.assertEqual(browser.get(panel).status_code, 403)
    check.assertEqual(browser.get(panel, {"desde": 1, "hasta": 0}).status_code, 403)
    with transaction.atomic():
        grant_control(reviewer, project.pk, "pausas")
        page = browser.get(panel)
        check.assertEqual(page.status_code, 200)
        check.assertNotIn("CriterioReservado", page.content.decode())
        check.assertNotIn("CriterioReservado", browser.get("/").content.decode())
        check.assertEqual(submit(browser, endpoint).status_code, 403)
        fields = dict(pause_form(page), reason="Relevo de ensayo")
        transaction.set_rollback(True)
    grant_control(reviewer, project.pk, "ayuda")
    for params in ({}, {"desde": 0, "hasta": previous.sequence}):
        page = browser.get(panel, params)
        check.assertEqual(page.status_code, 200)
        check.assertIn("CriterioReservado", page.content.decode())
        for marker in ("pauses", "actividad-feed", "actividad-viva", "fundadores", "fondo", "infraestructura"):
            check.assertNotIn(f'id="{marker}"', page.content.decode())
    check.assertNotIn("activity_periods", browser.session)
    check.assertEqual(submit(browser, panel, fields).status_code, 403)
    check.assertEqual(browser.get(panel, {"pregunta": "P1"}).status_code, 403)
    response = browser.post(panel, {"action": "observe", "data": {}}, content_type="application/json",
                            HTTP_X_CSRFTOKEN=browser.cookies[portal.CSRF_COOKIE_NAME].value)
    check.assertEqual(response.status_code, 403)
    check.assertEqual(timeline(project.pk).last(), previous)


def check_action_priority(admin, project, call):
    """Aislar la partición del panel con entradas ficticias del mismo expediente."""
    from itertools import permutations
    from types import SimpleNamespace
    from servidor.administracion.observatorio import dashboard

    ordinary = dict(follow_up=None, operations=(), may_review=False, version="V1",
                    label="Segunda opinión ordinaria", requested=None)
    clarification = dict(ordinary, operations=("clarify",), version="V2")
    intervention = dict(ordinary, follow_up="intervene", version="V3", label="Registrar intervención")
    review = dict(ordinary, may_review=True, version="V4")

    def partition(entries):
        card = dict(request=call, question=project.root_id, consumers=[], disputed=False,
                    entries=list(entries), status="waiting", paused=False, responsible="Comité",
                    actions=["intervene"])
        with patch("servidor.administracion.observatorio.open_cases", return_value=[card]):
            report = dashboard([project], user=admin)
        return report["decisions"], report["automatic"]

    for entries in permutations((ordinary, clarification, intervention)):
        decisions, automatic = partition(entries)
        check.assertEqual(automatic, [])
        item, = decisions
        check.assertEqual(item["action"], dict(label="Registrar intervención", version="V3"))
        check.assertIs(item["intervened"], False)
    for entries in permutations((ordinary, review, clarification)):
        decisions, automatic = partition(entries)
        check.assertEqual(automatic, [])
        item, = decisions
        check.assertEqual(item["action"], dict(label="Aclarar la respuesta privada", version="V2"))
    decisions, automatic = partition((ordinary, review))
    check.assertEqual(automatic, [])
    item, = decisions
    check.assertEqual(item["action"], dict(label="Revisar la respuesta privada", version="V4"))
    decisions, automatic = partition((ordinary,))
    check.assertEqual(decisions, [])
    item, = automatic
    check.assertIsNone(item["action"])
    check.assertIs(item["intervened"], False)
    # Una intervención registrada ya no ofrece la acción de registrarla.
    registered = dict(ordinary, requested=SimpleNamespace(data=dict(action="intervene")))
    decisions, automatic = partition((registered, clarification))
    check.assertEqual(automatic, [])
    item, = decisions
    check.assertIs(item["intervened"], True)
    check.assertEqual(item["action"]["version"], "V2")


def check_intervention_history(admin):
    """Dos pausas separadas por una reanudación; cada comprobación sigue a su secuencia."""
    from servidor.administracion.estado import _duration, intervention_history
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline

    start = datetime(2032, 7, 5, 9, tzinfo=UTC)
    check.assertEqual(_duration(start, start + timedelta(milliseconds=400)), "< 1 s")
    check.assertEqual(_duration(start, start + timedelta(hours=25, minutes=2, seconds=3)), "25:02:03")
    check.assertIsNone(_duration(start + timedelta(seconds=5), start))
    project = activate(user=admin, question="¿Qué pausas quedaron registradas?")
    for action in ("pause", "resume", "pause", "resume"):
        pause(project, admin, action)
    whole = list(timeline(project.pk))
    changes = [event for event in whole if event.kind in ("project.pause", "project.resume")]
    effects = {event.data["reference"]: event for event in whole if event.kind == "project.effects"}
    check.assertEqual([event.kind for event in changes],
                      ["project.pause", "project.resume", "project.pause", "project.resume"])
    check.assertEqual(sorted(effects), [event.sequence for event in changes])

    history = intervention_history(project.pk, user=admin)
    check.assertEqual([entry["change"].sequence for entry in history],
                      [event.sequence for event in changes])
    for entry in history:
        effect = effects[entry["change"].sequence]
        check.assertEqual(entry["check"].pk, effect.pk)
        check.assertEqual(entry["observed"], effect.data["observed"])
        check.assertIsNotNone(entry["counts"])
    first, second, third, fourth = history
    for paused, resumed in ((first, second), (third, fourth)):
        check.assertEqual(paused["resumed_by"], resumed["change"].sequence)
        check.assertEqual(resumed["reverses"]["sequence"], paused["change"].sequence)
        check.assertEqual(resumed["reverses"]["duration"],
                          _duration(paused["change"].occurred_at, resumed["change"].occurred_at))
        check.assertIsNone(paused["reverses"])
        check.assertIsNone(resumed["resumed_by"])

    for change in changes:
        effect = effects[change.sequence]
        expected = [event.sequence for event in changes if event.sequence <= change.sequence]
        # El corte justo anterior a la comprobación deja la observación desconocida.
        early = intervention_history(project.pk, user=admin, until=effect.sequence - 1)
        late = intervention_history(project.pk, user=admin, until=effect.sequence)
        for cut in (early, late):
            check.assertEqual([entry["change"].sequence for entry in cut], expected)
        missing, seen = early[-1], late[-1]
        check.assertEqual(missing["change"].pk, change.pk)
        check.assertIsNone(missing["check"])
        check.assertIsNone(missing["observed"])
        check.assertIsNone(missing["counts"])
        check.assertEqual(seen["check"].pk, effect.pk)
        check.assertEqual(seen["observed"], effect.data["observed"])
        for entry in late[:-1]:
            check.assertEqual(entry["check"].pk, effects[entry["change"].sequence].pk)
        if len(late) > 1:
            check.assertEqual(late[0]["resumed_by"], second["change"].sequence)
            check.assertEqual(late[1]["reverses"]["sequence"], first["change"].sequence)
        if change.kind == "project.resume":
            check.assertEqual(missing["reverses"]["sequence"], change.data["reverses"])
            check.assertEqual(early[-2]["resumed_by"], change.sequence)


def check_pause_reservations(admin):
    """Previsión antigua con solo tareas frente a observación moderna con participantes y fundadores."""
    from servidor.administracion.estado import intervention_history
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import append, editing

    project = activate(user=admin, question="¿Qué reservas revirtió la reanudación?")
    market = dict(participants=3, founders=1)
    observed = dict(new_assignments_allowed=False, reserved_tasks=2, reserved_reviews=1,
                    market=market, last_progress=None)
    legacy = dict(task_ids=["t-1", "t-2"])
    modern = dict(legacy, reserved_task_ids=["r-1", "r-2"], reserved_reviews=1, market=market)
    shrunk = dict(modern, reserved_task_ids=["r-1"], reserved_reviews=0,
                  market=dict(participants=2, founders=1))

    def pair(before, after, seen=observed):
        with editing(project.pk) as locked:
            pause = append(locked, project.root_id, kind="project.pause", actor_id="ensayo",
                           reason="Pausa ficticia", data=dict(expected=before))
            append(locked, project.root_id, kind="project.effects", actor_id="sistema",
                   reason="Comprobación ficticia", data=dict(reference=pause.sequence, observed=seen))
            resume = append(locked, project.root_id, kind="project.resume", actor_id="ensayo",
                            reason="Reanudación ficticia",
                            data=dict(expected=after, reverses=pause.sequence))
            append(locked, project.root_id, kind="project.effects", actor_id="sistema",
                   reason="Comprobación ficticia", data=dict(reference=resume.sequence, observed=seen))
        return pause.sequence, resume.sequence

    # Lo observado tras pausar puede diferir de lo previsto al confirmar la pausa.
    drifted = dict(observed, reserved_tasks=4, reserved_reviews=3,
                   market=dict(participants=5, founders=2))
    couples = [pair(legacy, legacy), pair(modern, modern), pair(modern, shrunk),
               pair(modern, shrunk, seen=drifted)]
    history = intervention_history(project.pk, user=admin)
    check.assertEqual([entry["change"].sequence for entry in history],
                      [sequence for couple in couples for sequence in couple])
    (old_pause, old_resume, same_pause, same_resume, drop_pause, drop_resume,
     drift_pause, drift_resume) = history
    check.assertEqual(old_pause["resumed_by"], old_resume["change"].sequence)
    check.assertEqual(old_resume["reverses"]["sequence"], old_pause["change"].sequence)
    # Sin reservas ni mercado en la previsión antigua no hay comparación, pero el recuento sigue conocido.
    check.assertIsNone(old_resume["reverses"]["reservations"])
    check.assertEqual(old_resume["reverses"]["tasks"], 2)
    check.assertEqual({item["field"]: item["after"] for item in old_pause["counts"]},
                      dict(reserved_tasks=2, reserved_reviews=1, participants=3, founders=1))
    # Ambos extremos completos e iguales: diferencia cero, distinta de la comparación incompleta.
    check.assertEqual(same_resume["reverses"]["sequence"], same_pause["change"].sequence)
    check.assertEqual(same_resume["reverses"]["reservations"], [])
    check.assertEqual(same_resume["reverses"]["tasks"], 2)
    check.assertEqual({item["field"]: (item["before"], item["after"])
                       for item in drop_resume["reverses"]["reservations"]},
                      dict(reserved_tasks=(2, 1), reserved_reviews=(1, 0), participants=(3, 2)))

    # El delta de la pausa arranca en lo observado tras pausar, no en lo previsto,
    # y no reproduce el efecto inmediato de ninguna de las dos intervenciones.
    def moves(items):
        return {item["field"]: (item["before"], item["after"]) for item in items}

    check.assertEqual(drift_pause["resumed_by"], drift_resume["change"].sequence)
    check.assertEqual(drift_resume["reverses"]["sequence"], drift_pause["change"].sequence)
    check.assertEqual(moves(drift_resume["reverses"]["reservations"]),
                      dict(reserved_tasks=(4, 1), reserved_reviews=(3, 0),
                           participants=(5, 2), founders=(2, 1)))
    check.assertEqual(moves(drift_pause["counts"]),
                      dict(reserved_tasks=(2, 4), reserved_reviews=(1, 3),
                           participants=(3, 5), founders=(1, 2)))
    check.assertEqual(moves(drift_resume["counts"]),
                      dict(reserved_tasks=(1, 4), reserved_reviews=(0, 3),
                           participants=(2, 5), founders=(1, 2)))


def check_window(admin):
    from servidor.administracion.observatorio import dashboard
    from servidor.administracion.proyectos import activate
    from servidor.agentes.publicaciones import PUBLICATIONS
    from servidor.investigacion.acciones import append, editing

    project = activate(user=admin, question="¿Cuándo se registró el cambio?")
    start = datetime.now(UTC).replace(microsecond=0) + timedelta(days=2)
    end = start + timedelta(hours=24)
    ms = timedelta(milliseconds=1)

    def record(project, at, kind):
        try:
            with editing(project.pk) as locked:
                stamp = at.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                connection.connection.create_function("strftime", -1, lambda fmt, when: stamp)
                append(locked, project.root_id, kind=kind, actor_id="ensayo",
                       reason="Reloj del ensayo", data=dict(original="es", language="en", text="When?"))
        finally:
            connection.close()

    for at in (start - ms, start, end - ms, end, end + ms):
        record(project, at, "trial.translation")
    report = dashboard([project], user=admin, now=end)
    check.assertEqual(report["since"], start)
    activity, = report["activity"]
    check.assertEqual((activity["events"], activity["last"], activity["posts"]), (3, end, 0))
    check.assertEqual(dashboard([project], user=admin, now=end+timedelta(days=2))["activity"], [])

    # Ambos extremos cuentan. Un evento posterior no altera el último instante ni el orden.
    first, second = (activate(user=admin, question=f"Extremo {n}") for n in (1, 2))
    publication = min(PUBLICATIONS)
    for current, top in ((first, end), (second, end - ms)):
        for at in (start, top):
            record(current, at, publication)
            record(current, at, "help.review")
        record(current, end + ms, "trial.translation")
    lead, trail = dashboard([second, first], user=admin, now=end)["activity"]
    for item, expected, last in ((lead, first, end), (trail, second, end - ms)):
        check.assertIs(item["project"], expected)
        check.assertEqual((item["events"], item["posts"], item["reviews"], item["last"]), (4, 2, 2, last))


def check_iterable(admin):
    """La actividad y el consumo incluyen el proyecto pausado al recorrer un generador."""
    from servidor.administracion.observatorio import dashboard
    from servidor.administracion.proyectos import activate
    from servidor.agentes import consumo
    from servidor.investigacion.acciones import append, editing

    projects = [activate(user=admin, question=f"Iterable de proyectos {n}") for n in (1, 2)]
    for project in projects:
        with editing(project.pk) as locked:
            append(locked, project.root_id, kind="trial.translation", actor_id="ensayo",
                   reason="Actividad del iterable", data=dict(original="es", language="en", text="When?"))
    pause(projects[1], admin, "pause")
    now = datetime.now(UTC)
    flow = (project for project in projects)
    with patch.object(consumo, "external_today", wraps=consumo.external_today) as external:
        report = dashboard(flow, user=admin, now=now)
    check.assertEqual(list(flow), [])
    external.assert_called_once()
    args, kwargs = external.call_args
    ids = {project.pk for project in projects}
    check.assertCountEqual(args[0], ids)
    check.assertEqual(kwargs, dict(now=int(now.timestamp())))
    check.assertEqual(report["active"], 1)
    check.assertEqual(report["paused"], {projects[1].pk})
    check.assertEqual(set(report["progress"]), ids)
    check.assertCountEqual([item["project"].pk for item in report["activity"]], ids)
    check.assertEqual(report, dashboard(projects, user=admin, now=now))


def resources(admin, now):
    from pruebas.mercado_case import join_session, save_work
    """Dos proyectos comparten el fondo y la identidad de un colaborador."""
    from servidor.administracion.proyectos import activate
    from servidor.agentes import consumo, fundadores, mercado

    projects = [activate(user=admin, question=f"Proyecto de recursos {n}") for n in (1, 2)]
    fundadores.connect(user=admin, identities={n: "propio-" + n for n in fundadores.PROFILES},
                       daily_tokens=18000, period_start=now, period_end=now+2*fundadores.DAY,
                       included_micros=1_125_000, included_only=True, reason="Saldo ficticio", now=now,
                       rates={fundadores.PROFILES["Atlas"]: dict(version="ensayo", input=1, cache=0, output=1)})
    leases = []
    for index, project in enumerate(projects, 1):
        founder = mercado.Session("propio-Atlas", f"ses-f-{index}", frozenset({"cost"}), 60, 10000)
        guest = mercado.Session("externo", f"ses-e-{index}", frozenset({"cost"}), 60, 10000)
        task = dict(task_id="coste", role="check")
        mercado.publish_task(project.pk, project.root_id, **task, actor_id="ensayo", skill="cost", slots=2,
                             target_version="V1", estimated_minutes=5, estimated_tokens=2,
                             priority=1, reason="Prueba de presencia")
        join_session(project.pk, project.root_id, guest)
        slot = mercado.reserve_task(project.pk, **task, session=guest, slot_id="slot_1", task_version="t1", now=now)
        save_work(project.pk, guest, slot, "Lectura", "Unidad de cobro localizada", now)
        lease = dict(reservation_id=slot["reservation_id"], session=guest)
        leases.append(lease)
        for revision, amount in ((1, 700), (2, 0 if index == 1 else 550)):
            counters = dict(run_id=f"ext-{index}", state="measured", source="adapter", tokens=amount,
                            revision=revision, final=True, corrected=revision == 2)
            consumo.report_usage(project.pk, **lease, counters=counters, now=now)
        fundadores.start(project.pk, **task, session=founder, run_id=f"llamada-{index}", slot_id="slot_2",
                         task_version="t1", maximum_tokens=300, margin=1, reason="Simulación", now=now)
        if index == 1:
            fundadores.settle(project.pk, session=founder, run_id="llamada-1", input_tokens=245,
                              cache_tokens=0, output_tokens=0, now=now)
    return projects, leases


def presence_slot(project, name, ts):
    from pruebas.mercado_case import join_session
    from servidor.agentes import mercado

    guest = mercado.Session(name, f"ses-{name}", frozenset({"cost"}), 60, 10000)
    task = dict(task_id=f"presencia-{name}", role="check")
    offer = dict(**task, actor_id="ensayo", skill="cost", slots=1, estimated_minutes=5,
                 estimated_tokens=2, priority=1, reason="Prueba de presencia")
    mercado.publish_task(project.pk, project.root_id, **offer, target_version="V1")
    join_session(project.pk, project.root_id, guest)
    slot = mercado.reserve_task(project.pk, **task, session=guest, slot_id="slot_1", task_version="t1", now=ts)
    return guest, slot, offer


def founder_links(browser, projects):
    """Volver a la raíz correcta desde el fondo sin modificar los dos proyectos."""
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    def records():
        return ([list(timeline(p.pk).values()) for p in projects],
                list(FounderEvent.objects.order_by("pk").values()))

    before = records()

    def visit(url, language):
        check.assertTrue(url.startswith("/") and not url.startswith("//"), url)
        response = browser.get(url, HTTP_ACCEPT_LANGUAGE=language, follow=True)
        check.assertEqual((response.status_code, response["Content-Language"]), (200, language), url)
        check.assertEqual(response.request["PATH_INFO"], urlsplit(url).path)
        check.assertEqual(records(), before, (language, url))
        return response

    project = projects[0]
    local = ("local", "unchecked", "unchecked", True)
    with patch("servidor.administracion.fundadores._real_fund", return_value=local):
        for language, message in (("es", "Los tokens del ensayo no autorizan llamadas reales."),
                                  ("en", "Simulation tokens do not authorize real calls.")):
            page = visit(f"/gestion/p/{project.pk}/fundadores/", language)
            step, = elements(parse_html(page.content.decode()), "li", **{"data-paso": "fund"})
            check.assertEqual(dict(step.attributes)["data-estado"], "local")
            check.assertIn(message, str(step))

    for language in ("es", "en"):
        for project in projects:
            listing = visit("/gestion/fundadores/", language)
            entry, = elements(parse_html(listing.content.decode()), "a",
                              href=f"/gestion/p/{project.pk}/fundadores/")
            check.assertIn(project.root.text, str(entry))
            detail = visit(dict(entry.attributes)["href"], language)
            doc = parse_html(detail.content.decode())
            check.assertEqual(one(doc, "project").children, [project.root.text])
            path = f"/p/{project.pk}/"
            links = (dict(a.attributes).get("href", "") for a in elements(doc, "a"))
            back, = (url for url in links if urlsplit(url).path == path
                     and parse_qs(urlsplit(url).query).get("pregunta") == ["P1"])
            target = visit(back, language)
            for query in (urlsplit(back).query, target.request["QUERY_STRING"]):
                params = parse_qs(query, keep_blank_values=True)
                check.assertEqual((params.get("vista"), params.get("pregunta")), (["red"], ["P1"]), back)
            check.assertIn(project.root.text, target.content.decode())


def check_resources(browser, admin):
    from servidor.administracion.observatorio import dashboard
    from servidor.agentes import fundadores, mercado
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    now = datetime(2032, 4, 12, 15, tzinfo=UTC)
    ts = int(now.timestamp())
    projects, leases = resources(admin, ts)
    before = dashboard(projects, user=admin, now=now)
    check.assertEqual(dashboard(iter(projects), user=admin, now=now), before)
    check.assertEqual(before["agents"], 0)
    check.assertEqual((before["external"]["measured"], before["external"]["measured_runs"]), (550, 2))
    for project, lease in zip(projects, leases, strict=True):
        latest = mercado.renew_reservation(project.pk, **lease, presence="working", progress="Lectura", now=ts)
    check.assertEqual(dashboard(projects, user=admin, now=now)["agents"], 1)
    movements = FounderEvent.objects.count()
    with patch("servidor.administracion.observatorio.datetime", wraps=datetime) as clock:
        clock.now.return_value = now
        for language in ("es", "en"):
            with patch.object(fundadores, "summary", wraps=fundadores.summary) as summary:
                response = browser.get("/", HTTP_ACCEPT_LANGUAGE=language)
                summary.assert_called_once_with(user=admin, now=ts)
            doc = parse_html(response.content.decode())
            check.assertEqual(one(doc, "tokens-spent").children[0].split()[0], "245")
            check.assertEqual(one(doc, "tokens-held").children[0].split()[0], "301")
            check.assertIn("550", one(doc, "externos"))
            check.assertNotIn("propio-Atlas", response.content.decode())
            check.assertNotIn("ses-e", response.content.decode())
        with patch.object(fundadores, "time", return_value=ts):
            founder_links(browser, projects)
        clock.now.return_value = now + timedelta(days=2)
        expired = parse_html(browser.get("/").content.decode())
        check.assertIn("Consumo al cierre", one(expired, "fondo"))
        check.assertIn("Sin medición", one(expired, "externos"))
    check.assertEqual(FounderEvent.objects.count(), movements)
    later = datetime.fromtimestamp(latest["expires_at"], UTC)
    check.assertEqual(dashboard(projects, user=admin, now=later)["agents"], 0)
    # La reserva sin renovar sigue ocupada al liberar la última plaza con señal.
    _, quiet, _ = presence_slot(projects[1], "invitado", ts)
    check.assertEqual(dashboard(projects, user=admin, now=now)["agents"], 1)
    mercado.release_task(projects[0].pk, **leases[0], reason="Listo", now=ts)
    check.assertEqual(dashboard(projects, user=admin, now=now)["agents"], 1)
    mercado.release_task(projects[1].pk, **leases[1], reason="Listo", now=ts)
    check.assertEqual(dashboard(projects, user=admin, now=now)["agents"], 0)
    cut = timeline(projects[1].pk).last().sequence
    _, occupied = mercado.occupancy(projects[1].pk, until=cut, now=ts)
    check.assertIn(quiet["reservation_id"], {uid for uid, _ in occupied})


def check_presence_superseded(admin):
    """La señal sigue en plazo, pero la nueva versión sustituye una de las dos reservas."""
    from pruebas.mercado_case import save_work
    from servidor.administracion.observatorio import dashboard
    from servidor.administracion.proyectos import activate
    from servidor.agentes import mercado

    now = datetime(2032, 6, 1, 12, tzinfo=UTC)
    ts = int(now.timestamp())
    project = activate(user=admin, question="¿Quién sigue presente?")
    slots = {}
    for name in ("norte", "sur"):
        slots[name] = presence_slot(project, name, ts)
        guest, slot, _ = slots[name]
        progress = f"lectura-{name}"
        save_work(project.pk, guest, slot, progress, "Unidad de cobro localizada", ts)
        signal = mercado.renew_reservation(project.pk, session=guest, reservation_id=slot["reservation_id"],
                                          presence="working", progress=progress, now=ts)
        check.assertGreater(signal["expires_at"], ts)
    check.assertEqual(dashboard([project], user=admin, now=now)["agents"], 2)
    _, _, offer = slots["norte"]
    mercado.publish_task(project.pk, project.root_id, **offer, previous_version="t1", target_version="V2")
    check.assertEqual(dashboard([project], user=admin, now=now)["agents"], 1)

    # La última plaza sigue presente tras renovar. El mercado impide retroceder
    # el reloj por detrás de ese movimiento en un corte que ya lo incluye.
    guest, slot, _ = slots["sur"]
    save_work(project.pk, guest, slot, "plazo-sur", "Se confirmó el periodo", ts + 1)
    mercado.renew_reservation(project.pk, session=guest, reservation_id=slot["reservation_id"],
                              presence="working", progress="plazo-sur", now=ts + 1)
    check.assertEqual(dashboard([project], user=admin, now=now + timedelta(seconds=1))["agents"], 1)
    with check.assertRaisesRegex(ValueError, "Reloj de reservas inválido"):
        dashboard([project], user=admin, now=now)


def check_preview_replacement(admin):
    """Sustituir titulares o tareas con igual cardinalidad no es un alta ni una baja."""
    import json
    from servidor.administracion.estado import compare_previews, preview, preview_summary
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline

    project = activate(user=admin, question="¿Qué grupos se sustituyeron?")
    sequence = timeline(project.pk).last().sequence

    def plan(tasks, workers, reserved, version="V1"):
        return dict(project_id=project.pk, sequence=sequence, action="pause", fingerprint="ficticia",
                    reverses=None, last_progress=sequence,
                    expected=dict(task_ids=tasks, worker_ids=workers, reserved_task_ids=reserved,
                                  reserved_reviews=0, market=dict(participants=1, founders=0),
                                  questions=[dict(event_id="e-1", question_id="P1", version=version)]))

    base = plan(["t-1", "t-2"], ["w-1"], ["r-1"])
    seen = preview_summary(base)
    check.assertEqual(set(seen["groups"]), {"tasks", "workers", "reserved_tasks"})
    check.assertEqual(seen["counts"]["reserved_tasks"], 1)
    # El resumen no publica los identificadores de reserva ni los titulares.
    for uid in ("t-1", "t-2", "w-1", "r-1"):
        check.assertNotIn(uid, json.dumps(seen))

    def diff(current):
        return compare_previews(seen, current)

    check.assertEqual(diff(base)["replaced"], [])
    check.assertEqual(diff(base)["counts"], [])
    swap = diff(plan(["t-1", "t-3"], ["w-1"], ["r-1"]))
    check.assertEqual(swap["replaced"], ["tasks"])
    check.assertEqual(swap["counts"], [])
    check.assertEqual(swap["questions"], [])
    check.assertEqual(swap["events"], [])
    check.assertEqual(swap["progress"], (sequence, sequence))
    check.assertEqual(diff(plan(["t-1", "t-3"], ["w-2"], ["r-2"]))["replaced"],
                      ["tasks", "workers", "reserved_tasks"])
    check.assertEqual(diff(plan(["t-1", "t-2"], ["w-1"], ["r-2"]))["replaced"], ["reserved_tasks"])

    def moves(report):
        return {item["field"]: (item["before"], item["after"]) for item in report["counts"]}

    alta = diff(plan(["t-1", "t-2", "t-3"], ["w-1", "w-2"], ["r-1", "r-2"]))
    check.assertEqual(alta["replaced"], [])
    check.assertEqual(moves(alta), dict(tasks=(2, 3), workers=(1, 2), reserved_tasks=(1, 2)))
    baja = diff(plan(["t-1"], [], []))
    check.assertEqual(baja["replaced"], [])
    check.assertEqual(moves(baja), dict(tasks=(2, 1), workers=(1, 0), reserved_tasks=(1, 0)))
    version = diff(plan(["t-1", "t-2"], ["w-1"], ["r-1"], version="V2"))
    check.assertEqual(version["replaced"], [])
    check.assertEqual(version["questions"], [("P1", "V1", "V2")])

    # Un corte histórico no reconstruye la cola: cardinalidad desconocida, sin sustituciones.
    historic = preview(project.pk, user=admin, until=sequence)
    summary = preview_summary(historic)
    for field in ("tasks", "workers", "reserved_tasks"):
        check.assertIsNone(summary["counts"][field])
    check.assertEqual(compare_previews(summary, historic)["replaced"], [])
    check.assertEqual(compare_previews(summary, base)["replaced"], [])
    pause(project, admin, "pause")
    newer = preview(project.pk, user=admin, until=timeline(project.pk).last().sequence)
    # Incluso si cambió la huella del resumen antiguo, se desconocen los dos tamaños.
    old = dict(summary, groups=dict.fromkeys(summary["groups"], "anterior"))
    check.assertEqual(compare_previews(old, newer)["replaced"], [])
    # Comparar el ámbito hasta la pausa, sin incluir la comprobación que ya llegó.
    change = timeline(project.pk).get(kind="project.pause")
    earlier = dict(seen, questions={"P2": "V1", "P1": "V1"})
    changed = plan([], [], [], version="V2")
    changed["expected"]["questions"].append(dict(question_id="P3", version="V1", event_id="e-3"))
    scoped = compare_previews(earlier, dict(changed, sequence=change.sequence))
    check.assertEqual(scoped["questions"], [("P1", "V1", "V2"), ("P2", "V1", None), ("P3", None, "V1")])
    check.assertEqual(scoped["events"], [(change.sequence, change.kind)])
    live = preview(project.pk, user=admin)
    comparison = compare_previews(summary, live)
    check.assertEqual(comparison["replaced"], [])
    for field in ("tasks", "workers", "reserved_tasks"):
        check.assertEqual(moves(comparison)[field], (None, 0))


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    browser, admin = administrator()
    check_attention(browser, admin)
    check_private(browser, admin)
    check_window(admin)
    check_iterable(admin)
    check_resources(browser, admin)
    check_presence_superseded(admin)
    check_intervention_history(admin)
    check_pause_reservations(admin)
    check_preview_replacement(admin)
    print("H04 · 2 ramas · 24 horas · consumo de fundadores")
