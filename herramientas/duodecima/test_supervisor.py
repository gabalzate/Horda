"""La Horda · Supervisores con cerrojos y procesos locales, sin acceso a proveedores."""
from contextlib import ExitStack, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from unittest.mock import patch

from herramientas import jornada, ronda
from herramientas.duodecima import clientes, encargos, flujo, plan, recursos, supervisor


class SupervisorTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.reg = flujo.Registro(self.root)
        self.tareas = plan.cargar(iniciada=True)
        for ruta in (*self.tareas["J26"].archivos, "PLAN.txt", "piloto"):
            path = self.root / ruta
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("version = 1\n")
        (self.root / "pruebas/test_ejecutor.py").write_text(
            "import unittest\nclass Caso(unittest.TestCase):\n    def test_uno(self):\n"
            "        self.assertIn(2, [1, 2])\n")
        g = recursos.GiB
        self.s = dict(used_pct=50, total=14*g, available=7*g, current=g, high=5*g, max=6*g,
                      tmp_free=5*g, disk_free=40*g, tmp_inodes=9000, disk_inodes=9000,
                      parent_pct=0, parent_free=7*g, pressure=0, group_pressure=0,
                      action="run", oom_kill=0, peak=g, scope_current=50*recursos.MiB)
        self.ahora = time.time()
        self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(patch.object(recursos, "sample", return_value=self.s))
        self.enterContext(patch.object(clientes, "_preparar", side_effect=self.ficticio))

    def ficticio(self, rol, trabajo, prompt, tmp, archivos):
        respuesta = "Se verificó la copia local con una prueba ficticia.\nAPROBAR"
        script = ""
        if rol == "claude-kit":
            script = "from pathlib import Path\nPath('kit/ejecutor.py').write_text('version = 2\\n')\n"
            respuesta = json.dumps(dict(subtype="success", result=respuesta, usage=dict(input_tokens=2, output_tokens=3)))
        return [sys.executable, "-I", "-B", "-c", script + f"print({respuesta!r})"], {}, b"prueba", {}

    def abrir(self, rol=flujo.PRIMERO, *, stack=None, reanudar=False, ahora=None):
        if stack is None:
            stack = self.enterContext(ExitStack())
        return supervisor.iniciar(self.reg, self.tareas, rol, reanudar, stack, "firma", ahora or self.ahora)

    def contratos(self):
        m, _ = self.abrir()
        m["vigentes"] = ["CA", "CB", "C2", "C3", "J20"]
        m["postgres"] = ["pg-j20"]
        self.reg.guardar(m)
        return m

    def reservar(self, rol):
        return supervisor.reservar(self.reg, self.tareas, rol, self.s, "firma")

    def ejecutar(self, rol, m, q):
        supervisor.trabajo(self.reg, self.tareas, rol, m, q, (), lambda: False)

    def test_un_plazo_y_una_ventana_por_cola(self):
        with self.assertRaises(jornada.Halt):
            self.abrir("kimi")
        self.assertFalse(self.reg.meta.exists())
        m, _ = self.abrir()
        self.assertEqual(m["end"], self.ahora + 28800)
        self.assertEqual(self.abrir(), (None, ()))
        segundo, _ = self.abrir("kimi", ahora=self.ahora+400)
        self.assertEqual(segundo["end"], m["end"])
        self.assertEqual(supervisor.activos(self.reg), {"astra-1a", "kimi"})

    def test_pausa_global_no_amplia_el_plazo_incluso_en_el_cierre(self):
        with ExitStack() as stack:
            m, _ = self.abrir(stack=stack)
            supervisor.pausa(self.reg)
            with self.assertRaises(jornada.Halt), ExitStack() as fallo:
                self.abrir("astra-3", stack=fallo)
        with self.assertRaises(jornada.Halt), ExitStack() as intento:
            self.abrir(stack=intento)
        segundo, _ = self.abrir(reanudar=True, ahora=m["end"]-10)
        self.assertEqual(segundo["end"], m["end"])
        self.assertNotIn("detener", segundo)

    def test_de_programacion_a_repeticion_en_dos_copias(self):
        self.contratos()
        for rol in ("claude-kit", "astra-2", "astra-3"):
            self.abrir(rol)
        for rol, paso in (("claude-kit", "programar"), ("astra-1a", "integrar"),
                          ("astra-2", "revisar"), ("astra-3", "probar_copia"),
                          ("astra-3", "publicar"), ("astra-1a", "probar_principal"),
                          ("astra-1a", "validar")):
            q, m, _ = self.reservar(rol)
            self.assertEqual((q["id"], q["paso"]), ("J26", paso), m["historial"][-1:])
            self.ejecutar(rol, m, q)
            self.assertNotIn(rol, self.reg.leer()["cola"])
        final = self.reg.leer()
        self.assertEqual(final["estado"]["J26"], "cerrada")
        self.assertEqual(final["numero"], 1)
        self.assertEqual((self.root / "kit/ejecutor.py").read_text(), "version = 2\n")
        for clave in ("copia/respuesta-incierta", "respuesta-incierta"):
            informe = self.reg.recuperar(final["justificantes"][clave]["objeto"])
            self.assertTrue(informe["ok"])
            self.assertEqual(informe["ejecutadas"], 1)

    def test_desconexion_tras_captura_no_repite_llamada(self):
        self.contratos()
        with ExitStack() as stack:
            self.abrir("claude-kit", stack=stack)
            q, m, _ = self.reservar("claude-kit")
            encargos.ejecutar(self.reg, m, self.tareas, "claude-kit", q, (), lambda: False)
        self.reservar("astra-1a")
        self.assertNotIn("claude-kit", self.reg.leer()["cola"])
        self.abrir("claude-kit")
        with patch.object(clientes, "lanzar", side_effect=AssertionError):
            supervisor.recuperar_turno(self.reg, self.tareas, "claude-kit")
        self.assertEqual(self.reg.leer()["estado"]["J26"], "entregada")

    def test_reanudar_cambios_parciales_sin_publicarlos(self):
        self.contratos()
        self.abrir("claude-kit")
        q, m, _ = self.reservar("claude-kit")
        carpeta, _ = encargos.preparar(self.reg, m, self.tareas, q)
        (carpeta / "kit/ejecutor.py").write_text("version = 3\n")
        supervisor.recuperar_turno(self.reg, self.tareas, "claude-kit")
        q, m, _ = self.reservar("claude-kit")
        nuevo, _ = encargos.preparar(self.reg, m, self.tareas, q)
        self.assertNotEqual(nuevo, carpeta)
        self.assertEqual((nuevo / "kit/ejecutor.py").read_text(), "version = 3\n")
        self.assertEqual((self.root / "kit/ejecutor.py").read_text(), "version = 1\n")
        self.assertNotIn("J26", m["propuestas"])

    def test_cuota_libera_la_reserva_y_no_reproduce_la_respuesta(self):
        self.contratos()
        self.abrir("claude-kit")
        q, m, _ = self.reservar("claude-kit")
        with patch.object(encargos, "ejecutar", side_effect=jornada.Halt("Cuota agotada")):
            with self.assertRaises(jornada.Halt):
                self.ejecutar("claude-kit", m, q)
        self.assertNotIn("claude-kit", self.reg.leer()["cola"])
        self.assertEqual(self.reservar("claude-kit")[0]["id"], "J26")

    def test_postgres_ocupado_aplaza_solo_la_comprobacion(self):
        m = self.contratos()
        del m["postgres"]
        self.reg.guardar(m)
        self.abrir("astra-3")
        q, m, _ = self.reservar("astra-3")
        self.assertEqual(q["paso"], "postgres")
        with patch.object(supervisor.postgres, "ejecutar", side_effect=BlockingIOError):
            self.ejecutar("astra-3", m, q)
        self.assertIsNone(self.reservar("astra-3")[0])
        self.assertIn("C3", self.reg.leer()["vigentes"])
        self.assertNotIn("C3", self.reg.leer()["estado"])

    def test_prueba_huerfana_sale_del_cupo(self):
        m = self.contratos()
        m["cola"]["astra-2"] = dict(turno="0"*32, id="J26", paso="probar_principal")
        self.assertTrue(supervisor.liberar_huerfanos(m, {flujo.PRIMERO}, time.time()))
        self.assertFalse(m["cola"])
        self.assertFalse(m.get("pendientes"))

    def test_presion_prioriza_integracion_y_parada_global(self):
        m = self.contratos()
        m["cola"] = {r: dict(inicio=5) for r in ("astra-3", "kimi")}
        supervisor.registrar_recursos(m, dict(self.s, action="reduce"), "kimi", 10)
        self.assertTrue(m["cola"]["kimi"]["retirar"])
        self.assertNotIn("retirar", m["cola"]["astra-3"])
        supervisor.registrar_recursos(m, dict(self.s, action="stop", reason="Presión"), "kimi", 12)
        self.assertEqual(m["detener"], "Presión")
