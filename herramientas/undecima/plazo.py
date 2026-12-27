"""Un reloj de 12 horas. El reinicio no amplía plazos ni importa prórrogas."""
import math

from herramientas import jornada
from herramientas.undecima.clientes import LEAD

DURATION, FINISH = 12 * 3600, 2 * 3600


def periodo(meta):
    return meta["start"], meta["end"]


def check_time(meta, period):
    start, end = periodo(meta)
    if (not math.isfinite(start) or not math.isfinite(end) or end != start + DURATION
            or "ampliacion" in meta or "diferidas" in meta
            or (period and periodo(meta) != period)):
        raise jornada.Halt("El plazo compartido de la undécima jornada cambió")


def limite(meta, role):
    return meta["end"] if role == LEAD else meta["end"] - FINISH


def disponible(meta, role, now):
    return now < limite(meta, role) and "Z03" not in meta["done"]
