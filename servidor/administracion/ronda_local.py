"""Acciones JSON del panel de control para una ronda local de La Horda."""

import re
from uuid import uuid4

from django.core.exceptions import ObjectDoesNotExist
from django.http import JsonResponse
from django.urls import reverse

from servidor.agentes import catalogo, consumo, ejecucion, fundadores, mercado, planificacion
from servidor.agentes.contrato import Rejected
from servidor.agentes.transportes import _parse
from servidor.investigacion import motor, rondas
from servidor.investigacion.acciones import append, editing, text, timeline
from servidor.investigacion.ayuda import planner_context
from servidor.investigacion.estructura import decide, open_leaves, proposed_children, _criteria
from servidor.investigacion.grafo import reopen, snapshot
from servidor.investigacion.history import history, record_version
from servidor.telemetria.muestra import eligibility
from .estado import require_active
from .observatorio import observe, operational_status
from .proyectos import require_administrator


def _fields(data, required, optional=()):
    if type(data) is not dict or not set(required) <= data.keys() <= set(required) | set(optional):
        raise ValueError("Campos de la operación no válidos")


def _children(decision):
    return [dict(question_id=c["question_id"], event_id=c["event_id"]) for c in decision.data["children"]]


def _debate(graph, event):
    """El corte de lectura también identifica la intervención que se va a preparar."""
    node = planificacion._current(graph, event)
    debate = rondas.public_round(graph.project_id, event, until=graph.cut, with_milestones=True)
    if not debate:
        raise Rejected("no_assignment")
    link = reverse("project", args=[graph.project_id], query=dict(vista="red", pregunta=node["question_id"]))
    # Usar la misma apertura que el portal. No incluir titulares, reservas ni acuses privados.
    proposals = [dict(sequence=p["sequence"], proposal=p["proposal"]) for p in debate["proposals"]]
    fields = ("sequence", "target", "target_field", "action", "reason", "evidence", "scope")
    comments = [{k: c[k] for k in fields if k in c} for c in debate["comments"]]
    decision = debate.get("decision")
    if decision:
        saved = timeline(graph.project_id, event_id=event, until=graph.cut).get(
            sequence=decision["sequence"], kind="tree.decision")
        decision = {k: decision[k] for k in ("sequence", "kind", "selected", "scope", "reason", "dissent",
                                             "closure_criteria")}
        decision.update(alternatives=saved.data["alternatives"], discussion=saved.data["discussion"])
        if saved.data["children"]:
            decision["children"] = _children(saved)
        for field in ("assessment", "assessment_reasons", "missing_conditions", "missing_criteria"):
            if saved.data.get(field) is not None:
                decision[field] = saved.data[field]
        if saved.data.get("proposed_children"):
            # Los códigos provisionales no reservan preguntas ni se admiten en el reenvío.
            decision["proposed_children"] = [
                {k: v for k, v in child.items() if k != "question_id"}
                for child in saved.data["proposed_children"]]
        decision["url"] = f'{link}&corte={saved.sequence}#decision-{saved.sequence}'
    return dict(event_id=event, cut=graph.cut, url=link, proposals=proposals, comments=comments,
                decision=decision)


def _status(project, user, *, event_id=None):
    graph = snapshot(project.pk)
    rows = timeline(project.pk, until=graph.cut)
    context = planner_context(graph)
    waits = {branch["event_id"]: branch["reason"]
             for result in rows.filter(kind="planning.action", data__result__pending__isnull=False)
             .values_list("data__result", flat=True)
             for branch in result["pending"]}
    rounds = []
    for node in graph.nodes.values():
        event = node["event_id"]
        history = rows.filter(event_id=event)
        start = planificacion._visible_start(history, graph)
        if not start:
            continue
        permit = rondas.planning_permit(history, start.sequence)
        offer = history.filter(kind="market.publish", data__planning_start=start.sequence).first()
        blocked = planificacion._block(graph, node, history, permit.data if permit else None, None, context=context)
        phase = node["decision"] or ("debate" if history.filter(kind="round.reveal").exists() else "proposals")
        item = dict(question_id=node["question_id"], event_id=event, version=node["version"],
                    phase=phase, count=history.filter(kind="round.initial").count(),
                    criteria=start.data["criteria"], text=node["text"], inputs=context["branches"][node["question_id"]])
        if phase == "proposals":
            item["status"] = blocked or ("open" if offer else "awaiting_publication")
            if not permit and blocked == "authorization_required" and event in waits:
                item["status"] = waits[event]
            if offer and not blocked:
                item["task_id"] = offer.data["task_id"]
                item["task_version"] = offer.data["task_version"]
        rounds.append(item)
    result = dict(project_id=project.pk, cut=graph.cut, state=context["state"], pending_action=context["pending_action"],
                  estimates_required=mercado.estimates_required(graph, user=user, context=context),
                  rounds=rounds, operational=operational_status(graph, user=user),
                  study=eligibility(project.pk, user=user, until=graph.cut),
                  coverage=consumo.coverage(project.pk), fund=fundadores.summary(user=user))
    if event_id is not None:
        result["debate"] = _debate(graph, event_id)
    return result


def _connect(data, user):
    _fields(data, {"identities", "daily_tokens", "period_start", "period_end"})
    identities = data["identities"]
    if (type(identities) is not dict or any(type(v) is not str or not re.fullmatch("[0-9a-f]{64}", v)
                                           for v in identities.values())):
        raise ValueError("Se requieren las huellas de los cinco perfiles")
    rates = {model: dict(version="manual", input=0, cache=0, output=0) for model in catalogo.profiles().values()}
    created = fundadores.connect(user=user, **data, rates=rates, included_micros=0, included_only=True,
                                 reason="Fondo local para depósitos manuales sin inferencia")
    return dict(connected=created)


def _decision(project, event, actor, data):
    _fields(data, {"selected", "reason", "dissent", "scope"},
            {"children", "closure_criteria", "assessment", "assessment_reasons"})
    if "children" in data:
        data = dict(data, children=proposed_children(project.pk, event, data["selected"], data["children"]))
    elif (data.get("assessment") is not None and not data.get("assessment_reasons")
          and _criteria(data.get("closure_criteria"))):
        raise ValueError("Justifica las tres condiciones de atomicidad")
    return decide(project.pk, event, actor_id=actor, **data)


def _revise_leaf(graph, node, start, user, actor, fields):
    """Crear y publicar la formulación bajo el mismo bloqueo que su acuse."""
    _fields(fields, {"text", "reason"})
    question = node["question_id"]
    wording = text(fields["text"], "Pregunta").strip()
    reason = text(fields["reason"], "Motivo").strip()
    if (question == graph.root or question not in open_leaves(graph)
            or wording == node["text"].strip()):
        raise ValueError("Se requiere otra formulación de una hoja abierta")
    version = node["version"] + 1
    if history(graph.project_id, question).filter(version=version).exists():
        raise Rejected("task_version_changed")
    revised = record_version(
        project_id=graph.project_id, question_id=question, event_id=uuid4().hex,
        version=version, text=wording, author_id=actor, reason=reason,
        origin=f"Reformulación de {node['event_id']}", rule_id=start.rule_id, rule_version=start.rule_version)
    return reopen(graph.project_id, user=user, previous_event=node["event_id"],
                  event_id=revised.pk, reason=reason)


def _advance(project, user, actor, action, data):
    _fields(data, {"event_id", "request_id", "input", "cut"})
    event = text(data["event_id"], "Versión", 128)
    uid = text(data["request_id"], "Referencia", 128)
    fields = data["input"]
    with editing(project.pk) as locked:
        rows = timeline(project.pk, event_id=event)
        if action == "decide":
            grant = rows.filter(kind="execution.start").first()
            if grant:
                return motor.apply_step(project.pk, event, user=user, request_id=uid, cut=data["cut"],
                                        target_version=grant.data["target_version"], decision=fields)
        fingerprint, previous = motor.prior_action(rows, actor, action, data)
        if previous:
            return previous.data["result"]
        require_active(project.pk)
        graph = snapshot(project.pk)
        if type(data["cut"]) is not int or graph.cut != data["cut"]:
            raise Rejected("cut_changed")
        node = planificacion._current(graph, event)
        start = planificacion._visible_start(rows, graph)
        if not start or not rondas.planning_permit(rows, start.sequence):
            raise Rejected("authorization_required")
        if not planificacion.receipts_match(rows):
            raise Rejected("unbound_proposal")
        if action == "reveal":
            _fields(fields, {"reason"})
            result = rondas.reveal(project.pk, event, actor_id=actor, **fields)
        elif action == "discuss":
            _fields(fields, {"target", "action", "comment", "evidence"},
                    {"scope", "language", "source_id", "target_field"})
            result = rondas.discuss(project.pk, event, actor_id=actor, **fields)
        elif action == "revise_leaf":
            result = _revise_leaf(graph, node, start, user, actor, fields)
        else:
            result = _decision(project, event, actor, fields)
        ack = dict(sequence=result.sequence, kind=result.kind)
        if result.kind == "tree.decision":
            ack.update(decision=result.data["decision"], children=_children(result))
        elif result.kind == "tree.revision":
            ack.update(question_id=node["question_id"], event_id=result.data["event_id"],
                       version=result.data["version"])
        append(locked, event, kind="planning.action", actor_id=actor, reason="Acuse de la intervención local",
               data=dict(request_id=uid, digest=fingerprint, result=ack))
        return ack


def _execute(project, user, body):
    actor = require_administrator(user)
    _fields(body, {"action", "data"})
    action, data = body["action"], body["data"]
    if action == "observe":
        _fields(data, set(), {"cut"})
        if "cut" in data and type(data["cut"]) is not int:
            raise ValueError("Corte inválido")
        return observe(project.pk, **data)
    if action == "status":
        _fields(data, set(), {"event_id"})
        if "event_id" in data:
            text(data["event_id"], "Versión", 128)
        return _status(project, user, **data)
    if action == "connect_founders":
        return _connect(data, user)
    if action == "execution_status":
        _fields(data, {"event_id"})
        return ejecucion.status(project.pk, user=user, **data)
    if action == "start":
        _fields(data, {"event_id", "target_version", "estimated_minutes", "estimated_tokens", "margin"},
                {"allow_children"})
        text(data["target_version"], "Versión", 128)
        return ejecucion.start(project.pk, user=user, **data)
    if action == "enable":
        _fields(data, {"event_id", "estimated_minutes", "estimated_tokens", "margin"})
        return planificacion.enable(project.pk, user=user, **data)
    if action in ("reveal", "discuss", "decide", "revise_leaf"):
        return _advance(project, user, actor, action, data)
    if action == "publish_leaves":
        _fields(data, {"cut", "work"})
        if type(data["work"]) is not dict:
            raise ValueError
        work = {}
        for event, estimate in data["work"].items():
            _fields(estimate, {"skill", "estimated_minutes", "estimated_tokens"}, {"priority"})
            work[event] = mercado.LeafWork(**estimate)
        offers = mercado.publish_trial_tasks(project.pk, user=user, cut=data["cut"], work=work,
                                             reuse_published=True)
        return dict(tasks={q: row.data["task_id"] for q, row in offers.items()})
    raise ValueError("Operación local desconocida")


def operate(request, project):
    """POST administrativo con la sesión y la protección CSRF del panel."""
    try:
        return JsonResponse(_execute(project, request.user, _parse(request.body.decode("utf-8"))))
    except Rejected as exc:
        return JsonResponse({"error": exc.error}, status=409)
    except (ValueError, ObjectDoesNotExist, RecursionError):
        return JsonResponse({"error": {"code": "invalid_input"}}, status=400)
