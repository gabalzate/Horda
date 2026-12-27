"""Forma común de los originales privados de O07, independiente de Django."""


def _text(value, field):
    if type(value) is not str or not value.strip() or "\0" in value:
        raise ValueError(f"Texto no válido en {field}")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(f"Texto no válido en {field}") from None


def _record(data, fields, error, *, optional=()):
    if type(data) is not dict:
        raise ValueError(error)
    record = data.copy()
    if record.keys() - optional != fields:
        raise ValueError(error)
    return record


def _activities(value, objective_count):
    """Cada índice se refiere a la copia validada de specific_objectives."""
    if type(value) is not list:
        raise ValueError("Se requiere una lista de actividades")
    result = []
    for item in value.copy():
        activity = _record(item, {"objective_index", "text", "criterion"},
                           "Cada actividad requiere objetivo, texto y criterio")
        index = activity["objective_index"]
        if type(index) is not int or not 0 <= index < objective_count:
            raise ValueError("La actividad requiere un objetivo específico válido")
        _text(activity["text"], "actividad")
        _text(activity["criterion"], "criterio")
        result.append(activity)
    if not result:
        raise ValueError("Se requiere al menos una actividad")
    return result


def validate_proposal(proposal: dict) -> dict:
    """Validar las copias que se entregan a la ronda, sin releer textos ya comprobados."""
    lists = ("specific_objectives", "assumptions", "sources")
    result = _record(proposal, {"general_objective", *lists},
                     "Campos incompletos o inesperados en la propuesta",
                     optional={"branches", "schema_version", "activities"})
    # O07 v1 se conserva tal cual para recuperar los acuses anteriores.
    if "schema_version" in result or "activities" in result:
        version = result.get("schema_version")
        if type(version) is not int or version != 2 or "activities" not in result:
            raise ValueError("O07 requiere schema_version 2 y actividades juntas")
    _text(result["general_objective"], "general_objective")
    for field in lists:
        if type(result[field]) is not list:
            raise ValueError(f"Lista no válida en {field}")
        values = result[field].copy()
        # Las listas vacías permiten declarar que aún no hay fuentes o supuestos.
        if field == "specific_objectives" and not values:
            raise ValueError(f"Lista no válida en {field}")
        for value in values:
            _text(value, field)
        result[field] = values
    if "branches" in result:
        if type(result["branches"]) is not list:
            raise ValueError("Se requiere una lista de subpreguntas propuestas")
        branches = result["branches"].copy()
        result["branches"] = []
        for item in branches:
            branch = _record(item, {"text", "contribution"}, "Cada propuesta debe explicar lo que aportaría la hija")
            _text(branch["text"], "subpregunta")
            _text(branch["contribution"], "aporte")
            result["branches"].append(branch)
    if "activities" in result:
        result["activities"] = _activities(result["activities"], len(result["specific_objectives"]))
    return result


def validate_original(proposal: dict) -> dict:
    """Original nuevo de la ronda: O07 v2 sin objetivos específicos huérfanos.

    validate_proposal sigue aceptando v1 y v2 para leer acuses e históricos.
    """
    result = validate_proposal(proposal)
    if result.get("schema_version") != 2:
        raise ValueError("Un original nuevo requiere O07 schema_version 2")
    covered = {activity["objective_index"] for activity in result["activities"]}
    if covered != set(range(len(result["specific_objectives"]))):
        raise ValueError("Cada objetivo específico requiere al menos una actividad")
    return result


def round_request(body):
    """Fijar destino y contenido antes de entregar la petición al transporte."""
    fields = {"session_id", "question_id", "target_version", "channel_id", "kind",
              "request_id", "reservation_id", "proposal"}
    data = _record(body, fields, "Campos de planificación no válidos")
    if data["kind"] != "round_proposal":
        raise ValueError("Se requiere una propuesta de ronda")
    for key in fields - {"proposal"}:
        _text(data[key], key)
        if len(data[key]) > 128:
            raise ValueError("Identificador demasiado largo")
    data["proposal"] = validate_proposal(data["proposal"])
    return data
