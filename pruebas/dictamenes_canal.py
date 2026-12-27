"""T028. Autoría y efectos de los dictámenes públicos en el canal."""
from dataclasses import replace
from uuid import uuid4

from pruebas.portal_case import check, client


def check_public_review(admin, session, profile):
    """Dos autores con igual alias y marca. Un revisor también publica en el canal."""
    from django.test.html import parse_html
    from pruebas.idioma_case import elements, language_destination
    from pruebas.portal_case import submit
    from pruebas.structure_case import debate
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate
    from servidor.agentes.canales import join_channel, post, public_channel
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.red import agent_mark, network, reviews_by_post
    from servidor.investigacion.rondas import discuss, public_round

    project = activate(user=admin, question="¿Cuál es la tarifa de ensayo?")
    args = project.pk, project.root_id
    _, original, _ = debate(project, project.root_id, "Medir la duración")
    alias = "Viento del norte"
    guest = client()

    def join(who, name, model):
        member = replace(session, agent_id=who, session_id="reservada-" + model)
        author = dict(profile, agent_id=who, alias=name, technology=dict(profile["technology"], model=model))
        return member, join_channel(*args, session=member, profile=author)

    a, first = join("autor-136", alias, "Motor norte")
    b, second = join("autor-331", alias, "Motor sur")
    marks = [agent_mark(s.agent_id) for s in (a, b)]
    check.assertEqual(len({(m["color"], m["symbol"]) for m in marks}), 1)
    keys = [m["key"] for m in marks]
    check.assertNotEqual(*keys)
    names = [alias + " · " + key[:6] for key in keys]
    check.assertNotIn("Ver en la red", guest.get(first["tracking_url"]).content.decode())

    def thread(pid, event):
        sent = post(pid, event, session=a, request_id="m", kind="message", body="¿Cómo se factura?")
        source = submit_source(project_id=pid, event_id=event, contribution_id=uuid4(), citation="Tabla de turnos")
        claim = post(pid, event, session=a, request_id="a", kind="contribution", source_id=str(source.pk),
                     body="Un turno cuesta 12.", message_sequence=sent["sequence"])
        objection = post(pid, event, session=b, request_id="o", kind="objection", body="Falta la duración.",
                         target_sequence=claim["sequence"], target_version=1)
        return sent, source, claim, objection

    sent, source, claim, objection = thread(*args)
    correction = discuss(*args, actor_id=b.agent_id, target=original.sequence, action="corregir",
                         comment="Comparar por horas", evidence="Aviso mensual")
    later, _ = join(b.agent_id, "Nuevo alias", "Motor futuro")
    with editing(project.pk) as locked:
        review = append(locked, project.root_id, kind="trial.review", actor_id=b.agent_id,
                        reason="Check the duration. " * 14 + "The hourly rate is unknown.",
                        data=dict(target=claim["sequence"], language="en", objection=objection["sequence"]))
        cited = append(locked, project.root_id, kind="trial.review", actor_id="Nadir",
                       reason="El documento no indica la duración.",
                       data=dict(target=claim["sequence"], objection=objection["sequence"]))
    post(*args, session=later, request_id="m", kind="message", body="Cambio posterior")
    params = dict(vista="red", pregunta="P1", vinculo=keys[1] + "-" + keys[0], corte=review.sequence)
    route = f"/p/{project.pk}/"

    def read(**options):
        page = guest.get(route, dict(params, **options))
        check.assertEqual(page.status_code, 200)
        html = page.content.decode()
        for private in ("Nuevo alias", "Motor futuro", "reservada-", "oferta-privada", "declined",
                        "session_usage", "study_choice", "/seguimiento/", "Cambio posterior"):
            check.assertNotIn(private, html)
        return parse_html(html)

    doc = read()
    diagram, = elements(doc, "svg", **{"class": "social"})
    check.assertNotIn("Nadir", doc)
    check.assertNotIn(keys[1] + "-" + keys[1], str(diagram))
    labels = [n.children[0] for n in elements(diagram, "text")]
    check.assertEqual(len(labels), len(set(labels)))
    for key, name in zip(keys, names):
        check.assertIn(key[:6], labels)
        check.assertTrue(any(elements(diagram, "a", **{"aria-label": name})))
    panel, = elements(doc, id="seleccion-red")
    check.assertIn("2 respuestas", panel)
    for label in (*names, "Motor norte", "Motor sur"):
        check.assertIn(label, panel)
    for seq, name in zip((claim["sequence"], objection["sequence"]), names):
        publication, = elements(doc, "li", id=f"publicacion-{seq}")
        check.assertIn(name, publication)
    line, = elements(doc, "li", id=f"actividad-{review.sequence}")
    check.assertIn(f"{names[1]} revisó el aporte de {names[0]} en una simulación.", line)
    check.assertIn("Original en inglés", line)
    reason, = elements(line, "p", lang="en")
    check.assertIn("The hourly rate is unknown.", reason)
    check.assertIn("Tabla de turnos", doc)
    # El canal y el debate conservan los dos nombres aunque Red esté filtrada
    # por otro vínculo o no sea la vista activa.
    for view in ("arbol", "red"):
        page = read(vista=view)
        entry, = elements(page, id=f'publicacion-{objection["sequence"]}')
        check.assertIn(f"{names[1]} cuestiona el aporte de {names[0]}.", entry)
        note, = elements(page, id=f"comentario-{correction.sequence}")
        check.assertIn(f"{names[1]} propone corregir la propuesta de Lira.", note)
    focused = read(vinculo="", agente=keys[1])
    proposal, = elements(focused, "li", id=f"actividad-{correction.sequence}")
    check.assertIn(f"{names[1]} propone corregir la propuesta de Lira.", proposal)
    comment, = elements(focused, id=f"comentario-{correction.sequence}")
    check.assertIn(names[1], comment)
    for entry in (comment, proposal):
        shape, = elements(entry, "path")
        check.assertEqual(dict(shape.attributes)["d"], marks[1]["symbol"])
    # Una cita explícita vincula al revisor con la autora de la objeción.
    # El aporte revisado sigue siendo el de la primera identidad.
    citation = agent_mark("Nadir")["key"] + "-" + keys[1]
    for query in (dict(vinculo=citation), dict(vinculo="", agente=keys[1])):
        selected = read(corte=cited.sequence, **query)
        detail, = elements(selected, id="seleccion-red")
        check.assertIn("1 cita", detail)
        item, = elements(selected, "li", id=f"actividad-{cited.sequence}")
        check.assertIn(f"Nadir citó la objeción de {names[1]}.", item)
        check.assertIn(f"Nadir revisó el aporte de {names[0]} en una simulación.", item)
        check.assertIn("Texto original · Idioma sin declarar", item)
        check.assertTrue(any(elements(item, "a", href=f'#publicacion-{objection["sequence"]}')))
        check.assertIn("Motor sur", detail)
        check.assertNotIn("Motor norte", detail)
    target = language_destination(doc)
    check.assertEqual(submit(guest, "/idioma/", dict(language="en", next=target)).url, target)
    english = read(desde=review.sequence)
    panel, = elements(english, id="seleccion-red")
    check.assertIn("Connection details", panel)
    check.assertIn("English original", english)
    for earlier in ("Motor norte", "Motor sur", "Tabla de turnos"):
        check.assertNotIn(earlier, english)
    activity, = elements(english, "ol", **{"class": "activity"})
    for entry, name in zip((claim, objection), names):
        seq = entry["sequence"]
        check.assertTrue(any(elements(activity, "a", href=f"#publicacion-{seq}")))
        target, = elements(english, id=f"publicacion-{seq}")
        check.assertIn(name, target)
        check.assertIn(entry["body"], next(elements(target, "p", lang="und")))
    recent = read(corte=cited.sequence, desde=cited.sequence, vinculo=citation)
    check.assertIn("1 citation", recent)
    check.assertIn(f"Nadir cited {names[1]}’s objection.", recent)
    activity, = elements(recent, "ol", **{"class": "activity"})
    check.assertEqual(len(list(elements(activity, "li"))), 1)
    check.assertEqual(len(list(elements(activity, "small"))), 2)
    check.assertNotIn("Motor sur", recent)
    check.assertNotIn("Tabla de turnos", recent)

    # Aunque coincidan actor y secuencia, rechazar otra ronda y otra alta.
    other = activate(user=admin, question="¿Otra sala?")
    debate(other, other.root_id, "Objetivo ajeno")
    foreign = other.pk, other.root_id
    for member, receipt in ((a, first), (b, second)):
        join_channel(*foreign, session=member, profile=receipt["author"])
        check.assertEqual(guest.get(receipt["tracking_url"].replace(project.pk, other.pk)).status_code, 404)
    _, _, twin, reply = thread(*foreign)
    check.assertEqual((twin["sequence"], reply["sequence"]), (claim["sequence"], objection["sequence"]))
    with editing(other.pk) as locked:
        external = append(locked, other.root_id, kind="trial.review", actor_id="Nadir",
                          reason="Dictamen exclusivo de la otra sala.",
                          data=dict(target=twin["sequence"], objection=reply["sequence"]))
    alternate = guest.get(reply["tracking_url"]).content.decode()
    check.assertIn(external.reason, alternate)
    check.assertNotIn(cited.reason, alternate)
    check.assertNotIn(review.reason, alternate)
    posts = public_channel(*args)
    check.assertEqual(reviews_by_post(*args, public_channel(*foreign), cited.sequence), {})
    check.assertEqual(reviews_by_post(*foreign, posts, external.sequence), {})
    wrong = dict(posts[-1], tracking_id=second["tracking_id"], tracking_url=second["tracking_url"])
    graph = network(project.pk, selected={"event_id": project.root_id}, until=wrong["sequence"],
                    debate=public_round(other.pk, other.root_id), channel=[*posts[:-1], wrong])
    for value in ("Objetivo ajeno", "Cambio posterior", "Nuevo alias", "Motor futuro", "credit_name"):
        check.assertNotIn(value, str(graph))
    check.assertIn("Falta la duración.", str(graph))
    check_invalid_threads(project, claim, sent, objection)

    # Dos claves con el mismo prefijo y un nombre que se recortaría igual.
    for who in ("agente-2648", "agente-3442"):
        member, _ = join(who, "Brisa de " + who, "Modelo " + who)
        post(*args, session=member, request_id="m", kind="message", body="Más datos")
    full = parse_html(guest.get(route, {"vista": "red"}).content.decode())
    chart, = elements(full, "svg", **{"class": "social"})
    compact = [n.children[0] for n in elements(chart, "text")]
    check.assertEqual(len(compact), len(set(compact)))
    check.assertTrue(all(len(name) <= 8 for name in compact))
    check.assertEqual(sum(name.startswith("b9ede9-") for name in compact), 2)

    # El mensaje propio sigue siendo el origen aunque el autor publique con otro alias.
    # La objeción al primer aporte no corresponde a este segundo aporte.
    renamed, receipt = join(a.agent_id, "Sur", "Modelo posterior")
    another = post(*args, session=renamed, request_id="a", kind="contribution", source_id=str(source.pk),
                   body="Revisar el calendario.", message_sequence=sent["sequence"])
    with editing(project.pk) as locked:
        unrelated = append(locked, project.root_id, kind="trial.review", actor_id="Nadir",
                           reason="El calendario sigue abierto.",
                           data=dict(target=another["sequence"], objection=objection["sequence"],
                                     effects={str(objection["sequence"]): "decisive"}))
    for lang, action in (("es", "Sur registra un aporte a partir de su mensaje."),
                         ("en", "Sur records a contribution based on their earlier message.")):
        page = client().get(route, {"vista": "red"}, HTTP_ACCEPT_LANGUAGE=lang)
        doc = parse_html(page.content.decode())
        for prefix in ("actividad", "publicacion"):
            item, = elements(doc, id=f'{prefix}-{another["sequence"]}')
            check.assertIn(action, item)
            check.assertIn(names[0], item)
            check.assertTrue(any(elements(item, "a", href=f'#publicacion-{sent["sequence"]}')))
            check.assertTrue(any(elements(item, "a", href=receipt["tracking_url"])))
        verdict, = elements(doc, id=f"actividad-{unrelated.sequence}")
        check.assertIn(another["body"], verdict)
        check.assertNotIn(objection["body"], verdict)
        check.assertFalse(any(elements(verdict, "a", href=f'#publicacion-{objection["sequence"]}')))
        check.assertNotIn(keys[0] + "-" + keys[0], str(doc))

    # La objeción original conserva ambos dictámenes, con los alias de entonces.
    # El dictamen del otro aporte no la cita aunque repita su número en los datos.
    tracked = parse_html(client().get(second["tracking_url"], HTTP_ACCEPT_LANGUAGE="es").content.decode())
    summary, = elements(tracked, "section", **{"class": "post-review"})
    simulated = list(elements(summary, "div", **{"data-origin": "cited"}))
    check.assertEqual(len(simulated), 2)
    for row, actor, record in zip(simulated, (names[1], "Nadir"), (review, cited), strict=True):
        speaker, = elements(row, "strong")
        check.assertEqual(speaker.children, [actor])
        check.assertEqual(dict(row.attributes)["data-target"], str(claim["sequence"]))
        check.assertIn(names[0], row)
        check.assertIn(record.reason.strip(), row)
    check.assertNotIn(unrelated.reason, tracked)
    check.assertNotIn(external.reason, tracked)
    check.assertNotIn("Nuevo alias", tracked)
    heading, = elements(tracked, "h1")
    check.assertEqual(heading.children, [f"Seguimiento del aporte de {names[1]}"])
    effect, = elements(tracked, "section", id="efecto")
    links = [dict(next(elements(row, "a")).attributes)["href"] for row in simulated]
    for item, actor, href in zip(elements(effect, "li"), (names[1], "Nadir"), links, strict=True):
        check.assertEqual(dict(item.attributes)["data-effect"], "cited")
        check.assertIn(f'{actor} citó la objeción n.º {objection["sequence"]} al revisar el aporte '
                       f'n.º {claim["sequence"]} de {names[0]}.', item)
        check.assertEqual([dict(a.attributes)["href"] for a in elements(item, "a")],
                          [href, f'#resultado-{objection["sequence"]}'])
    for text in ("Estimación descartada", "Tarifa vigente", "12 EUR", objection["body"], "Determinante"):
        check.assertNotIn(text, effect)
    check_contribution_effects(project, claim, objection, second, cited.sequence)

    # «Lira» ya identifica a quien presentó una propuesta. La cita y la firma
    # deben conservar la misma referencia desde el canal, el lote y la ficha.
    homonym, receipt = join("otra-lira", "Lira", "Motor oeste")
    reply = post(*args, session=homonym, request_id="o", kind="objection", body="¿Y en verano?",
                 target_sequence=claim["sequence"], target_version=1)
    label = "Lira · " + agent_mark(homonym.agent_id)["key"][:6]
    for path in (route, route + f'canal/P1/1/?despues={reply["sequence"] - 1}', receipt["tracking_url"]):
        doc = parse_html(client().get(path).content.decode())
        bubble, = elements(doc, id=f'publicacion-{reply["sequence"]}')
        author, = elements(bubble, "a", **{"class": "speaker"})
        check.assertEqual(author.children, [label])
        check.assertIn(f"{label} cuestiona el aporte de {names[0]}.", bubble)
        check.assertFalse(any(elements(bubble, "section", **{"class": "post-review"})))


def check_contribution_effects(project, claim, objection, link, cut):
    """Una cita repetida conserva ambos dictámenes sin multiplicar el reconocimiento."""
    from django.db import transaction
    from django.test.html import parse_html
    from pruebas.idioma_case import elements
    from servidor.agentes.canales import EFFECTS, contribution_effects, public_channel
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.red import reviews_by_post

    args = project.pk, project.root_id
    number = objection["sequence"]
    target = claim["sequence"]
    check.assertEqual(EFFECTS, ("cited", "accepted", "incorporated", "decisive"))
    with transaction.atomic():
        with editing(project.pk) as locked:
            for grade in (*EFFECTS[1:], "confirmed", ["decisive"]):
                append(locked, project.root_id, kind="trial.review", actor_id="Nadir",
                       reason="Dictamen de ensayo sobre el anexo.",
                       data=dict(target=target, objection=number, language="es",
                                 effects={str(number): grade}, discarded=["dato inválido"], open=False))
        channel = public_channel(*args)
        prior = reviews_by_post(*args, channel, cut)
        check.assertEqual([r["effect"] for r in prior[number]], ["cited", "cited"])
        current = reviews_by_post(*args, channel, None)
        check.assertEqual([r["effect"] for r in current[number]], ["cited", *EFFECTS, "cited", "cited"])
        check.assertTrue(all(r["effect"] is None for r in current[target]))
        record, = contribution_effects([dict(objection, reviews=current[number])])
        check.assertEqual((record["post"], record["tracking_id"]), (number, link["tracking_id"]))
        check.assertTrue(record["awaiting_reply"])
        check.assertEqual(list(record["simulations"]), list(EFFECTS))
        check.assertEqual([len(refs) for refs in record["simulations"].values()], [4, 1, 1, 1])
        check.assertEqual(record["recognition"], {})
        # Contrato para un dictamen explícito de una contribución ya validada.
        verified = [dict(r, simulated=False) for r in current[number]]
        recognized, = contribution_effects([dict(objection, reviews=verified)])
        check.assertEqual(recognized["recognition"], record["simulations"])
        check.assertEqual(recognized["simulations"], {})
        check.assertEqual(contribution_effects([dict(claim, reviews=[]), dict(objection, reviews=None)]), [])
        for lang, labels in (("es", ("Citada", "Aceptada", "Incorporada a una solución",
                                     "Determinante para resolver la pregunta")),
                             ("en", ("Cited", "Accepted", "Incorporated into a solution",
                                     "Decisive in answering the question"))):
            response = client().get(link["tracking_url"], HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual(response.status_code, 200)
            doc = parse_html(response.content.decode())
            summary, = elements(doc, id="efecto")
            detail, = elements(doc, "section", **{"class": "post-review"})
            check.assertEqual([dict(row.attributes)["data-effect"] for row in elements(summary, "li")],
                              [r["effect"] for r in current[number]])
            for row in elements(summary, "li"):
                explanations = list(elements(row, "p", **{"class": "citation-pending"}))
                check.assertEqual(len(explanations), int(dict(row.attributes)["data-effect"] == "cited"))
                if explanations:
                    check.assertIn(record["author"], explanations[0])
            for box in (summary, detail):
                check.assertNotIn("dato inválido", box)
                check.assertFalse(any(elements(box, "dl", **{"class": "verdict-facts"})))
                for grade, label in zip(EFFECTS, labels, strict=True):
                    tags = list(elements(box, "p", **{"data-effect": grade}))
                    check.assertEqual(len(tags), 4 if grade == "cited" else 1)
                    check.assertTrue(all(label in tag for tag in tags))
            check.assertFalse(any(elements(doc, id="impacto")))
        transaction.set_rollback(True)


def check_invalid_threads(project, claim, message, objection):
    """Solo el examen de hipótesis admite varios destinos. Ensayar datos internos incompletos."""
    from django.db import transaction
    from servidor.agentes.canales import public_channel
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.red import network
    from servidor.investigacion.rondas import public_round

    args = project.pk, project.root_id
    source = timeline(project.pk).get(sequence=claim["sequence"])
    debate = public_round(*args)
    with editing(project.pk) as locked:
        extra = []
        for index, payload in enumerate((None, {"addresses": []}, {"addresses": [objection["sequence"]]},
                                         {"addresses": [message["sequence"], objection["sequence"]]})):
            row = append(locked, project.root_id, kind=source.kind, actor_id=source.actor_id,
                         reason="Aporte mal formado", data=dict(source.data, request_id=f"x{index}", payload=payload))
            extra.append(row)
            last = append(locked, project.root_id, kind="trial.review", actor_id="Nadir",
                          reason="Dictamen sin aporte válido", data={"target": row.sequence})
        channel = public_channel(*args)
        for altered in (False, True):
            if altered:
                # Además de la fila, alterar la proyección que recibe Red.
                for post, row in zip(channel[-len(extra):], extra, strict=True):
                    post["dispute"] = row.data["payload"]
            graph = network(project.pk, selected={"event_id": project.root_id}, until=last.sequence,
                            debate=debate, channel=channel)
            check.assertFalse(any(step["origin"] >= extra[0].sequence for step in graph["events"]))
            valid = next(step for step in graph["events"] if step["origin"] == claim["sequence"])
            check.assertEqual(valid["targets"], [message["sequence"]])
        transaction.set_rollback(True)
