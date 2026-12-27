// Los marcos con scripts tienen origen opaco. Para probar el almacenamiento de
// la pestaña, montar por turno copias limpias de las respuestas en el documento
// local. Solo se ejecuta el archivo del formulario. Ningún POST sale de Firefox.
function exerciseDraft(lang, initialize) {
  let count = 0
  const host = document.createElement('div')
  document.body.append(host)
  function check(ok, message) {
    if (!ok) throw Error(message)
    count++
  }
  const address = 'lector@example.org'
  const key = 'la-horda:aporte-inactivo'
  function edit(field, value) {
    field.value = value
    for (const event of ['input', 'change']) field.dispatchEvent(new Event(event, {bubbles:true}))
  }
  function open(view, language, preserve = false) {
    const prior = window.sessionStorage.getItem(key)
    const frame = document.querySelector('iframe:not([data-js])[id^="' + view + '/' + language + '/"]')
    const omitted = [address, ...view === '06-anonimo' ? ['Brisa'] :
                    view === '10-importe' ? ['Brisa', '2,5', '31,20', 'Se cobra el turno completo.'] : []]
    check(omitted.every(value => !frame.srcdoc.includes(value)), 'Dato omitido en el HTML de Django')
    const copy = new DOMParser().parseFromString(frame.srcdoc, 'text/html')
    for (const script of copy.querySelectorAll('script,noscript')) script.remove()
    host.replaceChildren(copy.querySelector('header'), copy.querySelector('main'))
    initialize()
    check(omitted.every(value => !host.innerHTML.includes(value)), 'Dato omitido en el HTML al recuperar el borrador')
    if (preserve)
      check(prior && window.sessionStorage.getItem(key) === prior, 'Otro formulario eliminó el borrador')
    else check(!window.sessionStorage.getItem(key), 'Quedó una segunda copia del borrador')
    return host.querySelector('#contribution')
  }
  function checkInactive(form) {
    for (const field of form.querySelectorAll('#public_credit, #report_email, [data-session-field] textarea'))
      check(field.disabled && !field.value && !field.defaultValue, 'Se repuso un dato inactivo en ' + field.name)
  }
  function send(form, selector) {
    checkInactive(form)
    let sent
    form.addEventListener('submit', event => {
      event.preventDefault()
      sent = new FormData(form, event.submitter)
    }, {once:true})
    host.querySelector(selector).click()
    check(sent?.get('credit_mode') === 'anonymous' && sent.get('retry') === '1', 'Falta un campo activo')
    if (form.elements.answer_amount)
      check(sent.get('answer_billing_unit') === 'hour' && sent.getAll('answer_amount').length === 1 &&
            sent.get('answer_amount') === '-1' && ![...sent.values()].includes('31,20'),
            'Se perdió el importe o la unidad, o se enviaría el importe de otra unidad')
    check(!['answer_duration', 'answer_billing_rule', 'public_credit', 'monthly_report', 'report_email']
            .some(name => sent.has(name)), 'Un valor inactivo saldría de la pestaña')
    check(!(window.sessionStorage.getItem(key) ?? '').toLowerCase().includes(address),
          'El correo retirado quedó guardado en la pestaña')
    return sent
  }
  try {
    const other = lang === 'es' ? 'en' : 'es'
    const named = open('06-enlace', other)
    // Desmarcar la suscripción retira el correo: no se envía ni se conserva al traducir.
    const subscription = named.querySelector('#monthly_report')
    subscription.click()
    edit(named.elements.report_email, address)
    subscription.click()
    named.querySelector('[value=anonymous]').click()
    const anonymous = send(named, 'button[name=language]')
    const translated = open('06-anonimo', lang)
    checkInactive(translated)
    check(anonymous.get('language') === lang && !new FormData(translated).has('public_credit') &&
          translated.elements.citation.value === 'Anexo 17' && translated.elements.passage.value === 'Ficha 7',
          'Se perdió la referencia o cambió el anonimato al traducir')
    translated.querySelector('#monthly_report').click()
    check(!translated.elements.report_email.value, 'Reapareció un correo retirado al traducir')
    translated.querySelector('#monthly_report').click()
    translated.querySelector('[value=named]').click()
    check(new FormData(translated).get('public_credit') === 'Brisa', 'Se perdió el alias local al traducir')
    edit(translated.elements.public_credit, '')
    translated.querySelector('[value=anonymous]').click()
    translated.querySelector('[value=named]').click()
    check(!translated.elements.public_credit.value, 'Reapareció un alias borrado por el autor')
    // Una dirección pegada también en el alias no debe persistir al retirar ambas opciones.
    translated.querySelector('#monthly_report').click()
    edit(translated.elements.report_email, address)
    edit(translated.elements.public_credit, address.toUpperCase())
    translated.querySelector('[value=anonymous]').click()
    translated.querySelector('#monthly_report').click()
    send(translated, 'button[name=language]')
    check(!window.sessionStorage.getItem(key), 'Se guardó el correo como alias inactivo')

    const first = open('10-hora', other)
    first.querySelector('[value=named]').click()
    edit(first.elements.public_credit, 'Brisa')
    first.querySelector('[value=anonymous]').click()
    first.querySelector('[value=shift]').click()
    first.querySelector('[value=hour]').click()
    check(first.elements.answer_amount.value === '18.75', 'Se perdió el importe inicial por hora')
    edit(first.elements.answer_amount, '-1')
    // Cada unidad guarda su importe. La primera vez que se elige, el campo queda vacío.
    first.querySelector('[value=shift]').click()
    check(!first.elements.answer_amount.value, 'El turno heredó el importe por hora')
    edit(first.elements.answer_amount, '31,20')
    first.querySelector('[value=hour]').click()
    check(first.elements.answer_amount.value === '-1', 'Se perdió el importe por hora al volver')
    const sent = send(first, 'button[name=language]')
    check(sent.get('language') === lang, 'El cambio de idioma publicaría el aporte')
    const saved = window.sessionStorage.getItem(key)
    host.innerHTML = '<form id="contribution" class="closed-draft"></form>'
    initialize()
    check(saved && window.sessionStorage.getItem(key) === saved, 'La solicitud cerrada consumió el borrador')
    open('10', lang, true)
    window.sessionStorage.setItem(key, JSON.stringify({...JSON.parse(saved), path:'/otra-version/'}))
    const separate = open('10-importe', lang, true)
    separate.querySelector('[value=shift]').click()
    check(!separate.elements.answer_amount.value && !separate.elements.answer_duration.value,
          'El mismo identificador en otra ruta recuperó los datos de turno')
    window.sessionStorage.setItem(key, saved)
    // Reintentar sin volver a elegir ni Turno ni el reconocimiento.
    send(open('10-importe', lang), '#contribution button[type=submit]')
    for (const retry of [false, true]) {
      const next = open('10-importe', lang)
      checkInactive(next)
      check(next.elements.contribution_id.value === sent.get('contribution_id') &&
            next.elements.answer_amount.value === '-1' && next.querySelector('#error_amount'),
            'La traducción perdió la clave o el error activo')
      next.querySelector('[value=shift]').click()
      check(next.querySelector('#error_amount').hidden && host.querySelector('[href="#answer_amount"]').hidden &&
            !next.elements.answer_amount.hasAttribute('aria-invalid'), 'El turno heredó el aviso de la hora')
      check(!next.elements.public_credit.value, 'Elegir turno repuso el alias anónimo')
      next.querySelector('[value=named]').click()
      const restored = new FormData(next)
      check(restored.get('answer_duration') === '2,5' && restored.get('answer_billing_rule') ===
            'Se cobra el turno completo.' && restored.get('public_credit') === 'Brisa' &&
            restored.getAll('answer_amount').length === 1 && restored.get('answer_amount') === '31,20',
            'Se perdió el borrador al ' + (retry ? 'reintentar' : 'traducir'))
      next.querySelector('[value=hour]').click()
      check(!next.querySelector('#error_amount').hidden && !host.querySelector('[href="#answer_amount"]').hidden,
            'Se perdió el aviso de la hora al recuperarla')
      check(next.elements.answer_amount.value === '-1', 'Se perdió el importe por hora del borrador')
      next.querySelector('[value=anonymous]').click()
      check(!send(next, '#contribution button[type=submit]').has('language'), 'El reintento cambiaría el idioma')
    }
    const fresh = open('10', lang, true)
    fresh.querySelector('[value=shift]').click()
    fresh.querySelector('[value=named]').click()
    check(fresh.elements.contribution_id.value !== sent.get('contribution_id') &&
          !fresh.elements.answer_duration.value && !fresh.elements.answer_billing_rule.value &&
          !fresh.elements.public_credit.value && !fresh.elements.answer_amount.value,
          'El borrador pasó a otro formulario')
    window.sessionStorage.removeItem(key)
    // Activar el botón predeterminado que el navegador asigna a Intro.
    // Solo el selector de idioma puede enviar el borrador sin enlace.
    for (const view of ['06', '10']) {
      const form = open(view, other)
      if (view === '10') {
        for (const [unit, amount] of [['shift', '30'], ['hour', '15']]) {
          form.querySelector('[value=' + unit + ']').click()
          check(!form.elements.answer_amount.value, 'Importe heredado al elegir unidad')
          edit(form.elements.answer_amount, amount)
        }
        form.querySelector('[value=shift]').click()
      }
      const implicit = host.querySelector('[type=submit]:default')
      check(implicit?.form === form && !implicit.formNoValidate && !implicit.name, 'Envío implícito incorrecto')
      let missing = false, draft
      form.elements.citation.addEventListener('invalid', event => {
        event.preventDefault()
        missing = true
      })
      form.addEventListener('submit', event => {
        event.preventDefault()
        draft = new FormData(form, event.submitter)
      })
      implicit.click()
      check(missing && !draft, 'El envío normal omitió la validación del enlace')
      host.querySelector('button[name=language]').click()
      check(draft?.get('language') === lang && draft.get('citation') === '', 'No se pudo traducir sin enlace')
      if (view === '10')
        check(draft.get('answer_billing_unit') === 'shift' && draft.getAll('answer_amount').join() === '30',
              'El cambio de idioma mezcló los importes del turno y la hora')
    }
    return {count}
  } catch (error) {
    return {count, error:error.message}
  } finally {
    window.sessionStorage.removeItem(key)
    host.remove()
  }
}

// El marco con JS ejecuta el script real de la plantilla. Para la alternativa sin
// JS el documento de pruebas opera desde fuera del marco y comprueba el HTML/CSS.
function exercise(doc, win, test) {
  let count = 0
  function check(ok, message) {
    if (!ok) throw Error(message)
    count++
  }
  function item(selector) {
    const match = doc.querySelector(selector)
    if (!match) throw Error('Falta ' + selector)
    return match
  }
  function type(field, content) {
    field.value = content
    field.dispatchEvent(new win.Event('input', {bubbles: true}))
  }
  function choose(name, value) {
    const radio = item('[name=' + name + '][value=' + value + ']')
    radio.labels[0].click()
    check(radio.checked, 'No se selecciona ' + name + ' · ' + value)
  }
  function missing(field, expected) {
    type(field, '')
    check(!field.checkValidity() && field.validity.valueMissing, 'Falta el requisito de ' + field.name)
    if (test.js) check(field.validationMessage.startsWith(expected), 'Aviso incorrecto de ' + field.name)
  }
  try {
    const es = test.lang === 'es'
    const small = test.width <= 850
    const quote = test.view.startsWith('10')
    const invalidBook = test.view === '10-turno'
    const paused = test.view.endsWith('-pausa')
    check(doc.documentElement.lang === test.lang, 'Idioma incorrecto')
    check(win.innerWidth === test.width, 'Ancho de pantalla incorrecto')
    check(win.performance.getEntriesByType('resource').length === 0, 'Carga imprevista de recursos')
    if (test.view.startsWith('11-')) {
      const original = item('#original')
      if (paused)
        check(item('#estado').innerText.includes(es ? 'Proyecto en pausa' : 'Project paused') &&
              item('[aria-current=step]').innerText.startsWith('1 ·'), 'Recepción en pausa sin indicar')
      const named = test.view === '11-nombre'
      const credit = es ? 'Aporte anónimo' : 'Anonymous contribution'
      check(item('.source-status').innerText.includes('P17') && original.innerText.includes('H04') &&
            original.innerText.includes('Ficha 7'), 'El recibo perdió la pregunta, la solicitud o el contexto')
      check(original.innerText.includes('Brisa') === named && original.innerText.includes(credit) !== named,
            'El reconocimiento del recibo no corresponde a lo publicado')
      check(original.innerText.includes('Se cobra el turno completo.') === named,
            'El recibo mezcla el precio por hora y por turno')
      check(item('#share').readOnly && item('.copy-link button').checkVisibility() === test.js,
            'El enlace de seguimiento no se puede conservar')
      const withdraw = doc.querySelector('#informe button')
      check(Boolean(withdraw) === (test.view === '11-anonimo'), 'Preferencia privada de otro aporte')
      if (test.view === '11-retirado') {
        const status = item('#informe[role=status]')
        check(!status.checkVisibility(), 'Se anuncia una baja sin haberla solicitado')
        win.location.hash = 'informe'
        check(status.checkVisibility() && status.innerText.includes(es ? 'ni un correo guardado' : 'or saved email'),
              'Falta la confirmación de retirada del consentimiento')
      }
      if (withdraw)
        check(withdraw.form.method === 'post' && withdraw.form.getAttribute('action').endsWith('/informe/retirar/') &&
              withdraw.textContent.includes(es ? 'Retirar mi consentimiento' : 'Withdraw my consent') &&
              !item('#contenido').innerHTML.includes('informe.privado@example.org'), 'Baja privada o dirección expuesta')
      for (const scale of [100, 200]) {
        doc.documentElement.style.fontSize = scale + '%'
        if (withdraw)
          check(withdraw.checkVisibility() && withdraw.getBoundingClientRect().height >= 44 &&
                item('#withdraw-hint').checkVisibility(), 'Baja inaccesible al ' + scale + '%')
        if (test.view === '11-retirado')
          check(item('#informe').getBoundingClientRect().bottom <= item('.source-record').getBoundingClientRect().top,
                'El aviso de retirada se solapa con el aporte')
        check(original.checkVisibility() && item('#historial time').checkVisibility() &&
              doc.documentElement.scrollWidth <= win.innerWidth + 1, 'Recibo ilegible al ' + scale + '%')
      }
      return {count}
    }
    const request = test.view.startsWith('09')
    if (request || quote) {
      const impact = item('.request-impact')
      const rows = [...impact.querySelectorAll('li')]
      const live = request && test.view !== '09-corte'
      const summaries = doc.querySelectorAll('.forecast-summary')
      const buttons = doc.querySelectorAll('.support .button')
      const intro = es ?
        'Indica la fecha, la moneda y el precio por hora o por turno tal como figura en la cotización. Si se cobra por turno, indica cuánto dura, si se puede reservar una sola hora y cuánto cuesta hacerlo.' :
        'Include the date, currency and price per hour or per session as shown in the quote. For a session rate, state how long a session lasts, whether you can book a single hour and how much that costs.'
      const outcome = es ?
        'Si La Horda valida la cotización y autoriza su uso, podremos calcular el coste anual de la sala. Para comparar alternativas aún faltará confirmar el descuento.' :
        'If La Horda validates the quote and authorises its use, we can calculate the annual cost of the room. To compare alternatives, we’ll still need to confirm the discount.'
      const message = item('.request-message')
      check(message.innerText.split(intro).length === 2, 'Instrucción de cotización ausente o repetida')
      check(impact.innerText.includes(outcome) === (live || quote) &&
            !impact.innerText.includes(es ? '1 de 2 podría avanzar' : '1 of 2 could move forward'),
            'Falta el efecto concreto o se promete avanzar desde el historial')
      check(rows.length === 2 && summaries.length === Number(live) && buttons.length === Number(live),
            'Número incorrecto de previsiones, resúmenes o acciones')
      check(rows.map(row => row.querySelector('a').textContent).join() === 'P23,P31' &&
            !rows[0].querySelector('.forecast a') && rows[1].querySelector('.forecast a')?.textContent === 'P30',
            'La previsión no distingue el coste anual de la espera del descuento')
      const box = node => node.getBoundingClientRect()
      for (const scale of [100, 200]) {
        doc.documentElement.style.fontSize = scale + '%'
        if (paused) {
          const notice = item(request ? '#registro-H04' : '#review-pause')
          const action = item(request ? '.support .button' : '#contribution button[type=submit]')
          check(notice.checkVisibility() && notice.innerText.includes(es ? 'durante la pausa' : 'during the pause') &&
                action.getAttribute('aria-describedby').split(' ').includes(notice.id) &&
                (request ? box(notice).bottom <= box(rows[0]).top : box(notice).bottom <= box(action).top),
                'El aviso de pausa no acompaña a la acción al ' + scale + '%')
        }
        if (live) {
          const [summary] = summaries, [button] = buttons
          check(summary.innerText.trim() === outcome && button.getAttribute('aria-describedby').split(' ').includes(summary.id) &&
                summary.checkVisibility() && button.checkVisibility() && box(summary).bottom <= box(button).top &&
                box(button).bottom <= box(rows[0]).top, 'Orden del resumen, APOYAR y detalle')
          check(button.textContent.trim() === (es ? 'APOYAR' : 'HELP') && box(button).height >= 44,
                'Acción de apoyo incorrecta')
        }
        for (const row of rows) {
          const now = row.querySelector('.present .blocked'), later = row.querySelector('.forecast')
          check(now?.checkVisibility() && later?.checkVisibility() && box(now).bottom <= box(later).top &&
                !later.querySelector('.flag'), 'Estado actual y previsión se confunden')
        }
        check([...impact.querySelectorAll('li a')].every(a => box(a).width >= 44 && box(a).height >= 44),
              'Enlaces de las preguntas demasiado pequeños')
        check(impact.scrollWidth <= impact.clientWidth && doc.documentElement.scrollWidth <= win.innerWidth + 1,
              'Desbordamiento al ' + scale + '%')
      }
      doc.documentElement.style.removeProperty('font-size')
      if (request) {
        check(message.innerText.includes(es ? 'Enlace al documento · Obligatorio' : 'Document link · Required') &&
              message.innerText.includes(es ? 'sin solicitar permisos' : 'without requesting access'),
              'No se pide un enlace accesible antes de abrir el ejemplo')
        const example = item('.request-checks details')
        example.querySelector('summary').click()
        check(example.open && example.querySelector('dd').checkVisibility() && example.textContent.includes('https://'),
              'No se puede consultar el ejemplo de la solicitud')
        return {count}
      }
    }
    const form = item('form#contribution')
    const switcher = item('button[name=language]')
    const data = (button) => button ? new win.FormData(form, button) : new win.FormData(form)
    const link = item('#citation')
    const note = item('#passage')
    const alias = item('#public_credit')
    const button = item('#contribution button[type=submit]')
    const question = quote ? 'P17' : 'P1'
    const originalText = quote ? '¿Cuál es la tarifa por hora?' : '¿Cuánto cuesta compartir la sala del campus?'
    check(item('aside .eyebrow').textContent.trim() === question + (es ? ' · Versión 1' : ' · Version 1'),
          'Se perdió la pregunta o la versión')
    check((es ? item('aside') : item('aside .original [lang=es]')).textContent.includes(originalText),
          'No se puede consultar el texto original')
    function attribution(named) {
      check(form.elements.credit_mode.value === (named ? 'named' : 'anonymous') &&
            alias.checkVisibility() === named && alias.labels[0].checkVisibility() === named,
            'Selección o visibilidad del alias')
      const notice = item('#publication-note')
      const active = item(named ? '#publication-note .publish-named' : '#publication-note .publish-anonymous')
      check(active.checkVisibility() && notice.innerText.trim() === active.textContent &&
            active.textContent.includes(es ? 'el enlace al documento' : 'the document link') &&
            active.textContent.includes(named ? (es ? 'junto a tu nombre o alias' : 'with your name or alias') :
                                                (es ? 'de forma anónima' : 'published anonymously')),
            'El aviso del botón anuncia otra atribución')
      for (const scale of [100, 200]) {
        doc.documentElement.style.fontSize = scale + '%'
        check(notice.getBoundingClientRect().bottom <= button.getBoundingClientRect().top &&
              [...form.querySelectorAll('#credit_mode label')].every(label =>
                !label.checkVisibility() || label.getBoundingClientRect().height >= 44) &&
              doc.documentElement.scrollWidth <= win.innerWidth + 1, 'Reconocimiento ilegible al ' + scale + '%')
      }
      doc.documentElement.style.removeProperty('font-size')
      if (test.js) {
        check(alias.required === named && alias.disabled !== named, 'Se exige un alias a quien eligió anonimato')
        check(data().has('public_credit') === named, 'Se enviaría un alias que no corresponde')
        if (!named) check(!alias.value && !alias.defaultValue, 'El alias anónimo quedó en el campo')
      }
    }

    check(switcher.form === form && switcher.formNoValidate, 'El cambio de idioma no conserva el formulario')
    check(data(switcher).get('language') === (es ? 'en' : 'es') && !data(button).has('language'),
          'Confusión entre publicar y traducir')
    check(button.getAttribute('aria-describedby') ===
          (paused ? 'publication-note review-pause submit-hint' : 'publication-note submit-hint'),
          'Falta asociar el aviso al botón')
    const hint = item('#submit-hint')
    check(button.textContent === (es ? 'Publicar mi aporte' : 'Publish my contribution') &&
          hint.textContent.includes(es ? 'enlace de seguimiento' : 'tracking link') &&
          hint.textContent.includes(es ? 'después de publicarlo' : 'after publication'), 'Seguimiento o revisión')
    const required = item('label[for=citation] .field-status')
    check(link.required && link.inputMode === 'url' &&
          link.labels[0].firstChild.textContent.trim() === (es ? 'Enlace al documento' : 'Document link') &&
          required.textContent === (es ? 'Obligatorio' : 'Required') &&
          item('#citation-hint').textContent.includes(es ? 'sin solicitar permisos' : 'without requesting access'),
          'Rótulo o instrucciones del enlace')
    for (const scale of [100, 200]) {
      doc.documentElement.style.fontSize = scale + '%'
      check(required.checkVisibility() && hint.checkVisibility() && button.nextElementSibling === hint &&
            button.getBoundingClientRect().bottom <= hint.getBoundingClientRect().top &&
            doc.documentElement.scrollWidth <= win.innerWidth + 1, 'Publicación ilegible al ' + scale + '%')
    }
    doc.documentElement.style.removeProperty('font-size')
    check(!note.required && note.labels[0].textContent.includes(es ? 'Explicación o contexto' : 'Explanation or context'),
          'Contexto obligatorio o mal rotulado')
    if (test.view.endsWith('-correo')) {
      const alert = item('#contribution-error'), email = item('#report_email'), box = item('#monthly_report')
      check(box.checked && email.checkVisibility() && email.value === 'sin-arroba' &&
            email.getAttribute('aria-describedby') === 'contribution-error report-hint' &&
            alert.innerText.includes(es ? 'Usa un correo ficticio' : 'Use a fictional email'), 'Error del informe')
      box.click()
      check(!email.checkVisibility() && email.checkValidity(), 'El correo retirado bloquea el envío')
      if (test.js) {
        check(!data(button).has('report_email') && !email.value && !email.defaultValue &&
              alert.checkVisibility() === quote, 'El aviso de correo retirado sigue activo')
        if (quote) check(item('a[href="#answer_amount"]').checkVisibility() &&
                         !item('a[href="#report_email"]').checkVisibility(), 'Error de precio tapado')
        box.click()
        check(!email.value && !email.hasAttribute('aria-invalid') &&
              email.getAttribute('aria-describedby') === 'report-hint' && alert.checkVisibility() === quote,
              'Se volvió a anunciar el error de un correo retirado')
      }
      return {count}
    }
    if (test.view.endsWith('-alias')) {
      const alert = item('#contribution-error')
      attribution(true)
      check(alias.getAttribute('aria-invalid') === 'true' && alert.checkVisibility() &&
            alert.innerText.includes(es ? 'Indica el nombre o alias' : 'Enter the name or alias'),
            'El error no pide el alias elegido')
      choose('credit_mode', 'anonymous')
      attribution(false)
      if (test.js) {
        check(alert.checkVisibility() === quote && form.hasAttribute('aria-describedby') === quote,
              'El resumen no corresponde a los campos activos')
        if (quote)
          check(!item('a[href="#public_credit"]').checkVisibility() && item('a[href="#answer_amount"]').checkVisibility(),
                'El aviso de alias tapa el error de importe')
      }
      choose('credit_mode', 'named')
      check(alert.checkVisibility() && form.getAttribute('aria-describedby') === alert.id,
            'Falta el error al recuperar la elección')
      return {count}
    }
    const correction = test.view === '06-enlace'
    if (correction || test.view === '06-anonimo') {
      check(item('#contribution-error').textContent.includes(es ? 'Escribe el enlace' : 'Enter a document link'),
            'Aviso de enlace inválido')
      check(link.value === 'Anexo 17' && note.value === 'Ficha 7' && alias.value === (correction ? 'Brisa' : ''),
            'Se perdieron los datos al rechazar el enlace')
    }
    attribution(correction)
    missing(link, es ? 'Escribe el enlace' : 'Enter a document link')
    type(link, 'https://campus.example.org/registro.pdf?test=1&v=2#p17')
    check(link.checkValidity(), 'El enlace conserva un aviso resuelto')
    type(note, 'Ficha 7')
    choose('credit_mode', 'named')
    attribution(true)
    if (test.js) missing(alias, es ? 'Indica el nombre o alias' : 'Enter the name or alias')
    type(alias, 'Brisa')
    check(alias.checkValidity() && data(switcher).get('public_credit') === 'Brisa', 'Alias perdido al traducir')
    choose('credit_mode', 'anonymous')
    attribution(false)
    choose('credit_mode', 'named')
    check(alias.value === 'Brisa', 'El cambio de opción descartó el alias del borrador')
    choose('credit_mode', 'anonymous')

    // Informe mensual: opcional, desmarcado, privado y separado del reconocimiento.
    const report = item('#monthly_report')
    const email = item('#report_email')
    const address = 'lector@example.org'
    check(report.type === 'checkbox' && !report.checked && !data().has('monthly_report') &&
          !email.checkVisibility() && !email.labels[0].checkVisibility(),
          'La suscripción no empieza desmarcada y con el correo oculto')
    check(email.inputMode === 'email' && (!test.js || email.type === 'email') && email.closest('fieldset') !== alias.closest('fieldset'),
          'El correo privado se mezcla con el reconocimiento público')
    report.labels[0].click()
    check(report.checked && email.checkVisibility() && email.labels[0].checkVisibility() &&
          data(button).get('monthly_report') === '1' && form.elements.credit_mode.value === 'anonymous',
          'Suscribirse no revela el correo o cambia el anonimato')
    if (test.js) {
      check(email.required && !email.disabled, 'El correo no se pide al suscribirse')
      missing(email, es ? 'Escribe el correo' : 'Enter an email')
      type(email, 'sin-arroba')
      check(!email.checkValidity() && email.validity.typeMismatch &&
            email.validationMessage.startsWith(es ? 'Usa un correo ficticio' : 'Use a fictional email'), 'Aviso de correo no válido')
    }
    type(email, address)
    check(email.checkValidity() && data(button).get('report_email') === address &&
          data(switcher).get('report_email') === address, 'El correo no se conserva al publicar o traducir')
    for (const scale of [100, 200]) {
      doc.documentElement.style.fontSize = scale + '%'
      check([report.labels[0], email.labels[0]].every(label => label.getBoundingClientRect().height >= 44) &&
            item('#report-hint').checkVisibility() && item('#report-scope').checkVisibility() &&
            doc.documentElement.scrollWidth <= win.innerWidth + 1, 'Suscripción ilegible al ' + scale + '%')
    }
    doc.documentElement.style.removeProperty('font-size')
    report.labels[0].click()
    check(!report.checked && !email.checkVisibility() && !data(button).has('monthly_report'),
          'No se puede retirar la suscripción')
    if (test.js) {
      check(email.disabled && !email.value && !email.defaultValue && !data(button).has('report_email') &&
            !data(switcher).has('report_email'), 'El correo retirado saldría de la pestaña')
      report.labels[0].click()
      check(!email.value, 'Reapareció un correo retirado')
      report.labels[0].click()
    } else {
      type(email, '')
    }

    if (quote) {
      const example = item('details.answer-example')
      const jump = item('.form-jump')
      check(jump.hash === '#contribution' && jump.checkVisibility() === small, 'Acceso móvil al formulario')
      check(form.contains(example) === (small && test.js), 'Ubicación del ejemplo')
      check(example.open !== (small && test.js), 'Estado inicial del ejemplo en móvil')
      const summary = item('details.answer-example summary')
      if (example.open) summary.click()
      check(!item('.answer-example dd').checkVisibility(), 'No se pliega el ejemplo')
      summary.click()
      check(item('.answer-example dd').checkVisibility() && example.textContent.includes('https://'),
            'No se abre el ejemplo con un enlace de prueba')
      const unit = item('[name=answer_billing_unit][value=shift]')
      const amount = item('#answer_amount')
      const fields = [item('#answer_duration'), item('#answer_billing_rule')]
      const prices = [...example.querySelectorAll('dd[data-hour]')]
      const price = item('[data-price]')
      const info = [...example.querySelectorAll('[data-session-example]')]
      check(prices.length === 2 && info.length === 2, 'Datos del ejemplo por unidad')
      const alert = doc.getElementById('contribution-error')
      const hourRetry = test.view === '10-hora'
      const badAmount = test.view === '10-importe'
      if (alert) check(alert.getAttribute('role') === 'alert', 'Falta anunciar el error')
      if (hourRetry || badAmount) {
        check(data().get('answer_billing_unit') === 'hour' && data().get('retry') === '1' &&
              amount.value === (badAmount ? '-1' : '18.75'), 'Hora o importe perdido en el reintento')
        if (badAmount) {
          check(item('#error_amount').textContent.includes(es ? 'El importe no puede ser negativo' :
                'The amount cannot be negative') && item('a[href="#answer_amount"]').checkVisibility() &&
                amount.getAttribute('aria-describedby') === 'error_amount', 'Falta el error del importe')
        } else {
          if (test.js) {
            check(!alert.checkVisibility() && !form.hasAttribute('aria-describedby') &&
                  fields.every(f => f.disabled && !f.value && !f.defaultValue && !f.checkVisibility() && !f.required &&
                    !f.hasAttribute('aria-invalid') && !data(button).has(f.name) && !data(switcher).has(f.name)),
                  'La hora conserva avisos o enviaría campos inactivos')
          } else {
            check(fields[0].value === '2,5' && fields[1].value === 'Se cobra el turno completo.',
                  'Se perdió el borrador tras el rechazo sin JS')
            check(fields.every(f => f.checkVisibility() && !f.required && data(button).get(f.name) === f.value &&
                  item('a[href="#' + f.id + '"]').checkVisibility() &&
                  item('#' + f.getAttribute('aria-describedby')).textContent.includes(
                    es ? 'Deja este campo vacío' : 'Leave this field blank')), 'No se puede corregir la hora sin JS')
          }
        }
      } else if (!invalidBook) {
        check(!data().has('answer_billing_unit') && !unit.checkValidity(), 'Unidad predeterminada')
        if (test.js) check(unit.validationMessage.startsWith(es ? 'Elige si se cobra' : 'Choose whether'),
                           'Aviso de unidad incorrecto')
        check(fields.every(f => !f.checkVisibility() && f.disabled && !data().has(f.name)),
              'Condiciones activas antes de elegir turno')
      } else {
        check(unit.checked && data().get('retry') === '1', 'Se perdió la selección de turno')
        check([...doc.querySelectorAll('#contribution-error a')].map(a => a.hash).join() ===
              '#answer_duration,#answer_billing_rule', 'Faltan enlaces de corrección')
        check(item('#error_duration').textContent.includes(es ? 'Indica cuántas horas' : 'Specify how many hours'),
              'La corrección del turno no tiene un mensaje concreto')
      }
      for (const [key, value] of Object.entries({
        origin:'Sede', issued_on:'2030-01-17', validity:'2030', currency:'EUR', services:'Sala'
      })) type(item('#answer_' + key), value)

      const passage = mode => {
        const current = [...doc.querySelectorAll('[data-passage-unit]')].filter(el => el.checkVisibility())
        const text = mode === 'shift' ?
          (es ? 'La página 2 indica que el turno de dos horas cuesta 30 EUR y que se puede reservar una sola hora por 15 EUR' :
                'Page 2 says that a two-hour session costs EUR 30 and that you can book a single hour for EUR 15') :
          mode === 'hour' ? (es ? 'La página 2 fija la tarifa en 15 EUR por hora' : 'Page 2 sets the rate at EUR 15 per hour') :
          (es ? 'el precio de la unidad elegida' : 'price for your chosen unit')
        check(current.length === 1 && current[0].dataset.passageUnit === mode &&
              current[0].innerText.includes(text), 'Ejemplo de contexto de otra unidad')
      }
      const initial = hourRetry || badAmount ? 'hour' : invalidBook ? 'shift' : ''
      passage(initial)
      function exampleFor(mode) {
        const session = es ? ['Turno', '30,00', 'Precio por turno'] : ['Session', '30.00', 'Price per session']
        const hourly = es ? ['Hora', '15,00', 'Precio por hora'] : ['Hour', '15.00', 'Hourly price']
        const [label, exampleAmount, title] = mode === 'hour' ? hourly : session
        check(prices[0].textContent === label && prices[1].textContent === exampleAmount &&
              price.textContent === title && info.every(el => el.checkVisibility() !== (mode === 'hour')),
              'El ejemplo y el precio no corresponden a la unidad ' + mode)
      }
      if (initial) exampleFor(initial)
      for (const scale of [100, 200]) {
        doc.documentElement.style.fontSize = scale + '%'
        check([...form.querySelectorAll('.billing-choices label')].every(el => el.getBoundingClientRect().height >= 44)
              && doc.documentElement.scrollWidth <= win.innerWidth + 1, 'Unidad ilegible al ' + scale + '%')
      }
      doc.documentElement.style.removeProperty('font-size')
      if (!test.js) {
        const apply = item('[name=select_unit]')
        check(!apply.checkVisibility() && apply.formNoValidate && amount.checkVisibility() === Boolean(initial) &&
              data().get('amount_unit') === initial, 'Importe sin unidad aplicada')
        if (initial) {
          check(amount.getAttribute('aria-required') === 'true' || amount.required, 'No se indica que falta el importe')
          type(amount, '31,20')
          for (const field of fields) type(field, initial === 'shift' ? '2' : '')
          check(form.checkValidity() && data(button).get('answer_amount') === '31,20',
                'No se puede publicar sin JavaScript')
        }
        choose('answer_billing_unit', initial === 'shift' ? 'hour' : 'shift')
        check(apply.checkVisibility() && data(apply).get('select_unit') === '1' &&
              !amount.checkVisibility() && data(apply).get('amount_unit') === initial,
              'El cambio sin JavaScript no separa los importes')
        if (initial)
          check(data(apply).getAll('answer_amount').join() === '31,20', 'No se conserva el importe previo al aplicar')
        for (const scale of [100, 200]) {
          doc.documentElement.style.fontSize = scale + '%'
          check(apply.getBoundingClientRect().height >= 44 && doc.documentElement.scrollWidth <= win.innerWidth + 1,
                'Aplicar unidad inaccesible al ' + scale + '%')
        }
        doc.documentElement.style.removeProperty('font-size')
        check(summary.checkVisibility() && item('.answer-example dd').checkVisibility() &&
              [...info, ...prices, item('#passage-hint')].every(field => !field.checkVisibility()),
              'Al cambiar de unidad se pierde el documento o queda un precio de la unidad anterior')
        type(amount, '')
        check(amount.checkValidity(), 'Un importe oculto y vacío bloquea el cambio de unidad')
        return {count}
      }
      check(!data(button).has('amount_unit') && amount.disabled === !initial, 'Importe sin unidad elegida')
      if (initial === 'hour') type(amount, '16.75')
      choose('answer_billing_unit', 'shift')
      check(amount.value === (invalidBook ? '36,40' : ''), 'El turno heredó el importe por hora')
      missing(amount, es ? 'Indica el importe' : 'Enter the amount')
      type(amount, '31,20')
      check(unit.checkValidity() && fields.every(f => f.checkVisibility()), 'Un turno requiere duración y regla')
      if (hourRetry)
        check(fields[0].value === '2,5' && fields[1].value === 'Se cobra el turno completo.' &&
              !alert.checkVisibility() && fields.every(f => !f.hasAttribute('aria-describedby')) &&
              !doc.querySelector('[data-session-field] .error'), 'Se perdió el turno o tiene un aviso de hora')
      missing(fields[0], es ? 'Indica cuántas horas' : 'Specify how many hours')
      missing(fields[1], es ? 'Aclara si se puede' : 'Specify whether you can book')
      check(!form.checkValidity(), 'Turno incompleto permitido en el navegador')
      type(fields[0], '2,5')
      type(fields[1], 'Se cobra el turno completo.')
      check(form.checkValidity(), 'Turno completo marcado como erróneo')
      const original = data()
      const saved = {hour: initial === 'hour' ? '16.75' : '', shift:'31,20'}
      for (const mode of ['hour', 'shift', 'hour']) {
        choose('answer_billing_unit', mode)
        const hour = mode === 'hour'
        passage(mode)
        check(amount.value === saved[mode] && fields.every(f => hour ?
              !f.value && !f.defaultValue : f.value === original.get(f.name)),
              'La unidad alteró el importe o el borrador del turno')
        if (hour) {
          if (!saved.hour) check(!form.checkValidity(), 'Se aceptaría una hora sin importe')
          type(amount, '15.25')
          saved.hour = '15.25'
        }
        for (const submitter of [button, switcher]) {
          const sent = data(submitter)
          check(sent.get('answer_billing_unit') === mode && sent.getAll('answer_amount').length === 1 &&
                sent.get('answer_amount') === saved[mode] &&
                ![...sent.values()].includes(hour ? saved.shift : saved.hour) &&
                sent.get('answer_currency') === 'EUR' && sent.get('contribution_id') === original.get('contribution_id'),
                'El envío mezcla las unidades o pierde la clave')
          check(fields.every(f => hour ? !sent.has(f.name) : sent.get(f.name) === original.get(f.name)),
                'Datos del turno incorrectos al publicar o traducir')
        }
        check(fields.every(f => f.checkVisibility() !== hour && f.required !== hour && f.disabled === hour),
              'Campos de turno en la unidad equivocada')
        exampleFor(mode)
        if (hour && alert)
          check(!alert.checkVisibility() && !form.hasAttribute('aria-describedby'), 'Se anuncia un aviso inactivo')
      }
      summary.click()
      check(!example.open && !item('.answer-example dd').checkVisibility(), 'El ejemplo no se puede volver a plegar')
    }
    check(form.checkValidity() && data(button).get('citation') === link.value &&
          data(switcher).get('passage') === 'Ficha 7', 'El formulario corregido no conserva el borrador')
    check(doc.documentElement.scrollWidth <= win.innerWidth + 1, 'Desbordamiento horizontal')
    return {count}
  } catch (error) {
    return {count, error: error.message}
  }
}
