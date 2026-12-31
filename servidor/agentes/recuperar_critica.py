"""Una única autorización explícita, vinculada al intento original conciliado."""
from hashlib import sha256

from django.contrib.auth import get_user_model
from django.core.exceptions import MultipleObjectsReturned, ObjectDoesNotExist, PermissionDenied
from servidor.investigacion.acciones import editing, timeline
from . import fundadores, intentos, investigacion_real as flujo, presupuesto_sesion as sesion
from .contrato import Rejected
from .models import FounderAttempt, SessionBudget

PREFIJO = 'real-recuperar-'


def _reintento(turn, pk):
    key = sha256(f"criticar:{pk}:{turn['request_id']}".encode()).hexdigest()
    return dict(turn, request_id=PREFIJO + key, run_id=key[:32])


def turno(turn):
    row = SessionBudget.objects.filter(project_id=turn['project_id'], execution=turn['execution_id']).first()
    if row and row.critique_retry_attempt and FounderAttempt.objects.filter(
            pk=row.critique_retry_attempt, request_id=turn['request_id']).exists():
        return _reintento(turn, row.critique_retry_attempt)
    return turn


def _original(p, row, user, book):
    sesion._vigente(p, user, row.execution)
    rows = timeline(p.pk, event_id=p.root_id)
    attempts = FounderAttempt.objects.filter(project_id=p.pk, execution_id=row.execution)
    if (attempts.filter(reconciled_at=None).exists() or rows.filter(kind__in=(
            'planning.action', 'round.comment', 'tree.decision')).exists()):
        raise ValueError('La ronda no admite recuperación')
    step = flujo._elegir(p, flujo.snapshot(p.pk), user)
    if not isinstance(step, flujo._Paso):
        raise ValueError('Sin turno de crítica')
    t = step.turn
    if (t['phase'] != 'criticar' or t['question_id'] != 'P1' or t['event_id'] != p.root_id
            or t['execution_id'] != row.execution):
        raise ValueError('El turno no corresponde a la sesión')
    a = attempts.get(event_id=p.root_id, task_version='criticar', task_id='')
    original = flujo._turno_base(step.scope, (t['agent_id'], t['model']), 'criticar', t['cut'])
    run = book.phase_run(a.run_id)
    settled = book.settlement(a.run_id)
    if (not run or not settled or a.receipt is not None or a.request_id != original['request_id']
            or any(run['turno'].get(k) != v for k, v in original.items()
                   if k not in ('cut', 'estimated_tokens', 'margin'))
            or not intentos._corresponde(a, run, run['turno'])):
        raise ValueError('Falta acreditar el intento de crítica')
    intentos._comprobar_conciliacion(a, run, settled, None)
    return a, step, settled['tokens']


def _candidato(p, row, user):
    a, step, tokens = _original(p, row, user, fundadores._Book(None))
    name = next(n for n, uid in step.scope['identities'].items() if uid == a.holder_id)
    return dict(ejecucion=row.execution, revision=row.revision, intento=a.pk, agente=name, consumido=tokens)


def _leer(p, user):
    sesion._titular(p, user)
    row = SessionBudget.objects.filter(project_id=p.pk, owner_id=user.pk).last()
    if row and row.critique_retry_attempt is None and sesion._ciclo(row) == 'activa':
        return row, _candidato(p, row, user)
    raise ValueError('No hay recuperación disponible')


def oferta(project, *, user):
    try:
        with sesion._bloqueo(project.pk) as p:
            return _leer(p, user)[1]
    except (ValueError, PermissionError, PermissionDenied, ObjectDoesNotExist, MultipleObjectsReturned, Rejected):
        return None


def autorizar(project, *, user, ejecucion, revision, intento):
    with sesion._bloqueo(project.pk) as p:
        try:
            row, offer = _leer(p, user)
        except (ObjectDoesNotExist, MultipleObjectsReturned, PermissionDenied, Rejected) as error:
            raise PermissionError('Crítica no acreditada') from error
        if (type(revision) is not int or type(intento) is not int or revision != row.revision
                or ejecucion != row.execution or intento != offer['intento']):
            raise ValueError('Oferta de recuperación no vigente')
        row.critique_retry_attempt = intento
        row.revision += 1
        row.save(update_fields=['revision', 'critique_retry_attempt'])


def sustituido(book, t):
    with editing(t['project_id']) as p:
        row = SessionBudget.objects.filter(project_id=p.pk, execution=t['execution_id']).first()
        if not row or not row.critique_retry_attempt or sesion._ciclo(row) != 'activa':
            raise PermissionError('Crítica no autorizada')
        user = get_user_model().objects.get(pk=row.owner_id)
        sesion._titular(p, user)
        a, step, _ = _original(p, row, user, book)
        if row.critique_retry_attempt != a.pk or step.turn != t:
            raise PermissionError('Reserva de crítica ajena a la autorización')
        return frozenset({a.run_id})
