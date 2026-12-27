"""T040. Corrección local del ejemplo de la sección 23.3 de La Horda.

El anfitrión acredita la edición de comparación y los usos de cada proyecto.
Una edición queda fijada a su dictamen y sus archivos. Los avisos y los
exámenes son eventos posteriores. Ninguna operación escribe en otro proyecto.
"""
from dataclasses import asdict
from datetime import date
from hashlib import sha256
import json
import re
from uuid import UUID

from django.core.exceptions import PermissionDenied

from kit.nucleo.paquetes import digest, encode
from servidor.agentes.models import FounderEvent
from servidor.investigacion.acciones import append, editing, text, timeline
from servidor.investigacion.grafo import snapshot
from . import dictamen
from .auditoria import report
from .cierre import file_checks
from .impacto import Reference, Use, affected
from .independencia import compare
from .recepcion import _utc, checked_inputs
from .replica import prepare_sample


def _tariff(shift):
    if type(shift) is not int or shift not in (240, 340):
        raise ValueError("Tarifa ajena al ensayo de corrección")
    return dict(a=320, b=shift, four_hours=shift // 4, two_hours=shift // 2,
                unit="EUR por turno", choice="A" if 320 < shift else "B")


def _edition(rows, uid):
    if type(uid) is not str or not re.fullmatch(r"[a-f0-9]{64}", uid):
        raise ValueError("Se necesita la huella de la edición citada")
    entry = rows.filter(kind="correction.edition", data__edition=uid).first()
    if not entry:
        raise ValueError("La edición no pertenece al proyecto y la versión solicitados")
    return entry


def _save(project, event_id, session, action, data, reason):
    return append(project, event_id, kind="correction." + action, actor_id=session.agent_id,
                  reason=reason, rule_id="tarifa-ensayo", rule_version=1, data=data)


def _existing(row, session, data, reason):
    if (row.actor_id, row.data, row.reason) != (session.agent_id, data, reason):
        raise ValueError("El registro original se conserva")
    return row


def cite(project_id, event_id, *, session, permission, verdict, source, method_project, study_date):
    """Fijar la edición 1.0 de la muestra y los usos declarados en el ensayo."""
    if type(study_date) is not date:
        raise ValueError("Falta la fecha a la que se aplicó la tarifa")
    with editing(project_id) as project:
        dictamen._access(project, event_id, session, permission, "edition")
        graph = snapshot(project.pk)
        other = snapshot(method_project)
        if (other.project_id == graph.project_id or "P31" not in graph.nodes
                or permission(other.project_id, other.nodes[other.root]["event_id"], session, "reference") is not True):
            raise PermissionDenied("Falta acreditar el uso del método en otro proyecto")
        rows = timeline(project.pk, event_id=event_id)
        old = rows.filter(kind="correction.edition").first()
        result = dictamen.state(project.pk, event_id, until=old.sequence if old else None)
        if not result or result["state"] != "confirmed" or result["verdict_sequence"] != dictamen._number(verdict):
            raise ValueError("La edición requiere el dictamen vigente")
        proposal = rows.get(sequence=result["proposal"])
        signed = rows.get(sequence=verdict, kind="closure.verdict")
        assessment = rows.get(sequence=signed.data["assessment"], kind="independence.assessment")
        authors = assessment.data["assessment"]["authors"]
        packet = prepare_sample(**source)
        if (packet.manifest_sha256 != proposal.data["manifest_sha256"]
                or packet.packet_sha256 != proposal.data["packet_sha256"]):
            raise ValueError("La fuente no corresponde al dictamen")
        inputs = json.loads(packet.inputs)
        if packet.version != 1 or inputs["a_per_hour"] != 80 or inputs["b_per_shift"] != 240:
            raise ValueError("Se requiere la primera tarifa de la muestra")
        audit = report(**source, decisive_ids=frozenset({"c1", "c2"}))
        if digest(audit) != proposal.data["audit_sha256"]:
            raise ValueError("Se necesita el informe de la edición original")
        manifest = json.loads(source["raw"])["manifest"]
        original = manifest["document"]
        run, plan = original["run"], original["plan"]
        expected = {"TAB": ("4", "input"), "E123": ("4", "document"),
                    "E124": ("4", "document"), "OUT": ("1", "result")}
        files = {r["artifact_id"]: (r["version"], r["role"]) for r in manifest["inventory"] if r["essential"]}
        if (files != expected or len(original["claims"]) != 2 or len(original["inputs"]) != 3
                or plan["criterion"] != "Conservar el precio por turno y dividirlo entre las horas utilizadas."
                or original["method"]["description"] != "Dividir el importe del turno entre el tiempo utilizado."
                or not run["run_id"] or run["status"] != "completed"
                or not _utc(plan["registered_at"]) <= _utc(run["started_at"])
                <= _utc(run["finished_at"]) <= _utc(source["as_of"])
                or not _utc(plan["registered_at"]).date() <= study_date <= _utc(source["as_of"]).date()):
            raise ValueError("El expediente original no acredita el cálculo y el periodo del ensayo")
        root = str(project.pk)
        price = Reference(root, event_id, "1.0", "TAB/B/importe")
        rate = Reference(root, event_id, "1.0", "c1")
        clause = Reference(root, event_id, "1.0", "c2")
        comparison = Reference(root, graph.nodes["P31"]["event_id"], "1.0", "P31")
        edition = Reference(root, graph.nodes[graph.root]["event_id"], "1.0", "edición")
        method = Reference(root, event_id, "1.0", "método")
        copy = Reference(str(other.project_id), other.nodes[other.root]["event_id"], "1.0", "método")
        uses = [
            Use(price, rate, "Se divide el importe por las horas del turno."),
            Use(clause, rate, "E124 establece la unidad de cobro."),
            Use(rate, comparison, "Una reserva de cuatro horas, en un único día."),
            Use(comparison, edition, "La edición recomienda la oferta de menor coste."),
            Use(method, copy, "Solo se reutilizó la fórmula, con tarifas propias."),
        ]
        content = dict(project=root, event=event_id, study_date=study_date.isoformat(),
                       proposal=proposal.sequence, verdict=verdict, version="1.0",
                       original=original["target"], manifest_sha256=packet.manifest_sha256,
                       plan_sha256=digest(encode(original["plan"])), authors=authors,
                       run_id=original["run"]["run_id"], as_of=source["as_of"],
                       method_sha256=digest(encode(original["method"])),
                       price=asdict(price), uses=[asdict(u) for u in uses],
                       conclusion=result["conclusion"], scope=result["scope"], dissent=result["dissent"],
                       values=_tariff(240), author=proposal.actor_id)
        data = dict(content, edition=digest(encode(content)))
        reason = "Comparación de cuatro horas en la edición 1.0 de ensayo"
        if old:
            return _existing(old, session, data, reason).data["edition"]
        return _save(project, event_id, session, "edition", data, reason).data["edition"]


def _check(edition, source):
    receipt, files = checked_inputs(**source)
    manifest = json.loads(receipt.manifest)
    doc = manifest["document"]
    expected = dict(edition["original"], version=2, previous_sha256=edition["manifest_sha256"])
    if doc["target"] != expected or digest(encode(doc["method"])) != edition["method_sha256"]:
        raise ValueError("La corrección no enlaza la versión citada y su mismo método")
    run = doc["run"]
    if (digest(encode(doc["plan"])) != edition["plan_sha256"]
            or not run["run_id"] or run["run_id"] == edition["run_id"] or run["status"] != "completed"
            or not _utc(edition["as_of"]) <= _utc(run["started_at"])
            <= _utc(run["finished_at"]) <= _utc(receipt.as_of)):
        raise ValueError("Se requiere el plan original y una nueva ejecución terminada antes de la revisión")
    audit = report(**source, decisive_ids=frozenset({"c1", "c2"}))
    checks = file_checks(json.loads(audit))
    required = {"E123": "4", "E124": "4", "E125": "1", "TAB": "5", "OUT": "2"}
    roles = {"E123": "document", "E124": "document", "E125": "document", "TAB": "input", "OUT": "result"}
    units = {"E123": "EUR por hora", "E124": "EUR por turno", "E125": "EUR por turno", "TAB": "EUR, horas"}
    if (any(r["origin"] == "unavailable" for r in manifest["inventory"])
            or any(r["provenance"] == "unavailable" for r in doc["inputs"])
            or {r["artifact_id"]: r["role"] for r in manifest["inventory"]} != roles
            or len(doc["claims"]) != 2 or len(doc["inputs"]) != len(units)
            or {r["artifact_id"]: (r["units"], r["version"]) for r in doc["inputs"]}
            != {key: (unit, required[key]) for key, unit in units.items()}):
        raise ValueError("La corrección necesita las fuentes, unidades y afirmaciones de esta muestra")
    present = {row.artifact_id: row.version for row in receipt.rows if row.essential}
    if (any(value != "passed" for value in checks.values()) or any(
            present.get(uid) != version or uid not in files for uid, version in required.items())):
        raise ValueError("Faltan archivos verificados de la corrección")
    quote = re.fullmatch(r"Categoría de ensayo[.] (\d{4}-\d{2}-\d{2}) / (\d{4}-\d{2}-\d{2})[.] "
                         r"340 EUR por turno[.]\n", files["E125"].decode())
    if (not quote or files["TAB"] != b"oferta,importe,horas,unidad\nA,80,1,EUR\nB,340,4,EUR\n"
            or files["OUT"] != b"horas,EUR_por_hora\n4,85\n2,170\n"
            or files["E123"] != "Cláusula 1. Se facturan 80 EUR por hora.\n".encode()
            or files["E124"] != "Cláusula 2. Se factura el turno completo.\n".encode()):
        raise ValueError("El contrato, la tabla y las dos salidas deben concordar")
    claims = {c["claim_id"]: c for c in doc["claims"]}
    if (claims["c1"] != dict(claim_id="c1", kind="number", artifact_id="TAB", locator="B/importe,B/horas",
                             value="85", unit="EUR/h", operation="divide", rounding="exact")
            or claims["c2"] != dict(claim_id="c2", kind="passage", artifact_id="E124", locator="cláusula 2",
                                     value="Se factura el turno completo.", unit="texto", operation="quote",
                                     rounding="none")):
        raise ValueError("Se deben contrastar por separado el importe y la unidad de cobro")
    start, end = map(date.fromisoformat, quote.groups())
    if end < start:
        raise ValueError("Fechas de vigencia contradictorias")
    return dict(manifest_sha256=receipt.manifest_sha256, packet_sha256=receipt.packet_sha256,
                audit_sha256=digest(audit), evidence_sha256=digest(files["E125"]),
                valid_from=start.isoformat(), valid_until=end.isoformat(),
                applicable=start <= date.fromisoformat(edition["study_date"]) <= end,
                values=_tariff(340))


def question(project_id, event_id, *, session, permission, edition, source, reason):
    """Contrastar una cotización y localizar el impacto antes de decidir si se reabre."""
    text(reason, "Motivo de la objeción", 2000)
    with editing(project_id) as project:
        dictamen._access(project, event_id, session, permission, "question")
        rows = timeline(project.pk, event_id=event_id)
        original = _edition(rows, edition).data
        change = _check(original, source)
        uses = [Use(Reference(**u["source"]), Reference(**u["target"]), u["conditions"])
                for u in original["uses"]]
        notices = rows.filter(kind="correction.notice", data__edition=edition)
        same = notices.filter(data__evidence_sha256=change["evidence_sha256"]).first()
        impact = affected(Reference(**original["price"]), uses, recorded=same.data["affected"] if same else None)
        # Las conclusiones del examen se identifican por parte.
        if len({item["target"]["part"] for item in impact}) != len(impact):
            raise ValueError("Cada resultado afectado necesita una parte propia")
        data = dict(edition=edition, proposal=original["proposal"], replaces=original["manifest_sha256"],
                    target_sha256=digest(encode(original["original"])), **change, affected=impact)
        if same:
            return str(_existing(same, session, data, reason).pk)
        # Solo una cotización distinta tras confirmar la vigencia de la edición.
        last = notices.last()
        if last and not rows.filter(kind="correction.review", data__notice=str(last.pk),
                                    data__action="keep").exists():
            raise ValueError("La edición ya está en revisión o reabierta")
        return str(_save(project, event_id, session, "notice", data, reason).pk)


def review(project_id, event_id, *, session, permission, edition, notice, evidence_for,
           declaration, reason, conclusions, study_clock=None):
    """Evaluar un aviso. No se reutiliza la firma de la edición ni se confirma otra síntesis."""
    text(reason, "Motivo del dictamen", 2000)
    with editing(project_id) as project:
        dictamen._access(project, event_id, session, permission, "review")
        rows = timeline(project.pk, event_id=event_id)
        original = _edition(rows, edition)
        if type(notice) is not str:
            raise ValueError("Identificador de aviso inválido")
        entry = rows.filter(kind="correction.notice", data__edition=edition, pk=UUID(notice)).first()
        if not entry or str(entry.pk) != notice:
            raise ValueError("Aviso ajeno a la edición")
        last = rows.filter(kind="correction.review", data__notice=notice).first()
        session_key = sha256(session.session_id.encode()).hexdigest()
        if last and "session_key" in last.data and last.data["session_key"] != session_key:
            raise ValueError("El examen ya se registró en otra sesión")
        change = entry.data
        if not callable(evidence_for):
            raise PermissionDenied("Falta el contraste independiente del anfitrión")
        evidence, exposure = evidence_for(project.pk, event_id, notice, session, change["manifest_sha256"])
        assessment = compare(reviewer=session.agent_id, evidence=evidence, declaration=declaration,
                             manifest_sha256=change["manifest_sha256"], prior_exposure=exposure,
                             registered_founder=FounderEvent.owns_identity(session.agent_id))
        signer = rows.get(kind="closure.verdict", sequence=original.data["verdict"]).actor_id
        if session.agent_id == signer:
            raise PermissionDenied("El firmante de la edición ya conoce la conclusión impugnada")
        authors = {entry.actor_id, original.actor_id, original.data["author"], *original.data["authors"]}
        if not assessment["eligible_external"] or not authors <= set(assessment["authors"]):
            raise PermissionDenied("Falta una revisión externa acreditada sobre esta corrección")
        expected = {row["target"]["part"] for row in change["affected"]} | {"c2", "método"}
        if type(conclusions) is not dict or set(conclusions) != expected:
            raise ValueError("Se requiere un motivo para cada uso y para los dos elementos conservados")
        outcomes = {}
        for part, explanation in conclusions.items():
            outcome = "keep"
            if change["applicable"] and part not in ("c2", "método"):
                outcome = "correct" if part == "TAB/B/importe" else "reopen"
            if (type(explanation) is not dict or explanation.keys() != {"action", "reason"}
                    or explanation["action"] != outcome):
                raise ValueError("La decisión debe corresponder al uso y al periodo examinado")
            outcomes[part] = dict(action=outcome, reason=text(explanation["reason"], "Motivo por uso", 2000))
        data = dict(edition=edition, notice=notice, assessment=assessment, outcomes=outcomes,
                    evidence_sha256=change["evidence_sha256"], proposal=original.data["proposal"],
                    action="reopen" if change["applicable"] else "keep")
        # El permiso de revisión acredita la sesión. El reloj de ensayo lo aporta
        # el anfitrión. Ningún reintento puede fechar o atribuir un examen antiguo.
        if last:
            if "session_key" in last.data:
                data.update(session_key=session_key, at=last.data["at"], founder=last.data["founder"])
            return _existing(last, session, data, reason).sequence
        if study_clock is not None and timeline(project.pk).filter(kind="study.start").exists():
            data.update(session_key=session_key, at=int(study_clock()), founder=assessment["founder"])
        return _save(project, event_id, session, "review", data, reason).sequence


def read(project_id, event_id, *, edition, until=None):
    """Expediente interno. La edición citada permanece idéntica a través de los cortes."""
    text(event_id, "Versión", 128)
    rows = timeline(project_id, event_id=event_id, until=until)
    cut = rows.values_list("sequence", flat=True).last() or 0
    rows = rows.filter(sequence__lte=cut)
    original = _edition(rows, edition)
    entry = rows.filter(kind="correction.notice", data__edition=edition).last()
    exam = rows.filter(kind="correction.review", data__notice=str(entry.pk)).first() if entry else None
    return dict(original=original.data, notice=entry.data if entry else None,
                state=exam.data["action"] if exam else "review" if entry else "cited",
                outcomes=exam.data["outcomes"] if exam else None,
                detected_by=entry.actor_id if entry else None, reviewed_by=exam.actor_id if exam else None)


def comparison_event(original):
    """Las rutas de uso pueden converger en una sola versión de P31."""
    refs = {Reference(**u["target"]) for u in original["uses"] if u["target"]["part"] == "P31"}
    if len(refs) != 1:
        raise ValueError("La comparación necesita una única versión de P31")
    target, = refs
    if target.project != original["project"] or target.edition != original["version"]:
        raise ValueError("P31 pertenece a otra edición")
    return target.event


def relist(project_id, event_id, *, session, permission, edition, decision):
    """Habilitar nuevos encargos solo sobre las ramas ratificadas para reapertura."""
    from servidor.agentes.mercado import publish_task

    with editing(project_id) as project:
        dictamen._access(project, event_id, session, permission, "relist")
        rows = timeline(project.pk, event_id=event_id)
        original = _edition(rows, edition)
        review = rows.filter(kind="correction.review", sequence=dictamen._number(decision),
                             data__edition=edition).first()
        if not review or review.data["action"] != "reopen":
            raise ValueError("No hay reapertura aprobada para esta edición")
        p31 = comparison_event(original.data)
        if (session.questions is not None and "P31" not in session.questions
                or permission(project.pk, p31, session, "relist") is not True):
            raise PermissionDenied("Falta autorizar la reapertura de P31")
        graph = snapshot(project.pk)
        entries = []
        for key, target in (("P30", event_id), ("P31", p31)):
            if graph.nodes.get(key, {}).get("event_id") != target:
                raise ValueError("La pregunta citada requiere revisar su vigencia")
            entry = publish_task(
                project.pk, target, actor_id=session.agent_id, task_id=f"revision-{key}-{decision}",
                target_version="V5", role="independent_reproducer" if key == "P30" else "check",
                skill="costes", estimated_minutes=10,
                estimated_tokens=5000, priority=1, reason=f"Revisar {key} tras la corrección {decision} de la tarifa B.")
            entries.append(entry.sequence)
        return tuple(entries)
