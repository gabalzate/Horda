"""Contrato de los casos adicionales de La Horda, sin modelos ni datos de sesión."""

import re
import unittest

from herramientas import jornada
from herramientas.undecima import bloques, clientes, reservas


class ReservasTests(unittest.TestCase):
    def test_encargos_por_taller(self):
        self.assertEqual(reservas.JOBS.keys(), {*clientes.CLAUDE, *clientes.EDITORS})
        claves = set()
        for rol, casos in reservas.JOBS.items():
            self.assertEqual(len(casos), 2, rol)
            for clave, objetivo, _, depende in casos:
                with self.subTest(rol=rol, clave=clave):
                    self.assertRegex(clave, r"^E[0-9]{2}$")
                    self.assertNotIn(clave, claves)
                    claves.add(clave)
                    fichas, separador, cuerpo = objetivo.partition(" · ")
                    self.assertTrue(separador)
                    self.assertRegex(fichas, r"^T[0-9]{3}( T[0-9]{3})*$")
                    for ficha in fichas.split():
                        self.assertTrue((jornada.ROOT / f"docs/tareas/{ficha}.md").is_file())
                    self.assertIn("Verificación dirigida de Astra", cuerpo)
                    self.assertIsInstance(depende, tuple)
                    self.assertTrue(depende)
                    self.assertEqual(len(depende), len(set(depende)))
                    self.assertLessEqual(set(depende), {"J07", "J08", "J09", "J10", "J11", "J12",
                                                        "J17", "J18", "J19", "J21", "J22", "J23", "J27"})

    def test_un_archivo_de_pruebas_por_caso_sin_colisiones(self):
        # Los únicos encargos originales que comparten alguna ruta ya se cerraron
        # antes del segundo relevo. Esta prueba no necesita el registro privado.
        previos = {"J07", "J09", "J10", "J11", "J14", "J17", "J19", "J21", "J22", "J24",
                   "J27", "R03", "R04", "R05", "R06", "R07", "R09"}
        apartados = {n for tareas in bloques.JOBS.values() for clave, _, rutas in tareas
                     if clave not in previos for n in rutas}
        for rol, casos in reservas.JOBS.items():
            for clave, _, rutas, _ in casos:
                with self.subTest(rol=rol, clave=clave):
                    self.assertIsInstance(rutas, tuple)
                    nombre, = rutas
                    self.assertRegex(nombre, r"^pruebas/(?:test_[a-z_]+|[a-z_]+_case)\.py$")
                    self.assertNotIn(nombre, apartados)
                    apartados.add(nombre)
                    archivo = jornada.ROOT / nombre
                    self.assertTrue(archivo.is_file())
                    self.assertFalse(archivo.is_symlink())
                    if rol in clientes.EDITORS:
                        self.assertLessEqual(archivo.stat().st_size, clientes.source_limit(rol))

    def test_cada_verificacion_tiene_entrada_ejecutable(self):
        portal = (jornada.ROOT / "pruebas/test_portal.py").read_text(encoding="utf-8")
        for casos in reservas.JOBS.values():
            for clave, objetivo, (nombre,), _ in casos:
                with self.subTest(clave=clave):
                    modulo = nombre.removeprefix("pruebas/").removesuffix(".py")
                    if modulo.startswith("test_"):
                        self.assertIn(f" · pruebas.{modulo}. ", objetivo)
                        contenido = (jornada.ROOT / nombre).read_text(encoding="utf-8")
                        self.assertRegex(contenido, r"(?m)^    def test_\w+\(")
                    else:
                        ruta = re.search(r"pruebas\.test_portal\.PortalTests\.(test_\w+)\. ", objetivo)
                        self.assertIsNotNone(ruta)
                        cuerpo = portal.split(f"    def {ruta[1]}(", 1)[1].split("\n    def ", 1)[0]
                        self.assertIn(f'"pruebas.{modulo}"', cuerpo)
