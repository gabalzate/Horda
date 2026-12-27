"""Saldo común de la jornada 15 con PostgreSQL privado y datos ficticios, sin envíos.

El alta, las reservas y las liquidaciones recorren el libro real. Solo son
dobles el catálogo de tarifas, el reloj y la acreditación del ejecutor.
Ninguno de estos valores acredita tarifas, saldo o disponibilidad de NaN.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from servidor.agentes import presupuesto_real as presupuesto

HORA = 3600
ETAPAS = ("misma", "distinta", "proyectos", "topes", "renovacion")
# El máximo por token es de tres microcréditos en el primer periodo y de siete
# en el segundo. Cada turno retiene 10 tokens estimados y 2 de margen.
PRECIOS = (dict(version="ensayo1", input=2, cache=1, output=3),
           dict(version="ensayo2", input=5, cache=2, output=7))
USO = dict(input_tokens=4, cache_tokens=1, output_tokens=2)


class SaldoPostgresTests(unittest.TestCase):
    def _ejecutar(self, etapa):
        from herramientas import postgresql as pg

        with tempfile.TemporaryDirectory(prefix="f10-") as folder:
            root = Path(folder)
            cluster = pg.Cluster(root)
            pg.require("pg_ctl", "psql")
            pg.check_socket(root)
            cluster.prepare()
            try:
                self.assertTrue(cluster.start())
                child = subprocess.run(
                    [sys.executable, "-B", "-W", "error", "-m", "pruebas.test_saldo_15",
                     "--privado", folder, etapa], cwd=pg.ROOT, timeout=90, capture_output=True,
                    text=True, env={"PATH": os.defpath, "TMPDIR": folder, "HOME": str(cluster.home),
                                    "LA_HORDA_SOLO_FICTICIOS": "1"})
                self.assertEqual(child.returncode, 0, f"Etapa {etapa}\n{child.stderr}")
                self.assertIn(f"F10 · {etapa} · completada", child.stdout)
            finally:
                cluster.stop()

    def test_dos_altas_iguales_crean_un_solo_fondo(self):
        self._ejecutar("misma")

    def test_dos_altas_contradictorias_conservan_solo_la_primera(self):
        self._ejecutar("distinta")

    def test_dos_proyectos_comparten_saldo_sin_doble_cargo_ni_reposicion(self):
        self._ejecutar("proyectos")

    def test_topes_individual_y_diario_comunes_a_los_proyectos(self):
        self._ejecutar("topes")

    def test_renovacion_conserva_la_reserva_incierta_y_su_precio(self):
        self._ejecutar("renovacion")


def _competir(check, *acciones):
    """Ejecutar dos acciones y observar que una espera a la otra por la fila del fondo."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, Event
    from time import monotonic, sleep
    from django.db import connection

    entrada = Barrier(2, timeout=8)
    espera = Event()
    pids = [None, None]
    connection.close()

    def ejecutar(i):
        pendiente = True

        def observar(execute, sql, params, many, context):
            nonlocal pendiente
            if (not pendiente or "agentes_founderfund" not in sql.lower()
                    or "UPDATE" not in sql.upper()):
                return execute(sql, params, many, context)
            pendiente = False
            entrada.wait()
            resultado = execute(sql, params, many, context)
            if not espera.is_set():
                # Conservar la fila hasta que PostgreSQL confirme la espera ajena.
                limite = monotonic() + 6
                with connection.cursor() as cursor:
                    while True:
                        cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))",
                                       [pids[1 - i]])
                        if cursor.fetchone()[0]:
                            espera.set()
                            break
                        if monotonic() >= limite:
                            check.fail("No se observó la espera por el fondo")
                        sleep(0.02)
            return resultado

        try:
            with connection.cursor() as cursor:
                cursor.execute("SET statement_timeout = '12s'")
                cursor.execute("SELECT pg_backend_pid()")
                pids[i], = cursor.fetchone()
            with connection.execute_wrapper(observar):
                try:
                    return acciones[i]()
                except (PermissionError, ValueError) as exc:
                    return exc
        finally:
            connection.close()

    with ThreadPoolExecutor(2) as pool:
        resultados = list(pool.map(ejecutar, range(2)))
    check.assertTrue(espera.is_set(), "Las acciones no compitieron por la fila del fondo")
    return resultados


def _exigir_booleanos(check, resultados, esperados):
    """Contrastar una carrera sin orden. La igualdad sola equipara 0 y 1 con bool."""
    for resultado in resultados:
        check.assertIs(type(resultado), bool, repr(resultado))
    check.assertCountEqual(resultados, esperados)


class _Escenario:
    """Dos proyectos del mismo titular, con reloj propio y permisos ficticios."""

    def __init__(self, check, user, proyectos, base):
        from servidor.agentes import catalogo

        self.check, self.user, self.proyectos = check, user, proyectos
        self.reloj = base
        self.cortes = (base - HORA, base + HORA, base + 3 * HORA)
        self.ids = {name: "id-" + name for name in catalogo.FOUNDERS}
        self.modelos = presupuesto.perfiles()
        self.permisos = {}
        self.numero = 0
        self.vigente = None

    def referencias(self):
        return {(modelo, precio["version"]): dict(provider="ficticio", rate=precio,
                                                 start=self.cortes[i], end=self.cortes[i + 1])
                for i, precio in enumerate(PRECIOS) for modelo in self.modelos.values()}

    def ficha(self, periodo=0, *, incluido, diario=200, atlas=100, nara=100):
        return dict(period_start=self.cortes[periodo], period_end=self.cortes[periodo + 1],
                    included_micros=incluido, included_only=True, daily_tokens=diario,
                    individual=dict(Atlas=atlas, Nara=nara),
                    versions=dict.fromkeys(self.modelos.values(), PRECIOS[periodo]["version"]))

    def alta(self, i, ficha):
        return presupuesto.preparar_fondo(
            self.proyectos[i].pk, user=self.user, identidades=self.ids, ficha=ficha)

    def corte(self, i):
        from servidor.investigacion.acciones import timeline

        return timeline(self.proyectos[i].pk).values_list("sequence", flat=True).last()

    def turno(self, i, nombre, fase):
        from pruebas import test_conciliacion_real as previo

        self.numero += 1
        proyecto, ficha = self.proyectos[i], self.vigente
        t = previo._turno(
            fase, project_id=proyecto.pk, event_id=proyecto.root_id, cut=self.corte(i),
            execution_id=f"ejecucion-{self.numero}", agent_id=self.ids[nombre],
            model=self.modelos[nombre], request_id=f"solicitud-{self.numero}",
            run_id=f"llamada-{self.numero}")
        self.permisos[proyecto.pk] = previo._grant(
            t, models=self.modelos, daily_tokens=ficha["daily_tokens"],
            individual={self.ids[n]: limite for n, limite in ficha["individual"].items()},
            period_start=ficha["period_start"], period_end=ficha["period_end"])
        return t

    def permiso(self, pid, eid, *, user):
        grant = self.permisos.get(pid)
        return grant if grant and grant["event_id"] == eid else None

    def presencia(self, pid, *, user):
        return [dict(name=n, agent_id=self.ids[n], model=m, expires_at=self.vigente["period_end"])
                for n, m in self.modelos.items()]

    def reservar(self, t):
        reserva = presupuesto.reservar(t, user=self.user)
        self.check.assertIs(reserva["claimed"], True)
        return reserva["reservation_id"]

    def recuperar(self, t, rid):
        """Repetir la solicitud devuelve la reserva original sin otra reclamación."""
        reserva = presupuesto.reservar(t, user=self.user)
        self.check.assertEqual(reserva, dict(reservation_id=rid, claimed=False))
        self.check.assertIs(reserva["claimed"], False)

    def rechazar(self, i, nombre, fase, motivo):
        """Un rechazo conserva el motivo del libro y no deja ningún asiento."""
        antes = self.asientos()
        with self.check.assertRaises(PermissionError) as rechazo:
            presupuesto.reservar(self.turno(i, nombre, fase), user=self.user)
        self.check.assertEqual(str(rechazo.exception), motivo)
        self.check.assertEqual(self.asientos(), antes)

    def asientos(self):
        from servidor.agentes.models import FounderAttempt, FounderEvent

        tipos = ("connect", "project_profiles", "start", "settle")
        return (*(FounderEvent.objects.filter(kind=k).count() for k in tipos),
                FounderAttempt.objects.count())

    def foto(self):
        """Contenido íntegro del libro, estado de los intentos y saldo visible."""
        from servidor.agentes import fundadores
        from servidor.agentes.models import FounderAttempt, FounderEvent

        return (list(FounderEvent.objects.order_by("sequence").values_list(
                    "pk", "sequence", "kind", "actor_id", "reason", "data")),
                list(FounderAttempt.objects.order_by("request_id").values_list(
                    "request_id", "reservation_id", "state", "usage", "reconciled_at")),
                fundadores.summary(user=self.user))

    def saldo(self, **esperado):
        from servidor.agentes import fundadores

        real = fundadores.summary(user=self.user)
        self.check.assertEqual({k: real[k] for k in esperado}, esperado)
        self.check.assertIs(real["suspended"], False)

    def reconectar(self, ficha):
        """Repetir el alta en ambos proyectos no cambia el libro ni el saldo."""
        from servidor.agentes import fundadores

        antes, saldo = self.asientos(), fundadores.summary(user=self.user)
        for i in (0, 1):
            self.check.assertIs(self.alta(i, ficha), False)
        self.check.assertEqual(self.asientos(), antes)
        self.check.assertEqual(fundadores.summary(user=self.user), saldo)

    def liquidar_a_la_vez(self, t, rid, uso):
        """Dos avisos de la misma medición producen un único cargo."""
        liquidadas = self.asientos()[3]

        def conciliar():
            return presupuesto.conciliar(t, reservation_id=rid, usage=uso)

        _exigir_booleanos(self.check, _competir(self.check, conciliar, conciliar), [True, False])
        self.check.assertEqual(self.asientos()[3], liquidadas + 1)


def _misma(check, e):
    ficha = e.vigente = e.ficha(incluido=72)
    resultados = _competir(check, lambda: e.alta(0, ficha), lambda: e.alta(0, ficha))
    _exigir_booleanos(check, resultados, [True, False])
    check.assertEqual(e.asientos(), (1, 1, 0, 0, 0))
    e.saldo(available_micros=72, spent_micros=0, reserved_micros=0)


def _distinta(check, e):
    fichas = [e.ficha(incluido=72), e.ficha(incluido=200)]
    resultados = _competir(check, lambda: e.alta(0, fichas[0]), lambda: e.alta(0, fichas[1]))
    ganadores = [i for i, r in enumerate(resultados) if r is True]
    check.assertEqual(len(ganadores), 1, resultados)
    ganador, = ganadores
    check.assertIsInstance(resultados[1 - ganador], ValueError)
    check.assertEqual(e.asientos(), (1, 1, 0, 0, 0))
    # La otra cantidad no sustituye ni se suma al saldo acreditado.
    e.saldo(available_micros=fichas[ganador]["included_micros"])
    with check.assertRaises(ValueError):
        e.alta(1, fichas[1 - ganador])
    check.assertEqual(e.asientos(), (1, 1, 0, 0, 0))


def _proyectos(check, e):
    from pruebas.test_conciliacion_real import _carrera

    ficha = e.vigente = e.ficha(incluido=72)
    altas = _competir(check, lambda: e.alta(0, ficha), lambda: e.alta(1, ficha))
    _exigir_booleanos(check, altas, [True, True])
    # El segundo proyecto se asocia al mismo fondo, sin otro saldo.
    check.assertEqual(e.asientos(), (1, 2, 0, 0, 0))
    e.saldo(available_micros=72)
    e.reconectar(ficha)

    turnos = [e.turno(0, "Nara", "decidir"), e.turno(1, "Atlas", "criticar")]
    reservas = _carrera(check, turnos, e.user)
    for reserva in reservas:
        check.assertIsInstance(reserva, dict, repr(reserva))
        check.assertIs(reserva["claimed"], True)
    rids = [reserva["reservation_id"] for reserva in reservas]
    check.assertNotEqual(*rids)
    e.saldo(available_micros=0, reserved_micros=72, reserved_tokens=24, spent_micros=0)
    e.reconectar(ficha)
    for t, rid in zip(turnos, rids, strict=True):
        e.recuperar(t, rid)
    e.rechazar(0, "Atlas", "criticar", "session_limit")

    minimo = dict(input_tokens=1, cache_tokens=0, output_tokens=0)
    e.liquidar_a_la_vez(turnos[0], rids[0], minimo)
    e.saldo(available_micros=34, reserved_micros=36, spent_micros=2)
    e.reconectar(ficha)
    # Faltan dos microcréditos. Reponer el saldo al reconectar los aportaría.
    e.rechazar(0, "Atlas", "criticar", "credit_limit")
    e.liquidar_a_la_vez(turnos[1], rids[1], minimo)
    e.saldo(available_micros=68, reserved_micros=0, spent_micros=4)

    # Cada reserva cabe por separado, pero no las dos.
    candidatos = [e.turno(0, "Atlas", "criticar"), e.turno(1, "Nara", "decidir")]
    resultados = _carrera(check, candidatos, e.user)
    exitos = [r for r in resultados if isinstance(r, dict)]
    rechazos = [str(r) for r in resultados if isinstance(r, PermissionError)]
    check.assertEqual((len(exitos), rechazos), (1, ["credit_limit"]), resultados)
    check.assertIs(exitos[0]["claimed"], True)
    e.saldo(available_micros=32, reserved_micros=36, spent_micros=4)
    e.reconectar(ficha)
    check.assertEqual(e.asientos(), (1, 2, 3, 2, 3))


def _topes(check, e):
    ficha = e.vigente = e.ficha(incluido=1000, diario=30, atlas=20, nara=30)
    for i in (0, 1):
        check.assertIs(e.alta(i, ficha), True)
    atlas = e.turno(0, "Atlas", "criticar")
    rid_atlas = e.reservar(atlas)
    # El tope individual acompaña a la identidad en los dos proyectos.
    e.rechazar(1, "Atlas", "criticar", "token_limit")
    nara = e.turno(1, "Nara", "criticar")
    rid_nara = e.reservar(nara)
    e.saldo(reserved_tokens=24, available_tokens=6)

    uso = dict(input_tokens=8, cache_tokens=0, output_tokens=0)
    check.assertIs(presupuesto.conciliar(atlas, reservation_id=rid_atlas, usage=uso), True)
    # Atlas alcanzaría justo sus 20 tokens, pero el día común solo deja 10.
    e.saldo(confirmed_tokens=8, reserved_tokens=12, available_tokens=10)
    e.rechazar(1, "Atlas", "criticar", "token_limit")
    e.reconectar(ficha)
    uso = dict(input_tokens=10, cache_tokens=0, output_tokens=0)
    check.assertIs(presupuesto.conciliar(nara, reservation_id=rid_nara, usage=uso), True)
    e.saldo(confirmed_tokens=18, reserved_tokens=0, available_tokens=12)
    e.reservar(e.turno(1, "Atlas", "criticar"))
    e.saldo(confirmed_tokens=18, reserved_tokens=12, available_tokens=0)
    e.reconectar(ficha)


def _renovacion(check, e):
    from servidor.agentes import catalogo, consumo
    from servidor.agentes.models import FounderAttempt, FounderEvent

    primera, segunda = e.ficha(incluido=100), e.ficha(1, incluido=200)
    e.vigente = primera
    for i in (0, 1):
        check.assertIs(e.alta(i, primera), True)
    incierto = e.turno(0, "Atlas", "criticar")
    rid = e.reservar(incierto)
    check.assertIs(presupuesto.conciliar(incierto, reservation_id=rid, usage=None), True)
    medido = e.turno(0, "Nara", "criticar")
    check.assertIs(presupuesto.conciliar(medido, reservation_id=e.reservar(medido), usage=USO), True)
    e.saldo(available_micros=49, reserved_micros=36, spent_micros=15, pending_runs=1)

    # Un periodo futuro todavía no está acreditado.
    antes = e.foto()
    with check.assertRaisesRegex(PermissionError, "no está vigente"):
        e.alta(0, segunda)
    check.assertEqual(e.foto(), antes)

    # El periodo solapado sí está vigente y su tarifa lo cubre por completo.
    # Solo la contradicción con el libro puede impedir que adelante otro saldo.
    precio = dict(PRECIOS[1], version="ensayo3")
    solapada = dict(segunda, period_start=e.reloj - 1,
                    versions=dict.fromkeys(e.modelos.values(), precio["version"]))
    referencias = {(modelo, precio["version"]): dict(
        provider="ficticio", rate=precio, start=solapada["period_start"], end=solapada["period_end"])
        for modelo in e.modelos.values()}
    with patch.object(catalogo, "PROVIDER_RATES", referencias), \
            check.assertRaisesRegex(ValueError, "duplicar el periodo"):
        e.alta(0, solapada)
    check.assertEqual(e.foto(), antes)

    e.reloj = e.cortes[1] + 60
    with check.assertRaises(PermissionError):
        e.alta(0, primera)
    e.rechazar(1, "Atlas", "criticar", "fund_not_configured")
    altas = _competir(check, lambda: e.alta(0, segunda), lambda: e.alta(1, segunda))
    _exigir_booleanos(check, altas, [True, True])
    e.vigente = segunda
    check.assertEqual(e.asientos(), (2, 4, 2, 1, 2))
    # El crédito retenido pertenece al periodo anterior. Los tokens son del
    # mismo día y la llamada incierta sigue ocupando su sesión.
    renovado = dict(available_micros=200, reserved_micros=0, spent_micros=0,
                    reserved_tokens=12, confirmed_tokens=7, pending_runs=1)
    e.saldo(**renovado)
    e.reconectar(segunda)
    with check.assertRaises(PermissionError):
        e.alta(0, primera)
    e.saldo(**renovado)
    intento = FounderAttempt.objects.get(reservation_id=rid)
    check.assertEqual((intento.state, intento.reconciled_at), ("incierto", None))
    e.recuperar(incierto, rid)

    # El techo de 18 se mide por modelo y proyecto, también tras renovar.
    e.rechazar(0, "Atlas", "decidir", "token_limit")
    e.rechazar(0, "Nara", "decidir", "token_limit")
    nuevo = e.turno(1, "Atlas", "criticar")
    rid_nuevo = e.reservar(nuevo)
    e.saldo(available_micros=116, reserved_micros=84, spent_micros=0, pending_runs=2)

    pid = e.proyectos[0].pk
    corte = e.corte(0)
    historial = consumo.por_fase_en_corte(pid, corte)
    fila = historial["criticar"]
    check.assertEqual((fila["runs"], fila["measured"], fila["spent_micros"],
                       fila["reserved_tokens"], fila["reserved_micros"]), (2, 7, 15, 12, 36))
    e.liquidar_a_la_vez(incierto, rid, USO)
    cargo = FounderEvent.objects.get(kind="settle", data__run_id=incierto["run_id"]).data
    # Con la tarifa renovada serían 36 microcréditos.
    check.assertEqual((cargo["micros"], cargo["tokens"], cargo["period_start"]),
                      (15, 7, primera["period_start"]))
    e.saldo(available_micros=116, reserved_micros=84, spent_micros=0, pending_runs=1, confirmed_tokens=14)
    check.assertEqual(consumo.por_fase_en_corte(pid, corte), historial)
    fila = consumo.por_fase_en_corte(pid, e.corte(0))["criticar"]
    check.assertEqual((fila["runs"], fila["measured"], fila["spent_micros"],
                       fila["reserved_tokens"], fila["reserved_micros"]), (2, 14, 30, 0, 0))
    with check.assertRaises(ValueError):
        presupuesto.conciliar(incierto, reservation_id=rid, usage=dict(USO, output_tokens=3))
    # Liberar cinco tokens de la retención no restablece el techo del modelo.
    e.rechazar(0, "Atlas", "decidir", "token_limit")

    check.assertIs(presupuesto.conciliar(nuevo, reservation_id=rid_nuevo, usage=USO), True)
    e.saldo(available_micros=164, reserved_micros=0, spent_micros=36, pending_runs=0)
    e.reconectar(segunda)
    check.assertEqual(e.asientos(), (2, 4, 3, 3, 3))


def _privado(root, etapa):
    from time import time
    from django.core.management import call_command
    from django.db import connection
    from pruebas.portal_case import _configure

    check = unittest.TestCase()
    check.assertEqual(os.environ["LA_HORDA_SOLO_FICTICIOS"], "1")
    check.assertIn(etapa, ETAPAS)
    _configure(root, engine="postgresql")
    check.assertEqual(connection.vendor, "postgresql")
    # Comprobar el socket antes de abrir la primera conexión de Django.
    socket_dir = Path(connection.settings_dict["HOST"])
    check.assertTrue(socket_dir.is_absolute() and socket_dir.resolve().is_relative_to(root.resolve()))
    check.assertFalse(connection.introspection.table_names())
    call_command("migrate", verbosity=0)

    from pruebas.round_case import sample_admin
    from servidor import administracion
    from servidor.administracion.proyectos import activate
    from servidor.agentes import catalogo, fundadores

    user = sample_admin()
    proyectos = [activate(user=user, question=f"¿Qué longitud tiene el tramo ficticio {i}?")
                 for i in (1, 2)]
    # A mediodía UTC, ambos periodos caen en el mismo día y el resultado no
    # depende de la hora a la que se ejecute la prueba.
    base = int(time()) // fundadores.DAY * fundadores.DAY + fundadores.DAY // 2
    e = _Escenario(check, user, proyectos, base)
    limite = 18 if etapa == "renovacion" else 1000
    acreditacion = types.SimpleNamespace(permiso=e.permiso, presencia=e.presencia)
    recorridos = dict(misma=_misma, distinta=_distinta, proyectos=_proyectos,
                      topes=_topes, renovacion=_renovacion)
    try:
        with patch.object(catalogo, "PROVIDER_RATES", e.referencias()), \
                patch.object(catalogo, "MODEL_TOKEN_LIMITS", dict.fromkeys(e.modelos.values(), limite)), \
                patch.object(fundadores, "time", lambda: e.reloj), \
                patch.object(administracion, "activacion_real", acreditacion, create=True):
            recorridos[etapa](check, e)
    finally:
        connection.close()
    print(f"F10 · {etapa} · completada")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--privado"]:
        _privado(Path(sys.argv[2]), sys.argv[3])
    else:
        unittest.main()
