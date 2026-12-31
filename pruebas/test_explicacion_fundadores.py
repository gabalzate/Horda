"""Presentación de unidades y del bloqueo vigente, sin instancia ni proveedor."""
from pathlib import Path
import unittest

from django.template import Context, Engine


class ExplicacionFundadores(unittest.TestCase):
    def render(self, fragment, **values):
        root = Path(__file__).resolve().parents[1] / 'servidor/administracion/templates'
        engine = Engine(dirs=[root], libraries={f: f'django.templatetags.{f}' for f in ('i18n', 'l10n', 'tz')})
        return engine.get_template('portal/fundadores.html#' + fragment).render(Context(values))

    def test_unidades(self):
        for en, example, warning in [(False, '1.000.000 tokens', 'sin equivalencia fija'),
                                     (True, '1,000,000 tokens', 'no fixed conversion')]:
            with self.subTest(en=en):
                out = self.render('fund-units', en=en)
                for phrase in ('1 M tokens', example, warning):
                    self.assertIn(phrase, out)

    def test_bloqueo_del_proyecto(self):
        real = dict(reason='fund_not_configured', reason_text='Configuración pendiente',
                    guide=[dict(current=True, title='Configurar límites')])
        for en, label in [(True, 'Next step'), (False, 'Siguiente paso')]:
            out = self.render('fund-block', en=en, project=True, owner=True, real=real)
            for phrase in ('Configuración pendiente', 'Configurar límites', label, '#real-guia'):
                self.assertIn(phrase, out)
            self.assertNotIn('id="', out)
        for owner, reason in [(False, 'blocked'), (True, '')]:
            self.assertFalse(self.render('fund-block', owner=owner, project=True,
                                         real=dict(real, reason=reason)).strip())
