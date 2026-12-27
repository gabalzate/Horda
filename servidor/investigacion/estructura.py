"""Decisiones sobre la formulación de preguntas. La respuesta se evalúa por separado."""

import re
from itertools import count
from uuid import uuid4

from servidor.administracion.estado import require_active
from servidor.telemetria.models import QuestionEvent
from .acciones import append, editing, text, timeline
from .criterios import trial_division, validate_atomicity
from .history import record_version
from .grafo import snapshot
from .objeciones import OPEN_STATES
from .rondas import begin_round, public_round, simulation_round, trial_originals

_CHILD = {"question_id", "text", "contribution", "scope", "general_objective",
          "specific_objectives", "assumptions", "closure_criteria"}
_DECIDED = "Esta versión ya tiene una decisión de estructura"
_CONDITIONS = {"bounded": "delimitación de la pregunta",
               "independent_check": "verificación independiente",
               "little_gain": "valor de subdividir"}


def open_leaves(graph):
    """Hojas de ensayo con decisión atómica y trabajo abierto en este corte.

    Una pregunta recién creada también carece de hijas. El acuerdo exige
    un criterio de cierre y las tres condiciones de atomicidad.
    """
    results = timeline(graph.project_id, until=graph.cut).filter(kind="trial.result")
    latest = {event: data.get("state") for event, data in results.values_list("event_id", "data")}
    return {key: node for key, node in graph.nodes.items()
            if node["decision"] == "atomic" and not graph.children[key]
            and latest.get(node["event_id"], "working") in
            ("pending", "working", "debating", "review", "provisional", "disputed")}


def _items(values, field, *, required=True):
    if type(values) is not list or (required and not values):
        raise ValueError(field)
    return [text(value, field) for value in values]


def _criteria(values):
    """Una omisión permite reconsiderar. Una lista mal formada sigue siendo un error."""
    if values is None or (type(values) is list and all(type(v) is str and not v.strip() for v in values)):
        return []
    return _items(values, "Criterios de cierre")


def _conditions(assessment, reasons):
    """Validar también una evaluación parcial sin registrar votos ni motivos supuestos."""
    if type(assessment) is not dict or not assessment or not assessment.keys() < _CONDITIONS.keys():
        checks, grounds = validate_atomicity(assessment, reasons)
        return checks, grounds, []

    missing = [key for key in _CONDITIONS if key not in assessment]
    # Completar solo para el validador común. Cada valor aportado sigue
    # exigiendo su justificación cuando se envían motivos.
    complete = dict.fromkeys(missing, False) | assessment
    explanations = reasons
    if type(reasons) is dict:
        explanations = {key: _CONDITIONS[key] for key in missing} | reasons
    validate_atomicity(complete, explanations)
    return assessment.copy(), reasons.copy() if reasons is not None else None, missing


def _child(spec):
    if type(spec) is not dict or (spec.keys() | {"closure_criteria"}) != _CHILD:
        raise ValueError("Falta la definición de una subpregunta")
    spec = spec.copy()
    for key in _CHILD - {"specific_objectives", "closure_criteria", "assumptions"}:
        text(spec[key], key)
    if not re.fullmatch(r"P[1-9][0-9]{0,126}", spec["question_id"]):
        raise ValueError("Identificador de pregunta inválido")
    spec["specific_objectives"] = _items(spec["specific_objectives"], "Objetivos específicos")
    spec["closure_criteria"] = _criteria(spec.get("closure_criteria"))
    spec["assumptions"] = _items(spec["assumptions"], "Supuestos", required=False)
    return spec


def _available_ids(project_id):
    # Incluir versiones retiradas y preguntas fusionadas. El llamante mantiene
    # el bloqueo del proyecto hasta publicar todas las rondas de la división.
    used = set(QuestionEvent.objects.filter(project_id=project_id).values_list("question_id", flat=True))
    return (f"P{n}" for n in count(2) if f"P{n}" not in used)


def proposed_children(project_id, event_id, selected, specs):
    """Resolver ramas del original revelado o admitir una redacción nueva del panel."""
    if type(specs) is not list or any(type(spec) is not dict or "question_id" in spec for spec in specs):
        raise ValueError("El servidor asigna los identificadores de las hijas")
    branches = []
    if any("branch_index" in spec for spec in specs):
        debate = public_round(project_id, event_id)
        if not debate or type(selected) is not int:
            raise ValueError("Falta el original de la ronda")
        branches = next((p["proposal"].get("branches", []) for p in debate["proposals"]
                         if p["sequence"] == selected), [])
    available = _available_ids(project_id)
    children = []
    taken = set()
    for spec in specs:
        child = spec.copy()
        if "branch_index" in child:
            index = child.pop("branch_index")
            if (type(index) is not int or not 0 <= index < len(branches) or index in taken
                    or "text" in child or "contribution" in child):
                raise ValueError("Revisa la rama de la propuesta elegida")
            taken.add(index)
            child.update(text=branches[index]["text"], contribution=branches[index]["contribution"])
        children.append(dict(child, question_id=next(available)))
    return children


def simulate_split(project_id, event_id, *, version, selected):
    """Dividir con una objeción abierta o recuperar el mismo acuerdo de ensayo."""
    if type(selected) is not int:
        raise ValueError("Propuesta inválida")
    actor = "Equipo de ensayo (simulado)"
    with simulation_round(project_id, event_id, version, recover_split=True) as (project, node, start):
        prior = None
        cut = None
        if node["decision"] == "split":
            prior = timeline(project.pk, event_id=event_id).filter(kind="tree.decision").last()
            if (prior is None or prior.data["decision"] != "split"
                    or prior.actor_id != actor or prior.data["selected"] != selected):
                raise ValueError(_DECIDED)
            # La decisión cambió los objetivos y el debate pudo continuar.
            cut = prior.sequence - 1
            node = snapshot(project.pk, until=cut).nodes[node["question_id"]]
        pair, comments = trial_originals(node, start, until=cut, with_milestones=True)
        choice = next((entry for entry in pair if entry["sequence"] == selected), None)
        if not choice:
            raise ValueError("Elige una de las dos propuestas de ensayo de esta versión")
        dissent = [f'{c["actor"]} (comentario {c["sequence"]}) · {c["reason"]}' for c in comments
                   if c["target"] == selected and c["action"] == "refutar"
                   and c["objection_status"]["state"] in OPEN_STATES]
        if not dissent:
            raise ValueError("Falta una objeción abierta a la división elegida")
        scope = node["scope"] or f"Datos de ensayo de {node['question_id']} v{version}."
        division = trial_division(choice, scope)
        if prior:
            # decide coteja el acuerdo entero, incluidos el orden y el disenso del corte.
            if len(prior.data["children"]) != len(division["children"]):
                raise ValueError(_DECIDED)
            available = (child["question_id"] for child in prior.data["children"])
        else:
            available = _available_ids(project.pk)
        for child in division["children"]:
            child["question_id"] = next(available)
        return decide(project.pk, event_id, actor_id=actor, selected=selected, dissent=dissent, **division)


def _same_request(prior, data):
    # Cada hija almacenada añade solo dos campos del servidor. El orden,
    # la propuesta, los objetivos y el disenso también identifican el envío.
    derived = {"general_objective", "specific_objectives", "assumptions", "alternatives", "discussion"}
    request = {k: v for k, v in prior.data.items() if k not in derived}
    request["children"] = [{k: v for k, v in spec.items() if k not in ("event_id", "version")}
                           for spec in prior.data["children"]]
    return request == data


def _share_children(graph, specs):
    """Solo reutilizar una definición íntegra y unívoca en el proyecto vigente."""
    fields = _CHILD - {"question_id"}
    unique = []
    for spec in specs:
        matches = [node for node in graph.nodes.values()
                   if all(node.get(k) == spec[k] for k in fields)]
        if len(matches) > 1:
            raise ValueError("Hay varias ramas compatibles. Revisa la división.")
        if any(all(previous[k] == spec[k] for k in fields) for previous in unique):
            continue
        if matches:
            node = matches[0]
            spec.update(question_id=node["question_id"], event_id=node["event_id"],
                        version=node["version"], reused=True)
        unique.append(spec)
    if len(unique) < 2:
        raise ValueError("La división necesita dos subpreguntas distintas.")
    return unique


def decide(project_id, event_id, *, actor_id, selected, scope, closure_criteria=None,
           reason, dissent, children=None, assessment=None, assessment_reasons=None, reuse_equal=False):
    """Integrar el acuerdo emitido por la deliberación interna de ensayo."""
    if type(selected) is not int:
        raise ValueError("Propuesta inválida")
    text(reason, "Motivo de la decisión")
    criteria = _criteria(closure_criteria)
    specs = []
    unevaluated = []
    if children is not None:
        if assessment is not None or assessment_reasons is not None or type(children) is not list or len(children) < 2:
            raise ValueError("Una división requiere al menos dos hijas y conserva una síntesis")
        specs = [_child(item) for item in children]
    elif criteria or assessment is not None or assessment_reasons is not None:
        assessment, assessment_reasons, unevaluated = _conditions(assessment, assessment_reasons)

    missing = [] if criteria else ["esta pregunta"]
    missing.extend(f"la hija propuesta {c['question_id']}" for c in specs if not c["closure_criteria"])
    notes = []
    if missing:
        notes.append(f"Falta el criterio de cierre para {', '.join(missing)}.")
    if unevaluated:
        labels = " y ".join(_CONDITIONS[name] for name in unevaluated)
        notes.append(f"Falta evaluar la atomicidad ({labels}).")
    if notes:
        kind = "reconsider"
        reason = " ".join([*notes, reason])
    elif specs:
        kind = "split"
    else:
        kind = "atomic" if all(assessment.values()) else "reconsider"
    data = {
        "decision": kind, "selected": selected,
        "scope": text(scope, "Alcance"), "assessment": assessment,
        "closure_criteria": criteria,
        "dissent": _items(dissent, "Disensos", required=False),
        "children": specs if kind == "split" else [],
    }
    if missing:
        data["missing_criteria"] = True
        if specs:
            data["proposed_children"] = specs
    if unevaluated:
        data["missing_conditions"] = unevaluated
    if assessment_reasons is not None:
        data["assessment_reasons"] = assessment_reasons
    with editing(project_id) as project:
        require_active(project.pk)
        graph = snapshot(project.pk)
        key = next((qid for qid, node in graph.nodes.items() if node["event_id"] == event_id), None)
        if key is None:
            raise ValueError("La pregunta no está vigente en el árbol")
        if data["decision"] == "atomic" and graph.children[key]:
            raise ValueError("Una pregunta con hijas no puede declararse atómica")
        history = timeline(project.pk, event_id=event_id)
        opening = history.filter(kind="round.reveal").first()
        if opening is None or selected not in opening.data["sequences"]:
            raise ValueError("Selecciona una propuesta del debate de esta versión")
        prior = history.filter(kind="tree.decision").last()
        if prior and prior.reason == reason and prior.actor_id == actor_id and _same_request(prior, data):
            return prior
        if prior and prior.data["decision"] != "reconsider":
            raise ValueError(_DECIDED)
        if specs:
            ids = {spec["question_id"] for spec in specs}
            existing = QuestionEvent.objects.filter(project_id=project.pk, question_id__in=ids)
            if len(ids) != len(specs) or existing.exists():
                raise ValueError("La pregunta ya existe. Enlázala en lugar de duplicarla.")
        choice = history.get(kind="round.initial", sequence=selected)
        data["general_objective"] = choice.data["general_objective"]
        data["specific_objectives"] = choice.data["specific_objectives"]
        data["assumptions"] = choice.data["assumptions"]
        data["alternatives"] = [n for n in opening.data["sequences"] if n != selected]
        data["discussion"] = list(history.filter(kind="round.comment").values_list("sequence", flat=True))
        if reuse_equal and kind == "split":
            data["children"] = _share_children(graph, specs)
        new_count = sum(not spec.get("reused") for spec in data["children"])
        visible_from = timeline(project.pk).last().sequence + new_count + 1
        for spec in data["children"]:
            if spec.get("reused"):
                continue
            child = record_version(
                project_id=project.pk, question_id=spec["question_id"], event_id=uuid4().hex,
                version=1, text=spec["text"], author_id=actor_id,
                origin=f"Debate {opening.sequence} de {event_id}", rule_id=opening.rule_id,
                rule_version=opening.rule_version, reason=spec["contribution"],
            )
            spec.update(event_id=child.pk, version=child.version)
            begin_round(project, child.pk, actor_id="sistema", reason="Nueva subpregunta",
                        criteria=" · ".join(spec["closure_criteria"]), background=spec["contribution"],
                        visible_from=visible_from)
        if new_count < len(data["children"]):
            graph.apply("tree.decision", key, data)
            graph._validate()
        # Es el punto de publicación del conjunto. Ningún corte muestra una división parcial.
        decision = append(project, event_id, kind="tree.decision", actor_id=actor_id, reason=reason, data=data)
        if decision.sequence != visible_from:
            raise RuntimeError("Cambió la secuencia de publicación de la división")
        return decision
