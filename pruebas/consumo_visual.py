"""Vista 22 en Firefox sobre el HTML del panel con SQLite temporal, sin conexión.

TMPDIR=/tmp .venv/bin/python -B -W error -m pruebas.consumo_visual
"""
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from pruebas.consumo_case import periods
from pruebas.formularios_visual import MARK, POLICY, firefox, public_page
from pruebas.portal_case import administrator, check, setup


def samples():
    pages = {}

    def capture(phase, lang, response):
        pages[phase, lang] = public_page(response, lang)

    periods(*administrator(), capture=capture)
    phases = ("empty", "estimate", "provisional", "dia", "semana", "mes", "acumulado",
              "mixed", "expiring", "expired", "held", "exhausted", "suspended", "zero")
    check.assertEqual(set(pages), {(phase, lang) for phase in phases for lang in ("es", "en")})
    return pages


def report(pages, path):
    tests = {}
    with path.open("w", encoding="utf-8") as out:
        print('<!doctype html><html lang="es"><meta charset="utf-8">', POLICY,
              '<title>La Horda · Consumo</title><style>iframe{border:0;display:block}</style>', file=out)
        for (phase, lang), page in pages.items():
            for width in (320, 390, 768, 1366):
                title = f"{phase} · {lang} · {width}"
                tests[title] = dict(js=False)
                print(f'<iframe title="{title}" width="{width}" height="844" data-lang="{lang}" '
                      f'data-phase="{phase}" sandbox="allow-same-origin" srcdoc="{escape(page)}"></iframe>', file=out)
        print("""
<script>
addEventListener('load', () => {
  for (const frame of document.querySelectorAll('iframe')) {
    const d = frame.contentDocument, phase = frame.dataset.phase, width = Number(frame.width)
    const all = sel => [...d.querySelectorAll(sel)]
    const rect = el => el.getBoundingClientRect()
    let count = 0, error, scale = 100
    function expect(ok,label) {
      count++
      if (!ok) throw new Error(label+' · '+scale+'%')
    }
    try {
      const cards = all('.coverage .usage-card')
      const sections = ['fondo','participacion','cobertura','pauses'].map(id => d.getElementById(id))
      expect(d.documentElement.lang === frame.dataset.lang,'Idioma')
      expect(d.documentElement.scrollWidth <= d.documentElement.clientWidth, 'Ancho de la página')
      expect(cards.length === (['empty','held','exhausted','suspended','zero'].includes(phase) ? 1 :
        ['mixed','expiring','expired'].includes(phase) ? 6 :
        ['semana','mes','acumulado'].includes(phase) ? 3 : 2), 'Orígenes')
      expect(!d.querySelector('.coverage table'), 'Tabla horizontal')
      expect(all('.usage-period a[aria-current]').length === 1, 'Periodo seleccionado')
      expect(all('.usage-period a').length === 4,'Periodos disponibles')
      for (const card of cards) {
        expect(!!card.querySelector('h4') && !!card.querySelector('.origin-summary'), 'Resumen')
        expect(card.querySelectorAll('h5').length === 2,'Medición y conciliación')
      }
      for (const bar of all('.usage meter')) {
        expect(bar.max > 0 && bar.min === 0 && Number(bar.getAttribute('value')) === bar.value,'Escala de barra')
        const ids = bar.getAttribute('aria-labelledby')?.split(' ')
        expect(bar.getAttribute('aria-label') || ids?.every(id => d.getElementById(id)?.textContent.trim()),'Nombre de barra')
      }
      if (phase === 'dia') {
        const bars = all('.comparison meter')
        expect(bars.length === 2 && bars[0].value === 300 && bars[1].value === 1234 &&
               bars.every(bar => bar.max === 1534), 'Base común de comparación')
      }
      for (scale of [100,150,200]) {
        d.documentElement.style.fontSize = scale+'%'
        const [fund,external,coverage,pauses] = sections.map(rect)
        expect(external.top-fund.bottom >= 23.9,'Separación del fondo')
        const gap = coverage.top-external.bottom
        expect(Math.round(gap) === (width === 1366 ? 36 : 24),'Separación vertical '+gap)
        expect(pauses.top-coverage.bottom >= 23.9,'Separación de las pausas')
        for (const node of all('.usage-panels,.usage-panels :is(section,div,p,h2,h3,h4,h5,dl,dt,dd,nav,a,meter)')) {
          const box = rect(node)
          expect(box.width > 0 && box.height > 0 && box.left >= 0 && box.right <= width+.1 &&
                 node.scrollWidth <= node.clientWidth+1,'Desborde en '+node.tagName+' '+node.textContent.trim().slice(0,40))
          if (node.matches('a')) expect(box.width >= 44 && box.height >= 44,'Área del selector')
        }
        for (const group of all('.usage-grid')) {
          const boxes = [...group.children].map(rect)
          for (let i=1; i<boxes.length; i++) {
            const a = boxes[i-1], b = boxes[i]
            expect(b.top-a.bottom >= 15.9 || (width > 390 && b.left-a.right >= 15.9), 'Margen de tarjetas')
          }
          if (boxes.length > 1 && width === 1366 && scale === 100)
            expect(boxes[1].left > boxes[0].right,'Comparación en escritorio')
        }
      }
    } catch (e) { error = String(e) }
    window.dump('""" + MARK + """'+JSON.stringify({id:frame.title,count,error})+'\\n')
  }
})
</script></html>""", file=out)
    return tests


if __name__ == "__main__":
    with TemporaryDirectory(prefix="la-horda-consumo-") as directory:
        root = Path(directory)
        setup(root)
        path = root / "consumo.html"
        tests = report(samples(), path)
        firefox(root, path, tests)
        print("Vista 22 · ES/EN · separación de 24 px a 320, 390 y 768 px y 36 px a 1366 px")
