"""Encargos de programación de Max en la sesión con revisiones previas."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from herramientas import bloques8, jornada, max8, taller8, turnos8
from herramientas.clientes_tercera import Retry


class MaxTests(unittest.TestCase):
    file = "pruebas/demo.py"
    source = "x = 1\ny = 2\n"

    def setUp(self):
        self.sources = {self.file: self.source}
        self.change = dict(archivo=self.file, antes="x = 1", despues="x = 3")

    def response(self, *edits):
        return json.dumps(dict(resumen="Caso de prueba",ediciones=list(edits)))

    def test_real_scope(self):
        views=set()
        for code,goal,refs in bloques8.JOBS[max8.ROLE]:
            views.update(goal.split(" · ")[1].split()[1:])
            max8.check(code,refs)
            self.assertLessEqual(len(refs),3)
            self.assertTrue(any(f.startswith("pruebas/") for f in refs))
        self.assertEqual(views,bloques8.APPROVED)
        with self.assertRaises(jornada.Halt):
            max8.check("M01",["pruebas/test_octava.py"])

    def test_order_and_exact_context(self):
        two=dict(archivo=self.file, antes="y = 2", despues="y = 7")
        answer=self.response(two,self.change)
        self.assertEqual(max8.edits(answer,self.sources)[1],{self.file:"x = 3\ny = 7\n"})
        fenced="```json\n"+answer+"\n```"
        self.assertEqual(max8.edits(fenced,self.sources), max8.edits(answer,self.sources))

    def test_invalid_suggestions(self):
        for field,value in (("archivo","../demo.py"),("archivo","pruebas/ajena.py"),
                            ("antes",""),("antes"," = "),("antes","nada"),
                            ("despues","x = ("),("despues","x = 1"),("despues","a\0b"),
                            ("despues","x = 2 # uno\u2028dos")):
            with self.subTest(field=field,value=value),self.assertRaises(Retry):
                max8.edits(self.response(self.change|{field:value}),self.sources)
        for answer in ("texto", "{}", self.response(), self.response(self.change,self.change)):
            with self.assertRaises(Retry):
                max8.edits(answer,self.sources)
        self.assertEqual(self.sources[self.file],self.source)

    def test_work_isolated_and_authenticated(self):
        with TemporaryDirectory() as d, patch.dict(bloques8.JOBS, {max8.ROLE:[("M01","Prueba",(self.file,))]}):
            root=Path(d)
            key=taller8.digest(self.source.encode())
            obj=taller8.directory(root/taller8.BASE/"objetos")/key
            obj.write_text(self.source)
            original=root/self.file
            original.parent.mkdir()
            original.write_text(self.source)
            refs={self.file:key}
            work=taller8.workshop(root,max8.ROLE,"M01",{},refs)
            (work/self.file).write_text("parcial")
            record=taller8.complete(root,max8.ROLE,"M01",self.response(self.change),{},refs)
            self.assertEqual(record["changed"],refs)
            self.assertEqual(set(record["hashes"]),{"informe.md"})
            self.assertEqual(original.read_text(),self.source)
            self.assertEqual((work/self.file).read_text(),"x = 3\ny = 2\n")
            self.assertEqual(taller8.verify(root,"M01",record),[])
            with self.assertRaises(jornada.Halt):
                taller8.verify(root,"M01",record | {"changed":{}})
            original.write_text("cambió")
            self.assertEqual(taller8.verify(root,"M01",record),[self.file])
            base=work.parent/"base.json"
            base.write_text("{}")
            record["patch_hashes"]["base.json"]=taller8.digest(base.read_bytes())
            with self.assertRaises(jornada.Halt):
                taller8.verify(root,"M01",record)

    def test_legacy_reviews_and_reservations(self):
        reviews={f"qwen4-max-{k:016x}":{"role":max8.ROLE} for k in range(6)}
        version={n:"x" for _,_,files in bloques8.JOBS[max8.ROLE] for n in files}
        m=dict(start=0,end=54000,done=reviews,queue={},published=version,seen={},decisions={},omitted={})
        role=max8.ROLE
        self.assertEqual(turnos8.choose(m,role,1000,{role})[0]["job"],"M01")
        self.assertFalse(list(turnos8.reviews(m,role)))
        m["queue"]["opus"]=dict(job="O01",busy=True,refs=bloques8.JOBS[role][0][2])
        self.assertNotEqual(turnos8.choose(m,role,1000,{role,"opus"})[0]["job"],"M01")
        for i in range(1,6):
            m["done"][f"M{i:02}"]={"role":role}
        self.assertIsNotNone(turnos8.choose(m,role,1000,{role})[0])
        m["done"]["M06"]={"role":role}
        self.assertIsNone(turnos8.choose(m,role,1000,{role})[0])
        m["seen"]["M01"]=1
        self.assertIsNotNone(turnos8.choose(m,role,1000,{role})[0])
        self.assertIsNone(turnos8.choose(m,role,51000,{role})[0])

    def test_legacy_report(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            job="qwen4-max-5555555555555555"
            dest=taller8.folder(root,max8.ROLE,job)
            (dest/"informe.md").write_text("Original")
            record=dict(role=max8.ROLE,refs={},changed={},hashes={"informe.md":taller8.digest(b"Original")})
            self.assertEqual(taller8.verify(root,job,record),[])
            with self.assertRaises(jornada.Halt):
                taller8.verify(root,job,record | {"patch_hashes":{}})
            (dest/"informe.md").write_text("Cambiado")
            with self.assertRaises(jornada.Halt):
                taller8.verify(root,job,record)
