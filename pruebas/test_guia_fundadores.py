"""Proyección privada con intentos ficticios; no consulta servicios."""
import unittest
from datetime import UTC, datetime


class Guia(unittest.TestCase):
    def test_guia_y_arranque(self):
        from pathlib import Path
        from unittest.mock import patch
        from django.template import Context, Engine
        root = Path(__file__).resolve().parents[1] / 'servidor/administracion/templates'
        engine = Engine(dirs=[root], libraries={'tz': 'django.templatetags.tz', 'guia_fundadores':
                        'servidor.administracion.templatetags.guia_fundadores'})
        page = engine.get_template('portal/guia_fundadores.html')
        for en, label in ((False, 'Arrancar el ejecutor'), (True, 'Start the executor')):
            data = dict(owner=True, project={'pk': 'p1'}, en=en, executor_state='off',
                        can_start_executor=True, csrf_token='ficticio')
            with patch('django.urls.reverse', return_value='/p1/start') as route:
                out = page.render(Context(data))
                self.assertEqual(out.count('<li>'), 5)
                self.assertIn(label, out)
                self.assertIn('method="post" action="/p1/start"', out)
                self.assertIn('name="csrfmiddlewaretoken"', out)
                self.assertEqual(route.call_args.args[0], 'start_executor')
                self.assertEqual(route.call_args.kwargs['args'], ['p1'])
                for state, nan, step, extra in [('starting', '', 1, {}), ('waiting', '', 2, {}),
                        ('ready', 'ready', 3, {}), ('ready', 'ready', 4, {'real_confirm': True}),
                        ('ready', 'ready', 5, {'real': {'active': True}}), ('off', 'ready', 1, {})]:
                    route.reset_mock()
                    html = page.render(Context(dict(data, executor_state=state, nan_state=nan, **extra)))
                    self.assertIn(f'data-current="{step}"', html)
                    self.assertEqual(route.call_args.args[0], 'stop_executor')
                    self.assertEqual(route.call_args.kwargs['args'], ['p1'])
                    self.assertEqual(html.count('name="csrfmiddlewaretoken"'), 1)
                    if step == 5:
                        self.assertNotIn(label.replace('Start the executor', 'Prepare launch').replace('Arrancar el ejecutor', 'Preparar lanzamiento'), html)
                self.assertNotIn('<form', page.render(Context(dict(data, executor_state='unavailable'))))
                self.assertFalse(page.render(Context(dict(data, owner=False))).strip())

    def test_solicitud_solo_en_espera_o_sin_lanzador(self):
        from pathlib import Path
        from unittest.mock import patch
        from django.template import Context, Engine
        root = Path(__file__).resolve().parents[1] / 'servidor/administracion/templates'
        page = Engine(dirs=[root]).get_template('portal/preferencias_fundadores.html')
        for nan in ('', 'expired'):
            for state in ('off', 'starting', 'waiting', 'ready', 'unavailable', ''):
                with self.subTest(nan=nan, state=state), patch('django.urls.reverse', return_value='/p1'):
                    html = page.render(Context(dict(owner=True, project={'pk': 'p1'}, csrf_token='ficticio',
                                                    executor_state=state, nan_state=nan)))
                    self.assertEqual('Solicitar conexión' in html, state in ('waiting', 'unavailable', ''))
                    self.assertIn('Guardar plan', html)

    def test_consentimiento_opcional(self):
        from pruebas.test_explicacion_fundadores import ExplicacionFundadores
        render = ExplicacionFundadores().render
        for en, label in ((True, 'additional token spending'), (False, 'gasto adicional de tokens')):
            for owner, available in ((True, True), (False, True), (True, False)):
                out = render('retry-consent', en=en, owner=owner, auto_retry_available=available)
                if owner and available:
                    self.assertIn('type="checkbox" name="auto_retry" value="1"', out)
                    self.assertIn(label, out)
                    self.assertNotIn('checked', out)
                    self.assertNotIn('required', out)
                else:
                    self.assertFalse(out.strip())

    def test_historial(self):
        from servidor.administracion.guia_fundadores import proyectar
        now = datetime(2026, 1, 1, tzinfo=UTC)
        row = dict(holder_id='privado', run_id='registro', state='incierto', created_at=now,
                   reconciled_at=now, response_at=None, usage=dict(input_tokens=7, cache_tokens=2, output_tokens=3))
        for en, absent in ((False, 'Sin diagnóstico'), (True, 'No diagnostics')):
            data = proyectar([row] * 13, {'privado': 'Atlas'}, lambda run: {}, en)
            self.assertEqual(data['total'], 156)
            self.assertEqual(len(data['recent']), 12)
            self.assertEqual(data['recent'][0]['diagnostic'], absent)
            self.assertEqual(data['recent'][0]['name'], 'Atlas')
            self.assertNotIn('privado', repr(data))
            self.assertNotIn('registro', repr(data))
            details = proyectar([row], {}, lambda run: dict(stage='adaptador', code='json_invalido',
                                replay='rechazado', original='nunca mostrar'), en)
            self.assertIn('Invalid JSON' if en else 'JSON no válido', details['recent'][0]['diagnostic'])
            unknown = proyectar([row], {}, lambda run: dict(stage='SECRETO', code='SECRETO', replay='SECRETO'), en)
            self.assertNotIn('SECRETO', repr(unknown))
            self.assertNotIn('nunca mostrar', repr(details))
            self.assertFalse(details['recent'][0]['accepted'])
