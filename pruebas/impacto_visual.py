"""Vista 27. Seguir la evaluación citada y medir la comparación en Firefox sin red.

.venv/bin/python -B -W error -m pruebas.impacto_visual
"""
from contextlib import redirect_stdout
from html import escape
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test.html import parse_html

from pruebas import correccion_case, segundo_ciclo_case, valoracion_case
from pruebas.formularios_visual import MARK, POLICY, firefox, public_page
from pruebas.idioma_case import elements
from pruebas.paginacion_case import href, one
from pruebas.portal_case import administrator, check, client, setup


def samples():
    from servidor.conocimiento.publicacion import published

    _, admin = administrator()
    visitor = client()
    pages = {}

    def capture(phase, edition):
        if phase in ("previous", "previous-after"):
            return
        for lang in ("es", "en"):
            def read(path):
                response = visitor.get(path, HTTP_ACCEPT_LANGUAGE=lang)
                check.assertEqual(response.status_code, 200)
                return public_page(response, lang)

            article = one(parse_html(read(edition)), "article", id="sintesis")
            # El selector compartido forma parte del texto citable. La lógica
            # del fragmento de impacto solo corresponde al seguimiento.
            for script in elements(article, "script"):
                check.assertNotIn("#impacto", script)
            credits = one(article, id="revisiones")
            link, = [href(a) for a in elements(credits, "a") if "#evaluacion-" in href(a)]
            path, fragment = link.split("#")
            page = read(path)
            one(parse_html(page), id=fragment)
            pages[phase, lang] = page, fragment

    publish = correccion_case.publish

    def initial(project, events, edition, *, source=None):
        publish(project, events, edition, source=source)
        phase = published(project)["phase"]
        if phase in ("cited", "review"):
            capture(phase, f"/p/{project.pk}/ediciones/{edition}/")

    with redirect_stdout(StringIO()):
        with patch.object(correccion_case, "publish", initial):
            valoracion_case.exercise(admin, capture=capture)
        segundo_ciclo_case.exercise(admin, capture=capture)
    phases = ("cited", "review", "reopen", "pending", "skills", "revised", "after")
    check.assertEqual(set(pages), {(phase, lang) for phase in phases for lang in ("es", "en")})
    return pages


def build(pages, path):
    tests = {}
    frames = ['<!doctype html><meta charset="utf-8">', POLICY,
              '<title>La Horda · Impacto del aporte</title><style>iframe{border:none;display:block}</style>']
    for (phase, lang), (page, fragment) in pages.items():
        # El fragmento está presente al interpretar la ficha, igual que al llegar desde la edición.
        page = page.replace("</head>", f'<script>location.hash="#{fragment}"</script></head>')
        for width in (320, 390, 768, 1366):
            for js in (True, False):
                uid = f"{phase} · {lang} · {width} · {'JS' if js else 'sin JS'}"
                tests[uid] = dict(js=js)
                sandbox = "allow-same-origin allow-scripts" if js else "allow-same-origin"
                frames.append(f'<iframe title="{uid}" width="{width}" height="844" sandbox="{sandbox}" '
                              f'data-phase="{phase}" data-anchor="{fragment}" srcdoc="{escape(page)}"></iframe>')
    frames.append("""
<script>
addEventListener('load', () => {
  for (const frame of document.querySelectorAll('iframe')) {
    const d = frame.contentDocument, w = frame.contentWindow
    const {phase, anchor} = frame.dataset, js = frame.sandbox.contains('allow-scripts')
    const get = selector => d.querySelector(selector), box = el => el.getBoundingClientRect()
    const all = selector => [...d.querySelectorAll(selector)]
    const cited = d.getElementById(anchor), impact = get('#impacto')
    let count = 0, error, scale = 100
    const expect = (ok, message) => {
      count++
      if (!ok) throw new Error(message+' · '+scale+'%')
    }
    try {
      if (!js) w.location.hash = '#'+anchor
      expect(cited.matches(':target'), 'Destino de la edición')
      const previous = ['pending', 'skills'].includes(phase)
      expect(cited.matches('details.previous') === previous, 'Historial de la cita')
      const details = previous ? cited : cited.querySelector('details.current')
      expect(details.open && box(details.querySelector('.rationale')).height > 0, 'Justificación plegada')
      const current = cited.closest('.quality')
      expect(!get('#impacto details.current .grade-change'), 'Variación en la vigente')
      expect(all('#impacto .net-change').every(n => n.closest('details.previous') === cited),
             'Total fuera de la cita')
      if (previous) {
        const back = cited.querySelector('.grade-change a')
        expect(back.hash === '#'+current.id, 'Enlace a otra competencia')
        expect(cited.querySelector('.grade-change').innerText.includes('5 / 5'), 'Criterio anterior')
        const total = cited.querySelector('.grade-change .net-change')
        const contribution = cited.querySelector('.grade-change .contribution')
        expect(!!total === (phase === 'skills') && !!contribution === !!total, 'Dos notas completas')
        if (total) {
          expect(box(total).height > 0 && /4[.,]70.*4[.,]45.*4[.,]5.*−0[.,]25/.test(total.innerText), 'Total ponderado')
          expect(/0[.,]25/.test(contribution.innerText), 'Aportación de la utilidad')
        }
        if (js) expect(all('details.previous[open]').length === 1, 'Otra evaluación abierta')
      }
      expect(all('.published-verdict').length === (['revised','after'].includes(phase) ? 2 : 1), 'Ediciones')
      expect(all('.current-verdict li').length === 2 && all('#total-preguntas').length === 1, 'Preguntas')
      const form = get('form.language')
      const next = new w.FormData(form, form.querySelector('button')).get('next')
      expect(next === form.elements.next.value + (js ? '#'+anchor : ''), 'Idioma y fragmento')
      for (scale of [100, 150, 200]) {
        d.documentElement.style.fontSize = scale+'%'
        const bounds = box(impact)
        expect(Math.abs(bounds.width - box(get('main')).width) < 1, 'Impacto a ancho completo')
        expect(bounds.top > Math.max(box(get('#agente')).bottom, box(get('#colaboracion')).bottom), 'Orden')
        expect(d.documentElement.scrollWidth <= d.documentElement.clientWidth, 'Desborde horizontal')
        for (const selector of ['.impact-grades', '.impact-standing', '#publicaciones', '.impact-totals']) {
          const cards = [...get(selector).children].map(box)
          for (const [i, a] of cards.entries()) for (const b of cards.slice(i+1)) {
            expect(a.bottom <= b.top || a.right <= b.left, 'Solapamiento en '+selector)
            if (frame.width <= 850) expect(a.bottom <= b.top, 'Dos columnas en móvil')
            if (frame.width >= 1366 && scale === 100) expect(a.right <= b.left, 'Comparación apilada')
          }
        }
        for (const item of all('#impacto a, #impacto summary, #impacto .criteria > div, .point-sum, .net-change')) {
          if (!box(item).height) continue
          expect(item.scrollWidth <= item.clientWidth + 1 && box(item).right <= bounds.right, 'Ancho de '+item.tagName)
          if (item.matches('a, summary')) expect(box(item).height >= 43.9 && box(item).width >= 43.9, 'Área táctil')
        }
        if (previous && Number(frame.width) === 320) {
          const change = cited.querySelector('.grade-change')
          const parts = [...change.querySelectorAll('.current-reason, .contribution, .net-change')]
          expect(parts.length === (phase === 'skills' ? 3 : 1), 'Partes de la explicación')
          const es = d.documentElement.lang === 'es'
          const decimal = es ? '0,0029411764705882' : '0.0029411764705882'
          const adjacent = all('#impacto .quality, #impacto .impact-credit, #impacto .impact-totals > div')
                           .filter(card => card !== current)
          const sizes = adjacent.map(box), width = box(current).width
          const added = parts.map(part => {
            const text = d.createTextNode(' '+'Referencia_larga_'.repeat(10)+' '+decimal+' cierre')
            part.append(text)
            return text
          })
          expect(Math.abs(box(current).width-width) < .5, 'Ancho de la tarjeta')
          expect(adjacent.every((card, i) => Math.abs(box(card).width-sizes[i].width) < .5 &&
                  Math.abs(box(card).height-sizes[i].height) < .5), 'Dimensiones de otras tarjetas')
          expect(d.documentElement.scrollWidth <= d.documentElement.clientWidth, 'Desborde con motivo largo')
          const area = box(change)
          expect(area.left >= box(current).left && area.right <= box(current).right, 'Explicación fuera de tarjeta')
          for (const part of parts) {
            const style = w.getComputedStyle(part)
            expect(part.innerText.includes(decimal+' cierre') && box(part).height > 0, 'Texto incompleto')
            expect(style.textOverflow !== 'ellipsis' && style.maxHeight === 'none' &&
                   (!style.webkitLineClamp || style.webkitLineClamp === 'none'), 'Texto limitado')
            for (const rect of part.getClientRects()) {
              expect(rect.left >= area.left-.5 && rect.right <= area.right+.5 &&
                     rect.bottom <= area.bottom+.5, 'Recorte de '+part.className)
            }
            // El texto en línea se mide por fragmento. Solo las cajas de
            // bloque tienen una altura interior para comparar con el contenido.
            if (style.display !== 'inline') {
              expect(part.scrollHeight <= part.clientHeight+1, 'Altura de '+part.className)
            }
          }
          added.forEach(node => node.remove())
          const weights = all('#impacto .criteria .effective').filter(node => box(node).height)
          if (phase === 'skills') expect(weights.length >= 3, 'Pesos efectivos visibles')
          for (const weight of weights) {
            const card = box(weight.closest('.quality'))
            expect(weight.innerText.includes(es ? ',' : '.') && box(weight).left >= card.left-.5 &&
                   box(weight).right <= card.right+.5 && weight.scrollWidth <= weight.clientWidth+1,
                   'Peso efectivo y decimales')
          }
        }
      }
      if (previous) {
        const active = current.querySelector('.current')
        if (js) active.open = false
        w.location.hash = '#'+current.id
        w.dispatchEvent(new w.HashChangeEvent('hashchange'))
        expect(active.open && current.matches(':target'), 'Regreso a la vigente')
        if (js) cited.open = false
        w.location.hash = '#'+anchor
        w.dispatchEvent(new w.HashChangeEvent('hashchange'))
        expect(cited.open && cited.matches(':target'), 'Regreso a la cita')
      }
      // La valoración citada conserva su comparación al cerrar y volver a abrir el detalle.
      const comparison = '#impacto .grade-change, #impacto .net-change'
      const nodes = all(comparison)
      const snapshot = () => JSON.stringify([
        details.innerText, ...all(comparison).map(n => [n.closest('details').id, n.innerText,
                                                        n.querySelector('a')?.hash])
      ])
      const kept = snapshot()
      expect(details.querySelectorAll('.grade-change').length === Number(previous) &&
             details.querySelectorAll('.net-change').length === Number(phase === 'skills'), 'Comparación de la cita')
      const toggle = details.querySelector('summary')
      toggle.click()
      expect(!details.open && !details.hasAttribute('open'), 'Cierre de la valoración')
      if (js) w.dispatchEvent(new w.HashChangeEvent('hashchange'))
      else toggle.click()
      expect(details.open && box(details.querySelector('.rationale')).height > 0, 'Reapertura de la valoración')
      expect(snapshot() === kept, 'Texto y asociación tras reabrir')
      const after = all(comparison)
      expect(after.length === nodes.length && after.every((node, i) => node === nodes[i] &&
             node.closest('details.previous')), 'Comparación duplicada o trasladada')
      if (previous) expect(details.querySelector('.grade-change a').hash === '#'+current.id,
                           'Enlace a la evaluación vigente')
      if (js) {
        const peer = [...document.querySelectorAll('iframe')].find(other => other !== frame &&
          other.dataset.phase === phase && other.width === frame.width && other.sandbox.contains('allow-scripts'))
        const other = peer.contentWindow
        const panels = doc => [...doc.querySelectorAll('#impacto .quality > details')]
        const source = panels(d), target = panels(other.document)
        const ids = list => list.map(panel => panel.id || panel.parentElement.id)
        expect(new Set(ids(source)).size === source.length && ids(source).join() === ids(target).join(),
               'Evaluaciones distintas en ES y EN')
        const before = source.map(p => p.open), reset = target.map(p => p.open)
        source.forEach((p,i) => { p.open = !reset[i] })
        const button = form.querySelector('button')
        expect(other.document.documentElement.lang === button.value, 'Idioma de destino')
        form.dispatchEvent(new w.SubmitEvent('submit', {bubbles:true, cancelable:true, submitter:button}))
        other.dispatchEvent(new other.PageTransitionEvent('pageshow'))
        expect(target.every((p,i) => p.open === source[i].open), 'Detalles al cambiar de idioma')
        source.forEach((p,i) => { p.open = before[i] })
        target.forEach((p,i) => { p.open = reset[i] })
        other.dispatchEvent(new other.PageTransitionEvent('pageshow'))
        expect(target.every((p,i) => p.open === reset[i]), 'Restauración de un solo uso')
        expect(w.location.hash === '#'+anchor && new w.FormData(form, button).get('next') === next,
               'Seguimiento tras traducir')
      }
    } catch (e) { error = String(e) }
    window.dump('""" + MARK + """'+JSON.stringify({id:frame.title, count, error})+'\\n')
  }
})
</script>""")
    path.write_text("\n".join(frames), encoding="utf-8")
    return tests


if __name__ == "__main__":
    with TemporaryDirectory(prefix="la-horda-impacto-") as directory:
        root = Path(directory)
        setup(root)
        path = root / "impacto.html"
        firefox(root, path, build(samples(), path))
