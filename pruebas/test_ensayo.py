"""Procesos separados en una copia desechable, sin depender del servidor activo."""

from importlib.util import find_spec
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from herramientas import postgresql as pg
from pruebas.copia_anfitrion import copy_kit_core


CLIENTE = """
import django
django.setup()
from django.test import Client

cliente = Client(HTTP_HOST="localhost")
respuesta = cliente.get("/comprobar/")
print(respuesta.status_code, respuesta.content.decode())
"""


class DiagnosticoTests(unittest.TestCase):
    def test_sin_django(self):
        result = subprocess.run(
            [sys.executable, "-BS", "-m", "servidor.tareas", "--una-vez"],
            cwd=pg.ROOT, env={}, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 1)
        self.assertIn("django", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


@unittest.skipUnless(find_spec("django"), "Falta Django")
class EnsayoTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="ensayo-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        shutil.copytree(pg.ROOT / "servidor", self.root / "servidor",
                        ignore=shutil.ignore_patterns("__pycache__"))
        copy_kit_core(self.root)
        (self.root / "herramientas").mkdir()
        shutil.copy(pg.ROOT / "herramientas/postgresql.py", self.root / "herramientas")
        self.cluster = pg.Cluster(self.root)

    def ejecutar(self, *args, codigo=0):
        env = {"PATH": os.defpath, "TMPDIR": str(self.root), "DJANGO_SETTINGS_MODULE": "servidor.ensayo",
               "PGHOSTADDR": "inválido", "PGSERVICE": "ficticio", "PGPORT": "1"}
        result = subprocess.run([sys.executable, "-B", *args], cwd=self.root,
                                env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, codigo, result.stderr)
        if codigo:
            self.assertFalse(result.stdout)
            return result.stderr.strip()
        return result.stdout.strip()

    def simular_base(self):
        # Solo la copia temporal usa SQLite. El proyecto nunca cambia de
        # motor al fallar PostgreSQL. No requiere initdb ni psycopg.
        with (self.root / "herramientas/postgresql.py").open("a") as f:
            f.write("""
Cluster.connection = lambda self: dict(
    host=str(self.home), port=50001, user="local", dbname="postgres")
""")
        with (self.root / "servidor/ensayo.py").open("a") as f:
            f.write("""
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": "prueba.db"}}
""")

    def intercambio(self):
        self.assertEqual(self.ejecutar("-c", CLIENTE), '503 {"estado": "sin marca reciente"}')
        anterior = None
        for _ in range(2):
            marca = self.ejecutar("-m", "servidor.tareas", "--una-vez")
            self.assertRegex(marca, "^[a-f0-9]{32}$")
            self.assertNotEqual(marca, anterior)
            codigo, cuerpo = self.ejecutar("-c", CLIENTE).split(" ", 1)
            self.assertEqual(codigo, "200")
            self.assertEqual(json.loads(cuerpo), {"estado": "ok", "marca": marca})
            anterior = marca

    def test_intercambio_sqlite(self):
        self.simular_base()
        self.intercambio()

    def test_vista_local_y_caducidad(self):
        self.simular_base()
        self.ejecutar("-c", CLIENTE + """
from unittest.mock import patch
from servidor.comprobacion import preparar_tabla, registrar, INTERVALO

preparar_tabla()

assert cliente.post("/comprobar/").status_code == 405
assert cliente.get("/comprobar/", HTTP_HOST="externo.invalid").status_code == 400
assert cliente.get("/comprobar/", REMOTE_ADDR="192.0.2.1",
                   HTTP_X_FORWARDED_FOR="127.0.0.1").status_code == 403
with patch("servidor.comprobacion.time.time", return_value=100):
    registrar()
    respuesta = cliente.head("/comprobar/")
    assert respuesta.status_code == 200 and "no-store" in respuesta["Cache-Control"]
with patch("servidor.comprobacion.time.time", return_value=100 + 3 * INTERVALO):
    assert cliente.get("/comprobar/").status_code == 503
""")

    def test_proceso_continuo(self):
        self.simular_base()
        self.ejecutar("-c", """
from unittest.mock import patch
from servidor.tareas import main

marcas = []
def comprobar_intervalo(segundos):
    from servidor.comprobacion import reciente, INTERVALO
    assert segundos == INTERVALO
    marcas.append(reciente())
    if len(marcas) == 2:
        raise KeyboardInterrupt

with patch("servidor.tareas.time.sleep", side_effect=comprobar_intervalo):
    assert main() == 0
assert all(marcas) and marcas[0] != marcas[1]
""")

    def preparar(self):
        if not find_spec("psycopg"):
            self.skipTest("Falta psycopg")
        try:
            return self.cluster.prepare()
        except pg.Unavailable as exc:
            self.skipTest(str(exc))

    def test_configuracion_privada(self):
        params = self.preparar()
        self.ejecutar("-m", "django", "check")
        salida = self.ejecutar("-c", """
import django, json, os
django.setup()
from django.db import connection
assert not any(k.startswith("PG") for k in os.environ)
assert connection.vendor == "postgresql"
config = connection.get_connection_params()
print(json.dumps({k: config[k] for k in ("host", "port", "user", "dbname")}))
""")
        self.assertEqual(json.loads(salida), params)

    def test_postgresql_detenido(self):
        self.preparar()
        error = self.ejecutar("-m", "servidor.tareas", "--una-vez", codigo=1)
        self.assertEqual(error, "No se pudo registrar la marca de ensayo")
        self.assertEqual(self.ejecutar("-c", CLIENTE), '503 {"estado": "sin marca reciente"}')
        self.assertFalse((self.cluster.data / "postmaster.pid").exists())

    def test_sql_monousuario(self):
        self.preparar()
        try:
            pg.require("postgres")
        except pg.Unavailable as exc:
            self.skipTest(str(exc))
        from psycopg.sql import Literal
        from unittest.mock import MagicMock, patch
        from servidor import comprobacion

        # Capturar el SQL del proyecto y probarlo sin socket ni servidor.
        with patch.object(comprobacion, "connection", MagicMock()) as db:
            cursor = db.cursor.return_value.__enter__.return_value
            cursor.fetchone.return_value = None
            comprobacion.preparar_tabla()
            primera = comprobacion.registrar()
            segunda = comprobacion.registrar()
            comprobacion.reciente()

        sentencias = []
        for llamada in cursor.execute.call_args_list:
            sql, *params = llamada.args
            if params:
                sql = sql % tuple(Literal(v).as_string() for v in params[0])
            sentencias.append(" ".join(sql.split()) + ";\n")
        args = ("postgres", "--single", "-D", self.cluster.data, "postgres")
        salida = self.cluster._run(*args, input="".join(sentencias))
        self.assertIn(segunda, salida)
        self.assertNotIn(primera, salida)
        self.assertIn(segunda, self.cluster._run(*args, input=sentencias[-1]))

    def test_intercambio_postgresql(self):
        self.preparar()
        try:
            pg.require("postgres", "pg_ctl", "psql")
            pg.check_socket(self.cluster.home)
        except pg.Unavailable as exc:
            self.skipTest(str(exc))
        self.addCleanup(self.cluster.stop)
        self.assertTrue(self.cluster.start())
        self.intercambio()
        self.assertEqual(self.cluster.query("SELECT count(*) FROM ensayo_t006"), "1")
