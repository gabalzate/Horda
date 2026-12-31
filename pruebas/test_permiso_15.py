"""La Horda · Jornada 16 · F11 · Topes del titular unidos a la conexión del fondo.

Django se configura solo en un proceso hijo, con una base SQLite temporal, la lista cerrada de
variables y la vigilancia de red de test_portal_investigacion. El fondo, su vínculo, los
permisos, las reservas y la conciliación pasan por el libro real de esa base tras el alta.
El primer caso reproduce el canal histórico antes del alta con los dobles del portal.

Son dobles, y no demuestran nada sobre el proveedor:
- en los casos que usan executor, el contacto de los perfiles;
- la acreditación de la tarifa ficticia, que por defecto queda sin verificar;
- la pausa del proyecto y los cambios de tarifa o periodo entre la revisión y el clic;
- el cambio de los topes, el saldo incluido o la exclusión de recargas del fondo, o de una
  identidad, entre la comprobación previa y el bloqueo;
- la alteración de esos datos en el libro reconstruido al leer un permiso, preparar o iniciar;
- el reloj al vencer un contacto o el periodo y el resumen vencido durante una consulta;
- el instante de lectura del libro en los extremos del periodo, con su configuración y su vínculo.

Un segundo proceso, lanzado al terminar el primero sobre la misma base temporal, lee las
identidades del fondo, la conexión y el permiso, y revoca este último. El primer proceso
termina con la presencia de Atlas y Nara en su caché, que no acredita a ningún proyecto. Lo
comprueba antes de registrar los contactos y otra vez al acabar, y el segundo exige ambas
constancias. Solo un proyecto recibe además dos contactos ficticios mediante
record_connections, con objetos kit.ejecutor.Conexion reales. En ese registro solo es un
doble el ejecutor local que hay detrás de cada conexión. La comprobación, la persistencia
y los lectores son los de producción en ambos procesos.
"""
from contextlib import ExitStack, contextmanager, nullcontext
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from inspect import signature
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import traceback
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if __name__ == "__main__":
    # El hijo arranca con -I -S y no recibe la raíz del proyecto.
    sys.path.insert(0, str(ROOT))
    sys.path.extend(sys.argv[3:])

from pruebas import test_portal_investigacion as portal  # noqa: E402

CHILD = "--hijo-f11"
SECOND = "--segundo-proceso-f11"
RELAY = "relevo.json"
BOTH = ("Atlas", "Nara")
DAILY = int(portal.LIMITS["real_daily_tokens"])
INDIVIDUAL = {name: int(portal.LIMITS["real_limit_" + name]) for name in BOTH}


class Casos(portal.Casos):
    """Casos del hijo. De la clase heredada solo se usan los auxiliares, no sus casos."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from servidor.agentes.catalogo import FOUNDERS

        now = int(time.time())
        cls.period = dict(period_start=now - 3600, period_end=now + 20 * 86400)
        cls.identities = {name: sha256(f"f11-{name}".encode()).hexdigest() for name in FOUNDERS}

    # ------------------------------------------------------------ auxiliares

    def project(self):
        """Proyecto nuevo, vinculado al mismo fondo ficticio en el libro real."""
        from servidor.agentes import fundadores

        project = self.create()
        fundadores.connect(
            user=self.owner, identities=self.identities, daily_tokens=DAILY, **self.period,
            individual={self.identities[name]: limit for name, limit in INDIVIDUAL.items()},
            rates={model: dict(version="ficticia-f11", input=1, cache=1, output=1)
                   for model in portal.MODELS.values()},
            included_micros=100_000_000, included_only=True,
            reason="Fondo ficticio de la prueba F11", project_id=project.pk)
        return project

    def cards(self, online):
        from servidor.agentes import catalogo

        last = datetime.fromtimestamp(int(time.time()) - 1, UTC).isoformat()
        models = dict(catalogo.profiles(), **portal.MODELS)
        return [dict(name=name, model=models[name], agent_id=uid, online=name in online,
                     last_seen=last if name in online else None, limit=INDIVIDUAL.get(name))
                for name, uid in self.identities.items()]

    @contextmanager
    def executor(self, *, online=BOTH, verified=True):
        """Contacto del ejecutor y, si se pide, una referencia de tarifa ficticia."""
        from kit import cliente
        from servidor.administracion import activacion_real as real
        from servidor.agentes import catalogo, fundadores

        rates = catalogo.project_rates

        def accredited(*args, **kwargs):
            return {key: dict(row, rate_state="verified_rate") for key, row in rates(*args, **kwargs).items()}

        with ExitStack() as stack:
            for target, name, double in (
                    (fundadores, "_profiles", lambda *_, **__: self.cards(online)),
                    (fundadores, "profiles", lambda *_, **__: self.cards(online)),
                    (cliente, "contact_time", datetime.fromisoformat)):
                stack.enter_context(mock.patch.object(target, name, double))
            if verified:
                stack.enter_context(mock.patch.object(catalogo, "project_rates", accredited))
            yield real

    def limits(self, **change):
        return dict(dict(daily_tokens=DAILY, individual={
            self.identities[name]: limit for name, limit in INDIVIDUAL.items()}), **change)

    def token(self, client, project):
        return self.form(self.manage(project, client), "language")["csrfmiddlewaretoken"]

    def authorize(self, project, **extra):
        self.assertEqual(self.connect(project).status_code, 302)
        confirmation = self.prepare(project, **extra)
        self.assertEqual(self.client.post(self.url("start_real", project), confirmation).status_code, 302)
        return confirmation

    def turn(self, project, grant, request_id):
        from servidor.investigacion.acciones import timeline

        fields = ("project_id", "event_id", "question_id", "target_version", "execution_id",
                  "permission_sequence", "estimated_tokens", "margin")
        return dict({key: grant[key] for key in fields}, phase="criticar",
                    cut=timeline(project.pk).values_list("sequence", flat=True).last(),
                    agent_id=self.identities["Atlas"], model=portal.MODELS["Atlas"],
                    request_id=request_id, run_id="turno-" + request_id)

    # ----------------------------------------------------------------- casos

    def test_reenvio_previo_al_fondo_sin_cache(self):
        """Antes del alta, la caché puede caducar sin que se pierdan la intención y el acuse."""
        from django.core.cache import cache
        from servidor.administracion import fundadores as views
        from servidor.agentes.models import FounderEvent

        self.assertFalse(FounderEvent.objects.filter(kind="connect").exists())
        project = self.create()
        start = self.url("start_real", project)
        with self.requirements():
            self.assertEqual(self.connect(project).status_code, 302)
            fields = self.form(self.manage(project), "prepare_real", project)
            self.assertIsNotNone(fields)
            prepared = self.client.post(self.url("prepare_real", project), dict(fields, **portal.ESTIMATES))
            confirmation = self.form(self.html(prepared), "start_real", project)
            self.assertIsNotNone(confirmation)
            cache.clear()
            # La intención por sí sola nunca permite el primer inicio sin presencia.
            self.assertEqual(self.client.post(start, confirmation).status_code, 409)
            self.assertEqual(self.rows(project, "real.permit"), [])

        with self.requirements() as real:
            started = self.client.post(start, confirmation)
            self.assertEqual(started.status_code, 302)
            grant, = self.rows(project, "real.permit")
            cache.clear()
            self.assertEqual(real.presencia(project.pk, user=self.owner), [])
            # Reutilizar los POST validados por Django para comprobar ambos retornos.
            scope = views._real_scope(prepared.wsgi_request)
            self.assertEqual(real.preparar_inicio(
                project.pk, user=self.owner, request=prepared.wsgi_request, **scope),
                {"intention_id": confirmation["intention_id"]})
            self.assertEqual(real.iniciar(
                project.pk, user=self.owner, request=started.wsgi_request, **scope),
                {"execution_id": grant.pk.hex, "permission_sequence": grant.sequence})
        self.assertEqual([row.kind for row in self.real_rows(project)],
                         ["real.config", "real.intent", "real.permit"])

    def test_tarifa_sin_acreditar(self):
        project = self.project()
        with self.executor(verified=False) as real:
            self.assertEqual(self.connect(project).status_code, 302)
            state = real.estado(project.pk, user=self.owner)
            self.assertEqual((state["ready"], state["reason"]), (False, "unverified_rate"))
            page = self.manage(project)
            self.assertIn("Tarifa pendiente", page)
            self.assertIn("<code>unverified_rate</code>", page)
            self.assertIsNone(self.form(page, "prepare_real", project))
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])

    def test_presencia_posicional_en_conexion_y_diagnostico(self):
        """F04 consulta el presupuesto dos veces cuando el primer diagnóstico lo rechaza."""
        from servidor.administracion import fundadores as views

        project = self.project()
        with self.executor(verified=False) as real:
            original = real._presentes

            def present(item, moment, /):
                return original(item, moment)

            with mock.patch.object(real, "_presentes", present):
                state = real.conectar(project.pk, user=self.owner, config=self.limits())
                self.assertEqual(state.rejected, "")
                with mock.patch.object(real, "_comprobar_fondo", wraps=real._comprobar_fondo) as check:
                    info = views.real_info(project, self.owner)
                self.assertEqual(check.call_count, 2)
                self.assertEqual((info["reason"], info["ready"]), ("unverified_rate", False))
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])

    def test_libro_de_presencia_acotado_al_diagnostico(self):
        """Una lectura anidada fallida restaura el libro exterior y no reintenta sin bloqueo."""
        from servidor.agentes import fundadores

        project = self.project()
        with self.executor() as real, fundadores._locked_project(project.pk) as (book, current):
            graph = real.snapshot(current.pk)
            original = real._presentes

            def present(item, moment, /):
                with mock.patch.object(real, "_presentes", side_effect=TypeError("lectura F11")) as failed:
                    with self.assertRaisesRegex(TypeError, "lectura F11"):
                        real._diagnostico(item, graph, self.owner, moment)
                    failed.assert_called_once_with(item, moment)
                return original(item, moment)

            with mock.patch.object(fundadores, "_profiles", wraps=fundadores._profiles) as read:
                with mock.patch.object(real, "_presentes", present):
                    real._diagnostico(current, graph, self.owner, book.now, book=book)
                self.assertIs(read.call_args.args[0], book)
                read.reset_mock()
                original(current, book.now)
                self.assertIsNot(read.call_args.args[0], book)
        self.assertEqual(self.real_rows(project), [])

    def test_topes_del_fondo(self):
        project = self.project()
        with self.executor() as real:
            wrong = {self.identities["Atlas"]: INDIVIDUAL["Atlas"] - 1,
                     self.identities["Nara"]: INDIVIDUAL["Nara"]}
            for change in (dict(daily_tokens=DAILY + 1), dict(individual=wrong)):
                state = real.conectar(project.pk, user=self.owner, config=self.limits(**change))
                self.assertEqual((state["ready"], state["reason"]), (False, "connection_changed"))
            self.assertEqual(self.real_rows(project), [])
            for _ in range(2):
                state = real.conectar(project.pk, user=self.owner, config=self.limits())
                self.assertEqual((state["ready"], state["reason"], state["active"]), (True, "", False))
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])

    def test_topes_entre_consulta_y_bloqueo(self):
        from servidor.administracion import fundadores as views

        project = self.project()
        with self.executor():
            fields = self.form(self.manage(project), "connect_real", project)
            altered = dict(fields, **dict(portal.LIMITS, real_daily_tokens=str(DAILY + 1)))
            original, calls = views._connection_block, []

            def late(*args, **kwargs):
                # La comprobación previa aún vio un fondo compatible.
                calls.append(1)
                return "" if len(calls) == 1 else original(*args, **kwargs)

            with mock.patch.object(views, "_connection_block", late):
                page = self.html(self.client.post(self.url("connect_real", project), altered), 409)
            self.assertEqual(len(calls), 2)
            self.assertIn("no coinciden con el control vigente", page)
        self.assertEqual(self.real_rows(project), [])

    def test_rechazo_con_configuracion_identica(self):
        from servidor.agentes import fundadores

        project = self.project()
        with self.executor() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            original, locked = fundadores._locked_project, []

            @contextmanager
            def changed(project_id):
                # La comprobación previa leyó el fondo compatible. Cambia al obtener el bloqueo.
                with original(project_id) as (book, current):
                    locked.append(project_id)
                    yield SimpleNamespace(config=dict(book.config, daily_tokens=DAILY + 1),
                                          project_profiles=book.project_profiles, now=book.now), current

            with mock.patch.object(fundadores, "_locked_project", changed):
                page = self.html(self.connect(project), 409)
            self.assertEqual(locked, [project.pk])
            # Al explicar el rechazo el fondo vuelve a coincidir. No se afirma que los topes difieran.
            self.assertIn("cambiaron mientras se guardaban los topes", page)
            self.assertNotIn("no coinciden con el control vigente", page)

            # Otro requisito perdido tampoco se presenta como una conexión correcta.
            fields = self.form(self.manage(project), "connect_real", project)
            with mock.patch.object(real, "project_state", lambda *_, **__: "paused"):
                page = self.html(self.client.post(
                    self.url("connect_real", project), dict(fields, **portal.LIMITS)), 409)
            self.assertIn("El proyecto está en pausa", page)
            # Sin cambios, repetir la conexión sigue siendo correcto e idempotente.
            self.assertEqual(self.connect(project).status_code, 302)
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])

    def test_identidad_cambiada_durante_la_conexion(self):
        project = self.project()
        with self.executor() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            before = [(row.pk, row.kind, row.data) for row in self.real_rows(project)]
            connect, present, calls = real.conectar, real._presentes, []

            def replaced(*args, **kwargs):
                return [dict(item, agent_id="0" * 64) if item["name"] == "Nara" else item
                        for item in present(*args, **kwargs)]

            def late(*args, **kwargs):
                # La vista ya validó el formulario. La identidad de Nara cambia antes del bloqueo.
                calls.append(1)
                with mock.patch.object(real, "_presentes", replaced):
                    return connect(*args, **kwargs)

            with mock.patch.object(real, "conectar", late):
                page = self.html(self.connect(project), 409)
            self.assertEqual(calls, [1])
            self.assertIn("cambiaron mientras se guardaban los topes", page)
            self.assertNotIn("Indica límites enteros positivos", page)
            # Una llamada directa con identidades ajenas conserva el ValueError anterior.
            foreign = {self.identities["Atlas"]: INDIVIDUAL["Atlas"], "0" * 64: INDIVIDUAL["Nara"]}
            with self.assertRaises(ValueError):
                real.conectar(project.pk, user=self.owner, config=self.limits(individual=foreign))
        self.assertEqual([(row.pk, row.kind, row.data) for row in self.real_rows(project)], before)

    def test_topes_rechazados_conservan_permiso(self):
        project = self.project()
        with self.executor() as real:
            self.authorize(project)
            before = real.permiso(project.pk, project.root_id, user=self.owner)
            real.conectar(project.pk, user=self.owner, config=self.limits(daily_tokens=DAILY + 1))
            self.assertEqual(real.permiso(project.pk, project.root_id, user=self.owner), before)
            self.assertEqual(len(self.rows(project, "real.config")), 1)

    def test_tope_alterado_tras_autorizar(self):
        """Leer el permiso vuelve a contrastar los tipos, incluso sin intentar reservar."""
        from servidor.agentes import fundadores

        project = self.project()
        with self.executor() as real:
            self.authorize(project)
        grant = real.permiso(project.pk, project.root_id, user=self.owner)
        self.assertIsNotNone(grant)
        book = fundadores._Book(None)
        # Alterar solo la lectura del asiento, sin escribir datos corruptos en el libro.
        with mock.patch.object(fundadores, "_Book", return_value=book):
            for name in BOTH:
                uid = self.identities[name]
                with self.subTest(name=name), mock.patch.dict(
                        book.config["individual"], {uid: float(INDIVIDUAL[name])}):
                    self.assertIsNone(real.permiso(project.pk, project.root_id, user=self.owner))
            with mock.patch.dict(book.config, daily_tokens=float(DAILY)):
                self.assertIsNone(real.permiso(project.pk, project.root_id, user=self.owner))
            self.assertEqual(real.permiso(project.pk, project.root_id, user=self.owner), grant)
        self.assertEqual(len(self.rows(project, "real.permit")), 1)
        self.assertEqual(self.rows(project, "real.revoke"), [])

    def test_periodo_y_modelos(self):
        from servidor.agentes import fundadores

        project = self.project()
        with self.executor() as real:
            book = fundadores._Book(None)
            data = dict(self.limits(), models=dict(portal.MODELS),
                        profiles={name: self.identities[name] for name in BOTH})

            def matches(data=data, project_id=project.pk, now=book.now):
                current = SimpleNamespace(config=book.config, project_profiles=book.project_profiles, now=now)
                return real._coincide_con_fondo(current, project_id, data)

            self.assertTrue(matches())
            self.assertFalse(matches(now=self.period["period_end"]))
            self.assertFalse(matches(project_id="proyecto-ajeno"))
            self.assertFalse(matches(dict(data, models=dict(portal.MODELS, Nara="otro-modelo"))))
            self.assertFalse(matches(dict(data, profiles=dict(data["profiles"], Nara="0" * 64))))

    def test_tipos_estrictos_bajo_bloqueo(self):
        """Un tope del fondo igual en valor, pero de otro tipo, no permite guardar la conexión."""
        from servidor.agentes import fundadores

        project = self.project()
        original = fundadores._locked_project
        atlas, nara = (self.identities[name] for name in BOTH)
        ones = {atlas: 1, nara: 1}

        def connect(real, fund, limits):
            @contextmanager
            def changed(project_id):
                with original(project_id) as (book, current):
                    yield SimpleNamespace(config=dict(book.config, **fund),
                                          project_profiles=book.project_profiles, now=book.now), current

            with mock.patch.object(fundadores, "_locked_project", changed):
                return real.conectar(project.pk, user=self.owner, config=limits)

        with self.executor() as real:
            regular = self.limits()
            minimal = self.limits(daily_tokens=1, individual=ones)
            for label, fund, limits in (
                    ("diario flotante", dict(daily_tokens=float(DAILY)), regular),
                    ("individual flotante", dict(individual=dict(
                        regular["individual"], **{atlas: float(INDIVIDUAL["Atlas"])})), regular),
                    ("diario booleano", dict(daily_tokens=True, individual=ones), minimal),
                    ("individual booleano", dict(daily_tokens=1, individual={atlas: True, nara: 1}), minimal)):
                with self.subTest(label):
                    state = connect(real, fund, limits)
                    self.assertEqual((state["ready"], state.rejected), (False, "connection_changed"))
                    self.assertEqual(self.real_rows(project), [])
            # Topes iguales a ambos lados, pero no positivos o mayores que el diario.
            book = fundadores._Book(None)
            for daily, limit in ((0, 0), (DAILY, 0), (DAILY, -1), (DAILY, DAILY + 1)):
                with self.subTest(daily=daily, limit=limit):
                    limits = dict(daily_tokens=daily, individual={atlas: limit, nara: limit})
                    fund = SimpleNamespace(config=dict(book.config, **limits),
                                           project_profiles=book.project_profiles, now=book.now)
                    self.assertIs(real._coincide_con_fondo(fund, project.pk, dict(
                        limits, models=dict(portal.MODELS), profiles=dict(Atlas=atlas, Nara=nara))), False)
            # Control. Con el mismo doble y los enteros del fondo, la conexión se guarda.
            self.assertEqual(connect(real, {}, regular).rejected, "")
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])

    # Valores que no acreditan un fondo sin recargas y con saldo incluido. 1 y True son iguales en Python.
    UNFUNDED = (dict(included_only=False), dict(included_only=1), dict(included_only=None),
                dict(included_micros=0), dict(included_micros=-1), dict(included_micros=True),
                dict(included_micros=1.0), dict(included_micros=None))

    @contextmanager
    def fund_at_lock(self, **change):
        """El fondo cambia al obtener el bloqueo. Las consultas anteriores y posteriores leen el original."""
        from servidor.agentes import fundadores

        original = fundadores._locked_project

        @contextmanager
        def changed(project_id):
            with original(project_id) as (book, current):
                yield SimpleNamespace(config=dict(book.config, **change),
                                      project_profiles=book.project_profiles, now=book.now), current

        with mock.patch.object(fundadores, "_locked_project", changed):
            yield

    def test_saldo_y_recargas_antes_de_la_primera_conexion(self):
        project = self.project()
        with self.executor() as real:
            for change in self.UNFUNDED:
                with self.subTest(change=change):
                    with self.fund_at_lock(**change):
                        state = real.conectar(project.pk, user=self.owner, config=self.limits())
                    self.assertEqual((state["ready"], state.rejected), (False, "connection_changed"))
                    self.assertEqual(self.real_rows(project), [])
            # Control. Con el mismo doble y el fondo intacto, la conexión se guarda.
            with self.fund_at_lock():
                state = real.conectar(project.pk, user=self.owner, config=self.limits())
            self.assertEqual(state.rejected, "")
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])

    def test_saldo_y_recargas_conservan_el_permiso(self):
        """Ni el portal ni una llamada directa sustituyen la configuración, la intención o el permiso."""
        project = self.project()
        with self.executor() as real:
            confirmation = self.authorize(project)
            grant = real.permiso(project.pk, project.root_id, user=self.owner)
            self.assertIsNotNone(grant)
            before = [(row.pk, row.kind, row.data) for row in self.real_rows(project)]
            self.assertEqual([kind for _, kind, _ in before], ["real.config", "real.intent", "real.permit"])
            # Con el permiso vigente la página no ofrece el formulario. Se envía uno obtenido antes.
            fields = dict(portal.LIMITS, csrfmiddlewaretoken=self.token(self.client, project))
            for change in self.UNFUNDED:
                with self.subTest(change=change):
                    with self.fund_at_lock(**change):
                        response = self.client.post(self.url("connect_real", project), fields)
                    self.assertIn("cambiaron mientras se guardaban los topes", self.html(response, 409))
                    # El tope diario también cambia a la vez en el fondo y en la solicitud. Sin el control
                    # del saldo y de las recargas, se guardaría otra configuración y caería el permiso.
                    with self.fund_at_lock(daily_tokens=DAILY + 1, **change):
                        state = real.conectar(project.pk, user=self.owner,
                                              config=self.limits(daily_tokens=DAILY + 1))
                    self.assertEqual(state.rejected, "connection_changed")
                    self.assertEqual([(row.pk, row.kind, row.data) for row in self.real_rows(project)], before)
                    self.assertEqual(real.permiso(project.pk, project.root_id, user=self.owner), grant)
            # La intención ya confirmada sigue recuperando el mismo permiso.
            self.assertEqual(self.client.post(self.url("start_real", project), confirmation).status_code, 302)
        self.assertEqual([(row.pk, row.kind, row.data) for row in self.real_rows(project)], before)

    def test_saldo_y_recargas_al_preparar_e_iniciar(self):
        """presupuesto_real vuelve a leer ambos datos mientras se retienen los bloqueos."""
        from servidor.administracion import fundadores as views
        from servidor.administracion.proyectos import NotAuthorized
        from servidor.agentes import fundadores

        project = self.project()
        original = fundadores._Book
        with self.executor() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            fields = self.form(self.manage(project), "prepare_real", project)
            self.assertIsNotNone(fields)
            prepared = self.client.post(self.url("prepare_real", project), dict(fields, **portal.ESTIMATES))
            confirmation = self.form(self.html(prepared), "start_real", project)
            self.assertIsNotNone(confirmation)
            scope = views._real_scope(prepared.wsgi_request)
            before = [(row.pk, row.kind, row.data) for row in self.real_rows(project)]
            for change, code in ((dict(included_only=False), "cannot_prevent_top_up"),
                                 (dict(included_micros=0), "unknown_balance")):
                def altered(*args, change=change, **kwargs):
                    # Solo cambia la lectura en memoria. El libro conserva sus asientos.
                    book = original(*args, **kwargs)
                    book.config.update(change)
                    return book

                with (self.subTest(change=change),
                      mock.patch.object(fundadores, "_Book", wraps=original, side_effect=altered)):
                    with self.assertRaisesRegex(NotAuthorized, code):
                        real.preparar_inicio(project.pk, user=self.owner, request=prepared.wsgi_request, **scope)
                    response = self.client.post(self.url("start_real", project), confirmation)
                    self.assertEqual(response.status_code, 409)
                    self.assertEqual([(row.pk, row.kind, row.data) for row in self.real_rows(project)], before)
            # Control. Con el fondo intacto, la misma confirmación concede el permiso.
            self.assertEqual(self.client.post(self.url("start_real", project), confirmation).status_code, 302)
        self.assertEqual(len(self.rows(project, "real.permit")), 1)

    def test_cambio_del_importe_incluido(self):
        """Otro importe positivo deja de corresponder a la revisión que vio el titular."""
        from servidor.agentes import fundadores

        project = self.project()
        with self.executor() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            original = fundadores._Book(None).config["included_micros"]
            changed = original - 1
            fields = self.form(self.manage(project), "prepare_real", project)
            link = real._vinculo

            def after_preparation(*args):
                current = link(*args)
                if self.rows(project, "real.intent"):
                    current["included_micros"] = changed
                return current

            with mock.patch.object(real, "_vinculo", after_preparation):
                response = self.client.post(self.url("prepare_real", project), dict(fields, **portal.ESTIMATES))
                self.assertIsNone(self.form(self.html(response, 409), "start_real", project))
            intention, = self.rows(project, "real.intent")
            self.assertEqual(intention.data["included_micros"], original)
            confirmation = self.prepare(project)
            self.assertEqual(confirmation["intention_id"], intention.pk.hex)
            start = self.url("start_real", project)
            with self.fund_at_lock(included_micros=changed):
                self.assertEqual(self.client.post(start, confirmation).status_code, 409)
            self.assertEqual(self.rows(project, "real.permit"), [])
            self.assertEqual(self.client.post(start, confirmation).status_code, 302)
            grant, = self.rows(project, "real.permit")
            self.assertEqual(grant.data["included_micros"], original)
            with self.fund_at_lock(included_micros=changed):
                self.assertEqual(self.client.post(start, confirmation).status_code, 409)
            self.assertEqual(len(self.rows(project, "real.permit")), 1)

    def test_saldo_y_recargas_tras_autorizar(self):
        """Ninguna retransmisión recupera el permiso sin un fondo acreditado. Al restablecerlo, es el mismo."""
        from servidor.administracion import fundadores as views
        from servidor.administracion.proyectos import NotAuthorized
        from servidor.agentes import fundadores

        project = self.project()
        prepare, start = self.url("prepare_real", project), self.url("start_real", project)
        original = fundadores._Book
        with self.executor() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            fields = self.form(self.manage(project), "prepare_real", project)
            self.assertIsNotNone(fields)
            preparation = dict(fields, **portal.ESTIMATES)
            prepared = self.client.post(prepare, preparation)
            confirmation = self.form(self.html(prepared), "start_real", project)
            self.assertIsNotNone(confirmation)
            started = self.client.post(start, confirmation)
            self.assertEqual(started.status_code, 302)
            scope = views._real_scope(prepared.wsgi_request)

            def resend_preparation():
                return real.preparar_inicio(project.pk, user=self.owner, request=prepared.wsgi_request, **scope)

            def resend_start():
                return real.iniciar(project.pk, user=self.owner, request=started.wsgi_request, **scope)

            grant = real.permiso(project.pk, project.root_id, user=self.owner)
            self.assertIsNotNone(grant)
            before = [(row.pk, row.kind, row.data) for row in self.real_rows(project)]
            self.assertEqual([kind for _, kind, _ in before], ["real.config", "real.intent", "real.permit"])

            for change in (*self.UNFUNDED, dict(included_micros=2**63)):
                def altered(*args, change=change, **kwargs):
                    # Solo cambia la lectura en memoria. El libro conserva sus asientos.
                    book = original(*args, **kwargs)
                    book.config.update(change)
                    return book

                code = "cannot_prevent_top_up" if "included_only" in change else "unknown_balance"
                with (self.subTest(change=change),
                      mock.patch.object(fundadores, "_Book", wraps=original, side_effect=altered)):
                    self.assertIsNone(real.permiso(project.pk, project.root_id, user=self.owner))
                    with self.assertRaisesRegex(NotAuthorized, code):
                        resend_preparation()
                    with self.assertRaisesRegex(NotAuthorized, "intention_used"):
                        resend_start()
                    if change in (dict(included_only=False), dict(included_micros=0)):
                        for url, data in ((prepare, preparation), (start, confirmation)):
                            page = self.html(self.client.post(url, data), 409)
                            # El titular conserva la revocación, pero no puede volver a autorizar.
                            self.assertIsNotNone(self.form(page, "revoke_real", project))
                            self.assertIsNone(self.form(page, "start_real", project))
                    self.assertEqual([(row.pk, row.kind, row.data) for row in self.real_rows(project)], before)

            # Con la acreditación restablecida, ambas repeticiones recuperan el permiso original.
            for _ in range(2):
                self.assertEqual(resend_preparation(), {"intention_id": confirmation["intention_id"]})
                self.assertEqual(resend_start(), {key: grant[key] for key in ("execution_id", "permission_sequence")})
            self.assertEqual(self.client.post(start, confirmation).status_code, 302)
            self.assertEqual(real.permiso(project.pk, project.root_id, user=self.owner), grant)
        self.assertEqual([(row.pk, row.kind, row.data) for row in self.real_rows(project)], before)

    def test_saldo_con_un_solo_criterio(self):
        """El diagnóstico, la conexión y el vínculo admiten los mismos saldos. El canal previo no los exige."""
        from servidor.administracion import fundadores as views
        from servidor.administracion.proyectos import NotAuthorized
        from servidor.agentes import fundadores

        project = self.project()
        with self.executor() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            saved, = self.rows(project, "real.config")
            book = fundadores._Book(None)
            binding = book.project_profiles[project.pk]
            for value, valid in ((1, True), (2**63 - 1, True), (2**63, False), (0, False), (-1, False),
                                 (True, False), (1.0, False), (None, False)):
                with self.subTest(value=value):
                    fund = SimpleNamespace(config=dict(book.config, included_micros=value),
                                           project_profiles=book.project_profiles, now=book.now)
                    self.assertIs(views._fund_linked(
                        project.pk, fund.config, binding, dict(portal.MODELS), book.now), valid)
                    self.assertIs(real._coincide_con_fondo(fund, project.pk, saved.data), valid)
                    if valid:
                        real._vinculo(fund, project.pk, saved)
                    else:
                        with self.assertRaisesRegex(NotAuthorized, "unknown_balance"):
                            real._vinculo(fund, project.pk, saved)

            # Sin ningún alta registrada, la ausencia del saldo conserva el comportamiento histórico.
            config = {key: value for key, value in book.config.items() if key != "included_micros"}
            fund = SimpleNamespace(config=config, project_profiles=book.project_profiles, now=book.now)
            with self.assertRaisesRegex(NotAuthorized, "unknown_balance"):
                real._vinculo(fund, project.pk, saved)
            with mock.patch.object(real, "_fondo_registrado", return_value=False):
                self.assertEqual(real._vinculo(fund, project.pk, saved)["period_end"], self.period["period_end"])

    def test_presencia_caducada(self):
        """Aunque la ficha siga en línea, el contacto vencido no acredita presencia."""
        project = self.project()
        with self.executor() as real:
            now = int(time.time())
            self.assertEqual(len(real.presencia(project.pk, user=self.owner, now=now)), 2)
            self.assertEqual(real.presencia(
                project.pk, user=self.owner, now=now + real.PRESENCE_TTL + 1), [])

    @contextmanager
    def atlas_caducado(self):
        """El último segundo válido de Atlas es anterior al bloqueo. Nara sigue en línea.

        El instante histórico es un segundo completo posterior al alta del fondo y al vínculo. Antes
        de ellos el libro no tiene por qué acreditar a nadie, y la consulta no probaría la caducidad.
        """
        from kit import cliente

        earlier = int(time.time()) + 1
        while (pending := earlier + 1 - time.time()) > 0:
            time.sleep(pending)
        cards = self.cards(BOTH)
        for card in cards:
            if card["online"]:
                stamp = earlier - 60 if card["name"] == "Atlas" else earlier
                card["last_seen"] = datetime.fromtimestamp(stamp, UTC).isoformat()
        with (mock.patch.object(self, "cards", return_value=cards),
              mock.patch.object(cliente, "MAX_SILENCE", timedelta(seconds=60))):
            yield earlier

    def test_consulta_historica_no_acredita_la_conexion(self):
        project = self.project()
        with self.executor() as real, self.atlas_caducado() as earlier:
            for instant, expected in ((earlier, set(BOTH)), (earlier + 1, {"Nara"})):
                present = real.presencia(project.pk, user=self.owner, now=instant)
                self.assertEqual({card["name"] for card in present}, expected)
            state = real.conectar(project.pk, user=self.owner, config=self.limits(), now=earlier)
            self.assertEqual(state.rejected, "profiles_offline")
            self.assertEqual([p["name"] for p in state["profiles"] if p["online"]], ["Nara"])
        self.assertEqual(self.real_rows(project), [])

    def test_contacto_vencido_al_confirmar_y_reenviar(self):
        """El mismo now histórico tampoco recupera una intención consumida ni su acuse."""
        from servidor.administracion import fundadores as views
        from servidor.administracion.proyectos import NotAuthorized

        project = self.project()
        start = self.url("start_real", project)
        with self.executor() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            fields = self.form(self.manage(project), "prepare_real", project)
            prepared = self.client.post(self.url("prepare_real", project), dict(fields, **portal.ESTIMATES))
            confirmation = self.form(self.html(prepared), "start_real", project)
            self.assertIsNotNone(confirmation)
            scope = views._real_scope(prepared.wsgi_request)

            def reject_both(request, earlier):
                before = [(row.pk, row.data) for row in self.real_rows(project)]
                with self.assertRaisesRegex(NotAuthorized, "profiles_offline"):
                    real.preparar_inicio(project.pk, user=self.owner, request=prepared.wsgi_request,
                                         now=earlier, **scope)
                with self.assertRaisesRegex(NotAuthorized, "profiles_offline"):
                    real.iniciar(project.pk, user=self.owner, request=request, now=earlier, **scope)
                self.assertEqual([(row.pk, row.data) for row in self.real_rows(project)], before)

            with self.atlas_caducado() as earlier:
                rejected = self.client.post(start, confirmation)
                self.assertEqual(rejected.status_code, 409)
                reject_both(rejected.wsgi_request, earlier)
            self.assertEqual(self.rows(project, "real.permit"), [])

            # Un nuevo contacto permite confirmar la misma intención una sola vez.
            started = self.client.post(start, confirmation)
            self.assertEqual(started.status_code, 302)
            grant = real.permiso(project.pk, project.root_id, user=self.owner)
            self.assertIsNotNone(grant)
            with self.atlas_caducado() as earlier:
                reject_both(started.wsgi_request, earlier)
                self.assertEqual(real.permiso(project.pk, project.root_id, user=self.owner), grant)
            self.assertEqual(self.client.post(start, confirmation).status_code, 302)
        self.assertEqual([row.kind for row in self.real_rows(project)],
                         ["real.config", "real.intent", "real.permit"])

    def test_fichas_contradictorias_del_mismo_perfil(self):
        project = self.project()
        cards = self.cards(BOTH)
        atlas = next(card for card in cards if card["name"] == "Atlas")
        closed = dict(atlas, online=False)
        with self.executor() as real:
            for entries in ([closed, *cards], [*cards, closed]):
                with mock.patch.object(self, "cards", return_value=entries):
                    self.assertEqual(real.presencia(project.pk, user=self.owner), [])
                    state = real.conectar(project.pk, user=self.owner, config=self.limits())
                    self.assertEqual(state.rejected, "profiles_offline")
        self.assertEqual(self.real_rows(project), [])

    def test_huella_repetida_en_otra_ficha_tras_preparar(self):
        """Una ficha inactiva tampoco puede compartir la identidad de Atlas."""
        from servidor.administracion import fundadores as views

        project = self.project()
        with self.executor() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            confirmation = self.prepare(project)
            before = [(row.pk, row.data) for row in self.real_rows(project)]
            cards = self.cards(BOTH)
            other = next(card for card in cards if card["name"] not in BOTH)
            rest = [card for card in cards if card is not other]
            duplicate = dict(other, agent_id=self.identities["Atlas"])
            for first, entries in ((True, [duplicate, *rest]), (False, [*rest, duplicate])):
                with self.subTest(first=first), mock.patch.object(self, "cards", return_value=entries):
                    with self.assertRaises(ValueError):
                        views._checked_profiles(self.owner, project.pk)
                    self.assertEqual(real.presencia(project.pk, user=self.owner), [])
                    state = real.conectar(project.pk, user=self.owner, config=self.limits())
                    self.assertEqual(state.rejected, "profiles_offline")
                    response = self.client.post(self.url("start_real", project), confirmation)
                    self.assertEqual(response.status_code, 409)
                    self.assertIsNone(self.form(self.html(response, 409), "start_real", project))
                    self.assertIsNone(real.permiso(project.pk, project.root_id, user=self.owner))
                    self.assertEqual([(row.pk, row.data) for row in self.real_rows(project)], before)
        self.assertEqual(self.rows(project, "real.permit"), [])

    def test_contactos_en_los_extremos_del_periodo(self):
        """La ficha sigue en línea y el silencio permitido aún no ha vencido.

        El fondo de la prueba se da de alta una hora después de empezar su periodo. Para situar la
        lectura en cada extremo, un doble fecha en él la configuración y el vínculo del libro real.
        """
        from kit import cliente
        from servidor.agentes import fundadores
        from servidor.investigacion.acciones import editing

        project = self.project()
        start, end = self.period["period_start"], self.period["period_end"]
        cards = self.cards(BOTH)
        saved = fundadores._Book(None)

        def dated(now):
            return SimpleNamespace(config=saved.config, project_profiles=saved.project_profiles, now=now)

        @contextmanager
        def reading_at(now):
            """La consulta y el bloqueo leen el mismo instante."""
            @contextmanager
            def locked(project_id):
                with editing(project_id) as current:
                    yield dated(now), current

            with (mock.patch.object(fundadores, "_Book", side_effect=dated),
                  mock.patch.object(fundadores, "_locked_project", locked)):
                yield

        # Ambos contactos inválidos pasarían una comprobación limitada a expires_at.
        with (self.executor() as real, mock.patch.object(self, "cards", return_value=cards),
              mock.patch.object(cliente, "MAX_SILENCE", timedelta(seconds=10))):
            for now, last, expected in (
                    (start, start, set(BOTH)),
                    (start, start - 1, {"Atlas"}),
                    (start, start + 1, {"Atlas"}),
                    (end - 1, end - 1, set(BOTH)),
                    (end, end - 1, set())):
                with self.subTest(now=now, last=last), reading_at(now):
                    for card in cards:
                        if card["online"]:
                            stamp = last if card["name"] == "Nara" else now
                            card["last_seen"] = datetime.fromtimestamp(stamp, UTC).isoformat()
                    present = real.presencia(project.pk, user=self.owner, now=now)
                    self.assertEqual({item["name"] for item in present}, expected)
                    for item in present:
                        self.assertLess(now, item["expires_at"])
                        self.assertLessEqual(item["expires_at"], end)
                    if expected == {"Atlas"}:
                        state = real.conectar(project.pk, user=self.owner, config=self.limits(), now=now)
                        self.assertEqual(state.rejected, "profiles_offline")
        self.assertEqual(self.real_rows(project), [])

    def test_vencimiento_durante_la_consulta(self):
        """El libro se leyó antes del fin y el resumen, después. La presencia se conserva y el inicio no."""
        from servidor.administracion import fundadores as views
        from servidor.agentes import fundadores

        project = self.project()
        end = self.period["period_end"]
        original = fundadores._Book
        with self.executor() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            before = [(row.pk, row.kind, row.data) for row in self.real_rows(project)]
            expired = dict(fundadores.summary(user=self.owner), status="expired")
            cards = self.cards(BOTH)
            with (mock.patch.object(self, "cards", return_value=cards),
                  mock.patch.object(fundadores, "summary", return_value=expired),
                  mock.patch.object(real, "_now", lambda now: end if now is None else now),
                  mock.patch.object(fundadores, "_Book", wraps=original,
                                    side_effect=lambda now=None, *args, **kwargs: original(
                                        end - 1 if now is None else now, *args, **kwargs))):
                # El segundo contacto es posterior a la lectura del libro y nunca acredita presencia.
                for last, accredited in ((end - 2, True), (end, False)):
                    with self.subTest(last=last):
                        for card in cards:
                            if card["online"]:
                                card["last_seen"] = datetime.fromtimestamp(last, UTC).isoformat()
                        info = views.real_info(project, self.owner,
                                               read_profiles=views._profiles_reader(project, self.owner))
                        states = {step["key"]: step["state"] for step in info["guide"]}
                        self.assertIs(states["presence"] == "done", accredited)
                        self.assertEqual((states["fund"], info["block"]), ("expired", "fund_expired"))
                        self.assertEqual((info["ready"], info["online"]), (False, False))
                        # Una operación posterior al fin exclusivo no recupera esa presencia.
                        self.assertEqual(real.presencia(project.pk, user=self.owner), [])
                        state = real.conectar(project.pk, user=self.owner, config=self.limits())
                        self.assertEqual(state.rejected, "profiles_offline")
        self.assertEqual([(row.pk, row.kind, row.data) for row in self.real_rows(project)], before)

    @contextmanager
    def ultimo_segundo(self, real, *, periodo=False):
        """Al siguiente segundo vence solo Atlas o termina el periodo con ambos contactos recientes."""
        from kit import cliente
        from servidor.agentes import fundadores

        clock = SimpleNamespace(now=self.period["period_end"] - 1 if periodo else int(time.time()))
        cards = self.cards(BOTH)
        for card in cards:
            if card["online"]:
                age = 60 if not periodo and card["name"] == "Atlas" else 0
                card["last_seen"] = datetime.fromtimestamp(clock.now - age, UTC).isoformat()
        original = real._now
        with (mock.patch.object(self, "cards", return_value=cards),
              mock.patch.object(cliente, "MAX_SILENCE", timedelta(seconds=60)),
              mock.patch.object(fundadores, "time", lambda: clock.now),
              mock.patch.object(real, "_now", lambda now: clock.now if now is None else original(now))):
            yield clock

    def test_rechazo_al_preparar_tras_vencer_el_fondo(self):
        """El resumen posterior bloquea la preparación sin ocultar un error en la previsión."""
        from servidor.administracion import fundadores as views
        from servidor.agentes import fundadores

        project = self.project()
        with self.executor() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            fields = self.form(self.manage(project), "prepare_real", project)
            self.assertIsNotNone(fields)
            expired = dict(fundadores.summary(user=self.owner), status="expired")
            end = self.period["period_end"]
            # El libro sigue fechado en end - 1. El reloj del portal ya marca end.
            with (self.ultimo_segundo(real, periodo=True),
                  mock.patch.object(fundadores, "summary", return_value=expired),
                  mock.patch.object(real, "_now", lambda now: end if now is None else now)):
                for tokens, status in ((portal.ESTIMATES["real_tokens"], 409), (str(INDIVIDUAL["Nara"]), 400)):
                    with self.subTest(tokens=tokens):
                        data = dict(fields, **portal.ESTIMATES)
                        data["real_tokens"] = tokens
                        page = self.html(self.client.post(self.url("prepare_real", project), data), status)
                        alert = views._real_reason("fund_expired")
                        if status == 400:
                            alert = views._real_reason("estimates") + " " + alert
                        self.assertIn(f'role="alert">{alert}</p>', page)
                        self.assertIsNone(self.form(page, "start_real", project))
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])

    def test_rechazo_al_preparar_si_vence_tambien_el_presupuesto(self):
        """El fondo vence tras leer el libro. El control de gasto real ya lo rechaza al comprobarlo."""
        from servidor.administracion import fundadores as views
        from servidor.agentes import fundadores

        project = self.project()
        with self.executor() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            fields = self.form(self.manage(project), "prepare_real", project)
            self.assertIsNotNone(fields)
            expired = dict(fundadores.summary(user=self.owner), status="expired")
            end = self.period["period_end"]
            check = real._comprobar_fondo
            for tokens, status in ((portal.ESTIMATES["real_tokens"], 409), (str(INDIVIDUAL["Nara"]), 400)):
                with self.subTest(tokens=tokens), self.ultimo_segundo(real, periodo=True) as clock:
                    checks = []

                    def summary(*_, **__):
                        # Avanza el reloj común del portal y del presupuesto, después de leer el libro.
                        clock.now = end
                        return expired

                    def checked(*args):
                        result = check(*args)
                        checks.append((clock.now, result["reason"]))
                        return result

                    data = dict(fields, **portal.ESTIMATES)
                    data["real_tokens"] = tokens
                    with (mock.patch.object(fundadores, "summary", summary),
                          mock.patch.object(real, "_comprobar_fondo", checked),
                          mock.patch.object(real, "preparar_inicio", wraps=real.preparar_inicio) as prepare):
                        page = self.html(self.client.post(self.url("prepare_real", project), data), status)
                    # Sin este rechazo previo del presupuesto, el caso no cubriría la secuencia.
                    self.assertEqual(checks[:1], [(end, "fund_not_configured")])
                    prepare.assert_not_called()
                    alert = views._real_reason("fund_expired")
                    if status == 400:
                        alert = views._real_reason("estimates") + " " + alert
                    self.assertIn(f'role="alert">{alert}</p>', page)
                    self.assertIsNone(self.form(page, "start_real", project))
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])

    def test_caducidad_antes_de_guardar_topes_e_intencion(self):
        project = self.project()
        with self.executor() as real:
            matches = real._coincide_con_fondo
            with self.ultimo_segundo(real) as clock:
                def checked(*args):
                    result = matches(*args)
                    self.assertTrue(result)
                    clock.now += 1
                    return result

                with mock.patch.object(real, "_coincide_con_fondo", wraps=checked) as check:
                    state = real.conectar(project.pk, user=self.owner, config=self.limits(), now=clock.now)
                check.assert_called_once()
                self.assertEqual(state.rejected, "profiles_offline")
                self.assertEqual(self.real_rows(project), [])

            self.assertEqual(self.connect(project).status_code, 302)
            fields = self.form(self.manage(project), "prepare_real", project)
            self.assertIsNotNone(fields)
            scope = real._alcance
            with self.ultimo_segundo(real, periodo=True) as clock:
                def reviewed(*args):
                    result = scope(*args)
                    clock.now += 1
                    return result

                with mock.patch.object(real, "_alcance", wraps=reviewed) as review:
                    response = self.client.post(self.url("prepare_real", project), dict(fields, **portal.ESTIMATES))
                review.assert_called_once()
                self.assertEqual(response.status_code, 409)
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config"])

    def test_caducidad_durante_la_estimacion_impide_autorizar(self):
        """El reloj avanza al terminar la segunda estimación del alcance confirmado."""
        from servidor.agentes import fundadores

        project = self.project()
        with self.executor() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            confirmation = self.prepare(project)
            start = self.url("start_real", project)
            total = int(confirmation["real_tokens"]) + int(confirmation["real_margin"])
            estimate = fundadores._estimate
            for period in (False, True):
                with self.subTest(period=period), self.ultimo_segundo(real, periodo=period) as clock:
                    estimated = []

                    def advance(*args, **kwargs):
                        result = estimate(*args, **kwargs)
                        # El control previo estima solo dos tokens por perfil.
                        if len(args) >= 3 and args[2] == total:
                            estimated.append(args[1])
                            if len(estimated) == 2:
                                clock.now += 1
                        return result

                    with mock.patch.object(fundadores, "_estimate", advance):
                        response = self.client.post(start, confirmation)
                    self.assertCountEqual(estimated, BOTH)
                    self.assertEqual(response.status_code, 409)
                    self.assertEqual(self.rows(project, "real.permit"), [])
                    self.assertIsNone(real.permiso(project.pk, project.root_id, user=self.owner))
            # Sin caducidad intermedia la misma intención sigue sin consumir.
            self.assertEqual(self.client.post(start, confirmation).status_code, 302)
        self.assertEqual([row.kind for row in self.real_rows(project)],
                         ["real.config", "real.intent", "real.permit"])

    def test_relevo_a_otro_proceso(self):
        """Deja un permiso en la base. test_registrar_contactos_para_el_relevo completa el relevo."""
        project = self.project()
        with mock.patch.object(self, "_testMethodName", self._testMethodName + "_ajeno"):
            foreign = self.project()
        with self.executor() as real:
            self.authorize(project)
            grant = real.permiso(project.pk, project.root_id, user=self.owner)
            self.assertIsNotNone(grant)
        fields = ("execution_id", "permission_sequence", "daily_tokens", "period_end", "rates_sha256")
        # El directorio de trabajo del hijo es el privado que comparten los dos procesos.
        Path(RELAY).write_text(json.dumps(dict(
            owner=self.owner.get_username(), identities=self.identities, limits=self.limits(),
            project=[project.pk, project.root_id], foreign=[foreign.pk, foreign.root_id],
            grant={key: grant[key] for key in fields})), encoding="utf-8")

    def test_presencia_en_la_base(self):
        from django.core.cache import cache

        project = self.project()
        with self.executor(online=()) as real:
            expires = int(time.time()) + 200
            real.registrar_presencia(
                [dict(name=name, model=portal.MODELS[name], agent_id=self.identities[name], expires_at=expires)
                 for name in BOTH], identidades=dict(self.identities))
            # Con un fondo, la caché de este proceso no acredita la conexión.
            self.assertEqual(real.presencia(project.pk, user=self.owner), [])
            state = real.conectar(project.pk, user=self.owner, config=self.limits())
            self.assertEqual(state["reason"], "profiles_offline")
            self.assertEqual(self.real_rows(project), [])
        cache.clear()
        with self.executor() as real:
            present = real.presencia(project.pk, user=self.owner)
            self.assertEqual({item["name"] for item in present}, set(BOTH))

    def test_presencia_sin_contacto_en_el_libro(self):
        """Sin ningún doble. El fondo vinculado y la caché no sustituyen al contacto persistido."""
        from servidor.administracion import activacion_real as real

        project = self.project()
        expires = int(time.time()) + 200
        real.registrar_presencia(
            [dict(name=name, model=portal.MODELS[name], agent_id=self.identities[name], expires_at=expires)
             for name in BOTH], identidades=dict(self.identities))
        self.assertEqual(real.presencia(project.pk, user=self.owner), [])
        state = real.conectar(project.pk, user=self.owner, config=self.limits())
        self.assertEqual((state["reason"], state.rejected), ("profiles_offline", "profiles_offline"))
        self.assertEqual(self.real_rows(project), [])

    def test_presencia_exige_vinculo_del_proyecto(self):
        """El vínculo procede del libro real. El contacto sigue siendo un doble."""
        linked = self.project()
        with mock.patch.object(self, "_testMethodName", self._testMethodName + "_sin_vinculo"):
            unlinked = self.create()
        with self.executor() as real:
            self.assertEqual({item["name"] for item in real.presencia(linked.pk, user=self.owner)}, set(BOTH))
            self.assertEqual(real.presencia(unlinked.pk, user=self.owner), [])
            state = real.conectar(unlinked.pk, user=self.owner, config=self.limits())
            self.assertEqual(state.rejected, "profiles_offline")
        self.assertEqual(self.real_rows(unlinked), [])

    def test_doble_clic_sin_hijas(self):
        project = self.project()
        with self.executor() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            confirmation = self.prepare(project)
            self.assertEqual(self.prepare(project)["intention_id"], confirmation["intention_id"])
            # Consultar, conectar y preparar no conceden permiso.
            self.assertEqual(self.rows(project, "real.permit"), [])
            self.assertIsNone(real.permiso(project.pk, project.root_id, user=self.owner))
            for _ in range(2):
                self.assertEqual(self.client.post(self.url("start_real", project), confirmation).status_code, 302)
            grants = self.rows(project, "real.permit")
            self.assertEqual(len(grants), 1)
            self.assertIs(grants[0].data["allow_children"], False)
            self.assertEqual(grants[0].data["period_end"], self.period["period_end"])
        self.assertEqual(self.rows(project, "execution.start"), [])

    def test_hijas_explicitas(self):
        project = self.project()
        with self.executor():
            self.authorize(project, real_children="1")
        self.assertIs(self.rows(project, "real.permit")[0].data["allow_children"], True)

    def test_reenvio_exige_presencia_sin_revocar(self):
        project = self.project()
        with self.executor() as real:
            confirmation = self.authorize(project)
            grant = real.permiso(project.pk, project.root_id, user=self.owner)
            self.assertIsNotNone(grant)
        preparation = {key: value for key, value in confirmation.items() if key not in {"intention_id", "cost_consent"}}
        start = self.url("start_real", project)
        with self.executor(online=("Atlas",)):
            self.assertEqual(self.client.post(self.url("prepare_real", project), preparation).status_code, 409)
            self.assertEqual(self.client.post(start, confirmation).status_code, 409)
            self.assertEqual(real.permiso(project.pk, project.root_id, user=self.owner), grant)
            self.assertIsNotNone(self.form(self.manage(project), "revoke_real", project))
        with self.executor():
            self.assertEqual(self.client.post(start, confirmation).status_code, 302)
            self.assertEqual(real.permiso(project.pk, project.root_id, user=self.owner), grant)
        self.assertEqual([row.kind for row in self.real_rows(project)],
                         ["real.config", "real.intent", "real.permit"])

    def test_cambio_antes_del_clic(self):
        project = self.project()
        with self.executor() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            confirmation = self.prepare(project)
            original = real._vinculo
            for change in (dict(rates_sha256="1" * 64), dict(period_end=self.period["period_end"] + 1)):
                def altered(*args, change=change):
                    return dict(original(*args), **change)

                with mock.patch.object(real, "_vinculo", altered):
                    response = self.client.post(self.url("start_real", project), confirmation)
                self.assertEqual(response.status_code, 409)
        # La desconexión de un solo perfil también impide el inicio.
        with self.executor(online=("Atlas",)):
            self.assertEqual(self.client.post(self.url("start_real", project), confirmation).status_code, 409)
        self.assertEqual(self.rows(project, "real.permit"), [])
        with self.executor():
            self.assertEqual(self.client.post(self.url("start_real", project), confirmation).status_code, 302)

    def test_otro_titular_y_csrf(self):
        from servidor.administracion.proyectos import NotAuthorized

        project = self.project()
        with self.executor() as real:
            self.assertEqual(self.connect(project).status_code, 302)
            confirmation = self.prepare(project)
            other = self.login(self.other)
            stolen = dict(confirmation, csrfmiddlewaretoken=self.token(other, project))
            start = self.url("start_real", project)
            self.assertEqual(other.post(start, stolen).status_code, 403)
            unprotected = {key: value for key, value in confirmation.items() if key != "csrfmiddlewaretoken"}
            self.assertEqual(self.client.post(start, unprotected).status_code, 403)
            self.assertEqual(self.client.get(start).status_code, 405)
            with self.assertRaises(NotAuthorized):
                real.conectar(project.pk, user=self.other, config=self.limits())
        self.assertEqual([row.kind for row in self.real_rows(project)], ["real.config", "real.intent"])

    def test_pausa_y_revocacion_con_consumo(self):
        from servidor.agentes import fundadores, presupuesto_real

        def reserved():
            return fundadores.summary(user=self.owner)["reserved_tokens"]

        project = self.project()
        with self.executor() as real:
            confirmation = self.authorize(project)
            initial = reserved()
            grant = real.permiso(project.pk, project.root_id, user=self.owner)
            turn = self.turn(project, grant, "f11-1")
            booking = presupuesto_real.reservar(turn, user=self.owner)
            self.assertIs(booking["claimed"], True)
            pending = reserved()
            self.assertGreater(pending, initial)

            fields = self.form(self.manage(project), "revoke_real", project)
            with mock.patch.object(real, "project_state", lambda *_, **__: "paused"):
                self.assertIsNone(real.permiso(project.pk, project.root_id, user=self.owner))
                self.assertEqual(self.client.post(self.url("start_real", project), confirmation).status_code, 409)
                # En pausa el titular conserva la revocación, que además es idempotente.
                for _ in range(2):
                    self.assertEqual(self.client.post(self.url("revoke_real", project), fields).status_code, 302)
            self.assertEqual(len(self.rows(project, "real.revoke")), 1)
            self.assertEqual(reserved(), pending)

            self.assertIsNone(real.permiso(project.pk, project.root_id, user=self.owner))
            with self.assertRaises(PermissionError):
                presupuesto_real.reservar(self.turn(project, grant, "f11-2"), user=self.owner)
            self.assertEqual(self.client.post(self.url("start_real", project), confirmation).status_code, 409)
            self.assertEqual(len(self.rows(project, "real.permit")), 1)

            # La medición tardía se liquida aunque el permiso ya no exista.
            usage = dict(input_tokens=100, cache_tokens=0, output_tokens=50)
            self.assertIs(presupuesto_real.conciliar(
                turn, reservation_id=booking["reservation_id"], usage=usage), True)
            self.assertEqual(reserved(), initial)

    def test_registrar_contactos_para_el_relevo(self):
        """Último caso del primer proceso. Llena la caché local y registra contactos en la base.

        Solo se simula el ejecutor local de cada conexión. La caché se llena aquí porque el setUp de
        cada caso la vacía. El otro proyecto comparte fondo y titular.
        """
        from django.core.cache import cache
        from kit import cliente, ejecutor
        from servidor.administracion import activacion_real as real
        from servidor.agentes import fundadores

        self.assertEqual(CASES[-1], self._testMethodName, "Otro caso posterior vaciaría la caché del relevo")
        path = Path(RELAY)
        relay = json.loads(path.read_text(encoding="utf-8"))
        authorized, project_id = relay["project"][0], relay["foreign"][0]

        expires = int(time.time()) + 200
        entries = {name: dict(name=name, model=portal.MODELS[name], agent_id=self.identities[name],
                              expires_at=expires) for name in BOTH}
        self.assertEqual(real.registrar_presencia(list(entries.values()), identidades=dict(self.identities)), 2)
        expected = dict(entries, identities=self.identities)

        def read_cache():
            return {key: cache.get(real.PRESENCE_KEY + ":" + key) for key in expected}

        def confirm_cache_at_end():
            """Constancia final, leída de la caché cuando el caso ya no hace nada más."""
            final = read_cache()
            self.assertEqual(final, expected, "La caché del primer proceso cambió durante el registro")
            saved = json.loads(path.read_text(encoding="utf-8"))
            path.write_text(json.dumps(dict(saved, cached_at_end=final)), encoding="utf-8")

        self.assertEqual(read_cache(), expected)
        relay["cached"] = [*expected]
        path.write_text(json.dumps(relay), encoding="utf-8")
        # Se ejecuta también si F05 rechaza los contactos, y su fallo se anota aparte. Así un
        # rechazo no oculta la prueba de aislamiento ni una caché vaciada pasa por conservada.
        self.addCleanup(confirm_cache_at_end)
        # Con el fondo dado de alta, la caché llena tampoco acredita a ninguno en este mismo proceso.
        for pk in (authorized, project_id):
            self.assertEqual(real.presencia(pk, user=self.owner), [])

        instant = int(time.time())
        stamp = datetime.fromtimestamp(instant, UTC).isoformat()
        links = {}
        for name in BOTH:
            runner = SimpleNamespace(
                _local=SimpleNamespace(agent_id=self.identities[name]), _clock=lambda: stamp, _capacity=1,
                _model=portal.MODELS[name], _plazo=cliente.MAX_SILENCE, _activo=lambda: nullcontext((None, {})))
            runner._conexion = links[name] = ejecutor.Conexion(runner, "ficticio", {})
        # Llamada fija según el contrato de F05, sin adaptarla a la firma. Un desacuerdo debe fallar
        # aquí. La firma solo figura en el mensaje.
        contract = f"record_connections{signature(fundadores.record_connections)}"
        try:
            fundadores.record_connections(links, user=self.owner, real=True, project_id=project_id)
        except Exception as exc:
            self.fail(f"F05 rechazó los contactos · {type(exc).__name__} · {exc} · "
                      f"{getattr(exc, 'error', '')} · {contract}")

        # Leer en un segundo completo posterior al registro. El asiento puede fecharse con fracciones.
        read_at = int(time.time()) + 1
        while (pending := read_at - time.time()) > 0:
            time.sleep(pending)
        present = {item["name"]: item for item in real.presencia(project_id, user=self.owner, now=read_at)}
        self.assertEqual(present.keys(), set(BOTH), f"El registro no acredita al proyecto · {contract}")
        end = present["Atlas"]["expires_at"]
        self.assertEqual(present, {name: dict(entries[name], expires_at=end) for name in BOTH})
        # La vigencia procede del contacto recién registrado, no de la caché ni del instante de lectura.
        contact = end - 1 - int(cliente.MAX_SILENCE.total_seconds())
        self.assertTrue(instant <= contact < read_at, f"Contacto fechado en {contact}, registrado en {instant}")
        self.assertEqual(real.presencia(authorized, user=self.owner, now=read_at), [])
        self.assertIsNone(real.permiso(*relay["foreign"], user=self.owner))
        relay["contacts"] = dict(read_at=read_at, expires_at=end)
        path.write_text(json.dumps(relay), encoding="utf-8")


class CasosRelevo:
    """Casos del segundo proceso, sin ningún doble.

    Parten de lo que guardaron test_relevo_a_otro_proceso y test_registrar_contactos_para_el_relevo.
    """

    def setUp(self):
        from django.contrib.auth import get_user_model

        self.relay = relay = json.loads(Path(RELAY).read_text(encoding="utf-8"))
        self.owner = get_user_model().objects.get_by_natural_key(relay["owner"])
        self.identities, self.limits, self.grant = relay["identities"], relay["limits"], relay["grant"]
        self.project, self.foreign = relay["project"], relay["foreign"]

    def kinds(self):
        from servidor.investigacion.acciones import timeline

        return list(timeline(self.project[0]).filter(kind__startswith="real.").values_list("kind", flat=True))

    def test_otro_proceso_no_hereda_la_cache(self):
        from django.core.cache import cache
        from servidor.administracion import activacion_real as real

        # Sin ambas constancias, una caché vacía aquí no probaría ningún aislamiento.
        self.assertEqual(self.relay.get("cached"), [*BOTH, "identities"],
                         "El primer proceso no llegó a llenar su caché")
        final = self.relay.get("cached_at_end")
        self.assertIsNotNone(final, "El primer proceso no terminó con la presencia en su caché")
        self.assertEqual(final.keys(), {*BOTH, "identities"})
        self.assertEqual(final["identities"], self.identities)
        for name in BOTH:
            self.assertEqual((final[name]["name"], final[name]["model"], final[name]["agent_id"]),
                             (name, portal.MODELS[name], self.identities[name]))
        # El fondo sí está en la base compartida. La presencia que registró el otro proceso en su caché, no.
        self.assertEqual(real._identidades_acreditadas(), self.identities)
        for key in self.relay["cached"]:
            self.assertIsNone(cache.get(real.PRESENCE_KEY + ":" + key))
        self.assertEqual(real.presencia(self.project[0], user=self.owner), [])
        before = self.kinds()
        state = real.conectar(self.project[0], user=self.owner, config=self.limits)
        self.assertEqual(state.rejected, "profiles_offline")
        self.assertEqual(self.kinds(), before)

    def test_otro_proceso_acredita_solo_el_proyecto_con_contactos(self):
        from django.core.cache import cache
        from servidor.administracion import activacion_real as real
        from servidor.investigacion.acciones import timeline

        for key in (*BOTH, "identities"):
            self.assertIsNone(cache.get(real.PRESENCE_KEY + ":" + key))
        self.assertIn("contacts", self.relay, "Falta el registro de test_registrar_contactos_para_el_relevo")
        # El primer proceso ya comprobó este mismo intervalo al terminar el registro.
        instant, end = (self.relay["contacts"][key] for key in ("read_at", "expires_at"))
        project_id = self.foreign[0]
        expected = [dict(name=name, model=portal.MODELS[name], agent_id=self.identities[name],
                         expires_at=end) for name in BOTH]
        state = real.estado(project_id, user=self.owner, now=instant)
        self.assertCountEqual(state["profiles"], [
            dict(name=name, model=portal.MODELS[name], online=True) for name in BOTH])
        self.assertEqual((state["ready"], state["reason"], state["active"]), (False, "not_connected", False))
        for now in (instant, end - 1):
            with self.subTest(now=now):
                self.assertCountEqual(real.presencia(project_id, user=self.owner, now=now), expected)
                self.assertEqual(real.presencia(self.project[0], user=self.owner, now=now), [])
        self.assertEqual(real.presencia(project_id, user=self.owner, now=end), [])
        self.assertIsNone(real.permiso(*self.foreign, user=self.owner))
        self.assertFalse(timeline(project_id).filter(kind__startswith="real.").exists())

    def test_otro_proceso_lee_y_revoca_el_permiso(self):
        from servidor.administracion import activacion_real as real

        grant = real.permiso(*self.project, user=self.owner)
        self.assertIsNotNone(grant)
        self.assertEqual({key: grant[key] for key in self.grant}, self.grant)
        # El permiso pertenece a un solo proyecto, aunque los dos compartan el fondo.
        self.assertIsNone(real.permiso(*self.foreign, user=self.owner))
        # Perder el contacto bloquea el inicio, pero no borra el permiso del titular.
        state = real.estado(self.project[0], user=self.owner)
        self.assertEqual((state["ready"], state["reason"], state["active"]), (False, "profiles_offline", True))
        for _ in range(2):
            real.revocar(self.project[0], user=self.owner, execution_id=self.grant["execution_id"])
        self.assertIsNone(real.permiso(*self.project, user=self.owner))
        self.assertEqual(self.kinds().count("real.revoke"), 1)


# Mantener el orden de declaración para probar el canal histórico antes de crear el fondo común.
CASES = tuple(name for name in vars(Casos) if name.startswith("test_"))
RELAY_CASES = tuple(name for name in vars(CasosRelevo) if name.startswith("test_"))
# El orden importa. El segundo proceso lee lo que guardó el primero.
PHASES = {CHILD: (Casos, CASES), SECOND: (CasosRelevo, RELAY_CASES)}


def _resultado(directory, mode):
    return directory / (mode.strip("-") + ".json")


def _nombre_publico(name):
    return "test_caso_" + name.removeprefix("test_")


def _causa(text):
    """Excepción final de una traza, para que un informe abreviado no muestre solo la línea del padre."""
    lines = text.strip().splitlines() or [""]
    return next((line for line in reversed(lines) if re.match(r"[A-Za-z_][\w.]*: ", line)), lines[-1])


def _hijo(directory, mode):
    attempts = portal._vigilar()
    portal._configurar(directory)
    base, names = PHASES[mode]
    cases = type("CasosDjango", (base, unittest.TestCase), {})

    class Resultado(unittest.TestResult):
        def __init__(self):
            super().__init__()
            self.passed = []

        def addSuccess(self, test):
            super().addSuccess(test)
            self.passed.append(test._testMethodName)

    outcome = Resultado()
    # Lista explícita, para no repetir los casos heredados del portal.
    unittest.TestSuite(cases(name) for name in names).run(outcome)
    failures = {}
    for test, text in (*outcome.failures, *outcome.errors):
        # Un subTest añade su descripción al identificador. Se atribuye a su caso.
        case = getattr(test, "test_case", test)
        name = getattr(case, "_testMethodName", None) or case.id()
        public = f"pruebas.test_permiso_15.PermisoTests.{_nombre_publico(name)}" if name in names else name
        failures[name] = failures.get(name, "") + f"{public} ({mode}) · {_causa(text)}\n{test.id()}\n{text}\n"
    report = dict(run=outcome.testsRun, passed=outcome.passed, failures=failures, network=attempts)
    _resultado(directory, mode).write_text(json.dumps(report), encoding="utf-8")


def _ejecutar_fase(directory, mode):
    try:
        process = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-X", "utf8", str(Path(__file__).resolve()),
             mode, str(directory), *portal._rutas()],
            cwd=directory, env=portal._entorno(directory), stdin=subprocess.DEVNULL, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=portal.TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"{mode} superó {portal.TIMEOUT} segundos\n{portal._texto(exc.stderr)}") from None
    path = _resultado(directory, mode)
    if process.returncode or not path.is_file():
        raise RuntimeError(f"{mode} terminó con código {process.returncode}\n{process.stdout}{process.stderr}")
    return json.loads(path.read_text(encoding="utf-8"))


def _ejecutar_hijos():
    """Dos procesos sucesivos con la misma base temporal y sin memoria compartida."""
    with tempfile.TemporaryDirectory(prefix="horda-f11-") as name:
        directory = Path(name).resolve()
        reports = [_ejecutar_fase(directory, mode) for mode in PHASES]
    return dict(run=[report["run"] for report in reports],
                passed=[name for report in reports for name in report["passed"]],
                failures={name: text for report in reports for name, text in report["failures"].items()},
                network=[event for report in reports for event in report["network"]])


class PermisoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = _ejecutar_hijos()

    def check(self, name):
        if name in self.result["failures"]:
            self.fail(self.result["failures"][name])
        self.assertIn(name, self.result["passed"], f"Falta el resultado de PermisoTests.{_nombre_publico(name)}")

    def test_casos(self):
        for name in (*CASES, *RELAY_CASES):
            with self.subTest(name):
                self.check(name)

    def test_todos_ejecutados_sin_red(self):
        unexpected = {name: text for name, text in self.result["failures"].items()
                      if name not in (*CASES, *RELAY_CASES)}
        self.assertEqual(unexpected, {})
        self.assertEqual(self.result["run"], [len(CASES), len(RELAY_CASES)])
        self.assertEqual(self.result["network"], [])


def _prueba_de(name):
    def prueba(self):
        self.check(name)

    prueba.__name__ = _nombre_publico(name)
    prueba.__qualname__ = "PermisoTests." + prueba.__name__
    return prueba


# Un identificador por caso. test_casos no conserva el nombre si el informe omite los subTest.
for _prueba in map(_prueba_de, (*CASES, *RELAY_CASES)):
    setattr(PermisoTests, _prueba.__name__, _prueba)
del _prueba


if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[1] not in PHASES:
        unittest.main()
    try:
        _hijo(Path(sys.argv[2]), sys.argv[1])
    except BaseException:  # También un SystemExit de la configuración debe explicar su causa.
        traceback.print_exc()
        sys.exit(1)
