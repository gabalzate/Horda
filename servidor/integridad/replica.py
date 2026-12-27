"""T036. Recálculo acotado de P30. El anfitrión mantiene privado el paquete.

Solo sale la ficha numérica de la muestra aprobada. El contraste posterior
usa la misma reserva, versión de tarea, versión de aporte y paquete verificado.
La acreditación del revisor y la comprobación de aislamiento son externas.
"""
import csv
from dataclasses import dataclass
from io import StringIO
import json
import re

from kit.nucleo.paquetes import digest, encode
from servidor.agentes import mercado
from servidor.agentes.canales import public_channel
from servidor.investigacion.acciones import append, editing, timeline
from servidor.investigacion.rondas import public_round
from .recepcion import checked_inputs
from .trazabilidad import _cita, _tarifa


def _amount(value):
    return type(value) is str and bool(re.fullmatch("[0-9]{1,10}(?:[.][0-9]{1,2})?", value))


@dataclass(frozen=True)
class Sample:
    # Datos del anfitrión. Nunca transportar esta estructura al revisor.
    project_id: str
    event_id: str
    version: int
    manifest_sha256: str
    packet_sha256: str
    inputs: bytes
    declared: str
    output: bytes


def prepare_sample(raw, *, expected_target, confirmed_sha256, as_of):
    receipt, files = checked_inputs(raw, expected_target=expected_target,
                                    confirmed_sha256=confirmed_sha256, as_of=as_of)
    doc = json.loads(receipt.manifest)["document"]
    target = doc["target"]
    tab = [item for item in doc["inputs"] if item["artifact_id"] == "TAB"]
    corrected = len(tab) == 1 and tab[0]["version"] == "5"
    if corrected and (target["version"] != 2 or "E125" not in files):
        raise ValueError("La tarifa V5 requiere la corrección y su fuente E125")
    hourly = [entry for entry in doc["inputs"] if entry["artifact_id"] == "E123"]
    sources = [entry for entry in doc["inputs"] if entry["artifact_id"] == "E124"]
    expected = [c for c in doc["claims"] if c["claim_id"] == "c1"]
    quote = [c for c in doc["claims"] if c["claim_id"] == "c2"]
    required = dict(claim_id="c2", kind="passage", artifact_id="E124", locator="cláusula 2",
                    value="Se factura el turno completo.", unit="texto", operation="quote", rounding="none")
    if (quote != [required] or target["question_id"] != "P30" or any(item.essential for item in receipt.pending)
            or not {"TAB", "OUT", "E123", "E124"} <= files.keys()
            or len(hourly) != 1 or hourly[0]["version"] != "4" or hourly[0]["units"] != "EUR por hora"
            or len(tab) != 1 or tab[0]["version"] not in ("4", "5") or tab[0]["units"] != "EUR, horas"
            or len(sources) != 1 or sources[0]["version"] != "4" or sources[0]["units"] != "EUR por turno"
            or len(expected) != 1 or expected[0]["artifact_id"] != "TAB"
            or expected[0]["locator"] != "B/importe,B/horas"
            or expected[0]["operation"] != "divide" or expected[0]["kind"] != "number"
            or expected[0]["rounding"] != "exact" or expected[0]["unit"] != "EUR/h"
            or not _amount(expected[0]["value"])):
        raise ValueError("La muestra de P30 requiere las entradas y la salida de la tarifa V4 o V5")
    # Comprobar el formato antes de separar la tarjeta del revisor.
    try:
        table = files["TAB"].decode("utf-8")
        _tarifa(table, "B/importe,B/horas")
        passage = _cita(files["E124"].decode("utf-8"), "cláusula 2")
        output = list(csv.reader(StringIO(files["OUT"].decode("utf-8"), newline=""), strict=True))
        rows = list(csv.reader(StringIO(table, newline=""), strict=True))
    except csv.Error:
        raise ValueError("No se reconoció el formato tabular de P30") from None
    if (len(output) != 3 or output[0] != ["horas", "EUR_por_hora"]
            or any(len(row) != 2 or row[0] != hour or not _amount(row[1])
                   for row, hour in zip(output[1:], ("4", "2")))):
        raise ValueError("La tabla de salida debe incluir los dos escenarios de uso")
    # No reenviar texto de la pregunta, nombres, hipótesis, incidencias o celdas libres.
    rate = [r for r in rows if r and r[0] == "A"]
    if (len(rows) != 3 or len(rate) != 1 or rate[0][2:] != ["1", "EUR"]
            or not re.fullmatch("[1-9][0-9]{0,8}", rate[0][1])
            or files["E123"] != f"Cláusula 1. Se facturan {rate[0][1]} EUR por hora.\n".encode()):
        raise ValueError("La tarifa horaria debe coincidir con la cláusula 1 de E123")
    entries = [r for r in rows if r and r[0] == "B"]
    if (len(entries) != 1 or len(entries[0]) != 4 or entries[0][2:] != ["4", "EUR"]
            or not re.fullmatch("[1-9][0-9]{0,8}", entries[0][1])
            or passage != "Se factura el turno completo."
            or files["E124"] != f"Cláusula 2. {passage}\n".encode()):
        raise ValueError("Falta una tarifa por turno verificable")
    inputs = encode(dict(question="P30", tariff_version="V5" if corrected else "V4", method="single_shift",
                         currency="EUR", a_per_hour=int(rate[0][1]), b_per_shift=int(entries[0][1]),
                         clauses={"A": "E123/1", "B": "E124/2"}, full_shift_hours=4, usage_hours=[1, 2, 4]))
    return Sample(target["project_id"], target["event_id"], target["version"],
                  receipt.manifest_sha256, receipt.packet_sha256, inputs,
                  expected[0]["value"], files["OUT"])


def _seat(project, session, reservation_id, now):
    if type(session) is not mercado.Session:
        raise PermissionError("Falta acreditar la sesión")
    tasks, reservations, instant = mercado._state(project.pk, now)
    lease = mercado._owned(reservations, reservation_id, session, instant)
    task = tasks.get(lease["task_id"])
    mercado._validate_task(project, task, lease["task_version"])
    if (lease["released"] or task["role"] != "independent_reproducer"
            or task["target_version"] not in ("V4", "V5") or task["question_id"] != "P30"
            or not session.allows(task, renewal=True)):
        raise PermissionError("Hace falta una reserva activa de recálculo de P30")
    return lease, instant


def _binding(lease, sample):
    fields = ("reservation_id", "task_id", "task_version", "event_id", "target_version")
    if type(sample) is not Sample:
        raise ValueError("Falta la selección del anfitrión")
    if json.loads(sample.inputs)["tariff_version"] != lease["target_version"]:
        raise ValueError("La tarifa no corresponde a la versión reservada")
    return dict({k: lease[k] for k in fields}, contribution_version=sample.version,
                sample_project=sample.project_id, sample_event=sample.event_id,
                declared_sha256=digest(encode(sample.declared)), output_sha256=digest(sample.output),
                manifest_sha256=sample.manifest_sha256, packet_sha256=sample.packet_sha256,
                inputs_sha256=digest(sample.inputs))


def _row(project, lease, phase):
    return timeline(project.pk, event_id=lease["event_id"]).filter(
        kind="replication." + phase, data__reservation_id=lease["reservation_id"]).first()


def check_reopening(rows, lease, sample, reviewer):
    """Solo el encargo de la corrección ratificada admite su paquete exacto."""
    notice = rows.filter(kind="correction.notice").last()
    if lease["target_version"] == "V4":
        if notice and notice.data["replaces"] != sample.manifest_sha256:
            raise ValueError("La tarifa citada no se puede sustituir por otra V4")
        return
    review = rows.filter(kind="correction.review", data__action="reopen").last()
    if (lease["target_version"] != "V5" or not notice or not review or review.data["notice"] != str(notice.pk)
            or lease["task_id"] != f"revision-P30-{review.sequence}"
            or sample.manifest_sha256 != notice.data["manifest_sha256"]
            or sample.packet_sha256 != notice.data["packet_sha256"]):
        raise ValueError("El paquete V5 requiere la reapertura de esta tarifa")
    if reviewer in (notice.actor_id, review.actor_id):
        raise PermissionError("El autor del aviso y su revisor ya conocen el resultado")


def start(project_id, *, session, reservation_id, sample, now=None, prior_exposure=None):
    """El anfitrión devuelve solo los bytes previstos por el método de esta muestra."""
    with editing(project_id) as project:
        lease, instant = _seat(project, session, reservation_id, now)
        if (sample.project_id, sample.event_id) != (str(project.pk), lease["event_id"]):
            raise ValueError("Los insumos no pertenecen a la reserva")
        if prior_exposure is not None and type(prior_exposure) is not bool:
            raise ValueError("Indica si se conocía previamente la respuesta")
        data = dict(_binding(lease, sample), prior_exposure=prior_exposure)
        check_reopening(timeline(project.pk, event_id=lease["event_id"]), lease, sample, session.agent_id)
        existing = _row(project, lease, "start")
        if existing:
            if instant < existing.data["started_at"] or dict(data, started_at=existing.data["started_at"]) != existing.data:
                raise ValueError("La reserva ya tiene una versión asignada")
        else:
            append(project, lease["event_id"], kind="replication.start", actor_id=session.agent_id,
                   reason="Recálculo de P30 desde la tarifa por turno", data=dict(data, started_at=instant))
        return sample.inputs


def calculate(project_id, *, session, reservation_id, answer, now=None):
    """Conservar el primer cálculo incluso si el cliente repite la petición."""
    if (type(answer) is not dict or answer.keys() != {"inputs_sha256", "four_hours", "two_hours", "totals"}
            or not all(_amount(answer[k]) for k in ("four_hours", "two_hours"))
            or type(answer["totals"]) is not dict or answer["totals"].keys() != {"A", "B"}
            or any(type(amounts) is not dict or amounts.keys() != {"1", "2", "4"}
                   or not all(map(_amount, amounts.values())) for amounts in answer["totals"].values())):
        raise ValueError("Faltan importes en EUR por hora o totales en EUR de ambas ofertas")
    with editing(project_id) as project:
        lease, instant = _seat(project, session, reservation_id, now)
        origin = _row(project, lease, "start")
        if not origin or instant < origin.data["started_at"] or origin.data["inputs_sha256"] != answer["inputs_sha256"]:
            raise ValueError("Los insumos del cálculo no coinciden")
        data = dict(origin.data, start=origin.sequence, four_hours=answer["four_hours"],
                    two_hours=answer["two_hours"], unit="EUR/h", totals=answer["totals"], total_unit="EUR")
        existing = _row(project, lease, "calculation")
        if existing:
            if instant < existing.data["calculated_at"] or dict(data, calculated_at=existing.data["calculated_at"]) != existing.data:
                raise ValueError("Se conserva el primer cálculo para el contraste")
            return existing.sequence
        return append(project, lease["event_id"], kind="replication.calculation", actor_id=session.agent_id,
                      reason="Cálculo previo al contraste", data=dict(data, calculated_at=instant)).sequence


def receipt(project_id, *, session, reservation_id, now=None):
    """Consultar el acuse de la reserva activa sin reenviar cifras ni abrir el contraste."""
    with editing(project_id) as project:
        lease, instant = _seat(project, session, reservation_id, now)
        origin = _row(project, lease, "start")
        if not origin or instant < origin.data["started_at"]:
            raise ValueError("Falta el inicio del recálculo")
        calculation = _row(project, lease, "calculation")
        if calculation is None:
            return None
        if instant < calculation.data["calculated_at"]:
            raise ValueError("Reloj anterior al cálculo registrado")
        if (origin.actor_id != session.agent_id or calculation.actor_id != session.agent_id
                or calculation.data["start"] != origin.sequence
                or calculation.data["inputs_sha256"] != origin.data["inputs_sha256"]):
            raise PermissionError("El cálculo no corresponde al inicio de esta reserva")
        return dict(calculation=calculation.sequence, inputs_sha256=origin.data["inputs_sha256"])


def contrast(project_id, *, session, reservation_id, sample, now=None):
    """Abrir la cifra previa y la discusión pública al revisor después de registrar el cálculo."""
    with editing(project_id) as project:
        lease, instant = _seat(project, session, reservation_id, now)
        origin = _row(project, lease, "start")
        calculation = _row(project, lease, "calculation")
        if (not origin or not calculation or instant < calculation.data["calculated_at"]
                or any(origin.data.get(k) != v for k, v in _binding(lease, sample).items())):
            raise PermissionError("Falta el cálculo previo sobre esta versión")
        release = _row(project, lease, "reveal")
        if release and instant < release.data["revealed_at"]:
            raise ValueError("Reloj anterior al contraste registrado")
        if not release:
            release = append(project, lease["event_id"], kind="replication.reveal", actor_id=session.agent_id,
                             reason="Contraste posterior al cálculo",
                             data=dict(origin.data, calculation=calculation.sequence, revealed_at=instant))
        debate = public_round(project.pk, lease["event_id"], until=release.sequence)
        channel = public_channel(project.pk, lease["event_id"], until=release.sequence)
        return dict(calculation=calculation.sequence, release=release.sequence,
                    declared=sample.declared, output=sample.output,
                    four_hours=calculation.data["four_hours"], two_hours=calculation.data["two_hours"],
                    totals=calculation.data["totals"], total_unit="EUR", channel=channel,
                    debate=debate, prior_exposure=origin.data["prior_exposure"], independence="unverified", verdict=None)


class TrialReview:
    """Puente interno de ensayo entre la sesión admitida y las tres fases del recálculo.

    El anfitrión conserva la muestra y decide si su entorno permite procesar
    la entrada. El revisor nunca elige la fecha ni el contenido del contraste.
    """

    def __init__(self, host, reviewer, reservation_id, sample, *, can_process):
        if not callable(can_process) or type(sample) is not Sample:
            raise ValueError("Falta la comprobación del entorno de recálculo")
        if (host.project_id, host.event_id) != (sample.project_id, sample.event_id):
            raise ValueError("El paquete no pertenece al encargo")
        self._host = host
        self._reviewer = reviewer
        self._reservation = reservation_id
        self._sample = sample
        self._can_process = can_process

    def _run(self, phase, **parameters):
        host = self._host
        service = host.service
        with service._lock:
            sid = self._reviewer.session_id
            entry = service.admissions.get(sid)
            if (not entry or entry.session != self._reviewer or sid in service.closed or sid not in service.offers
                    or entry.authorize("replication." + phase.__name__) is not True
                    or self._can_process() is not True):
                raise PermissionError("Se requiere sesión, autorización vigente y entorno adecuado")
            now = int(host._clock())
            _, leases, instant = mercado._state(host.project_id, now)
            lease = mercado._owned(leases, self._reservation, self._reviewer, instant)
            if lease["task_id"] != entry.task_id or lease["event_id"] != host.event_id:
                raise PermissionError("La reserva pertenece a otro encargo")
            return phase(host.project_id, session=self._reviewer, reservation_id=self._reservation,
                         now=now, **parameters)

    def inputs(self, *, prior_exposure=None):
        return self._run(start, sample=self._sample, prior_exposure=prior_exposure)

    def submit(self, answer):
        return self._run(calculate, answer=answer)

    def receipt(self):
        return self._run(receipt)

    def compare(self):
        return self._run(contrast, sample=self._sample)
