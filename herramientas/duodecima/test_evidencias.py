"""La Horda · Evidencias de una versión concreta sin iniciar agentes ni PostgreSQL."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from herramientas import jornada, taller8
from herramientas.duodecima import flujo, plan, postgres, validacion
if __package__ == "apoyo12":
    from apoyo12 import encargos
else:
    from herramientas.duodecima import encargos


class EvidenciasTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.tareas = plan.cargar(iniciada=True)
        self.reg = flujo.Registro(self.root)
        nombres = set(encargos.CONTEXTO["C3"]) | {"PLAN.txt", "piloto"}
        for clave, rutas in encargos.APOYO_LECTURA.items():
            nombres.update(rutas)
            nombres.update(self.tareas[clave].archivos)
        for nombre in nombres:
            ruta = self.root / nombre
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_text("# versión ficticia\n", encoding="utf-8")
        self.m = flujo.nuevo(self.root, 1000, "ejemplo")
        self.m["numero"] = 6

    def turno(self, clave, paso):
        archivos = self.tareas[clave].archivos
        propuesta = None
        if archivos:
            propuesta = self.reg.objeto(dict(id=clave, base={n: self.m["base"][n] for n in archivos},
                                            cambios={}, huellas={}))
            self.m["propuestas"][clave] = propuesta
        return dict(id=clave, paso=paso, hasta=2000, turno=uuid4().hex, propuesta=propuesta)

    def informe(self, q, *, copia=False, fallidas=(), version=None):
        tarea = self.tareas[q["id"]]
        version = version or validacion.version(self.root, tarea)
        ref = self.reg.objeto(dict(tarea=tarea.id, version=version, estado="fallo" if fallidas else "ok",
                                   pruebas=list(validacion.CASOS[tarea.id]), completa=True,
                                   segundos=1.25, ok=not fallidas, ejecutadas=3, fallidas=list(fallidas),
                                   omitidas=[], extra="información ajena"))
        if not fallidas:
            nombre, = flujo.marca(tarea, copia)
            self.m["evidencias"].append(nombre)
            self.m["justificantes"][nombre] = dict(numero=6, propuesta=q["propuesta"], objeto=ref)
        return ref

    def preparar(self, q):
        return encargos.preparar(self.reg, self.m, self.tareas, q)

    def test_validacion_no_mezcla_serie_inicial_y_principal(self):
        for clave in ("J20", "D09"):
            q = self.turno(clave, "validar")
            self.informe(q, copia=True, version="a"*64)
            actual = self.informe(q)
            with patch.object(postgres, "leer", side_effect=AssertionError("Serie de arranque")):
                copia, texto = self.preparar(q)
            self.assertIn("Antecedente de la copia candidata", texto)
            self.assertIn("Resultado vigente y satisfactorio en la principal publicada", texto)
            for caso in validacion.CASOS[clave]:
                self.assertIn(caso, texto)
            self.assertIn(actual, texto)
            self.assertIn(validacion.version(self.root, self.tareas[clave]), texto)
            self.assertIn(q["propuesta"], texto)
            for pareja in ('"ejecutadas": 3', '"ok": true', '"completa": true',
                           '"estado": "ok"', '"fallidas": []', '"omitidas": []'):
                self.assertIn(pareja, texto)
            for nombre in encargos.APOYO_LECTURA[clave]:
                self.assertTrue((copia / nombre).is_file())
            self.assertNotIn("información ajena", texto)

    def test_publicar_usa_huella_de_copia_y_nunca_avala_la_principal(self):
        q = self.turno("J20", "publicar")
        p = self.reg.recuperar(q["propuesta"])
        ruta = "servidor/agentes/intentos.py"
        p["cambios"][ruta] = "cambio = True\n"
        p["huellas"][ruta] = taller8.digest(p["cambios"][ruta].encode())
        q["propuesta"] = self.reg.objeto(p)
        v = validacion.version(self.root, self.tareas["J20"], propuesta=p)
        self.informe(q, copia=True, version=v)
        copia, texto = self.preparar(q)
        self.assertIn("Resultado vigente y satisfactorio en la copia candidata", texto)
        self.assertIn(p["huellas"][ruta], texto)
        self.assertIn(v, texto)
        self.assertNotIn("en la principal publicada", texto)
        self.assertEqual((copia / ruta).read_text(), p["cambios"][ruta])
        self.assertNotEqual((self.root / ruta).read_text(), p["cambios"][ruta])

    def test_cambio_de_entradas_quita_vigencia(self):
        q = self.turno("D09", "validar")
        self.informe(q)
        (self.root / "piloto").write_text("otro")
        _, texto = self.preparar(q)
        self.assertNotIn("Resultado vigente y satisfactorio", texto)
        self.assertIn("Resultado sin vigencia acreditada", texto)

    def test_no_reutilizar_el_resultado_de_otra_propuesta(self):
        q = self.turno("J20", "validar")
        self.informe(q)
        self.m["justificantes"]["pg-j20"]["propuesta"] = "a"*64
        _, texto = self.preparar(q)
        self.assertIn("Resultado sin vigencia acreditada", texto)

    def test_correccion_recibe_todos_los_fallos_y_solo_los_archivos_autorizados(self):
        q = self.turno("D05", "corregir")
        fallidas = ["pruebas.prueba.test_uno", "pruebas.otra.test_dos"]
        ref = self.informe(q, fallidas=fallidas)
        self.m["ultimo_fallo"] = {"D05": ref}
        copia, texto = self.preparar(q)
        self.assertIn(ref, texto)
        for caso in fallidas:
            self.assertIn(caso, texto)
        self.assertIn("proceso hijo", texto)
        self.assertIn("unittest sin preparar Django", texto)
        self.assertNotIn("información ajena", texto)
        self.assertCountEqual([str(p.relative_to(copia)) for p in copia.rglob("*") if p.is_file()],
                              self.tareas["D05"].archivos)

    def test_diagnosticar_usa_historial_y_no_ofrece_aprobacion(self):
        q = self.turno("D05", "diagnosticar")
        ref = self.informe(q, fallidas=["pruebas.prueba.test_historial"])
        self.m["historial"] = [dict(id="D05", prueba=ref, resultado="bloqueada")]
        copia, texto = self.preparar(q)
        self.assertIn("test_historial", texto)
        self.assertIn("DEVOLVER", texto)
        self.assertIn("BLOQUEAR", texto)
        self.assertNotIn("APROBAR", texto)
        self.assertTrue((copia / "pruebas/almacen_pendientes_case.py").is_file())

    def test_integration_solo_archivos_asignados(self):
        q = self.turno("J20", "integrar")
        copia, _ = self.preparar(q)
        self.assertCountEqual([str(p.relative_to(copia)) for p in copia.rglob("*") if p.is_file()],
                              self.tareas["J20"].archivos)

    def test_c3_verifica_base_y_proporciona_fuentes(self):
        copia, texto = self.preparar(self.turno("C3", "programar"))
        self.assertIn(flujo.huella(self.m["base"]), texto)
        self.assertIn("después de cerrar C3", texto)
        for n in encargos.CONTEXTO["C3"]:
            self.assertTrue((copia / n).is_file())
            if n in self.m["base"]:
                self.assertIn(self.m["base"][n], texto)
        (self.root / "servidor/agentes/intentos.py").write_text("cambio = 1")
        with self.assertRaisesRegex(jornada.Halt, "inventario de partida"):
            self.preparar(self.turno("C3", "programar"))
