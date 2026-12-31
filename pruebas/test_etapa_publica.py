"""Etapa de la investigación en la ficha anónima."""
import unittest

from pruebas import test_portal


class EtapaPublicaTests(unittest.TestCase):
    run_case = test_portal.PortalTests.run_case

    def test_etapa(self):
        self.run_case('pruebas.etapa_publica_case')
