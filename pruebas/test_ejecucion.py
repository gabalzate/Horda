"""La Horda · J04, J23 y J28. Panel, permisos y kit local sobre SQLite privado."""
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from importlib.util import find_spec
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from threading import Event, current_thread
from time import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4


@unittest.skipUnless(find_spec("django"), "Falta Django")
class ExecutionTests(unittest.TestCase):
    def test_start_and_recovery(self):
        with tempfile.TemporaryDirectory(prefix="ejecucion-") as root:
            for step in ("start", "recover"):
                result = subprocess.run(
                    [sys.executable, "-B", "-W", "error", "-m", "pruebas.test_ejecucion", root, step],
                    cwd=Path(__file__).resolve().parents[1], env={"TMPDIR": root, "PATH": os.defpath,
                    "LA_HORDA_SOLO_FICTICIOS": "1"}, text=True, capture_output=True, timeout=70)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("OK " + step, result.stdout)


def access():
    from django.contrib.auth import get_user_model
    from pruebas.portal_case import administrator, check, client, submit
    from servidor import portal
    from servidor.administracion.proyectos import activate
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    browser, admin = administrator()
    project = activate(user=admin, question="¿Cuánto tarda la ruta Norte?")
    base = f"/gestion/p/{project.pk}/"
    urls = ["/gestion/fundadores/", base + "fundadores/"]
    denied = 0
    for english in (False, True):
        lang = "en" if english else "es"
        browser.cookies[portal.LANGUAGE_COOKIE_NAME] = lang
        for url in urls:
            page = browser.get(url)
            check.assertIn("Check availability" if english else "Comprobar disponibilidad", page.content.decode())
            check.assertIn("no-store", page["Cache-Control"])
        for staff in (False, True):
            visitor = client()
            if staff:
                visitor.force_login(get_user_model().objects.create_user(username=lang, is_staff=True))
            visitor.cookies[portal.LANGUAGE_COOKIE_NAME] = lang
            visitor.get("/entrar/")
            page = visitor.get(f"/p/{project.pk}/")
            check.assertEqual(page.status_code, 200)
            check.assertNotIn('id="inicio-estado"', page.content.decode())
            for url in urls:
                check.assertEqual(visitor.get(url).status_code, 403)
                check.assertEqual(submit(visitor, url, {"is_superuser": "1"}).status_code, 403)
                denied += 2
            check.assertEqual(submit(visitor, base + "iniciar/", {"event_id": project.root_id}).status_code, 403)
            denied += 1
    check.assertFalse(FounderEvent.objects.exists())
    check.assertEqual(timeline(project.pk).get().kind, "round.start")
    print(denied, "denegaciones · 0 movimientos")


def connections(root, identities, admin, clock):
    from kit import planificar
    from kit.nucleo import identidad
    from servidor.agentes import catalogo, fundadores
    from django.core.exceptions import PermissionDenied
    from pruebas.portal_case import check

    issuer = root / "emisor"
    public = identidad.keypair(issuer)

    def sign(payload):
        return identidad.sign(issuer, payload)

    links = {}
    for name, model in catalogo.profiles().items():
        runner = planificar.open_runner(root / "perfiles" / name.lower(), name.lower(), identities[name], web_key=public,
                                        capacity=1, model=model, clock=clock)
        if name == "Atlas":
            with check.assertRaises(PermissionDenied):
                fundadores.pair_runner("Nara", runner, user=admin, sign=check.fail)
        links[name] = fundadores.pair_runner(name, runner, user=admin, sign=sign)
    return links


def exercise(root):
    from django.core.exceptions import PermissionDenied
    from django.db import connection
    from django.test.html import parse_html
    from kit import planificar
    from pruebas.asignacion_aportes_case import simultaneous
    from pruebas.idioma_selector import elements
    from pruebas.paginacion_case import href, one
    from pruebas.panel_case import pause
    from pruebas.portal_case import activation_id, activation_tab, administrator, check, check_summary, client, submit
    from servidor import portal
    from servidor.administracion.configuracion import effective_settings
    from servidor.administracion.models import Project
    from servidor.administracion.proyectos import activate
    from servidor.agentes import ejecucion, fundadores, mercado, planificacion
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline
    from servidor.telemetria.models import QuestionEvent

    browser, admin = administrator()
    global_url = "/gestion/fundadores/"
    check.assertIn(f'href="{global_url}"', browser.get("/").content.decode())
    page = browser.get(global_url)
    check.assertEqual(page.status_code, 200)
    check.assertIn("Límite diario por definir", page.content.decode())
    check.assertIn('name="daily_tokens" value=""', page.content.decode())
    sample = uuid4().hex[:8]
    form = dict(activation_id=activation_id(browser.get("/nueva/")),
                question=f"¿Cuánto tarda el tranvía de Isla {sample}?", context="Dos estaciones ficticias",
                cfg_initial_depth="3", cfg_edition_frequency="Mensual")
    expected = effective_settings({"tree": {"initial_depth": 3}, "publication": {"edition_frequency": "Mensual"}})
    check_summary(submit(browser, "/nueva/", dict(form, preview="1")), "es", expected)
    check.assertFalse(Project.objects.exists())
    check.assertFalse(FounderEvent.objects.exists())
    path = submit(browser, "/nueva/", form).url
    project = Project.objects.get()
    check.assertEqual(project.settings_snapshot, expected)
    pid, eid = project.pk, project.root_id
    check.assertEqual(path, f"/p/{pid}/")
    rows = timeline(pid)
    opening = rows.get()
    limits = dict(estimated_minutes=6, estimated_tokens=90, margin=10)
    data = dict(event_id=eid, target_version="V1", allow_children=True, **limits)
    panel = "/gestion" + path
    manage = href(one(parse_html(browser.get(path).content.decode()), "a", href=panel + "fundadores/"))
    start = panel + "iniciar/"
    back = path + "?vista=red&pregunta=P1"
    fund = one(parse_html(browser.get(manage).content.decode()), "form", id="fund", method="post")
    check.assertEqual(dict(fund.attributes)["action"], manage)
    check.assertIn(manage, browser.get(global_url).content.decode())
    check.assertEqual(browser.get(start).status_code, 405)
    check.assertEqual(browser.post(start, data).status_code, 403)
    check.assertEqual(browser.post(manage, {}).status_code, 403)

    def post(action, fields, expected=200):
        response = browser.post(panel, dict(action=action, data=fields), content_type="application/json",
                                HTTP_X_CSRFTOKEN=browser.cookies[portal.CSRF_COOKIE_NAME].value)
        check.assertEqual(response.status_code, expected, response.content[:200])
        return response.json() if expected != 403 else None

    def read():
        return post("execution_status", dict(event_id=eid))

    check.assertEqual(read()["status"], "authorization_required")
    check.assertEqual(browser.post(panel, dict(action="start", data=data),
                                   content_type="application/json").status_code, 403)
    with check.assertRaises(PermissionDenied):
        ejecucion.start(pid, eid, user=client().get("/").wsgi_request.user, **limits)
    check.assertEqual(post("start", data)["status"], "fund_not_configured")
    check.assertEqual(rows.get(), opening)
    check.assertFalse(FounderEvent.objects.exists())

    kit = root / "perfiles"
    # Cada instalación tiene una única selección activa. Mantener una por titular.
    kit.mkdir(mode=0o700)
    identities = {}
    for profile in expected["founders"]["profiles"]:
        name = profile["name"]
        directory = kit / name.lower()
        directory.mkdir(mode=0o700)
        installed = planificar.distribution(directory)
        identities[name] = installed.open_profile(directory / "kit", name.lower()).agent_id
    now = int(time())
    policy = dict(daily_tokens=900, period_start=datetime.fromtimestamp(now - 60, UTC).strftime("%Y-%m-%dT%H:%M"),
                  period_end=datetime.fromtimestamp(now + 86400, UTC).strftime("%Y-%m-%dT%H:%M"))
    for name, uid in identities.items():
        policy["identity_" + name] = uid
        policy["limit_" + name] = 400
    for bad in (dict(daily_tokens=""), dict(limit_Atlas=901), dict(limit_Iris=""),
                dict(identity_Lira=identities["Vega"]), dict(period_end=policy["period_start"]),
                dict(included_only=False), dict(last_seen=now), dict(inference_authorized=True)):
        check.assertEqual(submit(browser, manage, policy | bad).status_code, 400)
    check.assertFalse(FounderEvent.objects.exists())
    configured = submit(browser, manage, policy)
    check.assertEqual(configured.url, manage)
    managed = parse_html(browser.get(configured.url).content.decode())
    back = href(one(managed, "a", href=back))
    offline = browser.get(back).content.decode()
    check.assertIn("Conecta al menos dos fundadores", offline)
    check.assertNotIn('id="iniciar-investigacion"', offline)
    check.assertEqual(submit(browser, global_url, policy).url, global_url)
    check.assertEqual(submit(browser, manage, dict(policy, daily_tokens=901)).status_code, 400)
    check.assertEqual(FounderEvent.objects.get().data["identities"], identities)
    check.assertEqual(FounderEvent.objects.get().data["individual"], dict.fromkeys(identities.values(), 400))
    confirm = dict(data, allow_children="1")
    check.assertIn("0 / 5 conectados", browser.get(manage).content.decode())
    check.assertEqual(submit(browser, start, confirm).status_code, 409)
    check.assertEqual(post("start", data)["status"], "founders_offline")
    links = connections(root, identities, admin, lambda: datetime.fromtimestamp(now - 4, UTC).isoformat())
    with check.assertRaises(ValueError):
        fundadores.record_connections({"Atlas": links["Atlas"].ficha()}, user=admin)
    with check.assertRaises(PermissionDenied):
        fundadores.record_connections({"Atlas": links["Nara"]}, user=admin)
    check.assertTrue(fundadores.record_connections(links, user=admin))
    check.assertFalse(fundadores.record_connections(links, user=admin))
    page = browser.get(manage).content.decode()
    for field in ("5 / 5 conectados", "Volver a P1", "Iniciar investigación", start, eid, *identities.values()):
        check.assertIn(field, page)
    check.assertNotIn(str(root), page)
    check.assertNotIn("PRIVATE KEY", page)
    for name in ("Atlas", "Nara", "Vega", "Lira"):
        links[name].cerrar()
    check.assertTrue(fundadores.record_connections(links, user=admin))
    check.assertIn("1 / 5 conectados", browser.get(manage).content.decode())
    check.assertEqual(submit(browser, start, confirm).status_code, 409)
    with patch.object(fundadores, "time", return_value=now + 91):
        check.assertIn("0 / 5 conectados", browser.get(manage).content.decode())
        check.assertEqual(submit(browser, start, confirm).status_code, 409)
    # Reservar dos instantes de latido del kit sin adelantar el reloj del fondo.
    clock = Mock(return_value=datetime.fromtimestamp(int(time()) - 3, UTC).isoformat())
    links = connections(root, identities, admin, clock)
    check.assertTrue(fundadores.record_connections(links, user=admin))

    def start_form(url, current, lang, *, previous=False):
        page = activation_tab(browser, lang).get(url)
        check.assertEqual((page.status_code, page["Content-Language"]), (200, lang))
        doc = parse_html(page.content.decode())
        form = one(doc, "form", id="inicio-investigacion", method="post")
        button = one(form, "button", type="submit", id="iniciar-investigacion")
        check.assertIn("Start research on P1" if lang == "en" else "Iniciar investigación en P1", button)
        one(form, id=dict(button.attributes)["aria-describedby"])
        child = one(form, "input", name="allow_children", type="checkbox", value="1")
        check.assertNotIn("checked", dict(child.attributes))
        values = {a["name"]: a["value"] for field in elements(form, "input")
                  if (a := dict(field.attributes))["type"] != "checkbox"}
        check.assertTrue(values.pop("csrfmiddlewaretoken"))
        check.assertEqual((values["event_id"], values["target_version"]), (current.root_id, "V1"))
        for name, amount in limits.items():
            control = one(form, "input", name=name, type="number", min="1")
            check.assertIn("readonly" if previous else "required", dict(control.attributes))
            check.assertEqual(values[name], str(amount) if previous else "")
        return dict(form.attributes)["action"], dict(values, **limits)

    for lang in ("es", "en"):
        endpoint, inputs = start_form(back, project, lang)
        check.assertEqual((endpoint, inputs), (start, dict(event_id=eid, target_version="V1", **limits)))
    check.assertNotIn('id="inicio-investigacion"', client().get(back).content.decode())
    confirm = dict(inputs, allow_children="1")
    history = browser.get(path, {"corte": opening.sequence})
    check.assertEqual(history.status_code, 200)
    check.assertNotIn('id="inicio-estado"', history.content.decode())
    with patch.object(ejecucion, "start", return_value=dict(execution_id=None, status="unknown")):
        failed = submit(browser, endpoint, confirm)
        check.assertEqual(failed.status_code, 409)
        check.assertNotIn("Permiso local registrado", failed.content.decode())
        one(parse_html(failed.content.decode()), role="alert")
    with patch.object(ejecucion, "status", return_value=dict(execution_id=None, status="unknown")):
        notice = one(parse_html(browser.get(back).content.decode()), id="inicio-estado")
        check.assertNotIn("Permiso local registrado", notice)
        check.assertFalse(any(elements(notice, "form")))
    short = submit(browser, endpoint, dict(confirm, estimated_tokens=400))
    check.assertEqual(short.status_code, 409)
    check.assertIn("límites de tokens para dos autores", short.content.decode())
    one(parse_html(short.content.decode()), "a", href=back)
    check.assertEqual(submit(browser, start, dict(confirm, target_version="V2")).status_code, 409)
    check.assertEqual(submit(browser, start, dict(confirm, inference_authorized=True)).status_code, 400)
    check.assertEqual(submit(browser, start, dict(confirm, margin=[1, 10])).status_code, 400)
    check.assertEqual(len(set(identities.values())), 5)
    balance = fundadores.summary(user=admin)
    check.assertEqual((balance["daily_founder_tokens"], balance["available_tokens"]), (900, 900))
    check.assertEqual((balance["confirmed_tokens"], balance["reserved_tokens"], balance["spent_micros"],
                       balance["reserved_micros"]), (0, 0, 0, 0))
    check.assertFalse(balance["inference_authorized"])
    check.assertEqual(read()["status"], "authorization_required")
    check.assertEqual(rows.get(), opening)
    legacy = effective_settings()
    legacy["template"].update(id="anterior", version=3)
    legacy["autonomy"]["mode"] = "manual"
    with patch("servidor.administracion.proyectos.effective_settings", return_value=legacy):
        other = activate(user=admin, question=form["question"])
    post("start", dict(data, event_id=other.root_id), 409)
    post("start", dict(data, target_version="V2"), 409)
    post("start", dict(data, margin=True), 400)
    post("start", dict(data, inference_authorized=True), 400)
    check.assertEqual(rows.get(), opening)

    # Una ronda manual previa no concede ningún permiso de ejecución.
    prior = planificacion.enable(other.pk, other.root_id, user=admin, **limits)
    manual_url, manual_fields = start_form(f"/p/{other.pk}/", other, "es", previous=True)
    other_page = f"/gestion/p/{other.pk}/fundadores/"
    check.assertIn("aún no tiene permiso", browser.get(other_page).content.decode())
    check.assertEqual(submit(browser, start, dict(confirm, event_id=other.root_id)).status_code, 409)
    old = timeline(other.pk)
    before = list(old.values())
    check.assertIsNone(ejecucion.status(other.pk, other.root_id, user=admin)["execution_id"])
    # La conexión de Iris y la oferta manual no bastan para ejecutar.
    check.assertIsNone(ejecucion.next_assignment(other.pk, [(other.root_id, identities["Iris"])],
                                                 user=admin, links=links))
    check.assertEqual(list(old.values()), before)
    with patch.object(ejecucion, "append", side_effect=RuntimeError("corte tras publicar")):
        with check.assertRaises(RuntimeError):
            ejecucion.start(pid, user=admin, **data)
    check.assertEqual(rows.get(), opening)

    def records():
        return list(rows.values()), list(FounderEvent.objects.order_by("sequence").values())

    for lang in ("es", "en"):
        tab = activation_tab(browser, lang)
        redirect = submit(tab, endpoint, confirm)
        check.assertEqual((redirect.status_code, redirect.url), (302, back))
        if lang == "es":
            started = records()
        for _ in range(2):
            notice = one(parse_html(tab.get(redirect.url).content.decode()), id="inicio-estado")
            check.assertIn("Local permission recorded" if lang == "en" else "Permiso local registrado", notice)
            check.assertFalse(any(elements(notice, "form")))
            check.assertEqual(records(), started)
    first = read()
    for field in ("task_id", "task_version"):
        check.assertIn(first[field], str(notice))
    check.assertIn(first["execution_id"], browser.get(manage).content.decode())
    check.assertNotIn(first["execution_id"], browser.get(other_page).content.decode())
    check.assertIn("aún no tiene permiso", browser.get(other_page).content.decode())
    check.assertEqual(first, post("start", data))
    check.assertEqual(first, read())
    check.assertEqual((first["status"], first["question_id"], first["target_version"]), ("open", "P1", "V1"))
    check.assertFalse(first["inference_authorized"])
    check.assertEqual(first["origin"], dict(kind="administrator", depth=0))
    check.assertEqual(first["template"], project.settings_snapshot["template"])
    check.assertEqual(first["mode"], project.settings_snapshot["autonomy"]["mode"])
    post("start", dict(data, margin=12), 409)
    check.assertEqual(submit(browser, "/nueva/", form).url, path)
    check.assertEqual(Project.objects.get(pk=pid).settings_snapshot, project.settings_snapshot)
    check.assertEqual(QuestionEvent.objects.get(project_id=pid).pk, eid)
    check.assertEqual(rows.get(kind="round.start").data, opening.data)
    check.assertEqual(rows.get(kind="execution.start").pk.hex, first["execution_id"])
    check.assertEqual(rows.get(kind="market.publish").data["task_id"], first["task_id"])
    check.assertEqual(list(FounderEvent.objects.order_by("sequence").values_list("kind", flat=True)),
                      ["connect", "presence", "presence", "presence"])

    # Dos conexiones ganan el mismo acuse y reutilizan la oferta manual.
    def begin(_):
        return ejecucion.start(other.pk, other.root_id, user=admin, **limits)

    a, b = simultaneous(begin, range(2))
    check.assertEqual(a, b)
    check.assertNotEqual(a["execution_id"], first["execution_id"])
    check.assertEqual(a["task_id"], prior["task_id"])
    check.assertEqual((a["mode"], a["template"]), ("manual", legacy["template"]))
    check.assertEqual(Project.objects.get(pk=other.pk).settings_snapshot, legacy)
    check.assertEqual(list(old.values())[:-1], before)
    check.assertEqual(old.get(kind="execution.start").pk.hex, a["execution_id"])
    check.assertEqual(submit(browser, manual_url, manual_fields).url, f"/p/{other.pk}/?vista=red&pregunta=P1")
    check.assertEqual(ejecucion.status(other.pk, other.root_id, user=admin), a)
    check.assertEqual(old.filter(kind="market.publish").count(), 1)

    def execute(action, payload):
        return planificar.execute(kit / payload.get("agent", "atlas"), action, payload, review=lambda _: True)

    def assignment(name):
        return execute("encargo", dict(project_id=pid, event_id=eid, agent=name.lower(), identity=identities[name]))

    pause(project, admin, "pause")
    paused_page = parse_html(browser.get(back).content.decode())
    one(paused_page, "a", href=panel + "#pauses")
    check.assertFalse(any(elements(paused_page, id="inicio-investigacion")))
    check.assertEqual(post("start", data)["status"], "paused")
    paused = execute("observar", dict(project_id=pid))
    check.assertEqual(paused, post("observe", {}))
    check.assertEqual(paused["steps"][0]["action"], "resume_project")
    check.assertIsNone(paused["measured_tokens"])
    check.assertEqual(assignment("Atlas"), dict(status="paused"))
    pause(project, admin, "resume")
    task = assignment("Atlas")
    for field in ("project_id", "target_version", "task_id", "task_version"):
        check.assertEqual(task[field], first[field])
    check.assertEqual((task["channel_id"], task["text"]), (eid, form["question"]))
    check.assertEqual(rows.filter(kind="market.publish").count(), 1)

    def advance(operation, **fields):
        return post(operation, dict(event_id=eid, request_id=uuid4().hex, cut=read()["cut"], input=fields))

    def checkpoint(phase, action, proposals, comments, responsible):
        cut = read()["cut"]
        report = execute("observar", dict(project_id=pid, cut=cut))
        check.assertEqual(report, post("observe", dict(cut=cut)))
        check.assertEqual((report["project_id"], report["cut"]), (pid, cut))
        step = report["steps"][0]
        check.assertEqual((step["phase"], step["action"], step["responsible"]), (phase, action, responsible))
        check.assertEqual((step["activity"]["proposals"], step["activity"]["comments"]), (proposals, comments))
        check.assertTrue(step["reason"] and step["next"])
        return report

    originals = []
    for name, mode, goal, activity, criterion in (
            ("Atlas", "rest", "Cronometrar los recorridos", "Medir el trayecto completo", "Dos registros por día"),
            ("Nara", "mcp", "Comparar horas de salida y llegada", "Revisar horarios", "Cotejar ambos sentidos")):
        duration = "90 min" if name == "Atlas" else "1,5 h"
        assumption = f"Duración = {duration} · Isla {sample} · 2026-03"
        payload = dict(project_id=pid, event_id=eid, agent=name.lower(), identity=identities[name], alias=name,
                       transport=mode, minutes=60, request_id=uuid4().hex, proposal=dict(
                           general_objective=f"{goal} en Isla {sample}", specific_objectives=[goal],
                           schema_version=2, activities=[dict(objective_index=0, text=activity, criterion=criterion)],
                           assumptions=[assumption], sources=[]))
        ack = execute("proponer", payload)
        original = rows.get(kind="round.initial", actor_id=identities[name])
        check.assertEqual(original.data, payload["proposal"])
        check.assertEqual(ack, dict(request_id=payload["request_id"], sequence=original.sequence))
        originals.append((payload, ack))
        check.assertEqual(post("status", dict(event_id=eid))["debate"]["proposals"], [])
        if name == "Atlas":
            checkpoint("proposals", "kit_proposals", 1, 0, "Fundadores")
            # Con el permiso vigente, omitir al autor que ya presentó su original.
            offered = [(eid, identities[profile]) for profile in ("Atlas", "Nara")]
            relay = ejecucion.next_assignment(pid, offered, user=admin, links=links)
            check.assertIsNotNone(relay)
            check.assertEqual((relay["execution_id"], relay["agent_id"], relay["founder"]),
                              (first["execution_id"], identities["Nara"], "Nara"))
            with check.assertRaises(Rejected):
                execute("acuse", dict(payload, request_id=uuid4().hex))
            post("reveal", dict(event_id=eid, request_id=uuid4().hex, cut=read()["cut"],
                                input=dict(reason="Aún falta otro original")), 400)
    check.assertEqual(read()["status"], "awaiting_reveal")
    private = checkpoint("proposals", "reveal", 2, 0, "Administración")
    for payload, ack in originals:
        activity, = payload["proposal"]["activities"]
        for token in (activity["text"], activity["criterion"], payload["request_id"]):
            check.assertNotIn(token, json.dumps(private, ensure_ascii=False))
    advance("reveal", reason="Comparar los dos métodos independientes")
    check.assertEqual(read()["status"], "debate")
    checkpoint("debate", "discuss", 2, 0, "Participantes")
    visitor = client()
    debate = visitor.get(path, dict(vista="red", pregunta="P1")).content.decode()
    check.assertIn("Comparar propuestas", debate)
    check.assertIn("Resultado equivalente", debate)
    for payload, ack in originals:
        check.assertIn(payload["proposal"]["general_objective"], debate)
        activity, = payload["proposal"]["activities"]
        check.assertIn(activity["text"], debate)
        check.assertIn(activity["criterion"], debate)
        check.assertNotIn(payload["request_id"], debate)
    selected = originals[0][1]["sequence"]
    comment = advance("discuss", action="ampliar", target=selected, target_field="assumptions[0]",
                      comment="Repetir en las dos estaciones", evidence="Horarios de la isla")
    note, = post("status", dict(event_id=eid))["debate"]["comments"]
    check.assertEqual((note["target"], note["target_field"]), (selected, "assumptions[0]"))
    checkpoint("debate", "decide", 2, 1, "Administración")
    children = [dict(text=f"¿Cuánto dura la espera en {place}?", contribution=f"Esperas en {place}",
                     scope=place, general_objective=f"Medir en {place}", specific_objectives=["Tomar tiempos"],
                     assumptions=[], closure_criteria=["Contrastar dos horarios"]) for place in ("Puerto", "Lago")]
    decision = advance("decide", selected=selected, scope="Dos estaciones", children=children, dissent=[],
                       reason="Separar los horarios por estación", closure_criteria=["Comparar los tiempos"])
    check.assertEqual(post("start", data)["status"], "split")
    public = post("status", dict(event_id=eid))["debate"]["decision"]
    check.assertEqual(public["children"], decision["children"])
    check.assertEqual(public["alternatives"], [originals[1][1]["sequence"]])
    check.assertEqual(public["discussion"], [comment["sequence"]])
    check.assertEqual(execute("observar", dict(project_id=pid, cut=private["cut"])), private)
    decision_page = visitor.get(public["url"]).content.decode()
    check.assertIn("Separar los horarios por estación", decision_page)
    check.assertIn("Repetir en las dos estaciones", decision_page)
    for payload, _ in originals:
        check.assertIn(payload["proposal"]["activities"][0]["criterion"], decision_page)
    child, sibling = (c["event_id"] for c in decision["children"])
    post("start", dict(data, event_id=child), 409)
    with check.assertRaises(PermissionDenied):
        ejecucion.delegate(pid, child, parent_event_id=sibling)
    derived = ejecucion.delegate(pid, child, parent_event_id=eid)
    check.assertEqual(derived, ejecucion.delegate(pid, child, parent_event_id=eid))
    check.assertEqual(derived["origin"], dict(kind="division", parent_event_id=eid, depth=1,
                                             sequence=decision["sequence"], execution_id=first["execution_id"]))
    check.assertEqual(derived["limits"], limits)
    for item in (child, sibling):
        grant = ejecucion.status(pid, item, user=admin)
        check.assertEqual(grant["origin"], derived["origin"])
        check.assertEqual([g["execution_id"] for g in decision["grants"] if g["event_id"] == item],
                          [grant["execution_id"]])
        check.assertEqual(rows.filter(event_id=item, kind="execution.start").count(), 1)
        check.assertFalse(grant["inference_authorized"])
    observed = execute("observar", dict(project_id=pid))
    check.assertEqual(observed, post("observe", {}))
    check.assertEqual(observed["coverage"]["founders"]["reconciled_runs"], 2)
    check.assertEqual(observed["steps"][0]["activity"]["proposals"], 2)
    check.assertEqual(observed["steps"][0]["action"], "follow_children")
    sibling_turns(pid, child, sibling, admin, links, identities)

    # Corte después de O05, antes de conocer el resultado. No hay adaptador ni medición.
    session = mercado.Session(identities["Iris"], "sesion-local", frozenset({"planning"}), 60, 100)
    booking = dict(task_id=a["task_id"], task_version=a["task_version"], role="round_proposal",
                   slot_id="slot_1", run_id=uuid4().hex, maximum_tokens=90, margin=10, reason="Corte ficticio")
    # Probar con la plaza libre y el mismo encargo que aceptará Iris.
    movements, other_rows = FounderEvent.objects.count(), old.count()
    stranger = mercado.Session(uuid4().hex, "sesion-local", frozenset({"planning"}), 60, 100)
    with check.assertRaises((Rejected, PermissionDenied)):
        fundadores.start(other.pk, session=stranger, **booking)
    check.assertEqual((FounderEvent.objects.count(), old.count()), (movements, other_rows))
    lease = long_call(other, session, booking, admin, links, clock)
    check.assertFalse(connection.in_atomic_block)
    saved = FounderEvent.objects.get(kind="start", data__run_id=booking["run_id"]).data
    check.assertEqual(saved["reservation_id"], lease["reservation_id"])
    check.assertEqual(read()["pending_runs"], 0)
    blocked = ejecucion.status(other.pk, other.root_id, user=admin)
    check.assertEqual((blocked["status"], blocked["pending_runs"]), ("pending_outcome", 1))
    pending = execute("observar", dict(project_id=other.pk))
    check.assertEqual(pending["steps"][0]["action"], "pending_outcome")
    check.assertEqual(pending["coverage"]["unreported_reservations"], 1)
    check.assertIsNone(pending["measured_tokens"])
    check.assertEqual(execute("observar", dict(project_id=pid))["steps"], observed["steps"])
    (root / "control.json").write_text(json.dumps(dict(originals=originals, pid=pid, data=data,
        other=other.pk, booking=booking, identity=session.agent_id, lease=lease, execution_id=first["execution_id"],
        identities=identities, children=[child, sibling],
        movements=FounderEvent.objects.count(), count=rows.count(), other_count=old.count())))
    print("OK start", form["question"], path, eid, first["execution_id"], first["cut"],
          [ack["sequence"] for _, ack in originals], decision["sequence"], derived["cut"])


def pending_movements():
    """J28. Solo la liquidación del mismo intento y reserva despeja la rama."""
    from pruebas.portal_case import check
    from servidor.agentes.ejecucion import _unsettled

    holders = {"r1": "iris", "r2": "nara"}
    start = dict(run_id="i1", reservation_id="r1")
    history = [("start", start), ("settle", dict(start, reservation_id="r2")),
               ("settle", dict(start, run_id="i2"))]
    check.assertEqual(_unsettled(holders, history), {"i1": dict(start, agent_id="iris")})
    check.assertEqual(_unsettled(holders, history + [("settle", start)]), {})
    conflict = _unsettled(holders, [("start", dict(start, agent_id="nara"))])
    check.assertIsNone(conflict["i1"]["agent_id"])


@contextmanager
def isolated_ledger():
    """Probar reservas duraderas en una copia privada de la base SQLite de ensayo."""
    from django.db import connection
    from pruebas.portal_case import check

    check.assertEqual(connection.vendor, "sqlite")
    check.assertFalse(connection.in_atomic_block)
    connection.ensure_connection()
    with tempfile.TemporaryDirectory(prefix="ramas-") as folder:
        database = Path(folder) / "history.db"
        with closing(sqlite3.connect(database)) as private:
            connection.connection.backup(private)
        connection.close()
        # El turno puede cerrar todas sus conexiones y reabrirlas en la misma copia.
        with patch.dict(connection.settings_dict, NAME=database):
            try:
                yield
            finally:
                connection.close()


def sibling_turns(pid, child, sibling, admin, links, identities):
    """J28. Una reserva pendiente en la primera hija deja avanzar a su hermana."""
    from django.contrib.auth.models import AnonymousUser
    from django.core.exceptions import PermissionDenied
    from pruebas.portal_case import check
    from servidor import tareas
    from servidor.agentes import ejecucion, fundadores, mercado
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    booked = []
    runs = {}
    original = ejecucion._round

    def hidden(code):
        """La primera hija sigue vigente, pero su lectura se rechaza con code."""
        def _round(graph, event_id):
            if event_id == child:
                raise Rejected(code)
            return original(graph, event_id)
        return _round

    def reserve(task, link, *, run_id=None):
        name = task["founder"]
        check.assertIs(link, links[name])
        check.assertEqual(task["agent_id"], identities[name])
        check.assertFalse(task["inference_authorized"])
        # J28. El kit reserva con el run_id de la selección.
        run_id = run_id or task["run_id"]
        session = mercado.Session(task["agent_id"], uuid4().hex, frozenset({"planning"}), 60, 100)
        lease = fundadores.start(pid, session=session, task_id=task["task_id"], task_version=task["task_version"],
                                 role="round_proposal", slot_id="slot_1", run_id=run_id,
                                 maximum_tokens=90, margin=10, reason="Prueba de ramas hermanas")
        booked.append((task["event_id"], name, lease["reservation_id"]))
        runs[lease["reservation_id"]] = run_id
        return lease["reservation_id"]

    def uncertain(task, link):
        reserve(task, link)
        # El kit ya consumió estos campos. La relectura debe seguir
        # comprobando el encargo original y su propio run_id.
        task.pop("event_id")
        task.pop("run_id")
        task["pending_runs"] = 1
        raise TimeoutError("corte tras reservar")

    def foreign(task, link):
        # Un kit que reserva con otro run_id no acredita su intento.
        reserve(task, link, run_id=uuid4().hex)
        raise TimeoutError("corte con run_id ajeno")

    def other_founder(task, link):
        # Mismo intento y rama, pero la sesión que reserva pertenece a Nara.
        check.assertIs(link, links["Iris"])
        task.update(founder="Nara", agent_id=identities["Nara"])
        reserve(task, links["Nara"])
        raise TimeoutError("corte con otro titular")

    overlapping = []

    def overtaken(task, link):
        """J28 v7. Primera selección de Iris. Antes de que reserve, otra
        selección de Iris en la misma rama reserva con su propio run_id."""
        check.assertEqual(task["pending_runs"], 0)
        overlapping.append(task["run_id"])

        def second(other, other_link):
            check.assertEqual((other["event_id"], other["founder"]), (task["event_id"], "Iris"))
            check.assertNotEqual(other["run_id"], task["run_id"])
            overlapping.append(other["run_id"])
            return reserve(other, other_link)

        tareas.run_local_turn(pid, [iris], user=admin, links=links, call=second)
        raise TimeoutError("corte antes de reservar")

    def early(task, link):
        check.assertEqual(task["pending_runs"], 0)
        raise TimeoutError("corte antes de reservar")

    def supervised(candidates, call):
        return tareas._run_next_turn(lambda: dict(project_id=pid, candidates=candidates, user=admin,
                                                  links=links, call=call))

    # Aislar las dos retenciones de la prueba posterior de recuperación.
    with isolated_ledger():
        iris = (child, identities["Iris"])
        nara = (sibling, identities["Nara"])
        with check.assertRaises(PermissionDenied):
            tareas.run_local_turn(pid, [iris], user=admin, links={"Iris": links["Atlas"]}, call=check.fail)
        # J28. Sin apertura visible en la primera hija, se continúa con la hermana.
        with patch.object(ejecucion, "_round", new=hidden("no_assignment")):
            check.assertIsNone(ejecucion.next_assignment(pid, [iris], user=admin, links=links))
            relay = ejecucion.next_assignment(pid, [iris, nara], user=admin, links=links)
        check.assertEqual((relay["event_id"], relay["founder"], relay["status"]), (sibling, "Nara", "open"))
        # Los rechazos de integridad y autorización no se ocultan como ramas bloqueadas.
        for code in ("authorization_required", "execution_version_changed"):
            with (patch.object(ejecucion, "_round", new=hidden(code)),
                  check.assertRaisesRegex(Rejected, code)):
                ejecucion.next_assignment(pid, [iris, nara], user=admin, links=links)
        check.assertEqual(ejecucion.next_assignment(pid, [iris, nara], user=admin, links=links)["event_id"], child)
        # El margen cuenta para elegir titular. Una identidad sin contacto
        # o con un token de menos no bloquea a otra en la misma rama.
        alternate = (child, identities["Nara"])
        profiles = fundadores.profiles(user=admin)
        for online, limit in ((False, 100), (True, 99)):
            conditions = {iris[1]: dict(online=online, limit=limit),
                          alternate[1]: dict(online=True, limit=100)}
            available = [dict(p, **conditions.get(p["agent_id"], {})) for p in profiles]
            with patch.object(fundadores, "profiles", return_value=available):
                relay = ejecucion.next_assignment(pid, [iris, alternate], user=admin, links=links)
            check.assertEqual((relay["event_id"], relay["agent_id"], relay["founder"]),
                              (child, alternate[1], "Nara"))
        candidates = [(uuid4().hex, iris[1]), (child, uuid4().hex), iris]
        # J28 v7. Un vencimiento dentro de la llamada, antes de reservar, no es una
        # respuesta incierta. Se propaga también en modo supervisado y la rama no
        # queda con un intento inexistente.
        with check.assertRaisesRegex(TimeoutError, "corte antes de reservar"):
            tareas.run_local_turn(pid, candidates, user=admin, links=links, call=early)
        with check.assertRaisesRegex(TimeoutError, "corte antes de reservar"):
            supervised(candidates, early)
        check.assertEqual(booked, [])
        untouched = ejecucion.status(pid, child, user=admin)
        check.assertEqual((untouched["status"], untouched["pending_runs"]), ("open", 0))
        # J28 v7. Dos selecciones de Iris en la misma rama antes de reservar. La
        # segunda reserva y la primera vence sin hacerlo. El recuento de la rama
        # sube de 0 a 1 y el titular coincide, pero esa reserva no es la suya.
        with isolated_ledger():
            with check.assertRaisesRegex(TimeoutError, "corte antes de reservar"):
                supervised([iris], overtaken)
            first_run, second_run = overlapping
            (event_id, name, kept), = booked
            check.assertEqual((event_id, name, runs[kept]), (child, "Iris", second_run))
            raced = ejecucion.status(pid, child, user=admin)
            check.assertEqual((raced["status"], raced["pending_runs"]), ("pending_outcome", 1))
            check.assertIsNone(ejecucion.pending_run(pid, child, first_run, user=admin))
            own = ejecucion.pending_run(pid, child, second_run, user=admin)
            check.assertEqual((own["reservation_id"], own["agent_id"], own["execution_id"]),
                              (kept, identities["Iris"], raced["execution_id"]))
            with check.assertRaises(PermissionDenied):
                ejecucion.pending_run(pid, child, second_run, user=AnonymousUser())
            check.assertIsNone(ejecucion.pending_run(pid, sibling, second_run, user=admin))
            # La segunda conserva su única retención y nadie más vuelve a elegir la rama.
            check.assertEqual(FounderEvent.objects.filter(data__run_id=first_run).count(), 0)
            check.assertEqual(list(FounderEvent.objects.filter(data__run_id=second_run)
                                   .values_list("kind", flat=True)), ["start"])
            check.assertIsNone(tareas.run_local_turn(pid, [iris], user=admin, links=links, call=check.fail))
        booked.clear()
        # Un kit que ignora el run_id de la selección no acredita la incertidumbre.
        with isolated_ledger():
            with check.assertRaisesRegex(TimeoutError, "corte con run_id ajeno"):
                supervised([iris], foreign)
            check.assertEqual(ejecucion.status(pid, child, user=admin)["pending_runs"], 1)
        booked.clear()
        with isolated_ledger():
            with check.assertRaisesRegex(TimeoutError, "corte con otro titular"):
                supervised([iris], other_founder)
            (event_id, name, held), = booked
            check.assertEqual((event_id, name), (child, "Nara"))
            row = timeline(pid, event_id=child).get(kind="market.reserve", data__reservation_id=held)
            check.assertEqual(row.actor_id, identities["Nara"])
            own = ejecucion.pending_run(pid, child, runs[held], user=admin)
            check.assertEqual((own["agent_id"], own["reservation_id"]), (row.actor_id, held))
            check.assertIsNone(ejecucion.next_assignment(pid, [iris, alternate], user=admin, links=links))
        booked.clear()
        check.assertEqual(ejecucion.status(pid, child, user=admin)["pending_runs"], 0)
        # Tras reservar, el mismo vencimiento sí queda como respuesta incierta.
        check.assertIs(supervised(candidates, uncertain), tareas._UNCERTAIN)
        pending = ejecucion.status(pid, child, user=admin)
        check.assertEqual((pending["status"], pending["pending_runs"]), ("pending_outcome", 1))
        (_, _, held), = booked
        check.assertEqual(ejecucion.pending_run(pid, child, runs[held], user=admin)["reservation_id"], held)
        check.assertEqual(ejecucion.status(pid, sibling, user=admin)["pending_runs"], 0)
        # La incertidumbre bloquea la rama también para otro titular.
        second = supervised([iris, alternate, nara], reserve)
        first = booked[0][2]
        check.assertNotEqual(first, second)
        check.assertNotEqual(runs[first], runs[second])
        check.assertEqual(booked, [(child, "Iris", first), (sibling, "Nara", second)])
        check.assertIsNone(supervised([iris, alternate, nara], check.fail))
        for event_id, name, reservation in booked:
            check.assertEqual(ejecucion.status(pid, event_id, user=admin)["pending_runs"], 1)
            run_id = runs[reservation]
            own = ejecucion.pending_run(pid, event_id, run_id, user=admin)
            check.assertEqual((own["reservation_id"], own["agent_id"]), (reservation, identities[name]))
            events = FounderEvent.objects.filter(data__run_id=run_id)
            check.assertEqual(list(events.values_list("kind", flat=True)), ["start"])


def long_call(project, session, booking, admin, links, clock):
    """J28. Dos renovaciones después de reservar y antes de la respuesta incierta."""
    from pruebas.portal_case import check
    from servidor import tareas
    from servidor.agentes import fundadores
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    record = fundadores.record_connections
    caller = current_thread()
    entered, renewed = Event(), Event()
    workers = []
    contacts = []
    leases = []
    later = int(time())

    def last_seen():
        return {p["agent_id"]: p["last_seen"] for p in fundadores.profiles(user=admin, now=later)}

    def contact(connections, *, user):
        # No competir con la escritura inicial de SQLite.
        if current_thread() is not caller:
            check.assertTrue(entered.wait(3))
        changed = record(connections, user=user)
        if current_thread() is not caller:
            workers.append(current_thread())
            if changed:
                contacts.append(last_seen()[session.agent_id])
                if len(contacts) == 1:
                    clock.return_value = datetime.fromtimestamp(later, UTC).isoformat()
                elif len(contacts) == 2:
                    renewed.set()
        return changed

    def uncertain(task, link):
        check.assertIs(link, links["Iris"])
        check.assertEqual(task["agent_id"], session.agent_id)
        for field in ("task_id", "task_version"):
            check.assertEqual(task[field], booking[field])
        booking["run_id"] = task["run_id"]
        leases.append(fundadores.start(project.pk, session=session, **booking))
        # El latido solo actualiza la presencia. Conservar la reserva original
        # y el asiento de inicio completos, incluidos sus plazos.
        reservations = timeline(project.pk, event_id=task["event_id"]).filter(kind="market.reserve")
        starts = FounderEvent.objects.filter(kind="start", data__run_id=task["run_id"])
        original = reservations.values().get(), starts.values().get()
        check.assertEqual(original[0]["data"]["reservation_id"], leases[0]["reservation_id"])
        before = last_seen()
        # Dos marcas distintas en el reloj del kit durante la misma reserva.
        clock.return_value = datetime.fromtimestamp(later - 1, UTC).isoformat()
        entered.set()
        check.assertTrue(renewed.wait(3), "Faltaron latidos durante la llamada")
        after = last_seen()
        check.assertEqual(len({before.pop(session.agent_id), *contacts}), 3)
        check.assertEqual(after.pop(session.agent_id), contacts[-1])
        check.assertEqual(before, after)
        check.assertEqual((reservations.values().get(), starts.values().get()), original)
        raise TimeoutError("respuesta incierta")

    candidates = [(project.root_id, session.agent_id)]
    with (patch.object(fundadores, "record_connections", new=contact),
          patch.object(fundadores, "time", return_value=later)):
        with check.assertRaisesRegex(TimeoutError, "respuesta incierta"):
            tareas.run_local_turn(project.pk, candidates, user=admin, links=links, call=uncertain, interval=0.05)
        check.assertIsNone(tareas.run_local_turn(project.pk, candidates, user=admin, links=links, call=check.fail))
    check.assertFalse(any(worker.is_alive() for worker in workers))
    check.assertEqual(len(leases), 1)
    events = FounderEvent.objects.filter(data__run_id=booking["run_id"])
    check.assertEqual(list(events.values_list("kind", flat=True)), ["start"])
    check.assertEqual(fundadores.summary(user=admin, now=later)["reserved_tokens"], 100)
    return leases[0]


def lost_contact():
    """Un fallo de contacto previo impide llamar. Uno posterior conserva el acuse."""
    from contextlib import redirect_stderr
    from io import StringIO
    from pruebas.portal_case import check
    from servidor import tareas
    from servidor.agentes import ejecucion, fundadores

    assignment = dict(founder="Iris", agent_id="id-iris", event_id="ronda")
    links = {"Atlas": Mock(), "Iris": Mock()}
    failed = Event()

    def lose_contact():
        if current_thread() is not caller:
            failed.set()
            raise OSError("corte ficticio")

    def acknowledged(task, link):
        check.assertTrue(failed.wait(3))
        return "acuse"

    caller = current_thread()
    call = Mock(side_effect=acknowledged)
    with (patch.object(ejecucion, "next_assignment", return_value=assignment) as choose,
          patch.object(fundadores, "record_connections") as record):
        # J28. Un intervalo que deja vencer el contacto se rechaza sin efectos.
        for interval in (0, -1, float("nan"), float("inf"), True, "30",
                         tareas.INTERVALO_MAXIMO + 0.001, 45, tareas.VIGENCIA_CONTACTO, 91):
            with check.assertRaises(ValueError, msg=repr(interval)):
                tareas.run_local_turn("p", [("ronda", "id-iris")], user="admin", links=links,
                                      call=call, interval=interval)
            with check.assertRaises(ValueError, msg=repr(interval)):
                tareas._with_heartbeat(call, links["Iris"].latido, interval)
        choose.assert_not_called()
        record.assert_not_called()
        links["Iris"].latido.assert_not_called()
        call.assert_not_called()
        check.assertLess(tareas.INTERVALO_MAXIMO * 2, tareas.VIGENCIA_CONTACTO)
        links["Iris"].latido.side_effect = OSError("sin contacto inicial")
        with check.assertRaisesRegex(OSError, "sin contacto inicial"):
            tareas.run_local_turn("p", [("ronda", "id-iris")], user="admin", links=links, call=call)
        call.assert_not_called()
        links["Iris"].latido.side_effect = lose_contact
        errors = StringIO()
        with redirect_stderr(errors):
            result = tareas.run_local_turn("p", [("ronda", "id-iris")], user="admin", links=links,
                                           call=call, interval=0.01)
        check.assertEqual(result, "acuse")
        call.assert_called_once_with(assignment, links["Iris"])
        links["Atlas"].latido.assert_not_called()
        check.assertIn("Se perdió el contacto", errors.getvalue())


def supervised_turn():
    """J28. La supervisión avanza durante el turno, no repite una respuesta incierta
    y, tras ella, sigue abierta para que la rama hermana avance."""
    from concurrent.futures import wait
    from contextlib import redirect_stderr, redirect_stdout
    from io import StringIO
    from unittest.mock import call as llamada
    from pruebas.portal_case import check
    from servidor import tareas
    from servidor.agentes import ejecucion, fundadores

    entered, dropped, recovered, finish, advanced = Event(), Event(), Event(), Event(), Event()
    assignment = dict(founder="Iris", agent_id="id-iris", event_id="ronda", execution_id="e1", pending_runs=0,
                      run_id="run-iris")
    sibling = dict(founder="Nara", agent_id="id-nara", event_id="hermana", execution_id="e2", pending_runs=0,
                   run_id="run-nara")
    links = {"Atlas": Mock(), "Iris": Mock(), "Nara": Mock()}
    candidates = [("ronda", "id-iris"), ("hermana", "id-nara")]
    submitted = []
    workers = []
    # J28 v7. Reservas registradas por la llamada simulada, por intento individual.
    reserved = {}

    def book(task):
        reserved[task["run_id"]] = dict(run_id=task["run_id"], event_id=task["event_id"],
                                        execution_id=task["execution_id"], agent_id=task["agent_id"],
                                        reservation_id="reserva-" + task["run_id"])

    def choose_branch(project_id, offered, *, user, links):
        # J28 v7. La selección depende del estado, no de una secuencia fija.
        # Una rama con reserva pendiente deja de elegirse. Sin reserva, se repetiría.
        for task in (assignment, sibling):
            if not any(item["event_id"] == task["event_id"] for item in reserved.values()):
                return task
        return None

    def read_own(project_id, event_id, run_id, *, user):
        check.assertFalse(any(worker.is_alive() for worker in workers))
        found = reserved.get(run_id)
        return dict(found) if found and found["event_id"] == event_id else None

    class ObservedExecutor(tareas.ThreadPoolExecutor):
        def submit(self, *args, **kwargs):
            future = super().submit(*args, **kwargs)
            submitted.append(future)
            return future

    def pulse():
        if entered.is_set() and not dropped.is_set():
            workers.append(current_thread())
            dropped.set()
            raise ConnectionError("corte transitorio")

    def record(connections, *, user):
        if dropped.is_set():
            recovered.set()

    def uncertain(task, link):
        if task["event_id"] == "hermana":
            advanced.set()
            return "acuse-hermana"
        book(task)
        entered.set()
        check.assertTrue(finish.wait(5), "La llamada detuvo la supervisión")
        raise TimeoutError("respuesta incierta")

    def poll(inputs, outputs, errors, timeout):
        if timeout == 0:
            return [], [], []
        if rounds.call_count == 1:
            check.assertTrue(recovered.wait(3), "No se reanudaron los latidos")
            return [], [], []
        if rounds.call_count == 2:
            # Completar la llamada con la entrada abierta antes del tercer ciclo.
            check.assertEqual(len(submitted), 1)
            finish.set()
            check.assertFalse(wait(submitted, timeout=3).not_done, "El primer turno no terminó")
            return [], [], []
        check.assertTrue(advanced.wait(3), "La rama hermana no avanzó")
        return inputs, [], []

    started, closed = Event(), Event()

    def timeout_on_close(task, link):
        book(task)
        started.set()
        check.assertTrue(closed.wait(3), "La entrada no se cerró durante la llamada")
        raise TimeoutError("respuesta incierta")

    def close_input(inputs, outputs, errors, timeout):
        if timeout == 0:
            return [], [], []
        check.assertTrue(started.wait(3), "No se inició la llamada antes del cierre")
        closed.set()
        return inputs, [], []

    links["Iris"].latido.side_effect = pulse
    call = Mock(side_effect=uncertain)
    supply = Mock(return_value=dict(project_id="p", candidates=candidates, user="admin",
                                    links=links, call=call, interval=0.01))
    abrupt = Mock(side_effect=timeout_on_close)
    closing = Mock(return_value=dict(project_id="p", candidates=candidates, user="admin",
                                     links=links, call=abrupt, interval=0.01))
    errors = StringIO()
    with (patch.object(sys, "argv", ["tareas", "--supervisado"]),
          patch.object(tareas, "os", environ={}), patch("django.setup"),
          patch("django.db.connections.close_all"),
          patch("servidor.comprobacion.INTERVALO", 1), patch("servidor.comprobacion.preparar_tabla"),
          patch("servidor.comprobacion.registrar", return_value="marca") as mark,
          patch.object(tareas, "supervise_rounds", return_value=(None, None)) as rounds,
          patch.object(tareas, "local_pass", return_value=(None, 0)),
          patch.object(tareas, "select") as monitor,
          patch.object(ejecucion, "next_assignment", side_effect=choose_branch) as choose,
          patch.object(ejecucion, "pending_run", side_effect=read_own) as branch,
          patch.object(fundadores, "record_connections", side_effect=record),
          redirect_stdout(StringIO()), redirect_stderr(errors)):
        monitor.select.return_value = ([sys.stdin], [], [])
        check.assertEqual(tareas.main(next_turn=supply), 0)
        supply.assert_not_called()
        mark.reset_mock()
        rounds.reset_mock()
        monitor.select.side_effect = poll
        # J28. La respuesta incierta ya no termina la supervisión.
        with patch.object(tareas, "ThreadPoolExecutor", ObservedExecutor):
            check.assertEqual(tareas.main(next_turn=supply), 0)
        check.assertEqual(mark.call_count, rounds.call_count)
        check.assertGreaterEqual(mark.call_count, 3)
        check.assertEqual(len(submitted), 2)
        check.assertEqual(supply.call_count, 2)
        check.assertEqual(choose.call_args_list, [llamada("p", candidates, user="admin", links=links)] * 2)
        # Una sola llamada para el intento incierto y otra para la hermana.
        check.assertEqual(call.call_args_list, [llamada(assignment, links["Iris"]), llamada(sibling, links["Nara"])])
        check.assertIs(supply.return_value["call"], call)
        check.assertTrue(advanced.is_set())
        # La incertidumbre se anunció tras comprobar la reserva de la rama.
        check.assertEqual(branch.call_args_list, [llamada("p", "ronda", "run-iris", user="admin")])
        check.assertEqual(list(reserved), ["run-iris"])
        # Al cerrar la entrada, un turno incierto aún en curso tampoco hace fallar el cierre.
        reserved.clear()
        monitor.select.side_effect = close_input
        check.assertEqual(tareas.main(next_turn=closing), 0)
        closing.assert_called_once_with()
        abrupt.assert_called_once_with(assignment, links["Iris"])
        monitor.select.side_effect = lambda inputs, outputs, errs, timeout: (
            ([], [], []) if timeout == 0 else (inputs, [], []))
        # Sin la reserva propia en la misma ejecución, rama y titular se propaga
        # el vencimiento. Un error de lectura también detiene la supervisión.
        reserved.clear()
        before = errors.getvalue().count("Respuesta incierta en el turno local")
        own = dict(run_id="run-iris", event_id="ronda", execution_id="e1", agent_id="id-iris",
                   reservation_id="reserva-run-iris")
        for reading, error, message in (
                (read_own, TimeoutError, "corte antes de reservar"),
                ([dict(own, reservation_id="")], TimeoutError, "corte antes de reservar"),
                ([{k: v for k, v in own.items() if k != "reservation_id"}], TimeoutError, "corte antes de reservar"),
                ([dict(own, execution_id="otra")], TimeoutError, "corte antes de reservar"),
                ([dict(own, agent_id="id-nara")], TimeoutError, "corte antes de reservar"),
                ([dict(own, run_id="run-otro")], TimeoutError, "corte antes de reservar"),
                ([dict(own, event_id="hermana")], TimeoutError, "corte antes de reservar"),
                (PermissionError("lectura denegada"), PermissionError, "lectura denegada")):
            branch.reset_mock()
            branch.side_effect = reading
            early = Mock(side_effect=TimeoutError("corte antes de reservar"))
            provider = Mock(return_value=dict(supply.return_value, call=early))
            with check.assertRaisesRegex(error, message):
                tareas.main(next_turn=provider)
            provider.assert_called_once_with()
            early.assert_called_once_with(assignment, links["Iris"])
            branch.assert_called_once_with("p", "ronda", "run-iris", user="admin")
            check.assertEqual(reserved, {})
            check.assertEqual(errors.getvalue().count("Respuesta incierta en el turno local"), before)
        # Los fallos anteriores a la llamada no requieren releer la rama.
        branch.reset_mock()
        unavailable = Mock(side_effect=TimeoutError("sin turno"))
        with check.assertRaisesRegex(TimeoutError, "sin turno"):
            tareas.main(next_turn=unavailable)
        unavailable.assert_called_once_with()
        with (patch.object(ejecucion, "next_assignment", side_effect=TimeoutError("sin selección")),
              check.assertRaisesRegex(TimeoutError, "sin selección")):
            tareas.main(next_turn=closing)
        with patch.object(links["Iris"], "latido", side_effect=TimeoutError("sin contacto")):
            with check.assertRaisesRegex(TimeoutError, "sin contacto"):
                tareas.main(next_turn=closing)
        abrupt.assert_called_once_with(assignment, links["Iris"])
        # El modo supervisado tampoco oculta un rechazo del titular.
        abrupt.side_effect = PermissionError("titular rechazado")
        with check.assertRaisesRegex(PermissionError, "titular rechazado"):
            tareas.main(next_turn=closing)
        branch.assert_not_called()
    links["Atlas"].latido.assert_not_called()
    check.assertTrue(recovered.is_set())
    check.assertEqual(errors.getvalue().count("Se perdió el contacto"), 1)
    check.assertEqual(errors.getvalue().count("Respuesta incierta en el turno local"), 2)


def supervision():
    """J28. Una ronda con plazo bloqueado se avisa una vez y no detiene la reanudación."""
    from contextlib import redirect_stderr
    from io import StringIO
    from pruebas.portal_case import check
    from servidor import tareas

    calls = []

    def review(*, local_limit, after, report):
        calls.append(("review", after))
        report(("p", "e1"), "plazo ilegible")
        return None if after else "c1"

    def resume(*, after):
        calls.append(("resume", after))
        return "r1"

    errors = StringIO()
    with (patch("servidor.investigacion.rondas.review_due_rounds", new=review),
          patch("servidor.agentes.planificacion.resume_pending", new=resume), redirect_stderr(errors)):
        report = tareas.deadline_reporter()
        check.assertEqual(tareas.supervise_rounds(None, review=True, report=report), ("r1", "c1"))
        check.assertEqual(tareas.supervise_rounds("r1", review=False, review_cursor="c1", report=report),
                          ("r1", None))
        check.assertEqual(tareas.supervise_rounds("r1", review=False, report=report), ("r1", None))
        report(("p", "e1"), None)
        report(("p", "e2"), None)
    check.assertEqual(calls, [("review", None), ("resume", None), ("review", "c1"), ("resume", "r1"),
                              ("resume", "r1")])
    check.assertEqual(errors.getvalue().splitlines(), [
        "Revisión omitida · plazo ilegible · investigación p · ronda e1",
        "Plazo de revisión recuperado · investigación p · ronda e1"])


def recover(root):
    from django.contrib.auth import get_user_model
    from django.core.exceptions import PermissionDenied
    from kit import planificar
    from pruebas.muestra_case import check_planning_without_protocol
    from pruebas.portal_case import check
    from servidor.administracion.models import Project
    from servidor.agentes import ejecucion, fundadores, mercado
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    saved = json.loads((root / "control.json").read_text())
    admin = get_user_model().objects.get()
    pid = saved["pid"]
    project = Project.objects.get(pk=pid)
    saved_profiles = fundadores.profiles(user=admin, now=int(time()) + 100)
    check.assertEqual(len({item["agent_id"] for item in saved_profiles}), 5)
    check.assertTrue(all(item["last_seen"] and not item["online"] and item["limit"] == 400
                         for item in saved_profiles))
    check.assertEqual(project.settings_snapshot["tree"]["initial_depth"], 3)
    check.assertEqual(project.settings_snapshot["publication"]["edition_frequency"], "Mensual")
    other = Project.objects.get(pk=saved["other"])
    check.assertEqual(ejecucion.start(pid, user=admin, **saved["data"])["execution_id"], saved["execution_id"])
    for payload, ack in saved["originals"]:
        check.assertEqual(planificar.execute(root / "perfiles" / payload["agent"], "acuse", payload,
                                            review=check.fail), ack)
    lease = saved["lease"]
    at = lease["expires_at"] + 1
    session = mercado.Session(saved["identity"], lease["session_id"], frozenset({"planning"}), 60, 100)
    with check.assertRaisesRegex(Rejected, "run_already_started"):
        fundadores.start(other.pk, session=session, now=at, **saved["booking"])
    # J28. Otro fundador autorizado tampoco reutiliza el intento tras el vencimiento.
    relay = mercado.Session(saved["identities"]["Nara"], "sesion-relevo", frozenset({"planning"}), 60, 100)
    with check.assertRaises((Rejected, PermissionDenied)):
        fundadores.start(other.pk, session=relay, now=at, **saved["booking"])
    blocked = ejecucion.status(other.pk, other.root_id, user=admin, now=at)
    check.assertEqual((blocked["status"], blocked["pending_runs"]), ("pending_outcome", 1))
    run_id = saved["booking"]["run_id"]
    own = ejecucion.pending_run(other.pk, other.root_id, run_id, user=admin)
    check.assertEqual(own, dict(event_id=other.root_id, execution_id=blocked["execution_id"],
                                run_id=run_id, reservation_id=lease["reservation_id"], agent_id=session.agent_id))
    check.assertIsNone(ejecucion.pending_run(pid, project.root_id, run_id, user=admin))
    # La rama bloqueada no detiene a las demás.
    check.assertEqual(ejecucion.status(pid, project.root_id, user=admin, now=at)["pending_runs"], 0)
    for item in saved["children"]:
        branch = ejecucion.status(pid, item, user=admin, now=at)
        check.assertEqual(branch["pending_runs"], 0)
        check.assertNotEqual(branch["status"], "pending_outcome")
        check.assertIsNotNone(branch["execution_id"])
    check.assertEqual(fundadores.summary(user=admin, now=at)["pending_runs"], 1)
    if at // fundadores.DAY == lease["at"] // fundadores.DAY:
        check.assertEqual(fundadores.summary(user=admin, now=at)["reserved_tokens"], 100)
    check.assertEqual(FounderEvent.objects.count(), saved["movements"])
    check.assertEqual(timeline(pid).count(), saved["count"])
    check.assertEqual(timeline(other.pk).count(), saved["other_count"])
    check.assertEqual(timeline(pid, event_id=project.root_id).filter(kind="market.publish").count(), 1)
    check_planning_without_protocol(project, admin)
    print("OK recover")


if __name__ == "__main__":
    from pruebas.portal_case import setup, reconnect

    directory = Path(sys.argv[1])
    if sys.argv[2] == "access":
        setup(directory)
        access()
    elif sys.argv[2] == "start":
        setup(directory)
        pending_movements()
        supervision()
        supervised_turn()
        lost_contact()
        exercise(directory)
    else:
        reconnect(directory)
        recover(directory)
