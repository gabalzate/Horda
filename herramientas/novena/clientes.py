"""La Horda · Preparación y lectura de los once clientes de la novena jornada."""
import json
from pathlib import Path
import shutil

from herramientas import clientes8, jornada, qwen
from herramientas.clientes_tercera import Retry


LEAD = "astra-1"
CLAUDE = ("claude-kit", "claude-autonomia", "opus")
READERS = ("qwen4", "deepseek")
EDITORS = ("max-integridad", "deepseek-datos", "qwen4-max", "glm54")
NAN = EDITORS + READERS
REVIEWER = "astra-2"
ROLES = (LEAD, REVIEWER, *CLAUDE, *NAN)

# Las dos colas de Pi reciben texto. Solo el supervisor materializa las propuestas.
_LOCAL = {LEAD: LEAD, REVIEWER: LEAD, **dict.fromkeys(CLAUDE, "opus"),
          "deepseek-datos": "deepseek", "deepseek": "deepseek"}
_OPEN = {"qwen4": qwen.MODEL, "qwen4-max": "nan/qwen4-max",
         "max-integridad": "nan/qwen4-max", "glm54": "nan/glm5.4"}
MODELS = {**{r: clientes8.MODELS[k] for r, k in _LOCAL.items()}, **_OPEN}
EXECUTABLES = {**{r: clientes8.EXECUTABLES[k] for r, k in _LOCAL.items()},
               **dict.fromkeys(_OPEN, "opencode")}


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
            "--title", "La Horda · novena jornada · " + role, "--model", model]
    return args, env, prompt.encode("utf-8")


def _usage(tokens):
    """Priorizar el total declarado. Si falta, usar solo entrada y salida completas."""
    if not isinstance(tokens, dict):
        return {}
    total = tokens.get("total")
    if type(total) is int and total >= 0:
        return {"total_tokens": total}
    counts = (tokens.get("input"), tokens.get("output"))
    if total is None and all(type(n) is int and n >= 0 for n in counts):
        return {"input_tokens": counts[0], "output_tokens": counts[1],
                "total_tokens": sum(counts)}
    return {}


def _events(model: str, text: str) -> tuple[str, dict]:
    """Se valida toda identidad declarada, incluso cuando solo aparece en part."""
    valid = (model, model.split("/", 1)[1])
    ids, parts, usage = {}, [], {}
    started = finished = False
    for line in text.splitlines():
        row = json.loads(line)
        if not isinstance(row, dict) or finished:
            raise Retry("Secuencia incompleta de OpenCode")
        kind, part = row.get("type"), row.get("part", {})
        if row.get("error") or kind == "error":
            clientes8._diagnose(line)
            raise Retry("OpenCode comunicó un error")
        if not isinstance(part, dict):
            raise Retry("Evento incompleto de OpenCode")
        for item in (row, part):
            for key in ("sessionID", "messageID"):
                if key in item and ids.setdefault(key, item[key]) != item[key]:
                    raise jornada.Halt("OpenCode mezcló sesiones o mensajes")
            if (item.get("providerID", "nan") != "nan" or item.get("modelID", model) not in valid
                    or item.get("model", model) not in valid):
                raise jornada.Halt("OpenCode comunicó un modelo distinto al de la cola")
        if kind == "step_start" and not started:
            started = True
        elif not started or kind == "step_start":
            raise Retry("Inicio inválido de OpenCode")
        elif kind == "text":
            value = part.get("text", row.get("text"))
            if isinstance(value, str) and not part.get("synthetic"):
                parts.append(value)
        elif kind == "step_finish":
            if part.get("reason", row.get("reason")) != "stop":
                raise Retry("OpenCode interrumpió la respuesta")
            finished = True
            usage = _usage(part.get("tokens", row.get("tokens")))
        elif kind != "reasoning":
            raise jornada.Halt("OpenCode salió del modo de texto")
    answer = "\n".join(parts).strip()
    if not finished or not answer:
        raise Retry("OpenCode no completó la respuesta")
    clientes8._check_plain(answer)
    return answer, usage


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
