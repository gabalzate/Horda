"""La Horda · Contabilidad de las fases con permiso real. Sin transporte."""

from datetime import datetime
from types import MappingProxyType

from kit.adaptadores.nan_fundadores import MODELOS

POR_IDENTIDAD = "individual"

PERFILES = MappingProxyType({"Atlas": "deepseek-v4-flash", "Nara": "qwen4-max"})
# Retirar un perfil original no debe reactivarlo como modelo adicional.
_ADICIONALES = MODELOS.difference(PERFILES.values())


def _admitido(model):
    return type(model) is str and model in MODELOS and (model in PERFILES.values() or model in _ADICIONALES)
_COMUN = {
    "project_id", "event_id", "question_id", "target_version", "execution_id",
    "permission_sequence", "cut", "agent_id", "model", "phase", "request_id",
    "run_id", "estimated_tokens", "margin",
}
_TAREA = {"task_id", "task_version"}
_CANTIDADES = {"permission_sequence", "cut", "estimated_tokens", "margin"}
CAMPOS_FONDO = frozenset({
    "period_start", "period_end", "included_micros", "included_only",
    "daily_tokens", "individual", "versions",
})


def modelos_validos(models):
    return (type(models) is dict and PERFILES.keys() <= models.keys() <= {"Atlas", "Nara", "Vega", "Lira", "Iris"}
            and all(_admitido(m) for m in models.values()))


def perfiles(models=None):
    if models is None:
        return dict(PERFILES)
    if not modelos_validos(models):
        raise ValueError("Perfiles de proyecto no válidos")
    return {name: models[name] for name in ('Atlas', 'Nara', 'Vega', 'Lira', 'Iris') if name in models}


def _texto(valor):
    if (type(valor) is not str or not 0 < len(valor) <= 128
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in valor)):
        raise ValueError("Identificador inválido")
    valor.encode("utf-8")
    return valor


def _validar_usuario(user):
    if user is None or type(user) is bool or (isinstance(user, str) and not user.strip()):
        raise PermissionError("Se requiere el titular")


def _positivo(valor):
    return type(valor) is int and 0 < valor < 2**63


def _formato_turno(turno):
    """El historial conserva el modelo acreditado al reservar, aunque cambie el catálogo."""
    if type(turno) is not dict or turno.get("phase") not in ("proponer", "criticar", "decidir"):
        raise ValueError("Turno inválido")
    campos = _COMUN | _TAREA if turno["phase"] == "proponer" else _COMUN
    if turno.keys() != campos:
        raise ValueError("Campos de turno inválidos")
    for clave in campos - _CANTIDADES:
        _texto(turno[clave])
    if len(turno["execution_id"]) > 32 or not all(_positivo(turno[k]) for k in _CANTIDADES):
        raise ValueError("Alcance o límite inválido")
    if turno["estimated_tokens"] + turno["margin"] >= 2**63:
        raise ValueError("Límite inválido")
    return turno.copy()


def _validar_turno(turno):
    turno = _formato_turno(turno)
    # El modelo debe pertenecer al catálogo real. La correspondencia entre
    # identidad opaca y perfil se contrasta con el libro, no con su nombre.
    if not _admitido(turno["model"]):
        raise ValueError("Perfil inválido")
    return turno


def _titular(project, user):
    from django.core.exceptions import PermissionDenied
    from servidor.administracion.proyectos import require_administrator

    try:
        actor = require_administrator(user)
    except PermissionDenied:
        raise PermissionError("Se requiere el titular") from None
    if project.root.project_id != project.pk or project.root.author_id != actor:
        raise PermissionError("Se requiere el titular")


def _condiciones(book, project_id, *, now=None):
    """El catálogo acredita el precio. El libro acredita el saldo y su periodo."""
    from . import catalogo

    config = book.config
    now = book.now if now is None else now
    if type(config) is not dict or not config:
        return "fund_not_configured"
    try:
        current = catalogo.provider_window(now=now, period_start=config.get("period_start"),
                                           period_end=config.get("period_end"))
    except ValueError:
        return "fund_not_configured"
    if not current:
        return "fund_not_configured"
    if config.get("included_only") is not True:
        return "cannot_prevent_top_up"
    if not _positivo(config.get("included_micros")):
        return "unknown_balance"
    binding = book.project_profiles.get(project_id)
    if (type(binding) is not dict or binding.get("project_id") != project_id
            or not modelos_validos(binding.get("models"))
            or (binding.get('session_budget') is not True and binding['models'].keys() != PERFILES.keys())
            or type(binding.get("period_start")) is not int
            or binding.get("period_start") != config["period_start"]):
        return "project_profiles_missing"
    daily = config.get("daily_tokens")
    if daily != POR_IDENTIDAD and not _positivo(daily):
        return "daily_limit_missing"
    individual = config.get("individual")
    if type(individual) is not dict:
        return "individual_limit_missing"
    identities = config.get("identities")
    if (type(identities) is not dict or identities.keys() != catalogo.FOUNDERS
            or any(type(uid) is not str or not uid.strip() for uid in identities.values())
            or len(set(identities.values())) != len(identities)):
        return "project_profiles_missing"
    if binding.get("session_budget") is True:
        individual = binding.get('individual')
        if (type(individual) is not dict
                or individual.keys() != {identities[name] for name in binding['models']}):
            return 'individual_limit_missing'
    for name in binding["models"]:
        limit = individual.get(identities[name])
        if not _positivo(limit) or (daily != POR_IDENTIDAD and limit > daily):
            return "individual_limit_missing"
    try:
        catalogo.contrastar_presupuesto(project_id, binding["rates"], now, config["period_start"],
                                        config["period_end"], models=binding["models"])
    except (ValueError, PermissionError, KeyError):
        return "unverified_rate"
    return ""


def _titular_del_proyecto(project_id, user):
    from servidor.administracion.models import Project

    try:
        _titular(Project.objects.get(pk=project_id), user)
    except Project.DoesNotExist:
        raise PermissionError("Proyecto no autorizado") from None


def _validar_identidades(identidades):
    from . import catalogo

    if type(identidades) is not dict or identidades.keys() != catalogo.FOUNDERS:
        raise ValueError("Se requieren las cinco identidades fundadoras")
    identidades = {name: _texto(uid) for name, uid in identidades.items()}
    if len(set(identidades.values())) != len(identidades):
        raise ValueError("Cada perfil necesita su propia identidad")
    return identidades


def copiar_campos_fondo(ficha, *, error=ValueError, models=None):
    """Comprueba el formato y los topes. Cada entrada valida después sus versiones."""
    if type(ficha) is not dict or (ficha.keys() - {"solicitud_sesion_id"}) not in (CAMPOS_FONDO, CAMPOS_FONDO - {"daily_tokens"}):
        raise error("Los datos del fondo están incompletos o no se reconocen")
    if "solicitud_sesion_id" in ficha and not isinstance(ficha["solicitud_sesion_id"], datetime):
        raise error("Fecha de solicitud inválida")
    start, end = ficha["period_start"], ficha["period_end"]
    if type(start) is not int or start < 0 or not _positivo(end) or start >= end:
        raise error("El periodo del fondo no es válido")
    if ficha["included_only"] is not True:
        raise error("El fondo solo admite saldo incluido, sin recargas")
    daily = ficha.get("daily_tokens", POR_IDENTIDAD)
    if not _positivo(ficha["included_micros"]) or (daily != POR_IDENTIDAD and not _positivo(daily)):
        raise error("El saldo incluido y el tope diario deben ser enteros positivos")
    individual, versions = ficha["individual"], ficha["versions"]
    if (type(individual) is not dict or individual.keys() != perfiles(models).keys()
            or any(not _positivo(limit) or (daily != POR_IDENTIDAD and limit > daily) for limit in individual.values())):
        raise error("Atlas y Nara necesitan un tope positivo que no supere el diario")
    if type(versions) is not dict or versions.keys() != set(perfiles(models).values()):
        raise error("Falta una versión de tarifa válida por modelo")
    return dict(ficha, daily_tokens=daily, individual=individual.copy(), versions=versions.copy())


def _validar_ficha(ficha, models):
    """El libro verifica de nuevo el fondo, incluso si llega desde la terminal."""
    from . import catalogo

    copia = copiar_campos_fondo(ficha, models=models)
    for version in copia["versions"].values():
        catalogo._identifier(version)
    return copia


def preparar_fondo(project_id, *, user, identidades, ficha, now=None, models=None, retirada=None, solicitud_sesion_id=None):
    """Alta del fondo y asociación del proyecto. No concede permiso ni acredita presencia.

    Devuelve True solo si añade algún asiento. Repetir los mismos datos no
    repone saldo. ValueError señala el formato o una contradicción con el
    libro. PermissionError señala la falta de titular, vigencia o tarifa.
    """
    _texto(project_id)
    _validar_usuario(user)
    _titular_del_proyecto(project_id, user)
    identidades = _validar_identidades(identidades)
    models = perfiles(models)
    ficha = _validar_ficha(ficha, models)
    if solicitud_sesion_id is not None and ficha.get("solicitud_sesion_id", solicitud_sesion_id) != solicitud_sesion_id:
        raise PermissionError("Solicitud contradictoria")
    solicitud_sesion_id = ficha.get("solicitud_sesion_id", solicitud_sesion_id)

    from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
    from . import catalogo, fundadores

    instant = int(fundadores.time()) if now is None else now
    start, end = ficha["period_start"], ficha["period_end"]
    if not catalogo.provider_window(now=instant, period_start=start, period_end=end):
        raise PermissionError("El periodo del fondo no está vigente")
    from . import prueba_tokens as prueba
    if prueba.estimadas(ficha['versions']):
        prices = prueba.importes(project_id, models, instant, start, end)
        if ficha['versions'] != {m: r['version'] for m, r in prices.items()}:
            raise PermissionError('Versiones de prueba incompatibles')
    else:
        prices = catalogo.verified_prices(ficha["versions"], instant, start, end, models=models)
    try:
        # connect bloquea el fondo y después el proyecto. Con ambos retenidos
        # repite titularidad, periodo y tarifas. Sin now fijado, vuelve a leer
        # el reloj tras reconstruir el libro, antes de cada asiento y de dar
        # por válida una repetición que no escribe nada.
        # Ninguna de esas lecturas puede ser anterior a la de esta comprobación.
        return fundadores.connect(
            user=user, identities=identidades, daily_tokens=ficha["daily_tokens"],
            period_start=start, period_end=end, included_micros=ficha["included_micros"],
            rates=prices, included_only=True,
            individual={identidades[name]: limit for name, limit in ficha["individual"].items()},
            reason="Alta del fondo acreditada por el titular", now=now,
            project_id=project_id, require_verified=True, not_before=instant, models=models,
            **({"solicitud_sesion_id": solicitud_sesion_id} if solicitud_sesion_id is not None else {}),
            **({'retirada': retirada} if retirada is not None else {}))
    except (PermissionDenied, ObjectDoesNotExist):
        raise PermissionError("Proyecto no autorizado") from None


def comprobar(project_id, *, user):
    _texto(project_id)
    _validar_usuario(user)
    from . import fundadores
    from .contrato import Rejected

    _titular_del_proyecto(project_id, user)
    book = fundadores._Book(None)
    reason = _condiciones(book, project_id)
    if not reason:
        # Sin estimación todavía, comprobar al menos un token más un margen positivo.
        for name in book.project_profiles[project_id]["models"]:
            try:
                fundadores._estimate(book, name, 2, session_cap=2, project_id=project_id,
                                     binding=book.project_profiles[project_id])
            except Rejected as error:
                reason = error.error["code"]
                break
    return dict(ready=not reason, reason=reason)


def _vigencia_permiso(grant, turno, now, period_end, *, step=None):
    """Contrastar también las restricciones específicas que aporte el permiso."""
    required = ("project_id", "event_id", "question_id", "target_version",
                "execution_id", "permission_sequence")
    if turno["permission_sequence"] > turno["cut"]:
        raise PermissionError("El corte no incluye el permiso")
    if type(grant) is not dict or grant.get("active", True) is not True or any(
            type(grant.get(k)) is not type(turno[k]) or grant[k] != turno[k] for k in required):
        raise PermissionError("Permiso de ejecución inválido")
    for key in ("phase", "agent_id", "model", "task_id", "task_version", "request_id", "run_id"):
        if key in grant and (key not in turno or grant[key] != turno[key]):
            raise PermissionError("Turno fuera del permiso")
    # El permiso general puede preceder a los movimientos de la ronda.
    # Si ya identifica este intento, su corte también pertenece al intento.
    if "cut" in grant:
        specific = "request_id" in grant or "run_id" in grant
        if (not _positivo(grant["cut"]) or grant["cut"] > turno["cut"]
                or specific and grant["cut"] != turno["cut"]):
            raise PermissionError("Corte fuera del permiso")
    limits = grant.get("limits", grant)
    config = grant.get("config", {})
    if type(limits) is not dict or type(config) is not dict:
        raise PermissionError("Límites no autorizados")
    for key in ("estimated_tokens", "margin"):
        if not _positivo(limits.get(key)) or any(
                type(source[key]) is not int or source[key] != limits[key]
                for source in (grant, limits, config) if key in source):
            raise PermissionError("Límites no autorizados")
    expected = limits['estimated_tokens'], limits['margin']
    if sum(expected) >= 2**63:
        raise PermissionError('Límites no autorizados')
    if step is not None:
        if step.turn != turno:
            raise PermissionError('Turno ajeno al paso')
        if grant.get('session_budget') is True and grant.get('cost_consent') == 'tokens-v2':
            from . import dimensionamiento, investigacion_real as flujo, politica_turno
            politica = politica_turno.vigente(turno['project_id'], turno['execution_id'])
            if politica is not None:
                expected = dimensionamiento.limites(flujo._para_peticion(step.scope, step.turn),
                                                    step.context, politica)
    if (not all(_positivo(turno[key]) for key in ('estimated_tokens', 'margin'))
            or (turno['estimated_tokens'], turno['margin']) != expected):
        raise PermissionError('Límites no autorizados')
    # El permiso y el latido pueden vencer en instantes diferentes.
    end = grant.get("expires_at", period_end)
    if not _positivo(end) or now >= min(end, period_end):
        raise PermissionError("Permiso vencido")
    return min(end, period_end)


def _contrastar_fondo(grant, config, *, binding=None):
    """El permiso debe vincular el periodo, los modelos y todos los límites."""
    if type(grant) is not dict or type(config) is not dict:
        raise PermissionError("Configuración del permiso inválida")
    sources = (grant, grant.get("config", {}), grant.get("limits", {}))
    if any(type(source) is not dict for source in sources):
        raise PermissionError("Configuración del permiso inválida")
    try:
        period_start, period_end = config["period_start"], config["period_end"]
        daily = config["daily_tokens"]
        individual = config["individual"]
        identities = config["identities"]
    except (KeyError, TypeError):
        raise PermissionError("Configuración del permiso inválida") from None
    if (type(period_start) is not int or type(period_end) is not int
            or (daily != POR_IDENTIDAD and not _positivo(daily)) or type(individual) is not dict or type(identities) is not dict):
        raise PermissionError("Configuración del permiso inválida")
    if any(type(identities.get(name)) is not str or not identities[name].strip() for name in PERFILES):
        raise PermissionError("Configuración del permiso inválida")
    names = PERFILES
    if binding and binding.get("session_budget") is True:
        names = binding["models"]
        individual = binding["individual"]
    required = {identities[name] for name in names}
    if len(required) != len(names):
        raise PermissionError("Configuración del permiso inválida")
    expected = {"period_start": period_start, "period_end": period_end, "daily_tokens": daily}
    seen = set()
    for source in sources:
        for key, value in expected.items():
            if key in source:
                seen.add(key)
                if type(source[key]) is not type(value) or source[key] != value:
                    raise PermissionError("El fondo cambió desde el permiso")
        # El libro fija el saldo del periodo. Si el permiso guarda también
        # estos datos, ninguna copia puede contradecir la acreditación.
        for key in ("included_only", "included_micros", "credit_cap"):
            if key in source and (key not in config or type(source[key]) is not type(config[key])
                                  or source[key] != config[key]):
                raise PermissionError("El fondo cambió desde el permiso")
        if "identities" in source:
            saved = source["identities"]
            if (type(saved) is not dict or not PERFILES.keys() <= saved.keys() <= identities.keys()
                    or any(uid != identities[name] for name, uid in saved.items())):
                raise PermissionError("Identidades fuera del permiso")
        if "rates" in source:
            from .catalogo import validate_rates

            try:
                prices = validate_rates(source["rates"], (PERFILES if binding is None else binding["models"]).values())
            except ValueError:
                raise PermissionError("Tarifas fuera del permiso") from None
            if binding is None or prices != binding["rates"]:
                raise PermissionError("Tarifas fuera del permiso")
        if "models" in source:
            seen.add("models")
            if type(source["models"]) is not dict or source["models"] != (PERFILES if binding is None else binding["models"]):
                raise PermissionError("Modelos fuera del permiso")
        if "individual" in source:
            seen.add("individual")
            limits = source["individual"]
            if (type(limits) is not dict or not required <= limits.keys()
                    or any(not _positivo(n) or individual.get(uid) != n
                           for uid, n in limits.items())):
                raise PermissionError("Límites individuales fuera del permiso")
    if seen != set(expected) | {"models", "individual"}:
        raise PermissionError("El permiso no vincula la configuración del fondo")


def _autorizar(project, turno, user, book, name, cuenta=None, *, step=None):
    from django.core.exceptions import PermissionDenied
    from servidor.administracion.estado import require_active
    from servidor.investigacion.acciones import timeline
    from . import mercado
    from .contrato import Rejected

    try:
        from servidor.administracion import activacion_real
    except ImportError:
        raise PermissionError("Falta la acreditación del ejecutor") from None
    if not all(callable(getattr(activacion_real, key, None)) for key in ("permiso", "presencia")):
        raise PermissionError("Falta la acreditación del ejecutor")

    pid = project.pk
    try:
        require_active(pid)
        grant = activacion_real.permiso(pid, turno["event_id"], user=user)
        end = _vigencia_permiso(grant, turno, book.now, book.config["period_end"], step=step)
        from . import prueba_tokens as prueba
        rates = book.project_profiles[pid]['rates']
        estimado = prueba.estimadas({m: r.get('version') for m, r in rates.items()})
        if project.settings_snapshot.get('trial', {}).get('simulated_agents') is True:
            from kit.adaptadores import nan_fundadores
            if grant.get('cost_consent') == 'tokens-v2':
                if cuenta is None or not prueba.permiso_explicito(grant, user, book.now):
                    raise PermissionError('Se requiere la cuenta privada del titular')
            elif not nan_fundadores.solo_ficticios():
                raise PermissionError('Falta la nueva confirmación real del titular')
        if (grant.get('cost_consent') in ('tokens-v1', 'tokens-v2')) != estimado:
            raise PermissionError('Consentimiento ajeno al modo del fondo')
        binding = book.project_profiles[pid]
        if binding.get("session_budget") is True:
            if (grant.get("session_budget") is not True or grant.get("cost_consent") != "tokens-v2"
                    or grant.get('requested_at') != binding['solicitud_sesion_id']):
                raise PermissionError("Falta el permiso de sesión")
            from .presupuesto_sesion import exigir
            exigir(pid, turno["execution_id"], turno["agent_id"], turno["estimated_tokens"] + turno["margin"])
        elif grant.get("session_budget") is True:
            raise PermissionError("Falta la asociación de sesión")
        _contrastar_fondo(grant, book.config, binding=binding)
        if turno["phase"] == "proponer":
            tasks, _, _ = mercado._state(pid, book.now)
            task = tasks.get(turno["task_id"])
            if (not task or task.get("question_id", turno["question_id"]) != turno["question_id"]
                    or any(task.get(k) != turno[k] for k in (
                        "task_id", "task_version", "event_id", "target_version"))):
                raise PermissionError("Tarea ajena a la versión")
            if ('retry_permission' in task and task['task_version'] != 't2'):
                from . import continuacion_real
                if (not continuacion_real.automatica(grant)
                        or task['retry_permission'] != turno['permission_sequence']):
                    raise PermissionError('Falta el permiso automático de esta convocatoria')
            mercado._validate_task(project, task, turno["task_version"])
        cards = activacion_real.presencia(pid, user=user)
        fields = {"name", "agent_id", "model", "expires_at"}
        if type(cards) is not list or any(type(card) is not dict or card.keys() != fields for card in cards):
            raise PermissionError("Presencia inválida")
        matches = [card for card in cards if card.get("name") == name
                   or card.get("agent_id") == turno["agent_id"]]
        if (len(matches) != 1 or matches[0].get("name") != name
                or matches[0].get("agent_id") != turno["agent_id"]
                or matches[0].get("model") != turno["model"]
                or not _positivo(matches[0].get("expires_at")) or matches[0]["expires_at"] <= book.now):
            raise PermissionError("Ejecutor sin acreditar")
    except (PermissionDenied, Rejected):
        raise PermissionError("Turno no autorizado") from None
    if timeline(pid).values_list("sequence", flat=True).last() != turno["cut"]:
        raise PermissionError("Corte vencido")
    return min(end, matches[0]["expires_at"])


def reservar(turno, *, user):
    return _reservar(turno, user=user, vincular=None)


def _reservar(turno, *, user, vincular, cuenta=None, revisar_antes=None, pareja=None, step=None):
    """Confirmar también la plaza, cuando corresponda, dentro del mismo bloqueo durable."""
    t = _validar_turno(turno)
    _validar_usuario(user)
    from . import fundadores, intentos
    from .contrato import Rejected

    pid = t["project_id"]
    with fundadores._locked_project(pid) as (book, project):
        _titular(project, user)
        prior = intentos.reserva_previa(book, t)
        if prior is not None:
            return dict(reservation_id=prior, claimed=False)
        reason = _condiciones(book, pid)
        if reason:
            raise PermissionError(reason)
        binding = book.project_profiles[pid]
        # _condiciones ya contrastó el par completo con el catálogo.
        name = next((n for n in binding["models"] if book.config["identities"][n] == t["agent_id"]), None)
        if name is None or binding["models"][name] != t["model"]:
            raise PermissionError("Identidad ajena al perfil")
        opciones = {}
        if binding.get('session_budget') is True and step is None:
            from .politica_turno import vigente
            if vigente(pid, t['execution_id']) is not None:
                raise PermissionError('Falta el paso de la política vigente')
        if step is not None:
            from . import investigacion_real as flujo
            if (cuenta is None or binding.get('session_budget') is not True or step.turn != t
                    or flujo._elegir(project, flujo.snapshot(pid), user, hermano=pareja) != step):
                raise PermissionError('Cambió el paso antes de reservar')
            opciones['step'] = step
        if cuenta is not None:
            from herramientas.produccion_nan import Cuenta
            if type(cuenta) is not Cuenta:
                raise PermissionError('Falta la cuenta del titular')
            sesion = cuenta.comprobar(user, book, t, **opciones)
            if step is not None and sesion is not True:
                raise PermissionError('Falta la autorización de sesión')
        if revisar_antes is not None:
            revisar_antes(project)
        expires_at = _autorizar(project, t, user, book, name, cuenta, **opciones)
        total = t["estimated_tokens"] + t["margin"]
        try:
            _, price, micros, _ = fundadores._estimate(
                book, name, total, session_cap=total, project_id=pid, binding=binding)
        except Rejected as error:
            raise PermissionError(error.error["code"]) from None
        rid = intentos.reclamar_fase(book, t, name, price, micros)
        if vincular is not None:
            vincular(project, rid)
        if pareja is not None:
            pareja.registrar(project, t['cut'])
        # Si la escritura cruzó un límite, revertir antes de entregar la reclamación.
        now = int(fundadores.time())
        if now < book.now or now >= expires_at or now // fundadores.DAY != book.now // fundadores.DAY:
            raise PermissionError("Vigencia del turno agotada")
        if now != book.now:
            reason = _condiciones(book, pid, now=now)
            if reason:
                raise PermissionError(reason)
    return dict(reservation_id=rid, claimed=True)


def conciliar(turno, *, reservation_id, usage):
    return _conciliar(turno, reservation_id=reservation_id, usage=usage, depositar=None)


def _conciliar(turno, *, reservation_id, usage, depositar, pareja=None):
    """Un depósito nuevo y su medición deben confirmarse en la misma transacción."""
    # Retirar un modelo del catálogo no impide liquidar lo ya reservado.
    # conciliar_fase contrasta el turno íntegro con el intento y su asiento.
    t = _formato_turno(turno)
    _texto(reservation_id)
    if usage is not None:
        if (type(usage) is not dict or usage.keys() != {"input_tokens", "cache_tokens", "output_tokens"}
                or any(type(n) is not int or not 0 <= n < 2**63 for n in usage.values())):
            raise ValueError("Medición inválida")
        usage = usage.copy()
    from . import fundadores, intentos

    # Un resultado tardío sigue debiendo liquidarse con su tarifa original.
    with fundadores._locked_project(t["project_id"]) as (book, project):
        if pareja is not None:
            from servidor.investigacion.acciones import timeline
            corte = timeline(project.pk).values_list('sequence', flat=True).last()
        if depositar is not None:
            if usage is None:
                raise ValueError("No se deposita sin medición")
            resultado = depositar(project)
        nuevo = intentos.conciliar_fase(book, t, reservation_id, usage)
        if pareja is not None:
            pareja.registrar(project, corte)
        if depositar is None:
            return nuevo
        if nuevo is not True:
            raise PermissionError("La reserva ya fue conciliada")
        return resultado
