"""Historial de ajustes del titular. Una lista vacía conserva el permiso original."""
from . import presupuesto_sesion as sesion
from .models import FounderAttempt, SessionBudget


def politica(modo, total, revision):
    if (type(revision) is not int or revision < 1 or modo not in ('manual', 'automatico')
            or (modo == 'manual' and (type(total) is not int or not 2 <= total < 2**63))
            or (modo == 'automatico' and total is not None)):
        raise ValueError('Configuración de turno no válida')
    return dict(modo=modo, total=total, revision=revision)


def _ultima(row):
    anterior = 0
    actual = None
    if type(row.turn_policies) is not list:
        raise PermissionError('Historial de turnos no válido')
    for cambio in row.turn_policies:
        if type(cambio) is not dict or cambio.keys() != {'modo', 'total', 'revision'}:
            raise PermissionError('Ajuste de turno no válido')
        actual = politica(**cambio)
        if not anterior < actual['revision'] <= row.revision:
            raise PermissionError('Revisión de turno no válida')
        anterior = actual['revision']
    return actual


def vigente(project_id, execution_id):
    row = SessionBudget.objects.filter(project_id=project_id, execution=execution_id).first()
    return _ultima(row) if row else None


def configurar(project, *, user, ejecucion, revision, modo, total=None):
    with sesion._bloqueo(project.pk) as p:
        sesion._titular(p, user)
        row = SessionBudget.objects.filter(project_id=p.pk, owner_id=user.pk, execution=ejecucion).first()
        if (not row or type(revision) is not int or row.revision != revision
                or sesion._ciclo(row) not in ('activa', 'pausada')):
            raise ValueError('Revisión de sesión no válida')
        sesion._vigente(p, user, ejecucion)
        _ultima(row)
        # El mismo bloqueo protege la reserva. No reinterpretar un turno
        # enviado o incierto ni sustituir su previsión en la relectura.
        if FounderAttempt.objects.filter(project_id=p.pk, execution_id=ejecucion, reconciled_at=None).exists():
            raise ValueError('Hay un turno pendiente de conciliación')
        row.revision += 1
        row.turn_policies.append(politica(modo, total, row.revision))
        row.save(update_fields=['revision', 'turn_policies'])
