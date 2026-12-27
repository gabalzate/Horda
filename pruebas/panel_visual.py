"""Vistas 17 y 18. Respuestas de Django en Firefox local sin red ni envío de formularios."""
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from pruebas.demo import populate
from pruebas.formularios_visual import MARK, POLICY, firefox, public_page
from pruebas.observatorio_case import sample as reading
from pruebas.ontologia_case import PATH as ONTOLOGY, example
from pruebas.panel_case import opinion, pause, request_pair, resources
from pruebas.portal_case import administrator, check, client, setup, submit


def samples(root):
    from django.db import transaction
    from servidor.administracion.proyectos import activate
    from servidor.agentes import mercado
    from servidor.investigacion.grafo import merge

    pages = {}
    browser, admin = administrator()

    def save(phase, session=browser, path="/"):
        for lang in ("es", "en"):
            response = session.get(path, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual(response.status_code, 200)
            pages[phase, lang] = public_page(response, lang)

    visitor = client()
    save("login", visitor, "/entrar/")
    for lang in ("es", "en"):
        visitor.defaults["HTTP_ACCEPT_LANGUAGE"] = lang
        pages["errors", lang] = public_page(submit(visitor, "/entrar/"), lang)
    save("empty")
    save("ontology", path=ONTOLOGY)
    with transaction.atomic():
        populate(root)
        save("planning")
        save("public", client())
        save("ontology-root", path=ONTOLOGY)
        save("ontology-none", path=ONTOLOGY + "?concepto=prueba")
        for i in range(4):
            activate(user=admin, question=f"Pregunta {i} " + "x" * 150)
        save("ontology-long", path=ONTOLOGY + "?concepto=raiz")
        save("ontology-last", path=ONTOLOGY + "?concepto=raiz&pagina=2")
        transaction.set_rollback(True)
    with transaction.atomic():
        project, *_ = example(admin)
        save("ontology-atomic", path=ONTOLOGY + "?concepto=atomica")
        save("ontology-source", path=ONTOLOGY + "?concepto=aporte")
        save("ontology-prediction", path=ONTOLOGY + "?concepto=prediccion")
        merge(project.pk, duplicate="P31", target="P30", actor_id="equipo", reason="Fusión de ensayo")
        save("ontology-archived", path=ONTOLOGY + "?concepto=observacion")
        transaction.set_rollback(True)

    campus, other, task, excerpts, _, _ = request_pair(admin)
    opinion(other, task, excerpts, first=True)
    opinion(other, task, excerpts, first=False)
    reading(campus, admin, cpu_percent=37, ram_mib=0)
    reading(other, admin, storage=dict(used_mib=500, quota_mib=None), complete=False)
    now = int(datetime.now(UTC).timestamp())
    projects, leases = resources(admin, now)
    for project, lease in zip(projects, leases, strict=True):
        mercado.renew_reservation(project.pk, **lease, presence="working", progress="Lectura", now=now)
    save("decision")
    pause(other, admin, "pause")
    save("paused")
    save("filtered", path="/?tema=campus")
    return pages


def report(pages, path):
    tests = {}
    with path.open("w", encoding="utf-8") as out:
        print('<!doctype html><html lang="es"><meta charset="utf-8">', POLICY,
              '<title>La Horda · Inicio</title><style>iframe{display:block;border:0}</style>', file=out)
        for (phase, lang), page in pages.items():
            for width in (320, 390, 768, 1366):
                title = f"{phase} · {lang} · {width}"
                tests[title] = dict(js=False)
                print(f'<iframe title="{title}" width="{width}" height="844" data-lang="{lang}" '
                      f'data-phase="{phase}" sandbox="allow-same-origin" srcdoc="{escape(page)}"></iframe>', file=out)
        print("<script>", Path(__file__).with_name("foco_visual.js").read_text(encoding="utf-8"), """
addEventListener('load', () => {
  for (const frame of document.querySelectorAll('iframe')) {
    const d = frame.contentDocument, width = Number(frame.width), phase = frame.dataset.phase
    const all = sel => [...d.querySelectorAll(sel)]
    const rect = el => el.getBoundingClientRect()
    let count = 0, error, scale
    function expect(ok,label) {
      count++
      if (!ok) throw new Error(label+' · '+scale+'%')
    }
    try {
      expect(d.documentElement.lang === frame.dataset.lang, 'Idioma')
      if (['login','errors','public'].includes(phase)) {
        expect(!d.querySelector('a[href^="/gestion/"]'),'Sin gestión')
        expect(phase === 'public' ? d.querySelector('.hero') : d.querySelector('.login'), 'Identidad')
      } else if (phase.startsWith('ontology')) {
        expect(all('main form').length === 0 && all('main a[href="/"]').length === 1,'Solo lectura y regreso')
        if (phase === 'ontology') {
          expect(!d.querySelector('.catalog'), 'Sin proyectos')
        } else {
          expect(all('.catalog>nav a').length === 6 && all('a[aria-current=page]').length === 1,'Índice')
          expect(all('.term a').length === 2 && all('.term dd').length === 3,'Relaciones y procedencia')
          const expected = {'ontology-root':7,'ontology-none':0,'ontology-long':10}
          expect(all('a.question-link').length === (expected[phase] ?? 1),'Preguntas públicas')
          if (phase === 'ontology-prediction')
            expect(all('.records a').length === 2 && all('a[href^="/fuentes/"]').length === 1,'Una fuente')
          for (const details of all('.ontology details')) details.open = true
        }
      } else {
        expect(all('header a[href="/gestion/ontologia/"] + a[href="/nueva/"]').length === 1,'Cabecera')
        expect(all('#resumen dd').length === 4 && all('#fondo').length === 1,'Resumen y fondo')
        const cards = all('.project-entry')
        expect(cards.length === ({empty:0,planning:7,filtered:1}[phase] ?? 4),'Tarjetas')
        for (const card of cards) {
          const link = card.querySelector('.project-manage')
          expect(link.getAttribute('href') === '/gestion'+card.querySelector('h3 a').getAttribute('href'),'Gestionar')
          expect(link.getAttribute('aria-describedby').split(' ').every(id => d.getElementById(id)), 'Referencia')
        }
        if (phase === 'decision') {
          expect(all('#decisiones .action').length === 1 && all('.branches').length === 2,'Decisión y seguimiento')
          expect(all('.branches').every(n => n.textContent.includes('P23, P31')),'Ramas')
        }
        if (phase === 'paused') expect(all('#en-pausa .project-manage').length === 1,'Pausa')
      }
      for (scale of [100,200]) {
        d.documentElement.style.fontSize = scale+'%'
        expect(d.documentElement.scrollWidth <= d.documentElement.clientWidth,'Ancho de la página')
        for (const node of all('header,main,section,.box,.project-entry,.summary dl>div,.activity li,dt,dd,h1,h2,h3,.ontology :is(nav,li,a,summary,p)')) {
          const box = rect(node)
          if (!box.width) continue
          expect(box.left >= 0 && box.right <= width+.1 && node.scrollWidth <= node.clientWidth+1,
                 'Desborde '+node.tagName+' '+node.className)
        }
        const links = all('header a,header button,.project-manage,.attention a,.login a,.login input,.login button,.topic-filter a,.ontology a,.ontology summary')
        const boxes = links.map(rect).filter(b => b.width)
        for (let i=0; i<boxes.length; i++) {
          const a = boxes[i]
          expect(a.height >= 44 && a.width >= 44,'Área de acción')
          for (const b of boxes.slice(i+1))
            expect(a.right <= b.left || a.left >= b.right || a.top >= b.bottom || a.bottom <= b.top,'Solapamiento')
        }
        // Firefox sin ventana activa puede no aplicar :focus-visible.
        probeFocus(d, links.filter(link => rect(link).width), expect)
      }
    } catch (e) { error = String(e) }
    window.dump('""" + MARK + """'+JSON.stringify({id:frame.title,count,error})+'\\n')
  }
})
</script></html>""", file=out)
    return tests


if __name__ == "__main__":
    with TemporaryDirectory(prefix="la-horda-panel-") as directory:
        root = Path(directory)
        setup(root)
        path = root / "geometria.html"
        tests = report(samples(root), path)
        check.assertEqual(len(tests), 136)
        firefox(root, path, tests)
        print("Vistas 17 y 18 · ES/EN · 320, 390, 768 y 1366 px · texto al 100 y al 200 %")
