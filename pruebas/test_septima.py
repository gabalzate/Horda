"""Cinco clientes ficticios en terminales independientes, sin uso de cuentas."""
import json
import select
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

from herramientas import clientes_tercera as clients, jornada, septima
from pruebas import test_tercera as fixture


class SeventhTests(unittest.TestCase):
    def setUp(self):
        self.h = fixture.ThirdTests()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.project = self.h.project
        self.h.data = self.data = self.project / septima.BASE
        shutil.copy2(fixture.ROOT / "herramientas/bloques3.py", self.project / "herramientas")
        review = self.project / septima.REVIEW
        review.mkdir(parents=True)
        (review / "REVISION.md").write_text("".join(
            f"\n## {i:02} · Prueba · Revisión cerrada\n\n### Decisiones aprobadas\n\nEjemplo.\n"
            for i in range(1, 29)))
        for name in ("SEPTIMA.md", "20-propuesta.html"):
            (review / name).write_text("Ficticio")
        (self.project / "herramientas/bloques7.py").write_text(
            'BLOCKS=(("T016", " ".join(f"{i:02}" for i in range(1,29)), "Probar portada",'
            ' ("servidor/demo.py","pruebas/demo.py")),)\nEDITORS=(1,)\nPRIORITY=(1,)\n')
        with (self.project / "herramientas/septima.py").open("a") as module:
            module.write("\nNEON_INTERVAL=0\n")
        for tool in ("claude", "agy"):
            cli = self.h.root / "bin" / tool
            cli.write_text(cli.read_text().replace("answer='Entrega ficticia'", """
if '--restricted' in sys.argv:
    assert '--permission-prompts' in sys.argv and 'none' in sys.argv
    assert 'Read,Edit,Write' in sys.argv and not Path('PLAN.txt').exists()
    Path('servidor/demo.py').write_text('propuesta aislada')
if tool=='agy':
    assert sys.argv[sys.argv.index('--model')+1]=='Gemini 4 Neon (High)'
    assert '--sandbox' in sys.argv and 'plan' in sys.argv and not msg
    assert '--print' in sys.argv and sys.argv[-1].count('SHA-256')==1
    assert 'Decisiones aprobadas' in sys.argv[-1]
    assert not Path('PLAN.txt').exists()
    print(json.dumps(dict(status='SUCCESS',response='Informe ficticio',usage={'input_tokens':123})))
    sys.exit(0)
answer='Entrega ficticia'
"""))

    def start(self, role):
        proc = subprocess.Popen([sys.executable, "-B", "equipo", "septima", role],
                                cwd=self.project, env=self.h.env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.h.procs.append(proc)
        return proc

    def test_preview_and_verification_do_not_start_clock(self):
        preview = self.h.run_cli("septima", "--ver")
        self.assertIn("15 horas", preview)
        for role in ("astra", "opus", "neon", "deepseek", "qwen"):
            self.assertIn("./equipo septima " + role, preview)
        self.assertIn("sin iniciar", self.h.run_cli("septima", "--verificar"))
        (self.project / septima.REVIEW / "REVISION.md").write_text("")
        self.h.run_cli("septima", "--verificar", ok=False)
        self.assertFalse(self.data.exists())
        self.assertFalse(list(self.h.calls.iterdir()))

    def test_five_clients_recover_and_deliver(self):
        for tool in ("codex", "pi", "claude", "opencode", "agy"):
            (self.h.root / (tool + ".retry")).touch()
        readers = [self.start(role) for role in ("opus", "deepseek", "qwen", "neon")]
        self.h.wait_for(lambda: all(list((self.data / r).glob("*.md")) for r in septima.READERS))
        shop = self.data / "talleres/B01-codigo"
        self.assertEqual((shop / "copia/servidor/demo.py").read_text(), "propuesta aislada")
        self.assertEqual((self.project / "servidor/demo.py").read_text(), "contenido inicial")
        before = json.loads((self.data / "registro.json").read_text())
        self.assertEqual(before["end"] - before["start"], 15*3600)
        self.assertEqual(before["models"]["neon"], clients.NEON)
        writer = self.start("astra")
        for proc in [writer, *readers]:
            output, _ = proc.communicate(timeout=24)
            self.assertEqual(proc.returncode, 0, output)
            self.assertNotIn("no-mostrar", output)
        self.assertEqual(before, json.loads((self.data / "registro.json").read_text()))
        self.assertTrue((self.data / "CIERRE.md").is_file())
        self.assertTrue((self.data / "astra/cierre.md").is_file())
        self.assertTrue((self.data / "astra/B01-recorrido.md").is_file())
        self.assertEqual((self.project / "servidor/demo.py").read_text(), "avance integrado")
        astra = json.loads((self.h.calls / "codex-1").read_text())
        self.assertIn("workspace-write", astra["args"])
        self.assertIn("programador principal", astra["msg"])
        self.assertEqual(astra["cwd"], str(self.project))
        self.assertIn("Séptima jornada", self.h.run_cli("estado"))
        self.assertIn("base divergente", self.h.run_cli("septima", "--verificar"))
        report = next((self.data / "neon").glob("*.md"))
        header = report.read_text()
        marker = report.with_suffix(f".{int(header.splitlines()[0].split()[-1]):04}.intento")
        original = marker.read_text()
        fingerprint = next(iter(json.loads(original)["files"].values()))
        for path, text in ((report, header), (marker, original)):
            path.write_text(text.replace(fingerprint, "0"*64))
        self.assertIn("Referencias ajenas", self.h.run_cli("septima", "--verificar", ok=False))
        marker.write_text(original)
        report.write_text(header)
        (shop / "cambios.diff").write_text("alterado")
        self.assertIn("Verificación incompleta", self.h.run_cli("septima", "--verificar", ok=False))

    def test_quota_and_reconnection_are_independent(self):
        hold = self.h.root / "codex.wait"
        hold.touch()
        writer = self.start("astra")
        self.h.wait_for(lambda: (self.h.calls / "codex-1").exists())
        before = (self.data / "registro.json").read_bytes()
        (self.h.root / "agy.quota").touch()
        failure = self.h.run_cli("septima", "neon", ok=False)
        self.assertIn("Cuota", failure)
        self.assertNotIn("no-mostrar", failure)
        self.assertIsNone(writer.poll())
        other = self.start("astra")
        self.assertTrue(select.select([other.stdout], [], [], 5)[0])
        self.assertIn("Ya está activo", other.stdout.readline())
        self.h.run_cli("detener")
        writer.communicate(timeout=12)
        other.communicate(timeout=12)
        self.assertFalse((self.h.calls / "codex-2").exists())
        self.h.run_cli("septima", "astra", ok=False)
        hold.unlink()
        self.h.run_cli("septima", "astra", "--reanudar")
        self.assertEqual(before, (self.data / "registro.json").read_bytes())
        self.assertTrue((self.data / "astra/cierre.md").is_file())

    def test_opus_waits_for_published_versions(self):
        script = """
from herramientas import septima as s
from pathlib import Path
manifest = {"files": s.snapshot()}
source = Path("servidor/demo.py")
source.write_text("edición provisional")
assert s.prepare_workshop(1, manifest) is None
assert not s.cuarta.ORIGINAL.exists()
source.write_text("lista")
manifest["files"] = s.snapshot()
assert s.prepare_workshop(1, manifest) == manifest["files"]
source.write_text("otra edición")
(s.cuarta.WORKSPACE / source).write_text("trabajo de Opus")
assert s.prepare_workshop(1, manifest) == manifest["files"]
assert (s.cuarta.WORKSPACE / source).read_text() == "trabajo de Opus"
"""
        subprocess.run([sys.executable, "-B", "-c", script], cwd=self.project,
                       env=self.h.env, timeout=10, check=True)

    def test_failed_sync_preserves_previous_manifest(self):
        self.data.mkdir(parents=True)
        manifest = self.data / "reparto.json"
        jornada.save(manifest, '{"focus":1}')
        with patch.object(jornada.os, "fsync", side_effect=OSError("fallo de disco")):
            with self.assertRaises(OSError):
                jornada.save(manifest, '{"focus":2}')
        self.assertEqual(list(self.data.iterdir()), [manifest])
        self.assertEqual(json.loads(manifest.read_text()), {"focus": 1})

    def test_neon_response(self):
        payload = dict(status="SUCCESS", response="Entrega", usage={"input_tokens": 3, "private": "x"})
        self.assertEqual(clients.decode("neon", json.dumps(payload), "", 0), ("Entrega", {"input_tokens": 3}))
        with self.assertRaises(clients.Retry):
            clients.decode("neon", '{"status":"ERROR"}', "", 0)
        with self.assertRaises(jornada.Halt):
            clients.decode("neon", json.dumps(dict(payload, model="otro")), "", 0)
        for error in ("Your quota has been exhausted", "RESOURCE_EXHAUSTED Your quota will reset in 6 hours"):
            with self.assertRaises(jornada.Halt):
                clients.decode("neon", json.dumps(dict(status="ERROR", error=error)), "", 0)
        with self.assertRaises(clients.Retry):
            clients.decode("neon", "429 Too many requests", "", 1)
