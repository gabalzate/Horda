"""Contraste manual en la terminal privada. No emite permisos ni realiza envíos."""
import re
from time import time

from servidor.agentes.precios_nan import PRECIOS, VERSION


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


def acreditar(user, saldo, panel, limite, *, now=None):
    from servidor.administracion.models import RateConfirmation
    from servidor.administracion.proyectos import require_administrator

    require_administrator(user)
    if not user.is_superuser or not user.is_active:
        raise PermissionError('Falta la cuenta administradora activa')
    instante = int(time()) if now is None else now
    comprobar_saldo(saldo, limite, instante)
    if (type(panel) is not dict or panel.keys() != PRECIOS.keys()
            or any(type(panel[m]) is not tuple or tuple(map(_centesimas, panel[m])) != precios
                   for m, precios in PRECIOS.items())):
        raise PermissionError('El panel no coincide con la versión local de las tarifas')
    RateConfirmation.objects.update_or_create(version=VERSION, defaults=dict(
        operator=user, period_start=saldo.period_start, period_end=saldo.period_end, checked_at=instante))
    return dict.fromkeys(PRECIOS, VERSION)
