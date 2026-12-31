"""Deliberación inicial de ensayo. El servidor acredita las identidades de los agentes."""

from collections import defaultdict
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from itertools import batched
import re
from unicodedata import normalize

from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.utils.translation import gettext_noop

from servidor.administracion.estado import project_state, require_active
from servidor.agentes.publicaciones import DEBATE_RECORDS
from .acciones import append, editing, text, timeline
from .criterios import (TRIAL_AGENTS, diagnose_round, group_claims, stall_cause, trial_discussion,
                        trial_proposals, validate_proposal)
from .grafo import snapshot
from .objeciones import annotate_round, check_evidence_sources, check_scope, cite_evidence


def begin_round(project, event_id, *, actor_id, reason, criteria, background="", visible_from=None, activation=None):
    """Invocar dentro de la activación, de una división o de una reapertura autorizada."""
    require_active(project.pk)
    text(criteria, "Faltan los criterios")
    if type(background) is not str or "\0" in background:
        raise ValueError("Antecedentes inválidos")
    rows = timeline(project.pk, event_id=event_id)
    if rows.filter(kind="round.start").exists():
        raise ValueError("La versión ya tiene una ronda inicial")
    data = dict(criteria=criteria, background=background, visible_from=visible_from,
                review_hours=project.settings_snapshot["trial"]["no_progress_review_hours"])
    if activation is not None:
        data["activation"] = activation
    return append(project, event_id, actor_id=actor_id, kind="round.start", reason=reason, data=data)


def planning_permit(rows, start_sequence):
    """El historial de la versión debe autorizar expresamente este inicio."""
    if type(start_sequence) is not int or start_sequence < 1:
        return None
    permit = rows.filter(kind="planning.enable").first()
    if (permit and permit.sequence > start_sequence and type(permit.data.get("start")) is int
            and permit.data["start"] == start_sequence):
        return permit
    return None


def planning_batch(*, after=None, limit):
    """Paginar permisos, incluso si un proyecto reúne muchas rondas."""
    from .models import ResearchEvent

    if type(limit) is not int or limit < 1:
        raise ValueError("Indica un número positivo de rondas")
    rows = ResearchEvent.objects.filter(kind="planning.enable")
    if after is not None:
        rows = rows.filter(pk__gt=after)
    batch = list(rows.order_by("pk").values_list("pk", "project_id", "event_id")[:limit + 1])
    projects = defaultdict(set)
    for _, project, event in batch[:limit]:
        projects[project].add(event)
    return projects, batch[limit - 1][0] if len(batch) > limit else None


def _records(project_id, event_id, until=None, *, with_milestones=False):
    kinds = Q(kind__startswith="round.")
    if with_milestones:
        kinds |= Q(kind__in=DEBATE_RECORDS)
    return list(timeline(project_id, event_id=event_id, until=until).filter(kinds))


def _phase(rows):
    if not rows or rows[0].kind != "round.start":
        raise ValueError("No existe una ronda para la pregunta indicada")
    initial = [r for r in rows if r.kind == "round.initial"]
    opening = next((r for r in rows if r.kind == "round.reveal"), None)
    return initial, opening


def _formulation_status(entries):
    """Una reconsideración inicia un plazo nuevo sin cerrar la ronda."""
    if entries.filter(kind__in=("tree.merge", "tree.revision")).exists():
        return True, None
    decision = entries.filter(kind="tree.decision").last()
    return decision is not None and decision.data["decision"] != "reconsider", decision


def _decided(project_id, event_id):
    finished, _ = _formulation_status(timeline(project_id, event_id=event_id))
    return finished


def _confirmed(history):
    return history.filter(kind="trial.result").values_list("data__state", flat=True).last() == "confirmed"


def propose(project_id, event_id, *, actor_id, proposal):
    """Entrada ordinaria. Las rondas habilitadas exigen el depósito acreditado de O07."""
    with editing(project_id) as project:
        if timeline(project.pk, event_id=event_id).filter(kind="planning.enable").exists():
            raise PermissionDenied("Esta ronda requiere una reserva del kit")
        return _store_proposal(project, event_id, actor_id=actor_id, proposal=proposal)


def _store_proposal(project, event_id, *, actor_id, proposal):
    """El llamante aporta el autor y mantiene el bloqueo hasta confirmar el original."""
    text(actor_id, "Identidad del autor", 128)
    if actor_id == "sistema" or actor_id.strip() != actor_id:
        raise PermissionDenied("Identidad de autor no permitida")
    text(event_id, "Evento de la pregunta", 128)
    content = validate_proposal(proposal)
    rows = _records(project.pk, event_id)
    initial, opening = _phase(rows)
    for row in initial:
        if row.actor_id == actor_id:
            if content != row.data:
                raise ValueError("La propuesta inicial se conserva. Amplíala al abrir el debate.")
            return row
    if opening:
        raise ValueError("El debate ya está abierto")
    if _decided(project.pk, event_id):
        raise ValueError("La formulación de esta versión ya terminó")
    require_active(project.pk)
    _require_current(project, event_id, rows[0])
    return append(project, event_id, actor_id=actor_id, kind="round.initial",
                  reason="Propuesta independiente de objetivos", data=content)


def _require_current(project, event_id, start):
    """Comprobar la versión y su publicación bajo el bloqueo del proyecto."""
    graph = snapshot(project.pk)
    node = graph.nodes.get(start.event.question_id)
    if (start.event.project_id != project.pk or (start.data.get("visible_from") or 0) > graph.cut or not node
            or node["event_id"] != event_id or node["version"] != start.event.version):
        raise ValueError("Falta la ronda vigente de la pregunta")


@contextmanager
def _simulation_project(project_id):
    with editing(project_id) as project:
        trial = project.settings_snapshot.get("trial")
        if not isinstance(trial, dict) or trial.get("simulated_agents") is not True:
            raise PermissionDenied("El proyecto no admite agentes simulados")
        require_active(project.pk)
        yield project


@contextmanager
def simulation_round(project_id, event_id, version, *, recover_split=False):
    """Comprobar versión e insumos bajo el mismo bloqueo que el paso simulado."""
    from .ayuda import availability

    if type(version) is not int or version < 1:
        raise ValueError("Indica la versión de la pregunta")
    with _simulation_project(project_id) as project:
        graph = snapshot(project.pk)
        history = timeline(project.pk, event_id=event_id)
        if history.filter(kind="planning.enable").exists():
            raise PermissionDenied("La ronda está habilitada para originales del kit")
        start = history.select_related("event").filter(kind="round.start", event__project_id=project.pk,
                                                       event__version=version).first()
        if start is None or (start.data.get("visible_from") or 0) > graph.cut:
            raise ValueError("Falta una ronda publicada para esta versión")
        node = graph.nodes.get(start.event.question_id)
        if not node or node["event_id"] != event_id or node["version"] != version:
            raise ValueError("La versión de la pregunta no está vigente en el proyecto")
        recovering = recover_split and node["decision"] == "split"
        if (node["decision"] is not None and not recovering) or _confirmed(history):
            raise ValueError("La pregunta ya tiene una decisión o una respuesta confirmada")
        # Como en el recorrido por lotes, solo importa la disponibilidad de esta
        # pregunta. Recuperar una división ya publicada no inicia trabajo nuevo.
        if not recovering and not availability(project.pk, graph=graph)[node["question_id"]]["ready"]:
            raise PermissionDenied("La tarea sigue esperando un requisito de la pregunta")
        yield project, node, start


def simulate_proposals(project_id, event_id, *, version):
    """Depositar explícitamente dos originales de ensayo en la misma ronda sin revelarlos."""
    with simulation_round(project_id, event_id, version) as (project, node, start):
        # Definir los dos originales antes del primer depósito. Si alguno
        # entra en conflicto, la transacción del proyecto revierte el lote.
        drafts = trial_proposals(node, criteria=start.data["criteria"], background=start.data["background"])
        return tuple(propose(project.pk, event_id, actor_id=actor, proposal=content).sequence
                     for actor, content in drafts)


def simulate_reveal(project_id, event_id, *, version):
    """Revelar todos los depósitos en su orden original cuando consten ambos agentes."""
    with simulation_round(project_id, event_id, version) as (project, _, _):
        return _reveal(project, event_id, actor_id="sistema", required=TRIAL_AGENTS,
                       reason="Se recibieron las dos propuestas independientes del ensayo.")


def reveal(project_id, event_id, *, actor_id, reason):
    """Decisión interna de la ronda de ensayo. La apertura no resuelve la pregunta."""
    with editing(project_id) as project:
        return _reveal(project, event_id, actor_id=actor_id, reason=reason)


def _reveal(project, event_id, *, actor_id, reason, required=()):
    rows = _records(project.pk, event_id)
    initial, opening = _phase(rows)
    actors = {row.actor_id for row in initial}
    if not actors.issuperset(required):
        raise ValueError("Faltan propuestas de los agentes simulados")
    if opening:
        return opening
    if _decided(project.pk, event_id):
        raise ValueError("La formulación de esta versión ya terminó")
    require_active(project.pk)
    _require_current(project, event_id, rows[0])
    if len(actors) < 2:
        raise ValueError("Faltan propuestas independientes")
    return append(project, event_id, actor_id=actor_id, kind="round.reveal", reason=reason,
                  data={"sequences": [row.sequence for row in initial]})


def discuss(project_id, event_id, *, actor_id, target, action, comment, evidence, source_id=None,
            scope=None, language=None, target_field=None):
    from servidor.administracion.moderacion import channel_restricted

    check_scope(scope, objection=action == "refutar")
    if language not in (None, "es", "en"):
        raise ValueError("Idioma no reconocido")
    if action not in ("refutar", "corregir", "ampliar") or type(target) is not int:
        raise ValueError("Acción o destino no válidos")
    with editing(project_id) as project:
        require_active(project.pk)
        if channel_restricted(project.pk, event_id, actor_id):
            raise PermissionDenied("Hay una medida vigente para publicar en este debate")
        if _decided(project.pk, event_id):
            raise ValueError("El debate de formulación ya terminó")
        rows = _records(project.pk, event_id)
        _, opening = _phase(rows)
        _require_current(project, event_id, rows[0])
        if not opening or target not in opening.data["sequences"]:
            raise ValueError("La propuesta aún no forma parte del debate")
        data = dict(target=target, action=action, evidence=text(evidence, "Falta el fundamento del cambio"))
        if target_field is not None:
            original = next(r for r in rows if r.sequence == target and r.kind == "round.initial")
            if type(target_field) is not str or target_field not in dict(_proposal_fields(original.data)):
                raise ValueError("El dato citado no pertenece a la propuesta")
            data["target_field"] = target_field
        if source_id is not None:
            cite_evidence(data, [source_id])
            check_evidence_sources(project.pk, event_id, data)
        if scope is not None:
            data["scope"] = scope
        if language is not None:
            data["language"] = language
        return append(project, event_id, actor_id=actor_id, kind="round.comment", reason=comment, data=data)


def _trial_pair(node, start, proposals):
    drafts = trial_proposals(node, criteria=start.data["criteria"], background=start.data["background"])
    visible = {entry["actor"]: entry for entry in proposals}
    if any(actor not in visible or visible[actor]["proposal"] != content for actor, content in drafts):
        return None
    return [visible[actor] for actor, _ in drafts]


def trial_originals(node, start, *, until=None, with_milestones=False):
    """Cotejar ambos originales bajo el bloqueo de la ronda simulada."""
    debate = public_round(start.project_id, start.event_id, until=until, with_milestones=with_milestones)
    pair = _trial_pair(node, start, debate["proposals"])
    if not pair:
        raise ValueError("Deben estar publicadas las dos propuestas de ensayo de esta versión")
    return pair, debate["comments"]


@contextmanager
def trial_debate(project_id, event_id, version, *, with_milestones=False):
    """Los pasos ordinarios del debate requieren una pregunta sin decidir."""
    with simulation_round(project_id, event_id, version) as (project, node, start):
        proposals, comments = trial_originals(node, start, with_milestones=with_milestones)
        yield project, node, proposals, comments


def simulate_discussion(project_id, event_id, *, version):
    """Debatir solo los originales revelados del ensayo. La decisión es otro paso."""
    with trial_debate(project_id, event_id, version) as (project, _, proposals, comments):
        return _trial_turns(project.pk, event_id, proposals, comments)


def _trial_turns(project_id, event_id, proposals, comments):
    return tuple(_trial_comment(project_id, event_id, comments, language="es", **turn)
                 for turn in trial_discussion(*proposals))


def _trial_comment(project_id, event_id, comments, *, actor_id, comment, **data):
    # Solo el guion recupera un turno idéntico. El debate ordinario admite repeticiones.
    for item in comments:
        if item == dict(sequence=item["sequence"], actor=actor_id, reason=comment, **data):
            return item["sequence"]
    return discuss(project_id, event_id, actor_id=actor_id, comment=comment, **data).sequence


def _walk_debates(graph, max_depth):
    """Solo hojas disponibles con debate abierto y sin decisión, al mismo corte."""
    from .ayuda import availability

    levels, _ = graph.walk(limit=max(1, len(graph.nodes)), max_depth=max_depth)
    rows = timeline(graph.project_id, until=graph.cut).filter(event__project_id=graph.project_id)
    opened = set(rows.filter(kind="round.reveal").values_list("event_id", flat=True))
    ready = availability(graph.project_id, graph=graph)
    eligible = {graph.nodes[q]["event_id"]: (level, q) for level, q in levels
                if graph.nodes[q]["event_id"] in opened and graph.nodes[q]["decision"] is None
                and not graph.children[q] and ready[q]["ready"]}
    # Acotar los originales en memoria sin alterar el orden por niveles.
    kinds = ("round.start", "round.initial", "round.reveal", "round.comment", "trial.result")
    for batch in batched(eligible, 64):
        rounds = defaultdict(list)
        results = {}
        for row in rows.filter(event_id__in=batch, kind__in=kinds).select_related("event"):
            if row.kind == "trial.result":
                results[row.event_id] = row.data["state"]
            else:
                rounds[row.event_id].append(row)
        for event in batch:
            if results.get(event) == "confirmed":
                continue
            published = round_publications(rounds[event], graph.cut)
            if not published:
                continue
            level, key = eligible[event]
            start = rounds[event][0]
            node = graph.nodes[key]
            if start.event.question_id != key or start.event.version != node["version"]:
                raise ValueError("La ronda no corresponde a la versión vigente")
            _, _, proposals, comments = published
            pair = _trial_pair(node, start, proposals)
            if pair:
                yield level, key, event, pair, comments


def simulate_walk(project_id, *, limit, max_depth):
    """Completar hasta limit debates con turnos pendientes. No abrir ni dividir ramas."""
    if type(limit) is not int or limit < 1:
        raise ValueError("Indica un número positivo de debates")
    with _simulation_project(project_id) as project:
        graph = snapshot(project.pk)
        advanced = []
        for level, key, event, pair, comments in _walk_debates(graph, max_depth):
            turns = _trial_turns(project.pk, event, pair, comments)
            added = tuple(seq for seq in turns if seq > graph.cut)
            if added:
                advanced.append((level, key, added))
                if len(advanced) == limit:
                    break
        return advanced


class RoundConfigurationError(ValueError):
    """El plazo guardado no permite revisar esta ronda."""


def _review_hours(start):
    data = start.data if isinstance(start.data, dict) else {}
    hours = data.get("review_hours")
    if hours is None:
        raise RoundConfigurationError("Plazo de revisión sin configurar")
    # El contrato de diagnose_round exige horas enteras estrictamente positivas.
    if type(hours) is not int or hours <= 0:
        raise RoundConfigurationError("Plazo de revisión inválido")
    return hours


def _review_deadline(start):
    try:
        return start.occurred_at + timedelta(hours=_review_hours(start))
    except OverflowError as exc:
        raise RoundConfigurationError("Plazo fuera del intervalo de fechas") from exc


def review_progress(project_id, event_id, *, now=None, local_only=False):
    """Registrar una vez cada diagnóstico debido sin repetirlo por mensajes o renovaciones."""
    with editing(project_id) as project:
        if project_state(project.pk) != "active":
            return None
        history = timeline(project.pk, event_id=event_id)
        finished, decision = _formulation_status(history)
        if finished or _confirmed(history):
            return None
        rows = _records(project.pk, event_id)
        initial, opening = _phase(rows)
        if local_only and not planning_permit(history, rows[0].sequence):
            return None
        last = decision or opening or (initial[-1] if initial else rows[0])
        if now is not None and now < last.occurred_at:
            # Llegó un avance mientras el trabajador recorría las rondas.
            return None
        check = diagnose_round(last_progress_at=last.occurred_at,
                               now=datetime.now(UTC) if now is None else now,
                               proposal_count=len(initial), review_hours=_review_hours(rows[0]))
        if not check:
            return None
        for row in rows:
            if row.kind == "round.review" and row.data["reference"] == last.sequence:
                return row
        # El corte comprobado al depositar abarca todo el proyecto. No tomar
        # el bloqueo del fondo desde editing ni usar el reloj del diagnóstico
        # para medir el envío: `now` puede ser un corte de revisión simulado.
        from kit.adaptadores.nan_fundadores import PLAZO_SEGUNDOS
        from servidor.agentes.models import FounderAttempt
        # El pase privado dura 30 s; después, como máximo un plazo de red.
        desde = datetime.now(UTC) - timedelta(seconds=30 + PLAZO_SEGUNDOS)
        if FounderAttempt.objects.filter(project_id=project.pk, state="enviando",
                                         reconciled_at__isnull=True, created_at__gte=desde).exists():
            return None
        missing = decision is not None and bool(decision.data.get("missing_criteria"))
        if missing:
            check.update(reason=gettext_noop("Criterio pendiente"),
                         next_action=gettext_noop("Revisar la propuesta de referencia antes de decidir."))
        check["cause"] = stall_cause(proposal_count=len(initial), opened=opening is not None,
                                     reconsidered=decision is not None, missing_criteria=missing)
        # El diagnóstico es público incluso cuando los originales siguen reservados.
        check["last_event"] = dict(sequence=last.sequence, kind=last.kind,
                                   occurred_at=last.occurred_at.astimezone(UTC).isoformat())
        return append(project, event_id, actor_id="sistema", kind="round.review",
                      reason=check["reason"], data={**check, "reference": last.sequence})


def trial_corrections(project_id, event_id, debate, until, *, rows=None):
    """Aceptaciones explícitas del ensayo, sin editar originales ni inferir un dictamen."""
    authors = {p["sequence"]: p["actor"] for p in debate["proposals"]}
    suggestions = {c["sequence"]: c for c in debate["comments"] if c["action"] == "corregir"}
    accepted = {}
    if suggestions:
        if rows is None:
            rows = timeline(project_id, event_id=event_id, until=until).filter(kind="trial.correction")
        for row in rows:
            if (row.kind != "trial.correction" or row.project_id != project_id or row.event_id != event_id
                    or until is not None and row.sequence > until):
                continue
            number = row.data.get("comment")
            if type(number) is not int or number not in suggestions or number >= row.sequence:
                continue
            # Solo la autoría de la propuesta puede aceptar esa sugerencia.
            if row.actor_id == authors.get(suggestions[number]["target"]):
                language = row.data.get("language")
                accepted.setdefault(number, dict(sequence=row.sequence, reason=row.reason,
                                                 language=language if language in ("es", "en") else None))
    return accepted


def round_publications(rows, until):
    """Misma regla de apertura al leer una ronda o el conjunto del proyecto."""
    if until is not None:
        rows = [r for r in rows if r.sequence <= until]
    if not rows or (until is not None and until < (rows[0].data.get("visible_from") or 0)):
        return None
    initial, opening = _phase(rows)
    visible = []
    comments = []
    if opening:
        revealed = set(opening.data["sequences"])
        visible = [dict(actor=r.actor_id, sequence=r.sequence, proposal=r.data) for r in initial
                   if r.sequence in revealed]
        fields = ("target", "target_field", "action", "evidence", "scope", "language")
        comments = [dict(sequence=r.sequence, actor=r.actor_id, reason=r.reason,
                         **{key: r.data[key] for key in fields if key in r.data}) for r in rows
                    if r.kind == "round.comment" and r.sequence > opening.sequence
                    and type(r.data.get("target")) is int and r.data["target"] in revealed]
    return initial, opening, visible, comments


def _formulation(decision, selected):
    """T013 adopta objetivos y supuestos. Las fuentes y ramas no se copian automáticamente."""
    data = decision.data
    adopted = []
    if data["decision"] in ("atomic", "split"):
        for key, label in (("general_objective", gettext_noop("Objetivo general")),
                           ("specific_objectives", gettext_noop("Objetivos específicos")),
                           ("assumptions", gettext_noop("Supuestos"))):
            values = data.get(key)
            if values and values == selected.get(key):
                adopted.append((label, [values] if key == "general_objective" else values))
    record = dict(sequence=decision.sequence, kind=data["decision"], reason=decision.reason, adopted=adopted,
                  **{k: data[k] for k in ("selected", "scope", "dissent", "closure_criteria")})
    if "assessment_reasons" in data:
        record.update(assessment=data["assessment"], assessment_reasons=data["assessment_reasons"])
    return record


def public_round(project_id, event_id, *, until=None, with_milestones=False):
    """Proyección de lectura. Antes de abrir solo se comparte el avance agregado."""
    # La primera ronda hija puede existir antes de su decisión en la conexión
    # de escritura. Ni la lectura en vivo ni un corte futuro adelantan su alta.
    until = timeline(project_id, until=until).values_list("sequence", flat=True).last() or 0
    rows = _records(project_id, event_id, until, with_milestones=with_milestones)
    publications = round_publications(rows, until)
    if not publications:
        return None
    initial, opening, visible, comments = publications
    decision = timeline(project_id, event_id=event_id, until=until).filter(kind="tree.decision").last()
    last = decision or opening or (initial[-1] if initial else rows[0])
    reviews = [r for r in rows if r.kind == "round.review" and r.data["reference"] == last.sequence]
    phase = "Debate abierto" if opening else "Propuestas independientes"
    if decision and decision.data["decision"] != "reconsider":
        phase = "Decisión de estructura"
        reviews = []
    result = {
        "phase": phase,
        "criteria": rows[0].data["criteria"], "background": rows[0].data["background"],
        "count": len(initial), "proposals": visible, "comments": comments,
        "opening_reason": opening.reason if opening else "",
        "diagnosis": reviews[-1].data if reviews else None,
    }
    # La ficha puede mostrar los hitos de este mismo corte sin cambiar la
    # respuesta que recibe el revisor del recálculo ni publicar altas privadas.
    if with_milestones and opening:
        result["opening"] = dict(sequence=opening.sequence, date=opening.occurred_at)
        result["corrections"] = trial_corrections(project_id, event_id, result, until)
        annotate_round(result, rows, until)
        if decision and decision.sequence > opening.sequence and type(decision.data.get("selected")) is int:
            selected = next((p for p in visible if p["sequence"] == decision.data["selected"]), None)
            if selected:
                result["decision"] = _formulation(decision, selected["proposal"])
    return result


def _fields(content, extended):
    """Comparar los vínculos completos y mostrarlos en las dos vistas de la ronda."""
    fields = [
        (gettext_noop("Objetivo general"), [(content["general_objective"], "")]),
        (gettext_noop("Objetivos específicos"), [(v, "") for v in content["specific_objectives"]]),
        (gettext_noop("Subpreguntas"), [(b["text"], b["contribution"]) for b in content.get("branches", ())]),
        (gettext_noop("Supuestos"), [(v, "") for v in content["assumptions"]]),
        (gettext_noop("Fuentes"), [(v, "") for v in content["sources"]]),
    ]
    result = [dict(label=label, values=values, link_label=gettext_noop("Qué aportaría"))
              for label, values in fields]
    if extended:
        activities, criteria = [], []
        for item in content.get("activities", ()):
            objective = content["specific_objectives"][item["objective_index"]]
            activities.append((item["text"], objective))
            # Un intercambio de criterios dentro del mismo objetivo cambia los vínculos.
            criteria.append((item["criterion"], objective, item["text"]))
        label = gettext_noop("Objetivo específico")
        result.append(dict(label=gettext_noop("Actividades por objetivo"), values=activities, link_label=label))
        result.append(dict(label=gettext_noop("Criterios de las actividades"), values=criteria, link_label=label))
    return result


def _branch_key(text):
    """Sugerir coincidencias de redacción sin decidir la fusión."""
    # Conservar ñ, signos, unidades y separadores numéricos. Solo omitir
    # la coma de una pausa entre palabras y los signos de interrogación exteriores.
    value = normalize("NFC", text).strip().strip("¿?").lower()
    value = value.translate(str.maketrans("áéíóúü", "aeiouu"))
    value = re.sub(r"(?<=[^\W\d_]),(?=\s+[^\W\d_])", "", value)
    return " ".join(value.split())


def _equivalent_branches(left, right):
    """Conservar ambos argumentos y el orden de las dos propuestas públicas."""
    by_key = defaultdict(list)
    for branch in dict.fromkeys(right):
        if key := _branch_key(branch[0]):
            by_key[key].append(branch)
    return [dict(left=branch, right=other) for branch in dict.fromkeys(left)
            for other in by_key.get(_branch_key(branch[0]), ()) if branch != other]


def _proposal_fields(content):
    """Referencias estables dentro del original, incluso para textos idénticos."""
    yield "general_objective", content["general_objective"]
    for key in ("specific_objectives", "assumptions", "sources"):
        for i, value in enumerate(content[key]):
            yield f"{key}[{i}]", value
    for key, detail in (("branches", "contribution"), ("activities", "criterion")):
        for i, item in enumerate(content.get(key, ())):
            for field in ("text", detail):
                yield f"{key}[{i}].{field}", item[field]


def _claim_entries(debate, cards):
    for entry in debate["proposals"]:
        for field, value in _proposal_fields(entry["proposal"]):
            yield dict(sequence=entry["sequence"], actor=entry.get("actor"), field=field, text=value)
    for item in debate["comments"]:
        if (type(item.get("target")) is int and str(item["target"]) in cards
                and isinstance(item.get("evidence"), str)):
            yield dict(sequence=item["sequence"], actor=item.get("actor"), field="evidence",
                       text=item["evidence"], target=item["target"], target_field=item.get("target_field"),
                       action=item["action"])


def _pair_contrasts(contrasts, left, right):
    """Solo los dos originales elegidos determinan el resumen visible del par."""
    for group in contrasts["groups"]:
        members = [m for m in group["members"] if m["sequence"] in (left, right)]
        if len({m["sequence"] for m in members}) != 2:
            continue
        equal = len({m["claim"]["canonical"] for m in members}) == 1
        title = gettext_noop("Resultado equivalente") if equal else gettext_noop("Discrepancia en deliberación")
        yield title, [f'{m["sequence"]} · {m["text"]}' for m in members]


def compare_proposals(debate, requested=()):
    """Comparar solo lo publicado. Las referencias de la URL nunca consultan el historial."""
    if not debate or len(debate["proposals"]) < 2:
        return None
    cards = {}
    extended = any("activities" in entry["proposal"] for entry in debate["proposals"])
    for entry in debate["proposals"]:
        cards[str(entry["sequence"])] = dict(entry, fields=_fields(entry["proposal"], extended))
    valid = len(requested) == 2 and requested[0] != requested[1] and all(k in cards for k in requested)
    keys = requested if valid else list(cards)[:2]
    left, right = (cards[k] for k in keys)
    common, partial, different, missing = [], [], [], []
    # Vista campo por campo. Cada fila reutiliza los mismos campos de las tarjetas.
    rows = []
    for a, b in zip(left["fields"], right["fields"], strict=True):
        row = dict(label=a["label"], sides=((left, a), (right, b)))
        branches = a["label"] == gettext_noop("Subpreguntas")
        if branches:
            row["equivalent"] = _equivalent_branches(a["values"], b["values"])
        rows.append(row)
        if not a["values"] or not b["values"]:
            missing.append(a["label"])
            row["status"] = "missing"
            continue
        # Ni el orden ni las repeticiones aportan nuevos puntos en común.
        first, second = set(a["values"]), set(b["values"])
        a["shared"] = b["shared"] = first & second
        # La misma pregunta puede buscar aportes distintos. Marcar la
        # diferencia junto a cada original sin contarla como coincidencia.
        a["other_questions"] = {text for text, contribution in second if contribution} if branches else set()
        b["other_questions"] = {text for text, contribution in first if contribution} if branches else set()
        if first == second:
            common.append(a["label"])
            row["status"] = "common"
        elif a["shared"]:
            partial.append(a["label"])
            row["status"] = "partial"
        else:
            different.append(a["label"])
            row["status"] = "different"
    comments, other_comments = [], []
    for item in debate["comments"]:
        # Solo el selector de la URL usa texto. El destino del comentario
        # debe ser una secuencia entera, igual que en discuss y en la cronología.
        if type(item["target"]) is not int:
            continue
        key = str(item["target"])
        if key in cards:
            cards[key].setdefault("conversation", item["sequence"])
            group = comments if key in keys else other_comments
            group.append(dict(item, original=cards[key],
                              acceptance=debate.get("corrections", {}).get(item["sequence"])))
    contrasts = group_claims(_claim_entries(debate, cards))
    summary = (
        (gettext_noop("Coincidencias completas"), common),
        (gettext_noop("Coincidencias parciales"), partial),
        (gettext_noop("Textos distintos"), different),
        (gettext_noop("Faltan datos para comparar"), missing),
        *_pair_contrasts(contrasts, left["sequence"], right["sequence"]),
    )
    # La ronda no registra apoyos. Clasificar cada cita por la acción y la
    # aceptación explícita de ese comentario en el corte, nunca por su texto.
    evidence = {k: dict(card=cards[k], against=[], accepted=[], changes=[]) for k in keys}
    for item in comments:
        if not item.get("evidence"):
            continue
        group = evidence[str(item["target"])]
        if item["action"] == "refutar":
            group["against"].append(item)
        elif item["action"] == "corregir" and item["acceptance"]:
            group["accepted"].append(item)
        elif item["action"] in ("ampliar", "corregir"):
            group["changes"].append(item)
    return dict(pair=(left, right), others=[c for k, c in cards.items() if k not in keys],
                invalid=bool(requested) and not valid, summary=summary, rows=rows,
                comments=comments, other_comments=other_comments, evidence=list(evidence.values()),
                has_objection=any(c["action"] == "refutar" for c in comments), contrasts=contrasts)


def review_due_rounds(*, now=None, local_limit=None, after=None, report=None):
    """Revisar plazos del ensayo o un lote de habilitaciones del supervisor local."""
    from .models import ResearchEvent

    current = datetime.now(UTC) if now is None else now
    starts = ResearchEvent.objects.filter(kind="round.start")
    following = None
    if local_limit is not None:
        # El cursor recorre permisos, incluso después de publicar la oferta.
        # El inicio y el permiso se cotejan bajo el bloqueo de cada proyecto.
        projects, following = planning_batch(after=after, limit=local_limit)
        scope = Q(pk__in=[])
        for project, events in projects.items():
            scope |= Q(project_id=project, event_id__in=events)
        starts = starts.filter(scope)
    for row in starts:
        key = (row.project_id, row.event_id)
        try:
            if current >= _review_deadline(row):
                review_progress(row.project_id, row.event_id, now=current, local_only=local_limit is not None)
        except RoundConfigurationError as exc:
            if report is None:
                raise
            report(key, str(exc))
            continue
        if report is not None:
            report(key, None)
    return following
