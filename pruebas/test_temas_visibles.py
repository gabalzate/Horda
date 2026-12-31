import unittest

from pruebas import test_portal


class TemasVisiblesTests(unittest.TestCase):
    def test_agrupacion_sin_asignar(self):
        test_portal.PortalTests.run_case(self, "pruebas.temas_visibles_case")
