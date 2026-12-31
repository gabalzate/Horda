"""Arranque local con herencia del descriptor simulada, sin proveedor."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch


class Arranque(unittest.TestCase):
    def test_portal(self):
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m', __name__], check=True)

    def comprobar(self):
        from pruebas.portal_case import setup, administrator, submit, client
        from django.test import override_settings
        from django.contrib.auth import get_user_model
        with tempfile.TemporaryDirectory() as tmp:
            setup(Path(tmp))
            from servidor.administracion.proyectos import activate
            browser, owner = administrator()
            p = activate(user=owner, question='¿Qué comparar?', context='Sauces')
            url = f'/gestion/p/{p.pk}/fundadores/arrancar/'
            self.assertEqual(submit(browser, url).status_code, 403)
            from servidor.administracion.arranque_ejecutor import estado
            self.assertEqual(estado(owner, p), 'unavailable')
            with override_settings(LA_HORDA_NAN_PROJECT=p.pk, LA_HORDA_NAN_TOKEN_TEST=True), patch.dict(os.environ, LA_HORDA_NAN_DIRECTORIO=tmp), patch('subprocess.Popen') as launch:
                self.assertEqual(estado(owner, p), 'off')
                self.assertEqual(submit(browser, url.replace('arrancar/', 'solicitud-nan/')).status_code, 409)
                self.assertEqual(browser.get(url).status_code, 405)
                self.assertEqual(browser.post(url).status_code, 403)
                other = client()
                other.force_login(get_user_model().objects.create_superuser(username='otro'))
                other.get('/entrar/')
                self.assertEqual(submit(other, url).status_code, 403)
                self.assertEqual(submit(browser, url, {'cmd':'x'}).status_code, 400)
                self.assertEqual(submit(browser, url+'?x=y').status_code, 400)
                stop = url.replace('arrancar/', 'detener/')
                self.assertEqual(browser.get(stop).status_code, 405)
                self.assertEqual(browser.post(stop).status_code, 403)
                self.assertEqual(submit(other, stop).status_code, 403)
                self.assertEqual(submit(browser, stop, {'pid': '1'}).status_code, 400)
                launch.assert_not_called()
                inherited = []
                def fork(argv, *, pass_fds, **kwargs):
                    self.assertFalse(kwargs.get('shell'))
                    self.assertEqual(kwargs['env'], {k: os.environ[k] for k in (
                        'HOME', 'PATH', 'TMPDIR', 'DJANGO_SETTINGS_MODULE', 'LA_HORDA_NAN_PROJECT',
                        'LA_HORDA_NAN_TOKEN_TEST', 'LA_HORDA_DIAGNOSTICOS', 'LA_HORDA_SIN_RED',
                        'LA_HORDA_SOLO_FICTICIOS') if k in os.environ})
                    self.assertEqual(argv[-1], '--prueba-tokens')
                    inherited.append(os.dup(pass_fds[0]))
                    return Mock()
                launch.side_effect = fork
                try:
                    self.assertEqual(submit(browser, url).status_code, 302)
                    self.assertEqual(estado(owner, p), 'starting')
                    self.assertEqual(submit(browser, url.replace('arrancar/', 'solicitud-nan/')).status_code, 409)
                    from servidor.agentes.sesion_portal_nan import ControlPortal
                    control = ControlPortal(inherited[0], os.getppid())
                    self.assertFalse(control.parar())
                    self.assertTrue(ControlPortal(inherited[0], -1).parar())
                    control.esperando()
                    self.assertEqual(estado(owner, p), 'waiting')
                    self.assertEqual(submit(browser, url).status_code, 409)
                    launch.assert_called_once()
                    from servidor.administracion.models import WebLaunchRequest
                    from django.utils.timezone import now
                    WebLaunchRequest.objects.create(owner=owner, project=p, state='ready',
                        individual={}, models={}, observed_period_end=int(now().timestamp()) + 60)
                    self.assertEqual(estado(owner, p), 'waiting')
                    control.conectado(WebLaunchRequest.objects.get().requested_at)
                    self.assertEqual(estado(owner, p), 'ready')
                    self.assertEqual(submit(browser, stop).status_code, 302)
                    self.assertTrue(control.parar())
                finally:
                    for fd in inherited:
                        os.close(fd)
                self.assertEqual(estado(owner, p), 'off')
                WebLaunchRequest.objects.update(state='ready')
                self.assertEqual(submit(browser, stop).status_code, 302)
                self.assertEqual(WebLaunchRequest.objects.get().state, 'stopped')
                # Una solicitud posterior (p. ej. de la CLI) no es la residual.
                from datetime import timedelta
                WebLaunchRequest.objects.update(state='ready', requested_at=now()+timedelta(seconds=1))
                self.assertEqual(submit(browser, stop).status_code, 302)
                self.assertEqual(WebLaunchRequest.objects.get().state, 'ready')

            # Sin petición posterior al arranque: purgar en espera, sin preparar nada.
            from servidor import agentes
            from servidor.agentes import sesion_portal_nan as sesion
            from django.utils.timezone import now
            diagnostico = Mock()
            diagnostico.purgar.side_effect = OSError
            with patch.dict(os.environ, LA_HORDA_DIAGNOSTICOS='1'), patch.object(
                    agentes, 'diagnostico_real', diagnostico, create=True), patch.object(
                    sesion, 'monotonic', side_effect=[0, 0, 30, 61, 61]), patch.object(
                    sesion, 'sleep'), patch.object(sesion.conexion, '_servicios'), patch.object(
                    sesion.conexion, '_perfiles_locales') as perfiles:
                sesion.consumir(Mock(proyecto=p.pk), owner, WebLaunchRequest.objects, now(),
                                Mock(side_effect=[False, False, False, True]), now)
                self.assertEqual(diagnostico.purgar.call_count, 2)
                perfiles.assert_not_called()


if __name__ == '__main__':
    Arranque().comprobar()
