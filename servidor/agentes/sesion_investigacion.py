"""Ciclo de una sesión de investigación, independiente del proceso.

Proyección de movimientos ordenados de un proyecto. No concede permisos:
el llamador debe acreditar al titular y el permiso real vigente antes de
reservar o enviar. Un reinicio solo vuelve a leer el historial.
"""
from dataclasses import dataclass
import re


@dataclass(frozen=True, slots=True)
class Sesion:
    proyecto: str
    titular: str
    ejecucion: str
    revision: int
    estado: str


_CAMPOS = {'proyecto', 'titular', 'ejecucion', 'revision', 'accion'}
_TRANSICIONES = {
    'activa': {'pausar': 'pausada', 'finalizar': 'finalizada', 'revocar': 'revocada'},
    'pausada': {'reanudar': 'activa', 'finalizar': 'finalizada', 'revocar': 'revocada'},
}


def reconstruir(movimientos, *, proyecto, titular) -> Sesion | None:
    """Reproducir solo movimientos del ciclo, nunca solicitudes de conexión.

    La revisión empieza en uno por lanzamiento. La ejecución corresponde
    al identificador del permiso de lanzamiento, no al de un turno.
    """
    if any(type(valor) is not str or not valor.strip() for valor in (proyecto, titular)):
        raise ValueError('Proyecto o titular ausente')
    usadas = set()
    actual = None
    for dato in movimientos:
        if (type(dato) is not dict or dato.keys() != _CAMPOS
                or any(type(dato[campo]) is not str for campo in _CAMPOS - {'revision'})
                or dato['proyecto'] != proyecto or dato['titular'] != titular
                or not re.fullmatch('[0-9a-f]{32}', dato['ejecucion'])
                or type(dato['revision']) is not int):
            raise ValueError('Movimiento de sesión no válido')
        ejecucion, revision, accion = dato['ejecucion'], dato['revision'], dato['accion']
        if accion == 'iniciar':
            if (actual and actual.estado in _TRANSICIONES) or ejecucion in usadas or revision != 1:
                raise ValueError('Lanzamiento duplicado o sesión sin cerrar')
            usadas.add(ejecucion)
            estado = 'activa'
        else:
            if not actual or ejecucion != actual.ejecucion or revision != actual.revision + 1:
                raise ValueError('Movimiento ajeno o fuera de orden')
            estado = _TRANSICIONES.get(actual.estado, {}).get(accion)
            if not estado:
                raise ValueError('Transición de sesión no permitida')
        actual = Sesion(proyecto, titular, ejecucion, revision, estado)
    return actual
