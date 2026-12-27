"""T023. Adaptadores de ensayo de La Horda. El anfitrión vincula el actor a dispatch."""

from contextlib import redirect_stdout
import json
from pathlib import Path
import sys


VERSION = "2025-11-25"
CATALOG = Path(__file__).resolve().parents[2] / "docs/protocolo/catalogo.json"
SCHEMA = {
    "type": "object",
    "properties": {
        "protocol_version": {"type": "string"},
        "catalog_version": {"type": "string"},
        "kit_version": {"type": "string"},
        "input": {"type": "object"},
    },
    "required": ["protocol_version", "catalog_version", "kit_version", "input"],
    "additionalProperties": False,
}


def _unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Campo duplicado")
    return fields


def _parse(raw):
    value = json.loads(raw, object_pairs_hook=_unique)
    # Rechazar también NaN, Infinity y cantidades que desbordan el tipo float.
    json.dumps(value, allow_nan=False)
    return value


def _catalog():
    return _parse(CATALOG.read_text(encoding="utf-8"))


def _outcome_text(outcome):
    """Impedir que un fallo del servicio parezca un rechazo de negocio."""
    if not isinstance(outcome, dict) or outcome.keys() not in ({"result"}, {"error"}):
        return None
    if "error" in outcome:
        error = outcome["error"]
        code = error.get("code") if isinstance(error, dict) else None
        if not isinstance(code, str) or not code.strip() or "\0" in code:
            return None
    elif not isinstance(outcome["result"], dict) or not outcome["result"]:
        return None
    try:
        return json.dumps(outcome, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        return None


class _InvalidReceipt(OSError):
    """El servicio respondió sin confirmar el depósito propio."""


def _checked(dispatch, op, envelope):
    """Fijar la referencia de O07 antes de entregar el sobre al servicio."""
    body = envelope.get("input")
    deposit = op == "collaborate" and isinstance(body, dict) and body.get("kind") == "round_proposal"
    request_id = body.get("request_id") if deposit else None
    outcome = dispatch(op, envelope)
    text = _outcome_text(outcome)
    if deposit and text is not None and "result" in outcome:
        from kit.adaptadores.respuestas import check_proposal_receipt
        try:
            check_proposal_receipt(request_id, outcome["result"])
        except OSError:
            raise _InvalidReceipt("El acuse no confirma el depósito original") from None
    return outcome, text


def _same_id(actual, expected):
    return type(actual) is type(expected) and actual == expected


def bind_dispatch(dispatch, *, project_id, event_id):
    """Vincular el método del anfitrión antes de envolverlo con la firma por operación."""
    if project_id is None and event_id is None:
        return dispatch
    binding = dict(project_id=project_id, event_id=event_id)
    for key, value in binding.items():
        if type(value) not in (int, str) or (type(value) is str and (not value.strip() or not value.isprintable())):
            raise ValueError(f"Anfitrión no válido: {key}")
    expected = dict(binding, channel_id=event_id)

    def execute(op, envelope, **options):
        # El destino pedido es independiente del anfitrión que conserva el método.
        # Una respuesta puede omitir los identificadores, por ejemplo al pedir
        # que se revise la versión de una tarea.
        host = getattr(dispatch, "__self__", None)
        if any(not _same_id(getattr(host, key, None), value) for key, value in binding.items()):
            return None
        outcome = dispatch(op, envelope, **options)
        result = outcome.get("result") if isinstance(outcome, dict) else None
        if isinstance(result, dict) and any(
                key in result and not _same_id(result[key], value) for key, value in expected.items()):
            return None
        return outcome

    return execute


def create_rest_urls(dispatch, *, project_id=None, event_id=None):
    """Construir un URLconf privado del cliente de pruebas sin montar rutas en el portal."""
    from django.http import HttpResponse, JsonResponse
    from django.urls import path
    from django.views.decorators.http import require_http_methods

    dispatch = bind_dispatch(dispatch, project_id=project_id, event_id=event_id)

    @require_http_methods(["POST"])
    def execute(request, op):
        if request.content_type != "application/json":
            return JsonResponse({"error": {"code": "unsupported_media_type"}}, status=415)
        try:
            envelope = _parse(request.body.decode("utf-8"))
        except (ValueError, RecursionError):
            return JsonResponse({"error": {"code": "invalid_json"}}, status=400)
        if not isinstance(envelope, dict):
            return JsonResponse({"error": {"code": "invalid_request"}}, status=400)
        # El servicio común decide versiones, permisos y errores de la operación.
        try:
            _, text = _checked(dispatch, op, envelope)
        except _InvalidReceipt:
            return HttpResponse(status=500)
        if text is None:
            return HttpResponse(status=500)
        return HttpResponse(text, content_type="application/json")

    catalog = _catalog()
    route = catalog["rest"].removeprefix("POST /")
    return [path(route.format(op=item["op"]), execute, {"op": item["op"]})
            for item in catalog["operations"]]


def _error(code, message):
    return {"error": {"code": code, "message": message}}


def _request(dispatch, tools, request, stage):
    if (not isinstance(request, dict) or request.get("jsonrpc") != "2.0"
            or not isinstance(request.get("method"), str)):
        return stage, _error(-32600, "Solicitud no válida")
    method = request["method"]
    params = request.get("params", {})
    if "id" not in request:
        if method == stage == "notifications/initialized" and isinstance(params, dict):
            stage = "ready"
        # Una notificación nunca ejecuta operaciones.
        return stage, None
    if type(request["id"]) not in (int, str):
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
        return "notifications/initialized", {"result": {
            "protocolVersion": VERSION, "capabilities": {"tools": {}},
            "serverInfo": {"name": "La Horda", "version": "0.1.0"},
        }}
    if stage != "ready":
        return stage, _error(-32600, "Inicialización pendiente")
    if method == "tools/list":
        return stage, {"result": {"tools": [
            {"name": name, "description": item["label"], "inputSchema": SCHEMA}
            for name, item in tools.items()
        ]}}
    if method != "tools/call":
        return stage, _error(-32601, "Método no disponible")

    name = params.get("name")
    args = params.get("arguments")
    if not isinstance(name, str) or name not in tools or not isinstance(args, dict):
        return stage, _error(-32602, "Herramienta o argumentos no válidos")
    outcome, text = _checked(dispatch, tools[name]["op"], args)
    if text is None:
        return stage, _error(-32603, "Respuesta de la operación incompleta")
    return stage, {"result": {
        "structuredContent": outcome,
        "content": [{"type": "text", "text": text}],
        "isError": "error" in outcome,
    }}


def serve_mcp(dispatch, source, target, *, project_id=None, event_id=None):
    """Una sesión MCP por pares de flujos de texto, un objeto JSON por línea."""
    dispatch = bind_dispatch(dispatch, project_id=project_id, event_id=event_id)
    catalog = _catalog()
    tools = {catalog["mcp"].format(op=item["op"]): item for item in catalog["operations"]}
    stage = "initialize"
    for line in source:
        request_id = None
        try:
            request = _parse(line)
        except (ValueError, RecursionError):
            payload = _error(-32700, "JSON no válido")
        else:
            try:
                stage, payload = _request(dispatch, tools, request, stage)
            except _InvalidReceipt as exc:
                from kit.adaptadores.tuberias import Pipes
                # En el intercambio local el llamador controla la tubería del kit.
                # Si se cierra al recibir un error RPC, se pierde la causa del fallo.
                if isinstance(target, Pipes):
                    raise
                payload = _error(-32603, str(exc))
            if payload is None:
                continue
            if isinstance(request, dict) and type(request.get("id")) in (int, str):
                request_id = request["id"]
        reply = {"jsonrpc": "2.0", "id": request_id, **payload}
        target.write(json.dumps(reply, allow_nan=False) + "\n")
        target.flush()


def serve_stdio(dispatch, *, project_id=None, event_id=None):
    """Solo para un proceso dedicado. Separar los diagnósticos de las tramas JSON-RPC."""
    target = sys.stdout
    with redirect_stdout(sys.stderr):
        serve_mcp(dispatch, sys.stdin, target, project_id=project_id, event_id=event_id)
