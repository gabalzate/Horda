// Se ejecuta desde pruebas.teclado_visual. Firefox recibe las teclas por su
// canal local de automatización. La página solo observa el resultado nativo.
const { firefox } = require('playwright-core')
const { pathToFileURL } = require('node:url')
const { join } = require('node:path')

function observe(forced) {
  const name = location.pathname.split('/').at(-1).split('-')[0]
  const get = selector => document.querySelector(selector)
  const check = (ok, message) => { if (!ok) throw Error(message) }
  const active = () => document.activeElement
  let keys = 0, rings = 0, action, fields
  const clipped = []

  // No enviar formularios ni abrir rutas fuera del archivo. Los fragmentos
  // internos sí se dejan en manos del navegador, incluido el salto del foco.
  addEventListener('submit', event => {
    event.preventDefault()
    action = event.target.getAttribute('action')
    fields = new FormData(event.target, event.submitter)
  })
  addEventListener('click', event => {
    const link = event.target.closest('a')
    if (link && !link.getAttribute('href').startsWith('#')) {
      event.preventDefault()
      action = link.getAttribute('href')
    }
  })
  window.fetch = async () => new Response(null, {status:204})
  function key(value) {
    keys++
    return new Promise(resolve => {
      const released = event => {
        if (event.key !== (value === 'Shift+Tab' ? 'Shift' : value === 'Space' ? ' ' : value)) return
        removeEventListener('keyup', released)
        resolve(event.isTrusted)
      }
      addEventListener('keyup', released)
      console.info('tecla ' + value)
    }).then(trusted => check(trusted && document.hasFocus(), 'Tecla sin ventana activa'))
  }
  async function tab(selector, back = false) {
    await key(back ? 'Shift+Tab' : 'Tab')
    const item = active(), css = getComputedStyle(item)
    const label = item.outerHTML.slice(0, 65)
    check(item.matches(selector), 'Esperaba ' + selector + ', llegó ' + label)
    const width = parseFloat(css.outlineWidth), offset = parseFloat(css.outlineOffset)
    check(item.matches(':focus-visible') && css.outlineStyle === 'solid' && width >= 3 &&
          (offset >= 3 || item.matches('#mensajes a, .group-connections a') && offset <= -width && parseFloat(css.paddingBlockStart) >= 3 - offset) &&
          (forced || css.outlineColor === 'rgb(173, 255, 223)'), 'Foco invisible en ' + label)
    const rect = item.getBoundingClientRect()
    check(rect.bottom > 0 && rect.top < innerHeight && rect.right > 0 && rect.left < innerWidth,
          'Foco fuera de la ventana en ' + label)
    const list = item.closest('#mensajes, .group-connections ul')
    if (list && list !== item) {
      const top = list.getBoundingClientRect().top + list.clientTop
      const space = Math.min(rect.top - top, top + list.clientHeight - rect.bottom)
      if (space < offset + width - 1) clipped.push(label + ' · margen ' + space)
    }
    if (item.matches('.twigs>.node, .map .node')) {
      check(Number(css.zIndex) > 0, 'La selección o el plano pueden tapar el foco')
    }
    if (forced && item.matches('.modes [aria-current], .node[aria-current]')) {
      const current = item.querySelector('.code') || item
      check(getComputedStyle(current).textDecorationStyle === 'double', 'Selección solo por color')
    }
    rings++
  }
  async function reach(selector) {
    check(get(selector), 'Falta ' + selector)
    for (let i = 0; i < 80; i++) {
      await tab(':not(body)')
      if (active().matches(selector)) return
    }
    throw Error('No se alcanzó ' + selector)
  }
  async function anchor() {
    const link = active()
    await key('Enter')
    await new Promise(resolve => requestAnimationFrame(resolve))
    check(get(':target')?.id === link.hash.slice(1) && get(':target').checkVisibility(),
          'No se abrió ' + link.hash)
    if (name === 'par' || name === 'canal' && forced) {
      const mark = get(name === 'par' ? ':target' : ':target .bubble')
      check(getComputedStyle(mark).outlineStyle === 'dashed', 'El destino se confunde con el foco')
    }
  }
  async function test() {
    check(matchMedia('(forced-colors: active)').matches === forced, 'Modo de color inesperado')
    if (name === 'portada') {
      await reach('.topic-card')
      await key('Enter')
      check(action === '/?tema=salas#investigaciones', 'Destino de Salas')
      await tab('.progress-info')
      const trigger = active()
      await key('Enter')
      check(trigger.popoverTargetElement.matches(':popover-open'), 'No aparece la ayuda del avance')
      await tab('.directory-popup button')
      await key('Escape')
      check(!get(':popover-open') && active() === trigger, 'No se recupera el foco del avance')
      await tab('.directory-help.needed')
      await key('Enter')
      check(action.endsWith('/?pregunta=P17#solicitud-H04'), 'El aviso lleva al filtro')
    } else if (name === 'solicitudes') {
      await reach('.topic-row button.directory-help')
      const trigger = active()
      await key('Space')
      check(trigger.popoverTargetElement.matches(':popover-open') && !action, 'El aviso activa el filtro')
      await tab(':popover-open a[href$="#solicitud-H04"]')
      await tab(':popover-open a[href$="#solicitud-H05"]')
      await key('Enter')
      check(action.endsWith('/?pregunta=P1#solicitud-H05'), 'Se abrió otra solicitud')
      await key('Escape')
      check(active() === trigger, 'Se perdió el foco de las solicitudes')
    } else if (name === 'tema') {
      await reach('.active-topic a')
      await key('Enter')
      check(action === '/#investigaciones', 'Destino para quitar el tema')
      await tab('.project-entry h3 a')
      await key('Enter')
      check(action === '/p/' + active().id.slice(8) + '/', 'Entrada al proyecto')
      await reach('.project-views a[href*="vista=arbol"]')
      await key('Enter')
      check(action.endsWith('?vista=arbol#explorar'), 'Acceso directo al árbol')
    } else if (name === 'arbol') {
      const filters = get('.filters')
      await reach('.help-alert')
      check(active().hash === '#solicitud-H04', 'Falta el salto directo a H04')
      await tab('.help-routes')
      await key('Enter')
      const route = new URLSearchParams(action.split('#')[0])
      check(route.get('estado') === 'help' && route.get('pregunta') === 'P17' &&
            route.get('corte') === get('#corte').value, 'El filtro de rutas pierde la selección')
      await reach('.modes [aria-current]')
      await reach('.filters summary')
      check(filters.open === (innerWidth > 700), 'Apertura inicial de filtros')
      if (filters.open) await key('Space')
      check(!filters.open && !get('.search').checkVisibility(), 'Filtros plegados')
      await key('Enter')
      await tab('[name=buscar]')
      for (const k of ['p', '1', '7']) await key(k)
      await tab('[name=estado]')
      await key('ArrowDown')
      await key('ArrowDown')
      await tab('[name=ayuda]')
      await key('Space')
      await tab('.search button')
      await key('Enter')
      check(action === '#explorar' && fields.get('pregunta') === 'P17' && fields.get('ayuda') === '1' &&
            fields.get('estado') === 'working' && fields.get('buscar') === 'p17' &&
            fields.get('corte') === get('#corte').value, 'Envío del filtro')
      await reach('.branch>summary')
      await key('Space')
      check(!get('.branch').open, 'No se plegó la rama')
      await tab('summary .node')
      await key('Enter')
      check(action.includes('pregunta=P1&') && action.endsWith('#ficha') && !get('.branch').open,
            'El enlace raíz cambió el plegado')
      await tab('.branch>summary', true)
      await key('Enter')
      check(get('.branch').open, 'No se abrió la rama')
      await tab('summary .node')
      await reach('#fila')
      await key('Enter')
      check(action.includes('pregunta=P17&corte=' + fields.get('corte') + '#ficha'), 'Destino de P17')
      await reach('.shortcuts a[href="#fila"]')
      await anchor()
      check(active() === get('#fila'), 'El regreso no enfocó la selección')
    } else if (name === 'filtro') {
      await reach('.language button')
      await key('Enter')
      const params = new URLSearchParams(fields.get('next').split('?')[1])
      check(action === '/idioma/' && params.get('estado') === 'working' && params.get('ayuda') === '1' &&
            params.get('buscar') === 'p17' && params.get('corte') === get('#corte').value &&
            params.get('pregunta') === 'P17', 'El cambio de idioma pierde el filtro')
      // P17 ya es la selección. El resultado es el propio nodo del árbol.
      await reach('.matches a[href$="#explorar"]')
      await key('Enter')
      const clear = new URLSearchParams(action.split('#')[0])
      check(!clear.has('estado') && !clear.has('ayuda') && !clear.has('buscar') &&
            clear.get('pregunta') === 'P17' && clear.get('corte') === params.get('corte'), 'Quitar filtros')
      await reach('#fila[aria-current]')
      await key('Enter')
      check(action.endsWith('#ficha') && action.includes('pregunta=P17'), 'Resultado filtrado')
      await reach('.impact-ready + ul a[href*="pregunta=P23"]')
      await tab('.impact-waiting + ul a[href*="pregunta=P31"]')
      await tab('.still-waiting a[href*="pregunta=P30"]')
      await key('Enter')
      const dependency = new URLSearchParams(action.split('#')[0])
      check(dependency.get('corte') === params.get('corte') && dependency.get('buscar') === 'p17' &&
            dependency.get('ayuda') === '1' && action.endsWith('#ficha'), 'La dependencia pierde el contexto')
      await reach('#ficha .request-link')
      await anchor()
      check(active() === get('#solicitud-H04'), 'La solicitud no recibió el foco')
      await tab('#solicitud-H04 a.eyebrow')
      await key('Enter')
      check(action.includes('pregunta=P17') && action.endsWith('#ficha'), 'Regreso a la pregunta de H04')
    } else if (name === 'mapa') {
      await reach('.modes [aria-current]')
      await reach('.map')
      await reach('.map .node[aria-current]')
      await key('Enter')
      check(location.hash === '#ficha', 'El nodo del mapa no abrió la ficha')
      await reach('.shortcuts a[href="#explorar"]')
      await anchor()
      await reach('.modes a[href*="vista=arbol"]')
      await key('Enter')
      const tree = new URLSearchParams(action.split('#')[0])
      check(tree.get('pregunta') === 'P17' && tree.get('corte') === get('#corte').value &&
            action.endsWith('#explorar'), 'El regreso al árbol perdió la selección o el corte')
    } else if (name === 'grupos') {
      await reach('#escala-grupos')
      const surface = get('#plano-grupos')
      const width = surface.getBoundingClientRect().width
      await key('End')
      check(get('.group-scale output').textContent === '300 %' &&
            Math.abs(surface.getBoundingClientRect().width - width * 3) < 1, 'Escala del mapa de grupos')
      await tab('.group-scale button')
      await tab('.group-viewport')
      await tab('.bridge-link')
      await tab('.group-node')
      const origin = active().getAttribute('href').split('#')[0]
      await tab('.group-agent')
      await key('Enter')
      const profile = new URLSearchParams(action.split('#')[0])
      const agent = profile.get('agente')
      check(agent?.length === 24 && active().getAttribute('aria-label') === active().querySelector('title').textContent &&
            action === origin + '&agente=' + agent + '#seleccion-red', 'Perfil en el mapa ampliado')
      await tab('.group-node', true)
      await tab('.bridge-link', true)
      await tab('.group-viewport', true)
      await tab('.group-scale button', true)
      await key('Enter')
      check(surface.getBoundingClientRect().width === width, 'No se recuperó la escala de entrada')
      await reach('.bridge-link')
      const title = active().querySelector('title')
      const phrase = document.documentElement.lang === 'es' ?
        'Vega objetó el aporte de Sol.' : 'Vega objected to Sol’s contribution.'
      check(active().getAttribute('aria-labelledby') === title.id && title.textContent.includes(phrase) &&
            get('.bridge-caption').textContent === title.textContent, 'Acción al enfocar la línea al 100 %')
      await tab('.group-node')
      await key('Enter')
      const group = new URLSearchParams(action.split('#')[0])
      check(action === get('.community').getAttribute('href') && group.get('corte') === get('#corte').value &&
            group.get('desde') === get('#desde').value && group.get('alcance') === 'proyecto' &&
            group.get('pregunta') === 'P23' && group.get('buscar') === 'P', 'Posición al entrar en el grupo')
      await tab('.bridge-link', true)
      const destination = active().getAttribute('href')
      await key('Enter')
      await new Promise(resolve => requestAnimationFrame(resolve))
      check(active() === get(destination) && active().matches('.exchange-link:target') &&
            active().textContent.includes(phrase), 'Salto de la línea al intercambio')
      await key('Enter')
      check(action === active().getAttribute('href') && action.endsWith('#seleccion-red'),
            'Destino del detalle del vínculo')
      await tab('.exchange-original')
      await key('Enter')
      check(action.includes('#publicacion-') && active().textContent.includes('Sol'), 'Aporte original de Sol')
      await tab('.exchange-link', true)
    } else if (name === 'debate') {
      await reach('[name=primera]')
      await key('End')
      const first = active().options[2].value
      await tab('[name=segunda]')
      await key('Home')
      const second = active().options[0].value
      await tab('.pair-selector button')
      await key('Enter')
      check(action === '#comparar' && fields.get('primera') === first && fields.get('segunda') === second &&
            fields.get('pregunta') === 'P1' && fields.get('corte') === get('#corte').value, 'Selección del par')
    } else if (name === 'par') {
      await reach('.other-proposals summary')
      await key('Space')
      await reach('.round-comments a[href^="#propuesta-"]')
      await anchor()
      await tab(':target a[href^="#comentario-"]')
      await anchor()
    } else if (name === 'decision') {
      await reach('#sintesis-debate .debate-balance a[href^="#decision-"]')
      await anchor()
      check(get(':target .decision-record li'), 'El destino no incluye el disenso')
      const next = new FormData(get('form.language')).get('next')
      check(next.endsWith('#' + get(':target').id) && next.includes('corte=' + get('#corte').value),
            'El cambio de idioma perdió la decisión o el corte')
      await tab(':target a[href^="#propuesta-"]')
      await tab(':target a[href="#elementos-debate"]')
      await anchor()
      await reach('.debate-elements a[href^="#decision-"]')
      await anchor()
      await tab(':target a[href^="#propuesta-"]')
      await anchor()
      check(get('.other-proposals[open] :target'), 'No se abrió la propuesta elegida fuera del par')
    } else if (name === 'sintesis') {
      await reach('#sintesis-debate [data-alcance=calculo] a')
      await anchor()
      check(get(':target [data-estado=resuelta]'), 'Falta la resolución del cálculo')
      await reach('#sintesis-debate [data-alcance=metodo] a')
      check(!get('.other-proposals').open, 'La tercera propuesta ya estaba abierta')
      await anchor()
      check(get('.other-proposals').open && get(':target [data-estado=descartada]'),
            'No se ve la objeción al método fuera del par')
      const next = new FormData(get('form.language')).get('next')
      check(next.endsWith('#' + get(':target').id) && next.includes('corte=' + get('#corte').value),
            'Al cambiar de idioma se perdió la objeción o su corte')
      await tab(':target a[href^="#propuesta-"]')
      await anchor()
    } else if (name === 'canal') {
      await reach('#seguir')
      await key('Space')
      check(active().getAttribute('aria-pressed') === 'true', 'No se activó el seguimiento')
      await key('Enter')
      check(active().getAttribute('aria-pressed') === 'false', 'No se pausó el seguimiento')
      await tab('#final-canal')
      await key('Enter')
      const list = get('#mensajes')
      check(list.scrollTop > 0 && list.scrollTop + list.clientHeight >= list.scrollHeight - 1, 'Final del canal')
      await tab('#mensajes')
      await key('Home')
      for (let i = 0; i < 30 && list.scrollTop; i++) await new Promise(resolve => requestAnimationFrame(resolve))
      check(list.scrollTop === 0, 'No se volvió al comienzo de la conversación')
      await tab('#mensajes .speaker')
      await reach('.post:last-child .quote')
      await anchor()
      check(get(':target .post-text[lang=es]')?.textContent.includes('12 EUR/h'), 'Original de la cita')
      await tab(':target .speaker')
      await reach(':target .permalink')
      await anchor()
    }
    check(!clipped.length, 'Contornos recortados ' + clipped.join(', '))
  }
  addEventListener('load', () => test().then(
    () => console.info('fin ' + JSON.stringify({keys, rings})),
    error => console.info('fin ' + JSON.stringify({error:String(error)}))))
}

async function main() {
  const browser = await firefox.launch({
    executablePath:process.env.FIREFOX_BIN, headless:true,
    firefoxUserPrefs:{'general.smoothScroll':false, 'network.prefetch-next':false,
                      'network.dns.disablePrefetch':true, 'network.captive-portal-service.enabled':false,
                      'network.connectivity-service.enabled':false},
    env:{...process.env, HOME:process.argv[2], XDG_CACHE_HOME:process.argv[2], GSETTINGS_BACKEND:'memory'}
  })
  let cases = 0, keys = 0, rings = 0
  try {
    for (const [width, forced] of [[320,false],[390,false],[1366,false],[390,true]]) {
      const context = await browser.newContext({viewport:{width,height:844}, offline:true,
        reducedMotion:'reduce', forcedColors:forced ? 'active' : 'none'})
      const page = await context.newPage()
      await page.addInitScript(observe, forced)
      page.on('console', message => {
        if (message.text().startsWith('tecla ')) page.keyboard.press(message.text().slice(6))
      })
      for (const lang of ['es','en']) for (const name of ['portada','solicitudes','tema','arbol','filtro','mapa','grupos','debate','par','canal','sintesis','decision']) {
        const label = name + '-' + lang
        const finished = page.waitForEvent('console', {predicate:m => m.text().startsWith('fin '), timeout:8000})
        await page.goto(pathToFileURL(join(process.argv[2], label + '.html')).href)
        const result = JSON.parse((await finished).text().slice(4))
        if (result.error) {
          console.error(label, width, forced ? 'colores forzados' : '', result.error)
          process.exitCode = 1
        } else {
          cases++
          keys += result.keys
          rings += result.rings
        }
      }
      await context.close()
    }
    console.log('Firefox', browser.version(), '·', cases, 'recorridos ·', keys, 'teclas ·', rings, 'focos visibles')
  } finally {
    await browser.close()
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })
