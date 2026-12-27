"""T048. Lecturas administrativas de ensayo. Sin consultas a proveedores ni cargos."""
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
from uuid import UUID

from django.db.models import Case, Count, Max, Q, When
from django.utils.translation import gettext_noop

from servidor.agentes.publicaciones import PUBLICATIONS
from servidor.integridad.dictamen import state
from servidor.investigacion.acciones import append, editing, text, timeline
from servidor.investigacion.ayuda import authorized_consumers, availability, open_cases, requests
from servidor.investigacion.grafo import STRUCTURE_EVENTS, decision_cut, snapshot, walk_cuts
from servidor.investigacion.rondas import planning_permit
from .estado import is_paused, require_active
from .proyectos import control_access, require_administrator


CHARGE_LABELS = {
    "hosting": gettext_noop("Alojamiento"),
    "backups": gettext_noop("Copias de seguridad"),
    "traffic": gettext_noop("Tráfico"),
    "shared": gettext_noop("Recursos compartidos"),
}
HISTORY_SIZE = 6


class InvalidComparison(ValueError):
    """La selección no corresponde a dos cortes ordenados del proyecto."""


def task_usage(project_id, task_id, task_version, *, user, until=None):
    """Consumo operativo de una convocatoria del ensayo conectado al corte.

    Se cuentan solo movimientos con recepción en el historial del proyecto.
    Los gastos de infraestructura de overview corresponden al proyecto entero.
    """
    from servidor.agentes import consumo

    require_administrator(user)
    scope = dict(data__task_id=text(task_id, "Tarea", 128),
                 data__task_version=text(task_version, "Versión", 128))
    cut = timeline(project_id, until=until).values_list("sequence", flat=True).last()
    if cut is None:
        return None
    rows = timeline(project_id, until=cut)
    task = rows.filter(kind="market.publish", **scope).first()
    if not task or task.data.get("visible_from", task.sequence) > cut:
        return None
    events = rows.filter(event_id=task.event_id, sequence__gt=task.sequence)
    reservations = {}
    for lease in events.filter(kind="market.reserve", **scope):
        data = lease.data
        rid = data["reservation_id"]
        if (rid in reservations or lease.actor_id != data["agent_id"]
                or data["target_version"] != task.data["target_version"]):
            raise ValueError("Reserva duplicada o incompatible con la convocatoria")
        reservations[rid] = lease
    return dict(cut=cut, task_id=task_id, task_version=task_version,
                question_id=task.data["question_id"], target_version=task.data["target_version"],
                **consumo.task_totals(project_id, events, reservations))


def tracking_usage(project_id, tracking_id, *, user, until=None):
    """Lectura administrativa de una colaboración del ensayo conectado.

    La URL identifica la entrada al canal. Las llamadas se atribuyen por
    reserva original, incluso si dos comprobantes citan la misma ejecución.
    La declaración de O12 puede solaparse con ellas y se devuelve aparte.
    """
    from servidor.agentes import canales, consumo

    require_administrator(user)
    try:
        uid = UUID(str(tracking_id))
    except ValueError:
        return None
    last = timeline(project_id, until=until).last()
    if not last:
        return None
    rows = timeline(project_id, until=last.sequence)
    joined = rows.filter(pk=uid, kind="channel.join").first()
    if not joined:
        return None
    link = canales._receipt(joined)["tracking_url"]
    events = rows.filter(event_id=joined.event_id, actor_id=joined.actor_id, sequence__gt=joined.sequence)
    reservations = {}
    for lease in events.filter(kind="market.reserve", data__tracking_url=link):
        data = lease.data
        if data["reservation_id"] in reservations:
            raise ValueError("Reserva duplicada en el seguimiento")
        if (data["agent_id"] != joined.actor_id
                or sha256(data["session_id"].encode()).hexdigest() != joined.data["session_key"]):
            raise ValueError("La reserva no corresponde al seguimiento")
        reservations[data["reservation_id"]] = lease
    closing = events.filter(kind="usage.declared", data__join_sequence=joined.sequence).first()
    groups = {row.data["founder"] for row in reservations.values()}
    if closing:
        groups.add(closing.data["founder"])
    if len(groups) > 1:
        raise ValueError("El seguimiento mezcla fondos distintos")
    usage = consumo.runs_at_cut(project_id, events, reservations)
    runs = [run for series in usage.values() for run in series.values()]
    missing = sum(not series for series in usage.values())
    return dict(cut=last.sequence, tracking_url=link, question_id=joined.data["question_id"],
                version=joined.data["version"], founder=next(iter(groups), None),
                declared=closing.data["tokens"] if closing else None,
                level=consumo.session_level(runs, unreported=bool(missing)),
                by_source=consumo.by_source(runs), unreported_reservations=missing)


def _count(value):
    if type(value) is not int or not 0 <= value < 2**53:
        raise ValueError("Se requiere una cantidad entera no negativa")
    return value


def _check_review_usage(data):
    text(data.get("source"), "Origen de la medición", 128)
    if data.get("tokens") is None and data.get("cents") is None:
        raise ValueError("Falta una medición")
    for amount in (data.get("tokens"), data.get("cents")):
        if amount is not None:
            _count(amount)


def review_measurements(records, assessments):
    """Conservar la primera lectura válida posterior a cada dictamen del mismo expediente."""
    reviews = {str(row.pk): row for row in assessments if row.kind in ("help.review", "help.opinion")}
    readings = {}
    for row in records.filter(kind="admin.review_usage"):
        data = row.data
        uid = data.get("review_id")
        review = reviews.get(uid) if isinstance(uid, str) else None
        if (not review or uid in readings or row.sequence <= review.sequence or row.event_id != review.event_id
                or data.get("request_id") != review.data["request_id"]):
            continue
        try:
            _check_review_usage(data)
        except ValueError:
            continue
        readings[uid] = row
    return readings


def record_review_usage(project_id, request_id, *, user, review_id, source, tokens=None, cents=None):
    """Una lectura de ensayo por dictamen, sin cargos ni imputación al fondo o al kit."""
    actor = require_administrator(user)
    data = dict(review_id=review_id, request_id=request_id, source=source, tokens=tokens, cents=cents)
    _check_review_usage(data)
    with editing(project_id) as project:
        require_active(project.pk)
        history = requests(project.pk).get(request_id, {}).get("assessment_history", ())
        review = next((row for row in history if row.kind in ("help.review", "help.opinion")
                       and str(row.pk) == review_id), None)
        if not review:
            raise ValueError("El dictamen no corresponde a esta solicitud")
        records = timeline(project.pk).filter(data__review_id=review_id)
        prior = review_measurements(records, [review]).get(review_id)
        if prior:
            if prior.data != data or prior.actor_id != actor:
                raise ValueError("Ya existe una lectura distinta para el dictamen")
            return prior
        return append(project, review.event_id, kind="admin.review_usage", actor_id=actor,
                      reason="Medición de la revisión de ensayo", data=data)


def capacity(*, at, quota_mib, used_mib, own_mib=None, growth_mib_day=None):
    """La previsión usa la velocidad de la cuota compartida, no la de un solo proyecto."""
    for number in (quota_mib, used_mib, own_mib, growth_mib_day):
        if number is not None:
            _count(number)
    if quota_mib == 0 or own_mib is not None and used_mib is not None and own_mib > used_mib:
        raise ValueError("Las mediciones de espacio son incompatibles")
    result = dict(quota=quota_mib, used=used_mib, own=own_mib, growth=growth_mib_day,
                  percent=None, bar=None, available=None, full_on=None, high=False, soon=False)
    if quota_mib is None or used_mib is None:
        return result
    available = max(0, quota_mib - used_mib)
    result.update(available=available, percent=100 * used_mib // quota_mib, bar=min(used_mib, quota_mib),
                  high=used_mib * 5 >= quota_mib * 4)
    if available == 0:
        result.update(full_on=at, soon=True)
    elif growth_mib_day:
        seconds = (available * 86400 + growth_mib_day - 1) // growth_mib_day
        result["soon"] = available < 30 * growth_mib_day
        if seconds < (datetime.max.replace(tzinfo=UTC) - at).total_seconds():
            result["full_on"] = at + timedelta(seconds=seconds)
    return result


def _charges(rows):
    """Importes en céntimos ya atribuidos al periodo y proyecto por el anfitrión."""
    if rows is None:
        return None
    if type(rows) is not list:
        raise ValueError("Detalle de costes inválido")
    seen = {}
    for row in rows:
        if type(row) is not dict or set(row) != {"ref", "category", "cents", "basis"}:
            raise ValueError("Falta la atribución de un cargo")
        ref = text(row["ref"], "Referencia", 128)
        text(row["basis"], "Criterio de atribución", 512)
        _count(row["cents"])
        if (type(row["category"]) is not str or row["category"] not in CHARGE_LABELS
                or ref != ref.strip() or seen.setdefault(ref, row) != row):
            raise ValueError("Cargo contradictorio o ajeno a infraestructura")
    return [seen[ref] for ref in sorted(seen)]


def record_sample(project_id, *, user, reading_id, start, source, storage, charges, complete,
                  cpu_percent=None, ram_mib=None):
    """Lectura privada de ensayo, con una fuente y un intervalo comunes.

    CPU (porcentaje de la capacidad) y RAM (MiB) son medias enteras
    del intervalo. El espacio refleja el uso al cierre. La cobertura
    de los cargos es independiente de la disponibilidad de las métricas.
    """
    actor = require_administrator(user)
    text(reading_id, "Lectura", 128)
    text(source, "Fuente de ensayo", 256)
    if (not isinstance(start, datetime) or start.utcoffset() is None or start > datetime.now(UTC)
            or type(complete) is not bool or complete and charges is None):
        raise ValueError("Revisa el periodo y la cobertura de la medición")
    if (type(storage) is not dict or not {"quota_mib", "used_mib"} <= storage.keys()
            or not storage.keys() <= {"quota_mib", "used_mib", "own_mib", "growth_mib_day"}):
        raise ValueError("Lectura de espacio inválida")
    capacity(at=datetime.now(UTC), **storage)
    data = dict(reading_id=reading_id, start=start.astimezone(UTC).isoformat(), source=source,
                storage=storage, charges=_charges(charges), complete=complete)
    # Omitir las magnitudes desconocidas conserva los reintentos de lecturas anteriores.
    if cpu_percent is not None:
        if _count(cpu_percent) > 100:
            raise ValueError("El uso de CPU debe estar entre 0 y 100")
        data["cpu_percent"] = cpu_percent
    if ram_mib is not None:
        data["ram_mib"] = _count(ram_mib)
    with editing(project_id) as project:
        history = timeline(project.pk).filter(kind="admin.resources")
        prior = history.filter(data__reading_id=reading_id).first()
        if prior:
            # Las lecturas anteriores conservan el orden de recepción.
            previous = dict(prior.data, charges=_charges(prior.data["charges"]))
            if previous != data or prior.actor_id != actor:
                raise ValueError("La lectura ya existe con otros datos")
            return prior.sequence
        entry = append(project, project.root_id, kind="admin.resources", actor_id=actor,
                       reason="Lectura de infraestructura del ensayo", data=data)
        return entry.sequence


def _first_confirmations(project_id, rows, atomic=None):
    """Las etiquetas de la demostración no acreditan dictámenes científicos."""
    first = {}
    for entry in rows.filter(kind="closure.verdict").select_related("event"):
        qid = entry.event.question_id
        if (atomic is not None and qid not in atomic) or qid in first:
            continue
        decision = state(project_id, entry.event_id, until=entry.sequence)
        if decision and decision["state"] == "confirmed":
            first[qid] = entry
    return first


def _confirmed(graph, first):
    eligible = {}
    for qid, entry in first.items():
        if (entry.sequence > graph.cut or qid not in graph.nodes
                or graph.nodes[qid]["decision"] != "atomic"):
            continue
        current = state(graph.project_id, graph.nodes[qid]["event_id"], until=graph.cut)
        if current and current["state"] == "confirmed":
            eligible[qid] = entry
    return eligible


def _measurement(reading):
    """Mantener juntos valores y procedencia, sin rellenar huecos con lecturas previas."""
    data = reading.data
    return dict(sequence=reading.sequence, start=datetime.fromisoformat(data["start"]),
                at=reading.occurred_at, source=data["source"], cpu_percent=data.get("cpu_percent"),
                ram_mib=data.get("ram_mib"), space=capacity(at=reading.occurred_at, **data["storage"]))


def _resources(rows, verdicts):
    # El proyecto y el corte ya limitan rows. La lectura adicional enlaza el tramo anterior.
    readings = list(rows.filter(kind="admin.resources").reverse()[:HISTORY_SIZE + 1])
    if not readings:
        return None
    history = [_measurement(row) for row in readings[:HISTORY_SIZE]]
    reading = readings[0]
    start = history[0]["start"]
    # La lectura fija el periodo. El corte del panel fija la vigencia.
    confirmed = sorted(qid for qid, first in verdicts.items()
                       if first.sequence <= reading.sequence and start <= first.occurred_at <= reading.occurred_at)
    charges = reading.data["charges"]
    complete = reading.data["complete"]
    amount = average = lines = None
    if charges is not None:
        lines = [dict(label=CHARGE_LABELS[c["category"]], ref=c["ref"], basis=c["basis"],
                      euros=Decimal(c["cents"]) / 100) for c in charges]
        amount = Decimal(sum(c["cents"] for c in charges)) / 100
        if confirmed and complete:
            average = (amount / len(confirmed)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    missing = [key for key, absent in (("confirmed", not confirmed), ("charges", not complete)) if absent]
    return dict(history[0], history=history, older=readings[-1].sequence if len(readings) > HISTORY_SIZE else None,
                charges=charges, lines=lines, amount=amount, average=average, missing=missing,
                confirmed=confirmed, complete=complete, partial=amount is not None and not complete)


def _coverage(graph, rows):
    atomic = {qid for qid, _, _ in decision_cut(graph).atomic}
    return atomic, _confirmed(graph, _first_confirmations(graph.project_id, rows, atomic))


def _comparison(graph, previous, atomic, verdicts):
    """Diferencias entre estados finales. Una baja de alcance no es una reapertura."""
    before, solved = _coverage(previous, timeline(graph.project_id, until=previous.cut))
    return dict(since=previous.cut, atomic=len(before), confirmed=len(solved),
                net=len(atomic) - len(before), added=sorted(atomic - before),
                removed=sorted(before - atomic), closed=sorted(verdicts.keys() - solved.keys()),
                reopened=sorted((solved.keys() & atomic) - verdicts.keys()))


def _input_comparison(previous, graph, current):
    """Comparar las ramas consumidoras sin copiar solicitudes ni dictámenes a la vista."""
    before = availability(previous.project_id, graph=previous)

    def status(tree, inputs, q):
        if q not in tree.nodes:
            return None
        return dict(version=tree.nodes[q]["version"], ready=inputs[q]["ready"], missing=inputs[q]["missing"])

    branches = {q for tree in (previous, graph) for q, links in tree.requirements.items() if links}
    return [dict(question=q, states=(status(previous, before, q), status(graph, current, q)))
            for q in sorted(branches)]


def input_changes(project_id, *, since, until):
    """Comparación mínima para la ficha de ayuda, sin actividad ni consumo."""
    graph = snapshot(project_id, until=until)
    previous = snapshot(project_id, until=since)
    return _input_comparison(previous, graph, availability(project_id, graph=graph))


def _evolution(graph, rows, change, end):
    """Recorrer la estructura una vez y conservar cada salto, incluso si se revierte."""
    since = change["since"]
    points = [(since, change["atomic"], change["confirmed"])]
    if since == graph.cut:
        return points
    first = _first_confirmations(graph.project_id, rows)
    kinds = ("tree.decision", "tree.merge", "tree.revision")
    if first:
        # Fuentes de vigencia de dictamen.state, incluidas correcciones,
        # requisitos y revisiones de independencia sin un nuevo cierre.
        kinds = (*STRUCTURE_EVENTS, *PUBLICATIONS, "closure.proposal", "closure.verdict",
                 "correction.notice", "correction.review", "help.request", "help.review", "help.use",
                 "independence.declaration", "independence.assessment")
    marks = rows.filter(sequence__gt=since, sequence__lt=graph.cut, kind__in=kinds)
    for tree in walk_cuts(graph.project_id, list(marks.values_list("sequence", flat=True))):
        counts = (sum(n["decision"] == "atomic" for n in tree.nodes.values()), len(_confirmed(tree, first)))
        if counts != points[-1][1:]:
            points.append((tree.cut, *counts))
    points.append((graph.cut, *end))
    return points


def _causes(graph, current):
    """Una caja por insumo. Una solicitud heredada por la raíz no es otra causa."""
    cases = requests(graph.project_id, until=graph.cut)
    events = {node["event_id"]: q for q, node in graph.nodes.items()}
    pending, accepted, consumers = defaultdict(list), defaultdict(list), defaultdict(list)
    for uid, case in cases.items():
        call = case["request"]
        origin = events.get(call.event_id)
        if not origin:
            continue
        item = dict(key=uid, public=call.data.get("public") is True)
        if item["public"]:
            item["title"] = call.data.get("title") or call.data["need"]
            if "objection_sequence" in call.data:
                item["objection_sequence"] = call.data["objection_sequence"]
        if case["accepted"]:
            # Otra solicitud abierta puede impedir trabajar incluso con permiso.
            item["authorized"] = authorized_consumers(graph, case)
            item["authorized_count"] = len(item["authorized"])
            accepted[origin].append(item)
        else:
            pending[origin].append(item)
    for question, dependencies in graph.requirements.items():
        for origin in dependencies:
            consumers[origin].append(question)
    groups = []
    for origin in sorted(set(pending) | set(consumers) | set(accepted),
                         key=lambda q: (not pending.get(q), not accepted.get(q), len(q), q)):
        branches = []
        for q in sorted(consumers[origin], key=lambda code: (len(code), code)):
            status = current[q]
            # Resolver una solicitud no despeja otra ni autoriza por sí
            # sola la entrega de la pregunta consumidora.
            remaining = [p for p in status["missing"] if p != origin or len(pending[origin]) > 1]
            branches.append(dict(question=q, ready=status["ready"], available=origin not in status["missing"],
                                 remaining=remaining, own=bool(pending[q])))
        groups.append(dict(origin=origin, pending=pending[origin], accepted=accepted[origin], branches=branches))
    return groups


OPERATIONAL_STATES = ("pausa", "espera_autorizacion", "insumos_pendientes", "confirmada",
                      "sin_convocatoria", "sin_propuestas", "deliberacion", "decidida")


def _version_times(graph, rows):
    """Primeros hitos desde el inicio de la ronda de cada versión visible al corte."""
    events = {node["event_id"]: q for q, node in graph.nodes.items()}
    milestones = {"round.initial": "proposal", "round.reveal": "reveal",
                  "tree.decision": "division", "market.reserve": "reservation"}
    versions = {q: dict(version=graph.nodes[q]["version"], start=None, **dict.fromkeys(milestones.values()))
                for q in events.values()}
    # Una reserva de planificación puede preceder a la decisión atómica del
    # mismo evento. Solo cuenta la plaza de una convocatoria de hoja publicada.
    calls = {}
    history = rows.filter(event_id__in=events, kind__in=("round.start", "market.publish", *milestones))
    # De las propuestas privadas solo se necesitan la secuencia y el instante.
    data = Case(When(kind__in=("tree.decision", "market.publish", "market.reserve"), then="data"))
    for row in history.only("event_id", "kind", "sequence", "occurred_at").annotate(detail=data).iterator():
        q = events[row.event_id]
        times = versions[q]
        if row.kind == "round.start":
            times["start"] = row.occurred_at
            continue
        if row.kind == "tree.decision" and row.detail["decision"] != "split":
            continue
        if row.kind in ("market.publish", "market.reserve"):
            task = (row.event_id, row.detail["task_id"], row.detail["task_version"])
            if row.kind == "market.publish":
                if "leaf_cut" in row.detail and row.detail["question_id"] == q:
                    calls[task] = row.detail.get("visible_from", row.sequence)
                continue
            if task not in calls or calls[task] > row.sequence:
                continue
        name = milestones[row.kind]
        if times[name] is None:
            start = times["start"]
            seconds = (row.occurred_at - start).total_seconds() if start and row.occurred_at >= start else None
            times[name] = dict(sequence=row.sequence, at=row.occurred_at, seconds=seconds)
    measured = {name: sum(item[name] is not None and item[name]["seconds"] is not None
                          for item in versions.values()) for name in milestones.values()}
    return dict(questions=len(versions), measured=measured, versions=versions)


def _operational(graph, rows, current, atomic, verdicts, causes):
    """Estado de las hojas atómicas y último avance publicado de cada versión."""
    paused = is_paused(graph.project_id, until=graph.cut)
    authorized, pending = defaultdict(set), set()
    for group in causes:
        origin = group["origin"]
        if group["pending"]:
            pending.add(origin)
        for case in group["accepted"]:
            authorized[origin].update(case["authorized"])

    # El evento identifica la versión de la pregunta. El objetivo de una
    # convocatoria puede llevar una etiqueta propia, por ejemplo «V1».
    events = {graph.nodes[q]["event_id"]: q for q in atomic}
    activity = {q: dict(advances=0, progress=None, proposals=0, decided=False, call=None) for q in atomic}
    kinds = ("handoff.progress", "closure.proposal", "closure.verdict", "market.publish")
    for row in rows.filter(event_id__in=events, kind__in=kinds):
        q = events[row.event_id]
        item = activity[q]
        if row.kind == "handoff.progress":
            item["advances"] += 1
            item["progress"] = row.occurred_at
        elif row.kind == "closure.proposal":
            item["proposals"] += 1
            item["decided"] = False
        elif row.kind == "closure.verdict":
            item["decided"] = True
        elif ("planning_start" not in row.data and row.data["question_id"] == q
              and row.data.get("visible_from", row.sequence) <= graph.cut):
            item["call"] = dict(sequence=row.sequence, task_id=row.data.get("task_id"),
                                task_version=row.data.get("task_version"), version=graph.nodes[q]["version"])

    counts = dict.fromkeys(OPERATIONAL_STATES, 0)
    leaves = []
    provisional = []
    for q in sorted(atomic, key=lambda code: (len(code), code)):
        item = activity[q]
        if (item["decided"] or item["proposals"]) and q not in verdicts:
            # Una corrección o retirada puede haber invalidado el último dictamen.
            decision = state(graph.project_id, graph.nodes[q]["event_id"], until=graph.cut)
            item["decided"] = bool(decision and decision["verdict_sequence"])
            if decision and decision["state"] == "provisional":
                provisional.append(q)
        origins = graph.requirements[q]
        reviewed = sorted(origin for origin in origins if origin in authorized)
        granted = [origin for origin in reviewed if q in authorized[origin]]
        awaiting = [origin for origin in reviewed if q not in authorized[origin]]
        waits = sorted(pending.intersection((*origins, q)))
        missing = list(current[q]["missing"])
        if paused:
            label = "pausa"
        elif awaiting:
            label = "espera_autorizacion"
        elif not current[q]["ready"]:
            label = "insumos_pendientes"
        elif q in verdicts:
            label = "confirmada"
        elif item["call"] is None:
            label = "sin_convocatoria"
        elif not item["proposals"]:
            label = "sin_propuestas"
        elif not item["decided"]:
            label = "deliberacion"
        else:
            label = "decidida"
        counts[label] += 1
        leaves.append(dict(question=q, version=graph.nodes[q]["version"], state=label, paused=paused,
                           missing=missing, awaiting=awaiting, pending=waits, granted=granted,
                           authorization=len(granted) if reviewed else None, **item))
    return dict(cut=graph.cut, paused=paused, counts=counts, leaves=leaves,
                times=_version_times(graph, rows), confirmed=sorted(verdicts), provisional=provisional)


# El seguimiento local no consulta el protocolo, las decisiones de participación
# ni la muestra del estudio. Tampoco exporta textos, sesiones o saldos globales.
_ACTIVITY = ("round.initial", "round.reveal", "round.comment", "tree.decision",
             "handoff.progress", "handoff.delivery", "closure.proposal", "closure.verdict",
             "trial.result", *PUBLICATIONS)


def _actor(kind):
    # No exponer el autor de un original privado ni vincular un alias a una sesión.
    if kind in ("tree.decision", "round.reveal"):
        return "Administración"
    if kind in ("closure.verdict", "trial.result"):
        return "Revisión"
    if kind in ("handoff.progress", "handoff.delivery"):
        return "Titular de la plaza"
    return "Participante"


def _condition(state, action, last):
    if state != "active":
        return state
    if action in ("connect_founders", "review_budget"):
        return "missing_resources"
    if action in ("complete_requirements", "review_request", "verify_receipts"):
        return "blocked"
    if last:
        return "work_recorded"
    return "created" if action == "enable" else "waiting"


def _public_people(graph, rows):
    from servidor.agentes import canales, relevo
    from servidor.investigacion.red import participant_labels

    links = canales.public_links([graph.project_id], until=graph.cut).get(graph.project_id, {})
    groups = defaultdict(dict)
    for join in rows.filter(pk__in=links, kind="channel.join"):
        groups[join.event_id][join.sequence] = (join.actor_id, links[join.pk]["alias"])
    people = defaultdict(list)
    for event, members in groups.items():
        people[event] = list(dict.fromkeys(participant_labels(members).values()))
    events = [node["event_id"] for node in graph.nodes.values()]
    for event, handoffs in relevo.public_leaf_handoffs(graph.project_id, events, until=graph.cut).items():
        for member in handoffs:
            if member["label"] not in people[event]:
                people[event].append(member["label"])
    return people


def _next_step(graph, node, history, context, offers, counts, historical, *, pending):
    """Preparar únicamente la lectura. El panel y el kit conservan sus propias autorizaciones."""
    from servidor.agentes import planificacion

    inputs = context["branches"][node["question_id"]]
    phase = node["decision"] or ("debate" if counts["round.reveal"] else "proposals")
    if history.filter(kind="trial.result").values_list("data__state", flat=True).last() == "confirmed":
        phase = "confirmed"

    def step(action, role, reason, instruction):
        return dict(phase=phase, action=action, responsible=role, reason=reason, next=instruction)

    if context["state"] == "finished":
        return step("finished", "Nadie", "Proyecto terminado.", "Consultar los resultados.")
    if context["state"] == "paused":
        return step("resume_project", "Administración", "Proyecto en pausa.", "Revisar la pausa y reanudar.")
    if phase == "confirmed":
        return step("review_result", "Lectores", "Respuesta confirmada.", "Consultar el resultado.")
    if phase == "split":
        return step("follow_children", "Participantes", "Pregunta dividida.", "Seguir las rondas de las hijas.")
    if not inputs["ready"]:
        if inputs["missing"]:
            return step("complete_requirements", "Participantes", "Faltan insumos de otras preguntas.",
                        "Completar los requisitos de " + ", ".join(inputs["missing"]) + ".")
        return step("review_request", "Administración", "Falta resolver una intervención.",
                    "Revisar la solicitud en el panel.")
    if phase == "atomic":
        if counts["closure.proposal"] and history.filter(
                kind__in=("closure.proposal", "closure.verdict")).last().kind == "closure.proposal":
            return step("review_closure", "Revisores", "Hay una propuesta de cierre.", "Revisar la propuesta.")
        if not offers["published"]:
            return step("publish_leaves", "Administración", "Hoja sin convocatoria.",
                        "Estimar el esfuerzo y publicar la tarea.")
        if offers["free"]:
            return step("await_reservation", "Participantes", "Hay plazas libres.",
                        "Consultar las hojas en el kit y elegir una tarea.")
        if offers["occupied"]:
            return step("await_result", "Titulares de las plazas", "Plazas reservadas.",
                        "Registrar el avance, entregar o ceder la plaza.")
        return step("check_offer", "Administración", "No hay plazas habilitadas.", "Revisar la convocatoria.")
    if phase == "reconsider":
        return step("reconsider", "Administración", "La decisión requiere ajustes.",
                    "Completar los criterios y volver a deliberar.")
    if pending:
        return step("pending_outcome", "Administración",
                    "Hay una llamada pendiente de conciliación. Se conserva su reserva.",
                    "Comprobar el resultado y el consumo antes de continuar esta ronda.")
    if phase == "debate":
        if not counts["round.comment"]:
            return step("discuss", "Participantes", "Originales revelados.", "Contrastar las propuestas.")
        return step("decide", "Administración", "Debate abierto.", "Justificar la decisión de estructura.")

    start = planificacion._visible_start(history, graph)
    if not start:
        return step("check_round", "Administración", "Ronda sin publicar.", "Revisar la activación.")
    permit = planning_permit(history, start.sequence)
    total = counts["round.initial"]
    if not permit:
        if total:
            return step("review_round", "Administración", "Originales de una ronda ajena al kit.",
                        "Continuar por la vía de origen.")
        return step("enable", "Administración", "Falta autorización para esta versión.",
                    "Fijar minutos, tokens y margen en el panel.")
    if total >= 2:
        if not planificacion.receipts_match(history):
            return step("verify_receipts", "Administración", "Acuses incompletos o incoherentes.",
                        "Verificar los depósitos.")
        return step("reveal", "Administración", "Hay originales independientes.", "Justificar la revelación.")
    # El fondo tiene su propio reloj y abarca varios proyectos. Nunca proyectar
    # su situación actual sobre un corte histórico del proyecto.
    if not historical:
        block = planificacion._block(graph, node, history, permit.data, None, context=context)
        if block == "fund_not_configured":
            return step("connect_founders", "Administración", "Falta un fondo vigente.",
                        "Revisar el periodo y conectar los perfiles.")
        if block:
            return step("review_budget", "Administración", "No hay margen garantizado para el turno.",
                        "Revisar el límite y las retenciones.")
    if not history.filter(kind="market.publish", data__planning_start=start.sequence).exists():
        return step("await_publication", "Administración", "Convocatoria aún sin publicar.",
                    "Comprobar el fondo y la publicación en el panel.")
    return step("kit_proposals", "Fundadores", f"Originales independientes recibidos · {total} de 2.",
                "Consultar el encargo y enviar un original propio desde el kit.")


def observe(project_id, *, cut=None):
    """Resumen del anfitrión local por proyecto y corte inclusivo, sin abrir una sesión."""
    from servidor.investigacion.queue import pending_tasks

    text(project_id, "Proyecto", 32)
    if cut is not None and (type(cut) is not int or not 1 <= cut < 2**63):
        raise ValueError("Corte inválido")
    graph = snapshot(project_id, until=cut)
    if not graph.cut or cut is not None and graph.cut != cut:
        raise ValueError("El corte no existe en el proyecto")
    result = _projection(graph, historical=cut is not None)
    # Los vencimientos de la cola solo se conocen para el presente.
    queue = None
    if cut is None:
        pending, active = pending_tasks(graph, datetime.now(UTC))
        queue = dict(pending=len(pending), active=len(active))
    return dict(result, live_queue=queue)


def _projection(graph, *, historical):
    """Una lectura para el panel y el kit, sin anticipar movimientos al corte."""
    from servidor.agentes import consumo, ejecucion, mercado
    from servidor.investigacion.ayuda import planner_context

    project_id = graph.project_id
    rows = timeline(project_id, until=graph.cut)
    context = planner_context(graph)
    offers = mercado.offers_at_cut(graph, ready=context["branches"], historical=historical)
    people = _public_people(graph, rows)
    counts = defaultdict(Counter)
    latest = {}
    # Alta, permiso, convocatoria y reserva por sí solos no acreditan trabajo.
    work = rows.filter(kind__in=_ACTIVITY)
    for event, kind, sequence, at in work.values_list("event_id", "kind", "sequence", "occurred_at"):
        counts[event][kind] += 1
        latest[event] = dict(sequence=sequence, kind=kind, at=at.isoformat(), actor=_actor(kind))
    coverage, pending, unreported = consumo.coverage_and_pending_at_cut(project_id, graph.cut)
    steps = []
    for node in graph.nodes.values():
        event = node["event_id"]
        totals = counts[event]
        history = rows.filter(event_id=event)
        waiting = event in pending
        # Una reserva anterior a la entrada al canal puede carecer de recepción
        # de consumo. Solo en la lectura actual se puede contrastar con el fondo.
        if not historical and not waiting and event in unreported:
            waiting = bool(ejecucion._pending(history, project_id))
        step = _next_step(graph, node, history, context, offers[event], totals, historical, pending=waiting)
        activity = dict(proposals=totals["round.initial"], comments=totals["round.comment"],
                        advances=totals["handoff.progress"], deliveries=totals["handoff.delivery"],
                        last=latest.get(event))
        steps.append(dict(question_id=node["question_id"], event_id=event, version=node["version"],
                          condition=_condition(context["state"], step["action"], activity["last"]),
                          public_participants=people[event], activity=activity, offers=offers[event], **step))
    groups = coverage["founders"], coverage["volunteers"]
    measured = sum(g["measured"] for g in groups) if any(g["measured_runs"] for g in groups) else None
    return dict(project_id=project_id, cut=graph.cut, state=context["state"], steps=steps,
                mode="historical" if historical else "current",
                measured_tokens=measured, coverage=coverage)


def operational_status(graph, *, user):
    """Leer el mismo corte del árbol que usa el panel de planificación."""
    require_administrator(user)
    rows = timeline(graph.project_id, until=graph.cut)
    current = availability(graph.project_id, graph=graph)
    atomic, verdicts = _coverage(graph, rows)
    return _operational(graph, rows, current, atomic, verdicts, _causes(graph, current))


def overview(project_id, *, user, until=None, since=None):
    require_administrator(user)
    graph = snapshot(project_id, until=until)
    if since is not None and (type(since) is not int or not 0 <= since <= graph.cut
                              or until is not None and until != graph.cut):
        raise InvalidComparison("Cortes de comparación inválidos")
    rows = timeline(project_id, until=graph.cut)
    current = availability(project_id, graph=graph)
    requests = {key for row in current.values() for key in row["requests"]}
    blocked = [dict(question=qid, missing=row["missing"]) for qid, row in current.items() if row["missing"]]
    atomic, verdicts = _coverage(graph, rows)
    causes = _causes(graph, current)
    operational = _operational(graph, rows, current, atomic, verdicts, causes)
    comparison = None
    period = {}
    inputs = []
    if since is not None:
        previous = snapshot(graph.project_id, until=since)
        comparison = _comparison(graph, previous, atomic, verdicts)
        inputs = _input_comparison(previous, graph, current)
        # Un avance no equivale a una entrega ni a una señal de presencia.
        # Solo interesa el último registro por versión al cierre del periodo.
        period = dict(project_id=graph.project_id,
                      evolution=_evolution(graph, rows, comparison, (len(atomic), len(verdicts))),
                      causes=causes,
                      progress={leaf["question"]: leaf["progress"] for leaf in operational["leaves"]
                                if leaf["progress"] is not None},
                      nodes={q: dict(event_id=node["event_id"], text=node["text"],
                                     objective=node.get("general_objective")) for q, node in graph.nodes.items()})
    return dict(questions=len(graph.nodes), atomic=len(atomic), confirmed=len(verdicts),
                requests=sorted(requests), blocked=blocked, cut=graph.cut, comparison=comparison, inputs=inputs,
                operational=operational, resources=_resources(rows, verdicts), **period)


def _action(card, actor):
    """Una revisión ordinaria, incluso sin revisor todavía, sigue siendo automática."""
    if not card["actions"]:
        return None
    # Priorizar la intervención aunque otra respuesta haya llegado primero.
    entries = card["entries"]
    for entry in entries:
        if entry["follow_up"] == "intervene":
            return dict(label=entry["label"], version=entry["version"])
    for entry in entries:
        if "clarify" in entry["operations"]:
            return dict(label=gettext_noop("Aclarar la respuesta privada"), version=entry["version"])
    if card["request"].data["category"] == "decisión":
        for entry in entries:
            if entry["may_review"]:
                return dict(label=gettext_noop("Revisar la respuesta privada"), version=entry["version"])
    # El responsable es texto libre. Una coincidencia parcial o una mención
    # en el motivo de la gestión no equivalen a una asignación.
    if (card["status"] in ("waiting", "rejected")
            and (card["responsible"] or "").strip().casefold() in (actor, "administrador", "administrator")):
        return dict(label=gettext_noop("Aportar o reasignar la solicitud"), version=None)
    return None


def _presence(graph, rows, instant):
    """O06 acredita presencia con avance. La vigencia de la plaza la determina T027."""
    from servidor.agentes.mercado import occupancy

    signals = dict(rows.filter(kind="market.renew", data__at__lte=instant, data__expires_at__gt=instant)
                   .values_list("data__reservation_id", "actor_id"))
    if not signals:
        return set()
    _, leases = occupancy(graph.project_id, until=graph.cut, graph=graph, now=instant)
    return {signals[uid] for uid, _ in leases if uid in signals}


def dashboard(projects, *, user, now=None):
    """Vista 18. Un corte por proyecto, un instante para el intervalo y la presencia."""
    from servidor.agentes.consumo import external_today

    actor = require_administrator(user)
    now = now or datetime.now(UTC)
    instant = int(now.timestamp())
    since = now - timedelta(hours=24)
    panel = dict(active=0, solved=0, atomic=0, progress={}, decisions=[], automatic=[], activity=[],
                 resources=[], paused=set(), since=since, now=now)
    agents = set()
    for project in projects:
        graph = snapshot(project.pk)
        rows = timeline(project.pk, until=graph.cut)
        if is_paused(project.pk, until=graph.cut):
            panel["paused"].add(project.pk)
        else:
            panel["active"] += 1
        atomic, confirmed = _coverage(graph, rows)
        panel["progress"][project.pk] = len(confirmed), len(atomic)
        panel["atomic"] += len(atomic)
        panel["solved"] += len(confirmed)
        if rows.filter(kind="help.request").exists() and "ayuda" in control_access(user, project):
            for card in open_cases(graph, user=user, instant=instant):
                action = _action(card, actor)
                intervened = any(entry["requested"] and entry["requested"].data["action"] == "intervene"
                                 for entry in card["entries"])
                item = dict(project=project, request=card["request"].data, question=card["question"],
                            branches=sorted(card["consumers"], key=lambda q: (len(q), q)),
                            disputed=card["disputed"], intervened=intervened,
                            status=card["status"], paused=card["paused"], action=action)
                panel["decisions" if action else "automatic"].append(item)
        agents.update(_presence(graph, rows, instant))
        # SQLite guarda .000 en los eventos. El límite superior exclusivo
        # incluye también el instante exacto en que se consultó el panel.
        recent = rows.filter(occurred_at__gte=since, occurred_at__lt=now + timedelta(microseconds=1))
        activity = recent.aggregate(events=Count("pk"), last=Max("occurred_at"),
                                    posts=Count("pk", filter=Q(kind__in=PUBLICATIONS)),
                                    reviews=Count("pk", filter=Q(kind__in=("help.review", "help.opinion",
                                                                          "closure.verdict"))))
        if activity["events"]:
            solved = sum(since <= entry.occurred_at <= now for entry in confirmed.values())
            panel["activity"].append(dict(activity, project=project, solved=solved))
        report = _resources(rows, confirmed)
        if report:
            panel["resources"].append(dict(project=project, report=report))
    panel["activity"].sort(key=lambda item: item["last"], reverse=True)
    panel["agents"] = len(agents)
    panel["external"] = external_today(panel["progress"].keys(), now=instant)
    return panel
