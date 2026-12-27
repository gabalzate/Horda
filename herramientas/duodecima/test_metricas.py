"""Relojes simulados para las métricas de La Horda."""
from copy import deepcopy
import json
from unittest import TestCase

from herramientas.duodecima import metricas as m


class MetricasTests(TestCase):
    def setUp(self):
        self.meta = {"start": 10_000}

    def aviso(self, segundos, motivo, rol="kit"):
        m.registrar(self.meta, rol, self.meta["start"] + segundos, motivo)

    def ver(self, segundos):
        return m.resumen(self.meta, self.meta["start"] + segundos)

    def test_sin_muestra_y_rechazo_sin_mutacion(self):
        for dato in ("porcentaje", "porcentaje_activo", "ocupacion", "cumple"):
            self.assertIsNone(self.ver(50)["global"][dato])
        for instante, causa in [(0, "ajeno"), (float("nan"), "trabajo"), (float("inf"), "pausa")]:
            with self.assertRaises(ValueError):
                self.aviso(instante, causa)
        self.assertEqual(self.meta, {"start": 10_000})

    def test_denominador_y_umbral_estricto(self):
        for instante, causa in [(0, "dependencia"), (7, "archivos"), (12, "integracion"),
                                (20, "trabajo"), (60, "recursos"), (90, "sin_tarea")]:
            self.aviso(instante, causa)
        fila = self.ver(100)["global"]
        self.assertEqual((fila["medidos"], fila["espera"], fila["porcentaje"]), (100, 20, 20))
        self.assertEqual(fila["ocupacion"], 40)
        self.assertAlmostEqual(fila["porcentaje_activo"], 100 / 3)
        self.assertFalse(fila["cumple"])
        self.assertTrue(self.ver(101)["global"]["cumple"])

    def test_dos_ventanas_y_proyeccion_sin_mutar(self):
        self.aviso(0, "trabajo")
        self.aviso(0, "trabajo")
        self.aviso(75, "archivos", "portal")
        original = deepcopy(self.meta)
        datos = self.ver(100)
        self.assertEqual(datos["roles"]["portal"]["porcentaje"], 100)
        self.assertEqual(datos["roles"]["kit"]["porcentaje"], 0)
        self.assertEqual(datos["global"]["medidos"], 125)
        self.assertEqual(datos["global"]["porcentaje"], 20)
        self.assertEqual(datos["global"]["desconectado"], 75)
        self.assertEqual(self.ver(100), datos)
        self.assertEqual(self.meta, original)

    def test_pausa_desconexion_y_reanudacion(self):
        self.aviso(10, "dependencia")
        self.aviso(12, "pausa")
        self.aviso(72, "desconectado")
        self.meta = json.loads(json.dumps(self.meta))
        self.aviso(92, "trabajo")
        fila = self.ver(100)["global"]
        self.assertEqual((fila["pausa"], fila["desconectado"], fila["medidos"]), (60, 30, 10))
        self.assertEqual((fila["espera"], fila["trabajo"]), (2, 8))

    def test_retroceso_y_cierre_no_duplican_tiempo(self):
        self.aviso(-100, "trabajo")
        self.aviso(100, "archivos")
        self.aviso(70, "integracion")
        self.assertEqual(self.ver(80)["global"]["medidos"], 100)
        self.aviso(m.DURACION + 1, "trabajo")
        fila = self.ver(8 * 3600)["global"]
        self.assertEqual(fila["trabajo"], 100)
        self.assertEqual(fila["archivos"], 390 * 60 - 100)
        self.assertEqual(fila["medidos"], 390 * 60)
