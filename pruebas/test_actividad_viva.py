"""La Horda. Pruebas aisladas del sondeo con Python 3 y Node.js 18 o posterior.

Solo bibliotecas estándar. Cada caso usa un proceso independiente, un reloj
manual y proyectos ficticios. No requiere un servidor ni un navegador.
"""

from pathlib import Path
from shutil import which
import subprocess
import unittest


MODULO = (
    Path(__file__).resolve().parents[1]
    / "servidor/administracion/templates/portal/actividad.js"
)

ENTORNO = r"""
"use strict";
const assert = require("node:assert/strict");
const ruta = process.argv[2];
const {
    CorteInvalido, derivar, instantanea, continuacion, crearSondeo,
    presentar, crearVista
} = require(ruta);

const A = "Huerto ficticio";
const B = "Taller ficticio";
const fase = {es: "Preparación", en: "Preparation"};
const evento = (proyecto, orden, cambios = {}) => ({
    proyecto, orden, ultimaActividad: "Anotación " + orden, ...cambios
});
const primero = evento(A, 1, {
    fase, pregunta: "P1", actor: "Ada", momento: "10:00",
    bloqueo: {es: "Falta una decisión", en: "Decision required"},
    proximaAccion: {es: "Revisar P1", en: "Review P1"}
});
const segundo = evento(A, 3, {
    actor: "Sol", momento: "10:02", bloqueo: null,
    ultimaActividad: {es: "Decisión registrada", en: "Decision recorded"},
    proximaAccion: {es: "Leer la respuesta", en: "Read the answer"}
});
const tercero = evento(A, 7, {fase: "F2", pregunta: "P2", proximaAccion: null});
const inicial = () => instantanea(A, 1, [primero]);
const avanzar = () => new Promise(resolve => setImmediate(resolve));

function crearReloj() {
    let indice = 0;
    const turnos = new Map();
    return {
        setTimeout(fn, ms) {
            turnos.set(++indice, {fn, ms});
            return indice;
        },
        clearTimeout(id) { turnos.delete(id); },
        unico(ms) {
            assert.equal(turnos.size, 1);
            const [id, turno] = turnos.entries().next().value;
            assert.equal(turno.ms, ms);
            return {id, fn: turno.fn};
        },
        disparar(ms) {
            const {id, fn} = this.unico(ms);
            turnos.delete(id);
            fn();
        },
        vacio() { assert.equal(turnos.size, 0); }
    };
}

function banco(vista = () => {}) {
    const reloj = crearReloj();
    const llamadas = [];
    const publicaciones = [];
    let activas = 0;
    let maximo = 0;
    function transporte(peticion) {
        activas++;
        maximo = Math.max(maximo, activas);
        // Se permite resolver tarde incluso tras abortar. Así se verifica
        // la exclusión aunque el adaptador no coopere de inmediato.
        return new Promise((resolver, rechazar) => {
            llamadas.push({...peticion, resolver, rechazar});
        }).finally(() => { activas--; });
    }
    const panel = crearSondeo({
        transporte, reloj, intervalo: 10, plazo: 60,
        publicar(datos) {
            publicaciones.push(datos);
            vista(datos);
        }
    });
    return {
        reloj, panel, llamadas, publicaciones,
        ultima: () => publicaciones.at(-1),
        async responder(dato) {
            assert.equal(activas, 1);
            llamadas.at(-1).resolver(dato);
            await avanzar();
        },
        async fallar(error) {
            assert.equal(activas, 1);
            llamadas.at(-1).rechazar(error);
            await avanzar();
        },
        cerrar() {
            panel.detener();
            reloj.vacio();
            assert.equal(activas, 0);
            assert.equal(maximo, 1);
        }
    };
}
"""


@unittest.skipUnless(which("node"), "Falta Node.js para comprobar el sondeo")
class ActividadViva(unittest.TestCase):
    def comprobar(self, caso):
        programa = (
            ENTORNO
            + "\n(async function caso() {\n"
            + caso
            + "\n})().then(() => console.log('fin'));\n"
        )
        resultado = subprocess.run(
            ["node", "--unhandled-rejections=strict", "-", str(MODULO)],
            input=programa,
            encoding="utf-8",
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(resultado.returncode, 0, resultado.stderr)
        self.assertEqual(resultado.stdout.strip(), "fin", resultado.stderr)

    def test_proyecto_corte_orden_duplicados_y_cambios_explicitos(self):
        self.comprobar(r"""
        const otro = evento(B, 3, {fase: "B", actor: "Luz", pregunta: "B1"});
        const archivo = Object.freeze([tercero, segundo, otro, primero, {...segundo}]);
        const antes = JSON.stringify(archivo);
        const inicio = derivar(A, 0, archivo);
        assert.equal(inicio.ultimaActividad, null);
        assert.equal(inicio.fase, null);
        assert.equal(inicio.proximaAccion, null);
        const uno = derivar(A, 1, archivo);
        assert.equal(uno.bloqueo.es, "Falta una decisión");
        assert.equal(uno.actor, "Ada");
        const tres = derivar(A, 3, archivo);
        assert.deepEqual(tres.fase, fase);
        assert.equal(tres.pregunta, "P1");
        assert.equal(tres.bloqueo, null);
        assert.equal(tres.actor, "Sol");
        assert.equal(tres.momento, "10:02");
        assert.equal(tres.ultimaActividad.es, "Decisión registrada");
        assert.equal(tres.proximaAccion.en, "Read the answer");
        assert.equal(derivar(B, 3, archivo).actor, "Luz");
        const siete = derivar(A, 7, archivo);
        assert.equal(siete.fase, "F2");
        assert.equal(siete.pregunta, "P2");
        assert.equal(siete.actor, null);
        assert.equal(siete.momento, null);
        assert.equal(siete.proximaAccion, null);
        assert.equal(JSON.stringify(archivo), antes);
        assert.throws(() => { tres.fase.es = "Otra"; }, TypeError);
        assert.throws(() => { tres.actor = "Otra"; }, TypeError);
        assert.equal(uno.bloqueo.en, "Decision required");
        assert.throws(() => derivar(A, 3, [segundo, evento(A, 3)]), CorteInvalido);
        assert.throws(() => instantanea(A, 3, [otro]), CorteInvalido);
        assert.throws(() => continuacion(A, 3, 7, [segundo]), CorteInvalido);
        assert.throws(() => instantanea(A, 1, [segundo]), CorteInvalido);
        assert.throws(() => derivar(A, -1, []), CorteInvalido);
        """)

    def test_reservas_estimaciones_y_medidas_no_se_suman(self):
        self.comprobar(r"""
        const dato = (clase, valor, extra = {}) => ({
            clase, clave: "turno", unidad: "u", valor, ...extra
        });
        const a = evento(A, 1, {apuntes: [
            dato("reserva", 8), dato("estimacion", 6.5),
            dato("medida", 2, {completa: false}),
            dato("medida", null, {clave: "espera", unidad: "s"}),
            dato("medida", 0, {clave: "otro", completa: true})
        ]});
        const b = evento(A, 2, {apuntes: [
            dato("reserva", 5), dato("medida", 4, {completa: true})
        ]});
        const c = evento(A, 3, {apuntes: [
            {clase: "reserva", clave: "turno", retirar: true}
        ]});
        const archivo = [c, a, b, {...b}];
        const base = derivar(A, 1, archivo);
        assert.deepEqual(base.reservas.map(d => d.valor), [8]);
        assert.deepEqual(base.estimaciones.map(d => d.valor), [6.5]);
        assert.deepEqual(base.medidas.map(d => d.valor), [0]);
        assert.deepEqual(base.incompletas.map(d => d.valor), [null, 2]);
        const es = presentar({estado: "vivo", resumen: base}, "es-CO");
        const en = presentar({estado: "vivo", resumen: base}, "en-GB");
        assert.equal(es.reservas, "8 u");
        assert.equal(es.estimaciones, "6,5 u");
        assert.equal(es.medidas, "0 u");
        assert.equal(es.incompletas, "— s (Incompleta) · 2 u (Incompleta)");
        assert.equal(en.estimaciones, "6.5 u");
        assert.equal(en.incompletas, "— s (Incomplete) · 2 u (Incomplete)");
        const dos = derivar(A, 2, archivo);
        assert.deepEqual(dos.reservas.map(d => d.valor), [5]);
        assert.deepEqual(dos.medidas.map(d => d.valor), [0, 4]);
        assert.deepEqual(dos.incompletas.map(d => d.valor), [null]);
        const fin = derivar(A, 3, archivo);
        assert.deepEqual(fin.reservas, []);
        assert.equal(fin.estimaciones[0].valor, 6.5);
        assert.throws(() => { base.medidas[0].valor = 1; }, TypeError);
        assert.throws(() => base.incompletas.pop(), TypeError);
        for (const valor of [null, -1, NaN, Infinity]) {
            assert.throws(() => derivar(A, 1, [
                evento(A, 1, {apuntes: [dato("medida", valor, {completa: true})]})
            ]), CorteInvalido);
        }
        const t = banco();
        t.panel.seleccionar(A, null, instantanea(A, 1, [a]));
        await t.responder(continuacion(A, 1, 2, [b]));
        assert.deepEqual(t.ultima().resumen, dos);
        t.reloj.disparar(10);
        await t.responder(continuacion(A, 2, 3, [c]));
        assert.deepEqual(t.ultima().resumen, fin);
        assert.deepEqual(t.publicaciones[0].resumen, base);
        t.cerrar();
        """)

    def test_un_solo_sondeo_y_sin_republicar_un_corte_identico(self):
        self.comprobar(r"""
        const t = banco();
        t.panel.seleccionar(A);
        assert.equal(t.llamadas[0].desde, null);
        assert.equal(t.ultima().estado, "cargando");
        t.panel.actualizar();
        t.panel.seleccionar(A);
        t.panel.actualizar();
        assert.equal(t.llamadas.length, 1);
        t.reloj.unico(60);
        const copia = inicial();
        primero.fase.es = "Búfer reutilizado";
        await t.responder(copia);
        assert.equal(t.ultima().resumen.fase.es, "Preparación");
        const expirado = t.reloj.unico(10).fn;
        t.panel.actualizar();
        expirado();
        assert.equal(t.llamadas.length, 2);
        assert.equal(t.llamadas[1].desde, 1);
        await t.responder(continuacion(A, 1, 1, []));
        assert.equal(t.publicaciones.length, 2);
        expirado();
        assert.equal(t.llamadas.length, 2);
        t.reloj.disparar(10);
        await t.responder(continuacion(A, 1, 7, [tercero, segundo]));
        assert.equal(t.ultima().resumen.pregunta, "P2");
        assert.equal(t.ultima().resumen.bloqueo, null);
        t.cerrar();
        """)

    def test_desconexion_y_reanudacion_desde_el_ultimo_corte_confirmado(self):
        self.comprobar(r"""
        const t = banco();
        t.panel.seleccionar(A);
        await t.fallar(new Error("fallo ficticio"));
        assert.equal(t.ultima().estado, "desconectado");
        assert.equal(t.ultima().resumen, null);
        t.reloj.disparar(10);
        assert.equal(t.llamadas[1].desde, null);
        await t.responder(inicial());
        const guardado = t.ultima().resumen;
        t.reloj.disparar(10);
        await t.fallar(new Error("sin enlace"));
        assert.equal(t.ultima().estado, "desconectado");
        assert.equal(t.ultima().resumen, guardado);
        t.reloj.disparar(10);
        assert.equal(t.llamadas.at(-1).desde, 1);
        await t.responder(continuacion(A, 1, 3, [segundo]));
        assert.equal(t.ultima().estado, "vivo");
        assert.deepEqual(t.ultima().resumen, derivar(A, 3, [primero, segundo]));
        assert.equal(guardado.actor, "Ada");
        t.cerrar();
        """)

    def test_respuestas_fuera_de_orden_y_recuperacion_sin_retroceso(self):
        self.comprobar(r"""
        const t = banco();
        t.panel.seleccionar(A);
        await t.responder(instantanea(A, 3, [segundo, primero]));
        const bueno = t.ultima().resumen;
        t.reloj.disparar(10);
        assert.equal(t.llamadas.at(-1).desde, 3);
        await t.responder(inicial());
        assert.equal(t.ultima().estado, "recuperando");
        assert.equal(t.ultima().resumen, bueno);
        for (const invalido of [
            instantanea(A, 3, [evento(A, 3, {actor: "Conflicto"})]),
            instantanea(A, 7, [segundo, tercero]),
            instantanea(B, 8, [evento(B, 8)]),
            continuacion(A, 3, 7, [tercero]),
            {proyecto: A, corte: 7}
        ]) {
            t.reloj.disparar(10);
            assert.equal(t.llamadas.at(-1).desde, null);
            await t.responder(invalido);
            assert.equal(t.ultima().resumen, bueno);
        }
        t.reloj.disparar(10);
        await t.fallar(new Error("sin enlace durante la recuperación"));
        assert.equal(t.ultima().resumen, bueno);
        t.reloj.disparar(10);
        assert.equal(t.llamadas.at(-1).desde, null);
        const todos = [tercero, primero, segundo];
        await t.responder(instantanea(A, 7, todos));
        assert.equal(t.ultima().estado, "vivo");
        assert.deepEqual(t.ultima().resumen, derivar(A, 7, todos));
        t.reloj.disparar(10);
        assert.equal(t.llamadas.at(-1).desde, 7);
        await t.responder(continuacion(A, 7, 7, []));
        t.cerrar();
        """)

    def test_base_incorrecta_o_caducada_exige_instantanea(self):
        self.comprobar(r"""
        for (const caducada of [false, true]) {
            const t = banco();
            t.panel.seleccionar(A, null, inicial());
            assert.equal(t.llamadas[0].desde, 1);
            if (caducada) await t.fallar(new CorteInvalido());
            else await t.responder(continuacion(A, 2, 3, [segundo]));
            assert.equal(t.ultima().resumen.corte, 1);
            assert.equal(t.ultima().estado, "recuperando");
            t.reloj.disparar(10);
            assert.equal(t.llamadas[1].desde, null);
            await t.responder(inicial());
            assert.equal(t.ultima().estado, "vivo");
            assert.equal(t.ultima().resumen, t.publicaciones[0].resumen);
            t.cerrar();
        }
        """)

    def test_cambio_de_proyecto_aborta_y_descarta_resultados_tardios(self):
        self.comprobar(r"""
        const t = banco();
        t.panel.seleccionar(A, null, inicial());
        const primera = t.llamadas[0];
        t.panel.seleccionar(B);
        assert.ok(primera.signal.aborted);
        assert.equal(t.ultima().proyecto, B);
        assert.equal(t.ultima().resumen, null);
        t.reloj.vacio();
        assert.equal(t.llamadas.length, 1);
        await t.responder(continuacion(A, 1, 3, [segundo]));
        assert.equal(t.publicaciones.length, 2);
        assert.equal(t.llamadas[1].proyecto, B);
        assert.equal(t.llamadas[1].desde, null);
        await t.responder(instantanea(B, 2, [evento(B, 2, {actor: "Luz"})]));
        assert.equal(t.ultima().resumen.actor, "Luz");
        t.reloj.disparar(10);
        t.panel.seleccionar(A);
        t.panel.seleccionar(B);
        const cantidad = t.publicaciones.length;
        await t.fallar(new Error("cancelación tardía de B"));
        assert.equal(t.publicaciones.length, cantidad);
        assert.equal(t.llamadas.at(-1).proyecto, B);
        assert.equal(t.llamadas.at(-1).desde, null);
        await t.responder(instantanea(B, 0, []));
        assert.equal(t.ultima().resumen.corte, 0);
        t.cerrar();
        """)

    def test_transporte_que_ignora_el_aborto_no_bloquea_el_sondeo(self):
        self.comprobar(r"""
        for (const cambiar of [true, false]) {
            const reloj = crearReloj();
            const llamadas = [];
            const publicaciones = [];
            const panel = crearSondeo({
                reloj, intervalo: 10, plazo: 60,
                publicar: dato => publicaciones.push(dato),
                transporte(peticion) {
                    assert.ok(llamadas.every(anterior => anterior.signal.aborted));
                    return new Promise((resolver, rechazar) =>
                        llamadas.push({...peticion, resolver, rechazar}));
                }
            });
            panel.seleccionar(A, null, inicial());
            const vencimiento = reloj.unico(60).fn;
            if (cambiar) panel.seleccionar(B);
            else reloj.disparar(60);
            await avanzar();
            assert.ok(llamadas[0].signal.aborted);
            if (!cambiar) {
                assert.equal(publicaciones.at(-1).estado, "desconectado");
                reloj.disparar(10);
            }
            vencimiento();
            panel.actualizar();
            assert.equal(llamadas.length, 2);
            const vigente = llamadas[1];
            assert.equal(vigente.proyecto, cambiar ? B : A);
            assert.equal(vigente.desde, cambiar ? null : 1);
            assert.ok(!vigente.signal.aborted);
            reloj.unico(60);
            vigente.resolver(cambiar ? instantanea(B, 2, [evento(B, 2)])
                : continuacion(A, 1, 3, [segundo]));
            await avanzar();
            const ultima = publicaciones.at(-1);
            assert.equal(ultima.estado, "vivo");
            assert.equal(ultima.resumen.corte, cambiar ? 2 : 3);
            if (cambiar) llamadas[0].resolver(inicial());
            else llamadas[0].rechazar(new Error("Error tardío"));
            await avanzar();
            assert.equal(publicaciones.at(-1), ultima);
            reloj.unico(10);
            panel.detener();
            reloj.vacio();
        }
        """)

    def test_historia_y_desmontaje_anulan_lecturas_y_temporizadores(self):
        self.comprobar(r"""
        const t = banco();
        t.panel.seleccionar(A, 0);
        t.panel.actualizar();
        assert.equal(t.llamadas.length, 0);
        assert.equal(t.publicaciones.length, 0);
        t.panel.seleccionar(A);
        const cantidad = t.publicaciones.length;
        t.panel.seleccionar(A, 1);
        assert.ok(t.llamadas[0].signal.aborted);
        t.reloj.vacio();
        await t.responder(instantanea(A, 3, [primero, segundo]));
        t.panel.actualizar();
        t.panel.repintar();
        assert.equal(t.publicaciones.length, cantidad);
        assert.equal(t.llamadas.length, 1);
        t.reloj.vacio();
        t.panel.seleccionar(A);
        await t.responder(inicial());
        const espera = t.reloj.unico(10).fn;
        t.panel.seleccionar(B, 2);
        espera();
        assert.equal(t.llamadas.length, 2);
        t.reloj.vacio();
        t.panel.seleccionar(B);
        t.panel.detener();
        t.panel.detener();
        assert.ok(t.llamadas.at(-1).signal.aborted);
        const antes = t.publicaciones.length;
        await t.fallar(new Error("tarde"));
        assert.equal(t.publicaciones.length, antes);
        t.cerrar();
        """)

    def test_regreso_al_corte_historico_descarta_tardios_y_conserva_foco(self):
        self.comprobar(r"""
        const escrituras = [];
        function nodo(clave) {
            let contenido = "";
            return Object.freeze({
                nodeType: 3,
                get data() { return contenido; },
                set data(valor) {
                    escrituras.push(clave);
                    contenido = valor;
                }
            });
        }
        const nodos = Object.fromEntries([
            "estado", "fase", "pregunta", "actor", "momento",
            "ultimaActividad", "proximaAccion", "bloqueo"
        ].map(clave => [clave, nodo(clave)]));
        const entrada = {
            value: "texto en edición", selectionStart: 2, selectionEnd: 7,
            blur() { document.activeElement = null; },
            setSelectionRange(inicio, fin) {
                this.selectionStart = inicio;
                this.selectionEnd = fin;
            }
        };
        globalThis.document = {activeElement: entrada};
        function comprobarEdicion(inicio, fin) {
            assert.equal(document.activeElement, entrada);
            assert.equal(entrada.value, "texto en edición");
            assert.equal(entrada.selectionStart, inicio);
            assert.equal(entrada.selectionEnd, fin);
        }
        let historico = true;
        const vista = crearVista({
            idioma: () => "es",
            esActual: proyecto => !historico && proyecto === A,
            nodos
        });
        const t = banco(vista);
        t.panel.seleccionar(A, 1);
        assert.equal(t.llamadas.length, 0);
        historico = false;
        t.panel.seleccionar(A, null, inicial());
        assert.equal(t.llamadas[0].desde, 1);
        assert.equal(nodos.fase.data, "Preparación");
        comprobarEdicion(2, 7);
        escrituras.length = 0;
        historico = true;
        t.panel.seleccionar(A, 1);
        assert.ok(t.llamadas[0].signal.aborted);
        t.reloj.vacio();
        comprobarEdicion(2, 7);
        // El usuario cambia la selección mientras la lectura sigue pendiente.
        entrada.setSelectionRange(9, 16);
        await t.responder(continuacion(A, 1, 3, [segundo]));
        assert.equal(t.publicaciones.length, 1);
        assert.deepEqual(escrituras, []);
        assert.equal(nodos.actor.data, "Ada");
        comprobarEdicion(9, 16);
        // Una publicación ya encolada cambiaría el actor si la vista la aceptara.
        vista({...t.ultima(), estado: "vivo", resumen: derivar(A, 3, [primero, segundo])});
        t.panel.actualizar();
        t.panel.repintar();
        assert.equal(t.publicaciones.length, 1);
        assert.deepEqual(escrituras, []);
        assert.equal(t.llamadas.length, 1);
        t.reloj.vacio();
        comprobarEdicion(9, 16);
        historico = false;
        t.panel.seleccionar(A);
        assert.equal(t.llamadas.length, 2);
        assert.notEqual(nodos.actor.data, "Sol");
        comprobarEdicion(9, 16);
        await t.responder(instantanea(A, 3, [primero, segundo]));
        assert.equal(t.ultima().estado, "vivo");
        assert.equal(t.ultima().resumen.corte, 3);
        assert.equal(nodos.actor.data, "Sol");
        comprobarEdicion(9, 16);
        t.cerrar();
        """)

    def test_vencimiento_no_solapa_ni_acepta_una_respuesta_tardia(self):
        self.comprobar(r"""
        const t = banco();
        t.panel.seleccionar(A, null, inicial());
        t.reloj.disparar(60);
        assert.equal(t.ultima().estado, "desconectado");
        assert.ok(t.llamadas[0].signal.aborted);
        t.panel.actualizar();
        assert.equal(t.llamadas.length, 1);
        await t.responder(continuacion(A, 1, 3, [segundo]));
        assert.equal(t.ultima().resumen.corte, 1);
        t.reloj.disparar(10);
        assert.equal(t.llamadas.at(-1).desde, 1);
        await t.responder(continuacion(A, 1, 3, [segundo]));
        assert.equal(t.ultima().resumen.corte, 3);
        assert.equal(t.ultima().estado, "vivo");
        t.cerrar();
        """)

    def test_vista_textual_con_foco_idioma_y_proteccion_de_historia(self):
        self.comprobar(r"""
        const escrituras = [];
        function nodo(clave) {
            let contenido = "";
            return Object.freeze({
                nodeType: 3,
                get data() { return contenido; },
                set data(valor) {
                    escrituras.push(clave);
                    contenido = valor;
                }
            });
        }
        const nodos = Object.fromEntries([
            "estado", "fase", "pregunta", "actor", "momento",
            "ultimaActividad", "proximaAccion", "bloqueo"
        ].map(clave => [clave, nodo(clave)]));
        const entrada = Object.freeze({
            value: "texto en edición", selectionStart: 2, selectionEnd: 7
        });
        globalThis.document = Object.freeze({activeElement: entrada});
        let idioma = "es";
        let seleccionado = A;
        let historico = false;
        const opciones = {
            idioma: () => idioma,
            esActual: proyecto => !historico && proyecto === seleccionado
        };
        assert.throws(() => crearVista({
            ...opciones, nodos: {pregunta: {nodeType: 1}}
        }), CorteInvalido);
        const vista = crearVista({...opciones, nodos});
        const t = banco(vista);
        t.panel.seleccionar(A, null, inicial());
        assert.equal(nodos.estado.data, "Actualizando");
        assert.equal(nodos.fase.data, "Preparación");
        assert.equal(nodos.bloqueo.data, "Falta una decisión");
        assert.equal(nodos.pregunta.data, "P1");
        escrituras.length = 0;
        await t.responder(continuacion(A, 1, 3, [segundo]));
        assert.equal(nodos.estado.data, "Al día");
        assert.equal(nodos.actor.data, "Sol");
        assert.equal(nodos.bloqueo.data, "—");
        assert.equal(nodos.momento.data, "10:02");
        assert.ok(!escrituras.includes("pregunta"));
        assert.ok(!escrituras.includes("fase"));
        idioma = "en-US";
        t.panel.repintar();
        assert.equal(t.llamadas.length, 1);
        assert.equal(nodos.estado.data, "Up to date");
        assert.equal(nodos.fase.data, "Preparation");
        assert.equal(nodos.proximaAccion.data, "Read the answer");
        assert.equal(nodos.ultimaActividad.data, "Decision recorded");
        escrituras.length = 0;
        t.panel.repintar();
        assert.deepEqual(escrituras, []);
        t.reloj.disparar(10);
        await t.fallar(new Error("sin enlace"));
        assert.deepEqual(escrituras, ["estado"]);
        assert.equal(nodos.estado.data, "Offline");
        const literal = "<b>Texto aportado por el proyecto</b>";
        t.reloj.disparar(10);
        await t.responder(continuacion(A, 3, 7, [{...tercero, pregunta: literal}]));
        assert.equal(nodos.pregunta.data, literal);
        assert.equal(document.activeElement, entrada);
        assert.equal(entrada.selectionStart, 2);
        assert.equal(entrada.selectionEnd, 7);
        escrituras.length = 0;
        historico = true;
        vista(t.publicaciones[0]);
        historico = false;
        seleccionado = B;
        vista(t.publicaciones[0]);
        assert.deepEqual(escrituras, []);
        t.cerrar();
        """)

    def test_carga_como_script_sin_tocar_formulario_p1_ni_iniciar_lecturas(self):
        self.comprobar(r"""
        const vm = require("node:vm");
        const fs = require("node:fs");
        const prohibido = () => assert.fail("Efecto al cargar el script");
        const contexto = {
            document: new Proxy({}, {get: prohibido, set: prohibido}),
            addEventListener: prohibido, setTimeout: prohibido,
            setInterval: prohibido, fetch: prohibido
        };
        vm.runInNewContext(fs.readFileSync(ruta, "utf8"), contexto);
        const api = contexto.LaHordaActividad;
        assert.equal(typeof api.crearSondeo, "function");
        assert.ok(Object.isFrozen(api));
        assert.equal(api.derivar(A, 0, []).pregunta, null);
        """)

    def test_adaptador_sustituido_con_cancelacion_cooperativa_y_corte_cero(self):
        self.comprobar(r"""
        const reloj = crearReloj();
        const publicaciones = [];
        const pasos = [];
        const panel = crearSondeo({
            reloj, intervalo: 10, plazo: 60,
            publicar: dato => publicaciones.push(dato),
            transporte({proyecto, desde, signal}) {
                pasos.push([proyecto, desde]);
                if (proyecto === A) {
                    return new Promise((resolve, reject) => {
                        signal.addEventListener("abort", () => {
                            pasos.push("cancelada");
                            reject(new Error("interrumpida"));
                        }, {once: true});
                    });
                }
                if (desde === null) return Promise.resolve(instantanea(B, 0, []));
                return Promise.resolve(continuacion(B, 0, 4, [evento(B, 4)]));
            }
        });
        panel.seleccionar(A);
        panel.seleccionar(B);
        await avanzar();
        assert.deepEqual(pasos, [[A, null], "cancelada", [B, null]]);
        assert.equal(publicaciones.at(-1).resumen.corte, 0);
        reloj.disparar(10);
        await avanzar();
        assert.deepEqual(pasos.at(-1), [B, 0]);
        assert.equal(publicaciones.at(-1).resumen.corte, 4);
        assert.deepEqual(publicaciones.map(dato => dato.estado),
            ["cargando", "cargando", "vivo", "vivo"]);
        panel.detener();
        reloj.vacio();
        """)


if __name__ == "__main__":
    unittest.main()
