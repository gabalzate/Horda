import subprocess
import sys
import unittest


class Presupuesto(unittest.TestCase):
    def test_ciclo_persistente(self):
        subprocess.run([sys.executable, '-B', '-W', 'error', '-c',
                        'from pruebas.test_presupuesto_real import _libro_privado; '
                        'from pruebas.test_presupuesto_sesion import ciclo; _libro_privado(ciclo)'], check=True)


def ciclo(case):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import patch
    from django.db import connection
    from servidor.agentes import presupuesto_sesion as s
    from importlib import import_module
    from servidor.agentes.models import FounderAttempt
    from django.db.migrations.state import ProjectState

    migration = import_module('servidor.agentes.migrations.0010_session_budget').Migration('0010_session_budget', 'agentes')
    with connection.schema_editor() as editor:
        state = migration.apply(ProjectState(), editor)
        policies = import_module('servidor.agentes.migrations.0011_turn_policies')
        policies.Migration('0011_turn_policies', 'agentes').apply(state, editor)
    p = SimpleNamespace(pk='P')
    x = 'a' * 32
    user = SimpleNamespace(pk=1)
    scope = dict(execution_id=x, models={'Atlas': 'm', 'Nara': 'm'}, individual={'a': 12, 'n': 7},
                 identities={'Atlas': 'a', 'Nara': 'n'}, session_budget=True, cost_consent='tokens-v2')
    grant = SimpleNamespace(pk=x)
    with patch.object(s, '_bloqueo', return_value=nullcontext(p)), patch.object(s, '_titular'), patch.object(s, '_vigente', return_value=scope), patch.object(s, '_cargos', return_value=(2, 3, 0)):
        s.abrir(p, grant, user=user)
        def cambio(revision, accion, **kw):
            s.cambiar(p, user=user, ejecucion=x, revision=revision, accion=accion, **kw)
        cambio(1, 'pausar')
        case.assertEqual(s.resumen(p, user=user)['estado'], 'pausada')
        cambio(2, 'reanudar')
        with case.assertRaises(ValueError):
            cambio(3, 'ajustar', nombre='Atlas', tokens=-1)
        cambio(3, 'ajustar', nombre='Atlas', tokens=6)
        case.assertEqual(s.resumen(p, user=user)['agentes']['Atlas'], dict(modelo='m', estado='activo', asignado=6, consumido=2, reservado=3, disponible=1))
        case.assertEqual(s.resumen(p, user=user)['agentes']['Nara']['asignado'], 7)
        s.abrir(p, grant, user=user)
        with case.assertRaises(ValueError):
            cambio(3, 'ajustar', nombre='Atlas', tokens=12)
        with patch.object(s, 'get_user_model'):
            case.assertEqual(s.habilitados('P', x), ('Atlas', 'Nara'))
            case.assertEqual(s.habilitados('P', x, minimo=2), ('Nara',))
            s.exigir('P', x, 'a', 1)
            with case.assertRaises(PermissionError):
                s.exigir('P', x, 'a', 2)
            with patch.object(s, '_cargos', return_value=(2, 3, 3)):
                s.exigir('P', x, 'a', 4, run_id='propia')
            cambio(4, 'retirar', nombre='Atlas')
            case.assertEqual(s.habilitados('P', x), ('Nara',))
            cambio(5, 'incorporar', nombre='Atlas')
            with case.assertRaises(ValueError):
                cambio(6, 'incorporar', nombre='Iris')
            case.assertEqual(s.resumen(p, user=user)['agentes']['Atlas']['disponible'], 1)

    for rid, execution, owner in [('hecho', x, 'a'), ('pendiente', x, 'a'), ('otra', 'b'*32, 'a')]:
        FounderAttempt.objects.create(project_id=p.pk, event_id=rid, target_version='V1', task_id=rid,
            task_version='v1', request_id=rid, holder_id=owner, run_id=rid, reservation_id=rid,
            session_id=rid, execution_id=execution, permission_sequence=1)
    book = SimpleNamespace(runs={'pendiente': {'reserved_tokens': 3}},
                           _checked_phase=lambda rid: (True, {'tokens': 2} if rid == 'hecho' else None, True))
    with patch.object(s, '_bloqueo', return_value=nullcontext(p)), patch.object(s, '_titular'), patch.object(s, '_vigente', return_value=scope), patch.object(s, 'get_user_model'), patch.object(s.fundadores, '_Book', return_value=book):
        s.exigir('P', x, 'a', 4, run_id='pendiente')
        with case.assertRaises(PermissionError):
            s.exigir('P', x, 'a', 4, run_id='otra')
        case.assertEqual(s.resumen(p, user=user)['agentes']['Nara']['disponible'], 7)
        from servidor.administracion import activacion_real as real
        from django.db import transaction
        p.root_id = 'raiz'
        grant.data = scope
        with (transaction.atomic(), patch.object(real, '_proyecto', return_value=p),
              patch.object(real, 'require_owner', return_value='admin-1'),
              patch.object(real, 'timeline') as events, patch.object(real, '_revocado', return_value=False),
              patch.object(real, '_acuse', return_value={}), patch.object(real, 'append') as append):
            events.return_value.filter.return_value.first.return_value = grant
            cambio(6, 'ajustar', nombre='Atlas', tokens=1)
            case.assertEqual(s.resumen(p, user=user)['agentes']['Atlas'], dict(modelo='m', estado='activo', asignado=1, consumido=2, reservado=3, disponible=0))
            case.assertEqual(s.habilitados('P', x), ('Nara',))
            cambio(7, 'finalizar')
            append.assert_called_once()
            case.assertEqual(append.call_args.kwargs['kind'], real.REVOKE)
            case.assertEqual(s.resumen(p, user=user)['revision'], 8)
        case.assertEqual(s.resumen(p, user=user)['estado'], 'finalizada')
        case.assertEqual(s.habilitados('P', x), ())
