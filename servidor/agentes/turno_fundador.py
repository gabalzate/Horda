"""Propuestas de La Horda con el ejecutor emparejado y su doble local de ensayo."""

from django.core.exceptions import PermissionDenied

from kit import ejecutor, planificar
from kit.nucleo import instalar
from kit.nucleo.contadores import execution_id
from servidor.administracion.models import Project
from servidor.administracion.proyectos import require_administrator

from . import ejecucion, fundadores, intentos, mercado, planificacion, turno_local
from .contrato import Rejected
from .models import FounderAttempt


def _profile(directory, assignment, link, user, actor):
    name, agent = assignment["founder"], assignment["agent_id"]
    if type(link) is not ejecutor.Conexion or link.agent_id != agent:
        raise PermissionDenied("Falta la conexión de este fundador")
    card = link.ficha()
    if link._link["holder_id"] != actor:
        raise PermissionDenied("La conexión pertenece a otro titular")
    profiles = fundadores.profiles(user=user, project_id=assignment["project_id"])
    if not any(p["name"] == name and p["agent_id"] == agent and p["model"] == card["model"]
               and p["online"] for p in profiles):
        raise PermissionDenied("El perfil no coincide con el fundador conectado")
    directory = instalar.private(directory)
    client = planificar._client(directory / "distribucion")
    member = turno_local._Profile(assignment["project_id"], assignment["event_id"], client,
                                  directory / "kit", name.lower(), agent)
    return member, card["model"]


def _prior(scope, uid, run_id):
    """Una reconexión recupera únicamente el acuse de la sesión original."""
    attempt = FounderAttempt.objects.filter(run_id=run_id).first()
    if attempt is None:
        return None
    intentos._propio(attempt, scope["project_id"], uid["session"])
    if attempt.request_id != uid["request_id"] or any(getattr(attempt, k) != v for k, v in scope.items()):
        raise Rejected("request_conflict")
    if attempt.reconciled_at is None:
        return dict(state="uncertain")
    ack = intentos.recuperar_acuse(scope["project_id"], **uid)
    return dict(state="completed", sequence=ack["sequence"]) if ack else dict(state="not_deposited")


def _claim(scope, uid, run_id, actor, author):
    pid, eid = scope["project_id"], scope["event_id"]
    session = uid["session"]
    offer = mercado.select_task(pid, session=session, event_id=eid, task_id=scope["task_id"],
                                known_task_version=scope["task_version"])
    if offer.get("recheck_required") or offer["target_version"] != scope["target_version"]:
        raise Rejected("task_version_changed")
    return intentos.iniciar_y_reclamar(**scope, **uid, run_id=run_id, slot_id=offer["slot_ids"][0],
                                       actor=actor, author=author)


def propose(directory, assignment, link, provider, *, user):
    """Un turno de run_local_turn. La selección no concede permiso para inferencia real."""
    run_id = assignment["run_id"]
    execution_id(run_id)
    actor = require_administrator(user)
    pid, eid = assignment["project_id"], assignment["event_id"]
    project = Project.objects.select_related("root").get(pk=pid)
    intentos.comprobar_titular(project, eid, assignment["execution_id"], actor)
    member, model = _profile(directory, assignment, link, user, actor)
    grant = ejecucion.status(pid, eid, user=user)
    fields = (*intentos.AMBITO, "question_id", "limits", "origin", "settings_sha256", "start")
    if (assignment["status"] != "open" or assignment["inference_authorized"] is not False
            or not grant["execution_id"] or any(assignment[k] != grant[k] for k in fields)):
        raise Rejected("execution_version_changed")

    scope = {k: grant[k] for k in intentos.AMBITO}
    limits = grant["limits"]
    session = mercado.Session(link.agent_id, "local-" + run_id, frozenset({"planning"}),
                              limits["estimated_minutes"], limits["estimated_tokens"] + limits["margin"],
                              questions=frozenset({grant["question_id"]}))
    uid = dict(session=session, request_id="original-" + run_id)

    with instalar.active_profile(member.destination, session.agent_id):
        member.verify("planning_assignment", {})
        prior = _prior(scope, uid, run_id)
        if prior is not None:
            return prior
        if grant["status"] != "open":
            return dict(state=grant["status"])
        if FounderAttempt.objects.filter(execution_id=grant["execution_id"], holder_id=session.agent_id,
                                         reconciled_at__isnull=False, receipt__isnull=True).exists():
            return dict(state="not_deposited")

        def claim(project_id, *, request_id):
            if (project_id, request_id) != (pid, uid["request_id"]):
                raise Rejected("request_conflict")
            info = member.profile.info
            author = dict(agent_id=session.agent_id, alias=assignment["founder"], kit_version=info["kit_version"],
                          technology=dict(info["technology"], model=model))
            return _claim(scope, uid, run_id, actor, author)

        # proponer valida el doble y su modelo antes de reclamar. El proveedor se
        # ejecuta cuando el intento ya quedó persistido fuera de la transacción.
        response = planificar.model_proposal(
            link, provider, claim, project_id=pid, event_id=eid, permission=grant, request_id=uid["request_id"],
            read=lambda p, e: planificacion.assignment(p, e, session.agent_id))
        if response["status"] != "open":
            return dict(state=response["status"])
        result = response["result"]
        if result is None:
            return _prior(scope, uid, run_id) or dict(state="uncertain")
        if result["state"] == "uncertain":
            intentos.marcar_incierto(pid, **uid)
            return dict(state="uncertain")
        return intentos.finalizar_intento(pid, **uid, result=result)


def perfiles_reales(project_id, event_id, *, user, nombres=("Atlas", "Nara")):
    """El canal privado acredita las dos identidades. La respuesta no elige autor."""
    from time import time
    from servidor.administracion import activacion_real
    from servidor.administracion.moderacion import channel_restricted
    from .conexion_real import modelos_proyecto
    from .models import FounderEvent

    models = modelos_proyecto(project_id)
    cards = activacion_real.presencia(project_id, user=user)
    if type(cards) is not list:
        raise PermissionError("Faltan los perfiles del modo real.")
    pair = {}
    for card in cards:
        if type(card) is not dict or card.keys() != {"name", "model", "agent_id", "expires_at"}:
            raise ValueError("Acreditación incompleta.")
        name = card["name"]
        if name not in models:
            raise PermissionError("Perfil ajeno al modo real.")
        agent = card["agent_id"]
        if (name in pair or type(agent) is not str or not agent.strip()
                or card["model"] != models[name] or type(card["expires_at"]) is not int
                or card["expires_at"] <= int(time()) or not FounderEvent.owns_identity(agent)
                or channel_restricted(project_id, event_id, agent)):
            raise PermissionError("Perfil desconectado o restringido.")
        pair[name] = (agent, card["model"])
    if set(pair) != set(nombres) or len({p[0] for p in pair.values()}) != len(nombres):
        raise PermissionError("Se requieren dos fundadores distintos y acreditados.")
    return tuple(pair[n] for n in nombres)


def comprobar_transporte(transporte):
    """Conservar la operación y sus delegados desde antes de reclamar el turno."""
    from inspect import getattr_static
    from types import MethodType
    from kit.adaptadores import nan_fundadores

    # P01 mantiene bloqueada la producción mientras falten sus requisitos.
    # Una marca local por sí sola tampoco acredita el destino de un parcial.
    from herramientas import produccion_nan
    if type(transporte) is produccion_nan.Cuenta:
        return transporte
    marca = transporte.__func__ if type(transporte) is MethodType else transporte
    if nan_fundadores.solo_ficticios():
        try:
            local = (getattr_static(marca, "local_only", None) is True
                     and getattr(transporte, "local_only", None) is True)
        except Exception:
            local = False
        if not local:
            raise PermissionError("Transporte no habilitado en este entorno.")
    vinculo = nan_fundadores._vinculo_ficticio(transporte)
    if vinculo is None:
        raise PermissionError("Transporte no habilitado en este entorno.")
    return vinculo


def peticion_real(turno, context):
    """Acotar la salida sin gastar el margen ni tratar la previsión como medición."""
    import json
    from copy import deepcopy
    from kit.adaptadores import nan_fundadores
    from servidor.investigacion import deliberacion

    prepare = {"proponer": deliberacion.proponer, "criticar": deliberacion.criticar,
               "decidir": deliberacion.decidir}
    if not callable(deliberacion.interpretar):
        raise ValueError("Falta el intérprete de deliberación.")
    messages = prepare[turno["phase"]](deepcopy(context))
    if turno.get('correccion'):
        messages[0]['content'] += ' ' + turno['correccion']
    # Previsión conservadora por byte del sobre JSON, sin atribuir una
    # tokenización o una tarifa al proveedor. El fondo reserva el total.
    entry = len(json.dumps(messages, ensure_ascii=True, allow_nan=False).encode())
    maximum = turno["estimated_tokens"] - entry
    if maximum <= 0:
        raise ValueError("La previsión no cubre la entrada y la respuesta.")
    return nan_fundadores.validar_peticion(dict(
        model=turno["model"], messages=messages, max_tokens=maximum, request_id=turno["request_id"],
        **({"effort": turno["effort"]} if "effort" in turno else {})))


def completar_real(request, *, transporte, vinculo=None):
    """Único punto de salida. Ningún reintento ante un resultado incierto."""
    from django.db import transaction
    from kit.adaptadores import nan_fundadores

    actual = comprobar_transporte(transporte)
    if ((vinculo is not None and not nan_fundadores.mismo_vinculo(vinculo, actual))
            or transaction.get_connection().in_atomic_block or not transaction.get_autocommit()):
        raise PermissionError("El envío no está autorizado.")
    try:
        # P01 vuelve a comprobar el destino en el hilo de envío. Debe ver
        # la petición que recibe el transporte para detectar sustituciones.
        return nan_fundadores.completar(request, transporte=transporte)
    except nan_fundadores.SalidaInvalida as exc:
        # Solo este fallo acredita consumo. Un plazo vencido o una respuesta
        # sin correlación mantienen la reserva pendiente, incluso con texto.
        if exc.usage is None:
            raise
        return dict(model=request["model"], content=None, usage=exc.usage)
