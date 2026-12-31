"""La Horda · Intentos de ensayo sobre bases privadas. Sin cola ni proveedor."""
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import time
import unittest
from unittest.mock import patch


@unittest.skipUnless(find_spec("django"), "Falta Django")
class IntentoTests(unittest.TestCase):
    def test_reserva_deposito_y_conciliacion(self):
        self.run_phases("inicio", "recuperar")

    def test_dos_proyectos_tras_reinicio(self):
        self.run_phases("proyectos", "conciliar", "confirmar")

    def run_phases(self, *phases):
        with tempfile.TemporaryDirectory(prefix="intentos-") as root:
            for phase in phases:
                result = subprocess.run([sys.executable, "-B", "-W", "error", "-m", "pruebas.test_intentos",
                                         root, phase], text=True, capture_output=True, timeout=40,
                                        env=dict(PATH=os.defpath, TMPDIR=root, LA_HORDA_SOLO_FICTICIOS="1"))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("OK " + phase, result.stdout)


def exercise():
    from django.core.exceptions import PermissionDenied
    from django.core.management import call_command
    from django.db import connection, transaction
    from django.db.migrations.exceptions import IrreversibleError
    from django.db.migrations.loader import MigrationLoader
    from pruebas.actividad_panel import check_tracking
    from pruebas.asignacion_aportes_case import simultaneous
    from pruebas.panel_case import pause
    from pruebas.portal_case import check
    from pruebas.round_case import sample_admin
    from servidor.administracion.proyectos import activate
    from servidor.agentes import canales, catalogo, ejecucion, fundadores, intentos, mercado, planificacion
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderAttempt, FounderEvent
    from servidor.investigacion.acciones import timeline

    admin = sample_admin()
    loader = MigrationLoader(connection)
    hoja = ("agentes", "0012_recuperar_critica")
    check.assertEqual(loader.graph.leaf_nodes("agentes"), [hoja])
    check.assertIn(("agentes", "0009_founder_attempt"), loader.graph.forwards_plan(hoja))
    call_command("migrate", "agentes", "0008", verbosity=0)
    project, other = [activate(user=admin, question="¿Cuánto demora el bus de la isla?") for _ in range(2)]
    key, event = project.pk, project.root_id
    first = timeline(key).get()
    call_command("migrate", "agentes", "0009", verbosity=0)
    check.assertEqual(timeline(key).get(), first)
    call_command("migrate", "agentes", verbosity=0)
    check.assertEqual(timeline(key).get(), first)
    limits = dict(estimated_minutes=6, estimated_tokens=90, margin=10)
    check_tracking(project, other, admin, "created")
    planificacion.enable(key, event, user=admin, **limits)
    check_tracking(project, other, admin, "missing_resources")
    now = int(time())
    identities = {name: "perfil-" + name for name in catalogo.profiles()}
    rates = {model: dict(version="ensayo", input=2, output=3, cache=1) for model in catalogo.profiles().values()}
    window = dict(period_start=now-1, period_end=now+86400)
    for profile in catalogo.applicable(rates=rates, now=now, **window).values():
        check.assertFalse(profile["provider_valid"] or profile["authorizes_inference"])
        check.assertEqual(profile["rate_state"], "unverified_rate")
    fundadores.connect(user=admin, daily_tokens=500, included_micros=1000000, included_only=True,
                       rates=rates, identities=identities, reason="Ficha ficticia", **window)
    check.assertFalse(fundadores.summary(user=admin)["inference_authorized"])
    atlas, nara = [mercado.Session(identities[name], name, frozenset({"planning"}), 60, 100)
                   for name in ("Atlas", "Nara")]
    tech = dict(model="Ensayo", model_version=None, environment_version="1",
                instructions_version="2", source="agent")
    for session in (atlas, nara):
        canales.join_channel(key, event, session=session, profile=dict(
            agent_id=session.agent_id, alias=session.session_id, technology=tech, kit_version="0.5.0"))
    offer = planificacion.prepare(key, event)
    # La convocatoria manual existe y el fondo está conectado. Ni su propio
    # identificador permite usarla como permiso de ejecución en esta versión.
    manual = timeline(key, event_id=event).get(kind="planning.enable")
    scope = dict(project_id=key, event_id=event, target_version="V1", execution_id=manual.pk.hex,
                 task_id=offer["task_id"], task_version=offer["task_version"])
    args = dict(session=atlas, request_id="original-1", run_id="turno-1", slot_id="slot_1")
    with check.assertRaises(PermissionDenied):
        intentos.iniciar_intento(**scope, **args)
    check.assertFalse(timeline(key).filter(kind__in=("execution.start", "market.reserve")).exists())
    check.assertFalse(FounderAttempt.objects.exists())
    check.assertFalse(FounderEvent.objects.filter(kind="start").exists())
    check.assertEqual(fundadores.summary(user=admin)["reserved_tokens"], 0)
    grant = ejecucion.start(key, event, user=admin, **limits)
    scope["execution_id"] = grant["execution_id"]
    check_tracking(project, other, admin, "waiting")
    for field in ("target_version", "execution_id", "task_version", "task_id"):
        with check.assertRaises(Rejected):
            intentos.iniciar_intento(**(scope | {field: "otra"}), **args)
    with patch.object(FounderAttempt.objects, "create", side_effect=RuntimeError("corte")):
        with check.assertRaises(RuntimeError):
            intentos.iniciar_intento(**scope, **args)
    check.assertEqual(FounderEvent.objects.count(), 1)
    check.assertFalse(timeline(key).filter(kind="market.reserve").exists())

    a, b = simultaneous(lambda _: intentos.iniciar_intento(**scope, **args), range(2))
    check.assertEqual(a.pk, b.pk)
    check.assertNotEqual(a.permission_sequence, manual.sequence)
    check.assertEqual(FounderEvent.objects.get(kind="start").data["reservation_id"], a.reservation_id)
    check.assertEqual(a.permission_sequence, timeline(key).get(kind="execution.start").sequence)
    with check.assertRaises(Rejected):
        intentos.iniciar_intento(**scope, **dict(args, slot_id="slot_2"))
    with check.assertRaises(Rejected):
        intentos.iniciar_intento(**scope, **dict(args, request_id="otro", run_id="otro"))
    with check.assertRaises(PermissionDenied):
        intentos.iniciar_intento(**scope, **dict(args, session=nara))
    uid = dict(session=atlas, request_id=a.request_id)

    def claim(_):
        result = intentos.reclamar_intento(key, **uid)
        check.assertFalse(connection.in_atomic_block)
        return result

    with transaction.atomic(), check.assertRaises(RuntimeError):
        claim(0)
    winners = simultaneous(claim, range(2))
    check.assertEqual([w.pk for w in winners if w], [a.pk])
    check.assertIsNone(claim(0))
    pending = check_tracking(project, other, admin, "waiting")
    check.assertEqual(pending["coverage"]["founder_reserved_tokens"], 100)
    check.assertIsNone(pending["measured_tokens"])
    proposal = dict(general_objective="Medir la espera", specific_objectives=["Contar turnos"],
                    assumptions=[], sources=[])
    response = dict(scope, reservation_id=a.reservation_id, run_id=a.run_id,
                    request_id=a.request_id, proposal=proposal)

    def send(data=response, **options):
        return intentos.depositar_respuesta(key, response=data, **uid, **options)

    for field in (*scope, "reservation_id", "request_id", "run_id"):
        with check.assertRaises(Rejected):
            send(dict(response, **{field: "inválido"}))
    pause(project, admin, "pause")
    with check.assertRaises((PermissionDenied, Rejected, ValueError)):
        send()
    pause(project, admin, "resume")
    expires = timeline(key).get(kind="market.reserve").data["expires_at"]
    deposit = planificacion.deposit
    with patch.object(planificacion, "deposit", wraps=deposit) as observed:
        with check.assertRaises(Rejected) as expired:
            send(now=expires)
        check.assertEqual(expired.exception.error["code"], "reservation_expired")
        observed.assert_not_called()

    # Si vence durante O07, incluso un acuse ya escrito debe revertirse.
    with patch.object(intentos, "time", return_value=expires - 1) as clock:
        def expire_on_receipt(*args):
            result = deposit(*args)
            check.assertTrue(connection.in_atomic_block)
            check.assertTrue(timeline(key).filter(kind="planning.receipt").exists())
            clock.return_value = expires
            return result

        with patch.object(planificacion, "deposit", side_effect=expire_on_receipt) as observed:
            with check.assertRaises(Rejected) as expired:
                send()
            check.assertEqual(expired.exception.error["code"], "reservation_expired")
            observed.assert_called_once()
    a.refresh_from_db()
    check.assertEqual((a.state, a.response, a.receipt, a.usage), ("enviando", None, None, None))
    check.assertFalse(timeline(key).filter(kind__in=("round.initial", "planning.receipt")).exists())
    check.assertIsNone(claim(0))
    expired_summary = fundadores.summary(user=admin)
    check.assertEqual((expired_summary["reserved_tokens"], expired_summary["spent_micros"],
                       expired_summary["confirmed_tokens"]), (100, 0, 0))
    check.assertFalse(FounderEvent.objects.filter(kind="settle").exists())
    with patch.object(FounderAttempt, "save", side_effect=RuntimeError("corte tras O07")):
        with check.assertRaises(RuntimeError):
            send()
    check.assertFalse(timeline(key).filter(kind__in=("round.initial", "planning.receipt")).exists())
    check.assertIsNone(intentos.recuperar_acuse(key, **uid))
    check.assertEqual(fundadores.summary(user=admin)["reserved_tokens"], 100)
    ack = send()
    check.assertEqual(send(), ack)
    with check.assertRaises(Rejected):
        send(dict(response, proposal={}))
    with check.assertRaises(PermissionDenied):
        intentos.recuperar_acuse(other.pk, **uid)
    with check.assertRaises(PermissionDenied):
        intentos.recuperar_acuse(key, **dict(uid, session=nara))
    check.assertEqual(timeline(key).get(kind="round.initial").sequence, ack["sequence"])
    check.assertEqual(timeline(key).get(kind="planning.receipt").data["request_id"], a.request_id)
    view = check_tracking(project, other, admin, "work_recorded")
    check.assertEqual(view["steps"][0]["activity"]["last"]["sequence"], ack["sequence"])
    check.assertEqual(check_tracking(project, other, admin, "waiting", cut=pending["cut"]),
                      dict(pending, mode="historical"))
    second = intentos.iniciar_intento(**scope, session=nara, request_id="original-2", run_id="turno-2",
                                      slot_id="slot_2")
    uid2 = dict(session=nara, request_id=second.request_id)
    intentos.reclamar_intento(key, **uid2)
    lost = intentos.marcar_incierto(key, **uid2)
    check.assertEqual((lost.state, lost.usage, lost.receipt), ("incierto", None, None))
    check.assertIsNone(intentos.reclamar_intento(key, **uid2))
    check.assertEqual(fundadores.summary(user=admin)["pending_runs"], 2)
    waiting = check_tracking(project, other, admin, "work_recorded")
    check.assertEqual(waiting["coverage"]["founder_reserved_tokens"], 200)
    check_pending(waiting, admin)
    with check.assertRaises(IrreversibleError):
        call_command("migrate", "agentes", "0008", verbosity=0)
    check.assertEqual(FounderAttempt.objects.count(), 2)
    anteriores = list(FounderAttempt.objects.order_by('pk').values())
    call_command('migrate', 'agentes', '0011', verbosity=0)
    anterior = loader.project_state([('agentes', '0011_turn_policies')]).apps.get_model('agentes', 'SessionBudget')
    presupuesto = anterior.objects.create(project_id=key, owner_id=admin.pk, execution=grant['execution_id'],
                                          revision=2, movements=['inicio'], agents={'Atlas': {'asignado': 500}},
                                          turn_policies=['automatico'])
    datos = anterior.objects.values().get(pk=presupuesto.pk)
    call_command('migrate', *hoja, verbosity=0)
    vigente = loader.project_state([hoja]).apps.get_model('agentes', 'SessionBudget')
    check.assertEqual(vigente.objects.values().get(pk=presupuesto.pk), dict(datos, critique_retry_attempt=None))
    check.assertEqual(list(FounderAttempt.objects.order_by('pk').values()), anteriores)
    print("OK inicio", key, event, grant["execution_id"], pending["cut"], ack["sequence"])


def check_pending(report, admin):
    """El panel y el kit explican por qué el motor conserva la reserva de P1."""
    from kit import planificar
    from pruebas.portal_case import check
    from servidor.investigacion.motor import advance, read_round

    key = report["project_id"]
    step, = report["steps"]
    reading = read_round(key, step["event_id"], user=admin)
    decision = advance(key, step["event_id"], reading=reading, target_version="V1",
                       request_id="consulta", cut=report["cut"])
    check.assertEqual((reading["state"]["status"], decision.step), ("pending_outcome", "wait"))
    check.assertEqual(step["action"], "pending_outcome")
    check.assertIn("conciliación", step["reason"])
    kit = planificar.execute(None, "observar", dict(project_id=key), review=check.fail)
    # Solo el kit añade el estado instantáneo de la cola a la proyección del panel.
    check.assertEqual(dict(kit, live_queue=None), dict(report, live_queue=None))


def recover():
    from pruebas.asignacion_aportes_case import simultaneous
    from pruebas.portal_case import check
    from pruebas.round_case import sample_admin
    from servidor.agentes import fundadores, intentos, mercado
    from servidor.agentes.models import FounderAttempt, FounderEvent
    from servidor.administracion.observatorio import observe
    from servidor.investigacion.acciones import timeline

    a, b = FounderAttempt.objects.order_by("pk")

    def identify(row):
        return dict(session=mercado.Session(row.holder_id, row.session_id, frozenset({"planning"}), 60, 100),
                    request_id=row.request_id)

    key = a.project_id
    check.assertIsNone(intentos.reclamar_intento(key, **identify(b)))
    check.assertIsNone(intentos.recuperar_acuse(key, **identify(b)))
    check.assertEqual(intentos.recuperar_acuse(key, **identify(a)), a.receipt)
    counts = dict(input_tokens=4, cache_tokens=1, output_tokens=7)

    pending = observe(key)
    check_pending(pending, sample_admin())

    def settle(_):
        return intentos.conciliar_intento(key, **identify(a), **counts)

    check.assertCountEqual(simultaneous(settle, range(2)), [True, False])
    with check.assertRaises(ValueError):
        intentos.conciliar_intento(key, **identify(a), **dict(counts, input_tokens=8))
    check.assertEqual(FounderEvent.objects.filter(kind="settle").count(), 1)
    a.refresh_from_db()
    b.refresh_from_db()
    check.assertEqual(a.usage, dict(source="adapter", state="measured", **counts))
    check.assertIsNotNone(a.reconciled_at)
    check.assertEqual((b.state, b.usage, b.receipt, b.reconciled_at), ("incierto", None, None, None))
    summary = fundadores.summary(user=sample_admin())
    check.assertEqual((summary["confirmed_tokens"], summary["reserved_tokens"], summary["spent_micros"]),
                      (12, 100, 30))
    report = observe(key)
    check.assertEqual((report["measured_tokens"], report["coverage"]["founder_reserved_tokens"]), (12, 100))
    check.assertEqual(report["coverage"]["founders"]["runs"], 2)
    check_pending(report, sample_admin())
    check.assertEqual(observe(key, cut=pending["cut"]), dict(pending, mode="historical", live_queue=None))
    # El original tardío no basta para abrir la ronda sin conciliar su consumo.
    from pruebas.test_propuestas import current
    response = {k: getattr(b, k) for k in (*intentos.AMBITO, "request_id", "reservation_id", "run_id")}
    response["proposal"] = current(general_objective="Comparar frecuencias del bus",
                                   specific_objectives=["Medir intervalos"],
                                   activities=[dict(objective_index=0, text="Registrar salidas",
                                                    criterion="Dos turnos observados")],
                                   assumptions=[], sources=[])
    def retry(_):
        return intentos.depositar_respuesta(key, **identify(b), response=response)

    ack, repeated = simultaneous(retry, range(2))
    check.assertEqual(ack, repeated)
    check.assertEqual(timeline(key).filter(kind="planning.receipt", data__request_id=b.request_id).count(), 1)
    check.assertEqual(intentos.recuperar_acuse(key, **identify(b)), ack)
    check.assertIsNone(intentos.reclamar_intento(key, **identify(b)))
    b.refresh_from_db()
    check.assertEqual((b.state, b.response, b.usage, b.reconciled_at), ("completado", response, None, None))
    late = observe(key)
    check_pending(late, sample_admin())
    check.assertEqual(late["steps"][0]["activity"]["proposals"], 2)
    check.assertTrue(intentos.conciliar_intento(key, **identify(b), **counts))
    check.assertFalse(intentos.conciliar_intento(key, **identify(b), **counts))
    resumed = observe(key)
    check.assertEqual(resumed["steps"][0]["action"], "reveal")
    check.assertEqual((resumed["measured_tokens"], resumed["coverage"]["founder_reserved_tokens"]), (24, 0))
    check.assertEqual(observe(key, cut=report["cut"]), dict(report, mode="historical", live_queue=None))
    check.assertEqual(observe(key, cut=late["cut"]), dict(late, mode="historical", live_queue=None))
    final = fundadores.summary(user=sample_admin())
    check.assertEqual((final["confirmed_tokens"], final["reserved_tokens"], final["spent_micros"]),
                      (24, 0, 60))
    check.assertEqual(FounderEvent.objects.filter(kind="settle").count(), 2)
    check.assertFalse(intentos.conciliar_intento(key, **identify(b), **counts))
    check.assertEqual(fundadores.summary(user=sample_admin()), final)
    check.assertEqual(intentos.recuperar_acuse(key, **identify(b)), ack)
    print("OK recuperar", a.receipt, report["coverage"]["founders"])


# Tarifa ficticia por token de entrada, caché y salida (2, 1 y 3 microcréditos).
# Cada reserva incluye un margen de 10 tokens.
ATLAS = dict(input_tokens=6, cache_tokens=1, output_tokens=3)  # 10 tokens, 22 microcréditos
NARA = dict(input_tokens=5, cache_tokens=2, output_tokens=8)   # 15 tokens, 36 microcréditos


def prepare_projects(admin, sessions, now):
    """Dos P1 homónimas, misma versión y plaza, distinto proyecto y titular."""
    from pruebas.portal_case import check
    from servidor.administracion.proyectos import activate
    from servidor.agentes import canales, catalogo, ejecucion, fundadores, intentos, planificacion

    profiles = catalogo.profiles()
    identities = {name: "perfil-" + name for name in profiles}
    rates = {model: dict(version="ensayo", input=2, output=3, cache=1) for model in profiles.values()}
    fundadores.connect(user=admin, daily_tokens=500, included_micros=10000, included_only=True,
                       rates=rates, identities=identities, reason="Dos proyectos ficticios", now=now,
                       period_start=now - 1, period_end=now + 86400)
    tech = dict(model="Ensayo", model_version=None, environment_version="1",
                instructions_version="2", source="agent")
    for name, estimate in (("Atlas", 90), ("Nara", 60)):
        project = activate(user=admin, question="¿Cuánto demora el bus de la isla?")
        key, event = project.pk, project.root_id
        grant = ejecucion.start(key, event, user=admin, estimated_minutes=6, estimated_tokens=estimate,
                                margin=10, now=now)
        offer = planificacion.prepare(key, event, now=now)
        session = sessions[name]
        canales.join_channel(key, event, session=session, profile=dict(
            agent_id=session.agent_id, alias=name, technology=tech, kit_version="0.5.0"))
        scope = dict(project_id=key, event_id=event, execution_id=grant["execution_id"],
                     task_id=offer["task_id"], target_version="V1", task_version="t1")
        owner = dict(session=session, request_id="peticion-" + name)
        attempt = intentos.iniciar_intento(**scope, **owner, run_id="turno-" + name, slot_id="slot_1", now=now)
        check.assertEqual(intentos.reclamar_intento(key, **owner, now=now), attempt)
        proposal = dict(general_objective="Estudiar la espera en " + name, specific_objectives=["Contar turnos"],
                        assumptions=[], sources=[])
        response = dict(scope, request_id=attempt.request_id, reservation_id=attempt.reservation_id,
                        run_id=attempt.run_id, proposal=proposal)
        ack = intentos.depositar_respuesta(key, **owner, response=response, now=now)
        check.assertEqual(intentos.recuperar_acuse(key, **owner), ack)


def project_record(attempt, session, admin, now, *, counts, tokens, spent, reserved):
    """Contrastar el acuse con la autorización, el original, la plaza y el libro del fondo."""
    from pruebas.portal_case import check
    from servidor.administracion.observatorio import observe, task_usage
    from servidor.agentes import intentos, mercado
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    key, rid = attempt.project_id, attempt.reservation_id
    rows = timeline(key)
    grant = rows.get(kind="execution.start")
    check.assertEqual((grant.pk.hex, grant.sequence), (attempt.execution_id, attempt.permission_sequence))
    check.assertEqual((attempt.target_version, attempt.task_version), ("V1", "t1"))
    lease = rows.get(kind="market.reserve")
    original = rows.get(kind="round.initial")
    bound = rows.get(kind="planning.receipt")
    for row in (lease, original, bound):
        check.assertEqual((row.actor_id, row.event_id), (session.agent_id, attempt.event_id))
    check.assertEqual((lease.data["session_id"], lease.data["reservation_id"], lease.data["founder"]),
                      (session.session_id, rid, True))
    check.assertEqual((lease.data["slot_id"], lease.data["agent_id"]), ("slot_1", session.agent_id))
    for field in ("task_id", "task_version", "target_version"):
        check.assertEqual(lease.data[field], getattr(attempt, field))
        check.assertEqual(grant.data[field], getattr(attempt, field))
    for field in (*intentos.AMBITO, "request_id", "reservation_id", "run_id"):
        check.assertEqual(attempt.response[field], getattr(attempt, field))
    check.assertEqual((attempt.holder_id, attempt.session_id, attempt.state),
                      (session.agent_id, session.session_id, "completado"))
    check.assertEqual(original.data, attempt.response["proposal"])
    ack = dict(request_id=attempt.request_id, sequence=original.sequence)
    check.assertEqual(bound.data, dict(ack, reservation_id=rid))
    check.assertEqual(attempt.receipt, ack)
    check.assertEqual(intentos.recuperar_acuse(key, session=session, request_id=attempt.request_id), ack)
    ledger = list(FounderEvent.objects.filter(data__project_id=key).order_by("sequence"))
    check.assertEqual([entry.kind for entry in ledger], ["start"] if reserved else ["start", "settle"])
    for entry in ledger:
        check.assertEqual((entry.actor_id, entry.data["agent_id"], entry.data["session_id"],
                           entry.data["run_id"], entry.data["reservation_id"]),
                          (session.agent_id, session.agent_id, session.session_id, attempt.run_id, rid))
    if reserved:
        check.assertEqual((attempt.usage, attempt.reconciled_at), (None, None))
        check.assertFalse(rows.filter(kind="market.release").exists())
    else:
        check.assertIsNotNone(attempt.reconciled_at)
        check.assertEqual(attempt.usage, dict(source="adapter", state="measured", **counts))
        check.assertEqual((ledger[-1].data["tokens"], ledger[-1].data["micros"]), (tokens, spent))
        check.assertEqual(rows.get(kind="market.release").data["reservation_id"], rid)
    report = observe(key)
    usage = task_usage(key, attempt.task_id, attempt.task_version, user=admin)
    check.assertEqual((usage["spent_micros"], usage["reserved_micros"]), (spent, 3 * reserved))
    for view in (usage, report["coverage"]):
        check.assertEqual((view["founders"]["measured"], view["founder_reserved_tokens"],
                           view["founders"]["runs"], view["volunteers"]["runs"]), (tokens, reserved, 1, 0))
    occupancy = mercado.occupancy(key, until=report["cut"], now=now)
    check.assertEqual(occupancy, (dict(founders=int(bool(reserved)), participants=0),
                                  [(rid, lease.data["expires_at"])] if reserved else []))
    return dict(usage=usage, attempt=attempt.pk, receipt=ack, reservation=rid, project=key,
                event=attempt.event_id, execution=attempt.execution_id, run=attempt.run_id,
                history=rows.count(), ledger=[entry.pk for entry in ledger])


def two_projects(root, phase):
    """Comparar cada proyecto antes y después de conciliar el segundo en otro proceso."""
    from dataclasses import replace
    from django.core.exceptions import PermissionDenied
    from servidor.administracion.observatorio import task_usage
    from pruebas.portal_case import check
    from pruebas.round_case import sample_admin
    from servidor.agentes import fundadores, intentos, mercado
    from servidor.agentes.models import FounderAttempt, FounderEvent

    admin = sample_admin()
    sessions = {name: mercado.Session("perfil-" + name, "sesion-" + name, frozenset({"planning"}), 60, 100)
                for name in ("Atlas", "Nara")}
    saved = root / "proyectos.json"
    if phase == "proyectos":
        prepare_projects(admin, sessions, int(time()))
    # El reloj del ensayo queda fijado al inicio, incluso si cambia el día entre procesos.
    now = FounderEvent.objects.filter(kind="start").earliest("sequence").data["at"]
    check.assertEqual(FounderAttempt.objects.count(), 2)
    left, right = [FounderAttempt.objects.get(request_id="peticion-" + name) for name in sessions]
    a, b = [dict(session=sessions[name], request_id="peticion-" + name) for name in sessions]

    def settle(row, owner, counts):
        check.assertTrue(intentos.conciliar_intento(row.project_id, **owner, **counts, now=now))
        mercado.release_task(row.project_id, session=owner["session"], reservation_id=row.reservation_id,
                             reason="Trabajo conciliado", now=now)

    def state(finished):
        left.refresh_from_db()
        right.refresh_from_db()
        first = project_record(left, sessions["Atlas"], admin, now, counts=ATLAS, tokens=10, spent=22, reserved=0)
        other = project_record(right, sessions["Nara"], admin, now, counts=NARA, tokens=15 if finished else 0,
                               spent=36 if finished else 0, reserved=0 if finished else 70)
        for key in ("attempt", "reservation", "project", "event", "execution", "run", "receipt"):
            check.assertNotEqual(first[key], other[key], key)
        total = fundadores.summary(user=admin, now=now)
        balance = [total[k] for k in ("confirmed_tokens", "reserved_tokens", "available_tokens",
                                     "spent_micros", "reserved_micros", "available_micros", "pending_runs")]
        check.assertEqual(balance, [25, 0, 475, 58, 0, 9942, 0] if finished else [10, 70, 420, 22, 210, 9768, 1])
        return dict(first=first, other=other, balance=balance)

    if phase == "proyectos":
        settle(left, a, ATLAS)
        current = state(False)
    else:
        before = json.loads(saved.read_text())
        check.assertEqual(state(phase == "confirmar"), before)
        for mine, other, owner, wrong, counts in ((left, right, a, b, ATLAS), (right, left, b, a, NARA)):
            with check.assertRaises(PermissionDenied):
                intentos.recuperar_acuse(other.project_id, **owner)
            with check.assertRaises(PermissionDenied):
                intentos.conciliar_intento(other.project_id, **owner, **counts, now=now)
            # Variar solo el titular o solo la sesión. No basta con rechazar
            # la combinación de un proyecto y una identidad ajenos.
            for field in ("agent_id", "session_id"):
                stranger = replace(owner["session"], **{field: getattr(wrong["session"], field)})
                crossed = dict(owner, session=stranger)
                with check.assertRaises(PermissionDenied):
                    intentos.recuperar_acuse(mine.project_id, **crossed)
                with check.assertRaises(PermissionDenied):
                    intentos.conciliar_intento(mine.project_id, **crossed, **counts, now=now)
        check.assertEqual(state(phase == "confirmar"), before)
        if phase == "conciliar":
            settle(right, b, NARA)
            previous = before["other"]["usage"]
            check.assertEqual(task_usage(right.project_id, right.task_id, right.task_version,
                                         user=admin, until=previous["cut"]), previous)
        current = state(True)
        check.assertEqual(current["first"], before["first"])
        for row, owner, counts in ((left, a, ATLAS), (right, b, NARA)):
            check.assertFalse(intentos.conciliar_intento(row.project_id, **owner, **counts, now=now))
            check.assertEqual(intentos.depositar_respuesta(row.project_id, **owner,
                                                          response=row.response, now=now), row.receipt)
        check.assertEqual(state(True), current)
    saved.write_text(json.dumps(current))
    print("OK " + phase)


if __name__ == "__main__":
    from pruebas.portal_case import setup, reconnect
    root = Path(sys.argv[1])
    phase = sys.argv[2]
    if phase in {"inicio", "proyectos"}:
        setup(root)
    else:
        reconnect(root)
    if phase == "inicio":
        exercise()
    elif phase == "recuperar":
        recover()
    else:
        two_projects(root, phase)
