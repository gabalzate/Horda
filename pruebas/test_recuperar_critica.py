"""La autorización consume una revisión, no abre un permiso."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch
import subprocess
import sys
import unittest


class Recuperacion(unittest.TestCase):
    def test_una_autorizacion(self):
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m', 'pruebas.test_recuperar_critica'], check=True)


def comprobar(case):
    from django.db import connection
    from servidor.agentes import recuperar_critica as rc
    from django.utils import timezone
    from servidor.agentes.models import FounderAttempt, SessionBudget
    with connection.schema_editor() as editor:
        editor.create_model(SessionBudget)
    p, u = SimpleNamespace(pk='p', root_id='e'), SimpleNamespace(pk=1)
    row = SessionBudget.objects.create(project_id='p', execution='a'*32, owner_id=1, agents={}, movements=[])
    expected = dict(ejecucion=row.execution, intento=48, agente='Nara', revision=row.revision, consumido=10638)
    scope = dict(project_id='p', event_id='e', question_id='P1', target_version='v', execution_id=row.execution,
                 permission_sequence=1, limits=dict(estimated_tokens=12000, margin=1000), identities={'Nara': 'n'},
                 session_budget=True, cost_consent='tokens-v2')
    def step(*_):
        return rc.flujo._Paso(scope, (), rc.flujo._turno(scope, ('n', 'm'), 'criticar', 12), {})
    original = step().turn
    counts = dict(input=10000, output=638, cache=0)
    usage = dict(source='adapter', state='measured', **{k+'_tokens': v for k, v in counts.items()})
    a = FounderAttempt.objects.create(pk=48, project_id='p', event_id='e', execution_id=row.execution,
        permission_sequence=1, target_version='v', holder_id='n', task_version='criticar', run_id=original['run_id'],
        request_id=original['request_id'], state='completado', usage=usage, reconciled_at=timezone.now())
    run = dict(project_id='p', agent_id='n', session_id='', reservation_id='', run_id=a.run_id, turno=original,
               period_start=1, at=2, price=dict(version='ensayo', input=0, cache=0, output=0))
    settled = dict(rc.fundadores._settlement_data(run, counts), at=3)
    rows, book = Mock(), Mock()
    rows.filter.return_value.exists.return_value = False
    book.phase_run.return_value, book.settlement.return_value = run, settled
    with (patch.object(rc.sesion, '_bloqueo', return_value=nullcontext(p)), patch.object(rc.sesion, '_titular'),
          patch.object(rc.sesion, '_ciclo', return_value='activa'), patch.object(rc.sesion, '_vigente'),
          patch.object(rc, 'timeline', return_value=rows), patch.object(rc.flujo, 'snapshot'),
          patch.object(rc.flujo, '_elegir', side_effect=step), patch.object(rc.fundadores, '_Book', return_value=book)):
        rows.filter.return_value.exists.return_value = True
        case.assertIsNone(rc.oferta(p, user=u))
        rows.filter.return_value.exists.return_value = False
        book.settlement.return_value = dict(settled, tokens=3)
        case.assertIsNone(rc.oferta(p, user=u))
        book.settlement.return_value = settled
        case.assertEqual(rc.oferta(p, user=u), expected)
        args = {k: expected[k] for k in ('ejecucion', 'revision', 'intento')}
        for bad in (dict(intento=47), dict(revision=False), dict(ejecucion='x')):
            with case.assertRaises(ValueError):
                rc.autorizar(p, user=u, **(args | bad))
            case.assertEqual(rc.oferta(p, user=u), expected)
        rc.autorizar(p, user=u, **args)
        case.assertIsNone(rc.oferta(p, user=u))
        with case.assertRaises(ValueError):
            rc.autorizar(p, user=u, **args)
        retry = step().turn
        case.assertNotEqual(retry['request_id'], original['request_id'])
        case.assertNotEqual(retry['run_id'], original['run_id'])
        case.assertEqual(retry['phase'], 'criticar')
        with (patch.object(rc, 'editing', return_value=nullcontext(p)), patch.object(rc, 'get_user_model') as users):
            users.return_value.objects.get.return_value = u
            case.assertEqual(rc.sustituido(book, retry), {a.run_id})
            with case.assertRaises(PermissionError):
                rc.sustituido(book, dict(retry, run_id='forjado'))
        row.refresh_from_db()
        case.assertEqual(row.revision, expected['revision'] + 1)


if __name__ == '__main__':
    from pruebas.test_presupuesto_real import _libro_privado
    _libro_privado(comprobar)
