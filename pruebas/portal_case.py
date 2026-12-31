"""Peticiones Django de La Horda con credenciales aleatorias y base desechable."""

from html import unescape
import json
from pathlib import Path
import re
import secrets
import sys
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4

from django.conf import settings
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test import Client
from django.test.html import parse_html

from pruebas.history_case import configure
from servidor import portal

check = TestCase()


def _configure(directory, *, engine="sqlite3"):
    configure(engine, directory, additional_apps=[
        *portal.WEB_APPS, "servidor.administracion", "servidor.conocimiento", "servidor.agentes",
        "servidor.integridad",
    ], ROOT_URLCONF="servidor.urls", ALLOWED_HOSTS=["localhost"], SECRET_KEY=secrets.token_urlsafe(48),
              **{k: v for k, v in vars(portal).items() if k.isupper()})


def setup(directory):
    """Preparar el esquema en el proceso que crea el ensayo."""
    _configure(directory)
    call_command("migrate", verbosity=0)
    call_command("makemigrations", check=True, dry_run=True, verbosity=0)


def reconnect(directory, *, read_only=False):
    """Abrir la base de otro proceso sin crear un archivo ni volver a migrar."""
    if not settings.configured:
        _configure(directory)
    if connection.vendor != "sqlite" or connection.connection is not None:
        raise ValueError("La reconexión requiere un proceso de ensayo sin conexión abierta")
    mode = "ro" if read_only else "rw"
    connection.settings_dict["NAME"] = (directory / "history.db").absolute().as_uri() + "?mode=" + mode
    connection.settings_dict["OPTIONS"] = {"transaction_mode": "DEFERRED" if read_only else "IMMEDIATE"}
    connection.ensure_connection()


def client():
    return Client(HTTP_HOST="localhost", enforce_csrf_checks=True)


def grant_control(user, key, *scopes):
    """Asignación en la base desechable, sin sustituir el control real de acceso."""
    from django.contrib.auth.models import Group

    for scope in scopes:
        group, _ = Group.objects.get_or_create(name=f"lahorda:{key}:{scope}")
        user.groups.add(group)


def submit(browser, url, fields=None):
    token = browser.cookies[portal.CSRF_COOKIE_NAME].value
    return browser.post(url, {**(fields or {}), "csrfmiddlewaretoken": token})


def activation_id(response):
    from pruebas.paginacion_case import one

    form = one(parse_html(response.content.decode()), "form", id="activation", action="/nueva/", method="post")
    field = one(form, "input", name="activation_id", type="hidden")
    value = dict(field.attributes)["value"]
    check.assertTrue(value)
    return value


def activation_tab(browser, language):
    tab = client()
    for name in (portal.SESSION_COOKIE_NAME, portal.CSRF_COOKIE_NAME):
        tab.cookies[name] = browser.cookies[name].value
    tab.cookies[portal.LANGUAGE_COOKIE_NAME] = language
    return tab


def administrator():
    from django.contrib.auth import get_user_model

    password = secrets.token_urlsafe(24)
    user = get_user_model().objects.create_superuser(username="admin", password=password)
    browser = client()
    check.assertEqual(browser.get("/entrar/").status_code, 200)
    login = submit(browser, "/entrar/", {"username": user.username, "password": password})
    check.assertEqual((login.status_code, login.url), (302, "/"))
    return browser, user


def simple_activation(browser, fields, language):
    """Dos envíos con una sola pregunta conservan la ficha y su ronda inicial."""
    from servidor.administracion.models import Project
    from servidor.investigacion.models import ResearchEvent
    from servidor.telemetria.models import QuestionEvent

    # Ningún campo añadido al formulario convierte el alta en una simulación.
    extra = dict(fields, simulated_agents="1", start_trial_round="1", version="9", root_id="otra")
    with patch("servidor.investigacion.rondas.trial_proposals", side_effect=AssertionError):
        created = submit(browser, "/nueva/", extra)
        check.assertEqual(created.status_code, 302)
        check.assertEqual(submit(browser, "/nueva/", fields).url, created.url)
    conflict = submit(browser, "/nueva/", dict(fields, question="¿Otra pregunta?"))
    check.assertEqual(conflict.status_code, 409)
    check.assertEqual(conflict["Content-Language"], language)
    check.assertIn("otro contenido" if language == "es" else "different content", conflict.content.decode())
    project = Project.objects.get()
    root = QuestionEvent.objects.get()
    start = ResearchEvent.objects.get()
    check.assertEqual((start.project_id, start.event_id, start.sequence, start.kind),
                      (project.pk, project.root_id, 1, "round.start"))
    check.assertEqual((root.pk, root.project_id, root.question_id, root.version, root.text),
                      (project.root_id, project.pk, "P1", 1, fields["question"]))
    check.assertEqual(created.url, f"/p/{project.pk}/")
    return created, project


def activation():
    from django.contrib.auth import get_user_model
    from django.core.exceptions import PermissionDenied
    from pruebas.asignacion_aportes_case import simultaneous
    from servidor.administracion.configuracion import effective_settings
    from servidor.administracion.models import Project
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.models import ResearchEvent
    from servidor.telemetria.models import QuestionEvent

    guest = client()
    check.assertIn("Aún no hay investigaciones", guest.get("/").content.decode())
    guest.get("/entrar/")
    check.assertEqual(guest.get("/nueva/").status_code, 403)
    forged = {"question": "Otra", "is_superuser": True, "rol": "administrador"}
    check.assertEqual(submit(guest, "/nueva/", forged).status_code, 403)
    staff = get_user_model().objects.create_user(username="visitante", is_staff=True)
    with check.assertRaises(PermissionDenied):
        activate(user=staff, question="Sin permiso")
    browser, admin = administrator()
    details = browser.get("/nueva/")
    check_summary(details, "es", effective_settings())
    attempt = activation_id(details)
    check.assertEqual(browser.post("/nueva/", forged).status_code, 403)
    for invalid in ("", " ", "X" * 2001, "a\0b"):
        failed = submit(browser, "/nueva/", dict(activation_id=attempt, question=invalid))
        check.assertEqual(failed.status_code, 400)
        check.assertEqual(activation_id(failed), attempt)
    for invalid in ({}, dict(activation_id=""), dict(activation_id=attempt + "x"), dict(activation_id=[attempt] * 2)):
        check.assertEqual(submit(browser, "/nueva/", dict(invalid, question="Otra")).status_code, 400)
    with patch.object(Project, "save", side_effect=RuntimeError("corte")):
        with check.assertRaises(RuntimeError):
            activate(user=admin, question="Fallo de creación")
    check.assertFalse(QuestionEvent.objects.exists())
    check.assertFalse(Project.objects.exists())
    question = "¿Cuánto cuesta una hora de uso?"
    fields = dict(question=question, activation_id=attempt)
    other = client()
    other_admin = get_user_model().objects.create_superuser(username="otra")
    other.force_login(other_admin)
    other.get("/nueva/")
    for payload in (fields, dict(fields, language="en")):
        check.assertEqual(submit(other, "/nueva/", payload).status_code, 400)
        check.assertEqual(submit(guest, "/nueva/", payload).status_code, 403)
    with transaction.atomic(), patch.dict(browser.defaults, HTTP_ACCEPT_LANGUAGE="en"):
        english = dict(activation_id=activation_id(browser.get("/nueva/")), question="What is the hourly cost?")
        simple_activation(browser, english, "en")
        transaction.set_rollback(True)
    created, project = simple_activation(browser, fields, "es")
    check.assertEqual(project.settings_snapshot, effective_settings())
    check.assertEqual(project.root.author_id, f"admin-{admin.pk}")
    altered = effective_settings()
    altered["template"]["version"] = 3
    altered["trial"]["no_progress_review_hours"] = 48
    second = dict(activation_id=activation_id(browser.get("/nueva/")), question="Segunda pregunta <script>",
                  context="Solo segundo proyecto", project_id=project.pk, daily_founder_tokens=99, author_id="Otro")

    def send(data):
        return submit(activation_tab(browser, "es"), "/nueva/", data)

    with patch("servidor.administracion.proyectos.effective_settings", return_value=altered):
        two, repeated = simultaneous(send, [second, second])
    check.assertEqual((two.status_code, repeated.status_code), (302, 302))
    check.assertEqual(repeated.url, two.url)
    check.assertNotEqual(created.url, two.url)
    connection.close()
    check.assertEqual(submit(browser, "/nueva/", second).url, two.url)
    check.assertEqual((QuestionEvent.objects.count(), ResearchEvent.objects.count()), (2, 2))
    newer = Project.objects.exclude(pk=project.pk).get()
    check.assertEqual(newer.settings_snapshot, altered)
    check.assertEqual(newer.root.author_id, f"admin-{admin.pk}")
    check.assertEqual(newer.root.question_id, project.root.question_id)
    check.assertEqual(newer.root.project_id, newer.pk)
    check.assertEqual(Project.objects.get(pk=project.pk).settings_snapshot, effective_settings())
    with check.assertRaises(IntegrityError):
        Project.objects.filter(pk=project.pk).update(settings_snapshot={})
    with check.assertRaises(IntegrityError):
        Project.objects.filter(pk=project.pk).delete()
    with check.assertRaises(IntegrityError):
        Project.objects.create(project_id="incompatible", root=project.root, settings_snapshot={})
    public = client()
    view = public.get(created.url)
    check.assertEqual(view.status_code, 200)
    check.assertIn(question, view.content.decode())
    check.assertNotIn(attempt, view.content.decode())
    check.assertNotIn(attempt.split(":")[0], created.url)
    check.assertIn("http://localhost" + created.url, view.content.decode())
    check.assertNotIn("Solo segundo", view.content.decode())
    check.assertNotIn("admin-1", view.content.decode())
    check.assertIn("&lt;script&gt;", public.get(two.url).content.decode())
    check.assertIn("Solo segundo", public.get(two.url).content.decode())
    check.assertEqual(public.get("/p/inexistente/").status_code, 404)
    check.assertIn(created.url, public.get("/").content.decode())
    panel = browser.get("/")
    check.assertIn('id="panel-titulo"', panel.content.decode())
    check.assertIn(f'href="/gestion{created.url}"', panel.content.decode())
    check.assertIn("no-store", panel.headers["Cache-Control"])
    staff_browser = client()
    staff_browser.force_login(staff)
    research_start_access(browser, (public, staff_browser), project, created.url)
    for visitor in (public, staff_browser):
        page = visitor.get("/").content.decode()
        check.assertNotIn('id="panel-titulo"', page)
        check.assertNotIn("/gestion/", page)
        check.assertIn('class="circuit"', page)
        check.assertEqual(visitor.get("/gestion/ontologia/").status_code, 403)
        check.assertEqual(visitor.get("/gestion" + created.url).status_code, 403)
    for lang, text in (("es", "Conceptos compartidos"), ("en", "Shared concepts")):
        ontology = browser.get("/gestion/ontologia/", HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(ontology.status_code, 200)
        check.assertIn("no-store", ontology.headers["Cache-Control"])
        check.assertIn(text, ontology.content.decode())
    check.assertEqual(submit(browser, "/gestion/ontologia/").status_code, 405)
    for lang in ("es", "en"):
        with transaction.atomic():
            activation_and_period(activation_tab(browser, lang), lang)
            transaction.set_rollback(True)
    with transaction.atomic():
        activation_isolation(browser, admin, other, other_admin)
        transaction.set_rollback(True)
    with transaction.atomic():
        isolated_receipts(browser, admin)
        transaction.set_rollback(True)
    with transaction.atomic():
        configured_activation(activation_tab(browser, "es"), fields, admin)
        transaction.set_rollback(True)
    with transaction.atomic():
        activation_form(browser, admin)
        transaction.set_rollback(True)
    with transaction.atomic():
        configuration_startup(browser, admin, ((project, fields), (newer, second)))
        transaction.set_rollback(True)
    with transaction.atomic():
        consumption_variants(browser)
        transaction.set_rollback(True)
    with transaction.atomic():
        contrasted_variants(browser, admin)
        transaction.set_rollback(True)
    print("2 proyectos · 2 raíces · 2 configuraciones")
    activation_with_topic(browser, admin, staff)
    competing_activations(browser)
    competing_questions(browser, admin)
    corrected_activations(browser)
    planning_starts(browser, admin, project, newer, fields)
    check.assertEqual(submit(browser, "/salir/").status_code, 302)
    check.assertEqual(browser.get("/nueva/").status_code, 403)
    check.assertEqual(submit(browser, "/nueva/", fields).status_code, 403)
    check.assertEqual(submit(browser, "/nueva/", {"language": "en", "question": question}).status_code, 403)
    check.assertNotIn('id="panel-titulo"', browser.get("/").content.decode())


def research_start_access(browser, visitors, project, path):
    """F25B. Desde la ficha recién creada, completar recursos sin iniciar ni perder P1."""
    from django.urls import reverse
    from pruebas.idioma_selector import elements
    from pruebas.paginacion_case import href, one
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    manage = reverse("project_founders", args=[project.pk])
    start = reverse("start_research", args=[project.pk])
    fields = dict(event_id=project.root_id, target_version="V1", estimated_minutes=6, estimated_tokens=90, margin=10)
    before = activation_counts(), list(timeline(project.pk).values())
    for lang in ("es", "en"):
        for visitor in visitors:
            page = visitor.get(path, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((page.status_code, page["Content-Language"]), (200, lang))
            check.assertNotIn(manage, page.content.decode())
            check.assertNotIn(start, page.content.decode())
            check.assertFalse(any(elements(parse_html(page.content.decode()), id="inicio-estado")))
            check.assertEqual(submit(visitor, start, fields).status_code, 403)

        tab = activation_tab(browser, lang)
        page = tab.get(path)
        check.assertIn("no-store", page["Cache-Control"])
        notice = one(parse_html(page.content.decode()), id="inicio-estado")
        check.assertIn("configure the founders and their model limits" if lang == "en" else
                       "configura los fundadores y los límites por modelo", str(notice))
        target = href(one(notice, "a", href=manage))
        blocked = submit(tab, start, fields)
        check.assertEqual(blocked.status_code, 409)
        check.assertIn("Connect the configuration for the current period first" if lang == "en" else "Conecta primero el control para el periodo vigente", blocked.content.decode())
        for response in (tab.get(target), blocked):
            doc = parse_html(response.content.decode())
            one(doc, "form", method="post", id="fund", action=manage)
            back = href(one(doc, "a", href=path + "?vista=red&pregunta=P1"))
            check.assertIn(project.root.text, tab.get(back).content.decode())
    check.assertEqual((activation_counts(), list(timeline(project.pk).values())), before)
    check.assertFalse(FounderEvent.objects.exists())


def configured_activation(browser, original, admin):
    """J08. Revisar, restaurar y confirmar los mismos ajustes sin autorizar trabajo."""
    from django.test import override_settings
    from pruebas.paginacion_case import one
    from servidor.administracion.configuracion import effective_settings
    from servidor.administracion.models import Project
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    def send(fields, **changes):
        return submit(browser, "/nueva/", fields | changes)

    before = activation_counts()
    check.assertEqual(send(original, cfg_initial_depth="3").status_code, 409)
    check.assertEqual(send(original, cfg_max_rounds="0").status_code, 400)
    draft = dict(activation_id=activation_id(browser.get("/nueva/")), question="¿Dónde crecen los juncos?",
                 context="Laguna ficticia", topic="+", topic_title="Juncos", topic_title_en="Reeds",
                 cfg_initial_depth="3", cfg_participation_threshold="2", cfg_max_rounds="4",
                 cfg_edition_frequency="Mensual", cfg_protocol_version="ensayo-1")
    overrides = dict(tree=dict(initial_depth=3), deliberation=dict(participation_threshold=2, max_rounds=4),
                     publication=dict(edition_frequency="Mensual"), experiments=dict(protocol_version="ensayo-1"))
    expected = effective_settings(overrides)
    for invalid in (dict(cfg_initial_depth=["2", "3"]), dict(cfg_daily_tokens="900"),
                    dict(restore="2"), dict(restore="1", language="en"), dict(restore="1", preview="1")):
        check.assertEqual(send(draft, **invalid).status_code, 400)
    check_summary(send(draft, preview="1"), "es", expected)
    for lang in ("en", "es"):
        translated = send(draft, language=lang)
        check_summary(translated, lang, expected)
        check.assertEqual(activation_id(translated), draft["activation_id"])
        page = parse_html(translated.content.decode())
        for name, value in draft.items():
            if name.startswith("cfg_") or name.startswith("topic_title"):
                one(page, "input", name=name, value=value)
        check.assertIn(draft["question"], one(page, "textarea", name="question"))
        wrong = send(draft, cfg_max_rounds="0", cfg_protocol_version="x" * 41)
        check.assertEqual(wrong.status_code, 400)
        doc = parse_html(wrong.content.decode())
        one(doc, "input", name="cfg_initial_depth", value="3")
        one(doc, "input", name="cfg_max_rounds", value="0", **{"aria-invalid": "true"})
        check.assertIn("Escribe un número entero entre 1 y 10" if lang == "es" else "Enter a whole number from 1 to 10",
                       one(doc, id="cfg_max_rounds-error"))
        check.assertIn("hasta 40 caracteres" if lang == "es" else "up to 40 characters",
                       one(doc, id="cfg_protocol_version-error"))
        restored = send(draft, restore="1")
        check_summary(restored, lang, effective_settings())
        check.assertEqual(activation_id(restored), draft["activation_id"])
        doc = parse_html(restored.content.decode())
        one(doc, "input", name="topic_title", value="Juncos")
        one(doc, "input", name="cfg_initial_depth", value="")
        for name in ("question", "context"):
            check.assertIn(draft[name], one(doc, "textarea", name=name))
    check.assertEqual(activation_counts(), before)
    created = send(draft)
    check.assertEqual(created.status_code, 302)
    key = created.url.split("/")[2]
    project = Project.objects.get(pk=key)
    check.assertEqual(project.settings_snapshot, expected)
    check.assertEqual((project.root.rule_id, project.root.rule_version), ("predeterminada", 2))
    check.assertEqual(timeline(key).get().kind, "round.start")
    check.assertEqual(send(draft, cfg_initial_depth="03").url, created.url)
    with override_settings(SECRET_KEY=secrets.token_hex()):
        fresh = client()
        fresh.force_login(admin)
        fresh.get("/nueva/")
        check.assertEqual(submit(fresh, "/nueva/", draft).url, created.url)
        check.assertEqual(submit(fresh, "/nueva/", dict(draft, cfg_initial_depth="4")).status_code, 409)
    for name in draft:
        if name.startswith("cfg_"):
            check.assertEqual(send(draft, **{name: ""}).status_code, 409)
    check.assertEqual(send(draft, cfg_max_rounds="0").status_code, 400)
    check.assertEqual(Project.objects.get(pk=key).settings_snapshot, expected)
    check.assertEqual(activation_counts(), tuple(n + 1 for n in before))
    check.assertFalse(FounderEvent.objects.exists())


def configuration_startup(browser, admin, projects):
    """D10. Repetir las dos altas y arrancar cada ronda con su propia configuración."""
    from django.test.utils import CaptureQueriesContext
    from servidor.administracion.configuracion import effective_settings
    from servidor.administracion.models import Project
    from servidor.administracion.proyectos import start_trial_round
    from servidor.investigacion.acciones import timeline

    later = effective_settings()
    later["template"] = dict(id="posterior", version=3)
    later["trial"].update(simulated_agents=False, no_progress_review_hours=72)
    counts = activation_counts()
    starts = {p.pk: timeline(p.pk).values().get() for p, _ in projects}
    with (patch("servidor.administracion.proyectos.effective_settings", return_value=later),
          patch("servidor.administracion.configuracion.effective_settings", return_value=later)):
        for project, fields in projects:
            retry = submit(browser, "/nueva/", dict(fields, simulated_agents="1", start_trial_round="1"))
            check.assertEqual((retry.status_code, retry.url), (302, f"/p/{project.pk}/"))
            check.assertEqual(timeline(project.pk).values().get(), starts[project.pk])
        check.assertEqual(activation_counts(), counts)

        for project, _ in projects:
            sequences = start_trial_round(project.pk, user=admin)
            rows = list(timeline(project.pk).values())
            template = project.settings_snapshot["template"]
            check.assertEqual([r["kind"] for r in rows], ["round.start", "round.initial", "round.initial"])
            check.assertEqual(tuple(r["sequence"] for r in rows[1:]), sequences)
            check.assertEqual({(r["event_id"], r["rule_id"], r["rule_version"]) for r in rows},
                              {(project.root_id, template["id"], template["version"])})
            start = starts[project.pk]
            check.assertEqual(start["data"]["review_hours"],
                              project.settings_snapshot["trial"]["no_progress_review_hours"])
            with CaptureQueriesContext(connection) as queries:
                cut = start["sequence"]
                check.assertEqual(list(timeline(project.pk, until=cut).values()), [start])
                check.assertEqual(Project.objects.get(pk=project.pk).settings_snapshot, project.settings_snapshot)
                for params, count in ((dict(corte=cut), 0), ({}, 2)):
                    page = client().get(f"/p/{project.pk}/", params, HTTP_ACCEPT_LANGUAGE="es")
                    check.assertEqual(page.status_code, 200)
                    check.assertIn(f"Propuestas iniciales recibidas · {count}</strong>", page.content.decode())
            check.assertTrue(queries.captured_queries)
            for query in queries:
                check.assertNotRegex(query["sql"], r"(?i)^\s*(INSERT|UPDATE|DELETE|REPLACE)\b")
            check.assertEqual(list(timeline(project.pk).values()), rows)


def planning_starts(browser, admin, first, second, fields):
    """Un lote de un inicio. Reanudar entre dos plantillas sin trasladar permisos."""
    from datetime import timedelta
    from servidor.administracion.proyectos import activate
    from servidor.agentes import fundadores, planificacion
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.models import ResearchEvent
    from servidor.investigacion.rondas import review_due_rounds

    legacy = activate(user=admin, question=first.root.text)
    check.assertNotIn("activation", timeline(legacy.pk).get().data)
    work = dict(estimated_minutes=4, estimated_tokens=90, margin=10)
    for project in (first, second):
        check.assertEqual(planificacion.enable(project.pk, project.root_id, user=admin, now=0, **work),
                          dict(status="fund_not_configured"))
    check.assertFalse(FounderEvent.objects.exists())
    ids = {name: "perfil-" + name for name in fundadores.PROFILES}
    rates = {model: dict(version="manual", input=0, cache=0, output=0) for model in fundadores.PROFILES.values()}

    def connect(at, daily):
        fundadores.connect(user=admin, now=at, identities=ids, rates=rates, daily_tokens=daily,
                           period_start=at, period_end=at + 10, included_micros=0, included_only=True,
                           reason="Comprobar el margen de la primera convocatoria")

    connect(1, 99)
    before = ResearchEvent.objects.count()
    planificacion.resume_pending(now=1)
    check.assertEqual(planificacion.prepare(first.pk, first.root_id, now=1), dict(status="token_limit"))
    check.assertEqual(ResearchEvent.objects.count(), before)
    connect(11, 100)
    balance = fundadores.summary(user=admin, now=11)
    starts = sorted(timeline(p.pk).get(kind="round.start").pk for p in (first, second))
    cursor = None
    for expected in starts:
        cursor = planificacion.resume_pending(after=cursor, limit=1, now=11)
        check.assertEqual(cursor, expected)
        connection.close()
    check.assertIsNone(planificacion.resume_pending(limit=1, now=11))
    check.assertEqual(submit(browser, "/nueva/", fields).url, f"/p/{first.pk}/")
    for project in (first, second):
        rows = timeline(project.pk)
        check.assertEqual(list(rows.values_list("kind", flat=True)), ["round.start", "planning.enable", "market.publish"])
        check.assertEqual(rows.last().data["planning_start"], rows.first().sequence)
    check.assertEqual(timeline(legacy.pk).get().kind, "round.start")
    due = timeline(legacy.pk).get().occurred_at + timedelta(days=3)
    for wrong in (True, 2):
        with transaction.atomic():
            with editing(legacy.pk) as locked:
                append(locked, legacy.root_id, kind="planning.enable", actor_id="admin-1",
                       reason="Referencia inválida", data=dict(start=wrong, **work))
            planificacion.resume_pending(now=11)
            check.assertEqual(planificacion.prepare(legacy.pk, legacy.root_id, now=11),
                              dict(status="authorization_required"))
            check.assertFalse(timeline(legacy.pk).filter(kind="market.publish").exists())
            review_due_rounds(now=due, local_limit=8)
            check.assertFalse(timeline(legacy.pk).filter(kind="round.review").exists())
            transaction.set_rollback(True)

    # La primera revisión se interrumpe tras un único permiso. Un arranque
    # en frío pierde el cursor pero no repite el diagnóstico de esa versión.
    cursor = review_due_rounds(now=due, local_limit=1)
    check.assertIsNotNone(cursor)
    reviewed = ResearchEvent.objects.filter(kind="round.review")
    check.assertEqual(reviewed.count(), 1)
    first_review = reviewed.get()
    connection.close()
    check.assertEqual(review_due_rounds(now=due, local_limit=1), cursor)
    check.assertEqual(reviewed.get(), first_review)
    check.assertIsNone(review_due_rounds(now=due, local_limit=1, after=cursor))
    check.assertEqual(reviewed.count(), 2)
    for project in (first, second):
        rows = timeline(project.pk, event_id=project.root_id)
        start = rows.get(kind="round.start")
        review = rows.get(kind="round.review")
        deadline = start.occurred_at + timedelta(hours=start.data["review_hours"])
        check.assertEqual(review.data["review_due_at"], deadline.isoformat())
        check.assertEqual(review.data["reference"], start.sequence)
        check.assertEqual(rows.filter(kind="market.publish").count(), 1)
    check.assertEqual(timeline(legacy.pk).get().kind, "round.start")
    check.assertEqual(fundadores.summary(user=admin, now=11), balance)
    check.assertEqual(FounderEvent.objects.count(), 2)


def corrected_activations(browser):
    """Dos pestañas con la misma pregunta. Solo un formulario nuevo abre otro estudio."""
    from pruebas.asignacion_aportes_case import simultaneous
    from pruebas.paginacion_case import one
    from servidor.administracion.models import Project

    tabs = {lang: activation_tab(browser, lang) for lang in ("es", "en")}
    fields = dict(question="¿Dónde anidan las garzas?", context="Censo ficticio")
    left, right = (activation_id(tab.get("/nueva/")) for tab in tabs.values())
    check.assertNotEqual(left, right)
    existing = dict(fields, activation_id=left, topic="humedales")
    draft = dict(fields, activation_id=right, topic="+", topic_title_en="Herons")
    before = activation_counts()
    for name, es, en in (("x" * 161, "160 caracteres", "160 characters"),
                         ("Humedales", "coincide con otro tema", "matches another topic"),
                         (" ", "Escribe el nombre", "Enter a name")):
        tab = activation_tab(browser, "es")
        invalid = dict(draft, topic_title=name)
        failed = submit(tab, "/nueva/", invalid)
        check.assertEqual(failed.status_code, 400)
        saved = inspect_activation(failed, invalid, "es", es)
        one(parse_html(failed.content.decode()), "a", href="#topic_title")
        switched = submit(tab, "/nueva/", dict(saved, language="en"))
        check.assertEqual(switched.status_code, 200)
        inspect_activation(switched, saved, "en", en)
        check.assertEqual(activation_counts(), before)

    corrected = dict(saved, topic_title="Garzas")
    translated = submit(tabs["es"], "/nueva/", dict(corrected, language="en"))
    check.assertEqual(translated.status_code, 200)
    new = inspect_activation(translated, corrected, "en")
    check.assertEqual(activation_counts(), before)
    tabs["es"] = activation_tab(browser, "es")

    def activate(lang):
        return submit(activation_tab(browser, lang), "/nueva/", new)

    pair = simultaneous(activate, ["en", "en"])
    connection.close()
    check.assertEqual([r.status_code for r in pair], [302, 302])
    url = pair[0].url
    check.assertEqual(pair[1].url, url)
    check.assertEqual(activation_counts(), tuple(n + 1 for n in before))
    project = Project.objects.get(root__text=fields["question"])
    check.assertEqual((url, project.context, project.classification.topic_id),
                      (f"/p/{project.pk}/", fields["context"], "garzas"))
    for lang, name in (("es", "Garzas"), ("en", "Herons")):
        check.assertEqual(activate(lang).url, url)
        page = client().get(url, HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual((page.status_code, page["Content-Language"]), (200, lang))
        body = page.content.decode()
        for text in (fields["question"], name, "http://localhost" + url):
            check.assertIn(text, body)
        check.assertNotIn(right, body)
    check.assertIn(url, client().get("/?tema=garzas").content.decode())
    check.assertNotIn(url, client().get("/?tema=humedales").content.decode())
    check.assertIn(f'href="/gestion{url}"', browser.get("/").content.decode())
    check.assertEqual(browser.get("/gestion" + url).status_code, 200)

    with patch("servidor.administracion.vistas.redirect", side_effect=ConnectionError("Sin respuesta")):
        with check.assertRaisesRegex(ConnectionError, "Sin respuesta"):
            submit(tabs["es"], "/nueva/", existing)
    connection.close()
    other = submit(tabs["es"], "/nueva/", existing).url
    study = Project.objects.get(pk=other.split("/")[2])
    check.assertEqual((study.root.text, study.classification.topic_id), (project.root.text, "humedales"))
    check.assertNotEqual(study.root_id, project.root_id)
    after = activation_counts()
    check.assertEqual(tuple(a - b for a, b in zip(after, before)), (2, 2, 2, 1, 2))
    for lang, original, crossed, message, target in (
        ("es", existing, dict(new, activation_id=left), "otro contenido", other),
        ("en", new, dict(new, topic="humedales"), "different content", url),
    ):
        conflict = submit(tabs[lang], "/nueva/", crossed)
        check.assertEqual(conflict.status_code, 409)
        check.assertNotIn("Location", conflict)
        recovered = inspect_activation(conflict, crossed, lang, message, conflict=True)
        recovered["topic"] = original["topic"]
        check.assertEqual(submit(tabs[lang], "/nueva/", recovered).url, target)
    check.assertEqual(activation_counts(), after)
    fresh = dict(new, activation_id=activation_id(tabs["es"].get("/nueva/")))
    twin = submit(tabs["es"], "/nueva/", fresh).url
    copy = Project.objects.get(pk=twin.split("/")[2])
    check.assertNotIn(copy.root_id, (project.root_id, study.root_id))
    check.assertEqual((copy.root.text, copy.classification.topic_id), (project.root.text, "garzas"))
    for tab in tabs.values():
        for form, expected in ((new, url), (existing, other), (fresh, twin)):
            check.assertEqual(submit(tab, "/nueva/", form).url, expected)
    check.assertEqual(tuple(a - b for a, b in zip(activation_counts(), after)), (1, 1, 1, 0, 1))
    print("3 nombres inválidos · doble envío · dos pestañas · un estudio nuevo")


def activation_counts():
    from servidor.administracion.models import Project, ProjectTopic, ResearchTopic
    from servidor.investigacion.models import ResearchEvent
    from servidor.telemetria.models import QuestionEvent

    return tuple(model.objects.count() for model in
                 (Project, QuestionEvent, ResearchEvent, ResearchTopic, ProjectTopic))


def activation_and_period(tab, lang):
    """Dos altas deliberadas. Reenviar la primera no cambia de ficha ni de periodo."""
    from django.urls import reverse
    from pruebas.idioma_selector import language_destination, switch_language
    from pruebas.observatorio_case import check_day_error, correct_period
    from servidor.administracion.models import Project

    endpoint = reverse("new_project")
    before = activation_counts()
    studies = []
    for _ in range(2):
        form = inspect_activation(tab.get(endpoint), {}, lang)
        form["question"] = "¿Cuándo sube el río?" if lang == "es" else "When does the river rise?"
        first = submit(tab, endpoint, form)
        check.assertEqual(first.status_code, 302)
        project = Project.objects.get(pk=first.url.split("/")[2])
        check.assertEqual(first.url, reverse("project", args=[project.pk]))
        check.assertEqual(project.root.text, form["question"])
        studies.append((form, project, first.url))
        retry = submit(tab, endpoint, form)
        check.assertEqual((retry.status_code, retry.url), (302, first.url))
        for flag in (["1", "1"], "0"):
            check.assertEqual(submit(tab, endpoint, dict(form, retry=flag, language=lang)).status_code, 400)
            check.assertEqual(submit(tab, endpoint, dict(form, retry=flag)).status_code, 400)
        page = tab.get(retry.url)
        check.assertEqual((page.status_code, page.headers["Content-Language"]), (200, lang))
        check.assertIn(form["question"], page.content.decode())
    (original, project, url), (new, twin, _) = studies
    check.assertNotEqual(original["activation_id"], new["activation_id"])
    check.assertNotEqual(project.pk, twin.pk)
    check.assertEqual(tuple(a - b for a, b in zip(activation_counts(), before)), (2, 2, 2, 0, 0))
    after = activation_counts()

    panel = reverse("control", args=[project.pk])
    query = dict(fecha_desde="2030-03-02", fecha_hasta="2030-03-01", consumo="semana")
    saved = tab.session.get("activity_periods")
    response = tab.get(panel, query)
    check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, lang))
    check.assertIn("no-store", response.headers["Cache-Control"])
    doc = check_day_error(response.content.decode(), query, lang)
    other = "en" if lang == "es" else "es"
    doc = check_day_error(switch_language(tab, doc, other), query, other)
    check.assertEqual(language_destination(doc), reverse("control", args=[project.pk], query=query))
    check.assertEqual(tab.session.get("activity_periods"), saved)
    _, _, fixed = correct_period(tab, panel, doc, "period", {"fecha_hasta": "2030-03-03"}, other)
    check.assertEqual(fixed, dict(query, fecha_hasta="2030-03-03"))
    check.assertEqual(submit(tab, endpoint, original).url, url)
    check.assertEqual(activation_counts(), after)


def activation_isolation(browser, admin, other, other_admin):
    """Intercalar pestañas e incluso un UUID coincidente entre dos administradores."""
    from django.contrib.auth import get_user_model
    from servidor.administracion.models import Project

    es, en = (activation_tab(browser, lang) for lang in ("es", "en"))

    def form(tab):
        return dict(activation_id=activation_id(tab.get("/nueva/")), question="¿Cuándo cambia la marea?")

    with patch("servidor.administracion.vistas.uuid4", return_value=uuid4()):
        first, independent = form(es), form(other)
    second = form(en)
    before = activation_counts()
    urls = []
    for tab, data, owner in ((en, second, admin), (other, independent, other_admin), (es, first, admin)):
        response = submit(tab, "/nueva/", data)
        check.assertEqual(response.status_code, 302)
        project = Project.objects.get(pk=response.url.split("/")[2])
        check.assertEqual(project.root.author_id, f"admin-{owner.pk}")
        urls.append(response.url)
    check.assertEqual(len(set(urls)), 3)
    after = activation_counts()
    check.assertEqual(tuple(a - b for a, b in zip(after, before)), (3, 3, 3, 0, 0))
    for tab, foreign in ((other, first), (en, independent)):
        for data in (foreign, dict(foreign, language="es", retry="1"), dict(foreign, copy_draft="1")):
            rejected = submit(tab, "/nueva/", data)
            check.assertEqual(rejected.status_code, 400)
            check.assertNotIn("Location", rejected)
    check.assertEqual(submit(es, "/nueva/", second).url, urls[0])
    check.assertEqual(submit(en, "/nueva/", first).url, urls[2])
    pending = form(es)
    get_user_model().objects.filter(pk=admin.pk).update(is_superuser=False)
    check.assertEqual(es.get("/nueva/").status_code, 403)
    for tab, data in ((es, first), (en, second), (es, pending), (en, dict(first, retry="1", language="es"))):
        denied = submit(tab, "/nueva/", data)
        check.assertEqual(denied.status_code, 403)
        check.assertTrue(denied.wsgi_request.user.is_staff)
        check.assertNotIn("Location", denied)
    check.assertEqual(submit(other, "/nueva/", independent).url, urls[1])
    check.assertEqual(activation_counts(), after)


def isolated_receipts(browser, admin):
    """Un comprobante mal asociado en el historial no redirige otra alta."""
    from servidor.administracion import proyectos

    def draft():
        return dict(activation_id=activation_id(browser.get("/nueva/")),
                    question="¿Cuánto crece la duna?", topic="+", topic_title="Arena")

    first, second = draft(), draft()
    before = activation_counts()
    receipt = proyectos._form_receipt

    def misplaced(form_id, *args):
        check.assertEqual(form_id, first["activation_id"])
        return receipt(second["activation_id"], *args)

    # Reproducir una referencia ajena sin alterar registros ya confirmados.
    with patch.object(proyectos, "_form_receipt", misplaced):
        original = submit(browser, "/nueva/", first).url
    independent = submit(browser, "/nueva/", second).url
    check.assertNotEqual(independent, original)
    check.assertEqual(submit(browser, "/nueva/", second).url, independent)
    check.assertEqual(tuple(a - b for a, b in zip(activation_counts(), before)), (2, 2, 2, 1, 2))
    with check.assertRaises(proyectos.ActivationError):
        proyectos.activate(user=admin, attempt=uuid4(), form_id=second["activation_id"],
                           question=second["question"])


def competing_activations(browser):
    """Dos traducciones del mismo intento. La primera fijada determina el alta."""
    from pruebas.asignacion_aportes_case import simultaneous
    from servidor.administracion.models import ProjectTopic

    draft = dict(activation_id=activation_id(browser.get("/nueva/")), question="¿Cómo cambia la arena?",
                 topic="+", topic_title="Dunas")
    titles = {"es": "Dunes", "en": "Sand dunes"}
    before = activation_counts()

    def send(lang):
        return submit(activation_tab(browser, lang), "/nueva/", dict(draft, topic_title_en=titles[lang]))

    results = simultaneous(send, list(titles))
    check.assertCountEqual([r.status_code for r in results], [302, 409])
    connection.close()
    link = ProjectTopic.objects.get(topic_id="dunas")
    for lang, response in zip(titles, results):
        if response.status_code == 302:
            check.assertEqual(response.url, f"/p/{link.project_id}/")
            check.assertEqual(link.topic.title_en, titles[lang])
            check.assertEqual(send(lang).url, response.url)
        else:
            check.assertEqual(activation_id(response), draft["activation_id"])
            check.assertEqual(send(lang).status_code, 409)
    check.assertEqual(activation_counts(), tuple(n + 1 for n in before))


def competing_questions(browser, admin):
    """D07. Conservar cuatro altas, un tema y una sola ronda con originales tras reconectar."""
    from pruebas.asignacion_aportes_case import simultaneous
    from servidor.administracion.configuracion import applied_settings
    from servidor.administracion.models import Project, ProjectTopic
    from servidor.administracion.proyectos import start_trial_round
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    def send(fields):
        return submit(activation_tab(browser, "es"), "/nueva/", fields)

    def create_pair(drafts, operation=send):
        if connection.vendor != "postgresql":
            # SQLite reserva el escritor al entrar en la transacción.
            return simultaneous(operation, drafts)
        from threading import Barrier
        from servidor.administracion import proyectos

        # Ambos formularios han pasado la consulta del acuse y la búsqueda
        # del proyecto. No permitir que una raíz se confirme antes de eso.
        ready = Barrier(2, timeout=8)
        backends = []
        record = proyectos.record_version

        def before_insert(**fields):
            check.assertTrue(connection.in_atomic_block)
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL statement_timeout = '12s'")
                cursor.execute("SELECT pg_backend_pid()")
                backends.append(cursor.fetchone()[0])
            ready.wait()
            return record(**fields)

        with patch.object(proyectos, "record_version", before_insert):
            responses = simultaneous(operation, drafts)
        check.assertEqual(len(set(backends)), 2)
        return responses

    before = activation_counts()
    movements = FounderEvent.objects.count()
    same = dict(activation_id=activation_id(browser.get("/nueva/")), question="¿Cuándo sube la marea?",
                context="Puerto ficticio", cfg_initial_depth="3")
    first, retry = create_pair([same, same])
    check.assertEqual((first.status_code, retry.status_code), (302, 302))
    check.assertEqual(first.url, retry.url)
    key = first.url.split("/")[2]
    opening = timeline(key).get()
    check.assertEqual(opening.kind, "round.start")
    receipt = opening.data["activation"]

    attempt = activation_id(browser.get("/nueva/"))
    variants = [dict(activation_id=attempt, question=f"¿Qué altura alcanza la marea en {place}?")
                for place in ("Isla Sur", "Isla Norte")]
    responses = create_pair(variants)
    check.assertCountEqual([r.status_code for r in responses], [302, 409])
    winner = next(i for i, response in enumerate(responses) if response.status_code == 302)
    check.assertIn("otro contenido", responses[1 - winner].content.decode())
    check.assertEqual(activation_id(responses[1 - winner]), attempt)

    twins = [dict(activation_id=activation_id(browser.get("/nueva/")), topic="+",
                  topic_title="Mareas", topic_title_en="Tides", question=variants[winner]["question"])
             for _ in range(2)]
    accepted = [first, responses[winner], *create_pair(twins)]
    check.assertEqual([r.status_code for r in accepted], [302] * 4)
    check.assertEqual(len({r.url for r in accepted}), 4)
    receipts = [timeline(r.url.split("/")[2]).get().data["activation"] for r in accepted]
    check.assertEqual(len({item["reference"] for item in receipts}), 4)
    # El contenido de los gemelos coincide, aunque los formularios son distintos.
    check.assertEqual(receipts[2]["content"], receipts[3]["content"])
    check.assertEqual(tuple(a - b for a, b in zip(activation_counts(), before)), (4, 4, 4, 1, 2))

    # El alta no encarga trabajo. Solo se inicia el ensayo de la primera ficha.
    starts = simultaneous(lambda pid: start_trial_round(pid, user=admin), [key, key])
    check.assertEqual(starts, [(2, 3), (2, 3)])
    connection.close()
    roots = set()
    for fields, response, saved in zip([same, variants[winner], *twins], accepted, receipts, strict=True):
        project = Project.objects.get(pk=response.url.split("/")[2])
        roots.add(project.root_id)
        check.assertEqual((project.root.project_id, project.root.question_id, project.root.version,
                           project.root.text), (project.pk, "P1", 1, fields["question"]))
        events = list(timeline(project.pk))
        check.assertEqual(events[0].data["activation"], saved)
        kinds = ["round.start"]
        if project.pk == key:
            kinds.extend(["round.initial", "round.initial"])
            check.assertEqual(project.context, same["context"])
            check.assertEqual(project.settings_snapshot["tree"]["initial_depth"], 3)
            check.assertEqual(events[0].data["activation"], receipt)
            check.assertEqual(receipt["settings"], applied_settings(project.settings_snapshot))
        check.assertEqual([(row.sequence, row.kind, row.event_id) for row in events],
                          [(n, kind, project.root_id) for n, kind in enumerate(kinds, 1)])
        if "topic" in fields:
            topic = project.classification.topic
            check.assertEqual((topic.pk, topic.title, topic.title_en), ("mareas", "Mareas", "Tides"))
        replay = send(fields)
        check.assertEqual((replay.status_code, replay.url), (302, response.url))
    check.assertEqual(len(roots), 4)
    # Un conflicto no consume la referencia ni reemplaza la respuesta anterior.
    for original, changed, accepted_response, saved in (
        (same, dict(same, cfg_initial_depth="4"), first, receipt),
        (variants[winner], variants[1 - winner], responses[winner], receipts[1]),
    ):
        # Tras reconectar, otra pestaña recupera el acuse mientras llega el conflicto.
        connection.close()
        replay, rejected = simultaneous(send, [original, changed])
        check.assertEqual((replay.status_code, replay.url), (302, accepted_response.url))
        check.assertEqual(rejected.status_code, 409)
        check.assertIn("otro contenido", rejected.content.decode())
        check.assertEqual(activation_id(rejected), original["activation_id"])
        connection.close()
        replay = send(original)
        check.assertEqual((replay.status_code, replay.url), (302, accepted_response.url))
        initial = timeline(replay.url.split("/")[2]).get(sequence=1)
        check.assertEqual(initial.data["activation"], saved)
        check.assertEqual(initial.event.text, original["question"])
    connection.close()
    check.assertCountEqual(ProjectTopic.objects.filter(topic_id="mareas").values_list("project_id", flat=True),
                           [response.url.split("/")[2] for response in accepted[2:]])
    check.assertEqual(tuple(a - b for a, b in zip(activation_counts(), before)), (4, 4, 6, 1, 2))
    check.assertEqual(FounderEvent.objects.count(), movements)
    print("D07 · 4 raíces · 6 movimientos · 1 tema · 2 vínculos · 4 acuses recuperados")

    # R02. Competir por el mismo formulario y pregunta con ajustes distintos.
    token = activation_id(browser.get("/nueva/"))
    edits = {lang: dict(same, activation_id=token, variant=key, topic="mareas",
                        cfg_initial_depth=depth, cfg_token_forecast=forecast)
             for lang, depth, forecast in (("es", "5", "0"), ("en", "3", "automatic"))}

    def edit(lang):
        return submit(activation_tab(browser, lang), "/nueva/", edits[lang])

    before = activation_counts()
    results = dict(zip(edits, create_pair(list(edits), edit), strict=True))
    check.assertCountEqual([r.status_code for r in results.values()], [302, 409])
    winner, = [lang for lang, response in results.items() if response.status_code == 302]
    loser = "en" if winner == "es" else "es"
    doc = kept_draft(results[loser], edits[loser], loser)
    from pruebas.paginacion_case import one
    for name in ("cfg_initial_depth", "cfg_token_forecast"):
        one(one(doc, role="alert"), "a", href="#" + name)
    connection.close()
    saved = Project.objects.get(pk=results[winner].url.split("/")[2])
    check.assertEqual(saved.root.author_id, f"admin-{admin.pk}")
    check.assertEqual(str(saved.settings_snapshot["tree"]["initial_depth"]), edits[winner]["cfg_initial_depth"])
    check.assertEqual(str(saved.settings_snapshot["budget"]["token_forecast"]), edits[winner]["cfg_token_forecast"])
    initial = timeline(saved.pk).get().data["activation"]
    check.assertEqual(initial["settings"], applied_settings(saved.settings_snapshot))
    check.assertEqual(edit(loser).status_code, 409)
    check.assertEqual(edit(winner).url, results[winner].url)
    check.assertEqual(timeline(saved.pk).get().data["activation"], initial)
    check.assertEqual(tuple(a - b for a, b in zip(activation_counts(), before)), (1, 1, 1, 0, 1))
    check.assertEqual(FounderEvent.objects.count(), movements)
    print(f"R02 · envío simultáneo · 302 {winner} · 409 {loser} · 1 acuse")


def activation_with_topic(browser, admin, staff):
    """Vista 19. Reintentar tras una reversión y tras perder la redirección."""
    from pruebas.asignacion_aportes_case import simultaneous
    from servidor.administracion.models import Project, ProjectTopic, ResearchTopic
    from servidor.administracion.proyectos import assign_topic, record_version
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.models import ResearchEvent

    draft = dict(activation_id=activation_id(browser.get("/nueva/")), question="¿Qué humedales se comparan?",
                 context="Ensayo de campo", topic="+", topic_title=" Humedales ", topic_title_en="Wetlands")
    before = activation_counts()
    founder_events = FounderEvent.objects.count()

    def interrupt_root(**options):
        root = record_version(**options)
        check.assertEqual((root.question_id, root.version), ("P1", 1))
        check.assertEqual(activation_counts(), (before[0], before[1] + 1, *before[2:]))
        raise IntegrityError("Corte tras guardar la raíz")

    def interrupt(**options):
        topic = assign_topic(**options)
        check.assertEqual(ProjectTopic.objects.get(topic=topic).project, options["projects"][0])
        raise IntegrityError("Corte tras vincular")

    for failure in (patch("servidor.administracion.proyectos.record_version", side_effect=interrupt_root),
                    patch.object(Project, "save", side_effect=IntegrityError("Corte al crear")),
                    patch("servidor.administracion.proyectos.assign_topic", side_effect=interrupt)):
        with failure, check.assertRaisesRegex(IntegrityError, "Corte"):
            submit(browser, "/nueva/", draft)
        connection.close()
        check.assertEqual(activation_counts(), before)
        check.assertEqual(FounderEvent.objects.count(), founder_events)

    def retry(lang):
        tab = activation_tab(browser, lang)
        response = submit(tab, "/nueva/", draft)
        check.assertEqual(response.status_code, 302)
        return response.url

    with patch("servidor.administracion.vistas.redirect", side_effect=ConnectionError("Sin respuesta")):
        with check.assertRaisesRegex(ConnectionError, "Sin respuesta"):
            retry("es")
    connection.close()
    link = ProjectTopic.objects.get(topic_id="humedales")
    project = link.project
    check.assertEqual((link.topic.title, link.topic.title_en), ("Humedales", "Wetlands"))
    check.assertEqual((project.root.text, project.context), (draft["question"], draft["context"]))
    start = ResearchEvent.objects.get(project_id=project.pk)
    check.assertEqual((start.kind, start.event_id), ("round.start", project.root_id))
    after = tuple(n + 1 for n in before)
    check.assertEqual(activation_counts(), after)
    for lang, name in (("es", "Humedales"), ("en", "Wetlands")):
        url = retry(lang)
        check.assertEqual(url, f"/p/{project.pk}/")
        check.assertIn(name, client().get(url, HTTP_ACCEPT_LANGUAGE=lang).content.decode())
    changed = dict(draft, topic_title_en="Marshes")
    tab = activation_tab(browser, "es")
    conflict = submit(tab, "/nueva/", changed)
    check.assertEqual(conflict.status_code, 409)
    check.assertIn("otro contenido", conflict.content.decode())
    translated = submit(tab, "/nueva/", dict(changed, retry="1", language="en"))
    check.assertIn("different content", translated.content.decode())
    check.assertEqual(activation_id(translated), draft["activation_id"])
    with transaction.atomic():
        ResearchTopic.objects.filter(pk=link.topic_id).update(title_en=changed["topic_title_en"])
        check.assertEqual(retry("en"), f"/p/{project.pk}/")
        check.assertEqual(submit(tab, "/nueva/", changed).status_code, 409)
        transaction.set_rollback(True)
    for topic in ("", "humedales", "ausente"):
        check.assertEqual(submit(browser, "/nueva/", dict(draft, topic=topic)).status_code, 409)
    check.assertEqual(activation_counts(), after)

    # Las dos conexiones parten del mismo formulario nuevo, sin tema previo.
    draft.update(activation_id=activation_id(browser.get("/nueva/")), topic_title="Islas", topic_title_en="Islands")
    urls = simultaneous(retry, ["es", "en"])
    second = ProjectTopic.objects.get(topic_id="islas")
    check.assertEqual(urls, [f"/p/{second.project_id}/"] * 2)
    check.assertNotEqual(second.project_id, project.pk)
    check.assertEqual(activation_counts(), tuple(n + 1 for n in after))
    check.assertEqual(FounderEvent.objects.count(), founder_events)
    print("Vista 19 · 3 cortes revertidos · respuesta perdida y doble envío · 1 vínculo por tema")
    trial_from_form(project, second.project, admin, staff, retry)


def trial_from_form(first, second, admin, staff, retry):
    """Usar la ficha devuelta por la vista 19, incluso tras perder la respuesta."""
    from django.core.exceptions import PermissionDenied
    from pruebas.asignacion_aportes_case import simultaneous
    from pruebas.idioma_case import elements
    from servidor.administracion.proyectos import open_trial_debate, start_trial_round
    from servidor.agentes.mercado import publish_trial_tasks
    from servidor.investigacion.acciones import timeline

    check.assertEqual(first.root.text, second.root.text)
    check.assertNotEqual(first.root_id, second.root_id)
    with check.assertRaises(PermissionDenied):
        start_trial_round(second.pk, user=staff)

    def read(project, count):
        for lang, label in (("es", "Propuestas iniciales recibidas"), ("en", "Initial proposals received")):
            page = client().get(f"/p/{project.pk}/", HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((page.status_code, page["Content-Language"]), (200, lang))
            debate, = elements(parse_html(page.content.decode()), id="debate")
            check.assertIn(f"{label} · {count}", debate)
            for private in ("Atlas (simulado)", "Nara (simulada)", 'id="propuesta-'):
                check.assertNotIn(private, page.content.decode())

    read(second, 0)
    attempts = simultaneous(lambda key: start_trial_round(key, user=admin), [second.pk, second.pk])
    check.assertEqual(attempts[0], attempts[1])
    connection.close()
    for lang in ("es", "en"):
        with patch("servidor.investigacion.rondas.trial_proposals", side_effect=AssertionError):
            check.assertEqual(retry(lang), f"/p/{second.pk}/")
    events = list(timeline(second.pk))
    check.assertEqual([r.kind for r in events], ["round.start", "round.initial", "round.initial"])
    check.assertEqual({r.event_id for r in events}, {second.root_id})
    check.assertEqual(tuple(r.sequence for r in events[1:]), attempts[0])
    check.assertEqual(timeline(first.pk).get().kind, "round.start")
    read(first, 0)
    read(second, 2)
    with check.assertRaises(PermissionDenied):
        open_trial_debate(second.pk, user=staff)
    opened = open_trial_debate(second.pk, user=admin)
    check.assertEqual(opened.data["sequences"], list(attempts[0]))
    check.assertEqual(open_trial_debate(second.pk, user=admin).pk, opened.pk)
    with check.assertRaises(PermissionDenied):
        publish_trial_tasks(second.pk, user=staff, cut=opened.sequence, work={})
    check.assertEqual(publish_trial_tasks(second.pk, user=admin, cut=opened.sequence, work={}), {})
    for lang in ("es", "en"):
        check.assertEqual(retry(lang), f"/p/{second.pk}/")
        page = client().get(f"/p/{second.pk}/", HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual((page.status_code, page["Content-Language"]), (200, lang))
        for row in events[1:]:
            check.assertIn(f'id="propuesta-{row.sequence}"', page.content.decode())
    check.assertEqual(list(timeline(second.pk)), [*events, opened])
    read(first, 0)
    print("Vista 19 · dos arranques simultáneos · una ronda de ensayo · dos propuestas reservadas")


def check_activation_keyboard(doc, form):
    """Orden nativo de los controles y acción implícita de Intro en los nombres."""
    from pruebas.idioma_case import elements

    controls = [node for node in elements(form) if node.name in ("input", "textarea", "select", "summary", "button")
                and dict(node.attributes).get("type") != "hidden"]
    check.assertEqual([dict(node.attributes).get("id", node.name) for node in controls],
                      [*(["copy-draft"] if any(elements(form, "button", name="copy_draft")) else []),
                       "question", "context", "topic", "topic_title", "topic_title_en", "summary",
                       *(["variant", "copiar"] if any(elements(form, "select", id="variant")) else []),
                       "cfg_edition_frequency", "cfg_protocol_version", "cfg_initial_depth",
                       "cfg_participation_threshold", "cfg_max_rounds", "cfg_token_forecast", "actualizar", "restaurar",
                       "summary", "activar"])
    for control in controls:
        attrs = dict(control.attributes)
        check.assertEqual(attrs.get("tabindex", "0"), "0")
        check.assertNotIn("disabled", attrs)
    implicit, switch = elements(doc, type="submit", form="activation")
    check.assertIn("hidden", dict(implicit.attributes))
    check.assertTrue({"name", "disabled", "formnovalidate"}.isdisjoint(dict(implicit.attributes)))
    check.assertEqual(dict(switch.attributes)["name"], "language")
    check.assertIn("formnovalidate", dict(switch.attributes))
    check.assertNotIn("novalidate", dict(form.attributes))


def check_summary(response, language, snapshot):
    from pruebas.idioma_case import elements
    from pruebas.paginacion_case import one

    body = response.content.decode()
    doc = parse_html(body)
    form = one(doc, "form", id="activation", action="/nueva/", method="post")
    check_activation_keyboard(doc, form)
    check.assertEqual([dict(n.attributes)["name"] for n in elements(form) if "required" in dict(n.attributes)],
                      ["question"])
    one(form, "input", id="topic_title", **{"aria-required": "true"})
    check.assertIn("public", dict(one(form, "textarea", id="question").attributes)["aria-describedby"].split())
    check.assertIn("La pregunta y el contexto serán públicos al crear el proyecto. Usa solo datos ficticios."
                   if language == "es" else
                   "The question and its context will be public once you create the project. Use fictional data only.",
                   one(form, id="public"))
    check.assertIn("placement", dict(one(form, "select", id="topic").attributes)["aria-describedby"].split())
    placement = one(form, id="placement")
    optional = "(opcional)" if language == "es" else "(optional)"
    for field in ("context", "topic", "topic_title_en"):
        check.assertIn(optional, one(form, "label", **{"for": field}))
    panel = one(form, "section", id="resumen")
    check.assertEqual(len(list(elements(panel, "h3"))), 3)
    check.assertLess(body.index('id="topic_title_en"'), body.index('id="resumen"'))
    check.assertLess(body.index('id="resumen"'), body.rindex("<details"))
    check.assertLess(body.rindex("</details>"), body.index('id="before-activation"'))
    check.assertLess(body.index('id="before-activation"'), body.index('id="activar"'))
    one(panel, "button", id="activar", type="submit", **{"aria-describedby": "before-activation"})
    check.assertIn("Crear proyecto" if language == "es" else "Create project", one(panel, id="activar"))
    footer = one(panel, id="before-activation")
    details = one(panel, "details")
    check.assertNotIn("open", dict(details.attributes))
    check.assertIn("JSON", one(details, "summary"))
    payload = re.search(r"<pre[^>]*>(.*?)</pre>", body, re.S)[1]
    hidden = {"scope", "daily_founder_tokens", "credit_limit", "max_credits_per_billing_period", "additional_purchases_eur", "top_ups_eur"}
    check.assertTrue(hidden <= snapshot["budget"].keys())
    budget = {k: v for k, v in snapshot["budget"].items() if k not in hidden}
    check.assertEqual(json.loads(unescape(payload)), snapshot | {"budget": budget})
    check.assertNotIn("Créditos máximos por periodo" if language == "es" else "Maximum credits per period", body)
    check.assertIn("El uso real de IA puede generar cargos." if language == "es" else
                   "Real AI usage may incur charges.", footer)
    terms = {one(row, "dt").children[0]: one(row, "dd").children[0]
             for dl in elements(panel, "dl") for row in elements(dl, "div")}
    if language == "es":
        check.assertIn("«Preguntas de investigación»", placement)
        check.assertIn("«Investigaciones generales»", placement)
        check.assertIn("Puedes empezar con una sola pregunta. Si creas un tema nuevo, escribe su nombre.", footer)
        check.assertIn("Los valores pendientes no autorizan gasto.", footer)
        check.assertNotIn("Solo la pregunta es obligatoria", footer)
        key, pending = "Tokens diarios de fundadores", "Por definir"
        check.assertEqual(terms["Plantilla"], "Predeterminada · v2")
        check.assertEqual(terms["Visibilidad"], "Pública")
        check.assertEqual(terms["Deliberación"], "Adaptativa")
        check.assertEqual(terms["Agentes fundadores"], "Simulados · bajo demanda")
    else:
        check.assertIn("“Research questions”", placement)
        check.assertIn("“Research topics”", placement)
        check.assertIn("You can start with a single question. If you create a new topic, enter its name.", footer)
        check.assertIn("Pending values do not authorize spending.", footer)
        check.assertNotIn("Only the question is required", footer)
        key, pending = "Daily tokens for founding agents", "To be defined"
        check.assertEqual(terms["Template"], "Default · v2")
        check.assertEqual(terms["Visibility"], "Public")
        check.assertEqual(terms["Deliberation"], "Adaptive")
        check.assertEqual(terms["Founding agents"], "Simulated · on demand")
    check.assertNotIn(key, body)
    check.assertNotIn('name="cfg_daily_tokens"', body)
    check.assertIn("límites por modelo" if language == "es" else "per-model limits", body)
    forecast = snapshot["budget"]["token_forecast"]
    label = "Consumo previsto de tokens" if language == "es" else "Estimated token usage"
    automatic = "Automático" if language == "es" else "Automatic"
    check.assertEqual(terms[label], {None: pending, "automatic": automatic}.get(forecast, str(forecast)))
    check.assertEqual(dict(footer.attributes)["data-consumo"],
                      {None: "pending", 0: "zero", "automatic": "automatic"}.get(forecast, "exact"))
    muted = [row for dl in elements(panel, "dl") for row in elements(dl, "div")
             if dict(one(row, "dd").attributes).get("class") == "muted"]
    check.assertEqual(len(muted), json.dumps(snapshot | {"budget": budget}).count(": null"))
    check.assertEqual(list(terms.values()).count(pending), len(muted))
    note = "El límite diario de tokens" if language == "es" else "The daily token limit"
    check.assertNotIn(note, footer)


def consumption_variants(browser):
    """J16. Enviar el control real, copiar, editar y recuperar sin autorizar gasto."""
    from pruebas.idioma_case import elements
    from pruebas.paginacion_case import one
    from servidor.administracion.configuracion import applied_settings, effective_settings
    from servidor.administracion.models import Project
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    modes = (("", None), ("0", 0), ("1234567", 1234567), ("automatic", "automatic"))
    before, movements = activation_counts(), list(FounderEvent.objects.values())
    created = []
    for lang in ("es", "en"):
        tab = activation_tab(browser, lang)
        for raw, value in modes:
            page = tab.get("/nueva/")
            doc = parse_html(page.content.decode())
            field = one(doc, "input", name="cfg_token_forecast")
            control = one(doc, "datalist", id=dict(field.attributes)["list"])
            check.assertIn("1 M", one(doc, "p", id="cfg_token_forecast-help"))
            check.assertEqual([dict(n.attributes)["value"] for n in elements(control, "option")],
                              ["", "0", "automatic"])
            draft = dict(activation_id=activation_id(page), question="¿Cuánta agua retiene el humedal?",
                         context="Laguna Azul", cfg_initial_depth="3", cfg_token_forecast=raw)
            expected = {"tree": {"initial_depth": 3}}
            if value is not None:
                expected["budget"] = {"token_forecast": value}
            snapshot = effective_settings(expected)
            counts = activation_counts()
            for action in (dict(preview="1"), dict(language="es" if lang == "en" else "en"),
                           dict(language=lang)):
                preview = submit(tab, "/nueva/", draft | action)
                check.assertEqual(preview.status_code, 200)
                check.assertEqual(activation_id(preview), draft["activation_id"])
                check_summary(preview, action.get("language", lang), snapshot)
                one(parse_html(preview.content.decode()), "input", name="cfg_token_forecast", value=raw)
            for invalid in ("-1", "10000000000000000", "00", "auto", " automatic ", ["0", "automatic"]):
                check.assertEqual(submit(tab, "/nueva/", dict(draft, cfg_token_forecast=invalid)).status_code, 400)
            check.assertEqual(activation_counts(), counts)
            result = submit(tab, "/nueva/", draft)
            check.assertEqual(result.status_code, 302)
            key = result.url.split("/")[2]
            rows = list(timeline(key).values())
            check.assertEqual(rows[0]["data"]["activation"]["settings"], applied_settings(snapshot))
            created.append((draft, result.url, key, snapshot, rows))
    check.assertEqual(tuple(a - b for a, b in zip(activation_counts(), before)), (8, 8, 8, 0, 0))
    check.assertEqual(len({url for _, url, *_ in created}), 8)
    # Copiar la variante automática en otro intento y cambiar solo su previsión.
    source = created[-1][2]
    initial = tab.get("/nueva/")
    one(parse_html(initial.content.decode()), "option", value=source)
    form = dict(question="¿Cuánto consume la bomba?", context="Laguna Verde", activation_id=activation_id(initial))
    for invalid in (dict(variant="desconocida"), dict(variant=source, restore="1"), dict(variant=[source, source])):
        check.assertEqual(submit(tab, "/nueva/", dict(form, reuse="1", **invalid)).status_code, 400)
    copied = submit(tab, "/nueva/", dict(form, variant=source, reuse="1"))
    check.assertEqual(activation_id(copied), form["activation_id"])
    check_summary(copied, "en", created[-1][3])
    doc = parse_html(copied.content.decode())
    one(doc, "input", name="cfg_initial_depth", value="3")
    for name in ("question", "context"):
        check.assertIn(form[name], one(doc, "textarea", name=name))
    edited = submit(tab, "/nueva/", dict(form, cfg_initial_depth="3", cfg_token_forecast="0"))
    check.assertEqual(edited.status_code, 302)
    check.assertEqual(Project.objects.get(pk=edited.url.split("/")[2]).settings_snapshot, created[1][3])
    after = activation_counts()
    for index, (draft, url, key, snapshot, rows) in enumerate(created):
        for lang in ("es", "en"):
            tab = activation_tab(browser, lang)
            retry = submit(tab, "/nueva/", draft)
            check.assertEqual((retry.status_code, retry.url), (302, url))
            changed = submit(tab, "/nueva/", dict(draft, cfg_token_forecast=modes[(index + 1) % len(modes)][0]))
            check.assertEqual((changed.status_code, changed["Content-Language"]), (409, lang))
            check.assertNotIn("Location", changed)
            check.assertEqual(activation_id(changed), draft["activation_id"])
        check.assertEqual(Project.objects.get(pk=key).settings_snapshot, snapshot)
        check.assertEqual(list(timeline(key).values()), rows)
    check.assertEqual(activation_counts(), after)
    check.assertEqual(list(FounderEvent.objects.values()), movements)
    print("J16 · 8 altas · 1 copia editada · 16 reenvíos · 16 conflictos sin gasto")


def kept_draft(response, fields, language):
    """Lo escrito sigue en el formulario: textos, tema, ajustes y previsión elegida."""
    from pruebas.paginacion_case import one

    check.assertIn("no-store", response.headers["Cache-Control"])
    check.assertEqual(response["Content-Language"], language)
    check.assertNotIn("Location", response)
    check.assertEqual(activation_id(response), fields["activation_id"])
    body = response.content.decode()
    doc = parse_html(body)
    for name in ("question", "context"):
        value = re.search(rf'<textarea id="{name}"[^>]*>\n(.*?)</textarea>', body, re.S)[1]
        check.assertEqual(unescape(value), fields.get(name, ""))
    for name in ("topic", "variant"):
        select = one(doc, "select", name=name)
        check.assertIn("selected", dict(one(select, "option", value=fields[name]).attributes))
    for name, value in fields.items():
        if name.startswith("cfg_"):
            one(doc, "input", name=name, value=value)
    return doc


def contrasted_variants(browser, admin):
    """T042. Una variante copiada en dos pestañas y dos idiomas. Prevalece el último envío confirmado."""
    from pruebas.idioma_case import elements
    from pruebas.paginacion_case import one
    from servidor.administracion.configuracion import effective_settings, parse_settings, template_variant
    from servidor.administracion.models import Project
    from servidor.administracion.proyectos import assign_topic, contrast_activation
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    assign_topic(user=admin, projects=[], code="riberas", title="Riberas", title_en="Riverbanks")
    before, movements = activation_counts(), list(FounderEvent.objects.values())
    es, en = (activation_tab(browser, lang) for lang in ("es", "en"))

    # Proyecto de origen de la variante, con su propia investigación.
    base = dict(activation_id=activation_id(es.get("/nueva/")), question="¿Qué especies ocupan la ribera?",
                context="Tramo ficticio", topic="riberas", cfg_initial_depth="3", cfg_token_forecast="automatic")
    source = submit(es, "/nueva/", base)
    check.assertEqual(source.status_code, 302)
    origin = Project.objects.get(pk=source.url.split("/")[2])
    origin_state = origin.settings_snapshot, list(timeline(origin.pk).values())

    # Un solo formulario abierto en dos pestañas. Copiar la variante no confirma nada.
    form = dict(activation_id=activation_id(en.get("/nueva/")), question="¿Cuántos nidos hay en la ribera?",
                context="Censo de primavera", topic="riberas", variant=origin.pk)
    copied = submit(en, "/nueva/", dict(form, reuse="1"))
    check.assertEqual(copied.status_code, 200)
    check_summary(copied, "en", origin.settings_snapshot)
    kept_draft(copied, dict(form, cfg_initial_depth="3", cfg_token_forecast="automatic"), "en")
    draft_en = dict(form, cfg_initial_depth="3", cfg_token_forecast="automatic")
    draft_es = dict(form, cfg_initial_depth="5", cfg_token_forecast="0")
    settings_en, settings_es = parse_settings(draft_en)[0], parse_settings(draft_es)[0]
    for tab, draft, settings, lang in ((es, draft_es, settings_es, "es"), (en, draft_en, settings_en, "en")):
        for switch in ("en" if lang == "es" else "es", lang):
            preview = submit(tab, "/nueva/", dict(draft, language=switch))
            check.assertEqual(preview.status_code, 200)
            check_summary(preview, switch, effective_settings(settings))
            kept_draft(preview, draft, switch)
    check.assertEqual(tuple(a - b for a, b in zip(activation_counts(), before)), (1, 1, 1, 0, 1))

    # La pestaña inglesa confirma primero. La española conserva su edición y la contrasta.
    confirmed = submit(en, "/nueva/", draft_en)
    check.assertEqual(confirmed.status_code, 302)
    project = Project.objects.get(pk=confirmed.url.split("/")[2])
    state = project.settings_snapshot, list(timeline(project.pk).values())
    check.assertEqual(project.settings_snapshot, effective_settings(settings_en))
    check.assertEqual(template_variant(project.settings_snapshot), template_variant(origin.settings_snapshot))
    check.assertNotEqual(project.root_id, origin.root_id)
    check.assertEqual((project.root.author_id, project.context, project.classification.topic_id),
                      (f"admin-{admin.pk}", form["context"], "riberas"))
    contrast = contrast_activation(user=admin, form_id=draft_es["activation_id"], question=form["question"],
                                   context=form["context"], topic=form["topic"], overrides=settings_es)
    check.assertEqual((contrast["project_id"], contrast["same_submission"]), (project.pk, False))
    check.assertEqual(contrast["differences"], ("cfg_initial_depth", "cfg_token_forecast"))
    check.assertEqual(contrast["confirmed"]["variant"], template_variant(project.settings_snapshot))
    conflict = submit(es, "/nueva/", draft_es)
    check.assertEqual(conflict.status_code, 409)
    check.assertIn("otro contenido", conflict.content.decode())
    switched = submit(es, "/nueva/", dict(draft_es, retry="1", language="en"))
    check.assertEqual(switched.status_code, 200)
    check.assertIn("different content", switched.content.decode())
    for page, lang, depth, forecast in (
        (conflict, "es", "Profundidad inicial", "Consumo previsto de tokens"),
        (switched, "en", "Initial depth", "Estimated token usage"),
    ):
        doc = kept_draft(page, draft_es, lang)
        check_summary(page, lang, effective_settings(settings_es))
        alert = one(doc, role="alert")
        links = list(elements(alert, "a"))
        check.assertEqual([dict(link.attributes)["href"] for link in links],
                          ["#cfg_initial_depth", "#cfg_token_forecast"])
        check.assertIn(depth, links[0])
        check.assertIn("3 → 5", links[0])
        check.assertIn(forecast, links[1])
        check.assertIn("Automático → 0" if lang == "es" else "Automatic → 0", links[1])
        one(alert, "button", name="copy_draft", value="1", type="submit")
    corrected = submit(es, "/nueva/", dict(draft_en, retry="1", language="es"))
    check.assertEqual(corrected.status_code, 200)
    check.assertFalse(any(elements(kept_draft(corrected, draft_en, "es"), role="alert")))
    check.assertEqual((Project.objects.get(pk=project.pk).settings_snapshot, list(timeline(project.pk).values())),
                      state)

    # Reenviar lo confirmado desde cualquier pestaña devuelve la misma ficha.
    for tab in (es, en):
        check.assertEqual(submit(tab, "/nueva/", draft_en).url, confirmed.url)
    # La edición española solo se publica desde un formulario nuevo, como otro proyecto.
    for extra in (dict(language="en"), dict(restore="1"), dict(copy_draft=["1", "1"])):
        check.assertEqual(submit(es, "/nueva/", draft_es | dict(retry="1", copy_draft="1") | extra).status_code, 400)
    new_form = submit(es, "/nueva/", dict(draft_es, retry="1", copy_draft="1"))
    check.assertEqual(new_form.status_code, 200)
    fresh = dict(draft_es, activation_id=activation_id(new_form))
    check.assertNotEqual(fresh["activation_id"], form["activation_id"])
    check.assertFalse(any(elements(kept_draft(new_form, fresh, "es"), role="alert")))
    check.assertEqual(tuple(a - b for a, b in zip(activation_counts(), before)), (2, 2, 2, 0, 2))
    other = submit(es, "/nueva/", fresh)
    check.assertEqual(other.status_code, 302)
    twin = Project.objects.get(pk=other.url.split("/")[2])
    check.assertNotIn(twin.root_id, (project.root_id, origin.root_id))
    check.assertEqual(twin.settings_snapshot, effective_settings(settings_es))
    check.assertEqual((twin.root.author_id, twin.classification.topic_id), (f"admin-{admin.pk}", "riberas"))
    project.refresh_from_db()
    origin.refresh_from_db()
    check.assertEqual((project.settings_snapshot, list(timeline(project.pk).values())), state)
    check.assertEqual((origin.settings_snapshot, list(timeline(origin.pk).values())), origin_state)
    check.assertEqual(tuple(a - b for a, b in zip(activation_counts(), before)), (3, 3, 3, 0, 3))
    check.assertEqual(list(FounderEvent.objects.values()), movements)
    print("T042 · 2 pestañas · 2 idiomas · 1 conflicto conservado · último envío intacto")


def inspect_activation(response, fields, language, error=None, *, conflict=False):
    from pruebas.idioma_case import elements
    from pruebas.paginacion_case import one
    from servidor.administracion.configuracion import effective_settings

    check.assertIn("no-store", response.headers["Cache-Control"])
    check.assertEqual(response["Content-Language"], language)
    body = response.content.decode()
    doc = parse_html(body)
    check.assertIn(("lang", language), doc.attributes)
    other = "es" if language == "en" else "en"
    switch = one(doc, "button", form="activation", name="language", value=other)
    check.assertIn("formnovalidate", dict(switch.attributes))
    returned = dict(activation_id=activation_id(response))
    if fields:
        check.assertEqual(returned["activation_id"], fields["activation_id"])
    for name in ("question", "context"):
        value = re.search(rf'<textarea id="{name}"[^>]*>\n(.*?)</textarea>', body, re.S)[1]
        returned[name] = unescape(value)
        check.assertEqual(returned[name], fields.get(name, "").replace("\r\n", "\n"))
    for name in ("topic_title", "topic_title_en"):
        returned[name] = dict(one(doc, "input", name=name).attributes)["value"]
        check.assertEqual(returned[name], fields.get(name, ""))
    selected = [dict(n.attributes)["value"] for n in elements(one(doc, "select", id="topic"), "option")
                if "selected" in dict(n.attributes)]
    check.assertEqual(selected, [fields.get("topic", "")])
    returned["topic"] = selected[0]
    check.assertEqual(any(elements(doc, role="alert")), bool(error))
    check.assertEqual(any(elements(doc, "input", name="retry")), bool(error))
    if error:
        returned["retry"] = dict(one(doc, "input", name="retry").attributes)["value"]
        check.assertEqual(returned["retry"], "1")
        alert = one(doc, role="alert")
        check.assertIn(error, alert)
        if conflict:
            one(alert, "a", href="/nueva/")
        else:
            link = one(alert, "a")
            target = one(doc, id=dict(link.attributes)["href"][1:], **{"aria-invalid": "true"})
            check.assertIn("activation-error", dict(target.attributes)["aria-describedby"].split())
    check.assertFalse(any(elements(doc, "script")))
    check_summary(response, language, effective_settings())
    return returned

def activation_form(browser, admin):
    """Vista 19. El selector de idioma envía el mismo formulario sin publicar su contenido."""
    from pruebas.paginacion_case import one
    from servidor.administracion.configuracion import effective_settings
    from servidor.administracion.models import Project, ProjectTopic, ResearchTopic
    from servidor.administracion.proyectos import assign_topic
    from servidor.investigacion.models import ResearchEvent

    assign_topic(user=admin, projects=[], code="lagos", title="Lagos", title_en="Lakes")
    assign_topic(user=admin, projects=[], code="suelo", title="Suelo", title_en="Soil")
    initial = browser.get("/nueva/")
    attempt = inspect_activation(initial, {}, "es")["activation_id"]
    check.assertIn("Investigación general", initial.content.decode())
    snapshot = effective_settings()
    snapshot["budget"]["daily_founder_tokens"] = 0
    with patch("servidor.administracion.vistas.effective_settings", return_value=snapshot):
        check_summary(browser.get("/nueva/"), "es", snapshot)

    draft = dict(activation_id=attempt, question="\n ¿Qué cambia en el río?  ", context="\r\nDatos <b>ficticios</b> & agua\r\n  ",
                 topic="+", topic_title='Ríos "del sur"', topic_title_en="Southern rivers")
    before, session = activation_counts(), dict(browser.session)
    scenarios = [
        (draft, None),
        (dict(activation_id=attempt, context=draft["context"]), None),
        (dict(draft, question="  "), ("Escribe una pregunta", "Enter a question")),
        (dict(draft, topic="ausente"), ("ya no está disponible", "no longer available")),
        (dict(draft, context="x" * 16001), ("16.000 caracteres", "16,000 characters")),
        (dict(draft, question="x" * 2001), ("Escribe una pregunta", "Enter a question")),
        (dict(draft, topic_title="Lagos"), ("coincide con otro tema", "matches another topic")),
        (dict(draft, topic_title_en="x" * 161), ("160 caracteres", "160 characters")),
    ]

    def translate(fields, errors):
        if errors:
            failed = submit(browser, "/nueva/", fields)
            check.assertEqual(failed.status_code, 400)
            fields = inspect_activation(failed, fields, "es", errors[0])
        for lang, message in (("en", errors[1] if errors else None), ("es", errors[0] if errors else None)):
            switched = submit(browser, "/nueva/", dict(fields, language=lang))
            check.assertEqual(switched.status_code, 200)
            check.assertEqual(browser.cookies[portal.LANGUAGE_COOKIE_NAME].value, lang)
            fields = inspect_activation(switched, fields, lang, message)
        return fields

    for fields, errors in scenarios:
        translate(fields, errors)
    # Tras corregir el aviso, cambiar de idioma tampoco debe activar.
    missing = translate(dict(draft, topic_title=" "), ("Escribe el nombre", "Enter a name"))
    fixed = dict(missing, topic="lagos")
    switched = submit(browser, "/nueva/", dict(fixed, language="en"))
    fixed = inspect_activation(switched, fixed, "en")
    check.assertIn('lang="en" selected>Lakes</option>', switched.content.decode())
    for invalid in (dict(language=["en", "es"]), dict(language=""), dict(language="fr"),
                    dict(topic=["lagos", ""]), dict(question=["Una", "Otra"]), dict(context=["A", "B"])):
        check.assertEqual(submit(browser, "/nueva/", dict(draft, **invalid)).status_code, 400)
    check.assertEqual(activation_counts(), before)
    check.assertEqual(dict(browser.session), session)
    for page in (client().get("/"), browser.get("/nueva/")):
        check.assertNotIn("¿Qué cambia", page.content.decode())
        check.assertNotIn("Southern rivers", page.content.decode())

    # Los nombres escritos al explorar la opción nueva no cambian el tema elegido.
    chosen = submit(browser, "/nueva/", fixed)
    check.assertEqual(chosen.status_code, 302)
    project = Project.objects.get(pk=chosen.url.split("/")[2])
    check.assertEqual(project.classification.topic_id, "lagos")
    check.assertEqual(project.root.text, draft["question"].strip())
    check.assertEqual(project.context, draft["context"].strip())
    check.assertEqual(ResearchTopic.objects.count(), before[-2])
    check.assertIn("Lakes", browser.get(chosen.url).content.decode())
    after = activation_counts()
    check.assertEqual(tuple(a - b for a, b in zip(after, before)), (1, 1, 1, 0, 1))
    # El navegador reenvía el mismo intento firmado. Una respuesta 409 debe
    # conservar la raíz y la ronda completas, incluso si se solicita otro tema.
    def original():
        current = Project.objects.select_related("root", "classification").get(pk=project.pk)
        return (current.root_id, current.root.version, current.root.text, current.context,
                current.classification.topic_id, list(ResearchEvent.objects.filter(project_id=project.pk).values()))

    saved = original()
    start, = saved[-1]
    check.assertEqual((start["kind"], start["event_id"]), ("round.start", project.root_id))
    for different in (dict(question="¿Y en otro río?"), dict(context="Otra orilla"),
                      dict(topic="suelo"), dict(topic="+", topic_title="Marismas", topic_title_en="Marshes")):
        rejected = submit(browser, "/nueva/", dict(fixed, **different))
        check.assertEqual(rejected.status_code, 409)
        check.assertEqual(original(), saved)
        check.assertEqual(activation_counts(), after)
    retry = dict(fixed, question=" " + project.root.text + "\r\n", context="\r\n" + project.context + " ")
    check.assertEqual(submit(browser, "/nueva/", retry).url, chosen.url)
    check.assertEqual(original(), saved)
    check.assertEqual(activation_counts(), after)
    changed = dict(fixed, context="Otra orilla")
    conflict = submit(browser, "/nueva/", changed)
    check.assertEqual(conflict.status_code, 409)
    changed = inspect_activation(conflict, changed, "en", "different content", conflict=True)
    switched = submit(browser, "/nueva/", dict(changed, language="es"))
    changed = inspect_activation(switched, changed, "es", "otro contenido", conflict=True)
    restored = dict(changed, context=fixed["context"])
    restored = inspect_activation(submit(browser, "/nueva/", dict(restored, language="en")), restored, "en")
    check.assertEqual(submit(browser, "/nueva/", restored).url, chosen.url)
    check.assertEqual(activation_counts(), after)

    # Mismo contenido en un formulario nuevo. Cada intento conserva su propio historial.
    other_tab = client()
    other_tab.force_login(admin)
    fresh_form = other_tab.get("/nueva/", HTTP_ACCEPT_LANGUAGE="en")
    check.assertEqual((initial["Content-Language"], fresh_form["Content-Language"]), ("es", "en"))
    repeat = dict(fixed, activation_id=activation_id(fresh_form))
    check.assertNotEqual(repeat["activation_id"], attempt)
    repeated = submit(other_tab, "/nueva/", repeat)
    check.assertEqual(repeated.status_code, 302)
    check.assertNotEqual(repeated.url, chosen.url)
    twin = Project.objects.get(pk=repeated.url.split("/")[2])
    check.assertNotEqual(twin.root_id, project.root_id)
    check.assertEqual((twin.root.text, twin.context, twin.classification.topic_id),
                      (project.root.text, project.context, project.classification.topic_id))
    for fields, url in ((fixed, chosen.url), (repeat, repeated.url)):
        check.assertEqual(submit(browser, "/nueva/", fields).url, url)
    check.assertEqual(tuple(a - b for a, b in zip(activation_counts(), after)), (1, 1, 1, 0, 1))

    # Envío del navegador con '+' como código de tema nuevo y saltos CRLF.
    new_topic = dict(draft, activation_id=activation_id(browser.get("/nueva/")), topic_title="")
    failed = submit(browser, "/nueva/", new_topic)
    check.assertEqual(failed.status_code, 400)
    new_topic = inspect_activation(failed, new_topic, "en", "Enter a name")
    new_topic["topic_title"] = draft["topic_title"]
    encoded = dict(new_topic, csrfmiddlewaretoken=browser.cookies[portal.CSRF_COOKIE_NAME].value)
    for name in ("question", "context"):
        encoded[name] = encoded[name].replace("\n", "\r\n")
    fresh = browser.post("/nueva/", urlencode(encoded), content_type="application/x-www-form-urlencoded")
    check.assertEqual(fresh.status_code, 302)
    check.assertEqual(submit(browser, "/nueva/", new_topic).url, fresh.url)
    check.assertEqual(ProjectTopic.objects.get(project_id=fresh.url.split("/")[2]).topic_id, "rios-del-sur")
    general = submit(browser, "/nueva/", dict(draft, topic="", activation_id=activation_id(browser.get("/nueva/"))))
    check.assertEqual(general.status_code, 302)
    check.assertFalse(ProjectTopic.objects.filter(project_id=general.url.split("/")[2]).exists())
    public = client()
    for url in (chosen.url, fresh.url, general.url):
        check.assertIn(url, public.get("/").content.decode())
    filtered = public.get("/?tema=rios-del-sur").content.decode()
    check.assertIn(fresh.url, filtered)
    check.assertNotIn(chosen.url, filtered)
    check.assertNotIn(general.url, filtered)

    # El navegador envía CRLF por cada salto visible. Los límites se aplican al texto normalizado.
    maximum = dict(activation_id=activation_id(browser.get("/nueva/")),
                   question="Q\r\n" + "a" * 1998, context="C\r\n" + "b" * 15998)
    inspect_activation(submit(browser, "/nueva/", dict(maximum, language="es")), maximum, "es")
    created = submit(browser, "/nueva/", maximum)
    check.assertEqual(created.status_code, 302)
    limit = Project.objects.get(pk=created.url.split("/")[2])
    check.assertEqual((len(limit.root.text), len(limit.context)), (2000, 16000))
    check.assertEqual(ResearchEvent.objects.get(project_id=limit.pk, kind="round.start").data["background"],
                      limit.context)

    # Sin contexto ni traducción. Solo «Crear un tema nuevo» necesita el nombre.
    for language, name, message in (("es", "Deltas", "Escribe el nombre del tema nuevo."),
                                    ("en", "Dunes", "Enter a name for the new topic.")):
        tab = client()
        tab.cookies.update(browser.cookies)
        tab.cookies[portal.LANGUAGE_COOKIE_NAME] = language
        for topic, expected in (("", None), ("lagos", "lagos"), ("+", name.lower())):
            fields = dict(activation_id=activation_id(tab.get("/nueva/")), question="¿Qué cambia?", topic=topic)
            if topic == "+":
                before = activation_counts()
                failed = submit(tab, "/nueva/", fields)
                check.assertEqual(failed.status_code, 400)
                fields = inspect_activation(failed, fields, language, message)
                one(parse_html(failed.content.decode()), "a", href="#topic_title")
                check.assertEqual(activation_counts(), before)
                fields["topic_title"] = name
            created = submit(tab, "/nueva/", fields)
            check.assertEqual((created.status_code, created["Content-Language"]), (302, language))
            project = Project.objects.get(pk=created.url.split("/")[2])
            check.assertEqual(project.context, "")
            linked = ProjectTopic.objects.filter(project=project).values_list("topic_id", flat=True).first()
            check.assertEqual(linked, expected)


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    if sys.argv[2:] == ["--postgresql"]:
        _configure(directory, engine="postgresql")
        try:
            if connection.introspection.table_names():
                raise RuntimeError("La base desechable de La Horda debe estar vacía")
            call_command("migrate", verbosity=0)
            browser, admin = administrator()
            with transaction.atomic():
                contrasted_variants(browser, admin)
                transaction.set_rollback(True)
            competing_questions(browser, admin)
        finally:
            connection.close()
    else:
        setup(directory)
        activation()
