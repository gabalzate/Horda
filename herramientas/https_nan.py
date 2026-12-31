"""Apertura privada de La Horda. No se registra ni activa al importar."""
from contextlib import closing, contextmanager
from threading import local
from http.client import HTTPSConnection
from math import isfinite
import os
import ssl
from time import monotonic
from urllib.parse import urlsplit

from kit.adaptadores.nan_fundadores import DESTINO, RespuestaHttp, SolicitudHttp

_DESTINO = urlsplit(DESTINO)
_MAX_RESPUESTA = 1024 * 1024


_frontera = local()


@contextmanager
def _al_enviar(callback):
    if hasattr(_frontera, 'callback'):
        raise RuntimeError('Envío anidado')
    _frontera.callback = callback
    try:
        yield
    finally:
        del _frontera.callback


def _notificar_envio():
    callback = getattr(_frontera, 'callback', None)
    if callback is not None:
        _frontera.callback = None
        callback()


def _enviar_cuerpo(conexion, cuerpo, cabeceras):
    conexion.request('POST', _DESTINO.path, body=cuerpo, headers=cabeceras)
    _notificar_envio()


def _cabeceras(pares):
    if type(pares) is not tuple or len(pares) != 2:
        raise ValueError
    for par in pares:
        if type(par) is not tuple or len(par) != 2 or any(type(s) is not str for s in par):
            raise ValueError
    datos = dict(pares)
    if datos.keys() != {'Authorization', 'Content-Type'} or datos['Content-Type'] != 'application/json':
        raise ValueError
    prefijo, espacio, token = datos['Authorization'].partition(' ')
    if prefijo != 'Bearer' or not espacio or not token or not all('!' <= c <= '~' for c in token):
        raise ValueError
    return datos


def _envio(s):
    if os.environ.get('LA_HORDA_SIN_RED') or os.environ.get('LA_HORDA_SOLO_FICTICIOS'):
        raise PermissionError
    inicio = monotonic()
    if (type(s) is not SolicitudHttp or s.destino != DESTINO or s.metodo != 'POST'
            or type(s.cuerpo) is not bytes or type(s.plazo) not in (int, float)
            or not isfinite(s.plazo) or s.plazo <= 0):
        raise ValueError
    limite = inicio + s.plazo
    cabeceras = _cabeceras(s.cabeceras)

    def restante():
        valor = limite - monotonic()
        if not isfinite(valor) or valor <= 0:
            raise TimeoutError
        return valor

    # No heredar el registro de claves de sesión TLS del entorno.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    context.set_alpn_protocols(['http/1.1'])
    with closing(HTTPSConnection(_DESTINO.hostname, timeout=restante(), context=context)) as conexion:
        conexion.set_debuglevel(0)
        conexion.connect()
        # getresponse puede desligar el socket si el servidor anuncia cierre.
        sock = conexion.sock
        sock.settimeout(restante())
        _enviar_cuerpo(conexion, s.cuerpo, cabeceras)
        sock.settimeout(restante())
        with closing(conexion.getresponse()) as respuesta:
            if not 200 <= respuesta.status < 300:
                raise ConnectionError
            cuerpo = bytearray()
            while respuesta.length != 0:
                sock.settimeout(restante())
                bloque = respuesta.read1(min(65536, _MAX_RESPUESTA + 1 - len(cuerpo)))
                if not bloque:
                    if respuesta.length not in (None, 0):
                        raise ConnectionError
                    break
                cuerpo.extend(bloque)
                if len(cuerpo) > _MAX_RESPUESTA:
                    raise ValueError
            restante()
            return RespuestaHttp(respuesta.status, DESTINO, bytes(cuerpo))


def abrir(solicitud):
    """Un intento HTTPS directo, sin reenvío ni detalles privados al fallar."""
    try:
        return _envio(solicitud)
    except Exception:
        pass
    del solicitud
    raise ConnectionError('Fallo de apertura HTTPS')


abrir.produccion = True
