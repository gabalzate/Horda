"""Contratos del reparto de La Horda sin abrir talleres ni consultar proveedores."""

import unittest

from herramientas.undecima import bloques, clientes
from herramientas.undecima.componentes import PARTES, PLANOS


class ComponentesTests(unittest.TestCase):
    def test_cobertura_por_taller_y_por_archivo(self):
        responsables = set()
        for padre, partes in PARTES.items():
            tarea = bloques.TASKS[padre]
            rol = tarea["responsable"]
            responsables.add(rol)
            originales, = (set(rutas) for clave, _, rutas in bloques.JOBS[rol] if clave == padre)
            cubiertos = set()
            for clave, objetivo, rutas, _ in partes:
                with self.subTest(padre=padre, parte=clave):
                    self.assertIsInstance(rutas, tuple)
                    self.assertTrue(1 <= len(rutas) <= 8)
                    self.assertEqual(len(rutas), len(set(rutas)))
                    self.assertTrue(any(r.startswith("pruebas/") for r in rutas))
                    self.assertLess(set(rutas), originales)
                    self.assertTrue(objetivo.startswith(tarea["fichas"] + " · "))
                    cubiertos.update(rutas)
            self.assertEqual(cubiertos, originales, padre)
        self.assertEqual(responsables, {*clientes.CLAUDE, *clientes.EDITORS})

    def test_identificadores_y_cierre(self):
        asignados = {}
        for padre, partes in PARTES.items():
            with self.subTest(padre=padre):
                self.assertGreaterEqual(len(partes), 2)
                tarea = bloques.TASKS[padre]
                previas = set()
                for clave, _, _, deps in partes:
                    self.assertRegex(clave, r"^F" + padre.removeprefix("J") + "[A-Z]$")
                    self.assertNotIn(clave, asignados)
                    self.assertIsInstance(deps, tuple)
                    self.assertEqual(len(set(deps)), len(deps))
                    # Un trabajo ya entregado antes del cambio puede carecer de partes.
                    # Solo se puede exigir una F del propio encargo y anterior a esta.
                    for dep in deps:
                        if dep not in previas:
                            self.assertIn(dep, bloques.TASKS)
                            self.assertLess(list(bloques.TASKS).index(dep),
                                            list(bloques.TASKS).index(padre))
                    asignados[clave] = padre
                    previas.add(clave)
                ultima, objetivo, _, deps = partes[-1]
                self.assertEqual(set(deps), set(tarea["depende_de"].split()) | (previas - {ultima}))
                self.assertIn(tarea["criterio"], objetivo)
                for original in bloques.LEGACY.get(padre, ()):
                    self.assertIn(original, objetivo)
        self.assertEqual(PLANOS, asignados)

    def test_primera_parte_evita_rutas_en_disputa(self):
        for padre, ruta in (
            ("J06", "t/test_storage_postgres"), ("J07", "n/envios"),
            ("J16", "t/portal_case"), ("J19", "t/test_criterios_ronda"),
            ("J20", "t/test_storage_postgres"), ("J25", "t/portal_case"),
            ("J30", "a/actividad"), ("J32", "i/history"),
        ):
            with self.subTest(padre=padre, ruta=ruta):
                self.assertNotIn(bloques._path(ruta), PARTES[padre][0][2])
                self.assertIn(bloques._path(ruta), PARTES[padre][-1][2])

    def test_adelantos_aislados_y_requisitos_que_se_conservan(self):
        for padre, previas in (
            ("J18", "J04"), ("J20", "J04"), ("J21", "J04"), ("J22", "J09"),
            ("J25", "J08"), ("J26", "J07"), ("J27", "J09"), ("J29", "J22"),
            ("J30", "J04"), ("J31", "J17"), ("J32", "J20"), ("R01", "J02 J03"),
        ):
            with self.subTest(padre=padre):
                primera, *_, ultima = PARTES[padre]
                self.assertEqual(primera[3], tuple(previas.split()))
                self.assertTrue(set(ultima[3]) - set(primera[3]) - {primera[0]})
