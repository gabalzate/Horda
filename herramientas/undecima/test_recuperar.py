"""Recuperación de dos altas. Ninguna llamada a clientes ni acceso al piloto."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from herramientas import jornada
from herramientas.clientes_tercera import Retry
from herramientas.undecima import clientes, integrar, publicar, recuperar, revisar, taller


class RecuperarTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.object(jornada, "ROOT", self.root))
        self.js = "servidor/administracion/templates/portal/actividad.js"
        self.py = "pruebas/test_actividad_viva.py"
        self.refs = dict.fromkeys((self.js, self.py), taller.ABSENT)
        self.meta = dict(done={"J04": {"role": clientes.LEAD}}, queue={}, omitted={"F30A": "Corte"},
                         published=self.refs.copy(), decisions={}, attempts={}, seen={}, integrations={}, reviews={})
        self.ticket = recuperar.elegir(self.meta)

    def abrir(self):
        self.meta["queue"][clientes.INTEGRATOR] = self.ticket
        return recuperar.preparar(self.root, self.meta, self.ticket)

    def cerrar(self):
        return recuperar.completar(self.root, self.meta, self.ticket, "Prueba con eventos ficticios", {"tokens": 7})

    def entregar(self):
        work, _ = self.abrir()
        (work/self.js).write_text("const valor = 1;\n")
        (work/self.py).write_text("raise AssertionError('No ejecutar propuestas')\n")
        return self.cerrar()

    def test_seleccion_acotada_sin_cambiar_la_omision(self):
        before = deepcopy(self.meta)
        self.assertEqual(self.ticket["job"], "Y30A")
        self.assertEqual(self.ticket["refs"], self.refs)
        self.assertEqual(self.ticket["recupera"], "F30A")
        self.assertEqual(self.ticket["tries"], 0)
        for item in (dict(omitted={}), dict(omitted={"F30A": "", "Y30A": ""}),
                     dict(done={}), dict(published={}), dict(published=self.refs | {self.py: "b"*64}),
                     dict(sustituciones={"F30A": {}}), dict(rescates={"F30A": "X0090"}),
                     dict(queue={clientes.INTEGRATOR: self.ticket}),
                     dict(queue={clientes.LEAD: dict(job="X0090", rescate="F30A", refs={})}),
                     dict(queue={"qwen4-max": dict(job="J30", refs=self.refs)}),
                     dict(queue={"opus": dict(job="J08", refs={self.js: taller.ABSENT})}),
                     dict(done=self.meta["done"] | {"F21A": dict(role="qwen4-max", changed=self.refs)})):
            with self.subTest(campos=item):
                self.assertIsNone(recuperar.elegir(self.meta | item))
        self.assertEqual(self.meta, before)

    def test_entrega_aislada_reanudable_y_verificacion_historica(self):
        work, prompt = self.abrir()
        self.assertEqual(work, self.root/taller.BASE/clientes.INTEGRATOR/"Y30A"/"copia")
        self.assertIn("F30A", prompt)
        self.assertNotIn("Eres Astra 1", prompt)
        self.assertEqual({str(p.relative_to(work)) for p in work.rglob("*") if p.is_file()}, self.refs.keys())
        (work/self.js).write_text("const previo = 1;\n")
        self.assertEqual((self.abrir()[0]/self.js).read_text(), "const previo = 1;\n")
        entry = self.entregar()
        self.assertEqual(entry["role"], "astra-3")
        self.assertEqual(entry["changed"], self.refs)
        self.assertEqual(entry["usage"], {"tokens": 7})
        self.assertEqual(entry["recupera"], "F30A")
        self.assertEqual(set(entry["hashes"]), {"base.json", "cambios.diff", "informe.md"})
        self.assertEqual((work.parent/"cambios.diff").read_text().count("--- /dev/null"), 2)
        self.assertFalse(any((self.root/n).exists() for n in self.refs))
        self.assertEqual(recuperar.verificar(self.root, "Y30A", entry), [])
        (self.root/self.py).parent.mkdir(parents=True)
        (self.root/self.py).write_text("valor = 2")
        self.assertEqual(recuperar.verificar(self.root, "Y30A", entry), [self.py])
        with self.assertRaises(jornada.Halt):
            self.cerrar()
        self.assertEqual(self.meta["omitted"], {"F30A": "Corte"})
        self.assertFalse(self.meta["decisions"])

    def test_reserva_original_y_cambios_incompletos(self):
        for item in (dict(recupera="F30B"), dict(job="J05"), dict(goal="otra tarea"),
                     dict(refs={self.js:taller.ABSENT}), dict(refs=self.refs | {"pruebas/test_extra.py":taller.ABSENT})):
            with self.subTest(campos=item), self.assertRaises(jornada.Halt):
                recuperar.preparar(self.root, self.meta, self.ticket | item)
        work, _ = self.abrir()
        (work/self.js).write_text("const x = 0;")
        for texto in ("", " ", "valor = (", "nulo\0"):
            (work/self.py).write_text(texto)
            with self.assertRaises(Retry):
                self.cerrar()
        self.assertFalse((work.parent/"cambios.diff").exists())
        (work/"ajeno.py").write_text("otro")
        with self.assertRaises(jornada.Halt):
            self.cerrar()

    def test_cliente_restringido_al_taller_y_sus_dos_altas(self):
        work, prompt = self.abrir()
        tmp = self.root/"temporal"
        tmp.mkdir()

        def preparar(files, path=work):
            return clientes.prepare(clientes.INTEGRATOR, prompt, path, tmp, files)

        argv, _, _ = preparar(tuple(self.refs))
        self.assertEqual(argv[argv.index("--sandbox")+1], "workspace-write")
        for files in ((self.js,), (self.py,), (self.js, self.py, self.py), (self.js, "../otra.py")):
            with self.subTest(files=files), self.assertRaises(jornada.Halt):
                preparar(files)
        with self.assertRaises(jornada.Halt):
            preparar(tuple(self.refs), self.root)
        (work/"ajeno").write_text("otro")
        with self.assertRaises(jornada.Halt):
            preparar(tuple(self.refs))
        (work/"ajeno").unlink()
        target = work/self.py
        target.unlink()
        target.hardlink_to(work/self.js)
        with self.assertRaises(jornada.Halt):
            preparar(tuple(self.refs))
        target.unlink()
        target.symlink_to(work/self.js)
        with self.assertRaises(jornada.Halt):
            self.cerrar()

    def test_autor_y_parche_inmutables(self):
        entry = self.entregar()
        for cambio in (dict(role="opus"), dict(recupera="F30B"), dict(changed={}), dict(provisional={}),
                       dict(refs={self.js:taller.ABSENT}), dict(refs=self.refs | {self.py:"a"*64})):
            with self.subTest(campos=cambio), self.assertRaises(jornada.Halt):
                taller.verify(self.root, "Y30A", entry | cambio)
        with self.assertRaises(jornada.Halt):
            recuperar.verificar(self.root, "J05", entry)
        path = self.root/taller.BASE/clientes.INTEGRATOR/"Y30A"/"cambios.diff"
        path.write_text("parche distinto")
        with self.assertRaises(jornada.Halt):
            recuperar.verificar(self.root, "Y30A", entry)

    def test_segunda_lectura_sin_autoaprobacion_ni_publicacion(self):
        entry = self.entregar()
        self.meta["queue"].clear()
        self.meta["done"]["Y30A"] = dict(entry, goal=self.ticket["goal"], time=1)
        self.assertFalse(publicar.apto(entry))
        self.assertIsNone(integrar.choose(self.meta)[0])
        self.assertIsNone(recuperar.elegir(self.meta))
        t, _ = revisar.choose(self.meta)
        self.assertEqual(t["review_ids"], ["Y30A"])
        self.assertIn("Y30A", revisar.instructions(self.root, self.meta, t))
        casos = {"Y30A": dict(archivo=self.py, motivo="Verificar desconexión del panel.",
                              comprobacion="Repetir los eventos en orden inverso.")}
        self.meta["reviews"][t["job"]] = revisar.complete(self.root, self.meta, t, json.dumps(casos), {})
        self.assertEqual(revisar.current(self.meta), {"Y30A": t["job"]})
        self.assertFalse(self.meta["decisions"])
        from herramientas import turnos8
        from herramientas.undecima import turnos
        meta = self.meta
        ids = ["Y30A"]
        self.assertNotIn("Y30A", turnos.held(meta))
        self.assertIn("Y30A", turnos.held(meta | dict(reviews={})))
        self.assertFalse(turnos._cumplida(meta, "F30A"))
        answer = "ACEPTO Y30A comprobación de ambas altas"
        turnos8.decisions(meta, ids, answer, "X0020")
        turnos.sustituciones(meta, "X0020", answer, ids, altas=[self.py])
        self.assertFalse(meta["decisions"])
        self.assertFalse(turnos._cumplida(meta, "F30A"))
        turnos8.decisions(meta, ids, answer, "X0021")
        meta["published"] = dict.fromkeys(self.refs, "c"*64)
        turnos.sustituciones(meta, "X0021", answer, ids, altas=list(self.refs))
        meta["done"]["X0021"] = dict(role=clientes.LEAD, batch_ids=ids, published_changes=list(self.refs))
        turnos.verificar_recuperacion(meta)
        self.assertTrue(turnos._cumplida(meta, "F30A"))
        self.assertEqual(meta["omitted"], {"F30A": "Corte"})
        self.assertEqual(meta["sustituciones"]["F30A"]["revision"], t["job"])
        meta["done"]["X0021"]["published_changes"] = [self.py]
        with self.assertRaises(jornada.Halt):
            turnos.verificar_recuperacion(meta)

    def test_revision_integra_y_limite_del_parche(self):
        work, _ = self.abrir()
        (work/self.py).write_text("valor = 1\n")
        (work/self.js).write_text("a" * recuperar.MAX_DIFF)
        with self.assertRaises(Retry):
            self.cerrar()
        (work/self.js).write_text("x" * 6000 + "centro_visible" + "x" * 6000)
        entry = self.cerrar()
        self.meta["queue"].clear()
        self.meta["done"]["Y30A"] = dict(entry, goal=self.ticket["goal"], time=1)
        t, _ = revisar.choose(self.meta)
        self.assertIn("centro_visible", revisar.instructions(self.root, self.meta, t))
