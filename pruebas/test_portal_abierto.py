"""Render aislado del panel, sin base de datos ni llamadas externas."""
from pathlib import Path
from types import ModuleType
import sys
import unittest
from unittest.mock import Mock, patch

from django.template import Context, Engine


class PanelAbierto(unittest.TestCase):
    def panel(self, rows, **changes):
        module = ModuleType('servidor.investigacion.propuestas_abiertas')
        module.listar = Mock(return_value=rows)
        engine = Engine(dirs=[Path(__file__).resolve().parents[1] / 'servidor/administracion/templates'],
                        libraries={'propuestas_abiertas': 'servidor.administracion.templatetags.propuestas_abiertas'})
        context = dict(project={'pk': 5}, selected={'event_id': 9, 'question_id': 'P2', 'version': 3},
                       cut=17, history=False, lifecycle='active', lang='es')
        context.update(changes)
        with patch.dict(sys.modules, {module.__name__: module}), patch('django.urls.reverse', return_value='/aporte/9/') as reverse:
            html = engine.get_template('portal/propuestas_abiertas.html').render(Context(context, use_l10n=False))
        for call in reverse.call_args_list:
            self.assertEqual(call.args, ('contribute',))
            self.assertEqual(call.kwargs['args'], [5, 9])
        module.listar.assert_called_once_with(5, 9, until=17)
        return html.strip()

    row = dict(sequence=15, actor='<Atlas>', proposal=dict(schema_version=2, general_objective='General',
               specific_objectives=['Específico'], sources=['Fuente'], assumptions=['Supuesto'],
               activities=[dict(objective_index=0, text='Actividad A', criterion='Criterio A')],
               branches=[dict(text='¿Primera?', contribution='Motivo A'), dict(text='¿Segunda?', contribution='Motivo B')]))

    def test_primera_completa(self):
        html = self.panel([self.row])
        for piece in ('provisional', '&lt;Atlas&gt;', 'General', 'Específico', 'Fuente', 'Supuesto', 'Actividad A',
                      'Criterio A', '¿Primera?', 'Motivo A', '¿Segunda?', 'Motivo B', '/aporte/9/?rama=15.1', '/aporte/9/?rama=15.2'):
            self.assertIn(piece, html)

    def test_lectura_sin_accion(self):
        for condition in [dict(history=True), dict(lifecycle='finished'), dict(lifecycle='system_finished')]:
            html = self.panel([self.row], lang='en', **condition)
            self.assertIn('Suggested branches', html)
            self.assertNotIn('href=', html)

    def test_vacio(self):
        self.assertEqual(self.panel([]), '')
