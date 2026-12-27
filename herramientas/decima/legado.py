"""Trasladar propuestas de la novena jornada, sin aceptar cambios ni repetir consumo.

El supervisor publica el registro nuevo bajo el control común solo al terminar
cargar. Una interrupción anterior deja copias completas que se pueden reutilizar.
"""
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from herramientas import jornada, turnos8
from herramientas.novena import taller as anterior, turnos as novena
from herramientas.decima import taller

# El cierre fija tanto la configuración de la novena como el inventario final.
REGISTRO09 = "0681fe24b5bc4d8a8ba2ba4e1722f0013a9cc5981d1281b987d08052bc815961"


def _archivo(path):
    if (path.resolve() != path.absolute() or not path.is_file() or
            path.stat().st_nlink != 1 or path.stat().st_uid != os.geteuid()):
        raise jornada.Halt(f"Archivo no válido en el relevo de la novena · {path.name}")


def _bloquear(base, stack):
    for role in novena.ROLES:
        lock = base / role / ".activo.lock"
        if lock.resolve() != lock.absolute() or lock.is_symlink():
            raise jornada.Halt("Enlace no válido en la novena jornada")
        if not lock.exists():
            continue
        _archivo(lock)
        fd = stack.enter_context(lock.open("rb"))
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise jornada.Halt("La novena jornada sigue activa") from None


def _archivos(entry):
    names = set(entry["hashes"])
    if entry["role"] in taller.LIMITED:
        names.update("copia/" + name for name in entry["refs"])
    return names


def _inventario(root, stack):
    base = root / anterior.BASE
    if base.resolve() != base.absolute() or base.is_symlink():
        raise jornada.Halt("Ruta de la novena jornada no válida")
    if not base.exists():
        return {}
    _bloquear(base, stack)
    path = base / "registro.json"
    _archivo(path)
    raw = anterior.read_bytes(path)
    if anterior.digest(raw) != REGISTRO09:
        raise jornada.Halt("El registro de la novena no coincide con su cierre")
    meta = json.loads(raw)
    novena.validate(root, meta)
    if meta["done"].get("Z03", {}).get("role") != novena.LEAD:
        raise jornada.Halt("Falta el cierre de la novena jornada")
    _archivo(base / novena.LEAD / "Z03" / "informe.md")
    anterior.verify(root, "Z03", meta["done"]["Z03"])
    result, objects = {}, set()
    for key in turnos8.backlog(meta):
        entry = meta["done"][key]
        if (entry["role"] not in (*taller.LIMITED, *taller.READERS)
                or meta["attempts"].get(key, 0) < 1):
            raise jornada.Halt("La entrega anterior carece de un autor o intento válido")
        anterior.verify(root, key, entry)
        for name in _archivos(entry):
            _archivo(base / entry["role"] / key / name)
        for version in set(entry["refs"].values()) - objects:
            if not isinstance(version, str) or not re.fullmatch("[0-9a-f]{64}", version):
                raise jornada.Halt("Huella de referencia no válida")
            _archivo(base / "objetos" / version)
            anterior.blob(root, version)
            objects.add(version)
        result[key] = dict(heredada=True, usage={}, **{name: entry[name] for name in
                           ("role", "refs", "changed", "hashes", "goal", "time")})
    return result


def pendientes(root):
    """Identificadores originales antes de crear la jornada, sin escribir archivos."""
    with ExitStack() as stack:
        return list(_inventario(Path(root), stack))


def _objeto(root, key):
    body = anterior.blob(root, key)
    dest = taller.directory(root / taller.BASE / "objetos") / key
    if dest.exists() or dest.is_symlink():
        _archivo(dest)
        taller.blob(root, key)
    else:
        jornada.save(dest, body.decode("utf-8"))


def _copiar(root, key, entry):
    role = entry["role"]
    origen = root / anterior.BASE / role / key
    target = taller.directory(root / taller.BASE / role) / ("N9-" + key)
    if target.resolve() != target.absolute() or target.is_symlink():
        raise jornada.Halt("Destino de la entrega heredada no válido")
    files = _archivos(entry)
    if not target.exists():
        with TemporaryDirectory(dir=target.parent) as tmp:
            stage = Path(tmp) / "entrega"
            for name in sorted(files):
                out = stage / name
                taller.directory(out.parent)
                jornada.save(out, anterior.read_bytes(origen / name).decode("utf-8"))
            stage.rename(target)
            jornada.sync_folder(target.parent)
    for name in files:
        _archivo(target / name)
    taller.verify(root, target.name, entry)


def cargar(root, meta):
    """Importar solo las pendientes. Las decisiones y las revisiones quedan en la novena."""
    root = Path(root)
    with ExitStack() as stack:
        entries = _inventario(root, stack)
        objects = set()
        for key, entry in entries.items():
            name = "N9-" + key
            if name in meta["done"] and meta["done"][name] != entry:
                raise jornada.Halt(f"Entrega heredada en conflicto · {name}")
            for version in set(entry["refs"].values()) - objects:
                _objeto(root, version)
                objects.add(version)
            _copiar(root, key, entry)
        for key, entry in entries.items():
            name = "N9-" + key
            meta["done"].setdefault(name, entry)
            meta["attempts"].setdefault(name, 1)
            meta["seen"].setdefault(name, 1)
        return len(entries)
