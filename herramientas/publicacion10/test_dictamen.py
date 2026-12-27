"""Dictámenes sobre cambios locales ficticios, sin proveedores ni ejecución de parches."""

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from herramientas import jornada
from herramientas.clientes_tercera import Retry
from herramientas.decima import clientes, integrar, revisar, taller, test_integrar
from herramientas.publicacion10 import dictamen


class DictamenTests(unittest.TestCase):
    def setUp(self):
        self.h = test_integrar.IntegrationTests()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.root, self.meta = self.h.root, self.h.meta
        self.meta["decisions"] = {k: {} for k in self.h.paths if k not in ("O00", "O01")}
        review, _ = revisar.choose(self.meta)
        feedback = {k: dict(archivo=self.h.paths[k], motivo=f"Examinar el cambio de {k}.",
                            comprobacion="Asegurar que se recupera el dato.") for k in review["review_ids"]}
        self.meta["reviews"][review["job"]] = revisar.complete(
            self.root, self.meta, review, json.dumps(feedback), {})
        t, _ = integrar.choose(self.meta)
        self.u = t["job"]
        self.work, _ = integrar.prepare(self.root, self.meta, t)
        for name in t["refs"]:
            (self.work / name).write_text("valor = 123\n")
        self.merge = t
        self.consolidar()

    def consolidar(self):
        self.meta["integrations"].clear()
        entry = integrar.complete(self.root, self.meta, self.merge, "Adaptación de ambos originales", {})
        self.meta["integrations"][self.u] = entry
        self.ticket = dictamen.ticket(self.meta, self.u)
        self.job = self.ticket["job"]
        self.path = self.h.store / clientes.REVIEWER / self.job / "informe.md"
        self.reply = dict(huella=self.ticket["huella"], originales={
            key: dict(dictamen="PUBLICAR", motivo="El nuevo valor cubre el caso objetivo.",
                      prueba="Comprobar la lectura del dato al iniciar.") for key in self.ticket["review_ids"]})

    def finish(self, reply=None):
        return dictamen.complete(self.root, self.meta, self.ticket,
                                  reply if reply is not None else json.dumps(self.reply), {"total_tokens": 42})

    def check(self, record):
        return dictamen.verify(self.root, self.meta, self.job, record)

    def test_prompt_y_dictamen_sin_mutar_sesion(self):
        before = deepcopy(self.meta)
        self.assertEqual(self.job, "C0001")
        prompt = dictamen.instructions(self.root, self.meta, self.ticket)
        data = json.loads(prompt.splitlines()[-1])
        self.assertEqual(data["parche"], (self.work.parent / "cambios.diff").read_text())
        for key in self.ticket["review_ids"]:
            case = data["originales"][key]
            self.assertEqual(case["parche"], (self.h.store / "opus" / key / "cambios.diff").read_text())
            self.assertIn(f"Examinar el cambio de {key}", case["contraste"])
            self.assertIn("Comprobar", case["contraste"])
        record = self.finish()
        self.assertEqual(record["dictamen"], "PUBLICAR")
        self.assertEqual(record["usage"], {"total_tokens": 42})
        self.assertIn(self.ticket["huella"], self.path.read_text())
        self.assertEqual(self.check(record), [])
        self.assertEqual(self.meta, before)
        self.meta["dictamenes"] = {self.job: record}
        with self.assertRaises(jornada.Halt):
            self.finish()

    def test_escalar_si_alguien_objeta_o_falta_un_archivo(self):
        self.reply["originales"]["O01"]["dictamen"] = "ESCALAR"
        record = self.finish()
        self.assertEqual(record["dictamen"], "ESCALAR")
        self.assertEqual(self.check(record), [])
        (self.work / self.h.paths["O01"]).write_text("valor = 0\n")
        self.consolidar()
        self.assertTrue(all(c["dictamen"] == "PUBLICAR" for c in self.reply["originales"].values()))
        self.assertEqual(self.finish()["dictamen"], "ESCALAR")

    def test_rechazar_respuesta_ambigua_o_ajena(self):
        cases = self.reply["originales"]
        bad = [dict(self.reply, huella="0" * 64), dict(self.reply, extra=1),
               dict(self.reply, originales={"O01": cases["O01"]}), None, []]
        for alteration in (dict(motivo="corto"), dict(prueba="Problema\nen la entrada"),
                           dict(dictamen="PUBLICAR ESCALAR"), dict(otro="Campo extra")):
            bad.append(dict(self.reply, originales=dict(cases, O00=dict(cases["O00"], **alteration))))
        duplicate = json.dumps(self.reply).replace('"O00":', '"O00": {}, "O00":')
        for answer in [duplicate] + [json.dumps(obj) for obj in bad]:
            with self.subTest(answer=answer), self.assertRaises(Retry):
                self.finish(answer)
        self.assertFalse(self.path.exists())

    def test_rechazar_alteraciones_y_conservar_historico(self):
        record = self.finish()
        edited = deepcopy(record["originales"])
        edited["O00"]["motivo"] = "Este motivo ha sido sustituido."
        for alteration in (dict(dictamen="ESCALAR"), dict(huella="0" * 64), dict(originales=edited),
                           dict(role="astra-3"), dict(lote="U0099"), dict(review_ids=["O01"])):
            with self.subTest(alteration=alteration), self.assertRaises(jornada.Halt):
                self.check(dict(record, **alteration))
        name = self.h.paths["O00"]
        (self.root / name).write_text("valor = 777\n")
        self.meta["published"] = taller.snapshot(self.root)
        self.meta["decisions"]["O00"] = dict(state="ACEPTO")
        self.assertEqual(self.check(record), [name])
        with self.assertRaises(jornada.Halt):
            dictamen.instructions(self.root, self.meta, self.ticket)
        self.path.write_text(self.path.read_text().replace("PUBLICAR", "ESCALAR"))
        with self.assertRaises(jornada.Halt):
            self.check(record)

    def test_verificar_fuentes_y_limite_sin_recorte(self):
        with patch.object(dictamen, "MAX_INPUT", 100), self.assertRaises(taller.TooLarge):
            dictamen.instructions(self.root, self.meta, self.ticket)
        record = self.finish()
        for path in (self.work.parent / "cambios.diff", self.h.store / revisar.ROLE / "V0001" / "informe.md",
                     self.h.store / "opus" / "O00" / "informe.md"):
            original = path.read_bytes()
            path.write_text("Sustitución")
            with self.subTest(path=path), self.assertRaises(jornada.Halt):
                dictamen.instructions(self.root, self.meta, self.ticket)
            with self.subTest(path=path), self.assertRaises(jornada.Halt):
                self.check(record)
            path.write_bytes(original)
