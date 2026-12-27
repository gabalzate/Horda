"""I15. La vista 03 recibe la apertura y la validación sin recargar el debate."""
from html import escape
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from pruebas.ayuda_rama_case import exercise
from pruebas.formularios_visual import MARK, POLICY, WIDTHS, firefox, public_page
from pruebas.portal_case import setup


def report(samples, path):
    tests = {}
    with path.open("w", encoding="utf-8") as out:
        print('<!doctype html><html lang="es"><meta charset="utf-8">', POLICY,
              '<title>La Horda · Ayuda del canal</title><style>iframe{display:block;border:0}</style>', file=out)
        for lang, sample in samples.items():
            updates = json.dumps(sample["updates"]).replace("<", "\\u003c")
            fixture = f"""<script>
const replies = {updates}
window.fetch = async url => {{
  const stream = document.getElementById('mensajes')
  const cursor = stream.dataset.cursor
  if (url !== stream.dataset.updates + '?despues=' + cursor || !replies[cursor]) throw new Error()
  return {{status:200, ok:true, text:async () => replies[cursor], headers:new Headers({{'Content-Language':'{lang}'}})}}
}}
</script>"""
            for phase in ("initial", "current"):
                page = public_page(sample[phase], lang).replace("</head>", fixture + "</head>", 1)
                for width in WIDTHS:
                    title = f"{phase} · {lang} · {width}"
                    tests[title] = dict(js=True)
                    print(f'<iframe title="{title}" width="{width}" height="844" data-phase="{phase}" '
                          f'data-post="{sample["number"]}" srcdoc="{escape(page)}"></iframe>', file=out)
        print("""
<script>
addEventListener('load', async () => {
  for (const frame of document.querySelectorAll('iframe')) {
    const d = frame.contentDocument, w = frame.contentWindow, n = frame.dataset.post
    const follow = d.getElementById('seguir'), stream = d.getElementById('mensajes')
    const post = d.getElementById('publicacion-' + n), original = stream.children.length
    const request = () => post.querySelector('a.request-link')
    let count = 0, error
    function expect(ok, label) {
      count++
      if (!ok) throw new Error(label)
    }
    async function refresh() {
      const before = stream.dataset.cursor
      follow.click()
      await w.Promise.resolve()
      await w.Promise.resolve()
      expect(BigInt(stream.dataset.cursor) > BigInt(before), 'Corte del canal')
      expect(stream.children.length === original, 'Publicaciones sin duplicados')
      expect(d.getElementById('estado-' + n).dataset.estado === 'pendiente', 'Estado de la objeción')
      follow.click()
    }
    try {
      const targets = []
      if (frame.dataset.phase === 'initial') {
        expect(!request(), 'Antes de pedir ayuda')
        await refresh()
        expect(stream.dataset.pair && request().getAttribute('href').endsWith(
          '&' + stream.dataset.pair + '#solicitud-H04'), 'Apertura en el par seleccionado')
      } else {
        const back = d.querySelector('#solicitud-H04 a[href$="#publicacion-' + n + '"]')
        expect(!!back && request().getAttribute('href') === '#solicitud-H04', 'Ida y vuelta')
        targets.push(back)
      }
      targets.push(request())
      for (const scale of [100, 200]) {
        d.documentElement.style.fontSize = scale + '%'
        expect(d.documentElement.scrollWidth <= d.documentElement.clientWidth, 'Ancho de página')
        for (const link of targets) {
          link.focus()
          expect(d.activeElement === link, 'Foco')
          const box = link.getBoundingClientRect()
          expect(box.width > 0 && box.left >= 0 && box.right <= Number(frame.width) + .1, 'Ancho del enlace')
        }
      }
      await refresh()
      expect(!request(), 'Validación sin enlace pendiente')
    } catch (e) { error = String(e) }
    window.dump('""" + MARK + """' + JSON.stringify({id:frame.title,count,error}) + '\\n')
  }
})
</script></html>""", file=out)
    return tests


if __name__ == "__main__":
    with TemporaryDirectory(prefix="la-horda-ayuda-rama-") as scratch:
        root = Path(scratch)
        setup(root)
        page = root / "ayuda.html"
        firefox(root, page, report(exercise(), page))
