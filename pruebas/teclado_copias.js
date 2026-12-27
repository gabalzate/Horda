// M16. Sobre el directorio privado de revision_octava --guardar ambos.
// Firefox recibe las teclas por la tubería de Playwright, sin servir las copias.
const assert = require('node:assert/strict')
const { readdirSync } = require('node:fs')
const { join } = require('node:path')
const { pathToFileURL } = require('node:url')
const { firefox } = require('playwright-core')

function observe() {
  let submits = 0, keys = 0, notices = 0
  addEventListener('submit', event => { submits++; event.preventDefault() }, true)

  async function press(name) {
    const event = await new Promise(resolve => {
      addEventListener('keyup', resolve, { once:true })
      console.info('tecla ' + name)
    })
    if (!event.isTrusted || event.key !== (name === 'Space' ? ' ' : name)) throw Error('Tecla inesperada')
    keys++
  }

  async function read() {
    const start = location.href
    const disabled = document.querySelectorAll(':disabled')
    if (!document.forms.length || !disabled.length ||
        document.querySelector('form[action],[formaction],input:enabled,textarea:enabled,select:enabled,' +
                               'button:enabled:not([type=button]),button:enabled:not([popovertarget])'))
      throw Error('Formulario ausente o activo')
    for (const control of disabled) {
      control.focus()
      if (document.activeElement === control) throw Error('Control desactivado con foco')
    }
    const visited = new Set()
    const buttons = [...document.querySelectorAll('button:enabled')].filter(b => b.checkVisibility())
    for (;;) {
      await press('Tab')
      const item = document.activeElement
      if (visited.has(item)) break
      if (item.matches(':disabled')) throw Error('Tab alcanzó un campo desactivado')
      visited.add(item)
      if (!buttons.includes(item)) continue
      const notice = item.popoverTargetElement
      await press('Enter')
      if (!notice?.matches(':popover-open')) throw Error('Intro no abrió el aviso')
      await press('Space')
      if (notice.matches(':popover-open')) throw Error('Espacio no cerró el aviso')
      notices++
    }
    if (visited.size < 2 || notices !== buttons.length || submits || location.href !== start)
      throw Error('Recorrido incompleto, envío o cambio de destino')
    return { forms:document.forms.length, disabled:disabled.length, notices, keys, submits }
  }
  addEventListener('load', () => read().then(
    data => console.info('fin ' + JSON.stringify(data)),
    error => console.info('fin ' + JSON.stringify({error:String(error)}))))
}

async function main(root) {
  const browser = await firefox.launch({
    executablePath:process.env.FIREFOX_BIN, headless:true,
    firefoxUserPrefs:{'general.smoothScroll':false, 'network.prefetch-next':false,
                      'network.dns.disablePrefetch':true, 'network.captive-portal-service.enabled':false,
                      'network.connectivity-service.enabled':false},
    env:{...process.env, HOME:process.env.TMPDIR, XDG_CACHE_HOME:process.env.TMPDIR, GSETTINGS_BACKEND:'memory'}
  })
  try {
    const context = await browser.newContext({offline:true, reducedMotion:'reduce'})
    const page = await context.newPage()
    await page.addInitScript(observe)
    page.on('console', message => {
      const key = /^tecla (Tab|Enter|Space)$/.exec(message.text())
      if (key) page.keyboard.press(key[1]).catch(error => { console.error(error); process.exitCode = 1 })
    })
    const totals = {forms:0, disabled:0, notices:0, keys:0, submits:0}
    for (const [role, expected] of [['lectura',23], ['administracion',16]]) {
      const folder = join(root, role)
      const files = readdirSync(folder).filter(file => /^\d\d[a-z]?-(es|en)\.html$/.test(file))
      for (const lang of ['es','en']) {
        const pages = files.filter(name => name.endsWith('-' + lang + '.html'))
        assert.equal(pages.length, expected)
        for (const file of pages.sort()) {
          const done = page.waitForEvent('console', {predicate:m => m.text().startsWith('fin '), timeout:10000})
          await page.goto(pathToFileURL(join(folder, file)).href)
          const result = JSON.parse((await done).text().slice(4))
          assert.ok(!result.error, file + ' · ' + result.error)
          for (const key in totals) totals[key] += result[key]
        }
        console.log(role, lang, pages.length)
      }
    }
    assert.ok(totals.notices > 0)
    console.log('Firefox', browser.version(), totals)
    await context.close()
  } finally {
    await browser.close()
  }
}

main(process.argv[2]).catch(error => { console.error(error); process.exitCode = 1 })
