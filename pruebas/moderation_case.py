"""T018. Expedientes con actores simulados y un dictamen científico independiente."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
import sys
from unittest.mock import patch

from django.core.exceptions import PermissionDenied
from django.db import connection

from pruebas.portal_case import administrator, check, client, setup


def exercise():
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import AnonymousUser
    from servidor.administracion import moderacion as m
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.rondas import discuss, propose, public_round, reveal

    _, admin = administrator()
    visitor = AnonymousUser()
    staff = get_user_model().objects.create_user(username="auxiliar", is_staff=True)
    project = activate(user=admin, question="¿Qué conceptos incluye la tarifa?")
    pid, version = project.pk, project.root_id
    other = activate(user=admin, question="¿Qué tarifa se cobra por día?")
    first, second = m.MODERATORS
    author = m.PARTICIPANT
    proposal = dict(general_objective="Desglosar costes", specific_objectives=["Separar tasas"],
                    assumptions=[], sources=["Acta del consejo"])
    source = propose(pid, version, actor_id=author.actor_id, proposal=proposal)
    propose(pid, version, actor_id=first.actor_id, proposal=proposal)
    reveal(pid, version, actor_id="sistema", reason="Dos participantes")
    with editing(pid) as current:
        append(current, version, kind="science.verdict", actor_id="Revisor",
               reason="Dictamen científico ficticio", data={"status": "provisional"})
    records = timeline(pid)
    verdict = records.values().get(kind="science.verdict")
    alert = dict(target=source.sequence, reason="Posible interferencia", evidence="Prueba reservada")
    context = dict(reason="Examinadas ambas versiones", evidence="Acta de audiencia")
    now = datetime.now(UTC)
    measure = dict(**context, impact="Impedía publicar", recurrence="Sin antecedente documentado",
                   review_at=now + timedelta(days=2))

    def history(case):
        return records.filter(kind__startswith="moderation.", data__incident=case)

    def restricted(**options):
        return m.channel_restricted(pid, version, author.actor_id, **options)

    with check.assertRaises(ValueError):
        m.report(other.pk, version, **alert)
    with check.assertRaises(ValueError):
        m.report(pid, version, **dict(alert, target=verdict["sequence"]))
    with check.assertRaises(PermissionDenied):
        m.report(pid, version, reporter={"actor_id": first.actor_id}, **alert)
    check.assertFalse(records.filter(kind__startswith="moderation.").exists())
    routine = m.report(pid, version, **alert).sequence
    recusal, assignment = history(routine)
    check.assertEqual((recusal.kind, recusal.data["moderator"]), ("moderation.recused", first.actor_id))
    check.assertEqual(assignment.data["moderator"], second.actor_id)
    for impostor in (first, author, m.TrialAgent(second.actor_id), second.actor_id):
        with check.assertRaises(PermissionDenied):
            m.review(pid, routine, moderator=impostor, **context)
    with check.assertRaises(ValueError):
        m.measure(pid, routine, user=admin, **measure)
    closed = m.review(pid, routine, moderator=second, **context)
    check.assertEqual((closed.kind, closed.actor_id), ("moderation.closed", second.actor_id))
    check.assertFalse(restricted())

    # La participación posterior a la asignación obliga a repetir el control.
    case = m.report(pid, version, reporter=first, **dict(alert, evidence="Segunda interferencia")).sequence
    discuss(pid, version, actor_id=second.actor_id, target=source.sequence, action="ampliar",
            comment="Distinguir tasas locales", evidence="Tabla de tasas")
    before = public_round(pid, version)
    escalation = m.review(pid, case, moderator=second, **context)
    check.assertEqual((escalation.kind, escalation.reason), ("moderation.escalated", "Sin relevo apto"))
    check.assertEqual(history(case).filter(kind="moderation.recused").count(), 2)
    for user in (visitor, staff):
        with check.assertRaises(PermissionDenied):
            m.measure(pid, case, user=user, **measure)
        with check.assertRaises(PermissionDenied):
            m.dismiss(pid, case, user=user, **context)
    for invalid in (dict(evidence=" "), dict(review_at=now), dict(review_at=now.replace(tzinfo=None))):
        with check.assertRaises(ValueError):
            m.measure(pid, case, user=admin, **dict(measure, **invalid))
    check.assertFalse(restricted())
    action = m.measure(pid, case, user=admin, **measure)
    check.assertEqual(action.actor_id, f"admin-{admin.pk}")
    check.assertEqual((action.rule_id, action.rule_version), ("conducta-ensayo", 1))
    check.assertEqual(action.data["review_at"], measure["review_at"].isoformat())
    check.assertEqual(action.data["scope"], "channel.publish")
    check.assertTrue(restricted())
    comment = dict(actor_id=author.actor_id, target=source.sequence, action="ampliar",
                   comment="Separar cargos adicionales", evidence="Anexo del catálogo")
    with check.assertRaises(PermissionDenied):
        discuss(pid, version, **comment)
    check.assertFalse(m.channel_restricted(pid, version, first.actor_id))
    check.assertFalse(m.channel_restricted(other.pk, other.root_id, author.actor_id))
    for impostor in (first, author.actor_id, m.TrialAgent(author.actor_id)):
        with check.assertRaises(PermissionDenied):
            m.appeal(pid, case, agent=impostor, **context)
    with check.assertRaises(ValueError):
        m.decide(pid, case, user=admin, decision="revoked", **context)
    appeal = m.appeal(pid, case, agent=author, **context)
    check.assertEqual(appeal.data["measure"], action.sequence)
    prior = list(records.values())
    record = m._record

    def interrupt(*args, **kwargs):
        decision = record(*args, **kwargs)
        check.assertEqual(decision.kind, "moderation.revoked")
        raise RuntimeError("Decisión interrumpida")

    with patch.object(m, "_record", interrupt), check.assertRaisesRegex(RuntimeError, "Decisión interrumpida"):
        m.decide(pid, case, user=admin, decision="revoked", **context)
    connection.close()
    check.assertEqual(list(records.values()), prior)
    check.assertEqual(history(case).last(), appeal)
    check.assertTrue(restricted())
    for user in (visitor, staff):
        with check.assertRaises(PermissionDenied):
            m.decide(pid, case, user=user, decision="revoked", **context)
    reversal = m.decide(pid, case, user=admin, decision="revoked",
                        reason="La evidencia descarta la interferencia", evidence="Registro íntegro")
    connection.close()
    check.assertEqual(list(timeline(pid, until=appeal.sequence).values()), prior)
    check.assertEqual(reversal.data["measure"], action.sequence)
    check.assertEqual(reversal.data["previous"], appeal.sequence)
    check.assertEqual(list(history(case).filter(sequence__gt=appeal.sequence)), [reversal])
    check.assertTrue(restricted(until=appeal.sequence))
    check.assertFalse(restricted())
    with check.assertRaises(ValueError):
        m.decide(pid, case, user=admin, decision="confirmed", **context)
    check.assertEqual(public_round(pid, version), before)
    discuss(pid, version, **comment)
    before = public_round(pid, version)
    check.assertEqual(before["comments"][-1]["reason"], comment["comment"])

    # Ninguna revocación elimina restricciones debidas a otros expedientes.
    active = []
    for outcome in ("modified", "revoked", "confirmed"):
        serious = m.report(pid, version, serious=True, **dict(alert, evidence=f"Acta {outcome}"))
        check.assertEqual(history(serious.sequence).get().reason, "Caso grave")
        started = m.measure(pid, serious.sequence, user=admin, **measure)
        later = m.revisit(pid, serious.sequence, user=admin, expected_sequence=started.sequence,
                          review_at=now + timedelta(days=4), **context)
        request = m.appeal(pid, serious.sequence, agent=author, **context)
        check.assertEqual(request.data["previous"], later.sequence)
        check.assertEqual(request.data["measure"], started.sequence)
        changes = {"review_at": now + timedelta(days=1)} if outcome == "modified" else {}
        result = m.decide(pid, serious.sequence, user=admin, decision=outcome, **context, **changes)
        check.assertEqual(result.kind, f"moderation.{outcome}")
        check.assertTrue(restricted())
        if outcome != "revoked":
            active.append((serious.sequence, result.sequence, started.sequence))
    for index, (case_id, seq, measure_id) in enumerate(active):
        with check.assertRaises(PermissionDenied):
            m.revisit(pid, case_id, user=visitor, expected_sequence=seq, **context)
        review = m.revisit(pid, case_id, user=admin, expected_sequence=seq,
                           review_at=now + timedelta(days=3), **context)
        check.assertEqual((review.kind, review.data["previous"], review.data["measure"]),
                          ("moderation.modified", seq, measure_id))
        check.assertEqual(review.data["review_at"], (now + timedelta(days=3)).isoformat())
        with check.assertRaises(ValueError):
            m.appeal(pid, case_id, agent=author, **context)
        prior = list(records.values())
        with check.assertRaisesRegex(ValueError, "expediente ha cambiado"):
            m.revisit(pid, case_id, user=admin, expected_sequence=seq,
                      review_at=now + timedelta(days=6), **context)
        check.assertEqual(list(records.values()), prior)
        lifted = m.revisit(pid, case_id, user=admin, expected_sequence=review.sequence, **context)
        check.assertEqual((lifted.kind, lifted.data["previous"], lifted.data["measure"]),
                          ("moderation.revoked", review.sequence, measure_id))
        check.assertEqual(restricted(), index == 0)

    # Todas las revisiones y la apelación conservan la misma medida de origen.
    case = m.report(pid, version, serious=True, **dict(alert, evidence="Revisión reiterada")).sequence
    origin = m.measure(pid, case, user=admin, **measure)
    chain = [origin]
    for days in (3, 4):
        chain.append(m.revisit(pid, case, user=admin, expected_sequence=chain[-1].sequence,
                               review_at=now + timedelta(days=days), **context))
    chain.append(m.appeal(pid, case, agent=author, **context))
    chain.append(m.decide(pid, case, user=admin, decision="modified",
                          review_at=now + timedelta(days=5), **context))
    prior = list(records.values())
    with check.assertRaisesRegex(ValueError, "expediente ha cambiado"):
        m.revisit(pid, case, user=admin, expected_sequence=origin.sequence,
                  review_at=now + timedelta(days=3), **context)
    check.assertEqual(list(records.values()), prior)
    chain.append(m.revisit(pid, case, user=admin, expected_sequence=chain[-1].sequence, **context))
    kinds = ("modified", "modified", "appeal", "modified", "revoked")
    for previous, row, kind in zip(chain[:-1], chain[1:], kinds, strict=True):
        check.assertEqual((row.kind, row.data["previous"], row.data["measure"]),
                          (f"moderation.{kind}", previous.sequence, origin.sequence))

    def check_cuts(project, incident, events):
        check.assertFalse(m.channel_restricted(project.pk, project.root_id, author.actor_id, until=incident))
        for row in events:
            check.assertEqual(m.channel_restricted(project.pk, project.root_id, author.actor_id, until=row.sequence),
                              row.kind != "moderation.revoked")

    check_cuts(project, case, chain)
    connection.close()
    check_cuts(project, case, chain)

    # La misma persona apela en dos preguntas. Solo se levanta la segunda medida.
    other_source = propose(other.pk, other.root_id, actor_id=author.actor_id, proposal=proposal)
    a = m.report(pid, version, serious=True, **dict(alert, evidence="Primera pregunta")).sequence
    b = m.report(other.pk, other.root_id, target=other_source.sequence, serious=True,
                 reason=alert["reason"], evidence="Segunda pregunta").sequence
    events_a = [m.measure(pid, a, user=admin, **measure)]
    events_b = [m.measure(other.pk, b, user=admin, **measure)]
    events_a.append(m.appeal(pid, a, agent=author, **context))
    events_b.append(m.appeal(other.pk, b, agent=author, **context))
    events_a.append(m.decide(pid, a, user=admin, decision="confirmed", **context))
    events_b.append(m.decide(other.pk, b, user=admin, decision="revoked", **context))
    connection.close()
    check.assertTrue(restricted())
    check.assertFalse(m.channel_restricted(other.pk, other.root_id, author.actor_id))
    check_cuts(project, a, events_a)
    check_cuts(other, b, events_b)
    events_a.append(m.revisit(pid, a, user=admin, expected_sequence=events_a[-1].sequence, **context))
    connection.close()
    check.assertFalse(restricted())
    check_cuts(project, a, events_a)
    check_cuts(other, b, events_b)
    check_cuts(project, case, chain)
    check.assertEqual(records.values().get(kind="science.verdict"), verdict)
    check.assertEqual(public_round(pid, version), before)
    page = client().get(f"/p/{pid}/")
    check.assertEqual(page.status_code, 200)
    check.assertNotIn(alert["evidence"], page.content.decode())
    check.assertNotIn(context["evidence"], page.content.decode())
    print("Recusación · escalado · apelación · reversión · dictamen conservado")


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise()
