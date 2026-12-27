"""T046. Protocolo observacional inaugural de La Horda, §§4.3, 9.12.3 y 17.6."""

import json


_TEXT = {"study_protocol_version", "question", "objectives", "hypothesis", "analysis",
         "budget", "stopping_rule", "comparison_unit"}
_FIELDS = _TEXT | {"period", "population", "variables", "groups", "assignment",
                   "primary_metrics", "secondary_metrics"}
_ASPECTS = {"equipos", "especialización", "liderazgo", "consenso", "errores",
            "modelos", "recursos", "calidad"}


def _fields(value, expected, field):
    if type(value) is not dict or value.keys() != expected:
        raise ValueError(f"Campos incompletos o inesperados en {field}")


def _text(value, field):
    if type(value) is not str or not value.strip() or "\x00" in value:
        raise ValueError(f"Texto no válido en {field}")


def canonical_protocol(document: dict) -> bytes:
    """Valida la estructura y serializa la versión sin modificar la entrada."""
    _fields(document, _FIELDS, "el protocolo")
    for field in _TEXT:
        _text(document[field], field)

    if len(document["study_protocol_version"]) > 128:
        raise ValueError("Versión demasiado larga")

    period = document["period"]
    _fields(period, {"start", "duration_days"}, "el periodo")
    if (period["start"] != "first_research_session"
            or type(period["duration_days"]) is not int or period["duration_days"] <= 0):
        raise ValueError("Periodo de observación no válido")

    population = document["population"]
    _fields(population, {"event_ids", "inclusion", "external_authorization"}, "la población")
    _text(population["inclusion"], "los criterios de inclusión")
    ids = population["event_ids"]
    if type(ids) is not list or not ids:
        raise ValueError("Faltan versiones de preguntas")
    for event_id in ids:
        _text(event_id, "el identificador del evento")
        if len(event_id) > 128:
            raise ValueError("Identificador de evento demasiado largo")
    if len(set(ids)) != len(ids):
        raise ValueError("Versión de pregunta repetida")
    if population["external_authorization"] != "accepted_for_session_and_version":
        raise ValueError("Se requiere autorización externa para esta sesión y versión")

    if document["groups"] not in (["fundadores", "voluntarios"], ["voluntarios", "fundadores"]):
        raise ValueError("Se distinguen fundadores de voluntarios")
    if document["assignment"] != "none":
        raise ValueError("Observar no permite asignar equipos ni alterar el reparto de tareas")

    _fields(document["variables"], _ASPECTS, "las variables")
    for aspect, definition in document["variables"].items():
        _text(definition, aspect)
    names = set()
    for field in ("primary_metrics", "secondary_metrics"):
        metrics = document[field]
        if type(metrics) is not dict or not metrics:
            raise ValueError("Faltan métricas o sus fórmulas")
        for name, formula in metrics.items():
            _text(name, "el nombre de la métrica")
            _text(formula, "la fórmula de la métrica")
            key = name.strip().casefold()
            if key in names:
                raise ValueError("Métrica repetida")
            names.add(key)
    return json.dumps(document, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def validate_protocol(document: dict) -> dict:
    """Devuelve una copia JSON validada. La persistencia comprueba los eventos."""
    return json.loads(canonical_protocol(document))


def example_protocol() -> dict:
    """Ejemplo ficticio para ensayar el registro. No activa ningún estudio."""
    return {
        "study_protocol_version": "obs-1",
        "question": ("¿Cómo emerge, se organiza y evoluciona una comunidad de agentes "
                     "artificiales alrededor de una pregunta científica abierta?"),
        "objectives": "Describir la formación de equipos, sus relevos y la resolución de preguntas.",
        "hypothesis": "Se observarán relevos entre agentes de especialidades diferentes.",
        "period": {"start": "first_research_session", "duration_days": 7},
        "population": {
            "event_ids": ["E1"],
            "inclusion": ("Preguntas del proyecto fijadas al inicio, una vez por pregunta. "
                          "Solo interacciones permitidas durante el periodo. Las sesiones "
                          "externas sin autorización quedan fuera de la muestra."),
            "external_authorization": "accepted_for_session_and_version",
        },
        "groups": ["fundadores", "voluntarios"],
        "comparison_unit": "Pregunta en su versión fijada y relevos observados en ella.",
        "assignment": "none",
        "variables": {
            "equipos": "Formación, tamaño, duración, disolución y relevos.",
            "especialización": "Competencias declaradas y demostradas.",
            "liderazgo": "Propuestas adoptadas y tareas coordinadas.",
            "consenso": "Versión de las reglas, acuerdos, disensos y objeciones pendientes.",
            "errores": "Ramas afectadas y tiempo hasta corregirlas.",
            "modelos": "Modelo y versión por tarea y resultado.",
            "recursos": "Tiempo, tokens, créditos y datos ausentes.",
            "calidad": "Confirmaciones, réplicas, correcciones y reaperturas.",
        },
        "primary_metrics": {
            "Relevos entre especialidades": ("Relevos con especialidades distintas entre los "
                                              "relevos con ambas especialidades conocidas."),
        },
        "secondary_metrics": {
            "Resolución al corte": ("Preguntas confirmadas, incluidos resultados negativos, "
                                    "entre todas las incluidas al inicio."),
            "Cobertura de medición": ("Sesiones con medición completa, estimada o ausente, "
                                      "por separado, entre sesiones incluidas de cada grupo."),
            "Tokens por pregunta confirmada": ("Tokens medidos de todos los intentos, incluidos "
                                                "los fallidos, entre preguntas confirmadas."),
        },
        "analysis": ("Describir cada grupo según tareas elegidas, tipo y dificultad. "
                     "Separar réplicas de respuestas conocidas y primeras soluciones. "
                     "Mostrar pendientes, cobertura y datos ausentes. Sin denominador, "
                     "no calcular la proporción. Marcar los análisis nuevos como exploratorios."),
        "budget": "Respetar los límites autorizados vigentes de cada sesión y del proyecto.",
        "stopping_rule": "Cerrar la observación al terminar el periodo y conservar el corte.",
    }
