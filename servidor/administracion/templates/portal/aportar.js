// Sin JavaScript, el formulario conserva los campos y el servidor los valida.
(() => {
  const form = document.getElementById('contribution')
  if (!form?.elements.contribution_id) return  // Solicitud cerrada, solo lectura.
  // El POST de idioma y los errores reconstruyen la página. Pasar los valores
  // desactivados al mismo borrador en esta pestaña, sin añadirlos al POST.
  const key = 'la-horda:aporte-inactivo'
  const id = form.elements.contribution_id.value
  const path = window.location.pathname
  let draft
  try {
    const saved = JSON.parse(window.sessionStorage.getItem(key))
    if (id && saved?.id === id && saved.path === path) {
      draft = saved
      window.sessionStorage.removeItem(key)
    }
  } catch {
    // Con almacenamiento bloqueado sigue funcionando el formulario normal.
  }
  const alias = form.elements.public_credit
  const report = form.elements.monthly_report
  const email = form.elements.report_email
  email.type = 'email'
  const example = document.querySelector('.answer-example')
  const price = form.querySelector('[data-price]')
  const initialPrice = price?.textContent
  const summary = document.getElementById('contribution-error')
  const sessionFields = form.querySelectorAll('[data-session-field] textarea')
  const inactive = {}
  const amount = form.elements.answer_amount
  const amountError = document.getElementById('error_amount')
  const initialUnit = form.querySelector('[name=answer_billing_unit]:checked')?.value
  let unit = initialUnit

  // Un borrador antiguo puede incluir campos de turno al elegir hora.
  // Con JavaScript ya no se envían. Al volver a turno el aviso tampoco aplica.
  for (const warning of form.querySelectorAll('[data-hourly-error]')) {
    const input = warning.parentElement.querySelector('textarea')
    input.removeAttribute('aria-invalid')
    input.removeAttribute('aria-describedby')
    summary?.querySelector('a[href="#' + input.id + '"]')?.remove()
    warning.remove()
  }

  // El idioma del navegador puede ser distinto del elegido para el formulario.
  form.addEventListener('invalid', ({target}) => {
    if (target.validity.valueMissing && target.dataset.required)
      target.setCustomValidity(target.dataset.required)
    else if (target.validity.typeMismatch && target.dataset.mismatch)
      target.setCustomValidity(target.dataset.mismatch)
  }, true)
  form.addEventListener('input', ({target}) => {
    if (target.type === 'radio') {
      for (const option of form.elements)
        if (option.name === target.name && option.type === 'radio') option.setCustomValidity('')
    } else {
      target.setCustomValidity('')
      if (target === amount && amountError) refresh()
    }
  })

  function forgetContact() {
    const contact = email.value.trim().toLowerCase()
    if (contact.includes('@')) for (const [name, value] of Object.entries(inactive))
      if (value.toLowerCase().includes(contact)) delete inactive[name]
  }

  // Conservar el borrador fuera del DOM hasta que se vuelva a elegir la opción.
  // defaultValue también puede contener el dato de una respuesta anterior.
  function setActive(input, active) {
    input.disabled = !active
    input.required = active
    const link = summary?.querySelector('a[href="#' + input.id + '"]')
    if (link) link.hidden = !active || !input.hasAttribute('aria-invalid')
    if (active) {
      if (!input.value && inactive[input.name]) input.value = inactive[input.name]
      delete inactive[input.name]
    } else {
      // El correo retirado nunca pertenece al borrador inactivo.
      if (input !== email && input.value) inactive[input.name] = input.value
      if (input === email) {
        forgetContact()
        input.removeAttribute('aria-invalid')
        input.setAttribute('aria-describedby', 'report-hint')
      }
      input.value = ''
      input.defaultValue = ''
      input.setCustomValidity('')
    }
  }

  function billing() {
    if (!price && !sessionFields.length) return
    const mode = form.querySelector('[name=answer_billing_unit]:checked')?.value
    if (amount) {
      // Un único control viaja al servidor. No deducir ni copiar precios entre unidades.
      if (unit !== mode) {
        if (unit && amount.value) inactive[unit] = amount.value
        amount.value = inactive[mode] ?? ''
        delete inactive[mode]
        amount.setCustomValidity('')
        unit = mode
      }
      amount.disabled = !mode
      amount.required = Boolean(mode)
      if (amountError) {
        const relevant = mode === initialUnit && amount.value === amount.defaultValue
        amountError.hidden = !relevant
        if (relevant) {
          amount.setAttribute('aria-invalid', 'true')
          amount.setAttribute('aria-describedby', amountError.id)
        } else {
          amount.removeAttribute('aria-invalid')
          amount.removeAttribute('aria-describedby')
        }
        const link = summary?.querySelector('a[href="#answer_amount"]')
        if (link) link.hidden = !relevant
      }
    }
    for (const hint of form.querySelectorAll('[data-passage-unit]'))
      hint.hidden = hint.dataset.passageUnit !== (mode ?? '')
    if (price) price.textContent = mode === 'hour' ? price.dataset.hour :
                                   mode === 'shift' ? price.dataset.session : initialPrice
    for (const value of example?.querySelectorAll('dd[data-hour]') ?? [])
      value.textContent = mode === 'hour' ? value.dataset.hour : value.dataset.session
    for (const item of example?.querySelectorAll('[data-session-example]') ?? [])
      item.hidden = mode === 'hour'

    for (const input of sessionFields) {
      setActive(input, mode === 'shift')
      input.closest('[data-session-field]').hidden = input.disabled
    }
  }

  if (example) {
    const instructions = example.parentElement
    const narrow = window.matchMedia('(max-width:850px)')
    function positionExample() {
      if (narrow.matches) form.prepend(example)
      else instructions.append(example)
      example.open = !narrow.matches
    }
    narrow.addEventListener('change', positionExample)
    positionExample()
  }

  const conditional = [alias, email].filter(input => input.hasAttribute('aria-invalid'))
  function refresh() {
    setActive(alias, form.querySelector('#credit-named').checked)
    setActive(email, report.checked)
    billing()
    // Una respuesta puede reunir varios errores además del alias o el correo.
    if (summary && (conditional.length || amountError || summary.querySelector('[data-field-summary]'))) {
      const activeError = conditional.some(input => !input.disabled && input.hasAttribute('aria-invalid')) ||
                          summary.querySelector('a:not([hidden]), [data-form-error]')
      summary.hidden = !activeError
      if (summary.hidden) form.removeAttribute('aria-describedby')
      else form.setAttribute('aria-describedby', summary.id)
    }
  }
  form.addEventListener('change', refresh)
  form.addEventListener('reset', () => queueMicrotask(() => {
    for (const name of Object.keys(inactive)) delete inactive[name]
    unit = initialUnit
    refresh()
  }))
  window.addEventListener('pageshow', refresh)
  refresh()

  if (draft) {
    for (const input of [alias, ...sessionFields]) {
      const value = draft.values?.[input.name]
      if (input.disabled && !inactive[input.name] && typeof value === 'string' && value.length <= input.maxLength)
        inactive[input.name] = value
    }
    if (amount) for (const mode of ['hour', 'shift']) {
      const value = draft.values?.[mode]
      if (mode !== unit && typeof value === 'string' && value.length <= amount.maxLength)
        inactive[mode] = value
    }
  }
  form.addEventListener('submit', () => {
    try {
      forgetContact()
      if (id && Object.keys(inactive).length)
        window.sessionStorage.setItem(key, JSON.stringify({id, path, values: inactive}))
      else if (JSON.parse(window.sessionStorage.getItem(key))?.id === id)
        window.sessionStorage.removeItem(key)
    } catch {
      // La falta de espacio no debe impedir publicar ni cambiar de idioma.
    }
  })
})()
