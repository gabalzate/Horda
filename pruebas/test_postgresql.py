"""Ensayos desechables de La Horda. Nunca usan la base de la copia activa."""

from concurrent.futures import ThreadPoolExecutor
import errno
from importlib.util import find_spec
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from herramientas import postgresql as pg


class ClusterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="La Horda ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cluster = pg.Cluster(self.root)

    def prepare(self):
        try:
            pg.require("initdb", "postgres")
            return self.cluster.prepare()
        except pg.Unavailable as exc:
            self.skipTest(str(exc))

    def test_missing_tool(self):
        with patch.dict(os.environ, {"PATH": ""}):
            with self.assertRaises(pg.Unavailable):
                self.cluster.prepare()
        self.assertFalse(self.cluster.data.exists())

    def test_socket_failure_classification(self):
        for code in (errno.EPERM, errno.EACCES, errno.EAFNOSUPPORT):
            failure = OSError(code, "simulado")
            with self.subTest(code=code), patch("socket.socket.bind", side_effect=failure):
                with self.assertRaisesRegex(pg.Unavailable, "sockets Unix.*simulado") as caught:
                    pg.check_socket(self.root)
                self.assertIs(caught.exception.__cause__, failure)
        failure = OSError(errno.EIO, "fallo de E/S")
        with patch("socket.socket.bind", side_effect=failure), self.assertRaises(OSError) as caught:
            pg.check_socket(self.root)
        self.assertIs(caught.exception, failure)

    def test_reject_foreign_directory(self):
        c = self.cluster
        c.home.symlink_to(self.root)
        with self.assertRaises(RuntimeError):
            c.prepare()
        c.home.unlink()
        c.home.mkdir(mode=0o700)
        c.data.mkdir(mode=0o700)
        (c.data / "PG_VERSION").write_text("18")
        for action in (c.prepare, c.stop):
            with self.assertRaisesRegex(RuntimeError, "sin marca"):
                action()
        self.assertEqual((c.data / "PG_VERSION").read_text(), "18")

    def test_cambio_de_st_dev_en_la_misma_ruta(self):
        c = self.cluster
        self.prepare()
        ruta = c.home
        originales = {p: p.stat() for p in (ruta, c.data)}
        params = c.connection()
        archivos = {p.relative_to(ruta): p.read_bytes()
                    for p in ruta.rglob("*") if p.is_file()}

        def cambiar(real, ajena=None):
            def consulta(path, *args, **kwargs):
                resultado = real(path, *args, **kwargs)
                try:
                    p = Path(path)
                    dentro = p == ruta or ruta in p.parents
                except TypeError:
                    dentro = False
                if dentro:
                    campos = list(resultado)
                    campos[stat.ST_DEV] += 1
                    if p == ajena:
                        campos[stat.ST_UID] += 1
                    return os.stat_result(tuple(campos))
                return resultado
            return consulta

        with (patch("os.stat", side_effect=cambiar(os.stat)),
              patch("os.lstat", side_effect=cambiar(os.lstat))):
            for carpeta, original in originales.items():
                actual = carpeta.stat()
                self.assertNotEqual(actual.st_dev, original.st_dev)
                self.assertEqual((actual.st_ino, actual.st_uid, actual.st_gid),
                                 (original.st_ino, original.st_uid, original.st_gid))
            self.assertEqual(pg.Cluster(self.root).prepare(), params)
            self.assertEqual(c.connection(), params)
        # La misma marca y los mismos inodos no bastan si cambia el titular.
        for carpeta in originales:
            with (self.subTest(ajena=carpeta), patch.object(c, "_run") as run,
                  patch("os.stat", side_effect=cambiar(os.stat, carpeta)),
                  patch("os.lstat", side_effect=cambiar(os.lstat, carpeta))):
                for action in (c.connection, c.prepare, c.stop):
                    with self.assertRaisesRegex(RuntimeError, "directorio propio"):
                        action()
                run.assert_not_called()
        self.assertEqual(c.home, ruta)
        for carpeta, original in originales.items():
            actual = carpeta.stat()
            self.assertTrue(os.path.samestat(actual, original))
            self.assertEqual((actual.st_uid, actual.st_gid), (original.st_uid, original.st_gid))
        self.assertEqual({p.relative_to(ruta): p.read_bytes()
                          for p in ruta.rglob("*") if p.is_file()}, archivos)

    def test_marca_anterior_con_otro_dispositivo(self):
        c = self.cluster
        params = self.prepare()
        info = c.home.stat()
        old = f"La Horda {info.st_dev + 1} {info.st_ino} {c.data.stat().st_ino} {c.user}\n{params['port']}\n"
        c.marker.write_text(old)
        self.assertEqual(pg.Cluster(self.root).prepare(), params)
        self.assertEqual(c.marker.read_text(), old)
        # Aun si coinciden los inodos, la ruta antigua no se puede trasladar.
        other = pg.Cluster(self.root / "otra")
        other.home.parent.mkdir()
        c.home.rename(other.home)
        with self.assertRaisesRegex(RuntimeError, "unix_socket_directories"):
            other.prepare()
        self.assertEqual(other.marker.read_text(), old)

    def test_misma_ruta_no_autoriza_otra_base(self):
        c = self.cluster
        self.prepare()
        saved = c.marker.read_bytes()
        original = self.root / "original"
        c.data.rename(original)
        shutil.copytree(original, c.data)
        with patch.object(c, "_run") as run:
            for action in (c.connection, c.prepare, c.stop):
                with self.assertRaisesRegex(RuntimeError, "esta copia"):
                    action()
            run.assert_not_called()
        self.assertEqual(c.marker.read_bytes(), saved)

    def test_private_settings_and_persistence_without_socket(self):
        c = self.cluster
        with patch.dict(os.environ, {"PGDATA": "/inexistente", "PGHOST": "/inexistente",
                                     "PGSERVICE": "ficticio", "PGPORT": "1"}):
            params = self.prepare()
            c._check_settings(params)
            self.assertEqual(params["host"], str(c.home))
            rules = [line.split() for line in (c.data / "pg_hba.conf").read_text().splitlines()
                     if line.strip() and not line.startswith("#")]
            self.assertTrue(any(rule[0] == "local" for rule in rules))
            for rule in rules:
                self.assertEqual(rule[-1], "peer" if rule[0] == "local" else "reject")
            args = ("postgres", "--single", "-D", c.data, "postgres")
            c._run(*args, input="CREATE TABLE muestra (n int);\nINSERT INTO muestra VALUES (763);\n")
            self.assertFalse(c.stop())
            self.assertEqual(c.prepare(), params)
            self.assertIn('n = "763"', c._run(*args, input="SELECT n FROM muestra;\n"))
            self.assertFalse((c.data / "postmaster.pid").exists())
            other = pg.Cluster(self.root / "otra")
            shutil.copytree(c.home, other.home)
            with self.assertRaisesRegex(RuntimeError, "esta copia"):
                other.prepare()

    def test_invalid_settings_and_foreign_pid(self):
        c = self.cluster
        params = self.prepare()
        with (c.data / "postgresql.conf").open("a") as config:
            config.write("\nlisten_addresses = 'localhost'\n")
        with self.assertRaisesRegex(RuntimeError, "listen_addresses"):
            c._check_settings(params)
        (c.data / "postmaster.pid").write_text(
            f"{os.getpid()}\n{c.data}\n0\n{params['port']}\n{c.home}\n\n")
        with patch.object(c, "_stop") as stop:
            with self.assertRaisesRegex(RuntimeError, "proceso"):
                c.stop()
            stop.assert_not_called()

    def test_concurrent_start_and_failed_probe(self):
        c = self.cluster
        params = self.prepare()
        state = set()

        def run(name, *args, **kwargs):
            if name == "pg_ctl":
                if args[-1] == "start":
                    self.assertFalse(state)
                    state.add(123)
                else:
                    state.clear()
            return json.dumps([str(c.data), "", str(params["port"]), f'"{c.home}"',
                               True, "postgres", c.user])

        with (patch.object(pg, "check_socket"), patch.object(pg, "require"),
              patch.object(c, "_check_settings"), patch.object(c, "_run", side_effect=run),
              patch.object(c, "_instance", return_value=["123", str(c.data), "1000"]),
              patch.object(c, "_pid", side_effect=lambda params: next(iter(state), None))):
            with ThreadPoolExecutor(2) as pool:
                self.assertCountEqual(pool.map(lambda _: c.start(), range(2)), [True, False])
            with patch.object(c, "query", return_value='["otra base"]'):
                with self.assertRaisesRegex(RuntimeError, "ajena"):
                    c.start()
            self.assertEqual(state, {123})
            self.assertTrue(c.stop())
            self.assertFalse(c.stop())
            with patch.object(c, "query", side_effect=RuntimeError("consulta fallida")):
                with self.assertRaisesRegex(RuntimeError, "consulta fallida"):
                    c.start()
            self.assertFalse(state)

    def test_parada_solo_de_instancia_propia(self):
        c = self.cluster
        self.prepare()
        pidfile = c.data / "postmaster.pid"
        pidfile.write_text(f"123\n{c.data}\n1000\n")
        with (patch.object(c, "_pid", return_value=123), patch.object(c, "_stop") as stop):
            self.assertFalse(c.stop(managed=True))
            marca = c.home / "instancia"
            marca.write_text(json.dumps(c._instance()))
            pidfile.write_text(f"123\n{c.data}\n2000\n")
            with self.assertRaisesRegex(RuntimeError, "no coincide"):
                c.stop(managed=True)
            stop.assert_not_called()
            pidfile.write_text(f"123\n{c.data}\n1000\n")
            self.assertTrue(c.stop(managed=True))
            stop.assert_called_once()
            self.assertFalse(marca.exists())

    def test_instancia_secundaria_conserva_sus_temporales(self):
        self.prepare()
        root = self.root / "secundaria"
        root.mkdir(mode=0o700)
        other = pg.Cluster(root)
        other.prepare()
        instances = ((self.cluster, 123), (other, 456))
        files, markers = {}, {}
        for cluster, pid in instances:
            (cluster.data / "postmaster.pid").write_text(f"{pid}\n{cluster.data}\n1000\n")
            marker = cluster.home / "instancia"
            marker.write_text(json.dumps(cluster._instance()))
            markers[marker] = marker.read_bytes()
            for folder in (cluster.home, cluster.data):
                (folder / "muestra").write_text(f"Ensayo {pid} en {folder.name}")
                files[folder / "muestra"] = (folder / "muestra").read_bytes()
            files[cluster.data / "PG_VERSION"] = (cluster.data / "PG_VERSION").read_bytes()
        # Solo se simulan la detección del proceso vivo y la orden de parada.
        for cluster, pid in instances:
            with patch.object(cluster, "_pid", return_value=pid), patch.object(cluster, "_stop") as stop:
                self.assertTrue(cluster.stop(managed=True))
                stop.assert_called_once()
            del markers[cluster.home / "instancia"]
            for item, _ in instances:
                path = item.home / "instancia"
                self.assertEqual(path.exists(), path in markers)
            for path, contents in (files | markers).items():
                self.assertEqual(path.read_bytes(), contents)

    def test_partial_pid_preserves_both_errors(self):
        c = self.cluster
        self.prepare()

        def fail(*args):
            (c.data / "postmaster.pid").write_text("123")
            raise RuntimeError("falló pg_ctl")

        with (patch.object(pg, "check_socket"), patch.object(pg, "require"),
              patch.object(c, "_run", side_effect=fail), patch.object(c, "_check_settings"),
              patch.object(c, "_stop") as stop):
            with self.assertRaisesRegex(RuntimeError, "falló pg_ctl.*pendiente.*Identidad"):
                c.start()
            stop.assert_not_called()
            self.assertTrue((c.data / "postmaster.pid").exists())

    def test_interrupcion_antes_de_registrar_instancia(self):
        c = self.cluster
        self.prepare()
        marca = c.home / "instancia"
        with (patch.object(pg, "check_socket"), patch.object(pg, "require"),
              patch.object(c, "_check_settings"), patch.object(c, "_run"),
              patch.object(c, "_pid", side_effect=[None, 123]),
              patch.object(c, "_instance", return_value=["123", str(c.data), "1000"]),
              patch.object(c, "_verify_server", side_effect=KeyboardInterrupt),
              patch.object(c, "_stop", side_effect=RuntimeError("sin confirmar")) as stop):
            with self.assertRaisesRegex(RuntimeError, "pendiente.*sin confirmar") as error:
                c.start(managed=True)
            self.assertIsInstance(error.exception.__cause__, KeyboardInterrupt)
            stop.assert_called_once_with()
        self.assertTrue(marca.is_file())
        with patch.object(c, "_stop") as stop:
            for contenido in (marca.read_text(), '["123",', "[]"):
                marca.write_text(contenido)
                for activo in (None, 123):
                    with patch.object(c, "_pid", return_value=activo):
                        with self.assertRaisesRegex(RuntimeError, "Recuperación pendiente"):
                            c.stop(managed=True)
                        self.assertEqual(marca.read_text(), contenido)
            stop.assert_not_called()

    def test_fallo_al_persistir_instancia_y_al_detener(self):
        c = self.cluster
        self.prepare()
        failure = OSError("falló el registro de la instancia")
        with (patch.object(pg, "check_socket"), patch.object(pg, "require"),
              patch.object(c, "_check_settings"), patch.object(c, "_run"),
              patch.object(c, "_pid", side_effect=[None, 123]),
              patch.object(c, "_instance", return_value=["123", str(c.data), "1000"]),
              patch.object(c, "_verify_server"), patch.object(Path, "replace", side_effect=failure),
              patch.object(c, "_stop", side_effect=RuntimeError("sin confirmar")) as stop):
            with self.assertRaisesRegex(RuntimeError, "falló el registro.*pendiente.*sin confirmar") as error:
                c.start(managed=True)
            self.assertIs(error.exception.__cause__, failure)
            stop.assert_called_once_with()
        self.assertEqual((c.home / "instancia").read_bytes(), b"")

    def test_error_de_arranque_con_servidor_de_origen_incierto(self):
        c = self.cluster
        self.prepare()
        with (patch.object(pg, "check_socket"), patch.object(pg, "require"),
              patch.object(c, "_check_settings"),
              patch.object(c, "_run", side_effect=RuntimeError("falló pg_ctl")),
              patch.object(c, "_stop") as stop):
            for pid in (None, 123):
                with patch.object(c, "_pid", side_effect=[None, pid]):
                    with self.assertRaisesRegex(RuntimeError, "falló pg_ctl.*pendiente"):
                        c.start(managed=True)
                self.assertEqual((c.home / "instancia").read_text(), "")
                (c.home / "instancia").unlink()
            stop.assert_not_called()

    def test_arranque_interrumpido_antes_de_aceptar_y_repeticion(self):
        from herramientas import entorno

        c = self.cluster
        self.prepare()
        marca = c.home / "instancia"
        for pid in (None, 123):
            with self.subTest(pid=pid):
                with (patch.object(pg, "check_socket"), patch.object(pg, "require"),
                      patch.object(c, "_check_settings"), patch.object(c, "_verify_server") as verify,
                      patch.object(c, "_run", side_effect=KeyboardInterrupt) as run,
                      patch.object(c, "_pid", side_effect=[None, pid]), patch.object(c, "_stop") as stop):
                    with self.assertRaisesRegex(RuntimeError, "Recuperación pendiente") as error:
                        c.start(managed=True)
                    self.assertIsInstance(error.exception.__cause__, KeyboardInterrupt)
                    run.assert_called_once()
                    verify.assert_not_called()
                    stop.assert_not_called()
                self.assertEqual(marca.read_bytes(), b"")
                # El supervisor recupera la instancia anterior antes de volver a arrancar.
                otro = pg.Cluster(self.root)
                with (patch.object(entorno, "ROOT", self.root), patch.object(entorno, "Cluster", return_value=otro),
                      patch.object(entorno, "_arrancar") as launch, patch.object(otro, "_pid", return_value=pid),
                      patch.object(otro, "_run") as run, patch.object(otro, "_stop") as stop):
                    with self.assertRaisesRegex(RuntimeError, "Recuperación pendiente"):
                        entorno.gestionar(iniciar=True)
                    launch.assert_not_called()
                    run.assert_not_called()
                    stop.assert_not_called()
                self.assertEqual(marca.read_bytes(), b"")
                marca.unlink()

    def test_sustitucion_durante_la_verificacion(self):
        c = self.cluster
        self.prepare()
        inicial = ["123", str(c.data), "1000"]
        ajena = ["123", str(c.data), "2000"]
        with (patch.object(pg, "check_socket"), patch.object(pg, "require"),
              patch.object(c, "_check_settings"), patch.object(c, "_run"),
              patch.object(c, "_stop") as stop):
            for fallo in (None, RuntimeError("error de consulta")):
                with (patch.object(c, "_verify_server", side_effect=fallo),
                      patch.object(c, "_instance", side_effect=[inicial, ajena, ajena]),
                      patch.object(c, "_pid", side_effect=[None, 123])):
                    with self.assertRaisesRegex(RuntimeError, "Recuperación pendiente.*cambió"):
                        c.start(managed=True)
                self.assertEqual((c.home / "instancia").read_text(), "")
                (c.home / "instancia").unlink()
            stop.assert_not_called()

    def test_registro_y_reutilizacion_de_instancia(self):
        c = self.cluster
        self.prepare()
        marca = c.home / "instancia"
        identidad = ["123", str(c.data), "1000"]

        def ejecutar(*args):
            self.assertTrue(marca.is_file())
            self.assertNotEqual(marca.read_text(), json.dumps(identidad))

        with (patch.object(pg, "check_socket"), patch.object(pg, "require"),
              patch.object(c, "_check_settings"), patch.object(c, "_verify_server"),
              patch.object(c, "_run", side_effect=ejecutar), patch.object(c, "_stop") as stop,
              patch.object(c, "_pid", side_effect=[None, 123, 123]),
              patch.object(c, "_instance", return_value=identidad)):
            self.assertTrue(c.start(managed=True))
            self.assertEqual(json.loads(marca.read_text()), identidad)
            self.assertTrue(c.stop(managed=True))
            self.assertFalse(c.start(managed=True))
            self.assertFalse(c.stop(managed=True))
            self.assertFalse(marca.exists())
            stop.assert_called_once()

    @unittest.skipUnless(find_spec("django") and find_spec("psycopg"), "Faltan Django o psycopg")
    def test_pending_store_postgresql(self):
        output = self._isolated_case("pruebas.almacen_pendientes_case")
        self.assertIn("5 carreras · 3 cortes · 5 vínculos únicos", output)

    @unittest.skipUnless(find_spec("django") and find_spec("psycopg"), "Faltan Django o psycopg")
    def test_portal_activation_concurrent(self):
        output = self._isolated_case("pruebas.portal_case")
        self.assertIn("D07 · 4 raíces · 6 movimientos · 1 tema · 2 vínculos · 4 acuses recuperados", output)

    @unittest.skipUnless(find_spec("django") and find_spec("psycopg"), "Faltan Django o psycopg")
    def test_retry_before_release(self):
        output = self._isolated_case("pruebas.reintento_concurrente_case")
        self.assertIn("Reintento primero · Maia y Sol · 2 ejecuciones · 200 tokens", output)

    @unittest.skipUnless(find_spec("django") and find_spec("psycopg"), "Faltan Django o psycopg")
    def test_release_before_retry(self):
        output = self._isolated_case("pruebas.reintento_concurrente_case", "--cesion-primero")
        self.assertIn("Cesión primero · Maia y Sol · 2 ejecuciones · 200 tokens", output)

    def _isolated_case(self, module, *extra):
        self.prepare()
        try:
            pg.require("pg_ctl", "psql")
            pg.check_socket(self.cluster.home)
        except pg.Unavailable as exc:
            self.skipTest(str(exc))
        self.addCleanup(self.cluster.stop)
        self.assertTrue(self.cluster.start())
        result = subprocess.run(
            [sys.executable, "-B", "-W", "error", "-m", module,
             self.root, "--postgresql", *extra], cwd=pg.ROOT, capture_output=True, text=True, timeout=60,
            env={"PATH": os.defpath, "TMPDIR": str(self.root), "LA_HORDA_SOLO_FICTICIOS": "1"})
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_server_cycle(self):
        c = self.cluster
        params = self.prepare()
        try:
            pg.require("pg_ctl", "psql")
            pg.check_socket(c.home)
        except pg.Unavailable as exc:
            self.skipTest(str(exc))
        self.addCleanup(c.stop)
        self.assertTrue(c.start())
        pid = c._pid(params)
        self.assertFalse(c.start())
        self.assertEqual(c._pid(params), pid)
        self.assertEqual(c.query("SELECT inet_server_addr() IS NULL"), "t")
        self.assertEqual(c.query("SHOW listen_addresses"), "")
        c.query("CREATE TABLE muestra AS SELECT 763 AS n")
        self.assertTrue(c.stop())
        self.assertFalse(c.stop())
        self.assertTrue(c.start())
        self.assertEqual(c.query("SELECT n FROM muestra"), "763")
        self.assertTrue(c.stop())
        self.assertIsNone(c._pid(params))
