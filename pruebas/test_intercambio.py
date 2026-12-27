"""T031. La consola instalada recorre el catálogo de La Horda por REST y MCP locales."""

from copy import deepcopy
from importlib.util import find_spec
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
import unittest
from unittest.mock import Mock, patch

from kit import ensayo
from kit.adaptadores import mcp
from kit.adaptadores.respuestas import ForeignAcknowledgement, checked_outcome, rejection_message
from kit.adaptadores.tuberias import encode
from kit.nucleo import instalar
from pruebas.protocol_examples import examples


FOREIGN_ID = "dlv_ajena"


def foreign_acks(cases):
    """Comprobantes íntegros de O09 y O10 que nombran otra entrega ficticia."""
    source = {case.id: case for case in cases}
    for key in ("O09-first", "O10-recorded"):
        yield key, dict(source[key].expected["result"], delivery_id=FOREIGN_ID)
    yield "O10-recorded", {"delivery_id": FOREIGN_ID, "reception": "pending"}


BOUND_FIELDS = ("task_id", "task_version", "session_id")


def contradictory_acks(cases):
    """Acuses íntegros de O09 completa con la misma entrega y otra tarea, versión o sesión."""
    case = {case.id: case for case in cases}["O09-first"]
    body, result = case.envelope["input"], case.expected["result"]
    for field in BOUND_FIELDS:
        if field in body:
            yield "O09-first", dict(result, **{field: f"{result[field]}-contradictoria"})


PARTIAL_RESULTS = (
    ("O01-public", {"project_id": "01", "question_id": "P30"}),
    ("O04-change", {"recheck_required": True}),
    ("O05-first", {"expires_at": 600}),
    ("O09-first", {"delivery_id": "dlv_v", "reception": "recorded"}),
    ("O09-first", {"receipt_id": "parcial"}),
    ("O09-first", {"delivery_id": FOREIGN_ID}),
    ("O10-recorded", {"delivery_id": FOREIGN_ID}),
    ("O10-recorded", {"reception": "pending"}),
    ("O10-recorded", {"delivery_id": "otra", "reception": "pending"}),
    ("O10-recorded", {"delivery_id": "dlv_v", "review": "pending"}),
    ("O10-recorded", {"delivery_id": "dlv_v", "reception": "recorded", "receipt_id": "rcp_1",
                      "agent_id": "agt_vega", "late": False, "target_version": "V3"}),
    ("O10-recorded", {"delivery_id": "dlv_v", "reception": "recorded", "receipt_id": "rcp_1",
                      "agent_id": "agt_vega", "late": False, "target_version": "V3", "received_at": " "}),
)


class ForeignAcknowledgementTests(unittest.TestCase):
    """Un acuse de otra entrega no es un rechazo ni confirma la propia."""

    def setUp(self):
        self.cases = {case.id: case for case in examples()}

    def test_own_receipt_still_confirms(self):
        for key in ("O09-first", "O10-recorded"):
            case = self.cases[key]
            with self.subTest(key=key):
                self.assertEqual(checked_outcome(case.op, case.envelope["input"], case.expected), case.expected)

    def test_foreign_receipt_is_unknown_not_rejected(self):
        for key, result in foreign_acks(self.cases.values()):
            case = self.cases[key]
            self.assertNotEqual(case.envelope["input"]["delivery_id"], FOREIGN_ID)
            with self.subTest(key=key, result=result):
                with self.assertRaises(ForeignAcknowledgement) as caught:
                    checked_outcome(case.op, case.envelope["input"], dict(result=result))
                self.assertIsInstance(caught.exception, OSError)

    def test_explicit_rejection_is_kept(self):
        case = self.cases["O10-other"]
        self.assertIn("error", case.expected)
        self.assertEqual(checked_outcome(case.op, case.envelope["input"], case.expected), case.expected)

    def test_catalog_rejections_use_local_messages(self):
        catalog = json.loads(ensayo.artifacts()[instalar.BASE + "catalogo.json"])
        for language in ("es", "en"):
            unknown = rejection_message("desconocido", language)
            self.assertEqual(rejection_message("/ruta/privada\nPRIVATE KEY", language), unknown)
            for row in catalog["operations"]:
                error = self.cases[row["error_example"]].expected["error"]
                self.assertEqual(error["code"], row["error_code"])
                self.assertNotEqual(rejection_message(error["code"], language), unknown, row["id"])

    def test_incomplete_receipt_is_not_foreign(self):
        for key in ("O09-first", "O10-recorded"):
            case = self.cases[key]
            for result in ({"delivery_id": " ", "reception": "pending"}, {"reception": "pending"},
                           {"delivery_id": FOREIGN_ID}, {"delivery_id": FOREIGN_ID, "reception": "recorded"}):
                with self.subTest(key=key, result=result), self.assertRaises(OSError) as caught:
                    checked_outcome(case.op, case.envelope["input"], dict(result=result))
                self.assertNotIsInstance(caught.exception, ForeignAcknowledgement)

    def test_full_o09_contradicting_task_version_or_session_is_unconfirmed(self):
        case = self.cases["O09-first"]
        body, result = case.envelope["input"], case.expected["result"]
        self.assertIn("task_id", body)
        self.assertEqual(body["delivery_id"], result["delivery_id"])
        sent = [dict(body, **{field: f"{body.get(field, 'x')}-enviada"}) for field in BOUND_FIELDS]
        acks = list(contradictory_acks(self.cases.values()))
        self.assertGreaterEqual(len(acks), 2)
        cases = [(changed, result) for changed in sent] + [(body, ack) for _, ack in acks]
        for request, reply in cases:
            with self.subTest(request=request, reply=reply):
                with self.assertRaisesRegex(ForeignAcknowledgement, "contradice") as caught:
                    checked_outcome(case.op, request, dict(result=reply))
                self.assertIsInstance(caught.exception, OSError)
                self.assertEqual(reply["delivery_id"], request["delivery_id"])

    def test_full_o09_matching_fields_confirms(self):
        case = self.cases["O09-first"]
        body, result = case.envelope["input"], case.expected["result"]
        for field in BOUND_FIELDS:
            if field in body:
                self.assertEqual(result[field], body[field], field)
        reply = dict(result=dict(result))
        self.assertEqual(checked_outcome(case.op, dict(body), reply), reply)
        # Solo se contrasta lo enviado. Un campo ausente del envío no se deduce del acuse.
        for field in BOUND_FIELDS:
            if field in body and field != "task_id":
                request = {k: v for k, v in body.items() if k != field}
                with self.subTest(omitted=field):
                    self.assertEqual(checked_outcome(case.op, request, reply), reply)

    def test_abbreviated_o09_is_preserved(self):
        case = self.cases["O09-first"]
        body = {k: v for k, v in case.envelope["input"].items() if k != "task_id"}
        result = case.expected["result"]
        short = {k: result[k] for k in ("receipt_id", "agent_id", "target_version", "late")}
        short.update(review="pending", verdict=None)
        for request in (body, dict(body, session_id="ses_abreviada"), dict(body, task_version="V-otra")):
            with self.subTest(request=request):
                self.assertEqual(checked_outcome(case.op, request, dict(result=short)), dict(result=short))
        with self.assertRaisesRegex(OSError, "abreviado"):
            checked_outcome(case.op, body, dict(result=dict(short, session_id="ses_abreviada")))

    def test_o10_recovery_from_another_session_confirms(self):
        case = self.cases["O10-recorded"]
        body = dict(case.envelope["input"], session_id="ses_recuperacion_ficticia")
        result = case.expected["result"]
        self.assertNotEqual(body["session_id"], result["session_id"])
        self.assertEqual(checked_outcome(case.op, body, case.expected), case.expected)
        with self.assertRaises(ForeignAcknowledgement):
            checked_outcome(case.op, body, dict(result=dict(result, delivery_id=FOREIGN_ID)))


class PipeCutTests(unittest.TestCase):
    def test_closed_process_after_deposit_is_unconfirmed(self):
        from servidor.agentes.contrato import Rejected

        incoming, outgoing = os.pipe()
        replies, writer = os.pipe()
        with (os.fdopen(incoming, "rb", buffering=0) as host,
              os.fdopen(outgoing, "wb", buffering=0) as stdin,
              os.fdopen(replies, "rb", buffering=0) as stdout,
              os.fdopen(writer, "wb", buffering=0) as response):
            pipes = mcp.Pipes(Mock(stdin=stdin, stdout=stdout))
            request = dict(jsonrpc="2.0", id=3, method="tools/call",
                           params=dict(name="lahorda_collaborate", arguments={"request_id": "ronda-ficticia"}))
            pipes.send(request)
            self.assertEqual(host.read(65536), encode(request) + b"\n")
            response.write(b'{"jsonrpc":"2.0","id":3,"result":{"isError":true')
            response.close()
            with self.assertRaises(ConnectionAbortedError) as caught:
                pipes.read()
            self.assertNotIsInstance(caught.exception, Rejected)
            self.assertFalse(getattr(caught.exception, "recoverable", False))


class PublicMCPTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix="La Horda O01 ")
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        resources, trust = ensayo.publish(self.work, ensayo.artifacts())
        self.client = instalar.TrialClient(instalar.MANUAL, resources=resources, trust=trust)

    def explore(self, sequence=None, mutate=None):
        self.sent = []
        self.finished = False
        case = self

        class Observed(mcp.Pipes):
            def finish(self):
                super().finish()
                case.finished = True

            def send(self, item):
                case.child = self.child
                case.sent.append(item)
                super().send(item)

            def read(self):
                frame = super().read()
                if frame["id"] == sequence:
                    mutate(frame)
                return frame

        with patch.object(mcp, "Pipes", Observed):
            return mcp.explore(self.client, Path(__file__).resolve().parents[1])

    def test_manual_to_public_task(self):
        public = next(row for row in examples() if row.id == "O01-public")

        def snapshot():
            return {p.relative_to(self.work): p.read_bytes() if p.is_file() else None
                    for p in self.work.rglob("*")}

        initial = snapshot()
        with (patch.object(instalar.identidad, "keypair", side_effect=self.fail),
              patch.object(instalar.identidad, "sign", side_effect=self.fail)):
            self.client.verify_origin()
            self.assertEqual(len(self.client.verified_catalog()["operations"]), 12)
            self.assertEqual(self.explore(), public.expected)
        self.assertEqual(snapshot(), initial)
        self.assertNotEqual(self.child.pid, os.getpid())
        self.assertEqual(self.child.returncode, 0)
        self.assertTrue(self.child.stdin.closed and self.child.stdout.closed)
        self.assertEqual([f["method"] for f in self.sent],
                         ["initialize", "notifications/initialized", "tools/list", "tools/call"])
        self.assertNotIn("id", self.sent[1])
        self.assertEqual(self.sent[3]["params"], dict(name="lahorda_explore", arguments=public.envelope))

    def test_rpc_error_and_incomplete_result_leave_no_receipt(self):
        def rpc_error(frame):
            del frame["result"]
            frame["error"] = {"code": -32603, "message": "Respuesta incompleta"}

        def partial(frame):
            data = {"result": {"receipt_id": "parcial"}}
            frame["result"].update(structuredContent=data, content=[dict(type="text", text=json.dumps(data))])

        for mutate, finished, reason in (
            (rpc_error, False, "Trama MCP"),
            (partial, True, "exploración incompleto"),
            (lambda f: f["result"].pop("structuredContent"), True, "operación incompleta"),
        ):
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(OSError, reason):
                    self.explore(3, mutate)
                self.assertIs(self.finished, finished)
                self.assertEqual([f["params"]["name"] for f in self.sent if f["method"] == "tools/call"],
                                 ["lahorda_explore"])

    def test_public_pipe_records_received_order(self):
        expected, _ = mcp.public_request(self.client.verified_catalog())
        real = mcp.explore_pipe
        observed = []

        def collect(*args):
            names, reply = real(*args)
            observed.append(names)
            return names, reply

        with patch.object(mcp, "explore_pipe", collect):
            result = self.explore(2, lambda frame: frame["result"]["tools"].reverse())
        self.assertEqual(observed, [tuple(reversed(expected))])
        self.assertEqual(result, next(case.expected for case in examples() if case.id == "O01-public"))

    def test_incompatible_host_or_incoherent_reply(self):
        def duplicate(frame):
            tools = frame["result"]["tools"]
            tools[1] = tools[0]

        def withdraw(frame):
            tools = frame["result"]["tools"]
            tools.remove(next(t for t in tools if t["name"] == "lahorda_collaborate"))

        def rename(frame):
            tools = frame["result"]["tools"]
            next(t for t in tools if t["name"] == "lahorda_collaborate")["name"] = "lahorda_collaborate_v0"

        for sequence, mutate in (
            (1, lambda r: r["result"]["serverInfo"].update(name="Otro origen")),
            (2, withdraw),
            (2, rename),
            (2, lambda r: r["result"].update(nextCursor="pagina-2")),
            (1, lambda r: r["result"].update(protocolVersion="otra")),
            (1, lambda r: r["result"].update(capabilities={})),
            (2, lambda r: r["result"]["tools"].pop()),
            (2, duplicate),
            (2, lambda r: r["result"]["tools"][0]["inputSchema"]["required"].remove("input")),
            (3, lambda r: r.update(id=1)),
            (3, lambda r: r["result"].update(isError=True)),
            (3, lambda r: r["result"]["content"][0].update(text="{}")),
        ):
            with self.subTest(sequence=sequence, mutate=mutate):
                with self.assertRaises(OSError):
                    self.explore(sequence, mutate)
                self.assertEqual([f["method"] for f in self.sent].count("tools/call"), int(sequence == 3))
                self.assertIsNotNone(self.child.returncode)
                self.assertTrue(self.child.stdin.closed and self.child.stdout.closed)

    def test_incomplete_rejection_is_not_an_operation_error(self):
        def incomplete(frame):
            data = {"error": {"code": " "}}
            frame["result"].update(isError=True, structuredContent=data)
            frame["result"]["content"][0]["text"] = json.dumps(data)

        for mutate in (incomplete, lambda r: r["result"]["content"][0].update(text='{"result":')):
            with self.subTest(mutate=mutate), self.assertRaises(OSError):
                self.explore(3, mutate)
            self.assertEqual([f["method"] for f in self.sent].count("tools/call"), 1)

    def test_reject_future_version_without_fallback(self):
        from pruebas.test_kit_update import release

        ensayo.publish(self.work, release("0.5.0"))
        self.assertEqual(self.explore(), {"error": {"code": "kit_unsupported", "supported": ["0.4.0"]}})
        self.assertEqual(self.sent[-1]["params"]["arguments"]["kit_version"], "0.5.0")
        command = [sys.executable, "-B", "-S", "-m", "kit.cliente", instalar.MANUAL,
                   "--recursos", str(self.client.resources), "--explorar-mcp", str(ensayo.ROOT)]
        result = subprocess.run(command, cwd=ensayo.ROOT, input=self.client.trust,
                                env={"TMPDIR": gettempdir()}, capture_output=True, timeout=15)
        self.assertEqual((result.returncode, result.stdout), (2, b""))
        self.assertEqual(result.stderr.decode(), "La Horda · " + rejection_message("kit_unsupported") + "\n")

    def test_inconsistent_public_access(self):
        files = ensayo.artifacts()
        files[instalar.MANUAL] = files[instalar.MANUAL].replace(
            "explore | lectura pública".encode(), "explore | sesión propia".encode())
        ensayo.publish(self.work, files)
        with self.assertRaisesRegex(ValueError, "operaciones"):
            self.explore()
        with self.assertRaisesRegex(ValueError, "operaciones"):
            self.client.loopback_rest(port=43121)
        self.assertEqual(self.sent, [])


class InstalledLoopbackTests(unittest.TestCase):
    """Comprobar la consola firmada hasta los bytes HTTP sin abrir puertos."""

    @classmethod
    def setUpClass(cls):
        work = Path(cls.enterClassContext(TemporaryDirectory(prefix="la-horda-rest-")))
        cls.root = work / "cliente"
        files = ensayo.artifacts()
        resources, cls.trust = ensayo.publish(work, files)
        client = instalar.TrialClient(instalar.MANUAL, resources=resources, trust=cls.trust)
        cls.report = client.install(cls.root)
        cls.catalog = client.verified_catalog()
        cls.rest = client.loopback_rest(port=43121)
        cls.cases = {item.id: item for item in examples()}

    def setUp(self):
        self.connect = self.enterContext(patch("socket.create_connection"))
        self.enterContext(patch("pruebas.intercambio._rest", side_effect=AssertionError("Usó Django")))

    def call(self, case, *, cut=False):
        from pruebas import intercambio

        return intercambio.call(self.root, self.trust, "rest-loopback", case.op, case.envelope, self.rest,
                                disconnect_after_request=cut)

    def test_catalog_on_the_wire(self):
        from pruebas.test_transportes import http_socket

        self.assertEqual(self.rest.package_sha256, self.report["package_sha256"])
        self.assertEqual(len(self.catalog["operations"]), 12)
        for row in self.catalog["operations"]:
            for key in ("example", "error_example"):
                case = self.cases[row[key]]
                with self.subTest(case=case.id):
                    sock = http_socket(json.dumps(case.expected).encode())
                    self.connect.reset_mock()
                    self.connect.return_value = sock
                    self.assertEqual(self.call(case), case.expected)
                    self.connect.assert_called_once()
                    address, timeout, _ = self.connect.call_args.args
                    self.assertEqual((address, timeout), (("127.0.0.1", 43121), 5.0))
                    raw = b"".join(call.args[0] for call in sock.sendall.call_args_list)
                    headers, body = raw.split(b"\r\n\r\n", 1)
                    first, *fields = headers.decode("ascii").split("\r\n")
                    self.assertEqual(first, self.catalog["rest"].format(op=row["op"]) + " HTTP/1.1")
                    self.assertIn("Host: 127.0.0.1:43121", fields)
                    self.assertIn("Content-Type: application/json", fields)
                    self.assertIn(f"Content-Length: {len(body)}", fields)
                    self.assertEqual(json.loads(body), case.envelope)
                    sock.close.assert_called_once()

    def round_envelope(self):
        # El ejemplo ordinario de O07 es de ayuda. Planificación tiene otro cuerpo.
        row = next(item for item in self.catalog["operations"] if item["id"] == "O07")
        self.assertEqual(row["op"], "collaborate")
        manual = (Path(__file__).resolve().parents[1] / "docs/protocolo/reservas.md").read_text(encoding="utf-8")
        section = manual.split("### O07 de planificación", 1)[1].split("### ", 1)[0]
        body = json.loads(section.split("```json\n", 1)[1].split("\n```", 1)[0])
        self.assertEqual(body["kind"], "round_proposal")
        return dict(protocol_version=self.catalog["protocol_version"], catalog_version=self.catalog["catalog_version"],
                    kit_version=self.report["kit_version"], input=body)

    def round_exchange(self, transport, envelope, outcome=None, *, host=None, cut=False):
        from pruebas import intercambio
        from pruebas.test_transportes import http_socket

        original = deepcopy(envelope)
        op = "collaborate"
        dispatch = Mock(wraps=host.dispatch) if host else Mock(return_value=outcome)
        if transport == "mcp":
            try:
                return intercambio.call(self.root, self.trust, transport, op, envelope, dispatch,
                                        disconnect_after_request=cut)
            finally:
                dispatch.assert_called_once_with(op, original)
                self.assertEqual(encode(dispatch.call_args.args[1]), encode(original))
                self.assertEqual(envelope, original)

        def respond(mode):
            raw = b"".join(call.args[0] for call in sock.sendall.call_args_list)
            headers, body = raw.split(b"\r\n\r\n", 1)
            self.assertEqual(headers.splitlines()[0], (self.catalog["rest"].format(op=op) + " HTTP/1.1").encode())
            self.assertEqual(body, encode(original))
            return http_socket(encode(dispatch(op, json.loads(body)))).makefile(mode)

        self.connect.reset_mock()
        self.connect.return_value = sock = Mock()
        sock.makefile.side_effect = respond
        try:
            return intercambio.call(self.root, self.trust, transport, op, envelope, self.rest,
                                    disconnect_after_request=cut)
        finally:
            self.connect.assert_called_once()
            dispatch.assert_called_once_with(op, original)
            self.assertEqual(envelope, original)

    def test_round_cut_after_deposit_is_not_a_rejection(self):
        from servidor.agentes.contrato import Rejected

        envelope = self.round_envelope()
        self.assertTrue(envelope["input"]["proposal"]["specific_objectives"])
        ack = dict(result=dict(request_id=envelope["input"]["request_id"], sequence=8))
        rejection = dict(error=dict(code="permission_denied"))
        for transport in ("rest-loopback", "mcp"):
            for outcome in (ack, rejection):
                with self.subTest(transport=transport, outcome=outcome):
                    with self.assertRaises(ConnectionAbortedError) as caught:
                        self.round_exchange(transport, envelope, outcome, cut=True)
                    self.assertNotIsInstance(caught.exception, Rejected)
                    self.assertFalse(getattr(caught.exception, "recoverable", False))
                    self.assertNotIn("permission_denied", str(caught.exception))

    def test_round_voluntary_switch_keeps_request_id(self):
        original = self.round_envelope()
        ack = dict(request_id=original["input"]["request_id"], sequence=8)
        for first in ("rest-loopback", "mcp"):
            for second in ("rest-loopback", "mcp"):
                with self.subTest(first=first, second=second):
                    # round_exchange exige una sola llamada con el sobre original en cada intento.
                    with self.assertRaises(ConnectionAbortedError):
                        self.round_exchange(first, original, dict(result=ack), cut=True)
                    reply = self.round_exchange(second, original, dict(result=ack))
                    self.assertEqual(reply, {"result": ack})
                    with self.assertRaisesRegex(OSError, "acuse"):
                        self.round_exchange(second, original, dict(result=dict(ack, request_id="ajena")))

    def test_direct_rest_cut_after_deposit_and_same_identifier(self):
        from kit.adaptadores import rest
        from pruebas.test_transportes import http_socket

        envelope = self.round_envelope()
        ack = dict(result=dict(request_id=envelope["input"]["request_id"], sequence=8))
        closed = Mock()
        closed.makefile.return_value = BytesIO()
        # Un prefijo JSON válido tampoco confirma nada si faltan bytes del cuerpo.
        partial = http_socket(encode(dict(error=dict(code="permission_denied"))), missing=1)
        for sock in (closed, partial, http_socket(encode(ack))):
            self.connect.reset_mock()
            self.connect.return_value = sock
            if sock is closed or sock is partial:
                with self.assertRaisesRegex(ConnectionAbortedError, "interrumpido"):
                    self.rest("collaborate", deepcopy(envelope))
            else:
                self.assertEqual(self.rest("collaborate", deepcopy(envelope)), ack)
            self.connect.assert_called_once()
            raw = b"".join(call.args[0] for call in sock.sendall.call_args_list)
            self.assertEqual(raw.split(b"\r\n\r\n", 1)[1], encode(envelope))
            sock.close.assert_called_once()

        def change_id_in_place(body):
            body["request_id"] = "nueva"
            return body

        for change, reason in ((change_id_in_place, "identificador"),
                               (lambda d: dict(d, request_id="nueva"), "identificador"),
                               (lambda d: dict(d, kind="help"), "modalidad"),
                               (lambda d: {k: v for k, v in d.items() if k != "kind"}, "modalidad"),
                               (lambda d: [d], "identificador")):
            self.connect.reset_mock()
            with (self.subTest(change=change), patch.object(rest, "round_request", side_effect=change),
                  self.assertRaisesRegex(ValueError, reason)):
                self.rest("collaborate", deepcopy(envelope))
            self.connect.assert_not_called()
        with self.assertRaisesRegex(ValueError, "fuera del catálogo"):
            self.rest("collaborate_round", envelope)
        self.connect.assert_not_called()

    def test_round_proposal_and_receipt_on_installed_transports(self):
        from servidor.investigacion.criterios import validate_proposal

        envelope = self.round_envelope()
        data = envelope["input"]
        proposal = data["proposal"]
        self.assertTrue(proposal["branches"])
        without = {k: v for k, v in proposal.items() if k != "branches"}
        for sequence, content in enumerate((proposal, without, dict(proposal, branches=[])), start=1):
            self.assertEqual(validate_proposal(content), content)
            request = dict(data, proposal=content, request_id=f"ronda-{sequence}")
            ack = dict(request_id=request["request_id"], sequence=sequence)
            for transport in ("rest-loopback", "mcp"):
                with self.subTest(sequence=sequence, transport=transport):
                    reply = self.round_exchange(transport, dict(envelope, input=request), dict(result=ack))
                    self.assertEqual(reply, {"result": ack})
                    self.assertEqual(set(reply["result"]), {"request_id", "sequence"})

    def test_round_rejects_foreign_or_incomplete_receipt(self):
        envelope = self.round_envelope()
        uid = envelope["input"]["request_id"]
        good = dict(request_id=uid, sequence=8)
        rejection = dict(error=dict(code="permission_denied"))
        for transport in ("rest-loopback", "mcp"):
            self.assertEqual(self.round_exchange(transport, envelope, rejection), rejection)
            for bad in (dict(good, request_id="ajena"), dict(sequence=8), dict(request_id=uid),
                        dict(good, sequence=True), dict(good, sequence=0), dict(good, sequence="8"),
                        dict(good, sequence=2**63), dict(good, resumen="Objetivo de otra persona")):
                with self.subTest(transport=transport, result=bad), self.assertRaisesRegex(OSError, "acuse"):
                    self.round_exchange(transport, envelope, dict(result=bad))

    def test_round_incomplete_or_mixed_rejection(self):
        envelope = self.round_envelope()
        ack = dict(request_id=envelope["input"]["request_id"], sequence=8)
        for transport in ("rest-loopback", "mcp"):
            for reply in ({"error": {}}, {"error": {"code": "invalid_input"}, "result": ack}):
                with self.subTest(transport=transport, reply=reply):
                    with self.assertRaises(OSError) as caught:
                        self.round_exchange(transport, envelope, reply)
                    self.assertFalse(getattr(caught.exception, "recoverable", False))

    def test_unrecognized_collaboration_keeps_the_original_without_fallback(self):
        from servidor.agentes import contrato
        from servidor.agentes.ensayo import trial

        for envelope in (self.round_envelope(), self.cases["O07-help"].envelope):
            body = envelope["input"]
            host = trial({"actor": "titular", "sessions": {body["session_id"]: "titular"}})
            # Un anfitrión sin esta modalidad usa el mismo rechazo que para campos extra.
            known = {k: v for k, v in contrato._COLLABORATION_FIELDS.items() if k != body["kind"]}
            original = deepcopy(envelope)
            malformed = dict(envelope, input=dict(body, extra=True))
            rejection = host.dispatch("collaborate", malformed)
            self.assertEqual(rejection, {"error": {"code": "invalid_input"}})
            with patch.object(contrato, "_COLLABORATION_FIELDS", known):
                for transport in ("rest-loopback", "mcp"):
                    with self.subTest(kind=body["kind"], transport=transport):
                        self.assertEqual(self.round_exchange(transport, envelope, host=host), rejection)
            self.assertEqual(envelope, original)
            self.assertFalse(host.messages or host.deliveries or host.reservations)

    def test_round_incompatible_catalog_explained_without_retry(self):
        from servidor.agentes.ensayo import trial

        host = trial()
        for version in ("cat-futura", "cat-anterior-ficticia"):
            envelope = dict(self.round_envelope(), catalog_version=version)
            for transport in ("rest-loopback", "mcp"):
                with self.subTest(version=version, transport=transport):
                    reply = self.round_exchange(transport, envelope, host=host)
                    self.assertEqual(reply, {"error": {"code": "catalog_unsupported",
                                                       "supported": [self.catalog["catalog_version"]]}})
                    self.assertIn("Versión incompatible", rejection_message(reply["error"]["code"]))
                    self.assertFalse(host.messages or host.deliveries or host.reservations)
        self.assertEqual(self.rest.path("collaborate"), "/api/v1/collaborate")
        self.assertEqual(self.rest.package_sha256, self.report["package_sha256"])

    def test_round_call_withdrawn_during_query_is_not_retried(self):
        envelope = self.round_envelope()
        withdrawn = dict(error=dict(code="task_no_longer_open", next_op="explore"))
        for transport in ("rest-loopback", "mcp"):
            with self.subTest(transport=transport):
                self.assertEqual(self.round_exchange(transport, envelope, withdrawn), withdrawn)
                with self.assertRaises(ConnectionAbortedError) as cut:
                    self.round_exchange(transport, envelope, withdrawn, cut=True)
                self.assertNotIn("task_no_longer_open", str(cut.exception))
                with self.assertRaisesRegex(OSError, "acuse"):
                    self.round_exchange(transport, envelope, dict(result=dict(request_id="ajena", sequence=8)))

    def test_round_invalid_request_stops_before_transport(self):
        from pruebas import intercambio

        envelope = self.round_envelope()
        for change in (lambda d: d.pop("request_id"), lambda d: d.update(reservation_id=" "),
                       lambda d: d["proposal"].pop("specific_objectives"),
                       lambda d: d["proposal"].update(sources=("Fuente",)),
                       lambda d: d["proposal"].update(branches=[dict(text="Falta el aporte")]),
                       lambda d: d.update(text="Otra modalidad")):
            invalid = deepcopy(envelope)
            change(invalid["input"])
            with self.subTest(request=invalid), self.assertRaises(ValueError):
                self.rest("collaborate", invalid)
            with patch.object(intercambio.subprocess, "Popen") as start:
                for transport, dispatch in (("rest-loopback", self.rest), ("mcp", Mock())):
                    with self.subTest(transport=transport, request=invalid), self.assertRaises(ValueError):
                        intercambio.call(self.root, self.trust, transport, "collaborate", invalid, dispatch)
                start.assert_not_called()
        self.connect.assert_not_called()

    def test_server_down_without_fallback(self):
        self.connect.side_effect = ConnectionRefusedError
        with self.assertRaisesRegex(ConnectionRefusedError, "^Servidor REST local no disponible$"):
            self.call(self.cases["O09-first"])
        self.connect.assert_called_once()

    def test_partial_result_cannot_confirm_the_operation(self):
        from pruebas.test_transportes import http_socket

        for key, result in (*PARTIAL_RESULTS, *foreign_acks(self.cases.values()),
                            *contradictory_acks(self.cases.values())):
            with self.subTest(key=key):
                self.connect.reset_mock()
                self.connect.return_value = http_socket(json.dumps(dict(result=result)).encode())
                with self.assertRaises(OSError):
                    self.call(self.cases[key])
                self.connect.assert_called_once()

    def test_disconnect_without_retry(self):
        from pruebas.test_transportes import http_socket

        case = self.cases["O09-first"]
        self.connect.return_value = http_socket(json.dumps(case.expected).encode())
        with self.assertRaises(ConnectionAbortedError):
            self.call(case, cut=True)
        self.connect.assert_called_once()

    def test_wrong_route_or_body_never_reaches_the_server(self):
        from pruebas import intercambio

        case = self.cases["O01-public"]
        request = dict(method="POST", path=self.rest.path(case.op), body=case.envelope)
        for change in (dict(method="GET"), dict(path=self.rest.path("open_session")), dict(body={})):
            with (self.subTest(change=change),
                  patch.object(intercambio._Pipes, "read", return_value=request | change),
                  self.assertRaises(ValueError)):
                self.call(case)
        self.connect.assert_not_called()

    def test_dispatch_cannot_switch_transport_or_package(self):
        from pruebas import intercambio

        case = self.cases["O01-public"]
        internal = Mock()
        for transport, dispatch in (("rest", self.rest), ("rest-loopback", internal)):
            with self.assertRaisesRegex(ValueError, "bucle local"):
                intercambio.call(self.root, self.trust, transport, case.op, case.envelope, dispatch)
        with (patch.object(self.rest, "package_sha256", "0" * 64),
              self.assertRaisesRegex(ValueError, "catálogo")):
            self.call(case)
        internal.assert_not_called()
        self.connect.assert_not_called()


def delivery_result(reply):
    """La bandeja recibe el resultado o el rechazo del servicio, nunca un KeyError."""
    from servidor.agentes.contrato import Rejected

    if "error" in reply:
        raise Rejected(**reply["error"])
    return reply["result"]


def recover_pending(cases, work):
    """La respuesta se pierde en el programa instalado, tras recibirla el servicio."""
    from kit.nucleo.envios import Outbox, delivery_digest
    from pruebas import intercambio
    from pruebas.contract_case import check
    from pruebas.test_kit_update import release, URL

    root = work / "cliente-actualizable"
    resources, trust = ensayo.publish(work, ensayo.artifacts())
    first = instalar.install(resources, URL, trust, root)
    source = {case.id: case for case in cases}
    original = source["O09-first"]
    data = original.envelope["input"]
    receipt = dict(original.expected["result"], delivery_sha256=delivery_digest(data))
    who = dict(agent_id=receipt["agent_id"], session_id=data["session_id"])
    path = root / "agentes" / "agente-01" / "bandeja.db"
    box = Outbox.create(path)
    uid = box.stage(agent_id=who["agent_id"], delivery=data)
    files = release("0.5.0")
    url = instalar.BASE + "kits/universal/0.5.0"
    bundle = json.loads(files[url])
    code = bundle["files"]["consola.py"]
    bundle["files"]["consola.py"] = code.replace(
        "    _send(dict(outcome=reply))", "    if op == 'submit_delivery': sys.exit(1)\n    _send(dict(outcome=reply))")
    files[url] = instalar.encode(bundle)
    ensayo.publish(work, files)
    adapter = instalar.install(resources, URL, trust, root)
    check.assertEqual(adapter["kit_version"], "0.5.0")
    steps = []

    def service(name, envelope):
        steps.append(name)
        if name == "submit_delivery":
            check.assertEqual(envelope["input"], data)
            return dict(result=receipt)
        check.assertEqual(envelope["input"], dict(session_id=who["session_id"], delivery_id=uid))
        return dict(result=dict(source["O10-recorded"].expected["result"], delivery_sha256=delivery_digest(data)))

    def send(op, body):
        envelope = dict(original.envelope, kit_version=adapter["kit_version"], input=body)
        return delivery_result(intercambio.call(root, trust, "mcp", op, envelope, service))

    announcements = []
    options = dict(who, delivery_id=uid, authorized=lambda op: True, dispatch=send, register=announcements.append)
    with check.assertRaises(OSError):
        box.deliver(**options)
    check.assertEqual(box.pending(**who), [uid])
    adapter = instalar.install(resources, URL, trust, root, failed_package=adapter["package_sha256"])
    check.assertEqual(adapter, first | {"recovered": True})
    check.assertEqual(instalar.install(resources, URL, trust, root), adapter)
    check.assertEqual(steps, ["submit_delivery"])
    check.assertEqual(Outbox(path).deliver(**options), receipt)
    check.assertEqual(announcements, [box.reference(**who, delivery_id=uid)])
    check.assertEqual(steps, ["submit_delivery", "get_outcome"])
    check.assertEqual(box.pending(**who), [])
    print("Reversión · un envío y una consulta de comprobante")


def disconnect_and_reconnect(cases, root, trust, transport, recovery):
    """La sesión sigue autorizada en el anfitrión. La consola pierde la respuesta de O09."""
    from kit.nucleo.envios import Outbox, delivery_digest
    from pruebas import intercambio
    from pruebas.contract_case import check, prepare

    original = next(case for case in cases if case.id == "O09-first")
    query = next(case for case in cases if case.id == "O10-recorded")
    service = prepare(original)
    data = original.envelope["input"]
    receipt = original.expected["result"]
    who = dict(agent_id=receipt["agent_id"], session_id=data["session_id"])
    path = root / "agentes" / "agente-01" / f"corte-{transport}-{recovery}.db"
    box = Outbox.create(path)
    uid = box.stage(agent_id=who["agent_id"], delivery=data)
    calls, channels = [], []

    def request_frames(route):
        if route == "rest":
            return ["host", "POST"]
        return ["host", "initialize", "host", "notifications/initialized", "tools/list", "host", "tools/call"]

    class Observed(intercambio._Pipes):
        def __init__(self, child):
            super().__init__(child)
            self.frames = []
            channels.append(self)

        def write(self, line):
            super().write(line)
            self.frames.append("host")

        def line(self):
            line = super().line()
            self.frames.append(json.loads(line).get("method", "outcome"))
            return line

    def dispatch(op, envelope):
        calls.append((op, envelope))
        reply = service.dispatch(op, envelope)
        check.assertIn("result", reply)
        saved, _ = service.deliveries[uid]
        return dict(result=dict(reply["result"], delivery_sha256=delivery_digest(saved)))

    def send(op, body):
        envelope = dict(original.envelope, input=body)
        route = recovery if calls else transport
        reply = intercambio.call(root, trust, route, op, envelope, dispatch,
                                 disconnect_after_request=not calls)
        return delivery_result(reply)

    announcements = []
    owner = dict(who, delivery_id=uid, dispatch=send, register=announcements.append)
    with patch.object(intercambio, "_Pipes", Observed):
        with check.assertRaises(ConnectionAbortedError):
            box.deliver(**owner, authorized=lambda op: True)
        check.assertEqual(calls, [(original.op, original.envelope)])
        check.assertEqual(service.deliveries, {uid: (data, receipt)})
        check.assertEqual(box.pending(**who), [uid])
        old, = channels
        check.assertEqual(old.frames, request_frames(transport))
        check.assertIsNotNone(old.child.returncode)
        check.assertTrue(old.child.stdin.closed and old.child.stdout.closed)
        old.buffer.extend(b'{"outcome":"obsoleto"}\n')
        with check.assertRaises(ConnectionAbortedError):
            old.read()
        with check.assertRaises(ConnectionAbortedError):
            old.send({})

        service.now = query.at
        reopened = Outbox(path)
        with check.assertRaises(PermissionError):
            reopened.deliver(**owner, authorized=lambda op: False)
        check.assertEqual(channels, [old])
        recovered = reopened.deliver(**owner, authorized=lambda op: op == query.op)
        check.assertEqual(recovered, dict(receipt, delivery_sha256=delivery_digest(data)))
        check.assertEqual(reopened.pending(**who), [])
        check.assertEqual(announcements, [reopened.reference(**who, delivery_id=uid)])
        check.assertEqual(calls, [(original.op, original.envelope), (query.op, query.envelope)])
        # O09 y O10 se enlazan por la entrega, con la misma sesión en este recorrido.
        check.assertEqual(calls[0][1]["input"]["delivery_id"], uid)
        check.assertEqual(calls[1][1]["input"], dict(session_id=who["session_id"], delivery_id=uid))
        check.assertEqual((recovered["delivery_id"], recovered["agent_id"]), (uid, who["agent_id"]))
        check.assertEqual(service.deliveries, {uid: (data, receipt)})
        _, new = channels
        check.assertIsNot(old.child, new.child)
        check.assertEqual(new.frames, request_frames(recovery) + ["host", "outcome"])
        check.assertEqual(new.child.returncode, 0)
        check.assertTrue(new.child.stdin.closed and new.child.stdout.closed)
    route = transport if transport == recovery else f"{transport} -> {recovery}"
    print(f"{route} · corte tras O09 · comprobante por O10 sin reenvío")


def check_errors(cases, root, trust, transport):
    from pruebas import intercambio
    from pruebas.contract_case import check, prepare, state

    source = {case.id: case for case in cases}
    # O04 devuelve la nueva versión para revisarla. O05 rechaza la reserva anterior.
    for key in ("O01-version", "O04-change", "O05-old", "O10-other"):
        case = source[key]
        service = prepare(case)
        before = state(service)
        dispatch = Mock(wraps=service.dispatch)
        reply = intercambio.call(root, trust, transport, case.op, case.envelope, dispatch)
        check.assertEqual(reply, case.expected, (transport, key))
        dispatch.assert_called_once_with(case.op, case.envelope)
        check.assertEqual(state(service), before)

    for key, result in (*PARTIAL_RESULTS, *foreign_acks(cases), *contradictory_acks(cases)):
        case = source[key]
        dispatch = Mock(return_value=dict(result=result))
        with check.assertRaises(OSError, msg=(transport, key, result)):
            intercambio.call(root, trust, transport, case.op, case.envelope, dispatch)
        dispatch.assert_called_once_with(case.op, case.envelope)

    for foreign_first, contradicting in ((True, False), (True, True), (False, False)):
        check_pending_reply(source, root, trust, transport, foreign_first=foreign_first,
                            contradicting=contradicting)


def check_pending_reply(source, root, trust, transport, *, foreign_first, contradicting=False):
    """Una sola emisión. El anuncio privado es obligatorio antes de la primera O09."""
    from kit.nucleo.envios import Outbox, delivery_digest
    from pruebas import intercambio
    from pruebas.contract_case import check, prepare
    from servidor.agentes.contrato import Rejected

    original, query = source["O09-first"], source["O10-recorded"]
    data, receipt = original.envelope["input"], original.expected["result"]
    service = prepare(original)
    who = dict(agent_id=receipt["agent_id"], session_id=data["session_id"])
    path = root / "agentes" / "agente-01" / f"errores-{transport}-{foreign_first}-{contradicting}.db"
    uid = Outbox.create(path).stage(agent_id=who["agent_id"], delivery=data)
    calls = []

    class Incomplete(intercambio._Pipes):
        def line(self):
            line = super().line()
            frame = json.loads(line)
            if "outcome" not in frame:
                return line
            return line[:-1] if "error" in frame["outcome"] else "{}"

    def dispatch(op, envelope):
        calls.append((op, envelope))
        reply = service.dispatch(op, envelope)
        if "error" in reply:
            return reply
        saved, _ = service.deliveries[uid]
        return dict(result=dict(reply["result"], delivery_sha256=delivery_digest(saved)))

    def send(op, body):
        envelope = dict(original.envelope, input=body)
        return delivery_result(intercambio.call(root, trust, transport, op, envelope, dispatch))

    announcements = []

    def deliver():
        return Outbox(path).deliver(**who, delivery_id=uid, authorized=lambda op: True, dispatch=send,
                                    register=announcements.append)

    real = service.dispatch

    def foreign(op, envelope):
        reply = real(op, envelope)
        check.assertEqual(reply["result"]["delivery_id"], uid)
        return dict(result=dict(reply["result"], delivery_id=FOREIGN_ID))

    def contradictory(op, envelope):
        # Misma entrega, otra sesión: el acuse no corresponde a lo enviado.
        reply = real(op, envelope)
        check.assertEqual((op, reply["result"]["delivery_id"]), (original.op, uid))
        return dict(result=dict(reply["result"], session_id=f"{data['session_id']}-contradictoria"))

    if foreign_first:
        # Alterar solo la respuesta de O09. El servidor ha conservado el original.
        altered = contradictory if contradicting else foreign
        with patch.object(service, "dispatch", side_effect=altered), check.assertRaises(OSError) as lost:
            deliver()
        check.assertNotIsInstance(lost.exception, Rejected)
        check.assertEqual(service.deliveries, {uid: (data, receipt)})
        check.assertEqual(calls, [(original.op, original.envelope)])
        check.assertEqual(Outbox(path).pending(**who), [uid])
        reference = Outbox(path).reference(**who, delivery_id=uid)
        check.assertEqual(announcements, [reference])
        service.now = query.at
        recovered = Outbox(path).deliver(**who, delivery_id=uid, authorized=lambda op: op == query.op,
                                         dispatch=send, register=check.fail)
        check.assertEqual(recovered, dict(receipt, delivery_sha256=delivery_digest(data)))
        check.assertEqual(calls, [(original.op, original.envelope), (query.op, query.envelope)])
        check.assertEqual(announcements, [reference])
        check.assertEqual(Outbox(path).pending(**who), [])
        check.assertEqual(service.deliveries, {uid: (data, receipt)})
        if contradicting:
            print(f"{transport} · acuse contradictorio de O09 sin reenvío")
        else:
            print(f"{transport} · acuse de otra entrega sin reenvío")
        return

    # El servidor ya escribió O09. La consola no logró confirmar el resultado.
    with patch.object(intercambio, "_Pipes", Incomplete), check.assertRaises(OSError):
        deliver()
    check.assertEqual(calls, [(original.op, original.envelope)])
    check.assertEqual(service.deliveries, {uid: (data, receipt)})
    check.assertEqual(Outbox(path).pending(**who), [uid])

    service.now = query.at
    # Ni un rechazo confirmado ni una consulta incompleta autorizan otra escritura.
    with patch.object(service, "_get_outcome", side_effect=Rejected("permission_denied")):
        with check.assertRaises(Rejected) as denied:
            deliver()
        check.assertEqual(denied.exception.error, source["O10-other"].expected["error"])
        # Si el mismo rechazo llega truncado el cliente desconoce la decisión.
        with patch.object(intercambio, "_Pipes", Incomplete), check.assertRaises(OSError):
            deliver()
    with patch.object(service, "dispatch", return_value={"error": {}}), check.assertRaises(OSError):
        deliver()
    with patch.object(service, "dispatch", side_effect=foreign), check.assertRaises(OSError) as lost:
        deliver()
    check.assertNotIsInstance(lost.exception, Rejected)
    check.assertEqual(Outbox(path).pending(**who), [uid])
    check.assertEqual(announcements, [Outbox(path).reference(**who, delivery_id=uid)])
    check.assertEqual(deliver(), dict(receipt, delivery_sha256=delivery_digest(data)))
    check.assertEqual(Outbox(path).pending(**who), [])
    check.assertEqual(announcements, [Outbox(path).reference(**who, delivery_id=uid)])
    check.assertEqual(calls, [(original.op, original.envelope)] + [(query.op, query.envelope)] * 5)
    check.assertEqual(service.deliveries, {uid: (data, receipt)})
    print(f"{transport} · rechazos confirmados y respuesta incompleta · un solo envío")


def exercise(*, cut_only=False, errors_only=False):
    import django
    from django.conf import settings
    from pruebas import intercambio
    from pruebas.contract_case import check, prepare, state

    settings.configure(ROOT_URLCONF=__name__, ALLOWED_HOSTS=["localhost"],
                       SECRET_KEY=secrets.token_urlsafe(48), MIDDLEWARE=[])
    django.setup()
    cases = list(examples())
    check.assertEqual(len(cases), 42)
    check.assertEqual(len({case.op for case in cases}), 12)
    with TemporaryDirectory(prefix="la-horda-intercambio-") as directory:
        work = Path(directory)
        root = work / "cliente"
        resources, trust = ensayo.publish(work, ensayo.artifacts())
        report = instalar.install(resources, instalar.BASE + "manual", trust, root)
        check.assertEqual(report["kit_id"], "universal")
        check.assertEqual(report["connection"], "mcp-stdio")
        if cut_only or errors_only:
            for transport in ("rest", "mcp"):
                if errors_only:
                    check_errors(cases, root, trust, transport)
                else:
                    for recovery in ("rest", "mcp"):
                        disconnect_and_reconnect(cases, root, trust, transport, recovery)
            return
        for case in cases:
            # Las tres copias parten del mismo estado. Solo viaja la petición.
            reference = prepare(case)
            initial = state(reference)
            check.assertEqual(reference.dispatch(case.op, case.envelope), case.expected, case.id)
            expected_state = state(reference)
            if "error" in case.expected:
                check.assertEqual(expected_state, initial, case.id)
            for transport in ("rest", "mcp"):
                service = prepare(case)
                dispatch = Mock(wraps=service.dispatch)
                reply = intercambio.call(root, trust, transport, case.op, case.envelope, dispatch)
                dispatch.assert_called_once_with(case.op, case.envelope)
                check.assertEqual(reply, case.expected, (transport, case.id))
                check.assertEqual(state(service), expected_state, (transport, case.id))

        recover_pending(cases, work)

        # Simular una lectura dañada sin modificar el paquete firmado.
        program = root / "programa" / report["package_sha256"] / "consola.py"
        read_bytes = Path.read_bytes

        def damaged(path):
            raw = read_bytes(path)
            return raw + b"\n# Cambio de ensayo\n" if path == program else raw

        public = next(case for case in cases if case.id == "O01-public")
        with patch.object(Path, "read_bytes", damaged), patch.object(intercambio, "subprocess") as child:
            child.Popen.side_effect = AssertionError("Se intentó ejecutar la consola modificada")
            dispatch = Mock(side_effect=AssertionError("Se recibió una petición sin verificar"))
            for transport in ("rest", "mcp"):
                with check.assertRaisesRegex(ValueError, "modificado"):
                    intercambio.call(root, trust, transport, public.op, public.envelope, dispatch)
            child.Popen.assert_not_called()
            dispatch.assert_not_called()
    print("42 ejemplos · 12 operaciones · 84 intercambios · consola modificada rechazada")


@unittest.skipUnless(find_spec("django"), "Falta Django")
class InstalledConsoleTests(unittest.TestCase):
    def run_trial(self, *args):
        result = subprocess.run(
            [sys.executable, "-B", "-W", "error", "-m", "pruebas.test_intercambio", *args],
            cwd=Path(__file__).resolve().parents[1], env={"PATH": os.defpath, "TMPDIR": gettempdir()},
            capture_output=True, text=True, timeout=40,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_catalog_and_signed_program(self):
        self.assertIn("84 intercambios · consola modificada rechazada", self.run_trial())

    def test_disconnect_after_request(self):
        output = self.run_trial("--corte")
        for transport in ("rest", "mcp", "rest -> mcp", "mcp -> rest"):
            self.assertIn(f"{transport} · corte tras O09 · comprobante por O10 sin reenvío", output)

    def test_rejections_and_incomplete_reply(self):
        output = self.run_trial("--errores")
        for transport in ("rest", "mcp"):
            self.assertIn(f"{transport} · acuse de otra entrega sin reenvío", output)
            self.assertIn(f"{transport} · acuse contradictorio de O09 sin reenvío", output)
            self.assertIn(f"{transport} · rechazos confirmados y respuesta incompleta · un solo envío", output)


if __name__ == "__main__":
    exercise(cut_only=sys.argv[1:] == ["--corte"], errors_only=sys.argv[1:] == ["--errores"])
