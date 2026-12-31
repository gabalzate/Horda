"""Un portal y un libro desechables por modelo adicional."""
import unittest

from kit.adaptadores.nan_fundadores import MODELS
from pruebas import test_sesion_web as web
from servidor.agentes.presupuesto_real import PERFILES


class EjecucionCatalogo(unittest.TestCase):
    def test_turnos_del_catalogo(self):
        for modelo in MODELS:
            if modelo not in PERFILES.values():
                # Fallar en el primer recorrido incompleto, sin ocultar el modelo.
                try:
                    web.PortalAutomatico.ejecutar(self, 'catalogo:' + modelo)
                except AssertionError as exc:
                    self.fail(f'{modelo}: {exc}')
