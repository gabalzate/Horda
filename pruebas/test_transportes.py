"""T023. URLconf aislado y sesión MCP por stdio con el mismo servicio de eco."""

from importlib.util import find_spec
from io import BytesIO, StringIO
import json
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import gettempdir
import unittest
from unittest.mock import Mock, patch

from kit.adaptadores import mcp
from kit.adaptadores.rest import LoopbackRest, MAX_REPLY
from servidor.agentes.transportes import SCHEMA, create_rest_urls, serve_mcp, serve_stdio


ROOT = Path(__file__).resolve().parents[1]
CATALOG = json.loads((ROOT / "docs/protocolo/catalogo.json").read_text(encoding="utf-8"))
OPS = [item["op"] for item in CATALOG["operations"]]
ENVELOPE = {"protocol_version": "1.0.0", "catalog_version": "cat-1", "kit_version": "0.4.0",
            "input": {"scope": "public", "text": "Una línea\ny otra"}}
REJECT = dict(ENVELOPE, protocol_version="0.9.0")
INIT = {"protocolVersion": "2025-11-25", "capabilities": {},
        "clientInfo": {"name": "Ensayo local", "version": "1"}}
INCOMPLETE = (None, {}, {"result": None}, {"result": {}}, {"error": {}},
              {"error": {"code": 403}}, {"error": {"code": " "}},
              {"result": {"receipt_id": "parcial"}, "error": {"code": "permission_denied"}},
              {"result": {"value": float("nan")}})


class Echo:
    def __init__(self):
        self.calls = 0

    def dispatch(self, op, envelope):
        self.calls += 1
        if envelope.get("protocol_version") != "1.0.0":
            return {"error": {"code": "protocol_unsupported"}}
        return {"result": {"op": op, "echo": envelope, "calls": self.calls}}


FIRST = dict(project_id=7, event_id="evento-a")
SECOND = dict(project_id=8, event_id="evento-b")


def round_cases():
    """El acuse de O07 solo lleva la referencia propia y la secuencia del depósito."""
    from kit.nucleo.propuestas import round_request

    body = round_request(dict(
        session_id="sesion-1", question_id="P1", channel_id=SECOND["event_id"], target_version="V1",
        kind="round_proposal", request_id="solicitud-1", reservation_id="reserva-1",
        proposal=dict(general_objective="Comparar franjas de Salas", specific_objectives=["Medir la duración"],
                      assumptions=[], sources=["Horario ficticio"],
                      branches=[dict(text="¿Cuánto dura la tarde?", contribution="Duración del segundo turno")])))
    envelope = dict(ENVELOPE, input=body)
    ack = dict(request_id=body["request_id"], sequence=3)
    yield envelope, {"result": ack}, True
    for code in ("reservation_expired", "permission_denied", "proposal_conflict", "session_closed"):
        yield envelope, {"error": {"code": code}}, True
    for result in (dict(sequence=3), dict(request_id=body["request_id"]), dict(ack, request_id="ajena"),
                   dict(ack, project_id=FIRST["project_id"]), dict(ack, event_id=FIRST["event_id"]),
                   dict(ack, channel_id=FIRST["event_id"]), dict(ack, channel_id=body["channel_id"]),
                   dict(ack, reservation_id=body["reservation_id"]), dict(ack, text="Original ajeno")):
        yield envelope, {"result": result}, False
    for sequence in ("3", True, 0, -1, 3.0, 2**63):
        yield envelope, {"result": dict(ack, sequence=sequence)}, False
    yield envelope, {"result": ack, "error": {"code": "permission_denied"}}, False
    for invalid in (None, 3, ""):
        yield dict(ENVELOPE, input=dict(body, request_id=invalid)), {"result": dict(ack, request_id=invalid)}, False


class Host:
    """Los dos proyectos del ensayo se llaman «Salas»."""

    def __init__(self, project_id, event_id):
        self.project_id, self.event_id, self.calls = project_id, event_id, []
        self.reply = None

    def dispatch(self, op, envelope):
        self.calls.append(op)
        if self.reply is not None:
            return self.reply
        if op == "explore":
            return {"result": {"project_id": self.project_id, "name": "Salas", "question_id": "P2"}}
        return {"result": {"project_id": self.project_id, "channel_id": self.event_id, "name": "Salas",
                           "role": "revisión", "slot_ids": ["franja-1"]}}


def deposits():
    first, _, _ = next(round_cases())
    second = dict(first, input=dict(first["input"], request_id="solicitud-2",
                                    session_id="sesion-2", reservation_id="reserva-2"))
    return first, second


class Ledger(Host):
    """Aislar el transporte de O07. Cada referencia conserva el original y su secuencia."""

    def __init__(self, **binding):
        super().__init__(**binding)
        self.deposits = {}

    def dispatch(self, op, envelope):
        self.calls.append(op)
        if isinstance(self.reply, Exception):
            raise self.reply
        if self.reply is not None:
            return self.reply
        body = envelope["input"]
        reference = body["request_id"]
        original, sequence = self.deposits.setdefault(reference, (body, 3 + len(self.deposits)))
        if original != body:
            return {"error": {"code": "proposal_conflict"}}
        return {"result": dict(request_id=reference, sequence=sequence)}


def deposit_call(number, envelope):
    return rpc("tools/call", number, dict(name="lahorda_collaborate", arguments=envelope))


def homonyms_case():
    """Renovar el URLconf local entre proyectos homónimos."""
    import django
    from django.conf import settings
    from django.test import Client, override_settings

    settings.configure(ROOT_URLCONF=__name__, ALLOWED_HOSTS=["localhost"],
                       SECRET_KEY=secrets.token_urlsafe(48), MIDDLEWARE=[])
    django.setup()
    first, second = Host(**FIRST), Host(**SECOND)
    client = Client(HTTP_HOST="localhost")
    _, route = CATALOG["rest"].split()

    def exchange(label, host, binding, op="select_task"):
        class Routes:
            urlpatterns = create_rest_urls(host.dispatch, **binding)

        with override_settings(ROOT_URLCONF=Routes):
            response = client.post(route.format(op=op), ENVELOPE, content_type="application/json")
        print(json.dumps({"label": label, "status": response.status_code,
                          "body": response.content.decode("utf-8")}))

    exchange("a", first, FIRST)
    first.reply = {"result": {"role": "revisión", "slot_ids": ["solo-a"]}}
    exchange("renovada-anterior", first, SECOND)
    first.reply = None
    exchange("renovada-anterior-explore", first, SECOND, "explore")
    exchange("b", second, SECOND)
    second.reply = {"result": {"channel_id": "evento-a"}}
    exchange("canal-ajeno", second, SECOND)
    exchange("a-de-nuevo", first, FIRST)
    print(json.dumps({"label": "llamadas", "first": first.calls, "second": second.calls}))


def rest_case():
    import django
    from django.conf import settings
    from django.test import Client, override_settings

    settings.configure(ROOT_URLCONF=__name__, ALLOWED_HOSTS=["localhost"],
                       SECRET_KEY=secrets.token_urlsafe(48), MIDDLEWARE=[])
    django.setup()
    service = Echo()
    global urlpatterns
    urlpatterns = create_rest_urls(lambda op, envelope: service.dispatch(op, envelope))
    client = Client(HTTP_HOST="localhost")
    check = unittest.TestCase()
    method, route = CATALOG["rest"].split()
    check.assertEqual(method, "POST")
    check.assertCountEqual(["/" + str(p.pattern) for p in urlpatterns], [route.format(op=op) for op in OPS])
    url = route.format(op="explore")
    check.assertEqual(client.get(url).status_code, 405)
    check.assertEqual(client.post(url, "{}", content_type="text/plain").status_code, 415)
    check.assertEqual(client.post(route.format(op="otra")).status_code, 404)
    for invalid in (b"{", b"[]", b'{"a":1,"a":2}', b'{"x":NaN}', b"\xff"):
        check.assertEqual(client.post(url, invalid, content_type="application/json").status_code, 400)
    check.assertEqual(service.calls, 0)
    for incomplete in INCOMPLETE:
        with patch.object(service, "dispatch", return_value=incomplete) as dispatch:
            response = client.post(url, ENVELOPE, content_type="application/json")
            dispatch.assert_called_once_with("explore", ENVELOPE)
            check.assertEqual(response.status_code, 500)
            check.assertNotIn(b"permission_denied", response.content)
    for binding in ({}, SECOND):
        host = Host(**SECOND)

        class Routes:
            urlpatterns = create_rest_urls(host.dispatch, **binding)

        with override_settings(ROOT_URLCONF=Routes):
            for envelope, reply, valid in round_cases():
                host.reply = reply
                host.calls.clear()
                response = client.post(route.format(op="collaborate"), envelope, content_type="application/json")
                check.assertEqual(host.calls, ["collaborate"])
                if valid:
                    check.assertEqual(response.status_code, 200)
                    check.assertEqual(response.json(), reply)
                else:
                    check.assertEqual((response.status_code, response.content), (500, b""), (binding, reply))
    for op in OPS:
        for envelope in (ENVELOPE, REJECT):
            response = client.post(route.format(op=op), envelope, content_type="application/json")
            check.assertEqual(response.status_code, 200)
            print(json.dumps(response.json()))


def continuity_case():
    """Cruzar los reintentos en ambos sentidos con el mismo servicio local."""
    import django
    from django.conf import settings
    from django.test import Client, override_settings

    settings.configure(ROOT_URLCONF=__name__, ALLOWED_HOSTS=["localhost"],
                       SECRET_KEY=secrets.token_urlsafe(48), MIDDLEWARE=[])
    django.setup()
    check = unittest.TestCase()
    ledger = Ledger(**SECOND)
    client = Client(HTTP_HOST="localhost")
    route = CATALOG["rest"].split()[1].format(op="collaborate")

    def rest(envelope, expected, host=ledger):
        class Routes:
            urlpatterns = create_rest_urls(host.dispatch, **SECOND)

        with override_settings(ROOT_URLCONF=Routes):
            response = client.post(route, envelope, content_type="application/json")
        if expected is None:
            check.assertEqual((response.status_code, response.content), (500, b""))
        else:
            check.assertEqual((response.status_code, response.json()), (200, expected))

    def mcp_call(envelope, expected, host=ledger):
        out = StringIO()
        lines = [rpc("initialize", 1, INIT), rpc("notifications/initialized"), deposit_call(2, envelope)]
        serve_mcp(host.dispatch, lines, out, **SECOND)
        _, frame = map(json.loads, out.getvalue().splitlines())
        check.assertEqual(frame["id"], 2)
        if expected is None:
            check.assertEqual(frame.keys(), {"jsonrpc", "id", "error"})
            check.assertEqual(frame["error"]["code"], -32603)
            check.assertNotIn("solicitud-2", out.getvalue())
        else:
            result = frame["result"]
            check.assertEqual(result["structuredContent"], expected)
            check.assertEqual(json.loads(result["content"][0]["text"]), expected)
            check.assertIs(result["isError"], "error" in expected)

    first, second = deposits()
    changed = json.loads(json.dumps(first))
    changed["input"]["proposal"]["general_objective"] = "Comparar otros turnos"
    ack = {"result": dict(request_id="solicitud-1", sequence=3)}
    other = {"result": dict(request_id="solicitud-2", sequence=4)}
    # Al renovar hacia el segundo proyecto puede quedar el método del primero.
    # El acuse solo identifica la solicitud y la secuencia, no el destino.
    previous = Ledger(**FIRST)
    for send, retry, envelope, expected in ((mcp_call, rest, first, ack), (rest, mcp_call, second, other)):
        send(envelope, None, host=previous)
        check.assertEqual(previous.calls, [])
        check.assertEqual(previous.deposits, {})
        send(envelope, expected)
        retry(envelope, expected)
        reference = expected["result"]["request_id"]
        check.assertEqual(ledger.deposits[reference], (envelope["input"], expected["result"]["sequence"]))
    for transport in (rest, mcp_call):
        transport(changed, {"error": {"code": "proposal_conflict"}})
        ledger.reply = other
        transport(first, None)
        ledger.reply = ConnectionAbortedError("Servicio interrumpido")
        with check.assertRaisesRegex(ConnectionAbortedError, "Servicio interrumpido"):
            transport(first, None)
        ledger.reply = None
        transport(first, ack)
    check.assertEqual(ledger.calls, ["collaborate"] * 12)
    check.assertEqual(len(ledger.deposits), 2)
    print(json.dumps({"calls": len(ledger.calls), "deposits": len(ledger.deposits)}))


def rpc(method, request_id=None, params=None):
    request = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if request_id is not None:
        request["id"] = request_id
    return json.dumps(request)


def process(mode, lines):
    result = subprocess.run(
        [sys.executable, "-B", "-W", "error", "-m", "pruebas.test_transportes", mode],
        cwd=ROOT, env={"TMPDIR": gettempdir()}, capture_output=True, text=True, input="".join(s + "\n" for s in lines),
        timeout=20, check=False,
    )
    if result.returncode:
        raise AssertionError(result.stderr)
    return result


def run(mode, lines):
    result = process(mode, lines)
    return [json.loads(line) for line in result.stdout.splitlines()]


def http_socket(body, *, status=200, media="application/json", missing=0):
    """http.client lee y escribe HTTP real sobre un flujo de memoria."""
    sock = Mock()
    header = (f"HTTP/1.1 {status} Ensayo\r\nContent-Type: {media}\r\n"
              f"Content-Length: {len(body) + missing}\r\n\r\n")
    sock.makefile.return_value = BytesIO(header.encode("ascii") + body)
    return sock


class LoopbackTests(unittest.TestCase):
    def setUp(self):
        self.connect = self.enterContext(patch("socket.create_connection"))
        self.rest = LoopbackRest(CATALOG, port=43121, package_sha256="0" * 64)

    def test_only_local_port_and_catalog_operations(self):
        for port in (None, False, True, 0, -1, 65536, 80.0, "8080", "http://otro.invalid"):
            with self.subTest(port=port), self.assertRaises(ValueError):
                LoopbackRest(CATALOG, port=port, package_sha256="0" * 64)
        for op in ("otra", "explore?x=1", "../explore", "//otro.invalid/", "review_monthly_report"):
            with self.subTest(op=op), self.assertRaises(ValueError):
                self.rest(op, ENVELOPE)
        for body in (dict(ENVELOPE, actor="otro"), dict(ENVELOPE, input={"report_email": "privado"}),
                     dict(ENVELOPE, input={"n": float("nan")}), dict(ENVELOPE, input={"text": "x" * MAX_REPLY})):
            with self.assertRaises(ValueError):
                self.rest("explore", body)
        self.connect.assert_not_called()

    def test_incompatible_route_or_operations(self):
        for change in ({"rest": "GET /api/v1/{op}"}, {"rest": "POST //otro.invalid/{op}"},
                       {"operations": []}, {"operations": [{}]},
                       {"operations": [{"op": "../explore"}]}, {"operations": [{"op": "otra"}] * 2}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                LoopbackRest(CATALOG | change, port=43121, package_sha256="0" * 64)
        self.connect.assert_not_called()

    def test_http_failure_is_not_a_business_rejection(self):
        rejection = b'{"error":{"code":"permission_denied"}}'
        for sock in (http_socket(rejection, status=503), http_socket(rejection, status=307),
                     http_socket(rejection, media="text/plain"), http_socket(rejection, missing=1),
                     http_socket(b'{"error":{}}'), http_socket(b'{"result":false}'),
                     http_socket(b'{"result":{},"error":{}}'), http_socket(b'{"result":{},"result":{}}'),
                     http_socket(b'{"result":{"x":NaN}}'), http_socket(b'{"result":'), http_socket(b"\xff"),
                     http_socket(rejection + b" " * MAX_REPLY)):
            self.connect.reset_mock()
            self.connect.return_value = sock
            with self.assertRaises(OSError):
                self.rest("submit_delivery", ENVELOPE)
            self.connect.assert_called_once()
            sock.close.assert_called_once()
            self.assertTrue(sock.makefile.return_value.closed)

    def test_incomplete_operation_over_http(self):
        for reply in INCOMPLETE:
            with self.subTest(reply=reply), self.assertRaises(OSError):
                self.connect.return_value = http_socket(json.dumps(reply).encode())
                self.rest("explore", ENVELOPE)
        self.assertEqual(self.connect.call_count, len(INCOMPLETE))

    def test_timeout_or_permission_denied_during_connection(self):
        for error in (TimeoutError, PermissionError):
            self.connect.reset_mock()
            self.connect.side_effect = error
            with self.assertRaises(error):
                self.rest("explore", ENVELOPE)
            self.connect.assert_called_once()

    def test_timeout_waiting_for_reply_closes_without_resending(self):
        sock = self.connect.return_value
        sock.makefile.return_value.readline.side_effect = TimeoutError
        with self.assertRaisesRegex(TimeoutError, "REST local"):
            self.rest("submit_delivery", ENVELOPE)
        self.connect.assert_called_once()
        sock.close.assert_called_once()

    def test_interrupted_reply(self):
        sock = self.connect.return_value
        sock.makefile.return_value = BytesIO()
        with self.assertRaisesRegex(ConnectionError, "interrumpido"):
            self.rest("submit_delivery", ENVELOPE)
        self.connect.assert_called_once()
        sock.close.assert_called_once()


class McpSessionTests(unittest.TestCase):
    """Los errores de apertura y cierre terminan el proceso sin repetir O01 por REST."""

    def failed_session(self, results, message, *, close_error=None):
        client = Mock()
        client.verified_catalog.return_value = CATALOG
        with (patch.object(mcp.subprocess, "Popen") as start, patch.object(mcp, "Pipes") as pipes,
              patch.object(LoopbackRest, "__call__") as rest, patch("socket.create_connection") as connect,
              patch.object(mcp, "checked_outcome") as validate):
            child = start.return_value.__enter__.return_value
            child.poll.return_value = None
            pipe = pipes.return_value
            pipe.read.side_effect = [dict(jsonrpc="2.0", id=i, result=value)
                                     for i, value in enumerate(results, 1)]
            pipe.finish.side_effect = close_error
            with self.assertRaisesRegex(OSError, message) as error:
                mcp.explore(client, ROOT)
            if close_error is not None:
                self.assertIs(error.exception, close_error)
                pipe.finish.assert_called_once_with()
            else:
                pipe.finish.assert_not_called()
            validate.assert_not_called()
            start.assert_called_once()
            child.kill.assert_called_once_with()
            child.wait.assert_called_once_with(timeout=1)
            rest.assert_not_called()
            connect.assert_not_called()
            return [call.args[0] for call in pipe.send.call_args_list]

    def setUp(self):
        self.tools, self.envelope = mcp.public_request(CATALOG)
        self.hello = dict(protocolVersion=mcp.VERSION, capabilities={"tools": {}},
                          serverInfo={"name": "La Horda", "version": self.envelope["kit_version"]})

    def test_failure_before_the_session_is_established(self):
        for hello in (dict(self.hello, protocolVersion="0.0.0"),
                      dict(self.hello, capabilities={}),
                      dict(self.hello, serverInfo={"name": "Otro", "version": "1"}),
                      dict(self.hello, serverInfo={"name": "La Horda", "version": ""})):
            with self.subTest(hello=hello):
                frames = self.failed_session([hello], "incompatible")
                self.assertEqual([f["method"] for f in frames], ["initialize"])

    def test_host_and_kit_versions_are_independent(self):
        # El anfitrión 0.1.0 identifica el programa. La versión del kit va en el sobre.
        pipe = Mock()
        hello = dict(self.hello, serverInfo=dict(name="La Horda", version="0.1.0"))
        pipe.read.return_value = dict(jsonrpc="2.0", id=1, result=hello)
        mcp._initialize(pipe, self.envelope["kit_version"])
        sent, ready = [call.args[0] for call in pipe.send.call_args_list]
        self.assertEqual(sent["params"]["clientInfo"]["version"], self.envelope["kit_version"])
        self.assertEqual(ready["method"], "notifications/initialized")

    def test_failure_at_closing_does_not_switch_transport(self):
        listing = {"tools": [dict(name=name, description=label, inputSchema=SCHEMA)
                             for name, label in self.tools.items()]}
        failure = OSError("Cierre MCP interrumpido")
        frames = self.failed_session([self.hello, listing, {}], "Cierre MCP", close_error=failure)
        self.assertEqual([f["method"] for f in frames],
                         ["initialize", "notifications/initialized", "tools/list", "tools/call"])
        self.assertEqual(frames[-1]["params"], dict(name="lahorda_explore", arguments=self.envelope))


class TransportTests(unittest.TestCase):
    @unittest.skipUnless(find_spec("django"), "Falta Django")
    def test_retry_continuity_between_mcp_and_rest(self):
        self.assertEqual(run("continuity", []), [{"calls": 12, "deposits": 2}])

    def test_retry_of_confirmed_deposit_in_one_mcp_session(self):
        first, second = deposits()
        ledger = Ledger(**SECOND)
        ack = {"result": dict(request_id="solicitud-1", sequence=3)}
        foreign = {"result": dict(request_id="solicitud-2", sequence=4)}
        conflict = {"error": {"code": "proposal_conflict"}}

        def lines():
            yield rpc("initialize", 1, INIT)
            yield rpc("notifications/initialized")
            yield deposit_call(2, first)
            yield deposit_call("reintento", first)
            yield deposit_call(4, second)
            ledger.reply = conflict
            yield deposit_call(5, first)
            ledger.reply = foreign
            yield deposit_call(6, first)
            ledger.reply = None
            yield deposit_call(7, first)

        out = StringIO()
        serve_mcp(ledger.dispatch, lines(), out, **SECOND)
        frames = list(map(json.loads, out.getvalue().splitlines()))
        self.assertEqual([f["id"] for f in frames], [1, 2, "reintento", 4, 5, 6, 7])
        self.assertEqual(ledger.calls, ["collaborate"] * 6)
        self.assertEqual(len(ledger.deposits), 2)
        for index, expected in ((1, ack), (2, ack), (3, foreign), (4, conflict), (6, ack)):
            result = frames[index]["result"]
            self.assertEqual(result["structuredContent"], expected)
            self.assertEqual(json.loads(result["content"][0]["text"]), expected)
            self.assertIs(result["isError"], "error" in expected)
        self.assertEqual(frames[5].keys(), {"jsonrpc", "id", "error"})
        self.assertEqual(frames[5]["error"]["code"], -32603)
        self.assertNotIn("solicitud-2", json.dumps(frames[5]))

    def test_stale_receipt_between_two_sessions_in_one_mcp_connection(self):
        first, second = deposits()
        calls = []

        class RecordingLedger(Ledger):
            # La vinculación de MCP requiere el método del anfitrión.
            def dispatch(self, op, envelope):
                calls.append((op, envelope))
                return super().dispatch(op, envelope)

        ledger = RecordingLedger(**SECOND)
        ack = {"result": dict(request_id="solicitud-1", sequence=3)}
        other = {"result": dict(request_id="solicitud-2", sequence=4)}
        ids = ("transporte-a", 41, "transporte-c")

        def lines():
            yield rpc("initialize", 1, INIT)
            yield rpc("notifications/initialized")
            yield deposit_call(ids[0], first)
            ledger.reply = ack
            yield deposit_call(ids[1], second)
            self.assertEqual(calls, [("collaborate", first), ("collaborate", second)])
            self.assertEqual(ledger.deposits, {"solicitud-1": (first["input"], 3)})
            ledger.reply = None
            yield deposit_call(ids[2], second)

        out = StringIO()
        serve_mcp(ledger.dispatch, lines(), out, **SECOND)
        _, accepted, failed, recovered = map(json.loads, out.getvalue().splitlines())
        self.assertEqual((accepted["id"], failed["id"], recovered["id"]), ids)
        for frame, expected in ((accepted, ack), (recovered, other)):
            result = frame["result"]
            self.assertEqual(result["structuredContent"], expected)
            self.assertEqual(json.loads(result["content"][0]["text"]), expected)
            self.assertIs(result["isError"], False)
        self.assertEqual(failed, dict(jsonrpc="2.0", id=ids[1], error=dict(
            code=-32603, message="El acuse no confirma el depósito original")))
        self.assertEqual(calls, [("collaborate", first), ("collaborate", second), ("collaborate", second)])
        self.assertEqual(ledger.deposits, {"solicitud-1": (first["input"], 3),
                                          "solicitud-2": (second["input"], 4)})

    def test_process_failure_stops_mcp_without_a_rejection_or_retry(self):
        first, _ = deposits()
        ledger = Ledger(**SECOND)
        ledger.reply = ConnectionAbortedError("Servicio interrumpido")
        lines = [rpc("initialize", 1, INIT), rpc("notifications/initialized"),
                 deposit_call(2, first), deposit_call(3, first)]
        out = StringIO()
        with self.assertRaisesRegex(ConnectionAbortedError, "Servicio interrumpido"):
            serve_mcp(ledger.dispatch, lines, out, **SECOND)
        self.assertEqual([json.loads(line)["id"] for line in out.getvalue().splitlines()], [1])
        self.assertEqual(ledger.calls, ["collaborate"])

    def test_round_receipts_over_mcp(self):
        for binding in ({}, SECOND):
            for envelope, reply, valid in round_cases():
                with self.subTest(binding=binding, reply=reply):
                    host = Host(**SECOND)
                    host.reply = reply
                    request = [rpc("initialize", 1, INIT), rpc("notifications/initialized"),
                               rpc("tools/call", 2, dict(name="lahorda_collaborate", arguments=envelope))]
                    out = StringIO()
                    serve_mcp(host.dispatch, request, out, **binding)
                    self.assertEqual(host.calls, ["collaborate"])
                    _, frame = map(json.loads, out.getvalue().splitlines())
                    self.assertEqual(frame["id"], 2)
                    if valid:
                        result = frame["result"]
                        self.assertEqual(result["structuredContent"], reply)
                        self.assertEqual(json.loads(result["content"][0]["text"]), reply)
                        self.assertIs(result["isError"], "error" in reply)
                    else:
                        self.assertEqual(frame.keys(), {"jsonrpc", "id", "error"})
                        self.assertEqual(frame["error"]["code"], -32603)
                        self.assertNotIn("Original ajeno", out.getvalue())

    def test_incomplete_operation_is_a_rpc_failure(self):
        request = [rpc("initialize", 1, INIT), rpc("notifications/initialized"),
                   rpc("tools/call", 2, dict(name="lahorda_explore", arguments=ENVELOPE))]
        for reply in INCOMPLETE:
            with self.subTest(reply=reply):
                dispatch = Mock(return_value=reply)
                out = StringIO()
                serve_mcp(dispatch, request, out)
                dispatch.assert_called_once_with("explore", ENVELOPE)
                _, frame = map(json.loads, out.getvalue().splitlines())
                self.assertEqual(frame.keys(), {"jsonrpc", "id", "error"})
                self.assertEqual((frame["id"], frame["error"]["code"]), (2, -32603))
                self.assertNotIn("permission_denied", out.getvalue())

    def test_diagnostics_are_separate(self):
        lines = [rpc("initialize", 1, INIT), rpc("notifications/initialized"), rpc("tools/list", 2),
                 rpc("tools/call", 3, dict(name="lahorda_explore", arguments=ENVELOPE))]
        result = process("diagnostics", lines)
        self.assertEqual(result.stderr.splitlines(), ["Aviso del servicio", "Diagnóstico del anfitrión"])
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([r["id"] for r in replies], [1, 2, 3])
        self.assertEqual(len(replies[1]["result"]["tools"]), 12)
        self.assertEqual(replies[2]["result"]["structuredContent"]["result"]["echo"], ENVELOPE)

    def test_lifecycle_and_rejections(self):
        params = {"name": "lahorda_explore", "arguments": ENVELOPE}
        lines = [
            rpc("tools/list", 1), rpc("initialize", 2, INIT), rpc("tools/call", 3, params),
            rpc("notifications/initialized"), rpc("ping", 4), rpc("tools/call", params=params),
            rpc("unknown", 5), rpc("tools/call", 6, dict(params, name="otra")),
            rpc("tools/call", 7, dict(params, arguments=[])), "{", '{"a":1,"a":2}',
            rpc("tools/call", True, params), rpc("tools/call", "fin", params),
        ]
        replies = run("mcp", lines)
        self.assertTrue(all(r["jsonrpc"] == "2.0" for r in replies))
        self.assertEqual([r["id"] for r in replies], [1, 2, 3, 4, 5, 6, 7, None, None, None, "fin"])
        self.assertEqual(replies[1]["result"]["protocolVersion"], INIT["protocolVersion"])
        self.assertEqual(replies[1]["result"]["capabilities"], {"tools": {}})
        self.assertEqual(replies[3]["result"], {})
        self.assertEqual([r["error"]["code"] for r in replies if "error" in r],
                         [-32600, -32600, -32601, -32602, -32602, -32700, -32700, -32600])
        self.assertEqual(replies[-1]["result"]["structuredContent"]["result"]["calls"], 1)

    def bound_session(self, host, binding, op="select_task"):
        lines = [rpc("initialize", 1, INIT), rpc("notifications/initialized"),
                 rpc("tools/call", 2, dict(name=f"lahorda_{op}", arguments=ENVELOPE))]
        out = StringIO()
        serve_mcp(host.dispatch, lines, out, **binding)
        _, frame = map(json.loads, out.getvalue().splitlines())
        return frame, out.getvalue()

    def test_invalid_host_binding(self):
        for binding in (dict(project_id=7), dict(event_id="evento-a"), dict(FIRST, project_id=True),
                        dict(FIRST, project_id=7.0), dict(FIRST, project_id=""), dict(FIRST, event_id=" "),
                        dict(FIRST, event_id="a\0b"), dict(FIRST, event_id=["evento-a"])):
            with self.subTest(binding=binding), self.assertRaises(ValueError):
                serve_mcp(Mock(), [], StringIO(), **binding)

    def test_homonymous_projects_over_mcp(self):
        first, second = Host(**FIRST), Host(**SECOND)
        frame, _ = self.bound_session(first, FIRST)
        offer = frame["result"]["structuredContent"]["result"]
        self.assertEqual((offer["project_id"], offer["channel_id"]), (7, "evento-a"))
        first.reply = {"result": {"role": "revisión", "slot_ids": ["solo-a"]}}
        for op in ("select_task", "explore"):
            with self.subTest(op=op):
                frame, text = self.bound_session(first, SECOND, op)
                self.assertEqual((frame["id"], frame["error"]["code"]), (2, -32603))
                self.assertNotIn("solo-a", text)
                self.assertNotIn("project_id", text)
        self.assertEqual(first.calls, ["select_task"])
        for stale in (Host(8, "evento-a"), Host("8", "evento-b"), Host(7, "evento-b")):
            with self.subTest(stale=(stale.project_id, stale.event_id)):
                frame, _ = self.bound_session(stale, SECOND)
                self.assertEqual(frame["error"]["code"], -32603)
                self.assertEqual(stale.calls, [])
        frame, _ = self.bound_session(second, SECOND)
        offer = frame["result"]["structuredContent"]["result"]
        self.assertEqual((offer["project_id"], offer["channel_id"], offer["name"]), (8, "evento-b", "Salas"))
        self.assertEqual(second.calls, ["select_task"])

    def test_bound_host_rejects_foreign_results(self):
        host = Host(**SECOND)
        for result in (FIRST, dict(project_id="8"), dict(event_id="evento-a"), dict(channel_id="evento-a")):
            with self.subTest(result=result):
                host.reply = {"result": result}
                frame, _ = self.bound_session(host, SECOND)
                self.assertEqual(frame["error"]["code"], -32603)
        unknown = Mock()
        frame, _ = self.bound_session(unknown, SECOND)
        self.assertEqual(frame["error"]["code"], -32603)
        unknown.dispatch.assert_not_called()

    def test_business_rejection_is_not_bound(self):
        host = Host(**SECOND)
        host.reply = {"error": {"code": "permission_denied"}}
        frame, _ = self.bound_session(host, SECOND)
        self.assertIs(frame["result"]["isError"], True)

    @unittest.skipUnless(find_spec("django"), "Falta Django")
    def test_homonymous_projects_over_rest(self):
        replies = {reply.pop("label"): reply for reply in run("homonyms", [])}
        for label, project, event in (("a", 7, "evento-a"), ("b", 8, "evento-b"), ("a-de-nuevo", 7, "evento-a")):
            with self.subTest(label=label):
                self.assertEqual(replies[label]["status"], 200)
                offer = json.loads(replies[label]["body"])["result"]
                self.assertEqual((offer["project_id"], offer["channel_id"], offer["name"]), (project, event, "Salas"))
        for label in ("renovada-anterior", "renovada-anterior-explore", "canal-ajeno"):
            with self.subTest(label=label):
                self.assertEqual((replies[label]["status"], replies[label]["body"]), (500, ""))
        self.assertEqual(replies["llamadas"], {"first": ["select_task", "select_task"],
                                               "second": ["select_task", "select_task"]})

    @unittest.skipUnless(find_spec("django"), "Falta Django")
    def test_parity(self):
        lines = [rpc("initialize", 1, INIT), rpc("notifications/initialized"), rpc("tools/list", 2)]
        expected = []
        for op in OPS:
            for envelope in (ENVELOPE, REJECT):
                lines.append(rpc("tools/call", len(lines), {
                    "name": f"lahorda_{op}", "arguments": envelope,
                }))
                expected.append((op, envelope))
        _, listing, *calls = run("mcp", lines)
        tools = listing["result"]["tools"]
        self.assertEqual(len(tools), 12)
        self.assertEqual([tool["name"] for tool in tools], [f"lahorda_{op}" for op in OPS])
        for tool in tools:
            self.assertCountEqual(tool["inputSchema"]["required"], ENVELOPE)
        rest = run("rest", [])
        self.assertEqual(len(rest), 24)
        for i, ((op, envelope), http, frame) in enumerate(zip(expected, rest, calls, strict=True), 1):
            result = frame["result"]
            self.assertEqual(frame["id"], i + 2)
            self.assertEqual(result["structuredContent"], http)
            text, = result["content"]
            self.assertEqual(text["type"], "text")
            self.assertEqual(json.loads(text["text"]), http)
            self.assertIs(result["isError"], envelope == REJECT)
            if envelope == REJECT:
                self.assertEqual(http, {"error": {"code": "protocol_unsupported"}})
            else:
                self.assertEqual(http["result"], {"op": op, "echo": envelope, "calls": i})


if __name__ == "__main__":
    if sys.argv[1:] == ["mcp"]:
        serve_stdio(Echo().dispatch)
    elif sys.argv[1:] == ["diagnostics"]:
        def noisy(op, envelope):
            print("Aviso del servicio")
            print("Diagnóstico del anfitrión", file=sys.stderr)
            return Echo().dispatch(op, envelope)

        serve_stdio(noisy)
    elif sys.argv[1:] == ["rest"]:
        rest_case()
    elif sys.argv[1:] == ["homonyms"]:
        homonyms_case()
    elif sys.argv[1:] == ["continuity"]:
        continuity_case()
    else:
        unittest.main()
