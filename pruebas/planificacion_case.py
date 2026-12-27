"""Del alta web al trabajo atómico. El kit vuelve en procesos nuevos con la misma instalación."""

from contextlib import redirect_stderr
from dataclasses import replace
from datetime import timedelta
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep, time
from unittest.mock import Mock, patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
import django

from kit import planificar
from pruebas.portal_case import administrator, activation_counts, activation_id, check, client, submit
from servidor import portal


def pilot_kit(root, action, data=None, *, shared=False, reject=False):
    """Ejecutar la misma entrada del piloto que usa el titular, sin argumentos privados."""
    env = dict(os.environ, LA_HORDA_PERFILES=str(root / "perfiles"), LA_HORDA_KIT=action,
               PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"],
               PYTHONDONTWRITEBYTECODE="1", PYTHONWARNINGS="error")
    args = ["./piloto", "participar"]
    if action == "observar":
        del env["LA_HORDA_PERFILES"]
    if data is None:
        output = subprocess.run(args, stdin=subprocess.DEVNULL, env=env, capture_output=True, text=True, timeout=40)
    else:
        path = root / "entrada.json"
        path.write_text(json.dumps(data))
        path.chmod(0o644 if shared else 0o600)
        with path.open() as stream:
            output = subprocess.run(args, stdin=stream, env=env, capture_output=True, text=True, timeout=40)
        path.chmod(0o600)
        if "proposal" in data:
            check.assertNotIn(data["proposal"]["general_objective"], output.stdout + output.stderr)
    check.assertNotIn("Traceback", output.stderr)
    if reject:
        check.assertNotEqual(output.returncode, 0)
        check.assertEqual(output.stdout, "")
        return output.stderr
    check.assertEqual(output.returncode, 0, output.stderr)
    if action == "proponer":
        check.assertEqual(output.stdout, "")
        for label in ("Solo vista previa", "LA_HORDA_KIT=enviar ./piloto participar",
                      data["identity"], data["project_id"], data["event_id"],
                      "90 tokens y 10 de margen"):
            check.assertIn(label, output.stderr)
        return None
    return json.loads(output.stdout)


def restart(root, action, data=None):
    connection.close()
    if action == "supervise":
        from servidor.comprobacion import reciente

        def server_start():
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_postmaster_start_time(), inet_server_addr()")
                started, address = cursor.fetchone()
                check.assertIsNone(address)  # Socket Unix de la copia privada.
                return started

        prior = reciente()
        if connection.vendor == "postgresql":
            previous_start = server_start()
        connection.close()
        for command in ("detener", "iniciar"):
            output = subprocess.run([sys.executable, "-B", "piloto", command],
                                    capture_output=True, text=True, timeout=100)
            check.assertEqual(output.returncode, 0, output.stderr)
        current = reciente()
        check.assertIsNotNone(current)
        check.assertNotEqual(current, prior)
        if connection.vendor == "postgresql":
            check.assertGreater(server_start(), previous_start)
        return
    if action == "web":
        output = subprocess.run([sys.executable, "-B", "-W", "error", "-m", "pruebas.planificacion_case", "--web"],
                                input=json.dumps(data), capture_output=True, text=True, timeout=30)
        check.assertEqual(output.returncode, 0, output.stderr)
        return json.loads(output.stdout)
    return pilot_kit(root, action, data)


def web_session():
    django.setup()
    from django.contrib.auth import get_user_model

    browser = client()
    browser.force_login(get_user_model().objects.get(username="admin"))
    return browser, activation_id(browser.get("/nueva/"))


def interrupt_activation(fields, *, confirmed):
    """Perder el proceso web a ambos lados de la confirmación, antes del 302."""
    browser, attempt = web_session()
    from servidor.administracion import proyectos

    assign = proyectos.assign_topic

    def interrupt(**kwargs):
        topic = assign(**kwargs)
        check.assertTrue(connection.in_atomic_block)
        check.assertEqual(activation_counts(), (1, 1, 1, 1, 1))
        if not confirmed:
            os._exit(81)
        transaction.on_commit(lambda: os._exit(82))
        return topic

    print(attempt, flush=True)
    with patch.object(proyectos, "assign_topic", interrupt):
        submit(browser, "/nueva/", dict(fields, activation_id=attempt))
    check.fail("La activación terminó sin interrumpirse")


def recover_activations(root, browser, visitor, question, token):
    from servidor.administracion.models import Project
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    draft = dict(question=question, context="Dos jardines ficticios", topic="+",
                 topic_title=f"Jardines {token}")
    for stage, code in (("--antes-alta", 81), ("--tras-alta", 82)):
        connection.close()
        run = subprocess.run([sys.executable, "-B", "-W", "error", "-m", "pruebas.planificacion_case", stage],
                             input=json.dumps(draft), capture_output=True, text=True, timeout=30)
        check.assertEqual(run.returncode, code, run.stderr)
        check.assertEqual(activation_counts(), (0,) * 5 if code == 81 else (1,) * 5)
    first = Project.objects.get()
    fields = dict(draft, activation_id=run.stdout.strip())
    # Otra pestaña confirma un alta idéntica antes de recuperar la respuesta perdida.
    second = dict(draft, activation_id=activation_id(browser.get("/nueva/")))
    other = submit(browser, "/nueva/", second)
    untouched = Project.objects.exclude(pk=first.pk).get()
    check.assertNotEqual(first.root_id, untouched.root_id)
    check.assertEqual(first.classification.topic_id, untouched.classification.topic_id)
    restart(root, "supervise")
    url = restart(root, "web", fields)
    check.assertEqual(restart(root, "web", second), other.url)
    check.assertEqual(activation_counts(), (2, 2, 2, 1, 2))
    check.assertFalse(FounderEvent.objects.exists())
    for project, path in ((first, url), (untouched, other.url)):
        check.assertEqual(path, f"/p/{project.pk}/")
        start = timeline(project.pk).get()
        check.assertEqual((start.kind, start.sequence, start.event_id), ("round.start", 1, project.root_id))
    check_reading_paths(visitor, first.classification.topic_id, question, url, other.url)
    return first, fields, url, untouched, second, other.url


def check_reading_paths(visitor, topic, question, *paths):
    directory = visitor.get("/", {"tema": topic})
    check.assertEqual(directory.status_code, 200)
    for path in paths:
        check.assertIn(f'href="{path}"', directory.content.decode())
        response = visitor.get(path)
        check.assertEqual(response.status_code, 200)
        check.assertIn(question, response.content.decode())
        check.assertIn("http://localhost" + path, response.content.decode())


def interrupt_deposit():
    """Cortar el kit después del acuse O07, antes de liquidar la reserva."""
    django.setup()
    from servidor.agentes import turno_local

    deposit = turno_local.entrada.round_proposal

    def interrupt(*args, **kwargs):
        ack = deposit(*args, **kwargs)
        check.assertEqual(ack["request_id"], kwargs["request_id"])
        check.assertTrue(connection.in_atomic_block)
        os._exit(83)

    with patch.object(turno_local.entrada, "round_proposal", interrupt):
        planificar.participate()


def reviewed(preview):
    check.assertIn("La Horda", preview)
    check.assertIn("planning", preview)
    return True


def check_pending(admin, pid, sibling, other, turn):
    """Dos inicios autorizados sin oferta. Su orden depende del UUID, no del alta."""
    from servidor.agentes import planificacion
    from servidor.investigacion import rondas
    from servidor.investigacion.acciones import editing, timeline

    starts = [timeline(key, event_id=event).get(kind="round.start")
              for key, event in ((pid, sibling), (other.pk, other.root_id))]
    first, second = sorted(starts, key=lambda row: row.pk)
    availability = planificacion.availability
    blocked = {pid, other.pk}

    def inputs(project_id, *, graph):
        branches = availability(project_id, graph=graph)
        if project_id in blocked:
            return {key: dict(value, ready=False) for key, value in branches.items()}
        return branches

    def publications():
        return [timeline(row.project_id, event_id=row.event_id).filter(
            kind="market.publish").count() for row in (first, second)]

    def bindings():
        return list(timeline(pid).exclude(event_id=sibling).filter(
            kind__in=("round.initial", "planning.receipt")).values_list(
            "event_id", "sequence", "kind", "actor_id", "data"))

    # El reloj del alta precede a los movimientos ya conciliados.
    now = int(time())
    with transaction.atomic():
        with patch.object(planificacion, "availability", inputs):
            for row in starts:
                status = planificacion.enable(row.project_id, row.event_id, user=admin, now=now,
                                              estimated_minutes=6, estimated_tokens=90, margin=10)
                check.assertEqual(status, dict(status="waiting_inputs"))
            blocked.remove(second.project_id)
            with transaction.atomic():
                cursor = planificacion.resume_pending(limit=1, now=now)
                check.assertEqual(cursor, first.pk)
                check.assertEqual(publications(), [0, 0])
                check.assertEqual(planificacion.resume_pending(after=cursor, limit=1, now=now), second.pk)
                check.assertEqual(publications(), [0, 1])
                check.assertIsNone(planificacion.resume_pending(limit=2, now=now))
                check.assertEqual(publications(), [0, 1])
                blocked.clear()
                check.assertEqual(planificacion.resume_pending(limit=1, now=now), first.pk)
                check.assertIsNone(planificacion.resume_pending(limit=1, now=now))
                check.assertEqual(publications(), [1, 1])
                transaction.set_rollback(True)

        # Restituir las dos candidatas y abrir el primer debate entre consulta y preparación.
        check.assertEqual(publications(), [0, 0])
        previous = bindings()
        check.assertEqual(len(previous), 8)
        prepare = planificacion.prepare
        statuses = []

        def after_query(project_id, event_id, *, now):
            if (project_id, event_id) == (first.project_id, first.event_id):
                with editing(project_id) as project:
                    for index in (0, 1):
                        sample = turn(event_id, index)
                        rondas._store_proposal(project, event_id, actor_id=sample["identity"],
                                               proposal=sample["proposal"])
                    rondas.reveal(project_id, event_id, actor_id="equipo", reason="Abrir durante el barrido")
            result = prepare(project_id, event_id, now=now)
            statuses.append(result["status"])
            return result

        with patch.object(planificacion, "prepare", after_query):
            check.assertIsNone(planificacion.resume_pending(limit=3, now=now))
        check.assertEqual(statuses, ["round_closed", "open"])
        check.assertIsNone(planificacion.resume_pending(limit=1, now=now))
        check.assertEqual(publications(), [0, 1])
        check.assertEqual(bindings(), previous)
        transaction.set_rollback(True)


def exercise(root):
    django.setup()
    from pruebas.panel_case import pause
    from servidor.agentes import fundadores, mercado, planificacion, turno_local
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderEvent
    from servidor.integridad.dictamen import state as scientific_state
    from servidor.investigacion.acciones import append, timeline
    from servidor.investigacion.rondas import propose, public_round, review_due_rounds, simulate_proposals
    from servidor.tareas import supervise_rounds

    browser, admin = administrator()
    visitor = client()
    token = uuid4().hex[:8]
    length = 15 + int(token[:4], 16) % 86
    question = f"¿Cómo medir la sombra en los {length} metros del recorrido {token}?"
    project, fields, url, untouched, second_fields, other_url = recover_activations(
        root, browser, visitor, question, token)
    pid, event = project.pk, project.root_id
    panel = "/gestion" + url
    check.assertEqual(browser.get(panel).status_code, 200)
    records = timeline(pid)
    kit = root / "perfiles"

    def operate(action, data=None, status=200, *, path=panel, session=None):
        session = session or browser
        result = session.post(path, dict(action=action, data=data or {}), content_type="application/json",
                              HTTP_X_CSRFTOKEN=session.cookies[portal.CSRF_COOKIE_NAME].value)
        check.assertEqual(result.status_code, status, result.content[:200])
        if status == 403:
            return
        return result.json()

    def state():
        return operate("status")

    def read_debate(channel):
        result = operate("status", dict(event_id=channel))
        detail = result["debate"]
        check.assertEqual((detail["event_id"], detail["cut"]), (channel, result["cut"]))
        return detail

    def command(detail, values):
        return dict(event_id=detail["event_id"], cut=detail["cut"], request_id=uuid4().hex, input=values)

    def advance(operation, channel, **values):
        request = command(read_debate(channel), values)
        ack = operate(operation, request)
        check.assertEqual(operate(operation, request), ack)
        if operation == "revise_leaf":
            stale = dict(request, request_id=uuid4().hex)
            check.assertEqual(operate(operation, stale, 409)["error"]["code"], "cut_changed")
        check.assertEqual(operate(operation, dict(request, input={}), 409)["error"]["code"], "request_conflict")
        return ack

    def control(question_id, *, session=None):
        rounds = operate("status", session=session)["rounds"]
        return next(r for r in rounds if r["question_id"] == question_id)

    def permit(channel):
        return dict(event_id=channel, estimated_minutes=6, estimated_tokens=90, margin=10)

    def tab():
        """Otra pestaña del mismo navegador: comparte la sesión administrativa y la cookie CSRF."""
        view = client()
        view.cookies.load({key: morsel.value for key, morsel in browser.cookies.items()})
        return view

    def double_start(channel, question_id, *, version, reboot=False):
        """Las dos pestañas leen la ronda antes de confirmar en secuencia."""
        history = records.filter(event_id=channel)
        opening = history.get(kind="round.start")
        before = counts()

        def pending_tab():
            view = tab()
            check.assertEqual(view.get(panel).status_code, 200)
            pending = control(question_id, session=view)
            check.assertEqual((pending["event_id"], pending["status"]), (channel, "authorization_required"))
            check.assertNotIn("task_id", pending)
            return view, pending

        first, pending = pending_tab()
        second, other = pending_tab()
        check.assertEqual(other, pending)
        check.assertEqual(counts(), before)
        check.assertFalse(history.filter(kind__in=("planning.enable", "market.publish")).exists())

        offer = operate("enable", permit(channel), session=first)
        check.assertEqual((offer["status"], offer["target_version"]), ("open", f"V{version}"))
        authorization = history.get(kind="planning.enable")
        publication = history.get(kind="market.publish")
        check.assertEqual(authorization.data["start"], opening.sequence)
        check.assertEqual(publication.data["planning_start"], opening.sequence)
        check.assertEqual(publication.data["task_id"], offer["task_id"])
        check.assertLess(authorization.sequence, publication.sequence)
        check.assertFalse(history.filter(kind="market.reserve").exists())
        started = counts()
        check.assertEqual(started[1], before[1])
        saved = list(history.values())
        active = control(question_id, session=first)
        check.assertEqual((active["event_id"], active["version"], active["task_id"]),
                          (channel, pending["version"], offer["task_id"]))
        check.assertNotEqual(active["status"], "authorization_required")

        def unchanged(view):
            check.assertEqual(control(question_id, session=view), active)
            check.assertEqual(counts(), started)
            check.assertEqual(list(history.values()), saved)

        replay = operate("enable", permit(channel), session=second)
        for key in ("status", "task_id", "target_version"):
            check.assertEqual(replay[key], offer[key])
        unchanged(second)
        if reboot:
            restart(root, "supervise")
            connection.close()
        # La recarga por sí sola debe recuperar la oferta, antes de repetir el envío.
        check.assertEqual(second.get(panel).status_code, 200)
        unchanged(second)
        check.assertEqual(operate("enable", permit(channel), session=second), replay)
        # La pestaña antigua no puede cambiar la autorización de la versión.
        for field, value in (("estimated_minutes", 7), ("estimated_tokens", 100), ("margin", 11)):
            conflict = operate("enable", permit(channel) | {field: value}, 400, session=first)
            check.assertEqual(conflict["error"]["code"], "invalid_input")
        unchanged(first)
        return offer

    def turn(channel, index):
        name = list(ids)[index]
        nonce = uuid4().hex[:10]
        samples = 2 + int(nonce[:4], 16) % 9
        method = "distancias iguales" if index == 0 else "cambios de pendiente"
        proposal = dict(general_objective=f"Medir la sombra por {method} en el tramo {nonce}",
                        specific_objectives=[f"Medir en {samples} puntos del tramo {nonce}"],
                        assumptions=[], sources=[])
        if channel == event:
            proposal.update(assumptions=[f"Cielo despejado {nonce}"], sources=[f"Cuaderno ficticio {nonce}"])
        if channel == event and index == 0:
            proposal["branches"] = [dict(text=f"¿Qué sombra hay al {side} de {nonce}?",
                                         contribution=f"Medición al {side} {nonce}") for side in ("norte", "sur")]
        return dict(project_id=pid, event_id=channel, agent=name.lower(), identity=ids[name], alias=name,
                    minutes=60, transport=("rest", "mcp")[index % 2], request_id=uuid4().hex, proposal=proposal)

    def send(data):
        return planificar.execute(kit, "proponer", data, review=reviewed)

    def counts():
        return records.count(), FounderEvent.objects.count()

    def observe(cut=None):
        before = counts()
        params = {} if cut is None else dict(cut=cut)
        saved = pilot_kit(root, "observar", dict(project_id=pid, **params))
        check.assertEqual(saved, operate("observe", params))
        check.assertEqual(counts(), before)
        check.assertNotIn("study", saved)
        check.assertNotIn("fund", saved)
        check.assertEqual(saved["cut"], cut or records.last().sequence)
        return saved

    def page(**params):
        response = visitor.get(url, dict(vista="red", pregunta="P1") | params)
        check.assertEqual(response.status_code, 200)
        return response.content.decode()

    checkpoints = []

    def resume_stage(expected_actions):
        """Contrastar el panel y las instrucciones del kit al cambiar de etapa."""
        before = counts()
        panel_state = state()
        reading = observe()
        check.assertEqual(reading["cut"], panel_state["cut"])
        agenda = {s["question_id"]: s["action"] for s in reading["steps"]}
        check.assertEqual(agenda, expected_actions)
        check.assertEqual([(s["event_id"], s["version"], s["phase"], s["activity"]["proposals"])
                           for s in reading["steps"]],
                          [(r["event_id"], r["version"], r["phase"], r["count"]) for r in panel_state["rounds"]])
        restart(root, "supervise")
        check.assertEqual(observe(), reading)
        restored = state()
        for key in ("rounds", "pending_action", "coverage", "estimates_required", "fund"):
            check.assertEqual(restored[key], panel_state[key])
        check.assertEqual(counts(), before)
        balances = {key: restored["fund"][key] for key in ("reserved_tokens", "confirmed_tokens", "available_tokens")}
        checkpoints.append(dict(cut=reading["cut"], actions=agenda, queue=reading["live_queue"], balances=balances,
                                reconciled=reading["coverage"]["founders"]["reconciled_runs"]))

    check.assertEqual(browser.post(panel, {}, content_type="application/json").status_code, 403)
    visitor.get("/entrar/")
    check.assertEqual(visitor.post(panel, dict(action="enable", data=permit(event)), content_type="application/json",
                                   HTTP_X_CSRFTOKEN=visitor.cookies[portal.CSRF_COOKIE_NAME].value).status_code, 403)
    start = records.get(kind="round.start", event_id=event)
    check.assertEqual(planificacion.prepare(pid, event), dict(status="authorization_required"))
    check.assertEqual(control("P1")["status"], "authorization_required")
    check.assertEqual(counts(), (1, 0))
    initial = observe(1)
    check.assertFalse(kit.exists())
    check.assertIsNone(initial["measured_tokens"])
    check.assertIsNone(initial["live_queue"])
    check.assertEqual(initial["coverage"]["founders"]["runs"], 0)
    initial_step, = initial["steps"]
    check.assertEqual((initial_step["action"], initial_step["activity"]["deliveries"]), ("enable", 0))
    for cut in (True, None, 0, -1, "1", 2):
        operate("observe", dict(cut=cut), 400)
    pilot_kit(root, "observar", dict(project_id=pid, cut=2), reject=True)
    pilot_kit(root, "observar", dict(project_id=uuid4().hex), reject=True)
    pilot_kit(root, "observar", dict(project_id=pid, action="enable"), reject=True)
    check.assertEqual(operate("enable", permit(untouched.root_id), 400)["error"]["code"], "invalid_input")
    check.assertEqual(operate("enable", permit(event))["status"], "fund_not_configured")
    check.assertEqual(submit(browser, "/nueva/", fields).url, url)
    check.assertEqual(operate("enable", permit(event))["status"], "fund_not_configured")
    check.assertEqual(observe()["steps"][0]["action"], "connect_founders")
    with check.assertRaises(PermissionDenied):
        simulate_proposals(pid, event, version=1)
    supervise_rounds()
    check.assertFalse(FounderEvent.objects.exists())
    check.assertEqual(records.count(), 2)
    # Conservar el editor ficticio fuera de la distribución para firmar la
    # actualización posterior. La instalación se hace desde el piloto.
    from kit import ensayo
    from kit.nucleo.instalar import private as private_folder
    from pruebas.test_kit_update import release

    editor = private_folder(root / "editor-local")
    resources, trust = ensayo.publish(editor, ensayo.artifacts())
    distribution = private_folder(private_folder(kit) / "distribucion")
    (distribution / "editor.pem").write_bytes(trust)
    resources.rename(distribution / "servicio")
    ids = restart(root, "instalar")
    check.assertEqual(len(set(ids.values())), 5)
    check.assertEqual(restart(root, "instalar"), ids)
    check.assertEqual(counts(), (2, 0))
    now = int(time())
    policy = dict(identities=ids, daily_tokens=900, period_start=now - 10, period_end=now + 86400)
    operate("connect_founders", {k: v for k, v in policy.items() if k != "daily_tokens"}, 400)
    check.assertFalse(FounderEvent.objects.exists())
    # Evitar que el proceso publique entre la conexión del fondo y la pausa.
    pause(project, admin, "pause")
    check.assertEqual(operate("connect_founders", policy), dict(connected=True))
    check.assertEqual(operate("connect_founders", policy), dict(connected=False))
    paused_fund = state()["fund"]
    restart(root, "supervise")
    check.assertEqual(control("P1")["status"], "paused")
    check.assertEqual(observe()["steps"][0]["action"], "resume_project")
    check.assertEqual(state()["pending_action"], dict(action="resume_project"))
    check.assertFalse(records.filter(kind="market.publish").exists())
    # Esperar un latido en pausa para que la prueba no dependa de la carrera
    # entre la primera marca del arranque y el primer barrido.
    from servidor.comprobacion import INTERVALO, reciente
    mark = reciente()
    deadline = monotonic() + 3 * INTERVALO
    while reciente() == mark and monotonic() < deadline:
        sleep(0.1)
    check.assertNotEqual(reciente(), mark)
    check.assertFalse(records.filter(kind="market.publish").exists())
    pause(project, admin, "resume")
    # Sin reinicio, sin segunda habilitación y sin invocar al trabajador aquí.
    deadline = monotonic() + 3 * INTERVALO
    while not records.filter(kind="market.publish").exists() and monotonic() < deadline:
        sleep(0.05)
    publication = records.get(kind="market.publish")
    check.assertEqual((publication.event_id, publication.data["planning_start"], publication.reason),
                      (event, start.sequence, start.data["criteria"]))
    check.assertEqual(records.get(kind="planning.enable").data["start"], start.sequence)
    check.assertEqual(timeline(untouched.pk).count(), 1)
    check.assertEqual(list(FounderEvent.objects.values_list("kind", flat=True)), ["connect"])
    balance = state()["fund"]
    check.assertEqual(balance, paused_fund)
    activation = dict(planning_start=publication.data["planning_start"], published=publication.sequence,
                      task_id=publication.data["task_id"], reservations=records.filter(kind="market.reserve").count(),
                      available_tokens=balance["available_tokens"])
    check.assertEqual((balance["reserved_tokens"], balance["confirmed_tokens"]), (0, 0))
    check.assertEqual(control("P1")["task_id"], activation["task_id"])
    check.assertIn("Tarea publicada · Propuestas independientes", browser.get(panel).content.decode())
    before = counts()
    restart(root, "supervise")
    offer = operate("enable", permit(event))
    check.assertEqual(counts(), before)
    check.assertEqual((offer["status"], offer["target_version"]), ("open", "V1"))
    check.assertIn("Tarea publicada · Propuestas independientes", browser.get(panel).content.decode())
    check.assertEqual(control("P1")["task_id"], offer["task_id"])
    check.assertEqual(control("P1")["inputs"], dict(ready=True, missing=[], causes=[]))
    check.assertIsNone(state()["pending_action"])
    check.assertIn(question, page())
    check.assertNotIn(offer["task_id"], page())
    check.assertEqual(mercado.open_task_ids(pid, event, now=now), [])
    outsider = mercado.Session("visitante", "ses", frozenset({"planning"}), 60, 200)
    check.assertEqual(mercado.recommendations(pid, session=outsider), [])
    with check.assertRaises(Rejected):
        mercado.reserve_task(pid, session=outsider, task_id=offer["task_id"], task_version="t1",
                             role="round_proposal", slot_id="slot_1")

    a, b = turn(event, 0), turn(event, 1)
    check.assertNotEqual(a["identity"], b["identity"])
    check.assertNotEqual(a["agent"], b["agent"])

    def assert_private(data, *views):
        # Todas las partes del escrito contienen la marca privada del titular.
        marker = data["proposal"]["general_objective"].split()[-1]
        rendered = json.dumps(views, ensure_ascii=False)
        for value in (marker, data["request_id"]):
            check.assertNotIn(value, rendered)

    def assignment(data):
        return restart(root, "encargo", {k: data[k] for k in ("project_id", "event_id", "agent", "identity")})

    def remembered(data, **filters):
        request = {k: data[k] for k in ("project_id", "agent", "identity")}
        return restart(root, "encargo", dict(request, recordado=True, **filters))["reference"]

    check.assertEqual(assignment(dict(a, project_id=untouched.pk, event_id=untouched.root_id)),
                      dict(status="authorization_required"))
    not_enabled = dict(a, project_id=untouched.pk, event_id=untouched.root_id)
    origin = planificar._client(kit / "distribucion")
    index = origin.resources / "resources.json"
    saved_index = index.read_bytes()
    try:
        index.write_bytes(b"{}")
        with patch.object(origin, "open_profile") as profile, patch.object(planificacion, "assignment") as reader:
            with check.assertRaises((OSError, ValueError, KeyError)):
                turno_local.assignment(pid, event, client=origin, destination=kit / "kit",
                                       agent=a["agent"], identity=a["identity"])
            profile.assert_not_called()
            reader.assert_not_called()
    finally:
        index.write_bytes(saved_index)
    check.assertIn("authorization_required", pilot_kit(root, "enviar", not_enabled, reject=True))
    check.assertEqual(restart(root, "hojas", dict(project_id=pid, skill="planning", minutes=60, tokens=200)),
                      dict(leaves=[]))
    pilot_kit(root, "enviar", a, shared=True, reject=True)
    pilot_kit(root, "enviar", dict(a, event_id=untouched.root_id), reject=True)
    pilot_kit(root, "enviar", dict(a, identity=b["identity"]), reject=True)
    pilot_kit(root, "enviar", dict(a, proposal=dict(a["proposal"], permissions=True)), reject=True)
    restart(root, "proponer", a)
    check.assertIsNone(remembered(a))
    check.assertEqual(restart(root, "acuse", a), dict(status="not_received"))
    with check.assertRaises(PermissionDenied):
        propose(pid, event, actor_id=a["identity"], proposal=a["proposal"])
    delegated = mercado.Session(a["identity"], "delegada", frozenset({"planning"}), 60, 200, delegated=True)
    with check.assertRaisesRegex(Rejected, "task_no_longer_open"):
        mercado.select_task(pid, session=delegated, event_id=event)
    check.assertEqual(counts(), before)
    brief = assignment(a)
    check.assertEqual((brief["role"], brief["channel_id"]), ("round_proposal", event))
    check.assertNotIn("general_objective", brief)
    check.assertEqual((brief["task_id"], brief["text"], brief["status"]), (offer["task_id"], question, "open"))
    check.assertEqual(brief["background"], fields["context"])
    check.assertEqual((brief["estimated_minutes"], brief["estimated_tokens"], brief["margin"]), (6, 90, 10))
    check.assertEqual(operate("enable", permit(event)), offer)
    connection.close()
    check.assertEqual(operate("enable", permit(event)), offer)
    for field, value in (("estimated_minutes", 7), ("estimated_tokens", 100), ("margin", 11)):
        conflict = operate("enable", permit(event) | {field: value}, 400)
        check.assertEqual(conflict["error"]["code"], "invalid_input")
    check.assertEqual(counts(), before)
    check.assertEqual(records.filter(event_id=event, kind="planning.enable").count(), 1)
    check.assertEqual(records.filter(event_id=event, kind="market.publish").count(), 1)
    check.assertEqual(assignment(a), brief)
    with check.assertRaises(PermissionError):
        planificar.execute(kit, "proponer", a, review=lambda preview: False)

    def switch_profile(preview):
        reviewed(preview)
        client = planificar._client(kit / "distribucion")
        client.open_profile(kit / "kit", b["agent"], expected_agent_id=b["identity"])
        return True

    with check.assertRaisesRegex(PermissionError, "titular"):
        planificar.execute(kit, "proponer", a, review=switch_profile)
    check.assertIsNone(remembered(a))
    with check.assertRaises(PermissionDenied):
        send(dict(a, identity="0" * 64))
    with check.assertRaises(ValueError):
        send(dict(a, proposal=dict(a["proposal"], specific_objectives=[])))
    check.assertEqual(counts(), before)

    original = turno_local.exchange

    # Alterar el acuse del depósito real en la respuesta del anfitrión. Los dos
    # transportes deben descartar el texto adicional y abortar el turno entero.
    def corrupt(root, trust, route, op, envelope, dispatch, **options):
        def reply(name, request):
            response = dispatch(name, request)
            if name == "collaborate":
                response["result"]["resumen"] = "Texto que no pertenece al acuse"
            return response

        return original(root, trust, route, op, envelope, reply, **options)

    for data in (a, b):
        with patch.object(turno_local, "exchange", corrupt), check.assertRaises(OSError):
            send(data)
        check.assertEqual(counts(), before)
        reference = remembered(data)
        check.assertEqual(set(reference), {"project_id", "event_id", "question_id", "task_id", "task_version",
                                            "installation", "kit_version"})
        check.assertEqual((reference["project_id"], reference["event_id"]), (pid, event))
        for key in ("question_id", "task_id", "task_version"):
            check.assertEqual(reference[key], brief[key])
        check.assertEqual(restart(root, "acuse", data), dict(status="not_received"))
        if data is a:
            check.assertIsNone(remembered(b))

    operation = turno_local._Profile.operation

    def checked_operation(member, transport):
        call = operation(member, transport)
        service = member.host.service

        def checked(op, body, **options):
            if op == "collaborate":
                sid = body["session_id"]
                admission = service.admissions[sid]
                before_call = counts()
                control = Mock(side_effect=[True, False])
                denied = replace(admission, authorize=control)
                wrong = replace(admission, founder=replace(admission.founder, task_version="t2"))
                other_run = replace(admission, founder=replace(admission.founder, run_id="otro"))
                for altered in (denied, wrong, other_run):
                    with patch.dict(service.admissions, {sid: altered}), check.assertRaisesRegex(
                            Rejected, "permission_denied"):
                        call(op, body, **options)
                chosen = service.selected[sid]
                for selection in (None, dict(chosen, slot_ids=[]), dict(chosen, task_version="t2")):
                    with patch.dict(service.selected, {sid: selection}), check.assertRaisesRegex(
                            Rejected, "permission_denied"):
                        call(op, body, **options)
                check.assertEqual(control.call_count, 2)
                service.closed.add(sid)
                try:
                    with check.assertRaisesRegex(Rejected, "session_closed"):
                        call(op, body, **options)
                finally:
                    service.closed.remove(sid)
                expires = records.get(kind="market.reserve", actor_id=a["identity"]).data["expires_at"]
                with patch.object(service, "clock", return_value=expires), check.assertRaisesRegex(
                        Rejected, "reservation_expired"):
                    call(op, body, **options)
                check.assertEqual(counts(), before_call)
                check.assertIn("sequence", call(op, body, **options))
                raise ConnectionAbortedError
            return call(op, body, **options)

        return checked

    with patch.object(turno_local._Profile, "operation", checked_operation), check.assertRaises(ConnectionAbortedError):
        send(a)
    check.assertEqual(counts(), before)
    check.assertEqual(fundadores.summary(user=admin)["reserved_tokens"], 0)

    # Tras la caída del proceso se reinician también Django y el motor del piloto.
    connection.close()
    interrupted = subprocess.run(
        [sys.executable, "-B", "-m", "pruebas.planificacion_case", "--corte"],
        input=json.dumps(a), capture_output=True, text=True, timeout=30,
        env=dict(os.environ, LA_HORDA_KIT="enviar", LA_HORDA_PERFILES=str(kit)))
    check.assertEqual(interrupted.returncode, 83, interrupted.stderr)
    restart(root, "supervise")
    check.assertEqual(restart(root, "acuse", a), dict(status="not_received"))
    check.assertEqual(counts(), before)
    check.assertEqual(assignment(a), brief)
    after_cut = state()
    check.assertEqual(after_cut["fund"]["reserved_tokens"], 0)
    check.assertEqual(after_cut["coverage"]["founders"]["runs"], 0)
    check.assertEqual(timeline(untouched.pk).count(), 1)

    deposit = turno_local.entrada.round_proposal
    choices = {}
    budgets = {"rest": {}, "mcp": {}}

    def measured_exchange(root, trust, route, op, envelope, dispatch, **options):
        result = original(root, trust, route, op, envelope, dispatch, **options)
        # Lecturas dentro del turno manual. Ninguna representa un cargo externo.
        stage = {"select_task": "authorized", "reserve_task": "held", "close_session": "settled"}.get(op)
        if stage:
            check.assertIn("result", result)
            check.assertNotIn(stage, budgets[route])
            amounts = fundadores.summary(user=admin)
            budgets[route][stage] = {k: amounts[k] for k in (
                "available_tokens", "reserved_tokens", "confirmed_tokens", "pending_runs",
                "reserved_micros", "spent_micros")}
        return result

    def check_deposit(*args, call, **kwargs):
        choices[a["identity"]] = kwargs["offer"], kwargs["reservation"]

        def signed(op, body, **version):
            # La plaza ya está reservada. El titular conserva solo la ficha pública de su versión.
            check.assertEqual(planificacion.assignment(pid, event, a["identity"]), brief)
            for field in ("reservation_id", "channel_id", "question_id", "target_version"):
                with check.assertRaisesRegex(Rejected, "permission_denied"):
                    call(op, dict(body, **{field: "otro"}), **version)
            with check.assertRaises(ValueError):
                call(op, dict(body, agent_id=b["identity"]), **version)
            check.assertEqual(fundadores.summary(user=admin)["reserved_tokens"], 100)
            ack = call(op, body, **version)
            check.assertEqual(call(op, body, **version), ack)
            with check.assertRaisesRegex(Rejected, "proposal_conflict"):
                call(op, dict(body, proposal=dict(body["proposal"], sources=[])), **version)
            return ack

        return deposit(*args, call=signed, **kwargs)

    with (patch.object(turno_local.entrada, "round_proposal", check_deposit),
          patch.object(turno_local, "exchange", measured_exchange)):
        first = send(a)
    check.assertEqual(set(first), {"request_id", "sequence"})
    check.assertEqual(first["request_id"], a["request_id"])
    check.assertEqual(public_round(pid, event)["proposals"], [])
    check.assertNotIn(a["proposal"]["general_objective"], page())
    check.assertEqual(control("P1")["count"], 1)
    first_read = observe(records.last().sequence)
    check.assertEqual(first_read["steps"][0]["action"], "kit_proposals")
    check.assertEqual(first_read["coverage"]["founders"]["reconciled_runs"], 1)
    check.assertEqual(assignment(a), {"status": "already_submitted"})
    other_brief = assignment(b)
    check.assertEqual(other_brief, brief)
    assert_private(a, other_brief, first_read, page(), read_debate(event), remembered(b))
    # Dos acuses del primer depósito no acreditan un segundo original.
    for duplicate in (True, False):
        with transaction.atomic():
            binding = records.get(event_id=event, kind="planning.receipt")
            extra = append(project, event, kind="round.initial", actor_id=b["identity"],
                           reason="Original de control sin acuse", data=b["proposal"])
            # El segundo caso conserva el autor y la secuencia, pero cruza la reserva.
            wrong = append(project, event, kind="planning.receipt", reason="Acuse de control",
                           actor_id=a["identity"] if duplicate else b["identity"],
                           data=binding.data if duplicate else dict(binding.data, sequence=extra.sequence))
            invalid = dict(event_id=event, request_id=uuid4().hex, cut=wrong.sequence,
                           input=dict(reason="Comprobar los acuses"))
            check.assertEqual(operate("reveal", invalid, 409)["error"]["code"], "unbound_proposal")
            for params in ({}, dict(cut=wrong.sequence)):
                check.assertEqual(operate("observe", params)["steps"][0]["action"], "verify_receipts")
            check.assertEqual(records.last(), wrong)
            transaction.set_rollback(True)
    check.assertEqual(state()["coverage"]["founder_reserved_tokens"], 0)
    check.assertEqual(operate("reveal", dict(event_id=event, request_id="early", cut=state()["cut"],
                                             input=dict(reason="Antes de tiempo")), 400)["error"]["code"],
                      "invalid_input")
    before = counts()
    # Recuperar el estado privado con un original confirmado y la segunda plaza libre.
    restart(root, "supervise")
    check.assertEqual(control("P1")["count"], 1)
    check.assertEqual(read_debate(event)["proposals"], [])
    check.assertEqual(assignment(b), brief)
    with transaction.atomic():
        stored_first = records.get(kind="round.initial")
        due = stored_first.occurred_at + timedelta(hours=start.data["review_hours"])
        review_due_rounds(now=due, local_limit=8)
        review_due_rounds(now=due, local_limit=8)
        review = records.get(kind="round.review")
        check.assertEqual(review.data["reference"], first["sequence"])
        check.assertEqual(review.data["proposal_count"], 1)
        check.assertEqual(timeline(untouched.pk).count(), 1)
        transaction.set_rollback(True)
    resumed = dict(interrupted=interrupted.returncode, rolled_back_to=after_cut["cut"],
                   reserved_tokens=after_cut["fund"]["reserved_tokens"],
                   runs=after_cut["coverage"]["founders"]["runs"],
                   original=first["sequence"], deadline_reference=review.data["reference"],
                   other_events=timeline(untouched.pk).count())
    check.assertEqual(restart(root, "enviar", a), first)
    check.assertEqual(restart(root, "acuse", a), first)
    check.assertEqual(restart(root, "acuse", b), dict(status="not_received"))
    check.assertEqual(operate("enable", dict(permit(event), margin=20), 400)["error"]["code"], "invalid_input")
    with check.assertRaisesRegex(Rejected, "proposal_conflict"):
        send(dict(a, proposal=dict(a["proposal"], assumptions=[])))
    with check.assertRaisesRegex(Rejected, "proposal_conflict"):
        send(dict(a, request_id=uuid4().hex))
    check.assertEqual(counts(), before)

    # El turno manual es la transacción durable. Cortar después de guardar el original.
    attempts = records.filter(event_id=event, actor_id=b["identity"])

    def interrupt(project, channel, *, kind, **fields):
        if kind != "planning.receipt":
            return append(project, channel, kind=kind, **fields)
        stored = attempts.get(kind="round.initial")
        booking = attempts.get(kind="market.reserve")
        check.assertEqual(stored.data, b["proposal"])
        check.assertEqual(fields["data"], dict(sequence=stored.sequence, request_id=b["request_id"],
                                               reservation_id=booking.data["reservation_id"]))
        raise ConnectionAbortedError("Corte antes del acuse")

    with patch.object(planificacion, "append", interrupt), check.assertRaisesRegex(
            ConnectionAbortedError, "Corte antes del acuse"):
        send(b)
    connection.close()
    check.assertEqual(counts(), before)
    check.assertFalse(attempts.filter(kind__in=("market.reserve", "round.initial", "planning.receipt")).exists())
    check.assertEqual(restart(root, "acuse", b), dict(status="not_received"))
    received = []

    def inspect(*args, **kwargs):
        result = measured_exchange(*args, **kwargs)
        if args[3] == "reserve_task":
            from kit.nucleo.reservas import _slot_confirmed, _slot_request
            selection = _slot_request(args[4])["input"]
            check.assertEqual(selection["role"], "round_proposal")
            check.assertTrue(_slot_confirmed(result["result"], selection, b["identity"]))
        received.append((args[3], result))
        return result

    with patch.object(turno_local, "exchange", inspect):
        second = send(b)
    check.assertEqual([op for op, _ in received],
                      ["open_session", "select_task", "reserve_task", "collaborate", "close_session"])
    lease_id = dict(received)["reserve_task"]["result"]["reservation_id"]
    choices[b["identity"]] = (dict(received)["select_task"]["result"], dict(received)["reserve_task"]["result"])
    check.assertEqual(attempts.get(kind="market.reserve").data["reservation_id"], lease_id)
    check.assertEqual(attempts.get(kind="planning.receipt").data, dict(second, reservation_id=lease_id))
    check.assertEqual(attempts.get(kind="round.initial").sequence, second["sequence"])
    assert_private(a, received)
    check.assertNotIn(b["proposal"]["general_objective"], page())
    check.assertNotEqual(first["sequence"], second["sequence"])
    check.assertEqual(public_round(pid, event)["proposals"], [])
    check.assertEqual(control("P1")["count"], 2)
    private = observe()
    check.assertEqual(private["live_queue"], dict(pending=0, active=0))
    check.assertEqual(private["steps"][0]["action"], "reveal")
    check.assertEqual(private["steps"][0]["public_participants"], [])
    for data in (a, b):
        for value in (data["alias"], data["identity"], data["request_id"], data["proposal"]["general_objective"]):
            check.assertNotIn(value, json.dumps(private))
    bookings = list(records.filter(kind="market.reserve", event_id=event))
    check.assertEqual(len(bookings), 2)
    # Verificar los dos originales aún sellados contra el envío del titular,
    # sin pasar el contenido del primero al segundo para consultar su acuse.
    deposits = []
    for data, ack, booking in ((a, first, bookings[0]), (b, second, bookings[1])):
        actor, lease = data["identity"], booking.data
        own = records.filter(event_id=event, actor_id=actor)
        stored = own.get(kind="round.initial")
        check.assertEqual(stored.data, data["proposal"])
        check.assertEqual(ack, dict(request_id=data["request_id"], sequence=stored.sequence))
        check.assertEqual((booking.actor_id, lease["agent_id"], lease["founder"]), (actor, actor, True))
        selection, reservation = choices[actor]
        for key in ("role", "task_id", "task_version", "target_version"):
            check.assertEqual((selection[key], reservation[key], lease[key]), (brief[key],) * 3)
        check.assertEqual(selection["slot_ids"], [lease["slot_id"]])
        for key in ("slot_id", "reservation_id", "tracking_url"):
            check.assertEqual(reservation[key], lease[key])
        rid = lease["reservation_id"]
        binding = own.get(kind="planning.receipt")
        check.assertEqual(binding.data, dict(ack, reservation_id=rid))
        check.assertEqual(own.get(kind="market.release").data["reservation_id"], rid)
        movements = FounderEvent.objects.filter(actor_id=actor, data__project_id=pid,
                                                 data__session_id=lease["session_id"], data__reservation_id=rid)
        hold, settled = movements.get(kind="start"), movements.get(kind="settle")
        check.assertEqual(hold.data["run_id"], settled.data["run_id"])
        check.assertEqual((hold.data["maximum_tokens"], hold.data["margin"], hold.data["reserved_tokens"],
                           settled.data["tokens"]), (brief["estimated_tokens"], brief["margin"], 100, 0))
        stages = budgets[data["transport"]]
        check.assertEqual(list(stages), ["authorized", "held", "settled"])
        idle = dict(available_tokens=policy["daily_tokens"], reserved_tokens=0, confirmed_tokens=0,
                    pending_runs=0, reserved_micros=0, spent_micros=0)
        check.assertEqual(stages["authorized"], idle)
        check.assertEqual(stages["held"], dict(idle, available_tokens=policy["daily_tokens"] - 100,
                                               reserved_tokens=100, pending_runs=1,
                                               reserved_micros=hold.data["reserved_micros"]))
        check.assertEqual(stages["settled"], idle)
        check.assertLess(hold.sequence, settled.sequence)
        check.assertLess(booking.sequence, stored.sequence)
        check.assertLess(stored.sequence, binding.sequence)
        assert_private(data, private, page(), read_debate(event))
        deposits.append(dict(transport=data["transport"], reservation=booking.sequence,
                             original=stored.sequence, receipt=binding.sequence, held=hold.data["reserved_tokens"],
                             measured=settled.data["tokens"]))
    check.assertNotEqual(bookings[0].data["reservation_id"], bookings[1].data["reservation_id"])
    home = visitor.get("/").content.decode()
    for booking in bookings:
        check.assertNotIn(booking.data["tracking_url"], home)
    stale = dict(event_id=event, request_id=uuid4().hex, cut=first["sequence"], input=dict(reason="Corte anterior"))
    check.assertEqual(operate("reveal", stale, 409)["error"]["code"], "cut_changed")
    check.assertEqual(public_round(pid, event)["proposals"], [])
    reserved = read_debate(event)
    check.assertEqual((reserved["proposals"], reserved["comments"], reserved["decision"]), ([], [], None))
    operate("status", dict(event_id=untouched.root_id), 400)
    before = counts()
    operate("decide", command(reserved, dict(selected=first["sequence"], scope=token, dissent=[],
                                              reason="Antes de la apertura")), 400)
    check.assertEqual(counts(), before)

    resume_stage({"P1": "reveal"})
    check.assertEqual(read_debate(event), reserved)
    opening = advance("reveal", event, reason="Comparar los dos recorridos")
    revealed = observe(opening["sequence"])
    check.assertEqual(revealed["steps"][0]["action"], "discuss")
    check.assertCountEqual(revealed["steps"][0]["public_participants"], [a["alias"], b["alias"]])
    resume_stage({"P1": "discuss"})
    home = visitor.get("/").content.decode()
    for booking in bookings:
        link = booking.data["tracking_url"]
        check.assertEqual(home.count(link), 1)
        check.assertEqual(visitor.get(link).status_code, 200)
        for private in ("session_id", "reservation_id"):
            check.assertNotIn(booking.data[private], home)
    check.assertEqual(mercado.recommendations(pid, session=mercado.Session(
        ids["Vega"], "ses", frozenset({"planning"}), 60, 200)), [])
    check.assertNotIn(a["proposal"]["general_objective"], page(corte=1))
    debate = page()
    check.assertIn("Comparar propuestas", debate)
    for data in (a, b):
        check.assertIn(data["proposal"]["general_objective"], debate)
        check.assertNotIn(data["request_id"], debate)
    opened = read_debate(event)
    check.assertEqual(opened["proposals"], [dict(sequence=ack["sequence"], proposal=data["proposal"])
                                             for ack, data in ((first, a), (second, b))])
    for data in (a, b):
        for field in ("identity", "request_id"):
            check.assertNotIn(data[field], json.dumps(opened))
    comment = f"Medir a la misma hora en {token}"
    note = advance("discuss", event, action="ampliar", target=first["sequence"],
                   comment=comment, evidence="Registro horario del recorrido")
    reason = f"Comparar orientaciones antes de agregar {token}"
    specs = [dict(branch, scope="Un jardín", general_objective=branch["text"], specific_objectives=["Medir"],
                  assumptions=[], closure_criteria=["Obtener dos medidas"])
             for branch in opened["proposals"][0]["proposal"]["branches"]]
    dissent = f"Contrastar también la hora de {token}"
    choice = dict(selected=first["sequence"], reason=reason, scope="Los dos jardines",
                  dissent=[dissent], closure_criteria=["Dos jardines"], children=specs)
    before = counts()
    check.assertEqual(operate("decide", command(opened, choice), 409)["error"]["code"], "cut_changed")
    current = read_debate(event)
    check.assertEqual(current["comments"][0]["reason"], comment)
    # Solo el original elegido aporta ramas. No aceptar códigos o versiones del cliente.
    indexed = [dict(branch_index=i, **{k: v for k, v in spec.items() if k not in ("text", "contribution")})
               for i, spec in enumerate(specs)]
    for change in (dict(question_id="P20"), dict(event_id=event), dict(version=2), dict(text="Otra"),
                   dict(contribution="Otra"), dict(branch_index=True), dict(branch_index=-1),
                   dict(branch_index=1), dict(branch_index=2)):
        operate("decide", command(current, dict(choice, children=[indexed[0] | change, indexed[1]])), 400)
    operate("decide", command(current, dict(choice, selected=second["sequence"], children=indexed)), 400)
    for change in (dict(selected=note["sequence"]), dict(selected=True), dict(reason=" "), dict(dissent="texto"),
                   dict(verdict="confirmed"), dict(actor_id="tercero"), dict(closure_criteria=[False])):
        operate("decide", command(current, choice | change), 400)
    request = command(current, choice)
    check.assertEqual(visitor.post(panel, dict(action="decide", data=request), content_type="application/json",
                                   HTTP_X_CSRFTOKEN=visitor.cookies[portal.CSRF_COOKIE_NAME].value).status_code, 403)
    check.assertEqual(counts(), before)
    with transaction.atomic():
        # Un acuse del otro titular no habilita la misma secuencia.
        extra = append(project, event, kind="round.initial", actor_id=ids["Vega"],
                       reason="Original de control", data=turn(event, 2)["proposal"])
        receipt = append(project, event, kind="planning.receipt", actor_id=b["identity"],
                         reason="Acuse ajeno de control", data=dict(sequence=extra.sequence))
        check.assertEqual(operate("decide", dict(request, cut=receipt.sequence), 409)["error"]["code"],
                          "unbound_proposal")
        check.assertEqual(records.last(), receipt)
        transaction.set_rollback(True)
    pause(project, admin, "pause")
    operate("decide", command(read_debate(event), choice), 403)
    pause(project, admin, "resume")
    incomplete = [specs[0], dict(specs[1], closure_criteria=[])]
    pending = advance("decide", event, **dict(choice, children=incomplete))
    check.assertEqual((pending["decision"], pending["children"]), ("reconsider", []))
    check.assertEqual([r["phase"] for r in state()["rounds"]], ["reconsider"])
    check.assertEqual(state()["operational"]["leaves"], [])
    check.assertIsNone(scientific_state(pid, event))
    connection.close()
    draft = read_debate(event)["decision"]
    check.assertEqual(draft["proposed_children"], incomplete)
    check.assertEqual((draft["alternatives"], draft["discussion"]), ([second["sequence"]], [note["sequence"]]))
    check.assertIn("El debate sigue abierto", visitor.get(draft["url"]).content.decode())
    correction = advance("discuss", event, action="corregir", target=first["sequence"],
                         comment=f"Precisar la medición del sur en {token}", evidence="Dos lecturas por jardín")
    children = draft["proposed_children"]
    children[1]["closure_criteria"] = specs[1]["closure_criteria"]
    check.assertEqual(children, specs)
    split = advance("decide", event, **dict(choice, children=indexed))
    check.assertEqual(split["decision"], "split")
    check.assertEqual(len(split["children"]), 2)
    resume_stage({"P1": "follow_children", "P2": "enable", "P3": "enable"})
    check.assertEqual(assignment(turn(event, 2)), {"status": "round_closed"})
    check.assertIn(comment, page())
    check.assertIn(reason, page())
    final = read_debate(event)["decision"]
    check.assertEqual(final["children"], split["children"])
    check.assertEqual([c["question_id"] for c in final["children"]], ["P2", "P3"])
    check.assertEqual(len({event, *(c["event_id"] for c in final["children"])}), 3)
    for spec, ref in zip(specs, final["children"], strict=True):
        start = records.get(event_id=ref["event_id"], kind="round.start")
        check.assertEqual((start.data["visible_from"], start.data["background"]),
                          (split["sequence"], spec["contribution"]))
        check.assertEqual(control(ref["question_id"])["text"], spec["text"])
    check.assertEqual(final["discussion"], [note["sequence"], correction["sequence"]])
    check.assertEqual((final["selected"], final["dissent"]), (first["sequence"], [dissent]))
    check.assertNotIn("proposed_children", final)
    decision_page = visitor.get(final["url"]).content.decode()
    for label in (comment, reason, dissent, "La respuesta se evalúa por separado."):
        check.assertIn(label, decision_page)
    check.assertIn("El debate sigue abierto", visitor.get(draft["url"]).content.decode())
    check.assertIsNone(scientific_state(pid, event))
    child = split["children"][0]
    eid = child["event_id"]
    filters = dict(project_id=pid, skill="length", minutes=60, tokens=200)
    estimate = dict(skill="length", estimated_minutes=8, estimated_tokens=120)
    check.assertEqual(state()["estimates_required"], [])
    operate("publish_leaves", dict(cut=state()["cut"], work={eid: estimate}), 400)
    check.assertEqual(restart(root, "hojas", filters)["leaves"], [])
    for spec in specs:
        check.assertIn(spec["text"], page(vista="arbol"))
    child_offer = double_start(eid, child["question_id"], version=1, reboot=True)
    check.assertEqual(control(split["children"][1]["question_id"])["status"], "authorization_required")
    child_brief = assignment(turn(eid, 1))
    check.assertEqual((child_brief["channel_id"], child_brief["task_id"], child_brief["target_version"]),
                      (eid, child_offer["task_id"], child_offer["target_version"]))
    for field in ("text", "general_objective", "specific_objectives"):
        check.assertEqual(child_brief[field], specs[0][field])
    check.assertEqual(child_brief["background"], specs[0]["contribution"])
    check.assertEqual(child_brief["criteria"], " · ".join(specs[0]["closure_criteria"]))
    check.assertNotIn(specs[1]["text"], str(child_brief))
    child_a, child_b = turn(eid, 0), turn(eid, 1)
    child_a["request_id"] = a["request_id"]
    check.assertEqual(child_a["identity"], a["identity"])
    leaf_a = restart(root, "enviar", child_a)
    check.assertEqual(assignment(turn(eid, 1)), child_brief)
    leaf_b = restart(root, "enviar", child_b)
    check.assertEqual(remembered(child_b)["event_id"], eid)
    check.assertEqual(remembered(b, event_id=event, task_version=brief["task_version"]), reference)
    check.assertIsNone(remembered(b, event_id=event, task_version="t999"))
    for data, ack in ((a, first), (b, second), (child_a, leaf_a), (child_b, leaf_b)):
        stored = records.get(event_id=data["event_id"], kind="round.initial", actor_id=data["identity"])
        check.assertEqual(stored.data, data["proposal"])
        check.assertEqual(ack, dict(request_id=data["request_id"], sequence=stored.sequence))
    advance("reveal", eid, reason="Dos criterios para el norte")
    assessment = dict(bounded=True, independent_check=True, little_gain=True)
    unassessed = dict(scope="Sector norte", dissent=[], reason="Falta la unidad", assessment=assessment)
    operate("decide", command(read_debate(eid), dict(unassessed, selected=first["sequence"])), 400)
    reconsider = advance("decide", eid, selected=leaf_b["sequence"], **unassessed)
    check.assertEqual(reconsider["decision"], "reconsider")
    check.assertEqual(state()["operational"]["leaves"], [])
    check.assertTrue(read_debate(eid)["decision"]["missing_criteria"])
    check.assertEqual(restart(root, "hojas", filters)["leaves"], [])
    operate("decide", command(read_debate(eid), dict(unassessed, selected=leaf_b["sequence"],
                                                      closure_criteria=["Longitud"])), 400)
    atomic = advance("decide", eid, selected=leaf_b["sequence"], reason="Una medida reproducible",
                     scope="Sector norte", closure_criteria=["Registrar la longitud en metros"], dissent=[],
                     assessment=assessment, assessment_reasons=dict(
                         bounded="Un tramo", independent_check="Se repite con cinta", little_gain="Una sola medida"))
    check.assertEqual(atomic["decision"], "atomic")
    check.assertIsNone(scientific_state(pid, eid))
    # La oferta privada de planificación no cuenta como convocatoria de la hoja.
    leaf, = state()["operational"]["leaves"]
    check.assertEqual((leaf["question"], leaf["state"], leaf["call"]),
                      (child["question_id"], "sin_convocatoria", None))
    decided = read_debate(eid)["decision"]
    check.assertEqual(decided["assessment"], assessment)
    check.assertEqual(set(decided["assessment_reasons"]), set(assessment))
    ready = state()
    needed, = ready["estimates_required"]
    check.assertEqual((needed["event_id"], needed["closure_criteria"]), (eid, decided["closure_criteria"]))
    work = dict(cut=ready["cut"], work={needed["event_id"]: estimate})
    before = counts()
    for invalid in ({}, {split["children"][1]["event_id"]: estimate}, {eid: {"skill": "length"}},
                    {eid: dict(estimate, estimated_minutes=False)}, {eid: dict(estimate, estimated_tokens=-1)},
                    {eid: dict(estimate, skill="dos\nlíneas")}):
        operate("publish_leaves", dict(work, work=invalid), 400)
    check.assertEqual(restart(root, "hojas", filters)["leaves"], [])
    check.assertEqual(counts(), before)
    published = operate("publish_leaves", work)
    check.assertEqual(operate("publish_leaves", work), published)
    check.assertEqual(state()["estimates_required"], [])
    leaves = restart(root, "hojas", filters)["leaves"]
    check.assertEqual([row["event_id"] for row in leaves], [eid])
    check.assertEqual({k: leaves[0][k] for k in estimate}, estimate)
    check.assertEqual(restart(root, "hojas", dict(filters, tokens=119))["leaves"], [])
    check.assertEqual(leaves[0]["task_id"], published["tasks"][child["question_id"]])
    check.assertEqual(control(child["question_id"])["phase"], "atomic")
    check.assertEqual(control(split["children"][1]["question_id"])["status"], "authorization_required")
    check.assertIn("Cobertura de tokens del proyecto", browser.get(panel).content.decode())

    before = counts()
    check.assertEqual(restart(root, "web", fields), url)
    check.assertEqual(restart(root, "enviar", b), second)
    check.assertEqual(restart(root, "enviar", child_a), leaf_a)
    resume_stage({"P1": "follow_children", "P2": "await_reservation", "P3": "enable"})
    check.assertEqual(restart(root, "hojas", filters)["leaves"], leaves)
    check.assertEqual(read_debate(event)["decision"], final)
    check.assertEqual(read_debate(eid)["decision"]["kind"], "atomic")

    def reservation(channel):
        return records.get(event_id=channel, kind="market.reserve", actor_id=a["identity"]).data["reservation_id"]

    check.assertNotEqual(reservation(event), reservation(eid))
    for data, ack, other_event in ((a, first, eid), (child_a, leaf_a, event)):
        channel = data["event_id"]
        args = (pid, channel, a["identity"], a["request_id"], data["proposal"])
        check.assertEqual(planificacion.receipt(*args, reservation_id=reservation(channel)), ack)
        with check.assertRaisesRegex(Rejected, "proposal_conflict"):
            planificacion.receipt(*args, reservation_id=reservation(other_event))
        check.assertEqual(restart(root, "acuse", data), ack)
        crossed = dict(data, event_id=other_event)
        check.assertIn("proposal_conflict", pilot_kit(root, "acuse", crossed, reject=True))
    check.assertEqual(restart(root, "acuse", child_b), leaf_b)
    check.assertIn("proposal_conflict", pilot_kit(root, "acuse", dict(b, request_id="ajena"), reject=True))
    check.assertEqual(counts(), before)
    check.assertEqual(timeline(untouched.pk).count(), 1)
    check.assertEqual(records.filter(kind="round.start", event_id=event).count(), 1)
    for kind in ("round.initial", "planning.receipt", "market.reserve", "market.release"):
        check.assertEqual(records.filter(kind=kind).count(), 4)
    result = state()
    check.assertEqual(result["operational"]["cut"], result["cut"])
    check.assertEqual(result["study"]["cut"], result["cut"])
    check.assertEqual(result["study"]["status"], "sin_protocolo")
    check.assertFalse(result["study"]["consent_required_for_work"])
    leaf, = result["operational"]["leaves"]
    check.assertEqual(leaf["call"]["task_id"], leaves[0]["task_id"])
    check.assertEqual((leaf["state"], leaf["proposals"], leaf["advances"], leaf["progress"]),
                      ("sin_propuestas", 0, 0, None))
    coverage = result["coverage"]["founders"]
    check.assertEqual((coverage["runs"], coverage["reconciled_runs"], coverage["measured"]), (4, 4, 0))
    check.assertEqual((result["fund"]["reserved_tokens"], result["fund"]["active_sessions"]), (0, 0))
    reading = observe(result["cut"])
    steps = {s["question_id"]: s for s in reading["steps"]}
    check.assertEqual([steps[q]["action"] for q in ("P1", "P2", "P3")],
                      ["follow_children", "await_reservation", "enable"])
    check.assertGreater(steps["P2"]["offers"]["free"], 0)
    check.assertEqual(steps["P1"]["offers"]["published"], 0)
    check.assertEqual(reading["coverage"]["founders"], coverage)
    check.assertEqual(reading["measured_tokens"], 0)
    check.assertEqual(observe(1), initial)
    check.assertEqual(observe(first_read["cut"]), first_read)
    check.assertEqual(observe(opening["sequence"]), revealed)
    check.assertEqual(pilot_kit(root, "observar", dict(project_id=untouched.pk))["coverage"], initial["coverage"])

    # Abrir una segunda versión de la hermana en una transacción de prueba.
    # Ni el permiso ni la convocatoria anterior se transfieren a la nueva versión.
    with transaction.atomic():
        from servidor.investigacion.grafo import reopen
        from servidor.investigacion.history import record_version
        sibling = split["children"][1]
        old = sibling["event_id"]
        previous = operate("enable", permit(old))
        new = record_version(project_id=pid, event_id=uuid4().hex, question_id=sibling["question_id"],
                             version=2, text=f"¿Cómo se mide al sur de {token}?", author_id="editor",
                             origin="Revisión local", rule_id="revisión", rule_version=1, reason="Precisar la medida")
        with check.assertRaises(ValueError):
            planificacion.assignment(pid, new.pk, a["identity"])
        reopen(pid, user=admin, previous_event=old, event_id=new.pk, reason="Revisar la orientación")
        due = records.last().occurred_at + timedelta(days=3)
        review_due_rounds(now=due, local_limit=8)
        check.assertFalse(records.filter(kind="round.review", event_id__in=(old, new.pk)).exists())
        check.assertEqual(timeline(untouched.pk).count(), 1)
        with check.assertRaises(ValueError):
            send(turn(old, 0))
        with check.assertRaisesRegex(Rejected, "task_no_longer_open"):
            mercado.select_task(pid, session=delegated, task_id=previous["task_id"], event_id=old)
        check.assertEqual(planificacion.assignment(pid, new.pk, a["identity"]), dict(status="authorization_required"))
        transaction.set_rollback(True)
    check.assertEqual(counts(), before)

    check_pending(admin, pid, old, untouched, turn)
    check.assertEqual(counts(), before)
    check.assertEqual(timeline(untouched.pk).count(), 1)

    # Completar la otra ronda por el mismo canal de entrada. P2 conserva su oferta.
    from servidor.investigacion.grafo import depend
    check.assertEqual(operate("enable", permit(old))["status"], "open")
    south_a, south_b = turn(old, 0), turn(old, 1)
    south = assignment(south_a)
    check.assertEqual((south["text"], south["background"]), (specs[1]["text"], specs[1]["contribution"]))
    check.assertNotIn(specs[0]["text"], str(south))
    check.assertEqual(restart(root, "hojas", filters)["leaves"], leaves)
    # Fallo local después de confirmar la transacción. El aviso no reproduce el original.
    error = StringIO()
    with (patch.object(planificar, "_private_input", return_value=south_a),
          patch.object(turno_local.entrada, "save_tracking", side_effect=ConnectionAbortedError),
          redirect_stderr(error), check.assertRaises(SystemExit) as lost):
        planificar.main(["proponer", str(kit), "--enviar"])
    notice = str(lost.exception)
    for label in ("sin confirmar", "LA_HORDA_KIT=acuse", "not_received", "LA_HORDA_KIT=enviar"):
        check.assertIn(label, notice)
    check.assertNotIn(south_a["proposal"]["general_objective"], notice + error.getvalue())
    before = counts()
    restart(root, "supervise")
    south_first = restart(root, "acuse", south_a)
    check.assertEqual(restart(root, "enviar", south_a), south_first)
    check.assertEqual(counts(), before)
    south_second = restart(root, "enviar", south_b)
    advance("reveal", old, reason="Comparar mediciones al sur")
    check.assertEqual([p["proposal"] for p in read_debate(old)["proposals"]],
                      [south_a["proposal"], south_b["proposal"]])
    evaluation = dict(selected=south_first["sequence"], reason="Delimitar una lectura del sur",
                      scope="Sector sur", closure_criteria=["Contrastar dos lecturas en metros"], dissent=[])
    partial = advance("decide", old, **evaluation, assessment={"bounded": True},
                      assessment_reasons={"bounded": "Un solo jardín"})
    check.assertEqual(partial["decision"], "reconsider")
    check.assertEqual(read_debate(old)["decision"]["missing_conditions"], ["independent_check", "little_gain"])
    check.assertEqual(state()["estimates_required"], [])
    check.assertEqual(restart(root, "hojas", filters)["leaves"], leaves)
    complete = advance("decide", old, **evaluation, assessment=assessment, assessment_reasons=dict(
        bounded="Una orientación", independent_check="Otra persona mide", little_gain="Un único tramo"))
    check.assertEqual(complete["decision"], "atomic")
    next_state = state()
    check.assertEqual([item["event_id"] for item in next_state["estimates_required"]], [old])
    south_work = dict(cut=next_state["cut"], work={old: dict(estimate, estimated_minutes=9, estimated_tokens=150)})
    operate("publish_leaves", dict(south_work, work={}), 400)
    both = operate("publish_leaves", south_work)
    check.assertEqual(operate("publish_leaves", south_work), both)
    available = restart(root, "hojas", filters)["leaves"]
    check.assertEqual({row["event_id"] for row in available}, {eid, old})
    check.assertIn(leaves[0], available)
    check.assertEqual(restart(root, "hojas", dict(filters, minutes=8))["leaves"], leaves)

    pause(project, admin, "pause")
    paused = state()
    check.assertEqual(paused["estimates_required"], [])
    operate("publish_leaves", dict(cut=paused["cut"], work={}), 403)
    check.assertEqual(restart(root, "hojas", filters)["leaves"], [])
    pause(project, admin, "resume")
    check.assertEqual(restart(root, "hojas", filters)["leaves"], available)
    blocked = depend(pid, consumer=sibling["question_id"], prerequisite=child["question_id"],
                     actor_id="Equipo de ensayo", reason="Calibrar primero con el tramo norte")
    check.assertEqual(control(sibling["question_id"])["inputs"]["missing"], [child["question_id"]])
    operate("publish_leaves", south_work, 400)
    operate("publish_leaves", dict(south_work, cut=blocked.sequence), 400)
    before = counts()
    resume_stage({"P1": "follow_children", "P2": "await_reservation", "P3": "complete_requirements"})
    check.assertEqual(restart(root, "hojas", filters)["leaves"], leaves)
    check.assertEqual(read_debate(event)["decision"], final)
    check.assertEqual(read_debate(eid)["decision"], decided)
    check.assertEqual(restart(root, "acuse", south_b), south_second)
    for channel in (event, eid, old):
        history = records.filter(event_id=channel)
        opening_event = history.get(kind="round.start")
        check.assertEqual(history.get(kind="planning.enable").data["start"], opening_event.sequence)
        check.assertEqual(history.filter(kind="market.publish", data__planning_start=opening_event.sequence).count(), 1)
        check.assertEqual(history.filter(kind="planning.receipt").count(), 2)
    latest = observe()
    check.assertEqual([step["action"] for step in latest["steps"]],
                      ["follow_children", "await_reservation", "complete_requirements"])
    check.assertEqual(latest["coverage"]["founders"]["reconciled_runs"], 6)
    check.assertEqual(latest["measured_tokens"], 0)
    check.assertEqual(counts(), before)
    continuation = dict(event=old, proposals=[south_first["sequence"], south_second["sequence"]],
                        reconsider=partial["sequence"], atomic=complete["sequence"], leaves=available,
                        pause=paused["cut"], blocked=blocked.sequence, remaining=leaves, observation=latest)

    # Una ronda histórica abierta por otra vía no admite una autorización retroactiva.
    other_panel = "/gestion" + other_url
    check.assertEqual(restart(root, "web", second_fields), other_url)
    check.assertEqual(restart(root, "web", fields), url)
    check_reading_paths(visitor, project.classification.topic_id, question, url, other_url)
    other_state = operate("status", path=other_panel)
    check.assertEqual((other_state["project_id"], other_state["cut"]), (untouched.pk, 1))
    other_round, = other_state["rounds"]
    check.assertEqual((other_round["event_id"], other_round["status"], other_round["count"]),
                      (untouched.root_id, "authorization_required", 0))
    check.assertNotIn("task_id", other_round)
    check.assertEqual(restart(root, "hojas", dict(filters, project_id=untouched.pk)), dict(leaves=[]))
    for proposal in (a, b):
        assert_private(proposal, visitor.get(other_url).content.decode(), other_state["rounds"])
    check.assertEqual(timeline(untouched.pk).count(), 1)
    activation.update(topic=project.classification.topic_id, paths=[url, other_url],
                      roots=[event, untouched.root_id], other_cut=other_state["cut"],
                      other_status=other_round["status"], before_commit=81, after_commit=82)
    propose(untouched.pk, untouched.root_id, actor_id="autor-previo", proposal=turn(untouched.root_id, 2)["proposal"])
    previous = counts()
    check.assertEqual(operate("status", path=other_panel)["rounds"][0]["status"], "unbound_proposal")
    check.assertEqual(operate("enable", permit(untouched.root_id), 409, path=other_panel)["error"]["code"],
                      "unbound_proposal")
    check.assertEqual(timeline(untouched.pk).count(), 2)
    check.assertEqual(counts(), previous)

    def revise(booking, lease):
        """Reformular desde el panel mientras el kit espera la segunda línea del turno."""
        from django.test.html import parse_html
        from pruebas.paginacion_case import href, one, query
        from servidor.investigacion.grafo import snapshot
        from servidor.investigacion.history import history

        question_id = child["question_id"]
        cut = booking.sequence
        busy = observe(cut)
        original, = [row for row in busy["steps"] if row["event_id"] == eid]
        check.assertEqual(original["offers"], dict(published=1, occupied=1, free=0))
        check.assertEqual(booking.event_id, eid)
        previous = list(records.values())
        old_question = lease["question"]
        wording = f"¿Cuánta sombra hay en cada mitad del norte de {token}?"
        change = dict(text=wording, reason="Distinguir los dos extremos del tramo")
        detail = read_debate(eid)
        check.assertEqual(detail["cut"], cut)
        for invalid in (dict(text=" "), dict(reason=""), dict(version=3), dict(text=old_question["text"])):
            operate("revise_leaf", command(detail, change | invalid), 400)
        request = command(detail, change)
        check.assertEqual(operate("revise_leaf", dict(request, cut=cut - 1), 409)["error"]["code"], "cut_changed")
        with transaction.atomic():
            pause(project, admin, "pause")
            operate("revise_leaf", dict(request, cut=records.last().sequence), 403)
            check.assertEqual(history(pid, question_id).count(), 1)
            transaction.set_rollback(True)
        check.assertEqual(list(records.values()), previous)
        prior = records.filter(event_id=eid, kind="planning.enable")
        original_permit = prior.values().get()
        revision = advance("revise_leaf", eid, **change)
        new = revision["event_id"]
        check.assertEqual((revision["kind"], revision["question_id"], revision["version"]),
                          ("tree.revision", question_id, 2))
        check.assertNotEqual(new, eid)
        check.assertEqual(list(history(pid, question_id).values_list("pk", flat=True)), [eid, new])
        check.assertEqual(control(question_id)["status"], "authorization_required")
        check.assertEqual(restart(root, "hojas", filters)["leaves"], [])
        unreported = state()["coverage"]["unreported"]
        check.assertEqual((unreported["superseded"], unreported["active"]), (1, 0))
        check.assertEqual(mercado.occupancy(pid, until=revision["sequence"])[1], [])
        check.assertEqual(mercado.open_task_ids(pid, eid, now=None), [])
        holder = mercado.Session(booking.actor_id, booking.data["session_id"], frozenset({filters["skill"]}),
                                 filters["minutes"], filters["tokens"], questions=frozenset({question_id}))
        with check.assertRaisesRegex(Rejected, "task_no_longer_open"):
            mercado.renew_reservation(pid, session=holder, reservation_id=booking.data["reservation_id"],
                                      presence="working", progress="Comprobar la unidad")
        check.assertEqual(snapshot(pid, until=revision["sequence"] - 1).nodes[question_id]["event_id"], eid)
        check.assertEqual(read_debate(new)["proposals"], [])
        # La versión nueva exige su propia autorización, única aunque se confirme desde dos pestañas.
        check.assertEqual(planificacion.assignment(pid, new, a["identity"]), dict(status="authorization_required"))
        revised_offer = double_start(new, question_id, version=revision["version"])
        check.assertEqual(prior.values().get(), original_permit)
        inputs = [turn(new, index) for index in (0, 1)]
        revised_brief = assignment(inputs[0])
        check.assertEqual((revised_brief["channel_id"], revised_brief["task_id"], revised_brief["target_version"]),
                          (new, revised_offer["task_id"], revised_offer["target_version"]))
        check.assertEqual(revised_brief["text"], wording)
        proposals = [restart(root, "enviar", data)["sequence"] for data in inputs]
        check.assertEqual(read_debate(new)["proposals"], [])
        advance("reveal", new, reason="Comparar las dos mediciones propuestas")
        parts = [dict(spec, text=f"¿Qué sombra hay en la mitad {side} de {token}?",
                      contribution=f"Medir la mitad {side}", general_objective=f"Acotar la sombra al {side}")
                 for spec, side in zip(specs, ("este", "oeste"), strict=True)]
        divide = dict(selected=proposals[0], scope="Extremo norte", reason="Medir por separado",
                      dissent=[], closure_criteria=["Sumar ambas mitades"], children=parts)
        operate("decide", command(read_debate(new), dict(divide, selected=leaf_a["sequence"])), 400)
        divided = advance("decide", new, **divide)
        check.assertEqual(divided["decision"], "split")
        children = [row["question_id"] for row in divided["children"]]
        check.assertEqual(len(children), 2)
        check.assertEqual(snapshot(pid).children[question_id], children)
        check.assertEqual(control(question_id)["phase"], "split")
        check.assertEqual([control(q)["status"] for q in children], ["authorization_required"] * 2)
        remaining = restart(root, "hojas", filters)["leaves"]
        check.assertEqual(remaining, [])
        check.assertEqual(restart(root, "acuse", child_a), leaf_a)
        check.assertEqual(observe(cut), busy)
        check.assertEqual(list(records.filter(sequence__lte=cut).values()), previous)
        check.assertEqual(mercado.occupancy(pid, until=cut)[1],
                          [(booking.data["reservation_id"], lease["expires_at"])])
        check.assertEqual(mercado.occupancy(pid, until=records.last().sequence)[1], [])
        check.assertEqual(observe()["measured_tokens"], busy["measured_tokens"])
        for field in ("tree_url", "channel_url"):
            check.assertEqual(visitor.get(old_question[field]).status_code, 404)
        check.assertIn(wording, visitor.get(read_debate(new)["decision"]["url"]).content.decode())
        historical = visitor.get(decided["url"])
        check.assertEqual(historical.status_code, 200)
        check.assertIn(old_question["text"], historical.content.decode())
        check.assertNotIn(wording, historical.content.decode())
        tracking = visitor.get(lease["tracking_url"])
        check.assertEqual(tracking.status_code, 200)
        html = tracking.content.decode()
        check.assertIn(old_question["text"], html)
        check.assertNotIn(wording, html)
        head = one(parse_html(html), "div", **{"class": "tracking-head"})
        channel = href(one(head, "a"))
        check.assertTrue(channel.startswith(url) and channel.endswith("#canal"))
        params = query(channel)
        check.assertEqual(params["pregunta"], [question_id])
        archive = int(params["corte"][0])
        check.assertLess(archive, revision["sequence"])
        check.assertEqual(snapshot(pid, until=archive).nodes[question_id]["event_id"], eid)
        check.assertEqual(visitor.get(channel).status_code, 200)
        return dict(occupied=cut, revision=revision["sequence"], event=new, text=wording, proposals=proposals,
                    split=divided["sequence"], children=children, channel_cut=archive,
                    historical_decision=decided["sequence"], current_offers=len(remaining), unreported=unreported)

    from pruebas.relevo_hoja_case import exercise as handoff
    recovery = handoff(root, leaves[0], admin, observe, state, restart, revise)
    # Regreso a una propuesta ya liquidada tras los reinicios del piloto.
    before = counts()
    balance = fundadores.summary(user=admin)
    pointer = kit / "kit/programa/vigente"
    old = pointer.read_bytes()
    resources, same = ensayo.publish(editor, release("0.5.0"))
    check.assertEqual(same, trust)
    (resources / "resources.json").replace(distribution / "servicio/resources.json")
    query = {k: a[k] for k in ("project_id", "event_id", "agent", "identity")}
    link = bookings[0].data["tracking_url"]
    query["tracking_url"] = link
    progress = restart(root, "avance", query)
    check.assertNotEqual(pointer.read_bytes(), old)
    check.assertEqual(origin.verify_origin()["kit_version"], "0.5.0")
    check.assertEqual(progress, dict(access="read_only", tracking_url=link, progress_id=None,
                                     proposal_sequence=first["sequence"]))
    check.assertEqual(restart(root, "acuse", a), first)
    check.assertEqual(assignment(a), dict(status="already_submitted"))
    check.assertEqual(visitor.get(progress["tracking_url"]).status_code, 200)
    pilot_kit(root, "avance", dict(query, tracking_url=bookings[1].data["tracking_url"]), reject=True)
    pilot_kit(root, "avance", dict(query, identity=b["identity"]), reject=True)
    with transaction.atomic():
        append(project, event, kind="moderation.measure", actor_id="equipo",
               reason="Retirar el permiso de ensayo", data=dict(subject=a["identity"]))
        for action, payload in (("acuse", a), ("avance", query)):
            with check.assertRaises(PermissionDenied):
                planificar.execute(kit, action, payload, review=check.fail)
        transaction.set_rollback(True)
    check.assertEqual(restart(root, "avance", query), progress)
    check.assertEqual(counts(), before)
    check.assertEqual(fundadores.summary(user=admin), balance)
    returned = dict(kit="0.5.0", sequence=progress["proposal_sequence"], access=progress["access"],
                    runs=FounderEvent.objects.filter(kind="start").count(), reserved=balance["reserved_tokens"],
                    confirmed=balance["confirmed_tokens"])
    print(json.dumps(dict(project=pid, event=event, question=question, child_event=eid, activation=activation,
                          returned=returned,
                          checkpoints=checkpoints, proposals=[a["proposal"], b["proposal"]],
                          cut=result["cut"], initial=[first["sequence"], second["sequence"]], deposits=deposits,
                          reveal=opening["sequence"], split=split["sequence"], atomic=atomic["sequence"],
                          reconsider=[pending["sequence"], reconsider["sequence"]], decision=final,
                          next_round=[leaf_a["sequence"], leaf_b["sequence"]], questions=len(result["rounds"]),
                          task=leaves[0]["question_id"], coverage=coverage, observation=reading,
                          continuation=continuation, recovery=recovery, resumed=resumed, budgets=budgets)))


def revisit(fields):
    """Otro proceso con otra clave web y una sesión administrativa nueva."""
    browser, _ = web_session()
    from servidor.administracion.models import Project

    before = Project.objects.count()
    check.assertEqual(submit(browser, "/nueva/", dict(fields, question="Cambio")).status_code, 409)
    altered = dict(fields, activation_id=fields["activation_id"] + "x")
    check.assertEqual(submit(browser, "/nueva/", altered).status_code, 400)
    response = submit(browser, "/nueva/", fields)
    check.assertEqual(response.status_code, 302)
    check.assertEqual(Project.objects.count(), before)
    return response.url


if __name__ == "__main__":
    if sys.argv[1] == "--web":
        print(json.dumps(revisit(json.load(sys.stdin))))
    elif sys.argv[1] in ("--antes-alta", "--tras-alta"):
        interrupt_activation(json.load(sys.stdin), confirmed=sys.argv[1] == "--tras-alta")
    elif sys.argv[1] == "--corte":
        interrupt_deposit()
    else:
        exercise(Path(sys.argv[1]))
