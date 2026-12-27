"""La Horda · Copias de alcance cerrado y publicación recuperable de la jornada 12.

El supervisor conserva el manifiesto y la propuesta fuera de la copia del
editor. Solo el supervisor, bajo su bloqueo de publicación, puede aplicar
una propuesta revisada en la principal. La misma operación sirve para
preparar una copia candidata antes de la revisión.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import re
from stat import S_IMODE, S_ISREG
from uuid import uuid4

from herramientas import jornada
from herramientas.taller8 import MAX_SOURCE, digest, safe_name


def _alcance(rutas):
    if (not rutas or any(not isinstance(n, str) or not safe_name(n)
                         or Path(n).suffix not in {".py", ".html", ".css", ".js"}
                         or "migrations" in Path(n).parts for n in rutas)
            or len(set(rutas)) != len(rutas)):
        raise jornada.Halt("Archivos del taller fuera del alcance autorizado")
    return rutas


def _base(tarea, manifiesto):
    if (not isinstance(manifiesto, dict) or manifiesto.keys() != set(_alcance(tarea.archivos))
            or any(not isinstance(h, str) or not re.fullmatch("[a-f0-9]{64}", h)
                   for h in manifiesto.values())):
        raise jornada.Halt("El manifiesto del taller no corresponde al encargo")


@contextmanager
def _directorio(root, partes=(), *, crear=False):
    """Recorrer cada directorio por descriptor, sin seguir enlaces."""
    root = Path(root).absolute()
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        if root.resolve(strict=True) != root:
            raise jornada.Halt("Ruta de la copia con enlaces o redirecciones")
        fd = os.open(root, flags)
        try:
            for parte in partes:
                if crear:
                    try:
                        os.mkdir(parte, 0o700, dir_fd=fd)
                    except FileExistsError:
                        pass
                siguiente = os.open(parte, flags, dir_fd=fd)
                os.close(fd)
                fd = siguiente
            yield fd
        finally:
            os.close(fd)
    except OSError as exc:
        raise jornada.Halt(f"No se pudo acceder al taller · {exc.strerror}") from exc


def _leer(fd, nombre):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(nombre, flags, dir_fd=fd), "rb") as archivo:
        datos = os.fstat(archivo.fileno())
        if (not S_ISREG(datos.st_mode) or datos.st_nlink != 1 or datos.st_size > MAX_SOURCE
                or datos.st_mode & 0o7000):
            raise jornada.Halt(f"Archivo no apto para el taller · {nombre}")
        contenido = archivo.read(MAX_SOURCE + 1)
        if len(contenido) != datos.st_size:
            raise jornada.Halt(f"El archivo cambió durante la lectura · {nombre}")
        return contenido, datos


def _fuentes(root, rutas):
    resultado = {}
    for ruta in rutas:
        path = Path(ruta)
        with _directorio(root, path.parts[:-1]) as fd:
            resultado[ruta] = _leer(fd, path.name)[0]
    return resultado


def _inventario(trabajo, rutas):
    carpetas = {(): set()}
    for ruta in rutas:
        partes = Path(ruta).parts
        for i, nombre in enumerate(partes):
            carpetas.setdefault(partes[:i], set()).add(nombre)
    for partes, nombres in carpetas.items():
        with _directorio(trabajo, partes) as fd:
            info = os.fstat(fd)
            if not partes and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
                raise jornada.Halt("El taller requiere un directorio privado del usuario")
            if set(os.listdir(fd)) != nombres:
                raise jornada.Halt("Faltan archivos o hay elementos ajenos en la copia del taller")


def preparar(root, trabajo, tarea):
    """Copiar exclusivamente los originales asignados a un directorio vacío."""
    _inventario(trabajo, ())
    fuentes = _fuentes(root, _alcance(tarea.archivos))
    for ruta, contenido in fuentes.items():
        path = Path(ruta)
        with _directorio(trabajo, path.parts[:-1], crear=True) as fd:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            with os.fdopen(os.open(path.name, flags, 0o600, dir_fd=fd), "wb") as archivo:
                archivo.write(contenido)
    return {n: digest(datos) for n, datos in fuentes.items()}


def fuentes_copia(trabajo, archivos):
    """Leer los bytes del taller de edición tras comprobar su inventario exacto."""
    rutas = _alcance(archivos)
    _inventario(trabajo, rutas)
    return _fuentes(trabajo, rutas)


def _comprobar_texto(ruta, contenido):
    try:
        texto = contenido.decode("utf-8")
        if len(contenido) > MAX_SOURCE or not texto.strip() or "\0" in texto:
            raise ValueError
        if ruta.endswith(".py"):
            compile(texto, ruta, "exec", dont_inherit=True)
        return texto
    except (ValueError, SyntaxError, OverflowError, RecursionError) as exc:
        raise jornada.Halt(f"Contenido o sintaxis no válidos · {ruta}") from exc


def recoger(root, trabajo, tarea, manifiesto):
    """El resultado es JSON serializable e incluye también la base no modificada."""
    _base(tarea, manifiesto)
    cambios, huellas = {}, {}
    for ruta, datos in fuentes_copia(trabajo, tarea.archivos).items():
        huella = digest(datos)
        if huella != manifiesto[ruta]:
            cambios[ruta] = _comprobar_texto(ruta, datos)
            huellas[ruta] = huella
    for ruta, original in _fuentes(root, tarea.archivos).items():
        if digest(original) != manifiesto[ruta]:
            raise jornada.Halt(f"Cambió la base del taller · {ruta}")
    return dict(id=tarea.id, base=dict(manifiesto), cambios=cambios, huellas=huellas)


def _verificar(tarea, propuesta):
    if (not isinstance(propuesta, dict) or set(propuesta) != {"id", "base", "cambios", "huellas"}
            or propuesta["id"] != tarea.id):
        raise jornada.Halt("Propuesta ajena al encargo")
    base, cambios, huellas = (propuesta[k] for k in ("base", "cambios", "huellas"))
    _base(tarea, base)
    if (not isinstance(cambios, dict) or not isinstance(huellas, dict)
            or not huellas.keys() == cambios.keys() <= base.keys()):
        raise jornada.Halt("El parche tiene rutas o huellas ajenas")
    for ruta, texto in cambios.items():
        if not isinstance(texto, str) or len(texto) > MAX_SOURCE:
            raise jornada.Halt(f"Archivo de propuesta no válido · {ruta}")
        try:
            contenido = texto.encode("utf-8")
        except UnicodeError as exc:
            raise jornada.Halt(f"Texto de propuesta no válido · {ruta}") from exc
        if digest(contenido) != huellas[ruta] or huellas[ruta] == base[ruta]:
            raise jornada.Halt(f"La huella no corresponde al cambio · {ruta}")
        _comprobar_texto(ruta, contenido)


def _sustituir(root, ruta, contenido, base):
    """Revalidar el destino justo antes de cada sustitución atómica."""
    path = Path(ruta)
    temporal = ".h12-" + uuid4().hex
    with _directorio(root, path.parts[:-1]) as fd:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        nuevo = os.open(temporal, flags, 0o600, dir_fd=fd)
        try:
            with os.fdopen(nuevo, "wb") as archivo:
                archivo.write(contenido)
                archivo.flush()
                original, anterior = _leer(fd, path.name)
                actual = os.fstat(archivo.fileno())
                if (digest(original) != base or actual.st_uid != anterior.st_uid
                        or actual.st_gid != anterior.st_gid):
                    raise jornada.Halt(f"Cambió el destino de la publicación · {ruta}")
                os.fchmod(archivo.fileno(), S_IMODE(anterior.st_mode))
                os.fsync(archivo.fileno())
            os.replace(temporal, path.name, src_dir_fd=fd, dst_dir_fd=fd)
            os.fsync(fd)
        finally:
            try:
                os.unlink(temporal, dir_fd=fd)
            except FileNotFoundError:
                pass


def aplicar(root, tarea, propuesta, *, comprobar=False):
    """Validar el conjunto antes de escribir. Retomar tras un corte sin duplicar.

    Devuelve las rutas que requerían escritura al comenzar. Con comprobar=True
    solo verifica. Una ruta ya publicada debe coincidir con el contenido exacto.
    """
    _verificar(tarea, propuesta)
    pendientes = []
    for ruta, destino in _fuentes(root, tarea.archivos).items():
        actual = digest(destino)
        if actual == propuesta["huellas"].get(ruta):
            continue
        if actual != propuesta["base"][ruta]:
            raise jornada.Halt(f"La propuesta perdió vigencia · {ruta}")
        if ruta in propuesta["cambios"]:
            pendientes.append(ruta)
    if not comprobar:
        for ruta in pendientes:
            _sustituir(root, ruta, propuesta["cambios"][ruta].encode("utf-8"), propuesta["base"][ruta])
    return pendientes
