"""La Horda · comprobar el reparto sin arrancar colas ni procesos externos."""
from pathlib import Path
import unittest
from unittest.mock import patch

from herramientas import bloques8 as reparto
from herramientas.taller8 import ACUERDOS


ROOT = Path(__file__).resolve().parents[1]


class RepartoOctavaTests(unittest.TestCase):
    def test_inventario_del_proyecto(self):
        reparto.validate(ROOT)
        self.assertEqual(set(reparto.JOBS), {f"astra-{n}" for n in range(1, 6)} | {"opus", "qwen4-max"})
        self.assertEqual(len(reparto.APPROVED), 15)
        self.assertEqual(len(reparto.UNCHANGED), 13)
        self.assertEqual(reparto.APPROVED | reparto.UNCHANGED, {f"{n:02d}" for n in range(1, 29)})
        self.assertTrue({f"{n:02d}" for n in range(23, 29)} <= reparto.APPROVED)

    def test_talleres(self):
        ids = set()
        for role, jobs in reparto.JOBS.items():
            self.assertGreaterEqual(len(jobs), 12 if role == "qwen4-max" else 30, role)
            for code, goal, paths in jobs:
                with self.subTest(role=role, code=code):
                    self.assertRegex(code, r"^[A-Z][0-9]{2}$")
                    self.assertNotIn(code, ids)
                    ids.add(code)
                    self.assertGreater(len(goal), 100)
                    self.assertTrue(any(p.startswith("pruebas/") for p in paths))
                    if role == "opus":
                        self.assertLessEqual(len(paths), 8)
                        self.assertTrue(any(p.startswith("servidor/") for p in paths))

    def test_contratos_y_separacion_de_acuerdos(self):
        jobs = reparto.JOBS
        self.assertIn("B19", jobs["astra-1"][0][1])
        self.assertTrue(any("O10" in goal and "reinici" in goal
                            for _, goal, _ in jobs["astra-2"]))
        self.assertTrue(any("atómica" in goal and "divi" in goal
                            for _, goal, _ in jobs["astra-3"]))
        self.assertIn("Vistas 27", jobs["opus"][0][1])
        self.assertTrue(any("Vistas 28" in goal and "JSON" in goal for _, goal, _ in jobs["opus"]))
        for role, expected in (("astra-4", "01 02 03 05 07 08 13"),
                               ("astra-5", "19 20 23 24 25 26")):
            views = {goal.split(" · ")[1] for _, goal, _ in jobs[role]}
            self.assertEqual(views, {"Vistas " + v for v in expected.split()})

    def test_vistas_denegadas_o_sin_decision(self):
        summary = (ROOT / ACUERDOS).read_text(encoding="utf-8")
        review = (ROOT / ACUERDOS.with_name("REVISION.md")).read_text(encoding="utf-8")
        for n in range(23, 29):
            with self.subTest(vista=n):
                with self.assertRaises(ValueError):
                    reparto._check_decisions(summary.replace(f"[{n} ·", "[18 ·"), review)
                before, section = review.split(f"\n## {n} · ")
                changed = section.replace("Revisión cerrada", "En revisión", 1)
                with self.assertRaises(ValueError):
                    reparto._check_decisions(summary, before + f"\n## {n} · " + changed)
        with self.assertRaises(ValueError):
            reparto._check_decisions(summary, review.replace("2026 tal como está", "2026 con mejoras", 1))

    def test_rechazar_referencias_o_alcance_alterados(self):
        queue = reparto.JOBS["opus"]
        code, goal, refs = queue[0]
        for change in (
            (queue[1][0], goal, refs),
            (code, queue[1][1], refs),
            (code, goal.replace("T038", "T999"), refs),
            (code, goal.replace("Vistas 27", "Vistas 22"), refs),
            (code, goal, refs + (refs[0],)),
            (code, goal, refs + ("../PLAN.txt",)),
            (code, goal, refs + ("servidor/no_existe_para_esta_prueba.py",)),
            (code, goal, tuple(p for p in refs if not p.startswith("pruebas/"))),
            (code, goal, refs + ("pruebas/demo.py", "pruebas/aviso_publico_case.py",
                                 "pruebas/recorrido_case.py", "pruebas/source_case.py")),
        ):
            with self.subTest(change=change[0], scope=change[1][:30], paths=change[2]):
                with patch.dict(reparto.JOBS, {"opus": [change, *queue[1:]]}):
                    with self.assertRaises(ValueError):
                        reparto.validate(ROOT)
