"""Validación común al relevo en marcha y al supervisor que se instalará."""
import os
import stat

from herramientas import jornada


def _archivo(path, volatil):
    # jornada.save publica con os.replace. Una consulta que ya localizó
    # el inodo sustituido puede observar que acaba de perder su enlace.
    # Una sola lstat por intento evita mezclar datos de dos versiones.
    for intento in range(4 if volatil else 1):
        try:
            info = path.lstat()
        except FileNotFoundError:
            if intento == 0:
                return  # La cola aún puede no haber creado este archivo.
            break
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
            break
        if info.st_nlink == 1:
            return
        if info.st_nlink != 0:
            break
    raise jornada.Halt(f"Ruta de la sesión no válida · {path}")


def validar(base, roles, *, relevo=False):
    for path in (base.parent, base, *(base/r for r in roles)):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
            raise jornada.Halt(f"Directorio local no válido · {path}")
    _archivo(base/"registro.json", True)
    _archivo(base/"detener", False)
    archivos = ("actividad.log", ".activo.lock", "detener", "estado.json", "sesion.log")
    if relevo:
        archivos += (".relevo.lock", "relevo.log")
    for role in roles:
        for name in archivos:
            _archivo(base/role/name, name == "estado.json")
