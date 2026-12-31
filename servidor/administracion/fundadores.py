"""Administración local de los límites por modelo e inicio expreso desde P1.

El inicio simulado (start) y el modo real (connect_real, prepare_real, start_real y
revoke_real) usan rutas, campos y permisos distintos. Ninguno concede el otro.
"""
from datetime import UTC, datetime
from functools import cache
import os
import re
from types import SimpleNamespace

from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.functional import SimpleLazyObject
from django.utils.translation import get_language
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_POST

from servidor.agentes import catalogo, ejecucion, fundadores
from servidor.agentes.contrato import Rejected
from servidor.agentes.mercado import Session
from servidor.agentes.participacion import leaf_offers
from servidor.investigacion.acciones import timeline
from servidor.investigacion.rondas import planning_permit
from . import activacion_real
from .activacion_real import _contact_expiry
from .configuracion import POR_IDENTIDAD
from .modelos_plan import MODELS
from .models import Project
from .proyectos import NotAuthorized, require_administrator, require_owner


def _fields(post, required, optional=()):
    keys = set(post) - {"csrfmiddlewaretoken"}
    if (not required <= keys <= required.union(optional)
            or any(len(post.getlist(key)) != 1 for key in keys)):
        raise ValueError


def _amount(value, minimum=0):
    if not re.fullmatch("[0-9]{1,19}", value):
        raise ValueError
    return fundadores._count(int(value), minimum)


def _instant(value):
    return int(datetime.strptime(value, "%Y-%m-%dT%H:%M").replace(tzinfo=UTC).timestamp())


def _connect(post, user):
    models = catalogo.profiles()
    _fields(post, {"period_start", "period_end",
                   *(prefix + name for name in models for prefix in ("identity_", "limit_"))}, {"daily_tokens"})
    identities = {name: post["identity_" + name].strip() for name in models}
    if any(not re.fullmatch("[0-9a-f]{64}", uid) for uid in identities.values()):
        raise ValueError
    limits = {uid: _amount(post["limit_" + name]) for name, uid in identities.items()}
    daily = _amount(post["daily_tokens"]) if "daily_tokens" in post else POR_IDENTIDAD
    rates = {model: dict(version="manual", input=0, cache=0, output=0) for model in models.values()}
    return fundadores.connect(user=user, identities=identities, daily_tokens=daily,
                              individual=limits, period_start=_instant(post["period_start"]),
                              period_end=_instant(post["period_end"]), rates=rates,
                              included_micros=0, included_only=True, require_contact=True,
                              reason="Límites por perfil del kit local sin inferencia")


def _project(project_id):
    return get_object_or_404(Project.objects.select_related("root"), pk=project_id)


def _read(query, **arguments):
    """Consulta del libro para orientar. None si no se pudo leer.

    Una lectura fallida nunca equivale a un fondo ausente ni a un saldo de cero. La falta de
    autorización no es un fallo de lectura y se propaga.
    """
    try:
        return query(**arguments)
    except NotAuthorized:
        raise
    except (Rejected, PermissionError, *BOOK_ERRORS):
        return None


# Estados que emite fundadores.summary. Cualquier otro deja el fondo sin comprobar.
FUND_STATUSES = frozenset({"unconfigured", "expired", "suspended", "active", "expiring", "exhausted"})
SUMMARY_AMOUNTS = ("available_tokens", "reserved_tokens", "confirmed_tokens")
SUMMARY_PERIOD = ("period_start", "period_end")
# Mismo umbral que fundadores.summary. Con este margen exacto el estado ya es expiring.
EXPIRING_MARGIN = 86400


def _period_matches(status, end, before, after):
    """El estado es posible en algún instante de lectura entre before y after.

    El vencimiento, la suspensión y el agotamiento prevalecen sobre el umbral de 24 horas.
    """
    if status == "expired":
        return end <= after
    if status == "active":
        return end - before > EXPIRING_MARGIN
    return before < end and (status != "expiring" or end - after <= EXPIRING_MARGIN)


def _checked_summary(user):
    """Resumen del fondo con un estado reconocido y los datos que usa el portal.

    Un resumen incompleto, desconocido o contradictorio provoca una excepción de BOOK_ERRORS. _read lo
    trata entonces como una lectura fallida, tanto al mostrar la página como antes de guardar topes.
    El vencimiento prevalece sobre la suspensión. unconfigured no acredita por sí solo la ausencia del
    fondo. Quien la necesite debe corroborarla en el libro con _summary_contradicts.

    El resumen no publica su instante de lectura. Queda entre before y after, así que el periodo puede
    vencer o cruzar el umbral de 24 horas durante la consulta sin que un resumen correcto se tome por
    contradictorio. Véase _period_matches.
    """
    before = activacion_real._now(None)
    balance = fundadores.summary(user=user)
    after = activacion_real._now(None)
    if not isinstance(balance, dict):
        raise ValueError("Resumen del fondo no válido")
    status, suspended = balance["status"], balance["suspended"]
    start, end = (balance[field] for field in SUMMARY_PERIOD)
    if type(status) is not str or status not in FUND_STATUSES:
        raise ValueError("Estado del fondo desconocido")
    # La gestión muestra ambos máximos incluso antes del alta del fondo.
    for field, ceiling in (("max_sessions", 2), ("max_credits", 140)):
        value = balance[field]
        if type(value) is not int or not 0 < value <= ceiling:
            raise ValueError("Máximo del fondo no válido")
    if status == "unconfigured":
        # La ausencia tiene una sola representación. Una suspensión sin fondo delata un libro incoherente.
        available = balance["available_tokens"]
        valid = (start is None and end is None and balance["daily_founder_tokens"] is None
                 and type(available) is int and available == 0 and suspended is False)
    else:
        daily = balance["daily_founder_tokens"]
        valid = ((daily is None or type(daily) is int and daily >= 0)
                 and type(start) is int and type(end) is int and 0 < start < end and start <= after
                 and _period_matches(status, end, before, after)
                 and type(suspended) is bool
                 and (status == "expired" or suspended is (status == "suspended"))
                 and all(type(balance[field]) is int and balance[field] >= 0 for field in SUMMARY_AMOUNTS))
    if not valid:
        raise ValueError("Resumen del fondo contradictorio o incompleto")
    return balance


def _summary_contradicts(balance, link):
    """El resumen validado y el libro no describen el mismo fondo, o solo uno de los dos lo contiene.

    Común a la consulta y al POST. link es una lectura terminada de _link_reader. La vigencia en el
    instante del libro la comprueba _current_binding. El tope diario del resumen es el que muestra el
    portal y el del libro, el que valida los topes del proyecto. Si difieren, ninguno queda acreditado.
    """
    config = link[0]
    if config is None:
        return balance["status"] != "unconfigured"
    return (not isinstance(config, dict) or balance["status"] == "unconfigured"
            or "daily_tokens" not in config
            or (config["daily_tokens"] != POR_IDENTIDAD if balance["daily_founder_tokens"] is None
                else config["daily_tokens"] != balance["daily_founder_tokens"])
            or any(balance[field] != config.get(field) for field in SUMMARY_PERIOD))


def _contradicted(balance, link):
    """Las dos lecturas terminaron y se contradicen. Una lectura fallida, None, no prueba nada."""
    return balance is not None and link is not None and _summary_contradicts(balance, link)


def _unverified(balance, link):
    """El fondo figura sin comprobar. Ni el modo real ni el ensayo local pueden ofrecer acciones con él.

    Sin una lectura del libro, solo un resumen vencido o suspendido conserva su prioridad, como en _real_fund.
    """
    if balance is None:
        return True
    if link is None:
        return balance["status"] not in ("expired", "suspended")
    return _summary_contradicts(balance, link)


def _summary_reader(user):
    """Resumen validado que se consulta una sola vez, al necesitarlo, y se comparte en la respuesta.

    Dos lecturas podrían mostrar a la vez un bloqueo y el formulario que ese bloqueo impide.
    """
    return cache(lambda: _read(_checked_summary, user=user))


# El vínculo de un proyecto puede sustituir los modelos del catálogo local.
# Solo estos dos pares del contrato del modo real son públicos en el portal.
REAL_MODELS = {"Atlas": "deepseek-v4-flash", "Nara": "qwen4-max"}


def _checked_profiles(user, project_id, *, period_end=None):
    """Validar las fichas antes de contarlas, contrastarlas o mostrarlas en el portal.

    El ensayo y el modo real comparten la comprobación de vigencia. _real_presence
    contrasta además la identidad y el modelo con el vínculo del periodo.
    """
    from kit import cliente

    entries = fundadores.profiles(user=user, project_id=project_id)
    if type(entries) is not list:
        raise ValueError("Lista de fichas no válida")
    now = activacion_real._now(None)
    local = catalogo.profiles()
    cards = activacion_real._fichas_por_nombre(entries)
    checked = []
    for name, card in cards.items():
        model, uid = card["model"], card["agent_id"]
        online, last, limit = card["online"], card["last_seen"], card.get("limit")
        if (type(model) is not str or not model.strip()
                or (limit is not None and (type(limit) is not int or limit < 0))):
            raise ValueError("Ficha de fundador incoherente")
        if type(online) is not bool or (online and (not uid or last is None)):
            raise ValueError("Presencia de fundador incoherente")
        expired = False
        if last is not None:
            contact = cliente.contact_time(last)
            if not isinstance(contact, datetime):
                raise ValueError("Contacto de fundador no válido")
            if contact.timestamp() > now:
                if period_end is None or contact.timestamp() < period_end:
                    raise ValueError("Contacto de fundador posterior a la lectura")
                # El historial del periodo excluye los contactos posteriores al cierre.
                card = dict(card, online=False, last_seen=None)
            expired = _contact_expiry(contact) <= now
            if online and expired:
                raise ValueError("Ficha en línea con contacto caducado")
        if model != local.get(name) and (project_id is None or model not in MODELS
                                         or model != activacion_real.plan_real.modelos_proyecto(project_id).get(name)):
            if not expired:
                raise ValueError("Modelo de fundador no reconocido")
            # Un contacto antiguo puede documentar un cambio de modelo. Conservar
            # la discrepancia para el diagnóstico sin publicar el valor anterior.
            model = None
        checked.append(dict(card, model=model))
    if not REAL_MODELS.keys() <= cards.keys():
        raise ValueError("Faltan fichas de fundadores")
    return checked


def _profiles_reader(project, user, *, period_end=None):
    """Compartir una sola lectura validada, incluso si falla, durante esta respuesta."""
    project_id = project.pk if project else None
    return cache(lambda: _read(_checked_profiles, user=user, project_id=project_id, period_end=period_end))


def start_info(project, user):
    """Mostrar el permiso vigente y, si ya hay convocatoria manual, sus previsiones."""
    try:
        grant = ejecucion.status(project.pk, project.root_id, user=user)
    except (Rejected, *BOOK_ERRORS):
        return None
    if grant["status"] == "authorization_required":
        rows = timeline(project.pk, event_id=project.root_id, until=grant["cut"])
        previous = planning_permit(rows, grant["start"])
        if previous:
            grant["previous"] = previous.data
    return grant


# J33 · Etapas del sondeo posteriores al inicio, en orden y sobre el mismo proyecto.
STAGES = (("activity", "round.initial"), ("critique", "round.comment"), ("offer", "market.publish"))
PROGRESS_KINDS = ("execution.start", "round.start", "round.reveal", "tree.decision",
                  *(kind for _, kind in STAGES))
OFFER_FIELDS = ("task_id", "task_version", "target_version")
LEAF_FIELDS = (*OFFER_FIELDS, "leaf_cut", "skill", "role", "estimated_minutes", "estimated_tokens")


def _chronology(project_id, cut):
    """Eventos del proyecto que intervienen en el sondeo, en orden y hasta el corte."""
    return list(timeline(project_id, until=cut).filter(kind__in=PROGRESS_KINDS).order_by("sequence"))


def _offer(project_id, root_id, row, visible):
    """J33 · Hoja del catálogo J29 en el primer corte visible de la publicación.

    La raíz nunca cuenta. La hoja debe figurar como vigente al publicarse, con el mismo
    evento, versiones, corte de hoja y condiciones de la tarea.
    """
    data = row.data
    if (row.event_id == root_id or not isinstance(data, dict)
            or not all(isinstance(data.get(field), str) and data[field] for field in OFFER_FIELDS)):
        return None
    try:
        # Perfil de consulta con la capacidad y los recursos que declara la propia oferta.
        session = Session("visitante", "consulta", frozenset({data["skill"]}),
                          max(60, data["estimated_minutes"]), data["estimated_tokens"])
        leaves = leaf_offers(project_id, session=session, until=visible)["leaves"]
        return next((leaf for leaf in leaves if isinstance(leaf, dict)
                     and leaf.get("event_id") == row.event_id and leaf.get("question_id") == data["question_id"]
                     and all(leaf[field] == data[field] for field in LEAF_FIELDS)), None)
    except (KeyError, TypeError, ValueError, Rejected):
        return None


CRITIQUE = ("round.initial", "round.initial", "round.reveal", "round.comment")


def _critique(rows):
    """Primera crítica tras dos originales y su apertura conjunta dentro de una misma ronda.

    Una convocatoria nueva reinicia solo la búsqueda de la crítica pendiente.
    """
    found = 0
    last = 0
    for row in rows:
        if row.kind == "round.start":
            found = 0
            last = row.sequence
        elif row.sequence > last and row.kind == CRITIQUE[found]:
            # Una fila repetida no acredita un segundo original ni la apertura conjunta.
            last = row.sequence
            found += 1
            if found == len(CRITIQUE):
                return row
    return None


def progress(project_id, grant=None, *, root_id=None):
    """Leer el corte del permiso de P1. Solo la oferta puede proceder de una hija."""
    steps = [dict(stage=stage, reached=False, sequence=None, task_id=None, task_version=None)
             for stage, _ in (("start", None), *STAGES)]
    state = dict(steps=steps, complete=False, atomic=False)
    if (not grant or not grant.get("execution_id") or grant.get("status") == "authorization_required"
            or grant.get("project_id", project_id) != project_id):
        return state
    if root_id is None:
        root_id = Project.objects.filter(pk=project_id).values_list("root_id", flat=True).first()
    if root_id is None or grant.get("event_id", root_id) != root_id:
        return state

    cut = grant.get("cut")
    if type(cut) is not int or cut < 1:
        return state
    rows = _chronology(project_id, cut)
    root = [row for row in rows if row.event_id == root_id]
    # Un permiso anterior no acredita los aportes de otra ejecución de P1.
    permission = next((row for row in reversed(root) if row.kind == "execution.start"), None)
    # ejecucion.status identifica el permiso por el UUID del asiento, no por
    # un identificador declarado en los datos del inicio o de su origen.
    if (permission is None or permission.pk.hex != grant["execution_id"]
            or not isinstance(permission.data, dict)
            or permission.data.get("project_id") != project_id or permission.data.get("event_id") != root_id
            or permission.data.get("target_version") != grant.get("target_version")):
        return state
    steps[0].update(reached=True, sequence=permission.sequence)

    # La convocatoria puede preceder al permiso. El suelo lo fija la ronda vigente al
    # concederlo, o la primera abierta después. Ambas quedan fijas al avanzar el corte, de
    # modo que otra convocatoria posterior de P1 no reinicia los hitos ya acreditados.
    openings = [row for row in root if row.kind == "round.start"]
    opening = (next((row for row in reversed(openings) if row.sequence <= permission.sequence), None)
               or next((row for row in openings if row.sequence > permission.sequence), None))
    if opening is None:
        return state
    floor = max(permission.sequence, opening.sequence)
    start = grant.get("start")
    if start is not None:
        if type(start) is not int:
            return state
        floor = max(floor, start - 1)
    current = [row for row in root if row.sequence > floor]
    # Una raíz atómica puede tener su propia convocatoria. No habrá una
    # oferta de una hija que justifique mantener el sondeo de la división.
    decision = next((row for row in reversed(current) if row.kind == "tree.decision"), None)
    state["atomic"] = decision is not None and decision.data.get("decision") == "atomic"

    first = next((row for row in current if row.kind == "round.initial"), None)
    if first is None:
        return state
    steps[1].update(reached=True, sequence=first.sequence)
    # El primer original ya es actividad. La crítica requiere la apertura conjunta.
    comment = _critique(current)
    if comment is None:
        return state
    steps[2].update(reached=True, sequence=comment.sequence)
    if (decision is None or decision.sequence <= comment.sequence
            or decision.data.get("decision") != "split"):
        return state
    # Un lote se hace visible en bloque. En caso de empate se conserva el
    # orden de publicación. No adelantar una etapa a un corte ya mostrado.
    offers = []
    for row in rows:
        if (row.sequence <= decision.sequence or row.kind != "market.publish"
                or not isinstance(row.data, dict) or "leaf_cut" not in row.data):
            continue
        visible = row.data.get("visible_from", row.sequence)
        if type(visible) is int and row.sequence <= visible <= cut:
            offers.append((visible, row))
    for visible, row in sorted(offers, key=lambda pair: pair[0]):
        leaf = _offer(project_id, root_id, row, visible)
        if leaf is not None:
            steps[3].update(reached=True, sequence=visible, question_id=leaf["question_id"],
                            task_id=leaf["task_id"], task_version=leaf["task_version"])
            state["complete"] = True
            break
    return state


# 13C · Explicación de cada bloqueo del modo real, en español y en inglés.
REAL_REASONS = {
    "profiles_unavailable": (
        "Falta la configuración de Atlas y Nara para el modo real en este proyecto.",
        "The real-mode setup for Atlas and Nara is missing in this project."),
    "profiles_offline": (
        "Atlas y Nara deben estar conectados a la vez. Abre el ejecutor privado y vuelve a comprobar.",
        "Atlas and Nara must both be connected. Open the private runner and check again."),
    # Propio del portal. activacion_real devuelve profiles_offline también si no pudo leer el libro.
    "presence_unchecked": (
        "No se pudo comprobar si Atlas y Nara están conectados. Vuelve a pulsar Preparar lanzamiento antes de reconectarlos.",
        "Could not check whether Atlas and Nara are connected. Select Prepare launch again before reconnecting them."),
    # Propio del portal. El rechazo de un POST y la lectura posterior de la misma página se contradicen.
    "presence_inconclusive": (
        "La lectura de la conexión de Atlas y Nara no fue concluyente y la solicitud no se aplicó. "
        "Revisa el estado actual y vuelve a intentarlo.",
        "The connection check for Atlas and Nara was inconclusive and the request was not applied. "
        "Review the current status and try again."),
    # Propio del portal. El libro del fondo no se pudo leer.
    "fund_unchecked": (
        "No se pudo leer el control. El inicio queda bloqueado hasta poder comprobarlo.",
        "Could not read the configuration. Starting is blocked until it can be checked."),
    # Propios del portal. El resumen del fondo desmiente un diagnóstico anterior favorable.
    "fund_expired": (
        "El periodo del control terminó. El inicio queda bloqueado hasta que haya un control vigente.",
        "The configuration period has ended. Starting is blocked until there is a current configuration."),
    "fund_suspended": (
        "El control está suspendido. El inicio queda bloqueado hasta resolver los usos pendientes.",
        "The configuration is suspended. Starting is blocked until pending usage is resolved."),
    # Propio del portal. El libro contiene un fondo que no sirve todavía para este proyecto.
    "fund_incomplete": (
        "El control actual no está completo para este proyecto. Revisa el periodo, el saldo, los topes, las identidades "
        "y el vínculo en el ejecutor privado antes de guardar los límites aquí.",
        "The current configuration is not complete for this project. Check its period, balance, limits, identities "
        "and project link in the private runner before saving limits here."),
    "not_connected": (
        "Fija los límites diarios de Atlas y Nara.",
        "Set the daily limits for Atlas and Nara."),
    "connection_changed": (
        "La conexión guardada no supera la comprobación con el control. La causa puede estar en los topes, "
        "las identidades, los modelos o la tarifa. Revisa los pasos pendientes.",
        "The saved connection does not pass the check against the configuration. The cause may be the limits, "
        "identities, models or rates. Review the pending steps."),
    "execution_version_changed": (
        "P1 cambió de versión. Vuelve a cargar la página.",
        "P1 has a new version. Reload the page."),
    "round_closed": (
        "La ronda de P1 no está abierta o ya tiene propuestas. El modo real necesita una ronda abierta y sin propuestas.",
        "The P1 round is not open or already has proposals. Real mode needs an open round without proposals."),
    "budget_unavailable": (
        "Falta el control de gasto del modo real.",
        "Real-mode spending control is missing."),
    "budget_invalid": (
        "El control de gasto devolvió una respuesta no válida.",
        "Spending control returned an invalid response."),
    "budget_blocked": (
        "El control de gasto mantiene bloqueado el modo real.",
        "Spending control is keeping real mode blocked."),
    "project_profiles_missing": (
        "Falta vincular el control del modo real a este proyecto.",
        "The real-mode configuration is not linked to this project."),
    "fund_not_configured": (
        "Falta un control vigente para el modo real.",
        "Real mode has no current configuration."),
    "cannot_prevent_top_up": (
        "Falta acreditar que el proveedor no hará recargas.",
        "There is no proof that the provider will not top up."),
    "token_limit": (
        "Los límites de tokens no cubren la previsión y el margen.",
        "The token limits do not cover the estimate and margin."),
    "session_limit": (
        "No hay sesiones propias libres.",
        "No founder sessions are free."),
    "cap_not_guaranteed": (
        "No se puede garantizar el tope de tokens.",
        "The token cap cannot be guaranteed."),
    "intention_required": (
        "Falta la confirmación. Prepara el inicio de nuevo.",
        "The confirmation is missing. Prepare the start again."),
    "intention_unknown": (
        "Esa confirmación no pertenece a este proyecto. Prepara el inicio de nuevo.",
        "That confirmation does not belong to this project. Prepare the start again."),
    "intention_stale": (
        "Las condiciones cambiaron después de prepararlo. Revísalas y prepara el inicio de nuevo.",
        "Conditions changed after you prepared it. Review them and prepare the start again."),
    "intention_used": (
        "Esa confirmación ya se usó y su permiso no está vigente. Prepara el inicio de nuevo.",
        "That confirmation was already used and its permission is no longer valid. Prepare the start again."),
    "permission_revoked": (
        "Ese permiso está revocado. Para autorizar otra vez, prepara un inicio nuevo.",
        "That permission was revoked. To authorize again, prepare a new start."),
    "request_conflict": (
        "La solicitud no coincide con el alcance preparado o vigente.",
        "The request does not match the prepared or current scope."),
    "paused": (
        "El proyecto está en pausa.",
        "The project is paused."),
    "limits": (
        "Indica un límite entero positivo por identidad.",
        "Enter a positive whole-number limit for each identity."),
    # Propio del portal. La solicitud de topes no coincide con el fondo vigente.
    "limits_mismatch": (
        "Los topes enviados o las identidades conectadas no coinciden con el control vigente. No se guardó ningún cambio. "
        "Pulsa Preparar lanzamiento e introduce los mismos valores que en la ficha del control.",
        "The submitted limits or connected identities do not match the current configuration. No changes were saved. "
        "Select Prepare launch and enter the same values as in the configuration details."),
    # Propio del portal. El contraste bajo bloqueo rechazó los topes, pero una lectura posterior no halla diferencias.
    "concurrent_change": (
        "El control o la conexión de Atlas y Nara cambiaron mientras se guardaban los topes. La solicitud no se aplicó. "
        "Revisa el estado actual y vuelve a intentarlo.",
        "The configuration or the connection of Atlas and Nara changed while the limits were being saved. "
        "The request was not applied. Review the current status and try again."),
    "estimates": (
        "Indica al menos 2 tokens por turno, dentro de tus límites.",
        "Enter at least 2 tokens per turn within your limits."),
    "request": (
        "La solicitud no es válida. Vuelve a cargar la página.",
        "The request is not valid. Reload the page."),
}
REAL_ERRORS = (NotAuthorized, PermissionError, Rejected)

# F04 · Lista cerrada de rechazos tarifarios del control de gasto. Nunca se deduce del texto de un
# código. Uno ausente de la lista deja el fondo sin verificar. Ampliarla solo con códigos que emita
# presupuesto_real, que usa unverified_rate. rates_unverified se conserva por compatibilidad.
RATES_CODES = frozenset({"rates_unverified", "unverified_rate"})
RATES_TEXT = (
    "Tarifa pendiente. Falta una referencia verificada y vigente para los dos modelos.",
    "Rates pending. A verified, current reference is missing for the two models.")
# Con estos códigos el fondo no sirve para el modo real aunque exista.
FUND_CODES = frozenset({"fund_not_configured", "project_profiles_missing", "cannot_prevent_top_up",
                        "budget_unavailable", "budget_invalid", "budget_blocked"})
# Motivos con una causa propia del proyecto. El control de gasto también podría emitirlos, así que
# el código no acredita su origen. _own_reason exige que la causa se confirme.
PRIOR_REASONS = frozenset({"execution_version_changed", "profiles_unavailable", "profiles_offline",
                           "presence_unchecked", "presence_inconclusive", "fund_unchecked", "fund_expired",
                           "fund_suspended", "fund_incomplete", "not_connected", "connection_changed",
                           "round_closed", "paused"})
# Situaciones del fondo que impiden usarlo aunque el resto del diagnóstico sea favorable, y su código público.
FUND_BLOCKS = {"unchecked": "fund_unchecked", "expired": "fund_expired", "suspended": "fund_suspended"}
# Afirman algo sobre un permiso, una confirmación o un formulario enviado. Una consulta nunca los origina,
# así que en ella solo pueden venir del control de gasto. En un POST, _own_request exige acreditarlos.
REQUEST_CODES = frozenset({"permission_revoked", "intention_used", "intention_required", "intention_unknown",
                           "intention_stale", "request_conflict", "limits", "limits_mismatch",
                           "concurrent_change", "estimates", "request"})
# Remiten a unos topes que no se pueden guardar con el fondo bloqueado. El bloqueo los sustituye, tanto en la
# consulta como en la alerta de un POST.
FUND_DEFERRED = frozenset({"not_connected", "connection_changed"})
# Afirman que falta el fondo o su vínculo. Si la página no pudo leer el fondo, no los repite como un hecho.
FUND_ABSENCE = frozenset({"fund_not_configured", "project_profiles_missing"})
# Contrato de diagnóstico público. Lista cerrada de códigos con explicación propia. Los de PRIOR_REASONS y
# REQUEST_CODES exigen además una causa confirmada, salvo connection_changed. Sin ella se muestra
# budget_blocked. Cualquier código ajeno a la lista se sustituye por requirement_missing. Ni el formato
# ni la procedencia acreditan un código, porque activacion_real convierte algunas excepciones en reason.
# Para publicar uno nuevo hay que añadir aquí su explicación.
PUBLIC_CODES = frozenset(REAL_REASONS) | RATES_CODES
# Única excepción, para la ruta local. Con LA_HORDA_SOLO_FICTICIOS=1 se muestran también estos códigos
# de ensayo exactos. Contener la palabra ficticio no basta. Sin esa variable no se publica ninguno.
SIMULATED_CODES = frozenset({"dato_ficticio_pendiente", "requisito_ficticio_nuevo"})
# Un libro incompleto o con otro formato se explica como bloqueo, nunca como fondo preparado.
BOOK_ERRORS = (AttributeError, KeyError, OverflowError, TypeError, ValueError)
REAL_STEPS = {
    "fund": ("Control", "Configuration"),
    "rates": ("Tarifa", "Rates"),
    "presence": ("Atlas y Nara", "Atlas and Nara"),
    "limits": ("Topes del proyecto", "Project limits"),
    "permission": ("Tu permiso", "Your permission"),
}
# Textos cerrados. La guía nunca incluye datos del ejecutor ni mensajes internos.
REAL_GUIDE = {
    ("fund", "done"): (
        "Control preparado para este proyecto.",
        "The configuration is ready for this project."),
    ("fund", "absent"): (
        "Aún no hay control. Prepáralo en el ejecutor privado con la ficha de abajo.",
        "There is no configuration yet. Prepare it in the private runner with the details below."),
    ("fund", "expired"): (
        "El periodo del control terminó. Prepara el siguiente en el ejecutor privado.",
        "The configuration period has ended. Prepare the next one in the private runner."),
    ("fund", "suspended"): (
        "El control está suspendido. Revisa los usos pendientes en el ejecutor privado.",
        "The configuration is suspended. Review pending usage in the private runner."),
    ("fund", "local"): (
        "Los tokens del ensayo no autorizan llamadas reales. "
        "El control local no admite cambios hasta que termine su periodo. Después podrás preparar el del modo real.",
        "Simulation tokens do not authorize real calls. "
        "The local configuration cannot change until its period ends. You can then prepare the real-mode configuration."),
    ("fund", "unlinked"): (
        "Hay un control, pero falta vincularlo a este proyecto desde el ejecutor privado.",
        "There is a configuration, but the private runner has not linked it to this project."),
    ("fund", "blocked"): (
        "El control de gasto no acepta el control actual. Revisa el ejecutor privado.",
        "Spending control does not accept the current configuration. Check the private runner."),
    ("fund", "unverified"): (
        "Hay un control, pero falta acreditar que sirve para este proyecto. "
        "Revisa el periodo, el saldo, los topes y el vínculo en el ejecutor privado.",
        "There is a configuration, but it is not yet verified for this project. "
        "Check its period, balance, limits and project link in the private runner."),
    ("fund", "unchecked"): (
        "No se pudo comprobar el control. El inicio queda bloqueado. "
        "Vuelve a pulsar Preparar lanzamiento antes de preparar otro control.",
        "Could not check the configuration. Starting is blocked. "
        "Select Prepare launch again before preparing another configuration."),
    ("rates", "done"): (
        "El control de gasto acepta las tarifas de los dos modelos.",
        "Spending control accepts the rates for the two models."),
    ("rates", "pending"): RATES_TEXT,
    ("rates", "unchecked"): (
        "Sin comprobar. El ejecutor privado contrasta las tarifas al preparar el control y lo rechaza si falta una referencia.",
        "Not checked. The private runner checks rates when preparing the configuration and rejects it if a reference is missing."),
    ("presence", "done"): (
        "Los dos perfiles están conectados.",
        "Both profiles are connected."),
    ("presence", "expired"): (
        "La conexión caducó. Vuelve a abrir el ejecutor privado y pulsa Preparar lanzamiento.",
        "The connection has expired. Reopen the private runner and select Prepare launch."),
    ("presence", "partial"): (
        "Solo un perfil está acreditado y conectado. Atlas y Nara deben estarlo a la vez.",
        "Only one profile is accredited and connected. Atlas and Nara must both be connected at the same time."),
    ("presence", "changed"): (
        "Los últimos contactos no coinciden con las identidades, los modelos o el periodo del control. Revisa el ejecutor privado.",
        "The latest contacts do not match the configuration's identities, models or period. Check the private runner."),
    ("presence", "missing"): (
        "Falta conectar los dos perfiles a la vez desde el ejecutor privado.",
        "Both profiles still need to connect at the same time from the private runner."),
    ("presence", "unchecked"): (
        "No se pudo comprobar la conexión de Atlas y Nara. El inicio queda bloqueado. "
        "Vuelve a pulsar Preparar lanzamiento antes de reconectarlos.",
        "Could not check the connection of Atlas and Nara. Starting is blocked. "
        "Select Prepare launch again before reconnecting them."),
    ("limits", "done"): (
        "Topes guardados y contrastados con el control.",
        "Limits saved and checked against the configuration."),
    ("limits", "unchecked"): (
        "Topes guardados. Falta comprobar que coinciden con los del control.",
        "Limits saved. They still need to be checked against the configuration."),
    ("limits", "pending"): (
        "Con los dos perfiles conectados, fija los topes de Atlas y Nara. "
        "Deben ser positivos y coincidir con los del control.",
        "Once both profiles are connected, set the limits for Atlas and Nara. "
        "They must be positive and match the configuration."),
    ("limits", "changed"): (
        "Los topes, las identidades o los modelos no coinciden con el control o con la conexión actual. Revísalos y guárdalos de nuevo.",
        "The limits, identities or models do not match the configuration or the current connection. Review them and save again."),
    # Variantes de texto. El estado publicado sigue siendo pending o changed.
    ("limits", "pending_deferred"): (
        "Faltan los topes del proyecto. Podrás fijarlos aquí cuando haya un control válido. Resuelve antes el paso del control.",
        "The project limits are not set. You can set them here once there is a valid configuration. Resolve the configuration step first."),
    ("limits", "changed_deferred"): (
        "Los topes, las identidades o los modelos no coinciden con el control o con la conexión actual. "
        "No se pueden editar hasta que haya un control válido. Resuelve antes el paso del control.",
        "The limits, identities or models do not match the configuration or the current connection. "
        "They cannot be edited until there is a valid configuration. Resolve the configuration step first."),
    ("limits", "pending_retry"): (
        "Faltan los topes del proyecto. Vuelve a pulsar Preparar lanzamiento antes de fijarlos.",
        "The project limits are not set. Select Prepare launch again before setting them."),
    ("limits", "changed_retry"): (
        "Los topes, las identidades o los modelos no coinciden con el control o con la conexión actual. "
        "Vuelve a pulsar Preparar lanzamiento antes de editar los topes.",
        "The limits, identities or models do not match the configuration or the current connection. "
        "Select Prepare launch again before editing the limits."),
    ("limits", "changed_held"): (
        "Los topes, las identidades o los modelos no coinciden con el control o con la conexión actual. "
        "No se pueden editar mientras tu permiso esté vigente o sin comprobar. Para cambiarlos, revócalo antes.",
        "The limits, identities or models do not match the configuration or the current connection. "
        "They cannot be edited while your permission is in force or unchecked. To change them, revoke it first."),
    ("permission", "done"): (
        "Permiso concedido. Puedes revocarlo cuando quieras.",
        "Permission granted. You can revoke it at any time."),
    ("permission", "pending"): (
        "Falta tu permiso. Prepara el inicio, revisa el alcance y confírmalo.",
        "Your permission is missing. Prepare the start, review its scope and confirm it."),
    ("permission", "inactive"): (
        "El permiso guardado no tiene vigencia. Revisa los pasos anteriores y prepara un inicio nuevo.",
        "The saved permission is not in force. Review the previous steps and prepare a new start."),
    ("permission", "unchecked"): (
        "No se pudo comprobar si el permiso guardado sigue vigente. El inicio queda bloqueado. "
        "Vuelve a pulsar Preparar lanzamiento antes de autorizar otra vez. Puedes revocar el permiso cuando quieras.",
        "Could not check whether the saved permission is still in force. Starting is blocked. "
        "Select Prepare launch again before authorizing anything else. You can revoke the permission at any time."),
    ("permission", "waiting"): (
        "Podrás autorizar P1 cuando no quede ningún bloqueo. Nada empieza sin tu confirmación.",
        "You can authorize P1 once nothing is blocked. Nothing starts without your confirmation."),
}


def _real_reason(code):
    en = get_language() == "en"
    if code in REAL_REASONS:
        return REAL_REASONS[code][en]
    if code in RATES_CODES:
        return RATES_TEXT[en]
    return ("A real-mode requirement is missing. Check the project status and the private runner." if en else
            "Falta un requisito del modo real. Revisa el estado del proyecto y el ejecutor privado.")


def _closed_code(code):
    """Código para el diagnóstico interno. Tener este formato no lo hace publicable."""
    return code if re.fullmatch("[a-z][a-z0-9_]{0,63}", code) else "requirement_missing"


def _simulated_code(reason):
    """Código de ensayo enumerado, solo en la ruta local limitada a datos ficticios."""
    return os.environ.get("LA_HORDA_SOLO_FICTICIOS") == "1" and reason in SIMULATED_CODES


def _public_code(reason, own, *, reported=False):
    """Código visible, sin atribuir al proyecto un rechazo ajeno. Común a las consultas y a los POST.

    reported indica que la lectura del estado terminó y devolvió el código. No acredita que sea
    público. Solo permite mostrar los códigos de ensayo enumerados en la ruta local.
    """
    if not reason:
        return ""
    # El texto de connection_changed ya admite varias causas. Los demás afirman un hecho del proyecto,
    # del permiso o de la solicitud.
    if not own and reason in PRIOR_REASONS | REQUEST_CODES and reason != "connection_changed":
        return "budget_blocked"
    if reason in PUBLIC_CODES or (reported and _simulated_code(reason)):
        return reason
    return "requirement_missing"


def _replaced_by_block(public, block):
    """El bloqueo del fondo sustituye al motivo. Común a la consulta y a la alerta de un POST."""
    return bool(block) and (public in FUND_DEFERRED or (block == "fund_unchecked" and public in FUND_ABSENCE))


def _real_code(exc):
    """Código interno de una excepción. Solo se publica tras pasar por _public_code."""
    return _closed_code(exc.error["code"] if isinstance(exc, Rejected) else str(exc))


def _linked_fund(project_id):
    """Fondo, vínculo del proyecto e instante de lectura, sin bloquear el libro ni escribir."""
    book = fundadores._Book(None)
    return book.config, book.project_profiles.get(project_id), book.now


def _diagnosis_book():
    """Libro que usará el diagnóstico, y si puede contener un fondo.

    Solo una lectura completa sin fondo acredita el canal previo al alta. Si falla, no se descarta
    que hubiera un fondo.
    """
    try:
        book = fundadores._Book(None)
        return book, book.config is not None
    except (*REAL_ERRORS, *BOOK_ERRORS):
        return None, True


def _diagnosis_time(book):
    """Instante de la lectura que se explica en el portal. Nunca se usa para escribir."""
    instant = getattr(book, "now", None)
    return instant if type(instant) is int and instant > 0 else activacion_real._now(None)


def _link_reader(project, seen=None):
    """Lectura del vínculo posterior al diagnóstico, compartida por la presencia y el fondo.

    None si no se pudo leer o si contradice al diagnóstico. seen indica que este pudo contar con un
    fondo. Su desaparición posterior no equivale al canal previo al alta. Con dos lecturas, un paso
    podría dar por bueno el vínculo que el otro ya no ve. Si aún no hay diagnóstico, se comprueba
    ahora si existe un fondo y se difiere la lectura del vínculo hasta el contraste de las fichas.
    Sin proyecto, en la gestión general, solo se lee el fondo.
    """
    if seen is None:
        _, seen = _diagnosis_book()

    def read():
        try:
            link = _linked_fund(project.pk if project else None)
        except (*REAL_ERRORS, *BOOK_ERRORS):
            return None
        return None if seen and link[0] is None else link
    return cache(read)


def _real_state(project, user, book=None):
    """Lectura equivalente a activacion_real.estado que conserva la procedencia de round_closed.

    estado usa ese código para la ronda y también transmite el del control de gasto. Aquí closed
    solo es cierto si el diagnóstico completo fue favorable y el bloqueo procede de la ronda.
    book es el libro ya leído. Sin él, activacion_real lee el suyo.
    La presencia se diagnostica en el instante de ese libro. Si el periodo vence durante la consulta,
    el resumen posterior bloquea el inicio, pero no desmiente los contactos que el libro acreditaba.
    Es orientación. Cada POST vuelve a validar los requisitos en activacion_real bajo bloqueo.
    """
    project = activacion_real._proyecto(project.pk, user)
    graph = activacion_real.snapshot(project.pk)
    instant = _diagnosis_time(book)
    profiles, config, reason, _ = activacion_real._diagnostico(project, graph, user, instant, book=book)
    active = activacion_real._vigente(project, graph, config, book=book) is not None
    closed = not reason and not active and not activacion_real._ronda_disponible(project, graph)
    if closed:
        reason = "round_closed"
    return dict(ready=not reason, reason=reason, profiles=profiles, active=active), closed


def _permit_active(project, user):
    """Vigencia del permiso sin consultar el control de gasto. None si no se pudo comprobar.

    activacion_real la determina con el permiso, la conexión guardada y el vínculo del fondo. Un fallo
    del control de gasto bloquea el inicio, pero no retira un permiso concedido.
    """
    try:
        project = activacion_real._proyecto(project.pk, user)
        graph = activacion_real.snapshot(project.pk)
        return activacion_real._vigente(project, graph, activacion_real._config_row(graph)) is not None
    except (*REAL_ERRORS, *BOOK_ERRORS):
        return None


def _online_profiles(project, user):
    """Perfiles y presencia sin consultar el control de gasto. None si no se pudo comprobar."""
    try:
        present = {item["name"] for item in activacion_real.presencia(project.pk, user=user)}
        names = activacion_real._nombres_proyecto(project)
        return [dict(name=name, model=model, online=name in present)
                for name, model in activacion_real.plan_real.modelos_proyecto(project.pk).items() if name in names]
    except (*REAL_ERRORS, *BOOK_ERRORS):
        return None


def _own_reason(project, user, reason, *, saved, profiles, active, link=None):
    """Indicar si una causa propia del proyecto confirma el motivo mostrado.

    profiles es None si no se pudo comprobar la presencia. En ese caso no acredita ninguna ausencia.
    link es la lectura protegida del vínculo. Sin ella no se acredita que los topes difieran del fondo.

    El código por sí solo no basta, porque _diagnostico transmite sin cambios los del control
    de gasto. Sin una causa confirmada, el motivo cuenta como rechazo del control de gasto.
    Confirmar que la ronda está cerrada no acredita quién emitió round_closed. Véase _real_state.
    """
    try:
        graph = activacion_real.snapshot(project.pk)
        state = str(activacion_real.project_state(project.pk, until=graph.cut))
        if state != "active":
            return reason == state
        if reason == "execution_version_changed":
            return not activacion_real._raiz(project, graph)
        if reason == "profiles_unavailable":
            models = activacion_real._modo_perfiles()
            return not models or not models.keys() <= activacion_real._nombres_proyecto(project)
        if reason == "profiles_offline":
            return profiles is not None and sum(item["online"] for item in profiles) != 2
        if reason == "not_connected":
            return saved is None
        if reason == "connection_changed":
            return (saved is None or _contrast(project, saved, link)[0] == "changed"
                    or _identities_differ(project, user, saved))
        if reason == "round_closed":
            return not active and not activacion_real._ronda_disponible(project, graph)
    except (*REAL_ERRORS, *BOOK_ERRORS):
        pass
    return False


def _fund_codes(project, user, rejected, link_code):
    """Todos los rechazos conocidos. Una segunda lectura favorable no borra el primero, rejected."""
    try:
        code = activacion_real._comprobar_fondo(project.pk, user)["reason"]
        code = _closed_code(code) if code else ""
    except REAL_ERRORS as exc:
        code = _real_code(exc)
    except BOOK_ERRORS:
        code = "budget_invalid"
    return {item for item in (rejected, code, link_code) if item}


def _limits_differ(fund, binding, data):
    """Contraste directo de los topes, las identidades y los modelos con el libro."""
    session = binding.get('session_budget') is True
    daily = POR_IDENTIDAD if session else fund.get('daily_tokens')
    source = binding if session else fund
    return (daily != data["daily_tokens"] or binding.get("models") != data["models"]
            or any(fund["identities"].get(name) != uid for name, uid in data["profiles"].items())
            or any(source["individual"].get(uid) != limit for uid, limit in data["individual"].items()))


def _contrast(project, saved, link):
    """Contrastar los topes guardados aunque el control de gasto ya rechace otro requisito.

    Devuelve el estado de los topes y el código del vínculo. _vinculo usa connection_changed
    también para una tarifa no válida. Solo una diferencia real se presenta como tal. Todo se
    contrasta con link, la lectura protegida que comparte la respuesta, sin volver a leer el libro.
    Si falló, los topes quedan sin comprobar.
    """
    if saved is None:
        return "pending", ""
    try:
        if not activacion_real._modo_perfiles():
            return "unchecked", ""
        if not activacion_real._config_valida(project, saved):
            return "changed", "connection_changed"
        if link is None:
            return "unchecked", ""
        fund, binding, now = link
        # _vinculo solo consulta estos tres datos del libro.
        book = SimpleNamespace(config=fund, project_profiles={project.pk: binding}, now=now)
        activacion_real._vinculo(book, project.pk, saved)
        return "done", ""
    except REAL_ERRORS as exc:
        code = _real_code(exc)
    except BOOK_ERRORS:
        code = "budget_invalid"
    if code == "connection_changed" and link is not None:
        try:
            fund, binding, _ = link
            if _limits_differ(fund, binding, saved.data):
                return "changed", code
        except BOOK_ERRORS:
            pass
    return "unchecked", code


def _identities_differ(project, user, saved):
    """Los dos perfiles están presentes con identidades distintas de las guardadas."""
    try:
        present = {item["name"]: item["agent_id"] for item in activacion_real.presencia(project.pk, user=user)}
        profiles = saved.data["profiles"]
        return present.keys() == profiles.keys() and present != profiles
    except (*REAL_ERRORS, *BOOK_ERRORS):
        return False


def _fund_limits(project_id, config, binding, models, now):
    """El fondo contiene las cinco identidades y unos topes positivos para los perfiles que trabajan."""
    daily, individual, identities = (config.get(key) for key in ("daily_tokens", "individual", "identities"))
    if not activacion_real._identidades_validas(identities) or not models.keys() <= identities.keys():
        return False
    selected = {identities[name] for name in models}
    if binding.get('session_budget') is True:
        from servidor.agentes import prueba_tokens
        individual = binding.get('individual')
        if (type(individual) is not dict or individual.keys() != selected
                or not activacion_real._topes_del_fondo(POR_IDENTIDAD, individual, selected)
                or not isinstance(binding.get('solicitud_sesion_id'), str)):
            return False
        return prueba_tokens.solicitud_vigente(
            project_id, models, now, config['period_start'], config['period_end'],
            state='ready', session_budget=True, requested_at=binding['solicitud_sesion_id'],
            individual={name: individual[identities[name]] for name in models})
    return activacion_real._topes_del_fondo(daily, individual, selected)


def _modelos_vinculados(binding):
    models = binding.get('models') if isinstance(binding, dict) else None
    if activacion_real.plan_real.par_valido(models, activacion_real._modo_perfiles()):
        return models
    from .solicitud_nan import token_enabled, _vigente
    from .models import WebLaunchRequest
    from .preferencias_fundadores import NAMES
    project_id = binding.get('project_id') if isinstance(binding, dict) else None
    if (not token_enabled(project_id) or not isinstance(models, dict)
            or not {'Atlas', 'Nara'} < models.keys() <= set(NAMES)
            or not all(isinstance(m, str) and m in MODELS for m in models.values())):
        return {}
    project = Project.objects.select_related('root').filter(pk=project_id).first()
    if not project or not project.root.author_id.startswith('admin-'):
        return {}
    row = WebLaunchRequest.objects.filter(project=project, owner_id=project.root.author_id[6:], state='ready').first()
    return models if (row and getattr(row, 'session_budget', False) and row.token_test
                      and row.models == models and _vigente(row)) else {}


def _current_binding(project_id, config, binding, models, now):
    """El vínculo identifica al proyecto y sus modelos en el periodo vigente del fondo."""
    start, end = config.get("period_start"), config.get("period_end")
    return (type(start) is int and type(end) is int and isinstance(now, (int, float))
            and start <= now < end and binding.get("project_id") == project_id
            and type(binding.get("period_start")) is int and binding["period_start"] == start
            and bool(models) and binding.get("models") == models)


def _fund_linked(project_id, config, binding, models, now):
    """Una tarifa pendiente no explica que falten créditos, topes, identidades o vínculo."""
    return (activacion_real._saldo_incluido(config.get("included_micros")) and config.get("included_only") is True
            and _current_binding(project_id, config, binding, models, now)
            and _fund_limits(project_id, config, binding, models, now))


def _rates_valid(binding, models):
    """La tarifa vinculada tiene un formato válido. No acredita que el control de gasto la acepte."""
    try:
        catalogo.validate_rates(binding.get("rates"), models.values())
    except (PermissionError, *BOOK_ERRORS):
        return False
    return True


def _corroborated_limits(project_id, link, limits, saved):
    """Mantener el contraste favorable de los topes solo si la lectura posterior del vínculo lo confirma.

    Se aplica también con otros requisitos rechazados. Una tarifa pendiente no explica un vínculo perdido.
    """
    if limits != "done":
        return limits
    if link is None:
        return "unchecked"
    config, binding, now = link
    if config is None:
        # Canal previo al alta. _link_reader ya descartó la desaparición de un fondo.
        return limits
    if (not isinstance(config, dict) or not isinstance(binding, dict)
            or not _fund_linked(project_id, config, binding, _modelos_vinculados(binding), now)):
        return "unchecked"
    return "changed" if _limits_differ(config, binding, saved.data) else limits


def _corroborated_fund(project_id, link, limits, saved):
    """Contrastar un diagnóstico favorable con la lectura posterior del vínculo.

    Devuelve lo mismo que _real_fund. Lo que esa lectura ya no confirma deja de figurar como
    comprobado. Unos topes que ya constaban como distintos conservan ese estado. link es None
    también si desapareció el fondo que vio el diagnóstico.
    """
    uncertain = "changed" if limits == "changed" else "unchecked"
    if link is None:
        return "unchecked", "unchecked", uncertain, False
    config, binding, now = link
    if config is None:
        # Antes del alta del fondo no hay ningún vínculo que contrastar. Se conserva el canal previo.
        return "done", "done", limits, False
    if not isinstance(config, dict):
        return "unchecked", "unchecked", uncertain, False
    if config.get("included_micros") == 0:
        return "local", "unchecked", uncertain, True
    if not isinstance(binding, dict):
        return "unlinked", "unchecked", uncertain, True
    models = _modelos_vinculados(binding)
    if not _fund_linked(project_id, config, binding, models, now):
        return "unverified", "unchecked", uncertain, True
    if _limits_differ(config, binding, saved.data):
        limits = "changed"
    return "done", "done" if _rates_valid(binding, models) else "pending", limits, False


def _contradicted_fund(rates, limits):
    """El resumen y el libro se contradicen. Nada queda acreditado con esa referencia.

    Devuelve lo mismo que _real_fund. Una tarifa pendiente o unos topes distintos conservan su estado.
    """
    return ("unchecked", "pending" if rates == "pending" else "unchecked",
            "unchecked" if limits == "done" else limits, False)


def _real_fund(project, user, balance, reason, saved, own, rejected, link):
    """Situación del fondo, de la tarifa y de los topes guardados, y si el fondo está incompleto.

    balance es el resumen compartido con el resto de la página, o None si no se pudo leer.

    link es la lectura del vínculo compartida con la presencia, o None si falló o contradice al
    diagnóstico. Es posterior a este, así que un resultado favorable solo se mantiene si esa lectura
    lo confirma. Véase _link_reader.

    incomplete solo es cierto si se leyó un fondo que no sirve para este proyecto. Un rechazo del
    control de gasto o unos topes distintos no bastan, y sin fondo se conserva el canal previo.

    rejected es el primer rechazo que no se puede atribuir al proyecto, o vacío. Se consulta aunque
    otro requisito anterior bloquee el modo real. Un código desconocido o una lectura incompleta
    nunca dan el fondo por preparado ni los topes por contrastados. Si el libro no se puede leer,
    el fondo queda sin comprobar.

    Un resumen vencido o suspendido prevalece sobre cualquier diagnóstico favorable anterior, salvo que
    el libro contenga otro periodo, otro tope diario o ningún fondo. unconfigured solo acredita la
    ausencia si el libro se leyó y tampoco contiene un fondo. Si no se pudo leer, el fondo queda sin
    comprobar. Si las dos lecturas se contradicen, se bloquea por incompleto cuando lo está el del libro y, en otro caso,
    por la propia contradicción.
    """
    contradicted = _contradicted(balance, link)
    lapsed = balance is not None and not contradicted and balance["status"] in ("expired", "suspended")
    if not reason:
        if lapsed:
            return balance["status"], "unchecked", "unchecked", False
        # Sin motivo, estado ya superó el control de gasto y el vínculo. Ningún código equivale
        # a esa evidencia, tampoco round_closed, que el control de gasto también podría emitir.
        contrast, codes = "done", set()
    else:
        contrast, link_code = _contrast(project, saved, link)
        codes = _fund_codes(project, user, rejected, link_code)
    if saved is None:
        limits = "pending"
    elif reason == "connection_changed":
        # estado usa este código también para una tarifa no válida. Exigir una diferencia acreditada.
        limits = "changed" if own else "unchecked"
    elif contrast == "done" and (lapsed or codes & FUND_CODES):
        # Sin un fondo aceptado no hay referencia vigente con la que contrastar.
        limits = "unchecked"
    else:
        limits = contrast
    if not codes and contrast == "done" and not lapsed:
        fund, rates, limits, incomplete = _corroborated_fund(project.pk, link, limits, saved)
        if contradicted and not incomplete:
            return _contradicted_fund(rates, limits)
        # Sin el resumen no se afirma nada sobre el fondo, aunque se haya leído el vínculo.
        return ("unchecked", rates, limits, False) if balance is None else (fund, rates, limits, incomplete)
    limits = _corroborated_limits(project.pk, link, limits, saved)
    rates = "pending" if codes & RATES_CODES else "unchecked"
    if balance is None:
        return "unchecked", rates, limits, False
    status = balance["status"]
    if lapsed:
        return status, rates, limits, False
    if link is None:
        # La lectura falló o ya no encuentra el fondo del diagnóstico. No pedir que se prepare otro.
        return "unchecked", rates, limits, False
    if status == "unconfigured" and not contradicted:
        return "absent", rates, limits, False
    config, binding, now = link
    if not isinstance(config, dict):
        return _contradicted_fund(rates, limits)
    # El formulario del portal crea un fondo de ensayo con cero créditos incluidos.
    if config.get("included_micros") == 0:
        return "local", rates, limits, True
    if not isinstance(binding, dict):
        return "unlinked", rates, limits, True
    models = _modelos_vinculados(binding)
    if models:
        if not _rates_valid(binding, models):
            rates = "pending"
        elif not codes:
            # El formato correcto no basta. También debe aceptarlas el control de gasto.
            rates = "done"
    linked = _fund_linked(project.pk, config, binding, models, now)
    if contradicted and linked:
        return _contradicted_fund(rates, limits)
    if codes & FUND_CODES:
        return "blocked", rates, limits, not linked
    # Estos rechazos corresponden a otro paso de la guía. Los demás dejan el fondo sin acreditar.
    explained = limits == "changed" or rates == "pending"
    elsewhere = all(code in RATES_CODES or (code == "connection_changed" and explained) for code in codes)
    return "done" if elsewhere and linked else "unverified", rates, limits, not linked


def _real_presence(project, user, profiles, read_profiles=None, read_link=None):
    """Distinguir la caducidad acreditada de ambos perfiles de una ausencia o una discrepancia.

    Solo vale el último contacto guardado en la base compartida, dentro del periodo de un
    fondo vigente. Los topes guardados y la preparación previa al fondo no acreditan que
    hubiera una conexión. Sin una lectura completa, o si dos lecturas se contradicen, la
    presencia queda sin comprobar.
    """
    # La lista de activación puede ser favorable aunque falle la lectura de las fichas.
    # No presentar la comprobación como completa ni deducir una desconexión de ese fallo.
    entries = read_profiles() if read_profiles is not None else None
    link = (read_link or _link_reader(project))()
    if profiles is None or link is None:
        return "unchecked"
    from kit import cliente

    config, binding, now = link
    if read_profiles is None:
        # Al consultar solo el historial, excluir lo posterior al cierre del periodo.
        end = config.get("period_end") if isinstance(config, dict) else None
        entries = _profiles_reader(project, user, period_end=end)()
    if entries is None:
        return "unchecked"
    try:
        online = {item["name"] for item in profiles if item["online"]}
        cards = {item["name"]: item for item in entries}
        if online:
            models = {item["name"]: item["model"] for item in profiles}
            expected = _modelos_vinculados(binding) if binding else activacion_real.plan_real.modelos_proyecto(project.pk)
            if models != expected or any(cards[name]["model"] is None for name in online):
                return "unchecked"
            status = "done" if online == expected.keys() else "partial"
            # Solo antes del alta del fondo basta la acreditación local. Si el vínculo
            # desapareció entre lecturas, no podemos corroborar ni siquiera un perfil.
            if binding is None:
                return status if config is None else "unchecked"
            # La lista de activación no expone los identificadores. Para acreditar las fichas
            # hay que leer las identidades del fondo correspondiente a este proyecto y periodo.
            identities = config.get("identities")
            if (not _current_binding(project.pk, config, binding, models, now)
                    or not activacion_real._identidades_validas(identities)):
                return "unchecked"
            # Contrastar por perfil. Entre lecturas puede caducar uno solo o cambiar cuál sigue en línea.
            for item in profiles:
                card = cards[item["name"]]
                if card["online"] is not item["online"]:
                    return "unchecked"
                contact = cliente.contact_time(card["last_seen"]) if card["last_seen"] else None
                # La ficha y el vínculo pueden haberse leído en instantes distintos.
                # El margen de caducidad no acredita contactos futuros.
                if not item["online"]:
                    if contact is not None and contact.timestamp() > now:
                        return "unchecked"
                    continue
                if (card["model"] != item["model"] or card["agent_id"] != identities[item["name"]]
                        or activacion_real._vigencia_contacto(
                            contact, config["period_start"], config["period_end"], now) is None):
                    return "unchecked"
            return status
        # Un vínculo mal formado no acredita presencia, pero se contrastan
        # igualmente los contactos de los dos nombres para explicar el rechazo.
        models = _modelos_vinculados(binding) or activacion_real._modo_perfiles()
        # Los contactos del ensayo local no son presencia del modo real.
        if not models or not isinstance(binding, dict) or not config["included_micros"]:
            return "missing"
        start, end, identities = config["period_start"], config["period_end"], config["identities"]
        if not start <= now < end:
            return "missing"
        # Una sola ficha en línea contradice la lista vacía, incluso si la otra nunca
        # tuvo contacto. Los contactos de otro periodo no acreditan presencia en este.
        contacts = []
        for name in models:
            card = cards[name]
            contact = cliente.contact_time(card["last_seen"]) if card["last_seen"] else None
            if contact is not None and not start <= contact.timestamp() < end:
                continue
            if card["online"] is not False or (contact is not None and contact.timestamp() > now):
                return "unchecked"
            if contact is not None:
                contacts.append(contact)
        if len(contacts) != len(models):
            return "missing"
        if (not _current_binding(project.pk, config, binding, models, now)
                or any(cards[name]["model"] != model or cards[name]["agent_id"] != identities[name]
                       for name, model in models.items())):
            return "changed"
        if all(_contact_expiry(contact) <= now for contact in contacts):
            return "expired"
    except (*REAL_ERRORS, *BOOK_ERRORS):
        # activacion_real no distingue un libro ilegible de una lista vacía.
        return "unchecked"
    return "missing"


def _real_guide(*, fund, rates, presence, limits, block, ready, active, unknown, permit, reported):
    """F04 · Pasos pendientes desde P1. Solo textos cerrados. activacion_real conserva la última palabra.

    block es el código del bloqueo del fondo, o vacío. Mientras exista se conserva el diagnóstico de
    los topes, pero se aplaza su edición. reported indica que la lectura del estado terminó. Sin ella
    no se ofrece el formulario de topes.
    """
    if active:
        permission = "done"
    elif unknown:
        permission = "unchecked"
    elif permit:
        permission = "inactive"
    else:
        permission = "pending" if ready and not block else "waiting"
    states = dict(fund=fund, rates=rates, presence=presence, limits=limits, permission=permission)
    en = get_language() == "en"
    current = next((key for key, state in states.items() if state != "done"), None)
    # Reconectar o revisar la tarifa también exige la ficha, aunque el fondo ya esté preparado.
    # Una presencia sin comprobar no justifica reconectar.
    reconnect = presence not in ("done", "unchecked")
    sheet = reconnect or fund != "done" or rates != "done"
    # La misma llamada prepara el fondo y conecta. La presencia previa al fondo no la hace innecesaria.
    connect = "presence" if reconnect else "fund" if fund != "done" else None
    if fund == "unchecked":
        # Un fondo ilegible puede seguir vigente. Primero hay que leerlo, no preparar otro.
        sheet, connect = False, None
    # El formulario de topes no existe mientras el permiso esté vigente o sin comprobar. No remitir a él.
    if active:
        saving = "keep" if limits == "done" else "revoke"
    elif unknown:
        saving = "check"
    elif limits == "done":
        saving = "saved"
    elif block:
        saving = "defer"
    elif not reported or presence == "unchecked":
        saving = "retry"
    else:
        saving = "save"
    # La guía, la ficha y los detalles de conexión deben remitir a la misma acción disponible.
    texts = dict(states)
    if block and limits in ("pending", "changed"):
        texts["limits"] = limits + "_deferred"
    elif limits == "changed" and (active or unknown):
        texts["limits"] = "changed_held"
    elif saving == "retry" and limits in ("pending", "changed"):
        texts["limits"] = limits + "_retry"
    return [dict(key=key, state=state, done=state == "done", current=key == current,
                 sheet=sheet and key == "fund", connect=key == connect, saving=saving,
                 title=REAL_STEPS[key][en], text=REAL_GUIDE[key, texts[key]][en])
            for key, state in states.items()]


def real_info(project, user, balance=None, read_profiles=None, read_link=None):
    """Estado del modo real para su titular. Consultar no conecta, autoriza ni envía nada.

    La página comparte los lectores del resumen, las fichas y el vínculo con el POST rechazado.
    contradicted indica que el resumen no coincide con el libro. Es independiente de block, que puede
    señalar un problema más concreto, como un vínculo ausente. Sus cifras no se muestran en ningún caso.
    unverified incluye además las lecturas fallidas y retira también las acciones del ensayo local.
    """
    balance = balance or _summary_reader(user)
    try:
        require_owner(user, project)
    except NotAuthorized:
        return None
    # El mismo libro sirve al diagnóstico e indica si este contó con un fondo.
    book, seen = _diagnosis_book()
    try:
        state, closed = _real_state(project, user, book)
        reported = True
    except (*REAL_ERRORS, *BOOK_ERRORS) as exc:
        code = "requirement_missing" if isinstance(exc, BOOK_ERRORS) else _real_code(exc)
        # La presencia y el permiso se leen aparte. Un fallo del control de gasto no los desmiente.
        state = dict(ready=False, reason=code, profiles=_online_profiles(project, user),
                     active=_permit_active(project, user))
        closed = reported = False
    profiles = state["profiles"]
    rows = timeline(project.pk, event_id=project.root_id)
    config = rows.filter(kind=activacion_real.CONFIG).last()
    # Las dos páginas y los valores iniciales del formulario comparten estos topes.
    # Conservar el asiento para el diagnóstico, pero publicar solo una configuración válida.
    limits = {}
    if config and _read(activacion_real._config_valida, project=project, row=config):
        data = config.data
        limits = {name: data["individual"][uid] for name, uid in data["profiles"].items()}
    # Un permiso sin revocar puede retirarse también en pausa o si cambió la conexión.
    permit = rows.filter(kind=activacion_real.PERMIT).last()
    if permit and rows.filter(kind=activacion_real.REVOKE, data__execution_id=permit.pk.hex).exists():
        permit = None
    # Sin un permiso por revocar no hay ninguna vigencia que comprobar.
    active, unknown = state["active"] is True, state["active"] is None and permit is not None
    # El motivo interno solo alimenta el diagnóstico. A la página llega public.
    reason = _closed_code(state["reason"]) if state["reason"] else ""
    # Una sola clasificación de la presencia para el diagnóstico, las tarjetas y la guía.
    read_link = read_link or _link_reader(project, seen)
    presence = _real_presence(project, user, profiles, read_profiles, read_link)
    link = read_link()
    # Solo una lista incompleta acredita que profiles_offline precedió al control de gasto.
    unread = (reported and reason == "profiles_offline" and presence == "unchecked"
              and sum(item["online"] for item in profiles) != 2)
    if unread:
        reason = "presence_unchecked"
    # Una lectura interrumpida por una excepción no confirma ninguna causa del proyecto.
    own = not reason or closed or unread or (reported and _own_reason(
        project, user, reason, saved=config, profiles=profiles, active=active, link=link))
    # Las demás causas propias se evalúan antes que el control de gasto. La ronda va después, así
    # que un round_closed ajeno a closed es suyo aunque la ronda también esté cerrada.
    rejected = "" if own and (closed or reason != "round_closed") else reason
    public = _public_code(reason, own, reported=reported)
    # Tanto los topes como el inicio requieren una lectura completa del estado y de las fichas.
    online = reported and presence == "done" and len(profiles) == len({p['name'] for p in profiles})
    ready = online and state["ready"] and not reason
    # El resumen se lee después del diagnóstico, para que un cambio posterior del fondo prevalezca.
    summary = balance()
    fund, rates, topes, incomplete = _real_fund(
        project, user, summary, reason, config, own, rejected, link)
    block = FUND_BLOCKS.get(fund) or ("fund_incomplete" if incomplete else "")
    if not reason and not block and (rates != "done" or topes != "done"):
        # La lectura posterior desmiente la tarifa o los topes. No ofrecer el inicio junto a ese aviso.
        ready, public = False, "connection_changed"
    guide = _real_guide(fund=fund, rates=rates, presence=presence, limits=topes, block=block, ready=ready,
                        active=active, unknown=unknown, permit=permit, reported=reported)
    if block:
        # Con el fondo ilegible, vencido, suspendido o incompleto no se ofrece ninguna acción, salvo revocar.
        ready = online = False
        # Primero hay que resolver el fondo. _real_alert aplica la misma prioridad.
        if not public or _replaced_by_block(public, block):
            public = block
    elif presence == "unchecked" and (not public or public in FUND_DEFERRED):
        public = "presence_unchecked"
    # Mantener ambas filas de diagnóstico aunque el vínculo no sea legible.
    if link and link[1]:
        # Solo diagnóstico: no altera ni completa un vínculo inválido.
        expected = _modelos_vinculados(link[1]) or REAL_MODELS
    else:
        try:
            defaults = activacion_real._modo_perfiles()
            expected = activacion_real.plan_real.seleccion_proyecto(project.pk, defaults, book=book)
        except ValueError:
            expected = {}
    return dict(
        ready=ready, active=active, unknown=unknown, reason=public, block=block,
        model_requirements=any(m in MODELS and m not in REAL_MODELS.values() for m in expected.values()),
        contradicted=_contradicted(summary, link), unverified=_unverified(summary, link),
        reason_text=_real_reason(public) if public else "",
        profiles=[dict(item, limit=limits.get(item["name"])) for item in profiles or ()
                  if item["name"] in expected and item["model"] in MODELS
                  and item["model"] == expected.get(item["name"])],
        presence_checked=presence != "unchecked", online=online,
        guide=guide, permit=dict(permit.data, execution_id=permit.pk.hex) if permit else None)


SCOPE_ESTIMATES = ("estimated_minutes", "estimated_tokens", "margin")


def _scope_differs(data, scope):
    """El alcance enviado no es el que consta en el asiento."""
    return (not isinstance(data, dict) or data.get("allow_children") is not scope["allow_children"]
            or any(data.get(field) != scope[field] for field in SCOPE_ESTIMATES))


def _intention_changed(project, user, intention, scope):
    """Otro movimiento o un alcance distinto acreditan que la confirmación quedó obsoleta."""
    if activacion_real._ultimo_movimiento(project).pk != intention.pk:
        return True
    # Las condiciones del fondo pueden cambiar sin dejar un asiento en el proyecto.
    project = activacion_real._proyecto(project.pk, user)
    config = activacion_real._config_row(activacion_real.snapshot(project.pk))
    binding = activacion_real._vinculo(fundadores._Book(None), project.pk, config)
    current = activacion_real._alcance(project, config, {field: scope[field] for field in SCOPE_ESTIMATES},
                                       scope["allow_children"], binding)
    from .models import WebLaunchRequest
    from .solicitud_nan import token_enabled, _vigente
    row = (WebLaunchRequest.objects.filter(project=project, owner=user, state='ready').first()
           if token_enabled(project.pk) else None)
    if row and getattr(row, 'session_budget', False) and _vigente(row):
        plan = activacion_real.plan_real.plan_sesion(project)
    else:
        plan = activacion_real.plan_real.plan_proyecto(project, activacion_real._modo_perfiles())
    activacion_real._fijar_plan(current, plan)
    return activacion_real._digest(intention.data) != activacion_real._digest(current)


def _own_request(project, user, code, real, scope, intention_id):
    """Acreditar el rechazo con la solicitud enviada y el libro del proyecto.

    No vuelve a consultar el control de gasto. Que su segunda respuesta sea distinta no demuestra
    de dónde procedía la primera. Sin una prueba positiva devuelve False y se muestra el bloqueo
    genérico. limits, limits_mismatch, concurrent_change, estimates y request solo los acredita la vista
    que validó el formulario.
    """
    if scope is None:
        return False
    try:
        if intention_id is None:
            # Al preparar, el único conflicto posible es con el permiso vigente.
            return bool(code == "request_conflict" and real["active"] and real["permit"]
                        and _scope_differs(real["permit"], scope))
        if not activacion_real._EXECUTION.fullmatch(intention_id):
            return False
        intention = timeline(project.pk, event_id=project.root_id).filter(
            kind=activacion_real.INTENT, pk=intention_id, actor_id=require_owner(user, project)).first()
        if code == "intention_unknown":
            return intention is None
        if intention is None:
            return False
        if code == "request_conflict":
            return _scope_differs(intention.data, scope)
        used = timeline(project.pk).filter(
            kind=activacion_real.PERMIT, data__intention_id=intention_id).first()
        if code == "intention_stale":
            return used is None and _intention_changed(project, user, intention, scope)
        if used is None:
            return False
        revoked = activacion_real._revocado(used)
        if code == "permission_revoked":
            return revoked
        if code == "intention_used":
            current = real["active"] and real["permit"] and real["permit"]["execution_id"] == used.pk.hex
            return not revoked and not real["unknown"] and not current
    except (*REAL_ERRORS, *BOOK_ERRORS):
        pass
    return False


def _scope_error(project, exc, scope, intention_id=None):
    """Código de un ValueError al preparar o iniciar, y si la solicitud lo acredita.

    MalformedRequest identifica un defecto de estructura. En otro caso, scope es None si una
    previsión no es un entero positivo. Un ValueError posterior también puede proceder del
    control de gasto, así que solo se atribuye a la solicitud si se confirma su defecto.
    """
    if isinstance(exc, MalformedRequest):
        return "request", True
    if scope is None:
        return "estimates", True
    if (not activacion_real.real_identifier(scope["event_id"])
            or not activacion_real._VERSION.fullmatch(scope["target_version"])
            or (intention_id is not None and not activacion_real._EXECUTION.fullmatch(intention_id))):
        return "request", True
    try:
        activacion_real.real_estimates(**{field: scope[field] for field in SCOPE_ESTIMATES})
    except ValueError:
        return "estimates", True
    saved = timeline(project.pk, event_id=project.root_id).filter(kind=activacion_real.CONFIG).last()
    try:
        daily = saved.data["daily_tokens"]
        limits = list(saved.data["individual"].values())
        if daily != POR_IDENTIDAD:
            limits.append(daily)
        return "estimates", any(scope["estimated_tokens"] + scope["margin"] > limit for limit in limits)
    except BOOK_ERRORS:
        return "estimates", False


def _real_alert(project, user, code, real, *, own=False, scope=None, intention_id=None):
    """Texto del rechazo de un POST, con la misma clasificación pública que la consulta.

    own indica que la propia vista comprobó la causa. En otro caso se confirma aquí. Con el fondo
    bloqueado, la alerta nunca pide solo una acción que la misma página no ofrece.
    """
    if real and code == "profiles_offline":
        if not real["presence_checked"]:
            # Una presencia que no se pudo leer no acredita una desconexión, tampoco en un POST.
            code, own = "presence_unchecked", True
        elif (sum(item["online"] for item in real["profiles"]) == 2
                and (own or real["reason"] != "budget_blocked")):
            # La página muestra a los dos conectados. El rechazo se mantiene, pero no acredita una
            # desconexión. Con budget_blocked, el código procede del control de gasto.
            code, own = "presence_inconclusive", True
    if not own and real and code in REQUEST_CODES:
        own = _own_request(project, user, code, real, scope, intention_id)
    elif not own and real and code in PRIOR_REASONS:
        saved = timeline(project.pk, event_id=project.root_id).filter(kind=activacion_real.CONFIG).last()
        own = _own_reason(project, user, code, saved=saved, active=real["active"],
                          profiles=real["profiles"] if real["presence_checked"] else None)
    public = _public_code(code, own)
    block = real["block"] if real else ""
    # Una lectura de presencia no concluyente no añade nada accionable a un fondo ya bloqueado.
    if _replaced_by_block(public, block) or (block and public == "presence_inconclusive"):
        return _real_reason(block)
    if public in FUND_DEFERRED and real and not real["presence_checked"]:
        return _real_reason("presence_unchecked")
    if block and public in REQUEST_CODES:
        # La causa sigue siendo cierta, pero repetir la solicitud no servirá hasta resolver el fondo.
        return f"{_real_reason(public)} {_real_reason(block)}"
    return _real_reason(public)


def _local_block(balance, profiles, unverified):
    """Motivo que impide ofrecer el inicio del ensayo local, o vacío. Común a P1 y a la gestión.

    balance y profiles son las lecturas compartidas de la respuesta, o None si fallaron.
    """
    if balance is None or (unverified and profiles is None):
        return "unavailable"
    if unverified:
        # Ni el saldo ni la ausencia que indica el resumen sirven para ofrecer el inicio o pedir otro fondo.
        return "unverified"
    if balance["status"] in ("unconfigured", "expired"):
        return "fund"
    if balance["suspended"] or not balance["available_tokens"]:
        return "limit"
    if profiles is None:
        return "unavailable"
    return "profiles" if sum(item["online"] for item in profiles) < 2 else ""


def project_start(project, user):
    """Orientar desde P1. El POST vuelve a validar los recursos bajo bloqueo."""
    if project.root.author_id != require_administrator(user):
        return None
    grant = start_info(project, user)
    read_balance = _summary_reader(user)
    read_profiles = _profiles_reader(project, user)
    # Modo aparte. Se consulta si la plantilla lo muestra o para contrastar el resumen antes de orientar el ensayo.
    real = SimpleLazyObject(lambda: real_info(project, user, read_balance, read_profiles))
    info = dict(grant=grant, en=get_language() == "en",
                progress=progress(project.pk, grant, root_id=project.root_id), real=real)
    if not grant or grant["status"] == "authorization_required":
        balance = read_balance()
        if balance is None:
            info["missing"] = "unavailable"
        elif grant:
            missing = _local_block(balance, read_profiles(), bool(real and real["unverified"]))
            if missing:
                info["missing"] = missing
    return info


def _form_values(post):
    """Recuperar fechas e importes corregibles sin devolver texto libre en un rechazo."""
    fields = ("real_minutes", "real_tokens", "real_margin",
              *SCOPE_ESTIMATES, *("limit_" + name for name in catalogo.FOUNDERS),
              *("real_limit_" + name for name in REAL_MODELS))
    values = {}
    for key in (*SUMMARY_PERIOD, *fields):
        if key not in post:
            continue
        value = post[key]
        try:
            if key in SUMMARY_PERIOD:
                _instant(value)
            else:
                _amount(value)
        except (ValueError, OverflowError):
            value = ""
        values[key] = value
    return values


def _page(request, project, *, error=None, status=200, real_error=None, real_own=False, scope=None, confirm=None,
          read_balance=None, read_profiles=None, read_link=None):
    """Página de gestión. Una vista que ya consultó el libro comparte aquí sus lectores."""
    user = request.user
    read_balance = read_balance or _summary_reader(user)
    read_profiles = read_profiles or _profiles_reader(project, user)
    real = real_info(project, user, read_balance, read_profiles, read_link) if project else None
    if confirm:
        # El estado puede seguir listo con otros límites o con otra intención.
        # P04 vuelve a verificar el alcance bajo bloqueo al recibir el POST final.
        if not real or not real["ready"]:
            confirm, status = None, 409
        elif real["active"]:
            confirm = None
        else:
            latest = timeline(project.pk).filter(kind__in=(
                activacion_real.CONFIG, activacion_real.INTENT, activacion_real.PERMIT, activacion_real.REVOKE,
            )).last()
            try:
                # Un cambio de periodo, importe incluido o tarifa puede dejar el proyecto
                # listo para otra intención sin modificar el último asiento de P1.
                if (not latest or latest.kind != activacion_real.INTENT
                        or latest.pk.hex != confirm["intention_id"]
                        or _intention_changed(project, user, latest, confirm)):
                    confirm, real_error, real_own, status = None, "intention_stale", True, 409
                else:
                    confirm['token_test'] = 'token_test_versions' in latest.data
                    confirm['founder_plan'] = latest.data.get('founder_plan', {})
            except (*REAL_ERRORS, *BOOK_ERRORS):
                confirm, real_error, real_own, status = None, "fund_unchecked", True, 409
    values = _form_values(request.POST)
    if real:
        for item in real["profiles"]:
            item["proposed"] = values.get("real_limit_" + item["name"], item["limit"] or "")
    # La misma lectura que decidió los formularios del modo real.
    balance = read_balance()
    profiles = read_profiles()
    unread = balance is None or profiles is None
    if real:
        contradicted, unverified = real["contradicted"], real["unverified"]
    else:
        # La gestión general y otras cuentas administradoras también ven el fondo y su formulario.
        link = (read_link or _link_reader(project))()
        contradicted, unverified = _contradicted(balance, link), _unverified(balance, link)
    # _connect exige los campos de los cinco fundadores. El diagnóstico real admite solo Atlas y Nara.
    configurable = not unread and not unverified and balance["status"] in ("expired", "unconfigured")
    complete = catalogo.profiles().keys() == {item["name"] for item in profiles or ()}
    for item in profiles or ():
        name = item["name"]
        proposed = request.POST.get("identity_" + name, "")
        item["identity"] = item["agent_id"] or (proposed if re.fullmatch("[0-9a-f]{64}", proposed) else "")
        item["individual"] = values.get("limit_" + name, "")
    grant = start_info(project, user) if project else None
    # Con el libro ilegible, un permiso sin leer no acredita que cambiara la versión.
    if project and grant is None and not (unread or real_error or confirm):
        error, status = "version", 409
    from .solicitud_conexion import solicitud_vigente
    from .solicitud_nan import estado_web, token_enabled, modo_titular
    selected = solicitud_vigente(user) if project and project.root.author_id == require_administrator(user) else None
    from .arranque_ejecutor import estado
    owner = bool(project and project.root.author_id == require_administrator(user))
    executor = estado(user, project) if owner else 'unavailable'
    dynamic = modo_titular(user)
    session_context = _session_context(project, user) if owner and (dynamic or token_enabled(project.pk)) else {}
    if session_context.get('session_ready') and real and real['online'] and not real['active'] and not real['unknown']:
        # La solicitud conectada es la referencia, no el plan editable ni la conexión anterior.
        allocations = session_context['connected_allocations']
        if allocations.keys() == {item['name'] for item in real['profiles']}:
            for item in real['profiles']:
                item['proposed'] = str(allocations[item['name']])
            if real['reason'] in ('connection_changed', 'not_connected'):
                session_context['save_allocations'] = True
                real['reason_text'] = ('Save the connected session allocations in this project before preparing the launch.'
                                       if get_language() == 'en' else
                                       'Guarda en este proyecto las asignaciones de la sesión conectada antes de preparar el lanzamiento.')
    return render(request, "portal/fundadores.html", dict(
        **session_context,
        dynamic_owner=dynamic, executor_state=executor, can_start_executor=executor == 'off',
        nan_token_test=dynamic or token_enabled(project.pk if project else None),
        auto_retry_available=bool(confirm and confirm.get('token_test') and latest.data.get('question_id') == 'P1'
                                  and project.settings_snapshot.get('trial', {}).get('simulated_agents') is True),
        resume_originals=bool(confirm and latest.data.get('session_budget') is True and
                              timeline(project.pk, event_id=project.root_id).filter(kind='round.initial').exists()),
        retry_proposal=bool(confirm and project and activacion_real.requiere_continuacion(project)),
        nan_state=estado_web(user, project),
        connection_requested=bool(selected and selected[0] == project.pk),
        launch_checked=request.method == "GET" and request.GET.get("preparar") == "1",
        en=get_language() == "en", project=project, grant=grant, balance=balance, profiles=profiles,
        real=real, real_confirm=confirm, form_values=values,
        real_error=_real_alert(project, user, real_error, real, own=real_own, scope=scope,
                               intention_id=request.POST.get("intention_id")) if real_error else None,
        owner=owner,
        # Tras un inicio rechazado el selector vuelve a una consulta del mismo
        # proyecto. La ruta de inicio solo admite POST y nunca debe repetirse.
        language_path=reverse("project_founders", args=[project.pk]) if project else reverse("founders"),
        projects=() if project else Project.objects.select_related("root").order_by("-activated_at", "pk"),
        unread=unread, unread_profiles=profiles is None, contradicted=contradicted, unverified=unverified,
        online=sum(item["online"] for item in profiles or ()), error=error,
        editable=configurable and complete, missing_cards=configurable and not complete,
        local_block=_local_block(balance, profiles, unverified),
        end=datetime.fromtimestamp(balance["period_end"], UTC) if balance and balance["period_end"] is not None
        and balance["period_end"] < 253402300800 else None,
    ), status=status)


@never_cache
@require_http_methods(["GET", "POST"])
def manage(request, project_id=None):
    require_administrator(request.user)
    project = _project(project_id) if project_id else None
    if request.method == "POST":
        from .solicitud_nan import modo_titular
        if modo_titular(request.user):
            raise PermissionDenied
        try:
            _connect(request.POST, request.user)
        except ValueError:
            return _page(request, project, error="connect", status=400)
        return redirect(request.path)
    return _page(request, project)


@never_cache
@require_POST
def start(request, project_id):
    """J25. El botón confirma la versión visible. Repetir recupera su convocatoria."""
    require_administrator(request.user)
    project = _project(project_id)
    data = request.POST
    try:
        estimates = ("estimated_minutes", "estimated_tokens", "margin")
        _fields(data, {"event_id", "target_version", *estimates}, {"allow_children"})
        if request.FILES or ("allow_children" in data and data["allow_children"] != "1"):
            raise ValueError
        result = ejecucion.start(project_id, data["event_id"], user=request.user,
                                 target_version=data["target_version"], require_contact=True,
                                 allow_children="allow_children" in data,
                                 **{field: _amount(data[field], 1) for field in estimates})
    except ValueError:
        return _page(request, project, error="estimates", status=400)
    except Rejected as exc:
        return _page(request, project, error=exc.error["code"], status=409)
    if not result["execution_id"]:
        return _page(request, project, error=result["status"], status=409)
    return redirect(reverse("project", args=[project_id], query={"vista": "red", "pregunta": "P1"}))


# 13C · Modo real. Cada paso es un POST del titular. Ninguna vista contiene transporte.

def _owned(request, project_id):
    if not getattr(request, "csrf_processing_done", False) or getattr(request, "_dont_enforce_csrf_checks", False):
        raise PermissionDenied
    project = _project(project_id)
    require_owner(request.user, project)
    return project


class MalformedRequest(ValueError):
    """Campos ausentes, ajenos o duplicados, archivos adjuntos u opciones no admitidas."""


def _real_fields(request, required, optional=()):
    """Validar solo la estructura. Los valores numéricos se comprueban después."""
    try:
        _fields(request.POST, required, optional)
    except ValueError:
        raise MalformedRequest from None
    if request.FILES:
        raise MalformedRequest
    return request.POST


def _real_scope(request, extra=(), *, prepare=False):
    """Los nombres propios evitan confundir este formulario con el del ensayo."""
    simple = prepare and not {"real_minutes", "real_margin"}.intersection(request.POST)
    legacy = set() if simple else {"real_minutes", "real_margin"}
    data = _real_fields(request, {"event_id", "target_version", "real_tokens", *legacy, *extra},
                        {"real_children", "open_proposals", "retry_proposal", "auto_retry"} if "cost_consent" in extra else {"real_children"})
    if "real_children" in data and data["real_children"] != "1":
        raise MalformedRequest
    if simple:
        value = data["real_tokens"]
        grouped = re.fullmatch(r"[0-9]{1,3}([., \u00a0\u202f])[0-9]{3}(?:\1[0-9]{3}){0,5}", value)
        total = _amount(value.replace(grouped[1], "") if grouped else value, 2)
        margin = max(1, total // 10)
        minutes, tokens = 30, total - margin
    else:
        minutes, tokens, margin = (_amount(data[key], 1) for key in
                                   ("real_minutes", "real_tokens", "real_margin"))
    return dict(event_id=data["event_id"], target_version=data["target_version"],
                estimated_minutes=minutes, estimated_tokens=tokens, margin=margin,
                allow_children="real_children" in data)


def _session_context(project, user):
    from .models import WebLaunchRequest
    from .preferencias_fundadores import NAMES
    from . import plan_real
    from .solicitud_nan import _vigente
    row = WebLaunchRequest.objects.filter(project=project, owner=user).first()
    session = None
    if row and getattr(row, 'session_budget', False):
        from servidor.agentes.presupuesto_sesion import resumen
        session = resumen(project, user=user)
    from .solicitud_nan import modo_titular, plan_titular, revision_plan
    dynamic = modo_titular(user)
    prerequisite = ''
    if dynamic:
        plan, prerequisite = plan_titular(project)
    else:
        try:
            plan = plan_real.plan_sesion(project) or {}
        except ValueError:
            plan = {}
    errors = {
              'connection_plan': ('Guarda un plan con Atlas, Nara y sus tokens.', 'Save a plan with Atlas, Nara and their tokens.'),
              'connection_models': ('Revisa los modelos y sus capacidades. La prueba admite deepseek-v4-flash, qwen4-max, qwen4-35b-a3b y gemma4.', 'Check model capabilities. The test supports deepseek-v4-flash, qwen4-max, qwen4-35b-a3b and gemma4.'),
              'connection_account': ('No se pudo verificar la cuenta.', 'The account could not be verified.'),
              'connection_profiles': ('No se pudieron verificar las identidades.', 'The identities could not be verified.'),
              'connection_control': ('No se pudo preparar el control de la sesión.', 'Session controls could not be prepared.'),
              'connection_permit': ('Revisa el permiso de ejecución vigente.', 'Check the current execution permit.'),
              'connection_expired': ('La solicitud ha caducado.', 'The request has expired.'),
              'connection_denied': ('Conexión no autorizada. Comprueba la selección y el permiso vigente antes de volver a solicitarla.',
                                    'Connection denied. Check the previous permit.'),
              'connection_failed': ('No se completó la conexión. Comprueba el ejecutor y la selección guardada.',
                                    'Connection failed. Check the runner and saved selection.'),
              'recovery_denied': ('No se pudo reanudar. Comprueba la vigencia del permiso y la identidad de los agentes.',
                                  'Resume denied. Check permit validity and agent identities.'),
              'recovery_failed': ('Falló la recuperación. Revisa las reservas pendientes antes de volver a iniciar.',
                                  'Recovery failed. Check pending reservations before starting again.'),
              'models': ('Revisa los modelos guardados.', 'Check the saved models.'),
              'connection': ('Revisa la conexión privada.', 'Check the private connection.')}
    code = getattr(row, 'error_code', '') if row and row.state == 'error' else ''
    if dynamic and row and row.state in ('pending', 'checking', 'ready') and not _vigente(row):
        code = 'connection_expired'
    if dynamic and row and row.state == 'error' and code not in errors:
        code = 'connection_failed'
    from servidor.agentes.catalogo import REAL_PROFILES
    from .limites_modelos import limites_titular
    topes = {} if dynamic else limites_titular(user)
    faltan = [] if dynamic else sorted({perfil['model'] for perfil in plan.values()} - set(REAL_PROFILES.values()) - set(topes))
    from .arranque_ejecutor import ofrece_rearme
    reinicio = (row.requested_at.isoformat() if session and session['estado'] in ('activa', 'pausada')
                and (row.state == 'stopped' or code == 'recovery_failed' and
                     ofrece_rearme(user, project, row, session['ejecucion'])) else '')
    turnos = _turnos(project, user, session) if session and dynamic else {}
    critica = None
    if session and session['estado'] == 'activa':
        from servidor.agentes.recuperar_critica import oferta
        critica = oferta(project, user=user)
    return dict(critica=critica, turnos=turnos, connected_allocations=row.individual if row and row.state == 'ready' and getattr(row, 'session_budget', False) else {},
                plan_revision=revision_plan(plan) if dynamic else None,
                prerequisite=prerequisite, prerequisite_text=errors[prerequisite][get_language() == 'en'] if prerequisite else '',
                session_code=code if code in errors else 'connection_failed', session_summary=session, session_restart=reinicio, missing_caps=faltan, session_ready=bool(row and row.state == 'ready' and
                getattr(row, 'session_budget', False) and _vigente(row)),
                session_error=errors.get(code, ('Comprueba la conexión y el plan.', 'Check the connection and plan.'))[get_language() == 'en'] if code else '',
                session_profiles=[dict(name=n, model=plan[n]['model'], tokens=str(plan[n]['tokens'])) for n in NAMES if n in plan]
                if {'Atlas', 'Nara'} <= plan.keys() else [])


def _turnos(project, user, session):
    from servidor.agentes import investigacion_real, politica_turno
    policy = politica_turno.vigente(project.pk, session['ejecucion'])
    diagnostico = getattr(investigacion_real, 'diagnostico', None)
    d = diagnostico(project, user) if diagnostico else {}
    en = get_language() == 'en'
    labels = {'bloqueada': 'Blocked', 'esperando': 'Waiting', 'investigando': 'Researching',
              'deliberando': 'Deliberating', 'pausada': 'Paused', 'finalizada': 'Ended', 'error': 'Error',
              'entrada': 'Input', 'saldo': 'Balance', 'contexto': 'Context', 'pendiente': 'Pending',
              'permiso': 'Permission', 'espera': 'Waiting', 'proponer': 'Propose', 'criticar': 'Critique',
              'deliberar': 'Deliberate', 'decidir': 'Decide', 'subpreguntas': 'Subquestions'}
    result = {k: (labels[d[k]] if en else d[k].capitalize()) if d.get(k) in labels else '—'
              for k in ('estado', 'motivo', 'fase')}
    result.update({k: d[k] if type(d.get(k)) is int and d[k] >= 0 else '—'
                   for k in ('entrada', 'prevision', 'margen', 'salida')})
    result['agente'] = d.get('agente') if d.get('agente') in session['agentes'] else '—'
    result['hora'] = (timeline(project.pk).filter(sequence=d['corte']).values_list('occurred_at', flat=True).first()
                      if type(d.get('corte')) is int else None)
    result['bloqueada'] = d.get('estado') == 'bloqueada'
    result['entrada_insuficiente'] = result['bloqueada'] and d.get('motivo') == 'entrada'
    if policy is None and type(result['prevision']) is int and result['prevision'] > 0 and type(result['margen']) is int:
        result['total_original'] = result['prevision'] + result['margen']
    result['politica'] = policy
    return result


@never_cache
@require_POST
@csrf_protect
def control_sesion(request, project_id):
    from django.http import HttpResponse
    project = _owned(request, project_id)
    if request.POST.get('accion') == 'recuperar_critica':
        try:
            data = _real_fields(request, {'ejecucion', 'revision', 'accion', 'intento', 'confirmar'})
            if request.GET or not data['ejecucion'] or data['confirmar'] != '1':
                raise ValueError
            revision = _amount(data['revision'])
            intento = _amount(data['intento'], 1)
        except ValueError:
            return HttpResponse(status=400)
        from servidor.agentes.recuperar_critica import autorizar
        try:
            autorizar(project, user=request.user, ejecucion=data['ejecucion'], revision=revision, intento=intento)
        except (ValueError, PermissionError):
            return HttpResponse('Refresh the session.' if get_language() == 'en' else 'Actualiza la sesión.', status=409)
        return redirect(reverse('project_founders', args=[project.pk]) + '#sesion-investigacion')
    if request.POST.get('accion') == 'configurar':
        from .solicitud_nan import modo_titular
        from servidor.agentes.politica_turno import configurar
        if not modo_titular(request.user):
            raise PermissionDenied
        try:
            data = _real_fields(request, {'ejecucion', 'revision', 'accion', 'modo', 'confirmar'}, {'total'})
            modo = data['modo']
            if (request.GET or not data['ejecucion'] or data['confirmar'] != '1' or modo not in ('manual', 'automatico')
                    or ('total' in data) != (modo == 'manual')):
                raise ValueError
            total = _amount(data['total'], 2) if modo == 'manual' else None
            revision = _amount(data['revision'])
        except ValueError:
            return HttpResponse(status=400)
        try:
            configurar(project, user=request.user, ejecucion=data['ejecucion'], revision=revision, modo=modo, total=total)
        except (PermissionError, ValueError, Rejected):
            return HttpResponse('Refresh the session.' if get_language() == 'en' else 'Actualiza la sesión.', status=409)
        return redirect(reverse('project_founders', args=[project.pk]) + '#sesion-investigacion')
    try:
        data = _real_fields(request, {'ejecucion', 'revision', 'accion'}, {'nombre', 'tokens'})
        action = data['accion']
        from .preferencias_fundadores import NAMES
        name = data.get('nombre')
        if (request.GET or not data['ejecucion'] or action not in ('pausar', 'reanudar', 'ajustar', 'retirar', 'incorporar', 'finalizar')
                or (name is not None and name not in NAMES) or (name and action == 'finalizar')
                or (not name and action not in ('pausar', 'reanudar', 'finalizar'))
                or ('tokens' in data) != (action == 'ajustar')):
            raise ValueError
        revision = _amount(data['revision'])
        tokens = _amount(data['tokens']) if 'tokens' in data else None
    except (ValueError, MalformedRequest):
        return HttpResponse(status=400)
    from servidor.agentes.presupuesto_sesion import cambiar
    try:
        cambiar(project, user=request.user, ejecucion=data['ejecucion'], revision=revision,
                accion=action, nombre=name, tokens=tokens)
    except (ValueError, PermissionError, Rejected):
        return HttpResponse('Refresh the session.' if get_language() == 'en' else 'Actualiza la sesión.', status=409)
    return redirect(reverse('project_founders', args=[project.pk]) + '#sesion-investigacion')


def _real_done(project):
    return redirect(reverse("project_founders", args=[project.pk]) + "#modo-real")


def _connection_block(project, user, limits, present, *, read_balance=None, read_profiles=None, read_link=None):
    """Código del motivo que impide guardar los topes enviados, o vacío.

    limits son los topes ya validados y present las identidades conectadas por nombre.

    Un formulario obtenido antes del cambio no puede eludir el bloqueo que ya muestra la página. Solo una
    lectura completa sin fondo, tanto en el resumen como en el libro, conserva el canal previo al alta.
    Con un fondo, las fichas deben corroborar la presencia en el mismo vínculo y periodo que se usan
    para contrastar los topes y las identidades. Los topes guardados no intervienen, así que se pueden
    corregir. Tampoco lo impide una tarifa pendiente, porque no se consulta el control de gasto.
    Es una comprobación previa, sin bloquear el libro. La definitiva corresponde a activacion_real.
    """
    read_link = read_link or _link_reader(project)
    try:
        models = activacion_real.plan_real.modelos_proyecto(project.pk)
        profiles = [dict(name=name, model=model, online=name in present) for name, model in models.items()]
        presence = _real_presence(project, user, profiles, read_profiles, read_link)
        balance, link = (read_balance or _summary_reader(user))(), read_link()
        # _checked_summary ya descartó los estados desconocidos y los resúmenes incompletos.
        if balance is None:
            return "fund_unchecked"
        status = balance["status"]
        contradicted = _contradicted(balance, link)
        # La misma prioridad que en _real_fund.
        if status in FUND_BLOCKS and not contradicted:
            return FUND_BLOCKS[status]
        if link is None:
            return "fund_unchecked"
        config, binding, now = link
        if config is not None:
            if not isinstance(config, dict):
                return "fund_unchecked"
            if not isinstance(binding, dict) or not _fund_linked(project.pk, config, binding, models, now):
                return "fund_incomplete"
        if contradicted:
            return "fund_unchecked"
        if presence != "done":
            return "presence_unchecked"
        if config is None:
            return ""
        requested = dict(limits, profiles=present, models=models)
        return "limits_mismatch" if _limits_differ(config, binding, requested) else ""
    except NotAuthorized:
        raise
    except (Rejected, PermissionError, *BOOK_ERRORS):
        return "fund_unchecked"


@never_cache
@require_POST
@csrf_protect
def connect_real(request, project_id):
    """Guardar los límites de Atlas y Nara si coinciden con el fondo existente. No autoriza ni arranca."""
    project = _owned(request, project_id)
    from .solicitud_nan import modo_titular, _vigente
    if modo_titular(request.user):
        from .models import WebLaunchRequest
        row = WebLaunchRequest.objects.filter(project=project, owner=request.user, state='ready', session_budget=True).first()
        if not row or not _vigente(row) or any(request.POST.getlist('real_limit_' + n) != [str(v)]
                                              for n, v in row.individual.items()) or 'real_daily_tokens' in request.POST:
            raise PermissionDenied
    # Si el fondo desaparece después de acreditar la presencia, no se vuelve al canal previo al alta.
    read_link = _link_reader(project)
    form = False
    try:
        present = {item["name"]: item["agent_id"]
                   for item in activacion_real.presencia(project.pk, user=request.user)}
    except (*REAL_ERRORS, *BOOK_ERRORS):
        present = {}
    if (not {'Atlas', 'Nara'} <= present.keys()
            or present.keys() != activacion_real.plan_real.modelos_proyecto(project.pk).keys()):
        # Una lista incompleta puede deberse a un fallo de lectura. _real_alert solo anuncia una
        # desconexión si la lectura que muestra la página también la confirma.
        return _page(request, project, real_error="profiles_offline", real_own=True, status=409)
    try:
        # Solo un ValueError de este tramo procede del formulario. Los demás son lecturas del estado.
        form = True
        data = _real_fields(request, {"real_limit_" + name for name in present}, {"real_daily_tokens"})
        config = dict(individual={uid: _amount(data["real_limit_" + name], 1) for name, uid in present.items()})
        if "real_daily_tokens" in data:
            config["daily_tokens"] = _amount(data["real_daily_tokens"], 1)
        normalized = activacion_real.limites_conexion(project.pk, config, present.values())
        form = False
        # Lo más cerca posible de la escritura, porque el fondo pudo cambiar desde que se mostró el formulario.
        readers = dict(read_balance=_summary_reader(request.user),
                       read_profiles=_profiles_reader(project, request.user), read_link=read_link)
        block = _connection_block(project, request.user, normalized, present, **readers)
        if block:
            return _page(request, project, real_error=block, real_own=True, status=409, **readers)
        try:
            state = activacion_real.conectar(project.pk, user=request.user, config=config)
            rejected = getattr(state, "rejected", "")
        except activacion_real.IdentidadesCambiadas:
            # El formulario era válido con las identidades leídas arriba. Cambiaron antes del bloqueo.
            state, rejected = {}, "connection_changed"
    except REAL_ERRORS as exc:
        return _page(request, project, real_error=_real_code(exc), status=409)
    except MalformedRequest:
        return _page(request, project, real_error="request", real_own=True, status=400)
    except BOOK_ERRORS:
        return _page(request, project, real_error="limits", real_own=form, status=400)
    # conectar no guarda nada si un requisito cambió entre la consulta y el bloqueo. El rechazo se atiende
    # primero, porque una configuración anterior idéntica no acredita que esta solicitud se aplicara.
    saved = timeline(project.pk).filter(kind=activacion_real.CONFIG).last()
    if rejected or not saved or any(saved.data[key] != value for key, value in config.items()):
        reason, block = rejected or state["reason"], ""
        if reason == "connection_changed":
            # El fondo cambió tras la comprobación previa. Unas lecturas nuevas explican la causa concreta.
            block = _connection_block(project, request.user, normalized, present)
            if rejected and not block:
                # El contraste bajo bloqueo rechazó esta solicitud, pero ahora todo coincide. No se
                # atribuye a los topes una diferencia que la lectura actual desmiente.
                block = "concurrent_change"
        return _page(request, project, real_error=block or reason or "requirement_missing",
                     real_own=bool(block), status=409)
    return _real_done(project)


def _preparation_block(project, user, read_balance, read_profiles, read_link=None):
    """Código del motivo por el que la página no ofrecería confirmar el inicio, o vacío.

    preparar_inicio puede guardar una intención. Antes se aplica la misma política que en real_info a
    lo que activacion_real no contrasta, es decir, el resumen, el vínculo y las fichas. Para ello se
    parte de un diagnóstico favorable. Si no lo es, preparar_inicio lo rechaza sin escribir, y por eso
    aquí no se consulta el control de gasto.
    Es una comprobación previa, sin bloquear el libro. La definitiva corresponde a activacion_real.
    """
    saved = timeline(project.pk, event_id=project.root_id).filter(kind=activacion_real.CONFIG).last()
    # Sin una conexión válida no puede haber intención. Con el permiso vigente solo se recupera la suya.
    if not activacion_real._config_valida(project, saved) or _permit_active(project, user):
        return ""
    read_link = read_link or _link_reader(project)
    profiles = [dict(name=name, model=model, online=True)
                for name, model in saved.data['models'].items()]
    presence = _real_presence(project, user, profiles, read_profiles, read_link)
    fund, rates, limits, incomplete = _real_fund(
        project, user, read_balance(), "", saved, True, "", read_link())
    if fund in FUND_BLOCKS:
        return FUND_BLOCKS[fund]
    if incomplete:
        return "fund_incomplete"
    if presence != "done":
        # _real_alert distingue una desconexión de una lectura fallida o contradictoria.
        return "profiles_offline"
    return "connection_changed" if rates != "done" or limits != "done" else ""


def _check_preparation(request, project, scope, *, book=None, block=""):
    """Emitir el rechazo que daría preparar_inicio, en el mismo orden, sin bloquear ni escribir.

    Solo se usa si _preparation_block ya impide preparar, con el código block. Conserva el código más
    preciso de la solicitud, del proyecto o del control de gasto. No autoriza nada ni sustituye la
    validación final. Si vuelve sin excepción, la vista rechaza la solicitud con block.
    """
    user = request.user
    limits = activacion_real._solicitud(request, user, **scope)
    project = activacion_real._proyecto(project.pk, user)
    if not activacion_real._modo_perfiles():
        raise NotAuthorized("profiles_unavailable")
    graph = activacion_real.snapshot(project.pk)
    if (not activacion_real._raiz(project, graph) or scope["event_id"] != project.root_id
            or scope["target_version"] != f"V{project.root.version}"):
        raise NotAuthorized("Solo se autoriza la versión vigente de P1")
    if activacion_real.project_state(project.pk, until=graph.cut) != "active":
        raise NotAuthorized("Proyecto inactivo")
    # El resumen puede acreditar el vencimiento después de leer los contactos.
    # Mantener esa lectura para no anteponer una desconexión a un error de previsión.
    try:
        activacion_real._alcance_disponible(
            project, graph, user, _diagnosis_time(book), book, limits, scope["allow_children"])
    except NotAuthorized as exc:
        if block != "fund_expired" or book is None or str(exc) != "fund_not_configured":
            raise
        # El control de gasto lee su propio reloj y ya ve el periodo terminado. Contrastar la previsión
        # con el fondo de la lectura conservada. _vinculo mantiene el rechazo si tampoco era vigente entonces.
        config = activacion_real._config_row(graph)
        binding = activacion_real._vinculo(book, project.pk, config)
        activacion_real._alcance(project, config, limits, scope["allow_children"], binding)


@never_cache
@require_POST
@csrf_protect
def prepare_real(request, project_id):
    """Mostrar el alcance exacto que confirmará el titular. No concede gasto."""
    project = _owned(request, project_id)
    # Solo para el rechazo, que se explica con las mismas lecturas que lo decidieron, incluso si fallaron.
    readers = dict(read_balance=_summary_reader(request.user), read_profiles=_profiles_reader(project, request.user))
    scope = None
    try:
        scope = _real_scope(request, prepare=True)
        book, seen = _diagnosis_book()
        readers["read_link"] = _link_reader(project, seen)
        block = _preparation_block(project, request.user, **readers)
        if block:
            _check_preparation(request, project, scope, book=book, block=block)
            return _page(request, project, real_error=block, real_own=True, scope=scope, status=409, **readers)
        intention = activacion_real.preparar_inicio(project.pk, user=request.user, request=request, **scope)
    except REAL_ERRORS as exc:
        return _page(request, project, real_error=_real_code(exc), scope=scope, status=409, **readers)
    except BOOK_ERRORS as exc:
        code, own = _scope_error(project, exc, scope)
        return _page(request, project, real_error=code, real_own=own, status=400, **readers)
    # Las lecturas anteriores a la escritura ya no acreditan nada. _page renueva el resumen, las fichas
    # y el vínculo, y retira la confirmación si alguno cambió.
    return _page(request, project, confirm=dict(scope, **intention))


@never_cache
@require_POST
@csrf_protect
def start_real(request, project_id):
    """Confirmar una intención. El doble clic recupera el mismo permiso."""
    project = _owned(request, project_id)
    scope = None
    try:
        fields = {"intention_id", "cost_consent"}
        by_session = 'session_budget' in request.POST
        if by_session:
            from .solicitud_nan import token_enabled
            if (not token_enabled(project.pk) or request.POST.getlist('session_budget') != ['1']
                    or request.POST.getlist('cost_consent') != ['tokens-v2']):
                raise MalformedRequest
            fields.add('session_budget')
            from .solicitud_nan import modo_titular
            if modo_titular(request.user):
                fields.add('modo_turno')
                if request.POST.get('modo_turno') not in ('manual', 'automatico'):
                    raise MalformedRequest
        scope = _real_scope(request, fields)
        if by_session:
            scope['session_budget'] = True
            if 'modo_turno' in fields:
                scope['modo_turno'] = request.POST['modo_turno']
        if request.POST.getlist("cost_consent") not in (["launch-v1"], ["tokens-v1"], ["tokens-v2"]):
            raise MalformedRequest
        scope["cost_consent"] = request.POST["cost_consent"]
        activacion_real.iniciar(project.pk, user=request.user, request=request, **scope)
    except REAL_ERRORS as exc:
        return _page(request, project, real_error=_real_code(exc), scope=scope, status=409)
    except BOOK_ERRORS as exc:
        code, own = _scope_error(project, exc, scope, request.POST.get("intention_id"))
        return _page(request, project, real_error=code, real_own=own, status=400)
    return _real_done(project)


@never_cache
@require_POST
@csrf_protect
def revoke_real(request, project_id):
    """Impedir más turnos. Conserva los usos por conciliar y admite repetición."""
    project = _owned(request, project_id)
    try:
        data = _real_fields(request, {"execution_id"})
        activacion_real.revocar(project.pk, user=request.user, execution_id=data["execution_id"])
    except REAL_ERRORS as exc:
        return _page(request, project, real_error=_real_code(exc), status=409)
    except ValueError:
        # Revocar no consulta el control de gasto. El defecto solo puede estar en la solicitud.
        return _page(request, project, real_error="request", real_own=True, status=400)
    return _real_done(project)
