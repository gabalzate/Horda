"""La Horda · I29 e I30. Cita de P30 y recuperación de la tabla tras un corte."""
from base64 import b64encode
from dataclasses import replace
from functools import partial
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import connection

from kit import ensayo
from kit.nucleo import instalar
from kit.nucleo.envios import Outbox, OutcomeUnavailable
from kit.nucleo.paquetes import digest, encode
from pruebas import intercambio
from pruebas.paquete_case import handoff_tariff
from pruebas.participacion_case import Participant
from pruebas.portal_case import administrator, check, client, reconnect, setup
from pruebas.replica_case import project_sample
from servidor.integridad.recepcion import Pending


def tariff_leaf(admin):
    from servidor.agentes import mercado
    from servidor.investigacion import estructura
    from servidor.investigacion.acciones import timeline

    project, events = project_sample(admin)
    key, event = project.pk, events["P30"]
    opening = timeline(key, event_id=event).get(kind="round.reveal")
    decision = estructura.decide(
        key, event, actor_id="equipo", selected=opening.data["sequences"][0], scope="Oferta B de ensayo",
        closure_criteria=["Citar el importe y las horas de la misma fila."], dissent=[],
        assessment=dict(bounded=True, independent_check=True, little_gain=True),
        reason="Basta un cociente que otro participante puede comprobar.")
    check.assertEqual(list(mercado.trial_leaves(key, until=decision.sequence)), ["P30"])
    tasks = mercado.publish_trial_tasks(key, user=admin, cut=decision.sequence,
                                        work={event: mercado.LeafWork("cost", 10, 5000)})
    return key, events, tasks["P30"].data


def check_damaged_copies(preview, **options):
    """Cambiar solo la copia en tránsito. Incluso con el mismo tamaño se exige la huella original."""
    from servidor.agentes.relevo import review_tariff_delivery

    (uid, original), = preview.files
    altered = original.replace(b"B,240,", b"B,244,")
    check.assertEqual(len(altered), len(original))
    check.assertNotEqual(digest(altered), digest(original))
    packet = json.loads(preview.release(confirmed_sha256=options["confirmed_sha256"]))
    altered_files = {uid: b64encode(altered).decode("ascii")}
    inspections = []
    for instant, files, availability, integrity, action, observed in (
            ("2030-06-05T18:50:00Z", {}, "missing", "unchecked", "recover_file", (None, None)),
            ("2030-06-05T18:55:00Z", altered_files, "available", "mismatch", "clarify_mismatch",
             (len(altered), digest(altered)))):
        raw = encode(dict(packet, files=files))
        review = review_tariff_delivery(raw, **options, as_of=instant)
        check.assertEqual(review["receipt_id"], options["receipt_id"])
        receipt = review["receipt"]
        check.assertEqual((receipt.manifest, receipt.manifest_sha256), (preview.manifest, preview.sha256))
        check.assertEqual(receipt.packet_sha256, digest(raw))
        check.assertEqual(receipt.pending, (Pending(uid, True, action),))
        row, = receipt.rows
        check.assertEqual((row.artifact_id, row.version, row.expected_size, row.expected_sha256),
                          (uid, "4", len(original), digest(original)))
        check.assertEqual((row.availability, row.integrity, row.last_attempt_at, row.last_match_at),
                          (availability, integrity, instant, None))
        check.assertEqual((row.observed_size, row.observed_sha256), observed)
        claim, = review["claims"]
        check.assertEqual((claim["estado"], claim["obtenido"], review["pending_claims"]),
                          ("no_evaluable", None, ["c1"]))
        inspections.append(receipt)

    # Una huella recalculada sobre la copia alterada tampoco autoriza otro inventario para O10.
    manifest = json.loads(preview.manifest)
    manifest["inventory"][0]["sha256"] = digest(altered)
    replaced = dict(manifest=manifest, manifest_sha256=digest(encode(manifest)), files=altered_files)
    for confirmed in (preview.sha256, replaced["manifest_sha256"]):
        with check.assertRaises(PermissionError):
            review_tariff_delivery(encode(replaced), **dict(options, confirmed_sha256=confirmed),
                                   as_of="2030-06-05T18:56:00Z")
    return tuple(inspections)


def interrupted_delivery(box, participant, request, target, preview, confirmed):
    """Cortar MCP después de O09. El anfitrión puede revisar la copia antes de que Sol reciba O10."""
    from servidor.agentes.models import DeliveryBinding

    disconnect = partial(intercambio.call, disconnect_after_request=True)
    with patch.object(intercambio, "call", disconnect), check.assertRaises(ConnectionAbortedError):
        box.deliver(**request, dispatch=participant.call)
    connection.close()
    reopened = Outbox(box.path)
    owner = {key: request[key] for key in ("agent_id", "session_id")}
    delivery = request["delivery_id"]
    check.assertEqual(reopened.pending(**owner), [delivery])
    attempt = reopened.reference(**owner, delivery_id=delivery)
    with check.assertRaises(OutcomeUnavailable):
        reopened.local_receipt(scope=attempt.scope, session_id=attempt.session_id, delivery_id=delivery)
    binding = DeliveryBinding.objects.select_related("receipt").get(pk=delivery)
    check.assertIsNotNone(binding.receipt_id)
    check.assertFalse(binding.acknowledged)
    receipt_id = str(binding.receipt_id)
    inspections = check_damaged_copies(
        preview, pending_store=participant.host.service.pending_store, attempt=attempt,
        receipt_id=receipt_id, expected_target=target, confirmed_sha256=confirmed)

    calls = []

    def consult(op, body):
        calls.append(op)
        check.assertEqual(op, "get_outcome")
        check.assertEqual(body, dict(session_id=attempt.session_id, delivery_id=delivery))
        return participant.call(op, body, transport="rest")

    connection.close()
    saved = reopened.deliver(**owner, delivery_id=delivery, authorized=participant.allowed, dispatch=consult)
    check.assertEqual(calls, ["get_outcome"])
    check.assertEqual((saved["receipt_id"], saved["received_at"], saved["delivery_sha256"]),
                      (receipt_id, binding.receipt.received_at.isoformat(), attempt.delivery_sha256))
    check.assertEqual(reopened.pending(**owner), [])
    return saved, inspections


def tariff_packets(key, event):
    from servidor.administracion.fuentes import submit_source

    source = submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                           citation="Oferta B y contraste A", document_title="tarifas.csv",
                           passage="Fila B · importe en EUR y duración en horas.")
    uid = str(source.pk)
    first = handoff_tariff(key, event, uid)
    second = handoff_tariff(key, event, uid, previous=first[1].sha256)
    packets = (first, second)
    approved = [p.source_reference(uid, confirmed_sha256=p.sha256) for _, p in packets]
    check.assertEqual(approved[0]["sha256"], approved[1]["sha256"])
    check.assertNotEqual(approved[0]["manifest_sha256"], approved[1]["manifest_sha256"])
    return source, packets, approved


def check_cross_question_reference(folder, key, events, task, source, packet):
    """La misma tabla confirmada en dos preguntas no intercambia sus autorizaciones."""
    from servidor.administracion.fuentes import submit_source
    from servidor.integridad.recepcion import checked_inputs
    from servidor.integridad.trazabilidad import review_tariff_citation

    other = submit_source(project_id=key, event_id=events["P31"], contribution_id=uuid4(),
                          citation=source.citation, document_title=source.document_title, passage=source.passage)
    twin = handoff_tariff(key, events["P31"], str(other.pk), question_id="P31")
    box = Outbox.create(folder / "cruces.sqlite")
    check.assertEqual((source.document_title, other.document_title), ("tarifas.csv", "tarifas.csv"))
    check.assertNotEqual(source.pk, other.pk)
    check.assertEqual(packet[1].files[0][1], twin[1].files[0][1])
    check.assertNotEqual(packet[1].sha256, twin[1].sha256)
    for (target, preview), (foreign, other_preview) in ((packet, twin), (twin, packet)):
        question = target["question_id"]
        uid, _ = preview.files[0]
        ref = preview.source_reference(uid, confirmed_sha256=preview.sha256)
        raw = preview.release(confirmed_sha256=preview.sha256)
        options = dict(confirmed_sha256=preview.sha256, as_of="2030-06-05T19:00:00Z")
        review = review_tariff_citation(raw, reference=ref, expected_target=target, **options)
        check.assertEqual((review["label"], review["pending_claims"]), ("tarifas.csv", []))
        foreign_ref = other_preview.source_reference(other_preview.files[0][0], confirmed_sha256=other_preview.sha256)
        with check.assertRaisesRegex(PermissionError, "manifiesto confirmado"):
            review_tariff_citation(raw, reference=foreign_ref, expected_target=target, **options)
        for read in (checked_inputs, partial(review_tariff_citation, reference=ref)):
            with check.assertRaisesRegex(PermissionError, "destino esperado"):
                read(raw, expected_target=foreign, **options)
        # La bandeja conoce la pregunta, pero no el evento. Mantener la fuente
        # en la lista admitida y variar únicamente la pregunta de la entrega.
        body = dict(project_id=key, question_id=question, session_id="sesion-cruce", reservation_id="plaza",
                    task_id=task["task_id"], task_version=task["task_version"], target_version=task["target_version"],
                    contribution_id="tarifas", contribution_version="a1", delivery_id="tabla-" + question,
                    source_ids=[uid], evidence_ref=ref, run_id="calculo-01", text="Oferta B de ensayo")
        with check.assertRaisesRegex(ValueError, "La fuente no corresponde"):
            box.stage(agent_id="equipo", delivery=dict(body, question_id=foreign["question_id"]))
        check.assertEqual(box.stage(agent_id="equipo", delivery=body), body["delivery_id"])


def deliver_versions(folder, successor, extract, task, packets, approved, *, now, late_ack=False):
    """Recuperar a1 y entregar a2 sobre la misma tabla y la misma ejecución."""
    from servidor.agentes import relevo
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import UsageReport
    from servidor.conocimiento.evidence import save_evidence

    key, event = successor.host.project_id, successor.host.event_id
    cited = approved[0]["source_id"]
    check.assertIn(cited, extract["source_ids"])
    check.assertNotIn("finding", extract)
    check.assertNotIn("evidence_ref", extract)
    successor.save("cotejo-tabla", cited)
    box = Outbox.create(folder / "envios.sqlite")
    owner = dict(agent_id=successor.agent_id, session_id=successor.session.session_id)
    run = json.loads(packets[0][1].manifest)["document"]["run"]["run_id"]
    usage = dict(run_id=run, revision=1, state="measured", tokens=120, source="environment",
                 final=True, corrected=False)
    outcomes = []
    archive = folder / "evidencias"
    for number, (target, preview) in enumerate(packets, 1):
        confirmed = approved[number - 1]["manifest_sha256"]
        ref = preview.source_reference(cited, confirmed_sha256=confirmed)
        save_evidence(archive, event_id=event, artifact_id="paquete-tarifas", version=target["version"],
                      content=preview.release(confirmed_sha256=confirmed))
        document = json.loads(preview.manifest)["document"]
        check.assertEqual(document["run"]["run_id"], run)
        value = document["claims"][0]["value"]
        body = {field: task[field] for field in ("task_id", "task_version", "target_version", "question_id")}
        body.update(project_id=key, session_id=owner["session_id"], reservation_id=successor.rid,
                    contribution_id="tarifas", contribution_version=f"a{number}", delivery_id=f"oferta-{number}",
                    source_ids=[cited], evidence_ref=ref, run_id=run, text=f"B cuesta {value} EUR/h en cuatro horas.")
        if number > 1:
            body["supersedes"] = "a1"
        # Heredar la fuente por O05 no autoriza a citar otro manifiesto del mismo archivo.
        with check.assertRaisesRegex(Rejected, "permission_denied"):
            relevo.submit_delivery(key, session=successor.session, delivery=body, now=now,
                                   approved_evidence=(approved[2 - number],))
        delivery = box.stage(agent_id=successor.agent_id, delivery=body)
        request = dict(**owner, delivery_id=delivery, authorized=successor.allowed,
                       register=lambda attempt: successor.host.expect(successor.session, attempt))
        if number == 1:
            saved, damaged = interrupted_delivery(box, successor, request, target, preview, confirmed)
            check.assertFalse(UsageReport.objects.filter(reservation__project_id=key).exists())
        else:
            saved = box.deliver(**request, dispatch=successor.call)
        connection.close()
        outcome = successor.action("get_outcome", delivery_id=delivery)
        check.assertEqual({field: outcome[field] for field in saved}, saved)
        check.assertEqual((outcome["evidence_ref"], outcome["review"], outcome["verdict"]), (ref, "pending", None))
        check.assertEqual(successor.report_usage(delivery, usage), 120 if number == 1 else 0)
        outcomes.append(outcome)
        if not late_ack or number == 2:
            successor.acknowledge(box, box.reference(**owner, delivery_id=delivery))
    if late_ack:
        successor.action("release_task", reservation_id=successor.rid, progress_id=successor.progress)
        successor.action("close_session", tokens=dict(confirmed=120, source="environment", pending=0),
                         expected="pending_deliveries")
    else:
        successor.close(120)
    return outcomes, damaged


def acknowledge_later(folder, previous, task, outcomes):
    """La admisión original ya venció. Solo la nueva sesión puede confirmar a1."""
    from servidor.agentes.models import DeliveryBinding

    connection.close()
    box = Outbox(folder / "envios.sqlite")
    current = Participant(previous.client.resources, previous.trust, previous.root, previous.name,
                          expected_agent_id=previous.agent_id)
    current.host, current.transport = previous.host, "rest"
    sid = current.open_session()
    check.assertNotEqual(sid, previous.session.session_id)
    current.session = replace(previous.session, session_id=sid, tokens=0)
    current.allowed = lambda op, **kw: op in {"join_channel", "get_outcome"}
    current.host.admit(current.session, task_id=task["task_id"], authorize=current.allowed, recovery_only=True)
    first, second = (box.reference(agent_id=current.agent_id, session_id=previous.session.session_id,
                                   delivery_id=row["delivery_id"]) for row in outcomes)
    check.assertNotEqual(first.delivery_sha256, second.delivery_sha256)
    access = dict(scope=first.scope, session_id=sid, authorized=current.allowed)
    check.assertEqual(box.awaiting_ack(**access), [first.delivery_id])
    check.assertFalse(DeliveryBinding.objects.get(pk=first.delivery_id).acknowledged)
    check.assertTrue(DeliveryBinding.objects.get(pk=second.delivery_id).acknowledged)
    with patch.object(current, "confirm_receipt", wraps=current.confirm_receipt) as confirm:
        with check.assertRaisesRegex(PermissionError, "intento seleccionado"):
            box.acknowledge(**access, delivery_id=first.delivery_id, attempt=second, confirm=confirm)
        confirm.assert_not_called()
        current.acknowledge(box, first)
        check.assertEqual(box.awaiting_ack(**access), [])
        current.acknowledge(Outbox(box.path), first)
        confirm.assert_called_once()
        check.assertEqual(confirm.call_args.args[0]["delivery_sha256"], first.delivery_sha256)
    check.assertTrue(DeliveryBinding.objects.get(pk=first.delivery_id).acknowledged)
    print("Acuse de a1 después de a2 · otra sesión · una confirmación")


def exercise(folder, *, late_ack=False):
    from servidor.administracion.fuentes import submit_source
    from servidor.agentes import consumo, mercado, relevo
    from servidor.agentes.almacen_pendientes import DatabasePendingStore
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import UsageReport
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.conocimiento.evidence import read_evidence
    from servidor.investigacion.acciones import timeline

    _, admin = administrator()
    key, events, task = tariff_leaf(admin)
    event = events["P30"]
    source, packets, approved = tariff_packets(key, event)
    check_cross_question_reference(folder, key, events, task, source, packets[0])
    uid = str(source.pk)
    files = ensayo.artifacts()
    resources, trust = ensayo.publish(folder, files)
    profile = instalar.select_kit(json.loads(files[instalar.BASE + "catalogo.json"]), instalar.PROFILE)
    now = 3600

    def enter(name, transport, references=()):
        clock = lambda: now
        participant = Participant(resources, trust, folder / "equipo", name)
        host = ConnectedTrial(key, event, clock=clock, approved_evidence=references)
        lease = participant.enter(host, transport, clock, profile, task["task_id"],
                                  known_task_version=task["task_version"])
        return participant, lease["handoff"]

    origin, empty = enter("Maia", "rest")
    check.assertIsNone(empty)
    context = submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                            citation="Calendario del ensayo", passage="Semana completa.")
    origin.save("avance-tabla", str(context.pk), uid, finding="Borrador privado del importe")
    origin.close(0)
    connection.close()
    now += 60
    successor, extract = enter("Sol", "mcp", approved)
    check.assertNotEqual(origin.agent_id, successor.agent_id)
    check.assertEqual(extract["progress_id"], origin.progress)
    check.assertEqual(extract["source_ids"], [str(context.pk), uid])
    outcomes, damaged = deliver_versions(folder, successor, extract, task, packets, approved, now=now,
                                         late_ack=late_ack)
    if late_ack:
        # Falta la copia de a1 y la siguiente copia discrepa. Cambiar de
        # participante en la plaza no transfiere el acuse pendiente de Sol.
        from servidor.agentes.models import DeliveryBinding

        check.assertEqual([r.rows[0].integrity for r in damaged], ["unchecked", "mismatch"])
        first = outcomes[0]
        binding = DeliveryBinding.objects.get(pk=first["delivery_id"])
        check.assertFalse(binding.acknowledged)
        now += 1
        other, handoff = enter("Vera", "rest")
        check.assertNotEqual(other.agent_id, successor.agent_id)
        check.assertNotEqual(other.rid, successor.rid)
        check.assertEqual(handoff["previous"]["tracking_url"], successor.link)
        check.assertEqual(handoff["source_ids"], [uid])
        check.assertNotIn("evidence_ref", handoff)
        other.action("get_outcome", delivery_id=first["delivery_id"], expected="permission_denied")
        with check.assertRaises(PermissionDenied):
            other.host.acknowledge(other.session, first["delivery_id"], first["receipt_id"])
        binding.refresh_from_db()
        check.assertFalse(binding.acknowledged)
        check.assertEqual((binding.agent_id, str(binding.receipt_id)), (successor.agent_id, first["receipt_id"]))
        other.save("revisar-disponibilidad", uid)
        other.close(0)
        now += successor.session.minutes * 60
        acknowledge_later(folder, successor, task, outcomes)
    owner = dict(agent_id=successor.agent_id, session_id=successor.session.session_id)
    run = "calculo-01"
    connection.close()
    reconnect(folder, read_only=True)
    rows = timeline(key, event_id=event)
    cut = rows.last().sequence
    check.assertEqual(rows.filter(kind="handoff.delivery").count(), 2)
    report = UsageReport.objects.get(reservation__project_id=key)
    check.assertEqual((report.run_id, report.tokens, report.agent_id), (run, 120, successor.agent_id))
    counts = consumo.totals(key, event_id=event)
    check.assertEqual(counts, dict(runs=1, measured=120, estimated=0, unknown_runs=0, pending_runs=0))

    def check_review(index):
        """Confirmar cada versión por separado, sin trasladar el respaldo de a1."""
        target, preview = packets[index]
        outcome, other = outcomes[index], outcomes[1 - index]
        reopened = Outbox(folder / "envios.sqlite")
        attempt = reopened.reference(**owner, delivery_id=outcome["delivery_id"])
        local = reopened.local_receipt(scope=attempt.scope, session_id=attempt.session_id,
                                        delivery_id=attempt.delivery_id)
        check.assertEqual(local, {field: outcome[field] for field in local})
        check.assertEqual(local["evidence_ref"], approved[index])
        # V1 identifica la pregunta. a1 y a2 son versiones distintas del aporte.
        for field in ("task_id", "task_version", "target_version"):
            check.assertEqual(local[field], task[field])
        check.assertEqual(local["contribution_version"], f'a{target["version"]}')
        check.assertEqual(local["contribution_id"], target["contribution_id"])
        check.assertIn(local["evidence_ref"]["source_id"], extract["source_ids"])
        confirmed = approved[index]["manifest_sha256"]
        raw = read_evidence(folder / "evidencias", artifact_id="paquete-tarifas", version=target["version"])
        check.assertEqual(raw, preview.release(confirmed_sha256=confirmed))
        store = DatabasePendingStore()
        binding = store.lookup(event, attempt.scope, attempt.delivery_id)
        check.assertEqual((binding.ref, binding.acknowledged_receipt_id), (attempt, local["receipt_id"]))
        options = dict(pending_store=store, attempt=attempt,
                       receipt_id=local["receipt_id"], expected_target=target, confirmed_sha256=confirmed)
        instant = "2030-06-05T19:00:00Z"
        for change in (dict(receipt_id=other["receipt_id"]),
                       dict(attempt=replace(attempt, delivery_sha256=other["delivery_sha256"])),
                       dict(attempt=replace(attempt, session_id=origin.session.session_id)),
                       dict(expected_target=dict(target, contribution_id="otra")),
                       dict(expected_target=dict(target, question_id="P31", event_id=events["P31"])),
                       dict(expected_target=dict(target, event_id=events["P31"])),
                       dict(expected_target=packets[1 - index][0])):
            with check.assertRaisesRegex(Rejected, "permission_denied"):
                relevo.review_tariff_delivery(raw, **(options | change), as_of=instant)
        review = relevo.review_tariff_delivery(raw, **options, as_of=instant)
        check.assertEqual(review, relevo.review_tariff_delivery(raw, **options, as_of=instant))
        check.assertEqual(review["receipt_id"], outcome["receipt_id"])
        check.assertEqual((review["source_id"], review["label"], review["input_units"]),
                          (uid, source.document_title, "EUR, horas"))
        receipt = review["receipt"]
        check.assertEqual(json.loads(receipt.manifest)["document"]["target"], target)
        check.assertEqual(review["source_id"], local["evidence_ref"]["source_id"])
        check.assertEqual((receipt.pending, receipt.manifest, receipt.manifest_sha256),
                          ((), preview.manifest, confirmed))
        row, = receipt.rows
        check.assertEqual((row.artifact_id, row.integrity, row.observed_sha256, row.expected_sha256),
                          (uid, "match", approved[index]["sha256"], approved[index]["sha256"]))
        check.assertEqual(row.observed_size, row.expected_size)
        check.assertEqual((row.availability, row.last_match_at, receipt.packet_sha256),
                          ("available", instant, digest(raw)))
        if index == 0:
            check.assertEqual(len({r.packet_sha256 for r in (*damaged, receipt)}), 3)
            check.assertEqual({r.manifest_sha256 for r in (*damaged, receipt)}, {confirmed})
            check.assertEqual(check_damaged_copies(preview, **options), damaged)
        claim, = review["claims"]
        check.assertEqual((claim["artifact_id"], claim["version"], claim["locator"], claim["unit"],
                           claim["operation"], claim["rounding"], claim["obtenido"]),
                          (uid, "4", "B/importe,B/horas", "EUR/h", "divide", "exact", "60"))
        check.assertEqual((claim["value"], claim["estado"], review["pending_claims"]),
                          ("61", "discrepante", ["c1"]) if index else ("60", "respaldada", []))
        return review

    original, updated = check_review(0), check_review(1)
    check.assertEqual(consumo.totals(key), counts)
    check.assertEqual(rows.last().sequence, cut)
    check.assertIn("P30", mercado.trial_leaves(key, until=cut))
    links = relevo.public_leaf_handoffs(key, list(events.values()), until=cut)
    check.assertEqual(list(links), [event])
    check.assertEqual([entry["tracking_url"] for entry in links[event]], [origin.link, successor.link])
    for person in (origin, successor):
        public = relevo.public_deliveries(key, person.link.rstrip("/").split("/")[-1])
        check.assertEqual([(r["receipt_id"], r["review"], r["verdict"]) for r in public],
                          [(o["receipt_id"], "pending", None) for o in outcomes])
        for lang in ("es", "en"):
            response = client().get(person.link, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, lang))
            for hidden in ("evidence_ref", "manifest_sha256", "Borrador privado", "B cuesta 61", run,
                           approved[0]["sha256"], *(ref["manifest_sha256"] for ref in approved)):
                check.assertNotIn(hidden, str(public) + response.content.decode())
    claim, = original["claims"]
    other, = updated["claims"]
    print("La Horda · Ensayo ficticio de relevo")
    print("Maia (REST) --> avance --> Sol (MCP) --> a1 --> a2")
    print("Corte MCP --> consulta REST · a1 · 1 comprobante · 3 sobres · 1 inventario · 0 reenvíos")
    actions = {"recover_file": "Archivo ausente · recuperar archivo",
               "clarify_mismatch": "Huella distinta · pedir aclaración"}
    for inspection in damaged:
        pending, = inspection.pending
        print(f"  {actions[pending.action]} · cifra sin evaluar")
    print(f"  Original recuperado · huella coincidente · {claim['obtenido']} {claim['unit']}")
    print(f"P30 · {original['label']} · {claim['locator']} · 240 / 4 = {claim['obtenido']} {claim['unit']}")
    print(f"a1 {claim['estado']} · a2 {other['value']} {other['unit']} pendiente · tabla íntegra · "
          f"{counts['runs']} ejecución")
    print("Sin dictamen científico. Revisión independiente pendiente.")


if __name__ == "__main__":
    with TemporaryDirectory(dir=sys.argv[1] if len(sys.argv) > 1 else None) as working:
        root = Path(working)
        setup(root)
        exercise(root, late_ack=sys.argv[2:] == ["--acuse-tardio"])
        connection.close()
