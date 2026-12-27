"""Ensayo de doce terminales en un proyecto desechable, sin modelos ni red."""
from pathlib import Path
import json
import shutil
import subprocess
import sys
import time
import unittest

from herramientas import recursos8
from herramientas.decima import clientes, turnos
from pruebas import test_tercera
from pruebas.test_octava import FAKE_CONTROL

GIB = recursos8.GiB


def sample(percent=45):
    data = dict(used_pct=percent, total=16*GIB, available=16*GIB*(100-percent)//100,
                pressure=0, group_pressure=0, current=0, high=4*GIB, max=5*GIB,
                tmp_free=5*GIB, disk_free=30*GIB, tmp_inodes=50000, disk_inodes=50000,
                reason='', calm=True)
    data['action'] = recursos8.action(data)
    return data


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.meta = dict(peak={}, queue={}, cooldown=0, last={}, next_start=0)

    def limit(self, now, role, running, data, lead_ready=0):
        self.meta['queue'] = {r: {} for r in running}
        return turnos.admit(self.meta, role, now, {r:{} for r in running}, data,
                            tick=now, lead_ready=lead_ready)

    def test_limits(self):
        a, *others = clientes.NAN
        self.assertEqual(len(others), 5)
        self.assertFalse(self.limit(100, a, others[:-1]+[clientes.LEAD], sample()))
        self.assertIn('Cinco', self.limit(100, a, others, sample()))
        self.assertIn('Seis', self.limit(100, clientes.CLAUDE[0], others+[clientes.LEAD], sample()))
        self.assertIn('Astra', self.limit(100, clientes.CLAUDE[0], others, sample(), 1050*turnos.MIB))
        self.assertNotEqual(turnos.PROFILE[a], 'opus')
        self.assertFalse(self.limit(100, clientes.LEAD, others, sample()))
        self.assertEqual(len(set(clientes.ROLES)),12)
        self.assertEqual([r for r in clientes.ROLES if clientes.EXECUTABLES[r]=='codex'], [clientes.LEAD, clientes.REVIEWER, clientes.INTEGRATOR])

    def test_pressure_and_recovery(self):
        for pct,action in ((80,'wait'), (85,'reduce'), (90,'stop'), (95,'stop')):
            s = sample(pct)
            self.assertEqual(s['action'], action)
            self.assertTrue(self.limit(100, 'kimi', [], s))
        self.assertIn('estabilidad', self.limit(219, 'kimi', [], sample()))
        self.assertFalse(self.limit(220, 'kimi', [], sample()))
        s = sample()
        s['current'] = s['high'] - 100*turnos.MIB
        self.assertIn('memoria', self.limit(221, 'kimi', [], s))
        for name,minimum in [('tmp_free',2*GIB),('disk_free',20*GIB)]:
            s = sample()
            s[name] = minimum-1
            self.assertEqual(recursos8.action(s),'stop')

    def test_reserved_work(self):
        meta = dict(self.meta,start=100,end=100+turnos.DURATION,done={},omitted={},seen={},decisions={})
        for left,key in ((7200,'Z01'),(3600,'Z02'),(1200,'Z03')):
            t = meta['end'] - left
            self.assertEqual(turnos.choose(meta, clientes.LEAD,t,set())[0]['job'],key)
            for name in clientes.ROLES[1:]:
                self.assertIsNone(turnos.choose(meta,name,t,set())[0])
        self.assertIsNone(turnos.choose(meta,clientes.LEAD,meta['end'],set())[0])

    def test_failure(self):
        self.meta.update(queue={'kimi':dict(tries=1,job='G01')},omitted={},retry_at={})
        self.assertEqual(turnos.retry(self.meta,'kimi',100,'Límite temporal del proveedor'),20)
        self.assertEqual(self.meta['cooldown'],120)
        self.meta['cooldown']=400
        self.meta['queue']['qwen4']=dict(tries=1,job='lectura')
        turnos.retry(self.meta,'qwen4',110,'Límite temporal del proveedor')
        self.assertEqual(self.meta['cooldown'],400)
        self.meta['queue']['kimi']['tries']=5
        turnos.retry(self.meta,'kimi',120,'fin de llamada')
        self.assertIn('G01', self.meta['omitted'])
        self.assertNotIn('kimi', self.meta['queue'])


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.h = test_tercera.ThirdTests()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.root = self.h.project
        self.data = self.h.data = self.root/'relevos-locales/ronda-10'
        self.meta = self.data/'registro.json'
        shutil.copy2(test_tercera.ROOT/'decima',self.root)
        (self.root/'herramientas/bloques3.py').write_bytes(
            (test_tercera.ROOT/'herramientas/bloques3.py').read_bytes())
        for path in ('README.md','piloto','docs/equipo/decima.md','relevos-locales/revision-08/REVISION.md'):
            p=self.root/path
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_text('Prueba')
        jobs={}
        for i,r in enumerate((clientes.LEAD,*clientes.CLAUDE,*clientes.EDITORS)):
            path=f'pruebas/demo{i}.py'
            (self.root/path).write_text('valor = 1\n')
            jobs[r]=[(f'B{i:02d}','Caso de ensayo',(path,))]
        base = self.root/'herramientas/decima'
        (base/'bloques.py').write_text('def validate(root): pass\nJOBS='+repr(jobs)+'\n')
        for path, change in [
            (self.root/'herramientas/recursos8.py',FAKE_CONTROL),
            (base/'turnos.py','INTERVAL=dict.fromkeys(NAN,0)'),
            (base/'supervisor.py',"""STEP=.03
REST=.06
PULSE=.05
def offline(name,args):
    if name in ('socket.connect','socket.getaddrinfo'):
        raise AssertionError('Se intentó usar la red')
sys.addaudithook(offline)
""")]:
            with path.open('a') as f:
                f.write('\n'+change+'\n')
        for cli in ('codex','pi','opencode','claude'):
            cmd=self.h.root/'bin'/cli
            cmd.write_text(cmd.read_text().replace("answer='Entrega ficticia'", """
answer='Entrega ficticia'
assert 'NAN_API_KEY' not in os.environ
assert Path(os.environ['TMPDIR']).name.startswith('10-')
role='astra-3' if msg.startswith('La Horda · Astra 3 ·') else 'astra-2' if 'Astra 2 · revisión técnica' in msg else msg.split(' · ')[2]
(calls/role).touch()
if role=='astra-2':
    assert tool=='codex' and 'read-only' in sys.argv and not list(Path.cwd().iterdir())
    data=json.loads(msg.splitlines()[-1])
    answer=json.dumps({k:dict(archivo=next(iter(v['archivos'])),motivo='Motivo de la comprobación',comprobacion='Comprobar la versión vigente') for k,v in data.items()})
elif role=='astra-3':
    assert tool=='codex' and 'workspace-write' in sys.argv
    assert not Path('PLAN.txt').exists()
    for f in Path('pruebas').glob('demo*.py'):
        f.write_text('valor = 2\\n')
elif tool=='codex':
    assert role=='astra-1'
    if "astra-3/U" in msg and "cambios.diff" in msg: (calls/"recibido-por-astra-1").touch()
    time.sleep(1.25)
    import re
    answer+=''.join('\\nDESCARTO '+job+' ejemplo de prueba' for job in
                    re.findall(r'(?m)^([A-Za-z0-9-]+) · relevos-locales/',msg))
elif role in ('deepseek','qwen4'):
    assert not Path('pruebas').exists()
else:
    file,=Path('pruebas').glob('demo*.py')
    assert not Path('PLAN.txt').exists()
    if tool=='claude':
        file.write_text('valor = 2\\n')
    else:
        answer=json.dumps({'resumen':'Ensayo','ediciones':[
            {'archivo':str(file),'antes':'valor = 1','despues':'valor = 2'}]})
"""))

    def cmd(self,*args,fail=False):
        p=subprocess.run([sys.executable,'-B','decima',*args],cwd=self.root,env=self.h.env,
                         capture_output=True,text=True,timeout=10)
        self.assertEqual(bool(p.returncode), fail, p.stdout+p.stderr)
        return p.stdout+p.stderr

    def launch(self,name,*args):
        p=subprocess.Popen([sys.executable,'-B','decima',name,*args],cwd=self.root,env=self.h.env,
                           stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
        self.h.procs.append(p)
        return p

    def wait_for(self,condition,timeout=16):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            if self.meta.exists() and condition(json.loads(self.meta.read_text())):
                return
            time.sleep(.08)
        messages=[str(p.parent.name)+': '+p.read_text(errors='replace')[-280:]
                  for p in self.data.glob('*/*.log') if p.stat().st_size]
        self.fail('No llegó al estado previsto '+str(messages))

    def test_twelve_queues(self):
        for option in ('--ver','--verificar','--comprobar','--nan','--estado'):
            self.cmd(option)
        self.assertFalse(self.meta.exists())
        self.cmd('astra-2',fail=True)
        self.cmd('kimi',fail=True)
        self.launch(clientes.LEAD)
        self.wait_for(lambda m: 'B00' in m['done'])
        for name in clientes.ROLES[1:]:
            self.launch(name)
        self.wait_for(lambda m: {e['role'] for e in m['done'].values()}==set(clientes.ROLES)-{clientes.REVIEWER,clientes.INTEGRATOR}
                      and len(m["decisions"])>=7 and m["reviews"] and m["integrations"])
        self.assertTrue((self.h.calls/"recibido-por-astra-1").exists())
        info=self.cmd('--verificar')
        self.assertIn('entregas comprobadas',info)
        self.assertIn('/5 de NaN',info)
        self.assertEqual(len([p for p in self.data.glob('*/*/cambios.diff') if p.stat().st_size and p.parent.parent.name!='astra-3']),7)
        for path in (self.root/'pruebas').glob('demo[0-9].py'):
            self.assertEqual(path.read_text(),'valor = 1\n')
        self.cmd('--detener')
        for p in self.h.procs:
            p.communicate(timeout=12)
        previous=json.loads(self.meta.read_text())['end']
        self.cmd('astra-1',fail=True)
        p=self.launch('astra-1','--reanudar')
        self.wait_for(lambda m: not (self.data/'detener').exists())
        self.cmd('--detener')
        p.communicate(timeout=12)
        self.assertEqual(json.loads(self.meta.read_text())['end'],previous)
        changed=next(self.data.glob('opus/*/cambios.diff'))
        changed.write_text('modificado')
        self.assertIn('modificada',self.cmd('--verificar',fail=True))

    def test_continuar_tras_encargo_grande(self):
        # Crecimiento posterior a la aprobación de la lista de tareas.
        config = self.root/'herramientas/decima/bloques.py'
        large = 'pruebas/crecido.py'
        (self.root/large).write_text('#'+'a'*150000)
        for role, job in [('kimi', 'G98'),('deepseek-datos','D98')]:
            with config.open('a') as stream:
                stream.write(f"JOBS[{role!r}].insert(0,({job!r}, 'Caso que creció', ({large!r},)))\n")
        self.launch('astra-1')
        self.wait_for(lambda m: 'B00' in m['done'])
        for role in ('kimi','deepseek-datos'):
            self.launch(role)
        self.wait_for(lambda m: {'B05','B07'} <= m['done'].keys())
        meta = json.loads(self.meta.read_text())
        for job in ('D98','G98'):
            self.assertIn('150001 bytes superan 150000',meta['omitted'][job])
            self.assertEqual(meta['attempts'][job],1)
            self.assertNotIn(job,meta['done'])
        self.cmd('--detener')
        for process in self.h.procs:
            process.communicate(timeout=10)
