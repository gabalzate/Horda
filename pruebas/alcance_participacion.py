"""T031. Alcance del permiso, del comprobante y de la propuesta en el kit."""
from dataclasses import replace
from functools import partial
from unittest.mock import Mock, patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied

from pruebas import intercambio
from pruebas.portal_case import check, client


def check_foreign_source(guest, box, original, foreign, now):
    """Dos proyectos con la misma P1. Cambiar el ámbito declarado tampoco traslada la fuente."""
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.relevo import submit_delivery
    from servidor.investigacion.acciones import timeline

    pid = original["project_id"]
    check.assertNotEqual(foreign["project_id"], pid)
    check.assertEqual(foreign["question_id"], original["question_id"])
    other = dict(original, source_ids=[foreign["source_id"]], evidence_ref=foreign)
    with check.assertRaises(ValueError):
        box.stage(agent_id=guest.agent_id, delivery=other)
    check.assertFalse(box.pending(agent_id=guest.agent_id, session_id=guest.session.session_id))
    # Incluso una autorización del anfitrión con datos equivocados se contrasta con el registro.
    forged = dict(foreign, project_id=pid, event_id=guest.host.event_id)
    for data, approved, reason in (
            (dict(other, evidence_ref=forged), (forged,), "unknown_source"),
            (original, (foreign,), "permission_denied")):
        with check.assertRaises(Rejected) as denied:
            submit_delivery(pid, session=guest.session, delivery=data, now=now, approved_evidence=approved)
        check.assertEqual(denied.exception.error, {"code": reason})
    check.assertFalse(timeline(pid).filter(kind="handoff.delivery").exists())


def check_outcome_scope(guest, uid, foreign_project, expected):
    """La sesión titular y el anuncio de O09 solo valen en la P1 original."""
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.relevo import get_outcome

    pending = {uid: (guest.agent_id, guest.session.session_id)}
    options = dict(session=guest.session, delivery_id=uid, pending_owners=pending)
    with check.assertRaises(Rejected) as denied:
        get_outcome(foreign_project, **options)
    check.assertEqual(denied.exception.error, {"code": "permission_denied"})
    own = get_outcome(guest.host.project_id, **options)
    check.assertEqual((own["delivery_id"], own["reception"]), (uid, expected))


def check_proposal_cut(founder, guest, lease, private):
    """Perder la respuesta MCP tras el depósito, con otro original aún en reserva."""
    from servidor.agentes import canales, planificacion
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    host, sid = founder.host, founder.session.session_id
    rows = timeline(host.project_id, event_id=host.event_id)
    initials = rows.filter(kind="round.initial")
    other = initials.get()
    check.assertNotEqual(other.actor_id, founder.agent_id)
    check.assertFalse(rows.filter(kind="round.reveal").exists())

    def counts():
        return timeline(host.project_id).count(), FounderEvent.objects.count()

    saved = counts()
    objective = f"Contar cruces {uuid4().hex[:8]}"
    body = dict(session_id=sid, channel_id=host.event_id, question_id=host.service.question,
                kind="round_proposal", target_version=lease["target_version"],
                reservation_id=lease["reservation_id"], request_id=uuid4().hex,
                proposal=dict(general_objective=objective, specific_objectives=["Comparar cruces"],
                              assumptions=[], sources=[]))
    for change in (dict(target_version="V2"), dict(reservation_id=uuid4().hex)):
        founder.call("collaborate", dict(body, **change), expected="permission_denied")
    entry = host.service.admissions[sid]
    authorize = Mock(side_effect=[True, False])
    with patch.dict(host.service.admissions, {sid: replace(entry, authorize=authorize)}):
        founder.call("collaborate", body, expected="permission_denied")
    check.assertEqual(authorize.call_count, 2)
    check.assertEqual(counts(), saved)

    deposit = planificacion.deposit

    def expire(*args):
        ack = deposit(*args)
        clock.return_value = lease["expires_at"]
        return ack

    with (patch.object(host.service, "clock", return_value=host.service.clock()) as clock,
          patch.object(planificacion, "deposit", side_effect=expire) as attempted):
        founder.call("collaborate", body, expected="reservation_expired")
        attempted.assert_called_once()
    check.assertEqual(counts(), saved)

    def wrong_sequence(sequence):
        # Alterar solo el acuse devuelto después de guardar o recuperar el original.
        def changed(*args):
            return dict(deposit(*args), sequence=sequence)

        with patch.object(planificacion, "deposit", side_effect=changed) as attempted:
            founder.call("collaborate", body, expected="permission_denied")
            attempted.assert_called_once()

    missing = rows.last().sequence + 100
    wrong_sequence(missing)
    check.assertEqual(counts(), saved)
    check.assertFalse(rows.filter(actor_id=founder.agent_id,
                                  kind__in=("round.initial", "planning.receipt")).exists())

    cut = partial(intercambio.call, founder.root, founder.trust, disconnect_after_request=True)
    with (patch.object(canales, "post", side_effect=AssertionError("El original es privado")),
          patch.object(founder, "exchange", cut), check.assertRaises(ConnectionAbortedError)):
        founder.call("collaborate", body, transport="mcp")
    deposited = counts()
    check.assertEqual(deposited, (saved[0] + 2, saved[1]))
    check.assertFalse(rows.filter(kind="round.reveal").exists())
    original = initials.get(actor_id=founder.agent_id)
    check.assertEqual(original.data, body["proposal"])
    ack = dict(request_id=body["request_id"], sequence=original.sequence)
    receipt = rows.get(kind="planning.receipt", actor_id=founder.agent_id)
    check.assertEqual(receipt.data, dict(ack, reservation_id=lease["reservation_id"]))
    with check.assertRaises(PermissionDenied):
        private(founder)
    for sequence in (missing, receipt.sequence, other.sequence):
        wrong_sequence(sequence)
        check.assertEqual(counts(), deposited)

    guest.call("collaborate", dict(body, session_id=guest.session.session_id), expected="permission_denied")
    guest.call("collaborate", body, expected="session_mismatch")
    check.assertFalse(initials.filter(actor_id=guest.agent_id).exists())
    check.assertEqual(counts(), deposited)
    for route in ("rest", "mcp"):
        check.assertEqual(founder.call("collaborate", body, transport=route), ack)
        check.assertEqual(counts(), deposited)
    check.assertEqual(host.service.admissions[sid].tracking_url, founder.link)
    check.assertEqual(lease["tracking_url"], founder.link)
    stored = rows.get(kind="market.reserve", data__reservation_id=lease["reservation_id"])
    check.assertEqual(stored.data["tracking_url"], founder.link)
    page = client().get(founder.link)
    check.assertEqual(page.status_code, 200)
    for value in (objective, other.data["general_objective"]):
        check.assertNotIn(value, page.content.decode())
    check.assertFalse(rows.filter(kind="round.reveal").exists())
    print("REST y MCP · corte tras el depósito · mismo acuse y seguimiento del titular")
