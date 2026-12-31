"""Chat NaN. Exigir el desglose de caché y no deducir valores ausentes."""
from dataclasses import dataclass
import json

from kit.adaptadores.nan_fundadores import PeticionPrivada, RespuestaPrivada, validar_uso
from kit.nucleo.json_estricto import sin_duplicados

EFFORTS = ('none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')


def _invalido(_):
    raise ValueError('Respuesta de chat no válida')


def _contador(objeto, clave):
    valor = objeto[clave]
    if type(valor) is not int or valor < 0:
        raise ValueError('Contador no válido')
    return valor


def _medicion(uso, limite):
    entrada = _contador(uso, 'prompt_tokens')
    cache = _contador(uso['prompt_tokens_details'], 'cached_tokens')
    salida = _contador(uso, 'completion_tokens')
    # El razonamiento ya forma parte de completion_tokens; no sumarlo.
    if 'completion_tokens_details' in uso:
        detalles = uso['completion_tokens_details']
        if not isinstance(detalles, dict) or ('reasoning_tokens' in detalles and
                _contador(detalles, 'reasoning_tokens') > salida):
            raise ValueError('Desglose de salida no válido')
    if (cache > entrada or salida > limite or
            _contador(uso, 'total_tokens') != entrada + salida):
        raise ValueError('Medición incoherente')
    medida = validar_uso(dict(input_tokens=entrada-cache, cache_tokens=cache, output_tokens=salida))
    if medida is None:
        raise ValueError('Medición no válida')
    return medida


@dataclass(frozen=True, slots=True)
class EsquemaNaN:
    effort: str | None = None

    def __post_init__(self):
        if self.effort is not None and self.effort not in EFFORTS:
            raise ValueError('Nivel de pensamiento no válido')

    def codificar(self, peticion: PeticionPrivada) -> bytes:
        datos = dict(model=peticion.model, max_tokens=peticion.max_tokens, stream=False,
                     messages=[dict(role=r, content=c) for r, c in peticion.messages])
        nivel = self.effort
        if peticion.effort is not None:
            if (type(peticion.effort) is not str or peticion.effort not in EFFORTS
                    or (nivel is not None and nivel != peticion.effort)):
                raise ValueError('Nivel de pensamiento incompatible')
            nivel = peticion.effort
        if nivel is not None:
            datos['reasoning_effort'] = nivel
        return json.dumps(datos, ensure_ascii=False).encode('utf-8')

    def normalizar(self, peticion: PeticionPrivada, cuerpo: bytes) -> RespuestaPrivada:
        datos = json.loads(cuerpo.decode('utf-8'), object_pairs_hook=sin_duplicados,
                           parse_constant=_invalido)
        try:
            opciones = datos['choices']
            if datos['model'] != peticion.model or type(opciones) is not list or len(opciones) != 1:
                raise ValueError('Modelo u opciones no válidos')
            opcion = opciones[0]
            mensaje = opcion['message']
            fin = opcion['finish_reason']
            if (fin not in ('stop', 'length') or mensaje['role'] != 'assistant' or
                    'tool_calls' in mensaje or 'function_call' in mensaje):
                raise ValueError('Respuesta de asistente no válida')
            medida = _medicion(datos['usage'], peticion.max_tokens)
            contenido = mensaje['content'] if fin == 'stop' else None
            if fin == 'stop' and type(contenido) is not str:
                raise ValueError('Contenido no válido')
        except (KeyError, TypeError) as error:
            raise ValueError('Formato de chat no válido') from error
        return RespuestaPrivada(peticion.model, peticion.request_id, contenido, medida,
                                completa=fin == 'stop', cache_separada=True)
