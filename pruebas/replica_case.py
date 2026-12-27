"""T036. Recálculo en un proceso nuevo, solo con entradas sintéticas."""
from base64 import b64encode
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from kit.nucleo import limites
from kit.nucleo.avisos import Notices
from kit.nucleo.paquetes import approval, encode, prepare
from pruebas.paquete_case import review_tariff, tariff
from pruebas.portal_case import administrator, check, setup
from pruebas.structure_case import child, debate


def project_sample(admin, *, context="", question=None):
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.estructura import decide

    if question is None:
        question = "¿Cómo comparar dos tarifas de salas?"
    project = activate(user=admin, question=question, context=context)
    choice, *_ = debate(project, project.root_id, "Comparar las tarifas")
    children = [child("P30", "¿Cuánto cuesta la hora utilizada en la oferta B?", "Verificar tarifa"),
                child("P31", "¿Cómo influye el calendario en la elección?", "Comparar horarios")]
    split = decide(project.pk, project.root_id, **choice, children=children)
    events = {item["question_id"]: item["event_id"] for item in split.data["children"]}
    debate(project, events["P30"], "Verificar el precio por hora")
    debate(project, events["P31"], "Comparar los dos calendarios")
    return project, events


def sample(key, event, claim, *, changes=None):
    from servidor.integridad.replica import prepare_sample

    return prepare_sample(**sample_packet(key, event, claim, changes=changes))


def sample_packet(key, event, claim, *, changes=None, amend=None):
    doc, files = review_tariff(key, event)
    if changes:
        files = [replace(f, content=changes.get(f.artifact_id, f.content)) for f in files]
    doc["claims"][0]["value"] = claim
    doc["incidents"][0]["reason"] = "Objeción reservada sobre " + claim
    if amend:
        amend(doc)
    approved = frozenset(approval(doc["target"], f) for f in files)
    preview = prepare(doc, files, approved=approved)
    raw = preview.release(confirmed_sha256=preview.sha256)
    return dict(raw=raw, expected_target=doc["target"], confirmed_sha256=preview.sha256,
                as_of="2030-06-05T19:00:00Z")


def join(key, event, name, *, credit_name=None):
    from servidor.agentes import canales, mercado

    session = mercado.Session(name, "sesion-privada-" + name, frozenset({"costes"}), 60, 12000)
    technology = dict(model="Ensayo", model_version=None, environment_version="1",
                      instructions_version="2", source="agent")
    profile = dict(agent_id=name, alias=name, technology=technology, kit_version="0.4.0")
    if credit_name is not None:
        profile["credit_name"] = credit_name
    receipt = canales.join_channel(key, event, session=session, profile=profile)
    return session, receipt


def original_objection(key, event):
    from servidor.administracion.fuentes import submit_source
    from servidor.agentes.canales import post

    atlas, receipt = join(key, event, "Atlas")
    vega, _ = join(key, event, "Vega", credit_name="Luna")
    source = submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                           citation="E124 de ensayo", passage="Se factura el turno completo.")
    message = post(key, event, session=atlas, request_id="m", kind="message", body="¿Qué unidad se factura?")
    v3 = post(key, event, session=atlas, request_id="v3", kind="contribution",
              body="V3 · B factura por hora.", source_id=str(source.pk), message_sequence=message["sequence"])
    return post(key, event, session=vega, request_id="r18", kind="objection", source_id=str(source.pk),
                target_version=receipt["version"], target_sequence=v3["sequence"],
                body="R18 · E124 indica cobro por turno completo. Corregir la unidad de V3.")


def notify(task):
    now = datetime(2030, 6, 5, tzinfo=UTC)
    grant = limites.Grant(mode="one_off", selection="autonomous", authorized=True,
                          starts_at=now, ends_at=now + timedelta(hours=1),
                          tasks=frozenset({task}), token_limit=12000, save=limites.Amount(1000))
    env = limites.Environment(frozenset({"one_off", "duration_limit", "hard_token_cap"}))
    session = limites.Session(grant, lambda: now)
    check.assertTrue(session.start(env, trigger="person").allowed)
    notices = Notices(task)
    result = notices.receive([3, 1, 1, 2], session=session, env=env)
    check.assertEqual(result, dict(cursor=3, applied=[1, 2, 3], missing=None))
    session.finish()
    return result


def reviewer(inputs):
    # El programa fijo pertenece al ensayo. Los datos nunca se interpretan como código.
    with TemporaryDirectory() as empty:
        result = subprocess.run([sys.executable, "-I", "-S", "-B", str(Path(__file__).with_name("revisor_local.py"))],
                                cwd=empty, env={}, timeout=5, input=inputs, capture_output=True, check=True)
        return json.loads(result.stdout)


def comparison_samples(key, event):
    """Comparar ambas procedencias antes de entregar únicamente la ficha numérica."""
    from pruebas.comparacion_openresearch import packet, selection
    from servidor.integridad.replica import prepare_sample

    target, *incomplete = selection(key, event)
    for preview in incomplete:
        with check.assertRaisesRegex(ValueError, "requiere las entradas"):
            prepare_sample(**packet(target, preview))

    # Dos versiones V4 de un aporte. La segunda cifra difiere, los insumos siguen iguales.
    target, universal, imported = selection(key, event, supplied=True)
    for preview in (universal, imported):
        params = packet(target, preview)
        envelope = json.loads(params["raw"])
        files = envelope["files"]
        del files["TAB"]
        with check.assertRaisesRegex(ValueError, "requiere las entradas"):
            prepare_sample(**dict(params, raw=encode(envelope)))
        # La tabla alterada aún tiene una fila B y un importe admisible.
        changed = dict(preview.files)["TAB"].replace(b"B,240,", b"B,244,")
        files["TAB"] = b64encode(changed).decode("ascii")
        with check.assertRaisesRegex(ValueError, "requiere las entradas"):
            prepare_sample(**dict(params, raw=encode(envelope)))
    first = prepare_sample(**packet(target, universal))
    same = prepare_sample(**packet(target, imported))
    check.assertEqual(first.inputs, same.inputs)
    check.assertNotEqual(first.manifest_sha256, same.manifest_sha256)
    check.assertNotEqual(first.packet_sha256, same.packet_sha256)
    target, _, revised = selection(key, event, supplied=True, claim="61", previous=imported.sha256)
    second = prepare_sample(**packet(target, revised))
    check.assertEqual((same.version, second.version), (1, 2))
    check.assertEqual(same.inputs, second.inputs)
    return [same, second], first


def read_receipt(directory, key, *, session, reservation_id, now):
    # El segundo proceso solo conoce la reserva y la identidad ficticia del ensayo.
    request = dict(project=key, agent=session.agent_id, session=session.session_id,
                   reservation=reservation_id, now=now)
    response = subprocess.run([sys.executable, "-B", "-W", "error", "-m", "pruebas.replica_case",
                               str(directory), "--acuse"], input=json.dumps(request), text=True,
                              capture_output=True, timeout=10)
    check.assertEqual(response.returncode, 0, response.stderr)
    return json.loads(response.stdout)


def explanation_distinction(key, event):
    """T035 explica las discrepancias. T036 solo admite una muestra completa en EUR/h."""
    from servidor.integridad import replica, trazabilidad

    for value, unit, supplied, status, reason, obtained in (
        ("61", "EUR/h", True, "discrepante", "difiere del obtenido", "60"),
        ("60", "EUR por turno", True, "discrepante", "unidad de la afirmación", None),
        ("60", "EUR/h", False, "no_evaluable", "Faltan bytes comprobados", None),
    ):
        doc, files = review_tariff(key, event)
        doc["claims"][0].update(value=value, unit=unit)
        if not supplied:
            files = [replace(f, content=None, absent="not_supplied") if f.artifact_id == "TAB" else f
                     for f in files]
        approved = frozenset(approval(doc["target"], f) for f in files if f.content is not None)
        preview = prepare(doc, files, approved=approved)
        packet = dict(raw=preview.release(confirmed_sha256=preview.sha256), expected_target=doc["target"],
                      confirmed_sha256=preview.sha256, as_of="2030-06-05T19:00:00Z")
        _, (number, passage) = trazabilidad.review_packet(**packet)
        check.assertEqual((number["estado"], number["obtenido"]), (status, obtained))
        check.assertIn(reason, number["motivo"])
        check.assertEqual(passage["estado"], "respaldada")
        if supplied and unit == "EUR/h":
            check.assertEqual(replica.prepare_sample(**packet).declared, value)
        else:
            with check.assertRaisesRegex(ValueError, "requiere las entradas"):
                replica.prepare_sample(**packet)


def exercise(*, admin=None, directory=None):
    from django.db import connection
    from servidor.agentes import mercado, memoria
    from servidor.agentes.contrato import Rejected
    from servidor.integridad import replica
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.rondas import discuss

    if admin is None:
        _, admin = administrator()
    project, events = project_sample(admin, context="Efecto del calendario y de las horas consecutivas en la elección.")
    key, event = project.pk, events["P30"]
    explanation_distinction(key, event)
    objection = original_objection(key, event)
    for bad in ("en revisión", "6e1", "60.000", "60\n"):
        with check.assertRaises(ValueError):
            sample(key, event, bad)
    _, originals = tariff(key, event)
    source, table, _ = originals
    for change in (dict(E124=source.content + b"  excepto las tardes\n"),
                   dict(TAB=table.content + b" A,70,1,EUR\n"),
                   dict(E123=b"otra tarifa"), dict(E124=b"sin clausula"),
                   dict(TAB=b"oferta,importe,horas,unidad\nA,80,1\nB,240,4,EUR\n"), dict(OUT=b"")):
        with check.assertRaises(ValueError):
            sample(key, event, "60", changes=change)
    seq = timeline(key, event_id=event).filter(kind="round.initial").first().sequence
    discuss(key, event, actor_id="Nube", target=seq, action="ampliar",
            comment="Revisar la cifra declarada de 61", evidence="Tarifa de prueba")
    task = "recalcular"
    role = "independent_reproducer"
    mercado.publish_task(key, event, actor_id="equipo", task_id=task, role=role, target_version="V4",
                         skill="costes", estimated_minutes=10, estimated_tokens=6000, priority=1,
                         reason="Cotejar 60 con 61", slots=2)
    samples, universal = comparison_samples(key, event)
    check.assertNotEqual(samples[0].manifest_sha256, samples[1].manifest_sha256)
    visitors = []
    for n, name in enumerate(("Iris", "Río"), 1):
        session = mercado.Session(name, "equipo-" + name, frozenset({"costes"}), 60, 12000)
        lease = mercado.reserve_task(key, session=session, task_id=task, task_version="t1", role=role,
                                     slot_id=f"slot_{n}", now=0)
        access = dict(session=session, reservation_id=lease["reservation_id"], now=10)
        selected = samples[n - 1]
        args = dict(access, sample=selected)
        with check.assertRaises(PermissionError):
            replica.contrast(key, **args)
        with check.assertRaises(ValueError):
            replica.receipt(key, **access)
        # Probar el alcance antes de fijar la muestra, sin confundirlo con un reintento distinto.
        before = timeline(key).last()
        for field in ("project_id", "event_id"):
            with check.assertRaisesRegex(ValueError, "no pertenecen"):
                replica.start(key, **access, sample=replace(selected, **{field: uuid4().hex}))
        with check.assertRaisesRegex(ValueError, "previamente"):
            replica.start(key, **args, prior_exposure=1)
        check.assertEqual(timeline(key).last(), before)
        inputs = replica.start(key, **args)
        check.assertEqual(inputs, replica.start(key, **args))
        started = timeline(key).last()
        for different in (dict(now=9), dict(prior_exposure=True), dict(prior_exposure=False)):
            with check.assertRaisesRegex(ValueError, "versión asignada"):
                replica.start(key, **(args | different))
        check.assertEqual(replica.start(key, **(args | dict(now=11))), inputs)
        check.assertEqual(timeline(key).last(), started)
        with check.assertRaises(ValueError):
            replica.start(key, **(args | dict(sample=samples[2 - n])))
        with check.assertRaises(PermissionError):
            replica.contrast(key, **args)
        context = dict(session=session, task_id=task, task_version="t1", research_margin=6000,
                       handoff_margin=1000, now=10)
        brief = memoria.session_brief(key, **context)
        updates = notify(task)
        connection.close()
        fresh = memoria.session_brief(key, previous=brief["checkpoint"], **context)
        for read in (brief, fresh):
            check.assertEqual(read["context"], "")
            check.assertEqual(read["restriction"], "independent_inputs_only")
            check.assertEqual(read["checkpoint"].progress, ())
            check.assertEqual(read["changed"], [])
        visitors.append((access, args, inputs, updates))
    check.assertEqual(visitors[0][2:], visitors[1][2:])
    check.assertNotIn(b"60", visitors[0][2])
    check.assertNotIn(b"61", visitors[0][2])
    check.assertNotIn(b"R18", visitors[0][2])
    from pruebas.revisor_local import recalculate
    card = visitors[0][2]
    for invalid in (card.replace(b"[1,2,4]", b"[true,2,4]"),
                    card.replace(b"[1,2,4]", b"[1.0,2,4]"),
                    card.replace(b'":80,', b'":1000000000,'),
                    b'{"currency":"EUR",' + card[1:]):
        with check.assertRaises(ValueError):
            recalculate(invalid)

    def interrupt_phase(kind, operation, **params):
        original_append = replica.append

        def interrupted(*args, **kwargs):
            check.assertEqual(kwargs["kind"], kind)
            original_append(*args, **kwargs)
            raise RuntimeError("Interrupción de ensayo")

        previous = timeline(key).last()
        with patch.object(replica, "append", interrupted):
            with check.assertRaisesRegex(RuntimeError, "Interrupción de ensayo"):
                operation(key, **params)
        check.assertEqual(timeline(key).last(), previous)

    checks = []
    for access, args, inputs, _ in visitors:
        answer = reviewer(inputs)
        check.assertEqual((answer["four_hours"], answer["two_hours"]), ("60", "120"))
        check.assertEqual(answer["totals"], {"A": {"1": "80", "2": "160", "4": "320"},
                                             "B": {"1": "240", "2": "240", "4": "240"}})
        with check.assertRaises(ValueError):
            replica.calculate(key, answer=answer | dict(totals={"A": answer["totals"]["A"]}), **access)
        with check.assertRaises(ValueError):
            replica.calculate(key, answer=answer | dict(inputs_sha256="0" * 64), **access)
        with check.assertRaises(Rejected):
            replica.calculate(key, answer=answer, **(access | dict(session=replace(access["session"], agent_id="Sol"))))
        check.assertIsNone(replica.receipt(key, **access))
        with check.assertRaisesRegex(ValueError, "inicio"):
            replica.receipt(key, **dict(access, now=9))
        access = dict(access, now=20)
        args = dict(args, now=21)
        interrupt_phase("replication.calculation", replica.calculate, answer=answer, **access)
        check.assertIsNone(replica.receipt(key, **access))
        with check.assertRaises(PermissionError):
            replica.contrast(key, **args)
        history = timeline(key, event_id=event).filter(data__reservation_id=access["reservation_id"],
                                                       kind__startswith="replication.")
        check.assertEqual(list(history.values_list("kind", flat=True)), ["replication.start"])
        # El primer cliente ya calculó. Descartar el acuse antes de cerrar su conexión.
        replica.calculate(key, answer=answer, **access)
        connection.close()
        before = list(history.values_list("kind", "sequence"))
        check.assertEqual([kind for kind, _ in before], ["replication.start", "replication.calculation"])
        recovered = (read_receipt(directory, key, **access) if directory is not None
                     else replica.receipt(key, **access))
        recorded = before[-1][1]
        check.assertEqual(recovered, dict(calculation=recorded, inputs_sha256=answer["inputs_sha256"]))
        with check.assertRaisesRegex(ValueError, "anterior al cálculo"):
            replica.receipt(key, **dict(access, now=15))
        for other in (replace(access["session"], agent_id="Sol"), replace(access["session"], session_id="otra")):
            with check.assertRaises(Rejected):
                replica.receipt(key, **dict(access, session=other))
        with check.assertRaisesRegex(ValueError, "primer cálculo"):
            replica.calculate(key, answer=answer, **dict(access, now=19))
        check.assertEqual(list(history.values_list("kind", "sequence")), before)
        check.assertEqual(recorded, replica.calculate(key, answer=answer, **access))
        with check.assertRaises(ValueError):
            replica.calculate(key, answer=answer | dict(four_hours="62"), **access)
        other = samples[1] if args["sample"] == samples[0] else samples[0]
        for wrong in (other, universal):
            with check.assertRaises(PermissionError):
                replica.contrast(key, **dict(args, sample=wrong))
        check.assertEqual(list(history.values_list("kind", "sequence")), before)
        checks.append((access, args, answer, recorded))

    # Ambas reservas siguen vigentes y aún no se ha revelado ninguna cifra.
    rows = timeline(key, event_id=event)
    connection.close()
    check.assertNotEqual(checks[0][3], checks[1][3])
    for index in (0, 1, 1, 0):
        access, args, answer, recorded = checks[index]
        origin = rows.get(kind="replication.start", data__reservation_id=access["reservation_id"])
        calculation = rows.get(kind="replication.calculation", sequence=recorded)
        check.assertEqual(calculation.data["start"], origin.sequence)
        check.assertEqual(origin.data["inputs_sha256"], answer["inputs_sha256"])
        recovered = replica.receipt(key, **access)
        check.assertEqual(recovered, dict(calculation=recorded, inputs_sha256=origin.data["inputs_sha256"]))
    for index, (_, args, _, _) in enumerate(checks):
        crossed = checks[1 - index][1]["sample"]
        with check.assertRaises(PermissionError):
            replica.contrast(key, **dict(args, sample=crossed))
    check.assertFalse(rows.filter(kind="replication.reveal").exists())

    access, args, answer, recorded = checks[0]
    interrupt_phase("replication.reveal", replica.contrast, **args)
    connection.close()
    check.assertFalse(rows.filter(kind="replication.reveal").exists())
    recovered = (read_receipt(directory, key, **access) if directory is not None
                 else replica.receipt(key, **access))
    check.assertEqual(recovered, dict(calculation=recorded, inputs_sha256=answer["inputs_sha256"]))
    for index, (access, args, answer, recorded) in enumerate(checks):
        substitutions = (dict(declared="10"), dict(project_id="otro"), dict(event_id="otro"),
                         dict(output=b"otras filas"), dict(version=3))
        for repeat in (False, True):
            for change in substitutions:
                wrong = replace(args["sample"], **change)
                with check.assertRaises(PermissionError):
                    replica.contrast(key, **(args | dict(sample=wrong)))
            previous = list(timeline(key).values_list("sequence", "pk"))
            response = replica.contrast(key, **args)
            if repeat:
                check.assertEqual(result, response)
                check.assertEqual(list(timeline(key).values_list("sequence", "pk")), previous)
            else:
                released = timeline(key).last()
                check.assertEqual(released.sequence, response["release"])
                with check.assertRaisesRegex(ValueError, "contraste registrado"):
                    replica.contrast(key, **dict(args, now=20))
                check.assertEqual(timeline(key).last(), released)
            result = response
        release = rows.get(kind="replication.reveal", data__reservation_id=access["reservation_id"])
        check.assertEqual((release.sequence, release.data["calculation"]), (result["release"], recorded))
        check.assertIsNone(result["prior_exposure"])
        check.assertEqual(result["calculation"], recorded)
        check.assertLess(recorded, result["release"])
        check.assertEqual(result["declared"], args["sample"].declared)
        check.assertEqual((result["four_hours"], result["two_hours"]), ("60", "120"))
        check.assertIn("Revisar la cifra", str(result["debate"]["comments"]))
        check.assertEqual(result["channel"][-1], objection)
        check.assertEqual(result["totals"], answer["totals"])
        check.assertEqual(result, replica.contrast(key, **(args | dict(now=599))))
        check.assertIn(b"2,120", result["output"])
        check.assertIsNone(result["verdict"])
        with check.assertRaises(Rejected):
            replica.contrast(key, **(args | dict(now=600)))
        with check.assertRaises(Rejected):
            replica.receipt(key, **dict(access, now=600))
    # Los recorridos de publicación reutilizan este proyecto y sus cortes.
    # Aislar las intervenciones posteriores a la segunda revelación.
    from django.db import transaction
    from servidor.agentes.canales import post

    with transaction.atomic():
        comment = "Comentario posterior al contraste"
        discuss(key, event, actor_id="Nube", target=seq, action="ampliar",
                comment=comment, evidence="Ensayo local")
        current = replica.public_round(key, event, until=timeline(key).last().sequence)
        check.assertIn(comment, str(current["comments"]))
        atlas, _ = join(key, event, "Atlas")
        message = post(key, event, session=atlas, request_id="posterior", kind="message",
                       body="Mensaje posterior al contraste")
        check.assertIn(message, replica.public_channel(key, event))
        before = list(timeline(key).values_list("sequence", "pk"))
        repeated = replica.contrast(key, **args)
        check.assertEqual(repeated, result)
        check.assertEqual(list(timeline(key).values_list("sequence", "pk")), before)
        check.assertNotIn(comment, str(repeated["debate"]["comments"]))
        check.assertNotIn(message, repeated["channel"])
        transaction.set_rollback(True)
    check.assertEqual(timeline(key).filter(kind__startswith="replication.").count(), 6)
    print("P30 · 2 recálculos previos · 60 y 120 EUR/h · 2 contrastes · R18 · independencia sin acreditar")
    return project, events


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    if sys.argv[2:] == ["--acuse"]:
        from pruebas.portal_case import reconnect
        reconnect(folder, read_only=True)
        from servidor.agentes.mercado import Session
        from servidor.integridad import replica

        request = json.load(sys.stdin)
        visitor = Session(request["agent"], request["session"], frozenset({"costes"}), 60, 12000)
        print(json.dumps(replica.receipt(request["project"], session=visitor,
                                         reservation_id=request["reservation"], now=request["now"])))
    else:
        setup(folder)
        exercise(directory=folder)
