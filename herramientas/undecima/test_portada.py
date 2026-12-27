"""Comprobar la salida real de gestionar con un supervisor ficticio y base temporal."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from herramientas import entorno


class PortadaTests(TestCase):
    def test_url_portada_antes_del_diagnostico(self):
        carpeta = self.enterContext(TemporaryDirectory())
        home = Path(carpeta).resolve()
        self.enterContext(patch.object(entorno, "ROOT", home))
        cluster = self.enterContext(patch.object(entorno, "Cluster")).return_value
        cluster.home = home
        def puerto(*args):
            (home/"puerto").write_text("12345")
        arrancar = self.enterContext(patch.object(entorno, "_arrancar", side_effect=puerto))
        self.enterContext(patch.object(entorno, "_libre", side_effect=[True, False]))
        for _ in range(2):
            with redirect_stdout(StringIO()) as salida:
                entorno.gestionar(True)
            self.assertEqual(salida.getvalue().splitlines(), [
                "La Horda · http://127.0.0.1:12345/",
                "Diagnóstico técnico · http://127.0.0.1:12345/comprobar/",
            ])
        arrancar.assert_called_once()
        cluster.stop.assert_not_called()
