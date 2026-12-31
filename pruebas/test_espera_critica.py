"""Un corte más reciente no convierte una crítica conciliada en trabajo nuevo."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch
import subprocess
import sys
import unittest


class Espera(unittest.TestCase):
    def test_espera_antes_de_preparar_el_envio(self):
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m', 'pruebas.test_espera_critica'], check=True)


def comprobar(c):
    from django.utils import timezone
    from servidor.agentes import investigacion_real as flujo
    from servidor.agentes.models import FounderAttempt
    scope = dict(project_id='p', event_id='e', question_id='P1', target_version='v', execution_id='a'*32,
                 permission_sequence=1, limits=dict(estimated_tokens=12000, margin=1000),
                 session_budget=True, cost_consent='tokens-v2')
    turn = flujo._turno_base(scope, ('n', 'm'), 'criticar', 12)
    FounderAttempt.objects.create(project_id='p', event_id='e', execution_id=scope['execution_id'],
        permission_sequence=1, target_version='v', holder_id='n', task_version='criticar', run_id=turn['run_id'],
        request_id=turn['request_id'], state='completado', reconciled_at=timezone.now())
    step = flujo._Paso(scope, (), dict(turn, cut=190), {})
    with (patch.object(flujo, '_titular'), patch.object(flujo, '_bloquear', return_value=nullcontext(SimpleNamespace(pk='p'))),
          patch.object(flujo, 'snapshot'), patch.object(flujo, '_elegir', return_value=step),
          patch.object(flujo.turno_fundador, 'comprobar_transporte', side_effect=AssertionError('Se preparó el envío')) as dispatch):
        result = flujo.paso('p', user=Mock(), transporte=Mock())
        c.assertEqual(result['state'], 'waiting')
        dispatch.assert_not_called()
        c.assertEqual(FounderAttempt.objects.count(), 1)


if __name__ == '__main__':
    from pruebas.test_presupuesto_real import _libro_privado
    _libro_privado(comprobar)
