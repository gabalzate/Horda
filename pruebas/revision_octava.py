"""La Horda · Octava jornada. Recorrer el portal con Django y SQLite sin abrir puertos."""

from argparse import ArgumentParser
from collections import Counter
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory, mkdtemp
from urllib.parse import urlsplit

from django.db import connection, transaction
from django.test.html import parse_html

from pruebas.idioma_case import check_resources
from pruebas.idioma_selector import check_language_button, elements, language_destination, switch_language
from pruebas.paginacion_case import href, one, query
from pruebas.portal_case import activation_counts, activation_id, check, client, setup, submit
from pruebas.recorrido_case import destination
from pruebas.validacion_aportes_case import draft
from pruebas.visor_octava import CHANGED, KEPT, LANGUAGES, MANAGEMENT, MANAGEMENT_FIELDS, Stop, check_layout, export
from servidor import portal


def switch_form(browser, response, path, form_id, lang):
    """En 06, 10, 19 y 26 el selector envía el borrador sin confirmar la acción."""
    page = parse_html(response.content.decode())
    button = one(one(page, "header"), "button", form=form_id, name="language", value=lang)
    check_language_button(button, lang)
    check.assertIn("formnovalidate", dict(button.attributes))
    form = one(page, "form", id=form_id, method="post")
    action = dict(form.attributes).get("action", path)
    check.assertTrue(action.startswith("/") and not action.startswith("//"))
    if form_id == "contribution":
        fields = draft(response)
    else:
        fields = {attrs["name"]: attrs["value"] for node in elements(form, "input", type="hidden")
                  if (attrs := dict(node.attributes))["name"] != "csrfmiddlewaretoken"}
        if form_id == "editorial":
            fields["message"] = ""
    check.assertNotIn("private_reason", fields)
    changed = submit(browser, action, dict(fields, language=lang))
    check.assertEqual((changed.status_code, changed["Content-Language"]), (200, lang))
    for name in ("activation_id", "contribution_id"):
        if name in fields:
            one(parse_html(changed.content.decode()), "input", name=name, value=fields[name])
    return changed


def public_only(page):
    """Ni los enlaces ni los controles de gestión se ofrecen al lector."""
    for node in elements(page):
        attrs = dict(node.attributes)
        for field in ("action", "href", "formaction"):
            address = urlsplit(attrs.get(field, "")).path
            check.assertFalse((address + "/").startswith(("/gestion/", "/nueva/")), address)
        check.assertNotIn(attrs.get("name"), MANAGEMENT_FIELDS)
    for uid in ("panel-titulo", "editorial", "pauses", "ayuda-H997", "inicio-estado", "inicio-sondeo",
                "inicio-sondeo-script", "inicio-investigacion", "actividad-viva", "actividad-feed"):
        check.assertFalse(any(elements(page, id=uid)))


class Tour:
    def __init__(self):
        self.stops = {}
        self.denied = 0

    def readers(self):
        """Probar también una cuenta de personal sin permiso de administración."""
        from django.contrib.auth import get_user_model

        self.guest, self.staff = client(), client()
        staff = get_user_model().objects.create_user(username="lectura-octava", is_staff=True)
        self.staff.force_login(staff)

    def deny(self, path, lang, *, post=None):
        for reader in (self.guest, self.staff):
            reader.defaults["HTTP_ACCEPT_LANGUAGE"] = lang
            if post is not None:
                reader.get("/entrar/")
                before = activation_counts()
                response = submit(reader, path, post)
                check.assertEqual(activation_counts(), before)
            else:
                response = reader.get(path)
            doc = parse_html(response.content.decode())
            check.assertIn(("lang", lang), doc.attributes)
            public_only(doc)
            if post is None and (path == "/" or path.startswith("/fuentes/")):
                # 18 y 26 comparten URL con una página de lectura.
                check.assertEqual((response.status_code, response["Content-Language"]), (200, lang))
            else:
                check.assertEqual((response.status_code, response["Content-Language"]), (403, lang), path)
                check.assertIn("Acceso denegado" if lang == "es" else "Access denied", one(doc, "h1"))
                check.assertEqual(language_destination(doc), "/")
                check.assertIn("no-store", response["Cache-Control"])
                self.denied += 1

    def visit(self, key, es, en, link, *, manager=None, anchor="", form_id=None):
        """Resolver la URL viva y volver al mismo destino tras dos cambios de idioma."""
        from pruebas.revision_publica_case import counts
        from servidor.administracion.models import Project, SourceReview, SourceReviewNote

        def state():
            return counts(), Project.objects.count(), SourceReview.objects.count(), SourceReviewNote.objects.count()

        number = int(key[:2])
        check.assertNotIn(key, self.stops)
        check.assertEqual(manager is not None, number in MANAGEMENT, key)
        check.assertTrue(link.startswith("/") and not link.startswith("//"), link)
        path, fragment = destination("/", link)
        anchor = anchor or fragment
        browser = client()
        if manager is not None:
            browser.cookies[portal.SESSION_COOKIE_NAME] = manager.cookies[portal.SESSION_COOKIE_NAME].value
        browser.cookies[portal.LANGUAGE_COOKIE_NAME] = "es"
        before = state()
        response = browser.get(path)
        check.assertEqual((response.status_code, response["Content-Language"]), (200, "es"), path)
        if manager is not None:
            check.assertIn("no-store", response["Cache-Control"])
        html = response.content.decode()
        pages = {}
        for lang, other in (("es", "en"), ("en", "es")):
            doc = parse_html(html)
            check.assertIn(("lang", lang), doc.attributes)
            check_resources(doc)
            one(doc, "main", id="contenido")
            if anchor:
                one(doc, id=anchor)
            if manager is None:
                public_only(doc)
            else:
                one(doc, "form", action="/salir/")
                self.deny(path, lang)
            pages[lang] = html
            if form_id:
                response = switch_form(browser, response, path, form_id, other)
                html = response.content.decode()
            else:
                target = language_destination(doc)
                check.assertEqual(urlsplit(target).path, urlsplit(path).path, key)
                for parameter, values in query(path).items():
                    check.assertEqual(query(target).get(parameter), values, (key, target))
                html = switch_language(browser, doc, other, fragment=anchor)
                check.assertEqual(language_destination(parse_html(html)), target)
        check.assertEqual(state(), before, key)
        self.stops[key] = Stop(number, path, anchor, (es, en), pages)
        return parse_html(pages["es"])

    def documents(self, key):
        for lang, html in self.stops[key].pages.items():
            yield lang, parse_html(html)

    def notice(self, key, es, en, anchor, status, response, translate):
        """El aviso nace de un POST. Recorrer el selector sin volver a ejecutar la acción."""
        number = int(key[:2])
        check.assertIn(number, MANAGEMENT)
        check.assertNotIn(key, self.stops)
        pages = {}
        for lang in ("es", "en", "es"):
            if pages:
                response = translate(response, lang)
            check.assertEqual((response.status_code, response["Content-Language"]), (status, lang))
            check.assertIn("no-store", response["Cache-Control"])
            html = response.content.decode()
            page = parse_html(html)
            one(page, id=anchor, role="alert")
            one(page, "form", action="/salir/")
            check_resources(page)
            pages[lang] = html
        # El destino de un aviso no es una URL que otro lector pueda abrir con GET.
        self.stops[key] = Stop(number, None, anchor, (es, en), pages)


def research(tour, root):
    from pruebas import comunidades_case, demo, revision_publica_case as public, salas
    from pruebas.recorrido_case import public_rooms
    from pruebas.round_case import sample_admin
    from pruebas.temas_case import check_filtered_cards
    from servidor.administracion.models import Project
    from servidor.conocimiento import hallazgos
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.ayuda import verify
    from servidor.investigacion.models import ResearchEvent

    with transaction.atomic():
        topics = demo.populate(root)
        home = tour.visit("01", "Portada", "Home", "/", anchor="registro")
        listings = dict(tour.documents("01"))
        for lang, doc in listings.items():
            public.check_home_headings(doc, lang)
        for (key, count), (_, url) in zip((("01b", 2), ("01c", 5)), topics, strict=True):
            card = one(home, "a", href=url, **{"class": "topic-card"})
            code, = query(url)["tema"]
            projects = list(Project.objects.filter(classification__topic_id=code))
            check.assertEqual(len(projects), count)
            topic = projects[0].classification.topic
            tour.visit(key, topic.title, topic.title_en, href(card))
            for lang, filtered in tour.documents(key):
                check_filtered_cards(filtered, listings[lang], projects, lang)
                one(filtered, "a", href="/#investigaciones")
        tour.visit("17", "Acceso administrativo", "Sign in", href(one(home, "a", href="/entrar/")),
                   anchor="login-title")
        transaction.set_rollback(True)

    _, campus, links = salas.research_examples(sample_admin(), review=True)
    _, room = public_rooms()
    campus_path = f"/p/{campus.pk}/"
    call = timeline(campus.pk).get(kind="help.request")
    tour.visit("02", "Mapa de P17 · H04", "P17 map · H04",
               campus_path + f"?vista=mapa&pregunta=P17&zoom=detalle&corte={call.sequence}", anchor="mapa")
    for lang, doc in tour.documents("02"):
        check.assertIn("4 preguntas afectadas" if lang == "es" else "4 affected questions",
                       one(doc, id="ayuda-afectadas"))
    room_path = f"/p/{room.pk}/"
    debate = tour.visit("03", "Debate de P1", "P1 debate", room_path + "?vista=arbol&pregunta=P1", anchor="canal")
    for lang, doc in tour.documents("03"):
        check.assertIn("Referencia de solo texto" if lang == "es" else "Text-only reference", doc)
        one(doc, "a", href="#sintesis-debate", **{"class": "summary-return"})
        one(doc, id="sintesis-debate")
    objection = timeline(room.pk).get(kind="channel.objection")
    post = one(debate, id=f"publicacion-{objection.sequence}")
    cited = f"/fuentes/{objection.data['source_id']}/?mensaje={objection.sequence}"
    tour.visit("04", "Fuente citada por Río", "Source cited by Río", href(one(post, "a", href=cited)),
               anchor="original")
    tracking = tour.visit("05", "Seguimiento de Río", "Río’s contribution",
                          href(one(post, "a", **{"class": "follow-up"})), anchor="colaboracion")
    check.assertIn("Nadir", one(tracking, id=f"publicacion-{objection.sequence}"))
    for lang, doc in tour.documents("05"):
        check.assertIn("pendiente de una respuesta formal" if lang == "es" else "awaiting a formal reply",
                       one(doc, "p", **{"class": "citation-pending"}))
    tour.visit("06", "Colaborar", "Contribute", href(one(debate, "a", href=room_path + f"aportar/{room.root_id}/")),
               form_id="contribution", anchor="contribution")

    finding = ResearchEvent.objects.get(kind="finding.observation")
    library = tour.visit("07", "Biblioteca · pendientes", "Library · pending work",
                         f"/p/{finding.project_id}/biblioteca/?corte={finding.sequence}")
    for lang, doc in tour.documents("07"):
        pending = elements(one(doc, "dl", **{"class": "state"}), "li", **{"class": "tag trial"})
        check.assertEqual([label.children[0] for label in pending], ["Búsqueda pendiente", "Predicción pendiente"]
                          if lang == "es" else ["Search pending", "Prediction pending"])
    detail = href(one(library, "a", **{"class": "button"}))
    tour.visit("08b", "Hallazgo al registrarse", "Finding as recorded", detail, anchor="que-falta")
    current = urlsplit(detail).path
    tour.visit("08", "Hallazgo · predicción 48", "Finding · prediction 48", current, anchor="que-falta")
    plans = hallazgos.card(finding.project_id, finding.pk)["predictions"]
    check.assertIn(48, [plan["sequence"] for plan in plans])
    for lang, page in tour.documents("08"):
        public.check_prediction_navigation(page, current, lang, plans)
        one(page, id="prediccion-48", **{"aria-describedby": "recuentos-48"})
        check.assertIn("Aclaración editorial" if lang == "es" else "Editorial note", one(page, id="aclaracion-49"))

    question = tour.visit("09", "Solicitud H04", "H04 request", campus_path + "?vista=arbol&pregunta=P17",
                          anchor="solicitud-H04")
    path = href(one(one(question, id="solicitud-H04"), "a", **{"class": "button"}))
    tour.visit("10", "Responder a H04", "Answer H04", path, anchor="contribution", form_id="contribution")
    # La sesión autora entrega la cotización. El seguimiento se abre sin sus cookies.
    _, receipt, source = public.contribute({}, path, campus_path + "?pregunta=P17#solicitud-H04", quote=True)
    entry = timeline(campus.pk).get(kind="help.response", data__source_id=source)
    verify(campus.pk, "H04", actor_id="Iris", response_sequence=entry.sequence, accepted=False, consumers=[],
           pending_fields=["duration"], reason="¿Cuántas horas dura el turno?")
    follow = tour.visit("11", "Seguimiento público de H04", "Public tracking for H04", receipt, anchor="estado")
    check.assertFalse(any(elements(follow, id="clarification")))

    url = dict(links)["Edición 1.0"]
    edition = tour.visit("12", "Edición 1.0", "Edition 1.0", url, anchor="aviso-tarifa")
    base = url.split("ediciones/")[0]
    draft_url = base + "borrador/"
    check.assertTrue(any(elements(edition, "a", href=draft_url)))
    work = tour.visit("13", "Borrador actual", "Current draft", draft_url, anchor="pregunta-principal")
    one(work, id="estado-P31")
    tour.visit("14", "Historial de P30 · #49", "P30 history · #49",
               base + "?vista=arbol&pregunta=P30&corte=49", anchor="movimiento")
    project, _ = comunidades_case.network_project()
    comunidades_case.network_sample(project)
    cut = comunidades_case.connect_groups(project)
    tour.visit("02b", "Intercambios entre grupos", "Exchanges between groups",
               f"/p/{project.pk}/?vista=red&pregunta=P1&alcance=proyecto&corte={cut}", anchor="grupos-red")


def participation(tour, root):
    from pruebas import salas
    from pruebas.portal_case import administrator

    manager, admin = administrator()
    visits = salas.prepare_rooms(root, admin)
    links = dict(salas.participation_links(visits, panel_user=admin))
    tour.visit("15", "Relevo de Atlas a Sol", "Handoff from Atlas to Sol", links["mcp"], anchor="entregas")
    tour.visit("16", "Dictamen simulado", "Simulated verdict", links["Dictamen simulado · MCP"], anchor="cronologia")
    tour.readers()
    path = "/gestion" + links["mcp"].split("seguimiento/")[0]
    tour.visit("21", "Espacio e infraestructura", "Storage and infrastructure", path,
               manager=manager, anchor="infraestructura")


def management(tour, root):
    from uuid import uuid4
    from pruebas.aviso_publico_case import editorial_preview
    from pruebas.ficha_ayuda import actions, translate_management
    from pruebas.observatorio_case import approve_quote
    from pruebas.pause_case import pause_form, translate_notice
    from pruebas.portal_case import administrator
    from pruebas.salas import sample
    from servidor.administracion.fuentes import submit_source
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.queue import enqueue_delivery

    manager, admin = administrator()
    tour.readers()
    project = sample(admin, waiting=True)
    panel = f"/gestion/p/{project.pk}/"
    home = tour.visit("18", "Inicio de administración", "Administration", "/", manager=manager, anchor="resumen")
    new = href(one(home, "a", href="/nueva/"))
    tour.visit("19", "Nueva investigación", "New research project", new, manager=manager, form_id="activation")
    activation = dict(activation_id=activation_id(manager.get(new)), question="¿Qué salas abren el lunes?")
    for lang, doc in tour.documents("19"):
        tour.deny(new, lang, post=activation)
        check.assertIn("Puedes empezar con una sola pregunta. Si creas un tema nuevo, escribe su nombre."
                       if lang == "es" else "You can start with a single question. If you create a new topic, enter its name.",
                       doc)

    control = href(one(home, "a", href=panel))
    request = tour.visit("24", "Gestión de H04", "Manage H04", control, manager=manager, anchor="ayuda-H04")
    for lang, doc in tour.documents("24"):
        live = one(doc, id="actividad-viva")
        check.assertIn("Actividad en vivo" if lang == "es" else "Live activity", one(live, "h2"))
        check.assertIn("Próxima acción" if lang == "es" else "Next action", live)
    forms = actions(one(request, id="ayuda-H04"))
    endpoint = panel + "ayuda/H04/"
    for lang in LANGUAGES:
        tour.deny(endpoint, lang, post=dict(forms["detail"], action="detail", reason="Revisar el horario"))
    reason = "Comprobar el turno de ensayo"
    change = dict(forms["delegate"], action="delegate", responsible="Sede Norte", reason="Otra oficina")
    check.assertEqual(submit(manager, endpoint, change).status_code, 302)
    response = submit(manager, endpoint, dict(forms["detail"], action="detail", reason=reason))
    rows = timeline(project.pk)
    last = rows.last()
    tour.notice("24b", "H04 · confirmar de nuevo", "H04 · confirm again", "cambio-H04", 409, response,
                lambda page, lang: translate_management(manager, page, endpoint, lang))
    for _, doc in tour.documents("24b"):
        check.assertIn(reason, doc)
    check.assertEqual(rows.last(), last)

    decision = approve_quote(project)
    tour.visit("20", "Actividad y usos autorizados", "Activity and authorized uses",
               panel + f"?desde=0&hasta={decision.sequence}", manager=manager, anchor="observatorio")
    for lang, doc in tour.documents("20"):
        check.assertFalse(any(elements(doc, id="actividad-viva")))
        check.assertIn("2 de 2 usos autorizados" if lang == "es" else "2 of 2 uses authorized",
                       one(doc, id="observatorio"))
    for key, es, en, params, alert in (
        ("20b", "Hitos invertidos", "Reversed milestones", f"desde={decision.sequence}&hasta=0", "error-hitos"),
        ("20c", "Fechas invertidas", "Reversed dates", "fecha_desde=2030-02-02&fecha_hasta=2030-02-01", "error-fechas"),
    ):
        page = tour.visit(key, es, en, panel + "?" + params, manager=manager, anchor=alert)
        one(page, role="alert", id=alert)
    tour.visit("23", "Pausa y reanudación", "Pause and resume", control, manager=manager, anchor="pauses")
    seen = pause_form(manager.get(panel))
    check.assertEqual(seen["action"], "pause")
    for lang in LANGUAGES:
        tour.deny(panel, lang, post=dict(seen, reason=reason))
    with transaction.atomic():
        enqueue_delivery(agent_id="Sala", delivery_id="D-octava", event_id=project.root_id, content="Turno", tokens=50)
    last = rows.last()
    response = submit(manager, panel, dict(seen, reason=reason))
    tour.notice("23b", "Pausa · previsión actualizada", "Pause · updated forecast", "pause-notice", 409, response,
                lambda page, lang: translate_notice(manager, page, panel, lang))
    for _, doc in tour.documents("23b"):
        check.assertIn(reason, one(doc, id="reason"))
    check.assertEqual(rows.last(), last)

    source = submit_source(project_id=project.pk, event_id=project.root_id, contribution_id=uuid4(),
                           citation="https://campus.example.org/turnos.pdf", passage="Tarifas para un turno.")
    path = f"/fuentes/{source.pk}/"
    page = parse_html(manager.get(path).content.decode())
    link = href(one(page, "a", **{"class": "button prepare-notice"}))
    editor = tour.visit("26", "Aviso sobre un aporte", "Contribution notice", link, manager=manager, form_id="editorial")
    endpoint = dict(one(editor, "form", id="editorial").attributes)["action"]
    for lang in LANGUAGES:
        tour.deny(endpoint, lang, post={"action": "preview"})
    message = "Se está consultando el horario del turno."
    confirm = editorial_preview(manager, path, status="examining", message=message)

    def change_error(page, lang):
        doc = parse_html(page.content.decode())
        button = one(doc, "button", name="language", form="edit-editorial", value=lang)
        check_language_button(button, lang)
        edit = one(doc, "form", id="edit-editorial", action=endpoint)
        fields = {a["name"]: a["value"] for field in elements(edit, "input", type="hidden")
                  if (a := dict(field.attributes))}
        check.assertEqual(set(fields), {"csrfmiddlewaretoken", "action", "ticket", "reason_error"})
        check.assertEqual(fields["ticket"], confirm["ticket"])
        return manager.post(endpoint, dict(fields, language=lang))

    for key, value, es, en in (("26b", "", "Motivo vacío", "Missing reason"),
                               ("26c", message, "Motivo repetido", "Repeated reason")):
        error = submit(manager, endpoint, dict(confirm, private_reason=value))
        tour.notice(key, es, en, "private-error", 400, error, change_error)
        for lang, doc in tour.documents(key):
            missing = ("Escribe el motivo privado", "Enter a private reason")
            repeated = ("El motivo privado repite el mensaje público", "The private reason repeats the public message")
            check.assertIn((repeated if value else missing)[lang == "en"], one(doc, id="private-error"))
            check.assertFalse(one(doc, "textarea", name="private_reason").children)
            check.assertIn(message, one(doc, "p", **{"class": "source-message"}))
    check.assertFalse(source.sourcereview_set.exists())


def funding(tour, root):
    from pruebas.consumo_case import periods
    from pruebas.portal_case import administrator

    manager, admin = administrator()
    tour.readers()

    def capture(phase, lang, response):
        if phase == "mixed" and lang == "es":
            tour.visit("22", "Fondo y participación externa", "Fund and external participation",
                       response.wsgi_request.get_full_path(), manager=manager, anchor="fondo")

    periods(manager, admin, capture=capture)


def proof(tour, root):
    from pruebas.validacion_privada_case import exercise

    def capture(phase, browser, path):
        if phase == "aportar-prueba":
            tour.readers()
            offer = tour.visit("25", "Aportar la prueba solicitada", "Provide the requested proof",
                               path, manager=browser, anchor="ayuda-H997")
            one(offer, "button", value="provide_evidence")
            for lang in LANGUAGES:
                tour.deny(path + "ayuda/H997/", lang, post={"action": "preview"})
        elif phase == "prueba-recibida":
            tour.visit("25b", "Anexo recibido · Usos bloqueados", "Proof received · Blocked uses",
                       path, manager=browser, anchor="ayuda-H997")
            for lang, doc in tour.documents("25b"):
                check.assertIn("Prueba recibida · Pendiente de revisión" if lang == "es" else
                               "Proof received · Awaiting review", one(doc, id="ayuda-H997"))

    with check.assertLogs("servidor.investigacion.ayuda", level="WARNING") as rejected:
        exercise(save=capture)
    check.assertEqual(Counter(record.msg for record in rejected.records), {
        "Aclaración sin correspondencia con su revisión (%s)": 7,
        "Ampliación sin correspondencia con su dictamen (%s)": 2,
        "Anexo sin intervención correspondiente (%s)": 12,
    })


def publications(tour, root):
    from pruebas import segundo_ciclo_case, valoracion_case
    from pruebas.portal_case import administrator

    _, admin = administrator()

    def capture(phase, path):
        if phase == "skills":
            response = client().get(path)
            reviews = one(parse_html(response.content.decode()), id="revisiones")
            link, = [href(a) for a in elements(reviews, "a") if "#evaluacion-" in href(a)]
            tour.visit("27", "Impacto de Vega", "Vega’s impact", link)
            for lang, page in tour.documents("27"):
                check.assertIn("4,70 → 4,45" if lang == "es" else "4.70 → 4.45", one(page, id="impacto"))
        elif phase == "revised":
            tour.visit("28", "Edición 1.1 · descargas", "Edition 1.1 · downloads", path, anchor="marca-provisional")
            for lang, page in tour.documents("28"):
                legend = one(page, id="marca-provisional")
                check.assertIn("[P]", legend)
                check.assertIn("Resultado provisional" if lang == "es" else "Provisional result", legend)

    valoracion_case.exercise(admin, capture=capture)
    segundo_ciclo_case.exercise(admin, capture=capture)


STAGES = {
    "investigacion": research, "participacion": participation, "gestion": management,
    "fondo": funding, "validacion": proof, "ediciones": publications,
}


def run(root, stages):
    """Separar las muestras que necesitan una base vacía o cambian el reloj del ensayo."""
    tour = Tour()
    setup(root)
    connection.close()
    schema = root / "history.db"
    for stage in stages:
        folder = root / stage
        folder.mkdir(mode=0o700)
        connection.settings_dict["NAME"] = copyfile(schema, folder / "history.db")
        try:
            STAGES[stage](tour, folder)
        finally:
            connection.close()
            connection.settings_dict["NAME"] = schema
    if set(stages) == set(STAGES):
        main = {int(key) for key in tour.stops if key.isdigit()}
        check.assertEqual(main, CHANGED | KEPT)
        check.assertEqual((len(main), len(CHANGED), len(KEPT)), (28, 15, 13))
        check.assertEqual({key for key in tour.stops if not key.isdigit()},
                          {"01b", "01c", "02b", "08b", "20b", "20c", "23b", "24b", "25b", "26b", "26c"})
        check.assertEqual(tour.denied, 60)
    return tour


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--tramo", choices=STAGES, help="Repetir solo una parte del recorrido")
    parser.add_argument("--guardar", choices=("lectura", "administracion", "ambos"),
                        help="Crear índices navegables sin envíos en un directorio privado nuevo")
    parser.add_argument("--firefox", action="store_true", help="Medir las copias locales a 320, 390 y 1366 px")
    args = parser.parse_args()
    stages = [args.tramo] if args.tramo else STAGES
    with TemporaryDirectory(prefix="la-horda-08-") as directory, redirect_stdout(StringIO()):
        tour = run(Path(directory), stages)
    keys = sorted(tour.stops)
    print("La Horda · Octava jornada · SQLite temporal · ES/EN")
    for label, numbers in (("Ajustes", CHANGED), ("Conservadas", KEPT)):
        print(label, " ".join(key for key in keys if key.isdigit() and int(key) in numbers))
    print(f"{len(keys)} destinos · {2 * len(keys)} lecturas · {tour.denied} denegaciones HTTP 403")
    if args.guardar or args.firefox:
        with TemporaryDirectory(prefix="la-horda-control-08-") as directory:
            scratch = Path(directory)
            root = Path(mkdtemp(prefix="la-horda-vistas-08-")) if args.guardar else scratch
            indices = export(root, tour.stops, args.guardar or "ambos")
            if not indices:
                root.rmdir()
                parser.error(f"El tramo {args.tramo} no tiene vistas de {args.guardar}")
            if args.guardar:
                for index in indices:
                    print(index.as_uri())
            if args.firefox:
                check_layout(scratch, indices)


if __name__ == "__main__":
    main()
