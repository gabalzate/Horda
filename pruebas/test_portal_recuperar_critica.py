"""Contrato del portal, sin motor, transporte ni base de datos real."""
import os
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch


class PortalCritica(unittest.TestCase):
    def test_contrato(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([sys.executable, '-B', '-W', 'error', '-m', __name__, 'aislado'], check=True,
                           env=dict(PATH=os.defpath, HOME=tmp, TMPDIR=tmp, LA_HORDA_SIN_RED='1',
                                    LA_HORDA_SOLO_FICTICIOS='1', DJANGO_SETTINGS_MODULE='servidor.ensayo'))


def comprobar():
    import django
    with patch('herramientas.postgresql.Cluster.connection', return_value=dict(dbname='ficticio', host='/nonexistent', port=1, user='ficticio')):
        django.setup()
    from django.test import RequestFactory
    from django.template.loader import get_template
    from django.core.exceptions import PermissionDenied
    from servidor.administracion import fundadores as portal
    motor = Mock()
    project = SimpleNamespace(pk='ficticio')
    data = dict(accion='recuperar_critica', ejecucion='e', revision='4', intento='48', confirmar='1')
    def enviar(fields, url='/'):
        req = RequestFactory().post(url, fields)
        req.user = 'titular'
        req.csrf_processing_done = True
        return portal.control_sesion(req, project.pk)
    with patch.dict(sys.modules, {'servidor.agentes.recuperar_critica': motor}), patch.object(portal, '_project', return_value=project), patch.object(portal, 'require_owner') as owner, patch.object(portal, 'reverse', return_value='/portal/'):
        assert portal.control_sesion(RequestFactory().post('/', data), project.pk).status_code == 403
        owner.side_effect = PermissionDenied
        with unittest.TestCase().assertRaises(PermissionDenied):
            enviar(data)
        owner.side_effect = None
        for invalido in [data | dict(confirmar='0'), {k:v for k,v in data.items() if k != 'confirmar'},
                         data | dict(intento='0'), data | dict(intento='-1'), data | dict(intento=['48','49']),
                         data | dict(revision='x'), data | dict(nombre='Nara')]:
            assert enviar(invalido).status_code == 400
        assert enviar(data, '/?extra=1').status_code == 400
        motor.autorizar.assert_not_called()
        assert enviar(data).status_code == 302
        motor.autorizar.assert_called_once_with(project, user='titular', ejecucion='e', revision=4, intento=48)
        for rechazo in (ValueError, PermissionError):
            motor.autorizar.side_effect = rechazo
            assert enviar(data).status_code == 409
    template = get_template('portal/sesion_investigacion.html')
    for en, palabra in [(False, 'Autorizar'), (True, 'Authorize')]:
        ctx = dict(project=project, en=en, csrf_token='ficticio')
        assert 'value="recuperar_critica"' not in template.render(ctx)
        html = template.render(dict(ctx, critica=dict(ejecucion='e', revision=4, intento=48, agente='Nara', consumido=123)))
        assert all(s in html for s in [palabra, 'Nara', '123', 'value="48"', 'name="confirmar"', 'value="recuperar_critica"'])


if __name__ == '__main__':
    comprobar()
