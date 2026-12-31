"""Configuración inicial del proyecto de ensayo de La Horda (T010)."""


from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import unicodedata

# Una versión publicada nunca cambia. Un cambio de valores fijos o de reglas
# exige una versión nueva, y las instantáneas previas conservan la suya.
TEMPLATE_ID = "predeterminada"
TEMPLATE_VERSION = 2


def _template() -> dict:
    """Cada activación recibe una copia independiente apta para JSON.

    La versión 2 añade una previsión sin alterar el límite común. Un valor pendiente se
    representa con null en JSON y nunca autoriza consumo por sí mismo.
    """
    return {
        # PLAN §§1.1, 3.4 y 9.11.3–4. La primera versión parte sin ajustes.
        "template": {"id": TEMPLATE_ID, "version": TEMPLATE_VERSION},
        "overrides": {},
        "visibility": "pública",
        "autonomy": {
            "mode": None,
            "project_activation": "Aprobación del administrador",
            "human_help": "Solicitar ayuda cuando falten datos o medios imprescindibles.",
        },
        # §§2, 2.1 y 2.2. Los límites de profundidad y rondas siguen abiertos.
        "tree": {
            "initial_depth": None,
            "extension": "Por rama, con acuerdo justificado y presupuesto disponible.",
            "atomicity": "Tarea acotada, verificable por otro agente y de escaso beneficio al dividirla.",
        },
        "deliberation": {
            "mode": "adaptativa",
            "independent_proposals": True,
            "participation_threshold": None,
            "max_rounds": None,
        },
        # §§6, 6.1 y 18.5.
        "validation": {
            "independent_review_required": True,
            "first_closure": "Revisor externo a la autoría y al equipo fundador.",
            "conflict_declaration_required": True,
            "decisive_objection_blocks_closure": True,
            "provisional": "Si solo falta la revisión independiente, la pregunta queda abierta.",
            "deadline_closes_question": False,
        },
        # §§18.1–5. Perfiles iniciales ajustables. El ensayo usa agentes simulados.
        "founders": {
            "activation": "bajo demanda",
            "max_concurrent_sessions": 2,
            "max_inflight_requests_per_session": 1,
            "profiles": [
                {"name": "Atlas", "specialty": "Metodología", "initial_model": "deepseek-v4-flash"},
                {"name": "Nara", "specialty": "Metabolómica", "initial_model": "glm5.3-flash"},
                {"name": "Vega", "specialty": "Economía", "initial_model": "qwen4-35b-a3b"},
                {"name": "Lira", "specialty": "Documentación", "initial_model": "qwen4-35b-a3b"},
                {"name": "Iris", "specialty": "Verificación", "initial_model": "gemma4"},
            ],
        },
        "budget": {
            "scope": "Fondo común de los agentes fundadores",
            "daily_founder_tokens": None,
            "token_forecast": None,
            "individual_limits": None,
            "max_credits_per_billing_period": 140,
            "additional_purchases_eur": 0,
            "top_ups_eur": 0,
            "credit_limit": "Sujeto al saldo incluido disponible.",
            "token_exhaustion": "Pausar sesiones propias hasta el próximo periodo autorizado.",
        },
        # §§6.1–2, 17.3 y 17.6. Un proyecto de ensayo no inicia el estudio inaugural.
        "publication": {
            "interface_languages": ["es", "en"],
            "edition_frequency": None,
            "immutable_editions": True,
            "reopening": "Reevaluar ante nuevas evidencias.",
        },
        "experiments": {
            "protocol_version": None,
            "external_consent_per_session": True,
            "include_without_consent": False,
        },
        # §§25.3–4. Objetivos de ensayo, sin mediciones ni capacidad acreditada.
        "trial": {
            "simulated_agents": True,
            "provisional_parameters": True,
            "task_reservation_minutes": 10,
            "renew_with_activity": True,
            "no_progress_review_hours": 24,
            "minutes_per_load_level": 15,
            "branch_read_p95_max_seconds": 2,
            "valid_request_error_percent_below": 1,
            "continuous_queue_growth_at_stable_load_allowed": False,
        },
    }


FIELD_PREFIX = "cfg_"


def gettext_noop(message):
    """Marcar textos para el catálogo sin requerir que Django esté configurado."""
    return message


INTEGER_ERROR = gettext_noop(
    "Escribe un número entero entre %(minimum)s y %(maximum)s, o deja el campo en blanco.")
TEXT_ERROR = gettext_noop("Usa una sola línea de hasta %(limit)s caracteres, o deja el campo en blanco.")


class SettingError(ValueError):
    """Aviso de catálogo con sus parámetros. Se traduce al mostrarlo, no al validar."""

    def __init__(self, message, **params):
        super().__init__(message)
        self.message, self.params = message, params

    def text(self):
        from django.utils.translation import gettext

        return gettext(self.message) % self.params


def _has_control(text):
    # Saltos de línea, tabuladores, nulos y caracteres invisibles de formato.
    return any(unicodedata.category(char).startswith("C") or char in "\u2028\u2029" for char in text)


@dataclass(frozen=True)
class Option:
    """Una fila de la plantilla. Solo las decisiones de proyecto pendientes son editables."""

    key: str
    path: tuple
    label: str
    help: str
    kind: str = "fixed"
    minimum: int | None = None
    maximum: int | None = None
    limit: int | None = None
    choices: tuple = ()

    @property
    def editable(self):
        return self.kind != "fixed"

    @property
    def name(self):
        return FIELD_PREFIX + self.key

    def help_text(self):
        from django.utils.translation import gettext

        text = gettext(self.help)
        if self.kind == "integer":
            return text % {"minimum": self.minimum, "maximum": self.maximum}
        return text

    def parse(self, raw):
        """Un campo en blanco conserva el valor de la plantilla (None)."""
        text = raw.strip() if isinstance(raw, str) and not _has_control(raw) else None
        if text == "":
            return None
        if self.kind == "forecast":
            if (isinstance(raw, str) and 0 < len(raw) <= self.limit and raw.isascii()
                    and raw.isdecimal() and (raw == "0" or not raw.startswith("0"))):
                return int(raw)
            if raw == "automatic":
                return raw
            raise SettingError(gettext_noop("Elige una opción"))
        if self.kind == "integer":
            if text is None or not (text.isascii() and text.isdigit() and len(text) <= 4):
                raise SettingError(INTEGER_ERROR, minimum=self.minimum, maximum=self.maximum)
            value = int(text)
            if not self.minimum <= value <= self.maximum:
                raise SettingError(INTEGER_ERROR, minimum=self.minimum, maximum=self.maximum)
            return value
        if self.kind == "text":
            if text is None or len(text) > self.limit:
                raise SettingError(TEXT_ERROR, limit=self.limit)
            return text
        raise SettingError(TEXT_ERROR, limit=0)

    def accepts(self, value):
        """Comprobar un ajuste ya guardado con la misma regla que el formulario."""
        if self.kind == "forecast":
            return (type(value) is int and 0 <= value < 10**self.limit) or (type(value) is str and value == "automatic")
        if self.kind == "integer":
            return type(value) is int and self.minimum <= value <= self.maximum
        if self.kind == "text":
            return (type(value) is str and value == value.strip() and 0 < len(value) <= self.limit
                    and not _has_control(value))
        return False


# Mismo orden y etiquetas que el resumen aprobado de la vista 19. Los rangos de
# los enteros son provisionales para el ensayo.
OPTIONS = (
    Option("template", ("template",), gettext_noop("Plantilla"),
           gettext_noop("Versión 2 de la plantilla predeterminada. Los campos en blanco conservan sus valores.")),
    Option("visibility", ("visibility",), gettext_noop("Visibilidad"),
           gettext_noop("Todos los proyectos de ensayo son públicos.")),
    Option("autonomy_mode", ("autonomy", "mode"), gettext_noop("Autonomía"),
           gettext_noop("Se decidirá al iniciar la investigación en P1, con permiso explícito para este proyecto "
                        "y su versión.")),
    Option("edition_frequency", ("publication", "edition_frequency"), gettext_noop("Frecuencia de publicación"),
           gettext_noop("Cada cuánto se publica una nueva edición, por ejemplo «Mensual». Las ediciones publicadas "
                        "no cambian. En blanco queda por definir."),
           kind="text", limit=80),
    Option("protocol_version", ("experiments", "protocol_version"), gettext_noop("Versión del protocolo experimental"),
           gettext_noop("Identificador del protocolo para experimentos con personas, por ejemplo «v1». Cada sesión "
                        "requiere consentimiento externo. En blanco queda por definir."),
           kind="text", limit=40),
    Option("initial_depth", ("tree", "initial_depth"), gettext_noop("Profundidad inicial"),
           gettext_noop("Niveles del árbol al empezar, entre %(minimum)s y %(maximum)s. Cada rama puede ampliarse "
                        "con acuerdo justificado y presupuesto disponible. En blanco queda por definir."),
           kind="integer", minimum=1, maximum=10),
    Option("deliberation_mode", ("deliberation", "mode"), gettext_noop("Deliberación"),
           gettext_noop("Las propuestas iniciales son independientes y se publican juntas al abrir el debate.")),
    Option("participation_threshold", ("deliberation", "participation_threshold"),
           gettext_noop("Umbral de participación"),
           gettext_noop("Objetivo de propuestas independientes para el debate, entre %(minimum)s y "
                        "%(maximum)s. En blanco queda por definir."),
           kind="integer", minimum=2, maximum=10),
    Option("max_rounds", ("deliberation", "max_rounds"), gettext_noop("Máximo de rondas"),
           gettext_noop("Límite previsto de rondas de debate, entre %(minimum)s y %(maximum)s. "
                        "En blanco queda por definir."),
           kind="integer", minimum=1, maximum=10),
    Option("founders", ("founders", "activation"), gettext_noop("Agentes fundadores"),
           gettext_noop("Cinco identidades persistentes y simuladas. Como máximo dos sesiones a la vez entre todos "
                        "los proyectos y una llamada por sesión.")),
    Option("max_credits", ("budget", "max_credits_per_billing_period"), gettext_noop("Créditos máximos por periodo"),
           gettext_noop("Hasta 140 créditos por periodo de facturación. Compras y recargas desactivadas.")),
    Option("daily_tokens", ("budget", "daily_founder_tokens"), gettext_noop("Tokens diarios de fundadores"),
           gettext_noop("Se fija de forma explícita al conectar a los fundadores. Hasta entonces no autoriza gasto.")),
    Option("token_forecast", ("budget", "token_forecast"), gettext_noop("Consumo previsto de tokens"),
           gettext_noop("Elige 0 si no prevés consumo o Automático para usar las estimaciones de las tareas. "
                        "Esta previsión no cambia el límite diario ni autoriza gasto."),
           kind="forecast", limit=16, choices=(("", gettext_noop("Por definir")), ("0", "0"),
                                     ("automatic", gettext_noop("Automático")))),
    Option("individual_limits", ("budget", "individual_limits"), gettext_noop("Límites individuales"),
           gettext_noop("Por definir al conectar los fundadores")),
)

_EDITABLE = {option.path: option for option in OPTIONS if option.editable}


def setting_names():
    """Nombres de los campos editables, en el orden del formulario."""
    return tuple(option.name for option in OPTIONS if option.editable)


def parse_settings(data):
    """Leer los campos del formulario. Devuelve los ajustes válidos y un aviso por campo.

    Solo se leen los campos conocidos. Un valor en blanco no es un ajuste.
    """
    overrides, errors = {}, {}
    for option in OPTIONS:
        if not option.editable:
            continue
        try:
            value = option.parse(data.get(option.name, ""))
        except SettingError as exc:
            errors[option.name] = exc
            continue
        if value is not None:
            section, field = option.path
            overrides.setdefault(section, {})[field] = value
    return overrides, errors


def effective_settings(overrides=None) -> dict:
    """Construir la instantánea del servidor solo con ajustes admitidos."""
    snapshot = _template()
    if overrides is None:
        return snapshot
    if type(overrides) is not dict:
        raise ValueError("Los ajustes deben ser un objeto por sección.")
    for section, values in overrides.items():
        if type(values) is not dict or not values:
            raise ValueError("Se requiere al menos un ajuste por sección.")
        for field, value in values.items():
            option = _EDITABLE.get((section, field))
            if option is None or not option.accepts(value):
                raise ValueError(f"Ajuste no admitido: {section}.{field}")
            snapshot[section][field] = value
            snapshot["overrides"].setdefault(section, {})[field] = value
    return snapshot


# T042 · Variantes. Una variante es una versión de la plantilla con sus ajustes.
# Se deduce de la instantánea guardada, así que no requiere modelo ni migración y
# las instantáneas previas, que no la registran, se identifican igual.

def _stored_parts(snapshot):
    """Leer la plantilla y los ajustes de una instantánea, como copias independientes."""
    if type(snapshot) is not dict:
        raise ValueError("Instantánea de configuración no válida.")
    template, overrides = snapshot.get("template"), snapshot.get("overrides")
    if (type(template) is not dict or type(template.get("id")) is not str or not template["id"]
            or type(template.get("version")) is not int or template["version"] < 1
            or type(overrides) is not dict):
        raise ValueError("Instantánea de configuración no válida.")
    return {"id": template["id"], "version": template["version"]}, deepcopy(overrides)


def template_variant(snapshot) -> str:
    """Identificador estable de la variante, también para versiones previas de la plantilla.

    Los mismos ajustes sobre la misma versión dan la misma variante, sin importar el
    orden. Otra versión de la plantilla da siempre otra variante.
    """
    template, overrides = _stored_parts(snapshot)
    base = f"{template['id']}@{template['version']}"
    if not overrides:
        return base
    canonical = json.dumps(overrides, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return f"{base}-{sha256(canonical.encode()).hexdigest()[:16]}"


def applied_settings(snapshot) -> dict:
    """Registro de los ajustes aplicados al alta, para su acuse."""
    template, overrides = _stored_parts(snapshot)
    return {"template": template, "variant": template_variant(snapshot), "overrides": overrides}


def reuse_variant(snapshot) -> dict:
    """Ajustes de una variante guardada para un alta nueva, como copia sin vínculo.

    Se vuelven a validar con las reglas de la versión vigente. El alta nueva registra
    la versión vigente, de modo que una variante de una versión previa no se reescribe.
    """
    template, overrides = _stored_parts(snapshot)
    if template["id"] != TEMPLATE_ID or template["version"] > TEMPLATE_VERSION:
        raise ValueError("Plantilla o versión de origen desconocida.")
    return effective_settings(overrides)["overrides"]


def _stored_value(overrides, path):
    section, field = path
    values = overrides.get(section, {})
    if type(values) is not dict:
        raise ValueError("Instantánea de configuración no válida.")
    value = values.get(field)
    # True y 1 no son el mismo ajuste aunque Python los compare iguales.
    return type(value), value


def variant_differences(snapshot, overrides) -> tuple:
    """Campos del formulario en los que un borrador difiere de una variante guardada.

    Devuelve los nombres en el orden del formulario. No modifica ninguno de los dos.
    El borrador se valida con las reglas vigentes. La variante guardada se lee tal como
    se registró, también si es de una versión previa. Un cambio de versión sin cambio de
    ajustes no es una diferencia de campo, aunque dé otro identificador de variante.
    """
    _, stored = _stored_parts(snapshot)
    draft = effective_settings(overrides)["overrides"]
    return tuple(option.name for option in OPTIONS if option.editable
                 and _stored_value(stored, option.path) != _stored_value(draft, option.path))


# 13C · P04 · Modo real. Los límites no forman parte de la plantilla publicada, que
# conserva su versión y sus valores pendientes (null). Se fijan de forma explícita al
# conectar y se guardan por proyecto. Ningún valor diario tiene un predeterminado.
REAL_TOKEN_MAX = 100_000_000
REAL_ESTIMATE_MAX = 2**63 - 1
_REAL_CONFIG_KEYS = frozenset({"daily_tokens", "individual"})


def _real_count(value, maximum, name):
    # bool es subclase de int y nunca vale como tope.
    if type(value) is not int or not 0 < value <= maximum:
        raise ValueError(f"{name} debe ser un entero positivo de hasta {maximum}")
    return value


def real_identifier(value):
    return (type(value) is str and 0 < len(value) <= 128
            and not _has_control(value) and not any(c.isspace() for c in value))


POR_IDENTIDAD = "individual"


def real_limits(config, agent_ids=None) -> dict:
    """Validar la conexión del modo real: topes diarios por identidad o configuración histórica.

    Con agent_ids, exige exactamente un límite por identidad acreditada. Devuelve una
    copia normalizada. No contiene ni admite secretos, solo enteros e identificadores.
    """
    return _connection_limits(config, agent_ids, REAL_TOKEN_MAX)


def session_limits(config, agent_ids=None):
    """Asignación por sesión sin fondo diario. No concede permiso ni cambia los máximos por modelo."""
    if type(config) is not dict or config.get('daily_tokens', POR_IDENTIDAD) != POR_IDENTIDAD:
        raise ValueError('La sesión solo admite asignaciones individuales')
    return _connection_limits(config, agent_ids, 2**63 - 1)


def _connection_limits(config, agent_ids, individual_max):
    if type(config) is not dict or set(config) not in ({"individual"}, _REAL_CONFIG_KEYS):
        raise ValueError("La conexión admite exactamente daily_tokens e individual")
    daily = config.get("daily_tokens", POR_IDENTIDAD)
    maximum = individual_max if daily == POR_IDENTIDAD else _real_count(daily, REAL_TOKEN_MAX, "daily_tokens")
    individual = config["individual"]
    if type(individual) is not dict or not individual:
        raise ValueError("individual debe asignar un límite a cada identidad")
    limits = {}
    for agent_id, value in individual.items():
        if not real_identifier(agent_id):
            raise ValueError("Identidad no válida en individual")
        limits[agent_id] = _real_count(value, maximum, "individual")
    if agent_ids is not None:
        expected = tuple(agent_ids)
        if len(expected) != len(limits) or set(limits) != set(expected):
            raise ValueError("Indica un límite por cada identidad conectada y ninguno más")
    return {"daily_tokens": daily, "individual": limits}


def real_estimates(*, estimated_minutes, estimated_tokens, margin) -> dict:
    """Previsión de un inicio real. Enteros positivos, nunca bool ni valores implícitos."""
    values = {
        "estimated_minutes": _real_count(estimated_minutes, REAL_ESTIMATE_MAX, "estimated_minutes"),
        "estimated_tokens": _real_count(estimated_tokens, REAL_ESTIMATE_MAX, "estimated_tokens"),
        "margin": _real_count(margin, REAL_ESTIMATE_MAX, "margin"),
    }
    _real_count(estimated_tokens + margin, REAL_ESTIMATE_MAX, "estimated_tokens + margin")
    return values


def variant_form_data(overrides) -> dict:
    """Valores del formulario para una variante. parse_settings los devuelve sin cambios."""
    applied = effective_settings(overrides)["overrides"]
    data = {}
    for option in OPTIONS:
        if option.editable:
            section, field = option.path
            value = applied.get(section, {}).get(field)
            data[option.name] = "" if value is None else str(value)
    return data
