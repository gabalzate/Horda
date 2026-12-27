"""Cuatro ventanas independientes, proveedores simulados y copias de Opus desechables."""
import json
import shutil
import subprocess
import sys
import unittest

from herramientas import sexta
from pruebas import test_tercera as fixture


class SixthTests(unittest.TestCase):
    def setUp(self):
        self.h = fixture.ThirdTests()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.project = self.h.project
        self.h.data = self.data = self.project / sexta.BASE
        shutil.copy2(fixture.ROOT / "herramientas/bloques3.py", self.project / "herramientas")
        # Acortar únicamente el inventario en la copia temporal.
        (self.project / "herramientas/bloques6.py").write_text(
            'BLOCKS=(("T016","01","Probar portada",("servidor/demo.py","pruebas/demo.py")),)\n')
        with (self.project / "herramientas/sexta.py").open("a") as module:
            module.write('\nEDITORS=(1,)\n')
        cli = self.h.root / "bin/claude"
        cli.write_text(cli.read_text().replace("answer='Entrega ficticia'", """
if '--restricted' in sys.argv:
    assert '--permission-prompts' in sys.argv and 'none' in sys.argv
    assert 'Read,Edit,Write' in sys.argv and not Path('PLAN.txt').exists()
    Path('servidor/demo.py').write_text('propuesta aislada')
answer='Entrega ficticia'
"""))

    def start(self, role):
        proc = subprocess.Popen([sys.executable, "-B", "equipo", "sexta", role],
                                cwd=self.project, env=self.h.env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.h.procs.append(proc)
        return proc

    def test_preview(self):
        preview = self.h.run_cli("sexta", "--ver")
        self.assertIn("10 horas", preview)
        for role in ("astra", "claude", "deepseek", "qwen"):
            self.assertIn("./equipo sexta " + role, preview)
        self.h.run_cli("sexta", "gemini", ok=False)
        self.assertFalse(self.data.exists())
        self.assertFalse(list(self.h.calls.iterdir()))

    def test_retry_reserve_and_isolation(self):
        for tool in ("codex", "pi", "claude", "opencode"):
            (self.h.root / (tool + ".retry")).touch()
        readers = [self.start(role) for role in sexta.READERS]
        self.h.wait_for(lambda: all(list((self.data / role).glob("*.md")) for role in sexta.READERS))
        self.assertEqual((self.data / "talleres/B01-codigo/copia/servidor/demo.py").read_text(), "propuesta aislada")
        self.assertNotEqual((self.project / "servidor/demo.py").read_text(), "propuesta aislada")
        before = json.loads((self.data / "registro.json").read_text())
        self.assertEqual(before["end"] - before["start"], 36000)
        writer = self.start("astra")
        for proc in [writer, *readers]:
            output, _ = proc.communicate(timeout=24)
            self.assertEqual(proc.returncode, 0, output)
        self.assertEqual(before, json.loads((self.data / "registro.json").read_text()))
        self.assertTrue((self.data / "CIERRE.md").is_file())
        self.assertTrue((self.data / "astra/cierre.md").is_file())
        self.assertTrue((self.data / "astra/B01-bordes.md").is_file())
        self.assertTrue((self.data / "astra/B01-evidencia.md").is_file())
        self.assertEqual((self.project / "servidor/demo.py").read_text(), "avance integrado")
        args = json.loads((self.h.calls / "codex-1").read_text())["args"]
        self.assertEqual(args[args.index("--ask-for-approval")+1], "never")
        self.assertEqual(args[args.index("--sandbox")+1], "workspace-write")
        self.assertIn("Sexta jornada", self.h.run_cli("estado"))

    def test_stop_and_resume(self):
        hold = self.h.root / "codex.wait"
        hold.touch()
        first = self.start("astra")
        self.h.wait_for(lambda: (self.h.calls / "codex-1").exists())
        initial = (self.data / "registro.json").read_bytes()
        self.h.run_cli("detener")
        first.communicate(timeout=12)
        self.h.run_cli("sexta", "astra", ok=False)
        hold.unlink()
        self.h.run_cli("sexta", "astra", "--reanudar")
        self.assertEqual(initial, (self.data / "registro.json").read_bytes())
        self.assertTrue((self.data / "astra/cierre.md").is_file())
