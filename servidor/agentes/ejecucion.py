"""Inicio administrativo de La Horda sobre la ronda vigente.

execution.start concede un permiso local para una versión. Su uid identifica
la ejecución, no una llamada al proveedor. Una convocatoria de planificación
por sí sola nunca concede este permiso. Solo activacion_real acredita el
alcance real, que se consulta por separado y nunca mediante _permission.
"""
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import transaction

from servidor.administracion.estado import project_state, require_active
from servidor.administracion.models import Project
from servidor.administracion.proyectos import _digest, require_administrator
from servidor.investigacion.acciones import append, editing, timeline
from servidor.investigacion.grafo import snapshot
from servidor.investigacion.rondas import planning_permit
from . import fundadores, planificacion
from .contrato import Rejected
from .models import FounderEvent, FounderFund


def _round(graph, event_id):
    node = planificacion._current(graph, event_id)
    rows = timeline(graph.project_id, event_id=event_id, until=graph.cut)
    opening = planificacion._visible_start(rows, graph)
    if not opening:
        raise Rejected("no_assignment")
    return node, rows, opening


def _rejected_as(exc, code):
    """Reconocer un rechazo concreto sin tratar otros como recuperables."""
    found = getattr(exc, "code", None)
    if found is None and exc.args:
        found = exc.args[0]
    return found == code


def _scope(project, node, opening):
    settings = project.settings_snapshot
    return dict(project_id=project.pk, question_id=node["question_id"], event_id=node["event_id"],
                target_version=f"V{node['version']}", start=opening.sequence,
                template=settings["template"], mode=settings["autonomy"]["mode"],
                settings_sha256=_digest(settings))


def _permission(rows, scope):
    """No reconstruir autorizaciones por nombre de pregunta, de perfil o de tarea."""
    grant = rows.filter(kind="execution.start").first()
    if grant:
        if any(grant.data.get(k) != value for k, value in scope.items()):
            raise Rejected("execution_version_changed")
        permit = planning_permit(rows, scope["start"])
        if (not permit or permit.sequence != grant.data["planning_sequence"]
                or permit.actor_id != grant.actor_id or grant.data.get("inference_authorized") is not False
                or any(permit.data.get(k) != v for k, v in grant.data["limits"].items())):
            raise Rejected("authorization_required")
    return grant


def _unsettled(holders, movements):
    """Reconstruir los inicios pendientes en orden de asiento."""
    pending = {}
    for kind, data in movements:
        lease = data["reservation_id"]
        if lease not in holders:
            continue
        key = data["run_id"]
        if kind == "start":
            # El actor de la reserva identifica al titular aunque el inicio
            # no repita su identidad. Una discrepancia mantiene el bloqueo
            # de la rama, pero no acredita el intento de ningún titular.
            actor = holders[lease]
            if data.get("agent_id", actor) != actor:
                actor = None
            pending[key] = dict(data, agent_id=actor)
        elif kind == "settle" and key in pending and pending[key]["reservation_id"] == lease:
            del pending[key]
    return pending


def _pending_runs(rows, project_id, *, after=None, run_id=None):
    """Intentos iniciados y sin liquidar, por run_id, con los datos de su inicio.

    El vencimiento de la plaza no demuestra que la llamada haya terminado.
    after limita las reservas a las posteriores a un permiso concreto.
    """
    reserves = rows.filter(kind="market.reserve", data__role="round_proposal", data__founder=True)
    if after is not None:
        reserves = reserves.filter(sequence__gt=after)
    holders = dict(reserves.values_list("data__reservation_id", "actor_id"))
    if not holders:
        return {}
    movements = FounderEvent.objects.filter(data__project_id=project_id, kind__in=("start", "settle"))
    if run_id is not None:
        movements = movements.filter(data__run_id=run_id)
    return _unsettled(holders, movements.order_by("sequence").values_list("kind", "data"))


def _pending(rows, project_id):
    return len(_pending_runs(rows, project_id))


def _status(project, graph, event_id, now):
    node, rows, opening = _round(graph, event_id)
    scope = _scope(project, node, opening)
    grant = _permission(rows, scope)
    state = project_state(project.pk, until=graph.cut)
    result = dict(scope, cut=graph.cut, execution_id=None, task_id=None, task_version=None,
                  origin=None, inference_authorized=False, pending_runs=_pending(rows, project.pk),
                  proposals=rows.filter(kind="round.initial").count())
    if grant:
        result.update(execution_id=grant.pk.hex, task_id=grant.data["task_id"],
                      task_version=grant.data["task_version"], origin=grant.data["origin"],
                      limits=grant.data["limits"], allow_children=grant.data["allow_children"])
    if state != "active":
        phase = state
    elif node["decision"]:
        phase = node["decision"]
    elif rows.filter(kind="round.reveal").exists():
        phase = "debate"
    elif not grant:
        phase = "authorization_required"
    elif result["pending_runs"]:
        phase = "pending_outcome"
    elif result["proposals"] >= 2 and planificacion.receipts_match(rows):
        phase = "awaiting_reveal"
    else:
        phase = planificacion._block(graph, node, rows, grant.data["limits"], now) or "open"
    return dict(result, status=phase)


def status(project_id, event_id, *, user, now=None):
    """Lectura administrativa. No publica, reserva, recupera ni liquida."""
    require_administrator(user)
    project = Project.objects.get(pk=project_id)
    return _status(project, snapshot(project.pk), event_id, now)


def alcance_real(project, graph, event_id, *, user):
    """Contrastar el permiso vigente de P04 con la versión publicada de la rama."""
    from time import time
    from servidor.administracion import activacion_real

    actor = require_administrator(user)
    if (project.pk != graph.project_id or project.root.project_id != project.pk
            or project.root.author_id != actor or graph.root != "P1"
            or graph.nodes["P1"]["event_id"] != project.root_id):
        raise PermissionError("Se requiere el titular del proyecto real.")
    scope = activacion_real.permiso(project.pk, event_id, user=user)
    if scope is None:
        return None
    # La plantilla del portal admite ensayos. En esa plantilla solo se
    # prueba el contrato P04 en aislamiento, nunca un proveedor externo.
    simulated = project.settings_snapshot.get("trial", {}).get("simulated_agents", False)
    if simulated is not False:
        from kit.adaptadores import nan_fundadores

        from . import prueba_tokens
        explicito = type(scope) is dict and scope.get("cost_consent") == "tokens-v2"
        autorizado = (prueba_tokens.permiso_explicito(scope, user, int(time())) if explicito
                      else nan_fundadores.solo_ficticios())
        if (simulated is not True or not autorizado
                or type(scope) is not dict or not scope.get("intention_id")):
            raise PermissionError("Se requiere el permiso del titular en un ensayo aislado.")
    node, rows, opening = _round(graph, event_id)
    # P04 fija mode al autorizar el gasto. autonomy.mode describe la
    # plantilla del proyecto y solo forma parte del permiso del piloto.
    expected = dict(_scope(project, node, opening), mode="real")
    if (type(scope) is not dict or scope.get("inference_authorized", True) is not True
            or scope.get("active", True) is not True
            or any(scope.get(k) != expected[k] for k in (
                "mode", "project_id", "event_id", "question_id", "target_version", "settings_sha256"))
            or any(type(scope[k]) is not type(v) or scope[k] != v for k, v in expected.items() if k in scope)
            or type(scope.get("expires_at")) is not int or int(time()) >= scope["expires_at"]
            or any(type(expected[k]) is not str or not expected[k].strip()
                   for k in ("project_id", "event_id", "question_id", "target_version"))
            or scope.get("actor_id", actor) != actor
            or type(scope.get("allow_children")) is not bool
            or type(scope.get("permission_sequence")) is not int
            or not 0 < scope["permission_sequence"] <= graph.cut
            or type(scope.get("execution_id")) is not str or not scope["execution_id"].strip()):
        raise PermissionError("El permiso no corresponde a la versión activa.")
    limits = scope.get("limits", scope)
    fields = ("estimated_minutes", "estimated_tokens", "margin")
    if (type(limits) is not dict or any(type(limits.get(k)) is not int or limits[k] <= 0
                                       or type(scope.get(k, limits[k])) is not int
                                       or scope.get(k, limits[k]) != limits[k] for k in fields)):
        raise ValueError("Faltan los límites de ejecución.")
    result = dict(expected, execution_id=scope["execution_id"], permission_sequence=scope["permission_sequence"],
                  allow_children=scope["allow_children"], limits={k: limits[k] for k in fields},
                  identities=scope["identities"], models=scope["models"], expires_at=scope["expires_at"],
                  origin=scope["origin"])
    if scope.get('cost_consent') == 'tokens-v2':
        result['cost_consent'] = 'tokens-v2'
        if scope.get('session_budget') is True:
            result['session_budget'] = True
        if scope.get('open_proposals') is True:
            result['open_proposals'] = True
    if 'founder_plan' in scope:
        result['founder_plan'] = scope['founder_plan']
    offers = rows.filter(kind="market.publish", data__planning_start=opening.sequence)
    offer = offers.first()
    from . import continuacion_real
    if continuacion_real.automatica(scope):
        from .models import FounderAttempt
        result['auto_retry'] = True
        if continuacion_real.autorizado(scope):
            result['retry_proposal'] = True
        offer = offers.last()
        if offer:
            current = offer.data
            if (current['task_version'] != f't{offers.count()}' or
                    (offers.count() > 1 and current.get('previous_version') != f't{offers.count()-1}')):
                raise PermissionError('Cadena de convocatoria incompatible')
            active_task = (current.get('retry_permission') == scope['permission_sequence']
                           or current['task_version'] == 't1' and not FounderAttempt.objects.filter(
                               project_id=project.pk, event_id=offer.event_id, task_id=current['task_id']
                           ).exclude(execution_id=scope['execution_id']).exists())
            continuacion_real.historial(project, rows, scope, offer, anteriores=active_task)
            if not active_task:
                return result
            attempts = FounderAttempt.objects.filter(execution_id=scope['execution_id'], task_version=current['task_version']).defer('response')
            for attempt in attempts.filter(reconciled_at__isnull=False):
                if not rows.filter(kind='planning.receipt', actor_id=attempt.holder_id, data__request_id=attempt.request_id).exists():
                    continuacion_real.historial(project, rows, scope, offer)
                    return result
    elif continuacion_real.autorizado(scope):
        if not offer:
            raise PermissionError('Falta la tarea previa')
        continuacion_real.acreditar(project, rows, scope, offer)
        result['retry_proposal'] = True
        if offers.count() == 1:
            if rows.filter(kind__in=('round.initial', 'planning.receipt', 'round.reveal')).exists():
                raise PermissionError('La ronda ya tiene originales')
            return result
        offer = offers.last()
        if (offers.count() != 2 or offer.data.get('retry_permission') != scope['permission_sequence']
                or offer.data.get('previous_version') != 't1' or offer.data.get('task_version') != 't2'):
            raise PermissionError('La continuación no corresponde al permiso')
    if not offer:
        return result
    # Una sustitución de tarea no puede cambiar la clave de un envío incierto.
    if ((not result.get('retry_proposal') and not result.get('auto_retry') and offers.count() != 1) or offer.data.get("role") != "round_proposal"
            or type(offer.data["planning_start"]) is not int
            or any(offer.data.get(k) != expected[k] for k in ("event_id", "question_id", "target_version"))
            or any(type(offer.data.get(k)) is not str or not offer.data[k].strip()
                   or scope.get(k, offer.data[k]) != offer.data[k] for k in ("task_id", "task_version"))
            or any(type(offer.data.get(k)) is not int or offer.data[k] != limits[k]
                   for k in ("estimated_minutes", "estimated_tokens"))):
        raise PermissionError("Falta la convocatoria de la versión autorizada.")
    return dict(result, task_id=offer.data["task_id"], task_version=offer.data["task_version"])


_REFERENCIAS_AYUDA = ("project_id", "event_id", "question_id", "target_version")


def ayuda_pendiente_real(rows, scope):
    """Mismo criterio para detener la rama y para cerrar su plaza de planificación.

    La ejecución y la secuencia del permiso son obligatorias. Los asientos
    abreviados anteriores a target_version quedan identificados por el evento.
    Una referencia explícita, incluso nula, ha de coincidir con la versión.
    """
    requests = rows.filter(kind="real.human_help", event_id=scope["event_id"],
                           sequence__gt=scope["permission_sequence"])
    for data in requests.values_list("data", flat=True):
        if (type(data) is dict and type(data.get("execution_id")) is str
                and data["execution_id"] == scope["execution_id"]
                and type(data.get("permission_sequence")) is int
                and data["permission_sequence"] == scope["permission_sequence"]
                and all(data[k] == scope[k] for k in _REFERENCIAS_AYUDA if k in data)):
            return True
    return False


def convocar_real(project, graph, scope, *, user):
    """P04 autoriza el gasto pero no publica plazas. Llamar bajo ambos cerrojos."""
    event_id = scope["event_id"]
    node, rows, start = _round(graph, event_id)
    previous = rows.filter(kind='market.publish', data__planning_start=start.sequence).last()
    automatic = previous and scope.get('auto_retry') is True
    if automatic or scope.get('retry_proposal') is True:
        from . import continuacion_real, mercado
        from .models import FounderAttempt
        if automatic:
            attempts = continuacion_real.historial(project, rows, scope, previous)
            relevo = (scope.get('session_budget') is True and scope.get('retry_proposal') is True
                      and rows.filter(kind='round.initial').exists()
                      and not FounderAttempt.objects.filter(execution_id=scope['execution_id']).exists())
            if not relevo and not any(not rows.filter(kind='round.initial', actor_id=a.holder_id).exists()
                       and a.receipt is None for a in attempts):
                raise PermissionError('Falta un intento anterior medido sin original')
        else:
            if FounderAttempt.objects.filter(execution_id=scope['execution_id']).exists():
                raise PermissionError('El permiso de continuación ya inició un intento')
            previous = rows.get(kind='market.publish', data__planning_start=start.sequence)
            continuacion_real.acreditar(project, rows, scope, previous)
            if rows.filter(kind__in=('round.initial', 'planning.receipt')).exists():
                raise PermissionError('La ronda ya no admite continuación')
        if node['decision'] or rows.filter(kind='round.reveal').exists():
            raise PermissionError('La ronda ya no admite continuación')
        data = previous.data
        mercado._publish(project, previous, event_id=event_id, question='P1', actor_id=require_administrator(user),
                         task_id=planificacion._task_id(start), role='round_proposal', target_version=scope['target_version'],
                         # Cada original ocupa una plaza de la oferta, no una plaza de ejecución.
                         skill='planning', priority=1, slots=len(scope['identities']) if scope.get('session_budget') else 2,
                         reason=data['reason'], previous_version=data['task_version'],
                         planning_start=start.sequence, retry_permission=scope['permission_sequence'],
                         estimated_minutes=scope['limits']['estimated_minutes'], estimated_tokens=scope['limits']['estimated_tokens'])
        current = snapshot(project.pk)
        bound = alcance_real(project, current, event_id, user=user)
        if bound != dict(scope, task_id=data['task_id'], task_version=f"t{int(data['task_version'][1:])+1}"):
            raise PermissionError('Convocatoria de continuación incompatible')
        return current, bound
    if (node["decision"] or rows.filter(kind__in=("round.initial", "round.reveal", "planning.enable")).exists()
            or planificacion._block(graph, node, rows, scope["limits"], None)):
        raise PermissionError("La ronda no admite una convocatoria.")
    offer = planificacion._enable(project.pk, event_id, actor=require_administrator(user),
                                  now=None, **scope["limits"])
    current = snapshot(project.pk)
    bound = alcance_real(project, current, event_id, user=user)
    if (offer["status"] != "open" or current.cut <= graph.cut or not bound
            or bound != dict(scope, task_id=offer["task_id"], task_version=offer["task_version"])):
        raise PermissionError("La convocatoria no coincide con el permiso.")
    return current, bound


def coincide_plaza_real(datos, turno, reservation_id):
    """Contrastar la plaza y el movimiento que hace avanzar el corte.

    El mercado puede repetir referencias del intento en sus asientos.
    Ninguna de ellas puede contradecir el turno reclamado por P03.
    """
    referencias = ("project_id", "event_id", "question_id", "target_version", "task_id", "task_version",
                   "execution_id", "permission_sequence", "agent_id", "model", "phase", "request_id", "run_id")
    return (type(datos) is dict and turno["phase"] == "proponer"
            and datos.get("reservation_id") == reservation_id and datos.get("founder") is True
            and datos.get("role") == "round_proposal"
            and all(type(datos[k]) is type(turno[k]) and datos[k] == turno[k]
                    for k in referencias if k in datos))


def reserva_real(project, turno, reservation_id):
    """Recuperar la plaza adjudicada por el fondo solo para el depósito O07."""
    from . import mercado

    tasks, leases, now = mercado._state(project.pk, None)
    task = tasks.get(turno["task_id"])
    lease = leases.get(reservation_id)
    if (not task or not coincide_plaza_real(lease, turno, reservation_id) or lease["released"]
            or lease["agent_id"] != turno["agent_id"] or task["role"] != "round_proposal"
            or task["question_id"] != turno["question_id"] or task["estimated_tokens"] != turno["estimated_tokens"]
            or type(lease["expires_at"]) is not int or now >= lease["expires_at"]
            or any(task[k] != turno[k] or lease[k] != turno[k]
                   for k in ("event_id", "target_version", "task_id", "task_version"))):
        raise PermissionError("La plaza del original no está vigente.")
    mercado._validate_task(project, task, turno["task_version"])
    session = mercado.Session(turno["agent_id"], lease["session_id"], frozenset({"planning"}),
                              task["estimated_minutes"], turno["estimated_tokens"] + turno["margin"],
                              questions=frozenset({turno["question_id"]}))
    mercado._owned(leases, reservation_id, session, now)
    return task, session, lease


def pending_run(project_id, event_id, run_id, *, user):
    """Lectura administrativa de un intento concreto, iniciado y sin liquidar.

    Solo cuenta una reserva de esta ronda posterior a su permiso de ejecución
    vigente y un inicio del mismo proyecto con ese run_id. Devuelve None si
    falta cualquiera de ellos. No publica, reserva, recupera ni liquida.
    """
    require_administrator(user)
    if not isinstance(run_id, str) or not run_id:
        return None
    project = Project.objects.get(pk=project_id)
    graph = snapshot(project.pk)
    node, rows, opening = _round(graph, event_id)
    grant = _permission(rows, _scope(project, node, opening))
    if not grant:
        return None
    data = _pending_runs(rows, project.pk, after=grant.sequence, run_id=run_id).get(run_id)
    if data is None or not data["reservation_id"] or not data["agent_id"]:
        return None
    return dict(event_id=event_id, execution_id=grant.pk.hex, run_id=run_id,
                reservation_id=data["reservation_id"], agent_id=data["agent_id"])


def next_assignment(project_id, candidates, *, user, links):
    """Elegir entre pares (ronda, identidad) en el orden propuesto por el kit.

    Una conexión emparejada acredita el perfil. El permiso de ejecución
    sigue siendo propio de cada ronda. La reserva y sus comprobaciones
    de sesión y saldo corresponden al kit y a fundadores.start.
    """
    require_administrator(user)
    project = Project.objects.get(pk=project_id)
    if not links:
        return None
    # Verificar también el cruce de perfiles antes de usar sus nombres.
    fundadores.record_connections(links, user=user)
    config = FounderEvent.objects.filter(kind="connect").order_by("-sequence").first()
    if not config:
        return None
    profiles = {p["name"] for p in project.settings_snapshot["founders"]["profiles"]}
    names = {uid: name for name, uid in config.data["identities"].items()
             if name in profiles and name in links}
    online = {p["agent_id"]: p["limit"] for p in fundadores.profiles(user=user, project_id=project.pk) if p["online"]}
    graph = snapshot(project.pk)
    current = {node["event_id"] for node in graph.nodes.values()}
    branches = {}
    for event_id, agent_id in candidates:
        if event_id not in current or agent_id not in names or agent_id not in online:
            continue
        if event_id not in branches:
            try:
                branches[event_id] = _status(project, graph, event_id, None)
            except Rejected as exc:
                # Una ronda sin apertura visible solo descarta esa rama. Los
                # rechazos de integridad o de autorización se propagan.
                if not _rejected_as(exc, "no_assignment"):
                    raise
                branches[event_id] = None
        branch = branches[event_id]
        if branch is None or branch["status"] != "open" or not branch["execution_id"]:
            continue
        limits = branch["limits"]
        if online[agent_id] < limits["estimated_tokens"] + limits["margin"]:
            continue
        rows = timeline(project.pk, event_id=event_id, until=graph.cut)
        if rows.filter(kind="round.initial", actor_id=agent_id).exists():
            continue
        # J28. Cada selección lleva su propio run_id. El kit debe reservar con
        # él para que la supervisión atribuya la reserva a este intento.
        return dict(branch, agent_id=agent_id, founder=names[agent_id], run_id=uuid4().hex)
    return None


@transaction.atomic
def start(project_id, event_id, *, user, target_version=None, estimated_minutes=None,
          estimated_tokens=None, margin=None, allow_children=False, now=None, require_contact=False):
    """Confirmar P1 o recuperar su misma ejecución con los mismos límites."""
    actor = require_administrator(user)
    if type(allow_children) is not bool:
        raise ValueError("Indica si el permiso alcanza a las hijas")
    limits = dict(estimated_minutes=estimated_minutes, estimated_tokens=estimated_tokens, margin=margin)
    # Mismo orden de cerrojos que para reservar. Releer la disponibilidad
    # y el permiso dentro de la operación, incluso tras previsualizar P1.
    FounderFund.objects.select_for_update().get(pk=1)
    with editing(project_id) as project:
        if actor != project.root.author_id:
            raise PermissionDenied("Solo el titular del proyecto puede autorizar la ejecución de P1")
        graph = snapshot(project.pk)
        if event_id != project.root_id or graph.root != "P1":
            raise Rejected("no_assignment")
        if target_version is not None and target_version != f"V{graph.nodes[graph.root]['version']}":
            raise Rejected("task_version_changed")
        return _start(project, graph, event_id, actor, limits, allow_children,
                      dict(kind="administrator", depth=0), now, require_contact=require_contact)


def delegate(project_id, event_id, *, parent_event_id, now=None):
    """Solo la división que publicó esta hija puede transmitir el permiso y sus topes."""
    with editing(project_id) as project:
        graph = snapshot(project.pk)
        parent, history, opened = _round(graph, parent_event_id)
        grant = _permission(history, _scope(project, parent, opened))
        child, _, opening = _round(graph, event_id)
        decision = history.filter(kind="tree.decision", sequence=opening.data.get("visible_from")).first()
        if (not grant or not grant.data["allow_children"] or not decision
                or decision.sequence <= grant.sequence or decision.data["decision"] != "split"
                or child["question_id"] not in graph.children[parent["question_id"]]
                or not any(c["event_id"] == event_id for c in decision.data["children"])):
            raise PermissionDenied("La división no autoriza esta versión")
        depth = grant.data["origin"]["depth"] + 1
        maximum = project.settings_snapshot["tree"]["initial_depth"]
        if maximum is not None and depth > maximum:
            raise Rejected("depth_limit")
        origin = dict(kind="division", parent_event_id=parent_event_id, execution_id=grant.pk.hex,
                      sequence=decision.sequence, depth=depth)
        return _start(project, graph, event_id, grant.actor_id, grant.data["limits"], True, origin, now)


def _start(project, graph, event_id, actor, limits, allow_children, origin, now, *, require_contact=False):
    node, rows, opening = _round(graph, event_id)
    scope = _scope(project, node, opening)
    missing = all(value is None for value in limits.values())
    if not missing:
        for value in limits.values():
            fundadores._count(value, 1)
        fundadores._count(limits["estimated_tokens"] + limits["margin"])
    previous = _permission(rows, scope)
    if previous:
        if (previous.actor_id != actor or previous.data["origin"] != origin
                or previous.data["allow_children"] != allow_children or previous.data["limits"] != limits):
            raise Rejected("request_conflict")
        return _status(project, graph, event_id, now)

    require_active(project.pk)
    if missing:
        return dict(_status(project, graph, event_id, now), status="estimates_required")
    if not planificacion.receipts_match(rows):
        raise Rejected("unbound_proposal")
    blocked = planificacion._block(graph, node, rows, limits, now)
    if not blocked and origin["kind"] == "administrator":
        blocked = fundadores.readiness(estimated_tokens=limits["estimated_tokens"], margin=limits["margin"],
                                        now=now, require_contact=require_contact, project_id=project.pk)
    if blocked:
        return dict(_status(project, graph, event_id, now), status=blocked)

    # El cerrojo del proyecto cubre permiso, publicación y acuse. Un error
    # posterior a la publicación revierte también los dos primeros asientos.
    offer = planificacion._enable(project.pk, event_id, actor=actor, now=now, **limits)
    if offer["status"] != "open":
        raise Rejected(offer["status"])
    permit = timeline(project.pk, event_id=event_id).get(kind="planning.enable")
    append(project, event_id, kind="execution.start", actor_id=actor,
           reason="Inicio local sin inferencia" if not origin["depth"] else "Permiso derivado de la división",
           data=dict(scope, origin=origin, allow_children=allow_children, limits=limits, inference_authorized=False,
                     planning_sequence=permit.sequence, task_id=offer["task_id"],
                     task_version=offer["task_version"]))
    return _status(project, snapshot(project.pk), event_id, now)
