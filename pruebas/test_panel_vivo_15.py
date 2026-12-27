"""La Horda · F13. Panel privado de actividad y diagnóstico en vivo."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]


def _portal():
    """Solo en el hijo. Cliente Django local, con el proyecto y la sesión en memoria."""
    import hashlib
    from html import unescape
    from html.parser import HTMLParser
    import re
    import socket
    from unittest.mock import patch
    from urllib.parse import parse_qs, urlsplit

    def sin_red(*args, **kwargs):
        raise AssertionError("El panel debe funcionar sin red")

    socket.socket.connect = socket.socket.connect_ex = socket.create_connection = sin_red
    import django
    from django.conf import settings

    apps = sorted({".".join(path.parent.relative_to(ROOT).parts)
                   for path in (ROOT / "servidor").rglob("models.py")})
    settings.configure(
        SECRET_KEY="ficticio", ALLOWED_HOSTS=["testserver"], ROOT_URLCONF="servidor.urls",
        INSTALLED_APPS=["django.contrib.contenttypes", "django.contrib.auth", "django.contrib.sessions",
                        "django.contrib.messages", "django.contrib.staticfiles", *apps],
        DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
        CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
        DEFAULT_AUTO_FIELD="django.db.models.BigAutoField", USE_TZ=True, TIME_ZONE="UTC",
        LANGUAGE_CODE="es", LANGUAGES=[("es", "Español"), ("en", "English")],
        LOCALE_PATHS=[str(p) for p in (ROOT / "servidor").rglob("locale") if p.is_dir()],
        STATIC_URL="/static/", LOGIN_URL="login", LOGIN_REDIRECT_URL="home", LOGOUT_REDIRECT_URL="home",
        PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
        MIDDLEWARE=["django.contrib.sessions.middleware.SessionMiddleware",
                    "django.middleware.locale.LocaleMiddleware", "django.middleware.common.CommonMiddleware",
                    "django.middleware.csrf.CsrfViewMiddleware",
                    "django.contrib.auth.middleware.AuthenticationMiddleware",
                    "django.contrib.messages.middleware.MessageMiddleware"],
        TEMPLATES=[{"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True,
                    "DIRS": [ROOT / "servidor" / "templates"],
                    "OPTIONS": {"context_processors": [
                        "django.template.context_processors.request", "django.template.context_processors.i18n",
                        "django.contrib.auth.context_processors.auth",
                        "django.contrib.messages.context_processors.messages"]}}],
    )
    django.setup()
    from django.contrib.auth import get_user_model
    from django.core.management import call_command
    from django.test import Client
    from servidor.administracion import actividad
    from servidor.administracion.models import Project
    from servidor.agentes import presupuesto_real
    from servidor.investigacion.acciones import append, editing, timeline

    call_command("migrate", run_syncdb=True, verbosity=0)

    class Alta(HTMLParser):
        """Enviar los valores iniciales del formulario del portal, incluido CSRF."""

        def __init__(self):
            super().__init__()
            self.datos = {}
            self.dentro = False
            self.selector = None

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == "form":
                self.dentro = attrs.get("action") == "/nueva/"
            if not self.dentro:
                return
            nombre = attrs.get("name")
            tipo = attrs.get("type", "text")
            if tag == "input" and nombre and tipo not in ("submit", "button"):
                if tipo not in ("checkbox", "radio") or "checked" in attrs:
                    self.datos[nombre] = attrs.get("value", "")
            if tag == "select":
                self.selector = nombre
            if tag == "option" and self.selector and (self.selector not in self.datos or "selected" in attrs):
                self.datos[self.selector] = attrs.get("value", "")

        def handle_endtag(self, tag):
            if tag == "form":
                self.dentro = False
            if tag == "select":
                self.selector = None

    def sesion(nombre):
        usuario = get_user_model().objects.create_superuser(
            username=nombre, email=nombre + "@example.invalid", password="ficticia")
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(usuario)
        return cliente

    titular = sesion("titular")
    alta = Alta()
    alta.feed(titular.get("/nueva/").content.decode())
    alta.datos["question"] = "Pregunta ficticia de La Horda"
    creada = titular.post("/nueva/", alta.datos)
    assert creada.status_code == 302
    proyecto = Project.objects.select_related("root").get()
    url = f"/gestion/p/{proyecto.pk}/"
    consulta = dict(pregunta="P1", desde="1", consumo="semana")
    modelos = presupuesto_real.perfiles()
    ids = {nombre: hashlib.sha256(nombre.encode()).hexdigest() for nombre in modelos}
    if not timeline(proyecto.pk, event_id=proyecto.root_id).filter(kind="round.start").exists():
        with editing(proyecto.pk) as p:
            append(p, p.root_id, kind="round.start", actor_id=proyecto.root.author_id,
                   reason="Convocatoria ficticia", data={})
    for actor in ids.values():
        with editing(proyecto.pk) as p:
            append(p, p.root_id, kind="round.initial", actor_id=actor, reason="Depósito ficticio",
                   data={"proposal": {"schema_version": 2, "answer": "ORIGINAL-PRIVADO"}})

    corte = timeline(proyecto.pk).order_by("-sequence").first().sequence
    privados = (*ids.values(), "ORIGINAL-PRIVADO", "PERMISO-PRIVADO", "INTENCION-PRIVADA")
    for idioma in ("es", "en"):
        def leer(destino, params=None):
            respuesta = titular.get(destino, params, HTTP_ACCEPT_LANGUAGE=idioma)
            assert respuesta.status_code == 200
            cuerpo = respuesta.content.decode()
            assert all(dato not in cuerpo for dato in privados)
            assert f'data-idioma="{idioma}"' in cuerpo and 'data-rama="P1"' in cuerpo
            assert 'data-consumo="semana"' in cuerpo
            return cuerpo

        en = idioma == "en"
        motivo = "Waiting <P1>" if en else "En espera <P1>"
        # Doble solo de la proyección para la vista del titular. No concede permisos.
        flujo = None
        for configurado, listo, activo, nara in (
            (False, False, False, True), (True, True, False, True),
            (True, True, True, True), (True, False, True, False), (True, False, False, False),
        ):
            estado = dict(configured=configurado, ready=listo, active=activo, manage=True,
                          reason_text="" if listo else motivo, permit="PERMISO-PRIVADO",
                          intent="INTENCION-PRIVADA", profiles=[
                              dict(name=n, model=m, online=n == "Atlas" or nara, agent_id=ids[n])
                              for n, m in modelos.items()])
            with patch.object(actividad, "_panel_connection", return_value=estado):
                html = leer(url, consulta)
            caja = re.search(r'<div id="conexion-fundadores".*?</div>', html, re.S)[0]
            assert f'data-corte="{corte}"' in caja and "fundadores/#modo-real" in caja
            assert 'data-perfil="Atlas" data-conectado="1"' in caja
            assert f'data-perfil="Nara" data-conectado="{int(nara)}"' in caja
            for clave, valor in (("configured", configurado), ("ready", listo), ("active", activo)):
                assert f'data-{clave}="{int(valor)}"' in caja
            configuracion = ("Configured" if en else "Configurada") if configurado else (
                "Not configured" if en else "Sin configurar")
            preparacion = ("Ready" if en else "Listo") if listo else ("Not ready" if en else "No está listo")
            permiso = ("Real-mode permission is active." if en else "El permiso del modo real está vigente.") if activo else (
                "No active permission" if en else "Sin permiso vigente")
            assert all(texto in caja for texto in (configuracion, preparacion, permiso))
            assert (motivo.replace("<P1>", "&lt;P1&gt;") in caja) == (not listo) and "<P1>" not in caja
            assert ("Confirmed measurements" if en else "Mediciones confirmadas") in html
            assert ("Incomplete measurements" if en else "Mediciones incompletas") in html
            eventos = re.search(r'<script id="actividad-feed"[^>]*>(.*?)</script>', html, re.S)[1]
            if flujo is not None:
                assert eventos == flujo
            flujo = eventos

        with patch.object(actividad, "_panel_connection", side_effect=AssertionError("Diagnóstico histórico")):
            pasado = leer(url, dict(consulta, hasta=str(corte)))
        assert 'id="conexion-fundadores"' not in pasado and "crearSondeo(" not in pasado
        enlace = re.search(r'<a href="([^"]+)" data-volver-en-vivo>([^<]+)</a>', pasado)
        assert enlace and enlace[2] == ("Return to live activity" if en else "Volver a la actividad en vivo")
        destino = unescape(enlace[1])
        partes = urlsplit(destino)
        assert partes.path == url and partes.fragment == "fundadores"
        assert parse_qs(partes.query) == {k: [v] for k, v in consulta.items()}
        directo = leer(destino)
        assert 'id="conexion-fundadores"' in directo and 'id="actividad-viva"' in directo
        assert f'data-corte="{corte}"' in directo

        with patch.object(actividad, "_panel_connection", return_value=None):
            html = leer(url, consulta)
        caja = re.search(r'<div id="conexion-fundadores".*?</div>', html, re.S)[0]
        assert 'data-disponible="0"' in caja and 'data-perfil=' not in caja
        assert 'data-perfiles="0"' in caja and "fundadores/#modo-real" not in caja

        incompleto = dict(configured=True, ready=False, active=False, manage=True,
                          reason_text="Motivo <P1>", permit="PERMISO-PRIVADO",
                          intent="INTENCION-PRIVADA",
                          profiles=[dict(name="Atlas", model=modelos["Atlas"], online=False,
                                         agent_id=ids["Atlas"])])
        with patch.object(actividad, "_panel_connection", return_value=incompleto):
            html = leer(url, consulta)
        caja = re.search(r'<div id="conexion-fundadores".*?</div>', html, re.S)[0]
        assert 'data-disponible="0"' in caja and 'data-perfil=' not in caja
        assert all(f'data-{campo}=' not in caja for campo in ("configured", "ready", "active"))
        assert "fundadores/#modo-real" in caja and "Motivo" not in caja

    for cliente in (Client(), sesion("ajeno")):
        respuesta = cliente.get(url, consulta)
        assert respuesta.status_code in (302, 403)
        assert all(dato not in respuesta.content.decode() for dato in (*privados, "conexion-fundadores", "actividad-feed"))
    assert timeline(proyecto.pk).order_by("-sequence").first().sequence == corte


SONDEO = r"""
const assert = require("node:assert/strict");
const api = require("./servidor/administracion/templates/portal/actividad.js");
const proyecto = "ficticio";
const apuntes = [
    {clase: "reserva", clave: "r", unidad: "tokens", valor: 41},
    {clase: "medida", clave: "m", unidad: "tokens", valor: 0, completa: true},
    {clase: "medida", clave: "i", unidad: "tokens", valor: null, completa: false}
];
function tramo(datos = apuntes) {
    return api.instantanea(proyecto, 1, [
        {proyecto, orden: 1, pregunta: "P1", ultimaActividad: "P1", apuntes: datos}
    ], "P1");
}

// Solo se imitan los nodos que toca el adaptador. El sondeo, la validación
// del historial y la presentación son los del panel.
function caja(idioma, ready, active, motivo) {
    const filas = ["Atlas", "Nara"].map(perfil => ({
        dataset: {perfil, conectado: perfil === "Atlas" ? "1" : ready}
    }));
    const enlace = {isEqualNode: otro => otro?.gestion === true, gestion: true};
    return {
        dataset: {proyecto, idioma, corte: "1", perfiles: "2", configured: "1", ready, active},
        isEqualNode: () => false,
        querySelectorAll(selector) { return selector === "[data-perfil]" ? this.lista.filas : []; },
        querySelector(selector) { return selector === "a" ? enlace : this.lista; },
        lista: {motivo, filas, replaceWith(otra) { Object.assign(this, otra); }}
    };
}

async function recorrer(idioma) {
    const actual = caja(idioma, "0", "0", "espera");
    const enlace = actual.querySelector("a");
    const validar = siguiente => api.comprobarConexion(actual, siguiente, proyecto, 1, idioma);
    for (const campo of ["configured", "ready", "active"]) {
        const rota = caja(idioma, "1", "0", "");
        delete rota.dataset[campo];
        assert.throws(() => validar(rota), api.CorteInvalido);
    }
    const ajena = caja(idioma, "1", "1", "");
    ajena.querySelectorAll("[data-perfil]")[1].dataset.perfil = "Otro";
    assert.throws(() => validar(ajena), api.CorteInvalido);

    const lecturas = [], visibles = [], confirmados = [];
    const respuestas = new WeakMap();
    const turno = () => new Promise(resolve => setImmediate(resolve));
    const sondeo = api.crearSondeo({
        reloj: {setTimeout: () => 1, clearTimeout() {}},
        transporte({signal, desde}) {
            return new Promise(resolve => lecturas.push({
                signal, desde, responder(panel, datos) {
                    const lectura = tramo(datos);
                    respuestas.set(lectura, panel);
                    resolve(lectura);
                }
            }));
        },
        confirmar(lectura) {
            const panel = respuestas.get(lectura);
            validar(panel);
            api.actualizarConexion(actual, panel);
            confirmados.push(lectura.corte);
        },
        publicar: datos => visibles.push(datos)
    });
    sondeo.seleccionar(proyecto, null, tramo());
    lecturas[0].responder(caja(idioma, "1", "0", ""));
    await turno();
    const vivo = visibles.at(-1);
    assert.equal(vivo.estado, "vivo");
    assert.equal(actual.dataset.ready, "1");
    assert.equal(actual.dataset.active, "0");
    assert.equal(actual.lista.filas[1].dataset.conectado, "1");
    assert.equal(actual.lista.motivo, "");
    const texto = api.presentar(vivo, idioma);
    assert.equal(texto.medidas, "0 tokens");
    assert.equal(texto.reservas, "41 tokens");
    assert.ok(texto.incompletas.includes(idioma === "en" ? "Incomplete" : "Incompleta"));
    assert.ok(!texto.incompletas.includes("0"));

    sondeo.actualizar();
    lecturas[1].responder(caja(idioma, "1", "1", ""));
    await turno();
    assert.equal(actual.dataset.active, "1");
    assert.equal(visibles.at(-1).resumen, vivo.resumen);
    assert.equal(actual.querySelector("a"), enlace);

    // Un permiso distinto no debe llegar a la vista si se reescribió el corte.
    sondeo.actualizar();
    lecturas[2].responder(caja(idioma, "0", "0", "inválido"), []);
    await turno();
    assert.equal(visibles.at(-1).estado, "recuperando");
    assert.equal(actual.dataset.active, "1");
    sondeo.actualizar();
    assert.equal(lecturas[3].desde, null);
    sondeo.seleccionar(proyecto, 0);
    assert.ok(lecturas[3].signal.aborted);
    sondeo.seleccionar(proyecto, null, tramo());
    await turno();
    lecturas[4].responder(caja(idioma, "0", "0", "vigente"));
    await turno();
    lecturas[3].responder(caja(idioma, "1", "1", "tardía"));
    await turno();
    assert.deepEqual(confirmados, [1, 1, 1]);
    assert.equal(actual.lista.motivo, "vigente");
    assert.equal(actual.dataset.active, "0");
    assert.equal(actual.lista.filas[1].dataset.conectado, "0");
    assert.equal(visibles.at(-1).estado, "vivo");
    assert.equal(visibles.at(-1).resumen.pregunta, "P1");
    sondeo.detener();
}
function perfilConexion(nombre, conectado) {
    return {dataset: {perfil: nombre, conectado}};
}

function nodoConexion(idioma, datos, filas, conEnlace = true) {
    const enlace = conEnlace ? {isEqualNode: otro => otro?.gestion === true, gestion: true} : null;
    const lista = {
        motivo: datos.motivo ?? "",
        filas,
        replaceWith(otra) {
            this.motivo = otra.motivo;
            this.filas = otra.filas;
        }
    };
    const dataset = {proyecto, idioma, corte: "1", perfiles: String(filas.length)};
    for (const [clave, valor] of Object.entries(datos)) {
        if (clave !== "motivo") dataset[clave] = valor;
    }
    return {
        dataset, lista, enlace,
        isEqualNode: () => false,
        querySelectorAll(selector) { return selector === "[data-perfil]" ? this.lista.filas : []; },
        querySelector(selector) { return selector === "a" ? this.enlace : this.lista; },
        childNodes: [],
        replaceChildren(...hijos) { this.childNodes = hijos; }
    };
}

function completoConexion(idioma, atlas = "0", nara = "0") {
    return nodoConexion(idioma, {disponible: "1", configured: "1", ready: "0", active: "0"}, [
        perfilConexion("Atlas", atlas), perfilConexion("Nara", nara)
    ]);
}

async function transiciones(idioma) {
    const lleno = completoConexion(idioma);
    const inicial = nodoConexion(idioma, {disponible: "0"}, [], false);
    assert.doesNotThrow(() => api.comprobarConexion(inicial, lleno, proyecto, 1, idioma));
    const incompleto = nodoConexion(idioma,
        {configured: "1", ready: "0", active: "0"}, [perfilConexion("Atlas", "0")], true);
    assert.doesNotThrow(() => api.comprobarConexion(incompleto, lleno, proyecto, 1, idioma));

    const baja = nodoConexion(idioma, {disponible: "0"}, [], true);
    const actual = completoConexion(idioma, "1", "1");
    const enlace = actual.enlace;
    api.actualizarConexion(actual, baja);
    assert.equal(actual.dataset.disponible, "0");
    assert.equal("configured" in actual.dataset, false);
    assert.equal("ready" in actual.dataset, false);
    assert.equal("active" in actual.dataset, false);
    assert.equal(actual.lista.filas.length, 0);
    assert.equal(actual.enlace, enlace);
    assert.doesNotThrow(() => api.comprobarConexion(actual, lleno, proyecto, 1, idioma));
    api.actualizarConexion(actual, lleno);
    assert.equal(actual.dataset.disponible, "1");
    assert.equal(actual.dataset.perfiles, "2");
    assert.equal(actual.dataset.configured, "1");
    assert.equal(actual.lista.filas.length, 2);
    assert.equal(actual.enlace, enlace);

    const visibles = [], confirmados = [], lecturas = [], respuestas = new WeakMap();
    const turno = () => new Promise(resolve => setImmediate(resolve));
    const panel = nodoConexion(idioma, {configured: "1", ready: "0", active: "0"},
        [perfilConexion("Atlas", "0")], true);
    const control = panel.enlace;
    const sondeo = api.crearSondeo({
        reloj: {setTimeout: () => 1, clearTimeout() {}},
        transporte({signal, desde}) {
            return new Promise(resolve => lecturas.push({
                signal, desde,
                responder(panelRespuesta, datos) {
                    const lectura = tramo(datos);
                    respuestas.set(lectura, panelRespuesta);
                    resolve(lectura);
                }
            }));
        },
        confirmar(lectura) {
            const siguiente = respuestas.get(lectura);
            api.comprobarConexion(panel, siguiente, proyecto, 1, idioma);
            api.actualizarConexion(panel, siguiente);
            confirmados.push(lectura.corte);
        },
        publicar: datos => visibles.push(datos)
    });
    sondeo.seleccionar(proyecto, null, tramo());
    lecturas[0].responder(completoConexion(idioma, "1", "0"));
    await turno();
    assert.equal(panel.lista.filas.length, 2);
    assert.equal(panel.dataset.ready, "0");
    assert.equal(visibles.at(-1).estado, "vivo");
    assert.equal(visibles.at(-1).resumen.pregunta, "P1");
    assert.equal(visibles.at(-1).resumen.corte, 1);
    sondeo.actualizar();
    lecturas[1].responder(nodoConexion(idioma, {disponible: "0"}, [], true));
    await turno();
    assert.equal(panel.lista.filas.length, 0);
    assert.equal(panel.dataset.disponible, "0");
    assert.equal(panel.enlace, control);
    assert.equal(visibles.at(-1).estado, "vivo");
    assert.equal(visibles.at(-1).resumen.pregunta, "P1");
    assert.equal(visibles.at(-1).resumen.corte, 1);
    sondeo.actualizar();
    lecturas[2].responder(completoConexion(idioma, "0", "0"));
    await turno();
    assert.equal(panel.dataset.disponible, "1");
    assert.equal(panel.lista.filas.length, 2);
    assert.equal(panel.enlace, control);
    assert.deepEqual(confirmados, [1, 1, 1]);
    assert.equal(visibles.at(-1).resumen.pregunta, "P1");

    // Recorrido inverso: un diagnóstico parcial con permiso activo no puede
    // sustituir a la pareja completa ni presentarse como disponible.
    const parcialActivo = nodoConexion(idioma,
        {configured: "1", ready: "1", active: "1"}, [perfilConexion("Atlas", "1")], true);
    assert.throws(() => api.comprobarConexion(panel, parcialActivo, proyecto, 1, idioma),
        api.CorteInvalido);
    assert.equal(panel.dataset.disponible, "1");
    assert.equal(panel.dataset.active, "0");
    assert.equal(panel.lista.filas.length, 2);
    sondeo.actualizar();
    lecturas[3].responder(parcialActivo);
    await turno();
    assert.equal(visibles.at(-1).estado, "recuperando");
    assert.equal(visibles.at(-1).resumen.corte, 1);
    assert.equal(panel.dataset.disponible, "1");
    assert.equal(panel.dataset.active, "0");
    assert.equal(panel.lista.filas.length, 2);
    sondeo.actualizar();
    assert.equal(lecturas[4].desde, null);
    lecturas[4].responder(completoConexion(idioma, "1", "0"));
    await turno();
    assert.equal(visibles.at(-1).estado, "vivo");
    assert.equal(visibles.at(-1).resumen.corte, 1);
    assert.equal(panel.dataset.disponible, "1");
    assert.equal(panel.dataset.active, "0");
    assert.equal(panel.lista.filas.length, 2);
    assert.equal(panel.lista.filas[0].dataset.conectado, "1");
    assert.equal(panel.lista.filas[1].dataset.conectado, "0");
    assert.deepEqual(confirmados, [1, 1, 1, 1]);
    sondeo.detener();
}

recorrer("es")
    .then(() => recorrer("en"))
    .then(() => transiciones("es"))
    .then(() => transiciones("en"))
    .catch(error => {
        console.error(error);
        process.exitCode = 1;
    });
"""


class PruebasPanelVivo15(unittest.TestCase):
    def _aislado(self, *orden):
        entorno = {"PATH": os.defpath, "LANG": "C.UTF-8", "PYTHONIOENCODING": "utf-8",
                   "PYTHONDONTWRITEBYTECODE": "1", "LA_HORDA_SOLO_FICTICIOS": "1"}
        resultado = subprocess.run(orden, cwd=ROOT, env=entorno, capture_output=True,
                                   encoding="utf-8", timeout=240)
        self.assertEqual(resultado.returncode, 0, resultado.stdout + resultado.stderr)

    def test_diagnostico_privado_bilingue_y_regreso_a_la_rama(self):
        self._aislado(sys.executable, "-B", "-c", "from pruebas.test_panel_vivo_15 import _portal; _portal()")

    def test_mismo_corte_medicion_cero_reserva_incertidumbre_y_respuesta_tardia(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "Se necesita Node.js para comprobar el sondeo local")
        self._aislado(node, "-e", SONDEO)
