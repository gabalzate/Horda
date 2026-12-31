"""Intentos O07 del anfitrión local de La Horda, sin cola ni acceso a proveedores.

La sesión la acredita el anfitrión. Reclamar devuelve una única autorización
para procesar datos de ensayo fuera de la transacción. Una caída después de
reclamar deja la reserva pendiente hasta conocer el resultado del mismo turno.
"""
from time import time
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from kit.nucleo.contadores import execution_id as validar_id
from servidor.administracion.estado import project_state, require_active
from servidor.investigacion.acciones import editing, text, timeline
from servidor.investigacion.grafo import snapshot
from . import canales, ejecucion, fundadores, mercado, planificacion
from .contrato import Rejected
from .models import FounderAttempt, FounderEvent, UsageReport

AMBITO = ("project_id", "event_id", "target_version", "task_id", "task_version", "execution_id")


def _destino_fase(turno):
    # Ninguna tarea de propuesta tiene id vacío. En el debate la fase
    # distingue las dos reservas sin inventar tareas ni plazas de mercado.
    from .recuperar_critica import PREFIJO
    retry = turno['phase'] == 'criticar' and turno['request_id'].startswith(PREFIJO)
    return dict(project_id=turno["project_id"], event_id=turno["event_id"],
                target_version=turno["target_version"], holder_id=turno["agent_id"],
                task_id=turno.get("task_id", ""),
                task_version='criticar-recuperada' if retry else turno.get("task_version", turno["phase"]))


def _corresponde(attempt, run, turno):
    """El intento y el asiento original deben acreditar el mismo alcance."""
    if not run or run.get("turno") != turno:
        return False
    fields = _destino_fase(turno)
    fields.update(execution_id=turno["execution_id"], permission_sequence=turno["permission_sequence"],
                  request_id=turno["request_id"], run_id=turno["run_id"],
                  session_id=run["session_id"], reservation_id=run["reservation_id"])
    return all(getattr(attempt, key) == value for key, value in fields.items())


def _sustituidos(book, turno):
    from . import continuacion_real
    # Solo planificacion._task_id genera convocatorias que admiten relevo.
    if (turno.get('task_version') in (None, 't1') or turno['phase'] != 'proponer'
            or not turno['task_id'].startswith('plan-')):
        return frozenset()
    with editing(turno['project_id']) as project:
        rows = timeline(project.pk, event_id=turno['event_id'])
        task = rows.filter(kind='market.publish', data__task_id=turno['task_id']).last()
        if not task or 'retry_permission' not in task.data:
            return frozenset()
        seq = turno['permission_sequence']
        active = rows.filter(kind='real.permit', sequence=seq, pk=turno['execution_id']).first()
        if (not active or task.data['retry_permission'] != seq or task.data['task_version'] != turno['task_version']
                or task.data['target_version'] != turno['target_version']):
            raise PermissionError('Permiso ajeno a la continuación')
        grant = dict(active.data, permission_sequence=seq, execution_id=turno['execution_id'])
        if continuacion_real.automatica(grant):
            if rows.filter(kind='round.initial', actor_id=turno['agent_id']).exists():
                raise PermissionError('El fundador ya depositó un original')
            prior = continuacion_real.historial(project, rows, grant, task, book=book, anteriores=True)
            return frozenset(a.run_id for a in prior if a.holder_id == turno['agent_id'] and a.receipt is None)
        if turno['task_version'] != 't2':
            raise PermissionError('Falta el permiso automático')
        previous = rows.get(kind='market.publish', data__task_id=turno['task_id'], data__task_version='t1')
        return continuacion_real.acreditar(project, rows, grant, previous, book=book)


def reserva_previa(book, turno):
    """Bajo el bloqueo del fondo. Ni otro corte ni otros ids reabren una fase."""
    prior = FounderAttempt.objects.select_for_update().filter(request_id=turno["request_id"]).first()
    run = book.phase_run(turno["run_id"])
    if prior:
        if not _corresponde(prior, run, turno):
            raise ValueError("Solicitud incompatible")
        return prior.reservation_id
    if (run or FounderAttempt.objects.filter(run_id=turno["run_id"]).exists()
            or UsageReport.objects.filter(agent_id=turno["agent_id"], run_id=turno["run_id"]).exists()):
        raise ValueError("Ejecución ya registrada")
    from . import recuperar_critica
    if turno['request_id'].startswith(recuperar_critica.PREFIJO):
        superseded = recuperar_critica.sustituido(book, turno)
    else:
        superseded = _sustituidos(book, turno)
    for row in book.runs.values():
        other = row.get("turno")
        if (type(other) is dict and turno['phase'] == other.get('phase') == 'criticar'
                and turno['question_id'] == 'P1' and other.get('execution_id') == turno['execution_id']
                and other.get('run_id') not in superseded):
            raise PermissionError('Fase ya reclamada')
        if type(other) is dict and all(other.get(k) == turno[k] for k in (
                "project_id", "event_id", "target_version", "agent_id", "phase")):
            if other.get('run_id') in superseded:
                continue
            raise PermissionError("Fase ya reclamada")
    return None


def reclamar_fase(book, turno, name, price, micros):
    """Reserva y reclamación indivisibles. No se crea una plaza para el debate."""
    fields = _destino_fase(turno)
    if FounderAttempt.objects.filter(**fields).exists():
        raise PermissionError("Intento ya reservado")
    rid = uuid4().hex
    session_id = uuid4().hex
    FounderAttempt.objects.create(
        **fields, execution_id=turno["execution_id"], permission_sequence=turno["permission_sequence"],
        request_id=turno["request_id"], run_id=turno["run_id"], reservation_id=rid,
        session_id=session_id, state="enviando")
    data = dict(project_id=turno["project_id"], agent_id=turno["agent_id"], session_id=session_id,
                run_id=turno["run_id"], reservation_id=rid, profile=name, model=turno["model"],
                price=price, period_start=book.config["period_start"], turno=turno,
                maximum_tokens=turno["estimated_tokens"], margin=turno["margin"],
                reserved_tokens=turno["estimated_tokens"] + turno["margin"], reserved_micros=micros)
    book.record("start", turno["agent_id"], "Reserva de fase de investigación", data)
    return rid


def _comprobar_pendiente(attempt):
    if (attempt.reconciled_at is not None or attempt.usage is not None
            or attempt.state not in ("enviando", "incierto")):
        raise ValueError("Intento incompatible con la reserva pendiente")


def _medicion_coincide(attempt, counts, usage=None):
    measured = {k + "_tokens": n for k, n in counts.items()}
    return (attempt.usage == dict(source="adapter", state="measured", **measured)
            and all(type(attempt.usage[k]) is int for k in measured)
            and (usage is None or usage == measured))


def _comprobar_conciliacion(attempt, original, settled, usage):
    """Una repetición solo es inocua si el libro y el intento siguen de acuerdo."""
    if attempt.reconciled_at is None or attempt.state != "completado":
        raise ValueError("Conciliación incompatible con el intento")
    counts = fundadores._settled_counts(original, settled)
    if not _medicion_coincide(attempt, counts, usage):
        raise ValueError("La medición final ya se registró con otros datos")


def conciliar_fase(book, turno, reservation_id, usage):
    original = book.phase_run(turno["run_id"])
    if not original or original["reservation_id"] != reservation_id:
        raise PermissionError("Se requiere la reserva original")
    attempt = FounderAttempt.objects.select_for_update().filter(
        reservation_id=reservation_id).first()
    if not attempt or not _corresponde(attempt, original, turno):
        raise PermissionError("Se requiere el intento original")
    # La medición y el asiento se confirman en la misma transacción.
    # Una discrepancia no se subsana volviendo a cobrar el intento.
    settled = book.settlement(turno["run_id"])
    if settled is not None:
        _comprobar_conciliacion(attempt, original, settled, usage)
        return False
    _comprobar_pendiente(attempt)
    if usage is None:
        if attempt.state == "enviando":
            attempt.state = "incierto"
            attempt.save(update_fields=["state"])
            return True
        return False
    counts = {k: usage[k + "_tokens"] for k in fundadores.CATEGORIES}
    fundadores._settle(book, original, counts)
    attempt.usage = dict(source="adapter", state="measured", **usage)
    attempt.state = "completado"
    attempt.reconciled_at = timezone.now()
    attempt.save(update_fields=["usage", "state", "reconciled_at"])
    return True


def _permiso(project, scope):
    graph = snapshot(project.pk)
    node, rows, opening = ejecucion._round(graph, scope["event_id"])
    grant = ejecucion._permission(rows, ejecucion._scope(project, node, opening))
    if not grant:
        raise PermissionDenied("Falta el inicio expreso de la versión")
    authorized = dict(grant.data, execution_id=grant.pk.hex)
    if any(authorized.get(k) != scope[k] for k in AMBITO):
        raise Rejected("execution_version_changed")
    require_active(project.pk)
    return grant


def _propio(attempt, project_id, session):
    owner = fundadores._owner(project_id, session)
    if (attempt.project_id, attempt.holder_id, attempt.session_id) != fundadores._scope(owner):
        raise PermissionDenied("Se requiere la sesión original")
    # El piloto también puede marcar un intento incierto sin pasar por
    # _vigente. Una sesión contable de fase nunca acredita ese canal.
    if (FounderEvent.objects.filter(kind="start", data__run_id=attempt.run_id,
                                    data__has_key="turno").exists()
            or fundadores._without_trial_lease([attempt])):
        raise PermissionDenied("Se requiere un intento del ensayo")
    return attempt


def _intento(project_id, session, request_id):
    row = FounderAttempt.objects.select_for_update().get(request_id=request_id)
    return _propio(row, project_id, session)


def comprobar_titular(project, event_id, execution_id, actor):
    """La ejecución local corresponde al administrador de la raíz, también en las hijas."""
    trial = project.settings_snapshot.get("trial")
    if not isinstance(trial, dict) or trial.get("simulated_agents") is not True:
        raise PermissionDenied("El proyecto no admite agentes simulados")
    start = timeline(project.pk, event_id=event_id).filter(kind="execution.start").first()
    if (project.root.project_id != project.pk or project.root.author_id != actor
            or not start or start.actor_id != actor or start.pk.hex != execution_id):
        raise PermissionDenied("Se requiere el titular del proyecto y de su inicio de ejecución")


def iniciar_intento(*, project_id, event_id, target_version, task_id, task_version, execution_id,
                    session, request_id, run_id, slot_id, now=None):
    """La misma solicitud recupera la reserva. Cada autor tiene su propio original."""
    return _iniciar(project_id=project_id, event_id=event_id, target_version=target_version,
                    task_id=task_id, task_version=task_version, execution_id=execution_id, session=session,
                    request_id=request_id, run_id=run_id, slot_id=slot_id, now=now, runner=None)


def iniciar_y_reclamar(*, actor, author, **fields):
    """El ejecutor obtiene solo intentos reclamados. Una caída previa revierte incluso la entrada."""
    return _iniciar(**fields, now=None, runner=(actor, author))


def _iniciar(*, project_id, event_id, target_version, task_id, task_version, execution_id,
             session, request_id, run_id, slot_id, now, runner):
    scope = dict(project_id=project_id, event_id=event_id, target_version=target_version,
                 task_id=task_id, task_version=task_version, execution_id=execution_id)
    text(request_id, "Solicitud", 128)
    validar_id(run_id)
    fundadores._owner(project_id, session)
    # El cerrojo del fondo precede al del proyecto y a la consulta de unicidad.
    with fundadores.manual_turn(project_id, session.agent_id), editing(project_id) as project:
        if runner is not None:
            comprobar_titular(project, event_id, execution_id, runner[0])
        prior = FounderAttempt.objects.select_for_update().filter(request_id=request_id).first()
        if prior:
            _propio(prior, project_id, session)
            if (prior.run_id != run_id or any(getattr(prior, k) != v for k, v in scope.items())
                    or not timeline(project_id, event_id=event_id).filter(
                        kind="market.reserve", data__reservation_id=prior.reservation_id,
                        data__slot_id=slot_id).exists()):
                raise Rejected("request_conflict")
            return prior if runner is None else _reclamar(project, prior, session, now)
        grant = _permiso(project, scope)
        if runner is not None:
            canales.join_channel(project_id, event_id, session=session, profile=runner[1])
        if not canales.session_tracking(project_id, event_id, session):
            raise PermissionDenied("Falta la entrada de esta sesión al canal de la versión")
        if FounderAttempt.objects.filter(execution_id=execution_id, holder_id=session.agent_id).exists():
            raise Rejected("request_conflict")
        limits = grant.data["limits"]
        lease = fundadores.start(project_id, session=session, task_id=task_id, task_version=task_version,
                                 role="round_proposal", slot_id=slot_id, run_id=run_id,
                                 maximum_tokens=limits["estimated_tokens"], margin=limits["margin"],
                                 reason="Reserva local de original sin inferencia", now=now)
        attempt = FounderAttempt.objects.create(
            **scope, request_id=request_id, holder_id=session.agent_id, session_id=session.session_id,
            run_id=run_id, reservation_id=lease["reservation_id"], permission_sequence=grant.sequence)
        return attempt if runner is None else _reclamar(project, attempt, session, now)


def _comprobar_plazo(end, now):
    if callable(now):
        now = now()
    if (int(time()) if now is None else now) >= end:
        raise Rejected("reservation_expired")


def _vigente(project, attempt, session, now):
    grant = _permiso(project, vars(attempt))
    if grant.sequence != attempt.permission_sequence:
        raise PermissionDenied
    tasks, leases, instant = mercado._state(project.pk, now)
    task = tasks.get(attempt.task_id)
    graph = mercado._validate_task(project, task, attempt.task_version)
    lease = mercado._owned(leases, attempt.reservation_id, session, instant)
    if (lease["released"] or not lease["founder"] or not session.allows(task)
            or not mercado._may_plan(graph, task, session)
            or any(task[k] != getattr(attempt, k) or task[k] != lease[k]
                   for k in ("event_id", "target_version", "task_id", "task_version"))):
        raise PermissionDenied
    end = fundadores.require_pending_run(project.pk, session, run_id=attempt.run_id,
                                         reservation_id=attempt.reservation_id, now=instant)
    # El reloj del mercado se leyó antes de validar la tarea y el fondo.
    deadline = min(end, lease["expires_at"])
    _comprobar_plazo(deadline, now)
    return task, lease, deadline


def reclamar_intento(project_id, *, session, request_id, now=None):
    """Solo el primer reclamante recibe el intento. Un segundo lector no altera su estado."""
    with fundadores.manual_turn(project_id, session.agent_id), editing(project_id) as project:
        attempt = _intento(project_id, session, request_id)
        return _reclamar(project, attempt, session, now)


def _reclamar(project, attempt, session, now):
    if attempt.state != "reservado":
        return None
    _vigente(project, attempt, session, now)
    attempt.state = "enviando"
    attempt.save(update_fields=["state"])
    return attempt


def marcar_incierto(project_id, *, session, request_id):
    with transaction.atomic(durable=True):
        attempt = _intento(project_id, session, request_id)
        if attempt.state == "enviando":
            attempt.state = "incierto"
            attempt.save(update_fields=["state"])
        return attempt


def depositar_respuesta(project_id, *, session, request_id, response, now=None):
    """Guardar respuesta y acuse O07 juntos. Bajo duda no liberar ni volver a reclamar."""
    with fundadores.manual_turn(project_id, session.agent_id), editing(project_id) as project:
        attempt = _intento(project_id, session, request_id)
        return _depositar(project, attempt, session, response, now)


def _respuesta_propia(attempt, response):
    keys = (*AMBITO, "request_id", "run_id", "reservation_id")
    if (type(response) is not dict or response.keys() != {*keys, "proposal"}
            or any(response[k] != getattr(attempt, k) for k in keys)):
        raise Rejected("request_conflict")


def _depositar(project, attempt, session, response, now):
    if attempt.state == "completado":
        if attempt.response != response:
            raise Rejected("proposal_conflict")
        return attempt.receipt
    if attempt.state not in {"enviando", "incierto"}:
        raise Rejected("request_conflict")
    _respuesta_propia(attempt, response)
    task, lease, end = _vigente(project, attempt, session, now)
    receipt = planificacion.deposit(project, task, session, response, lease)
    _comprobar_plazo(end, now)
    attempt.response, attempt.receipt = response, receipt
    attempt.response_at, attempt.state = timezone.now(), "completado"
    attempt.save(update_fields=["response", "receipt", "response_at", "state"])
    return receipt


def recuperar_acuse(project_id, *, session, request_id):
    attempt = _propio(FounderAttempt.objects.get(request_id=request_id), project_id, session)
    if attempt.receipt is None:
        return None
    ack = planificacion.receipt(project_id, attempt.event_id, session.agent_id, request_id,
                                attempt.response["proposal"], reservation_id=attempt.reservation_id)
    if ack != attempt.receipt:
        raise Rejected("proposal_conflict")
    return ack


def conciliar_intento(project_id, *, session, request_id, input_tokens, cache_tokens, output_tokens, now=None):
    """Solo una medición definitiva del adaptador liquida la reserva, incluso tras la pausa."""
    with fundadores.manual_turn(project_id, session.agent_id):
        attempt = _intento(project_id, session, request_id)
        return _conciliar(attempt, session, now, input_tokens, cache_tokens, output_tokens)


def _conciliar(attempt, session, now, input_tokens, cache_tokens, output_tokens):
    counts = dict(input_tokens=fundadores._count(input_tokens), cache_tokens=fundadores._count(cache_tokens),
                  output_tokens=fundadores._count(output_tokens))
    usage = dict(source="adapter", state="measured", **counts)
    if attempt.state == "reservado":
        raise Rejected("request_conflict")
    if attempt.reconciled_at is not None:
        if attempt.usage != usage:
            raise ValueError("La medición final ya se registró con otros datos")
        return False
    changed = fundadores.settle(attempt.project_id, session=session, run_id=attempt.run_id, now=now, **counts)
    attempt.usage = usage
    attempt.reconciled_at = timezone.now()
    attempt.save(update_fields=["usage", "reconciled_at"])
    return changed


def finalizar_intento(project_id, *, session, request_id, result):
    """Confirmar el original, el consumo del adaptador y la liberación en el mismo corte."""
    with fundadores.manual_turn(project_id, session.agent_id), editing(project_id) as project:
        attempt = _intento(project_id, session, request_id)
        attribution = result["attribution"]
        accounting = result["accounting"]
        if (result["state"] not in {"completed", "invalid_output"}
                or (result["state"] == "completed") != (result["response"] is not None)
                or result["reservation_id"] != attempt.reservation_id
                or attribution["agent_id"] != attempt.holder_id
                or any(attribution[k] != getattr(attempt, k)
                       for k in ("request_id", "run_id", "permission_sequence"))
                or accounting["pending"] is not False or accounting["measured_origin"] != "provider"):
            raise Rejected("request_conflict")
        # Una pausa mientras respondía el doble impide publicar, pero la medición
        # ya se conoce. La versión y el plazo se revalidan bajo el mismo bloqueo.
        state = project_state(project_id)
        if result["state"] == "invalid_output":
            if attempt.receipt is not None:
                raise Rejected("proposal_conflict")
            outcome = dict(state="invalid_output")
        elif state != "active" and attempt.receipt is None:
            _respuesta_propia(attempt, result["response"])
            outcome = dict(state=state)
        else:
            # El último control de plazo se hace después de escribir O07.
            # Revertir también el original si venció durante el depósito.
            try:
                with transaction.atomic():
                    ack = _depositar(project, attempt, session, result["response"], None)
                outcome = dict(state="completed", sequence=ack["sequence"])
            except Rejected as error:
                # Una solicitud humana puede cerrar la tarea entre la llamada y el
                # depósito. La conciliación y la liberación vuelven a exigir al titular.
                if error.error["code"] not in {"reservation_expired", "fund_not_configured", "task_no_longer_open"}:
                    raise
                outcome = dict(state=error.error["code"])
        if _conciliar(attempt, session, None, **accounting["measured"]):
            try:
                mercado.release_task(project_id, session=session, reservation_id=attempt.reservation_id,
                                     reason="Fin del turno de propuesta del ejecutor local")
            except Rejected as error:
                if error.error["code"] not in {"reservation_expired", "reservation_released"}:
                    raise
        return outcome
