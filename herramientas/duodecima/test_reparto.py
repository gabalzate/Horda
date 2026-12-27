"""La Horda · Selección con inventarios ficticios, sin procesos ni escrituras."""
from dataclasses import replace
from pathlib import Path
from unittest import TestCase

if Path(__file__).resolve().parent.name == "apoyo12":
    from apoyo12 import plan
else:
    from herramientas.duodecima import plan

from herramientas.duodecima import recursos


class RepartoTests(TestCase):
    def setUp(self):
        self.ts = {k:t for k,t in plan.cargar(iniciada=True).items() if k not in plan.COMPARTIDAS}
        self.m = plan.crear(0)
        self.m.update(optimizado=True, en_linea=list(plan.ROLES), autores={})
        self.m["vigentes"] = ["CA", "CB", "C2", "C3", "M17", "J20", "D09"]
        gib = recursos.GiB
        self.s = dict(used_pct=50, total=14*gib, available=7*gib, current=gib, high=5*gib,
                      max=6*gib, tmp_free=5*gib, disk_free=40*gib, tmp_inodes=9000,
                      disk_inodes=9000, parent_pct=0, parent_free=7*gib,
                      pressure=0, group_pressure=0, action="run", oom_kill=0)

    def elegir(self, rol, ahora=0):
        return plan.elegir(self.ts, self.m, rol, ahora)[0]

    def reservar(self, rol, ahora=0):
        return plan.reservar(self.ts, self.m, rol, ahora, self.s, coste=200*recursos.MiB,
                             reserva=0, plazas=0)[0]

    def test_inactivo_conserva_integradores_y_titulares(self):
        self.m["optimizado"] = False
        self.m["estado"].update(J28="entregada", J26="entregada")
        self.assertIsNone(self.elegir("astra-1b"))
        self.assertIsNone(self.elegir(plan.CORRECCIONES))
        self.assertEqual(self.elegir("astra-1a")["id"], "J26")

    def test_descendientes_unicos_y_vigencia(self):
        self.m["estado"].update(J28="entregada", J26="entregada", D05="entregada")
        pesos = plan.impacto(self.ts, self.m)
        self.assertEqual([pesos[k] for k in ("J28", "J26", "D05", "R18")], [10, 5, 1, 0])
        self.m["vigentes"].append("J30")
        self.m["estado"].update(D12="bloqueada", R12="descartada")
        pesos = plan.impacto(self.ts, self.m)
        self.assertEqual((pesos["J28"], pesos["D05"]), (7, 0))

    def test_tres_integradores_por_prioridad_e_independencia_del_orden(self):
        self.m["estado"].update(J28="entregada", J26="entregada", D05="entregada",
                                R13="entregada", R14="entregada")
        for rol, esperado in ((plan.CORRECCIONES, "D05"), ("astra-1b", "J26"), ("astra-1a", "J28")):
            ticket = self.reservar(rol)
            self.assertEqual((ticket["id"], ticket["paso"]), (esperado, "integrar"))
        self.assertIsNone(self.elegir("astra-2"))
        self.assertIsNone(self.elegir("astra-3"))

    def test_si_titular_esta_disponible_se_respeta_y_si_falta_se_reparte(self):
        self.m["estado"]["J28"] = "entregada"
        self.assertIsNone(self.elegir("astra-1b"))
        self.assertIsNone(self.elegir(plan.CORRECCIONES))
        self.m["en_linea"].remove("astra-1a")
        self.assertEqual(self.elegir("astra-1b")["id"], "J28")
        self.m["pausas"].append("astra-1b")
        self.assertEqual(self.elegir(plan.CORRECCIONES)["id"], "J28")
        self.m["autores"]["J28"] = [plan.CORRECCIONES]
        self.assertIsNone(self.elegir(plan.CORRECCIONES))

    def test_integrador_ocupado_y_autor_no_integran_dos_veces(self):
        self.m["estado"]["J26"] = "entregada"
        self.m["autores"]["J26"] = ["claude-kit", "astra-1a", plan.CORRECCIONES]
        self.assertEqual(self.reservar("astra-1b")["id"], "J26")
        self.assertIsNone(self.elegir("astra-1a"))
        self.assertIsNone(self.elegir(plan.CORRECCIONES))
        self.m["cola"].clear()
        self.m["estado"]["J26"] = "publicada"
        self.m["evidencias"].append("respuesta-incierta")
        self.assertEqual(self.elegir("astra-1a")["paso"], "validar")
        self.assertIsNone(self.elegir(plan.CORRECCIONES))

    def test_correccion_y_diagnostico_tienen_responsable_explicito(self):
        self.m["estado"].update(J28="entregada", D05="corregir")
        self.m["en_linea"] = [plan.CORRECCIONES]
        self.m["correcciones"]["D05"] = plan.CORRECCIONES
        self.assertEqual(self.elegir(plan.CORRECCIONES)["paso"], "corregir")
        self.m["correcciones"]["D05"] = "claude-kit"
        self.m["vigentes"].extend(["J26", "J34"])
        self.assertEqual(self.elegir("claude-kit")["paso"], "corregir")
        self.m["estado"]["D05"] = "diagnosticar"
        self.m["estado"]["J28"] = "bloqueada"
        self.assertEqual(self.elegir("astra-1a")["paso"], "diagnosticar")
        self.assertIsNone(self.elegir("astra-1b"))
        self.m["estado"]["D05"] = "corregir"
        self.m["correcciones"]["D05"] = "astra-2"
        with self.assertRaises(ValueError):
            self.elegir("astra-2")

    def test_competencias_y_limites_nan(self):
        for rol, limite in (("max-integridad", 115000), ("deepseek-reproduccion", 150000)):
            self.assertTrue(plan.compatible(self.ts["J20"], rol, total=limite))
            self.assertFalse(plan.compatible(self.ts["J20"], rol, total=limite+1))
        for rol in ("kimi", "qwen4-max", "astra-3"):
            self.assertFalse(plan.compatible(self.ts["J20"], rol, total=42))

    def test_apoyo_en_lectura_si_el_titular_esta_ocupado(self):
        self.m["cola"]["astra-1a"] = {"id": "J28", "paso": "integrar"}
        for estado, paso in (("publicada", "validar"), ("diagnosticar", "diagnosticar")):
            self.m["estado"]["J26"] = estado
            self.m["evidencias"] = ["respuesta-incierta"]
            self.assertIsNone(self.elegir(plan.CORRECCIONES))
            self.assertEqual(self.reservar("astra-1b")["paso"], paso)
            self.m["cola"].pop("astra-1b")
        self.m["pruebas_locales"] = True
        self.m["estado"]["J26"] = "publicada"
        self.m["evidencias"] = []
        self.assertEqual(self.reservar("astra-1b")["paso"], "probar_principal")
        self.m["cola"].pop("astra-1a")
        self.assertIsNone(self.elegir("astra-1a"))

    def test_correccion_excesiva_para_un_perfil_no_frena_a_los_demas(self):
        self.m["estado"]["J31"] = "corregir"
        self.m["correcciones"]["J31"] = "deepseek-datos"
        self.m["bytes"] = {"J31": 151000}
        self.assertEqual(self.elegir("deepseek-datos")["id"], "J32")
        self.m["bytes"]["J31"] = 120000
        self.assertEqual(self.elegir("deepseek-datos")["paso"], "corregir")

    def test_porcentaje_de_reservas_no_bloquea_correcciones(self):
        self.m["estado"].update(D05="entregada", J26="entregada", J28="entregada",
                                J29="entregada", R13="entregada", R14="entregada")
        self.m["vigentes"].extend(["J28", "J20"])
        self.m["estado"]["J30"] = "entregada"
        self.assertIsNone(self.elegir("kimi", 0))
        self.assertIsNone(self.elegir("kimi", 301))
        self.m["estado"]["R19"] = "corregir"
        self.assertEqual(self.elegir("kimi", 302)["paso"], "corregir")
        self.m["estado"].pop("R19")
        self.m["estado"]["R13"] = "bloqueada"
        self.assertEqual(self.elegir("kimi", 303)["id"], "R19")

    def test_ruta_compartida_solo_espera_cinco_minutos_una_vez(self):
        for n, origen in (("N01", "R14"), ("N02", "R13")):
            self.ts[n] = replace(self.ts[origen], id=n, responsable="claude-autonomia")
        self.m["vigentes"].extend(["J29", "R19"])
        self.assertIsNone(self.reservar("kimi", 0))
        self.assertIsNone(self.reservar("kimi", 299))
        self.assertEqual(self.reservar("kimi", 300)["id"], "N01")
        self.m["cola"].clear()
        self.m["estado"]["N01"] = "entregada"
        self.assertEqual(self.reservar("kimi", 301)["id"], "N02")
        self.assertEqual(self.m["asignadas"], {"N01": "kimi", "N02": "kimi"})
        self.m["cola"].clear()
        self.m["vigentes"].remove("J29")
        self.assertEqual(self.reservar("kimi", 302)["id"], "J29")
        self.assertNotIn("kimi", self.m["espera"])

    def test_conserva_limites_y_no_adelanta_reservas_en_pausa(self):
        self.m["estado"].update(J29="bloqueada", J26="entregada")
        self.assertEqual(plan.elegir(self.ts, self.m, "kimi", 0), (None, "sin_tarea"))
        self.m["pausas"].append("kimi")
        self.assertIsNone(self.reservar("kimi", 300))
        self.m["pausas"].clear()
        self.assertIsNone(self.reservar("kimi", 301))
        self.s["current"] = self.s["high"]
        self.assertIsNone(self.reservar("kimi", 601))
        self.assertIsNone(self.reservar("astra-1a", 601))
        self.s["current"] = recursos.GiB
        self.assertIsNone(self.elegir("kimi", 330*60))
        self.assertIsNone(self.elegir("astra-1a", 390*60))
        self.assertEqual(self.elegir("astra-3", 390*60)["id"], "Z01")
        self.assertIsNone(self.elegir("astra-3", 480*60))
