"""Probar la evidencia en copias desechables, sin servidores ni modelos."""
from copy import deepcopy
import json
from pathlib import Path
import os
from subprocess import TimeoutExpired
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from herramientas.undecima import taller, validacion as v


class ValidacionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.ruta = self.root/v.RUTA
        self.almacen = self.root/taller.BASE/"objetos"
        self.almacen.mkdir(parents=True)
        self.meta = dict(start=1, signature="b"*64, published={}, decisions={})
        for prueba in v.PRUEBAS:
            for n in v._huellas({}, prueba):
                self.publicar(n)
        self.publicar("servidor/investigacion/migrations/0001_initial.py")
        self.publicar("servidor/agentes/mercado.py")
        self.publicar("pruebas/test_extra.py")

    def publicar(self, name):
        contenido = f"# Ficticio · {name}\n".encode()
        key = taller.digest(contenido)
        (self.almacen/key).write_bytes(contenido)
        self.meta["published"][name] = key

    def serie(self):
        with patch.object(v, "_probar", return_value=10):
            return v.ejecutar(self.root, self.meta)

    def test_copia_privada_publicada_sin_piloto(self):
        original = deepcopy(self.meta)
        def comprobar(python, nombre, copia, tmp, limite):
            self.assertEqual(python, self.root/".venv/bin/python")
            self.assertTrue(0 < limite <= (90 if nombre.endswith(v._PORTAL) else v.LIMITE))
            self.assertEqual(tmp.parent, copia.parent)
            self.assertEqual(tmp.parent.parent, self.root)
            self.assertEqual(tmp.parent.stat().st_mode & 0o777, 0o700)
            self.assertFalse((copia/"piloto").exists())
            self.assertFalse((copia/"pruebas/test_extra.py").exists())
            self.assertFalse((copia/".postgresql-ensayo").exists())
            for path in copia.rglob("*.py"):
                key = self.meta["published"][str(path.relative_to(copia))]
                self.assertEqual(taller.digest(path.read_bytes()), key)
            if "StoragePostgresTests" in nombre:
                self.assertTrue((copia/"servidor/administracion/vistas.py").is_file())
            if nombre.endswith(v._PORTAL):
                for archivo in ("pruebas/portal_case.py", "pruebas/graph_case.py", "pruebas/temporal8.py",
                                "servidor/administracion/templates/portal/nueva.html",
                                "servidor/administracion/locale/en/LC_MESSAGES/django.mo"):
                    self.assertTrue((copia/archivo).is_file())
            if "PortadaTests" in nombre:
                self.assertTrue((copia/"herramientas/entorno.py").is_file())
                self.assertTrue((copia/"herramientas/undecima/test_portada.py").is_file())
            return 10
        with (patch.object(v.recursos8, "sample", return_value={"action": "run"}),
              patch.object(v, "_esperar", side_effect=comprobar) as run):
            informe = v.ejecutar(self.root, self.meta)
        self.assertEqual(run.call_count, len(v.PRUEBAS))
        self.assertFalse(list(self.root.glob(".pg-*")))
        self.assertTrue(all(item["estado"] == "ok" for item in informe["pruebas"].values()))
        self.assertEqual(self.meta, original)
        self.assertEqual(v.leer(self.root, self.meta), informe)

    def test_vigencia_independiente_de_cada_caso_y_alta_de_migracion(self):
        informe = self.serie()
        pub = self.meta["published"]
        pub["servidor/agentes/mercado.py"] = "a"*64
        self.assertEqual(v.leer(self.root, self.meta), informe)
        pub["servidor/investigacion/history.py"] = "c"*64
        def vencidas():
            pruebas = v.leer(self.root, self.meta)["pruebas"]
            return {k for k, t in pruebas.items() if not t["vigente"]}
        self.assertEqual(vencidas(), {v._PORTAL, "test_activation_concurrent", "test_history_postgresql"})
        pub["servidor/agentes/migrations/0010_extra.py"] = taller.ABSENT
        self.assertNotIn("test_agent_schema_concurrent", vencidas())
        pub["servidor/agentes/migrations/0010_extra.py"] = "d"*64
        self.assertIn("test_agent_schema_concurrent", vencidas())
        self.assertIn("repetir", v.contexto(self.root, self.meta))
        self.assertIn("N10-D14", v.contexto(self.root, self.meta))
        self.assertIn(str(v.RUTA), v.contexto(self.root, self.meta))
        self.assertIn("N10-D07", v.contexto(self.root, self.meta))

    def test_fallos_omisiones_y_tiempos_sin_filtrar_trazas(self):
        respuestas = (11, 14, 21, OSError("SECRETO"), 10, 15, 18, 10)
        with patch.object(v, "_probar", side_effect=respuestas):
            informe = v.ejecutar(self.root, self.meta)
        self.assertEqual([i["estado"] for i in informe["pruebas"].values()],
                         ["fallo", "omitida", "expirada", "error", "ok", "omitida", "expirada", "ok"])
        self.assertNotIn("SECRETO", self.ruta.read_text())
        self.assertIn("sockets Unix", v.contexto(self.root, self.meta))
        self.assertFalse(self.meta["decisions"])

    def test_informe_parcial_si_se_interrumpe_una_prueba(self):
        with patch.object(v, "_probar", side_effect=(10, KeyboardInterrupt)):
            with self.assertRaises(KeyboardInterrupt):
                v.ejecutar(self.root, self.meta)
        items = v.leer(self.root, self.meta)["pruebas"]
        self.assertEqual(items[v._PORTAL]["estado"], "ok")
        self.assertEqual(items["test_agent_schema_concurrent"]["estado"], "pendiente")

    def test_rechaza_informe_ajeno_incompleto_o_con_texto_libre(self):
        self.assertEqual(v.contexto(self.root, self.meta), "")
        original = self.serie()
        self.assertEqual(v.leer(self.root, dict(self.meta, start=99)), {})
        self.assertEqual(v.leer(self.root, dict(self.meta, signature="f"*64)), {})
        self.ruta.write_text("{")
        self.assertEqual(v.leer(self.root, self.meta), {})
        original["pruebas"]["test_activation_concurrent"]["detalle"] = "Texto ajeno"
        self.ruta.write_text(json.dumps(original))
        self.assertEqual(v.contexto(self.root, self.meta), "")
        otro = self.root/"otro"
        self.ruta.rename(otro)
        self.ruta.symlink_to(otro)
        self.assertEqual(v.leer(self.root, self.meta), {})

    def test_si_falta_un_objeto_el_resto_continua(self):
        (self.almacen/self.meta["published"]["pruebas/test_storage_postgres.py"]).unlink()
        with (patch.object(v.recursos8, "sample", return_value={"action": "run"}),
              patch.object(v, "_esperar", return_value=10) as run):
            informe = v.ejecutar(self.root, self.meta)
        self.assertEqual(run.call_count, len(v.PRUEBAS)-2)
        self.assertEqual(informe["pruebas"]["test_activation_concurrent"]["estado"], "error")
        self.assertEqual(informe["pruebas"]["test_history_postgresql"]["estado"], "ok")
        self.assertFalse(list(self.root.glob(".pg-*")))

    def test_sin_recursos_o_sin_tiempo_no_lanza_pruebas(self):
        with (patch.object(v.recursos8, "sample", return_value={"action": "stop"}),
              patch.object(v, "_esperar") as run):
            datos = v.ejecutar(self.root, self.meta)
            self.assertTrue(all(p["estado"] == "omitida" for p in datos["pruebas"].values()))
            with patch.object(v, "TOTAL", 0):
                datos = v.ejecutar(self.root, self.meta)
            self.assertTrue(all(p["estado"] == "expirada" for p in datos["pruebas"].values()))
            run.assert_not_called()

    def test_sin_credenciales_ni_salida_del_proceso(self):
        with (patch.dict(os.environ, {"PGHOST": "ejemplo", "NAN_API_KEY": "reservada"}),
              patch.object(v.subprocess, "Popen") as lanzar):
            proc = lanzar.return_value.__enter__.return_value
            proc.wait.return_value = 0
            self.assertEqual(v._esperar("python", "caso", self.root, self.root, 3), 20)
            kwargs = lanzar.call_args.kwargs
            self.assertTrue(kwargs["start_new_session"])
            self.assertNotIn("PGHOST", kwargs["env"])
            self.assertNotIn("NAN_API_KEY", kwargs["env"])
            self.assertEqual(kwargs["env"]["TMPDIR"], str(self.root))
            self.assertEqual(kwargs["stderr"], v.subprocess.DEVNULL)
            self.assertEqual(kwargs["stdout"], v.subprocess.DEVNULL)

    def test_tiempo_agotado_termina_solo_el_grupo_propio(self):
        with (patch.object(v.subprocess, "Popen") as lanzar, patch.object(v.os, "killpg") as parar):
            proc = lanzar.return_value.__enter__.return_value
            proc.wait.side_effect = [TimeoutExpired("caso", 2), 1]
            proc.pid = 123
            proc.poll.return_value = None
            self.assertEqual(v._esperar("python", "caso", self.root, self.root, 2), 21)
            parar.assert_called_once_with(123, v.signal.SIGINT)

    def test_interprete_distingue_exito_fallo_omision_y_ausencia(self):
        (self.root/"doble.py").write_text("""
import unittest
class Doble(unittest.TestCase):
    def test_ok(self): pass
    def test_skip(self): self.skipTest('sockets Unix')
    def test_fail(self): self.fail('datos privados')
""")
        for nombre, codigo in (("test_ok", 10), ("test_skip", 14), ("test_fail", 11), ("test_falta", 19)):
            with self.subTest(nombre=nombre):
                self.assertEqual(v._esperar(sys.executable, "doble.Doble."+nombre, self.root, self.root, 8), codigo)

    def test_primero_el_portal_y_vigencia_independiente(self):
        self.assertEqual(next(iter(v.PRUEBAS)), v._PORTAL)
        informe = self.serie()
        self.assertEqual(informe["pruebas"][v._PORTAL]["casos"], ["N10-D07"])
        pub = self.meta["published"]
        for archivo in ("pruebas/portal_case.py", "pruebas/paginacion_case.py",
                        "servidor/administracion/templates/portal/entrar.html"):
            with self.subTest(archivo=archivo), patch.dict(pub, {archivo: "c"*64}):
                datos = v.leer(self.root, self.meta)
                self.assertEqual([k for k, t in datos["pruebas"].items() if not t["vigente"]], [v._PORTAL])
