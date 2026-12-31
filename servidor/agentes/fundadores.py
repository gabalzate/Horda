"""T026. Fondo común de los cinco fundadores de La Horda.

Días UTC y periodos [inicio, fin) en segundos. Cada llamada pertenece al día
y la factura de su autorización, incluso si se confirma después. El anfitrión
acredita las sesiones y garantiza los máximos. No hay cliente de inferencia.
"""

from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from datetime import UTC, datetime
from functools import cached_property
from time import time

from django.core.exceptions import PermissionDenied
from django.db import transaction

from servidor.administracion.configuracion import effective_settings
from servidor.administracion.models import Project
from servidor.administracion.proyectos import require_administrator
from servidor.investigacion.acciones import append, editing, text, timeline
from servidor.investigacion.models import ResearchEvent
from . import catalogo
from .contrato import Rejected
from .consumo import tracks_usage
from .mercado import Session, release_task, reserve_task
from .models import FounderAttempt, FounderEvent, FounderFund, UsageReport
from .presupuesto_real import POR_IDENTIDAD, _condiciones, _formato_turno, _titular


MICRO = 1_000_000
DAY = 86400
SETTINGS = effective_settings()
CREDIT_CAP = SETTINGS["budget"]["max_credits_per_billing_period"] * MICRO
# Las conexiones de la plantilla 1 anteriores a credit_cap tenían el tope de T026.
LEGACY_CREDIT_CAP = 140 * MICRO
PROFILES = catalogo.profiles()
CATEGORIES = catalogo.CATEGORIES
_manual_scope = ContextVar("manual_scope", default=None)


def _count(value, minimum=0):
    if type(value) is not int or not minimum <= value < 2**63:
        raise ValueError("Cantidad no válida")
    return value


def _owner(project_id, session):
    if type(session) is not Session:
        raise PermissionDenied("Se requiere una sesión acreditada")
    return dict(project_id=project_id, agent_id=session.agent_id, session_id=session.session_id)


def _scope(data):
    return data["project_id"], data["agent_id"], data["session_id"]


def _credit_cap():
    return min(LEGACY_CREDIT_CAP, _count(CREDIT_CAP))


def _session_limit():
    return min(2, _count(SETTINGS["founders"]["max_concurrent_sessions"]))


def _period_cap(config):
    """Una subida del máximo del proceso no amplía el periodo autorizado."""
    return min(_credit_cap(), _count(config.get("credit_cap", LEGACY_CREDIT_CAP)))


def _ceiling(config):
    return min(_period_cap(config), config["included_micros"]) if config["included_only"] else 0


def _with_trial_rates(config, entry):
    """Completar el ensayo una sola vez, sin debilitar el contacto del periodo."""
    if (not config or config.get("trial_pending") is not True or config["rates"]
            or config["period_start"] != entry["period_start"] or not entry["rates"]):
        raise ValueError("El periodo no admite otra tarifa de ensayo")
    # Los asientos anteriores solo guardaban precios y heredaban la política.
    required = config.get("require_contact", False)
    contact = entry.get("require_contact", required)
    if type(contact) is not bool or (required and not contact):
        raise ValueError("Política de contacto de ensayo incompatible")
    prices = catalogo.validate_rates(entry["rates"], config["models"].values())
    updated = dict(config, rates=prices, trial_pending=False)
    if contact:
        updated["require_contact"] = True
    return updated


def _without_trial_lease(attempts):
    """Una plaza de otra pregunta o proyecto no acredita un intento del ensayo."""
    if not attempts:
        return {}
    leases = ResearchEvent.objects.filter(
        kind="market.reserve", project_id__in={row.project_id for row in attempts})
    if len(attempts) == 1:
        leases = leases.filter(actor_id=attempts[0].holder_id,
                               data__reservation_id=attempts[0].reservation_id)
    trial = {
        (str(pid), str(eid), actor, data.get("reservation_id"), data.get("session_id"))
        for pid, eid, actor, data in leases.values_list("project_id", "event_id", "actor_id", "data").iterator()
        if data.get("founder") is True and data.get("agent_id") == actor
    }
    return {row.run_id: row for row in attempts
            if (row.project_id, row.event_id, row.holder_id, row.reservation_id, row.session_id) not in trial}


def _check_phase_start(data, actor, config, binding):
    """Contrastar la reserva con la asociación vigente al iniciar la fase."""
    turno = _formato_turno(data["turno"])
    name, model = data.get("profile"), turno["model"]
    if (not config or not binding or type(name) is not str
            or actor != turno["agent_id"] or config["identities"].get(name) != actor
            or binding.get("project_id") != turno["project_id"]
            or _count(binding.get("period_start")) != config["period_start"]
            or _count(data.get("period_start")) != config["period_start"]
            or not config["period_start"] <= _count(data.get("at")) < config["period_end"]
            or binding["models"].get(name) != model
            or any(data.get(k) != turno[k] for k in ("project_id", "agent_id", "run_id", "model"))):
        raise ValueError("La fase no corresponde al perfil de origen")
    price = catalogo.validate_rate(binding["rates"].get(model))
    total = turno["estimated_tokens"] + turno["margin"]
    if (catalogo.validate_rate(data.get("price")) != price
            or turno["permission_sequence"] > turno["cut"]
            or _count(data.get("margin")) != turno["margin"]
            or _count(data.get("maximum_tokens")) != turno["estimated_tokens"]
            or _count(data.get("reserved_tokens")) != total
            or _count(data.get("reserved_micros")) != _reservation_micros(price, total)):
        raise ValueError("Reserva incompatible con la tarifa o los límites de origen")


def _phase_ack_index(rows):
    """Una lectura para el conjunto de fases, conservando referencias repetidas."""
    index = {}
    for row in rows.filter(kind="usage.founder").only(
            "project_id", "event_id", "actor_id", "sequence", "data").iterator():
        entry = row.data.get("entry") if type(row.data) is dict else None
        if type(entry) is int:
            index.setdefault(entry, []).append(row)
    return index


def _phase_ack_details(entry, kind, data, receipt):
    """Identificar el turno antes de usar la fecha independiente del proyecto."""
    turno = _formato_turno(data.get("turno"))
    first = turno["cut"] + 1
    if (any(data.get(k) != turno[k] for k in ("project_id", "agent_id", "run_id"))
            or str(receipt.project_id) != turno["project_id"]
            or str(receipt.event_id) != turno["event_id"]
            or receipt.actor_id != turno["agent_id"]
            or type(receipt.data) is not dict
            or _count(receipt.data.get("entry"), 1) != entry
            or (receipt.sequence != first if kind == "start" else receipt.sequence <= first)):
        raise ValueError("El acuse no corresponde a la fase")
    return turno, _count(receipt.data.get("at"))


def _check_phase_ack(entry, kind, data, receipt):
    """Contrastar el reloj operativo con el acuse independiente del proyecto."""
    turno, at = _phase_ack_details(entry, kind, data, receipt)
    if at != _count(data.get("at")):
        raise ValueError("El acuse no corresponde a la fase")
    return turno


class _ClockWentBack(ValueError):
    """Sigue siendo ValueError para quienes ya trataban así el retroceso del reloj."""


class _Book:
    """Cada movimiento global queda separado del historial público de la pregunta."""

    def __init__(self, now):
        self.now = int(time()) if now is None else _count(now)
        self.sequence = 0
        self.config = None
        self.project_profiles = {}
        self.contacts = {}
        self.connected = set()
        self.connected_project = None
        # Los campos anteriores son del ensayo. La presencia de los perfiles
        # reales queda por proyecto, como (contactos, conectados).
        self.real_presence = {}
        self.runs = {}
        self._phase_origins = {}
        self._phase_entries = {}
        self._receipts = None
        self._duplicate_starts = set()
        self._invalid_settlements = set()
        self.settled = {}
        self.handoffs = {}
        for event in FounderEvent.objects.order_by("sequence"):
            data = event.data
            at = data.get("at")
            if type(at) is not int:
                # En una fase, el contraste con usage.founder suspenderá el
                # saldo sin impedir conciliar otro intento íntegro.
                if event.kind not in ("start", "settle") or "turno" not in data:
                    raise ValueError("Instante del fondo inválido")
            elif self.now < at and not self._phase_already_acknowledged(event):
                raise _ClockWentBack("El reloj retrocede")
            self.sequence = event.sequence
            if event.kind == "connect":
                self.config = data
                self.project_profiles.clear()
                self.connected.clear()
                self.connected_project = None
                self.real_presence.clear()
            elif event.kind == "trial_rates":
                self.config = _with_trial_rates(self.config, data)
            elif event.kind == "project_profiles":
                self.project_profiles[data["project_id"]] = data
            elif event.kind == "project_presence":
                contacts, _ = self.real_presence.get(data["project_id"], ({}, set()))
                self.real_presence[data["project_id"]] = (
                    {**contacts, **data["profiles"]}, set(data["profiles"]))
            elif event.kind == "presence":
                self.contacts.update(data["profiles"])
                self.connected = set(data["profiles"])
                self.connected_project = data.get("project_id")
            elif event.kind == "start":
                if data["run_id"] in self.runs:
                    self._duplicate_starts.add(data["run_id"])
                    continue
                self.runs[data["run_id"]] = data
                if "turno" in data:
                    # Conservar las referencias anteriores a cualquier renovación.
                    self._phase_entries["start", data["run_id"]] = event.pk
                    self._phase_origins[data["run_id"]] = (
                        event.actor_id, self.config, self.project_profiles.get(data["project_id"]))
            elif event.kind == "settle":
                uid = data["run_id"]
                if (uid not in self.runs or uid in self.settled
                        or event.actor_id != self.runs[uid].get("agent_id")):
                    self._invalid_settlements.add(uid)
                    continue
                self.settled[uid] = data
                if uid in self._phase_origins:
                    self._phase_entries["settle", uid] = event.pk
            elif event.kind == "handoff":
                self.handoffs[data["reservation_id"]] = data
            else:
                raise ValueError("Movimiento desconocido en el fondo")

    def _phase_already_acknowledged(self, event):
        """Distinguir una fecha adelantada en el libro de un retroceso del reloj."""
        if (event.kind not in ("start", "settle") or "turno" not in event.data
                or event.kind == "settle" and event.data.get("run_id") not in self._phase_origins):
            return False
        if self._receipts is None:
            self._receipts = _phase_ack_index(ResearchEvent.objects)
        receipts = self._receipts.get(event.pk, ())
        if len(receipts) != 1 or receipts[0].actor_id != event.actor_id:
            return False
        # El asiento queda intacto. _check_ack rechazará la discrepancia al
        # calcular el saldo o al intentar conciliar la propia fase.
        _, at = _phase_ack_details(event.pk, event.kind, event.data, receipts[0])
        return at <= self.now

    def _check_ack(self, kind, run_id, data):
        entry = self._phase_entries[kind, run_id]
        # Una conciliación puntual solo necesita sus propios acuses. El
        # cálculo del saldo precarga los de todas las fases en una consulta.
        receipts = self._receipts.get(entry) if self._receipts is not None else None
        if receipts is None:
            receipts = ResearchEvent.objects.filter(kind="usage.founder", data__entry=entry)[:2]
        if not receipts or len(receipts) > 1:
            raise ValueError("Falta el acuse único de la fase")
        for receipt in receipts:
            _check_phase_ack(entry, kind, data, receipt)

    def phase_run(self, run_id):
        """Verificar solo el intento consultado, sin requerir un catálogo vigente."""
        if run_id in self._duplicate_starts:
            raise ValueError("Reserva de fase duplicada")
        run = self.runs.get(run_id)
        if run and "turno" in run:
            _check_phase_start(run, *self._phase_origins[run_id])
            self._check_ack("start", run_id, run)
        elif run and run_id in self.unlinked_phases:
            raise ValueError("La reserva perdió el vínculo con su fase")
        return run

    def settlement(self, run_id):
        if run_id in self._invalid_settlements:
            raise ValueError("Liquidación duplicada o sin origen válido")
        receipt = self.settled.get(run_id)
        if receipt is not None and run_id in self._phase_origins:
            self._check_ack("settle", run_id, receipt)
        return receipt

    @cached_property
    def _attempts(self):
        # Una sola lectura, sin cargar originales ni depósitos privados.
        return {row.run_id: row for row in FounderAttempt.objects.defer("response", "receipt")}

    @cached_property
    def unlinked_phases(self):
        """Intentos de fase cuyo inicio falta o ya no conserva el turno.

        La modalidad no se deduce del asiento contrastado. Todo intento del
        ensayo nace con una plaza fundadora en el historial del proyecto y
        ninguna fase la tiene. Las llamadas sin intento son del ensayo.
        """
        pending = _without_trial_lease(
            [row for uid, row in self._attempts.items() if uid not in self._phase_origins])
        # Una consulta sin bloqueo puede leer un intento confirmado después
        # del libro. Su inicio posterior no es una discrepancia.
        missing = {uid for uid in pending if uid in self.runs or not FounderEvent.objects.filter(
            kind="start", sequence__gt=self.sequence, data__run_id=uid).exists()}
        if not missing:
            return frozenset()
        # Si también cambió el run_id, la reserva sigue identificando el
        # asiento que tampoco se puede liquidar por el canal del ensayo.
        reservations = {pending[uid].reservation_id for uid in missing}
        missing.update(uid for uid, row in self.runs.items()
                       if row.get("reservation_id") in reservations)
        return frozenset(missing)

    def models_for(self, binding):
        models = dict(self.config["models"]) if self.config else catalogo.profiles()
        if binding and binding.get('session_budget') is True:
            return catalogo.project_models(binding['models'])
        if binding:
            models.update(binding["models"])
        return models

    def record(self, kind, actor, reason, data):
        entry = FounderEvent.objects.create(
            sequence=self.sequence + 1, kind=kind, actor_id=actor,
            reason=text(reason, "Motivo del movimiento"), data=dict(data, at=self.now),
        )
        self.sequence = entry.sequence
        if kind in ("start", "settle") and "turno" in data:
            # Cada fase tiene una reserva contable, independiente de las plazas O07.
            with editing(data["project_id"]) as project:
                append(project, data["turno"]["event_id"], kind="usage.founder", actor_id=actor,
                       reason="Movimiento del fondo por fase",
                       data=dict(entry=entry.pk, at=self.now))
        elif kind in ("start", "settle"):
            rows = timeline(data["project_id"])
            if tracks_usage(rows, actor):
                # Ordenar la recepción respecto al corte, incluso en el mismo milisegundo.
                with editing(data["project_id"]) as project:
                    lease = rows.get(kind="market.reserve", data__reservation_id=data["reservation_id"])
                    append(project, lease.event_id, kind="usage.founder", actor_id=actor,
                           reason="Movimiento en el fondo de ensayo",
                           data=dict(entry=entry.pk, at=self.now))
        return entry

    def _checked_phase(self, run_id):
        """Devolver (inicio íntegro, liquidación íntegra o None, sin discrepancias)."""
        from . import intentos

        try:
            run = self.phase_run(run_id)
        except (KeyError, TypeError, ValueError):
            return False, None, False
        attempt = self._attempts.get(run_id)
        try:
            if not attempt or not intentos._corresponde(attempt, run, run["turno"]):
                return True, None, False
            receipt = self.settlement(run_id)
            if receipt is None:
                intentos._comprobar_pendiente(attempt)
                return True, None, True
            counts = _settled_counts(run, receipt)
            if attempt.state != "completado" or attempt.reconciled_at is None or attempt.usage is None:
                return True, None, False
        except (KeyError, TypeError, ValueError):
            return True, None, False
        # Una diferencia entre las dos copias de la medición suspende el
        # saldo disponible sin reescribir el cargo asentado en el libro.
        return True, receipt, intentos._medicion_coincide(attempt, counts)

    def _amounts(self, instant):
        """Última autorización. Para su cierre se toma el último segundo incluido.

        Una liquidación tardía actualiza el libro actual, pero al cierre esa
        llamada aún retenía su máximo. El día UTC también puede ser distinto.

        Una fase real que no coincide con su asiento de origen suspende todo
        el fondo hasta restaurarla. Su importe alterado no se suma. Si solo
        falta el comprobante válido, se mantiene la retención completa.
        Tampoco hay capacidad si un intento de fase perdió su inicio o su turno.
        Un cargo íntegro con mediciones contradictorias se muestra en el
        historial, pero no da capacidad para autorizar nuevas llamadas.
        """
        config = self.config
        valid = bool(config and instant < config["period_end"])
        daily = config["daily_tokens"] if config else None
        ceiling = _ceiling(config) if valid else 0
        confirmed = pending = spent = reserved = 0
        if self._phase_entries and self._receipts is None:
            self._receipts = _phase_ack_index(ResearchEvent.objects)
        suspended = bool(self._duplicate_starts or self._invalid_settlements or self.unlinked_phases)
        by_agent, active, in_flight = {}, {}, set()
        for uid, row in self.runs.items():
            receipt, verified = self.settled.get(uid), True
            if "turno" in row:
                verified, receipt, intact = self._checked_phase(uid)
                suspended |= not intact
            elif uid in self.unlinked_phases:
                verified, receipt = False, None
            if receipt and receipt["at"] > instant:
                receipt = None
            scope = _scope(row)
            if not receipt:
                in_flight.add(scope)
            active[scope] = row
            if not verified:
                continue
            if row["at"] // DAY == instant // DAY:
                tokens = receipt["tokens"] if receipt else row["reserved_tokens"]
                if receipt:
                    confirmed += tokens
                else:
                    pending += tokens
                agent = row["agent_id"]
                by_agent[agent] = by_agent.get(agent, 0) + tokens
            # El exceso suspende el periodo en que se conoce, incluso si
            # la llamada se autorizó y se factura en un periodo anterior.
            if receipt and receipt["at"] >= config["period_start"]:
                suspended |= receipt["tokens"] > row["reserved_tokens"]
            if row["period_start"] == config["period_start"]:
                if receipt:
                    spent += receipt["micros"]
                else:
                    reserved += row["reserved_micros"]

        amounts = dict(
            daily_founder_tokens=None if daily == POR_IDENTIDAD else daily, pending_runs=len(in_flight),
            confirmed_tokens=confirmed, reserved_tokens=pending, spent_micros=spent,
            reserved_micros=reserved, suspended=suspended,
            available_micros=max(0, ceiling - spent - reserved) if not suspended else 0,
            available_tokens=(max((max(0, limit - by_agent.get(uid, 0)) for uid, limit in config["individual"].items()), default=0)
                              if daily == POR_IDENTIDAD else max(0, daily - confirmed - pending)) if valid and not suspended else 0,
            period_end=config["period_end"] if config else None,
        )
        return amounts, by_agent, active, in_flight

    def active_lease(self, run):
        """La última plaza vigente debe seguir en manos de la sesión original."""
        last = timeline(run["project_id"]).filter(
            kind__in=["market.reserve", "market.renew", "market.release"],
            data__reservation_id=run["reservation_id"]).last()
        if not last or last.data["released"] or self.now >= last.data["expires_at"]:
            return None
        if (not last.data.get("founder") or last.data["agent_id"] != run["agent_id"]
                or last.data["session_id"] != run["session_id"]):
            return None
        return last.data

    def balance(self):
        amounts, by_agent, active, in_flight = self._amounts(self.now)
        # La vigencia se comprueba en T027, también tras una renovación.
        # Una llamada sin conciliar sigue ocupando capacidad aunque venza la plaza.
        for scope, row in list(active.items()):
            if scope in in_flight:
                continue
            if "turno" in row or not self.active_lease(row):
                del active[scope]
        amounts["active_sessions"] = len(active)
        return amounts, by_agent, active, in_flight


@contextmanager
def manual_turn(project_id, agent_id):
    """Solo para la entrada local sin inferencia. O05, depósito y saldo se confirman juntos.

    Conservar el orden fondo → proyecto y la barrera de durabilidad incluso si
    el adaptador se interrumpe antes de recibir el acuse. No hay gasto externo.
    """
    with transaction.atomic(durable=True):
        FounderFund.objects.select_for_update().get(pk=1)
        token = _manual_scope.set((transaction.get_connection(), project_id, agent_id))
        try:
            yield
        finally:
            _manual_scope.reset(token)


@contextmanager
def _locked(now, *, owner=None):
    # Antes de bloquear ningún proyecto. SQLite de ensayo usa BEGIN IMMEDIATE.
    manual = owner is not None and _manual_scope.get() == (
        transaction.get_connection(), owner["project_id"], owner["agent_id"])
    with transaction.atomic(durable=not manual):
        FounderFund.objects.select_for_update().get(pk=1)
        yield _Book(now)


@contextmanager
def _locked_project(project_id, *, now=None):
    """Leer el reloj de autorización después de esperar ambos bloqueos."""
    with transaction.atomic(durable=True):
        FounderFund.objects.select_for_update().get(pk=1)
        try:
            with editing(project_id) as project:
                yield _Book(now), project
        except Project.DoesNotExist:
            raise PermissionError("Proyecto no autorizado") from None


@contextmanager
def _connecting(project_id, now, *, verified):
    """El alta verificada espera ambos bloqueos. La anterior solo el del fondo.

    En la verificada, un asiento posterior al instante leído es falta de
    acreditación, igual que los demás retrocesos del reloj.
    """
    if verified:
        try:
            with _locked_project(project_id, now=now) as held:
                yield held
        except _ClockWentBack:
            raise PermissionError("El reloj retrocede") from None
    else:
        with _locked(now) as book:
            yield book, None


def _individual_limit(config, uid):
    daily = config["daily_tokens"]
    return config["individual"].get(uid, 0 if daily == POR_IDENTIDAD else daily)


def _zero_reason(limit, spent, reserved):
    if not limit:
        return "no_allowance"
    if spent >= limit:
        return "spent"
    if spent + reserved >= limit:
        return "reserved"
    return None


def summary(*, user, now=None):
    """Indicadores administrativos. No intervienen en la autorización de llamadas."""
    require_administrator(user)
    book = _Book(now)
    amounts = book.balance()[0]
    config = book.config
    amounts.update(status="unconfigured", max_sessions=_session_limit(),
                   max_credits=_credit_cap() // MICRO, inference_authorized=False,
                   provider_balance=catalogo.UNKNOWN_BALANCE, mode=None,
                   period_start=None, tokens_reset_at=None, closing=None,
                   credit_ceiling_micros=None, credit_zero_reason=None, token_zero_reason=None)
    if not config:
        return amounts

    end = config["period_end"]
    amounts["mode"] = ("manual" if config["rates"] and all(
        rate["version"] == "manual" for rate in config["rates"].values()) else "trial")
    cap = _ceiling(config)
    amounts.update(period_start=config["period_start"], credit_ceiling_micros=cap,
                   max_credits=_period_cap(config) // MICRO)
    if book.now >= end:
        amounts.update(status="expired", credit_zero_reason="expired", token_zero_reason="expired",
                       closing=book._amounts(end - 1)[0])
        return amounts

    reset = (book.now // DAY + 1) * DAY
    if reset < end:
        amounts["tokens_reset_at"] = reset
    if amounts["suspended"]:
        amounts.update(status="suspended", credit_zero_reason="suspended", token_zero_reason="suspended")
        return amounts
    credit = (_zero_reason(cap, amounts["spent_micros"], amounts["reserved_micros"])
              if config["included_only"] else "top_up_not_blocked")
    tokens = (None if config["daily_tokens"] == POR_IDENTIDAD else
              _zero_reason(config["daily_tokens"], amounts["confirmed_tokens"], amounts["reserved_tokens"]))
    if config["daily_tokens"] == POR_IDENTIDAD and not amounts["available_tokens"]:
        if not any(config["individual"].values()):
            tokens = "no_allowance"
        else:
            tokens = "reserved" if amounts["reserved_tokens"] else "spent"
    # Aviso visual durante las últimas 24 horas. Una retención no es gasto
    # y un plan sin créditos puede autorizar modelos de tarifa cero.
    status = "expiring" if end - book.now <= DAY else "active"
    if credit == "spent" or tokens == "spent":
        status = "exhausted"
    amounts.update(status=status, credit_zero_reason=credit, token_zero_reason=tokens)
    return amounts


def _validate_rate_change(book, previous, binding):
    """Solo sustituir precios sin uso por referencias vigentes del catálogo."""
    old, new = previous["rates"], binding["rates"]
    if not old.keys() <= new.keys():
        raise ValueError("No se pueden retirar tarifas del proyecto")
    changed = {model for model in old if new[model] != old[model]}
    if not changed:
        return
    if book.unlinked_phases:
        # Sin el turno no se puede descartar que la tarifa ya tenga uso.
        raise ValueError("Falta el origen de una fase reservada")
    # También cuentan los intentos inciertos y los ya conciliados. Las
    # llamadas del ensayo conservan la política de su conexión global.
    if any("turno" in run and run["project_id"] == binding["project_id"]
           and run["period_start"] == binding["period_start"] and run["model"] in changed
           for run in book.runs.values()):
        raise ValueError("La tarifa ya tiene reservas en este periodo")
    from . import prueba_tokens as prueba
    if prueba.estimadas({m: r["version"] for m, r in new.items()}):
        prueba.contrastar(binding["project_id"], binding["models"], new, book.now,
                         binding["period_start"], book.config["period_end"])
        return
    checked = catalogo.project_rates(binding["models"], new, book.now,
                                     binding["period_start"], book.config["period_end"])
    if any(row["model"] in changed and row["rate_state"] != "verified_rate"
           for row in checked.values()):
        raise ValueError("Falta acreditar la tarifa de sustitución")


def _refresh_verified(project_id, book, rates, period_start, period_end, models):
    """Reconstruir el libro lleva tiempo. Acreditar y fechar el asiento en este instante."""
    now = int(time())
    if now < book.now:
        raise PermissionError("El reloj retrocede")
    if not period_start <= now < period_end:
        raise PermissionError("El periodo del fondo no está vigente")
    catalogo.contrastar_presupuesto(project_id, rates, now, period_start, period_end, models=models)
    book.now = now


def connect(*, user, identities, daily_tokens, period_start, period_end, included_micros,
            rates, included_only, reason, individual=None, now=None, require_contact=False,
            project_id=None, require_verified=False, not_before=None, models=None, retirada=None, solicitud_sesion_id=None):
    """La persona acredita el saldo incluido neto para el periodo y la ausencia de recargas.

    Sin proyecto conserva el ensayo. Con proyecto asocia los perfiles de
    este periodo, sin conceder permiso de ejecución ni reponer el saldo.
    Con require_verified se contrastan titular, periodo y tarifas reales con
    el fondo y el proyecto ya bloqueados, antes del primer asiento. Si además
    no se fija now, periodo y tarifas se repiten con el reloj del momento
    justo antes de cada asiento y antes de aceptar una repetición sin cambios.
    not_before es el instante de la comprobación previa a los bloqueos. Un
    libro vacío no puede detectar por sí solo que el reloj retrocedió después.
    """
    if type(require_verified) is not bool or (require_verified and project_id is None):
        raise ValueError("El alta verificada requiere un proyecto")
    if not_before is not None:
        if not require_verified:
            raise ValueError("El instante previo solo corresponde al alta verificada")
        _count(not_before)
    actor = require_administrator(user)
    minimum = 1 if project_id is not None else 0
    if daily_tokens != POR_IDENTIDAD or (project_id is not None and not require_verified):
        _count(daily_tokens, minimum)
    _count(included_micros)
    _count(period_start)
    _count(period_end)
    # La plantilla puede cambiar entre facturas sin reiniciar el proceso.
    # Cada periodo conserva los modelos con los que se validaron sus tarifas.
    if models is not None and project_id is None:
        raise ValueError("La selección de modelos requiere un proyecto")
    selected = catalogo.project_models(models)
    session = solicitud_sesion_id is not None
    if session:
        if (not isinstance(solicitud_sesion_id, datetime) or solicitud_sesion_id.utcoffset() is None
                or not require_verified or now is not None or daily_tokens != POR_IDENTIDAD):
            raise PermissionError("Solicitud de sesión inválida")
    elif selected.keys() != catalogo.REAL_PROFILES.keys():
        raise PermissionError("Selección sin solicitud de sesión")
    models = catalogo.profiles()
    if type(identities) is not dict or identities.keys() != models.keys():
        raise ValueError("Se requieren los cinco perfiles fundadores")
    identities = identities.copy()
    for agent in identities.values():
        text(agent, "Identidad acreditada", 128)
    agents = set(identities.values())
    if len(agents) != len(models):
        raise ValueError("Cada perfil necesita su propia identidad")
    individual = {} if individual is None else individual
    if type(individual) is not dict or not individual.keys() <= agents:
        raise ValueError("Límite individual ajeno al fondo")
    individual = individual.copy()
    if daily_tokens == POR_IDENTIDAD and individual.keys() != (
            agents if project_id is None else {identities[name] for name in selected}):
        raise ValueError("Cada perfil real requiere un límite")
    for limit in individual.values():
        _count(limit, minimum)
        if daily_tokens != POR_IDENTIDAD and limit > daily_tokens:
            raise ValueError("El límite individual supera el colectivo")
    if type(included_only) is not bool:
        raise ValueError("Política de facturación desconocida")
    allowed = set(models.values())
    if project_id is not None:
        text(project_id, "Proyecto", 128)
        allowed.update(selected.values())
    rates = catalogo.validate_rates(rates, allowed)
    if any(price["version"] == "manual" for price in rates.values()):
        if included_micros or not included_only or any(price["version"] != "manual" for price in rates.values()):
            raise ValueError("El fondo manual requiere tarifas manuales, saldo cero y recargas desactivadas")
    # El catálogo del ensayo solo recibe modelos de su plantilla. Los precios
    # específicos quedan en el historial de asociaciones de cada proyecto.
    project_rates = {k: v for k, v in rates.items()
                     if project_id is not None and k in selected.values()}
    pilot_rates = {k: v for k, v in rates.items() if k in models.values() and k not in project_rates}
    data = dict(identities=identities, daily_tokens=daily_tokens, period_start=period_start,
                period_end=period_end, included_micros=included_micros, included_only=included_only,
                rates=pilot_rates, individual=individual, models=models)
    if type(require_contact) is not bool:
        raise ValueError("Política de contacto desconocida")
    if require_contact:
        data["require_contact"] = True
    nuevos = set(selected.values()) - set(catalogo.REAL_PROFILES.values())
    if nuevos and not require_verified:
        raise PermissionError('Los modelos nuevos requieren un alta verificada')
    with _connecting(project_id, now, verified=require_verified) as (book, held):
        if held is not None:
            # La titularidad pudo cambiar mientras se esperaban los bloqueos.
            _titular(held, user)
        if not_before is not None and book.now < not_before:
            raise PermissionError("El reloj retrocede")
        if not period_start <= book.now < period_end:
            if require_verified:
                # El periodo pudo vencer mientras se esperaban los bloqueos.
                raise PermissionError("El periodo del fondo no está vigente")
            raise ValueError("La autorización debe corresponder al periodo vigente")
        if require_verified:
            # La referencia pudo caducar mientras se esperaban los bloqueos.
            catalogo.contrastar_presupuesto(project_id, project_rates, book.now, period_start, period_end, models=selected)
        if session:
            from servidor.administracion.models import WebLaunchRequest
            from . import prueba_tokens
            solicitud = WebLaunchRequest.objects.select_for_update().filter(
                owner=user, project_id=project_id, requested_at=solicitud_sesion_id,
                state__in=("checking", "ready"), session_budget=True, token_test=True,
                observed_period_start=period_start, observed_period_end=period_end).first()
            if (held is None or solicitud is None or solicitud.models != selected
                    or type(solicitud.individual) is not dict
                    or any(type(limit) is not int for limit in solicitud.individual.values())
                    or solicitud.individual != {n: individual[identities[n]] for n in selected}
                    or not prueba_tokens.estimadas({m: r["version"] for m, r in project_rates.items()})):
                raise PermissionError("Solicitud de sesión no acreditada")
        if retirada is not None:
            from . import prueba_tokens, transicion_ensayo
            if (not require_verified or now is not None or not book.config
                    or daily_tokens != POR_IDENTIDAD or included_only is not True or included_micros != 140_000_000
                    or any(uid.startswith('ensayo-') for uid in agents)
                    or project_rates != prueba_tokens.importes(project_id, selected, book.now, period_start, period_end)):
                raise PermissionError('Alta web por tokens no acreditada')
            data['retirada_ensayo'] = transicion_ensayo.acreditar(
                retirada, user, actor, project_id, selected, period_start, period_end, book.now,
                {name: individual[identities[name]] for name in selected})
        same = False
        if book.config and retirada is None:
            if project_id is not None and period_start == book.config["period_start"]:
                # Una asociación no cambia las tarifas del ensayo, incluso
                # cuando un nombre de modelo aparece en ambos catálogos.
                if any(book.config["rates"].get(k) != v for k, v in pilot_rates.items()):
                    raise ValueError("El periodo ya tiene otras tarifas de ensayo")
                data["rates"] = book.config["rates"]
                data["models"] = book.config["models"]
                # La asociación hereda el contacto obligatorio del piloto.
                # El modo real siempre exige su propia presencia acreditada.
                if book.config.get("require_contact"):
                    require_contact = data["require_contact"] = True
            current = book.config
            if session and period_start == current["period_start"]:
                # Las asignaciones nuevas pertenecen al proyecto, no al fondo global.
                data["individual"] = current["individual"]
            trial = None
            if (project_id is None and period_start == current["period_start"]
                    and pilot_rates and current.get("trial_pending") is True):
                # Comparar el resultado de aplicar el asiento antes de escribirlo.
                # Saldo, identidades y límites deben seguir coincidiendo.
                trial = dict(period_start=period_start, rates=pilot_rates, require_contact=require_contact)
                current = _with_trial_rates(current, trial)
            if (current.get("require_contact", False) == require_contact
                    and all(current[k] == value for k, value in data.items())):
                if trial is not None:
                    book.record("trial_rates", actor, reason, trial)
                    return True
                same = True
            elif period_start < book.config["period_end"] or identities != book.config["identities"]:
                raise ValueError("No se permite duplicar el periodo ni reasignar identidades")
        elif ResearchEvent.objects.filter(kind="market.reserve", actor_id__in=agents).exists():
            # Antes de la primera conexión todas las plazas son externas.
            # Incluso tras la cesión pueden llegar revisiones de su consumo.
            raise ValueError("Una identidad con reserva externa no puede incorporarse al fondo")
        # La repetición anterior compara los datos aportados por la persona.
        # Solo una conexión nueva fija el máximo aplicable al periodo.
        if not same:
            if project_id is not None and not pilot_rates:
                data["trial_pending"] = True
            if require_verified and now is None:
                _refresh_verified(project_id, book, project_rates, period_start, period_end, selected)
            # El mismo asiento retira la semilla y activa el periodo observado.
            # No existe un intervalo sin configuración ni una retirada huérfana.
            motivo_alta = transicion_ensayo.MOTIVO if retirada is not None else reason
            book.record("connect", actor, motivo_alta, dict(data, credit_cap=_credit_cap()))
        if project_id is None:
            return not same
        with editing(project_id) if held is None else nullcontext(held) as project:
            if project.root.project_id != project.pk or project.root.author_id != actor:
                raise PermissionError("Se requiere el titular del proyecto")
            binding = dict(project_id=project_id, period_start=period_start,
                           models=selected, rates=project_rates)
            if session:
                binding.update(session_budget=True, individual=individual.copy(),
                               solicitud_sesion_id=solicitud_sesion_id.isoformat())
            if nuevos:
                from servidor.administracion.limites_modelos import limites_titular
                saved = limites_titular(user)
                if type(saved) is not dict or any(type(saved.get(m)) is not int
                                                  or not 0 < saved[m] <= 100_000_000 for m in nuevos):
                    raise PermissionError('Falta un máximo acumulado válido por modelo')
                binding['model_caps'] = {m: saved[m] for m in nuevos}
            refresh = require_verified and now is None
            if same and project_id in book.project_profiles:
                if refresh:
                    # También se exige cuando la repetición no añade asientos.
                    _refresh_verified(project_id, book, project_rates, period_start, period_end, selected)
                previous = book.project_profiles[project_id]
                if session:
                    caps = previous.get("model_caps", {})
                    if any(m in caps and caps[m] != v for m, v in binding.get("model_caps", {}).items()):
                        raise ValueError("El máximo acumulado no puede cambiar durante el periodo")
                    if caps:
                        binding["model_caps"] = dict(caps, **binding.get("model_caps", {}))
                    if all(previous.get(k) == v for k, v in binding.items()):
                        return False
                    # Comparar precios comunes; las fases conservan el asiento original.
                    historial = dict(previous.get('historical_rates', {}), **previous['rates'])
                    old = {m: p for m, p in historial.items() if m in project_rates}
                    _validate_rate_change(book, dict(previous, rates=old), binding)
                    retiradas = {m: p for m, p in historial.items() if m not in project_rates}
                    if retiradas:
                        binding['historical_rates'] = retiradas
                elif previous.get("session_budget") is True:
                    raise PermissionError("Se requiere una solicitud de sesión")
                elif (any(previous.get(k) != binding[k]
                        for k in ("project_id", "period_start", "models"))
                        or type(previous.get("rates")) is not dict):
                    raise ValueError("El proyecto ya tiene otros perfiles")
                if not session and previous.get('model_caps') != binding.get('model_caps'):
                    raise ValueError('El máximo acumulado no puede cambiar durante el periodo')
                if not session:
                    if previous["rates"] == project_rates:
                        return False
                    _validate_rate_change(book, previous, binding)
            if refresh:
                # Validar la sustitución consulta la base y conectar escribe en ella.
                # Si algo vence entretanto, se revierte también la conexión nueva.
                _refresh_verified(project_id, book, project_rates, period_start, period_end, selected)
            book.record("project_profiles", actor, reason, binding)
        return True


def pair_runner(name, runner, *, user, sign):
    """Vincular el perfil desde el anfitrión local. El firmante permanece fuera de la web."""
    from kit import ejecutor
    from kit.nucleo import identidad

    actor = require_administrator(user)
    if type(runner) is not ejecutor.Ejecutor or name not in catalogo.FOUNDERS:
        raise ValueError("Perfil del ejecutor desconocido")
    config = _Book(None).config
    if not config:
        raise Rejected("fund_not_configured")
    uid = config["identities"][name]
    proof = runner.reto()
    public = proof["public_key"].encode("ascii")
    payload = ejecutor.prueba_payload(uid, proof["nonce"])
    if (proof["agent_id"] != uid or identidad.fingerprint(public) != uid
            or not identidad.verify(public, payload, bytes.fromhex(proof["proof"]))):
        raise PermissionDenied("El perfil no acredita la identidad del fondo")
    return runner.conectar(actor, sign(ejecutor.constancia_payload(actor, uid, proof["nonce"])))


def _real_binding(book, project_id):
    binding = book.project_profiles.get(project_id)
    if binding is None:
        raise PermissionError("El proyecto no tiene perfiles reales asociados")
    return binding


def record_connections(connections, *, user, now=None, project_id=None, real=False):
    """Entrada interna del ejecutor del titular. Comunicar el conjunto vivo también al cerrar.

    La web no recibe claves, rutas, fichas declaradas ni objetos de conexión.
    Leer una ficha del kit comprueba el vínculo sin renovar su último latido.
    Con real=True se anota la presencia de los perfiles asociados al proyecto,
    sin alterar la del ensayo ni sustituir la acreditación que exige reservar.
    """
    from kit import cliente, ejecutor

    actor = require_administrator(user)
    links = dict(connections)
    if not links.keys() <= catalogo.FOUNDERS or any(type(link) is not ejecutor.Conexion for link in links.values()):
        raise ValueError("Se requieren conexiones del kit")
    names = {link.agent_id: name for name, link in links.items()}
    if len(names) != len(links):
        raise ValueError("Cada perfil requiere su propia identidad")
    with _locked(now) as book:
        if not book.config:
            raise Rejected("fund_not_configured")
        for uid, name in names.items():
            if book.config["identities"][name] != uid:
                raise PermissionDenied("Esta identidad no corresponde al perfil")
        instant = datetime.fromtimestamp(book.now, UTC).isoformat()
        cards = cliente.available_runners(ejecutor.disponibles(links.values()), now=instant)
        profiles = {names[c["agent_id"]]: c for c in cards}
        if real:
            models = _real_binding(book, project_id)["models"]
            if not links.keys() <= models.keys() or any(
                    card["model"] != models[name] for name, card in profiles.items()):
                raise ValueError("El modelo no corresponde al perfil del proyecto")
            contacts, connected = book.real_presence.get(project_id, ({}, set()))
            if profiles == {k: contacts[k] for k in connected}:
                return False
            book.record("project_presence", actor, "Estado del ejecutor del proyecto",
                        dict(project_id=project_id, profiles=profiles))
            return True
        # Una renovación desde el selector del kit conserva el destino del
        # ejecutor. La presencia global anterior sigue siendo compatible.
        if not profiles:
            if project_id is not None and project_id != book.connected_project:
                return False
            project_id = None
        elif project_id is None:
            project_id = book.connected_project
        # La asociación real del proyecto no cambia los modelos del ensayo.
        models = book.models_for(None)
        if any(card["model"] != models[name] for name, card in profiles.items()):
            raise ValueError("El modelo no corresponde al perfil")
        if (project_id == book.connected_project
                and profiles == {k: book.contacts[k] for k in book.connected}):
            return False
        data = dict(profiles=profiles)
        if project_id is not None:
            data["project_id"] = text(project_id, "Proyecto del ejecutor", 128)
        book.record("presence", actor, "Estado del ejecutor local", data)
        return True


def _profiles(book, project_id=None, *, binding=None):
    """Sin asociación describe el ensayo. Con ella, solo la presencia real del proyecto."""
    from kit import cliente

    config = book.config
    models = book.models_for(binding)
    if binding is None:
        contacts, connected = book.contacts, book.connected
        available = project_id is None or book.connected_project in (None, project_id)
    else:
        contacts, connected = book.real_presence.get(project_id, ({}, set()))
        available = True
    result = []
    for name, model in models.items():
        card = contacts.get(name)
        uid = config["identities"][name] if config else ""
        if card and (card["agent_id"] != uid or card["model"] != model):
            card = None
        seen = card["last_seen"] if card else None
        online = bool(available and seen and name in connected and cliente.recent_contact(
            seen, datetime.fromtimestamp(book.now, UTC).isoformat()))
        limit = (binding["individual"][uid] if binding and binding.get("session_budget") is True
                 else _individual_limit(config, uid) if config else None)
        result.append(dict(name=name, model=model, agent_id=uid, last_seen=seen,
                           online=online, capacity=card["capacity"] if online else 0, limit=limit))
    return result


def profiles(*, user, now=None, project_id=None, real=None):
    """Sin indicar la modalidad se muestra la asociación del proyecto, si existe."""
    require_administrator(user)
    book = _Book(now)
    if real:
        binding = _real_binding(book, project_id)
    else:
        binding = book.project_profiles.get(project_id) if real is None else None
    return _profiles(book, project_id, binding=binding)


def readiness(*, estimated_tokens, margin, now=None, require_contact=True, project_id=None, real=False):
    """Dos autores distintos para una ronda nueva. Consultar no reserva ni autoriza.

    El modo real exige siempre contacto, saldo y tarifas acreditadas del proyecto.
    """
    book = _Book(now)
    config = book.config
    if not config or book.now >= config["period_end"]:
        return "fund_not_configured"
    binding = None
    if real:
        reason = _condiciones(book, project_id)
        if reason:
            return reason
        binding = _real_binding(book, project_id)
    elif not require_contact and not config.get("require_contact"):
        return None  # Compatibilidad con las rondas de depósito manual.
    candidates = [p for p in _profiles(book, project_id, binding=binding) if p["online"]]
    if len(candidates) < 2:
        return "founders_offline"
    total = _count(_count(estimated_tokens, 1) + _count(margin, 1))
    failures = []
    required_micros = 0
    for profile in candidates:
        try:
            _, _, micros, _ = _estimate(book, profile["name"], total, session_cap=total,
                                        project_id=project_id, binding=binding)
            required_micros += micros
        except Rejected as exc:
            failures.append(exc.error["code"])
    if len(candidates) - len(failures) < 2:
        return failures[0]
    available = book.balance()[0]
    if config["daily_tokens"] != POR_IDENTIDAD and available["available_tokens"] < 2 * total:
        return "token_limit"
    # Atlas y Nara comparten el saldo. Las dos estimaciones anteriores
    # consultan el mismo libro, sin descontar todavía el otro original.
    if real and len(set(binding["models"].values())) == 1:
        remaining = catalogo.remaining_tokens(candidates[0]["model"], project_id, book.runs,
                                             book.settled, binding=binding)
        if remaining is not None and 2 * total > remaining:
            return "token_limit"
    if real and required_micros > available["available_micros"]:
        return "credit_limit"
    return None


def _profile(book, agent_id):
    config = book.config
    if not config or not config["period_start"] <= book.now < config["period_end"]:
        raise Rejected("fund_not_configured")
    for name, uid in config["identities"].items():
        if uid == agent_id:
            return name
    raise PermissionDenied("Esta identidad no pertenece al fondo")


def _micros(price, amount):
    """Redondear el importe total una sola vez, sin coma flotante."""
    scale = price.get("scale", 1)
    return (amount + scale - 1) // scale


def _reservation_micros(price, total):
    return _micros(price, total * max(price[k] for k in CATEGORIES))


def _estimate(book, profile, total, *, session_cap, scope=None, project_id=None, binding=None):
    """Contrastar el máximo completo. Una consulta siempre supone una sesión nueva."""
    config = book.config
    agent_id = config["identities"][profile]
    policy = config if binding is None else binding
    model = policy["models"][profile]
    price = policy["rates"].get(model)
    if not price:
        raise Rejected("unverified_rate")
    # Entrada sin caché, caché y salida forman una partición del total.
    micros = _reservation_micros(price, total)
    if binding is not None and micros > _ceiling(config):
        raise Rejected("credit_limit")
    _count(micros)
    if micros and not config["included_only"]:
        raise Rejected("cannot_prevent_top_up")
    available, by_agent, active, in_flight = book.balance()
    if available["suspended"]:
        raise Rejected("cap_not_guaranteed")
    if scope in in_flight:
        raise Rejected("request_in_flight")
    if scope not in active and len(active) >= _session_limit():
        raise Rejected("session_limit")
    session = binding is not None and binding.get("session_budget") is True
    if (total > session_cap or not session and (total > available["available_tokens"]
            or total + by_agent.get(agent_id, 0) > _individual_limit(config, agent_id))):
        raise Rejected("token_limit")
    # En la reserva, el proyecto siempre procede de la sesión acreditada
    # y el fondo permanece bloqueado hasta la escritura del movimiento.
    pid = scope[0] if scope else project_id
    if pid is not None:
        remaining = catalogo.remaining_tokens(model, pid, book.runs, book.settled, binding=binding)
        if remaining is not None and total > remaining:
            raise Rejected("token_limit")
    if micros > available["available_micros"]:
        raise Rejected("credit_limit")
    return model, price, micros, active.get(scope)


def planning_block(agent_id, *, estimated_tokens, margin, now=None, project_id=None, real=False):
    """Solo el motivo del impedimento. La lectura no reserva ni revela saldos ajenos."""
    total = _count(_count(estimated_tokens, 1) + _count(margin, 1))
    book = _Book(now)
    try:
        name, binding = _profile(book, agent_id), None
        if real:
            reason = _condiciones(book, project_id)
            if reason:
                return reason
            binding = _real_binding(book, project_id)
            if name not in binding["models"]:
                raise PermissionDenied("Esta identidad no tiene un perfil real en el proyecto")
        _estimate(book, name, total, session_cap=total, project_id=project_id, binding=binding)
    except Rejected as exc:
        return exc.error["code"]
    return None


def require_pending_run(project_id, session, *, run_id, reservation_id, now):
    """O07 solo escribe durante la ejecución que retiene esta plaza y este saldo."""
    owner = _owner(project_id, session)
    book = _Book(now)
    _profile(book, session.agent_id)
    row = book.runs.get(run_id)
    if (not row or "turno" in row or run_id in book.unlinked_phases
            or _scope(row) != _scope(owner) or row["reservation_id"] != reservation_id
            or row["period_start"] != book.config["period_start"] or run_id in book.settled):
        raise PermissionDenied("El depósito requiere el turno original en curso")
    # Una llamada sin medir sigue reservando saldo aunque ya se cedió la plaza.
    lease = book.active_lease(row)
    if not lease or lease["at"] > book.now:
        raise PermissionDenied("El depósito requiere una plaza fundadora vigente")
    return book.config["period_end"]


def start(project_id, *, session, task_id, task_version, role, slot_id, run_id, maximum_tokens,
          margin, reason, previous_reservation_id=None, now=None):
    with _starting(project_id, session=session, task_id=task_id, task_version=task_version,
                   role=role, slot_id=slot_id, run_id=run_id, maximum_tokens=maximum_tokens,
                   margin=margin, reason=reason, previous_reservation_id=previous_reservation_id,
                   now=now) as lease:
        return lease


@contextmanager
def _starting(project_id, *, session, task_id, task_version, role, slot_id, run_id, maximum_tokens,
              margin, reason, previous_reservation_id=None, now=None):
    """Una autorización por llamada. Reutilizar una plaza activa no duplica la sesión."""
    owner = _owner(project_id, session)
    text(run_id, "Identificador de llamada", 128)
    total = _count(_count(maximum_tokens, 1) + _count(margin, 1))
    with _locked(now, owner=owner) as book:
        profile = _profile(book, session.agent_id)
        if run_id in book.runs or UsageReport.objects.filter(agent_id=session.agent_id, run_id=run_id).exists():
            raise Rejected("run_already_started")
        # El identificador contable de una fase no acredita una sesión de
        # mercado, tampoco después de conciliarla y liberar capacidad.
        if any(row["session_id"] == session.session_id and ("turno" in row or _scope(row) != _scope(owner))
               for row in book.runs.values()):
            raise Rejected("session_mismatch")
        model, price, micros, active = _estimate(
            book, profile, total, session_cap=session.tokens, scope=_scope(owner))
        lease = reserve_task(project_id, session=session, task_id=task_id,
                             task_version=task_version, role=role, slot_id=slot_id,
                             previous_reservation_id=previous_reservation_id,
                             founder=True, now=book.now)
        if active and active["reservation_id"] != lease["reservation_id"]:
            raise Rejected("session_already_assigned")
        data = dict(owner, run_id=run_id, profile=profile, model=model, price=price,
                    period_start=book.config["period_start"], reservation_id=lease["reservation_id"],
                    maximum_tokens=maximum_tokens, margin=margin, reserved_tokens=total,
                    reserved_micros=micros)
        book.record("start", session.agent_id, reason, data)
        # O05 completa el relevo antes de confirmar la reserva de plaza y fondo.
        yield lease


def settle(project_id, *, session, run_id, input_tokens, cache_tokens, output_tokens, now=None):
    """Medición final de la operación y su relevo. Un exceso suspende el periodo."""
    owner = _owner(project_id, session)
    counts = dict(input=_count(input_tokens), cache=_count(cache_tokens), output=_count(output_tokens))
    with _locked(now, owner=owner) as book:
        original = book.runs.get(run_id)
        if (not original or "turno" in original or _scope(original) != _scope(owner)
                or run_id in book.unlinked_phases):
            raise PermissionDenied("Se requiere la sesión de la llamada original")
        return _settle(book, original, counts)


def _settlement_data(original, counts):
    """Reconstruir el comprobante con la tarifa de origen, incluso tras una renovación."""
    price = original["price"]
    micros = _micros(price, sum(counts[k] * price[k] for k in CATEGORIES))
    data = {k: original[k] for k in ("project_id", "agent_id", "session_id", "run_id",
                                    "reservation_id", "period_start")}
    if "turno" in original:
        data["turno"] = original["turno"]
    data.update(counts=counts, tokens=sum(counts.values()), micros=micros, source="adapter")
    return data


def _settled_counts(original, settled):
    """Contrastar la medición con el inicio, sin consultar la tarifa actual."""
    if _count(settled.get("at")) < original["at"]:
        raise ValueError("Liquidación anterior a su reserva")
    if "turno" in original:
        # La igualdad de diccionarios por sí sola equipara True con 1.
        _formato_turno(settled.get("turno"))
    counts = settled.get("counts")
    if type(counts) is not dict or counts.keys() != set(CATEGORIES):
        raise ValueError("Desglose de consumo inválido")
    counts = {key: _count(value) for key, value in counts.items()}
    expected = _settlement_data(original, counts)
    if any(type(settled.get(k)) is not type(v) or settled[k] != v for k, v in expected.items()):
        raise ValueError("Comprobante incompatible con la reserva")
    return counts


def _settle(book, original, counts):
    """Liquidar con el precio y la fecha de autorización, incluso tras una pausa."""
    uid = original["run_id"]
    receipt = book.settlement(uid)
    if receipt is not None:
        if receipt["counts"] != counts:
            raise ValueError("La medición final ya se registró con otros datos")
        return False
    data = _settlement_data(original, counts)
    reason = ("Medición final del adaptador por fase" if "turno" in original
              else "Medición final del adaptador de ensayo")
    book.record("settle", original["agent_id"], reason, data)
    return True


def handoff(project_id, *, session, reservation_id, progress, reason, volunteer=None,
            previous_reservation_id=None, now=None):
    """Guardar avance y ceder la plaza juntos. La aceptación externa es explícita."""
    owner = _owner(project_id, session)
    text(progress, "Último avance")
    with _locked(now) as book, editing(project_id) as project:
        original = next((row for row in book.runs.values()
                         if row["reservation_id"] == reservation_id and _scope(row) == _scope(owner)), None)
        if not original or "turno" in original or original["run_id"] in book.unlinked_phases:
            raise PermissionDenied("Se requiere la sesión fundadora original")
        target = None
        if volunteer is not None:
            target = _owner(project_id, volunteer)
            if volunteer.agent_id in book.config["identities"].values():
                raise PermissionDenied("El relevo requiere un voluntario externo")
        data = dict(owner, reservation_id=reservation_id, progress=progress, volunteer=target,
                    previous_reservation_id=previous_reservation_id, reason=reason)
        if reservation_id in book.handoffs:
            saved = book.handoffs[reservation_id]
            if any(saved[key] != value for key, value in data.items()):
                raise ValueError("Ya se registró otra cesión")
            return saved["successor_id"]
        released = release_task(project_id, session=session, reservation_id=reservation_id,
                                reason=reason, now=book.now)
        successor = None
        if volunteer is not None:
            fields = {k: released[k] for k in ("task_id", "task_version", "role", "slot_id")}
            successor = reserve_task(project_id, session=volunteer, **fields, founder=False,
                                     previous_reservation_id=previous_reservation_id,
                                     now=book.now)["reservation_id"]
        # El proyecto recibe el avance sin tarifas, saldos ni límites del participante.
        append(project, released["event_id"], kind="market.handoff", actor_id=session.agent_id,
               reason=reason, data=dict(reservation_id=reservation_id, progress=progress,
                                        successor_id=successor))
        book.record("handoff", session.agent_id, reason, dict(data, successor_id=successor))
        return successor
