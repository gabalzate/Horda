"""Ensayar las doce terminales con el catálogo real y clientes locales de prueba."""
import json
import signal
import shutil
import subprocess
import sys
import time
import unittest

from herramientas.undecima import bloques, clientes, taller, componentes, paralelo
from pruebas import test_tercera
from pruebas.test_octava import FAKE_CONTROL


class PruebaTerminales(unittest.TestCase):
    def setUp(self):
        h = self.h = test_tercera.ThirdTests()
        self.addCleanup(self.finalizar)
        h.setUp()
        self.root = h.project
        self.data = h.data = self.root / taller.BASE
        self.meta = self.data / "registro.json"
        root = test_tercera.ROOT
        for item in ("undecima", "README.md", "piloto", "herramientas/bloques3.py"):
            dst = self.root/item
            dst.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(root/item, dst)
        acuerdos = self.root/taller.ACUERDOS
        acuerdos.parent.mkdir(parents=True, exist_ok=True)
        acuerdos.write_text("Acuerdos de ensayo")
        paths = {p for jobs in bloques.JOBS.values() for _,_,files in jobs for p in files}
        paths.update("docs/tareas/"+f+".md" for t in bloques.TASKS.values() for f in t["fichas"].split())
        for item in paths - bloques.NEW:
            dst = self.root/item
            dst.parent.mkdir(parents=True,exist_ok=True)
            dst.write_text("valor = 1\n")
        for file, changes in (
                ("recursos8", FAKE_CONTROL),
                ("undecima/turnos", "INTERVAL=dict.fromkeys(NAN,0)"),
                ("undecima/supervisor", """STEP=.025
REST=.07
PULSE=.05
def offline(name,args):
    if name in ('socket.connect','socket.getaddrinfo'):
        raise AssertionError('Se intentó usar la red')
sys.addaudithook(offline)
""")):
            with (self.root/"herramientas"/(file+".py")).open('a') as output:
                output.write("\n"+changes+"\n")
        for cli in ("codex","pi","claude","opencode"):
            path=h.root/"bin"/cli
            path.write_text(path.read_text().replace("answer='Entrega ficticia'", r'''
answer = "Entrega ficticia"
assert "NAN_API_KEY" not in os.environ
assert Path(os.environ["TMPDIR"]).name.startswith("11-")
if "Astra 2 · revisión técnica" in msg:
    assert not list(Path.cwd().iterdir()) and "read-only" in sys.argv
    data=json.loads(msg.splitlines()[-1])
    answer=json.dumps({k:dict(archivo=next(iter(v['archivos'])),motivo='Motivo de la comprobación',comprobacion='Comprobar la versión vigente') for k,v in data.items()})
elif msg.startswith("La Horda · Astra 3 ·"):
    assert not Path("PLAN.txt").exists()
else:
    import re
    role=msg.split(' · ')[2]
    (calls/role).touch()
    if role=='astra-1':
        assert tool=='codex'
        time.sleep(.24)
        answer+=''.join('\nACEPTO '+job+' original ficticio comprobado' for job in
                        re.findall(r'(?m)^([A-Za-z0-9-]+) · relevos-locales/',msg))
    elif role in ('astra-2','astra-3','deepseek','qwen4'):
        assert not list(Path.cwd().iterdir())
        if tool=='codex':
            assert 'read-only' in sys.argv
    else:
        assert not Path("PLAN.txt").exists()
        name=next(Path("pruebas").glob("*.py"))
        if tool=='claude':
            name.write_text("valor = 2\n")
        else:
            answer=json.dumps({"resumen":"Caso ficticio","ediciones":[
                {"archivo":str(name),"antes":"valor = 1" if name.read_text().strip() else "","despues":"valor = 2"}]})
'''))

    def finalizar(self):
        self.h.shutdown()
        for proc in self.h.procs:
            if proc.stdout and not proc.stdout.closed:
                proc.stdout.close()
        self.h.doCleanups()

    def cmd(self,*args,fail=False):
        p=subprocess.run([sys.executable,'-B','undecima',*args],cwd=self.root,env=self.h.env,
                         capture_output=True,text=True,timeout=18)
        self.assertEqual(bool(p.returncode),fail,p.stdout+p.stderr)
        return p.stdout+p.stderr

    def launch(self,*args):
        p=subprocess.Popen([sys.executable,'-B','undecima',*args],cwd=self.root,env=self.h.env,
                           stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
        self.h.procs.append(p)
        return p

    def wait_for(self,condition,timeout=26):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            if self.meta.exists():
                m=json.loads(self.meta.read_text())
                if condition(m):
                    return m
            time.sleep(.08)
        logs=[str(p.parent.name)+': '+p.read_text(errors='replace')[-400:]
              for p in self.data.glob('*/*.log') if p.stat().st_size]
        self.fail('Estado no alcanzado '+str(logs))

    def stop(self):
        self.cmd('--detener')
        for p in self.h.procs:
            p.communicate(timeout=12)

    def test_terminales_y_plazo(self):
        for opt in ('--ver','--estado','--verificar','--nan','--comprobar'):
            self.cmd(opt)
        self.cmd('astra-2',fail=True)
        self.assertFalse(self.meta.exists())
        self.launch('astra-1')
        start=self.wait_for(lambda m:'J04' in m["done"])
        self.assertEqual(start["end"],start["start"]+43200)
        self.assertIn('PLAZO COMPARTIDO ACTIVO',(self.data/'astra-1/actividad.log').read_text())
        observer=self.launch('astra-1')
        self.assertIn("Ctrl+C",observer.stdout.readline()+observer.stdout.readline())
        observer.send_signal(signal.SIGINT)
        observer.communicate(timeout=8)
        self.assertFalse((self.data/'astra-1/detener').exists())
        for role in clientes.ROLES[1:]:
            self.launch(role)
        m=self.wait_for(lambda m:'J38' in m["done"])
        self.assertFalse(m["omitted"])
        self.assertEqual({v["role"] for v in m["done"].values()},set(clientes.ROLES))
        self.assertTrue(all((self.h.calls/r).exists() for r in clientes.ROLES))
        for job,entry in m['done'].items():
            if job in bloques.TASKS or job in paralelo.PARTES:
                deps = set(paralelo.dependencias(job)) - set(bloques.PREPARATION)
                for dep in deps:
                    self.assertTrue(paralelo.cumplida(m, dep), (job, dep))
                    keys = [dep] if dep in m['done'] else [p for p,*_ in componentes.PARTES[dep]]
                    for key in keys:
                        self.assertLessEqual(m["done"][key]["time"],entry["time"])
                        if m["done"][key]["role"] in taller.LIMITED:
                            decision = m["decisions"][key]
                            self.assertEqual(decision["state"], "ACEPTO")
                            self.assertLessEqual(m["done"][decision["job"]]["time"],entry["time"])
        self.assertIn('/5 de NaN',self.cmd('--verificar'))
        self.stop()
        self.cmd('astra-1',fail=True)
        self.launch('astra-1','--reanudar')
        self.wait_for(lambda m: not (self.data/'detener').exists())
        self.stop()
        self.assertEqual(json.loads(self.meta.read_text())['end'],start['end'])
        next(self.data.glob('opus/*/cambios.diff')).write_text("alterado")
        self.assertIn("modificada",self.cmd('--verificar',fail=True))

    def test_recuperar_interrupcion(self):
        # Solo el supervisor ficticio se detiene, antes de crear el cliente.
        path=self.root/"herramientas/undecima/supervisor.py"
        with path.open("a") as out:
            out.write("""
normal = execute
def execute(role,ticket,meta,descriptors):
    mark=BASE/"primera"
    if not mark.exists():
        mark.write_text(str(meta["end"]))
        os.kill(os.getpid(),signal.SIGKILL)
    return normal(role,ticket,meta,descriptors)
""")
        self.launch("astra-1")
        data=self.wait_for(lambda m:"J04" in m["done"])
        self.assertEqual(data["attempts"]["J04"],2)
        self.assertEqual(data["end"],float((self.data/"primera").read_text()))
        self.assertEqual(len(list(self.h.calls.glob('codex-*'))),1)
        self.stop()
