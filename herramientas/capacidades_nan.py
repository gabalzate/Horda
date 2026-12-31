"""Capacidades privadas del catálogo de chat de NaN. No consulta tarifas."""
from contextlib import closing
from dataclasses import dataclass
from http.client import HTTPSConnection
import json
import os
import ssl

from herramientas.credencial_nan import credencial
from herramientas.modelos_nan import _MAX
from kit.adaptadores.nan_fundadores import MODELOS
from kit.nucleo.json_estricto import sin_duplicados

_IDS = frozenset(('deepseek-v4-flash', 'qwen4-max'))


class ErrorCapacidades(PermissionError):
    @property
    def motivo(self) -> str:
        return self.args[0]


def _positivo(valor):
    return type(valor) is int and valor > 0


@dataclass(frozen=True)
class Capacidad:
    id: str
    mode: str
    context_window: int
    max_input_tokens: int
    max_output_tokens: int
    supports_reasoning: bool
    reasoning_effort_levels: tuple[str, ...]
    supports_none_reasoning_effort: bool
    max_tokens_semantics: str

    def exigir(self, effort: str | None, max_tokens: int, entrada: int) -> None:
        if (self.mode != 'chat' or self.max_tokens_semantics != 'total'
                or not _positivo(max_tokens) or type(entrada) is not int or entrada < 0
                or entrada > self.max_input_tokens or max_tokens > self.max_output_tokens
                or entrada + max_tokens > self.context_window):
            raise PermissionError('Límites de chat no acreditados')
        if effort is None:  # El esquema omite el campo, no envía el valor «none».
            return
        if type(effort) is str:
            if effort == 'none' and self.supports_none_reasoning_effort:
                return
            if effort != 'none' and self.supports_reasoning and effort in self.reasoning_effort_levels:
                return
        raise PermissionError('Nivel de razonamiento no acreditado')


def _capacidad(row):
    levels = row['reasoning_effort_levels']
    if (row['mode'] != 'chat' or row['max_tokens_semantics'] != 'total'
            or not all(_positivo(row[k]) for k in ('context_window','max_input_tokens','max_output_tokens'))
            or type(row['supports_reasoning']) is not bool
            or type(row['supports_none_reasoning_effort']) is not bool
            or type(levels) is not list or not all(type(x) is str and x for x in levels)
            or len(set(levels)) != len(levels)):
        raise ValueError
    return Capacidad(row['id'], row['mode'], row['context_window'], row['max_input_tokens'],
                     row['max_output_tokens'], row['supports_reasoning'], tuple(levels),
                     row['supports_none_reasoning_effort'], row['max_tokens_semantics'])


def consultar(*, models=None) -> dict[str, Capacidad]:
    if os.environ.get('LA_HORDA_SIN_RED') or os.environ.get('LA_HORDA_SOLO_FICTICIOS'):
        raise PermissionError('Red desactivada')
    ids = _IDS if models is None else frozenset(models)
    if not ids or not ids <= MODELOS:
        raise ErrorCapacidades('Selección de modelos no válida')
    resultado = _consultar(ids)
    if isinstance(resultado, ErrorCapacidades):
        raise resultado
    if models is not None and ids != resultado.keys():
        raise ErrorCapacidades('Modelo solicitado ausente')
    return resultado


def _consultar(ids):
    # El marco que contiene las cabeceras y el cuerpo no llega a la traza.
    motivo = 'Fallo HTTPS'
    try:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_default_certs()
        with closing(HTTPSConnection('api.nan.builders', timeout=10, context=context)) as client:
            client.set_debuglevel(0)
            motivo = 'Credencial no disponible'
            headers = {'Authorization': 'Bearer ' + credencial()}
            motivo = 'Fallo HTTPS'
            client.request('GET', '/v1/models', headers=headers)
            with closing(client.getresponse()) as response:
                if response.status != 200:
                    motivo = 'Rechazo HTTP'
                    raise ValueError
                body = response.read(_MAX + 1)
                if len(body) > _MAX or response.length not in (0, None):
                    motivo = 'Catálogo no válido'
                    raise ValueError
        motivo = 'Catálogo no válido'
        rows = json.loads(body, object_pairs_hook=sin_duplicados)['data']
        if type(rows) is not list:
            raise ValueError
        seen = set()
        caps = {}
        for row in rows:
            model = row['id']
            if type(model) is not str or not model or model in seen:
                raise ValueError
            seen.add(model)
            if model in ids:
                for campo in Capacidad.__dataclass_fields__:
                    if campo not in row:
                        motivo = f'Falta {campo} en {model}'
                        raise ValueError
                if row['max_tokens_semantics'] != 'total':
                    motivo = f'Semántica de max_tokens no admitida en {model}'
                    raise ValueError
                caps[model] = _capacidad(row)
        return caps
    except Exception:
        pass
    return ErrorCapacidades(motivo)
