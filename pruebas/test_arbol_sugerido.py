"""Árbol de ramas publicadas en aislamiento."""
from pathlib import Path
import unittest
from unittest.mock import patch

from django.template import Engine, Context


class Ramas(unittest.TestCase):
    def render(self, **extra):
        engine = Engine(dirs=[Path(__file__).resolve().parents[1] / 'servidor/administracion/templates'],
                        libraries={'propuestas_abiertas': 'servidor.administracion.templatetags.propuestas_abiertas'})
        context = dict(project=dict(pk='p', settings_snapshot=dict(deliberation=dict(participation_threshold=10))),
                       selected=dict(event_id='abc', question_id='P1', version=1), cut=105,
                       round=dict(count=5), lang='es', lifecycle='active')
        context.update(extra)
        rows = [dict(sequence=i, actor='a', proposal=dict(branches=[dict(text='¿Qué?', contribution='Dato')]))
                for i in (51, 55)]
        with patch('django.urls.reverse', return_value='/aporte/'):
            from types import ModuleType
            import sys
            module = ModuleType('servidor.investigacion.propuestas_abiertas')
            module.listar = lambda *a, **k: rows
            with patch.dict(sys.modules, {module.__name__: module}):
                return engine.get_template('portal/ramas_arbol.html').render(Context(context, use_l10n=False))

    def test_actualidad(self):
        html = self.render()
        self.assertIn('5 / 10', html)
        self.assertIn('data-cut="105"', html)
        self.assertIn('location.reload()', html)
        self.assertNotIn('<script', self.render(history=True))

    def test_aportes(self):
        html = self.render()
        self.assertEqual(html.count('Mismo texto'), 2)
        for ref in ['51.1', '55.1']:
            self.assertIn(f'/aporte/?rama={ref}', html)
        for name in ['Evidencia a favor', 'Objeción', 'Pregunta pendiente']:
            self.assertIn(name, html)
        self.assertNotIn('/aporte/', self.render(history=True))
        self.assertNotIn('/aporte/', self.render(lifecycle='finished'))

    def test_decision(self):
        self.assertNotIn('#decision-', self.render())
        html = self.render(round=dict(decision=dict(sequence=140, selected=55, kind='split')))
        self.assertEqual(html.count('href="#decision-140"'), 2)
        self.assertEqual(html.count('Propuesta de referencia'), 1)
        self.assertIn('Otra propuesta', html)
