"""Segunda jornada en un proyecto ficticio. Solo ejecutables locales de prueba."""
from contextlib import chdir
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from herramientas import jornada, qwen, reparto, ronda


ROOT = Path(__file__).resolve().parents[1]
# Programa de prueba. Recorta el inventario, conserva las rutas de código y los límites reales.
HARNESS = """
from herramientas import ronda, reparto
import sys
reparto.BLOCKS = (("T040", "Tarea de prueba"),)
reparto.CASES = reparto.CASES[:1]
ronda.INTERVAL = {}
raise SystemExit(ronda.main(sys.argv[1:]))
"""

FAKE = r"""
from pathlib import Path
import json
import os
import sys
import time
tool = Path(__file__).name
args = sys.argv[1:]
msg = args[args.index('--print')+1] if tool=='agy' else sys.stdin.read()
base = Path(__file__).parents[1]
calls = base/'calls'
n = len(list(calls.glob(tool+'-*')))+1
data = {'cwd':str(Path.cwd()),'args':args,'first':msg.splitlines()[0]}
if tool == 'opencode':
    cfg=Path(os.environ['XDG_CONFIG_HOME'])/'opencode/opencode.json'
    data.update(config=json.loads(cfg.read_text()), unrelated='UNRELATED_MOCK' in os.environ)
(calls/f'{tool}-{n}').write_text(json.dumps(data))
if (base/(tool+'-quota')).exists():
    print("429 quota no-mostrar-secreto")
    raise SystemExit
if tool == 'codex' and n == 1:
    if (base/'wait').exists():
        time.sleep(30)
    if (base/'change').exists():
        end=time.time()+6
        while not list(Path('relevos-locales/ronda-02/claude').glob('*.md')) and time.time()<end:
            time.sleep(0.02)
        path=Path('servidor/integridad/correccion.py')
        path.write_text(path.read_text()+'\n# Actualización de prueba\n')
text='Entrega simulada para T040'
if tool=='agy':
    print(json.dumps(dict(status='SUCCESS',response=text,usage={'total_tokens':9})))
elif tool=='opencode':
    print(json.dumps(dict(type='step_start')))
    print(json.dumps(dict(type='text',part={'text':text})))
    print(json.dumps(dict(type='step_finish',part={'reason':'stop','tokens':{'total':21}})))
elif tool=='claude':
    print(json.dumps(dict(subtype='success',result=text)))
else:
    print(text)
"""


class RoundTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.proj = self.root / "La Horda"
        self.proj.mkdir()
        self.path = self.proj / ronda.BASE
        self.calls = self.root / "calls"
        self.calls.mkdir()
        for file in ("equipo", "PLAN.txt"):
            shutil.copy2(ROOT / file, self.proj)
        for folder in ("herramientas", "docs/equipo", "docs/tareas"):
            shutil.copytree(ROOT / folder, self.proj / folder, ignore=shutil.ignore_patterns("__pycache__"))
        for file in reparto.CASES[0][1:3]:
            (self.proj / file).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / file, self.proj / file)
        binaries = self.root / "bin"
        binaries.mkdir()
        for tool in ronda.CLIENTS.values():
            path = binaries / tool
            path.write_text(f"#!{sys.executable} -B\n{FAKE}")
            path.chmod(0o700)
        self.env = {"PATH": str(binaries), "HOME": str(self.root), "UNRELATED_MOCK": "ficticio"}
        self.config = self.root / ".config/opencode/opencode.json"
        self.config.parent.mkdir(parents=True)
        self.config.write_text(json.dumps({"provider": {"nan": {"npm": qwen.PACKAGE,
                              "options": {"baseURL": qwen.URL}, "models": {qwen.NAME: {}}}}}))
        self.ext = self.root / ".pi/agent/npm/node_modules/gentle-pi/extensions/nan-provider.ts"
        self.ext.parent.mkdir(parents=True)
        self.ext.touch()

    def cli(self, *args, ok=True, normal=False):
        cmd = [sys.executable, "-B", *(["equipo"] if normal else ["-c", HARNESS]), *args]
        proc = subprocess.run(cmd, env=self.env, cwd=self.proj, capture_output=True, text=True, timeout=25)
        self.assertEqual(proc.returncode == 0, ok, proc.stdout + proc.stderr)
        return proc.stdout + proc.stderr

    def terminal(self, role, *args):
        proc = subprocess.Popen([sys.executable, "-B", "-c", HARNESS, role, *args], env=self.env,
                                cwd=self.proj, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

        def close():
            if proc.poll() is None:
                proc.terminate()
                proc.communicate(timeout=8)

        self.addCleanup(close)
        return proc

    def wait_for(self, check):
        for _ in range(320):
            if check():
                return
            time.sleep(0.025)
        self.fail("No llegó la entrega de la terminal simulada")

    def test_five_terminals_share_deadline_and_exchange_new_versions(self):
        (self.root / "change").touch()
        readers = {role: self.terminal(role) for role in ("claude", "deepseek", "gemini", "qwen")}
        self.wait_for(lambda: all(list((self.path / role).glob("*.md")) for role in readers))
        meta = (self.path / "registro.json").read_bytes()
        self.assertTrue(json.loads(meta)["individual"])
        self.assertFalse((self.calls / "codex-1").exists())
        self.assertIn("ya está activo", self.cli("qwen", ok=False))
        self.assertIn("Sin iniciar", self.cli("estado", normal=True))
        self.cli("--qwen", ok=False)
        self.cli("codex", normal=True, ok=False)
        output = self.cli("codex")
        self.assertIn("Entrega 2 · 02-T040-contraste", output)
        self.assertIn("Tarea de prueba", output)
        for role, proc in readers.items():
            log = proc.communicate(timeout=12)[0]
            self.assertEqual(proc.returncode, 0, log)
            self.assertIn(f"· {role} · Entrega 2", log)
            self.assertNotIn("· codex ·", log)
            self.assertEqual(len(list((self.path / role).glob("*.md"))), 2)
        self.assertEqual((self.path / "registro.json").read_bytes(), meta)
        self.assertIn("2 intentos sin tope", (self.path / "CIERRE.md").read_text())
        self.assertFalse(list(self.path.glob("cierre-*.md")))
        calls = set(self.calls.iterdir())
        self.cli("qwen")
        self.cli("codex", "--reanudar")
        self.assertEqual(calls, set(self.calls.iterdir()))
        self.cli("--reanudar", ok=False)
        self.cli("qwen", "--qwen", ok=False)
        self.assertEqual((self.path / "registro.json").read_bytes(), meta)

    def test_individual_stop_omission_and_late_reader(self):
        (self.root / "wait").touch()
        writer = self.terminal("codex")
        self.wait_for(lambda: (self.calls / "codex-1").exists())
        reader = self.terminal("qwen")
        self.wait_for(lambda: list((self.path / "qwen").glob("*.md")))
        first = (self.path / "registro.json").read_bytes()
        self.cli("detener", normal=True)
        for proc in (writer, reader):
            log = proc.communicate(timeout=10)[0]
            self.assertNotEqual(proc.returncode, 0, log)
        self.cli("gemini", ok=False)
        self.assertFalse((self.calls / "agy-1").exists())
        pending = "codex/01-T040-desarrollo"
        self.cli("qwen", "--reanudar", "--omitir", pending, ok=False)
        self.assertTrue((self.path / "detener").exists())
        source = self.proj / reparto.CASES[0][1]
        original = source.read_bytes()
        source.unlink()
        resumed = self.terminal("qwen", "--reanudar")
        self.wait_for(lambda: "Esperando cambios" in (self.path / "qwen/estado.json").read_text())
        source.write_bytes(original + b"\n# Cambio recuperado\n")
        self.assertFalse((self.calls / "opencode-2").exists())
        self.cli("codex", "--reanudar", "--omitir", pending)
        log = resumed.communicate(timeout=10)[0]
        self.assertEqual(resumed.returncode, 0, log)
        self.assertIn("Entrega 2", log)
        self.cli("gemini")
        self.assertTrue((self.calls / "agy-1").is_file())
        self.assertTrue((self.calls / "codex-2").is_file())
        self.assertFalse((self.calls / "codex-3").exists())
        self.assertEqual(first, (self.path / "registro.json").read_bytes())
        self.assertIn("1 omitidos", self.cli("--estado"))

    def test_individual_rejects_missing_role_in_registry(self):
        self.cli("codex")
        meta = self.path / "registro.json"
        state = json.loads(meta.read_text())
        state["roles"].remove("qwen")
        meta.write_text(json.dumps(state))
        self.cli("qwen", ok=False)
        self.assertFalse((self.calls / "opencode-1").exists())

    def test_partial_edits_are_hidden_until_codex_republishes(self):
        with chdir(self.proj), patch.object(reparto, "CASES", reparto.CASES[:1]):
            original = reparto.snapshot()
            path = Path(reparto.CASES[0][1])
            previous = path.read_bytes()
            (ronda.BASE / "codex").mkdir(parents=True)
            publication = dict(files=ronda.inventory(original), updated=[], priority=[], step="01")
            ronda.save(ronda.BASE / "reparto.json", publication)
            path.write_bytes(b"\xff")
            session = ronda.Round(dict(individual=True, roles=["qwen"], end=time.time()+120), 1)
            session.refresh()
            self.assertFalse(session.current)
            path.write_bytes(previous)
            ronda.save(ronda.BASE / "reparto.json", publication | {"step": "02"})
            session.refresh()
            self.assertEqual(session.current, original)

    def test_inventory_does_not_read_reports(self):
        with chdir(ROOT):
            cases = reparto.snapshot()
        self.assertEqual(len(set(c[1] for c in cases)), len(cases))
        self.assertEqual(len(reparto.BLOCKS)*2, ronda.LIMITS["codex"])
        self.assertEqual(ronda.LIMITS, dict(codex=30, claude=3112, deepseek=1746, gemini=133, qwen=None))
        self.assertEqual(ronda.INTERVAL["gemini"], 115)
        for role in reparto.FOCUS:
            for name, files, prompt in reparto.reviews(role, cases, []):
                self.assertTrue(all(f.startswith(("servidor/", "kit/", "pruebas/")) for f in files))
                self.assertLess(len(prompt.encode()), 125000)
                self.assertIn(name, prompt)

    def test_preview_read_only_and_exact_qwen(self):
        preview = self.cli("--ver", "--qwen")
        self.assertIn(qwen.MODEL, preview)
        self.assertRegex(preview, r"qwen\s+sin tope\s+1 ·")
        self.assertFalse(self.path.exists())
        self.assertFalse(list(self.calls.iterdir()))
        self.config.write_text(self.config.read_text().replace(qwen.NAME, "qwen4-max"))
        self.assertIn("Falta nan/qwen4-35b-a3b", self.cli("--ver", "--qwen"))

    def test_refresh_and_resume_preserve_history(self):
        (self.root / "change").touch()
        old = self.proj / jornada.META
        old.parent.mkdir(parents=True)
        old.write_text('{"end":1}')
        self.cli("--qwen")
        self.assertEqual(old.read_text(), '{"end":1}')
        self.assertEqual(len(list((self.path / "claude").glob("*.md"))), 2)
        self.assertEqual(len(list((self.path / "codex").glob("*.md"))), 2)
        self.assertRegex(self.cli("estado", normal=True), r"qwen .* · (21|42) tokens")
        self.assertIn("servidor/integridad/correccion.py", (self.path / "CIERRE.md").read_text())
        proof = json.loads((self.path / "02-T040-contraste.json").read_text())
        self.assertTrue(proof["reports"])
        for name, files in proof["files"].items():
            for report in proof["reports"][name]:
                attempt = (self.proj / report).with_suffix(".intento")
                self.assertEqual(json.loads(attempt.read_text())["files"], files)
        q = json.loads((self.calls / "opencode-1").read_text())
        self.assertIn(qwen.MODEL, q["args"])
        self.assertNotIn("qwen4-max", str(q))
        self.assertNotIn("mcp", q["config"])
        self.assertFalse(q["unrelated"])
        self.assertEqual(q["config"]["permissions"][0]["effect"], "deny")
        policies = q["config"]["policies"]
        self.assertEqual([(p["action"], p["resource"]) for p in policies if p["effect"] == "allow"],
                         [("provider.use", "nan"), ("integration.use", "nan"), ("integration.use", "nan#*")])
        self.assertEqual([p["effect"] for p in policies if p["action"] == "integration.use"],
                         ["deny", "allow", "allow"])
        self.assertEqual(set(q["config"]["provider"]), {"nan"})
        provider = q["config"]["provider"]["nan"]
        self.assertEqual(provider["options"], {"baseURL": qwen.URL})
        self.assertEqual(provider["npm"], qwen.PACKAGE)
        self.assertEqual(set(provider["models"]), {qwen.NAME})
        self.assertEqual(json.loads((self.calls / "codex-1").read_text())["cwd"], str(self.proj))
        self.assertIn(ronda.DEEPSEEK, json.loads((self.calls / "pi-1").read_text())["args"])
        first = (self.path / "registro.json").read_bytes()
        count = len(list(self.calls.iterdir()))
        self.cli(ok=False)
        self.cli("--reanudar")
        self.assertEqual((self.path / "registro.json").read_bytes(), first)
        self.assertEqual(len(list(self.calls.iterdir())), count)
        self.assertEqual(len(list(self.path.glob("cierre-*.md"))), 1)

    def test_incomplete_inventory_does_not_claim_all_files_changed(self):
        self.cli()
        path = self.path / "inventario.json"
        original = json.loads(path.read_text())
        meta = json.loads((self.path / "registro.json").read_text())
        with chdir(self.proj), patch.object(reparto, "CASES", reparto.CASES[:1]):
            self.assertEqual(original, ronda.inventory(reparto.snapshot()))
            ronda.end_report(meta)
            self.assertNotIn("Inventario incompleto", (self.path / "CIERRE.md").read_text())
            path.unlink()
            for data in (None, dict([next(iter(original.items()))]), dict.fromkeys(original, "x")):
                if data is not None:
                    path.write_text(json.dumps(data))
                ronda.end_report(meta)
                report = (self.path / "CIERRE.md").read_text()
                self.assertIn("Inventario incompleto", report)
                self.assertNotIn("Falta revisión de esta versión", report)
                for name in original:
                    self.assertNotIn(f"- `{name}`", report)

    def test_quota_and_omission_are_local_to_one_client(self):
        (self.root / "pi-quota").touch()
        self.cli(ok=False)
        self.assertEqual(len(list((self.path / "codex").glob("*.md"))), 2)
        attempt, = (self.path / "deepseek").glob("*.intento")
        self.assertFalse(attempt.with_suffix(".md").exists())
        (self.root / "pi-quota").unlink()
        self.cli("--reanudar", ok=False)
        self.assertNotIn("no-mostrar-secreto", self.cli("--estado"))
        self.cli("--reanudar", "--omitir", "deepseek/no-existe", ok=False)
        self.cli("--reanudar", "--omitir", "deepseek/" + attempt.stem)
        self.assertTrue(attempt.with_suffix(".omitido").exists())
        self.assertFalse((self.calls / "pi-2").exists())
        self.assertFalse((self.calls / "opencode-1").exists())

    def test_concurrent_launch_and_stop(self):
        (self.root / "wait").touch()
        proc = subprocess.Popen([sys.executable, "-B", "-c", HARNESS], env=self.env, cwd=self.proj,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(200):
                if (self.calls / "codex-1").is_file():
                    break
                time.sleep(0.025)
            self.assertTrue((self.calls / "codex-1").is_file())
            self.assertIn("activo", self.cli("--reanudar", ok=False))
            self.cli("codex", normal=True, ok=False)
            self.cli("detener", normal=True)
            self.assertNotEqual(proc.wait(timeout=8), 0)
            self.assertTrue((self.path / "detener").exists())
            self.assertFalse((self.calls / "codex-2").exists())
            self.assertTrue((self.path / "CIERRE.md").exists())
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=8)

    def test_missing_provider_does_not_change_others_or_substitute(self):
        self.config.unlink()
        self.assertIn("Falta nan/qwen4-35b-a3b", self.cli("--qwen", ok=False))
        self.assertFalse((self.calls / "opencode-1").exists())
        self.assertTrue((self.calls / "pi-1").exists())
        data = json.loads((self.path / "registro.json").read_text())
        data["end"] += 1
        (self.path / "registro.json").write_text(json.dumps(data))
        self.cli("--reanudar", ok=False)

    def test_no_overwrite_or_replay_with_damaged_records(self):
        self.cli()
        old, = (self.path / "claude").glob("*.md")
        old.with_suffix(".intento").unlink()
        self.cli("--reanudar", ok=False)
        self.assertIn("inconsistente", self.cli("--estado"))
        self.assertFalse((self.calls / "claude-2").exists())
        self.assertIn("Entrega simulada", old.read_text())
        old.with_suffix(".intento").write_text("{")
        self.cli("--reanudar", ok=False)
        self.assertIn("inconsistente", (self.path / "CIERRE.md").read_text())

    def test_qwen_rejects_partial_or_mismatched_responses(self):
        start = json.dumps({"type": "step_start"})
        body = json.dumps({"type": "text", "part": {"text": "Informe"}})
        for event in ({"type": "error"}, {"type": "tool_use"}, {"type": "step_start"},
                      {"type": "step_finish", "reason": "length"},
                      {"type": "step_finish", "reason": "stop", "modelID": "qwen4-max"}):
            with self.assertRaises(jornada.Halt):
                qwen.parse(start + "\n" + body + "\n" + json.dumps(event))
        for error in ("429 quota exceeded", "You are out of credits", "401", "Insufficient balance"):
            with self.assertRaises(jornada.Halt):
                ronda.validate_answer(error)
        stop = json.dumps({"type": "step_finish", "reason": "stop", "sessionID": "A"})
        other = json.dumps({"type": "text", "part": {"text": "B", "sessionID": "B"}})
        for events in ((start, body, stop, body), (start, stop, body), (start, other, stop),
                       (body, start, stop), (start, start, body, stop)):
            with self.assertRaises(jornada.Halt):
                qwen.parse("\n".join(events))

    def test_reports_need_consistent_records_and_both_hashes(self):
        self.cli()
        report, = (self.path / "claude").glob("*.md")
        inventory = json.loads((self.path / "inventario.json").read_text())
        with chdir(self.proj):
            lookup = [(report.stem, inventory)]
            self.assertTrue(ronda.matching_reports(lookup, ["claude"]))
            wrong = inventory | {next(iter(inventory)): "a"*64}
            self.assertFalse(ronda.matching_reports([(report.stem, wrong)], ["claude"]))
            report.with_suffix(".omitido").write_bytes(report.with_suffix(".intento").read_bytes())
            self.assertFalse(ronda.matching_reports(lookup, ["claude"]))
            report.with_suffix(".omitido").unlink()
            report.write_text("  \n")
            self.assertFalse(ronda.matching_reports(lookup, ["claude"]))
        (self.path / "gemini/estado.json").write_text("{")
        next((self.path / "gemini").glob("*.uso")).write_text("[]")
        status = self.cli("--estado")
        self.assertEqual(status.count("Registro inconsistente"), 2)
        self.assertIn("codex", status)

    def test_closure_after_edit_without_step_record(self):
        self.cli()
        changed = self.proj / reparto.CASES[0][1]
        changed.write_text(changed.read_text() + "\n# Cambio después de una interrupción\n")
        for path in self.path.glob("*.cambios"):
            path.unlink()
        with chdir(self.proj), patch.object(reparto, "CASES", reparto.CASES[:1]):
            ronda.end_report(ronda.read(ronda.META))
        note = (self.path / "CIERRE.md").read_text()
        self.assertIn(reparto.CASES[0][1], note)
        self.assertIn("Falta revisión de esta versión", note)

    def test_qwen_reviews_all_cases_once_and_resumes_beyond_52(self):
        with chdir(ROOT):
            cases = reparto.snapshot()
        self.assertGreater(len(cases), 52)
        meta = dict(roles=["qwen"], limits=ronda.LIMITS, start=time.time(), end=time.time()+120)
        with chdir(self.proj), patch.object(reparto, "snapshot", return_value=cases), \
                patch.object(ronda, "INTERVAL", {}), patch.object(ronda, "note"), \
                patch.object(ronda, "call", return_value=("Informe ficticio", {})) as client:
            (ronda.BASE / "qwen").mkdir(parents=True)
            ronda.save(ronda.META, meta)
            for _ in range(2):
                session = ronda.Round(ronda.read(ronda.META), 1)
                session.finished = True
                session.specialist("qwen", ronda.records("qwen"))
                self.assertEqual(client.call_count, len(cases))
                self.assertEqual(ronda.records("qwen")["done"], {row[1] for row in cases})
            self.assertIn(f"{len(cases)} intentos sin tope", ronda.summary(meta, False)[-1])

    def test_qwen_reselects_when_inventory_changes_during_wait(self):
        with chdir(self.proj), patch.object(reparto, "CASES", reparto.CASES[:1]), \
                patch.object(ronda, "note"), patch.object(ronda, "call") as client:
            (ronda.BASE / "qwen").mkdir(parents=True)
            session = ronda.Round(dict(roles=["qwen"], limits=ronda.LIMITS, end=time.time()+120), 1)
            old = session.current
            data = ronda.records("qwen")
            data["last"] = time.time()

            def update(*args):
                session.current = []
                clock.return_value = ronda.INTERVAL["qwen"] + 1

            with patch.object(time, "monotonic", return_value=0) as clock, \
                    patch.object(jornada.CANCEL, "wait", side_effect=update):
                session.cutoff = 120
                session.send("qwen", "obsoleto", "Prueba", old[0][2], data, snapshot=old)
            client.assert_not_called()
            self.assertIsNot(old, session.current)
            self.assertEqual(ronda.records("qwen")["attempts"], 0)

    def test_attempt_ceiling_includes_failures(self):
        with chdir(self.proj), patch.object(reparto, "snapshot", return_value=[]), patch.object(ronda, "note"):
            folder = ronda.BASE / "claude"
            folder.mkdir(parents=True)
            session = ronda.Round({"roles": ["claude"], "limits": {"claude": 1}, "end": time.time()+120}, 1)
            data = ronda.records("claude")
            with patch.object(ronda, "call", return_value=("429 quota", {})) as client:
                with self.assertRaises(jornada.Halt):
                    session.send("claude", "intento-1", "Prueba", {}, data)
                with self.assertRaisesRegex(jornada.Halt, "Máximo"):
                    session.send("claude", "intento-2", "Prueba", {}, ronda.records("claude"))
            self.assertEqual(client.call_count, 1)
            self.assertEqual(ronda.records("claude")["attempts"], 1)
