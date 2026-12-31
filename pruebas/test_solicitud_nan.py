"""Consulta web, exclusivamente con una base desechable."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class SolicitudNan(unittest.TestCase):
    def test_peticion(self):
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m', 'pruebas.test_solicitud_nan'], check=True)

    def comprobar(self):
        from pruebas.portal_case import setup, administrator, submit, client
        from django.test import override_settings
        with tempfile.TemporaryDirectory() as tmp:
            setup(Path(tmp))
            from servidor.administracion.proyectos import activate
            browser, owner = administrator()
            p = activate(user=owner, question='¿Qué comparar?', context='Sauces')
            page = f'/gestion/p/{p.pk}/fundadores/'
            url = page + 'solicitud-nan/'
            data = dict(Atlas='100', Nara='200', consent='CONSULTAR', create='1')
            self.assertNotIn(url, browser.get(page).content.decode())
            self.assertEqual(submit(browser, url, data).status_code, 403)
            with override_settings(LA_HORDA_NAN_PROJECT=p.pk):
                from servidor.administracion.models import WebLaunchRequest
                self.assertIn(url, browser.get(page).content.decode())
                from django.contrib.auth import get_user_model
                other = get_user_model().objects.create_superuser(username='otro')
                outsider = client()
                outsider.force_login(other)
                outsider.get('/entrar/')
                self.assertEqual(submit(outsider, url, data).status_code, 403)
                guest = client()
                guest.get('/entrar/')
                self.assertEqual(submit(guest, url, data).status_code, 403)
                self.assertEqual(browser.post(url, data).status_code, 403)
                for bad in [dict(Atlas='0'), dict(Nara=['1','2']), dict(create=''), dict(consent=''), dict(extra='1')]:
                    self.assertEqual(submit(browser, url, data | bad).status_code, 400)
                self.assertEqual(submit(browser, url, data | dict(token_test='1')).status_code, 400)
                with override_settings(LA_HORDA_NAN_TOKEN_TEST=True):
                    self.assertIn('name="token_test"', browser.get(page).content.decode())
                    self.assertEqual(submit(browser, url, data).status_code, 400)
                    self.assertEqual(submit(browser, url, data | dict(token_test='1')).status_code, 302)
                    self.assertTrue(WebLaunchRequest.objects.get().token_test)
                    WebLaunchRequest.objects.filter(owner=owner).update(state='stopped')
                from django.db import connection
                from django.test.utils import CaptureQueriesContext
                with CaptureQueriesContext(connection) as queries:
                    self.assertEqual(submit(browser, url, data).status_code, 302)
                for q in queries:
                    if q['sql'].startswith(('INSERT','UPDATE','DELETE')):
                        self.assertIn('administracion_weblaunchrequest', q['sql'])
                row = WebLaunchRequest.objects.get(owner=owner)
                self.assertEqual((row.state,row.project,row.individual), ('pending',p,{'Atlas':100,'Nara':200}))
                self.assertEqual(set(row.models), {'Atlas','Nara'})
                from datetime import timedelta
                from unittest.mock import patch
                from servidor.administracion import solicitud_nan
                end = int(row.requested_at.timestamp()) + 7200
                row.observed_period_end = end
                with patch.object(solicitud_nan.timezone, 'now', return_value=row.requested_at + timedelta(hours=1)):
                    for state in ('pending', 'checking', 'stopped', 'error', 'ready'):
                        row.state = state
                        self.assertEqual(solicitud_nan._vigente(row), state == 'ready')
                with patch.object(solicitud_nan.timezone, 'now', return_value=row.requested_at + timedelta(hours=2)):
                    self.assertFalse(solicitud_nan._vigente(row))
                WebLaunchRequest.objects.filter(pk=owner.pk).update(observed_period_end=end)
                for state in ('pending','checking','ready'):
                    WebLaunchRequest.objects.filter(pk=owner.pk).update(state=state)
                    self.assertEqual(submit(browser,url,data).status_code,409)
                    self.assertEqual(WebLaunchRequest.objects.get().requested_at,row.requested_at)


if __name__ == '__main__':
    SolicitudNan().comprobar()
