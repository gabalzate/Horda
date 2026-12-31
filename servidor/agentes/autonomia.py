"""Turnos autónomos del piloto local. Nunca abre conexiones con modelos externos."""

from contextlib import contextmanager
from datetime import UTC, datetime
import fcntl
import os
from time import time, monotonic
from uuid import uuid4

from django.core.exceptions import PermissionDenied

from kit import ensayo, planificar
from kit.nucleo import identidad, instalar
from servidor.administracion.estado import project_state
from servidor.administracion.models import Project
from servidor.administracion.proyectos import require_administrator
from servidor.investigacion import motor, rondas
from servidor.investigacion.acciones import editing, timeline
from servidor.investigacion.ayuda import availability
from servidor.investigacion.grafo import snapshot
from servidor.tareas import run_local_turn
from . import catalogo, fundadores, mercado
from .models import FounderAttempt, FounderEvent
from .turno_fundador import propose

PAIR = ("Atlas", "Nara")


def _owner(pid, user):
    actor = require_administrator(user)
    project = Project.objects.select_related("root").get(pk=pid)
    if (project.root.author_id != actor
            or project.settings_snapshot["trial"]["simulated_agents"] is not True):
        raise PermissionDenied("Solo el titular de un proyecto de ensayo puede iniciarlo")
    return project


def _connect(directory, user, daily_tokens, limits=None):
    config = FounderEvent.objects.filter(kind="connect").order_by("sequence").last()
    now = int(time())
    models = catalogo.profiles()
    if config and (config.actor_id != require_administrator(user) or config.data["models"] != models
                   or not config.data.get("require_contact") or config.data["included_micros"]
                   or not config.data["included_only"]
                   or any(r["version"] != "manual" for r in config.data["rates"].values())):
        raise PermissionDenied("La configuración no corresponde al ensayo local de este titular")
    active = config and now < config.data["period_end"]
    if active and daily_tokens is not None and daily_tokens != config.data["daily_tokens"]:
        raise ValueError("Ya hay un límite diario vigente. Se conserva el periodo")
    if limits is not None and (active or daily_tokens != fundadores.POR_IDENTIDAD
                               or type(limits) is not dict or limits.keys() != models.keys()
                               or any(type(n) is not int or n < 0 for n in limits.values())):
        raise ValueError("Comprueba los límites diarios de cada identidad")
    if not active:
        if daily_tokens == fundadores.POR_IDENTIDAD:
            if limits is None:
                raise ValueError("Define los límites diarios de cada identidad")
        elif type(daily_tokens) is not int or daily_tokens <= 0:
            raise ValueError("Define los límites del ensayo para este periodo")
    identities = {}
    for name in models:
        path = directory / name.lower()
        if config and not path.exists():
            raise ValueError("Utiliza el directorio original de los fundadores")
        client = planificar.distribution(instalar.private(path))
        expected = config.data["identities"][name] if config else None
        local = client.open_profile(path / "kit", name.lower(), expected_agent_id=expected)
        identities[name] = local.agent_id
    if not active:
        rates = {m: dict(version="manual", input=0, cache=0, output=0) for m in models.values()}
        previous = config.data["individual"] if config else {}
        if daily_tokens == fundadores.POR_IDENTIDAD:
            individual = {identities[name]: min(value, previous.get(identities[name], value))
                          for name, value in limits.items()}
        else:
            individual = {uid: min(value, daily_tokens) for uid, value in previous.items()}
        fundadores.connect(user=user, identities=identities, daily_tokens=daily_tokens, individual=individual,
                            period_start=now, period_end=now + 86400, included_micros=0,
                            rates=rates, included_only=True, require_contact=True,
                            reason="Ensayo automático local sin inferencia ni recargas")
    return identities, models


@contextmanager
def connected(directory, project_id, *, user, daily_tokens=None, limits=None):
    """Un solo proceso por directorio privado. La conexión no arranca una investigación."""
    _owner(project_id, user)
    if directory.resolve().is_relative_to(ensayo.ROOT):
        raise ValueError("Conserva las identidades fuera del proyecto")
    directory = instalar.private(directory)
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    links = {}
    worker = None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Los fundadores ya tienen un ejecutor activo") from None
        identities, models = _connect(directory, user, daily_tokens, limits)
        issuer = directory / "emisor"
        public = identidad.keypair(issuer)

        def sign(payload):
            return identidad.sign(issuer, payload)

        def clock():
            return datetime.fromtimestamp(int(time()), UTC).isoformat()

        for name in PAIR:
            runner = planificar.open_runner(directory / name.lower(), name.lower(), identities[name],
                                            web_key=public, capacity=1, model=models[name], clock=clock)
            links[name] = fundadores.pair_runner(name, runner, user=user, sign=sign)
        fundadores.record_connections(links, user=user, project_id=project_id)
        worker = Worker(directory, project_id, user, links)
        yield worker
    finally:
        try:
            for link in links.values():
                link.cerrar()
            if worker:
                worker.closed = True
                user.refresh_from_db()
                if user.is_active and user.is_superuser:
                    fundadores.record_connections({}, user=user, project_id=project_id)
        finally:
            os.close(fd)


class LocalDraft:
    """Dos estrategias deterministas para verificar el recorrido sin inventar hallazgos."""
    local_only = True
    provider = "ensayo-local"

    def __init__(self, founder, model):
        self.founder, self.model = founder, model

    def complete(self, request):
        objective = request["input"]["objective"]
        proposal = self.draft(objective["question_id"], objective["question"])
        result = {k: request[k] for k in ("request_id", "run_id", "permission_sequence", "model")}
        # Una unidad de salida del fondo ficticio por borrador. El contrato
        # reserva el cero para respuestas sin contenido.
        return dict(result, usage=dict(input_tokens=0, cache_tokens=0, output_tokens=1),
                    output=dict(proposal=proposal))

    def draft(self, question_id, question):
        if self.founder == PAIR[0]:
            goal = "Identificar la evidencia necesaria"
            activity = "Identificar una fuente y señalar el pasaje que permite contrastar la pregunta."
            criterion = "Registrar el enlace, la fecha y el pasaje exacto."
        else:
            goal = "Comprobar el alcance y los límites de la evidencia"
            activity = "Buscar una condición que impida aplicar la evidencia a la pregunta."
            criterion = "Explicar una limitación concreta o documentar cómo se descartó."
        proposal = dict(schema_version=2, general_objective=f"Ensayo local · {goal} · {question}",
                        specific_objectives=[activity], assumptions=[], sources=[],
                        activities=[dict(objective_index=0, text=activity, criterion=criterion)])
        if question_id == "P1":
            proposal["branches"] = [
                dict(text=f"¿Qué fuente primaria permite evaluar «{question}»?",
                     contribution="Identificar una fuente primaria que pueda consultarse."),
                dict(text=f"¿Qué criterio verificable debe cumplir una respuesta a «{question}»?",
                     contribution="Precisar una condición de aceptación comprobable.")]
            if self.founder == PAIR[1]:
                proposal["branches"].reverse()
        return proposal


def _critique(pair):
    criterion = pair[1]["proposal"]["activities"][0]["criterion"]
    return dict(actor=pair[1]["actor"], target=pair[0]["sequence"], action="ampliar",
                reason=f"Ensayo local. Además de citar la fuente, hay que comprobar su alcance. {criterion}",
                evidence=f"Criterio de la segunda propuesta, aporte {pair[1]['sequence']}.")


def _decision(originals):
    selected = originals[0]
    draft = selected["proposal"]
    criteria = [p["proposal"]["activities"][0]["criterion"] for p in originals]
    fields = dict(selected=selected["sequence"], scope=draft["general_objective"], dissent=[],
                  reason="Ensayo local. Se conserva la búsqueda de evidencia y se añade el control de alcance.",
                  closure_criteria=criteria)
    if draft.get("branches"):
        fields["children"] = [
            dict(branch_index=i, scope=b["text"], general_objective=b["contribution"],
                 specific_objectives=[b["contribution"]], assumptions=[], closure_criteria=criteria)
            for i, b in enumerate(draft["branches"])]
    else:
        fields.update(assessment=dict(bounded=True, independent_check=True, little_gain=True),
                      assessment_reasons=dict(bounded="Se solicita un único elemento verificable.",
                                              independent_check="Otra persona puede cotejarlo con la fuente.",
                                              little_gain="Dividir una sola comprobación duplicaría el cotejo."))
    return fields


class Worker:
    """Un paso por llamada. El historial y los acuses son la única cola de reanudación."""

    def __init__(self, directory, pid, user, links):
        self.directory, self.pid, self.user, self.links = directory, pid, user, links
        self.renewed = monotonic()
        self.auth = user.get_session_auth_hash()
        self.closed = False

    def _grants(self, graph, project):
        active = {node["event_id"] for node in graph.nodes.values()}
        grants = {}
        for row in timeline(self.pid, until=graph.cut).filter(kind="execution.start"):
            if (row.actor_id != require_administrator(self.user) or row.event_id not in active
                    or row.data["inference_authorized"] is not False):
                continue
            origin = row.data["origin"]
            if row.event_id == project.root_id and origin == dict(kind="administrator", depth=0):
                grants[row.event_id] = row
            elif origin["kind"] == "division":
                parent = grants.get(origin["parent_event_id"])
                if (parent and parent.data["allow_children"] and parent.pk.hex == origin["execution_id"]
                        and origin["depth"] == parent.data["origin"]["depth"] + 1):
                    grants[row.event_id] = row
        return grants

    def _turn(self, state):
        attempted = set(FounderAttempt.objects.filter(execution_id=state["execution_id"])
                        .values_list("holder_id", flat=True))
        candidates = [(state["event_id"], link.agent_id) for link in self.links.values()
                      if link.agent_id not in attempted]

        def call(assignment, link):
            if assignment["execution_id"] != state["execution_id"]:
                return dict(state="stale")
            name = assignment["founder"]
            provider = LocalDraft(name, link.ficha()["model"])
            return propose(self.directory / name.lower(), assignment, link, provider, user=self.user)

        result = run_local_turn(self.pid, candidates, user=self.user, links=self.links, call=call)
        return result and result["state"]

    def _ours(self, grant):
        """Nunca abrir ni decidir originales de un turno manual o de otro ejecutor."""
        attempts = FounderAttempt.objects.filter(project_id=self.pid, event_id=grant.event_id,
                                                 execution_id=grant.pk.hex, reconciled_at__isnull=False,
                                                 receipt__isnull=False, request_id__startswith="original-")
        holders = {link.agent_id for link in self.links.values()}
        return {a.holder_id: a.receipt["sequence"] for a in attempts
                if a.holder_id in holders and a.session_id == "local-" + a.run_id
                and a.request_id == "original-" + a.run_id and a.permission_sequence == grant.sequence}

    def _advance(self, grant, reading, args, step):
        eid = grant.event_id
        actor = require_administrator(self.user)
        with editing(self.pid):
            # No atribuir una intervención a una lectura obsoleta ni a otro titular.
            if timeline(self.pid).last().sequence != args["cut"]:
                return "stale"
            holders = [link.agent_id for link in self.links.values()]
            receipts = self._ours(grant)
            if set(receipts) != set(holders) or reading["state"]["proposals"] != 2:
                return None
            if step == "reveal":
                rondas.reveal(self.pid, eid, actor_id=actor, reason="Ensayo local. Contrastar los dos originales.")
                return step
            debate = reading["debate"]
            by_actor = {p["actor"]: p for p in debate["proposals"]}
            if any(by_actor.get(a, {}).get("sequence") != receipts[a] for a in holders):
                return None
            pair = [by_actor[a] for a in holders]
            for original, (name, link) in zip(pair, self.links.items(), strict=True):
                provider = LocalDraft(name, link.ficha()["model"])
                if original["proposal"] != provider.draft(grant.event.question_id, grant.event.text):
                    return None
            expected = _critique(pair)
            if step == "discuss" and not debate["comments"]:
                rondas.discuss(self.pid, eid, actor_id=expected["actor"], target=expected["target"],
                               action=expected["action"], comment=expected["reason"], evidence=expected["evidence"])
                return step
            if step == "decide" and len(debate["comments"]) == 1:
                comment = debate["comments"][0]
                if comment != dict(expected, sequence=comment["sequence"]):
                    return None
                result = motor.apply_step(self.pid, eid, user=self.user, decision=_decision(pair), **args)
                return result["decision"]

    def _publish(self, graph, grants):
        context = dict(state="active", branches=availability(self.pid, graph=graph))
        required = mercado.estimates_required(graph, user=self.user, context=context)
        if not required:
            return None
        work = {}
        for item in required:
            eid = item["event_id"]
            grant = grants.get(eid)
            if (not grant or len(self._ours(grant)) != 2 or not timeline(self.pid, event_id=eid).filter(
                    kind="planning.action", actor_id=grant.actor_id, data__execution_id=grant.pk.hex,
                    data__request_id__startswith="local-", data__result__decision="atomic").exists()):
                return None
            limits = grant.data["limits"]
            work[eid] = mercado.LeafWork("verificación", limits["estimated_minutes"], limits["estimated_tokens"])
        mercado.publish_trial_tasks(self.pid, user=self.user, cut=graph.cut, work=work, reuse_published=True)
        return "published"

    def step(self):
        if self.closed:
            raise RuntimeError("El ejecutor está cerrado")
        for link in self.links.values():
            link.ficha()
        self.user.refresh_from_db()
        if self.user.get_session_auth_hash() != self.auth:
            raise PermissionDenied("El acceso del titular ha cambiado")
        project = _owner(self.pid, self.user)
        if monotonic() - self.renewed >= 25:
            for link in self.links.values():
                link.latido()
            fundadores.record_connections(self.links, user=self.user, project_id=self.pid)
            self.renewed = monotonic()
        graph = snapshot(self.pid)
        if project_state(self.pid, until=graph.cut) != "active":
            return "paused"
        grants = self._grants(graph, project)
        if not grants:
            return "waiting_start"
        balance = fundadores.summary(user=self.user)
        if balance["status"] not in ("active", "expiring") or balance["mode"] != "manual":
            return "fund_unavailable"
        threshold = project.settings_snapshot["deliberation"]["participation_threshold"]
        pending = None
        for eid, grant in grants.items():
            reading = motor.read_round(self.pid, eid, user=self.user)
            state = reading["state"]
            if state["execution_id"] != grant.pk.hex or state["cut"] != graph.cut:
                return "stale"
            args = dict(cut=graph.cut, request_id="local-" + uuid4().hex, target_version=state["target_version"])
            step = motor.advance(self.pid, eid, reading=reading, **args).step
            if step == "wait":
                if state["status"] == "split" and not state["allow_children"]:
                    pending = "waiting_children"
                elif state["status"] not in ("split", "atomic"):
                    pending = state["status"]
                continue
            if threshold and threshold > len(self.links) and step != "kit_proposals":
                pending = "waiting_participants"
                continue
            if step == "kit_proposals":
                if state["proposals"] != len(self._ours(grant)):
                    pending = "manual"
                    continue
                result = self._turn(state)
            else:
                result = self._advance(grant, reading, args, step)
            if result:
                return result
            pending = "manual"
        return self._publish(graph, grants) or pending or "idle"
