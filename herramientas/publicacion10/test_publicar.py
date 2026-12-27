"""Pruebas locales del protocolo de publicación. El cliente ficticio solo produce datos."""

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from herramientas import jornada, ronda
from herramientas.decima import clientes, integrar, revisar, taller, test_integrar
from herramientas.publicacion10 import dictamen, ensayo, publicar


class PublicarTests(unittest.TestCase):
    def setUp(self):
        self.h = test_integrar.IntegrationTests()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.root, self.meta = self.h.root, self.h.meta
        self.registro = self.h.store / "registro.json"
        self.marca = self.root / publicar.MARCA
        self.meta["omitted"] = {}
        self.meta["decisions"] = {k: {} for k in self.h.paths if k not in ("O00", "O01")}
        ejecutor = "herramientas/publicacion10/ensayo.py"
        self.runner = self.root / ejecutor
        self.runner.parent.mkdir(parents=True)
        self.runner.write_bytes(b"raise AssertionError('Ejecutor ficticio')\n")
        self.meta["published"][ejecutor] = taller.digest(self.runner.read_bytes())

        t, _ = revisar.choose(self.meta)
        revision = {k: dict(archivo=self.h.paths[k], motivo="Controlar el dato antes del cambio.",
                            comprobacion="Contrastar el valor guardado.") for k in t["review_ids"]}
        self.meta["reviews"][t["job"]] = revisar.complete(self.root, self.meta, t, json.dumps(revision), {})
        t, _ = integrar.choose(self.meta)
        work, _ = integrar.prepare(self.root, self.meta, t)
        self.names = sorted(t["refs"])
        for n in self.names:
            (work / n).write_text("valor = 123\n")
        self.u = t["job"]
        self.meta["integrations"][self.u] = integrar.complete(self.root, self.meta, t, "Cambios revisados", {})
        self.assertIsNone(publicar.siguiente(self.meta))
        c = publicar.siguiente(self.meta, lectura=True)
        cases = {k: dict(dictamen="PUBLICAR", motivo="Cubre el cambio de valor solicitado.",
                         prueba="Verificar la lectura del valor.") for k in c["review_ids"]}
        respuesta = json.dumps(dict(huella=c["huella"], originales=cases))
        self.meta["dictamenes"] = {c["job"]: dictamen.complete(self.root, self.meta, c, respuesta, {})}
        self.ticket = publicar.siguiente(self.meta)
        self.job = self.ticket["job"]
        self.meta["queue"][publicar.ROL] = self.ticket
        self.ticket["busy"] = True
        ronda.save(self.registro, self.meta)
        self.initial = deepcopy(self.meta)
        self.initial_files = [(self.root / n).read_bytes() for n in self.names]

    def probar(self, *, respuesta=None, editar=False, resultado=True, **extra):
        def ficticio(work, prompt):
            self.assertNotEqual(work, self.root)
            self.assertIn("probar_lote.py", prompt)
            self.assertEqual(self.runner.read_bytes(), (work / "probar_lote.py").read_bytes())
            for n in self.names:
                self.assertEqual((work / n).read_text(), "valor = 123\n")
                self.assertEqual((self.root / n).read_text(), "valor = 0\n")
            version = {p.relative_to(work).as_posix(): taller.digest(p.read_bytes())
                       for p in (work / "pruebas").glob("*.py")}
            datos = dict(modulos=ensayo.modulos(self.names), antes=version, despues=version, ejecutadas=2,
                         errores=0, fallos=0, omisiones=0)
            datos.update(extra)
            if resultado:
                (work / "resultado.json").write_text(json.dumps(datos))
            if editar:
                (work / self.names[0]).write_text("cambio = 2\n")
            return respuesta or "PUBLICAR " + self.u, {"total_tokens": 42}
        return publicar.probar(self.root, self.meta, self.ticket, ficticio)

    def guardar(self, record):
        publicar.guardar(self.root, self.meta, self.ticket, record)

    def test_publicacion_y_verificacion_historica(self):
        record = self.probar()
        self.assertEqual(self.meta, self.initial)
        self.assertEqual(record["estado"], "PUBLICADO")
        self.guardar(record)
        saved = ronda.read(self.registro)
        self.assertFalse(self.marca.exists())
        self.assertNotIn(publicar.ROL, saved["queue"])
        self.assertEqual(saved["publicaciones"][self.job], record)
        self.assertIsNone(publicar.siguiente(saved))
        for key in self.ticket["merge_ids"]:
            self.assertEqual(saved["seen"][key], 1)
            self.assertEqual(saved["decisions"][key]["state"], "ACEPTO")
            self.assertEqual(saved["decisions"][key]["job"], self.job)
        changes = publicar.verificar(self.root, saved, self.job, record)
        self.assertEqual(set(changes), set(self.names))
        for n in self.names:
            self.assertEqual((self.root / n).read_bytes(), changes[n])
            self.assertEqual(changes[n], taller.blob(self.root, saved["published"][n]))
        with self.assertRaises(jornada.Halt):
            publicar.guardar(self.root, saved, self.ticket, record)

    def test_reservas_y_exclusion_de_principal(self):
        libre = deepcopy(self.meta)
        queue = libre["queue"]
        queue.clear()
        queue[clientes.LEAD] = dict(batch_ids=[], busy=False)
        self.assertIsNone(publicar.siguiente(libre))
        queue.clear()
        queue[revisar.ROLE] = dict(review_ids=["O00"], busy=True)
        self.assertIsNone(publicar.siguiente(libre))
        queue.clear()
        libre["omitted"][self.job] = "Ensayo anterior"
        self.assertIsNone(publicar.siguiente(libre))
        record = self.probar()
        self.meta["queue"][clientes.LEAD] = dict(batch_ids=[], busy=False)
        with self.assertRaises(jornada.Halt):
            self.probar()
        with self.assertRaises(jornada.Halt):
            self.guardar(record)
        self.assertEqual(ronda.read(self.registro), self.initial)

    def test_pruebas_fallidas_o_incompletas_devuelven_el_lote(self):
        for opciones in (dict(fallos=1), dict(errores=1), dict(omisiones=1), dict(ejecutadas=0),
                         dict(respuesta="No publicar"), dict(resultado=False), dict(editar=True),
                         dict(antes={}), dict(modulos=["pruebas.test_inventado"])):
            with self.subTest(**opciones):
                record = self.probar(**opciones)
                self.assertEqual(record["estado"], "ESCALAR")
                self.assertEqual(record["published_changes"], [])
        self.guardar(record)
        saved = ronda.read(self.registro)
        self.assertIsNone(publicar.siguiente(saved))
        self.assertEqual(saved["decisions"], self.initial["decisions"])
        self.assertEqual(saved["published"], self.initial["published"])
        self.assertEqual(publicar.verificar(self.root, saved, self.job, record), {})

    def test_evidencia_alterada_o_fuera_de_version(self):
        record = self.probar()
        path = self.h.store / publicar.ROL / self.job / "resultado.json"
        original = path.read_bytes()
        path.write_text("{}")
        with self.assertRaises(jornada.Halt):
            self.guardar(record)
        forged = deepcopy(record)
        forged["hashes"][path.name] = taller.digest(path.read_bytes())
        with self.assertRaises(jornada.Halt):
            self.guardar(forged)
        path.write_bytes(original)
        self.runner.write_text("ejecutor = 2\n")
        with self.assertRaises(jornada.Halt):
            self.probar()
        self.runner.write_bytes(b"raise AssertionError('Ejecutor ficticio')\n")
        (self.root / self.names[-1]).write_text("ajeno = 9\n")
        with self.assertRaises(jornada.Halt):
            self.guardar(record)
        self.assertEqual((self.root / self.names[-1]).read_text(), "ajeno = 9\n")
        self.assertFalse(self.marca.exists())
        self.assertEqual(ronda.read(self.registro), self.initial)

    def test_revertir_fallo_en_segunda_escritura(self):
        record = self.probar()
        save = jornada.save

        def simulada(path, text):
            if path == self.root / self.names[-1]:
                self.assertTrue(self.marca.is_file())
                self.assertEqual((self.root / self.names[0]).read_text(), "valor = 123\n")
                raise OSError("Fallo de escritura simulado")
            save(path, text)

        with patch.object(jornada, "save", simulada), self.assertRaises(OSError):
            self.guardar(record)
        self.assertEqual([(self.root / n).read_bytes() for n in self.names], self.initial_files)
        self.assertEqual(ronda.read(self.registro), self.initial)
        self.assertFalse(self.marca.exists())

    def test_recuperar_confirmacion_tras_interrupcion(self):
        record = self.probar()
        with patch.object(publicar, "recuperar", side_effect=OSError("Interrupción")), self.assertRaises(OSError):
            self.guardar(record)
        saved = ronda.read(self.registro)
        self.assertTrue(self.marca.exists())
        publicar.recuperar(self.root, saved)
        publicar.recuperar(self.root, saved)
        self.assertFalse(self.marca.exists())
        for n in self.names:
            self.assertEqual((self.root / n).read_text(), "valor = 123\n")

    def test_recuperacion_con_cambios_ajenos_no_sobrescribe(self):
        ronda.save(self.marca, dict(lote=self.u))
        path = self.root / self.names[0]
        path.write_text("ajeno = 9\n")
        with self.assertRaises(jornada.Halt):
            publicar.recuperar(self.root, self.initial)
        self.assertTrue(self.marca.exists())
        self.assertEqual(path.read_text(), "ajeno = 9\n")
