"""Consulta privada y única del catálogo de NaN, sin inferencia ni redirecciones."""
from contextlib import closing
from http.client import HTTPSConnection
import json
import os
import ssl

from herramientas.credencial_nan import credencial

# Nunca imprimir identificadores arbitrarios recibidos del proveedor.
_MODELOS = frozenset({'deepseek-v4-flash', 'qwen4-max', 'glm5.3-flash', 'qwen4-35b-a3b', 'gemma4'})
_MAX = 1024 * 1024


def consultar():
    if os.environ.get('LA_HORDA_SIN_RED') or os.environ.get('LA_HORDA_SOLO_FICTICIOS'):
        return 1, 'Red desactivada'
    try:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_default_certs()
        with closing(HTTPSConnection('api.nan.builders', timeout=10, context=context)) as client:
            client.set_debuglevel(0)
            client.request('GET', '/v1/models', headers={'Authorization': 'Bearer ' + credencial()})
            with closing(client.getresponse()) as response:
                if response.status != 200:
                    return 1, f'HTTP {response.status}'
                body = response.read(_MAX + 1)
                if len(body) > _MAX or response.length not in (None, 0):
                    return 1, 'Catálogo incompleto'
        rows = json.loads(body)['data']
        if not isinstance(rows, list) or any(type(row['id']) is not str for row in rows):
            return 1, 'Catálogo no válido'
        ids = {row['id'] for row in rows}
        found = ', '.join(sorted(_MODELOS & ids)) or 'sin coincidencias'
        return 0, f'HTTP 200 | {len(ids)} modelos | {found}'
    except PermissionError:
        return 1, 'Acceso no disponible'
    except Exception:
        return 1, 'Consulta de modelos fallida'


if __name__ == '__main__':
    code, message = consultar()
    print(message)
    raise SystemExit(code)
