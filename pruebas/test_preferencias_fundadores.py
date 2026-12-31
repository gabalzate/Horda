"""Preferencias web en un proceso Django desechable."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class Preferencias(unittest.TestCase):
    def test_preferencias_web(self):
        with tempfile.TemporaryDirectory() as db:
            subprocess.run([sys.executable, "-B", "-m", "pruebas.preferencias_fundadores_case", db],
                           cwd=Path(__file__).resolve().parents[1], check=True,
                           env={k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "LC_ALL", "HOME", "TMPDIR",
                                                                            "LA_HORDA_SIN_RED", "LA_HORDA_SOLO_FICTICIOS")})
