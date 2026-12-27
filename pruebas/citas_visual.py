"""T042/T044/T048. Cambiar de idioma en citas y paneles con Firefox y HTML local.

TMPDIR="$PWD" .venv/bin/python -B -W error -m pruebas.citas_visual
"""
from html import escape
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from django.test.html import parse_html

from pruebas.cruce_case import examples
from pruebas.formularios_visual import MARK, POLICY, firefox, public_page
from pruebas.idioma_case import language_destination
from pruebas.paginacion_case import one, query
from pruebas.portal_case import administrator, check, client, setup, submit


def routes(campus, finding, comparison):
    from pruebas.round_case import sample_admin
    from servidor.administracion.models import Project
    from servidor.administracion.proyectos import assign_topic
    from servidor.investigacion.acciones import timeline

    prior, call, response, _ = campus
    project = Project.objects.get(pk=call.project_id)
    assign_topic(user=sample_admin(), projects=[project], code="salas", title="Salas", title_en="Rooms")
    yield "/?tema=salas", ["investigaciones", f"project-{project.pk}"], f"project-{finding.project_id}"
    branch = f"/p/{call.project_id}/?pregunta=P31&corte="
    yield branch + str(call.sequence), ["explorar", "tiempo", "fila", "ficha", "solicitud-H04"], "solicitud-H05"
    yield branch + str(call.sequence) + "&vista=mapa", ["explorar", "mapa", "ficha"], "fila"
    yield branch + str(call.sequence) + "&vista=lista", ["resultados", "fila", "ficha"], "mapa"
    yield (f"/p/{call.project_id}/?pregunta=P17&corte={call.sequence}&vista=mapa",
           ["efecto", "efecto-ready", "efecto-waiting", "solicitud-H04"], "solicitud-H05")
    yield branch + str(prior.sequence), ["ficha"], "solicitud-H04"
    yield f'/fuentes/{response.data["source_id"]}/', ["original", "estado", "historial"], "incorporaciones"

    rows = timeline(finding.project_id)
    origin = finding.data["payload"]["origin"]
    test = rows.get(kind="finding.test")
    plan = rows.filter(kind="finding.prediction").last()
    proposal = rows.get(kind="finding.proposal")
    home = f"/p/{finding.project_id}/"
    library = home + "biblioteca/"
    yield library, [], "propuestas"
    yield library + f"?corte={finding.sequence}", [], "consulta"
    yield library + f"?corte={test.sequence}", [], "consulta"
    detail = home + f"hallazgos/{finding.pk}/"
    note = f"aclaracion-{test.sequence}"
    yield detail, [f"prueba-{test.sequence}", note, f"propuesta-{proposal.sequence}"], "consulta"
    card = detail + "?corte="
    yield card + str(finding.sequence), ["observacion", "predicciones"], f"prueba-{test.sequence}"
    yield card + str(test.sequence), [f"prueba-{test.sequence}", note], f"prediccion-{plan.sequence}"
    yield (card + str(plan.sequence), ["observacion", f"prueba-{test.sequence}", note, f"prediccion-{plan.sequence}"],
           f"propuesta-{proposal.sequence}")
    yield home + f"?pregunta=P31&corte={origin}", ["ficha", "canal", "debate", f"publicacion-{origin}"], "solicitud-H04"
    yield f'/fuentes/{finding.data["source_id"]}/', ["original", "incorporaciones"], "resultado-P30"

    home = f'/p/{comparison["project"].pk}/'
    article = comparison["article"]
    reply = article["objection"]
    credit, = [entry for entry in article["credits"] if entry["role"] == "objection"]
    yield home + f'seguimiento/{credit["tracking"]}/', ["colaboracion", "agente", f"publicacion-{reply}"], "ficha"
    # El canal vigente también conserva el mensaje. El fragmento debe aparecer una sola vez.
    yield home + "?pregunta=P30", ["ficha", f"publicacion-{reply}"], "solicitud-H04"
    yield home + f'?pregunta=P30&corte={comparison["cited"]}', ["ficha", f"publicacion-{reply}"], "solicitud-H04"
    yield f'/fuentes/{article["source"]}/?mensaje={reply}', ["incorporaciones", "historial"], "resultado-P30"
    yield (home + f'ediciones/{article["edition"]}/',
           ["aviso-tarifa", "resultado-P30", "resultado-P31", "evidencia-E124", "dictamen-P30", "comparacion", "descargas"],
           "evidencia-E125")
    yield home + "borrador/", ["estado-P30", "estado-P31", "historial"], "antecedente"


def sessions(cases):
    for path, anchors, absent in routes(*cases):
        yield path, anchors, absent, None
    _, call, _, _ = cases[0]
    _, admin = administrator()
    yield "/?tema=salas", ["decisiones", "seguimiento-automatico", "actividad-24h", "recursos", "fondo"], "en-pausa", admin
    yield "/gestion/ontologia/?concepto=raiz", ["concepto", "resultados"], "ficha", admin
    yield (f"/gestion/p/{call.project_id}/?desde=0&hasta={call.sequence}&consumo=semana",
           ["observatorio", "causa-P17", "bloqueo-H04", "infraestructura", "fondo", "participacion",
            "cobertura", "pauses", "private-help", "ayuda-H04"], "ayuda-H05", admin)


def run(root, cases):
    output = ['<!doctype html><meta charset="utf-8">', POLICY]
    tests = {}
    for path, anchors, absent, admin in sessions(cases):
        for lang, other in (("es", "en"), ("en", "es")):
            browser = client()
            if admin:
                browser.force_login(admin)
            response = browser.get(path, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual(response.status_code, 200, path)
            html = public_page(response, lang)
            page = parse_html(html)
            base = language_destination(page)
            check.assertEqual(urlsplit(base).path, urlsplit(path).path)
            check.assertEqual(query(base), {"vista": ["arbol"], **query(path)} if "pregunta" in query(path)
                              else query(path))
            # El fragmento viaja en el POST y en el 302. Al servidor solo vuelve la ruta con su consulta.
            for destination in [base, *(f"{base}#{anchor}" for anchor in anchors)]:
                changed = submit(browser, "/idioma/", dict(language=other, next=destination))
                check.assertEqual((changed.status_code, changed.url), (302, destination))
            translated = browser.get(base)
            check.assertEqual((translated.status_code, translated.headers["Content-Language"]), (200, other))
            result = parse_html(translated.content.decode())
            check.assertEqual(language_destination(result), base)
            for anchor in anchors:
                one(result, id=anchor)
            for width, scripts in ((320, True), (390, False), (768, True), (1366, True)):
                uid = f"{'Administración' if admin else 'Visita'} · {path} · {lang} · {width}"
                tests[uid] = dict(js=scripts)
                sandbox = "allow-same-origin allow-scripts" if scripts else "allow-same-origin"
                data = json.dumps(dict(id=uid, base=base, anchors=anchors, absent=absent, language=other, js=scripts))
                output.append(f'<iframe sandbox="{sandbox}" width="{width}" height="844" '
                              f'data-test="{escape(data)}" srcdoc="{escape(html)}"></iframe>')
    output.append("""<script>
addEventListener('load', () => {
  for (const frame of document.querySelectorAll('iframe')) {
    const {id, base, anchors, absent, language, js} = JSON.parse(frame.dataset.test)
    const w = frame.contentWindow, d = frame.contentDocument
    let count = 0, error
    function expect(ok, message) {
      count++
      if (!ok) throw new Error(message)
    }
    try {
      const form = d.querySelector('form.language')
      for (const anchor of [...anchors, absent, 'contenido']) {
        w.location.hash = '#' + anchor
        expect(!!d.getElementById(anchor) === (anchor !== absent), 'Destino ' + anchor)
        const buttons = [...d.querySelectorAll('header form[action="/idioma/"] button')].filter(b => b.checkVisibility())
        expect(buttons.length === 1, 'Debe haber un único selector de idioma visible')
        const [button] = buttons
        const values = new w.FormData(button.form, button)
        const channelPost = d.getElementById(anchor)?.matches('#canal #mensajes > .post')
        const next = base + ((js || channelPost) && anchors.includes(anchor) ? '#' + anchor : '')
        expect(values.get('next') === next, 'Regreso a ' + anchor)
        expect(values.get('language') === language && form.elements.next.value === base, 'Selector')
      }
      const summary = d.querySelector('.findings .finding-summary')
      const note = d.querySelector('.findings .calendar-note')
      if (summary) {
        expect(!!d.querySelector('#consulta time') === !base.includes('corte='), 'Fecha de consulta')
        expect(!summary.closest('main').querySelector('form, input, select, a[href*="/ontologia/"]'),
               'Biblioteca sin filtros ni enlaces a la ontología')
      }
      if (note) {
        const original = note.previousElementSibling.querySelector('details.original')
        expect(!!original === (d.documentElement.lang === 'en'), 'Original de Vega')
        if (original) original.open = true
      }
      for (const size of [100, 200]) {
        d.documentElement.style.fontSize = size + '%'
        expect(d.documentElement.scrollWidth <= d.documentElement.clientWidth, 'Ancho al ' + size + '%')
        if (summary) {
          const counts = summary.querySelector('.state').getBoundingClientRect()
          const review = summary.querySelector('.finding-review').getBoundingClientRect()
          expect(counts.bottom < review.top, 'Recuentos y dictamen')
          const badge = summary.querySelector('.finding-badge')
          if (badge) expect(badge.matches('h2 + p') && badge.checkVisibility() &&
                            badge.scrollWidth <= badge.clientWidth, 'Etiqueta completa junto al título')
        }
        if (note) {
          expect(note.previousElementSibling.getBoundingClientRect().bottom < note.getBoundingClientRect().top,
                 'Separación entre el resultado y la aclaración')
          const origin = note.querySelector('a')
          expect(origin.checkVisibility() && origin.getBoundingClientRect().height >= 44, 'Enlace al aporte')
        }
      }
    } catch (e) { error = String(e) }
    window.dump('""" + MARK + """' + JSON.stringify({id, count, error}) + '\\n')
  }
})
</script>""")
    page = root / "citas.html"
    page.write_text("\n".join(output), encoding="utf-8")
    firefox(root, page, tests)


if __name__ == "__main__":
    with TemporaryDirectory(prefix="la-horda-citas-") as directory:
        root = Path(directory)
        setup(root)
        run(root, examples())
