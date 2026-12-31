"""13C · P04 · Activación del modo real. Solo datos ficticios y dobles inyectados.

Las validaciones puras se prueban en este proceso. Los escenarios con Django se
configuran en un proceso hijo con una base SQLite privada y temporal, nunca al
importar este módulo. En el hijo se bloquean los sockets: ningún paso puede abrir
una conexión de red.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from servidor.administracion import configuracion

RAIZ = Path(__file__).resolve().parents[1]
PERFILES = {"Atlas": "deepseek-v4-flash", "Nara": "qwen4-max"}
IDENTIDADES = {"Atlas": "ag-atlas-ficticio", "Nara": "ag-nara-ficticio"}


class LimitesRealesTest(unittest.TestCase):
    def test_conexion_valida_se_normaliza(self):
        config = {"daily_tokens": 1000, "individual": {"ag-a": 600, "ag-b": 400}}
        self.assertEqual(configuracion.real_limits(config, ["ag-a", "ag-b"]), config)

    def test_sin_valor_diario_por_defecto(self):
        config = {"individual": {"ag-a": 1}}
        normalized = configuracion.real_limits(config, config["individual"].keys())
        self.assertEqual(normalized, dict(config, daily_tokens="individual"))
        self.assertEqual(configuracion.real_limits(normalized), normalized)
        self.assertIsNone(configuracion.effective_settings()["budget"]["daily_founder_tokens"])
        self.assertIsNone(configuracion.effective_settings()["budget"]["individual_limits"])

    def test_solo_la_sesion_admite_asignaciones_grandes(self):
        for n in (100_000_001, 1_000_000_000, 2**63 - 1):
            config = {'individual': {'ag-a': n}}
            with self.assertRaises(ValueError):
                configuracion.real_limits(config)
            self.assertEqual(configuracion.session_limits(config, ['ag-a']), dict(config, daily_tokens='individual'))
        for n in (0, -1, True, 1.0, 2**63):
            with self.assertRaises(ValueError):
                configuracion.session_limits({'individual': {'ag-a': n}})
        with self.assertRaises(ValueError):
            configuracion.session_limits({'individual': {'ag-a': 1}, 'daily_tokens': 1_000_000_000})

    def test_tipos_y_campos_estrictos(self):
        malos = (
            {"daily_tokens": True, "individual": {"ag-a": 1}},
            {"daily_tokens": 0, "individual": {"ag-a": 1}},
            {"daily_tokens": 10, "individual": {"ag-a": 1.0}},
            {"daily_tokens": 10, "individual": {"ag-a": 11}},
            {"daily_tokens": 10, "individual": {}},
            {"daily_tokens": 10, "individual": {" ag-a": 1}},
            {"daily_tokens": 10, "individual": {"ag-a": 1}, "api_key": "x"},
            {"daily_tokens": configuracion.REAL_TOKEN_MAX + 1, "individual": {"ag-a": 1}},
            [("daily_tokens", 10)],
        )
        for config in malos:
            with self.subTest(config=config), self.assertRaises(ValueError):
                configuracion.real_limits(config)

    def test_un_limite_por_identidad_conectada(self):
        config = {"daily_tokens": 10, "individual": {"ag-a": 5}}
        with self.assertRaises(ValueError):
            configuracion.real_limits(config, ["ag-a", "ag-b"])
        with self.assertRaises(ValueError):
            configuracion.real_limits({"daily_tokens": 10, "individual": {"ag-a": 5, "ag-c": 5}}, ["ag-a"])

    def test_identidades_distintas_y_sin_espacios_internos(self):
        with self.assertRaises(ValueError):
            configuracion.real_limits({"daily_tokens": 10, "individual": {"a": 5}}, ["a", "a"])
        with self.assertRaises(ValueError):
            configuracion.real_limits({"daily_tokens": 10, "individual": {"ag a": 5}})

    def test_prevision_entera_positiva(self):
        ok = configuracion.real_estimates(estimated_minutes=5, estimated_tokens=100, margin=10)
        self.assertEqual(ok, {"estimated_minutes": 5, "estimated_tokens": 100, "margin": 10})
        for tokens in (100_000_000, 2**63 - 2):
            previsión = dict(estimated_minutes=3600, estimated_tokens=tokens, margin=1)
            self.assertEqual(configuracion.real_estimates(**previsión), previsión)
        for kwargs in (dict(estimated_minutes=True, estimated_tokens=1, margin=1),
                       dict(estimated_minutes=1, estimated_tokens=0, margin=1),
                       dict(estimated_minutes=1, estimated_tokens=1, margin=None),
                       dict(estimated_minutes=1, estimated_tokens=2**63 - 1, margin=1)):
            with self.subTest(**{k: repr(v) for k, v in kwargs.items()}), self.assertRaises(ValueError):
                configuracion.real_estimates(**kwargs)

    def test_la_plantilla_publicada_no_cambia(self):
        self.assertEqual(configuracion.TEMPLATE_VERSION, 2)
        self.assertTrue(configuracion.effective_settings()["trial"]["simulated_agents"])


class ActivacionRealDjangoTest(unittest.TestCase):
    def test_escenarios_en_hijo_con_base_privada(self):
        env = dict(os.environ, LA_HORDA_SOLO_FICTICIOS="1",
                   PYTHONPATH=os.pathsep.join(filter(None, [str(RAIZ), os.environ.get("PYTHONPATH")])))
        proc = subprocess.run(
            [sys.executable, "-c", "from pruebas.test_activacion_real import _hijo; raise SystemExit(_hijo())"],
            cwd=RAIZ, env=env, capture_output=True, text=True, timeout=900)
        self.assertEqual(proc.returncode, 0, proc.stdout[-3000:] + proc.stderr[-8000:])


# ----------------------------------------------------------------- proceso hijo

def _hijo():
    """Ajustes propios del hijo, sin cargar los del piloto ni abrir sus bases."""
    import django
    from django.conf import settings
    from django.core.management import call_command
    from django.db import connections

    with tempfile.TemporaryDirectory(prefix="horda-p04-") as folder:
        settings.configure(
            INSTALLED_APPS=[
                "django.contrib.contenttypes", "django.contrib.auth", "servidor.telemetria",
                "servidor.investigacion", "servidor.administracion", "servidor.agentes"],
            DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3",
                                   "NAME": os.path.join(folder, "privada.sqlite3")}},
            CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                                "LOCATION": "horda-p04"}},
            USE_TZ=True, SECRET_KEY="solo-prueba-local-ficticia")
        django.setup()
        try:
            call_command("migrate", verbosity=0, interactive=False)
            suite = unittest.defaultTestLoader.loadTestsFromTestCase(_casos())
            result = unittest.TextTestRunner(verbosity=2).run(suite)
            return 0 if result.wasSuccessful() else 1
        finally:
            connections.close_all()


def _casos():
    import json
    import socket
    from types import SimpleNamespace
    from unittest import mock
    from uuid import uuid4

    from django.contrib.auth import get_user_model
    from django.conf import settings
    from django.core.cache import cache
    from django.core.exceptions import PermissionDenied
    from django.middleware.csrf import CsrfViewMiddleware, get_token
    from django.test import RequestFactory

    from servidor.administracion import activacion_real as real
    from servidor.administracion.proyectos import activate
    from servidor.agentes import fundadores, presupuesto_real
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.history import record_version

    T = 1_900_000_000

    def usuario(etiqueta):
        User = get_user_model()
        return User.objects.create(**{User.USERNAME_FIELD: f"{etiqueta}-{uuid4().hex[:8]}",
                                      "is_superuser": True, "is_staff": True, "is_active": True})

    def peticion(user, method="POST", csrf=True, *, intencion=None):
        factory = RequestFactory()
        if method == "POST":
            datos = {} if intencion is None else {"intention_id": intencion}
            request = factory.post("/p1/", datos)
        else:
            request = factory.generic(method, "/p1/")
        request.user = user
        if csrf:
            middleware = CsrfViewMiddleware(lambda r: None)
            token = get_token(request)
            request.COOKIES[settings.CSRF_COOKIE_NAME] = request.META["CSRF_COOKIE"]
            request.META[settings.CSRF_HEADER_NAME] = token
            middleware.process_request(request)
            if middleware.process_view(request, lambda r: None, (), {}) is not None:
                raise AssertionError("El middleware rechazó la petición ficticia")
        return request

    class Escenarios(unittest.TestCase):
        def setUp(self):
            cache.clear()
            self.fondo = {"ready": True, "reason": ""}
            self.identidades = dict(IDENTIDADES, Vega="ag-vega", Lira="ag-lira", Iris="ag-iris")
            self.libro = SimpleNamespace(now=T, project_profiles={}, config=dict(
                period_start=T - 30, period_end=T + 600, identities=self.identidades.copy(),
                daily_tokens=10_000, included_only=True, individual={v: 4000 for v in self.identidades.values()}))
            self.estimar = mock.Mock()
            for target in (
                    mock.patch.object(fundadores, "_Book", return_value=self.libro),
                    mock.patch.object(fundadores, "_estimate", self.estimar),
                    mock.patch.object(presupuesto_real, "comprobar", side_effect=lambda *a, **k: dict(self.fondo)),
                    mock.patch.object(socket.socket, "connect", side_effect=AssertionError("red")),
                    mock.patch.object(socket, "create_connection", side_effect=AssertionError("red"))):
                target.start()
                self.addCleanup(target.stop)
            self.titular = usuario("titular")
            self.otro = usuario("otro")
            self.project = activate(user=self.titular, question="¿Pregunta ficticia de ensayo?", attempt=uuid4())
            self.pid, self.p1 = self.project.pk, self.project.root_id
            self.libro.project_profiles[self.pid] = dict(
                project_id=self.pid, period_start=T - 30, models=PERFILES.copy(), rates={})

        def presencia(self, now=T, **cambios):
            registros = [dict(name=n, model=m, agent_id=IDENTIDADES[n], expires_at=now + 120)
                         for n, m in PERFILES.items()]
            for registro in registros:
                registro.update(cambios)
            return real.registrar_presencia(registros, identidades=self.identidades, now=now)

        def conectar(self, daily=10_000, now=T + 1):
            config = {"daily_tokens": daily, "individual": {v: 4000 for v in IDENTIDADES.values()}}
            return real.conectar(self.pid, user=self.titular, config=config, now=now)

        def solicitud(self, user, request, cambios):
            user = user or self.titular
            kwargs = dict(event_id=self.p1, target_version="V1", estimated_minutes=10, estimated_tokens=1000,
                          margin=100, allow_children=False, now=T + 2)
            kwargs.update(cambios)
            return dict(kwargs, user=user, request=request or peticion(user))

        def preparar(self, user=None, request=None, **cambios):
            result = real.preparar_inicio(self.pid, **self.solicitud(user, request, cambios))
            self.assertEqual(set(result), {"intention_id"})
            return result["intention_id"]

        def iniciar(self, intencion, user=None, request=None, **cambios):
            if request is None:
                request = peticion(user or self.titular, intencion=intencion)
            return real.iniciar(self.pid, intention_id=intencion, **self.solicitud(user, request, cambios))

        def autorizar(self, **cambios):
            """Una confirmación nueva del titular: preparación y envío."""
            return self.iniciar(self.preparar(**cambios), **cambios)

        def filas(self, kind):
            return list(timeline(self.pid).filter(kind=kind))

        # --- preparación

        def test_sin_presencia_no_esta_listo_aunque_la_plantilla_sea_simulada(self):
            self.assertTrue(self.project.settings_snapshot["trial"]["simulated_agents"])
            state = real.estado(self.pid, user=self.titular, now=T)
            self.assertEqual(state, dict(ready=False, reason="profiles_offline", active=False, profiles=[
                dict(name="Atlas", model="deepseek-v4-flash", online=False),
                dict(name="Nara", model="qwen4-max", online=False)]))
            self.assertEqual(real.presencia(self.pid, user=self.titular, now=T), [])

        def test_canal_de_presencia_valida_acreditacion_y_vigencia(self):
            self.assertEqual(self.presencia(), 2)
            vista = real.presencia(self.pid, user=self.titular, now=T + 10)
            self.assertEqual({p["name"]: p["agent_id"] for p in vista}, IDENTIDADES)
            self.assertEqual(real.presencia(self.pid, user=self.titular, now=T + 121), [])
            with self.assertRaises(PermissionError):
                self.presencia(agent_id="ag-desarrollo")
            with self.assertRaises(PermissionError):
                self.presencia(model="otro-modelo")
            with self.assertRaises(ValueError):
                self.presencia(expires_at=T + real.PRESENCE_TTL + 1)
            with self.assertRaises(ValueError):
                real.registrar_presencia([dict(name="Atlas", model="deepseek-v4-flash", agent_id="ag-atlas-ficticio",
                                               expires_at=T + 60, token="x")], now=T)
            with mock.patch.object(real, "_identidades_acreditadas", return_value={}):
                self.assertEqual(real.presencia(self.pid, user=self.titular, now=T + 10), [])

        def test_presencia_sin_fondo_y_renovacion_individual(self):
            self.libro.config = None
            self.fondo = dict(ready=False, reason="fund_not_configured")
            registro = dict(name="Atlas", model=PERFILES["Atlas"], agent_id=IDENTIDADES["Atlas"],
                            expires_at=T + 180)
            with self.assertRaises(PermissionError):
                real.registrar_presencia([registro], now=T)
            with self.assertRaises(ValueError):
                real.registrar_presencia([registro], identidades=dict(self.identidades, Iris="ag-lira"), now=T)
            self.presencia()
            self.assertEqual(self.conectar()["reason"], "fund_not_configured")
            real.registrar_presencia([registro], now=T + 90)
            self.assertEqual(real.presencia(self.pid, user=self.titular, now=T + 120), [registro])
            self.assertEqual(real.presencia(self.pid, user=self.titular, now=T + 180), [])
            self.assertEqual(self.filas(real.PERMIT), [])

        # --- conexión

        def test_conectar_prepara_sin_autorizar_y_es_idempotente(self):
            self.presencia()
            state = self.conectar()
            self.assertEqual((state["ready"], state["reason"], state["active"]), (True, "", False))
            self.assertTrue(all(p["online"] for p in state["profiles"]))
            self.conectar()
            self.assertEqual(len(self.filas(real.CONFIG)), 1)
            self.assertEqual(self.filas(real.PERMIT), [])
            self.assertIsNone(real.permiso(self.pid, self.p1, user=self.titular))
            data = self.filas(real.CONFIG)[0].data
            self.assertEqual(set(data), {"mode", "daily_tokens", "individual", "profiles", "models"})

        def test_conectar_sin_presencia_no_guarda(self):
            state = self.conectar()
            self.assertEqual(state["reason"], "profiles_offline")
            self.assertEqual(self.filas(real.CONFIG), [])

        def test_conectar_rechaza_formatos_y_otra_cuenta(self):
            self.presencia()
            for config in ({"daily_tokens": True, "individual": {"ag-atlas-ficticio": 1}},
                           {"individual": {"ag-atlas-ficticio": 1}},
                           {"daily_tokens": 10, "individual": {"ag-atlas-ficticio": 5}}):
                with self.subTest(config=config), self.assertRaises(ValueError):
                    real.conectar(self.pid, user=self.titular, config=config, now=T + 1)
            with self.assertRaises(PermissionError):
                real.conectar(self.pid, user=self.otro, now=T + 1,
                              config={"daily_tokens": 10, "individual": {v: 5 for v in IDENTIDADES.values()}})
            self.assertEqual(self.filas(real.CONFIG), [])

        # --- autorización

        def test_iniciar_exige_post_con_csrf_del_titular(self):
            self.presencia()
            self.conectar()
            intencion = self.preparar()
            bypass = peticion(self.titular, intencion=intencion)
            bypass._dont_enforce_csrf_checks = True
            for request in (peticion(self.titular, method="GET"),
                            peticion(self.titular, csrf=False, intencion=intencion),
                            peticion(self.otro, intencion=intencion), bypass,
                            SimpleNamespace(method="POST", user=self.titular, csrf_processing_done=True)):
                with self.subTest(request=request):
                    with self.assertRaises(PermissionError):
                        self.iniciar(intencion, request=request)
                    with self.assertRaises(PermissionError):
                        self.preparar(request=request)
            with self.assertRaises(PermissionError):
                real.iniciar(self.pid, user=self.titular, event_id=self.p1, target_version="V1",
                             estimated_minutes=10, estimated_tokens=1000, margin=100, allow_children=False,
                             intention_id=intencion)
            with self.assertRaises(PermissionDenied):
                self.iniciar(intencion, user=self.otro)
            with self.assertRaises(PermissionDenied):
                self.preparar(user=self.otro)
            self.assertEqual(self.filas(real.PERMIT), [])
            self.assertEqual(len(self.filas(real.INTENT)), 1)
            self.iniciar(intencion)  # La misma intención vale con el envío protegido.
            self.assertEqual(len(self.filas(real.PERMIT)), 1)

        def test_preparar_no_autoriza_y_la_intencion_es_obligatoria(self):
            self.presencia()
            self.conectar()
            intencion = self.preparar()
            self.assertEqual(self.preparar(), intencion)
            self.assertEqual(len(self.filas(real.INTENT)), 1)
            self.assertIsNone(real.permiso(self.pid, self.p1, user=self.titular))
            self.assertFalse(real.estado(self.pid, user=self.titular, now=T + 2)["active"])
            with self.assertRaisesRegex(PermissionError, "intention_required"):
                self.iniciar(None)
            with self.assertRaisesRegex(PermissionError, "intention_unknown"):
                self.iniciar(uuid4().hex)
            with self.assertRaisesRegex(PermissionError, "intention_unknown"):
                self.iniciar(self.filas(real.CONFIG)[0].pk.hex)
            for mala in ("no-hex", 1, True):
                with self.subTest(mala=mala), self.assertRaises(ValueError):
                    self.iniciar(mala)
            for cambios in (dict(margin=200), dict(allow_children=True), dict(estimated_minutes=11)):
                with self.subTest(cambios=cambios), self.assertRaisesRegex(PermissionError, "request_conflict"):
                    self.iniciar(intencion, **cambios)
            self.assertEqual(self.filas(real.PERMIT), [])

        def test_otra_preparacion_conexion_o_tarifa_invalida_la_intencion(self):
            self.presencia()
            self.conectar()
            primera = self.preparar()
            segunda = self.preparar(margin=200)
            with self.assertRaisesRegex(PermissionError, "intention_stale"):
                self.iniciar(primera)
            self.conectar(daily=9000)
            self.conectar()
            with self.assertRaisesRegex(PermissionError, "intention_stale"):
                self.iniciar(segunda, margin=200)
            tercera = self.preparar()
            self.libro.project_profiles[self.pid]["rates"] = {
                "qwen4-max": dict(version="ficticia-2", input=1, cache=1, output=1)}
            with self.assertRaisesRegex(PermissionError, "intention_stale"):
                self.iniciar(tercera)
            self.assertEqual(self.filas(real.PERMIT), [])

        def test_iniciar_rechaza_otra_rama_version_y_formatos(self):
            self.presencia()
            self.conectar()
            intencion = self.preparar()
            for cambios in (dict(event_id="rama-ajena"), dict(target_version="V2")):
                with self.subTest(cambios=cambios):
                    with self.assertRaises(PermissionError):
                        self.iniciar(intencion, **cambios)
                    with self.assertRaises(PermissionError):
                        self.preparar(**cambios)
            for cambios in (dict(target_version="v1"), dict(allow_children=1), dict(estimated_tokens=True),
                            dict(margin=0), dict(estimated_minutes=None)):
                with self.subTest(cambios=cambios):
                    with self.assertRaises(ValueError):
                        self.iniciar(intencion, **cambios)
                    with self.assertRaises(ValueError):
                        self.preparar(**cambios)
            with self.assertRaises(ValueError):
                self.preparar(estimated_tokens=5000)  # Supera el límite individual.
            self.assertEqual(self.filas(real.PERMIT), [])
            self.assertEqual(len(self.filas(real.INTENT)), 1)

        def test_sin_conexion_o_sin_fondo_no_hay_permiso(self):
            self.presencia()
            with self.assertRaisesRegex(PermissionError, "not_connected"):
                self.preparar()
            self.conectar()
            intencion = self.preparar()
            self.fondo = {"ready": False, "reason": "tariff_unverified"}
            self.assertEqual(real.estado(self.pid, user=self.titular, now=T + 2)["reason"], "tariff_unverified")
            with self.assertRaisesRegex(PermissionError, "tariff_unverified"):
                self.iniciar(intencion)
            with self.assertRaisesRegex(PermissionError, "tariff_unverified"):
                self.preparar()
            self.assertEqual(self.filas(real.PERMIT), [])

        def test_permiso_durable_idempotente_y_sin_secretos(self):
            self.presencia()
            self.conectar()
            intencion = self.preparar()
            acuse = self.iniciar(intencion)
            self.assertEqual(set(acuse), {"execution_id", "permission_sequence"})
            self.assertIs(type(acuse["permission_sequence"]), int)
            self.assertEqual(self.iniciar(intencion), acuse)
            self.assertEqual(len(self.filas(real.PERMIT)), 1)
            self.assertEqual(self.filas(real.PERMIT)[0].data["intention_id"], intencion)
            for enviar in (lambda: self.iniciar(intencion, margin=200), lambda: self.preparar(margin=200)):
                with self.assertRaisesRegex(PermissionError, "request_conflict"):
                    enviar()
            cache.clear()  # La presencia caduca o se reinicia; el permiso persiste.
            self.assertTrue(real.estado(self.pid, user=self.titular, now=T + 3)["active"])
            self.assertEqual(self.iniciar(intencion), acuse)
            # Preparar de nuevo el mismo alcance vigente no mueve el corte de la investigación.
            self.assertEqual(self.preparar(), intencion)
            self.assertEqual(timeline(self.pid).last().sequence, acuse["permission_sequence"])
            scope = real.permiso(self.pid, self.p1, user=self.titular)
            self.assertEqual((scope["execution_id"], scope["permission_sequence"]),
                             (acuse["execution_id"], acuse["permission_sequence"]))
            self.assertEqual((scope["question_id"], scope["target_version"], scope["origin"]),
                             ("P1", "V1", {"kind": "owner", "depth": 0}))
            self.assertEqual(scope["models"], PERFILES)
            self.assertEqual({scope["identities"][n]: m for n, m in scope["models"].items()},
                             {IDENTIDADES[n]: m for n, m in PERFILES.items()})
            self.assertEqual((scope["daily_tokens"], scope["estimated_tokens"], scope["margin"]), (10_000, 1000, 100))
            texto = json.dumps(self.filas(real.PERMIT)[0].data).lower()
            for palabra in ("secret", "key", "password", "credential", "bearer"):
                self.assertNotIn(palabra, texto)
            self.assertIsNone(real.permiso(self.pid, "rama-ajena", user=self.titular))
            with self.assertRaises(PermissionError):
                real.permiso(self.pid, self.p1, user=self.otro)

        def test_alcance_compatible_con_la_reserva_y_caducidad_del_periodo(self):
            self.presencia()
            self.conectar()
            acuse = self.autorizar()
            self.assertEqual(self.estimar.call_count, 2)
            self.assertEqual({c.args[1:3] for c in self.estimar.call_args_list},
                             {("Atlas", 1100), ("Nara", 1100)})
            grant = real.permiso(self.pid, self.p1, user=self.titular)
            binding = self.libro.project_profiles[self.pid]
            presupuesto_real._contrastar_fondo(grant, self.libro.config, binding=binding)
            self.assertEqual((grant["period_start"], grant["period_end"]), (T - 30, T + 600))
            turno = dict(acuse, project_id=self.pid, event_id=self.p1, question_id="P1",
                         target_version="V1", cut=acuse["permission_sequence"], estimated_tokens=1000, margin=100)
            self.assertEqual(presupuesto_real._vigencia_permiso(grant, turno, T, T + 600), T + 600)
            self.libro.now = T + 600
            self.assertIsNone(real.permiso(self.pid, self.p1, user=self.titular))
            self.libro.config.update(period_start=T + 600, period_end=T + 900)
            binding["period_start"] = T + 600
            self.assertIsNone(real.permiso(self.pid, self.p1, user=self.titular))

        def test_limites_del_fondo_y_del_proyecto_deben_coincidir(self):
            self.presencia()
            self.assertEqual(self.conectar(daily=9000)["reason"], "connection_changed")
            with self.assertRaisesRegex(PermissionError, "connection_changed"):
                self.preparar()
            self.conectar()
            self.autorizar()
            self.libro.config["individual"][IDENTIDADES["Nara"]] -= 1
            self.assertIsNone(real.permiso(self.pid, self.p1, user=self.titular))
            self.assertFalse(real.estado(self.pid, user=self.titular, now=T + 4)["ready"])

        def test_recargas_o_pausa_bloquean_y_no_impiden_revocar(self):
            self.presencia()
            self.conectar()
            intencion = self.preparar()
            acuse = self.iniciar(intencion)
            self.libro.config["included_only"] = False
            self.assertIsNone(real.permiso(self.pid, self.p1, user=self.titular))
            with self.assertRaisesRegex(PermissionError, "intention_used"):
                self.iniciar(intencion)
            with self.assertRaisesRegex(PermissionError, "cannot_prevent_top_up"):
                self.preparar()
            self.libro.config["included_only"] = True
            with mock.patch.object(real, "project_state", return_value="paused"):
                self.assertIsNone(real.permiso(self.pid, self.p1, user=self.titular))
                real.revocar(self.pid, user=self.titular, execution_id=acuse["execution_id"])
                with self.assertRaises(PermissionError):
                    self.iniciar(intencion)
                with self.assertRaises(PermissionError):
                    self.preparar()
            self.assertIsNone(real.permiso(self.pid, self.p1, user=self.titular))

        def test_otro_proyecto_del_mismo_titular_no_recibe_el_permiso(self):
            self.presencia()
            self.conectar()
            intencion = self.preparar()
            acuse = self.iniciar(intencion)
            otro = activate(user=self.titular, question="¿Otro supuesto ficticio?", attempt=uuid4())
            self.assertIsNone(real.permiso(otro.pk, otro.root_id, user=self.titular))
            self.assertIsNone(real.permiso(otro.pk, self.p1, user=self.titular))
            with self.assertRaises(PermissionError):
                real.revocar(otro.pk, user=self.titular, execution_id=acuse["execution_id"])
            with self.assertRaises(PermissionError):
                self.iniciar(intencion, event_id=otro.root_id)
            with self.assertRaisesRegex(PermissionError, "intention_unknown"):
                real.iniciar(otro.pk, intention_id=intencion,
                             **self.solicitud(None, peticion(self.titular, intencion=intencion),
                                              dict(event_id=otro.root_id)))
            self.assertEqual(self.iniciar(intencion), acuse)

        def test_revocar_es_idempotente_y_rechaza_la_retransmision(self):
            self.presencia()
            self.conectar()
            intencion = self.preparar()
            acuse = self.iniciar(intencion)
            with self.assertRaises(PermissionError):
                real.revocar(self.pid, user=self.otro, execution_id=acuse["execution_id"])
            for _ in range(2):
                hecho = real.revocar(self.pid, user=self.titular, execution_id=acuse["execution_id"])
                self.assertFalse(hecho["active"])
            self.assertEqual(len(self.filas(real.REVOKE)), 1)
            self.assertIsNone(real.permiso(self.pid, self.p1, user=self.titular))
            self.assertFalse(real.estado(self.pid, user=self.titular, now=T + 3)["active"])
            with self.assertRaises(ValueError):
                real.revocar(self.pid, user=self.titular, execution_id="no-hex")
            with self.assertRaises(PermissionError):
                real.revocar(self.pid, user=self.titular, execution_id=uuid4().hex)
            for _ in range(2):
                with self.assertRaisesRegex(PermissionError, "permission_revoked"):
                    self.iniciar(intencion)
            self.assertEqual(len(self.filas(real.PERMIT)), 1)
            self.assertEqual(len(self.filas(real.REVOKE)), 1)
            self.assertIsNone(real.permiso(self.pid, self.p1, user=self.titular))

        def test_una_confirmacion_nueva_reautoriza_sin_revivir_la_anterior(self):
            self.presencia()
            self.conectar()
            intencion = self.preparar()
            acuse = self.iniciar(intencion)
            real.revocar(self.pid, user=self.titular, execution_id=acuse["execution_id"])
            otra = self.preparar()
            self.assertNotEqual(otra, intencion)
            self.assertIsNone(real.permiso(self.pid, self.p1, user=self.titular))
            with self.assertRaisesRegex(PermissionError, "permission_revoked"):
                self.iniciar(intencion)
            nuevo = self.iniciar(otra)
            self.assertNotEqual(nuevo["execution_id"], acuse["execution_id"])
            self.assertGreater(nuevo["permission_sequence"], acuse["permission_sequence"])
            # El envío antiguo tampoco recupera el permiso nuevo ni añade otro.
            with self.assertRaisesRegex(PermissionError, "permission_revoked"):
                self.iniciar(intencion)
            self.assertEqual(self.iniciar(otra), nuevo)
            self.assertEqual(len(self.filas(real.PERMIT)), 2)
            self.assertEqual(real.permiso(self.pid, self.p1, user=self.titular)["execution_id"],
                             nuevo["execution_id"])

        def test_el_argumento_no_suple_la_intencion_ausente_en_el_post(self):
            self.presencia()
            self.conectar()
            antiguo = peticion(self.titular)
            nueva = self.preparar()
            with self.assertRaisesRegex(PermissionError, "intention_required"):
                self.iniciar(nueva, request=antiguo)
            self.assertEqual(self.filas(real.PERMIT), [])
            self.assertIsNone(real.permiso(self.pid, self.p1, user=self.titular))
            self.estimar.assert_not_called()
            acuse = self.iniciar(None, request=peticion(self.titular, intencion=nueva))
            self.assertEqual(len(self.filas(real.PERMIT)), 1)

            real.revocar(self.pid, user=self.titular, execution_id=acuse["execution_id"])
            otra = self.preparar()
            with self.assertRaisesRegex(PermissionError, "intention_required"):
                self.iniciar(otra, request=antiguo)
            with self.assertRaisesRegex(PermissionError, "request_conflict"):
                self.iniciar(otra, request=peticion(self.titular, intencion=[otra, otra]))
            self.assertIsNone(real.permiso(self.pid, self.p1, user=self.titular))
            self.assertEqual(len(self.filas(real.PERMIT)), 1)

        def test_reenvio_del_formulario_no_confirma_otra_intencion(self):
            def formulario(valor):
                return peticion(self.titular, intencion=valor)

            self.presencia()
            self.conectar()
            primera = self.preparar()
            acuse = self.iniciar(None, request=formulario(primera))
            self.assertEqual(self.iniciar(primera, request=formulario(primera)), acuse)
            real.revocar(self.pid, user=self.titular, execution_id=acuse["execution_id"])
            nueva = self.preparar()
            with self.assertRaisesRegex(PermissionError, "permission_revoked"):
                self.iniciar(None, request=formulario(primera))
            for valor in (primera, [primera, nueva]):
                with self.subTest(valor=valor), self.assertRaisesRegex(PermissionError, "request_conflict"):
                    self.iniciar(nueva, request=formulario(valor))
            self.assertIsNone(real.permiso(self.pid, self.p1, user=self.titular))
            self.assertEqual(len(self.filas(real.PERMIT)), 1)
            nuevo = self.iniciar(None, request=formulario(nueva))
            self.assertNotEqual(nuevo["execution_id"], acuse["execution_id"])

        def test_lectura_rechaza_una_copia_del_permiso_revocado(self):
            self.presencia()
            self.conectar()
            intencion = self.preparar()
            acuse = self.iniciar(intencion)
            original = self.filas(real.PERMIT)[0]
            real.revocar(self.pid, user=self.titular, execution_id=acuse["execution_id"])
            with editing(self.pid) as project:
                append(project, self.p1, kind=real.PERMIT, actor_id=original.actor_id,
                       reason="Copia ficticia del asiento retirado", data=original.data)
            cache.clear()
            self.assertIsNone(real.permiso(self.pid, self.p1, user=self.titular))
            self.assertFalse(real.estado(self.pid, user=self.titular, now=T + 3)["active"])
            with self.assertRaisesRegex(PermissionError, "permission_revoked"):
                self.iniciar(intencion)
            self.assertEqual(len(self.filas(real.PERMIT)), 2)

        def test_lectura_exige_la_intencion_exacta_y_su_alcance(self):
            self.presencia()
            self.conectar()
            for cambio in (dict(intention_id=uuid4().hex), dict(allow_children=True), dict(margin=200)):
                with self.subTest(cambio=cambio):
                    intencion = self.preparar()
                    previa = self.filas(real.INTENT)[-1]
                    datos = dict(previa.data, intention_id=intencion)
                    datos.update(cambio)
                    with editing(self.pid) as project:
                        append(project, self.p1, kind=real.PERMIT, actor_id=previa.actor_id,
                               reason="Confirmación ficticia incompatible", data=datos)
                    self.assertIsNone(real.permiso(self.pid, self.p1, user=self.titular))
                    self.assertFalse(real.estado(self.pid, user=self.titular, now=T + 3)["active"])

        def test_autorizaciones_previas_no_conceden_gasto(self):
            autor = self.project.root.author_id
            with editing(self.pid) as project:
                for kind in ("execution.start", "planning.enable"):
                    append(project, self.p1, kind=kind, actor_id=autor, reason="Asiento ficticio previo",
                           data={"inference_authorized": False})
            self.presencia()
            self.conectar()
            self.assertIsNone(real.permiso(self.pid, self.p1, user=self.titular))
            self.assertFalse(real.estado(self.pid, user=self.titular, now=T + 2)["active"])

        def test_reconectar_con_otros_limites_retira_la_vigencia(self):
            self.presencia()
            self.conectar()
            intencion = self.preparar()
            self.iniciar(intencion)
            self.conectar(daily=9000)
            self.assertIsNone(real.permiso(self.pid, self.p1, user=self.titular))
            self.conectar(daily=10_000)  # Volver a los mismos valores no revive el permiso anterior.
            self.assertIsNone(real.permiso(self.pid, self.p1, user=self.titular))
            with self.assertRaisesRegex(PermissionError, "intention_used"):
                self.iniciar(intencion)
            self.assertEqual(len(self.filas(real.PERMIT)), 1)

        def test_hijas_sin_permiso_explicito_no_heredan(self):
            self.presencia()
            self.conectar()
            self.autorizar(allow_children=False)
            self.assertIsNone(real.permiso(self.pid, "hija-ficticia", user=self.titular))
            self.assertFalse(real.permiso(self.pid, self.p1, user=self.titular)["allow_children"])

        def test_hija_exige_el_asiento_de_division_de_su_version(self):
            self.presencia()
            self.conectar()
            acuse = self.autorizar(allow_children=True)
            hija = uuid4().hex
            template = self.project.settings_snapshot["template"]
            with editing(self.pid) as project:
                record_version(project_id=self.pid, event_id=hija, question_id="P2", version=1,
                               text="¿Subproblema ficticio?", author_id=project.root.author_id,
                               origin="División ficticia", reason="Prueba de alcance",
                               rule_id=template["id"], rule_version=template["version"])
                append(project, hija, kind="round.start", actor_id="sistema", reason="Apertura ficticia",
                       data=dict(visible_from=acuse["permission_sequence"] + 2))
                split = append(project, self.p1, kind="tree.decision", actor_id="sistema",
                               reason="División ficticia", data=dict(decision="split", children=[dict(event_id=hija)]))
            # Aislar la proyección del grafo del motor de deliberación. Los asientos
            # y el corte que se contrastan con ella proceden de la base del hijo.
            graph = SimpleNamespace(project_id=self.pid, root="P1", cut=split.sequence,
                                    nodes={"P1": dict(event_id=self.p1, question_id="P1", version=1),
                                           "P2": dict(event_id=hija, question_id="P2", version=1)},
                                    children={"P1": ["P2"]})
            with mock.patch.object(real, "snapshot", return_value=graph):
                grant = real.permiso(self.pid, hija, user=self.titular)
                self.assertEqual(grant["execution_id"], acuse["execution_id"])
                self.assertEqual(grant["question_id"], "P2")
                self.assertEqual(grant["origin"], dict(kind="division", depth=1, parent_event_id=self.p1))
                graph.cut -= 1
                self.assertIsNone(real.permiso(self.pid, hija, user=self.titular))
                graph.cut += 1
                graph.children["P1"] = []
                self.assertIsNone(real.permiso(self.pid, hija, user=self.titular))

    return Escenarios


if __name__ == "__main__":
    unittest.main()
