"""T030. Regreso, selección por dependencias y lectura parcial de datos ficticios."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
import json
import os
import subprocess
from pathlib import Path
import sys
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import connection, transaction

from pruebas.portal_case import administrator, check, client, reconnect, setup
from pruebas.structure_case import debate, split_example


def apply_changes(previous, brief):
    """Aplicar una página de registros completos al archivo local de la sesión."""
    kept = {} if brief["clear_previous"] else {q: list(rows) for q, rows in previous.items()}
    for q in brief["removed"]:
        kept.pop(q, None)
    for q in brief["changed"]:
        kept[q] = [previous[q][i] for i in brief["retained"].get(q, ())]
    for row in map(json.loads, brief["context"].splitlines()):
        check.assertNotIn("offset", row)
        kept[row["question_id"]].append(row)
    return kept


def check_public_response(key, event, other, read):
    """Un enlace corregido para una respuesta no concede usos a la rama que espera."""
    from pruebas.replica_case import join
    from pruebas.revision_aportes_case import reserve
    from servidor.administracion.fuentes import complete_source, submit_source
    from servidor.agentes import mercado, relevo
    from servidor.investigacion import ayuda
    from servidor.investigacion.asignacion_aportes import read_evidence

    ayuda.request_help(key, event, actor_id="Vega", request_id="H04", category="datos", public=True,
                       attempts="Comprobar el calendario", need="Horario del campus", action="Aportar el anexo",
                       responsible="Equipo")
    author = uuid4().hex
    source = submit_source(project_id=key, event_id=event, contribution_id=uuid4(), author_key=author,
                           citation="https://sala.example.org/horario-caduco",
                           passage="Campus. Apertura de lunes a viernes en 2030.")
    # P30 no depende de P17. Una plaza disponible en P30 puede citar esta fuente de P17.
    first, _ = join(key, other, "Vera")
    next_agent, _ = join(key, other, "Cora")
    slot = dict(task_id="P30", task_version="t1", role="check", slot_id="slot_1")
    lease = mercado.reserve_task(key, session=first, now=620, **slot)
    note = dict(session=first, reservation_id=lease["reservation_id"], progress_id="horario")
    uid = str(source.pk)
    relevo.save_progress(key, **note, now=621, source_ids=[uid], pending=[], finding="Horario",
                         doubt="Aula", next_step="Abrir el original")
    relevo.release_task(key, **note, now=622)
    successor = mercado.reserve_task(key, session=next_agent, now=623, **slot)

    def extract(operation=relevo.handoff):
        return operation(key, session=next_agent, reservation_id=successor["reservation_id"], now=624)

    check.assertEqual(extract()["source_ids"], [uid])
    answer = ayuda.respond(key, "H04", source_id=source.pk, answers=dict(
        origin="Campus", validity="2030", information="Apertura de lunes a viernes"))
    initial = read("P31")
    check.assertIn(source.citation, initial["context"])
    check.assertEqual(extract()["next_step"], "Abrir el original")
    # La vigencia también puede cambiar sin sustituir la URL ni la revisión
    # editorial. El paso previo solo queda en la consulta del original.
    with transaction.atomic():
        ask = ayuda.verify(key, "H04", actor_id="Luz", response_sequence=answer.sequence, accepted=False,
                           consumers=[], reason="Precisar el semestre", pending_fields=["validity"])
        complete_source(source=source, author_key=author, review_key=str(ask.pk),
                        answers={"validity": "Primer semestre de 2030"})
        case = ayuda.requests(key)["H04"]
        task = case["validations"][answer.sequence]
        evidence = read_evidence(key, task, **reserve(key, task, "Sol"))
        check.assertEqual(evidence["answers"]["validity"], "Primer semestre de 2030")
        check.assertEqual(answer.data["answers"]["validity"], "2030")
        current = extract()
        check.assertEqual((current["source_ids"], current["source_changes"]), ([uid], [uid]))
        check.assertNotIn("next_step", current)
        check.assertEqual(extract(relevo.original_progress)["next_step"], "Abrir el original")
        brief = read("P31", initial["checkpoint"])
        check.assertEqual(brief["status"], "blocked")
        check.assertNotIn("Primer semestre de 2030", brief["context"])
        notice = json.loads(brief["context"])
        check.assertEqual((notice["source_id"], notice["sequence"], notice["status"]),
                          (uid, task.evidence_sequence, "Aclaración pendiente de revisión"))
        check.assertEqual(read("P31", brief["checkpoint"])["context"], "")
        # Una nota posterior a la corrección sí conserva su siguiente paso.
        fresh = dict(session=next_agent, reservation_id=successor["reservation_id"], progress_id="semestre")
        relevo.save_progress(key, **fresh, now=625, source_ids=[uid], pending=[], finding="Cambio de periodo",
                             doubt="Calendario", next_step="Esperar la validación")
        relevo.release_task(key, **fresh, now=626)
        selected = mercado.select_task(key, session=first, task_id="P30", now=627)
        check.assertEqual(selected["previous_reservation_id"], lease["reservation_id"])
        back = mercado.reserve_task(key, session=first, now=627, **slot,
                                    previous_reservation_id=selected["previous_reservation_id"])
        latest = relevo.handoff(key, session=first, reservation_id=back["reservation_id"], now=628)
        check.assertEqual(latest["next_step"], "Esperar la validación")
        check.assertNotIn("source_changes", latest)
        transaction.set_rollback(True)
    # El enlace se solicita por separado. Un pedido mixto no llega a la memoria.
    for names in (["document", "validity"], ["information", "document"]):
        with check.assertRaisesRegex(ValueError, "no corresponde"):
            ayuda.verify(key, "H04", actor_id="Luz", response_sequence=answer.sequence, accepted=False,
                         consumers=[], reason="Revisar el horario", pending_fields=names)
        check.assertNotIn(answer.sequence, ayuda.requests(key)["H04"]["reviews"])
        check.assertEqual(extract()["next_step"], "Abrir el original")
    review = ayuda.verify(key, "H04", actor_id="Luz", response_sequence=answer.sequence, accepted=False,
                          consumers=[], reason="No abre el horario", pending_fields=["document"])
    waiting = read("P31", initial["checkpoint"])
    check.assertIn("source_unavailable", waiting["context"])
    for operation in (relevo.handoff, relevo.original_progress):
        check.assertEqual(extract(operation), dict(source_ids=[], pending=[]))
    link = "https://sala.example.org/horario-vigente"
    complete_source(source=source, author_key=author, review_key=str(review.pk), answers={"document": link})
    resumed = read("P31", waiting["checkpoint"])
    document = json.loads(resumed["context"])
    check.assertEqual((document["request_id"], document["response_sequence"]), ("H04", answer.sequence))
    check.assertIn(link, document["text"])
    check.assertEqual(document["status"], "Aclaración pendiente de revisión")
    check.assertNotIn(source.citation, str(read("P31")))
    check.assertNotIn(link, str(read("P30")))
    check.assertEqual(resumed["status"], "blocked")
    check.assertEqual(read("P31", resumed["checkpoint"])["context"], "")
    check.assertEqual(extract()["omitted"], ["next_step"])
    task = ayuda.requests(key)["H04"]["validations"][answer.sequence]
    ayuda.verify(key, "H04", **reserve(key, task, "Sol"), response_sequence=answer.sequence, accepted=True,
                 reason="Se verificaron emisor y periodo", consumers=[], excerpts=("Campus", "2030"),
                 clarification_sequence=task.evidence_sequence)
    checked = read("P31", resumed["checkpoint"])
    check.assertIn("Aclaración validada", checked["context"])
    current = extract()
    check.assertEqual((current["source_ids"], current["source_changes"]), ([uid], [uid]))
    check.assertNotIn("next_step", current)
    check.assertEqual(extract(relevo.original_progress)["next_step"], "Abrir el original")


def check_editorial_document(key, vega, iris, source, author, review, read):
    """Una revisión posterior no aporta por sí sola el enlace que se pidió al autor."""
    from servidor.administracion.fuentes import complete_source
    from servidor.agentes import mercado, relevo

    uid = str(source.pk)
    spot = dict(task_id="P17", task_version="t1", role="check", slot_id="slot_1")
    initial = mercado.reserve_task(key, session=vega, now=10, **spot)
    note = dict(session=vega, reservation_id=initial["reservation_id"], progress_id="original")
    relevo.save_progress(key, **note, now=11, source_ids=[uid], pending=[], finding="Tarifa",
                         doubt="Horario", next_step="Abrir el enlace anterior")
    relevo.release_task(key, **note, now=12)
    successor = mercado.reserve_task(key, session=iris, now=13, **spot)
    access = dict(session=iris, reservation_id=successor["reservation_id"], now=14)
    check.assertEqual(relevo.handoff(key, **access)["source_ids"], [uid])
    request = review(source, "unavailable", 0)
    for examining in (False, True):
        if examining:
            review(source, "examining", 1)
        context = read("P17", session=iris, now=14)["context"]
        check.assertIn("source_unavailable", context)
        check.assertNotIn(uid, context)
        for fetch in (relevo.handoff, relevo.original_progress):
            check.assertEqual(fetch(key, **access), dict(source_ids=[], pending=[]))

    # El avance de Iris y el documento nuevo comparten revisión editorial.
    # Solo la secuencia del documento permite retirar el paso desactualizado.
    note = dict(session=iris, reservation_id=successor["reservation_id"], progress_id="espera")
    relevo.save_progress(key, **note, now=15, source_ids=[], pending=[uid], finding="Falta el enlace",
                         doubt="Horario", next_step="Esperar el enlace")
    relevo.release_task(key, **note, now=16)
    back = mercado.reserve_task(key, session=vega, now=17, previous_reservation_id=initial["reservation_id"],
                                **spot)
    access = dict(session=vega, reservation_id=back["reservation_id"], now=18)
    check.assertEqual(relevo.handoff(key, **access), dict(source_ids=[], pending=[]))
    link = "https://sala.example.org/horario-aclarado"
    complete_source(source=source, author_key=author, review_key=f"editorial-{request.pk}",
                    answers={"document": link})
    context = read("P17", session=vega, now=18)["context"]
    check.assertIn(link, context)
    check.assertNotIn(source.citation, context)
    current = relevo.handoff(key, **access)
    check.assertEqual((current["pending"], current["source_changes"]), ([uid], [uid]))
    check.assertNotIn("next_step", current)
    check.assertEqual(relevo.original_progress(key, **access)["next_step"], "Esperar el enlace")


def check_return(admin, review):
    """Vega vuelve con la misma tarea después de dos cambios de enlace y de debate."""
    from kit.nucleo import limites
    from pruebas.replica_case import join
    from servidor.administracion.fuentes import complete_source, submit_source
    from servidor.administracion.proyectos import activate
    from servidor.agentes import canales, memoria, mercado, relevo
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.asignacion_aportes import record_source
    from servidor.investigacion.grafo import depend
    from servidor.investigacion.objeciones import answer_objection

    project = activate(user=admin, question="¿Qué tarifa cubre dos días?")
    key = project.pk
    events = {q["question_id"]: q["event_id"] for q in split_example(project).data["children"]}
    event = events["P17"]
    for q in ("P17", "P30", "P31"):
        debate(project, events[q], "Comparar calendarios")
        mercado.publish_task(key, events[q], task_id=q, actor_id="equipo", role="check", target_version="V1",
                             skill="costes", estimated_minutes=10, estimated_tokens=6000,
                             priority=1, reason="Verificar horas")
    depend(key, consumer="P31", prerequisite="P17", actor_id="equipo", reason="Usa la tarifa")
    vega, _ = join(key, event, "Vega")
    iris, _ = join(key, event, "Iris")
    author = uuid4().hex
    source = submit_source(project_id=key, event_id=event, contribution_id=uuid4(), author_key=author,
                           citation="https://sala.example.org/original", passage="Cláusula de turnos. " * 20)
    record_source(source)
    submit_source(project_id=key, event_id=event, contribution_id=uuid4(), citation="Anexo ya leído")

    def post(kind, body, **fields):
        return canales.post(key, event, session=iris, request_id=uuid4().hex, kind=kind, body=body, **fields)

    note = post("message", "Conversación sobre horarios")
    claim = post("contribution", "Cálculo ya leído", message_sequence=note["sequence"], source_id=source.pk)
    target = dict(target_sequence=claim["sequence"], target_version=1)
    closed = post("objection", "Objeción anterior por redondeo", scope="calculo", **target)

    def read(q, previous=None, *, session=vega, balance=12000, now=10):
        return memoria.session_brief(key, task_id=q, task_version="t1", session=session, previous=previous,
                                     research_margin=6000, handoff_margin=1000, shared_tokens=balance, now=now)

    with transaction.atomic():
        check_editorial_document(key, vega, iris, source, author, review, read)
        transaction.set_rollback(True)

    before = {q: read(q) for q in ("P17", "P30", "P31")}
    check.assertIn(source.citation, before["P17"]["context"])
    check.assertIn(closed["body"], before["P31"]["context"])
    check.assertFalse(before["P31"]["partial"])
    # Un punto antiguo, sin huellas por registro, puede conservar el prefijo ya leído.
    checkpoint = before["P17"]["checkpoint"]
    question, fingerprints = dict(checkpoint.completed).popitem()
    check.assertEqual(question, "P17")
    check.assertGreaterEqual(len(fingerprints), 2)
    old = memoria.Checkpoint.from_json(replace(checkpoint, completed=()).to_json())
    check.assertEqual(read("P17", old), read("P17", checkpoint))
    q, _, count, offset = checkpoint.progress[0]
    for bad in (replace(checkpoint, progress=((q, "x" * 64, count, offset),)),
                replace(checkpoint, completed=((q, ("x" * 64, *fingerprints[1:])),))):
        with check.assertRaises(ValueError):
            memoria.Checkpoint.from_json(bad.to_json())
        with check.assertRaises(ValueError):
            read("P17", bad)
    mismatch = replace(checkpoint, completed=(("P17", fingerprints[:-1]),))
    with check.assertRaises(ValueError):
        memoria.Checkpoint.from_json(mismatch.to_json())
    with check.assertRaises(ValueError):
        read("P17", mismatch)
    connection.close()

    def correct(revision, suffix):
        request = review(source, "unavailable", revision)
        link = f"https://sala.example.org/{suffix}"
        complete_source(source=source, author_key=author, review_key=f"editorial-{request.pk}",
                        answers={"document": link})
        return link

    replaced = correct(0, "intermedio")
    current = correct(1, "vigente")
    answer_objection(key, event, session=vega, request_id="resolver",
                     authorize=lambda *args: args == (key, event, vega, "debate.answer", closed["sequence"]),
                     objection_sequence=closed["sequence"], state="resuelta", response="Calculado sin redondear",
                     evidence="Anexo", justification="Importes exactos", effect="Se conserva el total")
    opened = post("objection", "¿Se acumulan horas entre días?", scope="metodo", source_id=source.pk, **target)
    post("message", "Charla posterior sin efecto")
    submit_source(project_id=key, event_id=events["P30"], contribution_id=uuid4(), citation="Descuento ajeno")
    cut = timeline(key).last().sequence
    returning = replace(vega, session_id="regreso-autorizado")
    # Sin huellas de registros y con cambios, volver a leer la versión completa.
    check.assertEqual(read("P17", old, session=returning)["context"], read("P17", session=returning)["context"])
    delta = read("P31", before["P31"]["checkpoint"], session=returning)
    check.assertCountEqual(delta["changed"], ["P31", "P17"])
    check.assertEqual(delta["checkpoint"].cut, cut)
    check.assertIn(current, delta["context"])
    for hidden in (source.citation, replaced, closed["body"], claim["body"], "Anexo ya leído", author,
                   "Charla posterior", "Descuento ajeno", "Nota de gestión", "Motivo de ensayo"):
        check.assertNotIn(hidden, str(delta))
    objection, document = map(json.loads, delta["context"].splitlines())
    check.assertEqual((objection["kind"], objection["sequence"], objection["target_sequence"]),
                      ("objection", opened["sequence"], claim["sequence"]))
    check.assertEqual((objection["state"], objection["scope"]), ("pendiente", "metodo"))
    check.assertEqual((document["kind"], document["source_id"], document["status"]),
                      ("source", str(source.pk), "Aclaración pendiente de revisión"))
    check.assertEqual(document["text"], current + "\n" + source.passage)
    check.assertEqual(document["sequence"], timeline(key).filter(kind="validation.document").last().sequence)
    cached = apply_changes(apply_changes({}, before["P31"]), delta)
    fresh = apply_changes({}, read("P31"))
    for q in ("P17", "P31"):
        check.assertCountEqual(cached[q], fresh[q])
    check.assertEqual(read("P31", delta["checkpoint"])["context"], "")
    limited = read("P31", memoria.Checkpoint.from_json(before["P31"]["checkpoint"].to_json()),
                   session=replace(returning, questions=frozenset({"P31"})))
    check.assertEqual(limited["removed"], ["P17"])
    legacy = replace(before["P31"]["checkpoint"], completed=())
    reduced = read("P31", memoria.Checkpoint.from_json(legacy.to_json()),
                   session=replace(returning, questions=frozenset({"P31"})))
    check.assertEqual(reduced["removed"], ["P17"])
    check.assertNotIn(current, str(reduced))
    check.assertNotIn(current, str(limited))
    check.assertNotIn(opened["body"], str(limited))
    restored = read("P31", limited["checkpoint"], session=returning)
    check.assertEqual(restored["added"], ["P17"])
    check.assertIn(current, restored["context"])
    side = read("P30", before["P30"]["checkpoint"])
    check.assertIn("Descuento ajeno", side["context"])
    check.assertNotIn(current, side["context"])
    check.assertEqual(timeline(key).last().sequence, cut)

    # Con el saldo justo se puede invalidar lo obsoleto sin gastar el margen del relevo.
    slot = mercado.reserve_task(key, session=vega, task_id="P17", task_version="t1",
                                role="check", slot_id="slot_1", now=10)
    empty = read("P17", before["P17"]["checkpoint"], balance=7000)
    check.assertEqual((empty["estimated_tokens"], empty["context"], empty["pending"]), (0, "", ["P17"]))
    remaining = apply_changes(apply_changes({}, before["P17"]), empty)
    check.assertNotIn(source.citation, str(remaining))
    check.assertNotIn(closed["body"], str(remaining))
    check.assertIn(claim["body"], str(remaining))
    instant = datetime(2030, 1, 1, tzinfo=UTC)
    env = limites.Environment(frozenset({"one_off", "duration_limit", "hard_token_cap"}))
    grant = limites.Grant(mode="one_off", selection="autonomous", authorized=True, tasks=frozenset({"P17"}),
                          starts_at=instant, ends_at=instant + timedelta(minutes=10), token_limit=7350,
                          save=limites.Amount(1000), save_time=timedelta(minutes=1))
    local = limites.Session(grant, lambda: instant)
    check.assertTrue(local.start(env, trigger="person").allowed)
    page = read("P17", empty["checkpoint"], session=replace(vega, tokens=grant.token_limit))
    check.assertEqual(page["status"], "reserved")
    check.assertEqual(page["reading_budget"], 350)
    check.assertTrue(local.check(env, "P17", estimated_tokens=6000 + 350).allowed)
    check.assertLessEqual(page["estimated_tokens"] + 6000 + 1000, 7350)
    check.assertEqual(page["estimated_tokens"], len(page["context"].encode()))
    check.assertEqual(json.loads(page["context"]), objection)
    check.assertEqual((page["reason"], page["review"]), ("reading_limit", "open"))
    check.assertTrue(local.check(env, "P17", estimated_tokens=page["estimated_tokens"] + 6000).allowed)
    check.assertFalse(local.check(env, "P17", estimated_tokens=page["reading_budget"] + 6001).allowed)
    instant = grant.ends_at - grant.save_time
    check.assertFalse(local.permits(env, "P17", "session_brief"))
    check.assertTrue(local.permits(env, "P17", "save_progress"))
    progress = dict(session=vega, reservation_id=slot["reservation_id"], progress_id="lectura", now=550)
    saved = relevo.save_progress(key, **progress, source_ids=[], pending=[str(source.pk)], reason=page["reason"],
                                 finding="Objeción leída", doubt="Falta la cláusula", next_step="Abrir el enlace")
    check.assertEqual(saved["review"], "open")
    check.assertTrue(local.permits(env, "P17", "release_task"))
    check.assertEqual(relevo.release_task(key, **progress)["status"], "released")
    check.assertTrue(local.permits(env, "P17", "close_session"))
    local.finish()
    check.assertFalse(local.permits(env, "P17", "session_brief"))

    # Otra sesión retoma el documento. Si se corrige durante la lectura,
    # el primer fragmento caduca, pero la objeción ya leída sigue vigente.
    def resume(q, previous=None, *, now=611, **options):
        return read(q, previous, session=returning, now=now, **options)

    fragment = resume("P17", page["checkpoint"], balance=7450)
    check.assertEqual(fragment["status"], "available")
    first = json.loads(fragment["context"])
    check.assertTrue(first["more"])
    check.assertTrue(first["text"].startswith(current))
    cursor = fragment["checkpoint"]
    q, digest, count, offset = cursor.progress[0]
    for bad in ((q, digest, count + 1, offset), (q, digest, count, 10000)):
        with check.assertRaisesRegex(ValueError, "Posición de lectura"):
            resume("P17", replace(cursor, progress=(bad,)))
    latest = correct(2, "tercera-edicion")
    updated = resume("P17", cursor)
    check.assertEqual(updated["changed"], ["P17"])
    check.assertEqual(json.loads(updated["context"])["text"], latest + "\n" + source.passage)
    check.assertFalse(updated["partial"])
    check.assertEqual(resume("P17", updated["checkpoint"])["context"], "")
    source.refresh_from_db()
    check.assertEqual(source.citation, "https://sala.example.org/original")
    # Una revisión editorial en curso no valida la corrección ni restaura la URL retirada.
    review(source, "examining", 3)
    document = json.loads(resume("P17", updated["checkpoint"])["context"])
    check.assertEqual(document["status"], "Aclaración pendiente de revisión")
    check.assertEqual(document["text"], latest + "\n" + source.passage)
    check_public_response(key, event, events["P30"], partial(resume, now=624))
    check_replacement(key, events["P30"], review, partial(read, "P31"), returning,
                      (opened["body"], latest, str(source.pk), claim["body"]))


def check_replacement(key, event, review, read, returning, historical):
    """P31 cambia de requisito. El relevo de P30 conserva su avance anterior a la fusión."""
    from pruebas.replica_case import join
    from servidor.administracion.fuentes import complete_source, submit_source
    from servidor.agentes import canales, mercado, relevo
    from servidor.investigacion.asignacion_aportes import record_source
    from servidor.investigacion.grafo import merge

    author = uuid4().hex
    source = submit_source(project_id=key, event_id=event, contribution_id=uuid4(), author_key=author,
                           citation="https://sala.example.org/hoja-retirada", passage="Tarifa de la hoja nueva.")
    record_source(source)
    request = review(source, "unavailable", 0)
    link = "https://sala.example.org/hoja-vigente"
    complete_source(source=source, author_key=author, review_key=f"editorial-{request.pk}",
                    answers={"document": link})
    # La aclaración es visible, pero el relevo excluye la referencia
    # mientras la última revisión siga marcándola como indisponible.
    review(source, "examining", 1)
    nadia, _ = join(key, event, "Nadia")
    olga, _ = join(key, event, "Olga")
    note = canales.post(key, event, session=nadia, request_id=uuid4().hex,
                        kind="message", body="Tarifa revisada")
    claim = canales.post(key, event, session=nadia, request_id=uuid4().hex, kind="contribution",
                         message_sequence=note["sequence"], source_id=source.pk, body="Importe diario")
    objection = canales.post(key, event, session=olga, request_id=uuid4().hex, kind="objection",
                             target_sequence=claim["sequence"], target_version=claim["version"],
                             scope="metodo", body="¿Se incluye el día de llegada?")
    spot = dict(task_id="P30", task_version="t1", role="check", slot_id="slot_1")
    lease = mercado.reserve_task(key, session=nadia, **spot, now=1300)
    progress = dict(session=nadia, reservation_id=lease["reservation_id"], progress_id="hoja-nueva")
    step = "Contrastar la objeción abierta"
    relevo.save_progress(key, **progress, now=1301, source_ids=[str(source.pk)], pending=[],
                         finding="Tarifa localizada", doubt="Día de llegada", next_step=step)
    check.assertEqual(relevo.release_task(key, **progress, now=1302)["status"], "released")

    before = read(session=returning, now=1303)
    check.assertFalse(before["partial"])
    check.assertNotIn(link, before["context"])
    cached = apply_changes({}, before)
    for value in historical:
        check.assertIn(value, str(cached["P17"]))
    reason = "Sustituir la rama histórica"
    merge(key, duplicate="P17", target="P30", actor_id="equipo", reason=reason)
    after = read(before["checkpoint"], session=returning, now=1304)
    check.assertEqual((after["removed"], after["added"]), (["P17"], ["P30"]))
    check.assertCountEqual(after["changed"], ["P31", "P30"])
    check.assertFalse(after["partial"])
    notice, = after["invalidated"]
    check.assertEqual((notice["question_id"], notice["prerequisite"], notice["reason"]),
                      ("P31", "P30", reason))
    updated = apply_changes(cached, after)
    check.assertEqual(updated, apply_changes({}, read(session=returning, now=1304)))
    check.assertEqual(set(updated), {"P31", "P30"})
    check.assertIn(link, str(updated["P30"]))
    check.assertIn(objection["body"], str(updated["P30"]))
    for value in (*historical, source.citation):
        check.assertNotIn(value, str(updated))

    # El mismo punto de lectura no autoriza a consultar el nuevo requisito.
    restricted = replace(returning, session_id="solo-anteriores", questions=frozenset({"P31", "P17"}))
    limited = read(before["checkpoint"], session=restricted, now=1304)
    check.assertEqual((limited["removed"], limited["added"], limited["invalidated"]), (["P17"], [], []))
    remaining = apply_changes(cached, limited)
    check.assertEqual(set(remaining), {"P31"})
    check.assertEqual(remaining, apply_changes({}, read(session=restricted, now=1304)))
    for value in (link, objection["body"], reason, str(source.pk)):
        check.assertNotIn(value, str(limited))

    successor = mercado.reserve_task(key, session=olga, **spot, now=1305)
    extract = relevo.handoff(key, session=olga, reservation_id=successor["reservation_id"], now=1306)
    check.assertEqual((extract["progress_id"], extract["source_ids"], extract["next_step"]),
                      ("hoja-nueva", [str(source.pk)], step))
    with check.assertRaises(PermissionDenied):
        read(session=replace(returning, questions=frozenset({"P30"})), now=1306)
    for value in historical:
        check.assertNotIn(value, str(extract))


def check_reviewer_documents(key, event, reviewer, objections):
    """La réplica ve el hilo y las referencias solo al contrastar su propio cálculo."""
    from django.test.html import parse_html
    from pruebas.idioma_selector import elements
    from pruebas.replica_case import reviewer as recalculate, sample
    from servidor.agentes import mercado, memoria
    from servidor.integridad import replica

    lease = mercado.reserve_task(key, session=reviewer, task_id="replicar", task_version="t1",
                                 role="independent_reproducer", slot_id="slot_1", now=4)
    access = dict(session=reviewer, reservation_id=lease["reservation_id"], now=5)
    packet = sample(key, event, "61")
    inputs = replica.start(key, **access, sample=packet)
    with check.assertRaises(PermissionError):
        replica.contrast(key, **access, sample=packet)
    for task in ("replicar", "comprobar"):
        brief = memoria.session_brief(key, session=reviewer, task_id=task, task_version="t1",
                                     research_margin=6000, handoff_margin=1000, now=5)
        check.assertEqual((brief["restriction"], brief["context"]), ("independent_inputs_only", ""))
    replica.calculate(key, **access, answer=recalculate(inputs))
    comparison = replica.contrast(key, **access, sample=packet)
    check.assertEqual((comparison["declared"], comparison["four_hours"]), ("61", "60"))
    check.assertIsNone(comparison["verdict"])
    browser = client()

    def page(url):
        response = browser.get(url)
        check.assertEqual(response.status_code, 200)
        return parse_html(response.content.decode())

    for entry, (expected, source) in zip(comparison["channel"][-2:], objections, strict=True):
        check.assertEqual(entry, expected)
        number = entry["sequence"]
        check.assertEqual(entry["source_id"], str(source.pk))
        post, = elements(page(entry["tracking_url"]), id=f"publicacion-{number}")
        line, = elements(post, "div", **{"class": "source-line"})
        link, = elements(line, "a")
        document = page(dict(link.attributes)["href"])
        original, = elements(document, id="original")
        check.assertIn(source.passage, original)
        check.assertTrue(any(elements(original, "a", href=source.citation)))
        back, = elements(document, "a", **{"class": "source-back"})
        check.assertIn(entry["author"]["alias"], back)
        check.assertTrue(dict(back.attributes)["href"].endswith(f"#publicacion-{number}"))


def check_handoff_objections(admin):
    """Dos refutaciones del mismo aporte a ambos lados de la cesión de P30."""
    from pruebas.replica_case import join, project_sample
    from servidor.administracion.fuentes import submit_source
    from servidor.agentes import canales, mercado, memoria, relevo
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.objeciones import answer_objection, debate_summary
    from servidor.investigacion.red import reviews_by_post
    from servidor.investigacion.rondas import public_round

    project, events = project_sample(admin)
    key, event = project.pk, events["P30"]
    for task, role in (("comprobar", "check"), ("replicar", "independent_reproducer")):
        mercado.publish_task(key, event, actor_id="equipo", task_id=task, role=role, target_version="V4",
                             skill="costes", estimated_minutes=10, estimated_tokens=6000,
                             priority=1, reason="Verificar la oferta B")
    author, _ = join(key, event, "Atlas")
    first, origin = join(key, event, "Río", credit_name="Luna")
    second, successor = join(key, event, "Sol")
    reviewer, _ = join(key, event, "Faro")
    clause = submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                           citation="https://sala.example.org/oferta.pdf?v=4#clausula-2",
                           passage="Se factura el turno completo.")
    table = submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                          citation="https://sala.example.org/oferta.pdf?v=4#tabla-B",
                          passage="El turno de cuatro horas cuesta 240 EUR.")
    message = canales.post(key, event, session=author, kind="message", request_id="m",
                           body="¿Cuánto cuesta cada hora de uso?")
    claim = canales.post(key, event, session=author, kind="contribution", request_id="a",
                         message_sequence=message["sequence"], source_id=table.pk,
                         body="B cuesta 61 EUR/h para cualquier duración.")
    target = dict(kind="objection", request_id="refutar", target_sequence=claim["sequence"],
                  target_version=claim["version"])
    slot = dict(task_id="comprobar", task_version="t1", role="check", slot_id="slot_1")
    lease = mercado.reserve_task(key, session=first, **slot, now=0)
    method = canales.post(key, event, session=first, **target, scope="metodo", source_id=clause.pk,
                          body="Con dos horas de uso sigue aplicándose el mínimo de un turno.")
    progress = dict(session=first, reservation_id=lease["reservation_id"], progress_id="avance")
    relevo.save_progress(key, **progress, now=1, source_ids=[str(clause.pk)], pending=[str(table.pk)],
                         finding="Borrador privado", doubt="Duda privada", next_step="Comprobar la división")
    relevo.release_task(key, **progress, now=2)
    current = mercado.reserve_task(key, session=second, **slot, now=3)
    extract = relevo.handoff(key, session=second, reservation_id=current["reservation_id"], now=3)
    check.assertEqual((extract["source_ids"], extract["pending"]), ([str(clause.pk)], [str(table.pk)]))

    def read(previous=None, *, now=6):
        return memoria.session_brief(key, session=second, task_id="comprobar", task_version="t1",
                                     research_margin=6000, handoff_margin=1000, now=now, previous=previous)

    inherited = read(now=3)
    check.assertEqual(inherited["status"], "reserved")
    check.assertIn(method["body"], inherited["context"])
    calculation = canales.post(key, event, session=second, **target, scope="calculo", source_id=table.pk,
                               body="El cociente de 240 entre cuatro no es 61.")
    check_reviewer_documents(key, event, reviewer, [(method, clause), (calculation, table)])

    before = read(inherited["checkpoint"])
    cached = apply_changes(apply_changes({}, inherited), before)
    check.assertIn(calculation["body"], before["context"])
    with editing(key) as locked:
        citation = append(locked, event, kind="trial.review", actor_id=reviewer.agent_id,
                          reason="Cito la objeción sobre el mínimo facturable.",
                          data=dict(target=claim["sequence"], objection=method["sequence"]))
    cited = read(before["checkpoint"])
    check.assertEqual(cited["context"], "")
    check.assertEqual(canales.public_channel(key, event)[-2:], [method, calculation])

    def authorize(pid, eid, session, kind, number):
        return (pid, eid, session, kind, number) == (key, event, reviewer, "debate.answer", calculation["sequence"])

    answer = dict(session=reviewer, authorize=authorize, request_id="corregir", state="resuelta",
                  objection_sequence=calculation["sequence"], response="Se corrige la división.",
                  source_id=table.pk, evidence="Tabla B, tarifa de cuatro horas.",
                  justification="240 EUR / 4 h = 60 EUR/h.", effect="Para cuatro horas la estimación pasa a 60 EUR/h.")
    with check.assertRaises(PermissionDenied):
        answer_objection(key, event, **dict(answer, objection_sequence=method["sequence"]))
    resolved = answer_objection(key, event, **answer)
    connection.close()
    check.assertEqual(answer_objection(key, event, **answer), resolved)
    check.assertEqual(timeline(key).filter(kind="debate.answer").count(), 1)
    check.assertEqual(canales.public_channel(key, event, until=citation.sequence)[-2:], [method, calculation])
    channel = canales.public_channel(key, event)
    summary = debate_summary(public_round(key, event, with_milestones=True), channel)
    check.assertEqual([(item["scope"], item["sequence"]) for item in summary["pending"]],
                      [("metodo", method["sequence"])])
    reviews = reviews_by_post(key, event, channel, None)
    record, = canales.contribution_effects([dict(channel[-2], reviews=reviews[method["sequence"]])])
    check.assertTrue(record["awaiting_reply"])
    review, = record["reviews"]
    check.assertEqual((review["label"], review["objection_label"], review["target_label"]),
                      ("Faro", "Río", "Atlas"))
    check.assertEqual(record["simulations"], {"cited": [citation.sequence]})
    check.assertFalse(record["recognition"])
    check.assertNotIn(calculation["sequence"], reviews)

    resumed = read(cited["checkpoint"])
    check.assertEqual(resumed["changed"], ["P30"])
    check.assertEqual(read(resumed["checkpoint"])["context"], "")
    # La memoria solo conserva las objeciones abiertas. La respuesta formal y su
    # autoría se consultan en el seguimiento público de la objeción retirada.
    remaining = apply_changes(apply_changes(cached, cited), resumed)
    check.assertCountEqual(remaining["P30"], apply_changes({}, read())["P30"])
    active, = (item for item in remaining["P30"] if item["kind"] == "objection")
    check.assertEqual(active["sequence"], method["sequence"])
    rows = [r for r in cached["P30"] if r["kind"] == "objection"]
    check.assertEqual([row["scope"] for row in rows], ["metodo", "calculo"])
    for item, entry, link, number in ((rows[0], method, origin, None), (rows[1], calculation, successor, resolved)):
        check.assertEqual((item["target_sequence"], item["target_version"]), (claim["sequence"], claim["version"]))
        check.assertEqual(item["sequence"], entry["sequence"])
        check.assertEqual(item["state"], "pendiente")
        check.assertEqual(item["source_id"], entry["source_id"])
        tracked = canales.public_tracking(key, item["tracking_id"], until=resumed["checkpoint"].cut)
        check.assertEqual(tracked["author"], link["author"])
        own, = tracked["entries"]
        check.assertEqual(own["sequence"], item["sequence"])
        check.assertEqual(own["objection_status"]["sequence"], number)
        check.assertEqual(own["objection_status"]["state"], "resuelta" if number else "pendiente")
        check.assertEqual(own["objection_status"].get("actor"), reviewer.agent_id if number else None)
        check.assertIsNone(own["verdict"])
        for secret in (first.session_id, second.session_id, "Borrador privado", "Duda privada"):
            check.assertNotIn(secret, str(tracked) + str(remaining))


def brief_after_restart(request, folder):
    """Recuperar el punto recibido o reintentar desde el registro privado del kit."""
    from kit.nucleo.instalar import read_private_json, write_private_json
    from servidor.agentes import memoria
    from servidor.agentes.mercado import Session

    path = folder / "memoria.json"
    retry = request.get("retry", False)
    stored = read_private_json(path) if retry else request
    session = Session(request["agent_id"], request["session_id"], frozenset(request["skills"]),
                      minutes=60, tokens=request["tokens"])
    brief = memoria.session_brief(request["project_id"], session=session, task_id=request["task_id"],
                                  task_version=request["task_version"], research_margin=6000,
                                  handoff_margin=1000, now=request["now"],
                                  shared_tokens=12000 if retry else 7000,
                                  previous=memoria.Checkpoint.from_json(stored["checkpoint"]))
    if retry:
        write_private_json(path, memory_record(stored["rows"], brief))
    return json.dumps(dict(brief, checkpoint=brief["checkpoint"].to_json()), ensure_ascii=False)


def restart_reader(folder, request):
    connection.close()
    reader = subprocess.run(
        [sys.executable, "-B", "-W", "error", "-m", "pruebas.memoria_case", str(folder), "--resumen"],
        input=json.dumps(request, ensure_ascii=False), env={"PATH": os.defpath, "TMPDIR": str(folder)},
        capture_output=True, text=True, timeout=10)
    check.assertEqual(reader.returncode, 0, reader.stderr)
    return reader.stdout


def check_restart_dependency(admin, folder):
    """T012, T017, T028, T029 y T030. Una interrupción no oculta la nueva dependencia de P31."""
    from kit.nucleo.instalar import read_private_json, write_private_json
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate
    from servidor.agentes import memoria, mercado
    from servidor.agentes.mercado import Session
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import depend, snapshot

    project = activate(user=admin, question="¿Qué sala conviene para el taller?")
    key = project.pk
    events = {q["question_id"]: q["event_id"] for q in split_example(project).data["children"]}
    for q in ("P30", "P31"):
        debate(project, events[q], "Comparar horarios")
    mercado.publish_task(key, events["P31"], task_id="sala", actor_id="equipo", role="check", target_version="V1",
                         skill="costes", estimated_minutes=10, estimated_tokens=6000,
                         priority=1, reason="Elegir sala")
    profile = dict(agent_id="Vega", session_id="antes-del-reinicio", skills=["costes"], tokens=12000)
    vega = Session(profile["agent_id"], profile["session_id"], frozenset(profile["skills"]),
                   minutes=60, tokens=profile["tokens"])

    def source(q, citation, *, uid=None, passage="Datos ficticios de ensayo."):
        return submit_source(project_id=key, event_id=events[q], contribution_id=uid or uuid4(),
                             citation=citation, passage=passage)

    def read(previous=None, available=None):
        return memoria.session_brief(key, session=vega, task_id="sala", task_version="t1", research_margin=6000,
                                     handoff_margin=1000, previous=previous, shared_tokens=available, now=0)

    source("P31", "Acta inicial de la sala sur")
    before = read()
    check.assertEqual(before["changed"], ["P31"])
    check.assertEqual((before["since"], before["added"]), (None, []))
    check.assertIn("Acta inicial de la sala sur", before["context"])
    # La caché conserva A y B por sus índices anteriores aunque C se inserte delante.
    a, b, c = [dict(question_id="P31", version=1, text=value) for value in "ABC"]
    graph = snapshot(key)

    def section(records, progress=(), completed=()):
        known = {q: (digest, idx, offset) for q, digest, idx, offset in progress}
        context, changed, pending, next_progress, saved, retained = memoria._read(
            graph, {"P31": []}, {"P31": records}, known, 1000, dict(completed))
        check.assertEqual(pending, [])
        return dict(context=context, changed=changed, retained=retained, removed=[], clear_previous=False), next_progress, saved

    initial, progress, saved = section([a, b])
    inserted, progress, saved = section([c, a, b], progress, saved)
    check.assertEqual(inserted["retained"], {"P31": [0, 1]})
    check.assertEqual(json.loads(inserted["context"]), c)
    check.assertEqual(apply_changes(apply_changes({}, initial), inserted), {"P31": [a, b, c]})
    check.assertEqual(section([c, a, b], progress, saved)[0]["context"], "")
    stored = before["checkpoint"].to_json()
    check.assertEqual(memoria.Checkpoint.from_json(stored), before["checkpoint"])
    raw = json.loads(stored)
    for bad in (None, "{", "[]", '{"cut":1,' + stored[1:],
                json.dumps(dict(raw, cut=str(raw["cut"]))), json.dumps(dict(raw, extra=1)),
                json.dumps(dict(raw, progress=[["P31", raw["progress"][0][1], True, 0]])),
                json.dumps(dict(raw, completed=[["P31", [1]]])), json.dumps(dict(raw, cut=-1)),
                json.dumps(dict(raw, progress=raw["progress"] * 2))):
        with check.assertRaisesRegex(ValueError, "Punto de lectura"):
            memoria.Checkpoint.from_json(bad)

    for altered in (dict(owner="0" * 64), dict(cut=raw["cut"] + 1)):
        foreign = memoria.Checkpoint.from_json(json.dumps(raw | altered))
        with check.assertRaisesRegex(ValueError, "Punto de lectura"):
            read(foreign)

    # Las fuentes se leen por clave primaria. El acta debe ir antes del anexo.
    acta, anexo = sorted((uuid4(), uuid4()))
    source("P31", "Acta posterior de la sala sur", uid=acta)
    posterior = read(before["checkpoint"])
    allowance = len(posterior["context"].encode())
    source("P31", "Anexo largo de la sala sur", uid=anexo, passage="página áé 12. " * 100)
    path = folder / "memoria.json"
    write_private_json(path, memory_record({}, before))
    boundary = read(before["checkpoint"], 7000 + allowance)
    check.assertEqual((boundary["context"], boundary["pending"]), (posterior["context"], ["P31"]))
    check.assertIn("Acta posterior de la sala sur", boundary["context"])
    check.assertNotIn("Anexo largo", boundary["context"])
    interrupt_update(path, boundary)
    # Interrumpir también después de leer parte del texto multibyte.
    paused = read(before["checkpoint"], 7000 + allowance + 512)
    check.assertTrue(paused["context"].startswith(boundary["context"]))
    fragment = json.loads(paused["context"][len(boundary["context"]):])
    check.assertEqual((fragment["source_id"], fragment["offset"], fragment["more"]), (str(anexo), 0, True))
    check.assertIn("página áé", fragment["text"])
    offset, = [pos for q, _, _, pos in paused["checkpoint"].progress if q == "P31"]
    check.assertEqual(offset, len(fragment["text"]))
    interrupt_update(path, paused)
    source("P30", "Horario de la sala norte")
    depend(key, consumer="P31", prerequisite="P30", actor_id="equipo", reason="La elección usa el horario")
    cut = timeline(key).last().sequence
    check.assertGreater(cut, before["checkpoint"].cut)
    request = dict(profile, session_id="tras-el-reinicio", project_id=key, task_id="sala", task_version="t1",
                   now=0, checkpoint=stored)
    output = restart_reader(folder, request)
    delta = json.loads(output)

    # Sin recibir el punto por parámetro, el reinicio recupera el mismo corte desde disco.
    retry = dict(profile, session_id="desde-el-disco", tokens=7000, project_id=key,
                 task_id="sala", task_version="t1", now=0, retry=True)
    check.assertEqual(json.loads(restart_reader(folder, retry)), delta)
    check.assertEqual((delta["since"], delta["added"]), (before["checkpoint"].cut, ["P30"]))
    check.assertCountEqual(delta["changed"], ["P31", "P30"])
    check.assertEqual(delta["removed"], [])
    check.assertFalse(delta["clear_previous"])
    check.assertTrue(delta["partial"])
    check.assertCountEqual(delta["pending"], ["P31", "P30"])
    check.assertEqual(delta["context"], "")
    check.assertTrue(delta["retained"]["P31"])
    cached = apply_changes(apply_changes({}, before), delta)
    saved = read_private_json(path)
    check.assertEqual((saved["checkpoint"], saved["rows"]), (delta["checkpoint"], cached))
    resumed = memoria.Checkpoint.from_json(delta["checkpoint"])
    check.assertEqual(resumed.cut, cut)
    # Primera página con saldo para P31 y la cabecera de P30. La fuente
    # de P30 solo se lee en la página final. No se repite la entrada en alcance.
    all_rows = read()
    check.assertFalse(all_rows["partial"])
    check.assertCountEqual(all_rows["changed"], ["P30", "P31"])
    check.assertEqual(all_rows["added"], [])
    same = read(all_rows["checkpoint"])
    check.assertEqual((same["changed"], same["added"], same["context"]), ([], [], ""))
    fresh = apply_changes({}, all_rows)
    lines = all_rows["context"].splitlines(keepends=True)
    allowance = sum(len(line.encode()) for line in lines
                    if "Acta inicial" not in line and "Horario de la sala norte" not in line)
    page = read(resumed, 7000 + allowance)
    check.assertEqual(page["pending"], ["P30"])
    check.assertIn("Acta posterior de la sala sur", page["context"])
    check.assertNotIn("Horario de la sala norte", page["context"])
    rows = list(map(json.loads, page["context"].splitlines()))
    header, = [r for r in rows if r["kind"] == "question" and r["question_id"] == "P31"]
    check.assertEqual(header["dependencies"], ["P30"])
    cached = apply_changes(cached, page)
    last = read(memoria.Checkpoint.from_json(page["checkpoint"].to_json()))
    check.assertFalse(last["partial"])
    check.assertIn("Horario de la sala norte", last["context"])
    check.assertNotIn("Acta posterior", last["context"])
    for part in (page, last):
        check.assertEqual((part["since"], part["added"], part["changed"], part["retained"]), (cut, [], [], {}))
        check.assertNotIn("Acta inicial de la sala sur", part["context"])
    for secret in ("antes-del-reinicio", "tras-el-reinicio"):
        check.assertNotIn(secret, output)
    cached = apply_changes(cached, last)
    check.assertEqual(cached.keys(), fresh.keys())
    for q in fresh:
        check.assertCountEqual(cached[q], fresh[q])
    check.assertIn("Anexo largo de la sala sur", page["context"])
    # La nueva dependencia invalida el fragmento. Solo se retienen registros completos.
    continued = read(paused["checkpoint"])
    check.assertEqual((continued["since"], continued["added"]), (paused["checkpoint"].cut, ["P30"]))
    check.assertCountEqual(continued["changed"], ["P31", "P30"])
    check.assertFalse(continued["partial"])
    check.assertNotIn("Acta posterior", continued["context"])
    check.assertIn("Anexo largo de la sala sur", continued["context"])
    check.assertIn("Horario de la sala norte", continued["context"])
    complete = memory_record(apply_changes({}, before), paused)
    check.assertEqual(complete["fragment"], fragment)
    own = apply_changes(complete["rows"], continued)
    check.assertEqual(own.keys(), fresh.keys())
    for q in fresh:
        check.assertCountEqual(own[q], fresh[q])
    check.assertEqual(read(continued["checkpoint"])["context"], "")
    again = read(last["checkpoint"])
    check.assertEqual((again["context"], again["changed"], again["added"]), ("", [], []))
    check.assertEqual(timeline(key).last().sequence, cut)


def memory_record(rows, page):
    """En este ensayo solo el último registro de P31 puede quedar a medias."""
    saved = dict(checkpoint=page["checkpoint"].to_json())
    lines = page["context"].splitlines(keepends=True)
    if lines and json.loads(lines[-1]).get("more"):
        saved["fragment"] = json.loads(lines.pop())
        page = dict(page, context="".join(lines))
    return dict(saved, rows=apply_changes(rows, page))


def interrupt_update(path, paused):
    """Interrumpir la sustitución después de escribir y sincronizar el registro nuevo."""
    from kit.nucleo.instalar import read_private_json, write_private_json

    before = path.read_bytes()
    stored = read_private_json(path)
    pending = memory_record(stored["rows"], paused)
    check.assertNotEqual(stored["checkpoint"], pending["checkpoint"])
    check.assertNotEqual(stored["rows"], pending["rows"])

    def interrupt(source, target):
        check.assertEqual(Path(target), path)
        check.assertEqual(read_private_json(source), pending)
        raise InterruptedError("Antes de sustituir el resumen")

    with patch("kit.nucleo.instalar.os.replace", side_effect=interrupt), check.assertRaises(InterruptedError):
        write_private_json(path, pending)
    check.assertEqual(path.read_bytes(), before)


def check_simultaneous_pauses(admin, folder):
    """T017, T029 y T030. Dos pausas y una objeción comparten la marca de tiempo.

    El orden lo fija la secuencia. La objeción llega una sola vez a la memoria
    y la reanudación posterior no vuelve a entregarla ni a avisar de nuevo.
    """
    from kit.nucleo.instalar import read_private_json, write_private_json
    from pruebas.panel_case import pause
    from pruebas.replica_case import join
    from servidor.administracion.estado import intervention_history, pause_state, project_state
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate
    from servidor.agentes import canales, memoria, mercado
    from servidor.investigacion.acciones import timeline

    project = activate(user=admin, question="¿Qué turno conviene reservar?")
    key = project.pk
    events = {q["question_id"]: q["event_id"] for q in split_example(project).data["children"]}
    event = events["P31"]
    debate(project, event, "Comparar turnos")
    mercado.publish_task(key, event, task_id="turno", actor_id="equipo", role="check", target_version="V1",
                         skill="costes", estimated_minutes=10, estimated_tokens=6000,
                         priority=1, reason="Elegir turno")
    vega, _ = join(key, event, "Vega")
    iris, _ = join(key, event, "Iris")
    sheet = submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                          citation="Planilla ficticia de turnos", passage="Turno de mañana: 4 h.")

    def post(kind, body, **fields):
        return canales.post(key, event, session=iris, request_id=uuid4().hex, kind=kind, body=body, **fields)

    note = post("message", "Revisar la planilla")
    claim = post("contribution", "El turno de mañana dura 5 h", message_sequence=note["sequence"],
                 source_id=sheet.pk)

    def read(previous=None):
        return memoria.session_brief(key, session=vega, task_id="turno", task_version="t1", previous=previous,
                                     research_margin=6000, handoff_margin=1000, shared_tokens=12000, now=0)

    start = read()
    check.assertIn(claim["body"], start["context"])
    path = folder / "memoria.json"
    write_private_json(path, memory_record({}, start))
    baseline = timeline(key).last()
    first = baseline.sequence
    instant = baseline.occurred_at + timedelta(seconds=1)
    # Empatar los instantes antes de escribir, incluida la lectura en pausa.
    try:
        stamp = instant.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        connection.connection.create_function("strftime", -1, lambda fmt, when: stamp)
        pause(project, admin, "pause")
        pause(project, admin, "resume")
        objection = post("objection", "La planilla indica 4 h", target_sequence=claim["sequence"],
                         target_version=1, scope="calculo", source_id=sheet.pk)
        pause(project, admin, "pause")
        paused = read(start["checkpoint"])
        check.assertEqual(paused["status"], "paused")
        check.assertEqual(paused["context"].count(objection["body"]), 1)
        interrupt_update(path, paused)
        check.assertEqual(read(start["checkpoint"]), paused)
        pause(project, admin, "resume")
    finally:
        connection.close()
    later = timeline(key).filter(sequence__gt=first)
    check.assertEqual(set(later.values_list("occurred_at", flat=True)), {instant})
    rows = list(timeline(key).filter(sequence__gt=first, kind__in=("project.pause", "project.resume"))
                .order_by("sequence").values_list("sequence", "kind"))
    check.assertEqual([kind for _, kind in rows],
                      ["project.pause", "project.resume", "project.pause", "project.resume"])
    check.assertTrue(rows[1][0] < objection["sequence"] < rows[2][0])
    check.assertEqual(project_state(key), "active")
    check.assertEqual(pause_state(key), (False, rows[3][0]))
    check.assertEqual(project_state(key, until=rows[0][0]), "paused")
    check.assertEqual(project_state(key, until=objection["sequence"]), "active")
    check.assertEqual(project_state(key, until=rows[2][0]), "paused")

    history = [entry for entry in intervention_history(key, user=admin) if entry["change"].sequence > first]
    check.assertEqual([entry["change"].sequence for entry in history], [s for s, _ in rows])
    for pause_entry, resume_entry in (history[0:2], history[2:4]):
        check.assertEqual(pause_entry["resumed_by"], resume_entry["change"].sequence)
        check.assertEqual(resume_entry["reverses"]["sequence"], pause_entry["change"].sequence)
        check.assertEqual(resume_entry["reverses"]["duration"], "< 1 s")

    # La objeción ya tratada no se repite ni tras la reanudación ni tras otro reinicio.
    resumed = read(memoria.Checkpoint.from_json(paused["checkpoint"].to_json()))
    check.assertNotEqual(resumed["status"], "paused")
    check.assertEqual((resumed["context"], resumed["changed"], resumed["invalidated"]), ("", [], []))
    check.assertEqual(read(resumed["checkpoint"])["context"], "")
    cached = apply_changes(apply_changes(apply_changes({}, start), paused), resumed)
    fresh = apply_changes({}, read())
    check.assertCountEqual(cached["P31"], fresh["P31"])
    sequences = [row["sequence"] for row in cached["P31"] if row["kind"] == "objection"]
    check.assertEqual(sequences, [objection["sequence"]])

    # R32. El proceso nuevo solo recibe la ubicación del registro, nunca el punto perdido.
    request = dict(agent_id=vega.agent_id, session_id="tras-la-pausa", skills=["costes"], tokens=12000,
                   project_id=key, task_id="turno", task_version="t1", now=0, retry=True)
    events = list(timeline(key).values())
    retry = json.loads(restart_reader(folder, request))
    check.assertEqual(retry["since"], start["checkpoint"].cut)
    check.assertGreater(memoria.Checkpoint.from_json(retry["checkpoint"]).cut, paused["checkpoint"].cut)
    check.assertEqual(retry["context"], paused["context"])
    saved = read_private_json(path)
    check.assertEqual(saved["checkpoint"], retry["checkpoint"])
    check.assertEqual(saved["rows"].keys(), fresh.keys())
    for question in fresh:
        check.assertCountEqual(saved["rows"][question], fresh[question])
    check.assertEqual([r["sequence"] for r in saved["rows"]["P31"] if r["kind"] == "objection"], sequences)
    before = path.read_bytes()
    again = json.loads(restart_reader(folder, request))
    check.assertEqual((again["context"], again["checkpoint"]), ("", saved["checkpoint"]))
    check.assertEqual(path.read_bytes(), before)
    check.assertEqual(list(timeline(key).values()), events)


def check_expired_reservation(admin):
    """T017, T029 y T030. Una reserva vencida conserva su último avance.

    El aviso que Lince recibió mientras la plaza era suya no la vuelve a reservar:
    ni durante la pausa ni después, cuando Garza ya la ocupa. Los intentos
    rechazados no escriben en el historial ni sustituyen el avance guardado.
    """
    from django.db import transaction
    from pruebas.panel_case import pause
    from pruebas.replica_case import join, project_sample
    from servidor.administracion.estado import intervention_history, project_state
    from servidor.administracion.fuentes import submit_source
    from servidor.agentes import memoria, mercado, relevo
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion.acciones import timeline

    project, events = project_sample(admin)
    key, event = project.pk, events["P30"]
    mercado.publish_task(key, event, actor_id="equipo", task_id="vencer", role="check", target_version="V4",
                         skill="costes", estimated_minutes=10, estimated_tokens=6000,
                         priority=1, reason="Comprobar el turno mínimo")
    first, _ = join(key, event, "Lince")
    second, _ = join(key, event, "Garza")
    clause = submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                           citation="https://sala.example.org/turnos.pdf#minimo",
                           passage="El turno mínimo es de cuatro horas.")
    table = submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                          citation="https://sala.example.org/turnos.pdf#recargo",
                          passage="El recargo nocturno es del 10 %.")
    slot = dict(task_id="vencer", task_version="t1", role="check", slot_id="slot_1")

    def read(session, previous=None, *, now):
        return memoria.session_brief(key, session=session, task_id="vencer", task_version="t1",
                                     research_margin=6000, handoff_margin=1000, previous=previous, now=now)

    lease = mercado.reserve_task(key, session=first, **slot, now=0)
    notice = read(first, now=1)
    check.assertEqual(notice["status"], "reserved")
    check.assertIn(clause.passage, notice["context"])
    progress = dict(session=first, reservation_id=lease["reservation_id"], progress_id="ultimo")
    relevo.save_progress(key, **progress, now=2, source_ids=[str(clause.pk)], pending=[str(table.pk)],
                         finding="Turno mínimo localizado", doubt="Falta el recargo", next_step="Revisar el anexo")
    check.assertEqual(read(second, now=599)["status"], "occupied")

    rid = lease["reservation_id"]
    check.assertEqual(lease["expires_at"], 600)
    rows = timeline(key)

    def denied(code, operation, **options):
        before = list(rows.values())
        with check.assertRaises(Rejected) as caught:
            operation(key, **options)
        check.assertEqual(caught.exception.error["code"], code)
        check.assertEqual(list(rows.values()), before)

    # Liberar durante la pausa es posible solo si la reserva sigue vigente.
    pause(project, admin, "pause")
    release = dict(session=first, reservation_id=rid, reason="Fin del turno")
    with transaction.atomic():
        check.assertTrue(mercado.release_task(key, **release, now=599)["released"])
        check.assertEqual(rows.get(kind="market.release").data["reservation_id"], rid)
        transaction.set_rollback(True)
    check.assertEqual(read(first, notice["checkpoint"], now=600)["status"], "paused")
    denied("reservation_expired", mercado.release_task, **release, now=600)
    denied("task_no_longer_open", mercado.reserve_task, session=first, **slot, now=600,
           previous_reservation_id=rid)
    pause(project, admin, "resume")
    connection.close()
    check.assertEqual(project_state(key), "active")
    paused, resumed = intervention_history(key, user=admin)[-2:]
    check.assertEqual(resumed["reverses"]["sequence"], paused["change"].sequence)

    # Vencida la reserva, el aviso guardado ya no acredita la plaza.
    before = list(rows.values())
    expired = read(first, notice["checkpoint"], now=600)
    check.assertEqual((expired["status"], expired["context"]), ("available", ""))
    denied("reservation_expired", mercado.renew_reservation, session=first, reservation_id=rid,
           presence="working", progress="Sigo aquí", now=600)
    denied("reservation_changed", mercado.reserve_task, session=first, **slot, now=600)
    check.assertEqual(mercado.occupancy(key, until=rows.last().sequence, now=600),
                      ({"participants": 0, "founders": 0}, []))
    # O05 usa el último intento para distinguir una elección nueva de un reenvío.
    with transaction.atomic():
        choice = mercado.select_task(key, session=first, task_id="vencer", now=600)
        check.assertEqual(choice["previous_reservation_id"], rid)
        fresh = mercado.reserve_task(key, session=first, **slot, previous_reservation_id=rid, now=600)
        check.assertNotEqual(fresh["reservation_id"], rid)
        check.assertEqual(rows.filter(kind="market.reserve").count(), 2)
        transaction.set_rollback(True)
    check.assertEqual(list(rows.values()), before)
    current = mercado.reserve_task(key, session=second, **slot, now=600)
    check.assertNotEqual(current["reservation_id"], lease["reservation_id"])
    check.assertEqual(read(second, now=601)["status"], "reserved")

    # Ni la reserva antigua ni una nueva solicitud de Lince desplazan a Garza.
    for claim in (dict(previous_reservation_id=lease["reservation_id"]), {}):
        denied("slot_taken", mercado.reserve_task, session=first, **slot, now=601, **claim)
    stale = read(first, notice["checkpoint"], now=601)
    check.assertEqual(stale["status"], "occupied")
    check.assertEqual(stale["context"], "")
    # Un avance tardío con la reserva vencida no sustituye al último válido.
    for actor, code in ((first, "reservation_expired"),
                        (replace(first, session_id="aviso-antiguo"), "not_reservation_holder")):
        denied(code, relevo.save_progress, **dict(progress, session=actor), now=601, source_ids=[], pending=[],
               finding="Avance tardío", doubt="Ninguna", next_step="Cerrar sin revisar")

    # Garza hereda el último avance guardado antes del vencimiento.
    extract = relevo.handoff(key, session=second, reservation_id=current["reservation_id"], now=602)
    check.assertEqual((extract["source_ids"], extract["pending"]), ([str(clause.pk)], [str(table.pk)]))
    check.assertEqual((extract["progress_id"], extract["next_step"]), ("ultimo", "Revisar el anexo"))
    check.assertEqual(rows.get(kind="handoff.progress").data["input"]["finding"], "Turno mínimo localizado")
    check.assertEqual(read(second, now=602)["status"], "reserved")
    check.assertEqual(read(first, now=602)["status"], "occupied")


def exercise(folder):
    from servidor.administracion.fuentes import preview_follow_up, record_follow_up, submit_source
    from servidor.administracion.proyectos import activate
    from servidor.agentes import memoria
    from servidor.agentes.canales import join_channel, post
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.mercado import Session, publish_task, release_task, reserve_task
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import depend, merge
    from servidor.investigacion.rondas import propose, reveal

    manager, admin = administrator()
    project = activate(user=admin, question="¿Cuánto cuesta la sala?")
    key = project.pk
    events = {q["question_id"]: q["event_id"] for q in split_example(project).data["children"]}
    for question in ("P23", "P30", "P31"):
        debate(project, events[question], "Revisar antecedentes")
    for consumer, requisite in (("P31", "P23"), ("P23", "P17")):
        depend(key, consumer=consumer, prerequisite=requisite, actor_id="equipo", reason="Tarifa")
    a = Session("Vega", "sesión-privada", frozenset({"costes"}), minutes=60, tokens=12000)
    b = replace(a, agent_id="Iris", session_id="otra")

    def publish(question, name, **options):
        common = dict(task_id=name, actor_id="equipo", role="check", target_version="V4",
                      skill="costes", estimated_minutes=10, estimated_tokens=6000,
                      priority=1, reason="Evitar anticipar el debate y R18")
        return publish_task(key, events[question], **(common | options))

    publish("P31", "comparar")
    publish("P17", "tarifa")
    publish("P30", "descuento")
    publish("P31", "replicar", role="independent_reproducer")

    def read(previous=None, **options):
        params = dict(session=a, task_id="comparar", task_version="t1", research_margin=6000,
                      handoff_margin=1000, previous=previous, now=0)
        return memoria.session_brief(key, **(params | options))

    def source(question, citation, passage=""):
        return submit_source(project_id=key, event_id=events[question], contribution_id=uuid4(),
                             citation=citation, passage=passage)

    def review(source, status, revision):
        scope = dict(user=admin, session_key=manager.session.session_key, source=source)
        draft = preview_follow_up(**scope, status=status, expected_revision=revision,
                                  message="Nota de gestión que no debe formar parte del contexto")
        return record_follow_up(**scope, ticket=draft["ticket"], private_reason="Motivo de ensayo")

    hidden = source("P17", "Tarifa reservada", "Cláusula número 7")
    unrelated = source("P30", "Otra rama")
    proposal = dict(general_objective="Antecedente secreto", specific_objectives=["Medir"],
                    assumptions=[], sources=["Fuente de una propuesta"])
    propose(key, events["P17"], actor_id="Vega", proposal=proposal)
    initial = read()
    check.assertEqual(initial["status"], "blocked")
    check.assertEqual(initial["reading_budget"], 5000)
    check.assertCountEqual(initial["changed"], ["P31", "P23", "P17"])
    for value in ("Tarifa reservada", "Antecedente secreto", "Otra rama", str(hidden.pk),
                  "sesión-privada", "R18"):
        check.assertNotIn(value, str(initial))
    check.assertFalse(initial["partial"])
    current = initial["checkpoint"]
    review(unrelated, "unavailable", 0)
    check.assertEqual(read(current)["context"], "")
    propose(key, events["P17"], actor_id="Iris", proposal=proposal)
    check.assertEqual(read(current)["changed"], [])
    reveal(key, events["P17"], actor_id="equipo", reason="Abrir el debate")

    def enter(actor, question="P17"):
        profile = dict(agent_id=actor.agent_id, alias="Mismo alias", kit_version="0.4.0",
                       technology=dict(model="A", model_version=None, environment_version="1",
                                       instructions_version="1", source="agent"))
        return join_channel(key, events[question], session=actor, profile=profile)

    receipt = enter(a)
    enter(b)

    def send(actor, kind, body, question="P17", **fields):
        return post(key, events[question], session=actor, request_id=uuid4().hex,
                    kind=kind, body=body, **fields)

    note = send(a, "message", "Una conversación no es una conclusión.")
    with check.assertRaises(ValueError):
        send(a, "contribution", "Sin documento", message_sequence=note["sequence"])
    with check.assertRaises(ValueError):
        send(a, "message", "Una conversación no aporta una fuente", source_id=hidden.pk)
    evidence = send(a, "contribution", "El turno cuesta 12", message_sequence=note["sequence"],
                    source_id=hidden.pk)
    objection = send(b, "objection", "R18 pide revisar las horas", target_sequence=evidence["sequence"],
                     target_version=receipt["version"])
    check.assertEqual(objection["target_sequence"], evidence["sequence"])
    resumed = read(current, session=replace(a, session_id="otra-sesión-autorizada"))
    check.assertCountEqual(resumed["changed"], ["P31", "P23", "P17"])
    check.assertIn("R18 pide revisar las horas", resumed["context"])
    check.assertIn("Cláusula número 7", resumed["context"])
    check.assertNotIn("Una conversación", resumed["context"])
    check.assertNotIn("Nota de gestión", resumed["context"])
    check.assertNotIn("sesión-privada", str(resumed))
    rows = list(map(json.loads, resumed["context"].splitlines()))
    dispute, = [r for r in rows if r["kind"] == "objection"]
    check.assertEqual(dispute["target_sequence"], evidence["sequence"])
    check.assertEqual(dispute["target_version"], receipt["version"])
    check.assertEqual(read(resumed["checkpoint"])["context"], "")
    check.assertEqual(apply_changes({}, read(session=b)), apply_changes(apply_changes({}, initial), resumed))
    with check.assertRaises(ValueError):
        read(resumed["checkpoint"], session=b)
    with check.assertRaises(ValueError):
        read(resumed["checkpoint"], task_id="tarifa")
    for bad in (replace(a, questions=frozenset({"P30"})), replace(a, skills=frozenset()),
                replace(a, minutes=0), {"agent_id": a.agent_id}):
        with check.assertRaises(PermissionDenied):
            read(session=bad)
    for change in (dict(research_margin=-1), dict(handoff_margin=False), dict(shared_tokens=1.5)):
        with check.assertRaises(ValueError):
            read(**change)
    limited = read(session=replace(a, questions=frozenset({"P31", "P23"})))
    for value in ("P17", "R18", str(hidden.pk), "Cláusula"):
        check.assertNotIn(value, str(limited))
    independent = read(task_id="replicar")
    check.assertEqual(independent["restriction"], "independent_inputs_only")
    check.assertEqual(independent["context"], "")
    for value in ("R18", "El turno cuesta", "Tarifa reservada", str(hidden.pk), "seguimiento"):
        check.assertNotIn(value, str(independent))

    # Una revisión editorial fuera de ResearchEvent invalida las síntesis que la usan.
    old = resumed["checkpoint"]
    review(hidden, "unavailable", 0)
    stale = read(old)
    check.assertEqual(stale["checkpoint"].cut, old.cut)
    check.assertCountEqual(stale["changed"], ["P17", "P23", "P31"])
    check.assertIn("source_unavailable", stale["context"])
    for value in ("Cláusula", "Tarifa reservada", str(hidden.pk), "El turno cuesta", "R18",
                  receipt["tracking_url"], "Nota de gestión"):
        check.assertNotIn(value, str(stale))
        check.assertNotIn(value, str(read()))
    check.assertIn("Tarifa reservada", resumed["context"])
    check.assertFalse(read(stale["checkpoint"])["changed"])

    # La fuente cambia mientras se redacta. Evitar entregar un resumen ya obsoleto.
    original = memoria._read

    def concurrent(*args):
        content = original(*args)
        review(hidden, "referred", 1)
        return content

    with patch.object(memoria, "_read", side_effect=concurrent), check.assertRaises(Rejected) as caught:
        read(stale["checkpoint"])
    check.assertEqual(caught.exception.error["code"], "context_changed")
    check.assertIn("Cláusula", read(stale["checkpoint"])["context"])

    # El cursor conserva caracteres UTF-8, incluso si una cita requiere varias páginas.
    long = source("P17", "Anexo", "Párrafo 1\u2028Párrafo 2\u2029Fin\u0085" + "página áé 12. " * 85)
    start = read(shared_tokens=7000)
    check.assertEqual(start["estimated_tokens"], 0)
    check.assertEqual(start["context"], "")
    check.assertTrue(start["partial"])
    check.assertEqual(start["reason"], "reading_limit")
    checkpoint = start["checkpoint"]
    pieces = []
    partial = None
    for _ in range(40):
        page = read(checkpoint, shared_tokens=7400)
        check.assertEqual(page["reading_budget"], 400)
        check.assertLessEqual(page["estimated_tokens"], 400)
        check.assertEqual(page["estimated_tokens"], len(page["context"].encode()))
        check.assertEqual(page["review"], "open")
        for row in map(json.loads, page["context"].splitlines()):
            if row.get("source_id") == str(long.pk):
                check.assertEqual(row.get("offset", 0), sum(map(len, pieces)))
                pieces.append(row["text"])
                if row.get("more") and partial is None:
                    partial = page
        checkpoint = page["checkpoint"]
        if not page["partial"]:
            break
    check.assertGreater(len(pieces), 1)
    check.assertEqual("".join(pieces), long.citation + "\n" + long.passage)
    check.assertFalse(page["pending"])
    check.assertFalse(read(checkpoint)["context"])

    # Una retirada intermedia obliga a descartar los fragmentos antiguos.
    check.assertIsNotNone(partial)
    check.assertTrue(any(q == "P17" and offset > 0 for q, _, _, offset in partial["checkpoint"].progress))
    check.assertTrue(partial["partial"])
    cursor = partial["checkpoint"]
    with check.assertRaisesRegex(ValueError, "Punto de lectura"):
        read(replace(cursor, cut=cursor.cut + 1))
    invalid = tuple((q, digest, i, -1 if q == "P17" else j) for q, digest, i, j in cursor.progress)
    with check.assertRaisesRegex(ValueError, "Posición de lectura"):
        read(replace(cursor, progress=invalid))
    review(long, "unavailable", 0)
    replaced = read(partial["checkpoint"])
    check.assertCountEqual(replaced["changed"], ["P17", "P23", "P31"])
    check.assertNotIn(str(long.pk), replaced["context"])
    check.assertNotIn("página áé", replaced["context"])

    # Una referencia explícita trae la prueba y no las demás fuentes de esa rama.
    cross = source("P30", "Tarifa de otra sede")
    source("P30", "Material sin relación")
    send(a, "contribution", "Coste comparable", message_sequence=note["sequence"], source_id=cross.pk)
    linked = read(replaced["checkpoint"])
    check.assertIn("Tarifa de otra sede", linked["context"])
    check.assertNotIn("Material sin relación", linked["context"])
    narrower = read(session=replace(a, questions=frozenset({"P17", "P23", "P31"})))
    for value in ("Tarifa de otra sede", "Coste comparable", str(cross.pk)):
        check.assertNotIn(value, str(narrower))
    review(cross, "unavailable", 0)
    withdrawn = read(linked["checkpoint"])
    check.assertCountEqual(withdrawn["changed"], ["P17", "P23", "P31"])
    check.assertNotIn("Coste comparable", withdrawn["context"])

    # La consulta no adquiere compromisos. Otra sesión puede ocupar la plaza.
    check.assertEqual(read(task_id="tarifa")["status"], "available")
    for shared in (0, 5999):
        short = read(task_id="tarifa", shared_tokens=shared)
        check.assertEqual(short["status"], "insufficient_resources")
        check.assertEqual(short["reading_budget"], 0)
    check.assertEqual(read(task_id="tarifa", shared_tokens=6000)["status"], "available")
    short = read(task_id="tarifa", session=replace(a, tokens=5999), shared_tokens=12000)
    check.assertEqual(short["status"], "insufficient_resources")
    reserve_task(key, task_id="tarifa", task_version="t1", role="check",
                 slot_id="slot_1", session=b, now=0)
    check.assertEqual(read(task_id="tarifa", session=b)["status"], "reserved")
    check.assertEqual(read(task_id="tarifa")["status"], "occupied")
    check.assertEqual(read(task_id="tarifa", now=600)["status"], "available")
    # El canal se lee al corte del grafo. Una novedad posterior debe llegar
    # en la lectura siguiente aunque la sección ya se hubiera completado.
    before = read(task_id="tarifa", now=600)

    def object_while_reading(*args):
        content = original(*args)
        send(b, "objection", "Falta verificar la unidad", target_sequence=evidence["sequence"],
             target_version=receipt["version"])
        return content

    with patch.object(memoria, "_read", side_effect=object_while_reading):
        during = read(before["checkpoint"], task_id="tarifa", now=600)
    check.assertEqual(during["context"], "")
    check.assertEqual(during["checkpoint"], before["checkpoint"])
    after = read(during["checkpoint"], task_id="tarifa", now=600)
    check.assertIn("Falta verificar la unidad", after["context"])
    check.assertEqual(read(after["checkpoint"], task_id="tarifa", now=600)["context"], "")
    publish("P31", "comparar", role="independent_reproducer", previous_version="t1")
    with check.assertRaises(Rejected) as changed:
        read(cursor)
    check.assertEqual(changed.exception.error["code"], "task_version_changed")
    check.assertTrue(changed.exception.error["recheck_required"])
    last = timeline(key).count()
    for previous in (checkpoint, cursor):
        updated = read(previous, task_version="t2")
        check.assertTrue(updated["clear_previous"])
        check.assertEqual(updated["added"], [])
        check.assertEqual(updated["restriction"], "independent_inputs_only")
        check.assertEqual(updated["context"], "")
        check.assertEqual(updated["checkpoint"].progress, ())
    check.assertEqual(timeline(key).count(), last)

    # Otra tarea, sesión o rama no debe entregar el debate de una réplica vigente.
    publish("P17", "replicar_tarifa", role="independent_reproducer")
    publish("P17", "dos_plazas", slots=2)
    publish("P17", "sin_clasificar", role="otra")
    publish("P31", "resumir")
    tariff = source("P17", "Nueva tarifa reservada")
    evidence = send(b, "contribution", "Resultado protegido", source_id=tariff.pk,
                    message_sequence=send(b, "message", "Comprobar")["sequence"])
    send(a, "objection", "Objeción protegida", target_sequence=evidence["sequence"], target_version=1)
    enter(b, "P30")
    source("P30", "Descuento accesible")
    send(b, "contribution", "Cita de la tarifa", question="P30", source_id=tariff.pk,
         message_sequence=send(b, "message", "Oferta", question="P30")["sequence"])
    synthesis = source("P23", "Síntesis de la tarifa")
    source("P31", "Conclusión sobre la tarifa")
    send(b, "contribution", "Resultado derivado", question="P30", source_id=synthesis.pk,
         message_sequence=send(b, "message", "Detalle", question="P30")["sequence"])
    for task_id in ("dos_plazas", "sin_clasificar"):
        protected = read(task_id=task_id, now=600)
        check.assertEqual(protected["restriction"], "independent_inputs_only")
        check.assertEqual(protected["context"], "")
    ordinary = read(task_id="resumir", now=600)
    check.assertIn("Objeción protegida", ordinary["context"])
    unrelated = read(task_id="descuento", now=600)
    check.assertIn("Cita de la tarifa", unrelated["context"])
    offer = dict(session=a, task_id="replicar_tarifa", task_version="t1",
                 role="independent_reproducer", slot_id="slot_1")

    def take_while_reading(*args):
        content = original(*args)
        reserve_task(key, **offer, now=600)
        return content

    with patch.object(memoria, "_read", side_effect=take_while_reading), check.assertRaises(Rejected) as caught:
        read(task_id="tarifa", now=600)
    check.assertEqual(caught.exception.error["code"], "context_changed")
    first = reserve_task(key, **offer, now=600)
    for scope in ({"P31"}, {"P31", "P23"}):
        other_session = replace(a, session_id="otra-sesion", questions=frozenset(scope))
        check.assertEqual(read(task_id="resumir", now=1199, session=other_session)["context"], "")
    for actor in (a, replace(a, session_id="otro-acceso")):
        for task_id in ("tarifa", "resumir"):
            masked = read(task_id=task_id, now=1199, session=actor)
            check.assertEqual(masked["context"], "")
            check.assertEqual(masked["restriction"], "independent_inputs_only")
            check.assertEqual((masked["checkpoint"].progress, masked["checkpoint"].completed), ((), ()))
            check.assertEqual((masked["invalidated"], masked["estimated_tokens"]), ([], 0))
    discard = read(ordinary["checkpoint"], task_id="resumir", now=1199)
    check.assertTrue(discard["clear_previous"])
    check.assertCountEqual(discard["removed"], ["P31", "P23", "P17"])
    check.assertEqual(discard["checkpoint"].completed, ())
    check.assertEqual(apply_changes(apply_changes({}, ordinary), discard), {})
    check.assertIn("Objeción protegida", read(task_id="tarifa", now=1199, session=b)["context"])
    side = read(unrelated["checkpoint"], task_id="descuento", now=1199)
    # En P30 solo se retiran citas. No cobrar otra vez la lectura del descuento.
    check.assertEqual(side["context"], "")
    remaining = apply_changes(apply_changes({}, unrelated), side)
    fresh = read(task_id="descuento", now=1199)
    check.assertIn("Descuento accesible", fresh["context"])
    check.assertEqual(remaining, apply_changes({}, fresh))
    for secret in ("Cita de la tarifa", "Nueva tarifa reservada", str(tariff.pk),
                   "Resultado derivado", "Síntesis de la tarifa", str(synthesis.pk)):
        check.assertNotIn(secret, side["context"])
        check.assertNotIn(secret, str(remaining))
    restored = read(discard["checkpoint"], task_id="resumir", now=1200,
                    session=replace(a, session_id="otro-acceso"))
    check.assertEqual(restored["context"].count("Objeción protegida"), 1)
    repeat = read(restored["checkpoint"], task_id="resumir", now=1200)
    check.assertEqual((repeat["context"], repeat["changed"], repeat["estimated_tokens"]), ("", [], 0))
    check.assertEqual(repeat["checkpoint"], restored["checkpoint"])
    check.assertIn("Cita de la tarifa", read(side["checkpoint"], task_id="descuento", now=1200)["context"])

    # Cesar la reserva o sustituir la versión deja de restringir el otro encargo.
    lease = reserve_task(key, **offer, now=1200, previous_reservation_id=first["reservation_id"])
    check.assertEqual(read(task_id="tarifa", now=1200)["context"], "")
    release_task(key, session=a, reservation_id=lease["reservation_id"], reason="Relevo", now=1201)
    check.assertIn("Objeción protegida", read(task_id="tarifa", now=1201)["context"])
    reserve_task(key, **offer, now=1202, previous_reservation_id=lease["reservation_id"])
    publish("P17", "replicar_tarifa", previous_version="t1", target_version="V5")
    check.assertIn("Objeción protegida", read(task_id="tarifa", now=1202)["context"])

    def publish_while_reading(*args):
        content = original(*args)
        publish("P31", "resumir", previous_version="t1", role="independent_reproducer")
        return content

    with patch.object(memoria, "_read", side_effect=publish_while_reading), check.assertRaises(Rejected) as caught:
        read(task_id="resumir", now=1202)
    check.assertEqual(caught.exception.error["code"], "context_changed")

    def merge_while_reading(*args):
        content = original(*args)
        merge(key, duplicate="P17", target="P30", actor_id="equipo", reason="Tarifas comunes")
        return content

    with patch.object(memoria, "_read", side_effect=merge_while_reading), check.assertRaises(Rejected) as caught:
        read(task_id="tarifa", now=1203)
    check.assertEqual(caught.exception.error["code"], "context_changed")
    with check.assertRaises(Rejected) as closed:
        read(task_id="tarifa", now=1203)
    check.assertEqual(closed.exception.error["code"], "task_no_longer_open")
    check_return(admin, review)
    check_handoff_objections(admin)
    check_restart_dependency(admin, folder)
    check_simultaneous_pauses(admin, folder)
    check_expired_reservation(admin)
    connection.close()
    print("3 preguntas relevantes · 1 objeción · lectura parcial y relevo · 1 reinicio con dependencia nueva")


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    if sys.argv[2:] == ["--resumen"]:
        reconnect(directory, read_only=True)
        try:
            print(brief_after_restart(json.load(sys.stdin), directory))
        finally:
            connection.close()
    else:
        setup(directory)
        exercise(directory)
