"""I14. Del último avance privado a los seguimientos públicos de la misma hoja."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from django.db import connection
from django.test.html import parse_html

from kit import ensayo
from kit.nucleo import instalar
from kit.nucleo.envios import Outbox
from pruebas import recorrido_local
from pruebas.idioma_selector import elements, language_destination, switch_language
from pruebas.paginacion_case import href, one
from pruebas.participacion_case import Participant
from pruebas.portal_case import administrator, check, client, setup


def save(person, number):
    person.progress = f"avance-privado-{number}"
    body = dict(reservation_id=person.rid, progress_id=person.progress, source_ids=[], pending=[],
                finding=f"Borrador de turnos {number}", doubt=f"Duda de ensayo {number}",
                next_step=f"Cotejar la columna reservada {number}", reason=f"Salida privada {number}")
    first = person.action("save_progress", **body)
    check.assertEqual(person.action("save_progress", **body), first)
    check.assertEqual((first["agent_id"], first["progress_id"]), (person.agent_id, person.progress))
    return body


def check_extract(extract, last, origin):
    from django.urls import resolve
    from servidor.agentes.canales import public_tracking

    expected = {k: last[k] for k in ("progress_id", "source_ids", "pending", "reason", "next_step")}
    tracking = public_tracking(**resolve(origin.link).kwargs)
    check.assertEqual(extract, dict(expected, previous=dict(author=tracking["author"], tracking_url=origin.link)))


def stage(folder, person, leaf, version, *, contribution="turnos", evidence_ref=None):
    uid, sid = uuid4().hex, person.session.session_id
    owner = dict(agent_id=person.agent_id, session_id=sid, delivery_id=uid)
    body = {k: leaf[k] for k in ("project_id", "question_id", "task_id", "task_version", "target_version")}
    body.update(delivery_id=uid, session_id=sid, reservation_id=person.rid, source_ids=[], run_id=uuid4().hex,
                contribution_id=contribution, contribution_version=f"a{version}", text=f"Texto reservado {version}")
    if version > 1:
        body["supersedes"] = f"a{version - 1}"
    if evidence_ref is not None:
        body.update(source_ids=[evidence_ref["source_id"]], evidence_ref=evidence_ref)
    box = Outbox.create(folder / f"{uid}.sqlite")
    box.stage(agent_id=person.agent_id, delivery=body)
    return box, owner, body


def deliver(folder, person, leaf, version, *, contribution="turnos"):
    """Dos versiones de la misma entrega no crean otra sesión de seguimiento."""
    box, owner, body = stage(folder, person, leaf, version, contribution=contribution)
    uid = owner["delivery_id"]
    receipt = box.deliver(**owner, authorized=person.allowed, dispatch=person.call,
                          register=lambda ref: person.host.expect(person.session, ref))
    outcome = person.action("get_outcome", delivery_id=uid)
    check.assertEqual(outcome["receipt_id"], receipt["receipt_id"])
    check.assertEqual(outcome["tracking_url"], person.link)
    person.host.acknowledge(person.session, uid, receipt["receipt_id"])
    return body


def page(browser, url, language, private):
    return read(browser.get(url, HTTP_ACCEPT_LANGUAGE=language), language, private)


def read(response, language, private):
    check.assertEqual((response.status_code, response.headers.get("Content-Language")), (200, language))
    html = response.content.decode()
    # Un código corto como H04 puede aparecer por azar en el valor CSRF.
    # Mantener los demás atributos, campos ocultos, enlaces y textos en la búsqueda.
    inspected = re.sub(r'(<input type="hidden" name="csrfmiddlewaretoken" value=")[a-zA-Z0-9]{64}"',
                       r'\1"', html)
    for token in private:
        check.assertNotIn(token, inspected)
    return parse_html(html)


def exercise(folder):
    from django.http import HttpResponse
    from servidor.administracion.models import Project
    from servidor.agentes import canales, relevo
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.acciones import timeline

    # La coincidencia aleatoria en CSRF no debe ocultar una filtración real.
    token = "H04" + "a" * 61
    csrf = f'<input type="hidden" name="csrfmiddlewaretoken" value="{token}">'
    headers = {"Content-Language": "es"}
    read(HttpResponse(csrf, headers=headers), "es", ["H04"])
    for leak in ("H04", '<input type="hidden" name="request" value="H04">', '<a href="#H04">Ver</a>'):
        with check.assertRaises(AssertionError):
            read(HttpResponse(csrf + leak, headers=headers), "es", ["H04"])

    manager, _ = administrator()
    recorrido_local._populate()
    project = Project.objects.get()
    initial = recorrido_local.available(project, "es")
    first, other = initial["leaves"]
    leaf = recorrido_local.select_leaf(initial, first["question_id"])
    key, event, code = project.pk, leaf["event_id"], leaf["question_id"]
    url = f"/p/{key}/?pregunta={code}"
    panel = f"/gestion/p/{key}/"
    rows = timeline(key, event_id=event)
    artifacts = ensayo.artifacts()
    resources, trust = ensayo.publish(folder, artifacts)
    profile = instalar.select_kit(json.loads(artifacts[instalar.BASE + "catalogo.json"]), instalar.PROFILE)
    now = 1200
    people, private = [], []
    credits = ("Sede Norte", "Sede Sur")
    budget = dict(task_version=leaf["task_version"], research_margin=2000, handoff_margin=1000)

    def enter(alias, transport, credit):
        person = Participant(resources, trust, folder / "equipo", alias)
        host = ConnectedTrial(key, event, clock=lambda: now)
        lease = person.enter(host, transport, lambda: now, profile, leaf["task_id"], credit_name=credit,
                             specialty=leaf["skill"], known_task_version=leaf["task_version"])
        for field in ("task_id", "task_version", "target_version"):
            check.assertEqual(lease[field], leaf[field])
        sid = person.session.session_id
        private.extend((sid, sha256(sid.encode()).hexdigest(), person.rid))
        check.assertEqual(canales.session_tracking(key, event, person.session), person.link)
        check.assertIsNone(canales.session_tracking(key, other["event_id"], person.session))
        brief = host.brief(person.session, **budget)
        check.assertEqual((brief["event_id"], brief["question_id"], brief["status"]), (event, code, "reserved"))
        people.append(person)
        return person, lease["handoff"], brief

    def save_private(person, n):
        progress = save(person, n)
        private.extend(progress[k] for k in ("progress_id", "finding", "doubt", "next_step", "reason"))
        return progress

    origin, extract, before = enter("Maia", "rest", credits[0])
    check.assertIsNone(extract)
    save_private(origin, 1)
    last = save_private(origin, 2)
    origin.close(0)
    prior = rows.last().sequence
    connection.close()
    # Una cesión sin entrega no convierte al titular en participante público de la ficha.
    check.assertFalse(any(elements(page(client(), url, "es", private), id="relevo")))
    pending = one(page(manager, panel, "es", private), id="avances")
    check.assertNotIn("Relevo con entrega", pending)
    check.assertEqual(urlsplit(href(one(pending, "a"))).fragment, "ficha")
    now += 60
    check.assertEqual(recorrido_local.select_leaf(initial, code), leaf)
    successor, extract, after = enter("Sol", "mcp", credits[1])
    check_extract(extract, last, origin)
    check.assertNotIn(last["finding"], after["context"])
    check.assertNotIn(last["doubt"], after["context"])
    with check.assertRaises(ValueError):
        successor.host.brief(successor.session, previous=before["checkpoint"], **budget)
    save_private(successor, 3)
    check.assertNotIn(origin.link, str(page(client(), url, "es", private)))
    for version in (1, 2):
        body = deliver(folder, successor, leaf, version)
        private.extend(body[k] for k in ("delivery_id", "run_id", "text"))
    check.assertEqual(recorrido_local.available(project, "es")["public_cut"], initial["public_cut"])

    def post(resource):
        successor.action("collaborate", channel_id=event, kind="resource_need", resource=resource,
                         target_version=leaf["target_version"], question_id=code)

    # Una pestaña ya abierta incorpora el segundo mensaje sin repetir el seguimiento.
    post("Falta el calendario del lunes.")
    samples = {}
    for lang in ("es", "en"):
        response = client().get(url, HTTP_ACCEPT_LANGUAGE=lang)
        messages = one(read(response, lang, private), id="mensajes")
        attributes = dict(messages.attributes)
        check.assertEqual(attributes["data-count"], "1")
        samples[lang] = dict(leaf=response, updates=attributes["data-updates"], cursor=attributes["data-cursor"])
    post("Falta el calendario del martes.")
    successor.close(0)
    connection.close()

    links = [person.link for person in people]
    check.assertNotEqual(origin.agent_id, successor.agent_id)
    check.assertEqual(len(set(links)), 2)
    check.assertEqual(rows.filter(kind="channel.join").count(), 2)
    check.assertEqual(rows.filter(kind="handoff.progress").count(), 3)
    check.assertEqual(rows.filter(kind="handoff.delivery").count(), 2)
    check.assertEqual(list(rows.filter(kind="market.reserve").values_list("data__tracking_url", flat=True)), links)
    end = rows.last().sequence
    check.assertEqual(relevo.public_leaf_handoffs(key, [event], until=prior), {})
    public = relevo.public_leaf_handoffs(key, [event, other["event_id"]], until=end)
    check.assertEqual(set(public), {event})
    check.assertEqual([m["credit"] for m in public[event]], list(credits))
    check.assertEqual([m["tracking_url"] for m in public[event]], links)
    check.assertEqual([(m["saved"], m["continued"]) for m in public[event]], [(True, False), (False, True)])
    for token in private:
        check.assertNotIn(token, str(public))
    check.assertEqual(client().get(panel).status_code, 403)
    check.assertEqual(client().get(url + f"&corte={prior}").status_code, 404)
    for lang, sample in samples.items():
        visitor = client()
        batch = visitor.get(sample["updates"], {"despues": sample["cursor"]}, HTTP_ACCEPT_LANGUAGE=lang)
        messages = one(read(batch, lang, private), id="mensajes")
        check.assertEqual(dict(messages.attributes)["data-count"], "2")
        check.assertEqual(href(one(messages, "a", **{"class": "follow-up"})), successor.link)
        sample["batch"] = batch.content.decode()
        sample["panel"] = manager.get(panel + "?consumo=semana", HTTP_ACCEPT_LANGUAGE=lang)
        current = read(sample["panel"], lang, private)
        summary = one(current, id="avances")
        check.assertIn("Relevo con entrega" if lang == "es" else "Submission after handoff", summary)
        path = href(one(summary, "a"))
        parts = urlsplit(path)
        check.assertEqual((parts.path, parts.fragment), (f"/p/{key}/", "relevo"))
        params = parse_qs(parts.query)
        check.assertEqual(params["pregunta"], [code])
        check.assertNotIn("corte", params)
        managed = page(manager, path, lang, private)
        one(managed, "a", href=panel + "?consumo=semana#observatorio")
        doc = page(visitor, path, lang, private)
        check.assertNotIn("panel=", language_destination(doc))
        one(one(doc, id="ficha"), "a", href="#relevo")
        chain = one(one(doc, id="canal"), id="relevo")
        one(chain, "a", href="#ficha")
        check.assertIn("Avance y relevo" if lang == "es" else "Progress and handoff", chain)
        items = list(elements(chain, "li"))
        check.assertEqual(len(items), 2)
        check.assertIn("Guardó un avance" if lang == "es" else "Saved progress", items[0])
        check.assertIn("Retomó la tarea" if lang == "es" else "Took over the task", items[1])
        follow = list(elements(doc, "a", **{"class": "follow-up"}))
        check.assertEqual(len(follow), 2)
        for jump in follow:
            check.assertEqual(href(jump), "#" + dict(items[1].attributes)["id"])
        for item, person, credit in zip(items, people, credits, strict=True):
            target = href(one(item, "a"))
            check.assertEqual(target, person.link + "#entregas")
            check.assertEqual(str(doc).count(person.link), 1)
            check.assertIn(person.name, item)
            check.assertIn(credit, item)
            tracking = page(visitor, target, lang, private)
            one(tracking, id="entregas")
            check.assertIn(credit, one(tracking, id="agente"))
            one(tracking, "a", href=url + "#ficha")
            one(tracking, "a", href=url + "#canal")
        changed = switch_language(visitor, doc, "en" if lang == "es" else "es", fragment="relevo")
        for link in links:
            check.assertEqual(changed.count(link), 1)
        for token in private:
            check.assertNotIn(token, changed)
        for target in (leaf["path"], f"/p/{key}/?pregunta={other['question_id']}", f"/p/{key}/"):
            isolated = page(client(), target, lang, private)
            check.assertFalse(any(elements(isolated, id="relevo")))
            for link in links:
                check.assertNotIn(link, str(isolated))
        old = one(page(manager, panel + f"?hasta={prior}", lang, private), id="avances")
        historic = urlsplit(href(one(old, "a")))
        check.assertEqual(parse_qs(historic.query)["corte"], [str(initial["public_cut"])])
        check.assertEqual(historic.fragment, "ficha")
    check.assertEqual(rows.last().sequence, end)
    print("1 hoja · 2 sesiones · 2 créditos · 2 enlaces · ES/EN")
    return samples


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    setup(directory)
    exercise(directory)
