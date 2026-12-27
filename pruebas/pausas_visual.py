"""Vista 23. Comprobar la sección administrativa renderizada en Firefox sin conexión."""
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from pruebas.formularios_visual import MARK, POLICY, WIDTHS, firefox, public_page
from pruebas.pause_case import exercise
from pruebas.portal_case import check, setup


def samples():
    pages = {}

    def save(phase, lang, response):
        check.assertIn("no-store", response.headers["Cache-Control"])
        pages[phase, lang] = public_page(response, lang)

    exercise(save)
    return pages


def report(pages, path):
    tests = {}
    with path.open("w", encoding="utf-8") as out:
        print('<!doctype html><meta charset="utf-8">', POLICY, '<style>iframe{display:block;border:0}</style>', file=out)
        for (phase, lang), html in pages.items():
            for width in WIDTHS:
                name = f"{phase}/{lang}/{width}"
                tests[name] = dict(js=False)
                print(f'<iframe title="{name}" width="{width}" height="844" sandbox="allow-same-origin" '
                      f'srcdoc="{escape(html)}"></iframe>', file=out)
        print("""
<script>
addEventListener('load', () => {
  for (const frame of document.querySelectorAll('iframe')) {
    const d = frame.contentDocument, [phase, lang, width] = frame.title.split('/')
    const root = d.getElementById('pauses'), es = lang === 'es'
    const all = selector => [...root.querySelectorAll(selector)]
    const one = selector => root.querySelector(selector)
    const rect = node => node.getBoundingClientRect()
    let count = 0, error
    function expect(ok, label) {
      count++
      if (!ok) throw new Error(label)
    }
    try {
      expect(d.documentElement.lang === lang && frame.contentWindow.innerWidth === +width,'Idioma y ancho')
      const finished = phase === 'finalizada'
      const historical = ['historica','vencio-en-pausa','reanudada','finalizada'].includes(phase)
      const paused = ['doble','en-pausa','vencio-en-pausa','otra-pausa'].includes(phase)
      const conflict = ['vencio-activa','vencio-en-pausa','doble','sin-motivo','otra-pausa','cambio-idioma'].includes(phase)
      const reason = one('textarea')
      expect(!!one('[role=alert]') === conflict,'Aviso de conflicto')
      expect(!!one('.pause-context') === historical,'Corte histórico')
      if (finished) {
        expect(!one('form') && !one('button') && !reason,'Finalización sin acción')
        expect(one('[data-state=finished]').textContent === (es ? 'Proyecto finalizado' : 'Project finished'),'Cierre')
      } else {
        expect(reason.required && reason.labels[0].htmlFor === reason.id,'Motivo obligatorio')
        expect(one('#pause-now span').dataset.state === (paused ? 'paused' : 'active'),'Estado actual')
        expect(one('button[name=action]').value === (paused ? 'resume' : 'pause'),'Acción')
        const form = reason.form, confirm = one('button[name=action]')
        const data = new frame.contentWindow.FormData(form, confirm)
        expect(form.method === 'post' && data.getAll('action').length === 1 && !data.has('language') &&
               data.get('action') === confirm.value, 'Solo se confirma la acción elegida')
        expect(data.getAll('reason').length === 1 && data.get('reason') === reason.value, 'Motivo único e íntegro')
        if (reason.value) {
          const draft = reason.value
          for (const [key,value] of data)
            expect(key === 'reason' || !String(value).includes(draft), 'Sin copia en otro campo')
          for (const el of d.querySelectorAll('a[href],form[action]')) {
            const url = el.getAttribute('href') || el.getAttribute('action') || ''
            expect(!url.includes(draft) && !decodeURIComponent(url.replaceAll('+',' ')).includes(draft),
                   'Motivo fuera de los enlaces y destinos')
          }
          for (const button of d.querySelectorAll('button')) {
            const refs = (button.getAttribute('aria-labelledby') || '').split(' ')
            const labels = refs.map(id => d.getElementById(id)?.textContent || '').join(' ')
            for (const value of [labels,button.textContent,button.getAttribute('aria-label') || ''])
              expect(!value.includes(draft), 'Motivo fuera del nombre del botón')
          }
        }
        expect(!!one('#pause-scope') === historical,'Alcance de la acción')
        for (const id of one('button').getAttribute('aria-describedby').split(' '))
          expect(d.getElementById(id).textContent.trim(),'Estado accesible')
        expect(all('.pause-totals strong').length === 2,'Tareas y agentes')
        const headings = all('.pause-effects h3').map(h => h.textContent).join('/')
        expect(headings === (paused ? (es ? 'Se reanuda/Se mantiene' : 'What resumes/What stays the same')
                                    : (es ? 'Se detiene/Sigue disponible' : 'What stops/What remains available')),
               'Efectos traducidos')
        if (phase === 'vencio-en-pausa')
          expect(reason.value === 'Plaza <vencida> & revisión' &&
                 one('[role=alert]').textContent.includes(es ? 'confirma de nuevo' : 'confirm again'),'Reconfirmación')
        if (['cambio-idioma','vencio-en-pausa','vencio-activa'].includes(phase)) {
          const change = d.querySelector('button[name=language]')
          expect(change.form === reason.form && change.formNoValidate, 'Idioma del formulario pendiente')
          const language = new frame.contentWindow.FormData(reason.form, change)
          expect(change !== confirm && !language.has('action') && language.getAll('reason').length === 1 &&
                 language.get('reason') === reason.value, 'Traducción sin confirmar')
          expect(reason.form.method === 'post' && !decodeURIComponent(reason.form.action).includes(reason.value),
                 'Motivo fuera de la URL')
        } else if (conflict) {
          const change = d.querySelector('button[name=language]')
          const data = new frame.contentWindow.FormData(change.form, change)
          expect(change.form.hidden && change.form !== reason.form && data.has('pause_notice') &&
                 !data.has('reason') && !data.has('action'), 'Traducción de aviso separado de la acción')
        }
        if (phase === 'cambio-idioma')
          expect(reason.value === 'Turno <nuevo> & idioma' && one('.pause-totals strong').textContent === '1' &&
                 one('[role=alert]').textContent.includes(es ? 'confirma de nuevo' : 'confirm again'), 'Previsión nueva')
        if (phase === 'otra-pausa') {
          const last = one('.pause-history [data-action=pause]')
          expect(!reason.value && !root.textContent.includes('Motivo de la pausa anterior') &&
                 one('form a[href^="#intervencion-"]').hash === '#'+last.id, 'Se reanuda la nueva pausa')
        }
        if (phase === 'doble') expect(!reason.value && !root.textContent.includes('Motivo descartado'),'Doble envío')
        if (phase === 'historica') {
          expect(one('.pause-context [data-state]').dataset.state === 'paused','Estado al corte')
          expect(one('.pause-totals strong').textContent === '0' &&
                 one('.pause-history').textContent.includes(es ? '1 tarea pendiente' : '1 pending task'),
                 'Carga actual y al intervenir')
        }
      }
      for (const a of all('a[href^="#intervencion-"]')) {
        const target = d.getElementById(a.hash.slice(1))
        expect(target && target.tabIndex === -1,'Destino del enlace')
        const item = a.closest('li')
        if (item) expect(target.querySelector('a').hash === '#' + item.id,'Enlace recíproco')
      }
      for (const scale of [100,200]) {
        d.documentElement.style.fontSize = scale+'%'
        for (const open of [false,true]) {
          for (const detail of all('details')) detail.open = open
          expect(d.documentElement.scrollWidth <= d.documentElement.clientWidth,'Ancho de página '+scale)
          for (const node of all('section,aside,form,div,p,dl,dt,dd,li,summary,button,a,label,textarea,h2,h3,.tag')) {
            const r = rect(node)
            if (!r.width) continue
            expect(r.left >= 0 && r.right <= +width+.1 && node.scrollWidth <= node.clientWidth+1,
                   'Desborde '+scale+' '+node.tagName+' '+node.className+' '+node.textContent.trim().slice(0,32))
            if (node.matches('summary,a,button,textarea')) expect(r.height >= 44,'Tamaño del control '+node.tagName)
          }
          for (const group of [root,...all('.pause-totals,.pause-effects')]) {
            const [a,b] = [...group.children].map(rect)
            expect(Math.max(b.left-a.right,b.top-a.bottom) >= (group === root ? 23.9 : 15.9),'Separación de cuadros')
          }
          for (const dt of all('dt')) {
            const a = rect(dt), b = rect(dt.nextElementSibling)
            if (a.width) expect(a.right <= b.left || a.bottom <= b.top,'Recuento superpuesto')
          }
        }
      }
    } catch (e) { error = String(e) }
    window.dump('""" + MARK + """'+JSON.stringify({id:frame.title,count,error})+'\\n')
  }
})
</script>""", file=out)
    return tests


if __name__ == "__main__":
    with TemporaryDirectory(prefix="la-horda-pausas-") as directory:
        root = Path(directory)
        setup(root)
        path = root / "pausas.html"
        tests = report(samples(), path)
        check.assertEqual(len(tests), 12 * 2 * len(WIDTHS))
        firefox(root, path, tests)
        print("Vista 23 · ES/EN · 320, 390, 768 y 1366 px · texto al 100 y al 200 %")
