"""S4: el consentimiento automático se da por separado en la web."""
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


class PermisoAutomatico(unittest.TestCase):
    def test_consentimiento_y_retransmision(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as tmp:
            subprocess.run([sys.executable, '-B', '-W', 'error', '-m', 'pruebas.test_permiso_automatico', 'tokens'],
                           env=dict(PATH=os.defpath, HOME=home, TMPDIR=tmp, LA_HORDA_SOLO_FICTICIOS='1',
                                    LA_HORDA_SIN_RED='1'), check=True)

    def test_permiso_sin_facultad_no_se_amplia(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as tmp:
            subprocess.run([sys.executable, '-B', '-W', 'error', '-m', 'pruebas.test_permiso_automatico', 'tokens', 'antiguo'],
                           env=dict(PATH=os.defpath, HOME=home, TMPDIR=tmp, LA_HORDA_SOLO_FICTICIOS='1',
                                    LA_HORDA_SIN_RED='1'), check=True)


if __name__ == '__main__':
    from django.test import Client
    from pruebas.test_sesion_web import recorrido

    original = Client.post
    check = unittest.TestCase()
    grants = []

    def post(client, path, data=None, **kwargs):
        if data and data.get('cost_consent') == 'tokens-v2' and 'open_proposals' in data:
            for invalid in ('0', ['1', '1']):
                check.assertIn(original(client, path, dict(data, auto_retry=invalid), **kwargs).status_code, (400, 409))
            automatic = sys.argv[-1] != 'antiguo'
            opted = dict(data, auto_retry='1')
            result = original(client, path, opted if automatic else data, **kwargs)
            check.assertEqual(result.status_code, 302)
            from servidor.administracion.activacion_real import permiso
            from servidor.administracion.models import Project
            project = Project.objects.get(root_id=data['event_id'])
            grant = permiso(project.pk, project.root_id, user=result.wsgi_request.user)
            if automatic:
                check.assertIs(grant['auto_retry'], True)
            else:
                check.assertNotIn('auto_retry', grant)
            check.assertIn(original(client, path, data if automatic else opted, **kwargs).status_code, (400, 409))
            check.assertEqual(permiso(project.pk, project.root_id, user=result.wsgi_request.user), grant)
            grants.append(grant)
            return result
        return original(client, path, data, **kwargs)

    with patch.object(Client, 'post', post):
        recorrido()
    check.assertEqual(len(grants), 1)
