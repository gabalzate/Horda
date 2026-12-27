"""T024. Claves locales desechables, proyecto ficticio y protocolo real de ensayo."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import secrets
import sys

from django.core.management import call_command
from django.test import Client

from kit import ensayo
from kit.nucleo import identidad
from pruebas.contract_case import check, mcp
from pruebas.history_case import configure
from pruebas.protocol_examples import examples
from servidor.agentes.contrato import VERSIONS
from servidor.agentes.transportes import create_rest_urls


def check_agent_palette():
    """Cubrir los tonos generados, incluido el antiguo turquesa de Agente-1894."""
    from servidor.investigacion.red import agent_mark

    colors = {agent_mark(f"Agente-{i}")["color"] for i in range(32768)}
    check.assertEqual(len(colors), 12 * 19 * 7)
    # HSL de controversia, provisional, revisión, resuelta, menta, ayuda,
    # investigación y deliberación. Firefox contrasta también los estilos efectivos.
    for color in colors:
        hue = int(re.fullmatch(r"hsl\((\d+) \d+% \d+%\)", color).group(1))
        for state in (3, 27, 47, 128, 158, 178, 209, 268):
            check.assertGreaterEqual(abs((hue - state + 180) % 360 - 180), 7, color)


def exercise(work):
    from servidor.agentes.acreditacion import AccreditedTrial, Proof, payload
    from servidor.investigacion.history import record_version
    from servidor.investigacion.red import agent_mark, network_declaration
    from servidor.telemetria.protocolo import example_protocol
    from servidor.telemetria.registro import register_protocol

    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor
    from servidor.telemetria.models import TrialStart

    old = ("telemetria", "0005_trialstart")
    call_command("migrate", *old, verbosity=0)
    legacy = MigrationExecutor(connection).loader.project_state([old]).apps
    legacy.get_model("telemetria", "TrialStart").objects.create(
        project_id="03", started_at=60, preregistered=True)
    call_command("migrate", verbosity=0)
    check.assertIsNone(TrialStart.objects.get(pk="03").initial_version)
    for event, question in (("E1", "P30"), ("E2", "P31")):
        record_version(project_id="01", event_id=event, question_id=question, version=1,
                       text="¿Cuál es la tarifa?", author_id="Ana", origin="acta",
                       rule_id="R", rule_version=1, reason="Ensayo")
    document = example_protocol()
    registration = dict(project_id="01", author_id="Ana", reason="Ensayo de la muestra",
                        changed_analyses="Cobertura", document=document)
    register_protocol(**registration, expected_revision=0)
    cases = {row.id: row.envelope["input"] for row in examples()}
    resources, trust = ensayo.publish(work, ensayo.artifacts())
    root = work / "instalado"

    def install(name, credit):
        result = ensayo.install(resources, ensayo.BASE + "manual", trust, root, name)
        directory = root / "agentes" / name / "identidad"
        public = identidad.keypair(directory)
        check.assertIn(result["agent_id"], ensayo.preview(result))
        check.assertEqual(identidad.fingerprint(public), result["agent_id"])
        opening = dict(cases["O02-first"], agent_id=result["agent_id"], credit_name=credit,
                       technology=result["technology"])
        return (directory, public), opening

    owner, opening = install("agente-01", "Sol")
    other, anonymous = install("agente-02", None)
    check.assertEqual(opening["alias"], anonymous["alias"])
    check.assertNotEqual(opening["agent_id"], anonymous["agent_id"])
    clock = 0
    trial = AccreditedTrial("01", "E1", clock=lambda: clock)

    def sign(op, body, *, key=owner, event="E1", **grants):
        nonce = trial.challenge(**grants)
        data = payload(trial.project_id, event, nonce, op, {**VERSIONS, "input": body})
        return Proof(nonce, key[1], identidad.sign(key[0], data))

    # El anfitrión asocia la prueba a una sola petición fuera de los dos transportes.
    class Endpoint:
        proof = None

        def dispatch(self, op, envelope):
            return trial.dispatch(op, envelope, proof=self.proof)

    endpoint = Endpoint()
    global urlpatterns
    urlpatterns = create_rest_urls(endpoint.dispatch)
    client = Client(HTTP_HOST="localhost")

    def send(op, body, *, tools=False, error=None, proof=None, **options):
        endpoint.proof = proof if proof is not None else sign(op, body, **options)
        envelope = {**VERSIONS, "input": body}
        if tools:
            reply = mcp(endpoint, op, envelope)
        else:
            response = client.post(f"/api/v1/{op}", envelope, content_type="application/json")
            check.assertEqual(response.status_code, 200)
            reply = response.json()
        endpoint.proof = None
        if error:
            check.assertEqual(reply["error"]["code"], error)
        else:
            return reply["result"]

    invalid = "identity_proof_invalid"
    op = "open_session"
    check.assertIn("result", mcp(endpoint, "explore", {**VERSIONS, "input": {"scope": "public"}}))
    check.assertEqual(mcp(endpoint, op, {**VERSIONS, "input": opening})["error"]["code"], invalid)
    send(op, opening, reviewed_open=opening, key=other, error=invalid)
    send(op, opening, reviewed_open=opening, event="E2", error=invalid)
    send(op, opening, error="preview_required")
    send(op, dict(opening, credit_name="Otro"), reviewed_open=opening, error="preview_required")
    forgery = dict(opening, identity_verified=True)
    send(op, forgery, reviewed_open=forgery, error="invalid_input")
    secret = dict(opening, technology=dict(opening["technology"], credential="ficticia"))
    send(op, secret, reviewed_open=secret, error="invalid_input")
    stale = sign(op, opening, reviewed_open=opening)
    clock = 60
    send(op, opening, proof=stale, error=invalid)
    altered = sign(op, opening, reviewed_open=opening)
    send(op, dict(opening, alias="Falso"), proof=altered, error=invalid)
    check.assertFalse(trial.service.sessions)
    once = sign(op, opening, reviewed_open=opening)
    first = send(op, opening, proof=once)
    send(op, opening, proof=once, tools=True, error=invalid)
    check.assertFalse(first["in_sample"])
    sid = first["session_id"]
    check.assertNotEqual(sid, "ses_1")
    check.assertNotIn(sid, trial.service.context["tracking"][sid])
    check.assertEqual(trial.session_profile(sid, opening["agent_id"])["alias"], "Nube")
    with check.assertRaises(PermissionError):
        trial.session_profile(sid, anonymous["agent_id"])
    check.assertFalse(trial.decisions())
    check.assertNotIn("actor", trial.service.context)
    select = dict(session_id=sid, task_id="task_cost", known_task_version="t2")
    shared = sign("select_task", select)

    def simultaneous(_):
        return trial.dispatch("select_task", {**VERSIONS, "input": select}, proof=shared)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(simultaneous, range(2)))
    check.assertEqual(sum("result" in row for row in responses), 1)
    check.assertIn({"error": {"code": invalid}}, responses)

    study = "set_study_choice"
    yes, no = (dict(cases[key], session_id=sid) for key in ("O03-yes", "O03-no"))
    scope = (sid, "obs-1")
    send(study, yes, error="permission_denied")
    send(study, no, key=other, tools=True, error="session_mismatch")
    pending = sign(study, yes, authorized_study=scope)
    check.assertEqual(send(study, no, tools=True), {"credit_name": "Sol", "in_sample": False})
    send(study, yes, proof=pending, error=invalid)
    check.assertFalse(trial.authorized_sessions("obs-1"))
    check.assertEqual(trial.decisions()[0]["decision"], "declined")

    # La sesión excluida puede completar el encargo y conserva crédito y consumo.
    def contribute(sid, uid, key):
        options = dict(key=key, event=trial.event_id)
        choose = dict(session_id=sid, task_id="task_cost", known_task_version="t2")
        check.assertTrue(send("select_task", choose, **options)["available"])
        reservation = send("reserve_task", dict(cases["O05-first"], session_id=sid),
                           tools=True, **options)["reservation_id"]
        delivery = dict(cases["O09-first"], project_id=trial.project_id, session_id=sid,
                        reservation_id=reservation, delivery_id=uid, task_id="task_cost",
                        task_version="t2", target_version="V4")
        receipt = send("submit_delivery", delivery, **options)
        lookup = send("get_outcome", dict(session_id=sid, delivery_id=uid), tools=True, **options)
        check.assertEqual(lookup["receipt_id"], receipt["receipt_id"])
        progress = dict(cases["O08-partial"], session_id=sid, reservation_id=reservation,
                        progress_id="prg_" + uid)
        send("save_progress", progress, **options)
        send("release_task", dict(session_id=sid, reservation_id=reservation,
                                  progress_id=progress["progress_id"]), tools=True, **options)
        closing = dict(cases["O12-close"], session_id=sid)
        send("close_session", dict(closing, tokens=dict(closing["tokens"], source="observed_by_platform")),
             error="invalid_input", **options)
        check.assertIn(sid, trial.service.offers)
        send("close_session", closing, **options)
        check.assertNotIn(sid, trial.service.offers)
        check.assertEqual(trial.service.usage[sid], cases["O12-close"]["tokens"])
        check.assertEqual(trial.service.deliveries[uid][0], delivery)
        return lookup["credit"]

    check.assertEqual(contribute(sid, "d1", owner)["credit_name"], "Sol")
    with check.assertRaises(PermissionError):
        trial.session_profile(sid, opening["agent_id"])
    credit = trial.public_credit("d1")
    check.assertEqual(credit, dict(agent_id=opening["agent_id"], alias="Nube", credit_name="Sol",
                                   technology=opening["technology"], kit_version=VERSIONS["kit_version"],
                                   session_usage={"confirmed": 1200, "source": "environment"}))
    send(study, no, error="session_closed")
    updated = dict(opening, technology=cases["O02-return"]["technology"])
    second = send(op, updated, tools=True, reviewed_open=updated)
    check.assertEqual(second["agent_id"], first["agent_id"])
    check.assertTrue(second["news"])
    check.assertFalse(second["in_sample"])
    second_yes = dict(yes, session_id=second["session_id"])
    second_scope = (second["session_id"], "obs-1")
    check.assertTrue(send(study, second_yes, authorized_study=second_scope)["in_sample"])
    third = send(op, anonymous, reviewed_open=anonymous, key=other)
    check.assertFalse(third["news"])
    third_yes = dict(yes, session_id=third["session_id"])
    send(study, third_yes, key=other, authorized_study=second_scope, error="permission_denied")
    send(study, third_yes, key=other, tools=True, error="permission_denied")
    check.assertIsNone(contribute(third["session_id"], "d2", other)["credit_name"])
    check.assertNotIn("credit_name", trial.public_credit("d2"))
    check.assertEqual(trial.public_credit("d2")["technology"], anonymous["technology"])
    check.assertEqual(trial.public_credit("d1"), credit)
    check.assertEqual(trial.authorized_sessions("obs-1"), {second["session_id"]})
    # Reiniciar dentro del plazo para distinguir la pérdida de permisos del vencimiento.
    original_trial = trial
    forgotten = dict(opening, credit_name=None)
    held_open = sign(op, forgotten, reviewed_open=forgotten)
    held_study = sign(study, second_yes, authorized_study=second_scope)
    clock += 1
    trial = AccreditedTrial("01", "E1", clock=lambda: clock)
    send(op, forgotten, proof=held_open, error=invalid)
    send(study, second_yes, proof=held_study, tools=True, error=invalid)
    with check.assertRaises(ValueError):
        trial.challenge(authorized_study=second_scope)
    with check.assertRaises(PermissionError):
        trial.session_profile(second["session_id"], opening["agent_id"])
    send(op, forgotten, reviewed_open=forgotten, key=other, error=invalid)
    check.assertFalse(trial.service.sessions)
    fresh = send(op, forgotten, reviewed_open=forgotten)
    fresh_id = fresh["session_id"]
    check.assertNotIn(fresh_id, original_trial.service.sessions)
    check.assertEqual(fresh["agent_id"], opening["agent_id"])
    check.assertNotIn("credit_name", trial.session_profile(fresh_id, opening["agent_id"]))
    check.assertEqual(trial._started, TrialStart.objects.get(pk="01").started_at)
    check.assertEqual(trial._started, 60)
    check.assertFalse(fresh["in_sample"])
    check.assertFalse(trial.authorized_sessions("obs-1"))
    send(study, second_yes, error="session_mismatch")
    fresh_yes = dict(yes, session_id=fresh_id)
    send(study, fresh_yes, error="permission_denied")
    check.assertFalse(trial.decisions())
    check.assertTrue(send(study, fresh_yes, tools=True, authorized_study=(fresh_id, "obs-1"))["in_sample"])
    check.assertEqual(trial.authorized_sessions("obs-1"), {fresh_id})
    # Continuar el escenario de cambios del protocolo en el anfitrión inicial.
    trial = original_trial
    clock -= 1
    check.assertEqual(len(trial.decisions()), 2)
    # La marca del aporte declinado coincide con la de la nueva sesión autorizada.
    check_agent_palette()
    mark = agent_mark(credit["agent_id"])
    check.assertEqual(mark, agent_mark(second["agent_id"]))
    check.assertNotEqual(mark["key"], agent_mark(trial.public_credit("d2")["agent_id"])["key"])
    check.assertEqual(set(mark), {"key", "color", "symbol"})
    for value in (sid, second["session_id"], "Sol", "Nube", "declined", "session_usage"):
        check.assertNotIn(value, str(mark))
    # La respuesta al participante puede contener consumo. La ficha de Red
    # se limita a la identidad y la declaración, incluso si recibe datos extra.
    for data in (credit, trial.public_credit("d2"), trial.session_profile(second["session_id"], first["agent_id"])):
        expected = {k: data[k] for k in ("agent_id", "alias", "kit_version", "technology")}
        check.assertEqual(network_declaration(dict(data, session_id=sid, study_choice="declined",
                                                  in_sample=False, offer=opening["offer"])), expected)
        check.assertIsNone(network_declaration(dict(data, technology=dict(data["technology"], offer="privada"))))

    # Misma clave y otra sesión. El permiso anterior no se traslada.
    fourth = send(op, updated, reviewed_open=updated)
    check.assertFalse(fourth["in_sample"])
    fourth_yes = dict(yes, session_id=fourth["session_id"])
    send(study, fourth_yes, authorized_study=second_scope, error="permission_denied")
    missing = dict(fourth_yes, decision="no_authorization")
    check.assertFalse(send(study, missing, tools=True)["in_sample"])
    check.assertEqual(trial.decisions()[-1]["decision"], "no_authorization")
    with check.assertRaises(ValueError):
        trial.challenge(authorized_study=(second["session_id"], "obs-2"))
    outdated = sign(study, second_yes, authorized_study=second_scope)
    document["study_protocol_version"] = "obs-2"
    document["population"]["event_ids"] = ["E1", "E2"]
    register_protocol(**registration, expected_revision=1)
    send(study, second_yes, proof=outdated, error="study_protocol_outdated")
    current = dict(second_yes, study_protocol_version="obs-2")
    send(study, current, error="permission_denied")
    check.assertFalse(trial.authorized_sessions("obs-2"))
    current_scope = (second["session_id"], "obs-2")
    check.assertTrue(send(study, current, authorized_study=current_scope, tools=True)["in_sample"])
    check.assertEqual(trial.authorized_sessions("obs-2"), {second["session_id"]})
    check.assertFalse(send(study, dict(current, decision="declined"))["in_sample"])
    check.assertFalse(trial.authorized_sessions("obs-2"))
    check.assertEqual(trial.public_credit("d1"), credit)
    check.assertEqual(trial.authorized_sessions("obs-1"), {second["session_id"]})
    # Mismo plazo y versión, pero la pregunta añadida no estaba prerregistrada.
    original_trial = trial
    trial = AccreditedTrial("01", "E2", clock=lambda: clock)
    added = send(op, opening, event="E2", reviewed_open=opening)["session_id"]
    send(study, dict(current, session_id=added), authorized_study=(added, "obs-2"),
         event="E2", tools=True, error="permission_denied")
    trial = original_trial
    # Una firma reciente no vuelve a abrir una reserva vencida.
    request = dict(cases["O05-first"], session_id=second["session_id"])
    lease = send("reserve_task", request)
    check.assertEqual(lease["expires_at"], clock + 600)
    clock += 600
    send("renew_reservation", dict(cases["O06-active"], session_id=second["session_id"],
                                    reservation_id=lease["reservation_id"]), error="reservation_expired")
    clock += 7 * 86400 - 600
    send(study, current, authorized_study=current_scope, error="permission_denied")
    check.assertEqual(trial.public_credit("d1"), credit)
    # El vencimiento sobrevive al reinicio incluso dentro de la población.
    trial = AccreditedTrial("01", "E1", clock=lambda: clock)
    reopened = send(op, opening, reviewed_open=opening)["session_id"]
    send(study, dict(current, session_id=reopened), authorized_study=(reopened, "obs-2"),
         error="permission_denied")
    document["study_protocol_version"] = "obs-3"
    document["population"]["event_ids"] = ["E1"]
    document["period"]["duration_days"] = 14
    amendment = register_protocol(**registration, expected_revision=2)
    check.assertEqual(json.loads(amendment.affected_questions), ["P30", "P31"])
    send(study, dict(current, session_id=reopened, study_protocol_version="obs-3"),
         authorized_study=(reopened, "obs-3"), error="permission_denied")

    # El retroceso del reloj tampoco vuelve a habilitar la misma pregunta.
    clock -= 1
    trial = AccreditedTrial("01", "E1", clock=lambda: clock)
    back = send(op, opening, reviewed_open=opening)["session_id"]
    send(study, dict(current, session_id=back, study_protocol_version="obs-3"),
         authorized_study=(back, "obs-3"), tools=True, error="permission_denied")
    clock += 1

    # Un reinicio del anfitrión no vuelve a asignar el identificador de la sesión cerrada.
    trial = AccreditedTrial("01", "E1", clock=lambda: clock)
    forgotten = dict(opening, credit_name=None)
    fresh = send(op, forgotten, reviewed_open=forgotten)
    check.assertNotEqual(fresh["session_id"], sid)
    check.assertNotIn("credit_name", trial.session_profile(fresh["session_id"], opening["agent_id"]))
    send("select_task", select, error="session_mismatch")

    # Control aparte. Un registro tardío no incluye sesiones de otro proyecto.
    record_version(project_id="02", event_id="E3", question_id="P30", version=1,
                   text="¿Qué incluye?", author_id="Ana", origin="acta",
                   rule_id="R", rule_version=1, reason="Control")
    trial = AccreditedTrial("02", "E3", clock=lambda: clock)
    late = send(op, opening, event="E3", reviewed_open=opening)
    # Antes de registrar un protocolo, O02 y O04 siguen disponibles con firma propia.
    check.assertFalse(late["in_sample"])
    profile = trial.session_profile(late["session_id"], opening["agent_id"])
    check.assertEqual(profile["alias"], opening["alias"])
    anchor = TrialStart.objects.get(pk="02")
    check.assertFalse(anchor.preregistered)
    check.assertIsNone(anchor.initial_version)
    yes = dict(yes, session_id=late["session_id"])
    scope = (late["session_id"], "obs-1")
    with check.assertRaises(ValueError):
        trial.challenge(authorized_study=scope)
    direct = dict(select, session_id=late["session_id"])
    send("select_task", direct, error=invalid, proof=sign("select_task", select, event="E3"))
    check.assertTrue(send("select_task", direct, event="E3", tools=True)["available"])
    check.assertFalse(trial.decisions())
    document = example_protocol()
    document["population"]["event_ids"] = ["E3"]
    register_protocol(**dict(registration, project_id="02", document=document), expected_revision=0)
    send(study, yes, authorized_study=scope, event="E3", error="permission_denied")
    check.assertFalse(trial.authorized_sessions("obs-1"))
    trial = AccreditedTrial("02", "E3", clock=lambda: clock)
    send(study, yes, event="E3", error="session_mismatch")
    fresh_sid = send(op, opening, event="E3", reviewed_open=opening)["session_id"]
    send(study, dict(yes, session_id=fresh_sid), authorized_study=(fresh_sid, "obs-1"),
         event="E3", tools=True, error="permission_denied")
    check.assertFalse(trial.authorized_sessions("obs-1"))
    # El booleano histórico de 0005 no acredita una versión, aun dentro de plazo.
    clock = 61
    record_version(project_id="03", event_id="E4", question_id="P30", version=1,
                   text="¿Qué incluye?", author_id="Ana", origin="acta",
                   rule_id="R", rule_version=1, reason="Migración")
    document["population"]["event_ids"] = ["E4"]
    register_protocol(**dict(registration, project_id="03", document=document), expected_revision=0)
    trial = AccreditedTrial("03", "E4", clock=lambda: clock)
    migrated = send(op, opening, event="E4", reviewed_open=opening)["session_id"]
    send(study, dict(yes, session_id=migrated), authorized_study=(migrated, "obs-1"),
         event="E4", error="permission_denied")

    # Salida durante el cambio de versión del estudio en un proyecto aparte.
    record_version(project_id="04", event_id="E5", question_id="P30", version=1,
                   text="¿Qué incluye?", author_id="Ana", origin="acta",
                   rule_id="R", rule_version=1, reason="Cambio de fase")
    phase = example_protocol()
    phase["population"]["event_ids"] = ["E5"]
    phase_registration = dict(registration, project_id="04", document=phase)
    register_protocol(**phase_registration, expected_revision=0)
    trial = AccreditedTrial("04", "E5", clock=lambda: clock)
    # Un reto de apertura presentado en una lectura se agota sin abrir ni leer.
    nonce = trial.challenge(reviewed_open=opening)
    read = dict(tracking_id="consulta")
    message = payload(trial.project_id, trial.event_id, nonce, "founder_progress", read)
    proof = Proof(nonce, owner[1], identidad.sign(owner[0], message))
    check.assertFalse(trial.verify_read("founder_progress", read, proof=proof, identity=opening["agent_id"]))
    message = payload(trial.project_id, trial.event_id, nonce, op, {**VERSIONS, "input": opening})
    send(op, opening, proof=Proof(nonce, owner[1], identidad.sign(owner[0], message)), error=invalid)
    leaving = send(op, opening, event="E5", reviewed_open=opening)["session_id"]
    accept = dict(cases["O03-yes"], session_id=leaving)
    check.assertTrue(send(study, accept, event="E5", authorized_study=(leaving, "obs-1"))["in_sample"])
    check.assertEqual(trial.authorized_sessions("obs-1"), {leaving})
    held_before = sign(study, accept, event="E5", authorized_study=(leaving, "obs-1"))
    phase["study_protocol_version"] = "obs-2"
    register_protocol(**phase_registration, expected_revision=1)
    renewed = dict(accept, study_protocol_version="obs-2")
    held_after = sign(study, renewed, event="E5", authorized_study=(leaving, "obs-2"))
    other_open = sign(op, anonymous, key=other, event="E5", reviewed_open=anonymous)
    check.assertEqual(contribute(leaving, "d3", owner)["credit_name"], "Sol")
    previous_credit = trial.public_credit("d3")
    check.assertEqual(previous_credit["credit_name"], "Sol")

    # El reloj sigue fijo. El cierre invalida ambos permisos antes de que caduquen.
    send(study, accept, proof=held_before, error=invalid)
    send(study, renewed, proof=held_after, tools=True, error=invalid)
    with check.assertRaises(ValueError):
        trial.challenge(authorized_study=(leaving, "obs-2"))
    check.assertEqual(trial.authorized_sessions("obs-1"), {leaving})
    check.assertFalse(trial.authorized_sessions("obs-2"))

    # El mismo agente vuelve sin nombre de crédito y rechaza el estudio nuevo.
    comeback = dict(opening, technology=cases["O02-return"]["technology"], credit_name=None)
    returned = send(op, comeback, event="E5", reviewed_open=comeback, tools=True)
    back_sid = returned["session_id"]
    check.assertNotEqual(back_sid, leaving)
    check.assertEqual(returned["agent_id"], opening["agent_id"])
    check.assertFalse(returned["in_sample"])
    with check.assertRaises(PermissionError):
        trial.session_profile(leaving, returned["agent_id"])
    profile = trial.session_profile(back_sid, returned["agent_id"])
    check.assertEqual(profile["technology"], comeback["technology"])
    check.assertNotIn("credit_name", profile)
    send(study, dict(renewed, session_id=back_sid), event="E5", error="permission_denied")
    check.assertFalse(trial.authorized_sessions("obs-2"))
    refused = dict(renewed, session_id=back_sid, decision="declined")
    check.assertFalse(send(study, refused, event="E5", tools=True)["in_sample"])
    check.assertIsNone(contribute(back_sid, "d4", owner)["credit_name"])
    new_credit = trial.public_credit("d4")
    check.assertNotIn("credit_name", new_credit)
    check.assertEqual(new_credit["agent_id"], previous_credit["agent_id"])
    check.assertEqual(new_credit["technology"], comeback["technology"])
    check.assertEqual(previous_credit["technology"], opening["technology"])
    check.assertEqual(trial.public_credit("d3"), previous_credit)

    # La apertura de otro agente sigue vigente, sin autorizar su inclusión.
    silent = send(op, anonymous, proof=other_open)["session_id"]
    send(study, dict(renewed, session_id=silent), key=other, event="E5", error="permission_denied")
    unanswered = dict(renewed, session_id=silent, decision="no_authorization")
    check.assertFalse(send(study, unanswered, key=other, event="E5")["in_sample"])
    check.assertFalse(trial.authorized_sessions("obs-2"))
    check.assertEqual(trial.authorized_sessions("obs-1"), {leaving})
    check.assertEqual([(row["session_id"], row["version"], row["decision"]) for row in trial.decisions()],
                      [(leaving, "obs-1", "accepted"), (back_sid, "obs-2", "declined"),
                       (silent, "obs-2", "no_authorization")])
    print("2 claves · 4 sesiones · 2 aportes · 3 versiones de estudio · control de registro tardío")
    print("Cambio de versión · 3 sesiones · 2 aportes · crédito original conservado")


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    configure("sqlite3", folder, ROOT_URLCONF=__name__, ALLOWED_HOSTS=["localhost"],
              SECRET_KEY=secrets.token_urlsafe(48), MIDDLEWARE=[])
    exercise(folder)
