"""T010, T016 y T042 · Directorio temático y navegación de regreso al registro."""

from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import unquote, urljoin, urlsplit
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.models.deletion import ProtectedError
from django.test.html import parse_html
from django.test.utils import CaptureQueriesContext

from pruebas.arbol_sintetico import build
from pruebas.salas import examples
from pruebas.idioma_case import check_resources, elements, language_destination, switch_language
from pruebas.navigation_case import check_help_alert
from pruebas.paginacion_case import href, one, query, switch
from pruebas.portal_case import check, client, setup, submit


def visit(guest, path):
    response = guest.get(path)
    check.assertEqual(response.status_code, 200)
    document = parse_html(response.content.decode())
    check_resources(document)
    return document


def block(parent, kind):
    return one(parent, **{"class": kind})


def project_card(page, project):
    card, = [item for item in elements(page, "li", **{"class": "project-entry"})
             if any(elements(item, "a", href=f"/p/{project.pk}/"))]
    return card


def check_card_topic(page, project, title=None, language="es"):
    card = project_card(page, project)
    link = one(one(card, "h3"), "a", id=f"project-{project.pk}", href=f"/p/{project.pk}/")
    labels = dict(link.attributes)["aria-describedby"].split()
    check.assertEqual(len(labels), len(set(labels)))
    key = f"topic-{project.pk}"
    check.assertIn(f"ref-{project.pk}", labels)
    ids = (dict(node.attributes).get("id", "") for node in elements(card))
    for references in (ids, labels):
        check.assertEqual([ref for ref in references if ref.startswith("topic-")], [key] if title else [])
    for label in labels:
        one(card, id=label)
    if title is not None:
        check.assertEqual(one(card, "span", id=key, lang=language).children, [title])
    return card


def check_filtered_cards(filtered, listing, projects, language):
    """La clasificación cambia de lugar. Cada pregunta conserva sus indicadores."""
    for page in (listing, filtered):
        ids = [attrs["id"] for node in elements(page) if "id" in (attrs := dict(node.attributes))]
        check.assertEqual(len(ids), len(set(ids)))
        described = [ref for entry in elements(page, "li", **{"class": "project-entry"})
                     for ref in dict(one(one(entry, "h3"), "a").attributes)["aria-describedby"].split()]
        check.assertEqual(len(described), len(set(described)))
    title, = one(block(filtered, "active-topic"), "strong", lang=language).children
    grid = block(filtered, "project-grid")
    check.assertEqual(len(list(elements(grid, "li", **{"class": "project-entry"}))), len(projects))
    check.assertFalse(any(elements(grid, "span", **{"class": "eyebrow"})))
    for project in projects:
        card = check_card_topic(grid, project)
        original = check_card_topic(listing, project, title, language)
        check.assertEqual(block(card, "directory-status"), block(original, "directory-status"))
        before = dict(one(one(original, "h3"), "a").attributes)["aria-describedby"].split()
        after = dict(one(one(card, "h3"), "a").attributes)["aria-describedby"].split()
        check.assertEqual(after, [ref for ref in before if ref != f"topic-{project.pk}"])


def return_to_listing(guest, filtered, project, target, language):
    link = one(filtered, "a", id=f"project-{project.pk}")
    detail = visit(guest, href(link))
    active = one(block(filtered, "active-topic"), "strong")
    back = one(block(detail, "project-path"), "a", href=target, lang=dict(active.attributes)["lang"])
    check.assertEqual(back.children, active.children)
    returned = visit(guest, href(back))
    check.assertEqual(language_destination(returned), language_destination(filtered))
    check.assertEqual(block(returned, "research-index"), block(filtered, "research-index"))
    clear = one(block(returned, "active-topic"), "a", href="/#investigaciones")
    check.assertIn("Ver todas" if language == "es" else "View all", clear)
    listing = visit(guest, href(clear))
    check.assertEqual(language_destination(listing), "/")
    check.assertFalse(any(elements(listing, **{"class": "active-topic"})))
    return listing


def topic_row(page, code):
    row, = [item for item in elements(page, "li", **{"class": "topic-row"})
            if any(elements(item, "a", href=f"/?tema={code}#investigaciones"))]
    return row


def check_topics(page, *codes, active=None):
    def check_heading(section, anchor):
        check.assertIn(("aria-labelledby", anchor), section.attributes)
        heading = block(section, "heading")
        check.assertIs(section.children[0], heading)
        one(heading, "h2", id=anchor)

    register = one(page, "section", id="investigaciones", tabindex="-1")
    check_heading(register, "registro")
    block(register, "project-grid")
    ids = [dict(node.attributes)["id"] for node in elements(page) if "id" in dict(node.attributes)]
    check.assertEqual(len(ids), len(set(ids)))
    cards = list(elements(page, "a", **{"class": "topic-card"}))
    check.assertCountEqual([href(a) for a in cards], [f"/?tema={code}#investigaciones" for code in codes])
    check.assertEqual(len(list(elements(page, **{"class": "topic-index"}))), int(bool(codes)))
    check.assertEqual([href(a) for a in cards if dict(a.attributes).get("aria-current") == "true"],
                      [f"/?tema={active}#investigaciones"] if active else [])
    for card in cards:
        one(card, "h3")
        one(card, "svg", **{"class": "topic-mark", "aria-hidden": "true"})
        check.assertFalse(any(elements(card, "button")))
        check.assertFalse(any(elements(card, "a")))
        check.assertFalse(any(elements(card, **{"class": "directory-status"})))
    if codes:
        topics = one(page, "section", **{"class": "topic-index"})
        check_heading(topics, "temas")
        for code in codes:
            row = topic_row(topics, code)
            one(row, "h3", id=f"tema-{code}")
            block(row, "directory-status")


def check_indicator(card, fraction, caption, help_text):
    """El texto, la barra y la ayuda deben pertenecer a la misma tarjeta."""
    status = block(card, "directory-status")
    bars = list(elements(status, "progress"))
    if fraction:
        bar, = bars
        attrs = dict(bar.attributes)
        check.assertEqual((attrs["value"], attrs["max"]), fraction)
        check.assertEqual(attrs["aria-valuetext"], caption)
    else:
        check.assertFalse(bars)
    if help_text is None:
        check.assertEqual(block(status, "muted").children, [caption])
        check.assertFalse(any(elements(status, **{"class": "directory-progress"})))
        check.assertEqual(len(status.children), 1)
    else:
        check.assertEqual(one(status, "strong").children, [caption])
        control = block(status, "progress-info")
        popup = one(status, "div", id=dict(control.attributes)["popovertarget"])
        check.assertIn(dict(control.attributes)["aria-label"], popup)
        if fraction:
            check.assertIn("100", popup)
            check.assertTrue(any(separator.join(fraction) in popup for separator in (" de ", " of ")))
        needed = help_text[0].isdigit()
        help_box = block(status, "directory-help needed" if needed else "directory-help")
        check.assertIn(help_text, help_box)
        check.assertEqual(len(list(elements(help_box, "svg"))), int(needed))
        if needed:
            total = int(help_text.split()[0])
            if total == 1:
                check.assertEqual(help_box.name, "a")
                check.assertIn("#solicitud-", href(help_box))
            else:
                check.assertEqual(help_box.name, "button")
                calls = one(status, "div", id=dict(help_box.attributes)["popovertarget"])
                check.assertEqual(len({href(link) for link in elements(calls, "a")}), total)


def check_destinations(page, code, expected):
    """Abrir cada aviso desde su propio tema sin pasar por el filtro."""
    row = topic_row(page, code)
    links = [href(a) for a in elements(block(row, "directory-status"), "a")]
    check.assertCountEqual(links, [f"/p/{project.pk}/?pregunta={qid}#solicitud-H04" for project, qid in expected])
    for url in links:
        target = visit(client(), url)
        request = one(target, "article", id="solicitud-H04")
        check.assertIn(query(url)["pregunta"][0], one(request, "a", **{"class": "eyebrow"}))
        check.assertNotIn("H997", target)


def unclassified_projects():
    """Cinco proyectos públicos de ensayo, sin crear cuentas ni iniciar sesión."""
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.ayuda import request_help

    admin = SimpleNamespace(pk=1, is_authenticated=True, is_active=True, is_superuser=True)
    full, waiting = examples(admin=admin)
    first, second = build(admin, 31), build(admin, 32)
    with patch("servidor.administracion.proyectos.begin_round"):
        legacy = activate(user=admin, question="¿Qué sala se usó antes?")
    request_help(full.pk, full.root_id, request_id="H997", actor_id="Vega", category="datos",
                 attempts="Catálogo", need="Consulta privada", action="Contrastar", responsible="Equipo")
    return admin, full, waiting, first, second, legacy


def check_empty():
    for lang, total, empty in (("es", "0 en total", "Aún no hay investigaciones públicas"),
                               ("en", "0 total", "There are no public research projects yet")):
        guest = client()
        guest.defaults["HTTP_ACCEPT_LANGUAGE"] = lang
        page = visit(guest, "/")
        check.assertIn(("lang", lang), page.attributes)
        check.assertIn("La Horda", block(page, "brand"))
        check.assertIn(total, block(page, "research-index"))
        check.assertIn(empty, block(page, "project-grid"))
        check_topics(page)
        for kind in ("project-entry", "directory-status", "directory-help", "directory-help needed"):
            check.assertFalse(any(elements(page, **{"class": kind})))
        check.assertFalse(any(elements(page, "progress")))


def check_historical_navigation(project, cut, *, code=None, title=None, language=None):
    """Seguir enlaces reales a P17 v1 aun cuando ya existe otra versión registrada."""
    guest = client()
    path = f"/p/{project.pk}/"
    target = f"/?tema={code}#investigaciones" if code else "/#investigaciones"
    page = visit(guest, f"{path}?pregunta=P17&vista=arbol&corte={cut}")
    for mode in ("arbol", "mapa", "lista", "red"):
        if mode != "arbol":
            page = visit(guest, urljoin(path, switch(page, mode)))
        if mode == "mapa":
            page = parse_html(switch_language(guest, page, "en"))
        one(page, "div", **{"data-mode": mode})
        check.assertEqual(query(language_destination(page)),
                          dict(pregunta=["P17"], vista=[mode], corte=[str(cut)]))
        trail = block(page, "project-path")
        one(trail, "a", href=f"{path}?corte={cut}#explorar")
        link = one(trail, "a", href=target)
        selected = block(one(page, id="ficha"), "question")
        check.assertIn("P17 · v1", selected)
        check.assertNotIn("Tarifa posterior", page)
        check.assertNotIn("Nota reservada", page)
        if mode == "arbol":
            check_help_alert(page, "1 solicitud de ayuda humana", "4 preguntas afectadas")
        else:
            check_help_alert(page, "1 request for human help", "4 affected questions")
        if mode == "arbol":
            check.assertIn("¿Cuál es la tarifa por hora?", one(selected, "h2"))
        else:
            if code:
                check.assertIn(title, link)
                check.assertIn(("lang", language), link.attributes)
            check.assertIn("What is the hourly rate?", one(selected, "h2"))
            check.assertIn("¿Cuál es la tarifa por hora?", one(selected, "p", lang="es"))


def check_topic_migration():
    """Activar antes de 0007 y conservar las filas completas al cambiar el directorio."""
    from servidor.administracion.models import ProjectTopic, PublicSource, ResearchTopic
    from servidor.administracion.proyectos import assign_topic
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.history import record_version

    old = ("administracion", "0006_source_review_note")
    new = ("administracion", "0007_research_topics")
    tables = {ProjectTopic._meta.db_table, ResearchTopic._meta.db_table}

    def migrate(target):
        state = MigrationExecutor(connection).migrate([target])
        present = tables.intersection(connection.introspection.table_names())
        check.assertEqual(present, tables if target == new else set())
        if target == new:
            check.assertFalse(ResearchTopic.objects.exists())
            check.assertFalse(ProjectTopic.objects.exists())
            # La navegación usa los modelos actuales, también tras el
            # ensayo de ida y vuelta de las clasificaciones de 0007.
            MigrationExecutor(connection).migrate([("administracion", "0008_source_document")])
        return state.apps

    # La base temporal del portal parte del esquema actual, todavía vacío.
    check.assertFalse(ResearchTopic.objects.exists())
    check.assertFalse(ProjectTopic.objects.exists())
    # El ejemplo de conversación escribe con el modelo actual. Al bajar
    # debe sobrevivir también su referencia, que carece de metadatos.
    projects = unclassified_projects()
    apps = migrate(old)
    admin, _, waiting, _, _, legacy = projects
    call = timeline(waiting.pk).get(kind="help.request")
    record_version(project_id=waiting.pk, question_id="P17", version=2, event_id=uuid4().hex,
                   text="Tarifa posterior", author_id="Mar", origin="Acta", rule_id="R",
                   rule_version=1, reason="Nueva referencia sin publicar")
    source = apps.get_model("administracion.PublicSource").objects.create(
        contribution_id=uuid4(), event_id=call.event_id, citation="Acta de 2029", passage="12 EUR")
    apps.get_model("administracion.SourceAuthor").objects.create(source=source, digest="a" * 64)
    review = apps.get_model("administracion.SourceReview").objects.create(
        source=source, reviewer_id="Mar", revision=1, status="Hace falta una aclaración", reason="Unidad")
    apps.get_model("administracion.SourceReviewNote").objects.create(review=review, private_reason="Nota reservada")
    apps.get_model("administracion.SourceClarification").objects.create(review=review, text="Por hora")

    models = [*apps.get_app_config("administracion").get_models(),
              apps.get_model("telemetria.QuestionEvent"), apps.get_model("investigacion.ResearchEvent")]

    def history():
        connection.check_constraints()
        return {model._meta.label: list(model.objects.order_by("pk").values()) for model in models}

    before = history()
    check.assertTrue(all(before.values()))
    migrate(new)
    check.assertEqual(history(), before)
    restored = PublicSource.objects.get(pk=source.pk)
    check.assertEqual((restored.document_title, restored.issuer), (None, None))
    with check.assertRaises(IntegrityError), transaction.atomic():
        PublicSource.objects.filter(pk=source.pk).update(issuer="Otro")
    check_historical_navigation(waiting, call.sequence)
    rooms = assign_topic(user=admin, projects=[waiting], code="salas", title="Salas", title_en="Rooms")
    archive = assign_topic(user=admin, projects=[legacy], code="archivo", title="Archivo")
    links = ProjectTopic.objects.filter(project=waiting)

    def check_links(code):
        expected = {legacy.pk: archive.pk}
        if code:
            expected[waiting.pk] = code
        check.assertEqual(dict(ProjectTopic.objects.values_list("project_id", "topic_id")), expected)
        check.assertEqual(history(), before)

    check_links(rooms.pk)
    with check.assertRaises(ProtectedError):
        rooms.delete()
    with check.assertRaises(IntegrityError), transaction.atomic():
        ProjectTopic.objects.create(project=waiting, topic=archive)
    with check.assertRaises(IntegrityError), transaction.atomic():
        links.update(topic_id="ausente")
    check_links(rooms.pk)
    # Ensayar la relación directamente. assign_topic rechaza sustituir un tema existente.
    with transaction.atomic():
        check.assertEqual(links.update(topic=archive), 1)
        check_links(archive.pk)
        transaction.set_rollback(True)
    check_links(rooms.pk)
    check.assertEqual(links.update(topic=archive), 1)
    check_links(archive.pk)
    check_card_topic(visit(client(), "/"), waiting, "Archivo")
    check_historical_navigation(waiting, call.sequence, code=archive.pk, title="Archivo", language="es")
    check.assertEqual(client().get("/?tema=salas").status_code, 404)
    project_card(visit(client(), "/?tema=archivo"), waiting)
    check.assertEqual(links.update(topic=rooms), 1)
    check_links(rooms.pk)
    check_card_topic(visit(client(), "/"), waiting, "Salas")
    check_historical_navigation(waiting, call.sequence, code=rooms.pk, title="Rooms", language="en")
    project_card(visit(client(), "/?tema=salas"), waiting)
    check.assertNotIn(waiting.pk, block(visit(client(), "/?tema=archivo"), "project-grid"))
    check.assertEqual(links.delete()[0], 1)
    check_links(None)
    check_card_topic(visit(client(), "/"), waiting, "Sin investigación general asignada")
    check_historical_navigation(waiting, call.sequence)

    # Queda un proyecto clasificado al bajar. Al subir de nuevo no se inventa su tema.
    migrate(old)
    check.assertEqual(history(), before)
    migrate(new)
    check.assertEqual(history(), before)
    print("0006 -> 0007 -> 0008 -> 0006 -> 0007 -> 0008 ·", {name: len(rows) for name, rows in before.items()})
    return projects


def registration(admin, projects, other):
    from django.contrib.auth.models import AnonymousUser
    from servidor.administracion.models import ProjectTopic, ResearchTopic
    from servidor.administracion.proyectos import assign_topic

    topic = dict(code="salas", title="Salas de ensayo", title_en="Test rooms")
    with check.assertRaises(PermissionDenied):
        assign_topic(user=AnonymousUser(), projects=projects, **topic)
    for key, value in (("code", "salas&tema=otro"), ("title", " "), ("title_en", "x" * 161)):
        with check.assertRaises(ValueError):
            assign_topic(user=admin, projects=projects, **dict(topic, **{key: value}))
    check.assertFalse(ResearchTopic.objects.exists())
    for _ in range(2):
        assign_topic(user=admin, projects=projects, **topic)
    with check.assertRaises(ValueError):
        assign_topic(user=admin, projects=[other], **dict(topic, title="Otro título"))
    for _ in range(2):
        with check.assertRaisesRegex(ValueError, "El proyecto ya pertenece a otro tema"):
            assign_topic(user=admin, projects=[other, projects[0]], code="parcial", title="Sin clasificar")
        check.assertFalse(ProjectTopic.objects.filter(project=other).exists())
        check.assertFalse(ResearchTopic.objects.filter(pk="parcial").exists())
    check.assertEqual(ResearchTopic.objects.count(), 1)
    check.assertEqual(ProjectTopic.objects.count(), len(projects))
    assign_topic(user=admin, projects=[other], code="escala", title="Ensayo a escala")


def check_long_topics(admin, waiting, other):
    """Seguir la ayuda y volver al tema incluso si falta la traducción."""
    from servidor.administracion.proyectos import assign_topic

    original = "Á" * 160
    translated = {"es": "Salas de ensayo " * 9 + "del campus norte", "en": "W" * 160}
    assign_topic(user=admin, projects=[waiting], code="campus", title=original)
    assign_topic(user=admin, projects=[other], code="sedes", title=translated["es"], title_en=translated["en"])
    guest = client()
    page = visit(guest, "/")
    for lang in ("en", "es"):
        page = parse_html(switch_language(guest, page, lang))
        check_topics(page, "campus", "sedes", "_sin-asignar")
        for project, code, title, language in (
            (waiting, "campus", original, "es"), (other, "sedes", translated[lang], lang),
        ):
            check.assertEqual(one(topic_row(page, code), "h3", lang=language).children, [title])
            check_card_topic(page, project, title, language)
        card = project_card(page, waiting)
        help_text = "1 solicitud de ayuda humana" if lang == "es" else "1 request for human help"
        check_indicator(card, ("0", "4"), "0 %", help_text)
        help_url = href(block(card, "directory-help needed"))
        check.assertEqual(help_url, f"/p/{waiting.pk}/?pregunta=P17#solicitud-H04")
        detail = visit(guest, help_url)
        one(detail, "article", id="solicitud-H04")
        back = one(block(detail, "project-path"), "a", href="/?tema=campus#investigaciones", lang="es")
        check.assertEqual(back.children, [original])
        filtered = visit(guest, href(back))
        check_topics(filtered, "campus", "sedes", "_sin-asignar", active="campus")
        check_filtered_cards(filtered, page, [waiting], "es")
        page = return_to_listing(guest, filtered, waiting, href(back), lang)
        check.assertEqual(project_card(page, waiting), card)

    topic = href(block(topic_row(page, "sedes"), "topic-card"))
    english = parse_html(switch_language(guest, visit(guest, topic), "en"))
    check_topics(english, "campus", "sedes", "_sin-asignar", active="sedes")
    check.assertEqual(one(block(english, "active-topic"), "strong", lang="en").children, [translated["en"]])
    check_card_topic(english, other)
    listing = return_to_listing(guest, english, other, topic, "en")
    check_filtered_cards(english, listing, [other], "en")


def check_shortcuts(admin, legacy):
    """La ficha abre la raíz. Solo las propuestas públicas habilitan el segundo destino."""
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.rondas import propose, reveal

    guest = client()
    fresh = activate(user=admin, question="What data is missing for a new assessment?")
    translated = "¿Qué datos faltan para una nueva evaluación?"
    with editing(fresh.pk) as locked:
        append(locked, fresh.root_id, kind="trial.translation", actor_id="muestra", reason="Ensayo bilingüe",
               data=dict(original="en", language="es", text=translated))
    args = fresh.pk, fresh.root_id
    proposal = dict(general_objective="Propuesta todavía reservada", specific_objectives=["Cotejar datos"],
                    assumptions=[], sources=["Anexo"])
    propose(*args, actor_id="Luz", proposal=proposal)
    propose(*args, actor_id="Mar", proposal=dict(proposal, general_objective="Estudiar el periodo"))

    def destinations(page, project, modes):
        card = project_card(page, project)
        check_indicator(card, None, "En planificación", "Sin solicitudes de ayuda")
        links = list(elements(card, "a"))
        check.assertIn("Ficha", links[0])
        check.assertEqual([href(link) for link in links], list(modes))
        check.assertEqual(len(list(elements(card, **{"class": "project-views"}))), int(len(links) > 1))
        for url, mode in modes.items():
            check.assertTrue(any(elements(visit(guest, url), **{"data-mode": mode})))

    with CaptureQueriesContext(connection) as load:
        start = visit(guest, "/")
    check.assertLessEqual(len(load), 9)
    check.assertNotIn("Propuesta todavía reservada", start)
    check.assertIn(translated, one(start, id=f"title-{fresh.pk}"))
    check.assertIn(fresh.root.text, one(project_card(start, fresh), "p", lang="en"))
    for project in (fresh, legacy):
        destinations(start, project, {f"/p/{project.pk}/": "ficha"})
    reveal(*args, actor_id="equipo", reason="Apertura del ensayo")
    path = f"/p/{fresh.pk}/"
    destinations(visit(guest, "/"), fresh, {path: "ficha", path + "?vista=red#explorar": "red"})
    check.assertFalse(any(elements(visit(guest, "/?tema=salas"), "a", href=path)))
    guest.defaults["HTTP_ACCEPT_LANGUAGE"] = "en-gb"
    original = visit(guest, "/")
    check.assertIn(fresh.root.text, one(original, id=f"title-{fresh.pk}", lang="en"))
    check.assertNotIn(translated, original)
    check.assertIn(legacy.root.text, one(original, id=f"title-{legacy.pk}", lang="es"))


def check_public_controls(node, project, location):
    """Contrastar destinos y campos de gestión, sin filtrar palabras del texto público."""
    base = f"/p/{project.pk}/"
    for control in elements(node):
        attrs = dict(control.attributes)
        check.assertNotIn(attrs.get("id"), {"fund", "inicio-investigacion", "iniciar-investigacion"})
        check.assertNotIn(attrs.get("name"), {"daily_tokens", "allow_children", "estimated_tokens"})
        targets = [attrs[key] for key in ("href", "action", "formaction") if key in attrs]
        if attrs.get("name") == "next":
            targets.append(attrs["value"])
        for raw in targets:
            path = unquote(urlsplit(urljoin(location, raw)).path)
            check.assertFalse((path + "/").startswith("/gestion/"), (location, raw))
            if path.startswith("/p/"):
                check.assertTrue(path.startswith(base), (location, raw))


def check_public_planning(guest, projects, route):
    """Seguir los enlaces de cada homónimo y volver desde P1 en el otro idioma."""
    def check_detail(page, project, lang):
        check.assertIn(("lang", lang), page.attributes)
        destination = language_destination(page)
        check.assertEqual(urlsplit(destination).path, f"/p/{project.pk}/")
        check.assertEqual(query(destination).get("pregunta"), ["P1"])
        check.assertIn(project.pk, block(page, "project-reference"))
        check.assertIn("P1 · v1", block(one(page, id="ficha"), "question"))
        title = project.root.text if lang == "es" else "What equipment is missing?"
        check.assertIn(title, one(page, "h1"))
        check.assertIn(project.root.text, page)
        check_public_controls(page, project, destination)

    listing = visit(guest, route)
    for project in projects:
        for lang, other in (("en", "es"), ("es", "en")):
            check.assertIn(("lang", lang), listing.attributes)
            check.assertEqual(language_destination(listing), route)
            card = project_card(listing, project)
            check_public_controls(card, project, route)
            address = href(one(one(card, "h3"), "a"))
            check.assertEqual(address, f"/p/{project.pk}/")
            detail = visit(guest, address)
            check_detail(detail, project, lang)

            request = one(detail, "article", id="solicitud-H20")
            links = [href(a) for a in elements(request, "a")
                     if urlsplit(href(a)).fragment == "ficha" and query(href(a)).get("pregunta") == ["P1"]]
            check.assertEqual(len(links), 1, (address, lang, "H20 → P1"))
            target = urljoin(address, links[0])
            check.assertEqual(urlsplit(target).path, address)
            selected = visit(guest, target)
            check_detail(selected, project, lang)
            switched = parse_html(switch_language(guest, selected, other, fragment="ficha"))
            check_detail(switched, project, other)
            back = one(block(switched, "project-path"), "a", href=route + "#investigaciones")
            listing = visit(guest, href(back))


def check_planning(admin):
    """Una raíz puede ser atómica. Los homónimos dependen del idioma visible."""
    from pruebas.structure_case import debate
    from servidor.administracion.proyectos import activate, assign_topic
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.ayuda import request_help
    from servidor.investigacion.estructura import decide

    defined = activate(user=admin, question="¿Qué equipo hace falta?", context="Inventario de la sede norte.")
    draft = activate(user=admin, question="¿Qué instrumentos faltan?", context="Inventario de la sede sur.")
    assign_topic(user=admin, projects=[defined, draft], code="sedes", title="Sedes")
    for project in (defined, draft):
        with editing(project.pk) as locked:
            append(locked, project.root_id, kind="trial.translation", actor_id="muestra",
                   reason="Título inglés común", data=dict(original="es", language="en", text="What equipment is missing?"))
    guest = client()
    route = "/?tema=sedes"
    before = visit(guest, route)
    check_indicator(topic_row(before, "sedes"), None, "En planificación", "Sin solicitudes de ayuda")
    check.assertFalse(any(elements(before, **{"class": "project-scope"})))
    decision, *_ = debate(defined, defined.root_id, "Cotejar el inventario")
    decide(defined.pk, defined.root_id, **dict(decision, reason="Basta una comprobación independiente."),
           assessment={"bounded": True, "independent_check": True, "little_gain": True})
    after = parse_html(switch_language(guest, before, "en"))
    for project in (defined, draft):
        card = project_card(after, project)
        check.assertIn(project.context, block(card, "project-scope"))
        check.assertIn(project.root.text, one(card, "p", lang="es"))
    check_indicator(project_card(after, draft), None, "In planning", "No requests for help")
    check_indicator(project_card(after, defined), ("0", "1"), "0 %", "No requests for help")
    check_indicator(topic_row(after, "sedes"), ("0", "1"), "0 %", "No requests for help")
    # Coinciden título traducido, código de pregunta, código de ayuda y necesidad.
    for project in (defined, draft):
        request_help(project.pk, project.root_id, request_id="H20", actor_id="Sol", category="datos",
                     public=True, attempts="Revisar inventario", need="un inventario actualizado.",
                     action="Indicar fecha", responsible="Equipo")
    other = activate(user=admin, question="¿Qué salas quedan disponibles?")
    assign_topic(user=admin, projects=[other], code="salas", title="Salas")
    for filter_code in ("sedes", "salas"):
        listing = visit(guest, "/?tema=" + filter_code)
        topic = topic_row(listing, "sedes")
        trigger = block(topic, "directory-help needed")
        choices = one(topic, id=dict(trigger.attributes)["popovertarget"])
        check.assertEqual(len(list(elements(choices, "a"))), 2)
        for project in (defined, draft):
            address = f"/p/{project.pk}/?pregunta=P1#solicitud-H20"
            option = one(choices, "a", href=address)
            check.assertIn("What equipment is missing?", option)
            check.assertIn(project.context, option)
            check.assertNotIn(project.pk, " ".join(str(c) for c in option.children))
            target = visit(guest, address)
            one(target, "article", id="solicitud-H20")
            check_help_alert(target, "1 request for human help", "1 affected question",
                             target="#solicitud-H20", active=None)
    check_public_planning(guest, (defined, draft), route)


def check_activation_topics(admin):
    """La raíz, la ronda, el tema y el vínculo se crean o se deshacen juntos."""
    from servidor.administracion.models import Project, ProjectTopic, ResearchTopic
    from servidor.administracion.proyectos import ActivationError, activate, assign_topic, check_activation
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.models import ResearchEvent
    from servidor.investigacion.rondas import begin_round
    from servidor.telemetria.models import QuestionEvent

    def totals():
        return tuple(model.objects.count() for model in
                     (Project, QuestionEvent, ResearchEvent, ResearchTopic, ProjectTopic))

    base = assign_topic(user=admin, projects=[], code="costa", title="Costa", title_en="Coast")
    before = totals()
    draft = dict(question="¿Qué estaciones se comparan?", topic="+", topic_title=" Ríos y lagos ",
                 topic_title_en="Rivers and lakes")
    check_activation(**draft)
    inactive = SimpleNamespace(is_authenticated=True, is_active=False, is_superuser=True)
    with check.assertRaises(PermissionDenied):
        activate(user=inactive, **draft)
    for invalid in (dict(topic="ausente"), dict(topic="costa&tema=otro"), dict(topic=None),
                    dict(topic_title=" "), dict(topic_title="A\0B"), dict(topic_title="x" * 161),
                    dict(topic_title_en="x" * 161), dict(topic_title="Costa", topic_title_en="Another coast")):
        with check.assertRaises(ActivationError):
            activate(user=admin, **dict(draft, **invalid))
        check.assertEqual(totals(), before)

    def withdraw(*args, **kwargs):
        begin_round(*args, **kwargs)
        ResearchTopic.objects.filter(pk=base.pk).delete()

    with patch("servidor.administracion.proyectos.begin_round", side_effect=withdraw):
        with check.assertRaisesRegex(ActivationError, "ya no está disponible"):
            activate(user=admin, question="¿Se retiró el tema?", topic=base.pk)
    check.assertEqual(totals(), before)
    with patch.object(ProjectTopic.objects, "get_or_create", side_effect=IntegrityError("Sin vínculo")):
        with check.assertRaisesRegex(IntegrityError, "Sin vínculo"):
            activate(user=admin, **draft)
    check.assertEqual(totals(), before)

    # El mismo enunciado puede aparecer en dos temas y también sin clasificar.
    chosen = activate(user=admin, question=draft["question"], topic=base.pk)
    general = activate(user=admin, question=draft["question"])
    first = activate(user=admin, **draft)
    second = activate(user=admin, **dict(draft, question="¿Cuántas mediciones hay?"))
    check.assertEqual(ResearchTopic.objects.count(), 2)
    check.assertEqual(first.classification.topic.title, "Ríos y lagos")
    check.assertEqual(first.classification.topic_id, "rios-y-lagos")
    check.assertEqual(second.classification.topic_id, first.classification.topic_id)
    check.assertNotEqual(first.root_id, second.root_id)
    translated = "Which stations are being compared?"
    for project in (chosen, first, general):
        with editing(project.pk) as locked:
            append(locked, project.root_id, kind="trial.translation", actor_id="muestra",
                   reason="Título inglés común", data=dict(original="es", language="en", text=translated))
    guest = client()
    for locale, name in (("es", "Ríos y lagos"), ("en-gb", "Rivers and lakes")):
        guest.defaults["HTTP_ACCEPT_LANGUAGE"] = locale
        listing = visit(guest, "/")
        lang = locale[:2]
        for project in (chosen, first, general):
            title = one(listing, "span", id=f"title-{project.pk}")
            check.assertEqual(title.children, [draft["question"] if lang == "es" else translated])
        check_card_topic(listing, chosen, "Costa" if lang == "es" else "Coast", lang)
        check_card_topic(listing, general, "Sin investigación general asignada" if lang == "es" else "No general research assigned", lang)
        page = visit(guest, "/?tema=rios-y-lagos")
        check.assertIn(name, topic_row(page, "rios-y-lagos"))
        check.assertNotIn(chosen.pk, block(page, "project-grid"))
        check_filtered_cards(page, listing, (first, second), lang)
        for project in (first, second):
            detail = visit(guest, f"/p/{project.pk}/")
            check.assertIn(name, one(detail, "a", href="/?tema=rios-y-lagos#investigaciones"))

    for name in ("湖泊", "Cuencas " * 20):
        project = activate(user=admin, question="¿Qué se mide?", topic="+", topic_title=name)
        code = project.classification.topic_id
        check.assertRegex(code, r"^[a-z0-9][a-z0-9-]{0,63}$")
        check_card_topic(visit(guest, f"/?tema={code}"), project)
        check_card_topic(visit(guest, "/"), project, " ".join(name.split()))


def check_network(project, target):
    """Seguir la actividad de otra pregunta sin perder el tema, el periodo ni el agente."""
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.red import agent_mark

    rows = timeline(project.pk)
    cut = rows.last().sequence
    since = rows.get(kind="round.reveal", event_id=project.root_id).sequence
    path = f"/p/{project.pk}/"
    key = agent_mark("Vega")["key"]
    url = path + f"?vista=red&alcance=proyecto&pregunta=P23&buscar=P&corte={cut}&desde={since}&agente={key}"
    for lang in ("es", "en"):
        guest = client()
        guest.defaults["HTTP_ACCEPT_LANGUAGE"] = lang
        network = one(visit(guest, url), id="red")
        remote = next(href(a) for a in elements(network, "a")
                      if "#comentario-" in href(a) and query(href(a)).get("pregunta") == ["P17"])
        channel = visit(guest, urljoin(path, remote))
        one(channel, id=remote.split("#")[1])
        trail = [href(a) for a in elements(block(channel, "project-path"), "a")]
        check.assertEqual(trail, ["/", target, f"{path}?corte={cut}#explorar", "#ficha"])
        context = query(language_destination(channel))
        check.assertEqual(context, dict(query(url), pregunta=["P17"], grupo=query(remote)["grupo"]))
        check.assertTrue(any(elements(block(visit(guest, trail[1]), "project-grid"), "a", href=path)))


def check_mixed_sizes(admin, rooms, second, legacy):
    """El alta sin hojas comparte tema con las tres tarjetas que suman 17/32."""
    from servidor.administracion.proyectos import assign_topic

    assign_topic(user=admin, projects=[legacy], code="salas", title="Salas de ensayo", title_en="Test rooms")
    guest = client()
    listing = visit(guest, "/")
    members = [*rooms, legacy]
    check_indicator(project_card(listing, legacy), None, "En planificación", "Sin solicitudes de ayuda")
    bars = [dict(one(project_card(listing, p), "progress").attributes) for p in rooms]
    totals = tuple(str(sum(int(bar[key]) for bar in bars)) for key in ("value", "max"))
    check.assertEqual(totals, ("17", "32"))
    for selected, visible in (("salas", members), ("escala", [second])):
        page = visit(guest, "/?tema=" + selected)
        check_filtered_cards(page, listing, visible, "es")
        check_indicator(topic_row(page, "salas"), totals, "53,1 %", "2 solicitudes de ayuda humana")
        check_indicator(topic_row(page, "escala"), ("13", "24"), "54,2 %", "1 solicitud de ayuda humana")


def check_shared_leaf(guest, project):
    """La tarjeta de un tema sin seleccionar también debe reflejar la última fusión."""
    from servidor.investigacion.grafo import merge
    from servidor.investigacion.navegacion import navigation

    merge(project.pk, duplicate="P15", target="P10", actor_id="equipo", reason="Una sola medición")
    detail = navigation(project, {"pregunta": "P10"})
    check.assertEqual(len(detail["selected"]["parents"]), 2)
    root = detail["root"]
    check.assertEqual((root["solved"], root["total"]), (12, 23))
    directory = visit(guest, "/?tema=salas")
    topic = topic_row(directory, "escala")
    one(topic, "progress", value=str(root["solved"]), max=str(root["total"]))
    check.assertNotIn(project.pk, block(directory, "project-grid"))


def check_accepted_help(waiting, call, first):
    """La respuesta pendiente conserva el aviso. Su aceptación solo retira la H04 de este proyecto."""
    from servidor.administracion.fuentes import submit_source
    from servidor.investigacion.ayuda import respond, verify

    def check_help(project_text, topic_text):
        page = visit(client(), "/?tema=salas")
        check_indicator(project_card(page, waiting), ("0", "4"), "0 %", project_text)
        topic = topic_row(page, "salas")
        check_indicator(topic, ("17", "32"), "53,1 %", topic_text)
        pending = [(first, "P29")]
        if project_text.startswith("1"):
            pending.append((waiting, "P17"))
        check_destinations(page, "salas", pending)

    source = submit_source(project_id=waiting.pk, event_id=call.event_id, contribution_id=uuid4(),
                           citation="https://campus.example.org/tarifa.pdf")
    answers = dict(origin="Oficina del campus", issued_on="2030-01-01", validity="2030",
                   amount="15", currency="EUR", billing_unit="hour", services="Limpieza")
    response = respond(waiting.pk, "H04", source_id=source.pk, answers=answers)
    check_help("1 solicitud de ayuda humana", "2 solicitudes de ayuda humana")
    verify(waiting.pk, "H04", actor_id="Iris", response_sequence=response.sequence, accepted=True,
           reason="Cotización de ensayo cotejada", consumers=["P23", "P31"])
    check_help("Sin solicitudes de ayuda", "1 solicitud de ayuda humana")


def check_unavailable(full, waiting, second, legacy):
    """Un estado ilegible invalida su tema sin alterar las hojas ni la ayuda del vecino."""
    from servidor.investigacion.acciones import append, editing

    guest = client()
    guest.defaults["HTTP_ACCEPT_LANGUAGE"] = "en"
    with editing(full.pk) as locked:
        append(locked, full.root_id, kind="trial.result", actor_id="muestra",
               reason="Comprobar el directorio", data={"state": "desconocido"})
    # El alta sin ronda y el proyecto sin progreso siguen siendo legibles.
    listing = visit(guest, "/")
    check_indicator(project_card(listing, legacy), None, "In planning", "No requests for help")
    check_indicator(project_card(listing, waiting), ("0", "4"), "0 %", "1 request for human help")
    check_indicator(project_card(listing, full), None, "Indicators unavailable", None)
    for page in (listing, visit(guest, "/?tema=escala")):
        check_indicator(topic_row(page, "archivo"), None, "In planning", "No requests for help")
        check_indicator(topic_row(page, "salas"), None, "Indicators unavailable", None)
        check_indicator(topic_row(page, "escala"), ("12", "23"), "52.2 %", "1 request for human help")
    with editing(legacy.pk) as locked:
        append(locked, legacy.root_id, kind="trial.result", actor_id="muestra",
               reason="Comprobar la ficha individual", data={"state": "desconocido"})
    failed = visit(guest, "/?tema=archivo")
    card = project_card(failed, legacy)
    check_indicator(card, None, "Indicators unavailable", None)
    check_indicator(topic_row(failed, "archivo"), None, "Indicators unavailable", None)
    check.assertFalse(any(elements(card, "a", **{"class": "single"})))
    check.assertFalse(any(elements(card, **{"class": "directory-help needed"})))
    for selected in (None, "salas", "escala"):
        with CaptureQueriesContext(connection) as load:
            page = visit(guest, f"/?tema={selected}" if selected else "/")
        check.assertLessEqual(len(load), 9)
        check_topics(page, "salas", "escala", "archivo", "_sin-asignar", active=selected)
        rooms = topic_row(page, "salas")
        check_indicator(rooms, None, "Indicators unavailable", None)
        check.assertNotIn("53.1 %", rooms)
        scale = topic_row(page, "escala")
        check_indicator(scale, ("12", "23"), "52.2 %", "1 request for human help")
        if selected == "escala":
            check.assertNotIn(full.pk, block(page, "project-grid"))
            check_indicator(project_card(page, second), ("12", "23"), "52.2 %", "1 request for human help")
        else:
            check_indicator(project_card(page, full), None, "Indicators unavailable", None)
            check_indicator(project_card(page, waiting), ("0", "4"), "0 %", "1 request for human help")


def check_homonym_marks():
    """Reutilizar las tarjetas al cambiar de filtro no conserva variantes anteriores."""
    from servidor.administracion.temas import distinguish_titles

    def make(text, context, translation=None):
        return SimpleNamespace(root=SimpleNamespace(text=text, translation=translation),
                               context=context, question_count=1)

    spaced = make("¿Qué  salas   quedan?", "Sede norte.")
    plain = make("¿Qué salas quedan?", "Sede norte.")
    distant = make("¿Qué salas quedan?", "Sede sur.")
    distinguish_titles([spaced, plain, distant])
    check.assertTrue(all(p.homonym for p in (spaced, plain, distant)))
    check.assertEqual((spaced.variant, plain.variant), (1, 2))
    distinguish_titles([spaced, distant])
    for project in (spaced, distant):
        check.assertTrue(project.homonym)
        check.assertIsNone(project.variant)
    distinguish_titles([spaced])
    check.assertFalse(spaced.homonym)
    check.assertIsNone(spaced.variant)

    translated = make("¿Qué salas quedan?", "Sede este.", "Which rooms remain?")
    original = make("Which rooms remain?", "Sede este.")
    distinguish_titles([original, translated])
    check.assertEqual((original.variant, translated.variant), (1, 2))


def check_prepare_scale(admin, legacy):
    """Los cortes y la estructura se leen en conjunto para proyectos sin ayuda."""
    from servidor.administracion.models import Project
    from servidor.administracion.proyectos import activate
    from servidor.administracion.temas import _prepare

    def prepare(projects):
        # Cargar las raíces junto con los proyectos, igual que en la portada.
        keys = [p.pk for p in projects]
        with CaptureQueriesContext(connection) as captured:
            cards = Project.objects.select_related("root", "classification__topic").in_bulk(keys)
            _prepare(iter(cards.values()))
        check.assertEqual(len(captured), 3)
        check.assertCountEqual(cards, keys)
        return cards

    trees = [build(admin, n, with_help=False) for n in range(41, 45)]
    fresh = [activate(user=admin, question=f"¿Qué material falta en la sede {i}?") for i in range(13)]
    small = [*trees, legacy, fresh[0]]
    expected = prepare(small)
    actual = prepare([*small, *fresh[1:]])
    for key, card in expected.items():
        check.assertEqual(actual[key].indicators, card.indicators)
    for project in trees:
        check.assertGreater(actual[project.pk].indicators.total, 0)
        check.assertEqual(actual[project.pk].indicators.calls, ())
    for project in [legacy, *fresh]:
        card = actual[project.pk]
        check.assertEqual((card.indicators.solved, card.indicators.total), (0, 0))
        check.assertEqual(card.indicators.calls, ())
        check.assertTrue(card.single)
        check.assertEqual(card.views, ())


def exercise():
    from servidor.administracion.proyectos import assign_topic
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.ayuda import request_help

    check_empty()
    check_homonym_marks()
    admin, full, waiting, first, second, legacy = check_topic_migration()
    with transaction.atomic():
        check_prepare_scale(admin, legacy)
        transaction.set_rollback(True)
    with transaction.atomic():
        check_planning(admin)
        transaction.set_rollback(True)
    with transaction.atomic():
        check_activation_topics(admin)
        transaction.set_rollback(True)
    with transaction.atomic():
        check_long_topics(admin, waiting, second)
        transaction.set_rollback(True)
    guest = client()
    before = timeline(waiting.pk).count()
    # H04 afecta a dos ramas. Reintentar la misma solicitud conserva un solo aviso.
    call = timeline(waiting.pk).get(kind="help.request")
    fields = {key: call.data[key] for key in ("request_id", "category", "need", "attempts", "action", "responsible")}
    retry = request_help(waiting.pk, call.event_id, actor_id=call.actor_id, public=True, **fields)
    check.assertEqual(retry.pk, call.pk)
    untagged = visit(guest, "/")
    check_topics(untagged, "_sin-asignar")
    check.assertIn("5 en total", untagged)
    check.assertNotIn("Consulta privada", untagged)
    check_indicator(project_card(untagged, full), ("4", "4"), "100 %", "Sin solicitudes de ayuda")
    check_indicator(project_card(untagged, waiting), ("0", "4"), "0 %", "1 solicitud de ayuda humana")
    for project in (first, second):
        check_indicator(project_card(untagged, project), ("13", "24"), "54,2 %", "1 solicitud de ayuda humana")
    check_indicator(project_card(untagged, legacy), None, "En planificación", "Sin solicitudes de ayuda")
    rooms = [full, waiting, first]
    registration(admin, rooms, second)
    with CaptureQueriesContext(connection) as load:
        all_projects = visit(guest, "/")
    check.assertIn("Elige una pregunta y sigue el debate. Consulta las fuentes y los hallazgos, "
                   "participa en las investigaciones sin necesidad de crear una cuenta.", all_projects)
    check.assertIn("5 en total", all_projects)
    check_topics(all_projects, "salas", "escala", "_sin-asignar")
    for project in (full, waiting, first, second, legacy):
        check_card_topic(untagged, project, "Sin investigación general asignada")
        title = "Sin investigación general asignada" if project is legacy else "Ensayo a escala" if project is second else "Salas de ensayo"
        check_card_topic(all_projects, project, title)
        check.assertEqual(block(project_card(all_projects, project), "directory-status"),
                          block(project_card(untagged, project), "directory-status"))
    check.assertIn(legacy.root.text, all_projects)
    check.assertNotIn("Consulta privada", all_projects)
    check.assertFalse(any(elements(all_projects, **{"class": "active-topic"})))
    check.assertFalse(any(elements(all_projects, "a", **{"aria-current": "true"})))
    check.assertFalse(timeline(legacy.pk).exists())
    legacy_path = block(visit(guest, f"/p/{legacy.pk}/"), "project-path")
    check.assertTrue(any(elements(legacy_path, "a", href="/#investigaciones")))
    check.assertIn("En planificación", all_projects)
    check.assertNotIn("H997", all_projects)
    check_destinations(all_projects, "salas", [(waiting, "P17"), (first, "P29")])
    check_destinations(all_projects, "escala", [(second, "P30")])
    # 4/4 + 0/4 + 13/24. La cobertura se pondera por las hojas únicas de cada árbol.
    route = "/?tema=salas"
    target = route + "#investigaciones"
    topic = topic_row(all_projects, "salas")
    check.assertIn("Salas de ensayo", topic)
    check_indicator(topic, ("17", "32"), "53,1 %", "2 solicitudes de ayuda humana")
    # H04 cuenta una vez en su propio árbol aunque afecte a P23 y P31.
    with CaptureQueriesContext(connection) as filtered_load:
        filtered = visit(guest, href(block(topic, "topic-card")))
    check.assertIn("3 en total", filtered)
    check_topics(filtered, "salas", "escala", "_sin-asignar", active="salas")
    check_filtered_cards(filtered, all_projects, rooms, "es")
    check.assertNotIn(legacy.root.text, filtered)
    check.assertTrue(any(elements(filtered, "a", href=target, **{"aria-current": "true"})))
    active = block(filtered, "active-topic")
    check.assertIn("Salas de ensayo", active)
    other = "/?tema=escala#investigaciones"
    check.assertEqual(one(filtered, "a", href=other), one(all_projects, "a", href=other))
    grid = block(filtered, "project-grid")
    check.assertIn("1 solicitud de ayuda humana", grid)
    check.assertIn("Sin solicitudes de ayuda", grid)
    check.assertIn("100 %", grid)
    check.assertTrue(any(elements(grid, "progress", value="0", max="4")))
    check.assertIn(first.pk, grid)  # Los proyectos sintéticos comparten los ocho primeros caracteres.
    check.assertNotIn(second.pk, grid)
    path = f"/p/{waiting.pk}/"
    check.assertTrue(any(elements(grid, "a", href=path)))
    views = block(project_card(grid, waiting), "project-views")
    check.assertEqual([href(a) for a in elements(views, "a")],
                      [f"{path}?vista={mode}#explorar" for mode in ("arbol", "mapa", "lista", "red")])
    tracking = [dict(link.attributes)["href"] for link in elements(grid, "a")
                if "/seguimiento/" in dict(link.attributes)["href"]]
    check.assertTrue(tracking)
    check.assertEqual(guest.get(tracking[0]).status_code, 200)
    check.assertTrue(any(elements(visit(guest, path), "div", **{"data-mode": "arbol"})))
    # El enlace a la raíz conserva el corte histórico, incluso desde una subpregunta.
    cut = call.sequence
    historical = visit(guest, f"{path}?pregunta=P17&vista=mapa&corte={cut}")
    trail = block(historical, "project-path")
    check.assertEqual([dict(a.attributes)["href"] for a in elements(trail, "a")],
                      ["/", target, f"{path}?corte={cut}#explorar", "#ficha"])
    check.assertIn("P17", trail)
    check.assertIn(waiting.pk, block(historical, "project-reference"))
    check.assertNotIn(waiting.pk, trail)
    check.assertEqual(timeline(waiting.pk).count(), before)
    check_network(waiting, target)
    future = timeline(waiting.pk).last().sequence + 1
    for _ in range(2):
        missing = guest.get(path, dict(vista="mapa", pregunta="P17", corte=future))
        check.assertEqual(missing.status_code, 404)
        check.assertNotIn("Tarifa posterior", missing.content.decode())
    check.assertEqual(timeline(waiting.pk).count(), before)
    for url in ("/?tema=desconocido", "/?tema=salas&tema=escala", path + "?vista=desconocida",
                path + "?corte=1&corte=2", path + "?zoom=extra", path + "?pagina=-1"):
        with CaptureQueriesContext(connection) as rejected:
            check.assertEqual(guest.get(url).status_code, 404)
        check.assertLessEqual(len(rejected), 1, url)
        check.assertFalse(any("investigacion_researchevent" in row["sql"] for row in rejected), url)
    # Proyectos, cortes, árbol y avance, traducciones, seguimientos y cuatro expedientes de ayuda.
    for queries in (load, filtered_load):
        check.assertLessEqual(len(queries), 9)
    destination = language_destination(filtered)
    check.assertEqual(destination, route)
    change = submit(guest, "/idioma/", dict(language="en", next=destination))
    check.assertEqual((change.status_code, change.url), (302, route))
    english = visit(guest, change.url)
    check.assertEqual(language_destination(english), route)
    check.assertIn("take part in the research without creating an account", english)
    check.assertIn("Test rooms", block(english, "active-topic"))
    fallback, = elements(english, "a", href="/?tema=escala#investigaciones")
    check.assertTrue(any(elements(fallback, "h3", lang="es")))
    check_topics(english, "salas", "escala", "_sin-asignar", active="salas")
    restored = return_to_listing(guest, english, waiting, target, "en")
    check_topics(restored, "salas", "escala", "_sin-asignar")
    check_filtered_cards(english, restored, rooms, "en")
    check_card_topic(restored, second, "Ensayo a escala")
    check_card_topic(restored, legacy, "No general research assigned", "en")
    check_indicator(topic_row(english, "salas"), ("17", "32"), "53.1 %", "2 requests for human help")
    check_destinations(english, "salas", [(waiting, "P17"), (first, "P29")])
    translated = project_card(english, waiting)
    check_indicator(translated, ("0", "4"), "0 %", "1 request for human help")
    check.assertEqual(href(block(translated, "directory-help needed")), path + "?pregunta=P17#solicitud-H04")
    check.assertIn("How much does it cost to share the campus room?", one(translated, "h3"))
    check.assertIn(waiting.root.text, one(translated, "p", lang="es"))
    check.assertEqual([a.children[-1] for a in elements(block(translated, "project-views"), "a")],
                      ["Tree", "Map", "List", "Agent network"])
    again = visit(guest, href(one(restored, "a", href=target)))
    spanish = parse_html(switch_language(guest, again, "es"))
    check.assertEqual(language_destination(spanish), route)
    check.assertEqual(block(spanish, "research-index"), block(filtered, "research-index"))
    restored_es = return_to_listing(guest, spanish, waiting, target, "es")
    check_topics(restored_es, "salas", "escala", "_sin-asignar")
    check.assertEqual(block(restored_es, "research-index"), block(all_projects, "research-index"))
    restored_en = parse_html(switch_language(guest, restored_es, "en"))
    check.assertEqual(block(restored_en, "research-index"), block(restored, "research-index"))
    with transaction.atomic():
        check_mixed_sizes(admin, rooms, second, legacy)
        transaction.set_rollback(True)
    check_shortcuts(admin, legacy)
    check_shared_leaf(guest, second)
    assign_topic(user=admin, projects=[legacy], code="archivo", title="Archivo histórico")
    archive = visit(guest, "/?tema=archivo")
    check_topics(archive, "salas", "escala", "archivo", "_sin-asignar", active="archivo")
    check_indicator(topic_row(archive, "archivo"), None, "In planning", "No requests for help")
    with transaction.atomic():
        check_accepted_help(waiting, call, first)
        transaction.set_rollback(True)
    check_unavailable(full, waiting, second, legacy)
    print("2 temas · 5 proyectos · 53,1 % · 2 idiomas · historial de P17 · tercer tema sin hojas · H04 atendida")


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise()
