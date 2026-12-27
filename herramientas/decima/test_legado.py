"""Pruebas locales del relevo entre jornadas con proyectos y entregas ficticios."""
import fcntl
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from herramientas import jornada, ronda, turnos8
from herramientas.novena import taller as anterior, turnos as novena
from herramientas.decima import legado, taller


class LegadoTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.base = self.root / anterior.BASE
        self.dest = self.root / taller.BASE
        self.meta = dict(done={}, attempts={}, seen={}, reviews={}, decisions={})

    def iniciar(self):
        path = "pruebas/demo.py"
        source = self.root / path
        source.parent.mkdir()
        source.write_text("n = 1\n")
        key = anterior.digest(source.read_bytes())
        objects = anterior.directory(self.base / "objetos")
        (objects / key).write_bytes(source.read_bytes())
        refs = {path: key}
        items = [("O01","Objetivo",(path,)),("O02","Ya decidido",(path,))]
        self.enterContext(patch.object(anterior.bloques,"JOBS",{"opus":items}))
        self.enterContext(patch.object(novena,"signature",return_value="firma"))
        self.reader = "deepseek-" + anterior.digest(json.dumps(refs,sort_keys=True).encode())[:16]
        done = {}
        for job, role in (("O01","opus"),("O02","opus"),(self.reader,"deepseek"),("Z03","astra-1")):
            selection = {} if role == "astra-1" else refs
            work = anterior.workshop(self.root,role,job,refs,selection)
            if role == "opus":
                (work/path).write_text("n = 2\n")
            entry = anterior.complete(self.root,role,job,"Texto ficticio",{"total_tokens": 12},selection)
            entry.update(goal="Objetivo",time=2)
            done[job] = entry
        self.original = dict(start=1, end=1+novena.DURATION, signature="firma",
                             roles=list(novena.ROLES), published=refs, done=done,
                             attempts=dict.fromkeys(done,2), decisions={"O02":{"state":"ACEPTO","job":"Z03"}},
                             queue={"opus":{"busy":False}}, reviews={"V0001":{"review_ids":["O01"]}})
        self.path = path
        self.object = objects/key
        self.save()
        source.write_text("n = 3\n")  # La versión de la principal ya no corresponde al parche.
        (self.base/"opus"/"O01"/"no-trasladar.txt").write_text("Solo para la novena")

    def save(self):
        path = self.base / "registro.json"
        ronda.save(path,self.original)
        self.enterContext(patch.object(legado,"REGISTRO09",anterior.digest(path.read_bytes())))

    def test_sin_novena(self):
        self.assertEqual(legado.pendientes(self.root),[])
        self.assertEqual(legado.cargar(self.root,self.meta),0)
        self.assertFalse(self.dest.exists())

    def test_entregas_sin_decisiones_ni_consumo(self):
        self.iniciar()
        before = {p:p.read_bytes() for p in self.base.rglob("*") if p.is_file()}
        self.assertEqual(legado.pendientes(self.root),["O01",self.reader])
        self.assertFalse(self.dest.exists())
        self.assertEqual(legado.cargar(self.root,self.meta),2)
        self.assertEqual(turnos8.backlog(self.meta),["N9-O01","N9-"+self.reader])
        self.assertEqual(self.meta["reviews"],{})
        self.assertEqual(self.meta["decisions"],{})
        for key,entry in self.meta["done"].items():
            self.assertTrue(entry["heredada"])
            self.assertEqual(entry["usage"],{})
            self.assertEqual(self.meta["attempts"][key],1)
            self.assertEqual(self.meta["seen"][key],1)
            self.assertEqual(taller.verify(self.root,key,entry),[self.path] if key=="N9-O01" else [])
        self.assertFalse((self.dest/"opus"/"N9-O01"/"no-trasladar.txt").exists())
        self.assertEqual(before,{p:p.read_bytes() for p in self.base.rglob("*") if p.is_file()})
        self.assertNotEqual(self.object.stat().st_ino,(self.dest/"objetos"/self.object.name).stat().st_ino)
        self.assertEqual((self.root/self.path).read_text(),"n = 3\n")

    def test_mantener_entregas_completas_si_falla_el_relevo(self):
        self.iniciar()
        copy = legado._copiar

        def interruption(root,key,item):
            if key == self.reader:
                raise InterruptedError()
            copy(root,key,item)

        with patch.object(legado,"_copiar",side_effect=interruption), self.assertRaises(InterruptedError):
            legado.cargar(self.root,self.meta)
        self.assertFalse(self.meta["done"] or self.meta["attempts"] or self.meta["seen"])
        self.assertEqual(legado.cargar(self.root,self.meta),2)
        self.assertEqual(legado.cargar(self.root,self.meta),2)
        (self.dest/"opus"/"N9-O01"/"informe.md").write_text("Modificado")
        with self.assertRaises(jornada.Halt):
            legado.cargar(self.root,self.meta)

    def test_no_activa_sin_cierre_o_con_firma_distinta(self):
        self.iniciar()
        lock = self.base/"opus"/".activo.lock"
        with lock.open("wb") as fd:
            fcntl.flock(fd,fcntl.LOCK_EX)
            with self.assertRaisesRegex(jornada.Halt,"activa"):
                legado.cargar(self.root,self.meta)
        with patch.object(novena,"signature",return_value="otra"), self.assertRaises(jornada.Halt):
            legado.cargar(self.root,self.meta)
        del self.original["done"]["Z03"]
        self.save()
        with self.assertRaisesRegex(jornada.Halt,"cierre"):
            legado.cargar(self.root,self.meta)
        self.assertFalse(self.dest.exists())

    def test_rechaza_alteraciones_y_enlaces(self):
        self.iniciar()
        path = self.base/"opus"/"O01"/"informe.md"
        for item in (self.base/"registro.json",self.object,path,path.parent/"copia"/self.path):
            body = item.read_bytes()
            item.write_bytes(body+b" ")
            with self.assertRaises(jornada.Halt):
                legado.cargar(self.root,self.meta)
            item.write_bytes(body)
        alias = self.root/"externo"
        path.rename(alias)
        path.symlink_to(alias)
        with self.assertRaises(jornada.Halt):
            legado.cargar(self.root,self.meta)
        path.unlink()
        path.hardlink_to(alias)
        with self.assertRaises(jornada.Halt):
            legado.cargar(self.root,self.meta)
        self.assertFalse(self.dest.exists())
        self.assertFalse(self.meta["done"])


if __name__ == "__main__":
    unittest.main()
