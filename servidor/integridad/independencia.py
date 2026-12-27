"""T038 · Evaluación del primer dictamen externo de La Horda.

El servidor obtiene las autorías, las referencias a vínculos y el equipo
fundador. El revisor solo declara categorías de conflicto. Las referencias
operativas no son nombres ni se publican en el canal de la pregunta.
"""
from dataclasses import dataclass
import re


COMPARISONS = ("author_operator", "founder_operator", "method", "primary_source", "model", "instructions")
CHECKS = ("collaboration", "conflict", "exposure")
CATEGORIES = frozenset({"authorship", "founder", "operator", "collaboration", "financial", "other"})


@dataclass(frozen=True)
class Observation:
    state: str
    reference: str


@dataclass(frozen=True)
class Evidence:
    """Comparaciones del anfitrión para esta versión exacta, tras comprobar sus fuentes."""

    manifest_sha256: str
    reviewer: str
    authors: frozenset[str]
    founders: frozenset[str]
    links: dict[str, Observation]


def statement(categories):
    """Una lista vacía expresa ausencia declarada. La omisión es diferente."""
    if (type(categories) is not list or any(type(k) is not str or k not in CATEGORIES for k in categories)
            or len(set(categories)) != len(categories)):
        raise ValueError("La declaración requiere categorías de conflicto distintas")
    return sorted(categories)


def _identities(values):
    if (type(values) is not frozenset or
            any(type(v) is not str or not v.strip() or len(v) > 128 or "\0" in v for v in values)):
        raise ValueError("Solo se admiten identidades de agente acreditadas")
    return sorted(values)


def room_authors(claim, reply, delivery):
    """Identidades acreditadas al corte de P1, antes de reducir el crédito a un alias.

    Se examina todo el resultado, incluida su refutación. La entrega
    conserva tanto a quien retomó el trabajo como a sus antecesores.
    """
    entries = (claim, reply, delivery, *delivery["previous"])
    authors = frozenset(entry["author"]["agent_id"] for entry in entries)
    if any(actor == "visitante" or actor != actor.strip() for actor in _identities(authors)):
        raise ValueError("Falta acreditar la autoría de la sala")
    return authors


def compare(*, reviewer, manifest_sha256, evidence, declaration, prior_exposure, registered_founder=False,
            previously_revealed=False):
    if (type(evidence) is not Evidence or type(reviewer) is not str or not reviewer.strip()
            or len(reviewer) > 128 or "\0" in reviewer
            or evidence.reviewer != reviewer or type(manifest_sha256) is not str
            or not re.fullmatch("[a-f0-9]{64}", manifest_sha256)
            or evidence.manifest_sha256 != manifest_sha256):
        raise ValueError("Los vínculos no corresponden al agente y al aporte examinados")
    if (type(registered_founder) is not bool or type(previously_revealed) is not bool
            or prior_exposure is not None and type(prior_exposure) is not bool
            or type(evidence.links) is not dict or evidence.links.keys() - set(COMPARISONS + CHECKS)):
        raise ValueError("Datos incompletos o campos de evaluación desconocidos")
    authors = _identities(evidence.authors)
    founders = _identities(evidence.founders)
    declared = None if declaration is None else statement(declaration)
    links = {}
    for key in COMPARISONS + CHECKS:
        options = ("shared", "distinct") if key in COMPARISONS else ("documented", "none_found")
        if key not in evidence.links:
            links[key] = dict(state="unknown", reference=None)
            continue
        observation = evidence.links[key]
        if (type(observation) is not Observation or observation.state not in options
                or type(observation.reference) is not str
                or not re.fullmatch("L[1-9][0-9]{0,11}", observation.reference)):
            raise ValueError("Cada vínculo requiere un estado y referencia documental")
        links[key] = dict(state=observation.state, reference=observation.reference)
    reasons = []
    # Las claves son opacas. No transformar una identidad ambigua en otra.
    if reviewer == "visitante" or any(value != value.strip() for value in (reviewer, *authors, *founders)):
        reasons.append("unconfirmed_identity")
    author = reviewer in authors
    founder = registered_founder or reviewer in founders
    if author:
        reasons.append("self_check")
    if founder:
        reasons.append("internal_review")
    if not authors or "visitante" in authors:
        reasons.append("unknown_authorship")
    if not founders or "visitante" in founders:
        reasons.append("unknown_founders")
    for key in ("author_operator", "founder_operator"):
        state = links[key]["state"]
        if state != "distinct":
            reasons.append(f"{key}_{state}")
    if declared is None:
        reasons.append("missing_declaration")
    elif declared:
        reasons.append("declared_conflict")
    if links["conflict"]["state"] == "documented":
        reasons.append("documented_conflict")
        if declared == []:
            reasons.append("contradictory_declaration")
    if prior_exposure is True or previously_revealed or links["exposure"]["state"] == "documented":
        reasons.append("prior_exposure")
        if prior_exposure is False:
            reasons.append("contradictory_exposure")
    elif prior_exposure is None:
        reasons.append("unknown_exposure")
    # Compartir operador afecta a la independencia, sin implicar por sí solo
    # que la declaración sea falsa. Una fuente común limita la cobertura.
    return dict(authors=authors, founders=founders, author=author, founder=founder, links=links,
                declared=declared, prior_exposure=prior_exposure, reasons=reasons,
                eligible_external=not reasons, scope="recalculation", verdict=None)


def review_assessment(*, reviewer, author, requester, requester_operator, manifest_sha256,
                      evidence, declaration, prior_exposure, registered_founder, previously_revealed=False):
    """Independencia para revisar un aporte, separada del primer cierre científico.

    La autoría acreditada por el anfitrión puede incluir otras identidades.
    El crédito público y el actor genérico «visitante» no acreditan a nadie.
    """
    result = compare(reviewer=reviewer, manifest_sha256=manifest_sha256, evidence=evidence,
                     declaration=declaration, prior_exposure=prior_exposure,
                     registered_founder=registered_founder, previously_revealed=previously_revealed)
    reasons = result["reasons"]
    identities = (author,) if requester is None else (author, requester)
    if any(type(v) is not str or not v.strip() or len(v) > 128 or "\0" in v for v in identities):
        raise ValueError("Falta la identidad del autor o del solicitante")
    if "unconfirmed_identity" not in reasons and any(v != v.strip() for v in identities):
        reasons.append("unconfirmed_identity")
    if reviewer in (author, "visitante") and "self_check" not in reasons:
        reasons.append("self_check")
    if requester is not None:
        if reviewer == requester:
            reasons.append("requester_conflict")
        if (type(requester_operator) is not Observation or requester_operator.state not in ("distinct", "shared")
                or type(requester_operator.reference) is not str
                or not re.fullmatch("L[1-9][0-9]{0,11}", requester_operator.reference)):
            reasons.append("requester_operator_unconfirmed")
        elif requester_operator.state == "shared":
            reasons.append("requester_operator_shared")
    # Se necesita un contraste expreso antes de asignar. Una colaboración
    # anterior por sí sola no demuestra dependencia (PLAN §3.7).
    for key in ("conflict", "exposure"):
        if result["links"][key]["state"] == "unknown":
            reasons.append(f"{key}_unchecked")
    result.update(scope="contribution", eligible_external=not reasons)
    return result


def review_conflicts(**kwargs):
    """La asignación de aportes humanos solo necesita los motivos de exclusión."""
    return review_assessment(**kwargs)["reasons"]
