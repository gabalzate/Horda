"""La Horda · Pruebas sin transporte. Django solo se configura en el hijo."""
import subprocess
import sys
import unittest

from servidor.agentes import presupuesto_real as pr


BASE = {
    "project_id": "P1",
    "event_id": "E1",
    "question_id": "Q1",
    "target_version": "V1",
    "execution_id": "X1",
    "permission_sequence": 1,
    "cut": 1,
    "agent_id": "Atlas",
    "model": "deepseek-v4-flash",
    "phase": "proponer",
    "request_id": "R1",
    "run_id": "U1",
    "estimated_tokens": 100,
    "margin": 10,
    "task_id": "T1",
    "task_version": "t1",
}


class PruebasPresupuestoReal(unittest.TestCase):
    def test_perfiles_esperados(self):
        self.assertEqual(pr.perfiles(), {"Atlas": "deepseek-v4-flash", "Nara": "qwen4-max"})
        copia = pr.perfiles()
        copia["Atlas"] = "otro"
        self.assertEqual(pr.perfiles()["Atlas"], "deepseek-v4-flash")

    def test_turno_valido(self):
        self.assertEqual(pr._validar_turno(BASE)["agent_id"], "Atlas")

    def test_rechaza_campo_extra(self):
        turno = dict(BASE, extra="no")
        with self.assertRaises(ValueError):
            pr._validar_turno(turno)

    def test_rechaza_booleano_como_entero(self):
        turno = dict(BASE, cut=True)
        with self.assertRaises(ValueError):
            pr._validar_turno(turno)

    def test_rechaza_fase_desconocida(self):
        turno = dict(BASE, phase="publicar")
        with self.assertRaises(ValueError):
            pr._validar_turno(turno)

    def test_proponer_exige_tarea(self):
        turno = dict(BASE)
        turno.pop("task_id")
        with self.assertRaises(ValueError):
            pr._validar_turno(turno)

    def test_criticar_rechaza_tarea(self):
        turno = dict(BASE, phase="criticar")
        with self.assertRaises(ValueError):
            pr._validar_turno(turno)

    def test_modelo_fuera_del_catalogo(self):
        for modelo in ("otro", "", None, True, []):
            with self.subTest(modelo=modelo), self.assertRaises(ValueError):
                pr._validar_turno(dict(BASE, model=modelo))

    def test_identificador_opaco_puede_coincidir_con_nombre_de_perfil(self):
        for agent_id, model in (("Nara", "deepseek-v4-flash"), ("Atlas", "qwen4-max")):
            turno = dict(BASE, agent_id=agent_id, model=model)
            self.assertEqual(pr._validar_turno(turno), turno)

    def test_contraste_exige_configuracion_completa_y_periodo_vigente(self):
        config = {"period_start": 100, "period_end": 200, "daily_tokens": 300,
                  "individual": {"id-A": 150, "id-N": 150},
                  "identities": {"Atlas": "id-A", "Nara": "id-N"}}
        completa = {"period_start": 100, "period_end": 200, "daily_tokens": 300,
                    "models": pr.perfiles(),
                    "individual": {"id-A": 150, "id-N": 150}}
        self.assertIsNone(pr._contrastar_fondo(completa, config))
        for campo in ("period_start", "period_end", "daily_tokens", "models", "individual"):
            incompleta = {k: v for k, v in completa.items() if k != campo}
            with self.subTest(falta=campo), self.assertRaises(PermissionError):
                pr._contrastar_fondo(incompleta, config)
        with self.assertRaises(PermissionError):
            pr._contrastar_fondo(dict(completa, period_start=0, period_end=100), config)
        for cambio in (dict(daily_tokens=301), dict(models={"Atlas": "otro"}),
                       dict(individual={"id-A": 150})):
            with self.subTest(cambio=cambio), self.assertRaises(PermissionError):
                pr._contrastar_fondo(dict(completa, **cambio), config)

    def test_comprobar_rechaza_proyecto_vacio(self):
        with self.assertRaises(ValueError):
            pr.comprobar("", user="titular")

    def test_comprobar_rechaza_sin_titular(self):
        with self.assertRaises(PermissionError):
            pr.comprobar("P1", user="")

    def test_reservar_valida_antes_de_tocar_datos(self):
        turno = dict(BASE, phase="desconocida")
        with self.assertRaises(ValueError):
            pr.reservar(turno, user="titular")

    def test_conciliar_rechaza_uso_con_campos_extra(self):
        turno = dict(BASE, phase="decidir")
        turno.pop("task_id")
        turno.pop("task_version")
        with self.assertRaises(ValueError):
            pr.conciliar(turno, reservation_id="X1", usage={
                "input_tokens": 1, "cache_tokens": 0, "output_tokens": 2, "extra": 3})

    def test_conciliar_rechaza_reserva_vacia(self):
        turno = dict(BASE, phase="decidir")
        turno.pop("task_id")
        turno.pop("task_version")
        with self.assertRaises(ValueError):
            pr.conciliar(turno, reservation_id="", usage={
                "input_tokens": 1, "cache_tokens": 0, "output_tokens": 2})

    def test_identidad_opaca_y_formato_estricto(self):
        turno = dict(BASE, agent_id="agente-ficticio")
        self.assertEqual(pr._validar_turno(turno), turno)
        for cambio in (dict(phase=[]), dict(margin=False), dict(margin=0),
                       dict(estimated_tokens=1.5), dict(permission_sequence=True),
                       dict(task_version=""), dict(model="otro")):
            with self.subTest(cambio=cambio), self.assertRaises(ValueError):
                pr.reservar(dict(turno, **cambio), user="titular")
        for invalido in (True, -1, "0", None):
            with self.subTest(valor=invalido), self.assertRaises(ValueError):
                pr.conciliar(turno, reservation_id="reserva", usage=dict(
                    input_tokens=1, cache_tokens=invalido, output_tokens=2))

    def test_libro_compartido_en_proceso_privado(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado; _libro_privado()"],
                       check=True, timeout=60)

    def test_reserva_y_deposito_duraderos_del_motor(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _con_historial, _motor; "
                        "_libro_privado(lambda case: _con_historial(case, _motor))"], check=True, timeout=60)

    def test_proyectos_compiten_por_el_fondo_y_conservan_sus_topes(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _competencia; "
                        "_libro_privado(_competencia)"], check=True, timeout=60)

    def test_permiso_no_amplia_la_tarea_ni_el_plazo(self):
        limites = dict(estimated_tokens=100, margin=10)
        permiso = dict(BASE, limits=limites, expires_at=50)
        self.assertEqual(pr._vigencia_permiso(permiso, BASE, 49, 60), 50)
        self.assertEqual(pr._vigencia_permiso(permiso, BASE, 39, 40), 40)
        for cambio in (dict(expires_at=49), dict(expires_at=True), dict(agent_id="otro"),
                       dict(task_version="t2"), dict(task_id="otra"), dict(model="otro"),
                       dict(phase="decidir"), dict(margin=11), dict(limits=dict(limites, margin=False))):
            with self.subTest(cambio=cambio), self.assertRaises(PermissionError):
                pr._vigencia_permiso(dict(permiso, **cambio), BASE, 49, 60)

    def test_permiso_con_tarea_no_ampara_critica_ni_decision(self):
        turno = {k: v for k, v in BASE.items() if k not in ("task_id", "task_version")}
        limites = dict(estimated_tokens=100, margin=10)
        for phase in ("criticar", "decidir"):
            actual = dict(turno, phase=phase)
            permiso = dict(actual, limits=limites, expires_at=50)
            self.assertEqual(pr._vigencia_permiso(permiso, actual, 49, 60), 50)
            for extra in ({"task_id": "T1"}, {"task_version": "t1"}):
                with self.subTest(phase=phase, extra=extra), self.assertRaises(PermissionError):
                    pr._vigencia_permiso(dict(permiso, **extra), actual, 49, 60)

    def test_asociacion_incompleta_se_completa_sin_alterar_historico(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _completar_asociacion; "
                        "_libro_privado(_completar_asociacion)"], check=True, timeout=60)

    def test_aislamiento_del_ensayo_y_conciliacion_atomica(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _aislamiento; "
                        "_libro_privado(_aislamiento)"], check=True, timeout=60)

    def test_identidades_opacas_acreditadas_en_el_libro(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _opacos; "
                        "_libro_privado(_opacos)"], check=True, timeout=60)


def _libro_privado(ejercicio=None):
    from pathlib import Path
    from tempfile import TemporaryDirectory

    import django
    from django.conf import settings

    with TemporaryDirectory() as directory:
        settings.configure(
            INSTALLED_APPS=["django.contrib.contenttypes", "django.contrib.auth",
                            "servidor.administracion", "servidor.telemetria",
                            "servidor.investigacion", "servidor.agentes"],
            DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3",
                                   "NAME": str(Path(directory) / "ficticio.sqlite3"),
                                   "OPTIONS": {"transaction_mode": "IMMEDIATE"}}},
            USE_TZ=True,
        )
        django.setup()
        from django.db import connection
        from servidor.agentes.models import FounderAttempt, FounderEvent, FounderFund

        with connection.schema_editor() as editor:
            for model in (FounderFund, FounderEvent, FounderAttempt):
                editor.create_model(model)
        FounderFund.objects.create(pk=1)
        try:
            (ejercicio or _ejercicio)(unittest.TestCase())
        finally:
            connection.close()


def _ejercicio(case):
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import ExitStack, nullcontext
    from threading import Barrier
    from types import SimpleNamespace
    from unittest.mock import Mock, patch

    from django.db import connections
    from servidor import administracion
    from servidor.administracion import estado, proyectos
    from servidor.administracion.models import Project
    from servidor.agentes import catalogo, fundadores as fondo, mercado
    from servidor.agentes.models import FounderAttempt, FounderEvent, UsageReport
    from servidor.investigacion import acciones

    def proyecto(pk):
        return SimpleNamespace(pk=pk, settings_snapshot={"trial": {"simulated_agents": False}}, root=SimpleNamespace(project_id=pk, author_id="titular"))

    def paralelo(funcion):
        barrera = Barrier(2)

        def contender():
            try:
                barrera.wait(timeout=10)
                return funcion()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            trabajos = [pool.submit(contender) for _ in range(2)]
            return [trabajo.result() for trabajo in trabajos]

    reloj = Mock(return_value=fondo.DAY - 1)
    ids = {name: "id-" + name for name in catalogo.FOUNDERS}
    # Unidades arbitrarias de un catálogo local de prueba.
    rates = {model: dict(version="ficticia", input=2, cache=1, output=3)
             for model in pr.perfiles().values()}
    end = 3 * fondo.DAY
    referencias = {(model, "ficticia"): dict(provider="doble", rate=rate, start=0, end=end)
                   for model, rate in rates.items()}
    config = dict(user="titular", identities=ids, daily_tokens=220, individual={
        ids["Atlas"]: 110, ids["Nara"]: 110}, period_start=0, period_end=end,
        included_micros=200 * fondo.MICRO, included_only=True, rates=rates, reason="Ensayo aislado")
    turno = dict(BASE, agent_id=ids["Atlas"])
    grant = {k: turno[k] for k in ("project_id", "event_id", "question_id", "target_version",
                                   "execution_id", "permission_sequence", "estimated_tokens", "margin")}
    grant.update(config=dict(daily_tokens=220, individual={
        ids["Atlas"]: 110, ids["Nara"]: 110}), models=pr.perfiles(),
        period_start=0, period_end=end)
    cards = [dict(name=name, agent_id=ids[name], model=model, expires_at=end)
             for name, model in pr.perfiles().items()]
    activacion = SimpleNamespace(permiso=Mock(return_value=grant), presencia=Mock(return_value=cards))
    history = Mock()
    history.values_list.return_value.last.return_value = 1
    with ExitStack() as stack:
        def sustituir(obj, attr, **kwargs):
            return stack.enter_context(patch.object(obj, attr, **kwargs))

        # Solo los tres modelos de contabilidad usan tablas. Los límites de
        # proyecto, permisos y presencia son colaboradores locales inyectados.
        sustituir(fondo, "time", new=reloj)
        sustituir(fondo, "editing", side_effect=lambda pid: nullcontext(proyecto(pid)))
        sustituir(fondo, "require_administrator", side_effect=lambda user: user)
        sustituir(proyectos, "require_administrator", side_effect=lambda user: user)
        sustituir(Project.objects, "get", side_effect=proyecto)
        sustituir(fondo.ResearchEvent.objects, "filter").return_value.exists.return_value = False
        sustituir(UsageReport.objects, "filter").return_value.exists.return_value = False
        sustituir(estado, "require_active")
        sustituir(administracion, "activacion_real", new=activacion, create=True)
        sustituir(acciones, "timeline", return_value=history)
        sustituir(mercado, "_state", return_value=({"T1": turno}, {}, reloj()))
        sustituir(mercado, "_validate_task")
        anotar = sustituir(fondo, "append")
        referencias_locales = {}
        sustituir(catalogo, "PROVIDER_RATES", new=referencias_locales)
        case.assertFalse(pr.comprobar("P1", user="titular")["ready"])
        case.assertTrue(fondo.connect(project_id="P1", **config))
        case.assertEqual(pr.comprobar("P1", user="titular")["reason"], "unverified_rate")
        with case.assertRaises(PermissionError):
            pr.reservar(turno, user="titular")
        referencias_locales.update(referencias)
        key = (turno["model"], "ficticia")
        for cambio in (dict(end=reloj()), dict(rate=dict(rates[turno["model"]], output=4)),
                       dict(rate=dict(rates[turno["model"]], version="otra"))):
            referencias_locales[key] = dict(referencias[key], **cambio)
            case.assertEqual(pr.comprobar("P1", user="titular")["reason"], "unverified_rate")
        referencias_locales[key] = referencias[key]
        for cambio, motivo in ((dict(included_only=False), "cannot_prevent_top_up"),
                               (dict(included_micros=0), "unknown_balance"),
                               (dict(individual={}), "individual_limit_missing")):
            libro = fondo._Book(None)
            libro.config.update(cambio)
            case.assertEqual(pr._condiciones(libro, "P1"), motivo)
        case.assertTrue(pr.comprobar("P1", user="titular")["ready"])
        case.assertFalse(pr.comprobar("P2", user="titular")["ready"])
        case.assertTrue(fondo.connect(project_id="P2", **config))
        case.assertEqual(FounderEvent.objects.filter(kind="connect").count(), 1)
        case.assertEqual(fondo._Book(None).config["models"], catalogo.profiles())
        perfiles = {p["name"]: p["model"] for p in fondo.profiles(user="titular", project_id="P1")}
        case.assertEqual(perfiles, {**catalogo.profiles(), **pr.perfiles()})
        case.assertEqual(len(perfiles), 5)
        for cambios in (dict(agent_id=ids["Nara"]), dict(cut=2), dict(target_version="otra"),
                        dict(task_version="t2"),
                        dict(permission_sequence=2), dict(estimated_tokens=99)):
            with case.assertRaises(PermissionError):
                pr.reservar(dict(turno, **cambios), user="titular")
        with case.assertRaises(PermissionError):
            pr.reservar(turno, user="otra")
        activacion.presencia.return_value = []
        with case.assertRaises(PermissionError):
            pr.reservar(turno, user="titular")
        activacion.presencia.return_value = cards
        anotar.side_effect = lambda *a, **kw: setattr(reloj, "return_value", fondo.DAY)
        with case.assertRaisesRegex(PermissionError, "Vigencia"):
            pr.reservar(turno, user="titular")
        reloj.return_value = fondo.DAY - 1
        anotar.side_effect = RuntimeError("fallo ficticio de escritura")
        with case.assertRaises(RuntimeError):
            pr.reservar(turno, user="titular")
        case.assertFalse(FounderAttempt.objects.exists())
        case.assertFalse(FounderEvent.objects.filter(kind="start").exists())
        anotar.side_effect = None
        resultados = paralelo(lambda: pr.reservar(turno, user="titular"))
        rid = resultados[0]["reservation_id"]
        case.assertEqual(rid, resultados[1]["reservation_id"])
        case.assertCountEqual([r["claimed"] for r in resultados], [False, True])
        case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=None))
        case.assertEqual(FounderAttempt.objects.get().state, "incierto")
        case.assertFalse(pr.conciliar(turno, reservation_id=rid, usage=None))
        case.assertFalse(pr.reservar(turno, user="titular")["claimed"])
        with case.assertRaises(PermissionError):
            pr.reservar(dict(turno, request_id="otro", run_id="otro"), user="titular")
        critica = dict(turno, phase="criticar", request_id="R2", run_id="U2")
        del critica["task_id"], critica["task_version"]
        with case.assertRaisesRegex(PermissionError, "token_limit"):
            pr.reservar(critica, user="titular")
        case.assertFalse(fondo.connect(project_id="P1", **config))
        saldo = fondo.summary(user="titular")
        case.assertEqual(saldo["reserved_tokens"], 110)
        case.assertEqual(saldo["available_micros"], 140 * fondo.MICRO - 330)
        reloj.return_value += 1
        saldo = fondo.summary(user="titular")
        case.assertEqual(saldo["reserved_tokens"], 0)
        case.assertEqual(saldo["reserved_micros"], 330)
        case.assertEqual(saldo["active_sessions"], 1)
        # El cambio de día no devuelve el margen al máximo acumulado del modelo.
        libro = fondo._Book(None)
        case.assertEqual(catalogo.remaining_tokens(turno["model"], "P1", libro.runs,
                                                  libro.settled), 100_000_000 - 110)
        case.assertEqual(catalogo.remaining_tokens(turno["model"], "P2", libro.runs,
                                                  libro.settled), 100_000_000)
        segunda = pr.reservar(critica, user="titular")["reservation_id"]
        decision = dict(critica, phase="decidir", request_id="R3", run_id="U3",
                        agent_id=ids["Nara"], model=pr.perfiles()["Nara"])
        with case.assertRaisesRegex(PermissionError, "session_limit"):
            pr.reservar(decision, user="titular")
        medicion = dict(input_tokens=4, cache_tokens=2, output_tokens=1)
        with case.assertRaises(PermissionError):
            pr.conciliar(turno, reservation_id=segunda, usage=medicion)
        activacion.permiso.return_value = None
        case.assertCountEqual(paralelo(lambda: pr.conciliar(
            turno, reservation_id=rid, usage=medicion)), [True, False])
        with case.assertRaises(ValueError):
            pr.conciliar(turno, reservation_id=rid, usage=dict(medicion, output_tokens=0))
        saldo = fondo.summary(user="titular")
        case.assertEqual(saldo["spent_micros"], 13)
        case.assertEqual(saldo["confirmed_tokens"], 0)
        case.assertEqual(saldo["reserved_tokens"], 110)
        libro = fondo._Book(None)
        case.assertEqual(catalogo.remaining_tokens(turno["model"], "P1", libro.runs,
                                                  libro.settled), 100_000_000 - 110 - 7)
        with case.assertRaises(PermissionError):
            pr.reservar(decision, user="titular")
        activacion.permiso.return_value = grant
        tercera = pr.reservar(decision, user="titular")["reservation_id"]
        reloj.return_value = end
        case.assertFalse(pr.comprobar("P1", user="titular")["ready"])
        for t, reserva in ((critica, segunda), (decision, tercera)):
            case.assertTrue(pr.conciliar(t, reservation_id=reserva, usage=medicion))
        case.assertEqual(FounderAttempt.objects.filter(state="completado").count(), 3)
        case.assertEqual(FounderEvent.objects.filter(kind="start").count(), 3)
        case.assertEqual(FounderEvent.objects.filter(kind="settle").count(), 3)
        case.assertEqual(fondo.summary(user="titular")["spent_micros"], 39)


def _competencia(case):
    """Dos proyectos, un único saldo. Medición tardía tras renovar la factura."""
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import nullcontext
    from threading import Barrier
    from types import SimpleNamespace
    from unittest.mock import patch

    from django.db import connections
    from servidor import administracion
    from servidor.administracion import estado, proyectos
    from servidor.agentes import catalogo, fundadores as fondo
    from servidor.agentes.models import FounderAttempt, FounderEvent, UsageReport
    from servidor.investigacion import acciones

    def editar(pid):
        return nullcontext(SimpleNamespace(pk=pid, settings_snapshot={"trial": {"simulated_agents": False}}, root=SimpleNamespace(project_id=pid, author_id="titular")))

    ids = {name: "id-" + name for name in catalogo.FOUNDERS}
    tope = 100_000_000
    fin = 2 * fondo.DAY
    # Unidades ficticias iguales para las tres categorías del doble local.
    rates = {model: dict(version="doble", input=1, cache=1, output=1)
             for model in pr.perfiles().values()}
    referencias = {(model, "doble"): dict(provider="doble", rate=price, start=0, end=fin)
                   for model, price in rates.items()}
    config = dict(user="titular", identities=ids, daily_tokens=2 * tope,
                  individual={ids[n]: 2 * tope for n in pr.perfiles()},
                  period_start=0, period_end=fondo.DAY, included_micros=140 * fondo.MICRO,
                  included_only=True, reason="Ventana ficticia")
    turnos = []
    for pid in ("A", "B"):
        turno = dict(BASE, project_id=pid, event_id="E" + pid, execution_id="X" + pid,
                     request_id="R" + pid, run_id="U" + pid, agent_id=ids["Atlas"],
                     phase="criticar", estimated_tokens=tope - 1, margin=1)
        del turno["task_id"], turno["task_version"]
        turnos.append(turno)
    barrera = Barrier(2)

    def competir(turno):
        try:
            barrera.wait(timeout=10)
            return pr.reservar(turno, user="titular")
        except PermissionError as exc:
            return str(exc)
        finally:
            connections.close_all()

    def permiso(pid, event_id, *, user):
        if user == "titular":
            turno = next((t for t in turnos if t["project_id"] == pid and t["event_id"] == event_id), None)
            if turno is not None:
                return dict(turno, config=dict(
                    period_start=config["period_start"], period_end=config["period_end"],
                    daily_tokens=config["daily_tokens"], individual=config["individual"]),
                    models=pr.perfiles())
        return None

    def presencia(pid, *, user):
        return [dict(name=name, agent_id=ids[name], model=model, expires_at=fin)
                for name, model in pr.perfiles().items()]

    activacion = SimpleNamespace(permiso=permiso, presencia=presencia)
    with (
        patch.object(fondo, "time", return_value=fondo.DAY - 1) as reloj,
        patch.object(fondo, "editing", side_effect=editar),
        patch.object(fondo, "append"),
        patch.object(fondo, "require_administrator", return_value="titular"),
        patch.object(proyectos, "require_administrator", return_value="titular"),
        patch.object(fondo.ResearchEvent.objects, "filter") as reservas,
        patch.object(UsageReport.objects, "filter") as informes,
        patch.object(catalogo, "PROVIDER_RATES", referencias),
        patch.object(estado, "require_active"),
        patch.object(administracion, "activacion_real", new=activacion, create=True),
        patch.object(acciones, "timeline") as historial,
    ):
        historial.return_value.values_list.return_value.last.return_value = 1
        reservas.return_value.exists.return_value = False
        informes.return_value.exists.return_value = False
        modelo = catalogo.profiles()["Atlas"]
        ensayo = {modelo: dict(version="ensayo", input=0, cache=0, output=0)}
        fondo.connect(rates=ensayo, **config)
        inicial = FounderEvent.objects.get(kind="connect")
        for pid in ("A", "B"):
            case.assertTrue(fondo.connect(project_id=pid, rates=rates, **config))
        case.assertEqual(FounderEvent.objects.get(kind="connect").data, inicial.data)
        libro = fondo._Book(None)
        case.assertEqual(libro.config["rates"], ensayo)
        globales = fondo.profiles(user="titular")
        locales = fondo.profiles(user="titular", project_id="A")
        case.assertEqual({p["name"]: p["model"] for p in globales}, catalogo.profiles())
        case.assertEqual({p["name"]: p["model"] for p in locales}, {**catalogo.profiles(), **pr.perfiles()})
        # La misma identidad no puede comparecer también con otro perfil.
        fichas = presencia("A", user="titular")
        fichas[1]["agent_id"] = ids["Atlas"]
        with patch.object(activacion, "presencia", return_value=fichas):
            with case.assertRaises(PermissionError):
                pr.reservar(turnos[0], user="titular")
        case.assertFalse(FounderAttempt.objects.exists())
        with ThreadPoolExecutor(max_workers=2) as pool:
            resultados = list(pool.map(competir, turnos))
        case.assertEqual(resultados.count("credit_limit"), 1)
        perdedor = resultados.index("credit_limit")
        ganador = turnos[1 - perdedor]
        reserva = resultados[1 - perdedor]
        case.assertTrue(reserva["claimed"])
        rid = reserva["reservation_id"]
        case.assertTrue(pr.conciliar(ganador, reservation_id=rid, usage=None))
        case.assertEqual(FounderAttempt.objects.get().state, "incierto")
        case.assertFalse(pr.conciliar(ganador, reservation_id=rid, usage=None))
        case.assertFalse(fondo.connect(project_id=ganador["project_id"], rates=rates, **config))
        case.assertEqual(fondo.summary(user="titular")["available_micros"], 40 * fondo.MICRO)

        reloj.return_value = fondo.DAY
        config.update(period_start=fondo.DAY, period_end=fin)
        for pid in ("A", "B"):
            fondo.connect(project_id=pid, rates=rates, **config)
        decision = dict(ganador, phase="decidir", request_id="RD", run_id="UD", estimated_tokens=1,
                        execution_id="XD", event_id="ED", question_id="Q2")
        turnos.append(decision)
        with case.assertRaisesRegex(PermissionError, "token_limit"):
            pr.reservar(decision, user="titular")
        case.assertTrue(pr.reservar(turnos[perdedor], user="titular")["claimed"])
        case.assertEqual(fondo.summary(user="titular")["active_sessions"], 2)
        cero = dict(input_tokens=0, cache_tokens=0, output_tokens=0)
        case.assertTrue(pr.conciliar(ganador, reservation_id=rid, usage=cero))
        case.assertFalse(pr.conciliar(ganador, reservation_id=rid, usage=cero))
        case.assertFalse(pr.reservar(ganador, user="titular")["claimed"])
        case.assertTrue(pr.reservar(decision, user="titular")["claimed"])
        saldo = fondo.summary(user="titular")
        case.assertEqual(saldo["reserved_tokens"], tope + 2)
        case.assertEqual(saldo["reserved_micros"], tope + 2)
        case.assertEqual(FounderEvent.objects.filter(kind="settle").count(), 1)


def _completar_asociacion(case):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import patch

    from servidor.administracion import proyectos
    from servidor.administracion.models import Project
    from servidor.agentes import catalogo, fundadores as fondo
    from servidor.agentes.models import FounderAttempt, FounderEvent

    pid = BASE["project_id"]
    project = SimpleNamespace(pk=pid, root=SimpleNamespace(project_id=pid, author_id="titular"))
    ids = {name: "id-" + name for name in catalogo.FOUNDERS}
    fin = 100
    modelos = pr.perfiles()
    incompletas = {modelos["Atlas"]: dict(version="ficticia", input=2, cache=1, output=3)}
    completas = {**incompletas,
                 modelos["Nara"]: dict(version="ficticia", input=4, cache=1, output=3)}
    referencias = {(model, "ficticia"): dict(provider="doble", rate=price, start=0, end=fin)
                   for model, price in completas.items()}
    config = dict(user="titular", identities=ids, daily_tokens=500,
                  individual={ids["Atlas"]: 250, ids["Nara"]: 250},
                  period_start=0, period_end=fin, included_micros=500,
                  included_only=True, reason="Asociación completable")
    with (
        patch.object(fondo, "time", return_value=10),
        patch.object(fondo, "editing", side_effect=lambda _: nullcontext(project)),
        patch.object(fondo, "require_administrator", return_value="titular"),
        patch.object(proyectos, "require_administrator", return_value="titular"),
        patch.object(Project.objects, "get", side_effect=lambda pk: project),
        patch.object(fondo.ResearchEvent.objects, "filter") as reservas,
        patch.object(catalogo, "PROVIDER_RATES", referencias),
    ):
        reservas.return_value.exists.return_value = False
        case.assertTrue(fondo.connect(project_id=pid, rates=incompletas, **config))
        primero = FounderEvent.objects.get(kind="project_profiles")
        historico = primero.data.copy()
        case.assertEqual(historico["rates"], incompletas)
        case.assertFalse(pr.comprobar(pid, user="titular")["ready"])
        case.assertTrue(fondo.connect(project_id=pid, rates=completas, **config))
        case.assertEqual(FounderEvent.objects.filter(kind="connect").count(), 1)
        case.assertEqual(FounderEvent.objects.filter(kind="project_profiles").count(), 2)
        primero.refresh_from_db()
        case.assertEqual(primero.data, historico)
        case.assertEqual(fondo._Book(None).project_profiles[pid]["rates"], completas)
        case.assertEqual(FounderEvent.objects.filter(kind__in=("start", "settle")).count(), 0)
        case.assertFalse(FounderAttempt.objects.exists())
        case.assertTrue(pr.comprobar(pid, user="titular")["ready"])
        cambiadas = {**completas,
                     modelos["Atlas"]: dict(completas[modelos["Atlas"]], output=4)}
        with case.assertRaises(ValueError):
            fondo.connect(project_id=pid, rates=cambiadas, **config)
        case.assertEqual(FounderEvent.objects.filter(kind="project_profiles").count(), 2)


def _aislamiento(case):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import patch

    from django.core.exceptions import PermissionDenied
    from servidor import administracion
    from servidor.administracion import estado, proyectos
    from servidor.agentes import catalogo, fundadores as fondo, intentos
    from servidor.agentes.models import FounderAttempt, FounderEvent, UsageReport
    from servidor.investigacion import acciones

    pid = BASE["project_id"]
    project = SimpleNamespace(pk=pid, settings_snapshot={"trial": {"simulated_agents": True}}, root=SimpleNamespace(project_id=pid, author_id="titular"))
    ids = {name: "id-" + name for name in catalogo.FOUNDERS}
    turno = dict(BASE, agent_id=ids["Atlas"], phase="decidir")
    del turno["task_id"], turno["task_version"]
    grant = dict(turno, expires_at=15,
                 config=dict(period_start=0, period_end=100, daily_tokens=500,
                             individual={ids[n]: 250 for n in pr.perfiles()}),
                 models=pr.perfiles())
    card = dict(name="Atlas", agent_id=turno["agent_id"], model=turno["model"], expires_at=80)
    activacion = SimpleNamespace(permiso=lambda *a, **kw: grant, presencia=lambda *a, **kw: [card])
    config = dict(user="titular", identities=ids, daily_tokens=500,
                  individual={ids[n]: 250 for n in pr.perfiles()}, period_start=0, period_end=100,
                  included_micros=500, included_only=True, reason="Fondo ficticio")
    tarifas = {model: dict(version="prueba", input=1, cache=0, output=2)
               for model in pr.perfiles().values()}
    referencias = {(model, "prueba"): dict(provider="doble", rate=rate, start=0, end=100)
                   for model, rate in tarifas.items()}
    with (
        patch.object(fondo, "time", return_value=14) as reloj,
        patch.object(fondo, "editing", side_effect=lambda _: nullcontext(project)),
        patch.object(fondo, "append") as anotar,
        patch.object(fondo, "require_administrator", return_value="titular"),
        patch.object(proyectos, "require_administrator", return_value="titular"),
        patch.object(fondo.ResearchEvent.objects, "filter") as reservas,
        patch.object(UsageReport.objects, "filter") as informes,
        patch.object(catalogo, "PROVIDER_RATES", referencias),
        patch.object(estado, "require_active"),
        patch.object(administracion, "activacion_real", new=activacion, create=True),
        patch.object(acciones, "timeline") as historial,
    ):
        historial.return_value.values_list.return_value.last.return_value = turno["cut"]
        reservas.return_value.exists.return_value = informes.return_value.exists.return_value = False
        fondo.connect(rates={}, require_contact=True, **config)
        previo = FounderEvent.objects.get().data
        fondo.connect(project_id=pid, rates=tarifas, **config)
        case.assertEqual(FounderEvent.objects.get(kind="connect").data, previo)
        case.assertTrue(fondo._Book(None).config["require_contact"])
        with case.assertRaises(ValueError):
            fondo.connect(project_id=pid, rates=tarifas, **dict(config, included_micros=501))

        # El permiso termina durante la escritura, antes del latido y del fin del día.
        anotar.side_effect = lambda *a, **kw: setattr(reloj, "return_value", 15)
        with case.assertRaises(PermissionError):
            pr.reservar(turno, user="titular")
        case.assertFalse(FounderAttempt.objects.exists())
        case.assertFalse(FounderEvent.objects.filter(kind="start").exists())
        anotar.side_effect = None
        grant["expires_at"] = 70
        rid = pr.reservar(turno, user="titular")["reservation_id"]
        intento = FounderAttempt.objects.get()
        owner = dict(project_id=pid, agent_id=intento.holder_id, session_id=intento.session_id)
        # Incluso con los tres identificadores coincidentes, el canal de ensayo
        # carece de una plaza para esta fase.
        with patch.object(fondo, "_owner", return_value=owner):
            with case.assertRaises(PermissionDenied):
                intentos.marcar_incierto(pid, session=object(), request_id=intento.request_id)
            with case.assertRaises(PermissionDenied):
                fondo.handoff(pid, session=object(), reservation_id=rid, progress="dato", reason="prueba")
        medicion = dict(input_tokens=100, cache_tokens=10, output_tokens=1)
        anotar.side_effect = RuntimeError("fallo ficticio del comprobante")
        with case.assertRaises(RuntimeError):
            pr.conciliar(turno, reservation_id=rid, usage=medicion)
        intento.refresh_from_db()
        case.assertEqual(intento.state, "enviando")
        case.assertIsNone(intento.usage)
        case.assertFalse(FounderEvent.objects.filter(kind="settle").exists())
        case.assertEqual(fondo.summary(user="titular")["reserved_micros"], 220)
        anotar.side_effect = None
        case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=medicion))
        case.assertFalse(pr.conciliar(turno, reservation_id=rid, usage=None))
        saldo = fondo.summary(user="titular")
        case.assertTrue(saldo["suspended"])
        case.assertEqual(saldo["spent_micros"], 102)
        case.assertEqual(saldo["confirmed_tokens"], 111)
        case.assertEqual(saldo["reserved_micros"], 0)
        case.assertFalse(fondo.connect(project_id=pid, rates=tarifas, **config))
        case.assertEqual(fondo.summary(user="titular")["available_micros"], 0)


class PruebasVinculoDelIntento(unittest.TestCase):
    def test_permiso_general_y_permiso_de_un_intento(self):
        turno = dict(BASE, cut=3)
        general = {k: v for k, v in BASE.items() if k not in ("request_id", "run_id")}
        self.assertEqual(pr._vigencia_permiso(general, turno, 1, 5), 5)
        for cambio in (dict(active=False), dict(active=1), dict(request_id="R2"),
                       dict(run_id="U2"), dict(cut=True), dict(cut=4), dict(cut=1)):
            with self.subTest(cambio=cambio), self.assertRaises(PermissionError):
                pr._vigencia_permiso(dict(turno, **cambio), turno, 1, 5)
        with self.assertRaises(PermissionError):
            pr._vigencia_permiso(dict(turno, expires_at=6), turno, 5, 5)

    def test_cambios_de_fondo_y_aislamiento_de_la_sesion(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _vinculo; "
                        "_libro_privado(_vinculo)"], check=True, timeout=60)


def _vinculo(case):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import patch

    from servidor import administracion
    from servidor.administracion import estado, proyectos
    from servidor.agentes import catalogo, fundadores as fondo
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderAttempt, FounderEvent, UsageReport
    from servidor.investigacion import acciones

    pid = BASE["project_id"]
    project = SimpleNamespace(pk=pid, settings_snapshot={"trial": {"simulated_agents": False}}, root=SimpleNamespace(project_id=pid, author_id="titular"))
    ids = {name: "id-" + name for name in catalogo.FOUNDERS}
    turno = dict(BASE, agent_id=ids["Atlas"], phase="criticar")
    del turno["task_id"], turno["task_version"]
    limites = dict(daily_tokens=300, individual={ids[name]: 150 for name in pr.perfiles()})
    permiso = dict(turno, config=limites, models=pr.perfiles(), period_start=0, period_end=100)
    ficha = dict(name="Atlas", model=turno["model"], agent_id=turno["agent_id"], expires_at=99)
    activacion = SimpleNamespace(permiso=lambda *a, **kw: permiso, presencia=lambda *a, **kw: [ficha])
    tarifas = {model: dict(version="doble", input=1, cache=0, output=2)
               for model in pr.perfiles().values()}
    referencias = {(model, "doble"): dict(provider="doble", rate=rate, start=0, end=100)
                   for model, rate in tarifas.items()}
    with (
        patch.object(fondo, "time", return_value=10) as reloj,
        patch.object(fondo, "editing", side_effect=lambda _: nullcontext(project)),
        patch.object(fondo, "append") as anotacion,
        patch.object(fondo, "require_administrator", return_value="titular"),
        patch.object(proyectos, "require_administrator", return_value="titular"),
        patch.object(fondo.ResearchEvent.objects, "filter") as reservas,
        patch.object(UsageReport.objects, "filter") as informes,
        patch.object(catalogo, "PROVIDER_RATES", referencias),
        patch.object(estado, "require_active"),
        patch.object(administracion, "activacion_real", new=activacion, create=True),
        patch.object(acciones, "timeline") as historial,
    ):
        historial.return_value.values_list.return_value.last.return_value = turno["cut"]
        reservas.return_value.exists.return_value = informes.return_value.exists.return_value = False
        fondo.connect(user="titular", project_id=pid, identities=ids, rates=tarifas,
                      period_start=0, period_end=100, included_only=True, included_micros=500,
                      reason="Prueba de vinculación", **limites)
        for cambio in (dict(period_start=False), dict(period_end=101),
                       dict(models=dict(pr.perfiles(), Atlas="otro")),
                       dict(config=dict(limites, daily_tokens=301)),
                       dict(config=dict(limites, individual={ids["Atlas"]: 150})),
                       dict(config=dict(limites, individual={ids[n]: 149 for n in pr.perfiles()}))):
            with patch.dict(permiso, cambio), case.assertRaises(PermissionError):
                pr.reservar(turno, user="titular")
        incompletos = [
            {k: v for k, v in permiso.items() if k != "period_start"},
            {k: v for k, v in permiso.items() if k != "period_end"},
            {k: v for k, v in permiso.items() if k != "models"},
            dict(permiso, config={k: v for k, v in limites.items() if k != "daily_tokens"}),
            dict(permiso, config={k: v for k, v in limites.items() if k != "individual"}),
        ]
        for incompleto in incompletos:
            with patch.object(activacion, "permiso", return_value=incompleto):
                with case.assertRaises(PermissionError):
                    pr.reservar(turno, user="titular")
        case.assertFalse(FounderAttempt.objects.exists())
        anotacion.assert_not_called()
        rid = pr.reservar(turno, user="titular")["reservation_id"]
        medicion = dict(input_tokens=1, cache_tokens=2, output_tokens=3)
        case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=medicion))
        intento = FounderAttempt.objects.get()
        sesion = SimpleNamespace(agent_id=intento.holder_id, session_id=intento.session_id, tokens=150)
        with patch.object(fondo, "Session", SimpleNamespace), case.assertRaises(Rejected) as rechazo:
            fondo.start(pid, session=sesion, task_id="T1", task_version="t1", role="round_proposal",
                        slot_id="S1", run_id="ensayo", maximum_tokens=10, margin=1, reason="Ensayo")
        case.assertEqual(rechazo.exception.error["code"], "session_mismatch")
        # Simular una discrepancia en la copia privada del comprobante.
        FounderAttempt.objects.filter(pk=intento.pk).update(usage=dict(intento.usage, input_tokens=8))
        with case.assertRaises(ValueError):
            pr.conciliar(turno, reservation_id=rid, usage=medicion)
        case.assertEqual(FounderEvent.objects.filter(kind="settle").count(), 1)
        case.assertEqual(fondo.summary(user="titular")["spent_micros"], 7)
        case.assertEqual(anotacion.call_count, 2)
        for clave, referencia in list(referencias.items()):
            referencias[clave] = dict(referencia, end=200)
        reloj.return_value = 100
        case.assertTrue(fondo.connect(user="titular", project_id=pid, identities=ids, rates=tarifas,
                                      period_start=100, period_end=200, included_only=True,
                                      included_micros=500, reason="Periodo nuevo", **limites))
        nuevo = dict(turno, phase="decidir", request_id="R-periodo", run_id="U-periodo")
        viejo = dict(permiso, phase="decidir", request_id=nuevo["request_id"],
                     run_id=nuevo["run_id"])
        with patch.object(activacion, "permiso", return_value=viejo):
            with case.assertRaisesRegex(PermissionError, "fondo cambió"):
                pr.reservar(nuevo, user="titular")
        case.assertEqual(FounderEvent.objects.filter(kind="connect").count(), 2)


def _opacos(case):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import patch

    from servidor import administracion
    from servidor.administracion import estado, proyectos
    from servidor.agentes import catalogo, fundadores as fondo
    from servidor.agentes.models import FounderAttempt, UsageReport
    from servidor.investigacion import acciones

    pid = BASE["project_id"]
    project = SimpleNamespace(pk=pid, settings_snapshot={"trial": {"simulated_agents": False}}, root=SimpleNamespace(project_id=pid, author_id="titular"))
    ids = {name: "id-" + name for name in catalogo.FOUNDERS}
    ids["Atlas"], ids["Nara"] = "Nara", "Atlas"
    turno = dict(BASE, agent_id=ids["Atlas"], model=pr.perfiles()["Atlas"], phase="criticar")
    del turno["task_id"], turno["task_version"]
    limites = dict(daily_tokens=300, individual={ids[name]: 150 for name in pr.perfiles()})
    permiso = dict(turno, config=limites, models=pr.perfiles(), period_start=0, period_end=100,
                   expires_at=99)
    ficha = dict(name="Atlas", model=turno["model"], agent_id=turno["agent_id"], expires_at=99)
    activacion = SimpleNamespace(permiso=lambda *a, **kw: permiso, presencia=lambda *a, **kw: [ficha])
    tarifas = {model: dict(version="doble", input=1, cache=0, output=2)
               for model in pr.perfiles().values()}
    referencias = {(model, "doble"): dict(provider="doble", rate=rate, start=0, end=100)
                   for model, rate in tarifas.items()}
    with (
        patch.object(fondo, "time", return_value=10),
        patch.object(fondo, "editing", side_effect=lambda _: nullcontext(project)),
        patch.object(fondo, "append"),
        patch.object(fondo, "require_administrator", return_value="titular"),
        patch.object(proyectos, "require_administrator", return_value="titular"),
        patch.object(fondo.ResearchEvent.objects, "filter") as reservas,
        patch.object(UsageReport.objects, "filter") as informes,
        patch.object(catalogo, "PROVIDER_RATES", referencias),
        patch.object(estado, "require_active"),
        patch.object(administracion, "activacion_real", new=activacion, create=True),
        patch.object(acciones, "timeline") as historial,
    ):
        historial.return_value.values_list.return_value.last.return_value = turno["cut"]
        reservas.return_value.exists.return_value = informes.return_value.exists.return_value = False
        fondo.connect(user="titular", project_id=pid, identities=ids, rates=tarifas,
                      period_start=0, period_end=100, included_only=True, included_micros=500,
                      reason="Identidades opacas", **limites)
        case.assertTrue(pr.reservar(turno, user="titular")["claimed"])
        case.assertEqual(FounderAttempt.objects.get().holder_id, "Nara")
        with case.assertRaisesRegex(PermissionError, "Identidad ajena"):
            pr.reservar(dict(turno, agent_id=ids["Nara"], request_id="R-ajeno", run_id="U-ajeno"),
                        user="titular")
        with case.assertRaisesRegex(PermissionError, "Identidad ajena"):
            pr.reservar(dict(turno, phase="decidir", model=pr.perfiles()["Nara"],
                             request_id="R-ajeno2", run_id="U-ajeno2"), user="titular")


class PruebasRenovacion(unittest.TestCase):
    def test_el_corte_debe_incluir_el_permiso(self):
        posterior = dict(BASE, permission_sequence=2)
        with self.assertRaises(PermissionError):
            pr._vigencia_permiso(posterior, posterior, 1, 100)

    def test_el_permiso_no_puede_contener_dos_margenes(self):
        permiso = dict(BASE, config={"margin": BASE["margin"] + 1})
        with self.assertRaises(PermissionError):
            pr._vigencia_permiso(permiso, BASE, 1, 100)

    def test_renovar_en_el_mismo_dia_con_medicion_pendiente(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _renovacion; "
                        "_libro_privado(_renovacion)"], check=True, timeout=60)


def _renovacion(case):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import patch

    from servidor import administracion
    from servidor.administracion import estado, proyectos
    from servidor.agentes import catalogo, fundadores as fondo, intentos
    from servidor.agentes.models import FounderAttempt, FounderEvent, UsageReport
    from servidor.investigacion import acciones

    pid = BASE["project_id"]
    project = SimpleNamespace(pk=pid, settings_snapshot={"trial": {"simulated_agents": False}}, root=SimpleNamespace(project_id=pid, author_id="titular"))
    ids = {name: "id-" + name for name in catalogo.FOUNDERS}
    turno = dict(BASE, phase="criticar", agent_id=ids["Atlas"])
    del turno["task_id"], turno["task_version"]
    ficha = dict(name="Atlas", agent_id=ids["Atlas"], model=turno["model"], expires_at=200)
    permiso = dict(turno, models=pr.perfiles())
    activacion = SimpleNamespace(permiso=lambda *a, **kw: permiso, presencia=lambda *a, **kw: [ficha])
    config = dict(identities=ids, daily_tokens=220, individual={ids[n]: 110 for n in pr.perfiles()},
                  included_only=True, included_micros=500)
    referencias = {}

    def renovar(inicio, version, salida):
        tarifas = {model: dict(version=version, input=1, cache=0, output=salida)
                   for model in pr.perfiles().values()}
        for model, precio in tarifas.items():
            referencias[model, version] = dict(provider="doble", rate=precio, start=inicio, end=inicio + 100)
        config.update(period_start=inicio, period_end=inicio + 100, rates=tarifas)
        fondo.connect(project_id=pid, user="titular", reason="Periodo ficticio", **config)
        permiso["config"] = config.copy()

    with (
        patch.object(fondo, "time", return_value=99) as reloj,
        patch.object(fondo, "editing", side_effect=lambda _: nullcontext(project)),
        patch.object(fondo, "append") as anotar,
        patch.object(fondo, "require_administrator", return_value="titular"),
        patch.object(proyectos, "require_administrator", return_value="titular"),
        patch.object(fondo.ResearchEvent.objects, "filter") as reservas,
        patch.object(UsageReport.objects, "filter") as informes,
        patch.object(catalogo, "PROVIDER_RATES", referencias),
        patch.object(estado, "require_active"),
        patch.object(administracion, "activacion_real", new=activacion, create=True),
        patch.object(acciones, "timeline") as historial,
    ):
        reservas.return_value.exists.return_value = informes.return_value.exists.return_value = False
        historial.return_value.values_list.return_value.last.return_value = turno["cut"]
        renovar(0, "ficticia-1", 3)
        modelo = turno["model"]
        otras = config["rates"].copy()
        otras[modelo] = dict(otras[modelo], version="ajena")
        for cambio in (dict(included_only=False), dict(included_only=1), dict(included_micros=501),
                       dict(identities=dict(ids, Atlas=ids["Nara"])), dict(rates=otras)):
            with patch.dict(permiso, cambio), case.assertRaises(PermissionError):
                pr.reservar(turno, user="titular")
        anotar.assert_not_called()
        case.assertFalse(FounderAttempt.objects.exists())
        rid = pr.reservar(turno, user="titular")["reservation_id"]
        case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=None))

        reloj.return_value = 100
        renovar(100, "ficticia-2", 4)
        siguiente = dict(turno, phase="decidir", request_id="R2", run_id="U2",
                         execution_id="X2", permission_sequence=3, cut=3)
        permiso.update(siguiente)
        historial.return_value.values_list.return_value.last.return_value = siguiente["cut"]
        with case.assertRaisesRegex(PermissionError, "token_limit"):
            pr.reservar(siguiente, user="titular")
        uso = dict(input_tokens=1, cache_tokens=2, output_tokens=3)
        case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=uso))
        case.assertFalse(pr.conciliar(turno, reservation_id=rid, usage=uso))
        liquidacion = FounderEvent.objects.get(kind="settle").data
        case.assertEqual((liquidacion["period_start"], liquidacion["micros"]), (0, 10))
        saldo = fondo.summary(user="titular")
        case.assertEqual((saldo["spent_micros"], saldo["confirmed_tokens"]), (0, 6))
        intento = FounderAttempt.objects.get()
        original = FounderEvent.objects.get(kind="start").data
        for cambio in (dict(micros=13), dict(tokens=5), dict(session_id="ajena"), dict(period_start=100)):
            with case.assertRaises(ValueError):
                intentos._comprobar_conciliacion(intento, original, dict(liquidacion, **cambio), uso)
        # Quedan 104 tokens individuales, incluido el margen de la siguiente fase.
        def decidir(secuencia, estimacion):
            actual = dict(siguiente, estimated_tokens=estimacion, cut=secuencia,
                          permission_sequence=secuencia, execution_id=f"X{secuencia}",
                          request_id=f"R{secuencia}", run_id=f"U{secuencia}")
            permiso.update(actual)
            historial.return_value.values_list.return_value.last.return_value = secuencia
            return pr.reservar(actual, user="titular")

        with case.assertRaisesRegex(PermissionError, "token_limit"):
            decidir(5, 95)
        case.assertTrue(decidir(6, 94)["claimed"])
        saldo = fondo.summary(user="titular")
        case.assertEqual((saldo["reserved_tokens"], saldo["reserved_micros"]), (104, 416))
        case.assertEqual(FounderEvent.objects.filter(kind="settle").count(), 1)


class PruebasHistorialDeFases(unittest.TestCase):
    def test_cortes_con_fases_sin_plaza_y_medicion_tardia(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _historial; "
                        "_libro_privado(_historial)"], check=True, timeout=60)

    def test_corregir_tarifa_sin_uso_conserva_el_libro(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _corregir; "
                        "_libro_privado(_corregir)"], check=True, timeout=60)


def _con_historial(case, ejercicio):
    """Persistir ResearchEvent y sus acuses con las acciones reales en la base privada."""
    from types import SimpleNamespace
    from unittest.mock import patch
    from uuid import UUID

    from django.db import connection, models
    from servidor import administracion
    from servidor.administracion import estado, proyectos
    from servidor.administracion.models import Project
    from servidor.agentes import catalogo, fundadores as fondo, mercado
    from servidor.agentes.models import UsageReport
    from servidor.investigacion import acciones
    from servidor.telemetria.models import QuestionEvent

    # Proyecciones mínimas de las dos tablas padre. La pregunta solo se
    # consulta por clave y proyecto, sin crear una investigación del piloto.
    class ProyectoFicticio(models.Model):
        id = models.CharField(primary_key=True, max_length=128, db_column=Project._meta.pk.column)
        settings_snapshot = {"template": {"id": "ficticia", "version": 1}}

        @property
        def root(self):
            return SimpleNamespace(project_id=self.pk, author_id="titular")

        class Meta:
            app_label = "pruebas"
            db_table = Project._meta.db_table

    class PreguntaFicticia(models.Model):
        id = models.CharField(primary_key=True, max_length=128, db_column=QuestionEvent._meta.pk.column)
        project_id = models.CharField(max_length=128, db_column=QuestionEvent._meta.get_field("project_id").column)

        class Meta:
            app_label = "pruebas"
            db_table = QuestionEvent._meta.db_table

    with connection.schema_editor() as editor:
        for model in (ProyectoFicticio, PreguntaFicticia, acciones.ResearchEvent, UsageReport):
            editor.create_model(model)
    pid = BASE["project_id"]
    clave = QuestionEvent._meta.pk
    eid = str(UUID(int=1)) if isinstance(clave, models.UUIDField) else BASE["event_id"]
    ProyectoFicticio.objects.create(pk=pid)
    PreguntaFicticia.objects.create(pk=clave.get_db_prep_value(eid, connection), project_id=pid)
    ids = {name: "id-" + name for name in catalogo.FOUNDERS}
    fin = 2 * fondo.DAY
    tarifas = {model: dict(version="local", input=2, cache=1, output=3)
               for model in pr.perfiles().values()}
    referencias = {(model, "local"): dict(provider="doble", rate=rate, start=0, end=fin)
                   for model, rate in tarifas.items()}
    config = dict(user="titular", project_id=pid, identities=ids, daily_tokens=500,
                  individual={ids[name]: 300 for name in pr.perfiles()}, period_start=0,
                  period_end=fin, included_only=True, included_micros=2000, reason="Fondo ficticio")
    turno = dict(BASE, event_id=eid, agent_id=ids["Atlas"])
    permiso = {k: turno[k] for k in ("project_id", "event_id", "question_id", "target_version",
                                     "execution_id", "permission_sequence", "estimated_tokens", "margin")}
    permiso.update(models=pr.perfiles(), config={k: config[k] for k in (
        "period_start", "period_end", "individual", "daily_tokens")})
    fichas = [dict(name=name, agent_id=ids[name], model=model, expires_at=fin)
              for name, model in pr.perfiles().items()]
    activacion = SimpleNamespace(permiso=lambda *a, **kw: permiso, presencia=lambda *a, **kw: fichas)
    with (
        patch.object(acciones, "Project", ProyectoFicticio),
        patch.object(Project.objects, "get", new=ProyectoFicticio.objects.get),
        patch.object(QuestionEvent.objects, "get", new=QuestionEvent.objects.only(clave.name).get),
        patch.object(fondo, "time", return_value=fondo.DAY - 1) as reloj,
        patch.object(fondo, "require_administrator", return_value="titular"),
        patch.object(proyectos, "require_administrator", return_value="titular"),
        patch.object(estado, "require_active"),
        patch.object(administracion, "activacion_real", new=activacion, create=True),
        patch.object(mercado, "_state", return_value=({"T1": turno}, {}, reloj())),
        patch.object(mercado, "_validate_task"),
        patch.object(catalogo, "PROVIDER_RATES", referencias),
    ):
        with acciones.editing(pid) as proyecto:
            acciones.append(proyecto, eid, kind="execution.start", actor_id="titular",
                            reason="Inicio ficticio", data={})
        ejercicio(case, turno, config, tarifas, referencias, reloj)


def _motor(case, turno, config, tarifas, referencias, reloj):
    from django.db import transaction
    from servidor.agentes import consumo, fundadores
    from servidor.agentes.models import FounderAttempt, FounderEvent
    from servidor.investigacion import acciones

    case.assertTrue(fundadores.connect(rates=tarifas, **config))
    rows = acciones.timeline(turno["project_id"])
    confirmado = []
    lease = {k: turno[k] for k in ("task_id", "task_version", "event_id", "agent_id", "target_version")}
    lease.update(reservation_id="otra-plaza", role="round_proposal", founder=True, released=False,
                 session_id="real-" + turno["run_id"], at=reloj())

    def plaza(project, rid):
        case.assertTrue(transaction.get_connection().in_atomic_block)
        case.assertEqual(FounderAttempt.objects.get().reservation_id, rid)
        case.assertEqual(fundadores._Book(None).phase_run(turno["run_id"])["turno"], turno)
        case.assertEqual(rows.last().data["entry"], FounderEvent.objects.get(kind="start").pk)
        acciones.append(project, turno["event_id"], kind="market.reserve", actor_id=turno["agent_id"],
                        reason="Plaza ficticia", data=lease)
        transaction.on_commit(lambda: confirmado.append(rid))

    def fallo(project, rid):
        plaza(project, rid)
        raise PermissionError("Plaza rechazada")

    with case.assertRaisesRegex(PermissionError, "Plaza rechazada"):
        pr._reservar(turno, user="titular", vincular=fallo)
    case.assertEqual(confirmado, [])
    case.assertFalse(FounderAttempt.objects.exists())
    case.assertFalse(FounderEvent.objects.filter(kind="start").exists())
    case.assertEqual(rows.count(), 1)
    rid = pr._reservar(turno, user="titular", vincular=plaza)["reservation_id"]
    case.assertEqual(confirmado, [rid])
    case.assertTrue(transaction.get_autocommit())
    case.assertEqual(list(rows.values_list("kind", flat=True)), ["execution.start", "usage.founder", "market.reserve"])
    case.assertFalse(pr._reservar(turno, user="titular", vincular=case.fail)["claimed"])

    def deposito(project):
        acciones.append(project, turno["event_id"], kind="planning.receipt", actor_id=turno["agent_id"],
                        reason="Acuse ficticio", data=dict(reservation_id="otra-plaza"))
        return "proposed"

    uso = dict(input_tokens=4, cache_tokens=0, output_tokens=1)
    case.assertEqual(pr._conciliar(turno, reservation_id=rid, usage=uso, depositar=deposito), "proposed")
    with case.assertRaises(PermissionError):
        pr._conciliar(turno, reservation_id=rid, usage=uso, depositar=deposito)
    case.assertEqual(rows.filter(kind="planning.receipt").count(), 1)
    case.assertEqual(FounderEvent.objects.filter(kind="settle").count(), 1)
    case.assertEqual(rows.last().data["entry"], FounderEvent.objects.get(kind="settle").pk)
    case.assertFalse(pr.conciliar(turno, reservation_id=rid, usage=uso))

    # El corte 3 tiene una llamada en curso. El 5 contiene la medición.
    # La plaza ligada al turno no agrega otro consumo ni otro pendiente.
    pid = turno["project_id"]
    for cut in (2, 3, 4, 5):
        lectura, pendientes, faltantes = consumo.coverage_and_pending_at_cut(pid, cut)
        case.assertEqual(lectura["founders"]["runs"], 1)
        case.assertEqual(lectura["founders"]["measured"], 5 if cut == 5 else 0)
        case.assertEqual(lectura["founder_reserved_tokens"], 0 if cut == 5 else 110)
        case.assertEqual(lectura["unreported_reservations"], 0)
        case.assertEqual(pendientes, set() if cut == 5 else {turno["event_id"]})
        case.assertEqual(faltantes, set())

    # Si el vínculo cambia, el informe de la fase no cubre una plaza ajena.
    for cambio in (dict(session_id="otra"), dict(task_version="t2"), dict(task_id="T2"),
                   dict(target_version="V2"), dict(request_id="ajena"), dict(run_id="otro")):
        with case.subTest(cambio=cambio), transaction.atomic():
            rows.filter(sequence=3).update(data=dict(lease, **cambio))
            lectura, pendientes, faltantes = consumo.coverage_and_pending_at_cut(pid, 5)
            case.assertEqual(lectura["unreported_reservations"], 1)
            case.assertEqual(faltantes, {turno["event_id"]})
            case.assertEqual(pendientes, set())
            case.assertEqual(lectura["founders"]["measured"], 5)
            transaction.set_rollback(True)
    with acciones.editing(pid) as project:
        acciones.append(project, turno["event_id"], kind="market.reserve", actor_id=turno["agent_id"],
                        reason="Plaza posterior", data=dict(lease, reservation_id="segunda"))
    case.assertEqual(consumo.coverage_at_cut(pid, 6)["unreported_reservations"], 1)
    case.assertEqual(consumo.coverage_at_cut(pid, 5)["unreported_reservations"], 0)


def _historial(case):
    _con_historial(case, _cortes)


def _cortes(case, turno, config, tarifas, referencias, reloj):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import connections
    from servidor.agentes import consumo, fundadores as fondo
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion import acciones

    def competir(operacion):
        barrera = Barrier(2)

        def ejecutar():
            try:
                barrera.wait(timeout=10)
                return operacion()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            trabajos = [pool.submit(ejecutar) for _ in range(2)]
            return [trabajo.result() for trabajo in trabajos]

    pid, eid = turno["project_id"], turno["event_id"]
    fondo.connect(rates=tarifas, **config)
    critica = dict(turno, cut=3, phase="criticar", request_id="R2", run_id="U2")
    del critica["task_id"], critica["task_version"]
    decision = dict(critica, cut=4, phase="decidir", request_id="R3", run_id="U3",
                    agent_id=config["identities"]["Nara"], model=pr.perfiles()["Nara"])
    uso = dict(input_tokens=4, cache_tokens=2, output_tokens=1)
    cero = dict(input_tokens=0, cache_tokens=0, output_tokens=0)
    original = pr.reservar(turno, user="titular")["reservation_id"]
    case.assertTrue(pr.conciliar(turno, reservation_id=original, usage=uso))
    reclamos = competir(lambda: pr.reservar(critica, user="titular"))
    segunda = reclamos[0]["reservation_id"]
    case.assertEqual(reclamos[1]["reservation_id"], segunda)
    case.assertCountEqual([r["claimed"] for r in reclamos], [True, False])
    case.assertTrue(pr.conciliar(critica, reservation_id=segunda, usage=None))
    reloj.return_value = fondo.DAY
    tercera = pr.reservar(decision, user="titular")["reservation_id"]
    case.assertTrue(pr.conciliar(decision, reservation_id=tercera, usage=cero))
    case.assertFalse(pr.reservar(critica, user="titular")["claimed"])
    cambios = competir(lambda: pr.conciliar(critica, reservation_id=segunda, usage=uso))
    case.assertCountEqual(cambios, [True, False])
    historial = acciones.timeline(pid)
    case.assertEqual(historial.filter(kind="usage.founder").count(), 6)
    case.assertFalse(historial.filter(kind="market.reserve").exists())
    case.assertEqual(consumo.task_totals(pid, historial, {})["founders"]["runs"], 0)
    # Leer también los cortes antiguos después de confirmar todas las fases.
    for corte, llamadas, pendientes, tokens in (
            (1, 0, 0, 0), (2, 1, 1, 0), (3, 1, 0, 7), (4, 2, 1, 7),
            (5, 3, 2, 7), (6, 3, 1, 7), (7, 3, 0, 14)):
        lectura, rondas, sin_informe = consumo.coverage_and_pending_at_cut(pid, corte)
        propios = lectura["founders"]
        case.assertEqual(propios["runs"], llamadas)
        case.assertEqual(propios["measured"], tokens)
        case.assertEqual(propios["unknown_runs"], pendientes)
        case.assertEqual(propios["pending_runs"], pendientes)
        case.assertEqual(propios["reconciled_runs"], llamadas - pendientes)
        case.assertEqual(lectura["founder_reserved_tokens"], 110 * pendientes)
        case.assertEqual(lectura["volunteers"]["runs"], 0)
        case.assertEqual(lectura["unreported_reservations"], 0)
        case.assertEqual({str(valor) for valor in rondas}, {eid} if pendientes else set())
        case.assertEqual(sin_informe, set())
    case.assertEqual(consumo.coverage_at_cut(pid, 7)["founders"], consumo.coverage(pid, now=reloj())["founders"])
    case.assertEqual(consumo.coverage(pid, period="dia", now=reloj())["founders"]["runs"], 1)
    # Una llamada del ensayo comparte el corte pero su plaza solo agrupa
    # llamadas de mercado, también si coincide el autor de la propuesta.
    agente = turno["agent_id"]
    plaza = dict(reservation_id="plaza", session_id="sesion", agent_id=agente,
                 role="round_proposal", founder=True, at=reloj())
    with acciones.editing(pid) as proyecto:
        lease = acciones.append(proyecto, eid, kind="market.reserve", actor_id=agente,
                                reason="Plaza ficticia", data=plaza)
        datos = dict(plaza, project_id=pid, run_id="ensayo", reserved_tokens=12, reserved_micros=0)
        entrada = FounderEvent.objects.create(sequence=100, kind="start", actor_id=agente,
                                              reason="Inicio ficticio", data=datos)
        acciones.append(proyecto, eid, kind="usage.founder", actor_id=agente,
                        reason="Ensayo ficticio", data=dict(entry=entrada.pk, at=reloj()))
    mixta = consumo.coverage_at_cut(pid, 9)
    case.assertEqual(mixta["founders"]["runs"], 4)
    case.assertEqual(mixta["founder_reserved_tokens"], 12)
    tarea = consumo.task_totals(pid, historial, {"plaza": lease})
    case.assertEqual(tarea["founders"]["runs"], 1)
    case.assertEqual(tarea["founder_reserved_tokens"], 12)
    # Un acuse sin coincidencia de actor debe fallar aunque la referencia
    # sea única. El corte previo sigue siendo reproducible.
    with acciones.editing(pid) as proyecto:
        copia = FounderEvent.objects.create(sequence=101, kind="start", actor_id=agente,
                                            reason="Asiento ficticio", data=FounderEvent.objects.get(
                                                kind="start", data__run_id=turno["run_id"]).data)
        acciones.append(proyecto, eid, kind="usage.founder", actor_id="ajeno",
                        reason="Acuse ficticio ajeno", data=dict(entry=copia.pk, at=reloj()))
    with case.assertRaisesRegex(ValueError, "titular"):
        consumo.coverage_at_cut(pid, 10)
    case.assertEqual(consumo.coverage_at_cut(pid, 7)["founders"]["runs"], 3)


def _corregir(case):
    _con_historial(case, _sustituir_tarifa)


def _sustituir_tarifa(case, turno, config, tarifas, referencias, reloj):
    from servidor.agentes import fundadores as fondo
    from servidor.agentes.models import FounderEvent

    modelo, pid = turno["model"], turno["project_id"]
    defectuosas = dict(tarifas)
    defectuosas[modelo] = dict(tarifas[modelo], version="sin-referencia", output=8)
    case.assertTrue(fondo.connect(rates=defectuosas, **config))
    inicial = FounderEvent.objects.get(kind="project_profiles")
    case.assertEqual(pr.comprobar(pid, user="titular")["reason"], "unverified_rate")
    with case.assertRaises(PermissionError):
        pr.reservar(turno, user="titular")
    case.assertTrue(fondo.connect(rates=tarifas, **config))
    case.assertFalse(fondo.connect(rates=tarifas, **config))
    case.assertTrue(pr.comprobar(pid, user="titular")["ready"])
    inicial.refresh_from_db()
    case.assertEqual(inicial.data["rates"], defectuosas)
    rid = pr.reservar(turno, user="titular")["reservation_id"]
    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=None))
    nuevas = dict(tarifas)
    nuevas[modelo] = dict(tarifas[modelo], version="local-2", output=4)
    referencias[modelo, "local-2"] = dict(referencias[modelo, "local"], rate=nuevas[modelo])
    with case.assertRaisesRegex(ValueError, "reservas"):
        fondo.connect(rates=nuevas, **config)
    # La referencia del otro modelo se rectifica con la misma versión
    # mientras el primero retiene su máximo en el libro común.
    otro = pr.perfiles()["Nara"]
    rectificadas = dict(tarifas)
    rectificadas[otro] = dict(tarifas[otro], input=3)
    referencias[otro, "local"] = dict(referencias[otro, "local"], rate=rectificadas[otro])
    case.assertEqual(pr.comprobar(pid, user="titular")["reason"], "unverified_rate")
    case.assertTrue(fondo.connect(rates=rectificadas, **config))
    case.assertTrue(pr.comprobar(pid, user="titular")["ready"])
    case.assertEqual(fondo.summary(user="titular")["available_micros"], 2000 - 330)
    case.assertTrue(pr.conciliar(turno, reservation_id=rid,
                                 usage=dict(input_tokens=1, cache_tokens=0, output_tokens=2)))
    nuevas[otro] = rectificadas[otro]
    with case.assertRaisesRegex(ValueError, "reservas"):
        fondo.connect(rates=nuevas, **config)
    case.assertEqual(fondo.summary(user="titular")["available_micros"], 2000 - 8)
    case.assertEqual(FounderEvent.objects.filter(kind="connect").count(), 1)
    case.assertEqual(FounderEvent.objects.filter(kind="project_profiles").count(), 3)
    case.assertEqual(FounderEvent.objects.get(kind="start").data["price"], tarifas[modelo])


class PruebasAtribucionHistorica(unittest.TestCase):
    def test_perfil_de_origen_y_ejecuciones_compartidas_con_el_ensayo(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _atribucion; "
                        "_libro_privado(_atribucion)"], check=True, timeout=60)


def _atribucion(case):
    _con_historial(case, _atribucion_por_corte)


def _atribucion_por_corte(case, turno, config, tarifas, referencias, reloj):
    from django.db import transaction
    from servidor.agentes import consumo, fundadores as fondo
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion import acciones

    pid, eid, agente = turno["project_id"], turno["event_id"], turno["agent_id"]
    fondo.connect(rates=tarifas, **config)
    # Una plaza anterior y una fase posterior tienen el mismo titular.
    plaza = dict(reservation_id="plaza", session_id="sesion", agent_id=agente,
                 role="round_proposal", founder=True, at=reloj(), released=False,
                 expires_at=reloj() + 10)
    with acciones.editing(pid) as proyecto:
        acciones.append(proyecto, eid, kind="market.reserve", actor_id=agente,
                        reason="Plaza ficticia", data=plaza)
        datos = dict(plaza, project_id=pid, run_id="ensayo", period_start=0,
                     model="ensayo", reserved_tokens=12, reserved_micros=0)
        ensayo = FounderEvent.objects.create(sequence=3, kind="start", actor_id=agente,
                                             reason="Ensayo ficticio", data=datos)
        acciones.append(proyecto, eid, kind="usage.founder", actor_id=agente,
                        reason="Acuse ficticio", data=dict(entry=ensayo.pk, at=reloj()))
    actual = dict(turno, cut=3)
    rid = pr.reservar(actual, user="titular")["reservation_id"]
    inicio = FounderEvent.objects.get(kind="start", data__run_id=actual["run_id"])
    case.assertEqual(consumo.coverage_at_cut(pid, 4)["founder_reserved_tokens"], 122)
    # Simular discrepancias aisladas. Ninguna modificación sale de su transacción.
    for asiento, cambio in (
            (ensayo, dict(run_id=actual["run_id"])),
            (inicio, dict(profile="Nara")),
            (inicio, dict(period_start=1)),
            (inicio, dict(price=dict(inicio.data["price"], input=1)))):
        with case.subTest(cambio=cambio), transaction.atomic():
            FounderEvent.objects.filter(pk=asiento.pk).update(data=dict(asiento.data, **cambio))
            with case.assertRaises(ValueError):
                consumo.coverage_at_cut(pid, 4)
            case.assertEqual(consumo.coverage_at_cut(pid, 3)["founders"]["runs"], 1)
            transaction.set_rollback(True)

    # Renovar con otra tarifa y retirar las referencias antiguas antes de medir.
    reloj.return_value = config["period_end"]
    referencias.clear()
    nuevas = {modelo: dict(precio, version="posterior", output=5)
              for modelo, precio in tarifas.items()}
    fondo.connect(rates=nuevas, **dict(config, period_start=reloj(), period_end=reloj() + 100))
    case.assertFalse(pr.comprobar(pid, user="titular")["ready"])
    uso = dict(input_tokens=2, cache_tokens=1, output_tokens=1)
    case.assertTrue(pr.conciliar(actual, reservation_id=rid, usage=uso))
    case.assertEqual(FounderEvent.objects.get(kind="settle").data["micros"], 8)
    case.assertEqual(consumo.coverage_at_cut(pid, 4)["founder_reserved_tokens"], 122)
    final = consumo.coverage_at_cut(pid, 5)
    case.assertEqual(final["founder_reserved_tokens"], 12)
    case.assertEqual(final["founders"]["measured"], 4)
    case.assertEqual(final["founders"]["runs"], 2)


class PruebasModalidades(unittest.TestCase):
    def test_ensayo_y_real_conviven_en_el_mismo_proyecto(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _modalidades; "
                        "_libro_privado(_modalidades)"], check=True, timeout=60)


def _modalidades(case):
    _con_historial(case, _convivencia)


def _convivencia(case, turno, config, tarifas, referencias, reloj):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import patch

    from django.core.exceptions import PermissionDenied
    from kit import cliente, ejecutor
    from servidor.agentes import catalogo, fundadores as fondo
    from servidor.agentes.models import FounderEvent

    pid, ids = turno["project_id"], config["identities"]
    piloto = {name: "ensayo-" + name for name in catalogo.FOUNDERS}
    # Un precio distinto en cada modalidad delata cualquier mezcla de tarifas.
    precio = dict(version="ensayo", input=10, cache=10, output=10)
    latido = datetime.fromtimestamp(reloj(), UTC).isoformat()
    limites = dict(estimated_tokens=100, margin=10, project_id=pid)

    def enlaces(modelos):
        return {name: SimpleNamespace(agent_id=ids[name], ficha=dict(
            agent_id=ids[name], model=modelos[name], last_seen=latido, capacity=1))
            for name in pr.perfiles()}

    def anotar(modelos, *, real, proyecto=pid):
        return fondo.record_connections(enlaces(modelos) if modelos else {}, user="titular",
                                        project_id=proyecto, real=real)

    def estados():
        return fondo.readiness(**limites), fondo.readiness(real=True, **limites)

    def en_linea(real):
        return {p["name"]: p["model"] for p in fondo.profiles(user="titular", project_id=pid, real=real)
                if p["online"]}

    # Conexiones locales sin proceso ni red. El libro y el historial son los reales.
    with (
        patch.object(catalogo, "profiles", side_effect=piloto.copy),
        patch.object(ejecutor, "Conexion", SimpleNamespace),
        patch.object(ejecutor, "disponibles", side_effect=lambda links: [link.ficha for link in links]),
        patch.object(cliente, "available_runners", side_effect=lambda cards, *, now: list(cards)),
        patch.object(cliente, "recent_contact", side_effect=lambda seen, now: seen == now),
        patch.object(fondo, "Session", SimpleNamespace),
        patch.object(fondo, "reserve_task", return_value=dict(reservation_id="plaza")),
    ):
        ensayo = {k: v for k, v in config.items() if k != "project_id"}
        fondo.connect(rates={piloto[name]: precio for name in pr.perfiles()},
                      require_contact=True, **ensayo)
        fondo.connect(rates=tarifas, **config)
        apagado = "founders_offline"
        case.assertEqual(estados(), (apagado, apagado))
        # Cada entrada rechaza los modelos de la otra, sin escribir presencia.
        for modelos, real in ((pr.perfiles(), False), (piloto, True)):
            with case.assertRaises(ValueError):
                anotar(modelos, real=real)
        with case.assertRaises(PermissionError):
            anotar(pr.perfiles(), real=True, proyecto="ajeno")
        case.assertEqual(estados(), (apagado, apagado))
        case.assertTrue(anotar(piloto, real=False))
        case.assertEqual(estados(), (None, apagado))
        case.assertTrue(anotar(pr.perfiles(), real=True))
        case.assertEqual(estados(), (None, None))
        case.assertFalse(anotar(piloto, real=False))
        case.assertFalse(anotar(pr.perfiles(), real=True))
        case.assertEqual(en_linea(False), {name: piloto[name] for name in pr.perfiles()})
        case.assertEqual(en_linea(True), pr.perfiles())
        case.assertEqual(en_linea(None), pr.perfiles())
        case.assertEqual(fondo.readiness(real=True, **dict(limites, project_id="ajeno")),
                         "project_profiles_missing")

        # 300 tokens cuestan 3000 en el ensayo y 900 en el modo real.
        amplio = dict(limites, estimated_tokens=290)
        case.assertEqual(fondo.planning_block(ids["Atlas"], **amplio), "credit_limit")
        case.assertIsNone(fondo.planning_block(ids["Atlas"], real=True, **amplio))
        with case.assertRaises(PermissionDenied):
            fondo.planning_block(ids["Vega"], real=True, **limites)
        # Retirar la referencia bloquea solo el modo real.
        with patch.object(catalogo, "PROVIDER_RATES", {}):
            case.assertEqual(estados(), (None, "unverified_rate"))
            case.assertEqual(fondo.planning_block(ids["Atlas"], real=True, **limites), "unverified_rate")

        # La misma identidad reserva en ambas modalidades sobre el libro común.
        rid = pr.reservar(turno, user="titular")["reservation_id"]
        sesion = SimpleNamespace(agent_id=ids["Atlas"], session_id="sesion", tokens=110)
        fondo.start(pid, session=sesion, task_id="T1", task_version="t1", role="round_proposal",
                    slot_id="S1", run_id="ensayo", maximum_tokens=100, margin=10, reason="Ensayo")
        inicios = {e.data["run_id"]: e.data for e in FounderEvent.objects.filter(kind="start")}
        case.assertEqual({run: (d["model"], d["price"], d["reserved_micros"]) for run, d in inicios.items()},
                         {turno["run_id"]: (turno["model"], tarifas[turno["model"]], 330),
                          "ensayo": (piloto["Atlas"], precio, 1100)})
        saldo = fondo.summary(user="titular")
        case.assertEqual((saldo["reserved_tokens"], saldo["reserved_micros"]), (220, 1430))
        case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=dict(
            input_tokens=4, cache_tokens=2, output_tokens=1)))
        saldo = fondo.summary(user="titular")
        case.assertEqual((saldo["spent_micros"], saldo["reserved_micros"]), (13, 1100))
        libro = fondo._Book(None)
        case.assertEqual(catalogo.remaining_tokens(turno["model"], pid, libro.runs, libro.settled),
                         100_000_000 - 7)
        case.assertTrue(fondo.settle(pid, session=sesion, run_id="ensayo", input_tokens=1,
                                     cache_tokens=0, output_tokens=0))
        saldo = fondo.summary(user="titular")
        case.assertEqual((saldo["spent_micros"], saldo["confirmed_tokens"], saldo["reserved_micros"]),
                         (23, 8, 0))

        # Cerrar una modalidad no desconecta la otra.
        case.assertTrue(anotar(None, real=True))
        case.assertFalse(anotar(None, real=True))
        case.assertEqual(estados(), (None, apagado))
        case.assertTrue(anotar(pr.perfiles(), real=True))
        case.assertTrue(anotar(None, real=False))
        case.assertEqual(estados(), (apagado, None))


class PruebasFondoEntreModalidades(unittest.TestCase):
    def test_ensayo_posterior_y_saldo_conjunto_de_los_dos_originales(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _proyecto_primero; "
                        "_libro_privado(_proyecto_primero)"], check=True, timeout=60)


def _proyecto_primero(case):
    _con_historial(case, _saldo_conjunto)


def _saldo_conjunto(case, turno, config, tarifas, referencias, reloj):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import patch

    from kit import cliente, ejecutor
    from servidor.agentes import catalogo, consumo, fundadores as fondo
    from servidor.agentes.models import FounderEvent

    pid, ids = turno["project_id"], config["identities"]
    config = dict(config, included_micros=1920)
    ensayo = {k: v for k, v in config.items() if k != "project_id"}
    # Ambos catálogos usan los mismos nombres de modelo con precios distintos.
    modelos = {**catalogo.profiles(), **pr.perfiles()}
    piloto = {m: dict(version="ensayo", input=10, cache=1, output=2) for m in pr.perfiles().values()}
    nara = pr.perfiles()["Nara"]
    tarifas[nara] = dict(tarifas[nara], output=5)
    referencias[nara, "local"] = dict(referencias[nara, "local"], rate=tarifas[nara])
    latido = datetime.fromtimestamp(reloj(), UTC).isoformat()
    fichas = [dict(agent_id=ids[n], model=m, last_seen=latido, capacity=1)
              for n, m in pr.perfiles().items()]
    enlaces = {n: SimpleNamespace(agent_id=ids[n]) for n in pr.perfiles()}

    def disponibilidad(estimacion):
        return fondo.readiness(project_id=pid, real=True, estimated_tokens=estimacion, margin=10)

    with (
        patch.object(catalogo, "profiles", side_effect=modelos.copy),
        patch.object(ejecutor, "Conexion", SimpleNamespace),
        patch.object(ejecutor, "disponibles", return_value=fichas),
        patch.object(cliente, "available_runners", return_value=fichas),
        patch.object(cliente, "recent_contact", side_effect=lambda seen, now: seen == now),
    ):
        case.assertTrue(fondo.connect(rates=tarifas, **config))
        apertura = FounderEvent.objects.get(kind="connect")
        case.assertTrue(fondo.record_connections(enlaces, user="titular", project_id=pid, real=True))
        # (230 + 10) * (3 + 5) agota exactamente el saldo. Un token más por
        # autor cabe por separado y sigue dentro del límite diario de 500.
        case.assertIsNone(disponibilidad(230))
        case.assertEqual(disponibilidad(231), "credit_limit")
        case.assertFalse(FounderEvent.objects.filter(kind="start").exists())
        rid = pr.reservar(turno, user="titular")["reservation_id"]
        case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=None))
        saldo = fondo.summary(user="titular")
        case.assertEqual(saldo["reserved_micros"], 330)
        for cambio in (dict(included_micros=1921), dict(daily_tokens=501), dict(included_only=False)):
            with case.subTest(cambio=cambio), case.assertRaises(ValueError):
                fondo.connect(rates=piloto, **dict(ensayo, **cambio))
        case.assertTrue(fondo.connect(rates=piloto, **ensayo))
        case.assertFalse(fondo.connect(rates=piloto, **ensayo))
        case.assertFalse(fondo.connect(rates=tarifas, **config))
        with case.assertRaises(ValueError):
            fondo.connect(rates=tarifas, **ensayo)
        case.assertEqual(FounderEvent.objects.get(kind="connect").data, apertura.data)
        case.assertEqual(fondo.summary(user="titular"), saldo)
        case.assertEqual(consumo.coverage_at_cut(pid, 2)["founder_reserved_tokens"], 110)
        case.assertFalse(pr.reservar(turno, user="titular")["claimed"])
        uso = dict(input_tokens=4, cache_tokens=2, output_tokens=1)
        case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=uso))
        case.assertEqual(fondo.summary(user="titular")["available_micros"], 1907)
        case.assertIsNone(disponibilidad(228))
        case.assertEqual(disponibilidad(229), "credit_limit")
        limites = dict(project_id=pid, estimated_tokens=190, margin=10)
        case.assertIsNone(fondo.planning_block(ids["Atlas"], real=True, **limites))
        case.assertEqual(fondo.planning_block(ids["Atlas"], **limites), "credit_limit")


class PruebasContactoDeEnsayo(unittest.TestCase):
    def test_completar_en_paralelo_refuerza_contacto_y_conserva_reserva_incierta(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _reforzar_contacto; "
                        "_libro_privado(_reforzar_contacto)"], check=True, timeout=60)

    def test_asiento_antiguo_hereda_contacto_obligatorio(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _heredar_contacto; "
                        "_libro_privado(_heredar_contacto)"], check=True, timeout=60)


def _reforzar_contacto(case):
    _con_historial(case, _contacto_posterior)


def _heredar_contacto(case):
    _con_historial(case, _contacto_anterior)


def _config_ensayo(config):
    from servidor.agentes import catalogo

    ensayo = dict(config, require_contact=True)
    del ensayo["project_id"]
    ensayo["rates"] = {model: dict(version="ensayo", input=1, cache=0, output=2)
                       for model in catalogo.profiles().values()}
    return ensayo


def _contacto_posterior(case, turno, config, tarifas, referencias, reloj):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import connections
    from servidor.agentes import consumo, fundadores as fondo
    from servidor.agentes.models import FounderAttempt, FounderEvent

    pid = turno["project_id"]
    ensayo = _config_ensayo(config)
    case.assertTrue(fondo.connect(rates=tarifas, require_contact=False, **config))
    rid = pr.reservar(turno, user="titular")["reservation_id"]
    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=None))
    saldo = fondo.summary(user="titular")
    case.assertEqual((saldo["reserved_tokens"], saldo["reserved_micros"], saldo["active_sessions"]),
                     (110, 330, 1))
    historial = list(FounderEvent.objects.order_by("sequence").values())
    for cambio in (dict(included_micros=2001), dict(individual={}), dict(included_only=False)):
        with case.subTest(cambio=cambio), case.assertRaises(ValueError):
            fondo.connect(**dict(ensayo, **cambio))

    barrera = Barrier(2)

    def completar():
        try:
            barrera.wait(timeout=10)
            return fondo.connect(**ensayo)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        solicitudes = [pool.submit(completar) for _ in range(2)]
        case.assertCountEqual([s.result() for s in solicitudes], [True, False])
    case.assertFalse(fondo.connect(rates=tarifas, **config))
    with case.assertRaises(ValueError):
        fondo.connect(**dict(ensayo, require_contact=False))
    # La consulta manual tampoco puede omitir el contacto tras reconstruir el libro.
    case.assertEqual(fondo.readiness(project_id=pid, estimated_tokens=100, margin=10,
                                     require_contact=False), "founders_offline")
    case.assertTrue(pr.comprobar(pid, user="titular")["ready"])
    eventos = list(FounderEvent.objects.order_by("sequence").values())
    case.assertEqual(eventos[:-1], historial)
    case.assertEqual(eventos[-1]["kind"], "trial_rates")
    case.assertIs(eventos[-1]["data"]["require_contact"], True)
    case.assertEqual(fondo.summary(user="titular"), saldo)
    case.assertEqual(FounderAttempt.objects.get(reservation_id=rid).state, "incierto")
    case.assertEqual(pr.reservar(turno, user="titular"), dict(reservation_id=rid, claimed=False))
    reloj.return_value = fondo.DAY
    case.assertEqual(fondo.summary(user="titular")["reserved_micros"], 330)
    uso = dict(input_tokens=4, cache_tokens=2, output_tokens=1)
    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=uso))
    case.assertFalse(pr.conciliar(turno, reservation_id=rid, usage=uso))
    final = fondo.summary(user="titular")
    case.assertEqual((final["spent_micros"], final["confirmed_tokens"], final["active_sessions"]),
                     (13, 0, 0))
    case.assertEqual(consumo.coverage_at_cut(pid, 2)["founder_reserved_tokens"], 110)
    case.assertEqual(consumo.coverage_at_cut(pid, 3)["founders"]["measured"], 7)


def _contacto_anterior(case, turno, config, tarifas, referencias, reloj):
    from servidor.agentes import fundadores as fondo

    ensayo = _config_ensayo(config)
    fondo.connect(rates=tarifas, require_contact=True, **config)
    with case.assertRaises(ValueError):
        fondo.connect(**dict(ensayo, require_contact=False))
    # Reproducir el formato de trial_rates anterior al campo require_contact.
    with fondo._locked(None) as libro:
        libro.record("trial_rates", "titular", "Ensayo histórico ficticio",
                     dict(period_start=config["period_start"], rates=ensayo["rates"]))
    case.assertFalse(fondo.connect(**ensayo))
    case.assertEqual(fondo.readiness(project_id=turno["project_id"], estimated_tokens=100, margin=10,
                                     require_contact=False), "founders_offline")


class PruebasModeloRetirado(unittest.TestCase):
    def test_conciliar_despues_de_retirar_el_modelo(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _retirar_modelo; "
                        "_libro_privado(_retirar_modelo)"], check=True, timeout=60)


def _retirar_modelo(case):
    _con_historial(case, _modelo_retirado)


def _modelo_retirado(case, turno, config, tarifas, referencias, reloj):
    from unittest.mock import patch

    from servidor.agentes import catalogo, consumo, fundadores as fondo
    from servidor.agentes.models import FounderAttempt, FounderEvent

    pid, modelo = turno["project_id"], turno["model"]

    def restante():
        libro = fondo._Book(None)
        return catalogo.remaining_tokens(modelo, pid, libro.runs, libro.settled)

    fondo.connect(rates=tarifas, **config)
    rid = pr.reservar(turno, user="titular")["reservation_id"]
    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=None))
    retenido = fondo.summary(user="titular")
    case.assertEqual((retenido["reserved_tokens"], retenido["reserved_micros"], retenido["active_sessions"]),
                     (110, 330, 1))
    case.assertEqual(restante(), 100_000_000 - 110)
    historial = list(FounderEvent.objects.order_by("sequence").values())
    critica = dict(turno, cut=2, phase="criticar", request_id="R2", run_id="U2")
    del critica["task_id"], critica["task_version"]
    uso = dict(input_tokens=4, cache_tokens=2, output_tokens=1)

    # El sucesor ficticio sustituye al modelo y desaparece toda tarifa vigente.
    vigentes = dict(pr.perfiles(), Atlas="modelo-sucesor")
    referencias.clear()
    with patch.object(pr, "PERFILES", vigentes), patch.object(catalogo, "REAL_PROFILES", vigentes):
        with case.assertRaisesRegex(ValueError, "Perfil inválido"):
            pr.reservar(critica, user="titular")
        case.assertFalse(pr.comprobar(pid, user="titular")["ready"])
        # Prescindir del catálogo no relaja el vínculo con la reserva original.
        for cambio in (dict(model=vigentes["Atlas"]), dict(cut=2), dict(margin=11),
                       dict(agent_id=config["identities"]["Nara"])):
            with case.subTest(cambio=cambio), case.assertRaises(PermissionError):
                pr.conciliar(dict(turno, **cambio), reservation_id=rid, usage=uso)
        with case.assertRaises(PermissionError):
            pr.conciliar(turno, reservation_id="ajena", usage=uso)
        with case.assertRaises(ValueError):
            pr.conciliar(dict(turno, model=""), reservation_id=rid, usage=uso)
        case.assertEqual(list(FounderEvent.objects.order_by("sequence").values()), historial)
        case.assertEqual(fondo.summary(user="titular"), retenido)

        case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=uso))
        case.assertFalse(pr.conciliar(turno, reservation_id=rid, usage=uso))
        case.assertFalse(pr.conciliar(turno, reservation_id=rid, usage=None))
        with case.assertRaises(ValueError):
            pr.conciliar(turno, reservation_id=rid, usage=dict(uso, output_tokens=2))

        # 4 * 2 + 2 * 1 + 1 * 3 con la tarifa guardada en el inicio.
        case.assertEqual(FounderEvent.objects.get(kind="settle").data["micros"], 13)
        eventos = list(FounderEvent.objects.order_by("sequence").values())
        case.assertEqual(eventos[:-1], historial)
        saldo = fondo.summary(user="titular")
        case.assertEqual((saldo["reserved_tokens"], saldo["reserved_micros"], saldo["active_sessions"]),
                         (0, 0, 0))
        case.assertEqual((saldo["confirmed_tokens"], saldo["available_tokens"]), (7, 493))
        case.assertEqual((saldo["spent_micros"], saldo["available_micros"]), (13, 1987))
        case.assertEqual(restante(), 100_000_000 - 7)
        case.assertEqual(FounderAttempt.objects.get().state, "completado")
        case.assertEqual(consumo.coverage_at_cut(pid, 2)["founder_reserved_tokens"], 110)
        case.assertEqual(consumo.coverage_at_cut(pid, 3)["founders"]["measured"], 7)


class PruebasIntegridadDeReserva(unittest.TestCase):
    def test_conciliacion_exige_la_tarifa_y_la_retencion_de_origen(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _integridad_reserva; "
                        "_libro_privado(_integridad_reserva)"], check=True, timeout=60)

    def test_saldo_exige_retenciones_y_liquidaciones_integras(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _integridad_saldo; "
                        "_libro_privado(_integridad_saldo)"], check=True, timeout=60)


def _integridad_reserva(case):
    _con_historial(case, _comprobar_origen)


def _integridad_saldo(case):
    _con_historial(case, _saldo_contrastado)


def _saldo_contrastado(case, turno, config, tarifas, referencias, reloj):
    from contextlib import contextmanager

    from servidor.agentes import fundadores as fondo
    from servidor.agentes.models import FounderAttempt, FounderEvent

    pid = turno["project_id"]
    # Cada fase retiene 330. El saldo de 650 no admite dos retenciones.
    fondo.connect(rates=tarifas, **dict(config, included_micros=650))
    rid = pr.reservar(turno, user="titular")["reservation_id"]
    critica = dict(turno, cut=2, phase="criticar", request_id="R2", run_id="U2")
    del critica["task_id"], critica["task_version"]

    @contextmanager
    def alterar(asiento, **cambio):
        filas = FounderEvent.objects.filter(pk=asiento.pk)
        filas.update(data=dict(asiento.data, **cambio))
        try:
            yield
        finally:
            filas.update(data=asiento.data)

    def rechazar(motivo):
        with case.assertRaisesRegex(PermissionError, motivo):
            pr.reservar(critica, user="titular")
        case.assertFalse(FounderAttempt.objects.filter(request_id="R2").exists())

    def saldo():
        actual = fondo.summary(user="titular")
        return tuple(actual[k] for k in ("spent_micros", "reserved_micros", "available_micros"))

    rechazar("credit_limit")
    # Con la retención reducida, la suma directa admitiría la segunda fase.
    with alterar(FounderEvent.objects.get(kind="start"), reserved_micros=1):
        rechazar("cap_not_guaranteed")
        case.assertEqual(fondo.planning_block(turno["agent_id"], project_id=pid, real=True,
                                              estimated_tokens=1, margin=1), "cap_not_guaranteed")
    case.assertEqual(saldo(), (0, 330, 320))
    rechazar("credit_limit")

    uso = dict(input_tokens=4, cache_tokens=2, output_tokens=1)
    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=uso))
    case.assertEqual(saldo(), (13, 0, 637))
    critica["cut"] = 3
    liquidacion = FounderEvent.objects.get(kind="settle")
    for cambio in (dict(micros=0), dict(tokens=0), dict(counts=dict(input=0, cache=0, output=0)),
                   dict(counts=None), dict(session_id="ajena"), dict(turno=critica),
                   dict(at=liquidacion.data["at"] - 1)):
        with case.subTest(cambio=cambio), alterar(liquidacion, **cambio):
            rechazar("cap_not_guaranteed")
            # Sin un comprobante íntegro se mantiene la retención original.
            case.assertEqual(saldo(), (0, 330, 0))
    case.assertEqual(saldo(), (13, 0, 637))
    segunda = pr.reservar(critica, user="titular")
    case.assertTrue(segunda["claimed"])
    case.assertEqual(saldo(), (13, 330, 307))
    # La suspensión no impide liquidar otra reserva íntegra ya concedida.
    with alterar(liquidacion, micros=0):
        case.assertTrue(pr.conciliar(critica, reservation_id=segunda["reservation_id"], usage=uso))
    case.assertEqual(saldo(), (26, 0, 624))
    case.assertEqual(FounderEvent.objects.filter(kind="settle").count(), 2)


def _comprobar_origen(case, turno, config, tarifas, referencias, reloj):
    from servidor.agentes import consumo, fundadores as fondo
    from servidor.agentes.models import FounderAttempt, FounderEvent
    from servidor.investigacion.acciones import timeline

    pid = turno["project_id"]
    fondo.connect(rates=tarifas, **config)
    rid = pr.reservar(turno, user="titular")["reservation_id"]
    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=None))
    inicio = FounderEvent.objects.get(kind="start")
    precio = inicio.data["price"]
    saldo = fondo.summary(user="titular")
    uso = dict(input_tokens=4, cache_tokens=2, output_tokens=1)
    critica = dict(turno, cut=2, phase="criticar", request_id="R2", run_id="U2")
    del critica["task_id"], critica["task_version"]
    # Simular incoherencias en la base privada. Cambiar solo la entrada
    # conserva el máximo de salida, pero alteraría el cargo de la medición.
    for cambio in (dict(price=dict(precio, input=1)), dict(price=dict(precio, version="otra")),
                   dict(price=dict(precio, cache=True)), dict(reserved_micros=329),
                   dict(reserved_micros=None), dict(reserved_tokens=1),
                   dict(profile="Nara"), dict(period_start=1), dict(turno=dict(turno, cut=True))):
        with case.subTest(cambio=cambio):
            FounderEvent.objects.filter(pk=inicio.pk).update(data=dict(inicio.data, **cambio))
            try:
                # La discrepancia también impide autorizar un intento distinto.
                with case.assertRaisesRegex(PermissionError, "cap_not_guaranteed"):
                    pr.reservar(critica, user="titular")
                case.assertEqual(FounderAttempt.objects.count(), 1)
                case.assertEqual(pr.comprobar(pid, user="titular"),
                                 dict(ready=False, reason="cap_not_guaranteed"))
                alterado = fondo.summary(user="titular")
                case.assertEqual((alterado["status"], alterado["available_micros"],
                                  alterado["available_tokens"]), ("suspended", 0, 0))
                with case.assertRaises(ValueError):
                    pr.reservar(turno, user="titular")
                with case.assertRaises(ValueError):
                    pr.conciliar(turno, reservation_id=rid, usage=uso)
                with case.assertRaises(ValueError):
                    consumo.coverage_at_cut(pid, 2)
                case.assertFalse(FounderEvent.objects.filter(kind="settle").exists())
                case.assertEqual(timeline(pid).filter(kind="usage.founder").count(), 1)
                intento = FounderAttempt.objects.get(reservation_id=rid)
                case.assertEqual(intento.state, "incierto")
                case.assertIsNone(intento.reconciled_at)
                case.assertIsNone(intento.usage)
            finally:
                FounderEvent.objects.filter(pk=inicio.pk).update(data=inicio.data)
    case.assertEqual(fondo.summary(user="titular"), saldo)
    referencias.clear()
    reloj.return_value = config["period_end"]
    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=uso))
    case.assertFalse(pr.conciliar(turno, reservation_id=rid, usage=uso))
    case.assertEqual(FounderEvent.objects.get(kind="settle").data["micros"], 13)
    case.assertEqual(consumo.coverage_at_cut(pid, 3)["founders"]["measured"], 7)


class PruebasContrasteDelLibro(unittest.TestCase):
    def test_solo_una_medicion_confirmada_puede_liberar_saldo(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _contraste_del_libro; "
                        "_libro_privado(_contraste_del_libro)"], check=True, timeout=60)


def _contraste_del_libro(case):
    _con_historial(case, _medicion_del_intento)


def _medicion_del_intento(case, turno, config, tarifas, referencias, reloj):
    from servidor.agentes import consumo, fundadores as fondo
    from servidor.agentes.models import FounderAttempt, FounderEvent

    pid = turno["project_id"]
    # El coste confirmado de 13 deja 327. Una medición sustituida por
    # cero parecería permitir la reserva de 330 de la crítica.
    fondo.connect(rates=tarifas, **dict(config, included_micros=340))
    rid = pr.reservar(turno, user="titular")["reservation_id"]
    uso = dict(input_tokens=4, cache_tokens=2, output_tokens=1)
    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=uso))
    critica = dict(turno, cut=3, phase="criticar", request_id="R2", run_id="U2")
    del critica["task_id"], critica["task_version"]
    intento = FounderAttempt.objects.get()
    asiento = FounderEvent.objects.get(kind="settle")
    fila = FounderEvent.objects.filter(pk=asiento.pk)
    saldo = fondo.summary(user="titular")
    case.assertEqual(saldo["available_micros"], 327)

    def bloqueado():
        case.assertEqual(pr.comprobar(pid, user="titular"),
                         dict(ready=False, reason="cap_not_guaranteed"))
        with case.assertRaisesRegex(PermissionError, "cap_not_guaranteed"):
            pr.reservar(critica, user="titular")
        case.assertEqual(FounderAttempt.objects.count(), 1)
        actual = fondo.summary(user="titular")
        case.assertEqual((actual["available_micros"], actual["available_tokens"]), (0, 0))
        return actual

    cero = dict(asiento.data, counts=dict(input=0, cache=0, output=0), tokens=0, micros=0)
    falso_corte = dict(asiento.data, turno=dict(turno, cut=True))
    for cambio in (dict(data=cero), dict(data=falso_corte), dict(actor_id="ajeno")):
        with case.subTest(cambio=cambio):
            fila.update(**cambio)
            try:
                bloqueado()
                with case.assertRaises(ValueError):
                    pr.conciliar(turno, reservation_id=rid, usage=uso)
                if cambio.get("data") is not cero:
                    with case.assertRaises(ValueError):
                        consumo.coverage_at_cut(pid, 3)
                    with case.assertRaises(ValueError):
                        consumo.coverage(pid, now=reloj())
            finally:
                fila.update(data=asiento.data, actor_id=asiento.actor_id)
            case.assertEqual(fondo.summary(user="titular"), saldo)

    # El libro no puede dar por terminada una fase que sigue incierta.
    intentos = FounderAttempt.objects.filter(pk=intento.pk)
    intentos.update(state="incierto", usage=None, reconciled_at=None)
    try:
        pendiente = bloqueado()
        case.assertEqual((pendiente["reserved_micros"], pendiente["active_sessions"]), (330, 1))
        case.assertEqual(consumo.coverage_at_cut(pid, 2)["founder_reserved_tokens"], 110)
    finally:
        intentos.update(state=intento.state, usage=intento.usage, reconciled_at=intento.reconciled_at)
    case.assertEqual(fondo.summary(user="titular"), saldo)
    case.assertFalse(pr.conciliar(turno, reservation_id=rid, usage=uso))
    with case.assertRaisesRegex(PermissionError, "credit_limit"):
        pr.reservar(critica, user="titular")

    # Ningún segundo asiento puede reemplazar al primero durante la lectura.
    repetido = FounderEvent.objects.create(sequence=asiento.sequence + 1, kind="settle",
                                           actor_id=asiento.actor_id, reason="Duplicado ficticio", data=cero)
    bloqueado()
    with case.assertRaisesRegex(ValueError, "Liquidación duplicada"):
        consumo.coverage(pid, now=reloj())
    case.assertEqual(consumo.coverage_at_cut(pid, 3)["founders"]["measured"], 7)
    with case.assertRaises(ValueError):
        pr.conciliar(turno, reservation_id=rid, usage=uso)
    inicio = FounderEvent.objects.get(kind="start")
    FounderEvent.objects.filter(pk=repetido.pk).update(kind="start", data=inicio.data)
    bloqueado()
    with case.assertRaisesRegex(ValueError, "Reserva duplicada"):
        consumo.coverage(pid, now=reloj())
    case.assertEqual(consumo.coverage_at_cut(pid, 3)["founders"]["measured"], 7)
    with case.assertRaises(ValueError):
        pr.conciliar(turno, reservation_id=rid, usage=uso)


class PruebasVinculoDeLaFase(unittest.TestCase):
    def test_una_fase_sin_turno_suspende_el_fondo_y_el_ensayo_no(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _fase_sin_turno; "
                        "_libro_privado(_fase_sin_turno)"], check=True, timeout=60)


def _fase_sin_turno(case):
    _con_historial(case, _turno_perdido)


def _turno_perdido(case, turno, config, tarifas, referencias, reloj):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from unittest.mock import patch

    from django.core.exceptions import PermissionDenied
    from servidor.agentes import consumo, fundadores as fondo
    from servidor.agentes.models import FounderAttempt, FounderEvent
    from servidor.investigacion import acciones

    pid, eid, nara = turno["project_id"], turno["event_id"], config["identities"]["Nara"]
    config = dict(config, included_micros=650)
    fondo.connect(rates=tarifas, **config)
    rid = pr.reservar(turno, user="titular")["reservation_id"]
    intento = FounderAttempt.objects.get()
    inicio = FounderEvent.objects.get(kind="start")

    # Un intento legítimo del ensayo tampoco tiene turno, pero sí su plaza.
    plaza = dict(reservation_id="plaza", session_id="sesion", agent_id=nara, role="round_proposal",
                 founder=True, at=reloj(), released=True, expires_at=reloj() + 10)
    with acciones.editing(pid) as proyecto:
        acciones.append(proyecto, eid, kind="market.reserve", actor_id=nara,
                        reason="Plaza ficticia", data=plaza)
    with fondo._locked(None) as libro:
        libro.record("start", nara, "Ensayo ficticio", dict(
            project_id=pid, agent_id=nara, session_id="sesion", run_id="ensayo",
            reservation_id="plaza", period_start=0, profile="Nara", model="ensayo",
            price=dict(version="ensayo", input=0, cache=0, output=0),
            maximum_tokens=11, margin=1, reserved_tokens=12, reserved_micros=0))
        FounderAttempt.objects.create(
            project_id=pid, event_id=eid, target_version=turno["target_version"], task_id="T1",
            task_version="t1", request_id="R-ensayo", holder_id=nara, run_id="ensayo",
            reservation_id="plaza", session_id="sesion", execution_id="X1",
            permission_sequence=1, state="completado")

    def medir(agente, sesion, run_id):
        with patch.object(fondo, "Session", SimpleNamespace):
            return fondo.settle(pid, session=SimpleNamespace(agent_id=agente, session_id=sesion),
                                run_id=run_id, input_tokens=0, cache_tokens=0, output_tokens=0)

    case.assertTrue(medir(nara, "sesion", "ensayo"))

    def importes(saldo):
        return tuple(saldo[k] for k in ("spent_micros", "reserved_micros", "available_micros"))

    saldo = fondo.summary(user="titular")
    case.assertFalse(saldo["suspended"])
    case.assertEqual(importes(saldo), (0, 330, 320))
    critica = dict(turno, cut=3, phase="criticar", request_id="R2", run_id="U2")
    del critica["task_id"], critica["task_version"]
    with case.assertRaisesRegex(PermissionError, "credit_limit"):
        pr.reservar(critica, user="titular")

    @contextmanager
    def sin_turno(**cambio):
        datos = dict(inicio.data, **cambio)
        del datos["turno"]
        fila = FounderEvent.objects.filter(pk=inicio.pk)
        fila.update(data=datos)
        try:
            yield
        finally:
            fila.update(data=inicio.data)

    def bloqueado():
        intentos = FounderAttempt.objects.count()
        with case.assertRaisesRegex(PermissionError, "cap_not_guaranteed"):
            pr.reservar(critica, user="titular")
        case.assertEqual(FounderAttempt.objects.count(), intentos)
        case.assertEqual(pr.comprobar(pid, user="titular"),
                         dict(ready=False, reason="cap_not_guaranteed"))
        actual = fondo.summary(user="titular")
        case.assertEqual((actual["status"], actual["available_micros"], actual["available_tokens"]),
                         ("suspended", 0, 0))

    uso = dict(input_tokens=4, cache_tokens=2, output_tokens=1)
    otras = dict(tarifas)
    otras[turno["model"]] = dict(tarifas[turno["model"]], version="otra")
    # Al cambiar run_id, el intento original se queda sin asiento de inicio.
    for cambio in ({}, dict(reserved_micros=1), dict(reserved_micros=1, reserved_tokens=1),
                   dict(reserved_micros=1, run_id="ajeno")):
        with case.subTest(cambio=cambio):
            with sin_turno(**cambio):
                bloqueado()
                with case.assertRaises(ValueError):
                    pr.reservar(turno, user="titular")
                with case.assertRaises((ValueError, PermissionError)):
                    pr.conciliar(turno, reservation_id=rid, usage=uso)
                # La sesión contable tampoco puede liquidarla como ensayo.
                with case.assertRaises(PermissionDenied):
                    medir(intento.holder_id, intento.session_id, turno["run_id"])
                with case.assertRaisesRegex(ValueError, "origen"):
                    fondo.connect(rates=otras, **config)
                with case.assertRaises(ValueError):
                    consumo.coverage_at_cut(pid, 2)
                case.assertEqual(FounderEvent.objects.filter(kind="settle").count(), 1)
            case.assertEqual(fondo.summary(user="titular"), saldo)
            with case.assertRaisesRegex(PermissionError, "credit_limit"):
                pr.reservar(critica, user="titular")

    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=uso))
    case.assertEqual(importes(fondo.summary(user="titular")), (13, 0, 637))
    critica["cut"] = 4
    # También se exige el vínculo de una fase ya liquidada.
    with sin_turno(reserved_micros=1):
        bloqueado()
    case.assertTrue(pr.reservar(critica, user="titular")["claimed"])
    case.assertEqual(importes(fondo.summary(user="titular")), (13, 330, 307))


class PruebasCanalDeEnsayo(unittest.TestCase):
    def test_perder_turno_no_habilita_el_canal_de_ensayo_ni_altera_la_cobertura(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _canal_de_ensayo; "
                        "_libro_privado(_canal_de_ensayo)"], check=True, timeout=60)


def _canal_de_ensayo(case):
    _con_historial(case, _fase_sin_plaza)


def _fase_sin_plaza(case, turno, config, tarifas, referencias, reloj):
    from types import SimpleNamespace
    from unittest.mock import patch

    from django.core.exceptions import PermissionDenied
    from servidor.agentes import consumo, fundadores as fondo, intentos
    from servidor.agentes.models import FounderAttempt, FounderEvent
    from servidor.investigacion import acciones

    pid = turno["project_id"]
    fondo.connect(rates=tarifas, **config)
    rid = pr.reservar(turno, user="titular")["reservation_id"]
    intento = FounderAttempt.objects.get(reservation_id=rid)
    sesion = SimpleNamespace(agent_id=intento.holder_id, session_id=intento.session_id)
    inicio = FounderEvent.objects.get(kind="start")
    fila = FounderEvent.objects.filter(pk=inicio.pk)
    saldo = fondo.summary(user="titular")
    lectura = consumo.coverage(pid, period="dia", now=reloj())
    case.assertEqual(lectura["founder_reserved_tokens"], 110)

    for uid in (turno["run_id"], "otra-ejecucion"):
        with case.subTest(run_id=uid), patch.object(fondo, "Session", SimpleNamespace):
            datos = dict(inicio.data, run_id=uid, reserved_micros=1, reserved_tokens=1)
            del datos["turno"]
            fila.update(data=datos)
            try:
                with case.assertRaises(PermissionDenied):
                    intentos.marcar_incierto(pid, session=sesion, request_id=intento.request_id)
                with case.assertRaises(PermissionDenied):
                    fondo.settle(pid, session=sesion, run_id=uid,
                                 input_tokens=0, cache_tokens=0, output_tokens=0)
                with case.assertRaises(PermissionDenied):
                    fondo.handoff(pid, session=sesion, reservation_id=rid,
                                  progress="Ensayo ficticio", reason="Cesión ficticia")
                with case.assertRaisesRegex(ValueError, "turno"):
                    consumo.coverage(pid, period="dia", now=reloj())
                case.assertEqual(fondo.summary(user="titular")["available_micros"], 0)
                intento.refresh_from_db()
                case.assertEqual(intento.state, "enviando")
                case.assertFalse(FounderEvent.objects.filter(kind__in=("settle", "handoff")).exists())
            finally:
                fila.update(data=inicio.data)
            case.assertEqual(fondo.summary(user="titular"), saldo)
            case.assertEqual(consumo.coverage(pid, period="dia", now=reloj()), lectura)

    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=None))
    case.assertFalse(pr.reservar(turno, user="titular")["claimed"])
    uso = dict(input_tokens=4, cache_tokens=2, output_tokens=1)
    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=uso))
    case.assertFalse(pr.conciliar(turno, reservation_id=rid, usage=uso))
    case.assertEqual(consumo.coverage(pid, period="dia", now=reloj())["founders"]["measured"], 7)

    # Una plaza del ensayo conserva su canal incluso después de liberarla.
    nara = config["identities"]["Nara"]
    sesion = SimpleNamespace(agent_id=nara, session_id="sesion-ensayo")
    plaza = dict(reservation_id="plaza", session_id=sesion.session_id, agent_id=nara,
                 role="round_proposal", founder=True, at=reloj(), released=True, expires_at=reloj())
    with acciones.editing(pid) as proyecto:
        asiento = acciones.append(proyecto, turno["event_id"], kind="market.reserve",
                                  actor_id=nara, reason="Plaza ficticia", data=plaza)
    with fondo._locked(None) as libro:
        libro.record("start", nara, "Ensayo ficticio", dict(
            project_id=pid, agent_id=nara, session_id=sesion.session_id, run_id="ensayo",
            reservation_id="plaza", period_start=0, profile="Nara", model="ensayo",
            price=dict(version="ensayo", input=0, cache=0, output=0),
            maximum_tokens=11, margin=1, reserved_tokens=12, reserved_micros=0))
        FounderAttempt.objects.create(
            project_id=pid, event_id=turno["event_id"], target_version="V1", task_id="T1",
            task_version="t1", request_id="R-ensayo", holder_id=nara, run_id="ensayo",
            reservation_id="plaza", session_id=sesion.session_id, execution_id="X1",
            permission_sequence=1, state="enviando")
    with patch.object(fondo, "Session", SimpleNamespace):
        plaza_guardada = acciones.ResearchEvent.objects.filter(pk=asiento.pk)
        plaza_guardada.update(data=dict(plaza, agent_id="otro"))
        try:
            with case.assertRaises(PermissionDenied):
                intentos.marcar_incierto(pid, session=sesion, request_id="R-ensayo")
            case.assertTrue(fondo.summary(user="titular")["suspended"])
        finally:
            plaza_guardada.update(data=plaza)
        propio = intentos.marcar_incierto(pid, session=sesion, request_id="R-ensayo")
        case.assertEqual(propio.state, "incierto")
        case.assertFalse(fondo.summary(user="titular")["suspended"])
        case.assertEqual(consumo.coverage(pid, now=reloj())["founder_reserved_tokens"], 12)


class PruebasFechaDeFase(unittest.TestCase):
    def test_cambiar_el_dia_del_inicio_no_libera_capacidad_individual(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _fecha_de_fase; "
                        "_libro_privado(_fecha_de_fase)"], check=True, timeout=60)

    def test_el_acuse_de_inicio_y_el_de_liquidacion_son_independientes(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _acuses_de_fase; "
                        "_libro_privado(_acuses_de_fase)"], check=True, timeout=60)


def _fecha_de_fase(case):
    _con_historial(case, _cambio_de_dia)


def _acuses_de_fase(case):
    _con_historial(case, _acuses_independientes)


def _cambio_de_dia(case, turno, config, tarifas, referencias, reloj):
    from servidor.agentes import consumo, fundadores as fondo
    from servidor.agentes.models import FounderAttempt, FounderEvent
    from servidor.investigacion.acciones import timeline

    pid = turno["project_id"]
    config["individual"][turno["agent_id"]] = 150
    fondo.connect(rates=tarifas, **config)
    ayer = reloj()
    reloj.return_value = fondo.DAY
    rid = pr.reservar(turno, user="titular")["reservation_id"]
    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=None))
    inicio = FounderEvent.objects.get(kind="start")
    acuse = timeline(pid).get(kind="usage.founder")
    case.assertEqual(acuse.data, dict(entry=inicio.pk, at=fondo.DAY))
    critica = dict(turno, cut=2, phase="criticar", request_id="R2", run_id="U2")
    del critica["task_id"], critica["task_version"]
    saldo = fondo.summary(user="titular")
    case.assertEqual((saldo["reserved_tokens"], saldo["available_tokens"]), (110, 390))
    case.assertEqual(saldo["reserved_micros"], 330)
    with case.assertRaisesRegex(PermissionError, "token_limit"):
        pr.reservar(critica, user="titular")

    # Ayer y hoy pertenecen al mismo periodo. Solo cambia el instante
    # del libro común. El acuse del proyecto y el intento quedan intactos.
    fila = FounderEvent.objects.filter(pk=inicio.pk)
    fila.update(data=dict(inicio.data, at=ayer))
    uso = dict(input_tokens=4, cache_tokens=2, output_tokens=1)
    try:
        with case.assertRaisesRegex(PermissionError, "cap_not_guaranteed"):
            pr.reservar(critica, user="titular")
        case.assertEqual(pr.comprobar(pid, user="titular"),
                         dict(ready=False, reason="cap_not_guaranteed"))
        bloqueado = fondo.summary(user="titular")
        case.assertEqual((bloqueado["status"], bloqueado["available_tokens"],
                          bloqueado["available_micros"]), ("suspended", 0, 0))
        with case.assertRaises(ValueError):
            pr.conciliar(turno, reservation_id=rid, usage=uso)
        with case.assertRaises(ValueError):
            consumo.coverage_at_cut(pid, acuse.sequence)
        with case.assertRaises(ValueError):
            consumo.coverage(pid, period="dia", now=reloj())
        case.assertEqual(FounderAttempt.objects.get().state, "incierto")
        case.assertFalse(FounderEvent.objects.filter(kind="settle").exists())
        case.assertEqual(timeline(pid).filter(kind="usage.founder").count(), 1)
    finally:
        fila.update(data=inicio.data)

    case.assertEqual(fondo.summary(user="titular"), saldo)
    case.assertEqual(consumo.coverage(pid, period="dia", now=reloj())["founder_reserved_tokens"], 110)
    case.assertFalse(pr.reservar(turno, user="titular")["claimed"])
    with case.assertRaisesRegex(PermissionError, "token_limit"):
        pr.reservar(critica, user="titular")
    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=uso))
    case.assertFalse(pr.conciliar(turno, reservation_id=rid, usage=uso))
    critica["cut"] = 3
    case.assertTrue(pr.reservar(critica, user="titular")["claimed"])
    final = fondo.summary(user="titular")
    case.assertEqual((final["confirmed_tokens"], final["reserved_tokens"]), (7, 110))


def _acuses_independientes(case, turno, config, tarifas, referencias, reloj):
    from servidor.agentes import consumo, fundadores as fondo
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion import acciones

    pid = turno["project_id"]
    fondo.connect(rates=tarifas, **config)
    rid = pr.reservar(turno, user="titular")["reservation_id"]
    reloj.return_value = fondo.DAY + 10
    uso = dict(input_tokens=4, cache_tokens=2, output_tokens=1)
    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=uso))
    saldo = fondo.summary(user="titular")
    case.assertEqual((saldo["confirmed_tokens"], saldo["spent_micros"]), (0, 13))
    inicio, fin = acciones.timeline(pid).filter(kind="usage.founder")
    liquidacion = FounderEvent.objects.get(kind="settle")
    case.assertEqual(fin.data, dict(entry=liquidacion.pk, at=reloj()))
    critica = dict(turno, cut=3, phase="criticar", request_id="R2", run_id="U2")
    del critica["task_id"], critica["task_version"]
    for asiento, cambio in (
            (inicio, dict(data=dict(inicio.data, entry=liquidacion.pk + 1))),
            (inicio, dict(actor_id="otro")),
            (inicio, dict(data=dict(inicio.data, at=True))),
            (fin, dict(data=dict(fin.data, entry=inicio.data["entry"]))),
            (liquidacion, dict(data=dict(liquidacion.data, at=reloj() - 1)))):
        with case.subTest(asiento=asiento.kind, cambio=cambio):
            fila = type(asiento).objects.filter(pk=asiento.pk)
            fila.update(**cambio)
            try:
                with case.assertRaisesRegex(PermissionError, "cap_not_guaranteed"):
                    pr.reservar(critica, user="titular")
                with case.assertRaises(ValueError):
                    pr.conciliar(turno, reservation_id=rid, usage=uso)
                with case.assertRaises(ValueError):
                    consumo.coverage(pid, now=reloj())
                if asiento is liquidacion:
                    # La discrepancia posterior no modifica el corte inicial.
                    case.assertEqual(consumo.coverage_at_cut(pid, 2)["founder_reserved_tokens"], 110)
            finally:
                fila.update(**{k: getattr(asiento, k) for k in cambio})
            case.assertEqual(fondo.summary(user="titular"), saldo)
    case.assertFalse(pr.conciliar(turno, reservation_id=rid, usage=uso))
    case.assertTrue(pr.reservar(critica, user="titular")["claimed"])


class PruebasIntegridadDelDia(unittest.TestCase):
    def test_la_cobertura_exige_la_medicion_del_intento(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _medicion_diaria; "
                        "_libro_privado(_medicion_diaria)"], check=True, timeout=60)

    def test_el_filtro_diario_no_oculta_una_fase_sin_turno(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _fase_desplazada; "
                        "_libro_privado(_fase_desplazada)"], check=True, timeout=60)

    def test_fecha_invalida_suspende_el_saldo_y_permite_otra_conciliacion(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _fecha_invalida; "
                        "_libro_privado(_fecha_invalida)"], check=True, timeout=60)


def _medicion_diaria(case):
    _con_historial(case, _contraste_diario)


def _contraste_diario(case, turno, config, tarifas, referencias, reloj):
    from servidor.agentes import consumo, fundadores as fondo
    from servidor.agentes.models import FounderEvent

    pid = turno["project_id"]
    fondo.connect(rates=tarifas, **config)
    rid = pr.reservar(turno, user="titular")["reservation_id"]
    uso = dict(input_tokens=4, cache_tokens=2, output_tokens=1)
    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=uso))
    lectura = consumo.coverage(pid, period="dia", now=reloj())
    case.assertEqual(lectura["founders"]["measured"], 7)
    asiento = FounderEvent.objects.get(kind="settle")
    fila = FounderEvent.objects.filter(pk=asiento.pk)
    # El desglose y el importe coinciden entre sí, pero contradicen el intento.
    fila.update(data=dict(asiento.data, counts=dict(input=0, cache=0, output=0), tokens=0, micros=0))
    try:
        with case.assertRaises(ValueError):
            consumo.coverage(pid, period="dia", now=reloj())
        case.assertTrue(fondo.summary(user="titular")["suspended"])
        case.assertEqual(consumo.coverage_at_cut(pid, 2)["founder_reserved_tokens"], 110)
    finally:
        fila.update(data=asiento.data)
    case.assertEqual(consumo.coverage(pid, period="dia", now=reloj()), lectura)
    case.assertFalse(pr.conciliar(turno, reservation_id=rid, usage=uso))


def _fase_desplazada(case):
    _con_historial(case, _cobertura_del_dia)


def _cobertura_del_dia(case, turno, config, tarifas, referencias, reloj):
    from servidor.agentes import consumo, fundadores as fondo
    from servidor.agentes.models import FounderAttempt, FounderEvent

    pid = turno["project_id"]
    fondo.connect(rates=tarifas, **config)
    ayer = reloj()
    reloj.return_value = fondo.DAY
    rid = pr.reservar(turno, user="titular")["reservation_id"]
    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=None))
    inicio = FounderEvent.objects.get(kind="start")
    fila = FounderEvent.objects.filter(pk=inicio.pk)
    saldo = fondo.summary(user="titular")
    lectura = consumo.coverage(pid, period="dia", now=reloj())
    case.assertEqual(lectura["founder_reserved_tokens"], 110)
    critica = dict(turno, cut=2, phase="criticar", request_id="R2", run_id="U2")
    del critica["task_id"], critica["task_version"]

    sin_turno = dict(inicio.data, at=ayer, reserved_micros=1)
    del sin_turno["turno"]
    for datos in (sin_turno, dict(sin_turno, run_id="otro"),
                  dict(inicio.data, reservation_id="ajena")):
        with case.subTest(datos=datos):
            fila.update(data=datos)
            try:
                with case.assertRaises(ValueError):
                    consumo.coverage(pid, period="dia", now=reloj())
                with case.assertRaisesRegex(PermissionError, "cap_not_guaranteed"):
                    pr.reservar(critica, user="titular")
                case.assertEqual(FounderAttempt.objects.get().state, "incierto")
                case.assertEqual(fondo.summary(user="titular")["available_micros"], 0)
            finally:
                fila.update(data=inicio.data)
            case.assertEqual(fondo.summary(user="titular"), saldo)
            case.assertEqual(consumo.coverage(pid, period="dia", now=reloj()), lectura)
    case.assertFalse(pr.reservar(turno, user="titular")["claimed"])
    case.assertTrue(pr.reservar(critica, user="titular")["claimed"])


def _fecha_invalida(case):
    _con_historial(case, _conciliacion_independiente)


def _conciliacion_independiente(case, turno, config, tarifas, referencias, reloj):
    from servidor.agentes import fundadores as fondo
    from servidor.agentes.models import FounderEvent

    fondo.connect(rates=tarifas, **config)
    rid = pr.reservar(turno, user="titular")["reservation_id"]
    critica = dict(turno, cut=2, phase="criticar", request_id="R2", run_id="U2")
    del critica["task_id"], critica["task_version"]
    otra = pr.reservar(critica, user="titular")["reservation_id"]
    inicio = FounderEvent.objects.get(kind="start", data__run_id=turno["run_id"])
    fila = FounderEvent.objects.filter(pk=inicio.pk)
    sin_fecha = inicio.data.copy()
    del sin_fecha["at"]
    uso = dict(input_tokens=4, cache_tokens=2, output_tokens=1)
    fila.update(data=sin_fecha)
    try:
        case.assertTrue(fondo.summary(user="titular")["suspended"])
        with case.assertRaises(ValueError):
            pr.conciliar(turno, reservation_id=rid, usage=uso)
        case.assertTrue(pr.conciliar(critica, reservation_id=otra, usage=uso))
        case.assertFalse(pr.conciliar(critica, reservation_id=otra, usage=uso))
    finally:
        fila.update(data=inicio.data)
    saldo = fondo.summary(user="titular")
    case.assertEqual((saldo["reserved_micros"], saldo["spent_micros"]), (330, 13))
    liquidacion = FounderEvent.objects.get(kind="settle")
    fila = FounderEvent.objects.filter(pk=liquidacion.pk)
    fila.update(data=dict(liquidacion.data, at=None))
    try:
        case.assertEqual(pr.comprobar(turno["project_id"], user="titular"),
                         dict(ready=False, reason="cap_not_guaranteed"))
        with case.assertRaises(ValueError):
            pr.conciliar(critica, reservation_id=otra, usage=uso)
    finally:
        fila.update(data=liquidacion.data)
    case.assertEqual(fondo.summary(user="titular"), saldo)
    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=uso))
    case.assertEqual(fondo.summary(user="titular")["spent_micros"], 26)


class PruebasMedicionPorCorte(unittest.TestCase):
    def test_liquidacion_tardia_exige_el_desglose_del_intento_original(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _medicion_por_corte; "
                        "_libro_privado(_medicion_por_corte)"], check=True, timeout=60)


def _medicion_por_corte(case):
    _con_historial(case, _liquidacion_por_corte)


def _liquidacion_por_corte(case, turno, config, tarifas, referencias, reloj):
    from servidor.agentes import consumo, fundadores as fondo
    from servidor.agentes.models import FounderAttempt, FounderEvent

    pid = turno["project_id"]
    fondo.connect(rates=tarifas, **config)
    rid = pr.reservar(turno, user="titular")["reservation_id"]
    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=None))
    pendiente = consumo.coverage_and_pending_at_cut(pid, 2)
    case.assertEqual(pendiente[0]["founder_reserved_tokens"], 110)
    case.assertEqual(pendiente[0]["founders"]["pending_runs"], 1)
    case.assertEqual(pendiente[0]["founders"]["measured"], 0)

    reloj.return_value = fondo.DAY
    uso = dict(input_tokens=4, cache_tokens=2, output_tokens=1)
    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=uso))
    confirmado = consumo.coverage_at_cut(pid, 3)
    case.assertEqual(confirmado["founders"]["measured"], 7)
    case.assertEqual(confirmado["founders"]["reconciled_runs"], 1)
    case.assertEqual(confirmado["founder_reserved_tokens"], 0)
    asiento = FounderEvent.objects.get(kind="settle")
    intento = FounderAttempt.objects.get(reservation_id=rid)
    cero = dict(asiento.data, counts=dict(input=0, cache=0, output=0), tokens=0, micros=0)
    # Con las tarifas ficticias, ambos desgloses suman 7 tokens y cuestan 13.
    redistribuido = dict(asiento.data, counts=dict(input=2, cache=3, output=2))
    for registro, cambio in (
            (asiento, dict(data=cero)),
            (asiento, dict(data=redistribuido)),
            (intento, dict(run_id="otra-ejecucion")),
            (intento, dict(request_id="otra-solicitud")),
            (intento, dict(usage=None)),
            (intento, dict(reconciled_at=None)),
            (intento, dict(state="incierto"))):
        with case.subTest(cambio=cambio):
            fila = type(registro).objects.filter(pk=registro.pk)
            fila.update(**cambio)
            try:
                with case.assertRaises(ValueError):
                    consumo.coverage_at_cut(pid, 3)
                case.assertEqual(consumo.coverage_and_pending_at_cut(pid, 2), pendiente)
            finally:
                fila.update(**{k: getattr(registro, k) for k in cambio})
            case.assertEqual(consumo.coverage_at_cut(pid, 3), confirmado)

    case.assertFalse(pr.conciliar(turno, reservation_id=rid, usage=uso))
    case.assertEqual(FounderEvent.objects.filter(kind="settle").count(), 1)


class PruebasRelojDeFase(unittest.TestCase):
    def test_la_fecha_adelantada_suspende_el_saldo_sin_perder_otra_medicion(self):
        subprocess.run([sys.executable, "-B", "-c",
                        "from pruebas.test_presupuesto_real import _libro_privado, _reloj_de_fase; "
                        "_libro_privado(_reloj_de_fase)"], check=True, timeout=60)


def _reloj_de_fase(case):
    _con_historial(case, _fecha_adelantada)


def _fecha_adelantada(case, turno, config, tarifas, referencias, reloj):
    from servidor.agentes import consumo, fundadores as fondo
    from servidor.agentes.models import FounderEvent

    pid = turno["project_id"]
    fondo.connect(rates=tarifas, **config)
    rid = pr.reservar(turno, user="titular")["reservation_id"]
    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=None))
    critica = dict(turno, cut=2, phase="criticar", request_id="R2", run_id="U2")
    del critica["task_id"], critica["task_version"]
    otra = pr.reservar(critica, user="titular")["reservation_id"]
    uso = dict(input_tokens=4, cache_tokens=2, output_tokens=1)
    inicio = FounderEvent.objects.get(kind="start", data__run_id=turno["run_id"])
    fila = FounderEvent.objects.filter(pk=inicio.pk)
    fila.update(data=dict(inicio.data, at=fondo.DAY))
    try:
        case.assertEqual(pr.comprobar(pid, user="titular"),
                         dict(ready=False, reason="cap_not_guaranteed"))
        with case.assertRaises(ValueError):
            consumo.coverage_at_cut(pid, 2)
        with case.assertRaises(ValueError):
            pr.conciliar(turno, reservation_id=rid, usage=uso)
        case.assertTrue(pr.conciliar(critica, reservation_id=otra, usage=uso))
        case.assertFalse(pr.conciliar(critica, reservation_id=otra, usage=uso))
        case.assertEqual(fondo.summary(user="titular")["available_micros"], 0)
    finally:
        fila.update(data=inicio.data)

    pendiente = consumo.coverage_at_cut(pid, 4)
    case.assertEqual(pendiente["founder_reserved_tokens"], 110)
    case.assertEqual(pendiente["founders"]["measured"], 7)
    case.assertEqual(fondo.summary(user="titular")["available_micros"], 1657)
    liquidacion = FounderEvent.objects.get(kind="settle")
    fila = FounderEvent.objects.filter(pk=liquidacion.pk)
    fila.update(data=dict(liquidacion.data, at=fondo.DAY))
    try:
        case.assertEqual(fondo.summary(user="titular")["status"], "suspended")
        case.assertEqual(consumo.coverage_at_cut(pid, 3)["founder_reserved_tokens"], 220)
        with case.assertRaises(ValueError):
            consumo.coverage_at_cut(pid, 4)
        with case.assertRaises(ValueError):
            pr.conciliar(critica, reservation_id=otra, usage=uso)
    finally:
        fila.update(data=liquidacion.data)

    reloj.return_value = fondo.DAY
    case.assertTrue(pr.conciliar(turno, reservation_id=rid, usage=uso))
    saldo = fondo.summary(user="titular")
    case.assertEqual((saldo["spent_micros"], saldo["confirmed_tokens"]), (26, 0))

    # Si el libro y el acuse coinciden, retroceder el reloj sigue prohibido.
    reloj.return_value = fondo.DAY - 1
    with case.assertRaisesRegex(ValueError, "El reloj retrocede"):
        fondo.summary(user="titular")
    reloj.return_value = fondo.DAY
    case.assertEqual(consumo.coverage_at_cut(pid, 4), pendiente)
    case.assertEqual(consumo.coverage_at_cut(pid, 5)["founders"]["measured"], 14)
    case.assertEqual(fondo.summary(user="titular"), saldo)


if __name__ == "__main__":
    unittest.main()

