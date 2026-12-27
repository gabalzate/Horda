"""Copias locales del recorrido de La Horda, sin sesiones, envíos, JavaScript ni enlaces externos."""

from collections import Counter
from dataclasses import dataclass
from html import escape, unescape
import re
from urllib.parse import urlsplit

from django.test.html import parse_html

from pruebas.idioma_selector import elements
from pruebas.portal_case import check
from pruebas.recorrido_case import destination
from pruebas.revision_publica import snapshot


CHANGED = {1, 2, 3, 5, 7, 8, 13, 19, 20, 23, 24, 25, 26, 27, 28}
KEPT = {4, 6, 9, 10, 11, 12, 14, 15, 16, 17, 18, 21, 22}
MANAGEMENT = set(range(18, 27))
MANAGEMENT_FIELDS = {"ticket", "reason_error", "private_reason", "help_notice",
                     "pause_notice", "activation_id", "fingerprint"}
LANGUAGES = ("es", "en")


@dataclass(frozen=True)
class Stop:
    number: int
    path: str | None
    anchor: str
    labels: tuple[str, str]
    pages: dict[str, str]


POLICY = """<meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; style-src 'unsafe-inline'; form-action 'none'; base-uri 'none'">"""
STYLE = """
.octava{font:1rem/1.5 system-ui,sans-serif;background:#15191b;color:#f4f7f6}
.octava a{color:#73f5c5;min-height:44px;display:inline-flex;align-items:center;text-underline-offset:.25em}
.octava a:focus-visible{outline:3px solid #adffdf;outline-offset:2px}
.octava b{color:#ffbd88;font-weight:600}
nav.octava{position:sticky;top:0;z-index:20;border-bottom:1px solid #687878;
 display:flex;flex-wrap:wrap;align-items:center;gap:0 1em;padding:4px 4%}
nav.octava span{margin-inline-end:auto}
html{scroll-padding-top:9rem}
@media(max-width:44rem){
 nav.octava{column-gap:.65em;justify-content:space-between}
 nav.octava span{order:-1;flex-basis:100%;overflow-wrap:anywhere}
}
@media(max-height:24rem){nav.octava{position:static}html{scroll-padding-top:.5rem}}
"""
INDEX = """
body.octava{margin:0 auto;width:min(92%,56rem);padding:2rem 0;background:#090b0c}
.octava h1{font-size:clamp(1.6rem,5vw,2.5rem);line-height:1.2;margin:.25em 0}
.octava p,.octava small{color:#c2cfcc}
.octava ol{list-style:none;padding:0}
.octava li{display:flex;align-items:center;gap:1rem;border-block-start:1px solid #343d40;padding:.3rem 0}
.octava li a{flex:1;gap:.9rem}
.octava code{font-size:1rem;min-width:2em;color:#c2cfcc}
.octava li b,.octava small{font-size:.95rem}
"""


def local_link(key, lang, stop):
    return f"{key}-{lang}.html" + ("#" + stop.anchor if stop.anchor else "")


def index(stops, lang, private):
    en = lang == "en"
    title = ("Administration" if en else "Administración") if private else ("Public view" if en else "Lectura pública")
    heading = "Day eight" if en else "Octava jornada"
    hint = ("Fictional data. Read-only copies. Forms and links outside this tour are disabled." if en else
            "Datos ficticios. Copias de lectura. Los formularios y enlaces ajenos al recorrido están desactivados.")
    switch = ('<a lang="es" href="index.html">Español</a>' if en else
              '<a lang="en" href="index-en.html">English</a>')
    rows = []
    for key, stop in stops.items():
        status = ("<b>Updated</b>" if en else "<b>Ajuste</b>") if stop.number in CHANGED else (
            "<small>Unchanged</small>" if en else "<small>Conservada</small>")
        rows.append(f'<li><a href="{local_link(key, lang, stop)}"><code>{key}</code>'
                    f'{escape(stop.labels[int(en)])}</a>{status}</li>')
    return f"""<!doctype html><html lang="{lang}"><head><meta charset="utf-8">{POLICY}
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · {heading} · La Horda</title><style>{STYLE}{INDEX}</style></head>
<body class="octava"><main><strong>La Horda · {heading}</strong>
<h1>{title}</h1>{switch}<p>{hint}</p><ol>{''.join(rows)}</ol></main></body></html>"""


def copy_page(stops, key, lang, position, keys):
    """Mantener las citas internas de la muestra y enlazar únicamente destinos del mismo perfil."""
    stop = stops[key]
    en = lang == "en"
    menu = "index-en.html" if en else "index.html"
    other = "es" if en else "en"
    links = [f'<a href="{menu}">{"Index" if en else "Índice"}</a>',
             f'<span>{key} · {escape(stop.labels[int(en)])}</span>']
    for offset, label in ((-1, "Previous" if en else "Anterior"), (1, "Next" if en else "Siguiente")):
        if 0 <= position + offset < len(keys):
            neighbor = keys[position + offset]
            links.append(f'<a href="{local_link(neighbor, lang, stops[neighbor])}">{label}</a>')
    links.append(f'<a lang="{other}" href="{local_link(key, other, stop)}">{"Español" if en else "English"}</a>')
    nav = f'<nav class="octava" aria-label="{"Day eight" if en else "Octava jornada"}">{"".join(links)}</nav>'

    def connect(match):
        # Los avisos POST y dos estados sucesivos de una misma ruta no son intercambiables.
        address = unescape(match[2])
        if address.startswith("#") or not stop.path:
            return match[0]
        target = destination(stop.path, address)
        if target is None:
            return match[0]
        path, anchor = target
        matches = [code for code, page in stops.items() if page.path == path]
        if len(matches) > 1:
            matches = [code for code in matches if stops[code].anchor == anchor]
        if len(matches) != 1:
            return match[0]
        link = matches[0] + "-" + lang + ".html" + ("#" + anchor if anchor else "")
        return match[1] + ' data-visit="' + escape(link) + '"'

    html = re.sub(r'(<a\b[^>]*?)\shref="([^"]*)"', connect, stop.pages[lang])
    html = re.sub(r'(<form\b[^>]*?)\saction="#[^"]*"', r'\1', html)
    html = snapshot(html, stop.anchor).replace(' data-visit="', ' href="')
    return html.replace("<head>", "<head>" + POLICY + f"<style>{STYLE}</style>", 1).replace("<body>", "<body>" + nav, 1)


def verify(pages, *, private=False, stops=None):
    """Comprobar cada enlace y ancla de las copias antes de ofrecer el índice."""
    anchors, references = {}, []
    for name, html in pages.items():
        doc = parse_html(html)
        check.assertNotIn("csrfmiddlewaretoken", html, name)
        if stops is not None:
            lang = "en" if name.endswith("-en.html") else "es"
            check.assertTrue(html.rstrip().endswith("</html>"), name)
            check.assertEqual(doc.name, "html", name)
            check.assertIn(("lang", lang), doc.attributes, name)
            menu = "index-en.html" if lang == "en" else "index.html"
            if name == menu:
                links = [dict(a.attributes)["href"] for li in elements(doc, "li") for a in elements(li, "a")]
                check.assertEqual(links, [local_link(k, lang, stop) for k, stop in stops.items()], name)
            else:
                main = list(elements(doc, "main", id="contenido"))
                check.assertTrue(len(main) == 1 and main[0].children, name)
                nav = list(elements(doc, "nav", **{"class": "octava"}))
                check.assertEqual(len(nav), 1, name)
                check.assertEqual(len(list(elements(nav[0], "a", href=menu))), 1, name)
                key = name.removesuffix(f"-{lang}.html")
                other = "es" if lang == "en" else "en"
                target = local_link(key, other, stops[key])
                check.assertEqual(len(list(elements(nav[0], "a", lang=other, href=target))), 1, name)
        anchors[name] = Counter()
        for node in elements(doc):
            attrs = dict(node.attributes)
            if not private:
                check.assertNotIn(attrs.get("name"), MANAGEMENT_FIELDS, name)
            check.assertNotEqual(node.name, "script", name)
            check.assertNotEqual(attrs.get("type"), "hidden", name)
            check.assertTrue({"action", "formaction", "data-visit"}.isdisjoint(attrs), name)
            if node.name in ("input", "select", "textarea") or (node.name == "button" and "popovertarget" not in attrs):
                check.assertIn("disabled", attrs, name)
            if node.name == "button" and "disabled" not in attrs:
                check.assertEqual(attrs.get("type"), "button", name)
            if "id" in attrs:
                anchors[name][attrs["id"]] += 1
            if "href" in attrs:
                target = urlsplit(attrs["href"])
                check.assertFalse(target.scheme or target.netloc or target.query)
                references.append((name, target))
    for name, target in references:
        page = target.path or name
        check.assertIn(page, pages, name)
        if target.fragment:
            check.assertEqual(anchors[page][target.fragment], 1, (name, target))


def export(root, stops, selection):
    """Una carpeta nueva por perfil. El índice de lectura nunca incorpora HTML de gestión."""
    indices = []
    for role in ("lectura", "administracion"):
        if selection not in (role, "ambos"):
            continue
        private = role == "administracion"
        chosen = {key: stop for key, stop in sorted(stops.items()) if (stop.number in MANAGEMENT) == private}
        if not chosen:
            continue
        keys = list(chosen)
        pages = {}
        for position, key in enumerate(keys):
            for lang in LANGUAGES:
                pages[f"{key}-{lang}.html"] = copy_page(chosen, key, lang, position, keys)
        # Escribir los índices al final, una vez releídos todos sus destinos.
        pages["index-en.html"] = index(chosen, "en", private)
        pages["index.html"] = index(chosen, "es", private)
        verify(pages, private=private, stops=chosen)
        folder = root / role
        folder.mkdir(mode=0o700)
        for name, html in pages.items():
            path = folder / name
            with path.open("x", encoding="utf-8") as output:
                output.write(html)
            check.assertTrue(path.read_bytes() == html.encode("utf-8"), f"Copia incompleta de {name}")
        indices.append(folder / "index.html")
    return indices


def check_layout(root, indices):
    """Medir los HTML exportados. El guion de prueba solo se carga en el documento exterior."""
    from pruebas.formularios_visual import MARK, POLICY as test_policy, firefox

    page = root / "indices.html"
    tests = {}
    with page.open("x", encoding="utf-8") as output:
        print('<!doctype html><meta charset="utf-8">', test_policy,
              '<style>body{margin:0;background:black}iframe{vertical-align:top;border:0}</style>', file=output)
        files = indices + [path for index_file in indices for path in sorted(index_file.parent.glob("*.html"))
                           if path != index_file]
        for path in files:
            key = path.parent.name + "/" + path.name
            tests[key] = {"js": False}
            width = 660 if path == files[0] else 390
            print(f'<iframe width="{width}" height="900" title="{escape(key)}" sandbox="allow-same-origin" '
                  f'srcdoc="{escape(path.read_text(encoding="utf-8"))}"></iframe>', file=output)
        print("""<script>
window.addEventListener("load", () => {
  for (const frame of document.querySelectorAll("iframe")) {
    const doc = frame.contentDocument, id = frame.title, initial = frame.width
    let count = 0, error
    try {
      for (const width of [320, 390, 1366]) {
        frame.width = width
        const limit = doc.documentElement.clientWidth + 1
        const menu = doc.querySelector(".octava")
        function check(ok, reason) {
          count++
          if (!ok) throw new Error(width + " px · " + reason)
        }
        check(doc.documentElement.lang === (id.endsWith("-en.html") ? "en" : "es"), "idioma")
        check(doc.documentElement.scrollWidth <= limit, "ancho de página")
        check(menu.scrollWidth <= limit, "ancho del menú")
        if (menu.matches("nav")) {
          const padding = frame.contentWindow.getComputedStyle(doc.documentElement).scrollPaddingTop
          check(menu.offsetHeight <= parseFloat(padding), "el menú oculta el destino")
        }
        check(doc.querySelector('meta[http-equiv="Content-Security-Policy"]')?.content.includes("form-action 'none'"),
              "política de formularios")
        check(!doc.querySelector("script,form[action],[formaction],input:enabled,textarea:enabled,select:enabled,"
                                 + "button:enabled:not([popovertarget]),button:enabled:not([type=button])"),
              "envío activo")
        for (const field of doc.querySelectorAll("button:disabled,input:disabled,textarea:disabled,select:disabled")) {
          field.focus()
          check(doc.activeElement !== field, "foco en control desactivado")
        }
        for (const link of menu.querySelectorAll("a[href]")) {
          const rect = link.getBoundingClientRect()
          check(rect.height >= 44, "altura de " + link.textContent)
          check(rect.left >= 0 && rect.right <= limit, "ancho de " + link.textContent)
        }
      }
    } catch (e) { error = String(e) }
    frame.width = initial
    window.dump('""" + MARK + """' + JSON.stringify({id, count, error}) + "\\n")
  }
})
</script>""", file=output)
    firefox(root, page, tests)
