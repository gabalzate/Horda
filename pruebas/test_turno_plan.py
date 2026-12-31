"""Contrato del ejecutor privado con modelos compartidos."""
import subprocess
import sys
import unittest
from unittest.mock import patch

from servidor.agentes import conexion_real as real


class PlanTests(unittest.TestCase):
    models = dict(Atlas='qwen4-max', Nara='qwen4-max')

    def test_esfuerzo_en_peticion_validada(self):
        subprocess.run([sys.executable, '-B', '-m', __name__], check=True, timeout=20)

    def test_presencia_compartida(self):
        ids = dict(Atlas='primero', Nara='segundo')
        cards = [dict(name=n, model=m, agent_id=ids[n], expires_at=10) for n, m in self.models.items()]
        self.assertTrue(real.estado_presencia(cards, ids, models=self.models, now=1)['ready'])
        cards[0]['agent_id'] = ids['Nara']
        self.assertFalse(real.estado_presencia(cards, ids, models=self.models, now=1)['ready'])

    def test_una_version_por_modelo(self):
        answers = ['1', '2', '100', '10', '5', '5', 'v1', 'SIN RECARGAS', 'ACREDITAR']
        with patch.object(real, '_pedir_instante', side_effect=[1, 2]), patch('builtins.input', side_effect=answers[2:]):
            self.assertEqual(real._pedir_fondo(self.models)['versions'], {'qwen4-max': 'v1'})


if __name__ == '__main__':
    import django
    from django.conf import settings
    settings.configure(INSTALLED_APPS=['django.contrib.auth', 'django.contrib.contenttypes',
                       'servidor.agentes', 'servidor.administracion', 'servidor.telemetria', 'servidor.investigacion'])
    django.setup()
    from servidor.agentes import investigacion_real, turno_fundador
    from servidor.investigacion import deliberacion

    case = unittest.TestCase()
    model = 'qwen4-max'
    scope = dict(identities=dict(Atlas='uno', Nara='dos'), models=PlanTests.models,
                 founder_plan=dict(Atlas=dict(model=model, effort='high'), Nara=dict(model=model)))
    turn = dict(agent_id='uno', model=model, phase='proponer', estimated_tokens=1000, request_id='local')
    with patch.object(deliberacion, 'proponer', return_value=[dict(role='user', content='Local')]):
        def request():
            return turno_fundador.peticion_real(investigacion_real._para_peticion(scope, turn), {})

        case.assertEqual(request()['effort'], 'high')
        turn['agent_id'] = 'dos'
        case.assertNotIn('effort', request())
        scope['founder_plan']['Nara']['effort'] = False
        with case.assertRaises(ValueError):
            request()
        scope['identities']['Atlas'] = 'dos'
        with case.assertRaises(PermissionError):
            request()
