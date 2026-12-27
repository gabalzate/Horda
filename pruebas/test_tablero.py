"""Pruebas con copias temporales del inventario del piloto."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from herramientas.tablero import ROOT, board, inventory


class BoardTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "docs/tareas"
        self.plan = (ROOT / "PLAN.txt").read_text(encoding="utf-8")
        (self.root / "PLAN.txt").write_text(self.plan, encoding="utf-8")
        self.show("generar")

    def show(self, action="ver", expected=0):
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            result = board(self.root, action)
        self.assertEqual(result, expected, output.getvalue())
        return output.getvalue()

    def modify(self, key, changes):
        path = self.folder / f"{key}.md"
        data = path.read_text(encoding="utf-8")
        for before, after in changes.items():
            self.assertIn(before, data)
            data = data.replace(before, after, 1)
        path.write_text(data, encoding="utf-8")

    def verify(self, key):
        self.modify(key, {
            "Estado | Pendiente": "Estado | Verificada",
            "Sin asignar": "Agente de prueba",
            "Por confirmar": "Local",
            "Versión probada | Pendiente": "Versión probada | v1",
            "Sin ejecutar": "Correcto",
            "Evidencia | Pendiente": "Evidencia | Ejemplo ficticio",
        })

    def test_initial_inventory_and_wrapped_row(self):
        tasks, cases = inventory(self.plan)
        self.assertEqual(len(list(self.folder.glob("*.md"))), 52)
        self.assertEqual(sum(len(t.dependencies) for t in tasks.values()), 96)
        self.assertEqual(len(cases), 20)
        self.assertEqual(cases["C10"][-2:], ("T030", "T031"))
        output = self.show()
        self.assertIn("Disponibles A (4) T006 T008 T009 T019", output)
        self.assertIn("En espera de otras tareas 48", output)

    def test_missing_card_and_preservation(self):
        self.modify("T019", {
            "Sin asignar": "Agente A",
            "## Relevo": "## Relevo\n\nProbado en el entorno de ensayo.",
        })
        existing = self.folder / "T019.md"
        previous = existing.read_bytes()
        (self.folder / "T002.md").unlink()
        output = self.show(expected=1)
        self.assertIn("Falta la ficha T002", output)
        self.assertIn("Tareas verificadas 0/52", output)
        self.show("generar")
        self.assertEqual(previous, existing.read_bytes())
        self.assertIn("Disponibles A (3) T006 T008 T009", self.show())

    def test_header_drift_is_reported_without_overwriting(self):
        self.modify("T019", {"Contrato del kit": "Título cambiado"})
        output = self.show("generar", expected=1)
        self.assertIn("-# T019 · Título cambiado", output)
        self.assertIn("+# T019 · Contrato del kit", output)
        self.assertIn("Título cambiado", (self.folder / "T019.md").read_text())

    def test_dependency_and_acceptance_are_separate(self):
        self.verify("T019")
        output = self.show()
        self.assertIn("Tareas verificadas 1/52", output)
        self.assertIn("Comprobaciones de aceptación 0/20", output)
        self.assertIn("Disponibles A (4) T006 T008 T009 T020", output)
        self.modify("T031", {"C09 | Pendiente": "C09 | Verificada"})
        self.assertIn("C09 tiene tareas sin verificar", self.show("validar", expected=1))

    def test_acceptance_requires_an_explicit_check(self):
        self.verify("T009")
        self.assertIn("Comprobaciones de aceptación 0/20", self.show())
        self.modify("T009", {"C04 | Pendiente": "C04 | Verificada"})
        self.assertIn("Comprobaciones de aceptación 1/20 C04", self.show())

    def test_invalid_progress_and_blocked_task(self):
        self.modify("T008", {"Bloqueo | Ninguno": "Bloqueo | Falta acceso"})
        self.modify("T006", {"Estado | Pendiente": "Estado | Verificada",
                             "Sin asignar": "Agente de prueba"})
        self.verify("T007")
        output = self.show(expected=1)
        self.assertIn("Falta acceso", output)
        self.assertIn("datos de prueba incompletos", output)
        self.assertIn("T007 tiene dependencias sin verificar", output)
        self.assertIn("Disponibles A (2) T009 T019", output)
        self.assertIn("Tareas verificadas 0/52", output)

    def test_unavailable_hosting_blocks_only_dependent_work(self):
        tasks, cases = inventory(self.plan)
        unavailable = {"T008", "T004", "T049", "T051", "T052"}
        for key in tasks.keys() - unavailable:
            self.verify(key)
        for case, ids in cases.items():
            if unavailable.isdisjoint(ids):
                self.modify(ids[-1], {f"{case} | Pendiente": f"{case} | Verificada"})
        self.modify("T008", {"Bloqueo | Ninguno": "Bloqueo | Falta acceso"})
        output = self.show()
        self.assertIn("Tareas verificadas 47/52", output)
        self.assertIn("Comprobaciones de aceptación 16/20", output)
        self.assertIn("En espera de otras tareas 4", output)

    def test_inconsistent_plan_is_rejected(self):
        for before, after, message in (
            ("  T007  A  Datos", "  T006  A  Datos", "duplicada"),
            ("    Requiere T006.", "    Requiere T002.", "circular"),
            ("    Requiere T006.", "    Requiere T999.", "ausente"),
            ("Referencias del plan    10.2,", "Referencias del plan    99.2,", "ausente"),
            ("T019 T020 T023 T031", "T019 T020 T023 T099", "inválidas"),
        ):
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    inventory(self.plan.replace(before, after))
