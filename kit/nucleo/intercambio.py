"""T031. El cliente REST interno y MCP no usan puertos. El bucle HTTP es explícito."""

import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from kit.adaptadores.respuestas import checked_outcome
from kit.adaptadores.rest import LoopbackRest
from kit.adaptadores.tuberias import Pipes as _Pipes, encode
from kit.nucleo import instalar


def _program(root, trust, envelope):
    programs = root / "programa"
    marker = root / ".la-horda"
    current = programs / "vigente"
    if (marker.is_symlink() or not marker.is_file()
            or marker.read_text() != "La Horda · instalación de ensayo 1\n"
            or not programs.is_dir() or current.is_symlink() or not current.is_file()):
        raise ValueError("Instalación de ensayo no válida")
    instalar.private(programs)
    digest = current.read_text().strip()
    if not re.fullmatch("[0-9a-f]{64}", digest) or not (programs / digest).is_dir():
        raise ValueError("Referencia de programa no válida")
    if digest in instalar._failures(programs):
        raise ValueError("Reversión pendiente del adaptador")
    profile = instalar._verified_previous(programs, digest, trust)
    # La edición del kit se verifica localmente. Un desacuerdo de protocolo
    # o catálogo lo notifica el mismo servicio en ambas vías (O01-version).
    if (profile["kit_id"] != "universal"
            or (profile["environment"], profile["environment_version"]) != instalar.PROFILE
            or profile["protocol_version"] != instalar.PROTOCOL
            or profile["kit_version"] != envelope["kit_version"]):
        raise ValueError("La versión solicitada no corresponde al programa instalado")
    return programs / digest


def _rest_request(pipe, path):
    request = pipe.read()
    if (type(request) is not dict or request.keys() != {"method", "path", "body"}
            or request["method"] != "POST" or request["path"] != path):
        raise ValueError("La petición REST no coincide con el encargo")
    return request


def exchange(root, trust, transport, op, envelope, dispatch, *, rest=None,
             disconnect_after_request=False, pipes=_Pipes, popen=subprocess.Popen):
    """Una petición por proceso. El corte opcional impide devolver la respuesta a la consola."""
    if (transport not in ("rest", "rest-loopback", "mcp")
            or type(disconnect_after_request) is not bool
            or type(op) is not str or not re.fullmatch("[a-z_]+", op)
            or type(envelope) is not dict or type(envelope.get("input")) is not dict
            or envelope.keys() != {"protocol_version", "kit_version", "catalog_version", "input"}):
        raise ValueError("Destino o petición de ensayo no válidos")
    if transport == "rest" and not callable(rest):
        raise ValueError("Falta el adaptador REST interno")
    loopback = transport == "rest-loopback"
    if loopback != isinstance(dispatch, LoopbackRest):
        raise ValueError("El transporte REST de bucle local requiere su propio cliente")
    if op == "collaborate" and envelope["input"].get("kind") == "round_proposal":
        from kit.nucleo.propuestas import round_request
        envelope = dict(envelope, input=round_request(envelope["input"]))
    request = encode(envelope)
    envelope = json.loads(request)
    expected = None

    def once(name, body):
        nonlocal expected
        if expected is not None or name != op or encode(body) != request:
            raise ValueError("Solicitud repetida o diferente de la autorizada")
        result = dispatch(name, body)
        try:
            expected = encode(result)
        except (TypeError, ValueError, RecursionError):
            raise OSError("Respuesta de operación no representable") from None
        if disconnect_after_request:
            pipe.disconnect()
        return result

    root = Path(root).absolute()
    if not root.is_dir():
        raise ValueError("Falta la instalación")
    fd = os.open(instalar.private(root), os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        program = _program(root, trust, envelope)
        if loopback and program.name != dispatch.package_sha256:
            raise ValueError("El programa instalado no corresponde al catálogo del cliente REST")
        adapter = "rest" if loopback else transport
        with popen(
            [sys.executable, "-ISB", str(program / "consola.py"), "--operar", adapter],
            cwd=program, env={}, close_fds=True, bufsize=0, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ) as child:
            try:
                pipe = pipes(child)
                pipe.send(dict(op=op, envelope=envelope))
                if loopback:
                    frame = _rest_request(pipe, dispatch.path(op))
                    pipe.send(dict(status=200, body=once(op, frame["body"])))
                elif transport == "rest":
                    rest(pipe, op, once)
                else:
                    from servidor.agentes.transportes import serve_mcp

                    # initialize, notifications/initialized, tools/list, tools/call.
                    serve_mcp(once, (pipe.line() for _ in range(4)), pipe)
                frame = pipe.read()
                pipe.finish()
                if (not isinstance(frame, dict) or frame.keys() != {"outcome"}
                        or expected != encode(frame["outcome"])):
                    raise OSError("El adaptador no confirmó el resultado recibido")
                return checked_outcome(op, envelope["input"], frame["outcome"])
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=1)
    finally:
        os.close(fd)
