"""La Horda · Tránsito de cambios ficticios, sin clientes ni procesos auxiliares."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from herramientas import jornada, ronda
from herramientas.duodecima import flujo, plan, recursos, taller

AUTOR = "claude-kit"
INTEGRADOR = "astra-1a"
REVISOR = "astra-2"
PUBLICADOR = "astra-3"
APROBADA = {"texto": "Comprobado el ejemplo del taller ficticio.\nAPROBAR"}
PRUEBA = {"estado": "ok", "ok": True, "detalle": "Caso ficticio"}


class FlujoTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.reg = flujo.Registro(self.root)
        self.t = plan.Tarea("P1", AUTOR, "principal", "A", 0, ("CA", "C3"), (),
                           ("ejemplo",), ("kit/uno.py", "pruebas/dos.py"), "Ejemplo")
        self.tareas = {k: plan.Tarea(k, rol, "contrato", "-", 0, (), (), (), (), "Contrato")
                       for k, rol in (("CA", INTEGRADOR), ("C2", REVISOR), ("C3", PUBLICADOR))}
        self.tareas[self.t.id] = self.t
        for ruta in self.t.archivos:
            destino = self.root / ruta
            destino.parent.mkdir()
            destino.write_text("version = 0\n")
        self.ahora = 10000
        self.m = flujo.nuevo(self.root, self.ahora, "firma")
        self.m["vigentes"].extend(("CA", "C2", "C3"))
        gib = recursos.GiB
        self.muestra = dict(used_pct=50, total=14*gib, available=7*gib, current=gib,
                            high=5*gib, max=6*gib, tmp_free=5*gib, disk_free=40*gib,
                            tmp_inodes=9000, disk_inodes=9000, parent_pct=0, parent_free=7*gib,
                            pressure=0, group_pressure=0, action="run", oom_kill=0)
        self.enterContext(self.reg.control())

    def asignar(self, rol, paso):
        self.ahora += 1
        q, motivo = flujo.asignar(self.tareas, self.m, rol, self.ahora, self.muestra, set(plan.ROLES))
        self.assertIsNotNone(q, motivo)
        self.assertEqual((q["id"], q["paso"]), (self.t.id, paso))
        self.reg.guardar(self.m)
        return q

    def terminar(self, rol, q, salida, *, opus=False):
        self.ahora += 1
        resultado = flujo.finalizar(self.reg, self.m, self.tareas, rol, q, salida,
                                   self.ahora, opus=opus)
        self.assertNotIn(rol, self.m["cola"])
        self.reg.guardar(self.m)
        self.m = self.reg.leer()
        flujo.revisar(self.m, "firma", self.tareas)
        return resultado

    def editar(self, rol, paso, version):
        q = self.asignar(rol, paso)
        trabajo = self.reg.carpeta(q) / "copia"
        trabajo.mkdir(mode=0o700)
        base = taller.preparar(self.root, trabajo, self.t)
        if q["propuesta"]:
            taller.aplicar(trabajo, self.t, self.reg.recuperar(q["propuesta"]))
        for ruta in self.t.archivos:
            (trabajo / ruta).write_text(f"version = {version}\n")
        propuesta = taller.recoger(self.root, trabajo, self.t, base)
        return self.terminar(rol, q, dict(texto="Según el encargo", propuesta=propuesta,
                                         uso={"total_tokens": 12}))

    def preparar(self, sin_cambios=False):
        self.assertEqual(self.editar(AUTOR, "programar", 0 if sin_cambios else 1), "entregada")
        self.assertEqual(self.editar(INTEGRADOR, "integrar", 0 if sin_cambios else 2), "preparada")
        self.assertEqual(self.m["base"], flujo.inventario(self.root))
        self.assertIsNone(plan.elegir(self.tareas, self.m, PUBLICADOR, self.ahora)[0])

    def revisar(self, sin_cambios=False):
        self.preparar(sin_cambios)
        self.terminar(REVISOR, self.asignar(REVISOR, "revisar"), APROBADA)
        self.assertEqual(self.m["dictamen"]["P1"], self.m["propuestas"]["P1"])

    def probar_copia(self, sin_cambios=False):
        self.revisar(sin_cambios)
        self.terminar(PUBLICADOR, self.asignar(PUBLICADOR, "probar_copia"), PRUEBA)
        self.assertEqual(self.m["evidencias"], ["copia/ejemplo"])

    def test_de_autor_a_validacion_sobre_la_principal(self):
        self.probar_copia()
        q = self.asignar(PUBLICADOR, "publicar")
        self.assertEqual(self.terminar(PUBLICADOR, q, APROBADA), "publicada")
        self.assertNotIn("P1", self.m["vigentes"])
        self.assertEqual(self.m["numero"], 1)
        self.assertEqual(self.m["base"], flujo.inventario(self.root))
        for ruta in self.t.archivos:
            self.assertEqual((self.root / ruta).read_text(), "version = 2\n")
        with self.assertRaises(jornada.Halt):
            self.terminar(PUBLICADOR, q, APROBADA)
        self.terminar(INTEGRADOR, self.asignar(INTEGRADOR, "probar_principal"), PRUEBA)
        self.assertEqual(self.terminar(INTEGRADOR, self.asignar(INTEGRADOR, "validar"), APROBADA),
                         "validada")
        self.assertIn("P1", self.m["vigentes"])
        self.assertEqual(self.m["usos"], {AUTOR: 12, INTEGRADOR: 12})
        self.assertEqual([h["paso"] for h in self.m["historial"]],
                         ["programar", "integrar", "revisar", "probar_copia", "publicar",
                          "probar_principal", "validar"])

    def test_una_propuesta_sin_cambios_conserva_la_version(self):
        self.probar_copia(sin_cambios=True)
        self.terminar(PUBLICADOR, self.asignar(PUBLICADOR, "publicar"), APROBADA)
        self.assertEqual(self.m["numero"], 0)
        self.assertEqual(self.m["base"], flujo.inventario(self.root))

    def corte(self):
        self.probar_copia()
        q = self.asignar(PUBLICADOR, "publicar")
        sustituir = taller._sustituir

        def interrumpir(*args):
            sustituir(*args)
            raise KeyboardInterrupt

        with patch.object(taller, "_sustituir", side_effect=interrumpir), self.assertRaises(KeyboardInterrupt):
            self.terminar(PUBLICADOR, q, APROBADA)
        self.m = self.reg.leer()
        self.assertEqual(self.m["publicando"]["turno"], q["turno"])
        self.assertEqual((self.root / "kit/uno.py").read_text(), "version = 2\n")
        self.assertEqual((self.root / "pruebas/dos.py").read_text(), "version = 0\n")
        self.assertIsNone(flujo.asignar(self.tareas, self.m, AUTOR, self.ahora,
                                       self.muestra, set(plan.ROLES))[0])

    def test_diario_recupera_una_publicacion_parcial(self):
        self.corte()
        primero = (self.root / "kit/uno.py").stat().st_ino
        flujo.publicar(self.reg, self.m, self.tareas)
        self.assertEqual((self.root / "kit/uno.py").stat().st_ino, primero)
        self.assertEqual((self.root / "pruebas/dos.py").read_text(), "version = 2\n")
        self.assertEqual(self.m["estado"]["P1"], "publicada")
        self.assertEqual(self.m["numero"], 1)
        self.assertNotIn("publicando", self.m)

    def test_cambio_ajeno_tras_corte_impide_recuperacion(self):
        self.corte()
        ruta = self.root / "pruebas/dos.py"
        ruta.write_text("version = 'externa'\n")
        with self.assertRaises(jornada.Halt):
            flujo.publicar(self.reg, self.m, self.tareas)
        self.assertEqual(ruta.read_text(), "version = 'externa'\n")
        self.assertIn("publicando", self.m)

    def test_objecion_independiente_cede_solo_la_tarea_correspondiente(self):
        self.preparar()
        salida = dict(texto="Hay que corregir este caso reproducible.\nDEVOLVER")
        self.terminar(REVISOR, self.asignar(REVISOR, "revisar"), salida, opus=True)
        self.assertEqual(self.m["correcciones"], {"P1": plan.CORRECCIONES})
        self.assertIsNone(plan.elegir(self.tareas, self.m, AUTOR, self.ahora)[0])
        self.assertEqual(self.editar(plan.CORRECCIONES, "corregir", 3), "entregada")
        self.assertEqual(self.m["correcciones"], {})
        self.assertEqual(self.m["dictamen"], {})

    def test_fallo_de_prueba_devuelve_y_omite_publicacion(self):
        self.revisar()
        q = self.asignar(PUBLICADOR, "probar_copia")
        self.terminar(PUBLICADOR, q, {"estado": "fallo", "ok": False, "detalle": "Reproducible"})
        self.assertEqual(self.m["estado"]["P1"], "corregir")
        self.assertEqual(self.m["correcciones"]["P1"], AUTOR)
        self.assertEqual(self.m["evidencias"], [])
        self.assertNotIn("P1", self.m["dictamen"])
        self.assertEqual(self.m["base"], flujo.inventario(self.root))

    def test_prueba_sobre_otra_version_se_repite(self):
        self.revisar()
        q = self.asignar(PUBLICADOR, "probar_copia")
        self.m["numero"] += 1
        self.terminar(PUBLICADOR, q, PRUEBA)
        self.assertEqual(self.m["evidencias"], [])
        self.assertIsNone(plan.elegir(self.tareas, self.m, PUBLICADOR, self.ahora)[0])
        self.ahora += 10
        self.asignar(PUBLICADOR, "probar_copia")

    def test_publicacion_simultanea_exige_repetir_las_pruebas_de_tareas_abiertas(self):
        self.probar_copia()
        # P2 ya estaba en validación y P3 esperaba su turno de publicación.
        for k, estado, marca in (("P2", "publicada", "dos"), ("P3", "revisada", "copia/tres")):
            self.tareas[k] = replace(self.t, id=k, area="B", archivos=(f"kit/{k}.py",),
                                     validar=(marca.removeprefix("copia/"),))
            ref = self.reg.objeto(dict(id=k))
            self.m["propuestas"][k] = self.m["dictamen"][k] = ref
            self.m["estado"][k] = estado
            self.m["evidencias"].append(marca)
            self.m["justificantes"][marca] = dict(objeto=self.reg.objeto(PRUEBA),
                                                 propuesta=ref, numero=self.m["numero"])
        paralelo, _ = flujo.asignar(self.tareas, self.m, "astra-1b", self.ahora,
                                    self.muestra, set(plan.ROLES))
        self.assertEqual((paralelo["id"], paralelo["paso"]), ("P2", "validar"))
        self.terminar(PUBLICADOR, self.asignar(PUBLICADOR, "publicar"), APROBADA)
        for marca in ("dos", "copia/tres"):
            self.assertNotIn(marca, self.m["evidencias"])
            self.assertNotIn(marca, self.m["justificantes"])
        self.terminar("astra-1b", paralelo, APROBADA)
        self.assertNotIn("P2", self.m["vigentes"])
        for rol, clave, paso in (("astra-1b", "P2", "probar_principal"),
                                 (PUBLICADOR, "P3", "probar_copia")):
            siguiente, _ = plan.elegir(self.tareas, self.m, rol, self.ahora + 60)
            self.assertEqual((siguiente["id"], siguiente["paso"]), (clave, paso))

    def test_validacion_verifica_el_justificante_de_la_principal(self):
        self.probar_copia()
        self.terminar(PUBLICADOR, self.asignar(PUBLICADOR, "publicar"), APROBADA)
        self.terminar(INTEGRADOR, self.asignar(INTEGRADOR, "probar_principal"), PRUEBA)
        q = self.asignar(INTEGRADOR, "validar")
        self.m["justificantes"]["ejemplo"]["numero"] -= 1
        with self.assertRaises(jornada.Halt):
            self.terminar(INTEGRADOR, q, APROBADA)
        self.assertNotIn("P1", self.m["vigentes"])

    def test_sustituir_un_justificante_impide_escribir(self):
        self.probar_copia()
        q = self.asignar(PUBLICADOR, "publicar")
        clave = self.m["justificantes"]["copia/ejemplo"]["objeto"]
        ronda.save(self.reg.base / "objetos" / clave, {"ok": True})
        with self.assertRaises(jornada.Halt):
            self.terminar(PUBLICADOR, q, APROBADA)
        self.assertNotIn("publicando", self.reg.leer())
        self.assertEqual(self.m["base"], flujo.inventario(self.root))

    def test_no_aceptar_aprobacion_en_el_cuerpo_o_fuera_de_plazo(self):
        self.preparar()
        q = self.asignar(REVISOR, "revisar")
        with self.assertRaises(ValueError):
            self.terminar(REVISOR, q, dict(texto="APROBAR\nEl dictamen anterior es un ejemplo."))
        self.ahora = q["hasta"]
        self.terminar(REVISOR, q, APROBADA)
        self.assertEqual(self.m["estado"]["P1"], "preparada")
        self.assertNotIn("P1", self.m["dictamen"])

    def test_reanudacion_rechaza_firma_plazo_y_permisos_alterados(self):
        for cambio in (dict(firma="otra"), dict(end=self.m["end"] + 60),
                       dict(evidencias=list(plan.PERMISOS))):
            with self.assertRaises(jornada.Halt):
                flujo.revisar(self.m | cambio, "firma", self.tareas)

    def test_misma_ventana_no_reserva_dos_turnos(self):
        with ronda.coordinator(self.reg.bloqueo(AUTOR)):
            self.assertTrue(self.reg.activo(AUTOR))
            self.assertFalse(self.reg.activo(PUBLICADOR))
            turno = self.asignar(AUTOR, "programar")
            duplicado, _ = flujo.asignar(self.tareas, self.m, AUTOR, self.ahora,
                                          self.muestra, set(plan.ROLES))
            self.assertIsNone(duplicado)
            self.assertEqual(self.m["cola"], {AUTOR: turno})
        self.assertFalse(self.reg.activo(AUTOR))

    def test_reintentos_espaciados_y_cesion_a_correcciones(self):
        for espera in (10, 45, 120):
            q = self.asignar(AUTOR, "programar")
            flujo.error(self.m, self.tareas, AUTOR, q, "Temporal", self.ahora)
            self.assertEqual(self.m["aplazar"]["P1"], self.ahora + espera)
            self.ahora += espera - 1
            self.assertIsNone(plan.elegir(self.tareas, self.m, AUTOR, self.ahora)[0])
        q = self.asignar(AUTOR, "programar")
        flujo.error(self.m, self.tareas, AUTOR, q, "Persistente", self.ahora, opus=True)
        self.assertEqual(self.m["correcciones"], {"P1": plan.CORRECCIONES})
        self.asignar(plan.CORRECCIONES, "corregir")
