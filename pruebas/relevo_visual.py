"""Vistas 02, 03 y 20 en Firefox local. Simular un sondeo con una respuesta real de Django."""
import argparse
from html import escape
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from pruebas.formularios_visual import MARK, POLICY, WIDTHS, firefox, public_page
from pruebas.portal_case import check, setup
from pruebas.relevo_portal_case import exercise


def poll_script(sample, lang):
    """Atender una sola consulta del canal. La política de la página impide las conexiones."""
    batch = json.dumps(sample["batch"]).replace("<", "\\u003c")
    endpoint = json.dumps(sample["updates"] + "?despues=" + sample["cursor"])
    return f"""<script>
window.fetch = async url => {{
  if (url !== {endpoint} || window.queried) throw new Error()
  window.queried = true
  return {{status:200, ok:true, text:async () => {batch}, headers:new Headers({{'Content-Language':'{lang}'}})}}
}}
</script>"""


def report(samples, path):
    tests = {}
    with path.open("w", encoding="utf-8") as out:
        print('<!doctype html><html lang="es"><meta charset="utf-8">', POLICY,
              '<title>La Horda · Avance y relevo</title>', file=out)
        for lang, sample in samples.items():
            sections = [("avances", "panel"), ("relevo", "leaf")]
            phase = "pause" if "paused" in sample else "live"
            if phase == "pause":
                sections.extend([("ficha", "paused"), ("canal", "paused")])
            for section, key in sections:
                html = public_page(sample[key], lang)
                if key == "leaf" and "batch" in sample:
                    html = html.replace("</head>", poll_script(sample, lang) + "</head>", 1)
                for width in WIDTHS:
                    title = f"{section} · {lang} · {width}"
                    tests[title] = dict(js=True)
                    print(f'<iframe title="{title}" width="{width}" height="844" data-section="{section}" '
                          f'data-lang="{lang}" data-phase="{phase}" '
                          f'srcdoc="{escape(html)}"></iframe>', file=out)
        print("""
<script>
addEventListener('load', async () => {
  for (const frame of document.querySelectorAll('iframe')) {
    const d = frame.contentDocument, w = frame.contentWindow, width = Number(frame.width)
    const section = frame.dataset.section, block = d.getElementById(section)
    const all = sel => [...d.querySelectorAll(sel)]
    let count = 0, error, scale
    function expect(ok, label) {
      count++
      if (!ok) throw new Error(label + ' · ' + scale + '%')
    }
    try {
      expect(d.documentElement.lang === frame.dataset.lang, 'Idioma')
      expect(!!block, 'Bloque')
      const credits = all('#relevo li > a')
      expect(credits.length === (section === 'relevo' ? 2 : 0), 'Créditos')
      if (frame.dataset.phase === 'pause') {
        if (section === 'avances') expect(block.querySelector('a')?.hash === '#ficha', 'Enlace antes del relevo')
        else if (section === 'relevo') {
          expect(credits[0].href !== credits[1].href && credits.every(a => a.hash === '#entregas'), 'Seguimientos')
          expect(d.querySelector('#ficha a[href="#relevo"]'), 'Enlace tras la segunda entrega')
        } else {
          const label = frame.dataset.lang === 'es' ? 'Proyecto en pausa' : 'Project paused'
          expect(d.body.innerText.includes(label) && !d.getElementById('relevo'), 'Aviso durante la pausa')
        }
      }
      for (scale of [100, 200]) {
        d.documentElement.style.fontSize = scale + '%'
        expect(d.documentElement.scrollWidth <= d.documentElement.clientWidth, 'Página')
        for (const node of [block, ...block.querySelectorAll('*')]) {
          const box = node.getBoundingClientRect()
          if (!box.width) continue
          expect(box.left >= 0 && box.right <= width + .1 && (!node.clientWidth || node.scrollWidth <= node.clientWidth + 1),
                 'Desborde ' + node.tagName + ' ' + node.className)
        }
        for (const a of block.querySelectorAll('a')) {
          if (!a.getClientRects().length && a.closest('details:not([open])')) continue
          a.focus()
          expect(d.activeElement === a, 'Foco')
          if (credits.length) expect(a.getBoundingClientRect().height >= 44, 'Alto del enlace')
        }
      }
      const form = d.querySelector('form.language')
      for (const target of [block, ...credits.map(a => a.parentElement)]) {
        w.location.hash = '#' + target.id
        expect(new w.FormData(form).get('next').endsWith('#' + target.id), 'Idioma ' + target.id)
      }
      if (credits.length && frame.dataset.phase === 'live') {
        const follow = d.getElementById('seguir')
        expect(!w.queried && all('#mensajes > li').length === 1, 'Canal inicial')
        follow.click()
        await w.Promise.resolve()
        await w.Promise.resolve()
        expect(w.queried && all('#mensajes > li').length === 2, 'Lectura incremental')
        const links = all('#mensajes a.follow-up')
        expect(links.length === 2 && links.every(a => a.getAttribute('href') === '#relevo-2'), 'Destinos')
        for (const credit of credits) {
          const url = credit.getAttribute('href').split('#')[0]
          expect(all('a').filter(a => a.getAttribute('href')?.startsWith(url)).length === 1, 'Enlace único')
        }
        follow.click()
      }
    } catch (e) { error = String(e) }
    window.dump('""" + MARK + """' + JSON.stringify({id:frame.title,count,error}) + '\\n')
  }
})
</script></html>""", file=out)
    return tests


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pausa", action="store_true", help="Reiniciar la demostración durante el relevo")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="la-horda-relevo-") as scratch:
        root = Path(scratch)
        if args.pausa:
            from pruebas.pausa_relevo_case import exercise as paused_exercise
            samples = paused_exercise(root)
        else:
            setup(root)
            samples = exercise(root)
        path = root / "relevo.html"
        cases = report(samples, path)
        check.assertEqual(len(cases), (8 if args.pausa else 4) * len(WIDTHS))
        firefox(root, path, cases)
