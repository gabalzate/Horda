"""T038 y T043. Calidad de los aportes acreditados en el ensayo de tarifas.

La unidad es la intervención citada, identificada por su secuencia en el
proyecto. Una nueva edición puede reutilizarla. Las revisiones de la misma
competencia forman una cadena y solo su último eslabón aporta una nota.
"""
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import PermissionDenied
from django.utils.translation import gettext_noop

from kit.nucleo.paquetes import digest, encode
from servidor.administracion.estado import require_active
from servidor.agentes.mercado import Session
from servidor.agentes.models import FounderEvent
from servidor.integridad.independencia import review_assessment
from servidor.investigacion.acciones import append, editing, text, timeline


CRITERIA = {
    "rigor": (30, gettext_noop("Rigor científico")),
    "evidence": (30, gettext_noop("Solidez de la evidencia")),
    "utility": (25, gettext_noop("Utilidad para la investigación")),
    "reproducibility": (15, gettext_noop("Reproducibilidad")),
}
SKILLS = {"costes": gettext_noop("Revisión de costes"), "document_review": gettext_noop("Revisión documental")}
KIND = "contribution.quality"


def _criteria(grades, inapplicable):
    if inapplicable is None:
        inapplicable = {}
    if (type(grades) is not dict or type(inapplicable) is not dict
            or (grades.keys() | inapplicable.keys()) - CRITERIA.keys()
            or grades.keys() & inapplicable.keys()):
        raise ValueError("Cada criterio requiere un único estado conocido")
    result = []
    for key, (weight, _) in CRITERIA.items():
        value = grades.get(key)
        if value is not None and (type(value) is not int or not 0 <= value <= 5):
            raise ValueError("La nota debe ser un entero entre 0 y 5")
        omitted = None
        if key in inapplicable:
            omitted = text(inapplicable[key], "Explica por qué el criterio no aplica", 500)
        result.append(dict(key=key, weight=weight, grade=value, omitted=omitted))
    return result


def _weighted(criteria):
    """Numerador y denominador enteros. Solo la nota final se redondea."""
    applicable = [item for item in criteria if not item["omitted"]]
    weight = sum(item["weight"] for item in applicable)
    if not applicable or any(item["grade"] is None for item in applicable):
        return dict(weight=weight, weighted_sum=None, total=None, score=None)
    weighted_sum = sum(item["weight"] * item["grade"] for item in applicable)
    total = Decimal(weighted_sum) / weight
    return dict(weight=weight, weighted_sum=weighted_sum, total=total,
                score=total.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def score(grades, *, inapplicable=None):
    """Un dato ausente o None deja la nota pendiente, incluso con otros pesos excluidos."""
    return _weighted(_criteria(grades, inapplicable))["score"]


def _calculation(criteria):
    """Explicar la nota sin sumar puntos redondeados ni puntuar una revisión incompleta."""
    calculation = _weighted(criteria)
    rows = []
    for item in criteria:
        row = dict(item, label=CRITERIA[item["key"]][1], effective=None, points=None)
        if not item["omitted"]:
            row["effective"] = Decimal(item["weight"] * 100) / calculation["weight"]
            if calculation["score"] is not None:
                row["points"] = Decimal(item["weight"] * item["grade"]) / calculation["weight"]
        rows.append(row)
    if calculation["weight"] < 100 and calculation["score"] is not None:
        calculation["terms"] = [(c["grade"], c["weight"]) for c in rows if not c["omitted"]]
    return dict(calculation, criteria=rows)


def _changes(old, current):
    """Comparar la cita directamente con la vigente, incluso si hubo un pendiente intermedio."""
    before = {c["key"]: c for c in old}
    changes = []
    for item in current:
        prior = before[item["key"]]
        if (prior["grade"], prior["omitted"]) != (item["grade"], item["omitted"]):
            changes.append(dict(key=item["key"], label=item["label"], before=prior, after=item))
    return changes


def _shift(old, current):
    """Contrastar dos notas con un denominador común antes de redondear."""
    if old.get("skill") not in SKILLS or old["skill"] != current.get("skill"):
        return [], None
    changes = _changes(old["criteria"], current["criteria"])
    if any(review.get("score") is None or review.get("total") is None for review in (old, current)):
        return changes, None

    def numerator(item):
        return 0 if item["omitted"] else item["grade"] * item["weight"]

    # La diferencia de a/b y c/d se calcula en unidades de 1/(b*d).
    # Si cambia la base, los criterios sin cambio de nota también pesan distinto.
    base = old["weight"] * current["weight"]
    net = current["weighted_sum"] * old["weight"] - old["weighted_sum"] * current["weight"]
    remaining = net
    for change in changes:
        before, after = change["before"], change["after"]
        amount = numerator(after) * old["weight"] - numerator(before) * current["weight"]
        remaining -= amount
        delta = Decimal(amount) / base
        change.update(points_before=0 if before["omitted"] else before["points"],
                      points_after=0 if after["omitted"] else after["points"],
                      delta=delta, magnitude=abs(delta))
    delta = Decimal(net) / base
    redistributed = Decimal(remaining) / base if old["weight"] != current["weight"] else None
    differences = (delta, redistributed, *(c["delta"] for c in changes))
    precision = _precision(old["total"], current["total"], differences)
    return changes, dict(net=delta, magnitude=abs(delta), redistributed=redistributed, precision=precision,
                         spread=abs(redistributed) if redistributed else None,
                         spread_sign=("+" if redistributed > 0 else "−") if redistributed else "")


def _precision(before, after, differences):
    """Evitar ceros aparentes y totales indistinguibles al mostrar la comparación."""
    # Todos los denominadores son enteros <= 100. El menor salto
    # posible es 1/10000. Usar el mismo redondeo que floatformat.
    for digits in (2, 3):
        unit = Decimal(1).scaleb(-digits)
        if any(d and not d.quantize(unit, ROUND_HALF_UP) for d in differences):
            continue
        if before == after or before.quantize(unit, ROUND_HALF_UP) != after.quantize(unit, ROUND_HALF_UP):
            return digits
    return 4


def _target(project, event_id, edition, number, skill):
    """Comprobar el crédito en el servidor antes de aceptar una evaluación.

    La síntesis se puede valorar dentro de la transacción que publica 1.0.
    En 1.1 solo la observación aporta un crédito nuevo al ejemplo.
    """
    from .publicacion import revision, synthesis

    rows = timeline(project.pk, event_id=event_id)
    entry = rows.select_related("event").filter(sequence=number, kind__in=(
        "channel.contribution", "channel.objection", "finding.observation")).first()
    if not entry:
        raise ValueError("Falta el aporte en esta versión de la pregunta")
    revised = revision(project, edition=edition)
    base = revised["previous"] if revised else edition
    article = synthesis(project.pk, base)
    observation = entry.kind == "finding.observation"
    if observation:
        finding = revised and revised.get("finding")
        if not finding or finding["id"] != str(entry.pk) or finding["sequence"] != number:
            raise ValueError("La observación no está citada en esta edición")
    elif not any(c["number"] == number for c in article["credits"]):
        raise ValueError("La entrada no tiene crédito en esta edición")
    if entry.data["source_id"] != article["source"]:
        raise ValueError("La fuente no corresponde a la entrada citada")
    target = dict(project=project.pk, event=event_id, version=entry.event.version,
                  number=number, skill=skill, edition=edition if observation else base,
                  answer="V5" if observation else "V4", source=article["source"])
    return entry, target


def record(project_id, event_id, *, edition, number, skill, session, permission, evidence_for,
           declaration, grades, reason, inapplicable=None, previous=None):
    """Registrar la justificación pública y guardar por separado las comprobaciones internas.

    El anfitrión acredita la sesión, el permiso sobre el aporte concreto y
    las comparaciones de esta versión. No se recibe una nota total ni una
    identidad de autor del cliente. La operación no emite un dictamen.
    """
    text(event_id, "Versión de la pregunta", 128)
    text(edition, "Edición de la publicación", 64)
    text(reason, "Explica públicamente la evaluación", 2000)
    if (type(number) is not int or not 0 < number < 2**63
            or previous is not None and (type(previous) is not int or not 0 < previous < 2**63)):
        raise ValueError("Indica la secuencia del aporte y la última revisión")
    criteria = _criteria(grades, inapplicable)
    with editing(project_id) as project:
        require_active(project.pk)
        if (type(session) is not Session or type(skill) is not str or skill not in SKILLS
                or not session.offers("P30", skill) or session.tokens <= 0
                or not callable(permission) or not callable(evidence_for)
                or permission(project.pk, event_id, session, number, skill) is not True):
            raise PermissionDenied("Falta autorización o competencia para valorar este aporte")
        entry, target = _target(project, event_id, edition, number, skill)
        manifest = digest(encode(target))
        facts, exposure = evidence_for(project.pk, event_id, number, session, manifest)
        rows = timeline(project.pk, event_id=event_id)
        revealed = rows.filter(kind="replication.reveal", actor_id=session.agent_id,
                               sequence__gt=number).exists()
        assessment = review_assessment(
            reviewer=session.agent_id, author=entry.actor_id, requester=None, requester_operator=None,
            manifest_sha256=manifest, evidence=facts, declaration=declaration, prior_exposure=exposure,
            previously_revealed=revealed, registered_founder=FounderEvent.owns_identity(session.agent_id))
        if not assessment["eligible_external"] or entry.actor_id not in assessment["authors"]:
            raise PermissionDenied("Se necesita una revisión independiente del aporte")
        latest = rows.filter(kind=KIND, data__number=number, data__skill=skill).last()
        data = dict(**target, manifest_sha256=manifest, assessment=assessment, criteria=criteria,
                    previous=previous)
        # Un reintento puede llegar antes o después de consultar el comprobante.
        if (latest and latest.actor_id == session.agent_id and latest.reason == reason
                and previous in (latest.data["previous"], latest.sequence)
                and dict(latest.data, previous=previous) == data):
            return latest.sequence
        if previous != (latest.sequence if latest else None):
            raise ValueError("La evaluación cambió. Consulta su última revisión")
        return append(project, event_id, kind=KIND, actor_id=session.agent_id, reason=reason,
                      rule_id="calidad-aporte", rule_version=1, data=data).sequence


def quality(project_id, numbers, *, until=None):
    """Una nota vigente por aporte y competencia al corte, incluso entre ediciones.

    Cada cita conserva su edición y se compara con la vigente en ese
    corte. Las evaluaciones históricas no añaden crédito.
    """
    rows = timeline(project_id, until=until).filter(kind=KIND, data__number__in=set(numbers))
    by_entry = defaultdict(dict)
    for row in rows.order_by("-sequence"):
        data = row.data
        criteria = data["criteria"]
        skill = data["skill"]
        current = by_entry[data["number"]]
        public = dict(sequence=row.sequence, instant=row.occurred_at, version=data["version"],
                      skill=skill, label=SKILLS[skill],
                      reason=row.reason, source=data["source"], edition=data["edition"], answer=data["answer"],
                      **_calculation(criteria))
        if skill in current:
            latest = current[skill]
            public["changes"], public["shift"] = _shift(public, latest)
            latest["history"].append(public)
        else:
            current[skill] = dict(public, history=[])
    return {number: [skills[k] for k in sorted(skills)] for number, skills in by_entry.items()}


def cited_quality(grades, *, cut):
    """Evaluaciones al publicar, con el contraste frente a la lectura actual.

    quality ya ordenó el historial de cada competencia de reciente a
    antiguo y comparó cada corrección con la vigente al corte de lectura.
    """
    cited = []
    for current in grades:
        if current["sequence"] <= cut:
            grade = {k: v for k, v in current.items() if k != "history"}
            grade.update(changes=[], shift=None)
        else:
            grade = next((row for row in current["history"] if row["sequence"] <= cut), None)
            if grade is None:
                continue
        cited.append(dict(grade, current=current["sequence"], corrected=grade["sequence"] != current["sequence"]))
    return cited
