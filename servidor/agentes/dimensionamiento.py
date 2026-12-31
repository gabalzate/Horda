"""Previsión conservadora por bytes; no representa consumo medido."""
import json


def bytes_mensajes(messages):
    return len(json.dumps(messages, ensure_ascii=True, allow_nan=False).encode())


def entrada(turno, contexto):
    from .turno_fundador import mensajes_reales
    return bytes_mensajes(mensajes_reales(turno, contexto))


def limites(turno, contexto, politica):
    if politica is None:
        return turno['estimated_tokens'], turno['margin']
    modo, total = politica['modo'], politica['total']
    if modo == 'manual' and type(total) is int and total >= 2:
        margen = max(1, total // 10)
        return total - margen, margen
    if modo == 'automatico' and total is None:
        prevision = entrada(turno, contexto) + 4096 + (4096 if turno.get('effort') not in (None, '', 'none') else 0)
        return prevision, (prevision + 9) // 10
    raise ValueError('Política de turno no válida.')
