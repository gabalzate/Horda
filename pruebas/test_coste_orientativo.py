import unittest
from pathlib import Path

from django.template import Context, Engine


class CosteOrientativo(unittest.TestCase):
    def test_estimacion_por_pareja(self):
        root = Path(__file__).resolve().parents[1] / 'servidor/administracion/templates'
        engine = Engine(dirs=[root], libraries={'coste_nan': 'servidor.administracion.templatetags.coste_nan'})
        for en, tokens, margin, value, warning in [
            (False, 900000, 100000, '2000000 tokens', 'No reserva saldo'),
            (True, 1, 1, '4 tokens', 'No balance is reserved'),
        ]:
            page = engine.get_template('portal/coste_nan.html').render(Context(dict(
                en=en, real_confirm=dict(estimated_tokens=tokens, margin=margin))))
            for phrase in (value, warning, 'Atlas', 'Nara', 'may incur charges' if en else 'puede generar cargos'):
                self.assertIn(phrase, page)
            for obsolete in ('credits', 'créditos', 'model-guide'):
                self.assertNotIn(obsolete, page.lower())
