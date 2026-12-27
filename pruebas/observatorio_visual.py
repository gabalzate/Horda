"""Vista 20. Geometría de los cortes reales de SQLite en Firefox sin conexión."""
from datetime import timedelta
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.db import transaction
from django.shortcuts import render
from django.utils.translation import get_language

from pruebas.formularios_visual import MARK, POLICY, firefox, public_page
from pruebas.observatorio_case import approve_quote
from pruebas.portal_case import administrator, check, setup
from pruebas.salas import examples


def long_labels(request, template, context, **options):
    """Solo cambia la longitud del texto. Los cortes y permisos proceden del ensayo."""
    title = ("Cotización anual del campus" if get_language() == "es" else "Annual campus quote") + " · " + "X" * 120
    root = context["project"].root
    if getattr(root, "translation", None):
        root.translation = title
    else:
        root.text = title
    context["board"]["start"]["label"] += " · " + title
    for cause in context["board"].get("causes", ()):
        cause["source"]["title"] = title
    return render(request, template, context, **options)


def samples():
    browser, admin = administrator()
    full, project = examples(admin=admin)
    pages = {}

    def save(phase, room, params):
        for lang in ("es", "en"):
            page = browser.get(f"/gestion/p/{room.pk}/", dict(params, consumo="semana"),
                               HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual(page.status_code, 200)
            pages[phase, lang] = public_page(page, lang)

    for phase, uses in (("zero", ()), ("partial", ("P23",))):
        with transaction.atomic():
            partial = approve_quote(project, uses=uses)
            with patch("servidor.administracion.vistas.render", long_labels):
                save(phase, project, dict(desde=46, hasta=partial.sequence))
            transaction.set_rollback(True)
    review = approve_quote(project)
    check.assertEqual(review.sequence, 49)
    day = review.occurred_at.date()
    phases = [(phase, room, {"desde": start, "hasta": end}) for phase, room, start, end in (
        ("empty", project, 0, 0), ("tree", project, 0, 35), ("links", project, 35, 38),
        ("open", project, 0, 46), ("same", project, 46, 46), ("private", project, 46, 48), ("accepted", project, 46, 49),
        ("today", project, 0, ""), ("other", full, 0, ""),
    )]
    for phase, room, params in phases:
        save(phase, room, params)
    with patch("servidor.administracion.vistas.render", long_labels):
        save("complete", project, dict(desde=46, hasta=49))
        save("invalid-milestones", project, dict(desde=49, hasta=46))
        save("invalid-days", project, dict(fecha_desde=day.isoformat(), fecha_hasta=(day - timedelta(days=1)).isoformat()))
    return pages


def report(pages, path):
    tests = {}
    with path.open("w", encoding="utf-8") as out:
        print('<!doctype html><html lang="es"><meta charset="utf-8">', POLICY,
              '<title>La Horda · Actividad y bloqueos</title><style>iframe{display:block;border:0}</style>', file=out)
        for (phase, lang), page in pages.items():
            widths = (320, 390) if phase in ("zero", "partial", "complete") else (320, 390, 768, 1366)
            for width in widths:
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
    const rect = el => el.getBoundingClientRect()
    let count = 0, error, scale, open
    function expect(ok,label) {
      count++
      if (!ok) throw new Error(label+' · '+scale+'% · '+open)
    }
    try {
      expect(d.documentElement.lang === frame.dataset.lang, 'Idioma')
      const cards = all('.obs-counts>div'), chart = d.querySelector('.obs-chart')
      const invalid = phase.startsWith('invalid-'), days = phase === 'invalid-days'
      const allowed = {zero:0,partial:1,complete:2,accepted:2}[phase]
      expect(!frame.sandbox.contains('allow-scripts'), 'Sin scripts en el panel')
      if (invalid || ['zero','partial','complete'].includes(phase))
        expect(d.querySelector('.obs-project').textContent.includes('X'.repeat(120)), 'Título de prueba')
      if (invalid) {
        // Aviso local: sin cifras del periodo, con el selector abierto y el foco en el inicio.
        expect(!cards.length && !chart, 'Sin periodo calculado')
        expect(d.querySelector('.obs-tools details').open, 'Selector abierto')
        const notice = d.getElementById(days ? 'error-fechas' : 'error-hitos')
        expect(notice?.getAttribute('role') === 'alert' && !!notice.textContent.trim(), 'Aviso local')
        expect(all('#error-hitos,#error-fechas').length === 1, 'Un solo aviso')
        const focus = all('.obs [autofocus]')
        expect(focus.length === 1 && focus[0].name === (days ? 'fecha_desde' : 'desde'), 'Inicio enfocado')
        const marked = all('.obs [aria-invalid=true]')
        const other = d.querySelector(days ? '.obs-milestones' : '.period')
        expect(other && other !== notice.closest('form') && !other.querySelector('[autofocus],[aria-invalid]'),
               'El segundo formulario queda libre de marcas')
        const pair = all(days ? '.period input[type=date]' : '.obs-pick input:checked')
        const linked = all('[aria-describedby~="'+notice.id+'"]')
        expect(pair.length === 2 && marked.length === 2 && linked.length === 2 && pair.includes(focus[0]), 'Pareja y foco')
        for (const input of pair) {
          expect(input.form === notice.closest('form') && marked.includes(input) && linked.includes(input),
                 'Solo el formulario corregible se asocia al aviso')
          expect(notice.textContent.includes(days ? input.value : '#'+input.value), 'Valor en el aviso')
          const ids = (days ? '' : 'hito-'+input.value+' ')+notice.id
          expect(input.getAttribute('aria-describedby') === ids, 'Orden de la descripción')
          for (const id of ids.split(' '))
            expect(all('[id="'+id+'"]').length === 1 && !!d.getElementById(id).textContent.trim(),
                   'Referencia única con descripción')
        }
        if (days) expect(all('.obs .period input[type=date]').every(i => i.value), 'Fechas conservadas')
      } else {
        expect(cards.length === 4 && all('.obs-totals>div').length === 4,'Indicadores')
        expect(!d.querySelector('#error-hitos,#error-fechas,[aria-invalid="true"],.obs [autofocus]'), 'Sin error ni foco')
        const curves = all('.obs-atomic,.obs-confirmed')
        expect(curves.length === 2, 'Dos curvas')
        expect(curves[1].getAttribute('stroke-dasharray') === '8 5', 'Confirmadas en trazo discontinuo')
        for (const curve of curves) {
          expect(!/nan|inf/i.test(curve.getAttribute('d')), 'Coordenadas')
          expect(curve.getTotalLength() >= 447.9,'Curva')
          expect(curve.getBBox().width <= 449 && curve.getBBox().height <= 116.1,'Escala')
        }
        expect(!!chart.querySelector('title') && !!d.querySelector('.obs-data table'), 'Descripción')
      }
      if (phase === 'open' || allowed !== undefined) {
        expect(all('#causa-P17 .obs-branch').length === 2, 'Dos ramas')
        const uses = all('#causa-P17 .obs-head .obs-good')
        const text = frame.dataset.lang === 'es' ? 'Respuesta validada · '+allowed+' de 2 usos autorizados'
                                                : 'Response validated · '+allowed+' of 2 uses authorized'
        expect(phase === 'open' ? !uses.length : uses.length === 1 && uses[0].textContent.trim() === text,
               'Usos vigentes en este corte')
        expect(all('.obs-switch a[aria-current]').length === 1,'Periodo activo')
        expect(all('#causa-P17 .obs-status.obs-good').length === (allowed ? 1 : 0), 'Estado')
        const waiting = d.querySelector('#causa-P17 [data-question=P31]')
        expect(waiting.querySelector('.obs-wait') && waiting.textContent.includes('P30'), 'P31 espera a P30')
      }
      for (scale of [100,200]) for (open of [false,true]) {
        d.documentElement.style.fontSize = scale+'%'
        for (const item of all('.obs details')) item.open = open
        expect(d.documentElement.scrollWidth <= d.documentElement.clientWidth,'Ancho de la página')
        for (const node of all('.obs,.obs :is(article,section,form,fieldset,dl,dt,dd,div,p,h1,h2,h3,h4,table,button,summary,input)')) {
          const box = rect(node)
          if (!box.width) continue
          expect(box.left >= 0 && box.right <= width+.1 && node.scrollWidth <= node.clientWidth+1,
                 'Desborde '+node.tagName+' '+node.className+' '+node.textContent.trim().slice(0,32))
        }
        for (const card of cards) {
          const label = rect(card.querySelector('dt')), value = rect(card.querySelector('.obs-value'))
          expect(value.top-label.bottom >= 5.9, 'Cifra y etiqueta')
        }
        for (const group of all('.obs-counts,.obs-panels,.obs-branches')) {
          const boxes = [...group.children].map(rect)
          for (let i=1; i<boxes.length; i++) {
            const a=boxes[i-1], b=boxes[i]
            expect(b.left-a.right >= 9.9 || b.top-a.bottom >= 9.9, 'Tarjetas superpuestas')
          }
        }
        if (open) for (const input of all('.obs-pick input')) {
          const area = rect(input.parentElement)
          expect(area.width >= 44 && area.height >= 44,'Área de hito')
        }
        if (open) {
          for (const input of all('.obs-pick input:checked,.obs .period input[type=date]')) {
            input.focus()
            expect(d.activeElement === input, 'Foco del selector')
            if (input.type === 'radio')
              expect(!!d.getElementById(input.getAttribute('aria-describedby').split(' ')[0])?.textContent.trim(), 'Nombre del hito')
          }
          if (invalid) {
            const target = d.querySelector('.obs [autofocus]'), box = rect(target)
            target.focus()
            expect(d.activeElement === target && box.width > 0 && box.height > 0, 'Foco del aviso')
            const notice = rect(d.querySelector('.obs [role=alert]'))
            const controls = rect(days ? target.parentElement : d.querySelector('.obs-picks'))
            expect(notice.left >= 0 && notice.right <= width+.1 && notice.bottom <= controls.top,
                   'Aviso dentro del ancho, antes de los controles')
          }
        }
        if (chart) expect(rect(chart).width > 215, 'Ancho del gráfico')
      }
    } catch (e) { error = String(e) }
    window.dump('""" + MARK + """'+JSON.stringify({id:frame.title,count,error})+'\\n')
  }
})
</script></html>""", file=out)
    return tests


if __name__ == "__main__":
    with TemporaryDirectory(prefix="la-horda-actividad-") as directory:
        root = Path(directory)
        setup(root)
        path = root / "actividad.html"
        cases = report(samples(), path)
        firefox(root, path, cases)
        print("Vista 20 · ES/EN · 320, 390, 768 y 1366 px · texto al 100 y al 200 %")
