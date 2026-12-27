"""Ensayos locales de los talleres de la undécima jornada, sin clientes ni servicios."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from herramientas import jornada
from herramientas.clientes_tercera import Retry
from herramientas.undecima import bloques, clientes, taller


class TallerTests(unittest.TestCase):
    code = "servidor/agentes/demo.py"
    test = "pruebas/test_demo.py"
    original = "x = 1\ny = 2\n"

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.ids = {role: f"J{i:02d}" for i, role in enumerate(clientes.ROLES, 4)}
        tasks = {role: [(job, "Prueba", (self.code, self.test))] for role, job in self.ids.items()}
        self.enterContext(patch.object(bloques, "JOBS", tasks, create=True))
        self.enterContext(patch.object(bloques, "NEW", frozenset()))
        for name in (self.code, self.test, "kit/otra.py", "PLAN.txt", "AGENTS.md", "README.md",
                     "undecima", "piloto", "docs/equipo/undecima.md", taller.ACUERDOS,
                     "docs/equipo/undecima-relevo.md", "docs/equipo/undecima-tareas.tsv"):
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
        for expected in ("ACEPTO ID", "DESCARTO ID", "PENDIENTE ID", "K01", "28 vistas", "N10-", "J03"):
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
                    "servidor/app/vista.mo", "/tmp/otro.py"):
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

    def test_readers_have_named_jobs_without_a_copy(self):
        for role in (*clientes.READERS, clientes.REVIEWER, clientes.INTEGRATOR):
            with self.subTest(role=role):
                job = self.ids[role]
                self.assertTrue(taller.read_only(role, job))
                work = self.open(role)
                self.assertFalse(any(work.iterdir()))
                self.assertFalse((work.parent / "copia").exists())
                text = taller.instructions(self.root, role, job, "Revisión", self.refs, 0, "")
                self.assertIn("Trabaja en lectura", text)
                self.assertIn("J03", text)
                self.assertNotIn("Eres Astra 1", text)
                report = self.finish(role, "Comprobación por versión")
                self.assertEqual(taller.verify(self.root, job, report), [])
                self.assertEqual(report["changed"], {})
                self.assertEqual(set(report["hashes"]), {"informe.md"})
                self.assertEqual(taller.workshop(self.root, role, job, {}, self.refs), work)
                other = self.refs | {self.code: taller.digest(b"otra base")}
                with self.assertRaises(jornada.Halt):
                    taller.workshop(self.root, role, job, other, other)
                (work / "archivo").write_text("Cambio no permitido")
                with self.assertRaises(jornada.Halt):
                    self.finish(role, "Texto")
        self.assertFalse(taller.read_only(clientes.INTEGRATOR, "U0001"))
        self.assertFalse(taller.read_only(clientes.REVIEWER, "V0001"))

    def test_new_templates_script_translation_and_migration(self):
        new = {"servidor/app/migrations/0010_cambio.py": "valor = 123\n",
               "servidor/app/templates/reglas.html": "<h1>Configuración</h1>\n",
               "servidor/app/templates/reglas.css": "h1 { margin: 0; }\n",
               "servidor/app/templates/reglas.js": "let contador = 0\n",
               "servidor/app/locale/LC_MESSAGES/django.po": 'msgid "Uno"\nmsgstr "One"\n'}
        role = "qwen4-max"
        with (patch.object(bloques, "NEW", frozenset(new)),
              patch.dict(bloques.JOBS, {role: [("J30", "Vista", tuple(new))]})):
            version = taller.snapshot(self.root)
            refs = {n: version[n] for n in new}
            self.assertEqual(set(refs.values()), {taller.ABSENT})
            self.assertNotEqual(taller.ABSENT, taller.digest(b""))
            work = taller.workshop(self.root, role, "J30", version, refs)
            self.assertTrue(all((work / n).read_bytes() == b"" for n in new))
            prompt = taller.instructions(self.root, role, "J30", "Actividad", refs, 0, "")
            self.assertIn('"antes" vacío', prompt)
            edits = [dict(archivo=n, antes="", despues=body) for n, body in new.items()]
            for bad in (edits + edits[:1], [edits[0] | {"despues":"x = ("}]):
                with self.assertRaises(Retry):
                    taller.complete(self.root, role, "J30", self.reply(*bad), {}, refs)
                self.assertTrue(all((work / n).read_bytes() == b"" for n in new))
            entry = taller.complete(self.root, role, "J30", self.reply(*edits), {}, refs)
            self.assertEqual(entry["changed"], refs)
            diff = (work.parent / "cambios.diff").read_text()
            self.assertEqual(diff.count("--- /dev/null\n"), len(refs))
            self.assertEqual(taller.verify(self.root, "J30", entry), [])
            self.assertTrue(all(not (self.root / n).exists() for n in new))
            name = next(iter(new))
            path = self.root / name
            path.parent.mkdir(parents=True)
            path.touch()
            self.assertEqual(taller.verify(self.root, "J30", entry), [name])
            self.assertEqual(taller.snapshot(self.root)[name], taller.digest(b""))

    def test_new_file_for_claude_is_confined_to_the_workshop(self):
        new = "kit/ejecutor.py"
        role = "claude-kit"
        with (patch.object(bloques, "NEW", frozenset({new})),
              patch.dict(bloques.JOBS, {role: [("J18", "Kit", (new, self.code))]})):
            version = taller.snapshot(self.root)
            refs = {n: version[n] for n in (new, self.code)}
            work = taller.workshop(self.root, role, "J18", version, refs)
            (work / new).write_text("ejecutar = False\n")
            report = taller.complete(self.root, role, "J18", "Kit en el equipo local", {}, refs)
            self.assertEqual(report["changed"], {new: taller.ABSENT})
            self.assertEqual(taller.verify(self.root, "J18", report), [])
            self.assertFalse((self.root / new).exists())
            (self.root / new).symlink_to(self.root / "falta")
            self.assertFalse(taller.matches(self.root, new, taller.ABSENT))
            self.assertEqual(taller.verify(self.root, "J18", report), [new])

    def test_unknown_new_paths_and_empty_replacements_are_rejected(self):
        role = "deepseek-datos"
        job = self.ids[role]
        for path in ("kit/../ajeno.py", "/tmp/falso.py", "pruebas/test_uno.mo", "herramientas/falso.py"):
            self.assertFalse(taller.authorized(path))
        forged = self.refs | {self.code: taller.ABSENT}
        with self.assertRaises(jornada.Halt):
            taller.workshop(self.root, role, job, forged, forged)
        self.open(role)
        with self.assertRaises(Retry):
            self.finish(role, self.reply(self.change | {"antes": ""}))
        with self.assertRaises(jornada.Halt):
            taller.instructions(self.root, role, job, "test", self.refs, 0, "", etapas=[{}])

    def test_legacy_cannot_be_resubmitted(self):
        role = "opus"
        prev, _, files = taller.anterior.bloques.JOBS[role][0]
        refs = dict.fromkeys(files, self.refs[self.code])
        old_job = "N10-" + prev
        taller._check(role, old_job, refs)
        with self.assertRaises(jornada.Halt):
            taller.workshop(self.root, role, old_job, refs, refs)
        with self.assertRaises(jornada.Halt):
            taller.complete(self.root, role, old_job, "Cambio", {}, refs)
        self.assertFalse((self.root / taller.BASE / role / old_job).exists())
