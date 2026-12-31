"""13C · P09 · Modo real desde el portal, con datos ficticios y sin red.

Django se configura solo en un proceso hijo, con una base SQLite temporal y propia. El
hijo recibe una lista cerrada de variables y un directorio privado. Recorre los
formularios que ve el titular y deja un resultado por caso. Los dobles sustituyen
el fondo y permiten simular una ronda cerrada. P04 comprueba las rondas abiertas,
los permisos, las intenciones, la presencia y la revocación.
"""
from contextlib import contextmanager
from hashlib import sha256
from html.parser import HTMLParser
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import traceback
from types import SimpleNamespace
import unittest
from unittest import mock
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
MODELS = {"Atlas": "deepseek-v4-flash", "Nara": "qwen4-max"}
LIMITS = dict(real_daily_tokens="20000", real_limit_Atlas="9000", real_limit_Nara="8000")
ESTIMATES = dict(real_minutes="10", real_tokens="2000", real_margin="200")
RESULT = "resultado.json"
TIMEOUT = 120
# Valores ficticios que el padre expone mientras lanza al hijo. Ninguno debe llegarle.
FOREIGN = "valor-ajeno-ficticio"
FOREIGN_NAMES = ("DJANGO_SETTINGS_MODULE", "PYTHONPATH", "SECRET_KEY", "DATABASE_URL", "PGPASSWORD",
                 "NAN_API_KEY", "HTTPS_PROXY", "LA_HORDA_CREDENCIAL_FICTICIA")
# Vigilar también resoluciones de nombres, datagramas y procesos secundarios.
BLOCKED = frozenset({
    "socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg", "socket.getaddrinfo",
    "socket.gethostbyname", "socket.gethostbyaddr", "socket.getnameinfo",
    "socket.getservbyname", "socket.getservbyport", "socket.getprotobyname",
    "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.fork", "os.forkpty"})


class Formularios(HTMLParser):
    """Campos que enviaría un navegador, agrupados por formulario."""

    def __init__(self, html):
        super().__init__()
        self.forms, self.form, self.select, self.area = [], None, None, None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        name, value = attrs.get("name"), attrs.get("value") or ""
        if tag == "form":
            self.form = {}
            self.forms.append((urlsplit(attrs.get("action") or "").path, self.form))
        elif self.form is None:
            return
        elif tag == "input" and name:
            kind = attrs.get("type", "text")
            if kind not in ("submit", "button", "file") and (
                    kind not in ("checkbox", "radio") or "checked" in attrs):
                self.form[name] = value
        elif tag == "select":
            self.select = name
        elif tag == "option" and self.select:
            if "selected" in attrs or self.select not in self.form:
                self.form[self.select] = value
        elif tag == "textarea" and name:
            self.area = name
            self.form[name] = ""

    def handle_data(self, data):
        if self.area:
            self.form[self.area] += data

    def handle_endtag(self, tag):
        if tag == "form":
            self.form = None
        elif tag == "select":
            self.select = None
        elif tag == "textarea" and self.area:
            self.form[self.area] = self.form[self.area].removeprefix("\n")
            self.area = None


# ------------------------------------------------------------- proceso hijo

def _configurar(directory):
    """Configuración de prueba desde el primer acceso, sin cargar la del piloto."""
    import django
    from django.conf import settings

    # Incluir también las aplicaciones locales de las que dependen las migraciones.
    apps = [
        f"servidor.{path.name}" for path in sorted((ROOT / "servidor").iterdir())
        if path.is_dir() and path.name.isidentifier() and not path.is_symlink()
        and any((path / file).exists() for file in ("apps.py", "models.py", "models/__init__.py"))
    ]
    database = directory / "prueba.sqlite3"
    settings.configure(
        SECRET_KEY="clave-ficticia-solo-para-esta-prueba",
        ALLOWED_HOSTS=["testserver"],
        ROOT_URLCONF="servidor.urls",
        DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": str(database)}},
        CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
        MEDIA_ROOT=str(directory / "archivos"),
        STATIC_URL="/static/",
        LANGUAGE_CODE="es", LANGUAGES=(("es", "Español"), ("en", "English")),
        LOCALE_PATHS=[ROOT / "locale", ROOT / "servidor" / "locale"],
        TIME_ZONE="UTC", USE_TZ=True, USE_I18N=True,
        INSTALLED_APPS=[
            "django.contrib.contenttypes", "django.contrib.auth", "django.contrib.sessions",
            "django.contrib.messages", "django.contrib.staticfiles", *apps,
        ],
        MIDDLEWARE=[
            "django.contrib.sessions.middleware.SessionMiddleware",
            "django.middleware.locale.LocaleMiddleware",
            "django.middleware.csrf.CsrfViewMiddleware",
            "django.contrib.auth.middleware.AuthenticationMiddleware",
            "django.contrib.messages.middleware.MessageMiddleware",
        ],
        TEMPLATES=[{
            "BACKEND": "django.template.backends.django.DjangoTemplates",
            "APP_DIRS": True,
            "OPTIONS": {"context_processors": [
                "django.template.context_processors.request",
                "django.template.context_processors.i18n",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]},
        }],
    )
    django.setup()
    from django.core.management import call_command
    from django.db import connection
    from django.test.utils import setup_test_environment

    if connection.vendor != "sqlite" or Path(connection.settings_dict["NAME"]) != database:
        raise RuntimeError("La prueba exige una base privada")
    setup_test_environment()
    call_command("migrate", verbosity=0, interactive=False, run_syncdb=True)


class Casos:
    """Casos del hijo. Sin TestCase, ningún descubrimiento los ejecuta sin Django."""

    @classmethod
    def setUpClass(cls):
        from django.contrib.auth import get_user_model

        # Las sesiones se abren con force_login. No hace falta ninguna contraseña.
        users = get_user_model().objects
        cls.owner = users.create_superuser("titular-ficticio")
        cls.other = users.create_superuser("ajeno-ficticio")

    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.client = self.login(self.owner)

    def login(self, user, language="es"):
        from django.conf import settings
        from django.test import Client

        client = Client(enforce_csrf_checks=True)
        client.force_login(user)
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        return client

    def url(self, name, project=None):
        from django.urls import reverse

        return reverse(name, args=[project.pk] if project else [])

    def html(self, response, status=200):
        self.assertEqual(response.status_code, status)
        return response.content.decode()

    def form(self, html, name, project=None):
        path = self.url(name, project)
        return next((fields for action, fields in Formularios(html).forms if action == path), None)

    def create(self, *, repeat=False):
        """Alta normal del portal, sin campos del modo real."""
        from servidor.administracion.models import Project

        question = f"Pregunta ficticia del caso {self._testMethodName}"
        fields = self.form(self.html(self.client.get(self.url("new_project"))), "new_project")
        self.assertIsNotNone(fields)
        self.assertFalse(any(name.startswith("real_") for name in fields))
        fields["question"] = question
        response = self.client.post(self.url("new_project"), fields)
        self.assertEqual(response.status_code, 302)
        if repeat:
            retry = self.client.post(self.url("new_project"), fields)
            self.assertEqual(retry.status_code, 302)
            self.assertEqual(retry.url, response.url)
        return Project.objects.select_related("root").get(root__text=question)

    def rows(self, project, *kinds):
        from servidor.investigacion.acciones import timeline

        return list(timeline(project.pk).filter(kind__in=kinds))

    def real_rows(self, project):
        return self.rows(project, "real.config", "real.intent", "real.permit", "real.revoke")

    def manage(self, project, client=None):
        return self.html((client or self.client).get(self.url("project_founders", project)))

    @contextmanager
    def requirements(self, *, present=True, fund="", available=True):
        from servidor.administracion import activacion_real as real
        from servidor.agentes import fundadores
        from servidor.agentes.catalogo import FOUNDERS
        from servidor.investigacion.acciones import editing

        @contextmanager
        def locked(project_id):
            with editing(project_id) as project:
                yield SimpleNamespace(project_profiles={project.pk: {}}), project

        round_available = real._ronda_disponible
        binding = dict(period_start=1, period_end=4102444800, included_only=True, rates_sha256="0" * 64)
        with (mock.patch.object(real, "_modo_perfiles", lambda: dict(MODELS)),
              mock.patch.object(real, "_comprobar_fondo", lambda *_: dict(ready=not fund, reason=fund)),
              mock.patch.object(real, "_vinculo", lambda *_: dict(binding)),
              mock.patch.object(real, "_ronda_disponible", lambda *args: available and round_available(*args)),
              mock.patch.object(fundadores, "_locked_project", locked),
              mock.patch.object(fundadores, "_estimate", lambda *_, **__: None)):
            if present:
                identities = {name: sha256(name.encode()).hexdigest() for name in FOUNDERS}
                expires = int(time.time()) + 200
                real.registrar_presencia(
                    [dict(name=name, model=model, agent_id=identities[name], expires_at=expires)
                     for name, model in MODELS.items()], identidades=identities)
            yield real

    def connect(self, project):
        fields = self.form(self.manage(project), "connect_real", project)
        self.assertIsNotNone(fields)
        return self.client.post(self.url("connect_real", project), dict(fields, **LIMITS))

    def prepare(self, project, **extra):
        """Devuelve el formulario de confirmación que recibe el titular."""
        fields = self.form(self.manage(project), "prepare_real", project)
        self.assertIsNotNone(fields)
        html = self.html(self.client.post(self.url("prepare_real", project), dict(fields, **ESTIMATES, **extra)))
        confirmation = self.form(html, "start_real", project)
        self.assertIsNotNone(confirmation)
        english = '<html lang="en">' in html
        self.assertIn('>Start research</button>' if english else '>Iniciar investigación</button>', html)
        self.assertIn('you authorize real spending' if english else 'autorizas gasto real', html)
        return confirmation

    def test_alta(self):
        project = self.create(repeat=True)
        page = self.html(self.client.get(self.url("project", project)))
        self.assertIn('id="inicio-estado"', page)
        self.assertIn('id="modo-real"', page)
        self.manage(project)
        self.assertEqual(self.real_rows(project), [])
        self.assertEqual(len(self.rows(project, "round.start")), 1)
        self.assertEqual(self.rows(project, "execution.start"), [])

    def test_bloqueo(self):
        project = self.create()
        with self.requirements(present=False):
            page = self.manage(project)
            self.assertIn("profiles_offline", page)
            self.assertIn("Atlas y Nara deben estar conectados a la vez", page)
            for name in ("connect_real", "prepare_real", "start_real"):
                self.assertIsNone(self.form(page, name, project))
            token = self.form(page, "language")["csrfmiddlewaretoken"]
            scope = dict(csrfmiddlewaretoken=token, event_id=project.root_id,
                         target_version=f"V{project.root.version}", **ESTIMATES)
            # Fabricar el envío tampoco evita los requisitos.
            for name, fields in (("connect_real", dict(csrfmiddlewaretoken=token, **LIMITS)),
                                 ("prepare_real", scope), ("start_real", dict(scope, intention_id="0" * 32, cost_consent="launch-v1"))):
                self.assertEqual(self.client.post(self.url(name, project), fields).status_code, 409)
        self.assertEqual(self.real_rows(project), [])

    def test_fondo_y_ronda(self):
        project = self.create()
        with self.requirements(fund="dato_ficticio_pendiente"):
            self.assertEqual(self.connect(project).status_code, 302)
            page = self.manage(project)
            self.assertIn("dato_ficticio_pendiente", page)
            self.assertIsNone(self.form(page, "prepare_real", project))
        with self.requirements(available=False):
            page = self.manage(project)
            self.assertIn("round_closed", page)
            self.assertIsNone(self.form(page, "prepare_real", project))
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])

    def test_limites(self):
        project = self.create()
        with self.requirements():
            fields = self.form(self.manage(project), "connect_real", project)
            # Sin valores por defecto.
            self.assertNotIn("real_daily_tokens", fields)
            for name in ("real_limit_Atlas", "real_limit_Nara"):
                self.assertEqual(fields[name], "")
            for wrong in ("0", "-1", "1.5", ""):
                response = self.client.post(self.url("connect_real", project),
                                            dict(fields, **dict(LIMITS, real_daily_tokens=wrong)))
                self.assertEqual(response.status_code, 400)
            response = self.client.post(self.url("connect_real", project), dict(fields, **LIMITS, extra="1"))
            self.assertEqual(response.status_code, 400)
            self.assertEqual(self.real_rows(project), [])
            self.assertEqual(self.connect(project).status_code, 302)
            self.assertEqual(self.connect(project).status_code, 302)
            page = self.manage(project)
            self.assertNotIn(f"{LIMITS['real_daily_tokens']} tokens", page)
            connected = self.form(page, "connect_real", project)
            for name in ("real_limit_Atlas", "real_limit_Nara"):
                self.assertEqual(connected[name], LIMITS[name])
                self.assertIn(f"Límite diario · {LIMITS[name]} tokens", page)
            # Una previsión mayor que el tope no prepara nada.
            fields = self.form(page, "prepare_real", project)
            response = self.client.post(self.url("prepare_real", project),
                                        dict(fields, **dict(ESTIMATES, real_tokens="8000")))
            self.assertEqual(response.status_code, 400)
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])

    def test_doble_clic(self):
        project = self.create()
        with self.requirements() as real:
            self.connect(project)
            confirmation = self.prepare(project)
            self.assertEqual(confirmation.get("cost_consent"), "launch-v1")
            legacy = {k: v for k, v in confirmation.items() if k != "cost_consent"}
            for fields in (legacy, dict(legacy, cost_consent="bad"),
                           dict(legacy, cost_consent=["launch-v1"] * 2)):
                self.assertEqual(self.client.post(self.url("start_real", project), fields).status_code, 400)
            self.assertEqual(self.prepare(project)["intention_id"], confirmation["intention_id"])
            self.assertEqual(self.rows(project, "real.permit"), [])
            self.assertIsNone(real.permiso(project.pk, project.root_id, user=self.owner))
            for _ in range(2):
                response = self.client.post(self.url("start_real", project), confirmation)
                self.assertEqual(response.status_code, 302)
            grants = self.rows(project, "real.permit")
            self.assertEqual(len(grants), 1)
            self.assertIs(grants[0].data["allow_children"], False)
            scope = real.permiso(project.pk, project.root_id, user=self.owner)
            self.assertEqual(scope["cost_consent"], "launch-v1")
            self.assertEqual(scope["execution_id"], grants[0].pk.hex)
            page = self.manage(project)
            self.assertIn("Permiso real vigente", page)
            self.assertIn("El permiso no es un resultado", page)
            self.assertIsNone(self.form(page, "prepare_real", project))
            self.assertIn("Permiso real vigente", self.html(self.client.get(self.url("project", project))))
        # El permiso real no crea el del ensayo.
        self.assertEqual(self.rows(project, "execution.start"), [])

    def test_alcance_alterado(self):
        project = self.create()
        with self.requirements():
            self.connect(project)
            confirmation = self.prepare(project)
            duplicated = dict(confirmation, intention_id=[confirmation["intention_id"]] * 2)
            self.assertEqual(self.client.post(self.url("start_real", project), duplicated).status_code, 400)
            for change in (dict(real_tokens="2001"), dict(real_children="1")):
                response = self.client.post(self.url("start_real", project), dict(confirmation, **change))
                self.assertEqual(response.status_code, 409)
                self.assertNotIn("real_children", self.form(response.content.decode(), "prepare_real", project))
        self.assertEqual(self.rows(project, "real.permit"), [])

    def test_caducidad_al_preparar(self):
        from django.core.cache import cache

        project = self.create()
        with self.requirements() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            fields = self.form(self.manage(project), "prepare_real", project)
            prepare = real.preparar_inicio

            def expire(*args, **kwargs):
                intent = prepare(*args, **kwargs)
                cache.clear()
                return intent

            with mock.patch.object(real, "preparar_inicio", expire):
                response = self.client.post(self.url("prepare_real", project), dict(fields, **ESTIMATES))
            page = self.html(response, 409)
            self.assertIn("profiles_offline", page)
            self.assertIsNone(self.form(page, "start_real", project))
            self.assertEqual(len(self.rows(project, "real.intent")), 1)
            self.assertEqual(self.rows(project, "real.permit"), [])

    def test_reconexion(self):
        project = self.create()
        with self.requirements() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            fields = self.form(self.manage(project), "prepare_real", project)
            prepare = real.preparar_inicio

            def change_limits(*args, **kwargs):
                intent = prepare(*args, **kwargs)
                # Otra pestaña guarda límites distintos antes de mostrar la confirmación.
                individual = {item["agent_id"]: 7000 for item in real.presencia(project.pk, user=self.owner)}
                real.conectar(project.pk, user=self.owner, config=dict(daily_tokens=15000, individual=individual))
                return intent

            with mock.patch.object(real, "preparar_inicio", change_limits):
                response = self.client.post(self.url("prepare_real", project), dict(fields, **ESTIMATES))
            page = self.html(response, 409)
            self.assertIn("Las condiciones cambiaron", page)
            self.assertIsNone(self.form(page, "start_real", project))
            self.assertNotIn("15000 tokens", page)
            self.assertEqual(page.count("Límite diario · 7000 tokens"), 2)
            updated = self.form(page, "connect_real", project)
            self.assertEqual(updated["real_limit_Atlas"], "7000")
            self.assertEqual(updated["real_limit_Nara"], "7000")

            # Cambio posterior a la revisión y anterior al clic final.
            confirmation = self.prepare(project)
            self.assertEqual(self.connect(project).status_code, 302)
            page = self.html(self.client.post(self.url("start_real", project), confirmation), 409)
            self.assertIn("Las condiciones cambiaron", page)
            self.assertIsNone(self.form(page, "start_real", project))
            self.assertEqual(self.rows(project, "real.permit", "execution.start"), [])

    def test_hijas(self):
        project = self.create()
        with self.requirements():
            self.connect(project)
            confirmation = self.prepare(project, real_children="1")
            self.assertEqual(self.client.post(self.url("start_real", project), confirmation).status_code, 302)
        self.assertIs(self.rows(project, "real.permit")[0].data["allow_children"], True)

    def test_revocacion(self):
        project = self.create()
        with self.requirements() as real:
            self.connect(project)
            confirmation = self.prepare(project)
            self.client.post(self.url("start_real", project), confirmation)
            fields = self.form(self.manage(project), "revoke_real", project)
            for _ in range(2):
                self.assertEqual(self.client.post(self.url("revoke_real", project), fields).status_code, 302)
            self.assertEqual(len(self.rows(project, "real.revoke")), 1)
            self.assertIsNone(real.permiso(project.pk, project.root_id, user=self.owner))
            # Reenviar la confirmación anterior no devuelve el permiso.
            page = self.html(self.client.post(self.url("start_real", project), confirmation), 409)
            self.assertIn("Ese permiso está revocado", page)
            self.assertEqual(len(self.rows(project, "real.permit")), 1)
            self.assertIsNone(self.form(self.manage(project), "revoke_real", project))
            self.assertNotEqual(self.prepare(project)["intention_id"], confirmation["intention_id"])

    def test_requisito_perdido(self):
        from django.core.cache import cache

        project = self.create()
        with self.requirements():
            self.connect(project)
            confirmation = self.prepare(project)
        # El requisito cae entre la preparación y el clic del titular.
        with self.requirements(fund="token_limit"):
            page = self.html(self.client.post(self.url("start_real", project), confirmation), 409)
            self.assertIn("Los límites de tokens no cubren la previsión y el margen", page)
            self.assertIsNone(self.form(page, "start_real", project))
            self.assertEqual(self.rows(project, "real.permit"), [])
        with self.requirements():
            self.assertEqual(self.client.post(self.url("start_real", project), confirmation).status_code, 302)
        # Sin perfiles conectados el titular todavía puede retirar el permiso.
        cache.clear()
        with self.requirements(present=False):
            page = self.manage(project)
            self.assertIn("profiles_offline", page)
            fields = self.form(page, "revoke_real", project)
            self.assertIsNotNone(fields)
            self.assertEqual(self.client.post(self.url("revoke_real", project), fields).status_code, 302)
        self.assertEqual(len(self.rows(project, "real.revoke")), 1)

    def test_titular(self):
        project = self.create()
        names = ("connect_real", "prepare_real", "start_real", "revoke_real")
        with self.requirements():
            other = self.login(self.other)
            private = self.html(self.client.get(self.url("project", project)))
            self.assertIn("Acreditado y conectado", private)
            self.assertIn(self.url("project_founders", project) + "#modo-real", private)
            self.assertNotIn('id="modo-real"', self.html(other.get(self.url("project", project))))
            page = self.manage(project, other)
            self.assertIn("Solo el titular del proyecto puede consultar y autorizar el modo real", page)
            token = self.form(page, "language")["csrfmiddlewaretoken"]
            for name in names:
                url = self.url(name, project)
                self.assertIsNone(self.form(page, name, project))
                self.assertEqual(other.post(url, dict(csrfmiddlewaretoken=token)).status_code, 403)
                # Sin CSRF tampoco vale la cuenta titular. GET no inicia nada.
                self.assertEqual(self.client.post(url, {}).status_code, 403)
                self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.real_rows(project), [])

    def test_modos_e_idiomas(self):
        project = self.create()
        with self.requirements():
            page = self.manage(project)
            self.assertIn("Inicio local", page)
            self.assertIn("Modo real · Atlas y Nara", page)
            english = self.manage(project, self.login(self.owner, "en"))
            self.assertIn("Local start", english)
            self.assertIn("Real mode · Atlas and Nara", english)
            self.assertIn("Set the daily limits for Atlas and Nara.", english)
            # La ruta del ensayo conserva sus campos y no toca el modo real.
            token = self.form(page, "language")["csrfmiddlewaretoken"]
        response = self.client.post(self.url("start_research", project), dict(
            csrfmiddlewaretoken=token, event_id=project.root_id, target_version=f"V{project.root.version}",
            estimated_minutes="10", estimated_tokens="2000", margin="200"))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.real_rows(project), [])


def _vigilar():
    """Vigilar las operaciones auditadas por Python sin registrar direcciones ni argumentos."""
    import socket

    attempts = []

    def guard(event, args, blocked=BLOCKED):
        # asyncio puede necesitar un par local de sockets para su bucle.
        if event in blocked or (event == "socket.__new__" and args[1] != socket.AF_UNIX):
            attempts.append(event)
            raise PermissionError("Red y procesos no permitidos en las pruebas")

    sys.addaudithook(guard)
    return attempts


def _comprobar_vigilancia(attempts):
    """Emitir los sucesos de auditoría sin crear sockets ni intentar llamadas."""
    import socket

    before = len(attempts)
    for event, args in (
        ("socket.__new__", (None, socket.AF_INET, socket.SOCK_STREAM, 0)),
        ("socket.__new__", (None, socket.AF_INET6, socket.SOCK_DGRAM, 0)),
        ("socket.connect", (None, None)),
        ("socket.sendto", (None, None)),
        ("socket.getaddrinfo", (None, None, 0, 0, 0)),
        ("subprocess.Popen", (None, (), None, None)),
    ):
        try:
            sys.audit(event, *args)
        except PermissionError:
            continue
        raise AssertionError(f"El gancho permitió {event}")
    return attempts[before:]


def _hijo(directory):
    # Anotar lo recibido antes de que Django añada variables como TZ.
    received = dict(environment=sorted(os.environ), directory=Path.cwd() == directory,
                    fictitious=os.environ.get("LA_HORDA_SOLO_FICTICIOS"),
                    foreign=any(FOREIGN in value for value in (*os.environ.values(), *sys.path)))
    if (not sys.flags.isolated or not sys.flags.no_site or not received["directory"]
            or received["foreign"] or dict(os.environ) != _entorno(directory)):
        raise RuntimeError("Entorno de prueba no aislado antes de configurar Django")
    attempts = _vigilar()
    _configurar(directory)

    class Resultado(unittest.TestResult):
        def __init__(self):
            super().__init__()
            self.passed = []

        def addSuccess(self, test):
            super().addSuccess(test)
            self.passed.append(test._testMethodName)

    outcome = Resultado()
    cases = type("CasosDjango", (Casos, unittest.TestCase), {})
    unittest.defaultTestLoader.loadTestsFromTestCase(cases).run(outcome)
    network = list(attempts)
    failures = {test.id().rsplit(".", 1)[-1]: text for test, text in (*outcome.failures, *outcome.errors)}
    report = dict(received, run=outcome.testsRun, passed=outcome.passed, failures=failures, network=network,
                  guard=_comprobar_vigilancia(attempts))
    (directory / RESULT).write_text(json.dumps(report), encoding="utf-8")


# ------------------------------------------------------------ proceso padre

def _rutas():
    """Solo los directorios de instalación de Django y sus dependencias."""
    paths = []
    for name in ("django", "asgiref", "sqlparse"):
        spec = importlib.util.find_spec(name)
        if spec is None or not spec.submodule_search_locations:
            raise RuntimeError(f"Falta la dependencia {name}")
        paths.append(str(Path(list(spec.submodule_search_locations)[0]).absolute().parent))
    return list(dict.fromkeys(paths))


def _entorno(directory):
    """Lista cerrada. No copia ninguna variable del supervisor."""
    private = str(directory)
    return dict(
        PATH=os.defpath, HOME=private, TMPDIR=private,
        XDG_CONFIG_HOME=private, XDG_DATA_HOME=private, XDG_STATE_HOME=private, XDG_CACHE_HOME=private,
        LANG="C.UTF-8", LC_ALL="C.UTF-8", LA_HORDA_SOLO_FICTICIOS="1")


def _texto(output):
    return output.decode("utf-8", "replace") if isinstance(output, bytes) else output or ""


def _ejecutar_hijo():
    """Un error de arranque se comunica una sola vez en setUpClass."""
    with tempfile.TemporaryDirectory(prefix="horda-p09-") as name:
        directory = Path(name).resolve()
        try:
            process = subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-X", "faulthandler",
                 str(Path(__file__).resolve()), "--hijo-p09", str(directory), *_rutas()],
                cwd=directory, env=_entorno(directory), stdin=subprocess.DEVNULL, capture_output=True,
                text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT)
            path = directory / RESULT
            if not process.returncode and path.is_file():
                return json.loads(path.read_text(encoding="utf-8"))
            reason = f"código {process.returncode}\n{process.stdout}{process.stderr}"
        except subprocess.TimeoutExpired as exc:
            reason = f"más de {TIMEOUT} segundos\n{_texto(exc.stdout)}{_texto(exc.stderr)}"
    raise RuntimeError("El proceso de prueba no terminó · " + reason)


class PortalInvestigacionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Exponer variables ajenas al lanzar comprueba el aislamiento en el proceso real.
        with mock.patch.dict(os.environ, dict.fromkeys(FOREIGN_NAMES, FOREIGN)):
            cls.result = _ejecutar_hijo()

        for key, detail in cls.result["failures"].items():
            if not key.startswith("test_"):
                raise RuntimeError(detail)
        expected = {name for name in vars(Casos) if name.startswith("test_")}
        completed = set(cls.result["passed"]) | set(cls.result["failures"])
        if completed != expected:
            raise RuntimeError(f"Casos sin resultado o inesperados en el hijo: {sorted(expected ^ completed)}")

    def check(self, name):
        if name in self.result["failures"]:
            self.fail(self.result["failures"][name])
        self.assertIn(name, self.result["passed"], f"El hijo no acreditó el caso {name}")

    def test_alta_compatible_sin_permisos(self):
        self.check("test_alta")

    def test_bloqueo_explicado_y_aplicado(self):
        self.check("test_bloqueo")

    def test_fondo_y_ronda_pendientes(self):
        self.check("test_fondo_y_ronda")

    def test_limites_configurables(self):
        self.check("test_limites")

    def test_doble_clic_crea_un_permiso(self):
        self.check("test_doble_clic")

    def test_alcance_alterado_se_rechaza(self):
        self.check("test_alcance_alterado")

    def test_caducidad_impide_mostrar_confirmacion(self):
        self.check("test_caducidad_al_preparar")

    def test_cambiar_limites_invalida_la_confirmacion(self):
        self.check("test_reconexion")

    def test_hijas_con_permiso_explicito(self):
        self.check("test_hijas")

    def test_revocacion_idempotente_y_definitiva(self):
        self.check("test_revocacion")

    def test_requisito_perdido_bloquea_y_permite_revocar(self):
        self.check("test_requisito_perdido")

    def test_solo_titular_con_csrf(self):
        self.check("test_titular")

    def test_modos_separados_en_dos_lenguas(self):
        self.check("test_modos_e_idiomas")

    def test_todos_los_casos_sin_red(self):
        expected = sum(name.startswith("test_") for name in vars(Casos))
        self.assertEqual(self.result["run"], expected)
        self.assertEqual(self.result["network"], [])

    def test_entorno_del_padre_excluido(self):
        self.assertIs(self.result["foreign"], False)
        self.assertEqual(set(self.result["environment"]), {
            "PATH", "HOME", "TMPDIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME",
            "LANG", "LC_ALL", "LA_HORDA_SOLO_FICTICIOS"})
        self.assertIs(self.result["directory"], True)
        self.assertEqual(self.result["fictitious"], "1")

    def test_vigilancia_rechaza_red_y_procesos(self):
        self.assertEqual(self.result["guard"], ["socket.__new__", "socket.__new__", "socket.connect",
                                                "socket.sendto", "socket.getaddrinfo", "subprocess.Popen"])


if __name__ == "__main__":
    if sys.argv[1:2] != ["--hijo-p09"]:
        unittest.main()
    try:
        # -I -S excluye PYTHONPATH, paquetes de usuario, .pth y sitecustomize.
        sys.path.insert(0, str(ROOT))
        sys.path.extend(sys.argv[3:])
        _hijo(Path(sys.argv[2]))
    except BaseException:  # También un SystemExit de la configuración debe explicar su causa.
        traceback.print_exc()
        sys.exit(1)
