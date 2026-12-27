"""Pruebas locales de la copia, el candidato y la publicación de La Horda."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from herramientas import jornada
from herramientas.duodecima import taller
from herramientas.taller8 import digest


class TallerTests(TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.root, self.trabajo = base / "principal", base / "trabajo"
        self.trabajo.mkdir(mode=0o700)
        self.py = "kit/adaptadores/ejemplo.py"
        self.html = "servidor/templates/control.html"
        self.tarea = SimpleNamespace(id="P1", archivos=(self.py, self.html))
        for ruta, datos in [(self.py, b"avance = 1\n"), (self.html, b"<p>Inicio</p>\r\n")]:
            destino = self.root / ruta
            destino.parent.mkdir(parents=True)
            destino.write_bytes(datos)
        (self.root / self.py).chmod(0o750)
        (self.root / "kit/privado.txt").write_text("ficticio")
        self.base = taller.preparar(self.root, self.trabajo, self.tarea)

    def recoger(self):
        return taller.recoger(self.root, self.trabajo, self.tarea, self.base)

    def editar(self):
        (self.trabajo / self.py).write_bytes(b"avance = 2\n")
        (self.trabajo / self.html).write_bytes("<p>Sesión</p>\r\n".encode())
        return json.loads(json.dumps(self.recoger()))

    def test_alcance_cerrado_y_sin_cambios(self):
        self.assertFalse((self.trabajo / "kit/privado.txt").exists())
        for ruta in self.tarea.archivos:
            copia = self.trabajo / ruta
            self.assertFalse(copia.samefile(self.root / ruta))
            self.assertEqual(self.base[ruta], digest(copia.read_bytes()))
            self.assertEqual(copia.stat().st_mode & 0o077, 0)
        propuesta = self.recoger()
        self.assertEqual(propuesta, dict(id="P1", base=self.base, cambios={}, huellas={}))
        self.assertEqual(taller.aplicar(self.root, self.tarea, propuesta), [])

    def test_otra_copia_para_integracion_y_publicacion_con_permisos_originales(self):
        propuesta = self.editar()
        candidata = self.root.parent / "candidata"
        candidata.mkdir(mode=0o700)
        inicial = taller.preparar(self.root, candidata, self.tarea)
        self.assertEqual(taller.aplicar(candidata, self.tarea, propuesta), list(self.tarea.archivos))
        self.assertEqual(taller.recoger(self.root, candidata, self.tarea, inicial), propuesta)
        (candidata / self.py).write_bytes(b"avance = 3\n")
        integrada = taller.recoger(self.root, candidata, self.tarea, inicial)
        archivo = self.root / self.py
        self.assertEqual(taller.aplicar(self.root, self.tarea, integrada, comprobar=True),
                         list(self.tarea.archivos))
        self.assertEqual(archivo.read_bytes(), b"avance = 1\n")
        taller.aplicar(self.root, self.tarea, integrada)
        self.assertEqual(archivo.read_bytes(), b"avance = 3\n")
        self.assertEqual(archivo.stat().st_mode & 0o777, 0o750)
        self.assertEqual((self.root / self.html).read_bytes(), "<p>Sesión</p>\r\n".encode())
        self.assertEqual(taller.aplicar(self.root, self.tarea, integrada), [])

    def test_revision_de_toda_la_base_antes_de_escribir(self):
        (self.trabajo / self.py).write_bytes(b"avance = 2\n")
        propuesta = self.recoger()
        (self.root / self.html).write_bytes(b"cambio del usuario")
        with self.assertRaises(jornada.Halt):
            self.recoger()
        for comprobar in (True, False):
            with self.assertRaises(jornada.Halt):
                taller.aplicar(self.root, self.tarea, propuesta, comprobar=comprobar)
        self.assertEqual((self.root / self.py).read_bytes(), b"avance = 1\n")
        self.assertEqual((self.root / self.html).read_bytes(), b"cambio del usuario")

    def test_interrupcion_entre_archivos_y_reanudacion(self):
        propuesta = self.editar()
        reemplazar = os.replace

        def corte(temporal, nombre, **opciones):
            if nombre.endswith(".html"):
                raise KeyboardInterrupt
            reemplazar(temporal, nombre, **opciones)

        with patch.object(taller.os, "replace", side_effect=corte), self.assertRaises(KeyboardInterrupt):
            taller.aplicar(self.root, self.tarea, propuesta)
        self.assertFalse(list(self.root.rglob(".h12-*")))
        publicado = (self.root / self.py).stat().st_ino
        self.assertEqual(taller.aplicar(self.root, self.tarea, propuesta), [self.html])
        self.assertEqual((self.root / self.py).stat().st_ino, publicado)
        self.assertEqual(taller.aplicar(self.root, self.tarea, propuesta), [])

    def test_una_escritura_intermedia_se_conserva(self):
        propuesta = self.editar()
        sustituir = taller._sustituir

        def cambio(root, ruta, contenido, base):
            (root / ruta).write_bytes(b"cambio externo")
            sustituir(root, ruta, contenido, base)

        with patch.object(taller, "_sustituir", side_effect=cambio), self.assertRaises(jornada.Halt):
            taller.aplicar(self.root, self.tarea, propuesta)
        self.assertEqual((self.root / self.py).read_bytes(), b"cambio externo")
        self.assertFalse(list(self.root.rglob(".h12-*")))

    def test_manifiesto_y_parche_deben_corresponder_al_encargo(self):
        propuesta = self.editar()
        cambios = propuesta["cambios"]
        for alteracion in (dict(id="otro"), dict(base={}), dict(huellas={}),
                           dict(cambios=cambios | {self.py: "texto alterado"}),
                           dict(cambios=cambios | {"../extra.py": "codigo"}),
                           dict(cambios=cambios | {self.py: "\ud800"}), dict(extra="campo")):
            with self.assertRaises(jornada.Halt):
                taller.aplicar(self.root, self.tarea, propuesta | alteracion)
        self.assertEqual((self.root / self.py).read_bytes(), b"avance = 1\n")

    def test_fuentes_copia_lee_bytes_del_inventario_exacto(self):
        self.editar()
        fuentes = taller.fuentes_copia(self.trabajo, self.tarea.archivos)
        self.assertEqual(fuentes, {ruta: (self.trabajo / ruta).read_bytes()
                                    for ruta in self.tarea.archivos})
        with self.assertRaises(jornada.Halt):
            taller.fuentes_copia(self.trabajo, (self.py,))
        with self.assertRaises(jornada.Halt):
            taller.fuentes_copia(self.trabajo, ("../principal/kit/privado.txt",))

    def test_rechazo_de_textos_no_validos_y_elementos_extra(self):
        copia = self.trabajo / self.py
        for contenido in (b" ", b"def :", b"a=1\x00", b"\xff"):
            copia.write_bytes(contenido)
            with self.assertRaises(jornada.Halt):
                self.recoger()
        copia.write_bytes(b"avance = 2\n")
        (copia.parent / "extra").mkdir()
        with self.assertRaises(jornada.Halt):
            self.recoger()
        with self.assertRaises(jornada.Halt):
            taller.preparar(self.root, self.trabajo, self.tarea)
        self.assertEqual(copia.read_bytes(), b"avance = 2\n")

    def test_no_admite_enlaces_archivos_ausentes_ni_fifos(self):
        copia = self.trabajo / self.py
        copia.unlink()
        with self.assertRaises(jornada.Halt):
            self.recoger()
        for crear in (lambda p: p.symlink_to(self.root / self.py),
                      lambda p: p.hardlink_to(self.root / self.py), os.mkfifo):
            crear(copia)
            with self.assertRaises(jornada.Halt):
                self.recoger()
            copia.unlink()

    def test_enlace_en_destino_aunque_la_huella_coincida(self):
        propuesta = self.editar()
        kit = self.root / "kit"
        real = kit.rename(self.root / "resto")
        kit.symlink_to(real, target_is_directory=True)
        with self.assertRaises(jornada.Halt):
            taller.aplicar(self.root, self.tarea, propuesta)
        self.assertEqual((self.root / self.py).read_bytes(), b"avance = 1\n")

    def test_directorio_privado_y_rutas_autorizadas(self):
        nueva = self.root.parent / "otra"
        nueva.mkdir()
        nueva.chmod(0o755)
        with self.assertRaises(jornada.Halt):
            taller.preparar(self.root, nueva, self.tarea)
        nueva.chmod(0o700)
        for rutas in ((), (self.py, self.py), ("kit/privado.txt",), ("../kit/ejemplo.py",),
                      ("herramientas/ajena.py",), ("kit/../kit/adaptadores/ejemplo.py",)):
            with self.assertRaises(jornada.Halt):
                taller.preparar(self.root, nueva, SimpleNamespace(id="P1", archivos=rutas))
        self.assertFalse(any(nueva.iterdir()))
