// El servidor incluye este control solo en el presente. Sin JavaScript queda el canal completo.
(() => {
  const list = document.getElementById('mensajes')
  const panel = list.closest('details')
  // Los mensajes que llegan después de abrir la página usan el mismo enlace por sesión.
  const credits = new Map([...document.querySelectorAll('#relevo li > a')].map(link =>
    [link.getAttribute('href').split('#')[0], '#' + link.parentElement.id]))
  const disputes = panel.querySelector('.channel-disputes')
  const follow = document.getElementById('seguir')
  const jump = document.getElementById('final-canal')
  const badge = jump.querySelector('span')
  const error = document.getElementById('error-canal')
  const notice = document.getElementById('cambio-debate')
  const reloadDebate = document.createElement('a')
  reloadDebate.href = '#debate'
  reloadDebate.textContent = notice.textContent
  let timer, pending, unread = 0
  let resumedFrom = null
  let pendingDisputes = null
  let pendingSummary = null

  function atEnd() {
    return list.scrollHeight - list.scrollTop - list.clientHeight <= 2
  }

  function count(value) {
    unread = value
    badge.textContent = value ? '+' + value : ''
  }

  // Durante la carga el fragmento puede estar en la URL antes de que exista :target.
  function linkedPost() {
    if (!location.hash) return null
    const post = document.getElementById(location.hash.slice(1))
    if (post?.parentElement === list && post.classList.contains('post')) return post
    return list.querySelector('.post:target')
  }

  function reveal(post) {
    if (!post) return
    if (!panel.open) panel.open = true
    const box = post.getBoundingClientRect(), view = list.getBoundingClientRect()
    if (box.top < Math.max(0, view.top) || box.top + 44 > Math.min(innerHeight, view.bottom)) {
      post.scrollIntoView({block:'start', inline:'nearest'})
    }
  }

  // Conservar la posición de la cita al mostrar los controles. Si ya se lee
  // el debate, medir el borde inferior del canal, incluyendo las disputas.
  function keepPosition(change) {
    if (!panel.open || !window.scrollY) return change()
    const below = panel.getBoundingClientRect().bottom <= 0
    const anchor = below ? panel : linkedPost()
    const edge = below ? 'bottom' : 'top'
    const before = anchor?.getBoundingClientRect()[edge]
    change()
    if (!anchor) return
    // Corregir únicamente lo que no haya compensado el navegador.
    const shift = anchor.getBoundingClientRect()[edge] - before
    if (Math.abs(shift) >= 1) window.scrollBy(0, shift)
  }

  // Al recargar se puede recuperar la página sin recuperar la lista.
  // Guardar solo la primera publicación visible y su posición en el canal.
  function rememberPosition() {
    if (!panel.open || location.hash.startsWith('#publicacion-')) return
    const state = history.state
    if (state !== null && Object.getPrototypeOf(state) !== Object.prototype) return
    const top = list.getBoundingClientRect().top
    for (const post of list.children) {
      const box = post.getBoundingClientRect()
      if (!post.id || box.bottom <= top) continue
      const channelPosition = {updates:list.dataset.updates, id:post.id, offset:box.top - top}
      try {
        history.replaceState({...state, channelPosition}, '')
      } catch {
        // El seguimiento también funciona si el navegador limita el historial.
      }
      break
    }
  }

  function restorePosition(event) {
    if (event.persisted || !panel.open || list.scrollTop || location.hash.startsWith('#publicacion-')) return
    const saved = history.state?.channelPosition
    if (saved?.updates !== list.dataset.updates || !Number.isFinite(saved.offset)) return
    const post = document.getElementById(saved.id)
    if (post?.parentElement !== list) return
    list.scrollTop = post.getBoundingClientRect().top - list.getBoundingClientRect().top - saved.offset
  }

  // El original puede abrirse desde Red, Seguimiento o el historial del navegador.
  // A veces ya cabe entero al final, sin producir ningún evento de desplazamiento.
  function readingPost() {
    const selection = document.getSelection()
    return (location.hash !== resumedFrom && linkedPost()) ||
           document.activeElement?.closest('.post, .channel-disputes') ||
           (selection && !selection.isCollapsed && selection.containsNode(list, true))
  }

  function resume() {
    resumedFrom = location.hash
    count(0)
  }

  // Cada lote trae el resumen completo. Conservar solo el último y esperar
  // a que el lector salga de sus enlaces antes de sustituirlos.
  function updateDisputes() {
    if (!pendingDisputes || disputes.contains(document.activeElement)) return
    disputes.replaceChildren(...pendingDisputes.childNodes)
    pendingDisputes = null
  }

  // La síntesis enlaza también propuestas fuera del par. Una ronda recién
  // revelada requiere cargar los originales antes de ofrecer esos enlaces.
  function updateSummary() {
    if (!pendingSummary) return
    const current = document.getElementById('sintesis-debate')
    const jumps = pendingSummary.querySelectorAll('a[href^="#"]')
    if (!current || [...jumps].some(a => !document.getElementById(a.hash.slice(1)))) {
      // En planificación aún no hay debate. El salto requiere recargar
      // la pregunta una vez que llegue el primer resumen de la ronda.
      if (notice.hidden) notice.replaceChildren(reloadDebate)
      notice.hidden = false
      return
    }
    if (current.contains(document.activeElement)) return
    if (!current.isEqualNode(pendingSummary)) {
      current.replaceChildren(...pendingSummary.childNodes)
      document.getElementById('aviso-acuerdo').hidden =
        current.querySelector('.convergence').dataset.grado !== 'sin_evaluar'
    }
    pendingSummary = null
  }

  function append(html) {
    const doc = new DOMParser().parseFromString(html, 'text/html')
    const incoming = doc.getElementById('mensajes')
    const posts = [...incoming.children]
    const last = posts.at(-1)
    const summary = doc.querySelector('.channel-disputes')
    // Una respuesta repetida, parcial o de otra versión no debe mover el cursor.
    if (incoming.dataset.updates !== list.dataset.updates || !summary ||
        !incoming.dataset.cursor || BigInt(incoming.dataset.cursor) <= BigInt(list.dataset.cursor) ||
        Number(incoming.dataset.count) !== Number(list.dataset.count) + posts.length) {
      throw new Error()
    }
    const fragment = location.hash
    let destination = null
    let previousNumber = BigInt(list.dataset.cursor)
    for (const post of posts) {
      const number = BigInt(post.dataset.sequence)
      if (number <= previousNumber || post.id !== 'publicacion-' + number) throw new Error()
      if (fragment !== resumedFrom && fragment === '#' + post.id) destination = post
      const tracking = post.querySelector('a.follow-up')
      const anchor = credits.get(tracking?.getAttribute('href'))
      if (anchor) tracking.setAttribute('href', anchor)
      if (list.dataset.pair && tracking && !anchor) {
        tracking.setAttribute('href', tracking.getAttribute('href') + '?' + list.dataset.pair + '#' + post.id)
      }
      previousNumber = number
    }
    if (previousNumber > BigInt(incoming.dataset.cursor)) throw new Error()
    // El incremento solo conoce la versión. Conservar el par validado en los enlaces locales
    // que ya llevan la consulta del mensaje, el agente o la solicitud de esta pregunta.
    if (list.dataset.pair) {
      for (const link of doc.querySelectorAll('a.speaker, a.request-link, .source-line a[href^="/fuentes/"]')) {
        const [path, target] = link.getAttribute('href').split('#')
        if (path.includes('?')) link.setAttribute('href', path + '&' + list.dataset.pair + (target ? '#' + target : ''))
      }
    }
    // Una apertura recibida en vivo necesita recargar la ronda antes de enlazar su síntesis.
    if (!document.getElementById('sintesis-debate')) {
      for (const link of doc.querySelectorAll('.objection-status .summary-return')) link.remove()
    }
    const speaker = last?.querySelector('.speaker').textContent
    const time = last?.querySelector('time').dataset.clock
    const advance = last && !destination && atEnd() && !readingPost()
    keepPosition(() => {
      if (last) {
        list.querySelector('.empty')?.remove()
        list.append(...posts)
        document.querySelector('#actividad-canal span').textContent = time + ' · ' + speaker
      }
      list.dataset.cursor = incoming.dataset.cursor
      list.dataset.count = incoming.dataset.count
      list.dataset.summary = incoming.dataset.summary
      document.getElementById('contador-canal').textContent = incoming.dataset.summary
      const total = document.getElementById('total-canal')
      if (total) total.textContent = incoming.dataset.count
      pendingDisputes = disputes.isEqualNode(summary) ? null : summary
      updateDisputes()
      for (const status of doc.querySelectorAll('body > .objection-status')) {
        document.getElementById(status.id)?.replaceWith(status)
      }
      pendingSummary = doc.getElementById('sintesis-debate')
      updateSummary()
    })
    if (destination) {
      // Insertar el nodo no vuelve a resolver :target. Repetir el salto en
      // la misma entrada y restituir su estado si el navegador lo borró.
      if (!destination.matches(':target')) {
        const state = history.state
        location.replace(location.href)
        if (state !== null && history.state === null) history.replaceState(state, '')
      }
      reveal(destination)
    } else if (advance) list.scrollTop = list.scrollHeight
    // Al caber la lista entera no se emite scroll para limpiar el aviso.
    count(advance ? 0 : unread + posts.length)
  }

  async function refresh() {
    const controller = new AbortController()
    pending = controller
    const cursor = list.dataset.cursor
    try {
      const response = await fetch(list.dataset.updates + '?despues=' + cursor, {
        signal:controller.signal, mode:'same-origin', redirect:'error', cache:'no-store'
      })
      if (response.status !== 204) {
        if (!response.ok || response.headers.get('Content-Language') !== document.documentElement.lang) {
          throw new Error()
        }
        const html = await response.text()
        if (pending === controller) append(html)
      }
    } catch {
      if (pending !== controller) return
      follow.setAttribute('aria-pressed', 'false')
      keepPosition(() => { error.hidden = false })
      return
    } finally {
      if (pending === controller) pending = null
    }
    if (!controller.signal.aborted) timer = setTimeout(refresh, 10000)
  }

  function sync() {
    clearTimeout(timer)
    pending?.abort()
    pending = null
    if (follow.getAttribute('aria-pressed') === 'true' && panel.open && !document.hidden) refresh()
  }

  follow.addEventListener('click', () => {
    if (!error.hidden) keepPosition(() => { error.hidden = true })
    follow.setAttribute('aria-pressed', follow.getAttribute('aria-pressed') !== 'true')
    sync()
  })
  jump.addEventListener('click', () => {
    list.scrollTop = list.scrollHeight
    resume()
  })
  // Volver a la misma cita no dispara hashchange.
  document.addEventListener('click', event => {
    if (event.target.closest('a[href^="#publicacion-"]')) resumedFrom = null
  })
  window.addEventListener('hashchange', () => {
    if (resumedFrom === location.hash) return
    resumedFrom = null
    reveal(linkedPost())
  })
  list.addEventListener('scroll', () => {
    if (unread && atEnd() && list.scrollTop > 0 && !readingPost()) resume()
  })
  list.addEventListener('scrollend', rememberPosition)
  window.addEventListener('pageshow', restorePosition)
  disputes.addEventListener('focusout', event => {
    if (!disputes.contains(event.relatedTarget)) queueMicrotask(() => keepPosition(updateDisputes))
  })
  reloadDebate.addEventListener('click', event => {
    event.preventDefault()
    location.hash = 'debate'
    location.reload()
  })
  document.addEventListener('focusout', event => {
    if (pendingSummary && event.target.closest('#sintesis-debate')) queueMicrotask(updateSummary)
  })
  document.querySelector('form.language')?.addEventListener('formdata', ({formData}) => {
    const target = linkedPost()
    const next = formData.get('next')
    if (target && next) formData.set('next', next.split('#')[0] + '#' + target.id)
  })
  panel.addEventListener('toggle', sync)
  document.addEventListener('visibilitychange', sync)
  keepPosition(() => {
    follow.parentElement.hidden = false
    document.getElementById('guia-canal').hidden = false
  })
  reveal(linkedPost())
})()
