"""B09 · Respuestas Django sin servidor. Abrir el informe en Firefox.

.venv/bin/python -B -m pruebas.ronda_visual > /tmp/ronda.html
.venv/bin/python -B -m pruebas.ronda_visual --firefox --lote 1/3
.venv/bin/python -B -m pruebas.ronda_visual --firefox --vista "Par "
"""

from argparse import ArgumentParser
from contextlib import redirect_stdout
from html import escape
from itertools import permutations
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from pruebas import lotes_visuales as batches
from pruebas.portal_case import check, client, setup
from pruebas.round_case import (CONVERGENCE_LABELS, convergence_example, long_dissent, sample_admin,
                                three_proposals, unsupported_grades)
from pruebas.structure_case import split_example


def samples():
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.estructura import decide
    from servidor.investigacion.rondas import discuss, propose, reveal

    admin = sample_admin()
    demo = activate(user=admin, question="¿Cuánto cuesta usar la sala?")
    split = split_example(demo)
    first, second = split.data["selected"], split.data["alternatives"][0]
    project = activate(user=admin, question="¿Cómo calcular la tarifa de una sala?")
    args = project.pk, project.root_id

    def read(label, expected, case=project, *, count=3, grade="sin_evaluar", **params):
        for lang in ("es", "en"):
            response = client().get(f"/p/{case.pk}/", params, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, lang))
            page = re.sub(r'(<input [^>]*name="csrfmiddlewaretoken" value=")[^"]*', r'\1', response.content.decode())
            page = page.replace("<head>", """<head><meta http-equiv="Content-Security-Policy"
                content="default-src 'none'; style-src 'unsafe-inline'; form-action 'none'">""", 1)
            yield label, lang, expected, count, grade, page, params.get("corte", "")

    yield from read("Dos", f"{first},{second}", demo, count=2)
    yield from read("Dos invertidas", f"{second},{first}", demo, count=2, primera=second, segunda=first, vista="red")
    activities = activate(user=admin, question="¿Qué turnos de la sala se pueden comparar?")
    for index, actor in enumerate(("Brisa", "Ciro")):
        propose(activities.pk, activities.root_id, actor_id=actor, proposal=dict(
            general_objective="Comparar el uso de la sala", specific_objectives=["Contrastar horarios"],
            sources=[], assumptions=[], schema_version=2, activities=[
                dict(objective_index=0, text="Contar asistentes", criterion="Dos turnos por día"),
                dict(objective_index=0, text="Registrar horas de entrada y salida",
                     criterion="Comprobar el registro contra el boletín de la sala")][:index + 1]))
    opening = reveal(activities.pk, activities.root_id, actor_id="equipo", reason="Contrastar actividades")
    left, right = opening.data["sequences"]
    yield from read("Actividades", f"{left},{right}", activities, count=2, vista="red", primera=left, segunda=right)
    yield from read("Par incompleto", f"{first},{second}", demo, count=2, primera=second, vista="red")
    a, b, c = [r.sequence for r in three_proposals(project)]
    reveal(*args, actor_id="equipo", reason="Tres perspectivas disponibles")
    discuss(*args, actor_id="Vega", target=b, action="ampliar", comment="Incluir el periodo", evidence="Boletín mensual")
    discuss(*args, actor_id="Iris", target=a, action="refutar", comment="La duración varía", evidence="Anexo de horarios")
    correction = discuss(*args, actor_id="Lira", target=c, action="corregir", language="es",
                         comment="Descontar las pausas", evidence="Registro")
    for n in (a, b, c):
        yield from read(f"Reserva {n}", "", corte=n, vista="red", primera=a, segunda=c)
    for left, right in permutations((a, b, c), 2):
        yield from read(f"Par {left} y {right}", f"{left},{right}", vista="red", primera=left, segunda=right)
    yield from read("Par repetido", f"{a},{b}", vista="red", primera=c, segunda=c)
    with editing(project.pk) as locked:
        append(locked, project.root_id, kind="trial.correction", actor_id="Iris", reason="Excluir las pausas",
               data=dict(comment=correction.sequence, language="es"))
    yield from read("Corrección fuera del par", f"{a},{b}", vista="red", primera=a, segunda=b)
    decide(*args, actor_id="equipo", selected=b, scope="Sala de ensayo", closure_criteria=["Fechar la tarifa"],
           reason="La comparación puede verificarse por separado.", dissent=["Falta la duración del turno"],
           assessment=dict(bounded=True, independent_check=True, little_gain=True))
    yield from read("Decisión sobre otra propuesta", f"{c},{a}", vista="red", primera=c, segunda=a)

    long = activate(user=admin, question="¿Qué periodo cubre la tarifa?")
    args = long.pk, long.root_id
    numbers = []
    for i in range(3):
        row = propose(*args, actor_id="R" * (128 if i == 0 else i),
                      proposal=dict(general_objective="X" * 480, specific_objectives=["Objetivo"] * (i + 1),
                                    assumptions=[], sources=["F" * 2000]))
        numbers.append(row.sequence)
    first, second, third = numbers
    reveal(*args, actor_id="equipo", reason="Prueba de lectura")
    yield from read("Texto largo", f"{first},{second}", long)
    discuss(*args, actor_id="Vega", target=first, action="refutar", comment="Falta la unidad de cobro. " * 30,
            evidence="Anexo " + "E" * 600)
    decide(*args, actor_id="equipo", selected=third, scope="Sala de ensayo",
           closure_criteria=["C" * 600, "Verificar la fecha de la tarifa."], dissent=long_dissent(),
           reason="Hay que comprobar el periodo aplicable. " * 25,
           assessment=dict(bounded=True, independent_check=True, little_gain=True))
    for left, right in ((first, third), (third, first)):
        yield from read(f"Disensos largos {left} y {right}", f"{left},{right}", long,
                        vista="red", primera=left, segunda=right)

    from pruebas.objeciones_case import example
    combined, ids = example()
    left, right = ids["pair"]
    for label, cut in (("En evaluación", ids["evaluating"]), ("Síntesis", ids["published"])):
        yield from read(label, f"{left},{right}", combined, corte=cut, primera=left, segunda=right, vista="red")
    decision = decide(combined.pk, combined.root_id, actor_id="equipo", selected=right,
                      scope="Sala de ensayo", closure_criteria=["Comprobar el calendario y la duración."],
                      reason="Cada proveedor tiene un calendario propio.", dissent=["Falta comparar los días festivos."],
                      assessment=dict(bounded=True, independent_check=True, little_gain=True))
    yield from read("Integración", f"{left},{ids['proposal']}", combined, corte=decision.sequence,
                    primera=left, segunda=ids["proposal"], vista="red")

    # El expediente ficticio de T038/T039 conserva el corte confirmado y
    # después cambia la declaración de independencia. Ninguna firma se simula aquí.
    from pruebas.cierre_case import exercise
    with redirect_stdout(None):
        reviewed, events, _ = exercise(admin=admin)
    records = timeline(reviewed.pk, event_id=events["P30"])
    pair = ",".join(map(str, records.get(kind="round.reveal").data["sequences"]))
    cut = records.get(kind="debate.synthesis").sequence
    yield from read("Dictamen vigente", pair, reviewed, count=2, grade="parcial", pregunta="P30", corte=cut)
    yield from read("Dictamen anterior", pair, reviewed, count=2, pregunta="P30")
    with redirect_stdout(None):
        graded, event, cuts = convergence_example(admin)
    opening = timeline(graded.pk, event_id=event).get(kind="round.reveal")
    pair = ",".join(map(str, opening.data["sequences"]))
    for grade, cut in cuts.items():
        yield from read(f"Convergencia · {grade}", pair, graded, count=2, grade=grade, pregunta="P30", corte=cut)
    for label, (left, right), cut in unsupported_grades(admin, graded, event, cuts):
        params = dict(corte=cut) if cut else {}
        yield from read(f"Sin respaldo · {label}", f"{right},{left}", graded, count=2,
                        pregunta="P30", primera=right, segunda=left, **params)


def report(*, lot=(1, 1), labels=()):
    tests = {}
    print("""<!doctype html><html lang="es"><meta charset="utf-8">
<title>La Horda · Comparar propuestas</title>
<style>body{font:16px system-ui;background:#090b0c;color:#f4f7f6}
strong{color:#73f5c5}em{color:#ffb3af}iframe{display:block;border:0}</style>
<h1>La Horda · Comparar propuestas</h1>
<output>Midiendo…</output>""")
    batches.write_tools(lot, labels)
    for name, lang, pair, count, grade, page, cut in batches.subset(samples(), lot, labels):
        # En Firefox, a 746 y 747 px el debate queda a ambos lados de los 40 rem.
        widths = (320, 390, 746, 747, 1366) if name.startswith("Disensos largos") else (320, 390, 1366)
        for width in widths:
            title = f"{name} · {lang} · {width} px"
            check.assertNotIn(title, tests)
            tests[title] = dict(js=False)
            print(f'<h2>{title}</h2><iframe title="{title}" width="{width}" height="844" '
                  f'data-grade="{grade}" data-label="{escape(CONVERGENCE_LABELS[grade][lang])}" data-cut="{cut}" '
                  f'data-pair="{pair}" data-count="{count}" sandbox="allow-same-origin" srcdoc="{escape(page)}"></iframe>')
    print("""
<script>
addEventListener('load', () => {
  const frames = document.querySelectorAll('iframe'), errors = []
  let checks = 0
  // Pintar las capas de color en un píxel sRGB para incluir los fondos translúcidos.
  const swatch = document.createElement('canvas').getContext('2d', {willReadFrequently: true})
  function luminance() {
    const [r,g,b] = Array.from(swatch.getImageData(0,0,1,1).data, byte => {
      const c = byte / 255
      return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
    })
    return 0.2126 * r + 0.7152 * g + 0.0722 * b
  }
  function contrast(w, node) {
    const paint = color => {
      swatch.fillStyle = color
      swatch.fillRect(0,0,1,1)
    }
    const layers = []
    for (let ancestor = node; ancestor; ancestor = ancestor.parentElement) {
      layers.push(w.getComputedStyle(ancestor).backgroundColor)
    }
    paint('white')
    layers.reverse().forEach(paint)
    const background = luminance()
    paint(w.getComputedStyle(node).color)
    const ink = luminance()
    return (Math.max(ink, background) + 0.05) / (Math.min(ink, background) + 0.05)
  }
  for (const frame of frames) {
    const d = frame.contentDocument, w = frame.contentWindow
    const get = selector => d.querySelector(selector), all = selector => [...d.querySelectorAll(selector)]
    const expect = (value, what) => {
      checks++
      if (!value) errors.push(frame.title + ' · ' + what)
    }
    const start = errors.length, before = checks
    try {
      const pair = frame.dataset.pair
      const cards = all('.proposal-pair > article')
      const versus = get('.versus')
      expect(w.innerWidth === Number(frame.width) && !w.performance.getEntriesByType('resource').length,
             'Ancho incorrecto o solicitud de recursos')
      expect(cards.map(c => c.id.slice(10)).join() === pair && !!versus === !!pair, 'Par incorrecto')
      expect(get('#debate').checkVisibility(), 'Debate oculto')
      if (!pair) {
        expect(!get('.proposal-card, .pair-selector, .round-comments, .comparison-summary, .activity, #error-par, ' +
                    '.field-by-field, .evidence-summary, .decision-record, #sintesis-debate, .objection-status') &&
               !/Vega|Lira|Iris|Separar las tasas|Tarifario anual/.test(d.body.textContent), 'Adelanto de contenido')
        continue
      }
      expect(!!get('.round-title'), 'Falta el título del debate')
      const summary = get('#sintesis-debate')
      const expected = frame.dataset.grade
      const grade = summary.querySelector('.convergence')
      const label = grade.querySelector('.convergence-label')
      const colors = {sin_evaluar:'rgb(200, 200, 200)', parcial:'rgb(255, 204, 102)',
                      alta:'rgb(155, 233, 166)', baja:'rgb(255, 179, 175)'}
      expect(grade.dataset.grado === expected && label.textContent.trim() === frame.dataset.label &&
             get('#aviso-acuerdo').hidden === (expected !== 'sin_evaluar'), 'Grado o aviso contradictorio')
      expect(label.checkVisibility() && w.getComputedStyle(label).color === colors[expected] &&
             w.getComputedStyle(grade).borderLeftColor === colors[expected], 'Color de la convergencia')
      for (const node of grade.querySelectorAll('*')) {
        if (!node.checkVisibility({opacityProperty:true, visibilityProperty:true}) ||
            ![...node.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue
        const style = w.getComputedStyle(node)
        const size = parseFloat(style.fontSize)
        const minimum = size >= 24 || (size >= 14 * 4 / 3 && Number(style.fontWeight) >= 700) ? 3 : 4.5
        const value = contrast(w, node)
        expect(value >= minimum, 'Contraste ' + value.toFixed(2) + ':1 (mínimo ' + minimum + ':1) · ' +
               grade.dataset.grado + ' · ' + d.documentElement.lang + ' · ' + node.innerText.slice(0, 48))
      }
      if (frame.title.startsWith('Dictamen')) {
        expect(grade.textContent.includes('El recálculo confirmó') === frame.title.startsWith('Dictamen vigente'),
               'Grado sin respaldo vigente')
        expect(summary.textContent.includes('E124 y tabla V4.') &&
               summary.textContent.includes('Comparar calendarios.'), 'Falta la evidencia o la recomendación')
      }
      for (const link of summary.querySelectorAll('a[href^="#"]')) {
        expect(all(link.hash).length === 1, 'Destino de la síntesis ausente o duplicado')
      }
      const decision = get('.round-decision[id]')
      if (decision) {
        const link = summary.querySelector('.debate-elements a[href="#' + decision.id + '"]')
        expect(link && !summary.querySelector('.debate-elements [data-propuesta] a[href^="#aceptacion-"]'),
               'Falta la referencia a la decisión o se integró una corrección por defecto')
        w.location.hash = link.hash
        expect(decision.matches(':target') && decision.checkVisibility(), 'No se abrió la decisión')
        if (get('.decision-record li')) {
          expect(summary.textContent.includes(get('.decision-record li').textContent),
                 'Falta el disenso de la decisión')
        }
      }
      if (frame.title.startsWith('Corrección')) {
        const acceptance = get(summary.querySelector('a[href^="#aceptacion-"]').hash)
        expect(get('.other-proposals').contains(acceptance) && !acceptance.checkVisibility(),
               'La aceptación debería estar plegada')
        w.location.hash = '#' + acceptance.id
        expect(acceptance.checkVisibility() && acceptance.matches(':target'), 'No se abrió la aceptación')
      }
      if (frame.title.startsWith('Integración')) {
        const cards = summary.querySelectorAll('.debate-elements > div')
        expect(['Coste por hora.', 'Comparar los proveedores', 'Medición del tiempo efectivo.']
                 .every((value, i) => cards[i].textContent.includes(value)), 'Se cruzaron los elementos de las propuestas')
        expect(summary.textContent.includes('Pedir el calendario') &&
               summary.textContent.includes('Falta contrastar la temporada'), 'Se perdió la síntesis registrada')
      }
      if (/^(Síntesis|En evaluación|Integración)/.test(frame.title)) {
        const checkLanguage = fragment => {
          const buttons = all('.post-language button').filter(b => b.checkVisibility())
          expect(buttons.length === 1 && buttons[0].value === get('form.language [name=next]').value + fragment,
                 'Selector de idioma del debate sin scripts')
        }
        const final = !frame.title.startsWith('En evaluación')
        const documents = [...summary.querySelectorAll('a.debate-document')].map(a => a.href)
        const annex = 'https://sede.example.org/turnos.pdf?version=4&idioma=es#apartado-2'
        const calendar = 'https://sede.example.org/calendario/2029.pdf'
        expect(documents.join() === (final ? [annex, calendar, annex, calendar].join() : ''),
               'Documento o apartado de otra evidencia o corte')
        for (const [scope, state] of [['calculo', final ? 'resuelta' : 'en_evaluacion'],
                                      ['metodo', final ? 'descartada' : 'pendiente']]) {
          const item = summary.querySelector('[data-alcance="' + scope + '"] [data-objecion]')
          const target = get(item.querySelector('a').hash)
          expect(item.dataset.estado === state && target.querySelector('.objection-status').dataset.estado === state,
                 'Estado distinto en síntesis y original')
          w.location.hash = item.querySelector('a').hash
          expect(target.matches(':target') && target.checkVisibility(), 'La síntesis no abre la objeción')
          const status = target.querySelector('.objection-state')
          expect(status.checkVisibility() && status.innerText.trim() === item.querySelector('.objection-state').innerText.trim(),
                 'Estado ausente o distinto en la objeción de ' + scope)
          checkLanguage(w.location.hash)
          const back = target.querySelector('.objection-status a[href="#sintesis-debate"]')
          expect(back?.checkVisibility(), 'Regreso desde la objeción')
          w.location.hash = back.hash
          expect(summary.matches(':target') && summary.checkVisibility(), 'Regreso a la síntesis')
          checkLanguage(w.location.hash)
        }
        expect(summary.textContent.includes('Pedir el calendario') === final, 'Síntesis de otro corte')
      }
      const view = get('.field-by-field')
      if (!view || !versus || cards.length !== 2) throw Error('Falta la comparación o una tarjeta')
      const fieldRows = all('.field-by-field .field-row')
      const fieldCount = frame.title.startsWith('Actividades') ? 7 : 5
      expect(fieldRows.length === fieldCount && fieldRows.every(r =>
               [...r.querySelectorAll('.field-side')].map(s => s.dataset.propuesta).join() === pair),
             'Vista campo por campo incompleta o con otro par')
      expect(!view.querySelector('a, button, select, summary, [tabindex]'), 'Controles en la vista campo por campo')
      const empty = d.documentElement.lang === 'en' ? 'None declared' : 'Sin declarar'
      const values = node => [...node.querySelectorAll('li [lang]')].map(s => s.textContent)
      for (const [index,row] of fieldRows.entries()) {
        const cells = [...row.querySelectorAll('.field-side dd')]
        if (cells.length !== 2) throw Error('Faltan valores en la fila ' + (index + 1))
        const missing = cells.some(cell => !cell.querySelector('li'))
        expect((row.dataset.estado === 'missing') === missing, 'Estado de ausencia en la fila ' + (index + 1))
        for (const [side,cell] of cells.entries()) {
          const field = cards[side].querySelectorAll('.proposal-field')[index]
          const original = values(field)
          expect(JSON.stringify(values(cell)) === JSON.stringify(original), 'Texto distinto de la tarjeta')
          for (const block of [cell,field]) {
            const hint = block.querySelector(':scope > .hint')
            expect(original.length ? !hint : hint?.textContent === empty && !block.querySelector('ul'),
                   'Marcador de campo vacío incorrecto')
          }
        }
      }
      expect(all('.evidence-summary > section').map(s => s.dataset.propuesta).join() === pair,
             'Evidencias de otro par')
      const options = all('.pair-selector select')
      const ids = all('.proposal-card').map(c => c.id.slice(10))
      const count = Number(frame.dataset.count)
      expect(ids.length === count && new Set(ids).size === count, 'Original ausente o duplicado')
      expect(options.length === (count === 3 ? 2 : 0) && options.every(s =>
               [...s.options].map(o => o.value).sort().join() === [...ids].sort().join()), 'Selector incorrecto')
      expect(!get('.other-proposals .proposal-field .tag'), 'Coincidencias fuera del par')
      const invalid = /^Par (incompleto|repetido)/.test(frame.title)
      expect(!!get('#error-par[role=alert]') === invalid, 'Aviso de par inválido')
      if (options.length) {
        expect(options.map(s => s.value).join() === pair, 'Selección distinta al par')
        const data = new w.FormData(get('.pair-selector'))
        expect(data.getAll('corte').join() === frame.dataset.cut, 'Cambió el corte al comparar')
        expect(data.getAll('primera').length === 1 && data.getAll('segunda').length === 1 &&
               [data.get('primera'),data.get('segunda')].join() === pair, 'Envío del par')
        if (invalid) expect(options.every(s => s.getAttribute('aria-describedby') === 'error-par'),
                            'Selectores sin aviso asociado')
      }
      for (const link of all('a[href^="#propuesta-"],a[href^="#comentario-"]')) {
        expect(all(link.hash).length === 1, 'Original ausente o duplicado')
      }
      const others = get('.other-proposals')
      if (others) {
        if (frame.title.startsWith('Decisión')) {
          const choice = get('.round-decision a')
          if (!choice || !others.contains(get(choice.hash))) throw Error('Falta la referencia fuera del par')
          w.location.hash = choice.hash
          expect(get(choice.hash).checkVisibility(), 'La decisión no abre su original')
        }
        // Los originales fuera del par siguen enlazados desde la cronología.
        for (const original of others.querySelectorAll('article, .round-comments>li')) {
          const link = get('.activity a[href="#' + original.id + '"]')
          if (!link) {
            expect(!get('.activity'), 'Falta el enlace a ' + original.id)
            continue
          }
          // Volver a la cronología. Reasignar un fragmento idéntico al de
          // la decisión no inicia otra navegación en location.hash.
          w.location.hash = '#cronologia'
          others.open = false
          get('#debate').closest('details').open = false
          w.location.hash = link.hash
          expect(original.matches(':target') && original.checkVisibility(), 'No se abrió ' + original.id)
        }
        if (!others.open) others.querySelector('summary').click()
      }
      const criteria = get('.round-decision details')
      if (criteria && !criteria.open) criteria.querySelector('summary').click()
      if (frame.title.startsWith('Disensos largos')) {
        const dissent = all('.decision-record li')
        expect(dissent.length === 3 && dissent[1].textContent.endsWith('D'.repeat(2000)) &&
               dissent[2].textContent.endsWith('último turno.'), 'Disensos incompletos')
        expect(criteria?.open && criteria.querySelector('li').textContent === 'C'.repeat(600),
               'Falta el criterio largo')
        expect(cards.every(card => card.textContent.includes('X'.repeat(480)) &&
               card.textContent.includes('F'.repeat(2000))), 'Propuesta truncada')
        expect(options.every(s => s.textContent.includes('R'.repeat(128))), 'Falta la opción larga')
        expect(fieldRows.map(r => r.dataset.estado).join() === 'common,common,missing,missing,common',
               'Se contaron repeticiones o ausencias como diferencias')
      }
      const controls = all('#debate :is(select,button,a,summary)')
      const texts = all('.round-decision :is(h3,dt,dd,li,p), .round-comments p, .proposal-field li, ' +
                        '#sintesis-debate :is(h3,h4,p,dt,dd), .evidence-summary :is(dt,dd), #debate .objection-record dd')
      const sides = all('.field-side')
      const intersects = (a, b) => Math.min(a.right,b.right) - Math.max(a.left,b.left) > 0.5 &&
                                   Math.min(a.bottom,b.bottom) - Math.max(a.top,b.top) > 0.5
      const mobile = w.innerWidth <= 390
      const labels = mobile ? all('#debate :is(.convergence-label,.objection-state,.objection-heading strong,' +
                                 '.round-code,.tag,.proposal-card .eyebrow,.evidence-summary dt,.objection-record dt)') : []
      const fontSize = node => parseFloat(w.getComputedStyle(node).fontSize)
      const normal = labels.map(fontSize)
      // Comparar las líneas reales, también con el texto sin envoltorio junto a una etiqueta.
      const range = d.createRange()
      function readable(node, index, size) {
        const parent = node.parentElement.getBoundingClientRect()
        const lines = [...node.getClientRects()]
        if (!node.checkVisibility({opacityProperty:true, visibilityProperty:true}) || !node.innerText.trim() ||
            fontSize(node) < normal[index] * size / 100 - 0.1 ||
            node.scrollWidth > node.clientWidth + 1 || node.scrollHeight > node.clientHeight + 1 ||
            !lines.every(r => r.width && r.height && r.left >= parent.left - 1 && r.right <= parent.right + 1))
          return false
        for (const other of node.parentElement.childNodes) {
          if (node === other || !other.textContent.trim()) continue
          range.selectNodeContents(other)
          if ([...range.getClientRects()].some(r => lines.some(line => intersects(r, line)))) return false
        }
        return true
      }
      w.location.hash = '#sintesis-debate'
      summary.focus({preventScroll:true})
      expect(summary.matches(':target') && d.activeElement === summary, 'Síntesis sin destino o sin foco')

      for (const size of [100, 150, 200]) {
        d.documentElement.style.fontSize = size + '%'
        for (const [index, node] of labels.entries()) {
          expect(readable(node, index, size), 'Etiqueta oculta, recortada o solapada al ' + size + '% · ' +
                 node.textContent.trim())
          if (frame.title.startsWith('Texto largo') && node.matches('.round-code')) {
            // Someter solo el rótulo a una secuencia larga. Conservar las referencias y la selección.
            const original = node.textContent
            try {
              node.textContent = original.replace(/[0-9]+$/, '1234567890123456789')
              expect(readable(node, index, size), 'Número de propuesta desbordado al ' + size + '%')
            } finally {
              node.textContent = original
            }
          }
        }
        const [left,right] = cards.map(c => c.getBoundingClientRect())
        const vs = versus.getBoundingClientRect()
        // clientWidth redondea 639,58 a 640 y predeciría dos columnas antes de tiempo.
        const width = get('.round').getBoundingClientRect().width
        const stacked = width < 40 * parseFloat(w.getComputedStyle(d.documentElement).fontSize)
        expect(stacked ? left.bottom <= vs.top && vs.bottom <= right.top :
               left.right <= vs.left && vs.right <= right.left, 'Posición de VS al ' + size + '%')
        // Campo por campo solo al apilar, antes de las tarjetas completas, que nunca se ocultan.
        expect(view.checkVisibility() === stacked &&
               (!stacked || view.getBoundingClientRect().bottom <= left.top) &&
               cards.every(c => c.checkVisibility() && c.querySelectorAll('.proposal-field').length === fieldCount),
               'Vista móvil o tarjetas completas al ' + size + '%')
        if (!stacked) {
          const fields = cards.map(c => [...c.children].map(f => f.getBoundingClientRect().top))
          expect(fields[0].length === fieldCount + 1 && fields[0].join() === fields[1].join() &&
                 fields[0].every((top,i) => !i || top > fields[0][i-1]), 'Campos desalineados o superpuestos')
        }
        expect(d.documentElement.scrollWidth <= d.documentElement.clientWidth &&
               all('#debate article, #debate li, #debate h4, #debate h5, .field-side, .evidence-summary section, ' +
                   '.round-decision, .decision-record dd, .pair-selector label, .objection-status, ' +
                   '.objection-record dd, .debate-balance dd, .debate-elements, .objection-groups section')
                 .every(n => n.scrollWidth <= n.clientWidth + 1),
               'Desborde al ' + size + '%')
        const boxes = controls.map(c => c.getBoundingClientRect())
        expect(boxes.every((box,i) => boxes.slice(i+1).every(other => !intersects(box,other))),
               'Controles solapados al ' + size + '%')
        for (const text of stacked ? texts.concat(sides) : texts) {
          const rect = text.getBoundingClientRect()
          expect(text.checkVisibility() && text.scrollHeight <= text.clientHeight + 1 &&
                 boxes.every((box,i) => text.contains(controls[i]) || !intersects(rect,box)),
                 'Texto oculto o solapado en ' + text.tagName + ' al ' + size + '%')
        }
        for (const box of boxes) expect(box.width >= 44 && box.height >= 44, 'Control pequeño al ' + size + '%')
        probeFocus(d, controls, expect)
      }
      d.documentElement.style.removeProperty('font-size')
      get('#debate').scrollIntoView()
    } catch (error) {
      errors.push(frame.title + ' · ' + error)
    } finally {
      emit(frame.title, checks - before, errors.slice(start))
    }
  }
  const output = document.querySelector('output')
  const status = document.createElement(errors.length ? 'em' : 'strong')
  status.textContent = frames.length + ' vistas · ' + checks + ' comprobaciones · ' + errors.length + ' problemas'
  output.replaceChildren(status)
  if (window.dump) window.dump(status.textContent + '\\n' + errors.join('\\n') + '\\n')
  for (const error of errors) output.append(document.createElement('br'), error)
})
</script></html>""")
    return tests


if __name__ == "__main__":
    parser = ArgumentParser()
    batches.options(parser)
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        root = Path(directory)
        setup(root)
        batches.run(lambda: report(lot=args.lote, labels=args.labels), automatic=args.firefox)
