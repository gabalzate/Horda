"""La Horda · Ensayos de Astra 3 en directorios desechables sin código del producto."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from herramientas.publicacion10 import ensayo


class EnsayoTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        shutil.copyfile(ensayo.__file__, self.root / "probar_lote.py")
        self.version = {}
        self.escribir("kit/inicio.py", "uno = 1")
        self.escribir("servidor/demo/valor.py", "dos = 2")
        self.escribir("servidor/demo/nota.txt", "No se comprueba")
        self.escribir("herramientas/otro.py", "# Fuera del inventario")
        self.escribir("pruebas/test_local.py", self.caso(
            "from kit.inicio import uno; from servidor.demo.valor import dos; self.assertEqual(uno + uno, dos)"))

    def escribir(self, nombre, codigo):
        path = self.root / nombre
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(codigo.encode())
        self.version[nombre] = sha256(codigo.encode()).hexdigest()

    @staticmethod
    def caso(cuerpo):
        return f"import unittest\nclass Caso(unittest.TestCase):\n    def test_ensayo(self):\n        {cuerpo}\n"

    def lanzar(self, exito, nombres=None):
        if nombres is None:
            nombres = ensayo.modulos(self.version)
        proceso = subprocess.run([sys.executable, "-I", "-B", "probar_lote.py", *nombres],
                                 cwd=self.root, capture_output=True, timeout=15)
        self.assertEqual(proceso.returncode, 0 if exito else 1, proceso.stderr)
        datos = (self.root / "resultado.json").read_bytes()
        self.assertLessEqual(len(datos), 2_000_000)
        registro = json.loads(datos)
        self.assertEqual(ensayo.comprobar(registro, nombres, self.version), exito)
        return registro

    def test_modulos_y_huellas(self):
        self.escribir("pruebas/otro_case.py", self.caso("pass"))
        self.escribir("pruebas/__init__.py", "")
        self.escribir("pruebas/sub/test_ajeno.py", "raise AssertionError")
        self.escribir("pruebas/herramienta.py", "raise AssertionError")
        resultado = self.lanzar(True)
        self.assertEqual(resultado["ejecutadas"], 2)
        self.assertEqual(resultado["modulos"], ["pruebas.otro_case", "pruebas.test_local"])
        self.assertEqual(resultado["antes"], resultado["despues"])
        self.assertEqual(set(resultado["antes"]), {k for k in self.version
                                                   if k.endswith(".py") and not k.startswith("herramientas/")})

    def test_un_modulo_vacio_invalida_el_lote(self):
        self.escribir("pruebas/sin_case.py", "def test_suelto(): pass\n")
        resultado = self.lanzar(False)
        self.assertEqual(resultado["omisiones"], 1)
        self.assertEqual(resultado["ejecutadas"], 1)
        self.assertEqual(self.lanzar(False, ["pruebas.sin_case"])["ejecutadas"], 0)

    def test_fallos_omisiones_y_errores(self):
        self.escribir("pruebas/test_fallo.py", self.caso("self.fail()"))
        self.escribir("pruebas/test_error.py", self.caso("raise ValueError"))
        self.escribir("pruebas/test_omision.py", self.caso("self.skipTest('pendiente')"))
        self.escribir("pruebas/test_importacion.py", "raise ImportError")
        resultado = self.lanzar(False)
        self.assertEqual(resultado["fallos"], 1)
        self.assertEqual(resultado["errores"], 2)
        self.assertEqual(resultado["omisiones"], 1)

    def test_ausencia_o_nombres_ajenos_no_ejecutan_nada(self):
        for nombre in ("pruebas.test_ausente", "pruebas.sub.test_ajeno", "herramientas.otro", "os",
                       "pruebas.__init__", "pruebas/test_local", "../test_local.py", "pruebas.test_local"):
            with self.subTest(nombre=nombre):
                resultado = self.lanzar(False, sorted(["pruebas.test_local", nombre]))
                self.assertEqual(resultado["ejecutadas"], 0)
                self.assertGreater(resultado["errores"], 0)
        self.assertGreater(self.lanzar(False, [])["errores"], 0)

    def test_cambios_y_enlaces(self):
        self.escribir("pruebas/test_edicion.py", self.caso(
            "from pathlib import Path; Path('kit/extra.py').write_text('valor = 3')"))
        registro = self.lanzar(False)
        self.assertNotEqual(registro["antes"], registro["despues"])
        (self.root / "pruebas/test_otra.py").symlink_to(self.root / "pruebas/test_local.py")
        self.assertEqual(self.lanzar(False, ["pruebas.test_otra"])["ejecutadas"], 0)

    def test_informe_estricto(self):
        registro = self.lanzar(True)
        nombres = registro["modulos"]
        for cambio in (dict(ejecutadas=True), dict(ejecutadas=0), dict(ejecutadas=1.0),
                       dict(omisiones=False), dict(errores=-1), dict(fallos=1),
                       dict(modulos=[]), dict(antes={}), dict(despues={}), dict(extra=0)):
            with self.subTest(cambio=cambio):
                self.assertFalse(ensayo.comprobar(registro | cambio, nombres, self.version))
        self.assertFalse(ensayo.comprobar(registro, [], self.version))
        self.assertFalse(ensayo.comprobar(registro, nombres, self.version | {"kit/inicio.py": "a" * 64}))
        self.assertFalse(ensayo.comprobar({}, [None], {}))
        self.assertFalse(ensayo.comprobar(None, None, None))
