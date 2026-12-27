"""La Horda · Una última corrección por diagnóstico, en un registro ficticio."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from herramientas import jornada
from herramientas.duodecima import flujo, plan


CAUSA = ("El caso de acuse simultáneo pierde el primer registro al terminar la segunda escritura "
         "en la base de datos de la prueba local.")
DIAGNOSTICO = ("La prueba de acuse conserva el identificador solo en memoria. Guarda ese valor "
               "antes de confirmar la transacción en kit/ejemplo.py y vuelve a comprobar que "
               "ambas lecturas devuelven el mismo identificador.")


class CorreccionesTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.reg = flujo.Registro(self.root)
        self.enterContext(self.reg.control())
        self.ref = self.reg.objeto(dict(id="D05", cambios={"kit/ejemplo.py": "# pendiente\n"}))

    def preparar(self, area="A"):
        self.t = plan.Tarea("D05", "deepseek-reproduccion", "principal", area, 0, (), (),
                            ("acuse",), ("kit/ejemplo.py",), "Ejemplo")
        self.tareas = {"D05": self.t}
        self.m = flujo.nuevo(self.root, 1000, "firma")
        self.m.update(optimizado=True, en_linea=list(plan.ROLES), diagnosticos={},
                      autores={"D05": [self.t.responsable]}, propuestas={"D05": self.ref},
                      bytes={"D05": 40}, estado={"D05": "preparada"})
        for n in range(1, 4):
            flujo.devolver(self.m, self.t, CAUSA, True)
            self.assertEqual(self.m["devoluciones"]["D05"], n)
            self.assertEqual(self.m["estado"]["D05"], "corregir")
            self.assertTrue(plan.compatible(self.t, self.m["correcciones"]["D05"], total=40))
        self.m["dictamen"]["D05"] = self.m["aprobacion"]["D05"] = self.ref
        self.m["evidencias"] = ["acuse", "copia/acuse"]
        self.m["justificantes"] = {k: dict(propuesta=self.ref) for k in self.m["evidencias"]}
        flujo.devolver(self.m, self.t, CAUSA, True)
        self.assertEqual(self.m["devoluciones"]["D05"], 4)
        self.assertEqual(self.m["estado"]["D05"], "diagnosticar")
        self.assertNotIn("D05", self.m["correcciones"])
        self.sin_aprobacion()
        self.rol = plan.INTEGRADORES[area]
        for rol in plan.ROLES:
            q, _ = plan.elegir(self.tareas, self.m, rol, 1100)
            if rol != self.rol:
                self.assertIsNone(q, rol)
            else:
                self.assertEqual(q["paso"], "diagnosticar")
                self.q = q
        self.q.update(turno="a"*32, inicio=1100, hasta=1300, propuesta=self.ref, numero=0)
        self.m["cola"][self.rol] = self.q

    def sin_aprobacion(self):
        self.assertEqual(self.m["propuestas"], {"D05": self.ref})
        for k in ("dictamen", "aprobacion", "evidencias", "justificantes", "vigentes"):
            self.assertFalse(self.m[k], k)
        self.assertEqual(self.m["numero"], 0)
        self.assertEqual(flujo.inventario(self.root), self.m["base"])

    def terminar(self, decision, texto=DIAGNOSTICO, ahora=1200):
        salida = dict(texto=texto + "\n" + decision)
        flujo.finalizar(self.reg, self.m, self.tareas, self.rol, self.q, salida, ahora, opus=True)
        self.assertNotIn(self.rol, self.m["cola"])
        self.assertEqual(self.m["historial"][-1]["paso"], "diagnosticar")
        self.sin_aprobacion()
        with self.assertRaises(jornada.Halt):
            flujo.finalizar(self.reg, self.m, self.tareas, self.rol, self.q, salida, ahora, opus=True)
        self.assertEqual(len(self.m["historial"]), 1)

    def test_diagnostico_permite_una_correccion_sin_aprobar_ni_reiniciar(self):
        for area in ("A", "B"):
            with self.subTest(area=area):
                self.preparar(area)
                self.terminar("DEVOLVER")
                self.assertEqual(self.m["estado"]["D05"], "corregir")
                self.assertEqual(self.m["devoluciones"]["D05"], 4)
                self.assertEqual(self.m["diagnosticos"]["D05"], self.m["historial"][-1]["respuesta"])
                self.assertIn(DIAGNOSTICO, self.m["incidencias"]["D05"])
                editor = self.m["correcciones"]["D05"]
                self.assertTrue(plan.compatible(self.t, editor, total=40))
                self.assertEqual(plan.elegir(self.tareas, self.m, editor, 1210)[0]["paso"], "corregir")
                flujo.devolver(self.m, self.t, CAUSA, True)
                self.assertEqual(self.m["estado"]["D05"], "bloqueada")
                self.assertNotIn("D05", self.m["correcciones"])
                self.sin_aprobacion()

    def test_aprobar_bloquear_y_texto_insuficiente_no_habilitan_escritor(self):
        for decision, texto in (("APROBAR", DIAGNOSTICO), ("BLOQUEAR", DIAGNOSTICO),
                                ("DEVOLVER", "Hay que revisar el ejemplo una vez más.")):
            with self.subTest(decision=decision):
                self.preparar()
                self.terminar(decision, texto)
                self.assertEqual(self.m["estado"]["D05"], "bloqueada")
                self.assertNotIn("D05", self.m["correcciones"])

    def test_repetir_el_motivo_anterior_no_es_un_diagnostico_nuevo(self):
        self.preparar()
        self.m["incidencias"]["D05"] = CAUSA + "\nDEVOLVER"
        self.terminar("DEVOLVER", CAUSA)
        self.assertEqual(self.m["estado"]["D05"], "bloqueada")
        self.assertNotIn("D05", self.m["correcciones"])

    def test_diagnostico_vencido_no_habilita_escritor(self):
        self.preparar()
        self.terminar("DEVOLVER", ahora=self.q["hasta"])
        self.assertEqual(self.m["estado"]["D05"], "diagnosticar")
        self.assertNotIn("D05", self.m["correcciones"])
