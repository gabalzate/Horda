"""Vistas 24 y 25. Fichas de Django en Firefox local, sin envíos ni recursos externos."""

from html import escape
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from pruebas.ficha_ayuda import actions, card, translate_management
from pruebas.formularios_visual import MARK, POLICY, WIDTHS, firefox, public_page
from pruebas.portal_case import activation_tab, administrator, check, client, setup, submit
from pruebas.revision_aportes_case import reserve
from pruebas.salas import sample
from pruebas.validacion_aportes_case import draft


def samples():
    from servidor.investigacion import asignacion_aportes, ayuda
    from servidor.investigacion.acciones import timeline

    browser, admin = administrator()
    project = sample(admin, waiting=True)
    key = project.pk
    panel = f"/gestion/p/{key}/"
    endpoint = panel + "ayuda/H04/"
    rows = timeline(key)
    call = rows.get(kind="help.request")
    pages = {}

    def save(phase, conflict=None):
        last = rows.last()
        responses = {}
        for lang in ("es", "en"):
            browser.defaults["HTTP_ACCEPT_LANGUAGE"] = lang
            response = submit(browser, endpoint, conflict) if conflict else browser.get(panel)
            check.assertEqual(response.status_code, 409 if conflict else 200)
            check.assertIn("no-store", response.headers["Cache-Control"])
            pages[phase, lang] = public_page(response, lang)
            responses[lang] = response
        check.assertEqual(rows.last(), last)
        return responses

    save("espera")
    first = actions(card(browser, panel, "H04"))
    detail = dict(first["detail"], action="detail", reason="Comprobar <turno> & fecha.")
    delegation = dict(first["delegate"], action="delegate", responsible="Mesa del campus",
                      reason="Consultar al equipo de tarifas.")
    check.assertEqual(submit(browser, endpoint, delegation).status_code, 302)
    pending = save("conflicto", detail)
    decline = dict(actions(card(browser, panel, "H04"))["decline"], action="decline", reason="Sin disponibilidad.")
    check.assertEqual(submit(browser, endpoint, decline).status_code, 302)
    save("renuncia")
    # La acción sigue visible, pero la revisión cambió entre el aviso y el selector.
    declined = rows.last()
    for source, target in (("es", "en"), ("en", "es")):
        tab = activation_tab(browser, source)
        translated = translate_management(tab, pending[source], endpoint, target)
        pages["traducida", target] = public_page(translated, target)
    check.assertEqual(rows.last(), declined)
    save("sin-accion", dict(decline, reason="Motivo descartado"))
    new = dict(actions(card(browser, panel, "H04"))["delegate"], action="delegate",
               responsible="Oficina Norte", reason="Coordinación del nuevo turno.")
    check.assertEqual(submit(browser, endpoint, new).status_code, 302)

    author = client()
    path = f"/p/{key}/ayuda/H04/{call.event_id}/"
    excerpts = ("Oficina del campus, 2030-01-15. Vigente en 2030, limpieza incluida.",
                "Turno completo de 2,5 horas por 30 EUR. No se reserva por horas.")
    answer = dict(draft(author.get(path)), citation="https://campus.example.org/turnos.pdf",
                  passage=" ".join(excerpts), answer_origin="Campus", answer_issued_on="2030-01-15",
                  answer_validity="2030", answer_services="Limpieza", answer_currency="EUR",
                  answer_amount="30", answer_billing_unit="shift", answer_duration="2",
                  answer_billing_rule="Solo turnos completos.")
    receipt = submit(author, path, answer).url
    save("recibida")
    task, = asignacion_aportes.pending_tasks(key)
    reviewer = reserve(key, task, "Sol")
    save("asignada")
    review = ayuda.verify(key, "H04", **reviewer, response_sequence=task.response_sequence,
                          accepted=False, consumers=[], reason="¿Cuántas horas dura el turno?",
                          pending_fields=["duration"], excerpt_values={"duration": "2,5"})
    save("aclaracion")
    correction = dict(review=str(review.pk), answer_duration="2,5")
    check.assertEqual(submit(author, receipt + "completar/", correction).url, receipt)
    save("corregida")
    task, = asignacion_aportes.pending_tasks(key)
    ayuda.verify(key, "H04", **reserve(key, task, "Luz"), response_sequence=task.response_sequence,
                 accepted=True, consumers=["P23", "P31"], clarification_sequence=task.evidence_sequence,
                 reason="Duración cotejada con la cotización.", excerpts=excerpts)
    save("validada")
    save("cerrada", detail)
    return pages


def private_samples():
    from pruebas.validacion_privada_case import exercise

    pages = {}

    def save(phase, browser, panel):
        for lang in ("es", "en"):
            response = browser.get(panel, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertIn("no-store", response.headers["Cache-Control"])
            pages[phase, lang] = public_page(response, lang)

    exercise(save=save)
    return pages


def report(pages, path):
    tests = {}
    with path.open("w", encoding="utf-8") as out:
        print('<!doctype html><meta charset="utf-8">', POLICY, '<style>iframe{display:block;border:0}</style>', file=out)
        for (phase, lang), html in pages.items():
            for width in WIDTHS:
                name = f"{phase}/{lang}/{width}"
                tests[name] = dict(js=False)
                print(f'<iframe title="{name}" width="{width}" height="844" sandbox="allow-same-origin" '
                      f'srcdoc="{escape(html)}"></iframe>', file=out)
        print("""
<script>
addEventListener('load', () => {
  for (const frame of document.querySelectorAll('iframe')) {
    const d = frame.contentDocument, [phase, lang, width] = frame.title.split('/')
    const all = sel => [...d.querySelectorAll(sel)]
    const one = sel => d.querySelector(sel)
    const rect = el => el.getBoundingClientRect()
    let count = 0, error
    function expect(ok, message) {
      count++
      if (!ok) throw new Error(message)
    }
    try {
      expect(d.documentElement.lang === lang && frame.contentWindow.innerWidth === +width,'Idioma o ancho')
      expect(all('#ayuda-H04,#ayuda-H997').length === 1 && all('.dependency').length === 2,'Solicitud compartida')
      expect(one('.branch-effect a').getAttribute('href').endsWith('?pregunta=P30#ficha'),'Enlace a P30')
      const status = one('.case-roles').textContent
      expect(status.includes(lang === 'es' ? 'Verifica la cotización' : 'Quote reviewer'),'Verificación')
      if (one('#ayuda-H997')) {
        const es = lang === 'es'
        const labels = {
          'pendiente': es ? 'Pendiente de asignación' : 'Awaiting assignment',
          'sin-acceso': es ? 'Sin revisor autorizado' : 'No authorized reviewer',
          'asignada-privada': es ? 'En revisión por Luz' : 'Under review by Luz',
          'corregida-privada': es ? 'Pendiente de asignación' : 'Awaiting assignment',
        }
        if (labels[phase]) expect(status.includes(labels[phase]), 'Asignación')
        expect(!d.body.innerHTML.includes('CandidatoOculto'), 'Candidatura descartada')
        const ids = all('#ayuda-H997, #ayuda-H997 [id]').map(el => el.id)
        expect(new Set(ids).size === ids.length, 'ID únicos en la tarjeta')
        for (const id of ids) expect(all('[id="'+id+'"]').length === 1, 'ID sin repetir '+id)
        for (const el of all('#ayuda-H997 [aria-labelledby], #ayuda-H997 [aria-describedby], #ayuda-H997 a[href^="#anexo-"]')) {
          const refs = ((el.getAttribute('aria-labelledby') || '')+' '+(el.getAttribute('aria-describedby') || '')+' '+
                        (el.hash || '').replace('#','')).trim().split(/ +/).filter(Boolean)
          for (const id of refs) {
            const ref = d.getElementById(id)
            expect(ref && ref.closest('article') === el.closest('article'), 'Referencia dentro de su tarjeta '+id)
          }
        }
        if (phase === 'pendiente' || phase === 'aclaracion-privada') {
          const ask = phase === 'pendiente'
          const button = one('button[value='+(ask ? 'request_clarification' : 'clarify')+']')
          button.closest('details').open = true
          const field = button.form.querySelector(ask ? 'input[name=criterion]' : 'textarea[name=response]')
          field.focus()
          expect(field === d.activeElement && field.labels.length === 1 && field.required, 'Foco y etiqueta')
          expect(!button.form.checkValidity() && !button.form.querySelector('[name=consumers]'), 'Campos privados')
        }
        const n = ['sin-usos','uso-P23','uso-P31'].indexOf(phase)
        if (n >= 0) {
          expect(one('.case-entry').innerText.includes(es ? n+' de 2 usos autorizados' :
                                                       n+' of 2 uses authorized'), 'Usos junto al dictamen')
          expect(all('[name=consumers]').length === 2-n, 'Ramas disponibles')
        }
        if (phase === 'prueba' || phase === 'aportar-prueba') {
          const card = one('#ayuda-H997')
          expect(!card.querySelector('button[value=accept],button[value=extend],[name=consumers],[name^=target_]'),
                 'La recepción de una prueba no concede usos')
        }
        if (phase === 'prueba') {
          const pending = one('[data-status=evidence]').innerText
          expect(pending.includes('Oficina de Tarifas') && pending.includes('P23, P31'), 'Prueba y responsable')
          expect(one('.case-entry').innerText.includes(es ? '0 de 2 usos autorizados' :
                                                       '0 of 2 uses authorized'), 'Dictamen sin usos')
          expect(one('.case-usage').innerText.includes(es ? 'Dictámenes con medición' :
                                                       'Assessments with measurements'), 'Cobertura de mediciones')
          expect(!one('button[value=intervene]') && !one('button[value=extend]'), 'Bloqueo')
        }
        if (phase === 'aportar-prueba') {
          const button = one('button[value=provide_evidence]'), entry = button.closest('.case-entry')
          const detail = button.closest('details')
          const link = one('[data-status=evidence] a[href^="#anexo-"]')
          const summary = detail.querySelector('summary')
          expect(link.hash === '#' + summary.id && link.innerText === summary.innerText, 'Acceso desde la intervención')
          summary.focus()
          expect(summary === d.activeElement, 'Foco de la petición')
          expect(entry.contains(d.getElementById(button.getAttribute('aria-describedby'))), 'Respuesta identificada')
          expect(entry.innerText.includes(es ? 'Prueba pendiente' : 'Evidence needed'), 'Petición junto al anexo')
          detail.open = true
          for (const field of [button.form.elements.reference, button.form.elements.evidence]) {
            field.focus()
            expect(field.required && field.labels.length === 1 && d.activeElement === field, 'Anexo accesible')
          }
          expect(!button.form.checkValidity() && !button.form.elements.consumers, 'Sin usos al aportar')
          expect(!button.form.elements.excerpt && button.form.querySelectorAll('button[name=action]').length === 1,
                 'Recepción del anexo por separado')
          const refs = summary.getAttribute('aria-labelledby').split(' ')
          expect(refs.length === 2 && refs.every(id => entry.contains(d.getElementById(id))), 'Nombre del anexo en su bloque')
          expect(d.getElementById(refs[0]).innerText === summary.innerText &&
                 d.getElementById(refs[1]) === entry.querySelector('p.hint[id^=respuesta-]'), 'Nombre accesible ligado a la respuesta')
          for (const box of all('#ayuda-H997 .case-entry details')) {
            const head = box.querySelector('summary'), owner = box.closest('.case-entry')
            head.focus()
            expect(head === d.activeElement && owner.contains(head), 'Recorrido de foco de los detalles')
            for (const id of (head.getAttribute('aria-labelledby') || '').split(' ').filter(Boolean))
              expect(owner.contains(d.getElementById(id)), 'El detalle no hereda referencias ajenas')
          }
        }
        if (phase === 'prueba-recibida' || phase === 'revision-anexo') {
          const box = one('[data-status=evidence]').innerText
          expect(box.includes(es ? 'Prueba recibida · Pendiente de revisión' : 'Proof received · Awaiting review') &&
                 box.includes('P23, P31') && !one('button[value=provide_evidence]'), 'Anexo y bloqueo')
          expect(!one('button[value=extend],button[value=accept]'), 'No se autoriza el uso')
          expect(!one('a[href^="#anexo-"]'), 'Sin segunda petición')
          expect(status.includes('Zoe') === (phase === 'revision-anexo'), 'Reserva del anexo')
        }
      }
      if (phase === 'asignada') expect(status.includes('Sol') && status.includes('Oficina Norte'),'Papeles')
      if (phase === 'validada') expect(status.includes('Luz') && !one('.case-roles time'),'Validación')
      if (phase === 'renuncia') {
        const link = one('.case-handover a'), field = one('#asignar-H04')
        expect(link.hash === '#asignar-H04' && field.closest('details').open,'Asignar responsable')
        field.focus()
        expect(d.activeElement === field && field.labels.length === 1,'Foco de la asignación')
        const form = field.form, implicit = [...form.elements].find(el => el.type === 'submit')
        const confirm = form.querySelector('button[name=action]'), Data = frame.contentWindow.FormData
        expect(implicit.hidden && implicit.disabled && !new Data(form).has('action') &&
               new Data(form, confirm).get('action') === 'delegate','Solo el botón confirma la asignación')
        expect(one('.case-history summary').innerText.includes(lang === 'es' ?
          '2 gestiones · 0 dictámenes' : '2 management actions · 0 assessments'),'Historial')
      }
      if (phase === 'conflicto') {
        const link = one('.case-change a'), box = one('#revisar-motivo')
        expect(box.open && link.hash === '#' + box.id && box.querySelector('button').value === 'detail','Revisión')
        const literal = 'Comprobar <turno> & fecha.'
        const forms = all('#ayuda-H04 .case-actions form')
        expect(forms.length > 1 && !one('turno') &&
               all('.interventions textarea').filter(t => t.value).length === 1, 'Motivo aislado')
        for (const action of forms) {
          const reason = action.querySelector('textarea[name=reason]')
          expect(reason && reason.labels.length === 1, 'Etiqueta nativa del motivo')
          const label = reason.labels[0]
          expect(label.control === reason && label.closest('form') === action &&
                 [...label.childNodes].some(n => n.nodeType === 3 && n.textContent.trim()),
                 'Etiqueta del motivo vacía o ajena a su gestión')
          const detail = action.querySelector('button[name=action]').value === 'detail'
          expect(reason.value === (detail ? literal : ''), 'Motivo literal solo al pedir detalles')
        }
        const selector = one('button[name=language]'), form = box.querySelector('form')
        const data = new frame.contentWindow.FormData(form, selector)
        expect(selector.form === form && selector.formNoValidate && data.has('help_notice') &&
               data.get('language') !== lang && !data.has('action') &&
               data.get('reason') === literal, 'Traducir sin confirmar')
        expect(box.querySelector('button').textContent === (lang === 'es' ?
               'Confirmar y enviar' : 'Confirm and submit'),'Confirmación')
      }
      if (phase === 'traducida') {
        const form = one('button[name=language]').form
        expect(one('[data-status=waiting]') && one('.case-handover') && !one('#revisar-motivo') &&
               !all('.interventions textarea').some(t => t.value) &&
               !d.body.textContent.includes('Comprobar <turno>'), 'Versión distinta sin borrador')
        expect(one('.case-change').textContent.includes(lang === 'es' ? 'No se conservó el texto.' :
               'Your text was discarded.'), 'Aviso traducido')
        expect(form.hidden && !form.querySelector('[name=action],[name=reason]') &&
               one('button[value=detail]').textContent !== (lang === 'es' ? 'Confirmar y enviar' :
               'Confirm and submit'), 'Nueva gestión separada')
      }
      if (phase === 'sin-accion' || phase === 'cerrada')
        expect(one('.case-change') && !one('#revisar-motivo') && !d.body.textContent.includes('Motivo descartado'),
               'Acción retirada')
      for (const scale of [100,200]) {
        d.documentElement.style.fontSize = scale+'%'
        for (const box of all('.interventions details')) {
          box.open = true
          for (const input of box.querySelectorAll('input:not([type=hidden],[hidden]), textarea, button')) {
            const target = input.matches('[type=checkbox],[type=radio]') ? input.labels[0] : input
            expect(rect(target).height >= 44 && rect(target).right <= +width + .1,'Control '+input.name+' '+scale)
          }
        }
        expect(d.documentElement.scrollWidth <= d.documentElement.clientWidth, 'Página '+scale)
        for (const node of all('.case-change,.interventions :is(summary,div,dl,dt,dd,p,li,a,label,button,form)')) {
          const r = rect(node)
          if (!r.width) continue
          expect(r.left >= 0 && r.right <= +width+.1 && node.scrollWidth <= node.clientWidth+1,
                 'Desborde '+scale+' '+node.tagName+' '+node.className+' '+node.textContent.trim().slice(0,32))
        }
        for (const group of all('.case-grid,.case-roles,.case-actions')) {
          const boxes = [...group.children].map(rect)
          for (const [i,a] of boxes.entries()) for (const b of boxes.slice(i+1))
            expect(a.right <= b.left || a.bottom <= b.top, 'Solapamiento '+group.className)
        }
      }
    } catch (e) { error = String(e) }
    window.dump('""" + MARK + """'+JSON.stringify({id:frame.title,count,error})+'\\n')
  }
})
</script>""", file=out)
    return tests


if __name__ == "__main__":
    with TemporaryDirectory(prefix="la-horda-gestion-") as directory:
        root = Path(directory)
        setup(root)
        path = root / "gestion.html"
        private = sys.argv[1:] == ["--privada"]
        cases = report(private_samples() if private else samples(), path)
        check.assertEqual(len(cases), (13 if private else 11) * 2 * len(WIDTHS))
        firefox(root, path, cases)
        print("Vista", 25 if private else 24, "· ES/EN · 320, 390, 768 y 1366 px · texto al 100 y al 200 %")
