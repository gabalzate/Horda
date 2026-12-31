"""Recorrido público, sin cuentas ni configuración compartida."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

from pruebas.temporal8 import portal_temporal


class ManualTests(unittest.TestCase):
    def test_recorrido(self):
        with portal_temporal() as work:
            subprocess.run([sys.executable, '-B', '-m', 'pruebas.manual_agentes_case', work],
                           cwd=Path(__file__).resolve().parents[1], env={'PATH': os.defpath},
                           check=True, timeout=40)
