"""Lectura privada del saldo declarado; no autoriza gasto."""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from decimal import Context, Decimal, localcontext
from http.client import HTTPSConnection
import json
import os
import re
import ssl
import time

from herramientas.credencial_nan import credencial

_MAX = 1024 * 1024
_UTC = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)')


@dataclass(frozen=True)
class Saldo:
    period_start: int
    period_end: int
    remaining_micros: int
    pack_credits: Decimal
    frozen: bool
    observed_at: int
    pack_expires_at: str | None


def _objeto(pares):
    obj = dict(pares)
    if len(obj) != len(pares):
        raise ValueError
    return obj


def _numero(texto):
    if len(texto) > 64:
        raise ValueError
    value = Decimal(texto)
    if not value.is_finite():
        raise ValueError
    return value


def _credito(valor):
    if (type(valor) is not Decimal or not 0 <= valor <= 10**12
            or valor != valor.quantize(Decimal('0.1'))):
        raise ValueError
    return valor


def _utc(texto):
    if not _UTC.fullmatch(texto):
        raise ValueError
    return datetime.fromisoformat(texto)


def _segundo(texto):
    instante = _utc(texto)
    if instante.microsecond:
        raise ValueError
    return int(instante.timestamp())


def interpretar(body: bytes, now: int) -> Saldo:
    try:
        if type(body) is not bytes or len(body) > _MAX or type(now) is not int:
            raise ValueError
        report = json.loads(body.decode('utf-8'), object_pairs_hook=_objeto, parse_int=_numero,
                            parse_float=_numero, parse_constant=_numero)
        if report['object'] != 'usage.report':
            raise ValueError
        c = report['credits']
        start, end = _segundo(c['period_start']), _segundo(c['period_end'])
        expires = c['pack_expires_at']
        if expires is not None:
            _utc(expires)
        if not start <= now < end or type(c['frozen']) is not bool:
            raise ValueError
        with localcontext(Context(prec=32)):
            allowance, used, remaining, pack = (_credito(c[k]) for k in
                                                 ('allowance', 'used', 'remaining', 'pack_credits'))
            # Tres redondeos a décimas admiten una discrepancia de una décima.
            if abs(allowance - used - remaining) > Decimal('0.1'):
                raise ValueError
            return Saldo(start, end, int(remaining * 1000000), pack, c['frozen'], now, expires)
    except Exception:
        pass
    raise ValueError('Saldo no válido')


def consultar() -> Saldo:
    if os.environ.get('LA_HORDA_SIN_RED') or os.environ.get('LA_HORDA_SOLO_FICTICIOS'):
        raise ValueError('Red desactivada')
    try:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_default_certs()
        with closing(HTTPSConnection('api.nan.builders', timeout=10, context=context)) as client:
            client.set_debuglevel(0)
            client.request('GET', '/v1/usage?limit=1', headers={'Authorization': 'Bearer ' + credencial()})
            with closing(client.getresponse()) as response:
                if response.status != 200:
                    raise ValueError
                body = response.read(_MAX + 1)
                if len(body) > _MAX or response.length not in (None, 0):
                    raise ValueError
        return interpretar(body, int(time.time()))
    except Exception:
        pass
    raise ValueError('Consulta de saldo fallida')
