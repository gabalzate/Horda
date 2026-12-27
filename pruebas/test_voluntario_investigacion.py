"""Pruebas del turno voluntario con datos ficticios y sin transporte de producción."""

from contextlib import ExitStack, contextmanager, nullcontext
from copy import deepcopy
from dataclasses import asdict, replace
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4


_SCRIPT = Path(__file__).resolve()
_ROOT = _SCRIPT.parents[1]
_NO_OFFER = 3


class _NoOffer(AssertionError):
    """El menú aún no ofrece una hoja para el relevo."""


def _prepares_tree(scenario):
    return scenario.startswith("real-montar-")


def _starts_turn(scenario):
    return scenario.startswith(("real-iniciar-", "real-guardar-"))


def _starts_empty(scenario):
    """El montaje y los casos aislados estrenan directorio. Las demás fases lo retoman."""
    return _prepares_tree(scenario) or (not scenario.startswith("real-") and scenario != "arranque-lectura")


def _database_path(private):
    # Los dobles usan la misma forma de reserva que el montaje del árbol.
    return private / "relevo-segunda-p14" / "history.db"


def _reserved_database(private, scenario, env):
    """Comprobar la reserva del montaje antes de importar los ajustes de Django."""
    database = _database_path(private)
    history = database.parent
    if history != Path(env["TMPDIR"]) or history.is_symlink() or not history.is_dir():
        raise AssertionError("Directorio de ensayo incorrecto")
    if env.get("LA_HORDA_BASE_RESERVADA") != f"sqlite:{database}":
        raise AssertionError("Base de ensayo incorrecta")
    if _starts_empty(scenario):
        if any(history.iterdir()):
            raise AssertionError("El montaje y los dobles requieren un directorio vacío")
    elif not database.is_file() or database.is_symlink():
        raise AssertionError("Falta la base privada del depósito")
    return database


def _import_path():
    """Rutas de importación del proceso actual, con esta copia en primer lugar.

    Un HOME privado oculta los paquetes del usuario y un PYTHONPATH nuevo descarta
    los del supervisor. El hijo necesita las mismas dependencias que este proceso.
    """
    tests = Path(__file__).resolve().parent
    paths = [str(_ROOT)]
    for entry in sys.path:
        if not entry:
            continue
        path = os.path.abspath(entry)
        if path not in paths and Path(path).resolve() != tests:
            paths.append(path)
    return os.pathsep.join(paths)


class VoluntarioInvestigacionTests(unittest.TestCase):
    """Django se configura solamente en el hijo, con una base privada."""

    @staticmethod
    def _entorno(private):
        # Ningún ajuste de Django, perfil o base del piloto pasa al hijo.
        env = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL", "SYSTEMROOT",
                                                "PYTHONDONTWRITEBYTECODE") if key in os.environ}
        env.update(LA_HORDA_SOLO_FICTICIOS="1", LA_HORDA_PRUEBA_PRIVADA=private,
                   HOME=private, PYTHONPATH=_import_path(), TMPDIR=private)
        return env

    @classmethod
    def _hijo_en(cls, private, scenario, *, project_id=None):
        if _starts_turn(scenario):
            # Los parches del montaje terminan con su proceso. El voluntario
            # consulta después la misma base con la disponibilidad efectiva.
            _, _, initial, reconnect = scenario.split("-")
            prepared = cls._hijo_en(private, f"real-montar-{initial}-{reconnect}")
            if prepared.returncode:
                return prepared
        env = cls._entorno(private)
        if project_id is not None:
            env["LA_HORDA_PROYECTO_P14"] = str(project_id)
        database = _database_path(Path(private))
        if _starts_empty(scenario):
            # El montaje exige un TMPDIR propio y vacío en su primera entrada.
            database.parent.mkdir(mode=0o700)
        # También los casos con transporte simulado abren transacciones de Django.
        env.update(TMPDIR=str(database.parent), LA_HORDA_BASE_RESERVADA=f"sqlite:{database}")
        # Abrir esta misma prueba aunque el supervisor la cargue por ruta.
        # -P evita anteponer pruebas/ a la copia y sus dependencias.
        return subprocess.run(
            [sys.executable, "-B", "-P", str(_SCRIPT), "--hijo", scenario],
            cwd=_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

    def _hijo(self, scenario):
        with TemporaryDirectory() as tmp:
            completed = self._hijo_en(tmp, scenario)
        self.assertEqual(
            completed.returncode,
            0,
            msg=f"Salida del hijo ({scenario}):\n" + completed.stdout + completed.stderr,
        )

    def test_aislamiento_conserva_dependencias(self):
        """El hijo importa lo mismo que el padre sin heredar sus ajustes."""
        with TemporaryDirectory() as tmp:
            packages = Path(tmp) / "paquetes"
            packages.mkdir()
            (packages / "dependencia_ficticia_p14.py").write_text("VALOR = 14\n", encoding="utf-8")
            with (patch.object(sys, "path", [*sys.path, str(packages)]),
                  patch.dict(os.environ, DJANGO_SETTINGS_MODULE="ajustes.ajenos",
                             LA_HORDA_PERFILES="/perfil/ajeno")):
                env = self._entorno(tmp)
            self.assertNotIn("DJANGO_SETTINGS_MODULE", env)
            self.assertNotIn("LA_HORDA_PERFILES", env)
            self.assertEqual(env["LA_HORDA_SOLO_FICTICIOS"], "1")
            self.assertEqual(env["HOME"], tmp)
            child = subprocess.run(
                [sys.executable, "-c",
                 "import django, dependencia_ficticia_p14 as d; raise SystemExit(d.VALOR != 14)"],
                cwd=_ROOT, env=env, capture_output=True, text=True, timeout=120, check=False)
        self.assertEqual(child.returncode, 0, msg=child.stdout + child.stderr)

    def test_arranque_con_base_privada(self):
        """Separar un fallo de configuración de los fallos del turno voluntario."""
        self._hijo("arranque")

    def test_arranque_rechaza_ajustes_heredados_antes_de_conectar(self):
        with TemporaryDirectory() as tmp:
            env = dict(self._entorno(tmp), DJANGO_SETTINGS_MODULE="ajustes.ajenos")
            with patch.object(type(self), "_entorno", return_value=env):
                child = self._hijo_en(tmp, "arranque")
            self.assertNotEqual(child.returncode, 0)
            self.assertIn("El hijo requiere un entorno ficticio sin ajustes heredados", child.stderr)
            self.assertFalse(_database_path(Path(tmp)).exists())

    # La fase 1b diagnostica el módulo del piloto por separado. Las demás
    # comprueban el arranque privado sin depender del entorno del piloto.
    def test_arranque_fase_1_reserva(self):
        self._hijo("arranque-reserva")

    def test_arranque_fase_1b_modulo(self):
        """Importar servidor.ensayo, antes de que Django adopte sus ajustes."""
        self._hijo("arranque-modulo")

    def test_arranque_fase_2_ajustes(self):
        self._hijo("arranque-ajustes")

    def test_arranque_privado_no_recarga_la_prueba_ni_importa_el_piloto(self):
        self._hijo("arranque-aislado")

    def test_arranque_con_ajustes_privados_ya_cargados(self):
        """Una segunda comprobación conserva la reserva y rechaza otra ruta."""
        self._hijo("arranque-configurado")

    def test_arranque_fase_3_conexion(self):
        self._hijo("arranque-conexion")

    def test_arranque_fase_4_aplicaciones(self):
        self._hijo("arranque-aplicaciones")

    def test_arranque_fase_5_cliente(self):
        """Importar el turno voluntario y sus modelos, antes de ejercer ningún caso."""
        self._hijo("arranque-cliente")

    def test_arranque_conserva_la_base_privada_entre_hijos(self):
        with TemporaryDirectory() as tmp:
            for phase in ("arranque-escritura", "arranque-lectura"):
                child = self._hijo_en(tmp, phase)
                self.assertEqual(child.returncode, 0, msg=f"{phase}\n" + child.stdout + child.stderr)

    def test_reserva_nueva_para_los_dobles(self):
        with TemporaryDirectory() as tmp:
            private = Path(tmp)
            database = _database_path(private)
            database.parent.mkdir(mode=0o700)
            reserved = dict(TMPDIR=str(database.parent))
            env = dict(reserved, LA_HORDA_BASE_RESERVADA=f"sqlite:{database}")
            self.assertEqual(_reserved_database(private, "division", env), database)
            with self.assertRaisesRegex(AssertionError, "Base de ensayo incorrecta"):
                _reserved_database(private, "division", reserved)
            database.touch(mode=0o600)
            with self.assertRaisesRegex(AssertionError, "directorio vacío"):
                _reserved_database(private, "division", env)

    def test_reserva_sqlite_privada_al_iniciar_y_recuperar(self):
        with TemporaryDirectory() as tmp:
            private = Path(tmp)
            history = private / "relevo-segunda-p14"
            history.mkdir(mode=0o700)
            database = history / "history.db"
            env = dict(TMPDIR=str(history), LA_HORDA_BASE_RESERVADA=f"sqlite:{database}")
            for stage in ("montar", "iniciar", "recuperar"):
                scenario = f"real-{stage}-mcp-rest"
                if stage == "iniciar":
                    database.touch(mode=0o600)
                with self.subTest(fase=stage):
                    self.assertEqual(_reserved_database(private, scenario, env), database)
                for invalid in (str(database), f"sqlite:{private / 'otra.db'}"):
                    with self.subTest(fase=stage, reserva=invalid), self.assertRaisesRegex(
                            AssertionError, "Base de ensayo incorrecta"):
                        _reserved_database(private, scenario, dict(env, LA_HORDA_BASE_RESERVADA=invalid))

    def test_montaje_sin_entregas_ni_cargos_voluntarios(self):
        founder = SimpleNamespace(pk=1, kind="market.reserve", data={"founder": True})
        volunteer = SimpleNamespace(pk=2, kind="market.reserve", data={"founder": False})
        delivery = SimpleNamespace(pk=3, kind="handoff.delivery", data={})
        for rows, charged, expected in (
            ([founder, volunteer], [1, None], []),
            ([founder, volunteer], [1, 2], ["cargo"]),
            ([founder, delivery], [1], ["entrega"]),
        ):
            with self.subTest(esperado=expected):
                self.assertEqual(_setup_traces(rows, charged), expected)
        _reject_setup_deposit(volunteer)
        _reject_setup_deposit(SimpleNamespace())
        with self.assertRaisesRegex(AssertionError, "intentó depositar"):
            _reject_setup_deposit(delivery)

    def test_montaje_se_detiene_antes_de_ocupar_la_plaza(self):
        written = []

        def save(kind, **data):
            row = SimpleNamespace(project_id="proyecto-ficticio", kind=kind, data=data)
            _before_setup_write(sender=type(row), instance=row)
            written.append(kind)

        save("market.reserve", founder=True)
        save("round.reveal")
        save("market.publish")
        with self.assertRaises(_SetupReservation) as stop:
            save("market.reserve", founder=False)
        self.assertEqual(stop.exception.project_id, "proyecto-ficticio")
        with self.assertRaisesRegex(AssertionError, "intentó depositar"):
            save("handoff.delivery")
        self.assertEqual(written, ["market.reserve", "round.reveal", "market.publish"])

    def test_validador_de_hoja_reservada(self):
        self._hijo("validador")

    def test_cliente_comprueba_la_hoja_con_la_firma_original(self):
        self._hijo("validador-cliente")

    def test_corte_de_la_hoja_entre_seleccion_y_avance(self):
        self._hijo("corte-hoja")

    def test_hoja_real_pausa_y_reconexion_entre_procesos(self):
        """La base, las credenciales y la bandeja sobreviven a los procesos sin parches del árbol."""
        for initial_name, reconnect_name in (
            ("mcp", "mcp"),
            ("rest", "rest"),
            ("mcp", "rest"),
            ("rest", "mcp"),
        ):
            with self.subTest(inicial=initial_name, reconexion=reconnect_name):
                with TemporaryDirectory() as tmp:
                    for stage in ("iniciar", "recuperar"):
                        scenario = f"real-{stage}-{initial_name}-{reconnect_name}"
                        completed = self._hijo_en(tmp, scenario)
                        self.assertEqual(
                            completed.returncode,
                            0,
                            msg=f"Salida de {scenario}:\n" + completed.stdout + completed.stderr,
                        )

    def test_otra_instalacion_no_puede_acusar_la_entrega(self):
        with TemporaryDirectory() as tmp:
            for stage in ("iniciar", "ajena", "recuperar"):
                child = self._hijo_en(tmp, f"real-{stage}-mcp-rest")
                self.assertEqual(child.returncode, 0, msg=child.stdout + child.stderr)

    def test_rechazar_otra_version_de_pregunta_conserva_el_turno(self):
        """El intento equivocado no abre sesión ni impide recuperar el original."""
        with TemporaryDirectory() as tmp:
            for stage in ("iniciar", "version", "recuperar"):
                child = self._hijo_en(tmp, f"real-{stage}-rest-mcp")
                self.assertEqual(child.returncode, 0, msg=child.stdout + child.stderr)

    def test_perder_tambien_la_respuesta_de_consulta_conserva_el_cargo(self):
        """La misma entrega sobrevive a dos cortes y tres procesos del kit."""
        with TemporaryDirectory() as tmp:
            for scenario in ("real-iniciar-mcp-rest", "real-corte-mcp-rest", "real-recuperar-mcp-mcp"):
                child = self._hijo_en(tmp, scenario)
                self.assertEqual(child.returncode, 0, msg=f"{scenario}\n" + child.stdout + child.stderr)

    def test_repetir_trabajo_tras_la_pausa_no_duplica_la_entrega(self):
        """Tras perder O09 por MCP, REST solo puede recuperar la referencia original."""
        with TemporaryDirectory() as tmp:
            for stage in ("iniciar", "repetir", "recuperar"):
                child = self._hijo_en(tmp, f"real-{stage}-mcp-rest")
                self.assertEqual(child.returncode, 0, msg=child.stdout + child.stderr)

    def test_reanudar_con_comprobante_local_solo_completa_el_acuse(self):
        """Tras guardar la respuesta de REST, MCP debe poder acusarla sin repetir O10."""
        with TemporaryDirectory() as tmp:
            for stage in ("guardar", "recuperar"):
                child = self._hijo_en(tmp, f"real-{stage}-rest-mcp")
                self.assertEqual(child.returncode, 0, msg=child.stdout + child.stderr)

    def test_relevo_conserva_ambas_atribuciones_tras_reconectar(self):
        """Leer el relevo público desde otro proceso tras perder O09 y recuperar por MCP."""
        with TemporaryDirectory() as tmp:
            for stage in ("iniciar", "recuperar", "atribucion"):
                child = self._hijo_en(tmp, f"real-{stage}-rest-mcp")
                self.assertEqual(child.returncode, 0, msg=f"{stage}\n" + child.stdout + child.stderr)

    def test_hoja_vigente_y_relevo_propio(self):
        self._hijo("hoja")

    def test_oferta_con_pregunta_retirada_o_actualizada(self):
        self._hijo("vigencia")

    def test_version_invalida_no_abre_sesion(self):
        self._hijo("version-invalida")

    def test_reconexion_con_bandeja_de_otra_hoja(self):
        self._hijo("bandeja")

    def test_reconexion_no_acusa_un_comprobante_cruzado(self):
        self._hijo("comprobante-cruzado")

    def test_reconexion_exige_comprobante_completo_y_credito_propio(self):
        self._hijo("comprobante-incompleto")

    def test_entrega_inicial_revierte_un_comprobante_ajeno_o_incompleto(self):
        self._hijo("comprobante-inicial")

    def test_entrega_exige_huella_del_original_y_enlace_antes_del_cargo(self):
        self._hijo("huella-inicial")

    def test_reconexion_coteja_el_credito_y_el_enlace_antes_de_guardar(self):
        self._hijo("credito-reconexion")

    def test_pausa_y_reconexion_mcp_rest_sin_doble_cargo(self):
        self._hijo("reconexion")

    def test_recuperar_comprobante_tras_cambiar_la_version_publicada(self):
        self._hijo("reconexion-historica")

    def test_consola_recupera_con_una_linea_sin_repetir_el_envio(self):
        self._hijo("consola")

    def test_consola_distingue_el_fallo_previo_al_deposito(self):
        self._hijo("previo-deposito")

    def test_avance_sin_confirmacion_propia_detiene_el_turno(self):
        self._hijo("confirmacion-avance")

    def test_avance_ajeno_revierte_la_escritura_privada(self):
        self._hijo("reversion-avance")

    def test_cesion_sin_confirmacion_de_la_plaza_revierte_el_turno(self):
        self._hijo("confirmacion-cesion")

    def test_consola_distingue_una_bandeja_preparada_de_un_anuncio_incierto(self):
        self._hijo("corte-anuncio")

    def test_anuncio_sin_deposito_rechaza_un_comprobante_y_otra_referencia(self):
        self._hijo("anuncio-sin-deposito")

    def test_hoja_dividida_entre_avance_y_entrega(self):
        self._hijo("division")

    def test_division_durante_el_trabajo_impide_guardar_y_ceder(self):
        self._hijo("division-trabajo")

    def test_division_rechazada_antes_del_deposito_rest(self):
        self._hijo("division-rest")

    def test_division_despues_del_anuncio_sin_cargo(self):
        self._hijo("division-anunciada")

    def test_pausa_con_anuncio_sin_comprobante(self):
        self._hijo("pendiente")


class _Host:
    """Anfitrión ficticio: registra cargos sin tocar modelos ni servicios."""

    def __init__(self, link):
        self.link = link
        self.usages = []
        self.references = []
        self.acknowledgements = []
        self.admissions = []

    def expect(self, session, reference):
        self.references.append((session.session_id, reference))

    def report_delivery_usage(self, session, delivery_id, counters, *, proof):
        self.usages.append((session.session_id, delivery_id, deepcopy(counters), proof))

    def acknowledge_saved(self, session, receipt, *, proof):
        self.acknowledgements.append((session.session_id, deepcopy(receipt), proof))
        return self.link

    def admit(self, session, **kwargs):
        self.admissions.append((session.session_id, kwargs))
        return self.link


class _Member:
    def __init__(self, identity, key, host):
        self.profile = SimpleNamespace(info={"agent_id": identity}, key=key)
        self.host = host
        self.transports = {}
        self.requested_transports = []

    def operation(self, transport):
        self.requested_transports.append(transport)
        return self.transports[transport]

    def sign(self, operation, body):
        return "firma-ficticia:" + operation


class _PauseTransport:
    """O09 y O11 locales. Solo se publica el comprobante tras confirmar ambos."""

    def __init__(self, session, link, *, interrupted=False, progress_error=None, progress_reply=None,
                 deposit=None, receipt_reply=None):
        self.deposit = deposit
        self.receipt_reply = receipt_reply
        self.session = session
        self.link = link
        self.interrupted = interrupted
        self.progress_error = progress_error
        self.progress_reply = progress_reply
        self.receipt = None
        self.operations = []
        self.submissions = 0
        self.releases = 0

    def __call__(self, operation, request, **kwargs):
        from servidor.agentes import relevo

        self.operations.append(operation)
        if operation == "open_session":
            return dict(agent_id=self.session.agent_id, session_id=self.session.session_id, in_sample=False)
        if operation == "save_progress":
            if self.progress_error is not None:
                raise self.progress_error
            reply = dict(progress_id=request["progress_id"], agent_id=self.session.agent_id,
                         review="open", verdict=None)
            return reply if self.progress_reply is None else self.progress_reply(reply)
        if operation == "submit_delivery":
            self.submissions += 1
            if self.interrupted:
                raise OSError("pausa ficticia antes del registro")
            # Usar la misma huella, versiones y referencia de aporte que O09.
            entry = SimpleNamespace(actor_id=self.session.agent_id, data={
                "input": deepcopy(request),
                "receipt_id": "comprobante-ficticio",
                "received_at": "2026-01-01T00:00:00+00:00",
                "late": False,
                "tracking_url": self.link,
            })
            self.receipt = relevo._receipt(entry)
            if self.deposit is not None:
                self.deposit(request["delivery_id"])
            reply = deepcopy(self.receipt)
            return reply if self.receipt_reply is None else self.receipt_reply(reply)
        if operation == "release_task":
            self.releases += 1
            return dict(slot_id="plaza-ficticia", status="released", session_status="open")
        raise AssertionError("Operación inesperada durante la pausa: " + operation)


class _ReconnectTransport:
    def __init__(self, identity, delivery_id, receipt, *, target_current=None):
        self.identity = identity
        self.delivery_id = delivery_id
        self.receipt = receipt
        self.target_current = target_current
        self.operations = []
        self.outcome_lookups = 0

    def __call__(self, operation, request, **kwargs):
        self.operations.append(operation)
        if operation == "open_session":
            return {
                "agent_id": self.identity,
                "in_sample": False,
                "session_id": "sesion-reconectada-ficticia",
            }
        if operation == "get_outcome":
            self.outcome_lookups += 1
            if request["delivery_id"] != self.delivery_id:
                raise AssertionError("Se consultó otra entrega")
            if self.receipt is None:
                return dict(delivery_id=request["delivery_id"], reception="pending")
            return dict(deepcopy(self.receipt), target_current=self.target_current or self.receipt["target_version"],
                        review="pending", verdict=None, impact=None,
                        credit=dict(agent_id=self.identity, alias="alias-ficticio"))
        raise AssertionError("La reconexión no debe repetir " + operation)


def _published_leaf(root, project_id, *, progress=None, for_handoff=False):
    """Cruzar el menú del kit con la última publicación de la misma investigación."""
    from kit import planificar
    from kit.cliente import LeafOffer
    from servidor.agentes import mercado
    from servidor.agentes.memoria import _ordinary
    from servidor.investigacion.acciones import timeline

    rows = timeline(project_id)
    tasks, _, _ = mercado._state(project_id, None)
    candidates = (tasks[progress.data["task_id"]],) if progress is not None else tasks.values()
    for task in candidates:
        if task["question_id"] == "P1":
            continue
        # O05 solo comparte el paso y la atribución en una comprobación
        # ordinaria tras la apertura del debate de esa misma versión.
        if (for_handoff or progress is not None) and (
                not _ordinary(task) or not rows.filter(event_id=task["event_id"], kind="round.reveal").exists()):
            continue
        offer = dict(project_id=project_id, skill=task["skill"],
                     minutes=max(20, task["estimated_minutes"]),
                     tokens=max(400, task["estimated_tokens"]))
        menu = planificar.execute(root, "hojas", offer, review=None)
        for leaf in menu["leaves"]:
            if leaf["task_id"] != task["task_id"] or leaf["event_id"] != task["event_id"]:
                continue
            publication = rows.filter(kind="market.publish", data__task_id=leaf["task_id"]).last()
            if (publication is None or publication.event_id != leaf["event_id"]
                    or leaf["project_id"] != project_id or publication.event.question_id != leaf["question_id"]
                    or any(leaf[key] != publication.data[key]
                           for key in ("question_id", "task_version", "target_version", "role", "leaf_cut"))):
                raise AssertionError("La oferta no corresponde a la publicación vigente")
            if progress is not None and (
                leaf["event_id"] != progress.event_id or leaf["question_id"] != progress.event.question_id
                or any(leaf[key] != progress.data[key]
                       for key in ("task_id", "task_version", "target_version", "role"))
            ):
                raise AssertionError("Cambió la convocatoria del avance")
            candidate = LeafOffer(**leaf)
            if _is_current_leaf(project_id, candidate):
                return candidate
    questions = sorted({task["question_id"] for task in tasks.values()})
    raise _NoOffer(f"El kit no encontró una hoja descendiente vigente entre {questions}")


def _setup_traces(rows, charged):
    """Entregas y cargos voluntarios del montaje. El consumo de los fundadores es previo al turno."""
    bookings = {str(row.pk) for row in rows
                if row.kind == "market.reserve" and row.data.get("founder") is not True}
    return (["entrega" for row in rows if row.kind == "handoff.delivery"]
            + ["cargo" for uid in charged if str(uid) in bookings])


def _check_setup(project_id):
    """El turno voluntario debe aportar la primera entrega y el primer cargo voluntario."""
    from servidor.investigacion.acciones import timeline

    charged = _model("UsageReport").objects.values_list("reservation_id", flat=True)
    traces = _setup_traces(list(timeline(project_id)), list(charged))
    if traces:
        raise AssertionError(f"El montaje dejó movimientos propios del turno: {traces}")


def _is_current_leaf(project_id, leaf):
    """Verificar en el árbol persistido la misma convocatoria que encontró el kit."""
    from servidor.agentes import mercado
    from servidor.investigacion.acciones import editing
    from servidor.investigacion.grafo import snapshot

    with editing(project_id) as project:
        tasks, _, _ = mercado._state(project.pk, None)
        task = tasks[leaf.task_id]
        graph = mercado._validate_task(project, task, leaf.task_version)
        if not mercado._atomic_check(task, graph):
            return False
        node = snapshot(project.pk).nodes.get(leaf.question_id)
        if (node is None or type(node.get("version")) is not int or node["version"] < 1
                or leaf.target_version != f'V{node["version"]}'):
            raise AssertionError("El árbol y la convocatoria identifican versiones distintas")
        return True


def _reject_setup_deposit(instance):
    """Impedir un depósito del montaje incluso si no hay una transacción exterior."""
    if getattr(instance, "kind", None) == "handoff.delivery":
        raise AssertionError("El montaje intentó depositar sin haber ofrecido una hoja vigente")


class _SetupReservation(Exception):
    """Fin del montaje antes de que su propio voluntario ocupe una plaza."""

    def __init__(self, project_id):
        super().__init__("El montaje llegó a la primera reserva voluntaria")
        self.project_id = project_id


def _before_setup_write(sender, instance, **kwargs):
    _reject_setup_deposit(instance)
    if getattr(instance, "kind", None) == "market.reserve" and instance.data.get("founder") is not True:
        raise _SetupReservation(instance.project_id)


def _with_published_tree(private, scenario):
    """Conservar el árbol del montaje antes de que su participante ocupe la plaza."""
    from django.db import transaction
    from django.db.models.signals import post_save, pre_save
    from pruebas.test_relevo_investigacion import _second_leaf

    class TreePublished(Exception):
        pass

    def available(project_id):
        from servidor.investigacion.acciones import timeline

        _check_history(private, scenario)
        rows = timeline(project_id)
        opened = rows.filter(kind="round.reveal").exclude(event__question_id="P1").values("event_id")
        if not rows.filter(kind="market.publish", event_id__in=opened).exists():
            return False
        # Una publicación puede seguir ocupada o no ser atómica. Consultar
        # el menú fuera del montaje antes de interrumpir la creación del árbol.
        probe = VoluntarioInvestigacionTests._hijo_en(
            str(private), scenario.replace("-montar-", "-oferta-"), project_id=project_id)
        if probe.returncode == _NO_OFFER:
            return False
        if probe.returncode:
            raise AssertionError(probe.stdout + probe.stderr)
        return True

    def published(project_id):
        if available(project_id):
            raise TreePublished

    def after_write(sender, instance, using, **kwargs):
        if getattr(instance, "kind", None) in ("market.publish", "round.reveal", "market.release"):
            transaction.on_commit(lambda: published(instance.project_id), using=using)

    pre_save.connect(_before_setup_write)
    post_save.connect(after_write)
    try:
        _second_leaf()
    except TreePublished:
        return 0
    except _SetupReservation as stop:
        # La disponibilidad pudo cambiar tras la última publicación.
        # Consultar solo lo confirmado, una vez deshecha la reserva.
        if available(stop.project_id):
            return 0
    finally:
        pre_save.disconnect(_before_setup_write)
        post_save.disconnect(after_write)
    raise AssertionError("El montaje terminó sin ofrecer una hoja descendiente para el relevo")


def _model(name):
    from django.apps import apps

    model, = (item for item in apps.get_models() if item.__name__ == name)
    return model


def _ledger():
    """Comparar también cambios en filas existentes sin copiar sus datos al caso."""
    from django.core.serializers.json import DjangoJSONEncoder

    def fingerprints(name):
        model = _model(name)
        pk = model._meta.pk.attname
        result = {}
        for row in model.objects.values():
            data = json.dumps(row, cls=DjangoJSONEncoder, sort_keys=True)
            result[str(row[pk])] = sha256(data.encode()).hexdigest()
        return result

    return dict(usage=fingerprints("UsageReport"), founders=fingerprints("FounderEvent"))


def _watch_usage(case, host, identity, uid, before, reports):
    """Acotar la nueva fila al informe firmado, sin sustituir su validación ni escritura."""
    original = type(host).report_delivery_usage

    def report(instance, session, delivery_id, counters, *, proof):
        case.assertIs(instance, host)
        case.assertEqual((session.agent_id, delivery_id), (identity, uid))
        case.assertEqual(counters, dict(run_id=uid, revision=1, state="measured", tokens=37,
                                        source="agent", final=True, corrected=False))
        case.assertEqual(_ledger(), before)
        result = original(instance, session, delivery_id, counters, proof=proof)
        after = _ledger()
        case.assertEqual(after["founders"], before["founders"])
        case.assertEqual(len(after["usage"]), len(before["usage"]) + 1)
        case.assertLessEqual(before["usage"].items(), after["usage"].items())
        reports.append(after)
        return result

    return patch.object(type(host), "report_delivery_usage", report)


def _check_deposit(case, leaf, identity, uid, link, *, acknowledged, new_usage=None):
    """Cotejar la cola, el historial y la bandeja del anfitrión en cada proceso."""
    from kit.nucleo.envios import DeliveryRef
    from servidor.agentes import mercado, relevo
    from servidor.agentes.almacen_pendientes import DatabasePendingStore
    from servidor.investigacion import queue
    from servidor.investigacion.acciones import timeline

    rows = timeline(leaf.project_id)
    deliveries = rows.filter(kind="handoff.delivery", data__input__delivery_id=uid)
    case.assertEqual(deliveries.count(), 1)
    entry = deliveries.get()
    body = entry.data["input"]
    case.assertEqual(entry.actor_id, identity)
    case.assertEqual(entry.event_id, leaf.event_id)
    case.assertEqual(body["run_id"], uid)
    for key in ("project_id", "question_id", "task_id", "task_version", "target_version"):
        case.assertEqual(body[key], getattr(leaf, key))
    booking = rows.get(kind="market.reserve", data__reservation_id=body["reservation_id"])
    case.assertEqual(booking.actor_id, identity)
    case.assertEqual(booking.data["session_id"], body["session_id"])
    case.assertIs(booking.data["founder"], False)
    # También al recuperar, cotejar el corte con la publicación que precedió
    # a la reserva, aunque después se haya vuelto a publicar la tarea.
    publication = rows.filter(kind="market.publish", data__task_id=leaf.task_id,
                              sequence__lt=booking.sequence).last()
    case.assertIsNotNone(publication)
    case.assertEqual(publication.event_id, leaf.event_id)
    case.assertEqual(publication.data["leaf_cut"], leaf.leaf_cut)
    _, reservations, _ = mercado._state(leaf.project_id, None)
    case.assertTrue(reservations[body["reservation_id"]]["released"])

    # El cargo se lee de la base, también en cada proceso de recuperación.
    # El argumento firmado y el número de filas por sí solos no lo acreditan.
    # El informe apunta a la fila de la reserva, no a su referencia pública.
    usage = _model("UsageReport").objects.get(reservation_id=booking.pk)
    if new_usage is not None:
        case.assertEqual({str(usage.pk)}, new_usage)
    case.assertEqual(usage.agent_id, booking.actor_id)
    case.assertEqual(usage.run_id, body["run_id"])
    case.assertEqual(usage.tokens, 37)

    receipt = queue.get_receipt(agent_id=identity, delivery_id=uid)
    case.assertEqual(str(receipt.pk), entry.data["receipt_id"])
    case.assertEqual(receipt.agent_id, identity)
    case.assertEqual(receipt.event_id, leaf.event_id)
    case.assertEqual(receipt.content, body["text"])
    case.assertEqual(type(receipt).objects.filter(delivery_id=uid).count(), 1)
    ref = DeliveryRef.from_delivery(identity, body)
    pending = DatabasePendingStore().lookup(leaf.event_id, ref.scope, uid)
    case.assertEqual(pending.ref, ref)
    case.assertEqual(entry.data["tracking_url"], link)
    if acknowledged:
        joined = relevo.acknowledged_entry(entry)
        case.assertEqual(joined["author"]["agent_id"], identity)
        case.assertEqual(joined["tracking_url"], link)
    else:
        case.assertIsNone(pending.acknowledged_receipt_id)
    return entry.data["receipt_id"]


@contextmanager
def _local_transport(case, identity, transport, *, watch_usage=None, drop_receipt_id=None):
    """Observar el adaptador del kit sin sustituir su sesión, firma ni anfitrión."""
    from servidor.agentes import hoja_local as hoja

    original = hoja._Profile.operation
    operations = []
    lost = []

    def injected(member, name):
        case.assertEqual(name, transport)
        case.assertEqual(member.profile.agent_id, identity)
        dispatch = original(member, name)
        if watch_usage is not None:
            stack.enter_context(watch_usage(member.host))

        def local(operation, request, **options):
            operations.append(operation)
            response = dispatch(operation, request, **options)
            if operation == "get_outcome":
                case.assertEqual(response["reception"], "recorded")
                case.assertEqual(response["delivery_id"], request["delivery_id"])
                case.assertEqual(response["agent_id"], identity)
                case.assertEqual(response["credit"]["agent_id"], identity)
                if drop_receipt_id is not None:
                    lost.append(response["receipt_id"])
                    raise OSError("Pausa ficticia tras consultar el comprobante")
            return response

        return local

    with ExitStack() as stack, patch.object(hoja._Profile, "operation", injected):
        yield operations
    if drop_receipt_id is not None:
        case.assertEqual(lost, [drop_receipt_id])


@contextmanager
def _pause_before_receipt():
    """Perder solo la respuesta de O09, tras la transacción de depósito, uso y cesión."""
    from kit.nucleo.envios import Outbox

    deliver = Outbox.deliver
    deposited = []

    def interrupted(box, *, dispatch, **options):
        def pause(operation, request):
            receipt = dispatch(operation, request)
            deposited.append(receipt["receipt_id"])
            raise OSError("Pausa ficticia tras el depósito")

        return deliver(box, dispatch=pause, **options)

    with patch.object(Outbox, "deliver", interrupted):
        yield deposited


@contextmanager
def _pause_before_ack(case, uid):
    """Cortar después de guardar el comprobante de O09 en la bandeja."""
    from kit.nucleo.envios import Outbox

    saved = []

    def interrupted(box, *, scope, session_id, delivery_id, **options):
        case.assertEqual(delivery_id, uid)
        receipt = Outbox(box.path).local_receipt(
            scope=scope, session_id=session_id, delivery_id=delivery_id)
        saved.append(receipt["receipt_id"])
        raise OSError("Pausa ficticia antes del acuse")

    with patch.object(Outbox, "acknowledge", interrupted):
        yield saved


def _check_activity(case, project_id, cutoff, identity, *, recovering):
    from servidor.investigacion.acciones import timeline

    rows = list(timeline(project_id).filter(sequence__gt=cutoff))
    for row in rows:
        case.assertIn(row.actor_id, (None, identity))
        case.assertNotEqual(row.data.get("founder"), True)
    for kind in ("market.reserve", "handoff.progress", "handoff.delivery"):
        case.assertEqual(sum(row.kind == kind for row in rows), 0 if recovering else 1)
    return rows[-1].sequence if rows else cutoff


def _review(view):
    if "sin inferencia" not in view:
        raise AssertionError("Falta la advertencia de turno manual")
    return True


def _yield_leaf(case, root, project_id, transport):
    """Una instalación voluntaria guarda un avance y cede una hoja que ofrece el árbol."""
    from django.contrib.auth import get_user_model
    from kit import planificar
    from servidor.agentes import hoja_local as hoja, mercado
    from servidor.investigacion.acciones import timeline

    # Ni la oferta ni la condición atómica pueden proceder de los parches del montaje.
    case.assertNotIn("pruebas.test_relevo_investigacion", sys.modules)
    client = planificar.distribution(root)
    leaf = _published_leaf(root, project_id, for_handoff=True)

    accounts = get_user_model().objects.count()
    ledger = _ledger()
    previous = timeline(project_id).last()
    cutoff = previous.sequence if previous else 0
    identity = client.open_profile(root / "kit", "voluntario").agent_id
    data = dict(leaf=asdict(leaf), identity=identity, alias="Lira14",
                minutes=max(20, leaf.estimated_minutes), tokens=max(400, leaf.estimated_tokens),
                transport=transport, request_id=uuid4().hex)
    content = dict(progress=dict(source_ids=[], pending=[], finding="Hallazgo ficticio cedido",
                                 doubt="Duda ficticia cedida", next_step="Contrastar el dato ficticio",
                                 reason="Cesión del ensayo P14"))
    with _local_transport(case, identity, transport) as operations:
        result = hoja.participate(client, root / "kit", data, review=_review, work=lambda lease: content)
    case.assertEqual(result["status"], "released")
    case.assertEqual(operations, ["open_session", "select_task", "reserve_task",
                                  "save_progress", "release_task", "close_session"])

    rows = timeline(project_id, event_id=leaf.event_id).filter(sequence__gt=cutoff)
    progress = rows.get(kind="handoff.progress", actor_id=identity)
    case.assertFalse(rows.filter(kind="handoff.delivery").exists())
    _, reservations, _ = mercado._state(project_id, None)
    booking = reservations[progress.data["input"]["reservation_id"]]
    case.assertEqual(booking["agent_id"], identity)
    case.assertIs(booking["founder"], False)
    case.assertTrue(booking["released"])
    case.assertEqual(get_user_model().objects.count(), accounts)
    case.assertEqual(_ledger(), ledger)
    return progress


def _start_volunteer(case, root, project_id, transport, *, pause_before_ack=False, progress=None):
    """P14 y P15 usan la investigación ya montada y una instalación independiente."""
    from django.contrib.auth import get_user_model
    from kit import planificar
    from kit.nucleo.envios import OutcomeUnavailable
    from servidor.agentes import canales, hoja_local as hoja
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot

    accounts = get_user_model().objects.count()
    before = _ledger()
    client = planificar.distribution(root)
    destination = root / "kit"
    leaf = _published_leaf(root, project_id, progress=progress)
    version = snapshot(project_id).nodes[leaf.question_id]["version"]
    case.assertIs(type(version), int)
    case.assertEqual(leaf.target_version, f"V{version}")
    profile = client.open_profile(destination, "voluntario")
    identity = profile.agent_id
    minutes = max(20, leaf.estimated_minutes)
    tokens = max(400, leaf.estimated_tokens)
    uid = uuid4().hex
    previous = timeline(leaf.project_id).last()
    cutoff = previous.sequence if previous else 0
    links = []
    reports = []

    def watch_usage(host):
        return _watch_usage(case, host, identity, uid, before, reports)

    def work(lease):
        for key, fragment in (("tree_url", "ficha"), ("channel_url", "canal")):
            url = urlsplit(lease["question"][key])
            query = parse_qs(url.query)
            case.assertEqual(query["pregunta"], [leaf.question_id])
            case.assertEqual(query["version"], [str(version)])
            case.assertEqual(url.fragment, fragment)
        if progress is not None:
            # El avance cedido se hereda antes de cualquier depósito o cargo.
            rows = timeline(project_id, event_id=leaf.event_id)
            booking = rows.get(kind="market.reserve", actor_id=identity, sequence__gt=cutoff)
            case.assertEqual(booking.data["slot_id"], progress.data["slot_id"])
            case.assertIs(booking.data["founder"], False)
            case.assertFalse(rows.filter(kind="handoff.delivery", sequence__gt=cutoff).exists())
            case.assertEqual(_ledger(), before)
            case.assertNotEqual(identity, progress.actor_id)
            handoff = lease["handoff"]
            case.assertIsInstance(handoff, dict)
            for key in ("progress_id", "next_step"):
                case.assertEqual(handoff[key], progress.data["input"][key])
            # Quien cedió puede volver a entrar con otra sesión. El crédito
            # y el enlace deben proceder de la entrada que guardó este avance.
            joined = rows.get(kind="channel.join", actor_id=progress.actor_id,
                              sequence=progress.data["join_sequence"])
            origin = canales._receipt(joined)
            case.assertEqual(origin["author"]["agent_id"], progress.actor_id)
            case.assertEqual(handoff["previous"], {
                "author": origin["author"], "tracking_url": origin["tracking_url"],
            })
            case.assertNotIn("finding", handoff)
            case.assertNotIn("doubt", handoff)
        links.append(lease["tracking_url"])
        return dict(
            progress=dict(source_ids=[], pending=[], finding="Dato ficticio durable",
                          doubt="Duda ficticia", next_step="Revisar", reason="Ensayo P14"),
            delivery=dict(text="Entrega ficticia durable", source_ids=[], measured_tokens=37),
        )

    data = dict(leaf=asdict(leaf), identity=identity, alias="Vega14",
                minutes=minutes, tokens=tokens, transport=transport, request_id=uid)
    pause = _pause_before_ack(case, uid) if pause_before_ack else _pause_before_receipt()
    with (_local_transport(case, identity, transport, watch_usage=watch_usage) as operations,
          pause as receipts, case.assertRaises((OSError, OutcomeUnavailable))):
        hoja.participate(client, destination, data, review=_review, work=work)

    case.assertEqual(operations, ["open_session", "select_task", "reserve_task",
                                  "save_progress", "submit_delivery", "release_task"])
    case.assertEqual(get_user_model().objects.count(), accounts)
    link, = links
    ledger, = reports
    case.assertEqual(_ledger(), ledger)
    receipt_id = _check_deposit(case, leaf, identity, uid, link, acknowledged=False,
                                new_usage=ledger["usage"].keys() - before["usage"].keys())
    case.assertEqual(receipts, [receipt_id])
    if progress is not None:
        entry = timeline(project_id).get(kind="handoff.delivery", data__receipt_id=receipt_id)
        case.assertEqual(entry.data["slot_id"], progress.data["slot_id"])
        case.assertNotEqual(entry.data["input"]["reservation_id"], progress.data["input"]["reservation_id"])
    end = _check_activity(case, project_id, cutoff, identity, recovering=False)
    return dict(data=data, accounts=accounts, receipt_id=receipt_id, tracking_url=link,
                ledger=ledger, cutoff=end, local_receipt=pause_before_ack)


def _recover_volunteer(case, root, state, transport, *, lose_outcome=False):
    from django.contrib.auth import get_user_model
    from kit import planificar
    from kit.cliente import LeafOffer
    from kit.nucleo.envios import OutcomeUnavailable
    from servidor.agentes import hoja_local as hoja

    client = planificar._client(root / "distribucion")
    destination = root / "kit"
    data = dict(state["data"], transport=transport)
    leaf = LeafOffer(**data["leaf"])
    identity, uid = data["identity"], data["request_id"]
    # El depósito y su cargo deben seguir confirmados al arrancar el hijo,
    # antes de que la reconexión pueda escribir el acuse.
    case.assertEqual(_ledger(), state["ledger"])
    receipt_id = _check_deposit(case, leaf, identity, uid, state["tracking_url"], acknowledged=False)
    case.assertEqual(receipt_id, state["receipt_id"])
    profile = client.open_profile(destination, "voluntario", expected_agent_id=identity)
    case.assertEqual(profile.agent_id, identity)
    drop = state["receipt_id"] if lose_outcome else None
    with _local_transport(case, identity, transport, drop_receipt_id=drop) as operations:
        if lose_outcome:
            with case.assertRaises((OSError, OutcomeUnavailable)):
                hoja.participate(client, destination, data, review=_review, work=None)
        else:
            result = hoja.participate(client, destination, data, review=_review, work=None)

    expected = ["open_session"] if state["local_receipt"] else ["open_session", "get_outcome"]
    case.assertEqual(operations, expected)
    case.assertEqual(get_user_model().objects.count(), state["accounts"])
    receipt_id = _check_deposit(case, leaf, identity, uid, state["tracking_url"],
                                acknowledged=not lose_outcome)
    case.assertEqual(receipt_id, state["receipt_id"])
    case.assertEqual(_ledger(), state["ledger"])
    _check_activity(case, leaf.project_id, state["cutoff"], identity, recovering=True)
    if lose_outcome:
        return None
    case.assertEqual(result["receipt_id"], state["receipt_id"])
    case.assertEqual(result["tracking_url"], state["tracking_url"])
    case.assertEqual(result["reception"], "recorded")
    case.assertEqual(result["target_version"], leaf.target_version)
    return result


def _check_handoff_credit(case, state):
    """Reconstruir las dos entradas de la plaza a partir del comprobante ya acusado."""
    from servidor.agentes import canales, relevo
    from servidor.investigacion.acciones import timeline

    data = state["data"]
    leaf = data["leaf"]
    project_id, event_id = leaf["project_id"], leaf["event_id"]
    rows = timeline(project_id, event_id=event_id)
    delivery = rows.get(kind="handoff.delivery", data__receipt_id=state["receipt_id"])
    case.assertEqual(delivery.data["input"]["delivery_id"], data["request_id"])
    successor = relevo.acknowledged_entry(delivery)
    case.assertEqual(successor["author"]["agent_id"], data["identity"])
    case.assertEqual(successor["tracking_url"], state["tracking_url"])

    # El sucesor también guardó un avance. Buscar el último de la misma
    # plaza anterior a su reserva para identificar al cedente original.
    booking = rows.get(kind="market.reserve", data__reservation_id=delivery.data["input"]["reservation_id"])
    slot = {f"data__{key}": delivery.data[key]
            for key in ("task_id", "task_version", "target_version", "role", "slot_id")}
    progress = rows.filter(kind="handoff.progress", sequence__lt=booking.sequence, **slot).last()
    case.assertIsNotNone(progress)
    case.assertNotEqual(progress.actor_id, data["identity"])
    origin = canales._receipt(rows.get(kind="channel.join", actor_id=progress.actor_id,
                                       sequence=progress.data["join_sequence"]))
    case.assertNotEqual(origin["tracking_url"], successor["tracking_url"])

    public = relevo.public_leaf_handoffs(project_id, [event_id], until=timeline(project_id).last().sequence)
    for entry, saved, continued in ((origin, True, False), (successor, False, True)):
        matches = [item for item in public[event_id] if item["tracking_url"] == entry["tracking_url"]]
        case.assertEqual(len(matches), 1)
        case.assertIs(matches[0]["saved"], saved)
        case.assertIs(matches[0]["continued"], continued)
    case.assertEqual(_ledger(), state["ledger"])


def _other_installation(case, root, state, transport):
    """Conocer el alias, la oferta y la referencia no transfiere el comprobante."""
    from django.contrib.auth import get_user_model
    from kit import planificar
    from kit.cliente import LeafOffer
    from servidor.agentes import hoja_local as hoja

    client = planificar.distribution(root)
    destination = root / "kit"
    other = client.open_profile(destination, "voluntario")
    original = state["data"]
    case.assertNotEqual(other.agent_id, original["identity"])
    data = dict(original, identity=other.agent_id, transport=transport)
    with _local_transport(case, other.agent_id, transport) as operations:
        with case.assertRaises(hoja.Rejected) as error:
            hoja.participate(client, destination, data, review=_review, work=None)
    case.assertEqual(error.exception.error["code"], "outcome_unavailable")
    case.assertEqual(operations, [])
    case.assertEqual(get_user_model().objects.count(), state["accounts"])
    case.assertEqual(_ledger(), state["ledger"])
    _check_deposit(case, LeafOffer(**original["leaf"]), original["identity"],
                   original["request_id"], state["tracking_url"], acknowledged=False)


def _wrong_version(case, root, state, transport):
    from kit import planificar
    from servidor.agentes import hoja_local as hoja

    client = planificar._client(root / "distribucion")
    original = state["data"]
    version = "V2" if original["leaf"]["target_version"] == "V1" else "V1"
    data = dict(original, transport=transport, leaf=dict(original["leaf"], target_version=version))
    with _local_transport(case, original["identity"], transport) as operations:
        with case.assertRaises(hoja.Rejected) as error:
            hoja.participate(client, root / "kit", data, review=_review, work=None)
    case.assertEqual(error.exception.error["code"], "request_conflict")
    case.assertEqual(operations, [])
    case.assertEqual(_ledger(), state["ledger"])


def _repeat_work(case, root, state, transport):
    """Reabrir el perfil sin acuse y volver a intentar trabajar con la misma solicitud."""
    from django.contrib.auth import get_user_model
    from kit import planificar
    from kit.cliente import LeafOffer
    from servidor.agentes import hoja_local as hoja

    client = planificar._client(root / "distribucion")
    data = dict(state["data"], transport=transport)
    leaf = LeafOffer(**data["leaf"])
    work = Mock(side_effect=AssertionError("Se solicitó un segundo escrito"))
    with _local_transport(case, data["identity"], transport) as operations:
        with case.assertRaises(hoja.Rejected) as error:
            hoja.participate(client, root / "kit", data, review=_review, work=work)
    # El menú se revisa antes de abrir la bandeja. Si la convocatoria ya
    # terminó, también debe rechazarse antes de contactar al anfitrión.
    case.assertIn(error.exception.error["code"],
                  ("request_conflict", "task_no_longer_open", "task_version_changed"))
    work.assert_not_called()
    case.assertEqual(operations, [])
    case.assertEqual(get_user_model().objects.count(), state["accounts"])
    case.assertEqual(_ledger(), state["ledger"])
    case.assertEqual(_check_activity(case, leaf.project_id, state["cutoff"], data["identity"],
                                     recovering=True), state["cutoff"])
    receipt = _check_deposit(case, leaf, data["identity"], data["request_id"],
                             state["tracking_url"], acknowledged=False)
    case.assertEqual(receipt, state["receipt_id"])


def _check_history(private, scenario):
    from django.db import connection

    database = _database_path(private)
    if (connection.vendor != "sqlite" or Path(connection.settings_dict["NAME"]) != database
            or database.is_symlink() or connection.in_atomic_block
            or scenario.startswith("real-") and not database.is_file()):
        raise AssertionError("Se requiere la base privada confirmada del montaje")
    # Comprobar el archivo abierto, también al reanudar en otro proceso.
    with connection.cursor() as cursor:
        cursor.execute("PRAGMA database_list")
        main = [path for _, name, path in cursor.fetchall() if name == "main"]
    if main != [str(database.resolve())] or not database.is_file():
        raise AssertionError("La conexión no abrió la base privada reservada")


def _real_child(scenario, private):
    from kit.nucleo import instalar

    _check_history(private, scenario)
    _, stage, initial, reconnect = scenario.split("-")
    setup_path = private / "montaje.json"
    if stage == "oferta":
        from kit import planificar

        project_id = os.environ["LA_HORDA_PROYECTO_P14"]
        _check_setup(project_id)
        root = instalar.private(private / "instalacion-cedente")
        planificar.distribution(root)
        try:
            _published_leaf(root, project_id, for_handoff=True)
        except _NoOffer:
            return _NO_OFFER
        # El turno redescubre la oferta, sin confiar en una selección anterior.
        instalar.write_private_json(setup_path, dict(project_id=project_id))
        return 0
    case = unittest.TestCase()
    root = instalar.private(private / "instalacion")
    state_path = private / "caso-real.json"
    if _starts_turn(scenario):
        project_id = instalar.read_private_json(setup_path)["project_id"]
        # Repetir la comprobación tras cerrar el montaje y antes de abrir sesión.
        _check_setup(project_id)
        progress = _yield_leaf(case, instalar.private(private / "instalacion-cedente"), project_id, initial)
        state = _start_volunteer(case, root, project_id, initial, pause_before_ack=stage == "guardar",
                                 progress=progress)
        instalar.write_private_json(state_path, state)
    elif stage == "ajena":
        other = instalar.private(private / "otra-instalacion")
        _other_installation(case, other, instalar.read_private_json(state_path), reconnect)
    elif stage == "version":
        _wrong_version(case, root, instalar.read_private_json(state_path), reconnect)
    elif stage == "repetir":
        _repeat_work(case, root, instalar.read_private_json(state_path), reconnect)
    elif stage == "atribucion":
        _check_handoff_credit(case, instalar.read_private_json(state_path))
    elif stage in ("corte", "recuperar"):
        state = instalar.read_private_json(state_path)
        case.assertEqual(state["data"]["transport"], initial)
        _recover_volunteer(case, root, state, reconnect, lose_outcome=stage == "corte")
    else:
        raise ValueError("Fase desconocida")
    return 0


def _private_apps():
    """Las aplicaciones del ensayo local, sin importar sus ajustes de PostgreSQL."""
    from servidor.portal import WEB_APPS

    return [*WEB_APPS, "servidor.investigacion", "servidor.agentes", "servidor.conocimiento",
            "servidor.integridad", "servidor.telemetria", "servidor.administracion"]


def _configure_private_database(settings, module, database):
    """Preparar la conexión del hijo sin heredar la configuración del piloto."""
    if (os.environ.get("LA_HORDA_SOLO_FICTICIOS") != "1"
            or os.environ.get("LA_HORDA_BASE_RESERVADA") != f"sqlite:{database}"
            or Path(module.__file__).resolve() != _SCRIPT
            or "DJANGO_SETTINGS_MODULE" in os.environ):
        raise AssertionError("El hijo heredó ajustes ajenos al ensayo")
    if not settings.configured:
        # El supervisor puede cargar la prueba por ruta. Configurar el hijo
        # directamente, sin resolver de nuevo el paquete pruebas por nombre.
        from servidor import portal

        # Los ajustes web son los del portal, como en pruebas.portal_case.
        # La base, la clave y las aplicaciones del hijo prevalecen sobre ellos.
        options = {key: value for key, value in vars(portal).items() if key.isupper()}
        options.update(
            SETTINGS_MODULE=module.__name__,
            DATABASES={"default": {
                "ENGINE": "django.db.backends.sqlite3",
                "NAME": str(database),
            }},
            SECRET_KEY="solo-ficticios-prueba-local-p14",
            DEBUG=False,
            ALLOWED_HOSTS=["127.0.0.1", "localhost", "[::1]"],
            USE_TZ=True,
            TIME_ZONE="UTC",
            ROOT_URLCONF="servidor.urls",
            INSTALLED_APPS=_private_apps(),
        )
        settings.configure(**options)
    if getattr(settings, "SETTINGS_MODULE", None) != module.__name__:
        raise AssertionError("El hijo cargó un módulo de ajustes ajeno al ensayo")
    databases = settings.DATABASES
    if (set(databases) != {"default"} or databases["default"]["ENGINE"] != "django.db.backends.sqlite3"
            or Path(databases["default"]["NAME"]) != database):
        raise AssertionError("La conexión configurada no corresponde a la base reservada")


def _run_child(scenario):
    os.umask(0o077)
    if os.environ.get("LA_HORDA_SOLO_FICTICIOS") != "1" or "DJANGO_SETTINGS_MODULE" in os.environ:
        raise AssertionError("El hijo requiere un entorno ficticio sin ajustes heredados")
    private = Path(os.environ["LA_HORDA_PRUEBA_PRIVADA"])
    database = _reserved_database(private, scenario, os.environ)

    # _second_leaf es dueño del arranque y de las migraciones del montaje.
    # Dejarle el TMPDIR vacío y la reserva, sin importar sus ajustes por adelantado.
    if _prepares_tree(scenario):
        return _with_published_tree(private, scenario)

    if scenario == "arranque-reserva":
        return 0
    import django
    from django.conf import settings

    if settings.configured:
        raise AssertionError("El hijo recibió Django ya configurado")
    if scenario == "arranque-modulo":
        # Reproducir la selección de kit.planificar solo en este hijo,
        # después de verificar la reserva y sin arrancar las aplicaciones.
        os.environ["DJANGO_SETTINGS_MODULE"] = "servidor.ensayo"
        from herramientas.postgresql import Cluster

        params = {
            "dbname": "ensayo_ficticio",
            "host": str(private / "postgresql-ficticio"),
            "port": 54321,
            "user": "usuario_ficticio",
        }
        with patch.object(Cluster, "connection", return_value=params) as cluster_connection:
            from servidor import ensayo

            cluster_connection.assert_called_once_with()
        case = unittest.TestCase()
        case.assertEqual(ensayo.__name__, "servidor.ensayo")
        default = ensayo.DATABASES["default"]
        case.assertEqual(default["ENGINE"], "django.db.backends.postgresql")
        case.assertEqual((default["NAME"], default["HOST"], default["PORT"], default["USER"]),
                         (params["dbname"], params["host"], params["port"], params["user"]))
        case.assertFalse(settings.configured)
        case.assertFalse(database.exists())
        # Una aplicación nueva del ensayo también debe llegar a los hijos privados.
        case.assertCountEqual(_private_apps(), ensayo.INSTALLED_APPS)
        return 0

    ajustes = sys.modules[__name__]
    # Configurar explícitamente antes de importar los modelos. SQLite crea el
    # archivo del caso aislado al conectar. La recuperación exige el del montaje.
    _configure_private_database(settings, ajustes, database)
    if scenario == "arranque-aislado":
        case = unittest.TestCase()
        case.assertNotIn("pruebas.test_voluntario_investigacion", sys.modules)
        case.assertNotIn("servidor.ensayo", sys.modules)
        case.assertNotIn("DJANGO_SETTINGS_MODULE", os.environ)
        case.assertEqual(Path(settings.DATABASES["default"]["NAME"]), database)
        case.assertFalse(database.exists())
        return 0
    if scenario == "arranque-ajustes":
        return 0
    if scenario == "arranque-configurado":
        case = unittest.TestCase()
        case.assertTrue(settings.configured)
        case.assertEqual(settings.SETTINGS_MODULE, ajustes.__name__)
        _configure_private_database(settings, ajustes, database)
        other = private / "otra.db"
        # Primero discrepa la reserva. Después la reserva coincide con la ruta
        # pedida y solo la conexión ya configurada puede delatar el cambio.
        with case.assertRaisesRegex(AssertionError, "ajustes ajenos"):
            _configure_private_database(settings, ajustes, other)
        with (patch.dict(os.environ, LA_HORDA_BASE_RESERVADA=f"sqlite:{other}"),
              case.assertRaisesRegex(AssertionError, "La conexión configurada no corresponde")):
            _configure_private_database(settings, ajustes, other)
        case.assertEqual(os.environ["LA_HORDA_BASE_RESERVADA"], f"sqlite:{database}")
        _configure_private_database(settings, ajustes, database)
        case.assertEqual(Path(settings.DATABASES["default"]["NAME"]), database)

        from django.db import connections

        case.assertEqual(set(connections), {"default"})
        case.assertEqual(Path(connections["default"].settings_dict["NAME"]), database)
        case.assertIsNone(connections["default"].connection)
        case.assertFalse(database.exists())
        case.assertFalse(other.exists())
        return 0

    from django.db import connections

    default = connections["default"].settings_dict
    if (default["ENGINE"] != "django.db.backends.sqlite3" or Path(default["NAME"]) != database
            or set(connections) != {"default"}):
        raise AssertionError("Django no adoptó la reserva privada")
    if scenario == "arranque-conexion":
        # Abrir SQLite sin ejecutar consultas antes de cargar las aplicaciones.
        # La fase de arranque completo coteja la ruta con PRAGMA database_list.
        connections["default"].ensure_connection()
        if not database.is_file() or database.is_symlink():
            raise AssertionError("SQLite no creó la base privada reservada")
        return 0
    django.setup()
    if scenario == "arranque-aplicaciones":
        return 0
    if scenario.startswith("real-"):
        return _real_child(scenario, private)
    _check_history(private, scenario)
    if scenario == "arranque":
        return 0
    if scenario in ("arranque-escritura", "arranque-lectura"):
        with connections["default"].cursor() as cursor:
            if scenario == "arranque-escritura":
                cursor.execute("CREATE TABLE turno_ficticio (referencia TEXT NOT NULL)")
                cursor.execute("INSERT INTO turno_ficticio VALUES (%s)", ["turno-p14"])
            else:
                cursor.execute("SELECT referencia FROM turno_ficticio")
                if cursor.fetchall() != [("turno-p14",)]:
                    raise AssertionError("El segundo hijo no retomó el turno ficticio")
        return 0

    from kit.cliente import LeafChanged, LeafOffer
    from kit.nucleo.envios import OutcomeUnavailable
    from servidor.agentes import hoja_local as hoja
    from servidor.agentes import mercado

    if scenario == "arranque-cliente":
        case = unittest.TestCase()
        case.assertTrue(callable(hoja.participate))
        case.assertNotIn("servidor.ensayo", sys.modules)
        return 0

    class ChildTests(unittest.TestCase):
        @staticmethod
        def _leaf():
            return LeafOffer(
                project_id="proyecto-ficticio",
                event_id="evento-ficticio",
                question_id="P7",
                target_version="V2",
                leaf_cut=17,
                task_id="tarea-ficticia",
                task_version="t1",
                role="investigar",
                skill="fuentes",
                estimated_minutes=20,
                estimated_tokens=400,
            )

        def _preview(self, leaf, menu, graph, captured):
            def offers(graph_arg, *, session):
                self.assertIs(graph_arg, graph)
                captured["session"] = session
                return [asdict(item) for item in graph.offers]

            def local_reverse(name, *, args, query):
                return (
                    f"/proyecto/{args[0]}?vista={query['vista']}"
                    f"&pregunta={query['pregunta']}&version={query['version']}"
                )

            with (
                patch.object(hoja, "snapshot", return_value=graph) as snapshot,
                patch.object(hoja, "leaf_offers_at", offers),
                patch.object(hoja, "LeafList", return_value=menu) as listing,
                patch.object(hoja, "reverse", local_reverse),
            ):
                try:
                    return hoja._review_leaf(leaf, "voluntario-ficticio", 20, 400)
                finally:
                    snapshot.assert_called_once_with(leaf.project_id)
                    listing.assert_called_once_with(leaf.project_id, [asdict(item) for item in graph.offers])
                    menu.confirm.assert_called_once_with(leaf)

        def test_oferta_con_pregunta_retirada_o_actualizada(self):
            leaf = self._leaf()
            # Una oferta rezagada no autoriza mostrar el texto de otra versión.
            for nodes, code in (
                ({}, "task_no_longer_open"),
                ({leaf.question_id: {"version": 3}}, "task_version_changed"),
            ):
                with self.subTest(motivo=code):
                    menu = Mock()
                    menu.confirm.return_value = leaf
                    graph = SimpleNamespace(offers=[leaf], nodes=nodes)
                    with self.assertRaises(hoja.Rejected) as rejection:
                        self._preview(leaf, menu, graph, {})
                    self.assertEqual(rejection.exception.error["code"], code)

        def test_version_invalida_no_abre_sesion(self):
            leaf = self._leaf()
            identity = "voluntario-ficticio"
            data = dict(leaf=asdict(leaf), identity=identity, alias="Lira14", minutes=20,
                        tokens=400, transport="mcp", request_id=uuid4().hex)
            member = _Member(identity, private / "voluntario.key", _Host("/seguimiento/ficticio"))
            dispatch = member.transports["mcp"] = Mock()
            review, work = Mock(), Mock()
            # Incluso si el menú aún confirma V2, solo el nodo entero 2 puede
            # autorizar la vista previa y la posterior apertura de sesión.
            for version in (3, "V2", "2", 2.0, True, None):
                graph = SimpleNamespace(nodes={leaf.question_id: {"version": version}})
                with (
                    self.subTest(version=version),
                    patch.object(hoja, "_Profile", return_value=member),
                    patch.object(hoja, "snapshot", return_value=graph),
                    patch.object(hoja, "leaf_offers_at", return_value=[asdict(leaf)]),
                    patch.object(hoja, "LeafList") as listing,
                ):
                    listing.return_value.confirm.return_value = leaf
                    with self.assertRaises(hoja.Rejected) as rejection:
                        hoja.participate(object(), private, data, review=review, work=work)
                    self.assertEqual(rejection.exception.error["code"], "task_version_changed")
                    review.assert_not_called()
                    dispatch.assert_not_called()
                    work.assert_not_called()

        def test_reconexion_con_bandeja_de_otra_hoja(self):
            leaf = self._leaf()
            identity = "voluntario-ficticio"
            uid = uuid4().hex
            session = mercado.Session(identity, "reconexion", frozenset({leaf.skill}),
                                      20, 0, questions=frozenset({leaf.question_id}))
            saved = dict(session_id="original", leaf=asdict(leaf), link="/seguimiento/ficticio")
            host = _Host(saved["link"])
            member = _Member(identity, private / "voluntario.key", host)
            transport = _ReconnectTransport(identity, uid, None)
            box = Mock()
            box.reference.return_value = SimpleNamespace(
                scope=hoja.DeliveryScope(identity, leaf.project_id, "P4", "otra-tarea"))
            with self.assertRaises(hoja.Rejected) as rejection:
                hoja._recover(member, transport, session, leaf, uid, box, saved)
            self.assertEqual(rejection.exception.error["code"], "request_conflict")
            self.assertEqual(host.admissions, [])
            self.assertEqual(transport.operations, [])
            self.assertEqual(host.usages, [])
            self.assertEqual(host.acknowledgements, [])
            box.acknowledge.assert_not_called()

        def test_reconexion_no_acusa_un_comprobante_cruzado(self):
            leaf = self._leaf()
            identity, uid = "voluntario-ficticio", uuid4().hex
            session = mercado.Session(identity, "reconexion", frozenset({leaf.skill}),
                                      20, 0, questions=frozenset({leaf.question_id}))
            saved = dict(session_id="original", leaf=asdict(leaf), link="/seguimiento/ficticio")
            scope = hoja.DeliveryScope(identity, leaf.project_id, leaf.question_id, leaf.task_id)
            reference = SimpleNamespace(scope=scope, session_id=saved["session_id"], delivery_id=uid)
            for field in ("session_id", "delivery_id"):
                with self.subTest(referencia=field):
                    host = _Host(saved["link"])
                    member = _Member(identity, private / "voluntario.key", host)
                    transport = _ReconnectTransport(identity, uid, None)
                    box = Mock()
                    box.reference.return_value = deepcopy(reference)
                    setattr(box.reference.return_value, field, "otra-referencia")
                    with self.assertRaises(hoja.Rejected) as rejection:
                        hoja._recover(member, transport, session, leaf, uid, box, saved)
                    self.assertEqual(rejection.exception.error["code"], "request_conflict")
                    self.assertEqual(host.admissions, [])
                    self.assertEqual(transport.operations, [])
                    box.acknowledge.assert_not_called()

            receipt = dict(agent_id=identity, session_id=saved["session_id"], delivery_id=uid,
                           task_id=leaf.task_id, task_version=leaf.task_version,
                           target_version=leaf.target_version, tracking_url=saved["link"],
                           receipt_id="recibo-ficticio", received_at="2026-01-01T00:00:00+00:00",
                           late=False, reception="recorded")
            for local in (True, False):
                for field in ("task_id", "delivery_id", "agent_id", "tracking_url"):
                    with self.subTest(local=local, campo=field):
                        host = _Host(saved["link"])
                        member = _Member(identity, private / "voluntario.key", host)
                        crossed = dict(receipt, **{field: "otra-referencia"})
                        transport = _ReconnectTransport(identity, uid, crossed)
                        box = Mock()
                        box.reference.return_value = reference
                        if local:
                            box.local_receipt.return_value = crossed
                        else:
                            box.local_receipt.side_effect = OutcomeUnavailable
                            box.recover.side_effect = lambda **kw: kw["dispatch"](
                                "get_outcome", dict(session_id=kw["session_id"], delivery_id=kw["delivery_id"]))
                        with self.assertRaises(hoja.Rejected) as rejection:
                            hoja._recover(member, transport, session, leaf, uid, box, saved)
                        self.assertEqual(rejection.exception.error["code"], "outcome_unavailable")
                        self.assertEqual(transport.operations, [] if local else ["get_outcome"])
                        box.acknowledge.assert_not_called()
                        self.assertEqual(host.usages, [])
                        self.assertEqual(host.acknowledgements, [])

        def test_reconexion_exige_comprobante_completo_y_credito_propio(self):
            leaf = self._leaf()
            identity, uid = "voluntario-ficticio", uuid4().hex
            session = mercado.Session(identity, "reconexion", frozenset({leaf.skill}),
                                      20, 0, questions=frozenset({leaf.question_id}))
            saved = dict(session_id="original", leaf=asdict(leaf), link="/seguimiento/ficticio")
            scope = hoja.DeliveryScope(identity, leaf.project_id, leaf.question_id, leaf.task_id)
            receipt = dict(agent_id=identity, session_id=saved["session_id"], delivery_id=uid,
                           task_id=leaf.task_id, task_version=leaf.task_version,
                           target_version=leaf.target_version, tracking_url=saved["link"],
                           receipt_id="recibo-ficticio", received_at="2026-01-01T00:00:00+00:00",
                           late=False, reception="recorded")
            for local in (True, False):
                for field, value in (("receipt_id", ""), ("received_at", None), ("late", 0),
                                     ("credit", {"agent_id": "otro-autor"})):
                    with self.subTest(local=local, campo=field):
                        host = _Host(saved["link"])
                        member = _Member(identity, private / "voluntario.key", host)
                        member.sign = Mock(wraps=member.sign)
                        transport = _ReconnectTransport(identity, uid, receipt)
                        box = Mock()
                        box.reference.return_value = SimpleNamespace(
                            scope=scope, session_id=saved["session_id"], delivery_id=uid)

                        def damaged(reply):
                            reply = reply.copy()
                            if value is None:
                                del reply[field]
                            else:
                                reply[field] = value
                            return reply

                        def dispatch(operation, request):
                            return damaged(transport(operation, request))

                        if local:
                            box.local_receipt.return_value = damaged(receipt)
                        else:
                            box.local_receipt.side_effect = OutcomeUnavailable
                            box.recover.side_effect = lambda **kw: kw["dispatch"](
                                "get_outcome", dict(session_id=kw["session_id"], delivery_id=kw["delivery_id"]))
                        with self.assertRaises(hoja.Rejected) as error:
                            hoja._recover(member, dispatch, session, leaf, uid, box, saved)
                        self.assertEqual(error.exception.error["code"], "outcome_unavailable")
                        box.acknowledge.assert_not_called()
                        member.sign.assert_not_called()
                        self.assertEqual(transport.operations, [] if local else ["get_outcome"])
                        self.assertEqual(host.usages, [])
                        self.assertEqual(host.acknowledgements, [])

        def test_hoja_vigente_y_relevo_propio(self):
            leaf = self._leaf()
            sibling = replace(leaf, question_id="P4", task_id="otra-tarea", event_id="otro-evento",
                              target_version="V1", leaf_cut=11)
            graph = SimpleNamespace(offers=[sibling, leaf], nodes={
                "P1": {"children": ["P4", "P7"]},
                sibling.question_id: {"version": 1, "text": "Otra rama", "closure_criteria": []},
                leaf.question_id: {
                    "version": 2,
                    "text": "Pregunta ficticia",
                    "closure_criteria": ["Criterio ficticio"],
                }
            })
            captured = {}
            menu = Mock()
            menu.confirm.return_value = leaf
            context = self._preview(leaf, menu, graph, captured)

            reader = captured["session"]
            self.assertEqual(reader.agent_id, "voluntario-ficticio")
            self.assertEqual(reader.session_id, "consulta")
            self.assertEqual(reader.minutes, 20)
            self.assertEqual(reader.tokens, 400)
            self.assertEqual(reader.questions, frozenset({leaf.question_id}))
            self.assertEqual(context["text"], "Pregunta ficticia")
            self.assertEqual(context["closure_criteria"], ["Criterio ficticio"])
            url = "/proyecto/proyecto-ficticio?vista=arbol&pregunta=P7&version=2"
            self.assertEqual(context["tree_url"], url + "#ficha")
            self.assertEqual(context["channel_url"], url + "#canal")

            graph.offers = [replace(leaf, task_version="t2")]
            changed = Mock()
            changed.confirm.side_effect = LeafChanged("versión ficticia cambiada")
            with self.assertRaises(hoja.Rejected) as rejection:
                self._preview(leaf, changed, graph, {})
            self.assertEqual(rejection.exception.error["code"], "task_version_changed")

            graph.offers = []
            closed = Mock()
            closed.confirm.return_value = None
            with self.assertRaises(hoja.Rejected) as rejection:
                self._preview(leaf, closed, graph, {})
            self.assertEqual(rejection.exception.error["code"], "task_no_longer_open")

            # El relevo cotejado pertenece a la identidad propia y a una plaza
            # vigente, no a una cuenta ni a una reserva de fundador.
            identity = "voluntario-ficticio"
            session = mercado.Session(
                identity,
                "sesion-original-ficticia",
                frozenset({leaf.skill}),
                20,
                400,
                questions=frozenset({leaf.question_id}),
            )
            link = "https://seguimiento.invalid/ficticio"
            expected = {
                "task_id": leaf.task_id,
                "task_version": leaf.task_version,
                "target_version": leaf.target_version,
                "role": leaf.role,
                "tracking_url": link,
                "slot_id": "plaza-ficticia",
            }
            row = dict(
                expected,
                reservation_id="reserva-ficticia",
                expires_at=200,
                event_id=leaf.event_id,
                released=False,
                founder=False,
            )
            handoff = {"relevo": "ficticio"}
            lease = dict(
                expected,
                reservation_id="reserva-ficticia",
                expires_at=200,
                handoff=handoff,
                project_id=leaf.project_id,
                question_id=leaf.question_id,
                event_id=leaf.event_id,
                channel_id=leaf.event_id,
                session_id=session.session_id,
                agent_id=identity,
                skill=leaf.skill,
                leaf_cut=leaf.leaf_cut,
                estimated_minutes=leaf.estimated_minutes,
                estimated_tokens=leaf.estimated_tokens,
                founder=False,
                released=False,
            )
            with (
                patch.object(hoja.mercado, "_state", return_value=({}, {"reserva-ficticia": row}, 100)),
                patch.object(hoja.mercado, "_previous", return_value="reserva-ficticia"),
                patch.object(hoja.mercado, "_owned", return_value=row),
                patch.object(hoja.relevo, "handoff", return_value=handoff),
            ):
                checked = hoja._check_lease(session, leaf, lease, expected)
                for wrong in (dict(agent_id="otra-identidad"), dict(founder=True),
                              dict(leaf_cut=sibling.leaf_cut), dict(leaf_cut=float(leaf.leaf_cut)),
                              dict(event_id=sibling.event_id), dict(handoff={"otro": "avance"})):
                    with self.subTest(cambio=wrong), self.assertRaises(hoja.PermissionDenied):
                        hoja._check_lease(session, leaf, dict(lease, **wrong), expected)
            self.assertEqual(checked, {
                "reservation_id": "reserva-ficticia",
                "expires_at": 200,
                "handoff": handoff,
            })

        def _pause_and_reconnect(self, initial_name, reconnect_name, *, division=None, interrupted=False,
                                 console=False, progress_error=None, outbox_error=None, announcement_pause=None,
                                 progress_reply=None, progress_only=False, target_current=None,
                                 deposit=None, receipt_reply=None):
            leaf = self._leaf()
            unsent = (progress_error is not None or progress_reply is not None
                      or outbox_error is not None or announcement_pause == "antes")
            identity = "voluntario-ficticio"
            uid = "12345678123456781234567890123456"
            link = "https://seguimiento.invalid/ficticio"
            data = dict(leaf=asdict(leaf), identity=identity, alias="alias-ficticio",
                        minutes=20, tokens=400, transport=initial_name, request_id=uid)
            session = mercado.Session(identity, "sesion-original-ficticia", frozenset({leaf.skill}),
                                      20, 400, questions=frozenset({leaf.question_id}))
            task = asdict(leaf)
            row = dict(task, released=False, founder=False, reservation_id="reserva-ficticia",
                       slot_id="plaza-ficticia", session_id=session.session_id, agent_id=identity)
            host = _Host(link)
            initial = _PauseTransport(session, link, interrupted=interrupted, progress_error=progress_error,
                                      progress_reply=progress_reply, deposit=deposit,
                                      receipt_reply=receipt_reply)
            client = object()
            divided = False

            @contextmanager
            def local_editing(project_id):
                with hoja.transaction.atomic():
                    yield SimpleNamespace(pk=project_id)
                # Se pierde la respuesta después de confirmar O09, el uso y O11.
                if initial.releases:
                    raise OSError("pausa ficticia después de confirmar")

            def still_atomic(selected, graph):
                self.assertIs(selected, task)
                if initial.operations == ["open_session"]:
                    return not divided
                self.assertEqual(initial.operations, ["open_session", "save_progress"])
                if division == "avance":
                    return False
                if division == "anuncio":
                    return not host.references
                return True

            # Observar al cliente en los dos extremos del anuncio. El validador
            # compartido puede consultar el grafo también durante su propia revisión.
            require_leaf = hoja._require_leaf
            progress_checks = []
            checks = []
            rejections = []

            def check_leaf(project, opened, selected, reservation_id):
                self.assertTrue(hoja.transaction.get_connection().in_atomic_block)
                self.assertEqual((project.pk, opened.session_id, selected, reservation_id),
                                 (leaf.project_id, session.session_id, leaf, row["reservation_id"]))
                if initial.operations == ["open_session"]:
                    progress_checks.append(reservation_id)
                else:
                    checks.append("después" if host.references else "antes")
                try:
                    return require_leaf(project, opened, selected, reservation_id)
                except hoja.Rejected as error:
                    # La bandeja puede traducir el rechazo del despacho a OutcomeUnavailable.
                    rejections.append(error.error["code"])
                    raise

            def reserve(member, call, opened, selected, record):
                # La plaza ya cotejada en el caso de relevo pertenece a este perfil.
                self.assertEqual(selected, leaf)
                self.assertEqual(opened.agent_id, identity)
                self.assertEqual(opened.session_id, session.session_id)
                self.assertEqual(opened.questions, frozenset({leaf.question_id}))
                self.assertEqual(opened.tokens, data["tokens"])
                record.parent.mkdir(mode=0o700)
                hoja.instalar.write_private_json(
                    record, dict(leaf=asdict(selected), session_id=opened.session_id, link=link,
                                 announcement=None))
                lease = dict(reservation_id=row["reservation_id"], expires_at=200, handoff=None)

                def allowed(operation, **effort):
                    return operation in {"save_progress", "submit_delivery", "report_delivery_usage",
                                         "get_outcome", "release_task", "close_session"}

                return Mock(), allowed, link, lease

            def work(lease):
                nonlocal divided
                self.assertEqual(lease["tracking_url"], link)
                self.assertEqual(lease["question"]["text"], "Pregunta ficticia")
                divided = division == "trabajo"
                if division == "corte":
                    # Mantener pregunta, versiones, plaza y condición atómica.
                    # Solo cambia el corte de la tarea durante el trabajo.
                    task["leaf_cut"] += 1
                content = dict(progress=dict(source_ids=[], pending=[], finding="Dato ficticio",
                                             doubt="Duda ficticia", next_step="Revisar", reason="Ensayo"))
                if not progress_only:
                    content["delivery"] = dict(text="Entrega ficticia", source_ids=[], measured_tokens=37)
                return content

            @contextmanager
            def active_profile(destination, agent_id):
                self.assertEqual((destination, agent_id), (root, identity))
                yield

            def console_turn(payload, callback):
                from contextlib import redirect_stdout
                from io import StringIO
                from kit import planificar

                output = StringIO()
                with redirect_stdout(output), patch.object(planificar, "_private_input") as read:
                    if callback is None:
                        read.side_effect = [payload]
                        result = planificar._leaf_turn(client, root, "recuperar", review=_review)
                        read.assert_called_once_with(line=True)
                        self.assertEqual(output.getvalue(), "")
                        return result

                    def private_line(*, line):
                        self.assertTrue(line)
                        if read.call_count == 1:
                            return payload
                        return callback(json.loads(output.getvalue()))

                    read.side_effect = private_line
                    with self.assertRaises(SystemExit) as pause:
                        planificar._leaf_turn(client, root, "trabajar", review=_review)
                    self.assertEqual(read.call_count, 2)
                    if progress_only:
                        self.assertIn("Avance y cesión sin confirmar", pause.exception.code)
                        self.assertNotIn("recuperar", pause.exception.code)
                    elif unsent:
                        self.assertIn("La entrega no se ha enviado", pause.exception.code)
                        self.assertNotIn("recuperar", pause.exception.code)
                    else:
                        self.assertIn("LA_HORDA_KIT=recuperar", pause.exception.code)
                        if announcement_pause == "durante":
                            self.assertIn("Anuncio sin confirmar", pause.exception.code)
                    self.assertNotIn(uid, pause.exception.code)
                    self.assertNotIn("Entrega ficticia", pause.exception.code)

            def participate(transport, name, callback, *, selection=leaf, direct=False):
                # Cada conexión crea un cliente nuevo y vuelve a abrir la bandeja del perfil.
                member = _Member(identity, root / "voluntario.key", host)
                member.transports[name] = transport
                payload = dict(data, transport=name, leaf=asdict(selection))
                with (
                    patch.object(hoja, "_Profile", return_value=member) as profile,
                    patch.object(hoja.entrada, "reviewed_session",
                                 return_value=("kit-ficticio", {"alias": data["alias"]})),
                    patch.object(hoja.instalar, "active_profile", active_profile),
                ):
                    try:
                        if console and selection == leaf and not direct:
                            return console_turn(payload, callback)
                        return hoja.participate(client, root, payload, review=lambda view: True, work=callback)
                    finally:
                        profile.assert_called_once_with(leaf.project_id, leaf.event_id, client, root,
                                                        "voluntario", identity, founder=False)
                        self.assertEqual(member.requested_transports, [name])

            with TemporaryDirectory(dir=private) as tmp:
                root = Path(tmp)
                context = dict(text="Pregunta ficticia", closure_criteria=["Criterio ficticio"],
                               tree_url="/arbol#ficha", channel_url="/arbol#canal")
                with (
                    patch.object(hoja, "_review_leaf", return_value=context),
                    patch.object(hoja, "_reserve", side_effect=reserve),
                    patch.object(hoja.entrada, "save_tracking"),
                    patch.object(hoja, "editing", local_editing),
                    patch.object(mercado, "_state", return_value=({leaf.task_id: task},
                                                                 {row["reservation_id"]: row}, 100)),
                    patch.object(mercado, "_owned", return_value=row),
                    patch.object(mercado, "_validate_task", return_value=object()),
                    patch.object(mercado, "_atomic_check", side_effect=still_atomic),
                    patch.object(hoja, "_require_leaf", check_leaf),
                ):
                    if division in ("trabajo", "corte"):
                        with self.assertRaises(hoja.Rejected) as failure:
                            participate(initial, initial_name, work)
                        self.assertEqual(failure.exception.error["code"], "task_no_longer_open")
                        self.assertEqual(progress_checks, [row["reservation_id"]])
                        self.assertEqual(rejections, ["task_no_longer_open"])
                        self.assertEqual(initial.operations, ["open_session"])
                        self.assertEqual((initial.submissions, initial.releases), (0, 0))
                        self.assertFalse((root / "turnos" / uid / "entrega.sqlite").exists())
                        self.assertEqual(host.references, [])
                        self.assertEqual(host.usages, [])
                        self.assertEqual(host.acknowledgements, [])
                        return
                    if division is not None:
                        announced = division == "anuncio"
                        errors = (hoja.Rejected, OutcomeUnavailable) if announced else hoja.Rejected
                        with self.assertRaises(errors) as failure:
                            participate(initial, initial_name, work)
                        if isinstance(failure.exception, hoja.Rejected):
                            self.assertEqual(failure.exception.error["code"], "task_no_longer_open")
                        self.assertEqual(checks, ["antes", "después"] if announced else ["antes"])
                        self.assertEqual(rejections, ["task_no_longer_open"])
                        self.assertEqual(len(host.references), 1 if announced else 0)
                        self.assertEqual((root / "turnos" / uid / "entrega.sqlite").exists(), announced)
                        self.assertEqual(initial.operations, ["open_session", "save_progress"])
                        self.assertEqual((initial.submissions, initial.releases), (0, 0))
                        self.assertEqual(host.usages, [])
                        self.assertEqual(host.acknowledgements, [])
                        return
                    if announcement_pause is not None:
                        from kit.nucleo.envios import DeliveryRef

                        # Observar la preparación real sin exigir que una bandeja
                        # aún sin despacho admita recuperar un comprobante.
                        stage = hoja.Outbox.stage
                        staged = []

                        def observe_stage(box, *, agent_id, delivery):
                            ref = DeliveryRef.from_delivery(agent_id, deepcopy(delivery))
                            result = stage(box, agent_id=agent_id, delivery=delivery)
                            staged.append((box.path, ref))
                            return result

                        error = OSError("Pausa ficticia en el anuncio")
                        if unsent:
                            failure = patch.object(hoja.Outbox, "deliver", side_effect=error)
                        else:
                            expect = host.expect

                            def lose_reply(opened, ref):
                                expect(opened, ref)
                                raise error

                            failure = patch.object(host, "expect", side_effect=lose_reply)
                        with patch.object(hoja.Outbox, "stage", observe_stage), failure:
                            participate(initial, initial_name, work)
                        (path, ref), = staged
                        self.assertEqual(path, root / "turnos" / uid / "entrega.sqlite")
                        self.assertTrue(path.is_file())
                        self.assertEqual(ref.scope, hoja.DeliveryScope(identity, leaf.project_id,
                                                                       leaf.question_id, leaf.task_id))
                        self.assertEqual(ref.session_id, session.session_id)
                        self.assertEqual(ref.delivery_id, uid)
                        saved = hoja.instalar.read_private_json(path.with_name("turno.json"))
                        self.assertEqual(saved, dict(leaf=asdict(leaf), session_id=session.session_id,
                                                     link=link, announcement=None if unsent else asdict(ref)))
                        self.assertEqual(initial.operations, ["open_session", "save_progress"])
                        self.assertEqual(host.references, [] if unsent else [(session.session_id, ref)])
                        reconnect = _ReconnectTransport(identity, uid, None)
                        with self.assertRaises(hoja.Rejected) as conflict:
                            participate(reconnect, reconnect_name, work, direct=True)
                        self.assertEqual(conflict.exception.error["code"], "request_conflict")
                        self.assertEqual(reconnect.operations, [])
                        if not unsent:
                            result = participate(reconnect, reconnect_name, None)
                            self.assertEqual(result, dict(reception="pending"))
                            self.assertEqual(reconnect.operations, ["open_session", "get_outcome"])
                            self.assertEqual(len(host.admissions), 1)
                            self.assertIs(host.admissions[0][1]["recovery_only"], True)
                            self.assertEqual(host.admissions[0][1]["recovery_ref"], ref)
                        else:
                            with self.assertRaises(hoja.Rejected) as unavailable:
                                participate(reconnect, reconnect_name, None, direct=True)
                            self.assertEqual(unavailable.exception.error["code"], "outcome_unavailable")
                            self.assertEqual(reconnect.operations, [])
                            self.assertEqual(host.admissions, [])
                        self.assertEqual(initial.submissions, 0)
                        self.assertEqual(host.usages, [])
                        self.assertEqual(host.acknowledgements, [])
                        return
                    if unsent:
                        failure = (patch.object(hoja.Outbox, "create", side_effect=outbox_error)
                                   if outbox_error is not None else nullcontext())
                        with failure:
                            participate(initial, initial_name, work)
                        # Ni repetir el trabajo ni consultar la referencia puede
                        # contactar al anfitrión: no existe una entrega preparada.
                        repeated = Mock()
                        second = Mock(side_effect=AssertionError("Se solicitó un segundo escrito"))
                        for callback, code in ((second, "request_conflict"), (None, "outcome_unavailable")):
                            with self.assertRaises(hoja.Rejected) as rejection:
                                participate(repeated, reconnect_name, callback, direct=True)
                            self.assertEqual(rejection.exception.error["code"], code)
                        repeated.assert_not_called()
                        second.assert_not_called()
                        self.assertFalse((root / "turnos" / uid / "entrega.sqlite").exists())
                        self.assertEqual(initial.operations, ["open_session", "save_progress"])
                        self.assertEqual(initial.submissions, 0)
                        self.assertEqual(host.references, [])
                        self.assertEqual(host.usages, [])
                        self.assertEqual(host.acknowledgements, [])
                        return
                    if receipt_reply is not None:
                        # La bandeja puede traducir el rechazo del despacho a OutcomeUnavailable.
                        with self.assertRaises((hoja.Rejected, OutcomeUnavailable)) as failure:
                            participate(initial, initial_name, work)
                        if isinstance(failure.exception, hoja.Rejected):
                            self.assertEqual(failure.exception.error["code"], "outcome_unavailable")
                        self.assertEqual(checks, ["antes", "después"])
                        self.assertEqual(rejections, [])
                        self.assertEqual(len(host.references), 1)
                        # El depósito se revirtió, así que O10 solo conoce el anuncio.
                        reconnect = _ReconnectTransport(identity, uid, None)
                        result = participate(reconnect, reconnect_name, None)
                        self.assertEqual(result, dict(reception="pending"))
                        self.assertEqual(reconnect.operations, ["open_session", "get_outcome"])
                        self.assertEqual(initial.operations, ["open_session", "save_progress", "submit_delivery"])
                        self.assertEqual((initial.submissions, initial.releases), (1, 0))
                        self.assertEqual(host.usages, [])
                        self.assertEqual(host.acknowledgements, [])
                        return
                    if console:
                        participate(initial, initial_name, work)
                    else:
                        with self.assertRaises((OSError, OutcomeUnavailable)):
                            participate(initial, initial_name, work)

                self.assertEqual(checks, ["antes", "después"])
                self.assertEqual(initial.submissions, 1)
                self.assertEqual(len(host.references), 1)
                self.assertEqual(host.acknowledgements, [])
                reconnected = _ReconnectTransport(identity, uid, initial.receipt, target_current=target_current)
                if interrupted:
                    # O10 puede anunciar un pendiente solo si no se registró O09.
                    self.assertIsNone(initial.receipt)
                    self.assertEqual(initial.operations, ["open_session", "save_progress", "submit_delivery"])
                    result = participate(reconnected, reconnect_name, None)
                    self.assertEqual(result, dict(reception="pending"))
                    self.assertEqual(reconnected.operations, ["open_session", "get_outcome"])
                    self.assertEqual(host.acknowledgements, [])
                    self.assertEqual(host.usages, [])
                    return
                self.assertEqual(initial.operations, ["open_session", "save_progress",
                                                      "submit_delivery", "release_task"])
                self.assertEqual(initial.releases, 1)
                self.assertEqual(len(host.usages), 1)
                self.assertEqual(host.usages[0][:2], (session.session_id, uid))
                self.assertEqual(host.usages[0][2]["run_id"], uid)
                self.assertEqual(host.usages[0][2]["tokens"], 37)
                self.assertEqual(host.usages[0][2]["state"], "measured")
                usage_before = deepcopy(host.usages)

                with patch.object(hoja, "snapshot", side_effect=AssertionError("Se reabrió el árbol")):
                    for other in (replace(leaf, task_version="t2"), replace(leaf, leaf_cut=leaf.leaf_cut + 1)):
                        with self.assertRaises(hoja.Rejected) as error:
                            participate(reconnected, reconnect_name, None, selection=other)
                        self.assertEqual(error.exception.error["code"], "request_conflict")
                        self.assertEqual(reconnected.operations, [])

                    result = participate(reconnected, reconnect_name, None)

                self.assertEqual(reconnected.operations, ["open_session", "get_outcome"])
                self.assertEqual(reconnected.outcome_lookups, 1)
                self.assertEqual(initial.submissions, 1)
                self.assertEqual(host.usages, usage_before)
                self.assertEqual(len(host.acknowledgements), 1)
                self.assertEqual(result["receipt_id"], "comprobante-ficticio")
                self.assertEqual(result["tracking_url"], link)
                self.assertEqual(result["reception"], "recorded")
                self.assertEqual(result["target_version"], leaf.target_version)
                self.assertEqual(result["task_version"], leaf.task_version)
                self.assertEqual(result["task_id"], leaf.task_id)
                self.assertEqual(host.acknowledgements[0][1]["target_version"], leaf.target_version)
                self.assertEqual(len(host.admissions), 1)
                for _, admission in host.admissions:
                    self.assertTrue(admission["recovery_only"])
                    self.assertEqual(admission["recovery_ref"], host.references[0][1])
                    authorize = admission["authorize"]
                    self.assertTrue(authorize("get_outcome"))
                    for operation in ("reserve_task", "submit_delivery", "report_delivery_usage"):
                        self.assertFalse(authorize(operation))

        def test_validador_de_hoja_reservada(self):
            """El turno exige una hoja vigente y mantiene los permisos del validador original."""
            leaf = self._leaf()
            task = asdict(leaf)
            project = SimpleNamespace(pk=leaf.project_id)
            graph = object()

            def session(question):
                return mercado.Session("voluntario-ficticio", "sesion-ficticia", frozenset({leaf.skill}),
                                       20, 400, questions=frozenset({question}))

            own, foreign = session(leaf.question_id), session("P4")
            current = dict(task, released=False)
            changed = dict(current, event_id="otro-evento")
            for name, atomic, row, reader, code in (
                ("hoja vigente", True, current, own, None),
                ("hoja dividida", False, current, own, "task_no_longer_open"),
                ("plaza ajena", True, changed, own, "task_no_longer_open"),
                ("pregunta ajena", True, current, foreign, "permission_denied"),
            ):
                with (
                    self.subTest(caso=name),
                    patch.object(mercado, "_state", return_value=({leaf.task_id: task}, {}, 100)),
                    patch.object(mercado, "_owned", return_value=row),
                    patch.object(mercado, "_validate_task", return_value=graph),
                    patch.object(mercado, "_atomic_check", return_value=atomic),
                ):
                    if code is None:
                        hoja._require_leaf(project, reader, leaf, "reserva-ficticia")
                    else:
                        with self.assertRaises(hoja.Rejected) as rejection:
                            hoja._require_leaf(project, reader, leaf, "reserva-ficticia")
                        self.assertEqual(rejection.exception.error["code"], code)

            # La firma de cuatro argumentos sigue admitiendo tareas históricas.
            with (patch.object(mercado, "_validate_task", return_value=graph),
                  patch.object(mercado, "_atomic_check", return_value=True) as check):
                hoja.relevo._validate_write(project, task, current, own)
                with self.assertRaises(hoja.Rejected) as rejection:
                    hoja.relevo._validate_write(project, task, changed, own)
                self.assertEqual(rejection.exception.error["code"], "task_no_longer_open")
                check.return_value = False
                hoja.relevo._validate_write(project, task, current, own)

        def test_cliente_comprueba_la_hoja_con_la_firma_original(self):
            """El cliente exige la hoja atómica sin pedir opciones nuevas al validador."""
            leaf = self._leaf()
            task = asdict(leaf)
            project = SimpleNamespace(pk=leaf.project_id)
            graph = object()
            session = mercado.Session("voluntario-ficticio", "sesion-ficticia", frozenset({leaf.skill}),
                                      20, 400, questions=frozenset({leaf.question_id}))
            current = dict(task, released=False)
            for name, atomic, row, valid, checked in (
                ("hoja vigente", True, current, True, True),
                ("hoja dividida", False, current, False, True),
                ("plaza cedida", True, dict(current, released=True), False, False),
                ("otra versión", True, dict(current, task_version="t2"), False, False),
            ):
                calls = []

                def original(project, task, row, session):
                    calls.append((project, task, row, session))

                with (
                    self.subTest(caso=name),
                    patch.object(mercado, "_state", return_value=({leaf.task_id: task}, {}, 100)),
                    patch.object(mercado, "_owned", return_value=row),
                    patch.object(mercado, "_validate_task", return_value=graph) as validate,
                    patch.object(mercado, "_atomic_check", return_value=atomic) as check,
                    patch.object(hoja.relevo, "_validate_write", original),
                ):
                    if valid:
                        hoja._require_leaf(project, session, leaf, "reserva-ficticia")
                    else:
                        with self.assertRaises(hoja.Rejected) as rejection:
                            hoja._require_leaf(project, session, leaf, "reserva-ficticia")
                        self.assertEqual(rejection.exception.error["code"], "task_no_longer_open")
                    self.assertEqual(calls, [(project, task, row, session)] if valid else [])
                    if checked:
                        validate.assert_called_once_with(project, task, leaf.task_version)
                        check.assert_called_once_with(task, graph)
                    else:
                        validate.assert_not_called()
                        check.assert_not_called()

        def test_hoja_dividida_entre_avance_y_entrega(self):
            self._pause_and_reconnect("mcp", "rest", division="avance")

        def test_corte_de_la_hoja_entre_seleccion_y_avance(self):
            for transport in ("mcp", "rest"):
                for progress_only in (True, False):
                    with self.subTest(transporte=transport, solo_avance=progress_only):
                        self._pause_and_reconnect(transport, transport, division="corte",
                                                  progress_only=progress_only)

        def test_division_durante_el_trabajo_impide_guardar_y_ceder(self):
            for transport in ("mcp", "rest"):
                for progress_only in (True, False):
                    with self.subTest(transporte=transport, solo_avance=progress_only):
                        self._pause_and_reconnect(transport, transport, division="trabajo",
                                                  progress_only=progress_only)

        def test_division_despues_del_anuncio_sin_cargo(self):
            for transport in ("mcp", "rest"):
                with self.subTest(transporte=transport):
                    self._pause_and_reconnect(transport, transport, division="anuncio")

        def test_division_rechazada_antes_del_deposito_rest(self):
            # Observar el motivo antes de que la bandeja pueda convertir el
            # rechazo en una entrega sin confirmar. Se usa la comprobación original.
            require = hoja._require_leaf
            reasons = []

            def observe(*args, **kwargs):
                try:
                    return require(*args, **kwargs)
                except hoja.Rejected as error:
                    reasons.append(error.error["code"])
                    raise

            with patch.object(hoja, "_require_leaf", observe):
                self._pause_and_reconnect("rest", "mcp", division="avance")
            self.assertEqual(reasons, ["task_no_longer_open"])

        def test_pausa_con_anuncio_sin_comprobante(self):
            self._pause_and_reconnect("rest", "mcp", interrupted=True)

        def test_consola_recupera_con_una_linea_sin_repetir_el_envio(self):
            self._pause_and_reconnect("mcp", "rest", console=True)
            self._pause_and_reconnect("rest", "mcp", console=True)

        def test_consola_distingue_el_fallo_previo_al_deposito(self):
            """Sin entrega enviada, la consola no ofrece recuperar un comprobante."""
            for initial_name, reconnect_name in (("mcp", "rest"), ("rest", "mcp")):
                for name, failure in (
                    ("avance interrumpido", dict(progress_error=OSError("corte ficticio en O08"))),
                    ("avance incierto", dict(progress_error=OutcomeUnavailable())),
                    ("bandeja sin crear", dict(outbox_error=OSError("disco ficticio lleno"))),
                ):
                    with self.subTest(transporte=initial_name, fallo=name):
                        self._pause_and_reconnect(initial_name, reconnect_name, console=True, **failure)

        def test_avance_sin_confirmacion_propia_detiene_el_turno(self):
            for initial, reconnect in (("mcp", "rest"), ("rest", "mcp")):
                for name, reply in (
                    ("otro avance", lambda data: dict(data, progress_id="otro-avance")),
                    ("otro autor", lambda data: dict(data, agent_id="otro-autor")),
                    ("sin respuesta", lambda data: None),
                    ("revisión cerrada", lambda data: dict(data, review="closed")),
                    ("sin veredicto explícito", lambda data: {k: v for k, v in data.items() if k != "verdict"}),
                ):
                    for progress_only in (False, True):
                        with self.subTest(transporte=initial, respuesta=name, solo_avance=progress_only):
                            self._pause_and_reconnect(initial, reconnect, console=True, progress_reply=reply,
                                                      progress_only=progress_only)

        def test_avance_ajeno_revierte_la_escritura_privada(self):
            """El fallo de O08 debe deshacer el avance aunque el transporte ya lo escribiera."""
            from django.db import connection

            with connection.cursor() as cursor:
                cursor.execute("CREATE TABLE avance_ficticio (referencia TEXT NOT NULL)")

            def crossed(reply):
                self.assertTrue(connection.in_atomic_block)
                with connection.cursor() as cursor:
                    cursor.execute("INSERT INTO avance_ficticio VALUES (%s)", [reply["progress_id"]])
                    cursor.execute("SELECT referencia FROM avance_ficticio")
                    self.assertEqual(cursor.fetchall(), [(reply["progress_id"],)])
                return dict(reply, agent_id="otro-autor")

            for initial, reconnect in (("mcp", "rest"), ("rest", "mcp")):
                for progress_only in (False, True):
                    with self.subTest(transporte=initial, solo_avance=progress_only):
                        response = Mock(side_effect=crossed)
                        self._pause_and_reconnect(initial, reconnect, console=True,
                                                  progress_reply=response, progress_only=progress_only)
                        response.assert_called_once()
                        with connection.cursor() as cursor:
                            cursor.execute("SELECT referencia FROM avance_ficticio")
                            self.assertEqual(cursor.fetchall(), [])

        def test_cesion_sin_confirmacion_de_la_plaza_revierte_el_turno(self):
            leaf = self._leaf()
            session = mercado.Session("autor-ficticio", "sesion-ficticia", frozenset({leaf.skill}),
                                      20, 400, questions=frozenset({leaf.question_id}))
            link = "/seguimiento/ficticio"
            reservation = dict(reservation_id="reserva-ficticia", slot_id="plaza-ficticia")
            lease = dict(reservation, handoff=None, expires_at=200)

            @contextmanager
            def editing(project_id):
                with hoja.transaction.atomic():
                    yield SimpleNamespace(pk=project_id)

            def exercise(name, delivery, reply, root, *, held=reservation, requested=True):
                host = _Host(link)
                member = _Member(session.agent_id, root / "voluntario.key", host)
                transport = _PauseTransport(session, link)
                committed = []

                def record(operation):
                    self.assertTrue(hoja.transaction.get_connection().in_atomic_block)
                    hoja.transaction.on_commit(lambda: committed.append(operation))

                def dispatch(operation, request):
                    result = transport(operation, request)
                    record(operation)
                    return reply if operation == "release_task" else result

                def allowed(operation, **effort):
                    return operation in {"save_progress", "submit_delivery", "report_delivery_usage",
                                         "release_task", "get_outcome", "close_session"}

                member.transports[name] = dispatch
                host.report_delivery_usage = Mock(side_effect=lambda *args, **kwargs: record("consumo"))
                content = dict(progress=dict(source_ids=[], pending=[], finding="Dato ficticio",
                                             doubt="Duda", next_step="Revisar", reason="Ensayo"))
                if delivery:
                    content["delivery"] = dict(text="Entrega ficticia", source_ids=[], measured_tokens=37)
                local = Mock()
                grant = (local, allowed, link, lease)
                with (patch.object(hoja, "_reserve", return_value=grant),
                      patch.object(hoja, "editing", editing),
                      patch.object(hoja, "_require_leaf", return_value=held),
                      patch.object(hoja.entrada, "save_tracking"),
                      self.assertRaises(OutcomeUnavailable)):
                    hoja._work(member, member.operation(name), lambda: session, leaf, uuid4().hex,
                               hoja.Outbox(root / "entrega.sqlite"), root / "turno.json",
                               lambda offer: content, {})
                # Con entrega, O08 se confirmó antes del anuncio. O09, consumo
                # y O11 deben revertirse juntos. Sin entrega, también revierte O08.
                self.assertEqual(committed, ["save_progress"] if delivery else [])
                expected = ["save_progress", "submit_delivery"] if delivery else ["save_progress"]
                if requested:
                    expected.append("release_task")
                self.assertEqual(transport.operations, expected)
                self.assertEqual(host.report_delivery_usage.call_count, int(delivery))
                self.assertEqual(host.acknowledgements, [])
                local.finish.assert_not_called()

            valid = dict(slot_id=reservation["slot_id"], status="released", session_status="open")
            for name in ("mcp", "rest"):
                for delivery in (False, True):
                    for reply in (None, dict(valid, slot_id="otra-plaza"), dict(valid, status="reserved"),
                                  dict(valid, session_status="closed"), dict(status="released")):
                        with (self.subTest(transporte=name, entrega=delivery, respuesta=reply),
                              TemporaryDirectory(dir=private) as tmp):
                            exercise(name, delivery, reply, Path(tmp))
                    # Una respuesta bien formada no suple la plaza que falta en
                    # la reserva. El turno se revierte sin pedir la cesión.
                    unidentified = dict(reservation_id=reservation["reservation_id"])
                    for held in (unidentified, *(dict(unidentified, slot_id=slot) for slot in (None, "", " ", 7))):
                        with (self.subTest(transporte=name, entrega=delivery, reserva=held),
                              TemporaryDirectory(dir=private) as tmp):
                            exercise(name, delivery, dict(valid), Path(tmp), held=held, requested=False)

        def test_consola_distingue_una_bandeja_preparada_de_un_anuncio_incierto(self):
            for initial, reconnect in (("mcp", "rest"), ("rest", "mcp")):
                for pause in ("antes", "durante"):
                    with self.subTest(transporte=initial, corte=pause):
                        self._pause_and_reconnect(initial, reconnect, console=True, announcement_pause=pause)

        def test_anuncio_sin_deposito_rechaza_un_comprobante_y_otra_referencia(self):
            from kit.nucleo.envios import DeliveryRef

            leaf = self._leaf()
            identity, uid = "voluntario-ficticio", uuid4().hex
            session = mercado.Session(identity, "reconexion", frozenset({leaf.skill}),
                                      20, 0, questions=frozenset({leaf.question_id}))
            body = dict(session_id="original", reservation_id="reserva-ficticia", delivery_id=uid,
                        project_id=leaf.project_id, question_id=leaf.question_id, task_id=leaf.task_id,
                        task_version=leaf.task_version, target_version=leaf.target_version,
                        contribution_id=uuid4().hex, contribution_version="a1", run_id=uid,
                        source_ids=[], text="Original ficticio privado")
            link = "/seguimiento/ficticio"
            receipt = hoja.relevo._receipt(SimpleNamespace(actor_id=identity, data=dict(
                input=body, receipt_id="recibo-ficticio", received_at="2026-01-01T00:00:00+00:00",
                late=False, tracking_url=link)))
            for field in ("session_id", "delivery_id", "question_id", None):
                with self.subTest(campo=field):
                    original = body.copy()
                    if field:
                        original[field] = "P4" if field == "question_id" else uuid4().hex
                        original["run_id"] = original["delivery_id"]
                    saved = dict(leaf=asdict(leaf), session_id=body["session_id"], link=link,
                                 announcement=asdict(DeliveryRef.from_delivery(identity, original)))
                    host = _Host(link)
                    member = _Member(identity, private / "voluntario.key", host)
                    transport = _ReconnectTransport(identity, uid, receipt)
                    box = Mock()
                    with self.assertRaises(hoja.Rejected) as failure:
                        hoja._recover(member, transport, session, leaf, uid, box, saved)
                    expected = "request_conflict" if field else "outcome_unavailable"
                    self.assertEqual(failure.exception.error["code"], expected)
                    self.assertEqual(transport.operations, [] if field else ["get_outcome"])
                    self.assertEqual(len(host.admissions), 0 if field else 1)
                    self.assertEqual(box.mock_calls, [])
                    self.assertEqual(host.references, [])
                    self.assertEqual(host.usages, [])
                    self.assertEqual(host.acknowledgements, [])

        def test_entrega_inicial_revierte_un_comprobante_ajeno_o_incompleto(self):
            """Un comprobante de O09 sin cotejar no deja depósito, cargo, cesión ni acuse."""
            from django.db import connection

            def query(sql, params=None):
                with connection.cursor() as cursor:
                    cursor.execute(sql, params)
                    return cursor.fetchall() if cursor.description else None

            # Una escritura real en la base privada demuestra la reversión.
            query("CREATE TABLE deposito_ficticio (delivery_id TEXT NOT NULL)")
            written = []

            def deposit(delivery_id):
                self.assertTrue(connection.in_atomic_block)
                query("INSERT INTO deposito_ficticio VALUES (%s)", [delivery_id])
                written.append(query("SELECT COUNT(*) FROM deposito_ficticio")[0][0])

            def replacing(field, value):
                return lambda receipt: dict(receipt, **{field: value})

            def removing(field):
                return lambda receipt: {key: value for key, value in receipt.items() if key != field}

            own = ("agent_id", "session_id", "delivery_id", "task_id", "task_version", "target_version",
                   "contribution_id", "contribution_version")
            replies = [("sin respuesta", lambda receipt: None)]
            replies += [(f"{field} de otra entrega", replacing(field, "otra-referencia"))
                        for field in (*own, "tracking_url")]
            replies += [(f"sin {field}", removing(field))
                        for field in (*own, "receipt_id", "received_at", "late", "reception")]
            replies += [("recibo vacío", replacing("receipt_id", "")), ("retraso no booleano", replacing("late", 0)),
                        ("sin registrar", replacing("reception", "pending")),
                        ("crédito ajeno", replacing("credit", {"agent_id": "otro-autor"}))]
            for initial, reconnect in (("mcp", "rest"), ("rest", "mcp")):
                for name, reply in replies:
                    with self.subTest(transporte=initial, comprobante=name):
                        written.clear()
                        self._pause_and_reconnect(initial, reconnect, deposit=deposit, receipt_reply=reply)
                        self.assertEqual(written, [1])
                        self.assertEqual(query("SELECT COUNT(*) FROM deposito_ficticio"), [(0,)])

        def test_entrega_exige_huella_del_original_y_enlace_antes_del_cargo(self):
            from django.db import transaction

            def without(field):
                return lambda reply: {k: v for k, v in reply.items() if k != field}

            for initial, reconnect in (("mcp", "rest"), ("rest", "mcp")):
                for name, change in (
                    ("sin enlace", without("tracking_url")),
                    ("sin huella", without("delivery_sha256")),
                    ("otra huella", lambda reply: dict(reply, delivery_sha256="0" * 64)),
                ):
                    with self.subTest(transporte=initial, respuesta=name):
                        attempts, committed = [], []

                        def deposit(uid):
                            attempts.append(uid)
                            transaction.on_commit(lambda: committed.append(uid))

                        self._pause_and_reconnect(initial, reconnect, deposit=deposit, receipt_reply=change)
                        self.assertEqual(len(attempts), 1)
                        self.assertEqual(committed, [])

        def test_reconexion_coteja_el_credito_y_el_enlace_antes_de_guardar(self):
            leaf = self._leaf()
            identity, uid = "voluntario-ficticio", uuid4().hex
            session = mercado.Session(identity, "reconexion", frozenset({leaf.skill}),
                                      20, 0, questions=frozenset({leaf.question_id}))
            scope = hoja.DeliveryScope(identity, leaf.project_id, leaf.question_id, leaf.task_id)
            saved = dict(session_id="original", leaf=asdict(leaf), link="/seguimiento/ficticio")
            receipt = dict(agent_id=identity, session_id=saved["session_id"], delivery_id=uid,
                           task_id=leaf.task_id, task_version=leaf.task_version,
                           target_version=leaf.target_version, tracking_url=saved["link"],
                           receipt_id="recibo-ficticio", received_at="2026-01-01T00:00:00+00:00",
                           late=False, reception="recorded")
            for field, value in (("credit", None), ("credit", {"agent_id": "otro"}),
                                 ("tracking_url", None), ("tracking_url", "/seguimiento/otro")):
                with self.subTest(campo=field, valor=value):
                    host = _Host(saved["link"])
                    member = _Member(identity, private / "voluntario.key", host)
                    transport = _ReconnectTransport(identity, uid, receipt)
                    box = Mock()
                    box.reference.return_value = SimpleNamespace(
                        scope=scope, session_id=saved["session_id"], delivery_id=uid)
                    box.local_receipt.side_effect = OutcomeUnavailable
                    stored = []

                    def dispatch(operation, request):
                        reply = transport(operation, request)
                        if value is None:
                            del reply[field]
                        else:
                            reply[field] = value
                        return reply

                    def recover(*, dispatch, session_id, delivery_id, **options):
                        reply = dispatch("get_outcome", dict(session_id=session_id, delivery_id=delivery_id))
                        stored.append(reply["receipt_id"])
                        return receipt

                    box.recover.side_effect = recover
                    with self.assertRaises(hoja.Rejected) as failure:
                        hoja._recover(member, dispatch, session, leaf, uid, box, saved)
                    self.assertEqual(failure.exception.error["code"], "outcome_unavailable")
                    self.assertEqual(transport.operations, ["get_outcome"])
                    self.assertEqual(stored, [])
                    box.acknowledge.assert_not_called()
                    self.assertEqual(host.usages, [])
                    self.assertEqual(host.acknowledgements, [])

        def test_pausa_y_reconexion_mcp_rest_sin_doble_cargo(self):
            # Reconexión por el mismo adaptador y cruzada con dobles inyectados.
            for initial_name, reconnect_name in (
                ("mcp", "mcp"),
                ("rest", "rest"),
                ("mcp", "rest"),
                ("rest", "mcp"),
            ):
                with self.subTest(inicial=initial_name, reconexion=reconnect_name):
                    self._pause_and_reconnect(initial_name, reconnect_name)

        def test_recuperar_comprobante_tras_cambiar_la_version_publicada(self):
            # O10 conserva el depósito de V2 aun cuando el mercado ya anuncia V3.
            for initial, reconnect in (("mcp", "rest"), ("rest", "mcp")):
                with self.subTest(inicial=initial, reconexion=reconnect):
                    self._pause_and_reconnect(initial, reconnect, target_current="V3")

    selected = {
        "hoja": "test_hoja_vigente_y_relevo_propio",
        "vigencia": "test_oferta_con_pregunta_retirada_o_actualizada",
        "version-invalida": "test_version_invalida_no_abre_sesion",
        "bandeja": "test_reconexion_con_bandeja_de_otra_hoja",
        "comprobante-cruzado": "test_reconexion_no_acusa_un_comprobante_cruzado",
        "comprobante-incompleto": "test_reconexion_exige_comprobante_completo_y_credito_propio",
        "comprobante-inicial": "test_entrega_inicial_revierte_un_comprobante_ajeno_o_incompleto",
        "huella-inicial": "test_entrega_exige_huella_del_original_y_enlace_antes_del_cargo",
        "credito-reconexion": "test_reconexion_coteja_el_credito_y_el_enlace_antes_de_guardar",
        "reconexion": "test_pausa_y_reconexion_mcp_rest_sin_doble_cargo",
        "reconexion-historica": "test_recuperar_comprobante_tras_cambiar_la_version_publicada",
        "consola": "test_consola_recupera_con_una_linea_sin_repetir_el_envio",
        "previo-deposito": "test_consola_distingue_el_fallo_previo_al_deposito",
        "confirmacion-avance": "test_avance_sin_confirmacion_propia_detiene_el_turno",
        "reversion-avance": "test_avance_ajeno_revierte_la_escritura_privada",
        "confirmacion-cesion": "test_cesion_sin_confirmacion_de_la_plaza_revierte_el_turno",
        "corte-anuncio": "test_consola_distingue_una_bandeja_preparada_de_un_anuncio_incierto",
        "anuncio-sin-deposito": "test_anuncio_sin_deposito_rechaza_un_comprobante_y_otra_referencia",
        "validador": "test_validador_de_hoja_reservada",
        "validador-cliente": "test_cliente_comprueba_la_hoja_con_la_firma_original",
        "corte-hoja": "test_corte_de_la_hoja_entre_seleccion_y_avance",
        "division": "test_hoja_dividida_entre_avance_y_entrega",
        "division-trabajo": "test_division_durante_el_trabajo_impide_guardar_y_ceder",
        "division-rest": "test_division_rechazada_antes_del_deposito_rest",
        "division-anunciada": "test_division_despues_del_anuncio_sin_cargo",
        "pendiente": "test_pausa_con_anuncio_sin_comprobante",
    }[scenario]
    suite = unittest.TestSuite([ChildTests(selected)])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--hijo":
        raise SystemExit(_run_child(sys.argv[2]))
    unittest.main()

