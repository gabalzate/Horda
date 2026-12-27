"""Generar una copia local de la portada de La Horda sin cargar salas ni tarifas.

La opción --regresion añade las vistas 02–12 del ensayo automatizado.
"""
from argparse import ArgumentParser
from contextlib import redirect_stdout
from html import escape
from io import StringIO
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

from django.test.html import parse_html

from pruebas.idioma_case import elements
from pruebas.portal_case import check, setup
from pruebas.revision_publica_case import exercise, public_home


VIEWS = (
    ("Portada", ""),
    ("Mapa de P17 en el corte de H04", "mapa"),
    ("Conversación pública y debate de P1", "canal"),
    ("Anexo citado por Río", "original"),
    ("Seguimiento de Río", "colaboracion"),
    ("Colaboración con una fuente", ""),
    ("Biblioteca al publicarse el hallazgo", ""),
    ("Hallazgo de P31", ""),
    ("Solicitud de intervención H04", "solicitud-H04"),
    ("Respuesta por turno", "contribution"),
    ("Seguimiento público de la cotización", "estado"),
    ("Resultados publicados y edición 1.0", "aviso-tarifa"),
)


def snapshot(html, anchor):
    """Conservar el aspecto del HTML y los saltos internos, sin acciones ni datos de envío."""
    html = re.sub(r"<script\b[^>]*>.*?</script>", "", html, flags=re.S)
    # Las ayudas emergentes de lectura son controles nativos, sin envío ni scripts.
    html = re.sub(r'<button\b(?![^>]*\b(?:popovertarget=|disabled\b))', '<button disabled', html)
    html = re.sub(r'<input\b[^>]*type="(?:submit|hidden)"[^>]*>', "", html)
    html = re.sub(r'\s(?:data-updates|formaction)="[^"]*"', "", html)
    html = re.sub(r'\s(?:href|action)="(?!#)[^"]*"', ' aria-disabled="true"', html)
    html = re.sub(r'\sautofocus\b', '', html)
    html = re.sub(r'<(input|textarea|select)\b(?![^>]*\bdisabled\b)', r'<\1 disabled', html)
    page = parse_html(html)
    if anchor:
        check.assertEqual(len(list(elements(page, id=anchor))), 1, anchor)
    check.assertNotRegex(html, r'csrfmiddlewaretoken|name="(?:ticket|contribution_id|review|token|request_uid)"|<script\b')
    for link in elements(page, "a"):
        address = dict(link.attributes).get("href")
        if address:
            check.assertTrue(address.startswith("#"))
            check.assertEqual(len(list(elements(page, id=address[1:]))), 1, address)
    return html


def render(pages):
    views = VIEWS if (2, "es") in pages else VIEWS[:1]
    title = "Prueba de regresión 01–12" if len(views) > 1 else "Portada pública"
    gallery(title, dict(enumerate(views, 1)), pages)


def gallery(title, views, pages):
    """Compartir los controles de lectura sin mezclar las muestras de cada recorrido."""
    check.assertEqual(set(pages), {(key, lang) for key in views for lang in ("es", "en")})
    print("""<!doctype html><html lang="es"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';
 script-src 'unsafe-inline'; frame-src 'self' about:; form-action 'none'; base-uri 'none'">
<title>La Horda · """ + title + """</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#f4f7f6;background:#090b0c;font:1rem/1.4 system-ui}
main{height:100dvh;display:flex;flex-direction:column;container-type:inline-size}
header{background:#172021;padding:8px 12px;display:flex;flex-wrap:wrap;gap:6px 16px;align-items:center}
strong{color:#73f5c5}select{font:inherit;color:inherit;background:#0c1213;padding:0 .5em;min-width:0;
 height:44px;border-radius:6px;border:1px solid #6b8783}
select:focus-visible{outline:2px solid #73f5c5;outline-offset:2px}
label{min-width:0;display:flex;gap:6px;align-items:center}
label:first-of-type{flex:1 1 20rem}#view{width:100%}
p{font-size:.875rem;margin:0;color:#d2dede}
@container(max-width:670px){
  header{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));font-size:.875rem;gap:6px 12px}
  strong,label:first-of-type,p{grid-column:1/-1}
  p{font-size:.8rem}select{flex:1}
}
iframe{width:100%;min-height:0;flex:1;border:0;margin:auto}
</style>
<main><header>
<strong>La Horda · """ + title + """</strong>
<label>Vista <select id="view">""")
    for key, (label, anchor) in views.items():
        code = str(key).zfill(2)
        print(f'<option value="{code}" data-anchor="{anchor}">{code} · {escape(label)}</option>')
    print("""</select></label>
<label>Idioma <select id="lang"><option value="es">Español</option><option value="en" lang="en">English</option></select></label>
<label>Ancho <select id="size"><option value="100%">Disponible</option><option>1366px</option><option>768px</option><option>390px</option><option>320px</option></select></label>
<p>Datos ficticios · Solo lectura · Sin envíos</p>
</header>
""")
    for number, (key, (label, anchor)) in enumerate(views.items(), 1):
        for lang in ("es", "en"):
            html = snapshot(pages[key, lang], anchor)
            title = f"{str(key).zfill(2)} · {label} · {lang}"
            hidden = "" if (number, lang) == (1, "es") else " hidden"
            print(f'<iframe sandbox="allow-same-origin" id="v{number}-{lang}" title="{escape(title)}"'
                  f'{hidden} srcdoc="{escape(html)}"></iframe>')
    print("""</main>
<script>
const view = document.querySelector('#view'), lang = document.querySelector('#lang')
const size = document.querySelector('#size')
function show() {
  const target = document.getElementById('v' + (view.selectedIndex + 1) + '-' + lang.value)
  for (const frame of document.querySelectorAll('iframe')) frame.hidden = frame !== target
  target.style.maxWidth = size.value
  const anchor = view.selectedOptions[0].dataset.anchor
  const section = target.contentDocument.getElementById(anchor)
  if (section) {
    // El documento oculto conserva las medidas del ancho anterior.
    // Resolver el tamaño del marco visible antes de medir el destino.
    target.getBoundingClientRect()
    section.scrollIntoView({behavior:'instant', block:'start'})
  }
}
function locate() {
  const [key, language] = location.hash.slice(1).split('-')
  if ([...view.options].some(option => option.value === key)) view.value = key
  if (language === 'es' || language === 'en') lang.value = language
  show()
}
view.onchange = lang.onchange = () => {
  show()
  history.replaceState(null, '', '#' + view.value + '-' + lang.value)
}
size.onchange = show
addEventListener('hashchange', locate)
addEventListener('load', () => {
  for (const frame of document.querySelectorAll('iframe')) {
    const doc = frame.contentDocument
    doc.addEventListener('click', event => {
      const link = event.target.closest('a[href]')
      if (!link) return
      event.preventDefault()
      doc.getElementById(link.hash.slice(1))?.scrollIntoView()
    })
  }
  locate()
})
</script></html>""")


def verify(root, html, total):
    """Probar los controles de la copia local sin incluir el ensayo en el archivo de lectura."""
    from pruebas.formularios_visual import MARK, firefox

    tests = {f"{n}-{lang}-{width}": dict(js=True)
             for n in range(1, total + 1) for lang in ("es", "en") for width in (1366, 768, 390, 320)}
    script = """
addEventListener('load', () => {
  for (const width of [1366, 768, 390, 320]) {
    size.value = width + 'px'
    document.querySelector('main').style.width = width + 'px'
    for (let n = 1; n <= view.length; n++) for (const language of ['es', 'en']) {
      view.selectedIndex = n - 1
      lang.value = language
      // Un cambio real de URL por destino. Los otros tamaños solo redimensionan
      // el marco, sin saturar el límite del navegador para el historial local.
      if (width === 1366) {
        view.dispatchEvent(new Event('change'))
        view.selectedIndex = 0
        lang.value = 'es'
        locate()
      } else size.dispatchEvent(new Event('change'))
      let count = 0, error
      function expect(ok, message) {
        count++
        if (!ok) throw new Error(message)
      }
      try {
        const visible = document.querySelectorAll('iframe:not([hidden])')
        const frame = visible[0], doc = frame.contentDocument, root = doc.documentElement
        const anchor = view.selectedOptions[0].dataset.anchor
        expect(view.length === """ + str(total) + """ && visible.length === 1 && frame.id === 'v' + n + '-' + language, 'Vista')
        expect(root.lang === language, 'Idioma')
        if (width === 1366) expect(location.hash === '#' + view.value + '-' + language, 'Acceso directo')
        expect(document.querySelector('header').scrollWidth <= width, 'Ancho del selector')
        expect(frame.contentWindow.innerWidth === width, 'Ancho')
        expect(!!doc.querySelector('h1')?.textContent.trim(), 'Título')
        expect(root.scrollWidth <= root.clientWidth + 1, 'Desborde')
        expect(!doc.querySelector('a[href]:not([href^="#"]), script, input[type=hidden], button:enabled:not([popovertarget]), input:enabled, textarea:enabled, select:enabled'), 'Acción')
        if (view.value.startsWith('22')) {
          const bottom = doc.getElementById('participacion').getBoundingClientRect().bottom
          expect(doc.getElementById('cobertura').getBoundingClientRect().top - bottom >= 23.9, 'Separación de cobertura')
        }
        if (n === 1) {
          const topics = doc.querySelectorAll('.topic-row')
          expect(topics.length === 2 && topics[1].querySelector('h3').textContent.includes(
            language === 'es' ? 'metabolómica' : 'metabolomics'), 'Segundo tema')
          const info = topics[1].querySelector('.progress-info')
          info.click()
          const popup = doc.querySelector(':popover-open')
          expect(popup && popup.scrollWidth <= popup.clientWidth && popup.checkVisibility(), 'Ayuda de avance')
          popup.querySelector('button').click()
          expect(!doc.querySelector(':popover-open'), 'Cierre de la ayuda')
        }
        if (anchor) {
          const section = doc.getElementById(anchor)
          const rect = section?.getBoundingClientRect()
          expect(section?.checkVisibility() && rect.top < frame.clientHeight && rect.bottom > 0, 'Destino')
        }
        expect(!frame.contentWindow.performance.getEntriesByType('resource').length, 'Recursos')
      } catch (e) { error = String(e) }
      const id = [n, language, width].join('-')
      window.dump('""" + MARK + """' + JSON.stringify({id, count, error}) + '\\n')
    }
  }
})
"""
    page = root / "revision.html"
    page.write_text(html.replace("</script></html>", script + "</script></html>"), encoding="utf-8")
    with redirect_stdout(sys.stderr):
        firefox(root, page, tests)


if __name__ == "__main__":
    parser = ArgumentParser(description="La Horda · Lectura local de la portada")
    parser.add_argument("--regresion", action="store_true", help="Incluir las pruebas históricas de las vistas 02 a 12")
    parser.add_argument("--firefox", action="store_true", help="Probar el selector y los cuatro anchos antes de entregar")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="la-horda-revision-") as directory:
        root = Path(directory)
        setup(root)
        with redirect_stdout(StringIO()):
            pages = exercise(root) if args.regresion else public_home(root)
        with redirect_stdout(StringIO()) as output:
            render(pages)
        if args.firefox:
            verify(root, output.getvalue(), len(pages) // 2)
        sys.stdout.write(output.getvalue())
