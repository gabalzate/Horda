"""Contrato de T029 con datos ficticios y PostgreSQL local de pruebas.

Las comprobaciones que necesitan Django se ejecutan en un proceso hijo con un
clúster PostgreSQL efímero, preparado por el arnés de ``pruebas/test_postgresql.py``.
El proceso padre no configura Django ni necesita autorización de entorno.
Punto de entrada del hijo: ``python -m pruebas.test_pendientes RAIZ --postgresql MODO``.
"""
import ipaddress
import os
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import TestCase

from kit.nucleo.envios import DeliveryRef
from pruebas.protocol_examples import examples
from servidor.agentes.contrato import Rejected
from servidor.agentes.pendientes import MemoryPendingStore, PendingDelivery

# Guarda conservada por compatibilidad para ejecutores Django supervisados. Las
# pruebas de este módulo ya no la necesitan: usan el clúster efímero del hijo.
AUTHORIZATION_VARIABLE = "HORDA_PG_BASE_AUTORIZADA"
_LOCAL_HOSTS = frozenset({"", "localhost", "127.0.0.1", "::1"})


def _configured_database_name(alias="default"):
    # Solo capturar una configuración ya preparada por el ejecutor Django.
    # Consultar DATABASES en LazySettings sin preparar cargaría el entorno del padre.
    conf = sys.modules.get("django.conf")
    if conf is None or not conf.settings.configured:
        return None
    return (conf.settings.DATABASES.get(alias) or {}).get("NAME") or None


# Los ejecutores de Django y pytest-django importan las pruebas antes de crear
# la base de pruebas, así que aquí queda el nombre de la base ordinaria. Si se
# importara después, coincidiría con la base de pruebas y la guarda fallaría.
_ORDINARY_DATABASE = _configured_database_name()


def _authorized_test_database(connection):
    """Exigir la base local autorizada expresamente por el supervisor o fallar.

    Deben cumplirse a la vez: entorno del ejecutor preparado, autorización
    expresa con el nombre exacto, base distinta de la ordinaria y derivada de
    ella o de ``TEST.NAME`` sin clones paralelos, servidor local y confirmación
    del servidor de la base conectada y de su dirección.
    """
    from django.db.backends.base.creation import TEST_DATABASE_PREFIX
    from django.test import utils

    if not hasattr(utils._TestState, "saved_data"):
        raise AssertionError("Falta el entorno del ejecutor de pruebas supervisado")
    authorized = os.environ.get(AUTHORIZATION_VARIABLE, "")
    if not authorized.strip():
        raise AssertionError(f"Falta la autorización expresa del supervisor en {AUTHORIZATION_VARIABLE}")
    ordinary = _ORDINARY_DATABASE
    if not ordinary:
        raise AssertionError("No consta la base ordinaria previa a la preparación de pruebas")
    settings = connection.settings_dict
    name = settings.get("NAME") or ""
    if name != authorized:
        raise AssertionError(f"La base {name!r} no es la autorizada {authorized!r}")
    if name == ordinary:
        raise AssertionError(f"La base {name!r} coincide con la base ordinaria")
    test_name = (settings.get("TEST") or {}).get("NAME")
    expected = test_name or TEST_DATABASE_PREFIX + ordinary
    if name != expected:
        raise AssertionError(f"La base {name!r} no es la base de pruebas {expected!r}")
    host = settings.get("HOST") or ""
    if host not in _LOCAL_HOSTS and not host.startswith("/"):
        raise AssertionError(f"El servidor {host!r} no es local")
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), host(inet_server_addr())")
        actual, address = cursor.fetchone()
    if actual != name:
        raise AssertionError(f"La conexión apunta a {actual!r} y no a {name!r}")
    # NULL corresponde a un socket Unix; cualquier dirección debe ser de bucle local.
    try:
        local = address is None or ipaddress.ip_address(str(address)).is_loopback
    except ValueError:
        local = False
    if not local:
        raise AssertionError(f"El servidor responde desde {address!r}, que no es local")
    return name


def _ephemeral_test_database(connection, root):
    """Exigir la base PostgreSQL del clúster efímero creado bajo ``root``.

    Sin importar Django: PostgreSQL, nombre explícito, socket Unix dentro de la
    raíz privada del ensayo y confirmación de la base conectada por ese socket.
    """
    if connection.vendor != "postgresql":
        raise AssertionError(f"La integración exige PostgreSQL y no {connection.vendor!r}")
    settings = connection.settings_dict
    name = settings.get("NAME") or ""
    if not name:
        raise AssertionError("Falta el nombre de la base efímera")
    host = settings.get("HOST") or ""
    private = Path(root).resolve()
    if not host.startswith("/") or not Path(host).resolve().is_relative_to(private):
        raise AssertionError(f"El servidor {host!r} no es el socket efímero bajo {str(private)!r}")
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), host(inet_server_addr())")
        actual, address = cursor.fetchone()
    if actual != name:
        raise AssertionError(f"La conexión apunta a {actual!r} y no a {name!r}")
    # Por socket Unix el servidor no tiene dirección; TCP no corresponde al clúster efímero.
    if address is not None:
        raise AssertionError(f"La conexión usa la dirección {address!r} en lugar del socket efímero")
    return name


_CHILD_MARK = "pendientes:{mode}:ok"


def _run_isolated(case, mode):
    """Ejecutar únicamente el modo solicitado con el arnés de test_postgresql."""
    from pruebas.test_postgresql import ClusterTests

    _run_harness(case, ClusterTests, mode)


def _run_harness(case, harness_class, mode):
    # unittest aplica también las condiciones de omisión, la preparación de
    # clase y las limpiezas del arnés, incluso si falla el proceso hijo.
    class IsolatedCase(harness_class):
        def runTest(self):
            stdout = self._isolated_case("pruebas.test_pendientes", mode)
            self.assertIn(_CHILD_MARK.format(mode=mode), stdout.splitlines(),
                          "El proceso hijo no confirmó la comprobación")

    result = unittest.TestSuite([IsolatedCase("runTest")]).run(unittest.TestResult())
    for _, detail in result.errors + result.failures:
        case.fail(detail)
    if result.skipped:
        # La integración es obligatoria: una omisión del arnés (herramientas o
        # socket ausentes) no acredita nada y debe llegar al supervisor como fallo.
        case.fail(f"El arnés omitió la integración obligatoria en modo {mode!r}: "
                  f"{result.skipped[0][1]}")
    case.assertEqual(result.testsRun, 1)
    case.assertFalse(result.expectedFailures)
    case.assertTrue(result.wasSuccessful())


class IsolatedHarnessTests(TestCase):
    def test_parent_delegates_both_modes_without_loading_models(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        calls = []

        class Harness(TestCase):
            def _isolated_case(self, module, mode):
                calls.append((module, mode))
                return f"pendientes:{mode}:ok\n"

        with patch.dict(sys.modules, {
            "pruebas.test_postgresql": SimpleNamespace(ClusterTests=Harness),
            "servidor.agentes.almacen_pendientes": None,
            "servidor.agentes.models": None,
        }):
            _run_isolated(self, "identidad")
            _run_isolated(self, "almacen")
        self.assertEqual(calls, [("pruebas.test_pendientes", "identidad"),
                                 ("pruebas.test_pendientes", "almacen")])

    def test_wrong_child_marker_fails_and_cleans_up(self):
        steps = []

        class Harness(TestCase):
            @classmethod
            def setUpClass(cls):
                cls.addClassCleanup(steps.append, "fin de clase")
                steps.append("inicio de clase")

            def setUp(self):
                self.addCleanup(steps.append, "fin de caso")

            def _isolated_case(self, module, mode):
                steps.append((module, mode))
                return "pendientes:identidad:ok\n"

        with self.assertRaisesRegex(AssertionError, "El proceso hijo no confirmó"):
            _run_harness(self, Harness, "almacen")
        self.assertEqual(steps, ["inicio de clase", ("pruebas.test_pendientes", "almacen"),
                                 "fin de caso", "fin de clase"])

    def test_harness_skip_fails_and_cleans_up(self):
        # Como test_postgresql.ClusterTests._isolated_case sin herramientas o socket.
        reason = "Falta pg_ctl en PATH: initdb no disponible"
        for mode in ("identidad", "almacen"):
            steps = []

            class Harness(TestCase):
                @classmethod
                def setUpClass(cls):
                    cls.addClassCleanup(steps.append, "fin de clase")
                    steps.append("inicio de clase")

                def setUp(self):
                    self.addCleanup(steps.append, "fin de caso")

                def _isolated_case(self, module, requested):
                    steps.append((module, requested))
                    self.skipTest(reason)

            with self.subTest(mode=mode):
                with self.assertRaises(AssertionError) as failure:
                    _run_harness(self, Harness, mode)
                message = str(failure.exception)
                self.assertIn(reason, message)
                self.assertIn(repr(mode), message)
                self.assertEqual(steps, ["inicio de clase", ("pruebas.test_pendientes", mode),
                                         "fin de caso", "fin de clase"])


class EphemeralTestDatabaseTests(TestCase):
    """Comprobación reproducible sin base de la guarda del proceso hijo."""

    root = "/tmp/horda-efimera"

    def check(self, settings_dict, actual=None, *, address=None, vendor="postgresql"):
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        if actual is None:
            actual = settings_dict.get("NAME")
        cursor = MagicMock()
        cursor.__enter__.return_value.fetchone.return_value = (actual, address)
        fake = SimpleNamespace(vendor=vendor, settings_dict=settings_dict, cursor=lambda: cursor)
        return _ephemeral_test_database(fake, self.root)

    def test_accepts_socket_inside_private_root(self):
        for host in (self.root, self.root + "/", self.root + "/pg", self.root + "/pg/../socket"):
            with self.subTest(host=host):
                self.assertEqual(self.check(dict(NAME="ensayo", HOST=host)), "ensayo")

    def test_rejects_other_servers_or_databases(self):
        for settings_dict, actual, address, vendor in (
                (dict(NAME="ensayo", HOST=self.root + "/pg"), None, None, "sqlite"),
                (dict(NAME="", HOST=self.root + "/pg"), None, None, "postgresql"),
                (dict(NAME=None, HOST=self.root + "/pg"), None, None, "postgresql"),
                (dict(NAME="ensayo"), None, None, "postgresql"),
                (dict(NAME="ensayo", HOST=""), None, None, "postgresql"),
                (dict(NAME="ensayo", HOST="localhost"), None, "127.0.0.1", "postgresql"),
                (dict(NAME="ensayo", HOST="127.0.0.1"), None, "127.0.0.1", "postgresql"),
                (dict(NAME="ensayo", HOST="/run/postgresql"), None, None, "postgresql"),
                (dict(NAME="ensayo", HOST=self.root + "-2/pg"), None, None, "postgresql"),
                (dict(NAME="ensayo", HOST=self.root + "/../otra"), None, None, "postgresql"),
                (dict(NAME="ensayo", HOST=self.root + "/pg"), "horda", None, "postgresql"),
                (dict(NAME="ensayo", HOST=self.root + "/pg"), None, "127.0.0.1", "postgresql")):
            with self.subTest(settings=settings_dict, actual=actual, address=address, vendor=vendor):
                with self.assertRaises(AssertionError):
                    self.check(settings_dict, actual, address=address, vendor=vendor)


class AuthorizedTestDatabaseTests(TestCase):
    """Comprobación reproducible sin base: la guarda falla en lugar de omitir."""

    def test_discovery_does_not_load_unconfigured_settings(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        settings = SimpleNamespace(configured=False)
        with patch.dict(sys.modules, {"django.conf": SimpleNamespace(settings=settings)}):
            self.assertIsNone(_configured_database_name())
            settings.DATABASES = {"default": {"NAME": "horda"}}
            settings.configured = True
            self.assertEqual(_configured_database_name(), "horda")

    def check(self, settings_dict, actual=None, *, prepared=True, authorized="test_horda",
              ordinary="horda", address=None):
        from types import SimpleNamespace
        from unittest.mock import MagicMock, patch

        settings_dict = dict(TEST={}) | settings_dict
        if actual is None:
            actual = settings_dict.get("NAME")
        cursor = MagicMock()
        cursor.__enter__.return_value.fetchone.return_value = (actual, address)
        state = type("Estado", (), {"saved_data": object()} if prepared else {})
        fake = SimpleNamespace(settings_dict=settings_dict, cursor=lambda: cursor)
        with patch("django.test.utils._TestState", state), \
                patch(f"{__name__}._ORDINARY_DATABASE", ordinary), patch.dict(os.environ):
            os.environ.pop(AUTHORIZATION_VARIABLE, None)
            if authorized is not None:
                os.environ[AUTHORIZATION_VARIABLE] = authorized
            return _authorized_test_database(fake)

    def test_accepts_only_the_supervisor_authorized_local_database(self):
        self.assertEqual(self.check(dict(NAME="test_horda")), "test_horda")
        self.assertEqual(self.check(dict(NAME="test_horda", HOST="/run/postgresql")), "test_horda")
        for host, address in (("localhost", "127.0.0.1"), ("::1", "::1"), ("127.0.0.1", "127.0.0.1")):
            with self.subTest(host=host, address=address):
                self.assertEqual(self.check(dict(NAME="test_horda", HOST=host), address=address),
                                 "test_horda")
        self.assertEqual(self.check(dict(NAME="pruebas_x", TEST=dict(NAME="pruebas_x")),
                                    authorized="pruebas_x"), "pruebas_x")

    def test_rejects_missing_or_unrelated_authorization(self):
        for authorized in (None, "", "   ", "test_otra", " test_horda", "test_horda "):
            with self.subTest(authorized=authorized), self.assertRaises(AssertionError):
                self.check(dict(NAME="test_horda"), authorized=authorized)
        with self.assertRaises(AssertionError):
            self.check(dict(NAME="test_horda"), prepared=False)
        # Sin la base ordinaria previa no puede descartarse que sea la misma.
        with self.assertRaises(AssertionError):
            self.check(dict(NAME="test_horda"), ordinary=None)

    def test_rejects_distinct_database_with_valid_prefix(self):
        for settings_dict, authorized in (
                (dict(NAME="test_otra"), "test_horda"),
                (dict(NAME="test_otra"), "test_otra"),
                (dict(NAME="test_horda_2"), "test_horda"),
                (dict(NAME="test_horda_2"), "test_horda_2"),
                (dict(NAME="test_"), "test_"),
                (dict(NAME="test_horda", TEST=dict(NAME="pruebas")), "test_horda"),
                (dict(NAME="pruebas_x_2", TEST=dict(NAME="pruebas_x")), "pruebas_x_2")):
            with self.subTest(settings=settings_dict, authorized=authorized):
                with self.assertRaises(AssertionError):
                    self.check(settings_dict, authorized=authorized)

    def test_rejects_explicit_configuration_matching_ordinary_database(self):
        for settings_dict, authorized in (
                (dict(NAME="horda", TEST=dict(NAME="horda")), "horda"),
                (dict(NAME="horda", TEST=dict(NAME="horda")), "test_horda"),
                (dict(NAME="horda"), "horda"),
                (dict(NAME="horda", TEST=dict(NAME="test_horda")), "horda")):
            with self.subTest(settings=settings_dict, authorized=authorized):
                with self.assertRaises(AssertionError):
                    self.check(settings_dict, authorized=authorized)

    def test_rejects_remote_server_or_unconfirmed_connection(self):
        for settings_dict, actual, address in (
                (dict(NAME="test_horda", HOST="db.example"), None, None),
                (dict(NAME="test_horda", HOST="10.0.0.5"), None, "10.0.0.5"),
                (dict(NAME="test_horda", HOST="localhost"), None, "192.168.1.2"),
                (dict(NAME="test_horda"), None, "no-es-ip"),
                (dict(NAME="test_horda"), "horda", None),
                (dict(NAME=None), None, None)):
            with self.subTest(settings=settings_dict, actual=actual, address=address):
                with self.assertRaises(AssertionError):
                    self.check(settings_dict, actual, address=address)


class PendingStoreExample(TestCase):
    def setUp(self):
        self.event = "estudio-01-P30-v3"
        sample = next(row for row in examples() if row.id == "O09-first")
        self.body = sample.envelope["input"]
        self.ref = DeliveryRef.from_delivery(sample.expected["result"]["agent_id"], self.body)
        self.receipt = sample.expected["result"]["receipt_id"]
        self.key = self.event, self.ref.scope, self.ref.delivery_id


class PendingStoreTests(PendingStoreExample):
    def setUp(self):
        super().setUp()
        self.store = MemoryPendingStore()

    def test_register_preserves_the_first_reference(self):
        self.assertIsNone(self.store.lookup(*self.key))
        self.store.register(self.event, self.ref)
        reordered = dict(reversed(self.body.items()))
        self.store.register(self.event, DeliveryRef.from_delivery(self.ref.scope.agent_id, reordered))
        for fields in (dict(text="Otra unidad"), dict(source_ids=["otra"]), dict(run_id="otro-calculo"),
                       dict(task_version="t9"), dict(target_version="V99"), dict(reservation_id="otra")):
            different = DeliveryRef.from_delivery(self.ref.scope.agent_id, self.body | fields)
            with self.subTest(fields=fields), self.assertRaises(Rejected) as rejected:
                self.store.register(self.event, different)
            self.assertEqual(rejected.exception.error, dict(code="delivery_conflict", new_version_required=True))
        self.assertEqual(self.store.lookup(*self.key), PendingDelivery(self.event, self.ref))

    def test_global_id_never_changes_scope_or_session(self):
        self.store.register(self.event, self.ref)
        for field in ("agent_id", "project_id", "question_id", "task_id"):
            scope = replace(self.ref.scope, **{field: "otro"})
            foreign = replace(self.ref, scope=scope)
            with self.subTest(field=field):
                with self.assertRaises(Rejected):
                    self.store.lookup(self.event, scope, self.ref.delivery_id)
                with self.assertRaises(Rejected):
                    self.store.register(self.event, foreign)
                with self.assertRaises(Rejected):
                    self.store.acknowledge(self.event, foreign, self.receipt)
                self.assertFalse(self.store.outstanding(self.event, scope, self.ref.session_id))
        with self.assertRaises(Rejected):
            self.store.register("otra-version", self.ref)
        with self.assertRaises(Rejected):
            self.store.lookup("otra-version", self.ref.scope, self.ref.delivery_id)
        with self.assertRaises(Rejected):
            self.store.register(self.event, replace(self.ref, session_id="nueva"))
        self.assertEqual(self.store.lookup(*self.key), PendingDelivery(self.event, self.ref))

    def test_exact_acknowledgement_is_repeatable_but_never_reopens(self):
        other = DeliveryRef.from_delivery(self.ref.scope.agent_id, dict(self.body, delivery_id="segunda"))
        with self.assertRaises(Rejected):
            self.store.acknowledge(self.event, self.ref, self.receipt)
        for ref in (self.ref, other):
            self.store.register(self.event, ref)
        for invalid in (None, "", "  "):
            with self.assertRaises(Rejected):
                self.store.acknowledge(self.event, self.ref, invalid)
        with self.assertRaises(Rejected):
            self.store.acknowledge(self.event, replace(self.ref, delivery_sha256="f" * 64), self.receipt)
        other_key = self.event, other.scope, other.delivery_id
        pending = self.store.lookup(*other_key)
        self.assertEqual(pending, PendingDelivery(self.event, other))
        for _ in range(2):
            self.store.acknowledge(self.event, self.ref, self.receipt)
            self.assertEqual(self.store.lookup(*other_key), pending)
        self.store.register(self.event, other)
        self.assertEqual(self.store.lookup(*other_key), pending)
        self.assertEqual(self.store.lookup(*self.key), PendingDelivery(self.event, self.ref, self.receipt))
        with self.assertRaises(Rejected):
            self.store.acknowledge(self.event, self.ref, "otro")
        with self.assertRaises(Rejected) as conflict:
            self.store.register(self.event, self.ref)
        self.assertEqual(conflict.exception.error, dict(code="delivery_conflict", new_version_required=True))
        self.assertEqual(self.store.lookup(*self.key), PendingDelivery(self.event, self.ref, self.receipt))
        self.assertEqual(self.store.outstanding(self.event, self.ref.scope, self.ref.session_id), ("segunda",))

    def test_acknowledgement_keeps_sessions_and_receipts_separate(self):
        agent = self.ref.scope.agent_id
        body = dict(self.body, delivery_id="segunda", session_id="sesion-segunda")
        second = DeliveryRef.from_delivery(agent, body)
        self.assertEqual(second.scope, self.ref.scope)
        self.assertNotEqual(second.session_id, self.ref.session_id)
        second_receipt = "recibo-segunda"

        def check_both(first_ack, second_ack):
            for ref, ack in ((self.ref, first_ack), (second, second_ack)):
                self.assertEqual(self.store.lookup(self.event, ref.scope, ref.delivery_id),
                                 PendingDelivery(self.event, ref, ack))
                self.assertEqual(self.store.outstanding(self.event, ref.scope, ref.session_id),
                                 (ref.delivery_id,) if ack is None else ())

        self.store.register(self.event, self.ref)
        self.assertEqual(self.store.outstanding(self.event, self.ref.scope, self.ref.session_id),
                         (self.ref.delivery_id,))
        self.assertEqual(self.store.outstanding(self.event, second.scope, second.session_id), ())
        self.assertIsNone(self.store.lookup(self.event, second.scope, second.delivery_id))
        self.store.register(self.event, second)
        check_both(None, None)
        self.store.acknowledge(self.event, second, second_receipt)
        check_both(None, second_receipt)

        # Comprobar la sesión por separado y también con la huella del cuerpo cruzado.
        crossed = dict(self.body, session_id=second.session_id)
        for foreign in (replace(self.ref, session_id=second.session_id),
                        DeliveryRef.from_delivery(agent, crossed)):
            with self.assertRaises(Rejected) as rejected:
                self.store.acknowledge(self.event, foreign, self.receipt)
            self.assertEqual(rejected.exception.error, {"code": "permission_denied"})
            check_both(None, second_receipt)

        for _ in range(2):
            self.store.acknowledge(self.event, self.ref, self.receipt)
            check_both(self.receipt, second_receipt)
            self.store.acknowledge(self.event, second, second_receipt)
            check_both(self.receipt, second_receipt)

    def test_lookup_keeps_identity_and_rejects_acknowledgement_without_receipt(self):
        # DatabasePendingStore importa modelos: la comprobación se ejecuta en el hijo.
        _run_isolated(self, "identidad")


class DatabasePendingStoreTests(PendingStoreExample):
    databases = {"default"}

    def test_pending_store_postgresql(self):
        # Prueba obligatoria con dos conexiones reales en el clúster efímero del hijo.
        _run_isolated(self, "almacen")


class _ChildChecks:
    """Comprobaciones del proceso hijo, con Django configurado sobre la base efímera.

    No es un TestCase: el ejecutor del padre no la recoge. El hijo la combina con
    PendingStoreExample para disponer de los datos ficticios y las aserciones.
    """

    def identity(self, root):
        from types import SimpleNamespace
        from unittest.mock import MagicMock, patch
        from servidor.agentes.almacen_pendientes import DatabasePendingStore

        event = SimpleNamespace(project_id=self.ref.scope.project_id,
                                question_id=self.ref.scope.question_id)
        fields = dict(event_id=self.event, event=event, agent_id=self.ref.scope.agent_id,
                      task_id=self.ref.scope.task_id, delivery_id=self.ref.delivery_id,
                      session_id=self.ref.session_id,
                      delivery_sha256=self.ref.delivery_sha256)

        def lookup(**overrides):
            row = SimpleNamespace(**(fields | overrides))
            chain = MagicMock()
            chain.select_related.return_value = chain
            chain.annotate.return_value = chain
            chain.filter.return_value = chain
            chain.first.return_value = row
            with patch("servidor.agentes.almacen_pendientes.DeliveryBinding.objects", chain):
                return DatabasePendingStore().lookup(*self.key)

        pending = PendingDelivery(self.event, self.ref)
        self.assertEqual(lookup(receipt_id=None, acknowledged=False, recorded=None, matching=False),
                         pending)
        self.assertEqual(lookup(receipt_id="recibo-1", acknowledged=False,
                                recorded="recibo-1", matching=True), pending)
        self.assertEqual(lookup(receipt_id="recibo-1", acknowledged=True,
                                recorded="recibo-1", matching=True),
                         PendingDelivery(self.event, self.ref, "recibo-1"))
        for receipt, acknowledged, recorded in ((None, True, None), (None, False, "otro"),
                                                ("recibo-1", False, None),
                                                ("recibo-1", True, "otro"),
                                                ("recibo-1", True, "recibo-1")):
            with self.subTest(receipt=receipt, acknowledged=acknowledged, recorded=recorded):
                with self.assertRaises(Rejected) as rejected:
                    lookup(receipt_id=receipt, acknowledged=acknowledged,
                           recorded=recorded, matching=False)
                self.assertEqual(rejected.exception.error, {"code": "outcome_unavailable"})

        # Una consulta ajena no debe revelar ni siquiera un acuse incongruente.
        foreign = {field: {field: "otro"} for field in ("event_id", "agent_id", "task_id", "delivery_id")}
        for field in ("project_id", "question_id"):
            foreign[field] = {"event": SimpleNamespace(**(vars(event) | {field: "otro"}))}
        for field, overrides in foreign.items():
            with self.subTest(field=field):
                with self.assertRaises(Rejected) as rejected:
                    lookup(**overrides, receipt_id=None, acknowledged=True,
                           recorded=None, matching=False)
                self.assertEqual(rejected.exception.error, {"code": "permission_denied"})

        # La autorización precede a la reconstrucción: una huella ajena inválida
        # tampoco debe distinguirse de una referencia ajena válida.
        for field, overrides in foreign.items():
            for acknowledged in (False, True):
                with self.subTest(field=field, delivery_sha256="inválida", acknowledged=acknowledged):
                    with self.assertRaises(Rejected) as rejected:
                        lookup(**overrides, delivery_sha256="inválida", receipt_id=None,
                               acknowledged=acknowledged, recorded=None, matching=False)
                    self.assertEqual(rejected.exception.error, {"code": "permission_denied"})

        # La misma huella inválida en la identidad propia sigue siendo un fallo de integridad.
        with self.assertRaises(Rejected) as rejected:
            lookup(delivery_sha256="inválida", receipt_id=None, acknowledged=False,
                   recorded=None, matching=False)
        self.assertEqual(rejected.exception.error, {"code": "outcome_unavailable"})

    def pending_store(self, root):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from uuid import uuid4

        from django.apps import apps
        from django.db import connection, connections, transaction
        from django.test.utils import CaptureQueriesContext

        # Cualquier condición ausente es un fallo, nunca una omisión.
        if not apps.ready:
            self.fail("La integración exige Django preparado por el proceso hijo")
        if connection.vendor != "postgresql":
            self.fail(f"La integración exige PostgreSQL y no {connection.vendor!r}")
        database = _ephemeral_test_database(connection, root)
        self.assertTrue(connection.get_autocommit(), "El lector necesita ver los cambios confirmados")

        from servidor.agentes.almacen_pendientes import (
            DatabasePendingStore, Delivery, DeliveryBinding, QuestionEvent, bind_receipt,
        )

        # Las tablas temporales serían privadas de una conexión. Compartir
        # las columnas de los tres modelos sin necesitar tablas previas.
        schema = "pendientes_" + uuid4().hex
        scope = self.ref.scope
        store = DatabasePendingStore()
        other_body = dict(self.body, delivery_id="segunda", session_id="sesion-segunda")
        other = DeliveryRef.from_delivery(scope.agent_id, other_body)
        self.assertEqual(other.scope, scope)
        self.assertNotEqual(other.session_id, self.ref.session_id)
        foreign = replace(self.ref, session_id=other.session_id)

        def select_schema():
            # `connection` se resuelve por hilo: escritor y lector pasan la guarda completa.
            self.assertEqual(_ephemeral_test_database(connection, root), database,
                             "Cada conexión debe usar la base efímera del ensayo")
            with connection.cursor() as cursor:
                cursor.execute(f"SET LOCAL search_path TO {schema}")
                cursor.execute("SET LOCAL statement_timeout TO '5s'")
                cursor.execute("SELECT pg_backend_pid()")
                return cursor.fetchone()[0]

        @transaction.atomic
        def drop_schema():
            self.assertEqual(_ephemeral_test_database(connection, root), database)
            with connection.cursor() as cursor:
                cursor.execute(f"DROP SCHEMA {schema} CASCADE")

        with transaction.atomic():
            # Verificar y ejecutar cada operación de esquema en la misma transacción.
            self.assertEqual(_ephemeral_test_database(connection, root), database)
            with connection.cursor() as cursor:
                cursor.execute(f"CREATE SCHEMA {schema}")
                quote = connection.ops.quote_name
                for model in (QuestionEvent, Delivery, DeliveryBinding):
                    table = quote(model._meta.db_table)
                    columns = [
                        f"{quote(field.column)} {field.db_type(connection)}"
                        for field in model._meta.concrete_fields
                    ]
                    columns.append(f"PRIMARY KEY ({quote(model._meta.pk.column)})")
                    cursor.execute(f"CREATE TABLE {schema}.{table} ({', '.join(columns)})")
            select_schema()
            QuestionEvent.objects.create(pk=self.event, project_id=scope.project_id,
                                         question_id=scope.question_id)
            store.register(self.event, self.ref)
            store.register(self.event, other)
        self.addCleanup(drop_schema)
        pending = PendingDelivery(self.event, self.ref)

        def deposit():
            receipt = Delivery.objects.create(pk=1, delivery_id=self.ref.delivery_id,
                                              event_id=self.event, agent_id=scope.agent_id)
            receipt.refresh_from_db()
            bind_receipt(receipt, self.body)
            return receipt

        @transaction.atomic
        def check_corrupt_identity(receipt):
            # Una sesión ajena no debe poder distinguir una huella dañada.
            # Deshacer el daño antes de probar la visibilidad del acuse.
            receipt_id = str(receipt.pk)
            select_schema()
            DeliveryBinding.objects.filter(pk=self.ref.delivery_id).update(delivery_sha256="inválida")
            with self.assertRaises(Rejected) as rejected:
                store.lookup(*self.key)
            self.assertEqual(rejected.exception.error, {"code": "outcome_unavailable"})
            foreign_task = replace(self.ref, scope=replace(scope, task_id="otra-tarea"))
            crossed_body = dict(self.body, session_id=other.session_id)
            for operation, args, field in (
                    (store.register, (self.event, foreign), "session_id"),
                    (bind_receipt, (receipt, crossed_body), "session_id"),
                    (store.acknowledge, (self.event, foreign, receipt_id), "session_id"),
                    (store.acknowledge, (self.event, foreign_task, receipt_id), "task_id")):
                with self.subTest(operation=operation.__name__, field=field):
                    with self.assertRaises(Rejected) as rejected:
                        operation(*args)
                    self.assertEqual(rejected.exception.error, {"code": "permission_denied"})
            transaction.set_rollback(True)

        def recover(reader):
            with CaptureQueriesContext(connection) as queries:
                recovered = reader.lookup(*self.key)
            self.assertEqual(len(queries), 1)
            self.assertEqual(recovered.ref.scope, scope)
            self.assertEqual(recovered.ref.delivery_id, self.ref.delivery_id)
            self.assertEqual(recovered.ref.session_id, self.ref.session_id)
            self.assertEqual(recovered.ref.delivery_sha256, self.ref.delivery_sha256)
            return recovered

        def read(*, bound):
            reader = DatabasePendingStore()
            with transaction.atomic():
                pid = select_schema()
                recovered = recover(reader)
                # El vínculo confirmado y su ausencia dan el mismo pendiente.
                # Distinguirlos fuera de la consulta que mide la recuperación.
                binding = DeliveryBinding.objects.get(pk=self.ref.delivery_id)
                self.assertEqual(binding.receipt_id is not None, bound)
                self.assertEqual(Delivery.objects.filter(delivery_id=self.ref.delivery_id).exists(), bound)
                self.assertEqual(reader.lookup(self.event, scope, other.delivery_id),
                                 PendingDelivery(self.event, other))
                self.assertEqual(reader.outstanding(self.event, scope, other.session_id),
                                 (other.delivery_id,))
                ids = reader.outstanding(self.event, scope, self.ref.session_id)
                return pid, recovered, ids

        selected = Event()
        resume = Event()

        def read_across_commit():
            # PostgreSQL ya ejecutó el SELECT. Retener su resultado hasta
            # que el escritor confirme, antes de que Django reconstruya la fila.
            def pause(execute, sql, params, many, context):
                result = execute(sql, params, many, context)
                selected.set()
                self.assertTrue(resume.wait(timeout=10), "El escritor no terminó el acuse")
                return result

            with transaction.atomic():
                pid = select_schema()
                with connection.execute_wrapper(pause):
                    return pid, recover(DatabasePendingStore())

        # Las lecturas y el acuse se sincronizan sin esperas de duración fija.
        # El mismo lector observa la reversión, la confirmación y la repetición.
        with ThreadPoolExecutor(max_workers=1) as pool:
            def read_in_other_connection(*, bound=True):
                return pool.submit(read, bound=bound).result(timeout=10)

            try:
                # El lector recupera la referencia original mientras el escritor
                # vincula el recibo. Confirmar el vínculo todavía no acusa la entrega.
                with transaction.atomic():
                    writer_pid = select_schema()
                    receipt = deposit()
                    self.assertEqual(store.lookup(*self.key), pending)
                    reader_pid, recovered, ids = read_in_other_connection(bound=False)
                    self.assertNotEqual(reader_pid, writer_pid)
                    self.assertEqual(recovered, pending)
                    self.assertEqual(ids, (self.ref.delivery_id,))

                unconfirmed = (reader_pid, pending, (self.ref.delivery_id,))
                self.assertEqual(read_in_other_connection(), unconfirmed)
                receipt_id = str(receipt.pk)
                acknowledged = PendingDelivery(self.event, self.ref, receipt_id)
                check_corrupt_identity(receipt)
                with transaction.atomic():
                    self.assertEqual(select_schema(), writer_pid)
                    with self.assertRaises(Rejected) as rejected:
                        store.acknowledge(self.event, foreign, receipt_id)
                    self.assertEqual(rejected.exception.error, {"code": "permission_denied"})
                    self.assertEqual(store.lookup(*self.key), pending)
                    store.acknowledge(self.event, self.ref, receipt_id)
                    self.assertEqual(store.lookup(*self.key), acknowledged)
                    self.assertEqual(store.outstanding(self.event, scope, self.ref.session_id), ())
                    self.assertEqual(read_in_other_connection(), unconfirmed)
                    transaction.set_rollback(True)

                after_rollback = read_in_other_connection()
                self.assertEqual(after_rollback, unconfirmed)
                recovered = after_rollback[1]
                with transaction.atomic():
                    self.assertEqual(select_schema(), writer_pid)
                    self.assertEqual(store.lookup(*self.key), pending)
                    # La entrega y la sesión coinciden, pero el contenido cambió.
                    changed = DeliveryRef.from_delivery(scope.agent_id, dict(self.body, text="Otra unidad"))
                    self.assertNotEqual(changed.delivery_sha256, recovered.ref.delivery_sha256)
                    with self.assertRaises(Rejected) as rejected:
                        store.acknowledge(self.event, changed, receipt_id)
                    self.assertEqual(rejected.exception.error, {"code": "permission_denied"})
                    self.assertEqual(store.lookup(*self.key), pending)
                    store.acknowledge(self.event, recovered.ref, receipt_id)
                    self.assertEqual(store.lookup(*self.key), acknowledged)
                    self.assertEqual(read_in_other_connection(), unconfirmed)
                    reading = pool.submit(read_across_commit)
                    # Despertar también al escritor si el lector falla antes del SELECT.
                    reading.add_done_callback(lambda _: selected.set())
                    self.assertTrue(selected.wait(timeout=10), "El lector no llegó al SELECT")
                    if reading.done():
                        reading.result()
                        self.fail("La recuperación terminó antes de liberar el SELECT")

                resume.set()
                self.assertEqual(reading.result(timeout=10), (reader_pid, pending))
                confirmed = (reader_pid, acknowledged, ())
                after_commit = read_in_other_connection()
                self.assertEqual(after_commit, confirmed)
                recovered = after_commit[1]
                with transaction.atomic():
                    self.assertEqual(select_schema(), writer_pid)
                    # Incluso tras confirmar, solo se admite la repetición exacta.
                    for ref, ack in ((recovered.ref, "otro"), (foreign, receipt_id), (changed, receipt_id)):
                        with self.assertRaises(Rejected) as rejected:
                            store.acknowledge(self.event, ref, ack)
                        self.assertEqual(rejected.exception.error, {"code": "permission_denied"})
                        self.assertEqual(store.lookup(*self.key), acknowledged)
                    store.acknowledge(self.event, recovered.ref, receipt_id)
                self.assertEqual(read_in_other_connection(), confirmed)
            finally:
                resume.set()
                pool.submit(connections.close_all).result(timeout=10)


_CHILD_CHECKS = {"identidad": _ChildChecks.identity, "almacen": _ChildChecks.pending_store}


def _child_main(argv):
    """Punto de entrada del hijo: ``RAIZ --postgresql MODO`` sobre la base efímera."""
    if len(argv) != 3 or argv[1] != "--postgresql" or argv[2] not in _CHILD_CHECKS:
        print(f"Uso: RAIZ --postgresql {{{','.join(_CHILD_CHECKS)}}}", file=sys.stderr)
        return 2
    root, mode = Path(argv[0]).resolve(), argv[2]

    from django.db import connection, connections
    from pruebas.history_case import configure

    configure("postgresql", root, additional_apps=[
        "servidor.conocimiento", "servidor.administracion", "servidor.agentes", "servidor.integridad"])

    class ChildCase(_ChildChecks, PendingStoreExample):
        def runTest(self):
            _CHILD_CHECKS[mode](self, root)

    try:
        _ephemeral_test_database(connection, root)
        if connection.introspection.table_names():
            raise RuntimeError("La base de ensayo debe estar vacía")
        result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2).run(ChildCase())
    finally:
        connections.close_all()
    # Una omisión tampoco acredita la comprobación.
    if result.testsRun != 1 or result.skipped or not result.wasSuccessful():
        return 1
    print(_CHILD_MARK.format(mode=mode))
    return 0


if __name__ == "__main__":
    raise SystemExit(_child_main(sys.argv[1:]))
