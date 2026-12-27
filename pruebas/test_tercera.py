"""Cuatro terminales, datos y clientes ficticios. Sin red ni cuentas reales."""
from contextlib import chdir
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from herramientas import clientes_tercera as clients, encargos_tercera as work, jornada, qwen


ROOT = Path(__file__).resolve().parents[1]
FAKE = r'''
from pathlib import Path
import json, os, sys, time
tool = Path(__file__).name
root = Path(__file__).parents[1]
msg = sys.stdin.read()
calls = root/'calls'
n = 1+len(list(calls.glob(tool+'-*')))
data = dict(args=sys.argv[1:], cwd=str(Path.cwd()), msg=msg[:200], pid=os.getpid())
(calls / f'{tool}-{n}').write_text(json.dumps(data))
if (root / (tool + '.wait')).exists():
    time.sleep(45)
if (root / (tool + '.quota')).exists():
    print("429 quota exhausted no-mostrar")
    sys.exit(1)
if (root / (tool + '.retry')).exists() and n==1:
    if tool=='codex':
        Path('servidor/demo.py').write_text('avance parcial')
    if tool=='opencode':
        print('{"type": "step_start"}')
        sys.exit(0)
    print('stream disconnected no-mostrar', file=sys.stderr)
    sys.exit(3)
answer='Entrega ficticia'
if tool=='codex' and n==2 and (root/'codex.retry').exists():
    assert Path('servidor/demo.py').read_text()=='avance parcial'
    assert 'RECUPERACIÓN' in msg
    Path('servidor/demo.py').write_text('avance integrado')
if tool=='opencode':
    print(json.dumps(dict(type='step_start')))
    print(json.dumps(dict(type='text',part={'text':answer})))
    print(json.dumps(dict(type='step_finish',part={'reason':'stop','tokens':{'total':12}})))
elif tool=='claude':
    print(json.dumps(dict(subtype='success',modelUsage={'claude-opus-test':{}},result=answer)))
else:
    print(answer)
'''


class ThirdTests(unittest.TestCase):
    def setUp(self):
        workdir = tempfile.TemporaryDirectory()
        self.addCleanup(workdir.cleanup)
        self.root = Path(workdir.name)
        self.project = self.root / "La Horda"
        self.project.mkdir()
        self.data = self.project / work.BASE
        self.calls = self.root / 'calls'
        self.calls.mkdir()
        for item in ('equipo', 'PLAN.txt', 'AGENTS.md'):
            shutil.copy2(ROOT/item, self.project)
        for item in ('herramientas', 'docs/equipo'):
            shutil.copytree(ROOT/item, self.project/item, ignore=shutil.ignore_patterns('__pycache__'))
        (self.project/'herramientas/bloques3.py').write_text(
            'BLOCKS=(("T016", " ".join(f"{i:02}" for i in range(1,29)), "Probar la interfaz",'
            ' ("servidor/demo.py","pruebas/demo.py")),)\n')
        with (self.project/'herramientas/tercera.py').open('a') as f:
            f.write('\nBACKOFF=(0.05,)\nINTERVAL={}\n'
                    'work.READERS={r: a[:1] for r,a in work.READERS.items()}\n')
        for name in ('servidor', 'pruebas'):
            (self.project/name).mkdir()
            (self.project/name/'demo.py').write_text("contenido inicial")
        bins = self.root/'bin'
        bins.mkdir()
        for tool in ('pi','opencode','claude','codex','agy'):
            cmd = bins/tool
            cmd.write_text(f'#!{sys.executable} -B\n'+FAKE)
            cmd.chmod(0o700)
        self.env = dict(HOME=str(self.root), PATH=str(bins))
        ext = self.root/'.pi/agent/npm/node_modules/gentle-pi/extensions/nan-provider.ts'
        ext.parent.mkdir(parents=True)
        ext.touch()
        config = self.root/'.config/opencode/opencode.json'
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({'provider':{'nan':{'npm':qwen.PACKAGE, 'options':{'baseURL':qwen.URL},
                                                         'models':{qwen.NAME:{}}}}}))
        self.procs = []
        self.addCleanup(self.shutdown)

    def shutdown(self):
        if self.data.is_dir():
            (self.data/'detener').touch()
        for proc in self.procs:
            if proc.poll() is None:
                try:
                    proc.communicate(timeout=7)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.communicate()

    def run_cli(self,*args, ok=True):
        proc = subprocess.run([sys.executable,'-B','equipo',*args], cwd=self.project,
                              env=self.env, capture_output=True,text=True,timeout=20)
        self.assertEqual(proc.returncode==0,ok,proc.stdout+proc.stderr)
        return proc.stdout+proc.stderr

    def start(self,role):
        proc = subprocess.Popen([sys.executable,'-B','equipo','tercera',role], cwd=self.project,
                                env=self.env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
        self.procs.append(proc)
        return proc

    def wait_for(self,check):
        for _ in range(300):
            if check():
                return
            time.sleep(.04)
        self.fail('No llegó la señal del proceso simulado')

    def test_preview_does_not_start_clock_and_no_fifth_client(self):
        preview = self.run_cli("tercera","--ver")
        self.assertIn('15 horas',preview)
        for model in clients.MODELS.values():
            self.assertIn(model,preview)
        self.assertNotIn('gemini',preview.lower())
        self.run_cli("tercera","gemini",ok=False)
        self.assertFalse(self.data.exists())
        self.assertFalse(list(self.calls.iterdir()))

    def test_all_four_retry_refresh_and_share_deadline(self):
        for tool in ('codex','pi','claude','opencode'):
            (self.root/(tool+'.retry')).touch()
        readers = [self.start(role) for role in work.READERS]
        self.wait_for(lambda: all(list((self.data/r).glob('*.md')) for r in work.READERS))
        path = self.data/'registro.json'
        before = path.read_bytes()
        meta = json.loads(before)
        self.assertEqual(meta['end']-meta['start'],15*3600)
        self.assertEqual(meta['models'],clients.MODELS)
        out = self.run_cli('tercera','astra')
        self.assertIn('recuperación automática',out)
        for proc in readers:
            log = proc.communicate(timeout=14)[0]
            self.assertEqual(proc.returncode,0,log)
            self.assertNotIn('no-mostrar',log)
        self.assertEqual(before,path.read_bytes())
        self.assertFalse(list(self.calls.glob('agy-*')))
        for role,tool in zip(clients.MODELS,('codex','claude','pi','opencode')):
            called = json.loads((self.calls/(tool+'-1')).read_text())
            self.assertIn(clients.MODELS[role],called['args'])
            if role=='astra':
                self.assertIn('workspace-write',called['args'])
                self.assertIn('model_reasoning_effort="xhigh"',called['args'])
                self.assertEqual(called['cwd'],str(self.project))
            else:
                self.assertNotEqual(called['cwd'],str(self.project))
                self.assertEqual(len(list((self.data/role).glob('*.md'))),2)
        self.assertEqual(len(list((self.data/'astra').glob('*.md'))),4)
        self.assertIn('4 entregas',self.run_cli('estado'))
        self.assertIn('Relevo de cierre',(self.data/'CIERRE.md').read_text())
        self.assertEqual((self.project/'servidor/demo.py').read_text(),'avance integrado')
        previous = set(self.calls.iterdir())
        self.run_cli('tercera','astra')
        self.run_cli('ronda','codex',ok=False)
        self.run_cli('gemini',ok=False)
        self.assertEqual(set(self.calls.iterdir()),previous)

    def test_lost_window_duplicate_observer_and_global_stop(self):
        hold=self.root/'codex.wait'
        hold.touch()
        original=self.start('astra')
        self.wait_for(lambda:(self.calls/'codex-1').exists())
        previous=(self.data/'registro.json').read_bytes()
        original.send_signal(signal.SIGHUP)
        original.communicate(timeout=4)
        self.assertIn('astra     · activo',self.run_cli('estado'))
        observer=self.start('astra')
        time.sleep(.4)
        self.run_cli('detener')
        self.assertIn('Ya está activo',observer.communicate(timeout=7)[0])
        self.assertEqual(len(list(self.calls.iterdir())),1)
        self.assertFalse(list((self.data/'astra').glob("*.md")))
        self.run_cli('tercera','astra',ok=False)
        hold.unlink()
        self.run_cli('tercera','astra','--reanudar')
        self.assertEqual((self.data/'registro.json').read_bytes(),previous)
        self.assertIn('RECUPERACIÓN',json.loads((self.calls/'codex-2').read_text())['msg'])

    def test_quota_is_local_manual_recovery_and_no_new_clock(self):
        quota=self.root/'codex.quota'
        quota.touch()
        out = self.run_cli('tercera','astra',ok=False)
        self.assertNotIn('no-mostrar',out)
        self.assertEqual(len(list(self.calls.iterdir())),1)
        quota.unlink()
        path=self.data/'registro.json'
        meta=json.loads(path.read_text())
        meta['start']-=55000
        meta['end']-=55000
        path.write_text(json.dumps(meta))
        self.run_cli('tercera','astra',ok=False)
        self.assertEqual(len(list(self.calls.iterdir())),1)

    def test_supervisor_loss_stops_orphan_and_recovers_same_step(self):
        hold=self.root/'codex.wait'
        hold.touch()
        proc=self.start('astra')
        self.wait_for(lambda:(self.calls/'codex-1').exists())
        state=json.loads((self.data/'astra/estado.json').read_text())
        os.kill(state['pid'],signal.SIGKILL)
        hold.unlink()
        out=proc.communicate(timeout=13)[0]
        self.assertEqual(proc.returncode,0,out)
        self.assertIn('Recuperando la cola',out)
        self.assertIn('RECUPERACIÓN',json.loads((self.calls/'codex-2').read_text())['msg'])
        self.assertEqual(len(list((self.data/'astra').glob('B01-desarrollo.md'))),1)
        self.assertEqual(len(list((self.data/'astra').glob('B01-desarrollo.*.intento'))),2)

    def test_partial_recovery_and_reserved_close(self):
        hold=self.root/'codex.wait'
        hold.touch()
        proc=self.start('astra')
        self.wait_for(lambda:(self.calls/'codex-1').exists())
        self.run_cli('tercera','astra','--detener')
        proc.communicate(timeout=6)
        hold.unlink()
        path=self.data/'registro.json'
        meta=json.loads(path.read_text())
        meta['start']-=54000-700
        meta['end']-=54000-700
        path.write_text(json.dumps(meta))
        self.run_cli('tercera','astra')
        self.assertIn('Astra · cierre.',json.loads((self.calls/'codex-2').read_text())['msg'])
        self.assertTrue((self.data/'astra/cierre.md').exists())
        self.assertEqual(len(list(self.calls.iterdir())),2)

    def test_invalid_registration_never_replays_work(self):
        self.run_cli('tercera','astra')
        previous=set(self.calls.iterdir())
        record=next((self.data/'astra').glob('*.intento'))
        record.write_text('{}')
        self.run_cli('tercera','astra',ok=False)
        self.assertEqual(previous,set(self.calls.iterdir()))

    def test_stop_during_temporary_failure_preserves_other_agent(self):
        with (self.project/'herramientas/tercera.py').open('a') as helper:
            helper.write('\nBACKOFF=(30,)\n')
        (self.root/'pi.retry').touch()
        (self.root/'claude.wait').touch()
        other = self.start('claude')
        self.wait_for(lambda: (self.calls/'claude-1').exists())
        paused = self.start('deepseek')
        self.wait_for(lambda: any((self.data/'deepseek').glob('*.fallo')))
        self.run_cli('tercera', 'deepseek', '--detener')
        paused.communicate(timeout=6)
        self.assertEqual(len(list(self.calls.glob('pi-*'))), 1)
        self.assertIsNone(other.poll())
        self.assertIn('claude    · activo', self.run_cli('estado'))
        self.run_cli('detener')
        other.communicate(timeout=6)

    def test_recovery_is_limited_to_transient_faults(self):
        for text in ('429 Rate limit reached','502 Bad Gateway','stream disconnected',''):
            with self.assertRaises(clients.Retry):
                clients.decode('astra',text,'',0)
        for text in ('Invalid configuration','Token expired','401 unauthorized','quota exhausted',
                     'Not authenticated', 'No remaining credits', 'No API key found for provider: nan',
                     '429 quota exhausted','Request limit reached','out of credits','access denied'):
            with self.assertRaises(jornada.Halt):
                clients.decode('deepseek',text,'',0)
            with self.assertRaises(jornada.Halt):
                clients.decode('deepseek','',text,1)
        report = 'Error de unidades detectado en P30'
        self.assertEqual(clients.decode('deepseek',report,'',0)[0],report)
        with self.assertRaises(jornada.Halt):
            clients.decode('claude','{"subtype":"success","result":"x","modelUsage":{"sonnet":{}}}','',0)
        with self.assertRaises(jornada.Halt):
            clients.decode('qwen','{"type":"error","error":"insufficient balance"}','',0)
        with self.assertRaises(clients.Retry):
            clients.decode('qwen','{"type":"step_start"}','',0)
        with self.assertRaises(clients.Retry):
            clients.decode('claude','{"subtype":','',0)
        self.assertEqual(clients.decode('deepseek','Informe de errores de cuota en el ensayo','',0)[0],
                         'Informe de errores de cuota en el ensayo')

    def test_incomplete_edit_never_reaches_a_reviewer(self):
        with chdir(self.project):
            name = 'servidor/demo.py'
            digest, content = work.source(name)
            Path(name).write_bytes(b'\xff')
            self.assertIsNone(work.source(name, digest))
            Path(name).write_text(content)
            self.assertEqual(work.source(name, digest), (digest, content))
