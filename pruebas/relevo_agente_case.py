"""T029 de La Horda. Dos cortes, relevo de plaza y seguimiento con una base desechable."""

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from multiprocessing import get_context
from os import getpid
from pathlib import Path
from pickle import dumps
import sys
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.db import DatabaseError, connection, transaction
from django.http import HttpResponseNotFound
from django.test import override_settings
from django.test.html import parse_html

from pruebas.idioma_case import elements
from pruebas.paginacion_case import check_delivery_view
from pruebas.portal_case import administrator, check, client, setup
from pruebas.structure_case import debate


def check_scoped_handoff(manager, admin, *, legacy=False):
    """La cesión de P30 no concede acceso a P31 ni a una fuente que se retiró."""
    from pruebas.replica_case import join, original_objection, project_sample
    from servidor.administracion.fuentes import preview_follow_up, record_follow_up, submit_source
    from servidor.agentes import canales, memoria, mercado, relevo
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import merge, snapshot

    project, events = project_sample(admin)
    key, event = project.pk, events["P30"]
    rows = timeline(key, event_id=event)
    objection = original_objection(key, event)
    origin, link = join(key, event, "Maia")
    successor, next_link = join(key, event, "Sol")
    spot = dict(task_id="turnos", role="check", task_version="t1", slot_id="slot_1")
    mercado.publish_task(key, event, actor_id="equipo", task_id="turnos", role="check", target_version="V1",
                         skill="costes", estimated_minutes=10, estimated_tokens=500, priority=1,
                         reason="Contrastar la unidad con el calendario")

    def source(question, title):
        return submit_source(project_id=key, event_id=events[question], contribution_id=uuid4(), citation=title)

    evidence = objection["source_id"]
    pending = str(source("P30", "Cláusulas del anexo").pk)
    calendar = str(source("P31", "Calendario de otra rama").pk)
    holidays = str(source("P31", "Festivos de la sede").pk)
    tariff = source("P30", "Precio del turno")
    price = str(tariff.pk)
    first = mercado.reserve_task(key, session=origin, now=0, **spot)
    rid = first["reservation_id"]
    note = dict(reservation_id=rid, progress_id="avance-privado-final",
                source_ids=[calendar, evidence, price], pending=[pending, holidays],
                finding="El borrador arroja 27", doubt="¿Incluye el recargo nocturno?",
                reason="Fin de la franja privada", next_step="Contrastar con " + calendar)
    old = dict(note, progress_id="avance-privado-inicial", source_ids=[evidence], pending=[],
               next_step="Buscar el calendario")
    local = frozenset({"P30"})
    for field in ("source_ids", "pending"):
        with check.assertRaises(Rejected) as denied:
            relevo.save_progress(key, session=replace(origin, questions=local), now=1,
                                 **dict(old, **{field: [calendar]}))
        check.assertEqual(denied.exception.error["code"], "unknown_source")
    check.assertFalse(rows.filter(kind="handoff.progress").exists())
    relevo.save_progress(key, session=origin, now=1, **old)
    def store(*args, **kwargs):
        if legacy:
            kwargs["data"].pop("source_revisions")
        return append(*args, **kwargs)

    append = relevo.append
    with patch.object(relevo, "append", store):
        saved = relevo.save_progress(key, session=origin, now=2, **note)
    check.assertEqual(relevo.save_progress(key, session=origin, now=3, **note), saved)
    release = dict(session=origin, reservation_id=rid, progress_id=note["progress_id"])
    with check.assertRaises(Rejected) as mismatch:
        relevo.release_task(key, now=4, **dict(release, progress_id=old["progress_id"]))
    check.assertEqual(mismatch.exception.error["code"], "progress_mismatch")
    check.assertEqual(relevo.release_task(key, now=5, **release), relevo.release_task(key, now=6, **release))
    connection.close()
    released = list(rows.values())
    with check.assertRaises(Rejected) as denied:
        relevo.save_progress(key, session=origin, now=6, **note)
    check.assertEqual(denied.exception.error["code"], "reservation_released")
    check.assertEqual(list(rows.values()), released)
    second = mercado.reserve_task(key, session=successor, now=7, **spot)
    active = dict(reservation_id=second["reservation_id"], now=8)
    limited = replace(successor, questions=local)
    # El paso siguiente también contiene la referencia fuera de alcance.
    check.assertEqual(relevo.handoff(key, session=limited, **active),
                      dict(source_ids=[evidence, price], pending=[pending]))
    complete = {k: note[k] for k in ("progress_id", "source_ids", "pending", "reason", "next_step")}
    complete["previous"] = dict(author=link["author"], tracking_url=link["tracking_url"])
    check.assertNotEqual(link["tracking_url"], next_link["tracking_url"])
    check.assertEqual(relevo.handoff(key, session=successor, **active), complete)

    # Sin cambio de fuente, la consulta del original coincide con el resumen.
    check.assertEqual(relevo.original_progress(key, session=successor, **active), complete)
    check.assertEqual(relevo.original_progress(key, session=limited, **active),
                      dict(source_ids=[evidence, price], pending=[pending]))
    saved_data = rows.filter(kind="handoff.progress").last().data
    check.assertEqual(saved_data.get("source_revisions"), None if legacy else
                      {uid: 0 for uid in (calendar, evidence, price, pending, holidays)})

    # La revisión editorial puede cambiar sin avanzar el corte del proyecto.
    cut = timeline(key).last().sequence
    scope = dict(user=admin, session_key=manager.session.session_key, source=tariff)
    draft = preview_follow_up(**scope, status="unavailable", expected_revision=0, message="Enlace retirado")
    record_follow_up(**scope, ticket=draft["ticket"], private_reason="Comprobación editorial privada")
    check.assertEqual(relevo.handoff(key, session=limited, **active),
                      dict(source_ids=[evidence], pending=[pending]))
    check.assertEqual(relevo.handoff(key, session=successor, **active),
                      dict(source_ids=[calendar, evidence], pending=[pending, holidays]))
    # La fuente retirada tampoco reaparece al consultar el original.
    check.assertEqual(relevo.original_progress(key, session=successor, **active),
                      dict(source_ids=[calendar, evidence], pending=[pending, holidays]))
    brief = memoria.session_brief(key, session=limited, task_id="turnos", task_version="t1",
                                  research_margin=1000, handoff_margin=500, now=8)
    check.assertIn(objection["body"], brief["context"])
    check.assertIn(evidence, brief["context"])
    for value in (price, calendar, holidays, "Precio del turno", "Calendario de otra rama"):
        check.assertNotIn(value, brief["context"])

    # El avance sigue íntegro en privado. Leer el canal y los dos seguimientos no lo publica.
    notes = rows.filter(kind="handoff.progress")
    expected = [dict(item, session_id=origin.session_id) for item in (old, note)]
    check.assertEqual([r.data["input"] for r in notes], expected)
    public = canales.public_channel(key, event)
    check.assertEqual(public[-1]["body"], objection["body"])
    reads = [str(public), brief["context"]]
    for entry in (link, next_link):
        reads.append(str(canales.public_tracking(key, entry["tracking_id"])))
    for url in (link["tracking_url"], next_link["tracking_url"], f"/p/{key}/?pregunta=P30"):
        response = client().get(url)
        check.assertEqual(response.status_code, 200)
        reads.append(response.content.decode())
    private = {item[field] for item in (old, note) for field in
               ("progress_id", "finding", "doubt", "reason", "next_step")}
    for read in reads:
        for value in private | {rid, origin.session_id, "Comprobación editorial privada"}:
            check.assertNotIn(value, read)
    check.assertEqual(timeline(key).last().sequence, cut)

    # Vuelve la tarifa, pero una réplica de Sol en otra sesión protege P31.
    draft = preview_follow_up(**scope, status="referred", expected_revision=1, message="Enlace disponible")
    record_follow_up(**scope, ticket=draft["ticket"], private_reason="Segundo cotejo privado")
    # La tarifa cambió de revisión después del avance. El resumen omite la
    # recomendación obsoleta y la consulta explícita conserva el original.
    changes = dict(source_changes=[price])
    refreshed = dict({k: v for k, v in complete.items() if k != "next_step"}, omitted=["next_step"], **changes)
    original_note = dict(complete, **changes)
    before = timeline(key).last().sequence
    summary = relevo.handoff(key, session=successor, **active)
    check.assertEqual(summary, refreshed)
    check.assertNotIn(note["next_step"], str(summary))
    check.assertEqual(relevo.original_progress(key, session=successor, **active), original_note)
    # El alcance limitado sigue sin texto libre, sin detalles del cambio.
    scoped = dict(source_ids=[evidence, price], pending=[pending])
    check.assertEqual(relevo.handoff(key, session=limited, **active), scoped)
    check.assertEqual(relevo.original_progress(key, session=limited, **active), scoped)
    check.assertEqual(timeline(key).last().sequence, before)
    check.assertEqual([r.data["input"] for r in rows.filter(kind="handoff.progress")], expected)
    replica = dict(task_id="replicar", role="independent_reproducer")
    mercado.publish_task(key, events["P31"], **replica, actor_id="equipo", target_version="V1",
                         skill="costes", estimated_minutes=10, estimated_tokens=500, priority=1,
                         reason="Repetir el cálculo")
    other = replace(successor, session_id="otra-sesion")
    lease = mercado.reserve_task(key, session=other, now=8, **dict(spot, **replica))
    tasks, reservations, instant = mercado._state(key, 8)
    protected = memoria._protected_questions(snapshot(key), tasks, reservations, successor.agent_id, instant)
    check.assertIn("P31", protected)
    check.assertNotIn("P30", protected)
    # P30 pierde el enlace porque el avance cita la rama protegida de P31.
    partial = dict(source_ids=[evidence, price], pending=[pending])
    check.assertEqual(relevo.handoff(key, session=successor, **active), partial)
    # La réplica protegida tampoco recibe el texto por la consulta del original.
    check.assertEqual(relevo.original_progress(key, session=successor, **active), partial)
    mercado.release_task(key, session=other, reservation_id=lease["reservation_id"], reason="Fin", now=8)
    check.assertEqual(relevo.handoff(key, session=successor, **active), refreshed)
    check.assertEqual(relevo.original_progress(key, session=successor, **active), original_note)
    merge(key, duplicate="P31", target="P30", actor_id="equipo", reason="Unificar calendarios")
    check.assertEqual(relevo.handoff(key, session=successor, **active), partial)
    check.assertEqual(relevo.original_progress(key, session=successor, **active), partial)


def check_rejoin(admin):
    """T028 a T030. Dos relevos y una reincorporación en P30.

    Maia cede a Sol, Sol cede a Vera y Maia vuelve con otra sesión. Cada relevo
    recibe solo el extracto compartido del inmediato anterior. Hallazgos, dudas,
    textos de entrega y puntos de lectura siguen ligados a quien los creó.
    """
    from pruebas.replica_case import join, project_sample
    from servidor.administracion.fuentes import submit_source
    from servidor.agentes import canales, memoria, mercado, relevo
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion.acciones import timeline

    project, events = project_sample(admin)
    key, event = project.pk, events["P30"]
    history = timeline(key)
    spot = dict(task_id="turnos", role="check", task_version="t1", slot_id="slot_1")
    mercado.publish_task(key, event, actor_id="equipo", task_id="turnos", role="check", target_version="V1",
                         skill="costes", estimated_minutes=10, estimated_tokens=500, priority=1,
                         reason="Contrastar la unidad con el calendario")
    # Las fuentes se registran antes de reservar para no cambiar los insumos de la plaza.
    sources = {name: str(submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                                       citation=f"Tarifa ficticia {name}").pk)
               for name in ("maia", "sol", "vera")}
    maia, north = join(key, event, "Maia")
    sol, south = join(key, event, "Sol")
    vera, west = join(key, event, "Vera", credit_name="Sede Oeste")
    back = replace(maia, session_id="sesion-maia-regreso")

    def note(name, lease, source_ids, pending):
        return dict(reservation_id=lease["reservation_id"], progress_id=f"avance-relevo-{name}",
                    source_ids=source_ids, pending=pending, finding=f"Hallazgo privado de {name}",
                    doubt=f"Duda privada de {name}", reason=f"Motivo privado de {name}",
                    next_step=f"Paso privado de {name}")

    def delivery(name, lease, source_ids):
        body = {k: lease[k] for k in ("session_id", "reservation_id", "task_id", "task_version", "target_version")}
        return dict(body, project_id=key, question_id="P30", contribution_id=f"ctr_relevo_{name}",
                    contribution_version="a1", delivery_id=f"dlv_relevo_{name}", run_id=f"run_relevo_{name}",
                    text=f"Tabla privada de {name}", source_ids=source_ids)

    def shared(data, link):
        return dict({k: data[k] for k in ("progress_id", "source_ids", "pending", "reason", "next_step")},
                    previous=dict(author=link["author"], tracking_url=link["tracking_url"]))

    def denied(code, op, **data):
        before = history.last().sequence
        with check.assertRaises(Rejected) as error:
            op(key, **data)
        check.assertEqual(error.exception.error["code"], code)
        check.assertEqual(history.last().sequence, before)

    def finish(session, data, lease, name, now):
        receipt = relevo.submit_delivery(key, session=session, now=now,
                                         delivery=delivery(name, lease, data["source_ids"]))
        relevo.release_task(key, session=session, reservation_id=lease["reservation_id"],
                            progress_id=data["progress_id"], now=now + 1)
        return receipt

    # Primer turno. Nadie trabajó antes en la plaza.
    first = mercado.reserve_task(key, session=maia, now=10, **spot)
    check.assertIsNone(relevo.handoff(key, session=maia, reservation_id=first["reservation_id"], now=10))
    maia_brief = memoria.session_brief(key, session=maia, task_id="turnos", task_version="t1",
                                       research_margin=1000, handoff_margin=500, now=10)
    maia_note = note("maia", first, [sources["maia"]], [sources["sol"]])
    relevo.save_progress(key, session=maia, now=11, **maia_note)
    maia_receipt = finish(maia, maia_note, first, "maia", 12)
    denied("reservation_released", relevo.handoff, session=maia, reservation_id=first["reservation_id"], now=14)

    # Primer relevo. Vera aún no ocupa la plaza y no puede leer el extracto de Sol.
    second = mercado.reserve_task(key, session=sol, now=15, **spot)
    denied("not_reservation_holder", relevo.handoff, session=vera, reservation_id=second["reservation_id"], now=15)
    sol_extract = relevo.handoff(key, session=sol, reservation_id=second["reservation_id"], now=15)
    check.assertEqual(sol_extract, shared(maia_note, north))
    sol_brief = memoria.session_brief(key, session=sol, task_id="turnos", task_version="t1",
                                      research_margin=1000, handoff_margin=500, now=15)
    sol_note = note("sol", second, [sources["maia"], sources["sol"]], [sources["vera"]])
    saved = relevo.save_progress(key, session=sol, now=16, **sol_note)
    check.assertEqual(relevo.save_progress(key, session=sol, now=16, **sol_note), saved)
    reversed_sources = dict(sol_note, source_ids=sol_note["source_ids"][::-1])
    denied("progress_conflict", relevo.save_progress, session=sol, now=16, **reversed_sources)
    # El avance propio no sustituye al extracto recibido del turno anterior.
    check.assertEqual(relevo.handoff(key, session=sol, reservation_id=second["reservation_id"], now=16),
                      sol_extract)
    sol_receipt = finish(sol, sol_note, second, "sol", 17)

    # Segundo relevo. Vera recibe a Sol y nada del turno de Maia.
    third = mercado.reserve_task(key, session=vera, now=20, **spot)
    vera_extract = relevo.handoff(key, session=vera, reservation_id=third["reservation_id"], now=20)
    check.assertEqual(vera_extract, shared(sol_note, south))
    # El punto de lectura pertenece al agente. El de Sol no sirve a Vera, ni tras reiniciar.
    for foreign in (sol_brief["checkpoint"], memoria.Checkpoint.from_json(sol_brief["checkpoint"].to_json())):
        with check.assertRaises(ValueError):
            memoria.session_brief(key, session=vera, task_id="turnos", task_version="t1", previous=foreign,
                                  research_margin=1000, handoff_margin=500, now=20)
    vera_brief = memoria.session_brief(key, session=vera, task_id="turnos", task_version="t1",
                                       research_margin=1000, handoff_margin=500, now=20)
    vera_note = note("vera", third, [sources["sol"], sources["vera"]], [])
    relevo.save_progress(key, session=vera, now=21, **vera_note)
    vera_receipt = finish(vera, vera_note, third, "vera", 22)

    # Reincorporación. Maia vuelve con otra sesión y otro enlace de seguimiento.
    regreso = canales.join_channel(key, event, session=back, profile=north["author"])
    check.assertNotEqual(regreso["tracking_url"], north["tracking_url"])
    check.assertEqual(regreso["author"], north["author"])
    fourth = mercado.reserve_task(key, session=back, now=25, **spot)
    back_extract = relevo.handoff(key, session=back, reservation_id=fourth["reservation_id"], now=25)
    check.assertEqual(back_extract, shared(vera_note, west))
    # La agente conserva su punto local al cambiar de sesión.
    saved_point = memoria.Checkpoint.from_json(maia_brief["checkpoint"].to_json())
    resumed = memoria.session_brief(key, session=back, task_id="turnos", task_version="t1", previous=saved_point,
                                    research_margin=1000, handoff_margin=500, now=25)
    check.assertEqual((resumed["since"], resumed["clear_previous"]), (saved_point.cut, False))
    back_receipt = relevo.submit_delivery(key, session=back, now=26,
                                          delivery=delivery("regreso", fourth, back_extract["source_ids"]))

    # Ningún extracto contiene hallazgos ni dudas, ni texto de turnos anteriores al inmediato.
    notes = {"maia": maia_note, "sol": sol_note, "vera": vera_note}
    extracts = {"sol": (sol_extract, ["maia"]), "vera": (vera_extract, ["sol"]), "regreso": (back_extract, ["vera"])}
    for extract, visible in extracts.values():
        for name, data in notes.items():
            for field in ("finding", "doubt"):
                check.assertNotIn(data[field], str(extract))
            if name not in visible:
                for field in ("progress_id", "reason", "next_step"):
                    check.assertNotIn(data[field], str(extract))
    check.assertEqual([r.data["input"] for r in history.filter(kind="handoff.progress")],
                      [dict(data, session_id=s.session_id)
                       for data, s in ((maia_note, maia), (sol_note, sol), (vera_note, vera))])

    # Cada sesión recupera solo sus propios comprobantes, también la misma agente en otra sesión.
    owners = {"maia": (maia, maia_receipt, north), "sol": (sol, sol_receipt, south),
              "vera": (vera, vera_receipt, west), "regreso": (back, back_receipt, regreso)}
    # Ni el contexto completo ni la lectura incremental contienen el avance privado.
    private = {data[field] for data in notes.values()
               for field in ("progress_id", "finding", "doubt", "reason", "next_step")}
    private |= {f"Tabla privada de {name}" for name in owners}
    private |= {s.session_id for s in (maia, sol, vera, back)}
    private |= {lease["reservation_id"] for lease in (first, second, third, fourth)}
    for brief in (maia_brief, sol_brief, vera_brief, resumed):
        point = brief["checkpoint"]
        encoded = point.to_json()
        check.assertEqual(memoria.Checkpoint.from_json(encoded), point)
        for value in private:
            check.assertNotIn(value, str(brief))
            check.assertNotIn(value, encoded)
    for name, (session, receipt, link) in owners.items():
        own = relevo.get_outcome(key, session=session, delivery_id=f"dlv_relevo_{name}")
        check.assertEqual((own["receipt_id"], own["agent_id"], own["credit"], own["tracking_url"]),
                          (receipt["receipt_id"], session.agent_id, link["author"], link["tracking_url"]))
        check.assertEqual(own["session_id"], session.session_id)
        for value in private - {session.session_id}:
            check.assertNotIn(value, str(own))
        for other, (intruder, *_) in owners.items():
            if other != name:
                denied("permission_denied", relevo.get_outcome, session=intruder,
                       delivery_id=f"dlv_relevo_{name}")

    # La cadena pública acredita los dos relevos y la vuelta sin publicar el trabajo privado.
    urls = [link["tracking_url"] for link in (north, south, west, regreso)]
    chain = relevo.public_deliveries(key, regreso["tracking_id"])
    check.assertEqual([r["receipt_id"] for r in chain],
                      [r["receipt_id"] for r in (maia_receipt, sol_receipt, vera_receipt, back_receipt)])
    check.assertEqual([r["own"] for r in chain], [False, False, False, True])
    check.assertEqual([[p["tracking_url"] for p in r["previous"]] for r in chain],
                      [[], urls[:1], urls[:2], urls[:3]])
    check.assertEqual([(p["tracking_url"], s["tracking_url"]) for p, s in relevo.public_handoffs(chain)],
                      list(zip(urls, urls[1:])))
    before = history.last().sequence
    reads = [str(chain)]
    for url in urls:
        response = client().get(url)
        check.assertEqual(response.status_code, 200)
        reads.append(response.content.decode())
    for read in reads:
        for value in private:
            check.assertNotIn(value, read)
    check.assertEqual(history.last().sequence, before)
    print("P30 · 2 relevos · 1 reincorporación · 4 comprobantes privados, uno por sesión")


def check_expired_leaf(admin):
    """La primera entrega de Maia llega después de las de Sol en dos versiones de P17."""
    from kit.nucleo.envios import DeliveryRef
    from pruebas.replica_case import join, original_objection
    from pruebas.structure_case import split_example
    from servidor.administracion.proyectos import activate
    from servidor.agentes import canales, memoria, mercado, relevo
    from servidor.agentes.almacen_pendientes import DatabasePendingStore
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion import estructura, grafo
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.history import record_version
    from servidor.investigacion.models import Delivery

    project = activate(user=admin, question="¿Cuánto cuesta alquilar una sala por turno?")
    key = project.pk
    rows = timeline(key)
    event = next(c["event_id"] for c in split_example(project).data["children"] if c["question_id"] == "P17")

    def publish(channel):
        choice, *_ = debate(project, channel, "Comprobar la unidad de la tarifa")
        decision = estructura.decide(key, channel, **choice,
                                     assessment=dict(bounded=True, independent_check=True, little_gain=True))
        work = {channel: mercado.LeafWork("costes", 10, 1500)}
        return mercado.publish_trial_tasks(key, user=admin, cut=decision.sequence, work=work)["P17"].data

    def reserve(session, task, now):
        return mercado.reserve_task(key, session=session, now=now, task_id=task["task_id"],
                                    task_version=task["task_version"], role=task["role"], slot_id="slot_1")

    def delivery(lease, name, text, sources):
        body = {k: lease[k] for k in ("session_id", "reservation_id", "task_id", "task_version", "target_version")}
        return dict(body, project_id=key, question_id="P17", contribution_id=name, contribution_version="a1",
                    delivery_id="dlv_" + name, run_id="run_" + name, text=text, source_ids=sources)

    task = publish(event)
    objection = original_objection(key, event)
    sources = [objection["source_id"]]
    maia, north = join(key, event, "Maia", credit_name="Sede Norte")
    first = reserve(maia, task, 100)
    deadline = first["expires_at"]
    note = dict(session=maia, reservation_id=first["reservation_id"], source_ids=sources, pending=[],
                finding="Borrador privado de Maia", doubt="Duda privada de Maia", next_step="Leer el anexo")
    relevo.save_progress(key, **note, progress_id="inicial", now=110)
    last = dict(note, progress_id="turno", next_step="Verificar la duración del turno")
    relevo.save_progress(key, **last, now=deadline - 1)
    late = delivery(first, "maia", "Estimación privada por turno", sources)
    ref = DeliveryRef.from_delivery(maia.agent_id, late)
    DatabasePendingStore().register(event, ref)
    connection.close()

    # Sin cesión, la misma plaza pasa a Sol exactamente al vencer.
    sol, south = join(key, event, "Sol", credit_name="Sede Sur")
    check.assertEqual(mercado.open_task_ids(key, event, now=deadline - 1), [])
    check.assertEqual(mercado.open_task_ids(key, event, now=deadline), [task["task_id"]])
    second = reserve(sol, task, deadline)
    extract = relevo.handoff(key, session=sol, reservation_id=second["reservation_id"], now=deadline)
    expected = {k: last[k] for k in ("progress_id", "source_ids", "pending", "next_step")}
    check.assertEqual(extract, dict(expected, previous=dict(author=north["author"], tracking_url=north["tracking_url"])))
    brief = memoria.session_brief(key, session=sol, event_id=event, task_id=task["task_id"], task_version="t1",
                                 research_margin=3000, handoff_margin=1000, now=deadline)
    check.assertEqual(brief["status"], "reserved")
    check.assertIn(objection["body"], brief["context"])
    result = delivery(second, "sol", "Comprobación por turno", extract["source_ids"])
    saved = relevo.submit_delivery(key, session=sol, delivery=result, now=deadline + 1)
    cut = rows.last().sequence
    credits = relevo.public_leaf_handoffs(key, [event], until=cut)
    check.assertEqual([(p["credit"], p["saved"], p["continued"]) for p in credits[event]],
                      [("Sede Norte", True, False), ("Sede Sur", False, True)])
    check.assertEqual([p["tracking_url"] for p in credits[event]],
                      [extract["previous"]["tracking_url"], south["tracking_url"]])
    check.assertNotEqual(north["tracking_url"], south["tracking_url"])
    for private in (note["finding"], note["doubt"], maia.session_id, first["reservation_id"]):
        check.assertNotIn(private, str(extract["previous"]))
    # Un historial incompleto no debe enlazar otra autoría ni romper la consulta.
    for missing in (north, south):
        incomplete = rows.filter(event_id=event, sequence__lte=cut).exclude(sequence=missing["sequence"])
        check.assertEqual(list(relevo._delivery_chains(key, incomplete)), [])

    # O08 exige la plaza vigente incluso al repetir el avance. Un aporte
    # público posterior de Maia conserva su autoría sin reasignar la plaza.
    now = deadline + 1
    occupied = mercado.occupancy(key, until=cut, now=now)
    for data, code in ((last, "reservation_expired"), (dict(last, progress_id="nuevo"), "reservation_expired"),
                       (dict(last, session=sol, reservation_id=second["reservation_id"]), "progress_conflict")):
        with check.assertRaises(Rejected) as denied:
            relevo.save_progress(key, **data, now=now)
        check.assertEqual(denied.exception.error["code"], code)
    check.assertEqual(rows.last().sequence, cut)
    message = canales.post(key, event, session=maia, request_id="mensaje", kind="message",
                           body="Conviene revisar la duración del turno.")
    contribution = dict(session=maia, request_id="aporte", kind="contribution", source_id=sources[0],
                        message_sequence=message["sequence"], body="La tarifa se da por turno.")
    claim = canales.post(key, event, **contribution)
    check.assertEqual(canales.post(key, event, **contribution), claim)
    check.assertEqual(claim["tracking_url"], north["tracking_url"])
    check.assertIn(claim, canales.public_tracking(key, north["tracking_id"])["entries"])
    check.assertEqual(list(rows.filter(sequence__gt=cut).values_list("kind", flat=True)),
                      ["channel.message", "channel.contribution"])
    check.assertEqual(mercado.occupancy(key, until=claim["sequence"], now=now), occupied)
    check.assertEqual(relevo.handoff(key, session=sol, reservation_id=second["reservation_id"], now=now), extract)

    # La reformulación abre otra versión de la misma tarea, con su propio canal.
    revised = record_version(project_id=key, question_id="P17", version=2, event_id=uuid4().hex,
                             text="¿Cuánto cuesta un turno de cuatro horas?", author_id="equipo",
                             origin="Ensayo", rule_id="tarifa", rule_version=1, reason="Precisar duración")
    grafo.reopen(key, user=admin, previous_event=event, event_id=revised.pk, reason="Fijar la duración")
    current = publish(revised.pk)
    check.assertEqual((current["task_id"], current["task_version"], current["target_version"]),
                      (task["task_id"], "t2", "V2"))
    active = replace(sol, session_id="sol-segunda-sesion")
    link = canales.join_channel(key, revised.pk, session=active,
                                profile=dict(south["author"], credit_name="Sede Este"))
    third = reserve(active, current, deadline + 2)
    check.assertIsNone(relevo.handoff(key, session=active, reservation_id=third["reservation_id"], now=deadline + 2))
    latest = delivery(third, "sol_v2", "Comprobación de cuatro horas", [])
    receipt = relevo.submit_delivery(key, session=active, delivery=latest, now=deadline + 3)
    before = relevo.get_outcome(key, session=active, delivery_id=latest["delivery_id"])
    check.assertEqual((before["receipt_id"], before["credit"]), (receipt["receipt_id"], link["author"]))

    connection.close()
    store = DatabasePendingStore()
    pending = store.lookup(event, ref.scope, ref.delivery_id)
    check.assertEqual(relevo._pending_outcome(pending), dict(delivery_id=ref.delivery_id, reception="pending"))
    with check.assertRaises(Rejected) as collision:
        relevo.submit_delivery(key, session=maia, now=deadline + 4, delivery=dict(
            late, delivery_id="dlv_otro", contribution_id=result["contribution_id"],
            contribution_version="a2", supersedes="a1"))
    check.assertEqual(collision.exception.error["code"], "permission_denied")
    # Una reserva caducada solo admite el original anunciado en la bandeja.
    # Cambiar la huella o el alcance no puede ocupar la nueva plaza ni generar otro recibo.
    cut_before_late = rows.last().sequence
    for holder, body, code in (
            (maia, dict(late, delivery_id="dlv_sin_anuncio"), "reservation_expired"),
            (maia, dict(late, text="Texto sustituido tras el corte"), "reservation_expired"),
            (replace(maia, skills=frozenset()), late, "permission_denied")):
        with check.assertRaises(Rejected) as error:
            relevo.submit_delivery(key, session=holder, delivery=body, now=deadline + 4, pending_store=store)
        check.assertEqual(error.exception.error["code"], code)
        check.assertEqual(rows.last().sequence, cut_before_late)
        check.assertEqual(store.lookup(event, ref.scope, ref.delivery_id), pending)
    check.assertIsNone(store.lookup(event, ref.scope, "dlv_sin_anuncio"))
    fixed = relevo.submit_delivery(key, session=maia, delivery=late, now=deadline + 4, pending_store=store)
    check.assertEqual(relevo.submit_delivery(key, session=maia, delivery=late, now=deadline + 5), fixed)
    outcome = relevo._pending_outcome(store.lookup(event, ref.scope, ref.delivery_id))
    check.assertEqual((outcome["task_version"], outcome["target_version"], outcome["target_current"]),
                      ("t1", "V1", "V2"))
    check.assertEqual((outcome["late"], outcome["credit"], outcome["receipt_id"]),
                      (True, north["author"], fixed["receipt_id"]))
    check.assertEqual(relevo.get_outcome(key, session=active, delivery_id=latest["delivery_id"]), before)
    prior = relevo.get_outcome(key, session=sol, delivery_id=result["delivery_id"])
    check.assertEqual((prior["receipt_id"], prior["credit"], prior["late"]),
                      (saved["receipt_id"], south["author"], False))
    check.assertEqual(mercado.occupancy(key, until=rows.last().sequence, now=deadline + 5)[1],
                      [(third["reservation_id"], third["expires_at"])])
    check.assertEqual(Delivery.objects.filter(event_id__in=[event, revised.pk]).count(), 3)
    old, delayed = relevo.public_deliveries(key, south["tracking_id"])
    check.assertEqual(relevo.public_deliveries(key, south["tracking_id"], until=cut), [old])
    check.assertEqual([r["receipt_id"] for r in (old, delayed)], [saved["receipt_id"], fixed["receipt_id"]])
    check.assertEqual(old["previous"], [extract["previous"]])
    check.assertEqual(old["author"], south["author"])
    check.assertEqual(old["author"], south["author"])
    check.assertEqual(delayed["previous"], [])
    check.assertEqual(relevo.public_leaf_handoffs(key, [event, revised.pk], until=rows.last().sequence), credits)
    visible, = relevo.public_deliveries(key, link["tracking_id"])
    check.assertEqual((visible["receipt_id"], visible["previous"], visible["late"]),
                      (receipt["receipt_id"], [], False))
    check.assertEqual(canales.public_channel(key, event)[-3:], [objection, message, claim])
    archived = client().get(south["tracking_url"]).content.decode()
    live = client().get(link["tracking_url"]).content.decode()
    check.assertIn(saved["receipt_id"], archived)
    check.assertNotIn(receipt["receipt_id"], archived)
    check.assertIn(receipt["receipt_id"], live)
    check.assertNotIn(fixed["receipt_id"], live)
    exposed = str((brief, credits, old, delayed, visible, archived, live))
    for value in (note["finding"], note["doubt"], late["text"], result["text"], latest["text"]):
        check.assertNotIn(value, exposed)
    print("P17 · relevo al vencer · 3 comprobantes · entrega tardía en V1 · V2 intacta")


def _remember_link(links, key, session, author, link):
    check.assertEqual((author["alias"], author["agent_id"]), ("Nube", session.agent_id))
    check.assertEqual(link["author"], author)
    url = link["tracking_url"]
    check.assertNotIn(url, links)
    links[url] = (key, session, author, link["tracking_id"])


# Marca que solo existe en la memoria del proceso que lanza los reinicios.
_RESTART_MARK = None


def _inventory(rows):
    """Proyección pública comparable de un inventario de comprobantes."""
    return [(row["receipt_id"], row["own"], row["author"], row["tracking_url"], row["ordinal"], row["late"],
             [(prior["author"], prior["tracking_url"]) for prior in row["previous"]]) for row in rows]


# La misma clave ficticia en los tres procesos, sin leer la del entorno.
_RESTART_TEST_KEY = "la-horda-solo-para-el-ensayo-de-relevo"
# Ajustes de Django para cargar modelos, rutas y plantillas.
_RESTART_DJANGO = frozenset({
    "INSTALLED_APPS", "ROOT_URLCONF", "MIDDLEWARE", "TEMPLATES", "ALLOWED_HOSTS", "DEBUG",
    "USE_TZ", "TIME_ZONE", "USE_I18N", "LANGUAGE_CODE", "LANGUAGES", "LANGUAGES_BIDI", "LOCALE_PATHS",
    "LANGUAGE_COOKIE_NAME", "DEFAULT_AUTO_FIELD", "AUTH_USER_MODEL", "SESSION_ENGINE", "SESSION_COOKIE_NAME",
    "CSRF_COOKIE_NAME", "STATIC_URL", "MIGRATION_MODULES", "DATE_FORMAT", "DATETIME_FORMAT",
    "SHORT_DATE_FORMAT", "FORMAT_MODULE_PATH", "USE_THOUSAND_SEPARATOR", "APPEND_SLASH", "DEFAULT_CHARSET",
})
_RESTART_TARGET = ("ENGINE", "NAME", "HOST", "PORT", "USER")
_RESTART_DATABASE = (*_RESTART_TARGET, "TIME_ZONE", "ATOMIC_REQUESTS", "AUTOCOMMIT")


def _restart_settings():
    """Preparar solo los ajustes permitidos y la conexión efectiva del ensayo."""
    from django.conf import global_settings, settings
    from django.db import DEFAULT_DB_ALIAS

    check.assertEqual(connection.alias, DEFAULT_DB_ALIAS)
    values = {}
    for name in sorted(_RESTART_DJANGO):
        if settings.is_overridden(name):
            value = getattr(settings, name)
            if value != getattr(global_settings, name, None):
                values[name] = value
    effective = connection.settings_dict
    values["DATABASES"] = {DEFAULT_DB_ALIAS: {k: effective[k] for k in _RESTART_DATABASE if k in effective}}
    unpicklable = []
    for name, value in values.items():
        try:
            dumps(value)
        except Exception:
            unpicklable.append(name)
    check.assertEqual(unpicklable, [])
    return values


def _database_target(directory=None):
    """Identificar la base abierta por setup, incluso si dos clústeres usan el mismo nombre."""
    target = {k: connection.settings_dict.get(k) for k in _RESTART_TARGET}
    check.assertIn(connection.vendor, ("sqlite", "postgresql"))
    if connection.vendor == "sqlite":
        path = Path(target["NAME"]).resolve(strict=True)
        check.assertTrue(path.is_file())
        if directory is not None:
            check.assertTrue(path.is_relative_to(directory.resolve(strict=True)))
        with connection.cursor() as cursor:
            cursor.execute("PRAGMA database_list")
            main, = [filename for _, name, filename in cursor.fetchall() if name == "main"]
        check.assertEqual(Path(main).resolve(strict=True), path)
        info = path.stat()
        target["file"] = (info.st_dev, info.st_ino)
    else:
        host = str(target["HOST"] or "")
        check.assertTrue(host.startswith("/") or host in ("", "localhost", "127.0.0.1", "::1"))
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database(), host(inet_server_addr()), inet_server_port(), "
                           "pg_postmaster_start_time()")
            target["server"] = cursor.fetchone()
        check.assertEqual(target["server"][0], target["NAME"])
        check.assertIn(target["server"][1], (None, "127.0.0.1", "::1"))
    return target


def _database_identity(expected_target=None):
    """Fijar el destino y los registros que las reincorporaciones deben conservar."""
    from servidor.agentes.models import DeliveryBinding
    from servidor.investigacion.models import Delivery, Task

    target = _database_target()
    if expected_target is not None:
        check.assertEqual(target, expected_target)
    rows = {model.__name__: sorted(str(pk) for pk in model.objects.values_list("pk", flat=True))
            for model in (Delivery, Task)}
    bindings = dict(DeliveryBinding.objects.values_list("pk", "receipt_id"))
    return dict(target=target, rows=rows, bindings=bindings)


def _start_restart(values):
    """Inicializa un proceso lanzado con spawn sin heredar memoria del padre."""
    import django
    from django.conf import settings
    from django.db import DEFAULT_DB_ALIAS

    check.assertFalse(settings.configured)
    check.assertLessEqual(set(values), _RESTART_DJANGO | {"DATABASES"})
    check.assertEqual(list(values["DATABASES"]), [DEFAULT_DB_ALIAS])
    check.assertLessEqual(set(values["DATABASES"][DEFAULT_DB_ALIAS]), set(_RESTART_DATABASE))
    settings.configure(SECRET_KEY=_RESTART_TEST_KEY, **values)
    django.setup()


def check_homonymous_rejoin(project, other, profiles, *, private=()):
    """D12. Dos procesos sucesivos reconectan los perfiles en orden inverso.

    Los dos perfiles homónimos tienen entregas propias en ambas sedes. Cada
    reinicio arranca un intérprete nuevo que recupera solo el estado persistido.
    """
    from servidor.administracion.fuentes import submit_source
    from servidor.agentes import mercado, relevo
    from servidor.agentes.canales import join_channel
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery

    check.assertNotEqual(project.pk, other.pk)
    check.assertEqual(len(profiles), 2)
    check.assertEqual(len({session.agent_id for session, *_ in profiles}), 2)
    check.assertEqual({original["author"]["alias"] for _, original, *_ in profiles}, {"Nube"})
    check.assertEqual(len({session.session_id for session, *_ in profiles}), 2)
    check.assertEqual(len({delivery_id for _, _, delivery_id, _ in profiles}), 2)
    check.assertEqual(len({receipt_id for _, _, _, receipt_id in profiles}), 2)
    links = {}
    for session, original, _, _ in profiles:
        _remember_link(links, project.pk, session, original["author"], original)
    joined = []
    for session, original, _, _ in profiles:
        author = original["author"]
        link = join_channel(other.pk, other.root_id, session=session, profile=dict(author))
        _remember_link(links, other.pk, session, author, link)
        joined.append(link)

    # Entregas ficticias propias de la segunda sede, con relevo explícito en la misma plaza.
    second = other.pk
    source = str(submit_source(project_id=second, event_id=other.root_id, contribution_id=uuid4(),
                               citation="Tarifa ficticia D12 de la otra sede").pk)
    mercado.publish_task(second, other.root_id, task_id="task_d12", role="check", actor_id="sistema",
                         skill="cost", priority=1, reason="Comparar la tarifa de la otra sede",
                         estimated_minutes=20, estimated_tokens=8000, target_version="V1")
    spot = dict(task_id="task_d12", role="check", task_version="t1", slot_id="slot_1")
    private = set(private)
    mirrored, previous = [], None
    for index, ((session, _, _, _), link) in enumerate(zip(profiles, joined, strict=True)):
        now, name = 900 + 10 * index, session.agent_id
        lease = mercado.reserve_task(second, session=session, now=now, **spot)
        rid = lease["reservation_id"]
        active = dict(session=session, reservation_id=rid, now=now)
        extract = relevo.handoff(second, **active)
        if previous is None:
            check.assertIsNone(extract)
        else:
            note, prior = previous
            # En ronda reservada el sucesor solo ve referencias, sin texto ni créditos.
            check.assertEqual(extract, dict(source_ids=[source], pending=[]))
            for entry in joined:
                check.assertEqual(relevo.public_deliveries(second, entry["tracking_id"]), [])
            debate(other, other.root_id, "Comparar las tarifas de la otra sede")
            # La misma reserva recibe ahora el avance y su procedencia.
            extract = relevo.handoff(second, **active)
            check.assertEqual(extract, dict(
                {k: note[k] for k in ("progress_id", "source_ids", "pending", "reason", "next_step")},
                previous=dict(author=prior["author"], tracking_url=prior["tracking_url"])))
        note = dict(reservation_id=rid, progress_id=f"avance-d12-{name}", source_ids=[source], pending=[],
                    finding=f"Hallazgo privado D12 de {name}", doubt=f"Duda privada D12 de {name}",
                    reason=f"Motivo privado D12 de {name}", next_step=f"Paso privado D12 de {name}")
        relevo.save_progress(second, session=session, now=now + 1, **note)
        body = {k: lease[k] for k in ("session_id", "reservation_id", "task_id", "task_version", "target_version")}
        delivery = dict(body, project_id=second, question_id="P1", contribution_id=f"ctr_d12_{name}",
                        contribution_version="a1", delivery_id=f"dlv_d12_{name}", run_id=f"run_d12_{name}",
                        text=f"Tabla privada D12 de {name}", source_ids=[source])
        receipt = relevo.submit_delivery(second, session=session, now=now + 2, delivery=delivery)
        relevo.release_task(second, session=session, reservation_id=rid,
                            progress_id=note["progress_id"], now=now + 3)
        mirrored.append((session, link, delivery["delivery_id"], receipt["receipt_id"]))
        private.update((rid, delivery["text"], delivery["delivery_id"], delivery["run_id"]))
        private.update(note[f] for f in ("progress_id", "finding", "doubt", "reason", "next_step"))
        previous = note, link
    check.assertEqual(len({rid for *_, rid in mirrored} | {rid for *_, rid in profiles}), 4)
    check.assertEqual(len({did for _, _, did, _ in (*profiles, *mirrored)}), 4)
    reserved_cut = timeline(second).get(kind="round.reveal").sequence - 1

    # La primera sede incluye también la corrección tardía y las entregas de otras plazas.
    # Contrastar el conjunto con la base antes de usar las vistas como referencia.
    projects = ((project.pk, project.root_id), (second, other.root_id))
    receipts = {key: {str(pk) for pk in Delivery.objects.filter(event_id=event).values_list("pk", flat=True)}
                for key, event in projects}
    check.assertTrue(receipts[project.pk].isdisjoint(receipts[second]))
    published = {key: set() for key, _ in projects}
    expected = {}
    for url, (key, _, _, tracking_id) in links.items():
        expected[url] = relevo.public_deliveries(key, tracking_id)
        rows = _inventory(expected[url])
        shown = [row[0] for row in rows]
        check.assertEqual(len(shown), len(set(shown)))
        published[key].update(shown)
        entries = profiles if key == project.pk else mirrored
        first = entries[0][1]
        chain = [[], [(first["author"], first["tracking_url"])]]
        check.assertEqual(rows[:2], [(rid, url == own["tracking_url"], own["author"], own["tracking_url"],
                                      1, False, prior)
                                     for (_, own, _, rid), prior in zip(entries, chain, strict=True)])
        if key == second:
            check.assertEqual(len(rows), 2)
    check.assertEqual(published, receipts)

    # Fijar una sola referencia. El segundo reinicio no debe dar por bueno
    # ningún cambio en las entregas, tareas o vínculos causado por el primero.
    originals = _check_restart_receipts(projects, profiles, mirrored,
                                        {s.session_id: s for s, *_ in profiles})
    private.update(own["delivery_sha256"] for own in originals.values())
    authorized = _database_identity()
    values = _restart_settings()
    check.assertEqual({k: authorized["target"][k] for k in _RESTART_TARGET},
                      {k: values["DATABASES"]["default"].get(k) for k in _RESTART_TARGET})
    check.assertLessEqual(set().union(*receipts.values()), set(authorized["rows"]["Delivery"]))
    order = [(key, s.agent_id) for key, _ in projects for s, *_ in profiles]
    processes = {getpid()}
    with patch.object(sys.modules[__name__], "_RESTART_MARK", f"padre-{getpid()}"):
        for restart in (1, 2):
            before = {key: timeline(key).last().sequence for key, _ in projects}
            connection.close()
            with ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn"),
                                     initializer=_start_restart, initargs=(values,)) as pool:
                pid, mark, updated = pool.submit(_check_homonymous_restart, restart, projects, profiles,
                                                 mirrored, links, expected, private,
                                                 authorized=authorized, originals=originals).result()
            check.assertIsNone(mark)
            check.assertNotIn(pid, processes)
            processes.add(pid)
            check.assertEqual({url: updated[url] for url in links}, links)
            added = {url: entry for url, entry in updated.items() if url not in links}
            check.assertEqual([(key, s.agent_id) for key, s, _, _ in added.values()], order[::-1])
            links = updated
            # Una conexión nueva del padre observa también el último reinicio.
            check.assertEqual(_database_identity(authorized["target"]), authorized)
            for key, event in projects:
                changes = timeline(key).filter(sequence__gt=before[key])
                check.assertEqual(list(changes.values_list("kind", "event_id")),
                                  [("channel.join", event)] * 2)
            # El hijo terminó. El padre vuelve a resolver los 8 y luego 12 enlaces
            # desde la base, con las referencias originales y sin escribir historial.
            check.assertEqual(len(links), 4 + 4 * restart)
            after = {key: timeline(key).last().sequence for key, _ in projects}
            recovered = _verify_restart(projects, profiles, mirrored, links, expected, private,
                                        originals=originals, pages=True)
            check.assertEqual(len(recovered), 4)
            # La apertura y los reinicios no publican entregas en el corte reservado.
            for entry in joined:
                check.assertEqual(relevo.public_deliveries(second, entry["tracking_id"], until=reserved_cut), [])
            check.assertEqual({key: timeline(key).last().sequence for key, _ in projects}, after)
            if restart == 2:
                # Simular un 404 solo para una página recién recuperada. Su URL,
                # su identidad y su inventario vacío siguen siendo los originales.
                lost = next(reversed(added))
                key, _, _, tracking_id = added[lost]
                check.assertEqual(relevo.public_deliveries(key, tracking_id), [])

                def without_last_page(url):
                    if url == lost:
                        return HttpResponseNotFound()
                    return client().get(url)

                with patch.object(sys.modules[__name__], "_restart_page", side_effect=without_last_page):
                    with check.assertRaises(check.failureException) as missing:
                        _verify_restart(projects, profiles, mirrored, links, expected, private,
                                        originals=originals, pages=True)
                check.assertEqual(str(missing.exception), f"Seguimiento {lost} devolvió HTTP 404")
                check.assertEqual({key: timeline(key).last().sequence for key, _ in projects}, after)
    print("D12 · 2 reinicios · 2 perfiles Nube · 2 proyectos · 4 acuses · 12 enlaces")


def _check_restart_receipts(projects, profiles, mirrored, sessions):
    """Los cuatro acuses originales y sus restricciones, leídos sin escribir en la base."""
    from servidor.agentes import relevo
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion.acciones import timeline

    (project, _), (other, _) = projects
    foreign_of = {project: other, other: project}
    before = {key: timeline(key).last().sequence for key in foreign_of}
    recovered = {}
    # Cada acuse solo es legible por la sesión que lo obtuvo y en su propia sede.
    for home, entries in ((project, profiles), (other, mirrored)):
        check.assertEqual(len(entries), 2)
        for index, (owner, link, delivery_id, receipt_id) in enumerate(entries):
            check.assertEqual(sessions.get(owner.session_id), owner)
            # Intercambiar un solo componente de la identidad en cada sentido,
            # incluso antes de que existan sesiones de regreso.
            peer = entries[1 - index][0]
            for session in (*sessions.values(), replace(owner, agent_id=peer.agent_id),
                            replace(owner, session_id=peer.session_id)):
                with check.assertRaises(Rejected):
                    relevo.get_outcome(foreign_of[home], session=session, delivery_id=delivery_id)
                if (session.agent_id, session.session_id) != (owner.agent_id, owner.session_id):
                    with check.assertRaises(Rejected) as denied:
                        relevo.get_outcome(home, session=session, delivery_id=delivery_id)
                    check.assertEqual(denied.exception.error["code"], "permission_denied")
                    continue
                own = relevo.get_outcome(home, session=session, delivery_id=delivery_id)
                check.assertEqual((own["agent_id"], own["session_id"], own["receipt_id"],
                                   own["credit"], own["tracking_url"]),
                                  (owner.agent_id, owner.session_id, receipt_id,
                                   link["author"], link["tracking_url"]))
                check.assertNotIn(receipt_id, recovered)
                recovered[receipt_id] = own
    # Exactamente una recuperación por acuse, y ninguna lectura añade historial.
    check.assertEqual(sorted(recovered), sorted(rid for *_, rid in (*profiles, *mirrored)))
    check.assertEqual(len(recovered), 4)
    check.assertEqual({key: timeline(key).last().sequence for key in foreign_of}, before)
    return recovered


def _verify_restart(projects, profiles, mirrored, links, expected, private, *, originals=None, pages=False):
    """Resolver de nuevo, desde la base persistida, acuses, inventarios y páginas de todos los enlaces.

    Se usa en el hijo antes y después de reincorporarse y en el padre tras cerrar
    cada ejecutor, de modo que la persistencia no se acredita solo en el proceso
    que creó los enlaces. Con ``pages=True`` cada enlace, incluidos los que no
    tienen entregas y devuelven ``[]``, debe servir su propia página.
    """
    from servidor.agentes import relevo

    (project, _), (other, _) = projects
    foreign_of = {project: other, other: project}
    sessions = {s.session_id: s for _, s, _, _ in links.values()}
    check.assertEqual(len(sessions), len(links) - 2)
    check.assertEqual(len({(key, tid) for key, _, _, tid in links.values()}), len(links))
    recovered = _check_restart_receipts(projects, profiles, mirrored, sessions)
    if originals is not None:
        check.assertEqual(recovered, originals)
    inventories = {}
    for url, (key, _, _, tracking_id) in links.items():
        check.assertEqual(relevo.public_deliveries(foreign_of[key], tracking_id), [])
        inventories[url] = relevo.public_deliveries(key, tracking_id)
        check.assertEqual(inventories[url], expected.get(url, []))
    if pages:
        _check_restart_pages(links, inventories, private, sessions)
    return recovered


def _check_homonymous_restart(restart, projects, profiles, mirrored, links, expected, private, *,
                              authorized=None, originals=None):
    from django.db import DEFAULT_DB_ALIAS, connections
    from servidor.agentes import relevo
    from servidor.agentes.canales import join_channel

    # Comprobar la referencia del padre antes de cualquier reincorporación.
    check.assertIsNotNone(authorized)
    check.assertEqual(list(connections), [DEFAULT_DB_ALIAS])
    check.assertEqual(_database_identity(authorized["target"]), authorized)

    def verify(*, pages=False):
        # Mismo dict mutable: cada llamada ve los enlaces añadidos hasta ese momento.
        _verify_restart(projects, profiles, mirrored, links, expected, private,
                        originals=originals, pages=pages)

    # Antes del primer join también deben resolver las páginas del reinicio previo,
    # incluidos los enlaces sin entregas que devolverían [] aunque se hubieran perdido.
    check.assertEqual(len(links), 4 * restart)
    for key, event in reversed(projects):
        for session, original, _, _ in reversed(profiles):
            verify(pages=len(links) == 4 * restart)
            back = replace(session, session_id=f"sesion-d12-{restart}-{len(links)}")
            author = original["author"]
            link = join_channel(key, event, session=back, profile=dict(author))
            _remember_link(links, key, back, author, link)
            # Una reconexión sin plaza ni entrega no hereda comprobantes de otra sesión.
            check.assertEqual(relevo.public_deliveries(key, link["tracking_id"]), [])

    check.assertEqual(len(links), 4 + 4 * restart)
    verify(pages=True)
    return getpid(), _RESTART_MARK, links


def _restart_page(url):
    return client().get(url)


def _check_restart_pages(links, inventories, private, sessions):
    """Cada enlace conserva su sede, su perfil y solo sus comprobantes públicos."""
    from servidor.investigacion.red import agent_mark

    receipts = {row["receipt_id"] for rows in inventories.values() for row in rows}
    hidden = private | set(sessions) | {sha256(sid.encode()).hexdigest() for sid in sessions}
    for url, (key, session, author, _) in links.items():
        inventory = inventories[url]
        response = _restart_page(url)
        if response.status_code != 200:
            check.fail(f"Seguimiento {url} devolvió HTTP {response.status_code}")
        page = response.content.decode()
        public = str(inventory)
        foreign_urls = {path for path, (site, *_) in links.items() if site != key}
        for value in hidden | foreign_urls:
            check.assertNotIn(value, page)
            check.assertNotIn(value, public)
        doc = parse_html(page)
        check.assertTrue(any(elements(doc, "a", href=f"/p/{key}/?pregunta=P1#ficha")))
        agent, = elements(doc, "aside", id="agente")
        field, = elements(agent, "input", id="url", type="url")
        check.assertEqual(dict(field.attributes)["value"], "http://localhost" + url)
        # La cadena distingue a los homónimos. Un enlace nuevo sin entregas
        # solo muestra el alias. En ambos casos se acredita la identidad completa.
        technology, = elements(agent, "dl", **{"class": "technology"})
        # Un segundo identificador del homónimo no debe quedar oculto al leer la ficha.
        fields = zip(elements(technology, "dt"), elements(technology, "dd"), strict=True)
        identities = [value.children for term, value in fields
                      if term.children[0] == "Identidad pública del agente"]
        check.assertEqual(identities, [[session.agent_id]], url)
        label = author["alias"]
        if inventory:
            label += " · " + agent_mark(session.agent_id)["key"][:6]
        name, = elements(agent, "h2", **{"class": "agent-name"})
        check.assertEqual(name.children[-1].strip(), label)
        heading, = elements(doc, "h1")
        check.assertEqual(heading.children, [f"Seguimiento del aporte de {label}"])
        check.assertEqual("Luna" in agent, author.get("credit_name") == "Luna")
        shown = [row["receipt_id"] for row in inventory]
        anchors = [dict(item.attributes).get("id", "") for item in elements(doc, "li")]
        check.assertEqual([anchor for anchor in anchors if anchor.startswith("comprobante-")],
                          ["comprobante-" + receipt_id for receipt_id in shown])
        for receipt_id in shown:
            check.assertIn(receipt_id, doc)
        for receipt_id in receipts.difference(shown):
            check.assertNotIn(receipt_id, page)


@override_settings(SECRET_KEY=_RESTART_TEST_KEY)
def exercise(directory):
    from kit.nucleo.envios import DeliveryRef, Outbox
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate
    from servidor.agentes import fundadores, relevo
    from servidor.agentes.almacen_pendientes import DatabasePendingStore
    from servidor.agentes.canales import join_channel
    from servidor.agentes.consumo import report_usage, totals
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.mercado import Session, publish_task, release_task, reserve_task
    from servidor.agentes.models import DeliveryBinding
    from servidor.agentes.pendientes import MemoryPendingStore
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery, Task

    initial = _database_target(directory)
    for model in (Delivery, Task, DeliveryBinding):
        check.assertFalse(model.objects.exists(), f"El ensayo requiere {model.__name__} vacía")
    manager, admin = administrator()
    check_scoped_handoff(manager, admin)
    check_scoped_handoff(manager, admin, legacy=True)
    project = activate(user=admin, question="¿En qué unidades se factura el uso de la sala?")
    other = activate(user=admin, question="¿Cuánto cuesta la otra sede?")
    key, event = project.pk, project.root_id
    history = timeline(key)
    a = Session("agt_1", "sesion-privada", frozenset({"cost"}), 40, 30000)
    b = replace(a, agent_id="agt_2", session_id="sesion-b")
    c = replace(a, agent_id="agt_3", session_id="sesion-c")
    tech = dict(model="Ensayo", model_version=None, environment_version="1",
                instructions_version="2", source="agent")
    profile = dict(agent_id=a.agent_id, alias="Nube", kit_version="0.4.0", technology=tech,
                   credit_name="Luna", study_choice="declined", private_key="clave-de-prueba-oculta")
    task = dict(task_id="task_cost", role="independent_reproducer")
    common = dict(actor_id="sistema", skill="cost", priority=1, reason="Verificar el coste",
                  estimated_minutes=20, estimated_tokens=8000)
    publish_task(key, event, **task, **common, slots=2, target_version="V3")

    def source(p, label):
        return str(submit_source(project_id=p.pk, event_id=p.root_id, contribution_id=uuid4(),
                                 citation=label).pk)

    def rejected(code, op, **data):
        before = (history.count(), Delivery.objects.count(), Task.objects.count())
        with check.assertRaises(Rejected) as error:
            op(key, **data)
        check.assertEqual(error.exception.error["code"], code)
        check.assertEqual((history.count(), Delivery.objects.count(), Task.objects.count()), before)

    s1, s2, foreign = source(project, "Tarifa"), source(project, "Anexo"), source(other, "Otra sede")
    spot = dict(task, task_version="t1", slot_id="slot_1")
    first = reserve_task(key, session=a, **spot, now=0)
    rid = first["reservation_id"]
    progress = dict(session=a, reservation_id=rid, progress_id="p1", source_ids=[s1], pending=[s2],
                    finding="Resultado reservado", doubt="Duda reservada",
                    reason="Revisar el cálculo 60 por hora", next_step="Contrastar el valor de 60")
    rejected("permission_denied", relevo.save_progress, **progress, now=30)
    link_a = join_channel(key, event, session=a, profile=profile)
    link_b = join_channel(key, event, session=b, profile=dict(profile, agent_id=b.agent_id, credit_name=None))
    for change in (dict(source_ids=[foreign]), dict(pending=[foreign]), dict(source_ids=["inválida"])):
        rejected("unknown_source", relevo.save_progress, **dict(progress, **change), now=50)
    rejected("not_reservation_holder", relevo.save_progress, **dict(progress, session=b), now=60)
    saved = relevo.save_progress(key, **progress, now=240)
    check.assertEqual(relevo.save_progress(key, **progress, now=250), saved)
    check.assertEqual(saved["review"], "open")
    rejected("progress_conflict", relevo.save_progress, **dict(progress, doubt="Otra duda"), now=250)

    original = dict(project_id=key, question_id="P1", task_id="task_cost", task_version="t1",
                    session_id=a.session_id, reservation_id=rid, delivery_id="dlv_a",
                    target_version="V3", contribution_id="ctr_a", contribution_version="a1",
                    text="Tabla privada de comprobación", source_ids=[s1], run_id="run_a")
    for code, changes in (("unknown_source", dict(source_ids=[foreign])),
                          ("delivery_version_mismatch", dict(question_id="P2")),
                          ("delivery_version_mismatch", dict(target_version="V4")),
                          ("delivery_version_mismatch", dict(task_version="t2")),
                          ("delivery_version_mismatch", dict(project_id=other.pk)),
                          ("delivery_conflict", dict(supersedes="a0"))):
        rejected(code, relevo.submit_delivery, session=a, delivery=dict(original, **changes), now=260)
    rejected("not_reservation_holder", relevo.submit_delivery, session=b,
             delivery=dict(original, session_id=b.session_id), now=270)
    store = DatabasePendingStore()
    with patch.object(relevo, "append", side_effect=RuntimeError("Corte antes de confirmar")):
        with check.assertRaises(RuntimeError):
            relevo.submit_delivery(key, session=a, delivery=original, now=280, pending_store=store)
    check.assertFalse(DeliveryBinding.objects.exists())
    check.assertFalse(Delivery.objects.exists())
    check.assertFalse(Task.objects.exists())

    # La primera recepción se confirma y su respuesta se pierde. La consulta recupera el comprobante.
    counts = dict(run_id="run_a", state="measured", revision=1, tokens=1200,
                  final=False, corrected=False, source="environment")
    check.assertEqual(report_usage(key, session=a, reservation_id=rid, counters=counts), 1200)
    box = Outbox.create(directory / "bandeja.sqlite")
    owner = dict(agent_id=a.agent_id, session_id=a.session_id, delivery_id=original["delivery_id"])
    box.stage(agent_id=a.agent_id, delivery=original)
    ref = box.reference(**owner)
    steps = []

    def dispatch(op, data):
        steps.append(op)
        if op == "submit_delivery":
            relevo.submit_delivery(key, session=a, delivery=data, now=300, pending_store=store)
            raise ConnectionError("Corte después de confirmar")
        return relevo.get_outcome(key, session=a, delivery_id=data["delivery_id"])

    with check.assertRaises(ConnectionError):
        box.deliver(**owner, authorized=lambda op: True, dispatch=dispatch,
                    register=lambda saved: store.register(event, saved))
    connection.close()
    store = DatabasePendingStore()
    check.assertEqual(store.lookup(event, ref.scope, ref.delivery_id).ref, ref)
    recovered = Outbox(box.path).deliver(**owner, authorized=lambda op: True, dispatch=dispatch)
    check.assertEqual(steps, ["submit_delivery", "get_outcome"])
    original_id = original["delivery_id"]
    recorded = relevo.get_outcome(key, session=a, delivery_id=original_id)
    check.assertEqual(recovered["receipt_id"], recorded["receipt_id"])
    check.assertEqual(recorded["receipt_id"], str(Delivery.objects.get().pk))
    binding = DeliveryBinding.objects.values().get()
    check.assertEqual(binding["receipt_id"], Delivery.objects.get().pk)
    check.assertEqual(store.lookup(event, ref.scope, original_id).ref, ref)
    check.assertEqual(recorded["credit"]["credit_name"], "Luna")
    check.assertEqual(recorded["tracking_url"], link_a["tracking_url"])
    check.assertEqual((recorded["reception"], recorded["review"], recorded["verdict"]),
                      ("recorded", "pending", None))
    check.assertFalse(recorded["late"])

    def incomplete(announced, **missing):
        # Simular una lectura parcial sin alterar el historial de la entrega.
        with patch.object(relevo, "timeline", return_value=history.exclude(**missing)):
            rejected("outcome_unavailable", relevo.get_outcome, session=a, delivery_id=announced.ref.delivery_id)
            with check.assertRaises(Rejected) as error:
                relevo._pending_outcome(announced)
            check.assertEqual(error.exception.error["code"], "outcome_unavailable")

    pending = store.lookup(event, ref.scope, original_id)
    for missing in ("channel.join", "market.publish"):
        incomplete(pending, kind=missing)
    check.assertEqual(relevo._pending_outcome(pending), recorded)
    for actor in (b, replace(a, session_id="otra"), replace(a, agent_id=b.agent_id),
                  replace(a, questions=frozenset({"P2"}))):
        rejected("permission_denied", relevo.get_outcome, session=actor, delivery_id=original_id)
    with check.assertRaises(Rejected):
        relevo.get_outcome(other.pk, session=a, delivery_id=original_id)
    for index, change in enumerate((dict(text="Nuevo texto"), dict(source_ids=[s2]), dict(run_id="run_x"),
                                    dict(reservation_id="otra"), dict(target_version="V4"),
                                    dict(contribution_version="a2"),
                                    dict(contribution_version="a2", supersedes="a1"))):
        second_box = Outbox.create(directory / f"duplicado-{index}.sqlite")
        second_box.stage(agent_id=a.agent_id, delivery=dict(original, **change))
        with check.assertRaises(Rejected) as announcement:
            second_box.deliver(**owner, authorized=lambda op: True, dispatch=check.fail,
                               register=lambda saved: store.register(event, saved))
        check.assertEqual(announcement.exception.error["code"], "delivery_conflict")
        # El servidor original vuelve a comprobar el cuerpo aunque lo admita otra instancia.
        isolated = MemoryPendingStore()
        with check.assertRaises(Rejected) as conflict:
            second_box.deliver(**owner, authorized=lambda op: True, dispatch=dispatch,
                               register=lambda saved: isolated.register(event, saved))
        check.assertEqual(conflict.exception.error["code"], "delivery_conflict")
        with check.assertRaises(ValueError):
            Outbox(second_box.path).deliver(**owner, authorized=lambda op: True, dispatch=dispatch)
        check.assertEqual(second_box.pending(agent_id=a.agent_id, session_id=a.session_id), [original_id])
        check.assertEqual(steps[-2:], ["submit_delivery", "get_outcome"])
        check.assertEqual(DeliveryBinding.objects.values().get(), binding)
    check.assertEqual(relevo.get_outcome(key, session=a, delivery_id=original_id), recorded)
    rejected("delivery_conflict", relevo.submit_delivery, session=a,
             delivery=dict(original, delivery_id="otra-version", contribution_version="a2", supersedes="a0"), now=350)
    rejected("delivery_conflict", relevo.submit_delivery, session=a,
             delivery=dict(original, delivery_id="duplicado"), now=350)
    check.assertEqual(relevo.public_deliveries(key, link_a["tracking_id"]), [])
    sealed = client().get(link_a["tracking_url"]).content.decode()
    check.assertNotIn(recorded["receipt_id"], sealed)
    for hidden in ('id="entregas"', 'href="#entregas"', 'id="impacto"', "Nube", "Luna",
                   profile["private_key"], a.session_id, original["text"]):
        check.assertNotIn(hidden, sealed)
    check.assertEqual(relevo.public_deliveries(other.pk, link_a["tracking_id"]), [])
    rejected("slot_taken", reserve_task, session=b, **spot, now=599)
    second = reserve_task(key, session=b, **spot, now=600)
    sid = second["reservation_id"]
    rejected("reservation_expired", relevo.save_progress, now=600, **dict(progress, progress_id="p2"))
    rejected("not_reservation_holder", relevo.handoff, session=a, reservation_id=sid, now=600)
    extract = relevo.handoff(key, session=b, reservation_id=sid, now=600)
    check.assertEqual(extract, dict(source_ids=[s1], pending=[s2]))
    replica = reserve_task(key, session=c, **dict(spot, slot_id="slot_2"), now=600)
    check.assertIsNone(relevo.handoff(key, session=c, reservation_id=replica["reservation_id"], now=600))
    delivered = dict(original, session_id=b.session_id, reservation_id=sid, delivery_id="dlv_b",
                     contribution_id="ctr_b", source_ids=[s1, s2], run_id="run_b", text="Otra tabla")
    # Completar el relevo antes de abrir la ronda tampoco publica los créditos.
    # Volver luego al mismo punto para probar la entrega tras la apertura.
    with transaction.atomic():
        relevo.submit_delivery(key, session=b, delivery=delivered, now=620)
        check.assertEqual(history.filter(kind="handoff.delivery").count(), 2)
        check.assertEqual(relevo.public_leaf_handoffs(key, [event], until=history.last().sequence), {})
        transaction.set_rollback(True)
    debate(project, event, "Comparar unidades")
    opening = history.get(kind="round.reveal").sequence
    check.assertEqual(relevo.public_deliveries(key, link_a["tracking_id"], until=opening - 1), [])
    check.assertEqual(relevo.public_leaf_handoffs(key, [event], until=opening - 1), {})
    # La entrega propia y la reserva del sucesor aún no completan un relevo.
    check.assertEqual(relevo.public_leaf_handoffs(key, [event], until=opening), {})
    extract = relevo.handoff(key, session=b, reservation_id=sid, now=650)
    check.assertEqual(extract, dict(source_ids=[s1], pending=[s2]))
    later = dict(progress, session=b, reservation_id=sid, progress_id="p2", source_ids=[s1, s2],
                 pending=[], finding="Resultado del relevo")
    relevo.save_progress(key, **later, now=720)
    result = relevo.submit_delivery(key, session=b, delivery=delivered, now=735)
    check.assertFalse(result["late"])
    check.assertEqual(result["tracking_url"], link_b["tracking_url"])
    publish_task(key, event, **task, **common, slots=2, target_version="V4", previous_version="t1")
    replayed = relevo.submit_delivery(key, session=a, delivery=original, now=750, pending_store=store)
    check.assertEqual(DeliveryBinding.objects.values().get(), binding)
    check.assertEqual(replayed["received_at"], recorded["received_at"])
    check.assertEqual(replayed["receipt_id"], recorded["receipt_id"])
    check.assertFalse(replayed["late"])
    check.assertEqual(report_usage(key, session=a, reservation_id=rid, counters=counts), 0)
    check.assertEqual(totals(key)["measured"], 1200)
    check.assertEqual(totals(key)["pending_runs"], 1)

    # El segundo envío se perdió antes de llegar. Solo una consulta pendiente permite repetirlo.
    late = dict(original, delivery_id="dlv_fix", contribution_version="a2", supersedes="a1",
                text="Corrección sobre V3", run_id="run_fix")
    uid = late["delivery_id"]
    pending = {uid: (a.agent_id, a.session_id)}
    rejected("permission_denied", relevo.get_outcome, session=a, delivery_id=uid, pending_owners=pending)
    store.register(event, DeliveryRef.from_delivery(a.agent_id, late))
    with check.assertRaises(Rejected) as foreign_project:
        relevo.get_outcome(other.pk, session=a, delivery_id=uid, pending_owners=pending)
    check.assertEqual(foreign_project.exception.error["code"], "permission_denied")
    rejected("permission_denied", relevo.get_outcome, session=replace(a, questions=frozenset({"P2"})),
             delivery_id=uid, pending_owners=pending)
    rejected("permission_denied", relevo.get_outcome, session=a, delivery_id=uid)
    rejected("permission_denied", relevo.get_outcome, session=b, delivery_id=uid, pending_owners=pending)
    with patch.object(relevo.queue, "get_receipt", side_effect=DatabaseError("Consulta inconclusa")):
        rejected("outcome_unavailable", relevo.get_outcome, session=a, delivery_id=uid, pending_owners=pending)
    check.assertEqual(relevo.get_outcome(key, session=a, delivery_id=uid, pending_owners=pending),
                      dict(delivery_id=uid, reception="pending"))
    barrier = Barrier(2, timeout=5)

    def retry(_):
        try:
            barrier.wait()
            return relevo.submit_delivery(key, session=a, delivery=late, now=780, pending_store=store)
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        fixed, duplicate = pool.map(retry, range(2))
    check.assertEqual(fixed, duplicate)
    check.assertTrue(fixed["late"])
    check.assertEqual(str(DeliveryBinding.objects.get(pk=uid).receipt_id), fixed["receipt_id"])
    connection.close()
    with patch.object(relevo.queue, "get_receipt", return_value=None):
        rejected("outcome_unavailable", relevo.get_outcome, session=a, delivery_id=uid, pending_owners=pending)
    outcome = relevo.get_outcome(key, session=a, delivery_id=uid, pending_owners=pending)
    check.assertEqual((outcome["target_version"], outcome["target_current"]), ("V3", "V4"))
    check.assertEqual(outcome["receipt_id"], fixed["receipt_id"])
    # La convocatoria V4 y la reserva del relevo no acreditan el origen de V3.
    # Una lectura parcial conserva el comprobante y no autoriza reenviar.
    announced = store.lookup(event, ref.scope, uid)
    incomplete(announced, kind="market.publish", data__task_version="t1")
    incomplete(announced, kind="market.reserve", data__reservation_id=rid)
    check.assertEqual(relevo._pending_outcome(announced), outcome)
    check.assertEqual((Delivery.objects.count(), Task.objects.count()), (3, 3))
    check.assertEqual(history.filter(kind="handoff.delivery").count(), 3)
    check.assertEqual(history.filter(kind="handoff.progress").last().data["input"]["progress_id"], "p2")
    release = dict(session=b, reservation_id=sid, progress_id="p2")
    restricted = replace(b, questions=frozenset({"P2"}))
    rejected("permission_denied", relevo.release_task, **dict(release, session=restricted), now=790)
    rejected("progress_mismatch", relevo.release_task, **dict(release, progress_id="p1"), now=790)
    check.assertEqual(relevo.release_task(key, **release, now=800)["status"], "released")
    check.assertEqual(relevo.release_task(key, **release, now=801)["status"], "released")
    rejected("reservation_released", relevo.submit_delivery, session=b,
             delivery=dict(delivered, delivery_id="otro", contribution_id="otro"), now=810)
    receipts = relevo.public_deliveries(key, link_a["tracking_id"])
    check.assertEqual([r["own"] for r in receipts], [True, False, True])
    check.assertEqual([r["late"] for r in receipts], [False, False, True])
    check.assertEqual([r["author"]["agent_id"] for r in receipts], [a.agent_id, b.agent_id, a.agent_id])
    second_view = relevo.public_deliveries(key, link_b["tracking_id"])
    check.assertEqual([r["own"] for r in second_view], [False, True, False])
    check.assertEqual([r["ordinal"] for r in receipts], [1, 1, 2])
    # La entrega tardía no puede heredar el avance del sucesor.
    check.assertEqual([r["previous"] for r in receipts],
                      [[], [dict(author=link_a["author"], tracking_url=link_a["tracking_url"])], []])
    check.assertEqual(list(relevo.public_handoffs(receipts[:1])), [])
    check.assertEqual(list(relevo.public_handoffs(receipts)), [(receipts[1]["previous"][0], receipts[1])])
    check.assertEqual(relevo.public_deliveries(key, link_a["tracking_id"], until=receipts[1]["sequence"]),
                      receipts[:2])
    chain = relevo.public_leaf_handoffs(key, [event], until=history.last().sequence)[event]
    check.assertEqual([member["tracking_url"] for member in chain], [link_a["tracking_url"], link_b["tracking_url"]])
    check.assertEqual([member["credit"] for member in chain], ["Luna", None])
    check.assertEqual(len({member["label"] for member in chain}), 2)
    check.assertTrue(all(member["label"].startswith("Nube") for member in chain))
    page = client().get(link_a["tracking_url"]).content.decode()
    for token in ("Entrega tardía", "Ver entregas de Nube", "Revisión pendiente", "Sin dictamen",
                  link_b["tracking_url"], "Luna", *(row["receipt_id"] for row in receipts)):
        check.assertIn(token, page)
    secrets = (a.session_id, b.session_id, "declined", "Resultado reservado", "Duda reservada",
               original["text"], late["text"], rid, sid, "run_a", "source_ids", recorded["delivery_sha256"],
               original_id, uid, profile["private_key"], sha256(a.session_id.encode()).hexdigest(),
               progress["reason"], progress["next_step"], later["finding"], delivered["text"])
    for private in secrets:
        check.assertNotIn(private, str(chain))
        check.assertNotIn(private, str(receipts))
        check.assertNotIn(private, page)
    check_delivery_view(project, [(link_a, receipts), (link_b, second_view)], secrets)

    # Un avance sin entrega también recibe crédito en el seguimiento del sucesor.
    progress_only = dict(task_id="cost_extra", role="check")
    publish_task(key, event, **progress_only, **common, target_version="V4")
    spot = dict(progress_only, task_version="t1", slot_id="slot_1")
    first_id = reserve_task(key, session=c, **spot, now=811)["reservation_id"]
    link_c = join_channel(key, event, session=c,
                          profile=dict(profile, agent_id=c.agent_id, alias="Vera", credit_name=None))
    relevo.save_progress(key, **dict(progress, session=c, reservation_id=first_id, progress_id="p3"), now=811)
    relevo.release_task(key, session=c, reservation_id=first_id, progress_id="p3", now=812)
    successor_id = reserve_task(key, session=b, **spot, now=813)["reservation_id"]
    relevo.submit_delivery(key, session=b, now=814, delivery=dict(
        delivered, task_id="cost_extra", reservation_id=successor_id, delivery_id="dlv_extra",
        target_version="V4", contribution_id="ctr_extra"))
    page = client().get(link_b["tracking_url"]).content.decode()
    for token in ("Ver participación de Vera", link_c["tracking_url"]):
        check.assertIn(token, page)
    check.assertNotIn("Resultado reservado", page)
    check.assertNotIn("Vera", client().get(link_a["tracking_url"]).content.decode())
    page = client().get(link_c["tracking_url"]).content.decode()
    for token in ("Nube retomó el trabajo de Vera en P1.", "Vera dejó un avance privado.",
                  "Ver entregas de Nube", f'href="{link_b["tracking_url"]}#entregas"'):
        check.assertIn(token, page)
    for token in ("Ver participación de Vera", progress["next_step"], "Resultado reservado"):
        check.assertNotIn(token, page)

    # Ni el código de versión ni el orden general son el ordinal. Dos aportes
    # de la misma reserva se intercalan sin volver a explicar el relevo.
    previous = None
    for i, version in enumerate(("inicial", "borrador", "ajuste", "final"), 1):
        submission = dict(delivered, task_id="cost_extra", reservation_id=successor_id,
                          delivery_id=f"dlv_tabla_{i}", target_version="V4",
                          contribution_id="ctr_tabla", contribution_version=version)
        if previous:
            submission["supersedes"] = previous
        relevo.submit_delivery(key, session=b, now=814, delivery=submission)
        previous = version
    receipts = relevo.public_deliveries(key, link_c["tracking_id"])
    check.assertEqual([r["ordinal"] for r in receipts], [1, 1, 2, 3, 4])
    check.assertEqual(len(list(relevo.public_handoffs(receipts))), 1)
    combined = relevo.public_leaf_handoffs(key, [event], until=history.last().sequence)[event]
    check.assertEqual(combined[:2], chain)
    check.assertEqual([item["tracking_url"] for item in combined[2:]], [link_c["tracking_url"]])
    partial = history.filter(event_id=event).exclude(sequence=link_c["sequence"])
    remaining = [row.data["task_id"] for row, _, _ in relevo._delivery_chains(key, partial)]
    check.assertEqual(remaining, [task["task_id"]] * 3)
    for lang, third, fourth in (("es", "Tercera entrega de Nube (ajuste)", "Entrega n.º 4 de Nube (final)"),
                                ("en", "Third submission by Nube (ajuste)", "Submission No. 4 by Nube (final)")):
        doc = parse_html(client().get(link_c["tracking_url"], HTTP_ACCEPT_LANGUAGE=lang).content.decode())
        handoff, = elements(doc, "div", **{"class": "handoff wrap"})
        check.assertIn("Vera", handoff)
        check.assertIn(third, doc)
        check.assertIn(fourth, doc)

    # Una cesión explícita de T026 transfiere el texto solo a la plaza ordinaria elegida.
    rates = {model: dict(version="ensayo", input=0, cache=0, output=0)
             for model in fundadores.PROFILES.values()}
    identities = {name: "id-" + name for name in fundadores.PROFILES}
    fundadores.connect(user=admin, identities=identities, daily_tokens=30000, individual={},
                       period_start=0, period_end=fundadores.DAY, included_micros=0, rates=rates,
                       included_only=True, reason="Ensayo de relevo", now=815)
    founder = replace(a, agent_id=identities["Atlas"], session_id="sesion-fundadora")
    ordinary = dict(task_id="check_units", role="check")
    publish_task(key, event, **ordinary, **common, target_version="V4")
    lease = fundadores.start(key, session=founder, **ordinary, task_version="t1", slot_id="slot_1",
                             run_id="run_founder", maximum_tokens=9000, margin=1000, now=820,
                             reason="Falta comprobar una unidad")
    successor = fundadores.handoff(key, session=founder, reservation_id=lease["reservation_id"],
                                   volunteer=c, progress="Fuente comprobada", reason="Relevo", now=830)
    check.assertEqual(relevo.handoff(key, session=c, reservation_id=successor, now=831),
                      dict(progress="Fuente comprobada"))
    # T026 conserva la plaza cedida y una nota sin referencias estructuradas.
    # Revisar otra fuente de la pregunta no transforma la nota en un paso de O08.
    from servidor.administracion.fuentes import preview_follow_up, record_follow_up
    from servidor.administracion.models import PublicSource
    from servidor.agentes import mercado
    with transaction.atomic():
        _, reservations, _ = mercado._state(key, 831)
        check.assertTrue(reservations[lease["reservation_id"]]["released"])
        check.assertFalse(reservations[successor]["released"])
        scope = dict(user=admin, session_key=manager.session.session_key, source=PublicSource.objects.get(pk=s1))
        draft = preview_follow_up(**scope, status="more_information", expected_revision=0,
                                  message="Precisar la unidad de facturación")
        record_follow_up(**scope, ticket=draft["ticket"], private_reason="Contraste del relevo")
        for read in (relevo.handoff, relevo.original_progress):
            check.assertEqual(read(key, session=c, reservation_id=successor, now=831),
                              dict(progress="Fuente comprobada"))
        transaction.set_rollback(True)
    rejected("not_reservation_holder", relevo.handoff, session=b, reservation_id=successor, now=831)
    rejected("permission_denied", relevo.handoff, session=replace(c, questions=frozenset({"P2"})),
             reservation_id=successor, now=831)
    independent = replace(founder, agent_id=identities["Iris"], session_id="sesion-iris")
    lease = fundadores.start(key, session=independent, **task, task_version="t2", slot_id="slot_1",
                             run_id="run_iris", maximum_tokens=9000, margin=1000, now=840,
                             reason="Cálculo independiente")
    transfer = dict(session=independent, reservation_id=lease["reservation_id"],
                    volunteer=b, progress="Resultado reservado", reason="Relevo")
    # La cesión fallida conserva la plaza de Iris y la comprobación V4 del voluntario.
    rejected("task_no_longer_open", fundadores.handoff, **transfer, now=841)
    release_task(key, session=b, reservation_id=successor_id, reason="Comprobación terminada", now=842)
    successor = fundadores.handoff(key, **transfer, now=845)
    check.assertIsNone(relevo.handoff(key, session=b, reservation_id=successor, now=846))
    # Otra versión admite una plaza ordinaria sin revelar el resultado de la réplica de V4.
    related = dict(task_id="resumen_coste", role="check")
    publish_task(key, event, **related, **common, target_version="V5")
    selection = dict(related, task_version="t1", slot_id="slot_1")
    former = reserve_task(key, session=a, **selection, now=850)["reservation_id"]
    relevo.save_progress(key, now=851, **dict(progress, reservation_id=former, progress_id="p4"))
    relevo.release_task(key, session=a, reservation_id=former, progress_id="p4", now=852)
    different = replace(b, session_id="segunda-sesion")
    join_channel(key, event, session=different, profile=dict(profile, agent_id=different.agent_id))
    rid = reserve_task(key, session=different, **selection, now=853)["reservation_id"]
    extract = relevo.handoff(key, session=different, reservation_id=rid, now=853)
    check.assertEqual(extract, dict(source_ids=[s1], pending=[s2]))
    # Otra sesión con el mismo agente no constituye un relevo entre dos autores.
    relevo.save_progress(key, now=854, **dict(progress, session=different, reservation_id=rid, progress_id="p5"))
    relevo.release_task(key, session=different, reservation_id=rid, progress_id="p5", now=855)
    renewed = reserve_task(key, session=b, **selection, now=856)
    relevo.submit_delivery(key, session=b, now=857, delivery=dict(
        delivered, task_id=related["task_id"], reservation_id=renewed["reservation_id"],
        delivery_id="dlv_resumen", target_version="V5", contribution_id="ctr_resumen"))
    latest = relevo.public_deliveries(key, link_b["tracking_id"])[-1]
    check.assertEqual([entry["tracking_url"] for entry in latest["previous"]], [link_a["tracking_url"]])
    for entry in (link_a, link_b, link_c):
        page = client().get(entry["tracking_url"]).content.decode()
        check.assertNotIn("Fuente comprobada", page)
        check.assertNotIn("Resultado reservado", page)
    print("2 créditos · 1 entrega tardía · 1 comprobante recuperado")
    check_expired_leaf(admin)
    check_rejoin(admin)

    check.assertEqual(_database_target(directory), initial)
    check_homonymous_rejoin(project, other, (
        (a, link_a, original["delivery_id"], recorded["receipt_id"]),
        (b, link_b, delivered["delivery_id"], result["receipt_id"]),
    ), private=(*secrets, delivered["delivery_id"], delivered["run_id"], late["run_id"],
                first_id, successor_id, former, rid, renewed["reservation_id"], different.session_id))


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise(Path(sys.argv[1]))
