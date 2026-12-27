"""Relevo de una hoja entre procesos, con origen voluntario o fundador.

J34, en la base de ensayo compartida por el supervisor y los procesos del kit:
    LA_HORDA_BASE_RESERVADA=postgresql:SERVIDOR:PUERTO/test_... \
    python -B -m pruebas.relevo_hoja_case --fundador RAIZ

LA_HORDA_BASE_RESERVADA identifica la base reservada por el supervisor:
postgresql:servidor:puerto/nombre o sqlite:/ruta/absoluta. Es obligatoria en
ambos recorridos (exercise y exercise_founder), también cuando los invoca
pruebas.test_portal desde una copia temporal: el ejecutor debe exportarla.
Se valida antes de fijar el origen del ensayo, es decir, antes de crear
perfiles, lanzar procesos o escribir. Sin ella, o si no coincide, no se
escribe nada.

La entrada es un objeto JSON con leaf (hoja del catálogo) y founder_id (J29).
Se parte de una cesión ya registrada. Con --preparar al final, el perfil
autorizado de RAIZ/fundador realiza primero el turno de origen por REST.
RAIZ/tercera debe estar libre en ambos casos. El ensayo requiere una base
compartida entre procesos (PostgreSQL de prueba o un archivo SQLite).

Contratos del destino y del relevo sin Django, base ni procesos:
    python -B -m unittest pruebas.relevo_hoja_case
El recorrido también se ejecuta con el caso de reserva local en SQLite.
Para repetirlo por separado, con base y perfiles nuevos:
    python -B -m pruebas.reserva_local_case --fundador
"""

from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from hashlib import sha256
from html import unescape
import json
import os
from pathlib import Path
from select import select
import subprocess
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

check = TestCase()


def _connection():
    """Las comprobaciones con datos ficticios no requieren instalar el servidor."""
    from django.db import connection

    return connection


def _child_kit():
    """Validar la base de cada proceso antes de permitir operaciones del kit."""
    if "DJANGO_SETTINGS_MODULE" in os.environ:
        import django
        django.setup()
    else:
        # El supervisor de reserva_local_case creó la base SQLite. Abrir
        # solamente su archivo existente, sin migrar ni inicializar otro.
        from pruebas.portal_case import _configure
        path = Path(os.environ["TMPDIR"]) / "history.db"
        _reserved_db("sqlite", str(path))
        check.assertTrue(path.is_file() and not path.is_symlink())
        _configure(path.parent)
    _trial_db(child=True)
    from kit import planificar

    return planificar


def cut(expected_transport=None):
    """Interrumpir el proceso del kit justo tras confirmar en la base, sin devolver la respuesta."""
    planificar = _child_kit()
    from kit.nucleo.envios import Outbox
    from servidor.agentes.turno_local import _Profile

    connection = _connection()
    operation = _Profile.operation
    operations = []

    def intercept(member, transport):
        if expected_transport is not None:
            check.assertEqual(transport, expected_transport)
        original = operation(member, transport)

        def call(op, *args, **kwargs):
            if op == "close_session":
                check.assertFalse(connection.in_atomic_block)
                os._exit(81)
            result = original(op, *args, **kwargs)
            operations.append(op)
            return result
        return call

    def lost(db, row, receipt):
        check.assertFalse(connection.in_atomic_block)
        check.assertEqual(receipt["reception"], "recorded")
        if expected_transport is not None:
            steps = ("reserve_task", "save_progress")
            check.assertEqual(tuple(op for op in operations if op in steps), steps)
        os._exit(82)

    with patch.object(_Profile, "operation", intercept), patch.object(Outbox, "_save", staticmethod(lost)):
        planificar.participate()


def _trial_target():
    """Distinguir bases homónimas y archivos sustituidos entre turnos."""
    connection = _connection()
    info = connection.settings_dict
    if connection.vendor == "sqlite":
        file = Path(info["NAME"]).stat()
        target = ("sqlite", file.st_dev, file.st_ino)
    else:
        # Django puede leer el mismo puerto como entero en el padre y texto en el hijo.
        target = (connection.vendor, info.get("HOST"), str(info.get("PORT")), info["NAME"])
    return sha256(json.dumps(target).encode()).hexdigest()


RESERVED_DB = "LA_HORDA_BASE_RESERVADA"
_trial_origin = ContextVar("trial_origin", default=None)


_POSTGRESQL_FORMAT = f"{RESERVED_DB} requiere postgresql:servidor:puerto/nombre para PostgreSQL"


def _reserved_postgresql(target):
    """servidor:puerto/nombre. El servidor puede ser una ruta de socket."""
    server, slash, name = target.rpartition("/")
    host, colon, port = server.rpartition(":")
    check.assertTrue(slash and colon and host.strip() and name.strip()
                     and port.isascii() and port.isdigit(), _POSTGRESQL_FORMAT)
    return host, port, name


def _reserved_db(vendor, name, host="", port=""):
    """La base la identifica el supervisor antes del ensayo, no este proceso.

    Formato: postgresql:servidor:puerto/nombre, por ejemplo
    postgresql:primero:5432/test_horda_j20, o sqlite:/ruta/absoluta/ensayo.sqlite3.
    En PostgreSQL el nombre solo no basta: dos servidores pueden tener bases
    homónimas. Este módulo nunca escribe la variable. Solo la hereda, de modo
    que los marcadores propios del proceso principal no bastan para autorizar
    un destino.
    """
    reserved = os.environ.get(RESERVED_DB, "")
    engine, sep, target = reserved.partition(":")
    check.assertTrue(sep and engine and target.strip() and "\0" not in reserved,
                     f"Falta {RESERVED_DB}=motor:destino con la base reservada por el supervisor "
                     "(postgresql:servidor:puerto/nombre o sqlite:/ruta/absoluta)")
    if engine == "sqlite" == vendor:
        check.assertTrue(Path(target).is_absolute(), f"{RESERVED_DB} requiere una ruta SQLite absoluta")
        same = Path(target).resolve() == Path(name).resolve()
    elif engine == "postgresql" == vendor:
        same = _reserved_postgresql(target) == (str(host or ""), str(port or ""), name)
    else:
        same = False
    check.assertTrue(same, "La base seleccionada no es la reservada por el supervisor")
    return reserved


def _trial_destination(*, child=False):
    """Solo se escribe en la base reservada de ensayo y en subprocesos ligados a ella."""
    from tempfile import gettempdir

    connection = _connection()
    info = connection.settings_dict
    name = str(info.get("NAME") or "")
    # Primero la identificación independiente (servidor, puerto y nombre), antes
    # de inspeccionar el destino o de que _same_trial fije el origen.
    _reserved_db(connection.vendor, name, info.get("HOST"), info.get("PORT"))
    configured = str((info.get("TEST") or {}).get("NAME") or "")
    # test_piloto crea dos directorios privados hermanos. La base está en
    # piloto-*, los perfiles del kit en TMPDIR. Exigir la instancia del piloto.
    pilot, profiles = Path.cwd(), Path(gettempdir()).resolve()
    local_pilot = (pilot.name.startswith("piloto-") and profiles.name.startswith("perfiles-")
                   and pilot.parent == profiles.parent and not pilot.stat().st_mode & 0o077
                   and (pilot / ".postgresql-ensayo/instancia").is_file())
    if connection.vendor == "sqlite":
        check.assertTrue(name and name != ":memory:" and not name.startswith("file:"),
                         "El relevo necesita un archivo SQLite compartido entre procesos")
        path = Path(name).resolve()
        trial = path.is_file() and (name == configured or profiles in path.parents
                                    or local_pilot and path == pilot / "prueba.db")
    elif connection.vendor == "postgresql":
        trial = bool(name) and (name == configured or name.startswith("test_"))
        if local_pilot and not trial:
            from herramientas.postgresql import Cluster
            params = Cluster(pilot).connection()
            trial = (info["HOST"], str(info["PORT"]), name) == (params["host"], str(params["port"]), params["dbname"])
    else:
        trial = False
    check.assertTrue(trial, "La base seleccionada no es de ensayo")
    # La forma del nombre no autoriza por sí sola. La reserva ya se validó arriba.
    marker = os.environ.get("LA_HORDA_ENSAYO")
    if child or marker is not None:
        check.assertEqual(marker, name, "El subproceso apunta a otra base")
    target = _trial_target()
    if child or "LA_HORDA_DESTINO_ENSAYO" in os.environ:
        check.assertEqual(os.environ.get("LA_HORDA_DESTINO_ENSAYO"), target,
                          "Cambió el archivo o el servidor de ensayo")
    origin = _trial_origin.get()
    if origin is not None:
        check.assertEqual((name, target), origin, "Cambió la base durante el relevo")
    return name, target


def _trial_db(*, child=False):
    return _trial_destination(child=child)[0]


@contextmanager
def _same_trial():
    """Fijar el destino ya autorizado antes de la primera operación del ensayo."""
    # Si la reserva falta o no coincide, falla aquí: el origen queda sin fijar.
    destination = _trial_destination()
    token = _trial_origin.set(destination)
    try:
        yield
    finally:
        _trial_origin.reset(token)


def environment(directory, action):
    trial, target = _trial_destination()
    return dict(os.environ, LA_HORDA_PERFILES=str(directory), LA_HORDA_KIT=action,
                LA_HORDA_ENSAYO=trial, LA_HORDA_DESTINO_ENSAYO=target,
                PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"],
                PYTHONDONTWRITEBYTECODE="1", PYTHONWARNINGS="error")


class TrialDestinationTests(TestCase):
    """Configuración ficticia. No se usa la conexión ni el entorno del supervisor."""

    def setUp(self):
        self.info = dict(NAME="test_j34", HOST="primero", PORT="5432")
        self.reserved = "postgresql:primero:5432/test_j34"
        self.env = {"PATH": "", RESERVED_DB: self.reserved}
        module = sys.modules[__name__]
        db = SimpleNamespace(vendor="postgresql", settings_dict=self.info)
        self.enterContext(patch.object(module, "_connection", return_value=db))
        self.enterContext(patch.object(module, "os", SimpleNamespace(environ=self.env, pathsep=os.pathsep)))

        def forbidden(*args, **kwargs):
            self.fail("Se lanzó un proceso sin validar el destino reservado")
        self.enterContext(patch.object(module, "subprocess", SimpleNamespace(run=forbidden, Popen=forbidden)))

    def test_markers_do_not_authorize(self):
        self.env.update(LA_HORDA_ENSAYO="test_j34", LA_HORDA_DESTINO_ENSAYO=_trial_target())
        del self.env[RESERVED_DB]
        for child in (False, True):
            with self.subTest(child=child), self.assertRaisesRegex(AssertionError, RESERVED_DB):
                _trial_db(child=child)
        self.env[RESERVED_DB] = "postgresql:primero:5432/test_otra"
        with self.assertRaisesRegex(AssertionError, "no es la reservada"):
            _trial_db()

    def test_reservation_names_server_and_port(self):
        for reserved, message in (("postgresql:test_j34", "servidor:puerto/nombre"),
                                  ("postgresql:primero/test_j34", "servidor:puerto/nombre"),
                                  ("postgresql::5432/test_j34", "servidor:puerto/nombre"),
                                  ("postgresql:primero:puerto/test_j34", "servidor:puerto/nombre"),
                                  ("postgresql:primero:5432/", "servidor:puerto/nombre"),
                                  ("postgresql:primero:5433/test_j34", "no es la reservada"),
                                  ("postgresql:segundo:5432/test_j34", "no es la reservada"),
                                  ("sqlite:/tmp/test_j34", "no es la reservada")):
            self.env[RESERVED_DB] = reserved
            with self.subTest(reserved=reserved), self.assertRaisesRegex(AssertionError, message):
                _trial_db()
        self.env[RESERVED_DB] = self.reserved
        self.assertEqual(_trial_db(), "test_j34")

    def test_postgresql_pilot_matches_its_cluster(self):
        """El nombre postgres solo se acepta en la instancia de la copia reservada."""
        from tempfile import TemporaryDirectory
        from herramientas.postgresql import Cluster

        with TemporaryDirectory(prefix="piloto-") as home, TemporaryDirectory(prefix="perfiles-") as profiles:
            pilot = Path(home).resolve()
            socket = pilot / ".postgresql-ensayo"
            socket.mkdir(mode=0o700)
            self.info.update(NAME="postgres", HOST=str(socket), PORT="49201")
            self.env[RESERVED_DB] = f"postgresql:{socket}:49201/postgres"
            params = dict(host=str(socket), port=49201, dbname="postgres")
            with (patch.object(Path, "cwd", return_value=pilot),
                  patch("tempfile.gettempdir", return_value=profiles),
                  patch.object(Cluster, "connection", return_value=params)):
                with self.assertRaisesRegex(AssertionError, "no es de ensayo"):
                    _trial_db()
                (socket / "instancia").touch()
                self.assertEqual(_trial_db(), "postgres")
                for field, value in (("host", "/otro"), ("port", 49202), ("dbname", "otra")):
                    with (self.subTest(field=field), patch.dict(params, {field: value}),
                          self.assertRaisesRegex(AssertionError, "no es de ensayo")):
                        _trial_db()

    def test_reserved_server_checked_before_any_operation(self):
        """Caso J34: reservado primero:5432/test_j34 y configurado segundo:5432/test_j34."""
        from tempfile import gettempdir

        root = Path(gettempdir()) / ("j34-" + uuid4().hex)
        routes = ((exercise_founder, (root, {}, "fundador")),
                  (exercise, (root, {}, None, None, None, None, None)))
        self.info["HOST"] = "segundo"
        for route, args in routes:
            # El decorador rechaza antes de que el cuerpo cree perfiles, lance procesos o escriba.
            with self.subTest(route=route.__name__), self.assertRaisesRegex(AssertionError, "no es la reservada"):
                route(*args)
            self.assertIsNone(_trial_origin.get())
        with self.assertRaisesRegex(AssertionError, "no es la reservada"), _same_trial():
            self.fail("El ensayo comenzó con otro servidor")
        with self.assertRaisesRegex(AssertionError, "no es la reservada"):
            run(root, "voluntario", guarded=True)
        with self.assertRaisesRegex(AssertionError, "no es la reservada"):
            recover_pair(root, {"leaf": {}}, {})
        self.assertFalse(root.exists())
        # Con el servidor correcto se supera la validación inicial y se fija el origen.
        self.info["HOST"] = "primero"
        with _same_trial():
            self.assertEqual(_trial_origin.get(), ("test_j34", _trial_target()))
        self.assertIsNone(_trial_origin.get())
        # Sin reserva, rechazo explícito en ambos recorridos.
        del self.env[RESERVED_DB]
        for route, args in routes:
            with self.subTest(route=route.__name__, reserved=None), self.assertRaisesRegex(AssertionError, RESERVED_DB):
                route(*args)
            self.assertIsNone(_trial_origin.get())
        self.assertFalse(root.exists())

    def test_same_name_on_another_host(self):
        """Aunque la reserva acompañe al cambio, el origen y los marcadores lo detectan."""
        moved = "postgresql:segundo:5432/test_j34"
        with _same_trial():
            child = environment("tercera", "trabajar")
            self.info["HOST"] = "segundo"
            self.env[RESERVED_DB] = moved
            with self.assertRaisesRegex(AssertionError, "Cambió la base"):
                environment("tercera", "recuperar")
        self.env.update(child)
        self.env[RESERVED_DB] = moved
        with self.assertRaisesRegex(AssertionError, "Cambió el archivo o el servidor"):
            _trial_db(child=True)
        self.info["HOST"] = "primero"
        self.env[RESERVED_DB] = self.reserved
        self.assertEqual(_trial_db(child=True), "test_j34")

    def test_port_in_parent_and_child(self):
        self.info["PORT"] = 5432
        with _same_trial():
            self.env.update(environment("tercera", "trabajar"))
        self.info["PORT"] = "5432"
        self.assertEqual(_trial_db(child=True), "test_j34")
        self.info["PORT"] = "5433"
        self.env[RESERVED_DB] = "postgresql:primero:5433/test_j34"
        with self.assertRaisesRegex(AssertionError, "Cambió el archivo o el servidor"):
            _trial_db(child=True)


def _command(interrupt, *, guarded=False):
    if interrupt or guarded:
        command = [sys.executable, "-B", "-m", "pruebas.relevo_hoja_case"]
        return command if interrupt else command + ["--participar"]
    return ["./piloto", "participar"]


def run(directory, action, *values, code=0, guarded=False):
    env = environment(directory, action)
    _connection().close()
    args = _command(code in (81, 82), guarded=guarded)
    output = subprocess.run(args, env=env, input="".join(json.dumps(v) + "\n" for v in values),
                            text=True, capture_output=True, timeout=30)
    check.assertEqual(output.returncode, code, output.stderr)
    check.assertNotIn("Traceback", output.stderr)
    if action == "vista-hoja" or code == 2:
        check.assertEqual(output.stdout, "")
        return output.stderr
    return json.loads(output.stdout)


def consult():
    """Esperar con la instalación abierta, antes de tomar el bloqueo de la bandeja."""
    planificar = _child_kit()
    from servidor.agentes.turno_local import _Profile

    connection = _connection()
    operation = _Profile.operation
    calls = []

    def observe(member, transport):
        dispatch = operation(member, transport)
        print(json.dumps([connection.vendor, member.host.project_id, member.host.event_id,
                          member.profile.agent_id, transport]), flush=True)
        check.assertEqual(sys.stdin.buffer.readline(), b"consultar\n")

        def call(op, body, **options):
            calls.append(op)
            result = dispatch(op, body, **options)
            if op == "get_outcome":
                check.assertEqual(calls, ["open_session", "get_outcome"])
                check.assertNotEqual(body["session_id"], result["session_id"])
                check.assertEqual(member.profile.agent_id, result["agent_id"])
                check.assertEqual(body["delivery_id"], result["delivery_id"])
                print(json.dumps([op, result["receipt_id"]]), flush=True)
                if transport == "mcp":
                    os._exit(84)  # Tras O10, antes de guardar o acusar el recibo.
            return result
        return call

    with patch.object(_Profile, "operation", observe):
        planificar.participate()
    check.assertEqual(calls, ["open_session", "get_outcome"])


def _check_binding(data, receipt, *, acknowledged):
    """El acuse solo puede cambiar de estado, nunca de titular, sesión ni recibo."""
    from servidor.agentes.models import DeliveryBinding

    binding = DeliveryBinding.objects.get(pk=data["request_id"])
    check.assertEqual((binding.agent_id, binding.session_id, str(binding.receipt_id)),
                      (data["identity"], receipt["session_id"], receipt["receipt_id"]))
    check.assertIs(binding.acknowledged, acknowledged)


def recover_pair(directory, data, receipt):
    """Ambos procesos ven el mismo proyecto. Se ordenan los cortes, sin copiar la clave."""
    connection = _connection()
    leaf = data["leaf"]
    with ExitStack() as stack:
        readers = {}
        for route in ("mcp", "rest"):
            env = environment(directory, "recuperar")
            connection.close()
            child = stack.enter_context(subprocess.Popen(
                [sys.executable, "-B", "-m", "pruebas.relevo_hoja_case", "--consulta"],
                env=env, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
            stack.callback(child.kill)
            child.stdin.write(json.dumps(dict(data, transport=route)) + "\n")
            child.stdin.flush()
            check.assertTrue(select([child.stdout], [], [], 20)[0], "Tiempo agotado al abrir la consulta")
            ready = child.stdout.readline()
            if not ready:
                check.fail(child.communicate(timeout=5)[1])
            check.assertEqual(json.loads(ready), [connection.vendor, leaf["project_id"], leaf["event_id"],
                                                 data["identity"], route])
            readers[route] = child
        check.assertNotEqual(readers["mcp"].pid, readers["rest"].pid)
        for route, child in readers.items():
            out, err = child.communicate("consultar\n", timeout=30)
            check.assertEqual(child.returncode, 84 if route == "mcp" else 0, err)
            trace, *response = out.splitlines()
            check.assertEqual(json.loads(trace), ["get_outcome", receipt["receipt_id"]])
            _check_binding(data, receipt, acknowledged=route == "rest")
            check.assertEqual(len(response), int(route == "rest"))
        return json.loads(response[0])


def _check_public(html, private):
    decoded = unescape(html)
    for value in private:
        check.assertFalse(value in html or value in decoded, "Dato del turno en la página pública")


def read_leaf(reader, leaf, question, *, private, links=()):
    """Abrir los dos destinos del kit en el portal público, sin la sesión del panel."""
    from django.test.html import parse_html
    from django.urls import reverse
    from pruebas.paginacion_case import one

    pid, qid = leaf["project_id"], leaf["question_id"]
    version = int(leaf["target_version"].removeprefix("V"))
    label = f"{qid} · v{version}"
    path = reverse("project", args=[pid])
    for field, anchor in (("tree_url", "ficha"), ("channel_url", "canal")):
        url = urlsplit(question[field])
        check.assertEqual((url.path, url.fragment), (path, anchor))
        reply = reader.get(question[field])
        check.assertEqual(reply.status_code, 200)
        check.assertTrue(reply.wsgi_request.user.is_anonymous)
        html = reply.content.decode()
        _check_public(html, private)
        doc = parse_html(html)
        selected = one(doc, id=anchor)
        check.assertIn(label, selected)
        if anchor == "ficha":
            check.assertIn(question["text"], one(doc, id="fila"))
            check.assertIn(question["text"], selected)
            for criterion in question["closure_criteria"]:
                check.assertIn(criterion, selected)
        else:
            check.assertIn("Canal de " + label, selected)
            if links:
                for link in links:
                    one(one(selected, id="relevo"), "a", href=link + "#entregas")
            else:
                check.assertNotIn('id="relevo"', html)
    params = dict(vista="arbol", pregunta=qid, version=version + 1)
    check.assertEqual(reader.get(path, params).status_code, 404)
    check.assertEqual(reader.get(path, dict(params, version=[version + 1, version])).status_code, 404)
    poll = reverse("channel_updates", args=[pid, qid, version])
    updated = reader.get(poll, dict(despues=0))
    check.assertIn(updated.status_code, (200, 204))
    check.assertTrue(updated.wsgi_request.user.is_anonymous)
    _check_public(updated.content.decode(), private)


def check_replies(directory, data, changes):
    """Una respuesta incoherente no debe dejar entrada, plaza ni referencia de turno."""
    from django.core.exceptions import PermissionDenied
    from kit.planificar import _client
    from servidor.agentes import hoja_local
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.turno_local import _Profile

    operation = _Profile.operation
    client = _client(directory / "distribucion")
    for action, fields, failure in (
            ("open_session", dict(in_sample=True), PermissionDenied),
            ("open_session", dict(agent_id="otra"), PermissionDenied),
            ("select_task", dict(channel_id="otro"), Rejected),
            ("reserve_task", dict(target_version="V999"), PermissionDenied)):
        seen = []

        def altered(member, transport):
            dispatch = operation(member, transport)

            def call(op, *args, **kwargs):
                reply = dispatch(op, *args, **kwargs)
                seen.append(op)
                return reply | fields if op == action else reply
            return call

        with patch.object(_Profile, "operation", altered), check.assertRaises(failure):
            hoja_local.participate(client, directory / "kit", data, review=lambda _: True, work=check.fail)
        check.assertEqual(seen[-1], action)
        check.assertFalse(changes.exists())
        check.assertFalse(list((directory / "kit").glob("agentes/*/turnos/" + data["request_id"])))


def _check_booking(leaf, joined, booking, link):
    """Acreditar el enlace propio mientras la plaza sigue ocupada."""
    check.assertEqual(joined.event_id, leaf["event_id"])
    check.assertEqual(booking.event_id, leaf["event_id"])
    check.assertEqual(booking.actor_id, joined.actor_id)
    check.assertLess(joined.sequence, booking.sequence)
    sid = booking.data["session_id"]
    check.assertEqual(link, f"/p/{leaf['project_id']}/seguimiento/{joined.pk}/")
    check.assertEqual(joined.data["session_key"], sha256(sid.encode()).hexdigest())
    check.assertEqual(booking.data["tracking_url"], link)
    check.assertIs(booking.data["released"], False)
    for name in ("task_id", "task_version", "target_version"):
        check.assertEqual(booking.data[name], leaf[name])


def check_turn(leaf, joined, booking, advance, released, link):
    """Vincular el avance y el enlace a la sesión que ocupó y liberó la plaza."""
    _check_booking(leaf, joined, booking, link)
    for row in (advance, released):
        check.assertEqual(row.event_id, leaf["event_id"])
        check.assertEqual(row.actor_id, joined.actor_id)
    check.assertLess(booking.sequence, advance.sequence)
    check.assertLess(advance.sequence, released.sequence)
    check.assertEqual(advance.data["join_sequence"], joined.sequence)
    check.assertEqual(advance.data["input"]["reservation_id"], booking.data["reservation_id"])
    for name in ("session_id", "slot_id", "role"):
        if name in released.data:
            check.assertEqual(released.data[name], booking.data[name])
    for name in ("tracking_url", "reservation_id", "task_id", "task_version", "target_version"):
        check.assertEqual(released.data[name], booking.data[name])
    check.assertIs(released.data["released"], True)


@contextmanager
def reserved(directory, data, *, cut_delivery=False, guarded=False):
    """Esperar la reserva real antes de enviar la segunda línea al kit instalado."""
    args = _command(cut_delivery, guarded=guarded)
    if cut_delivery:
        args.extend(["--corte", data["transport"]])
    with subprocess.Popen(args, env=environment(directory, "trabajar"), text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        try:
            child.stdin.write(json.dumps(data) + "\n")
            child.stdin.flush()
            check.assertTrue(select([child.stdout], [], [], 20)[0], "No llegó la reserva")
            line = child.stdout.readline()
            if not line:
                check.fail(child.communicate(timeout=5)[1])
            yield child, json.loads(line)
        finally:
            if child.poll() is None:
                child.kill()


def _origin(rows, leaf, founder_id):
    """Exigir el último turno completo de esta hoja, sin rescatar uno anterior."""
    previous = rows.filter(kind="market.reserve").last()
    advance = rows.filter(kind="handoff.progress").last()
    released = rows.filter(kind="market.release").last()
    check.assertIsNotNone(previous, "Falta la reserva de origen")
    check.assertIsNotNone(advance, "Falta el avance que se debe retomar")
    check.assertIsNotNone(released, "La plaza de origen sigue ocupada")
    joined = rows.get(kind="channel.join", sequence=advance.data["join_sequence"])
    link = previous.data["tracking_url"]
    check_turn(leaf, joined, previous, advance, released, link)
    if founder_id is not None:
        check.assertEqual(previous.actor_id, founder_id)
        check.assertIs(previous.data.get("founder"), True, "La reserva no acredita al fundador")
    saved = advance.data["input"]
    check.assertTrue(saved["progress_id"].strip())
    check.assertTrue(saved["next_step"].strip())
    return previous, advance, released


def _private_booking(booking):
    sid = booking.data["session_id"]
    return sid, sha256(sid.encode()).hexdigest(), booking.data["reservation_id"]


def _private_turn(booking, advance):
    saved = advance.data["input"]
    return (*_private_booking(booking), *(saved[k] for k in ("finding", "doubt") if saved.get(k)))


def _private_origin(request_id, booking, advance):
    """El extracto puede citar el avance, nunca la referencia privada de la llamada."""
    check.assertTrue(request_id)
    return (request_id, *_private_turn(booking, advance))


def _check_received(value, private):
    """Comprobar también los textos anidados y con comillas, ya decodificados."""
    if isinstance(value, dict):
        for key, item in value.items():
            _check_received(key, private)
            _check_received(item, private)
    elif isinstance(value, list):
        for item in value:
            _check_received(item, private)
    elif isinstance(value, str):
        check.assertFalse(any(secret in value for secret in private), "Dato privado del turno anterior")


def _deposited_text(accepted, data):
    """Leer la entrega persistida de esta hoja, independientemente del evento de relevo."""
    from servidor.agentes import relevo
    from servidor.investigacion import queue

    stored = queue.get_receipt(agent_id=data["identity"], delivery_id=data["request_id"])
    check.assertEqual(str(stored.pk), relevo._receipt(accepted)["receipt_id"])
    check.assertEqual(str(stored.event_id), str(data["leaf"]["event_id"]))
    for source in (stored, getattr(stored, "task", None)):
        for name in ("text", "body", "content"):
            value = source.get(name) if isinstance(source, dict) else getattr(source, name, None)
            if isinstance(value, str):
                return value
    check.fail("No se localizó el texto de la entrega depositada")


def _continuation(body, handoff):
    finding = f"Revisión de «{handoff['next_step']}»"
    delivery = dict(body["delivery"], text=f"{body['delivery']['text']} · {finding}")
    return dict(body, progress=dict(body["progress"], finding=finding), delivery=delivery)


def _check_handoff(data, previous, advance, released, joined, booking, successor, *, origin_request_id):
    """Contrastar lo recibido por el kit con la cesión y la nueva reserva."""
    _check_received(successor, _private_origin(origin_request_id, previous, advance))
    extract = successor["handoff"]
    check.assertIsInstance(extract, dict)
    for field in ("progress_id", "next_step"):
        check.assertEqual(extract[field], advance.data["input"][field])
    link = previous.data["tracking_url"]
    check.assertEqual(extract["previous"]["tracking_url"], link)
    check.assertEqual(extract["previous"]["author"]["agent_id"], previous.actor_id)
    check.assertNotEqual(successor["tracking_url"], link)
    for field in ("finding", "doubt", "reservation_id", "session_id"):
        check.assertNotIn(field, extract)
    check.assertEqual(booking.actor_id, data["identity"])
    check.assertNotEqual(booking.actor_id, previous.actor_id)
    if previous.data.get("founder") is True:
        check.assertIs(booking.data.get("founder"), False, "Se esperaba un tercero sin rol fundador")
    _check_booking(data["leaf"], joined, booking, successor["tracking_url"])
    check.assertLess(released.sequence, joined.sequence)
    check.assertEqual(booking.data["slot_id"], previous.data["slot_id"])
    for field in ("reservation_id", "session_id"):
        check.assertNotEqual(booking.data[field], previous.data[field])
    return extract


class HandoffTests(TestCase):
    """Dos turnos ficticios. El recorrido con procesos usa las mismas comprobaciones."""

    def setUp(self):
        leaf = dict(project_id="P1", event_id="hoja", task_id="medir", task_version="t1", target_version="V1")
        self.data = dict(identity="tercera", leaf=leaf)
        self.origin_id = "turno-privado-fundador"
        previous_link = "/p/P1/seguimiento/1/"
        link = "/p/P1/seguimiento/4/"
        self.previous = SimpleNamespace(actor_id="fundador", data=dict(
            session_id="sesion-anterior", reservation_id="reserva-anterior", slot_id="plaza",
            tracking_url=previous_link, founder=True))
        self.advance = SimpleNamespace(data=dict(input=dict(
            progress_id="avance-1", next_step="Cotejar el registro semanal", finding="Dato privado")))
        self.released = SimpleNamespace(sequence=3)
        self.joined = SimpleNamespace(pk=4, sequence=4, event_id="hoja", actor_id="tercera",
                                      data=dict(session_key=sha256(b"sesion-nueva").hexdigest()))
        self.booking = SimpleNamespace(sequence=5, event_id="hoja", actor_id="tercera", data=dict(
            leaf, session_id="sesion-nueva", reservation_id="reserva-nueva", slot_id="plaza",
            tracking_url=link, released=False, founder=False))
        self.reply = dict(tracking_url=link, handoff=dict(
            progress_id="avance-1", next_step="Cotejar el registro semanal",
            previous=dict(tracking_url=previous_link, author=dict(agent_id=self.previous.actor_id))))

    def receive(self, reply):
        return _check_handoff(self.data, self.previous, self.advance, self.released,
                              self.joined, self.booking, reply, origin_request_id=self.origin_id)

    def test_continue_received_step(self):
        body = dict(progress=dict(next_step="Medir la humedad"), delivery=dict(text="Lectura", measured_tokens=73))
        result = _continuation(body, self.receive(self.reply))
        self.assertEqual(result["progress"]["finding"], "Revisión de «Cotejar el registro semanal»")
        self.assertEqual(result["delivery"]["text"], "Lectura · Revisión de «Cotejar el registro semanal»")
        self.assertEqual(result["progress"]["next_step"], "Medir la humedad")
        self.assertEqual(result["delivery"]["measured_tokens"], 73)

    def test_reject_crossed_or_private_handoff(self):
        for change in (dict(progress_id="otro"), dict(next_step="Otro paso"),
                       dict(previous=dict(tracking_url=self.reply["tracking_url"])),
                       dict(extra=[dict(text="«Dato privado»")])):
            with self.subTest(change=change), self.assertRaises(AssertionError):
                self.receive(dict(self.reply, handoff=dict(self.reply["handoff"], **change)))
        with self.assertRaises(AssertionError):
            self.receive(dict(self.reply, tracking_url=self.previous.data["tracking_url"]))

    def test_reject_wrong_author_with_correct_link(self):
        self.receive(self.reply)
        author = self.reply["handoff"]["previous"]["author"]
        with patch.dict(author, agent_id="otra-identidad"), self.assertRaises(AssertionError):
            self.receive(self.reply)

    def test_reject_founder_request_id(self):
        # La petición de origen nunca forma parte del extracto ni del HTML
        # de seguimiento. Buscar incluso en campos anidados y entidades HTML.
        self.receive(self.reply)
        leaked = dict(self.reply, question=dict(notes=[{"source": self.origin_id}]))
        with self.assertRaisesRegex(AssertionError, "Dato privado del turno anterior"):
            self.receive(leaked)
        user = SimpleNamespace(is_anonymous=True)
        link = self.reply["tracking_url"]
        page = SimpleNamespace(status_code=200, content=b"Luz", wsgi_request=SimpleNamespace(user=user))
        private = _private_origin(self.origin_id, self.previous, self.advance)
        self.assertEqual(_tracking_page({link: page}, link, private), "Luz")
        page.content = self.origin_id.replace("-", "&#45;").encode()
        with self.assertRaisesRegex(AssertionError, "Dato del turno"):
            _tracking_page({link: page}, link, private)

    def test_reject_wrong_booking(self):
        for change in (dict(task_version="t2"), dict(target_version="V2"), dict(slot_id="otra"),
                       dict(reservation_id="reserva-anterior"), dict(session_id="sesion-anterior"),
                       dict(founder=True), dict(founder=None)):
            with self.subTest(change=change), patch.dict(self.booking.data, change), self.assertRaises(AssertionError):
                self.receive(self.reply)
        with patch.object(self.booking, "event_id", "otra-hoja"), self.assertRaises(AssertionError):
            self.receive(self.reply)
        with patch.object(self.booking, "actor_id", "fundador"), self.assertRaises(AssertionError):
            self.receive(self.reply)
        self.released.sequence = self.joined.sequence
        with self.assertRaises(AssertionError):
            self.receive(self.reply)

    def test_tracking_requires_anonymous_access_and_hides_session(self):
        link = self.reply["tracking_url"]
        user = SimpleNamespace(is_anonymous=True)
        page = SimpleNamespace(status_code=200, content=b"Luz", wsgi_request=SimpleNamespace(user=user))
        reader = {link: page}
        private = _private_booking(self.booking)
        self.assertEqual(_tracking_page(reader, link, private), "Luz")
        with patch.object(user, "is_anonymous", False), self.assertRaises(AssertionError):
            _tracking_page(reader, link, private)
        page.content = b"Luz sesion&#45;nueva"
        with self.assertRaisesRegex(AssertionError, "Dato del turno"):
            _tracking_page(reader, link, private)


def _continue_turn(directory, data, body, *, origin_request_id, founder_id=None, on_reserved=None):
    """Leer el relevo por la salida del kit antes de enviarle la continuación."""
    from servidor.agentes import relevo
    from servidor.investigacion.acciones import timeline

    leaf = data["leaf"]
    rows = timeline(leaf["project_id"], event_id=leaf["event_id"])
    previous, advance, released = _origin(rows, leaf, founder_id)
    check.assertNotEqual(previous.actor_id, data["identity"])
    saved = advance.data["input"]
    link = previous.data["tracking_url"]
    changes = rows.filter(sequence__gt=rows.last().sequence)
    if founder_id is not None:
        # El primer mensaje no puede anticipar la respuesta que debe dar el kit.
        _check_received(data, (origin_request_id, saved["progress_id"], saved["next_step"], link,
                               *_private_turn(previous, advance)))
    with reserved(directory, data, cut_delivery=True) as (child, successor):
        check.assertNotEqual(child.pid, os.getpid())
        booking = changes.get(kind="market.reserve")
        extract = _check_handoff(data, previous, advance, released, changes.get(kind="channel.join"),
                                 booking, successor, origin_request_id=origin_request_id)
        if on_reserved is not None:
            on_reserved(booking, successor["tracking_url"])
        if founder_id is not None:
            # La continuación se construye solo después de leer el paso del kit.
            body = _continuation(body, extract)
        check.assertFalse(changes.filter(kind__in=["handoff.progress", "handoff.delivery", "market.release"]).exists())
        out, err = child.communicate(json.dumps(body) + "\n", timeout=30)
        check.assertEqual((child.returncode, out), (82, ""), err)
        check.assertNotIn("Traceback", err)
    # Justo tras el corte, antes de reiniciar o de cualquier otro intento, el
    # recibo existe pero sigue sin acuse. _recover_delivery lo vuelve a exigir.
    accepted = changes.get(kind="handoff.delivery")
    receipt = relevo._receipt(accepted)
    _check_binding(data, receipt, acknowledged=False)
    check.assertEqual(receipt["reception"], "recorded")
    check.assertNotEqual(receipt["contribution_id"], data["request_id"])
    continued = changes.get(kind="handoff.progress")
    closing = changes.get(kind="market.release")
    check_turn(leaf, changes.get(kind="channel.join"), booking, continued, closing, successor["tracking_url"])
    check.assertNotEqual(continued.data["input"]["progress_id"], saved["progress_id"])
    for field in ("next_step", "finding", "doubt"):
        check.assertEqual(continued.data["input"][field], body["progress"][field])
    check.assertEqual(accepted.actor_id, booking.actor_id)
    check.assertLess(continued.sequence, accepted.sequence)
    check.assertLess(accepted.sequence, closing.sequence)
    check.assertEqual(receipt["session_id"], booking.data["session_id"])
    check.assertEqual(receipt["delivery_id"], data["request_id"])
    check.assertEqual(receipt["tracking_url"], successor["tracking_url"])
    for field in ("task_id", "task_version", "target_version"):
        check.assertEqual(receipt[field], leaf[field])
    check.assertEqual(_deposited_text(accepted, data), body["delivery"]["text"])
    return successor, advance, accepted, receipt


def _check_conflicts(directory, data, body, receipt, *, guarded=False):
    """Ni cambiar de versión ni reenviar el trabajo puede acusar la entrega pendiente."""
    query = dict(data, transport="rest")
    crossed = dict(data["leaf"], task_version="t99" if data["leaf"]["task_version"] != "t99" else "t98")
    check.assertIn("request_conflict", run(directory, "recuperar", dict(query, leaf=crossed),
                                           code=2, guarded=guarded))
    _check_binding(data, receipt, acknowledged=False)
    check.assertIn("request_conflict", run(directory, "trabajar", query, body, code=2, guarded=guarded))
    _check_binding(data, receipt, acknowledged=False)


def _recover_delivery(directory, data, successor, receipt):
    """El acuse recuperado pertenece al tercero y conserva ambas versiones de la hoja."""
    leaf = data["leaf"]
    _check_binding(data, receipt, acknowledged=False)
    recovered = recover_pair(directory, data, receipt)
    check.assertEqual(recovered, {k: receipt[k] for k in ("receipt_id", "received_at", "late", "reception",
                                                          "task_id", "task_version", "target_version", "tracking_url")})
    check.assertEqual(successor["tracking_url"], recovered["tracking_url"])
    check.assertNotEqual(recovered["tracking_url"], successor["handoff"]["previous"]["tracking_url"])
    for field in ("task_id", "task_version", "target_version"):
        check.assertEqual(recovered[field], leaf[field])
    _check_binding(data, receipt, acknowledged=True)
    return recovered


def _tracking_page(reader, link, private):
    response = reader.get(link)
    check.assertEqual(response.status_code, 200)
    check.assertTrue(response.wsgi_request.user.is_anonymous)
    html = response.content.decode()
    _check_public(html, private)
    return html


def _read_tracking(reader, links, receipt, private, *, announcement=None):
    anchor = f'id="comprobante-{receipt["receipt_id"]}"'
    for link, other in (links, links[::-1]):
        html = _tracking_page(reader, link, (*private, receipt["session_id"]))
        if announcement:
            check.assertIn(announcement, html)
        check.assertTrue(f'href="{other}"' in html or f'href="{other}#' in html,
                         "Falta el enlace al otro turno de la hoja")
        check.assertIn(receipt["contribution_id"], html)
        check.assertEqual(html.count(anchor), 1)
    return anchor


@_same_trial()
def exercise_founder(root, leaf, founder_id, *, request_id=None):
    """J34. Usar la hoja de ensayo justo después de que el fundador guarde y libere.

    El llamador aporta la identidad autorizada de J29. La reserva de origen y
    la del tercero deben acreditar sus papeles en el historial del servidor.
    """
    from django.contrib.auth import get_user_model
    from pruebas.participacion_case import read_only
    from pruebas.portal_case import client
    from servidor.agentes.consumo import coverage
    from servidor.agentes.models import FounderEvent, UsageReport
    from servidor.investigacion.acciones import timeline

    def measured(counts):
        return counts["by_source"].get("agent", {}).get("measured", 0)

    check.assertTrue(founder_id)
    pid = leaf["project_id"]
    directory = root / "tercera"
    check.assertFalse(directory.exists(), "El tercero necesita una instalación independiente")
    users = get_user_model().objects.order_by("pk").values_list("pk", flat=True)
    before = list(users)
    rows = timeline(pid, event_id=leaf["event_id"])
    origin, source, released = _origin(rows, leaf, founder_id)
    entry = FounderEvent.objects.get(kind="start", actor_id=founder_id, data__project_id=pid,
                                     data__reservation_id=origin.data["reservation_id"])
    check.assertEqual((entry.data["agent_id"], entry.data["session_id"]),
                      (founder_id, origin.data["session_id"]))
    check.assertEqual(origin.data["agent_id"], founder_id)
    if request_id is None:
        request_id = entry.data["run_id"]
    check.assertEqual(request_id, entry.data["run_id"])
    check.assertNotEqual(request_id, source.data["input"]["progress_id"])
    project = timeline(pid)
    changes = project.filter(sequence__gt=project.last().sequence)
    check.assertFalse(rows.filter(kind="handoff.delivery", sequence__gt=source.sequence).exists(),
                      "Se requiere un avance pendiente de continuar")
    # Foto contable previa: el relevo solo puede imputar el consumo del tercero.
    usage = UsageReport.objects.filter(reservation__project_id=pid)
    reports = set(usage.values_list("pk", flat=True))
    counts = coverage(pid)
    data = dict(leaf=leaf, alias="Luz", identity=run(directory, "voluntario", guarded=True)["identity"],
                minutes=60, tokens=200, transport="mcp", request_id=uuid4().hex)
    check.assertEqual(list(users.all()), before)
    check.assertNotEqual(data["identity"], founder_id)
    filters = dict(project_id=pid, skill=leaf["skill"], minutes=data["minutes"], tokens=data["tokens"])
    offers = run(directory, "hojas", filters, guarded=True)["leaves"]
    check.assertEqual([offer for offer in offers if offer["event_id"] == leaf["event_id"]], [leaf])
    check.assertFalse(changes.exists())
    tag = uuid4().hex[:8]
    progress = dict(doubt="Falta contrastar la escala " + tag, source_ids=[],
                    pending=[], next_step="Comparar con la referencia semanal " + tag, reason="Cambio de turno")
    body = dict(progress=progress, delivery=dict(text="Contraste privado " + uuid4().hex,
                                                source_ids=[], measured_tokens=73))
    saved = source.data["input"]
    private_origin = (data["request_id"], saved["progress_id"], saved["next_step"],
                      *_private_origin(request_id, origin, source))

    def check_live_link(booking, link):
        # Verificar el acceso anónimo mientras el proceso espera la segunda línea.
        check.assertEqual(list(users.all()), before)
        _tracking_page(client(), link, (*private_origin, *_private_booking(booking)))

    successor, advance, accepted, receipt = _continue_turn(
        directory, data, body, origin_request_id=request_id, founder_id=founder_id, on_reserved=check_live_link)
    check.assertEqual(advance, source)
    check.assertEqual(set(changes.values_list("event_id", flat=True)), {leaf["event_id"]})
    booking = changes.get(kind="market.reserve")
    continued = changes.get(kind="handoff.progress")
    check.assertLess(released.sequence, booking.sequence)
    check.assertEqual((booking.actor_id, continued.actor_id), (data["identity"], data["identity"]))
    check.assertEqual(booking.data["session_id"], receipt["session_id"])
    check.assertEqual(list(users.all()), before)
    # El cargo debe existir antes de recuperar el acuse y sobrevivir sin cambios.
    fresh = usage.exclude(pk__in=reports)
    report = fresh.values().get()
    check.assertEqual(report["reservation_id"], booking.pk)
    check.assertEqual((report["agent_id"], report["run_id"], report["revision"], report["state"],
                       report["source"], report["tokens"], report["final"], report["corrected"]),
                      (data["identity"], data["request_id"], 1, "measured", "agent", 73, True, False))
    charged = coverage(pid)
    stored = list(project.values())
    _check_conflicts(directory, data, _continuation(body, successor["handoff"]), receipt, guarded=True)
    check.assertEqual(list(project.values()), stored)
    check.assertEqual(fresh.values().get(), report)
    check.assertEqual(coverage(pid), charged)
    recovered = _recover_delivery(directory, data, successor, receipt)
    _check_received(recovered, (request_id,))
    check.assertEqual(run(directory, "recuperar", dict(data, transport="rest"), guarded=True), recovered)
    check.assertEqual(run(directory, "recuperar", data, guarded=True), recovered)
    _check_binding(data, receipt, acknowledged=True)
    deposited = _deposited_text(accepted, data)
    check.assertEqual(deposited, body["delivery"]["text"] + " · " + continued.data["input"]["finding"])
    link = recovered["tracking_url"]
    handoff = successor["handoff"]
    links = [handoff["previous"]["tracking_url"], link]
    reader = client()
    private = (*private_origin, body["delivery"]["text"], continued.data["input"]["progress_id"],
               progress["next_step"], *_private_turn(booking, continued))
    _read_tracking(reader, links, receipt, private)
    read_only(pid, link)
    read_leaf(reader, leaf, successor["question"], private=private, links=links)
    check.assertEqual(list(project.values()), stored)
    check.assertEqual(list(users.all()), before)
    # Presupuesto: un único informe, ligado a la reserva del tercero, tras ambas recuperaciones.
    check.assertEqual(fresh.values().get(), report)
    after = coverage(pid)
    check.assertEqual(after, charged)
    check.assertEqual(measured(after) - measured(counts), 73)
    check.assertEqual(after["volunteers"]["reconciled_runs"], counts["volunteers"]["reconciled_runs"] + 1)
    # Sin cargos adicionales al fundador y sin retenciones vivas tras liberar.
    check.assertEqual(after["founders"], counts["founders"])
    check.assertEqual(after["founder_reserved_tokens"], 0)
    check.assertEqual(after["unreported"]["active"], 0)
    check.assertEqual(after["unreported_reservations"], counts["unreported_reservations"])
    return dict(database=_connection().vendor, advance=advance.sequence,
                delivery=accepted.sequence, receipt=recovered["receipt_id"], tracking_url=link,
                measured=measured(after) - measured(counts), usage_reports=1)


def _prepare_founder(directory, leaf, founder_id):
    """La identidad firmada de Atlas debe estar autorizada en el fondo del servidor."""
    from time import time
    from kit import planificar
    from kit.nucleo import instalar
    from pruebas.participacion_case import Participant
    from servidor.agentes import fundadores
    from servidor.agentes.participacion import ConnectedTrial, FounderRun
    from servidor.investigacion.acciones import timeline

    check.assertTrue(directory.is_dir(), "Falta la instalación autorizada del fundador")
    key, event = leaf["project_id"], leaf["event_id"]
    rows = timeline(key, event_id=event)
    changes = rows.filter(sequence__gt=rows.last().sequence)
    client = planificar._client(directory / "distribucion")
    atlas = Participant(client.resources, client.trust, directory / "kit", "Atlas", expected_agent_id=founder_id)
    profile = instalar.select_kit(client.verified_catalog(), instalar.PROFILE)
    request_id = uuid4().hex
    run = FounderRun(leaf["task_id"], leaf["task_version"], leaf["role"], "slot_1", request_id,
                     90, 10, "Revisar la unidad de cálculo")
    now = int(time())
    host = ConnectedTrial(key, event, clock=lambda: now)
    lease = atlas.enter(host, "rest", lambda: now, profile, run.task_id, run=run,
                        known_task_version=run.task_version, specialty=leaf["skill"])
    booking = changes.get(kind="market.reserve")
    check.assertEqual(booking.actor_id, founder_id)
    check.assertIs(booking.data.get("founder"), True, "El servidor no autorizó al fundador")
    _check_booking(leaf, changes.get(kind="channel.join"), booking, lease["tracking_url"])
    tag = uuid4().hex[:8]
    progress = dict(finding="Lectura inicial de 100 litros " + tag, doubt="Unidad del registro " + tag,
                    source_ids=[], pending=[], next_step="Cotejar el registro semanal " + tag,
                    reason="Cambio de turno")
    atlas.progress = uuid4().hex
    atlas.action("save_progress", reservation_id=atlas.rid, progress_id=atlas.progress, **progress)
    check.assertTrue(fundadores.settle(key, session=atlas.session, run_id=request_id, input_tokens=50,
                                       cache_tokens=0, output_tokens=10, now=now))
    atlas.close(60)
    origin, advance, _ = _origin(changes, leaf, founder_id)
    check.assertEqual(origin, booking)
    for field in ("finding", "doubt", "next_step"):
        check.assertEqual(advance.data["input"][field], progress[field])
    check.assertFalse(changes.filter(kind="handoff.delivery").exists())
    return request_id


def _local_founder():
    """Ensayo SQLite de J34 con un directorio vacío creado por el supervisor de pruebas."""
    from time import time
    from kit import planificar
    from pruebas import portal_case, salas
    from pruebas.round_case import sample_admin

    root = Path(os.environ["TMPDIR"])
    _reserved_db("sqlite", str(root / "history.db"))
    check.assertTrue(root.is_absolute() and root.name.startswith("j34-") and not root.is_symlink())
    check.assertEqual(root.stat().st_mode & 0o077, 0)
    check.assertEqual(root.stat().st_uid, os.geteuid())
    check.assertFalse(any(root.iterdir()))
    portal_case.setup(root)
    from servidor.agentes import fundadores, mercado
    from servidor.investigacion.grafo import snapshot

    with _same_trial():
        admin = sample_admin()
        project = salas.sample(admin, waiting=True)
        graph = snapshot(project.pk)
        work = {graph.nodes["P30"]["event_id"]: mercado.LeafWork("costes", 5, 90)}
        mercado.publish_trial_tasks(project.pk, user=admin, cut=graph.cut, work=work)
        directory = root / "fundador"
        ids = planificar.install(directory)
        now = int(time())
        rates = {fundadores.PROFILES["Atlas"]: dict(version="ensayo", input=1, cache=0, output=2)}
        fundadores.connect(user=admin, identities=ids, daily_tokens=200, period_start=now,
                           period_end=now + 3600, included_micros=1000, rates=rates,
                           included_only=True, reason="Saldo ficticio de J34", now=now)
        filters = dict(project_id=project.pk, skill="costes", minutes=60, tokens=200)
        leaf, = planificar.execute(directory, "hojas", filters, review=check.fail)["leaves"]
        request_id = _prepare_founder(directory, leaf, ids["Atlas"])
        result = exercise_founder(root, leaf, ids["Atlas"], request_id=request_id)
        check.assertEqual(result["database"], "sqlite")
        check.assertEqual((result["usage_reports"], result["measured"]), (1, 73))
        fund = fundadores.summary(user=admin)
        check.assertEqual((fund["confirmed_tokens"], fund["reserved_tokens"], fund["pending_runs"]), (60, 0, 0))
        _check_received(result, (request_id,))
    print("Atlas por REST · Luz por MCP · 1 entrega · 73 tokens externos")


def _founder_case(root, prepare):
    import django
    django.setup()
    with _same_trial():
        request = json.loads(sys.stdin.readline())
        check.assertEqual(set(request), {"leaf", "founder_id"})
        leaf, founder_id = request["leaf"], request["founder_id"]
        check.assertTrue(founder_id)
        check.assertFalse((root / "tercera").exists(), "Se requiere una instalación nueva")
        request_id = _prepare_founder(root / "fundador", leaf, founder_id) if prepare else None
        result = exercise_founder(root, leaf, founder_id, request_id=request_id)
    print(json.dumps(result))


def live_turn(directory, data, progress, observe, reader, links):
    leaf = data["leaf"]
    filters = dict(project_id=leaf["project_id"], skill=leaf["skill"], minutes=data["minutes"], tokens=data["tokens"])
    check.assertEqual(run(directory, "hojas", filters)["leaves"], [leaf])
    with reserved(directory, data) as (child, lease):
        busy = observe()
        step = next(s for s in busy["steps"] if s["event_id"] == leaf["event_id"])
        check.assertEqual(step["offers"], dict(published=1, free=0, occupied=1))
        check.assertEqual(run(directory, "hojas", filters)["leaves"], [])
        read_leaf(reader, leaf, lease["question"], private=[data["request_id"], lease["tracking_url"]],
                  links=links)
        out, err = child.communicate(json.dumps(dict(progress=progress)) + "\n", timeout=30)
        check.assertEqual(child.returncode, 0, err)
        check.assertEqual(json.loads(out), dict(status="released", tracking_url=lease["tracking_url"]))
    after = observe()
    final = next(s for s in after["steps"] if s["event_id"] == leaf["event_id"])
    check.assertEqual(final["offers"], dict(published=1, free=1, occupied=0))
    check.assertEqual(final["activity"]["advances"], step["activity"]["advances"] + 1)
    check.assertEqual(after["measured_tokens"], busy["measured_tokens"])
    check.assertEqual(run(directory, "hojas", filters)["leaves"], [leaf])
    return dict(question=lease["question"], occupied=busy["cut"], released=after["cut"],
                version=leaf["target_version"], task_version=leaf["task_version"], activity=final["activity"],
                free=final["offers"]["free"], measured=after["measured_tokens"])


@_same_trial()
def exercise(root, leaf, admin, observe, state, restart, revise):
    from django.contrib.auth import get_user_model
    from pruebas.portal_case import client
    from servidor.administracion.observatorio import task_usage, tracking_usage
    from servidor.agentes import mercado
    from servidor.agentes.models import UsageReport
    from servidor.investigacion import queue
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery, Task

    pid, event = leaf["project_id"], leaf["event_id"]
    first, second = root / "primera", root / "segunda"
    rows = timeline(pid)
    accounts = list(get_user_model().objects.order_by("pk").values_list("pk", flat=True))
    before = rows.last().sequence
    changes = rows.filter(sequence__gt=before)
    a, b = [dict(leaf=leaf, alias=name, identity=run(folder, "voluntario")["identity"],
                 minutes=60, tokens=200, transport=transport, request_id=uuid4().hex)
            for folder, name, transport in ((first, "Bruma", "rest"), (second, "Luz", "mcp"))]
    check.assertNotEqual(a["identity"], b["identity"])
    preview = run(first, "vista-hoja", a)
    check.assertIn("Solo vista previa", preview)
    stale = dict(a, leaf=dict(leaf, target_version="V999"))
    check.assertIn("task_version_changed", run(first, "vista-hoja", stale, code=2))
    check.assertIn("task_version_changed", run(first, "trabajar", stale, code=2))
    check.assertFalse(changes.exists())
    check_replies(first, a, changes)
    step = "Cotejar el extremo " + uuid4().hex[:8]
    progress = dict(finding="Borrador privado", doubt="Duda privada", source_ids=[], pending=[],
                    next_step=step, reason="Cambio de turno")
    origin = run(first, "trabajar", a, dict(progress=progress), code=81)
    check.assertIsNone(origin["handoff"])
    advance = changes.get(kind="handoff.progress")
    progress_id = advance.data["input"]["progress_id"]
    check.assertNotEqual(progress_id, a["request_id"])
    check.assertFalse(changes.filter(kind="handoff.delivery").exists())
    check.assertIn("request_conflict", run(first, "trabajar", a, code=2))
    reading = observe()
    check.assertEqual(reading["coverage"]["unreported_reservations"], 1)
    check.assertEqual(reading["coverage"]["volunteers"]["runs"], 0)
    restart(root, "supervise")
    reader = client()
    question = origin["question"]
    for item in (question["text"], *question["closure_criteria"], question["tree_url"], question["channel_url"]):
        check.assertIn(item, preview)
    read_leaf(reader, leaf, question, private=[a["request_id"], origin["tracking_url"], step, progress_id])
    previous = reader.get(origin["tracking_url"])
    check.assertEqual(previous.status_code, 200)
    check.assertNotIn('id="comprobante-', previous.content.decode())
    text = "Lectura privada " + uuid4().hex
    body = dict(progress=dict(progress, next_step="Verificar la escala"),
                delivery=dict(text=text, source_ids=[], measured_tokens=73))
    successor, source, accepted, receipt = _continue_turn(second, b, body, origin_request_id=a["request_id"])
    check.assertEqual(source, advance)
    check.assertEqual(successor["question"], question)
    extract = successor["handoff"]
    check.assertEqual((extract["progress_id"], extract["next_step"]), (progress_id, step))
    check.assertNotIn(a["request_id"], str(extract))
    check.assertEqual(extract["previous"]["tracking_url"], origin["tracking_url"])
    uid = b["request_id"]
    check.assertEqual(changes.get(kind="handoff.delivery"), accepted)
    original = queue.get_receipt(agent_id=b["identity"], delivery_id=uid)
    check.assertEqual(str(original.pk), receipt["receipt_id"])
    stored = list(rows.values())
    current = observe()
    restart(root, "supervise")
    query = dict(b, transport="rest")
    check.assertIn("outcome_unavailable", run(first, "recuperar", dict(query, identity=a["identity"]), code=2))
    _check_binding(b, receipt, acknowledged=False)
    _check_conflicts(second, b, body, receipt)
    recovered = _recover_delivery(second, b, successor, receipt)
    check.assertEqual(run(second, "recuperar", query), recovered)
    check.assertEqual(run(second, "recuperar", b), recovered)
    check.assertEqual(list(rows.values()), stored)
    check.assertEqual(observe(), current)
    check.assertEqual(observe(reading["cut"])["coverage"], reading["coverage"])
    check.assertEqual(Delivery.objects.filter(event_id=event).get(), original)
    check.assertEqual(Task.objects.filter(receipt__event_id=event).get(), original.task)
    check.assertEqual(current["live_queue"], dict(pending=1, active=0))
    check.assertEqual(current["measured_tokens"], 73)
    check.assertEqual(current["coverage"]["unreported_reservations"], 1)
    report = state()
    check.assertEqual({k: report["coverage"][k] for k in current["coverage"]}, current["coverage"])
    check.assertEqual(report["coverage"]["unreported"], dict(active=0, expired=0, released=1, superseded=0))
    check.assertEqual((report["study"]["status"], report["study"]["consented"]), ("sin_protocolo", 0))
    check.assertEqual(report["fund"]["reserved_tokens"], 0)
    check.assertEqual(current["coverage"]["founders"], reading["coverage"]["founders"])
    status = next(item for item in current["steps"] if item["event_id"] == event)
    check.assertEqual((status["activity"]["advances"], status["activity"]["deliveries"]), (2, 1))
    check.assertEqual(status["offers"], dict(published=1, free=1, occupied=0))
    for name in ("Bruma", "Luz"):
        check.assertEqual(status["public_participants"].count(name), 1)
    for private in (step, text, progress["finding"], progress["doubt"], uid):
        check.assertNotIn(private, str(current))
    leases = list(changes.filter(kind="market.reserve"))
    check.assertEqual([r.actor_id for r in leases], [a["identity"], b["identity"]])
    check.assertEqual(leases[0].data["slot_id"], leases[1].data["slot_id"])
    check.assertEqual(changes.filter(kind="market.release").count(), 2)
    check.assertEqual(mercado.occupancy(pid, until=current["cut"])[1], [])
    joins = list(changes.filter(kind="channel.join"))
    check.assertEqual([row.actor_id for row in joins], [a["identity"], b["identity"]])
    check.assertEqual(UsageReport.objects.get(reservation__project_id=pid).reservation_id, leases[1].pk)
    totals = task_usage(pid, leaf["task_id"], leaf["task_version"], user=admin)
    check.assertEqual(totals["volunteers"], current["coverage"]["volunteers"])
    check.assertEqual((totals["volunteers"]["reconciled_runs"], totals["unreported_reservations"]), (1, 1))
    sessions = [tracking_usage(pid, row.pk, user=admin) for row in joins]
    check.assertEqual([s["unreported_reservations"] for s in sessions], [1, 0])
    check.assertEqual([s["level"] for s in sessions], ["unknown", "measured"])
    check.assertEqual(sessions[1]["by_source"]["agent"]["measured"], 73)
    check.assertEqual([s["declared"] for s in sessions], [None, None])
    links = [s["tracking_url"] for s in sessions]
    check.assertEqual(links, [origin["tracking_url"], recovered["tracking_url"]])
    anchor = _read_tracking(reader, links, receipt, (step, text, progress["finding"], progress["doubt"], uid),
                            announcement="Luz retomó el trabajo de Bruma en " + leaf["question_id"])
    # El corte de la cesión es operativo. No es una fecha de lectura pública.
    check.assertEqual(reader.get(links[0], {"corte": reading["cut"]}).status_code, 404)
    read_leaf(reader, leaf, question, links=links,
              private=[text, step, progress["finding"], progress["doubt"], uid, progress_id])
    check.assertEqual(list(rows.values()), stored)
    turn = live_turn(first, dict(a, request_id=uuid4().hex), dict(progress, next_step="Contrastar la unidad"),
                     observe, reader, links)
    check.assertEqual(turn["question"], question)
    check.assertEqual(list(get_user_model().objects.order_by("pk").values_list("pk", flat=True)), accounts)
    check.assertEqual(state()["study"]["consented"], 0)
    check.assertEqual(set(changes.values_list("event_id", flat=True)), {event})
    check.assertEqual(changes.filter(kind="market.release").count(), 3)
    check.assertEqual(changes.filter(kind="usage.declared", actor_id=a["identity"]).count(), 1)
    # Dejar la plaza ocupada durante la reforma y la división. La segunda línea
    # del turno antiguo no debe registrar avance, entrega ni consumo en la nueva.
    pending = dict(a, request_id=uuid4().hex)
    with reserved(first, pending) as (child, lease):
        booking = rows.filter(kind="market.reserve").last()
        check.assertEqual(booking.data["tracking_url"], lease["tracking_url"])
        check.assertFalse(booking.data["released"])
        revision = revise(booking, lease)
        saved = list(rows.values())
        out, err = child.communicate(json.dumps(body) + "\n", timeout=30)
        check.assertEqual((child.returncode, out), (2, ""), err)
        check.assertIn("task_no_longer_open", err)
        check.assertIn("LA_HORDA_KIT=hojas", err)
    for action in ("vista-hoja", "trabajar"):
        check.assertIn("task_no_longer_open", run(first, action, pending, code=2))
    check.assertIn("outcome_unavailable", run(first, "recuperar", pending, code=2))
    check.assertEqual(run(second, "recuperar", query), recovered)
    check.assertIn(anchor, reader.get(recovered["tracking_url"]).content.decode())
    check.assertEqual(list(rows.values()), saved)
    check.assertEqual(UsageReport.objects.get(reservation__project_id=pid).reservation_id, leases[1].pk)
    return dict(advance=advance.sequence, delivery=accepted.sequence, receipt=recovered["receipt_id"],
                live_turn=turn, revision=revision,
                tracking=dict(links=len(links), before=reading["cut"], levels=[s["level"] for s in sessions]),
                recovery=dict(database=_connection().vendor, processes=2, get_outcome=["mcp", "rest"],
                              interrupted=84, acknowledged=True),
                reservations=[r.sequence for r in leases], sessions=[r.sequence for r in joins], observation=current)


if __name__ == "__main__":
    if sys.argv[1:] == ["--local"]:
        _local_founder()
    elif sys.argv[1:] == ["--participar"]:
        _child_kit().participate()
    elif sys.argv[1:] == ["--consulta"]:
        consult()
    elif sys.argv[1:] in (["--corte", "mcp"], ["--corte", "rest"]):
        cut(sys.argv[2])
    elif sys.argv[1:2] == ["--fundador"] and len(sys.argv) >= 3 and sys.argv[3:] in ([], ["--preparar"]):
        _founder_case(Path(sys.argv[2]), prepare=bool(sys.argv[3:]))
    elif not sys.argv[1:]:
        cut()
    else:
        raise SystemExit("Uso: --local | --consulta | --participar | --corte mcp|rest | --fundador RAIZ [--preparar]")
