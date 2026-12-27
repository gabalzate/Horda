"""La Horda · Segundos por taller durante los primeros 390 minutos.

El supervisor registra cada transición bajo el bloqueo común, incluidas pausas
y desconexiones. Una segunda ventana de seguimiento no registra transiciones.
El tiempo previo al primer aviso del rol se considera desconectado.

Medidos incluye toda la conexión salvo pausa. La espera suma dependencias,
archivos e integración. El porcentaje activo excluye también recursos y falta
de tarea para detectar una bajada de espera sin aumento de trabajo.
El global suma segundos de los talleres simultáneos antes de calcular las
tasas. Se expresan de 0 a 100, con None si no hay denominador.
"""
from math import isfinite

DURACION = 390 * 60
ESPERA = ("dependencia", "archivos", "integracion")
CONECTADO = (*ESPERA, "trabajo", "recursos", "sin_tarea")
MOTIVOS = (*CONECTADO, "pausa", "desconectado")


def _corte(meta, ahora):
    inicio = meta["start"]
    if not isfinite(inicio) or not isfinite(ahora):
        raise ValueError("Reloj de la jornada no válido")
    return min(inicio + DURACION, max(ahora, inicio))


def registrar(meta, rol, ahora, motivo):
    """Usar segundos Unix. Descartar avisos anteriores al último corte del rol."""
    if not isinstance(rol, str) or not rol or motivo not in MOTIVOS:
        raise ValueError("Rol o motivo de espera no válido")
    corte = _corte(meta, ahora)
    roles = meta.setdefault("metricas", {})
    if rol not in roles:
        roles[rol] = dict(ultimo=meta["start"], motivo="desconectado", segundos=dict.fromkeys(MOTIVOS, 0))
    fila = roles[rol]
    if corte < fila["ultimo"]:
        return
    fila["segundos"][fila["motivo"]] += corte - fila["ultimo"]
    fila.update(ultimo=corte, motivo=motivo)


def _tasas(segundos):
    medidos = sum(segundos[k] for k in CONECTADO)
    espera = sum(segundos[k] for k in ESPERA)
    trabajo = segundos["trabajo"]
    activos = trabajo + espera
    return dict(segundos, medidos=medidos, espera=espera,
                porcentaje=100 * espera / medidos if medidos else None,
                ocupacion=100 * trabajo / medidos if medidos else None,
                porcentaje_activo=100 * espera / activos if activos else None,
                cumple=5 * espera < medidos if medidos else None)


def resumen(meta, ahora):
    """Proyectar el intervalo abierto sin alterar el registro ni restar tiempo."""
    corte = _corte(meta, ahora)
    roles = {}
    total = dict.fromkeys(MOTIVOS, 0)
    for rol, fila in meta.get("metricas", {}).items():
        segundos = fila["segundos"].copy()
        segundos[fila["motivo"]] += max(0, corte - fila["ultimo"])
        roles[rol] = _tasas(segundos)
        for motivo in MOTIVOS:
            total[motivo] += segundos[motivo]
    return {"roles": roles, "global": _tasas(total)}
