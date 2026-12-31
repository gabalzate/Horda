"""Acreditación del único relevo de convocatoria real en P1 (t1 → t2)."""
from datetime import datetime


def autorizado(grant):
    return (grant.get('question_id') == 'P1' and grant.get('cost_consent') == 'tokens-v2'
            and grant.get('retry_proposal') is True)


def acreditar(project, rows, grant, previous, *, book=None):
    """Bajo los bloqueos del fondo y proyecto; no reinterpretar una falta de acuse."""
    from . import fundadores, intentos
    from .models import FounderAttempt

    seq = grant['permission_sequence']
    old = previous.data
    if (not autorizado(grant) or project.root_id != previous.event_id
            or old['task_version'] != 't1' or previous.sequence >= seq
            or old['question_id'] != 'P1' or old['target_version'] != grant['target_version']
            or old['role'] != 'round_proposal' or old.get('previous_version') is not None
            or rows.filter(sequence__lt=seq, kind__in=('round.initial', 'planning.receipt', 'round.reveal')).exists()):
        raise PermissionError('Continuación sin acreditar')
    active = rows.get(kind='real.permit', sequence=seq, pk=grant['execution_id'])
    if (not autorizado(active.data) or active.actor_id != previous.actor_id
            or rows.filter(sequence__gt=seq, kind__in=('real.permit', 'real.revoke')).exists()):
        raise PermissionError('Permiso de continuación sustituido')
    stamp = datetime.fromisoformat(active.data['requested_at'])
    attempts = FounderAttempt.objects.filter(project_id=project.pk, event_id=project.root_id)
    prior = list(attempts.exclude(execution_id=grant['execution_id']))
    if not prior:
        raise PermissionError('Falta el intento anterior')
    book = book or fundadores._Book(None)
    historical_runs = {row['run_id'] for row in book.runs.values()
                       if row.get('project_id') == project.pk and (turn := row.get('turno'))
                       and turn.get('event_id') == previous.event_id and turn.get('execution_id') != grant['execution_id']}
    if historical_runs != {a.run_id for a in prior}:
        raise PermissionError('Historial de intentos incompleto')
    for attempt in prior:
        run = book.phase_run(attempt.run_id)
        turn = (run or {}).get('turno', {})
        if (turn.get('phase') != 'proponer' or not intentos._corresponde(attempt, run, turn)
                or attempt.target_version != grant['target_version'] or attempt.task_id != old['task_id']
                or attempt.task_version != 't1' or attempt.permission_sequence >= previous.sequence
                or not rows.filter(kind='real.permit', pk=attempt.execution_id, sequence=attempt.permission_sequence,
                                   actor_id=active.actor_id, data__cost_consent='tokens-v2').exists()
                or not rows.filter(kind='real.revoke', sequence__gt=previous.sequence, sequence__lt=seq,
                                   actor_id=active.actor_id, occurred_at__lt=stamp, data__execution_id=attempt.execution_id).exists()):
            raise PermissionError('Intento anterior sin acreditar')
        settled = book.settlement(attempt.run_id)
        if not settled:
            raise PermissionError('Falta la conciliación anterior')
        intentos._comprobar_conciliacion(attempt, run, settled, None)
    return frozenset(a.run_id for a in prior)
