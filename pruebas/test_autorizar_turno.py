import subprocess
import sys
import unittest


class Autorizacion(unittest.TestCase):
    def test_politica_no_sustituye_al_permiso(self):
        subprocess.run([sys.executable, '-B', '-W', 'error', '-c',
                        'from pruebas.test_presupuesto_real import _libro_privado; '
                        'from pruebas.test_autorizar_turno import comprobar; _libro_privado(comprobar)'], check=True)


def comprobar(case):
    from types import SimpleNamespace
    from unittest.mock import patch
    from servidor.agentes import politica_turno, presupuesto_real as fondo, investigacion_real as flujo

    grant = dict(project_id='p', execution_id='x', permission_sequence=1, event_id='e',
                 question_id='q', target_version='v', limits=dict(estimated_tokens=8, margin=2),
                 session_budget=True, cost_consent='tokens-v2')
    turn = dict(grant, cut=2, estimated_tokens=18, margin=2)
    step = SimpleNamespace(turn=turn.copy(), scope=grant, context={})
    with patch.object(politica_turno, 'vigente', return_value=dict(modo='manual', total=20, revision=2)) as vigente, patch.object(flujo, '_para_peticion', return_value=turn):
        case.assertEqual(fondo._vigencia_permiso(grant, turn, 1, 9, step=step), 9)
        with case.assertRaises(PermissionError):
            fondo._vigencia_permiso(grant, dict(turn, cut=3), 1, 9, step=step)
        with case.assertRaises(PermissionError):
            fondo._vigencia_permiso(dict(grant, margin=1), turn, 1, 9, step=step)
        vigente.return_value = None
        with case.assertRaises(PermissionError):
            fondo._vigencia_permiso(grant, turn, 1, 9, step=step)
        case.assertEqual(fondo._vigencia_permiso(grant, dict(turn, estimated_tokens=8), 1, 9), 9)
