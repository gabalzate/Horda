"""T038 · Contraste de dos fuentes privadas del anfitrión para conflictos.assess."""
from dataclasses import dataclass, replace

from .independencia import Evidence, compare


@dataclass(frozen=True)
class Binding:
    project_id: str
    event_id: str
    release: int
    reviewer: str
    manifest_sha256: str


_REQUIRED = frozenset({'author_operator', 'founder_operator', 'conflict', 'exposure'})


def _snapshot(scope, evidence):
    if type(evidence) is not Evidence or type(evidence.links) is not dict:
        raise ValueError('Falta el registro de vínculos para este contraste')
    snapshot = replace(evidence, links=evidence.links.copy())
    if not _REQUIRED.issubset(snapshot.links):
        raise ValueError('Falta comprobar operadores, conflictos o exposición previa')
    # Reutilizar la validación de estados, referencias y sujetos. La declaración
    # real se incorpora en assess, nunca en las fuentes de documentación.
    compare(reviewer=scope.reviewer, manifest_sha256=scope.manifest_sha256,
            evidence=snapshot, declaration=None, prior_exposure=None)
    return snapshot


def documented_provider(collect, lookup):
    """Construir el callback evidence_for con dos lecturas por Binding exacto.

    collect aporta los vínculos observados y lookup consulta un registro
    independiente ya acreditado por el anfitrión. Ambos devuelven Evidence o
    None. No aceptar estos callbacks ni sus datos del participante. Corresponde
    al anfitrión verificar procedencia, vigencia e independencia de las fuentes.
    Una discrepancia cancela el nuevo registro, no revoca dictámenes anteriores.
    """
    def evidence_for(project_id, event_id, release, reviewer, manifest_sha256):
        scope = Binding(project_id, event_id, release, reviewer, manifest_sha256)
        observed = _snapshot(scope, collect(scope))
        documented = _snapshot(scope, lookup(scope))
        if observed != documented:
            raise ValueError('Los vínculos observados no coinciden con el registro documental')
        return observed

    return evidence_for
