"""Revisión opcional con la cuenta local de OpenCode. Un único modelo de NaN."""
import json
import os
from pathlib import Path

from herramientas import jornada

NAME = "qwen4-35b-a3b"
MODEL = "nan/" + NAME
URL = "https://api.nan.builders/v1"
PACKAGE = "@ai-sdk/openai-compatible"


def configured():
    """Consultar únicamente la definición del proveedor, sin abrir el almacén de autenticación."""
    directory = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    try:
        provider = jornada.read_json(directory / "opencode/opencode.json")["provider"]["nan"]
        return (provider["npm"] == PACKAGE and provider["options"]["baseURL"].rstrip("/") == URL
                and isinstance(provider["models"][NAME], dict))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def environment(work):
    # Conservar el almacén de autenticación del cliente. No cargar plugins, MCP
    # ni modelos adicionales de la configuración de trabajo del participante.
    root = Path(work) / "config"
    directory = root / "opencode"
    directory.mkdir(parents=True, mode=0o700)
    model = {"name": "Qwen 4 35B-A3B", "limit": {"context": 262144, "output": 65536},
             "modalities": {"input": ["text", "image"], "output": ["text"]}}
    config = {
        "autoupdate": False, "automations": False, "snapshots": False, "share": "disabled", "model": MODEL,
        "provider": {"nan": {"npm": PACKAGE, "name": "NaN", "options": {"baseURL": URL},
                             "models": {NAME: model}}},
        "permissions": [{"action": "*", "resource": "*", "effect": "deny"}],
        "policies": [{"action": "provider.use", "resource": "*", "effect": "deny"},
                     {"action": "provider.use", "resource": "nan", "effect": "allow"},
                     {"action": "tool.use", "resource": "*", "effect": "deny"}],
    }
    for action in ("integration.connect", "integration.use", "mcp.use", "skill.use", "plugin.use", "websearch.use"):
        config["policies"].append({"action": action, "resource": "*", "effect": "deny"})
    # OpenCode comprueba la integración antes de ofrecer sus modelos al proveedor.
    # El ID simple cubre la configuración local y el sufijo identifica la cuenta guardada.
    for resource in ("nan", "nan#*"):
        config["policies"].append({"action": "integration.use", "resource": resource, "effect": "allow"})
    jornada.save(directory / "opencode.json", json.dumps(config))
    env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "TZ") if k in os.environ}
    data = os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local/share"))
    env.update(HOME=str(work), XDG_CONFIG_HOME=str(root), XDG_DATA_HOME=data,
               OPENCODE_DISABLE_PROJECT_CONFIG="1", OPENCODE_DISABLE_CLAUDE_CODE="1",
               OPENCODE_DISABLE_MODELS_FETCH="1", OPENCODE_DISABLE_AUTOUPDATE="1")
    return env


def parse(output):
    text = []
    counts = []
    started = finished = False
    session = message = None
    for line in output.splitlines():
        row = json.loads(line)
        if not isinstance(row, dict) or finished:
            raise jornada.Halt("Evento de OpenCode inválido")
        kind = row.get("type")
        part = row.get("part", {})
        if kind not in {"step_start", "step_finish", "text", "reasoning"} or not isinstance(part, dict):
            raise jornada.Halt("OpenCode no completó una revisión de lectura")
        if kind == "step_start":
            if started or text:
                raise jornada.Halt("Inicio duplicado de revisión")
            started = True
        elif not started:
            raise jornada.Halt("Falta el inicio de la revisión")
        for event in (row, part):
            session = session or event.get("sessionID")
            message = message or event.get("messageID")
            if event.get("sessionID", session) != session or event.get("messageID", message) != message:
                raise jornada.Halt("OpenCode mezcló sesiones o mensajes")
            if (event.get("modelID", NAME) not in (NAME, MODEL)
                    or event.get("providerID", "nan") != "nan" or event.get("model", MODEL) not in (MODEL, NAME)):
                raise jornada.Halt("El modelo comunicado por OpenCode no coincide con el elegido")
        if kind == "text":
            token = part.get("text", row.get("text"))
            if isinstance(token, str) and not part.get("synthetic"):
                text.append(token)
        if kind == "step_finish":
            if part.get("reason", row.get("reason")) != "stop":
                raise jornada.Halt("OpenCode interrumpió la revisión")
            finished = True
            tokens = part.get("tokens")
            if isinstance(tokens, dict) and type(tokens.get("total")) is int and tokens["total"] >= 0:
                counts.append(tokens["total"])
    answer = "\n".join(text).strip()
    if not answer or not finished:
        raise jornada.Halt("OpenCode no devolvió una revisión completa")
    return answer, {"total_tokens": sum(counts)} if counts else {}


def review(message, end, cutoff, work, descriptors):
    if not configured():
        raise jornada.Halt("Falta el modelo de NaN en OpenCode")
    argv = ["opencode", "--standalone", "run", "--archived", "--format", "json",
            "--title", "La Horda · revisión local", "--model", MODEL]
    reply = jornada.invoke("qwen", MODEL, message, end, cutoff, cwd=work, env=environment(work),
                           argv=argv, pass_fds=descriptors)
    return parse(reply)
