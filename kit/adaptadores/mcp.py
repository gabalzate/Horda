"""Lectura pública de O01 desde el manual de La Horda por MCP local."""

import os
import subprocess
import sys

from kit.adaptadores.recursos import VERSION
from kit.adaptadores.respuestas import checked_outcome
from kit.adaptadores.tuberias import Pipes, decode, encode
from kit.nucleo.instalar import PROFILE, select_kit


def _rpc(pipe, sequence, method, params):
    pipe.send(dict(jsonrpc="2.0", id=sequence, method=method, params=params))
    frame = pipe.read()
    if (not isinstance(frame, dict) or frame.keys() != {"jsonrpc", "id", "result"}
            or frame["jsonrpc"] != "2.0" or type(frame["id"]) is not int or frame["id"] != sequence
            or not isinstance(frame["result"], dict)):
        raise OSError("Trama MCP inesperada")
    return frame["result"]


def _initialize(pipe, version):
    hello = _rpc(pipe, 1, "initialize", dict(protocolVersion=VERSION, capabilities={},
                                            clientInfo=dict(name="La Horda", version=version)))
    caps, info = hello.get("capabilities"), hello.get("serverInfo")
    if (hello.get("protocolVersion") != VERSION or not isinstance(caps, dict)
            or not isinstance(caps.get("tools"), dict) or not isinstance(info, dict)
            or info.get("name") != "La Horda" or not isinstance(info.get("version"), str)
            or not info["version"]):
        raise OSError("Anfitrión MCP incompatible")
    pipe.send(dict(jsonrpc="2.0", method="notifications/initialized"))


def _check_tools(listing, expected):
    tools = listing.get("tools")
    if not isinstance(tools, list) or len(tools) != len(expected) or "nextCursor" in listing:
        raise OSError("Lista de herramientas incompleta")
    fields = {"protocol_version", "catalog_version", "kit_version", "input"}
    properties = {k: {"type": "object" if k == "input" else "string"} for k in fields}
    received = {}
    for tool in tools:
        if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
            raise OSError("Herramienta MCP sin nombre")
        received[tool["name"]] = tool.get("description")
        schema = tool.get("inputSchema")
        if (not isinstance(schema, dict) or schema.get("type") != "object"
                or schema.get("properties") != properties or schema.get("additionalProperties") is not False
                or not isinstance(schema.get("required"), list) or len(schema["required"]) != len(fields)
                or any(k not in schema["required"] for k in fields)):
            raise OSError("Esquema de herramienta incompatible")
    if received != expected:
        raise OSError("Las herramientas difieren del catálogo firmado")
    return tuple(received)


def _outcome(reply):
    data = checked_outcome("explore", {"scope": "public"}, reply.get("structuredContent"))
    blocks = reply.get("content")
    if (reply.get("isError") is not ("error" in data)
            or not isinstance(blocks, list) or len(blocks) != 1 or not isinstance(blocks[0], dict)
            or blocks[0].get("type") != "text" or not isinstance(blocks[0].get("text"), str)):
        raise OSError("Contenido MCP incompleto")
    try:
        text = decode(blocks[0]["text"])
    except (ValueError, RecursionError):
        raise OSError("Texto MCP no válido") from None
    if encode(text) != encode(data):
        raise OSError("Contenido MCP incoherente")
    return data


def public_request(catalog):
    """Exigir la lectura pública en el catálogo verificado antes de abrir el proceso."""
    profile = select_kit(catalog, PROFILE)
    rows = catalog["operations"]
    public = rows[0]
    if (catalog["mcp"] != "lahorda_{op}" or public["id"] != "O01"
            or public["op"] != "explore" or public["access"] != "lectura pública"):
        raise ValueError("O01 debe ser la operación de lectura pública")
    expected = {"lahorda_" + row["op"]: row["label"] for row in rows}
    if len(expected) != len(rows):
        raise ValueError("Hay operaciones repetidas en el catálogo")
    envelope = dict(protocol_version=catalog["protocol_version"], catalog_version=catalog["catalog_version"],
                    kit_version=profile["kit_version"], input={"scope": "public"})
    return expected, envelope


def explore_pipe(pipe, expected, envelope):
    """Contrastar tools/list antes de O01 y devolver los nombres recibidos."""
    _initialize(pipe, envelope["kit_version"])
    names = _check_tools(_rpc(pipe, 2, "tools/list", {}), expected)
    reply = _rpc(pipe, 3, "tools/call", dict(name="lahorda_explore", arguments=envelope))
    pipe.finish()
    return names, _outcome(reply)


def explore(client, host_root):
    """Ejecutar el anfitrión elegido localmente, sin abrir una sesión científica."""
    expected, envelope = public_request(client.verified_catalog())
    # El manual y el catálogo nunca eligen la orden ni su directorio.
    with subprocess.Popen(
        [sys.executable, "-B", "-S", "-m", "servidor.agentes.ensayo"],
        cwd=host_root, env={"TMPDIR": os.environ["TMPDIR"]} if "TMPDIR" in os.environ else {},
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0, close_fds=True,
    ) as child:
        try:
            _, reply = explore_pipe(Pipes(child), expected, envelope)
            return reply
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=1)
