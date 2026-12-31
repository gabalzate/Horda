"""Precios de noviembre de 2026. Sin contraste reciente no son una referencia."""
from types import MappingProxyType

VERSION = 'nan-2026-11-v1'
VIGENCIA = 3600
# https://nan.builders/model-guide · centésimas por millón. No editar una versión publicada.
PRECIOS = MappingProxyType({'deepseek-v4-flash': (1050, 21, 4200), 'qwen4-max': (7065, 355, 21200)})


def es_privada(model, version):
    from kit.adaptadores.nan_fundadores import MODELOS

    prefijo = 'nan-privada:'
    return (model not in PRECIOS and model in MODELOS and type(version) is str
            and version.startswith(prefijo) and len(version) > len(prefijo))


def referencia(model, start, end, *, version=VERSION):
    if not (version == VERSION and model in PRECIOS) and not es_privada(model, version):
        return None
    from servidor.administracion.models import ModelRateConfirmation, RateConfirmation

    if version == VERSION and model in PRECIOS:
        rows = RateConfirmation.objects
    else:
        rows = ModelRateConfirmation.objects.filter(model_id=model)
    row = rows.filter(version=version, period_start=start, period_end=end,
                      operator__is_active=True, operator__is_superuser=True).first()
    if row is None or not start <= row.checked_at < end:
        return None
    fresh, cached, output = PRECIOS[model] if version == VERSION else row.amounts
    price = dict(version=version, input=fresh, cache=cached, output=output, scale=100)
    return dict(provider='NaN', start=row.checked_at, end=min(row.checked_at + VIGENCIA, end), rate=price)
