"""T034 · Inspección local de un sobre del kit. Sin red, ejecución ni publicación.

El anfitrión obtiene el destino completo y la huella confirmada por un canal
independiente del sobre. También autoriza al lector de referencias externas.
Al repetir se aportan todas sus observaciones de esta versión hasta as_of.
Los pendientes cubren disponibilidad e integridad. El origen, las cifras y
la validez científica requieren otras revisiones.
"""
from base64 import b64decode, b64encode
from dataclasses import dataclass, field
from datetime import UTC, datetime
import json
import re

from kit.nucleo import paquetes as kit


@dataclass(frozen=True, slots=True)
class Observation:
    """El ID y la versión son del archivo. La huella vincula el aporte y su versión.

    None expresa que el lector no pudo obtener los bytes. b"" es un archivo vacío.
    """
    manifest_sha256: str
    artifact_id: str
    version: str
    reference: str
    checked_at: str
    content: bytes | None = field(repr=False)


@dataclass(frozen=True, slots=True)
class Row:
    artifact_id: str | None
    version: str | None
    essential: bool
    storage: str
    availability: str
    integrity: str
    expected_size: int | None = None
    expected_sha256: str | None = None
    observed_size: int | None = None
    observed_sha256: str | None = None
    reference: str | None = None
    declared_checked_at: str | None = None
    last_attempt_at: str | None = None
    last_match_at: str | None = None
    omission: str | None = None


@dataclass(frozen=True, slots=True)
class Pending:
    artifact_id: str | None
    essential: bool
    action: str


@dataclass(frozen=True, slots=True)
class Receipt:
    manifest: bytes = field(repr=False)
    manifest_sha256: str
    packet_sha256: str
    as_of: str
    rows: tuple[Row, ...]
    pending: tuple[Pending, ...]


def _require(condition):
    if not condition:
        raise ValueError("Paquete u observación incompatible con el inventario")


def _unique(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs))
    return result


def _invalid_number(_):
    raise ValueError("El formato del kit requiere enteros para tamaños y contadores")


def _utc(text):
    _require(type(text) is str and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)", text))
    return datetime.fromisoformat(text)


def _iso(instant):
    if instant is not None:
        return instant.astimezone(UTC).isoformat().replace("+00:00", "Z")
    return None


def _inventory_item(item):
    # Aplicar el mismo contrato de etiquetas, versiones, orígenes y referencias
    # de T032 incluso si los bytes faltan o no coinciden con el inventario.
    _require(type(item) is dict and item["storage"] in ("inline", "external"))
    _require(type(item["size"]) is int and item["size"] >= 0)
    kit._hash(item["sha256"])
    content = b""
    if item["storage"] == "external":
        content = kit.External(item["reference"], item["size"], item["sha256"], item["checked_at"])
    record = kit.Artifact(item["artifact_id"], item["role"], item["version"], item["label"],
                          item["origin"], item["essential"], content).record()
    if item["storage"] == "inline":
        record.update(size=item["size"], sha256=item["sha256"])
    _require(item == record)


def _validate(manifest, files):
    kit._fields(manifest, "format document inventory omissions")
    _require(manifest["format"] == kit.VERSION and type(files) is dict)
    doc = manifest["document"]
    kit.validate_document(doc)
    inventory, omissions = manifest["inventory"], manifest["omissions"]
    _require(type(inventory) is list and type(omissions) is list)
    versions, external, inline = {}, {}, set()
    for item in inventory:
        _inventory_item(item)
        uid = item["artifact_id"]
        _require(uid not in versions)
        versions[uid] = item["version"]
        if item["storage"] == "external":
            external[uid] = item
        else:
            inline.add(uid)
    _require(list(versions) == sorted(versions) and files.keys() <= inline)
    _require(omissions == sorted(omissions, key=kit.encode))
    for item in omissions:
        _require(type(item) is dict and item["reason"] in kit.OMISSIONS and type(item["essential"]) is bool)
        if item["reason"] == "excluded":
            kit._fields(item, "reason essential")
            continue
        kit._fields(item, "reason essential artifact_id version")
        uid = item["artifact_id"]
        kit._identifier(uid)
        kit._text(item["version"])
        _require(uid not in versions)
        versions[uid] = item["version"]
    for source in doc["inputs"]:
        _require(versions.get(source["artifact_id"]) == source["version"])
    for claim in doc["claims"]:
        _require(claim["artifact_id"] in versions)
    return external


def _measure(content):
    if content is None:
        return None
    return len(content), kit.digest(content)


def _history(observations, external, sha, cutoff):
    _require(type(observations) in (tuple, list))
    history = {uid: {} for uid in external}
    for obs in observations:
        _require(type(obs) is Observation and obs.manifest_sha256 == sha)
        _require(type(obs.artifact_id) is str and obs.artifact_id in external)
        item = external[obs.artifact_id]
        _require(obs.version == item["version"] and obs.reference == item["reference"])
        _require(obs.content is None or type(obs.content) is bytes)
        when = _utc(obs.checked_at)
        _require(when <= cutoff)
        readings = history[obs.artifact_id]
        result = obs.content
        # Un reintento idéntico es idempotente. Dos lecturas contradictorias
        # en el mismo instante impedirían determinar la última disponible.
        _require(when not in readings or readings[when] == result)
        readings[when] = result
    return history


def _inspect_item(item, files, history, cutoff):
    uid, storage = item["artifact_id"], item["storage"]
    expected = item["size"], item["sha256"]
    declared = None
    if storage == "inline":
        content = None
        if uid in files:
            text = files[uid]
            _require(type(text) is str)
            content = b64decode(text, validate=True)
            _require(b64encode(content).decode("ascii") == text)
        readings = {cutoff: content}
    else:
        declared_at = kit._instant(item["checked_at"])
        _require(declared_at <= cutoff)
        declared = _iso(declared_at)
        readings = history[uid]
    latest = max(readings, default=None)
    measures = {when: _measure(value) for when, value in readings.items()}
    last_match = max((when for when, result in measures.items() if result == expected), default=None)
    actual = measures.get(latest)
    if latest is None:
        availability, integrity = "unknown", "unchecked"
    elif actual is None:
        availability = "missing" if storage == "inline" else "unavailable"
        integrity = "unchecked"
    else:
        availability = "available"
        integrity = "match" if actual == expected else "mismatch"
    row = Row(uid, item["version"], item["essential"], storage, availability, integrity,
              *expected, *(actual or (None, None)), item.get("reference"), declared,
              _iso(latest), _iso(last_match))
    return row, readings.get(latest) if integrity == "match" else None


def _pending(row):
    if row.integrity == "match":
        return None
    if row.omission == "excluded" and not row.essential:
        return None
    if row.omission:
        return {"excluded": "seek_public_alternative", "not_authorized": "review_permission",
                "missing": "locate_source", "not_supplied": "request_source"}[row.omission]
    if row.integrity == "mismatch":
        return "clarify_mismatch"
    return {"unknown": "check_external", "unavailable": "retry_external",
            "missing": "recover_file"}[row.availability]


def checked_inputs(raw: bytes, *, expected_target, confirmed_sha256, as_of, observations=()
                   ) -> tuple[Receipt, dict[str, bytes]]:
    """Conservar el manifiesto confirmado y calcular la huella del sobre exacto.

    Se rechazan un destino o confirmación ajenos, un sobre mal formado y los
    archivos adicionales. Las ausencias y discrepancias de bytes válidos se
    informan por separado sin reconstruir ni modificar el inventario.
    """
    try:
        cutoff = _utc(as_of)
        _require(type(raw) is bytes and type(expected_target) is dict)
        packet = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                            parse_float=_invalid_number, parse_constant=_invalid_number)
        kit._fields(packet, "manifest manifest_sha256 files")
        manifest, files = packet["manifest"], packet["files"]
        canonical = kit.encode(manifest)
        sha = kit.digest(canonical)
        _require(packet["manifest_sha256"] == sha)
        if type(confirmed_sha256) is not str or confirmed_sha256 != sha:
            raise PermissionError("Falta la confirmación independiente de este manifiesto")
        external = _validate(manifest, files)
        if kit.encode(manifest["document"]["target"]) != kit.encode(expected_target):
            raise PermissionError("La versión recibida no corresponde al destino esperado")
        history = _history(observations, external, sha, cutoff)
        rows, checked = [], {}
        for item in manifest["inventory"]:
            row, contents = _inspect_item(item, files, history, cutoff)
            rows.append(row)
            if contents is not None:
                checked[row.artifact_id] = contents
        rows.extend(Row(item.get("artifact_id"), item.get("version"), item["essential"],
                        "omitted", "omitted", "unchecked", omission=item["reason"])
                    for item in manifest["omissions"])
        pending = tuple(Pending(row.artifact_id, row.essential, action)
                        for row in rows if (action := _pending(row)))
        return Receipt(canonical, sha, kit.digest(raw), _iso(cutoff), tuple(rows), pending), checked
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
        raise ValueError("Sobre, inventario u observación no válidos") from None


def inspect_packet(raw: bytes, *, expected_target, confirmed_sha256, as_of, observations=()) -> Receipt:
    """Emitir el comprobante sin incluir el contenido de los archivos."""
    receipt, _ = checked_inputs(raw, expected_target=expected_target, confirmed_sha256=confirmed_sha256,
                                as_of=as_of, observations=observations)
    return receipt
