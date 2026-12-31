import subprocess
import sys
import unittest


class Saldo(unittest.TestCase):
    def test_seleccion_sin_cobro(self):
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m', 'pruebas.test_saldo_adaptativo'], check=True)


def escenario():
    from contextlib import ExitStack
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from types import SimpleNamespace
    from unittest.mock import Mock, patch
    from pruebas.test_portal_investigacion import _configurar
    with TemporaryDirectory() as tmp, ExitStack() as stack:
        _configurar(Path(tmp))
        from servidor.agentes import investigacion_real as ir, presupuesto_sesion as saldo, models, dimensionamiento
        def stub(obj, key, **kwargs):
            return stack.enter_context(patch.object(obj, key, **kwargs))
        p = SimpleNamespace(pk='p', settings_snapshot={'deliberation': {'participation_threshold': 0}})
        graph = SimpleNamespace(project_id='p', cut=10)
        pair = (('a', 'm'), ('b', 'm'))
        scope = dict(session_budget=True, identities={'Atlas': 'a', 'Nara': 'b'}, project_id='p', execution_id='x',
                     permission_sequence=1, task_id='t', task_version='t1', target_version='V1', question_id='P1',
                     event_id='e', limits={'estimated_tokens': 20, 'margin': 2})
        rows = Mock()
        rows.filter.return_value.exists.return_value = False
        attempts = stub(models.FounderAttempt, 'objects').filter.return_value
        attempts.exists.return_value = False
        attempts.order_by.return_value.first.return_value = None
        stub(ir, '_recorrer', return_value=[ir._Rama(dict(event_id='e', decision=None), scope, pair, 0)])
        stub(ir, 'project_state', return_value='active')
        stub(ir, 'availability')
        stub(ir, 'timeline')
        stub(ir.ejecucion, '_round', return_value=(None, rows, None))
        stub(ir.planificacion, '_public_version', return_value={})
        stub(ir, '_originales', return_value=[])
        stub(ir.motor, 'contexto_real', return_value={})
        stub(ir, '_politica', return_value=dict(modo='automatico', total=None))
        stub(dimensionamiento, 'entrada', return_value=4)
        fondos = {'Atlas': 4509, 'Nara': 4510}
        stub(saldo, 'habilitados', side_effect=lambda p, e, minimo: [n for n in fondos if fondos[n] >= minimo])
        from servidor.agentes import presupuesto_real
        reserva = stub(presupuesto_real, '_reservar')
        cargo = stub(presupuesto_real, '_conciliar')
        check = unittest.TestCase()
        check.assertEqual(ir._elegir(p, graph, None).turn['agent_id'], 'b')
        fondos['Nara'] -= 1
        check.assertEqual(ir._elegir(p, graph, None), dict(state='waiting', reason='Sin participantes habilitados.'))
        reserva.assert_not_called()
        cargo.assert_not_called()


if __name__ == '__main__':
    escenario()
