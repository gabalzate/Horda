"""Entrada manual del kit instalado al piloto local. No existe adaptador de inferencia."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from io import BytesIO
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.core.handlers.wsgi import WSGIRequest

from kit import cliente
from kit.adaptadores import entrada, informe
from kit.adaptadores.respuestas import check_proposal_receipt
from kit.adaptadores.tuberias import decode, encode
from kit.nucleo import instalar, limites
from kit.nucleo.intercambio import _rest_request, exchange
from servidor.investigacion.acciones import editing, text, timeline
from servidor.investigacion.criterios import validate_proposal
from . import fundadores, mercado, planificacion
from .acreditacion import Proof, payload
from .contrato import Rejected, VERSIONS
from .models import FounderEvent
from .participacion import ConnectedTrial, FounderRun
from .transportes import create_rest_urls


def _rest(pipe, op, dispatch):
    """Resolver el POST en las rutas privadas de T023 sin montar una URL en el portal."""
    path = "/api/v1/" + op
    data = encode(_rest_request(pipe, path)["body"])
    request = WSGIRequest({"REQUEST_METHOD": "POST", "PATH_INFO": path, "wsgi.input": BytesIO(data),
                           "CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(data))})
    # Evitar que la caché global de rutas conserve el cierre con la firma.
    match = next((matched for pattern in create_rest_urls(dispatch)
                  if (matched := pattern.resolve(path.lstrip("/")))), None)
    if not match:
        raise OSError("La ruta no corresponde al catálogo")
    response = match.func(request, **match.kwargs)
    if response.status_code != 200:
        raise OSError("El transporte REST interno no confirmó el envío")
    pipe.send(dict(status=200, body=decode(response.content.decode())))


class _Profile:
    """Acreditar cada operación por separado. La elección sigue bajo el cerrojo local."""

    def __init__(self, project_id, event_id, client, destination, agent, identity, *, founder=True):
        cliente.planning_target(project_id, event_id)
        if FounderEvent.owns_identity(identity) != founder:
            raise PermissionDenied("El perfil no corresponde al tipo de turno")
        self.host = ConnectedTrial(project_id, event_id, kit_versions=("0.4.0", "0.5.0"))
        self.catalog = client.verified_catalog()
        self.profile = client.open_profile(destination, agent, expected_agent_id=identity,
                                           supported=self.host.service.supported)
        if self.profile.agent_id != identity:
            raise PermissionDenied
        self.destination = destination
        self.trust = client.trust

    def sign(self, op, envelope, **approval):
        nonce = self.host.challenge(**approval)
        message = payload(self.host.project_id, self.host.event_id, nonce, op, envelope)
        return Proof(nonce, self.profile.public, self.profile.sign(message))

    def verify(self, op, data):
        if not self.host.verify_read(op, data, proof=self.sign(op, data), identity=self.profile.agent_id):
            raise PermissionDenied

    def assignment(self):
        identity = self.profile.agent_id
        with instalar.active_profile(self.destination, identity):
            self.verify("planning_assignment", {})
            return cliente.read_assignment(self.host.project_id, self.host.event_id,
                                           lambda pid, event: planificacion.assignment(pid, event, identity))

    def operation(self, transport):
        if transport not in ("rest", "mcp"):
            raise ValueError("Transporte local desconocido")
        version = self.profile.info["kit_version"]

        def call(op, body, *, kit_version=version, **approval):
            if kit_version != version:
                raise PermissionDenied
            envelope = dict(VERSIONS, kit_version=version, input=deepcopy(body))
            informe.check_exchange(op, (envelope, approval))
            proof = self.sign(op, envelope, **approval)

            def dispatch(name, request):
                result = self.host.dispatch(name, request, proof=proof)
                informe.check_exchange(name, result)
                return result

            answer = exchange(self.destination, self.trust, transport, op, envelope, dispatch, rest=_rest)
            if "error" in answer:
                raise Rejected(answer["error"]["code"])
            return answer["result"]

        return call


def assignment(project_id, event_id, *, client, destination, agent, identity):
    """Solo la ficha del encargo del titular. No se abre una sesión ni se leen otros originales."""
    return _Profile(project_id, event_id, client, destination, agent, identity).assignment()


def progress(project_id, event_id, *, client, destination, agent, identity, tracking_url):
    """Contrastar el recibo local con el canal del titular sin abrir O02."""
    member = _Profile(project_id, event_id, client, destination, agent, identity)
    with instalar.active_profile(destination, identity):
        tracking_id = entrada.check_tracking(member.profile, project_id, tracking_url)
        proof = member.sign("founder_progress", dict(tracking_id=tracking_id))
        result = member.host.founder_progress(identity, tracking_id, proof=proof)
        if result["tracking_url"] != tracking_url or result["access"] != "read_only":
            raise PermissionDenied
        return result


def receipt(project_id, event_id, *, client, destination, agent, identity, request_id, proposal):
    """Consultar con el original privado, incluso tras el cierre. Nunca intentar un envío."""
    text(request_id, "Falta la referencia de petición", 128)
    proposal = validate_proposal(proposal)
    member = _Profile(project_id, event_id, client, destination, agent, identity)
    with instalar.active_profile(destination, identity):
        member.verify("proposal_receipt", dict(request_id=request_id, proposal=proposal))
        saved = planificacion.receipt(project_id, event_id, identity, request_id, proposal)
        if saved is None:
            return dict(status="not_received")
        return check_proposal_receipt(request_id, saved)


def submit(project_id, event_id, *, client, destination, agent, identity, alias, minutes,
           request_id, proposal, transport, review):
    """Tras una caída basta la referencia y el contenido original, sin reactivar el turno."""
    text(request_id, "Falta la referencia de petición", 128)
    proposal = validate_proposal(proposal)
    member = _Profile(project_id, event_id, client, destination, agent, identity)
    profile = member.profile
    call = member.operation(transport)
    brief = member.assignment()
    if brief["status"] not in ("open", "already_submitted"):
        raise Rejected(brief["status"])

    def confirm(preview):
        target = f"Proyecto · {project_id}\nEvento · {event_id}\nTransporte local · {transport.upper()}"
        if brief["status"] == "already_submitted":
            detail = "Original recibido. Solo se comprobará su acuse."
        else:
            detail = (f"{brief['question_id']} · {brief['target_version']} · {brief['estimated_minutes']} min\n"
                      f"Retención prevista · {brief['estimated_tokens']} tokens y {brief['margin']} de margen\n"
                      "Un depósito manual sin inferencia.")
        return review(f"{preview}\n{target}\n{detail}")

    version, body = entrada.reviewed_session(profile.info, alias=alias, specialty="planning",
                                             minutes=minutes, review=confirm)
    if brief["status"] == "open":
        # El titular ya eligió este encargo. Un corte posterior no acredita
        # recepción y la referencia nunca reemplaza la nueva lectura de prepare.
        instalar.remember_assignment(destination, profile, project_id=project_id, event_id=event_id,
                                     question_id=brief["question_id"], task_id=brief["task_id"],
                                     task_version=brief["task_version"])
    with instalar.active_profile(destination, identity):
        member.verify("proposal_receipt", dict(request_id=request_id, proposal=proposal))
        with fundadores.manual_turn(project_id, identity), editing(project_id):
            saved = planificacion.receipt(project_id, event_id, identity, request_id, proposal)
            if saved:
                return check_proposal_receipt(request_id, saved)
            task = planificacion.prepare(project_id, event_id)
            if task["status"] != "open":
                raise Rejected(task["status"])
            if brief["status"] != "open" or any(task[key] != brief[key] for key in task):
                raise Rejected("task_version_changed")
            opened = call("open_session", body, kit_version=version, reviewed_open=deepcopy(body))
            ack, link = _deposit(member, call, task, opened["session_id"], minutes, request_id, proposal)
        entrada.save_tracking(profile, project_id, link)
        return ack


def _deposit(member, call, task, sid, minutes, request_id, proposal):
    host, profile = member.host, member.profile
    project_id, event_id = host.project_id, host.event_id
    permit = timeline(project_id, event_id=event_id).get(kind="planning.enable").data
    token_cap = permit["estimated_tokens"] + permit["margin"]
    session = mercado.Session(profile.agent_id, sid, frozenset({"planning"}), minutes, token_cap,
                              questions=frozenset({task["question_id"]}))
    choice = mercado.select_task(project_id, session=session, task_id=task["task_id"],
                                 known_task_version=task["task_version"], event_id=event_id)
    work = FounderRun(task["task_id"], task["task_version"], "round_proposal", choice["slot_ids"][0],
                      uuid4().hex, permit["estimated_tokens"], permit["margin"],
                      "Depósito manual sin inferencia")
    environment = limites.Environment.from_profile(
        instalar.select_kit(member.catalog, instalar.PROFILE), {"one_off", "duration_limit"})
    clock = lambda: datetime.now(UTC)
    start = clock()
    grant = limites.Grant(mode="one_off", selection="manual", tasks=frozenset({work.task_id}),
                          authorized=True, starts_at=start, ends_at=start + timedelta(minutes=minutes))
    local = limites.Session(grant, clock)
    if not local.start(environment, trigger="person").allowed:
        raise PermissionDenied
    local.select(work.task_id)

    def allowed(operation, **effort):
        return (operation in {"join_channel", "select_task", "reserve_task", "collaborate", "close_session"}
                and local.permits(environment, work.task_id, operation, **effort))

    link = host.admit(session, task_id=work.task_id, authorize=allowed, founder=work)
    offer = call("select_task", dict(session_id=sid, task_id=work.task_id,
                                     known_task_version=work.task_version))
    lease = call("reserve_task", dict(session_id=sid, task_id=work.task_id, task_version=work.task_version,
                                      role=work.role, slot_id=work.slot_id))
    if lease["tracking_url"] != link or lease["handoff"] is not None:
        raise PermissionDenied
    ack = entrada.round_proposal(profile, session_id=sid, offer=offer, reservation=lease,
                                 request_id=request_id, proposal=proposal, call=call)
    # El único trabajo autorizado es copiar texto ya escrito. No se
    # atribuyen a esta operación los tokens de una generación externa.
    fundadores.settle(project_id, session=session, run_id=work.run_id,
                      input_tokens=0, cache_tokens=0, output_tokens=0)
    mercado.release_task(project_id, session=session, reservation_id=lease["reservation_id"],
                         reason="Propuesta depositada")
    closed = call("close_session", dict(session_id=sid, tokens=dict(confirmed=0, pending=0, source="kit")))
    entrada.confirm_tracking(link, closed, progress_id=None)
    local.finish()
    return ack, link
