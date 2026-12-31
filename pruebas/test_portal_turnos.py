"""Contrato HTTP del ajuste; solo peticiones y servicios ficticios."""
import os
import subprocess
import sys
import tempfile
import unittest


class PortalTurnos(unittest.TestCase):
    def test_control(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([sys.executable, '-B', '-W', 'error', '-m', __name__, 'aislado'], check=True,
                           env=dict(PATH=os.defpath, HOME=tmp, TMPDIR=tmp, LA_HORDA_SIN_RED='1',
                                    LA_HORDA_SOLO_FICTICIOS='1', DJANGO_SETTINGS_MODULE='servidor.ensayo'))


def comprobar():
    import django
    from unittest.mock import patch
    with patch('herramientas.postgresql.Cluster.connection', return_value=dict(dbname='ficticio', host='/nonexistent', port=1, user='ficticio')):
        django.setup()
    from django.test import RequestFactory
    from types import SimpleNamespace
    from unittest.mock import Mock, patch
    from servidor.administracion import fundadores as portal
    policy = Mock()
    project = SimpleNamespace(pk='ficticio')
    data = dict(accion='configurar', ejecucion='e', revision='4', modo='manual', total='120', confirmar='1')
    from servidor.administracion import solicitud_nan
    with patch.object(solicitud_nan, 'modo_titular', return_value=True) as titular, patch.dict(sys.modules, {'servidor.agentes.politica_turno': policy}), patch.object(portal, '_owned', return_value=project), patch.object(portal, 'reverse', return_value='/portal/'):
        def enviar(fields):
            req = RequestFactory().post('/', fields)
            req.user = 'titular'
            req._dont_enforce_csrf_checks = True
            return portal.control_sesion(req, project.pk).status_code
        for cambio in [dict(confirmar='0'), dict(total='-1'), dict(modo='automatico'), dict(nombre='Atlas'), dict(revision=['4','5'])]:
            assert enviar(data | cambio) == 400
            policy.configurar.assert_not_called()
        titular.return_value = False
        from django.core.exceptions import PermissionDenied
        with unittest.TestCase().assertRaises(PermissionDenied):
            enviar(data)
        policy.configurar.assert_not_called()
        titular.return_value = True
        assert enviar(data) == 302
        policy.configurar.assert_called_once_with(project, user='titular', ejecucion='e', revision=4, modo='manual', total=120)
        policy.configurar.side_effect = ValueError('revision')
        assert enviar(data) == 409
        req = RequestFactory().post('/', data)
        req.user = 'titular'
        assert portal.control_sesion(req, project.pk).status_code == 403

    from django.template.loader import get_template
    for template in ('fundadores', 'sesion_investigacion', 'turnos'):
        get_template(f'portal/{template}.html')

    launch = dict(intention_id='i', event_id='P1', target_version='V1', real_minutes='30', real_tokens='100',
                  real_margin='10', cost_consent='tokens-v2', session_budget='1', modo_turno='automatico')
    with patch.object(portal, '_owned', return_value=project), patch.object(solicitud_nan, 'modo_titular', return_value=True), patch.object(solicitud_nan, 'token_enabled', return_value=True), patch.object(portal.activacion_real, 'iniciar') as iniciar, patch.object(portal, 'reverse', return_value='/portal/'):
        req = RequestFactory().post('/', launch)
        req.user = 'titular'
        req._dont_enforce_csrf_checks = True
        assert portal.start_real(req, project.pk).status_code == 302
        assert iniciar.call_args.kwargs['modo_turno'] == 'automatico'

    from servidor.agentes import investigacion_real, politica_turno
    safe = dict(estado='bloqueada', agente='Nara', fase='criticar', motivo='entrada', entrada=32487,
                prevision=8000, margen=500, salida=200, privado='NO PUBLICAR')
    with patch.object(investigacion_real, 'diagnostico', create=True, return_value=safe), patch.object(politica_turno, 'vigente', return_value=None), patch.object(portal, 'get_language', return_value='en'):
        result = portal._turnos(project, 'titular', dict(ejecucion='e', agentes={'Nara': {}}))
        assert result['estado'] == 'Blocked' and result['prevision'] == 8000 and 'NO PUBLICAR' not in str(result)
        template = get_template('portal/turnos.html')
        for en, message in [(True, 'Switch to automatic mode or increase the manual total.'),
                            (False, 'Cambia al modo automático o aumenta el total manual.')]:
            html = template.render(dict(turnos=result, en=en))
            assert message in html and '8500' in html
        safe['margen'] = None
        safe['motivo'] = 'NO PUBLICAR'
        result = portal._turnos(project, 'titular', dict(ejecucion='e', agentes={'Nara': {}}))
        html = template.render(dict(turnos=result, en=True))
        assert '8500' not in html and 'Switch to automatic mode' not in html and 'NO PUBLICAR' not in html


if __name__ == '__main__':
    comprobar()
