"""Órdenes de La Horda en copias desechables sin servicios externos."""

from concurrent.futures import ThreadPoolExecutor
import errno
import fcntl
from http.client import HTTPConnection
from importlib.util import find_spec
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from herramientas import postgresql as pg
from pruebas.copia_anfitrion import copy_kit_core


class PasadaLocalTests(unittest.TestCase):
    def test_supervision_preserves_deadline_and_publication_cursor(self):
        from servidor import tareas
        from unittest.mock import Mock
        review, resume = Mock(side_effect=["p1", None]), Mock(return_value=23)
        report = tareas.deadline_reporter()
        with patch.dict(sys.modules, {
                "servidor.investigacion.rondas": Mock(review_due_rounds=review),
                "servidor.agentes.planificacion": Mock(resume_pending=resume)}):
            self.assertEqual(tareas.supervise_rounds(12, review=False), (23, None))
            review.assert_not_called()
            resume.assert_called_once_with(after=12)
            self.assertEqual(tareas.supervise_rounds(23, report=report), (23, "p1"))
            review.assert_called_once_with(local_limit=8, after=None, report=report)
            self.assertEqual(tareas.supervise_rounds(23, review=False, review_cursor="p1", report=report), (23, None))
            review.assert_called_with(local_limit=8, after="p1", report=report)
            resume.assert_called_with(after=23)

    def test_bounded_batches_preserve_incomplete_readings(self):
        from servidor import tareas
        from unittest.mock import Mock
        scan = Mock(side_effect=[(5, "c1"), (3, None), (None, "c2"), (4, None)])
        with patch.dict(sys.modules, {"servidor.agentes.mercado": Mock(planning_pass=scan)}):
            cursor, count = tareas.local_pass()
            scan.assert_called_once_with(after=None, limit=8)
            self.assertEqual(tareas.local_pass(cursor, count), (None, 8))
            scan.assert_called_with(after="c1", limit=8)
            cursor, count = tareas.local_pass()
            self.assertEqual(tareas.local_pass(cursor, count), (None, None))


class PilotoTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="piloto-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("piloto", "PLAN.txt"):
            shutil.copy(pg.ROOT / name, self.root)
        for name in ("herramientas", "servidor"):
            shutil.copytree(pg.ROOT / name, self.root / name,
                            ignore=shutil.ignore_patterns("__pycache__"))
        copy_kit_core(self.root)
        self.cluster = pg.Cluster(self.root)
        self.home = self.cluster.home

    def ejecutar(self, orden, codigo=0, path=None):
        env = {"PATH": os.environ["PATH"] if path is None else path, "TMPDIR": str(self.root)}
        result = subprocess.run([sys.executable, "-B", "piloto", orden], env=env,
                                cwd=self.root, text=True, capture_output=True, timeout=170)
        self.assertEqual(result.returncode, codigo, result.stderr + result.stdout)
        return result.stdout + result.stderr

    def test_falta_dependencia(self):
        for orden in ("preparar", "iniciar"):
            self.assertIn("initdb", self.ejecutar(orden, 1, path=""))
        self.assertFalse(self.home.exists())
        self.assertIn("52/52", self.ejecutar("tablero", path=""))
        self.ejecutar("detener", path="")

    def test_detener_respeta_directorio_ajeno(self):
        self.home.mkdir(mode=0o700)
        self.cluster.data.mkdir(mode=0o700)
        puerto = self.home / "puerto"
        puerto.write_text("conservar")
        with (self.home / "supervisor").open("w") as supervisor:
            for ocupado in (False, True):
                if ocupado:
                    fcntl.flock(supervisor, fcntl.LOCK_EX)
                self.assertIn("sin marca", self.ejecutar("detener", 1))
                self.assertEqual(puerto.read_text(), "conservar")
                self.assertFalse((self.home / "detener").exists())

    def test_resumen_con_fallo_y_omision(self):
        self.ejecutar("preparar", 1, path="")
        pruebas = self.root / "pruebas"
        pruebas.mkdir()
        (pruebas / "test_ejemplo.py").write_text("""
import unittest
class Ejemplo(unittest.TestCase):
    def test_omitida(self):
        self.skipTest('recurso ficticio ausente')
    def test_fallo(self):
        self.fail('fallo ficticio')
""")
        salida = self.ejecutar("probar", 1)
        for texto in ("recurso ficticio ausente", "fallo ficticio",
                      "omitidas 1 · fallidas 1", "52/52"):
            self.assertIn(texto, salida)

    def requisitos(self):
        if not all(find_spec(p) for p in ("django", "psycopg")):
            self.skipTest("Falta Django o psycopg")
        try:
            pg.require("initdb", "postgres", "pg_ctl", "psql")
        except pg.Unavailable as exc:
            self.skipTest(str(exc))
        self.ejecutar("preparar")
        self.addCleanup(self.ejecutar, "detener")

    def simular(self):
        # Sin bind: sustituir solo el servidor PostgreSQL y la escucha HTTP.
        self.requisitos()
        with (self.root / "herramientas/postgresql.py").open("a") as f:
            f.write("""
def arrancar(self, **kwargs):
    (self.home / 'instancia').touch(exist_ok=False)
    return True
Cluster.start = arrancar
Cluster.stop = lambda self, **kwargs: (self.home / 'instancia').unlink()
""")
        with (self.root / "servidor/ensayo.py").open("a") as f:
            f.write("""
# El supervisor escribe su marca mientras el kit confirma el turno.
# Como en portal_case, tomar el bloqueo antes de leer para escribir.
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": "prueba.db",
                         "OPTIONS": {"transaction_mode": "IMMEDIATE"}}}
from pathlib import Path
with Path("procesos").open("a") as f:
    print(os.getpid(), file=f)
""")
        modulo = self.root / "herramientas/entorno.py"
        falso = """
class Web:
    server_port = 12345
    def __enter__(self):
        import django
        django.setup()
        # Cargar las rutas reales incluso cuando se simula la escucha HTTP.
        from django.urls import resolve
        resolve("/comprobar/")
        return self
    def __exit__(self, *args):
        pass
    def handle_request(self):
        time.sleep(0.05)
_web = Web
"""
        modulo.write_text(modulo.read_text().replace('if __name__ ==', falso + '\nif __name__ =='))

    def comprobar_parada(self):
        self.assertFalse((self.home / "instancia").exists())
        self.assertFalse((self.home / "puerto").exists())
        pids = (self.root / "procesos").read_text().splitlines()
        self.assertEqual(len(pids), 2)
        for pid in pids:
            try:
                estado = Path("/proc", pid, "stat").read_text().rsplit(")", 1)[1].split()[0]
            except FileNotFoundError:
                continue
            self.assertEqual(estado, "Z")

    def planificacion(self, motor):
        # El supervisor gestiona la misma base que leen el portal y el kit de cada proceso.
        for folder in ("docs/protocolo", "kit", "pruebas"):
            shutil.copytree(pg.ROOT / folder, self.root / folder, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("__pycache__"))
        self.ejecutar("iniciar")
        if motor == "sqlite":
            reserved = f"sqlite:{self.root / 'prueba.db'}"
        else:
            params = self.cluster.connection()
            reserved = f"postgresql:{params['host']}:{params['port']}/{params['dbname']}"
        with tempfile.TemporaryDirectory(prefix="perfiles-") as directory:
            result = subprocess.run(
                [sys.executable, "-B", "-W", "error", "-m", "pruebas.planificacion_case", directory],
                # Esta serie incluye las dos instalaciones del kit y los reinicios del piloto.
                cwd=self.root, text=True, capture_output=True, timeout=270,
                env={"PATH": os.environ["PATH"], "TMPDIR": directory, "DJANGO_SETTINGS_MODULE": "servidor.ensayo",
                     "LA_HORDA_BASE_RESERVADA": reserved})
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])
        report = json.loads(result.stdout)
        self.assertEqual(report["recovery"]["recovery"]["database"], motor)
        # El panel persiste un acuse adicional tras revelar y tras dividir.
        private, debate, tree, offer, blocked = [step["cut"] for step in report["checkpoints"]]
        self.assertLess(private, report["reveal"])
        self.assertEqual((debate, tree), (report["reveal"] + 1, report["split"] + 1))
        self.assertEqual((offer, blocked), (report["cut"], report["continuation"]["blocked"]))
        self.assertEqual([step["reconciled"] for step in report["checkpoints"]], [2, 2, 2, 4, 6])
        self.assertEqual(report["activation"]["planning_start"], 1)
        self.assertEqual(report["activation"]["reservations"], 0)
        self.assertEqual(report["activation"]["available_tokens"], 900)
        activation = report["activation"]
        self.assertEqual((activation["before_commit"], activation["after_commit"]), (81, 82))
        self.assertEqual(activation["paths"][0], f'/p/{report["project"]}/')
        self.assertEqual(activation["roots"][0], report["event"])
        for key in ("paths", "roots"):
            self.assertEqual(len(set(activation[key])), 2)
        self.assertEqual((activation["other_cut"], activation["other_status"]), (1, "authorization_required"))
        self.assertEqual(report["resumed"], dict(
            interrupted=83, rolled_back_to=report["activation"]["published"], reserved_tokens=0, runs=0,
            original=report["initial"][0], deadline_reference=report["initial"][0], other_events=1))
        self.assertEqual(report["questions"], 3)
        self.assertEqual(report["coverage"]["reconciled_runs"], 4)
        self.assertEqual(report["task"], "P2")
        self.assertEqual(report["recovery"]["observation"]["measured_tokens"], 73)
        self.assertEqual(len(report["recovery"]["sessions"]), 2)
        return report

    def test_planificacion_local(self):
        self.simular()
        self.planificacion("sqlite")

    def test_planificacion_postgresql(self):
        self.requisitos()
        try:
            pg.check_socket(self.home)
        except pg.Unavailable as exc:
            self.skipTest(str(exc))
        self.comprobar_tcp()
        self.planificacion("postgresql")

    def test_ciclo_simulado(self):
        self.simular()
        with ThreadPoolExecutor(2) as pool:
            salidas = list(pool.map(self.ejecutar, ["iniciar", "iniciar"]))
        self.assertEqual(salidas[0], salidas[1])
        self.assertIn("127.0.0.1:12345/comprobar/", salidas[0])
        self.ejecutar("detener", path="")
        self.ejecutar("detener")
        self.comprobar_parada()
        with sqlite3.connect(self.root / "prueba.db") as db:
            self.assertEqual(db.execute("SELECT count(*) FROM ensayo_t006").fetchone(), (1,))
        db.close()

    def test_perdida_supervisor(self):
        self.simular()
        modulo = self.root / "herramientas/entorno.py"
        modulo.write_text(modulo.read_text().replace("time.sleep(0.05)", """
        if os.path.exists("interrumpir"):
            os._exit(9)
        time.sleep(0.05)"""))
        self.ejecutar("iniciar")
        (self.root / "interrumpir").touch()
        from herramientas.entorno import _esperar, _libre, _archivo
        with _archivo(self.home / "supervisor") as fd:
            _esperar(lambda: _libre(fd), 10)
        self.ejecutar("detener")
        self.comprobar_parada()
        (self.root / "interrumpir").unlink()
        self.ejecutar("iniciar")
        self.ejecutar("detener")

    def test_fallo_tras_iniciar_tareas(self):
        self.simular()
        with (self.root / "servidor/comprobacion.py").open("a") as f:
            f.write("\nreciente = lambda: 'marca ajena'\n")
        self.assertIn("primera marca", self.ejecutar("iniciar", 1))
        self.comprobar_parada()

    def test_parada_durante_primera_marca(self):
        self.simular()
        with (self.root / "servidor/comprobacion.py").open("a") as f:
            f.write("""
def notificar_parada(registrar_original=registrar):
    from pathlib import Path
    Path('.postgresql-ensayo/detener').touch()
    return registrar_original()
registrar = notificar_parada
""")
        salida = self.ejecutar("iniciar", 1)
        self.assertIn("interrumpido", salida)
        self.assertNotIn("http://", salida)
        self.comprobar_parada()

    def comprobar_tcp(self):
        try:
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                probe.listen()
        except OSError as exc:
            if exc.errno in (errno.EPERM, errno.EACCES):
                self.skipTest(f"Permiso de socket TCP denegado en 127.0.0.1 · {exc}")
            if exc.errno == errno.EAFNOSUPPORT:
                self.skipTest(f"Familia TCP local no disponible · {exc}")
            raise

    def test_diagnostico_tcp(self):
        for code, message in ((errno.EPERM, "Permiso"), (errno.EACCES, "Permiso"),
                              (errno.EAFNOSUPPORT, "Familia")):
            with self.subTest(code=code), patch("socket.socket", side_effect=OSError(code, "simulado")):
                with self.assertRaisesRegex(unittest.SkipTest, message + ".*TCP.*simulado"):
                    self.comprobar_tcp()
        with patch("socket.socket", side_effect=OSError(errno.EIO, "simulado")), self.assertRaises(OSError):
            self.comprobar_tcp()

    @unittest.skipIf(os.environ.get("LA_HORDA_SIN_RED") == "1", "HTTP local desactivado para este ensayo sin red")
    def test_ciclo_http_postgresql(self):
        self.requisitos()
        try:
            pg.check_socket(self.home)
        except pg.Unavailable as exc:
            self.skipTest(str(exc))
        self.comprobar_tcp()
        primera = self.ejecutar("iniciar")
        self.assertEqual(primera, self.ejecutar("iniciar"))

        def leer_marca():
            puerto = int((self.home / "puerto").read_text())
            web = HTTPConnection("127.0.0.1", puerto, timeout=5)
            try:
                web.request("GET", "/comprobar/")
                respuesta = web.getresponse()
                self.assertEqual(respuesta.status, 200)
                marca = json.load(respuesta)["marca"]
                self.assertRegex(marca, "^[0-9a-f]{32}$")
                return marca
            finally:
                web.close()

        inicial = leer_marca()
        time.sleep(6)
        segunda = leer_marca()
        self.assertNotEqual(inicial, segunda)
        self.assertEqual(segunda, self.cluster.query("SELECT marca FROM ensayo_t006"))
        self.cluster.query("CREATE TABLE muestra AS SELECT 763 AS n")
        self.ejecutar("detener")
        self.assertFalse((self.cluster.data / "postmaster.pid").exists())
        self.ejecutar("iniciar")
        self.assertNotEqual(segunda, leer_marca())
        self.assertEqual(self.cluster.query("SELECT n FROM muestra"), "763")
        self.ejecutar("detener")
