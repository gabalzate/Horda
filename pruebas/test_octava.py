"""Nueve terminales de la octava jornada con procesos ficticios y datos desechables."""
from contextlib import contextmanager
import fcntl
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from herramientas import bloques8, jornada, octava, taller8, turnos8
from pruebas import test_tercera as fixture
from pruebas import temporal8

FAKE_CONTROL = """
def enter(root, argv): return None
def check_descendants(scope): assert scope == "simulado"
def sample(root):
    return dict(scope="simulado", total=12*GiB, available=7*GiB, used_pct=42, pressure=0, group_pressure=0,
        scope_current=10*MiB, scope_peak=12*MiB, current=100*MiB, peak=120*MiB, oom_kill=0,
        high=4*GiB, max=5*GiB, tmp_free=4*GiB, disk_free=70*GiB, disk_inodes=None,
        tmp_inodes=100000, action="run", reason="", calm=True)
def probe(root): return 'simulado'
"""


class RutasTests(unittest.TestCase):
    def test_publicacion_simultanea_de_estado(self):
        with tempfile.TemporaryDirectory() as d, patch.object(octava, "BASE", Path(d) / "ronda-08"):
            estado = octava.BASE / "astra-1/estado.json"
            estado.parent.mkdir(parents=True)
            estado.touch()
            lstat = Path.lstat
            lecturas = []

            def leer(path):
                info = lstat(path)
                if path == estado:
                    lecturas.append(path)
                    if len(lecturas) == 1:
                        return SimpleNamespace(st_mode=info.st_mode, st_nlink=0)
                return info

            with patch.object(Path, "lstat", leer):
                octava.paths()
            self.assertEqual(len(lecturas), 2)

    def test_se_conservan_los_controles_del_relevo(self):
        with tempfile.TemporaryDirectory() as d, patch.object(octava, "BASE", Path(d) / "ronda-08"):
            carpeta = octava.BASE / "astra-1"
            carpeta.mkdir(parents=True)
            for nombre in (".relevo.lock", "relevo.log", "estado.json"):
                with self.subTest(archivo=nombre):
                    ruta = carpeta / nombre
                    ruta.symlink_to("ausente")
                    with self.assertRaises(jornada.Halt):
                        octava.paths()
                    ruta.unlink()

    def test_cierre_libera_los_bloqueos_dentro_del_control_final(self):
        """Si otro supervisor entra en el control tras el balance, ya no ve este rol activo."""
        with tempfile.TemporaryDirectory() as d:
            base = Path(d) / "ronda-08"
            (base / "deepseek").mkdir(parents=True)
            meta_path = base / "registro.json"
            meta_path.write_text("{}")
            comun = base / "comun.lock"
            propio = base / "deepseek/.activo.lock"
            meta = dict(start=0, end=time.time() + 3600, done={})
            eventos, libres = [], []
            real = octava.ronda.coordinator

            def coordinator(path=None, mode=fcntl.LOCK_EX):
                return real(path or comun, mode)

            def libre(path):
                with open(path, "r+") as f:
                    try:
                        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        return False
                    fcntl.flock(f, fcntl.LOCK_UN)
                    return True

            @contextmanager
            def control():
                eventos.append("control")
                yield
                if "balance" in eventos:
                    libres.append((libre(comun), libre(propio)))
                eventos.append("fin")

            with patch.object(octava, "BASE", base), patch.object(octava, "META", meta_path), \
                    patch.object(octava, "STOP", base / "detener"), patch.object(octava, "PERIOD", None), \
                    patch.object(octava.signal, "signal"), \
                    patch.object(octava.recursos8, "sample", return_value=dict(action="run")), \
                    patch.object(octava.ronda, "control", control), \
                    patch.object(octava.ronda, "coordinator", coordinator), \
                    patch.object(octava.ronda, "read", return_value=meta), \
                    patch.object(octava.turnos8, "validate"), \
                    patch.multiple(octava, paths=lambda: None, live=lambda role: False,
                                   active=lambda: set(), restore_attempt=lambda *a: None,
                                   note=lambda *a, **k: None, clean_tmp=lambda role: None,
                                   loop=lambda *a: None, release=lambda role: 0,
                                   balance=lambda m: eventos.append("balance")):
                self.assertEqual(octava.supervise("deepseek", False), 0)
            self.assertEqual(eventos, ["control", "fin", "control", "balance", "fin"])
            self.assertEqual(libres, [(True, True)])


class EighthTests(unittest.TestCase):
    def setUp(self):
        self.h = fixture.ThirdTests()
        self.addCleanup(self.close)
        self.h.setUp()
        self.project = self.h.project
        (self.project/"herramientas/bloques3.py").write_bytes((fixture.ROOT/"herramientas/bloques3.py").read_bytes())
        self.data = self.h.data = self.project/taller8.BASE
        self.register = self.data/"registro.json"
        for name in ("README.md", "piloto", str(taller8.ACUERDOS), str(taller8.ACUERDOS.with_name("REVISION.md")),
                     "docs/protocolo/catalogo.json"):
            p = self.project/name
            p.parent.mkdir(exist_ok=True, parents=True)
            p.write_text("Ejemplo")
        for n in range(1,7):
            (self.project/f"servidor/demo{n}.py").write_text("original\n")
        (self.project/"pruebas").mkdir(exist_ok=True)
        (self.project/"pruebas/demo.py").write_text("valor = 1\n")
        jobs = {r:[(f"B{n}",f"Objetivo {n}",(f"servidor/demo{n}.py",))]
                for n,r in enumerate(bloques8.JOBS,1) if r != "qwen4-max"}
        jobs["qwen4-max"] = [("M01","Prueba de Max",("pruebas/demo.py",))]
        (self.project/"herramientas/bloques8.py").write_text(
            "def validate(root): pass\nJOBS="+repr(jobs)+"\n")
        for module,addition in (
            ("recursos8",FAKE_CONTROL),
            ("turnos8","COOLDOWN = dict.fromkeys(NAN,0)\n"
             "_real = retry\ndef retry(m,r,t,c):\n _real(m,r,t,c)\n m['retry_at'][r]=0\n return .1"),
            ("octava","STEP = 0.05\nREST = 0.07\nPULSE = .05\n"
             "if 'ANTERIOR' in os.environ: POLICY = 'anterior'\n"
             "def sin_red(event, args):\n"
             " if event in ('socket.connect', 'socket.getaddrinfo'): raise AssertionError('Consulta externa')\n"
             "sys.addaudithook(sin_red)\n"
             "if '--supervisor' in sys.argv: assert 'NAN_API_KEY' not in os.environ")):
            with (self.project/f"herramientas/{module}.py").open("a") as f:
                f.write("\n"+addition+"\n")
        engine = self.project/"herramientas/turnos8.py"
        engine.write_text(engine.read_text().replace('meta["start"]+75','meta["start"]+0.05'))
        for name in ("codex","claude","opencode","pi"):
            tool = self.h.root/"bin"/name
            tool.write_text(tool.read_text().replace("answer='Entrega ficticia'", """
answer = 'Entrega ficticia'
assert 'NAN_API_KEY' not in os.environ
assert Path(os.environ['TMPDIR']).parent.name == '.tmp08'
if tool=='opencode' and 'nan/qwen4-max' in sys.argv:
    assert 'programación · M01' in msg and 'valor = 1' in msg
    assert Path('pruebas/demo.py').is_file() and not Path('PLAN.txt').exists()
    answer = json.dumps({'resumen':'Cambio ficticio','ediciones':[
        {'archivo':'pruebas/demo.py','antes':'valor = 1','despues':'valor = 2'}]})
if tool in ('codex','claude'):
    import re
    leaf=re.search(r'servidor/demo([1-6]).py',msg)[1]
    if tool=='codex':
        assert Path('docs/protocolo/catalogo.json').exists()
    else:
        assert not Path('PLAN.txt').exists()
    Path('servidor/demo'+leaf+'.py').write_text('cambio '+leaf)
if tool=='codex' and 'astra-1' in msg:
    answer += '\\\\nNo se aceptan informes no comprobados'
"""))
        self.launchers=[]

    def close(self):
        self.h.doCleanups()
        for proc in self.launchers:
            proc.stdout.close()

    def start(self,role,*opts):
        proc = subprocess.Popen([sys.executable,"-B","equipo","octava",role,*opts],cwd=self.project,
                                env=self.h.env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
        self.h.procs.append(proc)
        self.launchers.append(proc)
        return proc

    def meta(self):
        return json.loads(self.register.read_text()) if self.register.is_file() else {}

    def wait(self, check):
        for _ in range(300):
            if check():
                return
            time.sleep(.05)
        self.fail(str([(str(f),f.read_text()[-400:]) for f in self.data.glob("*/*.log")]))

    def test_nan_inspects_only_local_clients(self):
        out = self.h.run_cli("octava", "--nan")
        for model in ("nan/deepseek-v4-flash", "nan/qwen4-35b-a3b", "nan/qwen4-max"):
            self.assertIn(model, out)
        self.assertEqual(out.count("instalado"), 3)
        self.assertIn("sin consultar", out)
        self.assertFalse(self.register.exists())
        self.assertFalse(any(self.h.calls.iterdir()))
        (self.h.root/"bin"/"pi").unlink()
        self.h.env["NAN_API_KEY"] = "dato-ficticio"
        out = self.h.run_cli("octava", "--nan", ok=False)
        self.assertIn("Falta pi", out)
        self.assertEqual(out.count("instalado"), 2)
        self.assertNotIn("dato-ficticio", out)
        self.assertFalse(self.register.exists())

    def test_nine_windows_and_isolation(self):
        self.assertNotIn("NAN_API_KEY", self.h.env)
        self.assertIn("sin iniciar", self.h.run_cli("octava","--ver"))
        self.h.run_cli("octava","--comprobar")
        self.h.run_cli("octava","neon",ok=False)
        self.h.run_cli("octava","qwen36",ok=False)
        self.h.run_cli("octava","deepseek",ok=False)
        self.assertFalse(self.register.exists())
        self.start("astra-1")
        self.wait(lambda: "B1" in self.meta().get("done",{}))
        for role in turnos8.ROLES[1:]:
            self.start(role)
        self.wait(lambda: {e["role"] for e in self.meta()["done"].values()}==set(turnos8.ROLES))
        self.assertIn("comprobadas",self.h.run_cli("octava","--verificar"))
        self.h.run_cli("detener")
        for proc in self.launchers:
            result=proc.communicate(timeout=12)[0]
            self.assertEqual(proc.returncode,0,result)
        self.assertIn("Pausa global",self.h.run_cli("estado"))
        for n in range(1,7):
            self.assertEqual((self.project/f"servidor/demo{n}.py").read_text(),
                             "cambio 1" if n==1 else "original\n")
        self.assertIn("cambio 2",(self.data/"astra-2/B2/cambios.diff").read_text())
        patch_path = self.data/"qwen4-max/M01/cambios.diff"
        self.assertIn("+valor = 2",patch_path.read_text())
        self.assertIn(patch_path.read_text(),(patch_path.parent/"informe.md").read_text())
        self.assertEqual((self.project/"pruebas/demo.py").read_text(),"valor = 1\n")
        original = patch_path.read_bytes()
        patch_path.write_text("manipulado")
        self.assertIn("modificada",self.h.run_cli("octava","--verificar",ok=False))
        patch_path.write_bytes(original)
        self.assertFalse(any((self.h.root/".cache/.tmp08").iterdir()))
        self.assertTrue((self.data/"CIERRE.md").is_file())
        (self.data/"astra-2/B2/cambios.diff").write_text("manipulado")
        self.assertIn("modificada",self.h.run_cli("octava","--verificar",ok=False))

    def test_quota_only_stops_one_and_global_stop_preserves_time(self):
        self.h.env["NAN_API_KEY"] = "dato-ficticio"
        self.start("astra-1")
        self.wait(lambda: "B1" in self.meta().get("done",{}))
        end=self.meta()['end']
        (self.h.root/"pi.quota").touch()
        proc=self.start("deepseek")
        out=proc.communicate(timeout=12)[0]
        self.assertNotEqual(proc.returncode,0,out)
        self.assertIn("Cuota",out)
        self.assertNotIn("no-mostrar",out)
        self.assertFalse((self.data/"detener").exists())
        self.h.run_cli("octava","--detener")
        self.launchers[0].communicate(timeout=12)
        self.h.run_cli("octava","astra-1",ok=False)
        self.start("astra-1","--reanudar")
        self.wait(lambda: not (self.data/"detener").exists())
        self.assertEqual(end,self.meta()["end"])

    def test_interrupted_copy_is_reused(self):
        self.start("astra-1")
        self.wait(lambda:"B1" in self.meta().get("done",{}))
        (self.h.root/"codex.wait").touch()
        proc=self.start("astra-2")
        work=self.data/"astra-2/B2/copia"
        self.wait(lambda:(work/"PLAN.txt").exists() and (self.data/"astra-2/B2/base.json").exists())
        (work/"servidor/demo2.py").write_text("avance interrumpido")
        self.h.run_cli("octava","astra-2","--detener")
        proc.communicate(timeout=12)
        self.assertEqual((work/"servidor/demo2.py").read_text(),"avance interrumpido")
        (self.h.root/"codex.wait").unlink()
        self.start("astra-2")
        self.wait(lambda:"B2" in self.meta()["done"])
        self.assertEqual(self.meta()["attempts"]["B2"],2)

    def test_update_waits_for_one_delivery_and_preserves_deadline(self):
        tool = self.h.root/"bin/codex"
        tool.write_text(tool.read_text().replace("time.sleep(45)",
            "while (root / 'codex.wait').exists(): time.sleep(.05)"))
        hold = self.h.root/"codex.wait"
        hold.touch()
        self.h.env["ANTERIOR"]="1"
        old = self.start("astra-1")
        del self.h.env["ANTERIOR"]
        self.wait(lambda:(self.h.calls/"codex-1").exists())
        deadline = self.meta()["end"]
        new = self.start("astra-1","--actualizar")
        self.wait(lambda:"astra-1" in self.meta()["retry_at"])
        self.assertFalse((self.data/"astra-1/detener").exists())
        self.assertTrue(self.meta()["queue"]["astra-1"]["busy"])
        hold.unlink()
        old.communicate(timeout=10)
        self.assertEqual(old.returncode,0)
        self.wait(lambda:octava.POLICY in (self.data/"astra-1/estado.json").read_text())
        self.assertIn("1/1 supervisores actualizados", self.h.run_cli("estado"))
        self.assertIsNone(new.poll())
        self.assertEqual(self.meta()["attempts"], {"B1":1})
        self.assertIn("B1",self.meta()["done"])
        self.assertNotIn("astra-1",self.meta()["retry_at"])
        self.assertEqual(self.meta()["end"],deadline)
        self.h.run_cli("octava","astra-1","--detener")
        new.communicate(timeout=10)
        self.h.run_cli("octava","astra-1","--actualizar",ok=False)
        self.assertTrue((self.data/"astra-1/detener").exists())
        self.assertEqual(len(list(self.h.calls.iterdir())),1)

    def test_update_respects_global_pause_and_excludes_other_updates(self):
        self.h.env["ANTERIOR"]="1"
        (self.h.root/"codex.wait").touch()
        old = self.start("astra-1")
        del self.h.env["ANTERIOR"]
        self.wait(lambda:(self.h.calls/"codex-1").exists())
        new = self.start("astra-1","--actualizar")
        self.wait(lambda:"astra-1" in self.meta()["retry_at"])
        self.h.run_cli("octava","astra-1","--actualizar",ok=False)
        self.h.run_cli("detener")
        new.communicate(timeout=10)
        old.communicate(timeout=10)
        self.assertNotEqual(new.returncode,0)
        self.assertNotIn("astra-1",self.meta()["retry_at"])
        self.assertTrue((self.data/"detener").exists())
        self.assertEqual(len(list(self.h.calls.iterdir())),1)

    def test_renew_only_old_active_supervisors(self):
        self.h.run_cli("octava","--actualizar-activas",ok=False)
        self.h.env["ANTERIOR"]="1"
        first = self.start("astra-1")
        self.wait(lambda:"B1" in self.meta().get("done",{}))
        (self.h.root/"codex.wait").touch()
        second = self.start("astra-2")
        self.wait(lambda:(self.h.calls/"codex-2").exists())
        del self.h.env["ANTERIOR"]
        self.h.run_cli("octava","astra-2","--detener")
        second.communicate(timeout=12)
        (self.h.root/"codex.wait").unlink()
        before = self.meta()
        out = self.h.run_cli("octava","--actualizar-activas")
        self.assertIn("astra-1 · plazo cargado",out)
        self.assertNotIn("astra-2 · relevo",out)
        first.communicate(timeout=12)
        self.assertEqual(self.meta()["end"],before["end"])
        self.assertEqual(self.meta()["attempts"],before["attempts"])
        self.assertTrue((self.data/"astra-2/detener").exists())
        self.assertFalse((self.data/"opus/estado.json").exists())
        state=json.loads((self.data/"astra-1/estado.json").read_text())
        self.assertEqual(state["deadline"],before["end"])
        self.assertIn("Sin otros",self.h.run_cli("octava","--actualizar-activas"))
        self.h.run_cli("detener")
        self.wait(lambda:json.loads((self.data/"astra-1/estado.json").read_text())["status"]=="pausa")
        self.h.run_cli("octava","--actualizar-activas",ok=False)

    def test_batch_renewal_skips_an_existing_handoff(self):
        self.h.env["ANTERIOR"]="1"
        (self.h.root/"codex.wait").touch()
        self.start("astra-1")
        del self.h.env["ANTERIOR"]
        self.wait(lambda:(self.h.calls/"codex-1").exists())
        self.start("astra-1","--actualizar")
        self.wait(lambda:"astra-1" in self.meta()["retry_at"])
        out=self.h.run_cli("octava","--actualizar-activas")
        self.assertIn("astra-1 · relevo en curso",out)
        self.assertNotIn("relevo solicitado",out)
        self.assertFalse((self.data/"astra-1/detener").exists())
        self.assertEqual(self.meta()["attempts"],{"B1":1})

    def test_normal_policy_with_an_old_deadline_needs_a_handoff(self):
        m={"end":turnos8.EXTENDED_END}
        state={"policy":octava.POLICY}
        self.assertFalse(octava.up_to_date(state,m))
        self.assertFalse(octava.up_to_date(state|dict(deadline=turnos8.EXTENDED_START+54000),m))
        self.assertTrue(octava.up_to_date(state|dict(deadline=turnos8.EXTENDED_END),m))


class QueueTests(unittest.TestCase):
    def test_only_this_session_gets_the_exact_extension(self):
        start = 1797618606.753053
        end = 1797688800
        m = dict(start=start,end=end,original_end=start+54000)
        self.assertEqual(turnos8.deadline(start),end)
        self.assertEqual(turnos8.deadline(start+1),start+1+15*3600)
        turnos8.check_time(m, (start, end))
        for changes in (dict(end=end-1), dict(end=end+1), dict(end=start+54000),
                        dict(start=start+1),dict(start=1,end=54001),
                        dict(start=float("inf"),end=float("inf"))):
            with self.assertRaises(jornada.Halt):
                turnos8.check_time(m|changes)
        with self.assertRaises(jornada.Halt):
            turnos8.check_time(dict(start=1,end=54001,original_end=54001),(start,end))

    def test_expired_client_is_not_started_after_preparation(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(octava,"check_stop"), \
                patch.object(octava.clientes8,"prepare",return_value=([],{},b"")), \
                patch.object(octava,"health",return_value={"action":"run"}), \
                patch.object(octava.time,"time",return_value=turnos8.EXTENDED_END), \
                patch.object(octava.subprocess,"Popen") as popen:
            with self.assertRaises(octava.Retry):
                octava.run_client("astra-1","",tmp,tmp,(),(),turnos8.EXTENDED_END,"","Z03")
            popen.assert_not_called()

    def test_extended_development_and_two_hour_close(self):
        m = dict(start=turnos8.EXTENDED_START,end=turnos8.EXTENDED_END,
                 done={},published={},queue={},omitted={},decisions={},seen={})
        close=m["end"]-7200
        self.assertEqual(close,1797681600)
        for when in (m["start"]+54000,close-1):
            self.assertIsNotNone(turnos8.choose(m,"astra-3",when,set())[0])
        self.assertIsNone(turnos8.choose(m,"astra-3",close,set())[0])
        for left,job in ((7200,"Z01"),(3500,"Z02"),(1199,"Z03")):
            self.assertEqual(turnos8.choose(m,"astra-1",m["end"]-left,set())[0]["job"],job)
        self.assertIsNone(turnos8.choose(m,"astra-1",m["end"],set())[0])
        m["done"]["Z03"] = {}
        self.assertIsNone(turnos8.choose(m,"astra-1",m["end"]-30,set())[0])

    def test_history_expires_and_scope_is_private(self):
        window = turnos8.Window()
        unit = turnos8.MIB
        sample = dict(scope="primero",scope_peak=2200*unit)
        for tick, current, expected in ((0,1200,1200),(40,700,1200),(74,420,1200),
                                        (75,420,700),(115,400,420)):
            sample["scope_current"] = current*unit
            window.observe(sample,tick)
            self.assertEqual(sample["recent"],expected*unit)
            self.assertEqual(sample["scope_peak"],2200*unit)
        sample.update(scope="otro",scope_current=300*unit)
        window.observe(sample,116)
        self.assertEqual(sample["recent"],300*unit)

    def test_renewal_stale_samples_and_shared_memory(self):
        u = turnos8.MIB
        q = dict(scope="grupo",job="B01",started=1)
        m = dict(peak={"astra-2":1000*u},queue={"astra-2":q})
        data = dict(job="B01",scope="grupo",recent=400*u,scope_current=370*u,taken=38)
        def reserve(s, tick=40, current=1000):
            return turnos8.projection(m,"opus",{"astra-2":s},{"current":current*u},tick)
        self.assertEqual(reserve(data), (600+525-370)*u)
        self.assertEqual(reserve(data,current=200), (600+525-200)*u)
        self.assertEqual(reserve(data|dict(taken=10),10), (600+650-370)*u)
        for diff in (dict(scope="otro"),dict(job="B00"),dict(taken=41),dict(taken=33)):
            self.assertEqual(reserve(data|diff),1700*u)
        self.assertEqual(reserve({}),1700*u)

    def test_capacity_with_active_and_reserved_integrator(self):
        u = turnos8.MIB
        roles = {"astra-1":500, "astra-2":430, "opus":190, "deepseek":100, "qwen4":230}
        m = dict(last={},start=0,peak={},cooldown=0,next_start=0,queue={})
        live = {}
        for name, amount in roles.items():
            m["queue"][name] = dict(scope=name,job=name,started=0)
            live[name] = dict(scope=name,job=name,recent=amount*u,scope_current=amount*u,taken=99)
        s = dict(action="run",calm=True,current=(sum(roles.values())+120)*u,high=3760*u)
        with patch.object(turnos8.recursos8,"capacity",return_value=s["high"]-s["current"]):
            self.assertFalse(turnos8.admit(m,"astra-3",1000,live,s,tick=100))
            live["astra-1"]["recent"]=1400*u
            reason=turnos8.admit(m,"astra-3",1000,live,s,tick=100)
            self.assertIn("faltan",octava.detail(dict(state=reason,sample=s)))
            self.assertIn("Último cupo",turnos8.admit(m,"astra-3",1000,dict.fromkeys(roles,{}),s,
                                                     tick=100,lead_ready=1050*u))
            self.assertIn("Seis llamadas",turnos8.admit(m,"astra-3",1000,live|{"astra-5":{}},s,tick=100))
        with patch.object(turnos8.recursos8,"capacity",return_value=1700*u):
            self.assertTrue(turnos8.admit(m,"opus",1000,{},s,lead_ready=turnos8.target("astra-1",900*u)))
            self.assertFalse(turnos8.admit(m,"opus",1000,{},s,lead_ready=turnos8.target("astra-1")))

    def test_pressure_during_admission_preserves_cooldown(self):
        m = dict(last={},start=0,peak={},cooldown=0,next_start=0)
        s = dict(action="wait",reason="Presión",calm=False)
        self.assertEqual(turnos8.admit(m,"astra-2",1000,{},s),"Presión")
        s.update(action="run",calm=True)
        self.assertIn("estabilidad",turnos8.admit(m,"astra-3",1119,{},s))
        with patch.object(turnos8.recursos8,"capacity",return_value=3*2**30):
            self.assertFalse(turnos8.admit(m,"astra-3",1120,{},s))

    def test_recover_attempt_after_partial_handoff(self):
        for tries,attempts,busy,expected in ((1,3,False,2),(2,3,False,2),(1,4,False,1),(1,3,True,1)):
            q=dict(job="I01",tries=tries,busy=busy,handoff=[2,3])
            m=dict(attempts={"I01":attempts},queue={"astra-1":q},retry_at={"astra-1":1022})
            with patch.object(octava.ronda,"save") as save:
                octava.restore_attempt(m,"astra-1")
                octava.restore_attempt(m,"astra-1")
                save.assert_called_once()
            self.assertEqual(q["tries"],expected)
            self.assertNotIn("handoff", q)
            self.assertEqual(m["retry_at"], {"astra-1":1022})

    def test_batch_prioritizes_unseen_and_separates_the_limits(self):
        m=dict(done={},decisions={},seen={"O00":1},published={})
        for role, prefix in (("opus","O"),("deepseek","D")):
            for i in range(14):
                m["done"][f"{prefix}{i:02}"] = dict(role=role,refs={},changed={},time=i)
        with patch.object(taller8,"verify",return_value=[]):
            jobs,_ = turnos8.batch(Path("."),m)
        self.assertNotIn("O00",jobs)
        self.assertEqual(len(jobs),21)
        self.assertEqual(sum(k.startswith("O") for k in jobs),9)
        self.assertEqual(sum(k.startswith("D") for k in jobs),12)

    def test_budget_and_recovery(self):
        m=dict(last={},start=0,peak={},cooldown=0,next_start=0)
        s=dict(high=4*2**30,action="run",calm=True)
        with patch.object(turnos8.recursos8,"capacity",return_value=3*2**30):
            self.assertIn("Dos consultas",turnos8.admit(m,"qwen4-max",1000,{"deepseek":0,"qwen4":0},s))
            self.assertTrue(turnos8.admit(m,"astra-1",1000,dict.fromkeys(turnos8.ROLES[:6],0),s))
            m["cooling"]=990
            self.assertTrue(turnos8.admit(m,"astra-1",1000,{},s))
            self.assertFalse(turnos8.admit(m,"astra-1",1111,{},s))
        m["peak"]["astra-1"]=5*2**30
        with patch.object(turnos8.recursos8,"capacity",return_value=4*2**30):
            self.assertFalse(turnos8.admit(m,"astra-1",1200,{},s))

    def test_closing_and_reclaim(self):
        m=dict(start=0,end=54000,queue={"astra-1":dict(job="Z01",refs={})},done={},omitted={},published={})
        self.assertEqual(turnos8.choose(m,"astra-1",51000,set())[0]["job"],"Z02")
        self.assertIn("Z01",m["omitted"])
        self.assertEqual(turnos8.choose(m,"astra-1",53400,set())[0]["job"],"Z03")
        m["queue"]={"astra-4":dict(job="P01",refs={"a":"a"}),"astra-2":dict(job="P02",busy=True,refs={"a":"a"})}
        self.assertIsNone(turnos8.choose(m,"astra-4",2500,set(m["queue"]))[0])

    def test_no_temporary_without_marker(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(octava,'ROOT',Path(folder)/"proyecto"), \
                patch.dict(os.environ,{"HOME":folder}):
            octava.ROOT.mkdir()
            target=octava.clean_tmp("astra-2")
            target.mkdir(parents=True)
            (target/"conservar").touch()
            with self.assertRaises(jornada.Halt):
                octava.clean_tmp("astra-2")
            self.assertTrue((target/"conservar").is_file())

    def test_only_ephemeral_sqlite_on_disk(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(temporal8,"TMP",Path(folder)/"tmp"):
            root=Path(folder)/".tmp08"/"prueba-astra-1"
            root.mkdir(parents=True,mode=0o700)
            file=root/"ensayo"/"history.db"
            file.parent.mkdir()
            file.touch()
            db=SimpleNamespace(vendor="sqlite",settings_dict={"NAME":str(file)})
            self.assertFalse(temporal8.sqlite_de_ensayo(db))
            marker=root.with_suffix(".propio")
            marker.write_text(f"{root.stat().st_ino+1} simulado")
            self.assertFalse(temporal8.sqlite_de_ensayo(db))
            marker.write_text(f"{root.stat().st_ino} simulado")
            self.assertTrue(temporal8.sqlite_de_ensayo(db))
            db.vendor="postgresql"
            self.assertFalse(temporal8.sqlite_de_ensayo(db))
            db.vendor="sqlite"
            db.settings_dict["NAME"]=str(file.with_name("otro.db"))
            file.rename(db.settings_dict["NAME"])
            self.assertFalse(temporal8.sqlite_de_ensayo(db))

    def test_retries_and_mixed_reservations(self):
        m = dict(queue={"qwen4":dict(job="en-lectura", tries=1)}, retry_at={}, omitted={})
        self.assertEqual(turnos8.retry(m,"qwen4",500,"Límite temporal del proveedor"),20)
        self.assertEqual(m["cooldown"],520)
        self.assertEqual(m["retry_at"]["qwen4"],520)
        m["queue"]["qwen4"]["tries"] = 5
        turnos8.retry(m,"qwen4",522,"Temporal")
        self.assertIn("en-lectura",m["omitted"])
        self.assertNotIn("qwen4",m["queue"])

    def test_only_the_integrator_batch_is_resolved(self):
        m=dict(decisions={},seen={})
        turnos8.decisions(m,["K01","O02","R01"],"ACEPTO K01 contrastado\nDESCARTO O02 desactualizado\n"
                          "PENDIENTE R01 sin probar\nACEPTO P01 ajeno","I01")
        self.assertEqual(set(m["decisions"]),{"K01","O02"})
        self.assertEqual(m["seen"],{"K01":1,"O02":1,"R01":1})
        self.assertEqual(m["decisions"]["K01"]["job"],"I01")

    def test_reserved_growth_and_global_stop(self):
        s=dict(action="run",reason="",tmp_free=2.5*2**30,disk_free=60*2**30,oom_kill=0)
        previous=s|dict(tmp_free=3*2**30)
        with patch.object(octava,"pause") as pause,patch.object(octava.recursos8,"sample",return_value=s):
            with self.assertRaises(octava.recursos8.Unsafe):
                octava.health("astra-1",previous)
            self.assertIsNone(pause.call_args.args[0])
        with patch.object(octava,"pause") as pause,patch.object(octava.recursos8,"sample",return_value=s|{"oom_kill":1}):
            with self.assertRaises(octava.recursos8.Unsafe):
                octava.health("astra-3")
            pause.assert_called_once()

    def test_critical_files_and_joint_workshop(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            p=root/"servidor/demo.py"
            p.parent.mkdir()
            p.write_text("inicial")
            (root/".env").write_text("no copiar")
            for name in ("PLAN.txt","AGENTS.md","README.md","piloto","equipo", str(taller8.ACUERDOS),
                         str(taller8.ACUERDOS.with_name("REVISION.md")), "docs/equipo/octava.md"):
                f=root/name
                f.parent.mkdir(parents=True,exist_ok=True)
                f.write_text("ficticio")
            published=taller8.snapshot(root)
            self.assertNotIn(".env",published)
            work=taller8.workshop(root,"astra-2","K01",published,("servidor/demo.py",))
            work.rename(work.with_name("creando"))
            self.assertEqual(taller8.workshop(root,"astra-2","K01",published,()),work)
            (work/"servidor/demo.py").write_text("cambio aislado")
            self.assertEqual(p.read_text(),"inicial")
            (work/"AGENTS.md").write_text("cambio no autorizado")
            with self.assertRaises(jornada.Halt):
                taller8.patch(root,"astra-2","K01")

    def test_drain_scope(self):
        r = octava.recursos8
        with tempfile.TemporaryDirectory() as directory, patch.object(r.time,"sleep"):
            scope=Path(directory)/r.SLICE/"horda08ficticio.scope"
            scope.mkdir(parents=True)
            with patch.object(r,"_current",return_value=scope):
                (scope/"cgroup.procs").write_text(f"{os.getpid()}\n")
                r.check_descendants(scope.name)
                (scope/"cgroup.procs").write_text(f"{os.getpid()}\n123456789")
                with self.assertRaises(r.Unsafe):
                    r.check_descendants(scope.name)

