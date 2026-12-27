"""La Horda · Terminales sobre una jornada temporal, sin agentes ni servicios."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from herramientas import jornada, ronda
from herramientas.duodecima import clientes, consola, flujo, metricas, plan, supervisor


class ConsolaTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.reg = flujo.Registro(self.root)
        self.ahora = 10000
        self.m = flujo.nuevo(self.root, self.ahora, "firma")
        self.out = self.enterContext(redirect_stdout(StringIO()))
        self.err = self.enterContext(redirect_stderr(StringIO()))
        self.enterContext(patch.object(sys, "dont_write_bytecode", True))
        self.main = runpy.run_path(str(jornada.ROOT / "duodecima"))["main"]
        self.main.__globals__["__file__"] = str(self.root / "duodecima")
        self.enterContext(patch.object(os, "chdir"))
        self.enterContext(patch.object(os, "umask"))
        self.enterContext(patch.object(consola.time, "time", return_value=self.ahora + 10))
        self.dormir = self.enterContext(patch.object(consola.time, "sleep",
                                                     side_effect=AssertionError("Espera inesperada")))
        self.iniciar = self.enterContext(patch.object(consola.subprocess, "Popen",
                                                      side_effect=AssertionError("Proceso inesperado")))
        self.comprobar = self.enterContext(patch.object(clientes, "comprobar", return_value=""))
        self.enterContext(patch.object(supervisor, "supervisar", side_effect=AssertionError("Supervisor")))

    def guardar(self):
        with self.reg.control():
            self.reg.guardar(self.m)

    def test_consultas_antes_de_iniciar_no_crean_registro(self):
        for args in (["--estado"], ["--seguir"], ["--seguir", "kimi"], ["--nan"], ["--comandos"]):
            self.assertEqual(self.main(args), 0)
        self.assertIn("sin iniciar", self.out.getvalue())
        self.assertIn("PLAZO COMPARTIDO ACTIVO", self.out.getvalue())
        comandos = [s for s in self.out.getvalue().splitlines() if s.startswith("./duodecima ")]
        self.assertEqual(comandos, ["./duodecima " + rol for rol in plan.ROLES])
        self.assertEqual([llamada.args[0] for llamada in self.comprobar.call_args_list], list(plan.NAN))
        self.assertFalse(self.reg.base.exists())
        self.iniciar.assert_not_called()

    def test_argumentos_incompatibles_fallan_antes_de_arrancar(self):
        for args in (["--inexistente"], ["--reanudar"], ["--seguir", "--detener"],
                     ["--estado", "kimi"], ["--supervisor"], ["--reanudar", "astra-2"],
                     ["--seguir", "--reanudar", "astra-1a"], ["qwen4"]):
            with self.subTest(args=args), self.assertRaises(SystemExit) as fin:
                self.main(args)
            self.assertEqual(fin.exception.code, 2)
        self.assertFalse(self.reg.base.exists())
        self.iniciar.assert_not_called()

    def test_tablero_individual_y_global(self):
        flujo.actualizar(self.m, "kimi", "J29 · programar", self.ahora)
        self.m["usos"]["kimi"] = 1200
        self.m["historial"] = [dict(rol="kimi", resultado="entregada", respuesta="ref"),
                               dict(rol="astra-3", resultado="publicada"),
                               dict(rol="astra-3", resultado="publicación recuperada")]
        self.m["maximos"] = dict(ram=80, grupo=2**30, tmp_free=5*2**30, disk_free=30*2**30)
        self.m["estado"]["D05"] = "bloqueada"
        self.m["incidencias"]["D05"] = "Falta\nseñal\033[1m"
        metricas.registrar(self.m, "kimi", self.ahora, "dependencia")
        metricas.registrar(self.m, "kimi", self.ahora+2, "trabajo")
        self.guardar()
        anterior = self.reg.meta.read_bytes()
        with ronda.coordinator(self.reg.bloqueo("kimi")):
            self.assertEqual(self.main(["--estado"]), 0)
            solo = "\n".join(consola.estado(self.reg, self.m, solo="kimi"))
        self.assertIn("J29 · programar · 10 s", solo)
        self.assertIn("1200 tokens declarados", solo)
        self.assertNotIn("astra-3", solo)
        texto = self.out.getvalue()
        for dato in ("Espera 20.0 %", "ocupación 80.0 %", "Pico RAM 80.0 %", "Falta señal",
                     "1024 MiB", "2 publicaciones"):
            self.assertIn(dato, texto)
        self.assertNotIn("\033", texto)
        self.assertEqual(self.reg.meta.read_bytes(), anterior)

    def test_pausa_individual_y_global_sin_alterar_el_plazo(self):
        self.guardar()
        self.assertEqual(self.main(["--detener", "kimi"]), 0)
        self.assertEqual(self.reg.leer()["pausas"], ["kimi"])
        self.assertNotIn("detener", self.reg.leer())
        self.assertEqual(self.main(["--detener"]), 0)
        self.assertEqual(self.main(["--estado"]), 0)
        self.assertIn("astra-1a --reanudar", self.out.getvalue())
        self.assertEqual(self.reg.leer()["end"], self.m["end"])
        self.iniciar.assert_not_called()

    def test_ventana_duplicada_observa_sin_interrumpir(self):
        self.guardar()
        original = self.reg.meta.read_bytes()
        with (ronda.coordinator(self.reg.bloqueo("kimi")),
              patch.object(consola, "observar", return_value=0) as observar):
            self.assertEqual(consola.seguir(self.reg, "kimi"), 0)
            observar.assert_called_once_with(self.reg, "kimi")
        self.comprobar.assert_not_called()
        self.iniciar.assert_not_called()
        self.assertEqual(self.reg.meta.read_bytes(), original)

    def test_interrumpir_seguimiento_no_pausa_la_cola(self):
        self.guardar()
        anterior = self.reg.meta.read_bytes()
        self.dormir.side_effect = KeyboardInterrupt
        with ronda.coordinator(self.reg.bloqueo("kimi")):
            self.assertEqual(self.main(["--seguir", "kimi"]), 130)
        self.assertEqual(self.reg.meta.read_bytes(), anterior)
        self.iniciar.assert_not_called()

    def test_interrumpir_terminal_propietaria_pausa_solo_su_cola(self):
        self.guardar()
        proceso = Mock()
        proceso.poll.return_value = None
        self.iniciar.side_effect = [proceso]
        self.dormir.side_effect = KeyboardInterrupt
        with patch.object(self.reg, "activo", side_effect=[False, True]):
            self.assertEqual(consola.seguir(self.reg, "kimi"), 130)
        self.assertEqual(self.reg.leer()["pausas"], ["kimi"])
        self.assertNotIn("detener", self.reg.leer())
        proceso.terminate.assert_not_called()

    def test_orden_plazo_y_pausa_bloquean_arranque(self):
        with self.assertRaisesRegex(jornada.Halt, "Abre primero"):
            consola.seguir(self.reg, "kimi")
        with self.assertRaises(jornada.Halt):
            consola.seguir(self.reg, flujo.PRIMERO, True)
        self.m["detener"] = "presión"
        self.guardar()
        with self.assertRaisesRegex(jornada.Halt, "pausa"):
            consola.seguir(self.reg, flujo.PRIMERO)
        with patch.object(consola.time, "time", return_value=self.m["end"]):
            with self.assertRaisesRegex(jornada.Halt, "Plazo"):
                consola.seguir(self.reg, flujo.PRIMERO, True)
        self.iniciar.assert_not_called()

    def test_recuperacion_acotada_y_sin_repetir_reanudacion(self):
        self.guardar()
        self.dormir.side_effect = None
        self.iniciar.side_effect = [Mock(**{"poll.return_value": n}) for n in (137, -9, 139, 0)]
        with patch.dict(os.environ, {"NAN_API_KEY": "valor ficticio"}):
            self.assertEqual(consola.seguir(self.reg, flujo.PRIMERO, True), 0)
        self.assertEqual(self.iniciar.call_count, 4)
        for i, llamada in enumerate(self.iniciar.call_args_list):
            self.assertEqual("--reanudar" in llamada.args[0], i == 0)
            self.assertTrue(llamada.kwargs["start_new_session"])
            self.assertNotIn("NAN_API_KEY", llamada.kwargs["env"])
        for segundos in (5, 20, 120):
            self.assertIn(f"recuperación en {segundos} s", self.out.getvalue())

    def test_primero_puede_reanudar_durante_los_ultimos_quince_minutos(self):
        self.m["detener"] = "pausa global"
        self.guardar()
        self.iniciar.side_effect = [Mock(**{"poll.return_value": 0})]
        with patch.object(consola.time, "time", return_value=self.m["end"] - 60):
            self.assertEqual(consola.seguir(self.reg, flujo.PRIMERO, True), 0)
        self.iniciar.assert_called_once()
        self.assertEqual(self.reg.leer()["end"], self.m["end"])

    def test_pausa_durante_recuperacion_cancela_reintentos(self):
        self.guardar()
        self.iniciar.side_effect = [Mock(**{"poll.return_value": 143})]
        self.dormir.side_effect = lambda _: supervisor.pausa(self.reg, "kimi")
        self.assertEqual(consola.seguir(self.reg, "kimi"), 1)
        self.iniciar.assert_called_once()
        self.assertEqual(self.reg.leer()["pausas"], ["kimi"])

    def test_error_ordinario_no_se_relanzara(self):
        self.guardar()
        self.iniciar.side_effect = [Mock(**{"poll.return_value": 1})]
        self.assertEqual(consola.seguir(self.reg, "kimi"), 1)
        self.iniciar.assert_called_once()
        self.dormir.assert_not_called()

    def test_verificacion_local_detecta_cliente_ausente_y_entrega_alterada(self):
        tareas = plan.cargar(jornada.ROOT, iniciada=True)
        python = self.root / ".venv/bin/python"
        python.parent.mkdir(parents=True)
        python.touch()
        self.comprobar.side_effect = lambda rol: "Falta cliente" if rol == "kimi" else ""
        with (patch.object(plan, "cargar", return_value=tareas),
              patch.object(flujo, "firma", return_value="firma")):
            self.assertEqual(self.main(["--verificar"]), 1)
            self.assertIn("13/14", self.out.getvalue())
            self.comprobar.side_effect = None
            ref = self.reg.objeto({"texto": "Entrega"})
            self.m["historial"].append(dict(rol="kimi", respuesta=ref))
            self.guardar()
            self.assertEqual(self.main(["--verificar"]), 0)
            (self.reg.base / "objetos" / ref).write_text("{}")
            self.assertEqual(self.main(["--verificar"]), 1)
            self.assertIn("entrega almacenada", self.err.getvalue())
        self.iniciar.assert_not_called()
