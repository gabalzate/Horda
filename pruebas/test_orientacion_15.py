"""Jornada 15 · F04 · Orientación del titular desde el alta de P1 hasta el modo real.

Datos ficticios, sin red. Django se configura solo en un proceso hijo aislado, con las
mismas utilidades que test_portal_investigacion. Los dobles sustituyen el control de gasto
y la lectura del libro. No acreditan tarifas, saldo, el alta efectiva del fondo ni la
disponibilidad del proveedor. Ese recorrido corresponde a la aceptación transversal.
"""
from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock
from urllib.parse import urlsplit

from pruebas import test_portal_investigacion as portal

ROOT = Path(__file__).resolve().parent.parent
STEP = re.compile(r'data-paso="(\w+)" data-estado="(\w+)"')
ALERT = re.compile(r'<p class="box" role="alert">([^<]*)</p>')
CONNECTION = re.compile(r'<details id="real-conexion-privada">(.*?)</details>', re.DOTALL)
SHEET = re.compile(r'<details id="real-ficha-fondo">(.*?)</details>', re.DOTALL)
FIELDS = ("period_start", "period_end", "included_only=True", "individual",
          "versions")
CONNECT_CALL = "<code>conexion_real.conectado</code>"
SECRET = "Bearer secreto-ficticio"
DAY = 86400
# Segundos hasta el fin del periodo ficticio. Con un día o menos, el estado ya no puede ser active.
REMAINING = dict(expired=0, expiring=DAY)
# Palabras en minúsculas, como un código público. Ninguna figura en el contrato.
# Contener ficticio, o parecerse a un código de ensayo, tampoco los hace públicos.
PRIVATE = ("clave_privada_interna", "saldo_cuenta_titular", "ruta_directorio_privado",
           "clave_ficticio_privada", "ficticio_saldo_titular", "dato_ficticio_pendiente_privado")
# Marcador ficticio con formato de código. La expresión regular lo admite, la página no debe mostrarlo.
MARKER = "sk_ficticio_0a1b2c3d4e5f"
# Parecen tarifarios, pero ningún contrato los reconoce.
UNKNOWN_RATES = ("unknown_price_error", "unknown_rates_error", "unknown_tariff_error", "rates_unverified_error",
                 "price", "rates", "tariff")
CHILD = ("import sys; sys.path.insert(0, sys.argv[1]); sys.path.extend(sys.argv[3:]); "
         "from pruebas.test_orientacion_15 import _hijo; _hijo(sys.argv[2])")

# Solo las utilidades del recorrido. Sus casos se ejecutan en su propio módulo.
Utilidades = type("Utilidades", (), {
    name: value for name, value in vars(portal.Casos).items()
    if not name.startswith("test_") and name not in ("__dict__", "__weakref__")})


class Casos(Utilidades):
    """Casos del hijo. Sin TestCase, ningún descubrimiento los ejecuta sin Django."""

    def setUp(self):
        super().setUp()
        # Un solo instante por caso. El resumen y los libros ficticios nunca difieren por un cambio de segundo.
        self.now = int(time.time())

    def steps(self, html):
        found = STEP.findall(html)
        self.assertEqual([key for key, _ in found], ["fund", "rates", "presence", "limits", "permission"])
        self.assertLessEqual(html.count('aria-current="step"'), 1)
        return dict(found)

    def info(self, project):
        from servidor.administracion import fundadores

        return {step["key"]: step["state"] for step in fundadores.real_info(project, self.owner)["guide"]}

    def stored(self):
        """Contenido de todas las tablas, salvo las sesiones."""
        from django.apps import apps

        return {model._meta.label: list(model._base_manager.order_by("pk").values())
                for model in apps.get_models()
                if model._meta.managed and not model._meta.proxy and model._meta.app_label != "sessions"}

    def resumen(self, status="active", **changes):
        """Resumen ficticio completo y coherente con el estado. Sin control se conserva el efectivo."""
        from servidor.agentes import fundadores

        current = dict(fundadores.summary(user=self.owner), status=status)
        if status != "unconfigured":
            current.update(suspended=status == "suspended", available_tokens=0, reserved_tokens=0, confirmed_tokens=0,
                           daily_founder_tokens=int(portal.LIMITS["real_daily_tokens"]),
                           period_start=self.now - DAY, period_end=self.now + REMAINING.get(status, 2 * DAY))
        return dict(current, **changes)

    def resumenes_no_verificables(self):
        """Resúmenes con un estado desconocido, incompletos o contradictorios."""
        good, absent = self.resumen(), self.resumen("unconfigured")
        return (
            # La ausencia solo admite None en el periodo y el tope, cero disponibles y ninguna suspensión.
            *(dict(absent, period_end=value) for value in (False, 0, "", [], {})),
            *(dict(absent, period_start=value) for value in (False, 0, "", good["period_start"])),
            *(dict(absent, suspended=value) for value in (True, None, 0)),
            *(dict(absent, daily_founder_tokens=value) for value in (0, 20000)),
            *(dict(absent, available_tokens=value) for value in (None, False, 1)),
            *({key: value for key, value in absent.items() if key != field}
              for field in ("suspended", "period_start", "period_end", "available_tokens", "daily_founder_tokens")),
            # El estado y las fechas se contradicen. El fin es exclusivo.
            *(self.resumen(status, period_end=self.now)
              for status in ("active", "expiring", "exhausted", "suspended")),
            self.resumen("expired", period_end=self.now + DAY),
            # active exige más de un día. expiring, un día o menos.
            *(self.resumen("active", period_end=self.now + left) for left in (1, DAY - 1, DAY)),
            self.resumen("expiring", period_end=self.now + 2 * DAY),
            *(dict(good, period_start=value)
              for value in (None, True, 0, "1", float(good["period_start"]), self.now + DAY, good["period_end"])),
            {key: value for key, value in good.items() if key != "period_start"},
            None, {}, [("status", "active")],
            *({key: value for key, value in good.items() if key != field}
              for field in ("status", "suspended", "period_end", "available_tokens", "daily_founder_tokens")),
            *(dict(good, status=value) for value in (None, "", MARKER, "ACTIVE", ["active"])),
            # El estado y la suspensión se contradicen.
            *(self.resumen(status, suspended=True) for status in ("active", "expiring", "exhausted")),
            self.resumen("suspended", suspended=False), dict(good, suspended=None),
            dict(good, available_tokens="1"), dict(good, reserved_tokens=-1), dict(good, period_end=None),
            # Sin fondo no puede haber un periodo.
            self.resumen("unconfigured", period_end=good["period_end"]))

    def test_desde_cero(self):
        fields = self.form(self.html(self.client.get(self.url("new_project"))), "new_project")
        response = self.client.post(self.url("new_project"), dict(fields, question="Pregunta ficticia desde cero"))
        self.assertEqual(response.status_code, 302)
        target = urlsplit(response.url)
        page = self.html(self.client.get(target.path + ("?" + target.query if target.query else "")))

        from servidor.administracion.models import Project

        project = Project.objects.select_related("root").get(root__text="Pregunta ficticia desde cero")
        steps = self.steps(page)
        self.assertEqual((steps["fund"], steps["presence"], steps["limits"], steps["permission"]),
                         ("absent", "missing", "pending", "waiting"))
        self.assertIn(steps["rates"], ("pending", "unchecked"))
        self.assertIn("Cómo preparar el control", page)
        self.assertNotIn("included_micros", page)
        self.assertIn("Tope interno de gasto del periodo", page)
        for field in FIELDS:
            self.assertIn(f"<code>{field}</code>", page)
        link = self.url("project_founders", project)
        self.assertIn(f'href="{link}#modo-real"', page)
        page = self.html(self.client.get(link))
        self.assertIn(f'href="{link}?preparar=1#modo-real"', page)
        refreshed = self.html(self.client.get(link, {"preparar": "1"}))
        self.assertIn("Preparación bloqueada", refreshed)
        self.assertIn("No se ha concedido ningún permiso", refreshed)
        self.assertEqual(self.steps(page), steps)
        for name in ("connect_real", "prepare_real", "start_real"):
            self.assertIsNone(self.form(page, name, project))
        # La conexión privada se explica completa, en orden y en los dos idiomas.
        for language, texts in (
                ("es", ("En el ejecutor privado, llama a", CONNECT_CALL, "Indícala siempre de forma explícita",
                        "Repetirla no reinicia el consumo por modelo", "Atlas y Nara disponibles a la vez", "<code>--comprobar</code>",
                        "Vuelve a este portal", "Preparar lanzamiento", "introduce los mismos valores",
                        "Conectar, comprobar y guardar los topes no autoriza P1",
                        "Autorizar investigación real en P1")),
                ("en", ("In the private runner, call", CONNECT_CALL, "Always pass them explicitly",
                        "Repeating it does not reset model usage", "Atlas and Nara available at the same time",
                        "<code>--comprobar</code>", "Return to this portal", "Prepare launch",
                        "enter the same", "Connecting, checking and saving limits do not authorize P1",
                        "Authorize real research on P1"))):
            client = self.login(self.owner, language)
            for name in ("project", "project_founders"):
                found = CONNECTION.findall(self.html(client.get(self.url(name, project))))
                self.assertEqual(len(found), 1, f"{name} · {language}")
                position = 0
                for text in texts:
                    self.assertIn(text, found[0][position:], f"{name} · {language}")
                    position = found[0].index(text, position) + len(text)
        self.assertEqual(self.real_rows(project), [])

    def test_recorrido(self):
        from django.core.cache import cache

        project = self.create()
        with self.requirements(present=False):
            steps = self.steps(self.manage(project))
            self.assertEqual((steps["presence"], steps["limits"]), ("missing", "pending"))
        with self.requirements():
            steps = self.steps(self.manage(project))
            self.assertEqual((steps["presence"], steps["limits"], steps["permission"]),
                             ("done", "pending", "waiting"))
            self.assertEqual(self.connect(project).status_code, 302)
            page = self.manage(project)
            self.assertEqual(self.steps(page), dict(fund="done", rates="done", presence="done",
                                                    limits="done", permission="pending"))
            self.assertIn("Falta tu permiso. Prepara el inicio", page)
            confirmation = self.prepare(project)
            self.assertEqual(self.info(project)["permission"], "pending")
            self.assertEqual(self.client.post(self.url("start_real", project), confirmation).status_code, 302)
            self.assertEqual(set(self.info(project).values()), {"done"})
            cache.clear()
            page = self.manage(project)
            steps = self.steps(page)
            # Perder la presencia no retira el permiso. Los topes guardados tampoco prueban que caducara.
            self.assertEqual((steps["presence"], steps["permission"]), ("missing", "done"))
            self.assertNotIn("La conexión caducó", page)

    @contextmanager
    def ledger(self, project, *, ages=(None, None), period=None, fund=None, link=None, linked=True,
               cards=None, status="active", missing=(), balance=None, complete=False):
        """Libro ficticio ya leído. No acredita el formato ni el alta del libro efectivo.

        complete añade las fichas sin conexión de los otros tres fundadores del catálogo.

        missing son las claves que faltan en la configuración del fondo. ages son los segundos desde
        el último contacto de Atlas y Nara. period son los segundos transcurridos y restantes del
        fondo. La lectura de presencia posterior al fondo es la de activacion_real, sin sustituir.

        El resumen copia el periodo y el tope diario del libro. Si el periodo no está vigente o el tope no
        es un entero admisible, conserva el de una lectura anterior favorable. balance altera campos del resumen. Con status="expired" y sin period, el
        fondo vence entre la lectura del libro, un segundo antes, y la del resumen.
        """
        from kit import cliente
        from servidor.administracion import activacion_real as real
        from servidor.agentes import catalogo, fundadores

        now = moment = self.now
        if period is None:
            period = (DAY, REMAINING.get(status, 2 * DAY))
            moment -= status == "expired"
        identities = {name: sha256(name.encode()).hexdigest() for name in catalogo.FOUNDERS}
        config = dict(period_start=now - period[0], period_end=now + period[1], included_micros=1,
                      included_only=True, identities=identities, daily_tokens=int(portal.LIMITS["real_daily_tokens"]),
                      individual={identities[name]: int(portal.LIMITS["real_limit_" + name])
                                  for name in portal.MODELS})
        binding = dict(project_id=project.pk, period_start=config["period_start"],
                       models=dict(portal.MODELS), rates={})
        config.update(fund or {})
        for key in missing:
            del config[key]
        binding.update(link or {})
        contacts = []
        for (name, model), age in zip(portal.MODELS.items(), ages):
            card = dict(name=name, model=model, agent_id=identities[name], last_seen=None,
                        online=age is not None and age <= cliente.MAX_SILENCE.total_seconds())
            if age is not None:
                card["last_seen"] = datetime.fromtimestamp(now - age, UTC).isoformat()
            contacts.append(dict(card, **(cards or {}).get(name, {})))
        if complete:
            contacts += [dict(name=name, model=model, agent_id=identities[name], last_seen=None, online=False)
                         for name, model in catalogo.profiles().items() if name not in portal.MODELS]
        book = SimpleNamespace(config=config, project_profiles={project.pk: binding} if linked else {}, now=moment)
        start, end = config.get("period_start"), config.get("period_end")
        current = type(start) is int and type(end) is int and start <= moment < end
        dates = dict(period_start=start, period_end=end) if current and status != "unconfigured" else {}
        daily = config.get("daily_tokens")
        if status != "unconfigured" and type(daily) is int and daily >= 0:
            dates["daily_founder_tokens"] = daily
        summary = self.resumen(status, **dict(dates, **(balance or {})))

        def present(item, moment):
            return real._presencia_fondo(item, moment, dict(portal.MODELS), identities, set(portal.MODELS))

        with (mock.patch.object(fundadores, "_Book", lambda *_: book),
              mock.patch.object(fundadores, "_profiles", lambda *_, **__: contacts),
              mock.patch.object(fundadores, "profiles", lambda **_: contacts),
              mock.patch.object(fundadores, "summary", lambda **_: summary),
              mock.patch.object(catalogo, "validate_rates", lambda rates, _: rates),
              mock.patch.object(cliente, "contact_time", datetime.fromisoformat),
              mock.patch.object(real, "_presentes", present)):
            yield

    def offered(self, project, *, presence="done", **changes):
        """Conexión y preparación ofrecidas, y motivo, con ambos perfiles presentes y el libro ficticio.

        La primera lectura siempre acredita a ambos. Si faltan identidades o el vínculo no corresponde
        al periodo y modelos actuales, la segunda lectura no puede corroborarla.
        """
        from django.utils import translation
        from servidor.administracion import activacion_real as real, fundadores as views

        present = [dict(name=name, model=model, agent_id=sha256(name.encode()).hexdigest(),
                        expires_at=int(time.time()) + 200) for name, model in portal.MODELS.items()]
        results = []
        for en, language in enumerate(("es", "en")):
            with (self.ledger(project, ages=(1, 1), **changes), translation.override(language),
                  mock.patch.object(real, "_presentes", lambda *_: present)):
                info = views.real_info(project, self.owner)
            with mock.patch.object(views, "real_info", lambda *_, info=info: info):
                page = self.manage(project, self.login(self.owner, language))
            detail = f"{language} · {changes}"
            self.assertEqual(self.steps(page)["presence"], presence, detail)
            self.assertEqual(page.count(("Acreditado y conectado", "Accredited and connected")[en]),
                             2 if presence == "done" else 0, detail)
            self.assertEqual(page.count(("Presencia sin comprobar", "Presence not checked")[en]),
                             2 if presence == "unchecked" else 0, detail)
            self.assertIsNone(self.form(page, "start_real", project), detail)
            if info["reason"]:
                self.assertIn(f"<code>{info['reason']}</code>", page, detail)
                self.assertIn(views.REAL_REASONS[info["reason"]][en], page, detail)
            results.append((*(self.form(page, name, project) is not None for name in ("connect_real", "prepare_real")),
                            info["reason"]))
        self.assertEqual(results[0], results[1], changes)
        return results[0]

    def test_presencia(self):
        from django.utils import translation
        from servidor.administracion import fundadores as views

        project = self.create()
        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)

            def state(*ages, **changes):
                with self.ledger(project, ages=ages, **changes):
                    return self.info(project)["presence"]

            self.assertEqual(state(1, 1), "done")
            self.assertEqual(state(1, 3600), "partial")
            self.assertEqual(state(3600, 3600), "expired")
            # Un solo contacto o los topes guardados no acreditan una conexión de ambos.
            self.assertEqual(state(3600, None), "missing")
            self.assertEqual(state(None, None), "missing")
            for changes in (dict(cards=dict(Nara=dict(agent_id="0" * 64))),
                            dict(cards=dict(Atlas=dict(model="modelo-ficticio"))),
                            dict(link=dict(period_start=1)), dict(link=dict(models={}))):
                self.assertEqual(state(3600, 3600, **changes), "changed")
            # Contactos anteriores al periodo, del ensayo local o sin proyecto vinculado.
            self.assertEqual(state(2 * 86400, 2 * 86400), "missing")
            self.assertEqual(state(3600, 3600, fund=dict(included_micros=0)), "missing")
            self.assertEqual(state(3600, 3600, linked=False), "missing")
            # Un libro ilegible no acredita que falte la conexión.
            with mock.patch.object(views, "_linked_fund", side_effect=ValueError(SECRET)):
                self.assertEqual(state(3600, 3600), "unchecked")
            for language, text in (("es", "La conexión caducó"), ("en", "The connection has expired")):
                with self.ledger(project, ages=(3600, 3600)), translation.override(language):
                    guide = views.real_info(project, self.owner)["guide"]
                    self.assertTrue(any(text in step["text"] for step in guide))

    def test_presencia_sin_comprobar(self):
        """El diagnóstico, las tarjetas y la guía coinciden si no se pudo leer la presencia."""
        from django.utils import translation
        from servidor.administracion import activacion_real as real, fundadores as views
        from servidor.agentes import fundadores

        project = self.create()
        reasons = views.REAL_REASONS

        def check(page, en, detail):
            self.assertEqual(self.steps(page)["presence"], "unchecked", detail)
            self.assertIn("<code>presence_unchecked</code>", page, detail)
            self.assertIn(reasons["presence_unchecked"][en], page, detail)
            self.assertIn(views.REAL_GUIDE["presence", "unchecked"][en], page, detail)
            self.assertEqual(page.count(("Presencia sin comprobar", "Presence not checked")[en]), 2, detail)
            for wrong in ("<code>profiles_offline</code>", reasons["profiles_offline"][en], SECRET,
                          ("Sin acreditación vigente", "No current accreditation")[en],
                          ("Cómo conectar a Atlas y Nara", "How to connect Atlas and Nara")[en],
                          *(views.REAL_GUIDE["presence", state][en]
                            for state in ("missing", "partial", "expired", "changed"))):
                self.assertNotIn(wrong, page, detail)
            for form in ("connect_real", "prepare_real", "start_real"):
                self.assertIsNone(self.form(page, form, project), detail)

        def check_pages_and_posts():
            for en, language in enumerate(("es", "en")):
                client = self.login(self.owner, language)
                for name in ("project", "project_founders"):
                    page = self.html(client.get(self.url(name, project)))
                    check(page, en, f"{language} · {name}")
                token = self.form(page, "language")["csrfmiddlewaretoken"]
                scope = dict(event_id=project.root_id, target_version=f"V{project.root.version}", **portal.ESTIMATES)
                for name, data in (("connect_real", portal.LIMITS), ("prepare_real", scope)):
                    page = self.html(client.post(self.url(name, project), dict(data, csrfmiddlewaretoken=token)), 409)
                    check(page, en, f"{language} · POST {name}")
                    self.assertEqual(ALERT.findall(page), [reasons["presence_unchecked"][en]], f"{language} · {name}")

        # Páginas y POST completos con el libro ilegible, sin sustituir el diagnóstico.
        with (self.requirements(present=False),
              mock.patch.object(views, "_linked_fund", side_effect=ValueError(SECRET))):
            check_pages_and_posts()

        # La lectura de activación falla y devuelve una lista vacía. Basta con que una
        # de las fichas públicas siga en línea para que no se pueda afirmar la desconexión.
        grant = views.start_info(project, self.owner)
        with self.requirements(present=False):
            for ages in ((1, 3600), (None, 1)):
                with (self.ledger(project, ages=ages),
                      mock.patch.object(views, "start_info", return_value=grant),
                      mock.patch.object(fundadores, "_profiles", side_effect=ValueError(SECRET))):
                    self.assertEqual(real.presencia(project.pk, user=self.owner), [])
                    check_pages_and_posts()
        self.assertEqual(self.real_rows(project), [])

        # activacion_real._presencia_fondo convierte el error en una lista vacía. El fallo puede durar o
        # ser pasajero, y entonces la segunda lectura muestra a los dos conectados.
        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
            for lasting in (True, False):
                for en, language in enumerate(("es", "en")):
                    linked = dict(side_effect=ValueError(SECRET)) if lasting else dict(wraps=views._linked_fund)
                    with (self.ledger(project, ages=(1, 1)), translation.override(language),
                          mock.patch.object(fundadores, "_profiles", side_effect=ValueError(SECRET)),
                          mock.patch.object(views, "_linked_fund", **linked)):
                        self.assertEqual(real.presencia(project.pk, user=self.owner), [])
                        self.assertEqual(real.estado(project.pk, user=self.owner)["reason"], "profiles_offline")
                        info = views.real_info(project, self.owner)
                    self.assertIs(info["ready"], False)
                    client = self.login(self.owner, language)
                    with mock.patch.object(views, "real_info", lambda *_, info=info: info):
                        for name in ("project", "project_founders"):
                            check(self.html(client.get(self.url(name, project))), en, f"{language} · {name} · {lasting}")
            # Una ausencia o una caducidad acreditadas conservan su diagnóstico.
            for age, presence in ((None, "missing"), (3600, "expired")):
                with self.ledger(project, ages=(age, age)):
                    info = views.real_info(project, self.owner)
                self.assertEqual((info["reason"], info["presence_checked"]), ("profiles_offline", True))
                self.assertIn(("presence", presence), [(step["key"], step["state"]) for step in info["guide"]])

    def test_presencia_contradictoria(self):
        """Un POST cuya primera lectura falla no anuncia una desconexión que la página desmiente."""
        from servidor.administracion import fundadores as views

        project = self.create()
        with self.requirements() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            limits = dict(self.form(self.manage(project), "connect_real", project),
                          **dict(portal.LIMITS, real_daily_tokens="16000"))
            fields = dict(self.form(self.manage(project), "prepare_real", project), **portal.ESTIMATES)
            confirmation = self.prepare(project)
            current = real._presentes
            # activacion_real convierte la mayoría de los fallos del libro en una lista vacía.
            for name, data, first in (("connect_real", limits, []), ("connect_real", limits, ValueError(SECRET)),
                                      ("connect_real", limits, KeyError(SECRET)),
                                      ("prepare_real", fields, []), ("start_real", confirmation, [])):
                for en, language in enumerate(("es", "en")):
                    detail = f"{language} · {name} · {type(first).__name__}"
                    client = self.login(self.owner, language)
                    token = self.form(self.manage(project, client), "language")["csrfmiddlewaretoken"]
                    pending = [first]

                    def flaky(*args):
                        if not pending:
                            return current(*args)
                        answer = pending.pop()
                        if isinstance(answer, Exception):
                            raise answer
                        return answer

                    with mock.patch.object(real, "_presentes", flaky):
                        page = self.html(client.post(self.url(name, project), dict(data, csrfmiddlewaretoken=token)), 409)
                    self.assertEqual(pending, [], detail)
                    self.assertEqual(ALERT.findall(page), [views.REAL_REASONS["presence_inconclusive"][en]], detail)
                    self.assertEqual(self.steps(page)["presence"], "done", detail)
                    self.assertEqual(page.count(("Acreditado y conectado", "Accredited and connected")[en]), 2, detail)
                    for wrong in (SECRET, views.REAL_REASONS["profiles_offline"][en],
                                  views.REAL_REASONS["budget_blocked"][en]):
                        self.assertNotIn(wrong, page, detail)
                    self.assertIsNone(self.form(page, "start_real", project), detail)
        # Los rechazos no guardan los topes nuevos, otra intención ni un permiso.
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config", "real.intent"])
        # Una desconexión que la página confirma conserva su diagnóstico.
        from django.core.cache import cache

        cache.clear()
        with self.requirements(present=False):
            page = self.html(self.client.post(self.url("connect_real", project), limits), 409)
            self.assertEqual(ALERT.findall(page), [views.REAL_REASONS["profiles_offline"][0]])

    def test_contraste_por_perfil(self):
        """El número de perfiles conectados no identifica cuál sigue presente."""
        from servidor.administracion import fundadores as views

        project = self.create()
        both = [dict(name=name, model=model, online=True) for name, model in portal.MODELS.items()]
        atlas = [dict(item, online=item["name"] == "Atlas") for item in both]
        with self.requirements():
            for ages, profiles, cards, expected in (
                    ((1, 3600), atlas, {}, "partial"),
                    ((3600, 1), atlas, {}, "unchecked"),
                    ((1, 3600), both, {}, "unchecked"),
                    ((1, 3600), both, {"Nara": {"online": True}}, "unchecked"),
                    ((1, None), both, {"Nara": {"online": True}}, "unchecked"),
                    ((1, 3600), atlas, {"Atlas": {"agent_id": "0" * 64}}, "unchecked"),
                    ((1, 1), both, {"Nara": {"agent_id": "0" * 64}}, "unchecked")):
                with self.ledger(project, ages=ages, cards=cards):
                    self.assertEqual(views._real_presence(project, self.owner, profiles), expected,
                                     (ages, profiles, cards))
            with self.ledger(project, ages=(1, 3600), linked=False):
                self.assertEqual(views._real_presence(project, self.owner, atlas), "unchecked")

    def test_fichas_caducadas_tras_acreditacion(self):
        """Activación ve a ambos. Las fichas del mismo proyecto ya muestran contactos caducados."""
        self.check_discrepancy(ages=(3600, 3600))

    def test_identidad_tras_acreditacion(self):
        """Ambos contactos siguen vigentes, pero la ficha pública de Atlas cambió de identidad."""
        self.check_discrepancy(ages=(1, 1), cards={"Atlas": {"agent_id": "0" * 64}})

    def test_fichas_ilegibles_tras_acreditacion(self):
        """La presencia de activación sigue vigente aunque falle la lectura de las fichas."""
        self.check_discrepancy(ages=(1, 1), unread=True)

    def test_vinculo_perdido_tras_acreditacion(self):
        """El control y los dos contactos siguen presentes, pero ya no hay vínculo con el proyecto."""
        self.check_discrepancy(ages=(1, 1), linked=False, code="fund_incomplete",
                               fund_steps=("unlinked", "unchecked", "unchecked"))

    def test_fondo_desaparecido_tras_acreditacion(self):
        """El diagnóstico contó con un control completo que la lectura posterior ya no encuentra."""
        self.check_discrepancy(ages=(1, 1), gone=True, code="fund_unchecked",
                               fund_steps=("unchecked", "unchecked", "unchecked"))

    def test_tarifa_con_vinculo_perdido(self):
        """Una tarifa pendiente no mantiene por contrastados unos topes que ya no se pueden corroborar."""
        from servidor.administracion import fundadores as views

        project = self.create()
        grant = views.start_info(project, self.owner)
        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
        with self.ledger(project, linked=False):
            unlinked = views._linked_fund(project.pk)
        gone = (None, None, int(time.time()))

        def check(page, fund, en, detail, *, active):
            self.assertEqual(self.steps(page), dict(fund=fund, rates="pending", presence="unchecked",
                                                    limits="unchecked", permission="done" if active else "waiting"),
                             detail)
            for key, state in (("fund", fund), ("rates", "pending"), ("limits", "unchecked")):
                self.assertIn(views.REAL_GUIDE[key, state][en], page, detail)
                self.assertNotIn(views.REAL_GUIDE[key, "done"][en], page, detail)
            self.assertIn("<code>rates_unverified</code>", page, detail)
            for wrong in (SECRET, "profiles_offline", ("Acreditado y conectado", "Accredited and connected")[en]):
                self.assertNotIn(wrong, page, detail)
            for name in ("connect_real", "prepare_real", "start_real"):
                self.assertIsNone(self.form(page, name, project), f"{detail} · {name}")

        def check_all(real, fund, link, *, active):
            for en, language in enumerate(("es", "en")):
                client = self.login(self.owner, language)
                token = self.form(self.manage(project, client), "language")["csrfmiddlewaretoken"]
                limits = dict(portal.LIMITS, csrfmiddlewaretoken=token)
                scope = dict(csrfmiddlewaretoken=token, event_id=project.root_id,
                             target_version=f"V{project.root.version}", **portal.ESTIMATES)
                before = self.real_rows(project)
                with (self.ledger(project, ages=(1, 1)),
                      mock.patch.object(views, "start_info", return_value=grant),
                      mock.patch.object(views, "_linked_fund", **link)):
                    detail = f"{language} · {fund} · {active}"
                    for name in ("project", "project_founders"):
                        page = self.html(client.get(self.url(name, project)))
                        check(page, fund, en, f"{detail} · {name}", active=active)
                    with mock.patch.object(real, "presencia", return_value=[]):
                        page = self.html(client.post(self.url("connect_real", project), limits), 409)
                    check(page, fund, en, f"{detail} · POST connect_real", active=active)
                    self.assertEqual(ALERT.findall(page), [views.REAL_REASONS["presence_unchecked"][en]], detail)
                    page = self.html(client.post(self.url("prepare_real", project), scope), 409)
                    check(page, fund, en, f"{detail} · POST prepare_real", active=active)
                    # Con el mismo permiso vigente no hay rechazo que explicar, pero tampoco confirmación.
                    self.assertEqual(ALERT.findall(page), [] if active else [views.RATES_TEXT[en]], detail)
                    revoke = self.form(page, "revoke_real", project)
                    self.assertEqual(revoke is not None, active, detail)
                self.assertEqual(self.real_rows(project), before, detail)
            return client, revoke

        cases = (("unlinked", dict(return_value=unlinked)), ("unchecked", dict(return_value=gone)),
                 ("unchecked", dict(side_effect=ValueError(SECRET))))
        for fund, link in cases:
            with self.requirements(fund="rates_unverified") as real:
                check_all(real, fund, link, active=False)
            with self.requirements():
                confirmation = self.prepare(project)
                self.assertEqual(self.client.post(self.url("start_real", project), confirmation).status_code, 302)
            with self.requirements(fund="rates_unverified") as real:
                client, revoke = check_all(real, fund, link, active=True)
                # Retirar el permiso sigue siendo posible durante la misma pérdida.
                with self.ledger(project, ages=(1, 1)), mock.patch.object(views, "_linked_fund", **link):
                    self.assertEqual(client.post(self.url("revoke_real", project), revoke).status_code, 302)
        self.assertEqual(len(self.rows(project, "real.permit")), len(cases))
        self.assertEqual(len(self.rows(project, "real.revoke")), len(cases))

        def state(link, **changes):
            with self.ledger(project, ages=(1, 1), **changes), mock.patch.object(views, "_linked_fund", **link):
                steps = self.info(project)
            return steps["fund"], steps["rates"], steps["limits"]

        with self.ledger(project, fund=dict(daily_tokens=20001)):
            changed = views._linked_fund(project.pk)
        with self.requirements(fund="rates_unverified"):
            # Un resumen sin fondo tampoco convierte la desaparición en un fondo por preparar.
            self.assertEqual(state(dict(return_value=gone), status="unconfigured"),
                             ("unchecked", "pending", "unchecked"))
            # Si el vínculo se mantiene con otros topes, la diferencia sí está acreditada.
            # El resumen, también posterior al diagnóstico, refleja el mismo cambio.
            self.assertEqual(state(dict(return_value=changed), balance=dict(daily_founder_tokens=20001)),
                             ("done", "pending", "changed"))

    def test_fondo_sin_corroborar(self):
        """Un diagnóstico favorable solo acredita lo que confirma la lectura posterior del vínculo."""
        from servidor.administracion import activacion_real as real, fundadores as views
        from servidor.agentes import catalogo

        project = self.create()

        def state(status="active", balance=None, **link):
            """Control, tarifa, topes, motivo y acciones. El diagnóstico previo siempre ve el control completo."""
            with (self.ledger(project, ages=(1, 1), status=status, balance=balance),
                  mock.patch.object(views, "_linked_fund", **link) as read):
                info = views.real_info(project, self.owner)
            # La presencia y el fondo comparten la misma lectura.
            self.assertEqual(read.call_count, 1)
            steps = {step["key"]: step["state"] for step in info["guide"]}
            return (steps["fund"], steps["rates"], steps["limits"], info["reason"], info["online"], info["ready"])

        def later(**changes):
            with self.ledger(project, ages=(1, 1), **changes):
                return dict(return_value=views._linked_fund(project.pk))

        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
            complete = ("done", "done", "done", "", True, True)
            self.assertEqual(state(**later()), complete)
            # Un resumen sin fondo no convive con el fondo que sí contiene el libro, completo o no.
            for changes, fund, reason in (
                    ({}, "unchecked", "fund_unchecked"),
                    (dict(missing=("daily_tokens",)), "unverified", "fund_incomplete"),
                    (dict(fund=dict(individual={})), "unverified", "fund_incomplete"),
                    (dict(fund=dict(included_micros=0)), "local", "fund_incomplete")):
                self.assertEqual(state("unconfigured", **later(**changes)),
                                 (fund, "unchecked", "unchecked", reason, False, False), changes)
            # Si desaparece el fondo que vio el diagnóstico, no queda nada acreditado, diga lo que diga el resumen.
            for status in ("active", "unconfigured"):
                self.assertEqual(state(status, return_value=(None, None, int(time.time()))),
                                 ("unchecked", "unchecked", "unchecked", "fund_unchecked", False, False), status)
            # Sin ningún fondo en el libro, tampoco durante el diagnóstico, se conserva la acreditación local previa.
            self.assertIsNone(views._linked_fund(project.pk)[0])
            info = views.real_info(project, self.owner)
            self.assertEqual((info["reason"], info["online"], info["ready"]), ("", True, True))
            self.assertEqual({step["key"]: step["state"] for step in info["guide"]},
                             dict(fund="done", rates="done", presence="done", limits="done", permission="pending"))
            for changes, fund in ((dict(linked=False), "unlinked"), (dict(link=dict(period_start=1)), "unverified"),
                                  (dict(link=dict(models={})), "unverified"),
                                  (dict(fund=dict(included_micros=0)), "local")):
                self.assertEqual(state(**later(**changes)),
                                 (fund, "unchecked", "unchecked", "fund_incomplete", False, False), changes)
            self.assertEqual(state(side_effect=ValueError(SECRET)),
                             ("unchecked", "unchecked", "unchecked", "fund_unchecked", False, False))
            # Los topes distintos se pueden corregir, pero no iniciar. Lo mismo con una tarifa no válida.
            changed = later(fund=dict(daily_tokens=20001))
            self.assertEqual(state(balance=dict(daily_founder_tokens=20001), **changed),
                             ("done", "done", "changed", "connection_changed", True, False))
            # Si el resumen conserva el tope anterior, las dos lecturas se contradicen y no hay referencia.
            self.assertEqual(state(**changed),
                             ("unchecked", "unchecked", "changed", "fund_unchecked", False, False))
            link = later()
            with (self.ledger(project, ages=(1, 1)),
                  mock.patch.object(views, "_linked_fund", **link),
                  mock.patch.object(catalogo, "validate_rates", side_effect=ValueError(SECRET))):
                info = views.real_info(project, self.owner)
            steps = {step["key"]: step["state"] for step in info["guide"]}
            self.assertEqual((steps["rates"], steps["permission"], info["reason"], info["ready"]),
                             ("pending", "waiting", "connection_changed", False))
            # Un motivo propio del proyecto no oculta la pérdida del vínculo.
            link = later(linked=False)
            with mock.patch.object(real, "_ronda_disponible", lambda *_: False):
                self.assertEqual(state(**link),
                                 ("unlinked", "unchecked", "unchecked", "round_closed", False, False))

    def check_discrepancy(self, *, code="presence_unchecked", fund_steps=("done", "done", "done"), gone=False,
                          unread=False, **changes):
        """code es el bloqueo de la página. fund_steps son los estados del fondo, la tarifa y los topes.

        gone indica que la lectura posterior al diagnóstico ya no encuentra ningún fondo.
        """
        from servidor.administracion import fundadores as views
        from servidor.agentes import fundadores

        project = self.create()
        grant = views.start_info(project, self.owner)
        with self.ledger(project, **changes):
            public_cards = fundadores.profiles(user=self.owner, project_id=project.pk)
            public_link = (None, None, int(time.time())) if gone else views._linked_fund(project.pk)

        def cards(**_):
            if unread:
                raise ValueError(SECRET)
            return [dict(card) for card in public_cards]

        @contextmanager
        def discrepancia(*, status="active"):
            # Activación aún ve el vínculo y los contactos acreditados. El portal
            # contrasta esa lectura con las fichas y el vínculo posteriores.
            with (self.ledger(project, ages=(1, 1), status=status),
                  mock.patch.object(views, "start_info", return_value=grant),
                  mock.patch.object(views, "_linked_fund", return_value=public_link) as link,
                  mock.patch.object(fundadores, "profiles", side_effect=cards) as profiles):
                yield link, profiles

        def check(page, en, detail, *, active=False, saved=True):
            steps = self.steps(page)
            self.assertEqual(steps["presence"], "unchecked", detail)
            self.assertEqual(steps["permission"], "done" if active else "waiting", detail)
            expected = fund_steps if saved else (*fund_steps[:2], "pending")
            self.assertEqual((steps["fund"], steps["rates"], steps["limits"]), expected, detail)
            for key, state in zip(("fund", "rates", "limits"), expected):
                text = state
                if key == "limits" and not saved:
                    text = "pending_retry" if code == "presence_unchecked" else "pending_deferred"
                self.assertIn(views.REAL_GUIDE[key, text][en], page, detail)
                if state != "done":
                    self.assertNotIn(views.REAL_GUIDE[key, "done"][en], page, detail)
            self.assertIn(f"<code>{code}</code>", page, detail)
            self.assertIn(views.REAL_REASONS[code][en], page, detail)
            self.assertIn(views.REAL_GUIDE["presence", "unchecked"][en], page, detail)
            self.assertEqual(page.count(("Presencia sin comprobar", "Presence not checked")[en]), 2, detail)
            for wrong in ("profiles_offline", 'name="intention_id"', SECRET,
                          ("Acreditado y conectado", "Accredited and connected")[en],
                          ("Sin acreditación vigente", "No current accreditation")[en],
                          ("Requisitos completos", "Requirements met")[en],
                          *(views.REAL_GUIDE["presence", key][en] for key in ("done", "expired", "missing"))):
                self.assertNotIn(wrong, page, detail)
            for action in ("connect_real", "prepare_real", "start_real"):
                self.assertIsNone(self.form(page, action, project), f"{detail} · {action}")

        def check_connection(real, *, saved):
            # El formulario es anterior a la discrepancia. Los valores enviados coinciden con el fondo.
            for en, language in enumerate(("es", "en")):
                detail = f"{language} · POST connect_real · topes guardados={saved}"
                client = self.login(self.owner, language)
                fields = self.form(self.manage(project, client), "connect_real", project)
                self.assertIsNotNone(fields, detail)
                before = self.stored()
                # Aunque el resumen también pierda el fondo, no se admite el canal previo al alta.
                status = "unconfigured" if gone and saved else "active"
                with (discrepancia(status=status) as (link, profiles),
                      mock.patch.object(real, "conectar", wraps=real.conectar) as connect):
                    present = real.presencia(project.pk, user=self.owner)
                    self.assertEqual({item["name"]: item["model"] for item in present}, portal.MODELS, detail)
                    response = client.post(self.url("connect_real", project), dict(fields, **portal.LIMITS))
                connect.assert_not_called()
                self.assertEqual(self.stored(), before, detail)
                link.assert_called_once_with(project.pk)
                profiles.assert_called_once_with(user=self.owner, project_id=project.pk)
                page = self.html(response, 409)
                check(page, en, detail, saved=saved)
                self.assertEqual(ALERT.findall(page), [views.REAL_REASONS[code][en]], detail)

        with self.requirements() as real:
            check_connection(real, saved=False)
            self.assertEqual(self.connect(project).status_code, 302)
            check_connection(real, saved=True)
            for en, language in enumerate(("es", "en")):
                client = self.login(self.owner, language)
                fields = self.form(self.manage(project, client), "prepare_real", project)
                self.assertIsNotNone(fields)
                with discrepancia():
                    self.assertIs(real.estado(project.pk, user=self.owner)["ready"], True)
                    before = self.real_rows(project)
                    for name in ("project", "project_founders"):
                        check(self.html(client.get(self.url(name, project))), en, f"{language} · {name}")
                    self.assertEqual(self.real_rows(project), before)
                    # Si el POST recibió una lista vacía, la lectura contradictoria de la
                    # página tampoco permite anunciar una desconexión en la alerta.
                    limits = dict(portal.LIMITS, csrfmiddlewaretoken=fields["csrfmiddlewaretoken"])
                    stored = self.stored()
                    with mock.patch.object(real, "presencia", return_value=[]):
                        page = self.html(client.post(self.url("connect_real", project), limits), 409)
                    check(page, en, f"{language} · POST connect_real")
                    self.assertEqual(ALERT.findall(page), [views.REAL_REASONS["presence_unchecked"][en]])
                    self.assertEqual(self.real_rows(project), before)
                    self.assertEqual(self.stored(), stored)
                    response = client.post(self.url("prepare_real", project), dict(fields, **portal.ESTIMATES))
                    page = self.html(response, 409)
                    check(page, en, f"{language} · POST prepare_real")
                    self.assertEqual(ALERT.findall(page), [views.REAL_REASONS[code][en]])
                    self.assertIsNone(response.context["real_confirm"])
                    # El rechazo no guarda ninguna intención.
                    self.assertEqual(self.stored(), stored)
                    self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])

            # Con lecturas coherentes se puede volver a preparar. Una discrepancia posterior
            # no retira el permiso ni impide que el titular lo revoque.
            confirmation = self.prepare(project)
            self.assertEqual(self.client.post(self.url("start_real", project), confirmation).status_code, 302)
            with discrepancia():
                for en, language in enumerate(("es", "en")):
                    client = self.login(self.owner, language)
                    page = self.manage(project, client)
                    check(page, en, language, active=True)
                    revoke = self.form(page, "revoke_real", project)
                    self.assertIsNotNone(revoke)
                self.assertEqual(client.post(self.url("revoke_real", project), revoke).status_code, 302)
            self.assertEqual([row.kind for row in self.real_rows(project)],
                             ["real.config", "real.intent", "real.permit", "real.revoke"])
            self.assertEqual(self.rows(project, "execution.start"), [])

    def test_libro_ilegible(self):
        """Las dos páginas se muestran completas si fallan el resumen o los perfiles del libro.

        real_info y _linked_fund no se sustituyen. El fallo se inyecta en las consultas públicas del libro.
        """
        from servidor.administracion import fundadores as views
        from servidor.agentes import fundadores

        project = self.create()
        actions = ("start_research", "connect_real", "prepare_real", "start_real")
        balance = self.resumen(available_tokens=1)

        def check(*, failed, error, code=""):
            broken = dict(side_effect=error(SECRET))
            changes = dict(summary=broken if "summary" in failed else dict(return_value=balance),
                           profiles=broken if "profiles" in failed else dict(wraps=fundadores.profiles))
            with (mock.patch.object(fundadores, "summary", **changes["summary"]),
                  mock.patch.object(fundadores, "profiles", **changes["profiles"])):
                for en, language in enumerate(("es", "en")):
                    client = self.login(self.owner, language)
                    for name in ("project", "project_founders"):
                        detail = f"{language} · {name} · {failed} · {error.__name__}"
                        page = self.html(client.get(self.url(name, project)))
                        self.assertEqual(page.count('data-lectura="fallida"'), 1, detail)
                        self.assertIn(("No se pudo leer el registro de consumo", "Could not read the usage ledger")[en],
                                      page, detail)
                        self.assertNotIn(SECRET, page, detail)
                        steps = self.steps(page)
                        for form in (*actions, "project_founders"):
                            self.assertIsNone(self.form(page, form, project), f"{detail} · {form}")
                        if "summary" in failed:
                            self.assertEqual((steps["fund"], steps["permission"]), ("unchecked", "waiting"), detail)
                            self.assertIn(views.REAL_GUIDE["fund", "unchecked"][en], page, detail)
                            # No se pide preparar otro fondo cuando no se pudo leer el actual.
                            self.assertEqual(SHEET.findall(page) + CONNECTION.findall(page), [], detail)
                        if code:
                            self.assertIn(f"<code>{code}</code>", page, detail)
                    # page es la de gestión. Lo que no se leyó no se presenta como saldo ni como desconexión.
                    if "summary" in failed:
                        self.assertIn(("Control sin comprobar", "Configuration not checked")[en], page)
                        self.assertNotIn(("Límites individuales por definir", "Individual limits pending")[en], page)
                    if "profiles" in failed:
                        self.assertIn(("Conexiones sin comprobar", "Connections not checked")[en], page)
                        self.assertNotIn("0 / 5", page)

        with self.requirements(present=False):
            for error in (ValueError, KeyError):
                for failed in (("summary",), ("profiles",), ("summary", "profiles")):
                    check(failed=failed, error=error)
        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
            fields = dict(self.form(self.manage(project), "prepare_real", project), **portal.ESTIMATES)
            # Aunque el resto del modo real esté completo, un fondo ilegible bloquea las acciones.
            check(failed=("summary",), error=ValueError, code="fund_unchecked")
            before = self.stored()
            for failed, code in (("summary", "fund_unchecked"), ("profiles", "presence_unchecked")):
                with mock.patch.object(fundadores, failed, side_effect=ValueError(SECRET)):
                    page = self.html(self.client.post(self.url("prepare_real", project), fields), 409)
                self.assertEqual(ALERT.findall(page), [views.REAL_REASONS[code][0]], failed)
                self.assertIsNone(self.form(page, "start_real", project))
                self.assertNotIn(SECRET, page)
                self.assertEqual(self.stored(), before, failed)
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])
        self.assertEqual(self.rows(project, "execution.start"), [])

    def test_perfiles_ilegibles_con_presencia(self):
        """Un fallo exclusivo de las fichas bloquea también la confirmación de una intención."""
        from servidor.administracion import fundadores as views
        from servidor.administracion.fundadores import REAL_GUIDE, REAL_REASONS
        from servidor.agentes import fundadores

        project = self.create()
        grant = views.start_info(project, self.owner)

        def check(page, en, detail):
            self.assertIn('data-lectura="fallida"', page, detail)
            self.assertEqual(self.steps(page), dict(fund="done", rates="done", presence="unchecked",
                                                    limits="done", permission="waiting"), detail)
            self.assertIn("<code>presence_unchecked</code>", page, detail)
            self.assertIn(REAL_REASONS["presence_unchecked"][en], page, detail)
            self.assertEqual(page.count(("Presencia sin comprobar", "Presence not checked")[en]), 2, detail)
            for wrong in (SECRET, "profiles_offline", REAL_REASONS["profiles_offline"][en],
                          REAL_GUIDE["permission", "pending"][en], 'name="intention_id"',
                          ("Acreditado y conectado", "Accredited and connected")[en],
                          ("Requisitos completos", "Requirements met")[en]):
                self.assertNotIn(wrong, page, detail)
            for name in ("start_research", "connect_real", "prepare_real", "start_real"):
                self.assertIsNone(self.form(page, name, project), f"{detail} · {name}")

        with self.requirements() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            for en, language in enumerate(("es", "en")):
                client = self.login(self.owner, language)
                fields = self.form(self.manage(project, client), "prepare_real", project)
                self.assertIsNotNone(fields)
                # El resumen y el libro contienen el mismo fondo. Solo fallan las fichas.
                with (self.ledger(project, ages=(1, 1), balance=dict(available_tokens=1)),
                      mock.patch.object(views, "start_info", return_value=grant),
                      mock.patch.object(fundadores, "profiles", side_effect=ValueError(SECRET))):
                    self.assertIs(real.estado(project.pk, user=self.owner)["ready"], True)
                    before = self.real_rows(project)
                    for name in ("project", "project_founders"):
                        check(self.html(client.get(self.url(name, project))), en, f"{language} · {name}")
                    self.assertEqual(self.real_rows(project), before)
                    response = client.post(self.url("prepare_real", project), dict(fields, **portal.ESTIMATES))
                    check(self.html(response, 409), en, f"{language} · POST prepare_real")
                    self.assertIsNone(response.context["real_confirm"])
                    self.assertEqual(self.real_rows(project), before)
                self.assertIsNotNone(self.form(self.manage(project, client), "prepare_real", project))
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])
        self.assertEqual(self.rows(project, "execution.start"), [])

    def test_validacion_de_fichas(self):
        """Admitir el catálogo sin configurar y las fichas vinculadas. Conservar el primer fallo."""
        from servidor.administracion import fundadores as views
        from servidor.agentes import catalogo, fundadores

        project = self.create()
        initial = views._profiles_reader(project, self.owner)()
        self.assertEqual({card["name"] for card in initial}, catalogo.FOUNDERS)
        self.assertTrue(all(card["agent_id"] == "" and not card["online"] for card in initial))
        with self.ledger(project, ages=(1, 1)):
            cards = fundadores.profiles(user=self.owner, project_id=project.pk)
            atlas, nara = cards
            self.assertEqual(views._profiles_reader(project, self.owner)(), cards)
            invalid = (
                None, {}, tuple(cards), [], [atlas], [None, nara], [*cards, dict(atlas, online=False)],
                *([dict(atlas, **change), nara] for change in (
                    dict(name=[]), dict(name=SECRET), dict(model=None), dict(model=" "),
                    dict(agent_id=None), dict(agent_id=SECRET), dict(agent_id=""), dict(agent_id=nara["agent_id"]),
                    dict(online=1), dict(online="false"), dict(last_seen=None), dict(last_seen=SECRET),
                    dict(limit=True), dict(limit=-1))))
            for broken in invalid:
                with mock.patch.object(fundadores, "profiles", side_effect=[broken, cards]) as read:
                    reader = views._profiles_reader(project, self.owner)
                    self.assertIsNone(reader(), broken)
                    self.assertIsNone(reader(), broken)
                    read.assert_called_once_with(user=self.owner, project_id=project.pk)
            with mock.patch.object(fundadores, "profiles", side_effect=views.NotAuthorized(SECRET)):
                with self.assertRaises(views.NotAuthorized):
                    views._profiles_reader(project, self.owner)()

    def test_fichas_incompletas(self):
        """La presencia acreditada no compensa una ficha pública incompleta en GET ni en POST."""
        from servidor.administracion import fundadores as views
        from servidor.agentes import fundadores

        project = self.create()
        grant = views.start_info(project, self.owner)
        with self.requirements() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            for en, language in enumerate(("es", "en")):
                client = self.login(self.owner, language)
                page = self.manage(project, client)
                requests = (("project", None), ("project_founders", None),
                            ("connect_real", dict(self.form(page, "connect_real", project), **portal.LIMITS)),
                            ("prepare_real", dict(self.form(page, "prepare_real", project), **portal.ESTIMATES)))
                before = self.stored()
                with (self.ledger(project, ages=(1, 1), balance=dict(available_tokens=1)),
                      mock.patch.object(views, "start_info", return_value=grant),
                      mock.patch.object(real, "conectar", wraps=real.conectar) as connect,
                      mock.patch.object(real, "preparar_inicio", wraps=real.preparar_inicio) as prepare):
                    cards = fundadores.profiles(user=self.owner, project_id=project.pk)
                    for field in ("name", "model", "agent_id", "last_seen", "online"):
                        broken = [dict(card) for card in cards]
                        del broken[1][field]
                        for name, data in requests:
                            detail = f"{language} · {name} · sin {field}"
                            path = self.url(name, project)
                            with mock.patch.object(fundadores, "profiles", side_effect=[broken, cards]) as read:
                                response = client.post(path, data) if data else client.get(path)
                            read.assert_called_once_with(user=self.owner, project_id=project.pk)
                            page = self.html(response, 409 if data else 200)
                            self.assertIn('data-lectura="fallida"', page, detail)
                            self.assertEqual(self.steps(page)["presence"], "unchecked", detail)
                            self.assertIn("<code>presence_unchecked</code>", page, detail)
                            self.assertEqual(page.count(("Presencia sin comprobar", "Presence not checked")[en]),
                                             2, detail)
                            self.assertNotIn("profiles_offline", page, detail)
                            if data:
                                self.assertEqual(ALERT.findall(page), [views.REAL_REASONS["presence_unchecked"][en]],
                                                 detail)
                            for action in ("start_research", "connect_real", "prepare_real", "start_real"):
                                self.assertIsNone(self.form(page, action, project), detail)
                    connect.assert_not_called()
                    prepare.assert_not_called()
                self.assertEqual(self.stored(), before, language)
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])

    def comprobar_ficha_rechazada(self, project, real, **change):
        """Solo cambia una ficha pública. Activación sigue acreditando a los dos."""
        from servidor.administracion import fundadores as views
        from servidor.agentes import fundadores

        cards = fundadores.profiles(user=self.owner, project_id=project.pk)
        broken = [dict(cards[0], **change), cards[1]]
        self.assertIs(real.estado(project.pk, user=self.owner)["ready"], True)
        for en, language in enumerate(("es", "en")):
            client = self.login(self.owner, language)
            valid = self.manage(project, client)
            self.assertIsNotNone(self.form(valid, "start_research", project))
            self.assertIn(("2 / 5 conectados", "2 / 5 connected")[en], valid)
            requests = (("project", None), ("project_founders", None),
                        ("connect_real", dict(self.form(valid, "connect_real", project), **portal.LIMITS)),
                        ("prepare_real", dict(self.form(valid, "prepare_real", project), **portal.ESTIMATES)))
            before = self.stored()
            with (mock.patch.object(real, "conectar", wraps=real.conectar) as connect,
                  mock.patch.object(real, "preparar_inicio", wraps=real.preparar_inicio) as prepare):
                for name, data in requests:
                    detail = f"{language} · {name} · {change}"
                    path = self.url(name, project)
                    with mock.patch.object(fundadores, "profiles", side_effect=[broken, cards]) as read:
                        response = client.post(path, data) if data else client.get(path)
                    read.assert_called_once_with(user=self.owner, project_id=project.pk)
                    page = self.html(response, 409 if data else 200)
                    self.assertIn('data-lectura="fallida"', page, detail)
                    self.assertEqual(self.steps(page)["presence"], "unchecked", detail)
                    self.assertEqual(page.count(("Presencia sin comprobar", "Presence not checked")[en]), 2, detail)
                    for wrong in (SECRET, MARKER, ("Acreditado y conectado", "Accredited and connected")[en],
                                  ("2 / 5 conectados", "2 / 5 connected")[en]):
                        self.assertNotIn(wrong, page, detail)
                    if name != "project":
                        self.assertIn(("Conexiones sin comprobar", "Connections not checked")[en], page, detail)
                        self.assertIsNone(response.context["profiles"], detail)
                        self.assertEqual(response.context["online"], 0, detail)
                    for action in ("start_research", "connect_real", "prepare_real", "start_real"):
                        self.assertIsNone(self.form(page, action, project), detail)
                    if data:
                        self.assertEqual(ALERT.findall(page), [views.REAL_REASONS["presence_unchecked"][en]], detail)
                    self.assertEqual(self.stored(), before, detail)
                connect.assert_not_called()
                prepare.assert_not_called()

    def test_modelo_privado_en_ficha(self):
        """Ni el texto libre ni un identificador verosímil acreditan un modelo público."""
        from servidor.administracion import fundadores as views

        project = self.create()
        grant = views.start_info(project, self.owner)
        with self.requirements() as real, mock.patch.object(views, "start_info", return_value=grant):
            self.assertEqual(self.connect(project).status_code, 302)
            with self.ledger(project, ages=(1, 1), balance=dict(available_tokens=1)):
                for model in (SECRET, MARKER):
                    self.comprobar_ficha_rechazada(project, real, model=model)
            # La lista de activación también aparece en P1, por separado de las fichas del ensayo.
            with mock.patch.object(real, "_modo_perfiles", return_value=dict(portal.MODELS, Atlas=MARKER)):
                for language in ("es", "en"):
                    client = self.login(self.owner, language)
                    for name in ("project", "project_founders"):
                        page = self.html(client.get(self.url(name, project)))
                        self.assertNotIn(MARKER, page)
                        self.assertIn(portal.MODELS["Nara"], page)
                        self.assertIsNone(self.form(page, "connect_real", project))
                        self.assertIsNone(self.form(page, "prepare_real", project))
            # Un contacto histórico solo permite detectar el cambio. No se publica el modelo antiguo.
            with self.ledger(project, ages=(3600, 3600), cards={"Atlas": {"model": SECRET}}):
                for language, label in (("es", "Modelo sin identificar"), ("en", "Unrecognized model")):
                    page = self.manage(project, self.login(self.owner, language))
                    self.assertNotIn(SECRET, page)
                    self.assertIn(label, page)
                    self.assertEqual(self.steps(page)["presence"], "changed")

    def test_contacto_caducado_en_linea(self):
        """En el último segundo se ofrece el ensayo. Un segundo después online=True es incoherente."""
        from kit import cliente
        from servidor.administracion import fundadores as views

        project = self.create()
        grant = views.start_info(project, self.owner)
        silence = int(cliente.MAX_SILENCE.total_seconds())
        with self.requirements() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            with (self.ledger(project, ages=(silence, silence), balance=dict(available_tokens=1)),
                  mock.patch.object(views, "start_info", return_value=grant),
                  mock.patch.object(real, "_now", lambda value: self.now if value is None else value)):
                expired = datetime.fromtimestamp(self.now - silence - 1, UTC).isoformat()
                self.comprobar_ficha_rechazada(project, real, last_seen=expired)

    def test_contacto_futuro(self):
        """Un segundo en el futuro cabe en el periodo y en el TTL, pero no acredita presencia."""
        from kit import cliente
        from servidor.administracion import fundadores as views

        project = self.create()
        grant = views.start_info(project, self.owner)
        silence = int(cliente.MAX_SILENCE.total_seconds())
        with self.requirements() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            with (self.ledger(project, ages=(0, silence), balance=dict(available_tokens=1)),
                  mock.patch.object(views, "start_info", return_value=grant),
                  mock.patch.object(real, "_now", lambda value: self.now if value is None else value)):
                future = datetime.fromtimestamp(self.now + 1, UTC).isoformat()
                self.comprobar_ficha_rechazada(project, real, last_seen=future)
                self.comprobar_ficha_rechazada(project, real, last_seen=future, online=False)

                # Los dos extremos son inclusivos. Si el libro se leyó antes del contacto,
                # las mismas fichas válidas en el reloj del portal ya no bastan.
                both = [dict(name=name, model=model, online=True) for name, model in portal.MODELS.items()]
                cards = views._profiles_reader(project, self.owner)
                config, binding, now = views._linked_fund(project.pk)
                self.assertEqual(views._real_presence(project, self.owner, both, cards), "done")
                self.assertEqual(views._real_presence(project, self.owner, both, cards,
                                                      lambda: (config, binding, now - 1)), "unchecked")

    def test_errores_de_estructura(self):
        """Un formulario mal construido no se atribuye a unas previsiones o unos topes correctos."""
        from django.core.files.uploadedfile import SimpleUploadedFile
        from servidor.administracion.fundadores import REAL_REASONS

        project = self.create()
        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
            for en, language in enumerate(("es", "en")):
                self.client = self.login(self.owner, language)
                page = self.manage(project)
                limits = dict(self.form(page, "connect_real", project), **portal.LIMITS)
                fields = dict(self.form(page, "prepare_real", project), **portal.ESTIMATES)
                confirmation = self.prepare(project)

                def check(name, data, code):
                    page = self.html(self.client.post(self.url(name, project), data), 400)
                    detail = f"{language} · {name} · {code} · {data}"
                    self.assertEqual(ALERT.findall(page), [REAL_REASONS[code][en]], detail)
                    self.assertIsNone(self.form(page, "start_real", project), detail)

                def malformed(name, data, field):
                    for change in (dict(extra="1"), {field: [data[field]] * 2},
                                   dict(adjunto=SimpleUploadedFile("ficticio.txt", b"ficticio"))):
                        check(name, dict(data, **change), "request")
                    check(name, {key: value for key, value in data.items() if key != field}, "request")

                for name, data in (("prepare_real", fields), ("start_real", confirmation)):
                    malformed(name, data, "real_tokens")
                    for children in ("0", "2", "", ["1", "1"]):
                        check(name, dict(data, real_children=children), "request")
                    for field in portal.ESTIMATES:
                        for wrong in ("0", "-1", "1.5", ""):
                            check(name, dict(data, **{field: wrong}), "estimates")
                malformed("connect_real", limits, "real_limit_Nara")
                check("connect_real", dict(limits, real_daily_tokens=["1", "1"]), "request")
                check("connect_real", dict(limits, real_limit_Atlas="0"), "limits")
        # Ningún rechazo guarda topes, prepara otro inicio ni concede un permiso.
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config", "real.intent"])

    def test_ficha_accesible(self):
        """Con el fondo preparado, la ficha sigue visible para reconectar o revisar la tarifa.

        El diagnóstico se lee con el libro ficticio. Después las dos páginas muestran ese resultado.
        """
        from django.utils import translation
        from servidor.administracion import fundadores as views

        project = self.create()
        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
        languages = (("es", "Ficha del control para reconectar o revisar tarifas",
                      "usa los mismos valores del control vigente", "La ficha del primer paso"),
                     ("en", "Configuration details for reconnecting or reviewing rates",
                      "use the same values as the current configuration", "The configuration details from the first step"))
        for code, age, rates, presence in (("", 3600, "done", "expired"),
                                           ("", None, "done", "missing"),
                                           ("rates_unverified", 1, "pending", "done"),
                                           ("rates_unverified", 3600, "pending", "expired"),
                                           ("", 1, "done", "done")):
            for language, title, reuse, reference in languages:
                client = self.login(self.owner, language)
                with self.requirements(fund=code):
                    with self.ledger(project, ages=(age, age)), translation.override(language):
                        info = views.real_info(project, self.owner)
                    with mock.patch.object(views, "real_info", lambda *_, info=info: info):
                        pages = [self.html(client.get(self.url(name, project)))
                                 for name in ("project", "project_founders")]
                for page in pages:
                    detail = f"{language} · {code!r} · {age}"
                    steps = self.steps(page)
                    self.assertEqual((steps["fund"], steps["rates"], steps["presence"]),
                                     ("done", rates, presence), detail)
                    sheets = SHEET.findall(page)
                    if (rates, presence) == ("done", "done"):
                        self.assertEqual(sheets, [], detail)
                        continue
                    self.assertEqual(len(sheets), 1, detail)
                    self.assertNotIn("included_micros", sheets[0], detail)
                    limit = "Internal spending limit" if language == "en" else "Tope interno de gasto"
                    for text in (title, reuse, limit, *(f"<code>{field}</code>" for field in FIELDS)):
                        self.assertIn(text, sheets[0], detail)
                    # La guía de conexión solo remite a una ficha que está en la misma página.
                    connections = CONNECTION.findall(page)
                    self.assertEqual(len(connections), int(presence != "done"), detail)
                    for guide in connections:
                        self.assertIn(reference, guide, detail)

    def test_fondo_ausente_con_presencia(self):
        """La presencia previa al control no oculta la llamada que lo prepara."""
        project = self.create()

        def check(presence, place):
            for language in ("es", "en"):
                client = self.login(self.owner, language)
                for name in ("project", "project_founders"):
                    page = self.html(client.get(self.url(name, project)))
                    detail = f"{language} · {name} · {presence}"
                    steps = self.steps(page)
                    self.assertEqual((steps["fund"], steps["presence"]), ("absent", presence), detail)
                    if presence == "done":
                        label = "Acreditado y conectado" if language == "es" else "Accredited and connected"
                        self.assertEqual(page.count(label), 2, detail)
                        self.assertNotIn("<code>presence_unchecked</code>", page, detail)
                        if name == "project_founders":
                            self.assertIsNotNone(self.form(page, "connect_real", project), detail)
                    self.assertEqual(len(SHEET.findall(page)), 1, detail)
                    connections = CONNECTION.findall(page)
                    self.assertEqual(len(connections), 1, detail)
                    self.assertIn(CONNECT_CALL, connections[0], detail)
                    self.assertIn(("Esta llamada prepara primero el control" if language == "es" else
                                   "This call prepares the configuration first"), connections[0], detail)
                    # La llamada acompaña al paso pendiente, no a uno completado.
                    before = page[:page.index('id="real-conexion-privada"')]
                    self.assertEqual(STEP.findall(before)[-1][0], place, detail)

        with self.requirements(present=False):
            check("missing", "presence")
        with self.requirements():
            check("done", "fund")
            self.assertEqual(self.connect(project).status_code, 302)
        # También con los topes ya guardados.
        with self.requirements(fund="fund_not_configured"):
            check("done", "fund")

    def test_reconexion_con_permiso(self):
        """Con el permiso vigente, la guía no remite al formulario de topes, que está oculto."""
        from django.utils import translation
        from servidor.administracion import fundadores as views

        project = self.create()
        save = {"es": ("Guárdalos con Conectar a Atlas y Nara", "Después guarda los mismos valores"),
                "en": ("Save them with Connect Atlas and Nara", "Then save the same values")}

        def check(age, saving, texts, *, active, fund=""):
            for language, text in zip(("es", "en"), texts):
                client = self.login(self.owner, language)
                with self.requirements(fund=fund):
                    with self.ledger(project, ages=(age, age)), translation.override(language):
                        info = views.real_info(project, self.owner)
                    self.assertIs(info["active"], active)
                    with mock.patch.object(views, "real_info", lambda *_, info=info: info):
                        pages = {name: self.html(client.get(self.url(name, project)))
                                 for name in ("project", "project_founders")}
                for name, page in pages.items():
                    detail = f"{language} · {name} · {age} · {saving}"
                    steps = self.steps(page)
                    self.assertEqual(steps["presence"], "missing" if age is None else "expired", detail)
                    self.assertEqual(steps["limits"], "unchecked" if fund else "done", detail)
                    self.assertEqual(steps["permission"], "done" if active else "waiting", detail)
                    connections = CONNECTION.findall(page)
                    self.assertEqual(len(connections), 1, detail)
                    for expected in (f'data-topes="{saving}"', text, CONNECT_CALL, "<code>--comprobar</code>"):
                        self.assertIn(expected, connections[0], detail)
                    for wrong in save[language]:
                        self.assertNotIn(wrong, page, detail)
                    self.assertIsNone(self.form(page, "connect_real", project), detail)
                revoke = self.form(pages["project_founders"], "revoke_real", project)
                self.assertEqual(revoke is not None, active)

        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
            confirmation = self.prepare(project)
            self.assertEqual(self.client.post(self.url("start_real", project), confirmation).status_code, 302)
        for age in (3600, None):
            check(age, "keep", ("No hace falta guardarlos ni autorizar de nuevo",
                                "You do not need to save or authorize again"), active=True)
            # Sin un fondo aceptado los topes no están contrastados. Cambiarlos exige revocar antes.
            check(age, "revoke", ("Si no coinciden, revoca el permiso real",
                                  "If they do not match, revoke the real permission"),
                  active=True, fund="fund_not_configured")
        with self.requirements():
            fields = self.form(self.manage(project), "revoke_real", project)
            self.assertEqual(self.client.post(self.url("revoke_real", project), fields).status_code, 302)
        check(3600, "saved", ("No hace falta guardarlos de nuevo salvo que cambie el control",
                              "You do not need to save them again unless the configuration changes"), active=False)
        self.assertEqual(len(self.rows(project, "real.config")), 1)
        self.assertEqual(len(self.rows(project, "real.permit")), 1)

    def test_presencia_fronteras(self):
        from kit import cliente
        from servidor.administracion import fundadores as views

        project = self.create()
        offline = [dict(name=name, online=False) for name in portal.MODELS]
        silence = int(cliente.MAX_SILENCE.total_seconds())
        with self.requirements():
            for ages, period, expected in (
                    # El segundo límite del kit aún cuenta como conexión. Basta una ficha en línea
                    # para contradecir la lista vacía. Deben caducar los dos perfiles.
                    ((silence, silence), (86400, 86400), "unchecked"),
                    ((silence, silence + 1), (86400, 86400), "unchecked"),
                    ((silence + 1, silence), (86400, 86400), "unchecked"),
                    ((silence, None), (86400, 86400), "unchecked"),
                    ((silence + 1, silence + 1), (86400, 86400), "expired"),
                    # El inicio del periodo es inclusivo.
                    ((3600, 3600), (3600, 86400), "expired"),
                    ((3600, 3601), (3600, 86400), "missing"),
                    # El fin es exclusivo. Un fondo vencido o futuro no acredita caducidad.
                    ((3600, 3600), (86400, 1), "expired"),
                    ((3600, 3600), (86400, 0), "missing"),
                    ((3600, 3600), (86400, -1800), "missing"),
                    ((3600, 3600), (86400, -7200), "missing"),
                    ((3600, 3600), (-1, 86400), "missing"),
                    # Contactos posteriores al cierre.
                    ((-10, -10), (86400, 5), "missing")):
                with self.ledger(project, ages=ages, period=period):
                    self.assertEqual(views._real_presence(project, self.owner, offline), expected,
                                     f"contactos {ages} · periodo {period}")

    def test_rechazos_sucesivos(self):
        """El primer rechazo de estado se conserva aunque la segunda lectura sea favorable."""
        from servidor.administracion import activacion_real as real

        project = self.create()
        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)

            def state(*codes):
                answers = [dict(ready=not code, reason=code) for code in codes]
                with (self.ledger(project, ages=(1, 1)),
                      mock.patch.object(real, "_comprobar_fondo", side_effect=answers) as check):
                    steps = self.info(project)
                self.assertEqual(check.call_count, len(codes))
                return steps["fund"], steps["rates"], steps["limits"]

            for code in ("token_limit", "session_limit", "codigo_ficticio_desconocido", SECRET, *UNKNOWN_RATES):
                self.assertEqual(state(code, ""), ("unverified", "unchecked", "done"))
            self.assertEqual(state("rates_unverified", ""), ("done", "pending", "done"))
            self.assertEqual(state("fund_not_configured", ""), ("blocked", "unchecked", "unchecked"))
            # Dos rechazos distintos se conservan a la vez, en cualquier orden.
            for codes in (("rates_unverified", "token_limit"), ("token_limit", "rates_unverified")):
                self.assertEqual(state(*codes), ("unverified", "pending", "done"))
            # Una pausa no es un rechazo del control de gasto.
            with mock.patch.object(real, "project_state", lambda *_, **__: "paused"):
                self.assertEqual(state(""), ("done", "done", "done"))

    def test_origen_del_rechazo(self):
        """Un código propio del proyecto emitido por el control de gasto no acredita el control."""
        from servidor.administracion import activacion_real as real, fundadores as views

        project = self.create()
        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)

            def state(*codes, available=True):
                answers = [dict(ready=not code, reason=code) for code in codes]
                with (self.ledger(project, ages=(1, 1)),
                      mock.patch.object(real, "_ronda_disponible", lambda *_: available),
                      mock.patch.object(real, "_comprobar_fondo", side_effect=answers) as check):
                    info = views.real_info(project, self.owner)
                self.assertEqual(check.call_count, len(codes))
                self.assertIs(info["ready"], False)
                steps = {step["key"]: step["state"] for step in info["guide"]}
                return info["reason"], steps["fund"], steps["rates"], steps["limits"]

            # Ronda cerrada de verdad, con el control de gasto y el vínculo favorables.
            self.assertEqual(state("", "", available=False), ("round_closed", "done", "done", "done"))
            # Con la ronda también cerrada, el rechazo del control de gasto se conserva, incluso
            # si la segunda lectura es favorable.
            for second in ("round_closed", ""):
                self.assertEqual(state("round_closed", second, available=False),
                                 ("round_closed", "unverified", "unchecked", "done"), repr(second))
            # Un rechazo que solo aparece en la segunda lectura tampoco se pierde.
            self.assertEqual(state("", "token_limit", available=False),
                             ("round_closed", "unverified", "unchecked", "done"))
            # Con la causa propia descartada, el código procede del control de gasto.
            for code in sorted(views.PRIOR_REASONS):
                expected = (("connection_changed", "unverified", "unchecked", "unchecked")
                            if code == "connection_changed" else
                            ("budget_blocked", "unverified", "unchecked", "done"))
                for second in (code, ""):
                    self.assertEqual(state(code, second), expected, f"{code} · {second!r}")
        with self.requirements(fund="round_closed"):
            for language, text in (("es", "La ronda de P1 no está abierta"), ("en", "The P1 round is not open")):
                client = self.login(self.owner, language)
                for name in ("project", "project_founders"):
                    page = self.html(client.get(self.url(name, project)))
                    steps = self.steps(page)
                    self.assertNotEqual(steps["fund"], "done")
                    self.assertNotEqual(steps["rates"], "done")
                    self.assertIn("<code>budget_blocked</code>", page)
                    self.assertNotIn(text, page)

    def test_rechazo_en_post(self):
        """La alerta de preparar e iniciar coincide con el diagnóstico de la misma página."""
        from servidor.administracion.fundadores import REAL_REASONS

        project = self.create()
        for en, language in enumerate(("es", "en")):
            self.client = self.login(self.owner, language)
            with self.requirements():
                self.assertEqual(self.connect(project).status_code, 302)
                fields = dict(self.form(self.manage(project), "prepare_real", project), **portal.ESTIMATES)
                confirmation = self.prepare(project)
            for changes, code in ((dict(fund="round_closed"), "budget_blocked"),
                                  (dict(available=False), "round_closed"),
                                  (dict(fund="round_closed", available=False), "round_closed"),
                                  (dict(fund="profiles_offline"), "budget_blocked")):
                with self.requirements(**changes):
                    for name, data in (("prepare_real", fields), ("start_real", confirmation)):
                        page = self.html(self.client.post(self.url(name, project), data), 409)
                        self.assertEqual(ALERT.findall(page), [REAL_REASONS[code][en]], f"{name} · {changes}")
                        self.assertIn(f"<code>{code}</code>", page)
                        self.assertIsNone(self.form(page, "start_real", project))
        self.assertEqual(self.rows(project, "real.permit"), [])

    def test_vigencia_con_fallo(self):
        """Un fallo del control de gasto bloquea el inicio sin dar por perdidos el permiso ni la presencia."""
        from servidor.administracion import activacion_real as real
        from servidor.administracion.fundadores import REAL_GUIDE

        project = self.create()
        tags = dict(done=("Permiso real vigente", "Real permission in force"),
                    unchecked=("Permiso real sin comprobar", "Real permission not checked"),
                    inactive=("Permiso real sin vigencia", "Real permission not in force"))
        renew = (("El permiso guardado no tiene vigencia", "Falta tu permiso",
                  "confirmar Autorizar investigación real"),
                 ("The saved permission is not in force", "Your permission is missing",
                  "confirming Authorize real research"))
        # Con el permiso vigente y los topes sin contrastar, la guía sí lo menciona como paso condicional.
        prepare = ("prepara un inicio nuevo", "prepare a new start")

        def check(permission, presence="done"):
            for en, language in enumerate(("es", "en")):
                client = self.login(self.owner, language)
                for name in ("project", "project_founders"):
                    page = self.html(client.get(self.url(name, project)))
                    detail = f"{language} · {name} · {permission} · {presence}"
                    steps = self.steps(page)
                    self.assertEqual((steps["permission"], steps["presence"]), (permission, presence), detail)
                    # La página no pide reconectar unos perfiles presentes o sin comprobar.
                    for state in ("done", "unchecked", "missing", "partial", "expired"):
                        (self.assertIn if state == presence else self.assertNotIn)(
                            REAL_GUIDE["presence", state][en], page, detail)
                    online = ("Acreditado y conectado", "Accredited and connected")[en]
                    self.assertEqual(page.count(online), 2 if presence == "done" else 0, detail)
                    before = page[:page.index('id="real-conexion-privada"')]
                    self.assertEqual(STEP.findall(before)[-1][0], "fund", detail)
                    self.assertIn("<code>requirement_missing</code>", page, detail)
                    self.assertNotIn(SECRET, page, detail)
                    for state, texts in tags.items():
                        (self.assertIn if state == permission else self.assertNotIn)(texts[en], page, detail)
                    if permission != "waiting":
                        for text in renew[en]:
                            self.assertNotIn(text, page, detail)
                    if permission == "unchecked":
                        self.assertNotIn(prepare[en], page, detail)
                    for form in ("connect_real", "prepare_real", "start_real"):
                        self.assertIsNone(self.form(page, form, project), detail)
                    if name == "project_founders":
                        self.assertEqual(self.form(page, "revoke_real", project) is not None,
                                         permission != "waiting", detail)

        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
            confirmation = self.prepare(project)
            self.assertEqual(self.client.post(self.url("start_real", project), confirmation).status_code, 302)
            for error in (PermissionError, ValueError):
                with mock.patch.object(real, "_comprobar_fondo", side_effect=error(SECRET)):
                    # La vigencia se comprueba sin el control de gasto.
                    check("done")
                    # Si tampoco se puede leer, queda sin comprobar.
                    with mock.patch.object(real, "_vigente", side_effect=error(SECRET)):
                        check("unchecked")
                    # Si falla la lectura de la presencia, no se afirma que falte conectar.
                    with mock.patch.object(real, "_presentes", side_effect=error(SECRET)):
                        check("done", "unchecked")
            self.assertEqual(len(self.rows(project, "real.permit")), 1)
            # La revocación sigue disponible durante el fallo.
            with (mock.patch.object(real, "_comprobar_fondo", side_effect=ValueError(SECRET)),
                  mock.patch.object(real, "_vigente", side_effect=ValueError(SECRET))):
                fields = self.form(self.manage(project), "revoke_real", project)
                self.assertEqual(self.client.post(self.url("revoke_real", project), fields).status_code, 302)
                check("waiting")
        self.assertEqual(len(self.rows(project, "real.revoke")), 1)

    def test_codigos_de_solicitud(self):
        """El control de gasto no puede atribuir su rechazo a un permiso ni a la solicitud del titular."""
        from django.conf import settings
        from servidor.administracion import activacion_real as real, fundadores as views

        self.assertLessEqual(views.REQUEST_CODES, views.PUBLIC_CODES)
        for code in views.REQUEST_CODES:
            self.assertEqual(views._public_code(code, False, reported=True), "budget_blocked")
            self.assertEqual(views._public_code(code, True), code)
        project = self.create()
        codes = ("permission_revoked", "intention_used")

        def check(permission):
            for en, language in enumerate(("es", "en")):
                client = self.login(self.owner, language)
                for name in ("project", "project_founders"):
                    page = self.html(client.get(self.url(name, project)))
                    self.assertEqual(self.steps(page)["permission"], permission)
                    self.assertIn("<code>budget_blocked</code>", page)
                    self.assertIn(views.REAL_REASONS["budget_blocked"][en], page)
                    for code in codes:
                        self.assertNotIn(f"<code>{code}</code>", page)
                        self.assertNotIn(views.REAL_REASONS[code][en], page)

        def alert(name, data):
            return ALERT.findall(self.html(self.client.post(self.url(name, project), data), 409))

        def alerts(name, data, code, *, status=409, first=None):
            """Alerta en los dos idiomas. first es la primera respuesta del control de gasto.

            Las siguientes son favorables, como en un rechazo transitorio.
            """
            for en, language in enumerate(("es", "en")):
                self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
                answers = [] if first is None else [first]

                def answer(*_):
                    result = answers.pop() if answers else ""
                    if isinstance(result, Exception):
                        raise result
                    return dict(ready=not result, reason=result)

                with mock.patch.object(real, "_comprobar_fondo", answer):
                    page = self.html(self.client.post(self.url(name, project), data), status)
                detail = f"{language} · {name} · {code} · {first!r}"
                self.assertEqual(answers, [], detail)
                self.assertEqual(ALERT.findall(page), [views.REAL_REASONS[code][en]], detail)
                self.assertNotIn(SECRET, page, detail)
                self.assertIsNone(self.form(page, "start_real", project), detail)
            self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "es"

        with self.requirements():
            limits = dict(self.form(self.manage(project), "connect_real", project), **portal.LIMITS)
            self.assertEqual(self.client.post(self.url("connect_real", project), limits).status_code, 302)
            fields = dict(self.form(self.manage(project), "prepare_real", project), **portal.ESTIMATES)
            confirmation = self.prepare(project)
        # Sin ningún permiso, tampoco el rechazo de un POST puede atribuirse a uno.
        for code in (*codes, "intention_stale", "request_conflict"):
            with self.requirements(fund=code):
                check("waiting")
                for name, data in (("prepare_real", fields), ("start_real", confirmation)):
                    self.assertEqual(alert(name, data), [views.REAL_REASONS["budget_blocked"][0]], f"{name} · {code}")
        with self.requirements():
            # Una segunda respuesta favorable no demuestra que el primer rechazo fuera del titular.
            for name, data in (("prepare_real", fields), ("start_real", confirmation)):
                for code in sorted(views.REQUEST_CODES):
                    alerts(name, data, "budget_blocked", first=code)
                # Tampoco un fallo de formato del control de gasto culpa a las previsiones.
                alerts(name, data, "budget_blocked", first=ValueError(SECRET), status=400)
            alerts("connect_real", limits, "budget_blocked", first=ValueError(SECRET), status=400)
            self.assertEqual(self.rows(project, "real.permit"), [])
            self.assertEqual(len(self.rows(project, "real.config")), 1)
            # La solicitud y el libro sí acreditan estas causas.
            alerts("connect_real", dict(limits, real_daily_tokens="0"), "limits", status=400)
            alerts("prepare_real", dict(fields, real_tokens="8000"), "estimates", status=400)
            alerts("start_real", dict(confirmation, intention_id="no-valida"), "request", status=400)
            alerts("start_real", dict(confirmation, intention_id="0" * 32), "intention_unknown")
            alerts("start_real", dict(confirmation, real_tokens="2001"), "request_conflict")
            # Las condiciones del fondo cambian sin otro movimiento en el proyecto.
            binding = dict(period_start=1, period_end=4102444800, included_only=True, rates_sha256="1" * 64)
            with mock.patch.object(real, "_vinculo", lambda *_: dict(binding)):
                alerts("start_real", confirmation, "intention_stale")
            # Otro movimiento posterior a la confirmación.
            changed = dict(limits, real_daily_tokens="16000")
            self.assertEqual(self.client.post(self.url("connect_real", project), changed).status_code, 302)
            alerts("start_real", confirmation, "intention_stale")
            self.assertEqual(self.client.post(self.url("connect_real", project), limits).status_code, 302)
            confirmation = self.prepare(project)
            self.assertEqual(self.rows(project, "real.permit"), [])
        with self.requirements():
            self.assertEqual(self.client.post(self.url("start_real", project), confirmation).status_code, 302)
        # Con el permiso vigente, el mensaje no lo contradice.
        for code in codes:
            with self.requirements(fund=code):
                check("done")
                with mock.patch.object(real, "_comprobar_fondo", side_effect=PermissionError(code)):
                    check("done")
        # Los rechazos acreditados conservan su explicación.
        with self.requirements():
            alerts("prepare_real", dict(fields, real_tokens="2001"), "request_conflict")
            changed = dict(limits, real_daily_tokens="15000")
            self.assertEqual(self.client.post(self.url("connect_real", project), changed).status_code, 302)
            self.assertEqual(alert("start_real", confirmation), [views.REAL_REASONS["intention_used"][0]])
            revoke = self.form(self.manage(project), "revoke_real", project)
            self.assertEqual(self.client.post(self.url("revoke_real", project), revoke).status_code, 302)
            self.assertEqual(alert("start_real", confirmation), [views.REAL_REASONS["permission_revoked"][0]])
        self.assertEqual(len(self.rows(project, "real.permit")), 1)

    def test_estado_equivalente(self):
        """La lectura del portal no puede apartarse de activacion_real.estado."""
        from servidor.administracion import fundadores as views

        project = self.create()

        def check(reason, *, closed=False, **changes):
            with self.requirements(**changes) as real:
                state, own_round = views._real_state(project, self.owner)
                self.assertEqual(state, real.estado(project.pk, user=self.owner))
                self.assertEqual((state["reason"], own_round), (reason, closed))

        check("profiles_offline", present=False)
        check("not_connected")
        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
        check("")
        check("token_limit", fund="token_limit")
        check("round_closed", available=False, closed=True)
        check("round_closed", fund="round_closed", available=False)
        with self.requirements():
            confirmation = self.prepare(project)
            self.assertEqual(self.client.post(self.url("start_real", project), confirmation).status_code, 302)
        # Con un permiso vigente, la ronda cerrada ya no bloquea.
        check("", available=False)

    @contextmanager
    def link_check(self, verify):
        """Vínculo efectivo de activacion_real. Solo se sustituyen el contraste final y el calendario."""
        from servidor.administracion import activacion_real as real
        from servidor.agentes import catalogo

        def contrast(scope, fund, *, binding):
            if any(scope[key] != fund[key] for key in ("daily_tokens", "individual")):
                raise PermissionError(SECRET)

        with (mock.patch.object(real, "_vinculo", verify),
              mock.patch.object(real, "_budget_module", lambda: SimpleNamespace(_contrastar_fondo=contrast)),
              mock.patch.object(catalogo, "provider_window", lambda **_: True)):
            yield

    def test_tarifa_y_topes(self):
        """Una tarifa pendiente no oculta los topes discrepantes ni los da por contrastados."""
        from django.utils import translation
        from servidor.administracion import activacion_real as real, fundadores as views
        from servidor.agentes import catalogo

        verify = real._vinculo
        project = self.create()
        with self.requirements(fund="rates_unverified"):
            self.assertEqual(self.connect(project).status_code, 302)
            with self.link_check(verify):

                def state(age, **changes):
                    with self.ledger(project, ages=(age, age), **changes):
                        steps = self.info(project)
                        return steps["rates"], steps["presence"], steps["limits"]

                for age, presence in ((1, "done"), (3600, "expired"), (None, "missing")):
                    self.assertEqual(state(age), ("pending", presence, "done"))
                    for fund in (dict(daily_tokens=20001), dict(individual={})):
                        self.assertEqual(state(age, fund=fund), ("pending", presence, "changed"))
                    self.assertEqual(state(age, fund=dict(included_only=False)),
                                     ("pending", presence, "unchecked"))
                self.assertEqual(state(None, linked=False), ("pending", "missing", "unchecked"))
                # _vinculo rechaza una tarifa no válida con el mismo código que unos topes distintos.
                for fund, expected in ((None, "unchecked"), (dict(daily_tokens=20001), "changed")):
                    with (self.ledger(project, fund=fund),
                          mock.patch.object(catalogo, "validate_rates", side_effect=ValueError(SECRET))):
                        steps = self.info(project)
                        self.assertEqual((steps["fund"], steps["rates"], steps["limits"]),
                                         ("done", "pending", expected))
                for language, text in (("es", "Falta comprobar que coinciden con los del control"),
                                       ("en", "They still need to be checked against the configuration")):
                    with self.ledger(project, linked=False), translation.override(language):
                        guide = views.real_info(project, self.owner)["guide"]
                        self.assertTrue(any(text in step["text"] for step in guide))

    def test_tarifa_con_presencia(self):
        """Con todo lo demás favorable, una tarifa no válida no se presenta como topes distintos."""
        from django.utils import translation
        from servidor.administracion import activacion_real as real, fundadores as views
        from servidor.agentes import catalogo

        verify = real._vinculo
        project = self.create()
        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
            with self.link_check(verify):

                def check(expected):
                    info = views.real_info(project, self.owner)
                    self.assertEqual((info["ready"], info["reason"]), (False, "connection_changed"))
                    steps = {step["key"]: step["state"] for step in info["guide"]}
                    self.assertEqual(steps, dict(zip(("fund", "rates", "presence", "limits", "permission"), expected)))
                    return info

                for error in (ValueError, PermissionError):
                    for fund, limits in ((None, "unchecked"), (dict(daily_tokens=20001), "changed")):
                        with (self.ledger(project, ages=(1, 1), fund=fund),
                              mock.patch.object(catalogo, "validate_rates", side_effect=error(SECRET))):
                            check(("done", "pending", "done", limits, "waiting"))
                # El mensaje general menciona la tarifa y no atribuye el rechazo a los topes.
                for language, text, rates in (
                        ("es", "los modelos o la tarifa", "Tarifa pendiente"),
                        ("en", "identities, models or rates", "Rates pending")):
                    with (self.ledger(project, ages=(1, 1)), translation.override(language),
                          mock.patch.object(catalogo, "validate_rates", side_effect=ValueError(SECRET))):
                        info = check(("done", "pending", "done", "unchecked", "waiting"))
                        self.assertIn(text, info["reason_text"])
                        self.assertTrue(any(rates in step["text"] for step in info["guide"]))
                # Un rechazo del contraste sin causa conocida no acredita el fondo ni culpa a los topes.
                module = SimpleNamespace(_contrastar_fondo=mock.Mock(side_effect=PermissionError(SECRET)))
                with self.ledger(project, ages=(1, 1)), mock.patch.object(real, "_budget_module", lambda: module):
                    check(("unverified", "unchecked", "done", "unchecked", "waiting"))
                # Las identidades conectadas distintas de las guardadas sí son una discrepancia.
                with self.ledger(project, ages=(1, 1)):
                    current = real._presentes

                    def replaced(item, moment):
                        return [dict(entry, agent_id=sha256(("otra " + entry["name"]).encode()).hexdigest())
                                for entry in current(item, moment)]

                    with mock.patch.object(real, "_presentes", replaced):
                        check(("done", "done", "done", "changed", "waiting"))

    def test_vinculo(self):
        """El rechazo procede de activacion_real._vinculo, no de un código inyectado."""
        from servidor.administracion import activacion_real as real

        verify = real._vinculo
        project = self.create()
        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
            with self.link_check(verify):

                def state(age, **changes):
                    with self.ledger(project, ages=(age, age), **changes):
                        steps = self.info(project)
                        return steps["fund"], steps["limits"]

                # El diagnóstico es el mismo con presencia vigente y caducada.
                for age in (1, 3600):
                    self.assertEqual(state(age), ("done", "done"))
                    self.assertEqual(state(age, fund=dict(daily_tokens=20001)), ("done", "changed"))
                    # Un fondo sin topes individuales difiere de los guardados y además está incompleto.
                    self.assertEqual(state(age, fund=dict(individual={})), ("unverified", "changed"))
                    self.assertEqual(state(age, linked=False), ("unlinked", "unchecked"))
                    self.assertEqual(state(age, fund=dict(included_only=False)), ("blocked", "unchecked"))
                    self.assertEqual(state(age, link=dict(models={})), ("unverified", "changed"))
                # Formularios con ambos perfiles presentes. Unos topes distintos se pueden corregir.
                self.assertEqual(self.offered(project), (True, True, ""))
                self.assertEqual(self.offered(project, fund=dict(daily_tokens=20001)),
                                 (True, False, "connection_changed"))
                # Con el fondo incompleto o sin vincular no hay nada que guardar todavía.
                for changes, reason in ((dict(fund=dict(individual={})), "fund_incomplete"),
                                        (dict(link=dict(models={}), presence="unchecked"), "fund_incomplete"),
                                        (dict(fund=dict(included_only=False)), "cannot_prevent_top_up"),
                                        (dict(linked=False, presence="unchecked"), "project_profiles_missing")):
                    self.assertEqual(self.offered(project, **changes), (False, False, reason), changes)

    def test_alerta_con_fondo_bloqueado(self):
        """Tras un POST rechazado, ni la alerta ni la guía piden guardar unos topes sin formulario."""
        from servidor.administracion import activacion_real as real, fundadores as views
        from servidor.agentes import fundadores
        from servidor.investigacion.acciones import editing

        verify = real._vinculo
        project = self.create()
        reasons = views.REAL_REASONS

        @contextmanager
        def locked(project_id):
            # El mismo libro ficticio que lee la página.
            with editing(project_id) as item:
                yield fundadores._Book(None), item

        def check(limits, block, *, name="prepare_real", cause=None, **changes):
            for en, language in enumerate(("es", "en")):
                detail = f"{language} · {name} · {changes}"
                client = self.login(self.owner, language)
                token = self.form(self.manage(project, client), "language")["csrfmiddlewaretoken"]
                data = dict(csrfmiddlewaretoken=token, event_id=project.root_id,
                            target_version=f"V{project.root.version}", **portal.ESTIMATES)
                if name == "start_real":
                    data.update(intention_id="0" * 32, cost_consent="launch-v1")
                # El inicio del ensayo no interviene y el libro ficticio no incluye sus datos.
                with (self.ledger(project, ages=(1, 1), **changes),
                      mock.patch.object(fundadores, "_locked_project", locked),
                      mock.patch.object(views, "start_info", lambda *_: None)):
                    page = self.html(client.post(self.url(name, project), data), 409)
                expected = reasons[block][en]
                if cause:
                    expected = f"{reasons[cause][en]} {expected}"
                self.assertEqual(ALERT.findall(page), [expected], detail)
                self.assertIn(f"<code>{block}</code>", page, detail)
                steps = self.steps(page)
                self.assertEqual((steps["presence"], steps["limits"]), ("done", limits), detail)
                self.assertIn(views.REAL_GUIDE["limits", limits + "_deferred"][en], page, detail)
                self.assertIn('data-topes="defer"', page, detail)
                for wrong in (views.REAL_GUIDE["limits", limits][en], reasons["not_connected"][en],
                              reasons["connection_changed"][en], 'data-topes="save"',
                              ("Después guarda los mismos valores", "Then save the same values")[en]):
                    self.assertNotIn(wrong, page, detail)
                for form in ("connect_real", "prepare_real", "start_real"):
                    self.assertIsNone(self.form(page, form, project), f"{detail} · {form}")

        with self.requirements():
            # Ambos perfiles presentes y sin topes guardados. El rechazo original es not_connected.
            for changes, block in ((dict(missing=("daily_tokens",)), "fund_incomplete"),
                                   (dict(fund=dict(individual={})), "fund_incomplete"),
                                   (dict(missing=("daily_tokens",), status="unconfigured"), "fund_incomplete"),
                                   (dict(fund=dict(included_micros=0), status="unconfigured"), "fund_incomplete"),
                                   (dict(status="expired"), "fund_expired"),
                                   (dict(status="suspended"), "fund_suspended")):
                check("pending", block, **changes)
            self.assertEqual(self.real_rows(project), [])
            self.assertEqual(self.connect(project).status_code, 302)
            # Con topes guardados y discrepantes, el rechazo original es connection_changed.
            with self.link_check(verify):
                for status, block in (("active", "fund_incomplete"), ("unconfigured", "fund_incomplete"),
                                      ("expired", "fund_expired")):
                    changes = dict(fund=dict(individual={}), status=status)
                    check("changed", block, **changes)
                    # Una causa propia de la solicitud se conserva junto al bloqueo.
                    check("changed", block, name="start_real", cause="intention_unknown", **changes)
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])

    def test_topes_con_formulario_anterior(self):
        """Un formulario obtenido antes del cambio no guarda topes con el control existente bloqueado."""
        from servidor.administracion import activacion_real as real, fundadores as views
        from servidor.agentes import fundadores

        project = self.create()
        # Ambos perfiles siguen presentes. El único impedimento es el fondo.
        present = [dict(name=name, model=model, agent_id=sha256(name.encode()).hexdigest(),
                        expires_at=int(time.time()) + 200) for name, model in portal.MODELS.items()]
        changed = dict(portal.LIMITS, real_daily_tokens="16000")
        gone = (None, None, int(time.time()))
        cases = (
            (dict(status="expired"), None, "fund_expired"),
            (dict(status="suspended"), None, "fund_suspended"),
            (dict(missing=("daily_tokens",)), None, "fund_incomplete"),
            (dict(fund=dict(individual={})), None, "fund_incomplete"),
            (dict(fund=dict(included_micros=0)), None, "fund_incomplete"),
            (dict(fund=dict(included_only=False)), None, "fund_incomplete"),
            (dict(linked=False), None, "fund_incomplete"),
            # El resumen aún no refleja el vencimiento que ya consta en el libro.
            (dict(period=(86400, 0)), None, "fund_incomplete"),
            # Lecturas contradictorias o fallidas. No acreditan el canal previo al alta.
            (dict(status="unconfigured"), None, "fund_unchecked"),
            ({}, (views, "_linked_fund", dict(return_value=gone)), "fund_unchecked"),
            ({}, (views, "_linked_fund", dict(side_effect=ValueError(SECRET))), "fund_unchecked"),
            ({}, (views, "_linked_fund", dict(side_effect=PermissionError(SECRET))), "fund_unchecked"),
            ({}, (fundadores, "summary", dict(side_effect=ValueError(SECRET))), "fund_unchecked"))

        @contextmanager
        def book(changes, failure=None):
            # El inicio del ensayo no interviene y el libro ficticio no incluye sus datos.
            with (self.ledger(project, ages=(1, 1), **changes),
                  mock.patch.object(real, "_presentes", lambda *_: present),
                  mock.patch.object(views, "start_info", lambda *_: None)):
                if failure is None:
                    yield
                else:
                    target, name, answer = failure
                    with mock.patch.object(target, name, **answer):
                        yield

        def check_blocked():
            before = self.real_rows(project)
            for en, language in enumerate(("es", "en")):
                client = self.login(self.owner, language)
                fields = self.form(self.manage(project, client), "connect_real", project)
                self.assertIsNotNone(fields)
                for changes, failure, code in cases:
                    detail = f"{language} · {changes} · {failure} · {len(before)}"
                    with (book(changes, failure),
                          mock.patch.object(real, "conectar", wraps=real.conectar) as connect):
                        response = client.post(self.url("connect_real", project), dict(fields, **changed))
                    self.assertEqual(response.status_code, 409, detail)
                    connect.assert_not_called()
                    self.assertEqual(self.real_rows(project), before, detail)
                    page = response.content.decode()
                    self.assertEqual(ALERT.findall(page), [views.REAL_REASONS[code][en]], detail)
                    self.assertIn(f"<code>{code}</code>", page, detail)
                    self.assertNotIn(SECRET, page, detail)
                    for name in ("connect_real", "prepare_real", "start_real"):
                        self.assertIsNone(self.form(page, name, project), f"{detail} · {name}")

        others = [dict(item, agent_id=sha256(("otra " + item["name"]).encode()).hexdigest()) for item in present]
        # Topes enviados, cambios del fondo y sustitución. Todos son enteros válidos y el fondo está completo.
        mismatches = (
            (changed, {}, None),
            (dict(portal.LIMITS, real_daily_tokens="20001"), {}, None),
            (dict(portal.LIMITS, real_limit_Atlas="8999"), {}, None),
            (dict(portal.LIMITS, real_limit_Nara="8001"), {}, None),
            (dict(portal.LIMITS, real_limit_Atlas="8000", real_limit_Nara="9000"), {}, None),
            # El fondo cambió después de obtener el formulario.
            (portal.LIMITS, dict(fund=dict(daily_tokens=20001)), None),
            # Los topes coinciden, pero las identidades conectadas no son las del fondo.
            (portal.LIMITS, {}, (real, "_presentes", dict(return_value=others))))

        def check_mismatches():
            before = self.real_rows(project)
            for en, language in enumerate(("es", "en")):
                client = self.login(self.owner, language)
                fields = self.form(self.manage(project, client), "connect_real", project)
                for limits, changes, failure in mismatches:
                    detail = f"{language} · {limits} · {changes} · {len(before)}"
                    with (book(changes, failure),
                          mock.patch.object(real, "conectar", wraps=real.conectar) as connect):
                        page = self.html(client.post(self.url("connect_real", project), dict(fields, **limits)), 409)
                    connect.assert_not_called()
                    self.assertEqual(self.real_rows(project), before, detail)
                    self.assertEqual(ALERT.findall(page), [views.REAL_REASONS["limits_mismatch"][en]], detail)
                    # El fondo no está bloqueado. La misma página permite corregir la solicitud.
                    self.assertIsNotNone(self.form(page, "connect_real", project), detail)
                    self.assertIsNone(self.form(page, "prepare_real", project), detail)

        with self.requirements():
            check_blocked()
            check_mismatches()
            self.assertEqual(self.real_rows(project), [])
            # Sin ningún fondo se conserva el recorrido anterior al alta, con otros topes.
            fields = self.form(self.manage(project), "connect_real", project)
            url = self.url("connect_real", project)
            self.assertEqual(self.client.post(url, dict(fields, **changed)).status_code, 302)
            self.assertEqual(len(self.real_rows(project)), 1)
            check_blocked()
            check_mismatches()
            other = self.login(self.other)
            token = self.form(self.manage(project, other), "language")["csrfmiddlewaretoken"]
            with book({}):
                # Un formulario no válido, otra cuenta o la falta de CSRF conservan su respuesta.
                for wrong in (dict(real_daily_tokens="0"), dict(real_limit_Nara="1.5"), dict(extra="1")):
                    self.assertEqual(self.client.post(url, dict(fields, **dict(portal.LIMITS, **wrong))).status_code, 400)
                self.assertEqual(other.post(url, dict(portal.LIMITS, csrfmiddlewaretoken=token)).status_code, 403)
                self.assertEqual(self.client.post(url, portal.LIMITS).status_code, 403)
            self.assertEqual(len(self.real_rows(project)), 1)
            # El mismo formulario corrige los topes guardados si coincide con el fondo. Repetirlo no añade asientos.
            for status in ("active", "expiring", "exhausted"):
                with book(dict(status=status)):
                    response = self.client.post(url, dict(fields, **portal.LIMITS))
                self.assertEqual(response.status_code, 302, status)
        rows = self.real_rows(project)
        self.assertEqual([row.kind for row in rows], ["real.config", "real.config"])
        self.assertEqual([row.data["daily_tokens"] for row in rows], [16000, 20000])
        self.assertEqual(rows[-1].data["individual"], {
            item["agent_id"]: int(portal.LIMITS["real_limit_" + item["name"]]) for item in present})

    def test_resumen_no_verificable(self):
        """Un resumen desconocido, incompleto o contradictorio bloquea la página y el POST sin interrumpirlos."""
        from servidor.administracion import activacion_real as real, fundadores as views
        from servidor.agentes import fundadores

        project = self.create()
        summaries = self.resumenes_no_verificables()

        def check(page, detail):
            self.assertEqual(self.steps(page)["fund"], "unchecked", detail)
            self.assertIn('data-lectura="fallida"', page, detail)
            self.assertIn("<code>fund_unchecked</code>", page, detail)
            self.assertNotIn(MARKER, page, detail)
            for name in ("project_founders", "connect_real", "prepare_real", "start_real"):
                self.assertIsNone(self.form(page, name, project), f"{detail} · {name}")

        with self.requirements():
            fields = dict(self.form(self.manage(project), "connect_real", project), **portal.LIMITS)
            before = self.stored()
            for summary in summaries:
                with (mock.patch.object(fundadores, "summary", return_value=summary),
                      mock.patch.object(real, "conectar", wraps=real.conectar) as connect):
                    for name in ("project", "project_founders"):
                        check(self.html(self.client.get(self.url(name, project))), f"{summary} · {name}")
                    # Un libro sin fondo no convierte un resumen mal formado en una ausencia corroborada.
                    page = self.html(self.client.post(self.url("connect_real", project), fields), 409)
                connect.assert_not_called()
                check(page, f"{summary} · POST sin control")
                self.assertEqual(ALERT.findall(page), [views.REAL_REASONS["fund_unchecked"][0]], str(summary))
                # Con un fondo completo y los topes correctos, solo el resumen impide guardar.
                with (self.ledger(project, ages=(1, 1)),
                      mock.patch.object(fundadores, "summary", return_value=summary),
                      mock.patch.object(views, "start_info", lambda *_: None),
                      mock.patch.object(real, "conectar", wraps=real.conectar) as connect):
                    page = self.html(self.client.post(self.url("connect_real", project), fields), 409)
                connect.assert_not_called()
                check(page, f"{summary} · POST")
                self.assertEqual(ALERT.findall(page), [views.REAL_REASONS["fund_unchecked"][0]], str(summary))
            self.assertEqual(self.real_rows(project), [])
            self.assertEqual(self.stored(), before)
            # Con los topes guardados y el resto favorable, tampoco se guarda una intención.
            self.assertEqual(self.connect(project).status_code, 302)
            scope = dict(self.form(self.manage(project), "prepare_real", project), **portal.ESTIMATES)
            before = self.stored()
            for summary in summaries:
                with (self.ledger(project, ages=(1, 1)),
                      mock.patch.object(fundadores, "summary", return_value=summary),
                      mock.patch.object(views, "start_info", lambda *_: None),
                      mock.patch.object(real, "preparar_inicio", wraps=real.preparar_inicio) as prepare):
                    page = self.html(self.client.post(self.url("prepare_real", project), scope), 409)
                prepare.assert_not_called()
                check(page, f"{summary} · POST prepare_real")
                self.assertEqual(ALERT.findall(page), [views.REAL_REASONS["fund_unchecked"][0]], str(summary))
                self.assertEqual(self.stored(), before, str(summary))
            # Los seis estados reconocidos se admiten si el resumen es coherente.
            for status in sorted(views.FUND_STATUSES):
                current = self.resumen(status)
                with mock.patch.object(fundadores, "summary", return_value=current):
                    self.assertEqual(views._summary_reader(self.owner)(), current, status)
            # El vencimiento prevalece sobre la suspensión.
            current = self.resumen("expired", suspended=True)
            with mock.patch.object(fundadores, "summary", return_value=current):
                self.assertEqual(views._summary_reader(self.owner)(), current)
            # El periodo puede vencer durante la consulta. Ninguno de estos estados es entonces contradictorio.
            for status in ("expiring", "exhausted", "suspended", "expired"):
                current = self.resumen(status, period_end=self.now)
                with (mock.patch.object(fundadores, "summary", return_value=current),
                      mock.patch.object(real, "_now", side_effect=[self.now - 1, self.now])):
                    self.assertEqual(views._summary_reader(self.owner)(), current, status)

    def test_umbral_de_un_dia(self):
        """active exige más de 24 horas y expiring 24 o menos, en las páginas y en los POST."""
        from servidor.administracion import activacion_real as real, fundadores as views
        from servidor.agentes import fundadores

        def accepted(status, left, elapsed=0):
            """left se mide desde el final de la lectura, que dura elapsed segundos."""
            current = self.resumen(status, period_end=self.now + left)
            with (mock.patch.object(fundadores, "summary", return_value=current),
                  mock.patch.object(real, "_now", side_effect=[self.now - elapsed, self.now])):
                return views._summary_reader(self.owner)() is not None

        for left in (DAY - 1, DAY, DAY + 1):
            self.assertIs(accepted("active", left), left > DAY, left)
            self.assertIs(accepted("expiring", left), left <= DAY, left)
            # La suspensión y el agotamiento no dependen del umbral. El vencimiento exige que haya terminado.
            self.assertIs(accepted("suspended", left), True, left)
            self.assertIs(accepted("exhausted", left), True, left)
            self.assertIs(accepted("expired", left), False, left)
        # Si el umbral se cruza durante la lectura, los dos estados son posibles.
        self.assertEqual([accepted("active", left, 1) for left in (DAY - 1, DAY, DAY + 1)], [False, True, True])
        self.assertEqual([accepted("expiring", left, 1) for left in (DAY - 1, DAY, DAY + 1)], [True, True, False])

        project = self.create()
        grant = views.start_info(project, self.owner)
        intentions = set()
        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
            for en, language in enumerate(("es", "en")):
                client = self.login(self.owner, language)
                token = self.form(self.manage(project, client), "language")["csrfmiddlewaretoken"]
                limits = dict(portal.LIMITS, csrfmiddlewaretoken=token)
                scope = dict(csrfmiddlewaretoken=token, event_id=project.root_id,
                             target_version=f"V{project.root.version}", **portal.ESTIMATES)
                for left in (DAY - 1, DAY, DAY + 1):
                    for status in ("active", "expiring"):
                        valid = (left > DAY) is (status == "active")
                        detail = f"{language} · {status} · {left}"
                        before, rows = self.stored(), self.real_rows(project)
                        # El libro y el resumen comparten el periodo, y el instante no avanza.
                        with (self.ledger(project, ages=(1, 1), period=(DAY, left), status=status),
                              mock.patch.object(views, "start_info", return_value=grant),
                              mock.patch.object(real, "_now",
                                                lambda value: self.now if value is None else value)):
                            pages = [self.html(client.get(self.url(name, project)))
                                     for name in ("project", "project_founders")]
                            connected = client.post(self.url("connect_real", project), limits)
                            # Guardar de nuevo los mismos topes tampoco añade asientos.
                            self.assertEqual(self.real_rows(project), rows, detail)
                            if not valid:
                                self.assertEqual(self.stored(), before, detail)
                            prepared = client.post(self.url("prepare_real", project), scope)
                        self.assertEqual(connected.status_code, 302 if valid else 409, detail)
                        page = self.html(prepared, 200 if valid else 409)
                        for html in (*pages, page):
                            self.assertEqual(self.steps(html)["fund"], "done" if valid else "unchecked", detail)
                        confirmation = self.form(page, "start_real", project)
                        self.assertEqual(confirmation is not None, valid, detail)
                        if valid:
                            intentions.add(confirmation["intention_id"])
                            continue
                        self.assertEqual(self.stored(), before, detail)
                        for html in (connected.content.decode(), page):
                            self.assertEqual(ALERT.findall(html), [views.REAL_REASONS["fund_unchecked"][en]], detail)
                            self.assertIn("<code>fund_unchecked</code>", html, detail)
        # Los rechazos intermedios no alteran la recuperación de la misma intención.
        self.assertEqual(len(intentions), 1)
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config", "real.intent"])

    def test_periodo_discrepante(self):
        """Dos lecturas válidas por separado no acreditan el control si no describen el mismo."""
        from servidor.administracion import activacion_real as real, fundadores as views
        from servidor.agentes import fundadores

        project = self.create()
        grant = views.start_info(project, self.owner)
        start, end = self.now - DAY, self.now + 2 * DAY
        # Estado del resumen y campos que difieren del libro. Sin campos, el libro no contiene ningún fondo.
        cases = (
            *((status, dates) for status in ("active", "suspended")
              for dates in (dict(period_start=start - 1), dict(period_end=end + 1))),
            ("expired", dict(period_start=start - 1)), ("expired", dict(period_end=self.now - 1)),
            ("active", None), ("suspended", None), ("expired", None))

        @contextmanager
        def readings(status, dates):
            book = (self.ledger(project, ages=(1, 1), status=status, balance=dates) if dates else
                    mock.patch.object(fundadores, "summary", return_value=self.resumen(status)))
            with book, mock.patch.object(views, "start_info", return_value=grant):
                yield

        def check(page, en, detail):
            self.assertEqual(self.steps(page)["fund"], "unchecked", detail)
            self.assertIn("<code>fund_unchecked</code>", page, detail)
            self.assertIn(views.REAL_REASONS["fund_unchecked"][en], page, detail)
            for state in ("done", "absent", "expired", "suspended"):
                self.assertNotIn(views.REAL_GUIDE["fund", state][en], page, detail)
            self.assertEqual(SHEET.findall(page) + CONNECTION.findall(page), [], detail)
            for name in ("connect_real", "prepare_real", "start_real"):
                self.assertIsNone(self.form(page, name, project), f"{detail} · {name}")

        def check_all(*, saved):
            for en, language in enumerate(("es", "en")):
                client = self.login(self.owner, language)
                token = self.form(self.manage(project, client), "language")["csrfmiddlewaretoken"]
                limits = dict(portal.LIMITS, csrfmiddlewaretoken=token)
                scope = dict(csrfmiddlewaretoken=token, event_id=project.root_id,
                             target_version=f"V{project.root.version}", **portal.ESTIMATES)
                for status, dates in cases:
                    detail = f"{language} · {status} · {dates} · {saved}"
                    before = self.stored()
                    with (readings(status, dates),
                          mock.patch.object(real, "conectar", wraps=real.conectar) as connect):
                        for name in ("project", "project_founders"):
                            check(self.html(client.get(self.url(name, project))), en, f"{detail} · {name}")
                        page = self.html(client.post(self.url("connect_real", project), limits), 409)
                        check(page, en, f"{detail} · POST connect_real")
                        self.assertEqual(ALERT.findall(page), [views.REAL_REASONS["fund_unchecked"][en]], detail)
                        connect.assert_not_called()
                        self.assertEqual(self.stored(), before, detail)
                        if saved:
                            # Con los topes guardados, tampoco se ofrece confirmar una intención.
                            page = self.html(client.post(self.url("prepare_real", project), scope), 409)
                            check(page, en, f"{detail} · POST prepare_real")
                            self.assertEqual(ALERT.findall(page), [views.REAL_REASONS["fund_unchecked"][en]], detail)
                            self.assertEqual(self.stored(), before, detail)

        with self.requirements():
            check_all(saved=False)
            self.assertEqual(self.real_rows(project), [])
            self.assertEqual(self.connect(project).status_code, 302)
            check_all(saved=True)
            # El mismo libro con un resumen del mismo periodo sí acredita el fondo.
            for status in ("active", "expiring", "exhausted"):
                with self.ledger(project, ages=(1, 1), status=status):
                    self.assertEqual(self.info(project)["fund"], "done", status)
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])

    def test_contraste_con_lectura_rechazada(self):
        """Si falla la lectura del vínculo tras connection_changed, los topes quedan sin comprobar."""
        from servidor.administracion import activacion_real as real, fundadores as views
        from servidor.agentes import fundadores
        from servidor.agentes.contrato import Rejected
        from servidor.investigacion.acciones import editing

        class Rechazo(Rejected):
            error = dict(code="codigo_ficticio_desconocido")

            def __init__(self):
                Exception.__init__(self, SECRET)

        @contextmanager
        def locked(project_id):
            with editing(project_id) as item:
                yield fundadores._Book(None), item

        verify = real._vinculo
        project = self.create()
        grant = views.start_info(project, self.owner)

        def check(page, en, detail):
            self.assertEqual(self.steps(page), dict(fund="unchecked", rates="unchecked", presence="unchecked",
                                                    limits="unchecked", permission="waiting"), detail)
            self.assertIn(views.REAL_GUIDE["limits", "unchecked"][en], page, detail)
            self.assertIn("<code>fund_unchecked</code>", page, detail)
            self.assertIn(views.REAL_REASONS["fund_unchecked"][en], page, detail)
            self.assertNotIn(SECRET, page, detail)
            for name in ("connect_real", "prepare_real", "start_real"):
                self.assertIsNone(self.form(page, name, project), f"{detail} · {name}")

        @contextmanager
        def changed():
            # Los topes del fondo difieren de los guardados. El rechazo original es connection_changed.
            with (self.link_check(verify), self.ledger(project, ages=(1, 1), fund=dict(daily_tokens=20001)),
                  mock.patch.object(fundadores, "_locked_project", locked),
                  mock.patch.object(views, "start_info", return_value=grant)):
                yield

        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
            for error in (PermissionError(SECRET), Rechazo(), ValueError(SECRET)):
                for en, language in enumerate(("es", "en")):
                    detail = f"{language} · {type(error).__name__}"
                    client = self.login(self.owner, language)
                    token = self.form(self.manage(project, client), "language")["csrfmiddlewaretoken"]
                    data = dict(csrfmiddlewaretoken=token, event_id=project.root_id,
                                target_version=f"V{project.root.version}", **portal.ESTIMATES)
                    with changed(), mock.patch.object(views, "_linked_fund", side_effect=error):
                        for name in ("project", "project_founders"):
                            check(self.html(client.get(self.url(name, project))), en, f"{detail} · {name}")
                        page = self.html(client.post(self.url("prepare_real", project), data), 409)
                    check(page, en, f"{detail} · POST prepare_real")
                    self.assertEqual(ALERT.findall(page), [views.REAL_REASONS["fund_unchecked"][en]], detail)
            # El contraste comparte la única lectura del vínculo. Un fallo posterior ya no puede interrumpirlo.
            with changed():
                answers = [views._linked_fund(project.pk), PermissionError(SECRET)]
                with mock.patch.object(views, "_linked_fund", side_effect=answers) as read:
                    self.assertEqual(self.info(project)["limits"], "changed")
                self.assertEqual(read.call_count, 1)
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])

    def test_vinculo_al_preparar(self):
        """El 409 conserva el fallo transitorio. Solo una nueva petición puede recuperar el vínculo."""
        from servidor.administracion import fundadores as views

        project = self.create()
        grant = views.start_info(project, self.owner)
        with self.requirements() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            for en, language in enumerate(("es", "en")):
                client = self.login(self.owner, language)
                fields = dict(self.form(self.manage(project, client), "prepare_real", project), **portal.ESTIMATES)
                before = self.stored()
                with (self.ledger(project, ages=(1, 1)), mock.patch.object(views, "start_info", return_value=grant),
                      mock.patch.object(real, "preparar_inicio", wraps=real.preparar_inicio) as prepare):
                    answers = [ValueError(SECRET), views._linked_fund(project.pk)]
                    with mock.patch.object(views, "_linked_fund", side_effect=answers) as read:
                        response = client.post(self.url("prepare_real", project), fields)
                        read.assert_called_once_with(project.pk)
                        prepare.assert_not_called()
                        page = self.html(response, 409)
                        self.assertEqual(ALERT.findall(page), [views.REAL_REASONS["fund_unchecked"][en]])
                        self.assertIn("<code>fund_unchecked</code>", page)
                        self.assertNotIn(SECRET, page)
                        self.assertEqual(self.steps(page), dict(fund="unchecked", rates="unchecked",
                                                                presence="unchecked", limits="unchecked",
                                                                permission="waiting"))
                        self.assertIsNone(response.context["real_confirm"])
                        for action in ("connect_real", "prepare_real", "start_real"):
                            self.assertIsNone(self.form(page, action, project), language)
                        self.assertIsNotNone(self.form(self.manage(project, client), "prepare_real", project))
                self.assertEqual(self.stored(), before, language)
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])

    def test_vinculo_tras_escribir(self):
        """Una intención escrita exige un nuevo contraste antes de ofrecer la confirmación."""
        from servidor.administracion import fundadores as views

        project = self.create()
        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
            fields = dict(self.form(self.manage(project), "prepare_real", project), **portal.ESTIMATES)
            answers = [views._linked_fund(project.pk), ValueError(SECRET)]
            with mock.patch.object(views, "_linked_fund", side_effect=answers) as read:
                page = self.html(self.client.post(self.url("prepare_real", project), fields), 409)
            self.assertEqual(read.call_count, 2)
            self.assertIn("<code>fund_unchecked</code>", page)
            self.assertNotIn(SECRET, page)
            self.assertIsNone(self.form(page, "start_real", project))
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config", "real.intent"])

    def test_lecturas_tras_escribir(self):
        """Un cambio del resumen o de las fichas posterior a la intención retira la confirmación."""
        from servidor.administracion import fundadores as views
        from servidor.agentes import fundadores

        project = self.create()
        grant = views.start_info(project, self.owner)
        # Consulta que cambia, respuesta posterior a la escritura, código y paso afectado.
        cases = (("summary", dict(return_value=self.resumen("suspended")), "fund_suspended", ("fund", "suspended")),
                 ("summary", dict(side_effect=ValueError(SECRET)), "fund_unchecked", ("fund", "unchecked")),
                 ("profiles", dict(side_effect=ValueError(SECRET)), "presence_unchecked", ("presence", "unchecked")))
        intentions = set()
        with self.requirements() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            prepare = real.preparar_inicio
            for en, language in enumerate(("es", "en")):
                client = self.login(self.owner, language)
                fields = dict(self.form(self.manage(project, client), "prepare_real", project), **portal.ESTIMATES)
                for name, answer, code, (step, state) in cases:
                    detail = f"{language} · {name} · {code}"
                    later, written = mock.Mock(**answer), []
                    with self.ledger(project, ages=(1, 1)), mock.patch.object(views, "start_info", return_value=grant):
                        earlier = getattr(fundadores, name)

                        def read(**arguments):
                            return (later if written else earlier)(**arguments)

                        def write(*args, **kwargs):
                            written.append(prepare(*args, **kwargs)["intention_id"])
                            return dict(intention_id=written[-1])

                        with (mock.patch.object(fundadores, name, read),
                              mock.patch.object(real, "preparar_inicio", write)):
                            response = client.post(self.url("prepare_real", project), fields)
                    self.assertEqual(len(written), 1, detail)
                    intentions.update(written)
                    # La página comparte una sola lectura nueva.
                    self.assertEqual(later.call_count, 1, detail)
                    page = self.html(response, 409)
                    self.assertIsNone(response.context["real_confirm"], detail)
                    self.assertEqual(self.steps(page)[step], state, detail)
                    self.assertIn(f"<code>{code}</code>", page, detail)
                    self.assertIn(views.REAL_REASONS[code][en], page, detail)
                    self.assertNotIn(SECRET, page, detail)
                    for action in ("connect_real", "prepare_real", "start_real"):
                        self.assertIsNone(self.form(page, action, project), f"{detail} · {action}")
            # Con lecturas coherentes se recupera la misma intención.
            intentions.add(self.prepare(project)["intention_id"])
        self.assertEqual(len(intentions), 1)
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config", "real.intent"])

    def test_tope_diario_discrepante(self):
        """El tope que muestra el resumen y el que valida el libro deben ser el mismo.

        Si además el fondo está incompleto, se conserva ese diagnóstico sin mostrar las cifras.
        """
        from servidor.administracion import fundadores as views

        project = self.create()
        grant = views.start_info(project, self.owner)
        # Activación acredita a ambos en todos los casos. Solo varían el resumen y el libro.
        present = [dict(name=name, model=model, agent_id=sha256(name.encode()).hexdigest(),
                        expires_at=int(time.time()) + 200) for name, model in portal.MODELS.items()]
        available = 31337
        # Cambios del libro, estado y tope del resumen, estado del fondo en la guía y bloqueo.
        cases = (
            ({}, "active", 20001, "unchecked", "fund_unchecked"),
            ({}, "suspended", 19999, "unchecked", "fund_unchecked"),
            ({}, "expired", 20001, "unchecked", "fund_unchecked"),
            (dict(linked=False), "active", 20001, "unlinked", "fund_incomplete"),
            (dict(linked=False), "expired", 19999, "unlinked", "fund_incomplete"),
            (dict(fund=dict(individual={})), "active", 20001, "unverified", "fund_incomplete"),
            (dict(missing=("daily_tokens",)), "active", 20001, "unverified", "fund_incomplete"),
            (dict(fund=dict(included_micros=0)), "active", 20001, "local", "fund_incomplete"))

        def check(page, en, detail, *, saved, daily, fund, code):
            steps = self.steps(page)
            self.assertEqual((steps["fund"], steps["limits"]), (fund, "unchecked" if saved else "pending"), detail)
            self.assertIn(views.REAL_GUIDE["fund", fund][en], page, detail)
            self.assertIn(f"<code>{code}</code>", page, detail)
            self.assertIn(views.REAL_REASONS[code][en], page, detail)
            self.assertNotIn(views.REAL_GUIDE["limits", "done"][en], page, detail)
            # Las cifras sin corroborar no aparecen como límite ni como saldo del fondo.
            self.assertNotIn(f"{daily} tokens", page, detail)
            self.assertNotIn(f"{available} {('disponibles', 'available')[en]}", page, detail)
            # Tampoco los formularios del ensayo local, que dependen del mismo resumen.
            for name in ("project_founders", "start_research", "connect_real", "prepare_real", "start_real"):
                self.assertIsNone(self.form(page, name, project), f"{detail} · {name}")

        def check_hidden(page, en, detail):
            """Solo la página de gestión contiene la ficha del control compartido."""
            self.assertIn(("Control sin comprobar", "Configuration not checked")[en], page, detail)
            self.assertIn(("El resumen de consumo no coincide con el libro",
                           "The usage summary does not match the ledger")[en], page, detail)

        def check_all(real, *, saved):
            for en, language in enumerate(("es", "en")):
                client = self.login(self.owner, language)
                token = self.form(self.manage(project, client), "language")["csrfmiddlewaretoken"]
                scope = dict(event_id=project.root_id, target_version=f"V{project.root.version}", **portal.ESTIMATES)
                posts = [("connect_real", portal.LIMITS)] + [("prepare_real", scope)] * saved
                for changes, status, daily, fund, code in cases:
                    detail = f"{language} · {changes} · {status} · {daily} · {saved}"
                    expected = dict(saved=saved, daily=daily, fund=fund, code=code)
                    balance = dict(daily_founder_tokens=daily, available_tokens=available)
                    before = self.stored()
                    with (self.ledger(project, ages=(1, 1), status=status, balance=balance, **changes),
                          mock.patch.object(real, "_presentes", lambda *_: present),
                          mock.patch.object(views, "start_info", return_value=grant),
                          mock.patch.object(real, "conectar", wraps=real.conectar) as connect,
                          mock.patch.object(real, "preparar_inicio", wraps=real.preparar_inicio) as prepare):
                        for name in ("project", "project_founders"):
                            page = self.html(client.get(self.url(name, project)))
                            check(page, en, f"{detail} · {name}", **expected)
                        # page es la de gestión.
                        check_hidden(page, en, detail)
                        for name, data in posts:
                            response = client.post(self.url(name, project), dict(data, csrfmiddlewaretoken=token))
                            page = self.html(response, 409)
                            check(page, en, f"{detail} · POST {name}", **expected)
                            check_hidden(page, en, f"{detail} · POST {name}")
                            self.assertEqual(ALERT.findall(page), [views.REAL_REASONS[code][en]], detail)
                        connect.assert_not_called()
                        prepare.assert_not_called()
                    self.assertEqual(self.stored(), before, detail)

        with self.requirements() as real:
            check_all(real, saved=False)
            self.assertEqual(self.real_rows(project), [])
            self.assertEqual(self.connect(project).status_code, 302)
            check_all(real, saved=True)
            # Con el mismo tope en las dos lecturas, el fondo y los topes quedan acreditados.
            with self.ledger(project, ages=(1, 1)):
                steps = self.info(project)
            self.assertEqual((steps["fund"], steps["limits"]), ("done", "done"))
            # Un vínculo ausente no oculta por sí solo las cifras que el libro sí corrobora.
            for en, language in enumerate(("es", "en")):
                client = self.login(self.owner, language)
                with (self.ledger(project, ages=(1, 1), linked=False, balance=dict(available_tokens=available, confirmed_tokens=51)),
                      mock.patch.object(real, "_presentes", lambda *_: present),
                      mock.patch.object(views, "start_info", return_value=grant)):
                    page = self.manage(project, client)
                self.assertEqual(self.steps(page)["fund"], "unlinked", language)
                self.assertNotIn(f"{available} {('disponibles', 'available')[en]}", page, language)
                self.assertIn(f"51 {('medidos', 'measured')[en]}", page, language)
                self.assertNotIn('data-resumen="contradictorio"', page, language)
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])

    def test_ensayo_sin_corroborar(self):
        """El ensayo local solo se ofrece si el libro corrobora el resumen. Con lecturas coherentes se conserva."""
        from servidor.administracion import fundadores as views
        from servidor.agentes import fundadores
        from servidor.agentes.contrato import Rejected

        class Rechazo(Rejected):
            error = dict(code="fund_not_configured")

            def __init__(self):
                Exception.__init__(self, SECRET)

        project = self.create()
        grant = views.start_info(project, self.owner)
        usable = dict(available_tokens=1)
        differs = dict(usable, daily_founder_tokens=20001)
        failed = dict(side_effect=ValueError(SECRET))
        # Estado y cambios del resumen, sustitución de la lectura del vínculo y si la contradicción está acreditada.
        blocked = (("unconfigured", {}, None, True), ("expired", differs, None, True), ("active", differs, None, True),
                   ("unconfigured", {}, failed, False), ("active", usable, failed, False))
        reason = ("El inicio local está bloqueado hasta poder contrastar el resumen de consumo con el libro",
                  "The local start is blocked until the usage summary can be checked against the ledger")
        unchecked = ("Control sin comprobar", "Configuration not checked")
        command = "./piloto fundadores"

        @contextmanager
        def readings(status, balance, link=None, complete=True):
            with (self.ledger(project, ages=(1, 1), status=status, balance=balance, complete=complete),
                  mock.patch.object(views, "start_info", return_value=grant)):
                if link is None:
                    yield
                else:
                    with mock.patch.object(views, "_linked_fund", **link):
                        yield

        def forms(page):
            return tuple(self.form(page, name, project) is not None for name in ("project_founders", "start_research"))

        with self.requirements():
            for en, language in enumerate(("es", "en")):
                client, other = self.login(self.owner, language), self.login(self.other, language)
                token = self.form(self.manage(project, client), "language")["csrfmiddlewaretoken"]
                data = dict(csrfmiddlewaretoken=token, event_id=project.root_id,
                            target_version=f"V{project.root.version}", estimated_minutes="10",
                            estimated_tokens="2000", margin="200")
                before = self.stored()
                for status, balance, link, contradicted in blocked:
                    detail = f"{language} · {status} · {balance} · {link}"
                    with readings(status, balance, link):
                        shown = self.html(client.get(self.url("project", project)))
                        managed = self.manage(project, client)
                        with mock.patch.object(views.ejecucion, "start", side_effect=Rechazo()):
                            rejected = self.html(client.post(self.url("start_research", project), data), 409)
                    for page in (shown, managed, rejected):
                        self.assertEqual(forms(page), (False, False), detail)
                        self.assertIn(reason[en], page, detail)
                        self.assertNotIn(SECRET, page, detail)
                    # Tampoco se pide preparar otro fondo del ensayo.
                    self.assertNotIn(command, shown, detail)
                    for page in (managed, rejected):
                        self.assertIn(unchecked[en], page, detail)
                        self.assertEqual('data-resumen="contradictorio"' in page, contradicted, detail)
                    self.assertIn(("La solicitud no se aplicó porque el control está sin comprobar",
                                   "The request was not applied because the configuration is not checked")[en], rejected, detail)
                    self.assertNotIn(("Conecta primero el control", "Connect the configuration for the current period first")[en],
                                     rejected, detail)

                # Otra cuenta administradora y la gestión general aplican el mismo contraste.
                places = ((other, "project_founders", project), (client, "founders", None))
                with mock.patch.object(fundadores, "summary", return_value=self.resumen("expired")):
                    for user, name, item in places:
                        page = self.html(user.get(self.url(name, item)))
                        self.assertIsNone(self.form(page, name, item), f"{language} · {name}")
                        self.assertIn(unchecked[en], page, f"{language} · {name}")
                        self.assertIn('data-resumen="contradictorio"', page, f"{language} · {name}")

                # Sin fondo en ninguna de las dos lecturas se puede conectar el del ensayo.
                for user, name, item in (*places, (client, "project_founders", project)):
                    page = self.html(user.get(self.url(name, item)))
                    self.assertIsNotNone(self.form(page, name, item), f"{language} · {name}")
                    self.assertNotIn(unchecked[en], page, f"{language} · {name}")
                self.assertIn(command, self.html(client.get(self.url("project", project))), language)
                # Con el mismo fondo vigente se ofrece el inicio. Si venció, conectar el siguiente.
                for status, on_project, on_manage in (("active", (False, True), (False, True)),
                                                      ("expired", (False, False), (True, False))):
                    with readings(status, usable):
                        shown = self.html(client.get(self.url("project", project)))
                        managed = self.manage(project, client)
                    self.assertEqual((forms(shown), forms(managed)), (on_project, on_manage), f"{language} · {status}")
                    self.assertEqual(command in shown, status == "expired", f"{language} · {status}")
                    for page in (shown, managed):
                        self.assertNotIn(reason[en], page, f"{language} · {status}")
                self.assertEqual(self.stored(), before, language)
        self.assertEqual(self.real_rows(project), [])
        self.assertEqual(self.rows(project, "execution.start"), [])

    def test_ensayo_sin_saldo(self):
        """Con el control suspendido o sin tokens, ni P1, ni la gestión, ni un POST rechazado ofrecen el inicio."""
        from servidor.administracion import fundadores as views
        from servidor.agentes.contrato import Rejected

        class Rechazo(Rejected):
            error = dict(code="token_limit")

            def __init__(self):
                Exception.__init__(self, SECRET)

        project = self.create()
        grant = views.start_info(project, self.owner)
        text = ("El inicio está bloqueado. Revisa el periodo autorizado y los límites por modelo.",
                "Starting is blocked. Check the authorization period and model limits.")
        with self.requirements():
            for en, language in enumerate(("es", "en")):
                client = self.login(self.owner, language)
                token = self.form(self.manage(project, client), "language")["csrfmiddlewaretoken"]
                data = dict(csrfmiddlewaretoken=token, event_id=project.root_id,
                            target_version=f"V{project.root.version}", estimated_minutes="10",
                            estimated_tokens="2000", margin="200")
                before = self.stored()
                # La suspensión bloquea aunque queden tokens. Los dos perfiles siguen conectados en todos los casos.
                for status, available, offered in (("suspended", 1, False), ("suspended", 0, False),
                                                   ("active", 0, False), ("expiring", 0, False),
                                                   ("exhausted", 0, False), ("active", 1, True), ("expiring", 1, True)):
                    detail = f"{language} · {status} · {available}"
                    with (self.ledger(project, ages=(1, 1), status=status, complete=True,
                                      balance=dict(available_tokens=available)),
                          mock.patch.object(views, "start_info", return_value=grant),
                          mock.patch.object(views.ejecucion, "start", side_effect=Rechazo())):
                        pages = (self.html(client.get(self.url("project", project))), self.manage(project, client),
                                 self.html(client.post(self.url("start_research", project), data), 409))
                    for page in pages:
                        self.assertEqual(self.form(page, "start_research", project) is not None, offered, detail)
                        self.assertEqual(text[en] in page, not offered, detail)
                        self.assertIsNone(self.form(page, "project_founders", project), detail)
                        self.assertNotIn(SECRET, page, detail)
                self.assertEqual(self.stored(), before, language)
        self.assertEqual(self.rows(project, "execution.start"), [])

    def test_ensayo_con_cinco_fichas(self):
        """El formulario local exige las cinco fichas y contiene todos los campos que necesita su POST."""
        from servidor.administracion import fundadores as views
        from servidor.agentes import catalogo, fundadores

        project = self.create()
        grant = views.start_info(project, self.owner)
        names = catalogo.profiles().keys()
        required = {"csrfmiddlewaretoken", "period_start", "period_end",
                    *(prefix + name for name in names for prefix in ("identity_", "limit_"))}
        identities = {name: sha256(name.encode()).hexdigest() for name in names}
        text = ("El control local solo se puede configurar con las cinco",
                "The local configuration can only be set up with all five")
        with self.requirements():
            for en, language in enumerate(("es", "en")):
                client = self.login(self.owner, language)
                before = self.stored()
                for complete in (False, True):
                    detail = f"{language} · {complete}"
                    with (self.ledger(project, ages=(1, 1), status="expired", complete=complete),
                          mock.patch.object(views, "start_info", return_value=grant),
                          mock.patch.object(fundadores, "connect") as connect):
                        page = self.manage(project, client)
                        fields = self.form(page, "project_founders", project)
                        self.assertEqual(fields is not None, complete, detail)
                        self.assertEqual(text[en] in page, not complete, detail)
                        self.assertIsNone(self.form(page, "start_research", project), detail)
                        # Dos fichas bastan para el diagnóstico real.
                        self.assertNotIn('data-lectura="fallida"', page, detail)
                        self.assertEqual(self.steps(page)["presence"], "done", detail)
                        if not complete:
                            continue
                        self.assertEqual(set(fields), required, detail)
                        self.assertEqual({name: fields["identity_" + name] for name in names}, identities, detail)
                        # Solo se rellenan los campos que el formulario deja vacíos.
                        fields.update({"limit_" + name: "100" for name in names},
                                      period_start="2030-01-01T00:00", period_end="2030-01-02T00:00")
                        incomplete = {k: v for k, v in fields.items() if k != "limit_Nara"}
                        self.assertEqual(client.post(self.url("project_founders", project), incomplete).status_code, 400)
                        connect.assert_not_called()
                        if en:
                            fields["daily_tokens"] = "700"  # POST histórico explícito.
                        response = client.post(self.url("project_founders", project), fields)
                        self.assertEqual(response.status_code, 302, detail)
                        connect.assert_called_once()
                        sent = connect.call_args.kwargs
                        self.assertEqual(sent["daily_tokens"], 700 if en else fundadores.POR_IDENTIDAD, detail)
                        self.assertEqual(sent["identities"], identities, detail)
                        self.assertEqual(sent["individual"], dict.fromkeys(identities.values(), 100), detail)
                self.assertEqual(self.stored(), before, language)

    def test_contraste_sin_releer(self):
        """El contraste usa la lectura compartida del vínculo y no construye otro libro."""
        from servidor.administracion import activacion_real as real, fundadores as views
        from servidor.agentes import fundadores

        verify = real._vinculo
        project = self.create()

        def unread():
            # AssertionError no figura entre los errores que captura el portal.
            return mock.patch.object(fundadores, "_Book", side_effect=AssertionError("El contraste releyó el libro"))

        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
            saved = self.rows(project, "real.config")[-1]
            with self.link_check(verify):
                # _vinculo conserva sus validaciones sobre la lectura recibida.
                for changes, expected in (
                        ({}, ("done", "")),
                        (dict(fund=dict(daily_tokens=20001)), ("changed", "connection_changed")),
                        (dict(fund=dict(included_only=False)), ("unchecked", "cannot_prevent_top_up")),
                        (dict(link=dict(period_start=1)), ("unchecked", "fund_not_configured")),
                        (dict(linked=False), ("unchecked", "project_profiles_missing"))):
                    with self.ledger(project, **changes):
                        link = views._linked_fund(project.pk)
                        with unread() as book:
                            self.assertEqual(views._contrast(project, saved, link), expected, changes)
                        book.assert_not_called()
                with self.ledger(project), unread() as book:
                    self.assertEqual(views._contrast(project, saved, None), ("unchecked", ""))
                book.assert_not_called()

                # También durante el diagnóstico completo de la página.
                contrast, results = views._contrast, []

                def guarded(*args):
                    with unread():
                        results.append(contrast(*args))
                    return results[-1]

                with (self.ledger(project, ages=(1, 1), fund=dict(daily_tokens=20001)),
                      mock.patch.object(views, "_contrast", guarded)):
                    self.assertEqual(self.info(project)["limits"], "changed")
                self.assertEqual(set(results), {("changed", "connection_changed")})

    def test_ausencia_exige_lectura(self):
        """Sin control durante el diagnóstico, un fallo posterior del vínculo no acredita la ausencia."""
        from servidor.administracion import fundadores as views
        from servidor.agentes import fundadores

        project = self.create()
        self.assertEqual(fundadores.summary(user=self.owner)["status"], "unconfigured")

        def check(code, *posts, status="unconfigured"):
            """code es el motivo de la página y de la alerta. El resumen indica status y el vínculo no se lee."""
            fund = "unchecked" if status == "unconfigured" else status
            summary = self.resumen(status)
            for en, language in enumerate(("es", "en")):
                client = self.login(self.owner, language)
                before = self.real_rows(project)
                for error in (ValueError(SECRET), PermissionError(SECRET)):
                    with (mock.patch.object(fundadores, "summary", return_value=summary),
                          mock.patch.object(views, "_linked_fund", side_effect=error)):
                        pages = {name: self.html(client.get(self.url(name, project)))
                                 for name in ("project", "project_founders")}
                        token = self.form(pages["project_founders"], "language")["csrfmiddlewaretoken"]
                        data = dict(
                            connect_real=portal.LIMITS,
                            prepare_real=dict(event_id=project.root_id, target_version=f"V{project.root.version}",
                                              **portal.ESTIMATES))
                        for name in posts:
                            page = self.html(client.post(self.url(name, project),
                                                         dict(data[name], csrfmiddlewaretoken=token)), 409)
                            self.assertEqual(ALERT.findall(page), [views.REAL_REASONS[code][en]],
                                             f"{language} · {name} · {status}")
                            pages["POST " + name] = page
                    for name, page in pages.items():
                        detail = f"{language} · {name} · {status} · {type(error).__name__}"
                        steps = self.steps(page)
                        self.assertEqual((steps["fund"], steps["presence"], steps["permission"]),
                                         (fund, "unchecked", "waiting"), detail)
                        self.assertIn(views.REAL_GUIDE["fund", fund][en], page, detail)
                        self.assertIn(f"<code>{code}</code>", page, detail)
                        for wrong in (SECRET, views.REAL_GUIDE["fund", "absent"][en],
                                      views.REAL_REASONS["fund_not_configured"][en],
                                      views.REAL_REASONS["project_profiles_missing"][en]):
                            self.assertNotIn(wrong, page, detail)
                        if fund == "unchecked":
                            self.assertEqual(SHEET.findall(page) + CONNECTION.findall(page), [], detail)
                        for form in ("connect_real", "prepare_real", "start_real"):
                            self.assertIsNone(self.form(page, form, project), f"{detail} · {form}")
                self.assertEqual(self.real_rows(project), before, language)

        with self.requirements(present=False):
            check("presence_unchecked", "connect_real", "prepare_real")
        with self.requirements():
            check("fund_unchecked", "prepare_real")
            # Un resumen vencido o suspendido conserva su prioridad.
            for status in ("expired", "suspended"):
                check("fund_" + status, "prepare_real", status=status)
            self.assertEqual(self.connect(project).status_code, 302)
        # El control de gasto niega el fondo, pero la página no pudo confirmarlo.
        for code in ("fund_not_configured", "project_profiles_missing"):
            with self.requirements(fund=code):
                check("fund_unchecked", "prepare_real")
                # Con una lectura concluyente sí se declara la ausencia.
                self.assertEqual(self.info(project)["fund"], "absent")
                self.assertIn(f"<code>{code}</code>", self.manage(project))
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])

    def test_topes_con_permiso(self):
        """Con el permiso vigente, unos topes discrepantes no remiten al formulario oculto."""
        from servidor.administracion.fundadores import REAL_GUIDE

        project = self.create()
        with self.requirements() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            confirmation = self.prepare(project)
            self.assertEqual(self.client.post(self.url("start_real", project), confirmation).status_code, 302)
            current = real._presentes

            def replaced(item, moment):
                return [dict(entry, agent_id=sha256(("otra " + entry["name"]).encode()).hexdigest())
                        for entry in current(item, moment)]

            with mock.patch.object(real, "_presentes", replaced):
                for en, language in enumerate(("es", "en")):
                    client = self.login(self.owner, language)
                    for name in ("project", "project_founders"):
                        page = self.html(client.get(self.url(name, project)))
                        detail = f"{language} · {name}"
                        steps = self.steps(page)
                        self.assertEqual((steps["limits"], steps["permission"]), ("changed", "done"), detail)
                        self.assertIn(REAL_GUIDE["limits", "changed_held"][en], page, detail)
                        self.assertNotIn(REAL_GUIDE["limits", "changed"][en], page, detail)
                        self.assertIsNone(self.form(page, "connect_real", project), detail)
                    # page es la de gestión, la única con el formulario de revocación.
                    self.assertIsNotNone(self.form(page, "revoke_real", project), language)

    def test_topes_con_diagnostico_interrumpido(self):
        """Si se interrumpe el diagnóstico, ni la guía ni la ficha deben pedir que se guarden topes."""
        from django.utils import translation
        from servidor.administracion import activacion_real as real, fundadores as views

        project = self.create()
        verify = real._vinculo
        with self.requirements():
            for limits in ("pending", "changed"):
                if limits == "changed":
                    self.assertEqual(self.connect(project).status_code, 302)
                for en, language in enumerate(("es", "en")):
                    # El libro permite contrastar los topes por separado, incluso si falla la lectura
                    # de la vigencia al final del diagnóstico. Ningún permiso está pendiente de revocar.
                    with (self.link_check(verify), self.ledger(project, ages=(1, 1), fund=dict(daily_tokens=20001)),
                          translation.override(language),
                          mock.patch.object(real, "_vigente", side_effect=ValueError(SECRET))):
                        info = views.real_info(project, self.owner)
                    self.assertEqual((info["block"], info["online"], info["ready"]), ("", False, False))
                    client = self.login(self.owner, language)
                    with mock.patch.object(views, "real_info", lambda *_, info=info: info):
                        for name in ("project", "project_founders"):
                            detail = f"{language} · {name} · {limits}"
                            page = self.html(client.get(self.url(name, project)))
                            steps = self.steps(page)
                            self.assertEqual((steps["presence"], steps["limits"], steps["permission"]),
                                             ("done", limits, "waiting"), detail)
                            self.assertIn(views.REAL_GUIDE["limits", limits + "_retry"][en], page, detail)
                            self.assertIn('data-topes="retry"', page, detail)
                            self.assertIn(("Vuelve a pulsar Preparar lanzamiento", "Select Prepare launch again")[en],
                                          SHEET.search(page).group(1), detail)
                            for wrong in (SECRET, views.REAL_GUIDE["limits", limits][en], 'data-topes="save"',
                                          ("Después guarda los mismos valores", "Then save the same values")[en]):
                                self.assertNotIn(wrong, page, detail)
                            for action in ("connect_real", "prepare_real", "start_real"):
                                self.assertIsNone(self.form(page, action, project), f"{detail} · {action}")
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])

    def test_tarifa(self):
        project = self.create()
        with self.requirements(fund="rates_unverified"):
            self.assertEqual(self.connect(project).status_code, 302)
            page = self.manage(project)
            self.assertEqual(self.steps(page)["rates"], "pending")
            self.assertIn("Tarifa pendiente", page)
            self.assertIsNone(self.form(page, "prepare_real", project))
        for code in ("rate_limited", *UNKNOWN_RATES):
            with self.requirements(fund=code):
                page = self.manage(project)
                self.assertEqual(self.steps(page)["rates"], "unchecked")
                self.assertNotIn("Tarifa pendiente", page)

    def test_fondos(self):
        from servidor.agentes import catalogo

        project = self.create()

        def state(**changes):
            with self.ledger(project, **changes):
                steps = self.info(project)
                return steps["fund"], steps["rates"]

        # Sin topes guardados, un periodo sin fin, vencido o futuro no acredita el fondo, tampoco
        # si a la vez queda pendiente la tarifa. El fin es exclusivo.
        periods = (dict(fund=dict(period_end=None)), dict(period=(86400, 0)), dict(period=(86400, -3600)),
                   dict(period=(-3600, 86400)))
        # Tampoco lo acredita sin los topes o las identidades, o con valores no válidos.
        identities = {name: sha256(name.encode()).hexdigest() for name in catalogo.FOUNDERS}
        atlas, nara = identities["Atlas"], identities["Nara"]
        invalid_limits = (
            *(dict(missing=(key,)) for key in ("daily_tokens", "individual")),
            # 8999 no cubre el tope individual de Atlas.
            *(dict(fund=dict(daily_tokens=value)) for value in (None, 0, -1, True, "20000", 8999)),
            *(dict(fund=dict(individual=value)) for value in (
                None, {}, {atlas: 9000}, {nara: 8000}, dict(Atlas=9000, Nara=8000))),
            *(dict(fund=dict(individual={atlas: 9000, nara: value})) for value in (None, 0, -1, True, "8000", 20001)))
        invalid_identities = (
            dict(missing=("identities",)),
            *(dict(fund=dict(identities=value)) for value in (
                None, {}, dict(Atlas=atlas, Nara=nara), dict(identities, Nara=atlas), dict(identities, Nara=None))))
        # El inicio del vínculo exige un entero estricto. Un decimal equivalente no lo acredita.
        start = int(time.time()) - 86400
        exact = dict(fund=dict(period_start=start), link=dict(period_start=start))
        periods += (dict(exact, link=dict(period_start=float(start))),)
        for code, rates in (("", "done"), ("rates_unverified", "pending")):
            with self.requirements(fund=code):
                self.assertEqual(state(), ("done", rates))
                self.assertEqual(state(**exact), ("done", rates))
                for changes in (*periods, *invalid_limits, *invalid_identities):
                    self.assertEqual(state(**changes), ("unverified", rates), f"{code!r} · {changes}")
        # Tampoco se ofrece guardar los topes, aunque los dos perfiles estén presentes.
        with self.requirements():
            self.assertEqual(self.offered(project), (True, False, "not_connected"))
            for changes in (*invalid_limits, dict(fund=dict(included_micros=0))):
                self.assertEqual(self.offered(project, **changes), (False, False, "fund_incomplete"), changes)
            for changes in (*periods, *invalid_identities, dict(linked=False)):
                self.assertEqual(self.offered(project, presence="unchecked", **changes),
                                 (False, False, "fund_incomplete"), changes)
            # Un resumen que niega el fondo no oculta el que contiene el libro. offered revisa los dos idiomas.
            for changes in (*invalid_limits, dict(fund=dict(included_micros=0))):
                self.assertEqual(self.offered(project, status="unconfigured", **changes),
                                 (False, False, "fund_incomplete"), changes)
            self.assertEqual(self.offered(project, status="unconfigured"), (False, False, "fund_unchecked"))
            # Sin ningún fondo en el libro se conserva el canal previo.
            self.assertIsNotNone(self.form(self.manage(project), "connect_real", project))
        with self.requirements(fund="fund_not_configured"):
            # La ausencia exige que ni el resumen ni el libro contengan un fondo.
            self.assertEqual(self.info(project)["fund"], "absent")
            self.assertEqual(state(status="unconfigured")[0], "unchecked")
            self.assertEqual(state(status="expired")[0], "expired")
            self.assertEqual(state(status="suspended")[0], "suspended")
            self.assertEqual(state(fund=dict(included_micros=0))[0], "local")
            self.assertEqual(state(linked=False)[0], "unlinked")
            self.assertEqual(state(), ("blocked", "unchecked"))
        # Un código desconocido o de saldo nunca da el fondo por preparado.
        for code in ("codigo_ficticio_desconocido", "token_limit", SECRET, *UNKNOWN_RATES):
            with self.requirements(fund=code):
                self.assertEqual(state(), ("unverified", "unchecked"))
        with self.requirements(fund="rates_unverified"):
            self.assertEqual(state(), ("done", "pending"))
        # Sin topes guardados aún no se puede contrastar todo el vínculo. Se exige evidencia del libro.
        with self.requirements():
            self.assertEqual(state(), ("done", "done"))
            for changes in (dict(fund=dict(included_only=False)), dict(fund=dict(included_micros=None)),
                            dict(link=dict(project_id="otro-ficticio")), dict(link=dict(period_start=1))):
                self.assertEqual(state(**changes)[0], "unverified")
            with self.ledger(project), mock.patch.object(catalogo, "validate_rates", side_effect=ValueError(SECRET)):
                self.assertEqual(self.info(project)["rates"], "pending")

    def test_fondo_vencido_tras_diagnostico(self):
        """Un resumen vencido o suspendido prevalece sobre el diagnóstico favorable anterior."""
        from servidor.administracion import activacion_real as real, fundadores as views

        project = self.create()
        grant = views.start_info(project, self.owner)
        forms = ("connect_real", "prepare_real", "start_real")

        @contextmanager
        def summary(status):
            # El libro contiene el mismo periodo que el resumen vencido o suspendido.
            with (self.ledger(project, ages=(1, 1), status=status),
                  mock.patch.object(views, "start_info", return_value=grant)):
                yield

        def check(status, permission):
            """Páginas completas, con el control de gasto y el vínculo todavía favorables."""
            for en, language in enumerate(("es", "en")):
                client = self.login(self.owner, language)
                for name in ("project", "project_founders"):
                    page = self.html(client.get(self.url(name, project)))
                    detail = f"{language} · {name} · {status}"
                    self.assertEqual(self.steps(page), dict(fund=status, rates="unchecked", presence="done",
                                                            limits="unchecked", permission=permission), detail)
                    self.assertIn(views.REAL_GUIDE["fund", status][en], page, detail)
                    self.assertNotIn(views.REAL_GUIDE["fund", "done"][en], page, detail)
                    self.assertIn(f"<code>fund_{status}</code>", page, detail)
                    self.assertIn(views.REAL_REASONS["fund_" + status][en], page, detail)
                    for form in forms:
                        self.assertIsNone(self.form(page, form, project), f"{detail} · {form}")
                # page es la de gestión, la única con el formulario de revocación.
                self.assertEqual(self.form(page, "revoke_real", project) is not None, permission == "done", language)

        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
            fields = dict(self.form(self.manage(project), "prepare_real", project), **portal.ESTIMATES)
            for status in ("expired", "suspended"):
                # Primera lectura favorable y segunda contradictoria.
                self.assertEqual(self.info(project)["fund"], "done")
                with summary(status):
                    check(status, "waiting")
                    before = self.stored()
                    page = self.html(self.client.post(self.url("prepare_real", project), fields), 409)
                    self.assertIsNone(self.form(page, "start_real", project))
                    self.assertEqual(ALERT.findall(page), [views.REAL_REASONS["fund_" + status][0]])
                    self.assertEqual(self.stored(), before, status)
                    # Una previsión excesiva conserva su propio código y tampoco se guarda.
                    page = self.html(self.client.post(self.url("prepare_real", project),
                                                      dict(fields, real_tokens="8000")), 400)
                    self.assertEqual(ALERT.findall(page), [
                        f"{views.REAL_REASONS['estimates'][0]} {views.REAL_REASONS['fund_' + status][0]}"])
                    self.assertEqual(self.stored(), before, status)
                with self.ledger(project, ages=(1, 1), status=status):
                    info = views.real_info(project, self.owner)
                    self.assertEqual((info["ready"], info["online"], info["reason"]), (False, False, "fund_" + status))
                    # Con un motivo propio del proyecto tampoco se da el fondo por preparado.
                    with mock.patch.object(real, "project_state", lambda *_, **__: "paused"):
                        info = views.real_info(project, self.owner)
                    self.assertEqual((info["ready"], info["online"], info["reason"]), (False, False, "paused"))
                    steps = {step["key"]: step["state"] for step in info["guide"]}
                    self.assertEqual((steps["fund"], steps["rates"], steps["limits"]), (status, "unchecked", "unchecked"))
            self.assertEqual(self.rows(project, "real.permit"), [])
            # Un permiso ya concedido conserva su diagnóstico y se puede revocar.
            confirmation = self.prepare(project)
            self.assertEqual(self.client.post(self.url("start_real", project), confirmation).status_code, 302)
            for status in ("expired", "suspended"):
                with summary(status):
                    check(status, "done")

    def test_resumen_compartido(self):
        """Dos respuestas consecutivas contradictorias del resumen no mezclan bloqueos y formularios."""
        from servidor.administracion import fundadores as views
        from servidor.agentes import fundadores

        project = self.create()
        grant = views.start_info(project, self.owner)
        good = self.resumen(available_tokens=1)
        unread = ('data-lectura="fallida"',) * 2
        # Respuesta, estado del fondo y señal propia de la página de gestión y de la del proyecto.
        cases = (
            (self.resumen("expired", available_tokens=1), "expired", ("Periodo vencido", "Period expired"),
             ("configura los fundadores y los límites por modelo", "configure the founders and their model limits")),
            (dict(good, status="suspended", suspended=True), "suspended", ("Control suspendido", "Configuration suspended"),
             ("El inicio está bloqueado", "Starting is blocked")),
            (ValueError(SECRET), "unchecked", unread, unread),
            (KeyError(SECRET), "unchecked", unread, unread))

        @contextmanager
        def summary(*answers):
            pending = list(answers)

            def answer(**_):
                # La última respuesta se repite si hay más consultas.
                result = pending.pop(0) if len(pending) > 1 else pending[0]
                if isinstance(result, Exception):
                    raise result
                return result

            # El libro contiene el mismo periodo que la primera respuesta, la única que debe usar la página.
            first = answers[0]
            status = "active" if isinstance(first, Exception) else first["status"]
            with (self.ledger(project, ages=(1, 1), status=status),
                  mock.patch.object(views, "start_info", return_value=grant),
                  mock.patch.object(fundadores, "summary", answer)):
                yield

        def check(page, state, sign, detail):
            """Todas las señales de la página proceden de la misma lectura. Devuelve si hay bloqueo."""
            fund = self.steps(page)["fund"]
            self.assertIn(fund, ("done", state), detail)
            blocked = fund != "done"
            self.assertEqual(sign in page, blocked, detail)
            self.assertEqual(f"<code>fund_{state}</code>" in page, blocked, detail)
            self.assertNotIn(SECRET, page, detail)
            return blocked

        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
            for permit in (False, True):
                if permit:
                    confirmation = self.prepare(project)
                    self.assertEqual(self.client.post(self.url("start_real", project), confirmation).status_code, 302)
                for bad, state, managed, shown in cases:
                    for en, language in enumerate(("es", "en")):
                        client = self.login(self.owner, language)
                        token = self.form(self.manage(project, client), "language")["csrfmiddlewaretoken"]
                        fields = dict(csrfmiddlewaretoken=token, event_id=project.root_id,
                                      target_version=f"V{project.root.version}", **portal.ESTIMATES)
                        for answers, blocked in (((good, bad), False), ((bad, good), True)):
                            detail = f"{language} · {state} · {blocked} · {permit}"
                            with summary(*answers):
                                page = self.manage(project, client)
                            self.assertIs(check(page, state, managed[en], detail), blocked, detail)
                            for name in ("connect_real", "prepare_real"):
                                self.assertEqual(self.form(page, name, project) is not None,
                                                 not blocked and not permit, f"{detail} · {name}")
                            # La revocación no depende del fondo.
                            self.assertEqual(self.form(page, "revoke_real", project) is not None, permit, detail)
                            with summary(*answers):
                                page = self.html(client.get(self.url("project", project)))
                            check(page, state, shown[en], detail)
                            # Preparar consulta el resumen antes de escribir y otra vez al mostrar la confirmación.
                            # Un rechazo solo usa la primera lectura.
                            with summary(*(answers if blocked else (good, good, bad))):
                                response = client.post(self.url("prepare_real", project), fields)
                            page = self.html(response, 409 if blocked else 200)
                            self.assertIs(check(page, state, managed[en], detail), blocked, detail)
                            self.assertEqual(self.form(page, "start_real", project) is not None,
                                             not blocked and not permit, detail)
                            self.assertEqual(self.form(page, "revoke_real", project) is not None, permit, detail)
            # Retirar el permiso sigue siendo posible con el fondo ilegible.
            with summary(ValueError(SECRET)):
                fields = self.form(self.manage(project), "revoke_real", project)
                self.assertEqual(self.client.post(self.url("revoke_real", project), fields).status_code, 302)
        self.assertEqual(len(self.rows(project, "real.permit")), 1)
        self.assertEqual(len(self.rows(project, "real.revoke")), 1)

    def test_aviso_del_ensayo(self):
        """El aviso de inferencia simulada se identifica como propio del ensayo, no del control real."""
        project = self.create()
        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
            for language, title, notice, scope in (
                    ("es", "Ensayo local", "Sin inferencia de pago. Disponibilidad del proveedor desconocida", "no describe el control del modo real"),
                    ("en", "Local simulation", "No paid inference. Provider availability unknown", "does not describe the real-mode configuration")):
                page = self.manage(project, self.login(self.owner, language))
                self.assertEqual(self.steps(page)["fund"], "done")
                notes = re.findall(r'<p class="hint" data-aviso="ensayo">(.*?)</p>', page, re.DOTALL)
                self.assertEqual(len(notes), 1, language)
                self.assertTrue(notes[0].startswith(f"<strong>{title}</strong>"), language)
                self.assertIn(scope, notes[0])
                self.assertIn(notice, notes[0])
                self.assertEqual(page.count(notice), 1, language)
                self.assertNotRegex(notes[0], r'(?i)\b(?:credits?|créditos?)\b')

    def test_topes(self):
        project = self.create()
        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
            for language, shared, field, old in (
                    ("es", "Límite diario compartido entre los cinco fundadores",
                     "Tokens diarios compartidos entre los cinco fundadores", "conjunto"),
                    ("en", "Daily limit shared by all five founders",
                     "Daily tokens shared by all five founders", "for both")):
                client = self.login(self.owner, language)
                page = self.manage(project, client)
                self.assertNotIn(shared, page)
                self.assertNotIn(field, page)
                for name in ('Atlas', 'Nara'):
                    self.assertIn(f'name="real_limit_{name}"', page)
                for name in ('real_daily_tokens', 'daily_tokens'):
                    self.assertNotIn(f'name="{name}"', page)
                for html in (page, self.html(client.get(self.url("project", project)))):
                    self.assertNotIn(shared, html)
                    self.assertNotIn(("Límite diario " if language == "es" else "Daily limit ") + old, html)

    def test_conexion_por_perfil(self):
        project = self.create()
        with self.requirements():
            fields = self.form(self.manage(project), "connect_real", project)
            fields.update(real_limit_Atlas="9000", real_limit_Nara="8000")
            self.assertEqual(self.client.post(self.url("connect_real", project), fields).status_code, 302)
            row, = self.real_rows(project)
            self.assertEqual(row.kind, "real.config")
            self.assertEqual(sorted(row.data["individual"].values()), [8000, 9000])
            from servidor.administracion.configuracion import POR_IDENTIDAD
            self.assertEqual(row.data["daily_tokens"], POR_IDENTIDAD)
            with self.ledger(project, ages=(1, 1), fund=dict(daily_tokens=POR_IDENTIDAD),
                             balance=dict(daily_founder_tokens=None, available_tokens=9000)):
                page = self.manage(project)
                self.assertEqual(self.steps(page)["fund"], "done")
                self.assertEqual(self.steps(page)["limits"], "done")
                self.assertIsNotNone(self.form(page, "prepare_real", project))

    def test_ingles(self):
        from django.core.cache import cache

        project = self.create()
        english = self.login(self.owner, "en")
        with self.requirements(fund="rates_unverified"):
            self.assertEqual(self.connect(project).status_code, 302)
            page = self.manage(project, english)
            for text in ("Steps for real mode", "There is no configuration yet", "Rates pending",
                         "You can authorize P1 once nothing is blocked"):
                self.assertIn(text, page)
            self.assertNotIn("Pasos para el modo real", page)
        with self.requirements():
            self.assertIn("Your permission is missing", self.manage(project, english))
            cache.clear()
            page = self.html(english.get(self.url("project", project)))
            self.assertIn("Both profiles still need to connect", page)

    def test_textos(self):
        from servidor.administracion.fundadores import REAL_GUIDE, REAL_STEPS

        self.assertEqual({key for key, _ in REAL_GUIDE}, set(REAL_STEPS))
        for language in (0, 1):
            texts = [pair[language] for pair in REAL_GUIDE.values()]
            self.assertTrue(all(texts))
            self.assertEqual(len(set(texts)), len(texts))

    def test_get_sin_efectos(self):
        from servidor.administracion import activacion_real as real
        from servidor.agentes import fundadores

        project = self.create()
        clients = [self.client, self.login(self.owner, "en")]
        before = self.stored()
        with self.requirements():
            with (mock.patch.object(real, "registrar_presencia") as register,
                  mock.patch.object(real, "conectar") as connect,
                  mock.patch.object(real, "preparar_inicio") as prepare,
                  mock.patch.object(real, "iniciar") as start,
                  mock.patch.object(fundadores, "connect") as fund):
                for client in clients:
                    for name in ("project", "project_founders"):
                        self.steps(self.html(client.get(self.url(name, project))))
                for action in (register, connect, prepare, start, fund):
                    action.assert_not_called()
        self.assertEqual(self.stored(), before)

    def test_sin_secretos(self):
        project = self.create()
        with self.requirements(fund=SECRET) as real:
            self.assertEqual(self.connect(project).status_code, 302)
            for name in ("project", "project_founders"):
                page = self.html(self.client.get(self.url(name, project)))
                self.assertNotIn(SECRET, page)
                self.assertIn("requirement_missing", page)
            with mock.patch.object(real, "_comprobar_fondo", side_effect=ValueError(SECRET)):
                for name in ("project", "project_founders"):
                    page = self.html(self.client.get(self.url(name, project)))
                    self.assertNotIn(SECRET, page)
                    self.steps(page)
            # Otra cuenta administradora no recibe la guía privada.
            other = self.login(self.other)
            for name in ("project", "project_founders"):
                self.assertNotIn('id="real-guia"', self.html(other.get(self.url(name, project))))

    def test_maximos_privados(self):
        """Los máximos se muestran incluso sin control. Una lectura inválida no pasa a la plantilla."""
        from servidor.agentes import fundadores

        project = self.create()
        with self.requirements():
            for language, label in (("es", "Control sin comprobar"), ("en", "Configuration not checked")):
                client = self.login(self.owner, language)
                before = self.stored()
                for status in ("unconfigured", "active"):
                    summary = self.resumen(status)
                    for key, marker in (("max_sessions", SECRET), ("max_credits", MARKER)):
                        with mock.patch.object(fundadores, "summary", return_value=dict(summary, **{key: marker})):
                            for name in ("project", "project_founders"):
                                response = client.get(self.url(name, project))
                                page = self.html(response)
                                self.assertNotIn(marker, page)
                                self.assertEqual(self.steps(page)["fund"], "unchecked")
                                if name == "project_founders":
                                    self.assertIn(label, page)
                                    self.assertIsNone(response.context["balance"])
                self.assertEqual(self.stored(), before)

    def test_topes_privados(self):
        """Alterar solo la lectura de la conexión, sin escribir datos inválidos en el libro."""
        project = self.create()
        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
            saved, = self.rows(project, "real.config")
            model = type(saved)
            from_db = model.from_db
            uid = saved.data["profiles"]["Atlas"]

            def read(*args, **kwargs):
                row = from_db(*args, **kwargs)
                if row.pk == saved.pk:
                    row.data = dict(saved.data, **change)
                return row

            for language in ("es", "en"):
                client = self.login(self.owner, language)
                before = self.stored()
                for change in (dict(daily_tokens=SECRET),
                               dict(individual={**saved.data["individual"], uid: MARKER})):
                    with mock.patch.object(model, "from_db", side_effect=read):
                        for name in ("project", "project_founders"):
                            page = self.html(client.get(self.url(name, project)))
                            self.assertEqual(self.steps(page)["limits"], "changed")
                            self.assertNotIn(SECRET, page)
                            self.assertNotIn(MARKER, page)
                            self.assertIsNone(self.form(page, "prepare_real", project))
                            if name == "project_founders":
                                fields = self.form(page, "connect_real", project)
                                self.assertNotIn("real_daily_tokens", fields)
                                self.assertEqual([fields["real_limit_" + name] for name in ("Atlas", "Nara")], ["", ""])
                self.assertEqual(self.stored(), before)

    def test_valores_rechazados(self):
        """Un error permite corregir los importes válidos sin reflejar marcadores privados."""
        project = self.create()
        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
            for language in ("es", "en"):
                client = self.login(self.owner, language)
                page = self.manage(project, client)
                before = self.stored()
                for name, changes, keep in (
                        ("project_founders", dict(period_start=MARKER, daily_tokens=SECRET, limit_Nara="125"),
                         "limit_Nara"),
                        ("connect_real", dict(portal.LIMITS, real_daily_tokens=MARKER, real_limit_Atlas=SECRET),
                         "real_limit_Nara"),
                        ("prepare_real", dict(portal.ESTIMATES, real_tokens=SECRET, real_margin=MARKER),
                         None),
                        ("prepare_real", dict(portal.ESTIMATES, real_minutes=SECRET, real_margin=MARKER),
                         "real_tokens")):
                    fields = dict(self.form(page, name, project), **changes)
                    rejected = self.html(client.post(self.url(name, project), fields), 400)
                    self.assertNotIn(SECRET, rejected)
                    self.assertNotIn(MARKER, rejected)
                    corrected = self.form(rejected, name, project)
                    if name == "prepare_real":
                        self.assertNotIn("real_minutes", corrected)
                        self.assertNotIn("real_margin", corrected)
                    if keep is None:
                        self.assertEqual(corrected["real_tokens"], "33600")
                    else:
                        self.assertEqual(corrected[keep], fields[keep])
                self.assertEqual(self.stored(), before)

    def test_marcador_con_formato(self):
        """Tener formato de código no basta para llegar a la página."""
        from servidor.administracion import fundadores as views

        self.assertEqual(views._closed_code(MARKER), MARKER)
        self.assertNotIn(MARKER, views.PUBLIC_CODES)
        project = self.create()
        with self.requirements(fund=MARKER) as real:
            self.assertEqual(self.connect(project).status_code, 302)

            def check():
                for language in ("es", "en"):
                    client = self.login(self.owner, language)
                    for name in ("project", "project_founders"):
                        page = self.html(client.get(self.url(name, project)))
                        self.assertNotIn(MARKER, page)
                        self.assertIn("<code>requirement_missing</code>", page)
                        self.assertNotEqual(self.steps(page)["fund"], "done")

            check()
            for error in (PermissionError, ValueError):
                with mock.patch.object(real, "_comprobar_fondo", side_effect=error(MARKER)):
                    check()
            # Tampoco el rechazo de un POST muestra el código interno.
            with mock.patch.object(real, "conectar", side_effect=PermissionError(MARKER)):
                self.assertNotIn(MARKER, self.html(self.connect(project), 409))

    def test_diagnostico_privado(self):
        """Un texto privado con aspecto de código no llega a la página por ninguna vía."""
        from servidor.administracion import activacion_real as real, fundadores as views
        from servidor.administracion.proyectos import NotAuthorized

        project = self.create()
        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
            fields = dict(self.form(self.manage(project), "prepare_real", project), **portal.ESTIMATES)
            confirmation = self.prepare(project)

            def check(code):
                # El texto llega como reason devuelto, también cuando nació en una excepción.
                self.assertEqual(real.estado(project.pk, user=self.owner)["reason"], code)
                for language, text in (("es", "Falta un requisito del modo real"),
                                       ("en", "A real-mode requirement is missing")):
                    client = self.login(self.owner, language)
                    for name in ("project", "project_founders"):
                        page = self.html(client.get(self.url(name, project)))
                        self.assertNotIn(code, page)
                        self.assertIn("<code>requirement_missing</code>", page)
                        self.assertIn(text, page)
                        self.assertNotEqual(self.steps(page)["fund"], "done")
                        self.assertIsNone(self.form(page, "prepare_real", project))
                for name, data in (("prepare_real", fields), ("start_real", confirmation)):
                    page = self.html(self.client.post(self.url(name, project), data), 409)
                    self.assertNotIn(code, page)
                    self.assertEqual(ALERT.findall(page), [
                        "Falta un requisito del modo real. Revisa el estado del proyecto y el ejecutor privado."])

            for code in PRIVATE:
                self.assertNotIn(code, views.PUBLIC_CODES)
                with mock.patch.object(real, "_comprobar_fondo", lambda *_: dict(ready=False, reason=code)):
                    check(code)
                # _diagnostico convierte esta excepción en reason.
                with mock.patch.object(real, "_vinculo", side_effect=NotAuthorized(code)):
                    check(code)
        # Solo queda la preparación inicial. Ningún rechazo escribe otra ni concede un permiso.
        self.assertEqual([row.kind for row in self.rows(project, "real.intent", "real.permit")], ["real.intent"])

    def test_diagnostico_publico(self):
        """Solo se publican los códigos enumerados y, en la ruta local, los dos de ensayo."""
        from servidor.administracion import fundadores as views

        # Los códigos de ensayo se mantienen aparte del contrato público.
        self.assertFalse([code for code in views.PUBLIC_CODES if "ficticio" in code or "ficticia" in code])
        project = self.create()
        code = "requisito_ficticio_nuevo"
        with self.requirements(fund=code) as real:
            self.assertEqual(self.connect(project).status_code, 302)
            for language in (0, 1):
                client = self.login(self.owner, ("es", "en")[language])
                page = self.manage(project, client)
                self.assertIn(f"<code>{code}</code>", page)
                self.assertIn(("Falta un requisito del modo real", "A real-mode requirement is missing")[language], page)
                self.assertNotEqual(self.steps(page)["fund"], "done")
                self.assertIsNone(self.form(page, "prepare_real", project))
            with mock.patch.object(real, "_comprobar_fondo", side_effect=PermissionError(code)):
                page = self.manage(project)
                self.assertNotIn(code, page)
                self.assertIn("<code>requirement_missing</code>", page)
            # Una excepción con un código del proyecto tampoco confirma esa causa.
            with mock.patch.object(real, "_comprobar_fondo", side_effect=PermissionError("profiles_offline")):
                self.assertIn("<code>budget_blocked</code>", self.manage(project))
        for wrong in (MARKER, SECRET, "palabra", "con_cifra_1", "Con_Mayuscula", "a" * 17 + "_larga",
                      "una_dos_tres_cuatro_cinco_seis", "salto_final\n", "dato_noficticio_nuevo",
                      "dato_ficticio_nuevo\n", *PRIVATE):
            self.assertEqual(views._public_code(wrong, False, reported=True), "requirement_missing", repr(wrong))
        # Los códigos de ensayo son una enumeración exacta, sin semejanzas ni variantes.
        self.assertEqual(views.SIMULATED_CODES, {"dato_ficticio_pendiente", code})
        for simulated in views.SIMULATED_CODES:
            self.assertEqual(views._public_code(simulated, False, reported=True), simulated)
            self.assertEqual(views._public_code(simulated, False), "requirement_missing")
            for wrong in (simulated + "_x", "x_" + simulated, simulated + "\n", simulated.upper()):
                self.assertEqual(views._public_code(wrong, False, reported=True), "requirement_missing", repr(wrong))
        # Fuera de la ruta local tampoco se publican. Los códigos públicos, sí.
        for value in (None, "", "0", "true"):
            with mock.patch.dict(os.environ):
                os.environ.pop("LA_HORDA_SOLO_FICTICIOS", None)
                if value is not None:
                    os.environ["LA_HORDA_SOLO_FICTICIOS"] = value
                for simulated in views.SIMULATED_CODES:
                    self.assertEqual(views._public_code(simulated, False, reported=True), "requirement_missing",
                                     repr(value))
                for public in ("token_limit", "rates_unverified", "fund_not_configured"):
                    self.assertEqual(views._public_code(public, False, reported=True), public)

    def test_ensayo_conservado(self):
        project = self.create()
        page = self.html(self.client.get(self.url("project", project)))
        self.assertIn(f"./piloto fundadores --proyecto {project.pk}", page)
        fields = self.form(self.manage(project), "project_founders", project)
        self.assertIsNotNone(fields)
        self.assertLessEqual({"period_start", "period_end", "identity_Atlas", "limit_Nara"},
                             set(fields))
        self.assertFalse(any(name.startswith("real_") for name in fields))


def _hijo(directory):
    """Mismo aislamiento, vigilancia de red e informe que las pruebas del portal."""
    with mock.patch.object(portal, "Casos", Casos):
        portal._hijo(Path(directory))


def _ejecutar_hijo():
    with tempfile.TemporaryDirectory(prefix="horda-f04-") as name:
        directory = Path(name).resolve()
        try:
            process = subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", CHILD,
                 str(ROOT), str(directory), *portal._rutas()],
                cwd=directory, env=portal._entorno(directory), stdin=subprocess.DEVNULL, capture_output=True,
                text=True, encoding="utf-8", errors="replace", timeout=portal.TIMEOUT)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"El proceso de prueba superó {portal.TIMEOUT} segundos\n"
                               + portal._texto(exc.stdout) + portal._texto(exc.stderr)) from None
        path = directory / portal.RESULT
        if process.returncode or not path.is_file():
            raise RuntimeError(f"El proceso de prueba no terminó · código {process.returncode}\n"
                               f"{process.stdout}{process.stderr}")
        return json.loads(path.read_text(encoding="utf-8"))


class OrientacionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with mock.patch.dict(os.environ, dict.fromkeys(portal.FOREIGN_NAMES, portal.FOREIGN)):
            cls.result = _ejecutar_hijo()
        for key, detail in cls.result["failures"].items():
            if not key.startswith("test_"):
                raise RuntimeError(detail)

    def check(self, name):
        if name in self.result["failures"]:
            self.fail(self.result["failures"][name])
        self.assertIn(name, self.result["passed"], f"El hijo no acreditó el caso {name}")

    def test_navegacion_desde_cero(self):
        self.check("test_desde_cero")

    def test_recorrido_hasta_el_permiso(self):
        self.check("test_recorrido")

    def test_tarifa_pendiente(self):
        self.check("test_tarifa")

    def test_situaciones_del_fondo(self):
        self.check("test_fondos")

    def test_fondo_vencido_o_suspendido_prevalece(self):
        self.check("test_fondo_vencido_tras_diagnostico")

    def test_resumen_contradictorio_no_mezcla_instrucciones(self):
        self.check("test_resumen_compartido")

    def test_aviso_de_creditos_propio_del_ensayo(self):
        self.check("test_aviso_del_ensayo")

    def test_presencia_caducada_o_discrepante(self):
        self.check("test_presencia")

    def test_presencia_ilegible_no_se_presenta_como_desconexion(self):
        self.check("test_presencia_sin_comprobar")

    def test_lectura_pasajera_no_se_presenta_como_desconexion(self):
        self.check("test_presencia_contradictoria")

    def test_contraste_por_perfil_y_vigencia(self):
        self.check("test_contraste_por_perfil")

    def test_fichas_caducadas_tras_acreditacion_impiden_confirmar(self):
        self.check("test_fichas_caducadas_tras_acreditacion")

    def test_identidad_contradictoria_impide_confirmar_y_permite_revocar(self):
        self.check("test_identidad_tras_acreditacion")

    def test_fichas_ilegibles_impiden_guardar_topes_con_presencia_vigente(self):
        self.check("test_fichas_ilegibles_tras_acreditacion")

    def test_vinculo_perdido_impide_confirmar_y_permite_revocar(self):
        self.check("test_vinculo_perdido_tras_acreditacion")

    def test_fondo_desaparecido_impide_confirmar_y_permite_revocar(self):
        self.check("test_fondo_desaparecido_tras_acreditacion")

    def test_tarifa_pendiente_no_oculta_la_perdida_del_vinculo(self):
        self.check("test_tarifa_con_vinculo_perdido")

    def test_fondo_exige_la_lectura_posterior_del_vinculo(self):
        self.check("test_fondo_sin_corroborar")

    def test_libro_ilegible_conserva_la_orientacion(self):
        self.check("test_libro_ilegible")

    def test_lectura_fallida_de_perfiles_impide_confirmar(self):
        self.check("test_perfiles_ilegibles_con_presencia")

    def test_validacion_de_fichas(self):
        self.check("test_validacion_de_fichas")

    def test_fichas_incompletas_en_consultas_y_envios(self):
        self.check("test_fichas_incompletas")

    def test_modelo_privado_en_ficha(self):
        self.check("test_modelo_privado_en_ficha")

    def test_contacto_caducado_en_linea(self):
        self.check("test_contacto_caducado_en_linea")

    def test_contacto_futuro(self):
        self.check("test_contacto_futuro")

    def test_estructura_separada_de_las_previsiones(self):
        self.check("test_errores_de_estructura")

    def test_ficha_visible_para_reconectar_o_revisar_tarifas(self):
        self.check("test_ficha_accesible")

    def test_llamada_visible_con_presencia_y_sin_fondo(self):
        self.check("test_fondo_ausente_con_presencia")

    def test_reconexion_con_permiso_vigente(self):
        self.check("test_reconexion_con_permiso")

    def test_fronteras_de_la_caducidad(self):
        self.check("test_presencia_fronteras")

    def test_primer_rechazo_se_conserva(self):
        self.check("test_rechazos_sucesivos")

    def test_tarifa_pendiente_no_oculta_los_topes(self):
        self.check("test_tarifa_y_topes")

    def test_tarifa_no_valida_con_ambos_perfiles_presentes(self):
        self.check("test_tarifa_con_presencia")

    def test_vinculo_rechazado_se_conserva(self):
        self.check("test_vinculo")

    def test_alerta_respeta_el_bloqueo_del_fondo(self):
        self.check("test_alerta_con_fondo_bloqueado")

    def test_formulario_anterior_no_guarda_topes_con_fondo_bloqueado(self):
        self.check("test_topes_con_formulario_anterior")

    def test_resumen_no_verificable_bloquea_sin_interrumpir(self):
        self.check("test_resumen_no_verificable")

    def test_umbral_de_24_horas_en_consultas_y_envios(self):
        self.check("test_umbral_de_un_dia")

    def test_periodo_discrepante_bloquea_sin_guardar(self):
        self.check("test_periodo_discrepante")

    def test_lectura_rechazada_durante_el_contraste(self):
        self.check("test_contraste_con_lectura_rechazada")

    def test_contraste_reutiliza_la_lectura_del_vinculo(self):
        self.check("test_contraste_sin_releer")

    def test_rechazo_de_preparacion_conserva_el_fallo_del_vinculo(self):
        self.check("test_vinculo_al_preparar")

    def test_confirmacion_vuelve_a_comprobar_el_vinculo(self):
        self.check("test_vinculo_tras_escribir")

    def test_confirmacion_vuelve_a_leer_el_resumen_y_las_fichas(self):
        self.check("test_lecturas_tras_escribir")

    def test_tope_diario_discrepante_bloquea_sin_guardar(self):
        self.check("test_tope_diario_discrepante")

    def test_ensayo_local_exige_un_resumen_corroborado(self):
        self.check("test_ensayo_sin_corroborar")

    def test_ensayo_local_exige_un_fondo_disponible(self):
        self.check("test_ensayo_sin_saldo")

    def test_configuracion_local_exige_cinco_fichas(self):
        self.check("test_ensayo_con_cinco_fichas")

    def test_lectura_fallida_no_acredita_un_fondo_ausente(self):
        self.check("test_ausencia_exige_lectura")

    def test_topes_discrepantes_con_permiso_vigente(self):
        self.check("test_topes_con_permiso")

    def test_repetir_diagnostico_antes_de_editar_topes(self):
        self.check("test_topes_con_diagnostico_interrumpido")

    def test_topes_descritos_igual_en_dos_lenguas(self):
        self.check("test_topes")

    def test_conexion_por_perfil(self):
        self.check("test_conexion_por_perfil")

    def test_guia_en_ingles(self):
        self.check("test_ingles")

    def test_textos_distintos_por_estado(self):
        self.check("test_textos")

    def test_consultar_no_tiene_efectos(self):
        self.check("test_get_sin_efectos")

    def test_guia_sin_secretos(self):
        self.check("test_sin_secretos")

    def test_maximos_privados(self):
        self.check("test_maximos_privados")

    def test_topes_privados(self):
        self.check("test_topes_privados")

    def test_valores_rechazados(self):
        self.check("test_valores_rechazados")

    def test_origen_del_rechazo_antes_de_acreditar(self):
        self.check("test_origen_del_rechazo")

    def test_motivo_interno_con_formato_de_codigo(self):
        self.check("test_marcador_con_formato")

    def test_rechazo_de_post_coincide_con_el_diagnostico(self):
        self.check("test_rechazo_en_post")

    def test_fallo_del_control_de_gasto_conserva_la_vigencia(self):
        self.check("test_vigencia_con_fallo")

    def test_rechazo_de_permiso_exige_causa_acreditada(self):
        self.check("test_codigos_de_solicitud")

    def test_lectura_equivalente_a_estado(self):
        self.check("test_estado_equivalente")

    def test_diagnostico_privado_con_aspecto_de_codigo(self):
        self.check("test_diagnostico_privado")

    def test_contrato_de_diagnostico_publico(self):
        self.check("test_diagnostico_publico")

    def test_modo_simulado_conservado(self):
        self.check("test_ensayo_conservado")

    def test_todos_los_casos_sin_red(self):
        self.assertEqual(self.result["run"], sum(name.startswith("test_") for name in vars(Casos)))
        self.assertEqual(self.result["network"], [])
        self.assertIs(self.result["foreign"], False)


if __name__ == "__main__":
    unittest.main()
