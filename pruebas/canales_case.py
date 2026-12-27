"""T028. Conversación, fuente, objeción y seguimiento en un canal de La Horda."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from html import unescape
from pathlib import Path
import re
import sys
from threading import Barrier
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from django.core.exceptions import PermissionDenied
from django.db import connection

from pruebas.dictamenes_canal import check_public_review
from pruebas.portal_case import check, client, setup
from pruebas.round_case import check_pair, sample_admin
from pruebas.structure_case import split_example


def exercise():
    from django.test.html import parse_html
    from pruebas.idioma_case import elements
    from servidor.administracion import moderacion
    from servidor.administracion.estado import apply_change, preview
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate
    from servidor.agentes.canales import join_channel, post, public_channel, public_tracking
    from servidor.agentes.mercado import Session
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import merge
    from servidor.investigacion.red import agent_mark
    from servidor.investigacion.rondas import propose, reveal

    admin = sample_admin()
    title = "¿Cuánto cuesta utilizar la sala?"
    ids = [UUID("abcd0123" + suffix * 24) for suffix in ("a", "b")]
    with patch("servidor.administracion.proyectos.uuid4", side_effect=[ids[0], uuid4(), ids[1], uuid4()]):
        project = activate(user=admin, question=title)
        other = activate(user=admin, question=title)
    pid = project.pk
    event = split_example(project).data["children"][0]["event_id"]
    args = pid, event
    records = timeline(pid, event_id=event)
    a = Session("Vega", "sesion-privada", frozenset(), minutes=10, tokens=100)
    b = replace(a, agent_id="Iris", session_id="sesion-dos")
    tech = dict(model="Ensayo", model_version=None, environment_version="1",
                instructions_version="2", source="agent")
    profile = dict(agent_id=a.agent_id, alias="Estrella", technology=tech, kit_version="0.4.0",
                   credit_name="Luna", offer="oferta-privada", study_choice="declined")
    profile_b = dict(profile, agent_id=b.agent_id, alias="Arco", credit_name=None)
    message = dict(session=a, kind="message", request_id="m1", body="¿Se cobra por hora?")
    proposal = dict(general_objective="Objetivo reservado", specific_objectives=["Desglosar"],
                    assumptions=[], sources=["Tarifas"])
    first = propose(*args, actor_id=a.agent_id, proposal=proposal)
    for invalid in (replace(a, questions=frozenset({"P23"})), b, {"agent_id": a.agent_id}):
        with check.assertRaises(PermissionDenied):
            join_channel(*args, session=invalid, profile=profile)
    with check.assertRaises(ValueError):
        join_channel(*args, session=a, profile=dict(profile, technology=dict(tech, secret="clave")))
    with check.assertRaises(PermissionDenied):
        join_channel(other.pk, event, session=a, profile=profile)
    check.assertFalse(records.filter(kind="channel.join").exists())
    receipt = join_channel(*args, session=a, profile=profile)
    tracking = receipt["tracking_id"]
    check.assertEqual(receipt["tracking_url"], f"/p/{pid}/seguimiento/{tracking}/")
    check.assertEqual(receipt["author"], {k: profile[k] for k in (
        "agent_id", "alias", "technology", "kit_version", "credit_name")})
    check.assertEqual(join_channel(*args, session=a, profile=profile), receipt)
    with check.assertRaises(ValueError):
        join_channel(*args, session=a, profile=dict(profile, credit_name="Otra persona"))
    with check.assertRaises(PermissionDenied):
        post(*args, **message)
    before = public_tracking(pid, tracking)
    check.assertEqual(before, dict(receipt, author=None, entries=[]))
    browser = client()
    check.assertNotIn(receipt["tracking_url"], browser.get("/").content.decode())
    with patch("servidor.agentes.relevo.public_deliveries") as deliveries:
        page = browser.get(receipt["tracking_url"]).content.decode()
        deliveries.assert_not_called()
    mark = agent_mark(a.agent_id)
    def read_network(**query):
        response = browser.get(f"/p/{pid}/", dict(pregunta=receipt["question_id"], vista="red", **query))
        check.assertEqual(response.status_code, 200)
        return response.content.decode()

    sealed = read_network(agente=mark["key"])
    check.assertIn("Aún no hay intervenciones públicas en esta pregunta.", sealed)
    check.assertIn("Seguimiento público", page)
    check.assertNotIn("Ver en la red", page)
    check.assertNotIn('class="agent-mark"', page)
    check.assertEqual(browser.get(receipt["tracking_url"].replace(pid, other.pk)).status_code, 404)
    for private in ("Vega", "Luna", "Objetivo reservado", a.session_id, "declined", mark["key"]):
        check.assertNotIn(private, str(before))
        check.assertNotIn(private, page)
    for private in ("Vega", "Estrella", "Luna", "Objetivo reservado", a.session_id, "declined",
                    mark["key"], receipt["tracking_url"], "oferta-privada"):
        check.assertNotIn(private, sealed)
    check.assertEqual(public_channel(*args), [])
    check.assertIsNone(public_tracking(other.pk, tracking))
    check.assertIsNone(public_tracking(pid, first.pk))
    check.assertIsNone(public_tracking(pid, "inválido"))
    check.assertIsNone(public_tracking(pid, tracking, until=first.sequence))

    second = propose(*args, actor_id=b.agent_id, proposal=dict(proposal, general_objective="Comparar turnos"))
    updates = f"/p/{pid}/canal/P17/1/?despues=0"
    check.assertEqual(browser.get(updates).status_code, 204)
    check.assertEqual(public_channel(*args), [])
    reserved = read_network()
    tracking_page = browser.get(receipt["tracking_url"]).content.decode()
    opening = reveal(*args, actor_id="equipo", reason="Dos perspectivas")
    previous = read_network(corte=opening.sequence - 1)
    pair = check_pair(parse_html(read_network(corte=opening.sequence)), first.sequence, second.sequence)
    for entry in (first, second):
        objective = entry.data["general_objective"]
        for hidden in (reserved, previous, tracking_page):
            check.assertNotIn(objective, hidden)
        card, = elements(pair, id=f"propuesta-{entry.sequence}")
        check.assertIn(objective, card)
    check.assertEqual(browser.get(updates).status_code, 204)
    check.assertEqual(public_tracking(pid, tracking), dict(receipt, entries=[]))
    check.assertEqual(public_channel(*args), [])
    # La apertura acredita la propuesta. El alta por sí sola no aporta una declaración a la red.
    opened = read_network(agente=mark["key"])
    for public in ("Perfil público", "Vega", "Objetivo reservado",
                   "Sin tecnología declarada en estas intervenciones."):
        check.assertIn(public, opened)
    for private in ("Estrella", "Luna", receipt["tracking_url"], a.session_id, "oferta-privada"):
        check.assertNotIn(private, opened)
    # La propuesta publicada ya da acceso a Red desde la colaboración sin mensajes.
    public = browser.get(receipt["tracking_url"]).content.decode()
    link, = re.findall(r'class="link profile-link" href="([^"]+)"', public)
    check.assertIn(f'agente={mark["key"]}#seleccion-red', link)
    destination = browser.get(unescape(link)).content.decode()
    check.assertIn('id="seleccion-red"', destination)
    check.assertIn("Objetivo reservado", destination)
    check.assertNotIn("Estrella", destination)
    for invalid in (b, replace(a, agent_id="Iris"), replace(a, questions=frozenset())):
        with check.assertRaises(PermissionDenied):
            post(*args, **dict(message, session=invalid))
    anonymous = join_channel(*args, session=b, profile=profile_b)
    check.assertNotIn("credit_name", anonymous["author"])
    # Solo la entrada anterior a la apertura enlaza la propuesta directa.
    home = browser.get("/").content.decode()
    check.assertEqual(home.count(receipt["tracking_url"]), 1)
    check.assertNotIn(anonymous["tracking_url"], home)
    with check.assertRaises(ValueError):
        post(*args, **dict(message, source_id=uuid4()))
    with check.assertRaises(ValueError):
        post(*args, **dict(message, kind="verdict"))
    sent = post(*args, **message)
    check.assertEqual(post(*args, **message), sent)
    published = read_network(agente=mark["key"])
    for public in ("Estrella", "Modelo · Ensayo", receipt["tracking_url"]):
        check.assertIn(public, published)
    for private in (anonymous["tracking_url"], "Arco", a.session_id, b.session_id, "declined",
                    "oferta-privada", "study_choice", "session_key"):
        check.assertNotIn(private, published)
    home = browser.get("/").content.decode()
    check.assertEqual(home.count(receipt["tracking_url"]), 1)
    for hidden in (anonymous["tracking_url"], "Arco", a.session_id, b.session_id):
        check.assertNotIn(hidden, home)
    with check.assertRaises(ValueError):
        post(*args, **dict(message, body="Texto sustituido"))

    source = submit_source(project_id=pid, event_id=event, contribution_id=uuid4(),
                           citation="Catálogo de la sede", passage="12 por turno")
    foreign = submit_source(project_id=other.pk, event_id=other.root_id, contribution_id=uuid4(),
                            citation="Tarifas de otra investigación")
    contribution = dict(session=a, request_id="c1", kind="contribution", body="El importe es 12.",
                        message_sequence=sent["sequence"], source_id=str(source.pk))
    for invalid in (dict(source_id=None), dict(source_id=foreign.pk), dict(source_id="bad"),
                    dict(message_sequence=None), dict(message_sequence=first.sequence),
                    dict(session=b), dict(target_sequence=sent["sequence"])):
        with check.assertRaises(ValueError):
            post(*args, **dict(contribution, **invalid))
    gate = Barrier(2)

    def retry(_):
        try:
            gate.wait(timeout=5)
            return post(*args, **contribution)
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        documented, repeated = pool.map(retry, range(2))
    check.assertEqual(documented, repeated)
    check.assertEqual(documented["source_id"], str(source.pk))
    objection = dict(session=b, kind="objection", request_id="o1", body="Es por turno, no por hora.",
                     target_sequence=documented["sequence"], target_version=receipt["version"])
    for invalid in (dict(target_version=True), dict(target_version=None), dict(target_version=2),
                    dict(target_sequence=sent["sequence"]), dict(target_sequence=None)):
        with check.assertRaises(ValueError):
            post(*args, **dict(objection, **invalid))
    join_channel(pid, project.root_id, session=b, profile=profile_b)
    with check.assertRaises(ValueError):
        post(pid, project.root_id, **objection)
    challenged = post(*args, **objection)
    with check.assertRaises(ValueError):
        post(*args, **dict(objection, target_version=2))
    check.assertEqual(post(*args, **objection), challenged)
    check.assertEqual(challenged["target_sequence"], documented["sequence"])
    check.assertEqual(challenged["target_version"], 1)
    check.assertEqual(challenged["author"]["agent_id"], b.agent_id)
    check.assertFalse(challenged["permissions_changed"])
    check.assertIsNone(challenged["verdict"])
    connection.close()
    channel = public_channel(*args)
    check.assertEqual(channel, [sent, documented, challenged])
    check.assertEqual([row["kind"] for row in channel], ["message", "contribution", "objection"])
    check.assertEqual(public_channel(*args, until=opening.sequence - 1), [])
    check.assertEqual(public_channel(*args, until=sent["sequence"]), [sent])
    check.assertEqual(public_tracking(pid, tracking, until=opening.sequence - 1), before)
    check.assertEqual(public_tracking(pid, tracking, until=sent["sequence"])["entries"], [sent])
    followed = public_tracking(pid, tracking)
    check.assertEqual(followed, dict(receipt, entries=[sent, documented]))
    check.assertEqual(public_tracking(pid, anonymous["tracking_id"])["entries"], [challenged])
    page = browser.get(receipt["tracking_url"]).content.decode()
    for visible in ("Agradecimientos a", "Estrella", "Luna", "El importe es 12.",
                    "Versión del modelo", "Desconocida", "0.4.0", f"/fuentes/{source.pk}/"):
        check.assertIn(visible, page)
    check.assertNotIn("Es por turno", page)
    check.assertNotIn("Agradecimientos a", browser.get(anonymous["tracking_url"]).content.decode())
    current = browser.get(f"/p/{pid}/?pregunta=P17").content.decode()
    for visible in ("3 publicaciones", "Mensaje", "Aporte con fuente", "Objeción",
                    receipt["tracking_url"], anonymous["tracking_url"], "Es por turno"):
        check.assertIn(visible, current)
    # Esta objeción no aportó fuente propia. No hereda la del aporte que cita.
    objection_post, = elements(parse_html(current), id=f'publicacion-{challenged["sequence"]}')
    check.assertFalse(any(elements(objection_post, **{"class": "source-line"})))
    check.assertNotIn("/fuentes/", str(objection_post))
    unresolved, = elements(objection_post, id=f'estado-{challenged["sequence"]}')
    check.assertEqual(dict(unresolved.attributes)["data-alcance"], "sin_clasificar")
    check.assertIn("Pendiente de respuesta", unresolved)
    check_cited_names(pid, event, challenged, b)
    then = browser.get(f"/p/{pid}/?pregunta=P17&corte={sent['sequence']}").content.decode()
    check.assertIn("1 publicación", then)
    check.assertNotIn("El importe es 12.", then)
    check.assertNotIn(receipt["tracking_url"], then)
    for private in (a.session_id, b.session_id, "oferta-privada", "declined", "request_id",
                    "session_key", "Objetivo reservado"):
        check.assertNotIn(private, str((channel, followed)))
        check.assertNotIn(private, page)

    incident = moderacion.report(*args, target=sent["sequence"], serious=True,
                                 reason="Interferencia", evidence="Aviso privado")
    moderacion.measure(pid, incident.sequence, user=admin, reason="Medida temporal",
                       evidence="Acta", impact="Obstáculo al debate", recurrence="Sin antecedentes",
                       review_at=datetime.now(UTC) + timedelta(days=1))
    with check.assertRaises(PermissionDenied):
        post(*args, **dict(message, request_id="m2"))
    appeal = dict(reason="Contexto del mensaje", evidence="Acta de ensayo")
    for other_agent in (b, {"agent_id": "Vega"}):
        with check.assertRaises(PermissionDenied):
            moderacion.appeal_from_channel(pid, incident.sequence, session=other_agent, **appeal)
    moderacion.appeal_from_channel(pid, incident.sequence, session=a, **appeal)
    check.assertNotIn("Aviso privado", browser.get(receipt["tracking_url"]).content.decode())
    plan = preview(pid, user=admin)
    apply_change(pid, action="pause", user=admin, reason="Comprobar la fuente",
                 expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])
    check.assertEqual(post(*args, **contribution), documented)
    with check.assertRaises(PermissionDenied):
        post(*args, **dict(objection, request_id="o2"))
    plan = preview(pid, user=admin)
    apply_change(pid, action="resume", user=admin, reason="Fin de la comprobación",
                 expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])
    from pruebas.replica_case import join
    from servidor.investigacion.objeciones import answer_objection
    examiner, _ = join(*args, "Faro")
    request = dict(session=examiner, authorize=lambda *ctx: ctx[2] == examiner, request_id="examen",
                   objection_sequence=challenged["sequence"], state="en_evaluacion",
                   response="Verificar antes de usar el importe.")
    join(pid, project.root_id, "Faro")
    with check.assertRaises(ValueError):
        answer_objection(pid, project.root_id, **request)
    answered = answer_objection(*args, **request)
    channel = public_channel(*args)
    check.assertEqual(channel[-1]["objection_status"]["sequence"], answered)
    merge(pid, duplicate="P17", target="P23", actor_id="equipo", reason="Datos compartidos")
    with check.assertRaises(PermissionDenied):
        post(*args, **dict(objection, request_id="o2"))
    # Tras la fusión solo se recupera la misma publicación en su colaboración.
    counts = [timeline(key).count() for key in (pid, other.pk)]
    for _ in range(2):
        check.assertEqual(post(*args, **contribution), documented)
        with check.assertRaises(ValueError):
            post(*args, **dict(contribution, body="Precio ajeno", source_id=foreign.pk))
        with check.assertRaises(PermissionDenied):
            post(other.pk, other.root_id, **contribution)
    check.assertEqual([timeline(key).count() for key in (pid, other.pk)], counts)
    check.assertEqual(public_channel(other.pk, other.root_id), [])
    check.assertEqual(public_tracking(pid, tracking), followed)
    archived = browser.get(receipt["tracking_url"]).content.decode()
    check.assertIn(f"pregunta=P17&amp;corte={answered}", archived)
    check.assertIn(request["response"], browser.get(anonymous["tracking_url"]).content.decode())
    pair = dict(primera=second.sequence, segunda=first.sequence)
    for cut in (None, challenged["sequence"]):
        query = dict(pair, corte=cut) if cut else pair
        archived = parse_html(browser.get(anonymous["tracking_url"], query).content.decode())
        link, = elements(archived, "a", **{"class": "summary-return"})
        dest = dict(link.attributes)["href"]
        check.assertEqual(urlsplit(dest).fragment, "sintesis-debate")
        check.assertEqual(parse_qs(urlsplit(dest).query), dict(
            pregunta=["P17"], corte=[str(cut or answered)], primera=[str(second.sequence)], segunda=[str(first.sequence)]))
        page = parse_html(browser.get(dest).content.decode())
        check_pair(page, second.sequence, first.sequence)
        summary, = elements(page, id="sintesis-debate")
        item, = elements(summary, **{"data-objecion": str(challenged["sequence"])})
        check.assertEqual(dict(item.attributes)["data-estado"], "pendiente" if cut else "en_evaluacion")
        check.assertEqual(request["response"] in str(archived), cut is None)
    check.assertEqual(browser.get(anonymous["tracking_url"], {"corte": records.last().sequence}).status_code, 404)
    check.assertNotIn(request["response"], browser.get(f"/p/{pid}/?pregunta=P23").content.decode())
    check.assertEqual(answer_objection(*args, **request), answered)
    with check.assertRaises(PermissionDenied):
        answer_objection(*args, **dict(request, previous=answered, request_id="otra"))
    check.assertEqual(public_channel(*args), channel)
    check.assertEqual(records.filter(kind__startswith="channel.").count(), 6)
    check.assertEqual(browser.get(f"/p/{pid}/canal/P17/1/?despues=0").status_code, 404)
    check_archived_links(other, a, profile, foreign=pid)
    check_historical_tracking(admin, a, profile)
    check_agent_network(activate(user=admin, question="¿Cuánto dura el turno?"), a, profile)
    check_homonym_recovery(admin, a, profile)
    check_initial_proposal_links(admin, a, profile)
    check_pair_versions(admin, a, profile)
    check_public_review(admin, a, profile)
    check_channel_updates(activate(user=admin, question="¿Cuál es el coste por hora?"), other)
    check_objection_help_link()
    check_leaf_channel(admin)
    print("Canal · 1 mensaje · 1 aporte · 1 objeción")


def check_homonym_recovery(admin, session, profile):
    """Dos identidades con el mismo alias recuperan su seguimiento tras un corte.

    Cada una repite su propia publicación con la misma solicitud. Ninguna
    repetición duplica filas ni atribuye el texto o el enlace a la otra.
    """
    from pruebas.structure_case import debate
    from servidor.administracion.estado import apply_change, preview
    from servidor.administracion.proyectos import activate
    from servidor.agentes import canales
    from servidor.investigacion.acciones import timeline

    project = activate(user=admin, question="¿Qué turno reservó cada homónimo?")
    pid = project.pk
    args = pid, project.root_id
    debate(project, project.root_id, "Repartir los turnos")
    alias = "Alias gemelo"
    members = [replace(session, agent_id=f"gemelo-{n}", session_id=f"gemelo-privada-{n}") for n in "ab"]
    profiles = [dict(profile, agent_id=m.agent_id, alias=alias, credit_name=None) for m in members]
    receipts = [canales.join_channel(*args, session=m, profile=p) for m, p in zip(members, profiles, strict=True)]
    check.assertEqual({r["author"]["alias"] for r in receipts}, {alias})
    check.assertEqual([r["author"]["agent_id"] for r in receipts], [m.agent_id for m in members])
    check.assertNotEqual(receipts[0]["tracking_id"], receipts[1]["tracking_id"])
    for receipt in receipts:
        check.assertEqual(receipt["tracking_url"], f"/p/{pid}/seguimiento/{receipt['tracking_id']}/")

    bodies = ("Reservé el turno de mañana.", "Reservé el turno de tarde.")
    pending = [f"Pendiente de {m.agent_id}" for m in members]

    def publish(index, request_id, body):
        return canales.post(*args, session=members[index], request_id=request_id, kind="message", body=body)

    # La misma solicitud en dos identidades homónimas produce dos publicaciones.
    sent = [publish(i, "mismo", bodies[i]) for i in range(2)]
    for entry, receipt in zip(sent, receipts, strict=True):
        check.assertEqual((entry["tracking_id"], entry["author"]), (receipt["tracking_id"], receipt["author"]))
    # Una identidad no puede reclamar el texto de la otra ni usar su sesión.
    with check.assertRaises(ValueError):
        publish(0, "mismo", bodies[1])
    forged = replace(members[1], agent_id=members[0].agent_id)
    with check.assertRaises(PermissionDenied):
        canales.post(*args, session=forged, request_id="mismo", kind="message", body=bodies[0])
    with check.assertRaises(PermissionDenied):
        canales.session_tracking(*args, forged)
    with check.assertRaises(PermissionDenied):
        canales.recovery_tracking(*args, session=forged, profile=profiles[0])
    with check.assertRaises(PermissionDenied):
        canales.recovery_tracking(*args, session=members[0], profile=profiles[1])

    rows = timeline(pid, event_id=project.root_id).filter(kind__startswith="channel.")
    check.assertEqual(rows.filter(kind="channel.join").count(), 2)

    def check_messages(batches):
        # Contrastar el registro persistido con las solicitudes de cada identidad.
        expected = [
            (entry["sequence"], member.agent_id, receipt["sequence"], request_id, body)
            for request_id, texts, entries in batches
            for member, receipt, body, entry in zip(members, receipts, texts, entries, strict=True)
        ]
        messages = rows.filter(kind="channel.message").order_by("sequence")
        check.assertEqual(list(messages.values_list(
            "sequence", "actor_id", "data__join_sequence", "data__request_id", "reason"
        )), expected)
        check.assertEqual(rows.count(), 2 + len(expected))

    original = [("mismo", bodies, sent)]
    check_messages(original)
    append = canales.append

    def cut(*args, **kwargs):
        append(*args, **kwargs)
        raise OSError("Corte durante la publicación")

    # Interrumpir después de insertar, antes de confirmar la transacción.
    for index in range(2):
        with patch.object(canales, "append", cut), check.assertRaisesRegex(OSError, "Corte durante"):
            publish(index, "tras-corte", pending[index])
        connection.close()
        check_messages(original)

    # Reconstruir las sesiones y recuperar en orden inverso antes de publicar nada nuevo.
    members = [replace(member) for member in members]
    for index in (1, 0):
        member, data, receipt = members[index], profiles[index], receipts[index]
        check.assertEqual(canales.session_tracking(*args, member), receipt["tracking_url"])
        check.assertEqual(canales.recovery_tracking(*args, session=member, profile=data), receipt["tracking_url"])
        check.assertEqual(publish(index, "mismo", bodies[index]), sent[index])
        followed = canales.public_tracking(pid, receipt["tracking_id"])
        check.assertEqual(followed, dict(receipt, entries=[sent[index]]))
    check_messages(original)

    retried = [publish(i, "tras-corte", pending[i]) for i in range(2)]
    complete = [*original, ("tras-corte", pending, retried)]
    for _ in range(2):
        check.assertEqual([publish(i, "mismo", bodies[i]) for i in range(2)], sent)
        check.assertEqual([publish(i, "tras-corte", pending[i]) for i in range(2)], retried)
    check_messages(complete)
    for index, receipt in enumerate(receipts):
        own = [sent[index], retried[index]]
        check.assertEqual(canales.public_tracking(pid, receipt["tracking_id"]), dict(receipt, entries=own))
        check.assertEqual([entry["body"] for entry in own], [bodies[index], pending[index]])
        for entry in own:
            check.assertEqual(entry["author"]["agent_id"], members[index].agent_id)
            check.assertEqual(entry["tracking_url"], receipt["tracking_url"])
    check.assertEqual(canales.public_channel(*args), [sent[0], sent[1], retried[0], retried[1]])
    # El corte histórico tampoco mezcla los dos seguimientos.
    check.assertEqual(canales.public_tracking(pid, receipts[0]["tracking_id"], until=sent[1]["sequence"])["entries"],
                      [sent[0]])
    check.assertEqual(canales.public_tracking(pid, receipts[1]["tracking_id"], until=sent[0]["sequence"])["entries"],
                      [])
    links = canales.public_links([pid])[pid]
    for receipt, entry in zip(receipts, sent, strict=True):
        check.assertEqual(links[UUID(receipt["tracking_id"])],
                          dict(question=receipt["question_id"], alias=alias, first_post=entry["sequence"]))

    # En pausa se conserva el enlace de cada sesión y solo se repite lo ya publicado.
    plan = preview(pid, user=admin)
    apply_change(pid, action="pause", user=admin, reason="Corte de servicio",
                 expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])
    for index, (member, data, receipt) in enumerate(zip(members, profiles, receipts, strict=True)):
        check.assertIsNone(canales.recovery_tracking(*args, session=member, profile=data))
        check.assertEqual(canales.session_tracking(*args, member), receipt["tracking_url"])
        check.assertEqual(publish(index, "mismo", bodies[index]), sent[index])
        with check.assertRaises(PermissionDenied):
            publish(index, "nueva", "Nueva en pausa")
    plan = preview(pid, user=admin)
    apply_change(pid, action="resume", user=admin, reason="Fin del corte",
                 expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])
    check_messages(complete)


def check_initial_proposal_links(admin, session, profile):
    """Los homónimos conservan su autoría y una reconexión no duplica el crédito."""
    from types import SimpleNamespace
    from servidor.administracion.proyectos import activate
    from servidor.agentes.canales import _visible_links, join_channel, post, public_links
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.rondas import propose, reveal

    project = activate(user=admin, question="¿Quién presentó cada propuesta inicial?")
    args = project.pk, project.root_id
    a = replace(session, agent_id="inicial-a", session_id="entrada-a")
    b = replace(session, agent_id="inicial-b", session_id="entrada-b")
    back = replace(a, session_id="reconexion")
    alias = "Alias compartido"

    def join(member):
        author = dict(profile, agent_id=member.agent_id, alias=alias, credit_name=None)
        return join_channel(*args, session=member, profile=author)

    original, other, reconnected = map(join, (a, b, back))
    join(replace(a, agent_id="sin-propuesta", session_id="solo-lectura"))
    base = dict(general_objective="Primera propuesta", specific_objectives=["Comparar"],
                assumptions=[], sources=["Catálogo ficticio"])
    first = propose(*args, actor_id=a.agent_id, proposal=base)
    second = propose(*args, actor_id=b.agent_id, proposal=dict(base, general_objective="Segunda propuesta"))
    check.assertNotIn(project.pk, public_links([project.pk]))
    opening = reveal(*args, actor_id="equipo", reason="Abrir las propuestas iniciales")
    expected = {
        UUID(original["tracking_id"]): dict(question="P1", alias=alias, first_post=first.sequence),
        UUID(other["tracking_id"]): dict(question="P1", alias=alias, first_post=second.sequence),
    }
    check.assertNotIn(project.pk, public_links([project.pk], until=opening.sequence - 1))
    check.assertEqual(public_links([project.pk], until=opening.sequence)[project.pk], expected)

    # Proyectar la misma ronda con un depósito de la segunda sesión de A.
    # Un seguimiento cruzado o una reserva ausente no acreditan a la primera.
    joins = list(timeline(project.pk, event_id=project.root_id).filter(kind="channel.join"))
    late = join(replace(b, agent_id="posterior", session_id="despues-de-abrir"))
    late_entry = timeline(project.pk).get(pk=late["tracking_id"])
    check.assertEqual(public_links([project.pk])[project.pk], expected)
    receipt = SimpleNamespace(kind="planning.receipt", actor_id=a.agent_id,
                              data=dict(sequence=first.sequence, reservation_id="reserva-a"))

    def projected(*bookings, receipts=(receipt,), opened=True):
        rows = [SimpleNamespace(kind="planning.enable"), *joins, *bookings, first, *receipts, second]
        if opened:
            rows.extend((opening, late_entry))
        return {number: str(entry.pk) for number, entry in _visible_links(rows)}

    booking = SimpleNamespace(kind="market.reserve", actor_id=a.agent_id, data=dict(
        founder=True, role="round_proposal", agent_id=a.agent_id, session_id=back.session_id,
        reservation_id="reserva-a", tracking_url=original["tracking_url"]))
    check.assertEqual(projected(receipts=()), {})
    check.assertEqual(projected(), {})
    check.assertEqual(projected(booking), {})
    booking.data["tracking_url"] = reconnected["tracking_url"]
    check.assertEqual(projected(booking, opened=False), {})
    check.assertEqual(projected(booking, receipts=()), {})
    check.assertEqual(projected(booking, booking), {})
    check.assertEqual(projected(booking), {first.sequence: reconnected["tracking_id"]})
    receipt.data["sequence"] = second.sequence
    check.assertEqual(projected(booking), {})

    sent = post(*args, session=back, request_id="posterior", kind="message", body="Tras la reconexión")
    check.assertEqual(public_links([project.pk], until=opening.sequence)[project.pk], expected)
    expected[UUID(reconnected["tracking_id"])] = dict(question="P1", alias=alias, first_post=sent["sequence"])
    check.assertEqual(public_links([project.pk])[project.pk], expected)


def check_pair_versions(admin, session, profile):
    """Un par público solo se conserva en la versión y los cortes que lo muestran."""
    from urllib.parse import urlencode
    from django.http import QueryDict
    from django.test.html import parse_html
    from pruebas.idioma_case import elements
    from pruebas.structure_case import debate
    from servidor.administracion.lectura import _compare_round, _proposal_selection
    from servidor.administracion.proyectos import activate
    from servidor.agentes.canales import join_channel
    from servidor.investigacion.grafo import reopen
    from servidor.investigacion.history import record_version
    from servidor.investigacion.rondas import propose, public_round, reveal

    project = activate(user=admin, question="¿Qué tarifa corresponde a cada turno?")
    node = split_example(project).data["children"][0]
    pid, event, question = project.pk, node["event_id"], node["question_id"]
    url = f"/p/{pid}/"
    reader = client()
    keys = ("position_query", "time_query", "present_query", "browse_query",
            "network_query", "period_query", "scope_query")
    members = [replace(session, agent_id=f"par-{i}", session_id=f"par-privada-{i}") for i in (1, 2)]
    for member, alias in zip(members, ("Eco", "Loma"), strict=True):
        join_channel(pid, event, session=member, profile=dict(profile, agent_id=member.agent_id, alias=alias))
    base = dict(general_objective="Tarifa por turno", specific_objectives=["Comparar"],
                assumptions=[], sources=["Catálogo ficticio"])
    first = propose(pid, event, actor_id=members[0].agent_id, proposal=base)
    second = propose(pid, event, actor_id=members[1].agent_id,
                     proposal=dict(base, general_objective="Tarifa por hora"))
    opening = reveal(pid, event, actor_id="equipo", reason="Contrastar las dos tarifas")
    pair = dict(primera=str(first.sequence), segunda=str(second.sequence))
    params = QueryDict(urlencode(pair))

    def compare(round_, expected, **options):
        comparison, selected = _proposal_selection(round_, params)
        check.assertEqual(selected, expected)
        context = dict(round=round_, **{key: {"pregunta": question} for key in keys})
        check.assertEqual(_compare_round(context, params), expected)
        for key in keys:
            check.assertEqual(context[key], dict(pregunta=question, **expected))
        response = reader.get(url, dict(pregunta=question, **pair, **options))
        check.assertEqual(response.status_code, 200)
        doc = parse_html(response.content.decode())
        if expected:
            check.assertFalse(comparison["invalid"])
            check.assertEqual(context["pair_query"], {"pregunta": question})
            check.assertEqual(context["proposal_query"], urlencode(pair))
            check.assertTrue(context["show_comparison"])
            check_pair(doc, first.sequence, second.sequence)
            return
        check.assertTrue(not comparison or comparison["invalid"])
        for entry in (first, second):
            check.assertFalse(any(elements(doc, id=f"propuesta-{entry.sequence}")))
        for link in elements(doc, "a"):
            carried = parse_qs(urlsplit(dict(link.attributes).get("href", "")).query)
            for name in pair:
                check.assertTrue(set(pair.values()).isdisjoint(carried.get(name, [])))

    compare(public_round(pid, event), pair)
    compare(public_round(pid, event, until=opening.sequence - 1), {}, corte=opening.sequence - 1)
    revised = record_version(event_id=uuid4().hex, project_id=pid, question_id=question, version=2,
                             text="¿Qué tarifa corresponde a cada turno de dos horas?", author_id="Ana",
                             origin="acta", rule_id="R", rule_version=1, reason="Ensayo de otra versión")
    reopen(pid, user=admin, previous_event=event, event_id=revised.pk, reason="Cambiar la unidad")
    debate(project, revised.pk, "Comparar la tarifa de dos turnos")
    compare(public_round(pid, revised.pk), {})


def check_historical_tracking(admin, session, profile):
    """Una misma firma en dos preguntas conserva dos historiales independientes."""
    from types import SimpleNamespace
    from pruebas.structure_case import debate
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.lectura import _return_to_question
    from servidor.administracion.proyectos import activate
    from servidor.agentes.canales import join_channel, post, public_tracking
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.grafo import reopen
    from servidor.investigacion.history import record_version

    project = activate(user=admin, question="¿Qué tarifa histórica corresponde a cada sala?")
    pid = project.pk
    first, sister = split_example(project).data["children"][:2]
    event = first["event_id"]
    original, other = (join_channel(pid, node["event_id"], session=session, profile=profile)
                       for node in (first, sister))
    check.assertNotEqual(original["tracking_url"], other["tracking_url"])
    check.assertEqual(original["author"]["alias"], other["author"]["alias"])
    reader = client()

    def publish(joined, label):
        key = joined["event_id"]
        message = post(pid, key, session=session, request_id="m", kind="message", body="Mensaje " + label)
        source = submit_source(project_id=pid, event_id=key, contribution_id=uuid4(), citation="Fuente " + label)
        claim = post(pid, key, session=session, request_id="a", kind="contribution", body="Aporte " + label,
                     message_sequence=message["sequence"], source_id=str(source.pk))
        with editing(pid) as locked:
            review = append(locked, key, kind="trial.review", actor_id="Nadir",
                            reason="Dictamen " + label, data=dict(target=claim["sequence"]))
        references = (message["body"], claim["body"], review.reason,
                      f'publicacion-{claim["sequence"]}', f'#actividad-{review.sequence}')
        return [message, claim], references, review.sequence

    def read(joined, entries, *, reserved=False, visible=(), hidden=()):
        expected = dict(joined, entries=entries, author=None if reserved else joined["author"])
        check.assertEqual(public_tracking(pid, joined["tracking_id"]), expected)
        response = reader.get(joined["tracking_url"])
        check.assertEqual(response.status_code, 200)
        page = response.content.decode()
        check.assertIn(f'Seguimiento público · {joined["question_id"]} · v1', page)
        check.assertEqual(profile["alias"] in page, not reserved)
        for text in visible:
            check.assertIn(text, page)
        for text in hidden:
            check.assertNotIn(text, page)

    debate(project, sister["event_id"], "Comparar la tarifa de la segunda sala")
    foreign, references, _ = publish(other, "exclusivo de la hermana")
    read(other, foreign, visible=references)
    excluded = (*references, other["tracking_url"])
    read(original, [], reserved=True, hidden=excluded)
    debate(project, event, "Comparar la tarifa de la primera sala")
    read(original, [], hidden=excluded)
    own, visible, visible_cut = publish(original, "propio del historial")
    read(original, own, visible=visible, hidden=excluded)
    late = join_channel(pid, event, session=replace(session, agent_id="alta-final", session_id="privada-final"),
                        profile=dict(profile, agent_id="alta-final", alias="Cauce"))
    private = timeline(pid).get(pk=late["tracking_id"]).sequence
    foreign_post = post(pid, sister["event_id"], session=session, request_id="ajeno", kind="message",
                        body="Publicación ajena a la versión archivada")
    check.assertLess(visible_cut, private)
    check.assertLess(private, foreign_post["sequence"])
    revised = record_version(event_id=uuid4().hex, project_id=pid, question_id=first["question_id"], version=2,
                             text="¿Cuál es la tarifa histórica reformulada?", author_id="Ana", origin="acta",
                             rule_id="R", rule_version=1, reason="Ensayo de reformulación")
    reopen(pid, user=admin, previous_event=event, event_id=revised.pk, reason="Reformular el historial")
    read(original, own, visible=visible, hidden=excluded)
    question = SimpleNamespace(pk=event, project_id=pid, question_id=first["question_id"])
    check.assertEqual(_return_to_question(question), dict(pregunta=question.question_id, corte=visible_cut))
    archived = reader.get(original["tracking_url"]).content.decode()
    back, = re.findall(r'href="([^"]+)#canal"', archived)
    agent, = re.findall(r'class="link profile-link" href="([^"]+)"', archived)
    for href in (back, agent):
        query = parse_qs(urlsplit(unescape(href)).query)
        check.assertEqual(query["pregunta"], [question.question_id])
        check.assertEqual(query["corte"], [str(visible_cut)])
        check.assertEqual(reader.get(unescape(href)).status_code, 200)
    check.assertNotIn(foreign_post["body"], archived)
    check.assertNotIn("reformulada", archived)


def check_objection_help_link():
    """La ayuda de una objeción conserva el destino aunque el aporte quede fuera del lote."""
    from servidor.administracion.lectura import _link_objections

    pid = uuid4().hex
    claim, objection, card = 11, 14, 19
    links = {objection: dict(help_requests=[dict(sequence=card)], help_sequence=card)}

    def challenge():
        return dict(sequence=objection, kind="objection", target_sequence=claim,
                    objection_status=dict(sequence=None, state="pendiente"))

    def destination(post):
        parts = urlsplit(post["help_url"])
        check.assertEqual(parts.path, f"/p/{pid}/")
        check.assertEqual(parse_qs(parts.query), dict(pregunta=["P1"], corte=[str(card)]))
        return post["help_url"]

    contribution = dict(sequence=claim, kind="contribution", message_sequence=7)
    channel = [contribution, challenge()]
    _link_objections(channel, links, project_id=pid, query={"pregunta": "P1"})
    page = [post for post in channel if post["sequence"] > claim]
    check.assertEqual([post["sequence"] for post in page], [objection])
    batch_url = destination(page[0])
    check.assertEqual(page[0]["help_sequence"], card)
    check.assertNotIn("help_url", contribution)
    tracked = challenge()
    _link_objections([tracked], links, project_id=pid, query={"pregunta": "P1"})
    check.assertEqual(destination(tracked), batch_url)
    plain = challenge()
    _link_objections([plain], links)
    check.assertEqual(plain["help_sequence"], card)
    check.assertNotIn("help_url", plain)
    bare = challenge()
    _link_objections([bare], {}, project_id=pid, query={"pregunta": "P1"})
    check.assertNotIn("help_url", bare)


def check_leaf_channel(admin):
    """La hoja elegida, el canal y la reserva deben citar la misma versión."""
    import json
    from django.test.html import parse_html
    from pruebas.asignacion_aportes_case import simultaneous
    from pruebas.hojas_case import deliberate, split
    from pruebas.idioma_case import elements
    from pruebas.panel_case import pause
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate_trial, open_trial_debate
    from servidor.agentes import canales, mercado
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.memoria import session_brief
    from servidor.investigacion import grafo
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.history import record_version

    project, (choice, _) = activate_trial(user=admin, attempt=uuid4(), question="¿Por qué sendero tardamos menos?",
                                          context="Recorridos ficticios de la ribera")
    key = project.pk
    open_trial_debate(key, user=admin)
    first, other = split(project, project.root_id, choice).data["children"]
    question = first["question_id"]

    def revise(previous, version):
        title = f"¿Cuánto dura el recorrido del tramo {version}?"
        updated = record_version(project_id=key, question_id=question, event_id=uuid4().hex, version=version,
                                 text=title, author_id="Equipo", origin="Ensayo", reason="Precisar el recorrido",
                                 rule_id=project.root.rule_id, rule_version=project.root.rule_version)
        grafo.reopen(key, user=admin, previous_event=previous, event_id=updated.pk, reason="Precisar el recorrido")
        return updated.pk

    event = revise(first["event_id"], 2)
    deliberate(project, grafo.snapshot(key).nodes[question])
    decision = deliberate(project, other)
    work = {uid: mercado.LeafWork("observación", 10, 500) for uid in (event, other["event_id"])}
    tasks = mercado.publish_trial_tasks(key, user=admin, cut=decision.sequence, work=work)
    session = mercado.Session("Sol", "sesión-ribera", frozenset({"observación"}), 30, 5000,
                              questions=frozenset({question}))
    profile = dict(agent_id=session.agent_id, alias="Sol", kit_version="0.4.0",
                   technology=dict(model="Ensayo", model_version=None, environment_version="1",
                                   instructions_version="2", source="agent"))
    task = mercado.select_task(key, session=session, task_id=tasks[question].data["task_id"])
    source = submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                           citation="Bitácora ficticia de la ribera", passage="Lunes de 9 a 9.20, sin paradas.")
    previous = submit_source(project_id=key, event_id=first["event_id"], contribution_id=uuid4(),
                             citation="Bitácora de la versión anterior")
    data = dict(session=session, profile=profile, request_id="envío-ribera", source_id=source.pk,
                task_id=task["task_id"], task_version=task["task_version"], scope="metodo",
                message="¿Cuánto duró el recorrido?", contribution="El lunes fueron veinte minutos.",
                objection="Mi estimación omite las paradas.")

    def send(**changes):
        return canales.simulate_leaf_channel(key, event, **(data | changes))

    records = timeline(key).filter(kind__startswith="channel.")
    for change in (dict(task_id=tasks[other["question_id"]].data["task_id"]), dict(task_version="t2"),
                   dict(source_id=previous.pk), dict(objection=" ")):
        with check.assertRaises(ValueError):
            send(**change)
    for denied in (replace(session, questions=frozenset({other["question_id"]})), replace(session, tokens=0)):
        with check.assertRaises(PermissionDenied):
            send(session=denied)
    # Interrumpir el tercer envío. Ni el alta ni los dos mensajes
    # previos deben quedar comprometidos fuera de la transacción.
    publish = canales.post

    def interrupted(*args, **kwargs):
        if kwargs["kind"] == "objection":
            raise OSError("Corte antes de la objeción")
        return publish(*args, **kwargs)

    with patch.object(canales, "post", interrupted), check.assertRaises(OSError):
        send()
    connection.close()
    check.assertFalse(records.exists())
    outcome, retry = simultaneous(lambda _: send(), range(2))
    check.assertEqual(outcome, retry)
    check.assertEqual((outcome["event_id"], outcome["version"], outcome["target_version"]), (event, 2, "V2"))
    check.assertFalse(timeline(key).filter(kind="market.reserve").exists())
    lease = mercado.reserve_task(key, session=session, task_id=task["task_id"], task_version=task["task_version"],
                                 role=task["role"], slot_id=task["slot_ids"][0])
    check.assertEqual(outcome["tracking_url"], lease["tracking_url"])
    connection.close()
    check.assertEqual(send(source_id=str(source.pk)), outcome)
    with check.assertRaises(ValueError):
        send(objection="Texto distinto")
    public = canales.public_tracking(key, outcome["tracking_id"])
    check.assertEqual(public["entries"], outcome["entries"])
    sent, claim, challenge = public["entries"]
    check.assertEqual(claim["message_sequence"], sent["sequence"])
    check.assertEqual(claim["source_id"], str(source.pk))
    check.assertEqual((challenge["target_sequence"], challenge["target_version"]), (claim["sequence"], 2))
    check.assertEqual(challenge["objection_status"]["state"], "pendiente")
    check.assertTrue(all(item["verdict"] is None and not item["permissions_changed"] for item in public["entries"]))
    check.assertEqual(canales.public_tracking(key, outcome["tracking_id"], until=claim["sequence"])["entries"],
                      [sent, claim])
    brief = session_brief(key, session=session, event_id=event, task_id=task["task_id"],
                          task_version=task["task_version"], research_margin=500, handoff_margin=500)
    context = [json.loads(line) for line in brief["context"].splitlines()]
    check.assertEqual([part["kind"] for part in context], ["question", "objection", "source", "contribution"])
    check.assertEqual(context[1]["target_sequence"], claim["sequence"])
    for lang, labels in (("es", ("Mensaje", "Aporte con fuente", "Objeción")),
                         ("en", ("Message", "Contribution with a source", "Objection"))):
        page = client().get(lease["tracking_url"], HTTP_ACCEPT_LANGUAGE=lang).content.decode()
        for hidden in (session.session_id, data["request_id"], lease["reservation_id"]):
            check.assertNotIn(hidden, page)
        stream, = elements(parse_html(page), id="mensajes")
        for post, entry, label in zip(elements(stream, "li"), public["entries"], labels, strict=True):
            check.assertEqual(dict(post.attributes)["id"], f'publicacion-{entry["sequence"]}')
            check.assertIn(label, post)
    pause(project, admin, "pause")
    check.assertEqual(send(), outcome)
    with check.assertRaises(Rejected):
        send(request_id="otra")
    pause(project, admin, "resume")
    revise(event, 3)
    check.assertEqual(send(), outcome)
    with check.assertRaises(Rejected):
        send(request_id="otra")
    check.assertEqual(list(records.values_list("kind", flat=True)), ["channel.join", *canales.CONVERSATION])


def check_cited_names(pid, event, objection, session):
    """La cita de un homónimo en Red conserva las dos firmas en el seguimiento."""
    from django.db import transaction
    from django.test.html import parse_html
    from pruebas.idioma_case import elements
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.red import agent_mark

    alias = objection["author"]["alias"]
    signer = alias + " · " + agent_mark(alias)["key"][:6]
    objector = alias + " · " + agent_mark(session.agent_id)["key"][:6]
    long_name = "BrisaDelNorte" * 8 + " <azul> & Sol"
    with transaction.atomic():
        with editing(pid) as locked:
            for who in (alias, long_name):
                append(locked, event, kind="trial.review", actor_id=who, reason="Examen de la tarifa",
                       data=dict(target=objection["target_sequence"], objection=objection["sequence"]))
        for lang in ("es", "en"):
            page = client().get(objection["tracking_url"], HTTP_ACCEPT_LANGUAGE=lang)
            doc = parse_html(page.content.decode())
            effect, = elements(doc, id="efecto")
            for item, reviewer in zip(elements(effect, "li"), (signer, long_name), strict=True):
                note, = elements(item, "p", **{"class": "citation-pending"})
                check.assertIn(objector, note)
                check.assertIn(reviewer, item)
                check.assertIn("Estrella", item)
                check.assertNotIn("Luna", item)
            check.assertNotIn(session.session_id, page.content.decode())
            check.assertFalse(any(elements(doc, "azul")))
        transaction.set_rollback(True)


def switch_at_post(reader, document, fragment, language):
    """Enviar el botón del fragmento del debate sin reconstruir el retorno."""
    from pruebas.idioma_selector import check_language_button, elements, language_destination

    fallback, = elements(document, "noscript", **{"class": "post-language"})
    form, = elements(fallback, "form", method="post", action="/idioma/")
    key = "sintesis" if fragment == "sintesis-debate" else fragment.split("-", 1)[1]
    button, = elements(form, "button", name="next", lang=language, id=f"idioma-{key}")
    check_language_button(button, language)
    fields = {dict(field.attributes)["name"]: dict(field.attributes)["value"]
              for field in (*elements(form, "input", type="hidden"), button)}
    check.assertEqual(fields["language"], language)
    check.assertEqual(fields["next"], language_destination(document) + "#" + fragment)
    change = reader.post(dict(form.attributes)["action"], fields)
    check.assertEqual((change.status_code, change.url), (302, fields["next"]))
    landing = reader.get(change.url)
    check.assertEqual((landing.status_code, landing.headers["Content-Language"]), (200, language))
    return landing


def check_channel_updates(project, other):
    """Río responde después de la primera lectura. La cita pertenece al lote anterior."""
    from django.shortcuts import render
    from django.template.loader import render_to_string
    from django.test.html import parse_html
    from django.utils.translation import override
    from pruebas.idioma_case import elements, language_destination, switch_language
    from pruebas.replica_case import join
    from pruebas.structure_case import debate
    from servidor.administracion.fuentes import submit_source
    from servidor.agentes.canales import post, public_channel
    from servidor.investigacion.objeciones import answer_objection
    from servidor.investigacion.red import agent_mark

    args = project.pk, project.root_id
    url = f"/p/{project.pk}/"
    guest = client()
    nube, account = join(*args, "Nube", credit_name="Observatorio ficticio")
    rio, critic = join(*args, "Río")
    page = parse_html(guest.get(url).content.decode())
    stream, = elements(page, id="mensajes")
    endpoint = dict(stream.attributes)["data-updates"]
    check.assertEqual(endpoint, url + "canal/P1/1/")
    check.assertTrue(any(elements(page, "button", id="seguir", **{"aria-pressed": "false"})))
    controls, = elements(page, "div", **{"class": "channel-actions"})
    check.assertIn("hidden", dict(controls.attributes))
    for private in ("Nube", "Río", "Observatorio ficticio", account["tracking_url"], critic["tracking_url"]):
        check.assertNotIn(private, str(page))
    check.assertEqual(guest.get(endpoint, {"despues": 0}).status_code, 204)
    debate(project, project.root_id, "Medir el coste por hora")
    check.assertEqual(guest.get(endpoint, {"despues": 0}).status_code, 204)

    def source(title):
        item = submit_source(project_id=project.pk, event_id=project.root_id,
                             contribution_id=uuid4(), citation=title)
        return str(item.pk)

    message = post(*args, session=nube, kind="message", request_id="m",
                   body="Cálculo inicial. " + "¿Cuánto dura el turno? " * 8 + "Falta comprobarlo.")
    claim = post(*args, session=nube, kind="contribution", request_id="a", language="es",
                 body="Si el turno dura una hora, son 12 EUR/h. <b>Supuesto</b>",
                 message_sequence=message["sequence"], source_id=source("Tarifa por turno"))
    before = guest.get(url).content.decode()
    check.assertNotIn("Río", before)
    check.assertNotIn(critic["tracking_url"], before)
    # La fuente ajena ya existía al publicar la cita. La fecha por sí sola no la descarta.
    twin = submit_source(project_id=other.pk, event_id=other.root_id,
                         contribution_id=uuid4(), citation="Anexo de duración")
    response = dict(session=rio, kind="objection", request_id="o", language="en",
                    target_sequence=claim["sequence"], target_version=1, source_id=source("Anexo de duración"),
                    body="The shift lasts two hours. The hourly cost is 6 EUR.")
    reply = post(*args, **response)
    check.assertEqual(post(*args, **response), reply)
    check.assertFalse(reply["permissions_changed"])
    check.assertIsNone(reply["verdict"])
    check.assertEqual(public_channel(*args, until=claim["sequence"]), [message, claim])
    check.assertNotIn(reply["body"], guest.get(account["tracking_url"]).content.decode())
    check.assertEqual(guest.get(endpoint, {"despues": reply["sequence"]}).status_code, 204)
    for suffix in ("", "?despues=-1", "?despues=0&despues=1", "?despues=0&corte=1",
                   "?despues=1.0", f"?despues={2**63}"):
        check.assertEqual(guest.get(endpoint + suffix).status_code, 404)
    for wrong in (endpoint.replace("/1/", "/2/"), endpoint.replace(project.pk, "inexistente")):
        check.assertEqual(guest.get(wrong, {"despues": 0}).status_code, 404)
    # La otra P1 v1 existe, pero no tiene publicaciones de esta colaboración.
    check.assertEqual(guest.get(endpoint.replace(project.pk, other.pk), {"despues": 0}).status_code, 204)

    def check_posts(stream, expected, lang, channel_url=""):
        # El HTML inicial debe bastar para recorrer el hilo, incluso si faltan
        # números porque entre dos publicaciones se registró una fuente.
        items = list(elements(stream, "li"))
        check.assertEqual([dict(item.attributes)["id"] for item in items],
                          [f'publicacion-{post["sequence"]}' for post in expected])
        number = "N.º" if lang == "es" else "No."
        for item, entry in zip(items, expected, strict=True):
            link, = elements(item, "a", **{"class": "permalink"})
            check.assertEqual(dict(link.attributes)["href"], channel_url + f'#publicacion-{entry["sequence"]}')
            check.assertIn(f'{number} {entry["sequence"]} · v{entry["version"]}', link)
            body, = elements(item, "p", lang=entry["language"] or "und")
            check.assertIn(entry["body"], body)
        if reply in expected:
            item, = elements(stream, id=f'publicacion-{reply["sequence"]}')
            quote, = elements(item, "a", **{"class": "quote"})
            attrs = dict(quote.attributes)
            check.assertEqual(attrs["href"], channel_url + f'#publicacion-{claim["sequence"]}')
            relation, = elements(item, "p", id=attrs["aria-describedby"])
            check.assertIn("Río cuestiona el aporte de Nube." if lang == "es" else
                           "Río challenges Nube’s contribution.", relation)
            check.assertIn(f'{number} {claim["sequence"]} · v{claim["version"]}', quote)
            check.assertIn(claim["body"], next(elements(quote, "span", lang="es")))

    for lang, label in (("es", "Original en inglés"), ("en", "English original")):
        # El resumen cuenta todo el canal, aunque solo se entregue la última intervención.
        summary = "3 publicaciones" if lang == "es" else "3 posts"
        full = parse_html(guest.get(url, HTTP_ACCEPT_LANGUAGE=lang).content.decode())
        stream, = elements(full, id="mensajes")
        check.assertEqual(dict(stream.attributes)["data-summary"], summary)
        check_posts(stream, [message, claim, reply], lang)
        contribution, = elements(stream, id=f'publicacion-{claim["sequence"]}')
        check.assertIn("Observatorio ficticio", contribution)
        excerpt, = elements(contribution, "a", href=f'#publicacion-{message["sequence"]}')
        check.assertNotIn("aria-describedby", dict(excerpt.attributes))
        check.assertIn("Cálculo inicial", next(elements(excerpt, "span", lang="und")))
        check.assertNotIn("Falta comprobarlo.", excerpt)
        check.assertTrue(any(elements(contribution, "a", href=f'/fuentes/{claim["source_id"]}/?mensaje={claim["sequence"]}')))
        result = guest.get(endpoint, {"despues": claim["sequence"]}, HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual((result.status_code, result.headers["Content-Language"]), (200, lang))
        check.assertIn("no-store", result.headers["Cache-Control"])
        html = result.content.decode()
        for token in ("session_key", "request_id", "join_sequence", rio.session_id, nube.session_id,
                      "Observatorio ficticio", account["tracking_url"], "Tarifa por turno", "<b>Supuesto</b>"):
            check.assertNotIn(token, html)
        doc = parse_html(html)
        group, = elements(doc, "ol", **{"data-count": "3", "data-updates": endpoint})
        check.assertEqual(dict(group.attributes)["data-summary"], summary)
        check_posts(group, [reply], lang)
        bubble, = elements(group, "li")
        check.assertEqual(dict(bubble.attributes)["id"], f'publicacion-{reply["sequence"]}')
        mark = agent_mark("Río")
        check.assertTrue(any(elements(bubble, "circle", fill=mark["color"])))
        check.assertTrue(any(elements(bubble, "path", d=mark["symbol"])))
        clock, = elements(bubble, "time", datetime=reply["received_at"])
        time = datetime.fromisoformat(reply["received_at"]).strftime("%H:%M:%S %Z")
        check.assertEqual(dict(clock.attributes)["data-clock"], time)
        check.assertIn(time, clock)
        tag, = elements(bubble, "span", **{"class": "tag trial"})
        check.assertIn("Objeción" if lang == "es" else "Objection", tag)
        author, = elements(bubble, "a", **{"class": "speaker"})
        profile = urlsplit(dict(author.attributes)["href"])
        check.assertEqual((profile.path, profile.fragment), (url, "seleccion-red"))
        check.assertEqual(parse_qs(profile.query), dict(vista=["red"], pregunta=["P1"], agente=[mark["key"]]))
        quote, = elements(bubble, "a", href=f'#publicacion-{claim["sequence"]}')
        check.assertIn("Nube", quote)
        check.assertIn("Aporte con fuente" if lang == "es" else "Contribution with a source", quote)
        for value in (label, "Río", "Anexo de duración"):
            check.assertIn(value, bubble)
        check.assertTrue(any(elements(bubble, "a", href=critic["tracking_url"])))
        check.assertTrue(any(elements(bubble, "a", href=f'/fuentes/{reply["source_id"]}/?mensaje={reply["sequence"]}')))
        tracking = parse_html(guest.get(critic["tracking_url"], HTTP_ACCEPT_LANGUAGE=lang).content.decode())
        tracked, = elements(tracking, id="mensajes")
        check_posts(tracked, [reply], lang, url + "?pregunta=P1")
        link, = elements(tracking, "input", id="url")
        check.assertEqual(dict(link.attributes)["value"], "http://localhost" + critic["tracking_url"])
        check.assertTrue(any(elements(tracking, "a", href=url + "?pregunta=P1#canal")))

    check_batch_quotes(project, twin, claim, reply, endpoint)

    # Seguir cada enlace de fuente y su regreso, también después de cambiar de idioma.
    reader = client()
    conversation = parse_html(reader.get(url).content.decode())
    for entry in (claim, reply):
        fragment = f'publicacion-{entry["sequence"]}'
        item, = elements(conversation, id=fragment)
        line, = elements(item, "div", **{"class": "source-line"})
        source_link, = elements(line, "a")
        source_page = parse_html(reader.get(dict(source_link.attributes)["href"]).content.decode())
        english = parse_html(switch_language(reader, source_page, "en"))
        back, = elements(english, "a", **{"class": "source-back"})
        destination = dict(back.attributes)["href"]
        check.assertEqual(destination, url + "?pregunta=P1#" + fragment)
        landing = reader.get(destination)
        for lang in ("en", "es"):
            check.assertEqual((landing.status_code, landing.headers["Content-Language"]), (200, lang))
            doc = parse_html(landing.content.decode())
            live, = elements(doc, "ol", id="mensajes", **{"data-updates": endpoint})
            check_posts(live, [message, claim, reply], lang)
            check.assertTrue(any(elements(doc, "button", id="seguir", **{"aria-pressed": "false"})))
            if lang == "en":
                check.assertEqual(parse_qs(urlsplit(language_destination(doc)).query)["pregunta"], ["P1"])
                landing = switch_at_post(reader, doc, fragment, "es")

    earlier = guest.get(url, {"corte": claim["sequence"]}).content.decode()
    stream, = elements(parse_html(earlier), id="mensajes")
    check_posts(stream, [message, claim], "es")
    for token in ("Río", "Anexo de duración", "data-updates", 'id="seguir"', "fetch("):
        check.assertNotIn(token, earlier)
    page = guest.get(url, {"corte": reply["sequence"]})
    for lang in ("es", "en"):
        check.assertEqual(page.headers["Content-Language"], lang)
        doc = parse_html(page.content.decode())
        check.assertEqual(dict(doc.attributes)["lang"], lang)
        check.assertFalse(any(elements(doc, id="seguir")))
        stream, = elements(doc, id="mensajes")
        check_posts(stream, [message, claim, reply], lang)
        item, = elements(doc, id=f'publicacion-{reply["sequence"]}')
        check.assertIn("Anexo de duración", item)
        check.assertIn(reply["body"], item)
        check.assertNotIn("/fuentes/", str(item))
        check.assertNotIn("/seguimiento/", str(item))
        author, = elements(item, "a", **{"class": "speaker"})
        profile = dict(author.attributes)["href"]
        params = parse_qs(urlsplit(profile).query)
        check.assertEqual(params, dict(vista=["red"], pregunta=["P1"], corte=[str(reply["sequence"])],
                                       agente=[agent_mark("Río")["key"]]))
        detail, = elements(parse_html(guest.get(profile).content.decode()), id="seleccion-red")
        check.assertIn("Río", detail)
        if lang == "es":
            target = language_destination(doc)
            query = parse_qs(urlsplit(target).query)
            check.assertEqual((query["pregunta"], query["corte"]), (["P1"], [str(reply["sequence"])]))
            page = switch_at_post(guest, doc, f'publicacion-{claim["sequence"]}', "en")

    # Solo en la plantilla. El registro rechaza aportes sin fuente, pero una
    # referencia bibliográfica suelta tampoco debe generar un enlace inválido.
    partial = dict(claim, source_id=None, citation="Tarifa sin enlace")
    for lang, label in (("es", "Aporte"), ("en", "Contribution")):
        with override(lang):
            for context in ({}, {"tracking": True}, {"history": True}):
                html = render_to_string("portal/mensajes.html", dict(context, entries=[partial]))
                check.assertIn("Tarifa sin enlace", html)
                marker = "Referencia de solo texto" if lang == "es" else "Text-only reference"
                check.assertEqual(marker in html, not context.get("tracking"))
                check.assertNotIn("/fuentes/", html)
                tag, = elements(parse_html(html), "span", **{"class": "tag"})
                check.assertEqual(tag.children, [label])

    # Una respuesta posterior a la última publicación solo avanza el cursor una vez.
    examiner, _ = join(*args, "Faro")
    check.assertEqual(guest.get(endpoint, {"despues": reply["sequence"]}).status_code, 204)
    resolved = answer_objection(*args, session=examiner, authorize=lambda *ctx: ctx[2] == examiner,
                                request_id="examen", objection_sequence=reply["sequence"], state="en_evaluacion",
                                response="Confirmar la duración antes de fijar la tarifa.")
    check.assertGreater(resolved, reply["sequence"])
    with patch("servidor.administracion.lectura.render", wraps=render) as rendered:
        batch = guest.get(endpoint, {"despues": reply["sequence"]})
    check.assertEqual(batch.status_code, 200)
    context = rendered.call_args.args[2]
    check.assertEqual(context["entries"], [])
    check.assertEqual(context["channel_cursor"], resolved)
    update, = context["status_updates"]
    check.assertEqual(update["sequence"], reply["sequence"])
    check.assertEqual(update["objection_status"]["state"], "en_evaluacion")
    html = batch.content.decode()
    group, = elements(parse_html(html), "ol", **{"data-count": "3", "data-updates": endpoint})
    check.assertIn(str(resolved), dict(group.attributes).values())
    check.assertIn(f'estado-{reply["sequence"]}', html)
    for _ in range(2):
        check.assertEqual(guest.get(endpoint, {"despues": resolved}).status_code, 204)


def check_batch_quotes(project, twin, claim, reply, endpoint):
    """Dos objeciones citan el mismo aporte anterior al lote. Solo una aporta otra fuente."""
    from django.db import transaction
    from django.test.html import parse_html
    from pruebas.idioma_case import elements
    from pruebas.replica_case import join
    from servidor.administracion.lectura import _message_sources
    from servidor.agentes.canales import post, public_channel

    args = project.pk, project.root_id
    check.assertGreater(reply["sequence"], claim["sequence"])
    with transaction.atomic():
        member, _ = join(*args, "Cauce")
        quiet = post(*args, session=member, kind="objection", request_id="o-sin-fuente", language="es",
                     target_sequence=claim["sequence"], target_version=1,
                     body="La duración del turno sigue sin confirmarse.")
        batch = client().get(endpoint, {"despues": claim["sequence"]}, HTTP_ACCEPT_LANGUAGE="es")
        check.assertEqual(batch.status_code, 200)
        html = batch.content.decode()
        check.assertNotIn("Tarifa por turno", html)
        check.assertNotIn(str(twin.pk), html)
        group, = elements(parse_html(html), "ol", **{"data-count": "4", "data-updates": endpoint})
        cited, bare = elements(group, "li")
        for item, entry in ((cited, reply), (bare, quiet)):
            check.assertEqual(dict(item.attributes)["id"], f'publicacion-{entry["sequence"]}')
            quote, = elements(item, "a", **{"class": "quote"})
            check.assertEqual(dict(quote.attributes)["href"], f'#publicacion-{claim["sequence"]}')
            check.assertIn("Aporte con fuente", quote)
        check.assertIn("Anexo de duración", cited)
        own = f'/fuentes/{reply["source_id"]}/?mensaje={reply["sequence"]}'
        check.assertTrue(any(elements(cited, "a", href=own)))
        check.assertFalse(any(elements(bare, **{"class": "source-line"})))
        check.assertNotIn("/fuentes/", str(bare))
        check.assertNotIn("Anexo de duración", str(bare))
        originals = {entry["sequence"]: entry for entry in public_channel(*args)}
        entries = [originals[reply["sequence"]], originals[quiet["sequence"]]]
        resolved = _message_sources(project.pk, entries, originals, None)
        check.assertEqual({number: source.pk for number, source in resolved.items()},
                          {entry["sequence"]: UUID(entry["source_id"]) for entry in (claim, reply)})
        forged = dict(originals)
        forged[reply["sequence"]] = dict(originals[reply["sequence"]], source_id=str(twin.pk))
        check.assertEqual(set(_message_sources(project.pk, entries, forged, None)), {claim["sequence"]})
        transaction.set_rollback(True)


def check_agent_network(project, session, profile):
    """Mismo alias en dos identidades, varias tecnologías y un cambio de nombre."""
    from django.test.html import parse_html
    from pruebas.idioma_case import elements
    from pruebas.structure_case import debate
    from servidor.agentes.canales import join_channel, post
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.red import agent_mark
    from servidor.investigacion.rondas import discuss

    args = project.pk, project.root_id
    decision, _, _ = debate(project, project.root_id, "Calcular la duración")
    url = f"/p/{project.pk}/"
    guest = client()

    def publish(name, alias, model):
        author = replace(session, agent_id=name, session_id="privada-" + model)
        data = dict(profile, agent_id=name, alias=alias, credit_name=None,
                    technology=dict(profile["technology"], model=model))
        receipt = join_channel(*args, session=author, profile=data)
        message = post(*args, session=author, request_id="m1", kind="message", body="Mensaje de " + alias)
        return receipt, message["sequence"]

    def read(**query):
        result = guest.get(url, dict(vista="red", **query))
        check.assertEqual(result.status_code, 200)
        html = result.content.decode()
        for token in ("oferta-privada", "privada-", "declined", "session_key", "study_choice", "Luna"):
            check.assertNotIn(token, html)
        return parse_html(html)

    first, first_post = publish("Vega", "Brisa", "Modelo inicial")
    second, second_post = publish("Iris", "Brisa", "Otro modelo")
    later, last_post = publish("Vega", "Luz", "Modelo posterior")
    mark = agent_mark("Vega")
    other = agent_mark("Iris")
    check.assertNotEqual((mark["color"], mark["symbol"]), (other["color"], other["symbol"]))
    # La propuesta de Vega y su sesión pertenecen al mismo identificador acreditado.
    historical = read(corte=second_post, agente=mark["key"])
    roster, = elements(historical, "ul", **{"class": "inline roster"})
    names = [a.children[0] for a in elements(roster, "a")]
    check.assertEqual(len(set(names)), 3)
    check.assertEqual(sum(name.startswith("Brisa · ") for name in names), 2)
    check.assertIn("Modelo inicial", historical)
    for text in ("Otro modelo", "Modelo posterior", "Luz", "/seguimiento/"):
        check.assertNotIn(text, historical)
    for item, seq, model in ((first, first_post, "Modelo inicial"), (later, last_post, "Modelo posterior")):
        page = guest.get(item["tracking_url"]).content.decode()
        check.assertIn(f'fill="{mark["color"]}"', page)
        check.assertIn(f'd="{mark["symbol"]}"', page)
        check.assertIn(f'agente={mark["key"]}#seleccion-red', page)
        check.assertIn(model, page)
        check.assertNotIn("declined", page)
        check.assertNotIn("oferta-privada", page)
        live = read(agente=mark["key"])
        panel, = elements(live, id="seleccion-red")
        check.assertIn(model, panel)
        check.assertTrue(any(elements(panel, "a", href=item["tracking_url"])))
        check.assertTrue(any(elements(panel, "a", href=f"#actividad-{seq}")))
        check.assertFalse(any(elements(panel, "a", href=second["tracking_url"])))
        check.assertNotIn("Otro modelo", panel)
    check.assertNotIn("Modelo inicial", read(agente=mark["key"], desde=last_post))

    for i in range(6):
        publish(f"A{i}", f"Nombre {i}", f"Modelo {i}")
    dense = read()
    check.assertFalse(any(elements(dense, "svg", **{"class": "social"})))
    roster, = elements(dense, "ul", **{"class": "inline roster"})
    check.assertEqual(len(list(elements(roster, "a"))), 9)
    bonds, = elements(dense, "ul", **{"class": "bonds"})
    link, = elements(bonds, "a")
    detail = guest.get(url + dict(link.attributes)["href"]).content.decode()
    check.assertIn("Detalle del vínculo", detail)
    check.assertIn("Boletín mensual", detail)
    # Un cambio de alias o de herramienta posterior no altera el comentario original.
    check.assertIn("Vega propone ampliar la propuesta de Lira.", detail)
    check.assertNotIn("Modelo posterior", detail)

    # La propuesta es de Vega, la sugerencia de Iris y la aceptación de Vega.
    # Cada intervención conserva el alias publicado entonces en esa versión.
    publish("Iris", "Sol", "Modelo de Sol")
    original = decision["selected"]
    suggestion = discuss(*args, actor_id="Iris", target=original, action="corregir",
                         comment="Distinguir turno y hora", evidence="Anexo del turno")
    publish("Vega", "Alba", "Modelo de Alba")
    with editing(project.pk) as locked:
        accepted = append(locked, project.root_id, kind="trial.correction", actor_id="Vega",
                          reason="El turno dura dos horas.", data={"comment": suggestion.sequence, "language": "es"})
        append(locked, project.root_id, kind="trial.correction", actor_id="Vega",
               reason="Second acceptance", data={"comment": suggestion.sequence, "language": "en"})
    publish("Vega", "Otra", "Modelo futuro")
    for view in ("arbol", "lista", "mapa", "red"):
        for lang, proposal, acceptance in (
            ("es", "Sol propone corregir la propuesta de Vega.", "Alba acepta la corrección de Sol en el ensayo."),
            ("en", "Sol suggests correcting Vega’s proposal.", "Alba accepts Sol’s correction in the trial."),
        ):
            query = dict(vista=view, pregunta="P1")
            if view == "red":
                query["desde"] = accepted.sequence
            response = guest.get(url, query, HTTP_ACCEPT_LANGUAGE=lang)
            doc = parse_html(response.content.decode())
            card, = elements(doc, id=f"propuesta-{original}")
            note, = elements(doc, id=f"comentario-{suggestion.sequence}")
            check.assertIn("Vega", card)
            check.assertIn(proposal, note)
            check.assertIn(acceptance, note)
            check.assertNotIn("Otra", note)
            check.assertNotIn("Second acceptance", doc)
            if view == "red":
                item, = elements(doc, id=f"actividad-{accepted.sequence}")
                check.assertIn(acceptance, item)
                for value in (suggestion.reason, suggestion.data["evidence"], "Calcular la duración"):
                    check.assertNotIn(value, item)


def check_archived_links(project, session, profile, *, foreign):
    """Dos colaboraciones con igual alias en una pregunta que después se fusiona."""
    from django.db import transaction
    from django.test.html import parse_html
    from pruebas.idioma_case import elements
    from pruebas.structure_case import debate
    from servidor.administracion.fuentes import submit_source
    from servidor.agentes.canales import join_channel, post
    from servidor.agentes.mercado import publish_task, reserve_task
    from servidor.agentes.relevo import submit_delivery
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.grafo import merge
    from servidor.investigacion.rondas import discuss

    pid = project.pk
    children = {c["question_id"]: c["event_id"] for c in split_example(project).data["children"]}
    event = children["P17"]
    _, proposal, _ = debate(project, event, "Contrastar precios")

    def participate(index):
        active = replace(session, session_id=f"privada-{index}")
        join_channel(pid, event, session=active, profile=profile)
        message = post(pid, event, session=active, kind="message", request_id="m1",
                       body=f"Tarifa de ensayo {index}")
        return active, message

    _, first = participate(1)
    active, message = participate(2)
    links = {post["tracking_url"]: post["sequence"] for post in (first, message)}
    check.assertEqual(len(links), 2)
    source = submit_source(project_id=pid, event_id=event, contribution_id=uuid4(),
                           citation="Tarifas ficticias")
    item = post(pid, event, session=active, kind="contribution", request_id="c1",
                body="Precio por turno", message_sequence=message["sequence"], source_id=str(source.pk))
    with editing(pid) as locked:
        review = append(locked, event, kind="trial.review", actor_id="Nadir",
                        reason="Revisión de la tarifa", data=dict(target=item["sequence"]))
    last = discuss(pid, event, actor_id=active.agent_id, target=proposal.sequence, action="ampliar",
                   comment="Comparar antes de fusionar", evidence="Tarifas ficticias")
    # Un comprobante posterior al último mensaje sigue siendo de P17. Su número
    # de evento interno no es un corte que se pueda publicar como enlace al canal.
    active = replace(active, skills=frozenset({"cost"}))
    task = dict(task_id="verificar", role="check")
    publish_task(pid, event, **task, actor_id="sistema", target_version="V1", skill="cost",
                 estimated_minutes=5, estimated_tokens=50, priority=1, reason="Revisar el precio por turno")
    reservation = reserve_task(pid, session=active, **task, task_version="t1", slot_id="slot_1", now=0)
    delivered = submit_delivery(pid, session=active, delivery=dict(
        project_id=pid, question_id="P17", task_id=task["task_id"], task_version="t1",
        session_id=active.session_id, reservation_id=reservation["reservation_id"], delivery_id="dlv_archivo",
        target_version="V1", contribution_id="ctr_turno", contribution_version="original",
        text="Análisis reservado de P17", source_ids=[str(source.pk)], run_id="run_archivo"), now=2)
    merge(pid, duplicate="P17", target="P23", actor_id="equipo", reason="Datos compartidos")
    # La misma identidad vuelve a publicar en el destino con otro alias.
    target = children["P23"]
    debate(project, target, "Coste anual")
    joined = join_channel(pid, target, session=active, profile=dict(profile, alias="Nuevo alias"))
    later = post(pid, target, session=active, kind="message", request_id="m1", body="Solo en P23")
    owner = message["tracking_url"]
    check.assertEqual(item["tracking_url"], owner)
    check.assertEqual(client().get(owner.replace(pid, foreign)).status_code, 404)
    for lang in ("es", "en"):
        browser = client()

        def read(url):
            response = browser.get(url, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, lang))
            return response.content.decode()

        home = read("/")
        row, = [card for card in re.findall(r'<li class="project-entry">(.*?)</li>', home, re.S)
                if f'href="/p/{pid}/"' in card]
        check.assertIn(f"#{pid}</span>", row)
        check.assertNotIn("privada-", row)
        # La fuente fija el corte en la cita. El seguimiento incluye el resto del hilo.
        cited = item["sequence"]
        source_page = parse_html(read(f'/fuentes/{source.pk}/?mensaje={cited}'))
        back, = elements(source_page, "a", **{"class": "source-back"})
        destination = dict(back.attributes)["href"]
        check.assertEqual(destination, f"/p/{pid}/?pregunta=P17&corte={cited}#publicacion-{cited}")
        archived = parse_html(read(destination))
        original, = elements(archived, id=f"publicacion-{cited}")
        check.assertIn(item["body"], original)
        check.assertFalse(any(elements(archived, id="seguir")))
        current = read(joined["tracking_url"])
        check.assertIn(later["body"], current)
        check.assertIn("Nuevo alias", current)
        for hidden in (item["body"], review.reason, owner):
            check.assertNotIn(hidden, current)
        post_label = "publicación" if lang == "es" else "post"
        for url, number in links.items():
            label, = re.findall(f'href="{url}">([^<]+)</a>', row)
            check.assertTrue(label.endswith(f"Estrella · P17 · {post_label} #{number}"), label)
            page = read(url)
            for hidden in ("Nuevo alias", later["body"], joined["tracking_url"], "privada-"):
                check.assertNotIn(hidden, page)
            tracked = parse_html(page)
            check.assertEqual(delivered["receipt_id"] in page, url == owner)
            check.assertNotIn("Análisis reservado de P17", page)
            posts = [dict(p.attributes)["id"] for p in elements(tracked, "li", **{"class": "post wrap"})]
            expected = [number, cited] if url == owner else [number]
            check.assertEqual(posts, [f"publicacion-{n}" for n in expected])
            summaries = list(elements(tracked, "section", **{"class": "post-review"}))
            if url == owner:
                claim, = elements(tracked, id=f"publicacion-{cited}")
                summary, = summaries
                check.assertIn(summary, claim)
                check.assertIn("Nadir", summary)
                check.assertIn("Revisó este aporte." if lang == "es" else "Reviewed this contribution.", summary)
                check.assertIn(review.reason, summary)
                link, = elements(summary, "a")
                href = dict(link.attributes)["href"]
                dest = urlsplit(href)
                check.assertEqual((dest.path, parse_qs(dest.query), dest.fragment),
                                  (f"/p/{pid}/", dict(pregunta=["P17"], vista=["red"], corte=[str(review.sequence)]),
                                   f"actividad-{review.sequence}"))
                result = parse_html(read(href))
                verdict, = elements(result, id=dest.fragment)
                for text in ("Nadir", "Estrella", item["body"], review.reason):
                    check.assertIn(text, verdict)
                check.assertNotIn(last.reason, result)
            else:
                check.assertFalse(summaries)
                check.assertNotIn(review.reason, page)
            entry, = elements(tracked, id=f"publicacion-{number}")
            link, = elements(entry, "a", **{"class": "permalink"})
            destination = dict(link.attributes)["href"]
            back, = re.findall(r'href="([^"]+)#canal"', page)
            check.assertIn(f"pregunta=P17&amp;corte={last.sequence}", back)
            check.assertEqual(destination, unescape(back) + f"#publicacion-{number}")
            agent, = re.findall(r'class="link profile-link" href="([^"]+)"', page)
            check.assertIn(f"pregunta=P17&amp;corte={last.sequence}", agent)
            profile_page = read(unescape(agent))
            check.assertIn('id="seleccion-red"', profile_page)
            check.assertIn(f'id="actividad-{last.sequence}"', profile_page)
            check.assertIn(last.reason, profile_page)
            check.assertNotIn(later["body"], profile_page)
            check.assertNotIn("Nuevo alias", profile_page)
            channel = read(destination)
            original, = elements(parse_html(channel), id=urlsplit(destination).fragment)
            body, = elements(original, "p", lang="und")
            excerpt, = elements(entry, "p", lang="und")
            check.assertEqual(body, excerpt)
            check.assertIn('id="canal"', channel)
            check.assertIn("Precio por turno", channel)
            modes = channel.split('<div class="modes"', 1)[1].split("</div>", 1)[0]
            network, = re.findall(r'href="([^"]*vista=red[^"]*)"', modes)
            check.assertIn(review.reason, read(f"/p/{pid}/" + unescape(network)))

        translated = switch_at_post(browser, archived, f"publicacion-{cited}", "en" if lang == "es" else "es")
        original, = elements(parse_html(translated.content.decode()), id=f"publicacion-{cited}")
        check.assertIn(item["body"], original)
        check.assertNotIn(later["body"], translated.content.decode())
        check.assertNotIn(review.reason, translated.content.decode())

    # Caso interno anómalo. El servicio rechaza nuevas publicaciones en P17,
    # pero una fila posterior no debe romper la lectura del historial archivado.
    with editing(pid) as locked:
        row = timeline(pid, event_id=event).get(sequence=message["sequence"])
        late = append(locked, event, kind=row.kind, actor_id=row.actor_id,
                      reason="Mensaje fuera del corte", data=dict(row.data, request_id="tardío"))
        old = timeline(pid, event_id=event).get(kind="handoff.delivery")
        future = str(uuid4())
        append(locked, event, kind=old.kind, actor_id=old.actor_id, reason=old.reason,
               data=dict(old.data, receipt_id=future))
        page = client().get(owner)
        check.assertEqual(page.status_code, 200)
        check.assertIn(review.reason, page.content.decode())
        check.assertNotIn(late.reason, page.content.decode())
        check.assertNotIn(future, page.content.decode())
        transaction.set_rollback(True)

    # P23 conserva su identificador al cambiar la pregunta. La cita debe
    # seguir en la segunda versión, incluso si se abre un corte de esa versión.
    from pruebas.replica_case import original_objection
    from servidor.investigacion.grafo import reopen
    from servidor.investigacion.history import record_version

    revised = record_version(event_id=uuid4().hex, project_id=pid, question_id="P23", version=2,
                             text="¿Cuánto cuestan dos turnos?", author_id="Ana", origin="acta",
                             rule_id="R", rule_version=1, reason="Cambio de unidad")
    reopen(pid, user=sample_admin(), previous_event=target, event_id=revised.pk, reason="Dos turnos")
    debate(project, revised.pk, "Comparar el coste de dos turnos")
    reply = original_objection(pid, revised.pk)
    reader = client()
    path = f'/p/{pid}/?pregunta=P23&corte={reply["sequence"]}'
    page = parse_html(reader.get(path).content.decode())
    post_node, = elements(page, id=f'publicacion-{reply["sequence"]}')
    quote, = elements(post_node, "a", **{"class": "quote"})
    fragment = urlsplit(dict(quote.attributes)["href"]).fragment
    check.assertEqual(fragment, f'publicacion-{reply["target_sequence"]}')
    for locale in ("en", "es"):
        page = parse_html(switch_at_post(reader, page, fragment, locale).content.decode())
        original, = elements(page, id=fragment)
        link, = elements(original, "a", **{"class": "permalink"})
        check.assertIn(f'{reply["target_sequence"]} · v2', link)
        check.assertFalse(any(elements(page, id=f'publicacion-{later["sequence"]}')))


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise()
