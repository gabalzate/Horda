"""K27. Dos cortes con el mismo reloj de ensayo y el anfitrión en memoria."""
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import gettempdir
import unittest


@unittest.skipUnless(find_spec("django"), "Falta Django")
class HourTests(unittest.TestCase):
    def run_hour(self, *options):
        result = subprocess.run(
            [sys.executable, "-B", "-W", "error", "-m", "pruebas.hora", "--probar-reversion", *options],
            cwd=Path(__file__).resolve().parents[1], env={"PATH": os.defpath, "TMPDIR": gettempdir()},
            capture_output=True, text=True, timeout=40,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        events = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertTrue(all(row["reloj"] == "acelerado" for row in events))
        self.assertEqual([(row["segundo"], row["vence_s"]) for row in events if row["fase"] == "renovacion"],
                         [(480, 1080), (960, 1560), (1440, 2040), (1920, 2520), (2400, 3000), (2820, 3420)])
        summary = events[-1]
        self.assertEqual((summary["fase"], summary["segundo"], summary["relevos"], summary["entregas"]),
                         ("completa", 3600, 2, 1))
        self.assertFalse(summary["acceso_al_vencer"])
        self.assertTrue(summary["seguimiento_publico"])
        return events

    def test_closing_in_time(self):
        events = self.run_hour("--recuperar-al-cerrar", "--conciliar-tras-cierre")
        self.assertEqual([row["segundo"] for row in events if row["fase"] == "cierre"], [3570])
        self.assertEqual([row["consultas"] for row in events if row["fase"] == "conciliacion"], [1])

    def test_closing_disconnects(self):
        events = self.run_hour("--cortes-de-cierre")
        self.assertEqual([(row["segundo"], row["operacion"]) for row in events if row["fase"] == "caida"],
                         [(3480, "get_outcome"), (3600, "close_session")])
        self.assertEqual([row["consultas"] for row in events if row["fase"] == "conciliacion"], [2])
        self.assertNotIn("cierre", [row["fase"] for row in events])
