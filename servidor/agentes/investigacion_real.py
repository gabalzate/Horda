"""Un paso autorizado de La Horda. El historial y el fondo sobreviven al ejecutor.

P04 acredita cada versión, también las hijas. P03 reclama de forma durable
antes del envío. Una caída sin acuse nunca genera otra clave de intento.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
from time import monotonic, time

from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.db import transaction

from servidor.administracion.estado import project_state
from servidor.administracion.proyectos import require_administrator
from servidor.investigacion import motor, propuestas_abiertas, rondas
from servidor.investigacion.acciones import append, editing, timeline
from servidor.investigacion.ayuda import availability
from servidor.investigacion.grafo import snapshot

from . import diagnostico_real, ejecucion, mercado, planificacion, turno_fundador
from .contrato import Rejected
from .models import FounderFund


_AYUDA_HUMANA = "Se solicitó ayuda humana para esta versión."


def _estado(state, reason=""):
    return dict(state=state, reason=reason)


@contextmanager
def _bloquear(project_id):
    """En todas las lecturas que pueden publicar, fondo antes de proyecto."""
    with transaction.atomic():
        FounderFund.objects.select_for_update().get(pk=1)
        with editing(project_id) as project:
            yield project


def _turno_base(scope, profile, phase, cut):
    agent, model = profile
    fields = ("project_id", "event_id", "question_id", "target_version", "execution_id", "permission_sequence")
    turn = {k: scope[k] for k in fields}
    turn.update(agent_id=agent, model=model, phase=phase)
    if phase == "proponer":
        turn.update(task_id=scope["task_id"], task_version=scope["task_version"])
    # El corte se mueve al reservar. Nunca debe generar un segundo intento.
    key = sha256(json.dumps(turn, sort_keys=True, allow_nan=False).encode()).hexdigest()
    turn.update(request_id="real-" + key, run_id=key[:32], cut=cut,
                estimated_tokens=scope["limits"]["estimated_tokens"], margin=scope["limits"]["margin"])
    return turn


def _turno(scope, profile, phase, cut):
    turn = _turno_base(scope, profile, phase, cut)
    if (phase == 'criticar' and scope.get('session_budget') and scope.get('cost_consent') == 'tokens-v2'
            and turn['question_id'] == 'P1'):
        from . import recuperar_critica
        return recuperar_critica.turno(turn)
    return turn


def _para_peticion(scope, turn):
    """El esfuerzo pertenece a la petición, no al contrato cerrado del fondo."""
    turn = turn.copy()
    agent, model = turn["agent_id"], turn["model"]
    if "founder_plan" in scope:
        identities = scope["identities"]
        names = [n for n, uid in identities.items() if uid == agent]
        plan = scope["founder_plan"]
        if (type(plan) is not dict or (not scope.get("session_budget") and identities.keys() != {"Atlas", "Nara"})
                or plan.keys() != identities.keys() or len(names) != 1):
            raise PermissionError("Identidades del plan no acreditadas.")
        name = names[0]
        row = plan[name]
        if type(row) is not dict or row.get("model") != model or scope["models"][name] != model:
            raise PermissionError("Modelo ajeno al plan del fundador.")
        if "effort" in row and row["effort"] != "":
            turn["effort"] = row["effort"]
    if scope.get('auto_retry') is True and turn['phase'] == 'proponer':
        from . import continuacion_real
        from .models import FounderAttempt
        prior = FounderAttempt.objects.filter(project_id=turn['project_id'], event_id=turn['event_id'],
            holder_id=agent, task_id=turn['task_id'], target_version=turn['target_version'],
            reconciled_at__isnull=False).exclude(run_id=turn['run_id']).order_by('-pk')
        ids = list(prior.values_list('run_id', flat=True)[:2])
        if ids:
            from . import diagnostico_real
            turn['correccion'] = continuacion_real.correccion([diagnostico_real.resumen(turn['project_id'], uid) for uid in reversed(ids)])
    return turn


@dataclass(frozen=True)
class _Paso:
    scope: dict
    pair: tuple
    turn: dict
    context: dict


def _originales(rows, scope, pair, cut):
    """Comprobar procedencia y acuses sin consultar el texto de ningún original."""
    originals = list(rows.filter(kind="round.initial").values_list("actor_id", "sequence"))
    if len(originals) > len(pair) or len(dict(originals)) != len(originals) or not planificacion.receipts_match(rows):
        raise PermissionError("Originales sin acreditar.")
    if scope.get('auto_retry') is True:
        from .models import FounderAttempt
        for actor, sequence in originals:
            ack = rows.get(kind='planning.receipt', actor_id=actor, data__sequence=sequence)
            attempt = FounderAttempt.objects.get(project_id=scope['project_id'], event_id=scope['event_id'],
                task_id=scope['task_id'], target_version=scope['target_version'], holder_id=actor,
                request_id=ack.data['request_id'])
            profile = next((p for p in pair if p[0] == actor), None)
            if not profile or attempt.permission_sequence >= sequence:
                raise PermissionError('Original sin intento acreditado')
            original_scope = dict(scope, execution_id=attempt.execution_id, permission_sequence=attempt.permission_sequence,
                                  task_version=attempt.task_version)
            expected = _turno(original_scope, profile, 'proponer', cut)
            if expected['request_id'] != attempt.request_id or expected['run_id'] != attempt.run_id:
                raise PermissionError('Original de otra ejecución.')
        return originals
    ordered = pair
    if scope.get('session_budget') is True:
        by_actor = {p[0]: p for p in pair}
        if any(actor not in by_actor for actor, _ in originals):
            raise PermissionError('Original ajeno a la selección acreditada.')
        ordered = [by_actor[actor] for actor, _ in originals]
    for (actor, sequence), profile in zip(originals, ordered):
        expected = _turno(scope, profile, "proponer", cut)
        receipts = rows.filter(kind="planning.receipt", actor_id=actor, data__sequence=sequence,
                               data__request_id=expected["request_id"])
        if actor != profile[0] or sequence <= scope["permission_sequence"] or receipts.count() != 1:
            raise PermissionError("Original de otra ejecución.")
    return originals


class _AcuseAjeno(PermissionError):
    """Falta el acuse de esta intervención en la ejecución autorizada."""


def _acuse(rows, turn, sequence):
    records = rows.filter(kind="planning.action", data__request_id=turn["request_id"])
    ack = records.first()
    if (not ack or records.count() != 1 or ack.actor_id != turn["agent_id"] or ack.sequence <= sequence
            or any(ack.data.get(k) != turn[k] for k in ("execution_id", "run_id", "phase", "permission_sequence"))
            or not ack.data.get("reservation_id") or ack.data["result"]["sequence"] != sequence
            or ack.data["result"]["request_id"] != turn["request_id"]):
        raise _AcuseAjeno("Intervención ajena a la ejecución.")
    return ack


def _ayuda_pendiente(rows, scope):
    """Consultar solo el historial de la rama al corte y con su permiso vigente."""
    return ejecucion.ayuda_pendiente_real(rows, scope)


def _politica(scope):
    if scope.get('session_budget') is True and scope.get('cost_consent') == 'tokens-v2':
        from .politica_turno import vigente
        return vigente(scope['project_id'], scope['execution_id'])
    return None


def _ronda(graph, node, scope, pair, *, reservado=None, hermano=None, retorno=None):
    eid, cut = node["event_id"], graph.cut
    _, rows, opening = ejecucion._round(graph, eid)
    originals = _originales(rows, scope, pair, cut)
    version = planificacion._public_version(graph, node, opening)
    revealed = rows.filter(kind="round.reveal").exists()
    multi = scope.get('session_budget') is True
    opts = {'session_budget': True} if multi else {}
    if multi:
        from . import continuacion_real, presupuesto_sesion
        from .models import FounderAttempt
        minimo = scope['limits']['estimated_tokens'] + scope['limits']['margin']
        politica = _politica(scope)
        if politica is not None:
            minimo = politica['total'] if politica['modo'] == 'manual' else 1
        nombres = presupuesto_sesion.habilitados(graph.project_id, scope['execution_id'], minimo=minimo)
        if nombres is None:
            raise PermissionError('Falta la sesión vigente.')
        disponibles = {scope['identities'][n] for n in nombres}
        inciertos = FounderAttempt.objects.filter(project_id=scope['project_id'], event_id=eid,
                                                  target_version=scope['target_version'], reconciled_at__isnull=True)
        if hermano is not None:
            primero = hermano.primero.turn
            if not hermano.misma_ronda(scope) or revealed or primero['event_id'] != eid:
                raise PermissionError('La ronda del lote cambió.')
            exacto = dict(run_id=primero['run_id'], holder_id=primero['agent_id'],
                          execution_id=primero['execution_id'], reservation_id=hermano.rid,
                          request_id=primero['request_id'], task_id=primero['task_id'],
                          task_version=primero['task_version'], state='enviando')
            if not hermano.activo or not inciertos.filter(**exacto).exists():
                raise PermissionError('La primera reserva del lote dejó de estar vigente.')
            inciertos = inciertos.exclude(**exacto)
            disponibles.discard(primero['agent_id'])
        if reservado and reservado['execution_id'] == scope['execution_id'] and reservado['event_id'] == eid:
            presupuesto_sesion.exigir(graph.project_id, scope['execution_id'], reservado['agent_id'],
                                      reservado['estimated_tokens'] + reservado['margin'], run_id=reservado['run_id'])
            disponibles.add(reservado['agent_id'])
            inciertos = inciertos.exclude(run_id=reservado['run_id'])
            # La reserva hermana ya fue acreditada contra el libro en _releer.
            # No la liberamos ni la ignoramos al seleccionar turnos nuevos.
            if (retorno is not None and retorno.primero.turn is reservado
                    and retorno.misma_ronda(scope) and len(retorno.movimientos) == 2):
                inciertos = retorno.pendiente_del_lote(inciertos)
        if not disponibles:
            return _estado('waiting', 'Sin participantes habilitados.')
        if inciertos.exists():
            return _estado('waiting', 'Falta conciliar un intento de esta ronda.')
        last = FounderAttempt.objects.filter(execution_id=scope['execution_id'], event_id=eid,
            task_id=scope['task_id'], reconciled_at__isnull=False).order_by('-pk').first()
        pendientes = continuacion_real.pendientes(pair, originals, disponibles, last.holder_id if last else None)
        if retorno is not None and retorno.primero.turn is reservado:
            pendientes = [p for p in pendientes if p[0] == reservado['agent_id']]
        def financiable(turn, context):
            if politica is None or politica['modo'] != 'automatico':
                return True
            if reservado and turn['run_id'] == reservado['run_id']:
                return True  # exigir ya acreditó este compromiso, no descontarlo dos veces.
            from .dimensionamiento import limites
            prevision, margen = limites(_para_peticion(scope, turn), context, politica)
            aptos = presupuesto_sesion.habilitados(graph.project_id, scope['execution_id'], minimo=prevision + margen)
            if aptos is None:
                raise PermissionError('Falta la sesión vigente.')
            return any(scope['identities'][n] == turn['agent_id'] for n in aptos)

        if pendientes and not revealed:
            context = motor.contexto_real(version, cut=cut, **opts)
            for profile in pendientes:
                turn = _turno(scope, profile, 'proponer', cut)
                if financiable(turn, context):
                    return _Paso(scope, pair, turn, context)
            return _estado('waiting', 'Sin participantes habilitados.')
        if hermano is not None:
            return _estado('waiting', 'Sin segundo original independiente.')
    if len(originals) < 2:
        if multi:
            return _estado("waiting", "Faltan participantes para abrir la ronda.")
        if revealed:
            raise PermissionError("Apertura incompleta.")
        profile = pair[len(originals)]
        if scope.get('auto_retry') is True:
            from . import continuacion_real
            from .models import FounderAttempt
            last = FounderAttempt.objects.filter(project_id=scope['project_id'], event_id=eid,
                task_id=scope['task_id'], target_version=scope['target_version'], reconciled_at__isnull=False).order_by('-pk').first()
            profile = continuacion_real.siguiente(pair, originals, last.holder_id if last else None)
        turn = _turno(scope, profile, "proponer", cut)
        return _Paso(scope, pair, turn, motor.contexto_real(version, cut=cut))
    if not revealed:
        return _estado("revealed")
    debate = rondas.public_round(graph.project_id, eid, until=cut, with_milestones=True)
    if (debate.get("decision") is not None or len(debate["proposals"]) != len(originals)
            or dict(originals) != {p["actor"]: p["sequence"] for p in debate["proposals"]}):
        raise PermissionError("La apertura no corresponde a los dos acuses.")
    critic_profile = pair[1]
    if multi:
        autores = dict(originals)
        critic_profile = continuacion_real.critico(pair, originals, disponibles, debate['comments'])
        if not critic_profile:
            return _estado("waiting", "Falta un crítico disponible.")
    critic = _turno(scope, critic_profile, "criticar", cut)
    if not debate["comments"]:
        while critic_profile:
            context = motor.contexto_real(version, debate=debate, cut=cut, critic=critic['agent_id'], **opts)
            if not multi or financiable(critic, context):
                return _Paso(scope, pair, critic, context)
            disponibles.remove(critic['agent_id'])
            critic_profile = continuacion_real.critico(pair, originals, disponibles, [])
            if critic_profile:
                critic = _turno(scope, critic_profile, 'criticar', cut)
        return _estado('waiting', 'Sin participantes habilitados.')
    comment = debate["comments"][0]
    if (len(debate["comments"]) != 1 or comment["actor"] != critic["agent_id"]
            or comment["target"] not in {seq for actor, seq in originals if actor != critic["agent_id"]}):
        raise PermissionError("La crítica no corresponde al otro original.")
    _acuse(rows, critic, comment["sequence"])
    deciders = [p for p in pair if p[0] in disponibles and p[0] in autores and p != critic_profile] if multi else pair[:1]
    if not deciders:
        return _estado("waiting", "Falta un autor independiente disponible.")
    context = motor.contexto_real(version, debate=debate, cut=cut, **opts)
    for profile in deciders:
        turn = _turno(scope, profile, 'decidir', cut)
        if not multi or financiable(turn, context):
            return _Paso(scope, pair, turn, context)
    return _estado('waiting', 'Sin participantes habilitados.')


def _publicar(graph, branches, leaves, user, *, pending=None):
    """Estimar el lote del corte sin recortarlo a las ramas con permiso."""
    # Incluso sin altas, acreditar las ofertas antes de devolver la espera.
    context = dict(state="active", branches=branches, real_limits=leaves)
    required = mercado.estimates_required(graph, user=user, context=context)
    if not required:
        return pending or _estado("idle")
    work = {}
    for item in required:
        eid = item["event_id"]
        if eid not in leaves:
            return pending or _estado("waiting", "Falta autorizar una hoja pendiente.")
        if eid in work:
            raise PermissionError("El lote repite una versión de hoja.")
        limits = leaves[eid]
        work[eid] = mercado.LeafWork("verificación", limits["estimated_minutes"], limits["estimated_tokens"])
    # El mercado vuelve a acreditar titular, versión y decisión de cada hoja.
    mercado.publish_real_tasks(graph.project_id, user=user, cut=graph.cut, work=work, reuse_published=True)
    published = list(timeline(graph.project_id).filter(sequence__gt=graph.cut)
                     .values_list("sequence", "kind", "event_id"))
    if (sorted(work) != sorted(event for _, _, event in published)
            or any(kind != "market.publish" or sequence != graph.cut + offset
                   for offset, (sequence, kind, _) in enumerate(published, 1))):
        raise PermissionError("Las publicaciones no corresponden al lote solicitado.")
    return _estado("published")


@dataclass(frozen=True)
class _Rama:
    node: dict
    scope: dict
    pair: tuple
    deadline: int


def _recorrer(project, graph, branches, user):
    """Recorrer desde P1 sin escribir. Cada espera solo afecta a su rama.

    Selección y mercado usan el mismo corte bajo los cerrojos de fondo y
    proyecto. Un permiso individual no permite saltar una división.
    """
    pid = project.pk
    queue = [("P1", project.root_id, 0, None, None)]
    visited = set()
    deadlines = {}
    maximum = project.settings_snapshot["tree"]["initial_depth"]
    if maximum is not None and (type(maximum) is not int or maximum < 0):
        raise ValueError("Profundidad inválida.")
    for question, eid, depth, division, parent in queue:
        node = graph.nodes.get(question)
        if not node or node["question_id"] != question or node["event_id"] != eid or eid in visited:
            raise PermissionError("Cambió la versión autorizada.")
        visited.add(eid)
        if division is not None:
            _, _, opened = ejecucion._round(graph, eid)
            if type(opened.data.get("visible_from")) is not int or opened.data["visible_from"] != division:
                raise PermissionError("La hija no pertenece a la división.")
        scope = ejecucion.alcance_real(project, graph, eid, user=user)
        if not scope:
            yield _estado("waiting", "Falta el permiso real vigente.")
            continue
        # Una hija solo se puede publicar mientras toda su rama siga autorizada.
        deadline = scope["expires_at"]
        if parent is not None:
            deadline = min(deadline, deadlines[parent])
        deadlines[eid] = deadline
        names = ("Atlas", "Nara")
        extra = {}
        if scope.get('session_budget') is True:
            names += tuple(n for n in ("Vega", "Lira", "Iris") if n in scope["identities"])
            extra["nombres"] = names
        pair = turno_fundador.perfiles_reales(pid, eid, user=user, **extra)
        origin = dict(kind="owner", depth=0) if not depth else dict(
            kind="division", depth=depth, parent_event_id=parent)
        if (scope["origin"] != origin or type(scope["origin"]["depth"]) is not int
                or scope["identities"] != {n: p[0] for n, p in zip(names, pair, strict=True)}
                or scope["models"] != {n: p[1] for n, p in zip(names, pair, strict=True)}):
            raise PermissionError("El origen o los perfiles difieren del permiso.")
        rows = timeline(pid, event_id=eid, until=graph.cut)
        if _ayuda_pendiente(rows, scope):
            yield _estado("waiting", _AYUDA_HUMANA)
            continue
        if node["decision"]:
            decision = rows.filter(kind="tree.decision").last()
            author = pair[0]
            if decision and scope.get("session_budget") is True:
                author = next((p for p in pair if p[0] == decision.actor_id
                               and rows.filter(kind="round.initial", actor_id=p[0]).exists()
                               and not rows.filter(kind="planning.action", actor_id=p[0],
                                                   data__phase="criticar").exists()), None)
            if (not decision or not author or decision.actor_id != author[0]
                    or decision.sequence <= scope["permission_sequence"]
                    or decision.data["decision"] != node["decision"]):
                raise PermissionError("Falta acreditar la decisión.")
            ack = _acuse(rows, _turno(scope, author, "decidir", graph.cut), decision.sequence)
            # El acuse cita las mismas versiones de las hijas que la división.
            motor.comprobar_acuse_decision(decision, ack.data["result"], cut=ack.data.get("cut"))
            if node["decision"] == "split":
                if not scope["allow_children"] or maximum is not None and depth >= maximum:
                    yield _estado("waiting", "La división alcanzó el límite autorizado.")
                    continue
                for child in decision.data["children"]:
                    if not child.get("reused", False):
                        if child["question_id"] not in graph.children[question]:
                            raise PermissionError("La división cambió.")
                        queue.append((child["question_id"], child["event_id"], depth + 1, decision.sequence, eid))
                continue
            if node["decision"] != "atomic":
                yield _estado("waiting", "Se requiere revisar la decisión.")
                continue
        if not mercado._inputs_ready(branches, question):
            yield _estado("waiting", "Faltan datos de la rama.")
            continue
        yield _Rama(node, scope, pair, deadline)


def _elegir(project, graph, user, *, actuar=False, transporte=None, reservado=None, hermano=None, retorno=None):
    """Buscar una ronda y después un lote completo antes de devolver una espera local."""
    pid = project.pk
    if type(graph.cut) is not int or graph.cut <= 0 or project_state(pid, until=graph.cut) != "active":
        return _estado("waiting", "El proyecto no está activo.")
    branches = availability(pid, graph=graph)
    leaves = {}
    pending = None
    for branch in _recorrer(project, graph, branches, user):
        if isinstance(branch, dict):
            if pending is None or branch["reason"] == _AYUDA_HUMANA:
                pending = branch
            continue
        node, scope, pair = branch.node, branch.scope, branch.pair
        eid = node["event_id"]
        if hermano is not None and not hermano.misma_ronda(scope):
            continue
        if actuar and scope.get('cost_consent') == 'tokens-v2':
            from herramientas.produccion_nan import Cuenta
            if type(transporte) is not Cuenta:
                raise PermissionError('Se requiere la cuenta privada del titular')
        if node["decision"] == "atomic":
            leaves[eid] = scope["limits"]
            continue
        if "task_id" not in scope:
            if not actuar:
                raise PermissionError("Falta la convocatoria del intento.")
            turno_fundador.comprobar_transporte(transporte)
            graph, scope = ejecucion.convocar_real(project, graph, scope, user=user)
        step = _ronda(graph, node, scope, pair, **({'reservado': reservado} if reservado else {}),
                      **({'hermano': hermano} if hermano else {}), **({'retorno': retorno} if retorno else {}))
        if hermano is not None and (isinstance(step, dict) or step.turn['phase'] != 'proponer'
                                    or step.turn['agent_id'] == hermano.primero.turn['agent_id']):
            return _estado('waiting', 'Sin segundo original independiente.')
        if scope.get('session_budget') and isinstance(step, dict) and step['state'] == 'waiting':
            pending = pending or step
            continue
        threshold = project.settings_snapshot["deliberation"]["participation_threshold"]
        participantes = (timeline(pid, event_id=eid, until=graph.cut).filter(kind="round.initial").count()
                         if scope.get("session_budget") else 2)
        if threshold and threshold > participantes and (isinstance(step, dict) or step.turn["phase"] != "proponer"):
            pending = pending or _estado("waiting", "Faltan participantes para abrir la ronda.")
            continue
        if actuar and isinstance(step, dict) and step["state"] == "revealed":
            rondas.reveal(pid, eid, actor_id=require_administrator(user),
                          reason=("Apertura conjunta de originales acreditados." if scope.get('session_budget')
                                  else "Apertura conjunta de los dos originales acreditados."))
        if isinstance(step, _Paso):
            politica = _politica(scope)
            if politica is not None:
                from .dimensionamiento import limites
                prevision, margen = limites(_para_peticion(scope, step.turn), step.context, politica)
                step = _Paso(scope, pair, dict(step.turn, estimated_tokens=prevision, margin=margen), step.context)
        return step
    # La relectura de un turno no publica. Al actuar, una rama en espera
    # conserva su motivo si las hermanas ya tienen todas sus ofertas.
    if actuar and leaves:
        return _publicar(graph, branches, leaves, user, pending=pending)
    return pending or _estado("idle")


def diagnostico(project, user):
    """Lectura sin convocar, reservar ni enviar; solo devuelve campos públicos."""
    from . import dimensionamiento, presupuesto_sesion
    from .presupuesto_real import _titular as acreditar
    acreditar(project, user)
    info = dict(estado='esperando', agente='', fase='', motivo='espera', entrada=0,
                prevision=0, margen=0, salida=0, corte=0)
    try:
        with _bloquear(project.pk) as p:
            graph = snapshot(p.pk)
            info['corte'] = graph.cut
            sesion = presupuesto_sesion.resumen(p, user=user)
            if sesion and sesion['estado'] != 'activa':
                info.update(estado='pausada' if sesion['estado'] == 'pausada' else 'finalizada', motivo='')
                return info
            try:
                step = _elegir(p, graph, user)
            except PermissionError as error:
                if error.args == ('Falta la convocatoria del intento.',):
                    return info
                raise
            if isinstance(step, dict):
                reason = {'Falta conciliar un intento de esta ronda.': 'pendiente',
                          'Falta el permiso real vigente.': 'permiso',
                          'Sin participantes habilitados.': 'saldo'}.get(step['reason'], 'espera')
                info.update(estado='esperando' if reason == 'espera' else 'bloqueada', motivo=reason)
                return info
            turn = _para_peticion(step.scope, step.turn)
            entry = dimensionamiento.entrada(turn, step.context)
            output = turn['estimated_tokens'] - entry
            name = next(n for n, uid in step.scope['identities'].items() if uid == turn['agent_id'])
            info.update(agente=name, fase=turn['phase'], entrada=entry, prevision=turn['estimated_tokens'],
                        margen=turn['margin'], salida=max(0, output), motivo='',
                        estado='investigando' if turn['phase'] == 'proponer' else 'deliberando')
            if output <= 0:
                info.update(estado='bloqueada', motivo='entrada')
            elif diagnostico_real.resumen(p.pk, diagnostico_real.clave_contexto(
                    turn, turn.get('effort'), output)).get('stage') == 'contexto':
                info.update(estado='bloqueada', motivo='contexto')
            elif sesion and sesion['ejecucion'] == turn['execution_id'] and (
                    sesion['agentes'][name]['disponible'] < turn['estimated_tokens'] + turn['margin']):
                info.update(estado='bloqueada', motivo='saldo')
    except (PermissionError, PermissionDenied):
        info.update(estado='bloqueada', motivo='permiso')
    except (ObjectDoesNotExist, Rejected, ValueError, KeyError, TypeError, StopIteration):
        info.update(estado='error', motivo='error')
    return info


def _titular(user, auth):
    user.refresh_from_db()
    if user.get_session_auth_hash() != auth or not user.is_active:
        raise PermissionError("El acceso del titular cambió.")
    require_administrator(user)


def _plaza(step):
    """Una plaza O07 distinta de la reserva del libro. Solo para un original."""
    turn = step.turn
    session = mercado.Session(turn["agent_id"], "real-" + turn["run_id"], frozenset({"planning"}),
                              step.scope["limits"]["estimated_minutes"],
                              max(step.scope['limits']['estimated_tokens'], turn['estimated_tokens'] + turn['margin']),
                              questions=frozenset({turn["question_id"]}))
    offer = mercado.select_task(turn["project_id"], session=session, event_id=turn["event_id"],
                                task_id=turn["task_id"], known_task_version=turn["task_version"])
    if (offer.get("recheck_required") or offer["target_version"] != turn["target_version"]
            or offer["role"] != "round_proposal" or not offer["slot_ids"]):
        raise PermissionError("Falta una plaza para el original.")
    lease = mercado.reserve_task(turn["project_id"], session=session, task_id=turn["task_id"],
                                 task_version=turn["task_version"], role=offer["role"],
                                 slot_id=offer["slot_ids"][0], founder=True)
    if (lease["session_id"] != session.session_id or lease["agent_id"] != session.agent_id
            or lease["slot_id"] != offer["slot_ids"][0]):
        raise PermissionError("La plaza no corresponde al turno.")
    return lease.copy()


def _releer(project, user, auth, step, rid, lease, *, hermano=None, retorno=None):
    """Aceptar exactamente el asiento de la fase y, para proponer, la plaza O07 propia."""
    from . import fundadores, presupuesto_real

    _titular(user, auth)
    turn = step.turn
    graph = snapshot(project.pk)
    proposing = turn["phase"] == "proponer"
    fin_propio = turn['cut'] + (2 if proposing else 1)
    adicionales = []
    if retorno is not None and retorno.movimientos:
        if (not proposing or not retorno.misma_ronda(step.scope) or retorno.primero is not step
                or retorno.rid != rid or retorno.plaza != lease):
            raise PermissionError('Lote ajeno al original.')
        adicionales = retorno.leer(project.pk, fin_propio)
        if adicionales != retorno.movimientos:
            raise PermissionError('Cambió el historial fuera del lote.')
    if graph.cut != fin_propio + len(adicionales) or proposing != (lease is not None):
        raise PermissionError("Cambió el corte durante la llamada.")
    movements = list(timeline(project.pk, until=fin_propio).filter(sequence__gt=turn["cut"]))
    if ([row.kind for row in movements] != (["usage.founder", "market.reserve"] if proposing else ["usage.founder"])
            or any(row.event_id != turn["event_id"] or row.actor_id != turn["agent_id"]
                   for row in movements)):
        raise PermissionError("Cambió el historial de la investigación.")
    book = fundadores._Book(None)
    if adicionales:
        retorno.acreditar(book)
    run = book.phase_run(turn["run_id"])  # Contrasta también el acuse único y su fecha.
    if (not run or run.get("turno") != turn or run["reservation_id"] != rid
            or book.settlement(turn["run_id"]) is not None
            or movements[0].data != dict(entry=book._phase_entries["start", turn["run_id"]], at=run["at"])):
        raise PermissionError("El asiento no corresponde al turno.")
    place = None
    if proposing:
        uid = lease["reservation_id"]
        if (type(uid) is not str or not uid or uid == rid or movements[1].data != lease
                or not ejecucion.coincide_plaza_real(lease, turn, uid)):
            raise PermissionError("La reserva de plaza no corresponde al original.")
        # O07 valida la estimación publicada de la tarea. El libro de consumo
        # contrasta arriba el turno adaptativo completo, con su propia reserva.
        limites_plaza = step.scope['limits']
        ficha = dict(turn, estimated_tokens=limites_plaza['estimated_tokens'], margin=limites_plaza['margin'])
        place = ejecucion.reserva_real(project, ficha, uid)
        if place[2] != lease:
            raise PermissionError("La plaza cambió desde la reserva.")
    current = _elegir(project, graph, user, **({'reservado': turn} if step.scope.get('session_budget') else {}),
                      **({'hermano': hermano} if hermano else {}), **({'retorno': retorno} if adicionales else {}))
    if current != _Paso(step.scope, step.pair, dict(turn, cut=graph.cut), step.context):
        raise PermissionError("El paso dejó de estar autorizado.")
    # P03.comprobar estima dos tokens adicionales por perfil. Aquí ya se
    # reservó el total y puede haberse agotado exactamente el límite diario.
    # Revalidar periodo, perfiles, topes y tarifas del libro bajo su cerrojo.
    if presupuesto_real._condiciones(book, project.pk) != "":
        raise PermissionError("El fondo ya no acredita el turno.")
    return place


def _guardar(project, step, rid, place, data):
    turn = step.turn
    if type(data) is dict and "human_help" in data:
        motor.registrar_ayuda_real(project, turn, rid, data)
        return _estado("waiting", _AYUDA_HUMANA)
    if turn["phase"] != "proponer":
        if turn["phase"] == "criticar":
            proof = planificacion.require_critique(project, turn["event_id"], turn["agent_id"],
                                                   target_version=turn["target_version"], cut=turn["cut"],
                                                   critique=data)
            if proof["own_sequence"] != step.context["own_sequence"] or proof["cut"] != turn["cut"] + 1:
                raise PermissionError("La crítica no pertenece a esta apertura.")
        state = motor.registrar_debate(project, turn, rid, step.context, data,
                                       **({'session_budget': True} if step.scope.get('session_budget') else {}))
        return _estado(state, "Se requiere revisar la decisión." if state == "waiting" else "")
    motor.validar_aporte(turn["phase"], data, step.context, **({"session_budget": True} if step.scope.get("session_budget") else {}))
    task, session, lease = place
    fields = ("project_id", "event_id", "target_version", "task_id", "task_version",
              "execution_id", "request_id", "run_id")
    request = {k: turn[k] for k in fields}
    request.update(reservation_id=lease["reservation_id"], proposal=data)
    receipt = planificacion.deposit(project, task, session, request, lease)
    rows = timeline(project.pk, event_id=turn["event_id"])
    originals = _originales(rows, step.scope, step.pair, turn["cut"])
    if (receipt["request_id"] != turn["request_id"] or type(receipt["sequence"]) is not int
            or not originals or originals[-1] != (turn["agent_id"], receipt["sequence"])
            or receipt["sequence"] <= turn["cut"] or int(time()) >= lease["expires_at"]):
        raise _AcuseAjeno("El acuse no está vigente.")
    if step.scope.get('cost_consent') == 'tokens-v2' and step.scope.get('open_proposals') is True:
        append(project, turn['event_id'], kind=propuestas_abiertas.MARCA, actor_id=turn['agent_id'],
               reason='Propuesta fundadora abierta para trabajar, sin decisión.', data=receipt)
    return _estado("proposed")


def _finalizar(step, user, auth, rid, lease, result, request, budget, started=None, evidencia=None, *, hermano=None, retorno=None):
    turn = step.turn
    usage = result["usage"]
    blocked = _estado("blocked", "Respuesta inválida o autorización vencida.")

    rejected = None
    def depositar(project):
        nonlocal rejected
        stage = 'reserva'
        try:
            # El punto de restauración revierte el depósito, nunca la medición
            # conocida. La conciliación no requiere que siga activo el proyecto.
            with transaction.atomic():
                from servidor.investigacion import deliberacion

                if (type(result["content"]) is not str or usage["output_tokens"] > request["max_tokens"]
                        or sum(usage.values()) > turn["estimated_tokens"] + turn["margin"]):
                    raise ValueError("Respuesta fuera de la reserva.")
                stage = 'interpretacion'
                data = deliberacion.interpretar(turn["phase"], result["content"], contexto=step.context)
                stage = 'relectura'
                place = _releer(project, user, auth, step, rid, lease, **({'hermano': hermano} if hermano else {}),
                                **({'retorno': retorno} if retorno else {}))
                stage = 'deposito'
                outcome = _guardar(project, step, rid, place, data)
                stage = 'vigencia'
                if int(time()) >= step.scope["expires_at"]:
                    raise PermissionError("El permiso venció al registrar el aporte.")
        except Exception as error:
            rejected = "acuse" if isinstance(error, _AcuseAjeno) else stage
            outcome = blocked
        return outcome

    outcome = budget._conciliar(turn, reservation_id=rid, usage=usage, depositar=depositar,
                                **({'pareja': hermano} if hermano else {}))
    if rejected:
        captura = evidencia if rejected == 'reserva' and result.get('content') is None and evidencia else {}
        diagnostico_real.registrar(turn['project_id'], turn['run_id'], 'interpretacion' if captura else rejected,
                                  turn['phase'], captura.get('content', result.get('content')), step.context, usage,
                                  int((monotonic() - started) * 1000) if started is not None else None,
                                  adapter_code=captura.get('code'))
    return outcome


def paso(project_id, *, user, transporte, _hermano=None):
    """Avanzar una sola vez. No mantener transacciones abiertas durante la inferencia."""
    if transaction.get_connection().in_atomic_block or not transaction.get_autocommit():
        return _estado("blocked", "El paso requiere una conexión sin transacción.")
    try:
        auth = user.get_session_auth_hash()
        _titular(user, auth)
        with _bloquear(project_id) as project:
            hermano = {'hermano': _hermano} if _hermano else {}
            def revisar(project):
                _releer(project, user, auth, _hermano.primero, _hermano.rid, _hermano.plaza)
            if _hermano is not None:
                revisar(project)
            step = _elegir(project, snapshot(project.pk), user, actuar=_hermano is None, transporte=transporte, **hermano)
            if (isinstance(step, _Paso) and step.scope.get('session_budget') is True
                    and step.scope.get('cost_consent') == 'tokens-v2'
                    and step.turn['phase'] == 'criticar' and step.turn['question_id'] == 'P1'):
                from .models import FounderAttempt
                # El corte puede cambiar; solo la autorización cambia la petición.
                if FounderAttempt.objects.filter(project_id=project.pk, execution_id=step.turn['execution_id'],
                        request_id=step.turn['request_id'], reconciled_at__isnull=False, receipt__isnull=True).exists():
                    return _estado('waiting', 'Crítica conciliada sin acuse.')
        if isinstance(step, dict):
            return step
        from kit.adaptadores import nan_fundadores
        from . import presupuesto_real as budget

        vinculo = turno_fundador.comprobar_transporte(transporte)
        if not callable(nan_fundadores.completar):
            return _estado("blocked", "Falta el adaptador de fundadores.")
        if not all(callable(getattr(budget, name, None)) for name in
                   ("comprobar", "_reservar", "_conciliar", "conciliar", "_condiciones")):
            return _estado("blocked", "Falta la contabilidad de los turnos reales.")
        coverage = budget.comprobar(project_id, user=user)
        if (type(coverage) is not dict or coverage.keys() != {"ready", "reason"}
                or coverage["ready"] is not True or coverage["reason"] != ""):
            return _estado("blocked", "El fondo no acredita la cobertura del turno.")
        if step.scope.get('session_budget') and step.scope.get('cost_consent') == 'tokens-v2':
            from . import presupuesto_sesion
            presupuesto_sesion.exigir(project_id, step.turn['execution_id'], step.turn['agent_id'],
                                      step.turn['estimated_tokens'] + step.turn['margin'])
        request = turno_fundador.peticion_real(_para_peticion(step.scope, step.turn), step.context)
        from herramientas import produccion_nan
        privado = type(transporte) is produccion_nan.Cuenta
        if not privado and step.scope.get('cost_consent') == 'tokens-v2':
            raise PermissionError('Se requiere la cuenta privada del titular')
        if privado:
            observado = transporte.previo(request, step, user=user, auth=auth, **hermano)
        lease = confirmed = None

        def vincular(project, rid):
            nonlocal lease, confirmed
            if step.turn["phase"] == "proponer":
                lease = _plaza(step)
            _releer(project, user, auth, step, rid, lease, **hermano)
            confirmed = rid

        extra = {'cuenta': transporte} if privado else {}
        if _politica(step.scope) is not None:
            extra['step'] = step
        if _hermano is not None:
            extra.update(revisar_antes=revisar, pareja=_hermano)
        claim = budget._reservar(step.turn, user=user, vincular=vincular, **extra)
        if (type(claim) is not dict or claim.keys() != {"reservation_id", "claimed"}
                or claim["claimed"] is not True or type(claim["reservation_id"]) is not str
                or not claim["reservation_id"].strip() or claim["reservation_id"] != confirmed):
            return _estado("blocked", "Intento ya reclamado o sin reserva acreditada.")
        rid = claim["reservation_id"]
        if _hermano is not None:
            _hermano.segundo = step, rid, lease
        if transaction.get_connection().in_atomic_block or not transaction.get_autocommit():
            return _estado("blocked", "La reserva no quedó confirmada.")
        retorno = None
        started = monotonic()
        try:
            with nan_fundadores._capturar_rechazo(request['request_id']) as evidencia:
                if privado:
                    def enviar(**extra):
                        return produccion_nan.enviar(transporte, request, user=user, auth=auth, step=step,
                                                     rid=rid, lease=lease, vinculo=vinculo, observado=observado,
                                                     **hermano, **extra)
                    if (_hermano is None and step.scope.get('session_budget') is True
                            and step.turn['phase'] == 'proponer'):
                        from .lote_propuestas import _Pareja, solapar
                        retorno = _Pareja(step, rid, lease)
                        def segundo():
                            retorno.activo = True
                            try:
                                return paso(project_id, user=user, transporte=transporte, _hermano=retorno)
                            finally:
                                retorno.activo = False
                        result = solapar(lambda aviso: enviar(enviado=aviso), segundo)
                    else:
                        result = enviar()
                else:
                    result = turno_fundador.completar_real(request, transporte=transporte, vinculo=vinculo)
        except Exception:
            # Conservar el importe reservado. La ausencia de respuesta no
            # acredita gasto cero ni permite volver a enviar la solicitud.
            if _hermano is not None:
                budget._conciliar(step.turn, reservation_id=rid, usage=None, depositar=None, pareja=_hermano)
            else:
                budget.conciliar(step.turn, reservation_id=rid, usage=None)
            diagnostico_real.registrar(project_id, step.turn['run_id'], 'transporte', step.turn['phase'],
                                      None, step.context, None, int((monotonic() - started) * 1000))
            return _estado("blocked", "uncertain_result")
        try:
            return _finalizar(step, user, auth, rid, lease, result, request, budget, started, evidencia,
                              **hermano, **({'retorno': retorno} if retorno else {}))
        except Exception:
            if not (_hermano or retorno):
                raise
            # Incluso si falla el depósito, conservar la medición correlacionada.
            budget._conciliar(step.turn, reservation_id=rid, usage=result['usage'], depositar=None,
                              **({'pareja': _hermano} if _hermano else {}))
            return _estado('blocked', 'No se pudo confirmar el depósito del lote.')
    except (ImportError, AttributeError):
        return _estado("blocked", "Falta un componente del contrato de ejecución real.")
    except (PermissionDenied, PermissionError, Rejected, ObjectDoesNotExist):
        return _estado("blocked", "Falta acreditar el permiso, el perfil o la reserva.")
    except (KeyError, TypeError, ValueError, IndexError):
        return _estado("blocked", "Datos de ejecución incompletos o incompatibles.")
