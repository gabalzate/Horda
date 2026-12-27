"""La Horda · Pruebas locales de los clientes sin invocar modelos ni leer credenciales."""
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from herramientas import jornada, taller8
from herramientas.duodecima import clientes, plan


class ClientesTests(TestCase):
    archivo = "pruebas/test_demo.py"
    original = "x = 1\n"

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.trabajo = self.root / "copia"
        self.trabajo.mkdir(mode=0o700)
        self.ruta = self.trabajo / self.archivo
        self.ruta.parent.mkdir()
        self.ruta.write_text(self.original)
        self.salida = self.root / "captura"
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.root), "LANG": "C.UTF-8",
                                                  "NAN_API_KEY": "ejemplo"}, clear=True))

    def preparar(self, rol, edita=True):
        tmp = Path(self.enterContext(TemporaryDirectory(dir=self.root)))
        return clientes._preparar(rol, self.trabajo, "Revisa esta pregunta", tmp,
                                  (self.archivo,) if edita else ())

    def capturar(self, rol, datos, *, codigo=0, cerrar=True, errores=""):
        with patch.object(clientes.subprocess, "Popen") as iniciar:
            clientes.lanzar(rol, self.trabajo, "Encargo", self.salida,
                            archivos=() if rol in plan.ASTRA else (self.archivo,))
        argv = iniciar.call_args.args[0]
        self.assertEqual(iniciar.call_args.kwargs["cwd"], self.trabajo)
        self.assertTrue(iniciar.call_args.kwargs["start_new_session"])
        self.salida.write_text(datos)
        clientes._error(self.salida).write_text(errores)
        if cerrar:
            clientes._guardar_fin(self.salida, codigo, argv[argv.index(str(self.salida))+1])

    def respuesta(self, archivo=None):
        return json.dumps({"resumen": "Se actualizó la prueba", "ediciones": [
            {"archivo": archivo or self.archivo, "antes": "x = 1", "despues": "x = 3"}]})

    def test_comprobar_solo_busca_los_programas_y_extension_de_pi(self):
        self.assertCountEqual(clientes.MODELOS, plan.ROLES)
        self.assertEqual(len(plan.ROLES), 14)
        with patch.object(shutil, "which", return_value=None):
            for rol in plan.ROLES:
                self.assertTrue(clientes.comprobar(rol))
        with patch.object(shutil, "which", return_value="local"):
            self.assertIn("extensión", clientes.comprobar("deepseek-datos"))
            extension = jornada.pi_extension()
            extension.parent.mkdir(parents=True)
            extension.touch()
            for rol in plan.ROLES:
                self.assertEqual(clientes.comprobar(rol), "")
        self.assertTrue(clientes.comprobar("qwen4"))

    def test_perfiles_de_las_catorce_colas(self):
        for rol in plan.ROLES:
            with self.subTest(rol=rol):
                argv, env, datos, fuentes = self.preparar(rol, rol not in ("astra-2", "astra-3"))
                self.assertNotIn("NAN_API_KEY", env)
                self.assertEqual(argv[argv.index("--model")+1], clientes.MODELOS[rol])
                if rol in plan.ASTRA:
                    self.assertIn("never", argv)
                    self.assertIn("workspace-write" if rol in plan.INTEGRADORES.values() else "read-only", argv)
                    self.assertIn("read-only", self.preparar(rol, False)[0])
                elif rol in plan.OPUS:
                    self.assertIn("acceptEdits", argv)
                    self.assertIn("Read,Edit,Write", argv)
                    self.assertIn(self.archivo, datos.decode())
                elif rol in plan.FLASH:
                    self.assertIn("--no-tools", argv)
                    self.assertIn("nan/deepseek-v4-flash", argv)
                else:
                    self.assertEqual(argv[0], "opencode")
                    nombre = "kimi-k3.1-pro" if rol == "kimi" else "qwen4-max"
                    config = Path(env["XDG_CONFIG_HOME"]) / "opencode/opencode.json"
                    perfil = json.loads(config.read_text())
                    self.assertEqual(list(perfil["provider"]["nan"]["models"]), [nombre])
                    self.assertEqual(perfil["model"], "nan/" + nombre)
                    self.assertIn("duodécima", argv[argv.index("--title")+1])
                if rol in plan.NAN:
                    self.assertIn(self.original, datos.decode())
                    self.assertEqual(fuentes, {self.archivo: self.original})
                else:
                    self.assertEqual(fuentes, {})

    def test_rechaza_ediciones_ajenas_y_archivos_adicionales(self):
        for rol in ("astra-2", "astra-3"):
            with self.assertRaises(jornada.Halt):
                self.preparar(rol)
        for rol in (*plan.OPUS, *plan.NAN):
            with self.assertRaises(jornada.Halt):
                self.preparar(rol, False)
        (self.trabajo / "otro").symlink_to(self.ruta)
        for rol in ("opus", "kimi", "astra-1a", "astra-2"):
            with self.assertRaises(jornada.Halt):
                self.preparar(rol, rol != "astra-2")

    def test_limite_de_fuentes_de_integridad(self):
        self.ruta.write_bytes(b"z" * 115001)
        with self.assertRaisesRegex(jornada.Halt, "Repartir"):
            self.preparar("max-integridad")
        self.assertTrue(self.preparar("max-recorrido")[3])

    def test_guardia_en_grupo_propio_con_proceso_local_ficticio(self):
        doble = [sys.executable, "-I", "-B", "-c", "import sys; print(sys.stdin.read())"]
        with patch.object(clientes, "_preparar", return_value=(doble, {}, b"Entrega local", {})):
            proc = clientes.lanzar("astra-2", self.trabajo, "Encargo", self.salida)
            self.assertEqual(proc.wait(timeout=15), 0)
        self.assertEqual(clientes.codigo_guardado(self.salida), 0)
        self.assertEqual(clientes.leer_con_uso("astra-2", self.salida), ("Entrega local", {}))
        self.assertEqual(self.salida.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(jornada.Halt):
            clientes.lanzar("astra-2", self.trabajo, "Otro encargo", self.salida)

    def test_nan_reanuda_sin_repetir_el_cambio(self):
        self.capturar("deepseek-reproduccion", self.respuesta())
        shutil.rmtree(clientes.temporal(self.salida))
        for _ in range(2):
            self.assertEqual(clientes.leer("deepseek-reproduccion", self.salida), "Se actualizó la prueba")
            self.assertEqual(self.ruta.read_text(), "x = 3\n")
        self.ruta.write_text("x = 6\n")
        with self.assertRaises(jornada.Halt):
            clientes.leer("deepseek-reproduccion", self.salida)
        self.assertEqual(self.ruta.read_text(), "x = 6\n")

    def test_uso_y_modelo_opencode(self):
        eventos = [{"type": "step_start", "part": {"modelID": "qwen4-max"}},
                   {"type": "text", "part": {"text": self.respuesta()}},
                   {"type": "step_finish", "part": {"reason": "stop", "tokens": {"total": 53}}}]
        self.capturar("max-recorrido", "\n".join(map(json.dumps, eventos)))
        self.assertEqual(clientes.leer_con_uso("max-recorrido", self.salida)[1], {"total_tokens": 53})
        self.assertEqual(self.ruta.read_text(), "x = 3\n")

    def test_uso_opus(self):
        self.capturar("opus-correcciones", json.dumps({"subtype": "success", "result": "Alcance",
                      "usage": {"input_tokens": 17, "output_tokens": 3}, "modelUsage": {"opus": {}}}))
        self.assertEqual(clientes.leer_con_uso("opus-correcciones", self.salida),
                         ("Alcance", {"total_tokens": 20}))

    def test_edicion_ajena_no_se_aplica(self):
        self.capturar("deepseek-datos", self.respuesta("../ajeno.py"))
        with self.assertRaises(clientes.Retry):
            clientes.leer("deepseek-datos", self.salida)
        self.assertEqual(self.ruta.read_text(), self.original)

    def test_captura_sin_fin_no_autoriza_cambios(self):
        self.capturar("deepseek-datos", self.respuesta(), cerrar=False)
        self.assertIsNone(clientes.codigo_guardado(self.salida))
        with self.assertRaises(clientes.Retry):
            clientes.leer("deepseek-datos", self.salida)
        self.assertEqual(self.ruta.read_text(), self.original)

    def test_captura_ajena_y_alterada(self):
        self.capturar("astra-1a", "Respuesta")
        for rol, codigo in (("astra-1b", 0), ("astra-1a", 42)):
            with self.assertRaises(jornada.Halt):
                clientes.leer(rol, self.salida, codigo)
        self.salida.write_text("Otra respuesta")
        with self.assertRaises(jornada.Halt):
            clientes.codigo_guardado(self.salida)
        with patch.object(clientes, "MAX_SALIDA", 2), self.assertRaises(jornada.Halt):
            clientes.verificar_tamano(self.salida)

    def test_limite_temporal_reintenta_sin_exponer_diagnosticos(self):
        self.capturar("kimi", "", errores="429 too many requests ejemplo privado", codigo=1)
        self.assertEqual(clientes.codigo_guardado(self.salida), 1)
        with self.assertRaisesRegex(clientes.Retry, "^Límite temporal del proveedor$"):
            clientes.leer("kimi", self.salida, 1)
        self.assertEqual(self.ruta.read_text(), self.original)
