"""Relevo de las propuestas pendientes y diferidas de la décima jornada.

El registro original fija la procedencia, las referencias y el consumo histórico.
La nueva jornada conserva copias independientes, sin repetir llamadas ni aceptar
cambios. El supervisor publica su registro al concluir la importación.
"""
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from herramientas import jornada, turnos8
from herramientas.ampliacion10 import paquetes, plazo
from herramientas.decima import taller as anterior, turnos as decima
from herramientas.publicacion10 import continuidad, rutas
from herramientas.undecima import taller


REGISTRO10 = "0ef87feb8a57746b6af39f55a659999a5737907bbec545ff085113b0528789a9"
PREFIX = "N10-"


def _archivo(path):
    if (path.resolve() != path.absolute() or not path.is_file() or
            path.stat().st_nlink != 1 or path.stat().st_uid != os.geteuid()):
        raise jornada.Halt(f"Archivo no válido en el relevo de la décima · {path.name}")


def _registro(root, stack, *, importar=True):
    base = root / anterior.BASE
    rutas.validar(base, decima.ROLES)
    if not base.exists():
        return None
    for role in decima.ROLES:
        lock = base / role / ".activo.lock"
        if lock.exists():
            _archivo(lock)
            fd = stack.enter_context(lock.open("rb"))
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise jornada.Halt("La décima jornada sigue activa") from None
    path = base / "registro.json"
    _archivo(path)
    raw = anterior.read_bytes(path)
    if anterior.digest(raw) != REGISTRO10:
        raise jornada.Halt("El registro de la décima no coincide con su cierre")
    meta = json.loads(raw)
    # La firma de arranque incluye utilidades que Astra puede editar después.
    # Al revisar una copia ya importada, su registro sigue fijado por REGISTRO10.
    if importar:
        decima.validate(root, meta)
    if (meta["done"].get("Z03", {}).get("role") != decima.LEAD or meta["queue"]
            or (base / "publicando.json").exists()):
        raise jornada.Halt("Falta el cierre de la décima jornada")
    _archivo(base / decima.LEAD / "Z03" / "informe.md")
    anterior.verify(root, "Z03", meta["done"]["Z03"])
    return meta


def _archivos(entry):
    names = set(entry["hashes"])
    if entry["role"] in anterior.LIMITED:
        names.update("copia/" + name for name in entry["refs"])
    return names


def _objetos(entry):
    history = entry.get("origen", entry)
    return set(entry["refs"].values()) | {e["respuesta"] for e in history.get("etapas", ())}


def _entradas(meta):
    if not meta:
        return {}
    groups = dict.fromkeys(turnos8.backlog(meta), "done")
    for key, entry in meta.get("diferidas", {}).items():
        if (key in meta["done"] or key in meta["decisions"] or key in meta["omitted"]
                or not plazo.diferir(meta, entry["role"], entry["time"])):
            raise jornada.Halt("Entrega diferida incompatible con el cierre")
        groups[key] = "diferidas"
    result = {}
    for key, group in groups.items():
        entry = meta[group][key]
        if (entry["role"] not in (*anterior.LIMITED, *anterior.READERS)
                or meta["attempts"].get(key, 0) < 1):
            raise jornada.Halt("Entrega heredada sin autor o intento válido")
        anterior._check(entry["role"], key, entry["refs"])
        history = dict(jornada=10, id=key, registro=REGISTRO10, grupo=group, usage=entry["usage"])
        imported = dict(heredada=True, usage={}, origen=history, **{name: entry[name] for name in
                        ("role", "refs", "changed", "hashes", "goal", "time")})
        if key in paquetes.PASOS:
            history.update(etapas=entry["etapas"], total_etapas=len(paquetes.PASOS[key]))
            if entry.get("parcial"):
                imported["parcial"] = entry["parcial"]
        if parent := entry.get("anterior"):
            history.update(anterior=parent, consolidado=entry["consolidado"], lectura=entry["lectura"])
            if parent in meta["decisions"]:
                history["decision_anterior"] = meta["decisions"][parent]
            elif parent in groups:
                imported["depende_de"] = PREFIX + parent
            else:
                raise jornada.Halt("Continuación sin decisión ni antecedente")
        result[key] = imported
    return result


def _inventario(root, stack, omitidas):
    meta = _registro(root, stack)
    entries = _entradas(meta)
    objects = set()
    for key, item in list(entries.items()):
        entry = meta[item["origen"]["grupo"]][key]
        try:
            anterior.verify(root, key, entry)
            for name in _archivos(entry):
                _archivo(root / anterior.BASE / entry["role"] / key / name)
            for version in _objetos(entry) - objects:
                if not isinstance(version, str) or not re.fullmatch("[0-9a-f]{64}", version):
                    raise jornada.Halt("Huella de referencia no válida")
                _archivo(root / anterior.BASE / "objetos" / version)
                anterior.blob(root, version)
                objects.add(version)
            if key in paquetes.PASOS:
                paquetes.verificar(root, key, entry)
            if entry.get("anterior"):
                continuidad.base(root, meta, entry)
        except (jornada.Halt, FileNotFoundError, UnicodeError) as exc:
            omitidas[PREFIX + key] = str(exc)
            del entries[key]
    for key, item in list(entries.items()):
        if item.get("depende_de") in omitidas:
            omitidas[PREFIX + key] = "Antecedente sin verificar · " + item["depende_de"]
            del entries[key]
    return entries


def pendientes(root, omitidas=None):
    """Enumerar originales válidos sin abrir una jornada ni modificar archivos."""
    with ExitStack() as stack:
        return list(_inventario(Path(root), stack, omitidas if omitidas is not None else {}))


def _objeto(root, key):
    path = taller.directory(root / taller.BASE / "objetos") / key
    if path.exists() or path.is_symlink():
        _archivo(path)
    else:
        jornada.save(path, anterior.blob(root, key).decode("utf-8"))
    taller.blob(root, key)


def _copiar(root, key, entry):
    role = entry["role"]
    origen = root / anterior.BASE / role / key
    target = taller.directory(root / taller.BASE / role) / (PREFIX + key)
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
    """Importación idempotente. Apartar solo los originales que no se pueden verificar."""
    root = Path(root)
    with ExitStack() as stack:
        omitted = {}
        entries = _inventario(root, stack, omitted)
        objects = set()
        for key, entry in entries.items():
            name = PREFIX + key
            if name in meta["done"] and meta["done"][name] != entry:
                raise jornada.Halt(f"Entrega heredada en conflicto · {name}")
            for version in _objetos(entry) - objects:
                _objeto(root, version)
                objects.add(version)
            _copiar(root, key, entry)
        if omitted.keys() & meta["done"].keys():
            raise jornada.Halt("Una entrega ya importada perdió su referencia de origen")
        for key, entry in entries.items():
            name = PREFIX + key
            meta["done"].setdefault(name, entry)
            meta["attempts"].setdefault(name, 1)
            meta["seen"].setdefault(name, 1)
        meta["relevo_omitidas"] = omitted
        return len(entries)


def verificar(root, meta):
    """Contrastar la procedencia y los objetos locales de las etapas ya importadas."""
    root = Path(root)
    with ExitStack() as stack:
        expected = _entradas(_registro(root, stack, importar=False))
    omitted = meta.get("relevo_omitidas", {})
    names = {k for k, v in meta["done"].items() if v.get("heredada") or k.startswith(PREFIX)}
    if names.intersection(omitted) or names.union(omitted) != {PREFIX + key for key in expected}:
        raise jornada.Halt("El inventario del relevo de la décima ha cambiado")
    for name in names:
        entry = meta["done"][name]
        if entry != expected[name[len(PREFIX):]] or entry.get("depende_de") in omitted:
            raise jornada.Halt(f"Cambió la procedencia de la entrega · {name}")
        for key in _objetos(entry):
            taller.blob(root, key)
    return len(names)
