"""I12. Comparar el adaptador instalado y sus efectos en copias de la misma P2."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from dataclasses import asdict
import errno
from io import BytesIO, StringIO
import json
from pathlib import Path
from shutil import copytree
from socketserver import TCPServer
import sys
from time import time
from unittest import SkipTest
from unittest.mock import Mock, patch
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer

from django.core.handlers.wsgi import WSGIHandler
from django.test import Client, override_settings

from kit import ensayo
from kit.adaptadores.respuestas import rejection_message
from kit.adaptadores.tuberias import encode
from kit.cliente import TrialClient, discover_leaves
from kit.nucleo.instalar import MANUAL
from pruebas import intercambio, recorrido_local as local
from pruebas.participacion_case import Participant
from pruebas.portal_case import check
from pruebas.recorrido_local_case import fingerprint, run
from pruebas.reserva_local_case import check_link
from servidor.agentes.transportes import bind_dispatch, create_rest_urls


class LocalServer(WSGIServer):
    """Escucha efímera sin resolver nombres de equipo."""
    allow_reuse_address = False
    timeout = 6

    def server_bind(self):
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address
        self.setup_environ()


class QuietHandler(WSGIRequestHandler):
    timeout = 5

    def log_message(self, format, *args):
        pass


class MemoryHTTP(WSGIServer):
    """Conectar http.client al mismo lector HTTP de WSGI mediante dos flujos de bytes."""

    def __init__(self):
        # No llamar a TCPServer.__init__, que abriría un socket incluso sin bind.
        self.server_name, self.server_port = "127.0.0.1", 43121
        self.setup_environ()

    def exchange(self, send):
        request, response = BytesIO(), BytesIO()

        def read_reply(mode):
            check.assertEqual(mode, "rb")
            peer = Mock()
            peer.makefile.return_value = BytesIO(request.getvalue())
            peer.sendall.side_effect = response.write
            QuietHandler(peer, ("127.0.0.1", 0), self)
            return BytesIO(response.getvalue())

        with patch("socket.create_connection") as connect:
            client = connect.return_value
            client.sendall.side_effect = request.write
            client.makefile.side_effect = read_reply
            result = send()
            connect.assert_called_once()
            check.assertEqual(connect.call_args.args[0], (self.server_name, self.server_port))
            client.makefile.assert_called_once_with("rb")
            return result


def listen():
    try:
        return LocalServer(("127.0.0.1", 0), QuietHandler)
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EPERM):
            raise SkipTest(f"Permiso de socket TCP denegado en 127.0.0.1 ({exc.errno})") from exc
        raise


def http_exchange(server, send, receive):
    """Solo el hilo principal atiende la petición y usa la conexión SQLite del ensayo."""
    class Routes:
        urlpatterns = create_rest_urls(receive)

    # URLconf efímero sin sesiones web. La prueba de la operación no viaja por HTTP.
    with override_settings(ROOT_URLCONF=Routes, ALLOWED_HOSTS=["127.0.0.1"], MIDDLEWARE=[]):
        server.set_app(WSGIHandler())
        if isinstance(server, MemoryHTTP):
            return server.exchange(send)
        with ThreadPoolExecutor(max_workers=1) as worker:
            response = worker.submit(send)
            server.handle_request()
            return response.result(timeout=10)


class Visitor(Participant):
    """Conservar la respuesta del servicio aun si se corta la tubería antes de confirmarla."""

    def exchange(self, transport, op, envelope, dispatch):
        received = []

        def receive(name, body):
            # Incluso en el bucle local solo se admite una vez el encargo firmado.
            check.assertFalse(received)
            check.assertEqual((name, encode(body)), (op, encode(envelope)))
            result = dispatch(name, body)
            received.append(result)
            return result

        def send():
            return intercambio.call(self.root, self.trust, transport, op, envelope,
                                    self.rest if self.server else receive,
                                    disconnect_after_request=self.cut)

        try:
            reply = http_exchange(self.server, send, receive) if self.server else send()
        finally:
            if received:
                self.trace.append((op, envelope, received[0]))
        check.assertEqual(received, [reply])
        return reply

    def retry(self, op, **fields):
        """Perder la respuesta, firmar de nuevo y recuperar el mismo resultado."""
        before = len(self.trace)
        self.cut = True
        try:
            with check.assertRaises(ConnectionAbortedError):
                self.action(op, **fields)
        finally:
            self.cut = False
        check.assertEqual(len(self.trace), before + 1)
        # El servicio confirmó la operación antes de perder la respuesta.
        check.assertEqual(self.trace[before][2].keys(), {"result"})
        result = self.action(op, **fields)
        check.assertEqual(self.trace[before], self.trace[before + 1])
        return result


def journey(project, leaf, guest, transport, instant, server):
    from pruebas.reserva_local import admit
    from pruebas.round_case import sample_admin
    from servidor.administracion.observatorio import tracking_usage
    from servidor.agentes.consumo import coverage
    from servidor.agentes.models import FounderEvent
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.acciones import timeline

    guest.trace, guest.cut, guest.transport, guest.server = [], False, transport, server
    if server:
        guest.rest = guest.client.loopback_rest(port=server.server_port)
    guest.host = ConnectedTrial(project.pk, leaf["event_id"], clock=lambda: instant)
    # Participant.call añade la prueba de cada operación después de fijar el destino.
    guest.host.dispatch = bind_dispatch(guest.host.dispatch, project_id=project.pk, event_id=leaf["event_id"])
    rows = timeline(project.pk)
    start = rows.last().sequence
    task, version = leaf["task_id"], leaf["task_version"]
    public = guest.call("explore", {"scope": "public"})
    check.assertEqual((public["project_id"], public["question_id"]), (project.pk, "P2"))
    check.assertIn(task, public["open_task_ids"])
    sid = guest.open_session(specialty=leaf["skill"])
    guest.session, link = admit(guest.host, leaf, dict(agent_id=guest.agent_id, session_id=sid))

    guest.action("select_task", task_id="otra-hoja", known_task_version=version, expected="permission_denied")
    stale = guest.action("select_task", task_id=task, known_task_version="t0")
    check.assertEqual(stale, dict(task_version=version, target_version=leaf["target_version"],
                                  reservation_id=None, recheck_required=True))
    offer = guest.action("select_task", task_id=task, known_task_version=version)
    check.assertEqual(offer["channel_id"], leaf["event_id"])
    spot = dict(task_id=task, role=offer["role"], slot_id=offer["slot_ids"][0])
    guest.action("reserve_task", **spot, task_version="t0", expected="reservation_changed")
    check.assertEqual(guest.trace[-1][2], {"error": dict(code="reservation_changed", next_op="select_task")})
    lease = guest.retry("reserve_task", **spot, task_version=version)
    rid = lease["reservation_id"]
    check.assertEqual(lease["tracking_url"], link)
    tokens = dict(confirmed=0, source="kit", pending=0)
    guest.action("close_session", tokens=tokens, expected="open_reservations")

    progress = dict(reservation_id=rid, progress_id="avance-salas", source_ids=[], pending=[],
                    finding="Avance privado de la sala", doubt="Falta cotejar el horario.",
                    next_step="Consultar el registro semanal.")
    saved = guest.retry("save_progress", **progress)
    check.assertEqual(saved["progress_id"], progress["progress_id"])
    guest.action("save_progress", **dict(progress, finding="Otro dato"), expected="progress_conflict")
    guest.action("release_task", reservation_id=rid, progress_id="otro", expected="progress_mismatch")
    released = guest.retry("release_task", reservation_id=rid, progress_id=saved["progress_id"])
    check.assertEqual(released["status"], "released")
    guest.action("save_progress", **progress, expected="reservation_released")
    closed = guest.action("close_session", tokens=tokens)
    check.assertEqual(closed, dict(status="closed", offer="withdrawn", tokens=tokens,
                                  summary=dict(progress_id=saved["progress_id"], tracking_url=link,
                                               access="read_only")))
    guest.action("close_session", tokens=tokens, expected="session_closed")

    check.assertEqual(list(rows.filter(sequence__gt=start).values_list("kind", flat=True)),
                      ["study.start", "channel.join", "market.reserve", "handoff.progress", "market.release",
                       "usage.declared"])
    check.assertEqual(rows.get(kind="usage.declared").data["tokens"], tokens)
    session = tracking_usage(project.pk, rows.get(kind="channel.join").pk, user=sample_admin())
    check.assertEqual((session["declared"], session["by_source"], session["level"],
                       session["unreported_reservations"]), (tokens, {}, "unknown", 1))
    check.assertEqual(check_link(project, leaf, link), guest.agent_id)
    counts = coverage(project.pk)
    check.assertEqual(counts["unreported"], dict(active=0, expired=0, released=1, superseded=0))
    check.assertEqual((counts["volunteers"]["runs"], counts["by_source"], FounderEvent.objects.count()), (0, {}, 0))
    check.assertEqual((counts["founders"]["runs"], counts["founder_reserved_tokens"]), (0, 0))

    # Mismo reloj, kit, identidad y base. Solo cambian los tres identificadores generados.
    identifiers = {sid: "sesión", rid: "reserva", link: "seguimiento"}

    def normalize(value):
        if isinstance(value, dict):
            return {key: normalize(item) for key, item in value.items()}
        if isinstance(value, (tuple, list)):
            return [normalize(item) for item in value]
        return identifiers.get(value, value)

    codes = [reply["error"]["code"] for _, _, reply in guest.trace if "error" in reply]
    check.assertEqual(codes, ["permission_denied", "reservation_changed", "open_reservations",
                              "progress_conflict", "progress_mismatch", "reservation_released", "session_closed"])
    messages = [[rejection_message(code, lang) for code in codes] for lang in ("es", "en")]
    check.assertEqual(len({text for group in messages for text in group}), 2 * len(codes))
    return normalize(guest.trace), messages


def compare(base, server=None):
    from pruebas.cliente_local import participate

    source = base / "salas"
    resources, trust = ensayo.publish(base, ensayo.artifacts())
    reader = TrialClient(MANUAL, resources=resources, trust=trust)
    with local.open_trial(source, initialize=True) as project:
        from servidor.investigacion.acciones import timeline

        rows = timeline(project.pk)
        before = list(rows.values())
        origin, menu = discover_leaves(reader, project.pk, local.offers)
        chosen = asdict(menu.choose("P2", refresh=lambda: local.offers(project.pk)))
        view = local.available(project, "es")
        leaf = local.select_leaf(view, "P2")
        check.assertEqual(chosen, {key: leaf[key] for key in chosen})
        # El lector explora sin instalación. Probar también que su lista de
        # operaciones no le abre la puerta de participación por ninguna vía.
        destination = base / "lector"
        for via in ("mcp", "rest"):
            for operations in (["explore"], ["explore", "open_session"]):
                with check.assertRaisesRegex(PermissionError, "solo admite"):
                    participate(dict(leaf=chosen, manual=MANUAL, resources=resources, offers=view,
                                     publisher=trust.decode("ascii"), destination=destination,
                                     transport=via, operations=operations))
        check.assertFalse(destination.exists())
        check.assertEqual(list(rows.values()), before)
    guest = Visitor(resources, trust, base / "kit", "Nube")
    check.assertEqual(guest.info["package_sha256"], origin["package_sha256"])
    instant = int(time())
    traces = []
    if isinstance(server, MemoryHTTP):
        label = "HTTP en memoria"
    elif server:
        label = "HTTP por TCP en 127.0.0.1"
    else:
        label = "REST interno de Django"
    other = "rest-loopback" if server else "rest"
    for transport in ("mcp", other):
        folder = copytree(source, base / transport)
        http = server if transport == "rest-loopback" else None
        # Ninguna vía puede sustituir al adaptador elegido.
        forbid_rest = (patch("pruebas.intercambio._rest", side_effect=AssertionError("REST interno"))
                       if transport != "rest" else nullcontext())
        forbid_mcp = (patch("servidor.agentes.transportes.serve_mcp", side_effect=AssertionError("MCP"))
                      if transport != "mcp" else nullcontext())
        with local.open_trial(folder, write=True) as project, forbid_rest, forbid_mcp:
            traces.append(journey(project, leaf, guest, transport, instant, http))
    check.assertEqual(encode(traces[0]), encode(traces[1]))
    operations, messages = traces[0]
    print(f"P2 · MCP por tuberías y {label} · {len(operations)} operaciones · "
          f"{len(messages[0])} rechazos ES/EN · 3 reintentos · 1 reserva")


def rest_cli(folder, options):
    """Observar los POST efectivos de la consola, además del rótulo del transporte."""
    output, paths = StringIO(), []
    post = Client.post

    def observe(client, path, data, **kwargs):
        paths.append(path)
        check.assertEqual(kwargs["content_type"], "application/json")
        check.assertEqual(data.keys(), local.VERSIONS.keys() | {"input"})
        check.assertTrue({"nonce", "signature", "reviewed_open", "proof"}.isdisjoint(data["input"]))
        return post(client, path, data, **kwargs)

    with (patch.object(sys, "argv", ["recorrido_local", str(folder), *map(str, options)]),
          patch.object(Client, "post", observe), redirect_stdout(output),
          patch("servidor.agentes.transportes.serve_mcp", side_effect=AssertionError("Usó MCP")),
          patch("socket.socket", side_effect=AssertionError("Abrió un socket"))):
        check.assertEqual(local.main(), 0)
    check.assertEqual(paths, ["/api/v1/" + op for op in ("explore", "open_session", "select_task", "reserve_task",
                                                         "save_progress", "release_task", "close_session")])
    check.assertEqual(output.getvalue().count("/seguimiento/"), 1)
    return json.loads(output.getvalue())


def cli(base):
    folder, kit = base / "salas", base / "kit"
    view = run(folder, "--iniciar", "--json")
    before = fingerprint(folder / "history.db")
    run(folder, "--transporte", "rest", status=2)
    run(folder, "--hoja", "P2", "--reservar", kit, "--transporte", "rest-loopback", status=2)
    check.assertEqual(fingerprint(folder / "history.db"), before)
    check.assertFalse(kit.exists())
    leaves = {row["question_id"]: row for row in view["leaves"]}
    check.assertEqual(set(leaves), {"P2", "P3"})

    def reserve(room, question, transport, label):
        leaf = leaves[question]
        options = ("--hoja", question, "--reservar", kit, "--transporte", transport, "--json")
        result = run(room, *options) if transport == "mcp" else rest_cli(room, options)
        check.assertEqual((result["transport"], result["reservation"], result["status"]), (label, "released", "closed"))
        check.assertEqual((result["task_id"], result["target_version"]), (leaf["task_id"], leaf["target_version"]))
        link = result["tracking_url"]
        with local.open_trial(room) as project:
            check_link(project, leaf, link)
        tracking = run(room, "--seguimiento", link, "--json")
        check.assertEqual(tracking, dict(project_id=view["project_id"], question_id=question,
                                         version=leaf["version"], alias="Nube", tracking_url=link,
                                         publications=0, access="read_only"))
        return {key: value for key, value in result.items() if key not in ("transport", "tracking_url")}

    copy = copytree(folder, base / "salas-rest")
    check.assertEqual(reserve(folder, "P2", "mcp", "mcp-stdio"), reserve(copy, "P2", "rest", "rest-django"))
    reserve(folder, "P3", "rest", "rest-django")
    print("Consola · P2 · mcp-stdio y rest-django · seguimiento tras el cierre")


def cli_errors(base):
    """Comparar el diagnóstico visible tras O05 y una respuesta perdida del kit."""
    from servidor.agentes.contrato import Rejected

    source = base / "salas"
    with local.open_trial(source, initialize=True):
        from servidor.agentes import mercado
        from servidor.investigacion.acciones import timeline

    original = intercambio.call
    for transport in ("mcp", "rest"):
        for language, expected in (("es", "La reserva ha cambiado"), ("en", "The reservation changed"),
                                   ("es", None)):
            # La misma P2 en cada ejecución. Un corte deja una reserva efectiva,
            # el rechazo explícito deja la plaza libre.
            lost = expected is None
            folder = copytree(source, base / (transport + ("-corte" if lost else "-" + language)))
            calls = []

            def observe(root, trust, via, op, envelope, dispatch, **options):
                check.assertEqual(via, transport)
                calls.append(op)
                if lost and op == "reserve_task":
                    options["disconnect_after_request"] = True
                return original(root, trust, via, op, envelope, dispatch, **options)

            failure = Rejected("reservation_changed", next_op="select_task", detail="dato privado de ensayo")
            reserve = nullcontext() if lost else patch.object(mercado, "reserve_task", side_effect=failure)
            options = ["recorrido_local", str(folder), "--hoja", "P2", "--reservar", str(base / "kit"),
                       "--idioma", language, "--transporte", transport, "--json"]
            out, err = StringIO(), StringIO()
            with (patch.object(sys, "argv", options), redirect_stdout(out), redirect_stderr(err),
                  patch.object(intercambio, "call", observe), reserve):
                check.assertEqual(local.main(), 1 if lost else 2)
            check.assertEqual(calls, ["explore", "open_session", "select_task", "reserve_task"])
            check.assertEqual(out.getvalue(), "")
            if lost:
                check.assertIn("Ensayo sin confirmar", err.getvalue())
                check.assertIn("mcp-stdio" if transport == "mcp" else "rest-django", err.getvalue())
                check.assertNotIn("La reserva ha cambiado", err.getvalue())
            else:
                check.assertIn(expected, err.getvalue())
                message = rejection_message(failure.error["code"], language)
                check.assertEqual(err.getvalue(), f"La Horda · {message}\n")
            with local.open_trial(folder) as project:
                check.assertEqual(timeline(project.pk).filter(kind="market.reserve").count(), int(lost))
    print("P2 · O05 por MCP y REST interno · 4 rechazos ES/EN · 2 cortes sin reenvío")


if __name__ == "__main__":
    root, mode = Path(sys.argv[1]), sys.argv[2]
    if mode == "cli":
        cli(root)
    elif mode == "errors":
        cli_errors(root)
    elif mode in ("http", "django", "memory"):
        try:
            context = listen() if mode == "http" else nullcontext(MemoryHTTP() if mode == "memory" else None)
        except SkipTest as exc:
            print(exc)
            sys.exit(77)
        sockets = (nullcontext() if mode == "http" else
                   patch("socket.socket", side_effect=AssertionError("Se intentó abrir un socket")))
        with context as server, sockets:
            compare(root, server)
    else:
        raise SystemExit("Modo de ensayo desconocido")
