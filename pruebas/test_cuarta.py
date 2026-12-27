"""Jornada de 90 minutos en una copia desechable con proveedores ficticios."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

from herramientas import cuarta as plan
from pruebas import test_tercera as fixture


class FourthTests(unittest.TestCase):
    def setUp(self):
        harness = fixture.ThirdTests()
        self.addCleanup(harness.doCleanups)
        harness.setUp()
        self.h = harness
        self.project = harness.project
        harness.data = self.data = self.project / plan.BASE
        shutil.copy2(fixture.ROOT / 'herramientas/bloques3.py', self.project / 'herramientas')
        for files in plan.TARGETS.values():
            for path in files:
                file = self.project / path
                file.parent.mkdir(parents=True,exist_ok=True)
                file.write_text('base ficticia\n')
        self.first = plan.EDIT[0]
        # Mantener idénticos los seis archivos de Opus. Reducir solo el número de lecturas.
        with (self.project/'herramientas/cuarta.py').open('a') as module:
            module.write('\nTARGETS = {21: TARGETS[21][:2], 24: EDIT}\n')
        cli = harness.root/'bin/claude'
        cli.write_text(cli.read_text().replace("answer='Entrega ficticia'",f"""
if '--restricted' in sys.argv and not (root/'noedit').exists():
    assert '--permission-mode' in sys.argv and 'acceptEdits' in sys.argv
    assert sys.argv[sys.argv.index('--tools')+1]=='Read,Edit,Write'
    assert not (Path.cwd()/'PLAN.txt').exists()
    Path({self.first!r}).write_text('propuesta en la copia\\n')
    if (root/'extra').exists():
        Path('otra.txt').write_text('fuera de alcance')
answer='Entrega ficticia'
"""))

    def test_90_minutes_opus_edits_isolated_astra_receives_diff(self):
        h = self.h
        self.assertIn("90 minutos",h.run_cli("cuarta","--ver"))
        self.assertFalse(self.data.exists())
        self.assertFalse(list(h.calls.iterdir()))
        (h.root/'claude.retry').touch()
        readers = []
        for r in ('claude','deepseek','qwen'):
            # Usar el observador real con la orden de esta jornada.
            p = subprocess.Popen([sys.executable,'-B','equipo','cuarta',r],cwd=self.project,
                                 env=h.env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
            readers.append(p)
            h.procs.append(p)
        h.wait_for(lambda:(self.data/'claude/B24-codigo.md').exists())
        self.assertIn('base vigente',h.run_cli('cuarta','--cambios'))
        meta=json.loads((self.data/'registro.json').read_text())
        self.assertEqual(meta['end']-meta['start'],5400)
        self.assertEqual((self.project/self.first).read_text(),'base ficticia\n')
        self.assertIn('+propuesta en la copia',(self.data/'propuesta-opus.diff').read_text())
        self.assertEqual(Path(json.loads((h.calls/'claude-2').read_text())['cwd']),self.data/'taller-opus')
        self.assertIn('Cuarta jornada',h.run_cli('estado'))
        h.run_cli('cuarta','astra')
        for proc in readers:
            log=proc.communicate(timeout=15)[0]
            self.assertEqual(proc.returncode,0,log)
        self.assertTrue((self.data/'astra/B24-integracion.md').exists())
        self.assertTrue((self.data/'astra/cierre.md').exists())
        self.assertIn('propuesta-opus.diff',(self.data/'CIERRE.md').read_text())
        (self.project/self.first).write_text('edición concurrente')
        self.assertIn('divergencia',h.run_cli('cuarta','--cambios'))
        (self.data/'propuesta-opus.diff').write_text('inconsistente')
        h.run_cli('cuarta','--cambios',ok=False)
        self.assertEqual((self.project/self.first).read_text(),'edición concurrente')
        self.assertEqual(meta,json.loads((self.data/'registro.json').read_text()))

    def test_no_permission_to_publish_extra_files(self):
        (self.h.root/'extra').touch()
        self.h.run_cli('cuarta','claude',ok=False)
        self.assertFalse((self.data/'propuesta-opus.diff').exists())
        self.assertEqual((self.project/self.first).read_text(),'base ficticia\n')

    def test_no_edits_never_count_as_code(self):
        (self.h.root/'noedit').touch()
        self.h.run_cli('cuarta','claude',ok=False)
        self.assertFalse((self.data/'claude/B24-codigo.md').exists())
        self.assertEqual(len(list(self.h.calls.glob('claude-*'))),2)
        self.h.run_cli('detener')
        self.h.run_cli('cuarta','astra',ok=False)
        self.assertFalse((self.h.calls/'codex-1').exists())
