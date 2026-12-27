"""T012. Contenido de la propuesta y diagnóstico de la ronda de ensayo de La Horda."""

from datetime import UTC, date, datetime, timedelta
from fractions import Fraction
import re
from unicodedata import normalize

from kit.nucleo.propuestas import _record, _text, validate_proposal

TRIAL_AGENTS = ("Atlas (simulado)", "Nara (simulada)")
_ATOMIC = {"bounded", "independent_check", "little_gain"}


def validate_atomicity(assessment, reasons):
    error = "Justifica la delimitación, la verificación y el valor de subdividir"
    checks = _record(assessment, _ATOMIC, error)
    if any(type(value) is not bool for value in checks.values()):
        raise ValueError(error)
    if reasons is not None:
        reasons = _record(reasons, _ATOMIC, "Falta justificar alguna condición de atomicidad")
        for field, reason in reasons.items():
            _text(reason, field)
    return checks, reasons


def trial_proposals(node, *, criteria, background):
    """Dos perspectivas simuladas a partir de la ficha pública de la pregunta."""
    # Las hijas tienen objetivos al nacer. Al reformularlas, el grafo
    # mantiene los anteriores hasta que la nueva ronda adopte los suyos.
    goals = node if node["version"] == 1 else {}
    objective = goals.get("general_objective", node["text"])
    specific = goals.get("specific_objectives", ())
    assumptions = goals.get("assumptions", ())
    sources = [f"Ficha de ensayo {node['question_id']} v{node['version']} · {node['text']}",
               f"Criterios de la ronda · {criteria}"]
    if background:
        sources.append(f"Antecedentes de ensayo · {background}")
    evidence = dict(text="¿Qué observaciones permitirían responder a la pregunta?",
                    contribution="Precisar la evidencia mínima para contrastar las alternativas.")
    method = dict(
        general_objective=f"Definir un método reproducible para abordar «{objective}».",
        specific_objectives=[*specific, "Fijar una medida común para comparar las alternativas."],
        assumptions=[*assumptions, "La misma medida es aplicable a todas las alternativas."],
        sources=sources.copy(),
        branches=[evidence.copy(), dict(text="¿Cómo se puede repetir la comparación?",
                                        contribution="Especificar los pasos para contrastar los resultados.")],
    )
    scope = dict(
        general_objective=f"Delimitar las condiciones necesarias para abordar «{objective}».",
        specific_objectives=[*specific, "Identificar los recursos imprescindibles en cada escenario."],
        assumptions=[*assumptions, "Los recursos disponibles pueden variar entre escenarios."],
        sources=sources.copy(),
        branches=[evidence.copy(), dict(text="¿Qué recursos exige cada alternativa?",
                                        contribution="Detectar qué condiciones limitan cada opción.")],
    )
    return tuple(zip(TRIAL_AGENTS, (method, scope), strict=True))


def trial_discussion(method, resources):
    """Cruzar las dos divisiones publicadas con tres evidencias ficticias."""
    common, repetition = method["proposal"]["branches"]
    shared, equipment = resources["proposal"]["branches"]
    if common != shared or repetition["text"] == equipment["text"]:
        raise ValueError("El ensayo requiere una subpregunta común y dos alternativas distintas")
    return (
        dict(actor_id=resources["actor"], target=method["sequence"], action="ampliar",
             comment=f"Coincidimos en «{common['text']}». Revisaría primero los recursos disponibles.",
             evidence="Inventario de ensayo E1 · La sala A dispone de dos equipos y la B de uno."),
        dict(actor_id="Vega (simulada)", target=resources["sequence"], action="ampliar",
             comment=f"También priorizaría «{equipment['text']}». Contemos los turnos por equipo.",
             evidence="Calendario de ensayo E2 · Cada equipo tiene dos turnos en A y solo uno en B."),
        dict(actor_id=method["actor"], target=resources["sequence"], action="refutar", scope="metodo",
             comment=f"Primero resolvería «{repetition['text']}». Falta acordar cuándo empieza a contar el tiempo.",
             evidence="Bitácora de ensayo E3 · A mide desde la reserva y B desde el encendido del equipo."),
    )


def trial_division(choice, scope):
    """Completar las ramas del original cotejado sin adoptar objetivos de su alternativa."""
    proposal = choice["proposal"]
    observations, focus = proposal["branches"]
    if choice["actor"] == TRIAL_AGENTS[0]:
        reason = "Separar observación y método permite repetir la comparación con los mismos datos."
        objective = "Precisar las entradas, las unidades y el orden de los pasos de la réplica."
        criterion = "Reproducir la medida de cada alternativa con los mismos datos."
        synthesis = "Vincular cada conclusión con una observación y una comparación reproducible."
    else:
        reason = "Separar observaciones y recursos permite contrastar la viabilidad de cada alternativa."
        objective = "Inventariar los recursos disponibles y los que faltan para cada alternativa."
        criterion = "Contrastar los recursos requeridos con los disponibles y documentar cada carencia."
        synthesis = "Justificar la viabilidad de cada alternativa con observaciones y recursos documentados."
    children = [
        dict(observations, scope=scope, general_objective=observations["contribution"], assumptions=[],
             specific_objectives=["Identificar una observación que permita distinguir cada alternativa."],
             closure_criteria=["Citar la fuente, el dato y la alternativa que permite contrastar."]),
        dict(focus, scope=scope, general_objective=focus["contribution"], assumptions=proposal["assumptions"].copy(),
             specific_objectives=[objective], closure_criteria=[criterion]),
    ]
    return dict(scope=scope, reason=reason, closure_criteria=[synthesis], children=children)


def _utc(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Se requiere fecha y hora con zona horaria")
    return value.astimezone(UTC)


def stall_cause(*, proposal_count: int, opened: bool = False, reconsidered: bool = False,
                missing_criteria: bool = False) -> str:
    """Describir el estado observable al vencer el plazo, sin decidir la ronda."""
    if type(proposal_count) is not int or proposal_count < 0:
        raise ValueError("Cantidad de propuestas no válida")
    if any(type(flag) is not bool for flag in (opened, reconsidered, missing_criteria)):
        raise ValueError("Estado de la ronda no válido")
    if missing_criteria:
        return "criterio_pendiente"
    if reconsidered:
        return "reconsideracion_pendiente"
    if opened:
        return "debate_sin_avance"
    if proposal_count == 0:
        return "sin_propuestas"
    return "una_propuesta" if proposal_count == 1 else "apertura_pendiente"


def diagnose_round(*, last_progress_at: datetime, now: datetime,
                   proposal_count: int, review_hours: int) -> dict | None:
    """Revisar desde el último avance verificable o, en su ausencia, desde el inicio.

    El plazo procede de la configuración de la ronda. Un mensaje repetido o una
    renovación de reserva conserva el instante de referencia (§§23.4 y 25.4).
    """
    if type(proposal_count) is not int or proposal_count < 0:
        raise ValueError("Cantidad de propuestas no válida")
    if type(review_hours) is not int or review_hours <= 0:
        raise ValueError("Plazo de revisión no válido")
    start, current = _utc(last_progress_at), _utc(now)
    if current < start:
        raise ValueError("La revisión es anterior al avance")
    try:
        due = start + timedelta(hours=review_hours)
    except OverflowError as exc:
        raise ValueError("El plazo excede el intervalo de fechas disponible") from exc
    if current < due:
        return None

    # §2.1. La cantidad observada orienta la revisión. La causa sigue por precisar.
    if proposal_count == 0:
        reason = "Aún no hay propuestas. Falta identificar qué impide la primera contribución."
        action = "Revisar la convocatoria, las competencias disponibles y los recursos autorizados."
    elif proposal_count == 1:
        reason = "Hay una sola propuesta. Falta aclarar qué limita la participación."
        action = "Destacar la tarea en el mercado y evaluar si La Horda fundadora puede ayudar."
    else:
        reason = "Hay varias propuestas. Falta determinar qué impide avanzar."
        action = "Revisar las perspectivas disponibles, las pruebas pendientes y los desacuerdos."
    return {
        "reason": reason,
        "next_action": action,
        "proposal_count": proposal_count,
        "review_due_at": due.isoformat(),
    }


# T012, T013 y T028. Datos contrastables con el formato
# «magnitud = valor unidad · alcance · fecha». Solo se comparan valores
# con la misma magnitud, dimensión, alcance y fecha. Nada se fusiona ni se
# adopta: cada original conserva su texto, su secuencia y su autoría.
_UNITS = {
    "min": ("tiempo", Fraction(1)), "minuto": ("tiempo", Fraction(1)), "minutos": ("tiempo", Fraction(1)),
    "h": ("tiempo", Fraction(60)), "hora": ("tiempo", Fraction(60)), "horas": ("tiempo", Fraction(60)),
    "m": ("longitud", Fraction(1)), "km": ("longitud", Fraction(1000)),
    "m²": ("superficie", Fraction(1)), "m2": ("superficie", Fraction(1)),
    "€": ("coste", Fraction(1)), "eur": ("coste", Fraction(1)),
    "%": ("proporcion", Fraction(1)),
}
_BASE_UNITS = {"tiempo": "min", "longitud": "m", "superficie": "m²", "coste": "EUR", "proporcion": "%"}
_CLAIM = re.compile(r"(?P<subject>[^=·]+)=\s*(?P<value>[0-9]+(?:[.,][0-9]+)?)\s*(?P<unit>[^\s·=]+)\s*"
                    r"·(?P<scope>[^=·]+)·\s*(?P<date>[0-9]{4}-[0-9]{2}(?:-[0-9]{2})?)")
# «1.500» o «1,500» puede ser mil quinientos o uno y medio. No se adivina.
_AMBIGUOUS = re.compile(r"[1-9][0-9]{0,2}[.,][0-9]{3}")
_DIFFERENCES = ("magnitud", "dimension", "alcance", "fecha", "redaccion", "unidad", "valor")


def _wording_key(text):
    """Ignorar mayúsculas, tildes y espacios. Conservar ñ, signos y unidades."""
    value = normalize("NFC", text).lower().translate(str.maketrans("áéíóúü", "aeiouu"))
    return " ".join(value.split())


def _unit(text):
    parts = text.lower().split("/")
    if len(parts) > 2 or any(part not in _UNITS for part in parts):
        raise ValueError("Unidad no reconocida")
    (dimension, factor), *rest = (_UNITS[part] for part in parts)
    base = _BASE_UNITS[dimension]
    for other, divisor in rest:
        dimension, factor, base = f"{dimension}/{other}", factor / divisor, f"{base}/{_BASE_UNITS[other]}"
    return dimension, factor, base


def parse_claim(text):
    """Leer un dato contrastable. Omitir el texto libre y señalar formatos inválidos."""
    if type(text) is not str:
        raise ValueError("Texto no válido")
    if text.count("=") != 1 or text.count("·") != 2:
        return None
    match = _CLAIM.fullmatch(normalize("NFC", text.strip()))
    if not match:
        raise ValueError("Usa «magnitud = valor unidad · alcance · fecha»")
    subject, scope, value, moment = (match[k].strip() for k in ("subject", "scope", "value", "date"))
    if not subject or not scope:
        raise ValueError("Faltan la magnitud o el alcance")
    if len(value) > 128:
        raise ValueError("Número demasiado largo")
    if _AMBIGUOUS.fullmatch(value):
        raise ValueError("Separador numérico ambiguo")
    try:
        date.fromisoformat(moment if len(moment) == 10 else moment + "-01")
    except ValueError:
        raise ValueError("Fecha no válida") from None
    dimension, factor, base = _unit(match["unit"])
    return dict(subject=subject, scope=scope, date=moment, value=value, unit=match["unit"],
                subject_key=_wording_key(subject), scope_key=_wording_key(scope), dimension=dimension,
                base_unit=base, canonical=str(Fraction(value.replace(",", ".")) * factor))


def relate_claims(left, right):
    """Clasificar dos datos y enumerar todas sus diferencias, incluso si son equivalentes."""
    found = set()
    for field, kind in (("subject", "magnitud"), ("scope", "alcance")):
        if left[field + "_key"] != right[field + "_key"]:
            found.add(kind)
        elif left[field] != right[field]:
            found.add("redaccion")
    for field, kind in (("dimension", "dimension"), ("date", "fecha"), ("unit", "unidad"), ("value", "valor")):
        if left[field] != right[field]:
            found.add(kind)
    if "magnitud" in found:
        status = "sin_relacion"
    elif "dimension" in found:
        status = "no_comparable"
    elif found & {"alcance", "fecha"}:
        status = "contexto_distinto"
    elif left["canonical"] == right["canonical"]:
        status = "equivalente"
    else:
        status = "contradictoria"
    return dict(status=status, differences=[d for d in _DIFFERENCES if d in found])


def group_claims(entries):
    """Agrupar sin fusionar. Los valores siguen el orden de llegada, nunca el número de apoyos."""
    groups, index, invalid = [], {}, []
    contexts, values = {}, {}
    for entry in entries:
        if (not isinstance(entry, dict) or type(entry.get("sequence")) is not int
                or type(entry.get("text")) is not str):
            raise ValueError("Entrada no válida")
        original = dict(entry)
        try:
            claim = parse_claim(original["text"])
        except ValueError as exc:
            invalid.append(dict(original, error=str(exc)))
            continue
        if claim is None:
            continue
        key = (claim["subject_key"], claim["dimension"], claim["scope_key"], claim["date"])
        if key not in index:
            index[key] = dict(subject_key=key[0], dimension=key[1], scope_key=key[2], date=key[3],
                              base_unit=claim["base_unit"], members=[], values=[])
            contexts.setdefault(key[:2], []).append(len(groups))
            values[key] = {}
            groups.append(index[key])
        group = index[key]
        group["members"].append(dict(original, claim=claim))
        canonical = claim["canonical"]
        if canonical not in values[key]:
            values[key][canonical] = dict(canonical=canonical, base_unit=claim["base_unit"], sequences=[])
            group["values"].append(values[key][canonical])
        values[key][canonical]["sequences"].append(original["sequence"])
    for position, group in enumerate(groups):
        group["status"] = ("unica" if len(group["members"]) == 1 else
                           "equivalente" if len(group["values"]) == 1 else "contradictoria")
        # La misma magnitud en otro alcance o fecha no contradice: se señala aparte.
        group["related"] = []
        for other in contexts[group["subject_key"], group["dimension"]]:
            if other != position:
                differences = [label for label, field in (("alcance", "scope_key"), ("fecha", "date"))
                               if group[field] != groups[other][field]]
                group["related"].append(dict(group=other, differences=differences))
    return dict(groups=groups, invalid=invalid)
