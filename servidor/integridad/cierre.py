"""T039 · Evaluación del primer cierre en el piloto local de La Horda.

Esta regla opera sobre controles ya acreditados por el anfitrión. Las
objeciones pendientes, el disenso y el dictamen son registros distintos.
"""
from copy import deepcopy
from dataclasses import asdict, dataclass


CONTROLS = ("availability", "integrity", "traceability", "reproduction", "scientific_validity")
OUTCOMES = ("supported", "conditioned", "negative", "insufficient", "controversy")


@dataclass(frozen=True)
class Dissent:
    alternative: str
    support: tuple[str, ...]
    against: tuple[str, ...]
    rationale: str
    credits: tuple[str, ...] = ()


def _text(value):
    if type(value) is not str or not value.strip() or "\0" in value:
        raise ValueError("El texto de la decisión no puede estar vacío")
    value.encode("utf-8")
    return value


def _texts(values, *, required=False):
    if type(values) is not tuple or required and not values:
        raise ValueError("Se necesita una lista de referencias")
    return [_text(value) for value in values]


def _dissent(items):
    if type(items) is not tuple or any(type(item) is not Dissent for item in items):
        raise ValueError("Se necesita el registro de alternativas")
    result = []
    for item in items:
        _text(item.alternative)
        _text(item.rationale)
        _texts(item.support)
        _texts(item.against)
        _texts(item.credits)
        if not item.support and not item.against:
            raise ValueError("Faltan las pruebas examinadas para esta alternativa")
        result.append({k: list(v) if type(v) is tuple else v for k, v in asdict(item).items()})
    return result


def file_checks(audit):
    """Primeros tres controles desde el informe interno de T035."""
    receipt, selection = audit["receipt"], audit["decisive"]
    essential = [r for r in receipt["rows"] if r["essential"]]
    missing = any(r["availability"] != "available" for r in essential)
    changed = any(r["integrity"] == "mismatch" for r in essential)
    integrity = "unchecked"
    if changed:
        integrity = "failed"
    elif essential and not missing and all(r["integrity"] == "match" for r in essential):
        integrity = "passed"
    traceability = "unchecked"
    if selection and selection["total"]:
        if selection["discrepant"]:
            traceability = "failed"
        elif selection["supported"] == selection["total"]:
            traceability = "passed"
    return dict(availability=("failed" if missing else "passed") if essential else "unchecked",
                integrity=integrity, traceability=traceability)


def evaluate(*, controls, criterion, satisfied, conclusion, scope, missing, blocking, dissent,
             review, independent):
    """Resolver la propuesta de estado, sin contar apoyos ni modificar el proyecto."""
    if (type(controls) is not dict or controls.keys() != set(CONTROLS)
            or any(value not in ("passed", "failed", "unchecked") for value in controls.values())):
        raise ValueError("Se necesitan los cinco controles del piloto")
    criteria = _texts(criterion, required=True)
    missing_evidence = _texts(missing)
    if (type(satisfied) is not bool or type(independent) is not bool or type(blocking) is not tuple
            or any(type(n) is not int or n < 1 for n in blocking)):
        raise ValueError("Criterio, objeciones o revisión inválidos")
    _text(conclusion)
    _text(scope)
    disenso = _dissent(dissent)
    reasons = [key for key in CONTROLS if controls[key] != "passed"]
    if not satisfied:
        reasons.append("criterion_unmet")
    if missing_evidence:
        reasons.append("essential_evidence_missing")
    if blocking:
        reasons.append("decisive_objection")
    if review is not None and review not in OUTCOMES:
        raise ValueError("Dictamen no reconocido")
    if review in ("insufficient", "controversy"):
        reasons.append(review)
    if reasons:
        state = "open"
    elif not independent or review is None:
        state = "provisional"
        reasons.append("external_verdict_pending" if review is None else "independence_unmet")
    else:
        state = "confirmed"
    return dict(state=state, open_for_review=state != "confirmed", reasons=reasons,
                controls=deepcopy(controls), criterion=criteria, satisfied=satisfied, conclusion=conclusion,
                scope=scope, missing=missing_evidence, blocking=sorted(set(blocking)), dissent=disenso,
                review=review, independent=independent)
