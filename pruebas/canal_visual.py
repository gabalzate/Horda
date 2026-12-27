"""Vistas 03 y 04 · Firefox sin servidor. Abrir la copia generada en el navegador.

.venv/bin/python -B -m pruebas.canal_visual > /tmp/canal.html
.venv/bin/python -B -m pruebas.canal_visual --firefox --lote 1/3
.venv/bin/python -B -m pruebas.canal_visual --firefox --modo foco --modo teclado
"""

from argparse import ArgumentParser
from html import escape
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from uuid import uuid4

from pruebas import lotes_visuales as batches
from pruebas.portal_case import check, client, setup
from pruebas.replica_case import join
from pruebas.round_case import sample_admin
from pruebas.structure_case import debate
from pruebas.test_desacuerdo import hipotesis, objetar, postura, revisar


def samples():
    from django.test.html import parse_html
    from pruebas.idioma_case import elements
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate
    from servidor.agentes.canales import post
    from servidor.integridad.debate import record
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.estructura import decide

    project = activate(user=sample_admin(), question="¿Cuánto cuesta la hora de uso?")
    args = project.pk, project.root_id
    choice, _, _ = debate(project, project.root_id, "Comparar tarifas")
    reveal = timeline(project.pk).get(kind="round.reveal")
    opening = reveal.sequence
    first, second = reveal.data["sequences"]
    nube, _ = join(*args, "Nube")
    rio, _ = join(*args, "Río")
    url = f"/p/{project.pk}/"

    def source(title):
        return submit_source(project_id=project.pk, event_id=project.root_id,
                             contribution_id=uuid4(), citation=title).pk

    def read(path):
        for lang in ("es", "en"):
            page = client().get(path, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((page.status_code, page.headers["Content-Language"]), (200, lang))
            yield lang, re.sub(r'(<input [^>]*name="csrfmiddlewaretoken" value=")[^"]*', r'\1',
                               page.content.decode())

    empty = dict(read(url))
    # La llegada de Río cambia el total de una a dos cifras.
    numbers = []
    for index in range(8):
        message = post(*args, session=nube, kind="message", language="es", request_id=str(index),
                       body=f"Tarifa de ensayo {index}. ¿Cuántas horas incluye el turno?")
        numbers.append(message["sequence"])
    claim = post(*args, session=nube, kind="contribution", language="es", request_id="aporte",
                 message_sequence=message["sequence"], source_id=source("Tarifa ficticia de 2029"),
                 body="Si el turno dura una hora, el precio es 12 EUR/h.")
    endpoint = url + "canal/P1/1/?despues="
    initial = dict(read(endpoint + str(opening)))
    current = dict(read(url))
    swapped = dict(read(url + f"?primera={second}&segunda={first}"))
    reply = post(*args, session=rio, kind="objection", language="en", request_id="objeción", scope="calculo",
                 target_sequence=claim["sequence"], target_version=1, source_id=source("Anexo de 2029"),
                 body="The shift lasts two hours. The hourly rate is 6 EUR/h.")
    answers = dict(read(endpoint + str(claim["sequence"])))
    history = dict(read(url + "?corte=" + str(claim["sequence"])))
    replied = dict(read(url + "?pregunta=P1"))
    collapsed = dict(read(url + "?vista=red&pregunta=P1"))
    returns = {}
    for mode, entry in (("fuente", claim), ("fuente-cerrada", reply)):
        for lang, page in read(f'/fuentes/{entry["source_id"]}/?mensaje={entry["sequence"]}'):
            link, = elements(parse_html(page), "a", **{"class": "source-back"})
            href = dict(link.attributes)["href"]
            check.assertEqual(href, url + f'?pregunta=P1#publicacion-{entry["sequence"]}')
            returns[mode, lang] = urlsplit(href).fragment
    tracking = dict(read(reply["tracking_url"]))
    numbers.extend((claim["sequence"], reply["sequence"]))
    post(*args, session=nube, kind="message", language="es", request_id="pregunta",
         body="¿La tarifa del anexo se aplica también los domingos?")
    next_batch = dict(read(endpoint + str(reply["sequence"])))
    for lang in current:
        for mode in ("fuente", "fuente-cerrada"):
            yield lang, mode, replied[lang], dict(anchor=returns[mode, lang], answer=next_batch[lang])
        for mode in ("pendiente", "cancelado"):
            yield lang, mode, empty[lang], dict(anchor=f"publicacion-{numbers[4]}",
                                                initial=initial[lang], answer=answers[lang])
        yield lang, "debajo", empty[lang], dict(initial=initial[lang])
        yield lang, "foco", replied[lang], {}
        for mode, page in (("inicio", empty), ("final", current), ("lectura", current),
                           ("sin-desplazamiento", current),
                           ("cita", swapped), ("enlace", current), ("selección", current),
                           ("teclado", current)):
            yield lang, mode, page[lang], dict(initial=initial[lang], answer=answers[lang], opening=opening,
                                               reply=reply["sequence"], next=next_batch[lang])
        for mode, page in (("corte", history), ("sin-js", replied), ("plegado", collapsed),
                           ("seguimiento", tracking)):
            yield lang, mode, page[lang], dict(numbers=" ".join(map(str, numbers)), channel=url + "?pregunta=P1")

    # El examen responde a dos objeciones y sustituye los dos enlaces pendientes.
    iris, _ = join(*args, "Iris")

    def publish(actor, item):
        return record(*args, session=actor, request_id=item["kind"] + str(item["sequence"]),
                      kind=item["kind"], reason=item["reason"], language="es",
                      payload=dict(item["data"], claim_id="P1-precio"), can_review=lambda *args: actor == iris)

    publish(nube, hipotesis())
    first = publish(rio, objetar())
    second = publish(rio, objetar(n=3, argument_id="solapamiento"))
    pending = dict(read(url))
    targets = first["sequence"], second["sequence"]
    review = publish(iris, revisar(cubre=targets))
    batch = dict(read(endpoint + str(second["sequence"])))
    changed = publish(nube, postura(review_sequence=review["sequence"]))
    latest = dict(read(endpoint + str(review["sequence"])))
    for lang in pending:
        yield lang, "disputa", pending[lang], dict(answer=batch[lang], reply=review["sequence"],
                                                   next=latest[lang], statement=changed["dispute"]["statement"])

    # Respuesta posterior al último mensaje, sin añadir otra publicación.
    from servidor.investigacion.objeciones import answer_objection, record_synthesis
    visible = dict(read(url))
    access = dict(session=iris, authorize=lambda pid, eid, session, *_: session == iris, language="es")
    annex = source("https://sede.example.org/turnos.pdf?version=4#apartado-2")
    answer_objection(*args, **access, request_id="estado", objection_sequence=reply["sequence"],
                     state="resuelta", response="El turno dura dos horas.", evidence="Anexo de 2029.", source_id=annex,
                     justification="La tarifa corresponde al turno completo.", effect="El importe por hora es 6 EUR.")
    cursor = record_synthesis(*args, **access, request_id="balance", next_step="Pedir la tarifa de 2030.",
                              evidence=["Anexo de 2029."], source_ids=[annex])
    batch = dict(read(endpoint + str(changed["sequence"])))
    for lang, page in visible.items():
        yield lang, "estado", page, dict(answer=batch[lang], reply=reply["sequence"], cursor=cursor)

    # La nueva decisión no está en la página cargada. No sustituir la
    # síntesis por otra con enlaces rotos ni contarla como publicación.
    visible = dict(read(url))
    decision = decide(*args, **choice, assessment=dict(bounded=True, independent_check=True, little_gain=True))
    batch = dict(read(endpoint + str(cursor)))
    for lang, page in visible.items():
        yield lang, "decision", page, dict(answer=batch[lang], cursor=decision.sequence)


def report(*, lot=(1, 1), labels=()):
    tests = {}
    print("""<!doctype html><html lang="es"><meta charset="utf-8">
<title>La Horda · Canal público</title>
<style>body{font:16px system-ui;background:#090b0c;color:#f4f7f6}
strong{color:#73f5c5}em{color:#ffb3af}iframe{display:block;border:0}</style>
<h1>La Horda · Actividad del canal</h1>
<output>Comprobando las respuestas de ensayo…</output>""")
    batches.write_tools(lot, labels)
    for lang, mode, page, data in batches.subset(samples(), lot, labels, modes=True):
        page = page.replace("<head>", """<head><meta http-equiv="Content-Security-Policy"
            content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; form-action 'none'">""", 1)
        if "anchor" in data:
            # El fragmento precede al control del canal. También puede haber
            # terminado el desplazamiento nativo antes de mostrar los botones.
            check.assertRegex(data["anchor"], r"^publicacion-[0-9]+$")
            if mode == "fuente":
                marker = '<div class="channel-disputes">'
                check.assertEqual(page.count(marker), 1)
                page = page.replace(marker, """<script>
const cited = document.getElementById(location.hash.slice(1))
cited.scrollIntoView()
const beforeControls = cited.getBoundingClientRect().top
</script>""" + marker)
                page = page.replace("</body>", """<script>
cited.dataset.shift = cited.getBoundingClientRect().top - beforeControls
</script></body>""")
            if mode == "fuente-cerrada":
                check.assertIn('<details class="box discussion" open>', page)
                page = page.replace('<details class="box discussion" open>', '<details class="box discussion">', 1)
            page = page.replace("</head>", f"""<script>location.hash = '#{data["anchor"]}'</script></head>""", 1)
        sizes = [(320, 760), (390, 844), (1366, 768)]
        if mode == "lectura":
            # Al cambiar de fila el contador o los botones, se movía el canal entero.
            sizes.extend(((350, 760), (680, 844)))
        attributes = " ".join(f'data-{key}="{escape(str(value))}"' for key, value in data.items())
        static = mode in ("sin-js", "plegado", "seguimiento", "corte")
        if static:
            attributes += ' sandbox="allow-same-origin"'
        for width, height in sizes:
            title = f"{mode} · {lang} · {width} px"
            check.assertNotIn(title, tests)
            tests[title] = dict(js=not static)
            print(f'<h2>{title}</h2><iframe title="{title}" width="{width}" height="{height}" '
                  f'data-mode="{mode}" {attributes} '
                  f'srcdoc="{escape(page)}"></iframe>')
    print("""
<script>
addEventListener('load', async () => {
  const frames = document.querySelectorAll('iframe')
  const errors = []
  let checks = 0
  for (const frame of frames) {
    const w = frame.contentWindow, d = frame.contentDocument
    const get = selector => d.querySelector(selector)
    const expect = (ok, what) => {
      checks++
      if (!ok) errors.push(frame.title + ' · ' + what)
    }
    const start = errors.length, before = checks
    try {
      const list = get('#mensajes'), follow = get('#seguir'), jump = get('#final-canal')
      const {mode, reply, initial, answer} = frame.dataset
      if (mode !== 'seguimiento' && !frame.dataset.anchor) get('.discussion').scrollIntoView()
      expect(w.innerWidth === Number(frame.width) && !w.performance.getEntriesByType('resource').length,
             'Ancho incorrecto o solicitudes de recursos')
      const fits = selector => {
        const items = d.querySelectorAll(selector)
        expect(items.length > 0, 'Faltan los controles del canal')
        for (const size of [100, 150, 200]) {
          d.documentElement.style.fontSize = size + '%'
          expect(d.documentElement.scrollWidth <= d.documentElement.clientWidth &&
                 list.scrollWidth <= list.clientWidth, 'Desborde a ' + size + '%')
          for (const item of items) {
            const rect = item.getBoundingClientRect()
            expect(rect.width >= 44 && rect.height >= 44 && item.scrollWidth <= item.clientWidth + 1,
                   'Control pequeño o recortado a ' + size + '% · ' + item.textContent.slice(0,20))
          }
        }
        d.documentElement.style.removeProperty('font-size')
      }
      const checkLinks = (prefix = '') => {
        for (const post of list.children) {
          const link = post.querySelector('.permalink')
          expect(post.id === 'publicacion-' + post.dataset.sequence &&
                 link?.getAttribute('href') === prefix + '#' + post.id, 'Enlace propio impreciso')
        }
        for (const quote of list.querySelectorAll('.quote')) {
          const ref = quote.getAttribute('aria-describedby')
          const relation = ref && d.getElementById(ref)
          const number = quote.hash.slice('#publicacion-'.length)
          const author = quote.querySelector('.quote-author')
          expect(quote.getAttribute('href') === prefix + '#publicacion-' + number &&
                 (prefix || get(quote.hash)?.classList.contains('post')) &&
                 quote.querySelector('.quote-ref')?.textContent.includes(' ' + number + ' · v1'),
                 'Destino o versión de cita incorrectos')
          if (author) {
            expect(relation && relation.closest('.reply-to') === quote.parentElement &&
                   relation.textContent.includes(author.textContent) &&
                   relation.textContent.includes(quote.closest('.post').querySelector('.speaker').textContent),
                   'La relación no identifica a ambas personas')
          } else expect(!ref, 'La cita propia anuncia una relación inexistente')
        }
      }
      const rings = () => {
        expect(list.tabIndex === 0 && list.getAttribute('aria-labelledby') === 'titulo-canal' &&
               get('#titulo-canal')?.textContent.trim(), 'Lista sin acceso de teclado o sin nombre')
        const controls = d.querySelectorAll('#canal button:not([hidden] *), #mensajes, #mensajes a, .channel-disputes a')
        probeFocus(d, controls, expect, true)
      }
      if (mode === 'foco') {
        expect(follow.getAttribute('aria-pressed') === 'false' && follow.checkVisibility() &&
               jump.checkVisibility() && list.querySelector('.quote'), 'Faltan controles de lectura')
        expect(get('#actividad-canal[role=status]') && get('#final-canal [role=status]'),
               'Falta el anuncio de actividad o de mensajes nuevos')
        rings()
        continue
      }
      if (frame.hasAttribute('sandbox')) {
        const numbers = frame.dataset.numbers.split(' ')
        const tracking = mode === 'seguimiento', history = mode === 'corte'
        const expected = tracking ? numbers.slice(-1) : history ? numbers.slice(0,-1) : numbers
        expect([...list.children].map(post => post.dataset.sequence).join(' ') === expected.join(' '),
               'Orden de publicación incorrecto')
        checkLinks(tracking ? frame.dataset.channel : '')
        // El navegador no envía el fragmento al servidor. Usar solo los campos
        // del botón que puede pulsar el lector, sin añadir el destino a mano.
        const checkLanguage = hash => {
          const visible = [...d.querySelectorAll('header button[type=submit]')].filter(b => b.checkVisibility())
          const [button] = visible
          expect(visible.length === 1, 'Selector de idioma oculto o duplicado')
          const data = new w.FormData(button.form, button)
          const other = d.documentElement.lang === 'es' ? 'en' : 'es'
          const url = new URL(data.get('next'), 'https://localhost')
          expect(button.form.getAttribute('action') === '/idioma/' && button.form.method === 'post' &&
                 data.get('language') === other && button.lang === other && data.getAll('next').length === 1 &&
                 url.pathname === frame.dataset.channel.split('?')[0] && url.searchParams.get('pregunta') === 'P1' &&
                 url.searchParams.get('vista') === (mode === 'plegado' ? 'red' : 'arbol') &&
                 url.searchParams.get('corte') === (history ? expected.at(-1) : null) && url.hash === hash,
                 'El selector sin JavaScript pierde el destino ' + hash + ' · ' + url.search + url.hash)
        }
        if (!tracking) {
          if (mode === 'plegado') expect(!list.closest('details').open, 'Se esperaba el canal plegado en Red')
          checkLanguage('')
          w.location.hash = '#publicacion-99999'
          checkLanguage('')
        }
        if (history) {
          expect(list.lastElementChild.querySelector('.post-text[lang=es]')?.textContent.includes('12 EUR/h'),
                 'El corte pierde el original')
          expect(!follow && !list.dataset.updates && !get('#canal script') && !list.textContent.includes('Río') &&
                 !list.querySelector('.follow-up'), 'El corte histórico adelanta actividad')
          for (const link of list.lastElementChild.querySelectorAll('.quote, .permalink')) {
            w.location.hash = link.hash
            checkLanguage(link.hash)
          }
        } else {
          const last = list.lastElementChild, quote = last.querySelector('.quote')
          expect(quote.hash === '#publicacion-' + numbers.at(-2) &&
                 quote.querySelector('.quote-author')?.textContent === 'Nube' &&
                 quote.querySelector('.quote-text[lang=es]')?.textContent.includes('12 EUR/h') &&
                 last.querySelector('.post-text[lang=en]')?.textContent.includes('6 EUR/h'),
                 'Cita equivocada o pérdida del idioma original')
          if (tracking) {
            expect(!follow && !list.dataset.updates && !get('.channel-disputes') &&
                   !list.querySelector('.follow-up'), 'Controles de canal en el seguimiento')
            const back = last.querySelector('.summary-return')
            expect(back?.getAttribute('href') === frame.dataset.channel + '#sintesis-debate',
                   'El seguimiento no regresa a la síntesis del canal')
          } else {
            expect(follow.closest('[hidden]') && get('#guia-canal').hidden &&
                   list.querySelectorAll('.quote').length === 2, 'Canal incompleto o controles sin JavaScript')
            for (const link of [last.querySelector('.permalink'), quote]) {
              w.location.hash = link.hash
              checkLanguage(link.hash)
              const target = get(link.hash), bounds = target.getBoundingClientRect()
              const viewport = list.getBoundingClientRect()
              expect(list.closest('details').open && target.matches(':target') && bounds.bottom > Math.max(0, viewport.top) &&
                     bounds.top < Math.min(w.innerHeight, viewport.bottom), 'Destino fuera de la vista sin JavaScript')
            }
          }
        }
        fits('#mensajes a, .channel-disputes a, .tracking-head a, .tracking-links a')
        if (!tracking) rings()
        continue
      }
      const calls = []
      let tick
      w.setTimeout = callback => { tick = callback; return 1 }
      w.clearTimeout = () => { tick = null }
      w.fetch = (url, options) => new w.Promise(resolve => calls.push({url, options, resolve}))
      async function respond(html, status=200, language=d.documentElement.lang) {
        const call = calls.at(-1)
        call.resolve({status, ok:status < 400, headers:new Headers({'Content-Language':language}),
                      text:() => w.Promise.resolve(html)})
        await Promise.resolve()
        await Promise.resolve()
      }
      expect(follow.getAttribute('aria-pressed') === 'false' && !tick, 'Arranque automático')
      const end = () => list.scrollHeight - list.clientHeight - list.scrollTop <= 2
      const panel = list.closest('details')
      const debate = get('#titulo-debate')
      if (frame.dataset.anchor) {
        const id = frame.dataset.anchor
        if (mode === 'pendiente' || mode === 'cancelado') {
          expect(!d.getElementById(id) && w.location.hash === '#' + id, 'Se esperaba el destino en el lote')
          follow.focus({preventScroll:true})
          follow.click()
          if (mode === 'cancelado') jump.click()
          w.history.replaceState({question:'P1'}, '')
          const length = w.history.length
          await respond(initial)
          expect(d.activeElement === follow && list.children.length === 9 &&
                 w.history.length === length && w.history.state?.question === 'P1',
                 'Cambió el foco o el historial durante la carga')
          if (mode === 'cancelado') {
            expect(end() && !jump.querySelector('span').textContent, 'Se ignoró «Ir al final» durante la carga')
            follow.click()
            continue
          }
          tick()
        }
        const target = d.getElementById(id)
        const visible = () => {
          const box = target.getBoundingClientRect(), view = list.getBoundingClientRect()
          return panel.open && w.location.hash === '#' + id && target.matches(':target') &&
                 box.top >= Math.max(0, view.top) - 1 && box.top + 44 <= Math.min(w.innerHeight, view.bottom)
        }
        expect(visible() && list.scrollTop > 0, 'No se ve el inicio de la publicación al cargar')
        if (mode === 'fuente') {
          expect(Math.abs(Number(target.dataset.shift)) <= 1, 'Los controles movieron el destino al cargar')
        }
        if (mode !== 'fuente-cerrada') expect(!end(), 'El destino debía estar antes del final')
        const form = get('form.language')
        const next = new w.FormData(form).get('next')
        const path = list.dataset.updates.split('/canal/')[0]
        expect(next === path + '/?vista=arbol&pregunta=P1#' + id,
               'Se perdió el destino al cambiar de idioma')
        const field = form.elements.next, base = field.value
        field.value = base + '#publicacion-1'
        expect(new w.FormData(form).get('next') === next, 'El selector acumuló dos fragmentos')
        field.disabled = true
        expect(!new w.FormData(form).has('next'), 'El selector inventó un destino')
        field.disabled = false
        field.value = base
        const top = list.scrollTop, page = w.scrollY, position = target.getBoundingClientRect().top
        const focus = mode === 'fuente' ? target.querySelector('.permalink') : follow
        const stable = () => visible() && top === list.scrollTop && page === w.scrollY &&
                             target.getBoundingClientRect().top === position && d.activeElement === focus
        const size = list.children.length
        if (mode !== 'pendiente') {
          expect(d.activeElement === d.body, 'El canal tomó el foco al cargar')
          focus.focus({preventScroll:true})
          expect(d.activeElement === focus, 'No se enfocó el control de lectura')
          follow.click()
          const cursor = calls[0].url
          if (mode === 'fuente') await respond('', 403)
          else await respond(answer.replace('/canal/P1/1/', '/canal/P1/2/'))
          expect(stable() && list.children.length === size && !tick && !get('#error-canal').hidden &&
                 follow.getAttribute('aria-pressed') === 'false', 'Se perdió el destino al rechazar el lote')
          follow.click()
          expect(calls.at(-1).url === cursor, 'Cambió el cursor al reintentar')
        }
        await respond(answer)
        expect(stable() && list.children.length === size + 1 &&
               jump.querySelector('span').textContent === (mode === 'pendiente' ? '+10' : '+1'),
               'Una publicación nueva desplazó la lectura o borró el aviso')
        follow.click()
        continue
      }
      expect(!list.scrollTop, 'Desplazamiento inicial sin destino')
      if (mode === 'debajo') {
        if (d.documentElement.lang === 'es') d.documentElement.style.overflowAnchor = 'none'
        debate.scrollIntoView()
        const top = debate.getBoundingClientRect().top
        expect(panel.getBoundingClientRect().bottom <= 0, 'El panel debía quedar fuera de la ventana')
        const focus = debate.closest('summary')
        focus.focus({preventScroll:true})
        follow.click()
        await respond(initial)
        const stable = () => d.activeElement === focus && Math.abs(debate.getBoundingClientRect().top - top) <= 1
        expect(list.children.length === 9 && stable(),
               'Al crecer el canal saltó el debate')
        tick()
        await respond('', 503)
        expect(stable() && !get('#error-canal').hidden, 'El aviso de interrupción movió el debate')
        follow.click()
        expect(stable() && get('#error-canal').hidden, 'El reintento movió el debate')
        follow.click()
        continue
      }
      if (mode === 'final') jump.click()
      follow.click()
      if (mode === 'decision') {
        const summary = get('#sintesis-debate')
        const count = list.children.length
        const before = summary.innerHTML
        expect(get('#cambio-debate').hidden, 'Aviso prematuro')
        await respond(answer)
        expect(!get('#cambio-debate').hidden && get('#cambio-debate a').hash === '#debate' &&
               summary.innerHTML === before, 'Falta el aviso para cargar la decisión original')
        expect(!get('#sintesis-debate a[href^="#decision-"]') && list.children.length === count &&
               list.dataset.cursor === frame.dataset.cursor && !jump.querySelector('span').textContent,
               'Una decisión sin original dejó un enlace roto o contó como mensaje')
        fits('#cambio-debate a')
        follow.click()
        continue
      }
      if (mode === 'estado') {
        const selected = get('#estado-' + reply)
        const summary = get('#sintesis-debate')
        const link = summary.querySelector('a[href="#publicacion-' + reply + '"]')
        const count = list.children.length
        expect(selected.dataset.estado === 'pendiente' && link, 'Falta el estado inicial')
        link.focus({preventScroll:true})
        await respond(answer)
        const updated = get('#estado-' + reply)
        expect(updated.dataset.estado === 'resuelta' && updated.textContent.includes('6 EUR.') &&
               updated.textContent.includes('Iris'), 'No se actualizó la respuesta')
        expect(d.activeElement === link && link.isConnected, 'Se perdió el foco en la síntesis')
        follow.focus({preventScroll:true})
        link.dispatchEvent(new w.FocusEvent('focusout', {bubbles:true, relatedTarget:follow}))
        await Promise.resolve()
        expect(summary.querySelector('[data-objecion="' + reply + '"]').dataset.estado === 'resuelta' &&
               summary.textContent.includes('Pedir la tarifa de 2030.'), 'La síntesis quedó desactualizada')
        for (const source of [updated, summary.querySelector('.debate-balance')]) {
          const documentLink = source.querySelector('a.debate-document')
          expect(documentLink?.getAttribute('href') === 'https://sede.example.org/turnos.pdf?version=4#apartado-2',
                 'La respuesta o la síntesis perdió la versión y el apartado del anexo')
        }
        tick()
        expect(calls.at(-1).url.endsWith('?despues=' + frame.dataset.cursor) &&
               list.children.length === count && list.dataset.count === String(count) &&
               !jump.querySelector('span').textContent, 'Una respuesta alteró el recuento o se repitió')
        fits('#mensajes a, #sintesis-debate a')
        follow.click()
        continue
      }
      if (mode === 'sin-desplazamiento') {
        // Todos los mensajes caben. Quitar la selección no dispara scroll.
        list.style.maxHeight = 'none'
        w.getSelection().selectAllChildren(list.lastElementChild.querySelector('.post-text'))
        await respond(answer)
        expect(end() && jump.textContent.includes('+1'), 'Se ignoró la selección sin desplazamiento')
        w.getSelection().removeAllRanges()
        tick()
        await respond(frame.dataset.next)
        expect(end() && list.children.length === 11 && !jump.querySelector('span').textContent,
               'Quedó un aviso al reanudar el avance sin desplazamiento')
        follow.click()
        continue
      }
      if (mode === 'disputa') {
        jump.click()
        const [first, second] = d.querySelectorAll('.channel-disputes a')
        probeFocus(d, [first, second], expect, true)
        first.focus({preventScroll:true})
        const top = list.scrollTop
        await respond(answer)
        const review = list.lastElementChild
        const quotes = review.querySelectorAll('.quote')
        expect(review.dataset.sequence === reply && quotes.length === 2 &&
               quotes[0].hash === first.hash && quotes[1].hash === second.hash,
               'El examen no muestra las dos citas')
        checkLinks()
        expect(first.isConnected && d.activeElement === first && list.scrollTop === top &&
               jump.textContent.includes('+1'), 'Se perdió el foco o la posición en la disputa')
        // Firefox sin ventana activa puede cambiar activeElement sin emitir focusout.
        const move = (from, to) => {
          to.focus({preventScroll:true})
          from.dispatchEvent(new w.FocusEvent('focusout', {bubbles:true, relatedTarget:to}))
        }
        move(first, second)
        tick()
        await respond(frame.dataset.next)
        expect(second.isConnected && d.activeElement === second && jump.textContent.includes('+2'),
               'Se sustituyó la disputa al recorrerla')
        d.documentElement.style.overflowAnchor = 'none'
        debate.scrollIntoView()
        const before = debate.getBoundingClientRect().top
        move(second, jump)
        await Promise.resolve()
        expect(list.scrollTop === top && d.activeElement === jump &&
               Math.abs(debate.getBoundingClientRect().top - before) <= 1, 'Salto al reemplazar la disputa')
        expect(!first.isConnected && get('.channel-disputes a').hash === '#publicacion-' + reply &&
               get('.channel-disputes').textContent.includes(frame.dataset.statement),
               'Al salir de la disputa falta el último resumen')
        jump.click()
        expect(end() && !jump.querySelector('span').textContent, 'No se retomó el avance tras la disputa')
        follow.click()
        fits('#canal button, #mensajes a, .channel-disputes a')
        continue
      }
      if (mode === 'inicio') {
        expect(list.dataset.cursor === frame.dataset.opening &&
               calls[0].url.endsWith('?despues=' + frame.dataset.opening), 'Cursor de apertura')
        await respond(initial)
        expect(!get('.empty') && list.children.length === 9 && end(), 'Primera publicación')
        tick()
      }
      const first = list.firstElementChild
      const number = list.lastElementChild.dataset.sequence
      expect(calls.at(-1).url === list.dataset.updates + '?despues=' + number, 'Cursor del aporte')
      const paused = ['lectura', 'cita', 'teclado', 'enlace', 'selección'].includes(mode)
      if (paused) {
        // Se retrocede mientras la lectura está en curso.
        jump.click()
        if (mode === 'lectura') {
          list.scrollTop = 64
          w.history.replaceState({question:'P1'}, '')
          list.dispatchEvent(new w.Event('scrollend'))
        }
        if (mode === 'teclado') {
          const speaker = list.lastElementChild.querySelector('.speaker')
          speaker.focus({preventScroll:true})
          expect(d.activeElement === speaker, 'No se enfocó el autor')
        }
        if (mode === 'enlace') {
          // Desde Seguimiento o Red se puede llegar al original sin pulsar una cita del canal.
          w.location.hash = '#publicacion-' + number
          expect(list.lastElementChild.matches(':target') && end(), 'Original al final del canal')
        }
        if (mode === 'selección') {
          w.getSelection().selectAllChildren(list.lastElementChild.querySelector('.post-text'))
        }
        if (mode === 'cita') {
          // La cita cabe entera. Llegar a ella no modifica el desplazamiento interior.
          list.style.maxHeight = 'none'
          const quote = list.lastElementChild.querySelector('.quote')
          w.location.hash = quote.hash
          expect(get(quote.hash).matches(':target') && end(), 'Cita sin desplazamiento')
        }
      }
      const top = list.scrollTop, page = w.scrollY, focus = d.activeElement
      const position = first.getBoundingClientRect().top
      await respond(answer)
      const last = list.lastElementChild
      expect(last.dataset.sequence === reply && list.children.length === 10 && first === list.firstElementChild,
             'Respuesta omitida o reemplazo de la conversación')
      if (mode === 'cita') {
        const pair = list.dataset.pair
        const tracked = last.querySelector('.follow-up')
        const source = last.querySelector('.source-line a[href^="/fuentes/"]')
        expect(pair && tracked?.getAttribute('href').endsWith('?' + pair + '#' + last.id),
               'El seguimiento de la nueva objeción perdió el par')
        expect(source?.getAttribute('href').endsWith('?mensaje=' + reply + '&' + pair),
               'La consulta de la fuente perdió la publicación o el par')
        expect(last.querySelector('.speaker').getAttribute('href').endsWith('&' + pair + '#seleccion-red'),
               'El perfil en Red perdió el par')
      }
      checkLinks()
      expect(last.querySelector('.quote').getAttribute('href') === '#publicacion-' + number &&
             last.querySelector('.quote').textContent.includes('12 EUR/h') &&
             last.querySelector('.post-text').textContent.includes('6 EUR/h'), 'Cita equivocada')
      const activity = last.querySelector('time').dataset.clock + ' · Río'
      expect(get('#contador-canal').textContent.startsWith('10 ') &&
             get('#actividad-canal span').textContent === activity, 'Actividad incorrecta')
      expect(focus === d.activeElement && w.scrollY === page, 'Movimiento del foco o de la página')
      if (paused) {
        expect(list.scrollTop === top && first.getBoundingClientRect().top === position &&
               jump.textContent.includes('+1'), 'Se movió la lectura')
        if (mode === 'lectura') {
          // Simular que el navegador recuperó la página, pero no su lista interior.
          list.scrollTop = 0
          const updates = list.dataset.updates
          list.dataset.updates = updates + 'otra/'
          w.dispatchEvent(new w.PageTransitionEvent('pageshow'))
          expect(!list.scrollTop, 'Se aplicó la posición de otra versión')
          list.dataset.updates = updates
          w.dispatchEvent(new w.PageTransitionEvent('pageshow'))
          expect(list.scrollTop === top && w.scrollY === page && focus === d.activeElement &&
                 w.history.state.question === 'P1', 'No se recuperó la posición tras añadir la respuesta')
        }
        if (mode === 'selección') {
          expect(w.getSelection().toString().includes('12 EUR/h'), 'Se perdió el texto seleccionado')
          w.getSelection().removeAllRanges()
        }
        if (mode === 'enlace') {
          // En móvil la última objeción con su ficha puede ocupar más de una pantalla.
          w.location.hash = '#' + last.id
          list.dispatchEvent(new w.Event('scroll'))
          if (!end()) {
            const rect = last.getBoundingClientRect(), view = list.getBoundingClientRect()
            expect(rect.height > list.clientHeight && rect.top >= view.top &&
                   rect.top < view.top + 24 && rect.bottom > view.bottom &&
                   jump.textContent.includes('+1'), 'El salto no muestra el inicio de la objeción larga')
            list.scrollTop = list.scrollHeight
            list.dispatchEvent(new w.Event('scroll'))
          }
          expect(last.matches(':target') && end() && jump.textContent.includes('+1'),
                 'El salto al último mensaje reactivó el avance sin pedirlo')
        }
        list.style.removeProperty('max-height')
        jump.click()
      }
      expect(end() && !jump.textContent.includes('+1'), 'Falta el regreso al final')
      const fragment = last.querySelector('.quote').hash
      if (w.location.hash === fragment) w.location.hash = '#canal'
      w.location.hash = fragment
      const original = get(fragment), bounds = original.getBoundingClientRect()
      const viewport = list.getBoundingClientRect()
      expect(original.matches(':target') && bounds.bottom > Math.max(0, viewport.top) &&
             bounds.top < Math.min(w.innerHeight, viewport.bottom), 'Original fuera de la vista')
      fits('#canal button, #mensajes a')
      tick()
      expect(calls.at(-1).url.endsWith('?despues=' + reply), 'Repetición del cursor')
      await respond('', 204)
      expect(get('#actividad-canal span').textContent === activity, 'Actividad sin publicación')
      tick()
      follow.click()
      expect(calls.at(-1).options.signal.aborted, 'No se canceló la solicitud')
      await respond(initial)
      expect(!tick && list.children.length === 10 && get('#error-canal').hidden, 'Llegada tardía tras pausa')
      follow.click()
      await respond('', 503)
      const alert = get('#error-canal')
      expect(!tick && alert.checkVisibility() && alert.getAttribute('role') === 'alert' &&
             alert.textContent.trim() && follow.getAttribute('aria-pressed') === 'false',
             'No se notificó la interrupción')
      follow.click()
      await respond(answer)
      expect(!tick && !get('#error-canal').hidden && list.children.length === 10, 'Lote repetido')
      follow.click()
      await respond(frame.dataset.next, 200, d.documentElement.lang === 'es' ? 'en' : 'es')
      expect(!tick && !get('#error-canal').hidden && list.children.length === 10 &&
             get('#actividad-canal span').textContent === activity, 'Se mezclaron idiomas')
      follow.click()
      await respond('', 204)
      expect(!!tick && get('#error-canal').hidden && list.children.length === 10, 'Reanudación')
      jump.focus({preventScroll:true})
      jump.click()
      tick()
      await respond(frame.dataset.next)
      expect(end() && list.children.length === 11 && !jump.querySelector('span').textContent &&
             list.lastElementChild.textContent.includes('domingos'), 'Ir al final no reanudó el avance')
      follow.click()
    } catch (error) {
      errors.push(frame.title + ' · ' + error)
    } finally {
      emit(frame.title, checks - before, errors.slice(start))
    }
  }
  const output = document.querySelector('output')
  const status = document.createElement(errors.length ? 'em' : 'strong')
  status.textContent = frames.length + ' vistas · ' + checks + ' comprobaciones · ' + errors.length + ' problemas'
  output.replaceChildren(status)
  for (const error of errors) output.append(document.createElement('br'), error)
})
</script></html>""")
    return tests


if __name__ == "__main__":
    parser = ArgumentParser()
    batches.options(parser, modes=True)
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        root = Path(directory)
        setup(root)
        batches.run(lambda: report(lot=args.lote, labels=args.labels), automatic=args.firefox)
