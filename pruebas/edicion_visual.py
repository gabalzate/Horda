"""Vistas 12 y 28 · Cita, objeción, reapertura, otra vigencia y revisión antes y después del conflicto.

.venv/bin/python -B -m pruebas.edicion_visual --firefox
.venv/bin/python -B -m pruebas.edicion_visual --teclado
.venv/bin/python -B -m pruebas.edicion_visual > "$TMPDIR/edicion.html"
La prueba de teclado requiere Node, playwright-core y Firefox locales.
Sin opciones se genera el informe interactivo para inspección local.
"""
from argparse import ArgumentParser
from contextlib import redirect_stdout
from html import escape
from io import StringIO
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pruebas import correccion_case, segundo_ciclo_case
from pruebas.formularios_visual import MARK, POLICY, firefox, public_page
from pruebas.portal_case import administrator, check, client, setup

PHASES = ("cited", "review", "reopen", "later-cited", "later-review", "keep", "signed", "legacy",
          "previous", "revised", "after", "previous-after", "objection", "previous-objection")
WIDTHS = (320, 390, 768, 1366)
VIEWS = tuple((width, width in (320, 1366)) for width in WIDTHS) + ((320, False),)


def samples():
    from servidor.conocimiento.publicacion import published

    _, admin = administrator()
    visitor = client()
    publish = correccion_case.publish
    pages = {}
    phases = []

    def save(phase, path):
        for lang in ("es", "en"):
            response = visitor.get(path, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual(response.status_code, 200)
            pages[phase, lang] = (path, public_page(response, lang))

    def capture(project, events, edition, *, source=None):
        publish(project, events, edition, source=source)
        phase = published(project, edition=edition)["phase"]
        phases.append(phase)
        if later and phase != "keep":
            phase = "later-" + phase
        save(phase, f"/p/{project.pk}/ediciones/{edition}/")

    with patch.object(correccion_case, "publish", capture), redirect_stdout(StringIO()):
        for later in (False, True):
            phases.clear()
            correccion_case.exercise(admin=admin, visible=True, later=later)
            check.assertEqual(phases, ["cited", "review", "keep" if later else "reopen"])
    with redirect_stdout(StringIO()):
        segundo_ciclo_case.exercise(admin, capture=save, capture_updates=save)
    check.assertEqual(set(pages), {(phase, lang) for phase in PHASES for lang in ("es", "en")})
    return pages


def report(pages):
    tests = {}
    print('<!doctype html><html lang="es"><meta charset="utf-8">', POLICY)
    print("""
<title>La Horda · Espaciado de la edición</title>
<style>body{font:16px system-ui;color:white;background:#090b0c}
output{color:#73f5c5}iframe{display:block;border:0}</style>
<h1>La Horda · Ediciones 1.0 y 1.1</h1><output>Comprobando…</output>""")
    for (phase, lang), (path, page) in pages.items():
        views = (*VIEWS, (390, True)) if phase == "objection" else VIEWS
        for width, scripts in views:
            title = f"{phase} · {lang} · {width}" + (" · sin scripts" if width <= 390 and not scripts else "")
            tests[title] = dict(js=scripts)
            sandbox = "allow-same-origin allow-scripts" if scripts else "allow-same-origin"
            print(f'<h2>{title}</h2><iframe title="{title}" width="{width}" height="844" data-lang="{lang}" '
                  f'data-phase="{phase}" data-path="{escape(path)}" sandbox="{sandbox}" srcdoc="{escape(page)}"></iframe>')
    print("""
<script>
addEventListener('load', () => {
  const frames = document.querySelectorAll('iframe'), errors = [], distances = new Set()
  const editions = new Map()
  let total = 0
  for (const frame of frames) {
    const d = frame.contentDocument
    const phase = frame.dataset.phase.replace('later-', '')
    const legacy = phase === 'legacy'
    const revised = legacy || ['revised', 'after', 'objection'].includes(phase)
    const changed = ['after', 'objection'].includes(phase)
    const previous = phase.startsWith('previous')
    const reopening = ['reopen', 'signed'].includes(phase)
    const priced = revised || previous || reopening || phase === 'keep'
    const contextual = previous || revised || reopening || phase === 'review'
    const get = selector => d.querySelector(selector)
    const box = node => node.getBoundingClientRect()
    const style = node => frame.contentWindow.getComputedStyle(node)
    const gap = (a,b) => box(b).top - box(a).bottom
    // Las diferencias entre coordenadas fraccionarias pueden dar 5.99994 px para 6 px.
    const close = (a,b) => Math.abs(a-b) < .1
    let count = 0, error, scale = 100
    const expect = (ok, label) => {
      count++
      if (!ok) throw new Error(label + ' al ' + scale + '%')
    }
    try {
      expect(d.documentElement.lang === frame.dataset.lang, 'Idioma')
      const downloads = [...d.querySelectorAll('#descargas a[href*="/descarga/"]')]
      const paths = downloads.map(a => a.getAttribute('href'))
      expect(downloads.length === (revised ? 6 : 5) && new Set(paths).size === downloads.length, 'Descargas distintas')
      expect(!get('#revisiones a[href*="/descarga/"]'), 'Descargas separadas de los créditos')
      const revisionNote = get('#marca-provisional-revision')
      const description = legacy ? 'contenido-zip marca-provisional-revision' : 'contenido-zip'
      expect(get('#descargas a.button').getAttribute('aria-describedby') === description, 'Contenido del ZIP')
      expect(!!revisionNote === legacy, 'Presentación de la revisión')
      const described = downloads.filter(a => a.matches('[aria-describedby~="marca-provisional-revision"]'))
      expect(described.length === (legacy ? 5 : 0) && described.every(a => !a.closest('#contenido-zip')),
             'Solo la revisión antigua remite a su propia leyenda')
      const historical = get('#contenido-zip a[href$="/descarga/zip/"]')
      expect(!!historical === revised, 'Paquete histórico')
      const marker = get('#contenido-zip #marca-provisional')
      expect(!!marker === revised && d.body.textContent.split('[P]').length === (legacy ? 3 : revised ? 2 : 1),
             'Marca explicada solo en la edición revisada')
      if (marker) {
        expect(historical.textContent.includes('1.0'), 'Versión del paquete histórico')
        const references = downloads.filter(a => a.matches('[aria-describedby~="marca-provisional"]'))
        expect(d.querySelectorAll('#marca-provisional').length === 1 &&
               references.length === 1 && references[0] === historical,
               'Solo el ZIP histórico remite a la leyenda')
        expect(marker.textContent.includes('[P]') && !marker.querySelector('a') &&
               marker.textContent.includes(get('#resultado-P31 .trial').textContent.trim()),
               'Mismo estado que la tarjeta de P31')
        expect(gap(historical.closest('.inline'), marker) >= -.1 &&
               box(marker).left < box(historical).right && box(marker).right > box(historical).left,
               'Explicación bajo el enlace histórico')
      }
      expect(downloads.every(a => a.hreflang === 'es' && a.type), 'Idioma y tipo de descarga')
      const legend = get('#contenido-zip')
      expect(paths.every(p => new RegExp('^/p/[^/]+/ediciones/[^/]+/descarga/(pdf|md|tex|json|zip)/$').test(p)),
             'Rutas de descarga en español')
      expect(legend.closest('#descargas') && !legend.closest('#documentos,#revisiones') &&
             !legend.querySelector('[id^="evidencia-"],a[href*="/seguimiento/"],a[href*="/hallazgos/"]'),
             'Leyenda separada del inventario y de los créditos')
      const rows = [...d.querySelectorAll('#documentos [id^="evidencia-"]')]
      expect(rows.length === (revised ? 5 : 4) && rows.every(row =>
        row.querySelectorAll('small').length === 1 && row.querySelector('.evidence-name')?.textContent.trim()),
             'Un rótulo por evidencia')
      const evidence = rows.map(row => [row.id, row.querySelector('strong').textContent,
        row.querySelector('[lang="es"]').textContent, row.querySelector('code')?.textContent])
      const states = ['P30','P31'].map(code => {
        const card = get('#resultado-'+code)
        return [!!card.querySelector('.trial'), card.querySelector('time[datetime]')?.dateTime,
                get('#tras-'+code)?.className]
      })
      const signature = JSON.stringify([paths, evidence, historical?.getAttribute('href'), states])
      if (!editions.has(frame.dataset.phase)) editions.set(frame.dataset.phase, signature)
      expect(editions.get(frame.dataset.phase) === signature,
             'Descargas, evidencias o estados distintos entre idiomas')
      const table = get('#comparacion table')
      expect(table && table.rows.length === 5, 'Tabla de comparación incompleta')
      expect(table.classList.contains('other-period') === (phase === 'keep'), 'Otra vigencia')
      expect(table.classList.contains('alternative-price') === reopening, 'Precio pendiente de publicación')
      const notice = get('#aviso-tarifa')
      expect(!!notice === (!revised && phase !== 'cited'), 'Aviso')
      expect(table.getAttribute('aria-describedby') === (revised ? 'cambio-oferta' : notice?.id ?? null), 'Aviso asociado')
      if (revised) {
        expect(!get('#tras-publicarse').closest('article') && !get('#descargas').closest('#revisiones'), 'Vigencia y descargas')
        expect(get('#tras-publicarse').classList.contains('error') === changed, 'Vigencia de P30')
        expect(!!get('.changed-verdict') === changed, 'Cambio de dictamen en portada')
        expect(get('#tras-P31') && get('#resultado-P31 .trial'), 'Comparación provisional')
        expect(get('#cambio-oferta strong').textContent.includes('B → A'), 'Cambio de oferta destacado')
        expect(get('#historial').querySelectorAll('.milestone').length === 2, 'Historial de los dos hitos')
        for (const code of ['P30','P31']) {
          const result = get('#resultado-'+code)
          expect(result.querySelector('time[datetime]') && result.getAttribute('aria-describedby') === 'tras-'+code,
                 'Fecha y estado de '+code)
          expect(result.querySelector('.result-sources') && result.querySelector('.result-permalinks'), 'Enlaces de '+code)
        }
      }
      expect(!get('#sintesis aside'), 'La cita contiene un aviso posterior')
      for (const code of ['P30','P31']) {
        const link = get('#aviso-'+code+' a')
        const hash = previous ? '#resultado-'+code : changed ? '#tras-publicarse' :
                     revised ? '#historial' : '#aviso-tarifa'
        expect(!!link === contextual && (!link || link.hash === hash), 'Aviso de '+code)
        if (revised) {
          const history = get('#aviso-'+code+' .antecedent').textContent
          expect(history.includes('#43') && history.includes('#49'), 'Antecedentes de '+code)
        }
        if (phase.endsWith('objection')) {
          const anchor = previous ? '#aviso-tarifa' : '#tras-publicarse'
          expect(get('#aviso-'+code+' a[href="'+anchor+'"]').textContent.includes('#76'),
                 'Objeción posterior en '+code)
        }
      }
      for (const link of d.querySelectorAll('a[href^="#"]'))
        expect(d.querySelectorAll(link.hash).length === 1, 'Destino de ' + link.hash)
      const form = get('form.language'), button = form.querySelector('button[name="language"]')
      const win = frame.contentWindow, base = form.elements.next.value
      const anchors = d.querySelectorAll('[id^="resultado-"],[id^="dictamen-"],[id^="evidencia-"],' +
        '[id^="movimiento-"],[id^="tras-"],#comparacion,#aviso-tarifa,#descargas')
      for (const target of anchors) {
        win.location.hash = '#' + target.id
        const data = new win.FormData(form, button)
        const fragment = frame.sandbox.contains('allow-scripts') ? '#' + target.id : ''
        expect(data.get('next') === base + fragment, 'Idioma en ' + target.id)
        expect(data.get('language') !== frame.dataset.lang, 'Cambio de idioma')
      }
      win.location.hash = ''
      for (const row of table.rows)
        expect(row.cells.length === (priced ? 3 : 2), 'Columnas por fase')
      const prices = [...table.rows].slice(1).map(row => [...row.cells].slice(1).map(c => c.textContent.trim()))
      const amounts = [['320 EUR','320 EUR'],['240 EUR','340 EUR'],['B','A'],['80 EUR','20 EUR']]
      expect(prices.every((row,i) => row.every((value,j) => value === amounts[i][j])), 'Precios, ahorro y ganadora')
      if (priced && !previous) {
        const [a,b] = table.tFoot.rows[0].querySelectorAll('td')
        expect(style(a).color !== style(b).color, 'Distinguir el precio de E125')
        expect(!['rgba(0, 0, 0, 0)', style(table.tFoot).backgroundColor].includes(style(b).backgroundColor),
               'Fondo del importe')
      }
      const cards = d.querySelectorAll('#sintesis .layout>.box')
      expect(cards.length === 2, 'Tarjetas de P30 y P31')
      // Proyectar el orden de Tab de todos los enlaces de estos bloques.
      // La 1.0 coloca las descargas antes de la síntesis. La 1.1 añade el historial.
      const blocks = revised ? [...cards, get('#descargas'), get('#historial')] : [get('#descargas'), ...cards]
      const controls = 'a[href],button,input,select,textarea,summary,[tabindex]'
      const stops = blocks.flatMap(block => [...block.querySelectorAll(controls)])
      const ordered = [...d.querySelectorAll(controls)].filter(el => stops.includes(el))
      const priority = el => el.tabIndex > 0 ? el.tabIndex : Infinity
      ordered.sort((a,b) => priority(a) - priority(b))
      expect(ordered.every((el,i) => el === stops[i]), 'Secuencia de tabulación entre los bloques')
      for (const card of cards) {
        const links = [...card.querySelectorAll('a[href]')]
        const sources = links.filter(a => a.hash.startsWith('#evidencia-'))
        const cites = links.filter(a => a.hash === '#' + card.id)
        expect(sources.length > 0 && cites.length === 1 && links.at(-1) === cites[0],
               'La cita sigue a las fuentes de '+card.id)
        expect(!links.some(a => a.href.includes('/descarga/')), 'Descarga intercalada en '+card.id)
      }
      for (scale of [100,150,200]) {
        d.documentElement.style.fontSize = scale+'%'
        for (const el of stops)
          expect(el.tabIndex >= 0 && !el.disabled && !el.closest('[inert]') &&
                 el.checkVisibility({visibilityProperty:true, opacityProperty:true}) && el.getClientRects().length,
                 'Control accesible por Tab en '+el.closest('section').id)
        for (const [i,block] of blocks.entries()) {
          expect(!!block.querySelector('a[href]'), 'Enlaces de '+block.id)
          if (i === 0) continue
          const a = box(blocks[i-1]), b = box(block)
          expect(a.bottom <= b.top + .1 || a.right <= b.left + .1,
                 'Orden de lectura y foco antes de '+block.id)
        }
        const expected = Math.max(20, Math.min(30, frame.width * .022))
        const containers = [get('.edition'), get('#sintesis')]
        for (const parent of containers) {
          if (contextual && parent.id === 'sintesis') {
            const sections = [...parent.querySelectorAll(':scope > section,.layout > section'), ...d.querySelectorAll('.result-notice')]
            for (const [i,el] of sections.entries()) for (const other of sections.slice(i+1)) {
              const space = Math.max(gap(el,other),gap(other,el),box(other).left-box(el).right,box(el).left-box(other).right)
              expect(space >= Math.min(expected,24)-.1, 'Se solapan '+el.id+' y '+other.id+' · '+space)
            }
            continue
          }
          const children = parent.children
          for (let i=1; i<children.length; i++) {
            const space = gap(children[i-1],children[i])
            expect(close(space,expected), 'Separación de bloques ' + space)
            distances.add(frame.width + ' px → ' + space.toFixed(1) + ' px')
          }
        }
        for (const link of d.querySelectorAll('.edition-notice a,.edition-links a,.cost-comparison>a,.offer-change a,.result-status a'))
          expect(box(link).height >= 43.9 && box(link).width >= 43.9, 'Área del enlace ' + link.textContent)
        for (const row of rows) {
          const label = row.querySelector('small')
          const path = label.querySelector('code')
          if (path) expect(style(path).fontSize === style(label).fontSize, 'Tamaño de ' + path.textContent)
          const below = gap(label, row.querySelector('.edition-links'))
          expect(box(label).height > 0 && close(gap(row.querySelector('p'), label), 4) &&
                 (below >= 0 || close(below, 0)), 'Rótulo de ' + row.id + ' · margen inferior ' + below)
        }
        const [a,b] = cards
        const next = contextual && box(b).top > box(a).bottom ? get('#aviso-P31') : b
        expect(close(Math.max(gap(a,next), box(next).left-box(a).right),next === b ? 24 : expected), 'Tarjetas de resultados')
        expect(d.documentElement.scrollWidth <= d.documentElement.clientWidth, 'Ancho')
        for (const row of table.rows) for (const cell of row.cells) {
          expect(cell.scrollWidth <= cell.clientWidth+1, 'Ancho de celda')
          expect(close(box(cell).left,box(table.rows[0].cells[cell.cellIndex]).left), 'Columnas')
        }
        if (revised) {
          expect(gap(get('#cambio-oferta'), table) > 0, 'Aviso sobre la tabla')
          for (const card of cards)
            expect(gap(card.querySelector('.result-sources'),card.querySelector('.result-permalinks')) > 0, 'Fuentes y cita')
        }
        for (const card of cards) {
          const code = card.id.slice(-3)
          const message = get('#aviso-'+code)
          if (phase === 'objection' && frame.width <= 390) {
            const holder = card.querySelector('.result-permalinks')
            const link = holder.querySelector('a[href]')
            link.focus()
            const rects = [...link.getClientRects()]
            expect(d.activeElement === link && rects.length && holder.scrollWidth <= holder.clientWidth + 1 &&
                   rects.every(r => r.left >= 0 && r.right <= win.innerWidth && r.top >= 0 &&
                                    r.bottom <= win.innerHeight && r.height && r.width), 'Foco visible en '+code)
            // La copia srcdoc no tiene servidor. Interceptar la ruta antes
            // de seguir el fragmento en la misma edición local.
            let destination
            link.addEventListener('click', event => {
              event.preventDefault()
              destination = event.currentTarget.getAttribute('href')
            }, {once:true})
            link.click()
            expect(destination === frame.dataset.path + '#' + card.id, 'Cita de la misma edición para '+code)
            win.location.hash = link.hash
          } else {
            win.location.hash = '#' + card.id
          }
          const heading = box(card.querySelector('h2'))
          expect(card.matches(':target') && heading.top >= 0 && heading.bottom <= win.innerHeight,
                 'Título visible en '+code)
          if (message) {
            const rect = box(message)
            expect(rect.top >= 0 && rect.bottom <= box(card).top, 'Vigencia visible en '+code+' · '+rect.top+' / '+rect.bottom)
            expect(close(rect.left,box(card).left) && close(rect.width,box(card).width) &&
                   close(gap(message,card),expected), 'Aviso junto a '+code)
            for (const link of message.querySelectorAll('a')) {
              const bounds = box(link)
              expect(d.elementFromPoint(bounds.left+4,bounds.top+6)?.closest('a') === link, 'Aviso pulsable en '+code)
            }
          }
        }
        win.location.hash = '#descargas'
        const section = get('#descargas')
        expect(section.matches(':target') && box(section).top >= -1 && box(section).top < win.innerHeight,
               'Entrada por las descargas')
        expect(gap(get('#descargas a.button').parentElement, legend) >= -.1, 'Nota bajo las descargas')
        if (revisionNote) {
          expect(revisionNote.textContent.includes('1.1') &&
                 revisionNote.textContent.includes(get('#resultado-P31 .trial').textContent.trim()),
                 'Leyenda propia de los archivos de la revisión')
          expect(gap(get('#descargas a.button').parentElement, revisionNote) >= -.1 &&
                 gap(revisionNote, legend) >= -.1 && box(revisionNote).right <= win.innerWidth,
                 'Leyenda de 1.1 entre las descargas y el inventario')
        }
        for (const other of [get('#documentos'), get('#revisiones')].filter(Boolean))
          expect(Math.max(gap(other,legend), gap(legend,other)) >= -.1, 'Separación de ' + other.id)
        if (marker) {
          const historical = legend.querySelector('a[href$="/descarga/zip/"]')
          historical.scrollIntoView({block:'center'})
          const rect = box(historical)
          expect(d.elementFromPoint(rect.left+4, rect.top+6)?.closest('a') === historical, 'ZIP histórico pulsable')
          marker.scrollIntoView({block:'start'})
          expect(box(marker).top >= -1 && box(marker).top < win.innerHeight &&
                 box(marker).left >= 0 && box(marker).right <= win.innerWidth, 'Leyenda histórica visible')
        }
        win.location.hash = ''
        win.scrollTo(0, 0)
        if (!notice) continue
        const links = get('.edition-intro .edition-links:last-child')
        expect(close(gap(links,notice),expected), 'Margen sobre el aviso')
        expect(close(gap(notice,get('#comparacion')),expected), 'Margen bajo el aviso')
        const parts = notice.children
        const padding = frame.width <= 560 ? 14 : 18
        expect(close(box(parts[0]).top - box(notice).top,padding) &&
               close(box(notice).bottom - box(parts[parts.length-1]).bottom,padding), 'Relleno del aviso')
        for (let i=1; i<parts.length; i++)
          expect(close(gap(parts[i-1],parts[i]),6), 'Espacio interno del aviso')
      }
    } catch (e) {
      error = String(e)
      errors.push(frame.title+' · '+error)
    }
    total += count
    if (window.dump) window.dump('""" + MARK + """' + JSON.stringify({id:frame.title,count,error}) + '\\n')
    d.documentElement.style.fontSize = '100%'
  }
  const output = document.querySelector('output')
  if (errors.length) output.style.color = '#ffb3af'
  output.textContent = frames.length+' vistas · '+total+' comprobaciones · '+errors.length+' problemas'
  output.append(document.createElement('br'), 'Separación entre bloques · ' + [...distances].join(' · '))
  for (const error of errors) output.append(document.createElement('br'), error)
})
</script></html>""")
    return tests


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--firefox", action="store_true", help="Comprobar el informe en Firefox local")
    mode.add_argument("--teclado", action="store_true", help="Recorrer las ediciones con Tab y Mayús+Tab")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="la-horda-edicion-") as directory:
        root = Path(directory)
        setup(root)
        pages = samples()
        if args.teclado:
            copies = []
            for (phase, lang), (_, html) in pages.items():
                name = f"{phase}-{lang}.html"
                (root / name).write_text(html, encoding="utf-8")
                copies.append(name)
            subprocess.run(["node", str(Path(__file__).with_suffix(".js")), str(root), *copies],
                           check=True, timeout=180)
        elif args.firefox:
            path = root / "edicion.html"
            with path.open("w", encoding="utf-8") as stream, redirect_stdout(stream):
                tests = report(pages)
            firefox(root, path, tests)
        else:
            report(pages)
