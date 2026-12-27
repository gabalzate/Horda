"""Autorización local de una sesión. El adaptador comprueba las capacidades.

Cada sesión corresponde a una sola ventana autorizada. El calendario entrega
los instantes de inicio y fin con zona horaria y el presupuesto aplicable.
Los importes son enteros en millonésimas de una misma moneda. El paso local
descuenta un máximo garantizado antes de actuar. No concilia consumos ni
reparte saldos entre agentes.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from functools import wraps
from threading import RLock


def _serialized(method):
    @wraps(method)
    def invoke(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return invoke


def _names(values):
    return all(isinstance(v, str) and v.strip() for v in values)


def _natural(value):
    if type(value) is not int or value < 0:
        raise ValueError("Se requiere un entero no negativo")


def _instant(value):
    if value.utcoffset() is None:
        raise ValueError("Se requiere zona horaria")
    return value.astimezone(UTC)


@dataclass(frozen=True)
class Amount:
    tokens: int = 0
    cost_micros: int = 0

    def __post_init__(self):
        _natural(self.tokens)
        _natural(self.cost_micros)


@dataclass(frozen=True, kw_only=True)
class Grant:
    mode: str
    selection: str
    tasks: frozenset[str]
    starts_at: datetime
    ends_at: datetime | None = None
    authorized: bool = False
    idle_only: bool = False
    permissions: frozenset[str] = frozenset()
    token_limit: int | None = None
    cost_limit_micros: int | None = None
    save: Amount = Amount()
    save_time: timedelta = timedelta()

    def __post_init__(self):
        if type(self.authorized) is not bool or type(self.idle_only) is not bool:
            raise ValueError("Se requieren autorizaciones explícitas")
        if type(self.save) is not Amount:
            raise ValueError("Margen de recursos no válido")
        if self.mode not in ("one_off", "scheduled", "continuous"):
            raise ValueError("Frecuencia desconocida")
        if self.selection not in ("manual", "autonomous"):
            raise ValueError("Selección desconocida")
        if not self.tasks or not isinstance(self.tasks, frozenset) or not _names(self.tasks):
            raise ValueError("Falta el alcance autorizado")
        if not isinstance(self.permissions, frozenset) or not _names(self.permissions):
            raise ValueError("Los permisos deben ser inmutables")
        start = _instant(self.starts_at)
        if self.ends_at is None:
            if self.mode == "scheduled" or self.save_time:
                raise ValueError("Falta el fin de la ventana")
        elif _instant(self.ends_at) <= start:
            raise ValueError("Ventana no válida")
        if self.save_time < timedelta():
            raise ValueError("Margen de tiempo negativo")
        for limit, margin in ((self.token_limit, self.save.tokens),
                              (self.cost_limit_micros, self.save.cost_micros)):
            if limit is not None:
                _natural(limit)
            if margin and (limit is None or margin > limit):
                raise ValueError("Margen sin cobertura")

    def duration_alternative(self):
        """Proponer la misma ventana sin tope de tokens. Requiere otra autorización."""
        if self.token_limit is None or self.ends_at is None:
            raise ValueError("Hace falta un tope de tokens y una ventana con fin")
        return replace(self, authorized=False, token_limit=None,
                       save=Amount(cost_micros=self.save.cost_micros))


@dataclass(frozen=True)
class Environment:
    """Comprobaciones locales actuales. Una declaración sola no habilita nada."""

    checked: frozenset[str]
    app_open: bool = True
    idle: bool = False

    def __post_init__(self):
        if not isinstance(self.checked, frozenset) or not _names(self.checked):
            raise ValueError("Las capacidades comprobadas deben ser inmutables")
        if type(self.app_open) is not bool or type(self.idle) is not bool:
            raise ValueError("Estado de disponibilidad desconocido")

    @classmethod
    def from_profile(cls, profile, checked, **state):
        if not isinstance(checked, (set, frozenset)) or not _names(checked):
            raise ValueError("Se requiere el conjunto de capacidades comprobadas")
        caps = profile["capabilities"]
        return cls(frozenset(k for k in checked
                             if caps.get(k) in ("declared", "verified", "unchecked")), **state)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str
    alternative: str | None = None


class Session:
    """Estado en memoria. Solo la interfaz local inicia, pausa y elige tareas."""

    def __init__(self, grant: Grant, clock: Callable[[], datetime]):
        self._lock = RLock()
        self.grant = grant
        self.clock = clock
        self.used = Amount()
        self._started = False
        self._paused = False
        self._selected = None
        self._end = None
        self._finished = False
        self._last = None

    @_serialized
    def select(self, task):
        if self.grant.selection != "manual" or task not in self.grant.tasks:
            raise ValueError("Selección fuera del encargo")
        self._selected = task

    @_serialized
    def pause(self):
        self._paused = True

    @_serialized
    def resume(self, *, authorized=False):
        if authorized is True:
            self._paused = False

    @_serialized
    def finish(self):
        self._finished = True
        self._end = self._end or "finished"

    @property
    @_serialized
    def stop_reason(self):
        """Primera causa definitiva, incluso después de conciliar y cerrar."""
        return self._end

    @property
    @_serialized
    def remaining(self):
        """Saldo de trabajo sin tocar el margen. None significa sin ese tope."""
        g = self.grant
        tokens = None if g.token_limit is None else g.token_limit - g.save.tokens - self.used.tokens
        cost = None if g.cost_limit_micros is None else (
            g.cost_limit_micros - g.save.cost_micros - self.used.cost_micros)
        return tokens, cost

    def _exhausted(self):
        tokens, cost = self.remaining
        if tokens is not None and tokens <= 0:
            return "token_limit"
        if cost is not None and cost <= 0:
            return "cost_limit"
        return None

    def _window(self, now, duration, *, closing=False):
        g = self.grant
        if self._last is not None and now < self._last:
            return Decision(False, "clock_reversed")
        self._last = now
        if now < _instant(g.starts_at):
            return Decision(False, "outside_schedule")
        if g.ends_at is not None:
            end = _instant(g.ends_at)
            left = end - now - g.save_time
            if left <= timedelta():
                self._end = self._end or "time_limit"
                if closing and now < end:
                    return None
                return Decision(False, self._end)
            if duration > left:
                return Decision(False, "insufficient_time")

    def _check(self, env, duration):
        g = self.grant
        if g.authorized is not True:
            return Decision(False, "not_authorized")
        self._end = self._end or self._exhausted()
        # Incluso en pausa o sin tiempo de trabajo, el margen sigue corriendo.
        # Conservar la lectura al vencer impide reabrirlo si el reloj retrocede.
        denied = None if self._finished else self._window(_instant(self.clock()), duration)
        if self._end:
            return Decision(False, self._end)
        if self._paused:
            return Decision(False, "paused")
        if denied:
            return denied
        if g.idle_only and not env.idle:
            return Decision(False, "device_busy")
        if not env.app_open and g.mode != "scheduled":
            return Decision(False, "app_closed")
        # Un adaptador de ensayo puede declarar temporizador con la aplicación
        # abierta y tope monetario. Los dos perfiles de T019 no los acreditan.
        mode = {"one_off": "one_off", "continuous": "continuous_app_open",
                "scheduled": "scheduled_app_open" if env.app_open else "scheduled_app_closed"}
        if mode[g.mode] not in env.checked:
            return Decision(False, "mode_unavailable")
        missing = None
        if g.token_limit is not None and "hard_token_cap" not in env.checked:
            missing = ("tokens_end_only" if "token_measurement_end_only" in env.checked
                       else "token_cap_unavailable")
        elif g.cost_limit_micros is not None and "hard_cost_cap" not in env.checked:
            missing = "cost_cap_unavailable"
        elif g.ends_at is not None and "duration_limit" not in env.checked:
            missing = "duration_unavailable"
        if missing:
            # duration_alternative conserva el límite monetario y el fin original.
            if (missing in ("tokens_end_only", "token_cap_unavailable")
                    and g.ends_at is not None and "duration_limit" in env.checked
                    and (g.cost_limit_micros is None or "hard_cost_cap" in env.checked)):
                alternative = "Con autorización de la persona, usar un límite de duración."
            else:
                alternative = "Solo lectura pública, sin reservar ni llamar al modelo."
            if missing == "tokens_end_only":
                alternative = ("El entorno solo mide los tokens al terminar y no puede "
                               "garantizar el máximo. " + alternative)
            return Decision(False, missing, alternative)
        return Decision(True, "ready")

    @_serialized
    def start(self, env: Environment, *, trigger: str) -> Decision:
        if self._started:
            return Decision(False, "already_started")
        expected = {"one_off": "person", "scheduled": "schedule", "continuous": "available"}
        if trigger != expected[self.grant.mode]:
            return Decision(False, "invalid_trigger")
        result = self._check(env, timedelta())
        self._started = result.allowed
        return result

    @_serialized
    def check(self, env: Environment, task: str, *, needs=frozenset(),
              maximum=Amount(), duration=timedelta(), estimated_tokens=0) -> Decision:
        """Cotejar el esfuerzo de la tarea sin cargar la estimación como consumo."""
        if not self._started:
            return Decision(False, "inactive")
        _natural(estimated_tokens)
        if type(maximum) is not Amount:
            raise ValueError("Máximo de consumo no válido")
        if duration < timedelta():
            raise ValueError("Duración negativa")
        status = self._check(env, duration)
        if not status.allowed:
            return status
        if task not in self.grant.tasks:
            return Decision(False, "outside_scope")
        if self.grant.selection == "manual" and task != self._selected:
            return Decision(False, "awaiting_selection")
        if not needs <= self.grant.permissions:
            return Decision(False, "permission_denied")
        if not needs <= env.checked:
            return Decision(False, "capability_unavailable")
        tokens, cost = self.remaining
        if tokens is not None and max(maximum.tokens, estimated_tokens) > tokens:
            return Decision(False, "insufficient_tokens")
        if cost is not None and maximum.cost_micros > cost:
            return Decision(False, "insufficient_cost")
        return status

    def permits(self, env: Environment, task: str, op: str, *, minutes=0, estimated_tokens=0) -> bool:
        """Control local repetible del anfitrión. Reservar una plaza no ejecuta el modelo."""
        if op in ("save_progress", "release_task", "close_session", "get_outcome"):
            return self.closing_allowed(env, task)
        _natural(minutes)
        return self.check(env, task, duration=timedelta(minutes=minutes),
                          estimated_tokens=estimated_tokens).allowed

    @_serialized
    def closing_allowed(self, env: Environment, task: str) -> bool:
        """Solo conciliación y salida sin modelo, dentro del plazo autorizado."""
        g = self.grant
        if (not self._started or self._finished
                or not g.authorized or task not in g.tasks
                or g.selection == "manual" and task != self._selected):
            return False
        denied = self._window(_instant(self.clock()), timedelta(), closing=True)
        return (denied is None and not self._paused and (not g.idle_only or env.idle)
                and (env.app_open or g.mode == "scheduled" and "scheduled_app_closed" in env.checked))

    @_serialized
    def take(self, env: Environment, task: str, maximum: Amount, *,
             duration=timedelta(), needs=frozenset()) -> Decision:
        """Autoriza un paso acotado. Un paso denegado no consume nada."""
        result = self.check(env, task, maximum=maximum, duration=duration, needs=needs)
        if result.allowed:
            self.used = Amount(self.used.tokens + maximum.tokens,
                               self.used.cost_micros + maximum.cost_micros)
            self._end = self._exhausted()
        return result
