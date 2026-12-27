"""T037 de La Horda. Debate ficticio de P31 con cortes recuperables."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
import sys

from django.core.exceptions import PermissionDenied
from django.db import connection

from pruebas.portal_case import administrator, check, client, setup
from pruebas.replica_case import join, project_sample
from pruebas.test_desacuerdo import CLAVE, HIPOTESIS, OBJECION, hipotesis, objetar, postura, revisar


def publish(project, events, *, validate=False):
    from servidor.agentes import canales
    from servidor.integridad.desacuerdo import from_channel
    from servidor.integridad.debate import record
    from servidor.investigacion.acciones import timeline

    key, event = project.pk, events["P31"]
    args = key, event
    atlas, _ = join(*args, "Atlas")
    nube, receipt = join(*args, "Nube")
    iris, _ = join(*args, "Iris")
    records = timeline(key, event_id=event)
    query = dict(pregunta="P31", vista="red")
    browser = client()

    def permission(pid, eid, session, claim, version):
        return (pid, eid, session, claim, version) == (key, event, iris, CLAVE["claim_id"], "V4")

    def send(session, request_id, item, **options):
        params = dict(session=session, request_id=request_id, kind=item["kind"], reason=item["reason"],
                      payload=item["data"], language="es", can_review=permission)
        return record(*args, **(params | options))

    def page(cut=None, **headers):
        params = query if cut is None else dict(query, corte=cut)
        response = browser.get(f"/p/{key}/", params, **headers)
        check.assertEqual(response.status_code, 200)
        return response.content.decode()

    def read(cut=None):
        return from_channel(canales.public_channel(*args, until=cut))

    if validate:
        with check.assertRaises(ValueError):
            send(atlas, "h1", hipotesis(statement="\ud800"))
        check.assertFalse(records.filter(kind="dispute.hypothesis").exists())
    first = send(atlas, "h1", hipotesis())
    objection = send(nube, "o1", objetar())
    target = objection["sequence"]
    assessment = revisar(cubre=(target,))
    if validate:
        check.assertEqual(objection["target_sequence"], first["sequence"])
        check.assertTrue(read()[0]["bloquea_cierre"])
        current = page()
        for label in ("Cierre bloqueado", "Objeción por examinar", OBJECION["counterexample"],
                      'class="event-dispute.objection"', receipt["tracking_url"]):
            check.assertIn(label, current)
        for private in (nube.session_id, "request_id", "join_sequence", "session_key"):
            check.assertNotIn(private, current)
        check.assertEqual(canales.public_tracking(key, receipt["tracking_id"])["entries"], [objection])
        check.assertIn(OBJECION["counterexample"], browser.get(receipt["tracking_url"]).content.decode())
        check.assertEqual(send(nube, "o1", objetar()), objection)
        for item in (objetar(decisive=1), objetar(argument_id="otra"), objetar() | {"reason": "Otro"}):
            with check.assertRaises(ValueError):
                send(nube, "o1", item)
        with check.assertRaises(ValueError):
            canales.post(*args, session=nube, request_id="o1", kind="message", body="Texto")
        canales.post(*args, session=nube, request_id="m1", kind="message", body="Aclaración")
        with check.assertRaises(ValueError):
            send(nube, "m1", objetar())
        with check.assertRaises(PermissionDenied):
            send(replace(nube, agent_id="Otra"), "o1", objetar())
        for actor, auth in ((iris, None), (iris, lambda *_: 1), (nube, permission)):
            with check.assertRaises(PermissionDenied):
                send(actor, "e1", assessment, can_review=auth)
        for actor in (nube, atlas):
            with check.assertRaises(ValueError):
                send(actor, "e1", assessment, can_review=lambda *_: True)
        with check.assertRaises(ValueError):
            send(iris, "e1", revisar(cubre=(first["sequence"],)))
        check.assertFalse(records.filter(kind="dispute.review").exists())
    examined = send(iris, "e1", assessment)
    changed = send(atlas, "p1", postura(review_sequence=examined["sequence"]))
    if validate:
        connection.close()
        check.assertEqual(send(iris, "e1", assessment, can_review=None), examined)
        check.assertEqual(read(first["sequence"] - 1), [])
        check.assertFalse(read(first["sequence"])[0]["bloquea_cierre"])
        check.assertTrue(read(target)[0]["bloquea_cierre"])
        check.assertEqual(read(examined["sequence"])[0]["postura"], HIPOTESIS["statement"])
        check.assertNotIn(OBJECION["counterexample"], page(first["sequence"]))
        check.assertIn("Cierre bloqueado", page(target))
        check.assertNotIn("Cambia su postura", page(examined["sequence"]))
        check.assertNotIn("Cierre bloqueado", page())
        check.assertIn("Cambia su postura", page())
        check.assertIn("Closure blocked", page(target, HTTP_ACCEPT_LANGUAGE="en"))
        check.assertEqual(read()[0]["postura"], changed["dispute"]["statement"])
        check.assertFalse(read()[0]["bloquea_cierre"])
        check_narrative(page, first, objection, examined, changed)
        check.assertEqual(records.filter(kind__startswith="dispute.").count(), 4)
        check.assertEqual(from_channel(canales.public_channel(key, events["P30"])), [])
        check.assertFalse(records.filter(kind="trial.result").exists())
    return nube, objection, first, examined, changed


def check_narrative(page, first, objection, examined, changed):
    from django.test.html import parse_html
    from pruebas.idioma_case import elements

    for lang, challenge, review, position, reason in (
        ("es", "Nube cuestiona la hipótesis de Atlas.", "Iris examina la objeción de Nube.",
         "Atlas cambia su postura tras el examen de Iris.", "Motivo"),
        ("en", "Nube challenges Atlas’s hypothesis.", "Iris examines Nube’s objection.",
         "Atlas changes their position after Iris’s review.", "Reason"),
    ):
        doc = parse_html(page(HTTP_ACCEPT_LANGUAGE=lang))
        previous = None
        for post, sentence in ((first, HIPOTESIS["statement"]), (objection, challenge),
                               (examined, review), (changed, position)):
            step, = elements(doc, id=f'actividad-{post["sequence"]}')
            for text in (sentence, reason, post["body"]):
                check.assertIn(text, step)
            if previous:
                check.assertTrue(any(elements(step, "a", href=f'#publicacion-{previous["sequence"]}')))
            if post == first:
                check.assertIn(HIPOTESIS["assumption"], step)
                check.assertIn(HIPOTESIS["would_change_if"], step)
            elif post == objection:
                for value in (HIPOTESIS["statement"], OBJECION["counterexample"], "E124-v4-cl2", "E124-v4"):
                    check.assertIn(value, step)
                bubble, = elements(doc, id=f'publicacion-{post["sequence"]}')
                quote, = elements(bubble, "a", **{"class": "quote"})
                check.assertIn(HIPOTESIS["statement"], quote)
                marker = "Referencia de solo texto" if lang == "es" else "Text-only reference"
                for identifier in ("E124-v4-cl2", "E124-v4"):
                    line, = [p for p in elements(bubble, "p") if identifier in p and
                             (identifier.endswith("cl2") or "E124-v4-cl2" not in p)]
                    check.assertIn(marker, line)
                    check.assertFalse(any(elements(line, "a")))
            elif post == examined:
                reply, = elements(step, "div", **{"class": "reply"})
                check.assertIn(OBJECION["counterexample"], reply)
                check.assertIn(objection["body"], reply)
                check.assertIn("Fuentes · E124-v4" if lang == "es" else "Sources · E124-v4", reply)
                check.assertIn("Pruebas citadas · E124-v4-cl2" if lang == "es" else "Cited evidence · E124-v4-cl2", reply)
                check.assertIn("Alcance limitado" if lang == "es" else "Limited scope", step)
                bubble, = elements(doc, id=f'publicacion-{post["sequence"]}')
                quote, = elements(bubble, "a", **{"class": "quote"})
                check.assertIn(OBJECION["counterexample"], quote)
            else:
                check.assertIn(changed["dispute"]["statement"], step)
            previous = post
        for label in ("Dictamen simulado", "Simulated verdict", "Corrección aceptada", "Accepted correction"):
            check.assertNotIn(label, doc)


def multiple_targets(admin):
    from django.test.html import parse_html
    from pruebas.idioma_case import elements
    from servidor.agentes import canales
    from servidor.integridad.debate import record
    from servidor.investigacion.red import network
    from servidor.investigacion.rondas import public_round

    project, events = project_sample(admin)
    key, event = project.pk, events["P31"]
    args = key, event

    def send(actor, req, item):
        return record(*args, session=actor, request_id=req, kind=item["kind"], reason=item["reason"],
                      payload=item["data"], can_review=lambda *context: context[2] == iris,
                      scope="metodo" if item["kind"] == "dispute.objection" else None)

    atlas, _ = join(*args, "Atlas")
    iris, _ = join(*args, "Iris")
    nube, profile = join(*args, "Nube")
    ema, _ = join(*args, "Ema")
    ana, _ = join(*args, "Ana")
    send(atlas, "h1", hipotesis())
    first = send(nube, "o1", objetar())
    check.assertEqual(first["objection_scope"], "metodo")
    second = send(ema, "o1", objetar(argument_id="solapamiento"))
    both = send(iris, "r1", revisar(cubre=(first["sequence"], second["sequence"])))
    third = send(ema, "o2", objetar(argument_id="apertura"))
    pending = "Comprobar la hora de apertura."
    last = send(iris, "r2", revisar(cubre=(third["sequence"],), resultado="missing", falta=pending))
    repeated = send(ana, "o1", objetar())
    check.assertFalse(repeated["new_argument"])
    check.assertEqual(repeated["previous_review"], both["sequence"])
    check.assertEqual(send(ana, "o1", objetar()), repeated)
    check.assertEqual(canales.public_tracking(key, repeated["tracking_id"])["entries"], [repeated])
    later = replace(nube, session_id="otra-sesion")
    canales.join_channel(*args, session=later, profile=dict(profile["author"], alias="AliasNuevo"))
    canals = canales.post(*args, session=later, request_id="m", kind="message", body="Nuevo mensaje")
    tracking = client().get(repeated["tracking_url"]).content.decode()
    for value in ("Reiteración", "E124-v4-cl2", "cobro-por-dia", f'Examen anterior {both["sequence"]}'):
        check.assertIn(value, tracking)
    check.assertFalse(any(elements(parse_html(tracking), "section", **{"class": "post-review"})))
    # Cada objeción examinada conserva su propio destino, incluso la segunda
    # de un examen conjunto. La prueba pendiente solo corresponde a la tercera.
    for lang, label, scope, missing, needed in (
            ("es", "Examen de objeciones", "Alcance limitado", "Falta información", "Prueba pendiente"),
            ("en", "Objection review", "Limited scope", "More information needed", "Evidence needed")):
        for origin in (first, second):
            response = client().get(origin["tracking_url"], HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, lang))
            doc = parse_html(response.content.decode())
            for item, review in ([(first, both)] if origin == first else [(second, both), (third, last)]):
                post, = elements(doc, id=f'publicacion-{item["sequence"]}')
                section, = elements(post, "section", **{"class": "post-review"})
                verdict, = elements(section, "div", **{"data-origin": "addressed"})
                check.assertEqual(dict(verdict.attributes)["data-target"], str(item["sequence"]))
                for value in ("Iris", label, review["body"], missing if review == last else scope):
                    check.assertIn(value, verdict)
                for value in (pending, needed):
                    check.assertEqual(value in verdict, review == last)
                for hidden in ("Dictamen simulado", "Simulated verdict", "AliasNuevo"):
                    check.assertNotIn(hidden, verdict)
                link, = elements(verdict, "a")
                number = review["sequence"]
                check.assertEqual(dict(link.attributes)["href"],
                                  f"/p/{key}/?pregunta=P31&vista=red&corte={number}#actividad-{number}")
    # El lote comienza después de ambas objeciones. Conservar las dos citas y sus alias de entonces.
    response = client().get(f'/p/{key}/canal/P31/1/', {"despues": second["sequence"]})
    check.assertEqual(response.status_code, 200)
    fragment = parse_html(response.content.decode())
    check.assertFalse(any(elements(fragment, id=f'publicacion-{first["sequence"]}')))
    bubble, = elements(fragment, id=f'publicacion-{both["sequence"]}')
    quotes = list(elements(bubble, "a", **{"class": "quote"}))
    check.assertEqual(len(quotes), 2)
    for quote, original, name in zip(quotes, (first, second), ("Nube", "Ema")):
        check.assertEqual(dict(quote.attributes)["href"], f'#publicacion-{original["sequence"]}')
        check.assertIn(name, quote)
        check.assertIn(original["body"], quote)
    check.assertNotIn("AliasNuevo", bubble)
    repeat, = elements(fragment, id=f'publicacion-{repeated["sequence"]}')
    check.assertTrue(any(elements(repeat, "a", href=f'#publicacion-{both["sequence"]}')))
    channel = canales.public_channel(*args)
    graph = network(key, selected={"event_id": event}, until=canals["sequence"],
                    debate=public_round(*args), channel=channel)
    review, = [r for r in graph["events"] if r["sequence"] == both["sequence"]]
    check.assertEqual([p["name"] for p in review["recipients"]], ["Nube", "Ema"])
    check.assertTrue(any(a["name"] == "AliasNuevo" for a in graph["actors"]))
    check.assertEqual(len([link for link in graph["links"] if link["start"]["name"] == "Iris"]), 2)
    edge, = [link for link in graph["links"]
             if link["start"]["name"] == "Iris" and link["end"]["name"] == "AliasNuevo"]
    detail = network(key, selected={"event_id": event}, until=canals["sequence"],
                     debate=public_round(*args), channel=channel, link=edge["key"])
    check.assertEqual([step["sequence"] for step in detail["events"]], [both["sequence"], first["sequence"]])
    examination, original = detail["events"]
    check.assertEqual([r["name"] for r in examination["recipients"]], ["Nube"])
    check.assertIn("E124-v4-cl2", original["evidence"])
    check.assertEqual([p["declarations"][0]["author"]["alias"] for p in detail["profiles"]], ["Iris", "Nube"])
    earlier = network(key, selected={"event_id": event}, until=second["sequence"],
                      debate=public_round(*args), channel=channel, link=edge["key"])
    check.assertIsNone(earlier["edge"])
    check.assertFalse(earlier["profiles"])
    check.assertNotIn("AliasNuevo", str(earlier))
    # Examinar juntas dos objeciones no decide por sí mismo el estado de ninguna.
    from servidor.investigacion.objeciones import answer_objection
    result = dict(session=iris, authorize=lambda *context: context[2] == iris, request_id="resolver",
                  state="resuelta", response="Aplicar el calendario del anexo.", evidence="E124-v4-cl2",
                  justification="Solo hay un turno por día.", effect="Se limita el alcance a un día.")
    with check.assertRaises(ValueError):
        answer_objection(*args, objection_sequence=third["sequence"], **result)
    # Un examen anterior no resuelve una nueva prueba decisiva del mismo argumento.
    from django.db import transaction
    from servidor.integridad.desacuerdo import from_channel
    from servidor.investigacion.acciones import append, editing, timeline
    rows = timeline(key, event_id=event)
    with transaction.atomic():
        for decision in ("change", "keep"):
            send(atlas, decision, postura(review_sequence=last["sequence"], decision=decision))
            channel = canales.public_channel(*args)
            group, = from_channel(channel)
            check.assertTrue(group["bloquea_cierre"])
            check.assertEqual(group["pruebas_pendientes"], [dict(objecion=third["sequence"], prueba=pending)])
            page = parse_html(client().get(third["tracking_url"]).content.decode())
            post, = elements(page, id=f'publicacion-{third["sequence"]}')
            section, = elements(post, "section", **{"class": "post-review"})
            check.assertIn(pending, section)
            check.assertIn("Prueba pendiente", section)
        transaction.set_rollback(True)
    with transaction.atomic():
        fresh = send(ema, "calendario", objetar(argument_id="solapamiento", evidence_ids=["anexo"]))
        repeat = send(ana, "coincido", objetar(argument_id="solapamiento", evidence_ids=["anexo"]))
        group, = from_channel(canales.public_channel(*args))
        link, = (i for i in group["evidencia_decisiva"] if i["argumento"] == "solapamiento")
        check.assertEqual(link["senalada_por"], [fresh["sequence"], repeat["sequence"]])
        check.assertIn("anexo", link["pruebas"])
        check.assertEqual((link["afirmacion"], link["version"]), (CLAVE["claim_id"], CLAVE["version"]))
        check.assertEqual(link["cambiaria_si"], HIPOTESIS["would_change_if"])
        check.assertEqual(link["citas"][-2:], [
            dict(objecion=row["sequence"], contraejemplo=OBJECION["counterexample"], fuentes=["E124-v4"])
            for row in (fresh, repeat)])
        with check.assertRaisesRegex(ValueError, "evidencia decisiva"):
            answer_objection(*args, objection_sequence=second["sequence"], **result)
        check.assertEqual(rows.last().sequence, repeat["sequence"])
        send(iris, "examen", revisar(cubre=(fresh["sequence"],)))
        answer_objection(*args, objection_sequence=second["sequence"], **result)
        transaction.set_rollback(True)
    with editing(key) as locked:
        # Un registro histórico incompleto debe rechazarse antes de cambiar el estado.
        damaged = objetar()["data"]
        del damaged["argument_id"]
        bad = append(locked, event, kind="dispute.objection", actor_id="Ana", reason="Registro incompleto",
                     data=dict(payload=damaged))
        with check.assertRaisesRegex(ValueError, "registro de desacuerdo"):
            answer_objection(*args, objection_sequence=second["sequence"], **result)
        check.assertEqual(rows.last(), bad)
        transaction.set_rollback(True)
    # La respuesta modifica el estado del canal. El debate conserva cada registro completo.
    original, = from_channel(canales.public_channel(*args))
    check.assertEqual((original["postura"], original["ultimo_examen"]),
                      (HIPOTESIS["statement"], last["sequence"]))
    history = list(rows.filter(kind__startswith="dispute.").values())
    closed = answer_objection(*args, objection_sequence=second["sequence"], **result)
    check.assertEqual(list(rows.filter(kind__startswith="dispute.").values()), history)
    for cut in (closed - 1, closed):
        projected = canales.public_channel(*args, until=cut)
        group, = from_channel(projected)
        check.assertEqual(group, original)
        check.assertTrue(group["bloquea_cierre"])
        check.assertEqual(group["pruebas_pendientes"], [dict(objecion=third["sequence"], prueba=pending)])
        statuses = {p["sequence"]: p["objection_status"]["state"] for p in projected if "objection_status" in p}
        check.assertEqual(statuses[first["sequence"]], "pendiente")
        check.assertEqual(statuses[second["sequence"]], "resuelta" if cut == closed else "pendiente")
        check.assertEqual(statuses[third["sequence"]], "pendiente")


def pending_resolution(admin):
    from servidor.agentes import canales
    from servidor.integridad.desacuerdo import from_channel, proyectar
    from servidor.integridad.debate import record

    project, events = project_sample(admin)
    args = project.pk, events["P31"]
    atlas, _ = join(*args, "Atlas")
    nube, _ = join(*args, "Nube")
    iris, _ = join(*args, "Iris")
    sol, _ = join(*args, "Sol")
    rio, _ = join(*args, "Rio")
    eventos = []

    def post(actor, req, item):
        fila = record(*args, session=actor, request_id=req, kind=item["kind"],
                      reason=item["reason"], payload=item["data"],
                      can_review=lambda *context: context[2] == iris)
        eventos.append(dict(sequence=fila["sequence"], kind=item["kind"],
                            actor_id=actor.agent_id, reason=item["reason"],
                            data=item["data"]))
        return fila

    post(atlas, "h1", hipotesis())
    objecion = post(nube, "o1", objetar())
    examen = post(iris, "r1", revisar(cubre=(objecion["sequence"],), resultado="missing",
                                      falta="Calendario del sábado."))
    abierta = post(sol, "o2", objetar(argument_id="apertura", evidence_ids=[], sources=[],
                                     counterexample=None, decisive=False))
    otro = post(iris, "r2", revisar(cubre=(abierta["sequence"],), resultado="missing",
                                    falta="Comprobar la apertura."))
    fuente = post(rio, "o3", objetar(argument_id=OBJECION["argument_id"],
                                     evidence_ids=["calendario-v4"], sources=["anexo-v4"],
                                     decisive=False))
    connection.close()
    grupo, = from_channel(canales.public_channel(*args, until=fuente["sequence"]))
    check.assertEqual(grupo["pendientes"], [fuente["sequence"]])
    check.assertEqual(grupo["pruebas_pendientes"], [
        dict(objecion=objecion["sequence"], prueba="Calendario del sábado."),
        dict(objecion=abierta["sequence"], prueba="Comprobar la apertura.")])
    check.assertEqual(grupo["historial"][2]["sequence"], examen["sequence"])
    check.assertEqual(grupo["historial"][2]["data"]["outcome"], "missing")
    check.assertEqual(grupo["historial"][4]["sequence"], otro["sequence"])
    check.assertEqual(grupo["historial"][5]["examen_anterior"], examen["sequence"])
    check.assertIn("calendario-v4", grupo["evidencia_decisiva"][0]["pruebas"])
    resuelto = post(iris, "r3", revisar(cubre=(objecion["sequence"], fuente["sequence"])))
    grupo, = from_channel(canales.public_channel(*args))
    check.assertTrue(grupo["bloquea_cierre"])
    check.assertEqual(grupo["pruebas_pendientes"],
                      [dict(objecion=abierta["sequence"], prueba="Comprobar la apertura.")])
    check.assertEqual([fila["sequence"] for fila in grupo["historial"] if fila["kind"] == "dispute.review"],
                      [examen["sequence"], otro["sequence"], resuelto["sequence"]])
    check.assertEqual(grupo["historial"][2]["data"]["pending_test"], "Calendario del sábado.")
    for cut in range(0, resuelto["sequence"] + 1):
        check.assertEqual(from_channel(canales.public_channel(*args, until=cut)),
                          proyectar(eventos, hasta=cut))


def exercise():
    from servidor.administracion import moderacion
    from servidor.administracion.estado import apply_change, preview
    from servidor.agentes import memoria, mercado
    from servidor.integridad.debate import record
    from servidor.investigacion.grafo import merge

    _, admin = administrator()
    multiple_targets(admin)
    pending_resolution(admin)
    project, events = project_sample(admin)
    key, event = project.pk, events["P31"]
    nube, objection, first, examined, changed = publish(project, events, validate=True)
    for task, role in (("comparar", "check"), ("replicar", "independent_reproducer")):
        mercado.publish_task(key, event, task_id=task, actor_id="equipo", role=role, target_version="V4",
                             skill="costes", estimated_minutes=10, estimated_tokens=6000,
                             priority=1, reason="Revisar el calendario")
        brief = memoria.session_brief(key, session=nube, task_id=task, task_version="t1",
                                      research_margin=6000, handoff_margin=1000, now=0)
        if role == "check":
            check.assertIn(OBJECION["counterexample"], brief["context"])
            check.assertNotIn(nube.session_id, brief["context"])
        else:
            check.assertEqual(brief["context"], "")
    ticket = moderacion.report(key, event, target=objection["sequence"], serious=True,
                               reason="Interferencia de ensayo", evidence="Aviso privado")
    moderacion.measure(key, ticket.sequence, user=admin, reason="Medida temporal",
                       evidence="Acta", impact="Interferencia", recurrence="Sin antecedentes",
                       review_at=datetime.now(UTC) + timedelta(days=1))
    item = objetar()
    params = dict(session=nube, request_id="o1", kind=item["kind"], reason=item["reason"],
                  payload=item["data"], language="es")
    check.assertEqual(record(key, event, **params), objection)
    with check.assertRaises(PermissionDenied):
        record(key, event, **dict(params, request_id="o2"))
    appeal = dict(reason="Solicito revisión", evidence="Registro de la pregunta")
    with check.assertRaises(PermissionDenied):
        moderacion.appeal_from_channel(key, ticket.sequence, session=replace(nube, questions=frozenset({"P30"})),
                                       **appeal)
    moderacion.appeal_from_channel(key, ticket.sequence, session=replace(nube, questions=frozenset({"P31"})),
                                   **appeal)
    for change in ("pause", "resume"):
        plan = preview(key, user=admin)
        apply_change(key, action=change, user=admin, reason="Prueba sobre P31",
                     expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])
        check.assertEqual(record(key, event, **params), objection)
    merge(key, duplicate="P31", target="P30", actor_id="equipo", reason="Ejemplo de archivo")
    check.assertEqual(record(key, event, **params), objection)
    archived = client().get(objection["tracking_url"]).content.decode()
    check.assertIn(f"pregunta=P31&amp;corte={changed['sequence']}", archived)
    from django.test.html import parse_html
    from pruebas.idioma_case import elements
    section, = elements(parse_html(archived), "section", **{"class": "post-review"})
    check.assertIn("Alcance limitado", section)
    check.assertNotIn("Cambia su postura", section)
    check.assertNotIn(changed["body"], section)
    link, = elements(section, "a")
    history = client().get(dict(link.attributes)["href"])
    check.assertEqual(history.status_code, 200)
    entry, = elements(parse_html(history.content.decode()), id=f'actividad-{examined["sequence"]}')
    check.assertIn("Iris examina la objeción de Nube.", entry)
    check.assertNotIn(changed["body"], history.content.decode())
    print("P31 · 4 registros · 1 objeción decisiva · 1 examen · 1 cambio de postura · 0 cierres")


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise()
