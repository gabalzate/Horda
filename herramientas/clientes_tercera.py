"""Clientes de la tercera jornada. Solo se publican respuestas completas."""
import json
import os
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from herramientas import continuidad, gemini, jornada, qwen, ronda


MODELS = {"astra": "gpt-6.3-astra", "claude": "opus", "deepseek": ronda.DEEPSEEK, "qwen": qwen.MODEL}
NEON = "Gemini 4 Neon (High)"
TIMEOUT = {"astra": 3600, "claude": 1200, "deepseek": 900, "qwen": 900, "neon": 510}


class Retry(Exception):
    """Fallo recuperable, con diagnóstico sin contenido del cliente."""


def unavailable(role):
    if role == "neon":
        return ronda.unavailable("gemini")
    return ronda.unavailable("codex" if role == "astra" else role)


def command(role, prompt=""):
    if role == "neon":
        # Usar un solo archivo por turno y dejar margen para el límite de un argumento.
        if len(prompt.encode()) > 128000 or "\0" in prompt:
            raise jornada.Halt("Encargo demasiado grande o no válido para Neon")
        return ["agy", "--model", NEON, "--mode", "plan", "--sandbox", "--disable-slash-commands",
                "--settings", json.dumps({"permissions": {"deny": gemini.DENY}}),
                "--print-timeout", "8m", "--output-format", "json", "--print", prompt]
    if role == "astra":
        return [*jornada.command("codex", "")[:-1], "--model", MODELS[role],
                "-c", 'model_reasoning_effort="xhigh"', "-"]
    if role == "claude":
        return [*jornada.command(role, ""), "--model", MODELS[role]]
    if role == "deepseek":
        return jornada.command(role, MODELS[role])
    if role == "qwen":
        return ["opencode", "--standalone", "run", "--archived", "--format", "json",
                "--title", "La Horda · tercera jornada", "--model", MODELS[role]]
    raise jornada.Halt("Cliente desconocido")


def diagnostic(text, *, header=False):
    """Examinar solo el error del cliente, nunca publicar stderr ni el cuerpo de un error."""
    text = text.strip().lower()
    match = re.match if header else re.search
    if header:
        text = re.sub(r'^(?:(?:api )?error[: ]+)', '', text)
    if match(r'\b(401|402|403|unauthorized|authentication (failed|required)|not logged in|'
             r'(?:invalid|no|missing)[ _]api[ _]key|api key (?:missing|not found)|'
             r'please (?:log in|run /login)|access denied|login required|token expired|'
             r'auth(?:entication)?_error|not authenticated)\b', text):
        raise jornada.Halt("Revisa la autenticación y los permisos del cliente")
    if match(r'insufficient[ _](quota|balance|funds|credits)|quota[ _](?:(?:has been|is) )?(exceeded|exhausted)|'
             r'quota (?:will )?resets? (?:in|at) |exhausted (?:your |the )?quota|'
             r'quota limit|out of (credits|tokens)|credit balance|usage limit|billing|'
             r'you.ve (hit|reached).*limit|you have (hit|reached).*limit|'
             r'no credits|exceeded your current quota|cuota agotada|sin saldo|'
             r'no remaining (quota|credits)|exceeded.*usage cap|\b429 quota\b', text):
        raise jornada.Halt("Cuota o saldo agotado. Revisa el proveedor antes de reanudar")
    if match(r'unknown (option|model|argument)|unrecognized (option|argument)|unexpected argument|'
             r'model[_ ]not[_ ]found|unsupported model|model .*not (available|supported)|'
             r'configuration error|invalid configuration|invalid model|command not found', text):
        raise jornada.Halt("Revisa la configuración del cliente o del modelo")
    if match(r'\b429\b|rate[ _]limit|too many requests|temporarily throttled', text):
        raise Retry("Límite temporal del proveedor")
    if match(r'(?:request )?limit reached', text):
        raise jornada.Halt("Límite del proveedor alcanzado")


def check_text(text):
    if not isinstance(text, str) or not text.strip():
        raise Retry("Falta la entrega")
    if re.match(r'^(?:\[error\]|error(?:\s+[45]\d\d\b|:|$)|api error|http[/ ]|[45]\d\d\b|quota|'
                r'insufficient|'
                r'out of credits|you (?:are out|have (?:hit|reached))|you.ve (?:hit|reached)|'
                r'usage limit|rate[_ ]limit|connection (?:failed|reset)|stream disconnected|'
                r'invalid (?:configuration|model)|token expired|access denied|billing|request limit|'
                r'failed to connect|model not found|too many requests|authentication )', text.lstrip(), re.I):
        diagnostic(text[:1024])
        if continuidad.quota_error(text):
            raise jornada.Halt("Cuota del proveedor agotada")
        raise Retry("El cliente comunicó un error")
    diagnostic(text[:1024], header=True)


def decode(role, output, stderr, code):
    text = output.strip()
    usage = {}
    if code:
        diagnostic(stderr[-2048:] + "\n" + text[:512])
        if code in (126, 127):
            raise jornada.Halt("Ejecutable o dependencia del cliente no disponible")
        raise Retry(f"El cliente terminó con código {code}")
    if not text:
        diagnostic(stderr[-2048:])
        raise Retry("Respuesta vacía")
    check_text(text)
    try:
        if role == "neon":
            result = json.loads(text)
            if not isinstance(result, dict) or result.get("status") != "SUCCESS":
                diagnostic(text[:2048])
                raise Retry("Antigravity no completó la revisión")
            model = result.get("model")
            if isinstance(model, str) and model and "neon" not in model.lower():
                raise jornada.Halt("Antigravity comunicó otro modelo")
            text = result.get("response")
            counts = result.get("usage")
            if isinstance(counts, dict):
                usage = {k: n for k, n in counts.items()
                         if k.endswith("_tokens") and type(n) is int and n >= 0}
        elif role == "claude":
            result = json.loads(text)
            if not isinstance(result, dict):
                raise Retry("Respuesta de Claude incompleta")
            if result.get("is_error") or result.get("subtype") != "success":
                diagnostic(text[:2048])
                raise Retry("Claude no completó la revisión")
            models = result.get("modelUsage")
            if isinstance(models, dict) and models and not any("opus" in k.lower() for k in models):
                raise jornada.Halt("Claude no comunicó el uso de Opus")
            text = result.get("result")
            counts = result.get("usage")
            if isinstance(counts, dict):
                parts = [counts.get(k) for k in ("input_tokens", "output_tokens")]
                if all(type(p) is int and p >= 0 for p in parts):
                    usage = {"total_tokens": sum(parts)}
        elif role == "qwen":
            for line in text.splitlines():
                event = json.loads(line)
                if isinstance(event, dict) and (event.get("error") or event.get("type") == "error"):
                    diagnostic(line[:2048])
                    raise Retry("OpenCode comunicó un error")
            try:
                text, usage = qwen.parse(text)
            except jornada.Halt as error:
                if "modelo" in str(error) or "mezcló" in str(error):
                    raise
                raise Retry("OpenCode interrumpió la revisión") from None
    except json.JSONDecodeError:
        raise Retry("Respuesta JSON interrumpida") from None
    check_text(text)
    try:
        ronda.validate_answer(text)
    except jornada.Halt:
        diagnostic(text[:1024])
        raise jornada.Halt("Revisa el saldo y el acceso del proveedor") from None
    return text.strip(), usage


def invoke(role, prompt, descriptors, remaining, *, argv=None, directory=None, temp_root=None, timeout=None):
    """La orden y todos sus descendientes se detienen al cancelar o vencer."""
    if reason := unavailable(role):
        raise jornada.Halt(reason)
    with TemporaryDirectory(prefix="la-horda-cliente-", dir=temp_root) as work:
        env = qwen.environment(work) if role == "qwen" else None
        end = time.monotonic() + (timeout or TIMEOUT[role])
        remaining()
        cmd = [sys.executable, "-I", "-B", str(jornada.ROOT / "herramientas/guardia_tercera.py"),
               str(os.getpid()), *(argv or command(role, prompt))]
        proc = subprocess.Popen(cmd, start_new_session=True, pass_fds=descriptors,
                                cwd=directory or (None if role == "astra" else work), env=env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        payload = b"" if role == "neon" else prompt.encode()
        try:
            while True:
                delay = min(1, remaining(), end - time.monotonic())
                if delay <= 0:
                    raise Retry("Se agotó el tiempo de la llamada")
                try:
                    out, err = proc.communicate(payload, timeout=delay)
                    break
                except subprocess.TimeoutExpired:
                    payload = None
        except BaseException:
            jornada.terminate(proc)
            raise
        return decode(role, out.decode(errors="replace"), err.decode(errors="replace"), proc.returncode)
