"""T040. Usos documentados entre afirmaciones de ediciones concretas."""
from collections import defaultdict, deque
from dataclasses import asdict, dataclass
from graphlib import CycleError, TopologicalSorter


def _text(value):
    if type(value) is not str or not value.strip() or "\x00" in value or len(value) > 512:
        raise ValueError("Cada uso requiere una referencia y condiciones de aplicación")
    return value


@dataclass(frozen=True, order=True)
class Reference:
    project: str
    event: str
    edition: str
    part: str

    def __post_init__(self):
        for value in (self.project, self.event, self.edition, self.part):
            _text(value)


@dataclass(frozen=True)
class Use:
    source: Reference
    target: Reference
    conditions: str

    def __post_init__(self):
        if type(self.source) is not Reference or type(self.target) is not Reference:
            raise ValueError("Se necesitan referencias de origen y de destino")
        _text(self.conditions)


def affected(origin, uses, *, recorded=None):
    """Conservar cada vínculo causal, sin enumerar todas las rutas de un grafo grande."""
    if type(origin) is not Reference:
        raise ValueError("Falta identificar el dato afectado")
    followers = defaultdict(list)
    # El orden de inserción de los usos desempata destinos independientes.
    visited = {}
    for use in uses:
        if type(use) is not Use:
            raise ValueError("Uso no documentado")
        if use in visited:
            continue
        visited[use] = None
        followers[use.source].append(use)
    todo = deque([origin])
    inputs = {origin: []}
    while todo:
        current = todo.popleft()
        for use in followers[current]:
            if use.target not in inputs:
                inputs[use.target] = []
                todo.append(use.target)
            inputs[use.target].append(dict(source=asdict(use.source), conditions=use.conditions))

    def ordered(edges):
        tree = TopologicalSorter()
        tree.add(origin)
        for edge in edges:
            tree.add(edge.target, edge.source)
        return [items[key] for key in tree.static_order() if key in items]

    # Solo los usos que parten de una parte afectada propagan la corrección.
    # Validar sus ciclos incluso al repetir un aviso antiguo.
    items = {key: dict(target=asdict(key), inputs=parents) for key, parents in inputs.items()}
    result = ordered(use for use in visited if use.source in inputs)
    if recorded is not None and recorded != result:
        # Antes se emitían por distancia, y después en orden topológico global.
        # Recuperar solo un aviso completo, con idénticas causas y condiciones.
        legacy = list(items.values())
        if recorded == legacy:
            return legacy
        try:
            previous = ordered(visited)
        except CycleError:
            # Un ciclo ajeno impedía emitir avisos con el orden global.
            return result
        if recorded == previous:
            return previous
    return result
