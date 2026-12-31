import unittest

from servidor.agentes import continuacion_real as turnos


class Turnos(unittest.TestCase):
    def test_rotacion_sin_duplicar_ni_usar_pausados(self):
        perfiles = tuple((n, 'modelo') for n in 'abcde')
        pendientes = turnos.pendientes(perfiles, [('c', 12)], {'b', 'c', 'd'}, 'b')
        self.assertEqual(pendientes, [('d', 'modelo'), ('b', 'modelo')])
        self.assertEqual(turnos.pendientes(perfiles, [('c', 12)], {'c'}, None), [])

    def test_critico_debe_tener_original_y_conservar_su_identidad_tras_pausa(self):
        perfiles = tuple((n, 'modelo') for n in 'abcde')
        originales = [('a', 10), ('d', 12), ('e', 14)]
        self.assertEqual(turnos.critico(perfiles, originales, {'b', 'e'}, []), perfiles[4])
        self.assertEqual(turnos.critico(perfiles, originales, {'b'}, [{'actor': 'd'}]), perfiles[3])
        self.assertIsNone(turnos.critico(perfiles, originales, {'b'}, []))
        with self.assertRaises(PermissionError):
            turnos.critico(perfiles, originales, {'b'}, [{'actor': 'b'}])

    def test_ronda_con_cinco_perfiles(self):
        import subprocess
        import sys
        subprocess.run([sys.executable, '-B', '-W', 'error', '-c',
                        'from pruebas.test_turnos_multiagente import escenario; escenario()'], check=True)

    def test_relevo_anterior(self):
        self.assertEqual(turnos.siguiente((('a', 'm'), ('b', 'm')), [], 'a'), ('b', 'm'))


def escenario():
    from contextlib import ExitStack
    from types import SimpleNamespace
    from unittest.mock import Mock, patch
    from django.conf import settings
    settings.configure(INSTALLED_APPS=['django.contrib.contenttypes', 'django.contrib.auth', 'servidor.telemetria',
                                       'servidor.administracion', 'servidor.investigacion', 'servidor.agentes'],
                       DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}})
    import django
    django.setup()
    from servidor import agentes
    from servidor.agentes import investigacion_real as real, models
    nombres = ('Atlas', 'Nara', 'Vega', 'Lira', 'Iris')
    pair = tuple((str(i), 'modelo') for i in range(5))
    ids = dict(zip(nombres, (p[0] for p in pair)))
    scope = dict(session_budget=True, identities=ids, project_id='p', execution_id='x', permission_sequence=1,
                 task_id='t', task_version='t1', target_version='V1', question_id='P1', event_id='e',
                 limits={'estimated_tokens': 20, 'margin': 2})
    graph = SimpleNamespace(project_id='p', cut=20)
    rows = Mock()
    rows.filter.return_value.exists.return_value = False
    with ExitStack() as stack:
        def stub(obj, key, **kwargs):
            return stack.enter_context(patch.object(obj, key, **kwargs))
        budget = stub(agentes, 'presupuesto_sesion', create=True)
        budget.habilitados.return_value = ('Atlas', 'Vega', 'Iris')
        attempts = stub(models.FounderAttempt, 'objects')
        attempts.filter.return_value.exists.return_value = False
        attempts.filter.return_value.order_by.return_value.first.return_value = None
        stub(real.ejecucion, '_round', return_value=(None, rows, None))
        stub(real.planificacion, '_public_version', return_value={})
        originales = [('0', 2), ('2', 6)]
        stub(real, '_originales', return_value=originales)
        context = stub(real.motor, 'contexto_real', return_value={})
        def paso():
            return real._ronda(graph, {'event_id': 'e'}, scope, pair)
        assert paso().turn['agent_id'] == '4'
        budget.habilitados.assert_called_once_with('p', 'x', minimo=22)
        context.assert_called_once_with({}, cut=20, session_budget=True)
        originales.append(('4', 12))
        assert paso()['state'] == 'revealed'
        rows.filter.return_value.exists.return_value = True
        debate = dict(proposals=[dict(actor=a, sequence=s) for a, s in originales], comments=[])
        stub(real.rondas, 'public_round', return_value=debate)
        assert paso().turn['phase'] == 'criticar' and paso().turn['agent_id'] == '2'
        debate['comments'].append(dict(actor='2', target=12, sequence=19))
        budget.habilitados.return_value = ('Iris',)
        stub(real, '_acuse', return_value=None)
        assert paso().turn['phase'] == 'decidir' and paso().turn['agent_id'] == '4'
        attempts.filter.return_value.exists.return_value = True
        assert paso()['state'] == 'waiting'

        # Dos reclamos sucesivos adquirirían cortes distintos; los asientos
        # del segundo invalidan la relectura del primero antes del depósito.
        stub(real, '_titular')
        actual = stub(real, 'snapshot', return_value=SimpleNamespace(cut=24))
        timeline = stub(real, 'timeline')
        primero = real._Paso(scope, pair, real._turno(scope, pair[0], 'proponer', 20), {})
        with unittest.TestCase().assertRaisesRegex(PermissionError, 'Cambió el corte durante la llamada'):
            real._releer(SimpleNamespace(pk='p'), None, None, primero, 'reserva-a', {'slot_id': 'slot_1'})
        actual.assert_called_once_with('p')
        timeline.assert_not_called()
