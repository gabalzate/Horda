"""Ensayos locales de los talleres de La Horda sin clientes ni servicios."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from herramientas import jornada
from herramientas.clientes_tercera import Retry
from herramientas.decima import bloques, clientes, taller


class TallerTests(unittest.TestCase):
    code = "servidor/agentes/demo.py"
    test = "pruebas/test_demo.py"
    original = "x = 1\ny = 2\n"

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.ids = {role: f"T{i:02d}" for i, role in enumerate((clientes.LEAD, *taller.LIMITED))}
        tasks = {role: [(job, "Prueba", (self.code, self.test))] for role, job in self.ids.items()}
        self.enterContext(patch.object(bloques, "JOBS", tasks, create=True))
        for name in (self.code, self.test, "kit/otra.py", "PLAN.txt", "AGENTS.md", "README.md",
                     "decima", "piloto", "docs/equipo/decima.md", taller.ACUERDOS):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(self.original)
        self.version = taller.snapshot(self.root)
        self.refs = {name: self.version[name] for name in (self.code, self.test)}
        self.change = {"archivo": self.code, "antes": "x = 1", "despues": "x = 3"}

    def reply(self, *edits):
        return json.dumps({"resumen": "Prueba local", "ediciones": edits})

    def open(self, role):
        return taller.workshop(self.root, role, self.ids[role], self.version, self.refs)

    def finish(self, role, summary):
        return taller.complete(self.root, role, self.ids[role], summary, {}, self.refs)

    def test_only_astra_edits_project(self):
        self.assertEqual(self.open(clientes.LEAD), self.root)
        prompt = taller.instructions(self.root, clientes.LEAD, "Z01", "Integración", {}, 0, "K01")
        for expected in ("ACEPTO ID", "DESCARTO ID", "PENDIENTE ID", "K01", "28 vistas"):
            self.assertIn(expected, prompt)
        for role in taller.LIMITED:
            with self.subTest(role=role):
                work = self.open(role)
                self.assertNotEqual(work, self.root)
                self.assertEqual({str(n.relative_to(work)) for n in work.rglob("*") if n.is_file()},
                                 set(self.refs))
                if role in clientes.CLAUDE:
                    (work / self.code).write_text("x = 3\n")
                    entry = self.finish(role, "Cambios")
                else:
                    prompt = taller.instructions(self.root, role, self.ids[role], "Datos", self.refs, 0, "")
                    self.assertEqual(prompt.count(self.original), 2)
                    self.assertNotIn("kit/otra.py", prompt)
                    entry = self.finish(role, self.reply(self.change))
                self.assertEqual(entry["changed"], {self.code: self.refs[self.code]})
                self.assertEqual(taller.verify(self.root, self.ids[role], entry), [])
                self.assertEqual((self.root / self.code).read_text(), self.original)

    def test_assignment_rejects_mismatch_and_migration(self):
        for role in taller.LIMITED:
            for job, refs in [(self.ids[clientes.LEAD], self.refs), (self.ids[role], {}),
                              (self.ids[role], self.refs | {"kit/otra.py": self.version["kit/otra.py"]})]:
                with self.subTest(role=role, job=job), self.assertRaises(jornada.Halt):
                    taller.workshop(self.root, role, job, self.version, refs)
        for bad in ("servidor/app/migrations/add.py", "../ajeno.py", "pruebas/../kit/x.py",
                    "servidor/app/vista.html", "/tmp/otro.py"):
            with patch.dict(bloques.JOBS, {"opus": [("O01", "Demo", (bad,))]}):
                with self.assertRaises(jornada.Halt):
                    taller.workshop(self.root, "opus", "O01", self.version, {bad: self.refs[self.code]})

    def test_no_partial_changes_after_invalid_json_or_bad_syntax(self):
        role = "kimi"
        work = self.open(role)
        for alternative in (self.change, self.change | {"archivo": "kit/otra.py"},
                            self.change | {"antes": " = "}, self.change | {"antes": "z = 3"},
                            {"archivo": self.test, "antes": "x = 1", "despues": "x = ("}):
            with self.subTest(edit=alternative), self.assertRaises(Retry):
                self.finish(role, self.reply(self.change, alternative))
            self.assertEqual((work / self.code).read_text(), self.original)
        for raw in ("no es JSON", self.reply(), "{}", self.reply(self.change) + "\nfin"):
            with self.assertRaises(Retry):
                self.finish(role, raw)
        self.assertFalse((work.parent / "informe.md").exists())

    def test_multiple_edits_and_verified_noop(self):
        role = "max-integridad"
        work = self.open(role)
        later = {"archivo": self.code, "antes": "y = 2", "despues": "y = 27"}
        reply = self.reply(later, self.change | {"despues": "x = 15"})
        entry = self.finish(role, "```json\n" + reply + "\n```")
        self.assertEqual((work / self.code).read_text(), "x = 15\ny = 27\n")
        self.assertEqual(taller.verify(self.root, self.ids[role], entry), [])

        role = "kimi"
        self.open(role)
        unchanged = json.dumps({"resumen": f"Cubierto en {self.test}", "ediciones": []})
        entry = self.finish(role, unchanged)
        self.assertEqual(entry["changed"], {})
        self.assertEqual(taller.verify(self.root, self.ids[role], entry), [])

    def test_resume_uses_original_refs_and_preserves_claude_work(self):
        work = self.open("opus")
        (work / self.code).write_text("parcial")
        work.rename(work.parent / "creando")
        self.assertEqual((self.open("opus") / self.code).read_text(), "parcial")
        role = "deepseek-datos"
        work = self.open(role)
        (work / self.test).write_text("interrumpido")
        self.finish(role, self.reply(self.change))
        self.assertEqual((work / self.test).read_text(), self.original)
        self.assertEqual((work / self.code).read_text(), "x = 3\ny = 2\n")

    def test_copies_reject_extras_and_links(self):
        work = self.open("opus")
        new = work / "nuevo.py"
        new.write_text("archivo no autorizado")
        with self.assertRaises(jornada.Halt):
            self.finish("opus", "Respuesta")
        new.unlink()
        target = work / self.code
        original = self.root / self.code
        target.unlink()
        target.symlink_to(original)
        with self.assertRaises(jornada.Halt):
            self.open("opus")
        target.unlink()
        target.hardlink_to(original)
        with self.assertRaises(jornada.Halt):
            self.finish("opus", "Respuesta")
        self.assertEqual(original.read_text(), self.original)

    def test_verify_detects_stale_base_and_tampering(self):
        role = "qwen4-max"
        work = self.open(role)
        record = self.finish(role, self.reply(self.change))
        job = self.ids[role]
        (self.root / self.code).write_text("x = 17\n")
        self.assertEqual(taller.verify(self.root, job, record), [self.code])
        with self.assertRaises(jornada.Halt):
            taller.verify(self.root, job, record | {"changed": {}})
        for name in ("informe.md", "base.json", "cambios.diff", f"copia/{self.code}"):
            path = work.parent / name
            data = path.read_bytes()
            path.write_text("modificado")
            with self.subTest(name=name), self.assertRaises(jornada.Halt):
                taller.verify(self.root, job, record)
            path.write_bytes(data)
        base = work.parent / "base.json"
        base.write_text("{}")
        record["hashes"]["base.json"] = taller.digest(base.read_bytes())
        with self.assertRaises(jornada.Halt):
            taller.verify(self.root, job, record)

    def test_validate_blobs_before_creating_copies(self):
        with patch.object(clientes, "source_limit", return_value=3), self.assertRaises(jornada.Halt):
            self.open("max-integridad")
        obj = self.root / taller.BASE / "objetos" / self.refs[self.code]
        obj.write_text("cambió")
        with self.assertRaises(jornada.Halt):
            self.open("claude-kit")
        with self.assertRaises(jornada.Halt):
            taller.snapshot(self.root)

    def test_reader_only_gets_published_files_of_this_version(self):
        for role in clientes.READERS:
            job = role + "-" + taller.digest(json.dumps(self.refs, sort_keys=True).encode())[:16]
            with self.assertRaises(jornada.Halt):
                taller.workshop(self.root, role, job, {}, self.refs)
            work = taller.workshop(self.root, role, job, self.version, self.refs)
            self.assertFalse(any(work.iterdir()))
            prompt = taller.instructions(self.root, role, job, "Revisar", self.refs, 0, "")
            self.assertIn(self.code, prompt)
            self.assertNotIn("kit/otra.py", prompt)
            report = taller.complete(self.root, role, job, "Contraste", {}, self.refs)
            self.assertEqual(set(report["hashes"]), {"informe.md"})
            self.assertEqual(taller.verify(self.root, job, report), [])
            for changed in ({self.test: self.refs[self.test]}, {"kit/otra.py": self.version["kit/otra.py"]}):
                with self.assertRaises(jornada.Halt):
                    taller.instructions(self.root, role, job, "Revisar", changed, 0, "")
