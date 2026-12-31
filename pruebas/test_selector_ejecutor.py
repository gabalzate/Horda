"""Un solo ejecutor por titular. Sin contactos con el proveedor."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch


class Selector(unittest.TestCase):
    def test_cambiar(self):
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m', __name__], check=True)

    def comprobar(self):
        from pruebas.portal_case import setup, administrator, submit, client
        from django.test import override_settings
        from django.contrib.auth import get_user_model
        with tempfile.TemporaryDirectory() as tmp:
            setup(Path(tmp))
            from servidor.administracion.proyectos import activate
            from servidor.administracion.arranque_ejecutor import estado
            from servidor.administracion.models import WebLaunchRequest
            from servidor.agentes import prueba_tokens
            from servidor.agentes.sesion_portal_nan import ControlPortal
            from herramientas import entorno
            browser, user = administrator()
            a, b = [activate(user=user, question='¿Qué comparar?', context=name) for name in ('Sauces', 'Robles')]
            other = client()
            stranger = get_user_model().objects.create_superuser(username='otro')
            other.force_login(stranger)
            other.get('/entrar/')
            z = activate(user=stranger, question='¿Dónde?', context='Otro titular')
            def url(p, op=''):
                return f'/gestion/p/{p.pk}/fundadores/{op}'
            handles = []
            def spawn(argv, *, pass_fds, env, **kw):
                self.assertEqual(env['LA_HORDA_NAN_PROJECT'], argv[argv.index('--proyecto')+1])
                self.assertNotIn('LA_HORDA_NAN_OWNER', env)
                self.assertEqual(env['LA_HORDA_NAN_SESSION_ONLY'], '1')
                handles.append(os.dup(pass_fds[0]))
                return Mock()
            with override_settings(LA_HORDA_NAN_PROJECT=None, LA_HORDA_NAN_TOKEN_TEST=True,
                                   LA_HORDA_NAN_OWNER=f'admin-{user.pk}'), patch.dict(os.environ,
                                   LA_HORDA_NAN_DIRECTORIO=tmp, LA_HORDA_NAN_TOKEN_TEST='1',
                                   LA_HORDA_NAN_OWNER=f'admin-{user.pk}'), patch('subprocess.Popen') as launch:
                self.assertNotEqual(a.pk, b.pk)
                for p in (a,b):
                    self.assertIn('Arrancar ejecutor', browser.get(url(p)).content.decode())
                    self.assertFalse(prueba_tokens.habilitado(p.pk))
                self.assertEqual(submit(other, url(z, 'arrancar/')).status_code, 403)
                self.assertEqual(submit(other, url(a, 'arrancar/')).status_code, 403)
                self.assertEqual(browser.post(url(a, 'arrancar/')).status_code, 403)
                from servidor.administracion.models import ConnectionRequest
                old = url(a, 'solicitud-conexion/')
                self.assertEqual(submit(browser, old).status_code, 409)
                self.assertFalse(ConnectionRequest.objects.exists())
                launch.assert_not_called()
                for p, idle in ((a,b), (b,a)):
                    launch.side_effect = spawn
                    self.assertEqual(submit(browser, url(p, 'arrancar/')).status_code, 302)
                    try:
                        control = ControlPortal(handles[-1], os.getppid())
                        control.esperando()
                        self.assertEqual(estado(user, p), 'waiting')
                        self.assertTrue(prueba_tokens.habilitado(p.pk))
                        self.assertFalse(prueba_tokens.habilitado(idle.pk))
                        self.assertEqual(submit(browser, url(idle,'arrancar/')).status_code, 409)
                        self.assertEqual(submit(browser, url(idle,'detener/')).status_code, 409)
                        self.assertFalse(control.parar())
                        self.assertIn('Detén el ejecutor del otro proyecto', browser.get(url(idle)).content.decode())
                        launch.side_effect = None
                        self.assertIsNotNone(entorno._recuperador(Path(tmp)))
                        self.assertEqual(launch.call_args.kwargs['env']['LA_HORDA_NAN_PROJECT'], p.pk)
                        self.assertEqual(submit(browser, url(p, 'detener/')).status_code, 302)
                        self.assertTrue(control.parar())
                    finally:
                        os.close(handles.pop())
                self.assertFalse(WebLaunchRequest.objects.exists())
                from servidor.agentes.presupuesto_sesion import SessionBudget, _ciclo
                WebLaunchRequest.objects.create(owner=user, project=b, state='stopped',
                    individual={}, models={}, token_test=True, session_budget=True)
                row = SessionBudget(project_id=b.pk, owner_id=user.pk, execution='a'*32,
                                    agents={}, movements=[])
                for action in ('iniciar', 'pausar'):
                    _ciclo(row, action)
                    row.save()
                    self.assertEqual(submit(browser, url(a, 'arrancar/')).status_code, 409)
                    self.assertTrue(prueba_tokens.habilitado(b.pk))
                    self.assertFalse(prueba_tokens.habilitado(a.pk))


if __name__ == '__main__':
    Selector().comprobar()
