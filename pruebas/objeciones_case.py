"""B15. Un debate público con originales de dos idiomas y tres propuestas ficticias."""
from dataclasses import replace
from pathlib import Path
import sys
from urllib.parse import parse_qs, urljoin, urlsplit
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import connection
from django.test.html import parse_html

from pruebas.canales_case import switch_at_post
from pruebas.idioma_case import elements, language_destination, switch_language
from pruebas.portal_case import check, client, setup
from pruebas.replica_case import join
from pruebas.round_case import change_pair, check_pair, sample_admin, three_proposals

ANNEX = "https://sede.example.org/turnos.pdf?version=4&idioma=es#apartado-2"
CALENDAR = "https://sede.example.org/calendario/2029.pdf"
UNLINKED = "https://sede.example.org/nota-sin-fuente#libre"
PASSAGE = "El precio cubre el turno completo.\nVéase la tabla <B> del anexo."


def one(parent, **attributes):
    element, = elements(parent, **attributes)
    return element


def example(*, validate=False):
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate
    from servidor.agentes.canales import post, public_channel, public_tracking
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.objeciones import answer_objection, record_synthesis
    from servidor.investigacion.rondas import discuss, public_round, reveal, round_publications

    project = activate(user=sample_admin(), question="¿Cómo estimar el coste de un turno?")
    args = project.pk, project.root_id
    records = timeline(project.pk)
    a, b, c = [r.sequence for r in three_proposals(project)]
    nube, _ = join(*args, "Nube")
    rio, tracking = join(*args, "Río")
    reviewer, _ = join(*args, "Faro")

    def authorize(pid, eid, session, kind, number):
        return (pid, eid) == args and session == reviewer and (
            kind == "debate.answer" and type(number) is int or kind == "debate.synthesis" and number is None)

    access = dict(session=reviewer, authorize=authorize, language="es")
    start = dict(**access, request_id="evaluar", state="en_evaluacion", response="Se está verificando el anexo.")
    summary = dict(**access, request_id="sintesis", agreements=["Comparar costes por hora de uso."],
                   disagreements=["Falta contrastar la temporada alta."],
                   evidence=["Anexo de duración del turno, apartado 2.", UNLINKED, "Calendario 2029."],
                   integrated={a: ["Coste por hora."], c: ["Medición del tiempo efectivo."]},
                   next_step="Pedir el calendario de temporada alta.")
    if validate:
        with check.assertRaises(PermissionDenied):
            answer_objection(*args, objection_sequence=a, **start)
        with check.assertRaises(PermissionDenied):
            record_synthesis(*args, **summary)
        check.assertFalse(records.filter(kind__startswith="debate.").exists())
    opened = reveal(*args, actor_id="equipo", reason="Tres enfoques disponibles")
    annex = submit_source(project_id=project.pk, event_id=project.root_id, contribution_id=uuid4(),
                          citation=ANNEX, document_title="Duración de los turnos", passage="Dos horas de uso.")
    calendar = submit_source(project_id=project.pk, event_id=project.root_id, contribution_id=uuid4(),
                             citation=CALENDAR, passage="Registro semanal, filas 6 y 7.")
    summary["source_ids"] = [annex.pk, None, calendar.pk]
    comment = dict(actor_id="Iris", target=c, action="refutar", scope="metodo", language="es",
                   comment="El muestreo excluye los fines de semana.", evidence="Calendario de la sede",
                   source_id=calendar.pk)
    method = discuss(*args, **comment).sequence
    source = submit_source(project_id=project.pk, event_id=project.root_id, contribution_id=uuid4(),
                           citation="Tarifa ficticia de 2029", passage=PASSAGE)
    message = post(*args, session=nube, kind="message", request_id="m", body="¿Cuánto cuesta una hora?")
    claim = post(*args, session=nube, kind="contribution", request_id="a", language="es",
                 source_id=source.pk, message_sequence=message["sequence"], body="Estimo 12 EUR por hora.")
    challenge = dict(session=rio, kind="objection", scope="calculo", language="en", request_id="o",
                     target_sequence=claim["sequence"], target_version=1, source_id=annex.pk,
                     body="The shift lasts two hours.")
    item = post(*args, **challenge)
    number = item["sequence"]
    start.update(objection_sequence=number)
    with editing(project.pk) as locked:
        simulated = append(locked, project.root_id, kind="trial.review", actor_id="Río",
                           reason="Cita de la objeción en el ensayo.",
                           data=dict(target=claim["sequence"], objection=number))
        second = append(locked, project.root_id, kind="trial.review", actor_id="Olmo",
                        reason="Coincido.", data=dict(target=claim["sequence"]))
    if validate:
        before = records.count()
        other = activate(user=sample_admin(), question="¿Cuánto dura un turno en otra sede?")
        foreign = submit_source(project_id=other.pk, event_id=other.root_id, contribution_id=uuid4(), citation=ANNEX)
        for change in (dict(action="ampliar"), dict(scope="otra"), dict(language="xx"), dict(source_id=foreign.pk)):
            with check.assertRaises(ValueError):
                discuss(*args, **(comment | change))
        # Ambos ámbitos son válidos. La misma petición no puede cambiar de ámbito.
        with check.assertRaisesRegex(ValueError, "otra intervención"):
            post(*args, **dict(challenge, scope="metodo"))
        check.assertEqual(post(*args, **challenge), item)
        for change in (dict(scope="otra"), dict(target_version=True)):
            with check.assertRaises(ValueError):
                post(*args, **(dict(challenge, request_id="otra") | change))
        for change in (dict(session=nube), dict(session=replace(reviewer, questions=frozenset({"P2"}))),
                       dict(authorize=None), dict(authorize=lambda *_: 1), dict(session={"agent_id": "Faro"})):
            with check.assertRaises(PermissionDenied):
                answer_objection(*args, **(start | change))
            with check.assertRaises(PermissionDenied):
                record_synthesis(*args, **(summary | change))
        for change in (dict(objection_sequence=True), dict(objection_sequence=str(number)),
                       dict(objection_sequence=claim["sequence"]), dict(objection_sequence=a),
                       dict(objection_sequence=simulated.sequence), dict(state="pendiente"), dict(response="  "),
                       dict(previous=True), dict(language="xx"), dict(source_id=annex.pk)):
            with check.assertRaises(ValueError):
                answer_objection(*args, **(start | change))
        for change in (dict(integrated={method: ["Ajeno"]}), dict(integrated={True: ["Ajeno"]}),
                       dict(source_ids=[annex.pk]), dict(source_ids=[calendar.pk, None, ANNEX]),
                       dict(source_ids=[foreign.pk, None, calendar.pk]),
                       dict(agreements="No es una lista"), dict(next_step=""), dict(convergence="alta"),
                       dict(convergence="parcial", grounds="Dos apoyos", verdict=second.sequence)):
            with check.assertRaises(ValueError):
                record_synthesis(*args, **(summary | change))
        check.assertEqual(records.count(), before)
        rows = list(records.filter(kind__startswith="round."))
        check.assertEqual(round_publications(rows, opened.sequence - 1)[1:], (None, [], []))
        check.assertFalse(round_publications(rows, opened.sequence)[3])
        original = public_round(*args)["comments"][0]
        for key in ("objection_status", "evidence_sources", "document"):
            check.assertNotIn(key, original)
        check.assertEqual(public_channel(*args)[-1], item)
    evaluating = answer_objection(*args, **start)
    resolved = dict(start, request_id="resolver", previous=evaluating, state="resuelta", source_id=annex.pk,
                    response="El turno cuesta 12 EUR y dura dos horas.", evidence="Anexo de duración, §2.",
                    justification="Se divide el importe por las dos horas de uso.",
                    effect="El coste estimado cambia de 12 a 6 EUR/h.")
    dismissed = dict(**access, request_id="descartar", objection_sequence=method, state="descartada",
                     source_id=calendar.pk,
                     response="La muestra incluye sábados y domingos.", evidence="Registro semanal, filas 6 y 7.",
                     justification="Ambos días tienen mediciones completas.",
                     effect="Se mantiene el intervalo de muestreo.")
    if validate:
        for change in (dict(previous=None), dict(previous=method), dict(request_id="evaluar")):
            with check.assertRaises(ValueError):
                answer_objection(*args, **(resolved | change))
        for final in (resolved, dismissed):
            for key in ("evidence", "justification", "effect"):
                with check.assertRaises(ValueError):
                    answer_objection(*args, **(final | {key: " "}))
    closed = answer_objection(*args, **resolved)
    rejected = answer_objection(*args, **dismissed)
    published = record_synthesis(*args, **summary)
    if validate:
        before = records.count()
        check.assertEqual(answer_objection(*args, **start), evaluating)
        with check.assertRaisesRegex(ValueError, "otra intervención"):
            answer_objection(*args, **dict(start, response="Otro examen."))
        # Una solicitud nueva con el mismo texto ya no parte del estado inicial.
        with check.assertRaisesRegex(ValueError, "última versión"):
            answer_objection(*args, **dict(start, request_id="nuevo-examen"))
        check.assertEqual(answer_objection(*args, **resolved), closed)
        check.assertEqual(record_synthesis(*args, **summary), published)
        original = records.get(sequence=published).data
        reordered = dict(reversed(summary["integrated"].items()))
        check.assertEqual(record_synthesis(*args, **dict(summary, integrated=reordered)), published)
        changed = reordered | {a: ["Coste por día."]}
        with check.assertRaisesRegex(ValueError, "otra intervención"):
            record_synthesis(*args, **dict(summary, integrated=changed))
        check.assertEqual(records.get(sequence=published).data, original)
        with check.assertRaises(ValueError):
            answer_objection(*args, **dict(resolved, source_id=calendar.pk))
        with check.assertRaises(ValueError):
            record_synthesis(*args, **dict(summary, source_ids=[calendar.pk, None, annex.pk]))
        with check.assertRaises(ValueError):
            record_synthesis(*args, **dict(summary, request_id="otra"))
        with check.assertRaises(ValueError):
            post(*args, session=reviewer, request_id="resolver", kind="message", body="Reintento divergente")
        check.assertEqual(records.count(), before)
        check.assertEqual(public_channel(*args, until=second.sequence)[-1], item)
        for cut, state in ((second.sequence, "pendiente"), (evaluating, "en_evaluacion"), (closed, "resuelta")):
            channel = public_channel(*args, until=cut)
            check.assertEqual(len(channel), 3)
            check.assertEqual(channel[-1]["objection_status"]["state"], state)
            check.assertNotIn("document", channel[-1]["objection_status"])
            check.assertIsNone(channel[-1]["verdict"])
            check.assertIs(channel[-1]["permissions_changed"], False)
            own = public_tracking(project.pk, tracking["tracking_id"], until=cut)
            check.assertEqual(own["entries"], [channel[-1]])
        check.assertNotIn("synthesis", public_round(*args))
        check.assertNotIn("synthesis", public_round(*args, until=rejected, with_milestones=True))
    return project, dict(opening=opened.sequence, pair=(a, b), method=method, proposal=c, claim=claim["sequence"], number=number,
                         citation=simulated.sequence, cited=second.sequence, evaluating=evaluating,
                         closed=closed, rejected=rejected,
                         published=published, tracking=tracking["tracking_url"])


def documents(parent, lang):
    links = list(elements(parent, "a", **{"class": "debate-document"}))
    for link in links:
        attrs = dict(link.attributes)
        check.assertIn("Abrir documento" if lang == "es" else "Open document", link)
        check.assertEqual(attrs["target"], "_blank")
        check.assertEqual(set(attrs["rel"].split()), {"noopener", "noreferrer", "nofollow", "ugc"})
    return [dict(link.attributes)["href"] for link in links]


def check_summary_return(browser, url, doc, params, ids, lang):
    first, middle = ids["pair"]
    third = ids["proposal"]
    selected = change_pair(browser, url, check_pair(doc, first, middle),
                           dict(params, primera=first, segunda=middle), (first, middle, third), (first, third))
    summary = one(selected, id="sintesis-debate")
    check.assertIn(("tabindex", "-1"), summary.attributes)
    start = language_destination(selected) + "#sintesis-debate"
    for prefix, number in (("publicacion", ids["number"]), ("comentario", ids["method"])):
        target = f"{prefix}-{number}"
        objection = one(summary, **{"data-objecion": str(number)})
        link = one(objection, href="#" + target)
        detail = urljoin(start, dict(link.attributes)["href"])
        status = one(one(selected, id=target), id=f"estado-{number}")
        back, = elements(status, "a", href="#sintesis-debate")
        check.assertEqual(back.children, ["Volver a la síntesis" if lang == "es" else "Back to the summary"])
        check.assertEqual(urljoin(detail, dict(back.attributes)["href"]), start)


def historical_language(url, ids):
    """Sin JavaScript, cambiar de idioma desde cada extremo de la cita, incluso sin canal."""
    browser = client()
    first, second = ids["pair"]
    for cut in ("method", "evaluating", "published"):
        pair = (first, second) if cut == "method" else (ids["proposal"], first)
        params = dict(vista="red", pregunta="P1", desde=ids["opening"], corte=ids[cut],
                      primera=pair[0], segunda=pair[1])
        doc = parse_html(browser.get(url, params).content.decode())
        base = language_destination(doc)
        query = {key: [str(value)] for key, value in params.items()}
        check.assertEqual(parse_qs(urlsplit(base).query), query)
        if cut != "method":
            ref, = elements(one(doc, id="movimiento"), "a")
            cited = urlsplit(dict(ref.attributes)["href"])
            number = ids["number"] if cut == "evaluating" else ids[cut]
            check.assertEqual(cited.fragment, f"publicacion-{number}" if cut == "evaluating" else "sintesis-debate")
            check.assertEqual(parse_qs(cited.query), dict(query, corte=[str(number)]))
            check_pair(parse_html(browser.get(urljoin(base, cited.geturl())).content.decode()), *pair)
        anchors = [f"comentario-{ids['method']}"]
        if cut != "method":
            anchors.append(f"publicacion-{ids['number']}")
        for anchor in anchors:
            for fragment in (anchor, "sintesis-debate"):
                lang = "en" if dict(doc.attributes)["lang"] == "es" else "es"
                doc = parse_html(switch_at_post(browser, doc, fragment, lang).content.decode())
                check.assertEqual(language_destination(doc), base)
                check_pair(doc, *pair)
                summary = one(doc, id="sintesis-debate")
                check.assertEqual("Pedir el calendario" in summary, cut == "published")
                objection = one(summary, **{"data-objecion": anchor.split("-")[1]})
                one(objection, href="#" + anchor)
                one(one(doc, id=anchor), href="#sintesis-debate")


def check_tracking_return(project, ids):
    """Síntesis, original y seguimiento comparten una versión, incluso al traducir."""
    from servidor.investigacion.acciones import timeline
    from servidor.portal import LANGUAGE_COOKIE_NAME

    rows = timeline(project.pk)
    before = list(rows.values_list("sequence", "kind"))
    path = f"/p/{project.pk}/"
    track = ids["tracking"]
    post = f"publicacion-{ids['number']}"
    left, right = ids["proposal"], ids["pair"][0]
    pair = dict(primera=str(left), segunda=str(right))

    def href(node):
        return dict(node.attributes)["href"]

    def read(address, **params):
        result = guest.get(address, params or None)
        check.assertEqual(result.status_code, 200)
        return parse_html(result.content.decode())

    guest = client()
    page = read(path, pregunta="P1", **pair)
    summary = one(page, id="sintesis-debate")
    one(one(summary, **{"data-objecion": str(ids["number"])}), href="#" + post)
    original = one(page, id=post)
    source, = (a for a in elements(original, "a") if href(a).startswith("/fuentes/"))
    follow = href(one(original, **{"class": "follow-up"}))
    check.assertEqual((urlsplit(follow).path, urlsplit(follow).fragment), (track, post))
    # La misma publicación tiene dos accesos en Red. Ambos vuelven al par de su propia pregunta.
    speaker = href(one(original, **{"class": "speaker"}))
    profile = read(speaker)
    one(profile, id="seleccion-red")
    check_pair(profile, left, right)
    for scope in ({}, {"alcance": "proyecto"}):
        network = read(path, vista="red", pregunta="P1", **pair, **scope)
        activity = one(network, id=f"actividad-{ids['number']}")
        one(activity, href=href(source))
        one(activity, href=follow)
    for link, back, fragment in ((href(source), "source-back", post), (follow, "summary-return", "sintesis-debate")):
        detail = read(link)
        check.assertEqual(language_destination(detail), link.split("#")[0])
        translated = parse_html(switch_language(guest, detail, "en", fragment=urlsplit(link).fragment))
        for doc in (detail, translated):
            destination = href(one(doc, **{"class": back}))
            check.assertEqual(urlsplit(destination).fragment, fragment)
            check.assertEqual(parse_qs(urlsplit(destination).query),
                              {"pregunta": ["P1"], "primera": [str(left)], "segunda": [str(right)]})
            returned = read(destination)
            check_pair(returned, left, right)
            one(returned, id=fragment)
            one(one(returned, id=post), href="#sintesis-debate")
        guest = client()

    for lang in ("es", "en"):
        guest = client()
        guest.cookies[LANGUAGE_COOKIE_NAME] = lang
        for key, state in (("cited", "pendiente"), ("evaluating", "en_evaluacion"),
                           ("closed", "resuelta"), ("published", "resuelta")):
            cut = ids[key]
            doc = read(track, corte=cut, **pair)
            check.assertIn(("lang", lang), doc.attributes)
            copy = dict(one(doc, id="url").attributes)["value"]
            check.assertEqual(urlsplit(copy).path, track)
            check.assertEqual(parse_qs(urlsplit(copy).query), dict(
                corte=[str(cut)], primera=[str(left)], segunda=[str(right)]))
            check.assertEqual(urlsplit(copy).query, urlsplit(language_destination(doc)).query)
            check.assertEqual(len(list(elements(doc, **{"class": "citation-pending"}))), int(key == "cited"))
            item = one(doc, id=post)
            status = one(item, id=f"estado-{ids['number']}")
            check.assertEqual(dict(status.attributes)["data-estado"], state)
            check.assertEqual(documents(status, lang), [ANNEX] if state == "resuelta" else [])
            check.assertEqual("Faro" in status, key != "cited")
            check.assertFalse(any(href(a).startswith("/fuentes/") for a in elements(doc, "a")))
            verdict = one(item, **{"data-origin": "cited"})
            check.assertEqual(dict(verdict.attributes)["data-target"], str(ids["claim"]))
            one(verdict, **{"data-effect": "cited"})
            if key == "published":
                link = urlsplit(href(one(verdict, tag="a")))
                check.assertEqual(link.fragment, f"actividad-{ids['citation']}")
                check.assertEqual(parse_qs(link.query)["corte"], [str(ids["citation"])])
                reviewed = read(link.geturl())
                check_pair(reviewed, left, right)
                one(one(reviewed, id=link.fragment), href="#" + post)
            destination = href(one(status, **{"class": "summary-return"}))
            check.assertEqual(urlsplit(destination).fragment, "sintesis-debate")
            check.assertEqual(parse_qs(urlsplit(destination).query)["corte"], [str(cut)])
            returned = read(destination)
            check_pair(returned, left, right)
            summary = one(returned, id="sintesis-debate")
            one(summary, **{"data-grado": "sin_evaluar"})
            recorded = one(summary, **{"data-objecion": str(ids["number"])})
            check.assertEqual(dict(recorded.attributes)["data-estado"], state)
            one(recorded, href="#" + post)
            one(one(returned, id=post), href="#sintesis-debate")

    for invalid in (dict(primera=left), dict(primera=left, segunda=left),
                    dict(primera=[left, right], segunda=right), dict(primera=ids["method"], segunda=right)):
        for link in (href(source), follow):
            url = urlsplit(link)
            query = dict(invalid)
            if url.path.startswith("/fuentes/"):
                query["mensaje"] = ids["number"]
            detail = read(url.path, **query)
            check.assertNotIn("primera=", str(detail))
            check.assertNotIn("segunda=", str(detail))
    for bad in (ids["opening"] - 1, [ids["closed"], ids["published"]], "99999999"):
        check.assertEqual(guest.get(track, {"corte": bad}).status_code, 404)
    check.assertEqual(list(rows.values_list("sequence", "kind")), before)


def check_foreign_reference(project, ids):
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate
    from servidor.agentes.canales import post
    from servidor.investigacion.acciones import append, editing, timeline

    other = activate(user=sample_admin(), question="¿Qué precios tienen otras salas?")
    foreign = submit_source(project_id=other.pk, event_id=other.root_id, contribution_id=uuid4(),
                            citation="Tarifa ajena", passage="Sala del otro proyecto")
    original = timeline(project.pk).get(sequence=ids["claim"])
    with editing(project.pk) as locked:
        crossed = append(locked, project.root_id, kind=original.kind, actor_id=original.actor_id,
                         reason="Aporte heredado con una referencia cruzada.",
                         data=dict(original.data, source_id=str(foreign.pk), request_id="ajena"))
    rio, _ = join(project.pk, project.root_id, "Río")
    reply = post(project.pk, project.root_id, session=rio, kind="objection", request_id="comprobar",
                 target_sequence=crossed.sequence, target_version=1, body="Falta la cotización.")
    path = f"/p/{project.pk}/"
    for lang in ("es", "en"):
        for url in (path, path + f"canal/P1/1/?despues={crossed.sequence}"):
            result = client().get(url, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual(result.status_code, 200)
            html = result.content.decode()
            for marker in (str(foreign.pk), foreign.citation, foreign.passage):
                check.assertNotIn(marker, html)
            doc = parse_html(html)
            quote = one(doc, id=f"publicacion-{reply['sequence']}")
            check.assertIn(crossed.reason, quote)
            check.assertNotIn("Aporte con fuente" if lang == "es" else "Contribution with a source", quote)


def check_relay_objection(*, same_reviewer):
    """Una cita, una respuesta de estado y un examen tienen efectos distintos."""
    from pruebas.test_desacuerdo import CLAVE, HIPOTESIS, OBJECION
    from servidor.administracion.proyectos import activate
    from servidor.agentes.canales import join_channel, public_channel, public_tracking, review_effects
    from servidor.integridad.debate import record
    from servidor.integridad.desacuerdo import from_channel
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.objeciones import answer_objection, pending
    from servidor.investigacion.rondas import reveal

    project = activate(user=sample_admin(), question="¿Qué calendario permite un solo turno?")
    args = project.pk, project.root_id
    rows = timeline(project.pk)
    three_proposals(project)
    author, _ = join(*args, "Nube")
    critic, tracking = join(*args, "Río")
    initial, entry = join(*args, "Faro")
    observer, _ = join(*args, "Olmo")
    reveal(*args, actor_id="equipo", reason="Propuestas disponibles antes del relevo")

    def send(session, uid, kind, payload):
        return record(*args, session=session, request_id=uid, kind="dispute." + kind,
                      reason="Contraste del calendario de uso.", payload=CLAVE | payload,
                      can_review=lambda pid, eid, actor, *_: (pid, eid) == args and actor == reviewer)["sequence"]

    reviewer = initial
    claim = send(author, "h", "hypothesis", HIPOTESIS)
    first = send(critic, "o1", "objection", OBJECION)
    # Solo la cita es un dictamen simulado. El examen pasa por el permiso de T037.
    with editing(project.pk) as locked:
        cited = append(locked, project.root_id, kind="trial.review", actor_id=observer.agent_id,
                       reason="Cita la objeción sin examinarla.", data=dict(target=claim, objection=first))
    check.assertEqual(review_effects(cited.data, claim, first), {first: "cited"})
    if same_reviewer:
        reviewer = replace(initial, session_id="sesion-relevo")
        new = join_channel(*args, session=reviewer, profile=entry["author"])
    else:
        reviewer, new = join(*args, "Luz")
    check.assertNotEqual(new["tracking_id"], entry["tracking_id"])
    check.assertLess(cited.sequence, new["sequence"])
    check.assertEqual(new["author"] == entry["author"], same_reviewer)
    same_alias = replace(reviewer, session_id="sesion-mismo-alias")
    new_alias = replace(reviewer, session_id="sesion-otro-alias")

    def authorize(pid, eid, actor, kind, number):
        return ((pid, eid) == args and actor in (reviewer, observer, same_alias, new_alias)
                and kind == "debate.answer" and number == first)

    access = dict(authorize=authorize, objection_sequence=first, language="es")
    evaluation = dict(access, session=reviewer, request_id="evaluar",
                      state="en_evaluacion", response="Se contrasta el calendario.")
    evaluating = answer_objection(*args, **evaluation)
    final = dict(access, session=reviewer, request_id="resolver", previous=evaluating, state="resuelta",
                 response="Separar los turnos.", evidence="Calendario ficticio.",
                 justification="El anexo exige facturar cada día.", effect="Se limita el resultado a un día.")
    incomplete = dict(addresses=[first], outcome="missing", pending_test="Calendario")
    for denied in (initial, observer):
        with check.assertRaises(PermissionDenied):
            send(denied, "examen", "review", incomplete)
    with check.assertRaisesRegex(ValueError, "examen"):
        answer_objection(*args, **final)
    check.assertEqual(rows.last().sequence, evaluating)
    provisional = send(reviewer, "r1", "review", incomplete)
    with check.assertRaisesRegex(ValueError, "examen"):
        answer_objection(*args, **final)
    check.assertEqual(rows.last().sequence, provisional)
    second = send(critic, "o2", "objection", dict(OBJECION, evidence_ids=["calendario"]))
    examined = send(reviewer, "r2", "review", dict(addresses=[first, second], outcome="upheld", pending_test=None))
    with check.assertRaisesRegex(ValueError, "examen"):
        answer_objection(*args, **dict(final, session=observer))
    check.assertEqual(rows.last().sequence, examined)
    resolved = answer_objection(*args, **final)
    check.assertEqual(answer_objection(*args, **final), resolved)
    # Recuperar la misma sesión tras perder la conexión. La rectificación sigue vigente.
    history = list(rows.values())
    connection.close()
    check.assertEqual(join_channel(*args, session=reviewer, profile=new["author"]), new)
    check.assertEqual(answer_objection(*args, **evaluation), evaluating)
    check.assertEqual(list(rows.values()), history)
    current = next(post for post in public_channel(*args) if post["sequence"] == first)
    status = current["objection_status"]
    check.assertEqual((status["sequence"], status["state"]), (resolved, "resuelta"))
    # Una entrada nueva tiene sus propias solicitudes. El texto inicial ya
    # no parte de la última versión, aunque el titular conserve el alias.
    for other, alias in ((same_alias, new["author"]["alias"]), (new_alias, "Mirador")):
        joined = join_channel(*args, session=other, profile=dict(new["author"], alias=alias))
        check.assertNotEqual(joined["sequence"], new["sequence"])
        history = list(rows.values())
        with check.assertRaisesRegex(ValueError, "última versión"):
            answer_objection(*args, **dict(evaluation, session=other))
        check.assertEqual(answer_objection(*args, **evaluation), evaluating)
        check.assertEqual(list(rows.values()), history)
    for cut, state, exam, blocked in (
            (cited.sequence, "pendiente", None, True), (evaluating, "en_evaluacion", None, True),
            (provisional, "en_evaluacion", provisional, True), (examined, "en_evaluacion", examined, False),
            (resolved, "resuelta", examined, False)):
        channel = public_channel(*args, until=cut)
        group, = from_channel(channel)
        item, = (post for post in channel if post["sequence"] == first)
        check.assertEqual((group["ultimo_examen"], group["bloquea_cierre"]), (exam, blocked))
        check.assertEqual(item["objection_status"]["state"], state)
        check.assertEqual(item["author"], tracking["author"])
        check.assertIsNone(item["verdict"])
        check.assertFalse(item["permissions_changed"])
    own = public_tracking(project.pk, tracking["tracking_id"])["entries"]
    check.assertEqual([post["sequence"] for post in own], [first, second])
    check.assertEqual(own[0]["objection_status"]["actor"], reviewer.agent_id)
    check.assertEqual(own[0]["objection_status"]["sequence"], resolved)
    check.assertEqual(own[1]["objection_status"], pending())
    check.assertEqual(own[1]["previous_review"], provisional)


def check_distinct_dismissal():
    """Descartar una objeción no cierra otra refutación pendiente de la misma pregunta."""
    from pruebas.test_desacuerdo import CLAVE, HIPOTESIS, OBJECION
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate
    from servidor.agentes.canales import post, public_channel, public_tracking
    from servidor.integridad.debate import record
    from servidor.integridad.desacuerdo import from_channel
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.objeciones import answer_objection, debate_summary, pending
    from servidor.investigacion.rondas import reveal

    project = activate(user=sample_admin(), question="¿Qué tarifa corresponde a medio turno?")
    args = project.pk, project.root_id
    rows = timeline(project.pk)
    three_proposals(project)
    author, _ = join(*args, "Nube")
    critic, tracking = join(*args, "Río")
    reviewer, _ = join(*args, "Faro")
    opened = reveal(*args, actor_id="equipo", reason="Propuestas disponibles para contrastar")

    def authorize(pid, eid, session, kind, number):
        return (pid, eid) == args and session == reviewer and kind == "debate.answer" and type(number) is int

    def send(session, uid, kind, payload):
        return record(*args, session=session, request_id=uid, kind="dispute." + kind,
                      reason="Contraste de la tarifa ficticia.", payload=CLAVE | payload,
                      can_review=lambda pid, eid, actor, *_: (pid, eid) == args and actor == reviewer)["sequence"]

    final = dict(authorize=authorize, session=reviewer, language="es", state="descartada",
                 response="La observación queda fuera del alcance.", evidence="Tarifa ficticia, fila 2.",
                 justification="La fila corresponde a otra sede.", effect="No cambia la estimación.")

    # Canal T028. Dos observaciones distintas sobre el mismo aporte.
    source = submit_source(project_id=project.pk, event_id=project.root_id, contribution_id=uuid4(),
                           citation="Tarifa ficticia de medio turno", passage="Medio turno, 7 EUR.")
    message = post(*args, session=author, kind="message", request_id="m", body="¿Cuánto cuesta medio turno?")
    claim = post(*args, session=author, kind="contribution", request_id="a", source_id=source.pk,
                 message_sequence=message["sequence"], body="Estimo 7 EUR por medio turno.")["sequence"]
    links = dict(session=critic, kind="objection", target_sequence=claim, target_version=1)
    other = post(*args, **links, request_id="x", scope="metodo", body="La fila es de otra sede.")["sequence"]
    kept = post(*args, **links, request_id="y", scope="calculo", body="Falta el recargo nocturno.")["sequence"]

    # Desacuerdo T037. El examen de la primera objeción precede a la segunda.
    send(author, "h", "hypothesis", HIPOTESIS)
    first = send(critic, "o1", "objection", dict(OBJECION, argument_id="sede-ajena", decisive=False))
    send(reviewer, "r1", "review", dict(addresses=[first], outcome="scope", pending_test=None))
    second = send(critic, "o2", "objection", dict(OBJECION, argument_id="recargo-nocturno", decisive=True))

    withdrawn = answer_objection(*args, **final, request_id="descartar-x", objection_sequence=other)
    dropped = answer_objection(*args, **final, request_id="descartar-o1", objection_sequence=first)

    before = rows.count()
    for change in (dict(objection_sequence=kept, previous=withdrawn),
                   dict(objection_sequence=second, previous=dropped),
                   dict(objection_sequence=kept, request_id="descartar-x"),
                   dict(objection_sequence=second, request_id="descartar-o1")):
        with check.assertRaises(ValueError):
            answer_objection(*args, **(final | dict(request_id="otra") | change))
    with check.assertRaisesRegex(ValueError, "examen"):
        answer_objection(*args, **final, request_id="cerrar-o2", objection_sequence=second)
    check.assertEqual(rows.count(), before)

    for cut in (withdrawn, dropped, None):
        channel = public_channel(*args, until=cut)
        by = {entry["sequence"]: entry for entry in channel}
        check.assertEqual(by[other]["objection_status"]["state"], "descartada")
        check.assertEqual(by[kept]["objection_status"], pending())
        check.assertEqual(by[second]["objection_status"], pending())
        check.assertEqual(by[first]["objection_status"]["state"], "descartada" if cut != withdrawn else "pendiente")
        group, = from_channel(channel)
        check.assertEqual((group["pendientes"], group["decisivas_pendientes"]), ([second], [second]))
        check.assertIs(group["bloquea_cierre"], True)
        summary = debate_summary(dict(opening=dict(sequence=opened.sequence), comments=[], proposals=[]), channel)
        open_items = [item["sequence"] for item in summary["pending"]]
        check.assertIn(kept, open_items)
        check.assertNotIn(other, open_items)
        check.assertEqual(summary["suggestion"], "Responder a las objeciones pendientes con evidencia.")
        tracked = public_tracking(project.pk, tracking["tracking_id"], until=cut)
        own = {entry["sequence"]: entry for entry in tracked["entries"]}
        check.assertEqual((own[kept]["objection_status"], own[second]["objection_status"]), (pending(), pending()))

    # Solo el examen propio de la segunda objeción habilita su cierre.
    examined = send(reviewer, "r2", "review", dict(addresses=[second], outcome="upheld", pending_test=None))
    # Ahora pasa el control del examen y debe fallar por la versión de otra objeción.
    history = list(rows.values())
    with check.assertRaisesRegex(ValueError, "última versión"):
        answer_objection(*args, **final, request_id="otra", objection_sequence=second, previous=dropped)
    check.assertEqual(list(rows.values()), history)
    closed = answer_objection(*args, **dict(final, state="resuelta", effect="Se añade el recargo nocturno."),
                              request_id="cerrar-o2", objection_sequence=second)
    check.assertLess(examined, closed)
    by = {entry["sequence"]: entry for entry in public_channel(*args)}
    check.assertEqual(by[second]["objection_status"]["state"], "resuelta")
    check.assertEqual(by[kept]["objection_status"], pending())


def check_partial_correction():
    """Una corrección parcial conserva el desacuerdo, las versiones y el siguiente paso sin cerrar la rama."""
    from servidor.administracion.proyectos import activate
    from servidor.agentes.canales import public_channel, public_tracking
    from servidor.integridad.debate import record
    from servidor.integridad.desacuerdo import from_channel
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.objeciones import (annotate_round, answer_objection, debate_summary, pending,
                                                   record_synthesis)
    from servidor.investigacion.rondas import reveal

    key = dict(claim_id="tarifa-turno", version="V1", assumption_id="un-turno")
    hypothesis = dict(statement="Se cobra por día a cualquier hora.", assumption="Tarifa única.",
                      would_change_if="Existe un recargo nocturno.", sources=["tarifa"])
    objection = dict(sources=["tarifa"], counterexample=None, decisive=True)
    project = activate(user=sample_admin(), question="¿Qué tarifa corresponde a un turno con recargo?")
    args = project.pk, project.root_id
    rows = timeline(project.pk)
    three_proposals(project)
    author, _ = join(*args, "Nube")
    critic, tracking = join(*args, "Río")
    reviewer, _ = join(*args, "Faro")
    opened = reveal(*args, actor_id="equipo", reason="Propuestas disponibles para corregir")

    def authorize(pid, eid, session, kind, number):
        return (pid, eid) == args and session == reviewer and (
            kind == "debate.answer" and type(number) is int or kind == "debate.synthesis" and number is None)

    def send(session, uid, kind, payload):
        return record(*args, session=session, request_id=uid, kind="dispute." + kind,
                      reason="Corrección parcial de la tarifa ficticia.", payload=key | payload,
                      can_review=lambda pid, eid, actor, *_: (pid, eid) == args and actor == reviewer)["sequence"]

    test = "Calendario ficticio de temporada alta"
    corrected = "Facturar por día solo los turnos diurnos ficticios."
    check.assertNotEqual(corrected, hypothesis["statement"])

    # Un examen inconcluso exige la misma prueba a dos argumentos decisivos.
    send(author, "h", "hypothesis", hypothesis)
    daily = send(critic, "o1", "objection", dict(objection, argument_id="tarifa-diaria",
                                                 evidence_ids=["anexo-diario"]))
    night = send(critic, "o2", "objection", dict(objection, argument_id="recargo-nocturno",
                                                 evidence_ids=["anexo-nocturno"]))
    first = send(reviewer, "r1", "review", dict(addresses=[daily, night], outcome="error", pending_test=test))

    access = dict(authorize=authorize, session=reviewer, language="es")
    started = answer_objection(*args, **access, request_id="evaluar-o1", objection_sequence=daily,
                               state="en_evaluacion", response="Se recalcula la tarifa diaria.")
    # La corrección parcial documenta su efecto sin cerrar la objeción.
    partial = answer_objection(*args, **access, request_id="corregir-o2", objection_sequence=night,
                               state="en_evaluacion",
                               response="Se corrige la tarifa diaria y el recargo nocturno sigue abierto.",
                               evidence="Anexo ficticio, fila 3.",
                               justification="La fila 3 solo cubre los turnos diurnos.",
                               effect="La estimación cambia en los días sin recargo.")

    # Solo una prueba nueva del mismo argumento resuelve su exigencia anterior.
    renewed = send(critic, "o3", "objection", dict(objection, argument_id="tarifa-diaria",
                                                   evidence_ids=["calendario-diario"]))
    second = send(reviewer, "r2", "review", dict(addresses=[daily, renewed], outcome="upheld", pending_test=None))
    stance = send(author, "p", "position", dict(review_sequence=second, decision="change", statement=corrected))

    closing = dict(access, state="resuelta", response="Se separan las tarifas diurnas.",
                   evidence="Calendario ficticio diario.",
                   justification="El calendario distingue los turnos diurnos y nocturnos.",
                   effect="La tarifa diaria queda corregida.")
    before = rows.count()
    with check.assertRaisesRegex(ValueError, "examen"):
        answer_objection(*args, **closing, request_id="cerrar-o2", objection_sequence=night, previous=partial)
    for previous in (None, partial):
        with check.assertRaisesRegex(ValueError, "última versión"):
            answer_objection(*args, **closing, request_id="cerrar-o1", objection_sequence=daily, previous=previous)
    check.assertEqual(rows.count(), before)
    fixed = answer_objection(*args, **closing, request_id="cerrar-o1", objection_sequence=daily, previous=started)
    check.assertEqual(answer_objection(*args, **closing, request_id="cerrar-o1", objection_sequence=daily,
                                       previous=started), fixed)

    check.assertEqual(rows.count(), before + 1)
    versions = rows.filter(kind="debate.answer").values_list("sequence", "data__objection", "data__previous")
    check.assertEqual(list(versions), [(started, daily, None), (partial, night, None), (fixed, daily, started)])
    remaining = [dict(objecion=night, prueba=test)]
    for cut, statuses, tests, stated, exam in (
            (first, ("pendiente", "pendiente", None), [dict(objecion=daily, prueba=test)] + remaining,
             hypothesis["statement"], first),
            (stance, ("en_evaluacion", "en_evaluacion", "pendiente"), remaining, corrected, second),
            (None, ("resuelta", "en_evaluacion", "pendiente"), remaining, corrected, second)):
        channel = public_channel(*args, until=cut)
        by = {entry["sequence"]: entry for entry in channel}
        for number, state in zip((daily, night, renewed), statuses):
            if state is not None:
                check.assertEqual(by[number]["objection_status"]["state"], state)
        if cut == first:
            check.assertNotIn(renewed, by)
            for number in (daily, night):
                check.assertEqual(by[number]["objection_status"], pending())
        else:
            answer = by[daily]["objection_status"]
            check.assertEqual((answer["sequence"], answer["responsible"]),
                              (started if cut == stance else fixed, "Faro"))
        group, = from_channel(channel)
        check.assertEqual((group["claim_id"], group["version"], group["assumption_id"]),
                          tuple(key[k] for k in ("claim_id", "version", "assumption_id")))
        check.assertEqual(group["pruebas_pendientes"], tests)
        check.assertEqual(group["postura"], stated)
        check.assertEqual((group["ultimo_examen"], group["ultimo_cambio_bloqueo"]), (exam, exam))
        check.assertIs(group["bloquea_cierre"], True)
        # El desacuerdo original sigue en el historial tras la corrección.
        check.assertEqual(group["historial"][0]["data"]["statement"], hypothesis["statement"])
        if cut != first:
            check.assertEqual([link["argumento"] for link in group["evidencia_decisiva"]], ["recargo-nocturno"])
            status = by[night]["objection_status"]
            check.assertEqual((status["sequence"], status["responsible"], status["effect"]),
                              (partial, "Faro", "La estimación cambia en los días sin recargo."))
            check.assertEqual(by[renewed]["objection_status"], pending())
    check.assertEqual(by[daily]["objection_status"]["sequence"], fixed)
    check.assertEqual([item["kind"] for item in group["historial"]],
                      ["dispute.hypothesis", "dispute.objection", "dispute.objection", "dispute.review",
                       "dispute.objection", "dispute.review", "dispute.position"])
    own = {entry["sequence"]: entry for entry in public_tracking(project.pk, tracking["tracking_id"])["entries"]}
    check.assertEqual([own[n]["objection_status"]["state"] for n in (daily, night, renewed)],
                      ["resuelta", "en_evaluacion", "pendiente"])

    # Sin síntesis, la rama abierta impide sugerir el cierre.
    debate = dict(opening=dict(sequence=opened.sequence), comments=[], proposals=[])
    summary = debate_summary(debate, channel)
    check.assertEqual([item["sequence"] for item in summary["pending"]], [night, renewed])
    check.assertEqual(summary["suggestion"], "Responder a las objeciones pendientes con evidencia.")

    # La síntesis asigna el siguiente paso sin convertir el disenso en acuerdo.
    step = "Nube aporta el calendario ficticio de temporada alta para el recargo nocturno."
    disagreement = ["El recargo nocturno sigue en disputa."]
    published = record_synthesis(*args, **access, request_id="sintesis", next_step=step,
                                 agreements=["La tarifa diaria se factura por día de uso."],
                                 disagreements=disagreement)
    annotate_round(debate, list(rows), None)
    channel = public_channel(*args)
    summary = debate_summary(debate, channel)
    synthesis = summary["record"]
    check.assertEqual((synthesis["sequence"], synthesis["next_step"], synthesis["responsible"]),
                      (published, step, "Faro"))
    check.assertEqual((synthesis["disagreements"], synthesis["convergence"]), (disagreement, "sin_evaluar"))
    check.assertIsNone(summary["suggestion"])
    # responsible identifica a quien registra la síntesis. El ejecutor se indica en el texto.
    check.assertEqual(synthesis["actor"], reviewer.agent_id)
    check.assertEqual(synthesis["next_step"].split()[0], author.agent_id)
    check.assertNotEqual(synthesis["actor"], author.agent_id)
    after, = from_channel(channel)
    check.assertEqual(after, group)
    check.assertEqual([item["sequence"] for item in summary["pending"]], [night, renewed])
    by = {entry["sequence"]: entry for entry in channel}
    check.assertEqual(by[night]["objection_status"]["sequence"], partial)
    check.assertEqual(by[renewed]["objection_status"], pending())

    # Dos respuestas preparadas sobre la misma corrección parcial se guardan en orden.
    change = dict(access, request_id="turno-a", objection_sequence=night, previous=partial,
                  state="en_evaluacion", response="Se revisa el recargo con el calendario nuevo.")
    other = dict(change, request_id="turno-b", response="Se revisa el recargo con el anexo nuevo.")
    winner = answer_objection(*args, **change)
    history = list(rows.values())
    with check.assertRaisesRegex(ValueError, "última versión"):
        answer_objection(*args, **other)
    check.assertEqual(list(rows.values()), history)
    retry = answer_objection(*args, **dict(other, previous=winner))
    check.assertLess(winner, retry)
    for cut, sequence, expected in ((winner, winner, change), (None, retry, other)):
        by = {entry["sequence"]: entry for entry in public_channel(*args, until=cut)}
        status = by[night]["objection_status"]
        check.assertEqual((status["sequence"], status["response"]), (sequence, expected["response"]))
        check.assertEqual(by[renewed]["objection_status"], pending())


def check_defective_answer_chain():
    """Una respuesta incompleta y su corrección no desplazan la última válida."""
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.objeciones import answer_objection
    from servidor.investigacion.rondas import discuss, public_round, reveal

    project = activate(user=sample_admin(), question="¿Qué tarifa se aplica al turno nocturno?")
    args = project.pk, project.root_id
    a, b, _ = three_proposals(project)
    reviewer, _ = join(*args, "Faro")
    reveal(*args, actor_id="equipo", reason="Contrastar los horarios.")
    source = submit_source(project_id=project.pk, event_id=project.root_id, contribution_id=uuid4(),
                           citation="Tarifa ficticia", passage="Turno nocturno completo, 9 EUR.")
    details = dict(actor_id="Iris", action="refutar", language="es", evidence="Tarifa ficticia", source_id=source.pk)
    first = discuss(*args, **details, target=a.sequence, scope="calculo", comment="Falta la segunda hora.").sequence
    second = discuss(*args, **details, target=b.sequence, scope="metodo", comment="Faltan las noches.").sequence

    def authorize(pid, eid, session, kind, number):
        return (pid, eid) == args and session == reviewer and kind == "debate.answer" and number in (first, second)

    access = dict(authorize=authorize, session=reviewer, language="es", state="en_evaluacion")
    initial = answer_objection(*args, **access, request_id="hora", objection_sequence=first,
                               response="Se revisa la segunda hora.")
    other = answer_objection(*args, **access, request_id="noche", objection_sequence=second,
                             response="Se revisa el muestreo nocturno.")
    # Reconstruir datos históricos defectuosos sin pasar por la validación de escritura.
    original = timeline(project.pk).get(sequence=initial)
    with editing(project.pk) as locked:
        def add(request_id, previous, **fields):
            data = dict(original.data, request_id=request_id, previous=previous, **fields)
            return append(locked, project.root_id, kind=original.kind, actor_id=original.actor_id,
                          reason="Se contrasta el precio de la segunda hora.", data=data).sequence

        incomplete = add("incompleta", initial, alias="")
        correction = add("correccion", incomplete)
        final = add("valida", initial, state="resuelta", evidence="Tarifa ficticia, fila 4.",
                    justification="La tarifa incluye dos horas.", effect="Se mantiene el coste del turno.")

    def statuses(cut):
        debate = public_round(*args, until=cut, with_milestones=True)
        return {item["sequence"]: item["objection_status"] for item in debate["comments"]}

    before = statuses(other)
    check.assertEqual((before[first]["sequence"], before[second]["sequence"]), (initial, other))
    check.assertEqual(statuses(incomplete), before)
    check.assertEqual(statuses(correction), before)
    after = statuses(final)
    check.assertEqual((after[first]["sequence"], after[first]["state"]), (final, "resuelta"))
    check.assertEqual(after[second], before[second])


def check_annotated_evolution():
    """La firma inicial respalda su corte, pero no una respuesta ni un examen posteriores."""
    from pruebas.cierre_case import exercise as confirm
    from servidor.agentes.canales import post, public_channel
    from servidor.integridad import dictamen
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.objeciones import answer_objection, record_synthesis
    from servidor.investigacion.rondas import public_round

    project, events, verdict = confirm(admin=sample_admin(), confirmed_only=True)
    args = project.pk, events["P30"]
    rows = timeline(project.pk, event_id=args[1])
    signed = rows.get(sequence=verdict)
    editor, _ = join(*args, "Faro")
    signer, _ = join(*args, signed.actor_id)
    critic, _ = join(*args, "Nube")
    objection, = (x for x in public_channel(*args) if x["kind"] == "objection")

    def authorize(pid, eid, session, kind, number):
        return (pid, eid) == args and session == editor and (kind, number) in (
            ("debate.synthesis", None), ("debate.answer", objection["sequence"]))

    access = dict(session=editor, authorize=authorize, language="es")
    grounds = "El recálculo confirma el precio de un turno."
    synthesis = record_synthesis(*args, **access, request_id="turno", next_step="Comparar calendarios.",
                                 evidence=["E124 y tabla V4."], convergence="parcial", grounds=grounds, verdict=verdict)
    answer = answer_objection(*args, **access, request_id="duracion", objection_sequence=objection["sequence"],
                              state="resuelta", response="Revisamos la duración.", evidence="Anexo posterior.",
                              justification="El sábado tiene otro horario.", effect="Se excluyen los sábados.")
    late = post(*args, session=critic, request_id="cancelacion", kind="objection",
                target_sequence=objection["target_sequence"], target_version=objection["target_version"],
                body="¿Se cobra el turno si se cancela la reserva?")["sequence"]

    def permission(pid, eid, session, operation):
        return (pid, eid) == args and session == signer and operation == "verdict"

    review = dictamen.verdict(*args, session=signer, permission=permission, proposal=signed.data["proposal"],
                              assessment=signed.data["assessment"], basis=late, outcome="controversy",
                              reason="Falta contrastar las condiciones de cancelación.")
    history = list(timeline(project.pk).values())
    for cut, signature in ((synthesis, verdict), (answer, verdict), (review, review)):
        state = dictamen.state(*args, until=cut)
        check.assertEqual(state["verdict_sequence"], signature)
        check.assertEqual(state["blocking"], [late] if cut == review else [])
        for _ in range(2):
            result = public_round(*args, until=cut, with_milestones=True)["synthesis"]
            check.assertEqual((result["sequence"], result["evidence"]), (synthesis, ["E124 y tabla V4."]))
            expected = ("parcial", grounds, False) if cut == synthesis else ("sin_evaluar", None, True)
            check.assertEqual((result["convergence"], result["grounds"], result["needs_review"]), expected)
    check.assertEqual(list(timeline(project.pk).values()), history)


def exercise():
    from servidor.administracion.fuentes import submit_source

    project, ids = example(validate=True)
    newer = submit_source(project_id=project.pk, event_id=project.root_id, contribution_id=uuid4(),
                          citation="https://sede.example.org/turnos.pdf?version=5#apartado-3",
                          document_title="Duración de los turnos")
    url = f"/p/{project.pk}/"
    browser = client()
    target = ids["number"]
    origin = f"publicacion-{target}"
    query = dict(pregunta="P1", vista="red")

    def read(cut):
        response = browser.get(url, dict(query, corte=cut))
        check.assertEqual(response.status_code, 200)
        html = response.content.decode()
        for private in ("sesion-privada-", "join_sequence", "session_key", "request_id"):
            check.assertNotIn(private, html)
        return parse_html(html)

    # El alta inmediatamente anterior a la apertura es privada y no seleccionable.
    check.assertEqual(browser.get(url, dict(query, corte=ids["opening"] - 1)).status_code, 404)
    reserved = read(ids["proposal"])
    check.assertFalse(any(elements(reserved, id="idioma-sintesis")))
    check.assertFalse(any(elements(reserved, id=f"idioma-{ids['method']}")))
    historical_language(url, ids)
    check.assertFalse(any(elements(reserved, "a", href="#sintesis-debate")))
    for token in ("Faro", "Nube", "Río", "Iris", "Calendario de la sede", "verificando", 'id="sintesis-debate"',
                  ANNEX, CALENDAR):
        check.assertNotIn(token, reserved)
    for key, label in (("cited", "Pendiente de respuesta"), ("evaluating", "En evaluación"),
                       ("closed", "Resuelta"), ("rejected", "Resuelta")):
        doc = read(ids[key])
        status = one(doc, id=f"estado-{target}")
        one(status, href="#sintesis-debate")
        if key in ("cited", "evaluating"):
            check.assertNotIn("Referencia de solo texto", status)
        check.assertIn(label, status)
        check.assertEqual(documents(status, "es"), [ANNEX] if key in ("closed", "rejected") else [])
        if key == "rejected":
            method = one(doc, id=f"estado-{ids['method']}")
            check.assertIn("Descartada con justificación", method)
            check.assertEqual(documents(method, "es"), [CALENDAR])
        check.assertEqual("Faro" in status, key != "cited")
        check.assertEqual("Anexo de duración, §2." in doc, key in ("closed", "rejected"))
        check.assertEqual("Se mantiene el intervalo" in doc, key == "rejected")
        check.assertNotIn("Pedir el calendario", doc)
        summary = one(doc, id="sintesis-debate")
        check.assertIn("Sin evaluar", summary)
        check.assertIn("No consta evidencia determinante.", summary)
        check.assertIn("Sin elementos integrados registrados.", summary)
    doc = read(ids["published"])
    for lang, solved, dismissed, unknown in (("es", "Resuelta", "Descartada con justificación", "Sin evaluar"),
                                              ("en", "Resolved", "Dismissed with justification", "Not assessed")):
        if lang == "en":
            doc = parse_html(switch_at_post(browser, doc, origin, lang).content.decode())
        check.assertIn("P1 · v1", doc)
        check_summary_return(browser, url, doc, dict(query, corte=ids["published"]), ids, lang)
        marker = "Referencia de solo texto" if lang == "es" else "Text-only reference"
        inherited = one(one(doc, id=f"publicacion-{ids['claim']}"), **{"class": "source-line"})
        for line in (marker, *PASSAGE.splitlines()):
            check.assertIn(line, inherited)
        check.assertFalse(any(elements(inherited, "a")))
        check.assertFalse(any(elements(inherited, "b")))
        summary = one(doc, id="sintesis-debate")
        check.assertIn(unknown, summary)
        for token in ("Comparar costes por hora", "Falta contrastar la temporada", "Anexo de duración del turno",
                      "Coste por hora.", "Medición del tiempo efectivo.", "Pedir el calendario"):
            check.assertIn(token, summary)
        balance = one(summary, **{"class": "debate-balance"})
        for text, expected in (("Anexo de duración del turno, apartado 2.", [ANNEX]),
                               (UNLINKED, []), ("Calendario 2029.", [CALENDAR])):
            citation, = [dd for dd in elements(balance, "dd") if text in dd]
            check.assertEqual(documents(citation, lang), expected)
            if not expected:
                check.assertIn(marker, citation)
            else:
                check.assertNotIn(marker, citation)
        check.assertFalse(any(elements(doc, "a", href=UNLINKED)))
        check.assertEqual(documents(one(doc, id=origin), lang), [ANNEX, ANNEX])
        check.assertEqual(documents(one(doc, id=f"comentario-{ids['method']}"), lang), [CALENDAR, CALENDAR])
        check.assertNotIn(newer.citation, doc)
        check.assertNotIn("Sugerencia de La Horda", balance)
        check.assertNotIn("Suggested by La Horda", balance)
        responses = {"calculo": ("Anexo de duración, §2.", "El coste estimado cambia de 12 a 6 EUR/h."),
                     "metodo": ("Registro semanal, filas 6 y 7.", "Se mantiene el intervalo de muestreo.")}
        for scope, number, link, destination, state in (
                ("calculo", target, origin, f"publicacion-{ids['claim']}", solved),
                ("metodo", ids["method"], f"comentario-{ids['method']}", f"propuesta-{ids['proposal']}", dismissed)):
            group = one(summary, **{"data-alcance": scope})
            check.assertIn(state, group)
            check.assertIn("Faro", group)
            for category, tokens in responses.items():
                for token in tokens:
                    check.assertEqual(token in group, category == scope)
                    check.assertNotIn(token, balance)
            document = ANNEX if scope == "calculo" else CALENDAR
            check.assertEqual([dict(a.attributes)["href"] for a in elements(group, "a")],
                              [f"#{link}", f"#{destination}", document])
            status = one(one(doc, id=link), id=f"estado-{number}")
            check.assertEqual(documents(status, lang), [document])
            check.assertIn(state, status)
            check.assertIn("Faro", status)
            check.assertEqual(len(list(elements(status, "dd"))), 5)
            one(doc, id=destination)
        check.assertIn("The shift lasts two hours.", one(doc, id=origin))
        live = parse_html(browser.get(url, dict(query, primera=ids["pair"][0],
                                                segunda=ids["proposal"])).content.decode())
        check.assertEqual(documents(one(live, **{"class": "evidence-summary"}), lang), [CALENDAR])
        check.assertEqual(documents(one(live, id="sintesis-debate"), lang), [ANNEX, CALENDAR, ANNEX, CALENDAR])
        check.assertEqual(documents(one(live, id=f"publicacion-{ids['claim']}"), lang), [])
        check.assertIn("El coste estimado cambia de 12 a 6 EUR/h.", one(doc, id=origin))
        for event in ("evaluating", "closed", "rejected"):
            activity = one(doc, id=f"actividad-{ids[event]}")
            check.assertIn("Faro", activity)
            check.assertIn("Iris" if event == "rejected" else "Río", activity)
    tracked = parse_html(browser.get(ids["tracking"]).content.decode())
    check.assertIn("Resolved", one(tracked, id=f"estado-{target}"))
    check.assertNotIn("Se mantiene el intervalo", tracked)
    check.assertFalse(any(elements(tracked, id="sintesis-debate")))
    check.assertFalse(any(elements(tracked, "a", href="#sintesis-debate")))
    endpoint = url + "canal/P1/1/"
    batch = parse_html(browser.get(endpoint, {"despues": target}).content.decode())
    stream = one(batch, id="mensajes")
    check.assertEqual(dict(stream.attributes)["data-cursor"], str(ids["published"]))
    check.assertEqual(dict(stream.attributes)["data-count"], "3")
    check.assertFalse(any(elements(stream, "li")))
    for number, document in ((target, ANNEX), (ids["method"], CALENDAR)):
        one(one(batch, id=f"estado-{number}"), href="#sintesis-debate")
        check.assertEqual(documents(one(batch, id=f"estado-{number}"), "en"), [document])
    check.assertEqual(documents(one(batch, id="sintesis-debate"), "en"), [ANNEX, CALENDAR, ANNEX, CALENDAR])
    check.assertIn("Pedir el calendario", one(batch, id="sintesis-debate"))
    check.assertEqual(browser.get(endpoint, {"despues": ids["published"]}).status_code, 204)
    check_tracking_return(project, ids)
    check_foreign_reference(project, ids)
    check_relay_objection(same_reviewer=True)
    check_relay_objection(same_reviewer=False)
    check_distinct_dismissal()
    check_partial_correction()
    check_defective_answer_chain()
    check_annotated_evolution()
    print("P1 · 2 ámbitos · 4 estados · 3 propuestas · 2 idiomas")


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise()
