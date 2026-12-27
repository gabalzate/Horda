"""Adaptador de referencia instalado. La clave y las autorizaciones quedan en el anfitrión."""

import json
from pathlib import Path
import sys


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from recursos import ResourceClient

    with ResourceClient(Path(sys.argv[1])) as service:
        service.ping()
        constitution = json.loads(service.read(sys.argv[2]))
    technology = {
        "environment": "Python", "environment_version": sys.version.split()[0],
        "platform": sys.platform, "source": "environment", "model": None,
        "model_version": None, "instructions_version": None, "tools": ["MCP stdio"],
    }
    print(json.dumps({"connection": "mcp-stdio", "technology": technology,
                      "constitution": constitution}, ensure_ascii=False))


def _send(message):
    sys.stdout.buffer.write(json.dumps(message, allow_nan=False).encode() + b"\n")
    sys.stdout.buffer.flush()


def _read():
    line = sys.stdin.buffer.readline(2**21 + 1)
    if len(line) > 2**21 or not line.endswith(b"\n"):
        raise ValueError("Intercambio interrumpido o excesivo")
    return json.loads(line)


def _rpc(sequence, method, params):
    _send(dict(jsonrpc="2.0", id=sequence, method=method, params=params))
    reply = _read()
    if (reply.get("jsonrpc") != "2.0" or type(reply.get("id")) is not int
            or reply["id"] != sequence or "error" in reply or type(reply.get("result")) is not dict):
        raise ValueError("Respuesta MCP inválida")
    return reply["result"]


def _mcp(op, envelope):
    version = "2025-11-25"
    info = dict(name="La Horda", version=envelope["kit_version"])
    hello = _rpc(1, "initialize", dict(protocolVersion=version, capabilities={}, clientInfo=info))
    if hello["protocolVersion"] != version or "tools" not in hello["capabilities"]:
        raise ValueError("Servidor MCP incompatible")
    _send(dict(jsonrpc="2.0", method="notifications/initialized"))
    tool = "lahorda_" + op
    if sum(item["name"] == tool for item in _rpc(2, "tools/list", {})["tools"]) != 1:
        raise ValueError("Herramienta MCP no disponible")
    result = _rpc(3, "tools/call", dict(name=tool, arguments=envelope))
    data = result["structuredContent"]
    block, = result["content"]
    if (block.get("type") != "text" or json.loads(block["text"]) != data
            or result["isError"] is not ("error" in data)):
        raise ValueError("Resultado MCP incoherente")
    return data


def _operation(transport):
    request = _read()
    op, envelope = request["op"], request["envelope"]
    if transport == "mcp":
        reply = _mcp(op, envelope)
    elif transport == "rest":
        _send(dict(method="POST", path="/api/v1/" + op, body=envelope))
        response = _read()
        if response["status"] != 200:
            raise ValueError("Respuesta HTTP inválida")
        reply = response["body"]
    else:
        raise ValueError("Transporte desconocido")
    _send(dict(outcome=reply))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--operar":
        _operation(sys.argv[2])
    else:
        main()
