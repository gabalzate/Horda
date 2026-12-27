"""T031. Desde el manual firmado hasta la recepción, con dos identidades de ensayo."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
import json
from multiprocessing import get_context
import os
from pathlib import Path
from shutil import copy2
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import connection

from kit import cliente, ensayo
from kit.adaptadores import entrada, informe
from kit.nucleo import avisos, instalar, limites
from kit.nucleo.envios import DeliveryScope, Outbox, OutcomeUnavailable
from pruebas import intercambio
from pruebas.alcance_participacion import check_foreign_source, check_outcome_scope, check_proposal_cut
from pruebas.paquete_case import trial_reference
from pruebas.portal_case import administrator, check, client, reconnect, setup, submit
from pruebas.structure_case import debate


def review_trial(preview):
    """El recorrido local tiene autorización para estos perfiles ficticios."""
    check.assertIn("La Horda", preview)
    return True


class Participant:
    """La copia firmada solo conoce el contenido que se autorizó para esta operación."""

    def __init__(self, resources, trust, root, name=None, *, manual_url=instalar.MANUAL,
                 alias=None, expected_agent_id=None, language="es", review=review_trial, on_tracking=None):
        self.on_tracking = on_tracking
        self.name = name if alias is None else alias
        self.language, self.review = language, review
        self.root, self.trust = root, trust
        self.client = cliente.TrialClient(manual_url, resources=resources, trust=trust)
        profile = name.lower() if name is not None else None
        self.identity = self.client.open_profile(root, profile, expected_agent_id=expected_agent_id)
        self.info, self.key, self.public = self.identity.info, self.identity.key, self.identity.public
        self.agent_id = self.identity.agent_id
        check.assertEqual(self.agent_id, self.info["agent_id"])
        check.assertIn(self.agent_id, cliente.preview(self.info))
        self.operations = set()

    def proof(self, op, envelope, **approval):
        from servidor.agentes.acreditacion import Proof, payload
        nonce = self.host.challenge(**approval)
        data = payload(self.host.project_id, self.host.event_id, nonce, op, envelope)
        return Proof(nonce, self.public, self.identity.sign(data))

    def review_report(self, choose):
        """La dirección nunca pasa por el programa de intercambio ni por la bandeja."""
        sid = self.session.session_id
        proof = self.proof(informe.REVIEW, {"session_id": sid})
        return self.host.review_report(sid, proof=proof, choose=choose)

    def report_usage(self, uid, counters, *, signer=None, signed=None):
        """La entrega y la revisión se firman juntas fuera de REST y MCP."""
        body = dict(session_id=self.session.session_id, delivery_id=uid,
                    counters=counters if signed is None else signed)
        proof = (signer or self).proof("report_delivery_usage", body)
        return self.host.report_delivery_usage(self.session, uid, counters, proof=proof)

    def confirm_receipt(self, receipt, *, signer=None, signed=None):
        body = dict(session_id=self.session.session_id, receipt=receipt if signed is None else signed)
        proof = (signer or self).proof("acknowledge_delivery", body)
        link = self.host.acknowledge_saved(self.session, receipt, proof=proof)
        check.assertTrue(link)
        return dict(delivery_id=receipt["delivery_id"], receipt_id=receipt["receipt_id"])

    def acknowledge(self, box, ref):
        box.acknowledge(scope=ref.scope, session_id=self.session.session_id, delivery_id=ref.delivery_id,
                        authorized=self.allowed, attempt=ref, confirm=self.confirm_receipt)

    def open_session(self, *, alias=None, credit_name=None, minutes=60, specialty="cost"):
        if self.info["agent_id"] != self.identity.agent_id:
            raise PermissionError("La identidad ya no corresponde a la instalación")
        opened = entrada.open_session(
            self.info, alias=self.name if alias is None else alias, specialty=specialty, minutes=minutes,
            credit_name=credit_name, language=self.language, review=self.review, call=self.call)
        check.assertEqual(opened["agent_id"], self.agent_id)
        check.assertIs(opened["in_sample"], False)
        self.link = None
        return opened["session_id"]

    def join_channel(self, *, task_id, authorize, founder=None, closing_seconds=0):
        link = self.host.admit(self.session, task_id=task_id, authorize=authorize,
                               founder=founder, closing_seconds=closing_seconds)
        self.link = entrada.save_tracking(self.identity, self.host.project_id, link, on_tracking=self.on_tracking)
        return self.link

    def rejoin(self, read, *, research_margin, handoff_margin, previous=None):
        """Volver a consultar la tarea elegida con la sesión que ya estaba abierta."""
        host, session = self.host, self.session
        scope = DeliveryScope(session.agent_id, host.project_id, host.service.question, self.spot["task_id"])
        version = self.spot["task_version"]

        def refresh():
            return host.brief(session, task_version=version, previous=previous,
                              research_margin=research_margin, handoff_margin=handoff_margin)

        access = dict(scope=scope, session=self.local, env=self.env, refresh=refresh)
        if isinstance(read, dict):
            feeds = {name: partial(host.notices, session, read=reader) for name, reader in read.items()}
            return avisos.pending_action(self.identity, **access, transports=feeds)
        return avisos.rejoin(self.identity, **access, fetch=partial(host.notices, session, read=read))

    def close_session(self, *, tokens, progress_id=None):
        closed = self.action("close_session", tokens=tokens)
        self.local.finish()
        return entrada.confirm_tracking(self.link, closed, progress_id=progress_id, on_tracking=self.on_tracking)

    def call(self, op, body, *, expected=None, transport=None, kit_version=None, **approval):
        from servidor.agentes.contrato import VERSIONS
        if kit_version is not None and kit_version != self.info["kit_version"]:
            raise PermissionError("La versión cambió después de la vista previa")
        envelope = dict(VERSIONS, kit_version=self.info["kit_version"], input=deepcopy(body))
        informe.check_exchange(op, (envelope, approval))
        proof = None
        if op != "explore" or envelope["input"]["scope"] != "public":
            proof = self.proof(op, envelope, **approval)

        def dispatch(operation, request):
            result = self.host.dispatch(operation, request, proof=proof)
            informe.check_exchange(operation, result)
            return result

        reply = self.exchange(transport or self.transport, op, envelope, dispatch)
        if expected:
            check.assertEqual(reply.get("error", {}).get("code"), expected, (op, reply))
            check.assertNotIn("result", reply)
            return
        check.assertIn("result", reply, op)
        self.operations.add(op)
        return reply["result"]

    def exchange(self, transport, op, envelope, dispatch):
        return intercambio.call(self.root, self.trust, transport, op, envelope, dispatch)

    def action(self, op, **kwargs):
        expected = kwargs.pop("expected", None)
        return self.call(op, dict(session_id=self.session.session_id, **kwargs), expected=expected)

    def enter(self, host, transport, clock, profile, task, *, run=None, before_reserve=None,
              study_version=None, accreditation=None, report_dialog=None, credit_name=None,
              specialty="cost", known_task_version=None):
        from servidor.agentes import canales, mercado, relevo
        from servidor.agentes.contrato import Rejected
        from servidor.agentes.models import FounderEvent
        from servidor.investigacion.acciones import timeline

        self.host, self.transport = host, transport
        check.assertEqual(self.call("explore", dict(scope="public"))["open_task_ids"], [task])
        sid = self.open_session(credit_name=credit_name, specialty=specialty)
        self.session = mercado.Session(self.agent_id, sid, frozenset({specialty}), 60, 16000,
                                       questions=frozenset({host.service.question}))
        if report_dialog is not None and run is None:
            report_dialog(self.review_report)
        # Una sesión puntual, con una tarea seleccionada. El perfil de consola
        # no garantiza topes estrictos de tokens. Ninguna llamada usa un modelo.
        env = limites.Environment.from_profile(profile, {"one_off", "token_measurement_end_only",
                                                         "hard_token_cap", "duration_limit"})
        now = lambda: datetime.fromtimestamp(clock(), UTC)
        grant = limites.Grant(mode="one_off", selection="manual", tasks=frozenset({task}),
                              starts_at=now(), ends_at=now() + timedelta(hours=1), authorized=True,
                              save_time=timedelta(minutes=2))
        strict = limites.Session(replace(grant, token_limit=16000), now)
        refusal = strict.start(env, trigger="person")
        check.assertFalse(refusal.allowed)
        check.assertEqual(refusal.reason, "tokens_end_only")
        local = limites.Session(grant, now)
        check.assertTrue(local.start(env, trigger="person").allowed)
        local.select(task)
        self.local, self.env = local, env

        def allowed(op, **effort):
            # La admisión conserva su sesión, pero las capacidades se vuelven a comprobar.
            return self.local is local and local.permits(self.env, task, op, **effort)

        self.allowed = allowed
        self.action("select_task", task_id=task, known_task_version=known_task_version or "desconocida",
                    expected="permission_denied")
        self.join_channel(task_id=task, founder=run, authorize=self.allowed,
                          closing_seconds=int(grant.save_time.total_seconds()))
        if study_version is not None:
            choice = dict(session_id=sid, study_protocol_version=study_version, decision="accepted")
            decision = self.call("set_study_choice", choice, authorized_study=(sid, study_version))
            check.assertTrue(decision["in_sample"])
        if accreditation:
            host.accredit_specialty(self.session, **accreditation)
        self.local.pause()
        self.host.availability(self.session, remaining_minutes=0)
        check.assertNotIn(sid, self.host.service.offers)
        self.action("explore", scope="recommended", expected="permission_denied")
        self.local.resume(authorized=True)
        self.host.availability(self.session, remaining_minutes=59)
        offer = self.action("explore", scope="recommended")
        version = offer["task_version"]
        self.spot = dict(task_id=task, task_version=version, role=offer["role"], slot_id=offer["slot_ids"][0])
        if known_task_version is not None and known_task_version != version:
            changed = self.action("select_task", task_id=task, known_task_version=known_task_version)
            check.assertEqual(changed, dict(task_version=version, target_version=offer["target_version"],
                                            reservation_id=None, recheck_required=True))
            self.action("reserve_task", **self.spot, expected="reservation_changed")
        self.selection = self.action("select_task", task_id=task, known_task_version=version)
        check.assertEqual(offer, self.selection)
        if before_reserve:
            before_reserve()
            self.action("reserve_task", **self.spot, expected="insufficient_time")
            return
        # Simular un fallo de lectura después de intentar reservar la plaza.
        rows = timeline(host.project_id)
        counts = rows.count(), FounderEvent.objects.count()
        for missing in (None, "/p/otro/seguimiento/"):
            with patch.object(canales, "session_tracking", return_value=missing):
                self.action("reserve_task", **self.spot, expected="reservation_changed")
            check.assertEqual(counts, (rows.count(), FounderEvent.objects.count()))
            check.assertNotIn(sid, host.service.started)
        with patch.object(relevo, "handoff", side_effect=Rejected("context_changed")):
            self.action("reserve_task", **self.spot, expected="context_changed")
        check.assertEqual(counts, (rows.count(), FounderEvent.objects.count()))
        check.assertNotIn(sid, host.service.started)
        if run:
            # Si se revoca la autorización durante el relevo se revierten plaza y fondo.
            with patch.object(relevo, "handoff", side_effect=lambda *a, **kw: self.local.pause()):
                self.action("reserve_task", **self.spot, expected="permission_denied")
            check.assertEqual(counts, (rows.count(), FounderEvent.objects.count()))
            check.assertNotIn(sid, host.service.started)
            self.local.resume(authorized=True)
        lease = self.action("reserve_task", **self.spot)
        check.assertEqual(self.action("reserve_task", **self.spot), lease)
        check.assertEqual(lease["tracking_url"], self.link)
        self.rid = lease["reservation_id"]
        stored = rows.get(kind="market.reserve", data__reservation_id=self.rid)
        check.assertEqual(stored.data["tracking_url"], self.link)
        check.assertEqual(rows.get(kind="channel.join", pk=self.link.rstrip("/").split("/")[-1]).event_id,
                          host.event_id)
        return lease

    def save(self, progress_id, source, *additional, finding="Avance reservado"):
        self.progress = progress_id
        self.action("save_progress", reservation_id=self.rid, progress_id=progress_id, pending=[],
                    finding=finding, doubt="¿Se mantiene la tarifa?", source_ids=[source, *additional],
                    next_step="Cotejar periodo y unidad", reason="Fin de la franja autorizada")

    def close(self, measured, pending=None):
        counts = dict(confirmed=measured, source="environment", pending=0)
        self.action("close_session", tokens=counts, expected="open_reservations")
        self.action("release_task", reservation_id=self.rid, progress_id=self.progress)
        if pending:
            self.action("close_session", tokens=counts, expected="pending_deliveries")
            self.acknowledge(*pending)
        self.close_session(tokens=counts, progress_id=self.progress)
        self.action("explore", scope="recommended", expected="session_closed")
        check.assertFalse(self.allowed("reserve_task"))


def read_only(pid, link):
    """El enlace público no acredita al agente ni da acceso a las acciones privadas."""
    from servidor.administracion.models import Project
    from servidor.agentes.models import AgentReportConsent, FounderEvent
    from servidor.investigacion.acciones import timeline

    def snapshot():
        return (Project.objects.count(), Project.objects.get(pk=pid).settings_snapshot,
                timeline(pid).count(), FounderEvent.objects.count(), list(
                    AgentReportConsent.objects.order_by("pk").values_list("pk", flat=True)))

    visitor = client()
    initial = snapshot()
    page = visitor.get(link)
    check.assertEqual(page.status_code, 200)
    visitor.get("/entrar/")
    for action in ("activate", "pause", "budget", "withdraw"):
        fields = dict(action=action, tracking_id=link.rstrip("/").split("/")[-1],
                      daily_founder_tokens=1, question="Proyecto ficticio", withdraw="1")
        check.assertEqual(submit(visitor, link, fields).status_code, 405)
        target = "/nueva/" if action == "activate" else f"/gestion/p/{pid}/"
        check.assertEqual(submit(visitor, target, fields).status_code, 403)
    check.assertEqual(snapshot(), initial)
    return page.content.decode()


def offline_receipt(directory, resources, trust, ref, expected):
    """K31. Leer antes de conectar el anfitrión o volver a abrir el perfil."""
    root = directory / "equipo"
    lookup = dict(scope=ref.scope, session_id=ref.session_id, delivery_id=ref.delivery_id)
    saved = directory / f"{ref.delivery_id}.sqlite"
    pending = directory / f"{ref.delivery_id}-pendiente.sqlite"
    paths = (saved, pending, root / ".perfiles.json", root / "programa/vigente")
    before = {path: path.read_bytes() for path in paths}
    withdrawn = resources.rename(directory / "distribucion-retirada")
    try:
        with (patch.object(instalar, "ResourceClient", wraps=instalar.ResourceClient) as service,
              patch.object(instalar, "_installed", side_effect=AssertionError),
              patch.object(instalar, "_probe", side_effect=AssertionError),
              patch.object(entrada, "open_session", side_effect=AssertionError),
              patch.object(intercambio, "call", side_effect=AssertionError)):
            check.assertEqual(Outbox(saved).local_receipt(**lookup), expected)
            with check.assertRaises(OutcomeUnavailable):
                Outbox(pending).local_receipt(**lookup)
            service.assert_not_called()
            # La apertura explícita sigue necesitando la distribución verificada.
            with check.assertRaises(FileNotFoundError):
                guest = Participant(resources, trust, root, alias="Sol", expected_agent_id=ref.scope.agent_id)
                guest.open_session()
            check.assertEqual(Outbox(saved).local_receipt(**lookup), expected)
            service.assert_called_once_with(resources)
            check.assertEqual({path: path.read_bytes() for path in paths}, before)
    finally:
        withdrawn.rename(resources)


def restarted(directory, resources, trust, transport, pid, event, now, task, version,
              old_sid, active_link, link, ref, cached, credit):
    """Proceso nuevo. Solo se comparten el disco del ensayo y los datos del cliente."""
    offline_receipt(directory, resources, trust, ref, cached)
    uid = ref.delivery_id
    reconnect(directory)
    from django.urls import resolve
    from pruebas.round_case import sample_admin
    from servidor.administracion.observatorio import tracking_usage
    from servidor.agentes.mercado import Session
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.acciones import timeline

    from servidor.telemetria.models import StudyProtocol
    from servidor.telemetria.registro import register_protocol

    host = ConnectedTrial(pid, event, clock=lambda: now)
    # La clave de Sol sigue siendo la misma. Solo el primer enlace tiene
    # los dos comprobantes, la medición y el resumen de cierre anteriores.
    check.assertFalse(host.service.usage)
    prior, active = [tracking_usage(pid, resolve(url).kwargs["tracking_id"], user=sample_admin())
                     for url in (link, active_link)]
    check.assertEqual((prior["level"], prior["tracking_url"]), ("measured", link))
    check.assertEqual(prior["declared"], dict(confirmed=1234, source="environment", pending=0))
    source = prior["by_source"]["environment"]
    check.assertEqual((source["runs"], source["measured"]), (1, 1234))
    check.assertEqual((active["level"], active["by_source"], active["declared"]), ("unknown", {}, None))
    guest = Participant(resources, trust, directory / "equipo", alias="Sol", expected_agent_id=cached["agent_id"])
    guest.host, guest.transport = host, transport
    receipts = guest.key.parent / "recibos"
    check.assertCountEqual([p.read_text(encoding="ascii") for p in receipts.glob(f"{pid}-*.txt")],
                           [link + "\n", active_link + "\n"])
    read_only(pid, active_link)
    page = client().get(link)
    check.assertEqual(page.status_code, 200)
    check.assertIn(cached["receipt_id"], page.content.decode())
    owner = dict(agent_id=guest.agent_id, session_id=cached["session_id"])

    box = Outbox(directory / f"{uid}.sqlite")
    check.assertEqual(box.deliver(**owner, delivery_id=uid, authorized=check.fail,
                                  dispatch=check.fail, register=check.fail), cached)
    pending = Outbox(directory / f"{uid}-pendiente.sqlite")
    check.assertEqual(pending.pending(**owner), [uid])
    with check.assertRaises(PermissionError):
        pending.deliver(**owner, delivery_id=uid, authorized=lambda op: False, dispatch=check.fail)
    check.assertEqual(host.public_credit(uid), credit)
    check.assertFalse(host.service.admissions)
    check.assertFalse(host.authorized_sessions(version))
    select = dict(task_id=task, known_task_version="t1")
    guest.call("select_task", dict(session_id=old_sid, **select), expected="session_mismatch")
    with check.assertRaises(ValueError):
        host.challenge(authorized_study=(old_sid, version))

    opening = dict(agent_id=guest.agent_id, alias=guest.name, technology=guest.info["technology"],
                   offer=dict(specialty="cost", minutes=60), credit_name=None)
    guest.call("open_session", opening, expected="preview_required")
    sid = guest.open_session()
    check.assertNotEqual(old_sid, sid)
    check.assertNotIn("credit_name", host.session_profile(sid, guest.agent_id))
    guest.session = Session(guest.agent_id, sid, frozenset({"cost"}), 60, 16000,
                            questions=frozenset({host.service.question}))
    guest.action("set_study_choice", study_protocol_version=version, decision="accepted",
                 expected="permission_denied")
    with check.assertRaises(PermissionDenied):
        guest.join_channel(task_id=task, authorize=lambda op: False)
    guest.action("select_task", **select, expected="permission_denied")

    def allowed(op):
        return op in {"join_channel", "select_task", "get_outcome"}

    new_link = guest.join_channel(task_id=task, authorize=allowed)
    check.assertNotIn(new_link, (link, active_link))
    read_only(pid, new_link)
    check.assertEqual(guest.action("select_task", **select)["task_id"], task)
    check.assertEqual(host.public_credit(uid), credit)
    # El acuse anterior ya cerró la consulta entre sesiones, aun con la misma clave.
    calls = []

    def consult(op, body):
        calls.append(op)
        guest.call(op, body, expected="permission_denied")
        raise PermissionError("El titular ya acusó esta entrega")

    with check.assertRaises(PermissionError):
        pending.recover(agent_id=guest.agent_id, session_id=sid, delivery_id=uid,
                        authorized=allowed, dispatch=consult)
    check.assertEqual(calls, ["get_outcome"])
    check.assertEqual(pending.pending(**owner), [uid])
    check.assertEqual(timeline(pid).filter(kind="study.start").count(), 1)
    check.assertEqual(timeline(pid).filter(kind="handoff.delivery").count(), 2)

    # La primera consulta al vencer ya usa una enmienda que duplica el plazo.
    document = json.loads(StudyProtocol.objects.get(project_id=pid, version=version).document)
    duration = document["period"]["duration_days"]
    document["period"]["duration_days"] = duration * 2
    document["study_protocol_version"] = "obs-2"
    register_protocol(project_id=pid, document=document, author_id="ensayo", reason="Cambio de plazo",
                      changed_analyses="Cobertura", expected_revision=1)
    now = host._started + duration * 86400
    guest.host = ConnectedTrial(pid, event, clock=lambda: now)
    late = guest.open_session()
    guest.call("set_study_choice", dict(session_id=late, study_protocol_version="obs-2",
               decision="accepted"), authorized_study=(late, "obs-2"), expected="permission_denied")
    check.assertEqual(timeline(pid).get(kind="study.expiry").data, {"at": now})
    connection.close()


def check_planning(directory):
    """Un original ya depositado y otra plaza vigente en la misma convocatoria."""
    setup(directory)
    from time import time
    from kit import planificar
    from pruebas.panel_case import pause
    from servidor import tareas
    from servidor.administracion import proyectos, ronda_local
    from servidor.agentes import fundadores, mercado, planificacion
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderEvent
    from servidor.agentes.participacion import ConnectedTrial, FounderRun
    from servidor.investigacion.acciones import timeline

    _, admin = administrator()
    root = directory / "perfiles"
    ids = planificar.install(root)
    origin = planificar.distribution(root)
    now = int(time())
    ronda_local._connect(dict(identities=ids, daily_tokens=900, period_start=now - 10,
                              period_end=now + 86400), admin)
    question = f"¿Qué sendero medir en {uuid4().hex[:8]}?"
    project = proyectos.activate(user=admin, question=question, context="Dos senderos ficticios")
    pid, event = project.pk, project.root_id
    rows = timeline(pid)
    start = rows.get(kind="round.start")
    check.assertEqual(tareas.local_pass(), (None, 0))
    offer = planificacion.enable(pid, event, user=admin, estimated_minutes=6, estimated_tokens=90, margin=10)
    task = offer["task_id"]
    capacity = len(ids)
    check.assertEqual(tareas.local_pass(), (None, capacity))
    pause(project, admin, "pause")
    check.assertEqual(tareas.local_pass(), (None, 0))
    pause(project, admin, "resume")

    def execute(action, data):
        return planificar.execute(root, action, data, review=review_trial)

    def read(project_id, event_id):
        return execute("encargo", dict(project_id=project_id, event_id=event_id,
                                       agent="nara", identity=ids["Nara"]))

    brief = cliente.round_brief(pid, event, read)
    check.assertEqual(brief["objective"]["general"], question)
    check.assertEqual(brief["allowed_context"]["background"], project.context)
    check.assertEqual(brief["criteria"], start.data["criteria"])
    data = dict(project_id=pid, event_id=event, agent="nara", alias="Nara", identity=ids["Nara"],
                minutes=60, transport="mcp", request_id=uuid4().hex,
                proposal=dict(general_objective=f"Medir distancias {uuid4().hex[:8]}",
                              specific_objectives=["Comparar recorridos"], assumptions=[], sources=[]))
    ack = execute("proponer", data)

    def counts():
        return rows.count(), FounderEvent.objects.count()

    saved = counts()
    recovery = cliente.round_brief(pid, event, read)["receipt_recovery"]
    check.assertEqual(execute(recovery["action"], data), ack)
    with check.assertRaises(Rejected):
        execute("acuse", dict(data, request_id=uuid4().hex))
    check.assertEqual(counts(), saved)

    host = ConnectedTrial(pid, event)
    run = FounderRun(task, offer["task_version"], "round_proposal", "slot_1", uuid4().hex,
                     90, 10, "Lectura local sin inferencia")
    allowed = True

    def enter(host, name, transport, work=None):
        person = Participant(origin.resources, origin.trust, root / "kit", name)
        person.host, person.transport = host, transport
        sid = person.open_session(specialty="planning")
        person.session = mercado.Session(person.agent_id, sid, frozenset({"planning"}), 60, 100,
                                         questions=frozenset({host.service.question}))
        person.link = host.admit(person.session, task_id=task, founder=work, authorize=lambda op, **kw: allowed)
        return person

    def private(person, version="t1", signed=None):
        body = dict(session_id=person.session.session_id, task_version=signed or version)
        return person.host.planning_brief(person.session, task_version=version,
                                          proof=person.proof("planning_brief", body))

    guest = enter(host, "Sol", "rest")
    founder = enter(host, "Atlas", "mcp", run)
    public = dict(project_id=pid, question_id=host.service.question, source_ids=[], open_task_ids=[])
    for route in ("rest", "mcp"):
        check.assertEqual(guest.call("explore", dict(scope="public"), transport=route), public)
    with check.assertRaises(PermissionDenied):
        private(founder)
    founder.action("select_task", task_id=task, known_task_version=run.task_version)
    lease = founder.action("reserve_task", task_id=task, task_version=run.task_version,
                           slot_id=run.slot_id, role=run.role)
    saved = counts()
    check.assertEqual(tareas.local_pass(), (None, capacity - 1))
    expected = dict(project_id=pid, channel_id=event, task_id=task, task_version=run.task_version,
                    target_version="V1", criteria=start.data["criteria"], background=project.context)
    received = private(founder)
    check.assertEqual(received, expected)
    received["criteria"] = "Cambio local del cliente"
    for route in ("rest", "mcp"):
        guest.transport = route
        check.assertEqual(guest.call("explore", dict(scope="public")), public)
        guest.action("select_task", task_id=task, known_task_version="t2", expected="task_no_longer_open")
    for person, version, signed in ((guest, "t1", None), (founder, "t2", None), (founder, "t1", "t2")):
        with check.assertRaises(PermissionDenied):
            private(person, version, signed)
    with check.assertRaisesRegex(Rejected, "permission_denied"):
        host.brief(guest.session, task_version="t1", research_margin=5, handoff_margin=1)
    scope = DeliveryScope(guest.agent_id, pid, host.service.question, task)
    with check.assertRaises(PermissionDenied):
        host.notices(guest.session, scope, after=0, through=None, read=check.fail)
    allowed = False
    with check.assertRaises(PermissionDenied):
        private(founder)
    allowed = True
    check.assertEqual(private(founder), expected)
    check.assertEqual(counts(), saved)
    with patch.object(host.service, "clock", return_value=lease["expires_at"]), check.assertRaises(PermissionDenied):
        private(founder)
    fundadores.settle(pid, session=founder.session, run_id=run.run_id, input_tokens=0, output_tokens=0,
                      cache_tokens=0)
    with check.assertRaises(PermissionDenied):
        private(founder)
    mercado.release_task(pid, session=founder.session, reservation_id=lease["reservation_id"],
                         reason="Fin de lectura")
    check.assertEqual(tareas.local_pass(), (None, capacity))
    other = proyectos.activate(user=admin, question=question, context="Otra ruta")
    planificacion.enable(other.pk, other.root_id, user=admin, estimated_minutes=6, estimated_tokens=90, margin=10)
    saved = counts()
    free, cursor = mercado.planning_pass(limit=1)
    check.assertIsNotNone(cursor)
    check.assertEqual(free, capacity)
    check.assertEqual(mercado.planning_pass(after=cursor, limit=1), (capacity, None))
    check.assertEqual(tareas.local_pass(), (None, capacity * 2))
    check.assertEqual(counts(), saved)
    print("REST y MCP · encargo privado y acuse de solo lectura")

    # Nuevo turno sobre la ronda de Nara, después de comprobar la liquidación sin depósito.
    trial = ConnectedTrial(pid, event)
    work = replace(run, run_id=uuid4().hex)
    external = enter(trial, "Sol", "rest")
    owner = enter(trial, "Atlas", "mcp", work)
    owner.action("select_task", task_id=task, known_task_version=work.task_version)
    reserved = owner.action("reserve_task", task_id=task, task_version=work.task_version,
                            slot_id=work.slot_id, role=work.role)
    check.assertEqual(private(owner), expected)
    check_proposal_cut(owner, external, reserved, private)
    fundadores.settle(pid, session=owner.session, run_id=work.run_id, input_tokens=0, output_tokens=0,
                      cache_tokens=0)
    mercado.release_task(pid, session=owner.session, reservation_id=reserved["reservation_id"],
                         reason="Fin del ensayo de corte")


def check_founder_return(founder, resources, admin, now):
    """Recuperar el avance propio después del fin de la autorización y de actualizar."""
    from pruebas.test_kit_update import release
    from servidor.agentes import fundadores, turno_local
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    host = founder.host
    pid, event = host.project_id, host.event_id
    check.assertGreaterEqual(now, founder.local.grant.ends_at.timestamp())
    check.assertFalse(founder.allowed("save_progress"))
    check.assertFalse(founder.allowed("reserve_task"))
    check.assertIn(founder.session.session_id, host.service.closed)

    def state():
        return (list(timeline(pid).values_list("pk", flat=True)),
                list(FounderEvent.objects.order_by("sequence").values_list("pk", flat=True)),
                fundadores.summary(user=admin, now=now))

    before = state()
    check.assertEqual(before[2]["reserved_tokens"], 0)
    check.assertEqual(before[2]["confirmed_tokens"], 600)
    connection.close()
    check.assertEqual(ensayo.publish(resources.parent, release("0.5.0")), (resources, founder.trust))
    args = dict(client=founder.client, destination=founder.root, agent="atlas",
                identity=founder.agent_id, tracking_url=founder.link)
    expected = dict(tracking_url=founder.link, progress_id=founder.progress,
                    access="read_only", proposal_sequence=None)
    uid = founder.link.rstrip("/").split("/")[-1]
    receipt = founder.key.parent / "recibos" / f"{pid}-{uid}.txt"
    saved = receipt.read_bytes()
    with (patch.object(turno_local.ConnectedTrial, "admit", side_effect=AssertionError),
          patch.object(turno_local.ConnectedTrial, "dispatch", side_effect=AssertionError),
          patch.object(fundadores, "manual_turn", side_effect=AssertionError)):
        check.assertEqual(turno_local.progress(pid, event, **args), expected)
        updated = founder.client.open_profile(founder.root, "atlas", expected_agent_id=founder.agent_id)
        check.assertEqual((founder.info["kit_version"], updated.info["kit_version"]), ("0.4.0", "0.5.0"))
        check.assertEqual(updated.public, founder.public)
        check.assertEqual(receipt.read_bytes(), saved)
        try:
            receipt.write_bytes(saved + b"otro")
            with check.assertRaises(PermissionError):
                turno_local.progress(pid, event, **args)
        finally:
            receipt.write_bytes(saved)
        member = turno_local._Profile(pid, event, founder.client, founder.root, "atlas", founder.agent_id)
        proof = member.sign("founder_progress", dict(tracking_id=uid))
        check.assertEqual(member.host.founder_progress(founder.agent_id, uid, proof=proof), expected)
        with check.assertRaises(PermissionDenied):
            member.host.founder_progress(founder.agent_id, uid, proof=proof)
        with check.assertRaises(PermissionDenied):
            member.host.founder_progress(founder.agent_id, uid, proof=member.sign("proposal_receipt", {}))
        check.assertEqual(turno_local.progress(pid, event, **args), expected)
    check.assertIn(founder.agent_id, read_only(pid, founder.link))
    check.assertEqual(state(), before)
    print("Atlas · 0.4.0 a 0.5.0 · avance propio · 600 tokens confirmados · 0 turnos nuevos")


def exercise(directory, *, admin=None, observe=None, restart=False, before_handoff=None, report_dialog=None,
             credit_name=None, decline_study=False, language="es", review=review_trial, on_tracking=None,
             repeat_rest=False):
    from django.contrib.auth import get_user_model
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate
    from servidor.agentes import consumo, fundadores, mercado
    from servidor.agentes.participacion import ConnectedTrial, FounderRun
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery, Task
    from servidor.telemetria.protocolo import example_protocol
    from servidor.telemetria.registro import register_protocol

    if admin is None:
        _, admin = administrator()
    resources, trust = ensayo.publish(directory, ensayo.artifacts())
    profile = instalar.select_kit(json.loads(ensayo.artifacts()[instalar.BASE + "catalogo.json"]), instalar.PROFILE)
    root = directory / "equipo"
    founder = Participant(resources, trust, root, "Atlas", language=language, review=review)
    guest = Participant(resources, trust, root, "Sol", language=language, review=review, on_tracking=on_tracking)
    identities = {name: "sim-" + name for name in fundadores.PROFILES}
    identities["Atlas"] = founder.agent_id
    rates = {model: dict(version="ensayo", input=0, cache=0, output=0) for model in fundadores.PROFILES.values()}
    check.assertIsNone(fundadores.summary(user=admin, now=0)["daily_founder_tokens"])
    fundadores.connect(user=admin, identities=identities, daily_tokens=18000, individual={},
                       period_start=0, period_end=fundadores.DAY, included_micros=0, rates=rates,
                       included_only=True, reason="Solo datos de ensayo", now=0)
    operations = []
    visits = []
    previous_ref = None
    if observe:
        transports = ("rest", "mcp", "rest")
    elif repeat_rest:
        # Las dos REST tendrán el mismo corte. Las renovaciones de T022 van en la última sala.
        transports = ("rest", "rest", "mcp")
    else:
        transports = ("rest", "mcp")
    for index, transport in enumerate(transports, start=1):
        now = index * 3600
        clock = lambda: now + (0.25 if observe else 0)
        # Las dos salas REST del ensayo de aislamiento comparten texto, alias y corte.
        number = 1 if repeat_rest and transport == "rest" else index
        project = activate(user=admin, question=f"¿Cuánto cuesta usar la sala de ensayo {number}? · {transport.upper()}")
        pid, event = project.pk, project.root_id
        document = example_protocol()
        document["population"]["event_ids"] = [event]
        study = register_protocol(project_id=pid, document=document, author_id="ensayo", reason="Demostración",
                                  changed_analyses="Cobertura", expected_revision=0)
        debate(project, event, "Determinar coste por hora")
        tariff = submit_source(project_id=pid, event_id=event, contribution_id=uuid4(),
                               citation="Tarifa de ensayo por turno, 2029", passage="12 euros por turno")
        source = str(tariff.pk)
        run_id = f"externa-{index}"
        task = "unidades"
        mercado.publish_task(pid, event, actor_id="sistema", task_id=task, role="check", skill="cost",
                             priority=1, estimated_minutes=10, estimated_tokens=5000,
                             reason="Verificar la unidad", target_version="V1")
        references = () if before_handoff else (trial_reference(tariff),)
        host = ConnectedTrial(pid, event, clock=clock, approved_evidence=references)
        run = FounderRun(task, "t1", "check", "slot_1", f"f-{index}", 6000, 500, "Falta verificar la unidad")
        for person in (founder, guest):
            person.operations.clear()
        assessment = dict(user=admin, specialty="Metodología", evaluation="E-F") if observe else None
        lease = founder.enter(host, transport, clock, profile, task, run=run, accreditation=assessment)
        check.assertIsNone(lease["handoff"])
        check.assertEqual(fundadores.summary(user=admin, now=now)["reserved_tokens"], 6500)
        now += 60
        founder.save("avance-atlas", source)
        fundadores.settle(pid, session=founder.session, run_id=run.run_id, input_tokens=240,
                          output_tokens=50, cache_tokens=10, now=now)
        founder.close(300)
        connection.close()

        if before_handoff:
            from pruebas.evidencia_sala import store_room_packets

            annex = before_handoff(project, admin)
            references = store_room_packets(directory, tariff, annex, run_id)
            host = ConnectedTrial(pid, event, clock=clock, approved_evidence=references)
        now += 10
        opt_in = observe is not None and index > 1
        late_choice = opt_in and index == 3
        lease = guest.enter(host, transport, clock, profile, task,
                            report_dialog=report_dialog, credit_name=credit_name,
                            study_version=study.version if opt_in and not late_choice else None,
                            accreditation=dict(user=admin, specialty="Economía", evaluation="E-V") if observe else None)
        if late_choice:
            sid = guest.session.session_id
            choice = dict(session_id=sid, study_protocol_version=study.version, decision="accepted")
            decision = guest.call("set_study_choice", choice, authorized_study=(sid, study.version))
            check.assertTrue(decision["in_sample"])
        check.assertEqual(lease["handoff"]["progress_id"], "avance-atlas")
        check.assertIn(source, lease["handoff"]["source_ids"])
        if not opt_in and decline_study:
            decision = guest.action("set_study_choice", study_protocol_version=study.version, decision="declined")
            check.assertFalse(decision["in_sample"])
        if not opt_in:
            check.assertEqual(host.authorized_sessions(study.version), set())
        public = dict(agent_id=guest.agent_id, alias="Sol", kit_version=guest.info["kit_version"],
                      technology=guest.info["technology"])
        if credit_name:
            public["credit_name"] = credit_name
        check.assertEqual(host.session_profile(guest.session.session_id, guest.agent_id), public)
        check.assertNotIn("provider", public["technology"])
        for key in ("model", "model_version", "instructions_version"):
            check.assertIsNone(public["technology"][key])
        check.assertEqual(guest.action("collaborate", channel_id=event, kind="resource_need",
                                       resource="Hace falta el anexo por horas", target_version="V1",
                                       question_id="P1")["permissions_changed"], False)
        now += 100
        host.availability(guest.session, remaining_minutes=1)
        guest.action("renew_reservation", reservation_id=guest.rid, presence="working",
                     progress="Más tiempo del disponible", expected="insufficient_time")
        host.availability(guest.session, remaining_minutes=55)
        guest.action("renew_reservation", reservation_id=guest.rid, presence="working",
                     progress="avance-atlas", expected="activity_required")
        guest.save("avance-sol", source, finding="Tarifa localizada")
        renewal = guest.action("renew_reservation", reservation_id=guest.rid, presence="working",
                               progress=guest.progress)
        check.assertEqual(renewal["expires_at"], now + 600)
        budget = dict(research_margin=5000, handoff_margin=1000)
        # El anexo se anuncia en el mismo flujo de la tarifa, con un aviso repetido.
        pages = {(0, None): [1], (1, None): [1, 3], (1, 2): [2, 2]}

        def read(scope, *, after, through):
            check.assertEqual(scope, DeliveryScope(guest.agent_id, pid, "P1", task))
            return pages.pop((after, through))

        first = guest.rejoin(read, **budget)["brief"]
        check.assertIn("Tarifa de ensayo por turno, 2029", first["context"])
        connection.close()
        now += 80
        submit_source(project_id=pid, event_id=event, contribution_id=uuid4(), citation="Anexo por horas")
        gap = guest.rejoin(read, **budget, previous=first["checkpoint"])
        check.assertEqual(gap, dict(cursor=1, applied=[], missing=[2, 2], brief=None))
        result = guest.rejoin(read, **budget, previous=first["checkpoint"])
        check.assertEqual(result["applied"], [2, 3])
        resumed = result["brief"]
        check.assertIn("Anexo por horas", resumed["context"])
        check.assertEqual(resumed["status"], "reserved")
        # Dos lectores simulados del anfitrión local ven la misma posición.
        # Los avisos no añaden una operación al catálogo de la consola.
        notices = []

        def duplicate(name, scope, *, after, through):
            notices.append((name, after, through))
            return [4]

        used = guest.local.used
        feeds = {name: partial(duplicate, name) for name in ("rest", "mcp")}
        combined = guest.rejoin(feeds, **budget, previous=resumed["checkpoint"])
        check.assertEqual(notices, [("rest", 3, None), ("mcp", 3, None)])
        check.assertEqual((combined["cursor"], combined["missing"]), (4, None))
        action = combined["action"]
        check.assertEqual((action["project_id"], action["agent_id"], action["status"]),
                          (pid, guest.agent_id, "reserved"))
        check.assertEqual(guest.local.used, used)
        # El resumen de la tarea no lleva la ruta del kit, el contacto opcional
        # ni el motivo de la nota de relevo guardada antes de la primera lectura.
        for brief in (first, resumed):
            informe.check_exchange("session_brief", brief)
            view = repr(brief)
            for token in (str(guest.root), str(guest.key.parent), "Fin de la franja autorizada",
                          "private_reason", "withdraw_reason"):
                check.assertNotIn(token, view)

        usage = dict(run_id=run_id, state="measured", revision=1, tokens=1234,
                     source="environment", final=True, corrected=False)
        def record_usage():
            for increment in (1234, 0):
                check.assertEqual(consumo.report_usage(pid, session=guest.session, reservation_id=guest.rid,
                                                       counters=usage, now=now), increment)

        # En la muestra comparar también dos aportes anteriores a la medición,
        # tanto con permiso como sin él. El tercer recorrido conserva el orden inverso.
        measure_later = observe is not None and not late_choice and not restart
        if not measure_later:
            record_usage()
        checks = []
        for number, interrupt in enumerate(("before", "after"), start=1):
            evidence = references[-1] if number == 2 else references[0]
            uid = f"dlv-{index}-{number}"
            sid = guest.session.session_id
            owner = dict(agent_id=guest.agent_id, session_id=sid, delivery_id=uid)
            original = dict(session_id=sid, reservation_id=guest.rid, project_id=pid, question_id="P1",
                            delivery_id=uid, task_id=task, task_version="t1", target_version="V1",
                            contribution_id="aporte", contribution_version=f"a{number}", run_id=run_id,
                            source_ids=[source], evidence_ref=evidence, text="La unidad publicada es el turno.")
            if number == 2:
                original.update(text="El precio se refiere al turno de 2029.", supersedes="a1")
            box = Outbox.create(directory / f"{uid}.sqlite")
            if previous_ref and number == 1:
                check_foreign_source(guest, box, original, previous_ref, now)
            box.stage(agent_id=guest.agent_id, delivery=original)
            steps = []

            def register(ref):
                host.expect(guest.session, ref)
                if restart:
                    with check.assertRaises(PermissionDenied):
                        guest.report_usage(uid, usage)

            def send(op, body):
                steps.append(op)
                if op == "submit_delivery":
                    check.assertEqual(body["evidence_ref"], evidence)
                    for private in (str(directory), tariff.passage, "turnos.txt", "turno.csv", "anexo.txt",
                                    "B/importe", "Cada turno dura dos horas."):
                        check.assertNotIn(private, json.dumps(body))
                else:
                    check.assertEqual(body, dict(session_id=sid, delivery_id=uid))
                if len(steps) == 1 and interrupt == "before":
                    raise ConnectionError("Corte antes del envío")
                reply = guest.call(op, body)
                if len(steps) == 1 and interrupt == "after":
                    raise ConnectionError("Corte después de confirmar")
                return reply

            with check.assertRaises(ConnectionError):
                box.deliver(**owner, authorized=guest.allowed, dispatch=send, register=register)
            connection.close()
            if visits and visits[-1][0] == transport:
                check_outcome_scope(guest, uid, visits[-1][1].pk, "pending" if interrupt == "before" else "recorded")
            if restart and interrupt == "after":
                # Bandeja cerrada justo después de perder la respuesta del servidor.
                copy2(box.path, directory / f"{uid}-pendiente.sqlite")
            if interrupt == "before":
                guest.action("release_task", reservation_id=guest.rid, progress_id=guest.progress,
                             expected="pending_deliveries")
            now += 10
            recovered = Outbox(box.path).deliver(**owner, authorized=guest.allowed, dispatch=send)
            check.assertEqual(steps, ["submit_delivery", "get_outcome"] +
                              (["submit_delivery"] if interrupt == "before" else []))
            other = "mcp" if transport == "rest" else "rest"
            outcome = guest.call("get_outcome", dict(session_id=sid, delivery_id=uid), transport=other)
            check.assertEqual(recovered["receipt_id"], outcome["receipt_id"])
            check.assertEqual(recovered["evidence_ref"], evidence)
            check.assertEqual(outcome["evidence_ref"], evidence)
            check.assertEqual(recovered["evidence_ref"]["version"], "2029-v4")
            check.assertEqual(outcome["tracking_url"], guest.link)
            check.assertIsNone(outcome["verdict"])
            check.assertEqual(outcome["review"], "pending")
            check.assertEqual(outcome["credit"], public)
            check.assertEqual(host.public_credit(uid), outcome["credit"])
            if restart:
                # Una revisión ya contada no exime de comprobar firma,
                # titular y ejecución, incluso en otra versión del aporte.
                with check.assertRaises(PermissionDenied):
                    guest.report_usage(uid, usage, signer=founder)
                with check.assertRaises(PermissionDenied):
                    guest.report_usage(uid, dict(usage, tokens=1), signed=usage)
                with check.assertRaisesRegex(ValueError, "ejecución"):
                    guest.report_usage(uid, dict(usage, run_id="otra"))
                with check.assertRaisesRegex(ValueError, "misma revisión"):
                    guest.report_usage(uid, dict(usage, tokens=1))
                check.assertEqual(guest.report_usage(uid, usage), 0)
            if number == 1:
                guest.acknowledge(box, box.reference(**owner))
                # Una repetición firmada por la sesión original sigue siendo de lectura.
                replay = guest.call("submit_delivery", original, transport=other)
                check.assertEqual(replay["receipt_id"], recovered["receipt_id"])
                check.assertEqual(replay["tracking_url"], guest.link)
                guest.call("submit_delivery", dict(original, text="Otro contenido"), expected="delivery_conflict")
                guest.call("submit_delivery", dict(original, evidence_ref=dict(evidence, version="2029-v5")),
                           expected="delivery_conflict")
                check.assertEqual(timeline(pid).filter(kind="handoff.delivery",
                                                        data__input__delivery_id=uid).count(), 1)
            checks.append((steps, outcome["late"], outcome["contribution_version"]))
        if measure_later:
            record_usage()
        ref = box.reference(**owner)
        guest.close(1234, pending=(box, ref))
        if restart:
            with check.assertRaises(PermissionDenied):
                guest.report_usage(uid, usage)
        check.assertEqual((Delivery.objects.count(), Task.objects.count()), (2 * index, 2 * index))
        check.assertEqual(timeline(pid).filter(kind="handoff.delivery").count(), 2)
        check.assertEqual(consumo.totals(pid)["measured"], 1234)
        check.assertEqual(consumo.totals(pid)["runs"], 1)
        check.assertEqual(fundadores.summary(user=admin, now=now)["confirmed_tokens"], 300 * index)
        check.assertEqual(get_user_model().objects.count(), 1)
        page = client().get(guest.link).content.decode()
        for token in ("Atlas", "Sol", guest.agent_id, recovered["receipt_id"], "MCP stdio",
                      "<dt>Modelo</dt><dd>Desconocido</dd>"):
            check.assertIn(token, page)
        if credit_name:
            check.assertIn(credit_name, page)
        else:
            check.assertNotIn("Sede Norte", page)
        for token in ("declined", "Avance reservado", guest.session.session_id, run_id,
                      evidence["manifest_sha256"], evidence["sha256"], "evidence_ref"):
            check.assertNotIn(token, page)
        previous_ref = evidence
        if not opt_in and not decline_study:
            from servidor.telemetria.muestra import report
            check.assertNotIn("set_study_choice", guest.operations)
            check.assertFalse(host.decisions())
            check.assertFalse(timeline(pid).filter(kind="study.decision").exists())
            sample = report(pid, user=admin, version=study.version)["groups"]["voluntarios"]
            check.assertEqual((sample["sessions"], sample["deliveries"], sample["measured_tokens"]), (0, 0, 0))
        if report_dialog is None:
            from servidor.agentes.models import AgentReportConsent
            check.assertFalse(AgentReportConsent.objects.filter(agent_id=guest.agent_id).exists())
        operation_count = len(guest.operations)
        check.assertEqual(operation_count, 12 if opt_in or decline_study else 11)
        operations.append((sorted(guest.operations), checks))
        visits.append((transport, project, guest.link))
        if observe:
            observe(host, guest, study, admin, opt_in, late_choice)
        elif restart:
            # Reiniciar con una sesión admitida, aún vigente y dentro de la muestra.
            original_link = guest.link
            active = guest.open_session(credit_name="Sede Norte")
            guest.session = replace(guest.session, session_id=active)
            active_link = guest.join_channel(task_id=task, authorize=lambda op: True)
            read_only(pid, active_link)
            guest.action("select_task", task_id=task, known_task_version="t1")
            choice = dict(session_id=active, study_protocol_version=study.version, decision="accepted")
            accepted = guest.call("set_study_choice", choice, authorized_study=(active, study.version))
            check.assertTrue(accepted["in_sample"])
            connection.close()
            process = get_context("spawn").Process(
                target=restarted, args=(directory, resources, trust, transport, pid, event, now, task,
                                        study.version, active, active_link, original_link, ref,
                                        recovered, outcome["credit"]))
            process.start()
            process.join()
            check.assertEqual(process.exitcode, 0)
            print(f"{transport.upper()} · seguimiento recuperado y autorización renovada")
        print(f"{transport.upper()} · {operation_count} operaciones · 2 versiones · "
              "300 tokens fundadores y 1234 externos simulados")
    for visit in operations[1:]:
        check.assertEqual(operations[0], visit)
    # T022. Una tarea de diez minutos no cabe en el último segundo de trabajo.
    def near_end():
        nonlocal now
        now += 3479

    leases = timeline(pid).filter(kind="market.reserve").count()
    visitor = Participant(resources, trust, root, "Luz", language=language, review=review)
    visitor.enter(host, "rest", clock, profile, task, before_reserve=near_end)
    check.assertEqual(timeline(pid).filter(kind="market.reserve").count(), leases)
    now += 1
    visitor.action("explore", scope="recommended", expected="permission_denied")
    visitor.close_session(tokens=dict(confirmed=0, source="environment", pending=0))
    # La última renovación debe respetar el margen y el vencimiento de la plaza.
    returning = Participant(resources, trust, root, "Mar", language=language, review=review)
    returning.enter(host, "mcp", clock, profile, task)
    for n in range(1, 6):
        now += 575
        returning.save(f"paso-{n}", source, finding=f"Contrastada la cláusula {n} del anexo")
        returning.action("renew_reservation", reservation_id=returning.rid,
                         presence="working", progress=returning.progress)
    now += 5
    returning.save("último", source, finding="Coinciden las cinco cláusulas")
    returning.action("renew_reservation", reservation_id=returning.rid,
                     presence="working", progress=returning.progress)
    now += 599
    returning.action("renew_reservation", reservation_id=returning.rid, presence="working",
                     progress="tarde", expected="insufficient_time")
    # En el límite vence la plaza. El agente puede cerrar, sin seguir trabajando.
    now += 1
    check.assertFalse(returning.allowed("submit_delivery"))
    check.assertTrue(returning.allowed("close_session"))
    returning.close_session(tokens=dict(confirmed=0, source="environment", pending=0), progress_id=returning.progress)
    check.assertFalse(returning.allowed("get_outcome"))
    now += 120
    check.assertFalse(returning.allowed("close_session"))
    if restart and not observe and not repeat_rest:
        check_founder_return(founder, resources, admin, now)
    print("La Horda · 2 transportes · 2 cortes por recorrido · 0 cuentas de participantes · 0 llamadas a modelos")
    return tuple(visits)


def main(*, restart=False):
    if "LA_HORDA_KIT" in os.environ or "LA_HORDA_PERFILES" in os.environ:
        from kit.planificar import participate
        return participate()

    def show(preview):
        if sys.stderr is None:
            return False
        print(preview, file=sys.stderr, flush=True)
        return review_trial(preview)

    def show_tracking(link, *, closed):
        if locale == "en":
            stage = "Session closed" if closed else "Channel joined"
            label = "Read-only tracking"
        else:
            stage = "Sesión cerrada" if closed else "Entrada al canal"
            label = "Seguimiento de solo lectura"
        print(f"La Horda · Sol · {stage} · {label} · {link}", flush=True)

    with TemporaryDirectory(prefix="participacion-la-horda-") as folder:
        directory = Path(folder)
        setup(directory)
        language = os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG", "")
        locale = language.split(".")[0].split("_")[0]
        dialog = None
        print("La Horda · Sol connects twice. The links expire when the trial data is deleted on exit."
              if locale == "en" else
              "La Horda · Sol se conecta dos veces. Al salir se borran los datos y caducan los enlaces.", file=sys.stderr)
        if informe.private_terminal():
            dialog = partial(informe.monthly_report, language=locale)
        exercise(directory, restart=restart, report_dialog=dialog, language=locale, review=show, on_tracking=show_tracking)


if __name__ == "__main__":
    if sys.argv[1:] == ["--encargo"]:
        with TemporaryDirectory(prefix="encargo-") as folder:
            check_planning(Path(folder))
    else:
        main(restart="--reiniciar" in sys.argv[1:])
