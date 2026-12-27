"""T042 · Fragmentos de Red en Firefox local, sin servidor ni conexiones externas.

.venv/bin/python -B -W error -m pruebas.red_visual
"""

from html import escape
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urljoin, urlsplit

from django.test.html import parse_html

from pruebas.comunidades_case import (
    LONG_ALIAS, add_homonyms, agent_link, connect_groups, exchange_sample, network_project, network_sample,
    preview_member, visit_network,
)
from pruebas.formularios_visual import MARK, POLICY, WIDTHS, firefox, public_page
from pruebas.idioma_case import elements, language_destination
from pruebas.paginacion_case import href, one, query
from pruebas.portal_case import check, client, setup, submit
from pruebas.recorrido_case import public_rooms


def pages(project, admin):
    from pruebas.arbol_sintetico import build
    from pruebas.red_sintetica import populate
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.red import agent_mark

    _, cut = network_sample(project)
    rows = timeline(project.pk, event_id=project.root_id)
    start = rows.get(kind="round.reveal").sequence
    objection = rows.get(kind="channel.objection")
    connected = connect_groups(project)
    own, last = add_homonyms(project)
    path = f"/p/{project.pk}/"
    for lang, other in (("es", "en"), ("en", "es")):
        guest = client()
        overview = visit_network(guest, path, lang=lang, vista="red", pregunta="P23", alcance="proyecto",
                                 corte=cut, desde=start, buscar="P")
        cards = list(elements(overview, "a", **{"class": "community"}))
        url = f"{path}?vista=red&pregunta=P23&alcance=proyecto&corte={last['sequence']}&desde={start}&buscar=P"
        combined = visit_network(guest, path, url, lang)
        routes = [("Mapa", url + "#grupos-red")]
        routes.append(("Puente", href(one(combined, "a", **{"class": "exchange-link"}))))
        for identity, sequence in (("Vega", connected), ("vega-3", own["sequence"])):
            key = agent_mark(identity)["key"]
            node, _ = preview_member(combined, key)
            group = visit_network(guest, path, href(node), lang)
            link = agent_link(group, "vertex", key)
            profile = visit_network(guest, path, href(link), lang)
            item = one(profile, id=f"actividad-{sequence}")
            post, = [href(a) for a in elements(item, "a") if href(a).endswith(f"#publicacion-{sequence}")]
            routes.extend((identity + "-homónimo", address) for address in (href(link), post))
        for name, question, prefix in (("Vega", "P17", "comentario"), ("Sol", "P1", "publicacion")):
            card, = [href(a) for a in cards if name in a]
            group = visit_network(guest, path, card, lang)
            activity = one(group, "ol", **{"class": "activity"})
            original = next(href(a) for a in elements(activity, "a")
                            if f"#{prefix}-" in href(a) and query(href(a)).get("pregunta") == [question])
            vertex = href(one(group, "a", **{"class": "vertex", "aria-label": name}))
            routes.extend((name, url) for url in (card, vertex, original))

        # En el presente coinciden los scripts de Red y del canal al traducir una cita.
        live = visit_network(guest, path, lang=lang, vista="red", pregunta="P1")
        reply = one(live, id=f"publicacion-{objection.sequence}")
        speaker = href(one(reply, "a", **{"class": "speaker"}))
        profile = visit_network(guest, path, speaker, lang)
        step = one(profile, id=f"actividad-{objection.sequence}")
        quote = one(step, "a", href=f'#publicacion-{objection.data["target_sequence"]}')
        routes.append(("Río", urljoin(speaker, href(quote))))
        for name, url in routes:
            browser = client()
            response = browser.get(urljoin(path, url), HTTP_ACCEPT_LANGUAGE=lang)
            html = response.content.decode()
            doc = parse_html(html)
            anchor = urlsplit(url).fragment
            one(doc, id=anchor)
            # El mismo destino que construye FormData se comprueba con el selector de Django.
            destination = language_destination(doc) + "#" + anchor
            changed = submit(browser, "/idioma/", dict(language=other, next=destination))
            check.assertEqual((changed.status_code, changed.url), (302, destination))
            translated = visit_network(browser, path, changed.url, other)
            check.assertEqual(query(language_destination(translated)), query(url))
            html = re.sub(r'<input [^>]*name="csrfmiddlewaretoken"[^>]*>', "", html)
            yield lang, name, anchor, destination, html.replace("<head>", "<head>" + POLICY, 1)

    room = public_rooms()[0]
    review = timeline(room.pk).get(kind="trial.review").sequence
    for lang in ("es", "en"):
        for cut, since in ((5, None), (review, None), (review, review)):
            params = dict(vista="red", pregunta="P1", corte=cut)
            if since:
                params["desde"] = since
            response = client().get(f"/p/{room.pk}/", params, HTTP_ACCEPT_LANGUAGE=lang)
            html = public_page(response, lang)
            anchor = f"actividad-{cut}"
            destination = language_destination(parse_html(html)) + "#" + anchor
            yield lang, "P1-periodo" if since else "P1", anchor, destination, html

    # La página 84 tiene solo tres tarjetas, una de ellas sin vínculos.
    large = build(admin, 500)
    data = populate(large)
    response = client().get(f"/p/{large.pk}/", dict(vista="red", alcance="proyecto", pregunta="P23", buscar="P",
                                                    corte=data["cut"], desde=data["since"], paggrupos=84))
    html = public_page(response, "es")
    yield "es", "Extenso", "grupos-red", language_destination(parse_html(html)) + "#grupos-red", html


def exchange_pages():
    """Mapa sin ampliar y salto a la primera objeción, en la segunda página del vínculo."""
    project, _ = network_project()
    params, _, first, _, review = exchange_sample(project, long_name=True)
    path = f"/p/{project.pk}/"
    with patch("servidor.investigacion.red._GROUP_PAGE", 1), patch("servidor.investigacion.red._ACTIVITY_PAGE", 1):
        for lang in ("es", "en"):
            guest = client()
            response = guest.get(path, dict(params, corte=review, paggrupos=2, pagaportes=3), HTTP_ACCEPT_LANGUAGE=lang)
            html = public_page(response, lang)
            doc = parse_html(html)
            line = one(doc, "a", **{"class": "bridge-link"})
            first_link = one(doc, "a", id=href(line)[1:])
            check.assertIn(LONG_ALIAS, first_link)
            yield lang, "Intercambios", "grupos-red", language_destination(doc) + "#grupos-red", html
            url = href(first_link)
            check.assertEqual(query(url)["pagaportes"], ["2"])
            detail = public_page(guest.get(urljoin(path, url), HTTP_ACCEPT_LANGUAGE=lang), lang)
            anchor = f"actividad-{first}"
            doc = parse_html(detail)
            check.assertIn(LONG_ALIAS, one(doc, id=anchor, tabindex="-1"))
            yield lang, "Detalle", anchor, language_destination(doc) + "#" + anchor, detail


def run(root, project, admin):
    # Con las tres lecturas de P1, cargar las dos lenguas en un solo
    # documento puede agotar el tiempo de la captura después de medir.
    samples = list(pages(project, admin))
    check.assertEqual(len(samples), 2 * 16 + 1)
    for lang in ("es", "en"):
        folder = root / lang
        folder.mkdir()
        batch = [sample for sample in samples if sample[0] == lang]
        check.assertEqual(len(batch), 17 if lang == "es" else 16)
        render_batch(folder, batch)
    folder = root / "intercambios"
    folder.mkdir()
    render_batch(folder, list(exchange_pages()))


def render_batch(root, batch):
    output = ["<!doctype html><meta charset=utf-8>", POLICY]
    tests = {}
    for lang, name, anchor, destination, html in batch:
        for width in WIDTHS:
            for enabled in (True, False):
                uid = f"{lang}/{name}/{anchor}/{width}/{enabled}"
                tests[uid] = dict(js=enabled)
                flags = "" if enabled else 'sandbox="allow-same-origin"'
                output.append(f'<iframe {flags} id="{uid}" width="{width}" height="844" data-lang="{lang}" '
                              f'data-next="{escape(destination)}" srcdoc="{escape(html)}"></iframe>')
    output.append("""<script>
addEventListener('load', () => {
  for (const frame of document.querySelectorAll('iframe')) {
    const d = frame.contentDocument, w = frame.contentWindow
    let count = 0, error
    function expect(test, message) {
      count++
      if (!test) throw new Error(message)
    }
    try {
      const [base, target] = frame.dataset.next.split('#')
      const form = d.querySelector('form.language'), button = form.querySelector('button')
      const enabled = !frame.hasAttribute('sandbox')
      expect(d.documentElement.lang === frame.dataset.lang && w.innerWidth === Number(frame.width), 'Idioma o ancho')
      expect(form.elements.next.value === base && d.querySelector('#share').value.endsWith(base), 'Posición')
      const exchanges = [...d.querySelectorAll('#vinculos-grupos, .exchange-link[id]')].map(a => a.id)
      for (const id of [target, 'cronologia', d.querySelector('.activity li').id, ...exchanges, 'contenido', 'ausente']) {
        w.location.hash = '#' + id
        const valid = id !== 'contenido' && id !== 'ausente'
        if (valid) {
          const element = d.getElementById(id)
          expect(element.matches(':target') && element.checkVisibility(), 'Destino oculto ' + id)
        }
        const data = new w.FormData(form, button)
        expect(data.get('next') === base + (enabled && valid ? '#' + id : ''), 'Regreso ' + id)
        expect(data.get('language') === button.value && form.elements.next.value === base, 'Selector')
      }
      for (const scale of [100, 200]) {
        d.documentElement.style.fontSize = scale + '%'
        expect(d.documentElement.scrollWidth <= d.documentElement.clientWidth, 'Desborde al ' + scale + '%')
        if (frame.id.includes('/Detalle/') || frame.id.includes('/Puente/')) {
          w.location.hash = '#' + target
          const entry = d.getElementById(target)
          entry.focus()
          expect(d.activeElement === entry && entry.matches(':target') &&
                 entry.getAttribute('tabindex') === '-1', 'Foco del detalle ' + target)
          if (frame.id.includes('/Detalle/')) {
            expect(entry.textContent.includes('Cordillera'.repeat(10)) &&
                   new URLSearchParams(base.split('?')[1]).get('pagaportes') === '2', 'Autor y página del detalle')
          }
        }
        if (frame.id.includes('/P1')) {
          const item = d.getElementById(target), es = frame.dataset.lang === 'es'
          const earlier = frame.id.includes('P1-periodo')
          const rows = [...item.children].filter(node => !node.matches('.instant'))
          rows.forEach((row, i) => {
            expect(row.offsetHeight && (!i || row.getBoundingClientRect().top >=
                   rows[i-1].getBoundingClientRect().bottom - 1), 'Orden de lectura ' + row.className)
          })
          if (item.matches('.event-ampliar')) {
            const labels = [...item.querySelectorAll('.statement-label')].map(p => p.textContent)
            expect(labels.join('|') === (es ? 'Propuesta de Lira|Sugerencia de Vega' :
                    'Lira’s proposal|Vega’s suggestion'), 'Autoría del movimiento 5')
            expect(item.querySelector('.statement-label + .event-body + .evidence')
                   ?.textContent.includes('Boletín mensual'), 'Evidencia de Vega')
            expect(!d.querySelector('.event-review'), 'Dictamen anticipado')
          } else {
            const summary = item.querySelector('.verdict-summary')
            expect(rows[1] === summary && summary.querySelectorAll('p').length === 2, 'Resumen inicial')
            expect(summary.textContent.includes(es ? 'Confirmar la tarifa vigente' : 'Confirm the current rate'),
                   'Tarifa pendiente')
            const cited = item.querySelectorAll('.reply')[1]
            expect(cited.previousElementSibling.textContent.includes('Río') &&
                   cited.textContent.includes('2029') === !earlier, 'Cita y periodo')
            const amounts = [...item.querySelectorAll('.amount')]
            expect(amounts.map(el => el.textContent).join('|') === (earlier ? '12 EUR/h|12 EUR/h' :
                   '12 EUR/h|12 EUR/h|12 EUR|6 EUR/h|12 EUR/h'), 'Importes del dictamen')
            for (const amount of amounts) {
              const range = d.createRange()
              range.selectNodeContents(amount)
              expect(range.getClientRects().length === 1 && amount.scrollWidth <= amount.clientWidth,
                     'Importe dividido ' + amount.textContent)
            }
          }
          const originals = item.querySelectorAll('a[href^="#"]')
          expect(originals.length === (item.matches('.event-ampliar') ? 2 : 3), 'Enlaces a originales')
          for (const link of originals) {
            link.focus()
            expect(d.activeElement === link && d.getElementById(link.hash.slice(1)), 'Acceso ' + link.hash)
          }
          continue
        }
        const plot = d.getElementById('plano-grupos')
        const jump = d.querySelector(plot ? '#red a[href="#lista-grupos"]' : '#red a[href="#cronologia"]')
        expect(jump.offsetHeight >= 44 && jump.offsetWidth >= 44, 'Acceso a la lista o la cronología')
        if (plot) {
          const nodes = [...plot.querySelectorAll('.group-node')]
          const agents = () => [...plot.querySelectorAll('.group-agent')]
          const cards = [...d.querySelectorAll('.community')]
          const slider = d.querySelector('#escala-grupos')
          // Emparejar por el destino del puente. El título también identifica
          // la secuencia de cada intercambio, pero no su etiqueta de idioma.
          const norm = text => text.replace(/\\s+/g, ' ').trim()
          const bridges = [...plot.querySelectorAll('.bridge-link')]
          const pairs = new Set(d.querySelectorAll('.group-connections > ul > li'))
          expect(bridges.length === pairs.size, 'Un puente por par de grupos')
          if (!bridges.length) expect(!d.querySelector('.group-connections'), 'Muestra sin puentes')
          for (const path of bridges) {
            const first = d.getElementById(path.getAttribute('href').slice(1))
            const pair = first.closest('li')
            expect(pairs.delete(pair) && first === pair.querySelector('.exchange-link'), 'Destino único del par')
            const parts = [norm(pair.querySelector('strong').textContent)]
            for (const link of pair.querySelectorAll('.exchange-link')) {
              const copy = link.cloneNode(true)
              const small = copy.querySelector('small')
              const sequence = small.textContent.split(' · ')[0]
              small.remove()
              parts.push(norm(copy.textContent)+' '+sequence)
            }
            expect(norm(path.querySelector('.group-bridge title').textContent) === parts.join(' · '),
                   'Título y desglose de los intercambios del mismo par')
          }
          if (frame.id.includes('/Extenso/')) {
            expect(nodes.length === 501 && cards.length === 3 && nodes.slice(-3).every((node, i) =>
              node.getAttribute('href') === cards[i].getAttribute('href')), 'Página 84 del listado')
            expect(slider.checkVisibility() === enabled, 'Escala de la red extensa')
            if (enabled) {
              const viewport = plot.parentElement
              slider.value = slider.min
              slider.dispatchEvent(new w.Event('input'))
              expect(viewport.scrollWidth === viewport.clientWidth && viewport.scrollHeight === viewport.clientHeight,
                     'Vista completa de los 501 grupos')
              slider.value = 200
              slider.dispatchEvent(new w.Event('input'))
              const profiles = agents()
              expect(profiles.length === 1503 && profiles.every(a => a.checkVisibility()), 'Tres perfiles por grupo')
              for (const a of profiles.slice(-3)) {
                const params = new URLSearchParams(a.getAttribute('href').split('#')[0])
                expect(params.get('paggrupos') === '84' && params.get('agente').length === 24 &&
                       a.parentNode.querySelector('.isolated'), 'Perfil aislado en la página 84')
              }
              d.querySelector('.group-scale button').click()
              expect(!profiles.some(a => a.checkVisibility()), 'Vista general sin perfiles duplicados')
            }
            continue
          }
          const connection = d.querySelector('.group-connections')
          const line = plot.querySelector('.bridge-link')
          const title = line.querySelector('title')
          const caption = d.querySelector('.bridge-caption')
          const links = [...connection.querySelectorAll('.exchange-link')]
          const long = frame.id.includes('/Intercambios/')
          expect(connection.open && slider.value === '100' && links.length === (long ? 3 : 1),
                 'Lista de intercambios antes de ampliar')
          const skip = d.querySelector('a[href="#vinculos-grupos"]')
          const summary = connection.querySelector('summary')
          summary.focus()
          expect(skip.offsetHeight >= 44 && skip.hash === '#' + summary.id && d.activeElement === summary,
                 'Acceso a los vínculos sin recorrer los nodos')
          expect(d.getElementById(line.getAttribute('aria-labelledby')) === title &&
                 line.getAttribute('href') === '#' + links[0].id, 'Nombre y destino de la línea')
          line.focus()
          // Firefox sin ventana activa mueve activeElement sin emitir eventos de foco.
          if (!d.hasFocus()) line.dispatchEvent(new w.FocusEvent('focusin', {bubbles:true}))
          expect(d.activeElement === line && caption.textContent === (enabled ? title.textContent : ''),
                 'Texto al enfocar la línea')
          expect(d.documentElement.scrollWidth <= d.documentElement.clientWidth, 'Desborde del título de la línea')
          const list = connection.querySelector('ul')
          expect(list.scrollWidth <= list.clientWidth, 'Desborde dentro de la lista')
          if (!d.hasFocus()) line.dispatchEvent(new w.FocusEvent('focusout', {bubbles:true}))
          for (const link of connection.querySelectorAll('a')) {
            link.focus()
            expect(d.activeElement === link && link.checkVisibility() && link.offsetHeight >= 44 &&
                   link.scrollWidth <= link.clientWidth && !caption.textContent, 'Foco o tamaño ' + link.hash)
            const box = link.getBoundingClientRect(), panel = list.getBoundingClientRect()
            expect(box.left >= panel.left && box.right <= panel.right + 1 &&
                   box.bottom > panel.top && box.top < panel.bottom, 'Enlace fuera de la lista ' + link.hash)
            expect(d.getElementById(link.getAttribute('aria-describedby'))?.checkVisibility(),
                   'Contexto del intercambio ' + link.hash)
          }
          if (long) {
            const sequences = links.map(a => a.querySelector('small').textContent.split(' · ')[0])
            expect(new Set(sequences).size === 3 && links.every((a, i) => a.hash === '#actividad-' + sequences[i].slice(1)
                   && a.textContent.includes('Cordillera'.repeat(10)) && title.textContent.includes(sequences[i])),
                   'Acciones, alias completo y destinos distintos')
            continue
          }
          expect(nodes.length === 3 && nodes.every((node, i) =>
            node.getAttribute('href') === cards[i].getAttribute('href') &&
            node.getBoundingClientRect().height >= 44), 'Destinos y tamaños del mapa')
          const bridge = plot.querySelector('.group-bridge')
          expect(bridge?.getTotalLength() > 0 && plot.querySelectorAll('.group-bridge').length === 1 &&
                 plot.querySelector('.isolated'), 'Vínculo entre grupos o agentes aislados')
          expect(slider.checkVisibility() === enabled, 'Escala sin JS')
          expect(agents().every(a => !a.checkVisibility()), 'Perfiles antes de ampliar')
          expect(cards.every(card => card.checkVisibility()) && d.getElementById('lista-grupos'), 'Listado')
          const pair = connection.querySelector('.exchange-link')
          const original = connection.querySelector('.exchange-original')
          const action = frame.dataset.lang === 'es' ? 'objetó el aporte de Sol' : 'objected to Sol'
          expect(pair.offsetHeight >= 44 && pair.hash === '#seleccion-red' &&
                 pair.textContent.includes(action) && bridge.textContent.includes(action), 'Vínculo entre agentes')
          expect(original.offsetHeight >= 44 && original.hash.startsWith('#publicacion-') &&
                 original.textContent.includes(frame.dataset.lang === 'es' ? 'Original en español' : 'Spanish original'),
                 'Idioma y destino del aporte')
          if (enabled) {
            const normal = plot.getBoundingClientRect().width
            const outline = bridge.outerHTML, exchanges = connection.innerHTML
            const endpoints = new URLSearchParams(pair.getAttribute('href').split('#')[0]).get('vinculo').split('-')
            function checkExchanges() {
              const paths = plot.querySelectorAll('.group-bridge')
              expect(paths.length === 1 && paths[0].outerHTML === outline &&
                     d.querySelector('.group-connections').innerHTML === exchanges, 'Intercambios al cambiar de escala')
            }
            for (const value of [135, 199, 200, 300, 100, 200]) {
              slider.value = value
              slider.dispatchEvent(new w.Event('input'))
              checkExchanges()
              expect(Math.abs(plot.getBoundingClientRect().width - normal * value / 100) < 1 &&
                     d.documentElement.scrollWidth <= d.documentElement.clientWidth &&
                     d.querySelector('.group-scale output').textContent === value + ' %', 'Escala ' + value)
              expect(agents().every(a => a.checkVisibility() === (value >= 200)), 'Detalle al ' + value + '%')
              if (value < 200) continue
              const labels = agents().map(a => a.getAttribute('aria-label'))
              expect(labels.length === 8 && new Set(labels).size === 8 &&
                     labels.filter(label => /^Vega · [0-9a-f]{6}$/.test(label)).length === 2, 'Homónimos')
              const connected = new Set()
              for (const a of agents()) {
                const box = a.querySelector('rect').getBoundingClientRect()
                const params = new URLSearchParams(a.getAttribute('href').split('#')[0])
                const agent = params.get('agente')
                params.delete('agente')
                if (endpoints.includes(agent)) {
                  expect(!a.parentNode.querySelector('.isolated') &&
                         pair.textContent.includes(a.getAttribute('aria-label')), 'Identidad del intercambio')
                  connected.add(agent)
                }
                expect(box.width >= 44 && box.height >= 44 &&
                       [...a.querySelectorAll('text')].every(t => t.getBBox().width <= 46), 'Perfil legible')
                expect(agent?.length === 24 && a.getAttribute('href').endsWith('#seleccion-red') &&
                       a.parentNode.querySelector('.group-node').getAttribute('href') === '?' + params + '#red',
                       'Posición del perfil en el grupo')
              }
              expect(connected.size === 2, 'Ambos extremos del vínculo')
            }
            d.querySelector('.group-scale button').click()
            checkExchanges()
            expect(Math.abs(plot.getBoundingClientRect().width - normal) < 1 && plot.parentElement.scrollLeft === 0 &&
                   plot.parentElement.scrollTop === 0 && d.querySelector('.group-scale output').textContent === '100 %' &&
                   agents().every(a => !a.checkVisibility()), 'Centrar')
            expect(nodes.every((a, i) => a.getAttribute('href') === cards[i].getAttribute('href')),
                   'Destinos después de ampliar')
          } else {
            expect(d.querySelector('.group-scale').hidden, 'Control de escala sin JS')
          }
        }
      }
    } catch (e) { error = String(e) }
    window.dump('""" + MARK + """' + JSON.stringify({id:frame.id, count, error}) + '\\n')
  }
})
</script>""")
    path = root / "red.html"
    path.write_text("\n".join(output), encoding="utf-8")
    check.assertEqual(len(tests), len(batch) * len(WIDTHS) * 2)
    firefox(root, path, tests)


if __name__ == "__main__":
    with TemporaryDirectory(prefix="la-horda-red-") as directory:
        root = Path(directory)
        setup(root)
        project, admin = network_project()
        run(root, project, admin)
