"""Vista 13. Dos preguntas, cifras y antecedente en Firefox, sin red ni envíos.

.venv/bin/python -B -W error -m pruebas.borrador_visual
"""
from contextlib import redirect_stdout
from html import escape
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pruebas import correccion_case, segundo_ciclo_case
from pruebas.formularios_visual import MARK, POLICY, firefox, public_page
from pruebas.portal_case import administrator, check, client, setup
from pruebas.publicacion_case import LONG_QUESTION, translate_long_question
from pruebas.salas import sample


def samples():
    from servidor.administracion.proyectos import activate
    from servidor.conocimiento.publicacion import published

    _, admin = administrator()
    visitor = client()
    pages = {}

    def save(phase, path):
        for lang in ("es", "en"):
            response = visitor.get(path, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual(response.status_code, 200)
            check.assertIn("no-store", response["Cache-Control"])
            pages[phase, lang] = public_page(response, lang)
            if phase in ("keep", "translated"):
                check.assertIn(LONG_QUESTION, pages[phase, lang])

    first = activate(user=admin, question="¿Qué recursos necesita el laboratorio de ensayo?")
    save("root", f"/p/{first.pk}/publicacion/")
    save("pending", f"/p/{sample(admin, waiting=True).pk}/borrador/")
    publish = correccion_case.publish

    def capture(project, events, edition, *, source=None):
        publish(project, events, edition, source=source)
        phase = published(project, edition=edition)["phase"]
        save(phase, f"/p/{project.pk}/borrador/")

    def revision(phase, url):
        if phase in ("revised", "after"):
            save(phase, url.split("ediciones/")[0] + "borrador/")

    with redirect_stdout(StringIO()), patch.object(correccion_case, "publish", capture):
        project, _, _ = correccion_case.exercise(admin=admin, visible=True, later=True, question=LONG_QUESTION)
        translate_long_question(project)
        save("translated", f"/p/{project.pk}/borrador/")
        segundo_ciclo_case.exercise(admin, capture=revision)
    phases = ("root", "pending", "cited", "review", "keep", "translated", "reopen", "revised", "after")
    check.assertEqual(set(pages), {(phase, lang) for phase in phases for lang in ("es", "en")})
    return pages


def report(pages, path):
    tests = {}
    with path.open("w", encoding="utf-8") as out:
        print('<!doctype html><html lang="es"><meta charset="utf-8">', POLICY,
              '<title>La Horda · Borrador</title><style>iframe{border:0;display:block}</style>', file=out)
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
    const d = frame.contentDocument, phase = frame.dataset.phase
    const rect = node => node.getBoundingClientRect()
    const close = (x,y) => Math.abs(x-y) < .5
    const all = selector => [...d.querySelectorAll(selector)]
    let count = 0, error, scale = 100
    function check(ok, label) {
      count++
      if (!ok) throw new Error(label+' · '+scale+'%')
    }
    try {
      const cards = all('.draft-card')
      const initial = ['root','pending'].includes(phase)
      const revised = ['revised','after'].includes(phase)
      const question = d.getElementById('pregunta-principal')
      check(all('#pregunta-principal').length === 1 && question.matches('h2') &&
            question.textContent.trim(), 'Pregunta principal única')
      const first = d.querySelector('.draft > section')
      check(first === question.closest('section') && first.getAttribute('aria-labelledby') === question.id,
            'Pregunta en la sección inicial')
      const original = first.querySelector('.original p') || question
      check(original.closest('[lang]').lang === 'es', 'Idioma del original de la muestra')
      const long = ['keep','translated'].includes(phase)
      if (long) check((original !== question) === (phase === 'translated' && frame.dataset.lang === 'en'),
                      'Original visible en el título o disponible junto a la traducción')
      if (original !== question) {
        check(question.closest('[lang]').lang === frame.dataset.lang, 'Idioma de la traducción')
        if (long) original.closest('details').open = true
      }
      const order = [d.querySelector('.draft h1'), question, ...(initial ? [d.getElementById('pendientes')] :
                     [...cards, d.querySelector('.draft-history')])]
      for (const [i, el] of order.entries()) if (i)
        check(order[i-1].compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING, 'Orden de lectura')
      let previousSize = 0
      for (scale of [100,150,200]) {
        d.documentElement.style.fontSize = scale+'%'
        check(d.documentElement.lang === frame.dataset.lang, 'Idioma')
        check(d.documentElement.scrollWidth <= d.documentElement.clientWidth, 'Ancho de página')
        const size = parseFloat(frame.contentWindow.getComputedStyle(question).fontSize)
        check(size > previousSize, 'Ampliación del título de la pregunta')
        previousSize = size
        const box = rect(first)
        check(box.bottom < rect(order[2]).top, 'Pregunta separada de los pendientes o resultados')
        if (long) for (const text of new Set([question,original])) {
          const range = d.createRange()
          range.selectNodeContents(text)
          const lines = [...range.getClientRects()]
          check(lines.length > 1 && lines.at(-1).top > lines[0].top, 'Pregunta extensa en varias líneas')
          check(lines.every(line => line.left >= box.left && line.right <= box.right &&
                line.top >= box.top && line.bottom <= box.bottom), 'Pregunta completa dentro de su sección')
        }
        check(!!d.querySelector('#pendientes') === initial, 'Lista de preguntas')
        check(cards.length === (initial ? 0 : 2), 'Tarjetas')
        for (const el of all('main a, main summary, .draft-question, .original p, .draft-card, dt, dd, h2')) {
          check(el.scrollWidth <= el.clientWidth+1, 'Desborde de '+el.textContent.trim())
          if (el.matches('a,summary')) check(rect(el).height >= 44, 'Área de '+el.textContent.trim())
        }
        if (initial) continue
        const [a,b] = cards.map(rect)
        const columns = close(a.top,b.top)
        check(columns ? b.left-a.right >= 15 : b.top-a.bottom >= 13, 'Separación entre preguntas')
        if (frame.width <= 390 || (frame.width >= 1366 && scale === 100))
          check(columns === (frame.width >= 1366), 'Distribución de tarjetas')
        const values = cards.map(card => [...card.querySelectorAll('dd')].map(rect))
        for (const [index,card] of cards.entries()) {
          const rows = values[index]
          check(rows.length === 3 && rows.every(row => close(row.right,rows[0].right)), 'Importes alineados')
          const digits = [...card.querySelectorAll('dd')].filter(node => node.textContent.includes(' EUR'))
          const ends = digits.map(node => {
            const range = d.createRange()
            range.setStart(node.firstChild,0)
            range.setEnd(node.firstChild,node.textContent.indexOf(' '))
            return rect(range).right
          })
          check(ends.length === (index ? 2 : 3) && ends.every(end => close(end,ends[0])), 'Alineación de dígitos')
          const labels = [...card.querySelectorAll('dt')]
          for (const [i,label] of labels.entries()) {
            check(rect(label).right <= rows[i].left, 'Etiqueta separada del importe')
            check(frame.contentWindow.getComputedStyle(label.nextElementSibling).fontVariantNumeric
                  .includes('tabular-nums'), 'Cifras tabulares')
          }
          check(rect(card.querySelector('h2')).bottom < rows[0].top, 'Conclusión antes de las cifras')
          check(rows[2].bottom < rect(card.querySelector('.draft-refs')).top, 'Enlaces tras las cifras')
        }
        if (columns) check(values[0].every((row,i) => close(row.top,values[1][i].top)), 'Filas entre tarjetas')
        const history = d.querySelector('.draft-history')
        check(rect(history).top > Math.max(a.bottom,b.bottom), 'Corte separado')
        check((history.id === 'antecedente') === revised, 'Antecedente tras la 1.1')
        if (revised || phase === 'reopen') {
          const sources = rect(d.querySelector('.draft-sources'))
          check(sources.top > b.bottom && sources.bottom < rect(history).top, 'Referencia a E125')
        }
      }
    } catch (e) { error = String(e) }
    window.dump('""" + MARK + """'+JSON.stringify({id:frame.title,count,error})+'\\n')
  }
})
</script></html>""", file=out)
    return tests


if __name__ == "__main__":
    with TemporaryDirectory(prefix="la-horda-borrador-") as directory:
        root = Path(directory)
        setup(root)
        path = root / "borrador.html"
        tests = report(samples(), path)
        firefox(root, path, tests)
        print("Vista 13 · ES y EN · 320, 390, 768 y 1366 px · texto al 100, 150 y 200 %")
