"""T017. Pausa, reanudación y observación del control de encargos de La Horda."""

from datetime import UTC, datetime
from hashlib import sha256
import json

from django.core.exceptions import PermissionDenied
from django.db.models import Q

from servidor.investigacion.acciones import append, editing, text, timeline
from servidor.investigacion.queue import pending_tasks
from .models import Project


_CHANGES = ("project.pause", "project.resume")
# Hecho terminal explícito en la raíz. Un dictamen o la publicación de
# una edición no finalizan por sí mismos el proyecto.
_FINISH = "project.finish"
# Las mismas referencias de avance que usa la ronda de T012.
_PROGRESS = ("round.start", "round.initial", "round.reveal", "tree.decision")


class StalePreview(ValueError):
    """Los efectos que confirmó la persona ya no coinciden con la previsión actual."""


def _administrator(user):
    # proyectos inicia las rondas, que a su vez consultan este control.
    from .proyectos import require_administrator
    return require_administrator(user)


def pause_state(project_id, *, until=None):
    """La secuencia distingue el estado inicial de una reanudación posterior."""
    records = timeline(project_id, until=until).filter(kind__in=_CHANGES)
    kind, sequence = records.values_list("kind", "sequence").last() or (None, 0)
    return kind == "project.pause", sequence


def is_paused(project_id, *, until=None):
    return pause_state(project_id, until=until)[0]


def _state_at(records, project_id):
    current = records.filter(Q(kind__in=_CHANGES) | Q(kind=_FINISH, event__project__pk=project_id))
    kind, sequence = current.values_list("kind", "sequence").last() or (None, 0)
    if kind == _FINISH:
        return "finished", sequence
    return ("paused" if kind == "project.pause" else "active"), sequence


def project_state(project_id, *, until=None):
    return _state_at(timeline(project_id, until=until), project_id)[0]


def require_active(project_id):
    """Comprobar dentro de la transacción del proyecto al asignar trabajo."""
    state = project_state(project_id)
    if state == "finished":
        raise PermissionDenied("El proyecto ha finalizado. No se admiten nuevos encargos.")
    if state == "paused":
        raise PermissionDenied("El proyecto está en pausa. No se admiten nuevos encargos.")


def _workload(graph, live):
    # T003 solo conserva la reserva actual. Un corte histórico no permite reconstruirla.
    if not live:
        return dict(live_queue=False, task_ids=None, reserved_task_ids=None, worker_ids=None,
                    market=None, reserved_reviews=None), ([], [], [])
    from servidor.agentes.mercado import occupancy
    from servidor.investigacion.asignacion_aportes import occupied_reviews

    rows, reserved = pending_tasks(graph, datetime.now(UTC))
    market, places = occupancy(graph.project_id, until=graph.cut, graph=graph)
    reviews = occupied_reviews(graph)
    return {
        "live_queue": True,
        "task_ids": [str(r.pk) for r in rows],
        "reserved_task_ids": [str(r.pk) for r in reserved],
        "worker_ids": sorted({r.worker_id for r in reserved}),
        "market": market,
        "reserved_reviews": len(reviews),
    }, ([str(r.lease_id) for r in rows], places, reviews)


def _preview(project_id, actor, action, until):
    from servidor.investigacion.grafo import snapshot as tree_snapshot

    records = timeline(project_id, until=until)
    sequence = records.values_list("sequence", flat=True).last() or 0
    # Fijar todas las consultas al mismo corte, aunque llegue una propuesta mientras se lee.
    records = timeline(project_id, until=sequence)
    state, previous = _state_at(records, project_id)
    if state == "finished":
        if action is not None:
            raise StalePreview("El proyecto ha finalizado.")
        return dict(project_id=project_id, sequence=sequence, before=state, action=None,
                    finished_at=previous)
    paused = state == "paused"
    if action is None:
        action = "resume" if paused else "pause"
    if action != ("resume" if paused else "pause"):
        raise StalePreview("La acción no corresponde al estado actual del proyecto")
    progress = records.filter(kind__in=_PROGRESS).values_list("sequence", flat=True).last()
    graph = tree_snapshot(project_id, until=sequence)
    questions = [{k: node[k] for k in ("event_id", "question_id", "version")}
                 for node in graph.nodes.values()]
    workload, leases = _workload(graph, until is None)
    snapshot = {
        "project_id": project_id, "sequence": sequence, "action": action,
        "before": state,
        "after": "active" if paused else "paused",
        "last_progress": progress,
        "reverses": previous if paused else None,
        "expected": {**workload, "questions": questions, "new_assignments_allowed": paused},
    }
    # Vincular la confirmación al proyecto, al administrador y a las reservas sin exponer sus claves.
    data = json.dumps([snapshot, actor, *leases], sort_keys=True, separators=(",", ":"))
    return {**snapshot, "fingerprint": sha256(data.encode()).hexdigest()}


def preview(project_id, *, user, action=None, until=None):
    """Vista administrativa de solo lectura. Los cortes anteriores son consultivos."""
    actor = _administrator(user)
    project = Project.objects.only("project_id").get(pk=project_id)
    return _preview(project.pk, actor, action, until)


def apply_change(project_id, *, user, action, reason, expected_sequence, expected_fingerprint):
    """Revalidar bajo el bloqueo del proyecto y guardar la decisión y su comprobación juntas."""
    from servidor.investigacion.grafo import snapshot as tree_snapshot

    actor = _administrator(user)
    text(reason, "Hace falta el motivo de la intervención")
    if action not in ("pause", "resume"):
        raise ValueError("Selecciona una intervención")
    with editing(project_id) as project:
        snapshot = _preview(project.pk, actor, action, None)
        if (type(expected_sequence) is not int or expected_sequence != snapshot["sequence"]
                or type(expected_fingerprint) is not str
                or expected_fingerprint != snapshot["fingerprint"]):
            raise StalePreview("El proyecto o la cola han cambiado. Revisa los efectos previstos.")
        change = append(project, project.root_id, kind=f"project.{action}", actor_id=actor,
                        reason=reason, data=snapshot)
        try:
            require_active(project.pk)
        except PermissionDenied:
            allowed = False
        else:
            allowed = True
        if allowed != snapshot["expected"]["new_assignments_allowed"]:
            raise RuntimeError("El control de encargos no refleja la intervención")
        # El reloj sigue corriendo bajo el bloqueo. Una plaza puede vencer
        # entre la confirmación y la lectura posterior. Conservar ambos recuentos.
        workload, _ = _workload(tree_snapshot(project.pk, until=change.sequence), live=True)
        progress = timeline(project.pk, until=change.sequence).filter(kind__in=_PROGRESS)
        observed = {"new_assignments_allowed": allowed,
                    "reserved_reviews": workload["reserved_reviews"],
                    "reserved_tasks": len(workload["reserved_task_ids"]),
                    "market": workload["market"],
                    "last_progress": progress.values_list("sequence", flat=True).last()}
        append(project, project.root_id, kind="project.effects", actor_id="sistema",
               reason="Comprobación del permiso para asignar trabajo en el proyecto",
               data={"reference": change.sequence, "observed": observed})
        return change


def _size(items):
    return None if items is None else len(items)


def _reservations(workload):
    """Misma escala para la previsión y la comprobación, incluso en registros antiguos."""
    workload = workload or {}
    market = workload.get("market") or {}
    return dict(reserved_tasks=workload.get("reserved_tasks", _size(workload.get("reserved_task_ids"))),
                reserved_reviews=workload.get("reserved_reviews"),
                participants=market.get("participants"), founders=market.get("founders"))


def preview_summary(plan):
    """Datos para explicar diferencias. No se envían los titulares ni las claves de las reservas."""
    expected = plan["expected"]
    groups = dict(tasks=expected["task_ids"], workers=expected["worker_ids"],
                  reserved_tasks=expected["reserved_task_ids"])
    return dict(sequence=plan["sequence"], action=plan["action"], fingerprint=plan["fingerprint"],
                reverses=plan["reverses"], last_progress=plan["last_progress"],
                counts=dict(_reservations(expected), tasks=_size(groups["tasks"]), workers=_size(groups["workers"])),
                groups={k: sha256(json.dumps(v).encode()).hexdigest() for k, v in groups.items()},
                questions={q["question_id"]: q["version"] for q in expected["questions"]})


def _counts_between(before, after, *, changes_only=True):
    return [dict(field=field, before=value, after=after[field]) for field, value in before.items()
            if not changes_only or value != after[field]]


def compare_previews(seen, plan):
    """El reloj y la cola interna pueden cambiar sin avanzar el historial del proyecto."""
    current = preview_summary(plan)
    records = timeline(plan["project_id"], until=plan["sequence"]).filter(sequence__gt=seen["sequence"])
    same_size = [key for key, value in current["groups"].items()
                 if current["counts"][key] is not None and seen["counts"][key] == current["counts"][key]
                 and seen["groups"][key] != value]
    questions = [(q, seen["questions"].get(q), current["questions"].get(q))
                 for q in sorted(seen["questions"].keys() | current["questions"].keys())
                 if seen["questions"].get(q) != current["questions"].get(q)]
    return dict(counts=_counts_between(seen["counts"], current["counts"]), replaced=same_size,
                progress=(seen["last_progress"], current["last_progress"]), questions=questions,
                events=list(records.values_list("sequence", "kind")))


def _duration(started, ended):
    elapsed = (ended - started).total_seconds()
    if elapsed < 0:
        return None
    if elapsed < 1:
        return "< 1 s"
    hours, remainder = divmod(int(elapsed), 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def _link_pause(paused, resumed):
    pause, resume = paused["change"], resumed["change"]
    paused["resumed_by"] = resume.sequence
    # Comparar el inicio observado con el final previsto. Los cambios
    # durante cada intervención ya tienen su propio par antes/después.
    start = _reservations(paused["observed"])
    end = _reservations(resume.data["expected"])
    complete = None not in (*start.values(), *end.values())
    resumed["reverses"] = dict(
        sequence=pause.sequence, duration=_duration(pause.occurred_at, resume.occurred_at),
        tasks=_size(pause.data["expected"].get("task_ids")),
        last_progress=(resumed["observed"] or {}).get("last_progress"),
        reservations=_counts_between(start, end) if complete else None,
    )


def intervention_history(project_id, *, user, until=None):
    """Relacionar por secuencia. Un corte anterior a la comprobación conserva observed=None."""
    _administrator(user)
    records = list(timeline(project_id, until=until).filter(kind__in=(*_CHANGES, "project.effects")))
    checks = {r.data["reference"]: r for r in records if r.kind == "project.effects"}
    result, pauses = [], {}
    for change in records:
        if change.kind not in _CHANGES:
            continue
        check = checks.get(change.sequence)
        observed = check.data["observed"] if check else None
        after = _reservations(observed)
        before = _reservations(change.data["expected"])
        entry = dict(change=change, check=check, observed=observed, reverses=None, resumed_by=None,
                     counts=_counts_between(before, after, changes_only=False) if any(
                         value is not None for value in after.values()) else None)
        if change.kind == "project.pause":
            pauses[change.sequence] = entry
        elif paused := pauses.pop(change.data.get("reverses"), None):
            _link_pause(paused, entry)
        result.append(entry)
    return result
