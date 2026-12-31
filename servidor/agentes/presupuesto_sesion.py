"""Asignaciones por permiso; nunca se repone el saldo al leer el libro."""
from contextlib import contextmanager
from uuid import UUID

from django.contrib.auth import get_user_model
from django.db import transaction

from servidor.investigacion.acciones import editing, timeline
from . import fundadores
from .models import FounderAttempt, FounderFund, SessionBudget
from .presupuesto_real import _titular
from .sesion_investigacion import reconstruir


@contextmanager
def _bloqueo(pid):
    with transaction.atomic():
        FounderFund.objects.select_for_update().get(pk=1)
        with editing(pid) as p:
            yield p


def _vigente(p, user, x):
    from servidor.administracion.activacion_real import permiso
    scope = permiso(p.pk, p.root_id, user=user)
    if not scope or scope['execution_id'] != x or scope.get('session_budget') is not True or scope.get('cost_consent') != 'tokens-v2':
        raise PermissionError('Falta el permiso de sesión vigente')
    from time import time
    from servidor.administracion.models import WebLaunchRequest
    from .prueba_tokens import fecha_lista
    stamp = fecha_lista(scope, user, int(time()), bloquear=True)
    if (stamp is None or stamp.isoformat() != scope.get('requested_at') or not
            WebLaunchRequest.objects.filter(owner=user, project=p, requested_at=stamp,
                                            session_budget=True).exists()):
        raise PermissionError('Falta la solicitud de presupuesto vinculada')
    return scope


def _ciclo(row, accion=None):
    campos = dict(proyecto=row.project_id, titular=str(row.owner_id))
    if accion:
        row.movements.append(dict(**campos, ejecucion=row.execution, revision=len(row.movements)+1, accion=accion))
    return reconstruir(row.movements, **campos).estado


def abrir(project, grant, *, user, modo_turno=None):
    with _bloqueo(project.pk) as p:
        _titular(p, user)
        x = grant.pk.hex if isinstance(grant.pk, UUID) else grant.pk
        scope = _vigente(p, user, x)
        rows = SessionBudget.objects.filter(project_id=p.pk)
        if rows.filter(execution=x, owner_id=user.pk).exists():
            return
        anterior = rows.last()
        if anterior and _ciclo(anterior) in ('activa', 'pausada'):
            raise PermissionError('La sesión anterior sigue abierta')
        agents = {}
        for name, model in scope['models'].items():
            uid = scope['identities'][name]
            limit = scope['individual'][uid]
            if type(limit) is not int or limit <= 0 or any(v['uid'] == uid for v in agents.values()):
                raise PermissionError('Asignación no acreditada')
            agents[name] = dict(uid=uid, modelo=model, asignado=limit, estado='activo')
        row = SessionBudget(project_id=p.pk, execution=x, owner_id=user.pk, agents=agents, movements=[])
        if modo_turno is not None:
            from .politica_turno import politica
            limits = scope.get('limits', scope)
            total = limits['estimated_tokens'] + limits['margin'] if modo_turno == 'manual' else None
            row.turn_policies.append(politica(modo_turno, total, row.revision))
        _ciclo(row, 'iniciar')
        row.save()


def cerrar(project, execution_id, *, user):
    from servidor.administracion.activacion_real import _revocado
    with _bloqueo(project.pk) as p:
        _titular(p, user)
        row = SessionBudget.objects.filter(project_id=p.pk, execution=execution_id, owner_id=user.pk).first()
        if row and _ciclo(row) in ('activa', 'pausada'):
            grant = timeline(p.pk).get(kind='real.permit', pk=execution_id)
            if not _revocado(grant):
                raise PermissionError('Falta la revocación real')
            _ciclo(row, 'revocar')
            row.revision += 1
            row.save(update_fields=['movements', 'revision'])


def _cargos(row, uid, run_id=None):
    book = fundadores._Book(None)
    spent = pending = own = 0
    for rid in FounderAttempt.objects.filter(project_id=row.project_id, execution_id=row.execution,
                                              holder_id=uid).values_list('run_id', flat=True):
        valid, receipt, intact = book._checked_phase(rid)
        if not valid or not intact:
            raise PermissionError('Reserva sin acreditar')
        if receipt is not None:
            spent += receipt['tokens']
        else:
            amount = book.runs[rid]['reserved_tokens']
            pending += amount
            if rid == run_id:
                own = amount
    return spent, pending, own


def resumen(project, *, user):
    with _bloqueo(project.pk) as p:
        _titular(p, user)
        row = SessionBudget.objects.filter(project_id=p.pk, owner_id=user.pk).last()
        if not row:
            return None
        agents = {}
        for name, agent in row.agents.items():
            spent, pending, _ = _cargos(row, agent['uid'])
            agents[name] = dict(modelo=agent['modelo'], estado=agent['estado'], asignado=agent['asignado'],
                                consumido=spent, reservado=pending, disponible=max(0, agent['asignado']-spent-pending))
        return dict(ejecucion=row.execution, revision=row.revision, estado=_ciclo(row), agentes=agents)


def cambiar(project, *, user, ejecucion, revision, accion, nombre=None, tokens=None):
    from servidor.administracion.activacion_real import _revocar_en_proyecto
    with _bloqueo(project.pk) as p:
        _titular(p, user)
        row = SessionBudget.objects.filter(project_id=p.pk, owner_id=user.pk, execution=ejecucion).first()
        if not row or type(revision) is not int or row.revision != revision or _ciclo(row) not in ('activa', 'pausada'):
            raise ValueError('Revisión de sesión no válida')
        if accion == 'finalizar' and nombre is None and tokens is None:
            _revocar_en_proyecto(p, user, ejecucion, finalizar=True)
            _ciclo(row, 'finalizar')
            row.revision += 1
            row.save(update_fields=['movements', 'revision'])
            return
        _vigente(p, user, ejecucion)
        if nombre is None and tokens is None and accion in ('pausar', 'reanudar'):
            _ciclo(row, accion)
        elif nombre in row.agents:
            agent = row.agents[nombre]
            if accion == 'ajustar':
                # Un máximo inferior al gasto no elimina cargos: disponible queda en cero.
                if type(tokens) is not int or not 0 <= tokens < 2**63:
                    raise ValueError('Asignación no válida')
                agent['asignado'] = tokens
            else:
                estado = {('activo', 'pausar'): 'pausado', ('pausado', 'reanudar'): 'activo',
                          ('activo', 'retirar'): 'retirado', ('pausado', 'retirar'): 'retirado',
                          ('retirado', 'incorporar'): 'activo'}.get((agent['estado'], accion))
                if not estado or tokens is not None:
                    raise ValueError('Transición individual no válida')
                agent['estado'] = estado
        else:
            raise ValueError('Operación fuera de la selección')
        row.revision += 1
        row.save()


def _autorizada(p, x):
    row = SessionBudget.objects.filter(project_id=p.pk, execution=x).first()
    if not row:
        grant = timeline(p.pk).filter(pk=x, kind='real.permit').first()
        if grant and 'session_budget' not in grant.data:
            return None
        raise PermissionError('Falta la sesión acreditada')
    owner = get_user_model().objects.filter(pk=row.owner_id, is_active=True).first()
    _titular(p, owner)
    _vigente(p, owner, x)
    return row


def habilitados(project_id, execution_id, *, minimo=1):
    if type(minimo) is not int or minimo < 1:
        raise ValueError('Reserva mínima no válida')
    with _bloqueo(project_id) as p:
        row = _autorizada(p, execution_id)
        if not row:
            return None
        if _ciclo(row) != 'activa':
            return ()
        return tuple(n for n in ('Atlas', 'Nara', 'Vega', 'Lira', 'Iris') if n in row.agents
                     and row.agents[n]['estado'] == 'activo' and row.agents[n]['asignado'] >= minimo + sum(_cargos(row, row.agents[n]['uid'])[:2]))


def exigir(project_id, execution_id, agent_id, tokens, *, run_id=None):
    with _bloqueo(project_id) as p:
        row = _autorizada(p, execution_id)
        if row is None:
            return
        for agent in row.agents.values():
            if agent['uid'] == agent_id and agent['estado'] == 'activo' and _ciclo(row) == 'activa':
                spent, pending, own = _cargos(row, agent_id, run_id)
                if type(tokens) is int and 0 < tokens <= agent['asignado']-spent-pending+own:
                    return
        raise PermissionError('Saldo o participación insuficiente')
