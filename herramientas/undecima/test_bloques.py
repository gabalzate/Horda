"""Verificación de la asignación sin colas, procesos ni acceso a modelos."""
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from herramientas import jornada
from herramientas.undecima import bloques, clientes


class CatalogoTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.table = self.root / bloques.TABLE
        self.table.parent.mkdir(parents=True)
        self.original = (jornada.ROOT / bloques.TABLE).read_text(encoding="utf-8")
        self.table.write_text(self.original, encoding="utf-8")
        # Simular una copia sin altas. La comprobación real usa la raíz del
        # inventario al preparar cada jornada, antes de iniciar el reloj.
        names = {name for series in bloques.JOBS.values() for _, _, refs in series for name in refs}
        names.update("docs/tareas/" + code + ".md" for item in bloques.TASKS.values()
                     for code in item["fichas"].split())
        for name in names - bloques.NEW:
            file = self.root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.touch()

    def test_reparto(self):
        self.assertEqual(bloques.check(self.root), [])
        self.assertEqual(set(bloques.TASKS), {f"J{i:02}" for i in range(1, 41)} |
                         {f"R{i:02}" for i in range(1, 13)})
        self.assertEqual(set(bloques.JOBS), set(clientes.ROLES))
        executed = set(bloques.PREPARATION)
        for role, jobs in bloques.JOBS.items():
            self.assertEqual(sum(key.startswith("R") for key, _, _ in jobs), 1)
            for key, goal, names in jobs:
                self.assertNotIn(key, executed)
                executed.add(key)
                task = bloques.TASKS[key]
                self.assertEqual(task["responsable"], role)
                self.assertNotEqual(task["revisor"], role)
                self.assertIn(task["entrega"], goal)
                self.assertIn(task["criterio"], goal)
                self.assertGreaterEqual(len(names), 1)
                self.assertLessEqual(len(names), 8)
        self.assertEqual(executed, set(bloques.TASKS))

    def test_relevo(self):
        handoff = (jornada.ROOT / "docs/equipo/undecima-relevo.md").read_text(encoding="utf-8")
        expected = {key for line in handoff.splitlines() if re.match(r"^\| (?:N9-|[A-Z]\d\d)", line)
                    for key in line.split("|")[1].strip().split(", ")}
        assignment = [key for ids in bloques.LEGACY.values() for key in ids]
        self.assertEqual(len(assignment), 32)
        self.assertCountEqual(expected, assignment)

    def test_orden_y_revisor(self):
        lines = self.original.splitlines()
        for issue, column, value in (("duplicado", 0, "J02"), ("ciclo", 4, "J03"),
                                     ("ajena", 4, "J98"), ("autor", 3, "astra-1"),
                                     ("ruta", 5, "../T006"), ("sin criterio", 7, "")):
            with self.subTest(issue=issue):
                changed = lines.copy()
                item = changed[3].split("\t")
                item[column] = value
                changed[3] = "\t".join(item)
                self.table.write_text("\n".join(changed), encoding="utf-8")
                with self.assertRaises(jornada.Halt):
                    bloques._read(self.root)

    def test_faltantes_y_enlaces(self):
        path = self.root / "pruebas/test_ejecutor.py"
        self.assertIn(path.relative_to(self.root).as_posix(), bloques.NEW)
        path.symlink_to(self.root / "inexistente.py")
        with self.assertRaises(jornada.Halt):
            bloques.check(self.root)
        path.unlink()
        path.write_text("# Añadido en un turno previo\n", encoding="utf-8")
        self.assertEqual(bloques.check(self.root), [])
        (self.root / "pruebas/test_piloto.py").unlink()
        with self.assertRaises(jornada.Halt):
            bloques.check(self.root)

    def test_colision_y_migracion_ajena(self):
        role = "claude-autonomia"
        queue = bloques.JOBS[role]
        key, goal, paths = queue[0]
        for path in ("kit/cliente.py", "servidor/agentes/migrations/0001_initial.py", "../fuera.py"):
            with self.subTest(path=path), patch.dict(bloques.JOBS, {role: [
                    (key, goal, (*paths, path)), *queue[1:]]}):
                with self.assertRaises(jornada.Halt):
                    bloques.check(self.root)

    def test_tamano_nan_por_encargo(self):
        path = self.root / "pruebas/observatorio_case.py"
        limit = clientes.source_limit("qwen4-max")
        path.write_bytes(b"a" * limit)
        self.assertEqual(bloques.validate(self.root), [])
        path.write_bytes(b"a" * (limit + 1))
        self.assertEqual(bloques.validate(self.root), ["J11"])
