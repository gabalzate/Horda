"""T016, T028 y T042. Red pública de una pregunta y de la investigación, sin servicios externos."""

from functools import partial
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

from django.db import connection
from django.test.html import parse_html
from django.test.utils import CaptureQueriesContext

from pruebas.arbol_sintetico import build
from pruebas.salas import conversation, sample
from pruebas.idioma_case import elements, language_destination, switch_language
from pruebas.paginacion_case import href, network_pages, one, query
from pruebas.portal_case import check, client, setup
from pruebas.replica_case import join


def network_project():
    """Preparar la muestra pública sin crear ninguna cuenta ni iniciar sesión."""
    admin = SimpleNamespace(pk=1, is_authenticated=True, is_active=True, is_superuser=True)
    project = sample(admin, waiting=True)
    conversation(project)
    return project, admin


def network_sample(project):
    from servidor.agentes.canales import post

    numbers = []
    for name in ("Atlas", "Iris", "Bruma", "Faro"):
        session, _ = join(project.pk, project.root_id, name)
        body = "Independent review by Faro." if name == "Faro" else f"Revisión independiente de {name}."
        item = post(project.pk, project.root_id, session=session, request_id="M1", kind="message",
                    body=body, language="en" if name == "Faro" else None)
        numbers.append(item["sequence"])
    join(project.pk, project.root_id, "Visitante privado")
    return numbers[-2:]


def connect_groups(project, *, session=None):
    """Una objeción pública de Vega al aporte de Sol conecta los dos grupos."""
    from servidor.agentes.canales import post
    from servidor.investigacion.acciones import timeline

    target = timeline(project.pk).get(kind="channel.contribution")
    if session is None:
        session, _ = join(project.pk, project.root_id, "Vega")
    return post(project.pk, project.root_id, session=session, request_id="R2", kind="objection",
                body="Falta identificar la sede que publica el precio.",
                target_sequence=target.sequence, target_version=1)["sequence"]


def check_bridge_directions():
    """Dos aportes y dos objeciones opuestas sobre la misma línea del plano."""
    from servidor.agentes.canales import join_channel, post
    from servidor.agentes.mercado import Session
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.red import agent_mark

    project, _ = network_project()
    args = project.pk, project.root_id
    rows = timeline(project.pk, event_id=project.root_id)
    first = rows.get(kind="channel.contribution")
    forward = connect_groups(project)
    vega, _ = join(*args, "Vega")
    message = post(*args, session=vega, request_id="M", kind="message", language="en",
                   body="I found a second rate in the catalogue.")
    second = post(*args, session=vega, request_id="A", kind="contribution", language="en",
                  body="The second rate is per hour.", message_sequence=message["sequence"],
                  source_id=first.data["source_id"])
    sol = Session(first.actor_id, "sesion-privada-Sol", frozenset({"costes"}), 60, 3000)
    join_channel(*args, session=sol, profile=rows.get(sequence=first.data["join_sequence"]).data["author"])
    reverse = post(*args, session=sol, request_id="R", kind="objection", language="es",
                   body="Esa tarifa es de otra sede.", target_sequence=second["sequence"], target_version=1)["sequence"]
    with editing(project.pk) as locked:
        review = append(locked, project.root_id, kind="trial.review", actor_id="Nadir",
                        reason="Hay que comprobar la sede.",
                        data=dict(target=first.sequence, objection=forward, language="es"))

    path = f"/p/{project.pk}/"
    guest = client()
    params = dict(vista="red", pregunta="P23", alcance="proyecto", buscar="P",
                  desde=rows.get(kind="round.reveal").sequence, corte=reverse)
    doc = visit_network(guest, path, **params)
    base = {k: [str(v)] for k, v in params.items()}
    records = {row.sequence: row for row in rows}
    languages = {
        "es": {None: "Texto original · Idioma sin declarar", "es": "Original en español", "en": "Original en inglés"},
        "en": {None: "Original text · Language unspecified", "es": "Spanish original", "en": "English original"},
    }
    for lang, direct, inverse, citation in (
        ("es", "Vega objetó el aporte de Sol.", "Sol objetó el aporte de Vega.", "Nadir citó la objeción de Vega."),
        ("en", "Vega objected to Sol’s contribution.", "Sol objected to Vega’s contribution.",
         "Nadir cited Vega’s objection."),
    ):
        if lang == "en":
            doc = parse_html(switch_language(guest, doc, lang, fragment="mapa-grupos"))
        check_position(doc, path, base)
        check_bridge_access(doc)
        line = one(one(doc, id="plano-grupos"), "path", **{"class": "group-bridge"})
        panel = one(doc, "details", open=None, **{"class": "group-connections"})
        exchanges = list(elements(panel, "div", **{"class": "exchange inline"}))
        check.assertEqual(len(exchanges), 2)
        for number, phrase in ((forward, direct), (reverse, inverse)):
            objection = records[number]
            original = records[objection.data["target_sequence"]]
            check.assertIn(phrase, one(line, "title"))
            exchange, = [item for item in exchanges if phrase in item]
            pair = one(exchange, "a", **{"class": "exchange-link"})
            check.assertIn(phrase, pair)
            check.assertIn(languages[lang][objection.data.get("language")], one(pair, "small"))
            key = agent_mark(objection.actor_id)["key"] + "-" + agent_mark(original.actor_id)["key"]
            check.assertEqual(query(href(pair))["vinculo"], [key])
            check.assertEqual(urlsplit(href(pair)).fragment, f"actividad-{number}")
            detail = visit_network(guest, path, href(pair), lang)
            check.assertEqual(timeline_ids(detail), [f"actividad-{n}" for n in (number, original.sequence)])
            link = one(exchange, "a", **{"class": "exchange-original"})
            language = original.data["language"]
            check.assertIn(languages[lang][language], link)
            check.assertEqual(query(href(link)), dict(base, pregunta=["P1"]))
            anchor = f"publicacion-{original.sequence}"
            check.assertEqual(urlsplit(href(link)).fragment, anchor)
            channel = visit_network(guest, path, href(link), lang)
            check.assertIn(original.reason, one(one(channel, id=anchor), "p", lang=language, **{"class": "post-text"}))

        # En el corte siguiente el dictamen de Nadir revisa a Sol y cita a Vega.
        # Solo la cita cruza de grupo. En P1, su destino está en la misma página.
        local = visit_network(guest, path, lang=lang, **dict(params, pregunta="P1", corte=review.sequence))
        cited, = [item for item in elements(local, "div", **{"class": "exchange inline"}) if citation in item]
        one(cited, "a", href=f"#publicacion-{forward}", **{"class": "exchange-original"})
        one(local, id=f"publicacion-{forward}")
        # La revisión cita a Vega, pero el vínculo con Sol solo trata su aporte.
        prior = rows.get(kind="trial.review", sequence__lt=review.sequence)
        for recipient, expected in ((first.actor_id, [review.sequence, prior.sequence, first.sequence]),
                                    ("Vega", [review.sequence, forward, first.sequence])):
            key = agent_mark(review.actor_id)["key"] + "-" + agent_mark(recipient)["key"]
            detail = visit_network(guest, path, lang=lang, vista="red", pregunta="P1",
                                   corte=review.sequence, vinculo=key)
            check.assertEqual(timeline_ids(detail), [f"actividad-{n}" for n in expected])


def join_as(project, identity, name):
    from servidor.agentes.canales import join_channel
    from servidor.agentes.mercado import Session

    args = project.pk, project.root_id
    tech = dict(model="Ensayo aislado", model_version=None, environment_version="1",
                instructions_version="2", source="agent")
    session = Session(identity, "sesion-privada-" + uuid4().hex, frozenset({"costes"}), 60, 12000)
    profile = dict(agent_id=identity, alias=name, technology=tech, kit_version="0.4.0")
    receipt = join_channel(*args, session=session, profile=profile)
    check.assertEqual(join_channel(*args, session=session, profile=profile), receipt)
    return session, receipt


def check_namesake_exchanges():
    """Dos firmas Vega en una misma línea y un Sol homónimo sin intercambios."""
    from servidor.agentes.canales import post
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.red import agent_mark

    project, _ = network_project()
    args = project.pk, project.root_id
    rows = timeline(project.pk, event_id=project.root_id)
    target = rows.get(kind="channel.contribution").sequence
    first = connect_groups(project)
    alone, _ = join_as(project, "sol-1", "Sol")
    note = post(*args, session=alone, request_id="M", kind="message", body="Comprobaré el catálogo.")["sequence"]
    other, _ = join_as(project, "Lira", "Vega")
    second = post(*args, session=other, request_id="R", kind="objection", language="en",
                  body="The table does not specify a currency.", target_sequence=target, target_version=1)["sequence"]
    renamed, _ = join_as(project, "Lira", "Lira")
    change = post(*args, session=renamed, request_id="M", kind="message", body="Consulté otra edición.")["sequence"]
    third = post(*args, session=renamed, request_id="R", kind="objection", language="es",
                 body="La tarifa no incluye la reserva.", target_sequence=target, target_version=1)["sequence"]

    path = f"/p/{project.pk}/"
    params = dict(vista="red", alcance="proyecto", pregunta="P23", buscar="P",
                  desde=rows.get(kind="round.reveal").sequence, corte=change)
    vega, lira, sol, isolated = [agent_mark(who)["key"] for who in ("Vega", "Lira", "demo-A", "sol-1")]
    for lang in ("es", "en"):
        visit = partial(visit_network, client(), path, lang=lang)
        both = visit(**dict(params, corte=second))
        overview = visit(**params)
        title = one(one(overview, "path", **{"class": "group-bridge"}), "title")
        check.assertEqual(title, one(one(both, "path", **{"class": "group-bridge"}), "title"))
        panel = one(overview, "details", **{"class": "group-connections"})
        for block in (title, panel):
            check.assertIn("Vínculos 2 · 2 objeciones" if lang == "es" else "Connections 2 · 2 objections", block)
            check.assertNotIn(isolated[:6], str(block))
        links = list(elements(panel, "a", **{"class": "exchange-link"}))
        check.assertEqual(len(links), 2)
        for key, current, number in ((vega, "Vega", first), (lira, "Lira", second)):
            author = "Vega · " + key[:6]
            recipient = "Sol · " + sol[:6]
            phrase = (f"{author} objetó el aporte de {recipient}." if lang == "es"
                      else f"{author} objected to {recipient}’s contribution.")
            check.assertIn(phrase, title)
            link, = [a for a in links if phrase in a]
            check.assertEqual(query(href(link))["vinculo"], [key + "-" + sol])
            check.assertEqual(urlsplit(href(link)).fragment, f"actividad-{number}")
            detail = visit(href(link))
            check_position(detail, path, query(href(link)))
            check.assertEqual(timeline_ids(detail), [f"actividad-{number}", f"actividad-{target}"])
            check.assertIn(author, one(detail, id=f"actividad-{number}"))
            # El perfil puede cambiar de alias después de la objeción.
            check.assertEqual(preview_member(both, key)[1]["label"], author)
            node, preview = preview_member(overview, key)
            label = current + " · " + key[:6]
            check.assertEqual((preview["label"], preview["reference"]), (label, key[:6]))
            check.assertIn(label, one(overview, "a", href=href(node), **{"class": "community"}))
            check.assertIn(label, one(detail, id="seleccion-red"))
        node, _ = preview_member(overview, isolated)
        one(node, "rect", **{"class": "isolated"})
        group = visit(href(node))
        check.assertFalse(any(elements(group, "a", **{"class": "bond"})))
        check.assertEqual(timeline_ids(group), [f"actividad-{note}"])

        # Al volver a objetar con su nuevo alias, Lira sigue siendo la segunda firma.
        updated = visit(**dict(params, corte=third))
        line = one(updated, "path", **{"class": "group-bridge"})
        check.assertIn("Vínculos 2 · 3 objeciones" if lang == "es" else "Connections 2 · 3 objections", line)
        same = [a for a in elements(updated, "a", **{"class": "exchange-link"})
                if query(href(a))["vinculo"] == [lira + "-" + sol]]
        check.assertEqual([urlsplit(href(a)).fragment for a in same], [f"actividad-{second}", f"actividad-{third}"])
        for link, name in zip(same, ("Vega", "Lira")):
            check.assertIn(name + " · " + lira[:6], link)
            check.assertIn(name + " · " + lira[:6], line)

        early = visit(**dict(params, corte=first))
        pair = one(early, "a", **{"class": "exchange-link"})
        phrase = "Vega objetó el aporte de Sol." if lang == "es" else "Vega objected to Sol’s contribution."
        check.assertIn(phrase, pair)
        check.assertNotIn(isolated, str(one(early, id="red")))
        filtered = visit(**dict(params, buscar="P23"))
        check.assertEqual(preview_member(filtered, vega)[1]["label"], "Vega")
        check.assertNotIn(sol, str(one(filtered, id="red")))
        recent = visit(**dict(params, desde=second))
        check.assertEqual(timeline_ids(recent), [f"actividad-{change}", f"actividad-{second}"])
        bond = one(one(recent, "ul", **{"class": "bonds"}), "a")
        check.assertEqual(query(href(bond))["vinculo"], [lira + "-" + sol])
        single = visit(**dict(params, desde=change))
        one(single, "rect", **{"class": "isolated"})
        for reduced in (filtered, recent, single):
            check.assertFalse(any(elements(reduced, "path", **{"class": "group-bridge"})))
            check.assertFalse(any(elements(reduced, "details", **{"class": "group-connections"})))
    print("2 firmas Vega · 2 vínculos · 1 grupo aislado · 2 idiomas")


def check_bridge_access(doc):
    """El plano lleva a la primera acción de la pareja, incluso sin ejecutar scripts."""
    panel = one(doc, "details", open=None, **{"class": "group-connections"})
    one(doc, "a", href="#vinculos-grupos")
    one(panel, "summary", id="vinculos-grupos")
    plot = one(doc, id="plano-grupos")
    for group in elements(plot, "a", **{"class": "group-node"}):
        names = dict(group.attributes)["aria-labelledby"].split()
        check.assertEqual([one(group, "text", id=name) for name in names], list(elements(group, "text")))
    lines = list(elements(plot, "a", **{"class": "bridge-link"}))
    rows = list(elements(panel, "li"))
    check.assertTrue(lines)
    for line, row in zip(lines, rows, strict=True):
        check.assertNotIn("tabindex", dict(line.attributes))
        title = one(line, "title", id=dict(line.attributes)["aria-labelledby"])
        summary = one(row, "strong")
        check.assertIn(summary.children[0], title)
        links = list(elements(row, "a", **{"class": "exchange-link"}))
        check.assertEqual(href(line), "#" + dict(links[0].attributes)["id"])
        for item, link in zip(elements(row, "div", **{"class": "exchange inline"}), links, strict=True):
            attrs = dict(link.attributes)
            one(doc, "a", id=attrs["id"])
            check.assertEqual(attrs["aria-describedby"], dict(summary.attributes)["id"])
            check.assertNotIn("tabindex", attrs)
            check.assertIn(link.children[0], title)
            check.assertIn(one(link, "small").children[0].split(" · ")[0], title)
            originals = list(elements(item, "a", **{"class": "exchange-original"}))
            check.assertTrue(originals)
            for original in originals:
                check.assertEqual(dict(original.attributes)["aria-describedby"], attrs["id"])


def check_long_exchanges():
    project, _ = network_project()
    params, _, first, second, review = exchange_sample(project, long_name=True)
    path = f"/p/{project.pk}/"
    for lang in ("es", "en"):
        visit = partial(visit_network, client(), path, lang=lang)
        overview = visit(**params, corte=review)
        check_bridge_access(overview)
        links = list(elements(overview, "a", **{"class": "exchange-link"}))
        objection = (f"{LONG_ALIAS} objetó el aporte de Sol." if lang == "es"
                     else f"{LONG_ALIAS} objected to Sol’s contribution.")
        citation = (f"Nadir citó la objeción de {LONG_ALIAS}." if lang == "es"
                    else f"Nadir cited {LONG_ALIAS}’s objection.")
        for link, number, action in zip(links, (first, second, review), (objection, objection, citation), strict=True):
            check.assertIn(action, link)
            check.assertIn(LONG_ALIAS, one(visit(href(link)), id=f"actividad-{number}", tabindex="-1"))
        original, = [a for a in elements(overview, "a", **{"class": "exchange-original"})
                     if href(a).endswith(f"#publicacion-{first}")]
        check.assertIn(LONG_ALIAS, original)
        check.assertIn(LONG_ALIAS, one(visit(href(original)), id=f"publicacion-{first}", tabindex="-1"))


LONG_ALIAS = "Vega" + "Cordillera" * 10 + " & <Sur>"


def exchange_sample(project, *, long_name=False):
    """Dos objeciones de Vega a Sol. La revisión de Nadir solo cruza de grupo por la cita."""
    from servidor.agentes.canales import post
    from servidor.investigacion.acciones import append, editing, timeline

    rows = timeline(project.pk, event_id=project.root_id)
    start = rows.get(kind="round.reveal").sequence
    contribution = rows.get(kind="channel.contribution").sequence
    if long_name:
        session, _ = join_as(project, "Vega", LONG_ALIAS)
    else:
        session, _ = join(project.pk, project.root_id, "Vega")
    first = connect_groups(project, session=session)
    second = post(project.pk, project.root_id, session=session, request_id="R3", kind="objection",
                  body="The rate also needs an effective date.", language="en",
                  target_sequence=contribution, target_version=1)["sequence"]
    with editing(project.pk) as locked:
        review = append(locked, project.root_id, kind="trial.review", actor_id="Nadir",
                        reason="El catálogo no indica la sede.", data=dict(
                            target=contribution, objection=first, language="es")).sequence
    params = dict(vista="red", alcance="proyecto", pregunta="P23", buscar="P", desde=start)
    return params, contribution, first, second, review


def check_group_exchanges(project):
    from servidor.investigacion.acciones import timeline

    rows = timeline(project.pk, event_id=project.root_id)
    params, contribution, first, second, review = exchange_sample(project)
    path = f"/p/{project.pk}/"
    base = {k: [str(v)] for k, v in dict(params, corte=review).items()}
    for lang, summary, cited in (("es", "2 objeciones · 1 cita", "Nadir citó la objeción de Vega"),
                                ("en", "2 objections · 1 citation", "Nadir cited Vega’s objection")):
        guest = client()
        visit = partial(visit_network, guest, path, lang=lang)
        overview = visit(**params, corte=review)
        check_bridge_access(overview)
        line = one(one(overview, id="plano-grupos"), "path", **{"class": "group-bridge"})
        row = one(one(overview, "details", **{"class": "group-connections"}), "li")
        for node in (one(line, "title"), row):
            check.assertIn(summary, node)
            check.assertIn("Vínculos 2" if lang == "es" else "Connections 2", node)
            check.assertIn(cited, node)
        cards = list(elements(overview, "a", **{"class": "community"}))
        check.assertEqual(len(cards), 2)
        group_key = query(href(cards[0]))["grupo"]
        links = list(elements(row, "a", **{"class": "exchange-link"}))
        check.assertEqual([urlsplit(href(a)).fragment for a in links],
                          [f"actividad-{n}" for n in (first, second, review)])
        histories = {}
        for link, number in zip(links, (first, second, review)):
            url = href(link)
            key, = query(url)["vinculo"]
            check.assertEqual(query(url), dict(base, grupo=group_key, vinculo=[key]))
            check.assertIn(f"#{number}", link)
            if number == second:
                check.assertIn("Original en inglés" if lang == "es" else "English original", link)
            detail = visit(url)
            check_position(detail, path, query(url))
            expected = [f"actividad-{n}" for n in (review if number == review else second, first, contribution)]
            check.assertEqual(timeline_ids(detail), expected)
            histories[key] = expected
            check.assertIn(rows.get(sequence=number).reason, one(detail, id=urlsplit(url).fragment, tabindex="-1"))
        check.assertEqual(len(histories), 2)
        for card in cards:
            group = visit(href(card))
            ids = timeline_ids(group)
            for number in (first, second, review):
                check.assertEqual(ids.count(f"actividad-{number}"), 1)
            bonds = one(group, "ul", **{"class": "bonds"})
            for key, expected in histories.items():
                pair, = [href(a) for a in elements(bonds, "a") if query(href(a))["vinculo"] == [key]]
                check.assertEqual(timeline_ids(visit(pair)), expected)
        earlier = one(visit(**params, corte=second), "details", **{"class": "group-connections"})
        check.assertIn(summary.split(" · ")[0], earlier)
        check.assertNotIn(cited, earlier)
        single = visit(**params, corte=first)
        title = one(one(single, "path", **{"class": "group-bridge"}), "title")
        check.assertIn("1 objeción" if lang == "es" else "1 objection", title)
        only = one(single, "a", **{"class": "exchange-link"})
        check.assertEqual(urlsplit(href(only)).fragment, "seleccion-red")
        check_bridge_access(single)
        one(visit(href(only)), id="seleccion-red", tabindex="-1")
        filtered = visit(**dict(params, buscar="P23"), corte=review)
        check.assertFalse(any(elements(filtered, "details", **{"class": "group-connections"})))
        check.assertFalse(any(elements(filtered, "a", href="#vinculos-grupos")))
        with patch("servidor.investigacion.red._ACTIVITY_PAGE", 1), patch("servidor.investigacion.red._GROUP_PAGE", 1):
            paged = visit(**params, corte=review, pagaportes=3, paggrupos=2)
            check_bridge_access(paged)
            check.assertEqual(href(one(paged, "a", **{"class": "bridge-link"})),
                              f"#intercambio-{first}-{contribution}")
            one(paged, id="grupos-red", tabindex="-1")
            check.assertEqual(list(network_pages(paged, "grupos-red", "paggrupos")), [1])
            old, recent, citation = [href(a) for a in elements(paged, "a", **{"class": "exchange-link"})]
            check.assertEqual(query(old), dict(query(href(links[0])), pagaportes=["2"]))
            for url in (recent, citation):
                check.assertNotIn("pagaportes", query(url))
            anchor = f"actividad-{first}"
            detail = visit(old)
            one(detail, id=anchor, tabindex="-1")
            one(detail, id="cronologia", tabindex="-1")
            pages = network_pages(detail, "cronologia", "pagaportes")
            check.assertEqual(timeline_ids(visit(pages[1])), [f"actividad-{second}"])
            check.assertEqual(timeline_ids(visit(pages[3])), [f"actividad-{contribution}"])
            check.assertEqual(timeline_ids(detail), [anchor])
            other = "en" if lang == "es" else "es"
            changed = parse_html(switch_language(guest, detail, other, fragment=anchor))
            check_position(changed, path, query(old))
            check.assertEqual(timeline_ids(changed), [anchor])
    print("2 objeciones · 1 cita · 3 destinos · 2 idiomas")


def add_homonyms(project):
    """Dos agentes nuevos. Uno registra su propio aporte y ambos quedan sin vínculos."""
    from servidor.agentes.canales import post
    from servidor.investigacion.acciones import timeline

    args = project.pk, project.root_id
    source = timeline(project.pk).get(kind="channel.contribution").data["source_id"]

    def publish(identity, name):
        session, receipt = join_as(project, identity, name)
        message = post(*args, session=session, request_id="M", kind="message",
                       body=f"Una observación independiente de {name}.", language="es")
        check.assertEqual(receipt["tracking_url"], message["tracking_url"])
        return session, message

    author, original = publish("vega-3", "Vega")
    own = post(*args, session=author, request_id="A", kind="contribution", language="en",
               body="A separate reading of the catalogue.", source_id=source, message_sequence=original["sequence"])
    _, last = publish("sol-1", "SOL")
    return own, last


def agent_link(doc, kind, key):
    link, = [a for a in elements(doc, "a", **{"class": kind}) if query(href(a))["agente"] == [key]]
    return link


def preview_member(doc, key):
    profiles = json.loads(one(doc, "script", id="perfiles-grupos").children[0])
    (group, actor), = [(g, a) for g, actors in profiles.items() for a in actors if a["key"] == key]
    node, = [a for a in elements(doc, "a", **{"class": "group-node"}) if query(href(a))["grupo"] == [group]]
    return node, actor


def visit_network(guest, path, url="", lang="es", **params):
    page = guest.get(urljoin(path, url), params or None, HTTP_ACCEPT_LANGUAGE=lang)
    check.assertEqual((page.status_code, page.headers["Content-Language"]), (200, lang))
    body = page.content.decode()
    check.assertNotRegex(body, r"session_key|sesion-privada|Visitante privado|study_choice")
    if "corte=" in url or "corte" in params:
        check.assertNotRegex(body, r"/seguimiento/|/fuentes/")
    doc = parse_html(body)
    check.assertIn(("lang", lang), doc.attributes)
    if urlsplit(url).fragment:
        one(doc, id=urlsplit(url).fragment)
    return doc


def check_position(doc, path, expected, version=1):
    """La vista, el selector de idioma y el enlace de lectura comparten la posición validada."""
    share = dict(one(doc, "input", id="share").attributes)["value"]
    for url in (language_destination(doc), share):
        check.assertEqual(urlsplit(url).path, path)
        check.assertEqual(query(url), expected)
    check.assertIn(f"{expected['pregunta'][0]} · v{version}", one(doc, "aside", id="ficha"))


def timeline_ids(doc):
    activity = one(doc, "ol", **{"class": "activity"})
    return [dict(item.attributes)["id"] for item in elements(activity, "li")]


def original_links(group, address, records, openings):
    """Cada instante cambia solo el corte. Cada original abre su propia pregunta y versión."""
    from servidor.investigacion.red import agent_mark

    position = query(address)
    activity = one(group, "ol", **{"class": "activity"})
    originals = {}
    for item in elements(activity, "li"):
        identifier = dict(item.attributes)["id"]
        record = records[int(identifier.removeprefix("actividad-"))]
        question = record.event.question_id
        label = one(item, "a", **{"class": "network-question"})
        check.assertIn(f"{question} · v{record.event.version}", label)
        instant = one(item, "a", **{"class": "instant"})
        cut = openings[record.event_id] if record.kind == "round.initial" else record.sequence
        check.assertEqual(urlsplit(href(instant)).fragment, "red")
        check.assertEqual(query(href(instant)), dict(position, corte=[str(cut)]))
        author = one(item, "a", **{"class": "network-author"})
        check.assertEqual(urlsplit(href(author)).fragment, "seleccion-red")
        check.assertEqual(query(href(author)), dict(position, agente=[agent_mark(record.actor_id)["key"]]))
        if record.kind.startswith("channel.") or record.kind == "trial.review":
            body = one(item, "p", **{"class": "event-body"})
            check.assertIn(record.reason, body)
            check.assertEqual(dict(body.attributes)["lang"], record.data.get("language", "und"))
        anchors = set()
        for link in elements(item, "a"):
            # Un fragmento local hereda toda la consulta de la página, también en P23.
            url = urljoin(address, href(link))
            check.assertEqual(urlsplit(url).path, urlsplit(address).path)
            anchor = urlsplit(url).fragment
            if link is instant or link is author:
                continue
            if anchor == "seleccion-red":
                check.assertEqual(query(url), dict(position, vinculo=query(url)["vinculo"]))
                continue
            check.assertEqual(query(url), dict(position, pregunta=[question]))
            if link is label:
                check.assertEqual(anchor, "ficha")
                continue
            check.assertRegex(anchor, r"^(propuesta|comentario|publicacion)-[0-9]+$")
            source = records[int(anchor.split("-")[1])]
            check.assertEqual(source.event_id, record.event_id)
            anchors.add(anchor)
            originals[url] = source
        # Dos mensajes de una misma pregunta también pueden citar originales distintos.
        if record.kind == "channel.contribution":
            check.assertIn(f"publicacion-{record.data['message_sequence']}", anchors)
        elif record.kind == "channel.objection":
            check.assertIn(f"publicacion-{record.data['target_sequence']}", anchors)
        elif record.kind == "trial.review":
            contribution = records[record.data["target"]]
            check.assertEqual(anchors, {f"publicacion-{contribution.sequence}",
                                       f"publicacion-{contribution.data['message_sequence']}"})
        elif record.kind == "round.comment":
            check.assertIn(f"propuesta-{record.data['target']}", anchors)
    return originals


def check_original(doc, url, source, visit):
    from servidor.investigacion.red import agent_mark

    anchor = urlsplit(url).fragment
    channel = anchor.startswith("publicacion-")
    section = one(doc, id="canal" if channel else "debate")
    original = one(section, id=anchor, tabindex="-1")
    check.assertIn(source.data.get("general_objective", source.reason), original)
    check.assertEqual(href(one(section, "a", **{"class": "network-return"})), "#cronologia")
    if channel:
        body = one(original, "p", **{"class": "post-text"})
        check.assertEqual(dict(body.attributes)["lang"], source.data.get("language", "und"))
        speaker = href(one(original, "a", **{"class": "speaker"}))
        expected = dict(query(url), agente=[agent_mark(source.actor_id)["key"]])
        check.assertEqual(query(speaker), expected)
        profile = visit(speaker)
        check_position(profile, urlsplit(url).path, expected)
        back = href(one(one(profile, id="seleccion-red"), "a", **{"class": "link"}))
        check.assertEqual((query(back), urlsplit(back).fragment), (query(url), "red"))
        check.assertEqual(timeline_ids(visit(back)), timeline_ids(doc))


def check_group_links(path, params, rows):
    """Seguir los grupos y cotejar todos sus originales con el registro del ensayo."""
    records = {r.sequence: r for r in rows.select_related("event")}
    openings = {r.event_id: r.sequence for r in records.values() if r.kind == "round.reveal"}
    base = {k: [str(v)] for k, v in params.items()}
    timelines = {}
    for lang, title, isolated in (("es", "Cronología", "Sin vínculos"), ("en", "Timeline", "No connections")):
        guest = client()
        visit = partial(visit_network, guest, path, lang=lang)
        overview = visit(**params)
        check_position(overview, path, base)
        cards = list(elements(overview, "a", **{"class": "community"}))
        plot = one(overview, "svg", id="plano-grupos")
        nodes = list(elements(plot, "a", **{"class": "group-node"}))
        check.assertEqual([href(a) for a in nodes], [href(a) for a in cards])
        check.assertIn(isolated, plot)
        check.assertFalse(any(elements(plot, "path", **{"class": "group-bridge"})))
        one(nodes[-1], "rect", **{"class": "isolated"})
        one(overview, "a", href="#lista-grupos")
        one(overview, "div", id="lista-grupos")
        one(overview, "div", **{"class": "group-scale", "hidden": None})
        check.assertIn("Al 200 %" if lang == "es" else "At 200%", one(overview, id="detalle-grupos"))
        check.assertEqual(len(cards), 3)
        check.assertTrue(any(isolated in card for card in cards))
        seen = set()
        timelines[lang] = {}
        for card in cards:
            address = urljoin(path, href(card))
            position = dict(base, grupo=query(address)["grupo"])
            check.assertEqual(query(address), position)
            group = visit(address)
            check_position(group, path, position)
            heading = one(group, "div", **{"class": "group-heading inline tools"})
            one(heading, "a", href="#cronologia")
            check.assertIn(title, one(group, "h2", id="cronologia"))
            period = one(group, "form", **{"class": "period"})
            fields = [dict(field.attributes) for field in elements(period, "input", type="hidden")]
            check.assertCountEqual([(f["name"], f["value"]) for f in fields],
                                   [(k, value) for k, (value,) in position.items() if k != "desde"])
            since = one(period, "select", name="desde")
            one(since, "option", selected=None, value=position["desde"][0])
            back = href(one(heading, "a", **{"class": "link"}))
            check.assertEqual((query(back), urlsplit(back).fragment), (base, "red"))
            returned = elements(visit(back), "a", **{"class": "community"})
            check.assertIn(href(card), [href(a) for a in returned])

            ids = timeline_ids(group)
            check.assertTrue(ids)
            timelines[lang][position["grupo"][0]] = ids
            pages = {params["pregunta"]: group}
            for url, source in original_links(group, address, records, openings).items():
                question = source.event.question_id
                if question not in pages:
                    pages[question] = visit(url)
                    check_position(pages[question], path, dict(position, pregunta=[question]))
                check_original(pages[question], url, source, visit)
                seen.add(source.sequence)

            if lang == "es":
                for question, doc in pages.items():
                    for locale in ("en", "es"):
                        doc = parse_html(switch_language(guest, doc, locale))
                        check_position(doc, path, dict(position, pregunta=[question]))
                        check.assertEqual(timeline_ids(doc), ids)
        check.assertEqual(seen, {r.sequence for r in records.values() if r.kind in (
            "round.initial", "round.comment", "channel.message", "channel.contribution", "channel.objection")})
        # El dictamen enlaza los originales que examinó. Su propio destino está en la cronología.
        review, = [r for r in records.values() if r.kind == "trial.review"]
        check.assertIn(f"actividad-{review.sequence}", [entry for ids in timelines[lang].values() for entry in ids])
    check.assertEqual(timelines["es"], timelines["en"])
    check.assertEqual(len(timelines["es"]), 3)


def check_project(project):
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.red import agent_mark, has_public_activity

    rows = timeline(project.pk, event_id=project.root_id)
    opening = rows.get(kind="round.reveal")
    deposits = list(rows.filter(kind="round.initial", sequence__lt=opening.sequence))
    check.assertTrue(deposits)
    # Las fechas de depósito son públicas. Solo la apertura revela la autoría y el texto.
    guest = client()
    path = f"/p/{project.pk}/"
    for row in deposits:
        check.assertFalse(has_public_activity(project.pk, project.root_id, row.actor_id,
                                              until=opening.sequence - 1))
        early = visit_network(guest, path, vista="red", pregunta="P1", corte=row.sequence)
        check.assertNotIn(row.data["general_objective"], early)
        check.assertFalse(list(elements(early, id=f"actividad-{row.sequence}")))
    visible = visit_network(guest, path, vista="red", pregunta="P1", corte=opening.sequence)
    check.assertCountEqual(timeline_ids(visible), [f"actividad-{n}" for n in opening.data["sequences"]])
    eight, nine = network_sample(project)
    rows = timeline(project.pk)
    opening = opening.sequence

    visit = partial(visit_network, guest, path)
    params = dict(vista="red", pregunta="P1", desde=opening)
    small = visit(**params, corte=eight)
    svg = one(small, "svg", **{"class": "social"})
    check.assertEqual(len(list(elements(svg, "a", **{"class": "vertex"}))), 8)
    dense = visit(**params, corte=nine)
    cards = list(elements(dense, "a", **{"class": "community"}))
    check.assertEqual(len(cards), 3)
    for card in cards:
        one(card, "svg", **{"class": "community-graph"})
    # Dos comunidades conectadas y un conjunto de autores sin relaciones entre sí.
    isolated, = [card for card in cards if "Sin vínculos" in card]
    check.assertFalse(any(elements(isolated, "path", **{"class": "trace"})))
    alone = visit(href(isolated))
    check.assertEqual(len(list(elements(alone, "a", **{"class": "vertex"}))), 4)
    check.assertFalse(any(elements(alone, "a", **{"class": "bond"})))
    check.assertIn("Faro", one(alone, "ol", **{"class": "activity"}))

    # El mismo origen se conserva en cada versión sin contar cinco veces a Vega.
    global_params = dict(params, alcance="proyecto", pregunta="P23", corte=nine, buscar="P")
    whole = visit(**global_params)
    check.assertEqual(len(list(elements(one(whole, "ul", **{"class": "inline roster"}), "a"))), 9)
    check.assertEqual(len(list(elements(one(whole, "ol", **{"class": "activity"}), "li"))), 23)
    part, = [card for card in elements(whole, "a", **{"class": "community"}) if "Vega" in card]
    group = visit(href(part))
    svg = one(group, "svg", **{"class": "social"})
    line = one(svg, "a", **{"class": "bond"})
    check.assertIn("5 respuestas", line)
    vertex = one(svg, "a", **{"aria-label": "Vega"})
    actor = visit(href(vertex))
    pair = one(one(actor, id="seleccion-red"), "a", **{"href": href(line)})
    detail = visit(href(pair))
    # Del aporte hacia el vínculo que lo conecta con el original.
    check.assertIn(href(pair), [href(a) for a in elements(group, "a", **{"class": "network-edge"})])
    activity = one(detail, "ol", **{"class": "activity"})
    check.assertEqual(len(list(elements(activity, "li"))), 10)
    urls = [href(a) for a in elements(activity, "a") if "#comentario-" in href(a)]
    other = next(url for url in urls if query(url).get("pregunta") == ["P17"])
    check.assertIn("Boletín mensual", activity)
    remote = visit(other)
    check.assertIn("Incluir el periodo", one(remote, id=urlsplit(other).fragment))
    position = query(href(part))
    check_position(actor, path, dict(position, agente=[agent_mark("Vega")["key"]]))
    selected = dict(position, vinculo=query(href(line))["vinculo"])
    check_position(detail, path, selected)
    check_position(remote, path, dict(selected, pregunta=["P17"]))
    check_group_links(path, global_params, rows)
    # Retornos por los enlaces reales y cambio de idioma.
    back, = [a for a in elements(one(detail, id="seleccion-red"), "a") if "Volver al grupo" in a]
    check.assertEqual(query(href(back)), query(href(part)))
    previous, = [a for a in elements(one(visit(href(back)), id="red"), "a") if "Ver todos los grupos" in a]
    check.assertEqual(query(href(previous)), {k: [str(v)] for k, v in global_params.items()})
    check.assertIn("Interaction groups", visit(href(previous), lang="en"))
    english = visit(href(pair), lang="en")
    check.assertIn("Back to the group", english)
    check.assertIn("Connection details", english)
    check.assertEqual(query(language_destination(english)), query(href(pair)))
    # Intervención de canal desde otra pregunta y acceso a su evidencia.
    contribution = rows.get(kind="channel.contribution")
    sol = visit(**global_params, agente=agent_mark("demo-A")["key"])
    example = one(sol, id=f"actividad-{contribution.sequence}")
    check.assertIn("Catálogo ficticio del campus, 2029", example)
    target = next(href(a) for a in elements(example, "a") if
                  href(a).endswith(f"#publicacion-{contribution.sequence}"))
    check.assertEqual(query(target), dict(query(language_destination(sol)), pregunta=["P1"]))
    check.assertIn("12 euros", one(visit(target), id=f"publicacion-{contribution.sequence}"))

    filtered = visit(**dict(global_params, buscar="P17"))
    red = one(filtered, id="red")
    check.assertNotIn("Faro", red)
    check.assertEqual(len(list(elements(one(red, "ol", **{"class": "activity"}), "li"))), 3)
    no_matches = one(visit(**dict(global_params, buscar="inexistente")), id="red")
    check.assertNotIn("Vega", no_matches)
    check.assertIn("No hay intervenciones públicas", no_matches)
    empty = one(visit(lang="en", **dict(global_params, buscar="inexistente")), id="red")
    check.assertIn("No public activity for the selected questions and period.", empty)
    # Antes de la apertura, ni una selección obsoleta ni un inicio posterior revelan a sus autores.
    for since in ("", opening):
        secret = visit(**dict(global_params, corte=opening - 1, desde=since, grupo=position["grupo"][0],
                              agente=agent_mark("Vega")["key"]))
        check.assertNotIn("desde", query(language_destination(secret)))
        for token in ("Vega", "Lira", "Atlas", position["grupo"][0], agent_mark("Vega")["key"]):
            check.assertNotIn(token, str(secret))
    for invalid in (dict(grupo=["uno", "dos"]), dict(alcance="privado"), dict(paggrupos=[1, 2]),
                    dict(pagaportes=[1, 2])):
        check.assertEqual(guest.get(path, dict(params, **invalid)).status_code, 404)
    bridge = connect_groups(project)
    for lang in ("es", "en"):
        overview = visit(**dict(global_params, corte=bridge), lang=lang)
        plot = one(overview, id="plano-grupos")
        bridge_path = one(plot, "path", **{"class": "group-bridge"})
        check.assertIn("1 ↔", bridge_path)
        check.assertIn("2 ·", bridge_path)
        check.assertIn("Vínculos 1" if lang == "es" else "Connections 1", bridge_path)
        phrase = "Vega objetó el aporte de Sol." if lang == "es" else "Vega objected to Sol’s contribution."
        check.assertIn(phrase, one(overview, "a", **{"class": "exchange-link"}))
        previous_plot = one(visit(**global_params, lang=lang), id="plano-grupos")
        check.assertFalse(any(elements(previous_plot, "path", **{"class": "group-bridge"})))
        # Mapa → comunidad → perfil → conversación y aporte citado, siempre en el mismo corte.
        card, = [a for a in elements(overview, "a", **{"class": "community"}) if "Vega" in a]
        link = one(plot, "a", href=href(card))
        group = visit(href(link), lang)
        profile_url = href(one(group, "a", **{"class": "vertex", "aria-label": "Vega"}))
        profile = visit(profile_url, lang)
        event = one(profile, id=f"actividad-{bridge}")
        for step in (bridge, contribution.sequence):
            url, = [href(a) for a in elements(event, "a") if href(a).endswith(f"#publicacion-{step}")]
            original = visit(url, lang)
            check_position(original, path, dict(query(profile_url), pregunta=["P1"]))
            check.assertIn(rows.get(sequence=step).reason, one(original, id=f"publicacion-{step}"))
    print("8 a 9 agentes · 5 preguntas · 23 intervenciones · 2 idiomas")
    check_homonyms(project, global_params, bridge, contribution)


def check_homonyms(project, params, bridge, contribution):
    """Seguir por clave dos Vega y Sol/SOL. Ni una cita propia ni el alias crean un puente."""
    from servidor.investigacion.red import agent_mark

    own, other = add_homonyms(project)
    path = f"/p/{project.pk}/"
    params = dict(params, corte=other["sequence"])
    base = {k: [str(v)] for k, v in params.items()}
    vega, sol, alone, last = [agent_mark(who)["key"] for who in ("Vega", "demo-A", "vega-3", "sol-1")]
    for lang in ("es", "en"):
        guest = client()
        visit = partial(visit_network, guest, path, lang=lang)
        overview = visit(**params)
        plot = one(overview, id="plano-grupos")
        one(plot, "path", **{"class": "group-bridge"})
        panel = one(overview, "details", **{"class": "group-connections"})
        pair = one(panel, "a", **{"class": "exchange-link"})
        check.assertEqual(query(href(pair))["vinculo"], [vega + "-" + sol])
        check.assertIn("Vega · " + vega[:6], pair)
        check.assertIn("Sol · " + sol[:6], pair)
        detail = visit(href(pair))
        check_position(detail, path, query(href(pair)))
        check.assertEqual(timeline_ids(detail), [f"actividad-{n}" for n in (bridge, contribution.sequence)])
        for key, name in ((vega, "Vega"), (sol, "Sol"), (alone, "Vega"), (last, "SOL")):
            label = name + " · " + key[:6]
            node, preview = preview_member(overview, key)
            check.assertEqual((preview["label"], preview["reference"]), (label, key[:6]))
            group = query(href(node))["grupo"]
            check.assertEqual(query(href(node)), dict(base, grupo=group))
            one(overview, "a", **{"class": "community", "href": href(node)})
            members = visit(href(node))
            vertex = agent_link(members, "vertex", key)
            check.assertEqual(dict(vertex.attributes)["aria-label"], label)
            profile = visit(href(vertex))
            current = dict(base, grupo=group, agente=[key])
            check_position(profile, path, current)
            roster = one(profile, "ul", **{"class": "inline roster"})
            check.assertEqual(href(one(roster, "a", **{"aria-current": "true"})), href(vertex))
            check.assertIn(label, one(profile, id="seleccion-red"))
            ids = timeline_ids(profile)
            if key in (alone, last):
                check.assertFalse(any(elements(members, "a", **{"class": "bond"})))
                expected = [own["sequence"], own["message_sequence"]] if key == alone else [other["sequence"]]
                check.assertEqual(ids, [f"actividad-{n}" for n in expected])
                check.assertNotIn(f"actividad-{bridge}", timeline_ids(members))
                check.assertIn("Este agente no intercambió" if lang == "es" else "This agent exchanged no",
                               one(profile, id="seleccion-red"))
            else:
                check.assertIn(f"actividad-{bridge}", ids)
                check.assertNotIn(f"actividad-{own['sequence']}", ids)
            if key not in (vega, alone):
                continue
            number = bridge if key == vega else own["sequence"]
            event = one(profile, id=f"actividad-{number}")
            check.assertIn(label, one(event, "a", **{"class": "network-author"}))
            target = contribution.sequence if key == vega else own["message_sequence"]
            for seq in (number, target):
                url, = [href(a) for a in elements(event, "a") if href(a).endswith(f"#publicacion-{seq}")]
                original = visit(url)
                check_position(original, path, dict(current, pregunta=["P1"]))
                post = one(original, id=f"publicacion-{seq}")
                if seq == number:
                    check.assertIn(label, one(post, "a", **{"class": "speaker"}))
                if seq == own["sequence"]:
                    check.assertIn(own["body"], one(post, "p", lang="en", **{"class": "post-text"}))
                    check.assertIn("Catálogo ficticio del campus, 2029", event)
            back = one(one(profile, id="seleccion-red"), "a", **{"class": "link"})
            check.assertEqual(href(back), href(node))
        # Al acortar el periodo, el homónimo anterior ya no participa, pero sigue siendo distinguible.
        short = visit(**dict(params, desde=other["sequence"]), agente=last)
        check.assertEqual(timeline_ids(short), [f"actividad-{other['sequence']}"])
        check.assertIn("SOL · " + last[:6], one(short, id="seleccion-red"))
        check.assertNotIn(sol, str(one(short, id="red")))
        # El corte anterior a los dos homónimos no puede anticipar sus nombres ni referencias.
        old = visit(**dict(params, corte=bridge))
        check.assertNotIn(alone, str(old))
        check.assertNotIn(last, str(old))
        check.assertEqual(preview_member(old, vega)[1]["label"], "Vega")
        translated = parse_html(switch_language(guest, short, "en" if lang == "es" else "es"))
        check_position(translated, path, query(language_destination(short)))
        check.assertEqual(timeline_ids(translated), timeline_ids(short))
    print("2 Vega · Sol y SOL · conversación, aporte propio y vínculo entre grupos")


def check_scale(admin):
    from servidor.investigacion.navegacion import navigation
    from servidor.investigacion.red import _communities, _diagram, _group_map, _project_events, _window, agent_mark

    data = [dict(**agent_mark(f"agente-{i}"), name=str(i), label=str(i)) for i in range(2000)]
    links = []

    def connect(i, j, strength):
        links.append(dict(start=data[i], end=data[j], count=strength))

    # Las 500 comunidades están unidas por puentes débiles. Un simple
    # cálculo de componentes conexas mostraría un único grupo de 2.000.
    for start in range(0, len(data), 4):
        for i in range(start, start + 4):
            for j in range(i + 1, start + 4):
                connect(i, j, 8)
        if start:
            connect(start - 1, start, 1)
    groups = _communities(data, links)
    check.assertEqual(len(groups), 500)
    overview = _group_map(groups, links)
    check.assertEqual(len(overview["bridges"]), 499)
    check.assertEqual(len({(p["x"], p["y"]) for p in overview["nodes"]}), 500)
    check.assertEqual(sum(b["count"] for b in overview["bridges"]), 499)
    check.assertEqual(list(groups), list(_communities(data[::-1], links[::-1])))
    for group in groups.values():
        check.assertEqual((len(group["members"]), group["internal"]), (4, 6))
    bridge = links[12]
    keys = (bridge["start"]["group"], bridge["end"]["group"])
    check.assertNotEqual(*keys)
    for key in keys:
        group = groups[key]
        check.assertIn(bridge, group["links"])
        check.assertIn(bridge, _diagram(group, [bridge["start"], bridge["end"]])[1])
    links.clear()
    for i in range(1, len(data)):
        connect(0, i, 1)
    group, = _communities(data, links).values()
    nodes, drawn = _diagram(group, [data[-1]])
    check.assertEqual((len(nodes), len(drawn)), (8, 7))
    check.assertIn(data[-1], nodes)
    alone, = _communities(data, []).values()
    check.assertTrue(alone["isolated"])
    check.assertEqual(len(alone["members"]), 2000)
    last = alone["members"][-1]
    nodes, drawn = _diagram(alone, [last])
    check.assertEqual((len(nodes), drawn), (8, []))
    check.assertIn(last, nodes)
    for raw in ("0", "-1", "12.3", "５", "9" * 30, "85"):
        page = _window(alone["members"], "pagagentes", {}, {"pagagentes": raw}, selected=last)
        check.assertEqual(page, alone["members"][:24])

    # El tamaño del proyecto no multiplica las lecturas de canal y ronda.
    project = build(admin, 500)
    path = f"/p/{project.pk}/"
    args = dict(vista="red", alcance="proyecto", pregunta="P1", buscar="P")
    context = navigation(project, args)
    with CaptureQueriesContext(connection) as queries:
        all_events = _project_events(project.pk, context["rows"], context["cut"])
    check.assertEqual(len(queries), 1)
    check.assertEqual(len(all_events), 1000)
    args.update(corte=str(context["cut"]), desde=str(all_events[0]["sequence"]))
    guest = client()
    page = guest.get(path, args)
    check.assertEqual(page.status_code, 200)
    check.assertLess(len(page.content), 225000)
    doc = parse_html(page.content.decode())
    check.assertLess(len(list(elements(one(doc, id="desde"), "option"))), 65)
    timeline = one(doc, "ol", **{"class": "activity"})
    check.assertEqual(len(list(elements(timeline, "li"))), 24)
    base = {k: [v] for k, v in args.items()}
    next_url = next(href(a) for a in elements(doc, "a") if query(href(a)).get("pagaportes") == ["2"])
    check.assertEqual(query(next_url), dict(base, pagaportes=["2"]))
    other = visit_network(guest, path, next_url)
    check_position(other, path, query(next_url))
    check.assertTrue(set(timeline_ids(doc)).isdisjoint(timeline_ids(other)))
    # Al abrir el grupo comienza otra cronología. Paginar dentro de ella sí mantiene el grupo.
    card = href(one(other, "a", **{"class": "community"}))
    group = dict(base, grupo=query(card)["grupo"])
    check.assertEqual(query(card), group)

    def turn(current, number, lang):
        url = next(href(a) for a in elements(current, "a") if query(href(a)).get("pagaportes") == [number])
        check.assertEqual((query(url), urlsplit(url).fragment), (dict(group, pagaportes=[number]), "cronologia"))
        return visit_network(guest, path, url, lang)

    first = visit_network(guest, path, card)
    check_position(first, path, group)
    second = turn(first, "2", "es")
    check.assertEqual(timeline_ids(second), timeline_ids(other))
    english = parse_html(switch_language(guest, second, "en"))
    check_position(english, path, dict(group, pagaportes=["2"]))
    heading = one(english, "div", **{"class": "group-heading inline tools"})
    check.assertEqual(query(href(one(heading, "a", **{"class": "link"}))), base)
    returned = turn(english, "1", "en")
    check_position(returned, path, group)
    check.assertEqual(timeline_ids(returned), timeline_ids(doc))
    print("2.000 agentes · 500 comunidades · 1 consulta de actividad")
    check_network_pages(project, admin)


def check_joint_review():
    """Una lectura parcial de la revisión no recorta el historial de los demás agentes."""
    from servidor.investigacion.red import _communities, _group_map, _participants, _selection

    from django.template.loader import render_to_string
    from django.utils.translation import override

    def run(names, authors=("sol-a", "sol-b", "revisor")):
        events = [dict(origin=n, sequence=n, who=who, alias=name, body=f"Texto {n}",
                       action="dispute.review" if n == 3 else "dispute.objection",
                       targets=[1, 2] if n == 3 else [], anchor=f"publicacion-{n}",
                       dispute=None, language="es", objectives=[], evidence=[], source_id=None, objection=None)
                  for n, (who, name) in enumerate(zip(authors, names, strict=True), 1)]
        return _participants(events, None)

    participants = run(("Sol", "sol", "SOL"))
    period, actors, links = participants
    check.assertEqual(len({a["label"].casefold() for a in actors.values()}), 3)
    groups = _communities(list(actors.values()), links)
    for link in links:
        steps, _, _ = _selection(period, links, None, link, None)
        check.assertEqual([r["actor"]["key"] for r in steps[-1]["recipients"]], [link["end"]["key"]])
    check.assertEqual([r["sequence"] for r in period[-1]["recipients"]], [1, 2])
    _, renamed, again = run(("Brisa del norte", "Brisa del sur", "Luna"))
    check.assertEqual(list(groups), list(_communities(list(renamed.values()), again)))
    check.assertEqual(renamed["revisor"]["label"], "Luna")
    for who in ("sol-a", "sol-b"):
        check.assertIn(renamed[who]["reference"], renamed[who]["label"])

    def overview(parts, sample):
        period, actors, links = sample
        teams = {}
        for number, names in enumerate(parts, 1):
            key = str(number)
            members = [actors[name] for name in names]
            for actor in members:
                actor["group"] = key
            teams[key] = dict(key=key, number=number, page=None, members=members)
        return _group_map(teams, links, period)

    bridge, = overview((("sol-a", "sol-b"), ("revisor",)), participants)["bridges"]
    check.assertEqual(bridge["actions"], {"dispute.review": 1})
    check.assertCountEqual([e["link"] for e in bridge["exchanges"]], [e["key"] for e in links])
    check.assertCountEqual([e["entry_id"] for e in bridge["exchanges"]], ["intercambio-3-1", "intercambio-3-2"])
    # Los mismos destinatarios en dos grupos distintos requieren dos saltos, aun con igual alias.
    separate = overview((("revisor",), ("sol-b",), ("sol-a",)), participants)
    # La firma del primer original no sustituye a la del segundo si cambió el alias.
    changed_alias = run(("Sol", "Bruma", "Luna"), ("sol-a", "sol-a", "revisor"))
    together = overview((("revisor",), ("sol-a",)), changed_alias)
    check.assertEqual(together["bridges"][0]["actions"], {"dispute.review": 1})
    for lang in ("es", "en"):
        with override(lang):
            doc = parse_html(render_to_string("portal/mapa_grupos.html", dict(overview=separate, network_query={})))
            joint = parse_html(render_to_string("portal/mapa_grupos.html", dict(overview=together, network_query={})))
        check_bridge_access(doc)
        check.assertCountEqual([href(a) for a in elements(doc, "a", **{"class": "bridge-link"})],
                               ["#intercambio-3-1", "#intercambio-3-2"])
        check_bridge_access(joint)
        one(joint, "a", **{"class": "exchange-link"})
        for n, label in enumerate(("Sol", "Bruma"), 1):
            original = one(joint, "a", href=f"#publicacion-{n}", **{"class": "exchange-original"})
            check.assertIn(f"#{n} · {label}", original)


def check_network_pages(project, admin):
    """Extremos, cambios de selección y páginas independientes con las plantillas reales."""
    from pruebas.red_sintetica import populate
    from servidor.investigacion.grafo import reopen
    from servidor.investigacion.history import record_version
    from servidor.investigacion.red import agent_mark
    from servidor.telemetria.models import QuestionEvent

    sample = populate(project)
    # Cuando se lea el corte de la muestra, P23 ya tendrá una versión posterior.
    previous = QuestionEvent.objects.get(project_id=project.pk, question_id="P23")
    newer = record_version(project_id=project.pk, event_id="medicion-p23-v2", question_id="P23", version=2,
                           text="¿Cuánto cuesta la nueva muestra?", author_id="Sol", origin="Ensayo",
                           reason="Nuevo periodo", rule_id="muestra", rule_version=1)
    revision = reopen(project.pk, user=admin, previous_event=previous.pk, event_id=newer.pk, reason="Otra medida")
    path = f"/p/{project.pk}/"
    guest = client()
    visit = partial(visit_network, guest, path)
    params = dict(vista="red", alcance="proyecto", pregunta="P23", buscar="P",
                  corte=sample["cut"], desde=sample["since"])
    base = {k: [str(v)] for k, v in params.items()}
    with CaptureQueriesContext(connection) as start:
        first = visit(**params)
    star = next(elements(first, "a", **{"class": "community"}))
    check.assertIn("51 agentes", star)
    check.assertIn(sample["center"][:6], star)
    check.assertEqual(list(network_pages(first, "grupos-red", "paggrupos")), [2])
    with CaptureQueriesContext(connection) as end:
        last = visit(**params, paggrupos=84, pagagentes=84, pagvinculos=44, pagaportes=42)
    check.assertEqual(len(end), len(start))
    position = dict(base, paggrupos=["84"], pagagentes=["84"], pagvinculos=["44"], pagaportes=["42"])
    check_position(last, path, position)
    check.assertEqual(list(network_pages(last, "grupos-red", "paggrupos")), [83])
    check.assertEqual(list(network_pages(last, "agentes-red", "pagagentes")), [83])
    check.assertEqual(list(network_pages(last, "vinculos-red", "pagvinculos")), [43])
    check.assertEqual(list(network_pages(last, "cronologia", "pagaportes")), [41])
    check.assertEqual(timeline_ids(last), [f"actividad-{n}" for n in reversed(sample["events"][:17])])
    english = parse_html(switch_language(guest, last, "en"))
    check_position(english, path, position)
    check.assertIn("Page 42 of 42", english)
    check.assertEqual(timeline_ids(english), timeline_ids(last))
    cards = [href(a) for a in elements(english, "a", **{"class": "community"})]
    # El plano global incluye incluso los grupos que no caben en la página actual.
    nodes = [href(a) for a in elements(one(first, id="plano-grupos"), "a", **{"class": "group-node"})]
    check.assertEqual(len(set(nodes)), 501)
    check.assertEqual(nodes[-3:], cards)
    for index, url in enumerate(nodes):
        position = query(url)
        check.assertEqual(urlsplit(url).fragment, "red")
        check.assertEqual(position.pop("paggrupos", ["1"]), [str(index // 6 + 1)])
        check.assertEqual(len(position.pop("grupo")), 1)
        check.assertEqual(position, base)
    check.assertNotIn("¿Cuánto cuesta la nueva muestra?", first)
    check.assertNotIn("¿Cuánto cuesta la nueva muestra?", english)
    check.assertEqual(cards, [href(a) for a in elements(last, "a", **{"class": "community"})])
    check.assertEqual(len(cards), 3)

    # Sin la cita, el objetor de este trío quedaría aislado en el periodo.
    trio = visit(cards[0], lang="en")
    check.assertEqual(len(list(elements(trio, "a", **{"class": "vertex"}))), 3)
    citation = one(trio, "path", **{"stroke-dasharray": "6 4"})
    check.assertIn(("class", "trace"), citation.attributes)
    bonds = one(trio, "ul", **{"class": "bonds"})
    check.assertIn("1 citation", bonds)
    check.assertIn("1 reply", bonds)
    review = one(one(trio, "ol", **{"class": "activity"}), "li")
    check.assertIn("Original posted before this period", review)
    cited = next(href(a) for a in elements(review, "a") if "View cited objection" in a)
    original = visit(urljoin(urljoin(path, cards[0]), cited), lang="en")
    post = one(original, id=urlsplit(cited).fragment)
    check.assertIn(("lang", "es"), one(post, "p", **{"class": "post-text"}).attributes)

    # La página global 84 se recupera al salir. Dentro del grupo hay 19 páginas.
    alone = visit(cards[-1], lang="en")
    group = dict(base, paggrupos=["84"], grupo=query(cards[-1])["grupo"])
    check_position(alone, path, group)
    check.assertIn("No connections", alone)
    check.assertIn("Page 1 of 19", alone)
    check.assertEqual(len(list(elements(alone, "a", **{"class": "vertex"}))), 8)
    check.assertFalse(any(elements(alone, "a", **{"class": "bond"})))
    second = visit(network_pages(alone, "agentes-red", "pagagentes")[2], lang="en")
    author = href(next(elements(second, "a", **{"class": "network-author"})))
    key, = query(author)["agente"]
    check.assertIn(key, sample["isolated"])
    selected = visit(author, lang="en")
    page = sorted(sample["isolated"]).index(key) // 24 + 1
    check.assertGreater(page, 2)
    check_position(selected, path, dict(group, agente=[key], pagagentes=[str(page)]))
    # Un enlace desde otra página puede traer un paggrupos anterior. El retorno
    # del perfil debe apuntar a la página de la tarjeta que contiene al agente.
    direct = visit(**params, agente=key, paggrupos=2, lang="en")
    check_position(direct, path, dict(group, agente=[key], pagagentes=[str(page)]))
    check.assertEqual(timeline_ids(direct), timeline_ids(selected))
    roster = one(selected, "ul", **{"class": "inline roster"})
    marked = one(roster, "a", **{"aria-current": "true"})
    vertex = one(selected, "a", **{"class": "vertex", "aria-current": "true"})
    check.assertEqual(href(marked), href(vertex))
    check.assertEqual(marked.children[0], dict(vertex.attributes)["aria-label"])
    copied = "Sol · " + agent_mark("agente-2")["key"][:6]
    check.assertEqual(marked.children[0], copied + " · " + key[:6])
    back = href(one(one(selected, "div", **{"class": "group-heading inline tools"}), "a", **{"class": "link"}))
    check.assertEqual(query(back), dict(base, paggrupos=["84"]))
    check.assertIn(cards[-1], [href(a) for a in elements(visit(back, lang="en"), "a", **{"class": "community"})])
    period = one(alone, "form", **{"class": "period"})
    fields = [dict(el.attributes) for el in elements(period, "input", type="hidden")]
    changed = visit(**{f["name"]: f["value"] for f in fields}, desde=sample["cut"], lang="en")
    check.assertNotIn("grupo", query(language_destination(changed)))
    one(one(changed, id="red"), "p", role="status")
    check.assertEqual(timeline_ids(changed), [f"actividad-{sample['cut']}"])

    # Desde Colaboraciones, centrar el vínculo sin mover la página de agentes.
    profile = visit(**params, agente=sample["center"], pagagentes=2, pagvinculos=2, pagpares=3,
                    pagaportes=2, lang="en")
    panel = one(profile, id="seleccion-red")
    pair = next(href(a) for a in elements(panel, "a") if "vinculo" in query(href(a)))
    edge = visit(pair, lang="en")
    expected = dict(base, grupo=query(href(star))["grupo"], vinculo=query(pair)["vinculo"], pagagentes=["2"])
    check_position(edge, path, dict(expected, pagvinculos=["3"]))
    current = one(one(edge, "ul", **{"class": "bonds"}), "a", **{"aria-current": "true"})
    check.assertEqual(href(current), pair)
    for n in (2, 1):
        edge = visit(network_pages(edge, "vinculos-red", "pagvinculos")[n], lang="en")
        check_position(edge, path, dict(expected, pagvinculos=[str(n)]))
    spanish = parse_html(switch_language(guest, edge, "es"))
    check_position(spanish, path, dict(expected, pagvinculos=["1"]))
    check.assertIn("Página 1 de 3", spanish)
    check.assertEqual(timeline_ids(spanish), timeline_ids(edge))
    latest = visit(**dict(params, corte=revision.sequence), pagaportes=2)
    translated = parse_html(switch_language(guest, latest, "en"))
    check_position(translated, path, dict(base, corte=[str(revision.sequence)], pagaportes=["2"]), version=2)
    check.assertEqual(timeline_ids(translated), timeline_ids(latest))


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    check_joint_review()
    project, admin = network_project()
    if "--vinculos" in sys.argv:
        check_group_exchanges(project)
        check_long_exchanges()
        check_namesake_exchanges()
    else:
        check_bridge_directions()
        check_project(project)
        check_scale(admin)
