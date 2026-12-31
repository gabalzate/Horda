"""Contraste manual en la terminal privada. No emite permisos ni realiza envíos."""
import re
from time import time

from servidor.agentes.precios_nan import PRECIOS, VERSION, es_privada


def comprobar_saldo(saldo, limite, now):
    # La API redondea a décimas. Descontar una décima entera; no presupone
    # que una consulta atrasada pueda impedir compras o gastos concurrentes.
    if (type(limite) is not int or not 0 < limite <= 140_000_000
            or saldo.frozen is not False or saldo.pack_credits != 0 or saldo.pack_expires_at is not None
            or not saldo.period_start <= saldo.observed_at <= now < saldo.period_end
            or now - saldo.observed_at > 30 or saldo.remaining_micros < limite + 100_000):
        raise PermissionError('Saldo incluido insuficiente, no vigente o con paquetes')


def _centesimas(valor):
    if type(valor) is not str or not re.fullmatch(r'[0-9]{1,6}(?:[.,][0-9]{1,2})?', valor):
        raise PermissionError('Precio no válido')
    entero, _, fraccion = valor.replace(',', '.').partition('.')
    return int(entero + fraccion.ljust(2, '0'))


def acreditar(user, saldo, panel, limite, *, now=None, referencias=None):
    from servidor.administracion.models import RateConfirmation
    from servidor.administracion.proyectos import require_administrator

    require_administrator(user)
    if not user.is_superuser or not user.is_active:
        raise PermissionError('Falta la cuenta administradora activa')
    instante = int(time()) if now is None else now
    comprobar_saldo(saldo, limite, instante)
    if referencias is not None:
        return _ampliar(user, saldo, panel, limite, instante, referencias)
    if (type(panel) is not dict or panel.keys() != PRECIOS.keys()
            or any(type(panel[m]) is not tuple or tuple(map(_centesimas, panel[m])) != precios
                   for m, precios in PRECIOS.items())):
        raise PermissionError('El panel no coincide con la versión local de las tarifas')
    RateConfirmation.objects.update_or_create(version=VERSION, defaults=dict(
        operator=user, period_start=saldo.period_start, period_end=saldo.period_end, checked_at=instante))
    return dict.fromkeys(PRECIOS, VERSION)


def _ampliar(user, saldo, panel, limite, instante, referencias):
    from django.db import transaction
    from kit.adaptadores.nan_fundadores import MODELOS
    from servidor.administracion.models import ModelRateConfirmation
    from servidor.agentes.catalogo import validate_rate

    if (type(referencias) is not dict or not referencias
            or not referencias.keys() <= MODELOS - PRECIOS.keys()
            or type(panel) is not dict or panel.keys() != {'periodo', 'limite', 'tarifas'}
            or panel['periodo'] != (saldo.period_start, saldo.period_end)
            or type(panel['limite']) is not int or panel['limite'] != limite):
        raise PermissionError('Evidencia del periodo o límite incompleta')
    tarifas = panel['tarifas']
    if type(tarifas) is not dict or tarifas.keys() != referencias.keys() | PRECIOS.keys():
        raise PermissionError('Falta contraste de modelos')
    legacy = {}
    for model, ref in ({m: (VERSION, p) for m,p in PRECIOS.items()} | referencias).items():
        if type(ref) is not tuple or len(ref) != 2:
            raise PermissionError('Referencia incompleta')
        version, amounts = ref
        row = tarifas[model]
        if (type(amounts) is not tuple or len(amounts) != 3 or not any(amounts)
                or model in referencias and not es_privada(model, version)
                or type(row) is not tuple or len(row) != 2 or row[0] != version
                or type(row[1]) is not tuple or tuple(map(_centesimas, row[1])) != amounts):
            raise PermissionError('El panel contradice la referencia')
        validate_rate(dict(version=version, scale=100, input=amounts[0], cache=amounts[1], output=amounts[2]))
        if model in PRECIOS:
            legacy[model] = row[1]
    with transaction.atomic():
        versions = acreditar(user, saldo, legacy, limite, now=instante)
        for model, (version, amounts) in referencias.items():
            defaults = dict(operator=user, checked_at=instante, limite=limite,
                            period_start=saldo.period_start, period_end=saldo.period_end)
            row, created = ModelRateConfirmation.objects.select_for_update().get_or_create(
                model_id=model, version=version, defaults=dict(defaults, amounts=list(amounts)))
            if not created:
                if row.amounts != list(amounts):
                    raise PermissionError('Una versión publicada no puede cambiar de precio')
                ModelRateConfirmation.objects.filter(pk=row.pk).update(**defaults)
            versions[model] = version
    return versions
