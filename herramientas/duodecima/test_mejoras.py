"""La Horda · Relevo del reparto sobre un registro temporal con historial ficticio."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from herramientas import jornada
from herramientas.duodecima import flujo, metricas
if __package__ == "apoyo12":
    from apoyo12 import mejoras, plan
else:
    from herramientas.duodecima import mejoras, plan


class MejorasTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.reg = flujo.Registro(self.root)
        if __package__ == "apoyo12":
            self.enterContext(patch.object(mejoras, "plan", plan))
        self.tareas = plan.cargar(iniciada=True)
        for t in self.tareas.values():
            for n in t.archivos:
                path = self.root / n
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("# versión inicial\n", encoding="utf-8")
        self.m = flujo.nuevo(self.root, 1000, "origen")
        self.m.update(numero=6, vigentes=["CA", "CB", "C2", "C3", "J20"],
                      estado=dict(CA="cerrada", CB="cerrada", C2="cerrada", C3="cerrada", J20="cerrada"),
                      devoluciones={"D05": 4, "R14": 4, "R17": 4, "R18": 4, "J26": 1},
                      usos={"claude-kit": 1300}, maximos={"ram": 71.4},
                      fallos={"J26/integrar": 1}, pausas=["kimi"], espera={"claude-kit": 1400},
                      reaperturas=[dict(id="C3", fecha=jornada.stamp(1010))])
        metricas.registrar(self.m, "claude-kit", 1100, "trabajo")
        metricas.registrar(self.m, "claude-kit", 1400, "integracion")
        self.ahora = 4600

    def propuesta(self, k, estado, texto="# corrección\n"):
        tarea = self.tareas[k]
        ref = self.reg.objeto(dict(id=k, cambios={tarea.archivos[0]: texto}))
        self.m["propuestas"][k] = ref
        self.m["estado"][k] = estado
        return ref

    def turno(self, k, paso, resultado, inicio, fin, rol=None, **extra):
        self.m["historial"].append(dict(id=k, rol=rol or self.tareas[k].responsable,
            paso=paso, resultado=resultado, inicio=inicio, fin=fin, **extra))

    def actualizar(self):
        return mejoras.actualizar(self.reg, self.m, self.tareas, self.ahora)

    def test_preserva_reloj_historia_uso_y_contadores(self):
        ref = self.propuesta("J26", "entregada")
        self.turno("J26", "programar", "entregada", 1100, 1120, propuesta=ref)
        self.turno("J26", "corregir", "entregada", 1120, 1140, "opus-correcciones", propuesta=ref)
        self.turno("J26", "corregir", "entregada", 1140, 1150, "opus-correcciones", propuesta=ref)
        self.m["avances"] = dict(J28=dict(ref="avance-parcial"))
        self.m["incidencias"]["D09"] = "Evidencia pendiente"
        self.m["detener"] = "Pausa externa"
        antes = deepcopy(self.m)
        with self.reg.control():
            self.reg.guardar(antes)
        despues = self.actualizar()
        self.assertTrue(despues["optimizado"])
        self.assertEqual(despues["cambio"], self.ahora)
        for k, valor in antes.items():
            self.assertEqual(despues[k], valor, k)
        self.assertEqual(self.reg.leer(), antes)
        self.assertEqual(metricas.resumen(despues, self.ahora), metricas.resumen(antes, self.ahora))
        self.assertEqual(despues["autores"]["J26"], ["claude-kit", "opus-correcciones"])
        self.assertEqual(flujo.inventario(self.root), antes["base"])
        preparado = deepcopy(despues)
        with self.assertRaises(jornada.Halt):
            self.actualizar()
        self.assertEqual(despues, preparado)

    def test_rechaza_reservas_pendientes_y_publicacion_sin_escribir(self):
        for estado in ("cola", "pendientes", "publicando"):
            with self.subTest(estado=estado):
                m = deepcopy(self.m)
                m[estado] = {"astra-3": {"id": "J20"}}
                antes = deepcopy(m)
                with self.assertRaises(jornada.Halt):
                    mejoras.actualizar(self.reg, m, self.tareas, self.ahora)
                self.assertEqual(antes, m)

    def test_invalida_solo_pruebas_abiertas_y_pide_repeticion(self):
        for k, etapa in (("J26", "revisada"), ("J28", "publicada"), ("J20", "cerrada")):
            ref = self.propuesta(k, etapa)
            self.m["dictamen"][k] = ref
            if etapa != "revisada":
                self.m["aprobacion"][k] = ref
            for nombre in flujo.marca(self.tareas[k], True) + flujo.marca(self.tareas[k], False):
                self.m["evidencias"].append(nombre)
                self.m["justificantes"][nombre] = dict(numero=6, propuesta=ref,
                    objeto=self.reg.objeto(dict(tarea=k, estado="ok")))
        antes = deepcopy(self.m)
        despues = self.actualizar()
        quitar = {"copia/respuesta-incierta", "latido"}
        self.assertEqual(set(despues["evidencias"]), set(antes["evidencias"]) - quitar)
        self.assertEqual(despues["justificantes"],
                         {k: v for k, v in antes["justificantes"].items() if k not in quitar})
        for campo in ("estado", "dictamen", "aprobacion", "propuestas", "vigentes"):
            self.assertEqual(despues[campo], antes[campo])
        seleccion = {k: self.tareas[k] for k in ("J20", "J26", "J28", "CA", "CB", "C2", "C3")}
        for rol, esperado in (("astra-3", "probar_copia"), ("astra-1a", "probar_principal")):
            q, _ = plan.elegir(seleccion, despues, rol, self.ahora)
            self.assertEqual(q["paso"], esperado)

    def test_reabre_solo_los_bloqueos_acotados_en_diagnostico(self):
        for k in ("D05", "R14", "R17", "R18", "J26"):
            self.propuesta(k, "bloqueada")
        self.m["estado"]["M17"] = "bloqueada"
        antes = deepcopy(self.m)
        m = self.actualizar()
        esperadas = {"D05", "R14", "R17", "R18"}
        self.assertEqual({k for k,v in m["estado"].items() if v=="diagnosticar"}, esperadas)
        self.assertEqual(m["estado"]["M17"], "bloqueada")
        self.assertEqual(m["estado"]["J26"], "bloqueada")
        self.assertEqual(m["reaperturas"][:1], antes["reaperturas"])
        nuevas = m["reaperturas"][1:]
        self.assertEqual({h["id"]: h["anterior"] for h in nuevas},
                         {k: antes["propuestas"][k] for k in esperadas})
        for campo in ("devoluciones", "historial", "correcciones", "vigentes", "propuestas"):
            self.assertEqual(m[campo], antes[campo])

    def test_no_reabre_sin_propuesta_o_con_menos_de_cuatro_devoluciones(self):
        self.propuesta("R17", "bloqueada")
        self.m["devoluciones"]["R17"] = 3
        self.m["estado"]["D05"] = "bloqueada"
        self.propuesta("R18", "entregada")
        self.assertEqual(self.actualizar()["reaperturas"], [dict(id="C3", fecha=jornada.stamp(1010))])

    def test_ultima_devolucion_durante_relevo_y_bloqueo_expreso(self):
        for k, decision in (("J28", "DEVOLVER"), ("D05", "BLOQUEAR")):
            self.propuesta(k, "bloqueada")
            self.m["devoluciones"][k] = 4
            respuesta = self.reg.objeto(dict(texto="Dictamen registrado en el último turno.\n" + decision))
            self.turno(k, "revisar", "bloqueada", 1200, 1220, "astra-2", respuesta=respuesta)
        m = self.actualizar()
        self.assertEqual(m["estado"]["J28"], "diagnosticar")
        self.assertEqual(m["estado"]["D05"], "bloqueada")

    def test_recupera_ultimo_fallo_real_y_bytes_de_la_propuesta(self):
        texto = "# ó 🚲\n"
        self.propuesta("D05", "bloqueada", texto)
        refs = []
        for i, estado in enumerate(("error", "fallo", "interrumpida", "ocupada")):
            ref = self.reg.objeto(dict(tarea="D05", estado=estado))
            refs.append(ref)
            self.turno("D05", "probar_copia", estado, 2100+i, 2101+i, "astra-3", prueba=ref)
        historia = deepcopy(self.m["historial"])
        m = self.actualizar()
        self.assertEqual(m["ultimo_fallo"], {"D05": refs[1]})
        self.assertEqual(m["bytes"]["D05"], len(texto.encode()) + sum(
            len((self.root / n).read_bytes()) for n in self.tareas["D05"].archivos[1:]))
        self.assertEqual(m["historial"], historia)

    def test_correcciones_por_disponibilidad_y_modelo(self):
        t = self.tareas["D05"]
        self.propuesta("D05", "entregada")
        m = self.actualizar()
        self.assertIsNone(mejoras.corregir(m, t, 1))
        m["en_linea"] = [t.responsable, "claude-kit", "opus-correcciones", "astra-3"]
        self.assertEqual(mejoras.corregir(m, t, 1), t.responsable)
        self.assertIn(mejoras.corregir(m, t, 2), plan.OPUS)
        self.assertIn(mejoras.corregir(m, t, 3), plan.OPUS)
        m["pausas"].extend(("claude-kit", "opus-correcciones"))
        m["bytes"]["D05"] = 150001
        self.assertIsNone(mejoras.corregir(m, t, 1))

    def test_indicadores_usan_primera_entrega_hasta_validacion_y_reservas(self):
        self.turno("J20", "programar", "entregada", 1100, 1200)
        self.turno("J20", "integrar", "preparada", 1200, 1230)
        self.turno("J20", "revisar", "corregir · claude-kit", 1230, 1280)
        self.turno("J20", "corregir", "entregada", 1290, 1300)
        self.turno("J20", "validar", "validada", 1310, 1320)
        self.turno("R17", "integrar", "reintento en 10 s", 1330, 1340)
        self.turno("R17", "validar", "validada", 1340, 1350)
        self.turno("J26", "programar", "entregada", 1360, 1400)
        self.turno("J26", "probar_copia", "bloqueada", 1400, 1500)
        self.m["vigentes"].append("R17")
        h = deepcopy(self.m["historial"])
        datos = mejoras.indicadores(self.m, self.tareas, self.ahora)
        self.assertEqual(datos["total"], sum(t.clase == "principal" for t in self.tareas.values()))
        self.assertEqual(datos["cerrados"], 1)
        self.assertEqual(datos["pendientes"], 1)
        self.assertEqual(datos["mediana"], 120)
        self.assertEqual(datos["mayor"], self.ahora - 1400)
        self.assertEqual(datos["reservas"], 25)
        self.assertEqual(datos["por_hora"], 1)
        self.assertEqual(datos["causas"], dict(revisar=1, probar_copia=1))
        self.assertEqual(self.m["historial"], h)

    def test_indicadores_vacios_y_plazo_maximo(self):
        datos = mejoras.indicadores(self.m, self.tareas, self.m["start"])
        for k in ("reservas", "por_hora", "mediana"):
            self.assertIsNone(datos[k])
        self.assertEqual(datos["mayor"], 0)
        self.turno("J20", "programar", "entregada", 1100, 1200)
        self.turno("J20", "validar", "validada", 1310, 1320)
        self.assertEqual(mejoras.indicadores(self.m, self.tareas, self.m["end"] + 3600)["por_hora"], .125)
