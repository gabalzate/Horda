"""Acreditación del único relevo de convocatoria real en P1 (t1 → t2)."""
from datetime import datetime


def pendientes(perfiles, originales, disponibles, ultimo):
    autores = dict(originales)
    candidatos = [p for p in perfiles if p[0] in disponibles and p[0] not in autores]
    return sorted(candidatos, key=lambda p: p[0] == ultimo)


def critico(perfiles, originales, disponibles, comentarios):
    """Elegir entre autores; un acuse previo fija el rol incluso tras una pausa."""
    autores = dict(originales)
    candidatos = (p for p in (*perfiles[1:], perfiles[0]) if p[0] in autores)
    if not comentarios:
        return next((p for p in candidatos if p[0] in disponibles), None)
    if len(comentarios) == 1:
        perfil = next((p for p in candidatos if p[0] == comentarios[0]['actor']), None)
        if perfil:
            return perfil
    raise PermissionError('Crítica sin autor único acreditado.')


def siguiente(pair, originals, last):
    eligible = [profile for profile in pair if profile[0] not in dict(originals)]
    return next((profile for profile in eligible if profile[0] != last), eligible[0])


def correccion(entries):
    if not entries or not entries[-1]:
        return ''
    repeated = len(entries) > 1 and all(entries[-1].get(k) == entries[-2].get(k) for k in ('stage', 'code'))
    stage = entries[-1].get('stage')
    if stage in ('transporte', 'reserva', 'vigencia', 'relectura', 'deposito', 'acuse'):
        return ''
    if entries[-1].get('code') in ('truncada', 'incompleta'):
        note = 'Devuelve un objeto JSON completo y más breve, sin omitir campos obligatorios.'
    elif stage in ('adaptador', 'parse'):
        note = 'Devuelve un único objeto JSON válido, sin Markdown ni texto adicional.'
    else:
        note = 'Comprueba los campos obligatorios, sus tipos y las referencias; devuelve únicamente el JSON solicitado.'
    return ('El rechazo se repite. ' if repeated else '') + note


def automatica(grant):
    return (grant.get('question_id') == 'P1' and grant.get('cost_consent') == 'tokens-v2'
            and grant.get('auto_retry') is True)


def historial(project, rows, grant, offer, *, book=None, anteriores=False):
    """Contrastar las reservas con el libro antes de sustituir su versión."""
    from . import fundadores, intentos, planificacion
    from .models import FounderAttempt

    seq = grant['permission_sequence']
    active = rows.get(kind='real.permit', sequence=seq, pk=grant['execution_id'])
    if (not automatica(grant) or not automatica(active.data) or project.root_id != offer.event_id
            or offer.actor_id != active.actor_id or offer.data['question_id'] != 'P1'
            or offer.data['target_version'] != grant['target_version'] or offer.data['role'] != 'round_proposal'
            or rows.filter(sequence__gt=seq, kind__in=('real.permit', 'real.revoke')).exists()
            or not planificacion.receipts_match(rows)):
        raise PermissionError('Continuación automática sin acreditar')
    stamp = datetime.fromisoformat(active.data['requested_at'])
    for old in rows.filter(kind='real.permit', sequence__lt=seq):
        if (old.actor_id != active.actor_id or not rows.filter(
                kind='real.revoke', actor_id=active.actor_id, sequence__gt=old.sequence, sequence__lt=seq,
                occurred_at__lt=stamp, data__execution_id=old.pk.hex).exists()):
            raise PermissionError('Permiso histórico sin revocación acreditada')
    book = book or fundadores._Book(None)
    attempts = FounderAttempt.objects.filter(project_id=project.pk, event_id=offer.event_id).defer('response').order_by('pk')
    runs = {r['run_id'] for r in book.runs.values() if r.get('project_id') == project.pk
            and (t := r.get('turno')) and t.get('event_id') == offer.event_id and t.get('phase') == 'proponer'}
    attempts = [a for a in attempts if a.task_id]
    if any(a.execution_id != grant['execution_id'] for a in attempts) and not autorizado(active.data):
        raise PermissionError('Falta confirmar la continuación histórica')
    if runs != {a.run_id for a in attempts}:
        raise PermissionError('Historial de intentos incompleto')
    checked = []
    for a in attempts:
        if anteriores and a.execution_id == grant['execution_id'] and a.task_version == offer.data['task_version']:
            continue
        run = book.phase_run(a.run_id)
        publication = rows.filter(kind='market.publish', data__task_id=a.task_id, data__task_version=a.task_version,
                                  data__planning_start=offer.data['planning_start'], sequence__lte=offer.sequence).first()
        if (not publication or publication.data.get('retry_permission', a.permission_sequence) != a.permission_sequence
                or not run or publication.sequence > run['turno']['cut'] or a.permission_sequence > run['turno']['cut']
                or a.receipt is not None and not rows.filter(kind='planning.receipt', actor_id=a.holder_id,
                                                             data__request_id=a.request_id).exists() or not intentos._corresponde(a, run, run['turno']) or a.task_id != offer.data['task_id']
                or a.target_version != grant['target_version'] or not rows.filter(kind='real.permit',
                    pk=a.execution_id, sequence=a.permission_sequence, data__cost_consent='tokens-v2').exists()):
            raise PermissionError('Intento anterior sin acreditar')
        settled = book.settlement(a.run_id)
        if not settled:
            raise PermissionError('Falta la conciliación anterior')
        intentos._comprobar_conciliacion(a, run, settled, None)
        checked.append(a)
    return checked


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
