"""La Horda · Clientes de la octava jornada. El supervisor es dueño de los procesos."""
import json
import os
from pathlib import Path
import re
import shutil

from herramientas import clientes_tercera as clients, cuarta, jornada, qwen


ASTRA = tuple(f"astra-{i}" for i in range(1, 6))
QWEN = {"qwen4": qwen.MODEL, "qwen4-max": "nan/qwen4-max"}
MODELS = {**dict.fromkeys(ASTRA, clients.MODELS["astra"]), "opus": "opus",
          "deepseek": clients.MODELS["deepseek"], **QWEN}
EXECUTABLES = {**dict.fromkeys(ASTRA, "codex"), "opus": "claude",
               "deepseek": "pi", **dict.fromkeys(QWEN, "opencode")}


def available(role: str) -> str:
    """Comprobación local de ejecutables y de la extensión de Pi."""
    if role not in EXECUTABLES:
        return "Cola desconocida"
    if not shutil.which(EXECUTABLES[role]):
        return "Falta " + EXECUTABLES[role]
    if role == "deepseek" and not jornada.pi_extension().is_file():
        return "Falta la extensión de NaN en Pi"
    return ""


def _opencode(role, tmp):
    # El perfil temporal mantiene las prohibiciones y permite un único modelo.
    # El cliente conserva su propio almacén de acceso y sesiones archivadas.
    env = qwen.environment(tmp)
    model = QWEN[role]
    if role == "qwen4-max":
        config = tmp / "config/opencode/opencode.json"
        data = jornada.read_json(config)
        data["model"] = model
        data["provider"]["nan"]["models"] = {"qwen4-max": {"name": "Qwen 4 Max"}}
        jornada.save(config, json.dumps(data))
    env.update(XDG_STATE_HOME=str(tmp / "state"), XDG_CACHE_HOME=str(tmp / "cache"))
    argv = ["opencode", "--standalone", "run", "--archived", "--format", "json",
            "--title", "La Horda · octava jornada · " + role, "--model", model]
    return argv, env


def _opus(work, files):
    # El taller se compara de nuevo tras la entrega, antes de admitir el parche.
    if not files or len(set(files)) != len(files) or work.resolve() == jornada.ROOT:
        raise jornada.Halt("Falta una copia aislada de Opus con archivos asignados")
    allowed = set()
    for name in files:
        path = Path(name)
        if (path.is_absolute() or ".." in path.parts or str(path) != name
                or not name.isprintable() or not path.parts):
            raise jornada.Halt("Ruta de Opus no válida")
        allowed.add(work / path)
    parents = {parent for path in allowed for parent in path.parents}
    for path in work.rglob("*"):
        if path.is_symlink() or not (path in parents and path.is_dir() or
                                     path in allowed and path.is_file() and path.stat().st_nlink == 1):
            raise jornada.Halt("Archivo inesperado en la copia de Opus")
    if not all(path.is_file() for path in allowed):
        raise jornada.Halt("Falta un archivo asignado a Opus")
    return ("Limita Read, Edit y Write a estos archivos existentes en tu taller. "
            "Sin archivos nuevos, consola, red ni otras herramientas.\n" + "\n".join(files) + "\n\n")


def prepare(role: str, prompt: str, work: Path, tmp: Path,
            files: tuple[str, ...]) -> tuple[list[str], dict[str, str], bytes]:
    """Preparar sin lanzar. El directorio de trabajo y el temporal son del supervisor."""
    if role not in MODELS:
        raise jornada.Halt("Cola desconocida")
    if not prompt.strip() or "\0" in prompt:
        raise jornada.Halt("Encargo vacío o no válido")
    if (not tmp.is_absolute() or tmp.resolve() != tmp or not tmp.is_dir() or any(tmp.iterdir())
            or not work.is_dir() or work.is_symlink() or work.resolve().is_relative_to(tmp)):
        raise jornada.Halt("Se requiere una copia de trabajo y un temporal vacío independiente")
    tmp.chmod(0o700)
    if role in QWEN:
        argv, env = _opencode(role, tmp)
    else:
        keys = ["PATH", "LANG", "LC_ALL", "TZ", "HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME"]
        if role in ASTRA:
            keys.append("CODEX_HOME")
            argv = clients.command("astra")
        elif role == "opus":
            keys.append("CLAUDE_CONFIG_DIR")
            prompt = _opus(work, files) + prompt
            argv = cuarta.opus_command()
        else:
            keys.append("PI_CODING_AGENT_DIR")
            argv = clients.command("deepseek")
        env = {k: os.environ[k] for k in keys if k in os.environ}
    env.update(TMPDIR=str(tmp), TEMP=str(tmp), TMP=str(tmp))
    return argv, env, prompt.encode("utf-8")


# Solo se interpretan diagnósticos del cliente, nunca el contenido de un informe correcto.
_QUOTA = re.compile(
    r"\b(?:402|insufficient (?:quota|balance|funds|credits)|individual quota|"
    r"(?:quota|usage limit)(?: has been| is)? (?:exhausted|exceeded|reached|depleted|resets?|will reset)|"
    r"(?:reached|exceeded|exhausted|hit) (?:your |the )?(?:individual |weekly |daily )?(?:quota|usage limit)|"
    r"cuota (?:agotada|excedida)|sin saldo|credit balance|no remaining credits)\b", re.I)
_LOCAL = re.compile(
    r"\b(?:permission denied|operation not permitted|read.only file system|no space left on device|"
    r"disk quota exceeded|sandbox (?:initialization |setup )?(?:error|denied|failed|failure)|"
    r"failed to (?:initialize|set up|create|enter|start) (?:the )?sandbox|sandbox\(landlockrestrict|"
    r"permission prompts? (?:disabled|denied)|bwrap|eacces|eperm|enospc|erofs)\b", re.I)
_ERROR_START = re.compile(
    r"^(?:(?:api )?error[: ]+|\[error\]|(?:http )?[45]\d\d\b|quota|individual quota|"
    r"you(?: have|'ve)? (?:hit|reached|exceeded|exhausted)|your quota|permission denied|"
    r"operation not permitted|read.only file system|sandbox (?:initialization |setup )?(?:error|denied|failed)|"
    r"failed to .*sandbox|bwrap:|no space left on device|sandbox\(landlockrestrict)", re.I)


def _check_plain(text):
    if _ERROR_START.match(text) or _LOCAL.match(text) or _QUOTA.match(text):
        _diagnose(text[:4096])
    clients.check_text(text)


def _diagnose(detail):
    # No devolver stderr, el cuerpo de respuesta ni los argumentos a los registros.
    normalized = re.sub(r"[_-]", " ", detail)
    if _LOCAL.search(normalized):
        raise jornada.Halt("El entorno local bloqueó la ejecución. Revisa permisos, sandbox y espacio")
    if _QUOTA.search(normalized):
        raise jornada.Halt("Cuota o saldo agotado. Revisa el proveedor antes de reanudar")
    clients.diagnostic(detail)


def _open_answer(role, text):
    selected = QWEN[role]
    valid = (selected, selected.split("/", 1)[1])
    ids, usage, parts = {}, {}, []
    started = finished = False
    for line in text.splitlines():
        row = json.loads(line)
        if not isinstance(row, dict):
            raise clients.Retry("Evento incompleto de OpenCode")
        if row.get("error") or row.get("type") == "error":
            _diagnose(line)
            raise clients.Retry("OpenCode comunicó un error")
        kind, part = row.get("type"), row.get("part", {})
        if not isinstance(part, dict) or finished:
            raise clients.Retry("Secuencia incompleta de OpenCode")
        for item in (row, part):
            for key in ("sessionID", "messageID"):
                if key in item and ids.setdefault(key, item[key]) != item[key]:
                    raise jornada.Halt("OpenCode mezcló sesiones o mensajes")
            if (item.get("providerID", "nan") != "nan" or item.get("modelID", selected) not in valid
                    or item.get("model", selected) not in valid):
                raise jornada.Halt("OpenCode comunicó un modelo distinto al de la cola")
        if kind == "step_start" and not started:
            started = True
        elif not started or kind == "step_start":
            raise clients.Retry("Inicio inválido de OpenCode")
        elif kind == "text":
            token = part.get("text", row.get("text"))
            if isinstance(token, str) and not part.get("synthetic"):
                parts.append(token)
        elif kind == "step_finish":
            if part.get("reason", row.get("reason")) != "stop":
                raise clients.Retry("OpenCode interrumpió la revisión")
            finished = True
            tokens = part.get("tokens")
            if isinstance(tokens, dict) and type(tokens.get("total")) is int and tokens["total"] >= 0:
                usage["total_tokens"] = tokens["total"]
        elif kind != "reasoning":
            raise jornada.Halt("OpenCode salió del modo de revisión de texto")
    answer = "\n".join(parts).strip()
    if not finished or not answer:
        raise clients.Retry("OpenCode no completó la revisión")
    return answer, usage


def parse(role: str, stdout: bytes, stderr: bytes, returncode: int) -> tuple[str, dict]:
    """Una entrega completa del cliente seleccionado o una incidencia sin datos privados."""
    if role not in MODELS:
        raise jornada.Halt("Cola desconocida")
    text = stdout.decode(errors="replace").strip()
    if returncode or not text:
        _diagnose(stderr[-8192:].decode(errors="replace") + "\n" + text[:4096])
        if returncode in (126, 127):
            raise jornada.Halt("Ejecutable o dependencia del cliente no disponible")
        raise clients.Retry("El cliente terminó sin entrega")
    if role in QWEN or role == "opus":
        _check_plain(text)
    try:
        if role in QWEN:
            answer, usage = _open_answer(role, text)
        elif role == "opus":
            result = json.loads(text)
            if not isinstance(result, dict):
                raise clients.Retry("Respuesta incompleta de Opus")
            if result.get("permission_denials"):
                raise jornada.Halt("El taller de Opus comunicó una denegación de permisos")
            if result.get("is_error") or result.get("subtype") != "success":
                _diagnose(text[:8192])
                raise clients.Retry("Opus no completó la entrega")
            answer, usage = clients.decode("claude", text, "", 0)
        else:
            answer, usage = text, {}
        _check_plain(answer)
        return answer, usage
    except json.JSONDecodeError:
        raise clients.Retry("Respuesta JSON interrumpida") from None
