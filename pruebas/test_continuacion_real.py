"""La continuación se atribuye al permiso; nunca se deduce del uso pasado."""
import unittest

from servidor.agentes.continuacion_real import autorizado


class Consentimiento(unittest.TestCase):
    permiso = dict(question_id='P1', cost_consent='tokens-v2', retry_proposal=True)

    def test_confirmacion_exacta(self):
        self.assertTrue(autorizado(self.permiso))
        for valor in (False, 1, '1', 'true', None):
            with self.subTest(valor=valor):
                self.assertFalse(autorizado(dict(self.permiso, retry_proposal=valor)))
        self.assertFalse(autorizado(dict(question_id='P1', cost_consent='tokens-v2', open_proposals=True)))

    def test_no_heredar_consentimiento(self):
        for cambio in (dict(question_id='P2'), dict(cost_consent='tokens-v1'), dict(cost_consent='launch-v1')):
            with self.subTest(cambio=cambio):
                self.assertFalse(autorizado(self.permiso | cambio))
