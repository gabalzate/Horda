"""13C · P04 · Activación del modo real de los fundadores.

Tres pasos distintos, ninguno de los cuales envía nada a un proveedor:

1. Preparación. El ejecutor privado (P08) registra cada latido y cierre en el
   libro del proyecto (P03). La lectura (presencia) comprueba la identidad,
   el modelo y la vigencia. Antes del fondo se admite la acreditación local.
2. Conexión. El titular fija daily_tokens e individual por agent_id (conectar).
   Se guarda por proyecto, sin secretos. No autoriza ni arranca. Si ya hay un fondo,
   solo se guardan los topes que coinciden con él, contrastados bajo bloqueo.
3. Autorización. Solo un POST con CSRF del titular sobre P1 (iniciar) crea el
   permiso real, durable, revocable (revocar) e idempotente ante una repetición
   idéntica. Queda vinculado al proyecto, la versión, la conexión, los límites y
   los modelos. Las hijas solo lo heredan por una división válida y con
   allow_children explícito.

Cada autorización consume una intención emitida antes por el servidor (preparar_inicio),
guardada con el alcance y la conexión exactos. La intención no concede gasto. Antes
del alta del fondo se puede recuperar un acuse vigente aunque caduque la caché.
Tras el alta, repetir la solicitud exige presencia del par en el libro del proyecto.
Volver a autorizar tras revocarlo exige otra intención y otra confirmación.

La configuración simulada de la plantilla, execution.start, planning.enable y los
permisos manuales del piloto no conceden gasto en este modo.

Este módulo no contiene transporte ni credenciales. Importarlo, conectar, reiniciar
o abrir el portal no abre conexiones de red. LA_HORDA_SOLO_FICTICIOS lo aplica el
transporte (P07/P08); aquí no hay transporte que desactivar.

Requisitos pendientes que bloquean solo el uso real (ready=False) mientras falten:
- servidor.agentes.presupuesto_real (perfiles y comprobar). Sin él: profiles_unavailable
  o budget_unavailable. Tarifas, versión y saldo verificados son responsabilidad suya.
- La preparación opcional previa al fondo usa caché. Con el fondo configurado
  basta la base compartida por el portal y el ejecutor privado.
- El portal debe incluir el intention_id de preparar_inicio una sola vez en el
  POST de confirmación. El argumento opcional solo sirve para cotejarlo.
  Sin intención, iniciar rechaza con intention_required.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
import importlib
import re
import time

from django.core.cache import cache
from django.http import HttpRequest

from servidor.investigacion.acciones import append, editing, timeline
from servidor.investigacion.grafo import snapshot
from .configuracion import POR_IDENTIDAD, real_estimates, real_identifier, real_limits
from .estado import project_state
from . import plan_real
from .models import Project
from .proyectos import NotAuthorized, _digest, require_owner

MODE = "real"
CONFIG, PERMIT, REVOKE = "real.config", "real.permit", "real.revoke"
INTENT = "real.intent"
BUDGET_MODULE = "servidor.agentes.presupuesto_real"
PRESENCE_KEY = "la_horda:13c:presencia"
PRESENCE_TTL = 300  # segundos. P08 renueva antes de que venza.
_PRESENCE_KEYS = frozenset({"name", "model", "agent_id", "expires_at"})
_libro_presencia = ContextVar("libro_presencia", default=(None, None))
_EXECUTION = re.compile("[0-9a-f]{32}")
_VERSION = re.compile("V[1-9][0-9]*")


# ----------------------------------------------------------------- utilidades

def _now(now):
    if now is None:
        return int(time.time())
    if type(now) is not int or now <= 0:
        raise ValueError("Fecha no válida")
    return now


def _proyecto(project_id, user):
    if not real_identifier(project_id):
        raise ValueError("Proyecto no válido")
    try:
        project = Project.objects.select_related("root").get(pk=project_id)
    except Project.DoesNotExist:
        raise NotAuthorized("Proyecto no autorizado") from None
    require_owner(user, project)
    return project


def _budget_module():
    try:
        return importlib.import_module(BUDGET_MODULE)
    except ModuleNotFoundError as exc:
        if exc.name != BUDGET_MODULE:
            raise
        return None


def _modo_perfiles():
    """Perfiles {name: model} del modo real según presupuesto_real. Vacío si falta."""
    module = _budget_module()
    if module is None:
        return {}
    profiles = module.perfiles()
    if (type(profiles) is not dict or profiles.keys() != {"Atlas", "Nara"}
            or not all(real_identifier(v) for v in profiles.values())):
        return {}
    return dict(profiles)


def _comprobar_fondo(project_id, user):
    """Fondo, tarifa y saldo según presupuesto_real. Sin módulo no hay gasto posible."""
    module = _budget_module()
    if module is None:
        return dict(ready=False, reason="budget_unavailable")
    result = module.comprobar(project_id, user=user)
    if (type(result) is not dict or set(result) != {"ready", "reason"}
            or type(result["ready"]) is not bool or type(result["reason"]) is not str):
        return dict(ready=False, reason="budget_invalid")
    if not result["ready"] or result["reason"]:
        return dict(ready=False, reason=result["reason"] or "budget_blocked")
    return dict(ready=True, reason="")


def _identidades_validas(identities):
    from servidor.agentes.catalogo import FOUNDERS

    return (type(identities) is dict and identities.keys() == FOUNDERS
            and all(real_identifier(uid) for uid in identities.values())
            and len(set(identities.values())) == len(FOUNDERS))


def _fondo_registrado():
    """El primer registro del fondo común cierra el canal local para todos los proyectos."""
    from servidor.agentes.models import FounderEvent

    return FounderEvent.objects.filter(kind="connect").exists()


def _identidades_acreditadas():
    """Antes de configurar el fondo, P08 acredita localmente las cinco identidades."""
    from servidor.agentes.models import FounderEvent

    connection = FounderEvent.objects.filter(kind="connect").order_by("-sequence").first()
    if connection is None:
        identities = cache.get(PRESENCE_KEY + ":identities")
    else:
        identities = connection.data.get("identities") if type(connection.data) is dict else None
    if not _identidades_validas(identities):
        return {}
    if connection and not all(FounderEvent.owns_identity(uid) for uid in identities.values()):
        return {}
    return identities


def _nombres_proyecto(project):
    founders = project.settings_snapshot.get("founders") or {}
    return {p.get("name") for p in founders.get("profiles") or () if type(p) is dict}


def _exigir_post(request, user):
    """Solo un POST que haya superado CsrfViewMiddleware, de la misma cuenta.

    El middleware marca csrf_processing_done también en GET, por eso se exige POST.
    Las vistas exentas no lo marcan. El cliente de pruebas sin comprobación de CSRF
    tampoco vale como autorización.
    """
    owner = getattr(request, "user", None)
    if (not isinstance(request, HttpRequest) or request.method != "POST"
            or getattr(request, "csrf_processing_done", False) is not True
            or getattr(request, "_dont_enforce_csrf_checks", False)
            or not getattr(owner, "is_authenticated", False) or not getattr(owner, "is_active", False)
            or not getattr(owner, "is_superuser", False) or getattr(owner, "pk", None) is None
            or getattr(owner, "pk", None) != getattr(user, "pk", None)):
        raise NotAuthorized("Autoriza P1 con un envío POST protegido del titular")


# ------------------------------------------------------- canal de presencia

def _entrada(item):
    if type(item) is not dict or set(item) != _PRESENCE_KEYS:
        raise ValueError("Presencia con campos no admitidos")
    if not all(real_identifier(item[k]) for k in ("name", "model", "agent_id")):
        raise ValueError("Presencia con identificadores no válidos")
    if type(item["expires_at"]) is not int or item["expires_at"] <= 0:
        raise ValueError("Vigencia de presencia no válida")
    return {k: item[k] for k in _PRESENCE_KEYS}


def registrar_presencia(registros, *, identidades=None, now=None, project_id=None):
    """Canal de preparación local previa al fondo. Registra o renueva sin envío.

    Cada registro es {name, model, agent_id, expires_at}. Solo se admiten perfiles del
    modo real con su modelo y la identidad de la acreditación local, y una vigencia de
    como máximo PRESENCE_TTL segundos. Antes de conectar el fondo, el proceso privado
    aporta también identidades={nombre: id} desde su acreditación local. Nunca aceptar
    estos datos desde una vista. El libro, cuando existe, tiene precedencia.
    """
    moment = _now(now)
    if type(registros) is not list or not registros:
        raise ValueError("Indica al menos un registro de presencia")
    entries = [_entrada(item) for item in registros]
    if len({e["name"] for e in entries}) != len(entries):
        raise ValueError("Perfil repetido en la presencia")
    profiles = _modo_perfiles() if project_id is None else plan_real.modelos_proyecto(project_id)
    if not profiles:
        raise NotAuthorized("profiles_unavailable")
    accredited = _identidades_acreditadas()
    if identidades is not None:
        if not _identidades_validas(identidades):
            raise ValueError("Acreditación local no válida")
        if accredited and identidades != accredited:
            raise NotAuthorized("Identidades distintas de la acreditación local")
        if not accredited and _fondo_registrado():
            raise NotAuthorized("Conexión sin acreditar")
        accredited = identidades.copy()
    for entry in entries:
        if not moment < entry["expires_at"] <= moment + PRESENCE_TTL:
            raise ValueError("Vigencia de presencia no válida")
        if profiles.get(entry["name"]) != entry["model"] or accredited.get(entry["name"]) != entry["agent_id"]:
            raise NotAuthorized("Perfil no acreditado para el modo real")
    if identidades is not None:
        cache.set(PRESENCE_KEY + ":identities", accredited, PRESENCE_TTL)
    for entry in entries:
        cache.set(PRESENCE_KEY + ":" + entry["name"], entry, PRESENCE_TTL)
    return len(entries)


def _contact_expiry(contact):
    """El kit incluye el último segundo de silencio. La ficha usa un fin exclusivo."""
    from kit import cliente

    return int((contact + cliente.MAX_SILENCE).timestamp()) + 1


def _vigencia_contacto(contact, start, end, now):
    """La tolerancia al silencio solo se aplica a contactos ya ocurridos en este periodo."""
    if (not isinstance(contact, datetime) or type(start) is not int or type(end) is not int
            or not start <= contact.timestamp() <= now < end):
        return None
    expires = _contact_expiry(contact)
    if now < expires <= now + PRESENCE_TTL:
        return min(expires, end)
    return None


def _fichas_por_nombre(entries):
    """Validar el conjunto antes de seleccionar a Atlas y Nara, incluso las fichas sin conexión."""
    from servidor.agentes.catalogo import FOUNDERS

    cards, identities = {}, set()
    for card in entries:
        if type(card) is not dict:
            raise ValueError("Ficha no válida")
        name, uid = card["name"], card["agent_id"]
        if type(name) is not str or name not in FOUNDERS or name in cards:
            raise ValueError("Nombre de fundador no válido o repetido")
        # Antes de configurar el fondo varias fichas pueden carecer de huella.
        if type(uid) is not str or (uid and (uid in identities or not re.fullmatch("[0-9a-f]{64}", uid))):
            raise ValueError("Huella de fundador no válida o repetida")
        if uid:
            identities.add(uid)
        cards[name] = card
    return cards


def _presencia_fondo(project, now, profiles, accredited, names, *, book=None):
    """Solo las consultas sin libro pueden reconstruirlo en el instante solicitado.

    Bajo bloqueo mandan los contactos, el periodo y el instante del mismo libro que
    acredita los topes. Una lectura posterior solo puede acortar la vigencia.
    """
    from kit import cliente
    from servidor.agentes import fundadores

    try:
        if book is None:
            book = fundadores._Book(now)
        binding = book.project_profiles.get(project.pk)
        if (type(binding) is not dict or binding.get("project_id") != project.pk
                or binding.get("models") != profiles or type(book.config) is not dict
                or not accredited or book.config.get("identities") != accredited
                or type(binding.get("period_start")) is not int
                or binding["period_start"] != book.config.get("period_start")):
            return []
        start, end = book.config["period_start"], book.config["period_end"]
        cards = fundadores._profiles(book, project.pk, binding=binding)
        found = []
        for name, card in _fichas_por_nombre(cards).items():
            if name not in names or name not in profiles:
                continue
            if (card["online"] is not True
                    or profiles[name] != card["model"]
                    or accredited.get(name) != card["agent_id"]):
                continue
            last = cliente.contact_time(card["last_seen"])
            expires = _vigencia_contacto(last, start, end, book.now)
            # Si el periodo o el contacto venció desde la lectura, ya no sirve.
            if expires is not None and now < expires:
                found.append(dict(name=name, model=card["model"], agent_id=card["agent_id"], expires_at=expires))
        return found
    except (KeyError, ValueError, TypeError, OverflowError):
        return []


def _presentes_con_libro(project, now, book):
    """Compartir el libro de esta lectura sin cambiar la llamada histórica de F04."""
    token = _libro_presencia.set((project, book))
    try:
        return _presentes(project, now)
    finally:
        _libro_presencia.reset(token)


def _presentes(project, now):
    """Presencia del proyecto en el libro o, antes del alta, en la caché local."""
    current, book = _libro_presencia.get()
    from servidor.agentes import fundadores
    try:
        if current is not project or book is None:
            book = fundadores._Book(now)
        profiles = plan_real.modelos_proyecto(project.pk, book=book)
    except ValueError:
        return []
    if not profiles:
        return []
    accredited, names = _identidades_acreditadas(), _nombres_proyecto(project)
    if _fondo_registrado():
        return _presencia_fondo(project, now, profiles, accredited, names, book=book)
    found = []
    for name, model in profiles.items():
        entry = cache.get(PRESENCE_KEY + ":" + name)
        if (name not in names or name not in accredited or type(entry) is not dict or set(entry) != _PRESENCE_KEYS
                or entry["name"] != name or entry["model"] != model
                or entry["agent_id"] != accredited.get(name)
                or type(entry["expires_at"]) is not int
                or not now < entry["expires_at"] <= now + PRESENCE_TTL):
            continue
        found.append(dict(name=name, model=model, agent_id=entry["agent_id"], expires_at=entry["expires_at"]))
    return found


def _rechazo_presencia(project, book, now, models, identities):
    """Último control bajo bloqueo, una vez terminadas las consultas y estimaciones.

    El libro bloqueado fija los contactos. Cada vencimiento incluye el fin
    exclusivo del periodo. Leer el reloj después de reconstruir las dos fichas
    impide prolongar su vigencia con el instante de entrada o un now anterior.
    """
    if not _fondo_registrado():
        # Antes del alta se conserva el canal local y el acuse sin caché de 13C.
        return ""
    present = _presencia_fondo(project, book.now, models, _identidades_acreditadas(),
                               _nombres_proyecto(project), book=book)
    if len(present) != len(models) or {item["name"] for item in present} != models.keys():
        return "profiles_offline"
    if any(item["model"] != models[item["name"]]
           or item["agent_id"] != identities[item["name"]] for item in present):
        return "connection_changed"
    expires = min(item["expires_at"] for item in present)
    requested = book.now if now is None else _now(now)
    instant = _now(None)
    if instant < book.now or max(instant, requested) >= expires:
        return "profiles_offline"
    return ""


def presencia(project_id, *, user, now=None):
    """Lista de {name, model, agent_id, expires_at} vigente. Vacía sin acreditación."""
    return _presentes(_proyecto(project_id, user), _now(now))


# ----------------------------------------------------------- estado y conexión

def _config_row(graph):
    return timeline(graph.project_id, until=graph.cut).filter(kind=CONFIG).last()


def _raiz(project, graph):
    node = graph.nodes.get("P1")
    return (graph.root == "P1" and node is not None and node["event_id"] == project.root_id
            and node["version"] == project.root.version and node["question_id"] == "P1")


def _ronda_disponible(project, graph):
    rows = timeline(project.pk, event_id=project.root_id, until=graph.cut)
    opening = rows.filter(kind="round.start").first()
    return (opening is not None and (opening.data.get("visible_from") or 0) <= graph.cut
            and not graph.nodes["P1"]["decision"]
            and not rows.filter(kind="round.reveal").exists()
            and (not rows.filter(kind="round.initial").exists() or _sesion_previa(project, rows, graph)))


def _sesion_previa(project, rows, graph):
    """Solo originales acreditados de sesiones terminadas, nunca una ronda ajena."""
    from servidor.agentes import planificacion, presupuesto_sesion
    from servidor.agentes.models import SessionBudget
    if not planificacion.receipts_match(rows):
        return False
    config = _config_row(graph)
    if not _config_valida(project, config):
        return False
    profiles = {uid: config.data['models'][n] for n, uid in config.data['profiles'].items()}
    for ack in rows.filter(kind='planning.receipt'):
        attempt = _intentos_raiz(project).filter(request_id=ack.data['request_id'], holder_id=ack.actor_id,
            state='completado', reconciled_at__isnull=False).defer('response').first()
        if not attempt or ack.actor_id not in profiles:
            return False
        x = attempt.execution_id
        grant = rows.filter(kind=PERMIT, pk=x, actor_id=project.root.author_id,
                            data__session_budget=True, data__cost_consent='tokens-v2').first()
        if (not grant or not _revocado(grant) or grant.sequence != attempt.permission_sequence
                or not any(uid == ack.actor_id and grant.data['models'][n] == profiles[uid]
                           for n, uid in grant.data['identities'].items())):
            return False
        budget = SessionBudget.objects.filter(project_id=project.pk, execution=x).first()
        if not budget or presupuesto_sesion._ciclo(budget) not in ('finalizada', 'revocada'):
            return False
    return rows.filter(kind='planning.receipt').exists()


def limites_conexion(project_id, config, agent_ids=None, *, book=None):
    """Solo un vínculo de sesión acreditado permite superar el máximo histórico."""
    from .configuracion import REAL_TOKEN_MAX, session_limits
    individual = config.get('individual') if type(config) is dict else None
    if type(individual) is not dict or not any(type(n) is int and n > REAL_TOKEN_MAX for n in individual.values()):
        return real_limits(config, agent_ids)
    limits = session_limits(config, agent_ids)
    from servidor.agentes import fundadores
    if _fondo_registrado():
        ledger = book if book is not None else fundadores._Book(None)
        binding = ledger.project_profiles.get(project_id)
        if (type(binding) is dict and binding.get('session_budget') is True
                and binding.get('project_id') == project_id and binding.get('individual') == individual
                and all(type(n) is int for n in binding['individual'].values())):
            return limits
    return real_limits(config, agent_ids)


def _config_valida(project, row):
    if (not row or row.event_id != project.root_id or row.actor_id != project.root.author_id
            or type(row.data) is not dict or row.data.get("mode") != MODE
            or row.data.keys() != {"mode", "daily_tokens", "individual", "profiles", "models"}):
        return False
    data = row.data
    profiles = data["profiles"]
    if (type(profiles) is not dict or type(data['models']) is not dict or profiles.keys() != data['models'].keys()
            or not all(real_identifier(uid) for uid in profiles.values())
            or not (plan_real.par_valido(data['models'], _modo_perfiles()) or plan_real.modelos_sesion(data['models']))):
        return False
    try:
        limites_conexion(project.pk, dict(daily_tokens=data["daily_tokens"], individual=data["individual"]), profiles.values())
    except ValueError:
        return False
    return True


def _saldo_incluido(value):
    """Entero estricto y positivo, con el mismo máximo que presupuesto_real. True y 1.0 no lo acreditan."""
    return type(value) is int and 0 < value < 2**63


def _vinculo(book, project_id, config):
    """Proyección mínima del libro. No copiar la conexión ni recalcular el saldo.

    Con un fondo registrado exige también un saldo incluido válido, de modo que ningún permiso ni
    acuse se recupera sin él. Se comprueba al final para que unos topes distintos conserven su código.
    """
    from servidor.agentes import catalogo

    fund = book.config
    binding = book.project_profiles.get(project_id)
    if type(fund) is not dict or type(binding) is not dict or binding.get("project_id") != project_id:
        raise NotAuthorized("project_profiles_missing")
    start, end = fund.get("period_start"), fund.get("period_end")
    try:
        current = catalogo.provider_window(now=book.now, period_start=start, period_end=end)
    except ValueError:
        current = False
    if not current or type(binding.get("period_start")) is not int or binding["period_start"] != start:
        raise NotAuthorized("fund_not_configured")
    if fund.get("included_only") is not True:
        raise NotAuthorized("cannot_prevent_top_up")
    data = config.data
    session = binding.get('session_budget') is True
    if (not session and data['models'].keys() != {'Atlas', 'Nara'}
            or binding.get("models") != data["models"]
            or not session and not _topes_del_fondo(fund.get("daily_tokens"), fund.get("individual"), data["profiles"].values())):
        raise NotAuthorized("connection_changed")
    try:
        rates = catalogo.validate_rates(binding.get("rates"), data["models"].values())
        scope = dict(period_start=start, period_end=end, models=data["models"],
                     identities=data["profiles"], individual=data["individual"],
                     daily_tokens=data["daily_tokens"], rates=rates)
        if session:
            scope['session_budget'] = True
        _budget_module()._contrastar_fondo(scope, fund, binding=binding)
    except (PermissionError, ValueError):
        raise NotAuthorized("connection_changed") from None
    link = dict(period_start=start, period_end=end, included_only=True, rates_sha256=_digest(rates))
    versions = {m: r["version"] for m, r in rates.items()}
    if any(v.startswith("prueba-tokens-v1:") for v in versions.values()):
        from .solicitud_nan import token_enabled
        if (not token_enabled(project_id) or not session and set(data["models"]) != {"Atlas", "Nara"}
                or any(versions.get(m) != f"prueba-tokens-v1:{project_id}" for m in data["models"].values())):
            raise NotAuthorized("connection_changed")
        link["token_test_versions"] = versions
    if session:
        if 'token_test_versions' not in link:
            raise NotAuthorized('connection_changed')
        link['session_budget'] = True
    if _fondo_registrado():
        # Vincular el importe inicial del periodo, nunca el disponible tras cada reserva.
        # El canal histórico anterior al alta carece de ese dato.
        if not _saldo_incluido(fund.get("included_micros")):
            raise NotAuthorized("unknown_balance")
        link["included_micros"] = fund["included_micros"]
    return link


def _diagnostico(project, graph, user, now, *, book=None):
    profiles = plan_real.modelos_proyecto(project.pk, book=book)
    names = _nombres_proyecto(project)
    present = {e["name"]: e for e in _presentes_con_libro(project, now, book)}
    # Incluso con un vínculo ilegible el portal debe explicar ambos perfiles.
    display = profiles or _modo_perfiles()
    listing = [dict(name=n, model=m, online=n in present) for n, m in display.items() if n in names]
    config = _config_row(graph)
    binding = None
    state = project_state(project.pk, until=graph.cut)
    if state != "active":
        reason = str(state)
    elif not _raiz(project, graph):
        reason = "execution_version_changed"
    elif not profiles and display:
        reason = "connection_changed"
    elif not profiles or any(name not in names for name in profiles):
        reason = "profiles_unavailable"
    elif len(present) != len(profiles):
        reason = "profiles_offline"
    elif config is None:
        reason = "not_connected"
    elif (not _config_valida(project, config)
            or config.data["profiles"] != {n: e["agent_id"] for n, e in present.items()}):
        reason = "connection_changed"
    else:
        reason = _comprobar_fondo(project.pk, user)["reason"]
        if not reason:
            from servidor.agentes import fundadores

            try:
                binding = _vinculo(book if book is not None else fundadores._Book(None), project.pk, config)
            except NotAuthorized as exc:
                reason = str(exc)
    return listing, config, reason, binding


def _revocado(grant):
    return timeline(grant.project_id).filter(kind=REVOKE, sequence__gt=grant.sequence,
                                              data__execution_id=grant.pk.hex).exists()


def _ultimo_movimiento(project, *, until=None):
    return timeline(project.pk, until=until).filter(kind__in=(CONFIG, INTENT, PERMIT, REVOKE)).last()


def _vigente(project, graph, config, *, book=None):
    """La caducidad del latido impide reservar, pero no borra el permiso del titular."""
    if not _raiz(project, graph) or not _config_valida(project, config):
        return None
    grant = timeline(project.pk, until=graph.cut).filter(kind=PERMIT).last()
    if (not grant or grant.sequence <= config.sequence or grant.event_id != project.root_id
            or grant.actor_id != project.root.author_id or _revocado(grant)):
        return None
    data = grant.data
    if (type(data) is not dict or type(data.get("allow_children")) is not bool
            or type(data.get("intention_id")) is not str or not _EXECUTION.fullmatch(data["intention_id"])):
        return None
    # Reconstruir la misma condición que exigió iniciar al consumir la intención.
    # Un permiso copiado tras una revocación tampoco puede reutilizarla.
    intention = _ultimo_movimiento(project, until=grant.sequence - 1)
    if (not intention or intention.kind != INTENT or intention.sequence <= config.sequence
            or intention.pk.hex != data["intention_id"] or intention.event_id != grant.event_id
            or intention.actor_id != grant.actor_id):
        return None
    from servidor.agentes import fundadores

    try:
        limits = real_estimates(estimated_minutes=data.get("estimated_minutes"),
                                estimated_tokens=data.get("estimated_tokens"), margin=data.get("margin"))
        binding = _vinculo(book if book is not None else fundadores._Book(None), project.pk, config)
        scope = _alcance(project, config, limits, data["allow_children"], binding)
        if 'founder_plan' in data:
            _fijar_plan(scope, plan_real.validar_plan(data['founder_plan'], scope['models'], _modo_perfiles(),
                                                     session_budget=scope.get('session_budget') is True))
    except (ValueError, NotAuthorized):
        return None
    if _digest(intention.data) != _digest(scope):
        return None
    if scope.get('session_budget') is True:
        if data.get('cost_consent') != 'tokens-v2' or 'founder_plan' not in scope:
            return None
        from servidor.agentes import prueba_tokens
        from django.contrib.auth import get_user_model
        owner = get_user_model().objects.filter(pk=project.root.author_id[6:]).first()
        stamp = prueba_tokens.fecha_lista(scope, owner, book.now if book else _now(None))
        if not stamp or stamp.isoformat() != data.get('requested_at'):
            return None
    expected = dict(scope, intention_id=intention.pk.hex)
    if "token_test_versions" in scope:
        if data.get("cost_consent") == "tokens-v2" and project.settings_snapshot.get("trial", {}).get("simulated_agents") is True:
            stamp = data.get("requested_at")
            try:
                requested = datetime.fromisoformat(stamp)
                if requested.isoformat() != stamp or requested > intention.occurred_at:
                    return None
            except (TypeError, ValueError):
                return None
            expected.update(cost_consent="tokens-v2", requested_at=stamp)
            if scope['question_id'] == 'P1' and data.get('auto_retry') is True:
                expected['auto_retry'] = True
            if data.get("retry_proposal") is True:
                expected["retry_proposal"] = True
            if data.get("open_proposals") is True:
                expected["open_proposals"] = True
        else:
            expected["cost_consent"] = "tokens-v1"
    elif "cost_consent" in data:
        expected["cost_consent"] = "launch-v1"
    return grant if _digest(data) == _digest(expected) else None


def estado(project_id, *, user, now=None):
    """{ready, reason, profiles, active}. Solo lectura, sin envío ni reserva."""
    project = _proyecto(project_id, user)
    graph = snapshot(project.pk)
    listing, config, reason, _ = _diagnostico(project, graph, user, _now(now))
    active = _vigente(project, graph, config) is not None
    if not reason and not active and not _ronda_disponible(project, graph):
        reason = "round_closed"
    return dict(ready=not reason, reason=reason, profiles=listing, active=active)


def _topes_del_fondo(daily, individual, identities):
    """Enteros estrictos y positivos, con cada tope individual dentro del diario.

    La igualdad no basta para acreditarlos. Python considera iguales True y 1, o 9000.0 y 9000.
    """
    return ((daily == POR_IDENTIDAD or _saldo_incluido(daily)) and type(individual) is dict
            and all(_saldo_incluido(individual.get(uid)) and (daily == POR_IDENTIDAD or individual[uid] <= daily)
                     for uid in identities))


def _coincide_con_fondo(book, project_id, data):
    """Los topes, las identidades y los modelos son los del fondo vigente de este proyecto.

    Sin ningún alta registrada se conserva el canal previo al fondo. El fondo debe excluir las
    recargas y tener un saldo incluido entero y positivo, también si cambió tras la consulta del
    portal. La tarifa y el saldo restante no intervienen. Los comprueba presupuesto_real y
    bloquean el inicio, no la edición de topes. Unos topes del fondo con otro tipo, no positivos
    o incoherentes nunca coinciden.
    """
    from servidor.agentes import catalogo

    if not _fondo_registrado():
        return True
    fund, binding = book.config, book.project_profiles.get(project_id)
    if type(fund) is not dict or type(binding) is not dict:
        return False
    if fund.get("included_only") is not True or not _saldo_incluido(fund.get("included_micros")):
        return False
    start, identities, individual = fund.get("period_start"), fund.get("identities"), fund.get("individual")
    try:
        current = catalogo.provider_window(now=book.now, period_start=start, period_end=fund.get("period_end"))
    except ValueError:
        return False
    if binding.get('session_budget') is True:
        from servidor.agentes import prueba_tokens
        by_name = {name: data['individual'][uid] for name, uid in data['profiles'].items()}
        limits_match = (data['daily_tokens'] == POR_IDENTIDAD and prueba_tokens.solicitud_vigente(
            project_id, data['models'], book.now, start, fund.get('period_end'),
            session_budget=True, individual=by_name)) if current else False
    else:
        limits_match = (_topes_del_fondo(fund.get('daily_tokens'), individual, data['profiles'].values())
                        and fund.get('daily_tokens') == data['daily_tokens']
                        and all(individual.get(uid) == limit for uid, limit in data['individual'].items()))
    return bool(current and type(identities) is dict and limits_match
                and binding.get("project_id") == project_id and binding.get("models") == data["models"]
                and type(binding.get("period_start")) is int and binding["period_start"] == start
                and all(identities.get(name) == uid for name, uid in data["profiles"].items()))


class Conexion(dict):
    """Estado que devuelve conectar, con las mismas claves que estado.

    rejected es el código del requisito que falló bajo bloqueo, o vacío si los topes quedaron
    aplicados. reason no basta para distinguirlo, porque también puede señalar un bloqueo del
    inicio posterior a una conexión correcta, como una tarifa pendiente.
    """
    rejected = ""


class IdentidadesCambiadas(ValueError):
    """Los topes no corresponden a las identidades conectadas bajo bloqueo.

    Sigue siendo un ValueError para quien llame a conectar con identidades ajenas. Quien ya las
    contrastó con la presencia puede distinguir así un cambio concurrente de un dato mal formado.
    """


def conectar(project_id, *, user, config, now=None):
    """Preparar topes por proyecto sin modificar el fondo común ni conceder gasto.

    Bloquea el fondo antes que el proyecto. Unos topes distintos de los del fondo no se
    guardan, así que tampoco retiran el permiso ni la intención anteriores. Un requisito
    incumplido devuelve el estado con ready=False y el código en reason y en el atributo
    rejected, aunque ya hubiera una configuración idéntica. Si los topes difieren del fondo, o
    este admite recargas o carece de saldo incluido, es connection_changed. Unos topes con formato no válido provocan ValueError, y los de otras
    identidades, su subclase IdentidadesCambiadas. En ningún caso se escribe nada.
    """
    config = limites_conexion(project_id, config)
    _proyecto(project_id, user)
    from servidor.agentes import fundadores

    rejected = ""
    with fundadores._locked_project(project_id) as (book, project):
        actor = require_owner(user, project)
        graph = snapshot(project.pk)
        present = {e["name"]: e["agent_id"] for e in _presentes_con_libro(project, _now(now), book)}
        # El diagnóstico que devolvemos tampoco debe remontarse a un contacto ya vencido.
        if now is not None and _fondo_registrado():
            now = max(now, book.now)
        models = plan_real.modelos_proyecto(project.pk, book=book)
        activity = project_state(project.pk, until=graph.cut)
        # El mismo orden que _diagnostico.
        if activity != "active":
            rejected = str(activity)
        elif not _raiz(project, graph):
            rejected = "execution_version_changed"
        elif not models or not models.keys() <= _nombres_proyecto(project):
            rejected = "profiles_unavailable"
        elif present.keys() != models.keys():
            rejected = "profiles_offline"
        else:
            if config["individual"].keys() != set(present.values()):
                raise IdentidadesCambiadas("Los topes no corresponden a las identidades conectadas")
            limits = limites_conexion(project.pk, config, present.values(), book=book)
            data = dict(mode=MODE, **limits, profiles=present, models=models)
            previous = _config_row(graph)
            if not _coincide_con_fondo(book, project.pk, data):
                rejected = "connection_changed"
            else:
                changed = not _config_valida(project, previous) or previous.data != data
                rejected = _rechazo_presencia(project, book, now, models, present)
                if not rejected and changed:
                    append(project, project.root_id, kind=CONFIG, actor_id=actor,
                           reason="Conexión de fundadores del modo real sin autorización de gasto", data=data)
    result = Conexion(estado(project_id, user=user, now=now))
    if rejected:
        result.update(ready=False, reason=rejected)
        result.rejected = rejected
    return result


# --------------------------------------------------------------- autorización

def _alcance(project, config, limits, allow_children, binding):
    data = config.data
    need = limits["estimated_tokens"] + limits["margin"]
    if (data["daily_tokens"] != POR_IDENTIDAD and need > data["daily_tokens"]) or any(need > v for v in data["individual"].values()):
        raise ValueError("La previsión supera un límite diario o individual")
    return dict(mode=MODE, project_id=project.pk, question_id="P1", event_id=project.root_id,
                target_version=f"V{project.root.version}", allow_children=allow_children, **limits,
                config_sequence=config.sequence, daily_tokens=data["daily_tokens"],
                individual=data["individual"], models=data["models"], identities=data["profiles"],
                settings_sha256=_digest(project.settings_snapshot), **binding)


def _acuse(grant):
    return dict(execution_id=grant.pk.hex, permission_sequence=grant.sequence)


def _solicitud(request, user, event_id, target_version, allow_children, **estimates):
    """Formato y procedencia comunes a la preparación y al inicio."""
    _exigir_post(request, user)
    if type(allow_children) is not bool:
        raise ValueError("Indica si el permiso alcanza a las hijas")
    if not real_identifier(event_id) or not real_identifier(target_version) or not _VERSION.fullmatch(target_version):
        raise ValueError("Versión o rama con formato no válido")
    return real_estimates(**estimates)


@contextmanager
def _p1_bloqueada(project_id, user, event_id, target_version):
    """Fondo antes que proyecto. Solo el titular y la versión vigente de P1."""
    _proyecto(project_id, user)
    if not _modo_perfiles():
        raise NotAuthorized("profiles_unavailable")
    from servidor.agentes import fundadores

    with fundadores._locked_project(project_id) as (book, project):
        actor = require_owner(user, project)
        graph = snapshot(project.pk)
        if (not _raiz(project, graph) or event_id != project.root_id
                or target_version != f"V{project.root.version}"):
            raise NotAuthorized("Solo se autoriza la versión vigente de P1")
        if project_state(project.pk, until=graph.cut) != "active":
            raise NotAuthorized("Proyecto inactivo")
        yield book, project, actor, graph


def _alcance_disponible(project, graph, user, now, book, limits, allow_children):
    if not _ronda_disponible(project, graph):
        raise NotAuthorized("round_closed")
    _, config, reason, binding = _diagnostico(project, graph, user, _now(now), book=book)
    if reason:
        raise NotAuthorized(reason)
    scope = _alcance(project, config, limits, allow_children, binding)
    if (scope.get('session_budget') is not True and
            timeline(project.pk, event_id=project.root_id, until=graph.cut).filter(kind='round.initial').exists()):
        raise NotAuthorized('round_closed')
    if scope.get('session_budget') is True:
        from servidor.agentes import prueba_tokens
        if prueba_tokens.fecha_lista(scope, user, book.now, bloquear=True) is None:
            raise NotAuthorized('connection_changed')
        _fijar_plan(scope, plan_real.plan_sesion(project))
    else:
        _fijar_plan(scope, plan_real.plan_proyecto(project, _modo_perfiles()))
    return scope


def _fijar_plan(scope, plan):
    if plan is not None:
        if {name: row['model'] for name, row in plan.items()} != scope['models']:
            raise NotAuthorized('connection_changed')
        scope['founder_plan'] = plan


def _exigir_misma_solicitud(data, limits, allow_children):
    if (type(data) is not dict or data.get("allow_children") is not allow_children
            or any(type(data.get(k)) is not int or data[k] != v for k, v in limits.items())):
        raise NotAuthorized("request_conflict")


def _exigir_presencia_del_alcance(project, scope, now, *, book):
    reason = _rechazo_presencia(project, book, now, scope["models"], scope["identities"])
    if reason:
        raise NotAuthorized(reason)


def _exigir_presencia_del_permiso(project, grant, now, *, book):
    """Recuperar una solicitud idéntica con permiso ya validado bajo bloqueo."""
    _exigir_presencia_del_alcance(project, grant.data, now, book=book)


def preparar_inicio(project_id, *, user, event_id, target_version, estimated_tokens, margin, allow_children,
                    estimated_minutes, request=None, now=None):
    """Emitir {intention_id} para que el titular confirme este alcance. No concede gasto.

    Repetir la preparación sin otro movimiento intermedio recupera la misma intención.
    Con un permiso vigente idéntico devuelve la suya sin escribir ni cambiar el corte.
    Tras el alta del fondo se comprueba también la presencia de ambos perfiles.
    """
    limits = _solicitud(request, user, event_id, target_version, allow_children,
                        estimated_minutes=estimated_minutes, estimated_tokens=estimated_tokens, margin=margin)
    with _p1_bloqueada(project_id, user, event_id, target_version) as (book, project, actor, graph):
        active = _vigente(project, graph, _config_row(graph), book=book)
        if active is not None:
            _exigir_misma_solicitud(active.data, limits, allow_children)
            _exigir_presencia_del_permiso(project, active, now, book=book)
            return dict(intention_id=active.data["intention_id"])
        scope = _alcance_disponible(project, graph, user, now, book, limits, allow_children)
        intention = _ultimo_movimiento(project)
        changed = (intention.kind != INTENT or intention.actor_id != actor or intention.event_id != event_id
                   or _digest(intention.data) != _digest(scope))
        _exigir_presencia_del_alcance(project, scope, now, book=book)
        if not changed and "token_test_versions" in scope and project.settings_snapshot.get("trial", {}).get("simulated_agents") is True:
            from servidor.agentes import prueba_tokens
            stamp = prueba_tokens.fecha_lista(scope, user, book.now)
            changed = stamp is not None and stamp > intention.occurred_at
        if changed:
            intention = append(project, event_id, kind=INTENT, actor_id=actor,
                               reason="Preparación del inicio real sin autorización de gasto", data=scope)
        return dict(intention_id=intention.pk.hex)


def _intentos_raiz(project):
    from servidor.agentes.models import FounderAttempt
    return FounderAttempt.objects.filter(project_id=project.pk, event_id=project.root_id)


def requiere_continuacion(project):
    rows = timeline(project.pk, event_id=project.root_id)
    return (_intentos_raiz(project).exists()
            and not rows.filter(kind__in=('round.initial', 'planning.receipt', 'round.reveal')).exists())


def _comprobar_continuacion(project, actor, stamp, retry, auto_retry):
    # Con el libro y P1 bloqueados, no aceptar envíos pendientes ni rescatar permisos.
    attempts = list(_intentos_raiz(project))
    rows = timeline(project.pk, event_id=project.root_id).filter(actor_id=actor)
    if retry or auto_retry:
        for grant in rows.filter(kind=PERMIT):
            if not rows.filter(kind=REVOKE, sequence__gt=grant.sequence, data__execution_id=grant.pk.hex,
                               occurred_at__lt=stamp).exists():
                raise NotAuthorized('request_conflict')
    if timeline(project.pk, event_id=project.root_id).filter(kind='round.initial').exists():
        if not retry or not auto_retry or not attempts:
            raise NotAuthorized('request_conflict')
        if any(a.state != 'completado' or a.reconciled_at is None for a in attempts):
            raise NotAuthorized('request_conflict')
        return
    if not requiere_continuacion(project):
        if retry:
            raise NotAuthorized("request_conflict")
        return
    if not retry or (not auto_retry and any(a.task_version != 't1' for a in attempts)):
        raise NotAuthorized("request_conflict")
    for attempt in attempts:
        if (not re.fullmatch(r't[1-9][0-9]*', attempt.task_version) or attempt.state != 'completado' or attempt.reconciled_at is None
                or attempt.response is not None or attempt.receipt is not None
                or type(attempt.usage) is not dict or attempt.usage.get('state') != 'measured'
                or not rows.filter(kind=PERMIT, sequence=attempt.permission_sequence,
                                   pk=attempt.execution_id, data__cost_consent='tokens-v2').exists()):
            raise NotAuthorized("request_conflict")


def iniciar(project_id, *, user, event_id, target_version, estimated_tokens, margin, allow_children,
            estimated_minutes, intention_id=None, request=None, now=None, cost_consent=None, session_budget=False, modo_turno=None):
    """Confirmar por POST una intención sobre P1, bajo bloqueo de fondo y proyecto.

    Una intención produce como máximo un permiso. Debe ser el último movimiento del modo
    al consumirse, así que otra conexión, permiso, revocación o preparación la invalida.
    """
    limits = _solicitud(request, user, event_id, target_version, allow_children,
                        estimated_minutes=estimated_minutes, estimated_tokens=estimated_tokens, margin=margin)
    # Solo el formulario identifica la intención que confirmó el titular.
    submitted = request.POST.getlist("intention_id")
    if not submitted:
        raise NotAuthorized("intention_required")
    if len(submitted) != 1:
        raise NotAuthorized("request_conflict")
    if cost_consent is not None and (cost_consent not in ("launch-v1", "tokens-v1", "tokens-v2") or
                                     request.POST.getlist("cost_consent") != [cost_consent]):
        raise NotAuthorized("request_conflict")
    auto_retry = request.POST.getlist('auto_retry')
    if auto_retry and (auto_retry != ['1'] or cost_consent != 'tokens-v2'):
        raise NotAuthorized('request_conflict')
    retry = request.POST.getlist("retry_proposal")
    if retry and (retry != ["1"] or cost_consent != "tokens-v2"):
        raise NotAuthorized("request_conflict")
    publication = request.POST.getlist("open_proposals")
    if publication and (publication != ["1"] or cost_consent != "tokens-v2"):
        raise NotAuthorized("request_conflict")
    if (type(session_budget) is not bool or request.POST.getlist('session_budget') != (['1'] if session_budget else [])
            or session_budget and cost_consent != 'tokens-v2'):
        raise NotAuthorized('request_conflict')
    if request.POST.getlist('modo_turno') != ([] if modo_turno is None else [modo_turno]):
        raise NotAuthorized('request_conflict')
    if modo_turno is not None:
        from .solicitud_nan import modo_titular
        if not session_budget or modo_turno not in ('automatico', 'manual') or not modo_titular(user):
            raise NotAuthorized('request_conflict')
    confirmed = submitted[0]
    if type(confirmed) is not str or not _EXECUTION.fullmatch(confirmed):
        raise ValueError("Identificador de intención no válido")
    if intention_id is not None and (type(intention_id) is not str or intention_id != confirmed):
        raise NotAuthorized("request_conflict")
    intention_id = confirmed
    from servidor.agentes import fundadores
    from servidor.agentes.contrato import Rejected

    with _p1_bloqueada(project_id, user, event_id, target_version) as (book, project, actor, graph):
        intention = timeline(project.pk, event_id=project.root_id).filter(
            kind=INTENT, pk=intention_id, actor_id=actor).first()
        if intention is None:
            raise NotAuthorized("intention_unknown")
        _exigir_misma_solicitud(intention.data, limits, allow_children)
        if session_budget != (intention.data.get('session_budget') is True):
            raise NotAuthorized('request_conflict')
        testing = "token_test_versions" in intention.data
        trial = project.settings_snapshot.get("trial", {}).get("simulated_agents") is True
        from kit.adaptadores.nan_fundadores import solo_ficticios
        if (testing != (cost_consent in ("tokens-v1", "tokens-v2"))
                or cost_consent == "tokens-v2" and not trial
                or testing and trial and cost_consent == "tokens-v1" and not solo_ficticios()):
            raise NotAuthorized("request_conflict")
        if cost_consent == "tokens-v2":
            from servidor.agentes import prueba_tokens
            stamp = prueba_tokens.fecha_lista(intention.data, user, book.now, bloquear=True)
            if stamp is None or stamp > intention.occurred_at:
                raise NotAuthorized("intention_stale")
        used = timeline(project.pk).filter(kind=PERMIT, data__intention_id=intention_id).first()
        if used is not None:
            # Retransmisión. Nunca vuelve a conceder un permiso retirado o caducado.
            if _revocado(used):
                raise NotAuthorized("permission_revoked")
            active = _vigente(project, graph, _config_row(graph), book=book)
            if active is None or active.pk != used.pk:
                raise NotAuthorized("intention_used")
            _exigir_presencia_del_permiso(project, active, now, book=book)
            if bool(auto_retry) != (used.data.get('auto_retry') is True):
                raise NotAuthorized('request_conflict')
            if bool(retry) != (used.data.get("retry_proposal") is True):
                raise NotAuthorized("request_conflict")
            if bool(publication) != (used.data.get("open_proposals") is True):
                raise NotAuthorized("request_conflict")
            if used.data.get("cost_consent") == "tokens-v2" and cost_consent != "tokens-v2":
                raise NotAuthorized("intention_used")
            if cost_consent == "tokens-v2" and used.data.get("requested_at") != stamp.isoformat():
                raise NotAuthorized("intention_used")
            return _acuse(used)
        if _ultimo_movimiento(project).pk != intention.pk:
            raise NotAuthorized("intention_stale")
        scope = _alcance_disponible(project, graph, user, now, book, limits, allow_children)
        if _digest(intention.data) != _digest(scope):
            raise NotAuthorized("intention_stale")
        total = estimated_tokens + margin
        for name in scope["models"]:
            try:
                fundadores._estimate(book, name, total, session_cap=total, project_id=project.pk,
                                     binding=book.project_profiles[project.pk])
            except Rejected as exc:
                raise NotAuthorized(exc.error["code"]) from None
        _exigir_presencia_del_alcance(project, scope, now, book=book)
        if cost_consent is not None:
            scope["cost_consent"] = cost_consent
        if cost_consent == "tokens-v2":
            if scope['question_id'] == 'P1':
                _comprobar_continuacion(project, actor, stamp, bool(retry), bool(auto_retry))
            elif retry or auto_retry:
                raise NotAuthorized("request_conflict")
            if auto_retry:
                scope['auto_retry'] = True
            if retry:
                scope["retry_proposal"] = True
            scope["requested_at"] = stamp.isoformat()
            if publication:
                scope["open_proposals"] = True
        grant = append(project, event_id, kind=PERMIT, actor_id=actor,
                       reason="Permiso del titular para el modo real",
                       data=dict(scope, intention_id=intention_id))
        if session_budget:
            from servidor.agentes import presupuesto_sesion
            opciones = {} if modo_turno is None else {'modo_turno': modo_turno}
            presupuesto_sesion.abrir(project, grant, user=user, **opciones)
        return _acuse(grant)


@contextmanager
def _revocacion_bloqueada(project_id, execution_id):
    if timeline(project_id).filter(kind=PERMIT, pk=execution_id, data__session_budget=True).exists():
        from servidor.agentes import fundadores
        with fundadores._locked_project(project_id) as (_, project):
            yield project
    else:
        with editing(project_id) as project:
            yield project


def revocar(project_id, *, user, execution_id):
    """Idempotente incluso en pausa o sin fondo. Conserva los usos por conciliar."""
    if type(execution_id) is not str or not _EXECUTION.fullmatch(execution_id):
        raise ValueError("Identificador de ejecución no válido")
    _proyecto(project_id, user)
    with _revocacion_bloqueada(project_id, execution_id) as project:
        return _revocar_en_proyecto(project, user, execution_id)


def _revocar_en_proyecto(project, user, execution_id, *, finalizar=False):
    """El llamador ya bloqueó fondo y proyecto en la vía por sesión."""
    actor = require_owner(user, project)
    grant = timeline(project.pk, event_id=project.root_id).filter(
        kind=PERMIT, pk=execution_id, actor_id=actor).first()
    if grant is None:
        raise NotAuthorized("El permiso no pertenece a este proyecto")
    if finalizar and grant.data.get('session_budget') is not True:
        raise NotAuthorized('El permiso no corresponde a una sesión')
    if not _revocado(grant):
        append(project, project.root_id, kind=REVOKE, actor_id=actor, reason="Revocación del permiso real",
               data=dict(mode=MODE, **_acuse(grant)))
        if not finalizar and grant.data.get('session_budget') is True:
            from servidor.agentes import presupuesto_sesion
            presupuesto_sesion.cerrar(project, execution_id, user=user)
    return dict(**_acuse(grant), active=False)


def _origen(project, graph, grant, event_id):
    """Solo las divisiones visibles que publicaron exactamente estas versiones."""
    current = {node["event_id"]: node for node in graph.nodes.values()}
    if event_id not in current:
        return None
    root = grant.data["event_id"]
    if event_id == root:
        return dict(kind="owner", depth=0)
    if not grant.data["allow_children"]:
        return None
    maximum = project.settings_snapshot["tree"]["initial_depth"]
    rows = timeline(project.pk, until=graph.cut)
    cursor, seen, before = event_id, set(), graph.cut + 1
    while cursor != root:
        if cursor in seen or (maximum is not None and len(seen) >= maximum):
            return None
        seen.add(cursor)
        opening = rows.filter(kind="round.start", event_id=cursor).first()
        sequence = opening.data.get("visible_from") if opening else None
        if type(sequence) is not int or not grant.sequence < sequence < before:
            return None
        split = rows.filter(sequence=sequence, kind="tree.decision").first()
        if (not split or split.event_id not in current or split.data.get("decision") != "split"
                or current[cursor]["question_id"] not in graph.children.get(current[split.event_id]["question_id"], ())
                or not any(type(c) is dict and c.get("event_id") == cursor
                           for c in split.data.get("children") or ())):
            return None
        if cursor == event_id:
            parent = split.event_id
        cursor, before = split.event_id, sequence
    return dict(kind="division", depth=len(seen), parent_event_id=parent)


def permiso(project_id, event_id, *, user):
    """Alcance real vigente para esta versión o None. No lo concede ninguna otra autorización."""
    if not real_identifier(event_id):
        raise ValueError("Rama no válida")
    project = _proyecto(project_id, user)
    graph = snapshot(project.pk)
    if project_state(project.pk, until=graph.cut) != "active":
        return None
    grant = _vigente(project, graph, _config_row(graph))
    if grant is None:
        return None
    origin = _origen(project, graph, grant, event_id)
    if origin is None:
        return None
    node = next(n for n in graph.nodes.values() if n["event_id"] == event_id)
    scope = dict(grant.data, **_acuse(grant), origin=origin, event_id=event_id,
                 question_id=node["question_id"], target_version=f"V{node['version']}",
                 expires_at=grant.data["period_end"])
    if node['question_id'] != 'P1':
        scope.pop('auto_retry', None)
    return scope
