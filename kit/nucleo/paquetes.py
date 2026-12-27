"""T032. Preparar una versión de evidencia en el equipo, sin publicar ni ejecutar archivos."""
from base64 import b64encode
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit


VERSION = "la-horda.evidence/1"
PUBLIC_ROLES = frozenset({"plan", "input", "document", "method", "result", "figure", "table"})
EXCLUDED = frozenset({"conversation", "credential", "log", "unrelated"})
OMISSIONS = frozenset({"excluded", "not_authorized", "missing", "not_supplied"})


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def digest(data):
    return sha256(data).hexdigest()


def _require(allowed):
    if not allowed:
        raise ValueError("Revisa los campos y las referencias del paquete de evidencia")


def _fields(value, keys):
    _require(type(value) is dict and value.keys() == set(keys.split()))


def _text(value):
    _require(type(value) is str and value.strip() and "\0" not in value)


def _identifier(value):
    _require(type(value) is str and re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}", value))


def _hash(value):
    _require(type(value) is str and re.fullmatch("[a-f0-9]{64}", value))


def _instant(value):
    _text(value)
    dt = datetime.fromisoformat(value)
    _require(dt.utcoffset() is not None)
    return dt


def _origin(origin):
    _require(origin in ("observed", "declared", "unavailable"))


def validate_document(document):
    """Los textos de este formulario se revisan para publicación, incluidos los motivos."""
    _fields(document, "target plan inputs method run incidents claims")
    target = document["target"]
    _fields(target, "project_id question_id event_id contribution_id version previous_sha256")
    for key in ("project_id", "question_id", "event_id", "contribution_id"):
        _identifier(target[key])
    version = target["version"]
    _require(type(version) is int and 0 < version < 2**31)
    if version == 1:
        _require(target["previous_sha256"] is None)
    else:
        _hash(target["previous_sha256"])

    plan = document["plan"]
    _fields(plan, "question hypothesis criterion deadline registered_at provenance")
    _origin(plan["provenance"])
    for name in ("question", "hypothesis", "criterion"):
        _text(plan[name])
    if plan["deadline"] is not None:
        _instant(plan["deadline"])
    if plan["registered_at"] is not None:
        _instant(plan["registered_at"])
        if plan["deadline"] is not None:
            _require(_instant(plan["registered_at"]) <= _instant(plan["deadline"]))
    _require(type(document["inputs"]) is list)
    for item in document["inputs"]:
        _fields(item, "artifact_id reference units version provenance")
        _identifier(item["artifact_id"])
        _origin(item["provenance"])
        for key in ("reference", "units", "version"):
            _text(item[key])

    method = document["method"]
    _fields(method, "description parameters environment code_version provenance")
    _origin(method["provenance"])
    for key in ("description", "parameters", "environment"):
        _text(method[key])
    if method["code_version"] is not None:
        _text(method["code_version"])

    run = document["run"]
    _fields(run, "origin project experiment run_id started_at finished_at status attempts analysis history")
    for key in ("project", "experiment", "run_id", "origin"):
        if run[key] is not None:
            _text(run[key])
    _require(run["status"] in ("completed", "failed", "cancelled", "lost", "documentary"))
    _require(run["analysis"] in ("planned", "exploratory", "documentary"))
    _require((run["analysis"] == "documentary") == (run["status"] == "documentary"))
    _require(run["attempts"] is None or type(run["attempts"]) is int and run["attempts"] >= 1)
    _origin(run["history"])
    started, finished = (_instant(run[k]) if run[k] is not None else None
                         for k in ("started_at", "finished_at"))
    _require(not started or not finished or started <= finished)
    if run["analysis"] == "planned":
        _require(started and plan["registered_at"] and _instant(plan["registered_at"]) <= started)

    _require(type(document["incidents"]) is list)
    for item in document["incidents"]:
        _fields(item, "kind reason effect")
        _require(item["kind"] in ("failed_attempt", "negative_result", "exclusion", "plan_change",
                                  "infrastructure", "missing_history", "limitation"))
        _text(item["reason"])
        _text(item["effect"])
    _require(type(document["claims"]) is list)
    seen = set()
    for claim in document["claims"]:
        _fields(claim, "claim_id kind artifact_id locator value unit operation rounding")
        for key in ("claim_id", "artifact_id"):
            _identifier(claim[key])
        _require(claim["claim_id"] not in seen and claim["kind"] in ("number", "passage"))
        seen.add(claim["claim_id"])
        for key in ("locator", "value", "unit", "operation", "rounding"):
            _text(claim[key])


@dataclass(frozen=True)
class External:
    """Referencia pública estable. La preparación nunca intenta descargar el contenido."""
    url: str
    size: int
    sha256: str
    checked_at: str

    def record(self):
        _hash(self.sha256)
        _instant(self.checked_at)
        # La recepción conserva microsegundos. No admitir fracciones que se truncarían.
        _require(re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
            r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})", self.checked_at))
        _require(type(self.size) is int and self.size >= 0)
        _text(self.url)
        link = urlsplit(self.url)
        _require(link.scheme == "https" and link.hostname and not link.query and not link.fragment
                 and link.username is None and link.password is None and link.port != 0
                 and not link.netloc.endswith(":")
                 and not any(c.isspace() for c in self.url))
        return dict(reference=self.url, checked_at=self.checked_at, size=self.size, sha256=self.sha256)


@dataclass(frozen=True)
class Artifact:
    """El anfitrión elige los bytes, el nombre público y la categoría. No se aceptan rutas."""
    artifact_id: str
    role: str
    version: str
    label: str
    origin: str
    essential: bool
    content: bytes | External | None
    absent: str = "missing"

    def record(self):
        _identifier(self.artifact_id)
        _identifier(self.label)
        _text(self.version)
        _require(self.role in PUBLIC_ROLES and type(self.essential) is bool)
        _origin(self.origin)
        row = dict(artifact_id=self.artifact_id, role=self.role, version=self.version,
                   label=self.label, origin=self.origin, essential=self.essential)
        if type(self.content) is bytes:
            return dict(row, storage="inline", size=len(self.content), sha256=digest(self.content))
        if type(self.content) is External:
            return dict(row, storage="external", **self.content.record())
        raise ValueError("Se necesitan bytes o una referencia externa aprobada")


def approval(target, artifact):
    """Vincular la selección explícita a un destino, versión, nombre, función y contenido."""
    return digest(encode(dict(target=target, file=artifact.record())))


def validate_source_ids(ids):
    """Una cita usa identificadores públicos, nunca ubicaciones locales ni URL."""
    for uid in ids:
        _identifier(uid)


def validate_source_reference(ref):
    """Proyección privada de O09. Solo admite identificadores opacos, versión y huellas."""
    _fields(ref, "project_id question_id event_id source_id version sha256 manifest_sha256")
    validate_source_ids(ref[key] for key in ("project_id", "question_id", "event_id", "source_id", "version"))
    _hash(ref["sha256"])
    _hash(ref["manifest_sha256"])


@dataclass(frozen=True)
class Preview:
    manifest: bytes
    files: tuple[tuple[str, bytes], ...]

    @property
    def sha256(self):
        return digest(self.manifest)

    def _confirmed(self, confirmed_sha256):
        if confirmed_sha256 != self.sha256:
            raise PermissionError("Se requiere la confirmación de esta versión exacta")
        return json.loads(self.manifest)

    def source_reference(self, source_id, *, confirmed_sha256):
        """Citar una entrada aprobada sin liberar el sobre, los originales ni las URL.

        En el ensayo el identificador del artefacto es el de la fuente pública.
        La mera mención en inputs u omissions no concede permiso para citarla.
        """
        _identifier(source_id)
        metadata = self._confirmed(confirmed_sha256)
        document = metadata["document"]
        item = next((row for row in metadata["inventory"] if row["artifact_id"] == source_id), None)
        if not item or not any(row["artifact_id"] == source_id and row["version"] == item["version"]
                               for row in document["inputs"]):
            raise PermissionError("Falta una entrada autorizada para esta fuente")
        target = document["target"]
        ref = dict(project_id=target["project_id"], question_id=target["question_id"],
                   event_id=target["event_id"], source_id=source_id, version=item["version"],
                   sha256=item["sha256"], manifest_sha256=self.sha256)
        validate_source_reference(ref)
        return ref

    def release(self, *, confirmed_sha256):
        """El anfitrión debe presentar el inventario antes de confirmar su huella."""
        metadata = self._confirmed(confirmed_sha256)
        expected = {row["artifact_id"]: row for row in metadata["inventory"] if row["storage"] == "inline"}
        _require(len(expected) == len(self.files) == len(dict(self.files)))
        files = {}
        for uid, content in self.files:
            _require(uid in expected and expected[uid]["sha256"] == digest(content)
                     and expected[uid]["size"] == len(content))
            files[uid] = b64encode(content).decode("ascii")
        return encode(dict(manifest=metadata, manifest_sha256=self.sha256, files=files))


def prepare(document, artifacts, *, approved=frozenset()):
    """Seleccionar por permiso externo al documento. Nunca recorrer el directorio del agente."""
    document = deepcopy(document)
    validate_document(document)
    _require(type(approved) is frozenset)
    for key in approved:
        _hash(key)
    versions, inventory, omissions, files = {}, [], [], []
    for item in artifacts:
        _require(type(item) is Artifact and type(item.essential) is bool)
        # No conservar ni nombres, ni identificadores, ni huellas de categorías privadas.
        if item.role in EXCLUDED:
            omissions.append(dict(reason="excluded", essential=item.essential))
            continue
        _require(item.role in PUBLIC_ROLES)
        _identifier(item.artifact_id)
        _text(item.version)
        _require(item.artifact_id not in versions)
        versions[item.artifact_id] = item.version
        public = dict(artifact_id=item.artifact_id, version=item.version, essential=item.essential)
        if item.content is None:
            _require(item.absent in ("missing", "not_supplied"))
            omissions.append(dict(public, reason=item.absent))
        elif approval(document["target"], item) not in approved:
            omissions.append(dict(public, reason="not_authorized"))
        else:
            inventory.append(item.record())
            if type(item.content) is bytes:
                files.append((item.artifact_id, item.content))

    for reference in document["inputs"]:
        _require(versions.get(reference["artifact_id"]) == reference["version"])
    for claim in document["claims"]:
        _require(claim["artifact_id"] in versions)
    inventory.sort(key=lambda row: row["artifact_id"])
    omissions.sort(key=encode)
    manifest = dict(format=VERSION, document=document, inventory=inventory, omissions=omissions)
    return Preview(encode(manifest), tuple(sorted(files)))
