"""Precios de noviembre de 2026. Sin contraste reciente no son una referencia."""
from types import MappingProxyType

VERSION = 'nan-2026-11-v1'
VIGENCIA = 3600
# https://nan.builders/model-guide · centésimas por millón. No editar una versión publicada.
PRECIOS = MappingProxyType({'deepseek-v4-flash': (1050, 21, 4200), 'qwen4-max': (7065, 355, 21200)})


def referencia(model, start, end):
    from servidor.administracion.models import RateConfirmation

    if model not in PRECIOS:
        return None
    row = RateConfirmation.objects.filter(version=VERSION, period_start=start, period_end=end,
                                          operator__is_active=True, operator__is_superuser=True).first()
    if row is None or not start <= row.checked_at < end:
        return None
    fresh, cached, output = PRECIOS[model]
    price = dict(version=VERSION, input=fresh, cache=cached, output=output, scale=100)
    return dict(provider='NaN', start=row.checked_at, end=min(row.checked_at + VIGENCIA, end), rate=price)
