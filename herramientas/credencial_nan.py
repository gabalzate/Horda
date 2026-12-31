"""Proveedor local para el ejecutor privado de La Horda."""
import os
import stat
from contextlib import ExitStack
from pathlib import Path


_LIMITE = 4096


def credencial():
    """Lee una credencial nueva; no conserva datos entre peticiones."""
    try:
        with ExitStack() as pila:
            flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW

            def abrir(nombre, opciones, padre=None):
                fd = os.open(nombre, opciones, dir_fd=padre)
                pila.callback(os.close, fd)
                return fd

            directorio = flags | os.O_DIRECTORY
            padre = abrir(Path.home(), directorio)
            for parte in ('.local', 'share', 'la-horda', 'privado'):
                padre = abrir(parte, directorio, padre)
            uid = os.geteuid()
            info = os.fstat(padre)
            if info.st_uid != uid or stat.S_IMODE(info.st_mode) != 0o700:
                raise ValueError
            fd = abrir('nan.key', flags | os.O_NOCTTY, padre)
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                    or not 0 < info.st_size <= _LIMITE):
                raise ValueError
            datos = os.read(fd, _LIMITE + 1)
            if len(datos) != info.st_size or not all(33 <= b <= 126 for b in datos):
                raise ValueError
            return datos.decode('ascii')
    except (OSError, ValueError, RuntimeError):
        # El marco de la excepción pública tampoco debe retener la lectura.
        datos = None
    # Fuera de except: ni siquiera __context__ contiene el error original.
    raise PermissionError('Credencial no disponible en el ejecutor')
