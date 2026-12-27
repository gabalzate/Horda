"""T047 y T040. Autorización firmada frente al examen de la tarifa ficticia."""
from dataclasses import replace
from pathlib import Path
import sys

from django.core.exceptions import PermissionDenied

from kit import ensayo
from pruebas.correccion_case import exercise
from pruebas.participacion_case import Participant
from pruebas.portal_case import administrator, check, client, setup


def observe_reviews(directory):
    from django.contrib.auth.models import AnonymousUser
    from servidor.agentes.mercado import Session
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.acciones import timeline
    from servidor.telemetria.muestra import report
    from servidor.telemetria.protocolo import example_protocol
    from servidor.telemetria.registro import register_protocol

    _, admin = administrator()
    resources, trust = ensayo.publish(directory, ensayo.artifacts())
    person = Participant(resources, trust, directory / "equipo", "Nora")
    person.transport = "rest"
    clock = lambda: 1000

    def open_session():
        return person.open_session(specialty="costes")

    def accept(sid):
        choice = dict(session_id=sid, study_protocol_version=version, decision="accepted")
        person.call("set_study_choice", choice, authorized_study=(sid, version))

    def amend(key):
        register_protocol(project_id=key, document=dict(document, study_protocol_version="obs-2"),
                          author_id="ensayo", reason="Cambio de protocolo en el ensayo",
                          changed_analyses="Correcciones", expected_revision=1)

    def reviewer(key, event):
        document["population"]["event_ids"] = [event]
        register_protocol(project_id=key, document=document, author_id="ensayo", reason="Tarifa",
                          changed_analyses="Correcciones", expected_revision=0)
        host = person.host = ConnectedTrial(key, event, clock=clock)
        sid = open_session()
        accept(sid)
        if scenario == "other":
            sid = open_session()
        session = person.session = Session(person.agent_id, sid, frozenset({"costes"}), 30, 2000,
                                            questions=frozenset({"P30"}))
        host.admit(session, task_id="revision", authorize=lambda op: op == "join_channel")
        evidence = dict(specialty="Auditoría", evaluation="EV-privada")
        with check.assertRaises(PermissionDenied):
            host.accredit_specialty(session, user=AnonymousUser(), **evidence)
        if scenario != "late":
            host.accredit_specialty(session, user=admin, **evidence)
        if scenario == "other_credential":
            session = person.session = replace(session, session_id=open_session())
            accept(session.session_id)
            host.admit(session, task_id="revision", authorize=lambda op: op == "join_channel")
        if scenario == "amended":
            amend(key)
        return session, None if scenario == "missing" else clock

    for scenario in ("authorized", "other", "keep", "missing", "late", "other_credential", "amended", "after"):
        document = example_protocol()
        version = document["study_protocol_version"]
        project, _, _ = exercise(admin=admin, reviewer=reviewer, later=scenario == "keep",
                                 successive=scenario == "authorized")
        key = project.pk
        rows = timeline(key)
        reviews = rows.filter(kind="correction.review")
        review = reviews.last()

        def sample(cut=None):
            return report(key, version=version, user=admin, until=cut)["groups"]["voluntarios"]

        check.assertEqual(sample(review.sequence - 1)["corrections"], 0)
        if scenario == "authorized":
            check.assertEqual([r.data["action"] for r in reviews], ["keep", "reopen"])
            notice = rows.get(kind="correction.notice", pk=review.data["notice"])
            affected = {use["target"]["part"] for use in notice.data["affected"]}
            check.assertGreaterEqual(len(affected), 3)
            check.assertTrue(affected <= review.data["outcomes"].keys())
            check.assertEqual(review.actor_id, person.agent_id)
            check.assertEqual(sample(reviews.first().sequence)["corrections"], 0)
        at_review = sample(review.sequence)
        if scenario == "late":
            person.host.accredit_specialty(person.session, user=admin, specialty="Auditoría",
                                          evaluation="EV-privada")
        expected = int(scenario in ("authorized", "late", "other_credential", "after"))
        check.assertEqual(at_review["corrections"], expected)
        check.assertEqual(at_review["corrections_with_specialty"], int(scenario in ("authorized", "after")))
        check.assertEqual(sample(), at_review)
        for private in (person.session.session_id, person.agent_id, "EV-privada", "Auditoría", "session_key"):
            check.assertNotIn(private, str(report(key, version=version, user=admin)))
        credential = rows.get(kind="study.specialty")
        check.assertEqual(client().get(f"/p/{key}/?corte={credential.sequence}").status_code, 404)
        if scenario == "other":
            accept(person.session.session_id)
            check.assertEqual(sample()["corrections"], 0)
        elif scenario == "after":
            amend(key)
            # O03 conserva el ámbito de versión de T024, incluso para un rechazo.
            person.action("set_study_choice", study_protocol_version=version, decision="declined",
                          expected="study_protocol_outdated")
            person.action("set_study_choice", study_protocol_version="obs-2", decision="declined")
            check.assertEqual(rows.filter(kind="study.decision").last().data["version"], "obs-2")
            check.assertEqual(sample(), at_review)
        elif scenario == "authorized":
            person.action("set_study_choice", study_protocol_version=version, decision="declined")
            check.assertEqual(sample()["sessions"], 0)
            accept(person.session.session_id)
            check.assertEqual(sample()["corrections"], 0)
        check.assertEqual(sample(review.sequence), at_review)
    print("Una reapertura autorizada · otra sesión excluida · tarifa posterior excluida")


def reopen_scope():
    """Contar cada examen que reabre y separar las versiones de entrega por plaza."""
    from hashlib import sha256
    from types import SimpleNamespace
    from pruebas.muestra_case import handoff, reserve, sample_report, specialty

    def review(parent, sequence, action="reopen", *, identified=True):
        key = sha256(parent.data["session_id"].encode()).hexdigest() if identified else None
        return SimpleNamespace(kind="correction.review", event_id=parent.event_id,
                               actor_id=parent.actor_id, sequence=sequence,
                               data=dict(session_key=key, action=action, founder=parent.data["founder"]))

    v1a = reserve("reserva-v1a", "agente-v1", "sesion-v1", "plaza-1", 10)
    v1b = reserve("reserva-v1b", "agente-v1", "sesion-v1", "plaza-2", 11)
    v2 = reserve("reserva-v2", "agente-v2", "sesion-v2", "plaza-3", 12)
    f = reserve("reserva-f", "agente-f", "sesion-f", "plaza-4", 13, founder=True)
    # Sin reserva en la ventana de ensayo, esta sesión tampoco tiene consentimiento.
    excluded = reserve("reserva-v3", "agente-v3", "sesion-v3", "plaza-5", 14)
    rows = [v1a, v1b, v2, f, specialty(v1a, 14, "Auditoría"), specialty(f, 15, "Costes"),
            handoff(v1a, 20), handoff(v1a, 21, version=2, supersedes=1), handoff(v1b, 22),
            review(v1a, 25, "keep")]
    before = sample_report(rows)["groups"]
    check.assertEqual((before["voluntarios"]["corrections"], before["fundadores"]["corrections"]), (0, 0))
    check.assertEqual(before["voluntarios"]["deliveries"], 3)
    rows.append(review(v1a, 30))
    first = sample_report(rows)["groups"]["voluntarios"]
    check.assertEqual((first["corrections"], first["corrections_with_specialty"]), (1, 1))
    second = sample_report(rows + [review(v2, 31)])["groups"]
    check.assertEqual((second["voluntarios"]["corrections"], second["fundadores"]["corrections"]), (2, 0))
    result = sample_report(rows + [review(v2, 31), review(f, 32), review(excluded, 33),
                                   review(v1a, 34, identified=False), specialty(v2, 35, "Auditoría")])
    vol, fund = result["groups"]["voluntarios"], result["groups"]["fundadores"]
    check.assertEqual((vol["corrections"], vol["corrections_with_specialty"]), (2, 1))
    check.assertEqual((vol["deliveries"], vol["revisions"]), (3, 1))
    check.assertEqual((fund["corrections"], fund["corrections_with_specialty"]), (1, 1))
    check.assertEqual(fund["deliveries"], 0)
    check.assertEqual(result["teams"], [dict(founders=1, volunteers=2)])
    check.assertEqual((vol["sessions"], vol["unknown"]), (2, 2))
    check.assertEqual((fund["sessions"], fund["unknown"]), (1, 1))
    check.assertEqual(result["correction_scope"], "submission_versions_and_reopenings")
    check.assertNotIn("sesion-v3", str(result))


if __name__ == "__main__":
    root = Path(sys.argv[1])
    setup(root)
    observe_reviews(root)
    reopen_scope()
