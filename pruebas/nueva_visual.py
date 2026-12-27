"""Vista 19 de La Horda. Formularios de Django en Firefox local, sin red ni envíos."""

from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from pruebas.formularios_visual import MARK, POLICY, firefox, public_page
from pruebas.portal_case import activation_id, activation_tab, administrator, check, setup, submit


def samples():
    from servidor.administracion.models import Project, ResearchTopic
    from servidor.administracion.proyectos import assign_topic

    browser, admin = administrator()
    attempt = activation_id(browser.get("/nueva/"))
    draft = dict(activation_id=attempt,
                 question="\r\n ¿Qué cambia junto al río?  ", context="\r\nDatos <b>ficticios</b> & agua\r\n  ",
                 topic="+", topic_title="Humedales", topic_title_en="Wetlands")

    def sample(response, lang, expected=None, overrides=None):
        from pruebas.portal_case import check_summary
        from servidor.administracion.configuracion import effective_settings

        check.assertIn("no-store", response.headers["Cache-Control"])
        value = activation_id(response)
        if expected is not None:
            check.assertEqual(value, expected)
        check_summary(response, lang, effective_settings(overrides))
        return public_page(response, lang).replace(value, "intento-ficticio")

    adjusted = dict(cfg_initial_depth="3", cfg_edition_frequency="Mensual")
    applied = {"tree": {"initial_depth": 3}, "publication": {"edition_frequency": "Mensual"}}
    pages = {}
    for lang in ("es", "en"):
        pages["empty", lang] = sample(browser.get("/nueva/", HTTP_ACCEPT_LANGUAGE=lang), lang)
    assign_topic(user=admin, projects=[], code="suelo", title="Suelo", title_en="Soil")
    assign_topic(user=admin, projects=[], code="largo", title="A" * 160)
    for lang in ("en", "es"):
        for case, changes, overrides in (
            ("draft", {}, None), ("existing", dict(topic="suelo"), None), ("long", dict(topic="largo"), None),
            ("question", dict(question=" ", retry="1"), None), ("topic_title", dict(topic_title="", retry="1"), None),
            ("topic", dict(topic="retirado", retry="1"), None), ("corrected", dict(retry="1"), None),
            # Cambiar de idioma conserva los ajustes. Un valor no válido no se aplica al resumen.
            ("settings", adjusted, applied), ("settings_error", dict(cfg_max_rounds="0", retry="1"), None),
        ):
            response = submit(browser, "/nueva/", {**draft, **changes, "language": lang})
            check.assertEqual(response.status_code, 200)
            pages[case, lang] = sample(response, lang, attempt, overrides)
        failed = submit(browser, "/nueva/", dict(draft, question=" "))
        check.assertEqual(failed.status_code, 400)
        pages["failure", lang] = sample(failed, lang, attempt)
        # Validación en servidor: el envío no crea nada y conserva todos los campos.
        failed = submit(browser, "/nueva/", dict(draft, cfg_max_rounds="0", cfg_initial_depth="3"))
        check.assertEqual(failed.status_code, 400)
        pages["settings_failure", lang] = sample(failed, lang, attempt, {"tree": {"initial_depth": 3}})
    check.assertEqual((Project.objects.count(), ResearchTopic.objects.count()), (0, 2))
    # Un intento nuevo por idioma. Verificar también el destino y el estado tras el reenvío.
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.models import ResearchEvent

    ids = set()
    for lang in ("es", "en"):
        tab = activation_tab(browser, lang)
        token = activation_id(tab.get("/nueva/"))
        fields = dict(draft, activation_id=token, **adjusted)
        created = submit(tab, "/nueva/", fields)
        project = Project.objects.exclude(pk__in=ids).get()
        ids.add(project.pk)
        path = f"/p/{project.pk}/"
        for response in (created, submit(tab, "/nueva/", fields)):
            check.assertEqual((response.status_code, response["Location"]), (302, path))
            check.assertNotIn(token, response["Location"])
        page = tab.get(path)
        check.assertEqual((page.status_code, page["Content-Language"]), (200, lang))
        check.assertIn(project.root.text, page.content.decode())
        check.assertEqual(project.settings_snapshot["overrides"], applied)
        changed = dict(fields, cfg_initial_depth="4", cfg_token_forecast="0", variant=project.pk)
        conflict = submit(tab, "/nueva/", changed)
        check.assertEqual(conflict.status_code, 409)
        pages["conflict", lang] = sample(conflict, lang, token, {
            **applied, "tree": {"initial_depth": 4}, "budget": {"token_forecast": 0}})
        check.assertEqual(Project.objects.count(), len(ids))
        start = ResearchEvent.objects.get(project_id=project.pk)
        check.assertEqual((start.kind, start.event_id, project.root.question_id), ("round.start", project.root_id, "P1"))
        check.assertEqual(start.data["activation"]["settings"]["overrides"], applied)
        check.assertFalse(FounderEvent.objects.exists())
    return pages


def report(pages, path):
    from servidor.administracion.configuracion import TEMPLATE_VERSION

    tests = {}
    with path.open("w", encoding="utf-8") as out:
        print('<!doctype html><html lang="es"><meta charset="utf-8">', POLICY,
              '<title>La Horda · Nueva investigación</title><style>iframe{display:block;border:0}</style>', file=out)
        for (case, lang), page in pages.items():
            for width in (320, 390, 768, 897, 1366):
                title = f"{case} · {lang} · {width}"
                tests[title] = dict(js=False)
                print(f'<iframe title="{title}" width="{width}" height="844" data-lang="{lang}" '
                      f'data-case="{case}" sandbox="allow-same-origin" srcdoc="{escape(page)}"></iframe>', file=out)
        print("<script>", Path(__file__).with_name("foco_visual.js").read_text(encoding="utf-8"),
              "const marker =", repr(MARK), ", templateVersion =", TEMPLATE_VERSION, file=out)
        print(r"""
addEventListener('load', () => {
  for (const frame of document.querySelectorAll('iframe')) {
    const d = frame.contentDocument, width = Number(frame.width)
    const {lang, case:phase} = frame.dataset
    const get = selector => d.querySelector(selector), all = selector => [...d.querySelectorAll(selector)]
    const rect = node => node.getBoundingClientRect()
    let count = 0, error, scale = 100
    function expect(ok, label) {
      count++
      if (!ok) throw new Error(label+' · '+scale+'%')
    }
    try {
      const form = get('#activation'), button = get('#activar'), toggle = get('button[name=language]')
      const topic = get('#topic'), details = get('#resumen details'), summary = get('#resumen')
      const footer = get('#before-activation'), implicit = [...form.elements].find(node => node.type === 'submit')
      const invalid = phase === 'failure' ? 'question' : ['question','topic','topic_title'].includes(phase) ? phase
                      : ['settings_error','settings_failure'].includes(phase) ? 'cfg_max_rounds' : ''
      const ajustes = get('#ajustes'), restore = get('#restaurar')
      const conflict = phase === 'conflict'
      const adjusted = conflict || ['settings','settings_error','settings_failure'].includes(phase)
      const cfg = ['cfg_edition_frequency','cfg_protocol_version','cfg_initial_depth',
                   'cfg_participation_threshold','cfg_max_rounds','cfg_token_forecast']
      expect(ajustes.open === adjusted && restore.checkVisibility() === adjusted, 'Ajustes abiertos solo con valores o avisos')
      expect(ajustes.querySelectorAll('.ajuste').length === 14 &&
             ajustes.querySelectorAll('.ajuste .hint').length === 14, 'Catorce opciones con su ayuda')
      expect(cfg.every(id => get('#'+id)?.form === form && !get('#'+id).required), 'Ajustes opcionales')
      if (restore) expect(restore.form === form && restore.formNoValidate && restore.name === 'restore' &&
                          new FormData(form, restore).get('activation_id') === 'intento-ficticio', 'Restaurar')
      if (phase === 'settings')
        expect(get('#cfg_initial_depth').value === '3' && get('#cfg_edition_frequency').value === 'Mensual',
               'Ajustes conservados al cambiar de idioma')
      if (invalid === 'cfg_max_rounds')
        expect(get('#cfg_max_rounds').value === '0' && get('#cfg_max_rounds-error').checkVisibility() &&
               get('#cfg_max_rounds').getAttribute('aria-describedby').split(' ')[0] === 'cfg_max_rounds-error',
               'Aviso legible del ajuste')
      expect(d.documentElement.lang === lang, 'Idioma')
      expect(!details.open && !get('pre').checkVisibility(), 'JSON opcional')
      expect(button.form === form && !button.formNoValidate && toggle.form === form && toggle.formNoValidate,
             'Cambio de idioma incluso sin pregunta')
      expect(implicit && !implicit.disabled && !implicit.formNoValidate && !new FormData(form, implicit).has('language'),
             'Intro debe validar y crear sin cambiar el idioma')
      expect([...form.elements].filter(node => node.type === 'submit' && node.hidden).length === 1 &&
             implicit.hidden && !implicit.name && !implicit.hasAttribute('formaction') && !implicit.checkVisibility(),
             'Intro crea el proyecto sin actualizar el resumen ni restaurar')
      expect(all(':required').length === 1 && get('#question').required, 'Validación nativa de la pregunta')
      expect(button.getAttribute('aria-describedby') === footer.id, 'Pie asociado al botón Crear proyecto')
      // F25A · Crear el proyecto y el inicio en P1 son acciones distintas.
      expect(button.textContent.trim() === (lang === 'en' ? 'Create project' : 'Crear proyecto'), 'Texto del botón')
      expect(form.getAttribute('action') === '/nueva/' && !button.name && !button.hasAttribute('formaction'),
             'El botón solo envía el alta')
      expect(footer.textContent.replace(/\s+/g, ' ').includes(lang === 'en'
               ? 'Creating the project does not start the agents’ work. Starting research at P1 requires administrator permission for this project and version.'
               : 'Crear el proyecto no inicia el trabajo de los agentes. Iniciar la investigación en P1 requiere un permiso del administrador para este proyecto y su versión.'),
             'Ayuda: el inicio se hace en P1')
      expect([...form.elements].every(node => !/start|inici|permi|planning|enable/i.test(node.name || '')) &&
             [...form.elements].filter(node => node.type === 'submit')
               .every(node => ['', 'preview', 'restore', 'language', ...(conflict ? ['copy_draft','reuse'] : [])].includes(node.name)),
             'Sin controles de inicio ni permisos en el alta')
      expect((get('[aria-invalid=true]')?.id || '') === invalid && !!get('[role=alert]') === (!!invalid || conflict), 'Aviso')
      if (conflict) {
        const links = all('#activation-error a'), copy = get('#copy-draft')
        expect(links.length === 2 && links[0].hash === '#cfg_initial_depth' && links[0].textContent.includes('3 → 4') &&
               links[1].hash === '#cfg_token_forecast' && links[1].textContent.includes(
                 lang === 'es' ? 'Por definir → 0' : 'To be defined → 0'), 'Diferencias del envío confirmado')
        const data = new FormData(form, copy)
        expect(copy.formNoValidate && data.get('copy_draft') === '1' && data.get('variant') &&
               data.get('cfg_initial_depth') === '4' && data.get('cfg_token_forecast') === '0' &&
               !new FormData(form, button).has('copy_draft'), 'El borrador se copia sin crear')
      }
      if (invalid) expect(get('[role=alert] a').hash === '#'+invalid, 'Corrección del campo')
      const fields = new FormData(form, toggle)
      const hidden = all('input[type=hidden][name=activation_id]:enabled')
      expect(hidden.length === 1 && hidden[0].form === form && hidden[0].value === 'intento-ficticio',
             'Único intento oculto habilitado')
      const attempt = hidden[0].value
      const submitters = [...form.elements].filter(node => node.type === 'submit')
      expect(submitters.includes(button) && submitters.includes(toggle), 'Envíos asociados al formulario')
      for (const data of [new FormData(form), ...submitters.map(node => new FormData(form, node))]) {
        const ids = data.getAll('activation_id')
        expect(ids.length === 1 && ids[0] === attempt, 'Un mismo intento incluso después de corregir')
      }
      expect(all('a').every(a => !a.href.includes(attempt) && !a.textContent.includes(attempt)) &&
             !summary.innerText.includes(attempt), 'Intento fuera de enlaces y resumen')
      expect(fields.get('language') === (lang === 'es' ? 'en' : 'es') && !new FormData(form, button).has('language'),
             'Idioma y activación son acciones distintas')
      expect(cfg.every(id => fields.get(id) === get('#'+id).value), 'El cambio de idioma envía los ajustes')
      if (phase !== 'empty') {
        expect(fields.get('context') === '\nDatos <b>ficticios</b> & agua\n  ', 'Contexto y saltos')
        expect(fields.get('question') === (invalid === 'question' ? ' ' : '\n ¿Qué cambia junto al río?  '), 'Pregunta')
      }
      const selected = topic.value
      expect(selected === ({empty:'', existing:'suelo', long:'largo', topic:'retirado'}[phase] ?? '+'), 'Selección')
      for (const value of ['+', '', ...(phase === 'empty' ? [] : ['suelo']), selected]) {
        topic.value = value
        const names = value === '+' ? ['topic_title', 'topic_title_en'] : []
        const controls = all('#activation :is(textarea,select,input,summary,button)').filter(node => node.checkVisibility())
        const expected = [...(conflict ? ['copy-draft'] : []), 'question', 'context', 'topic', ...names, 'summary',
                          ...(conflict ? ['variant','copiar'] : []), ...(adjusted ? [...cfg, "actualizar", "restaurar"] : []),
                          'summary', 'activar']
        expect(controls.length === expected.length && controls.every((node, i) =>
               (node.id || node.localName) === expected[i] && node.tabIndex === 0 && !node.disabled),
               'Orden de tabulación según el tema')
        const required = controls.filter(node => node.required || node.getAttribute('aria-required') === 'true')
        expect(required.map(node => node.id).join() === (value === '+' ? 'question,topic_title' : 'question'),
               'Nombre obligatorio solo al crear un tema')
        if (invalid) expect(get('[role=alert] a').checkVisibility() === (invalid !== 'topic_title' || value === '+'),
                            'El aviso de nombre solo enlaza a un campo visible')
      }
      if (phase === 'existing') expect(topic.selectedOptions[0].text === (lang === 'en' ? 'Soil' : 'Suelo'), 'Nombre')
      for (const control of all('#activation [aria-describedby]'))
        expect(control.getAttribute('aria-describedby').split(' ').every(id => d.getElementById(id)), 'Descripción')
      for (scale of [100,200]) {
        d.documentElement.style.fontSize = scale+'%'
        for (const opened of [false,true]) {
          details.open = opened
          expect(d.documentElement.scrollWidth <= d.documentElement.clientWidth, 'Ancho de la página')
          for (const node of all('header,main,h1,h2,h3,.box,dl,dt,dd,details,summary,pre,label,p,#activar')) {
            const box = rect(node)
            if (node.checkVisibility()) expect(box.left >= 0 && box.right <= width+.1 && node.scrollWidth <= node.clientWidth+1,
                                  'Desborde '+node.tagName+' '+node.className)
          }
          if (width <= 896) {
            expect(rect(get('#activation .box')).bottom <= rect(summary).top, 'Orden móvil')
            for (const [control, hint] of [[get('#question'), get('#public')], [topic, get('#placement')]]) {
              const box = rect(control), help = rect(hint)
              expect(box.height && box.left >= 0 && box.right <= width+.1 &&
                     hint.checkVisibility() && help.height && help.top >= box.bottom,
                     'Ayuda debajo de '+control.id)
              expect(control.getAttribute('aria-describedby').split(' ').includes(hint.id),
                     'Ayuda asociada a '+control.id)
            }
            expect(topic.selectedOptions[0].value === selected && topic.selectedOptions[0].text.trim(),
                   'Tema elegido')
          }
          expect(all('#resumen dd').every(node => rect(node).height && rect(node).bottom <= rect(details).top),
                 'Resumen antes del detalle técnico')
          expect(rect(details).bottom <= rect(footer).top && rect(footer).height && rect(footer).bottom <= rect(button).top,
                 'Pie visible entre el detalle técnico y la activación')
          if (opened) expect(rect(get('pre')).height && JSON.parse(get('pre').textContent).template.version === templateVersion,
                             'Detalle técnico')
        }
        details.open = false
        const controls = all('header a,header button,main a,textarea,input,select,summary,#activar,#actualizar,#restaurar,#copy-draft,#copiar')
                         .filter(node => node.checkVisibility() && rect(node).width)
        const boxes = controls.map(rect)
        for (let i=0; i<boxes.length; i++) {
          const a = boxes[i]
          expect(a.height >= 44 && a.width >= 44, 'Área de '+controls[i].tagName)
          for (let j=i+1; j<boxes.length; j++) {
            const b = boxes[j]
            expect(a.right <= b.left || a.left >= b.right || a.top >= b.bottom || a.bottom <= b.top,
                   'Solapamiento '+[i,j].map(k => (controls[k].id || controls[k].hash || controls[k].tagName)
                     +' '+boxes[k].top+'–'+boxes[k].bottom).join(' / '))
          }
        }
        probeFocus(d, controls, expect)
      }
    } catch (e) { error = String(e) }
    emit(frame.title, count, error ? [error] : [])
  }
})
</script></html>""", file=out)
    return tests


if __name__ == "__main__":
    with TemporaryDirectory(prefix="la-horda-nueva-") as directory:
        root = Path(directory)
        setup(root)
        path = root / "nueva.html"
        tests = report(samples(), path)
        check.assertEqual(len(tests), 130)
        firefox(root, path, tests)
        print("Vista 19 · ES/EN · 320, 390, 768, 897 y 1366 px · texto al 100 y al 200 %")
