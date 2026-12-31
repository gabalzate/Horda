"""T027 de La Horda. Convocatorias y reservas, separadas de la cola interna de T003."""

from collections import Counter
from contextlib import nullcontext
from dataclasses import dataclass
from hashlib import sha256
import json
from time import time
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q

from servidor.administracion.estado import project_state, require_active
from servidor.investigacion.acciones import append, append_batch, editing, text, timeline
from servidor.investigacion.ayuda import availability, market_context
from servidor.investigacion.estructura import open_leaves
from servidor.investigacion.grafo import snapshot, walk_cuts
from servidor.investigacion.rondas import planning_batch, planning_permit
from .contrato import Rejected, _progress_content, _text


@dataclass(frozen=True)
class Session:
    """El anfitrión acredita sesión, competencias, alcance y saldo antes de cada operación."""

    agent_id: str
    session_id: str
    skills: frozenset[str]
    minutes: int
    tokens: int
    delegated: bool = False
    questions: frozenset[str] | None = None

    def __post_init__(self):
        for value in (self.agent_id, self.session_id):
            text(value, "Identidad de sesión", 128)
        groups = (self.skills,) if self.questions is None else (self.skills, self.questions)
        for group in groups:
            if type(group) is not frozenset:
                raise ValueError("El alcance debe ser un conjunto inmutable")
            for value in group:
                text(value, "Alcance de sesión", 128)
        if (type(self.delegated) is not bool
                or any(type(n) is not int or n < 0 for n in (self.minutes, self.tokens))):
            raise ValueError("Oferta inválida")

    def offers(self, question_id, skill):
        """Alcance y competencia de la oferta. No implica acceso al material."""
        return (skill in self.skills and (self.questions is None or question_id in self.questions)
                and self.minutes > 0)

    def allows(self, task, *, renewal=False):
        # El cálculo ya iniciado consume parte de su estimación. El anfitrión
        # garantiza el saldo de cada paso. Aquí solo se coteja el esfuerzo inicial.
        return (self.offers(task["question_id"], task["skill"])
                and (self.tokens > 0 or not task["estimated_tokens"])
                and (renewal or (task["estimated_minutes"] <= self.minutes
                                 and task["estimated_tokens"] <= self.tokens)))


@dataclass(frozen=True)
class LeafWork:
    """Estimación del anfitrión para la versión concreta de una hoja."""
    skill: str
    estimated_minutes: int
    estimated_tokens: int
    priority: int = 1


def _matches_fields(data, fields):
    """Los campos de convocatoria son escalares. True no acredita una plaza."""
    return all(key in data and type(data[key]) is type(value) and data[key] == value
               for key, value in fields.items())


def _publish(project, previous, *, event_id, question, actor_id, task_id, role, target_version, skill,
             estimated_minutes, estimated_tokens, priority, reason, slots=1, previous_version=None,
             leaf_cut=None, visible_from=None, write=None, planning_start=None, leaf_batch_sha256=None, retry_permission=None):
    for value in (task_id, role, target_version, skill):
        text(value, "Datos de convocatoria", 128)
    if (any(type(n) is not int or n < 0 for n in (estimated_minutes, estimated_tokens, priority, slots))
            or not slots or not estimated_minutes):
        raise ValueError("Revisa las plazas, la prioridad y el esfuerzo estimado")
    if previous and previous.data["question_id"] != question:
        raise ValueError("La tarea ya pertenece a otra pregunta")
    if previous and ("leaf_cut" in previous.data) != (leaf_cut is not None):
        raise ValueError("La tarea ya pertenece a otra convocatoria")
    if previous and previous.data.get("planning_start") != planning_start:
        raise ValueError("No se puede sustituir una convocatoria de planificación")
    if previous and leaf_cut is not None and previous_version is None:
        if previous.event_id == event_id:
            # Otro barrido conserva la versión, el corte y la estimación original.
            previous_version = previous.data["previous_version"]
            leaf_cut = previous.data["leaf_cut"]
            visible_from = previous.data["visible_from"]
        else:
            previous_version = previous.data["task_version"]
    fields = dict(task_id=task_id, event_id=event_id, question_id=question, role=role,
                  target_version=target_version, skill=skill, priority=priority, reason=reason,
                  estimated_minutes=estimated_minutes, estimated_tokens=estimated_tokens,
                  slots=slots, previous_version=previous_version)
    if leaf_cut is not None:
        fields.update(leaf_cut=leaf_cut, visible_from=visible_from)
    if planning_start is not None:
        fields["planning_start"] = planning_start
        if retry_permission is not None:
            fields['retry_permission'] = retry_permission
        if not _planning_open(snapshot(project.pk), fields):
            raise ValueError("Se requiere la autorización de una ronda abierta y vigente")
    elif role == "round_proposal":
        raise ValueError("Solo se permite planificar desde una ronda autorizada")
    if previous and previous.actor_id == actor_id and _matches_fields(previous.data, fields):
        return previous
    current = previous.data["task_version"] if previous else None
    if previous_version != current:
        raise Rejected("task_version_changed", task_version=current, recheck_required=True)
    # El barrido de hojas ya comprobó el estado bajo el mismo bloqueo.
    if write is None:
        require_active(project.pk)
        write = append
    # Solo las altas llevan la huella del nuevo lote. Una oferta reutilizada
    # conserva el corte y la huella con los que se publicó originalmente.
    if leaf_batch_sha256 is not None:
        fields["leaf_batch_sha256"] = leaf_batch_sha256
    fields["task_version"] = f"t{int(current[1:]) + 1}" if current else "t1"
    return write(project, event_id, kind="market.publish", actor_id=actor_id,
                 reason=reason, data=fields)


def publish_task(project_id, event_id, *, actor_id, task_id, role, target_version, skill,
                 estimated_minutes, estimated_tokens, priority, reason, slots=1, previous_version=None):
    """Publicación interna. Un cambio explícito conserva la tarea y crea otra versión."""
    # Las claves de hoja pertenecen al canal de ensayo. Una tarea interna con esa
    # clave impediría publicar la hoja o se ocultaría a sí misma como comprobación.
    if type(task_id) is str and task_id.startswith("leaf-"):
        raise ValueError("El prefijo leaf- está reservado a las hojas de ensayo")
    with editing(project_id) as project:
        graph = snapshot(project.pk)
        question = next((q for q, v in graph.nodes.items() if v["event_id"] == event_id), None)
        if question is None:
            raise ValueError("La convocatoria necesita una versión vigente de esta pregunta")
        # Antes del primer lote también se puede convocar una comprobación
        # interna. Exigir la misma hoja que podría publicarse en ese corte.
        if role == "check" and graph.nodes[question]["decision"] == "atomic":
            leaves = _ready_leaves(graph, availability(project.pk, until=graph.cut, graph=graph))
            if question not in leaves or target_version != f"V{leaves[question]['version']}":
                raise Rejected("task_no_longer_open", next_op="explore")
        previous = timeline(project.pk).filter(kind="market.publish", data__task_id=task_id).last()
        return _publish(project, previous, event_id=event_id, question=question, actor_id=actor_id,
                        task_id=task_id, role=role, target_version=target_version, skill=skill,
                        estimated_minutes=estimated_minutes, estimated_tokens=estimated_tokens,
                        priority=priority, reason=reason, slots=slots, previous_version=previous_version)


def _inputs_ready(ready, question):
    """La falta de confirmación en este corte solo bloquea la rama afectada."""
    branch = ready.get(question) if isinstance(ready, dict) else None
    return isinstance(branch, dict) and branch.get("ready") is True


def _ready_leaves(graph, ready):
    """El acuerdo atómico de estructura requiere además criterios e insumos disponibles."""
    return {q: node for q, node in open_leaves(graph).items()
            if node["decision"] == "atomic" and _inputs_ready(ready, q)
            and type(node.get("closure_criteria")) is list and node["closure_criteria"]
            and all(type(value) is str and value.strip() for value in node["closure_criteria"])}


def _leaf_id(project_id, question):
    return "leaf-" + sha256(f"{project_id}:{question}".encode()).hexdigest()


def _leaf_batch_digest(leaves):
    """Identificar todas las versiones disponibles sin depender del orden del recorrido."""
    members = sorted((q, node["event_id"], node["version"]) for q, node in leaves.items())
    return sha256(json.dumps(members, separators=(",", ":")).encode()).hexdigest()


_REAL_LEAF_REASON = "Comprobar la pregunta atómica"
_LEAF_FIELDS = frozenset({"leaf_cut", "visible_from", "leaf_batch_sha256"})


def _leaf_terms(task, until):
    cut, visible = task.get("leaf_cut"), task.get("visible_from")
    return (type(cut) is int and type(visible) is int and 0 < cut < visible <= until
            and "planning_start" not in task and task.get("role") == "check"
            and type(task.get("slots")) is int and task["slots"] == 1)


def _reusable(row, actor, event, cut):
    return (row is not None and row.actor_id == actor and row.event_id == event
            and row.data.get("event_id") == event and _leaf_terms(row.data, cut))


def _validate_real_batch(graph, actor, cut, batch, *, previous=None):
    """Acreditar las altas y la cobertura de todas las hojas del corte de origen."""
    origin = snapshot(graph.project_id, until=cut)
    if origin.cut != cut:
        raise ValueError("Falta el corte de origen de la oferta")
    leaves = _ready_leaves(origin, availability(graph.project_id, until=cut, graph=origin))
    digest = _leaf_batch_digest(leaves)
    legacy = all("leaf_batch_sha256" not in row.data for row, _ in batch)
    visible = cut + len(batch)
    seen = set()
    for offset, (row, version) in enumerate(batch, 1):
        data = row.data
        question = data.get("question_id")
        node = leaves.get(question)
        if (not node or question in seen or row.sequence != cut + offset or row.actor_id != actor
                or row.event_id != node["event_id"] or not _leaf_publication(graph, data)):
            raise ValueError("La oferta no corresponde a la hoja de origen")
        seen.add(question)
        expected = dict(event_id=row.event_id, question_id=question, task_id=_leaf_id(graph.project_id, question),
                        target_version=f"V{node['version']}", role="check", slots=1, reason=_REAL_LEAF_REASON,
                        task_version=f"t{version}", previous_version=f"t{version - 1}" if version > 1 else None,
                        leaf_cut=cut, visible_from=visible)
        if not legacy:
            expected["leaf_batch_sha256"] = digest
        skill = data.get("skill")
        numeric = ("estimated_minutes", "estimated_tokens", "priority")
        if (data.keys() != (expected.keys() | {"skill", *numeric}) or not _matches_fields(data, expected)
                or type(skill) is not str or not skill.isprintable()
                or any(type(data[k]) is not int or data[k] < 0 for k in numeric) or not data["estimated_minutes"]):
            raise ValueError("La oferta guardada no corresponde al lote de origen")
        text(skill, "Datos de convocatoria", 128)

    # La huella identifica el conjunto esperado. Cada hoja sin alta debe
    # tener una oferta ya validada y visible antes de empezar este lote.
    for question in leaves.keys() - seen:
        node = leaves[question]
        prior = previous.get(_leaf_id(graph.project_id, question)) if previous else None
        if (not _reusable(prior, actor, node["event_id"], cut) or prior.sequence > cut
                or prior.data["question_id"] != question or prior.data["target_version"] != f"V{node['version']}"):
            raise ValueError("El lote no cubre todas las hojas disponibles en su corte")


def _leaf_history(graph, leaves, actor, rows, *, real):
    """Reconstruir las ofertas reales por corte antes de elegir las reutilizables."""
    previous, reusable, batches = {}, {}, {}
    versions = Counter()
    for row in rows:
        data = row.data
        uid = data.get("task_id")
        if type(uid) is not str or not uid:
            raise ValueError("Falta la identidad de la convocatoria")
        # En market.publish basta una marca de hoja para exigir el formato
        # completo, incluso si se perdió el corte y se sustituyó la clave.
        if real and (uid.startswith("leaf-") or not _LEAF_FIELDS.isdisjoint(data)):
            cut = data.get("leaf_cut")
            if (type(cut) is not int or not 0 < cut < row.sequence
                    or data.get("event_id") != row.event_id or type(data.get("question_id")) is not str
                    or uid != _leaf_id(graph.project_id, data["question_id"])):
                raise ValueError("La convocatoria guardada no identifica su hoja y corte")
            versions[uid] += 1
            batches.setdefault(cut, []).append((row, versions[uid]))
        else:
            previous[uid] = row

    # Comprobar también las claves que ya no aparecen en el árbol actual.
    # Ninguna fila del lote puede cubrir una omisión de un corte anterior.
    for cut, batch in sorted(batches.items()):
        _validate_real_batch(graph, actor, cut, batch, previous=previous)
        for row, _ in batch:
            previous[row.data["task_id"]] = row

    for question, node in leaves.items():
        row = previous.get(_leaf_id(graph.project_id, question))
        if not row or row.event_id != node["event_id"]:
            continue
        if not _reusable(row, actor, node["event_id"], graph.cut):
            if real:
                raise ValueError("La oferta no acredita una plaza visible del titular")
            continue
        if row.data.get("question_id") != question or row.data.get("target_version") != f"V{node['version']}":
            raise ValueError("La convocatoria no corresponde a la hoja vigente")
        reusable[row.event_id] = _leaf_work(row.data)
    return previous, reusable


def _leaf_work(data):
    return LeafWork(data["skill"], data["estimated_minutes"], data["estimated_tokens"], data["priority"])


def estimates_required(graph, *, user, context):
    """Versiones que necesitan estimación para publicar desde el panel en este corte."""
    from servidor.administracion.proyectos import require_administrator

    actor = require_administrator(user)
    if context["state"] != "active":
        return []
    leaves = _ready_leaves(graph, context["branches"])
    if not leaves:
        return []
    limits = context.get("real_limits")
    rows = timeline(graph.project_id, until=graph.cut).filter(kind="market.publish")
    if limits is None:
        # Una revisión parcial del panel aún no sustituye la estimación visible.
        rows = rows.filter(data__visible_from__lte=graph.cut)
    _, reusable = _leaf_history(graph, leaves, actor, rows, real=limits is not None)
    if limits is not None:
        for event, item in reusable.items():
            if event not in limits:
                raise PermissionDenied("La oferta queda fuera del alcance real vigente")
            _require_leaf_limits(item, limits[event])
    return [dict(question_id=q, event_id=node["event_id"], version=node["version"],
                 text=node["text"], closure_criteria=node["closure_criteria"])
            for q, node in leaves.items()
            if node["event_id"] not in reusable]


def trial_leaves(project_id, *, until, graph=None):
    """Vista previa interna. La ayuda privada también puede impedir una convocatoria."""
    if type(until) is not int or until < 0:
        raise ValueError("Corte inválido")
    if graph is None:
        graph = snapshot(project_id, until=until)
    elif graph.project_id != project_id or graph.cut != until:
        raise ValueError("La vista de hojas necesita el mismo proyecto y corte")
    if project_state(project_id, until=graph.cut) != "active":
        return {}
    return _ready_leaves(graph, availability(project_id, until=until, graph=graph))


def publish_trial_tasks(project_id, *, user, cut, work, reuse_published=False):
    """Una convocatoria por hoja disponible. Las estimaciones se vinculan por evento.

    Con reuse_published se pueden omitir las estimaciones del mismo administrador
    ya visibles en el corte para esa versión. Nunca se heredan al reformular.
    El mismo administrador puede revisar minutos y tokens de una hoja libre
    ya visible. La nueva versión exige volver a elegir antes de reservar.
    Reconstruir el corte autorizado bajo bloqueo. Solo las propias publicaciones
    pueden separar ese corte de su reintento tras perder la respuesta.
    """
    return _publish_leaves(project_id, user=user, cut=cut, work=work,
                           reuse_published=reuse_published, real=False)


def publish_real_tasks(project_id, *, user, cut, work, reuse_published=False):
    """Publicar en nombre del titular las hojas decididas en la ejecución autorizada."""
    return _publish_leaves(project_id, user=user, cut=cut, work=work,
                           reuse_published=reuse_published, real=True)


def _require_leaf_limits(item, limits):
    if (type(item.estimated_minutes) is not int or type(item.estimated_tokens) is not int
            or item.estimated_minutes > limits["estimated_minutes"]
            or item.estimated_tokens > limits["estimated_tokens"]):
        raise PermissionDenied("La estimación excede el permiso de la hoja")


def _require_real_leaves(project, graph, ready, leaves, user, work):
    """Acreditar el lote entero, también las hojas que ya tienen oferta."""
    from . import investigacion_real

    try:
        authorized = {
            branch.node["question_id"]: branch
            for branch in investigacion_real._recorrer(project, graph, ready, user)
            if isinstance(branch, investigacion_real._Rama) and branch.node["decision"] == "atomic"
        }
    except investigacion_real._AcuseAjeno:
        # Conservar el error de procedencia de la intervención para el ejecutor.
        raise
    except (PermissionError, Rejected, KeyError, TypeError, ValueError) as exc:
        raise PermissionDenied("No se pudo acreditar el alcance de la división") from exc
    for question, node in leaves.items():
        branch = authorized.get(question)
        if (not branch or branch.scope["event_id"] != node["event_id"]
                or branch.scope["target_version"] != f"V{node['version']}"):
            raise PermissionDenied("La hoja queda fuera del alcance real vigente")
        _require_leaf_limits(work[node["event_id"]], branch.scope["limits"])
    return min(authorized[question].deadline for question in leaves)


def _recover_leaf_batch(rows, cut, new_events):
    """Sustituir la escritura por el cotejo de las altas y revisiones del corte."""
    by_event = {row.event_id: row for row in rows}
    if (len(by_event) != len(rows) or len(rows) != len(new_events) or set(by_event) != set(new_events)
            or any(row.sequence != cut + offset for offset, row in enumerate(rows, 1))):
        raise ValueError("El lote de hojas cambió desde el corte solicitado")
    # Antes de F02 no se guardaba huella. Solo se admite ese formato si
    # todo el lote es antiguo. Una huella nula o un lote mixto no lo son.
    legacy = all("leaf_batch_sha256" not in row.data for row in rows)

    def recover(project, event_id, *, kind, actor_id, reason, data):
        row = by_event.get(event_id)
        if legacy:
            data = {key: value for key, value in data.items() if key != "leaf_batch_sha256"}
        # _publish reconstruyó versión, predecesora, estimación y visibilidad
        # desde el historial previo. No aceptar True como 1 en los asientos.
        if (row is None or row.kind != kind or row.actor_id != actor_id or row.data.keys() != data.keys()
                or not _matches_fields(row.data, data)):
            raise ValueError("La oferta guardada no corresponde al lote solicitado")
        return row

    return recover


def _publish_leaves(project_id, *, user, cut, work, reuse_published, real):
    from servidor.administracion.proyectos import require_administrator, require_owner

    actor = require_administrator(user)
    if type(cut) is not int or cut < 1 or type(work) is not dict or type(reuse_published) is not bool:
        raise ValueError("Indica el corte y las estimaciones de las hojas")
    # Mantener el orden fondo → proyecto del motor incluso al reintentar el lote.
    lock = editing
    if real:
        from .investigacion_real import _bloquear
        lock = _bloquear
    with lock(project_id) as project:
        if real:
            require_owner(user, project)
        else:
            trial = project.settings_snapshot.get("trial")
            if not isinstance(trial, dict) or trial.get("simulated_agents") is not True:
                raise PermissionDenied("El proyecto no admite agentes simulados")
        require_active(project.pk)
        records = timeline(project.pk)
        graph = snapshot(project.pk, until=cut)
        later = records.filter(sequence__gt=cut).values_list("kind", "data__leaf_cut")
        if graph.cut != cut or any(pair != ("market.publish", cut) for pair in later):
            raise ValueError("Ha cambiado el corte del proyecto. Revisa las hojas disponibles")
        # Solo han podido añadirse publicaciones al corte activo ya comprobado.
        ready = availability(project.pk, until=cut, graph=graph)
        leaves = _ready_leaves(graph, ready)
        # La clave de la tarea sigue a la pregunta. Su canal cambia con la versión.
        ids = {q: _leaf_id(project.pk, q) for q in leaves}
        # Eventos con alguna versión interna publicada como comprobación. Toda reserva
        # interna de comprobación procede de una de ellas, aunque la tarea cambie de rol.
        history, checked, additions = [], set(), []
        # Al recuperar una respuesta, reconstruir exactamente las ofertas
        # visibles antes del envío. Las altas posteriores son su evidencia.
        for row in records.filter(kind="market.publish"):
            if real and row.sequence > cut:
                additions.append(row)
                continue
            history.append(row)
            if _rival_check(row.data):
                checked.add(row.event_id)
        previous, reusable = _leaf_history(graph, leaves, actor, history, real=real)
        if reuse_published:
            work = reusable | work
        if (work.keys() != {node["event_id"] for node in leaves.values()}
                or any(type(item) is not LeafWork or type(item.skill) is not str or not item.skill.isprintable()
                       for item in work.values())):
            raise ValueError("Las estimaciones no corresponden a las hojas disponibles")
        deadline = _require_real_leaves(project, graph, ready, leaves, user, work) if real and leaves else None
        # Tras publicar, el corte original solo admite el reenvío del mismo lote.
        # Cambiar la competencia o la prioridad tampoco es una nueva estimación.
        revisions = {}
        if real or not later:
            for q, uid in ids.items():
                event = leaves[q]["event_id"]
                old, item = reusable.get(event), work[event]
                if old and old != item and (old.skill, old.priority) == (item.skill, item.priority):
                    revisions[uid] = previous[uid].data["task_version"]
        new_events = [leaves[q]["event_id"] for q, uid in ids.items()
                      if uid in revisions or uid not in previous or previous[uid].event_id != leaves[q]["event_id"]]
        digest = _leaf_batch_digest(leaves) if real else None
        # Solo se sustituyen las ofertas revisadas. Una reserva de otra hoja
        # reutilizada en el lote no debe impedir el cambio.
        affected = set(new_events)
        if revisions or checked & affected:
            _, leases, instant = _state(project.pk, now=None, until=cut)
            if any(row["event_id"] in affected for row in _retained_checks(graph, ready, leases, instant)):
                raise Rejected("slot_taken")
        # Como en la división, un corte intermedio nunca muestra medio lote.
        visible_from = cut + len(new_events)
        published = {}

        if real and (later or not new_events):
            batch = nullcontext(_recover_leaf_batch(additions, cut, new_events))
        else:
            batch = append_batch(project, new_events)
        with batch as add:
            for question, node in leaves.items():
                event = node["event_id"]
                item = work[event]
                uid = ids[question]
                published[question] = _publish(
                    project, previous.get(uid), event_id=event, question=question, actor_id=actor, task_id=uid,
                    role="check", target_version=f"V{node['version']}", skill=item.skill,
                    estimated_minutes=item.estimated_minutes, estimated_tokens=item.estimated_tokens,
                    priority=item.priority,
                    reason=_REAL_LEAF_REASON if real else "Comprobar la pregunta atómica de ensayo",
                    leaf_cut=cut, visible_from=visible_from, write=add, previous_version=revisions.get(uid),
                    leaf_batch_sha256=digest)
        if deadline is not None and int(time()) >= deadline:
            raise PermissionDenied("Venció un permiso durante la publicación del lote")
        return published


def reservation_inputs(project_id, bookings, *, until):
    """Reconstruir los insumos por reserva y señalar los sustituidos, en una sola pasada."""
    if not bookings:
        return {}, set()
    cuts = sorted(bookings)
    graphs = walk_cuts(project_id, [*cuts, until])
    bases = {}
    for cut in cuts:
        uid, question = bookings[cut]
        graph = next(graphs)
        if question in graph.nodes:
            bases[uid] = frozenset(graph.input_versions(question).items())
    current = next(graphs)
    stale = {uid for uid, question in bookings.values()
             if question not in current.nodes or bases.get(uid) != current.input_versions(question).items()}
    return bases, stale


def _state(project_id, now, *, until=None, recorded=False):
    tasks, reservations, acquired = {}, {}, {}
    latest = changed = 0
    changes = ("tree.requires", "tree.merge", "tree.revision")
    for row in timeline(project_id, until=until).filter(Q(kind__startswith="market.") | Q(kind__in=changes)):
        data = row.data
        if row.kind == "market.publish":
            if until is not None and data.get("visible_from", 0) > until:
                continue
            tasks[data["task_id"]] = data
        elif row.kind in ("market.reserve", "market.renew", "market.release"):
            latest = max(latest, data["at"])
            reservations[data["reservation_id"]] = data
            if row.kind == "market.reserve":
                acquired[row.sequence] = (data["reservation_id"], tasks[data["task_id"]]["question_id"])
        elif row.kind in changes:
            changed = row.sequence
    # Al reproducir una lista, no caducar plazas por el tiempo transcurrido
    # desde el ensayo. El último movimiento fija el reloj conocido del mercado.
    if recorded:
        if until is None or now is not None:
            raise ValueError("La lectura histórica requiere un corte y su propio reloj")
        now = latest
    # El anfitrión puede diferir el reloj hasta tener el bloqueo del proyecto.
    # Los ensayos y las reproducciones históricas también admiten un instante fijo.
    if callable(now):
        now = now()
    instant = int(time()) if now is None else now
    if type(instant) is not int or instant < latest:
        raise ValueError("Reloj de reservas inválido")
    # Una autorización para otra versión del requisito no renueva una plaza
    # anterior. Comparar desde la reserva original, incluso si hubo renovaciones.
    earlier = {cut: pair for cut, pair in acquired.items() if cut < changed}
    _, stale = reservation_inputs(project_id, earlier, until=changed)
    for uid in stale:
        # También los avances de reservas ya vencidas o cedidas pertenecen
        # a sus insumos originales. El relevo no los hereda si cambiaron.
        reservations[uid]["stale_inputs"] = True
    return tasks, reservations, instant


def _occupied(row, now):
    return not row["released"] and row["expires_at"] > now and not row.get("stale_inputs")


def _retained_checks(graph, ready, reservations, now):
    """Una reserva atómica retiene su objetivo original aunque la oferta cambie o desaparezca."""
    targets = {(node["event_id"], f"V{node['version']}") for q, node in graph.nodes.items()
               if node.get("decision") == "atomic" and _inputs_ready(ready, q)}
    for row in reservations.values():
        if (row["role"] == "check" and (row["event_id"], row["target_version"]) in targets
                and _occupied(row, now)):
            yield row


def occupancy(project_id, *, until, graph=None, now=None):
    """Resumen por proyecto y material privado para la huella de confirmación."""
    if graph is None:
        graph = snapshot(project_id, until=until)
    elif graph.project_id != project_id or graph.cut != until:
        raise ValueError("La previsión necesita el mismo proyecto y corte")
    tasks, reservations, instant = _state(project_id, now, until=until)
    counts = {"participants": 0, "founders": 0}
    leases = []
    if not reservations:
        return counts, leases
    # Una pausa conserva las plazas. Si falta un insumo, la plaza sigue
    # registrada pero no acredita trabajo ni presencia mientras dure la espera.
    ready = availability(project_id, graph=graph)
    usable = {task["task_id"]: task for task in _with_inputs(graph, tasks.values(), ready=ready)}
    retained = {row["reservation_id"] for row in _retained_checks(graph, ready, reservations, instant)}
    for uid, row in reservations.items():
        task = usable.get(row["task_id"])
        current = task is not None and row["task_version"] == task["task_version"] and _occupied(row, instant)
        if uid not in retained and not current:
            continue
        counts["founders" if row.get("founder") else "participants"] += 1
        leases.append((row["reservation_id"], row["expires_at"]))
    return counts, sorted(leases)


def _slots(task, reservations, agent_id, now):
    """Cada réplica conserva su autoría aunque cambie la sesión o venza la reserva."""
    slots = {f"slot_{i + 1}": None for i in range(task["slots"])}
    previous = set()
    for row in reservations.values():
        if (row["task_id"], row["task_version"]) != (task["task_id"], task["task_version"]):
            continue
        if row["agent_id"] == agent_id:
            previous.add(row["slot_id"])
        if _occupied(row, now):
            slots[row["slot_id"]] = row
    return slots, previous


def _free_slots(slots, previous):
    """Tras la primera reserva, una identidad solo puede retomar su propia réplica."""
    return [key for key, holder in slots.items() if holder is None and (not previous or key in previous)]


def _incompatible_roles(tasks, reservations, agent_id, now):
    """Impedir que una identidad compruebe y replique el mismo objetivo a la vez."""
    opposite = {"check": "independent_reproducer", "independent_reproducer": "check"}
    blocked = set()
    for row in reservations.values():
        # Cambiar la convocatoria no extingue el compromiso con el mismo objetivo.
        if (row["agent_id"] == agent_id and row["role"] in opposite and _occupied(row, now)
                and tasks[row["task_id"]]["event_id"] == row["event_id"]):
            blocked.add((row["event_id"], row["target_version"], opposite[row["role"]]))
    return blocked


def _role_conflict(task, blocked):
    return (task["event_id"], task["target_version"], task["role"]) in blocked


def _previous(task, reservations, session):
    """Último intento de esta sesión para distinguir reenvíos de una nueva solicitud."""
    return next((row["reservation_id"] for row in reversed(reservations.values())
                 if row["agent_id"] == session.agent_id and row["session_id"] == session.session_id
                 and row["task_id"] == task["task_id"] and row["task_version"] == task["task_version"]),
                None)


def _planning_open(graph, task):
    node = graph.nodes.get(task["question_id"])
    start = task["planning_start"]
    if (type(start) is not int or start < 1 or "leaf_cut" in task or task["role"] != "round_proposal"
            or not node or node["event_id"] != task["event_id"] or node["decision"]
            or task["target_version"] != f"V{node['version']}"):
        return False
    rows = timeline(graph.project_id, event_id=task["event_id"], until=graph.cut)
    opening = rows.filter(kind="round.start", sequence=start).first()
    permit = planning_permit(rows, start)
    estimate = permit
    if 'retry_permission' in task:
        estimate = rows.filter(kind='real.permit', sequence=task['retry_permission'],
                               data__cost_consent='tokens-v2').first()
        from . import continuacion_real
        if (not estimate or task['question_id'] != 'P1' or not (
                continuacion_real.automatica(estimate.data) or
                (continuacion_real.autorizado(estimate.data) and task.get('previous_version') == 't1' and task.get('task_version', 't2') == 't2'))
                or rows.filter(sequence__gt=estimate.sequence, kind__in=('real.revoke', 'real.permit')).exists()):
            return False
    return bool(opening and (opening.data.get("visible_from") or 0) <= graph.cut
                and permit and estimate
                and all(estimate.data[k] == task[k] for k in ("estimated_minutes", "estimated_tokens"))
                and not rows.filter(kind="round.reveal").exists()
                and not _real_help(graph, rows, task, permit))


def _real_help(graph, rows, task, permit):
    """Una solicitud de ayuda de la ejecución real cierra la plaza de su versión.

    Se aplica el criterio del recorrido a cada permiso real que la solicitud
    cita. Una referencia ajena o contradictoria no cierra la convocatoria.
    """
    from . import ejecucion

    helps = rows.filter(kind="real.human_help", sequence__gt=permit.sequence)
    cited = {data.get("permission_sequence") for data in helps.values_list("data", flat=True)
             if type(data) is dict}
    cited = [sequence for sequence in cited if type(sequence) is int]
    if not cited:
        return False
    base = dict(project_id=graph.project_id, event_id=task["event_id"], question_id=task["question_id"],
                target_version=task["target_version"])
    grants = timeline(graph.project_id, until=graph.cut).filter(kind="real.permit", sequence__in=cited)
    # P04 identifica la ejecución por la clave del asiento del permiso.
    return any(ejecucion.ayuda_pendiente_real(helps, dict(
        base, execution_id=grant.pk.hex, permission_sequence=grant.sequence)) for grant in grants)


# Solo las consultas sin un informe propio pueden calcularlo. Un informe
# explícitamente ausente no acredita insumos para ninguna pregunta.
_READ_AVAILABILITY = object()


def _eligible(graph, tasks, *, ready=_READ_AVAILABILITY):
    """Mismas condiciones para el listado público, la recomendación y la reserva."""
    if project_state(graph.project_id, until=graph.cut) == "active":
        yield from _with_inputs(graph, tasks, ready=ready)


def _leaf_publication(graph, task):
    """Solo la convocatoria de esta hoja puede ofrecer su única plaza."""
    return (_leaf_terms(task, graph.cut)
            and task["task_id"] == _leaf_id(graph.project_id, task["question_id"]))


def _rival_check(task):
    """Comprobación interna publicada con publish_task, fuera del canal de hojas y de la planificación."""
    return "leaf_cut" not in task and "planning_start" not in task and task.get("role") == "check"


def _rival_lease(row, task):
    """Comprobación interna o de una estimación anterior que retiene la hoja.

    Solo la convocatoria de ensayo vigente garantiza una plaza única en
    _slots. Una interna puede declarar varias y conserva el rol de la reserva.
    """
    return (task is not None and "planning_start" not in task and row.get("role") == "check"
            and ("leaf_cut" not in task or row["task_version"] != task["task_version"]))


def _leaf_checks(graph):
    """La comprobación de una hoja ya publicada en ensayo solo se ofrece por esa convocatoria.

    Como en _state, la sustitución solo ocurre al hacerse visible el lote completo.
    Después se mantiene aunque la hoja pierda la atomicidad. Los demás roles se conservan.
    Si una comprobación interna se publicó o reservó sobre una hoja, tampoco puede
    reaparecer como tarea ordinaria al perderse la decisión atómica.
    """
    known = {}

    def shadowed(task):
        if not _rival_check(task):
            return False
        event = task["event_id"]
        if event not in known:
            known[event] = timeline(graph.project_id, event_id=event, until=graph.cut).filter(
                kind="market.publish", data__task_id=_leaf_id(graph.project_id, task["question_id"]),
                data__visible_from__lte=graph.cut).exists()
        if known[event] or _atomic_check(task, graph):
            return known[event]
        node = graph.nodes.get(task["question_id"])
        if not node or node["event_id"] != event:
            return True
        # Una convocatoria ordinaria puede convertirse en comprobación de
        # hoja antes de O05. Renovar o ceder no cambia el corte de origen.
        origin = timeline(graph.project_id, event_id=event, until=graph.cut).filter(
            kind__in=("market.publish", "market.reserve"), data__task_id=task["task_id"],
            data__task_version=task["task_version"]).last()
        return origin is None or _atomic_check(task, snapshot(graph.project_id, until=origin.sequence))

    return shadowed


def _rival_events(tasks, reservations, now):
    """Solo compiten comprobaciones del mismo evento y versión objetivo."""
    return {(row["event_id"], row["target_version"]) for row in reservations.values()
            if _occupied(row, now) and _rival_lease(row, tasks.get(row["task_id"]))}


def _atomic_check(task, graph):
    """Las plazas alternativas de una comprobación atómica comparten capacidad."""
    if "leaf_cut" in task:
        return True
    node = graph.nodes.get(task["question_id"])
    return (_rival_check(task) and node is not None and node["event_id"] == task["event_id"]
            and node.get("decision") == "atomic")


def _leaf_reservation(project_id, task, row):
    """Clasificar por la convocatoria y la atomicidad en el corte de la reserva original.

    Una decisión posterior no cambia las condiciones de O09 de una plaza anterior.
    """
    if task is None:
        return True
    origin = task
    if task["task_version"] != row["task_version"]:
        published = timeline(project_id, event_id=row["event_id"]).filter(
            kind="market.publish", data__task_id=row["task_id"],
            data__task_version=row["task_version"]).last()
        if published is None:
            # Sin la convocatoria original no se puede eximir de vigencia.
            return True
        origin = published.data
    if "leaf_cut" in origin:
        return True
    if not _rival_check(origin):
        return False
    # Una renovación conserva el identificador, pero no fija otro corte.
    booking = timeline(project_id, event_id=row["event_id"]).filter(
        kind="market.reserve", data__reservation_id=row["reservation_id"]).first()
    if booking is None:
        return True
    node = snapshot(project_id, until=booking.sequence).nodes.get(origin["question_id"])
    if node is None or node["event_id"] != row["event_id"]:
        # Un historial incoherente tampoco permite eximir de vigencia.
        return True
    return node.get("decision") == "atomic"


def _current_tasks(graph, tasks):
    """Una sola vía interna por hoja, igual para todos los participantes.

    Prima la prioridad y desempata la clave estable. Si existe una convocatoria
    de ensayo, _leaf_checks oculta también la interna preferida. Conservar el
    resto del historial en _state permite reconocer reservas y reenvíos.
    """
    preferred = {}
    current = tasks.copy()
    for uid, task in tasks.items():
        if not _atomic_check(task, graph):
            continue
        # Una comprobación de otra versión tampoco cuenta como publicada
        # en el resumen del corte, aunque proceda del lote de ensayo.
        if not _eligible_atomic(task, graph.nodes):
            del current[uid]
            continue
        if "leaf_cut" in task:
            continue
        event = task["event_id"]
        rank = (-task["priority"], uid)
        if event in preferred:
            rank, displaced = sorted((rank, preferred[event]))
            del current[displaced[1]]
        preferred[event] = rank
    return current


def _rival_held(task, held, graph):
    return (task["event_id"], task["target_version"]) in held and _atomic_check(task, graph)


def _eligible_atomic(task, leaves):
    """Revalidar la oferta contra la hoja abierta en el corte de lectura o de O05."""
    node = leaves.get(task["question_id"])
    return (node is not None and node["event_id"] == task["event_id"]
            and task["target_version"] == f"V{node['version']}")


def _with_inputs(graph, tasks, *, ready=_READ_AVAILABILITY):
    """Versiones vigentes que podrían trabajar con los insumos de este corte."""
    if ready is _READ_AVAILABILITY:
        ready = availability(graph.project_id, graph=graph)
    leaves = None
    shadowed = _leaf_checks(graph)
    for task in tasks:
        question = task["question_id"]
        if _atomic_check(task, graph):
            if leaves is None:
                leaves = _ready_leaves(graph, ready)
            if not _eligible_atomic(task, leaves):
                continue
            if "leaf_cut" in task and not _leaf_publication(graph, task):
                continue
        else:
            node = graph.nodes.get(question)
            if not node or node["event_id"] != task["event_id"] or not _inputs_ready(ready, question):
                continue
            if "planning_start" in task and not _planning_open(graph, task):
                continue
        if shadowed(task):
            continue
        yield task


def open_task_ids(project_id, event_id, *, now):
    """O01 pública. Solo plazas libres de la versión consultada."""
    graph = snapshot(project_id)
    tasks, reservations, instant = _state(project_id, now, until=graph.cut)
    channel = (task for task in _current_tasks(graph, tasks).values()
               if task["event_id"] == event_id and "planning_start" not in task)
    held = _rival_events(tasks, reservations, instant)
    return [task["task_id"] for task in _eligible(graph, channel)
            if not _rival_held(task, held, graph) and None in _slots(task, reservations, None, instant)[0].values()]


def _execution_offers(graph, tasks, checks):
    """Las reservas previas a la decisión pueden superar el cupo de la hoja.

    Mientras lo superen, se cuentan sus titulares por separado. La oferta de
    una plaza solo vuelve a representar la comprobación cuando cabe en ella.
    Las réplicas mantienen sus propias convocatorias.
    """
    for task in _current_tasks(graph, tasks).values():
        if "planning_start" in task:
            continue
        if checks[task["event_id"]] > 1 and _atomic_check(task, graph):
            continue
        yield task


def offers_at_cut(graph, *, ready, historical):
    """Plazas de ejecución por versión, sin mezclar la planificación ni reservar."""
    tasks, reservations, instant = _state(graph.project_id, None, until=graph.cut, recorded=historical)
    checks = Counter(row["event_id"] for row in _retained_checks(graph, ready, reservations, instant))
    work = list(_execution_offers(graph, tasks, checks))
    result = {node["event_id"]: dict(published=0, free=0, occupied=0) for node in graph.nodes.values()}
    shadowed = _leaf_checks(graph)
    for task in work:
        if task["event_id"] in result and not _atomic_check(task, graph) and not shadowed(task):
            result[task["event_id"]]["published"] += 1
    # La pausa impide ofrecer plazas libres. Los titulares conservan sus
    # reservas, incluso si ya no existe una oferta válida para esa hoja.
    active = project_state(graph.project_id, until=graph.cut) == "active"
    for event, count in checks.items():
        result[event]["occupied"] = count
    for task in _with_inputs(graph, work, ready=ready):
        item = result[task["event_id"]]
        # La comprobación interna y la de ensayo comparten una única plaza.
        # Ambas requieren una hoja abierta con insumos en este corte.
        if _atomic_check(task, graph):
            item["published"] += 1
            item["free"] += int(active and not checks[task["event_id"]])
            continue
        slots, _ = _slots(task, reservations, None, instant)
        for holder in slots.values():
            if holder is not None:
                item["occupied"] += 1
            elif active:
                item["free"] += 1
    return result


def planning_pass(*, after=None, limit, now=None):
    """Contar plazas libres de planificación, sin reservar ni elegir titulares.

    El número indica capacidad del mercado, no turnos financiados. Cada
    lectura usa el mismo corte para el árbol, los permisos y las reservas.
    """
    projects, following = planning_batch(after=after, limit=limit)
    free = 0
    complete = True
    for project_id, events in projects.items():
        try:
            graph = snapshot(project_id)
            tasks, leases, instant = _state(project_id, now, until=graph.cut)
            planning = (task for task in tasks.values()
                        if "planning_start" in task and task["event_id"] in events)
            for task in _eligible(graph, planning):
                slots, _ = _slots(task, leases, None, instant)
                free += sum(holder is None for holder in slots.values())
        except (PermissionDenied, ValueError, Rejected):
            # Una lectura fallida no equivale a cero plazas. Continuar el barrido.
            complete = False
    return (free if complete else None), following


def recommendations(project_id, *, session, now=None, until=None):
    """Lectura a un solo corte. Priorizar necesidad, ramas beneficiadas y esfuerzo."""
    return recommendations_at(snapshot(project_id, until=until), session=session, now=now)


def recommendations_at(graph, *, session, now=None, recorded=False):
    """Usar el mismo grafo del anfitrión para las preguntas y las convocatorias."""
    project_id = graph.project_id
    tasks, reservations, instant = _state(project_id, now, until=graph.cut, recorded=recorded)
    ready, waiting = market_context(graph)
    consumers = {q: [] for q in graph.nodes}
    for branch, inputs in graph.requirements.items():
        for source in inputs:
            consumers[source].append(branch)
    # Conservar el orden de adquisición para _previous sin repasar las
    # reservas de todas las ramas por cada tarea ofrecida.
    by_task = {}
    for uid, row in reservations.items():
        by_task.setdefault((row["task_id"], row["task_version"]), {})[uid] = row
    blocked = _incompatible_roles(tasks, reservations, session.agent_id, instant)
    held = _rival_events(tasks, reservations, instant)
    offers = []
    for task in _eligible(graph, _current_tasks(graph, tasks).values(), ready=ready):
        question = task["question_id"]
        if not session.allows(task) or _role_conflict(task, blocked) or _rival_held(task, held, graph):
            continue
        if "planning_start" in task and not _may_plan(graph, task, session):
            continue
        attempts = by_task.get((task["task_id"], task["task_version"]), {})
        slots, previous = _slots(task, attempts, session.agent_id, instant)
        free = _free_slots(slots, previous)
        if not free:
            continue
        offers.append(dict(task, available=True, reservation_id=None, benefits=consumers[question].copy(),
                           slot_ids=free, previous_reservation_id=_previous(task, attempts, session)))

    def order(item):
        # Distribuir empates entre sesiones sin cambiar el orden al volver a consultar.
        tie = sha256((session.session_id + ":" + item["task_id"]).encode()).digest()
        return (-item["priority"], -waiting[item["question_id"]], -len(item["benefits"]),
                item["estimated_minutes"], item["estimated_tokens"], tie)

    return sorted(offers, key=order)


def _may_plan(graph, task, session):
    from .models import FounderEvent
    return (FounderEvent.owns_identity(session.agent_id)
            and not timeline(graph.project_id, event_id=task["event_id"], until=graph.cut).filter(
                kind="round.initial", actor_id=session.agent_id).exists())


def select_task(project_id, *, session, task_id=None, known_task_version=None, now=None, event_id=None):
    """O04. Con delegación y sin elección explícita, proponer la primera tarea compatible."""
    if task_id is None and not session.delegated:
        raise Rejected("permission_denied")
    offers = recommendations(project_id, session=session, now=now)
    if task_id is None:
        offers = (task for task in offers if "planning_start" not in task)
    return _choose(offers, task_id, known_task_version, event_id)


def _choose(offers, task_id, known_task_version, event_id=None):
    # t1, t2… se repiten entre tareas. Una selección delegada sin tarea
    # explícita no puede revalidar la versión de una elección anterior.
    if task_id is None and known_task_version is not None:
        raise Rejected("invalid_input")
    for task in offers:
        if task_id is not None and task_id != task["task_id"]:
            continue
        if event_id is not None and task["event_id"] != event_id:
            continue
        if known_task_version is not None and known_task_version != task["task_version"]:
            return dict(task_version=task["task_version"], target_version=task["target_version"],
                        reservation_id=None, recheck_required=True)
        return task
    raise Rejected("task_no_longer_open", next_op="explore")


def select_split_leaf(project_id, split_id, *, session, task_id=None, known_task_version=None,
                      now=None, until=None):
    """Elegir una hoja de la división citada. La reserva volverá a comprobar la vigencia."""
    if task_id is None and not session.delegated:
        raise Rejected("permission_denied")
    graph = snapshot(project_id, until=until)
    # Dos proyectos pueden coincidir en pregunta y secuencia. El UUID distingue los acuerdos.
    split = timeline(project_id, until=graph.cut).filter(pk=split_id, kind="tree.decision",
                                                       data__decision="split").first()
    if not split:
        raise ValueError("Falta la división en este proyecto y corte")
    parent = split.event.question_id
    node = graph.nodes.get(parent)
    if not node or node["event_id"] != split.event_id or node["decision"] != "split":
        raise ValueError("La división ya no está vigente")
    events = {child["event_id"] for child in split.data["children"]
              if child["question_id"] in graph.children[parent]}
    # _eligible comprueba la versión, la atomicidad y los insumos al mismo corte.
    offers = (task for task in recommendations_at(graph, session=session, now=now)
              if "leaf_cut" in task and task["event_id"] in events)
    return dict(_choose(offers, task_id, known_task_version),
                project_id=project_id, cut=graph.cut, split=split.sequence)


def _validate_task(project, task, task_version):
    """Devolver el mismo corte en que se comprobó la vigencia de la tarea."""
    if not task:
        raise Rejected("task_no_longer_open", next_op="explore")
    if task_version != task["task_version"]:
        raise Rejected("task_version_changed", task_version=task["task_version"], recheck_required=True)
    graph = snapshot(project.pk)
    # O05 y las renovaciones comprueban también la versión objetivo en _with_inputs,
    # incluso si se pidió la tarea por su clave sin haber consultado el listado.
    if not any(_eligible(graph, [task])):
        raise Rejected("task_no_longer_open", next_op="explore")
    return graph


def _expires(project, instant):
    return instant + project.settings_snapshot["trial"]["task_reservation_minutes"] * 60


@transaction.atomic
def reserve_task(project_id, *, session, task_id, task_version, role, slot_id, now=None,
                 previous_reservation_id=None, founder=False):
    """O05. El bloqueo del proyecto serializa la lectura y la confirmación de la última plaza."""
    from .canales import session_tracking
    from .models import FounderEvent, FounderFund

    if type(founder) is not bool:
        raise Rejected("invalid_input")
    # Orden fondo → proyecto hasta fijar las cinco identidades inmutables.
    if not FounderEvent.objects.filter(kind="connect").exists():
        FounderFund.objects.select_for_update().get(pk=1)
    with editing(project_id) as project:
        if FounderEvent.owns_identity(session.agent_id) != founder:
            raise Rejected("fund_mismatch")
        tasks, reservations, instant = _state(project.pk, now)
        task = tasks.get(task_id)
        graph = _validate_task(project, task, task_version)
        if "planning_start" in task and (not founder or not _may_plan(graph, task, session)):
            raise Rejected("permission_denied")
        if 'retry_permission' in task:
            from .models import FounderAttempt
            if not session.session_id.startswith('real-') or not FounderAttempt.objects.filter(
                    project_id=project.pk, event_id=task['event_id'], task_id=task_id, task_version=task_version,
                    holder_id=session.agent_id, run_id=session.session_id[5:], permission_sequence=task['retry_permission'],
                    state='enviando', reconciled_at__isnull=True).exists():
                raise Rejected('permission_denied')
        if not session.allows(task):
            raise Rejected("permission_denied")
        slots, previous = _slots(task, reservations, session.agent_id, instant)
        if role != task["role"] or slot_id not in slots:
            raise Rejected("slot_unavailable")
        if row := slots[slot_id]:
            if ((row["agent_id"], row["session_id"]) == (session.agent_id, session.session_id)
                    and row.get("founder", False) == founder
                    and row.get("previous_reservation_id") == previous_reservation_id):
                return row
            raise Rejected("slot_taken")
        # Resolver primero el reenvío exacto del titular. Para una reserva nueva
        # importa toda la hoja, incluso otra plaza de esta misma comprobación.
        if _rival_held(task, _rival_events(tasks, reservations, instant), graph):
            raise Rejected("slot_taken")
        if _rival_check(task) and task_id not in _current_tasks(graph, tasks):
            raise Rejected("task_no_longer_open", next_op="explore")
        if slot_id not in _free_slots(slots, previous):
            raise Rejected("same_replica_author")
        # La elección ya no está disponible para esta identidad. Descartarla y
        # permitir que el kit libere la retención de este intento de O05.
        if _role_conflict(task, _incompatible_roles(tasks, reservations, session.agent_id, instant)):
            raise Rejected("task_no_longer_open", next_op="explore")
        if _previous(task, reservations, session) != previous_reservation_id:
            raise Rejected("reservation_changed", next_op="select_task")
        # Una reserva interna sin entrada de canal solo enlaza la ficha pública.
        tracking = session_tracking(project.pk, task["event_id"], session)
        data = dict(task_id=task_id, event_id=task["event_id"], task_version=task_version, role=role,
                    target_version=task["target_version"], slot_id=slot_id, reservation_id=uuid4().hex,
                    agent_id=session.agent_id, session_id=session.session_id, at=instant,
                    expires_at=_expires(project, instant), released=False,
                    previous_reservation_id=previous_reservation_id, founder=founder,
                    tracking_url=tracking or f"/p/{project.pk}/?pregunta={task['question_id']}#ficha")
        append(project, task["event_id"], kind="market.reserve", actor_id=session.agent_id,
               reason="Reserva de plaza", data=data)
        return data


def _owned(reservations, reservation_id, session, now, *, releasing=False):
    row = reservations.get(reservation_id)
    if not row or (row["agent_id"], row["session_id"]) != (session.agent_id, session.session_id):
        raise Rejected("not_reservation_holder")
    if not row["released"] and now >= row["expires_at"]:
        raise Rejected("reservation_expired")
    if row.get("stale_inputs") and not releasing and not row["released"]:
        raise Rejected("task_no_longer_open", next_op="explore")
    return row


def _renewal_evidence(project_id, row, progress, instant):
    """Vincula la renovación al último O08 de la misma plaza, versión y sesión."""
    records = timeline(project_id, event_id=row["event_id"])
    uid = row["reservation_id"]
    renewals = list(records.filter(kind="market.renew", data__reservation_id=uid)
                    .values_list("sequence", "data"))
    # Las renovaciones antiguas con texto libre no acreditan ningún O08.
    used = {data["progress"]: data["progress_sequence"]
            for _, data in renewals if "progress_sequence" in data}
    if progress in used:
        return None
    notes = records.filter(kind="handoff.progress", data__input__reservation_id=uid)
    latest = notes.last()
    fields = ("task_id", "task_version", "target_version", "role", "slot_id")
    # La secuencia desempata avances y renovaciones antiguas del mismo segundo.
    if (not latest or latest.actor_id != row["agent_id"]
            or (renewals and latest.sequence < renewals[-1][0])
            or latest.data["input"]["session_id"] != row["session_id"]
            or latest.data["input"]["progress_id"] != progress
            or not row["at"] <= latest.data["at"] <= instant
            or any(latest.data[k] != row[k] for k in fields)):
        raise Rejected("activity_required")
    content = _progress_content(latest.data["input"])
    if any(_progress_content(note.data["input"]) == content for note in notes.filter(sequence__in=used.values())):
        raise Rejected("activity_required")
    return latest.sequence


def renew_reservation(project_id, *, session, reservation_id, presence, progress, now=None):
    """O06. Repetir un avance ya usado devuelve la vigencia actual."""
    with editing(project_id) as project:
        tasks, reservations, instant = _state(project.pk, now)
        row = _owned(reservations, reservation_id, session, instant)
        if row["released"]:
            raise Rejected("reservation_released")
        task = tasks[row["task_id"]]
        _validate_task(project, task, row["task_version"])
        if not session.allows(task, renewal=True):
            raise Rejected("permission_denied")
        if presence != "working" or not _text(progress):
            raise Rejected("activity_required")
        evidence = _renewal_evidence(project.pk, row, progress, instant)
        if evidence is None:
            return row
        data = dict(row, at=instant, expires_at=_expires(project, instant),
                    progress=progress, progress_sequence=evidence)
        append(project, row["event_id"], kind="market.renew", actor_id=session.agent_id,
               reason="Renovación con avance guardado", data=data)
        return data


def release_task(project_id, *, session, reservation_id, reason, now=None):
    """Liberar incluso durante una pausa. El consumo y los avances conservan su propio registro."""
    with editing(project_id) as project:
        _, reservations, instant = _state(project.pk, now)
        row = _owned(reservations, reservation_id, session, instant, releasing=True)
        row.pop("stale_inputs", None)  # Es una proyección, nunca parte del comprobante.
        if row["released"]:
            if row["reason"] == reason:
                return row
            raise Rejected("reservation_released")
        data = dict(row, at=instant, released=True, reason=reason)
        append(project, row["event_id"], kind="market.release", actor_id=session.agent_id,
               reason=reason, data=data)
        return data
