"""T042 y T050. Portada, salas, créditos, descargas y panel de La Horda con datos ficticios."""
from collections import Counter
from hashlib import sha256
from html import unescape
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import sys
from unittest.mock import patch
from urllib.parse import parse_qs, urljoin, urlsplit
from uuid import UUID, uuid4
from zipfile import ZipFile

from django.test.html import parse_html

from pruebas.arranque_demo_case import check_leaf_catalog, check_leaf_merge, check_parallel_trials, check_trial_start
from pruebas.edicion_sala_case import check_openresearch, check_p1_edition
from pruebas.salas import check_room_links, link_label, participation_links, populate, prepare_rooms, simulated_review
from pruebas.idioma_case import check_resources, check_suggestion, elements, language_destination, switch_language
from pruebas.portal_case import administrator, check, client, setup, submit
from pruebas.recorrido_case import Journey, activity_text, check_topic_journey, check_verdict, check_verdict_periods
from pruebas.valoracion_case import check_share


def home_title(main, lang, area):
    headings = list(elements(main, "h1"))
    check.assertEqual(len(headings), 1, f"{area} · {lang} · se esperaba un solo h1 en main")
    return headings[0]


def check_panel(main, lang, total):
    title = home_title(main, lang, "panel · resumen")
    check.assertIn(("id", "panel-titulo"), title.attributes, "resumen")
    order = ("resumen", "decisiones", "seguimiento-automatico", "investigaciones", "actividad-24h", "recursos")
    sections = [node for node in elements(main, "section") if dict(node.attributes).get("id") in order]
    check.assertEqual([dict(section.attributes)["id"] for section in sections], list(order))
    for section in sections:
        attrs = dict(section.attributes)
        headings = (node for node in elements(section) if node.name in ("h1", "h2", "h3", "h4", "h5", "h6"))
        heading = next(headings, None)
        check.assertIsNotNone(heading, attrs["id"])
        level = "h1" if attrs["id"] == "resumen" else "h2"
        check.assertEqual((heading.name, dict(heading.attributes).get("id")),
                          (level, attrs["aria-labelledby"]), attrs["id"])
    check.assertEqual(len(list(elements(main, id="fondo"))), 1)
    check.assertFalse(any(elements(main, **{"class": "hero"})))
    check.assertEqual(title.children, ["Panel de administración" if lang == "es" else "Administration dashboard"])
    summary, pending = sections[:2]
    active, agents, solved, decisions = elements(summary, "dd")
    check.assertEqual(active.children, [str(total)])
    # Cada árbol sintético aporta 24 hojas. La demo de siete proyectos tiene nueve.
    # Ninguna muestra conserva reservas con presencia ni dictámenes vigentes.
    atomic = {0: 0, 1: 24, 2: 48, 7: 9}[total]
    check.assertEqual(agents.children, ["0"])
    if atomic:
        denominator, = elements(solved, "span")
        check.assertEqual(solved.children, ["0", denominator])
        check.assertEqual(denominator.children, [f"/ {atomic}"])
    else:
        check.assertEqual(solved.children, ["0"])
    actions = list(elements(pending, "p", **{"class": "action"}))
    check.assertEqual(decisions.children, [str(len(actions))])
    for label in (("Agentes conectados", "Preguntas resueltas", "En seguimiento automático",
                   "Requieren tu decisión", "Actividad de las últimas 24 horas") if lang == "es" else
                  ("Connected agents", "Solved questions", "Under automatic monitoring",
                   "Need your decision", "Activity in the last 24 hours")):
        check.assertIn(label, main)


def home(browser, lang, total, *, admin=False, staff=False):
    response = browser.get("/", HTTP_ACCEPT_LANGUAGE=lang)
    check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, lang))
    check.assertIn("Cookie", response.headers["Vary"])
    document = parse_html(response.content.decode())
    check_resources(document)
    ids = [value for node in elements(document) for key, value in node.attributes if key == "id"]
    check.assertEqual(len(ids), len(set(ids)))
    header, = elements(document, "header")
    check.assertEqual(any(elements(header, "a", href="/entrar/")), not (admin or staff))
    check.assertEqual(any(elements(header, "form", action="/salir/", method="post")), admin or staff)
    check.assertEqual(any(elements(header, "a", href="/nueva/")), admin)
    check.assertEqual(any(elements(header, "a", href="/gestion/ontologia/")), admin)
    main, = elements(document, "main")
    if admin:
        check.assertIn("no-store", response.headers["Cache-Control"])
        check_panel(main, lang, total)
    else:
        title = home_title(main, lang, "portada pública")
        check.assertNotIn("/gestion/", str(main))
        check.assertFalse(any(elements(main, id="resumen")))
        check.assertIn("Así investigan" if lang == "es" else "How AI agents", title)
        check.assertIn("los agentes de IA" if lang == "es" else "do research", title)
        illustration, = elements(main, "svg", **{"class": "circuit", "aria-hidden": "true"})
        check.assertTrue(any(elements(illustration, "path")))
        for use in elements(illustration, "use"):
            fragment = dict(use.attributes)["href"]
            check.assertTrue(fragment.startswith("#"))
            check.assertTrue(any(elements(illustration, id=fragment[1:])))
    cards = {}
    titles = {}
    for item in elements(main, "li", **{"class": "project-entry"}):
        heading, = elements(item, "h3")
        anchor, = elements(heading, "a")
        path = dict(anchor.attributes)["href"]
        check.assertNotIn(path, cards)
        cards[path] = item
        pid = path.split("/")[2]
        title, = elements(anchor, id=f"title-{pid}")
        text, = title.children
        titles[pid] = " ".join(text.split()).casefold()
        described = [anchor]
        if admin:
            manage, = elements(item, "a", href="/gestion" + path)
            check.assertEqual(manage.children, ["Gestionar" if lang == "es" else "Manage"])
            described.append(manage)
        for link in described:
            for ref in dict(link.attributes)["aria-describedby"].split():
                check.assertTrue(any(elements(item, id=ref)), f"{path} · {ref}")
    # El nombre accesible distingue títulos repetidos en el idioma visible.
    counts = Counter(titles.values())
    for pid, title in titles.items():
        card = cards[f"/p/{pid}/"]
        link, = elements(card, "a", id=f"project-{pid}")
        homonym = counts[title] > 1
        scopes = list(elements(card, **{"class": "project-scope"}))
        check.assertEqual(len(scopes), int(homonym), pid)
        expected = f"title-{pid}"
        if homonym:
            check.assertIn(("id", f"scope-{pid}"), scopes[0].attributes)
            expected += f" scope-{pid}"
        check.assertIn(("aria-labelledby", expected), link.attributes)
    check.assertEqual(len(cards), total)
    check.assertIn(f"{total} en total" if lang == "es" else f"{total} total", main)
    empty = "Aún no hay investigaciones públicas" if lang == "es" else "There are no public research projects yet"
    check.assertEqual(empty in main, not total)
    check.assertEqual(any(elements(main, "a", href="/nueva/")), admin and not total)
    if not total:
        prompt, wait = (("Empieza con una pregunta", "Cuando el administrador") if lang == "es"
                        else ("Start with a question", "You can follow the first question"))
        check.assertEqual(prompt in main, admin)
        check.assertEqual(wait in main, not admin)
    return cards


def check_same_links(cards, administrative):
    check.assertEqual(cards.keys(), administrative.keys())
    for path in cards:
        public = [dict(a.attributes)["href"] for a in elements(cards[path], "a")]
        private = [dict(a.attributes)["href"] for a in elements(administrative[path], "a")]
        check.assertEqual(private, [*public, "/gestion" + path])


def check_home_language(browser, *, admin):
    """Cambiar de idioma desde la portada conserva la sesión y los destinos de cada tarjeta."""
    def paths(lang):
        cards = home(browser, lang, 7, admin=admin)
        return {route: [dict(a.attributes)["href"] for a in elements(card, "a")]
                for route, card in cards.items()}

    expected = paths("es")
    page = parse_html(browser.get("/").content.decode())
    for lang in ("en", "es"):
        check.assertEqual(len(list(elements(page, "button", name="language"))), 1)
        check.assertEqual(language_destination(page), "/")
        page = parse_html(switch_language(browser, page, lang))
        check.assertEqual(paths(lang), expected)


def check_tracking(card, pid, lang, expected, *, shortcuts=4):
    """El resumen y los grupos abiertos representan las mismas colaboraciones."""
    panels = list(elements(card, "details", **{"class": "project-tracking"}))
    check.assertEqual(len(panels), int(bool(expected)))
    links = [dict(a.attributes)["href"] for a in elements(card, "a")]
    calls = [url for url in links if "#solicitud-" in url]
    check.assertTrue(all(url.startswith(f"/p/{pid}/?pregunta=") for url in calls))
    check.assertEqual(len(links), 1 + shortcuts + len(expected) + len(calls))
    if not expected:
        return
    tracking, question, post, link = (("Seguimiento público", "Pregunta", "publicación", "enlace")
                                      if lang == "es" else ("Public tracking", "Question", "post", "link"))
    summary, = elements(panels[0], "summary")
    total = len(expected)
    check.assertIn(f"{tracking} ({total} {link}{'s' if total != 1 else ''})", summary)
    codes, = elements(summary, "span", **{"class": "tracked-questions"})
    questions = sorted({p["question"] for p in expected.values()}, key=lambda q: int(q[1:]))
    check.assertEqual(codes.children, [" · ".join(questions)])
    groups = list(elements(panels[0], "div", **{"class": "tracking-group"}))
    for code, group in zip(questions, groups, strict=True):
        heading, = elements(group, "h4")
        check.assertEqual(heading.children, [f"{question} {code}"])
        entries = [(key, obj) for key, obj in expected.items() if obj["question"] == code]
        entries.sort(key=lambda pair: pair[1]["first_post"])
        for (key, obj), anchor in zip(entries, elements(group, "a"), strict=True):
            attrs = dict(anchor.attributes)
            check.assertEqual(attrs["href"], f"/p/{pid}/seguimiento/{key}/")
            check.assertEqual(attrs["aria-describedby"], f"ref-{pid}")
            check.assertEqual(anchor.children, [f"{obj['alias']} · {code} · {post} #{obj['first_post']}"])


def check_first_projects():
    from django.contrib.auth import get_user_model
    from django.db import transaction
    from pruebas.arbol_sintetico import build

    def compare_homes(lang, total):
        cards = home(client(), lang, total)
        # El personal puede cerrar su sesión, pero ve las mismas tarjetas que una visita anónima.
        check.assertEqual(home(staff, lang, total, staff=True), cards)
        check_same_links(cards, home(manager, lang, total, admin=True))
        return cards

    # La demo posterior crea su propio administrador y comprueba que es la única cuenta.
    with transaction.atomic():
        manager, admin = administrator()
        staff = client()
        staff.force_login(get_user_model().objects.create_user(username="visitante", is_staff=True))
        for lang in ("es", "en"):
            compare_homes(lang, 0)
        check.assertEqual(staff.get("/nueva/").status_code, 403)
        # La referencia abreviada se amplía al llegar otra pregunta con el mismo prefijo.
        one = build(admin, 31)
        for lang, label in (("es", "Proyecto"), ("en", "Project")):
            card = compare_homes(lang, 1)[f"/p/{one.pk}/"]
            ref, = elements(card, id=f"ref-{one.pk}")
            check.assertEqual(ref.children, [f"{label} #{one.pk[:8]}"])
        two = build(admin, 32)
        check.assertEqual(one.root.text, two.root.text)
        check.assertEqual(one.pk[:8], two.pk[:8])
        # El orden de llegada de los canales no determina el de las preguntas.
        mixed = {UUID(int=n): dict(question=q, first_post=n, alias="Sol")
                 for q, n in (("P10", 31), ("P2", 24), ("P10", 18), ("P2", 11))}
        single = {UUID(int=7): dict(question="P1", first_post=7, alias="Mar")}
        for lang, label in (("es", "Proyecto"), ("en", "Project")):
            cards = compare_homes(lang, 2)
            for project, total in ((one, 31), (two, 32)):
                denied = staff.get(f"/gestion/p/{project.pk}/", HTTP_ACCEPT_LANGUAGE=lang)
                check.assertEqual(denied.status_code, 403)
                card = cards[f"/p/{project.pk}/"]
                ref, = elements(card, id=f"ref-{project.pk}")
                check.assertEqual(ref.children, [f"{label} #{project.pk}"])
                check.assertIn(project.root.text, card)
                scope, = elements(card, id=f"scope-{project.pk}")
                check.assertIn(f"{total} " + ("preguntas" if lang == "es" else "questions"), scope)
                check_tracking(card, project.pk, lang, {})
            with patch("servidor.administracion.vistas.public_links", return_value={one.pk: mixed, two.pk: single}):
                grouped = compare_homes(lang, 2)
                for project, expected in ((one, mixed), (two, single)):
                    check_tracking(grouped[f"/p/{project.pk}/"], project.pk, lang, expected)
        transaction.set_rollback(True)


def check_current_page(page, href, label=None):
    """El destino y el rótulo pertenecen al mismo enlace, con cualquier orden de atributos."""
    current = list(elements(parse_html(page), **{"aria-current": "page"}))
    if href is None:
        check.assertFalse(current)
        return
    check.assertEqual(len(current), 1, href)
    link = current[0]
    check.assertEqual((link.name, dict(link.attributes).get("href")), ("a", href))
    if label is not None:
        check.assertEqual(link.children, [label], href)


def check_cards(browser, manager, lang, read):
    from servidor.administracion.models import Project
    from servidor.agentes.canales import public_links
    from servidor.investigacion.grafo import snapshot
    from servidor.investigacion.models import ResearchEvent
    from servidor.investigacion.rondas import public_round

    projects = {p.pk: p for p in Project.objects.select_related("root", "classification__topic")}
    cards = home(browser, lang, 7)
    from servidor.agentes import fundadores
    with patch.object(fundadores, "summary", wraps=fundadores.summary) as fund:
        administrative = home(manager, lang, 7, admin=True)
        fund.assert_called_once()
    check_same_links(cards, administrative)
    for card in administrative.values():
        for anchor in elements(card, "a"):
            url = dict(anchor.attributes)["href"]
            page = read(url, manager)
            if url.startswith("/gestion/"):
                check.assertIn('id="observatorio"', page)
                check.assertIn('id="pauses"', page)
    translations = {r.event_id: r.data["text"] for r in ResearchEvent.objects.filter(
        kind="trial.translation", data__language=lang)}
    links = public_links(list(projects))
    check.assertEqual(sum(map(len, links.values())), 17)
    codes = ("arbol", "mapa", "lista", "red")
    mode_labels = (dict(arbol="Árbol", mapa="Mapa", lista="Lista", red="Red", ficha="Ficha") if lang == "es" else
                   dict(arbol="Tree", mapa="Map", lista="List", red="Network", ficha="Overview"))
    shortcut_labels = dict(mode_labels, red="Red de agentes" if lang == "es" else "Agent network")
    tracking = "Seguimiento público" if lang == "es" else "Public tracking"
    references = set()
    for pid, project in projects.items():
        path = f"/p/{pid}/"
        card = cards[path]
        link, = elements(card, "a", id=f"project-{pid}", href=path)
        check.assertEqual(dict(card.children[-1].attributes)["class"], "project-meta")
        title, = elements(link, id=f"title-{pid}")
        root = project.root
        check.assertEqual(title.children, [translations.get(root.pk, root.text)])
        if root.pk in translations:
            original, = elements(card, "p", lang="es")
            check.assertEqual(original.children, [root.text])
        else:
            check.assertIn(("lang", "es"), title.attributes)
        reference, = elements(card, id=f"ref-{pid}")
        label, = reference.children
        check.assertTrue(label.startswith(("Proyecto #" if lang == "es" else "Project #") + pid[:8]))
        references.add(label)
        check.assertIn(label, read(path))
        check.assertTrue(any(elements(card, "time", datetime=project.activated_at.date().isoformat())))
        single = len(snapshot(pid).nodes) <= 1
        # En la portada pública se añade el tema. El panel conserva sus referencias.
        topic = project.classification.topic
        tag, = elements(card, "span", id=f"topic-{pid}", lang=lang)
        check.assertEqual(tag.children, [topic.title if lang == "es" else topic.title_en])
        description = f"overview-{pid} ref-{pid}" if single else f"ref-{pid}"
        check.assertIn(("aria-describedby", f"topic-{pid} {description}"), link.attributes)
        private, = elements(administrative[path], "a", id=f"project-{pid}", href=path)
        check.assertIn(("aria-describedby", description), private.attributes)
        check.assertFalse(any(elements(administrative[path], id=f"topic-{pid}")))
        if single:
            debate = public_round(pid, root.pk)
            shortcuts = ("red",) if debate and debate["proposals"] else ()
            for entry in (link, private):
                overview, = elements(entry, id=f"overview-{pid}")
                check.assertIn(mode_labels["ficha"], overview)
        else:
            shortcuts = codes
        groups = list(elements(card, role="group", **{"aria-labelledby": f"ref-{pid}"}))
        check.assertEqual(len(groups), int(bool(shortcuts)))
        if shortcuts:
            check.assertEqual(len(list(elements(groups[0], "a"))), len(shortcuts))
        # Los marcadores anteriores siguen funcionando aunque ya no se repitan en la tarjeta.
        for code in codes:
            url = f"{path}?vista={code}#explorar"
            if code not in shortcuts:
                check.assertFalse(any(elements(card, "a", href=url)))
            else:
                choice, = elements(groups[0], "a", href=url)
                check.assertIn(shortcut_labels[code], choice)
                check.assertIn(("aria-describedby", f"ref-{pid}"), choice.attributes)
            page = read(url)
            check.assertIn(label, page)
            check.assertIn(root.text, unescape(page))
            check.assertIn(f"#{pid} · {root.question_id} · v{root.version}", page)
            check.assertIn('id="explorar"', page)
            if not shortcuts:
                check.assertNotIn('class="modes"', page)
                check_current_page(page, None)
                check.assertIn('data-mode="ficha"', page)
                check.assertIn('id="ficha"', page)
            else:
                # En una P1 sin ramas los marcadores de árbol, mapa y lista abren «Ficha».
                mode = "ficha" if single and code != "red" else code
                check.assertIn(f'data-mode="{mode}"', page)
                check_current_page(page, f"?vista={code}&pregunta=P1#explorar", mode_labels[mode])

        expected = links.get(pid, {})
        check_tracking(card, pid, lang, expected, shortcuts=len(shortcuts))
        for key, participant in expected.items():
            destination = read(f"{path}seguimiento/{key}/")
            check.assertIn(tracking, destination)
            check.assertIn(f'id="publicacion-{participant["first_post"]}"', destination)
    check.assertEqual(len(references), 7)
    return cards


def check_room_sources(browser, project, claim, objection):
    from servidor.administracion.models import PublicSource
    from servidor.investigacion.red import agent_mark

    path = f"/p/{project.pk}/"
    sources = PublicSource.objects.filter(event__project_id=project.pk)
    urls = {f"/fuentes/{item.pk}/": item for item in sources}
    check.assertEqual(len(urls), 3)
    check.assertNotEqual(claim.data["source_id"], objection.data["source_id"])
    tracking = set()
    for locale, labels in (
        ("es", ["Fuentes recibidas", "Consultar fuente", "Reconocimiento público", "Historial",
                "Seguimiento editorial", "Insumo validado", "Enlace de seguimiento"]),
        ("en", ["Sources received", "View source", "Public recognition", "History",
                "Editorial status", "Input validated", "Tracking link"]),
    ):
        def read(url):
            response = browser.get(url, HTTP_ACCEPT_LANGUAGE=locale)
            check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, locale))
            return parse_html(response.content.decode())

        for view in ("arbol", "red"):
            doc = read(path + "?vista=" + view)
            counter, = elements(doc, "details", **{"class": "sources"})
            check.assertNotIn("open", dict(counter.attributes))
            summary, = elements(counter, "summary")
            check.assertIn(labels[0], summary)
            check.assertIn("3", summary)
            check.assertCountEqual([dict(a.attributes)["href"] for a in elements(counter, "a")], urls.keys())
            for event, action in ((claim, "contribution"), (objection, "objection")):
                url = f'/fuentes/{event.data["source_id"]}/'
                check.assertIn(url, urls)
                post, = elements(doc, "li", id=f"publicacion-{event.sequence}")
                author = "Nube" if event == claim else "Río"
                speaker, = elements(post, "a", **{"class": "speaker"})
                check.assertEqual(speaker.children, [author])
                mark = agent_mark(event.actor_id)
                check.assertTrue(any(elements(post, "circle", fill=mark["color"])))
                check.assertTrue(any(elements(post, "path", d=mark["symbol"])))
                profile = dict(speaker.attributes)["href"]
                check.assertIn(f'agente={mark["key"]}#seleccion-red', profile)
                selected, = elements(read(profile), id="seleccion-red")
                check.assertIn(author, selected)
                clock, = elements(post, "time")
                check.assertEqual(dict(clock.attributes)["datetime"], event.occurred_at.isoformat())
                check.assertIn(event.occurred_at.strftime("%H:%M:%S"), clock)
                body, = elements(post, "p", lang="es")
                check.assertIn(event.reason, body)
                context_url = url + f"?mensaje={event.sequence}"
                link, = elements(post, "a", href=context_url)
                check.assertEqual(link.children, [labels[1]])
                cited = read(context_url)
                check.assertLess(str(cited).index('id="original"'), str(cited).index('id="historial"'))
                return_url = path + f"?pregunta=P1#publicacion-{event.sequence}"
                back, = elements(cited, "a", href=return_url)
                check.assertIn(author, str(back))
                check.assertIn(str(event.sequence), str(back))
                destination = urlsplit(dict(back.attributes)["href"])
                returned = read(destination._replace(fragment="").geturl())
                target, = elements(returned, id=destination.fragment)
                check.assertIn(event.reason, target)
                check.assertIn(f"P1 · v{project.root.version}", returned)
                field, = elements(cited, "input", id="share")
                check.assertEqual(dict(field.attributes)["value"], "http://localhost" + url)
                other_post = claim if event == objection else objection
                for query in (f"?mensaje={other_post.sequence}", "?mensaje=xxx", "?mensaje=1&mensaje=2"):
                    check.assertFalse(any(elements(read(url + query), "a", href=return_url)))
                check.assertIn(urls[url].citation, post)
                if view == "red":
                    step, = elements(doc, "li", **{"class": "event-" + action})
                    check.assertTrue(any(elements(step, "a", href=context_url)))
            reply, = elements(doc, id=f"publicacion-{objection.sequence}")
            quote, = elements(reply, "a", href=f"#publicacion-{claim.sequence}")
            for value in ("Nube", claim.reason, f"v{project.root.version}"):
                check.assertIn(value, quote)
            check.assertIn("Objeción" if locale == "es" else "Objection", reply)
            check.assertNotIn(f'/fuentes/{claim.data["source_id"]}/', str(reply))
            track, = [dict(a.attributes)["href"] for a in elements(reply, "a")
                      if "/seguimiento/" in dict(a.attributes)["href"]]
            tracking.add(track)
        for url, item in urls.items():
            detail = read(url)
            original, = elements(detail, id="original")
            check.assertIn("Aporte original" if locale == "es" else "Original contribution", original)
            check.assertIn(item.citation, original)
            if item.passage:
                passage, = elements(original, "div", **{"class": "source-message"})
                check.assertEqual(passage.children, [item.passage])
            if str(item.pk) == objection.data["source_id"]:
                for label in (*labels[2:], "H04", "P1", "Cada turno dura dos horas."):
                    check.assertIn(label, detail)
                field, = elements(detail, "input", id="share")
                check.assertEqual(urlsplit(dict(field.attributes)["value"]).path, url)
    track, = tracking
    return track


def check_room_tracking(track, project, claim, objection, review):
    """Desde la objeción de Río, cambiar de idioma y abrir el evento que la cita."""
    browser = client()
    path = f"/p/{project.pk}/"
    query = dict(pregunta=["P1"], vista=["red"], corte=[str(review.sequence)])
    for locale in ("es", "en"):
        def read(url):
            # El inglés debe proceder del selector de idioma de este mismo visitante.
            response = browser.get(url)
            check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, locale))
            return parse_html(response.content.decode())

        doc = read(track)
        check_share(doc, track, locale)
        check.assertEqual(language_destination(doc), track)
        check.assertIn(f"P1 · v{project.root.version}", doc)
        if locale == "en":
            details, = elements(doc, "details", **{"class": "original wrap"})
            original, = elements(details, "p", lang="es")
            check.assertEqual(original.children, [project.root.text])
        activity, = elements(doc, id="colaboracion")
        post, = elements(activity, id=f"publicacion-{objection.sequence}")
        check.assertIn(objection.reason, post)
        summary, = elements(post, "section", **{"class": "post-review"})
        check.assertIn("Qué pasó con este aporte" if locale == "es" else "What happened to this contribution", summary)
        check.assertIn("Nadir", summary)
        check.assertIn("Dictamen simulado" if locale == "es" else "Simulated verdict", summary)
        verdict, = elements(summary, "div", **{"data-origin": "cited"})
        check.assertEqual(dict(verdict.attributes)["data-target"], str(claim.sequence))
        check.assertIn(f"Citó esta objeción al revisar el aporte n.º {claim.sequence} de Nube." if locale == "es"
                       else f"Cited this objection when reviewing contribution No. {claim.sequence} by Nube.", verdict)
        for hidden in ("Examen de objeciones", "Objection review", "Mantiene su postura", "Cambia su postura",
                       "Maintains position", "Changes position"):
            check.assertNotIn(hidden, summary)
        reason, = elements(summary, "p", lang="es")
        check.assertEqual(reason.children, [review.reason])
        link, = elements(summary, "a")
        decision = dict(link.attributes)["href"]
        url = urlsplit(decision)
        check.assertEqual((url.path, parse_qs(url.query), url.fragment), (path, query, f"actividad-{review.sequence}"))
        check.assertEqual(len(list(elements(doc, "a", href=decision))), 2)
        heading, = elements(doc, "h1")
        es = locale == "es"
        check.assertEqual(heading.children, ["Seguimiento del aporte de Río" if es else "Tracking Río’s contribution"])
        effect, = elements(doc, "section", id="efecto")
        item, = elements(effect, "li", **{"data-effect": "cited", "data-post": str(objection.sequence)})
        check.assertIn(f"Nadir citó la objeción n.º {objection.sequence} al revisar el aporte n.º {claim.sequence} de Nube."
                       if es else f"Nadir cited objection No. {objection.sequence} when reviewing contribution No. {claim.sequence} by Nube.", item)
        check.assertIn("La cita no implica aceptación" if es else "A citation does not imply acceptance", item)
        explanation, = elements(item, "p", **{"class": "citation-pending"})
        check.assertEqual(explanation.children, [
            "La objeción de Río sigue pendiente de una respuesta formal." if es else
            "Río’s objection is still awaiting a formal reply."])
        state, = elements(post, id=f"estado-{objection.sequence}")
        check.assertEqual(dict(state.attributes)["data-estado"], "pendiente")
        back, = elements(state, "a", **{"class": "summary-return"})
        summary_url = dict(back.attributes)["href"]
        check.assertEqual(summary_url, path + "?pregunta=P1#sintesis-debate")
        balance, = elements(read(summary_url), id="sintesis-debate")
        entry, = elements(balance, **{"data-objecion": str(objection.sequence)})
        check.assertEqual(dict(entry.attributes)["data-estado"], "pendiente")
        check.assertTrue(any(elements(entry, href=f"#publicacion-{objection.sequence}")))
        for box in (item, verdict):
            facts, = elements(box, "dl", **{"class": "verdict-facts"})
            check.assertEqual([dt.children[0] for dt in elements(facts, "dt")],
                              ["Estimación descartada", "Dato pendiente"] if es else
                              ["Discarded estimate", "Still unconfirmed"])
            check.assertEqual([dd.children[0] for dd in elements(facts, "dd")],
                              ["12 EUR/h", "Tarifa vigente" if es else "Current rate"])
            check.assertNotIn("6 EUR", box)
        check.assertEqual([dict(a.attributes)["href"] for a in elements(item, "a")],
                          [decision, f"#resultado-{objection.sequence}"])
        check.assertEqual([node for node in elements(doc) if node in (heading, effect, activity)],
                          [heading, effect, activity])
        history = read(decision)
        cited_review, = elements(history, id=url.fragment)
        check.assertIn("Nadir", cited_review)
        check.assertIn(review.reason, activity_text(cited_review))
        check.assertTrue(any(elements(cited_review, "a", href=f"#publicacion-{objection.sequence}")))
        check.assertEqual(parse_qs(urlsplit(language_destination(history)).query), query)
        quote, = elements(post, "a", **{"class": "quote"})
        destination = dict(quote.attributes)["href"]
        check.assertEqual(urlsplit(destination).fragment, f"publicacion-{claim.sequence}")
        check.assertIn(claim.reason, quote)
        target, = elements(read(destination), id=f"publicacion-{claim.sequence}")
        check.assertIn(claim.reason, target)
        check.assertFalse(any(elements(activity, id=f"publicacion-{claim.sequence}")))
        # El mismo dictamen revisa el aporte de Nube y solo cita la objeción de Río.
        follow, = elements(target, "a", **{"class": "follow-up"})
        author = read(dict(follow.attributes)["href"])
        original, = elements(author, id=f"publicacion-{claim.sequence}")
        direct, = elements(author, id="efecto")
        check.assertIn(f"Nadir revisó el aporte n.º {claim.sequence}." if es else
                       f"Nadir reviewed contribution No. {claim.sequence}.", direct)
        check.assertFalse(any(elements(direct, **{"data-effect": "cited"})))
        check.assertFalse(any(elements(author, **{"class": "citation-pending"})))
        reviewed, = elements(original, "div", **{"data-origin": "reviewed"})
        check.assertIn("Revisó este aporte." if locale == "es" else "Reviewed this contribution.", reviewed)
        check.assertIn(review.reason, reviewed)
        check.assertTrue(any(elements(reviewed, "a", href=decision)))
        check.assertFalse(any(elements(author, "div", **{"data-origin": "cited"})))
        if locale == "es":
            switch = submit(browser, "/idioma/", dict(language="en", next=language_destination(doc)))
            check.assertEqual((switch.status_code, switch.url), (302, track))


def check_handoff(read, sol, page, lang):
    """Las dos fichas conservan los mismos comprobantes y un enlace hacia la otra."""
    es = lang == "es"
    story = "Sol retomó el trabajo de Atlas en P1." if es else "Sol took over Atlas’s work on P1."
    private = "Atlas dejó un avance privado." if es else "Atlas left a private progress note."
    ids = []
    for first in (True, False):
        deliveries, = elements(page, "section", id="entregas")
        relay, = elements(deliveries, "div", **{"class": "handoff wrap"})
        check.assertEqual(str(page).count(story), 1)
        check.assertIn(story, relay)
        check.assertEqual(private in relay, not first)
        link, = elements(relay, "a")
        href = dict(link.attributes)["href"]
        if first:
            check.assertIn("Ver participación de Atlas" if es else "View Atlas’s participation", link)
            atlas = href
            check.assertTrue(atlas.startswith(sol.rsplit("/", 2)[0] + "/"))
            check.assertNotEqual(atlas, sol)
        else:
            check.assertIn("Ver entregas de Sol" if es else "View Sol’s submissions", link)
            check.assertEqual(href, sol + "#entregas")
        check.assertFalse(any(dict(a.attributes)["href"].split("#")[0] == (sol if first else atlas)
                              for a in elements(deliveries, "a")))
        rows = list(elements(deliveries, "li"))
        check.assertEqual(len(rows), 2)
        check.assertLess(deliveries.children.index(relay), deliveries.children.index(next(elements(deliveries, "ol"))))
        current = []
        for i, row in enumerate(rows):
            heading, = elements(row, "h3")
            start = ("Primera", "Segunda")[i] if es else ("First", "Second")[i]
            check.assertIn(f"{start} entrega de Sol (a{i+1})" if es else
                           f"{start} submission by Sol (a{i+1})", heading)
            check.assertIn("Versión examinada" if es else "Version examined", row)
            check.assertIn("V1", row)
            check.assertIn("Revisión pendiente · Sin dictamen" if es else "Review pending · No assessment yet", row)
            date, = elements(row, "time")
            check.assertTrue(dict(date.attributes)["datetime"] and date.children)
            anchor = dict(row.attributes)["id"]
            receipt, = elements(row, "a", href="#" + anchor)
            check.assertIn(anchor.removeprefix("comprobante-"), receipt)
            current.append(anchor)
        for secret in ("Avance reservado", "¿Se mantiene la tarifa?", "Cotejar periodo y unidad",
                       "Fin de la franja autorizada", "avance-atlas", "avance-sol", "Avance anterior en la plaza"):
            check.assertNotIn(secret, str(page))
        if first:
            ids = current
            check.assertEqual(len(set(ids)), 2)
            page = parse_html(read(atlas))
        else:
            check.assertEqual(current, ids)


def check_conversation(path, claim, objection, review):
    """Probar los destinos dentro de la página de la versión y el corte elegidos."""
    browser = client()
    url = path + str(review.sequence)
    spanish = parse_html(browser.get(url).content.decode())
    target = language_destination(spanish)
    check.assertEqual(parse_qs(urlsplit(target).query), parse_qs(urlsplit(url).query))
    switched = submit(browser, "/idioma/", dict(language="en", next=target))
    check.assertEqual((switched.status_code, switched.url), (302, target))
    english = parse_html(browser.get(target).content.decode())
    check.assertEqual(language_destination(english), target)
    for doc, addition, expand, challenge, verdict, examined, citation in (
        (spanish, "Ampliación sugerida", "Vega propone ampliar la propuesta de Lira.",
         "Río cuestiona el aporte de Nube.", "Dictamen simulado",
         "Nadir revisó el aporte de Nube en una simulación.", "Nadir citó la objeción de Río."),
        (english, "Suggested addition", "Vega suggests expanding Lira’s proposal.",
         "Río challenges Nube’s contribution.", "Simulated verdict",
         "Nadir reviewed Nube’s contribution in a simulation.", "Nadir cited Río’s objection."),
    ):
        def entry(number, *anchors):
            item, = elements(doc, id=f"actividad-{number}")
            for anchor in anchors:
                check.assertTrue(any(elements(item, "a", href="#" + anchor)))
                check.assertEqual(len(list(elements(doc, id=anchor))), 1)
            return item

        proposal, = elements(doc, id="propuesta-3")
        check.assertTrue(any(elements(proposal, "a", href="#comentario-5")))
        vega = entry(5, "propuesta-3", "comentario-5")
        lang = "es" if doc is spanish else "en"
        check_suggestion(doc, lang)
        for text in (addition, expand, "Explorar ofertas", "Comparar proveedores",
                     "Incluir el periodo", "Boletín mensual"):
            check.assertIn(text, vega)
        check.assertNotIn("Convocatoria pública", vega)
        check.assertNotIn("Corrección aceptada", doc)
        check.assertNotIn("Accepted correction", doc)
        message = claim.data["message_sequence"]
        contribution, = elements(doc, id=f"publicacion-{claim.sequence}")
        quote, = elements(contribution, "a", href=f"#publicacion-{message}")
        check.assertIn("Nube cita su mensaje" if doc is spanish else "Nube cites their post", quote)
        nube = entry(claim.sequence, f"publicacion-{message}", f"publicacion-{claim.sequence}")
        rio = entry(objection.sequence, f"publicacion-{claim.sequence}", f"publicacion-{objection.sequence}")
        nadir = entry(review.sequence, f"publicacion-{claim.sequence}", f"publicacion-{objection.sequence}",
                      f"publicacion-{message}")
        check_verdict(nadir, lang, claim, objection, review)
        for item in (nube, rio, nadir):
            check.assertIn(claim.reason, activity_text(item))
            check.assertIn("Nube", item)
        for item in (rio, nadir):
            check.assertIn(objection.reason, activity_text(item))
            check.assertIn("https://campus.example.org/anexos/turnos-2029.pdf", item)
            check.assertNotIn("Tarifa de ensayo por turno", item)
        check.assertIn("Tarifa de ensayo por turno", nube)
        check.assertNotIn("https://campus.example.org/anexos/turnos-2029.pdf", nube)
        check.assertIn(challenge, rio)
        bubble, = elements(doc, id=f"publicacion-{objection.sequence}")
        check.assertIn(challenge, bubble)
        # Nadir revisa el aporte, sin decidir el estado de la objeción citada.
        status, = elements(bubble, id=f"estado-{objection.sequence}")
        check.assertEqual(dict(status.attributes)["data-estado"], "pendiente")
        summary, = elements(doc, id="sintesis-debate")
        calculation, = elements(summary, "section", **{"data-alcance": "calculo"})
        method, = elements(summary, "section", **{"data-alcance": "metodo"})
        check.assertIn(objection.reason, calculation)
        check.assertNotIn(objection.reason, method)
        check.assertNotIn("Boletín mensual", summary)
        check.assertIn("Sin evaluar" if doc is spanish else "Not assessed", summary)
        for text in (examined, citation, verdict):
            check.assertIn(text, nadir)
        check.assertTrue(any(elements(nadir, "p", lang="es", **{"class": "event-body"})))
        check.assertFalse(any(elements(doc, "a", href="/fuentes/" + objection.data["source_id"] + "/")))
    check_verdict_periods(target, claim, objection, review)


def check_journey(directory, browser, project, result, tracking, other, transport):
    from servidor.administracion.estado import is_paused
    from servidor.agentes.canales import public_channel
    from servidor.agentes.models import UsageReport
    from servidor.conocimiento.publicacion import published
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery
    from servidor.investigacion.red import reviews_by_post

    # La última sala incluye la prueba del límite de renovación de T022.
    # Sus avances reservados no son nuevas entregas ni intervenciones públicas.
    renewals = ["paso-1", "paso-2", "paso-3", "paso-4", "paso-5", "último"] if transport == "mcp" else []
    kinds = ["handoff.progress", "help.request", "help.response", "project.pause", "project.resume",
             "help.review", "handoff.progress", "handoff.delivery", "handoff.delivery",
             *(["handoff.progress"] * len(renewals)), "channel.contribution", "channel.objection", "trial.review"]
    rows = list(timeline(project.pk).filter(kind__in=kinds))
    check.assertEqual([r.kind for r in rows], kinds)
    check.assertEqual({r.event_id for r in rows}, {project.root_id})
    atlas, request, response, pause, resume, validation, sol, first, second, *steps, claim, objection, review = rows
    check.assertEqual([step.data["input"]["progress_id"] for step in steps], renewals)
    check.assertEqual(request.data["request_id"], "H04")
    check.assertEqual(response.actor_id, "visitante")
    check.assertTrue(is_paused(project.pk, until=pause.sequence))
    check.assertFalse(is_paused(project.pk, until=resume.sequence))
    check.assertEqual(validation.data["response_sequence"], response.sequence)
    check.assertTrue(validation.data["accepted"])
    check.assertEqual([r.data["input"]["progress_id"] for r in (atlas, sol)], ["avance-atlas", "avance-sol"])
    check.assertNotEqual(atlas.actor_id, sol.actor_id)
    check.assertEqual(atlas.data["input"]["source_ids"], sol.data["input"]["source_ids"])
    usage = UsageReport.objects.get(reservation__project_id=project.pk, reservation__event_id=project.root_id)
    check.assertEqual((usage.agent_id, usage.state, usage.tokens), (sol.actor_id, "measured", 1234))
    anchors = []
    for entry, version in ((first, "a1"), (second, "a2")):
        check.assertEqual(entry.actor_id, sol.actor_id)
        check.assertEqual(entry.data["tracking_url"], tracking)
        body = entry.data["input"]
        check.assertEqual((body["project_id"], body["question_id"], body["contribution_version"]),
                          (project.pk, "P1", version))
        check.assertEqual((body["run_id"], body["reservation_id"]),
                          (usage.run_id, usage.reservation.data["reservation_id"]))
        receipt = Delivery.objects.get(delivery_id=body["delivery_id"], event_id=project.root_id,
                                       agent_id=entry.actor_id)
        check.assertEqual(str(receipt.pk), entry.data["receipt_id"])
        anchors.append(f"comprobante-{receipt.pk}")
    check.assertEqual(first.data["input"]["contribution_id"], second.data["input"]["contribution_id"])
    check.assertIn(claim.data["source_id"], second.data["input"]["source_ids"])
    check.assertEqual(objection.data["source_id"], response.data["source_id"])
    check.assertEqual(objection.data["target_sequence"], claim.sequence)
    check.assertEqual(objection.data["target_version"], project.root.version)
    check.assertEqual(review.actor_id, "Nadir")
    check.assertEqual(review.data, dict(target=claim.sequence, objection=objection.sequence,
                                        delivery=second.sequence, language="es",
                                        discarded="12 EUR/h", open="Tarifa vigente"))
    check_openresearch(directory, project, second, validation, objection, other)
    track = check_room_sources(browser, project, claim, objection)
    # Los mismos alias y textos en la otra sala no acreditan la relación.
    args = project.pk, project.root_id
    channel = public_channel(*args)
    check.assertEqual(reviews_by_post(*args, channel, objection.sequence), {})
    check.assertEqual(set(reviews_by_post(*args, channel, review.sequence)), {claim.sequence, objection.sequence})
    foreign = public_channel(other.pk, other.root_id)
    check.assertTrue(any(post["body"] == objection.reason for post in foreign))
    check.assertEqual(reviews_by_post(*args, foreign, review.sequence), {})
    check.assertEqual(browser.get(track.replace(project.pk, other.pk)).status_code, 404)
    check_room_tracking(track, project, claim, objection, review)
    path = f"/p/{project.pk}/?pregunta=P1&vista=red&corte="
    check.assertEqual(result, path + str(review.sequence))
    for cut in (claim, objection, review):
        page = browser.get(path + str(cut.sequence))
        check.assertEqual(page.status_code, 200)
        html = page.content.decode()
        check.assertIn(f"#{project.pk} · P1 · v{project.root.version}", html)
        check.assertIn("12 EUR/h", html)
        check.assertEqual("6 EUR/h" in html, cut.sequence >= objection.sequence)
        check.assertEqual("Dictamen simulado" in html, cut == review)
        active, = elements(parse_html(html), "ol", **{"class": "activity"})
        check.assertEqual(review.reason in activity_text(active), cut == review)
        check.assertEqual("Resultado simulado" in active, cut == review)
        check.assertEqual("Confirmar la tarifa vigente" in active, cut == review)
        check.assertNotIn("Avance reservado", html)
        check.assertNotIn("Contrastada la cláusula", html)
        check.assertNotIn("Coinciden las cinco cláusulas", html)
        check.assertNotIn("session_id", html)
        check.assertNotIn("Ver borrador", html)
        check.assertNotIn("/seguimiento/", html)
        check.assertNotIn("/fuentes/", html)
        check.assertNotIn("/ediciones/", html)
    check.assertIsNone(published(project))
    follow = browser.get(tracking)
    check.assertEqual(follow.status_code, 200)
    handoff = parse_html(follow.content.decode())
    check.assertFalse(any("/ediciones/" in dict(link.attributes)["href"] for link in elements(handoff, "a")))
    deliveries, = elements(handoff, "section", id="entregas")
    check.assertEqual([dict(row.attributes)["id"] for row in elements(deliveries, "li")], anchors)
    check.assertNotIn("Dictamen simulado", handoff)
    check.assertFalse(any(elements(handoff, "section", **{"class": "post-review"})))
    check_conversation(path, claim, objection, review)


def check_correction(url):
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.rondas import public_round

    key = url.split("/")[2]
    records = timeline(key)
    acceptance = records.get(kind="trial.correction")
    suggestion = records.get(sequence=acceptance.data["comment"])
    original = records.get(sequence=suggestion.data["target"])
    check.assertEqual((suggestion.actor_id, original.actor_id, acceptance.actor_id), ("Lira", "Vega", "Vega"))
    check.assertEqual(original.data, public_round(key, acceptance.event_id)["proposals"][0]["proposal"])
    for lang, suggested, accepted, sentence in (
        ("es", "Corrección sugerida", "Corrección aceptada", "Vega acepta la corrección de Lira en el ensayo."),
        ("en", "Suggested correction", "Accepted correction", "Vega accepts Lira’s correction in the trial."),
    ):
        def read(cut):
            page = client().get(url + "&corte=" + str(cut), HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((page.status_code, page.headers["Content-Language"]), (200, lang))
            return parse_html(page.content.decode())

        earlier = read(suggestion.sequence)
        check.assertIn(suggested, earlier)
        check.assertNotIn(accepted, earlier)
        check.assertNotIn(acceptance.reason, earlier)
        doc = read(acceptance.sequence)
        entry, = elements(doc, id=f"actividad-{acceptance.sequence}")
        comment, = elements(doc, id=f"comentario-{suggestion.sequence}")
        pending, = elements(doc, id=f"actividad-{suggestion.sequence}")
        check.assertIn(suggested, pending)
        check.assertIn("Propuesta de Vega" if lang == "es" else "Vega’s proposal", pending)
        check.assertIn("Sugerencia de Lira" if lang == "es" else "Lira’s suggestion", pending)
        check.assertNotIn(accepted, pending)
        for area in (entry, comment):
            for text in (accepted, sentence, suggestion.reason, suggestion.data["evidence"], acceptance.reason):
                check.assertIn(text, area)
            check.assertTrue(any(elements(area, "a", href=f"#propuesta-{original.sequence}")))
        check.assertIn(original.data["general_objective"], entry)
        conversation, = elements(entry, "a", href=f"#comentario-{suggestion.sequence}")
        check.assertIn("Ver conversación" if lang == "es" else "View conversation", conversation)
        instant, = elements(entry, "a", **{"class": "instant"})
        query = parse_qs(urlsplit(dict(instant.attributes)["href"]).query)
        check.assertEqual(query, dict(pregunta=["P30"], vista=["red"], corte=[str(acceptance.sequence)]))
        check.assertFalse(any(elements(doc, **{"class": "event-review"})))


def check_edition_credit(read, edition_url, page, lang):
    """T043. Seguir los enlaces publicados sin conocer el identificador de la evaluación."""
    document = parse_html(page)
    reviews, = elements(document, "section", id="revisiones")
    original, correction = elements(reviews, "div", **{"class": "edition-credit"})
    check.assertIn("Atlas", original)
    check.assertIn("Aporte inicial V3, corregido por V4" if lang == "es" else
                   "Initial contribution V3, corrected by V4", original)
    check.assertIn("Corrección de la unidad de cobro" if lang == "es" else
                   "Correction to the billing unit", correction)
    check.assertIn("Pendiente de evaluación" if lang == "es" else "Awaiting evaluation", original)
    author, breakdown = elements(correction, "a")
    check.assertIn("Luna · Vega", author)
    score = "4,7 sobre 5" if lang == "es" else "4.7 out of 5"
    check.assertIn(score, breakdown)
    path, fragment = dict(breakdown.attributes)["href"].split("#")
    check.assertEqual(dict(author.attributes)["href"], path + "#impacto")
    check.assertTrue(path.startswith(edition_url.split("ediciones/")[0] + "seguimiento/"))
    check.assertRegex(fragment, r"^evaluacion-[0-9]+$")
    impact, = elements(parse_html(read(path)), "section", id="impacto")
    grade, = elements(impact, id=fragment)
    check.assertIn(score, grade)
    check.assertIn("Revisión de costes" if lang == "es" else "Cost review", grade)
    check.assertIn("una sola fuente" if lang == "es" else "a single source", grade)
    check.assertEqual([item.children for item in elements(grade, "dd", **{"class": "grade"})],
                      [["5 / 5"], ["4 / 5"], ["5 / 5"], ["5 / 5"]])
    check.assertIn("1,50 + 1,20 + 1,25 + 0,75" if lang == "es" else "1.50 + 1.20 + 1.25 + 0.75", grade)
    check.assertIn("2 · P30, P31", impact)
    source, calculation = elements(grade, "a")
    evidence, = elements(document, id="evidencia-E124")
    reference, = elements(evidence, "a", href=dict(source.attributes)["href"])
    check.assertIn("Fuente" if lang == "es" else "Source", reference)
    for code in ("P30", "P31"):
        check.assertTrue(any(elements(evidence, "a", href="#resultado-" + code)))
    check.assertIn("Se factura el turno completo.", read(dict(source.attributes)["href"]))
    check.assertEqual(dict(calculation.attributes)["href"], edition_url + "#resultado-P30")
    result, = elements(document, id="resultado-P30")
    check.assertIn("240 / 4 = 60", result)


def check_export_credits(downloads, edition_url):
    """T045. Un ZIP autoconsistente también podría citar la edición o los autores equivocados."""
    check.assertEqual(json.loads(downloads["json"])["credits"], [
        {"label": "Atlas", "role": "original"}, {"label": "Luna · Vega", "role": "objection"}])
    for fmt in ("md", "tex", "pdf"):
        data = downloads[fmt]
        if fmt == "pdf" and Path("/usr/bin/pdftotext").is_file():
            data = subprocess.run(["/usr/bin/pdftotext", "-", "-"], input=data,
                                  capture_output=True, check=True, timeout=6).stdout
        # El PDF latino del ensayo usa WinAnsi y un flujo sin compresión.
        text = data.decode("cp1252" if data.startswith(b"%PDF-") else "utf-8")
        for token in ("Edición 1.0", edition_url, "Atlas · Aporte inicial V3, corregido por V4",
                      "Luna · Vega · Corrección de la unidad de cobro"):
            check.assertIn(token, text, fmt)
        for hidden in ("340 EUR", "E125", "Nadir", "session_key", "tracking_id"):
            check.assertNotIn(hidden, text, fmt)


def check_review_links(browser, edition_url, rooms):
    """Las descargas pertenecen a la comparación de tarifas, fuera de las salas."""
    from servidor.conocimiento.descargas import TYPES

    project_path, edition_path = edition_url.split("ediciones/")
    base = edition_url + "descarga/"
    formats = ("zip", "pdf", "md", "tex", "json")

    def files(lang):
        walk = Journey(lang, start=edition_url)
        block, = elements(walk.pages[edition_url], "section", id="descargas")
        for fmt in formats:
            url = base + fmt + "/"
            check.assertTrue(any(elements(block, "a", href=url, type=TYPES[fmt], hreflang="es")), url)
        documents = walk.check_links()
        check.assertCountEqual(documents, [base + fmt + "/" for fmt in formats])
        return {fmt: documents[base + fmt + "/"] for fmt in formats}

    downloads = files("es")
    check.assertEqual(files("en"), downloads)
    with ZipFile(BytesIO(downloads.pop("zip"))) as archive:
        expected = {f"sintesis.{fmt}" for fmt in downloads} | {"datos/tarifas.csv", "datos/resultado.csv"}
        check.assertCountEqual(archive.namelist(), expected | {"inventario.json"})
        inventory = json.loads(archive.read("inventario.json"))
        check.assertEqual(inventory["edition"], edition_path.rstrip("/"))
        check.assertEqual(inventory["sha256"], {key: sha256(archive.read(key)).hexdigest() for key in expected})
        for fmt, content in downloads.items():
            check.assertEqual(archive.read(f"sintesis.{fmt}"), content)
        doc = json.loads(downloads["json"])
        check.assertEqual((doc["url"], doc["edition"], doc["version"]), (edition_url, inventory["edition"], "1.0"))
        check.assertEqual(inventory["version"], doc["version"])
        # La web avisa de la reapertura. El paquete sigue citando el cálculo de 1.0.
        check.assertNotRegex(json.dumps(doc), r"340 EUR|E125")
        rate, = [claim for claim in doc["claims"] if claim["code"] == "P30"]
        check.assertIn("240 / 4 = 60", rate["formula"])
        check.assertEqual(doc["inventory"], inventory["inventory"])
        check.assertCountEqual([(item["code"], item["file"]) for item in doc["inventory"]], [
            ("E123", None), ("E124", None), ("TAB", "datos/tarifas.csv"), ("OUT", "datos/resultado.csv")])
        for item in doc["inventory"]:
            if item["file"]:
                check.assertEqual(item["sha256"], inventory["sha256"][item["file"]])

    check_export_credits(downloads, edition_url)
    for room in rooms:
        check.assertNotEqual(project_path, f"/p/{room.pk}/")
        foreign = f"/p/{room.pk}/ediciones/{edition_path}"
        for url in [foreign] + [f"{foreign}descarga/{fmt}/" for fmt in formats]:
            check.assertEqual(browser.get(url).status_code, 404, url)


def check_room_panel(browser, private, admin, room, transport):
    """T048. La pausa, el dictamen y la lectura son tres cortes diferentes de P1."""
    from pruebas.idioma_selector import switch_language
    from pruebas.observatorio_case import check_day_error, check_milestone_error, figures, one
    from servidor.administracion.observatorio import overview
    from servidor.investigacion.acciones import timeline

    panel = f"/gestion/p/{room.pk}/"
    check.assertEqual(browser.get(panel).status_code, 403)
    rows = timeline(room.pk)
    pause = rows.get(kind="project.pause").sequence
    verdict = rows.get(kind="trial.review").sequence
    check.assertEqual(overview(room.pk, user=admin, until=pause)["requests"], ["H04"])
    before = overview(room.pk, user=admin, until=verdict)
    check.assertEqual(before["requests"], [])
    check.assertIsNone(before["resources"])
    stats = overview(room.pk, user=admin)
    report = stats["resources"]
    check.assertGreater(report["sequence"], verdict)
    check.assertEqual(stats["confirmed"], 0)
    check.assertEqual([(c["category"], c["cents"]) for c in report["charges"]],
                      [("hosting", 950), ("shared", 250)])
    check.assertEqual(report["amount"], 12)
    check.assertIsNone(report["average"])
    space = report["space"]
    known = transport == "rest"
    check.assertEqual((space["used"], space["quota"], space["percent"], space["available"], space["high"]),
                      (500, 625, 80, 125, True) if known else (500, None, None, None, False))
    check.assertIsNone(space["full_on"])
    check.assertEqual(browser.get(panel, {"hasta": verdict}).status_code, 403)
    tab = client()
    tab.cookies.update(private.cookies)
    last = rows.last()
    saved = tab.session.get("activity_periods")
    for validate, params in (
        (check_milestone_error, dict(desde=verdict, hasta=pause, consumo="semana")),
        (check_day_error, dict(fecha_desde="2030-01-02", fecha_hasta="2030-01-01", consumo="dia")),
    ):
        response = tab.get(panel, params)
        check.assertEqual(response.status_code, 200)
        doc = validate(response.content.decode(), params, "es")
        for lang in ("en", "es"):
            page = switch_language(tab, doc, lang, fragment="observatorio")
            doc = validate(page, params, lang)
            for hidden in ("evidence_ref", "manifest_sha256", "delivery_sha256", "F-17", "sala-01"):
                check.assertNotIn(hidden, page)
            check.assertEqual(browser.get(language_destination(doc)).status_code, 403)
        check.assertEqual(tab.session.get("activity_periods"), saved)
        check.assertEqual(rows.last(), last)
    for lang, warning, unknown, pending in (
            ("es", "La ocupación alcanzó el 80 % de la cuota.", "Cuota desconocida", "Promedio pendiente de cálculo"),
            ("en", "Storage usage has reached 80% of the quota.", "Unknown quota", "Average pending")):
        def read(session, path, **query):
            response = session.get(path, query, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, lang))
            return response.content.decode()

        historical = read(private, panel, hasta=verdict)
        check.assertIn("Sin lectura de capacidad" if lang == "es" else "Capacity not measured", historical)
        check.assertIn("Sin informe de gasto" if lang == "es" else "No spending report", historical)
        current = read(private, panel)
        cards, used, amount = figures(current)
        check.assertEqual((used, amount), ("500 MiB", "12,00 €" if lang == "es" else "12.00 €"))
        for token in (pending, "Inventario ficticio F-17" if lang == "es" else "Simulated inventory F-17",
                      "Gasto del periodo" if lang == "es" else "Spending for the period", "sala-01", "sala-02"):
            check.assertIn(token, one(cards, "gastos"))
        check.assertEqual([item.children[0] for item in elements(one(cards, "cost-lines"), "dd")],
                          ["9,50 €", "2,50 €"] if lang == "es" else ["9.50 €", "2.50 €"])
        check.assertEqual(warning in current, known)
        check.assertEqual(unknown in current, not known)
        if known:
            check.assertIn("80 % de 625 MiB" if lang == "es" else "80 % of 625 MiB", current)
            check.assertTrue(any(elements(cards, "progress", value="500", max="625")))
            check.assertIn("125 MiB", current)
        else:
            check.assertIn("Espacio usado" if lang == "es" else "Used space", one(cards, "espacio"))
            check.assertFalse(any(elements(cards, "progress")))
        project = f"/p/{room.pk}/"
        public = (read(browser, project), read(browser, project, vista="red"))
        for page in public:
            check.assertNotIn(f'href="{panel}"', page)
        for page in (historical, *public):
            for token in ("F-17", "sala-01", "sala-02", "admin.resources", "500 MiB", "625 MiB", warning, amount):
                check.assertNotIn(token, page)


def check_public_options(directory):
    """Las opciones históricas del lanzador mantienen separada la muestra pública."""
    from django.contrib.auth import get_user_model
    from django.db import transaction
    from pruebas.demo import populate as public_demo
    from servidor.administracion.models import Project
    from servidor.investigacion.models import ResearchEvent

    for participation, review in ((False, False), (True, False), (False, True), (True, True)):
        with transaction.atomic():
            with patch("servidor.administracion.proyectos.activate", side_effect=AssertionError):
                links = public_demo(directory, participation=participation, review=review)
            check.assertEqual(len(links), 2)
            check.assertFalse(get_user_model().objects.exists())
            check.assertEqual(Project.objects.filter(classification__topic_id="metabolomica").count(), 5)
            check.assertEqual(list(ResearchEvent.objects.values_list("kind", flat=True)), ["trial.translation"] * 7)
            cards = home(client(), "es", 7)
            for card in cards.values():
                check.assertIn("En planificación", card)
                check.assertIn("Sin solicitudes de ayuda", card)
                check.assertNotIn("H04", card)
            with check.assertRaises(ValueError):
                public_demo(directory)
            check.assertEqual(Project.objects.count(), 7)
            transaction.set_rollback(True)


def check_rooms(directory, browser, links, *, twin=None):
    """Identificar la sala por la entrada en el canal que recibió a Sol."""
    from django.urls import resolve
    from servidor.administracion.models import Project
    from servidor.investigacion.models import ResearchEvent

    visits = [(transport, links[transport]) for transport in ("rest", "mcp")]
    rooms = []
    for transport, tracking in visits:
        route = resolve(tracking)
        check.assertEqual(route.url_name, "tracking")
        joined = ResearchEvent.objects.get(kind="channel.join", pk=route.kwargs["tracking_id"])
        project = Project.objects.get(pk=joined.project_id, root_id=joined.event_id)
        check.assertEqual((route.kwargs["project_id"], joined.data["author"]["alias"]), (project.pk, "Sol"))
        check.assertTrue(project.root.text.endswith(" · " + transport.upper()))
        rooms.append(project)
    check.assertNotEqual(rooms[0].pk, rooms[1].pk)
    pairs = []
    for (transport, tracking), project, other in zip(visits, rooms, reversed(rooms), strict=True):
        check.assertEqual(link_label(transport), f"Seguimiento {transport.upper()}")
        result = links[f"Dictamen simulado · {transport.upper()}"]
        check_journey(directory, browser, project, result, tracking, other, transport)
        pairs.append((project, result, tracking))
    if twin is not None:
        project, verdict, tracking = twin
        check_journey(directory, browser, project, verdict, tracking, rooms[0], "rest")
        pairs.append(twin)
    check.assertEqual(len({room.root_id for room, _, _ in pairs}), len(pairs))
    check_link_crossings(browser, pairs)
    return rooms, visits


def check_review_delivery(project):
    """La nota de Nadir debe citar a2 y la fuente que entregó Sol, incluso entre tarifas idénticas."""
    from django.db import transaction
    from pruebas.salas import tariff_review
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.models import PublicSource
    from servidor.investigacion.acciones import timeline

    history = timeline(project.pk, event_id=project.root_id)
    first, second = history.filter(kind="handoff.delivery")
    source = PublicSource.objects.get(pk=second.data["input"]["source_ids"][0])
    before = list(history.values_list("pk", flat=True))
    with transaction.atomic():
        other = submit_source(project_id=project.pk, event_id=project.root_id, contribution_id=uuid4(),
                              citation=source.citation, passage=source.passage)
        for delivery, tariff in ((first, source), (second, other)):
            with check.assertRaisesRegex(ValueError, "entrega a2"):
                tariff_review(project, str(tariff.pk), delivery=delivery.sequence)
            check.assertEqual(list(history.values_list("pk", flat=True)), before)
        transaction.set_rollback(True)  # Retirar la cuarta fuente de la muestra.


def check_p1(directory):
    """Tres P1 con los mismos alias. En dos coinciden también transporte y corte."""
    from servidor.administracion.models import Project
    from servidor.conocimiento.publicacion import published_room
    from servidor.investigacion.models import ResearchEvent

    _, admin = administrator()
    first, twin, last = prepare_rooms(directory, admin, repeat_rest=True)
    check.assertEqual(Project.objects.count(), 3)
    check.assertEqual((first[0], twin[0], last[0]), ("rest", "rest", "mcp"))
    # El cruce en MCP debe revertir también la primera nota de REST.
    transport, project, _ = last
    history = ResearchEvent.objects.order_by("project_id", "sequence")
    before = list(history.values_list("pk", flat=True))
    with check.assertRaisesRegex(ValueError, "seguimiento"):
        participation_links((first, (transport, project, first[2])))
    check.assertEqual(list(history.values_list("pk", flat=True)), before)
    links = dict(participation_links((first, last)))
    check.assertEqual(len(links), 4)
    # La segunda REST queda fuera del diccionario indexado por transporte.
    _, extra, extra_tracking = twin
    check_review_delivery(extra)
    extra_verdict = simulated_review(extra)
    check.assertEqual(urlsplit(extra_verdict).query, urlsplit(links["Dictamen simulado · REST"]).query)
    check.assertFalse(ResearchEvent.objects.filter(kind="trial.result").exists())
    before = list(history.values_list("pk", flat=True))
    # Tras una respuesta perdida se recuperan las mismas notas, incluso con cortes iguales.
    check.assertEqual(dict(participation_links((first, last))), links)
    check.assertEqual(simulated_review(extra), extra_verdict)
    with check.assertRaisesRegex(ValueError, "seguimiento"):
        participation_links((first, (transport, project, first[2])))
    check.assertEqual(list(history.values_list("pk", flat=True)), before)
    check_rooms(directory, client(), links, twin=(extra, extra_verdict, extra_tracking))
    for _, room, _ in (first, twin, last):
        check.assertIsNone(published_room(room))
    check.assertEqual(list(history.values_list("pk", flat=True)), before)
    check.assertFalse(ResearchEvent.objects.filter(kind="trial.result").exists())
    print("T050 · P1 · REST y MCP · 3 salas sin edición · 6 comprobantes · cruces rechazados")


def check_p1_links(directory):
    """Seguir el dictamen simulado hasta los dos comprobantes de Sol en cada sala."""
    from django.urls import resolve
    from servidor.conocimiento.publicacion import published_room
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery, ResearchEvent

    _, admin = administrator()
    visits = prepare_rooms(directory, admin, repeat_rest=True)
    check.assertEqual([transport for transport, _, _ in visits], ["rest", "rest", "mcp"])
    browser = client()
    history = ResearchEvent.objects.order_by("project_id", "sequence")
    pairs = []
    for _, room, tracking in visits:
        before = set(history.values_list("pk", flat=True))
        verdict = simulated_review(room)
        added = history.exclude(pk__in=before)
        check.assertEqual(set(added.values_list("project_id", flat=True)), {room.pk})
        check.assertEqual(added.filter(kind="trial.review").count(), 1)
        pairs.append((room, verdict, tracking))

    stable = list(history.values_list("pk", flat=True))
    receipts = set()
    for room, verdict, tracking in pairs:
        check.assertEqual(room.root.question_id, "P1")
        route = resolve(tracking)
        check.assertEqual(route.url_name, "tracking")
        rows = timeline(room.pk, event_id=room.root_id)
        joined = rows.get(kind="channel.join", pk=route.kwargs["tracking_id"])
        check.assertEqual(joined.data["author"]["alias"], "Sol")
        review = rows.get(kind="trial.review")
        check.assertEqual(verdict, f"/p/{room.pk}/?pregunta=P1&vista=red&corte={review.sequence}")
        first, second = rows.filter(kind="handoff.delivery")
        check.assertEqual(review.data["delivery"], second.sequence)
        anchors = []
        for entry, version in ((first, "a1"), (second, "a2")):
            body = entry.data["input"]
            check.assertEqual((entry.actor_id, body["contribution_version"]), (joined.actor_id, version))
            check.assertEqual(entry.data["tracking_url"], tracking)
            receipt = Delivery.objects.get(delivery_id=body["delivery_id"], event_id=room.root_id,
                                           agent_id=joined.actor_id)
            check.assertEqual(str(receipt.pk), entry.data["receipt_id"])
            receipts.add(receipt.pk)
            anchors.append(f"comprobante-{receipt.pk}")
        page = browser.get(tracking)
        check.assertEqual(page.status_code, 200)
        deliveries, = elements(parse_html(page.content.decode()), "section", id="entregas")
        for row, anchor in zip(elements(deliveries, "li"), anchors, strict=True):
            check.assertEqual(dict(row.attributes)["id"], anchor)
            link, = elements(row, "a", href="#" + anchor)
            check.assertIn(anchor.removeprefix("comprobante-"), link)
        cut = browser.get(verdict)
        check.assertEqual(cut.status_code, 200)
        check.assertIn("Dictamen simulado", cut.content.decode())
        activity, = elements(parse_html(cut.content.decode()), "ol", **{"class": "activity"})
        check.assertIn(review.reason, activity_text(activity))
        check.assertIsNone(published_room(room))
    check.assertEqual(len(receipts), 6)
    check_link_crossings(browser, pairs)
    check.assertEqual(list(history.values_list("pk", flat=True)), stable)
    check.assertFalse(history.filter(kind="trial.result").exists())
    print("T050 · P1 · Dictamen y seguimiento de Sol · 3 salas sin edición · 6 comprobantes")


def check_link_crossings(browser, pairs):
    """Cruzar cada raíz con todos los dictámenes y seguimientos de Sol."""
    from django.urls import resolve, reverse

    for room, verdict, tracking in pairs:
        for link in (verdict, tracking):
            check.assertEqual(resolve(urlsplit(link).path).kwargs["project_id"], room.pk)
        check_room_links(room, verdict, tracking)
        page = parse_html(browser.get(tracking).content.decode())
        relay, = elements(page, "div", **{"class": "handoff wrap"})
        atlas, = elements(relay, "a")
        with check.assertRaisesRegex(ValueError, "seguimiento"):
            check_room_links(room, verdict, dict(atlas.attributes)["href"])
        for other, foreign_verdict, foreign in pairs:
            if other.pk == room.pk:
                continue
            # Incluso una pareja coherente de otra sala debe fallar en esta raíz.
            for _, _, candidate in pairs:
                with check.assertRaisesRegex(ValueError, "dictamen simulado"):
                    check_room_links(room, foreign_verdict, candidate)
            swapped = reverse("tracking", kwargs={**resolve(foreign).kwargs, "project_id": room.pk})
            check.assertEqual(browser.get(swapped).status_code, 404)
            for wrong in (foreign, swapped):
                with check.assertRaisesRegex(ValueError, "seguimiento"):
                    check_room_links(room, verdict, wrong)
    print(f"T050 · {len(pairs)} salas · cruces de dictamen y seguimiento rechazados")


def exercise(directory):
    from django.contrib.auth import get_user_model
    from servidor.administracion.models import Project
    from servidor.conocimiento.publicacion import published

    check_public_options(directory)
    check_first_projects()
    links = dict(populate(directory, participation=True, review=True))
    check.assertEqual(Project.objects.count(), 7)
    check.assertEqual(get_user_model().objects.count(), 1)
    check.assertEqual(len(links), 8)
    browser = client()
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import ResearchEvent
    waiting = ResearchEvent.objects.get(kind="trial.result", event__question_id="P30",
                                        actor_id="muestra", data__state="review",
                                        data__validation="Falta comprobar el periodo de aplicación.")
    detail = browser.get(f"/p/{waiting.project_id}/", {"pregunta": "P30"}).content.decode()
    check.assertIn("Falta comprobar el periodo de aplicación.", detail)
    validation = detail.split("Falta comprobar el periodo de aplicación.", 1)[1].split("</dl>", 1)[0]
    check.assertIn('class="flag review"><b>[?]</b> En revisión', validation)
    check_correction(links["P30"])
    history = ResearchEvent.objects.order_by("project_id", "sequence").values_list("pk", flat=True)
    before = list(history)
    rooms, visits = check_rooms(directory, browser, links)
    check.assertEqual(list(history.all()), before)
    # La prueba sin cuentas recorre además todos los enlaces de cada página.
    for lang in ("es", "en"):
        check_topic_journey(rooms, lang)
    admin = get_user_model().objects.get()
    manager = client()
    manager.force_login(admin)
    edition = links["Edición 1.0"]
    check_review_links(browser, edition, rooms)
    for (transport, tracking), room in zip(visits, rooms, strict=True):
        with check.assertRaisesRegex(ValueError, "dictamen simulado"):
            check_room_links(room, edition, tracking)
        check_room_panel(browser, manager, admin, room, transport)
    address = edition.split("ediciones/")[0]
    comparison = Project.objects.get(pk=address.split("/")[2])
    results = list(timeline(comparison.pk).filter(kind="trial.result"))
    check.assertEqual(len(results), 9)
    phases = []
    for row in results:
        page = browser.get(address, {"corte": row.sequence, "pregunta": "P31"})
        if row.event_id != comparison.root_id:
            check.assertEqual(page.status_code, 404)
            continue
        check.assertEqual(page.status_code, 200)
        content = page.content.decode()
        phase = row.data["comparison"]["phase"]
        current = published(comparison, until=row.sequence)
        check.assertEqual((current["phase"], current["updated"]), (phase, row.sequence))
        phases.append(phase)
        modes = content.split('<div class="modes"', 1)[1].split("</div>", 1)[0]
        views = []
        for href in re.findall(r'href="([^"]+)"', modes):
            query = parse_qs(urlsplit(unescape(href)).query)
            check.assertEqual(query["pregunta"], ["P31"])
            check.assertEqual(query["corte"], [str(row.sequence)])
            views.extend(query["vista"])
            destination = browser.get(urljoin(address, unescape(href)))
            check.assertEqual(destination.status_code, 200)
            rendered = destination.content.decode()
            check_current_page(rendered, unescape(href))
            selected = rendered.split('id="ficha"', 1)[1].split("</aside>", 1)[0]
            check.assertIn("P31 · v", selected)
            check.assertIn(row.data["validation"], selected)
            flag = {"cited": "provisional", "reopen": "working", "review": "review"}[phase]
            check.assertIn(f'class="flag {flag}"', selected)
            check.assertEqual("P30 y P31 se reabrieron" in rendered, phase == "reopen")
        check.assertCountEqual(views, ["arbol", "mapa", "lista", "red"])
        check.assertEqual("P30 y P31 se reabrieron" in content, phase == "reopen")
        check.assertEqual("Una objeción cuestiona el importe de B." in content, phase == "review")
    check.assertEqual(phases, ["cited", "review", "reopen"])
    for lang, room, name in (("es", "sala de ensayo", "Seguimiento público"),
                             ("en", "test room", "Public tracking")):
        def read(url, session=browser):
            response = session.get(url, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, lang))
            return response.content.decode()

        cards = check_cards(browser, manager, lang, read)
        duplicates = [links["P30"].split("?")[0], address]
        check.assertNotEqual(*duplicates)
        scopes = (("Efecto del calendario", "Revisión del precio por hora") if lang == "es"
                  else ("How scheduling", "Review of the hourly price"))
        for path, scope in zip(duplicates, scopes, strict=True):
            row = cards[path]
            check.assertIn("¿Cómo comparar dos tarifas de salas?", row)
            check.assertIn(name, row)
            brief, = elements(row, **{"class": "project-scope"})
            check.assertIn(scope, brief)
        check.assertIn("R18", read(links["P30"]))
        before, after = read(links["P31 · objeción"]), read(links["P31 · postura"])
        blocked = "Cierre bloqueado" if lang == "es" else "Closure blocked"
        check.assertIn(blocked, before)
        check.assertNotIn(blocked, after)
        check.assertNotIn("B conviene para un solo turno de 4 h.", before)
        check.assertIn("B conviene para un solo turno de 4 h.", after)
        cited = read(edition)
        check_edition_credit(read, edition, cited, lang)
        project = address
        for token in ("240 EUR", "340 EUR", "P30", "P31", "Vega", "Nora", "85 EUR/h", "170 EUR/h"):
            check.assertIn(token, cited)
        if lang == "es":
            # El aviso actualiza la página. Los archivos siguen citando la edición original.
            for fmt in ("pdf", "md", "tex", "json", "zip"):
                response = browser.get(edition + f"descarga/{fmt}/")
                check.assertEqual(response.status_code, 200)
                check.assertNotIn(b"340 EUR", response.content)
        check.assertIn("Reopened" if lang == "en" else "se reabrieron", cited)
        check.assertIn(edition, read(project))
        check.assertEqual(browser.get(project + "ediciones/incorrecta/").status_code, 404)
        for secret in ("manifest_sha256", "author_operator", '"assessment"', "&quot;assessment&quot;", "evidence_sha256", "notice_id"):
            check.assertNotIn(secret, cited)
        for secret in ("sesion-privada-", "session_key", "inputs_sha256", "request_id"):
            check.assertNotIn(secret, before + after)
        for index, (transport, url) in enumerate(visits, 1):
            project, _ = url.split("seguimiento/")
            card = cards[project]
            follow, = elements(card, "a", href=url)
            check.assertIn("Sol · P1 · ", follow)
            check.assertIn(f"{room} {index}? · {transport.upper()}", card)
            channel = parse_html(read(project))
            messages, = elements(channel, "ol", id="mensajes")
            own, = [post for post in elements(messages, "li") if any(elements(post, "a", href=url))]
            speaker, = elements(own, "a", **{"class": "speaker"})
            check.assertEqual(speaker.children, ["Sol"])
            check.assertIn("#seleccion-red", dict(speaker.attributes)["href"])
            check.assertIn(name, own)
            check.assertIn(url, read(project + "?vista=red"))
            details = read(url)
            for token in ("Atlas", "Sol", "Sede Norte", "a1", "a2"):
                check.assertIn(token, details)
            check.assertEqual(details.count('id="comprobante-'), 2)
            doc = parse_html(details)
            activity, = elements(doc, "section", id="colaboracion")
            deliveries, = elements(doc, "section", id="entregas")
            check.assertFalse(any(elements(activity, id="entregas")))
            check.assertFalse(any(elements(deliveries, id="mensajes")))
            check.assertEqual(len(list(elements(deliveries, "time"))), 2)
            check.assertIn("Atlas", deliveries)
            check.assertIn("Sol", activity)
            check_handoff(read, url, doc, lang)
            check.assertNotIn("declined", details)
            check.assertNotIn("Avance reservado", details)
    check_home_language(browser, admin=False)
    check_home_language(manager, admin=True)
    print("Portada · 7 preguntas raíz · 28 accesos a vistas · 17 enlaces de seguimiento público")
    print("T050 · REST y MCP · H04 -> pausa -> reanudación -> relevo -> refutación -> dictamen simulado")
    print("7 proyectos · 2 seguimientos bilingües · 4 comprobantes · 1 administrador · 4 enlaces de revisión")


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    setup(folder)
    if sys.argv[2:] == ["--arranque"]:
        check_trial_start(folder)
    elif sys.argv[2:] == ["--simultaneos"]:
        check_parallel_trials()
    elif sys.argv[2:] == ["--fusion"]:
        check_leaf_merge()
    elif sys.argv[2:] == ["--catalogo"]:
        check_leaf_catalog(folder)
    elif sys.argv[2:] == ["--p1"]:
        check_p1(folder)
    elif sys.argv[2:] == ["--enlace-p1"]:
        check_p1_links(folder)
    elif sys.argv[2:3] == ["--edicion-p1"]:
        if sys.argv[3:] not in ([], ["1"], ["2"], ["3"]):
            raise SystemExit("Elige la sala 1, 2 o 3")
        check_p1_edition(folder, selected=int(sys.argv[3]) if len(sys.argv) > 3 else 2)
    else:
        exercise(folder)
