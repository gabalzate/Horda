"""Vista 21 en Firefox sin conexión. SQLite, salas y lecturas de ensayo."""
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from pruebas.correccion_case import exercise as correction
from pruebas.formularios_visual import MARK, POLICY, firefox, public_page
from pruebas.observatorio_case import sample
from pruebas.portal_case import check, client, setup
from pruebas.salas import populate


def samples(root):
    from django.contrib.auth import get_user_model
    from servidor.administracion.models import Project
    from servidor.investigacion.acciones import timeline

    rooms = {label: Project.objects.get(pk=url.split("/")[2])
             for label, url in populate(root, participation=True, review=True) if label in ("rest", "mcp")}
    browser = client()
    admin = get_user_model().objects.get()
    browser.force_login(admin)
    pages = {}

    def save(phase, project, **query):
        for lang in ("es", "en"):
            page = browser.get(f"/gestion/p/{project.pk}/", query, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual(page.status_code, 200)
            pages[phase, lang] = public_page(page, lang)

    room = rooms["mcp"]
    last = timeline(room.pk).get(kind="admin.resources")
    save("empty", room, hasta=last.sequence - 1)
    save("mcp", room)
    save("rest", rooms["rest"])
    sample(room, admin, reading_id="parcial", start=last.occurred_at, complete=False,
           storage=dict(quota_mib=1000, used_mib=750, growth_mib_day=10), cpu_percent=37, ram_mib=0)
    save("partial", room, desde=last.sequence)
    sample(room, admin, reading_id="cero", charges=[], cpu_percent=0, ram_mib=512,
           storage=dict(quota_mib=1000, used_mib=0, own_mib=0, growth_mib_day=0))
    save("zero", room)
    sample(room, admin, reading_id="ausente", charges=None, complete=False,
           storage=dict(quota_mib=None, used_mib=None))
    save("unknown", room)
    sample(room, admin, reading_id="exceso", source="F-" + "x" * 254, cpu_percent=100, ram_mib=4096,
           charges=[dict(ref="R" * 128, basis="B" * 512, category="backups", cents=2**53-1)],
           storage=dict(quota_mib=1000, used_mib=1050, own_mib=650))
    save("over", room)
    reports = []
    project, _, _ = correction(admin=admin, on_confirmed=lambda p: reports.append(sample(p, admin)))
    cut = reports[0]["cut"]
    save("confirmed", project, hasta=cut)
    save("reopened", project, desde=cut)
    date = reports[0]["resources"]["at"].date().isoformat()
    save("days", project, fecha_desde=date, fecha_hasta=date)
    return pages


def report(pages, path):
    tests = {}
    with path.open("w", encoding="utf-8") as out:
        print('<!doctype html><html lang="es"><meta charset="utf-8">', POLICY,
              '<title>La Horda · Infraestructura</title><style>iframe{display:block;border:0}</style>', file=out)
        for (phase, lang), page in pages.items():
            for width in (320, 390, 768, 1366):
                title = f"{phase} · {lang} · {width}"
                tests[title] = dict(js=False)
                print(f'<iframe title="{title}" width="{width}" height="844" data-lang="{lang}" '
                      f'data-phase="{phase}" sandbox="allow-same-origin" srcdoc="{escape(page)}"></iframe>', file=out)
        print("""
<script>
addEventListener('load', () => {
  for (const frame of document.querySelectorAll('iframe')) {
    const d = frame.contentDocument, width = Number(frame.width), phase = frame.dataset.phase
    const all = sel => [...d.querySelectorAll(sel)]
    const get = sel => d.querySelector(sel)
    const rect = el => el.getBoundingClientRect()
    let count = 0, error, scale, open
    function expect(ok,label) {
      count++
      if (!ok) throw new Error(label+' · '+scale+'% · '+open)
    }
    try {
      expect(d.documentElement.lang === frame.dataset.lang, 'Idioma')
      const cards = all('#infraestructura > section')
      expect(cards.length === 2, 'Dos tarjetas')
      for (const card of cards) expect(card.querySelector('h2').id === card.getAttribute('aria-labelledby'),'Título')
      const bar = get('#espacio progress')
      const expected = {rest:[500,625], partial:[750,1000], zero:[0,1000], over:[1000,1000],
                        confirmed:[8000,10000], reopened:[8000,10000], days:[8000,10000]}[phase]
      expect(!!expected === !!bar,'Disponibilidad de barra')
      if (bar) expect(bar.value === expected[0] && bar.max === expected[1] && bar.getAttribute('aria-label'),'Barra')
      expect(!!get('#unknown-quota') === ['mcp','unknown'].includes(phase), 'Cuota')
      expect(!!get('#cost-mismatch') === ['reopened','days'].includes(phase), 'Periodos')
      expect(all('#cost-average li').length === (phase === 'confirmed' ? 0 :
             ['empty','partial','unknown'].includes(phase) ? 2 : 1), 'Motivos')
      const history = get('#resource-history')
      expect(!!history === ['partial','zero','unknown','over'].includes(phase), 'Historial')
      for (scale of [100,200]) for (open of (history ? [false,true] : [false])) {
        d.documentElement.style.fontSize = scale+'%'
        if (history) history.open = open
        const [space,cost] = cards.map(rect)
        expect(d.documentElement.scrollWidth <= d.documentElement.clientWidth, 'Ancho de página')
        expect(cost.left-space.right >= 23.9 || cost.top-space.bottom >= 23.9, 'Separación entre tarjetas')
        if (width === 1366 && scale === 100) expect(cost.left > space.right, 'Columnas en escritorio')
        if (width <= 390) expect(cost.top > space.bottom, 'Orden en móvil')
        expect(rect(get('#fondo')).top - Math.max(space.bottom,cost.bottom) >= 35.9, 'Fondo separado')
        for (const node of all('#infraestructura,#infraestructura :is(section,h2,h3,p,ul,ol,li,dl,dt,dd,div,details,summary,progress,a)')) {
          if (!open && node.closest('details') && !node.matches('summary,details')) continue
          const box = rect(node)
          if (!box.width) continue
          expect(box.left >= 0 && box.right <= width+.1 && node.scrollWidth <= node.clientWidth+1,
                 'Desborde '+node.tagName+' '+node.className+' '+node.textContent.trim().slice(0,30))
          if (node.matches('summary,a')) {
            expect(box.height >= 44,'Área de interacción')
            node.focus()
            expect(d.activeElement === node,'Foco de historial '+node.tagName+' '+d.activeElement.tagName)
          }
        }
        for (const card of cards) {
          const boxes = [...card.children].map(rect)
          for (let i=1; i<boxes.length; i++) expect(boxes[i].top-boxes[i-1].bottom>=17.9,'Margen entre grupos')
        }
        for (const value of all('.resource-figure strong:not(.pending)')) {
          const foot = value.closest('section').querySelector('.resource-source')
          const size = node => parseFloat(d.defaultView.getComputedStyle(node).fontSize)
          expect(size(value) >= 2*size(foot),'Jerarquía')
        }
        for (const row of all('.resource-facts > div')) {
          if (!open && row.closest('details')) continue
          const [label,value] = [...row.children].map(rect)
          if (!value.width) continue
          expect(value.left-label.right >= 13.9 || value.top-label.bottom >= 3.9,'Concepto e importe')
          if (row.closest('#cost-lines') && scale === 100)
            expect(Math.abs(rect(row).right-value.right)<.1 && value.left>label.right,'Euros alineados')
        }
      }
    } catch (e) { error = String(e) }
    window.dump('""" + MARK + """'+JSON.stringify({id:frame.title,count,error})+'\\n')
  }
})
</script></html>""", file=out)
    return tests


if __name__ == "__main__":
    with TemporaryDirectory(prefix="la-horda-infraestructura-") as directory:
        root = Path(directory)
        setup(root)
        path = root / "infraestructura.html"
        tests = report(samples(root), path)
        firefox(root, path, tests)
        print("Vista 21 · ES/EN · 320, 390, 768 y 1366 px · texto al 100 y al 200 %")
