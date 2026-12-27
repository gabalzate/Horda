"""Integración de Gemini con una jornada desechable y un cliente falso."""
from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]


class GeminiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for name in ["equipo", "PLAN.txt"]:
            shutil.copy2(ROOT / name, self.root)
        for name in ["herramientas", "docs/equipo"]:
            shutil.copytree(ROOT / name, self.root / name)
        self.base = self.root / "relevos-locales/jornada"
        self.call_log = self.bin / "invocaciones"
        self.fake("pi", "raise SystemExit(1)")
        ext = self.root / ".pi/agent/npm/node_modules/gentle-pi/extensions/nan-provider.ts"
        ext.parent.mkdir(parents=True)
        ext.touch()
        self.fake("agy", """
import sys, json
from pathlib import Path
cli = Path(__file__)
assert Path.cwd() != cli.parent.parent
assert "--sandbox" in sys.argv and sys.argv[sys.argv.index("--mode")+1] == "plan"
assert "command(*)" in json.loads(sys.argv[sys.argv.index("--settings")+1])["permissions"]["deny"]
assert "T019" in sys.argv[-1]
with cli.with_name("invocaciones").open("a") as log:
    log.write("ensayo\\n")
print(json.dumps({"status":"SUCCESS", "response":"Revisión simulada", "usage":{"total_tokens":12}}))
""")

    def fake(self, name, code):
        path = self.bin / name
        path.write_text(f"#!{sys.executable}\n{code}\n")
        path.chmod(0o700)

    def cli(self, *args, ok=True):
        result = subprocess.run([sys.executable, "-B", "equipo", *args],
                                cwd=self.root, capture_output=True, timeout=6, text=True,
                                env={"HOME": str(self.root), "PATH": str(self.bin)})
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        return result.stdout

    def test_three_reviews_share_existing_deadline(self):
        self.cli("gemini", "--ver")
        self.cli("gemini", ok=False)
        self.assertFalse(self.base.exists())
        self.cli("deepseek", ok=False)
        meta = (self.base / "registro.json").read_bytes()
        self.cli("gemini")
        self.cli("gemini")
        self.assertEqual(len(self.call_log.read_text().splitlines()), 3)
        self.assertIn("3/3", self.cli("estado"))
        self.assertEqual(meta, (self.base / "registro.json").read_bytes())
        self.assertEqual(json.loads((self.base / "gemini/01.json").read_text())["total_tokens"], 12)

    def test_honors_shared_stop_and_expiration(self):
        self.cli("deepseek", ok=False)
        self.cli("detener")
        self.cli("gemini", ok=False)
        (self.base / "detener").unlink()
        path = self.base / "registro.json"
        path.write_text(json.dumps(dict(json.loads(path.read_text()), end=time.time()-1)))
        self.cli("gemini", ok=False)
        self.assertFalse(self.call_log.exists())

    def test_no_auto_retry_when_client_fails(self):
        self.cli("deepseek", ok=False)
        self.fake("agy", "raise SystemExit(1)")
        self.cli("gemini", ok=False)
        self.assertEqual(len(list((self.base / "gemini").glob("*.intento"))), 1)
        self.assertFalse(list((self.base / "gemini").glob("*.md")))
