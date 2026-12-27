"""Contratos de entrega y pruebas exigidas al revisar el contenido de cada versión."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from fractions import Fraction
import re
from urllib.parse import urlsplit

from django.utils.text import normalize_newlines


DOCUMENT_ERROR = ("Escribe el enlace al documento con https:// o http://, sin espacios ni credenciales. "
                  "Máximo 2000 caracteres.")


def document_url(citation):
    """Reconocer enlaces web sin abrirlos. El revisor comprueba el acceso y el contenido."""
    if not isinstance(citation, str) or len(citation) > 2000:
        return None
    value = citation.strip()
    if not value.isprintable() or any(c.isspace() or c in '\\<>"' for c in value):
        return None
    try:
        link = urlsplit(value)
        if (link.scheme not in ("http", "https") or not link.hostname or link.username is not None
                or link.port == 0 or link.netloc.endswith(":")):
            return None
        # urlsplit valida los literales entre corchetes. Revisar también las
        # etiquetas del dominio y conservar intactas las consultas y anclas.
        if not link.netloc.startswith("["):
            host = link.hostname.encode("idna").decode("ascii").removesuffix(".")
            labels = host.split(".")
            if len(labels) < 2 or len(host) > 253 or not all(
                re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
                for label in labels
            ):
                return None
            if labels[-1].isdigit() and not (
                len(labels) == 4 and all(s.isdigit() and int(s) <= 255 for s in labels)
            ):
                return None
    except ValueError:
        return None
    return value


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    example: str
    kind: str = "text"
    choices: tuple = ()
    shift_only: bool = False
    hour_example: str = ""
    hourly_error = "Deja este campo vacío si se cobra por hora."

    @property
    def example_label(self):
        return self.display(self.example)

    @property
    def limit(self):
        if self.kind == "document":
            return 2000
        return 600 if self.kind == "text" else 32

    @property
    def missing(self):
        return _MISSING[self.name]

    def display(self, value):
        return dict(self.choices).get(value, value)


@dataclass(frozen=True)
class Form:
    skill: str
    category: str
    title: str
    citation: str
    instructions: str
    fields: tuple[Field, ...]
    criteria: tuple[str, ...]
    introduction: str = ""


_ORIGIN = Field("origin", "Procedencia o entidad emisora", "Oficina del campus")
_VALIDITY = Field("validity", "Periodo de vigencia", "Del 1 de enero al 31 de diciembre de 2030")
_UNIT = Field("unit", "Símbolo de la unidad", "s", "unit")
DETAIL = Field("detail", "Aclaración solicitada", "")
DOCUMENT = Field("document", "Enlace corregido al documento", "", "document")

_FORMS = {
    "document-v1": Form(
        "document_review", "datos", "Información documental", "https://campus.example.org/calendario/anexo-2.pdf#page=3",
        "Transcribe el dato y su periodo de aplicación. Incluye la unidad original si hay una cantidad.",
        (_ORIGIN, Field("validity", "Periodo de vigencia", "Curso de 2029"),
         Field("information", "Dato solicitado", "De lunes a viernes, en turnos de 2 horas.")),
        ("La referencia permite localizar el documento y comprobar quién lo emitió.",
         "El dato se aplica al periodo solicitado. Si la fecha es ambigua, hará falta precisarla."),
    ),
    "quote-v1": Form(
        "cost_analysis", "datos", "Cotización", "https://campus.example.org/cotizaciones/C-17.pdf",
        "Escribe la fecha de emisión en formato AAAA-MM-DD, el importe en decimal y la moneda en tres "
        "letras mayúsculas. Solo si se cobra por turno, indica su duración en horas y la regla de cobro.",
        (_ORIGIN, Field("issued_on", "Fecha de emisión (AAAA-MM-DD)", "2030-01-15", "date"),
         _VALIDITY, Field("amount", "Importe por unidad de cobro", "30,00", "amount", hour_example="15,00"),
         Field("currency", "Moneda", "EUR", "currency"),
         Field("billing_unit", "Unidad de cobro", "shift", "choice", (("hour", "Hora"), ("shift", "Turno")),
               hour_example="hour"),
         Field("duration", "Duración del turno en horas", "2", "positive", shift_only=True),
         Field("billing_rule", "Cómo se cobra una hora o una fracción",
               "Se puede reservar una hora por 15 EUR. Se cobra cada hora iniciada.", shift_only=True),
         Field("services", "Servicios incluidos", "Limpieza de la sala.")),
        ("La cotización fechada identifica la sala, la vigencia y los servicios.",
         "Se puede comprobar el coste de una hora en la moneda indicada. Si hay turnos, "
         "hay que precisar si se puede reservar una sola hora y cuánto se cobra."),
        introduction="Indica la fecha, la moneda y el precio por hora o por turno tal como figura en la "
                     "cotización. Si se cobra por turno, indica cuánto dura, si se puede reservar una sola "
                     "hora y cuánto cuesta hacerlo.",
    ),
    "experiment-v1": Form(
        "experimental_review", "experimento", "Experimento", "https://campus.example.org/ensayos/E-8.pdf#tabla-2",
        "Indica el resultado en decimal y la unidad por separado. Describe en texto cómo se obtuvo.",
        (Field("result", "Resultado observado", "4,2", "decimal"), _UNIT,
         Field("conditions", "Método y condiciones", "Promedio de tres pruebas con la sala vacía.")),
        ("La referencia contiene las observaciones y permite repetir el ensayo en las mismas condiciones.",
         "El resultado se puede contrastar con el registro. Sin la unidad no se puede comparar."),
    ),
    "measurement-v1": Form(
        "measurement_review", "instrumento", "Instrumentación especializada",
        "https://campus.example.org/mediciones/M-3.csv",
        "Escribe la lectura y la precisión como decimales en la misma unidad. La precisión debe ser positiva.",
        (Field("instrument", "Instrumento utilizado", "Medidor digital M-2"),
         Field("measurement", "Medición", "12,35", "decimal"), _UNIT,
         Field("precision", "Precisión (±)", "0,01", "positive")),
        ("La referencia identifica el equipo y respalda la lectura y su unidad.",
         "La precisión permite distinguir la diferencia buscada. Una lectura sin margen de error es insuficiente."),
    ),
    "calculation-v1": Form(
        "computational_review", "datos", "Cálculo de una media", "https://campus.example.org/tiempos.csv",
        "Transcribe los dos valores originales y su media exacta en la misma unidad. "
        "Usa decimales sin redondear.",
        (Field("first", "Primer valor", "2", "decimal"),
         Field("second", "Segundo valor", "5", "decimal"), _UNIT,
         Field("result", "Media declarada", "3,5", "decimal")),
        ("La fuente permite localizar los dos valores y comprobar su unidad.",
         "Un especialista debe reproducir la media antes de contrastarla con el resultado declarado."),
    ),
    "decision-v1": Form(
        "decision_review", "decisión", "Decisión humana", "https://campus.example.org/actas/A-4.pdf#punto-2",
        "Compara las opciones en texto y justifica la elegida. Conserva las unidades de cualquier cifra citada.",
        (Field("alternatives", "Alternativas", "Reservar por hora o por turno."),
         Field("background", "Antecedentes de la decisión", "El grupo solo necesita una hora."),
         Field("choice", "Elección y motivo", "Por hora, para evitar pagar tiempo sin uso."),
         Field("consequences", "Consecuencias", "Se libera la sala antes, pero hay que reservar otra vez para ampliar.")),
        ("La opción elegida figura entre las alternativas y concuerda con los antecedentes de la referencia.",
         "Se explican los efectos de la elección. Una preferencia sin motivo requiere aclaración."),
    ),
    "review-v1": Form(
        "scientific_review", "revisión", "Revisión científica", "https://campus.example.org/revisiones/R-2.pdf",
        "Cita las evidencias y explica tu evaluación en texto. Mantén las unidades originales al comparar cifras.",
        (Field("scope", "Alcance de la revisión", "Tiempo medio de espera en las tres pruebas de E-8."),
         Field("criteria", "Criterios de evaluación", "Recalcular la media con todos los tiempos en segundos."),
         Field("verdict", "Conclusión de la revisión", "supports", "choice",
               (("supports", "La evidencia respalda la afirmación"), ("disputes", "La evidencia la contradice"),
                ("inconclusive", "La evidencia es insuficiente"))),
         Field("assessment", "Justificación y límites", "La media coincide con 4,2 s. Solo se probó con la sala vacía.")),
        ("Se pueden localizar las evidencias y repetir la comparación dentro del alcance declarado.",
         "La conclusión se deriva de los criterios y reconoce los límites. Sin justificación hará falta una aclaración."),
    ),
}

# Las solicitudes sin form_id ya existían antes de poder elegir una versión.
# Mantener su correspondencia aunque cambie la opción para nuevas solicitudes.
_LEGACY = {
    "datos": "document-v1", "experimento": "experiment-v1", "instrumento": "measurement-v1",
    "decisión": "decision-v1", "revisión": "review-v1",
}
_DEFAULTS = _LEGACY.copy()


def _unit(value):
    return (isinstance(value, str) and len(value) <= _UNIT.limit and
            re.fullmatch(r"[a-zA-ZµμΩ°%][a-zA-ZµμΩ°%0-9²³·/^-]*", value))


def request_form(category, form_id=None, unit=None):
    """Fijar el formato en la solicitud, nunca a partir del identificador H04 ni del POST."""
    if not isinstance(category, str) or category not in _DEFAULTS:
        raise ValueError("Categoría de intervención inválida")
    if form_id is None:
        form_id = _DEFAULTS[category]
    settings = {"form_id": form_id}
    if unit is not None:
        settings["unit"] = unit
    if form_for(dict(category=category, **settings)) is None:
        raise ValueError("Formulario o unidad incompatible con la solicitud")
    return settings


def form_for(data):
    """Una versión explícita desconocida nunca se sustituye por la predeterminada."""
    category = data.get("category")
    if not isinstance(category, str):
        return None
    form_id = data.get("form_id", _LEGACY.get(category))
    form = _FORMS.get(form_id) if isinstance(form_id, str) else None
    if not form or form.category != category:
        return None
    if "unit" in data and (_UNIT not in form.fields or not _unit(data["unit"])):
        return None
    return form


class AnswerError(ValueError):
    def __init__(self, errors):
        self.errors = errors
        super().__init__("Revisa los campos señalados.")


def _format_error(field, value, unit):
    if field.kind == "document" and not document_url(value):
        return DOCUMENT_ERROR
    if field.kind == "choice" and value not in dict(field.choices):
        return "Elige una de las opciones disponibles."
    if field.kind == "date":
        try:
            if date.fromisoformat(value).isoformat() != value:
                raise ValueError
        except ValueError:
            return "Escribe una fecha válida con el formato AAAA-MM-DD."
    if field.kind == "currency" and not re.fullmatch("[A-Z]{3}", value):
        return "Usa tres letras mayúsculas para la moneda."
    if field.kind == "unit":
        if not _unit(value):
            return "Escribe el símbolo de la unidad sin espacios."
        if unit and value != unit:
            return "Usa la unidad que pide la solicitud."
    if field.kind in ("decimal", "positive", "amount"):
        if not re.fullmatch(r"-?[0-9]+(?:[.,][0-9]+)?", value):
            return "Escribe un número sin separadores de miles. Puedes usar coma o punto decimal."
        number = Decimal(value.replace(",", "."))
        if field.kind == "positive" and number <= 0:
            return "Escribe un número mayor que cero."
        if field.kind == "amount" and number < 0:
            return "El importe no puede ser negativo."


def _clean_fields(fields, answers):
    if not isinstance(answers, dict):
        raise AnswerError({"form": "Hay campos que no corresponden a esta solicitud."})
    clean, errors = {}, {}
    if answers.keys() - {field.name for field in fields}:
        errors["form"] = "Hay campos que no corresponden a esta solicitud."
    for field in fields:
        value = answers.get(field.name, "")
        if isinstance(value, str):
            value = normalize_newlines(value)
        if not isinstance(value, str) or "\0" in value or len(value) > field.limit:
            errors[field.name] = "Revisa la longitud y envía un único valor para este campo."
        elif value.strip():
            clean[field.name] = value.strip()
    return clean, errors


# El mismo aviso sirve para el formulario y la petición de aclaración.
_MISSING = {
    "origin": "Indica quién emitió el documento.",
    "validity": "Indica el periodo de vigencia del documento.",
    "information": "Transcribe el dato solicitado con su unidad, si corresponde.",
    "issued_on": "Indica la fecha de emisión en formato AAAA-MM-DD.",
    "amount": "Indica el importe para la unidad de cobro elegida.",
    "currency": "Escribe las tres letras de la moneda, por ejemplo EUR.",
    "billing_unit": "Elige si se cobra por hora o por turno.",
    "duration": "Indica cuántas horas dura el turno.",
    "billing_rule": "Aclara si se puede reservar una sola hora y cuánto cuesta.",
    "services": "Indica qué servicios incluye el precio o si no incluye ninguno.",
    "result": "Escribe el resultado en la unidad solicitada.",
    "unit": "Indica el símbolo de la unidad utilizada.",
    "conditions": "Describe el método y las condiciones del ensayo.",
    "instrument": "Identifica el instrumento utilizado.",
    "measurement": "Indica el valor obtenido en la medición.",
    "precision": "Indica la precisión en la misma unidad que la medición.",
    "first": "Escribe el primer valor de la fuente.",
    "second": "Escribe el segundo valor de la fuente.",
    "alternatives": "Describe las alternativas consideradas.",
    "background": "Explica qué antecedentes se tuvieron en cuenta.",
    "choice": "Indica la alternativa elegida y el motivo.",
    "consequences": "Explica las consecuencias de la decisión.",
    "scope": "Indica qué se revisó y con qué alcance.",
    "criteria": "Describe los criterios que usaste para evaluar la evidencia.",
    "verdict": "Selecciona una conclusión de la revisión.",
    "assessment": "Explica qué respalda la conclusión y cuáles son sus límites.",
    "detail": "Responde a la aclaración solicitada.",
    "document": DOCUMENT_ERROR,
}


def validate_answers(data, answers, *, recorded=None):
    """Normalizar sin redondear y devolver juntos los errores que se pueden corregir."""
    form = form_for(data)
    if form is None:
        raise AnswerError({"form": "Esta versión del formulario no está disponible."})
    clean, errors = _clean_fields(form.fields, answers)

    # Resolver condiciones tras leer todos los campos, en cualquier orden.
    billing = clean.get("billing_unit")
    for field in form.fields:
        if field.name in errors:
            continue
        value = clean.get(field.name)
        if not value:
            if not field.shift_only or billing == "shift":
                errors[field.name] = field.missing
            continue
        # Una tarifa por hora antigua pudo incluir estos campos. Conservar
        # su comprobante solo si se repite íntegra la respuesta registrada.
        if field.shift_only and billing == "hour" and clean != recorded:
            errors[field.name] = field.hourly_error
            continue
        error = _format_error(field, value, data.get("unit"))
        if error:
            errors[field.name] = error
    if errors:
        raise AnswerError(errors)
    return clean


def clarified_answers(data, recorded, changes):
    """Proyectar una aclaración sin modificar la respuesta ni revivir datos de un turno anterior."""
    form = form_for(data)
    if form is None:
        return None
    combined = recorded | changes
    if combined.get("billing_unit") != recorded.get("billing_unit") and "amount" not in changes:
        # Se admite una aclaración parcial. La validación exigirá el precio
        # de la unidad nueva aunque consten la duración y la regla de cobro.
        combined.pop("amount", None)
    if recorded.get("billing_unit") == "hour":
        # Un comprobante horario heredado pudo conservar campos de turno inactivos.
        for field in form.fields:
            if field.shift_only and field.name not in changes:
                combined.pop(field.name, None)
    # El detalle y el enlace corregido quedan fuera de los datos de la respuesta.
    return {field.name: combined[field.name] for field in form.fields
            if field.name in combined and (not field.shift_only or combined.get("billing_unit") == "shift")}


def requested_fields(data, names):
    """Recuperar los campos fijados por la revisión, incluso en una aclaración ya contestada."""
    form = form_for(data)
    if not form:
        raise AnswerError({"form": "Esta versión del formulario no está disponible."})
    if names is None:
        return (DETAIL,)
    # El enlace solo se pide por separado, sin admitir cambios en la cita original.
    if data.get("public") is True and names == ["document"]:
        return (DOCUMENT,)
    if (not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names)
            or len(names) != len(set(names))):
        raise ValueError("Indica los campos que necesitan una aclaración.")
    fields = tuple(f for f in form.fields if f.name in names)
    if len(fields) != len(names):
        raise ValueError("El dato no corresponde a esta respuesta.")
    return fields


def clarification_fields(data, recorded, names):
    """La unidad vigente rige salvo que se pida confirmarla en la misma aclaración."""
    fields = requested_fields(data, names)
    if (any(f.shift_only for f in fields) and "billing_unit" not in names
            and (not isinstance(recorded, dict) or recorded.get("billing_unit") != "shift")):
        raise ValueError("El dato no corresponde a esta respuesta.")
    return fields


def validate_clarification(fields, answers, unit=None):
    """Aplicar el formato original solo a los campos solicitados en esta revisión."""
    clean, errors = _clean_fields(fields, answers)
    for field in fields:
        if field.name in errors:
            continue
        value = clean.get(field.name)
        if field.shift_only and clean.get("billing_unit") == "hour":
            if value:
                errors[field.name] = field.hourly_error
            continue
        error = _format_error(field, value, unit) if value else field.missing
        if error:
            errors[field.name] = error
    if errors:
        raise AnswerError(errors)
    return clean


def same_clarification(fields, saved, clean):
    """Una misma cantidad con coma o punto recupera la primera grafía del autor."""
    if saved.keys() != clean.keys():
        return False
    for field in fields:
        if field.name not in clean:
            continue
        before, after = saved[field.name], clean[field.name]
        if field.kind in ("decimal", "positive", "amount"):
            if Decimal(before.replace(",", ".")) != Decimal(after.replace(",", ".")):
                return False
        elif before != after:
            return False
    return True


def excerpt_discrepancies(fields, answers, passage, values):
    """Cotejar el extracto público con la versión pendiente. Nunca interpretar el motivo de revisión."""
    passage = normalize_newlines(passage or "")
    requested = {field.name: field for field in fields}
    if values is None:
        # Las peticiones anteriores no señalaban el dato. Admitir solo una duración
        # explícita de turno en horas, nunca una cifra suelta, una tarifa o un intervalo.
        if "duration" not in requested or answers.get("billing_unit") != "shift" or not answers.get("duration"):
            return {}
        if len(re.findall(r"\d\s*(?:horas?|hours?|h)\b", passage, re.I)) != 1:
            return {}
        # Exigir que termine la duración. «2 horas y media» no acredita una lectura de 2.
        match = re.search(r"(?:^|[.;\n])\s*(?:(?:(?:el|cada) )?turno(?: completo)? (?:de|dura)"
                          r"|(?:full )?session of|each session lasts)\s+"
                          r"([0-9]+(?:[.,][0-9]+)?)\s*(?:horas?|hours?|h)\b"
                          r"(?=[ \t]*(?:[.;\n]|$|(?:por|cuesta|for|at)\s+[0-9]))", passage, re.I)
        if not match:
            return {}
        values = {"duration": match[1]}
    if type(values) is not dict or not values:
        raise ValueError("Indica el dato del extracto para cada discrepancia.")
    result = {}
    for name, observed in values.items():
        field = requested.get(name)
        declared = answers.get(name)
        if (not field or field.choices or field.kind == "document" or not declared
                or type(observed) is not str or observed != observed.strip() or observed not in passage):
            raise ValueError("Comprueba el campo pendiente y el dato del extracto.")
        before = validate_clarification((field,), {name: declared})
        after = validate_clarification((field,), {name: observed})
        if same_clarification((field,), before, after):
            raise ValueError("El dato coincide con el declarado.")
        if field.kind in ("positive", "decimal", "amount"):
            # «5» no es una segunda lectura válida de «2,5» ni de «-5».
            literal = rf"(?<![\w+\-])(?<!\d[.,]){re.escape(observed)}(?!\w|[.,]\d)"
            if not re.search(literal, passage):
                raise ValueError("Indica la cifra completa del extracto.")
        result[name] = dict(declared=declared, observed=observed)
    return result


def review_mode(data):
    """El encargo original determina el control, incluso si no se solicitan usos."""
    form = form_for(data)
    if not form:
        raise ValueError("No se puede comprobar esta versión del formulario.")
    if data.get("form_id") == "calculation-v1":
        return "reproduce"
    if form.category in ("experimento", "instrumento"):
        return "contrast"
    if form.category == "decisión":
        return "human"
    return "document"


def review_stage(data, opinions):
    """Decidir el trabajo pendiente para una versión sin votar el cierre de la pregunta."""
    if data.get("category") == "decisión":
        return "intervention"
    if opinions:
        return opinions[-1].data["stage"]
    if data.get("form_id") == "calculation-v1":
        return "reproduce"
    if data.get("category") in ("experimento", "instrumento"):
        return "contrast"
    return "review"


REVIEW_LABELS = {
    "review": "En espera de verificación",
    "contrast": "Contraste experimental pendiente",
    "reproduce": "Reproducción y verificación pendientes",
    "peer": "Falta una segunda revisión independiente",
    "debate": "Discrepancia en deliberación",
    "intervention": "Se necesita intervención humana",
    "validated": "Insumo validado",
}


def disputed(opinions):
    """La primera objeción ya es decisiva aunque aún falte una segunda revisión."""
    return any(item.data["dispute"] for item in opinions)


def next_stage(data, opinions, dispute):
    # Una objeción requiere deliberación y un nuevo contraste. Otra opinión
    # favorable no borra la discrepancia ni la resuelve por mayoría.
    if review_stage(data, opinions) == "intervention":
        raise ValueError("Esta revisión requiere intervención humana.")
    if data.get("high_impact_reason") and not opinions:
        return "peer"
    if opinions and opinions[-1].data["stage"] == "debate":
        return "intervention"
    if dispute or disputed(opinions):
        return "debate"
    return "validated"


def _number(value):
    if (type(value) is not str or len(value) > 32
            or not re.fullmatch(r"-?[0-9]+(?:[.,][0-9]+)?", value)):
        raise ValueError("Falta un valor decimal para el contraste.")
    return Fraction(Decimal(value.replace(",", ".")))


def check_mean(inputs, value):
    """Comparación exacta, sin redondeo dependiente del contexto decimal."""
    if 2 * _number(value) != _number(inputs["first"]) + _number(inputs["second"]):
        raise ValueError("El recálculo no reproduce la media de las dos entradas.")


def _private_reading(original, excerpts):
    """En texto libre, el especialista identifica una sola lectura literal con su unidad."""
    readings = []
    for quote in excerpts:
        if not isinstance(quote, str) or not quote.strip() or quote not in original:
            raise ValueError("El pasaje no pertenece a la respuesta que se contrasta.")
        match = re.fullmatch(r"(-?[0-9]+(?:[.,][0-9]+)?)\s+(\S+)", quote)
        if match and _unit(match[2]) and re.search(
                r"(?<![\w.,+\-])" + re.escape(quote) + r"(?![\wµμΩ°%²³·/^\-])", original):
            readings.append((_number(match[1]), match[2]))
    if len(readings) != 1:
        raise ValueError("Cita la lectura original con su unidad en uno de los pasajes.")
    return readings[0]


def checked_contrast(data, answers, contrast, originals, *, dispute, excerpts=()):
    """El especialista documenta su lectura independiente del registro experimental."""
    def normalized(reference):
        return " ".join(reference.casefold().split())

    if (type(contrast) is not dict or contrast.keys() != {"reference", "value", "unit"}
            or type(contrast["reference"]) is not str or not contrast["reference"].strip()
            or len(contrast["reference"]) > 600 or "\0" in contrast["reference"]
            or normalized(contrast["reference"]) in {normalized(s) for s in originals}
            or not _unit(contrast["unit"])):
        raise ValueError("Falta la referencia independiente, la lectura o la unidad.")
    value = _number(contrast["value"])
    if answers:
        field = "measurement" if data["category"] == "instrumento" else "result"
        claimed, unit = _number(answers.get(field)), answers.get("unit")
    elif data.get("public") is False and originals:
        claimed, unit = _private_reading(originals[0], excerpts)
    else:
        raise ValueError("Falta una lectura original que se pueda contrastar.")
    if contrast["unit"] != unit or unit != data.get("unit", unit):
        raise ValueError("Las unidades del contraste no coinciden.")
    if value != claimed and not dispute:
        raise ValueError("El contraste discrepa del resultado declarado.")
    return contrast.copy()


def source_checks(form, original, excerpts, *, required):
    """Un pasaje literal por criterio. Su pertinencia la justifica el especialista."""
    if excerpts is None and not required:
        return []
    if (type(excerpts) is not tuple or len(excerpts) != len(form.criteria)
            or any(type(quote) is not str or not quote.strip() or quote not in original for quote in excerpts)):
        raise ValueError("Cita un pasaje de la fuente original por cada criterio.")
    return [dict(criterion=criterion, excerpt=quote)
            for criterion, quote in zip(form.criteria, excerpts, strict=True)]
