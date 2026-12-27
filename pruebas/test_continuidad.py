"""Continuación de una jornada descartable con tres clientes simulados."""

import fcntl
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from herramientas import comprobar_local, continuidad


ROOT = Path(__file__).resolve().parents[1]
CLIENTS = {"claude": "claude", "deepseek": "pi", "gemini": "agy"}
COUNTS = {"claude": 19, "deepseek": 19, "gemini": 3}

# Cada proveedor responde correctamente una vez. En su segunda llamada
# rechaza el encargo para que una prueba nunca agote la cola disponible.
FAKE = r"""
import json
from pathlib import Path
import sys

client = Path(__file__).name
calls = Path(__file__).parent / "calls"
index = len(list(calls.glob(client + "-*.json"))) + 1
args = sys.argv[1:]
prompt = args[args.index("--print") + 1] if client == "agy" else sys.stdin.read()
data = {"args": args, "prompt": prompt, "cwd": str(Path.cwd())}
(calls / f"{client}-{index}.json").write_text(json.dumps(data))
if index > 1:
    print("429 quota detalle-ficticio-privado", file=sys.stderr)
    raise SystemExit(1)
body = (
    f"ENTREGA-FICTICIA-{client}\n\n"
    "Escenario T006. La segunda puesta en marcha debe conservar la primera "
    "instancia. Contrastar las dos direcciones de prueba y las marcas "
    "registradas. El arranque real queda pendiente de verificación."
)
if client == "claude":
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": body}))
elif client == "agy":
    print(json.dumps({"status": "SUCCESS", "response": body, "usage": {"total_tokens": 17}}))
else:
    print(body)
"""


class ContinuidadTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = self.home / "La Horda"
        self.root.mkdir()
        for name in ("equipo", "PLAN.txt"):
            shutil.copy2(ROOT / name, self.root)
        for folder in ("herramientas", "docs/equipo", "docs/tareas"):
            shutil.copytree(ROOT / folder, self.root / folder, ignore=shutil.ignore_patterns("__pycache__"))

        self.base = self.root / "relevos-locales/jornada"
        self.meta = self.base / "registro.json"
        self.cont = self.base / "continuacion"
        self.bin = self.home / "bin"
        self.calls = self.bin / "calls"
        self.calls.mkdir(parents=True)
        self.ext = self.home / ".pi/agent/npm/node_modules/gentle-pi/extensions/nan-provider.ts"
        self.ext.parent.mkdir(parents=True)
        self.ext.touch()
        for client in CLIENTS.values():
            path = self.bin / client
            path.write_text(f"#!{sys.executable} -B\n{FAKE}", encoding="utf-8")
            path.chmod(0o700)

    def seed(self):
        digest = sha256((self.root / "PLAN.txt").read_bytes())
        for role in ("claude", "deepseek", "codex"):
            digest.update((self.root / f"docs/equipo/{role}.md").read_bytes())
        start = time.time() - 600
        meta = dict(start=start, end=start + 36000, model="nan/deepseek-v4-pro",
                    revision=digest.hexdigest())
        for role, count in COUNTS.items():
            folder = self.base / role
            folder.mkdir(parents=True)
            for number in range(1, count + 1):
                (folder / f"{number:02}.md").write_text(f"Primera cola {role} {number}\n")
            (folder / "estado.json").write_text(json.dumps({"estado": "Cola terminada"}))
        self.meta.write_text(json.dumps(meta))

    def cli(self, *args):
        # La única ruta ejecutable contiene los dobles creados en setUp.
        return subprocess.run(
            [sys.executable, "-B", "equipo", "continuar", *args],
            cwd=self.root, capture_output=True, text=True, timeout=10,
            stdin=subprocess.DEVNULL,
            env={"PATH": str(self.bin), "HOME": str(self.home), "TMPDIR": str(self.home)},
        )

    def original(self):
        files = [self.meta, *self.root.glob("docs/tareas/*.md")]
        for role in CLIENTS:
            files.extend((self.base / role).glob("*"))
        return {path: path.read_bytes() for path in files if path.is_file()}

    def interrupted(self, role):
        folder = self.cont / role
        folder.mkdir(parents=True)
        with patch.object(continuidad, "BASE", self.cont):
            name, context, keys = next(continuidad.jobs())
            self.assertEqual(name, "T006-ejemplo")
            body = continuidad.prompt(role, name, context, keys)
        attempt = folder / "T006-ejemplo.123.intento"
        attempt.write_text(sha256(body.encode()).hexdigest())
        return attempt

    def test_preview_without_a_shift_has_no_side_effects(self):
        result = self.cli("--ver")
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in (*CLIENTS, "T006"):
            self.assertIn(name.lower(), result.stdout.lower())
        self.assertFalse(self.base.exists())
        self.assertFalse(list(self.calls.iterdir()))

    def test_absent_expired_stopped_or_changed_shift_starts_no_client(self):
        self.assertNotEqual(self.cli().returncode, 0)
        self.assertFalse(self.meta.exists())
        self.seed()
        initial = self.meta.read_bytes()
        stop = self.base / "detener"
        stop.touch()
        self.assertNotEqual(self.cli().returncode, 0)
        self.assertEqual(self.meta.read_bytes(), initial)
        stop.unlink()
        now = time.time()
        for changes in ({"start": now - 36001, "end": now - 1}, {"revision": "0" * 64}):
            with self.subTest(changes=changes):
                meta = dict(json.loads(initial), **changes)
                self.meta.write_text(json.dumps(meta))
                self.assertNotEqual(self.cli().returncode, 0)
                self.assertEqual(json.loads(self.meta.read_text()), meta)
        self.assertFalse(list(self.calls.iterdir()))

    def test_first_queue_must_be_complete_for_selected_role(self):
        self.seed()
        for role, count in COUNTS.items():
            with self.subTest(role=role):
                (self.base / role / f"{count:02}.md").unlink()
                self.cli("--agente", role)
                self.assertFalse(list(self.calls.iterdir()))

    def test_shared_role_lock_blocks_duplicate_sessions(self):
        self.seed()
        for role in CLIENTS:
            with self.subTest(role=role), (self.base / f".{role}.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.cli("--agente", role)
                self.assertFalse(list(self.calls.iterdir()))

    def check_client(self, role):
        client = CLIENTS[role]
        calls = sorted(self.calls.glob(f"{client}-*.json"))
        self.assertEqual(len(calls), 2, role)
        for path in calls:
            request = json.loads(path.read_text())
            args = request["args"]
            self.assertIn("--print", args)
            self.assertTrue(request["prompt"].strip())
            if client == "claude":
                self.assertIn("--strict-mcp-config", args)
                self.assertEqual(args[args.index("--tools") + 1], "")
            elif client == "pi":
                self.assertEqual(args[args.index("--model") + 1], "nan/deepseek-v4-pro")
                for arg in ("--no-tools", "--no-mcp", str(self.ext)):
                    self.assertIn(arg, args)
            else:
                self.assertNotEqual(Path(request["cwd"]), self.root)
                self.assertIn("--sandbox", args)
                settings = json.loads(args[args.index("--settings") + 1])
                self.assertIn("command(*)", settings["permissions"]["deny"])
        folder = self.cont / role
        reports = list(folder.glob("*.md"))
        self.assertEqual(len(reports), 1, role)
        self.assertIn(f"ENTREGA-FICTICIA-{client}", reports[0].read_text())
        state = json.loads((folder / "estado.json").read_text())
        self.assertRegex(state["estado"].lower(), r"cuota|interrump|detenid|error|pausa")
        self.assertNotIn("detalle-ficticio-privado", str(state))

    def test_all_roles_stop_independently_after_quota_and_preserve_originals(self):
        self.seed()
        original = self.original()
        result = self.cli()
        self.assertNotIn("detalle-ficticio-privado", result.stdout + result.stderr)
        for role in CLIENTS:
            self.check_client(role)
        self.assertEqual(self.original(), original)

    def test_single_agent_never_runs_another_role(self):
        self.seed()
        original = self.original()
        for role, client in CLIENTS.items():
            with self.subTest(role=role):
                before = set(self.calls.iterdir())
                self.cli("--agente", role)
                new = set(self.calls.iterdir()) - before
                self.assertEqual({p.name for p in new}, {f"{client}-1.json", f"{client}-2.json"})
                self.check_client(role)
        self.assertEqual(self.original(), original)

    def test_quota_as_standard_output_stops_without_recording_a_delivery(self):
        self.seed()
        fake = self.bin / "pi"
        fake.write_text(f"#!{sys.executable} -B\n" + FAKE.replace("print(body)", 'print("HTTP 429 Too Many Requests")'))
        self.assertNotEqual(self.cli("--agente", "deepseek").returncode, 0)
        self.assertEqual(len(list(self.calls.iterdir())), 1)
        self.assertFalse(list((self.cont / "deepseek").glob("*.md")))

    def test_zero_exit_rejections_from_pi(self):
        self.seed()
        fake = self.bin / "pi"
        initial = fake.read_text()
        for error in ("401 Unauthorized", "Insufficient Balance"):
            with self.subTest(error=error):
                fake.write_text(initial.replace("    print(body)", "    print(" + repr(error) + ")"))
                result = self.cli("--agente", "deepseek")
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(len(list(self.calls.iterdir())), 1)
                folder = self.cont / "deepseek"
                self.assertFalse(list(folder.glob("*.md")))
                (self.calls / "pi-1.json").unlink()
                shutil.rmtree(folder)

    def test_interrupted_attempt_requires_a_named_retry(self):
        self.seed()
        self.interrupted("claude")
        self.assertNotEqual(self.cli("--agente", "claude").returncode, 0)
        self.assertNotEqual(self.cli("--reintentar", "T006-ejemplo").returncode, 0)
        self.assertNotEqual(self.cli("--agente", "claude", "--reintentar", "T019-ejemplo").returncode, 0)
        self.assertFalse(list(self.calls.iterdir()))
        self.cli("--agente", "claude", "--reintentar", "T006-ejemplo")
        self.check_client("claude")

    def test_skip_continues_without_duplicate_or_invented_response(self):
        self.seed()
        attempt = self.interrupted("deepseek")
        original = attempt.read_bytes()
        result = self.cli("--agente", "deepseek", "--omitir", "T006-ejemplo")
        self.assertIn("Omitido sin repetir", result.stdout)
        self.assertEqual(attempt.read_bytes(), original)
        steps = attempt.parent
        self.assertEqual((steps / "T006-ejemplo.omitido").read_bytes(), original)
        self.assertFalse((steps / "T006-ejemplo.md").exists())
        self.assertTrue((steps / "T019-ejemplo.md").exists())
        self.assertEqual({p.name for p in self.calls.iterdir()}, {"pi-1.json", "pi-2.json"})
        first = json.loads((self.calls / "pi-1.json").read_text())
        self.assertIn("T019-ejemplo", first["prompt"])
        # La cuota simulada de la segunda llamada debe detener solo esta cola.
        self.assertNotEqual(result.returncode, 0)
        self.assertNotEqual(self.cli("--agente", "deepseek").returncode, 0)
        self.assertEqual(len(list(self.calls.iterdir())), 2)

    def test_resolve_is_explicit_and_bound_to_the_original_message(self):
        self.seed()
        for args in (("--omitir", "T006-ejemplo"), ("--agente", "deepseek", "--omitir", ""),
                     ("--agente", "deepseek", "--omitir", "T006-ejemplo", "--reintentar", "T006-ejemplo"),
                     ("--agente", "deepseek", "--omitir", "T006-ejemplo")):
            with self.subTest(args=args):
                self.assertNotEqual(self.cli(*args).returncode, 0)
        folder = self.cont / "deepseek"
        (folder / "T006-ejemplo.123.intento").write_text("0" * 64)
        for action in ("--omitir", "--reintentar"):
            self.assertNotEqual(self.cli("--agente", "deepseek", action, "T006-ejemplo").returncode, 0)
        self.assertFalse(list(self.calls.iterdir()))
        self.assertFalse(list(folder.glob("*.omitido")))

    def test_inconsistent_receipts_never_count_as_work_or_start_a_client(self):
        self.seed()
        attempt = self.interrupted("deepseek")
        steps = attempt.parent
        report = steps / "T006-ejemplo.md"
        marker = steps / "T006-ejemplo.omitido"
        (steps / "notas.md").write_text("texto aparte")

        def rejected():
            self.assertNotEqual(self.cli("--agente", "deepseek").returncode, 0)
            self.assertFalse(list(self.calls.iterdir()))
            status = subprocess.run([sys.executable, "-B", "equipo", "estado"],
                                    cwd=self.root, capture_output=True, timeout=10, text=True,
                                    env={"PATH": str(self.bin), "HOME": str(self.home)})
            self.assertIn("deepseek · 0 · inconsistencias 1", status.stdout)

        report.mkdir()
        rejected()
        report.rmdir()
        report.write_text("   \n")
        rejected()
        report.write_text("entrega")
        marker.write_bytes(attempt.read_bytes())
        rejected()
        report.unlink()
        marker.write_bytes(b"")
        attempt.write_bytes(b"")
        rejected()

    def test_gemini_preserves_previous_usage(self):
        self.seed()
        folder = self.interrupted("gemini").parent
        prior = folder / "T006-ejemplo.json"
        prior.write_text(json.dumps({"total_tokens": 11}))
        self.cli("--agente", "gemini", "--reintentar", "T006-ejemplo")
        self.assertEqual(json.loads(prior.read_text())["total_tokens"], 11)
        totals = [json.loads(f.read_text())["total_tokens"] for f in folder.glob("T006-ejemplo*.json")]
        self.assertCountEqual(totals, [11, 17])

    def test_shared_stop_waits_for_all_locks(self):
        self.seed()
        marker = self.base / "detener"
        for name in ("gemini", "ensayo-T006"):
            marker.touch()
            with self.subTest(role=name), (self.base / f".{name}.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                result = subprocess.run([sys.executable, "-B", "equipo", "claude", "--reanudar"],
                                        cwd=self.root, capture_output=True, timeout=10,
                                        env={"PATH": str(self.bin), "HOME": str(self.home)})
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(marker.is_file())
        self.assertFalse(list(self.calls.iterdir()))

    def test_local_receipt_requires_exactly_one_successful_execution(self):
        name = comprobar_local.PRUEBAS[0]
        valid = dict(nombre=name, ejecutadas=1, omitidas=0, fallidas=0, errores=0)
        with patch.object(comprobar_local.subprocess, "run") as execute:
            for item in ({}, valid | {"nombre": "otra"}, valid | {"omitidas": 1},
                         valid | {"ejecutadas": 0}, valid | {"errores": 1}, valid):
                execute.return_value = subprocess.CompletedProcess([], 0, stdout=json.dumps(item))
                outcome = comprobar_local._ejecutar(sys.executable, self.root, name)
                self.assertEqual(outcome == "correcta", item == valid)
            execute.return_value = subprocess.CompletedProcess([], 0, stdout=b"")
            self.assertNotEqual(comprobar_local._ejecutar(sys.executable, self.root, name), "correcta")

    def code_sample(self):
        self.seed()
        files = {"servidor/recalculo.py": "def recalculate(): return 42",
                 "pruebas/caso.py": "assert recalculate() == 42"}
        digests = {}
        for name, body in files.items():
            path = self.root / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(body)
            digests[name] = sha256(body.encode()).hexdigest()
        with (self.root / "herramientas/revision_codigo.py").open("a") as stream:
            pair = ("T036", *files, "Cálculo ficticio")
            stream.write(f"\nPAIRS = ({pair!r},)\nDIGESTS = {digests!r}\n")
        folder = self.cont / "claude"
        folder.mkdir(parents=True)
        for name, _, _ in continuidad.jobs():
            if name == "T041-revision":
                (folder / f"{name}.123.intento").write_text("0" * 64)
                (folder / f"{name}.omitido").write_text("0" * 64)
            else:
                (folder / f"{name}.md").write_text("INFORME_ANTERIOR_NO_ADJUNTAR")
        return folder

    def test_changes_use_exact_sources_only_after_preceding_queue(self):
        folder = self.code_sample()
        second = self.cont / "deepseek"
        shutil.copytree(folder, second)
        batch = self.root / "herramientas/revision_cambios.py"
        with batch.open("a") as stream:
            stream.write("\nCASES = revision_codigo.PAIRS * 2\nDIGESTS = revision_codigo.DIGESTS\n")
        for args in ((), ("--agente", "gemini"), ("--agente", "claude", "--codigo"),
                     ("--agente", "deepseek", "--comprobar")):
            self.assertNotEqual(self.cli("--cambios", *args).returncode, 0)
        command = ("--agente", "claude", "--cambios")
        self.assertEqual(self.cli(*command, "--ver").returncode, 0)
        self.assertNotEqual(self.cli(*command).returncode, 0)
        self.assertFalse(list(self.calls.iterdir()))
        result = self.cli("--agente", "deepseek", "--cambios")
        self.assertIn("Cuota", result.stdout)
        self.assertEqual(len(list(second.glob("cambios-*.md"))), 1)
        self.assertFalse(list(folder.glob("cambios-*")))
        for call in self.calls.iterdir():
            data = json.loads(call.read_text())
            self.assertIn("--no-tools", data["args"])
            self.assertIn("def recalculate", data["prompt"])
            self.assertIn("assert recalculate", data["prompt"])
            self.assertNotIn("INFORME_ANTERIOR", data["prompt"])
            self.assertNotEqual(data["cwd"], str(self.root))
        (self.root / "servidor/recalculo.py").write_text("versión ajena")
        self.assertNotEqual(self.cli(*command, "--ver").returncode, 0)
        self.assertEqual(len(list(self.calls.iterdir())), 2)

    def test_code_only_explicit_preflight_and_fake_quota(self):
        folder = self.code_sample()
        original = self.original()
        self.assertEqual(self.cli("--ver", "--codigo", "--agente", "claude").returncode, 0)
        for args in ((), ("--agente", "deepseek"), ("--agente", "gemini"), ("--agente", "claude", "--comprobar")):
            self.assertNotEqual(self.cli("--codigo", *args).returncode, 0)
        self.assertFalse(list(self.calls.iterdir()))
        command = ("--agente", "claude", "--codigo")
        result = self.cli(*command)
        self.assertIn("Cuota", result.stdout)
        self.assertEqual(self.original(), original)
        self.assertEqual(len(list(self.calls.iterdir())), 2)
        self.assertEqual(len(list(folder.glob("codigo-*.md"))), 1)
        response, = folder.glob("codigo-*.md")
        self.assertIn("Archivo servidor/recalculo.py · sha256", response.read_text())
        for call in self.calls.iterdir():
            self.assertTrue(call.name.startswith("claude-"))
            req = json.loads(call.read_text())
            self.assertNotEqual(req["cwd"], str(self.root))
            self.assertEqual(req["args"][req["args"].index("--tools") + 1], "")
            self.assertNotIn("INFORME_ANTERIOR_NO_ADJUNTAR", req["prompt"])
            self.assertIn("recalculate()", req["prompt"])
        failed = next(a.name.split(".")[0] for a in folder.glob("codigo-*.intento")
                      if not a.name.startswith(response.stem + "."))
        self.assertNotEqual(self.cli(*command).returncode, 0)
        self.assertEqual(len(list(self.calls.iterdir())), 2)
        self.cli(*command, "--omitir", failed)
        self.assertTrue((folder / (failed + ".omitido")).is_file())
        self.assertEqual(len(list(self.calls.iterdir())), 3)

    def test_code_preflight_rejects_changed_files_symlink_lock_stop(self):
        folder = self.code_sample()
        args = ("--agente", "claude", "--codigo")
        with (self.base / ".claude.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertNotEqual(self.cli(*args).returncode, 0)
        stop = self.base / "detener"
        stop.touch()
        self.assertNotEqual(self.cli(*args).returncode, 0)
        stop.unlink()
        original = self.base / "claude/01.md"
        body = original.read_bytes()
        original.write_bytes(b"")
        self.assertNotEqual(self.cli(*args).returncode, 0)
        original.unlink()
        original.symlink_to(self.base / "claude/02.md")
        self.assertNotEqual(self.cli(*args).returncode, 0)
        original.unlink()
        original.write_bytes(body)
        case = self.root / "pruebas/caso.py"
        saved = case.read_bytes()
        case.write_text("CAMBIO_FICTICIO")
        self.assertNotEqual(self.cli(*args).returncode, 0)
        case.write_bytes(saved)
        parent = case.parent
        parent.rename(self.home / "otro")
        parent.symlink_to(self.home / "otro", target_is_directory=True)
        self.assertNotEqual(self.cli(*args).returncode, 0)
        self.assertFalse(list(self.calls.iterdir()))
        self.assertFalse(list(folder.glob("codigo-*")))

    def test_code_resumption_can_only_use_the_exact_original_files(self):
        self.code_sample()
        args = ("--agente", "claude", "--codigo", "--ver")
        archive = self.base / "supervision/codigo-inicial"
        for part in ("servidor", "pruebas"):
            shutil.copytree(self.root / part, archive / part)
        (self.root / "servidor/recalculo.py").write_text("Nueva versión")
        result = self.cli(*args)
        self.assertEqual(result.returncode, 0)
        self.assertIn("codigo-inicial", result.stdout)
        (archive / "servidor/recalculo.py").write_text("Versión sin huella")
        self.assertNotEqual(self.cli(*args).returncode, 0)
        self.assertFalse(list(self.calls.iterdir()))

    def test_code_embedded_rate_limit(self):
        self.assertTrue(continuidad.quota_error("API Error: 429 Too many requests"))
        self.assertFalse(continuidad.quota_error("La API de ejemplo devuelve 429"))

    def test_code_login_error_stops_without_delivery(self):
        folder = self.code_sample()
        fake = self.bin / "claude"
        fake.write_text(fake.read_text().replace('"result": body', '"result": "Not logged in. Please run /login"'))
        result = self.cli("--agente", "claude", "--codigo")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("autenticación", result.stdout)
        self.assertEqual(len(list(self.calls.iterdir())), 1)
        self.assertFalse(list(folder.glob("codigo-*.md")))
