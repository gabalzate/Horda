"""T047. Reconstrucción privada y descriptiva de la primera cohorte ficticia de T031.

El periodo se mide en el reloj de las reservas. La secuencia del proyecto
desambigua decisiones en un mismo segundo. Los registros contables tienen
su propia fecha de recepción. Solo se agregan los recibidos al corte.
"""
from collections import defaultdict
from hashlib import sha256
import json

from servidor.administracion.proyectos import require_administrator
from servidor.agentes import consumo
from servidor.investigacion.acciones import timeline
from .models import StudyProtocol
from .registro import first_expiry


def _group():
    return dict(sessions=0, measured=0, estimated=0, unknown=0, partial=0,
                measured_tokens=0, estimated_tokens=0, deliveries=0, revisions=0,
                corrections=0, corrections_with_specialty=0)


def _owner(row, data):
    return row.event_id, row.actor_id, sha256(data["session_id"].encode()).hexdigest()


def _add_usage(project_id, included, groups, events, decisions, reviewers):
    reservations = {rid: entry["row"] for rid, entry in included.items()}
    after = {rid: entry["after"] for rid, entry in included.items()}
    usage = consumo.runs_at_cut(project_id, events, reservations, after=after)
    by_group = defaultdict(list)
    by_session = defaultdict(list)
    unreported = set()
    for key in decisions:
        by_session[key, "voluntarios"] = []
    for owner in reviewers:
        by_session[owner, "fundadores"] = []
    for rid, entry in included.items():
        if not usage[rid] and entry["row"].sequence <= entry["after"] and not entry.get("active"):
            continue
        by_group[entry["group"]].extend(usage[rid].values())
        # Una reserva sin informe afecta a la cobertura de la sesión,
        # pero no constituye una ejecución a sumar por procedencia.
        session = entry["owner"], entry["group"]
        by_session[session].extend(usage[rid].values())
        if not usage[rid]:
            unreported.add(session)
    for session, runs in by_session.items():
        _, group = session
        groups[group]["sessions"] += 1
        groups[group][consumo.session_level(runs, unreported=session in unreported)] += 1
    for group, totals in groups.items():
        totals["by_source"] = consumo.by_source(by_group[group])
        for counts in totals["by_source"].values():
            totals["measured_tokens"] += counts["measured"]
            totals["estimated_tokens"] += counts["estimated"]


def _window(rows, start, protocol, cut):
    """Cerrar por el primer límite observado y conservar las retiradas posteriores."""
    document = json.loads(protocol.document)
    population = set(document["population"]["event_ids"])
    deadline = start.data["at"] + document["period"]["duration_days"] * 86400
    revision = rows.filter(kind="study.revision", sequence__gt=start.sequence).first()
    events = rows.filter(event_id__in=population, sequence__gt=start.sequence)
    decisions_at_cut = events.filter(kind="study.decision", data__version=protocol.version)
    if revision:
        events = events.filter(sequence__lt=revision.sequence)
    # Un retroceso del reloj después del vencimiento no reabre la observación.
    outside = first_expiry(events, deadline)
    limit = outside.sequence if outside else (revision.sequence if revision else cut + 1)
    decisions, declined = {}, set()
    for row in decisions_at_cut:
        if row.data["founder"]:
            continue
        key = (row.event_id, row.actor_id, row.data["session_key"])
        # Respetar una retirada posterior en la lectura actual de la misma versión.
        if row.data["decision"] != "accepted":
            decisions.pop(key, None)
            declined.add(key)
        elif row.sequence < limit and row.data["at"] >= start.data["at"]:
            decisions.setdefault(key, row.sequence)
            declined.discard(key)
    events = events.filter(sequence__lt=limit, data__at__gte=start.data["at"])
    status = "vencido" if outside else "enmendado" if revision else "vigente"
    return events, decisions, len(population), dict(status=status, deadline=deadline,
                                                   consented=len(decisions), declined=len(declined))


def eligibility(project_id, *, user, version=None, until=None):
    """Estado administrativo de la observación, sin crear muestra ni exigir participación."""
    require_administrator(user)
    cut = timeline(project_id, until=until).values_list("sequence", flat=True).last() or 0
    rows = timeline(project_id, until=cut)
    start = rows.filter(kind="study.start").first()
    if version is None and start:
        version = start.data["version"]
    protocol = StudyProtocol.objects.filter(project_id=project_id, version=version).first()
    result = dict(version=version, cut=cut, protocol=None, opened=bool(start), consented=0,
                  declined=0, creates_sample=False, consent_required_for_work=False)
    if not protocol:
        return dict(result, status="sin_protocolo",
                    reason="Falta el protocolo previo. Se puede trabajar sin consentir el estudio.")
    result["protocol"] = dict(revision=protocol.revision)
    if not start:
        return dict(result, status="sin_apertura", reason="El corte aún no incluye la primera sesión.")
    if start.data["version"] != version or protocol.recorded_at > start.occurred_at:
        return dict(result, status="protocolo_posterior",
                    reason="Esta versión no fue la registrada al abrir la observación.")
    _, _, _, window = _window(rows, start, protocol, cut)
    reasons = {"vigente": "El periodo de observación sigue abierto en este corte.",
               "vencido": "El periodo terminó antes de cualquier enmienda posterior.",
               "enmendado": "Una enmienda cerró la observación de esta versión."}
    return dict(result, **window, reason=reasons[window["status"]])


def report(project_id, *, user, version, until=None):
    """Ensayo sobre la versión inicial, sin nombres ni claves de sesión.

    known_specialties cuenta relevos comparables. different_specialties
    cuenta cuántos difieren, o queda sin dato si falta el denominador.
    revisions son versiones de entregas y corrections son reaperturas.
    """
    require_administrator(user)
    last = timeline(project_id, until=until).last()
    if not last:
        raise ValueError("Falta el historial de investigación")
    rows = timeline(project_id, until=last.sequence)
    start = rows.filter(kind="study.start").first()
    protocol = StudyProtocol.objects.filter(project_id=project_id, version=version).first()
    if not start or not protocol or start.data["version"] != version or protocol.recorded_at > start.occurred_at:
        raise ValueError("El protocolo no estaba registrado al abrir la primera sesión")
    events, decisions, population_size, _ = _window(rows, start, protocol, last.sequence)
    groups = {"fundadores": _group(), "voluntarios": _group()}
    teams, included, prior, transfers, delivered = defaultdict(set), {}, {}, [], set()
    specialties, comparisons, founder_reviewers = {}, [], set()
    kinds = ("market.reserve", "handoff.progress", "handoff.delivery", "study.specialty", "correction.review")
    for row in events.filter(kind__in=kinds):
        data = row.data
        if row.kind in ("study.specialty", "correction.review"):
            key = row.event_id, row.actor_id, data.get("session_key")
            if not key[2]:
                continue
            if row.kind == "study.specialty":
                specialties[key] = data["specialty"]
                continue
            # Solo el examen que reabre, nunca el aviso, el recálculo ni cada uso afectado.
            if data["action"] != "reopen":
                continue
            if data.get("founder") is True:
                founder_reviewers.add(key)
                stats = groups["fundadores"]
            elif key in decisions and decisions[key] < row.sequence:
                stats = groups["voluntarios"]
            else:
                continue
            stats["corrections"] += 1
            stats["corrections_with_specialty"] += int(key in specialties)
            continue
        slot = (row.event_id, data["task_id"], data["task_version"], data["target_version"],
                data["role"], data["slot_id"])
        if row.kind == "market.reserve":
            previous = prior.pop(slot, None)
            key = _owner(row, data)
            if not data["founder"] and key not in decisions:
                continue
            group = "fundadores" if data["founder"] else "voluntarios"
            after = 0 if data["founder"] else decisions[key]
            included[data["reservation_id"]] = dict(row=row, group=group, owner=key,
                                                    founder=data["founder"], after=after)
            if row.sequence <= after:
                # La reserva da contexto a entregas posteriores, sin atribuir el relevo anterior.
                continue
            teams[slot[:-1]].add((group, row.actor_id))
            if previous and previous["row"].actor_id != row.actor_id:
                transfers.append((previous["group"], group))
                if previous["specialty"] and key in specialties:
                    comparisons.append(previous["specialty"] != specialties[key])
            continue
        body = data["input"]
        parent = included.get(body["reservation_id"])
        if not parent or row.sequence <= parent["after"] or parent["owner"] != _owner(row, body):
            if row.kind == "handoff.progress":
                prior.pop(slot, None)
            continue
        parent["active"] = True
        teams[slot[:-1]].add((parent["group"], row.actor_id))
        if row.kind == "handoff.progress":
            prior[slot] = dict(parent, specialty=specialties.get(parent["owner"]))
        else:
            stats = groups[parent["group"]]
            stats["deliveries"] += 1
            scope = (slot, parent["owner"], body["contribution_id"])
            if "supersedes" in body and (scope, body["supersedes"]) in delivered:
                stats["revisions"] += 1
            delivered.add((scope, body["contribution_version"]))
    _add_usage(project_id, included, groups, events, decisions, founder_reviewers)
    sizes = [dict(founders=sum(g == "fundadores" for g, _ in members),
                  volunteers=sum(g == "voluntarios" for g, _ in members)) for members in teams.values()]
    return dict(version=version, cut=last.sequence, population=population_size, groups=groups,
                teams=sizes, transfers=transfers, known_specialties=len(comparisons),
                different_specialties=sum(comparisons) if comparisons else None,
                correction_scope="submission_versions_and_reopenings")
