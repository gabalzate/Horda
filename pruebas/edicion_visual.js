// Teclas reales de Firefox sobre las copias locales de pruebas.edicion_visual.
const { firefox } = require('playwright-core')
const { pathToFileURL } = require('node:url')
const { join } = require('node:path')
const assert = require('node:assert/strict')

function observe() {
  async function run() {
    const name = location.pathname.split('/').at(-1)
    const revised = /^(legacy|revised|after|objection)-/.test(name)
    const changed = location.search === '?intercalar'
    const blocks = ['resultado-P30', 'resultado-P31']
    if (revised) blocks.push('descargas', 'historial')
    else blocks.unshift('descargas')
    const selector = 'a[href], button, input, select, textarea, summary, [tabindex]'
    const expected = blocks.flatMap(id => {
      const group = document.getElementById(id)
      const controls = [...group.querySelectorAll(selector)]
      if (!controls.length) throw Error('Bloque sin controles ' + id)
      if (id.startsWith('resultado-')) {
        const last = controls.at(-1)
        if (last.hash !== '#' + id || !controls.some(c => c.hash?.startsWith('#evidencia-')))
          throw Error('Faltan fuentes o cita final en ' + id)
      }
      return controls
    })
    const all = [...document.querySelectorAll(selector)].filter(el =>
      el.tabIndex >= 0 && !el.disabled && !el.closest('[inert]') && el.getClientRects().length)
    const actual = all.filter(el => expected.includes(el))
    if (actual.length !== expected.length || actual.some((el, i) => el !== expected[i]))
      throw Error('Orden de lectura o controles inaccesibles')
    const citation = expected.find(el => el.hash === '#resultado-P31')
    const download = document.querySelector('#descargas a')
    if (changed) {
      // Intercalar una descarga justo antes de la cita sin mover los bloques.
      for (const el of all.slice(0, all.indexOf(citation))) el.tabIndex = 1
      download.tabIndex = 1
    }
    const inspectStop = index => {
      const el = document.activeElement
      if (el === download && all[index] === citation) return 'descarga intercalada antes de la cita de P31'
      if (el !== all[index]) return 'orden incorrecto en ' + el.outerHTML.slice(0, 80)
      if (!expected.includes(el)) return ''
      const style = getComputedStyle(el), box = el.getBoundingClientRect()
      if (!el.matches(':focus-visible') || style.outlineStyle === 'none' || parseFloat(style.outlineWidth) < 1 ||
          box.bottom <= 0 || box.top >= innerHeight || box.right <= 0 || box.left >= innerWidth)
        return 'foco invisible en ' + el.outerHTML.slice(0, 80)
      return ''
    }

    let keys = 0
    for (const back of [false, true]) {
      for (let i = back ? all.length-2 : 0; i >= 0 && i < all.length; i += back ? -1 : 1) {
        await new Promise((resolve, reject) => {
          function released(event) {
            if (event.key !== (back ? 'Shift' : 'Tab')) return
            removeEventListener('keyup', released)
            if (event.isTrusted && document.hasFocus()) resolve()
            else reject(Error('Falta la pulsación nativa'))
          }
          addEventListener('keyup', released)
          console.info(back ? 'tecla Shift+Tab' : 'tecla Tab')
        })
        keys++
        const error = inspectStop(i)
        if (error) throw Error(name + ' · paso ' + i + ' · ' + error)
      }
    }
    return keys
  }
  addEventListener('load', () => run().then(
    keys => console.info('fin ' + JSON.stringify({keys})),
    error => console.info('fin ' + JSON.stringify({error:String(error)}))))
}

async function traverse(page, file, changed) {
  const done = page.waitForEvent('console', {predicate:m => m.text().startsWith('fin '), timeout:15000})
  await page.goto(pathToFileURL(file).href + (changed ? '?intercalar' : ''))
  const result = JSON.parse((await done).text().slice(4))
  if (result.error) throw Error(result.error)
  return result.keys
}

async function main(root, names) {
  const browser = await firefox.launch({
    executablePath:process.env.FIREFOX_BIN, headless:true,
    firefoxUserPrefs:{'general.smoothScroll':false, 'network.prefetch-next':false,
                      'network.dns.disablePrefetch':true, 'network.captive-portal-service.enabled':false,
                      'network.connectivity-service.enabled':false},
    env:{...process.env, HOME:root, XDG_CACHE_HOME:root, GSETTINGS_BACKEND:'memory'}
  })
  let cases = 0, keys = 0, errors = 0
  try {
    for (const width of [320, 1366]) {
      const context = await browser.newContext({viewport:{width,height:844}, offline:true, reducedMotion:'reduce'})
      const page = await context.newPage()
      await page.addInitScript(observe)
      page.on('console', msg => {
        if (msg.text().startsWith('tecla ')) page.keyboard.press(msg.text().slice(6))
      })
      for (const name of names) {
        keys += await traverse(page, join(root, name), false)
        cases++
      }
      for (const lang of ['es', 'en']) {
        await assert.rejects(traverse(page, join(root, 'revised-'+lang+'.html'), true), /descarga intercalada/)
        errors++
      }
      await context.close()
    }
    console.log('Firefox', browser.version(), '·', cases, 'recorridos ·', keys, 'pulsaciones ·',
                errors, 'intercalaciones detectadas')
  } finally {
    await browser.close()
  }
}
main(process.argv[2], process.argv.slice(3)).catch(error => { console.error(error); process.exitCode = 1 })
