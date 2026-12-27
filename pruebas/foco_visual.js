// La captura sin ventana activa puede omitir :focus-visible. Conservar la cascada
// de la página, incluidas las excepciones del componente y las reglas de medios.
function probeFocus(doc, controls, expect, scroll = false) {
  const win = doc.defaultView
  const changed = new Map()
  function extend(rules) {
    for (const rule of rules) {
      if (rule.cssRules) extend(rule.cssRules)
      const selector = rule.selectorText
      if (!selector?.includes(':focus-visible')) continue
      changed.set(rule, selector)
      rule.selectorText = selector + ', ' + selector.replaceAll(':focus-visible', '[data-probe]')
    }
  }
  const top = win.scrollY
  try {
    for (const sheet of doc.styleSheets) extend(sheet.cssRules)
    expect([...changed.values()].includes(':focus-visible'), 'Falta la regla de foco visible')
    for (const control of controls) {
      const name = control.outerHTML.slice(0, 65)
      control.setAttribute('data-probe', '')
      try {
        control.focus({preventScroll:!scroll})
        const css = win.getComputedStyle(control)
        expect(control.tabIndex >= 0 && doc.activeElement === control &&
               control.checkVisibility({opacityProperty:true, visibilityProperty:true}),
               'Control sin foco o fuera de la tabulación · ' + name)
        const width = parseFloat(css.outlineWidth), offset = parseFloat(css.outlineOffset)
        const inside = control.matches('#canal .messages a') && offset <= -width &&
          ['Top', 'Right', 'Bottom', 'Left'].every(side => parseFloat(css['padding' + side]) >= 3 - offset)
        expect(css.outlineStyle === 'solid' && width >= 3 && (offset >= 3 || inside) &&
               css.outlineColor === 'rgb(173, 255, 223)', 'Contorno insuficiente · ' + name)
        if (!scroll) continue
        const rect = control.getBoundingClientRect(), reach = width + offset
        for (let box = control.parentElement; box && box !== doc.body; box = box.parentElement) {
          const clip = win.getComputedStyle(box)
          if (clip.overflowX === 'visible' && clip.overflowY === 'visible') continue
          const bounds = box.getBoundingClientRect()
          const left = bounds.left + box.clientLeft, start = bounds.top + box.clientTop
          expect(rect.left - reach >= left - 1 && rect.right + reach <= left + box.clientWidth + 1 &&
                 rect.top - reach >= start - 1 && rect.bottom + reach <= start + box.clientHeight + 1,
                 'Contorno recortado en ' + (box.id || box.className) + ' · ' + name)
        }
      } finally {
        control.removeAttribute('data-probe')
      }
    }
  } finally {
    for (const [rule, selector] of changed) rule.selectorText = selector
    doc.activeElement?.blur()
    if (scroll) win.scrollTo(0, top)
  }
}

function emit(id, count, errors) {
  if (window.dump) window.dump(marker + JSON.stringify({id, count, error:errors.join(' · ')}) + '\n')
}
