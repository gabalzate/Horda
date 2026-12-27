"""T042 y T048 · Selector de idioma y regreso del corte público al panel privado."""
from urllib.parse import urlsplit

from django.test.html import parse_html

from pruebas.portal_case import check, client, submit


def elements(parent, tag=None, **attrs):
    for node in parent.children:
        if isinstance(node, str):
            continue
        if (tag is None or node.name == tag) and attrs.items() <= dict(node.attributes).items():
            yield node
        yield from elements(node, tag, **attrs)


def language_destination(document):
    form, = elements(document, "form", action="/idioma/", method="post", **{"class": "language"})
    field, = elements(form, "input", name="next", type="hidden")
    return dict(field.attributes)["value"]


def notice_form(document, endpoint, language):
    """Selector de un conflicto privado. Solo el botón de confirmación aporta la acción."""
    button, = elements(document, "button", type="submit", name="language", value=language, lang=language)
    check_language_button(button, language)
    attrs = dict(button.attributes)
    check.assertIn("formnovalidate", attrs)
    form, = elements(document, "form", id=attrs["form"], method="post", action=endpoint)
    implicit, = elements(document, "input", type="submit", form=attrs["form"])
    check.assertIn("disabled", dict(implicit.attributes))
    check.assertFalse(any(elements(form, "input", name="action")))
    check.assertFalse(any(elements(form, "input", name="reason")))
    check.assertFalse(any(elements(form, name="private_reason")))
    check.assertFalse(any(elements(form, name="evidence")))
    return form


def check_language_button(button, locale):
    """El botón, también sin JavaScript, se anuncia en el idioma de destino."""
    name, action = ("Español", "Cambiar a español") if locale == "es" else ("English", "Switch to English")
    check.assertEqual((button.children[-1], dict(button.attributes)["aria-label"]), (name, action))


def switch_language(guest, document, locale, *, fragment=""):
    """Seguir el selector de lectura. Los borradores tienen su propio formulario."""
    form, = elements(document, "form", action="/idioma/", method="post", **{"class": "language"})
    button, = elements(form, "button", type="submit", name="language", value=locale, lang=locale)
    check.assertNotIn("form", dict(button.attributes))
    check_language_button(button, locale)
    csrf, = elements(form, "input", name="csrfmiddlewaretoken")
    destination = language_destination(document)
    if fragment:
        check.assertEqual(len(list(elements(document, id=fragment))), 1)
        destination += "#" + fragment
    response = guest.post("/idioma/", dict(language=locale, next=destination,
                                            csrfmiddlewaretoken=dict(csrf.attributes)["value"]))
    check.assertEqual((response.status_code, response.url), (302, destination))
    changed = guest.get(response.url)
    check.assertEqual((changed.status_code, changed.headers["Content-Language"]), (200, locale))
    html = changed.content.decode()
    check.assertIn(f'<html lang="{locale}">', html)
    if fragment:
        check.assertEqual(len(list(elements(parse_html(html), id=fragment))), 1)
    return html


def check_management_navigation(manager, project):
    """Del panel al corte de H04 y de vuelta, alternando el idioma en cada paso."""
    from pruebas.paginacion_case import href, one, query
    from servidor.investigacion.acciones import timeline

    rows = timeline(project.pk)
    before = rows.count()
    cut = rows.get(kind="help.request").sequence
    path = f"/gestion/p/{project.pk}/"
    home = parse_html(manager.get("/").content.decode())
    one(home, "a", href=path)
    one(home, "a", href="/gestion/ontologia/")
    params = dict(desde="0", hasta=str(cut), consumo="semana")
    panel = parse_html(manager.get(path, dict(params, nota="omitir")).content.decode())
    destination = language_destination(panel)
    check.assertEqual(query(destination), {k: [v] for k, v in params.items()})
    for lang, other in (("en", "es"), ("es", "en")):
        panel = parse_html(switch_language(manager, panel, lang, fragment="participacion"))
        check.assertEqual(language_destination(panel), destination)
        branch = one(one(panel, id="causa-P17"), "section", **{"data-question": "P23"})
        link = href(one(branch, "a"))
        question = parse_html(manager.get(link).content.decode())
        position = query(language_destination(question))
        check.assertEqual(position, dict(query(link), vista=["arbol"]))
        check.assertEqual((position["pregunta"], position["corte"]), (["P23"], [str(cut)]))
        translated = parse_html(switch_language(manager, question, other, fragment="ficha"))
        check.assertEqual(query(language_destination(translated)), position)
        check.assertIn("P23 · v1", one(translated, id="ficha"))
        back = href(one(translated, "a", href=destination + "#observatorio"))
        panel = parse_html(manager.get(back).content.decode())
        check.assertEqual(language_destination(panel), destination)
        # El acceso compartido sigue siendo público y excluye el retorno de esta sesión.
        visitor = client()
        public = parse_html(visitor.get(link).content.decode())
        check.assertNotIn("panel", query(language_destination(public)))
        check.assertFalse(any(elements(public, "a", href=back)))
        check.assertEqual(visitor.get(back).status_code, 403)
        # Empezar el siguiente recorrido en el idioma contrario.
        panel = parse_html(switch_language(manager, panel, lang, fragment="cobertura"))
    check.assertEqual(rows.count(), before)
    print("La Horda · Panel y P23 · 2 recorridos · corte, consumo y retorno de sesión")


def check_live_language(manager, project):
    """El selector mantiene la rama y el periodo, nunca parámetros no reconocidos."""
    import json
    from pruebas.paginacion_case import href, one, query
    from pruebas.portal_case import activation_tab

    panel = f"/gestion/p/{project.pk}/"
    tab = activation_tab(manager, "es")
    response = tab.get(panel, dict(pregunta="P31", consumo="semana", nota="ignorar"))
    check.assertEqual((response.status_code, response["Content-Language"]), (200, "es"))
    page = parse_html(response.content.decode())
    for lang, action in (("es", "Completar los requisitos de P17, P30."),
                         ("en", "Complete the requirements for P17, P30.")):
        check.assertIn(("lang", lang), page.attributes)
        region = one(page, id="actividad-viva", **{"data-proyecto": project.pk, "data-pregunta": "P31"})
        selected = one(region, "a", **{"data-question": "P31", "aria-current": "true"})
        check.assertIn("Todas" if lang == "es" else "All", one(region, "a", **{"data-question": ""}))
        destination = language_destination(page)
        check.assertEqual(urlsplit(destination).path, panel)
        check.assertEqual(query(destination), dict(consumo=["semana"], pregunta=["P31"]))
        check.assertEqual(href(selected), destination + "#actividad-viva")
        check.assertEqual(json.loads(one(page, "script", id="actividad-accion").children[0]), action)
        if lang == "es":
            page = parse_html(switch_language(tab, page, "en", fragment="actividad-viva"))


def check_start_language(manager, admin):
    """Las rutas de gestión traducen el primer hito, la incidencia y el rechazo sin dar permiso."""
    from django.contrib.auth import get_user_model
    from pruebas.paginacion_case import one
    from pruebas.portal_case import activation_tab
    from servidor.administracion.proyectos import activate
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    title = "¿Qué sala queda libre?"
    project = activate(user=admin, question=title)
    root = f"/p/{project.pk}/?vista=red&pregunta=P1"
    panel = f"/gestion/p/{project.pk}/"
    founders, start = panel + "fundadores/", panel + "iniciar/"
    fields = dict(event_id=project.root_id, target_version="V1", estimated_minutes=6, estimated_tokens=90, margin=10)
    staff = client()
    staff.force_login(get_user_model().objects.create_user(username="personal-idioma", is_staff=True))
    initial = FounderEvent.objects.count()
    for lang, other in (("es", "en"), ("en", "es")):
        en = lang == "en"
        tab = activation_tab(manager, lang)
        response = tab.get(root)
        check.assertEqual((response.status_code, response["Content-Language"]), (200, lang))
        check.assertIn("no-store", response["Cache-Control"])
        page = parse_html(response.content.decode())
        state = one(page, id="inicio-estado")
        progress = one(state, "ol", id="inicio-sondeo", **{"data-question": "P1", "data-root": "P1",
                        "data-project": project.pk, "data-version": "V1", "data-execution": ""})
        rows = list(elements(progress, "li"))
        check.assertEqual([dict(row.attributes)["data-stage"] for row in rows], ["start", "activity", "critique", "offer"])
        labels = (("Start", "Founder activity", "Critique", "First offer") if en else
                  ("Inicio", "Actividad de los fundadores", "Crítica", "Primera oferta"))
        for row, label in zip(rows, labels):
            check.assertIn(("data-reached", "0"), row.attributes)
            check.assertIn(label, row)
        check.assertFalse(any(elements(page, id="inicio-sondeo-script")))
        one(state, "a", href=panel + "#observatorio")
        check.assertIn("Manage founders and limits" if en else "Gestionar fundadores y límites",
                       one(state, "a", href=founders))
        history = parse_html(tab.get(root + "&corte=1").content.decode())
        check.assertFalse(any(elements(history, id="inicio-estado")))
        response = submit(tab, start, fields)
        check.assertEqual((response.status_code, response["Content-Language"]), (409, lang))
        error = parse_html(response.content.decode())
        check.assertIn("Connect the fund for the current period first." if en else
                       "Conecta primero el fondo para el periodo vigente.", one(error, role="alert"))
        # El selector después del POST debe llevar a una lectura válida del mismo proyecto.
        check.assertEqual(language_destination(error), founders)
        changed = parse_html(switch_language(tab, error, other))
        check.assertIn("Fundadores" if en else "Founders", one(changed, "h1"))
        check.assertIn(title, one(changed, "h2", id="project"))
        one(changed, "a", href=root)
        for reader in (client(), staff):
            reader.defaults["HTTP_ACCEPT_LANGUAGE"] = lang
            public = parse_html(reader.get(root).content.decode())
            check.assertFalse(any(elements(public, id="inicio-estado")))
            check.assertFalse(any(elements(public, "a", href=founders)))
            for denied in (reader.get(founders), submit(reader, start, fields)):
                check.assertEqual((denied.status_code, denied["Content-Language"]), (403, lang))
                refusal = parse_html(denied.content.decode())
                check.assertIn(("lang", lang), refusal.attributes)
                check.assertIn("Access denied" if en else "Acceso denegado", one(refusal, "h1"))
                check.assertNotIn(title, refusal)
                check.assertNotIn(project.pk, denied.content.decode())
            fallback = reader.get(founders, HTTP_ACCEPT="application/json")
            check.assertEqual(fallback.status_code, 403)
            check.assertNotIn("La Horda", fallback.content.decode())
    check.assertEqual(list(timeline(project.pk).values_list("kind", flat=True)), ["round.start"])
    check.assertEqual(FounderEvent.objects.count(), initial)


def check_help_language(manager, project):
    """En el aviso y el historial solo se traduce la coordinación pública de origen."""
    from django.db import transaction
    from pruebas.ficha_ayuda import actions, card, translate_management
    from pruebas.portal_case import activation_tab
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline

    panel = f"/gestion/p/{project.pk}/"
    endpoint = panel + "ayuda/H992/"
    rows = timeline(project.pk)
    original = "Coordinación del ensayo"
    fields = dict(actor_id="Vega", category="datos", responsible=original,
                  attempts="Consulta del registro de ensayo.", action="Documenta tu respuesta con la fuente original.")
    with transaction.atomic():
        ayuda.request_help(project.pk, project.root_id, request_id="H991", need="Consulta reservada", **fields)
        ayuda.request_help(project.pk, project.root_id, request_id="H992", public=True,
                           title="Horario <sala>", need="Turnos <tarde> & fines de semana", **fields)
        tab = activation_tab(manager, "es")
        first = actions(card(tab, panel, "H992"))
        # Un nombre elegido en gestión puede coincidir con una cadena del catálogo.
        delegate = dict(first["delegate"], action="delegate", reason="Relevo", responsible=original)
        check.assertEqual(submit(tab, endpoint, delegate).status_code, 302)
        last = rows.last()
        reason = "Borrador ficticio H992"
        pending = submit(tab, endpoint, dict(first["detail"], action="detail", reason=reason))
        for lang, name in (("en", "Trial coordination"), ("es", original)):
            pending = translate_management(tab, pending, endpoint, lang)
            html = pending.content.decode()
            doc = parse_html(html)
            alert, = elements(doc, role="alert", id="cambio-H992")
            history, = elements(doc, "details", **{"class": "box case-history"})
            for area in (alert, history):
                check.assertIn(f"{name} → {original}", str(area))
            check.assertIn("Horario &lt;sala&gt;", html)
            check.assertIn("Turnos &lt;tarde&gt; &amp; fines de semana", html)
            check.assertNotIn("<sala>", html)
            check.assertNotIn("<tarde>", html)
            check.assertNotIn("Consulta reservada", html)
            check.assertEqual(html.count(reason), 1)
            check.assertNotIn(reason, str(dict(tab.session)))
            private = card(tab, panel, "H991")
            check.assertIn(original, private)
            check.assertIn(fields["attempts"], private)
            check.assertNotIn("Trial coordination", private)
            check.assertEqual(rows.last(), last)
        check.assertNotIn(reason, client().get(f"/p/{project.pk}/").content.decode())
        transaction.set_rollback(True)
