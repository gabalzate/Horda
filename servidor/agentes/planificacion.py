"""Convocatorias privadas del piloto local, derivadas de una ronda ya existente."""

from hashlib import sha256
import logging

from django.core.exceptions import PermissionDenied
from django.db.models import Exists, OuterRef, Q

from servidor.administracion.estado import project_state, require_active
from servidor.administracion.moderacion import channel_restricted
from servidor.administracion.proyectos import require_administrator
from servidor.investigacion.acciones import append, editing, text, timeline
from servidor.investigacion.ayuda import availability
from servidor.investigacion.grafo import snapshot
from servidor.investigacion.models import ResearchEvent
from servidor.investigacion.rondas import _store_proposal, planning_permit
from . import fundadores, mercado
from .contrato import Rejected
from .models import FounderEvent


def _task_id(start):
    return "plan-" + sha256(start.pk.bytes).hexdigest()


def _current(graph, event_id):
    node = next((item for item in graph.nodes.values() if item["event_id"] == event_id), None)
    if node is None:
        raise ValueError("La versión no está vigente en este proyecto")
    return node


def _block(graph, node, rows, estimate, now, *, actor=None, context=None):
    state = context["state"] if context else project_state(graph.project_id, until=graph.cut)
    if state != "active":
        return state
    if node["decision"] or rows.filter(kind="round.reveal").exists():
        return "round_closed"
    inputs = context["branches"] if context else availability(graph.project_id, graph=graph)
    if not inputs[node["question_id"]]["ready"]:
        return "waiting_inputs"
    if estimate is None:
        if rows.filter(kind="round.initial").exists():
            return "unbound_proposal"
        return "authorization_required"
    if actor is not None:
        return fundadores.planning_block(actor, project_id=graph.project_id, estimated_tokens=estimate["estimated_tokens"],
                                          margin=estimate["margin"], now=now)
    book = fundadores._Book(now)
    if not book.config or book.now >= book.config["period_end"]:
        return "fund_not_configured"
    balance = book.balance()[0]
    if balance["suspended"]:
        return "cap_not_guaranteed"
    if balance["available_tokens"] < estimate["estimated_tokens"] + estimate["margin"]:
        return "token_limit"
    return None


def _visible_start(rows, graph):
    start = rows.filter(kind="round.start").first()
    if start and (start.data.get("visible_from") or 0) <= graph.cut:
        return start
    return None


def enable(project_id, event_id, *, user, estimated_minutes, estimated_tokens, margin, now=None):
    """Un permiso administrativo por versión. No admite una previsión implícita."""
    actor = require_administrator(user)
    return _enable(project_id, event_id, actor=actor, estimated_minutes=estimated_minutes,
                   estimated_tokens=estimated_tokens, margin=margin, now=now)


def _enable(project_id, event_id, *, actor, estimated_minutes, estimated_tokens, margin, now):
    """Compartir la convocatoria con el inicio local, sin conceder permiso de ejecución."""
    for value in (estimated_minutes, estimated_tokens, margin):
        fundadores._count(value, 1)
    fundadores._count(estimated_tokens + margin)
    with editing(project_id) as project:
        graph = snapshot(project_id)
        node = _current(graph, event_id)
        rows = timeline(project_id, event_id=event_id)
        start = _visible_start(rows, graph)
        if not start:
            raise Rejected("no_assignment")
        data = dict(start=start.sequence, estimated_minutes=estimated_minutes,
                    estimated_tokens=estimated_tokens, margin=margin)
        previous = rows.filter(kind="planning.enable").first()
        if previous:
            if previous.actor_id != actor or previous.data != data:
                raise ValueError("La ronda ya tiene otra autorización")
        else:
            require_active(project_id)
            if node["decision"] or rows.filter(kind="round.reveal").exists():
                raise ValueError("La ronda ya no admite originales")
            if rows.filter(kind="round.initial").exists():
                raise Rejected("unbound_proposal")
            append(project, event_id, kind="planning.enable", actor_id=actor,
                   reason="Autorización de planificación local sin inferencia", data=data)
        return prepare(project_id, event_id, now=now)


def prepare(project_id, event_id, *, now=None):
    """Releer el permiso bajo bloqueo. Un barrido repetido no cambia el corte."""
    with editing(project_id) as project:
        graph = snapshot(project_id)
        node = _current(graph, event_id)
        rows = timeline(project_id, event_id=event_id)
        start = _visible_start(rows, graph)
        if not start:
            return dict(status="no_assignment")
        permit = planning_permit(rows, start.sequence)
        estimate = permit.data if permit else None
        reason = _block(graph, node, rows, estimate, now)
        if reason:
            return dict(status=reason)
        task_id = _task_id(start)
        previous = timeline(project_id).filter(kind="market.publish", data__task_id=task_id).last()
        offer = mercado._publish(
            project, previous, event_id=event_id, question=node["question_id"],
            actor_id=permit.actor_id, task_id=task_id, role="round_proposal",
            target_version=f"V{node['version']}", skill="planning", priority=1,
            estimated_minutes=estimate["estimated_minutes"], estimated_tokens=estimate["estimated_tokens"],
            slots=len(fundadores.PROFILES), planning_start=start.sequence, reason=start.data["criteria"])
        return dict(status="open", task_id=task_id, task_version=offer.data["task_version"],
                    channel_id=event_id, question_id=node["question_id"], target_version=offer.data["target_version"])


def _public_version(graph, node, start):
    """La división publica objetivos para cada hija. Una revisión no los hereda por coincidencia de código."""
    context = dict(text=node["text"], criteria=start.data["criteria"], background=start.data["background"])
    for row in reversed(graph.changes):
        if row.kind == "tree.decision" and row.sequence == start.data.get("visible_from"):
            for child in row.data["children"]:
                if child["event_id"] == node["event_id"]:
                    context.update(general_objective=child["general_objective"],
                                   specific_objectives=child["specific_objectives"])
                    return context
    return context


def assignment(project_id, event_id, actor, *, now=None):
    """Lectura del anfitrión tras comprobar la firma local del perfil."""
    graph = snapshot(project_id)
    node = _current(graph, event_id)
    rows = timeline(project_id, event_id=event_id, until=graph.cut)
    if not FounderEvent.owns_identity(actor) or channel_restricted(project_id, event_id, actor):
        raise PermissionDenied
    if rows.filter(kind="round.initial", actor_id=actor).exists():
        return dict(status="already_submitted")
    start = _visible_start(rows, graph)
    if not start:
        return dict(status="no_assignment")
    permit = planning_permit(rows, start.sequence)
    reason = _block(graph, node, rows, permit.data if permit else None, now, actor=actor)
    if reason:
        return dict(status=reason)
    publication = rows.filter(kind="market.publish", data__planning_start=start.sequence).first()
    if not publication:
        return dict(status="awaiting_publication")
    task = publication.data
    if (task["event_id"] != event_id
            or task["question_id"] != node["question_id"] or task["target_version"] != f"V{node['version']}"
            or task["task_id"] != _task_id(start) or task["role"] != "round_proposal"
            or any(task[key] != permit.data[key] for key in ("estimated_minutes", "estimated_tokens"))):
        raise PermissionDenied
    return dict(status="open", project_id=project_id, channel_id=event_id, **_public_version(graph, node, start),
                margin=permit.data["margin"], **{key: task[key] for key in (
                    "task_id", "task_version", "target_version", "question_id", "role",
                    "estimated_minutes", "estimated_tokens")})


def resume_pending(*, after=None, limit=32, now=None):
    """Recorrer inicios confirmados. El cursor es prescindible tras una caída."""
    # Alta, división y reformulación crean un solo inicio por versión. Las
    # rondas sin permiso no ocupan el lote ni requieren bloquear el proyecto.
    later = ResearchEvent.objects.filter(project_id=OuterRef("project_id"), event_id=OuterRef("event_id"),
                                          sequence__gt=OuterRef("sequence"))
    authorized = later.filter(kind="planning.enable")
    finished = later.filter(Q(kind__in=("round.reveal", "tree.revision", "tree.merge"))
                            | Q(kind="market.publish", data__has_key="planning_start"))
    pending = ResearchEvent.objects.filter(Exists(authorized), ~Exists(finished), kind="round.start")
    if after is not None:
        pending = pending.filter(pk__gt=after)
    batch = list(pending.order_by("pk").values_list("pk", "project_id", "event_id")[:limit])
    for _, project_id, event_id in batch:
        try:
            # Volver a validar inicio, permiso, vigencia y fondo bajo el bloqueo.
            prepare(project_id, event_id, now=now)
        except (ValueError, PermissionDenied, Rejected, ResearchEvent.DoesNotExist):
            logging.getLogger(__name__).warning("No se pudo preparar la ronda %s de %s", event_id, project_id)
    return batch[-1][0] if len(batch) == limit else None


def receipts_match(rows):
    """Un acuse por original y titular en la versión y el corte consultados, sin leer los textos.

    Tras la apertura no se acredita nada nuevo. Un original o un acuse posterior
    delata una apertura anticipada o una sustitución.
    """
    originals = dict(rows.filter(kind="round.initial").values_list("sequence", "actor_id"))
    if len(set(originals.values())) != len(originals):
        return False
    openings = list(rows.filter(kind="round.reveal").values_list("sequence", flat=True))
    if len(openings) > 1:
        return False
    leases = {}
    records = rows.filter(Q(kind="planning.receipt") | Q(kind="market.reserve", data__role="round_proposal"))
    for kind, sequence, actor, data in records.values_list("kind", "sequence", "actor_id", "data"):
        rid = data.get("reservation_id")
        if type(rid) is not str or not rid:
            return False
        if kind == "market.reserve":
            if rid in leases or data.get("agent_id") != actor or data.get("founder") is not True:
                return False
            leases[rid] = (sequence, actor)
            continue
        number = data.get("sequence")
        lease = leases.get(rid)
        if (type(number) is not int or originals.pop(number, None) != actor
                or not lease or lease[1] != actor or not lease[0] < number < sequence
                or openings and sequence >= openings[0]
                or type(data.get("request_id")) is not str or not data["request_id"].strip()):
            return False
    return not originals


def critique_context(project_id, event_id, actor, *, target_version):
    """Originales abiertos para una crítica, con la secuencia propia y sin nombrar a los autores.

    El anfitrión acredita antes al actor. Nunca se elige la autoría desde la respuesta del modelo.
    """
    if not FounderEvent.owns_identity(actor) or channel_restricted(project_id, event_id, actor):
        raise PermissionDenied
    graph = snapshot(project_id)
    node = _current(graph, event_id)
    if target_version != f"V{node['version']}":
        raise ValueError("La crítica no corresponde a la versión vigente")
    if project_state(project_id, until=graph.cut) != "active":
        raise Rejected("decision_pending", reason="El proyecto no está activo.")
    if node["decision"]:
        raise Rejected("decision_pending", reason="La ronda ya tiene una decisión.")
    rows = timeline(project_id, event_id=event_id, until=graph.cut)
    openings = list(rows.filter(kind="round.reveal").values_list("sequence", flat=True))
    originals = list(rows.filter(kind="round.initial").values_list("sequence", "actor_id", "data"))
    if len(openings) != 1 or len(originals) < 2 or not receipts_match(rows):
        raise Rejected("decision_pending", reason="Falta la apertura conjunta de originales acreditados.")
    own = next((sequence for sequence, author, _ in originals if author == actor), None)
    if own is None:
        raise PermissionDenied
    return dict(cut=graph.cut, opening=openings[0], own_sequence=own,
                proposals=[dict(sequence=sequence, proposal=data) for sequence, _, data in originals])


def require_critique(project, event_id, actor, *, target_version, cut, critique):
    """Validar una crítica bajo el bloqueo del proyecto, antes de guardarla en la ronda.

    Devuelve el autor acreditado y las secuencias comprobadas. No guarda la crítica,
    no resuelve la discrepancia y no sustituye la revisión humana. Quien llama
    comprueba qué movimientos ajenos hubo entre su corte y el vigente.
    """
    if type(critique) is not dict or critique.keys() != {"target", "action", "reason", "evidence"}:
        raise ValueError("La crítica no tiene los campos esperados")
    if type(critique["target"]) is not int or critique["action"] not in ("refutar", "corregir", "ampliar"):
        raise ValueError("La crítica necesita un original y una acción válida")
    text(critique["reason"], "Motivo")
    text(critique["evidence"], "Evidencia")
    context = critique_context(project.pk, event_id, actor, target_version=target_version)
    if type(cut) is not int or not context["opening"] <= cut <= context["cut"]:
        raise ValueError("El corte de la crítica no incluye la apertura vigente")
    target = critique["target"]
    if target == context["own_sequence"]:
        raise PermissionDenied
    if target not in {item["sequence"] for item in context["proposals"]}:
        raise ValueError("La crítica no señala un original de esta ronda")
    return dict(actor_id=actor, own_sequence=context["own_sequence"], target=target,
                opening=context["opening"], cut=context["cut"])


def receipt(project_id, event_id, actor, request_id, proposal, *, reservation_id=None):
    """Consulta interna tras acreditar al autor. El original nunca lleva metadatos privados."""
    if not FounderEvent.owns_identity(actor) or channel_restricted(project_id, event_id, actor):
        raise PermissionDenied
    rows = timeline(project_id, event_id=event_id).filter(actor_id=actor)
    original = rows.filter(kind="round.initial").first()
    if original is None:
        return None
    if not receipts_match(rows):
        raise Rejected("proposal_conflict")
    binding = rows.get(kind="planning.receipt")
    if (original.data != proposal or binding.data["request_id"] != request_id
            or reservation_id is not None and binding.data["reservation_id"] != reservation_id):
        raise Rejected("proposal_conflict")
    return dict(request_id=request_id, sequence=original.sequence)


def deposit(project, task, session, request, lease):
    """O07. El anfitrión mantiene el bloqueo del proyecto hasta guardar el vínculo."""
    actor, event = session.agent_id, task["event_id"]
    rid, uid = request["reservation_id"], request["request_id"]
    if ("planning_start" not in task or not FounderEvent.owns_identity(actor)
            or channel_restricted(project.pk, event, actor)):
        raise PermissionDenied
    if (lease["agent_id"] != actor or lease["session_id"] != session.session_id
            or lease["reservation_id"] != rid or lease["released"] or lease.get("founder") is not True
            or any(lease[key] != task[key] for key in ("task_id", "task_version", "event_id", "target_version", "role"))):
        raise PermissionDenied
    mercado._validate_task(project, task, lease["task_version"])
    previous = receipt(project.pk, event, actor, uid, request["proposal"], reservation_id=rid)
    if previous:
        return previous
    if timeline(project.pk, event_id=event).filter(kind="round.reveal").exists():
        raise ValueError("La ronda ya no admite originales")
    original = _store_proposal(project, event, actor_id=actor, proposal=request["proposal"])
    ack = dict(request_id=uid, sequence=original.sequence)
    append(project, event, kind="planning.receipt", actor_id=actor, reason="Acuse privado de propuesta",
           data=dict(ack, reservation_id=rid))
    return ack
