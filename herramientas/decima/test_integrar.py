"""Consolidación de Astra 3 con talleres desechables, sin red ni modelos."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from herramientas import jornada
from herramientas.clientes_tercera import Retry
from herramientas.decima import bloques, clientes, integrar, revisar, taller


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.paths = {f"O{i:02d}": f"pruebas/test_{i}.py" for i in range(6)}
        self.paths["O06"] = self.paths["O00"]
        self.enterContext(patch.object(bloques, "JOBS", {
            "opus": [(k, "Ensayo", (path,)) for k, path in self.paths.items()]}))
        self.enterContext(patch.object(taller, "names", return_value=set(self.paths.values())))
        for name in self.paths.values():
            path = self.root / name
            path.parent.mkdir(exist_ok=True)
            path.write_text("valor = 0\n")
        version = taller.snapshot(self.root)
        self.meta = dict(done={}, queue={}, decisions={}, seen={}, reviews={}, integrations={}, published=version)
        self.store = self.root / taller.BASE
        for i, (key, name) in enumerate(self.paths.items()):
            refs = {name: version[name]}
            work = taller.workshop(self.root, "opus", key, version, refs)
            if key != "O05":
                (work / name).write_text(f"valor = {i+1}\n")
            entry = taller.complete(self.root, "opus", key, "Cambio local", {}, refs)
            self.meta["done"][key] = dict(entry, goal="Contrastar", time=i)

    def finish(self, ticket):
        work, _ = integrar.prepare(self.root, self.meta, ticket)
        (work / next(iter(ticket["refs"]))).write_text("valor = 80\n")
        entry = integrar.complete(self.root, self.meta, ticket, "Cambios reunidos", {})
        self.meta["integrations"][ticket["job"]] = entry
        return entry

    def test_reserved_files_and_readers(self):
        self.meta["queue"] = {clientes.LEAD: dict(batch_ids=["O00"], refs={self.paths["O03"]: "otro"}),
                              revisar.ROLE: dict(review_ids=["O01"])}
        self.meta["attempts"] = {"U0017": 1}
        self.meta["done"]["I01"] = {"role": clientes.LEAD}
        self.meta["done"]["Q01"] = {"role": "qwen4", "changed": {}}
        before = deepcopy(self.meta)
        ticket, _ = integrar.choose(self.meta)
        self.assertEqual(before, self.meta)
        self.assertEqual(ticket["job"], "U0018")
        self.assertEqual(ticket["merge_ids"], ["O02","O04"])
        self.assertTrue(integrar.valid(self.meta, ticket))
        self.meta["queue"][clientes.LEAD]["batch_ids"].append("O04")
        self.assertFalse(integrar.valid(self.meta, ticket))

    def test_verified_review_preferred_and_full_patch(self):
        self.meta["queue"][clientes.LEAD] = dict(batch_ids=["O00","O01","O06"])
        review, _ = revisar.choose(self.meta)
        checked = {k: dict(archivo=self.paths[k], motivo=f"El registro {k} identifica el cambio.",
                           comprobacion="Verificar el valor después del cambio.") for k in review["review_ids"]}
        self.meta["reviews"][review["job"]] = revisar.complete(
            self.root, self.meta, review, json.dumps(checked), {})
        self.meta["queue"].clear()
        ticket, _ = integrar.choose(self.meta)
        self.assertEqual(ticket["merge_ids"], ["O02","O03","O04"])
        work, message = integrar.prepare(self.root, self.meta, ticket)
        self.assertIn("El registro O02 identifica el cambio.", message)
        self.assertIn(review["job"], message)
        self.assertNotEqual(work, self.root)
        case = json.loads(message.splitlines()[-1])
        for key in ticket["merge_ids"]:
            original = self.store / "opus" / key
            for filename in ("cambios.diff","informe.md"):
                self.assertEqual(case["propuestas"][key][filename], (original / filename).read_text())
        path = self.store / revisar.ROLE / review["job"] / "informe.md"
        path.write_text("cambiado")
        with self.assertRaises(jornada.Halt):
            integrar.prepare(self.root, self.meta, ticket)

    def test_resume_then_publish_isolated_full_batch(self):
        ticket, _ = integrar.choose(self.meta)
        self.assertEqual(ticket["merge_ids"], ["O00","O06","O01"])
        work, _ = integrar.prepare(self.root, self.meta, ticket)
        name = self.paths["O00"]
        (work / name).write_text("avance = 2\n")
        again, _ = integrar.prepare(self.root, self.meta, ticket)
        self.assertEqual((again / name).read_text(), "avance = 2\n")
        entry = self.finish(ticket)
        self.assertEqual((self.root / name).read_text(),"valor = 0\n")
        self.assertEqual(integrar.verify(self.root,self.meta,ticket["job"],entry), [])
        self.assertEqual(integrar.current(self.meta),dict.fromkeys(ticket["merge_ids"], ticket["job"]))
        self.assertFalse(self.meta["decisions"])
        self.assertEqual(integrar.choose(self.meta)[0]["merge_ids"], ["O02","O03","O04"])
        self.meta["decisions"]["O00"] = {"state":"ACEPTO"}
        self.assertEqual(integrar.current(self.meta),{})
        self.meta["decisions"].clear()
        (self.root / name).write_text("valor = 9\n")
        self.meta["published"] = taller.snapshot(self.root)
        self.assertFalse(integrar.current(self.meta))
        self.assertEqual(integrar.verify(self.root,self.meta,ticket["job"],entry), [name])
        updated, _ = integrar.choose(self.meta)
        work, _ = integrar.prepare(self.root, self.meta, updated)
        self.assertEqual((work / name).read_text(),"valor = 9\n")
        with self.assertRaises(jornada.Halt):
            integrar.complete(self.root, self.meta, ticket, "Otra vez", {})

    def test_noop_does_not_repeat_or_claim_decisions(self):
        self.meta["decisions"] = {k:{} for k in self.paths if k != "O04"}
        ticket, _ = integrar.choose(self.meta)
        self.assertEqual(ticket["merge_ids"], ["O04"])
        work, _ = integrar.prepare(self.root, self.meta, ticket)
        entry = integrar.complete(self.root, self.meta, ticket, "Se devuelve al líder", {})
        self.meta["integrations"][ticket["job"]] = entry
        self.assertFalse(entry["changed"])
        self.assertEqual((work.parent / "cambios.diff").read_text(),"")
        self.assertFalse(integrar.current(self.meta))
        self.assertIsNone(integrar.choose(self.meta)[0])
        self.assertNotIn("O04", self.meta["decisions"])
        self.assertEqual(integrar.verify(self.root, self.meta, ticket["job"], entry), [])

    def test_invalid_recovery_and_paths(self):
        ticket, _ = integrar.choose(self.meta)
        bad = deepcopy(ticket)
        bad["refs"]["kit/otra.py"] = "c"*64
        self.assertFalse(integrar.valid(self.meta,bad))
        with self.assertRaises(jornada.Halt):
            integrar.prepare(self.root, self.meta,bad)
        self.meta["published"][self.paths["O00"]] = "e"*64
        self.assertFalse(integrar.valid(self.meta, ticket))
        with self.assertRaises(jornada.Halt):
            integrar.prepare(self.root, self.meta, ticket)

    def test_reject_syntax_extra_files_and_links(self):
        ticket, _ = integrar.choose(self.meta)
        work, _ = integrar.prepare(self.root, self.meta,ticket)
        name = self.paths["O00"]
        (work / name).write_text("falta (")
        with self.assertRaises(Retry):
            integrar.complete(self.root,self.meta,ticket,"Resumen",{})
        (work / name).write_text("valor = 4\n")
        extra = work / "ajeno.py"
        extra.write_text("x = 8\n")
        with self.assertRaises(jornada.Halt):
            integrar.complete(self.root,self.meta,ticket,"Resumen",{})
        extra.unlink()
        (work / name).unlink()
        (work / name).symlink_to(self.root/name)
        with self.assertRaises(jornada.Halt):
            integrar.prepare(self.root,self.meta,ticket)

    def test_inventory_tampering_and_originals(self):
        ticket, _ = integrar.choose(self.meta)
        record = self.finish(ticket)
        job = ticket["job"]
        dest = self.store / clientes.INTEGRATOR / job
        for path in (dest/"base.json", dest/"informe.md", dest/"cambios.diff", dest/"copia"/self.paths["O00"],
                     self.store/"opus"/"O00"/"cambios.diff", self.store/"opus"/"O01"/"informe.md"):
            data = path.read_bytes()
            path.write_text("contenido distinto\n")
            with self.subTest(path=path), self.assertRaises(jornada.Halt):
                integrar.verify(self.root,self.meta,job,record)
            path.write_bytes(data)
        for forged in (record | {"changed":{}}, record | {"merge_ids":list(reversed(record["merge_ids"]))},
                       record | {"refs": {}}, record | {"role":"opus"}):
            with self.assertRaises(jornada.Halt):
                integrar.verify(self.root,self.meta,job,forged)

    def test_recuperar_tras_caida_y_conservar_lote_del_lider(self):
        from herramientas.decima import turnos
        meta = self.meta
        meta.update(attempts={}, omitted={}, end=turnos.DURATION)
        meta["decisions"] = {k:{} for k in meta["done"] if k not in ("O00","O06")}
        with patch.dict(bloques.JOBS, {clientes.LEAD: []}):
            aux = dict(job="U0001",merge_ids=["O00"],refs={self.paths["O00"]:"dato"},busy=True)
            meta["queue"][clientes.INTEGRATOR] = aux
            self.assertEqual(turnos.batch(self.root,meta)[0],[])
            self.assertIsNone(turnos.choose(meta,clientes.LEAD,1,set())[0])
            aux["busy"] = False
            leader, _ = turnos.choose(meta,clientes.LEAD,1,set())
            ids, _ = turnos.batch(self.root,meta)
            self.assertEqual(set(ids),{"O00","O06"})
            leader["batch_ids"] = ids
            meta["queue"][clientes.LEAD] = leader
            meta["decisions"].pop("O02")
            self.assertEqual(turnos.batch(self.root,meta)[0],ids)
            self.assertEqual(integrar.choose(meta)[0]["merge_ids"],["O02"])

    def test_prioridad_y_entrega_al_lider(self):
        from herramientas.decima import turnos
        ticket, _ = integrar.choose(self.meta)
        self.finish(ticket)
        ids, text = turnos.batch(self.root,self.meta)
        self.assertEqual(ids[:len(ticket["merge_ids"])],ticket["merge_ids"])
        self.assertIn("astra-3/U0001/cambios.diff",text)
        self.assertNotIn("U0001",ids)
        self.assertFalse(self.meta["decisions"])
        self.meta["published"][self.paths["O00"]] = "b"*64
        self.assertNotIn("astra-3/U0001/cambios.diff",turnos.batch(self.root,self.meta)[1])
