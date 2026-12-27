// El documento padre mide también las fichas con scripts desactivados.
function examine(frame, expected) {
  const [view, lang, width, mode] = frame.id.split('/')
  const doc = frame.contentDocument, win = frame.contentWindow, root = doc.documentElement
  const es = lang === 'es', enabled = mode === 'JS'
  const get = selector => doc.querySelector(selector)
  let count = 0
  function check(ok, message) {
    count++
    if (!ok) throw Error(message)
  }
  const measured = new Set()
  function visible(selector, text) {
    const node = get(selector)
    check(node?.checkVisibility() && (!text || node.textContent.includes(text)), selector + ' · ' + text)
    measured.add(node)
    return node
  }
  function error(field, id, hint, text) {
    const input = visible('#' + field)
    visible('#' + id + '[role=alert]', text)
    visible('#' + hint)
    check(input.getAttribute('aria-invalid') === 'true' &&
          input.getAttribute('aria-describedby') === id + ' ' + hint, 'Ayuda y error de ' + field)
    frame.focus({preventScroll:true})
    input.focus({preventScroll:true})
    check(doc.activeElement === input, 'Foco de ' + field)
    input.blur()
  }
  try {
    check(root.lang === lang && win.innerWidth === Number(width), 'Idioma o ancho de ventana')
    check(!win.performance.getEntriesByType('resource').length, 'Se solicitó un recurso')
    visible('h1')
    if (!es) {
      visible('.original summary', 'Read the Spanish original').click()
      check(visible('.original p[lang=es]').textContent === expected.question.es, 'Pregunta original')
    }
    if (view.startsWith('06')) {
      const field = view.slice(3)
      const form = get('#contribution'), link = visible('#citation'), passage = visible('#passage')
      const draft = new win.FormData(form, get('[name=language]'))
      check(draft.get('language') === (es ? 'en' : 'es') && draft.get('retry') === '1', 'Selector de idioma')
      check(link.value === (field === 'citation' ? expected.bad : expected.url) && link.maxLength === 2000 &&
            draft.get('citation') === link.value, 'Referencia del borrador')
      check(passage.value === expected.passage + (field === 'passage' ? 'x' : '') &&
            draft.get('passage') === passage.value && passage.maxLength === 4000, 'Pasaje del borrador')
      visible('label[for=citation]', es ? 'Enlace al documento' : 'Document link')
      visible('label[for=passage]', es ? 'Explicación o contexto' : 'Explanation or context')
      visible('#citation-hint', es ? 'Incluye el enlace completo' : 'Enter the full link')
      visible('#citation-hint code', 'https://campus.example.org/')
      visible('#passage-hint', es ? 'la ficha 7 indica' : 'record 7 states')
      const [hint, text] = {
        citation:['citation-hint', es ? 'Escribe el enlace al documento' : 'Enter a document link'],
        passage:['passage-hint', es ? 'Revisa la explicación' : 'Check the explanation'],
        public_credit:['credit-hint', es ? 'Indica el nombre o alias' : 'Enter the name or alias']
      }[field]
      error(field, 'contribution-error', hint, text)
      if (enabled) {
        const value = link.value
        link.value = ''
        check(!link.checkValidity() && link.validationMessage.startsWith(
          es ? 'Escribe el enlace al documento' : 'Enter a document link'), 'Aviso del navegador')
        link.value = value
        link.dispatchEvent(new win.Event('input', {bubbles:true}))
        check(link.checkValidity(), 'Persiste el aviso de campo obligatorio')
      }
    } else if (view === '04-validada' || view === '04-contraste') {
      visible('h1', 'Anexo de turnos de 2029')
      visible('.source-identity > div:first-child dd', 'Oficina del campus')
      visible('.source-identity > div:last-child dd', 'Río')
      visible('#resumen-fuente', '2 horas por turno')
      visible('#resumen-fuente .source-facts', es ? 'Uso pendiente de autorización' : 'Use awaiting authorization')
      visible('a[href="#comparacion"]', es ? 'Comparar fuentes' : 'Compare sources')
      visible('.source-choices a', 'Nube')
      if (view === '04-contraste') {
        const own = visible('.source-column:first-child', '2 horas por turno')
        const other = visible('.source-column:last-child', '12 EUR por turno')
        visible('.source-column:last-child .source-missing', es ? 'Falta el enlace al documento' : 'Document link missing')
        visible('.source-column:last-child a', es ? 'Consultar fuente' : 'View source')
        visible('.source-choices a[aria-current]', 'Nube')
        check(!own.textContent.includes('12 EUR') && !other.textContent.includes('2 horas'), 'Mezcla de datos')
        check(!get('#comparacion form'), 'Acciones en una comparación de lectura')
        const a = own.getBoundingClientRect(), b = other.getBoundingClientRect()
        check(width <= 390 ? b.top >= a.bottom : b.left >= a.right, 'Disposición de columnas')
      }
    } else {
      const tracking = view === '05', legacy = view === '04-historica'
      const full = get('.full-reference')
      check(!full.open && !full.querySelector('bdi').checkVisibility(), 'La referencia desplaza el pasaje')
      const summary = visible('.full-reference summary', es ? 'Referencia completa' : 'Full reference')
      if (tracking) {
        visible('#colaboracion > .hint', es ? 'Abre el canal' : 'Open the channel')
        check(visible('.post-text[lang=es]').innerText === expected.body, 'Texto de la objeción')
        visible('.post-review h3', es ? 'Qué pasó con este aporte' : 'What happened to this contribution')
        visible('.post-review .hint', es ? 'Dictamen simulado' : 'Simulated verdict')
        visible('.post-review a', es ? 'Ver dictamen' : 'View review')
      } else {
        visible('.source-back', legacy ? 'Nube' : 'Río')
        visible('.source-identity', es ? 'Agente que la citó' : 'Citing agent')
        visible('#resumen-fuente', es ? 'Sin dato validado' : 'No validated data')
        if (legacy) visible('#resumen-fuente .source-missing', es ? 'Falta el enlace al documento' : 'Document link missing')
        if (view === '04-comparar') {
          visible('.source-column:last-child .source-missing')
          visible('.source-column:last-child details summary').click()
          check(visible('.source-column:last-child details p').textContent === expected.passage,
                'Pasaje íntegro de la otra fuente')
          visible('.source-choices a[aria-current]')
        }
        const passage = visible('#original .source-message')
        check(passage.textContent === expected.passage && win.getComputedStyle(passage).whiteSpace === 'pre-wrap',
              'Texto o espacios del pasaje original')
        const open = get('#original .document-link a')
        check(legacy ? !open : open.getAttribute('href') === expected.url, 'Destino del documento')
        if (!legacy) visible('#original .document-link a', es ? 'Abrir documento' : 'Open document')
        if (view === '04-error') {
          error('answer_document', 'error_document', 'hint_document',
                es ? 'Escribe el enlace al documento' : 'Enter a document link')
          visible('#hint_document', es ? 'sin contraseñas' : 'without passwords')
          check(get('#answer_document').value === expected.bad, 'Corrección recortada')
        }
      }
      summary.click()
      const reference = visible('.full-reference bdi')
      check(reference.textContent === (legacy ? expected.legacy : expected.url), 'Referencia incompleta')
      const input = visible('.copy-link input')
      if (enabled) {
        Object.defineProperty(win.navigator, 'clipboard', {value:undefined})
        visible('.copy-link button', es ? 'Copiar enlace' : 'Copy').click()
        visible('.copy-link [role=status]', es ? 'Enlace seleccionado.' : 'Link selected.')
        check(doc.activeElement === input && !input.selectionStart && input.selectionEnd === input.value.length,
              'Selección para copiar manualmente')
      } else {
        visible('.copy-help', es ? 'Selecciona el enlace' : 'Select the link')
      }
    }
    const size = node => parseFloat(win.getComputedStyle(node).fontSize)
    const initial = new Map([...measured].map(node => [node, size(node)]))
    for (const scale of [100, 150, 200]) {
      root.style.fontSize = scale + '%'
      check(root.scrollWidth <= root.clientWidth, 'Desborde de página al ' + scale + '%')
      if (view === '04-historica')
        check(get('h1').offsetHeight < win.innerHeight, 'La referencia ocupa toda la pantalla como título')
      for (const node of measured) {
        const rect = node.getBoundingClientRect()
        const label = (node.id || node.className || node.tagName) + ' al ' + scale + '%'
        // Los elementos en línea carecen de caja de desplazamiento propia.
        const parent = node.parentElement.getBoundingClientRect()
        const fits = win.getComputedStyle(node).display === 'inline'
          ? rect.left >= parent.left - 1 && rect.right <= parent.right + 1
          : node.matches('input') || node.scrollWidth <= node.clientWidth + 1
        check(rect.height > 0 && rect.left >= -1 && rect.right <= root.clientWidth + 1 && fits,
              'Desborde de ' + label + ' (' + [rect.left, rect.right, node.scrollWidth, node.clientWidth] + ')')
        if (width <= 390) check(size(node) >= initial.get(node) * scale / 100 - .1, 'Letra reducida en ' + label)
        if (node.matches('a,summary,button,textarea,input'))
          check(rect.height >= 44 && rect.width >= 44, 'Control pequeño en ' + label)
      }
    }
    return {count}
  } catch (e) {
    return {count, error:String(e)}
  }
}

addEventListener('load', () => {
  const expected = JSON.parse(document.body.dataset.values)
  for (const frame of document.querySelectorAll('iframe'))
    window.dump('LA_HORDA_FORMULARIOS ' + JSON.stringify({id:frame.id, ...examine(frame, expected)}) + '\n')
})
