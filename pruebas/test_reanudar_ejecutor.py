import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import Mock, patch


class Reanudacion(unittest.TestCase):
    def test_post_solo_rearma_la_solicitud_detenida(self):
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m', __name__], check=True)

    def comprobar_post(self, fallo=False):
        from pruebas.portal_case import setup, administrator, submit
        from django.test import override_settings
        with tempfile.TemporaryDirectory() as tmp:
            setup(Path(tmp))
            from servidor.administracion.proyectos import activate
            from servidor.administracion.models import WebLaunchRequest
            from servidor.agentes import prueba_tokens, presupuesto_sesion, conexion_real
            from servidor.agentes.sesion_portal_nan import ControlPortal
            browser, user = administrator()
            p = activate(user=user, question='¿Qué comparar?', context='Sauces')
            url = f'/gestion/p/{p.pk}/fundadores/arrancar/'
            modelos = prueba_tokens.MODELOS
            individual = dict.fromkeys(modelos, 3)
            r = WebLaunchRequest.objects.create(owner=user, project=p, state='ready', token_test=True,
                session_budget=True, models=modelos, individual=individual, observed_period_start=1,
                observed_period_end=9999999999)
            fecha = r.requested_at.isoformat()
            campos = dict(accion='reanudar', requested_at=fecha, execution_id='x')
            grant = dict(project_id=p.pk, origin=dict(kind='owner', depth=0), requested_at=fecha,
                         execution_id='x', session_budget=True, cost_consent='tokens-v2',
                         models=modelos, identities={k:k for k in modelos}, individual=individual,
                         period_start=1, period_end=9999999999)
            servicios = Mock(modelos=lambda:modelos)
            with override_settings(LA_HORDA_NAN_PROJECT=p.pk, LA_HORDA_NAN_TOKEN_TEST=True), patch.dict(
                    os.environ, LA_HORDA_NAN_DIRECTORIO=tmp), patch('subprocess.Popen') as launch, patch.object(
                    presupuesto_sesion, 'resumen', return_value=dict(ejecucion='x', estado='activa')), patch.object(
                    conexion_real, '_servicios', return_value=servicios), patch.object(presupuesto_sesion, 'abrir') as abrir:
                self.assertEqual(submit(browser, url).status_code, 302)
                with (Path(tmp)/'.arranque-portal.lock').open('r+b') as f:
                    control = ControlPortal(f.fileno(), os.getpid())
                    control.esperando()
                    control.conectado(r.requested_at)
                self.assertEqual(submit(browser, url, campos).status_code, 409)
                esperado = 'error' if fallo else 'stopped'
                if fallo:
                    lock = Path(tmp) / '.arranque-portal.lock'
                    ns = lock.stat().st_atime_ns
                    for code, estado in [('connection_failed', 'activa'), ('recovery_denied', 'activa'),
                                         ('recovery_denied', 'finalizada'), ('recovery_failed', 'finalizada')]:
                        presupuesto_sesion.resumen.return_value['estado'] = estado
                        r.state, r.error_code = 'error', code
                        r.save(update_fields=['state', 'error_code'])
                        with patch('subprocess.Popen') as normal:
                            self.assertEqual(submit(browser, url).status_code, 302, code)
                            normal.assert_called_once()
                        lock.write_bytes(b'WR')
                        os.utime(lock, ns=(ns, ns))
                    presupuesto_sesion.resumen.return_value['estado'] = 'activa'
                    r.state, r.error_code = 'error', 'recovery_denied'
                    r.save(update_fields=['state', 'error_code'])
                    servicios.permiso.return_value = grant
                    self.assertEqual(submit(browser, url, campos).status_code, 409)
                    r.error_code = 'recovery_failed'
                    r.save(update_fields=['error_code'])
                    from servidor.agentes.models import FounderAttempt
                    import fcntl
                    lock = Path(tmp) / '.arranque-portal.lock'
                    ns = lock.stat().st_atime_ns
                    with lock.open('r+b') as f:
                        for marca, instante in [(b'XX', ns), (b'WRS', ns), (b'WR', ns + 1)]:
                            f.seek(0)
                            f.write(marca)
                            f.truncate()
                            f.flush()
                            os.utime(f.fileno(), ns=(instante, ns))
                            self.assertEqual(submit(browser, url, campos).status_code, 409)
                            self.assertEqual(lock.stat().st_atime_ns, instante)
                        os.utime(f.fileno(), ns=(ns, ns))
                        fcntl.flock(f, fcntl.LOCK_EX)
                        self.assertEqual(submit(browser, url, campos).status_code, 409)
                    a = FounderAttempt.objects.create(project_id=p.pk, execution_id='x', permission_sequence=1)
                    self.assertEqual(submit(browser, url, campos).status_code, 409)
                    a.reconciled_at = r.requested_at
                    a.save(update_fields=['reconciled_at'])
                else:
                    self.assertEqual(submit(browser, url.replace('arrancar/', 'detener/')).status_code, 302)
                # Arrancar desde una pestaña antigua no debe borrar la marca de reanudación.
                self.assertEqual(submit(browser, url).status_code, 409)
                for cambio, permiso in [({'requested_at':'anterior'}, grant), ({'execution_id':'otra'}, grant),
                                         ({}, None), ({}, grant | dict(period_end=2))]:
                    servicios.permiso.return_value = permiso
                    self.assertEqual(submit(browser, url, campos | cambio).status_code, 409)
                    r.refresh_from_db()
                    self.assertEqual((r.state, r.requested_at.isoformat()), (esperado, fecha))
                launch.assert_called_once()
                servicios.permiso.return_value = grant
                launch.side_effect = OSError
                self.assertEqual(submit(browser, url, campos).status_code, 503)
                r.refresh_from_db()
                self.assertEqual(r.state, esperado)
                if fallo:
                    self.assertEqual(r.error_code, 'recovery_failed')
                launch.side_effect = None
                self.assertEqual(submit(browser, url, campos).status_code, 302)
                self.assertEqual(launch.call_args.args[0][-3:], ['--reanudar', fecha, 'x'])
                self.assertEqual(submit(browser, url, campos).status_code, 409)
                self.assertEqual(launch.call_count, 3)
                r.refresh_from_db()
                self.assertEqual((r.state, r.requested_at.isoformat(), r.individual), ('ready', fecha, individual))
                abrir.assert_not_called()

    def test_marca_de_paro_exacta_solo_una_vez(self):
        from servidor.agentes.recuperacion_sesion import comprobar_parada
        fecha = datetime.now(timezone.utc)
        ns = round(fecha.timestamp()*1_000_000)*1000
        r = SimpleNamespace(requested_at=fecha)
        with tempfile.TemporaryDirectory() as tmp:
            fd = os.open(tmp + '/lock', os.O_CREAT | os.O_NOATIME | os.O_RDWR, 0o600)
            try:
                os.write(fd, b'WRS')
                os.utime(fd, ns=(ns, ns))
                comprobar_parada(fd, r, fecha.isoformat())
                with self.assertRaises(PermissionError):
                    comprobar_parada(fd, r, 'anterior')
                os.ftruncate(fd, 2)
                with self.assertRaises(PermissionError):
                    comprobar_parada(fd, r, fecha.isoformat())
                self.assertEqual(os.fstat(fd).st_atime_ns, ns)
            finally:
                os.close(fd)


if __name__ == '__main__':
    Reanudacion().comprobar_post('--fallo' in sys.argv)
