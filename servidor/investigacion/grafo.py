"""Árbol histórico del proyecto y requisitos compartidos entre preguntas."""

from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from graphlib import CycleError, TopologicalSorter

from django.db import connection
from django.db.models import F, Max, Min, Q

from servidor.administracion.estado import require_active
from servidor.administracion.models import Project
from .acciones import append, editing, timeline

STRUCTURE_EVENTS = ("tree.decision", "tree.requires", "tree.merge", "tree.move", "tree.revision")


@dataclass(frozen=True)
class TreeCursor:
    """Punto de reanudación interno de una lectura del árbol."""
    project_id: str
    cut: int
    pending: tuple[tuple[int, str], ...]
    discovered: frozenset[str]


@dataclass(frozen=True)
class InvalidatedInput:
    """La primera versión sustituida y el último cambio del enlace vigente."""
    origin: str
    previous_event: str
    since: int
    changed: int


@dataclass
class Graph:
    project_id: str
    cut: int
    root: str
    nodes: dict = field(default_factory=dict)
    children: dict = field(default_factory=dict)
    requirements: dict = field(default_factory=dict)
    aliases: dict = field(default_factory=dict)
    archived: dict = field(default_factory=dict)
    changes: list = field(default_factory=list)
    invalidated: dict[tuple[str, str], InvalidatedInput] = field(default_factory=dict)

    def walk(self, *, limit, max_depth, cursor=None):
        """Leer hasta limit pares (nivel, pregunta) y devolver el próximo cursor.

        La raíz está en el nivel cero. La profundidad es inclusiva y puede
        aumentar al reanudar la lectura del mismo corte. Solo None indica fin.
        Las dependencias no son subpreguntas ni cambian su nivel.
        """
        if type(limit) is not int or limit < 1 or type(max_depth) is not int or max_depth < 0:
            raise ValueError("Indica un tamaño de lote positivo y una profundidad no negativa")
        if cursor is None:
            if not self.nodes:
                return [], None
            pending = deque([(0, self.root)])
            discovered = {self.root}
        else:
            if cursor.project_id != self.project_id or cursor.cut != self.cut:
                raise ValueError("Reanuda en el mismo proyecto y corte")
            pending = deque(cursor.pending)
            discovered = set(cursor.discovered)

        batch = []
        while pending and len(batch) < limit and pending[0][0] <= max_depth:
            level, key = pending.popleft()
            batch.append((level, key))
            if self.nodes[key]["decision"] == "atomic":
                continue
            for child in self.children[key]:
                # Una fusión puede dejar varios padres en el mismo nivel.
                if child not in discovered:
                    discovered.add(child)
                    pending.append((level + 1, child))
        if not pending:
            return batch, None
        return batch, TreeCursor(self.project_id, self.cut, tuple(pending), frozenset(discovered))

    def resolve(self, name):
        canonical = self.aliases.get(name, name)
        if canonical not in self.nodes:
            raise ValueError("La pregunta no pertenece al proyecto en este corte")
        return canonical

    def input_versions(self, question):
        """Las dependencias directas se identifican por su versión publicada, sin resolver alias."""
        return {q: self.nodes[q]["event_id"] for q in self.requirements[question]}

    def _node(self, entry):
        key = entry["question_id"]
        if key in self.nodes or key in self.aliases:
            raise ValueError("Identificador de pregunta repetido")
        self.nodes[key] = dict(entry, decision=None)
        self.children[key] = []
        self.requirements[key] = []

    def _validate(self):
        if any(self.nodes[key]["decision"] == "atomic" and children
               for key, children in self.children.items()):
            raise ValueError("Una pregunta atómica no puede contener subpreguntas")
        combined = {key: set(children) | set(self.requirements[key])
                    for key, children in self.children.items()}
        if any(target not in self.nodes for targets in combined.values() for target in targets):
            raise ValueError("Destino de enlace desconocido")
        try:
            TopologicalSorter(combined).prepare()
        except CycleError:
            raise ValueError("La relación produciría un ciclo") from None

    def _invalidate(self, old, new, sequence):
        """Conservar el primer corte incluso si dos antecedentes se fusionan."""
        for consumer, inputs in self.requirements.items():
            if old not in inputs:
                continue
            first = self.invalidated.pop((consumer, old), None)
            existing = self.invalidated.get((consumer, new))
            if existing and (not first or existing.since < first.since):
                first = existing
            self.invalidated[consumer, new] = InvalidatedInput(
                first.origin if first else old,
                first.previous_event if first else self.nodes[old]["event_id"],
                first.since if first else sequence, sequence)
        # La pregunta revisada empieza otra ronda. La archivada deja de consumir.
        for prerequisite in self.requirements[old]:
            self.invalidated.pop((old, prerequisite), None)

    def _merge(self, old, new, sequence):
        if old == self.root or old == new:
            raise ValueError("No se puede fusionar la raíz ni enlazarla consigo misma")
        self._invalidate(old, new, sequence)
        for edges in (self.children, self.requirements):
            edges[new].extend(edges.pop(old))
            for source, targets in edges.items():
                edges[source] = list(dict.fromkeys(new if dst == old else dst for dst in targets))
        self.archived[old] = self.nodes.pop(old)
        self.aliases[old] = new
        for name, target in self.aliases.items():
            if target == old:
                self.aliases[name] = new

    def apply(self, kind, source, data, *, sequence=None):
        if sequence is None:
            sequence = self.cut
        if source not in self.nodes:
            raise ValueError("Hace falta una pregunta vigente")
        if kind == "tree.decision":
            current = self.nodes[source]
            if data["decision"] == "reconsider" and data.get("missing_criteria"):
                # Una propuesta incompleta conserva los criterios publicados de la rama.
                current["decision"] = "reconsider"
                return
            current.update({k: data[k] for k in ("decision", "general_objective", "specific_objectives",
                                                  "scope", "closure_criteria", "assumptions")})
            for spec in data["children"]:
                if spec.get("reused"):
                    node = self.nodes.get(spec["question_id"])
                    if not node or node["event_id"] != spec["event_id"] or node["version"] != spec["version"]:
                        raise ValueError("La rama compartida no corresponde a la versión vigente")
                else:
                    self._node(spec)
                self.children[source].append(spec["question_id"])
        elif kind == "tree.requires":
            self.requirements[source].append(self.resolve(data["target"]))
        elif kind == "tree.revision":
            node = self.nodes[source]
            if (source == self.root or node["event_id"] != data["previous_event"]
                    or node["version"] + 1 != data["version"]):
                raise ValueError("La revisión no continúa la versión publicada")
            self._invalidate(source, source, sequence)
            node.update(event_id=data["event_id"], version=data["version"], text=data["text"], decision=None)
        elif kind == "tree.merge":
            self._merge(source, self.resolve(data["target"]), sequence)
        elif kind == "tree.move":
            self.children[data["from_parent"]].remove(source)
            self.children[self.resolve(data["target"])].append(source)
        else:
            raise ValueError("Operación de árbol desconocida")


def snapshot(project_id, *, until=None, at=None):
    """Reconstruir desde los eventos publicados. El corte es inclusivo."""
    if at is not None:
        if until is not None or not isinstance(at, datetime) or at.utcoffset() is None:
            raise ValueError("Elige una fecha con zona horaria o un corte por secuencia")
    rows = timeline(project_id, until=until)
    if at is None:
        cut = rows.values_list("sequence", flat=True).last() or 0
    else:
        # Si retrocede el reloj, detenerse antes del primer evento futuro.
        # Así el cursor recupera por secuencia el mismo historial sin huecos.
        future = Q(occurred_at__gt=at)
        if connection.vendor == "sqlite" and at.microsecond == 0:
            # SQLite compara texto. Now() guarda «.000» y Django omite
            # esa fracción en el parámetro del segundo exacto.
            future = Q(occurred_at__gte=at.astimezone(UTC) + timedelta(microseconds=1))
        bounds = rows.aggregate(
            future=Min("sequence", filter=future),
            last=Max("sequence"),
        )
        cut = bounds["future"] - 1 if bounds["future"] is not None else (bounds["last"] or 0)
    project = Project.objects.select_related("root").get(pk=project_id)
    return snapshot_at_cut(project, cut)


def snapshot_at_cut(project, cut, *, rows=None):
    """Usar un corte ya resuelto y, en el directorio, sus eventos ordenados."""
    graph = next(_walk(project, [cut], rows))
    graph._validate()
    return graph


def walk_cuts(project_id, cuts):
    """Recorrer cortes ordenados en una pasada. El grafo se reutiliza entre lecturas."""
    if not cuts:
        return
    project = Project.objects.select_related("root").get(pk=project_id)
    yield from _walk(project, cuts)


@dataclass(frozen=True)
class CutLeaves:
    """Lectura independiente del grafo mutable que recorre walk_cuts."""
    cut: int
    order: tuple[tuple[int, str], ...]
    leaves: tuple[tuple[str, str, int], ...]
    aliases: tuple[tuple[str, str], ...]


def _cut_order(graph):
    graph._validate()
    size = len(graph.nodes)
    order, cursor = graph.walk(limit=max(1, size), max_depth=size)
    if cursor is not None or len(order) != size:
        raise ValueError("El recorrido no alcanza todas las preguntas del corte")
    return tuple(order)


def _cut_leaves(graph):
    order = _cut_order(graph)
    # walk ya elimina repeticiones por fusión. Las dependencias no son hijas.
    leaves = tuple((key, graph.nodes[key]["event_id"], graph.nodes[key]["version"])
                   for _, key in order if not graph.children[key])
    return CutLeaves(graph.cut, order, leaves, tuple(sorted(graph.aliases.items())))


def _published_cuts(project_id, cuts):
    cuts = list(cuts)
    last = timeline(project_id).values_list("sequence", flat=True).last() or 0
    if any(type(c) is not int or not 0 <= c <= last for c in cuts):
        raise ValueError("Se necesitan cortes publicados")
    return walk_cuts(project_id, cuts)


def leaf_cuts(project_id, cuts):
    """Guardar el recorrido y las hojas de cada corte publicado, en orden."""
    return [_cut_leaves(graph) for graph in _published_cuts(project_id, cuts)]


@dataclass(frozen=True)
class CutDecisions:
    """Preguntas por decisión, con el evento y la versión vigentes en el corte."""
    cut: int
    order: tuple[tuple[int, str], ...]
    pending: tuple[tuple[str, str, int], ...]
    reconsidered: tuple[tuple[str, str, int], ...]
    split: tuple[tuple[str, str, int], ...]
    atomic: tuple[tuple[str, str, int], ...]


def decision_cut(graph):
    order = _cut_order(graph)
    groups = {None: [], "reconsider": [], "split": [], "atomic": []}
    for _, key in order:
        node = graph.nodes[key]
        decision = node["decision"]
        if decision not in groups:
            raise ValueError("Decisión de árbol desconocida")
        # Una hoja nueva queda pendiente hasta que se publique su decisión.
        groups[decision].append((key, node["event_id"], node["version"]))
    return CutDecisions(graph.cut, order, tuple(groups[None]), tuple(groups["reconsider"]),
                        tuple(groups["split"]), tuple(groups["atomic"]))


def decision_cuts(project_id, cuts):
    """Clasificar las versiones vigentes en cada corte publicado, en orden."""
    return [decision_cut(graph) for graph in _published_cuts(project_id, cuts)]


def contrast_leaves(project_id, historical, current=None):
    """Distinguir una hoja dividida, una fusionada y una versión reabierta."""
    if current is None:
        current = timeline(project_id).values_list("sequence", flat=True).last() or 0
    old, new = leaf_cuts(project_id, [historical, current])
    before = {key: event for key, event, _ in old.leaves}
    after = {key: event for key, event, _ in new.leaves}
    aliases = dict(new.aliases)
    removed = [key for key in before if key not in after]
    return dict(historical=old, current=new, only_historical=removed,
                only_current=[key for key in after if key not in before],
                revised=[(key, event, after[key]) for key, event in before.items()
                         if key in after and event != after[key]],
                merged={key: aliases[key] for key in removed if key in aliases})


def _walk(project, cuts, rows=None):
    root = project.root
    graph = Graph(project.pk, 0, root.question_id)
    if rows is None:
        records = timeline(project.pk, until=cuts[-1]).filter(kind__in=STRUCTURE_EVENTS)
        changes = iter(records.annotate(question_id=F("event__question_id")))
    else:
        changes = (row for row in rows if row.project_id == project.pk and row.kind in STRUCTURE_EVENTS)
    row = next(changes, None)
    for cut in cuts:
        if type(cut) is not int or not graph.cut <= cut <= cuts[-1]:
            raise ValueError("Se necesitan cortes en orden cronológico")
        graph.cut = cut
        if cut and not graph.nodes:
            graph._node(dict(question_id=root.question_id, event_id=root.pk, version=root.version,
                             text=root.text, scope=project.context))
        while row and row.sequence <= cut:
            graph.apply(row.kind, row.question_id, row.data, sequence=row.sequence)
            graph.changes.append(row)
            row = next(changes, None)
        yield graph


def reopen(project_id, *, user, previous_event, event_id, reason):
    """Publicar explícitamente la siguiente formulación de una subpregunta del ensayo."""
    from servidor.administracion.proyectos import require_administrator
    from servidor.telemetria.models import QuestionEvent
    from .rondas import begin_round

    actor = require_administrator(user)
    with editing(project_id) as project:
        require_active(project.pk)
        graph = snapshot(project.pk)
        edition = QuestionEvent.objects.filter(project_id=project.pk, pk=event_id).first()
        node = graph.nodes.get(edition.question_id) if edition else None
        if (not node or edition.question_id == graph.root or node["event_id"] != previous_event
                or edition.version != node["version"] + 1):
            raise ValueError("Comprueba la subpregunta y sus dos versiones")
        # El registro de la versión por sí solo no la publica. La ronda y
        # el cambio de versión se hacen visibles juntos, como en una división.
        begin_round(project, event_id, actor_id=actor, reason=reason, visible_from=graph.cut + 2,
                    criteria=" · ".join(node["closure_criteria"]), background=node["contribution"])
        return append(project, previous_event, kind="tree.revision", actor_id=actor, reason=reason,
                      data=dict(previous_event=previous_event, event_id=edition.pk,
                                version=edition.version, text=edition.text))


def _change(project_id, *, source, target, actor_id, reason, kind, from_parent=None):
    with editing(project_id) as project:
        require_active(project.pk)
        graph = snapshot(project.pk)
        if graph.resolve(source) != source or graph.resolve(target) != target:
            raise ValueError("Usa la pregunta de destino de la fusión")
        if kind == "tree.requires" and target in graph.requirements[source]:
            raise ValueError("Ya existe esta dependencia")
        details = {
            "source": source, "source_event": graph.nodes[source]["event_id"],
            "target": target, "target_event": graph.nodes[target]["event_id"],
        }
        if kind == "tree.move":
            if (from_parent not in graph.nodes or source not in graph.children[from_parent]
                    or source in graph.children[target]):
                raise ValueError("Comprueba los dos padres de la rama")
            details.update(from_parent=from_parent, from_event=graph.nodes[from_parent]["event_id"])
        graph.apply(kind, source, details)
        graph._validate()
        return append(project, details["source_event"], kind=kind, actor_id=actor_id,
                      reason=reason, data=details)


def depend(project_id, *, consumer, prerequisite, actor_id, reason):
    return _change(project_id, source=consumer, target=prerequisite, actor_id=actor_id,
                   reason=reason, kind="tree.requires")


def merge(project_id, *, duplicate, target, actor_id, reason):
    return _change(project_id, source=duplicate, target=target, actor_id=actor_id,
                   reason=reason, kind="tree.merge")


def move(project_id, *, question, from_parent, to_parent, actor_id, reason):
    return _change(project_id, source=question, target=to_parent, actor_id=actor_id,
                   reason=reason, kind="tree.move", from_parent=from_parent)
