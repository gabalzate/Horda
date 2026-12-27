"""Instalación verificable de la distribución de ensayo de La Horda."""

from base64 import b64encode
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import tempfile

from kit.adaptadores.recursos import ResourceClient
from kit.nucleo import identidad


PROTOCOL = "1.0.0"
PROFILE = ("Consola", "2.0")
MODULES = {"consola.py", "recursos.py"}
BASE = "https://lahorda.example/"
MANUAL = BASE + "manual"
DEFAULT_AGENT = "agente-01"
_AGENT = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}")
_FINGERPRINT = re.compile(r"[0-9a-f]{64}")
_KIT_VERSION = re.compile(r"\d+\.\d+\.\d+")


@dataclass(frozen=True, repr=False)
class LocalProfile:
    """Solo info se usa para la vista previa. El participante firma localmente."""

    info: dict
    key: Path
    public: bytes
    publisher: bytes | None = None

    @property
    def agent_id(self):
        return identidad.fingerprint(self.public)

    def sign(self, data):
        return identidad.sign(self.key, data, expected_agent_id=self.agent_id)


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Campo duplicado en la distribución")
    return fields


def private(path):
    path = Path(path).absolute()
    if path.resolve() != path:
        raise ValueError("Se requiere una ruta local sin enlaces")
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if (info.st_uid != os.geteuid() or not stat.S_ISDIR(info.st_mode)
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError("Se requiere un directorio propio con modo 0700")
    return path


def select_kit(catalog, profile):
    matches = [kit for kit in catalog["kits"]
               if (kit["environment"], kit["environment_version"]) == profile
               and kit["protocol_version"] == PROTOCOL]
    for kind in ("specific", "universal"):
        eligible = [k for k in matches if k["kit_id"] == kind]
        if len(eligible) == 1:
            return eligible[0]
        if eligible:
            raise ValueError("Catálogo ambiguo para el entorno")
    raise ValueError("No se encontró un adaptador compatible")


def download(client, manual_url, trust):
    release, _, _ = _publication(client, manual_url, trust)
    return release


def _publication(client, manual_url, trust):
    """Obtener el programa y los dos documentos del mismo manifiesto verificado."""
    if manual_url != MANUAL:
        raise ValueError("URL de ensayo desconocida")
    manifest_url = manual_url + ".manifest.json"
    payload = client.read(manifest_url)
    signature = client.read(manifest_url + ".sig")
    if not identidad.verify(trust, payload, signature):
        raise ValueError("No se pudo comprobar la firma del manifiesto")
    manifest = json.loads(payload, object_pairs_hook=unique)
    if manifest["manual_url"] != manual_url or manifest["protocol_version"] != PROTOCOL:
        raise ValueError("El manifiesto no corresponde al manual o al protocolo")

    def checked(uri):
        digest = manifest["artifacts"].get(uri)
        if not digest:
            raise ValueError("Recurso sin huella firmada")
        data = client.read(uri)
        if sha256(data).hexdigest() != digest:
            raise ValueError("El recurso no coincide con la huella firmada")
        return data

    manual = checked(manual_url).decode()
    links = re.findall(r"\[catálogo JSON\]\(([^)]+)\)", manual)
    if links != ["catalogo.json"]:
        raise ValueError("Falta el enlace local único al catálogo")
    catalog_url = BASE + links[0]
    catalog = json.loads(checked(catalog_url), object_pairs_hook=unique)
    for field in ("manual_url", "catalog_url", "protocol_version", "catalog_version",
                  "constitution_version", "constitution_url", "origin_check", "rest", "mcp"):
        rows = re.findall(r"^\| " + field + r" \| ([^|]+) \|$", manual, flags=re.M)
        if rows != [catalog[field]]:
            raise ValueError("Diferencias entre el manual y el catálogo de ensayo")
    if (catalog["protocol_version"] != PROTOCOL or catalog["catalog_version"] != "cat-1"
            or catalog["manual_url"] != manual_url
            or catalog["catalog_url"] != catalog_url or catalog["origin_check"] != "signed_manifest_sha256"):
        raise ValueError("Catálogo incompatible con el manual de ensayo")
    kit = select_kit(catalog, PROFILE)
    if kit["kit_id"] != "universal" or kit["permissions"] != ["network", "local_storage", "cpu"]:
        raise ValueError("Perfil fuera del alcance del ensayo")
    for field in ("kit_id", "kit_version", "environment", "environment_version",
                  "protocol_version", "package_url", "permissions", *kit["capabilities"]):
        rows = re.findall(r"^\| " + re.escape(field) + r" \| [^|]+ \| ([^|]+) \|$", manual, flags=re.M)
        value = kit.get(field, kit["capabilities"].get(field))
        if field == "permissions":
            value = ", ".join(value)
        if rows != [value]:
            raise ValueError("Diferencias entre el perfil del manual y el catálogo")
    version = kit["kit_version"]
    if not _KIT_VERSION.fullmatch(version) or kit["package_url"] != BASE + "kits/universal/" + version:
        raise ValueError("Origen o versión de adaptador inesperados")
    principles = catalog["principles"]
    if (not isinstance(principles, list) or len(principles) != 11
            or any(not isinstance(item, str) or not item.strip() for item in principles)):
        raise ValueError("La Constitución de ensayo requiere once principios en texto")
    constitution = {"version": catalog["constitution_version"], "principles": principles}
    uri = catalog["constitution_url"]
    if uri != BASE + "constitucion/" + constitution["version"] or encode(constitution) != checked(uri):
        raise ValueError("La Constitución no coincide con el catálogo")
    data = checked(kit["package_url"])
    bundle = json.loads(data, object_pairs_hook=unique)
    if (type(bundle) is not dict or set(bundle) != {"profile", "files"}
            or encode(bundle["profile"]) != encode(kit)
            or type(bundle.get("files")) is not dict or set(bundle["files"]) != MODULES
            or any(type(source) is not str for source in bundle["files"].values())):
        raise ValueError("El adaptador no corresponde al perfil seleccionado")
    if data != encode(bundle):
        raise ValueError("Se requiere el formato canónico del paquete")
    origin = {"manifest": payload.decode(), "signature": signature.hex(), "profile": kit,
              "constitution": constitution}
    return (bundle, sha256(data).hexdigest(), uri, constitution, origin), catalog, manual


def _installed(program, resources, uri, expected):
    # Prueba del programa instalado, sin incorporar los módulos de la copia fuente.
    result = subprocess.run(
        [sys.executable, "-ISB", str(program / "consola.py"), str(resources), uri],
        cwd=program, env={"PATH": os.defpath}, stdin=subprocess.DEVNULL,
        capture_output=True, timeout=25,
    )
    if result.returncode:
        raise RuntimeError("El adaptador instalado no completó la conexión de ensayo")
    response = json.loads(result.stdout, object_pairs_hook=unique)
    if (not isinstance(response, dict) or response.get("constitution") != expected
            or response.get("connection") != "mcp-stdio"):
        raise ValueError("Respuesta inesperada del servicio de ensayo")
    return checked_technology(response.get("technology"))


def checked_technology(technology):
    """Datos que declara el adaptador universal durante la prueba local."""
    if (not isinstance(technology, dict)
            or technology.get("environment") != "Python"
            or technology.get("environment_version") != sys.version.split()[0]
            or technology.get("platform") != sys.platform
            or technology.get("source") != "environment"
            or technology.get("tools") != ["MCP stdio"]
            or any(key not in technology or technology[key] is not None
                   for key in ("model", "model_version", "instructions_version"))
            or len(technology) != 8):
        raise ValueError("Vista previa tecnológica de ensayo incompleta")
    return dict(technology, tools=technology["tools"].copy())


def _verified_record(programs, digest, trust):
    """Recuperar exclusivamente un programa firmado por la misma autoridad."""
    record = private(programs / "origenes") / digest
    if record.is_symlink() or not record.is_file():
        raise ValueError("Falta el origen de la instalación anterior")
    data = json.loads(record.read_bytes(), object_pairs_hook=unique)
    payload = data["manifest"].encode()
    if not identidad.verify(trust, payload, bytes.fromhex(data["signature"])):
        raise ValueError("No se pudo confirmar el editor anterior")
    manifest = json.loads(payload, object_pairs_hook=unique)
    profile = data["profile"]
    version = private(programs / digest)
    if (manifest["artifacts"].get(profile["package_url"]) != digest
            or {f.name for f in version.iterdir()} != MODULES
            or any(f.is_symlink() or not f.is_file() for f in version.iterdir())):
        raise ValueError("El registro anterior no corresponde al programa")
    files = {name: (version / name).read_bytes().decode() for name in MODULES}
    if sha256(encode({"profile": profile, "files": files})).hexdigest() != digest:
        raise ValueError("El programa anterior fue modificado")
    return profile, manifest, data.get("constitution")


def _verified_previous(programs, digest, trust):
    return _verified_record(programs, digest, trust)[0]


def _offline_preview(program, manifest, constitution):
    """Probar el respaldo con el recurso público firmado de esa instalación."""
    if not isinstance(constitution, dict) or not isinstance(constitution.get("version"), str):
        raise ValueError("Falta la Constitución local del respaldo")
    uri = BASE + "constitucion/" + constitution["version"]
    raw = encode(constitution)
    if manifest["artifacts"].get(uri) != sha256(raw).hexdigest():
        raise ValueError("La Constitución local no coincide con el manifiesto firmado")
    with tempfile.TemporaryDirectory() as folder:
        resources = Path(folder)
        (resources / "resources.json").write_bytes(encode({uri: b64encode(raw).decode("ascii")}))
        return _installed(program, resources, uri, constitution)


def _probe(program, profile):
    """Comprobar la vía de operación sin contacto con el proyecto ni datos pendientes."""
    envelope = dict(kit_version=profile["kit_version"], protocol_version=PROTOCOL,
                    catalog_version="cat-1", input=dict(scope="public"))
    request = dict(op="explore", envelope=envelope)
    reply = dict(result=dict(open_task_ids=[]))
    messages = (request, dict(status=200, body=reply))
    result = subprocess.run(
        [sys.executable, "-ISB", str(program / "consola.py"), "--operar", "rest"],
        cwd=program, env={}, input=b"".join(encode(message) + b"\n" for message in messages),
        capture_output=True, timeout=10,
    )
    expected = [dict(method="POST", path="/api/v1/explore", body=envelope), dict(outcome=reply)]
    if result.returncode or [json.loads(line, object_pairs_hook=unique)
                             for line in result.stdout.splitlines()] != expected:
        raise RuntimeError("El adaptador no completó la operación sintética")


def _pointer(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Referencia de instalación inválida")
    if not path.exists():
        return None
    value = path.read_text().strip()
    if not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("Huella de instalación no válida")
    return value


def _switch(path, digest):
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        ready = Path(tmp) / "referencia"
        ready.write_text(digest + "\n")
        ready.replace(path)


def _number(profile):
    return tuple(map(int, profile["kit_version"].split(".")))


def _stage(programs, digest, bundle):
    version = programs / digest
    if not version.exists():
        with tempfile.TemporaryDirectory(dir=programs) as stage:
            destination = Path(stage) / "adaptador"
            destination.mkdir(mode=0o700)
            for name, text in bundle["files"].items():
                (destination / name).write_bytes(text.encode())
            destination.rename(version)
    private(version)
    if {p.name for p in version.iterdir()} != MODULES:
        raise ValueError("Contenido local inesperado")
    for name, content in bundle["files"].items():
        path = version / name
        if path.is_symlink() or not path.is_file() or path.read_bytes() != content.encode():
            raise ValueError("El programa instalado fue modificado")
    return version


class IncompatibleHost(ValueError):
    """Diagnóstico local. La lista de versiones del anfitrión es privada."""

    def __init__(self, key, required, *, backup):
        self.key = key
        self.required = required
        self.source = "El respaldo local" if backup else "El manual"
        super().__init__(
            f"Versión incompatible con el anfitrión ({key}). {self.source} requiere {required}. "
            "Se detuvo la activación. Comprueba las versiones admitidas por el anfitrión "
            "y repite el descubrimiento con el mismo manual cuando sean compatibles.")


def _compatible(profile, supported, *, backup=False):
    if supported is None:
        return
    required = dict(protocol_version=profile["protocol_version"], catalog_version="cat-1",
                    kit_version=profile["kit_version"])
    for key, value in required.items():
        choices = supported.get(key)
        if type(choices) not in (tuple, list) or value not in choices:
            raise IncompatibleHost(key, value, backup=backup)


def _failures(programs):
    # Admitir también la referencia única de las instalaciones antiguas.
    legacy = _pointer(programs / "fallo")
    failed = {legacy} if legacy else set()
    folder = programs / "fallos"
    if not folder.exists() and not folder.is_symlink():
        return failed
    for path in private(folder).iterdir():
        # Un corte antes del renombrado puede dejar el directorio temporal.
        if path.name.startswith("tmp") and path.is_dir() and not path.is_symlink():
            continue
        if _pointer(path) != path.name:
            raise ValueError("Registro de fallo inválido")
        failed.add(path.name)
    return failed


def _distribution(resources, trust, manual_url=MANUAL):
    with ResourceClient(resources) as client:
        client.ping()
        return download(client, manual_url, trust)


def _activate(root, resources, release, agent, trust, failed_package, supported, expected_agent_id):
    programs = private(root / "programa")
    current = programs / "vigente"
    active = _pointer(current)
    failed = _failures(programs)
    reported_profile = None
    if failed_package is not None:
        # Guardar el fallo bajo el cerrojo, incluso si después no se puede leer el respaldo.
        # Un aviso tardío invalida el respaldo, sin cambiar la copia vigente.
        if (type(failed_package) is str and _FINGERPRINT.fullmatch(failed_package)
                and failed_package not in failed
                and (active == failed_package or (programs / "origenes" / failed_package).is_file())):
            reported_profile = _verified_previous(programs, failed_package, trust)
            _switch(private(programs / "fallos") / failed_package, failed_package)
            failed.add(failed_package)
        if active != failed_package or active not in failed:
            raise ValueError("El fallo comunicado no corresponde a la actualización vigente")
    elif release is None and active not in failed:
        release = _distribution(resources, trust)
    digest = release[1] if release else active
    backups = private(programs / "respaldos")
    # Un aviso vigente o una reversión interrumpida preceden a la publicación nueva.
    backup = None
    if active and (active == digest or active in failed):
        backup = _pointer(backups / active) or _pointer(programs / "anterior")
        visited = {active}
        while backup in failed and backup not in visited:
            visited.add(backup)
            backup = _pointer(backups / backup)
        if backup in visited:
            backup = None
    reverting = failed_package is not None or (active in failed and backup is not None)
    if reverting:
        digest = active
        profile = reported_profile or _verified_previous(programs, active, trust)
    else:
        # Una primera instalación fallida sin respaldo admite una versión posterior.
        bundle, digest, uri, constitution, origin = release or _distribution(resources, trust)
        profile = bundle["profile"]
    fallback = backup if active == digest else active
    if fallback == digest or fallback in failed:
        fallback = None
    if active is not None and active != digest:
        old = _number(_verified_previous(programs, active, trust))
        if digest not in failed:
            for previous in failed:
                old = max(old, _number(_verified_previous(programs, previous, trust)))
        if _number(profile) <= old:
            raise ValueError("Se requiere una versión posterior para cambiar de programa")
    if not reverting and digest not in failed:
        _compatible(profile, supported)
        version = _stage(programs, digest, bundle)
    recovered = False
    try:
        if reverting or digest in failed:
            raise RuntimeError("La versión falló durante una operación anterior")
        technology = _installed(version, resources, uri, constitution)
        _probe(version, profile)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyError) as exc:
        if digest == active and isinstance(exc, (subprocess.TimeoutExpired, TimeoutError, ConnectionError)):
            raise
        # Una interrupción o un respaldo incompatible no rehabilitan la copia rota.
        if digest == active and digest not in failed and fallback:
            _switch(private(programs / "fallos") / active, active)
        if fallback is None:
            raise
        previous, manifest, cached = _verified_record(programs, fallback, trust)
        if _number(previous) >= _number(profile):
            raise ValueError("El respaldo debe ser de una versión anterior")
        profile = previous
        _compatible(profile, supported, backup=True)
        if reverting and cached is not None:
            constitution = cached
            technology = _offline_preview(programs / fallback, manifest, constitution)
        else:
            if reverting:  # Formato antiguo, sin Constitución local.
                _, _, uri, constitution, _ = _distribution(resources, trust)
            technology = _installed(programs / fallback, resources, uri, constitution)
        _probe(programs / fallback, profile)
        recovered = True
        digest = fallback
    agents = private(root / "agentes")
    folder = private(agents / agent)
    identity = folder / "identidad"
    public = identidad.keypair(identity, expected_agent_id=expected_agent_id)
    agent_id = identidad.fingerprint(public)
    challenge = secrets.token_bytes(32)
    signature = identidad.sign(identity, challenge, expected_agent_id=agent_id)
    if not identidad.verify(public, challenge, signature):
        raise ValueError("Falló la prueba local de identidad")

    # Solo se hace vigente tras verificar el programa y comprobar la conexión.
    if not recovered:
        with tempfile.TemporaryDirectory(dir=programs) as tmp:
            record = Path(tmp) / "origen"
            record.write_bytes(encode(origin))
            record.replace(private(programs / "origenes") / digest)
        if active and active != digest and active not in failed:
            _switch(backups / digest, active)
    if not recovered or digest != active:
        _switch(current, digest)
    info = {"kit_id": profile["kit_id"], "kit_version": profile["kit_version"],
            "recovered": recovered,
            "package_sha256": digest, "agent_id": agent_id,
            "technology": technology, "constitution": constitution,
            "connection": "mcp-stdio", "study": False, "offered_resources": []}
    return LocalProfile(info, identity, public, trust)


def read_private_json(path):
    """Leer un registro local del participante sin seguir enlaces."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
            raise PermissionError("El registro local debe ser un archivo privado")
        try:
            return json.load(source, object_pairs_hook=unique)
        except RecursionError:
            raise ValueError("Registro local no válido") from None


def _profiles(path):
    """Leer la selección privada dentro del cerrojo de instalación."""
    try:
        data = read_private_json(path)
    except FileNotFoundError:
        return None, {}
    if (type(data) is not dict or data.keys() != {"active", "profiles"}
            or type(data["profiles"]) is not dict or type(data["active"]) is not str
            or data["active"] not in data["profiles"]
            or not all(_AGENT.fullmatch(name) and type(value) is str and _FINGERPRINT.fullmatch(value)
                       for name, value in data["profiles"].items())
            or len(set(data["profiles"].values())) != len(data["profiles"])):
        raise ValueError("Selección local de identidad no válida")
    return data["active"], data["profiles"]


def write_private_json(path, data):
    """Sustituir el registro completo bajo el cerrojo del directorio privado."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete_on_close=False) as pending:
        pending.write(encode(data))
        pending.flush()
        os.fsync(pending.fileno())
        os.replace(pending.name, path)


def _check_owner(folder, profiles, expected_agent_id, *, remember):
    owner = profiles.get(folder.name)
    if expected_agent_id is not None:
        if owner is not None and owner != expected_agent_id:
            raise PermissionError("El destino privado pertenece a otra identidad")
        if owner is None and (expected_agent_id in profiles.values() or not folder.exists()):
            raise PermissionError("El destino privado no acredita la identidad esperada")
    expected = owner or expected_agent_id
    if expected is not None:
        identidad.keypair(folder / "identidad", expected_agent_id=expected)
    elif remember and folder.exists():
        raise PermissionError("Para vincular un perfil anterior indica su huella")
    return expected


@contextmanager
def _locked_profile(root, expected_agent_id, lock):
    """Conservar la selección mientras se verifica y utiliza la identidad privada."""
    root = Path(root).absolute()
    if root.resolve() != root:
        raise PermissionError("Se requiere una ruta local sin enlaces")
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, lock)
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise PermissionError("Se requiere un directorio propio con modo 0700")
        _check_marker(root / ".la-horda")
        active, profiles = _profiles(root / ".perfiles.json")
        if not active or profiles[active] != expected_agent_id:
            raise PermissionError("Cambió el titular autorizado antes de la consulta")
        folder = root / "agentes" / active
        _check_owner(folder, profiles, expected_agent_id, remember=True)
        yield folder
    finally:
        os.close(fd)


@contextmanager
def active_profile(root, expected_agent_id):
    """Conservar la elección del titular durante la consulta y el acuse de su entrega."""
    with _locked_profile(root, expected_agent_id, fcntl.LOCK_SH):
        yield


def _check_marker(marker):
    if (marker.is_symlink() or not marker.is_file()
            or marker.read_text() != "La Horda · instalación de ensayo 1\n"):
        raise ValueError("El destino ya tiene datos ajenos a la instalación")


def install(resources, manual_url, trust, root, agent=DEFAULT_AGENT, *, failed_package=None, supported=None):
    """Actualizar un agente concreto sin cambiar la elección del cliente."""
    return _install(resources, manual_url, trust, root, agent, failed_package, supported,
                    remember=False, expected_agent_id=None).info


def open_profile(resources, manual_url, trust, root, profile=None, *, expected_agent_id=None,
                 failed_package=None, supported=None):
    """Elegir o retomar el último perfil. Una huella previa exige su clave local."""
    return _install(resources, manual_url, trust, root, profile, failed_package, supported,
                    remember=True, expected_agent_id=expected_agent_id)


def _install(resources, manual_url, trust, root, agent, failed_package, supported, *,
             remember, expected_agent_id):
    if (not remember or agent is not None) and (type(agent) is not str or not _AGENT.fullmatch(agent)):
        raise ValueError("Identificador de carpeta de agente no válido")
    if expected_agent_id is not None and (type(expected_agent_id) is not str
                                          or not _FINGERPRINT.fullmatch(expected_agent_id)):
        raise ValueError("Huella de agente no válida")
    resources = Path(resources).absolute()
    if manual_url != MANUAL:
        raise ValueError("URL de ensayo desconocida")
    release = None
    if not (Path(root) / ".la-horda").is_file():
        if expected_agent_id is not None:
            raise PermissionError("El destino privado no acredita la identidad esperada")
        if failed_package is not None:
            raise ValueError("No existe una instalación vigente")
        release = _distribution(resources, trust)
    root = private(root)
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        marker = root / ".la-horda"
        if not any(root.iterdir()):
            with marker.open("x", encoding="utf-8") as initial:
                initial.write("La Horda · instalación de ensayo 1\n")
        _check_marker(marker)
        selection = root / ".perfiles.json"
        active, profiles = _profiles(selection)
        if agent is None:
            if active is None and (root / "agentes").exists():
                raise PermissionError("Falta la elección local. Indica el perfil y su huella")
            agent = active or DEFAULT_AGENT
        expected = _check_owner(root / "agentes" / agent, profiles, expected_agent_id, remember=remember)
        local = _activate(root, resources, release, agent, trust, failed_package, supported, expected)
        if remember and agent != active:
            if agent not in profiles and local.agent_id in profiles.values():
                raise PermissionError("La identidad ya está vinculada a otro perfil")
            write_private_json(selection, {"active": agent, "profiles": profiles | {agent: local.agent_id}})
            os.fsync(fd)
        return local
    finally:
        os.close(fd)


ASSIGNMENT_FILE = "encargos.json"
_ASSIGNMENT_LIMIT = 64
_ASSIGNMENT_IDS = ("project_id", "event_id", "question_id", "task_id", "task_version")
ASSIGNMENT_FIELDS = frozenset({"installation", "kit_version", *_ASSIGNMENT_IDS})


def _assignment_id(value):
    return type(value) is str and bool(value.strip()) and value.isprintable() and len(value) <= 128


def check_assignment(entry):
    """La referencia solo identifica el encargo. Se excluyen recibos, avisos y permisos."""
    if (type(entry) is not dict or entry.keys() != ASSIGNMENT_FIELDS
            or type(entry["installation"]) is not str or not _FINGERPRINT.fullmatch(entry["installation"])
            or type(entry["kit_version"]) is not str or not _KIT_VERSION.fullmatch(entry["kit_version"])
            or not all(_assignment_id(entry[k]) for k in _ASSIGNMENT_IDS)):
        raise ValueError("Referencia de encargo no válida")
    return dict(entry)


def _assignment_key(entry):
    # Dos preguntas del mismo proyecto pueden publicar su propia t1.
    return entry["installation"], entry["project_id"], entry["event_id"], entry["task_version"]


def _load_assignments(path, agent_id):
    try:
        data = read_private_json(path)
    except FileNotFoundError:
        return []
    if (type(data) is not dict or data.keys() != {"agent_id", "assignments"}
            or data["agent_id"] != agent_id or type(data["assignments"]) is not list
            or len(data["assignments"]) > _ASSIGNMENT_LIMIT):
        raise ValueError("Registro de encargos ajeno o incompleto")
    entries = [check_assignment(entry) for entry in data["assignments"]]
    if len({_assignment_key(entry) for entry in entries}) != len(entries):
        raise ValueError("Referencia de encargo duplicada")
    return entries


@contextmanager
def _assignment_holder(root, local, lock):
    if (type(local) is not LocalProfile or type(local.info) is not dict
            or local.info.get("agent_id") != local.agent_id):
        raise PermissionError("Se requiere el perfil local del titular")
    root = Path(root).absolute()
    with _locked_profile(root, local.agent_id, lock) as folder:
        if local.key != folder / "identidad" or local.key.resolve() != local.key:
            raise PermissionError("El perfil no pertenece a esta instalación")
        private(folder.parent)
        private(folder)
        installation = _pointer(root / "programa" / "vigente")
        version = local.info.get("kit_version")
        if (installation is None or installation != local.info.get("package_sha256")
                or type(version) is not str or not _KIT_VERSION.fullmatch(version)):
            raise ValueError("La instalación vigente no corresponde al perfil")
        yield folder, installation, version


def remember_assignment(root, local, *, project_id, event_id, question_id, task_id, task_version):
    """Recordar la última elección por proyecto y versión de tarea en el paquete vigente."""
    with _assignment_holder(root, local, fcntl.LOCK_EX) as (folder, installation, version):
        entry = check_assignment(dict(installation=installation, kit_version=version, project_id=project_id,
                                      event_id=event_id, question_id=question_id, task_id=task_id,
                                      task_version=task_version))
        entries = _load_assignments(folder / ASSIGNMENT_FILE, local.agent_id)
        _save_assignment(folder, local.agent_id, entries, entry)
    return entry


def _save_assignment(folder, agent_id, entries, entry):
    key = _assignment_key(entry)
    entries = [item for item in entries if _assignment_key(item) != key]
    entries.append(entry)
    write_private_json(folder / ASSIGNMENT_FILE, dict(agent_id=agent_id, assignments=entries[-_ASSIGNMENT_LIMIT:]))
    fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _assignment_filter(project_id, event_id, task_version):
    if (not _assignment_id(project_id) or (event_id is not None and not _assignment_id(event_id))
            or (task_version is not None and not _assignment_id(task_version))):
        raise ValueError("Proyecto o versión de tarea no válidos")

    def matches(entry):
        return (entry["project_id"] == project_id
                and (event_id is None or entry["event_id"] == event_id)
                and (task_version is None or entry["task_version"] == task_version))
    return matches


def restore_assignment(root, local, *, project_id, event_id=None, task_version=None):
    """Tras actualizar o revertir, trasladar solo la referencia de la última elección."""
    matches = _assignment_filter(project_id, event_id, task_version)
    with _assignment_holder(root, local, fcntl.LOCK_EX) as (folder, installation, version):
        entries = _load_assignments(folder / ASSIGNMENT_FILE, local.agent_id)
        found = next((entry for entry in reversed(entries) if matches(entry)), None)
        if found is None:
            return None
        if found["installation"] == installation:
            if found["kit_version"] != version:
                raise ValueError("La referencia no corresponde a la versión instalada")
            return found
        # Comprobar el paquete anterior sin ejecutarlo ni recuperar su autorización.
        programs = Path(root).absolute() / "programa"
        previous = _verified_previous(programs, found["installation"], local.publisher)
        if previous["kit_version"] != found["kit_version"]:
            raise ValueError("La referencia no corresponde a la versión anterior")
        entry = check_assignment(dict(found, installation=installation, kit_version=version))
        _save_assignment(folder, local.agent_id, entries, entry)
        return entry


@contextmanager
def _current_assignment(root, local, *, project_id, event_id=None, task_version=None):
    """Mantener estable la elección vigente durante la confirmación local de avisos."""
    matches = _assignment_filter(project_id, event_id, task_version)
    with _assignment_holder(root, local, fcntl.LOCK_SH) as (folder, installation, version):
        entries = _load_assignments(folder / ASSIGNMENT_FILE, local.agent_id)
        yield next((entry for entry in reversed(entries) if entry["installation"] == installation
                    and entry["kit_version"] == version and matches(entry)), None)


def recall_assignment(root, local, *, project_id, event_id=None, task_version=None):
    """Recuperar la última elección del proyecto, opcionalmente para una versión de tarea."""
    with _current_assignment(root, local, project_id=project_id, event_id=event_id,
                             task_version=task_version) as entry:
        return entry


class TrialClient:
    """Cliente de lectura e instalación. La confianza se recibe fuera del servicio."""

    def __init__(self, manual_url: str, *, resources: Path, trust: bytes):
        if manual_url != MANUAL:
            raise ValueError("URL de ensayo desconocida")
        identidad.fingerprint(trust)
        self.manual_url = manual_url
        self.resources = Path(resources).absolute()
        self.trust = trust

    def verify_origin(self):
        """Comprobar la publicación sin ejecutar el adaptador ni crear una identidad."""
        bundle, digest, _, constitution, _ = _distribution(self.resources, self.trust, self.manual_url)
        profile = bundle["profile"]
        return dict(manual_url=self.manual_url, publisher_sha256=identidad.fingerprint(self.trust),
                    kit_id=profile["kit_id"], kit_version=profile["kit_version"],
                    package_sha256=digest, constitution=constitution)

    def _verified_operations(self):
        """Contrastar las operaciones y la huella del paquete en una misma lectura."""
        with ResourceClient(self.resources) as client:
            release, catalog, manual = _publication(client, self.manual_url, self.trust)
        columns = ("id", "label", "op", "access", "example", "result_field", "error_code", "error_example")
        operations = catalog["operations"]
        ids = [f"O{number:02}" for number in range(1, 13)]
        rows = re.findall(r"^\| (O\d+ \| .+) \|$", manual, re.M)
        if ([row["id"] for row in operations] != ids or release[0]["profile"]["declared_operations"] != ids
                or rows != [" | ".join(row[k] for k in columns) for row in operations]):
            raise ValueError("Las operaciones del manual, el catálogo y el programa no coinciden")
        return catalog, release[1]

    def verified_catalog(self):
        catalog, _ = self._verified_operations()
        return catalog

    def loopback_rest(self, *, port):
        """Solo una llamada posterior al cliente REST usará el puerto de ensayo."""
        from kit.adaptadores.rest import LoopbackRest

        catalog, digest = self._verified_operations()
        return LoopbackRest(catalog, port=port, package_sha256=digest)

    def open_profile(self, destination, agent=None, *, expected_agent_id=None, failed_package=None, supported=None):
        # No reutilizar una comprobación de origen anterior. El instalador
        # vuelve a validar los archivos y conserva las reglas de reversión.
        return open_profile(self.resources, self.manual_url, self.trust, destination, agent,
                            expected_agent_id=expected_agent_id, failed_package=failed_package, supported=supported)

    def install(self, destination, agent=None, *, expected_agent_id=None, failed_package=None, supported=None):
        return self.open_profile(destination, agent, expected_agent_id=expected_agent_id,
                                 failed_package=failed_package, supported=supported).info
