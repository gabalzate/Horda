"""T016 · Prueba local del mapa con Firefox y datos de ensayo.

.venv/bin/python -B -m pruebas.mapa_visual > /tmp/mapa.html
Abrir el archivo local. Los eventos de teclado y puntero son sintéticos.
"""
from html import escape
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from pruebas.arbol_sintetico import build_map
from pruebas.mapa_case import accept_for_p99
from pruebas.portal_case import administrator, check, client, setup


def report():
    from servidor.investigacion.grafo import merge, snapshot

    _, admin = administrator()
    project = build_map(admin)
    graph = snapshot(project.pk)
    _, accepted = accept_for_p99(graph)
    merged = merge(project.pk, duplicate="P90", target="P98", actor_id="equipo", reason="Muestra de dos rutas")
    cases = [
        ("P1", "ramas", graph.cut, ""), ("P15", "ramas", graph.cut, ""),
        ("P98", "proyecto", graph.cut, ""), ("P98", "ramas", graph.cut, ""),
        ("P98", "preguntas", graph.cut, ""), ("P100", "detalle", graph.cut, ""),
        ("P98", "ramas", accepted.sequence, "help"), ("P98", "ramas", merged.sequence, ""),
    ]
    print("""<!doctype html><html lang="es"><meta charset="utf-8">
<title>La Horda · Prueba del mapa</title>
<style>body{background:#090b0c;color:#f4f7f6;font:16px system-ui}
iframe{border:none}output{display:block;color:#73f5c5;white-space:pre-wrap}</style>
<h1>La Horda · Mapa de dependencias</h1>
<output>Comprobando el mapa…</output>""")
    for locale in ("es", "en"):
        for question, level, cut, state in cases:
            query = dict(vista="mapa", pregunta=question, corte=cut, zoom=level, estado=state)
            response = client().get(f"/p/{project.pk}/", query, HTTP_ACCEPT_LANGUAGE=locale)
            check.assertEqual(response.status_code, 200)
            page = re.sub(r'(<input [^>]*name="csrfmiddlewaretoken" value=")[^"]*', r'\1',
                          response.content.decode())
            page = page.replace("<head>", """<head><meta http-equiv="Content-Security-Policy"
                content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; form-action 'none'">""")
            for width, height in ((390, 844), (1366, 768)):
                label = f"{question} · {level} · #{cut} · {locale} · {width} px"
                print(f'<h2>{label}</h2><iframe title="{label}" width="{width}" height="{height}" '
                      f'srcdoc="{escape(page)}"></iframe>')
    print("""
<script>
addEventListener('load', () => {
  const frames = document.querySelectorAll('iframe')
  const errors = []
  let steps = 0, controls = 0, moves = 0, drags = 0
  for (const frame of frames) {
    const doc = frame.contentDocument
    const win = frame.contentWindow
    const problem = text => errors.push(frame.title + ' · ' + text)
    const map = doc.querySelector('.map')
    const route = doc.querySelector('.map-route')
    const center = map.querySelector('[data-group=focus] .node')
    const nodes = [...map.querySelectorAll('.node')]
    const original = route.innerText
    if (!map.classList.contains('interactive')) {
      problem('Sin controles de mapa')
      continue
    }
    if (win.performance.getEntriesByType('resource').length) problem('Descarga externa')
    const panel = doc.querySelector('.map-paths')
    if (panel) {
      panel.querySelector('summary').click()
      if (!panel.open) problem('No abre las rutas')
      for (const link of panel.querySelectorAll('a')) {
        const params = new URLSearchParams(link.search)
        if (!frame.title.includes('#' + params.get('corte') + ' ·') ||
            !link.textContent.endsWith(params.get('pregunta'))) problem('Ruta fuera del corte')
      }
    }
    if (doc.documentElement.scrollWidth > win.innerWidth) problem('Desborde horizontal de página')
    for (const el of doc.querySelectorAll('#mapa a, #mapa summary, #mapa button, .map')) {
      el.focus({preventScroll:true})
      if (doc.activeElement !== el || el.getBoundingClientRect().height < 44) problem('Foco o altura · ' + el.innerText)
      controls++
    }
    if (panel) panel.querySelector('summary').click()
    const legend = [...doc.querySelectorAll('.map-key span')].map(el => win.getComputedStyle(el, '::before').content)
    if (new Set(legend).size !== 3) problem('Símbolos indistinguibles')
    if (center.dataset.key === 'P15') {
      for (const state of ['provisional', 'review', 'confirmed']) {
        if (!map.querySelector('.flag.' + state + ' b')) problem('Falta estado · ' + state)
      }
    }
    map.focus()
    const press = key => {
      const event = new win.KeyboardEvent('keydown', {key, bubbles:true, cancelable:true})
      doc.activeElement.dispatchEvent(event)
      if (!event.defaultPrevented) problem('Tecla sin gestionar · ' + key)
    }
    const originalWidth = center.getBoundingClientRect().width
    function checkScale(percent) {
      steps++
      const rect = center.getBoundingClientRect()
      if (Math.abs(rect.width / originalWidth * 100 - percent) > 1 ||
          doc.querySelector('.map-controls output').textContent !== percent + ' %') problem('Escala ' + percent)
      const paths = map.querySelectorAll('svg path')
      if (paths.length !== nodes.length - 1) problem('Faltan conexiones')
      for (const [i, node] of nodes.entries()) {
        const a = node.getBoundingClientRect()
        for (const other of nodes.slice(i + 1)) {
          const b = other.getBoundingClientRect()
          if (a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom)
            problem('Tarjetas superpuestas')
        }
        if (node === center) continue
        const left = a.left < rect.left
        const joined = [...paths].some(path => {
          if (!path.classList.contains('edge-' + node.dataset.edge)) return false
          const tips = {branch:0, waiting:1, available:2}[node.dataset.edge]
          if ((path.getAttribute('d').match(/m/g) || []).length !== tips) return false
          // La caja del trazo incluye el margen de la punta. Medir la
          // curva en el viewBox y contrastar su escala con el plano.
          const box = path.getBBox()
          const svg = path.ownerSVGElement
          const area = svg.getBoundingClientRect()
          const view = svg.viewBox.baseVal
          const x = box.x + area.left
          const y = box.y + area.top
          return Math.abs(view.width - area.width) < 1 && Math.abs(view.height - area.height) < 1 &&
            Math.abs(x - (left ? a.right : rect.right)) < 2 &&
            Math.abs(x + box.width - (left ? rect.left : a.left)) < 2 &&
            y + box.height >= a.top && y <= a.bottom
        })
        if (!joined) problem('Conexión desplazada · ' + node.dataset.key + ' · ' + percent)
      }
      if (route.innerText !== original || doc.activeElement !== map) problem('Cambio de ruta o foco')
    }
    checkScale(100)
    for (const percent of [125, 150, 175, 200]) { press('+'); checkScale(percent) }
    for (const [prop, key, back] of [['scrollLeft','ArrowRight','ArrowLeft'],['scrollTop','ArrowDown','ArrowUp']]) {
      map[prop] = 0
      press(key)
      if (!map[prop]) problem('No se desplaza · ' + key)
      press(back)
      if (map[prop]) problem('No vuelve · ' + back)
      moves += 2
    }
    // Un evento creado en el documento no registra un ratón físico.
    // Simular solo la captura, dejando al navegador desplazar el plano.
    let captured
    map.setPointerCapture = id => { captured = id }
    map.hasPointerCapture = id => captured === id
    const pointer = (type, x, y, buttons) => map.dispatchEvent(new win.PointerEvent('pointer' + type,
      {pointerType:'mouse', pointerId:1, button:0, buttons, bubbles:true, clientX:x, clientY:y}))
    pointer('down', 200, 200, 1)
    pointer('move', 198, 198, 1)
    if (captured || map.scrollLeft || map.scrollTop) problem('Confunde clic y arrastre')
    pointer('move', 140, 160, 1)
    if (captured !== 1 || map.scrollLeft !== 60 || map.scrollTop !== 40) problem('Arrastre incompleto')
    pointer('up', 140, 160, 0)
    if (map.classList.contains('panning')) problem('No termina el arrastre')
    delete map.setPointerCapture
    delete map.hasPointerCapture
    drags++
    press('Home')
    checkScale(100)
    for (const percent of [80, 65]) { press('-'); checkScale(percent) }
    doc.querySelector('button[data-step="1"]').click()
    checkScale(80)
    doc.querySelector('button[data-step="0"]').click()
    checkScale(100)
    const neighbor = nodes.find(n => n !== center)
    neighbor.focus()
    press('+')
    const bounds = map.getBoundingClientRect()
    const card = neighbor.getBoundingClientRect()
    if (doc.activeElement !== neighbor || card.right < bounds.left || card.left > bounds.right ||
        card.bottom < bounds.top || card.top > bounds.bottom) problem('Se pierde la tarjeta con foco')
    press('0')
    checkScale(100)
    const frameBox = map.getBoundingClientRect()
    const rect = center.getBoundingClientRect()
    if (rect.right < frameBox.left || rect.left > frameBox.right ||
        rect.bottom < frameBox.top || rect.top > frameBox.bottom) problem('Foco fuera del mapa')
    doc.getElementById('mapa').scrollIntoView()
  }
  window.scrollTo(0,0)
  document.querySelector('output').textContent = [
    frames.length + ' mapas · ' + steps + ' escalas · ' + moves + ' desplazamientos · ' +
    drags + ' arrastres simulados · ' + controls + ' controles · ' + errors.length + ' incidencias', ...errors].join('\\n')
})
</script></html>""")


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        setup(Path(directory))
        report()
