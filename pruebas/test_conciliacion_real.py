"""Contabilidad por fase con datos ficticios y PostgreSQL privado, sin envíos."""
import contextlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

from servidor.agentes import presupuesto_real as presupuesto


def _turno(fase="proponer", **cambios):
    datos = {
        "project_id": "P-01",
        "event_id": "E1",
        "question_id": "P1",
        "target_version": "V1",
        "execution_id": "x1",
        "permission_sequence": 1,
        "cut": 1,
        "agent_id": "uid-atlas",
        "model": "deepseek-v4-flash",
        "phase": fase,
        "request_id": "Q1",
        "run_id": "R1",
        "estimated_tokens": 10,
        "margin": 2,
    }
    if fase == "proponer":
        datos["task_id"] = "T1"
        datos["task_version"] = "t1"
    datos.update(cambios)
    return datos


def _grant(turno, **cambios):
    datos = {clave: turno[clave] for clave in (
        "project_id", "event_id", "question_id", "target_version",
        "execution_id", "permission_sequence", "cut")}
    datos["active"] = True
    datos["limits"] = {
        "estimated_tokens": turno["estimated_tokens"],
        "margin": turno["margin"],
    }
    datos.update(cambios)
    return datos


def _fondo():
    identidades = {
        "Atlas": "uid-atlas", "Nara": "uid-nara", "Iris": "uid-iris",
        "Lira": "uid-lira", "Vega": "uid-vega",
    }
    individual = {"uid-atlas": 100, "uid-nara": 200}
    config = {
        "period_start": 10,
        "period_end": 100,
        "daily_tokens": 1000,
        "individual": dict(individual),
        "identities": dict(identidades),
        "included_only": True,
        "included_micros": 5000,
        "models": dict(presupuesto.PERFILES),
    }
    binding = {
        "project_id": "P-01",
        "period_start": 10,
        "models": dict(presupuesto.PERFILES),
        "rates": {},
    }
    grant = {
        "period_start": 10,
        "period_end": 100,
        "daily_tokens": 1000,
        "individual": dict(individual),
        "models": dict(presupuesto.PERFILES),
        "included_only": True,
        "included_micros": 5000,
        "limits": {"estimated_tokens": 10, "margin": 2},
        "config": {},
    }
    return config, binding, grant


class PerfilTests(unittest.TestCase):
    def test_perfiles_exactos_y_copia(self):
        self.assertEqual(presupuesto.perfiles(), {
            "Atlas": "deepseek-v4-flash",
            "Nara": "qwen4-max",
        })
        copia = presupuesto.perfiles()
        copia["Atlas"] = "otro"
        self.assertEqual(presupuesto.perfiles()["Atlas"], "deepseek-v4-flash")


class TurnoTests(unittest.TestCase):
    def test_proponer_exige_tarea_y_rechaza_extras(self):
        turno = _turno()
        self.assertEqual(presupuesto._formato_turno(turno), turno)
        with self.assertRaises(ValueError):
            presupuesto._formato_turno(_turno(extra="x"))
        with self.assertRaises(ValueError):
            presupuesto._formato_turno(_turno(task_id=None))
        sin_tarea = _turno()
        del sin_tarea["task_id"]
        with self.assertRaises(ValueError):
            presupuesto._formato_turno(sin_tarea)

    def test_criticar_y_decidir_no_llevan_tarea(self):
        for fase in ("criticar", "decidir"):
            turno = _turno(fase)
            self.assertEqual(presupuesto._formato_turno(turno), turno)
            with self.assertRaises(ValueError):
                presupuesto._formato_turno(dict(turno, task_id="T1"))

    def test_cantidades_positivas_estrictas(self):
        for campo in ("permission_sequence", "cut", "estimated_tokens", "margin"):
            with self.assertRaises(ValueError):
                presupuesto._formato_turno(_turno(**{campo: True}))
            with self.assertRaises(ValueError):
                presupuesto._formato_turno(_turno(**{campo: 0}))

    def test_modelo_fuera_del_catalogo(self):
        with self.assertRaises(ValueError):
            presupuesto._validar_turno(_turno(model="otro-modelo"))


class PermisoTests(unittest.TestCase):
    def test_vigencia_usa_intervalo_semiabierto(self):
        turno = _turno()
        grant = _grant(turno, expires_at=100)
        self.assertEqual(presupuesto._vigencia_permiso(grant, turno, 50, 200), 100)
        with self.assertRaises(PermissionError):
            presupuesto._vigencia_permiso(grant, turno, 100, 200)
        with self.assertRaises(PermissionError):
            presupuesto._vigencia_permiso(grant, turno, 50, 50)

    def test_permiso_ajeno_o_corte_fuera_de_rango(self):
        turno = _turno(cut=5)
        grant = _grant(turno)
        grant["execution_id"] = "x2"
        with self.assertRaises(PermissionError):
            presupuesto._vigencia_permiso(grant, turno, 50, 200)

        grant = _grant(turno)
        grant["cut"] = 6
        with self.assertRaises(PermissionError):
            presupuesto._vigencia_permiso(grant, turno, 50, 200)

        grant = _grant(turno, request_id="Q1")
        grant["cut"] = 4
        with self.assertRaises(PermissionError):
            presupuesto._vigencia_permiso(grant, turno, 50, 200)

        grant = _grant(turno)
        grant["limits"] = dict(grant["limits"], margin=3)
        with self.assertRaises(PermissionError):
            presupuesto._vigencia_permiso(grant, turno, 50, 200)


class FondoTests(unittest.TestCase):
    def test_resumen_detecta_un_microcredito_de_diferencia(self):
        # El rechazo de otra reserva de 36 no distingue 17 de 18 disponibles.
        for incluido, retenido, disponible, gastado in (
                (69, 36, 18, 15), (200, 72, 128, 0), (72, 72, 0, 0)):
            saldo = dict(reserved_tokens=retenido // 3, spent_micros=gastado,
                         reserved_micros=retenido, available_micros=disponible)
            _verificar_importes(self, saldo, incluido, retenido, disponible)
            for campo in ("reserved_micros", "available_micros"):
                with self.subTest(incluido=incluido, campo=campo):
                    alterado = dict(saldo)
                    alterado[campo] += -1 if alterado[campo] else 1
                    with self.assertRaises(AssertionError):
                        _verificar_importes(self, alterado, incluido, retenido, disponible)

    def test_resumen_exige_el_desglose_del_saldo(self):
        saldo = dict(reserved_tokens=12, spent_micros=15, reserved_micros=36, available_micros=18)
        _verificar_importes(self, saldo, 69, 36, 18)
        for campo in ("reserved_micros", "available_micros"):
            with self.subTest(campo=campo):
                incompleto = {clave: valor for clave, valor in saldo.items() if clave != campo}
                with self.assertRaisesRegex(AssertionError, campo):
                    _verificar_importes(self, incompleto, 69, 36, 18)

    def test_saldo_agotado_exige_ceros_enteros(self):
        saldo = dict(reserved_tokens=0, spent_micros=72, reserved_micros=0, available_micros=0)
        _verificar_importes(self, saldo, 72, 0, 0)
        for campo in ("reserved_micros", "available_micros"):
            for valor in (False, 0.0, None):
                with self.subTest(campo=campo, valor=valor), self.assertRaises(AssertionError):
                    _verificar_importes(self, dict(saldo, **{campo: valor}), 72, 0, 0)

    def test_fondo_valido_y_cambios_rechazados(self):
        config, binding, grant = _fondo()
        presupuesto._contrastar_fondo(grant, config, binding=binding)

        config, binding, grant = _fondo()
        grant["daily_tokens"] = 1001
        with self.assertRaises(PermissionError):
            presupuesto._contrastar_fondo(grant, config, binding=binding)

        config, binding, grant = _fondo()
        config["daily_tokens"] = 2000
        with self.assertRaises(PermissionError):
            presupuesto._contrastar_fondo(grant, config, binding=binding)

        config, binding, grant = _fondo()
        grant.pop("models")
        with self.assertRaises(PermissionError):
            presupuesto._contrastar_fondo(grant, config, binding=binding)

        config, binding, grant = _fondo()
        grant["individual"] = {"uid-atlas": 101, "uid-nara": 200}
        with self.assertRaises(PermissionError):
            presupuesto._contrastar_fondo(grant, config, binding=binding)


class _Rechazo(Exception):
    pass


class ReservaTests(unittest.TestCase):
    @contextlib.contextmanager
    def _entorno(self, *, ahora=1000, reloj=None, vence=2000, resultado_conciliar=True):
        reloj = [ahora] if reloj is None else reloj
        book = types.SimpleNamespace(
            now=ahora,
            config={"identities": {"Atlas": "uid-atlas", "Nara": "uid-nara"}},
            project_profiles={
                "P-01": {"project_id": "P-01", "models": dict(presupuesto.PERFILES)},
            },
        )
        fundadores = types.ModuleType("servidor.agentes.fundadores")

        @contextlib.contextmanager
        def locked(pid):
            yield book, object()

        fundadores._locked_project = locked
        fundadores._estimate = lambda book, name, total, session_cap, project_id, binding: (
            {"version": "ensayo"}, 2, 20, None)
        fundadores.time = lambda: reloj[0]
        fundadores.DAY = 86400

        intentos = types.ModuleType("servidor.agentes.intentos")
        store, llamadas = {}, []

        def clave(turno):
            return (turno["project_id"], turno["request_id"], turno["run_id"], turno["phase"])

        def previa(book, turno):
            return store.get(clave(turno))

        def reclamar(book, turno, name, price, micros):
            llamadas.append((name, price, micros))
            rid = "res-%d" % len(llamadas)
            store[clave(turno)] = rid
            return rid

        intentos.reserva_previa = previa
        intentos.reclamar_fase = reclamar
        intentos.conciliar_fase = lambda book, turno, reservation_id, usage: resultado_conciliar

        contrato = types.ModuleType("servidor.agentes.contrato")
        contrato.Rejected = _Rechazo

        import servidor.agentes as paquete
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.dict(sys.modules, {
                "servidor.agentes.fundadores": fundadores,
                "servidor.agentes.intentos": intentos,
                "servidor.agentes.contrato": contrato,
            }))
            for nombre, modulo in (("fundadores", fundadores), ("intentos", intentos),
                                   ("contrato", contrato)):
                stack.enter_context(patch.object(paquete, nombre, modulo, create=True))
            stack.enter_context(patch.object(presupuesto, "_titular", lambda project, user: None))
            stack.enter_context(patch.object(
                presupuesto, "_condiciones", lambda book, pid, now=None: ""))
            def autorizar(project, turno, user, book, name, cuenta):
                self.assertIsNone(cuenta)
                return vence

            stack.enter_context(patch.object(presupuesto, "_autorizar", autorizar))
            yield {"llamadas": llamadas, "store": store, "reloj": reloj}

    def test_reserva_idempotente_y_reclamacion_unica(self):
        with self._entorno() as estado:
            turno, usuario = _turno(), object()
            primera = presupuesto.reservar(turno, user=usuario)
            segunda = presupuesto.reservar(turno, user=usuario)
            self.assertEqual(primera, {"reservation_id": "res-1", "claimed": True})
            self.assertEqual(segunda, {"reservation_id": "res-1", "claimed": False})
            self.assertEqual(len(estado["llamadas"]), 1)

    def test_rechazo_con_margen_conserva_el_motivo_sin_reclamar(self):
        with self._entorno() as estado:
            from servidor.agentes import fundadores

            for motivo in ("token_limit", "credit_limit"):
                error = _Rechazo()
                error.error = {"code": motivo}
                with self.subTest(motivo=motivo), patch.object(
                        fundadores, "_estimate", side_effect=error) as estimar:
                    with self.assertRaises(PermissionError) as rechazo:
                        presupuesto.reservar(_turno("decidir"), user=object())
                    self.assertEqual(str(rechazo.exception), motivo)
                    estimar.assert_called_once()
                    self.assertEqual(estimar.call_args.args[2], 12)
                    self.assertEqual(estado["llamadas"], [])

    def test_vigencia_se_revisa_tras_reclamar(self):
        with self._entorno(ahora=1000, reloj=[1000], vence=1000) as estado:
            with self.assertRaises(PermissionError):
                presupuesto.reservar(_turno(), user=object())
            self.assertEqual(len(estado["llamadas"]), 1)
        with self._entorno(ahora=86399, reloj=[86400], vence=200000) as estado:
            with self.assertRaises(PermissionError):
                presupuesto.reservar(_turno(), user=object())
            self.assertEqual(len(estado["llamadas"]), 1)

    def test_conciliar_valida_medicion_y_delega(self):
        with self._entorno(resultado_conciliar=True):
            turno = _turno()
            usage = {"input_tokens": 4, "cache_tokens": 1, "output_tokens": 7}
            self.assertIs(
                presupuesto.conciliar(turno, reservation_id="res-1", usage=usage), True)
            with self.assertRaises(ValueError):
                presupuesto.conciliar(
                    turno, reservation_id="res-1", usage=dict(usage, output_tokens=True))
            with self.assertRaises(ValueError):
                presupuesto.conciliar(
                    turno, reservation_id="res-1", usage=dict(usage, extra=1))


class ConciliacionPostgresTests(unittest.TestCase):
    def _ejecutar_etapas(self, *etapas):
        from herramientas import postgresql as pg

        with tempfile.TemporaryDirectory(prefix="p11-") as folder:
            root = Path(folder)
            cluster = pg.Cluster(root)
            pg.require("pg_ctl", "psql")
            pg.check_socket(root)
            cluster.prepare()
            try:
                self.assertTrue(cluster.start())
                for stage in etapas:
                    child = subprocess.run(
                        [sys.executable, "-B", "-W", "error", "-m", "pruebas.test_conciliacion_real",
                         "--privado", folder, stage], cwd=pg.ROOT, timeout=60, capture_output=True,
                        text=True, env={"PATH": os.defpath, "TMPDIR": folder, "HOME": str(cluster.home),
                                        "LA_HORDA_SOLO_FICTICIOS": "1"})
                    self.assertEqual(child.returncode, 0, f"Etapa {stage}\n{child.stderr}")
                    self.assertIn(f"P11 · {stage} · completada", child.stdout)
            finally:
                cluster.stop()

    def test_carrera_reinicio_cortes_y_fondo_comun(self):
        self._ejecutar_etapas("reservar", "recuperar")

    def test_carrera_con_saldo_suficiente(self):
        self._ejecutar_etapas("holgado")

    def test_dos_reservas_agotan_exactamente_el_saldo_comun(self):
        self._ejecutar_etapas("exacto")

    def test_limites_por_modelo_y_proyecto_del_mismo_titular(self):
        self._ejecutar_etapas("limites")


def _carrera(check, turnos, user):
    """Observar a una reserva bloqueada por la otra dentro de reservar()."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, Event
    from time import monotonic, sleep
    from django.db import connection

    entrada = Barrier(2, timeout=8)
    espera = Event()
    pids = [None, None]
    connection.close()

    def competir(i):
        primer_bloqueo = True

        def observar(execute, sql, params, many, context):
            nonlocal primer_bloqueo
            # Sin transacción de control. Ambas sesiones llegan a la toma
            # del fondo en sus propias transacciones durables.
            if (not primer_bloqueo or "agentes_founderfund" not in sql.lower()
                    or "UPDATE" not in sql.upper()):
                return execute(sql, params, many, context)
            primer_bloqueo = False
            entrada.wait()
            check.assertNotEqual(*pids)
            resultado = execute(sql, params, many, context)
            if not espera.is_set():
                # La primera sesión conserva la fila hasta que PostgreSQL
                # confirma que es ella quien bloquea a la segunda.
                limite = monotonic() + 6
                with connection.cursor() as cursor:
                    while True:
                        cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))",
                                       [pids[1 - i]])
                        if cursor.fetchone()[0]:
                            espera.set()
                            break
                        if monotonic() >= limite:
                            check.fail("No se observó la espera de la otra reserva por el fondo")
                        sleep(0.02)
            return resultado

        try:
            with connection.cursor() as cursor:
                cursor.execute("SET statement_timeout = '12s'")
                cursor.execute("SELECT pg_backend_pid()")
                pids[i], = cursor.fetchone()
            with connection.execute_wrapper(observar):
                try:
                    return presupuesto.reservar(turnos[i], user=user)
                except PermissionError as exc:
                    return exc
        finally:
            connection.close()

    with ThreadPoolExecutor(2) as pool:
        resultados = list(pool.map(competir, range(2)))
    check.assertTrue(espera.is_set(), "Las reservas no compitieron por la fila del fondo")
    return resultados


def _limites_por_modelo(check, proyectos):
    from servidor.agentes import catalogo

    # Una misma identidad aparece en los dos proyectos. La retención
    # incluye el margen y solo se sustituye por el consumo confirmado.
    modelos = presupuesto.perfiles()
    runs, settled = {}, {}
    for i, proyecto in enumerate(proyectos):
        for j, (nombre, modelo) in enumerate(modelos.items()):
            clave = (i, j)
            runs[clave] = dict(project_id=proyecto.pk, model=modelo, agent_id="id-" + nombre,
                               reserved_tokens=100_000_000 - 10 * i - j)

    def disponibles():
        return [[catalogo.remaining_tokens(m, p.pk, runs, settled) for m in modelos.values()]
                for p in proyectos]

    check.assertEqual(disponibles(), [[0, 1], [10, 11]])
    settled[0, 0] = dict(tokens=7)
    check.assertEqual(disponibles(), [[99_999_993, 1], [10, 11]])


def _simular_timeout(check, turno, reserva, *, transporte):
    if not reserva["claimed"]:
        return
    with check.assertRaises(TimeoutError):
        transporte(dict(request_id=turno["request_id"], model=turno["model"],
                        messages=[dict(role="user", content="Ensayo")], max_tokens=2))
    presupuesto.conciliar(turno, reservation_id=reserva["reservation_id"], usage=None)


def _privado(root, stage):
    from time import time
    from django.core.management import call_command
    from django.db import connection
    from pruebas.portal_case import _configure

    check = unittest.TestCase()
    check.assertEqual(os.environ["LA_HORDA_SOLO_FICTICIOS"], "1")
    check.assertIn(stage, ("reservar", "recuperar", "holgado", "exacto", "limites"))
    _configure(root, engine="postgresql")
    check.assertEqual(connection.vendor, "postgresql")
    # Comprobar el socket antes de abrir la primera conexión de Django.
    socket_dir = Path(connection.settings_dict["HOST"])
    check.assertTrue(socket_dir.is_absolute() and socket_dir.resolve().is_relative_to(root.resolve()))
    # Solo el segundo proceso de la prueba de reinicio reutiliza el esquema.
    nueva_base = stage != "recuperar"
    if nueva_base:
        check.assertFalse(connection.introspection.table_names())
        call_command("migrate", verbosity=0)
    from pruebas.round_case import sample_admin
    from servidor import administracion
    from servidor.administracion.models import Project
    from servidor.administracion.proyectos import activate
    from servidor.agentes import catalogo, fundadores, mercado
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    user = sample_admin()
    modelos = presupuesto.perfiles()
    ids = {name: "id-" + name for name in catalogo.FOUNDERS}
    individual = {ids[name]: 100 for name in modelos}
    precio = dict(version="ensayo", input=2, cache=1, output=3)
    tarifas = {modelo: precio for modelo in modelos.values()}
    now = int(time())
    if nueva_base:
        proyectos = [activate(user=user, question=f"¿Qué longitud tiene el tramo ficticio {i}?")
                     for i in (1, 2)]
        # connect abre su propia transacción durable. No admite otra exterior.
        incluido = {"reservar": 69, "holgado": 200, "exacto": 72, "limites": 200}[stage]
        fundadores.connect(user=user, daily_tokens=200, included_micros=incluido, included_only=True,
                           identities=ids, individual=individual, reason="Ensayo de conciliación",
                           rates={m: precio for m in catalogo.profiles().values()},
                           period_start=now - 1, period_end=now + 86400)
        connect = FounderEvent.objects.get(kind="connect")
        check.assertEqual(connect.data["individual"], individual)
        for i, proyecto in enumerate(proyectos, 1):
            FounderEvent.objects.create(
                sequence=connect.sequence + i, kind="project_profiles", actor_id=connect.actor_id,
                reason="Perfiles ficticios", data=dict(at=connect.data["at"], project_id=proyecto.pk,
                                                       models=modelos, rates=tarifas,
                                                       period_start=connect.data["period_start"]))
    else:
        inicio = FounderEvent.objects.get(kind="start")
        primero = Project.objects.get(pk=inicio.data["project_id"])
        proyectos = [primero, Project.objects.exclude(pk=primero.pk).get()]
    config = FounderEvent.objects.get(kind="connect").data
    fin = config["period_end"]
    referencias = {(m, precio["version"]): dict(provider="ficticio", rate=precio,
                                               start=config["period_start"], end=fin) for m in tarifas}
    tarjetas = [dict(name=n, agent_id=ids[n], model=m, expires_at=fin) for n, m in modelos.items()]
    permisos = {}

    def turno(proyecto, fase, nombre, numero):
        corte = timeline(proyecto.pk).values_list("sequence", flat=True).last()
        t = _turno(fase, project_id=proyecto.pk, event_id=proyecto.root_id, cut=corte,
                   execution_id="ejecucion-" + str(numero), agent_id=ids[nombre], model=modelos[nombre],
                   request_id="solicitud-" + str(numero), run_id="llamada-" + str(numero))
        permisos[proyecto.pk] = _grant(t, models=modelos, daily_tokens=200, individual=individual,
                                      period_start=config["period_start"], period_end=fin)
        return t

    def permiso(pid, eid, *, user):
        grant = permisos.get(pid)
        return grant if grant and grant["event_id"] == eid else None

    # La oferta ficticia pertenece únicamente al segundo proyecto. La
    # contabilidad se ejercita sin abrir una ronda ni depositar originales.
    destino = proyectos[1]
    tarea = dict(task_id="T1", task_version="t1", question_id="P1",
                 event_id=destino.root_id, target_version="V1")

    def ofertas(pid, ahora):
        return ({"T1": tarea} if pid == destino.pk and ahora < fin else {}), {}, {}

    def validar(proyecto, oferta, version):
        check.assertEqual((proyecto.pk, oferta, version), (destino.pk, tarea, "t1"))

    acreditacion = types.SimpleNamespace(permiso=permiso, presencia=lambda pid, *, user: tarjetas)
    try:
        with patch.object(catalogo, "PROVIDER_RATES", referencias), \
                patch.object(mercado, "_state", ofertas), patch.object(mercado, "_validate_task", validar), \
                patch.object(administracion, "activacion_real", acreditacion, create=True):
            if stage == "limites":
                _limites_persistidos(check, user, proyectos, turno)
            elif stage == "reservar":
                _limites_por_modelo(check, proyectos)
                t = turno(proyectos[0], "criticar", "Atlas", 1)
                with patch.object(catalogo, "PROVIDER_RATES", {}):
                    with check.assertRaisesRegex(PermissionError, "unverified_rate"):
                        presupuesto.reservar(t, user=user)
                check.assertFalse(FounderEvent.objects.filter(kind="start").exists())
                a, b = _carrera(check, [t, t], user)
                for resultado in (a, b):
                    check.assertIsInstance(resultado, dict, str(resultado))
                check.assertCountEqual([a["claimed"], b["claimed"]], [True, False])
                check.assertEqual(a["reservation_id"], b["reservation_id"])
                transporte = Mock(side_effect=TimeoutError)
                for reserva in (a, b):
                    _simular_timeout(check, t, reserva, transporte=transporte)
                transporte.assert_called_once()
                _verificar_fondo(check, user, reservado=12, confirmado=0, gastado=0,
                                 retenido=36, disponible=33)
            elif stage in ("holgado", "exacto"):
                candidatos = [turno(proyectos[0], "decidir", "Nara", 1),
                              turno(proyectos[1], "proponer", "Atlas", 2)]
                # Sin retenciones, solo el crédito limita estas dos estimaciones.
                motivo_saldo = _verificar_tope(check, candidatos[0], incluido // 3)
                resultados = _carrera(check, candidatos, user)
                for resultado in resultados:
                    check.assertIsInstance(resultado, dict, repr(resultado))
                    check.assertIs(resultado["claimed"], True)
                check.assertNotEqual(resultados[0]["reservation_id"],
                                     resultados[1]["reservation_id"])
                _comprobar_saldo(check, user, candidatos, resultados,
                                 reservado=24, confirmado=0, gastado=0, retenido=72,
                                 disponible=128 if stage == "holgado" else 0)
                _medir_reservas(check, user, candidatos, resultados, stage, motivo_saldo)
            else:
                _recuperar(check, user, proyectos, inicio.data, turno)
    finally:
        connection.close()
    print(f"P11 · {stage} · completada")


def _verificar_fondo(check, user, *, reservado, confirmado, gastado, retenido, disponible):
    """Reproducir el único periodo ficticio desde los asientos, sin consultar las fases."""
    from servidor.agentes import fundadores
    from servidor.agentes.models import FounderEvent

    incluido = FounderEvent.objects.get(kind="connect").data["included_micros"]
    pendientes = {}
    liquidados = set()
    coste = tokens = 0
    for movimiento in FounderEvent.objects.filter(kind__in=("start", "settle")).order_by("sequence"):
        datos = movimiento.data
        run = datos["run_id"]
        check.assertNotIn(run, liquidados)
        if movimiento.kind == "start":
            check.assertNotIn(run, pendientes)
            pendientes[run] = datos
        else:
            check.assertIn(run, pendientes)
            origen = pendientes.pop(run)
            for clave in ("reservation_id", "project_id", "agent_id"):
                check.assertEqual(datos[clave], origen[clave])
            liquidados.add(run)
            coste += datos["micros"]
            tokens += datos["tokens"]
    retenciones = sum(d["reserved_micros"] for d in pendientes.values())
    check.assertEqual(sum(d["reserved_tokens"] for d in pendientes.values()), reservado)
    check.assertEqual((tokens, coste), (confirmado, gastado))
    check.assertEqual(retenciones, retenido)
    check.assertEqual(incluido - coste - retenciones, disponible)

    saldo = fundadores.summary(user=user)
    check.assertEqual((saldo["reserved_tokens"], saldo["confirmed_tokens"], saldo["spent_micros"]),
                      (reservado, confirmado, gastado))
    _verificar_importes(check, saldo, incluido, retenido, disponible)


def _verificar_importes(check, saldo, incluido, retenido, disponible):
    # La plantilla ficticia usa el mismo máximo de tres en los dos modelos.
    # Calcular el saldo desde tokens y gasto antes de contrastar el desglose.
    coste_reservas = saldo["reserved_tokens"] * 3
    check.assertEqual(coste_reservas, retenido)
    check.assertEqual(incluido - saldo["spent_micros"] - coste_reservas, disponible)
    for campo, esperado in (("reserved_micros", retenido), ("available_micros", disponible)):
        check.assertIn(campo, saldo)
        check.assertIs(type(saldo[campo]), int)
        check.assertEqual(saldo[campo], esperado)


def _verificar_tope(check, turno, limite):
    """Probar ambos lados del límite y recoger el código que usa el libro."""
    from servidor.agentes import fundadores
    from servidor.agentes.contrato import Rejected

    pid = turno["project_id"]
    nombre, = (n for n, m in presupuesto.perfiles().items() if m == turno["model"])
    with fundadores._locked_project(pid) as (libro, _):
        def estimar(total):
            return fundadores._estimate(libro, nombre, total, session_cap=total,
                                         project_id=pid, binding=libro.project_profiles[pid])

        # La mayor tarifa ficticia es de tres microcréditos por token.
        check.assertEqual(estimar(limite)[2], limite * 3)
        with check.assertRaises(Rejected) as rechazo:
            estimar(limite + 1)
        motivo = rechazo.exception.error["code"]
        check.assertIs(type(motivo), str)
        check.assertTrue(motivo.strip())
        return motivo


def _limites_persistidos(check, user, proyectos, turno):
    """Cuatro consumos distintos en el mismo periodo y con las mismas identidades."""
    from servidor.agentes import catalogo, consumo
    from servidor.investigacion.acciones import timeline

    primero, segundo = proyectos
    check.assertNotEqual(primero.pk, segundo.pk)
    check.assertEqual(primero.root.author_id, segundo.root.author_id)
    for corte in (None, False, True, 0, -1, "1", 1.0):
        with check.assertRaises(ValueError):
            consumo.por_fase_en_corte(primero.pk, corte)

    def lectura(pid):
        corte = timeline(pid).values_list("sequence", flat=True).last()
        return corte, consumo.por_fase_en_corte(pid, corte)

    casos = ((primero, "Atlas", "criticar", 7), (primero, "Nara", "decidir", 8),
             (segundo, "Atlas", "criticar", 9), (segundo, "Nara", "decidir", 10))
    turnos = []
    with patch.object(catalogo, "MODEL_TOKEN_LIMITS", dict.fromkeys(presupuesto.perfiles().values(), 18)):
        for numero, (proyecto, perfil, fase, tokens) in enumerate(casos, 1):
            t = turno(proyecto, fase, perfil, numero)
            pid = proyecto.pk
            otro = segundo.pk if pid == primero.pk else primero.pk
            paralelo = lectura(otro)
            previo = consumo.por_fase_en_corte(pid, t["cut"])
            check.assertNotIn(fase, previo)
            reserva = presupuesto.reservar(t, user=user)
            check.assertIs(reserva["claimed"], True)
            corte, pendiente = lectura(pid)
            check.assertGreater(corte, t["cut"])
            fila = pendiente[fase]
            check.assertEqual((fila["runs"], fila["unknown_runs"], fila["reserved_tokens"],
                               fila["reserved_micros"], fila["spent_micros"]), (1, 1, 12, 36, 0))
            uso = dict(input_tokens=1, cache_tokens=tokens - 2, output_tokens=1)
            check.assertIs(presupuesto.conciliar(t, reservation_id=reserva["reservation_id"],
                                                 usage=uso), True)
            fin, medido = lectura(pid)
            check.assertGreater(fin, corte)
            check.assertEqual(consumo.por_fase_en_corte(pid, t["cut"]), previo)
            check.assertEqual(consumo.por_fase_en_corte(pid, corte), pendiente)
            check.assertEqual(lectura(otro), paralelo)
            fila = medido.pop(fase)
            check.assertEqual(medido, previo)
            check.assertEqual((fila["runs"], fila["reconciled_runs"], fila["measured"],
                               fila["spent_micros"], fila["reserved_tokens"], fila["reserved_micros"]),
                              (1, 1, tokens, tokens + 3, 0, 0))
            turnos.append(t)
        for t, limite in zip(turnos, (11, 10, 9, 8), strict=True):
            check.assertEqual(_verificar_tope(check, t, limite), "token_limit")
    _verificar_fondo(check, user, reservado=0, confirmado=34, gastado=46, retenido=0, disponible=154)


def _medir_reservas(check, user, candidatos, resultados, stage, motivo_saldo):
    """Cada liquidación libera su retención sin reescribir los cortes anteriores."""
    from servidor.agentes import consumo
    from servidor.investigacion.acciones import timeline

    nara, atlas = candidatos
    pid = nara["project_id"]
    otro = atlas["project_id"]

    def corte(proyecto):
        return timeline(proyecto).values_list("sequence", flat=True).last()

    antes, paralelo = corte(pid), corte(otro)
    for t in candidatos:
        check.assertEqual(consumo.por_fase_en_corte(t["project_id"], t["cut"]), {})
    historial = consumo.por_fase_en_corte(pid, antes)
    pendiente = consumo.por_fase_en_corte(otro, paralelo)
    # Tras liberar 36, dejar un múltiplo exacto de tres para probar el límite.
    holgado = stage == "holgado"
    uso = dict(input_tokens=1, cache_tokens=0 if holgado else 1, output_tokens=0)
    coste, disponible = (2, 162) if holgado else (3, 33)
    rid = resultados[0]["reservation_id"]
    check.assertIs(presupuesto.conciliar(nara, reservation_id=rid, usage=uso), True)
    despues = corte(pid)
    check.assertGreater(despues, antes)
    check.assertEqual(consumo.por_fase_en_corte(pid, antes), historial)
    check.assertEqual(corte(otro), paralelo)
    check.assertEqual(consumo.por_fase_en_corte(otro, paralelo), pendiente)
    medido = consumo.por_fase_en_corte(pid, despues)["decidir"]
    check.assertEqual((medido["reconciled_runs"], medido["measured"], medido["spent_micros"],
                       medido["reserved_tokens"], medido["reserved_micros"]),
                      (1, sum(uso.values()), coste, 0, 0))
    _verificar_fondo(check, user, reservado=12, confirmado=sum(uso.values()), gastado=coste,
                     retenido=36, disponible=disponible)
    check.assertEqual(_verificar_tope(check, nara, 54 if holgado else 11), motivo_saldo)

    uso_atlas = dict(input_tokens=3, cache_tokens=2, output_tokens=1)
    rid_atlas = resultados[1]["reservation_id"]
    check.assertIs(presupuesto.conciliar(atlas, reservation_id=rid_atlas, usage=uso_atlas), True)
    final = corte(otro)
    check.assertGreater(final, paralelo)
    check.assertIs(presupuesto.conciliar(atlas, reservation_id=rid_atlas, usage=uso_atlas), False)
    check.assertEqual((corte(pid), corte(otro)), (despues, final))
    check.assertEqual(consumo.por_fase_en_corte(pid, antes), historial)
    check.assertEqual(consumo.por_fase_en_corte(pid, despues), {"decidir": medido})
    check.assertEqual(consumo.por_fase_en_corte(otro, paralelo), pendiente)
    propuesta = consumo.por_fase_en_corte(otro, final)["proponer"]
    check.assertEqual((propuesta["runs"], propuesta["reconciled_runs"], propuesta["measured"],
                       propuesta["spent_micros"], propuesta["reserved_tokens"],
                       propuesta["reserved_micros"]), (1, 1, 6, 11, 0, 0))
    _verificar_fondo(check, user, reservado=0, confirmado=sum(uso.values()) + 6, gastado=coste + 11,
                     retenido=0, disponible=187 if holgado else 58)
    check.assertEqual(_verificar_tope(check, nara, 62 if holgado else 19), motivo_saldo)


def _recuperar(check, user, proyectos, inicio, turno):
    from servidor.agentes import catalogo, consumo, intentos
    from servidor.agentes.models import FounderAttempt, FounderEvent
    from servidor.investigacion.acciones import timeline

    primero, segundo = proyectos
    t, rid = inicio["turno"], inicio["reservation_id"]
    uso = dict(input_tokens=4, cache_tokens=1, output_tokens=2)
    check.assertEqual(FounderAttempt.objects.get().state, "incierto")
    recuperada = presupuesto.reservar(t, user=user)
    check.assertEqual(recuperada, dict(reservation_id=rid, claimed=False))
    check.assertIs(recuperada["claimed"], False)
    transporte = Mock(side_effect=TimeoutError)
    _simular_timeout(check, t, recuperada, transporte=transporte)
    transporte.assert_not_called()
    antes = timeline(primero.pk).values_list("sequence", flat=True).last()
    check.assertEqual(consumo.por_fase_en_corte(primero.pk, t["cut"]), {})
    retenido = consumo.por_fase_en_corte(primero.pk, antes)["criticar"]
    check.assertEqual((retenido["reserved_tokens"], retenido["reserved_micros"],
                       retenido["pending_runs"], retenido["measured"]), (12, 36, 1, 0))
    with patch.object(intentos, "_corresponde", return_value=False), check.assertRaises(ValueError):
        consumo.coverage_at_cut(primero.pk, antes)
    conciliar = intentos.conciliar_fase

    def interrumpir(*args):
        check.assertIs(conciliar(*args), True)
        raise InterruptedError

    with patch.object(intentos, "conciliar_fase", interrumpir), check.assertRaises(InterruptedError):
        presupuesto.conciliar(t, reservation_id=rid, usage=uso)
    check.assertFalse(FounderEvent.objects.filter(kind="settle").exists())
    check.assertEqual(timeline(primero.pk).values_list("sequence", flat=True).last(), antes)
    check.assertIsNone(FounderAttempt.objects.get().reconciled_at)
    _verificar_fondo(check, user, reservado=12, confirmado=0, gastado=0, retenido=36, disponible=33)
    check.assertIs(presupuesto.conciliar(t, reservation_id=rid, usage=uso), True)
    check.assertIs(presupuesto.conciliar(t, reservation_id=rid, usage=uso), False)
    with check.assertRaises(ValueError):
        presupuesto.conciliar(t, reservation_id=rid, usage=dict(uso, cache_tokens=2))
    despues = timeline(primero.pk).values_list("sequence", flat=True).last()
    check.assertGreater(despues, antes)
    check.assertEqual(consumo.por_fase_en_corte(primero.pk, antes)["criticar"], retenido)
    medido = consumo.por_fase_en_corte(primero.pk, despues)["criticar"]
    check.assertEqual((medido["reserved_tokens"], medido["reserved_micros"], medido["pending_runs"],
                       medido["measured"], medido["spent_micros"]), (0, 0, 0, 7, 15))
    _verificar_fondo(check, user, reservado=0, confirmado=7, gastado=15, retenido=0, disponible=54)
    for corte, pendientes, tokens, reserva in ((antes, {primero.root_id}, 0, 12), (despues, set(), 7, 0)):
        lectura, pendientes_reales, sin_informe = consumo.coverage_and_pending_at_cut(primero.pk, corte)
        check.assertEqual((pendientes_reales, sin_informe), (pendientes, set()))
        check.assertEqual(lectura["founders"]["measured"], tokens)
        check.assertEqual(lectura["founder_reserved_tokens"], reserva)

    # Antes de reducir el techo por modelo, 54 microcréditos financian
    # 18 tokens. Aislar el motivo contable sin asumir un código del piloto.
    motivo_saldo = _verificar_tope(check, t, 18)
    # Acercar el techo al consumo observado. En el primer proyecto Atlas
    # dispone de 11 tokens, que cubren los 10 estimados pero no el margen.
    with patch.object(catalogo, "MODEL_TOKEN_LIMITS", dict.fromkeys(presupuesto.perfiles().values(), 18)):
        excedido = turno(primero, "decidir", "Atlas", 4)
        with check.assertRaises(PermissionError) as rechazo:
            presupuesto.reservar(excedido, user=user)
        check.assertEqual(str(rechazo.exception), "token_limit")
        check.assertEqual(FounderAttempt.objects.count(), 1)
        # Quedan 54 microcréditos. Cada proyecto podría retener 36 por
        # separado, pero el saldo común no permite confirmar ambos a la vez.
        candidatos = [turno(primero, "decidir", "Nara", 2), turno(segundo, "proponer", "Atlas", 3)]
        resultados = _carrera(check, candidatos, user)
        _liquidar_carrera(check, user, candidatos, resultados, motivo_saldo)
    _verificar_fondo(check, user, reservado=0, confirmado=17, gastado=36, retenido=0, disponible=33)
    for proyecto, fases in ((primero, {"criticar": (7, 15), "decidir": (4, 10)}),
                             (segundo, {"proponer": (6, 11)})):
        historial = timeline(proyecto.pk)
        corte = historial.values_list("sequence", flat=True).last()
        detalle = consumo.por_fase_en_corte(proyecto.pk, corte)
        check.assertEqual(detalle.keys(), fases.keys())
        for fase, (tokens, coste) in fases.items():
            fila = detalle[fase]
            check.assertEqual((fila["runs"], fila["measured"], fila["spent_micros"],
                               fila["reserved_tokens"]), (1, tokens, coste, 0))
        check.assertEqual(consumo.coverage(proyecto.pk)["founders"]["measured"],
                          sum(tokens for tokens, _ in fases.values()))
        check.assertFalse(historial.filter(kind__in=("market.reserve", "planning.receipt")).exists())
    check.assertEqual(FounderAttempt.objects.count(), 3)
    for kind in ("start", "settle"):
        check.assertEqual(FounderEvent.objects.filter(kind=kind).count(), 3)


def _comprobar_saldo(check, user, candidatos, resultados, *, reservado, confirmado, gastado,
                     retenido, disponible):
    """Contrastar el fondo común con las retenciones visibles en ambos proyectos."""
    from servidor.agentes import consumo
    from servidor.agentes.models import FounderAttempt, FounderEvent
    from servidor.investigacion.acciones import timeline

    tokens = micros = gasto_fases = 0
    for turno, resultado in zip(candidatos, resultados, strict=True):
        pid = turno["project_id"]
        corte = timeline(pid).values_list("sequence", flat=True).last()
        fases = consumo.por_fase_en_corte(pid, corte)
        intento = FounderAttempt.objects.filter(request_id=turno["request_id"])
        asientos = FounderEvent.objects.filter(kind="start", data__run_id=turno["run_id"])
        if isinstance(resultado, PermissionError):
            check.assertFalse(intento.exists())
            check.assertFalse(asientos.exists())
            check.assertEqual(corte, turno["cut"])
            check.assertNotIn(turno["phase"], fases)
        else:
            guardado = intento.get()
            check.assertEqual((guardado.project_id, guardado.holder_id, guardado.run_id,
                               guardado.reservation_id, guardado.reconciled_at),
                              (pid, turno["agent_id"], turno["run_id"], resultado["reservation_id"], None))
            inicio = asientos.get()
            check.assertEqual(inicio.data["turno"], turno)
            check.assertEqual(inicio.data["reservation_id"], resultado["reservation_id"])
            fila = fases[turno["phase"]]
            check.assertEqual((fila["pending_runs"], fila["reserved_tokens"],
                               fila["reserved_micros"]), (1, 12, 36))
        tokens += sum(fila["reserved_tokens"] for fila in fases.values())
        micros += sum(fila["reserved_micros"] for fila in fases.values())
        gasto_fases += sum(fila["spent_micros"] for fila in fases.values())

    check.assertEqual(tokens, reservado)
    check.assertEqual(micros, retenido)
    check.assertEqual(gasto_fases, gastado)
    _verificar_fondo(check, user, reservado=reservado, confirmado=confirmado, gastado=gastado,
                     retenido=retenido, disponible=disponible)
    incluido = FounderEvent.objects.get(kind="connect").data["included_micros"]
    check.assertEqual(incluido - gasto_fases - micros, disponible)


def _liquidar_carrera(check, user, candidatos, resultados, motivo_saldo):
    exitos = [i for i, r in enumerate(resultados) if isinstance(r, dict)]
    check.assertEqual(len(exitos), 1, resultados)
    ganador, = exitos
    check.assertIs(resultados[ganador]["claimed"], True)
    perdedor = resultados[1 - ganador]
    check.assertIsInstance(perdedor, PermissionError)
    check.assertEqual(str(perdedor), motivo_saldo)
    _comprobar_saldo(check, user, candidatos, resultados,
                     reservado=12, confirmado=7, gastado=15, retenido=36, disponible=18)
    check.assertEqual(_verificar_tope(check, candidatos[1 - ganador], 6), motivo_saldo)
    usos = {"decidir": dict(input_tokens=2, cache_tokens=0, output_tokens=2),
            "proponer": dict(input_tokens=3, cache_tokens=2, output_tokens=1)}
    for i in (ganador, 1 - ganador):
        actual = candidatos[i]
        reserva = resultados[i] if i == ganador else presupuesto.reservar(actual, user=user)
        check.assertIs(reserva["claimed"], True)
        check.assertIs(presupuesto.conciliar(actual, reservation_id=reserva["reservation_id"],
                                             usage=usos[actual["phase"]]), True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--privado"]:
        _privado(Path(sys.argv[2]), sys.argv[3])
    else:
        unittest.main()

