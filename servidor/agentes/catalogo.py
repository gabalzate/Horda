"""T022, T026 · Tarifas por modelo y perfil, sin consulta ni autorización de gasto."""

from collections.abc import Mapping
from types import MappingProxyType

from servidor.administracion.configuracion import effective_settings
from .presupuesto_real import PERFILES as REAL_PROFILES, perfiles as project_models

CATEGORIES = ("input", "cache", "output")
FOUNDERS = frozenset({"Atlas", "Nara", "Vega", "Lira", "Iris"})
UNKNOWN_BALANCE = "unknown_balance"
ZERO_RATE = "zero_rate"

# Solo referencias locales contrastadas, por (modelo, versión). No se
# completan a partir de lo que declare el solicitante al conectar el fondo.
PROVIDER_RATES = MappingProxyType({})

# Contrato histórico sin presupuesto de sesión. Estas cifras no conceden
# acceso a modelos, no cambian la plantilla publicada ni se renuevan a diario.
MODEL_TOKEN_LIMITS = MappingProxyType({"deepseek-v4-flash": 100_000_000, "qwen4-max": 100_000_000})


def remaining_tokens(model, project_id, runs, settled, *, binding=None):
    """El importe retenido incluye el margen. Un acuse sustituye la retención completa."""
    # Con una sesión acreditada se reserva por identidad y ejecución,
    # incluso si varios agentes comparten modelo. No sumar sesiones previas.
    if (binding is not None and binding.get('session_budget') is True
            and binding.get('project_id') == project_id):
        return None
    limit = MODEL_TOKEN_LIMITS.get(model)
    if limit is None:
        if binding is None:
            return None  # Ensayo histórico sin tope por modelo.
        caps = binding.get('model_caps')
        limit = caps.get(model) if type(caps) is dict else None
        if type(limit) is not int or not 0 < limit <= 100_000_000:
            return 0  # Una asociación real incompleta no permite reservar.
    for uid, run in runs.items():
        if run["project_id"] == project_id and run["model"] == model:
            amount = settled[uid]["tokens"] if uid in settled else run["reserved_tokens"]
            if type(amount) is not int or amount < 0:
                raise ValueError("Consumo del modelo no válido")
            limit -= amount
    return max(0, limit)


def _identifier(value):
    if (type(value) is not str or not value.strip() or len(value) > 128
            or "\0" in value or value.strip() != value):
        raise ValueError("Identificador de catálogo no válido")
    value.encode("utf-8")
    return value


def profiles():
    """La plantilla puede cambiar de modelo sin cambiar de identidad."""
    found = {}
    for profile in effective_settings()["founders"]["profiles"]:
        name = _identifier(profile.get("name"))
        if name in found:
            raise ValueError("Perfil fundador duplicado")
        found[name] = _identifier(profile.get("initial_model"))
    if found.keys() != FOUNDERS:
        raise ValueError("Se requieren los cinco perfiles fundadores")
    return found


def validate_rate(price):
    """Validar el formato en microcréditos por token. El origen se contrasta aparte."""
    if type(price) is not dict:
        raise ValueError("Tarifa no válida")
    price = price.copy()
    fields = {"version", *CATEGORIES}
    if "scale" in price:
        if type(price["scale"]) is not int or price["scale"] != 100 or price.get("version") == "manual":
            raise ValueError("Escala de tarifa no válida")
        fields.add("scale")
    if price.keys() != fields:
        raise ValueError("Falta una tarifa o la versión del modelo")
    _identifier(price["version"])
    for key in CATEGORIES:
        value = price[key]
        if type(value) is not int or not 0 <= value < 2**63:
            raise ValueError("Tarifa no válida")
        if price["version"] == "manual" and value:
            raise ValueError("El depósito manual no admite tarifas de pago")
    return price


def validate_rates(rates, models):
    if type(rates) is not dict:
        raise ValueError("Política de facturación desconocida")
    rates = rates.copy()
    if not rates.keys() <= set(models):
        raise ValueError("Modelo ajeno a la plantilla")
    return {model: validate_rate(price) for model, price in rates.items()}


def provider_window(*, now, period_start, period_end):
    for value in (now, period_start, period_end):
        if type(value) is not int or not 0 <= value < 2**63:
            raise ValueError("Instante no válido")
    if period_start >= period_end:
        raise ValueError("Periodo vacío o invertido")
    return period_start <= now < period_end


def applicable(*, rates, now, period_start, period_end, mode="real"):
    """Consultar el catálogo. Ni una coincidencia de tarifa acredita saldo o permiso."""
    return _applicable(profiles(), rates, now, period_start, period_end, mode)


def project_rates(models, rates, now, period_start, period_end):
    """Contrastar los dos modelos congelados para el proyecto sin alterar la plantilla."""
    if type(models) is not dict:
        raise ValueError("Perfiles de proyecto no válidos")
    return _applicable(project_models(models), rates, now, period_start, period_end, "real")


def contrastar_presupuesto(pid, rates, now, start, end, *, models):
    from . import prueba_tokens as prueba
    if type(rates) is not dict or any(type(r) is not dict for r in rates.values()):
        raise ValueError('Formato del fondo inválido')
    if prueba.estimadas({m: r.get('version') for m, r in rates.items()}):
        prueba.contrastar(pid, models, rates, now, start, end)
    else:
        require_verified(rates, now, start, end, models=models)


def require_verified(rates, now, period_start, period_end, *, models=None):
    """Exigir que ambos modelos reales tengan una referencia vigente en este instante."""
    try:
        checked = project_rates(project_models(models), rates, now, period_start, period_end)
    except ValueError:
        raise PermissionError("Referencia de tarifa no verificable") from None
    if any(row["rate_state"] != "verified_rate" for row in checked.values()):
        raise PermissionError("Falta acreditar la tarifa vigente de ambos modelos")


def _referencia(model, version, start, end):
    from .precios_nan import VERSION, referencia
    if version == VERSION:
        return referencia(model, start, end)
    local = PROVIDER_RATES.get((model, version))
    if local is not None:
        return local
    # Los lectores sin portal no disponen del registro privado de contrastes.
    import sys
    registry = sys.modules.get('django.apps')
    if registry is None or not registry.apps.ready:
        return None
    return referencia(model, start, end, version=version)


def verified_prices(versions, now, period_start, period_end, *, models=None):
    """Resolver los precios por modelo y versión. Quien solicita nunca aporta importes."""
    prices = {}
    models = project_models(models)
    if type(versions) is not dict or versions.keys() != set(models.values()):
        raise ValueError("Falta una versión de tarifa válida por modelo")
    for model in versions:
        reference = _referencia(model, versions[model], period_start, period_end)
        if not isinstance(reference, Mapping):
            raise PermissionError("Falta la referencia de tarifa del modelo")
        try:
            prices[model] = validate_rate(reference.get("rate"))
        except ValueError:
            raise PermissionError("Referencia de tarifa no verificable") from None
        if prices[model]["version"] != versions[model]:
            raise PermissionError("La referencia contradice la versión solicitada")
    require_verified(prices, now, period_start, period_end, models=models)
    return prices


def _applicable(found, rates, now, period_start, period_end, mode):
    if mode not in ("manual", "real"):
        raise ValueError("Modo de catálogo desconocido")
    checked = validate_rates(rates, found.values())
    current = provider_window(now=now, period_start=period_start, period_end=period_end)
    result = {}
    for name, model in found.items():
        price = checked.get(model)
        provider = None
        state, reason = "missing_rate", "unverified_rate"
        if price is not None:
            paid = any(price[key] for key in CATEGORIES)
            if mode == "manual" and "scale" in price:
                raise ValueError("El modo manual no admite escala")
            if mode == "manual" and paid:
                raise ValueError("El modo manual no admite tarifas de pago")
            manual = mode == "manual" or price["version"] == "manual"
            reference = None if manual else _referencia(model, price["version"], period_start, period_end)
            if current and reference is not None:
                if not isinstance(reference, Mapping) or not {"provider", "rate", "start", "end"} <= reference.keys():
                    raise ValueError("Referencia de proveedor incompleta")
                if (validate_rate(reference["rate"]) == price
                        and provider_window(now=now, period_start=reference["start"], period_end=reference["end"])):
                    provider = _identifier(reference["provider"])
            if not paid:
                state = ZERO_RATE
                reason = "manual_zero_rate" if manual else "zero_rate_no_balance"
            elif provider:
                state, reason = "verified_rate", UNKNOWN_BALANCE
            else:
                state = "unverified_rate"
        result[name] = dict(model=model, rate=price.copy() if price else None, rate_state=state,
                            balance=UNKNOWN_BALANCE, provider=provider, provider_valid=provider is not None,
                            authorizes_inference=False, reason=reason if current else "period_inactive")
    return result
