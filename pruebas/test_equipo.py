"""Recorrido local de la jornada con tres ejecutables ficticios."""

import json
import time
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLIENTS = {"claude": "claude", "deepseek": "pi", "codex": "codex"}

# Cada proceso registra su propia llamada. En la primera petición se espera
# el arranque de las otras dos colas para comprobar que trabajan en paralelo.
FAKE = r"""
import json
from pathlib import Path
import sys
import time

client = Path(__file__).name
calls = Path(__file__).parent / "calls"
index = len(list(calls.glob(f"{client}-*.json"))) + 1
name = f"{client}-{index:02}"
prompt = sys.stdin.read()
info = {"args": sys.argv[1:], "prompt": prompt, "cwd": str(Path.cwd())}
(calls / f"{name}.json").write_text(json.dumps(info))
if index == 1:
    end = time.monotonic() + 4
    while len(list(calls.glob("*-01.json"))) < 3 and time.monotonic() < end:
        time.sleep(0.02)
    if len(list(calls.glob("*-01.json"))) == 3:
        (calls / f"{client}.parallel").touch()
answer = (
    f"ENTREGA-FICTICIA-{name}\n"
    "Este resultado simulado permite comprobar cada entrega de forma independiente. "
    "Únicamente se ha ensayado el lanzador local con datos de prueba."
)
if client == "claude":
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": answer}))
else:
    print(answer)
"""


class EquipoTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.project = self.home / "La Horda"
        self.project.mkdir()
        for name in ("equipo", "PLAN.txt", "AGENTS.md"):
            shutil.copy2(ROOT / name, self.project)
        for name in ("herramientas", "docs/equipo", "docs/tareas"):
            shutil.copytree(ROOT / name, self.project / name)
        self.reports = self.project / "relevos-locales" / "jornada"
        self.extension = self.home / ".pi/agent/npm/node_modules/gentle-pi/extensions/nan-provider.ts"
        self.extension.parent.mkdir(parents=True)
        self.extension.touch()
        self.bin = self.home / "bin"
        self.calls = self.bin / "calls"
        self.calls.mkdir(parents=True)
        for name in CLIENTS.values():
            binary = self.bin / name
            binary.write_text(f"#!{sys.executable}\n{FAKE}")
            binary.chmod(0o700)

    def replace_client(self, client, body):
        (self.bin / client).write_text(f"#!{sys.executable}\n{body}\n")

    def background(self, role):
        proc = subprocess.Popen(
            [sys.executable, "-B", "equipo", role],
            cwd=self.project, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            env={"PATH": str(self.bin), "HOME": str(self.home)},
        )
        self.addCleanup(self.cleanup_proc, proc)
        for _ in range(200):
            if (self.project / "esperando").exists():
                return proc
            time.sleep(0.025)
        self.fail("El trabajador simulado no llegó al punto de espera")

    def cleanup_proc(self, proc):
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5)

    def launch(self, *args, success=True):
        result = subprocess.run(
            [sys.executable, "-B", "equipo", *args],
            cwd=self.project,
            env={"PATH": str(self.bin), "HOME": str(self.home)},
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result.stdout

    def test_preview_and_status_never_write_or_contact_agents(self):
        before = set(self.project.rglob("*"))
        self.launch("estado")
        for role in CLIENTS:
            output = self.launch(role, "--ver")
            self.assertIn("T006" if role == "codex" else "T019", output)
        self.assertEqual(before, set(self.project.rglob("*")))
        self.assertFalse(list(self.calls.iterdir()))

    def test_missing_pi_aborts_before_launching_any_client(self):
        (self.bin / "pi").unlink()
        self.launch("iniciar", success=False)
        self.assertFalse(list(self.calls.iterdir()))

    def test_invalid_role_never_starts_a_client(self):
        self.launch("desconocido", success=False)
        self.assertFalse(list(self.calls.iterdir()))

    def test_parallel_queues_and_resuming_completed_work(self):
        self.launch("iniciar")
        for role, client in CLIENTS.items():
            self.assertTrue((self.calls / f"{client}.parallel").is_file(), client)
            calls = sorted(self.calls.glob(f"{client}-*.json"))
            self.assertTrue(calls, role)
            if role != "codex":
                queue = (self.project / "docs/equipo" / f"{role}.md").read_text()
                self.assertEqual(len(calls), len(re.findall(r"^## \d\d ", queue, re.M)))
            for index, log in enumerate(calls, 1):
                request = json.loads(log.read_text())
                self.assertTrue(request["prompt"].strip())
                self.assertEqual(Path(request["cwd"]), self.project)
                self.check_client(client, request["args"])
                step = re.search(r" · (\d\d) T\d+", request["prompt"]).group(1)
                report = self.reports / role / f"{step}.md"
                self.assertIn(f"ENTREGA-FICTICIA-{log.stem}", report.read_text())
                if role == "claude":
                    self.assertNotIn("ENTREGA-FICTICIA-pi-", request["prompt"])
                if role == "deepseek":
                    self.assertNotIn("ENTREGA-FICTICIA-claude-", request["prompt"])
        before = set(self.calls.iterdir())
        saved = {path: path.read_bytes() for path in self.reports.glob("*/[0-9][0-9].md")}
        self.launch("iniciar")
        self.assertEqual(before, set(self.calls.iterdir()))
        for path, data in saved.items():
            self.assertEqual(path.read_bytes(), data)

    def check_client(self, client, args):
        if client == "claude":
            self.assertIn("--print", args)
            self.assertIn("--strict-mcp-config", args)
            self.assertEqual(args[args.index("--tools") + 1], "")
            self.assertEqual(args[args.index("--output-format") + 1], "json")
        elif client == "pi":
            self.assertEqual(args[args.index("--model") + 1], "nan/deepseek-v4-flash")
            for flag in ("--no-tools", "--no-mcp", "--print", str(self.extension)):
                self.assertIn(flag, args)
        else:
            self.assertIn("exec", args)
            self.assertEqual(args[args.index("--ask-for-approval") + 1], "never")
            self.assertEqual(args[args.index("--sandbox") + 1], "workspace-write")
            self.assertIn("-", args)

    def test_same_agent_is_exclusive_stop_and_resume_share_one_deadline(self):
        self.replace_client("pi", """
from pathlib import Path
import time
Path("esperando").touch()
time.sleep(20)
""")
        first = self.background("deepseek")
        meta_path = self.reports / "registro.json"
        meta = json.loads(meta_path.read_text())
        self.assertAlmostEqual(meta["end"] - meta["start"], 36000)
        self.launch("deepseek", success=False)
        self.launch("detener")
        self.assertNotEqual(first.wait(timeout=5), 0)
        self.assertFalse((self.reports / "deepseek/01.md").exists())
        self.replace_client("pi", 'print("Respuesta local recuperada")')
        self.launch("deepseek", success=False)
        self.launch("deepseek", "--reanudar")
        self.assertEqual(json.loads(meta_path.read_text()), meta)
        self.assertTrue((self.reports / "deepseek/19.md").is_file())

    def test_expired_window_and_changed_plan_do_not_start_a_model(self):
        self.replace_client("pi", "raise SystemExit(1)")
        self.launch("deepseek", success=False)
        plan = self.project / "PLAN.txt"
        original = plan.read_bytes()
        plan.write_bytes(original + b"\n")
        self.launch("claude", success=False)
        plan.write_bytes(original)
        path = self.reports / "registro.json"
        meta = json.loads(path.read_text())
        meta.update(start=time.time()-36001, end=time.time()-1)
        path.write_text(json.dumps(meta))
        self.launch("iniciar", "--reanudar", success=False)
        self.assertFalse(list(self.calls.iterdir()))

    def test_time_limit_stops_running_client_without_accepting_partial_output(self):
        self.replace_client("pi", "raise SystemExit(1)")
        self.launch("deepseek", "--pro", success=False)
        path = self.reports / "registro.json"
        meta = json.loads(path.read_text())
        end = time.time() + 1
        meta.update(start=end - 36000, end=end)
        path.write_text(json.dumps(meta))
        self.replace_client("pi", """
from pathlib import Path
import sys, time
assert 'nan/deepseek-v4-pro' in sys.argv
Path("esperando").touch()
print("Informe parcial", flush=True)
time.sleep(30)
""")
        proc = self.background("deepseek")
        self.assertNotEqual(proc.wait(timeout=4), 0)
        self.assertFalse((self.reports / "deepseek/01.md").exists())
        self.assertIn("tiempo autorizado", self.launch("estado"))

    def test_codex_rejects_unverified_dependencies_even_if_label_was_changed(self):
        self.replace_client("codex", 'print("Informe de ensayo")')
        card = self.project / "docs/tareas/T006.md"
        data = card.read_text()
        data = re.sub(r"^- Estado .*", "- Estado | Verificada", data, flags=re.M)
        data = re.sub(r"^- Evidencia .*", "- Evidencia | Pendiente", data, flags=re.M)
        card.write_text(data)
        self.launch("codex")
        self.assertFalse((self.reports / "codex/11.md").exists())
        self.assertTrue((self.reports / "codex/15.md").exists())

    def test_one_provider_stops_but_other_queues_finish_and_can_rejoin(self):
        self.replace_client("pi", """
import sys
print("429 quota limite-ficticio", file=sys.stderr)
raise SystemExit(1)
""")
        for name in ("claude", "codex"):
            binary = self.bin / name
            binary.write_text(binary.read_text().replace("if index == 1:", "if False:"))
        self.launch("iniciar", success=False)
        self.assertTrue((self.reports / "claude/19.md").is_file())
        self.assertTrue((self.reports / "codex/15.md").is_file())
        self.assertFalse((self.reports / "codex/06.md").exists())
        state = (self.reports / "deepseek/estado.json").read_text()
        self.assertIn("Cuota", state)
        self.assertNotIn("limite-ficticio", state)
        self.replace_client("pi", 'print("Entrega ficticia")')
        self.launch("iniciar")
        self.assertTrue((self.reports / "codex/06.md").is_file())
        self.assertEqual(len(list((self.reports / "codex").glob("cierre-*.md"))), 1)
        self.assertEqual(len(list(self.calls.glob("claude-*.json"))), 19)

    def test_rejects_symlink_to_another_folder(self):
        self.reports.parent.symlink_to(self.home, target_is_directory=True)
        self.launch("iniciar", success=False)
        self.assertFalse(list(self.calls.iterdir()))

    def test_empty_or_incomplete_response_cannot_advance_a_queue(self):
        self.replace_client("pi", 'print(" ")')
        self.replace_client("claude", """print('{"subtype":"error","result":"sin respuesta"}')""")
        self.launch("deepseek", success=False)
        self.launch("claude", success=False)
        self.assertFalse(list(self.reports.glob("*/*.md")))
