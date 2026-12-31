"""Contrato web del titular, antes y después de seleccionar proyecto."""
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class ConexionUnica(unittest.TestCase):
    def test_portal(self):
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m', 'pruebas.test_conexion_unica'], check=True)

    def comprobar(self):
        from pruebas.portal_case import setup, administrator, submit, activation_tab
        with tempfile.TemporaryDirectory() as tmp:
            setup(Path(tmp))
            from django.test import override_settings
            from servidor.administracion.proyectos import activate
            from servidor.administracion.models import WebLaunchRequest, FounderPlan, FounderModelLimits
            browser, user = administrator()
            p = activate(user=user, question='¿Qué comparar?', context='Sauces')
            page = f'/gestion/p/{p.pk}/fundadores/'
            url = page + 'solicitud-nan/'
            with override_settings(LA_HORDA_NAN_OWNER=f'admin-{user.pk}', LA_HORDA_NAN_PROJECT=None,
                                   LA_HORDA_NAN_TOKEN_TEST=True), patch('servidor.administracion.arranque_ejecutor.estado', return_value='off') as state:
                def html():
                    return browser.get(page).content.decode()
                self.assertIn('connection_plan', html())
                self.assertNotIn('Límites acumulados', html())
                self.assertNotIn(url, html())
                self.assertNotIn(page + 'solicitud-conexion/', html())
                self.assertEqual(submit(browser, page + 'limites-modelos/', {}).status_code, 400)
                self.assertFalse(FounderModelLimits.objects.exists())
                plan = {n: dict(tokens=30, effort='', model='gemma4') for n in ('Atlas','Nara','Vega')}
                saved = FounderPlan.objects.create(owner=user, plan=plan)
                state.return_value = 'waiting'
                with patch('servidor.administracion.solicitud_nan.token_enabled', return_value=True):
                    body = html()
                    self.assertEqual(body.count(f'action="{url}"'), 1)
                    rev = re.search(r'name="plan_revision" value="([^"]+)"', body)[1]
                    data = dict(Atlas='30', Nara='30', token_test='1', consent='CONSULTAR', create='1')
                    self.assertEqual(submit(browser, url, data).status_code, 400)
                    data.update(Vega='30', session_budget='1', plan_revision=rev)
                    self.assertEqual(submit(browser, url, dict(data, plan_revision='old')).status_code, 400)
                    self.assertFalse(WebLaunchRequest.objects.exists())
                    self.assertEqual(submit(browser, url, data).status_code, 302)
                    WebLaunchRequest.objects.update(state='error', error_code='connection_control')
                    state.return_value = 'off'
                    self.assertIn('connection_control', html())
                    en = activation_tab(browser, 'en').get(page).content.decode()
                    self.assertIn('Session controls could not be prepared.', en)
                    for suffix in ('plan', 'models', 'account', 'profiles', 'permit', 'expired', 'denied', 'failed'):
                        code = 'connection_' + suffix
                        WebLaunchRequest.objects.update(error_code=code)
                        self.assertIn(f'data-code="{code}"', html())
                    WebLaunchRequest.objects.update(error_code='internal_diagnostic')
                    self.assertNotIn('internal_diagnostic', html())
                    state.return_value = 'waiting'
                    plan['Nara']['model'] = 'qwen4-max'
                    saved.plan = plan
                    saved.save()
                    self.assertEqual(submit(browser, url, data).status_code, 400)
                    self.assertEqual(WebLaunchRequest.objects.get().state, 'error')
                    plan['Nara']['model'] = 'glm5.3-flash'
                    saved.plan = plan
                    saved.save()
                    self.assertIn('connection_models', html())
                    self.assertNotIn(url, html())


if __name__ == '__main__':
    ConexionUnica().comprobar()
