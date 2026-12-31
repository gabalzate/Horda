"""F03 · Alta del fondo real con referencias ficticias.

Las pruebas con base se ejecutan en otro proceso para no configurar Django en
el resto de la batería. Usan la configuración aislada de test_portal_investigacion
en un directorio temporal, sin ajustes externos ni del piloto.
El libro del fondo es el auténtico y su fila inicial procede de las migraciones.
En los casos unitarios, el proyecto, su bloqueo y su titular son dobles. Los
que reservan con presupuesto_real.reservar conservan auténticos el libro, el
intento y el contraste del turno con el permiso, la presencia y el corte. Son
dobles las respuestas de activacion_real, el estado del proyecto y su historial.
Otros dos casos unitarios insertan sus asientos directamente.

IntegracionAltaTests usa otro proceso, un directorio temporal y SQLite en
archivo. Titular, libro, estado del proyecto e historial son los auténticos. Son
ficticias las tarifas y las cinco identidades. La denegación procede del permiso
auténtico. El control positivo es una prueba parcial. Repite el mismo turno con
dobles de permiso y presencia y un corte creado con el movimiento artificial
prueba.control, solo para acreditar que nada más lo impedía.

ALCANCE. El dictamen sobre F03 corresponde al alta, los límites, la acreditación
y la repetición local. El alta no concede permisos ni habilita inferencia real.

PENDIENTE, sin cobertura aquí: el ejecutor privado, la presencia compartida
entre procesos, el permiso concedido mediante POST y la reconexión del ejecutor.
Este archivo no sirve como aceptación transversal de ese recorrido. El plan la
asigna a F15 (Astra 1, con revisión de Astra 4), sobre F03, F05 y F08-F14 ya
integradas. F05 necesita F03 para integrarse, por lo que F15 es posterior. Sigue
siendo obligatoria, sin precargar permisos ni simular libro, permisos o árbol.
Los dobles parciales de este archivo no la sustituyen.
"""

from contextlib import contextmanager
from copy import deepcopy
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from servidor.agentes import catalogo

RAIZ = Path(__file__).resolve().parents[1]
ATLAS, NARA = "deepseek-v4-flash", "qwen4-max"
INICIO, AHORA, FIN = 900_000, 1_000_000, 1_900_000


def tarifa(version="ficticia-1", **cambios):
    return dict(dict(version=version, input=2, cache=1, output=3), **cambios)


def referencia(version="ficticia-1", **cambios):
    return dict(dict(provider="Ficticio", start=INICIO, end=FIN, rate=tarifa(version)), **cambios)


def referencias(**cambios):
    return {(model, "ficticia-1"): referencia(**deepcopy(cambios)) for model in (ATLAS, NARA)}


def versiones(version="ficticia-1"):
    return {ATLAS: version, NARA: version}


def ficha(**cambios):
    return dict(dict(period_start=INICIO, period_end=FIN, included_micros=50_000_000,
                     included_only=True, daily_tokens=10_000,
                     individual={"Atlas": 6_000, "Nara": 5_000}, versions=versiones()), **cambios)


def identidades():
    return {name: "id-" + name.lower() for name in sorted(catalogo.FOUNDERS)}


def turno_atlas():
    return dict(
        project_id="p1", event_id="e1", question_id="q1", target_version="v1",
        execution_id="x1", permission_sequence=1, cut=1, agent_id="id-atlas",
        model=ATLAS, phase="criticar", request_id="s1", run_id="r1",
        estimated_tokens=900, margin=100)


def turno_nara():
    """Posterior al acuse de Atlas, que ocupa la secuencia 2."""
    return dict(turno_atlas(), agent_id="id-nara", model=NARA, request_id="s2", run_id="r2", cut=2)


def permiso_ficticio(**cambios):
    """Respuesta de activacion_real.permiso con los límites de la ficha ficticia."""
    return dict(dict(
        project_id="p1", event_id="e1", question_id="q1", target_version="v1",
        execution_id="x1", permission_sequence=1, expires_at=FIN,
        estimated_tokens=900, margin=100, period_start=INICIO, period_end=FIN,
        daily_tokens=10_000, models={"Atlas": ATLAS, "Nara": NARA},
        individual={"id-atlas": 6_000, "id-nara": 5_000}), **cambios)


def presencia_ficticia(**cambios):
    """Fichas de activacion_real.presencia. Los cambios solo afectan a Atlas."""
    return [
        dict(dict(name="Atlas", agent_id="id-atlas", model=ATLAS, expires_at=FIN), **cambios),
        dict(name="Nara", agent_id="id-nara", model=NARA, expires_at=FIN),
    ]


class Acuses(list):
    """Doble del historial del proyecto. Solo admite las consultas del fondo."""

    def anotar(self, project, event_id, *, kind, actor_id, reason, data):
        # El primer movimiento posterior al corte del turno ficticio.
        self.append(SimpleNamespace(
            project_id=project.pk, event_id=event_id, kind=kind, actor_id=actor_id,
            sequence=turno_atlas()["cut"] + 1 + len(self), data=data))

    def filter(self, *, kind, data__entry=None, actor_id__in=None):
        return Acuses(row for row in self if row.kind == kind
                      and (data__entry is None or row.data["entry"] == data__entry)
                      and (actor_id__in is None or row.actor_id in actor_id__in))

    def only(self, *campos):
        return self

    def iterator(self):
        return iter(self)

    def exists(self):
        return bool(self)


# Cada catálogo impide acreditar al menos uno de los dos modelos.
NO_VERIFICABLES = {
    "vacío": {},
    "falta un modelo": {(ATLAS, "ficticia-1"): referencia()},
    "otra versión": {(m, "ficticia-2"): referencia("ficticia-2") for m in (ATLAS, NARA)},
    "versión contradictoria": referencias(rate=tarifa("ficticia-2")),
    "caducada": referencias(end=AHORA),
    "futura": referencias(start=AHORA + 1),
    "sin precio": referencias(rate=None),
    "precio inválido": referencias(rate=tarifa(output=-1)),
    "tarifa cero": referencias(rate=tarifa(input=0, cache=0, output=0)),
    "incompleta": {(m, "ficticia-1"): {"rate": tarifa()} for m in (ATLAS, NARA)},
}


class CatalogoAltaTests(unittest.TestCase):
    def test_sin_referencias_incorporadas_queda_bloqueado(self):
        with patch.object(catalogo, "PROVIDER_RATES", {}):
            with self.assertRaises(PermissionError):
                catalogo.verified_prices(versiones(), AHORA, INICIO, FIN)

    def test_precio_procede_de_la_referencia_sin_compartirla(self):
        fuentes = referencias()
        with patch.object(catalogo, "PROVIDER_RATES", fuentes):
            precios = catalogo.verified_prices(versiones(), AHORA, INICIO, FIN)
        self.assertEqual(precios, {ATLAS: tarifa(), NARA: tarifa()})
        precios[ATLAS]["output"] += 1
        self.assertEqual(fuentes, referencias())

    def test_cada_modelo_recibe_su_propia_referencia(self):
        de_atlas, de_nara = tarifa("v-atlas"), tarifa("v-nara", input=5, output=7)
        fuentes = {(ATLAS, "v-atlas"): referencia(rate=de_atlas),
                   (NARA, "v-nara"): referencia(rate=de_nara)}
        with patch.object(catalogo, "PROVIDER_RATES", fuentes):
            self.assertEqual(
                catalogo.verified_prices({ATLAS: "v-atlas", NARA: "v-nara"}, AHORA, INICIO, FIN),
                {ATLAS: de_atlas, NARA: de_nara})
            with self.assertRaises(PermissionError):
                catalogo.verified_prices({ATLAS: "v-nara", NARA: "v-atlas"}, AHORA, INICIO, FIN)

    def test_referencias_no_verificables(self):
        for nombre, fuentes in NO_VERIFICABLES.items():
            with self.subTest(nombre), patch.object(catalogo, "PROVIDER_RATES", fuentes):
                with self.assertRaises(PermissionError):
                    catalogo.verified_prices(versiones(), AHORA, INICIO, FIN)


class AltaFondoTests(unittest.TestCase):
    def test_alta_en_base_limpia(self):
        """El detalle de cada caso aparece en la salida del proceso aislado."""
        done = subprocess.run(
            [sys.executable, "-m", "pruebas.test_alta_fondo_15", "--django"],
            cwd=RAIZ, capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


class IntegracionAltaTests(unittest.TestCase):
    def test_alta_sin_permiso_en_el_producto(self):
        with tempfile.TemporaryDirectory() as directorio:
            done = subprocess.run(
                [sys.executable, "-m", "pruebas.test_alta_fondo_15", "--integracion", directorio],
                cwd=RAIZ, env=dict(os.environ, LA_HORDA_SOLO_FICTICIOS="1"),
                capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


def _integracion(root):
    """Alta, denegación y control positivo sobre la base del producto."""
    from pruebas.test_portal_investigacion import Casos, _configurar

    _configurar(root)
    from django.db import connection

    base = connection.settings_dict
    if (base["ENGINE"] != "django.db.backends.sqlite3"
            or not Path(base["NAME"]).resolve().is_relative_to(root)):
        raise RuntimeError("La prueba requiere una base SQLite en su directorio temporal")

    class Portal(Casos, unittest.TestCase):
        pass

    c = Portal()
    c.setUpClass()
    try:
        c.setUp()
        try:
            _recorrer(c)
        finally:
            c.tearDown()
            c.doCleanups()
    finally:
        c.tearDownClass()


def _recorrer(c):
    from django.core.exceptions import PermissionDenied
    from servidor.administracion import activacion_real
    from servidor.agentes import fundadores, presupuesto_real
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderAttempt, FounderEvent
    from servidor.investigacion.acciones import append, editing, timeline

    project = c.create()
    pid = project.pk
    ids = identidades()
    modelos = presupuesto_real.perfiles().values()
    now = int(time())
    datos = dict(period_start=now - 100, period_end=now + 3600,
                 included_micros=140 * fundadores.MICRO, included_only=True,
                 daily_tokens=1_000_000, individual={"Atlas": 500_000, "Nara": 500_000},
                 versions={model: "ficticia" for model in modelos})

    def preparar(**cambios):
        return presupuesto_real.preparar_fondo(
            pid, user=c.owner, identidades=ids, ficha=dict(datos, **cambios))

    def registros():
        return (list(FounderEvent.objects.order_by("sequence").values()),
                list(FounderAttempt.objects.order_by("pk").values()))

    def creditos():
        balance = fundadores._Book(None).balance()[0]
        return {k: balance[k] for k in ("spent_micros", "reserved_micros", "available_micros", "suspended")}

    # Sin referencias del proveedor, el alta no escribe nada.
    antes = registros()
    with patch.object(catalogo, "PROVIDER_RATES", {}):
        with c.assertRaises(PermissionError):
            preparar()
    c.assertEqual(registros(), antes)

    fuentes = {
        (model, "ficticia"): dict(provider="doble", start=now - 100, end=now + 3600,
                                  rate=dict(version="ficticia", input=1, cache=1, output=1))
        for model in modelos}
    with patch.object(catalogo, "PROVIDER_RATES", fuentes):
        c.assertIs(preparar(), True)
        c.assertEqual(presupuesto_real.comprobar(pid, user=c.owner), dict(ready=True, reason=""))
        libre, antes = creditos(), registros()
        c.assertIs(libre["suspended"], False)
        c.assertEqual(libre["available_micros"], 140 * fundadores.MICRO)

        c.assertIs(preparar(), False)
        with c.assertRaises(ValueError):
            preparar(included_micros=150 * fundadores.MICRO)

        # Un movimiento de control garantiza un corte positivo y vigente.
        evento = str(project.root.pk)
        with editing(pid) as editable:
            append(editable, evento, kind="prueba.control", actor_id=project.root.author_id,
                   reason="Corte ficticio", data=dict(control=True))
        corte = timeline(pid).values_list("sequence", flat=True).last()
        turno = dict(turno_atlas(), project_id=pid, event_id=evento, cut=corte)

        # El fondo está listo, pero el titular no ha concedido ningún permiso.
        # La presencia sería válida y no llega a consultarse.
        consultar_permiso, respuestas, presencias = activacion_real.permiso, [], []

        def permiso_autentico(*args, **kwargs):
            try:
                respuesta = consultar_permiso(*args, **kwargs)
            except (PermissionDenied, PermissionError, Rejected) as error:
                respuestas.append(error)
                raise
            respuestas.append(respuesta)
            return respuesta

        def presencia(project_id, *, user):
            presencias.append(project_id)
            return presencia_ficticia(expires_at=datos["period_end"])

        with (patch.object(activacion_real, "permiso", permiso_autentico),
              patch.object(activacion_real, "presencia", presencia)):
            with c.assertRaises(PermissionError):
                presupuesto_real.reservar(turno, user=c.owner)
        c.assertEqual(len(respuestas), 1, "La denegación no procede del permiso")
        c.assertTrue(isinstance(respuestas[0], Exception) or not respuestas[0], respuestas)
        c.assertEqual(presencias, [])
        c.assertEqual(registros(), antes)
        c.assertEqual(creditos(), libre)
        c.assertEqual(len(c.rows(project, "real.permit")), 0)
        c.assertEqual(len(c.rows(project, "usage.founder")), 0)

        # Control positivo. El mismo turno se reserva al añadir solo el permiso.
        concedido = permiso_ficticio(
            project_id=pid, event_id=evento, expires_at=datos["period_end"],
            period_start=datos["period_start"], period_end=datos["period_end"],
            daily_tokens=datos["daily_tokens"],
            individual={ids[name]: limite for name, limite in datos["individual"].items()})
        with (patch.object(activacion_real, "permiso", lambda pid, event_id, *, user: concedido),
              patch.object(activacion_real, "presencia", presencia)):
            reserva = presupuesto_real.reservar(turno, user=c.owner)
        c.assertIs(reserva["claimed"], True)
        c.assertEqual(presencias, [pid])
        asientos, intentos = registros()
        c.assertEqual(asientos[:-1], antes[0])
        c.assertEqual((asientos[-1]["kind"], asientos[-1]["actor_id"]), ("start", ids["Atlas"]))
        c.assertEqual([fila["reservation_id"] for fila in intentos], [reserva["reservation_id"]])
        c.assertEqual(len(c.rows(project, "usage.founder")), 1)
        # 900 estimados más 100 de margen, a un microcrédito por token.
        reservado = dict(libre, reserved_micros=1_000, available_micros=libre["available_micros"] - 1_000)
        c.assertEqual(creditos(), reservado)

        # Ni el consumo incierto ni repetir el alta devuelven lo retenido.
        presupuesto_real.conciliar(turno, reservation_id=reserva["reservation_id"], usage=None)
        c.assertEqual(creditos(), reservado)
        c.assertIs(preparar(), False)
        c.assertEqual(creditos(), reservado)
        c.assertEqual(registros()[0], asientos)


def _casos():
    """Definir los casos solo cuando Django ya está configurado."""
    from django.core.exceptions import PermissionDenied
    from django.db import connection
    from django.test import TestCase
    from django.test.utils import CaptureQueriesContext
    from servidor import administracion
    from servidor.administracion import estado as estado_proyecto, proyectos
    from servidor.administracion.models import Project
    from servidor.agentes import fundadores, presupuesto_real
    from servidor.agentes.models import FounderAttempt, FounderEvent, FounderFund
    from servidor.investigacion import acciones

    def proyecto(pid, autor="titular"):
        return SimpleNamespace(pk=pid, root=SimpleNamespace(project_id=pid, author_id=autor))

    existentes = {"p1": proyecto("p1"), "p2": proyecto("p2"), "ajeno": proyecto("ajeno", "otra")}

    def buscar(*, pk):
        if pk not in existentes:
            raise Project.DoesNotExist
        return existentes[pk]

    @contextmanager
    def editar(pid):
        yield buscar(pk=pid)

    def administrador(user):
        if user != "titular":
            raise PermissionDenied
        return user

    class AltaEnBaseTests(TestCase):
        def setUp(self):
            # La fila del fondo procede de las migraciones. No se crea aquí.
            for parche in (
                patch.object(proyectos, "require_administrator", administrador),
                patch.object(fundadores, "require_administrator", administrador),
                patch.object(fundadores, "editing", editar),
                patch.object(Project, "objects", SimpleNamespace(get=buscar)),
                patch.object(catalogo, "PROVIDER_RATES", referencias()),
            ):
                parche.start()
                self.addCleanup(parche.stop)

        def preparar(self, pid="p1", *, user="titular", ids=None, datos=None, now=AHORA):
            return presupuesto_real.preparar_fondo(
                pid, user=user, identidades=identidades() if ids is None else ids,
                ficha=ficha() if datos is None else datos, now=now)

        def asientos(self):
            return list(FounderEvent.objects.order_by("sequence").values_list("kind", flat=True))

        @contextmanager
        def ejecutor(self, acuses, *, permiso=permiso_ficticio, presencia=presencia_ficticia,
                     corte=None, activo=None):
            """Dobles de las entradas de _autorizar. El contraste del turno es el auténtico."""
            def historial(pid):
                ultimo = turno_atlas()["cut"] + len(acuses) if corte is None else corte
                return SimpleNamespace(
                    values_list=lambda *campos, **opciones: SimpleNamespace(last=lambda: ultimo))

            activacion = SimpleNamespace(
                permiso=lambda pid, event_id, *, user: permiso(),
                presencia=lambda pid, *, user: presencia())
            with (patch.object(administracion, "activacion_real", activacion, create=True),
                  patch.object(estado_proyecto, "require_active", activo or (lambda pid: None)),
                  patch.object(acciones, "timeline", historial),
                  patch.object(fundadores, "time", lambda: AHORA),
                  patch.object(fundadores, "append", acuses.anotar),
                  patch.object(fundadores, "ResearchEvent", SimpleNamespace(objects=acuses))):
                yield

        def test_sin_autorizacion_no_se_crea_ninguna_reserva(self):
            def denegar(*args):
                raise PermissionDenied

            self.preparar()
            acuses = Acuses()
            antes = list(FounderEvent.objects.order_by("sequence").values())
            no_autorizado, invalido = "Turno no autorizado", "Permiso de ejecución inválido"
            sin_acreditar = "Ejecutor sin acreditar"
            for nombre, motivo, entradas in (
                ("proyecto inactivo", no_autorizado, dict(activo=denegar)),
                ("permiso denegado", no_autorizado, dict(permiso=denegar)),
                ("permiso ausente", invalido, dict(permiso=lambda: None)),
                ("permiso revocado", invalido, dict(permiso=lambda: permiso_ficticio(active=False))),
                ("permiso vencido", "Permiso vencido",
                 dict(permiso=lambda: permiso_ficticio(expires_at=AHORA))),
                ("permiso de otra pregunta", invalido,
                 dict(permiso=lambda: permiso_ficticio(question_id="q2"))),
                ("permiso con otro margen", "Límites no autorizados",
                 dict(permiso=lambda: permiso_ficticio(margin=99))),
                ("permiso con otro fondo", "El fondo cambió desde el permiso",
                 dict(permiso=lambda: permiso_ficticio(daily_tokens=9_999))),
                ("presencia denegada", no_autorizado, dict(presencia=denegar)),
                ("sin presencia", sin_acreditar, dict(presencia=list)),
                ("presencia vencida", sin_acreditar,
                 dict(presencia=lambda: presencia_ficticia(expires_at=AHORA))),
                ("presencia de otra identidad", sin_acreditar,
                 dict(presencia=lambda: presencia_ficticia(agent_id="id-vega"))),
                ("presencia de otro modelo", sin_acreditar,
                 dict(presencia=lambda: presencia_ficticia(model=NARA))),
                ("corte vencido", "Corte vencido", dict(corte=2)),
            ):
                with self.subTest(nombre), self.ejecutor(acuses, **entradas):
                    with self.assertRaisesRegex(PermissionError, motivo):
                        presupuesto_real.reservar(turno_atlas(), user="titular")
                    self.assertEqual(list(FounderEvent.objects.order_by("sequence").values()), antes)
                    self.assertEqual((FounderAttempt.objects.count(), len(acuses)), (0, 0))
            # El mismo turno se admite con las entradas completas.
            with self.ejecutor(acuses):
                self.assertIs(presupuesto_real.reservar(turno_atlas(), user="titular")["claimed"], True)

        def test_reservas_con_tarifas_diferentes_por_modelo(self):
            de_atlas, de_nara = tarifa("v-atlas"), tarifa("v-nara", input=5, output=7)
            fuentes = {(ATLAS, "v-atlas"): referencia(rate=de_atlas),
                       (NARA, "v-nara"): referencia(rate=de_nara)}
            datos = ficha(versions={ATLAS: "v-atlas", NARA: "v-nara"})
            acuses = Acuses()
            with patch.object(catalogo, "PROVIDER_RATES", fuentes), self.ejecutor(acuses):
                with self.assertRaises(PermissionError):
                    self.preparar(datos=ficha(versions={ATLAS: "v-nara", NARA: "v-atlas"}))
                self.assertEqual(self.asientos(), [])
                self.assertIs(self.preparar(datos=datos), True)
                self.assertEqual(fundadores._Book(AHORA).project_profiles["p1"]["rates"],
                                 {ATLAS: de_atlas, NARA: de_nara})
                libre = fundadores._Book(AHORA).balance()[0]
                for turno in (turno_atlas(), turno_nara()):
                    self.assertIs(presupuesto_real.reservar(turno, user="titular")["claimed"], True)

                # Mil tokens por turno, a la categoría más cara de cada modelo.
                registradas = {
                    row.data["profile"]: (row.actor_id, row.data["model"], row.data["price"],
                                          row.data["reserved_micros"])
                    for row in FounderEvent.objects.filter(kind="start")}
                self.assertEqual(registradas, {
                    "Atlas": ("id-atlas", ATLAS, de_atlas, 3_000),
                    "Nara": ("id-nara", NARA, de_nara, 7_000)})
                reservado = fundadores._Book(AHORA).balance()[0]
                self.assertIs(reservado["suspended"], False)
                self.assertEqual(reservado["reserved_micros"], 10_000)
                self.assertEqual(reservado["available_micros"], libre["available_micros"] - 10_000)

                # Ni repetir ni asociar otro proyecto altera lo reservado.
                self.assertIs(self.preparar(datos=datos), False)
                self.assertIs(self.preparar("p2", datos=datos), True)
                self.assertEqual(fundadores._Book(AHORA).balance()[0], reservado)

        def test_las_migraciones_inicializan_el_fondo_sin_asientos(self):
            self.assertEqual(list(FounderFund.objects.values_list("pk", flat=True)), [1])
            self.assertEqual(self.asientos(), [])

        def test_consulta_el_fondo_antes_de_bloquear_el_proyecto(self):
            # SQLite omite FOR UPDATE. Se contrasta el orden de las consultas
            # dentro de la transacción, no la exclusión entre procesos.
            tabla = FounderFund._meta.db_table
            entradas = []

            with CaptureQueriesContext(connection) as consultas:
                @contextmanager
                def editar_en_orden(pid):
                    entradas.append((pid, any(tabla in c["sql"] for c in consultas.captured_queries)))
                    with editar(pid) as project:
                        yield project

                with patch.object(fundadores, "editing", editar_en_orden):
                    self.assertIs(self.preparar(), True)
            self.assertEqual(entradas, [("p1", True)])

        def test_alta_y_repeticion(self):
            datos, ids = ficha(), identidades()
            self.assertIs(self.preparar(datos=datos, ids=ids), True)
            self.assertEqual((datos, ids), (ficha(), identidades()))
            self.assertEqual(self.asientos(), ["connect", "project_profiles"])
            book = fundadores._Book(AHORA)
            self.assertEqual(book.config["identities"], identidades())
            self.assertEqual(book.config["individual"], {"id-atlas": 6_000, "id-nara": 5_000})
            self.assertEqual(book.config["daily_tokens"], 10_000)
            self.assertEqual(book.project_profiles["p1"]["rates"], {ATLAS: tarifa(), NARA: tarifa()})
            self.assertEqual(presupuesto_real._condiciones(book, "p1"), "")
            # El alta no anota presencia ni reserva consumo.
            self.assertEqual((book.real_presence, book.runs), ({}, {}))
            self.assertIs(self.preparar(now=AHORA + 1), False)
            self.assertEqual(self.asientos(), ["connect", "project_profiles"])

        def test_repetir_no_repone_lo_reservado(self):
            self.preparar()
            libre = fundadores._Book(AHORA).balance()[0]
            FounderEvent.objects.create(
                sequence=3, kind="start", actor_id="id-atlas", reason="Reserva ficticia",
                data=dict(project_id="p1", agent_id="id-atlas", session_id="s1", run_id="r1",
                          reservation_id="v1", model=ATLAS, price=tarifa(), period_start=INICIO,
                          reserved_tokens=1_000, reserved_micros=3_000, at=AHORA))
            antes = fundadores._Book(AHORA).balance()[0]
            self.assertEqual(antes["available_micros"], libre["available_micros"] - 3_000)
            self.assertEqual(antes["available_tokens"], 9_000)
            self.assertIs(self.preparar(), False)
            self.assertIs(self.preparar("p2"), True)
            self.assertEqual(fundadores._Book(AHORA).balance()[0], antes)

        def test_otro_proyecto_comparte_el_mismo_fondo(self):
            self.preparar()
            self.assertIs(self.preparar("p2"), True)
            self.assertEqual(self.asientos(), ["connect", "project_profiles", "project_profiles"])

        def test_contradicciones_en_el_mismo_periodo(self):
            self.preparar()
            cambiadas = identidades()
            cambiadas["Atlas"], cambiadas["Nara"] = cambiadas["Nara"], cambiadas["Atlas"]
            for datos, ids in (
                (ficha(included_micros=60_000_000), None),
                (ficha(daily_tokens=20_000), None),
                (ficha(individual={"Atlas": 1, "Nara": 5_000}), None),
                (ficha(period_end=FIN + 1), None),
                (ficha(period_start=INICIO + 1), None),
                (ficha(), cambiadas),
            ):
                with self.subTest(datos=datos, ids=ids), self.assertRaises(ValueError):
                    self.preparar(datos=datos, ids=ids)
            self.assertEqual(self.asientos(), ["connect", "project_profiles"])

        def test_version_nueva_sin_uso_no_repite_el_alta(self):
            self.preparar()
            nuevas = {(m, "ficticia-2"): referencia("ficticia-2") for m in (ATLAS, NARA)}
            with patch.object(catalogo, "PROVIDER_RATES", nuevas):
                self.assertIs(self.preparar(datos=ficha(versions=versiones("ficticia-2"))), True)
            self.assertEqual(self.asientos(), ["connect", "project_profiles", "project_profiles"])

        def test_tarifa_utilizada_no_se_sustituye_en_el_periodo(self):
            # El asiento es ficticio y carece de acuse e intento. Contrasta la
            # regla del alta, no el recorrido de presupuesto_real.reservar.
            self.preparar()
            turno = turno_atlas()
            FounderEvent.objects.create(
                sequence=3, kind="start", actor_id="id-atlas", reason="Fase ficticia",
                data=dict(project_id="p1", agent_id="id-atlas", session_id="s1", run_id="r1",
                          reservation_id="r1", profile="Atlas", model=ATLAS, price=tarifa(),
                          period_start=INICIO, maximum_tokens=900, margin=100,
                          reserved_tokens=1_000, reserved_micros=3_000, turno=turno, at=AHORA))
            antes = list(FounderEvent.objects.order_by("sequence").values())
            fuentes = referencias() | {
                (m, "ficticia-2"): referencia("ficticia-2") for m in (ATLAS, NARA)}
            with patch.object(catalogo, "PROVIDER_RATES", fuentes):
                for cambio in (versiones("ficticia-2"), {ATLAS: "ficticia-2", NARA: "ficticia-1"}):
                    with self.subTest(cambio=cambio), self.assertRaisesRegex(ValueError, "ya tiene reservas"):
                        self.preparar(datos=ficha(versions=cambio))
                self.assertIs(self.preparar(), False)
                self.assertEqual(list(FounderEvent.objects.order_by("sequence").values()), antes)
                # El uso de Atlas no congela la tarifa de Nara, todavía sin reservas.
                solo_nara = ficha(versions={ATLAS: "ficticia-1", NARA: "ficticia-2"})
                self.assertIs(self.preparar(datos=solo_nara), True)
                self.assertIs(self.preparar(datos=solo_nara), False)
            self.assertEqual(list(FounderEvent.objects.order_by("sequence").values())[:3], antes)

        def test_alta_tras_reservar_conserva_saldo_y_tarifa_utilizada(self):
            # reservar contrasta el turno y escribe el asiento y el intento.
            # Son dobles el proyecto, su historial, el permiso y la presencia.
            self.preparar()
            libre = fundadores._Book(AHORA).balance()[0]
            acuses = Acuses()

            def saldo():
                return fundadores._Book(AHORA).balance()[0]

            def estado():
                return (list(FounderEvent.objects.order_by("sequence").values()),
                        list(FounderAttempt.objects.order_by("pk").values()), list(acuses))

            fuentes = referencias() | {
                (m, "ficticia-2"): referencia("ficticia-2") for m in (ATLAS, NARA)}
            with patch.object(catalogo, "PROVIDER_RATES", fuentes), self.ejecutor(acuses):
                reserva = presupuesto_real.reservar(turno_atlas(), user="titular")
                self.assertIs(reserva["claimed"], True)
                self.assertEqual(self.asientos(), ["connect", "project_profiles", "start"])
                self.assertEqual((FounderAttempt.objects.count(), len(acuses)), (1, 1))

                # 900 estimados más 100 de margen, a la categoría más cara.
                reservado = saldo()
                self.assertIs(reservado["suspended"], False)
                self.assertEqual(reservado["pending_runs"], 1)
                self.assertEqual(reservado["reserved_tokens"], 1_000)
                self.assertEqual(reservado["reserved_micros"], 3_000)
                self.assertEqual(reservado["available_tokens"], libre["available_tokens"] - 1_000)
                self.assertEqual(reservado["available_micros"], libre["available_micros"] - 3_000)

                antes = estado()
                self.assertIs(self.preparar(), False)
                for cambio in (versiones("ficticia-2"), {ATLAS: "ficticia-2", NARA: "ficticia-1"}):
                    with self.subTest(cambio=cambio), self.assertRaisesRegex(ValueError, "ya tiene reservas"):
                        self.preparar(datos=ficha(versions=cambio))
                self.assertEqual(estado(), antes)
                self.assertEqual(saldo(), reservado)

                solo_nara = ficha(versions={ATLAS: "ficticia-1", NARA: "ficticia-2"})
                self.assertIs(self.preparar(datos=solo_nara), True)
                self.assertIs(self.preparar(datos=solo_nara), False)
                self.assertEqual(self.asientos(),
                                 ["connect", "project_profiles", "start", "project_profiles"])
                self.assertEqual(fundadores._Book(AHORA).project_profiles["p1"]["rates"],
                                 {ATLAS: tarifa(), NARA: tarifa("ficticia-2")})
                self.assertEqual(saldo(), reservado)

                # Otro proyecto se asocia al mismo fondo, sin reponer lo reservado.
                self.assertIs(self.preparar("p2"), True)
                self.assertEqual(saldo(), reservado)

                # Sin el acuse, el mismo libro debe suspender el fondo.
                acuses.clear()
                self.assertIs(saldo()["suspended"], True)

        def test_consumo_incierto_sigue_retenido_al_repetir_el_alta(self):
            self.preparar()
            acuses = Acuses()
            with self.ejecutor(acuses):
                reserva = presupuesto_real.reservar(turno_atlas(), user="titular")
                reservado = fundadores._Book(AHORA).balance()[0]
                self.assertEqual(reservado["reserved_micros"], 3_000)
                presupuesto_real.conciliar(
                    turno_atlas(), reservation_id=reserva["reservation_id"], usage=None)
                self.assertEqual(fundadores._Book(AHORA).balance()[0], reservado)
                # Repetir el turno no concede otro envío.
                self.assertEqual(presupuesto_real.reservar(turno_atlas(), user="titular"),
                                 dict(reservation_id=reserva["reservation_id"], claimed=False))
                self.assertIs(self.preparar(), False)
                self.assertIs(self.preparar("p2"), True)
                self.assertEqual(fundadores._Book(AHORA).balance()[0], reservado)
            self.assertEqual(self.asientos(),
                             ["connect", "project_profiles", "start", "project_profiles"])

        def test_periodo_con_fin_exclusivo(self):
            for instante in (INICIO - 1, FIN, FIN + 1):
                with self.subTest(now=instante), self.assertRaises(PermissionError):
                    self.preparar(now=instante)
            self.assertEqual(self.asientos(), [])
            self.assertIs(self.preparar(now=FIN - 1), True)

        def test_tarifa_no_verificable_sin_asientos(self):
            for nombre, fuentes in NO_VERIFICABLES.items():
                with self.subTest(nombre), patch.object(catalogo, "PROVIDER_RATES", fuentes):
                    with self.assertRaises(PermissionError):
                        self.preparar()
                    self.assertEqual(self.asientos(), [])

        def test_caducidad_durante_la_espera_del_fondo(self):
            # La primera comprobación es válida y la referencia vence antes del libro.
            original = fundadores._Book

            def tarde(now):
                return original(AHORA + 10)

            with (patch.object(catalogo, "PROVIDER_RATES", referencias(end=AHORA + 5)),
                  patch.object(fundadores, "_Book", tarde)):
                with self.assertRaises(PermissionError):
                    self.preparar()
            self.assertEqual(self.asientos(), [])

        def test_periodo_vencido_durante_la_espera_del_fondo(self):
            # Las tarifas siguen vigentes. Solo vence el periodo entre la
            # primera lectura del reloj y la que se hace con el fondo bloqueado.
            with patch.object(fundadores, "time", side_effect=[AHORA, AHORA + 10]) as reloj:
                with self.assertRaisesRegex(PermissionError, "periodo del fondo"):
                    self.preparar(datos=ficha(period_end=AHORA + 5), now=None)
            self.assertEqual(reloj.call_count, 2)
            self.assertEqual(self.asientos(), [])

        def rechazar_retroceso(self, pid, lecturas):
            """Lecturas del alta, del libro y del primer asiento, en ese orden."""
            antes = self.asientos()
            with (patch.object(fundadores, "time", side_effect=lecturas),
                  patch.object(fundadores._Book, "record") as registrar):
                with self.assertRaisesRegex(PermissionError, "reloj retrocede"):
                    self.preparar(pid, now=None)
            registrar.assert_not_called()
            self.assertEqual(self.asientos(), antes)

        def test_retroceso_del_reloj_con_el_libro_vacio(self):
            # Todas las lecturas pertenecen al periodo y a la vigencia tarifaria.
            for lecturas in (
                [AHORA, AHORA - 10, AHORA - 5],
                [AHORA, AHORA - 10, AHORA + 5],
                [AHORA, AHORA + 5, AHORA],
            ):
                with self.subTest(lecturas=lecturas):
                    self.rechazar_retroceso("p1", lecturas)

        def test_retroceso_del_reloj_al_asociar_otro_proyecto(self):
            # Los asientos previos son anteriores a todas las lecturas y no
            # permiten que el propio libro detecte el retroceso.
            self.preparar(now=AHORA - 20)
            for lecturas in ([AHORA, AHORA - 10, AHORA - 5], [AHORA, AHORA + 5, AHORA]):
                with self.subTest(lecturas=lecturas):
                    self.rechazar_retroceso("p2", lecturas)

        def test_retroceso_del_reloj_anterior_a_un_asiento(self):
            # El asiento queda entre la segunda lectura y la primera. Lo detecta
            # el propio libro, antes de comparar con la comprobación previa.
            self.preparar(now=AHORA - 5)
            for pid in ("p1", "p2"):
                with self.subTest(pid=pid):
                    self.rechazar_retroceso(pid, [AHORA, AHORA - 10])

        def test_connect_anterior_conserva_el_error_de_retroceso(self):
            self.preparar()
            for pid in (None, "p1"):
                with self.subTest(pid=pid), self.assertRaisesRegex(ValueError, "reloj retrocede"):
                    fundadores.connect(
                        user="titular", identities=identidades(), daily_tokens=10_000,
                        period_start=INICIO, period_end=FIN, included_micros=0, rates={},
                        included_only=True, reason="Ensayo ficticio", now=AHORA - 10, project_id=pid)
            self.assertEqual(self.asientos(), ["connect", "project_profiles"])

        def test_reloj_detenido_admite_el_alta(self):
            # Lecturas del alta, del libro y de cada uno de los dos asientos.
            with patch.object(fundadores, "time", side_effect=[AHORA] * 4):
                self.assertIs(self.preparar(now=None), True)
            self.assertEqual(self.asientos(), ["connect", "project_profiles"])

        def sustituir_con_demora(self, despues, *, datos=None, fin_tarifa=FIN):
            """Cambiar la versión mientras el reloj pasa a otro instante al validar el cambio."""
            datos = ficha() if datos is None else datos
            self.assertIs(self.preparar(datos=datos), True)
            reloj, consultas = [AHORA], []
            consultar = fundadores._Book.unlinked_phases.func

            def consulta_lenta(book):
                # La comprobación anterior a la consulta todavía era válida.
                self.assertEqual(book.now, AHORA)
                consultas.append(True)
                reloj[0] = despues
                return consultar(book)

            nuevas = {(m, "ficticia-2"): referencia("ficticia-2", end=fin_tarifa) for m in (ATLAS, NARA)}
            try:
                with (patch.object(catalogo, "PROVIDER_RATES", nuevas),
                      patch.object(fundadores, "time", lambda: reloj[0]),
                      patch.object(fundadores._Book, "unlinked_phases", property(consulta_lenta))):
                    return self.preparar(datos=dict(datos, versions=versiones("ficticia-2")), now=None)
            finally:
                self.assertEqual(consultas, [True])

        def rechazar_sustitucion(self, motivo, despues, **opciones):
            original, escritos = fundadores._Book.record, []

            def registrar(book, kind, *args):
                escritos.append(kind)
                return original(book, kind, *args)

            with patch.object(fundadores._Book, "record", registrar):
                with self.assertRaisesRegex(PermissionError, motivo):
                    self.sustituir_con_demora(despues, **opciones)
            # Solo el alta inicial. Una reversión no ocultaría otro intento de escritura.
            self.assertEqual(escritos, ["connect", "project_profiles"])
            self.assertEqual(self.asientos(), escritos)
            self.assertEqual(fundadores._Book(AHORA).project_profiles["p1"]["rates"],
                             {ATLAS: tarifa(), NARA: tarifa()})

        def test_tarifa_caducada_al_validar_su_sustitucion(self):
            self.rechazar_sustitucion("tarifa vigente", AHORA + 5, fin_tarifa=AHORA + 5)

        def test_periodo_vencido_al_validar_la_sustitucion(self):
            self.rechazar_sustitucion("periodo del fondo", AHORA + 5, datos=ficha(period_end=AHORA + 5))

        def test_retroceso_del_reloj_al_validar_la_sustitucion(self):
            self.rechazar_sustitucion("reloj retrocede", AHORA - 1)

        def test_sustitucion_vigente_fechada_tras_validarla(self):
            self.assertIs(self.sustituir_con_demora(AHORA + 5), True)
            self.assertEqual([row.data["at"] for row in FounderEvent.objects.order_by("sequence")],
                             [AHORA, AHORA, AHORA + 5])

        def test_vencimiento_entre_la_conexion_y_la_asociacion(self):
            for nombre, datos, fuentes, motivo in (
                ("periodo", ficha(period_end=AHORA + 5), referencias(), "periodo del fondo"),
                ("tarifa", ficha(), referencias(end=AHORA + 5), "tarifa vigente"),
            ):
                reloj, escritos = [AHORA], []
                original = fundadores._Book.record

                def registrar(book, kind, *args):
                    entry = original(book, kind, *args)
                    escritos.append(kind)
                    reloj[0] = AHORA + 5
                    return entry

                with (self.subTest(nombre), patch.object(catalogo, "PROVIDER_RATES", fuentes),
                      patch.object(fundadores, "time", lambda: reloj[0]),
                      patch.object(fundadores._Book, "record", registrar)):
                    with self.assertRaisesRegex(PermissionError, motivo):
                        self.preparar(datos=datos, now=None)
                    self.assertEqual(escritos, ["connect"])
                    # La transacción revierte también la conexión.
                    self.assertEqual(self.asientos(), [])

        def test_instante_previo_exclusivo_del_alta_verificada(self):
            with self.assertRaisesRegex(ValueError, "alta verificada"):
                fundadores.connect(
                    user="titular", identities=identidades(), daily_tokens=10_000,
                    period_start=INICIO, period_end=FIN, included_micros=0, rates={},
                    included_only=True, reason="Ensayo ficticio", now=AHORA, not_before=AHORA)
            self.assertEqual(self.asientos(), [])

        @contextmanager
        def reconstruccion_lenta(self):
            """El libro fija su instante al empezar y el reloj avanza mientras se lee."""
            reloj = [AHORA]
            original = fundadores._Book

            def reconstruir(now):
                book = original(now)
                self.assertEqual(book.now, AHORA)
                reloj[0] = AHORA + 5
                return book

            with (patch.object(fundadores, "time", lambda: reloj[0]),
                  patch.object(fundadores, "_Book", reconstruir),
                  patch.object(original, "record", autospec=True, side_effect=original.record) as registrar):
                yield registrar

        def test_vencimiento_durante_la_reconstruccion_del_libro(self):
            casos = (
                ("periodo", ficha(period_end=AHORA + 5), referencias(), "periodo del fondo"),
                ("tarifa", ficha(), referencias(end=AHORA + 5), "tarifa vigente"),
            )
            for nombre, datos, fuentes, motivo in casos:
                with self.subTest(nombre), patch.object(catalogo, "PROVIDER_RATES", fuentes):
                    with self.reconstruccion_lenta() as registrar:
                        with self.assertRaisesRegex(PermissionError, motivo):
                            self.preparar(datos=datos, now=None)
                    registrar.assert_not_called()
                    self.assertEqual(self.asientos(), [])

        def test_vencimiento_al_asociar_otro_proyecto(self):
            # Con el fondo ya conectado, el primer asiento es la asociación.
            with patch.object(catalogo, "PROVIDER_RATES", referencias(end=AHORA + 5)):
                self.preparar()
                with self.reconstruccion_lenta() as registrar:
                    with self.assertRaisesRegex(PermissionError, "tarifa vigente"):
                        self.preparar("p2", now=None)
                registrar.assert_not_called()
            self.assertEqual(self.asientos(), ["connect", "project_profiles"])

        def rechazar_repeticion_vencida(self, motivo, *, datos=None, fuentes=None):
            """Repetir el alta del mismo proyecto cuando algo vence al leer el libro."""
            with patch.object(catalogo, "PROVIDER_RATES", referencias() if fuentes is None else fuentes):
                self.assertIs(self.preparar(datos=datos), True)
                antes = list(FounderEvent.objects.order_by("sequence").values())
                with self.reconstruccion_lenta() as registrar:
                    with self.assertRaisesRegex(PermissionError, motivo):
                        self.preparar(datos=datos, now=None)
                registrar.assert_not_called()
            self.assertEqual(list(FounderEvent.objects.order_by("sequence").values()), antes)

        def test_periodo_vencido_al_repetir_el_mismo_proyecto(self):
            self.rechazar_repeticion_vencida("periodo del fondo", datos=ficha(period_end=AHORA + 5))

        def test_tarifa_caducada_al_repetir_el_mismo_proyecto(self):
            self.rechazar_repeticion_vencida("tarifa vigente", fuentes=referencias(end=AHORA + 5))

        def test_retroceso_del_reloj_al_repetir_el_mismo_proyecto(self):
            # Todas las lecturas son posteriores al alta y siguen vigentes.
            self.preparar(now=AHORA - 20)
            for lecturas in ([AHORA, AHORA - 10, AHORA - 5], [AHORA, AHORA + 5, AHORA]):
                with self.subTest(lecturas=lecturas):
                    self.rechazar_retroceso("p1", lecturas)

        def test_repeticion_vigente_tras_la_reconstruccion_no_escribe(self):
            self.preparar()
            antes = list(FounderEvent.objects.order_by("sequence").values())
            with self.reconstruccion_lenta() as registrar:
                self.assertIs(self.preparar(now=None), False)
            registrar.assert_not_called()
            self.assertEqual(list(FounderEvent.objects.order_by("sequence").values()), antes)

        def test_alta_fechada_tras_la_reconstruccion(self):
            with self.reconstruccion_lenta():
                self.assertIs(self.preparar(now=None), True)
            self.assertEqual([row.data["at"] for row in FounderEvent.objects.order_by("sequence")],
                             [AHORA + 5, AHORA + 5])

        def rechazar_tras_esperar(self, al_bloquear, *, datos=None, fuentes=None):
            """Ejecutar un cambio mientras se espera el proyecto y exigir cero escrituras."""
            reloj = [AHORA]

            @contextmanager
            def esperar(pid):
                project = al_bloquear(reloj)
                with editar(pid) as vigente:
                    yield vigente if project is None else project

            # Contar las escrituras. Una reversión posterior también dejaría el libro vacío.
            with (patch.object(catalogo, "PROVIDER_RATES", referencias() if fuentes is None else fuentes),
                  patch.object(fundadores, "time", lambda: reloj[0]),
                  patch.object(fundadores, "editing", esperar),
                  patch.object(fundadores._Book, "record") as registrar):
                with self.assertRaises(PermissionError) as rechazo:
                    self.preparar(datos=datos, now=None)
            registrar.assert_not_called()
            self.assertEqual(self.asientos(), [])
            return str(rechazo.exception)

        def test_periodo_vencido_durante_la_espera_del_proyecto(self):
            def avanzar(reloj):
                reloj[0] = AHORA + 5

            motivo = self.rechazar_tras_esperar(avanzar, datos=ficha(period_end=AHORA + 5))
            self.assertIn("periodo del fondo", motivo)

        def test_tarifa_caducada_durante_la_espera_del_proyecto(self):
            def avanzar(reloj):
                reloj[0] = AHORA + 5

            motivo = self.rechazar_tras_esperar(avanzar, fuentes=referencias(end=AHORA + 5))
            self.assertIn("tarifa vigente", motivo)

        def test_titularidad_perdida_durante_la_espera_del_proyecto(self):
            def ceder(reloj):
                return proyecto("p1", "otra")

            def retirar(reloj):
                raise Project.DoesNotExist

            for cambio in (ceder, retirar):
                with self.subTest(cambio.__name__):
                    self.rechazar_tras_esperar(cambio)

        def test_administracion_revocada_durante_la_espera_del_proyecto(self):
            revocada = []

            def consultar(user):
                if revocada:
                    raise PermissionDenied
                return administrador(user)

            def revocar(reloj):
                revocada.append(True)

            with patch.object(proyectos, "require_administrator", consultar):
                self.rechazar_tras_esperar(revocar)

        def test_connect_anterior_admite_un_proyecto_sin_tarifas_verificadas(self):
            self.assertIs(fundadores.connect(
                user="titular", identities=identidades(), daily_tokens=10_000,
                period_start=INICIO, period_end=FIN, included_micros=0, rates={},
                included_only=True, reason="Asociación ficticia", now=AHORA, project_id="p1"), True)
            self.assertEqual(self.asientos(), ["connect", "project_profiles"])
            # Esa asociación no acredita el modo real.
            self.assertNotEqual(presupuesto_real._condiciones(fundadores._Book(AHORA), "p1"), "")

        def test_connect_anterior_conserva_el_error_de_periodo(self):
            with self.assertRaisesRegex(ValueError, "periodo vigente"):
                fundadores.connect(
                    user="titular", identities=identidades(), daily_tokens=10_000,
                    period_start=INICIO, period_end=FIN, included_micros=0, rates={},
                    included_only=True, reason="Ensayo ficticio", now=FIN)
            self.assertEqual(self.asientos(), [])

        def test_titular_y_proyecto(self):
            for pid, user in (("p1", None), ("p1", ""), ("p1", "otra"),
                              ("ajeno", "titular"), ("inexistente", "titular")):
                with self.subTest(pid=pid, user=user), self.assertRaises(PermissionError):
                    self.preparar(pid, user=user)
            self.assertEqual(self.asientos(), [])

        def test_identidades_invalidas(self):
            completas = identidades()
            for ids in (
                {}, [], {k: completas[k] for k in ("Atlas", "Nara")},
                dict(completas, Otro="id-otro"), dict(completas, Iris="id-atlas"),
                dict(completas, Iris=""), dict(completas, Iris=None),
            ):
                with self.subTest(ids=ids), self.assertRaises(ValueError):
                    self.preparar(ids=ids)
            self.assertEqual(self.asientos(), [])

        def test_ficha_invalida(self):
            incompleta = ficha()
            del incompleta["daily_tokens"]
            del incompleta["individual"]
            for datos in (
                {}, [], incompleta, ficha(rates={ATLAS: tarifa()}),
                ficha(period_start=True), ficha(period_start=-1), ficha(period_end=INICIO),
                ficha(included_only=False), ficha(included_only=1),
                ficha(included_micros=0), ficha(included_micros=1.5),
                ficha(daily_tokens=0), ficha(daily_tokens=None), ficha(daily_tokens=2**63),
                ficha(individual={"Atlas": 1}), ficha(individual={"Atlas": 1, "Nara": 0}),
                ficha(individual={"Atlas": 1, "Nara": 10_001}),
                ficha(individual={"Atlas": 1, "Nara": 1, "Vega": 1}),
                ficha(versions={ATLAS: "ficticia-1"}), ficha(versions=versiones("")),
                ficha(versions=versiones(tarifa())),
            ):
                with self.subTest(datos=datos), self.assertRaises(ValueError):
                    self.preparar(datos=datos)
            self.assertEqual(self.asientos(), [])

    return AltaEnBaseTests


def _en_django():
    from pruebas.test_portal_investigacion import _configurar

    with tempfile.TemporaryDirectory() as temp:
        _configurar(Path(temp))
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(_casos())
        return unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()


if __name__ == "__main__":
    if sys.argv[1:] == ["--django"]:
        sys.exit(0 if _en_django() else 1)
    if len(sys.argv) == 3 and sys.argv[1] == "--integracion":
        _integracion(Path(sys.argv[2]).resolve())
        sys.exit(0)
    unittest.main()
