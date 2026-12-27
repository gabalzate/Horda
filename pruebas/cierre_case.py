"""T039 · Primer dictamen externo sobre P30 con evidencia y actores ficticios."""
from dataclasses import replace
import json
from pathlib import Path
import sys

from django.core.exceptions import PermissionDenied
from django.db import connection

from kit.nucleo.paquetes import encode
from pruebas.portal_case import administrator, check, setup
from pruebas.replica_case import join, project_sample, original_objection, reviewer, sample_packet
from pruebas.test_independencia import facts
from servidor.integridad.cierre import Dissent


def exercise(*, admin=None, confirmed_only=False, challenge=False, question=None):
    from servidor.agentes import mercado
    from servidor.integridad import conflictos, dictamen, replica
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.estructura import decide

    if admin is None:
        _, admin = administrator()
    project, events = project_sample(admin, question=question,
                                     context="Revisión del precio por hora para un único turno de cuatro horas.")
    key, event = project.pk, events["P30"]
    args = key, event
    rows = timeline(key, event_id=event)
    selected = rows.filter(kind="round.initial").first()
    criterion = "Comprobar cobro por turno y precio por hora con cuatro y dos horas."
    decide(*args, actor_id="equipo", selected=selected.sequence, scope="Un único turno de sala.",
           closure_criteria=[criterion], reason="Se puede comprobar con el contrato y la tabla.",
           assessment=dict(bounded=True, independent_check=True, little_gain=True), dissent=[])
    objection = original_objection(*args)
    target = objection["sequence"]
    role = "independent_reproducer"
    mercado.publish_task(*args, actor_id="equipo", task_id="revision", role=role, target_version="V4",
                         skill="costes", estimated_minutes=10, estimated_tokens=5000, priority=1,
                         reason="Comprobar V4 antes del primer cierre.")
    iris = mercado.Session("Iris", "sesion-revision", frozenset({"costes"}), 40, 9000)
    lira = replace(iris, agent_id="Lira", session_id="sesion-metodo")
    auditor = replace(iris, agent_id="Sol", session_id="sesion-auditoria")
    lease = mercado.reserve_task(key, session=iris, task_id="revision", task_version="t1",
                                 role=role, slot_id="slot_1", now=10)
    seat = dict(session=iris, reservation_id=lease["reservation_id"], now=20)
    source = sample_packet(*args, "60", changes={"OUT": b"horas,EUR_por_hora\r4,60\r2,120\r"})
    sample = replica.prepare_sample(**source)

    def no_quote(doc):
        doc["claims"][1] = dict(doc["claims"][0], claim_id="c2")

    without_quote = sample_packet(*args, "60", amend=no_quote)
    with check.assertRaises(ValueError):
        replica.prepare_sample(**without_quote)
    check.assertEqual(dictamen.inspect_source(without_quote)["controls"]["traceability"], "failed")
    damaged = json.loads(source["raw"])
    del damaged["files"]["OUT"]
    diagnostic = dictamen.inspect_source(dict(source, raw=encode(damaged)))
    check.assertEqual((diagnostic["state"], diagnostic["missing"]), ("open", ["OUT"]))
    inputs = replica.start(key, sample=sample, prior_exposure=False, **seat)
    replica.calculate(key, answer=reviewer(inputs), **seat)
    release = replica.contrast(key, sample=sample, **seat)["release"]
    revealed = rows.get(sequence=release)
    for wrong in (dict(version=99), dict(declared="666"), dict(output=b"otro")):
        with check.assertRaises(ValueError):
            dictamen._reproduction(rows, revealed, replace(sample, **wrong))
    declaration = conflictos.declare(key, categories=[], **seat)

    def permission(pid, eid, session, operation):
        return (pid, eid) == args and session == {"method": lira, "verdict": iris}[operation]

    dissent = (Dissent("Preferir A con usos breves.", ("E123",), ("E124",),
                       "La pregunta solo calcula el precio de B.", ("Vega",)),)
    candidate = dict(session=lira, permission=permission, source=source, release=release,
                     conclusion="B cuesta 60 EUR/h con cuatro horas y 120 EUR/h con dos.",
                     scope="Un único turno de sala. No se comparan días distintos.",
                     method="passed", rationale="Se divide el coste del turno íntegro por las horas de uso.",
                     satisfied=True, dissent=dissent)
    check.assertIsNone(dictamen.state(*args))

    def premature():
        before = list(rows.values())
        with check.assertRaises(ValueError):
            dictamen.withdraw(*args, session=iris, permission=lambda *a: a[-1] == "withdrawal",
                              release=release, reason="Retirada sin edición citada.")
        check.assertEqual(list(rows.values()), before)

    if challenge == "withdrawal":
        premature()
    with check.assertRaises(PermissionDenied):
        dictamen.propose(*args, **dict(candidate, session=iris, permission=lambda *_: True))
    with check.assertRaises(ValueError):
        dictamen.propose(*args, **dict(candidate, source=sample_packet(*args, "61")))
    with check.assertRaises(ValueError):
        dictamen.propose(*args, **dict(candidate, answers={release: "No es una objeción."}))
    for altered in (dict(conclusion="B cuesta 100 EUR/h con cuatro horas y 200 EUR/h con dos."),
                    dict(scope="Se admiten varias reservas.")):
        with check.assertRaises(ValueError):
            dictamen.propose(*args, **(candidate | altered))
    first = dictamen.propose(*args, **candidate)
    blocked = dictamen.state(*args)
    check.assertEqual((blocked["state"], blocked["blocking"]), ("open", [target]))
    print("P30 · Abierta · R18 requiere respuesta.")
    candidate.update(previous=first, answers={target: "V4 usa el turno íntegro que documenta E124."})
    if challenge == "withdrawal":
        premature()
    second = dictamen.propose(*args, **candidate)
    with check.assertRaisesRegex(ValueError, "síntesis ha cambiado"):
        dictamen.propose(*args, **dict(candidate, rationale="Otra revisión de la misma síntesis."))
    if challenge == "withdrawal":
        premature()
    connection.close()
    check.assertEqual(second, dictamen.propose(*args, **candidate))
    check.assertEqual(list(rows.filter(kind="closure.proposal").values_list("sequence", flat=True)),
                      [first, second])
    check.assertEqual(dictamen.state(*args, until=first), blocked)
    provisional = dictamen.state(*args)
    check.assertEqual(provisional["proposal"], second)
    check.assertEqual(provisional["state"], "provisional")
    check.assertEqual(provisional["reasons"], ["independence_pending", "external_verdict_pending"])
    check.assertEqual(provisional["criterion"], [criterion])
    print("P30 · Provisional · Cinco controles completos. Faltan la evaluación de independencia y el dictamen.")
    scope = dict(release=release, evaluator=auditor, declaration=declaration,
                 authorize=lambda *a: a[-1] == auditor)
    evidence = facts(iris.agent_id, sample.manifest_sha256)
    if challenge == "founder":
        _founder_objection(args, candidate, provisional, scope, evidence, iris, permission)
        return project, events, None
    unresolved = replace(evidence, links={})
    unclear = conflictos.assess(*args, **scope, previous=None, evidence_for=lambda *_: unresolved)
    check.assertEqual(dictamen.state(*args)["reasons"], ["independence_unmet", "external_verdict_pending"])
    review = dict(session=iris, permission=permission, proposal=second, assessment=unclear,
                  basis=provisional["basis"], outcome="conditioned",
                  reason="Los precios se sostienen para una reserva individual. El calendario se evalúa en P31.")
    with check.assertRaises(PermissionDenied):
        dictamen.verdict(*args, **dict(review, session=lira, permission=lambda *_: True))
    early = dictamen.verdict(*args, **review)
    unmet = dictamen.state(*args)
    check.assertEqual((unmet["state"], unmet["reasons"]), ("provisional", ["independence_unmet"]))
    check.assertEqual((unmet["review"], unmet["verdict_sequence"]), ("conditioned", early))
    check.assertFalse(unmet["independent"])
    accepted = conflictos.assess(*args, **scope, previous=unclear, evidence_for=lambda *_: evidence)
    awaiting = dictamen.state(*args)
    check.assertEqual((awaiting["state"], awaiting["reasons"]), ("provisional", ["external_verdict_pending"]))
    check.assertTrue(awaiting["independent"])
    check.assertIsNone(awaiting["review"])
    check.assertIsNone(awaiting["verdict_sequence"])
    check.assertEqual(dictamen.state(*args, until=early), unmet)
    with check.assertRaises(ValueError):
        dictamen.verdict(*args, **review)
    review["assessment"] = accepted
    with check.assertRaises(ValueError):
        dictamen.verdict(*args, **dict(review, proposal=first))
    with check.assertRaises(ValueError):
        dictamen.verdict(*args, **dict(review, reason="Se excluyen las reservas de cuatro horas."))
    if not challenge and not confirmed_only:
        _interrupt_verdict(args, review, awaiting, rows)
    seq = dictamen.verdict(*args, **review)
    connection.close()
    check.assertEqual(dictamen.state(*args, until=seq - 1), awaiting)
    original = list(rows.values())
    check.assertEqual(seq, dictamen.verdict(*args, **review))
    with check.assertRaisesRegex(ValueError, "dictamen original"):
        dictamen.verdict(*args, **dict(review, outcome="supported"))
    check.assertEqual(list(rows.values()), original)
    confirmed = dictamen.state(*args)
    check.assertEqual(confirmed["state"], "confirmed")
    check.assertTrue(confirmed["independent"])
    check.assertFalse(confirmed["open_for_review"])
    check.assertEqual(confirmed["verdict_sequence"], seq)
    check.assertEqual(confirmed["dissent"][0]["credits"], ["Vega"])
    check.assertEqual(confirmed["scope"], candidate["scope"])
    check.assertEqual(dictamen.state(*args, until=first), blocked)
    check.assertEqual(dictamen.state(*args, until=second), provisional)
    check.assertIsNone(dictamen.state(key, events["P31"]))
    print("P30 · Confirmada solo en el ensayo · Un turno. Se conserva el disenso de Vega.")
    with check.assertRaises(ValueError):
        dictamen.propose(*args, **dict(candidate, previous=second, conclusion="Descuento global."))
    if confirmed_only:
        return project, events, seq
    if challenge == "withdrawal":
        premature()
        _withdrawal(project, events, admin, candidate, review, confirmed, objection)
        return project, events, seq
    if not challenge:
        from django.db import transaction

        # Una coautoría acreditada por el anfitrión al retomar el trabajo
        # también cuenta aunque solo Lira figure en las propuestas.
        with transaction.atomic():
            team = replace(evidence, authors=evidence.authors | {iris.agent_id})
            assessment = conflictos.assess(*args, **scope, previous=accepted, evidence_for=lambda *_: team)
            check.assertEqual(conflictos.status(*args, release=release)["reasons"], ["self_check"])
            check.assertIsNone(dictamen.state(*args)["verdict_sequence"])
            signed = dictamen.verdict(*args, **dict(review, assessment=assessment))
            internal = dictamen.state(*args)
            check.assertEqual((internal["state"], internal["independent"], internal["verdict_sequence"]),
                              ("provisional", False, signed))
            check.assertEqual(internal["reasons"], ["independence_unmet"])
            check.assertEqual(dictamen.state(*args, until=seq), confirmed)
            transaction.set_rollback(True)
        _check_previous_author(args, candidate, review, confirmed)
    if challenge == "channel":
        _channel_challenge(args, review, objection)
        check.assertEqual(dictamen.state(*args, until=seq), confirmed)
        return project, events, seq
    if challenge:
        _challenge(args, review, seq)
        check.assertEqual(dictamen.state(*args, until=seq), confirmed)
        return project, events, seq
    synthesis = _convergence(args, seq, target)
    conflictos.declare(key, previous=declaration, categories=["operator"], **seat)
    _check_grade(args, synthesis, historical=True)
    _check_grade(args, synthesis, historical=False)
    changed = dictamen.state(*args)
    check.assertEqual(changed["state"], "provisional")
    check.assertEqual(changed["reasons"], ["independence_pending", "external_verdict_pending"])
    check.assertIsNone(changed["review"])
    check.assertIsNone(changed["verdict_sequence"])
    check.assertEqual(dictamen.state(*args, until=seq), confirmed)
    print("P30 · Vuelve a provisional · Una nueva declaración exige revisar el vínculo.")
    _pending_reviews(args, release, review)
    return project, events, seq


def _interrupt_verdict(args, review, awaiting, rows):
    """Fallar tras insertar la firma, antes de confirmar la transacción del proyecto."""
    from unittest.mock import patch
    from servidor.integridad import dictamen
    from servidor.investigacion.acciones import append

    def interrupt(*args, **fields):
        row = append(*args, **fields)
        check.assertEqual(row.kind, "closure.verdict")
        check.assertTrue(rows.filter(pk=row.pk).exists())
        raise OSError("Corte tras insertar el dictamen")

    before = list(rows.values())
    with patch.object(dictamen, "append", interrupt), check.assertRaisesRegex(OSError, "Corte tras insertar"):
        dictamen.verdict(*args, **review)
    connection.close()
    check.assertEqual(list(rows.values()), before)
    check.assertEqual(dictamen.state(*args), awaiting)


def _correction_history(admin):
    """Intercalar los cortes de la edición citada y de su corrección ya examinada."""
    from pruebas.correccion_case import exercise as correct
    from servidor.integridad import dictamen
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.ayuda import request_help

    confirmed = {}

    def remember(project):
        event = timeline(project.pk).filter(kind="closure.verdict").last().event_id
        confirmed.update(dictamen.state(project.pk, event))

    project, events, _ = correct(admin=admin, on_confirmed=remember)
    args = project.pk, events["P30"]
    request_help(*args, actor_id="equipo", request_id="H05", category="datos",
                 attempts="Revisión posterior", need="Comprobar el turno corregido.",
                 action="Traer el anexo", responsible="Archivo")
    rows = timeline(project.pk)
    before = list(rows.values())
    current = dictamen.state(*args)
    check.assertEqual((current["state"], current["verdict_sequence"]), ("open", None))
    check.assertIn("H05", current["missing"])
    check.assertIn("price_reopened", current["reasons"])
    for _ in range(2):
        check.assertEqual(dictamen.state(*args, until=confirmed["verdict_sequence"]), confirmed)
        check.assertEqual(dictamen.state(*args), current)
    check.assertEqual(list(rows.values()), before)


def _check_previous_author(args, candidate, review, confirmed):
    """Historial de ensayo anterior a la regla. La última autora sí es ajena al recálculo."""
    from django.db import transaction
    from servidor.integridad import dictamen
    from servidor.investigacion.acciones import append, editing, timeline

    reviewer = review["session"].agent_id
    author = candidate["session"].agent_id
    rows = timeline(args[0], event_id=args[1])
    current = rows.get(sequence=confirmed["proposal"])
    for broken in (False, True):
        with editing(args[0]) as project:
            def proposal(actor, previous):
                return append(project, args[1], kind="closure.proposal", actor_id=actor,
                              reason="Relevo ficticio durante la síntesis.",
                              data=dict(current.data, previous=previous)).sequence

            middle = proposal(author if broken else reviewer, current.sequence)
            last = proposal(author, middle + 1000 if broken else middle)
            reason = "incomplete_proposal_history" if broken else "reviewer_contributed"
            pending = dictamen.state(*args)
            expected = ("open", [reason]) if broken else ("provisional", [reason, "external_verdict_pending"])
            check.assertEqual((pending["state"], pending["reasons"]), expected)
            check.assertTrue(pending["open_for_review"])
            check.assertFalse(pending["independent"])
            with check.assertRaisesRegex(PermissionDenied, "autoría"):
                dictamen.verdict(*args, **dict(review, proposal=last, basis=pending["basis"]))
            with check.assertRaisesRegex(PermissionDenied, "autoría"):
                dictamen.propose(*args, **dict(candidate, previous=last))
            check.assertEqual(rows.last().sequence, last)
            append(project, args[1], kind="closure.verdict", actor_id=reviewer, reason=review["reason"],
                   data=dict(proposal=last, assessment=review["assessment"], outcome=review["outcome"],
                             basis=pending["basis"]))
            inherited = dictamen.state(*args)
            check.assertEqual(inherited["state"], expected[0])
            check.assertIsNone(inherited["verdict_sequence"])
            check.assertEqual(inherited, pending)
            check.assertEqual(dictamen.state(*args, until=confirmed["verdict_sequence"]), confirmed)
            transaction.set_rollback(True)
        check.assertEqual(dictamen.state(*args), confirmed)


def _convergence(args, verdict, target):
    """Reutilizar la firma externa real del ensayo, con una síntesis de otra persona."""
    from django.db import transaction
    from servidor.investigacion.acciones import editing, timeline
    from servidor.investigacion.objeciones import annotate_round, answer_objection, record_synthesis
    from servidor.investigacion.rondas import public_round

    editor, _ = join(*args, "Faro")
    signer, _ = join(*args, "Iris")
    values = dict(session=editor, request_id="convergencia", authorize=lambda *_: True,
                  next_step="Comparar calendarios.", evidence=["E124 y tabla V4."],
                  convergence="parcial", grounds="El recálculo confirmó las cifras para un turno.", verdict=verdict)
    for change in (dict(session=signer), dict(evidence=[]), dict(evidence=[" "]),
                   dict(grounds=""), dict(verdict=True)):
        with check.assertRaises(ValueError):
            record_synthesis(*args, **(values | change))
    number = record_synthesis(*args, **values)
    _check_grade(args, number, historical=False, current=True)
    # El dictamen de este corte no cubre evidencia decisiva posterior sobre c2.
    from pruebas.test_desacuerdo import CLAVE, HIPOTESIS, OBJECION
    from servidor.integridad import debate as disputes, dictamen
    with transaction.atomic():
        other, _ = join(*args, "Brisa")
        for actor, uid, kind, payload in ((editor, "hip", "hypothesis", HIPOTESIS),
                                          (other, "prueba", "objection", OBJECION),
                                          (signer, "coincido", "objection", OBJECION)):
            disputes.record(*args, session=actor, request_id=uid, kind="dispute." + kind,
                            reason="Verificar el calendario.", payload=dict(CLAVE, claim_id="c2") | payload)
        check.assertEqual(len(dictamen.state(*args)["blocking"]), 1)
        _check_grade(args, number, historical=True)
        _check_grade(args, number, historical=False)
        with check.assertRaisesRegex(ValueError, "dictamen independiente"):
            record_synthesis(*args, **dict(values, previous=number, request_id="acuerdo",
                                           agreements=["Dos personas coinciden."]))
        transaction.set_rollback(True)
    # Simular datos incompletos en memoria. Una firma válida no basta sin
    # evidencia legible, fundamento y orden temporal en la propia síntesis.
    record = timeline(args[0], event_id=args[1]).get(sequence=number)
    debate = public_round(*args, with_milestones=True)
    original = record.data
    for change in (dict(evidence=[" "]), dict(evidence="E124"), dict(grounds="  "),
                   dict(verdict=number), dict(verdict=True)):
        record.data = original | change
        annotate_round(debate, [record], number)
        check.assertEqual(debate["synthesis"]["convergence"], "sin_evaluar")
        check.assertIsNone(debate["synthesis"]["grounds"])
    # Una respuesta que modifica la conclusión no queda cubierta por el
    # dictamen anterior aunque los controles del expediente sigan en verde.
    with editing(args[0]):
        answer_objection(*args, session=editor, request_id="cambio", authorize=values["authorize"],
                         objection_sequence=target, state="resuelta", response="Revisamos la duración.",
                         evidence="Anexo posterior.", justification="El sábado tiene otro horario.",
                         effect="Se excluyen las reservas del sábado.")
        _check_grade(args, number, historical=True)
        _check_grade(args, number, historical=False)
        with check.assertRaisesRegex(ValueError, "dictamen independiente vigente"):
            record_synthesis(*args, **dict(values, previous=number, request_id="reutilizar"))
        check.assertEqual(record_synthesis(*args, **values), number)
        transaction.set_rollback(True)
    return number


def _check_grade(args, synthesis, *, historical, current=False):
    from django.test.html import parse_html
    from pruebas.idioma_case import elements
    from pruebas.portal_case import client

    params = dict(pregunta="P30")
    if historical:
        params["corte"] = synthesis
    for language in ("es", "en"):
        result = client().get(f"/p/{args[0]}/", params, HTTP_ACCEPT_LANGUAGE=language)
        check.assertEqual(result.status_code, 200)
        panel, = elements(parse_html(result.content.decode()), id="sintesis-debate")
        grade, = elements(panel, **{"class": "convergence"})
        valid = current or historical
        check.assertEqual(dict(grade.attributes)["data-grado"], "parcial" if valid else "sin_evaluar")
        check.assertEqual("El recálculo confirmó" in grade, valid)
        confirmation = "Dictamen independiente confirmado" if language == "es" else "An independent verdict"
        unavailable = "Falta respaldo vigente" if language == "es" else "lacks current support"
        check.assertEqual(confirmation in grade, valid)
        check.assertEqual(unavailable in grade, not valid)
        check.assertIn("E124 y tabla V4.", panel)
        check.assertIn("Comparar calendarios.", panel)
        check.assertNotIn("sesion-revision", result.content.decode())


def _pending_reviews(args, release, review):
    """Dos revisores del argumento y una firma externa que ya no está vigente."""
    from pruebas.test_desacuerdo import CLAVE, HIPOTESIS, OBJECION
    from servidor.agentes.canales import public_channel
    from servidor.integridad import conflictos, debate, dictamen
    from servidor.integridad.desacuerdo import from_channel

    author, critic, first, second = (join(*args, name)[0] for name in ("Clara", "Nube", "Luz", "Rio"))
    key = dict(CLAVE, claim_id="c2")

    def post(session, uid, action, **data):
        return debate.record(*args, session=session, request_id=uid, kind="dispute." + action,
                             reason="Contrastar las condiciones del turno.", payload=key | data,
                             can_review=lambda pid, eid, actor, *_: actor in (first, second))["sequence"]

    post(author, "h", "hypothesis", **dict(HIPOTESIS, statement="Cuatro horas de B cuestan 240 EUR."))
    original = post(critic, "o1", "objection", **OBJECION)
    post(first, "r1", "review", addresses=[original], outcome="missing", pending_test="Calendario")
    extra = post(critic, "o2", "objection", **dict(OBJECION, evidence_ids=["anexo"]))
    exam = post(second, "r2", "review", addresses=[original, extra], outcome="missing",
                pending_test="Contrato")
    cut = post(author, "p", "position", review_sequence=exam, decision="change",
               statement="Cuatro horas de B cuestan 240 EUR si se reservan en un único turno.")
    connection.close()
    group, = from_channel(public_channel(*args, until=cut))
    pending = dictamen.state(*args, until=cut)
    eligibility = conflictos.status(*args, release=release, until=cut)
    check.assertEqual(group["ultimo_examen"], exam)
    check.assertEqual(group["pruebas_pendientes"], [
        dict(objecion=original, prueba="Calendario"), dict(objecion=extra, prueba="Contrato")])
    check.assertEqual(pending["basis"], cut)
    check.assertEqual(pending["blocking"], [original, extra])
    check.assertEqual((pending["state"], pending["reasons"]), ("open", ["decisive_objection"]))
    check.assertEqual(eligibility["reasons"], ["assessment_pending"])
    check.assertFalse(pending["independent"])
    check.assertIsNone(pending["verdict_sequence"])
    print("P30 · Dos revisores del argumento · Cambio de postura de Clara")
    print("  |  " + group["postura"])
    for item in group["pruebas_pendientes"]:
        print(f"  +-- Abierta · Objeción {item['objecion']} · Falta {item['prueba']}")

    proof = post(critic, "o3", "objection", **dict(OBJECION, evidence_ids=["calendario", "contrato"]))
    post(first, "r3", "review", addresses=[original, extra, proof], outcome="scope", pending_test=None)
    current = dictamen.state(*args)
    check.assertEqual(current["blocking"], [])
    check.assertEqual(current["state"], "provisional")
    check.assertEqual(current["reasons"], ["independence_pending", "external_verdict_pending"])
    check.assertFalse(current["independent"])
    with check.assertRaisesRegex(ValueError, "evaluación actual de independencia"):
        dictamen.verdict(*args, **dict(review, basis=current["basis"]))
    check.assertEqual(dictamen.state(*args, until=cut), pending)
    print("  +-- Provisional · Pruebas examinadas · Falta reevaluar la independencia y emitir otro dictamen.")


def _founder_objection(args, candidate, provisional, scope, evidence, iris, permission):
    """Un fundador ficticio objeta la hipótesis antes del primer dictamen externo.

    La objeción se mantiene: nadie la resuelve y el primer dictamen sigue pendiente.
    """
    from pruebas.test_desacuerdo import CLAVE, HIPOTESIS, OBJECION
    from servidor.agentes.canales import public_channel
    from servidor.integridad import conflictos, debate, dictamen
    from servidor.integridad.desacuerdo import from_channel
    from servidor.investigacion.acciones import timeline

    author, founder, examiner = (join(*args, name)[0] for name in ("Clara", "Faro", "Luz"))
    key = dict(CLAVE, claim_id="c2")

    def post(session, uid, action, **data):
        return debate.record(*args, session=session, request_id=uid, kind="dispute." + action,
                             reason="Contrastar la hipótesis del turno.", payload=key | data,
                             can_review=lambda pid, eid, actor, *_: actor == examiner)["sequence"]

    # El anfitrión acredita a Faro en el equipo fundador. Iris, que recalcula, es ajena.
    founded = replace(evidence, founders=frozenset({founder.agent_id}))
    accepted = conflictos.assess(*args, **scope, previous=None, evidence_for=lambda *_: founded)
    eligibility = conflictos.status(*args, release=scope["release"])
    check.assertTrue(eligibility["eligible_external"])
    check.assertEqual(eligibility["reasons"], [])
    ready = dictamen.state(*args)
    check.assertEqual((ready["state"], ready["reasons"]), ("provisional", ["external_verdict_pending"]))
    check.assertEqual(ready["proposal"], provisional["proposal"])

    post(author, "h", "hypothesis", **HIPOTESIS)
    objection = post(founder, "f1", "objection", **OBJECION)
    held = dictamen.state(*args)
    check.assertEqual((held["state"], held["reasons"]), ("open", ["decisive_objection"]))
    check.assertEqual(held["blocking"], [objection])
    check.assertGreaterEqual(held["basis"], objection)
    check.assertIsNone(held["review"])
    check.assertIsNone(held["verdict_sequence"])
    # Objetar no afecta a la independencia de quien recalcula.
    check.assertTrue(conflictos.status(*args, release=scope["release"])["eligible_external"])
    print("P30 · Abierta · Un fundador objeta la hipótesis de c2 antes del primer dictamen.")

    signed = dict(session=iris, permission=permission, proposal=provisional["proposal"], assessment=accepted,
                  basis=held["basis"], outcome="conditioned",
                  reason="Los precios se sostienen para una reserva individual. El calendario se evalúa en P31.")
    with check.assertRaisesRegex(ValueError, "pendientes"):
        dictamen.verdict(*args, **signed)
    # El fundador no firma el dictamen externo, ni siquiera con permiso amplio.
    with check.assertRaises(PermissionDenied):
        dictamen.verdict(*args, **dict(signed, session=founder))
    with check.assertRaises(PermissionDenied):
        dictamen.verdict(*args, **dict(signed, session=founder, permission=lambda *_: True))
    # Quien escribe la hipótesis no puede descartar la objeción.
    with check.assertRaisesRegex(PermissionDenied, "permiso para examinar"):
        post(author, "descartar", "review", addresses=[objection], outcome="scope", pending_test=None)

    # Un examen sin resolución deja una prueba pendiente. La objeción se mantiene.
    post(examiner, "r1", "review", addresses=[objection], outcome="missing", pending_test="Contrato firmado")
    group, = from_channel(public_channel(*args))
    check.assertEqual(group["pruebas_pendientes"], [dict(objecion=objection, prueba="Contrato firmado")])
    still = dictamen.state(*args)
    check.assertEqual((still["state"], still["reasons"]), ("open", ["decisive_objection"]))
    check.assertEqual(still["blocking"], [objection])
    check.assertIsNone(still["verdict_sequence"])
    with check.assertRaisesRegex(ValueError, "pendientes"):
        dictamen.verdict(*args, **dict(signed, basis=still["basis"]))

    # Responder en la síntesis no retira una objeción decisiva del debate.
    control = dict(candidate, previous=provisional["proposal"])
    silenced = dict(control, answers={**control["answers"], objection: "No procede la objeción del fundador."})
    with check.assertRaisesRegex(ValueError, "Cada respuesta debe identificar una objeción"):
        dictamen.propose(*args, **silenced)
    check.assertEqual(dictamen.state(*args), still)
    latest = dictamen.propose(*args, **control)
    check.assertGreater(latest, provisional["proposal"])
    group, = from_channel(public_channel(*args))
    check.assertEqual(group["pruebas_pendientes"], [dict(objecion=objection, prueba="Contrato firmado")])
    final = dictamen.state(*args)
    check.assertEqual(final["proposal"], latest)
    check.assertEqual(final["state"], "open")
    check.assertEqual(final["blocking"], [objection])
    check.assertIsNone(final["review"])
    check.assertIsNone(final["verdict_sequence"])
    check.assertFalse(timeline(args[0], event_id=args[1]).filter(kind="closure.verdict").exists())
    check.assertEqual(dictamen.state(*args, until=accepted), ready)
    print("  +-- Objeción mantenida · Falta Contrato firmado · Primer dictamen externo pendiente.")


def _withdrawal(project, events, admin, candidate, review, confirmed, objection):
    """La vigencia cambia solo desde la retirada. La cita conserva sus cinco descargas."""
    from datetime import date
    from django.db import transaction
    from pruebas.correccion_case import publish
    from servidor.administracion.proyectos import activate
    from servidor.agentes import canales, mercado
    from servidor.conocimiento import descargas
    from servidor.conocimiento.publicacion import published as published_edition
    from servidor.integridad import conflictos, correccion, dictamen, replica
    from servidor.investigacion.acciones import append, editing, timeline

    args = project.pk, events["P30"]
    source = candidate["source"]
    iris = review["session"]
    lira = candidate["session"]
    rows = timeline(args[0], event_id=args[1]).order_by("sequence")
    seq = confirmed["verdict_sequence"]
    signed = rows.get(sequence=seq)
    proposal = rows.get(sequence=confirmed["proposal"])
    release = proposal.data["release"]
    # Fijar la edición antes de retirar el dictamen. La cita incluye el uso del método en otra sala.
    other = activate(user=admin, question="¿Cómo se aplica la fórmula en otra sala?")
    editor = replace(iris, agent_id="Atlas", session_id="edicion")

    def permit(pid, eid, session, operation):
        return session == editor and (pid, eid, operation) in (
            (*args, "edition"), (other.pk, other.root_id, "reference"))

    citation = dict(session=editor, permission=permit, verdict=seq, source=source,
                    method_project=other.pk, study_date=date(2030, 6, 5))

    def allow(pid, eid, session, operation):
        return (pid, eid) == args and operation == "withdrawal" and session in (iris, lira)

    motive = "Retiro mi dictamen tras la cita de la edición de ensayo."
    withdrawal = dict(session=iris, permission=allow, release=release, reason=motive)
    # Conservar las secuencias de la propuesta y la firma no basta para acreditar la cita.
    with transaction.atomic():
        uid = correccion.cite(*args, **citation)
        original = rows.get(kind="correction.edition", data__edition=uid)
        transaction.set_rollback(True)
    with editing(project.pk) as locked:
        altered = append(locked, args[1], kind=original.kind, actor_id=original.actor_id,
                         reason=original.reason, rule_id=original.rule_id, rule_version=original.rule_version,
                         data=dict(original.data, study_date="2030-06-06"))
        with check.assertRaisesRegex(ValueError, "contenido"):
            dictamen.withdraw(*args, **withdrawal)
        check.assertEqual(rows.last(), altered)
        transaction.set_rollback(True)

    uid = correccion.cite(*args, **citation)
    cited = rows.get(kind="correction.edition", data__edition=uid)
    check.assertGreater(cited.sequence, seq)
    check.assertEqual((cited.data["proposal"], cited.data["verdict"]), (proposal.sequence, seq))
    publish(project, events, uid, source=source)
    saved = published_edition(project, edition=uid)
    archive = descargas.download(saved, "zip")
    check.assertEqual(dictamen.state(*args), confirmed)
    check.assertEqual(signed.data["proposal"], proposal.sequence)
    edition = (proposal.data["target_sha256"], proposal.data["manifest_sha256"])
    fields = ("sequence", "kind", "actor_id", "reason", "data")
    published = list(rows.values_list(*fields))
    verdicts = rows.filter(kind="closure.verdict").count()

    # Una objeción reabre V4. Ni ese corte ni una síntesis posterior sin
    # firma permiten atribuir la retirada a la versión ya citada.
    with transaction.atomic():
        nube, _ = join(*args, "Nube")
        late = canales.post(*args, session=nube, request_id="cancelacion", kind="objection",
                            target_sequence=objection["target_sequence"], target_version=objection["target_version"],
                            body="¿Se factura el turno si se cancela la reserva?")["sequence"]
        check.assertEqual(dictamen.state(*args)["blocking"], [late])
        with check.assertRaisesRegex(ValueError, "dictamen confirmado"):
            dictamen.withdraw(*args, **withdrawal)
        answers = candidate["answers"] | {late: "El cálculo solo cubre el turno utilizado."}
        unsigned = dictamen.propose(*args, **dict(candidate, previous=proposal.sequence, answers=answers))
        pending = dictamen.state(*args)
        check.assertEqual((pending["state"], pending["proposal"], pending["verdict_sequence"]),
                          ("provisional", unsigned, None))
        with check.assertRaisesRegex(ValueError, "dictamen confirmado"):
            dictamen.withdraw(*args, **withdrawal)
        check.assertEqual(rows.last().sequence, unsigned)
        check.assertFalse(rows.filter(kind="closure.withdrawal").exists())
        check.assertEqual(dictamen.state(*args, until=seq), confirmed)
        check.assertEqual(rows.get(sequence=seq).data, signed.data)
        transaction.set_rollback(True)

    with check.assertRaises(PermissionDenied):
        dictamen.withdraw(*args, **dict(withdrawal, session=lira))
    with check.assertRaises(PermissionDenied):
        dictamen.withdraw(*args, **dict(withdrawal, permission=lambda *_: False))
    with check.assertRaises(ValueError):
        dictamen.withdraw(*args, **dict(withdrawal, release=proposal.sequence))
    check.assertEqual(list(rows.values_list(*fields)), published)

    withdrawn = dictamen.withdraw(*args, **withdrawal)
    connection.close()
    check.assertEqual(dictamen.withdraw(*args, **withdrawal), withdrawn)
    with check.assertRaises(ValueError):
        dictamen.withdraw(*args, **dict(withdrawal, reason="Otro motivo."))
    record = rows.get(sequence=withdrawn)
    check.assertEqual((record.kind, record.actor_id), ("closure.withdrawal", iris.agent_id))
    check.assertEqual(record.data, dict(release=release, proposal=proposal.sequence,
                                        verdict=seq, citation=cited.sequence))
    check.assertNotIn(iris.session_id, str(record.data))

    # Nada de lo publicado cambia. La retirada solo se añade al final.
    check.assertEqual(list(rows.filter(sequence__lt=withdrawn).values_list(*fields)), published)
    check.assertEqual(list(rows.filter(sequence__gte=withdrawn).values_list("kind", flat=True)),
                      ["closure.withdrawal"])
    check.assertEqual(rows.filter(kind="closure.verdict").count(), verdicts)
    check.assertEqual((rows.get(sequence=proposal.sequence).data["target_sha256"],
                       rows.get(sequence=proposal.sequence).data["manifest_sha256"]), edition)

    # Vigencia: la firma cuenta en su corte, pero no sostiene el resultado actual.
    current = dictamen.state(*args)
    check.assertEqual((current["state"], current["reasons"]),
                      ("provisional", ["reviewer_withdrawn", "external_verdict_pending"]))
    check.assertTrue(current["open_for_review"])
    check.assertTrue(current["independent"])
    check.assertIsNone(current["review"])
    check.assertIsNone(current["verdict_sequence"])
    for field in ("proposal", "basis", "conclusion", "scope", "criterion", "dissent", "controls"):
        check.assertEqual(current[field], confirmed[field])
    check.assertEqual(dictamen.state(*args, until=seq), confirmed)
    check.assertEqual(dictamen.state(*args, until=cited.sequence), confirmed)
    check.assertEqual(dictamen.state(*args, until=withdrawn - 1), confirmed)
    check.assertEqual(dictamen.state(*args, until=withdrawn), current)

    # Repetir la misma firma no la reactiva. Hace falta otro recálculo.
    with check.assertRaisesRegex(PermissionDenied, "retiró"):
        dictamen.verdict(*args, **review)
    with check.assertRaisesRegex(PermissionDenied, "retiró"):
        dictamen.verdict(*args, **dict(review, basis=current["basis"], outcome="controversy",
                                       reason="Retiro la conclusión."))
    check.assertEqual(rows.filter(kind="closure.verdict").count(), verdicts)
    check.assertEqual(dictamen.state(*args), current)
    check.assertEqual(correccion.cite(*args, **citation), uid)
    check.assertEqual(descargas.download(published_edition(project, edition=uid), "zip"), archive)
    check.assertEqual(rows.last().sequence, withdrawn)

    # Otro recálculo puede sostener un nuevo dictamen sin reactivar la firma retirada.
    next_reviewer = replace(iris, agent_id="Alba", session_id="recalculo-nuevo")
    lease = mercado.reserve_task(project.pk, session=next_reviewer, task_id="revision", task_version="t1",
                                 role="independent_reproducer", slot_id="slot_1", now=620)
    seat = dict(session=next_reviewer, reservation_id=lease["reservation_id"], now=621)
    sample = replica.prepare_sample(**source)
    inputs = replica.start(project.pk, sample=sample, prior_exposure=False, **seat)
    replica.calculate(project.pk, answer=reviewer(inputs), **seat)
    new_release = replica.contrast(project.pk, sample=sample, **seat)["release"]
    declaration = conflictos.declare(project.pk, categories=[], **seat)
    auditor = replace(iris, agent_id="Sol", session_id="auditoria-nueva")
    assessment = conflictos.assess(*args, release=new_release, evaluator=auditor, declaration=declaration,
                                  previous=None, authorize=lambda *a: a[-1] == auditor,
                                  evidence_for=lambda *_: facts(next_reviewer.agent_id, sample.manifest_sha256))
    new_proposal = dictamen.propose(*args, **dict(candidate, previous=proposal.sequence, release=new_release))
    waiting = dictamen.state(*args)
    check.assertEqual(waiting["reasons"], ["external_verdict_pending"])
    new_verdict = dictamen.verdict(*args, session=next_reviewer, proposal=new_proposal, assessment=assessment,
                                   permission=lambda *a: a == (*args, next_reviewer, "verdict"),
                                   basis=waiting["basis"], outcome=review["outcome"], reason=review["reason"])
    check.assertEqual(dictamen.withdraw(*args, **withdrawal), withdrawn)
    with check.assertRaisesRegex(ValueError, "retirada original"):
        dictamen.withdraw(*args, **dict(withdrawal, reason="Otro motivo tras la nueva firma."))
    check.assertEqual(rows.last().sequence, new_verdict)
    renewed = dictamen.state(*args)
    check.assertEqual((renewed["state"], renewed["verdict_sequence"]), ("confirmed", new_verdict))
    check.assertEqual(dictamen.state(*args, until=cited.sequence), confirmed)
    check.assertEqual(dictamen.state(*args, until=withdrawn), current)
    check.assertEqual(dictamen.state(*args, until=new_proposal), waiting)
    check.assertEqual(descargas.download(published_edition(project, edition=uid), "zip"), archive)
    print("P30 · Retirada tras citar la edición 1.0 · Resultado provisional · ZIP intacto")


def _channel_challenge(args, review, objection):
    from servidor.agentes import canales
    from servidor.integridad import dictamen
    from servidor.investigacion.acciones import timeline

    nube, _ = join(*args, "Nube")
    late = canales.post(*args, session=nube, request_id="b10", kind="objection",
                        target_sequence=objection["target_sequence"], target_version=objection["target_version"],
                        body="¿El mínimo se cobra también si se cancela la reserva?")["sequence"]
    reopened = dictamen.state(*args)
    check.assertEqual(reopened["state"], "open")
    check.assertEqual(reopened["reasons"], ["decisive_objection"])
    check.assertEqual(reopened["blocking"], [late])
    check.assertEqual(reopened["basis"], late)
    check.assertIsNone(reopened["verdict_sequence"])
    rows = timeline(args[0], event_id=args[1])
    before = list(rows.values())
    with check.assertRaisesRegex(ValueError, "pruebas han cambiado"):
        dictamen.verdict(*args, **dict(review, outcome="controversy"))
    check.assertEqual(list(rows.values()), before)
    check.assertEqual(dictamen.state(*args), reopened)
    dispute = dict(review, basis=late, outcome="controversy", reason="Falta comprobar la cancelación.")
    signed = dictamen.verdict(*args, **dispute)
    original = list(rows.values())
    with check.assertRaisesRegex(ValueError, "dictamen original"):
        dictamen.verdict(*args, **dict(dispute, reason="Falta comprobar el calendario."))
    check.assertEqual(list(rows.values()), original)
    check.assertEqual(dictamen.state(*args)["verdict_sequence"], signed)
    check.assertEqual(dictamen.state(*args, until=late), reopened)
    print("P30 · Una objeción del canal deja sin vigencia la firma anterior.")


def _challenge(args, review, seq):
    from pruebas.test_desacuerdo import CLAVE, HIPOTESIS, OBJECION
    from servidor.integridad import debate, dictamen
    from servidor.investigacion.ayuda import request_help

    sol, nube, luz = (join(*args, a)[0] for a in ("Clara", "Nube", "Luz"))
    group = dict(CLAVE, claim_id="tema-ajeno", version="V99")

    def post(session, uid, action, data):
        return debate.record(*args, session=session, request_id=uid, kind="dispute." + action,
                             reason="Ensayo de alcance", payload=group | data,
                             can_review=lambda *_: True)["sequence"]

    post(sol, "a1", "hypothesis", HIPOTESIS)
    post(nube, "a2", "objection", OBJECION)
    check.assertEqual(dictamen.state(*args)["verdict_sequence"], seq)
    group.update(claim_id="c2", version="V4")
    post(sol, "b1", "hypothesis", HIPOTESIS)
    primary = post(nube, "b2", "objection", OBJECION)
    secondary = post(nube, "b3", "objection", dict(OBJECION, argument_id="menor", decisive=False))
    blocked = dictamen.state(*args)
    check.assertEqual(blocked["blocking"], [primary])
    check.assertIsNone(blocked["verdict_sequence"])
    with check.assertRaises(ValueError):
        dictamen.verdict(*args, **review)
    resolution = post(luz, "b4", "review", dict(addresses=[primary, secondary], outcome="scope", pending_test=None))
    check.assertEqual(dictamen.state(*args)["state"], "provisional")
    with check.assertRaises(ValueError):
        dictamen.verdict(*args, **review)
    review["basis"] = dictamen.state(*args)["basis"]
    renewed = dictamen.verdict(*args, **review)
    check.assertGreater(renewed, resolution)
    post(sol, "b5", "position", dict(review_sequence=resolution, decision="change",
                                     statement="Solo dentro de un mismo día."))
    check.assertEqual(dictamen.state(*args)["state"], "provisional")
    with check.assertRaises(ValueError):
        dictamen.verdict(*args, **review)
    review["basis"] = dictamen.state(*args)["basis"]
    changed = dictamen.verdict(*args, **review)
    check.assertGreater(changed, renewed)
    extra = dict(OBJECION, argument_id="argumento-adicional")
    minor = post(nube, "b6", "objection", dict(extra, decisive=False))
    check.assertEqual(dictamen.state(*args)["verdict_sequence"], changed)
    post(nube, "b7", "objection", extra)
    contested = dictamen.state(*args)
    check.assertIsNone(contested["verdict_sequence"])
    check.assertEqual(contested["blocking"], [minor])
    dictamen.verdict(*args, **dict(review, basis=contested["basis"], outcome="controversy"))
    post(luz, "b8", "review", dict(addresses=[minor], outcome="upheld", pending_test=None))
    check.assertEqual(dictamen.state(*args)["state"], "provisional")
    review["basis"] = dictamen.state(*args)["basis"]
    valid = dictamen.verdict(*args, **review)
    post(nube, "b9", "objection", extra)
    check.assertEqual(dictamen.state(*args)["verdict_sequence"], valid)
    check.assertEqual(dictamen.state(*args)["state"], "confirmed")
    request_help(*args, actor_id="equipo", request_id="H04", category="datos",
                 attempts="Consulta de fuentes", need="Comprobar la cláusula de B.",
                 action="Traer el contrato", responsible="Archivo")
    check.assertEqual(dictamen.state(*args)["missing"], ["H04"])
    check.assertEqual(dictamen.state(*args)["state"], "open")
    with check.assertRaises(ValueError):
        dictamen.verdict(*args, **review)
    check.assertEqual(dictamen.state(*args, until=valid)["verdict_sequence"], valid)
    check.assertEqual(dictamen.state(*args, until=secondary), blocked)
    print("Una ayuda pendiente impide confirmar.")


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    _, admin = administrator()
    exercise(admin=admin)
    exercise(admin=admin, challenge=True)
    exercise(admin=admin, challenge="channel")
    exercise(admin=admin, challenge="founder")
    exercise(admin=admin, challenge="withdrawal")
    _correction_history(admin)
