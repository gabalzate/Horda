"""Vistas 04, 05, 11, 15 y 26 en Firefox local. Se simula el portapapeles antes de cargar cada ficha.

.venv/bin/python -B -W error -m pruebas.seguimiento_visual --editorial
.venv/bin/python -B -W error -m pruebas.seguimiento_visual --cita
"""
from argparse import ArgumentParser
from html import escape
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from pruebas.aviso_publico_case import editorial_tracking
from pruebas.formularios_visual import MARK, POLICY, WIDTHS, firefox
from pruebas.help_case import quote_tracking
from pruebas.portal_case import administrator, check, client, setup
from pruebas.salas import populate


def sample(view, lang, clean, response, sequence):
    status = {"11-error": 400, "26-vacio": 400, "26-motivo": 400, "26-caducada": 409}.get(view, 200)
    check.assertEqual((response.status_code, response.headers["Content-Language"]), (status, lang))
    html = re.sub(r'<input [^>]*name="csrfmiddlewaretoken"[^>]*>', "", response.content.decode())
    html = re.sub(r'(<input [^>]*name="ticket" value=")[^"]*', r'\1muestra', html)
    return view, lang, html, "http://localhost" + clean, sequence


def samples(room, *, citation_only=False):
    if room is None:
        path, pages = editorial_tracking(*administrator())
        for (step, lang), response in pages.items():
            yield sample(f"26-{step}", lang, path, response, 0)
        return
    from django.contrib.auth import get_user_model
    from servidor.agentes.canales import public_channel
    from servidor.investigacion.acciones import timeline

    review = timeline(room).get(kind="trial.review")
    channel = public_channel(room, review.event_id)
    objection, = [entry for entry in channel if entry["sequence"] == review.data["objection"]]
    source = f'/fuentes/{objection["source_id"]}/'
    cited = source + f'?mensaje={objection["sequence"]}'
    track = objection["tracking_url"]
    for lang in ("es", "en"):
        response = client().get(track + "?origen=canal", HTTP_ACCEPT_LANGUAGE=lang)
        yield sample("05", lang, track, response, review.sequence)
    if citation_only:
        return
    submissions = timeline(room).filter(kind="handoff.delivery")
    sol = submissions.first().data["tracking_url"]
    atlas = timeline(room).get(kind="channel.join", data__author__alias="Atlas")
    previous = f"/p/{room}/seguimiento/{atlas.pk}/"
    receipt, pages = quote_tracking()
    admin = get_user_model().objects.get(username="admin")
    manager = client()
    manager.force_login(admin)
    notice, editorial = editorial_tracking(manager, admin)
    for lang in ("es", "en"):
        reader = client()
        reader.defaults["HTTP_ACCEPT_LANGUAGE"] = lang
        for view, clean, response in (
            ("04", source, reader.get(cited + "&origen=canal")),
            ("15-sol", sol, reader.get(sol)),
            ("15-atlas", previous, reader.get(previous)),
            *((f"11-{step}", receipt, page) for (step, language), page in pages.items() if language == lang),
            *((f"26-{step}", notice, page) for (step, language), page in editorial.items() if language == lang),
        ):
            yield sample(view, lang, clean, response, review.sequence)


def build(room, destination, *, widths=WIDTHS, citation_only=False):
    # Instalar el doble antes de cargar el botón para detectar también una copia prematura.
    clipboard = """<script>
    window.writes = []
    Object.defineProperty(navigator, 'clipboard', {configurable:true, value:{
      writeText: value => new Promise((resolve, reject) => writes.push({value, resolve, reject}))
    }})
    </script>"""
    output = ["<!doctype html><meta charset=utf-8>", POLICY]
    tests = {}
    for view, lang, html, expected, sequence in samples(room, citation_only=citation_only):
        for width in widths:
            for enabled in (True, False):
                uid = f"{view}/{lang}/{width}/" + ("JS" if enabled else "sin-JS")
                tests[uid] = dict(js=enabled)
                flags = "" if enabled else 'sandbox="allow-same-origin"'
                content = html.replace("<head>", "<head>" + POLICY + clipboard, 1)
                output.append(f'<iframe {flags} id="{uid}" data-cut="{sequence}" data-url="{escape(expected)}" '
                              f'data-view="{view}" data-lang="{lang}" width="{width}" height="844" '
                              f'srcdoc="{escape(content)}"></iframe>')
    output.append("""<script>
addEventListener('load', async () => {
  for (const frame of document.querySelectorAll('iframe')) {
    const d = frame.contentDocument, w = frame.contentWindow
    let count = 0, error
    function expect(test, message) {
      count++
      if (!test) throw new Error(message)
    }
    try {
      const {view, lang, url} = frame.dataset
      const box = d.querySelector('.copy-link'), input = box.querySelector('input[type=url]')
      const button = box.querySelector('button'), help = box.querySelector('.copy-help')
      const status = box.querySelector('[role=status]'), links = d.querySelectorAll('.post-review a')
      const tracking = view === '05' || view.startsWith('15-')
      const key = tracking ? 'url' : 'share'
      expect(d.documentElement.lang === lang && w.innerWidth === Number(frame.width), 'Idioma o ancho')
      expect(d.querySelectorAll('.copy-link').length === 1 && d.querySelectorAll('#' + key).length === 1 &&
             box.querySelectorAll('button').length === 1 && box.querySelectorAll('[role=status]').length === 1 &&
             !d.querySelector('[role=status]#informe')?.offsetHeight,
             'Controles o avisos duplicados')
      expect(input.id === key && input.readOnly && !input.disabled && input.labels.length === 1 &&
             input.value === url && input.defaultValue === url && !status.textContent, 'Enlace inicial')
      const done = lang === 'es' ? 'Enlace copiado.' : 'Link copied.'
      const manual = lang === 'es' ? 'Enlace seleccionado. Usa la opción Copiar de tu dispositivo.' :
                                     'Link selected. Use Copy on your device.'
      if (!tracking) {
        const back = d.querySelector('.source-back')
        expect(view === '04' ? back.hash.startsWith('#publicacion-') :
               back.search === '?pregunta=P17' && back.hash === '#ficha', 'Vuelta a la investigación')
      }
      const draft = d.querySelector('#clarification [name=answer_duration]')
      const values = {'11-autor':'2,5', '11-vacio':'', '11-error':'0'}
      const note = d.querySelector('.source-discrepancy')
      expect(view in values ? draft?.value === values[view] : !d.querySelector('#clarification'), 'Sesión de envío')
      expect(Boolean(note) === (view in values || view === '11-lectura'), 'Discrepancia fuera de la petición')
      if (draft) {
        const described = draft.getAttribute('aria-describedby').split(' ')
        expect(note.nextElementSibling === draft && note.previousElementSibling === draft.labels[0] &&
               described.includes(note.id) && note.textContent.includes(lang === 'es' ?
               'indicaste 2 horas y en el extracto figuran 2,5' : 'entered 2 hours in the form, but the excerpt says 2.5'),
               'Datos o posición del aviso')
        expect(described.includes('error_duration') === (view === '11-error') &&
               described.every(key => d.getElementById(key)?.offsetHeight), 'Descripción y error')
        expect(new w.FormData(draft.form).get('answer_duration') === values[view], 'Respuesta precargada')
      }
      const branches = [...d.querySelectorAll('.source-validations a')]
      const finding = d.querySelector('#incorporaciones a[href*="/hallazgos/"]')
      if (view.startsWith('11-')) {
        const authorized = ['11-autorizado','11-citado','11-incorporado'].includes(view)
        expect(branches.length === (authorized ? 2 : 0), 'Usos sin permiso')
        if (authorized) {
          const effects = lang === 'es' ? ['calcular el coste anual de la sala','confirmar el descuento de P30'] :
                                         ['calculate the annual cost of the room','confirm the discount in P30']
          branches.forEach((link, i) => {
            const id = ['P23','P31'][i]
            expect(link.textContent === id + ' v1' && link.search === '?pregunta=' + id &&
                   link.hash === '#ficha' && link.parentElement.textContent.includes(effects[i]), 'Efecto de ' + id)
          })
        }
        expect(Boolean(finding) === (view === '11-incorporado'), 'Uso efectivo')
        if (finding) expect(finding.textContent.includes(lang === 'es' ?
            'Hallazgo 50 · La sala solo admite turnos completos de 2,5 horas por 30 EUR.' :
            'Finding 50 · The room can only be booked for a full 2.5-hour session at 30 EUR.'), 'Título del hallazgo')
      }
      const enabled = !frame.hasAttribute('sandbox')
      const controls = []
      if (tracking) {
        const es = lang === 'es'
        const name = view === '05' ? 'Río' : view === '15-sol' ? 'Sol' : 'Atlas'
        const heading = d.querySelector('h1'), context = d.querySelector('.question-context a')
        expect(heading.textContent === (es ? 'Seguimiento del aporte de ' + name : 'Tracking ' + name + '’s contribution'),
               'Encabezado personal')
        expect(context.hash === '#ficha' && context.search === '?pregunta=P1', 'Pregunta de origen')
        controls.push(context)
        const targets = []
        if (view === '05') {
          const effect = d.querySelector('#efecto'), item = effect.querySelector('li[data-effect=cited]')
          const [review, detail] = item.querySelectorAll('a')
          expect(links.length === 1 && links[0].hash === '#actividad-' + frame.dataset.cut &&
                 review.href === links[0].href && review.search.includes('corte=' + frame.dataset.cut), 'Dictamen')
          expect(d.getElementById(detail.hash.slice(1)).closest('.post-review').contains(links[0]), 'Detalle')
          expect(effect.getBoundingClientRect().bottom <= d.querySelector('#colaboracion').getBoundingClientRect().top,
                 'Efecto junto al título')
          expect(item.textContent.includes('Nadir') && item.textContent.includes('Nube') &&
                 item.textContent.includes('12 EUR/h') && !item.textContent.includes('6 EUR') &&
                 item.textContent.includes(es ? 'Tarifa vigente' : 'Current rate'), 'Atribución y tarifa')
          const pending = item.querySelector('.citation-pending')
          const post = d.getElementById('publicacion-' + item.dataset.post)
          const back = post.querySelector('a.summary-return')
          expect(pending?.textContent.includes(es ? 'Río sigue pendiente de una respuesta formal' :
                 'Río’s objection is still awaiting a formal reply') && pending.scrollWidth <= pending.clientWidth + 1 &&
                 post.querySelector('.objection-status').dataset.estado === 'pendiente', 'Cita sin respuesta formal')
          expect(back?.getAttribute('href') === context.getAttribute('href').split('#')[0] + '#sintesis-debate',
                 'Regreso a otra síntesis')
          controls.push(review, detail, back)
          targets.push(effect, d.getElementById(detail.hash.slice(1)))
        } else {
          const box = d.getElementById('entregas'), handoff = box.querySelector('.handoff')
          const relay = handoff.querySelector('a'), receipts = [...box.querySelectorAll('.receipts li')]
          expect(!d.querySelector('#efecto') && receipts.length === 2 && box.querySelectorAll('.handoff').length === 1 &&
                 handoff.getBoundingClientRect().bottom <= receipts[0].getBoundingClientRect().top, 'Relevo único')
          expect(relay.pathname !== new URL(url).pathname && relay.hash === (name === 'Sol' ? '' : '#entregas') &&
                 relay.textContent.includes(name === 'Sol' ? 'Atlas' : 'Sol'), 'Destino del relevo')
          expect(handoff.textContent.includes(es ? 'avance privado' : 'private progress') === (name === 'Atlas'),
                 'Aviso de avance privado')
          controls.push(relay)
          targets.push(box, ...receipts)
          receipts.forEach((row, i) => {
            const link = row.querySelector('.receipt-link')
            expect(link.hash === '#' + row.id && row.querySelector('time').dateTime &&
                   row.querySelector('h3').textContent.includes('Sol (a' + (i+1) + ')'), 'Entrega y comprobante')
            controls.push(link)
          })
        }
        for (const control of controls) {
          control.focus()
          expect(d.activeElement === control, 'Foco en la ficha')
        }
        const form = d.querySelector('form.language')
        for (const target of targets) {
          w.location.hash = '#' + target.id
          const next = new w.FormData(form).get('next')
          expect(next === new URL(url).pathname + (enabled ? '#' + target.id : ''), 'Idioma y destino ' + target.id)
        }
      }
      if (view.startsWith('26-')) {
        const published = ['26-autor','26-lectura','26-aviso'].includes(view)
        const preview = ['26-previa','26-vacio','26-motivo'].includes(view)
        const canPrepare = !preview && !['26-autor','26-lectura'].includes(view)
        const open = ['26-preparar','26-editar','26-caducada'].includes(view)
        const notice = d.querySelector('#estado #ultimo-aviso')
        const prepare = d.querySelector('#estado .prepare-notice')
        const editor = d.querySelector('#editorial')
        const confirm = d.querySelector('#confirm-editorial')
        const share = d.querySelector('.source-share').textContent
        expect(Boolean(notice) === published, 'Aviso fuera del estado')
        expect(share.includes(lang === 'es' ? 'conserva la sesión' : 'with the same session') ===
               (view === '26-autor'), 'Instrucciones de otra sesión')
        if (notice) {
          expect(notice.querySelector('p.source-message').textContent.startsWith('El campus debe confirmar') &&
                 notice.textContent.includes(lang === 'es' ? 'Debe actuar' : 'Who needs to act') &&
                 notice.querySelector('time').dateTime && d.querySelector('#historial').textContent.includes(
                 notice.querySelector('p.source-message').textContent), 'Aviso, responsable o historial')
        }
        expect(Boolean(prepare) === canPrepare && Boolean(editor) === canPrepare, 'Permiso de intervención')
        if (editor) {
          expect(prepare.hash === '#editorial' && editor.closest('details').open === open &&
                 editor.querySelector('[name=status]').value === 'notice', 'Destino del enlace o estado')
          controls.push(prepare)
          if (open) {
            const message = editor.querySelector('#message')
            expect(editor.offsetHeight && message.labels.length === 1 && message.required &&
                   Boolean(message.value) === (view !== '26-preparar') &&
                   !d.querySelector('[name=ticket],[name=private_reason]'), 'Borrador o datos privados')
            expect(Boolean(d.querySelector('#editorial-error[role=alert]')) === (view === '26-caducada'),
                   'Explicación de caducidad')
            controls.push(message, editor.querySelector('button'))
          }
        }
        expect(Boolean(confirm) === preview, 'Confirmación indebida')
        if (confirm) {
          const edit = d.querySelector('button[form=edit-editorial]')
          const reason = confirm.querySelector('textarea')
          const target = d.querySelector('.source-confirm .eyebrow').textContent
          expect(target.includes('P17') && target.includes('H04') && target.includes('#') &&
                 d.querySelector('.preview-expiry').dateTime, 'Destino o vencimiento de la vista previa')
          const alert = confirm.querySelector('#private-error[role=alert]')
          expect(confirm.noValidate && reason.required && d.querySelector('#preview-expired').hidden,
                 'Validación del motivo en el idioma de la vista previa')
          expect(!reason.value && Boolean(alert) === (view !== '26-previa'), 'Campo privado y aviso')
          if (alert) {
            const label = view === '26-vacio' ? (lang === 'es' ? 'Escribe el motivo privado' : 'Enter a private reason')
                                              : (lang === 'es' ? 'repite el mensaje público' : 'repeats the public message')
            expect(reason.autofocus && reason.getAttribute('aria-invalid') === 'true' &&
                   reason.getAttribute('aria-describedby').split(' ').includes(alert.id) &&
                   alert.offsetHeight && alert.textContent.includes(label), 'Corrección del motivo')
          }
          reason.value = 'Justificación ficticia'
          const editing = new w.FormData(edit.form)
          expect(edit.form.id === 'edit-editorial' && editing.get('action') === 'edit' &&
                 editing.get('ticket') === 'muestra' && !editing.has('private_reason') &&
                 d.querySelector('[name=language]').form === edit.form, 'Separación del motivo privado')
          reason.value = ''
          controls.push(reason, confirm.querySelector('button'), edit, confirm.querySelector('a'))
        }
      }
      expect(button.hidden !== enabled && Boolean(button.offsetHeight) === enabled, 'Botón sin JavaScript')
      expect(Boolean(help.offsetHeight) !== enabled, 'Visibilidad de las instrucciones de copia manual')
      for (const scale of [100, 200]) {
        d.documentElement.style.fontSize = scale + '%'
        expect(d.documentElement.scrollWidth <= d.documentElement.clientWidth, 'Desborde al ' + scale + '%')
        if (draft) expect(note.getBoundingClientRect().bottom <= draft.getBoundingClientRect().top &&
                          note.offsetHeight && draft.offsetHeight, 'Aviso superpuesto u oculto')
        for (const control of [input, ...links, ...branches, finding, draft, enabled && button, ...controls].filter(Boolean))
          expect(control.offsetHeight >= 44 && control.offsetWidth >= 44, 'Control pequeño')
        for (const [index, control] of controls.entries()) {
          const a = control.getBoundingClientRect()
          for (const other of controls.slice(index+1)) {
            const b = other.getBoundingClientRect()
            expect(a.bottom <= b.top || b.bottom <= a.top || a.right <= b.left || b.right <= a.left,
                   'Controles superpuestos')
          }
        }
      }
      const selected = () => d.activeElement === input && input.selectionStart === 0 &&
        input.selectionEnd === url.length && input.value === url
      if (enabled) {
        expect(w.writes.length === 0, 'Copia al cargar')
        button.focus()
        button.click()
        button.click()
        expect(w.writes.length === 1 && w.writes[0].value === url && !status.textContent, 'Doble copia')
        w.writes[0].resolve()
        await Promise.resolve()
        expect(status.textContent === done && status.offsetHeight && d.activeElement === button,
               'Confirmación o foco')
        button.click()
        expect(w.writes.length === 2 && !status.textContent, 'Reintento')
        w.writes[1].reject(new w.DOMException('Denegado', 'NotAllowedError'))
        await Promise.resolve()
        expect(selected() && status.textContent === manual && status.offsetHeight, 'Permiso denegado')
        expect(d.documentElement.scrollWidth <= d.documentElement.clientWidth, 'Desborde del aviso')
        button.focus()
        button.click()
        expect(w.writes.length === 3 && !status.textContent, 'Reintento tras rechazo')
        w.writes[2].resolve()
        await Promise.resolve()
        expect(status.textContent === done && w.writes.every(attempt => attempt.value === url),
               'Confirmación tras rechazo')
        Object.defineProperty(w.navigator, 'clipboard', {value:undefined})
        button.click()
        expect(selected() && status.textContent === manual && status.offsetHeight, 'Sin API de portapapeles')
      } else {
        expect(!w.writes && input.getAttribute('aria-describedby') === help.id &&
               help.textContent.includes(lang === 'es' ? 'Selecciona el enlace' : 'Select the link'),
               'Falta la instrucción de copia sin scripts')
        input.focus()
        input.select()
        expect(selected() && !status.textContent, 'No se puede seleccionar la dirección sin scripts')
      }
      expect(input.value === url && (!draft || draft.value === values[view]), 'Cambió el enlace o el borrador')
      if (enabled && ['26-previa','26-vacio','26-motivo'].includes(view)) {
        const field = d.getElementById('private_reason')
        const remaining = Number(field.form.dataset.remainingMs)
        expect(remaining > 0 && remaining <= 900000, 'Plazo inicial')
        field.value = 'Motivo pendiente'
        field.focus()
        const initial = w.Date.now
        w.Date.now = () => initial() + remaining
        d.dispatchEvent(new w.Event('visibilitychange'))
        w.Date.now = initial
        const expired = d.getElementById('preview-expired')
        expect(!field.value && !field.isConnected && !d.getElementById('confirm-editorial') &&
               !d.querySelector('.edit-message') && expired.offsetHeight, 'Vencimiento en la pestaña abierta')
        expect(d.activeElement === expired.querySelector('[role=alert]') &&
               expired.textContent.includes(lang === 'es' ? 'caducó' : 'expired'), 'Aviso y foco al vencer')
        const restore = expired.querySelector('button')
        const fields = new w.FormData(restore.form, restore)
        expect(fields.get('action') === 'edit' && fields.get('ticket') === 'muestra' &&
               !fields.has('private_reason'), 'Recuperar solo el mensaje público')
      }
    } catch (e) { error = String(e) }
    window.dump('""" + MARK + """' + JSON.stringify({id:frame.id, count, error}) + '\\n')
  }
})
</script>""")
    destination.write_text("\n".join(output), encoding="utf-8")
    return tests


if __name__ == "__main__":
    parser = ArgumentParser()
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--editorial", action="store_true", help="Solo la vista 26 a 390 y 1366 px")
    selection.add_argument("--cita", action="store_true", help="Solo el seguimiento de la objeción citada (05)")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="la-horda-seguimiento-") as directory:
        root = Path(directory)
        setup(root)
        room = None if args.editorial else dict(populate(root, participation=True))["mcp"].split("/")[2]
        page = root / "seguimiento.html"
        widths = (390, 1366) if args.editorial else WIDTHS
        tests = build(room, page, widths=widths, citation_only=args.cita)
        views = 1 if args.cita else 10 if args.editorial else 21
        check.assertEqual(len(tests), views * 2 * len(widths) * 2)
        firefox(root, page, tests)
