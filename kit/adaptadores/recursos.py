"""Recursos MCP de ensayo por stdio en Linux. Una petición a la vez."""

import base64
import json
import os
from pathlib import Path
import select
import stat
import subprocess
import sys
import time

VERSION = "2025-11-25"
MAX_RESOURCE = 1 << 20
MAX_MAP = 16 << 20
MAX_REPLY = 2 << 20
TIMEOUT = 5.0
INFO = {"name": "La Horda", "version": "0.1.0"}


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Campo duplicado")
    return data


def _decode(blob):
    if not isinstance(blob, str) or len(blob) > 4 * ((MAX_RESOURCE + 2) // 3):
        raise ValueError("Recurso no válido")
    data = base64.b64decode(blob, validate=True)
    if len(data) > MAX_RESOURCE:
        raise ValueError("Recurso demasiado grande")
    return data


def _uri(value):
    return (isinstance(value, str) and 0 < len(value) <= 2048
            and value.isascii() and value.isprintable() and " " not in value)


def _load():
    fd = os.open("resources.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Se requiere un archivo normal")
        raw = source.read(MAX_MAP + 1)
    if len(raw) > MAX_MAP:
        raise ValueError("Mapa demasiado grande")
    resources = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(resources, dict) or len(resources) > 256:
        raise ValueError("Mapa no válido")
    for uri, blob in resources.items():
        if not _uri(uri):
            raise ValueError("URI no válida")
        _decode(blob)
    return resources


def _line(message):
    return json.dumps(message, separators=(",", ":")).encode("utf-8") + b"\n"


def _error(code, message):
    return {"error": {"code": code, "message": message}}


def _request(req, resources, stage):
    if (not isinstance(req, dict) or req.get("jsonrpc") != "2.0"
            or not isinstance(req.get("method"), str)):
        return stage, _error(-32600, "Solicitud no válida")
    method = req["method"]
    params = req.get("params", {})
    if "id" not in req:
        if stage == method == "notifications/initialized" and isinstance(params, dict):
            stage = "ready"
        return stage, None
    if type(req["id"]) not in (str, int):
        return stage, _error(-32600, "Identificador no válido")
    if not isinstance(params, dict):
        return stage, _error(-32602, "Parámetros no válidos")
    if method == "ping":
        return stage, {"result": {}}
    if method == stage == "initialize":
        info = params.get("clientInfo")
        if (not isinstance(params.get("protocolVersion"), str)
                or not isinstance(params.get("capabilities"), dict)
                or not isinstance(info, dict)
                or not all(isinstance(info.get(k), str) for k in ("name", "version"))):
            return stage, _error(-32602, "Inicialización no válida")
        result = {"protocolVersion": VERSION, "serverInfo": INFO,
                  "capabilities": {"resources": {}}}
        return "notifications/initialized", {"result": result}
    if stage != "ready":
        return stage, _error(-32600, "Inicialización pendiente")
    if method == "resources/list":
        items = [{"uri": uri, "name": f"Recurso {i}"} for i, uri in enumerate(resources, 1)]
        return stage, {"result": {"resources": items}}
    if method == "resources/read":
        uri = params.get("uri")
        if not _uri(uri):
            return stage, _error(-32602, "URI no válida")
        if uri not in resources:
            return stage, _error(-32002, "Recurso no disponible")
        return stage, {"result": {"contents": [{"uri": uri, "blob": resources[uri]}]}}
    return stage, _error(-32601, "Método no disponible")


def _serve():
    # Solo se abre el mapa al inicio. Cada URI es una clave literal.
    resources = _load()
    stage = "initialize"
    while raw := sys.stdin.buffer.readline(8193):
        if len(raw) > 8192 or not raw.endswith(b"\n"):
            return
        request_id = None
        try:
            req = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        except (ValueError, RecursionError):
            reply = _error(-32700, "JSON no válido")
        else:
            stage, reply = _request(req, resources, stage)
            if reply is None:
                continue
            if isinstance(req, dict) and type(req.get("id")) in (str, int):
                request_id = req["id"]
        sys.stdout.buffer.write(_line({"jsonrpc": "2.0", "id": request_id, **reply}))
        sys.stdout.buffer.flush()


def _wait(stream, event, deadline):
    poll = select.poll()
    poll.register(stream, event)
    remaining = deadline - time.monotonic()
    if remaining <= 0 or not poll.poll(remaining * 1000):
        raise TimeoutError("El servicio MCP excedió el plazo")


class ResourceClient:
    def __init__(self, folder: Path):
        self.folder = folder
        self._proc = None
        self._seq = 0

    def __enter__(self):
        if self._proc is not None:
            raise RuntimeError("El cliente ya está conectado")
        self._proc = subprocess.Popen(
            [sys.executable, "-I", "-S", "-B", str(Path(__file__).resolve()), "--stdio"],
            cwd=self.folder, env={}, close_fds=True, bufsize=0,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        try:
            os.set_blocking(self._proc.stdin.fileno(), False)
            result = self._call("initialize", {"protocolVersion": VERSION,
                                               "clientInfo": INFO, "capabilities": {}})
            caps = result.get("capabilities")
            if (result.get("protocolVersion") != VERSION or not isinstance(caps, dict)
                    or not isinstance(caps.get("resources"), dict)):
                raise OSError("Servicio MCP incompatible")
            self._call("notifications/initialized", notify=True)
            return self
        except BaseException:
            self.close()
            raise

    def _call(self, method, params=None, *, notify=False):
        proc = self._proc
        if proc is None:
            raise RuntimeError("El cliente MCP está cerrado")
        message = {"jsonrpc": "2.0", "method": method}
        if not notify:
            self._seq += 1
            message["id"] = self._seq
        if params is not None:
            message["params"] = params
        deadline = time.monotonic() + TIMEOUT
        data = _line(message)
        while data:
            _wait(proc.stdin, select.POLLOUT, deadline)
            data = data[os.write(proc.stdin.fileno(), data):]
        if notify:
            return
        raw = bytearray()
        while not raw.endswith(b"\n"):
            _wait(proc.stdout, select.POLLIN, deadline)
            chunk = os.read(proc.stdout.fileno(), 65536)
            if not chunk or len(raw) + len(chunk) > MAX_REPLY:
                raise OSError("Canal MCP interrumpido o respuesta excesiva")
            raw.extend(chunk)
        reply = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        if (not isinstance(reply, dict) or reply.get("jsonrpc") != "2.0"
                or type(reply.get("id")) is not int or reply["id"] != self._seq
                or ("result" in reply) == ("error" in reply)):
            raise OSError("Respuesta MCP no válida")
        if "error" in reply:
            error = reply["error"]
            if isinstance(error, dict) and error.get("code") == -32002:
                raise FileNotFoundError("Recurso MCP no disponible")
            raise OSError("Solicitud MCP rechazada")
        if not isinstance(reply["result"], dict):
            raise OSError("Resultado MCP no válido")
        return reply["result"]

    def ping(self) -> None:
        if self._call("ping") != {}:
            raise OSError("Ping MCP no válido")

    def list(self) -> list[str]:
        return [item["uri"] for item in self._call("resources/list")["resources"]]

    def read(self, uri: str) -> bytes:
        if not _uri(uri):
            raise ValueError("URI no válida")
        items = self._call("resources/read", {"uri": uri}).get("contents")
        if (not isinstance(items, list) or len(items) != 1
                or not isinstance(items[0], dict) or items[0].get("uri") != uri):
            raise OSError("El recurso recibido no corresponde al solicitado")
        return _decode(items[0].get("blob"))

    def close(self):
        proc, self._proc = self._proc, None
        if proc is None:
            return
        proc.stdin.close()
        try:
            proc.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=1)
        finally:
            proc.stdout.close()

    def __exit__(self, *exc):
        self.close()


if __name__ == "__main__" and sys.argv[1:] == ["--stdio"]:
    _serve()
