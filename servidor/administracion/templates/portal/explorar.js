// La selección, las relaciones y el corte proceden del HTML. Solo mover el plano.
(() => {
  const map = document.querySelector('#mapa .map')
  const plane = map.querySelector('.map-plane')
  const svg = plane.querySelector('svg')
  const focus = plane.querySelector('[data-group=focus] .node')
  const controls = document.querySelector('#mapa .map-controls')
  const scales = [65, 80, 100, 125, 150, 175, 200]
  let level = scales.indexOf(100)

  function draw() {
    const bounds = plane.getBoundingClientRect()
    const center = focus.getBoundingClientRect()
    svg.setAttribute('viewBox', '0 0 ' + bounds.width + ' ' + bounds.height)
    const paths = []
    // Repartir las flechas de cada columna a lo largo del borde del foco.
    for (const column of plane.querySelectorAll('.map-column')) {
      if (column.contains(focus)) continue
      const nodes = column.querySelectorAll('.node')
      nodes.forEach((node, index) => {
        const card = node.getBoundingClientRect()
        const left = card.left < center.left
        const port = center.top + center.height * (index + 1) / (nodes.length + 1)
        const other = card.top + card.height / 2
        const x = (left ? card.right : center.right) - bounds.left
        const y = (left ? other : port) - bounds.top
        const end = (left ? center.left : card.left) - bounds.left
        const target = (left ? port : other) - bounds.top
        const mid = (x + end) / 2
        const path = document.createElementNS(svg.namespaceURI, 'path')
        let line = `M${x} ${y} C${mid} ${y} ${mid} ${target} ${end} ${target}`
        // Una punta para la espera y dos para el uso disponible, incluso sin color.
        if (node.dataset.edge !== 'branch') line += 'm-8 -5 l8 5 -8 5'
        if (node.dataset.edge === 'available') line += 'm-6 -10 l8 5 -8 5'
        path.setAttribute('d', line)
        path.setAttribute('class', 'edge-' + node.dataset.edge)
        paths.push(path)
      })
    }
    svg.replaceChildren(...paths)
  }

  function centerOn(node) {
    const frame = map.getBoundingClientRect()
    const rect = node.getBoundingClientRect()
    map.scrollBy(rect.left - frame.left + (rect.width - map.clientWidth) / 2,
                 rect.top - frame.top + (rect.height - map.clientHeight) / 2)
  }

  function zoom(step, anchor = focus) {
    level = step ? Math.max(0, Math.min(scales.length - 1, level + step)) : scales.indexOf(100)
    plane.style.zoom = scales[level] + '%'
    controls.querySelector('output').textContent = scales[level] + ' %'
    controls.querySelector('[data-step="-1"]').disabled = level === 0
    controls.querySelector('[data-step="1"]').disabled = level === scales.length - 1
    draw()
    centerOn(anchor)
  }

  controls.hidden = false
  document.querySelector('#map-guide span').hidden = false
  for (const button of controls.querySelectorAll('button')) {
    button.addEventListener('click', () => zoom(Number(button.dataset.step)))
  }
  map.addEventListener('keydown', event => {
    if (event.ctrlKey || event.altKey || event.metaKey) return
    switch (event.key) {
      case 'ArrowLeft': map.scrollBy(-80, 0); break
      case 'ArrowRight': map.scrollBy(80, 0); break
      case 'ArrowUp': map.scrollBy(0, -80); break
      case 'ArrowDown': map.scrollBy(0, 80); break
      case '+': case '=': case '-':
        zoom(event.key === '-' ? -1 : 1, event.target.closest('.node') || focus)
        break
      case 'Home': case '0': map.focus({preventScroll:true}); zoom(0); break
      default: return
    }
    event.preventDefault()
  })

  // El tacto usa el desplazamiento nativo. Distinguir arrastre de clic en un enlace.
  let drag
  map.addEventListener('dragstart', event => event.preventDefault())
  map.addEventListener('pointerdown', event => {
    if (event.pointerType !== 'mouse' || event.button !== 0) return
    drag = {id:event.pointerId, x:event.clientX, y:event.clientY, left:map.scrollLeft, top:map.scrollTop}
  })
  map.addEventListener('pointermove', event => {
    if (!drag || drag.id !== event.pointerId || !(event.buttons & 1)) return
    const x = drag.x - event.clientX
    const y = drag.y - event.clientY
    if (!map.hasPointerCapture(drag.id)) {
      if (Math.hypot(x, y) < 5) return
      map.setPointerCapture(drag.id)
      map.classList.add('panning')
    }
    map.scrollTo(drag.left + x, drag.top + y)
  })
  function stop() {
    drag = null
    map.classList.remove('panning')
  }
  map.addEventListener('pointerup', stop)
  map.addEventListener('pointercancel', stop)
  map.addEventListener('lostpointercapture', stop)
  map.classList.add('interactive')
  new ResizeObserver(draw).observe(plane)
  zoom(0)
})()
