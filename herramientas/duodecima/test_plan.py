"""La Horda · Asignación con reloj y presupuestos ficticios, sin lanzar clientes."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from herramientas.duodecima import metricas, plan, recursos


class PlanTests(TestCase):
    def setUp(self):
        # El tamaño actual de las fuentes no es el que tenían al iniciar la jornada 12.
        self.tareas = plan.cargar(iniciada=True)
        self.m = plan.crear(10000)
        self.contratos = [k for k, t in self.tareas.items() if t.clase == "contrato"]
        self.m["vigentes"] = self.contratos.copy()
        self.m["estado"] = dict.fromkeys(self.contratos, "cerrada")
        gib = recursos.GiB
        self.s = dict(used_pct=50, total=14*gib, available=7*gib, current=gib, high=5*gib,
                      max=6*gib, tmp_free=5*gib, disk_free=40*gib, tmp_inodes=9000,
                      disk_inodes=9000, parent_pct=0, parent_free=7*gib,
                      pressure=0, group_pressure=0, action="run", oom_kill=0)

    def elegir(self, rol, segundos=0):
        return plan.elegir(self.tareas, self.m, rol, 10000+segundos)[0]

    def reservar(self, rol, segundos=0):
        return plan.reservar(self.tareas, self.m, rol, 10000+segundos, self.s,
                             coste=400*recursos.MiB, reserva=0, plazas=0)

    def test_limite_de_tamano_al_iniciar_una_jornada(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        tabla = root / plan.TABLA
        tabla.parent.mkdir(parents=True)
        tabla.write_bytes((plan.jornada.ROOT / plan.TABLA).read_bytes())
        for tarea in self.tareas.values():
            for nombre in tarea.archivos:
                archivo = root / nombre
                archivo.parent.mkdir(parents=True, exist_ok=True)
                archivo.touch()
        self.assertEqual(plan.cargar(root), self.tareas)
        for clave, limite in (("J30", 150_000), ("J31", 115_000)):
            with self.subTest(tarea=clave):
                archivo = root / self.tareas[clave].archivos[0]
                archivo.write_bytes(b"x" * (limite + 1))
                with self.assertRaisesRegex(ValueError, "Dividir antes de programar"):
                    plan.cargar(root)
                self.assertEqual(plan.cargar(root, iniciada=True), self.tareas)
                archivo.write_bytes(b"")

    def test_reparto_y_dependencias(self):
        self.assertIn("9 talleres", plan.verificar(self.tareas))
        self.assertEqual(len(plan.ROLES), 14)
        self.assertNotIn("qwen4", plan.NAN)
        self.assertFalse(self.elegir("opus-correcciones"))
        self.assertEqual(self.elegir("claude-kit")["id"], "J26")
        self.assertEqual(self.elegir("claude-autonomia")["id"], "J28")
        self.assertEqual(self.elegir("kimi")["id"], "J29")
        self.m["estado"].update(J26="entregada", J28="entregada")
        self.assertIsNone(self.elegir("astra-1a"))
        self.m["vigentes"].append("J20")
        self.assertEqual(self.elegir("astra-1a")["paso"], "integrar")

    def test_comprobacion_detecta_integracion_incompleta(self):
        self.tareas["J33"] = replace(self.tareas["J33"], integrar=("J26", "J28", "J29"))
        with self.assertRaisesRegex(ValueError, "J33"):
            plan.verificar(self.tareas)

    def test_recorrido_desde_los_contratos_hasta_el_cierre(self):
        # Cada vuelta concede el siguiente paso a quien le corresponde.
        # Los resultados son ficticios y existen solo en esta prueba.
        self.m = plan.crear(10000)
        siguientes = dict(programar="entregada", integrar="preparada",
                          revisar="revisada", publicar="publicada")
        for minuto in (*range(80), 330, 390, 435, 465):
            if minuto == 435:
                self.m["evidencias"].extend(plan.PERMISOS)
            for rol in plan.ROLES:
                encargo, _ = self.reservar(rol, minuto*60)
                if not encargo:
                    continue
                tarea = self.tareas[encargo["id"]]
                paso = encargo["paso"]
                self.m["cola"].pop(rol)
                if not tarea.archivos or paso == "validar":
                    if not tarea.archivos:
                        self.m["evidencias"].extend(tarea.validar)
                    self.assertFalse(plan.faltan(tarea, "validar", self.m["vigentes"],
                                                 self.m["evidencias"]))
                    self.m["vigentes"].append(tarea.id)
                    continue
                self.m["estado"][tarea.id] = siguientes[paso]
                if paso == "revisar":
                    self.m["evidencias"].extend(f"copia/{nombre}" for nombre in tarea.validar)
                if paso == "publicar":
                    self.m["evidencias"].extend(tarea.validar)
        self.assertCountEqual(self.m["vigentes"], self.tareas.keys())

    def test_limite_de_tres_entregas_incluye_las_reservas(self):
        self.m["estado"].update(D05="entregada", D09="entregada", D12="entregada")
        for segundos in (0, 300, 500):
            self.assertEqual(self.reservar("deepseek-reproduccion", segundos), (None, "integracion"))

    def test_sin_contrato_no_se_salta_ni_al_reasignar(self):
        for clave in ("C3", "CB"):
            self.m["vigentes"] = [k for k in self.contratos if k != clave]
            self.assertIsNone(self.elegir("kimi"))
            self.assertIsNone(self.elegir("kimi", 600))

    def test_bloqueo_continuo_se_conserva_y_activa_alternativa(self):
        self.m["estado"]["J29"] = "bloqueada"
        self.assertEqual(self.reservar("kimi"), (None, "dependencia"))
        self.m = json.loads(json.dumps(self.m))
        self.m["estado"]["J29"] = "entregada"
        self.assertEqual(self.reservar("kimi", 299), (None, "integracion"))
        t, motivo = self.reservar("kimi", 300)
        self.assertEqual((t["id"], t["alternativa"], motivo), ("R19", True, "trabajo"))
        self.assertEqual(metricas.resumen(self.m, 10300)["global"]["espera"], 300)
        self.assertEqual(self.reservar("kimi", 301), (None, "trabajo"))
        self.assertEqual(len(self.m["cola"]), 1)

    def test_liberar_tarea_principal_tiene_prioridad(self):
        self.m["estado"]["J29"] = "bloqueada"
        self.elegir("kimi")
        self.m["estado"]["J29"] = "nueva"
        self.assertEqual(self.elegir("kimi", 300)["id"], "J29")

    def test_pausa_interrumpe_el_contador_y_no_salta_presion(self):
        self.m["estado"]["J30"] = "entregada"
        self.reservar("qwen4-max")
        self.m["pausas"].append("qwen4-max")
        self.assertEqual(self.reservar("qwen4-max", 300), (None, "pausa"))
        self.m["pausas"].clear()
        self.assertIsNone(self.elegir("qwen4-max", 301))
        self.s["current"] = self.s["high"]
        self.assertEqual(self.reservar("qwen4-max", 601), (None, "recursos"))
        self.assertEqual(self.m["cola"], {})

    def test_dos_talleres_no_reservan_el_mismo_archivo(self):
        self.tareas["J29"] = replace(self.tareas["J29"], archivos=self.tareas["J30"].archivos)
        self.assertEqual(self.reservar("qwen4-max")[0]["id"], "J30")
        self.assertEqual(self.reservar("kimi"), (None, "archivos"))
        self.assertEqual(self.reservar("kimi", 300)[0]["id"], "R19")

    def test_correcciones_requieren_cesion_del_mismo_encargo(self):
        self.m["estado"]["J20"] = "corregir"
        self.assertIsNone(self.elegir("opus-correcciones"))
        self.m["correcciones"]["J20"] = "opus-correcciones"
        self.assertEqual(self.reservar("opus-correcciones")[0]["id"], "J20")
        self.assertEqual(self.elegir("deepseek-datos")["id"], "J32")
        self.m["correcciones"]["J20"] = "kimi"
        with self.assertRaises(ValueError):
            self.elegir("kimi")

    def test_reanudar_no_duplica_trabajo_vigente(self):
        self.m["estado"].clear()
        self.m["vigentes"].append("J29")
        self.assertIsNone(self.elegir("astra-1b"))
        self.assertIsNone(self.elegir("kimi"))

    def test_entrega_pendiente_protege_los_archivos_hasta_validar(self):
        self.tareas["J29"] = replace(self.tareas["J29"], archivos=self.tareas["J30"].archivos)
        self.m["vigentes"].append("J28")
        self.m["estado"]["J30"] = "entregada"
        self.assertEqual(self.reservar("kimi"), (None, "archivos"))
        self.assertEqual(self.elegir("astra-1b")["id"], "J30")
        self.m["vigentes"].append("J30")
        self.assertEqual(self.elegir("kimi")["id"], "J29")

    def test_publicar_exige_revision_y_prueba_de_copia(self):
        self.m["estado"]["J20"] = "preparada"
        self.assertEqual(self.elegir("astra-2")["paso"], "revisar")
        self.assertIsNone(self.elegir("astra-3"))
        self.m["estado"]["J20"] = "revisada"
        self.assertIsNone(self.elegir("astra-3"))
        self.m["evidencias"].append("copia/pg-j20")
        self.assertEqual(self.elegir("astra-3")["paso"], "publicar")
        self.m["estado"]["J20"] = "publicada"
        self.assertIsNone(self.elegir("astra-1a"))
        self.m["evidencias"].append("pg-j20")
        self.assertEqual(self.elegir("astra-1a")["paso"], "validar")

    def test_recorrido_exige_revision_serie_y_permisos_vigentes(self):
        necesarios = ("J33","J34","J37","Z01")
        self.m["vigentes"].extend(necesarios)
        self.m["evidencias"].extend(plan.PERMISOS)
        self.assertIsNone(self.elegir("astra-1b", 435*60-1))
        self.assertEqual(self.elegir("astra-1b", 435*60)["id"], "J38")
        for campo, claves in (("vigentes", necesarios), ("evidencias", plan.PERMISOS)):
            for clave in claves:
                self.m[campo].remove(clave)
                self.assertIsNone(self.elegir("astra-1b", 435*60))
                self.m[campo].append(clave)
        self.assertIsNone(self.elegir("astra-1b", 465*60))

    def test_cierre_y_plazo_unico(self):
        self.assertEqual(self.elegir("kimi", 330*60-1)["id"], "J29")
        self.assertIsNone(self.elegir("kimi", 330*60))
        self.m["estado"]["J29"] = "corregir"
        self.assertEqual(self.elegir("kimi", 390*60-1)["paso"], "corregir")
        self.assertIsNone(self.elegir("kimi", 390*60))
        for minuto, rol, clave in [(390,"astra-3","Z01"),(435,"astra-1a","Z02"),(465,"astra-3","Z03")]:
            self.assertEqual(self.elegir(rol, minuto*60)["id"], clave)
        self.assertIsNone(self.elegir("astra-3", 8*3600))
        self.m["end"] += 1
        with self.assertRaises(ValueError):
            self.elegir("astra-3", 8*3600)
