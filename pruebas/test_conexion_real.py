"""P08 · Ejecutor privado. El enlace Django se prueba con SQLite en un hijo aislado."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event
from time import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from servidor.agentes import conexion_real as real

PID = "a" * 32
RAIZ = Path(__file__).resolve().parents[1]
IDS = {"Atlas": "1" * 64, "Nara": "2" * 64}
SECRETO = "clave-ficticia-123"
# Lo único que hereda el subproceso. Ninguna de estas variables lleva claves.
ENTORNO_PERMITIDO = ("PATH", "PYTHONPATH", "LANG", "LC_ALL")


class Enlace:
    def __init__(self, agent_id):
        self.agent_id = agent_id
        self.latidos = 0
        self.cerrado = False
        self.fallo = None

    def ficha(self):
        if self.fallo:
            raise self.fallo
        return dict(agent_id=self.agent_id)

    def latido(self):
        self.latidos += 1
        return self.ficha()

    def cerrar(self):
        self.cerrado = True


class Portal:
    """Doble del portal. Registra cada operación sin ejecutar ningún envío."""

    def __init__(self):
        self.project_id = PID
        self.grant = None
        self.saldo = dict(ready=True, reason="")
        self.admite = True
        self.registros = []
        self.cards = []
        self.pasos = []
        self.resultado = dict(state="proposed", reason="")
        self.durante = None
        self.acceso = True
        self.hilos = 0

    def autorizar(self):
        self.grant = dict(project_id=PID, event_id="raiz", execution_id="b" * 32)

    def titular(self):
        if not self.acceso:
            raise PermissionError("dato privado")
        return "raiz"

    def registrar(self, links):
        if not self.admite:
            raise PermissionError("dato privado")
        self.registros.append(sorted(links))
        self.cards = [dict(name=name, model=real.perfiles()[name], agent_id=link.agent_id,
                           expires_at=int(time()) + 60) for name, link in links.items()]

    def presencia(self):
        return self.cards

    def permiso(self, event_id):
        return self.grant if event_id == "raiz" else None

    def fondo(self):
        return self.saldo

    def paso(self, transporte):
        self.pasos.append(transporte)
        if self.durante:
            self.durante()
        return self.resultado

    def cerrar_hilo(self):
        self.hilos += 1


def doble(peticion):
    raise AssertionError("El ejecutor no debe invocar el transporte directamente")


doble.ficticio = True
doble.produccion = False


class ConexionRealTests(unittest.TestCase):
    def setUp(self):
        # La restricción se mantiene en todas las pruebas. Ninguna la retira.
        entorno = patch.dict(os.environ, LA_HORDA_SOLO_FICTICIOS="1")
        entorno.start()
        self.addCleanup(entorno.stop)
        self.portal = Portal()
        self.links = {name: Enlace(uid) for name, uid in IDS.items()}
        self.trabajador = real.Trabajador(self.links, self.portal, transporte=doble)

    def test_espera_permiso_y_se_detiene_al_perderlo(self):
        self.assertEqual(self.trabajador.paso()["state"], "waiting")
        self.assertEqual(self.portal.pasos, [])
        self.portal.autorizar()
        self.assertEqual(self.trabajador.paso()["state"], "proposed")
        self.assertEqual(self.portal.pasos, [doble])
        self.portal.grant = None
        self.assertEqual(self.trabajador.paso()["state"], "waiting")
        self.assertEqual(len(self.portal.pasos), 1)

    def test_permiso_ajeno_o_inactivo_no_autoriza(self):
        for cambio in (dict(project_id="c" * 32), dict(event_id="otra"), dict(active=False)):
            with self.subTest(cambio=cambio):
                self.portal.autorizar()
                self.portal.grant.update(cambio)
                self.assertEqual(self.trabajador.paso()["state"], "waiting")
        self.assertEqual(self.portal.pasos, [])

    def test_perdida_del_permiso_durante_el_turno(self):
        self.portal.autorizar()

        def revocar():
            self.portal.grant = None
            raise PermissionError("dato privado")

        self.portal.durante = revocar
        resultado = self.trabajador.paso()
        self.assertEqual(resultado["state"], "waiting")
        self.assertNotIn("privado", resultado["reason"])
        self.trabajador.paso()
        self.assertEqual(len(self.portal.pasos), 1)

    def test_estados_independientes(self):
        self.portal.autorizar()
        self.portal.saldo = dict(ready=False, reason="unverified_rate")
        self.assertEqual(self.trabajador.paso(),
                         dict(state="blocked", reason=real.MOTIVOS["unverified_rate"]))
        listos = {clave: estado["ready"] for clave, estado in self.trabajador.estados.items()}
        self.assertEqual(listos, dict(identidades=True, presencia=True, transporte=True,
                                      fondo=False, permiso=True))
        self.assertEqual(self.portal.pasos, [])

    def test_presencia_sin_fondo_ni_transporte(self):
        trabajador = real.Trabajador(self.links, self.portal)
        self.portal.saldo = dict(ready=False, reason="fund_not_configured")
        trabajador.paso()
        self.assertEqual(self.portal.registros, [["Atlas", "Nara"]])
        self.assertTrue(trabajador.estados["presencia"]["ready"])
        self.assertFalse(trabajador.estados["transporte"]["ready"])

    def test_portal_que_no_admite_presencia_bloquea_y_se_reintenta(self):
        self.portal.autorizar()
        self.portal.admite = False
        self.assertEqual(self.trabajador.paso()["state"], "blocked")
        self.assertFalse(self.trabajador.estados["presencia"]["ready"])
        self.portal.admite = True
        self.assertEqual(self.trabajador.paso()["state"], "proposed")

    def test_produccion_bloqueada_en_modo_ficticio(self):
        self.portal.autorizar()
        trabajador = real.Trabajador(self.links, self.portal)
        esperado = dict(state="blocked", reason="Modo solo ficticios")
        self.assertEqual(trabajador.paso(), esperado)
        # La marca del entorno prevalece aunque otro módulo se declare disponible.
        with patch.object(real.nan_fundadores, "estado_produccion",
                          return_value=dict(ready=True, reason="")):
            self.assertEqual(trabajador.paso(), esperado)
        # Tampoco se admite el transporte de producción por inyección.
        trabajador = real.Trabajador(self.links, self.portal,
                                     transporte=real.nan_fundadores.transporte_produccion)
        self.assertEqual(trabajador.paso()["state"], "blocked")
        self.assertEqual(self.portal.pasos, [])

    def test_motivos_recibidos_no_llegan_a_la_salida(self):
        self.portal.autorizar()
        vueltas = []
        salida = StringIO()

        def avanzar(_):
            vueltas.append(1)
            self.portal.saldo = dict(ready=True, reason="")
            self.portal.resultado = dict(state="blocked", reason="Fallo con " + SECRETO)

        self.portal.saldo = dict(ready=False, reason=SECRETO)
        with redirect_stdout(salida), redirect_stderr(salida):
            real._mostrar_estados(real.estados(self.portal, IDS, "raiz", transporte=doble))
            real.atender(self.trabajador, lambda: len(vueltas) == 2, dormir=avanzar)
        self.assertEqual(len(self.portal.pasos), 1)
        self.assertNotIn(SECRETO, salida.getvalue())
        self.assertIn("Límites · Límites no disponibles", salida.getvalue())
        self.assertNotIn("fondo", real.__doc__.lower())
        self.assertIn(real.MOTIVO_RESERVADO, salida.getvalue())
        self.assertNotIn(SECRETO, repr(self.trabajador.estados))

    def test_motivos_conocidos_tienen_texto_publico(self):
        for codigo, texto in real.MOTIVOS.items():
            with self.subTest(codigo=codigo):
                estado = real._consultar(lambda: dict(ready=False, reason=codigo), "Fondo no disponible")
                self.assertEqual(estado, dict(ready=False, reason=texto))
        for recibido in (SECRETO, "unverified_rate " + SECRETO, "", None, [SECRETO]):
            with self.subTest(recibido=type(recibido).__name__):
                estado = real._consultar(lambda: dict(ready=False, reason=recibido), "Fondo no disponible")
                self.assertEqual(estado, dict(ready=False, reason="Fondo no disponible"))

    def test_transporte_inyectado_exige_marca_ficticia(self):
        def sin_marca(peticion):
            raise AssertionError

        def produccion(peticion):
            raise AssertionError

        produccion.ficticio = produccion.produccion = True
        for transporte in (sin_marca, produccion):
            with self.subTest(transporte=transporte.__name__):
                self.assertFalse(real.estado_transporte(transporte)["ready"])
        self.assertTrue(real.estado_transporte(doble)["ready"])

    def test_presencia_exige_identidad_modelo_y_vigencia(self):
        self.portal.registrar(self.links)
        base = self.portal.cards
        self.assertTrue(real.estado_presencia(base, IDS, now=int(time()))["ready"])
        for cambio in (dict(agent_id="3" * 64), dict(model="otro"), dict(expires_at=1),
                       dict(expires_at=True), dict(name="Nara")):
            with self.subTest(cambio=cambio):
                cards = [dict(base[0], **cambio), base[1]]
                self.assertFalse(real.estado_presencia(cards, IDS, now=int(time()))["ready"])
        for cards in (None, [], base[:1], base + base[:1]):
            self.assertFalse(real.estado_presencia(cards, IDS, now=int(time()))["ready"])

    def test_latido_por_intervalo(self):
        with patch.object(real, "monotonic", return_value=100.0) as reloj:
            self.trabajador.paso()
            self.trabajador.paso()
            self.assertEqual(len(self.portal.registros), 1)
            reloj.return_value += real.LATIDO_SEGUNDOS
            self.trabajador.paso()
        self.assertEqual(len(self.portal.registros), 2)
        self.assertEqual([link.latidos for link in self.links.values()], [2, 2])

    def test_latido_durante_un_turno_largo(self):
        self.portal.autorizar()
        renovado = Event()
        registrar = self.portal.registrar

        def observar(links):
            registrar(links)
            if self.portal.pasos:
                renovado.set()

        self.portal.registrar = observar
        self.portal.durante = lambda: self.assertTrue(renovado.wait(5))
        self.trabajador.intervalo = 0.01
        self.assertEqual(self.trabajador.paso()["state"], "proposed")
        self.assertEqual(self.portal.hilos, 1)

    def test_fallo_incierto_no_se_repite(self):
        self.portal.autorizar()

        def fallar():
            raise real.nan_fundadores.ResultadoIncierto("Plazo vencido")

        self.portal.durante = fallar
        with redirect_stdout(StringIO()), self.assertRaises(real.nan_fundadores.ResultadoIncierto):
            real.atender(self.trabajador, lambda: False, dormir=lambda _: None)
        self.assertEqual(len(self.portal.pasos), 1)

    def test_resultado_de_turno_invalido(self):
        self.portal.autorizar()
        for resultado in (None, {}, dict(state="otro", reason=""), dict(state="idle", reason=None),
                          dict(state="idle", reason="", extra=1)):
            with self.subTest(resultado=resultado):
                self.portal.resultado = resultado
                with self.assertRaises(real.Impedimento):
                    self.trabajador.paso()

    def test_perdida_de_contacto_o_acceso(self):
        self.links["Nara"].fallo = ConnectionError("dato privado")
        with self.assertRaises(real.Impedimento) as contexto:
            self.trabajador.paso()
        self.assertNotIn("privado", str(contexto.exception))
        self.links["Nara"].fallo = None
        self.portal.acceso = False
        with self.assertRaises(real.Impedimento):
            self.trabajador.paso()
        self.assertEqual(self.portal.registros, [])

    def test_cierre_retira_presencia(self):
        self.trabajador.paso()
        self.trabajador.cerrar()
        self.trabajador.cerrar()
        self.assertEqual(self.portal.registros, [["Atlas", "Nara"], []])
        self.assertTrue(all(link.cerrado for link in self.links.values()))
        with self.assertRaises(real.Impedimento):
            self.trabajador.paso()

    def test_atender_muestra_cambios_y_atiende_la_parada(self):
        vueltas = []
        salida = StringIO()
        with redirect_stdout(salida):
            real.atender(self.trabajador, lambda: len(vueltas) == 3, dormir=vueltas.append)
        self.assertEqual(vueltas, [4, 4, 4])
        self.assertEqual(salida.getvalue().count("Permiso ·"), 1)
        self.assertEqual(salida.getvalue().count("En espera"), 1)
        for uid in IDS.values():
            self.assertNotIn(uid, salida.getvalue())

    def test_comprobacion_sin_registro_ni_envio(self):
        self.portal.autorizar()
        with tempfile.TemporaryDirectory() as temporal:
            base = Path(temporal).resolve()
            ausente = base / "ausente"
            identidades, actuales = real.comprobar(ausente, user=None, servicios=self.portal)
            self.assertEqual(identidades, {})
            self.assertFalse(actuales["identidades"]["ready"])
            self.assertFalse(ausente.exists())
            with (patch.object(real, "_huellas_previas", return_value=IDS),
                  patch.object(real, "_identificar", return_value=IDS) as identificar):
                identidades, actuales = real.comprobar(base, user=None, servicios=self.portal)
            identificar.assert_called_once_with(base, IDS, crear=False)
        self.assertEqual(identidades, IDS)
        self.assertTrue(actuales["identidades"]["ready"])
        self.assertFalse(actuales["transporte"]["ready"])
        self.assertEqual((self.portal.registros, self.portal.pasos), ([], []))

    def test_un_solo_proceso_por_directorio(self):
        with tempfile.TemporaryDirectory() as temporal:
            with real._exclusivo(temporal):
                with self.assertRaises(real.Impedimento), real._exclusivo(temporal):
                    self.fail("No debe admitir dos ejecutores")
            with real._exclusivo(temporal):
                pass

    def test_identidades_fuera_del_proyecto(self):
        with self.assertRaises(real.Impedimento):
            real._directorio(RAIZ / "privado")

    def test_conectar_no_trabaja_y_cierra(self):
        def emparejar(directory, identidades, user, links):
            links.update(self.links)

        with tempfile.TemporaryDirectory() as temporal:
            with (patch.object(real, "_huellas_previas", return_value={}),
                  patch.object(real, "_identificar", return_value=IDS),
                  patch.object(real, "_emparejar", side_effect=emparejar)):
                self.portal.autorizar()
                with real.conectado(Path(temporal).resolve(), user=None, servicios=self.portal) as trabajador:
                    self.assertEqual(set(trabajador.links), set(IDS))
                    self.assertEqual(self.portal.pasos, [])
        self.assertTrue(all(link.cerrado for link in self.links.values()))

    def test_argumentos_no_repiten_claves(self):
        secreto = "clave-ficticia-123"
        for argv in (["--clave", secreto], ["--proyecto", PID, "--directorio", "x", secreto]):
            with self.subTest(argv=len(argv)):
                salida = StringIO()
                with redirect_stderr(salida), redirect_stdout(salida), self.assertRaises(SystemExit) as fin:
                    real.main(argv)
                self.assertEqual(fin.exception.code, 2)
                self.assertNotIn(secreto, salida.getvalue())

    def test_main_no_expone_el_detalle_de_un_fallo(self):
        argv = ["--proyecto", PID, "--directorio", "/ruta/ficticia"]
        salida = StringIO()
        with (redirect_stderr(salida), redirect_stdout(salida),
              patch.object(real.sys, "stdin", SimpleNamespace(isatty=lambda: True)),
              patch.object(real, "_ejecutar", side_effect=RuntimeError("clave-ficticia-123"))):
            self.assertEqual(real.main(argv), 1)
        self.assertNotIn("clave-ficticia-123", salida.getvalue())

    def test_main_exige_proyecto_y_terminal(self):
        for proyecto, terminal in (("clave-ficticia-123", True), (PID, False)):
            with self.subTest(terminal=terminal):
                salida = StringIO()
                with (redirect_stderr(salida), patch.object(real, "_ejecutar") as ejecutar,
                      patch.object(real.sys, "stdin", SimpleNamespace(isatty=lambda: terminal))):
                    self.assertEqual(real.main(["--proyecto", proyecto, "--directorio", "x"]), 1)
                ejecutar.assert_not_called()
                self.assertNotIn("clave-ficticia-123", salida.getvalue())

    def test_presencia_real_por_proyecto_en_el_libro(self):
        with tempfile.TemporaryDirectory() as carpeta:
            env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL") if k in os.environ}
            env.update(HOME=carpeta, TMPDIR=carpeta, LA_HORDA_SOLO_FICTICIOS="1")
            hijo = subprocess.run(
                [sys.executable, "-B", "-c", "from pruebas.test_conexion_real import _enlace; _enlace()"],
                cwd=RAIZ, env=env, capture_output=True, text=True, timeout=90)
            self.assertEqual(hijo.returncode, 0, hijo.stderr[-3500:])

    def test_importar_no_abre_conexiones(self):
        codigo = ("import os\n"
                  "import socket\n"
                  "assert 'CLAVE_FICTICIA' not in os.environ, 'entorno heredado'\n"
                  "assert os.environ['LA_HORDA_SOLO_FICTICIOS'] == '1'\n"
                  "def impedir(*args, **kwargs):\n"
                  "    raise AssertionError('conexión al importar')\n"
                  "socket.socket.connect = impedir\n"
                  "socket.create_connection = impedir\n"
                  "import servidor.agentes.conexion_real\n")
        with patch.dict(os.environ, CLAVE_FICTICIA=SECRETO):
            entorno = {k: os.environ[k] for k in ENTORNO_PERMITIDO if k in os.environ}
            entorno["LA_HORDA_SOLO_FICTICIOS"] = "1"
            hijo = subprocess.run([sys.executable, "-c", codigo], cwd=RAIZ, env=entorno,
                                  capture_output=True, text=True, timeout=30)
        self.assertEqual(hijo.returncode, 0, hijo.stderr)


def _enlace():
    """Solo datos ficticios, con las conexiones del kit y el libro persistido."""
    import socket

    import django
    from django.conf import settings
    from django.core.management import call_command
    from django.db import connections

    if os.environ.get("LA_HORDA_SOLO_FICTICIOS") != "1" or settings.configured:
        raise AssertionError("El hijo exige un entorno ficticio privado")
    with tempfile.TemporaryDirectory() as tmp, patch.object(socket.socket, "connect", side_effect=AssertionError("red")):
        settings.configure(
            INSTALLED_APPS=["django.contrib.contenttypes", "django.contrib.auth", "servidor.administracion",
                            "servidor.telemetria", "servidor.investigacion", "servidor.agentes"],
            DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": str(Path(tmp) / "privada.sqlite")}},
            CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
            SECRET_KEY="ficticia-solo-para-este-hijo", USE_TZ=True)
        django.setup()
        try:
            call_command("migrate", verbosity=0, interactive=False)
            _comprobar_enlace(unittest.TestCase(), Path(tmp))
        finally:
            connections.close_all()


def _comprobar_enlace(case, carpeta):
    from hashlib import sha256
    from uuid import uuid4

    from django.contrib.auth import get_user_model
    from django.core.cache import cache
    from kit import cliente
    from servidor.administracion import activacion_real as portal
    from servidor.administracion.proyectos import activate
    from servidor.agentes import catalogo, fundadores
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    titular, otro = [get_user_model().objects.create(username=name, is_active=True, is_superuser=True)
                     for name in ("titular-ficticio", "otro-ficticio")]
    primero, segundo = [activate(user=titular, question=f"¿Qué ficha de ensayo es {n}?", attempt=uuid4())
                        for n in (1, 2)]
    ids = {n: sha256(n.encode()).hexdigest() for n in catalogo.FOUNDERS}
    ids.update(real._identificar(carpeta, {}, crear=True))
    now = int(time())
    # Una ficha anterior en caché no puede simular un latido ni revivir tras el cierre.
    portal.registrar_presencia([dict(name=n, model=m, agent_id=ids[n], expires_at=now + 240)
                                for n, m in real.perfiles().items()], identidades=ids, now=now)
    for proyecto in (primero, segundo):
        fundadores.connect(user=titular, project_id=proyecto.pk, identities=ids,
                           daily_tokens=10_000, individual={uid: 4000 for uid in ids.values()},
                           period_start=now - 60, period_end=now + 3600, included_micros=0, included_only=True,
                           rates={}, reason="Prueba sin saldo ni tarifas")
    servicio = real._servicios(primero.pk, titular)
    caso_ajeno = real._servicios(primero.pk, otro)
    segundo_servicio = real._servicios(segundo.pk, titular)
    case.assertEqual(servicio.presencia(), [])
    movimientos = list(timeline(primero.pk).values_list("sequence", "kind"))
    with real.conectado(carpeta, user=titular, servicios=servicio) as trabajador:
        case.assertEqual(trabajador.paso()["state"], "waiting")
        case.assertTrue(trabajador.estados["presencia"]["ready"])
        case.assertFalse(trabajador.estados["fondo"]["ready"])
        case.assertFalse(trabajador.estados["permiso"]["ready"])
        case.assertFalse(trabajador.estados["transporte"]["ready"])
        fichas = servicio.presencia()
        case.assertEqual({c["name"]: c["agent_id"] for c in fichas}, {n: ids[n] for n in real.perfiles()})
        case.assertEqual({c["name"]: c["model"] for c in fichas}, real.perfiles())
        case.assertTrue(all(set(c) == {"name", "model", "agent_id", "expires_at"} for c in fichas))
        case.assertEqual(segundo_servicio.presencia(), [])
        case.assertFalse(any(c["online"] for c in fundadores.profiles(user=titular, real=False)))
        with case.assertRaises(PermissionError):
            caso_ajeno.registrar({})
        with case.assertRaises(PermissionError):
            servicio.registrar(dict(Atlas=trabajador.links["Nara"], Nara=trabajador.links["Atlas"]))
        case.assertEqual(servicio.presencia(), fichas)
        ultimo = FounderEvent.objects.filter(kind="project_presence").latest("sequence")
        for card in fichas:
            contacto = ultimo.data["profiles"][card["name"]]["last_seen"]
            limite = int((cliente.contact_time(contacto) + cliente.MAX_SILENCE).timestamp())
            case.assertEqual(card["expires_at"], limite + 1)
        cierre = max(c["expires_at"] for c in fichas)
        case.assertEqual(portal.presencia(primero.pk, user=titular, now=cierre), [])
        cache.clear()
        case.assertEqual(servicio.presencia(), fichas)
        segundo_servicio.registrar(trabajador.links)
        case.assertEqual(segundo_servicio.presencia(), fichas)
    case.assertEqual(servicio.presencia(), [])
    case.assertEqual(segundo_servicio.presencia(), fichas)
    segundo_servicio.registrar({})
    case.assertEqual(segundo_servicio.presencia(), [])

    # Latido tras reconectar el mismo directorio. El reloj es común al kit y al libro.
    instante = int(time())
    with (patch.object(real, "time", side_effect=lambda: instante),
          patch.object(fundadores, "time", side_effect=lambda: instante),
          patch.object(portal.time, "time", side_effect=lambda: instante),
          real.conectado(carpeta, user=titular, servicios=servicio) as trabajador):
        case.assertTrue(trabajador._latir())
        primera = servicio.presencia()
        case.assertEqual(len(primera), 2)
        instante += real.LATIDO_SEGUNDOS
        case.assertTrue(trabajador._latir())
        case.assertEqual(servicio.presencia(),
                         [dict(c, expires_at=c["expires_at"] + real.LATIDO_SEGUNDOS) for c in primera])
        # El hilo renueva con una copia del usuario. Un cambio de acceso impide escribir.
        antes = FounderEvent.objects.count()
        get_user_model().objects.filter(pk=titular.pk).update(is_active=False)
        try:
            case.assertFalse(trabajador._latir())
            case.assertEqual(FounderEvent.objects.count(), antes)
        finally:
            get_user_model().objects.filter(pk=titular.pk).update(is_active=True)
        case.assertTrue(trabajador._latir())
    case.assertEqual(portal.presencia(primero.pk, user=titular, now=instante), [])
    case.assertEqual(list(timeline(primero.pk).values_list("sequence", "kind")), movimientos)
    case.assertEqual(set(FounderEvent.objects.values_list("kind", flat=True)),
                     {"connect", "project_profiles", "project_presence"})


if __name__ == "__main__":
    unittest.main()
