"""Contadores voluntarios de La Horda. El resumen O12 no es otra ejecución."""
from collections import defaultdict
from datetime import UTC, datetime, timedelta
import time
from typing import NamedTuple

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Q

from kit.nucleo.contadores import execution_id
from servidor.investigacion.acciones import append, editing, timeline
from .mercado import occupancy
from .models import FounderAttempt, FounderEvent, UsageReport

_FIELDS = {"run_id", "revision", "state", "tokens", "source", "final", "corrected"}


def _check(data):
    if type(data) is not dict or data.keys() != _FIELDS:
        raise ValueError("Los informes solo admiten contadores de la operación")
    execution_id(data["run_id"])
    if (type(data["revision"]) is not int or not 0 < data["revision"] < 2**31
            or any(type(data[field]) is not bool for field in ("final", "corrected"))):
        raise ValueError("Número o estado de revisión inválido")
    state, tokens, source = data["state"], data["tokens"], data["source"]
    if state == "unknown" and tokens is None and source is None:
        return
    if (state not in ("estimated", "measured") or type(tokens) is not int or not 0 <= tokens < 2**63
            or source not in ("agent", "environment", "kit", "adapter")):
        raise ValueError("Se requiere el origen y el acumulado, o declararlo desconocido")


def tracks_usage(rows, actor_id):
    """El corte operativo del canal existe incluso en proyectos sin estudio."""
    return rows.filter(Q(kind="study.start") | Q(kind="channel.join", actor_id=actor_id)).exists()


def report_usage(project_id, *, session, reservation_id, counters, now=None, delivery_id=None):
    """El anfitrión verifica al remitente. Admitir conciliaciones después de la cesión."""
    _check(counters)
    data = dict(counters)
    with editing(project_id) as project:
        if FounderEvent.owns_identity(session.agent_id):
            raise PermissionDenied("El fondo de los fundadores se registra por separado")
        row = timeline(project.pk).filter(kind="market.reserve", actor_id=session.agent_id,
                                          data__reservation_id=reservation_id).first()
        if (not row or row.data["session_id"] != session.session_id or row.data.get("founder", False)
                or row.data["agent_id"] != session.agent_id):
            raise PermissionDenied("Se requiere la reserva original")
        if delivery_id is not None:
            # La entrega acreditada por el anfitrión puede citar una ejecución
            # anterior. Solo se concilia contra su propia reserva de origen.
            delivery = timeline(project.pk, event_id=row.event_id).filter(
                kind="handoff.delivery", actor_id=row.actor_id, data__input__delivery_id=delivery_id,
                data__input__reservation_id=reservation_id, data__input__session_id=session.session_id,
            ).first()
            if not delivery:
                raise PermissionDenied("La entrega no pertenece a esta reserva")
            if delivery.data["input"]["run_id"] != data["run_id"]:
                raise ValueError("El informe no corresponde a la ejecución de la entrega")
        entries = UsageReport.objects.filter(agent_id=session.agent_id, run_id=data["run_id"])
        previous = entries.order_by("revision").last()
        if previous and previous.reservation_id != row.pk:
            raise ValueError("La ejecución ya se atribuyó a otra operación")
        if previous and previous.revision >= data["revision"]:
            saved = entries.get(revision=data["revision"])
            if any(getattr(saved, key) != value for key, value in data.items()):
                raise ValueError("Datos distintos para la misma revisión")
            return 0
        if data["revision"] != (previous.revision if previous else 0) + 1:
            raise ValueError("Falta una revisión anterior")
        prior = previous.tokens if previous and previous.state == "measured" else 0
        current = data["tokens"] if data["state"] == "measured" else 0
        try:
            with transaction.atomic():
                receipt = UsageReport.objects.create(reservation=row, agent_id=session.agent_id, **data)
                if tracks_usage(timeline(project.pk), session.agent_id):
                    # Solo el anfitrión indica el reloj operativo, nunca el contenido de counters.
                    # Esta marca es privada y no determina la autorización del estudio.
                    append(project, row.event_id, kind="usage.received", actor_id=session.agent_id,
                           reason="Recepción de contadores de una ejecución",
                           data=dict(report=receipt.pk, at=int(time.time() if now is None else now)))
        except IntegrityError as exc:
            raise ValueError("Revisión incompatible con los acumulados de la ejecución") from exc
        return current - prior


def _latest(project_id, event_id=None):
    entries = UsageReport.objects.filter(reservation__project_id=project_id)
    if event_id is not None:
        entries = entries.filter(reservation__event_id=event_id)
    return _latest_runs(entries)


def _latest_runs(entries):
    latest = {}
    for row in entries.order_by("revision").iterator():
        latest[row.agent_id, row.run_id] = row
    return latest.values()


def _counts(observations):
    result = dict(runs=0, measured=0, estimated=0, unknown_runs=0, pending_runs=0,
                  measured_runs=0, estimated_runs=0, reconciled_runs=0)
    for state, tokens, final in observations:
        result["runs"] += 1
        result[state + "_runs"] += 1
        if state != "unknown":
            result[state] += tokens
        result["reconciled_runs" if final and state == "measured" else "pending_runs"] += 1
    return result


def _summarize(rows):
    return _counts((row.state, row.tokens, row.final) for row in rows)


class Observation(NamedTuple):
    state: str
    tokens: int | None
    final: bool
    source: str | None
    # Solo el libro del fondo conoce los microcréditos y la retención.
    spent_micros: int | None = None
    reserved_tokens: int = 0
    reserved_micros: int = 0


class PhaseReading(NamedTuple):
    event_id: str
    phase: str
    observation: Observation


def _founder_entries(project_id, events, *, include_profiles=False):
    """El acuse del proyecto determina qué movimientos se conocían en el corte."""
    entries = {}
    for receipt in events.filter(kind="usage.founder"):
        key = receipt.data.get("entry")
        if type(key) is not int or key in entries:
            raise ValueError("Referencia del fondo inválida o repetida")
        entries[key] = receipt
    if not entries:
        return
    selection = Q(pk__in=entries, kind__in=("start", "settle"))
    for event in _founder_movements(project_id, selection, include_profiles=include_profiles):
        receipt = entries.pop(event.pk)
        if (event.data.get("project_id") != project_id or receipt.project_id != project_id
                or event.actor_id != receipt.actor_id or event.actor_id != event.data.get("agent_id")):
            raise ValueError("Movimiento de otro proyecto o titular")
        yield event, receipt
    if entries:
        raise ValueError("Falta el movimiento del fondo")


def _founder_movements(project_id, selection, *, include_profiles):
    """Reconstruir el perfil de origen de cada fase en el orden del libro."""
    if include_profiles:
        selection |= Q(kind="connect") | Q(kind="project_profiles", data__project_id=project_id)
    config = binding = None
    for event in FounderEvent.objects.filter(selection).order_by("sequence").iterator():
        if event.kind == "connect":
            config, binding = event.data, None
            continue
        if event.kind == "project_profiles":
            if event.data["project_id"] == project_id:
                binding = event.data
            continue
        if include_profiles and event.kind == "start" and "turno" in event.data:
            from .fundadores import _check_phase_start

            _check_phase_start(event.data, event.actor_id, config, binding)
        yield event


def _phase_reading(event, receipt, starts, phases, attempts):
    """Solo el acuse de liquidación permite contrastar y publicar la medición."""
    from . import fundadores, intentos
    from .presupuesto_real import _texto

    data = event.data
    turno = fundadores._check_phase_ack(event.pk, event.kind, data, receipt)
    rid, run = _texto(data.get("reservation_id")), turno["run_id"]
    _texto(data.get("session_id"))
    attempt = attempts.get(rid)
    if attempt is None:
        raise ValueError("Falta el intento de la reserva de fase")
    if event.kind == "start":
        if run in starts or rid in phases:
            raise ValueError("Reserva de fase duplicada o incompatible")
        # Una conciliación posterior no sustituye los identificadores del
        # asiento inicial. Conservar el titular, el permiso y el destino.
        if attempt.reconciled_at is not None and attempt.state == "completado":
            scope = intentos._destino_fase(turno)
            scope.update(execution_id=turno["execution_id"], permission_sequence=turno["permission_sequence"],
                         session_id=data["session_id"])
            if any(getattr(attempt, key) != value for key, value in scope.items()):
                raise ValueError("La reserva no corresponde al intento de fase")
        elif not intentos._corresponde(attempt, data, turno):
            raise ValueError("La reserva no corresponde al intento de fase")
        starts[run] = data
        reading = Observation("unknown", None, False, None, reserved_tokens=data["reserved_tokens"],
                              reserved_micros=data["reserved_micros"])
    else:
        original = starts.get(run)
        if not original or original["reservation_id"] != rid or phases[rid].observation.final:
            raise ValueError("Conciliación sin reserva de fase pendiente")
        if (original["turno"] != turno or phases[rid].event_id != receipt.event_id
                or original["session_id"] != data["session_id"]
                or not intentos._corresponde(attempt, original, turno)):
            raise ValueError("La liquidación no corresponde al intento de fase")
        intentos._comprobar_conciliacion(attempt, original, data, None)
        reading = Observation("measured", data["tokens"], True, data["source"],
                              spent_micros=data["micros"])
    phases[rid] = PhaseReading(receipt.event_id, turno["phase"], reading)


def runs_at_cut(project_id, events, reservations, *, after=None):
    """Una observación por reserva y ejecución del ensayo conectado.

    events delimita el corte y, para el estudio, la población y el periodo.
    after fija la secuencia de consentimiento por reserva. Una corrección
    acumulada no puede incorporar revisiones anteriores a ese permiso.
    """
    return _runs_at_cut(project_id, events, reservations, after=after)


def _runs_at_cut(project_id, events, reservations, *, after=None, phases=None, originals=None):
    # Solo la cobertura global incluye fases sin plaza. Las consultas por
    # tarea y por consentimiento conservan su población original.
    usage = {rid: {} for rid in reservations}
    external = {row.pk: rid for rid, row in reservations.items() if not row.data["founder"]}
    if phases is not None or len(external) < len(reservations):
        starts, owners = {}, {}
        attempts = None
        for event, receipt in _founder_entries(project_id, events, include_profiles=phases is not None):
            data = event.data
            rid, run = data.get("reservation_id"), data.get("run_id")
            if type(rid) is not str or type(run) is not str:
                raise ValueError("Identificadores del fondo inválidos")
            if phases is not None and owners.setdefault(run, rid) != rid:
                raise ValueError("Ejecución del fondo atribuida a dos reservas")
            if "turno" in data:
                if rid in reservations:
                    raise ValueError("La reserva de fase coincide con una plaza")
                if phases is not None:
                    # Cargar una sola vez, después de fijar los acuses. Un
                    # inicio sin liquidación conserva siempre su retención.
                    if attempts is None:
                        attempts = FounderAttempt.objects.filter(project_id=project_id).defer(
                            "response", "receipt").in_bulk(field_name="reservation_id")
                    _phase_reading(event, receipt, starts, phases, attempts)
                    if originals is not None and event.kind == "start" and data["turno"]["phase"] == "proponer":
                        # P07 escribe la plaza justo después del acuse de la fase.
                        originals[receipt.sequence + 1] = data["turno"]
                continue
            if phases is not None and (rid in phases or data["run_id"] in starts):
                raise ValueError("Falta el turno de la reserva de fase")
            if rid not in reservations:
                if phases is not None:
                    # El corte global incluye todas las plazas anteriores al acuse.
                    raise ValueError("Movimiento del fondo sin plaza ni turno de fase")
                continue
            lease = reservations[rid]
            if (not lease.data["founder"] or event.actor_id != lease.actor_id
                    or receipt.actor_id != lease.actor_id or receipt.event_id != lease.event_id
                    or data["session_id"] != lease.data["session_id"]):
                raise ValueError("La medición no corresponde al titular de la reserva")
            if event.kind == "settle":
                reading = Observation("measured", data["tokens"], True, data["source"],
                                      spent_micros=data["micros"])
            else:
                reading = Observation("unknown", None, False, None, reserved_tokens=data["reserved_tokens"],
                                      reserved_micros=data["reserved_micros"])
            usage[rid][data["run_id"]] = reading
    if external:
        receipts = {row.data["report"]: row for row in events.filter(kind="usage.received")}
        reports = UsageReport.objects.filter(reservation__project_id=project_id,
                                              reservation_id__in=external, pk__in=receipts)
        # Solo el estudio necesita acreditar cada revisión desde el permiso.
        # Para la operación, cada acuse contiene el acumulado completo.
        revisions = {}
        for report in reports.order_by("revision"):
            rid = external[report.reservation_id]
            lease, receipt = reservations[rid], receipts[report.pk]
            if (report.agent_id != lease.actor_id or receipt.actor_id != lease.actor_id
                    or receipt.event_id != lease.event_id):
                raise ValueError("El informe no corresponde a la reserva")
            if after is not None:
                key = rid, report.run_id
                if receipt.sequence <= after[rid] or report.revision != revisions.get(key, 0) + 1:
                    continue
                revisions[key] = report.revision
            usage[rid][report.run_id] = Observation(report.state, report.tokens, report.final, report.source)
    return usage


def by_source(rows):
    """Separar las procedencias de los últimos contadores, incluso el cero medido."""
    sources = defaultdict(list)
    for row in rows:
        sources[row.source or "unknown"].append(row)
    return {name: _summarize(sources[name]) for name in sorted(sources)}


def task_totals(project_id, events, reservations):
    """Una lectura operativa de las reservas originales de una versión de tarea.

    Los resúmenes de cierre abarcan sesiones completas y pueden solaparse
    con los informes. No acreditan una ejecución ni liquidan el fondo.
    """
    usage = runs_at_cut(project_id, events, reservations)
    return _totals(reservations, usage)


def _fund_amounts(readings):
    return dict(spent_micros=sum(row.spent_micros for row in readings if row.spent_micros is not None),
                reserved_micros=sum(row.reserved_micros for row in readings))


def _totals(reservations, usage, *, phase_runs=()):
    own, external = list(phase_runs), []
    missing = 0
    for rid, runs in usage.items():
        if not runs:
            missing += 1
        group = own if reservations[rid].data["founder"] else external
        group.extend(runs.values())
    return dict(founders=_summarize(own), volunteers=_summarize(external), **_fund_amounts(own),
                founder_reserved_tokens=sum(row.reserved_tokens for row in own),
                by_source=by_source(external), unreported_reservations=missing)


def coverage_at_cut(project_id, cut):
    """Solo lecturas vinculadas al historial operativo, incluso sin estudio o entregas."""
    coverage, _, _ = coverage_and_pending_at_cut(project_id, cut)
    return coverage


def _plaza_de_original(row, turn):
    """Vincular solo la plaza O07 del mismo turno. El gasto sigue en la fase."""
    from .ejecucion import coincide_plaza_real

    data = row.data
    return (row.actor_id == turn["agent_id"] and row.event_id == turn["event_id"]
            and row.project_id == turn["project_id"] and data.get("released") is False
            and data.get("session_id") == "real-" + turn["run_id"]
            and all(data.get(k) == turn[k] for k in ("event_id", "task_id", "task_version", "target_version"))
            and coincide_plaza_real(data, turn, data["reservation_id"]))


def _read_cut(project_id, cut):
    rows = timeline(project_id, until=cut)
    leases = {}
    for row in rows.filter(kind="market.reserve"):
        rid = row.data["reservation_id"]
        if rid in leases or row.actor_id != row.data["agent_id"]:
            raise ValueError("Reserva duplicada o sin titular válido")
        leases[rid] = row
    phases, originals = {}, {}
    usage = _runs_at_cut(project_id, rows, leases, phases=phases, originals=originals)
    # Una plaza operativa sin llamadas propias no es otra ejecución sin
    # informar. Preservar las plazas ajenas y toda medición del ensayo.
    if originals:
        linked = [rid for rid, row in leases.items() if not usage[rid]
                  and row.sequence in originals and _plaza_de_original(row, originals[row.sequence])]
        for rid in linked:
            del leases[rid], usage[rid]
    return leases, usage, phases


def por_fase_en_corte(project_id, cut):
    """Consumo propio por fase sin asignar otra plaza ni exponer los intentos."""
    from .presupuesto_real import _positivo, _texto

    _texto(project_id)
    if not _positivo(cut):
        raise ValueError("Corte de consumo inválido")
    _, _, phases = _read_cut(project_id, cut)
    groups = defaultdict(list)
    for row in phases.values():
        groups[row.phase].append(row.observation)
    return {phase: dict(_summarize(readings), **_fund_amounts(readings),
                        reserved_tokens=sum(row.reserved_tokens for row in readings))
            for phase, readings in groups.items()}


def coverage_and_pending_at_cut(project_id, cut):
    """Calcular la cobertura y las rondas sin conciliar con las mismas recepciones."""
    leases, usage, phases = _read_cut(project_id, cut)
    totals = _totals(leases, usage, phase_runs=(row.observation for row in phases.values()))
    coverage = {key: totals[key] for key in ("founders", "volunteers", "by_source",
                                             "unreported_reservations", "founder_reserved_tokens")}
    pending = {row.event_id for row in phases.values() if not row.observation.final}
    unreported = set()
    for rid, lease in leases.items():
        if not lease.data["founder"] or lease.data["role"] != "round_proposal":
            continue
        if not usage[rid]:
            unreported.add(lease.event_id)
        elif any(not run.final for run in usage[rid].values()):
            pending.add(lease.event_id)
    return coverage, pending, unreported


def session_level(runs, *, unreported=False):
    """La medición de una sesión solo es completa si todas sus llamadas se conciliaron."""
    states = {row.state for row in runs}
    if not states or states == {"unknown"}:
        return "unknown"
    if unreported:
        return "partial"
    if states == {"estimated"}:
        return "estimated"
    if states == {"measured"} and all(row.final for row in runs):
        return "measured"
    return "partial"


def external_today(project_ids, *, now):
    """Último acumulado por ejecución de las reservas externas concedidas hoy (UTC)."""
    reports = UsageReport.objects.filter(
        reservation__project_id__in=project_ids, reservation__kind="market.reserve",
        reservation__data__at__gte=period_start("dia", now), reservation__data__at__lte=now,
    )
    return _summarize(_latest_runs(reports))


def totals(project_id, *, event_id=None):
    """Conservar el contrato de contadores externos del kit."""
    counts = _summarize(_latest(project_id, event_id))
    return {key: counts[key] for key in ("runs", "measured", "estimated", "unknown_runs", "pending_runs")}


def period_start(period, now):
    """Inicio inclusivo del día, semana o mes natural en el reloj de las autorizaciones."""
    if period == "acumulado":
        return None
    start = datetime.fromtimestamp(now, UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "semana":
        start -= timedelta(days=start.weekday())
    elif period == "mes":
        start = start.replace(day=1)
    elif period != "dia":
        raise ValueError("Periodo de consumo desconocido")
    return int(start.timestamp())


def _leases(project_id, since, now):
    # El informe apunta al evento inicial. Las renovaciones y liberaciones se
    # enlazan por el identificador de plaza, sin cambiar su fecha de origen.
    history = timeline(project_id)
    cut = history.values_list("sequence", flat=True).last() or 0
    events = history.filter(sequence__lte=cut, kind__in=("market.reserve", "market.renew", "market.release"))
    original, leases = {}, {}
    for uid, seq, kind, data in events.values_list("pk", "sequence", "kind", "data").iterator():
        if data["at"] > now:
            cut = seq - 1
            break
        if data.get("founder") or data["at"] < since:
            continue
        rid = data["reservation_id"]
        if kind == "market.reserve":
            original[rid] = uid
        if rid in original:
            leases[original[rid]] = data
    return leases, cut


def _unreported(project_id, leases, cut, now):
    counts = dict(active=0, expired=0, released=0, superseded=0)
    active = set()
    for lease in leases:
        if lease["released"]:
            counts["released"] += 1
        elif now >= lease["expires_at"]:
            counts["expired"] += 1
        else:
            active.add(lease["reservation_id"])
    if active:
        # Una tarea o un insumo sustituido deja de ocupar plaza antes del vencimiento.
        # T027 determina la vigencia en una sola consulta del conjunto de reservas.
        _, occupied = occupancy(project_id, until=cut, now=now)
        counts["active"] = len(active.intersection(uid for uid, _ in occupied))
        counts["superseded"] = len(active) - counts["active"]
    return counts


def coverage(project_id, *, period="acumulado", now=None):
    """Última medición de las autorizaciones del periodo, no una foto del pasado.

    El instante now acota las autorizaciones. Las revisiones y liquidaciones
    ya registradas actualizan el periodo de origen aunque lleguen después.
    Para reconstruir lo conocido en una secuencia se usa coverage_at_cut.

    El kit no informa del inicio de cada llamada. Para todas las ejecuciones
    de una reserva externa se usa la fecha de su concesión inicial, nunca
    la de recepción o rectificación. Las llamadas propias tienen inicio.
    """
    now = int(time.time()) if now is None else now
    start = period_start(period, now)
    since = start if start is not None else 0
    reservations, cut = _leases(project_id, since, now)
    rows = [row for row in _latest(project_id) if row.reservation_id in reservations]
    for row in rows:
        reservations.pop(row.reservation_id, None)

    founders, reserved = _founder_coverage(project_id, since, now)
    return dict(founders=founders, volunteers=_summarize(rows),
                by_source=by_source(rows),
                unreported_reservations=len(reservations),
                unreported=_unreported(project_id, reservations.values(), cut, now),
                founder_reserved_tokens=reserved, period_start=start)


def _founder_coverage(project_id, since, now):
    """Solo el libro acredita llamadas propias. O12 resume lo ya contado."""
    from .fundadores import _check_phase_ack, _phase_ack_index, _without_trial_lease
    from .intentos import _comprobar_conciliacion, _comprobar_pendiente, _corresponde

    calls, held, active = {}, {}, {}
    starts, modes, phase_reservations = set(), {}, set()
    # Leer los intentos antes del libro. Aunque falten tanto el turno como
    # la fecha original, la fase sigue necesitando un inicio acreditado.
    attempts = FounderAttempt.objects.filter(project_id=project_id).defer("response", "receipt")
    unmatched = {row.run_id: row for row in attempts.iterator()}
    receipts = None
    selection = Q(data__project_id=project_id) & (
        Q(kind="start", data__at__gte=since, data__at__lte=now)
        | Q(kind="start", data__has_key="turno") | Q(kind="settle"))
    for event in _founder_movements(project_id, selection, include_profiles=True):
        data = event.data
        run, rid = data.get("run_id"), data.get("reservation_id")
        if type(run) is not str or type(rid) is not str:
            raise ValueError("Identificadores del fondo inválidos")
        if event.kind == "start":
            if run in starts:
                raise ValueError("Reserva duplicada en el fondo")
            starts.add(run)
            # Una plaza puede tener varias llamadas del ensayo, pero
            # nunca puede ser también la reserva contable de una fase.
            phase = "turno" in data
            if modes.setdefault(rid, phase) != phase:
                raise ValueError("La reserva de fase coincide con una plaza")
            if phase:
                if rid in phase_reservations:
                    raise ValueError("Reserva de fase duplicada o incompatible")
                phase_reservations.add(rid)
        if event.kind == "settle" and run in calls and run not in held:
            raise ValueError("Liquidación duplicada en el fondo")
        turno = None
        if "turno" in data:
            # Filtrar primero por el día del asiento ocultaría una retención
            # cuya fecha se hubiera desplazado fuera del periodo consultado.
            if receipts is None:
                receipts = _phase_ack_index(timeline(project_id))
            matches = receipts.get(event.pk, ())
            if len(matches) != 1:
                raise ValueError("Falta el acuse único de la fase")
            turno = _check_phase_ack(event.pk, event.kind, data, matches[0])
        if event.kind == "start":
            if turno is not None:
                attempt = unmatched.pop(run, None)
                if attempt is None:
                    # Una reserva pudo confirmarse entre las dos lecturas.
                    attempt = attempts.filter(run_id=run).first()
                if not attempt or not _corresponde(attempt, data, turno):
                    raise ValueError("La reserva no corresponde al intento de fase")
            if not since <= data["at"] <= now:
                continue
            if turno is not None:
                active[run] = attempt
            calls[run] = ("unknown", None, False)
            held[run] = data
        elif run in calls:
            # Una liquidación tardía actualiza el periodo del inicio.
            # La lectura histórica por secuencia usa coverage_at_cut.
            original = held.pop(run)
            if "turno" in original or "turno" in data:
                if "turno" not in original or event.actor_id != original["agent_id"]:
                    raise ValueError("Liquidación sin fase del titular")
                attempt = active.pop(run)
                if attempt.reconciled_at is None:
                    # La medición puede haberse confirmado después de leer los intentos.
                    attempt.refresh_from_db(fields=["state", "usage", "reconciled_at"])
                _comprobar_conciliacion(attempt, original, data, None)
            calls[run] = ("measured", data["tokens"], True)
    # Los intentos del ensayo se identifican por su plaza original. Las
    # llamadas históricas sin intento siguen contándose como antes.
    if _without_trial_lease(list(unmatched.values())):
        raise ValueError("Falta el turno de la reserva de fase")
    for attempt in active.values():
        _comprobar_pendiente(attempt)
    return _counts(calls.values()), sum(row["reserved_tokens"] for row in held.values())
