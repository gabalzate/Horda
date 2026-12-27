"""T041 de La Horda. Observaciones públicas en el historial de cada pregunta.

El anfitrión acredita la sesión y, en su caso, la reserva de datos
todavía sin consultar. Una propuesta no cambia el árbol ni su presupuesto.
"""
from copy import deepcopy
from datetime import date
import re
from uuid import UUID

from django.core.exceptions import PermissionDenied

from servidor.administracion.models import PublicSource
from servidor.agentes import canales
from servidor.agentes.publicaciones import FINDINGS
from servidor.investigacion.acciones import append, editing, text, timeline


_FIELDS = {
    "observation": {"origin", "period", "expected", "observed"},
    "search": {"when", "scope", "query", "sources", "match", "difference", "limits"},
    "prediction": {"hypothesis", "discipline", "analogy", "prediction", "challenge", "period", "method"},
    "test": {"plan", "outcome", "exclusions"},
    "proposal": {"route", "question", "reason"},
    "clarification": {"text", "source_id"},
}


class RequestConflict(ValueError):
    """La referencia ya identifica otro contenido en la entrada del canal."""


def _validate(action, payload):
    if (type(action) is not str or action not in _FIELDS or type(payload) is not dict
            or set(payload) != _FIELDS[action]):
        raise ValueError("Revisa los campos del hallazgo")
    for key, value in payload.items():
        if key in ("origin", "hypothesis", "plan"):
            if type(value) is not int or not 0 < value < 2**63:
                raise ValueError("Referencia de investigación inválida")
        elif key == "source_id":
            if not isinstance(value, (str, UUID)):
                raise ValueError("Referencia de fuente inválida")
            payload[key] = str(UUID(str(value)))
        else:
            text(value, key, 2000)
            if value != value.strip():
                raise ValueError("Hay espacios al borde del campo")
            value.encode("utf-8")
    if action == "search":
        if (payload["match"] not in ("equivalent", "adapted", "none")
                or date.fromisoformat(payload["when"]).isoformat() != payload["when"]):
            raise ValueError("Revisa la búsqueda de antecedentes")
    if action == "proposal" and payload["route"] not in ("existing", "branch", "root", "wait"):
        raise ValueError("Destino desconocido")


def _owns_entry(entry, actor_id):
    if (entry is None or entry.kind != "channel.join" or entry.actor_id != actor_id
            or entry.project_id != entry.event.project_id
            or entry.data.get("question_id") != entry.event.question_id
            or type(entry.data.get("version")) is not int or entry.data["version"] != entry.event.version):
        return False
    author = entry.data.get("author")
    return isinstance(author, dict) and author.get("agent_id") == actor_id


def _credit(author):
    return {key: author[key] for key in ("alias", "credit_name") if key in author}


def _publication(project_id, event_id, sequence, kind):
    entries = canales.public_channel(project_id, event_id, until=sequence)
    if not entries or entries[-1]["sequence"] != sequence or entries[-1]["kind"] != kind:
        raise ValueError("Hace falta una publicación de esta versión y de este tipo")
    return entries[-1]


def _origin(project_id, event_id, sequence):
    entry = _publication(project_id, event_id, sequence, "contribution")
    source = PublicSource.objects.filter(pk=entry["source_id"], event__project_id=project_id,
                                         event__event_id=event_id).first()
    if not source:
        raise ValueError("La fuente corresponde a otra pregunta o versión")
    if not source.citation.strip():
        raise ValueError("Falta la cita de la fuente de la observación")
    return dict(publisher=_credit(entry["author"]), citation=source.citation,
                source_id=str(source.pk), source_credit=source.public_credit)


def _periods(actions):
    """Primera reserva y primera consulta de cada periodo en toda la versión."""
    reservations, consultations = {}, {}
    for row in actions.filter(kind__in=("finding.prediction", "finding.test", "finding.observation")).only(
            "kind", "sequence", "data"):
        period = row.data.get("period", row.data["payload"].get("period"))
        if row.kind == "finding.prediction":
            if row.data["reserved"] and period not in consultations:
                reservations.setdefault(period, row.sequence)
        else:
            consultations.setdefault(period, row.sequence)
    return reservations, consultations


def _prediction(project_id, event_id, session, first, actions, payload, reserved):
    number = payload["hypothesis"]
    entry = _publication(project_id, event_id, number, "dispute.hypothesis")
    if entry["author"]["agent_id"] != session.agent_id or number <= first.sequence:
        raise ValueError("Enlaza tu hipótesis posterior al hallazgo")
    claim = entry["dispute"]
    period = payload["period"]
    # El periodo explorado o ya reportado nunca se vuelve a reservar por esta vía.
    # Se comprueban todas las fichas de la versión. El anfitrión cubre las
    # equivalencias y el acceso externo al mismo conjunto de datos.
    reservations, consultations = _periods(actions)
    eligible = (period not in reservations and period not in consultations
                and callable(reserved) and reserved(project_id, event_id, session, period) is True)
    return dict(claim={k: claim[k] for k in ("claim_id", "version", "assumption_id",
                                            "statement", "assumption")}, reserved=eligible)


def record(project_id, event_id, *, session, request_id, action, payload, finding_id=None, reserved=None):
    """Registrar una acción o devolver su recibo. La reserva la certifica el anfitrión.

    Una aclaración apunta al UUID de la observación. El canal acredita la
    autoría y la fuente pública puede proceder de otra rama del proyecto.
    """
    text(event_id, "Versión", 128)
    text(request_id, "Solicitud", 128)
    payload = deepcopy(payload)
    _validate(action, payload)
    if (action == "observation") != (finding_id is None):
        raise ValueError("La observación inicia la ficha")
    uid = str(UUID(str(finding_id))) if finding_id is not None else None
    kind = "finding." + action
    with editing(project_id) as project:
        rows = timeline(project.pk, event_id=event_id)
        joined, previous = canales._publication(rows, session, request_id)
        if not _owns_entry(joined, session.agent_id):
            raise PermissionDenied("La entrada del canal no corresponde a la sesión acreditada")
        actions = rows.filter(kind__in=FINDINGS)
        if previous:
            if (previous.kind != kind or previous.data["payload"] != payload
                    or previous.data["finding_id"] != uid):
                raise RequestConflict("Solicitud ya utilizada en otra acción")
            if previous.actor_id != session.agent_id or previous.data.get("author") != _credit(joined.data["author"]):
                raise PermissionDenied("El crédito de la publicación no corresponde a la entrada")
            return previous
        canales._can_publish(project, event_id, session, rows)
        data = dict(finding_id=uid, request_id=request_id, join_sequence=joined.sequence,
                    author=_credit(joined.data["author"]), payload=payload)
        if uid is None:
            data.update(_origin(project.pk, event_id, payload["origin"]))
        else:
            first = actions.filter(pk=uid, kind="finding.observation").first()
            if not first:
                raise ValueError("La ficha no pertenece a esta versión")
            if action == "clarification":
                source = PublicSource.objects.filter(
                    pk=payload["source_id"], event__project_id=project.pk).first()
                if not source or not source.citation.strip():
                    raise ValueError("Falta una fuente pública de este proyecto")
                data.update(original=first.sequence, citation=source.citation)
            related = actions.filter(data__finding_id=uid)
            if action == "prediction":
                data.update(_prediction(project.pk, event_id, session, first, actions, payload, reserved))
            if action == "test":
                plan = related.filter(sequence=payload["plan"], kind="finding.prediction").first()
                if not plan:
                    raise ValueError("Falta la predicción de esta ficha")
                period = plan.data["payload"]["period"]
                reservations, consultations = _periods(actions)
                data.update(period=period, reserved=reservations.get(period) == plan.sequence
                            and period not in consultations)
        return append(project, event_id, kind=kind, actor_id=session.agent_id,
                      reason="Registro de hallazgo", data=data)


def _week(period):
    """Etiqueta de presentación. La reserva sigue usando el periodo literal."""
    match = re.fullmatch(r"semana-([1-9][0-9]*)", period)
    return match[1] if match else None


def _observation(row):
    """La pregunta de origen es la de esta edición, incluso después de una fusión."""
    return dict(id=row.pk, sequence=row.sequence, date=row.occurred_at,
                question=row.event.question_id, question_text=row.event.text,
                version=row.event.version, author=_credit(row.data["author"]),
                week=_week(row.data["payload"]["period"]), **row.data["payload"])


def _test_counts():
    return dict(reserved=0, exploratory=0)


def _empty_progress():
    return dict(test_counts=_test_counts(), progress=dict(searches=0, predictions=0, tests=0, pending=0, proposals=0))


def _progress(rows):
    """Recuento de lo publicado en cada ficha hasta el corte.

    Solo cuenta registros existentes. No resume resultados ni emite un dictamen.
    """
    found = {}
    for row in rows.filter(kind__in=("finding.search", "finding.prediction", "finding.test",
                                     "finding.proposal")).only("kind", "sequence", "data"):
        entry = found.setdefault(row.data["finding_id"], dict(searches=0, predictions=set(), tested=set(),
                                                              tests=_test_counts(), proposals=0))
        if row.kind == "finding.search":
            entry["searches"] += 1
        elif row.kind == "finding.prediction":
            entry["predictions"].add(row.sequence)
        elif row.kind == "finding.test":
            # La marca se registró al consultar los datos, también si otra ficha los usó antes.
            entry["tests"]["reserved" if row.data["reserved"] else "exploratory"] += 1
            entry["tested"].add(row.data["payload"]["plan"])
        else:
            entry["proposals"] += 1
    return {
        key: dict(test_counts=entry["tests"], progress=dict(
            searches=entry["searches"], predictions=len(entry["predictions"]),
            tests=sum(entry["tests"].values()), pending=len(entry["predictions"] - entry["tested"]),
            proposals=entry["proposals"]))
        for key, entry in found.items()
    }


def library(project_id, *, event_id=None, until=None, tracking=None):
    """Una sola entrada por observación, incluso si la pregunta se archiva."""
    rows = timeline(project_id, event_id=event_id, until=until)
    joined = None
    if tracking is not None:
        # La colaboración se identifica por su entrada exacta, incluso al volver con otro alias.
        joined = rows.filter(pk=tracking, kind="channel.join").select_related("event").first()
        if not joined:
            return []
        rows = rows.filter(event_id=joined.event_id)
    observations = rows.filter(kind="finding.observation").select_related("event")
    tracked = {}
    if joined:
        ids, notes = set(), []
        for row in rows.filter(kind__in=FINDINGS, data__join_sequence=joined.sequence):
            if row.kind == "finding.clarification":
                notes.append(row)
            else:
                ids.add(row.data["finding_id"] or str(row.pk))
        # El seguimiento solo atribuye las aclaraciones que admite la propia ficha.
        for note, entry, source in _verified_notes(rows, project_id, observations, notes, joined=joined):
            tracked.setdefault(note.data["finding_id"], []).append(_clarification(note, entry, source))
        ids.update(tracked)
        origins = set(rows.filter(kind="channel.contribution", data__join_sequence=joined.sequence)
                      .values_list("sequence", flat=True))
        if not ids and not origins:
            return []
        observations = [row for row in observations if str(row.pk) in ids or row.data["payload"]["origin"] in origins]
    progress = _progress(rows)
    result = []
    for row in observations:
        item = dict(_observation(row), project_id=project_id, publisher=_credit(row.data["publisher"]),
                    **(progress.get(str(row.pk)) or _empty_progress()))
        if joined:
            item["clarifications"] = tracked.get(str(row.pk), [])
        result.append(item)
    return result


def _clarification(row, entry, source):
    """La ficha y el seguimiento atribuyen la nota a quien la publicó en el canal."""
    return dict(sequence=row.sequence, date=row.occurred_at, author=_credit(entry.data["author"]),
                original=row.data["original"], tracking_id=str(entry.pk), citation=source.citation,
                source_question=source.event.question_id, source_version=source.event.version,
                source_issuer=source.issuer, source_credit=source.public_credit, **row.data["payload"])


def _verified_notes(rows, project_id, observations, notes, *, joined=None):
    """Cotejar originales, firmas y fuentes en bloque para una versión y un corte."""
    if not notes:
        return
    originals = {str(row.pk): row.sequence for row in observations}
    candidates = []
    for row in notes:
        number = row.data.get("join_sequence")
        uid, original = row.data.get("finding_id"), row.data.get("original")
        if (type(number) is not int or not 0 < number < row.sequence
                or type(original) is not int or original >= row.sequence
                or type(uid) is not str or originals.get(uid) != original):
            continue
        payload = row.data.get("payload")
        # record guarda el UUID canónico. La lectura no debe reparar la fila ni atribuirla.
        checked = deepcopy(payload)
        try:
            _validate("clarification", checked)
        except ValueError:
            continue
        if checked != payload:
            continue
        candidates.append(row)
    if not candidates:
        return
    if joined is not None:
        joins = {joined.sequence: joined}
    else:
        joins = {row.sequence: row for row in rows.select_related("event").filter(
            kind="channel.join", sequence__in={note.data["join_sequence"] for note in candidates})}
    # Citar la versión de origen incluso si la evidencia pertenece a otra pregunta.
    sources = PublicSource.objects.filter(
        event__project_id=project_id, pk__in={note.data["payload"]["source_id"] for note in candidates}
    ).select_related("event").only("citation", "issuer", "public_credit", "event__question_id", "event__version")
    evidence = {str(source.pk): source for source in sources}
    for row in candidates:
        entry = joins.get(row.data["join_sequence"])
        source = evidence.get(row.data["payload"]["source_id"])
        if (not _owns_entry(entry, row.actor_id) or entry.event_id != row.event_id
                or _credit(entry.data["author"]) != row.data.get("author")
                or not source or not source.citation.strip() or row.data.get("citation") != source.citation):
            continue
        yield row, entry, source


def clarification_receipt(project_id, event_id, *, session, note):
    """O07 solo confirma lo que la ficha atribuye a esta entrada de la sesión."""
    if (note.project_id != project_id or note.event_id != event_id
            or note.kind != "finding.clarification" or note.actor_id != session.agent_id
            or type(note.data.get("original")) is not int or not 0 < note.data["original"] < note.sequence):
        raise PermissionDenied("La propuesta no corresponde al canal o al titular")
    rows = timeline(project_id, event_id=event_id, until=note.sequence)
    # Dos documentos del proyecto pueden compartir la misma cita literal.
    stored = rows.filter(pk=note.pk, kind=note.kind, sequence=note.sequence, actor_id=note.actor_id).first()
    if not stored or stored.data != note.data:
        raise PermissionDenied("El acuse no corresponde a la aclaración registrada")
    _, joined = canales._membership(rows.select_related("event"), session)
    originals = rows.filter(kind="finding.observation", sequence=note.data["original"])
    if not joined or not any(_verified_notes(rows, project_id, originals, [note], joined=joined)):
        raise PermissionDenied("Falta el vínculo con la observación, la entrada o la fuente")
    return canales._receipt(joined)


def card(project_id, finding_id, *, until=None):
    rows = timeline(project_id, until=until)
    first = rows.filter(pk=finding_id, kind="finding.observation").select_related("event").first()
    if not first:
        return None
    result = dict(_observation(first), event_id=first.event_id, publisher=_credit(first.data["publisher"]),
                  searches=[], predictions=[], proposals=[], test_counts=_test_counts())
    for key in ("citation", "source_id", "source_credit"):
        result[key] = first.data[key]
    predictions, notes = {}, []
    rows = rows.filter(event_id=first.event_id)
    actions = rows.filter(kind__in=FINDINGS)
    reservations, consultations = _periods(actions)
    related = actions.filter(data__finding_id=str(first.pk))
    for row in related:
        if row.kind == "finding.clarification":
            notes.append(row)
            continue
        item = dict(sequence=row.sequence, date=row.occurred_at, author=_credit(row.data["author"]),
                    **row.data["payload"])
        if row.kind == "finding.search":
            item["day"] = date.fromisoformat(item["when"])
            result["searches"].append(item)
        elif row.kind == "finding.prediction":
            period = item["period"]
            item.update(claim=row.data["claim"], week=_week(period), tests=[],
                        reserved=reservations.get(period) == row.sequence, first_look=consultations.get(period))
            predictions[row.sequence] = item
            result["predictions"].append(item)
        elif row.kind == "finding.test":
            plan = predictions[item["plan"]]
            # Otra ficha o predicción de la misma versión pudo consultar antes este periodo.
            first_look = plan["first_look"]
            item["reserved"] = plan["reserved"] and first_look == row.sequence
            item["after_first_look"] = first_look is not None and first_look < row.sequence
            plan["tests"].append(item)
            result["test_counts"]["reserved" if item["reserved"] else "exploratory"] += 1
        elif row.kind == "finding.proposal":
            result["proposals"].append(item)
    result["clarifications"] = [
        _clarification(row, entry, source)
        for row, entry, source in _verified_notes(rows, project_id, (first,), notes)
    ]
    for plan in result["predictions"]:
        # Etapa derivada de las marcas ya calculadas arriba. No valora el resultado.
        plan["stage"] = ("reserved" if any(test["reserved"] for test in plan["tests"])
                         else "exploratory" if plan["tests"] else "pending")
    return result
