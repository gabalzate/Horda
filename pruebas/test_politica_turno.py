"""La política de reserva no cambia la asignación ni el permiso original."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch
import subprocess
import sys
import unittest


class Politicas(unittest.TestCase):
    def test_actualizar_con_revision_y_sin_envios_pendientes(self):
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m', 'pruebas.test_politica_turno'], check=True)


def comprobar(case):
    from django.db import connection
    from servidor.agentes import politica_turno as policy, presupuesto_sesion as session
    from servidor.agentes.models import SessionBudget, FounderAttempt
    with connection.schema_editor() as editor:
        editor.create_model(SessionBudget)
    p, user = SimpleNamespace(pk='p'), SimpleNamespace(pk=1)
    execution = 'a'*32
    grant = SimpleNamespace(pk=execution)
    scope = dict(models={'Atlas': 'm', 'Nara': 'm'}, identities={'Atlas': 'a', 'Nara': 'n'},
                 individual={'a': 100000, 'n': 200000}, limits=dict(estimated_tokens=30240, margin=3360))
    def change(rev, mode, total=None):
        policy.configurar(p, user=user, ejecucion=execution, revision=rev, modo=mode, total=total)
    with (patch.object(session, '_bloqueo', return_value=nullcontext(p)), patch.object(session, '_titular'),
          patch.object(session, '_vigente', return_value=scope)):
        # El permiso real lleva los límites en la raíz, a diferencia del paso.
        limits = scope.pop('limits')
        scope.update(limits)
        for i, mode in enumerate(('manual', 'automatico'), 1):
            other = SimpleNamespace(pk=f'otro{i}')
            key = str(i) * 32
            with patch.object(session, '_bloqueo', return_value=nullcontext(other)):
                session.abrir(other, SimpleNamespace(pk=key), user=user, modo_turno=mode)
                case.assertEqual(policy.vigente(other.pk, key),
                                 dict(modo=mode, total=33600 if mode == 'manual' else None, revision=1))
        session.abrir(p, grant, user=user)
        case.assertIsNone(policy.vigente('p', execution))
        before = session.resumen(p, user=user)
        for mode, total in [('automatico', 50000), ('manual', None), ('manual', True), ('manual', 1), ('manual', 2**63), ('otro', None)]:
            with case.assertRaises(ValueError):
                change(1, mode, total)
        case.assertEqual(session.resumen(p, user=user), before)
        change(1, 'automatico')
        case.assertEqual(policy.vigente('p', execution), dict(modo='automatico', total=None, revision=2))
        with case.assertRaises(ValueError):
            change(1, 'manual', 50000)
        session.cambiar(p, user=user, ejecucion=execution, revision=2, accion='pausar')
        change(3, 'manual', 50000)
        case.assertEqual(policy.vigente('p', execution), dict(modo='manual', total=50000, revision=4))
        case.assertEqual(session.resumen(p, user=user), dict(before, revision=4, estado='pausada'))
        FounderAttempt.objects.create(project_id='p', execution_id=execution, permission_sequence=1)
        with case.assertRaises(ValueError):
            change(4, 'automatico')
        case.assertEqual(policy.vigente('p', execution), dict(modo='manual', total=50000, revision=4))
        case.assertEqual((scope['estimated_tokens'], scope['margin']), (30240, 3360))


if __name__ == '__main__':
    from pruebas.test_presupuesto_real import _libro_privado
    _libro_privado(comprobar)
