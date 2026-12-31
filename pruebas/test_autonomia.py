"""El único inicio del recorrido automático se hace desde P1."""
from importlib.util import find_spec
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(find_spec("django"), "Falta Django")
class AutonomyTests(unittest.TestCase):
    def test_inference_caps(self):
        from servidor.agentes import catalogo
        caps = {"deepseek-v4-flash": 100_000_000, "qwen4-max": 100_000_000}
        self.assertEqual(catalogo.MODEL_TOKEN_LIMITS, caps)
        for model, other in (tuple(caps), tuple(reversed(caps))):
            runs = dict(old=dict(model=model, project_id="a", reserved_tokens=100_000_000),
                        pending=dict(model=model, project_id="a", reserved_tokens=90),
                        separate=dict(model=other, project_id="a", reserved_tokens=50),
                        foreign=dict(model=model, project_id="b", reserved_tokens=500))
            measured = dict(old=dict(tokens=99_999_909))
            self.assertEqual(catalogo.remaining_tokens(model, "a", runs, measured), 1)
            self.assertEqual(catalogo.remaining_tokens(other, "a", runs, measured), 99_999_950)
            self.assertEqual(catalogo.remaining_tokens(model, "b", runs, measured), 99_999_500)
            self.assertEqual(catalogo.remaining_tokens(model, "a", runs, {}), 0)
            measured["pending"] = dict(tokens=25)
            self.assertEqual(catalogo.remaining_tokens(model, "a", runs, measured), 66)

    def test_sesion_sin_maximos_por_modelo(self):
        from servidor.agentes.catalogo import remaining_tokens
        for model in ('deepseek-v4-flash', 'qwen4-max', 'gemma4', 'qwen4-35b-a3b'):
            with self.subTest(model=model):
                runs = {'r': dict(project_id='a', model=model, reserved_tokens=100_000_000)}
                binding = dict(project_id='a', session_budget=True, model_caps={model: 1})
                self.assertIsNone(remaining_tokens(model, 'a', runs, {}, binding=binding))
                self.assertIsNone(remaining_tokens(model, 'a', runs, {'r': dict(tokens=100_000_000)}, binding=binding))
                binding['session_budget'] = False
                self.assertEqual(remaining_tokens(model, 'a', runs, {}, binding=binding), 0)

    def test_from_project(self):
        self._run("project")

    def test_fresh_terminal(self):
        self._run("fresh")

    def test_terminal(self):
        self._run("terminal")

    def _run(self, mode):
        with tempfile.TemporaryDirectory(prefix="auto-") as root:
            result = subprocess.run(
                [sys.executable, "-B", "-W", "error", "-m", "pruebas.test_autonomia", root, mode],
                cwd=Path(__file__).resolve().parents[1], text=True, capture_output=True, timeout=100,
                env=dict(PATH=os.defpath, TMPDIR=root, LA_HORDA_SOLO_FICTICIOS="1",
                         LA_HORDA_BASE_RESERVADA=f"sqlite:{root}/history.db"))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("OK autonomía", result.stdout)


def exercise(root):
    from pruebas.portal_case import setup, administrator, check, submit, client
    setup(root)
    from django.urls import reverse
    from django.core.exceptions import PermissionDenied
    from django.contrib.auth import get_user_model
    from pruebas.panel_case import pause
    from pruebas.relevo_hoja_case import _prepare_founder, _same_trial, exercise_founder
    from kit import planificar
    from servidor.administracion.proyectos import activate
    from servidor.agentes.autonomia import connected
    from servidor.agentes.models import FounderAttempt, FounderEvent
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot

    browser, admin = administrator()
    project = activate(user=admin, question="¿Qué catálogo registra las salas de la sede norte?")
    another = activate(user=admin, question="¿Qué salas están libres el lunes?")
    pid = project.pk
    profiles = root / "perfiles"
    route = reverse("project", args=[pid]) + "?pregunta=P1"
    rows = timeline(pid)
    check.assertIn("./piloto fundadores --proyecto " + pid, browser.get(route).content.decode())
    check.assertNotIn("./piloto fundadores", client().get(route).content.decode())
    foreign = get_user_model().objects.create_superuser(username="otro")
    with check.assertRaises(PermissionDenied), connected(profiles, pid, user=foreign, daily_tokens=900):
        check.fail()
    with check.assertRaises(ValueError), connected(profiles, pid, user=admin):
        check.fail()
    check.assertFalse(FounderEvent.objects.exists())
    with connected(profiles, pid, user=admin, daily_tokens=900) as worker:
        with check.assertRaisesRegex(ValueError, "ejecutor activo"), connected(profiles, pid, user=admin):
            check.fail()
        holders = {link.agent_id for link in worker.links.values()}
        check.assertEqual(worker.step(), "waiting_start")
        from unittest.mock import patch
        from servidor.agentes import catalogo, fundadores
        # La previsión y el margen deben caber antes de autorizar P1.
        with patch.object(catalogo, "MODEL_TOKEN_LIMITS", {"deepseek-v4-flash": 99}):
            check.assertEqual(fundadores.readiness(estimated_tokens=90, margin=10, project_id=pid), "token_limit")
            atlas = worker.links["Atlas"].agent_id
            check.assertEqual(fundadores.planning_block(atlas, estimated_tokens=90, margin=10, project_id=pid),
                              "token_limit")
            check.assertIsNone(fundadores.planning_block(atlas, estimated_tokens=89, margin=10, project_id=pid))
        other_page = browser.get(reverse("project", args=[another.pk]) + "?pregunta=P1")
        check.assertNotIn('id="inicio-investigacion"', other_page.content.decode())
        blocked = submit(browser, reverse("start_research", args=[another.pk]), dict(
            event_id=another.root_id, target_version="V1", estimated_minutes=6, estimated_tokens=90, margin=10))
        check.assertEqual(blocked.status_code, 409)
        check.assertFalse(timeline(another.pk).filter(kind="execution.start").exists())
        check.assertEqual(rows.count(), 1)
        check.assertIn('id="inicio-investigacion"', browser.get(route).content.decode())
        second = client()
        second.force_login(foreign)
        check.assertNotIn('id="inicio-investigacion"', second.get(route).content.decode())
        check.assertNotIn('id="inicio-investigacion"', second.get(f"/gestion/p/{pid}/fundadores/").content.decode())
        check.assertEqual(submit(second, reverse("start_research", args=[pid]), dict(
            event_id=project.root_id, target_version="V1", estimated_minutes=6,
            estimated_tokens=90, margin=10, allow_children=1)).status_code, 403)
        check.assertFalse(rows.filter(kind="execution.start").exists())
        response = submit(browser, reverse("start_research", args=[pid]), dict(
            event_id=project.root_id, target_version="V1", estimated_minutes=6,
            estimated_tokens=90, margin=10, allow_children=1))
        check.assertEqual(response.status_code, 302)
        pause(project, admin, "pause")
        check.assertEqual(worker.step(), "paused")
        check.assertFalse(FounderAttempt.objects.exists())
        pause(project, admin, "resume")
        check.assertEqual(worker.step(), "completed")
        check.assertEqual(rows.filter(kind="round.initial").count(), 1)
        check.assertFalse(rows.filter(kind="round.reveal").exists())
    with check.assertRaisesRegex(RuntimeError, "cerrado"):
        worker.step()
    with check.assertRaisesRegex(ValueError, "límite diario vigente"), connected(
            profiles, pid, user=admin, daily_tokens=901):
        check.fail()
    with connected(profiles, pid, user=admin) as worker:
        check.assertEqual(holders, {link.agent_id for link in worker.links.values()})
        steps = []
        for _ in range(20):
            state = worker.step()
            steps.append(state)
            if state == "idle":
                break
        print(steps, flush=True)
        check.assertEqual(steps.count("completed"), 5)
        check.assertEqual(steps.count("reveal"), 3)
        check.assertEqual(steps.count("discuss"), 3)
        check.assertEqual(steps.count("split"), 1)
        check.assertEqual(steps.count("atomic"), 2)
        check.assertEqual(steps.count("published"), 1)
        check.assertEqual(steps[-1], "idle")
        before = rows.count(), FounderEvent.objects.count()
        check.assertEqual(worker.step(), "idle")
        check.assertEqual(before, (rows.count(), FounderEvent.objects.count()))
        graph = snapshot(pid)
        check.assertEqual(len(graph.nodes), 3)
        for node in graph.nodes.values():
            events = rows.filter(event_id=node["event_id"], kind="round.initial")
            check.assertCountEqual(events.values_list("actor_id", flat=True), holders)
        check.assertEqual(timeline(another.pk).count(), 1)
        check.assertEqual(FounderEvent.objects.filter(kind="connect").count(), 1)
        check.assertEqual(FounderAttempt.objects.filter(reconciled_at__isnull=False).count(), 6)
        check.assertIn('data-complete="1"', browser.get(response.url).content.decode())
        check.assertNotIn('id="inicio-sondeo"', client().get(response.url).content.decode())
        atlas = worker.links["Atlas"].agent_id
    filters = dict(project_id=pid, skill="verificación", minutes=60, tokens=200)
    leaves = planificar.execute(profiles / "atlas", "hojas", filters, review=check.fail)["leaves"]
    check.assertEqual(len(leaves), 2)
    with _same_trial():
        request = _prepare_founder(profiles / "atlas", leaves[0], atlas)
        handoff = exercise_founder(root, leaves[0], atlas, request_id=request)
    check.assertEqual((handoff["usage_reports"], handoff["measured"]), (1, 73))
    # En otro proyecto se conserva la decisión del titular sobre las hijas.
    with connected(profiles, another.pk, user=admin) as worker:
        start = submit(browser, reverse("start_research", args=[another.pk]), dict(
            event_id=another.root_id, target_version="V1", estimated_minutes=5, estimated_tokens=50, margin=5))
        check.assertEqual(start.status_code, 302)
        check.assertEqual([worker.step(), worker.step()], ["completed", "completed"])
    with check.assertRaisesRegex(RuntimeError, "cerrado"):
        worker.step()
    other_rows = timeline(another.pk)
    check.assertFalse(other_rows.filter(kind="round.reveal").exists())
    with connected(profiles, another.pk, user=admin) as worker:
        check.assertEqual([worker.step(), worker.step()], ["reveal", "discuss"])
        # Una ampliación externa con destinatario idéntico no autoriza a cerrar el debate.
        from servidor.investigacion import motor
        reading = motor.read_round(another.pk, another.root_id, user=admin)
        reading["debate"]["comments"][0]["reason"] = "Aporte manual con otra conclusión"
        with patch.object(motor, "read_round", return_value=reading):
            check.assertEqual(worker.step(), "manual")
            check.assertFalse(other_rows.filter(kind="tree.decision").exists())
        check.assertEqual(worker.step(), "split")
        check.assertEqual(worker.step(), "waiting_children")
        check.assertEqual(other_rows.filter(kind="execution.start").count(), 1)
        check.assertFalse(other_rows.filter(kind="market.publish", data__leaf_cut__isnull=False).exists())
        admin.is_superuser = False
        admin.save(update_fields=["is_superuser"])
        with check.assertRaises(PermissionDenied):
            worker.step()
    print("OK autonomía")



def terminal(root):
    """Una señal durante el turno debe esperar al acuse, sin iniciar otro."""
    from contextlib import redirect_stdout
    from io import StringIO
    import secrets
    import signal
    from time import time
    from types import SimpleNamespace
    from unittest.mock import patch
    from pruebas.portal_case import administrator, check, setup, submit
    setup(root)
    from django.urls import reverse
    from servidor.administracion.proyectos import activate
    from servidor.agentes import autonomia, fundadores, piloto_fundadores
    from servidor.agentes.models import FounderAttempt, FounderEvent
    from servidor.investigacion.acciones import timeline

    browser, admin = administrator()
    project = activate(user=admin, question="¿Qué trenes admiten bicicletas?",
                       overrides={"deliberation": {"participation_threshold": 3}})
    pid = project.pk
    directory = root / "perfiles"
    # Un periodo anterior limitaba cada perfil. La renovación no puede ampliarlo.
    yesterday = int(time()) - 90000
    connect = fundadores.connect

    def previous(**args):
        ids = args["identities"]
        return connect(**dict(args, period_start=yesterday, period_end=yesterday+86400, now=yesterday,
                              individual={ids["Atlas"]: 180, ids["Nara"]: 800, ids["Iris"]: 0}))

    directory.mkdir(mode=0o700)
    with patch.object(fundadores, "connect", previous):
        autonomia._connect(directory, admin, 900)
    with check.assertRaises(ValueError), autonomia.connected(directory, pid, user=admin):
        check.fail("Un periodo vencido no se renueva sin límites explícitos")
    check.assertEqual(FounderEvent.objects.filter(kind="connect").count(), 1)
    with autonomia.connected(directory, pid, user=admin, daily_tokens=500):
        limits = {p["name"]: p["limit"] for p in fundadores.profiles(user=admin)}
        check.assertEqual((limits["Atlas"], limits["Nara"], limits["Iris"]), (180, 500, 0))
        reply = submit(browser, reverse("start_research", args=[pid]), dict(
            event_id=project.root_id, target_version="V1", estimated_minutes=6,
            estimated_tokens=90, margin=10, allow_children=1))
        check.assertEqual(reply.status_code, 302)
    secret = secrets.token_urlsafe(22)
    admin.set_password(secret)
    admin.save(update_fields=["password"])
    args = SimpleNamespace(proyecto=pid, directorio=directory, tokens_diarios=None)
    complete = autonomia.LocalDraft.complete
    original = signal.getsignal(signal.SIGINT)

    def interrupt(provider, request):
        signal.raise_signal(signal.SIGINT)
        return complete(provider, request)

    output = StringIO()
    with (patch("builtins.input", side_effect=[admin.username, "INICIAR"]),
          patch("getpass.getpass", return_value=secret),
          patch.object(autonomia.LocalDraft, "complete", interrupt), redirect_stdout(output)):
        check.assertEqual(piloto_fundadores._run(args), 0)
    check.assertIs(signal.getsignal(signal.SIGINT), original)
    check.assertNotIn(secret, output.getvalue())
    check.assertIn(pid, output.getvalue())
    check.assertIn("desconectados", output.getvalue())
    check.assertEqual(FounderEvent.objects.filter(kind="connect").count(), 2)
    check.assertIsNotNone(FounderAttempt.objects.get().receipt)
    check.assertEqual(fundadores.summary(user=admin)["reserved_tokens"], 0)
    check.assertFalse(any(p["online"] for p in fundadores.profiles(user=admin)))
    with autonomia.connected(directory, pid, user=admin) as worker:
        check.assertEqual(worker.step(), "completed")
        check.assertEqual(worker.step(), "waiting_participants")
        check.assertFalse(timeline(pid).filter(kind="round.reveal").exists())
    print("OK autonomía")


def fresh(root):
    from types import SimpleNamespace
    from unittest.mock import patch
    from pruebas.portal_case import administrator, check, setup
    setup(root)
    from servidor.administracion.proyectos import activate
    from servidor.agentes import catalogo, fundadores, piloto_fundadores
    _, admin = administrator()
    project = activate(user=admin, question="¿Qué trenes admiten bicicletas?")
    limits = {name: i for i, name in enumerate(catalogo.profiles())}
    def answer(prompt):
        if "INICIAR" in prompt:
            return "INICIAR"
        return str(next(value for name, value in limits.items() if name in prompt))
    args = SimpleNamespace(proyecto=project.pk, directorio=root / "perfiles", tokens_diarios=None)
    from contextlib import nullcontext
    with (patch.object(piloto_fundadores, "_signin", return_value=admin),
          patch.object(piloto_fundadores, "_stopping", return_value=nullcontext(lambda: True)),
          patch("builtins.input", side_effect=answer)):
        check.assertEqual(piloto_fundadores._run(args), 0)
    check.assertEqual({p["name"]: p["limit"] for p in fundadores.profiles(user=admin)}, limits)
    check.assertIsNone(fundadores.summary(user=admin)["daily_founder_tokens"])
    print("OK autonomía")


if __name__ == "__main__":
    {"terminal": terminal, "project": exercise, "fresh": fresh}[sys.argv[2]](Path(sys.argv[1]))
