"""T047. Dos permisos diferentes con las sesiones acreditadas del ensayo local."""
import json
from hashlib import sha256
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import PermissionDenied

from pruebas.participacion_case import exercise
from pruebas.portal_case import check, client, setup


def founder_records():
    """El estudio no puede iniciar llamadas ni alterar reservas de ningún proyecto."""
    from servidor.agentes.models import FounderAttempt, FounderEvent

    return (list(FounderEvent.objects.order_by("sequence").values()),
            list(FounderAttempt.objects.order_by("pk").values()))


def check_planning_without_protocol(project, admin):
    """M06. Dos propuestas operativas no autorizan un estudio registrado tras el reinicio."""
    from django.db import transaction
    from servidor.investigacion.acciones import timeline
    from servidor.telemetria.muestra import eligibility, report
    from servidor.telemetria.protocolo import example_protocol
    from servidor.telemetria.registro import register_protocol

    key = project.pk
    rows = timeline(key)
    start = rows.get(kind="study.start")
    check.assertIsNone(start.data["version"])
    check.assertFalse(rows.filter(kind="study.decision").exists())
    operations = founder_records()
    acknowledgements = rows.filter(kind="planning.receipt").values_list("sequence", "data")
    receipts = list(acknowledgements)
    check.assertEqual(len(receipts), 2)
    before = eligibility(key, user=admin)
    check.assertEqual((before["status"], before["consented"]), ("sin_protocolo", 0))
    with transaction.atomic():
        document = example_protocol()
        document["population"]["event_ids"] = [project.root_id]
        late = register_protocol(project_id=key, document=document, author_id="ensayo",
                                 reason="Protocolo posterior a las propuestas", changed_analyses="Cobertura",
                                 expected_revision=0)
        options = dict(user=admin, version=late.version)
        for cut, status in ((start.sequence - 1, "sin_apertura"), (before["cut"], "protocolo_posterior")):
            state = eligibility(key, **options, until=cut)
            check.assertEqual((state["status"], state["consented"], state["creates_sample"]), (status, 0, False))
            with check.assertRaises(ValueError):
                report(key, **options, until=cut)
        check.assertEqual(rows.get(kind="study.start").data, start.data)
        check.assertEqual(list(acknowledgements.all()), receipts)
        check.assertEqual(rows.last().sequence, before["cut"])
        check.assertEqual(founder_records(), operations)
        transaction.set_rollback(True)


def observe(host, guest, protocol, admin, opt_in, late_choice):
    from django.contrib.auth.models import AnonymousUser
    from servidor.agentes.canales import public_tracking
    from servidor.agentes.consumo import report_usage, totals
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.acciones import timeline
    from servidor.telemetria.muestra import eligibility, report
    from servidor.telemetria.registro import register_protocol

    key, event = host.project_id, host.event_id
    rows = timeline(key)
    operations = founder_records()
    tracking_id = guest.link.rstrip("/").split("/")[-1]
    tracking = public_tracking(key, tracking_id)
    check.assertEqual(tracking["tracking_url"], guest.link)
    options = dict(version=protocol.version, user=admin)
    initial = rows.get(kind="study.start")
    choice = rows.get(kind="study.decision")
    with check.assertRaises(PermissionDenied):
        report(key, version=protocol.version, user=AnonymousUser())
    with check.assertRaises(ValueError):
        report(key, user=admin, version="otra")
    with check.assertRaises(ValueError):
        report(key, **options, until=initial.sequence-1)
    result = report(key, **options)
    check.assertEqual(result, report(key, **options))
    check.assertEqual(result["population"], 1)
    with check.assertRaises(PermissionDenied):
        eligibility(key, version=protocol.version, user=AnonymousUser())
    recorded = rows.count()
    state = eligibility(key, **options)
    check.assertEqual(state, eligibility(key, **options))
    check.assertEqual(state["cut"], result["cut"])
    check.assertIn(state["status"], ("vigente", "vencido"))
    check.assertEqual(state["consented"], result["groups"]["voluntarios"]["sessions"])
    check.assertEqual(state["declined"], int(not opt_in))
    check.assertEqual(state["protocol"], dict(revision=protocol.revision))
    check.assertFalse(state["creates_sample"])
    check.assertFalse(state["consent_required_for_work"])
    absent = eligibility(key, user=admin, version="sin-protocolo")
    check.assertEqual(absent["status"], "sin_protocolo")
    check.assertIsNone(absent["protocol"])
    check.assertIn("consentir", absent["reason"])
    with check.assertRaises(ValueError):
        report(key, user=admin, version="sin-protocolo")
    empty = eligibility("proyecto-sin-estudio", user=admin, version=protocol.version)
    check.assertEqual((empty["status"], empty["cut"], empty["opened"]), ("sin_protocolo", 0, False))
    pending = eligibility(key, **options, until=initial.sequence - 1)
    check.assertEqual(pending["status"], "sin_apertura")
    check.assertEqual(pending["consented"], 0)
    check.assertEqual(rows.count(), recorded)
    for secret in (guest.session.session_id, guest.agent_id, "session_key"):
        check.assertNotIn(secret, str(state) + str(absent) + str(pending))
    check.assertEqual(result["teams"], [dict(founders=1, volunteers=int(opt_in))])
    check.assertEqual(result["transfers"], [("fundadores", "voluntarios")] if opt_in and not late_choice else [])
    compared = opt_in and not late_choice
    check.assertEqual(result["known_specialties"], int(compared))
    check.assertEqual(result["different_specialties"], 1 if compared else None)
    check.assertNotIn("Economía", str(result))
    check.assertNotIn("E-V", str(result))
    founders, external = (result["groups"][name] for name in ("fundadores", "voluntarios"))
    check.assertEqual((founders["sessions"], founders["measured_tokens"]), (1, 300))
    check.assertEqual(set(founders["by_source"]), {"adapter"})
    check.assertEqual(founders["by_source"]["adapter"]["measured"], 300)
    check.assertEqual(set(external["by_source"]), {"environment"} if opt_in else set())
    check.assertEqual(external["sessions"], int(opt_in))
    check.assertEqual(external["measured"], int(opt_in))
    check.assertEqual(external["measured_tokens"], 1234 if opt_in else 0)
    check.assertEqual(external["deliveries"], 2 if opt_in else 0)
    check.assertEqual(external["revisions"], int(opt_in))
    check.assertEqual(totals(key)["measured"], 1234)
    def delivery_receipts():
        return list(rows.filter(kind="handoff.delivery").values_list("sequence", "data__receipt_id"))

    receipts = delivery_receipts()
    check.assertEqual(len(receipts), 2)
    check.assertEqual(len({uid for _, uid in receipts if uid}), 2)
    at_choice = report(key, **options, until=choice.sequence)
    check.assertEqual(at_choice["groups"]["voluntarios"]["sessions"], int(opt_in))
    check.assertEqual(at_choice["groups"]["voluntarios"]["unknown"], int(opt_in))
    check.assertIsNone(at_choice["different_specialties"])
    check.assertEqual(at_choice["teams"], [dict(founders=1, volunteers=0)])
    start_run, final_run = rows.filter(kind="usage.founder")
    for cut, tokens, unknown in ((start_run.sequence, 0, 1), (final_run.sequence, 300, 0)):
        fund = report(key, **options, until=cut)["groups"]["fundadores"]
        check.assertEqual((fund["measured_tokens"], fund["unknown"]), (tokens, unknown))
    receipt = rows.get(kind="usage.received")
    before = report(key, **options, until=receipt.sequence - 1)
    unreported = before["groups"]["voluntarios"]
    check.assertEqual(unreported["sessions"], int(opt_in))
    prior_deliveries = rows.filter(kind="handoff.delivery", sequence__lt=receipt.sequence).count()
    check.assertEqual(prior_deliveries, 0 if late_choice else 2)
    check.assertEqual(unreported["deliveries"], prior_deliveries if opt_in else 0)
    check.assertEqual(before["groups"]["fundadores"], founders)
    check.assertEqual(unreported["unknown"], int(opt_in))
    check.assertEqual((unreported["measured"], unreported["estimated"], unreported["partial"]), (0, 0, 0))
    check.assertEqual((unreported["measured_tokens"], unreported["estimated_tokens"]), (0, 0))
    check.assertEqual(unreported["by_source"], {})
    # El relevo y la medición de consumo tienen denominadores distintos.
    check.assertEqual(before["known_specialties"], int(compared))
    check.assertEqual(before["different_specialties"], 1 if compared else None)
    public = client().get(guest.link).content.decode()
    check.assertIn("Sede Norte", public)
    for secret in (guest.session.session_id, guest.agent_id, "Sede Norte", "Avance reservado", "session_key"):
        check.assertNotIn(secret, str(result))
    for private in (initial, choice, receipt, start_run, final_run):
        check.assertEqual(client().get(f"/p/{key}/?corte={private.sequence}").status_code, 404)
        check.assertNotIn(private.kind, public)
    end = initial.data["at"] + 7 * 86400

    def deny_expired():
        original = guest.host
        try:
            for instant in (end, end, end - 0.1):
                guest.host = ConnectedTrial(key, event, clock=lambda: instant)
                sid = guest.open_session(credit_name="Sede Norte")
                check.assertEqual(guest.host._started, initial.data["at"])
                guest.call("set_study_choice", dict(session_id=sid, study_protocol_version=protocol.version,
                           decision="accepted"), authorized_study=(sid, protocol.version), expected="permission_denied")
                check.assertEqual(rows.filter(kind="study.start").count(), 1)
                check.assertEqual(rows.filter(kind="study.decision").count(), 1)
                check.assertEqual(report(key, **options)["groups"], result["groups"])
                check.assertEqual(eligibility(key, **options)["status"], "vencido")
            check.assertEqual(report(key, **options, until=result["cut"]), result)
        finally:
            guest.host = original

    def reconcile(revision, amount, at):
        counters = dict(run_id=f"externa-{3 if late_choice else 2}", revision=revision,
                        state="measured", tokens=amount, source="environment", final=True, corrected=True)
        report_usage(key, session=guest.session, reservation_id=guest.rid, counters=counters, now=at)
        check.assertEqual(totals(key)["measured"], amount)
        check.assertEqual(report(key, **options)["groups"], result["groups"])
        check.assertEqual(report(key, **options, until=result["cut"]), result)

    if not opt_in:
        deny_expired()
        expiry = rows.get(kind="study.expiry")
        check.assertEqual(expiry.data, dict(at=end))
        check.assertEqual(client().get(f"/p/{key}/?corte={expiry.sequence}").status_code, 404)
    else:
        if late_choice:
            reconcile(2, 1500, end)
            reconcile(3, 1550, end - 1)
            deny_expired()
            check.assertFalse(rows.filter(kind="study.expiry").exists())
        document = json.loads(protocol.document)
        document["study_protocol_version"] = "obs-2"
        amendment = dict(project_id=key, document=document, author_id="ensayo", reason="Prueba de corte",
                         changed_analyses="Relevos", expected_revision=1)
        revision = register_protocol(**amendment)
        changed = rows.get(kind="study.revision")
        at_revision = eligibility(key, **options, until=changed.sequence)
        check.assertEqual(at_revision["status"], "vencido" if late_choice else "enmendado")
        check.assertEqual(at_revision["consented"], 1)
        if not late_choice:
            # Un asiento recibido tarde con fecha anterior al plazo no amplía la cohorte.
            host._record_decision("Otra", "sesion-posterior", protocol.version, "accepted", end - 1)
            check.assertEqual(eligibility(key, **options)["consented"], 1)
        check.assertEqual(client().get(f"/p/{key}/?corte={changed.sequence}").status_code, 404)
        reconcile(4 if late_choice else 2, 1600, initial.data["at"] + 500)
        with check.assertRaises(ValueError):
            report(key, user=admin, version="obs-2")
        # Simular una retirada ya acreditada que se asienta tras la enmienda.
        # O03 solo recibe decisiones para la versión vigente.
        host._record_decision(guest.agent_id, guest.session.session_id, protocol.version, "declined", end + 1)
        withdrawn = report(key, **options)
        check.assertEqual(withdrawn["groups"]["voluntarios"]["sessions"], 0)
        check.assertEqual(withdrawn["groups"]["voluntarios"]["deliveries"], 0)
        check.assertEqual(withdrawn["groups"]["voluntarios"]["measured_tokens"], 0)
        check.assertEqual(withdrawn["groups"]["voluntarios"]["by_source"], {})
        check.assertEqual(withdrawn["groups"]["fundadores"], founders)
        check.assertEqual(report(key, **options, until=receipt.sequence - 1), before)
        check.assertEqual(withdrawn["transfers"], [])
        check.assertEqual(withdrawn["known_specialties"], 0)
        check.assertEqual(report(key, **options, until=result["cut"]), result)
        check.assertEqual(totals(key)["measured"], 1600)
        closed = eligibility(key, **options)
        check.assertEqual(eligibility(key, **options, until=changed.sequence), at_revision)
        check.assertEqual(closed["status"], "vencido" if late_choice else "enmendado")
        check.assertEqual((closed["consented"], closed["declined"]), (0, 1))
        check.assertEqual(eligibility(key, user=admin, version="obs-2")["status"], "protocolo_posterior")
        # Reintentar la enmienda tras la retirada no desplaza el corte ni recupera el consentimiento.
        repeated = register_protocol(**amendment)
        check.assertEqual((repeated.pk, repeated.recorded_at), (revision.pk, revision.recorded_at))
        check.assertEqual(rows.get(kind="study.revision"), changed)
        check.assertEqual(rows.last().sequence, closed["cut"])
        check.assertEqual(report(key, **options), withdrawn)
    # Ni declinar ni retirar el consentimiento anula la colaboración operativa.
    check.assertEqual(delivery_receipts(), receipts)
    check.assertEqual(public_tracking(key, tracking_id), tracking)
    check.assertEqual(founder_records(), operations)
    print(f"Muestra · 1 fundador · sesiones voluntarias {external['sessions']} · correcciones {external['revisions']}")


def reserve(rid, actor, session, slot, sequence, *, founder=False, task_version=1):
    data = dict(task_id="tarea-ficticia", task_version=task_version, target_version=2, role="relevo",
                slot_id=slot, reservation_id=rid, session_id=session, founder=founder)
    return SimpleNamespace(kind="market.reserve", event_id="evento-ficticio", actor_id=actor,
                           sequence=sequence, data=data)


def handoff(parent, sequence, *, progress=False, contribution="aporte-comun", version=1, supersedes=None):
    body = dict(reservation_id=parent.data["reservation_id"], session_id=parent.data["session_id"],
                contribution_id=contribution, contribution_version=version)
    if supersedes is not None:
        body["supersedes"] = supersedes
    return SimpleNamespace(kind="handoff.progress" if progress else "handoff.delivery",
                           event_id=parent.event_id, actor_id=parent.actor_id, sequence=sequence,
                           data=dict(parent.data, input=body))


def specialty(parent, sequence, name):
    key = sha256(parent.data["session_id"].encode()).hexdigest()
    return SimpleNamespace(kind="study.specialty", event_id=parent.event_id, actor_id=parent.actor_id,
                           sequence=sequence, data=dict(session_key=key, specialty=name))


def sample_report(rows, calls=None):
    """Fijar solo las lecturas del ensayo. Cada reserva voluntaria tiene consentimiento previo."""
    from servidor.agentes import consumo
    from servidor.telemetria import muestra

    class Events(list):
        def filter(self, *, kind__in):
            return [row for row in self if row.kind in kind__in]

    reservations = [row for row in rows if row.kind == "market.reserve"]
    decisions = {muestra._owner(row, row.data): 5 for row in reservations if not row.data["founder"]}
    if calls is None:
        calls = {row.data["reservation_id"]: {} for row in reservations}
    start = SimpleNamespace(sequence=1, occurred_at=0, data=dict(version="obs-1", at=0))
    protocol = SimpleNamespace(recorded_at=0, revision=1)
    with (patch.object(muestra, "timeline") as timeline,
          patch.object(muestra, "require_administrator"),
          patch.object(muestra, "StudyProtocol") as study,
          patch.object(muestra, "_window", return_value=(Events(rows), decisions, 1, {})),
          patch.object(consumo, "runs_at_cut", return_value=calls)):
        timeline.return_value.last.return_value = rows[-1]
        timeline.return_value.filter.return_value.first.return_value = start
        study.objects.filter.return_value.first.return_value = protocol
        result = muestra.report("proyecto-ficticio", user="ensayo", version="obs-1")
    for row in rows:
        for value in (row.actor_id, row.data.get("session_id"), row.data.get("specialty"),
                      row.data.get("slot_id"), row.data.get("input", {}).get("contribution_id")):
            if value:
                check.assertNotIn(value, str(result))
    check.assertNotIn("session_key", str(result))
    return result


def mixed_session():
    """Una reserva sin informe afecta a la sesión sin inventar una tercera llamada."""
    from servidor.agentes import consumo
    from servidor.telemetria import muestra

    missing = reserve("sin-informe", "agente-a", "sesion-a", "plaza-1", 12)
    reported = reserve("con-informes", "agente-a", "sesion-a", "plaza-2", 13)
    calls = {"llamada-1": consumo.Observation("measured", 400, True, "environment"),
             "llamada-2": consumo.Observation("measured", 250, True, "kit")}

    def usage(rows):
        owner = muestra._owner(reported, reported.data)
        included = {row.data["reservation_id"]: dict(row=row, group="voluntarios", owner=owner, after=5)
                    for row in rows}
        readings = {rid: calls if rid == "con-informes" else {} for rid in included}
        groups = {"fundadores": muestra._group(), "voluntarios": muestra._group()}
        with patch.object(consumo, "runs_at_cut", return_value=readings):
            muestra._add_usage("proyecto-ficticio", included, groups, None, {owner: 5}, set())
        check.assertEqual(groups["fundadores"]["sessions"], 0)
        check.assertEqual(groups["fundadores"]["by_source"], {})
        return groups["voluntarios"]

    vol = usage([missing, reported])
    check.assertEqual((vol["sessions"], vol["partial"], vol["measured"], vol["estimated"], vol["unknown"]),
                      (1, 1, 0, 0, 0))
    check.assertEqual((vol["measured_tokens"], vol["estimated_tokens"]), (650, 0))
    check.assertEqual({name: counts["measured"] for name, counts in vol["by_source"].items()},
                      {"environment": 400, "kit": 250})
    for counts in vol["by_source"].values():
        check.assertEqual((counts["runs"], counts["measured_runs"], counts["reconciled_runs"],
                           counts["pending_runs"]), (1, 1, 1, 0))
    check.assertEqual(usage([reported]), dict(vol, measured=1, partial=0))


def team_identities():
    """Dos voluntarios y tres sesiones comparten equipo con un fundador."""
    from servidor.agentes.consumo import Observation

    a1 = reserve("reserva-a1", "agente-a", "sesion-a1", "plaza-1", 10)
    a2 = reserve("reserva-a2", "agente-a", "sesion-a2", "plaza-1", 11)
    b1 = reserve("reserva-b1", "agente-b", "sesion-b1", "plaza-2", 12)
    b2 = reserve("reserva-b2", "agente-b", "sesion-b1", "plaza-2", 13)
    fondo = reserve("reserva-f1", "agente-f", "sesion-f1", "plaza-3", 14, founder=True)
    rows = [a1, a2, b1, b2, fondo,
            handoff(a1, 20, progress=True, contribution="aporte-a1"),
            handoff(a1, 21, contribution="aporte-a1"), handoff(a2, 22, contribution="aporte-a2"),
            handoff(b1, 23, progress=True, contribution="aporte-b1"), handoff(b2, 24, contribution="aporte-b2")]
    calls = {"reserva-a1": {"llamada-a1": Observation("measured", 400, True, "environment")},
             "reserva-a2": {},
             "reserva-b1": {"llamada-b1": Observation("estimated", 150, False, "kit")},
             "reserva-b2": {"llamada-b2": Observation("estimated", 50, False, "kit")},
             "reserva-f1": {"llamada-f1": Observation("measured", 300, True, "adapter")}}
    result = sample_report(rows, calls)
    check.assertEqual(result["teams"], [dict(founders=1, volunteers=2)])
    check.assertEqual(result["transfers"], [])
    check.assertEqual(result["population"], 1)
    vol = result["groups"]["voluntarios"]
    check.assertEqual((vol["sessions"], vol["measured"], vol["estimated"], vol["unknown"], vol["partial"]),
                      (3, 1, 1, 1, 0))
    check.assertEqual((vol["measured_tokens"], vol["estimated_tokens"]), (400, 200))
    check.assertEqual((vol["deliveries"], vol["revisions"]), (3, 0))
    check.assertEqual({name: counts["runs"] for name, counts in vol["by_source"].items()},
                      {"environment": 1, "kit": 2})
    check.assertEqual(vol["by_source"]["environment"]["measured"], 400)
    check.assertEqual(vol["by_source"]["kit"]["estimated"], 200)
    fund = result["groups"]["fundadores"]
    check.assertEqual((fund["sessions"], fund["measured"], fund["measured_tokens"]), (1, 1, 300))
    check.assertEqual(set(fund["by_source"]), {"adapter"})
    check.assertEqual((result["known_specialties"], result["different_specialties"]), (0, None))


def shared_contribution():
    """Una versión de otra plaza y otro titular queda fuera de la cadena propia."""
    a = reserve("reserva-a", "agente-a", "sesion-a", "plaza-1", 10)
    b = reserve("reserva-b", "agente-b", "sesion-b", "plaza-2", 11)
    rows = [a, b, handoff(a, 20), handoff(b, 21, version=2, supersedes=1)]
    check.assertEqual(sample_report(rows)["groups"]["voluntarios"]["revisions"], 0)
    result = sample_report(rows + [handoff(b, 22, version=3, supersedes=2),
                                   handoff(a, 23, version=2, supersedes=1)])
    vol = result["groups"]["voluntarios"]
    check.assertEqual((vol["deliveries"], vol["revisions"]), (4, 2))
    check.assertEqual(result["teams"], [dict(founders=0, volunteers=2)])
    check.assertEqual(result["transfers"], [])
    check.assertEqual((vol["sessions"], vol["unknown"]), (2, 2))
    check.assertEqual(vol["by_source"], {})
    check.assertEqual(result["groups"]["fundadores"]["deliveries"], 0)
    check.assertEqual((result["known_specialties"], result["different_specialties"]), (0, None))


def specialty_comparisons():
    """Comparar las especialidades que ya constaban en el avance y el relevo."""
    f = reserve("reserva-f", "agente-f", "sesion-f", "plaza-1", 10, founder=True)
    a = reserve("reserva-a", "agente-a", "sesion-a", "plaza-1", 14)
    base = [f, specialty(f, 11, "Economía"), handoff(f, 12, progress=True)]
    for name, differences in (("Economía", 0), ("Derecho", 1)):
        result = sample_report(base + [specialty(a, 13, name), a])
        check.assertEqual(result["transfers"], [("fundadores", "voluntarios")])
        check.assertEqual(result["teams"], [dict(founders=1, volunteers=1)])
        check.assertEqual((result["known_specialties"], result["different_specialties"]), (1, differences))
    f2 = reserve("reserva-f2", "agente-f", "sesion-f2", "plaza-2", 20, founder=True)
    b = reserve("reserva-b", "agente-b", "sesion-b", "plaza-2", 24)
    absent = sample_report(base + [a, specialty(a, 15, "Derecho"),
                                   f2, handoff(f2, 21, progress=True), specialty(f2, 22, "Economía"),
                                   specialty(b, 23, "Derecho"), b])
    check.assertEqual(absent["transfers"], [("fundadores", "voluntarios")] * 2)
    check.assertEqual((absent["known_specialties"], absent["different_specialties"]), (0, None))


def slot_reassignment():
    """Una sesión nueva del mismo titular consume el avance sin originar transferencia."""
    a1 = reserve("reserva-a1", "agente-a", "sesion-a1", "plaza-1", 10)
    a2 = reserve("reserva-a2", "agente-a", "sesion-a2", "plaza-1", 12)
    b1 = reserve("reserva-b1", "agente-b", "sesion-b1", "plaza-1", 14)
    base = [a1, handoff(a1, 11, progress=True)]
    chain = sample_report(base + [a2, handoff(a2, 13, progress=True), b1])
    check.assertEqual(chain["transfers"], [("voluntarios", "voluntarios")])
    check.assertEqual(chain["teams"], [dict(founders=0, volunteers=2)])
    vol = chain["groups"]["voluntarios"]
    check.assertEqual((vol["sessions"], vol["unknown"], vol["deliveries"]), (3, 3, 0))
    check.assertEqual((chain["known_specialties"], chain["different_specialties"]), (0, None))
    check.assertEqual(sample_report(base + [a2, b1])["transfers"], [])
    renewed = sample_report(base + [reserve("reserva-nueva", "agente-b", "sesion-b1", "plaza-1", 12,
                                             task_version=2)])
    check.assertEqual(renewed["transfers"], [])
    check.assertEqual(renewed["teams"], [dict(founders=0, volunteers=1), dict(founders=0, volunteers=1)])


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    setup(directory)
    exercise(directory, observe=observe, credit_name="Sede Norte", decline_study=True)
    mixed_session()
    team_identities()
    shared_contribution()
    specialty_comparisons()
    slot_reassignment()
