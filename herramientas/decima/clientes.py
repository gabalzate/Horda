"""La Horda · Preparación y lectura de los doce clientes de la décima jornada."""
import json
from pathlib import Path
import shutil

from herramientas import clientes8, jornada, qwen
from herramientas.clientes_tercera import Retry
from herramientas.novena.clientes import _events


LEAD = "astra-1"
CLAUDE = ("claude-kit", "claude-autonomia", "opus")
READERS = ("qwen4", "deepseek")
EDITORS = ("max-integridad", "deepseek-datos", "qwen4-max", "kimi")
NAN = EDITORS + READERS
REVIEWER = "astra-2"
INTEGRATOR = "astra-3"
ROLES = (LEAD, REVIEWER, INTEGRATOR, *CLAUDE, *NAN)

# Las dos colas de Pi reciben texto. Solo el supervisor materializa las propuestas.
_LOCAL = {LEAD: LEAD, REVIEWER: LEAD, INTEGRATOR: INTEGRATOR, **dict.fromkeys(CLAUDE, "opus"),
          "deepseek-datos": "deepseek", "deepseek": "deepseek"}
_OPEN = {"qwen4": qwen.MODEL, "qwen4-max": "nan/qwen4-max",
         "max-integridad": "nan/qwen4-max", "kimi": "nan/kimi-k3.1-pro"}
MODELS = {**{r: clientes8.MODELS[k] for r, k in _LOCAL.items()}, **_OPEN}
EXECUTABLES = {**{r: clientes8.EXECUTABLES[k] for r, k in _LOCAL.items()},
               **dict.fromkeys(_OPEN, "opencode")}


def source_limit(role):
    """Bytes UTF-8 de las fuentes. Independiente del coste y de la ventana del proveedor."""
    if role not in EDITORS:
        raise ValueError("La cola no edita por texto")
    return 150_000 if role in ("kimi", "deepseek-datos", "qwen4-max") else 115_000


def available(role: str) -> str:
    """Solo se comprueban programas y extensión local. La cuenta pertenece al cliente."""
    if role in _LOCAL:
        return clientes8.available(_LOCAL[role])
    if role in _OPEN:
        return "" if shutil.which("opencode") else "Falta opencode"
    return "Cola desconocida"


def prepare(role: str, prompt: str, work: Path, tmp: Path,
            files: tuple[str, ...]) -> tuple[list[str], dict[str, str], bytes]:
    if role in _LOCAL:
        argv, env, data = clientes8.prepare(_LOCAL[role], prompt, work, tmp, files)
        if role == INTEGRATOR:
            # Codex trabaja con el directorio de la propuesta como única raíz de escritura.
            from herramientas.decima import taller
            dest = jornada.ROOT / taller.BASE / role
            if (not files or work.resolve() != work or work.parent.parent != dest
                    or work.name != "copia" or not work.parent.name.startswith("U")
                    or any(not taller.safe_name(f) or not f.endswith(".py") or
                           (work/f).resolve() != work/f or not (work/f).is_file() for f in files)
                    or argv[argv.index("--sandbox")+1] != "workspace-write"):
                raise jornada.Halt("Astra 3 necesita un taller de integración aislado")
            argv[argv.index('model_reasoning_effort="xhigh"')] = 'model_reasoning_effort="high"'
        if role == REVIEWER:
            if files or any(work.iterdir()) or work.resolve() == jornada.ROOT:
                raise jornada.Halt("Astra 2 requiere un directorio vacío de lectura")
            mode = argv.index("--sandbox")+1
            if argv[mode] != "workspace-write":
                raise jornada.Halt("No se reconoce el perfil de lectura")
            argv[mode] = "read-only"
            argv[argv.index('model_reasoning_effort="xhigh"')] = 'model_reasoning_effort="medium"'
        return argv, env, data
    if role not in _OPEN:
        raise jornada.Halt("Cola desconocida")
    if not prompt.strip() or "\0" in prompt:
        raise jornada.Halt("Encargo vacío o no válido")
    if (not tmp.is_absolute() or tmp.resolve() != tmp or not tmp.is_dir() or any(tmp.iterdir())
            or not work.is_dir() or work.is_symlink() or work.resolve().is_relative_to(tmp)):
        raise jornada.Halt("Se requiere una copia de trabajo y un temporal vacío independiente")
    tmp.chmod(0o700)
    # Perfil exclusivo, sin herramientas, plugins, MCP ni configuración del proyecto.
    env = qwen.environment(tmp)
    model = _OPEN[role]
    if model != qwen.MODEL:
        path = tmp / "config/opencode/opencode.json"
        profile = jornada.read_json(path)
        profile["model"] = model
        name = model.split("/", 1)[1]
        profile["provider"]["nan"]["models"] = {name: {"name": name}}
        jornada.save(path, json.dumps(profile))
    env.update(XDG_STATE_HOME=str(tmp / "state"), XDG_CACHE_HOME=str(tmp / "cache"),
               TMPDIR=str(tmp), TEMP=str(tmp), TMP=str(tmp))
    args = ["opencode", "--standalone", "run", "--archived", "--format", "json",
            "--title", "La Horda · décima jornada · " + role, "--model", model]
    return args, env, prompt.encode("utf-8")


def parse(role: str, stdout: bytes, stderr: bytes, returncode: int) -> tuple[str, dict]:
    if role in _LOCAL:
        return clientes8.parse(_LOCAL[role], stdout, stderr, returncode)
    if role not in _OPEN:
        raise jornada.Halt("Cola desconocida")
    text = stdout.decode(errors="replace").strip()
    if returncode or not text:
        clientes8._diagnose(stderr[-8192:].decode(errors="replace") + "\n" + text[:4096])
        if returncode in (126, 127):
            raise jornada.Halt("Ejecutable o dependencia del cliente no disponible")
        raise Retry("El cliente terminó sin entrega")
    clientes8._check_plain(text)
    try:
        return _events(_OPEN[role], text)
    except json.JSONDecodeError:
        raise Retry("Respuesta JSON interrumpida") from None
