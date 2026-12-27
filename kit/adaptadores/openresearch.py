"""T033. Lectura de una selección de resultados terminados de OpenResearch.

El anfitrión elige el almacén de ensayo y autoriza la consulta y cada fuente
por separado. No se exploran carpetas, se ejecutan experimentos ni se
interpretan comandos, resultados o datos binarios del proyecto.
"""
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
import json
import re
import subprocess
import sys
from urllib.parse import urlsplit

from kit.nucleo.paquetes import Preview, digest, encode, prepare


@dataclass(frozen=True)
class Selection:
    project: str
    experiment: str
    run_id: str
    commit: str

    def __post_init__(self):
        if not all(type(v) is str and re.fullmatch("[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", v)
                   for v in (self.project, self.experiment, self.run_id)):
            raise ValueError("Se necesitan identificadores de OpenResearch")
        if type(self.commit) is not str or not re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", self.commit):
            raise ValueError("La revisión de código debe estar declarada completa")


@dataclass(frozen=True)
class Completed:
    selection: Selection
    observed_prefix: str
    source: str = "declared"

    def __post_init__(self):
        if (type(self.selection) is not Selection or self.observed_prefix != self.selection.commit[:7]
                or self.source not in ("declared", "table", "orx")):
            raise ValueError("No se reconoce el origen de la selección")


def completed(selection, *, authorized=False):
    """Consultar la tabla local únicamente con autorización del anfitrión.

    Usar una copia preparada del almacén. Una consulta de orx puede activar
    su servicio local. La salida de la tabla, incluidos errores, queda privada.
    """
    if type(selection) is not Selection or authorized is not True:
        raise PermissionError("Hace falta autorizar la consulta de esta ejecución")
    try:
        result = subprocess.run(
            ["orx", "runs", selection.project, "--experiment", selection.experiment],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            check=False, timeout=20,
        )
    except FileNotFoundError:
        raise RuntimeError("No se encontró orx en este equipo") from None
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError("Consulta de ejecuciones no disponible") from None
    if result.returncode:
        raise RuntimeError("No se pudo consultar el proyecto de ensayo")
    try:
        text = result.stdout.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("La tabla de ejecuciones requiere UTF-8") from None
    return _table(selection, text, source="orx")


def _table(selection, text, *, source="table"):
    """Aceptar solo columnas reconocidas y una coincidencia no ambigua.

    El listado muestra el título del experimento y siete dígitos del commit.
    El identificador del experimento procede del filtro, no del título.
    """
    lines = text.strip().splitlines()
    if not lines or lines[0].split() != ["ID", "STATUS", "EXPERIMENT", "COMMIT", "DURATION", "UPDATED"]:
        raise ValueError("No se reconoció la tabla de ejecuciones")
    matches = []
    diagnostics = False
    for line in lines[1:]:
        if not line.strip():
            diagnostics = True
            continue
        if line.split(maxsplit=1)[0] != selection.run_id:
            continue
        parts = re.split(r"\s{2,}", line.strip())
        if len(parts) == 2 and parts[1].startswith("stages:"):
            continue
        if diagnostics or len(parts) != 6 or parts[0] != selection.run_id or not all(parts):
            raise ValueError("Fila de ejecución incompleta o ambigua")
        matches.append(parts)
    if len(matches) != 1 or matches[0][1].lower() != "done":
        raise ValueError("Hace falta una única ejecución terminada con resultados")
    prefix = matches[0][3]
    if prefix != selection.commit[:7]:
        raise ValueError("El prefijo observado no coincide con la versión declarada")
    return Completed(selection, prefix, source)


def import_completed(record, document, files, *, approved=frozenset()):
    """Vincular el registro consultado a los archivos elegidos en el equipo local."""
    if type(record) is not Completed or record.observed_prefix != record.selection.commit[:7]:
        raise ValueError("Falta la identificación del resultado")
    selection = record.selection
    report = deepcopy(document)
    run = report["run"]
    if run["status"] != "completed":
        raise ValueError("El formulario no describe una ejecución terminada")
    for key in ("project", "experiment", "run_id"):
        if run[key] != getattr(selection, key):
            raise ValueError("La salida elegida pertenece a otra ejecución")
    if report["method"]["code_version"] != selection.commit:
        raise ValueError("La versión del método no coincide con la seleccionada")
    run.update(origin="OpenResearch", history="declared")
    report["method"]["provenance"] = "declared"
    # La consulta por sí sola no prueba el historial ni el commit completo.
    provenance = {"declared": "Identificación declarada", "table": "Tabla aportada",
                  "orx": "Consulta local de orx declarada por el anfitrión"}
    report["incidents"].append(dict(
        kind="limitation", reason=provenance[record.source] + ". Prefijo " + record.observed_prefix,
        effect="Falta verificar el resto del commit, el historial y la procedencia de los archivos."))
    return prepare(report, files, approved=approved)


def _unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("Campo repetido en la salida de evaluación")
    return dict(pairs)


def _invalid_number(_):
    raise ValueError("El documento incluye una constante fuera de JSON")


def _positional(value):
    """Evitar exponentes en cifras que el contraste puede convertir a enteros."""
    compact = str(value)
    if "E" not in compact:
        return compact
    # Fraction une las cifras enteras y fraccionarias. Contar también el
    # cero inicial, sin expandir exponentes extremos ni redondear el valor.
    _, digits, exponent = value.as_tuple()
    size = max(len(digits) + max(exponent, 0), 1 - exponent)
    limit = sys.get_int_max_str_digits() or sys.int_info.default_max_str_digits
    return format(value, "f") if size <= limit else compact


def extract_metrics(raw, *, paths, source_url, consulted_at, authorized=False):
    """Extraer solo valores numéricos de rutas declaradas. No copiar el resto del JSON."""
    if authorized is not True:
        raise PermissionError("Falta el permiso de lectura del documento")
    if (type(raw) is not bytes or type(paths) is not tuple or not paths
            or not all(type(p) is str for p in paths) or len(set(paths)) != len(paths)):
        raise ValueError("Se requiere una selección explícita de campos distintos")
    if not all(type(s) is str and s.strip() for s in (source_url, consulted_at)):
        raise ValueError("Falta registrar la fuente y fecha de consulta")
    day = date.fromisoformat(consulted_at)
    if day.isoformat() != consulted_at or day > datetime.now(UTC).date():
        raise ValueError("La fecha de consulta debe seguir el formato AAAA-MM-DD y no ser futura")
    url = urlsplit(source_url)
    if (url.scheme != "https" or not url.hostname or url.query or url.fragment or url.username is not None
            or url.port == 0 or url.netloc.endswith(":") or any(c.isspace() for c in source_url)):
        raise ValueError("Se necesita una referencia pública sin credenciales")
    try:
        data = json.loads(raw, object_pairs_hook=_unique, parse_float=Decimal, parse_int=Decimal,
                          parse_constant=_invalid_number)
    except (InvalidOperation, RecursionError):
        raise ValueError("El documento excede el formato de lectura") from None
    values = {}
    for path in paths:
        if not re.fullmatch(r"(?:/[a-zA-Z0-9_.-]+)+", path):
            raise ValueError("Se requiere una ruta de métrica")
        item = data
        for field in path[1:].split("/"):
            if type(item) is not dict or field not in item:
                raise ValueError("No se encontró el campo solicitado")
            item = item[field]
        if type(item) is not Decimal or not item.is_finite():
            raise ValueError("La métrica debe ser un número decimal")
        values[path] = _positional(item)
    return encode(dict(source=source_url, consulted_at=consulted_at, values=values))


def compare(left: Preview, right: Preview):
    """Comparar el inventario, las omisiones y los bytes sin equiparar la procedencia."""
    a, b = json.loads(left.manifest), json.loads(right.manifest)
    return dict(inventory_equal=a["inventory"] == b["inventory"],
                omissions_equal=a["omissions"] == b["omissions"],
                contents_equal=left.files == right.files,
                left_manifest=digest(left.manifest), right_manifest=digest(right.manifest))
