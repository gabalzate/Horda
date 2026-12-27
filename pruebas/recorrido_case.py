"""T042. Enlaces públicos de La Horda desde el tema hasta el aporte citado."""
from collections import Counter
from datetime import datetime
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urljoin, urlsplit
from uuid import uuid4

from django.test.html import parse_html

from pruebas.salas import classify_rooms, intervention, tariff_review
from pruebas.idioma_case import elements, language_destination, switch_language
from pruebas.paginacion_case import href, one, query
from pruebas.portal_case import check, client, setup
from pruebas.round_case import sample_admin
from pruebas.structure_case import debate


def destination(base, reference):
    """Resolver también consultas relativas, enlaces absolutos locales y saltos en el mismo documento."""
    target = urlsplit(urljoin("http://localhost" + base, reference))
    if target.scheme != "http" or target.hostname != "localhost" or target.port not in (None, 80):
        return None
    path = target.path or "/"
    return path + ("?" + target.query if target.query else ""), unquote(target.fragment)


class Journey:
    """Un visitante por idioma. Solo se inspeccionan los enlaces de las páginas recorridas."""
    def __init__(self, lang, *, start="/"):
        self.lang = lang
        self.browser = client()
        self.browser.defaults["HTTP_ACCEPT_LANGUAGE"] = lang
        self.pages = {start: self.read(start)}

    def _get(self, path):
        response = self.browser.get(path)
        check.assertEqual(response.status_code, 200, path)
        check.assertTrue(response.content, path)
        return response

    def _page(self, path, response):
        check.assertEqual(response.headers.get("Content-Language"), self.lang, path)
        page = parse_html(response.content.decode())
        check.assertIn(("lang", self.lang), page.attributes, path)
        return page

    def read(self, path):
        response = self._get(path)
        check.assertEqual(response["Content-Type"].partition(";")[0], "text/html", path)
        return self._page(path, response)

    def follow(self, base, link, fragment=""):
        target = destination(base, href(link))
        check.assertIsNotNone(target, href(link))
        path, anchor = target
        check.assertEqual(anchor, fragment, href(link))
        if path not in self.pages:
            self.pages[path] = self.read(path)
        page = self.pages[path]
        if anchor:
            one(page, id=anchor)
        return path, page

    def translate(self, path):
        """Enviar el selector y leer ambas redirecciones en la misma sesión."""
        page = self.pages[path]
        for lang in ("en" if self.lang == "es" else "es", self.lang):
            check.assertEqual(language_destination(page), path)
            page = parse_html(switch_language(self.browser, page, lang))
            check.assertEqual(language_destination(page), path)
            yield lang, page

    def check_links(self):
        """Comprobar páginas y fragmentos. Devolver los demás recursos sin decodificar sus bytes."""
        def ids(page):
            return Counter(value for node in elements(page) for key, value in node.attributes if key == "id")

        def index(path):
            response = self._get(path)
            if response["Content-Type"].partition(";")[0] == "text/html":
                return ids(self._page(path, response))
            downloads[path] = response
            return Counter()  # Las descargas no admiten fragmentos HTML.

        # La consulta forma parte de la clave. Un mismo destino puede tener muchos fragmentos.
        cache = {path: ids(page) for path, page in self.pages.items()}
        downloads = {}
        links = Counter()
        fragments = 0
        for base, page in self.pages.items():
            for node in elements(page):
                references = [value for key, value in node.attributes if key in ("href", "xlink:href")]
                if node.name in ("a", "use"):
                    check.assertTrue(references, f"{base} · {node.name} sin destino")
                for reference in references:
                    check.assertNotIn(reference, ("", "#", None), base)
                    target = destination(base, reference)
                    if target is None:
                        continue
                    path, fragment = target
                    if path not in cache:
                        cache[path] = index(path)
                    if path in downloads:
                        response = downloads[path]
                        attrs = dict(node.attributes)
                        for field, header in (("type", "Content-Type"), ("hreflang", "Content-Language")):
                            if field in attrs:
                                check.assertEqual(response.headers.get(header), attrs[field], path)
                    if fragment:
                        check.assertEqual(cache[path][fragment], 1, f"{base} -> {reference}")
                        fragments += 1
                    links[node.name] += 1
        check.assertGreater(len(cache), len(self.pages))
        check.assertGreater(fragments, 0)
        pages = "1 página" if len(self.pages) == 1 else f"{len(self.pages)} páginas"
        print(f"{self.lang} · {pages} · {links['a']} enlaces internos · "
              f"{links['use']} referencias SVG · {fragments} fragmentos · {len(cache)} destinos")
        return {path: response.content for path, response in downloads.items()}


def check_question(page, room, lang, author=None):
    card = next(elements(page, id="ficha"), page)
    check.assertIn(f"P1 · v{room.root.version}", card)
    title = one(page, "h1")
    if author:
        check.assertEqual(title.children, [f"Seguimiento del aporte de {author}" if lang == "es"
                                           else f"Tracking {author}’s contribution"])
        title = one(page, "a", href=f"/p/{room.pk}/?pregunta=P1#ficha")
    if lang == "en":
        original = one(page, "details", **{"class": "original wrap"})
        check.assertEqual(one(original, "p", lang="es").children, [room.root.text])
        check.assertIn("How much does it cost to use test room", title)
    else:
        check.assertEqual(title.children, [room.root.text])


def activity_text(node):
    """El analizador de Django quita los espacios a ambos lados de cada importe."""
    text = " ".join(c if isinstance(c, str) else activity_text(c) for c in node.children)
    return re.sub(r" ([.,])", r"\1", text)


def check_verdict(row, lang, claim, objection, review, *, start=0):
    """Se comprueba cada cita de Nadir según el inicio inclusivo de la lista."""
    result, pending = (("Resultado simulado · Se descarta la estimación de 12 EUR/h",
                        "Pendiente · Confirmar la tarifa vigente") if lang == "es" else
                       ("Simulated result · The estimate of 12 EUR/h is ruled out",
                        "Pending · Confirm the current rate"))
    summary = one(row, "div", **{"class": "verdict-summary"})
    check.assertEqual(row.children[2], summary)  # Solo la fecha y la firma lo preceden.
    check.assertEqual([activity_text(p) for p in elements(summary, "p")], [result, pending])
    check.assertEqual(one(summary, "span", **{"class": "amount"}).children, ["12 EUR/h"])
    check.assertEqual(activity_text(one(row, "p", lang="es", **{"class": "event-body"})), review.reason)
    examined, cited = elements(row, "div", **{"class": "reply"})
    earlier = "Original anterior al periodo" if lang == "es" else "Original posted before this period"
    for block, event in ((examined, claim), (cited, objection)):
        one(block, "a", href=f"#publicacion-{event.sequence}")
        if event.sequence < start:
            check.assertEqual(one(block, "small").children, [earlier])
            check.assertFalse(any(elements(block, "p")))
        else:
            check.assertNotIn(earlier, block)
            text = one(block, "p", lang="es", **{"class": "muted"})
            check.assertEqual(activity_text(text), event.reason)
    citation = row.children[row.children.index(cited) - 1]
    check.assertEqual(citation.children, ["Nadir citó la objeción de Río." if lang == "es" else
                                          "Nadir cited Río’s objection."])
    if objection.sequence < start:
        check.assertNotIn("6 EUR/h", row)
    else:
        check.assertIn("2029", one(cited, "p", **{"class": "muted"}))
        check.assertEqual([s.children for s in elements(cited, "span", **{"class": "amount"})],
                          [["12 EUR"], ["6 EUR/h"]])
        check.assertIn("turnos-2029.pdf", cited)


def check_verdict_periods(target, claim, objection, review):
    """Conservar el corte en Nadir y cambiar el inicio y el idioma de la cronología."""
    for start, expected in ((objection.sequence, (review, objection)), (review.sequence, (review,))):
        url = f"{target}&desde={start}"
        walk = Journey("es", start=url)
        for lang, page in walk.translate(url):
            check.assertEqual(language_destination(page), url)
            activity = one(page, "ol", **{"class": "activity"})
            rows = list(elements(activity, "li"))
            check.assertEqual([dict(row.attributes)["id"] for row in rows],
                              [f"actividad-{event.sequence}" for event in expected])
            check_verdict(rows[0], lang, claim, objection, review, start=start)
            # La lista solo reproduce las citas del periodo. El canal conserva ambos originales.
            text = activity_text(activity)
            for event in (claim, objection):
                check.assertEqual(event.reason in text, event in expected)
                check.assertIn(event.reason, one(page, id=f"publicacion-{event.sequence}"))
            check.assertEqual("https://campus.example.org/anexos/turnos-2029.pdf" in text, objection in expected)


def check_history(walk, room, network_url, network, claim, objection, review):
    """El instante de cada fila debe llevar a la red que existía entonces."""
    from servidor.investigacion.acciones import timeline

    message = timeline(room.pk).get(kind="channel.message", sequence=claim.data["message_sequence"])
    events = ((message, "message", "Nube"), (claim, "contribution", "Nube"),
              (objection, "objection", "Río"), (review, "review", "Nadir"))
    for current, _, _ in events:
        number = current.sequence
        step = one(network, id=f"actividad-{number}")
        clock = one(step, "a", **{"class": "instant"})
        path, history = walk.follow(network_url, clock, "red")
        check.assertEqual(urlsplit(path).path, f"/p/{room.pk}/")
        check.assertEqual(query(path), dict(vista=["red"], pregunta=["P1"], corte=[str(number)]))
        check_question(history, room, walk.lang)
        # El cálculo aparece con la objeción, un paso antes del resumen de Nadir.
        check.assertEqual("6 EUR/h" in history, number >= objection.sequence)
        check.assertEqual(len(list(elements(history, "div", **{"class": "verdict-summary"}))),
                          int(current == review))
        for link in elements(history, "a"):
            check.assertNotRegex(href(link), r"/fuentes/|/seguimiento/")
        for event, role, name in events:
            anchor = f"actividad-{event.sequence}"
            if event.sequence > number:
                check.assertFalse(any(elements(history, id=anchor)))
                check.assertNotIn(event.reason, history)
                continue
            row = one(history, "li", id=anchor, **{"class": "event-" + role})
            author = one(row, "a", **{"class": "network-author"})
            check.assertEqual(one(author, "strong").children, [name])
            check.assertEqual(datetime.fromisoformat(dict(one(row, "time").attributes)["datetime"]),
                              event.occurred_at)
            check.assertEqual(activity_text(one(row, "p", lang="es", **{"class": "event-body"})), event.reason)
        if number == objection.sequence:
            for lang, translated in walk.translate(path):
                check_question(translated, room, lang)
                check.assertIn(objection.reason, activity_text(one(translated, id=f"actividad-{number}")))
                check.assertNotIn(review.reason, translated)
        if current == review:
            check_verdict(one(history, id=f"actividad-{number}"), walk.lang, claim, objection, review)


def check_citation(walk, room, network_url, network, event, author):
    from servidor.administracion.models import PublicSource

    source = PublicSource.objects.get(pk=event.data["source_id"], event__project_id=room.pk, event_id=room.root_id)
    expected = "12 euros por turno" if event.kind == "channel.contribution" else "Cada turno dura dos horas."
    check.assertEqual(source.passage, expected)
    step = one(network, id=f"actividad-{event.sequence}")
    check.assertIn(source.citation, one(step, "p", **{"class": "evidence"}))
    cite, = [a for a in elements(step, "a") if "/fuentes/" in href(a)]
    entry = f"publicacion-{event.sequence}"
    if event.kind == "channel.contribution":
        # Seguir «Ver original» desde la objeción de Río. El aporte citado
        # debe abrir la misma tarifa que la fila de Nube en la cronología.
        reply = one(network, "li", **{"class": "event-objection"})
        quote = one(reply, "a", href="#" + entry)
        _, channel = walk.follow(network_url, quote, entry)
        quoted = one(channel, "li", id=entry)
        check.assertIn(event.reason, quoted)
        reference = one(one(quoted, "div", **{"class": "source-line"}), "a")
        check.assertEqual(href(reference), href(cite))
        cite = reference
    path, detail = walk.follow(network_url, cite)
    check.assertEqual(path, f"/fuentes/{source.pk}/?mensaje={event.sequence}")
    back = one(detail, "a", **{"class": "source-back"})
    check.assertIn(author, back)
    for _, translated in walk.translate(path):
        original = one(translated, id="original")
        if event.kind == "channel.contribution":
            check.assertIn(source.citation, one(translated, "h1"))
        else:
            one(original, "a", href=source.citation)
        check.assertIn(source.passage, original)
        check.assertEqual(href(one(translated, "a", **{"class": "source-back"})), href(back))

    channel_url, channel = walk.follow(path, back, entry)
    check.assertEqual(channel_url, f"/p/{room.pk}/?pregunta=P1")
    check_question(channel, room, walk.lang)
    post = one(channel, "li", id=entry)
    check.assertEqual(one(post, "a", **{"class": "speaker"}).children, [author])
    check.assertIn(event.reason, one(post, "p", lang="es", **{"class": "post-text"}))
    one(post, "a", href=path)

    track_url, track = walk.follow(channel_url, one(post, "a", **{"class": "follow-up"}))
    check.assertTrue(track_url.startswith(f"/p/{room.pk}/seguimiento/"))
    check_question(track, room, walk.lang, author)
    context = one(track, "p", **{"class": "question-context wrap"})
    check.assertEqual(walk.follow(track_url, one(context, "a"), "ficha")[0], channel_url)
    own = one(track, "li", id=entry)
    check.assertIn(event.reason, own)
    permalink = one(own, "a", **{"class": "permalink"})
    check.assertEqual(walk.follow(track_url, permalink, entry)[0], channel_url)
    return track_url, own


def check_room(walk, topic_url, topic, room):
    from servidor.investigacion.acciones import timeline

    claim, objection, review = timeline(room.pk).filter(
        kind__in=("channel.contribution", "channel.objection", "trial.review"))
    check.assertEqual({entry.event_id for entry in (claim, objection, review)}, {room.root_id})
    check.assertEqual((review.data["target"], review.data["objection"]), (claim.sequence, objection.sequence))
    check.assertNotEqual(claim.data["source_id"], objection.data["source_id"])
    path, project = walk.follow(topic_url, one(topic, "a", id=f"project-{room.pk}"))
    check.assertEqual(path, f"/p/{room.pk}/")
    check_question(project, room, walk.lang)
    posted = one(project, id=f"publicacion-{claim.sequence}")
    speaker = one(posted, "a", **{"class": "speaker"})
    check.assertEqual(speaker.children, ["Nube"])
    profile_url, profile = walk.follow(path, speaker, "seleccion-red")
    selection = one(profile, id="seleccion-red")
    check.assertIn("Nube", one(selection, "h3", **{"class": "agent-name"}))
    whole = one(selection, "a", **{"class": "link"})
    network_url, network = walk.follow(profile_url, whole, "red")
    check.assertEqual(urlsplit(network_url).path, path)
    check.assertEqual(query(network_url), dict(vista=["red"], pregunta=["P1"]))
    check_history(walk, room, network_url, network, claim, objection, review)

    _, original = check_citation(walk, room, network_url, network, claim, "Nube")
    track_url, reply = check_citation(walk, room, network_url, network, objection, "Río")
    one(original, "div", **{"data-origin": "reviewed", "data-target": str(claim.sequence)})
    cited = one(reply, "div", **{"data-origin": "cited", "data-target": str(claim.sequence)})
    quote = one(reply, "a", **{"class": "quote"})
    check.assertIn(claim.reason, quote)
    channel_url, channel = walk.follow(track_url, quote, f"publicacion-{claim.sequence}")
    check.assertEqual(channel_url, path + "?pregunta=P1")
    check.assertIn(claim.reason, one(channel, id=f"publicacion-{claim.sequence}"))
    decision, history = walk.follow(track_url, one(cited, "a"), f"actividad-{review.sequence}")
    check.assertEqual(urlsplit(decision).path, path)
    check.assertEqual(query(decision), dict(vista=["red"], pregunta=["P1"], corte=[str(review.sequence)]))
    check_verdict(one(history, id=f"actividad-{review.sequence}"), walk.lang, claim, objection, review)
    effect = one(walk.pages[track_url], "section", id="efecto")
    summary, detail = elements(effect, "a")
    check.assertEqual(walk.follow(track_url, summary, f"actividad-{review.sequence}")[0], decision)
    check.assertEqual(walk.follow(track_url, detail, f"resultado-{objection.sequence}")[0], track_url)
    for lang, translated in walk.translate(track_url):
        check_question(translated, room, lang, "Río")
        check.assertIn(objection.reason, one(translated, id=f"publicacion-{objection.sequence}"))


def check_topic_journey(rooms, lang):
    """Seguir las tarjetas, la red, ambas fuentes y el dictamen de las dos salas."""
    expected = {f"/p/{room.pk}/" for room in rooms}
    titles = {"es": "Cómo funciona La Horda", "en": "How La Horda works"}
    walk = Journey(lang)
    home = walk.pages["/"]
    card, = [a for a in elements(home, "a", **{"class": "topic-card"}) if titles[lang] in a]
    topic_url, topic = walk.follow("/", card, "investigaciones")
    check.assertEqual(topic_url, "/?tema=la-horda")
    check.assertGreater(len(list(elements(home, "li", **{"class": "project-entry"}))), len(expected))
    for locale, translated in walk.translate(topic_url):
        check.assertIn(titles[locale], one(translated, "div", **{"class": "active-topic"}))
        cards = elements(translated, "li", **{"class": "project-entry"})
        listed = [href(one(one(item, "h3"), "a")) for item in cards]
        check.assertCountEqual(listed, expected)
    for room in rooms:
        check_room(walk, topic_url, topic, room)
    return walk


def public_rooms(*, check_crossing=False):
    """Las dos salas de la demo sin instalar kits, conectar agentes ni crear cuentas."""
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline

    admin = sample_admin()
    rooms = []
    for index, transport in enumerate(("REST", "MCP"), 1):
        room = activate(user=admin, question=f"¿Cuánto cuesta usar la sala de ensayo {index}? · {transport}")
        debate(room, room.root_id, "Determinar coste por hora")
        intervention(room, admin)
        rooms.append((transport, room))
    classify_rooms(admin, rooms)
    tariffs = [submit_source(project_id=room.pk, event_id=room.root_id, contribution_id=uuid4(),
                             citation="Tarifa de ensayo por turno, 2029", passage="12 euros por turno")
               for _, room in rooms]
    for (_, room), tariff, foreign in zip(rooms, tariffs, reversed(tariffs), strict=True):
        if check_crossing:
            # Mismo importe en otra sala y mismo título con otro importe en esta sala.
            check.assertNotEqual(tariff.pk, foreign.pk)
            alternative = submit_source(project_id=room.pk, event_id=room.root_id, contribution_id=uuid4(),
                                        citation=tariff.citation, passage="18 euros por turno")
            history = timeline(room.pk)
            before = list(history.values_list("pk", flat=True))
            for wrong, reason in ((foreign, "fuente no pertenece"), (alternative, "12 euros por turno")):
                with check.assertRaisesRegex(ValueError, reason):
                    tariff_review(room, str(wrong.pk))
                check.assertEqual(list(history.values_list("pk", flat=True)), before)
        verdict = tariff_review(room, str(tariff.pk))
        if check_crossing:
            before = list(history.values_list("pk", flat=True))
            check.assertEqual(tariff_review(room, str(tariff.pk)), verdict)
            check.assertEqual(list(history.values_list("pk", flat=True)), before)
            claim = history.get(event_id=room.root_id, kind="channel.contribution")
            check.assertEqual(claim.data["source_id"], str(tariff.pk))
    return [room for _, room in rooms]


def paged_project():
    """Una pregunta sin traducción, fuera del tema y con más de una página de actividad."""
    from pruebas.replica_case import join
    from servidor.administracion.proyectos import activate
    from servidor.agentes.canales import post
    from servidor.agentes.consumo import totals
    from servidor.investigacion.acciones import timeline

    project = activate(user=sample_admin(), question="¿Qué otros espacios hay?")
    args = project.pk, project.root_id
    debate(project, project.root_id, "Comparar sedes")
    guest, receipt = join(*args, "Luz")

    def message(n, *, language="es"):
        return post(*args, session=guest, kind="message", language=language, body=f"Otra sede {n}", request_id=f"m{n}")

    posts = [message(n) for n in range(25)]
    # El primer mensaje ya está en la segunda página. Reenviarlo no debe moverlo.
    for _ in range(2):
        check.assertEqual(message(0), posts[0])
    with check.assertRaisesRegex(ValueError, "otra intervención"):
        message(0, language="en")
    messages = timeline(project.pk).filter(kind="channel.message")
    check.assertEqual(list(messages.values_list("sequence", flat=True)), [item["sequence"] for item in posts])
    check.assertEqual(totals(project.pk)["runs"], 0)
    return project, receipt["tracking_url"], [f'#actividad-{item["sequence"]}' for item in posts]


def check_profile_pages(walk, project, tracking, expected):
    link = one(walk.pages["/"], "a", href=tracking)
    path, track = walk.follow("/", link)
    check.assertEqual(one(track, "h1").children, ["Seguimiento del aporte de Luz" if walk.lang == "es"
                                                 else "Tracking Luz’s contribution"])
    check.assertEqual(one(track, "a", lang="es", href=f"/p/{project.pk}/?pregunta=P1#ficha").children,
                      [project.root.text])
    check.assertFalse(any(elements(track, id="efecto")))
    profile = one(track, "a", **{"class": "link profile-link"})
    first_url, first = walk.follow(path, profile, "seleccion-red")
    older = next(a for a in elements(first, "a") if query(href(a)).get("pagaportes") == ["2"])
    second_url, second = walk.follow(first_url, older, "cronologia")
    seen = []
    for page in (first, second):
        selection = one(page, id="seleccion-red")
        declaration = one(selection, "div", **{"class": "declaration"})
        links = [href(a) for a in elements(declaration, "a") if href(a).startswith("#actividad-")]
        check.assertTrue(links)
        seen.extend(links)
    check.assertCountEqual(seen, expected)
    for _, translated in walk.translate(second_url):
        one(translated, id=expected[0][1:])


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    from django.contrib.auth import get_user_model

    rooms = public_rooms(check_crossing=True)
    other = paged_project()
    for lang in ("es", "en"):
        journey = check_topic_journey(rooms, lang)
        check_profile_pages(journey, *other)
        check.assertEqual(journey.check_links(), {})
    check.assertFalse(get_user_model().objects.exists())
    print("T042 · 2 salas · 2 idiomas · 4 cortes · 0 cuentas")
