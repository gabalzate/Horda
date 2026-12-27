"""Pruebas del comprobador de La Horda con raíces privadas y casos ficticios."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from herramientas import ronda, taller8
from herramientas.duodecima import plan, validacion as v


_RUTA = "pruebas/test_ejecutor.py"
_CASO = """import os, unittest
from pathlib import Path
class Local(unittest.TestCase):
    def test_solo_copia(self):
        self.assertNotIn("ANTERIOR", os.environ)
        self.assertEqual(os.environ["LA_HORDA_SOLO_FICTICIOS"], "1")
        self.assertEqual(Path.home().parent, Path.cwd().parent)
        self.assertEqual(Path(os.environ["TMPDIR"]).stat().st_mode & 0o777, 0o700)
        self.assertFalse(Path(".privado").exists())
        self.assertFalse(Path("relevos-locales").exists())
        Path("resultado-ficticio").touch()
"""


class ValidacionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.tareas = plan.cargar(iniciada=True)
        for name in ("PLAN.txt", "piloto", ".privado", *self.tareas["J26"].archivos):
            p = self.root / name
            p.parent.mkdir(exist_ok=True, parents=True)
            p.write_text(_CASO if name == _RUTA else "# ficticio\n")
        self.ventana = self.enterContext(patch.object(v.recursos, "comprobar_ventana"))
        self.enterContext(patch.object(v.recursos, "sample", return_value={"action": "run"}))
        self.enterContext(patch.dict(os.environ, ANTERIOR="no-heredar"))
        self.hasta = time.time() + 40

    def caso(self, clave="J26", **kwargs):
        info = v.comprobar(self.root, self.tareas[clave], self.hasta, **kwargs)
        self.assertFalse(list(self.root.glob(".v-*")))
        self.assertNotIn("no-heredar", json.dumps(info))
        self.assertEqual(info["ok"], info["estado"] == "ok")
        return info

    def propuesta(self, texto):
        rutas = self.tareas["J26"].archivos
        base = {n: taller8.digest((self.root / n).read_bytes()) for n in rutas}
        return dict(id="J26", base=base, cambios={_RUTA: texto},
                    huellas={_RUTA: taller8.digest(texto.encode())})

    def test_solo_tareas_con_pruebas_y_regresion(self):
        self.assertEqual(set(v.CASOS), {k for k, t in self.tareas.items() if t.archivos} | {"Z01"})
        cargador = unittest.TestLoader()
        for clave, nombres in v.CASOS.items():
            if clave != "Z01":
                with self.subTest(clave=clave):
                    self.assertGreaterEqual(cargador.loadTestsFromNames(nombres).countTestCases(), len(nombres))
        self.assertEqual(cargador.errors, [])
        for clave in ("J20", "D05", "D09"):
            self.assertEqual(v.CASOS[clave][0], v._pg(v.postgres.CICLO))
        self.assertEqual(v.CASOS["J20"][1], v._pg(v.postgres.J20))
        self.assertIn(v._pg("test_retry_before_release"), v.CASOS["D09"])
        self.assertIn(v._pg("test_release_before_retry"), v.CASOS["D09"])
        self.assertEqual(self.caso("J38")["estado"], "bloqueada")
        self.ventana.assert_not_called()

    def test_aislamiento_y_resultado_acotado(self):
        info = self.caso()
        self.assertTrue(info["ok"], info)
        self.assertEqual(info["ejecutadas"], 1)
        self.assertFalse((self.root / "resultado-ficticio").exists())
        self.assertEqual(info["version"], v.version(self.root, self.tareas["J26"]))

    def test_se_prueba_el_cambio_sin_publicarlo(self):
        error = _CASO + '        self.fail("detalle-privado")\n'
        propuesta = self.propuesta(error)
        info = self.caso(propuesta=propuesta)
        self.assertEqual(info["estado"], "fallo")
        self.assertIn("test_solo_copia", info["detalle"])
        self.assertNotIn("detalle-privado", json.dumps(info))
        self.assertEqual((self.root / _RUTA).read_text(), _CASO)
        self.assertNotEqual(info["version"], v.version(self.root, self.tareas["J26"]))
        (self.root / _RUTA).write_text(error)
        self.assertEqual(info["version"], v.version(self.root, self.tareas["J26"]))

    def test_rechaza_propuesta_ajena_o_alterada(self):
        p = self.propuesta(_CASO + "# cambio\n")
        with patch.object(v, "_ejecutar") as ejecutar:
            self.assertFalse(self.caso(propuesta=dict(p, id="J28"))["ok"])
            p["cambios"][_RUTA] += "# otro cambio\n"
            self.assertFalse(self.caso(propuesta=p)["ok"])
            ejecutar.assert_not_called()

    def test_omision_no_confirma_ni_reenvia_contenido(self):
        (self.root / _RUTA).write_text(_CASO + '        self.skipTest("detalle-privado")\n')
        info = self.caso()
        self.assertEqual(info["estado"], "bloqueada")
        self.assertNotIn("detalle-privado", json.dumps(info))
        self.assertEqual(len(info["omitidas"]), 1)

    def test_sin_ciclo_postgresql_se_interrumpe_la_serie(self):
        (self.root / "pruebas/test_postgresql.py").write_text(
            'import unittest\nclass ClusterTests(unittest.TestCase):\n'
            '    def test_server_cycle(self): self.skipTest("socket")\n'
            '    def test_retry_before_release(self): self.fail("no iniciar")\n'
            '    def test_release_before_retry(self): self.fail("no iniciar")\n')
        info = self.caso("D09")
        self.assertEqual((info["estado"], info["ejecutadas"]), ("bloqueada", 1))
        self.assertFalse(info["fallidas"])
        self.assertEqual(info["omitidas"], [v.CASOS["D09"][0]])

    def test_presion_temporal_admite_reintento(self):
        self.ventana.side_effect = v.recursos.Unsafe("presión")
        with patch.object(v.subprocess, "Popen") as abrir:
            self.assertEqual(self.caso()["estado"], "interrumpida")
            abrir.assert_not_called()

    def test_datos_de_subprueba_quedan_en_la_copia(self):
        (self.root / _RUTA).write_text(_CASO + '        with self.subTest(k="detalle-privado"):\n'
                                       '            self.fail("prueba")\n')
        info = self.caso()
        self.assertEqual(info["estado"], "fallo")
        self.assertNotIn("detalle-privado", json.dumps(info))

    def test_no_valen_salida_cero_ni_serie_vacia(self):
        for codigo in ("raise SystemExit(0)", "# vacío"):
            (self.root / _RUTA).write_text(codigo)
            self.assertEqual(self.caso()["estado"], "error")

    def test_cambio_de_version_interrumpe_el_cierre(self):
        def cambiar(*args):
            (self.root / _RUTA).write_text(_CASO + "# nueva base")
            return "ok", "superada", {}
        with patch.object(v, "_ejecutar", side_effect=cambiar):
            self.assertEqual(self.caso()["estado"], "caducada")

    def test_serie_ocupada_o_sin_tiempo_no_inicia_hijos(self):
        ruta = self.root / v.postgres.RUTA
        ruta.parent.mkdir(parents=True)
        with patch.object(v.subprocess, "Popen") as abrir:
            with ronda.coordinator(ruta.with_suffix(".lock")):
                self.assertEqual(self.caso()["estado"], "ocupada")
            self.assertEqual(self.caso(cancelar=lambda: True)["estado"], "interrumpida")
            self.hasta = time.time() - 1
            self.assertEqual(self.caso()["estado"], "expirada")
            abrir.assert_not_called()

    def test_interrupcion_limpia_el_grupo_de_pruebas(self):
        with patch.object(v.subprocess, "Popen") as abrir, patch.object(v.os, "killpg") as grupo:
            proceso = abrir.return_value.__enter__.return_value
            proceso.pid = 2399
            proceso.poll.return_value = None
            proceso.wait.side_effect = [v.subprocess.TimeoutExpired("prueba", 1), 0, 0]
            estados = iter((False, False, True))
            info = self.caso(cancelar=lambda: next(estados))
            self.assertEqual(info["estado"], "interrumpida")
            self.assertTrue(abrir.call_args.kwargs["start_new_session"])
            self.assertLessEqual(proceso.wait.call_args_list[0].kwargs["timeout"], 1)
            self.assertEqual(grupo.call_args_list[0].args, (2399, v.signal.SIGINT))
            self.assertEqual(grupo.call_args_list[-1].args, (2399, v.signal.SIGKILL))

    def test_bases_separadas_no_se_buscan_fuera_del_temporal(self):
        ruta = self.root / "t/base/.postgresql-ensayo/datos/postmaster.pid"
        ruta.parent.mkdir(parents=True)
        ruta.touch()
        with patch.object(v.postgresql, "Cluster") as cluster:
            v._limpiar(self.root / "t")
            cluster.assert_called_once_with(self.root / "t/base")
            cluster.return_value.stop.assert_called_once_with()

    def test_regresion_requiere_tambien_el_tablero(self):
        for nombre in ("AGENTS.md", "README.md", "equipo", str(taller8.ACUERDOS),
                       str(taller8.ACUERDOS.with_name("REVISION.md")), "docs/equipo/octava.md",
                       "despliegue/capacidad.py", "herramientas/tablero.py"):
            p = self.root / nombre
            p.parent.mkdir(exist_ok=True, parents=True)
            p.write_text("# temporal")
        fuentes = v._fuentes(self.root, self.tareas["Z01"], None)
        self.assertFalse(any(n.startswith("relevos-locales/") for n in fuentes))
        self.assertIn(str(taller8.ACUERDOS), fuentes)
        self.assertIn(str(taller8.ACUERDOS.with_name("REVISION.md")), fuentes)
        fichero = self.root / "herramientas/tablero.py"
        for n, estado in ((0, "ok"), (1, "fallo")):
            fichero.write_text(f"def board(root, orden): return {n}")
            (self.root / _RUTA).write_text("import unittest\nclass Ficticia(unittest.TestCase):\n"
                                           "    def test_una(self): pass\n")
            self.assertEqual(self.caso("Z01")["estado"], estado)
