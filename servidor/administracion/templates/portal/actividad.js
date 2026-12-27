/*
 * La Horda | Actividad de un panel. Cargar una vez, sin arranque automático.
 *
 * Interfaz LOCAL. El adaptador de J21/J28 debe comprobar la pertenencia,
 * el orden y la cobertura antes de construir una instantánea o continuación.
 * Nunca se interpreta aquí una respuesta de servidor. Proyecto es una clave
 * local estable. Corte y orden son posiciones locales comparables dentro
 * del proyecto, independientes del reloj, del idioma y del orden de llegada.
 * Pueden tener saltos. El adaptador conserva la correspondencia con el
 * cursor real y solo entrega intervalos completos, incluso si hay páginas.
 * instantanea y continuacion admiten una rama opcional al final. Cuando
 * se indica, solo aceptan eventos de esa pregunta o sin pregunta. El
 * resumen anterior debe ser del mismo proyecto y de la misma selección.
 *
 * Un evento local incluye proyecto, orden y ultimaActividad. actor y momento
 * pertenecen a esa actividad. Los cambios de fase, pregunta, bloqueo y
 * proximaAccion persisten hasta otro cambio. null los borra explícitamente.
 * El bloqueo pertenece a la pregunta vigente tras aplicar el evento. Se
 * conserva por pregunta y el resumen proyecta solo el de la pregunta vigente,
 * de modo que nunca se muestra el bloqueo de otra rama.
 * Los textos son literales del proyecto o pares {es, en} para la interfaz.
 * El adaptador traduce los tipos de evento acordados a esos cambios.
 *
 * Una instancia por panel. seleccionar(clave) entra en vivo. Si el panel
 * ya tiene datos, seleccionar(clave, null, instantaneaInicial) los conserva
 * en la primera lectura. Una selección viva repetida es idempotente.
 * seleccionar(clave, corte) suspende antes de mostrar historia, incluso
 * para el corte cero. repintar() al cambiar de idioma, actualizar() al
 * reconectar, desconectar() al perder la red y detener() antes de
 * desmontar. No hay escrituras de negocio. El formulario sigue creando
 * y solo el botón administrativo junto a P1 inicia la investigación.
 * Ninguno se enlaza a este módulo.
 */
(function (raiz, construir) {
    "use strict";
    const api = construir();
    if (typeof module === "object" && module.exports) module.exports = api;
    else raiz.LaHordaActividad = api;
})(globalThis, function () {
    "use strict";

    const persistentes = ["fase", "pregunta", "bloqueo", "proximaAccion"];
    const clases = ["reserva", "estimacion", "medida"];
    const tiene = (objeto, clave) => Object.prototype.hasOwnProperty.call(objeto, clave);
    const esTexto = valor => typeof valor === "string" && valor.trim() !== "";
    const posicion = valor => Number.isSafeInteger(valor) && valor >= 0;

    // El adaptador también puede rechazar con CorteInvalido si ya no
    // puede reanudar desde la posición solicitada.
    class CorteInvalido extends TypeError {}

    function exigir(condicion) {
        if (!condicion) throw new CorteInvalido("Actividad de La Horda no válida");
    }

    function texto(valor) {
        if (valor === null || esTexto(valor)) return valor;
        exigir(valor && esTexto(valor.es) && esTexto(valor.en));
        return Object.freeze({es: valor.es, en: valor.en});
    }

    // El par (clase, clave) identifica un saldo o lectura, no un incremento.
    // Las revisiones sustituyen a la anterior dentro de su propia clase.
    // Solo una medida explícitamente completa puede figurar como tal.
    function apunte(dato) {
        exigir(dato && typeof dato === "object");
        const {clase, clave, valor, unidad} = dato;
        exigir(clases.includes(clase) && esTexto(clave));
        if (dato.retirar === true) return {clase, clave, retirar: true};
        const incompleta = clase === "medida" && dato.completa !== true;
        exigir((Number.isFinite(valor) && valor >= 0) ||
            (incompleta && valor === null));
        exigir(esTexto(unidad));
        return Object.freeze({
            clase, clave, valor, unidad, incompleta,
            etiqueta: texto(dato.etiqueta ?? null)
        });
    }

    function cambio(evento) {
        exigir(evento.ultimaActividad != null);
        const copia = {
            ultimaActividad: texto(evento.ultimaActividad),
            actor: texto(evento.actor ?? null),
            momento: texto(evento.momento ?? null)
        };
        for (const campo of persistentes) {
            if (tiene(evento, campo)) copia[campo] = texto(evento[campo]);
        }
        const apuntes = tiene(evento, "apuntes") ? evento.apuntes : [];
        exigir(Array.isArray(apuntes));
        copia.apuntes = apuntes.map(apunte);
        return copia;
    }

    function vacio(proyecto) {
        return {
            proyecto, corte: 0, fase: null, pregunta: null, bloqueo: null,
            proximaAccion: null, ultimaActividad: null, actor: null, momento: null,
            reservas: [], estimaciones: [], medidas: [], incompletas: []
        };
    }

    // La selección no se deduce de la última pregunta: puede haber solo
    // movimientos generales. Conservar la forma pública del resumen.
    const contextoDe = new WeakMap();

    // Dos historiales pueden terminar con el mismo resumen aunque difieran
    // en la autoría de un hito o en una reserva que ya se liquidó.
    function comprobarPrefijo(conocidos, corte, cambios) {
        let cantidad = 0;
        for (const [orden, datos] of cambios) {
            if (orden > corte) continue;
            exigir(JSON.stringify(conocidos.get(orden)) === JSON.stringify(datos));
            cantidad++;
        }
        exigir(cantidad === conocidos.size);
    }

    // Los hitos abarcan todas las ramas, incluso si el flujo vivo se filtra
    // por pregunta. Los saldos y bloqueos sí pueden cambiar en el nuevo corte.
    function comprobarHitos(anterior, siguiente, proyecto, corte) {
        function hitos(panel, limite) {
            exigir(panel.dataset.proyecto === proyecto && posicion(limite) &&
                panel.dataset.corte === String(limite));
            // Antes del primer hito también pueden truncarse los saldos y las
            // ramas. El cierre automático del HTML no acredita su recepción.
            if (anterior.lastElementChild?.dataset.finFundadores !== undefined) {
                exigir(panel.lastElementChild?.dataset.finFundadores === String(limite));
            }
            const lista = new Map();
            let ultimo = 0;
            for (const fila of panel.querySelectorAll("[data-hito]")) {
                const orden = Number(fila.dataset.hito);
                exigir(posicion(orden) && orden > ultimo && orden <= limite &&
                    fila.dataset.hito === String(orden) && esTexto(fila.textContent));
                lista.set(orden, fila.textContent);
                ultimo = orden;
            }
            // El analizador de HTML puede cerrar una lista truncada sin
            // producir un error. Comprobar también los hitos del tramo nuevo.
            if (tiene(anterior.dataset, "hitos")) exigir(panel.dataset.hitos === String(lista.size));
            return lista;
        }
        exigir(anterior?.dataset && siguiente?.dataset);
        const previo = Number(anterior.dataset.corte);
        exigir(previo <= corte && siguiente.dataset.idioma === anterior.dataset.idioma);
        comprobarPrefijo(hitos(anterior, previo), previo, hitos(siguiente, corte));
    }

    // El cambio de pregunta conserva el periodo. Los hitos generales
    // siguen abarcando el proyecto, pero las fichas son de la rama elegida.
    function comprobarSeleccion(anterior, siguiente, rama) {
        exigir(siguiente.dataset.rama === (rama ?? "") &&
            siguiente.dataset.desde === anterior.dataset.desde &&
            siguiente.dataset.consumo === anterior.dataset.consumo);
        if (tiene(anterior.dataset, "retorno"))
            exigir(/^[a-f0-9]{32}$/.test(siguiente.dataset.retorno));
        const vistas = new Set();
        for (const ficha of siguiente.querySelectorAll("[data-ronda]")) {
            const {ronda, abierta, entradas} = ficha.dataset;
            exigir(esTexto(ronda) && (!rama || ronda === rama) && !vistas.has(ronda));
            vistas.add(ronda);
            // La selección de rama también se usa con el formato sin recuentos.
            if (!tiene(anterior.dataset, "totalRondas")) continue;
            const filas = ficha.querySelectorAll("[data-tipo]");
            exigir(["0", "1"].includes(abierta) && filas.length > 0 && entradas === String(filas.length));
            let originales = 0;
            for (const fila of filas) {
                const tipo = fila.dataset.tipo;
                if (tipo === "proposal") {
                    originales++;
                    if (abierta === "0") exigir(!fila.querySelector("a"));
                } else if (tipo !== "offer") {
                    exigir(abierta === "1" && ["critique", "dissent", "decision"].includes(tipo));
                }
            }
            exigir(abierta === "0" || originales >= 2);
        }
        if (tiene(anterior.dataset, "totalRondas")) exigir(siguiente.dataset.totalRondas === String(vistas.size));
    }

    // Solo el panel con el corte explícito de apertura usa esta comprobación.
    // El adaptador del ensayo sigue pudiendo validar fichas históricas.
    function comprobarAperturas(panel) {
        for (const ficha of panel.querySelectorAll("[data-ronda]")) {
            const apertura = ficha.querySelector("[data-apertura]");
            const previo = ficha.querySelector("[data-antes-apertura]");
            if (ficha.dataset.abierta === "0") {
                exigir(!apertura && !previo);
                continue;
            }
            const corte = Number(apertura?.dataset.apertura);
            exigir(posicion(corte) && corte > 0 && corte <= Number(panel.dataset.corte));
            if (previo) {
                const antes = Number(previo.dataset.antesApertura);
                exigir(posicion(antes) && antes > 0 && antes >= Number(panel.dataset.desde) && antes < corte);
            }
        }
    }

    const estadosConexion = ["configured", "ready", "active"];

    // La vigencia de la conexión cambia sin generar movimientos. Solo se
    // acepta junto con el panel completo de la misma consulta.
    function analizarDiagnostico(nodo, exigirPerfiles) {
        const filas = Array.from(nodo.querySelectorAll("[data-perfil]"));
        const declara = nodo.dataset.disponible;
        if (declara !== undefined) exigir(["0", "1"].includes(declara));
        const conIndicadores = estadosConexion.some(campo => tiene(nodo.dataset, campo));
        const indicadoresValidos = estadosConexion.every(campo =>
            ["0", "1"].includes(nodo.dataset[campo]));
        if (conIndicadores) exigir(indicadoresValidos);
        const cuenta = nodo.dataset.perfiles;
        if (exigirPerfiles || cuenta !== undefined) exigir(cuenta === String(filas.length));
        if (declara === "0") {
            exigir(filas.length === 0 && !conIndicadores);
            return {completo: false, indicadores: false};
        }
        const nombres = new Set();
        for (const fila of filas) {
            const {perfil, conectado} = fila.dataset ?? {};
            exigir((perfil === "Atlas" || perfil === "Nara") && !nombres.has(perfil) &&
                ["0", "1"].includes(conectado));
            nombres.add(perfil);
        }
        if (filas.length === 2 && nombres.size === 2) {
            // El formato anterior solo acreditaba presencia. Al recibir el
            // diagnóstico, exigir los tres indicadores sin degradar uno ya recibido.
            if (declara === "1") exigir(conIndicadores);
            return {completo: true, indicadores: conIndicadores};
        }
        // Un único perfil (o ninguno) no acredita la pareja Atlas/Nara. Se
        // presenta como diagnóstico incompleto, nunca como permiso o presencia.
        // Solo un nodo anterior puede conservar el formato incompleto antiguo:
        // toda respuesta entrante incompleta debe declarar data-disponible="0"
        // sin perfiles ni indicadores, y eso ya se comprobó arriba.
        exigir(!exigirPerfiles && declara !== "1" && filas.length < 2);
        return {completo: false, indicadores: conIndicadores};
    }

    function comprobarConexion(anterior, siguiente, proyecto, corte, idioma) {
        if (!anterior && !siguiente) return;
        exigir(anterior?.dataset && siguiente?.dataset && posicion(corte));
        exigir(anterior.dataset.proyecto === proyecto && siguiente.dataset.proyecto === proyecto &&
            anterior.dataset.idioma === idioma && siguiente.dataset.idioma === idioma &&
            siguiente.dataset.corte === String(corte));
        if (tiene(anterior.dataset, "corte")) {
            const previo = Number(anterior.dataset.corte);
            exigir(posicion(previo) && previo <= corte);
        }
        const previo = analizarDiagnostico(anterior, false);
        const nuevo = analizarDiagnostico(siguiente, true);
        if (!previo.completo && nuevo.completo) exigir(nuevo.indicadores);
        if (previo.completo && previo.indicadores) exigir(!nuevo.completo || nuevo.indicadores);
    }

    // Solo después de confirmar el historial. El permiso y la preparación
    // son datos del servidor, independientes del latido y de los apuntes.
    function actualizarConexion(actual, siguiente) {
        if (actual.isEqualNode(siguiente)) return;
        const enlace = actual.querySelector("a");
        if (enlace && enlace.isEqualNode(siguiente.querySelector("a"))) {
            // Conservar el foco del control de gestión si sigue disponible.
            const detalle = actual.querySelector("dl");
            const nuevo = siguiente.querySelector("dl");
            if (detalle && nuevo) detalle.replaceWith(nuevo);
            else actual.replaceChildren(...siguiente.childNodes);
        } else {
            actual.replaceChildren(...siguiente.childNodes);
        }
        for (const campo of ["corte", "perfiles", "disponible", ...estadosConexion]) {
            if (tiene(siguiente.dataset, campo)) actual.dataset[campo] = siguiente.dataset[campo];
            else delete actual.dataset[campo];
        }
    }

    function destinoIdioma(destino, origen, rama) {
        const url = new URL(destino, origen);
        exigir(url.origin === origen);
        if (rama) url.searchParams.set("pregunta", rama);
        else url.searchParams.delete("pregunta");
        return url.pathname + url.search + url.hash;
    }

    // Las fichas públicas solo reciben la referencia opaca de la sesión.
    // Conservar su propia pregunta, corte y fragmento al cambiar de rama.
    function actualizarRetornos(enlaces, origen, anterior, siguiente) {
        if (!anterior || !siguiente || anterior === siguiente) return;
        for (const enlace of enlaces) {
            const url = new URL(enlace.href, origen);
            if (url.origin !== origen || url.searchParams.get("panel") !== anterior) continue;
            url.searchParams.set("panel", siguiente);
            enlace.href = url.href;
        }
    }

    // {% partialdef seleccion_observatorio inline %}
    // Un formulario GET sustituye la consulta completa. Conservar la rama
    // elegida en vivo también al comparar hitos o días desde el observatorio.
    function conservarRama(observatorio, rama, ubicacion = null) {
        if (!observatorio) return;
        const extremos = ["desde", "hasta", "fecha_desde", "fecha_hasta"];
        const actual = ubicacion ? new URL(ubicacion) : null;
        const consumo = actual?.searchParams.get("consumo");
        for (const formulario of observatorio.querySelectorAll("form")) {
            if (formulario.method !== "get" ||
                !extremos.some(nombre => formulario.elements.namedItem(nombre)))
                continue;
            if (actual && formulario.action) {
                const destino = new URL(formulario.action, actual);
                if (destino.origin !== actual.origin || destino.pathname !== actual.pathname) continue;
            }
            if (consumo && !formulario.elements.namedItem("consumo")) {
                const periodo = formulario.ownerDocument.createElement("input");
                periodo.type = "hidden";
                periodo.name = "consumo";
                periodo.value = consumo;
                formulario.appendChild(periodo);
            }
            let campo = formulario.elements.namedItem("pregunta");
            if (campo && campo.type !== "hidden") continue;
            if (!rama) {
                campo?.remove();
                continue;
            }
            if (!campo) {
                campo = formulario.ownerDocument.createElement("input");
                campo.type = "hidden";
                campo.name = "pregunta";
                formulario.appendChild(campo);
            }
            campo.value = rama;
        }
        // Los atajos de comparación ya llevan sus propios extremos. Solo
        // actualizar la selección en enlaces al mismo panel administrativo.
        if (!actual) return;
        for (const enlace of observatorio.querySelectorAll("a[href]")) {
            const href = enlace.getAttribute("href");
            if (!href || href.startsWith("#")) continue;
            const destino = new URL(href, actual);
            if (destino.origin !== actual.origin || destino.pathname !== actual.pathname) continue;
            const presente = destino.hash === "#observatorio" &&
                [...destino.searchParams.keys()].every(nombre => ["pregunta", "consumo"].includes(nombre));
            if (!presente && !extremos.some(nombre => destino.searchParams.has(nombre))) continue;
            if (consumo && !destino.searchParams.has("consumo"))
                destino.searchParams.set("consumo", consumo);
            if (rama) destino.searchParams.set("pregunta", rama);
            else destino.searchParams.delete("pregunta");
            enlace.href = destino.pathname + destino.search + destino.hash;
        }
    }
    // {% endpartialdef %}

    function aplicar(base, corte, cambios, rama = null) {
        const salida = {...base, corte};
        const bloqueos = new Map(contextoDe.get(base)?.bloqueos);
        const saldos = new Map(clases.map(clase => [clase, new Map()]));
        function anotar(dato) {
            const grupo = saldos.get(dato.clase);
            if (dato.retirar) grupo.delete(dato.clave);
            else grupo.set(dato.clave, dato);
        }
        for (const grupo of [base.reservas, base.estimaciones,
            base.medidas, base.incompletas]) grupo.forEach(anotar);

        for (const orden of [...cambios.keys()].sort((a, b) => a - b)) {
            if (orden <= base.corte || orden > corte) continue;
            const datos = cambios.get(orden);
            const {apuntes, bloqueo, ...campos} = datos;
            Object.assign(salida, campos);
            if (tiene(datos, "bloqueo")) {
                // texto() también admite pares {es, en}. Dos copias del
                // mismo par identifican la misma pregunta.
                const clave = JSON.stringify(salida.pregunta);
                if (bloqueo === null) bloqueos.delete(clave);
                else bloqueos.set(clave, bloqueo);
            }
            apuntes.forEach(anotar);
        }
        salida.bloqueo = bloqueos.get(JSON.stringify(salida.pregunta)) ?? null;
        // Orden estable al reconstruir desde cero o desde un corte previo.
        function lista(clase, incompleta = false) {
            const datos = [...saldos.get(clase).values()]
                .filter(dato => dato.incompleta === incompleta)
                .sort((a, b) => a.clave < b.clave ? -1 : a.clave > b.clave ? 1 : 0);
            return Object.freeze(datos);
        }
        salida.reservas = lista("reserva");
        salida.estimaciones = lista("estimacion");
        salida.medidas = lista("medida");
        salida.incompletas = lista("medida", true);
        const resultado = Object.freeze(salida);
        const previo = contextoDe.get(base)?.historial;
        const historial = previo ? new Map([...previo, ...cambios]) : cambios;
        contextoDe.set(resultado, {rama, bloqueos, historial});
        return resultado;
    }

    function reunir(proyecto, desde, corte, eventos, estricto, rama = null) {
        exigir(esTexto(proyecto) && posicion(corte) && Array.isArray(eventos));
        exigir(rama === null || esTexto(rama));
        exigir(desde === null || (posicion(desde) && desde <= corte));
        const cambios = new Map();
        for (const evento of eventos) {
            exigir(evento && esTexto(evento.proyecto));
            if (evento.proyecto !== proyecto) {
                exigir(!estricto);
                continue;
            }
            // Los movimientos generales carecen de pregunta. Una respuesta
            // acotada no puede mezclar dos ramas del mismo proyecto.
            exigir(rama === null || !tiene(evento, "pregunta") || evento.pregunta === rama);
            const orden = evento.orden;
            exigir(posicion(orden) && orden > 0);
            if (orden > corte || orden <= (desde ?? 0)) {
                exigir(!estricto);
                continue;
            }
            const datos = cambio(evento);
            if (cambios.has(orden)) {
                exigir(JSON.stringify(cambios.get(orden)) === JSON.stringify(datos));
            } else cambios.set(orden, datos);
        }
        return cambios;
    }

    // Proyección pura sobre un archivo que puede contener varios proyectos
    // y eventos posteriores al corte. Nunca ordena ni altera el original.
    function derivar(proyecto, corte, eventos) {
        const cambios = reunir(proyecto, null, corte, eventos, false);
        return aplicar(vacio(proyecto), corte, cambios);
    }

    // El adaptador devuelve uno de estos valores locales. Se toma copia en
    // este punto para que la reutilización del búfer no cambie el resultado.
    class Tramo {
        #cambios;
        #rama;
        constructor(proyecto, desde, corte, eventos, rama) {
            this.#cambios = reunir(proyecto, desde, corte, eventos, true, rama);
            this.#rama = rama;
            this.proyecto = proyecto;
            this.desde = desde;
            this.corte = corte;
            Object.freeze(this);
        }

        resolver(proyecto, desde, anterior) {
            exigir(this.proyecto === proyecto);
            exigir(this.desde === null || (anterior && this.desde === desde &&
                this.desde === anterior.corte));
            if (!anterior) return aplicar(vacio(proyecto), this.corte, this.#cambios, this.#rama);
            exigir(anterior.proyecto === proyecto && contextoDe.get(anterior)?.rama === this.#rama);
            exigir(this.corte >= anterior.corte);
            if (this.desde === null) {
                comprobarPrefijo(contextoDe.get(anterior).historial, anterior.corte, this.#cambios);
            }
            if (this.corte === anterior.corte) return anterior;
            const base = this.desde === null ? vacio(proyecto) : anterior;
            return aplicar(base, this.corte, this.#cambios, this.#rama);
        }
    }

    function instantanea(proyecto, corte, eventos, rama = null) {
        return new Tramo(proyecto, null, corte, eventos, rama);
    }

    function continuacion(proyecto, desde, corte, eventos, rama = null) {
        exigir(posicion(desde));
        return new Tramo(proyecto, desde, corte, eventos, rama);
    }

    /*
     * transporte({proyecto, desde, signal}) devuelve una promesa de Tramo.
     * desde === null exige una instantánea. El adaptador debe cancelar
     * también la lectura de páginas al abortar. Solo hay una señal activa.
     * Una promesa cancelada no bloquea la siguiente. publicar es síncrona.
     * confirmar recibe cada tramo aceptado, incluso si se repite el corte.
     * Permite renovar la presencia sin inventar movimientos ni repintar saldos.
     */
    function crearSondeo({
        transporte, publicar, confirmar = () => {}, intervalo = 5000, plazo = 30000, reloj = globalThis
    }) {
        exigir(typeof transporte === "function" && typeof publicar === "function" &&
            typeof confirmar === "function");
        exigir(posicion(intervalo) && intervalo > 0 && intervalo <= 2147483647);
        exigir(posicion(plazo) && plazo > 0 && plazo <= 2147483647);
        let actual = null;
        let pendiente = null;
        let espera = null;

        function repintar() {
            if (actual) publicar(actual.visible);
        }

        function informar(sesion, estado) {
            if (sesion !== actual || (sesion.visible?.estado === estado &&
                sesion.visible.resumen === sesion.resumen)) return;
            const {proyecto, resumen} = sesion;
            sesion.visible = Object.freeze({proyecto, estado, resumen});
            repintar();
        }

        function cancelarEspera() {
            if (espera !== null) reloj.clearTimeout(espera.id);
            espera = null;
        }

        function programar(sesion) {
            const turno = {};
            espera = turno;
            turno.id = reloj.setTimeout(() => {
                if (espera !== turno || actual !== sesion) return;
                espera = null;
                iniciar();
            }, intervalo);
        }

        function desconectar() {
            const sesion = actual;
            if (!sesion) return;
            // Invalidar también una lectura que ya recibió las cabeceras.
            if (pendiente) {
                pendiente.sinRed = true;
                pendiente.reanudar = false;
                pendiente.control.abort();
            }
            informar(sesion, "desconectado");
        }

        function iniciar() {
            if (!actual || pendiente || espera) return;
            const sesion = actual;
            const control = new AbortController();
            pendiente = {control};
            pendiente.limite = reloj.setTimeout(() => {
                if (pendiente?.control !== control || actual !== sesion || control.signal.aborted) return;
                // Vencer una lectura no es una transición de red. Conservar
                // el intervalo de reintento mientras se liquida la promesa.
                control.abort();
                informar(sesion, "desconectado");
            }, plazo);
            leer(sesion, control).finally(() => {
                reloj.clearTimeout(pendiente.limite);
                const reanudar = pendiente.reanudar;
                pendiente = null;
                if (actual === sesion && !reanudar) programar(sesion);
                else iniciar();
            });
        }

        async function leer(sesion, control) {
            const desde = sesion.reconstruir ? null : sesion.resumen?.corte ?? null;
            const {proyecto} = sesion;
            const {signal} = control;
            try {
                // Un transporte que ignore la cancelación puede dejar su
                // promesa abierta. Desvincularla al cambiar de proyecto o
                // vencer el plazo sin esperar una respuesta tardía.
                const cancelada = new Promise(resolve =>
                    signal.addEventListener("abort", resolve, {once: true}));
                const tramo = await Promise.race([
                    transporte({proyecto, desde, signal}), cancelada
                ]);
                if (actual !== sesion || signal.aborted) return;
                exigir(tramo instanceof Tramo);
                const resumen = tramo.resolver(proyecto, desde, sesion.resumen);
                confirmar(tramo);
                sesion.resumen = resumen;
            } catch (error) {
                if (actual !== sesion || signal.aborted) return;
                if (!(error instanceof CorteInvalido)) {
                    informar(sesion, "desconectado");
                    return;
                }
                // Corte viejo, base perdida o respuesta ajena. Conservar la
                // última proyección válida hasta recuperar el corte entero.
                sesion.reconstruir = true;
                informar(sesion, "recuperando");
                return;
            }
            sesion.reconstruir = false;
            informar(sesion, "vivo");
        }

        function detener() {
            actual = null;
            cancelarEspera();
            if (pendiente) {
                reloj.clearTimeout(pendiente.limite);
                pendiente.control.abort();
            }
        }

        function seleccionar(proyecto, historico = null, inicial = null) {
            if (actual && actual.proyecto === proyecto && historico === null) return;
            detener();
            exigir(esTexto(proyecto));
            if (historico !== null) {
                exigir(posicion(historico));
                return;
            }
            exigir(inicial === null || inicial instanceof Tramo);
            const resumen = inicial === null ? null : inicial.resolver(proyecto, null, null);
            actual = {proyecto, resumen, reconstruir: false};
            informar(actual, "cargando");
            iniciar();
        }

        function actualizar() {
            cancelarEspera();
            // La red puede volver antes de que termine la lectura abortada.
            // El finally iniciará una sola lectura desde el corte confirmado.
            if (pendiente?.sinRed) pendiente.reanudar = true;
            iniciar();
        }
        return Object.freeze({seleccionar, actualizar, repintar, desconectar, detener});
    }

    const estados = {
        es: {
            cargando: "Actualizando", vivo: "Al día", desconectado: "Sin conexión",
            recuperando: "Recuperando el corte", incompleta: "Incompleta"
        },
        en: {
            cargando: "Updating", vivo: "Up to date", desconectado: "Offline",
            recuperando: "Restoring checkpoint", incompleta: "Incomplete"
        }
    };

    function presentar({estado, resumen}, idioma) {
        const lengua = /^en(?:-|$)/i.test(idioma) ? "en" : "es";
        const etiquetas = estados[lengua];
        const numero = new Intl.NumberFormat(lengua, {maximumSignificantDigits: 17});
        const literal = valor => typeof valor === "string" ? valor : valor?.[lengua] ?? "—";
        function lista(datos) {
            return datos?.map(dato => {
                const nombre = dato.etiqueta ? literal(dato.etiqueta) + " " : "";
                const valor = dato.valor === null ? "—" : numero.format(dato.valor);
                const aviso = dato.incompleta ? " (" + etiquetas.incompleta + ")" : "";
                if (dato.unidad === "plaza") {
                    const unidad = lengua === "en" ? "slot" : "plaza";
                    return valor + " " + unidad + (dato.valor === 1 ? "" : "s") + aviso;
                }
                return nombre + valor + " " + dato.unidad + aviso;
            }).join(" · ") || "—";
        }
        const salida = {estado: etiquetas[estado]};
        for (const clave of [...persistentes, "ultimaActividad", "actor", "momento"])
            salida[clave] = literal(resumen?.[clave]);
        for (const clave of ["reservas", "estimaciones", "medidas", "incompletas"])
            salida[clave] = lista(resumen?.[clave]);
        return salida;
    }

    // El panel proporciona referencias a nodos Text exclusivos de su vista
    // viva y mantiene sus etiquetas, región de estado, controles y diseño.
    // esActual vuelve a comprobar proyecto y modo justo antes de escribir.
    function crearVista({nodos, esActual, idioma}) {
        exigir(typeof esActual === "function" && typeof idioma === "function");
        const enlaces = Object.entries(nodos);
        exigir(enlaces.every(([, nodo]) => nodo?.nodeType === 3));
        return function publicar(datos) {
            if (!esActual(datos.proyecto)) return;
            const textos = presentar(datos, idioma());
            for (const [clave, nodo] of enlaces) {
                if (tiene(textos, clave) && nodo.data !== textos[clave])
                    nodo.data = textos[clave];
            }
        };
    }

    return Object.freeze({
        CorteInvalido, derivar, instantanea, continuacion, comprobarHitos, comprobarSeleccion, comprobarConexion,
        actualizarConexion, comprobarAperturas, destinoIdioma, actualizarRetornos, conservarRama,
        crearSondeo, presentar, crearVista
    });
});
