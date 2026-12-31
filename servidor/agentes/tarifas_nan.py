"""Tarifas de referencia para planificación local; no autorizan gasto."""
from decimal import Decimal

FECHA = '28-12-2026'
FUENTE = 'https://nan.builders/model-guide'

# Centésimas de crédito por millón: entrada nueva, caché, salida.
_TARIFAS = {'deepseek-v4-flash': (1050, 21, 4200),
            'qwen4-max': (7065, 355, 21200)}


def _tarifa(model: str) -> tuple[int, int, int]:
    if type(model) is not str:
        raise TypeError('El modelo debe ser una cadena')
    if model not in _TARIFAS:
        raise ValueError('Modelo sin tarifa de referencia')
    return _TARIFAS[model]


def _cantidad(tokens: int) -> int:
    if type(tokens) is not int:
        raise TypeError('La cantidad de tokens debe ser entera')
    if not 0 <= tokens < 2**63:
        raise ValueError('Cantidad de tokens fuera de rango')
    return tokens


def _creditos(unidades: int) -> Decimal:
    # Construcción exacta sin operaciones sujetas al contexto decimal.
    return Decimal(f'{unidades}e-8')


def coste(model: str, *, input_tokens: int, cache_tokens: int, output_tokens: int) -> Decimal:
    """Créditos previstos; input_tokens no incluye los tokens de caché."""
    entrada, cache, salida = _tarifa(model)
    return _creditos(entrada * _cantidad(input_tokens) + cache * _cantidad(cache_tokens)
                     + salida * _cantidad(output_tokens))


def techo(model: str, tokens: int) -> Decimal:
    """Créditos previstos si todos los tokens usan la categoría más cara."""
    return _creditos(max(_tarifa(model)) * _cantidad(tokens))
