"""T039. Ensayo interno para una pregunta atómica sobre una tarifa de La Horda.

El coordinador acredita la competencia del responsable del método y del
revisor. El servicio enlaza una recepción, un cálculo y la evaluación de
independencia por su secuencia. Cada lectura recalcula las objeciones y
la vigencia del dictamen hasta el corte solicitado. No publica un proyecto.
"""
import csv
from fractions import Fraction
from io import StringIO
import json

from django.core.exceptions import PermissionDenied

from kit.nucleo.paquetes import digest, encode, validate_source_reference
from servidor.administracion.estado import require_active
from servidor.agentes.canales import public_channel
from servidor.agentes.mercado import Session
from servidor.investigacion.acciones import append, editing, text, timeline
from servidor.investigacion.ayuda import availability
from servidor.investigacion.grafo import snapshot
from .auditoria import report
from .cierre import OUTCOMES, evaluate, file_checks
from .conflictos import status
from .desacuerdo import from_channel
from .replica import _binding, check_reopening, prepare_sample


# Alcance explícito del ensayo de tarifas V4 y V5. No se interpreta prosa libre como
# conformidad con unas cifras o con unas condiciones distintas.
SCOPE = "Un único turno de sala. No se comparan días distintos."
CONDITION = "Los precios se sostienen para una reserva individual. El calendario se evalúa en P31."


# Este guion solo se puede aplicar a las dos evidencias ficticias de la sala.
ROOM_CLAIM = "Si un turno dura una hora, el coste de 2029 es 12 EUR/h."
ROOM_REPLY = "El anexo de H04 indica dos horas por turno en 2029. 12 EUR divididos entre 2 son 6 EUR/h."
ROOM_VERDICT = "Se descartan los 12 EUR/h. La tarifa vigente sigue abierta."
ROOM_TARIFF = "12 euros por turno"
ROOM_ANNEX = "Cada turno dura dos horas."


def check_room_refutation(article, agreement):
    """Cotejar el acuerdo y las intervenciones al corte, sin consultar el estado actual."""
    if article.get("confirmed", False) is not False or article.get("simulated", True) is not True:
        raise ValueError("La refutación de P1 solo acredita un ensayo sin confirmar")
    if "refutation" not in article:
        return  # Las primeras ediciones solo enlazan las intervenciones.
    ref = article["refutation"]
    credits = article.get("credits")
    evidence = article.get("evidence")
    verdict = f"/p/{article['project']}/?pregunta=P1&vista=red&corte={article['cut']}"
    # El acuerdo se guarda junto a la edición, fuera de la huella del artículo.
    # Una proyección de lectura puede haber omitido los tres importes.
    amounts = {"price": 12, "hours": 2, "hourly": 6}
    if (agreement != "12 EUR / 2 h = 6 EUR/h · 2029" or article.get("period") != 2029
            or any(k in article and article[k] != v for k, v in amounts.items())):
        raise ValueError("El acuerdo contradice la refutación de P1")
    if (not isinstance(ref, dict) or ref.get("independent") is not False
            or article.get("reviewer") != "Nadir" or article.get("verdict") != verdict
            or article.get("discarded") != "12 EUR/h" or article.get("pending") != "Tarifa vigente"
            or ref.get("claim") != ROOM_CLAIM or ref.get("reply") != ROOM_REPLY
            or type(ref.get("target")) is not int or type(ref.get("objection")) is not int
            or type(article.get("delivery")) is not int or type(article.get("validation")) is not int
            or not 0 < article["delivery"] < ref["target"] < ref["objection"] < article["cut"]
            or not 0 < article["validation"] < ref["objection"]):
        raise ValueError("La refutación no corresponde al dictamen simulado de P1")
    sources = (ref.get("claim_source"), ref.get("reply_source"))
    if (not all(isinstance(s, str) and s.strip() for s in sources) or sources[0] == sources[1]
            or not isinstance(evidence, list) or len(evidence) != 2
            or [(e.get("source"), e.get("passage")) for e in evidence if isinstance(e, dict)]
            != [(sources[0], ROOM_TARIFF), (sources[1], ROOM_ANNEX)]
            or not isinstance(credits, list) or len(credits) != 2
            or [(c.get("role"), c.get("number")) for c in credits if isinstance(c, dict)]
            != [("original", ref["target"]), ("objection", ref["objection"])]):
        raise ValueError("La refutación no corresponde al dictamen simulado de P1")


def room_delivery(project, *, until=None):
    """La simulación de P1 cita una única entrega a2 de la raíz de la sala."""
    rows = timeline(project.pk, event_id=project.root_id, until=until)
    candidates = list(rows.filter(kind="handoff.delivery", data__input__project_id=project.pk,
                                  data__input__question_id="P1", data__input__contribution_version="a2")[:2])
    if len(candidates) != 1:
        raise ValueError("La simulación requiere una única entrega a2 de esta sala")
    return candidates[0]


def _room_records(project, verdict, until):
    rows = timeline(project.pk, event_id=project.root_id, until=until)
    reviews = list(rows.filter(kind="trial.review", actor_id="Nadir")[:2])
    if len(reviews) != 1 or verdict != f"/p/{project.pk}/?pregunta=P1&vista=red&corte={reviews[0].sequence}":
        raise ValueError("Falta el dictamen simulado de Nadir de esta sala")
    review = reviews[0]
    delivery = room_delivery(project, until=until)
    body = delivery.data["input"]
    if (review.data.get("delivery") != delivery.sequence or delivery.sequence >= review.sequence
            or body["target_version"] != f"V{project.root.version}"):
        raise ValueError("El dictamen simulado no cita la entrega a2 de esta sala")
    return review, delivery


def room_links(project, verdict, tracking, *, until=None):
    """Antes de publicar se exige el acuse del anfitrión y el seguimiento del titular."""
    from servidor.agentes.relevo import acknowledged_entry
    from servidor.agentes.contrato import Rejected

    review, delivery = _room_records(project, verdict, until)
    try:
        receipt = acknowledged_entry(delivery)
    except Rejected as exc:
        raise ValueError("No se pudo verificar el comprobante de a2") from exc
    if (receipt["version"] != project.root.version
            or receipt["author"]["agent_id"] != delivery.actor_id or receipt["author"]["alias"] != "Sol"
            or tracking != receipt["tracking_url"]):
        raise ValueError("El seguimiento no corresponde a la entrega a2 de esta sala")
    return review, delivery, receipt


def room_review(project, verdict, tracking, *, cut=None):
    """El reintento conserva el dictamen citado y comprueba de nuevo el acuse vigente."""
    review, delivery, receipt = room_links(project, verdict, tracking, until=cut)
    if cut is not None and review.sequence != cut:
        raise ValueError("El dictamen simulado no coincide con el corte de la edición")
    return _room_review(project, review, delivery, receipt["tracking_id"])


def cited_room_review(project, verdict, cut):
    """Releer una cita ya emitida desde el historial, sin consultar la bandeja privada actual."""
    review, delivery = _room_records(project, verdict, cut)
    rows = timeline(project.pk, event_id=project.root_id, until=delivery.sequence - 1)
    joined = rows.filter(kind="channel.join", sequence=delivery.data["join_sequence"],
                         actor_id=delivery.actor_id).first()
    if (review.sequence != cut or not joined or joined.data["question_id"] != "P1"
            or joined.data["version"] != project.root.version
            or joined.data["author"]["agent_id"] != delivery.actor_id
            or joined.data["author"]["alias"] != "Sol"):
        raise ValueError("La entrega de la edición no corresponde al canal de P1")
    return _room_review(project, review, delivery, str(joined.pk))


def _room_review(project, review, delivery, tracking_id):
    from servidor.investigacion.red import reviews_by_post

    cut = review.sequence
    channel = public_channel(project.pk, project.root_id, until=cut)
    by_number = {entry["sequence"]: entry for entry in channel}
    claim = by_number.get(review.data.get("target"))
    reply = by_number.get(review.data.get("objection"))
    if (not claim or not reply or claim["kind"] != "contribution" or reply["kind"] != "objection"
            or not delivery.sequence < claim["sequence"] < reply["sequence"] < cut
            or reply["target_sequence"] != claim["sequence"] or reply["target_version"] != project.root.version
            or reply["objection_scope"] != "calculo" or review.data.get("discarded") != "12 EUR/h"
            or review.data.get("open") != "Tarifa vigente" or review.reason != ROOM_VERDICT
            or claim["body"] != ROOM_CLAIM or reply["body"] != ROOM_REPLY):
        raise ValueError("El dictamen simulado debe citar la refutación del cálculo de P1")
    reviews = reviews_by_post(project.pk, project.root_id, channel, cut)
    for entry, origin, actor in ((claim, "reviewed", "Nube"), (reply, "cited", "Río")):
        if entry["version"] != project.root.version or entry["author"]["agent_id"] != actor:
            raise ValueError("La autoría o la versión no corresponde al dictamen de ensayo de P1")
        if not any(r["sequence"] == cut and r["origin"] == origin and r["simulated"]
                   for r in reviews.get(entry["sequence"], ())):
            raise ValueError("La refutación no consta en el canal público de esta sala")

    evidence = _room_evidence(project, cut, claim, reply, delivery.data["input"])
    return dict(cut=cut, reviewer=review.actor_id, discarded=review.data["discarded"], pending=review.data["open"],
                delivery=delivery.sequence, receipt=delivery.data["receipt_id"], tracking_id=tracking_id,
                claim=claim, reply=reply, **evidence)


def _room_evidence(project, cut, claim, reply, body):
    from servidor.administracion.models import PublicSource
    from servidor.investigacion.ayuda import requests

    case = requests(project.pk, until=cut).get("H04")
    accepted = case and case["accepted"]
    if (not accepted or case["request"].data["public"] is not True
            or accepted.project_id != project.pk or accepted.event_id != project.root_id
            or accepted.sequence >= reply["sequence"] or accepted.data["source_id"] != reply["source_id"]):
        raise ValueError("La objeción requiere el anexo público verificado de H04")
    response = case["responses"].get(accepted.data["response_sequence"])
    answers = case["current_answers"].get(accepted.data["response_sequence"], {})
    if (not response or response.project_id != project.pk or response.event_id != project.root_id
            or not case["request"].sequence < response.sequence < accepted.sequence
            or response.data["source_id"] != reply["source_id"]
            or answers.get("validity") != "2029" or answers.get("information") != "2 horas"):
        raise ValueError("H04 debe acreditar la duración del turno en 2029")
    sources = PublicSource.objects.filter(event_id=project.root_id, event__project_id=project.pk)
    tariff = sources.filter(pk=claim["source_id"], passage=ROOM_TARIFF, citation__contains="2029").first()
    annex = sources.filter(pk=reply["source_id"], passage=ROOM_ANNEX).first()
    ref = body.get("evidence_ref")
    validate_source_reference(ref)
    ids = body.get("source_ids")
    if (not tariff or not annex or type(ids) is not list or not all(type(uid) is str for uid in ids)
            or claim["source_id"] not in ids
            or ref["project_id"] != project.pk or ref["event_id"] != project.root_id or ref["question_id"] != "P1"
            or ref["source_id"] != str(tariff.pk) or ref["version"] != "2029-v4"
            or ref["sha256"] != digest(tariff.passage.encode())):
        raise ValueError("El cálculo requiere la tarifa de a2 y el anexo de esta sala")
    price = int(tariff.passage.removesuffix(" euros por turno"))
    hours = int(answers["information"].removesuffix(" horas"))
    if hours <= 0 or price % hours:
        raise ValueError("El cálculo histórico de P1 requiere un importe por hora exacto")
    return dict(period=int(answers["validity"]), price=price, hours=hours, hourly=price // hours,
                validation=accepted.sequence, evidence=[
                    dict(source=str(source.pk), citation=source.citation, passage=source.passage)
                    for source in (tariff, annex)])


def tariff_statement(shift):
    return (f"B cuesta {Fraction(shift, 4)} EUR/h con cuatro horas "
            f"y {Fraction(shift, 2)} EUR/h con dos.")


def _access(project, event_id, session, permission, operation):
    require_active(project.pk)
    node = snapshot(project.pk).nodes.get("P30")
    if (not node or node["event_id"] != event_id or type(session) is not Session
            or session.questions is not None and "P30" not in session.questions
            or not callable(permission) or permission(project.pk, event_id, session, operation) is not True):
        raise PermissionDenied("Se necesita autorización vigente sobre P30")


def _number(sequence):
    if type(sequence) is not int or not 0 < sequence < 2**63:
        raise ValueError("Se necesita la secuencia exacta del registro")
    return sequence


def _reproduction(rows, release, sample):
    calculation = rows.get(kind="replication.calculation", sequence=release.data["calculation"])
    check_reopening(rows, release.data, sample, release.actor_id)
    values = calculation.data
    if (calculation.actor_id != release.actor_id or calculation.sequence >= release.sequence
            or release.data["target_version"] not in ("V4", "V5")
            or any(values[key] != expected or release.data[key] != expected
                   for key, expected in _binding(release.data, sample).items())):
        raise ValueError("El recálculo corresponde a otra entrega")
    inputs = json.loads(sample.inputs)
    hourly, shift = inputs["a_per_hour"], inputs["b_per_shift"]
    output = list(csv.reader(StringIO(sample.output.decode(), newline=""), strict=True))[1:]
    matches = (Fraction(values["four_hours"]) == Fraction(sample.declared) == Fraction(shift, 4)
               and Fraction(values["two_hours"]) == Fraction(shift, 2)
               and all(Fraction(amt) == Fraction(shift, int(hours)) for hours, amt in output)
               and all(Fraction(values["totals"]["A"][h]) == hourly * int(h)
                       and Fraction(values["totals"]["B"][h]) == shift for h in ("1", "2", "4")))
    return "passed" if matches else "failed"


def inspect_source(source):
    """Diagnóstico sin escribir ni exigir un cálculo imposible si falta una entrada."""
    audit = report(**source, decisive_ids=frozenset({"c1", "c2"}))
    parsed = json.loads(audit)
    required = {"TAB", "E123", "E124", "OUT"}
    rows = parsed["receipt"]["rows"]
    if any(row["artifact_id"] == "TAB" and row["version"] == "5" for row in rows):
        required.add("E125")
    for row in rows:
        if row["artifact_id"] in required:
            row["essential"] = True
    checks = file_checks(parsed)
    missing = sorted((required - {row["artifact_id"] for row in rows}) |
                     {r["artifact_id"] or "sin identificador" for r in rows
                      if r["essential"] and r["availability"] != "available"})
    if missing:
        checks["availability"] = "failed"
        if checks["integrity"] == "passed":
            checks["integrity"] = "unchecked"
    elif all(value == "passed" for value in checks.values()):
        try:
            prepare_sample(**source)
        except ValueError:
            checks["traceability"] = "failed"
    return dict(controls=checks, missing=missing, audit_sha256=digest(audit),
                state="open" if any(v != "passed" for v in checks.values()) else "awaiting_calculation")


def _context(project_id, event_id, answers, *, version, until=None):
    graph = snapshot(project_id, until=until)
    node = graph.nodes.get("P30")
    if not node or node["event_id"] != event_id:
        return (), ("inactive_question",), graph.cut
    inputs = availability(graph.project_id, graph=graph)["P30"]
    missing = tuple(sorted(set(inputs["missing"] + inputs["requests"])))
    # Una solicitud resuelta también cambia las pruebas que el revisor debe examinar.
    related = {"P30"}
    queue = ["P30"]
    while queue:
        key = queue.pop()
        for dependency in graph.requirements[key] + graph.children[key]:
            if dependency not in related:
                related.add(dependency)
                queue.append(dependency)
    records = timeline(project_id, until=graph.cut).filter(
        event_id__in=[graph.nodes[q]["event_id"] for q in related],
        kind__in=("help.request", "help.review", "help.use", "tree.requires", "tree.decision"))
    # La ampliación se registra en el origen, pero solo afecta al consumidor autorizado.
    basis = 0
    for record in records.order_by("-sequence").only("kind", "sequence", "data").iterator():
        if record.kind == "help.use" and not any(
                q in related and graph.nodes[q]["event_id"] == target
                for q, target in record.data["uses"].items()):
            continue
        basis = record.sequence
        break
    channel = public_channel(project_id, event_id, until=graph.cut)
    objections = {post["sequence"] for post in channel if post["kind"] == "objection"}
    if type(answers) is not dict or not answers.keys() <= objections:
        raise ValueError("Cada respuesta debe identificar una objeción de la pregunta")
    for seq, reason in answers.items():
        _number(seq)
        text(reason, "Justificación de la respuesta")
    blocking = objections - answers.keys()
    # La síntesis fija las respuestas. Una objeción posterior exige otra firma.
    if blocking:
        basis = max(basis, max(blocking))
    for group in from_channel(channel):
        if group["claim_id"] not in ("c1", "c2") or group["version"] != version:
            continue
        blocking.update(group["decisivas_pendientes"])
        blocking.update(item["objecion"] for item in group["pruebas_pendientes"])
        basis = max(basis, group["ultimo_cambio_bloqueo"])
        for row in group["historial"]:
            data = row["data"]
            if (row["kind"] == "dispute.review" and data["outcome"] != "upheld"
                    or row["kind"] == "dispute.position" and data["decision"] == "change"):
                basis = max(basis, row["sequence"])
    return tuple(sorted(blocking)), missing, basis


def _revision(rows, proposal):
    # Una diferencia de empaquetado no crea otra tarifa. El evento y la
    # versión de la contribución identifican el alcance de la objeción.
    notices = rows.filter(kind="correction.notice")
    if proposal.get("target_sha256"):
        notice = notices.filter(data__target_sha256=proposal["target_sha256"]).last()
    else:
        notice = notices.filter(data__replaces=proposal["manifest_sha256"]).last()
    if not notice:
        return None
    review = rows.filter(kind="correction.review", data__notice=str(notice.pk)).last()
    if not review:
        return "price_under_review"
    return "price_reopened" if review.data["action"] == "reopen" else None


def _synthesis_conflict(rows, reviewer):
    """Cada propuesta de la pregunta debe continuar la inmediatamente anterior en el corte."""
    previous = None
    contributed = False
    for number, actor, data in rows.filter(kind="closure.proposal").values_list("sequence", "actor_id", "data"):
        if (type(data) is not dict or "previous" not in data or type(data["previous"]) is not type(previous)
                or data["previous"] != previous):
            return "incomplete_proposal_history"
        contributed = contributed or actor == reviewer
        previous = number
    return "reviewer_contributed" if contributed else None


def propose(project_id, event_id, *, session, permission, source, release, conclusion, scope,
            method, rationale, satisfied, dissent=(), answers=None, previous=None):
    """La muestra exige los cinco controles. La validez del método se declara por separado."""
    text(rationale, "Motivo de la evaluación del método")
    if method not in ("passed", "failed", "unchecked"):
        raise ValueError("Falta la evaluación del método")
    if previous is not None:
        _number(previous)
    with editing(project_id) as project:
        _access(project, event_id, session, permission, "method")
        rows = timeline(project.pk, event_id=event_id)
        opened = rows.filter(kind="replication.reveal", sequence=_number(release)).first()
        criterion = rows.filter(kind="tree.decision", data__decision="atomic").first()
        if not opened or not criterion or criterion.sequence >= opened.data["calculation"]:
            raise ValueError("Los criterios deben registrarse antes del cálculo")
        if opened.actor_id == session.agent_id:
            raise PermissionDenied("El revisor externo no puede evaluar su propia síntesis")
        inspection = inspect_source(source)
        packet = prepare_sample(**source)
        if (packet.project_id, packet.event_id) != (str(project.pk), event_id):
            raise ValueError("La muestra no pertenece al expediente")
        checks = inspection["controls"]
        checks.update(reproduction=_reproduction(rows, opened, packet), scientific_validity=method)
        if checks["reproduction"] == "passed" and satisfied is True:
            shift = json.loads(packet.inputs)["b_per_shift"]
            if conclusion != tariff_statement(shift) or scope != SCOPE:
                raise ValueError("El texto de la síntesis no corresponde al recálculo de este turno")
        answers = {} if answers is None else answers
        pending, missing, basis = _context(project.pk, event_id, answers, version=opened.data["target_version"])
        decision = evaluate(controls=checks, criterion=tuple(criterion.data["closure_criteria"]),
                            satisfied=satisfied, conclusion=conclusion, scope=scope, missing=missing,
                            blocking=pending, dissent=dissent, review=None, independent=False)
        data = dict(previous=previous, criteria_sequence=criterion.sequence, release=release,
                    target_sha256=digest(encode(source["expected_target"])),
                    basis=basis, audit_sha256=inspection["audit_sha256"], manifest_sha256=packet.manifest_sha256,
                    packet_sha256=packet.packet_sha256, answers={str(k): v for k, v in answers.items()},
                    decision=decision)
        latest = rows.filter(kind="closure.proposal").last()
        if latest and (latest.data, latest.reason, latest.actor_id) == (data, rationale, session.agent_id):
            return latest.sequence
        if (latest.sequence if latest else None) != previous:
            raise ValueError("La versión de la síntesis ha cambiado")
        if _synthesis_conflict(rows, opened.actor_id):
            raise PermissionDenied("No se acredita un recálculo ajeno a la autoría de la síntesis")
        if _revision(rows, data):
            raise ValueError("La corrección necesita un cálculo sobre la nueva versión")
        if latest and state(project.pk, event_id)["state"] == "confirmed":
            raise ValueError("Una conclusión confirmada requiere una corrección trazable")
        return append(project, event_id, kind="closure.proposal", actor_id=session.agent_id,
                      reason=rationale, data=data, rule_id="primer-cierre", rule_version=1).sequence


def verdict(project_id, event_id, *, session, permission, proposal, assessment, basis, outcome, reason):
    """Registrar un dictamen explícito del revisor del cálculo, sin convertir apoyos en votos."""
    if outcome not in OUTCOMES:
        raise ValueError("Dictamen no reconocido")
    text(reason, "Motivo del dictamen")
    with editing(project_id) as project:
        _access(project, event_id, session, permission, "verdict")
        rows = timeline(project.pk, event_id=event_id)
        current = rows.filter(kind="closure.proposal").last()
        if not current or _number(proposal) != current.sequence:
            raise ValueError("Se necesita la síntesis vigente")
        if _revision(rows, current.data):
            raise ValueError("Se está revisando el importe de esta edición")
        release = current.data["release"]
        opened = rows.get(kind="replication.reveal", sequence=release)
        if session.agent_id != opened.actor_id:
            raise PermissionDenied("Solo el responsable del recálculo puede firmar su dictamen")
        if _withdrawal(rows, opened):
            raise PermissionDenied("El revisor se retiró de este recálculo")
        if _synthesis_conflict(rows, session.agent_id):
            raise PermissionDenied("El dictamen exige verificar la autoría de todas las versiones de la síntesis")
        if outcome == "conditioned" and reason != CONDITION:
            raise ValueError("El dictamen condicionado de la muestra requiere un único turno")
        evaluation = status(project.pk, event_id, release=release)
        if _number(assessment) != evaluation["assessment"] or "assessment_pending" in evaluation["reasons"]:
            raise ValueError("Se requiere la evaluación actual de independencia")
        answers = {int(k): v for k, v in current.data["answers"].items()}
        blocking, missing, actual = _context(project.pk, event_id, answers, version=opened.data["target_version"])
        if _number(basis) != actual:
            raise ValueError("Las pruebas han cambiado desde la lectura del revisor")
        if (blocking or missing) and outcome not in ("insufficient", "controversy"):
            raise ValueError("Hay pruebas u objeciones pendientes de examen")
        data = dict(proposal=proposal, assessment=assessment, outcome=outcome, basis=basis)
        prior = rows.filter(kind="closure.verdict", data__proposal=proposal, data__assessment=assessment,
                            data__basis=basis).first()
        if prior:
            if (prior.data, prior.reason) != (data, reason):
                raise ValueError("El dictamen original se conserva")
            return prior.sequence
        return append(project, event_id, kind="closure.verdict", actor_id=session.agent_id,
                      reason=reason, data=data, rule_id="primer-cierre", rule_version=1).sequence


def _withdrawal(rows, release):
    return rows.filter(kind="closure.withdrawal", actor_id=release.actor_id,
                       data__release=release.sequence).first()


def withdraw(project_id, event_id, *, session, permission, release, reason):
    """Retirar el dictamen citado en la edición 1.0 sin alterar la cita ni su corte."""
    text(reason, "Motivo de la retirada")
    with editing(project_id) as project:
        _access(project, event_id, session, permission, "withdrawal")
        rows = timeline(project.pk, event_id=event_id)
        opened = rows.filter(kind="replication.reveal", sequence=_number(release)).first()
        if not opened:
            raise ValueError("No hay recálculo identificable en esta pregunta")
        if opened.actor_id != session.agent_id:
            raise PermissionDenied("Solo el responsable del recálculo puede retirarse")
        prior = _withdrawal(rows, opened)
        if prior:
            if prior.reason != reason:
                raise ValueError("La retirada original se conserva")
            return prior.sequence
        proposal = rows.filter(kind="closure.proposal").last()
        if not proposal or proposal.data["release"] != release:
            raise ValueError("Falta la síntesis vigente de este recálculo")
        current = state(project.pk, event_id)
        signed = current["verdict_sequence"]
        if current["state"] != "confirmed" or not signed:
            raise ValueError("Falta el dictamen confirmado de la síntesis")
        citation = rows.filter(kind="correction.edition", sequence__gt=signed, data__version="1.0",
                               data__proposal=proposal.sequence, data__verdict=signed,
                               data__manifest_sha256=proposal.data["manifest_sha256"]).first()
        if not citation:
            raise ValueError("Falta una edición citada con este dictamen")
        content = citation.data.copy()
        edition = content.pop("edition", None)
        if (content.get("project") != project.pk or content.get("event") != event_id
                or digest(encode(content)) != edition):
            raise ValueError("La edición citada no coincide con su contenido")
        data = dict(release=release, proposal=proposal.sequence, verdict=signed, citation=citation.sequence)
        return append(project, event_id, kind="closure.withdrawal", actor_id=session.agent_id,
                      reason=reason, data=data, rule_id="primer-cierre", rule_version=1).sequence


def state(project_id, event_id, *, until=None):
    """Mantener el resultado provisional mientras el único pendiente sea el dictamen externo."""
    text(event_id, "Versión", 128)
    cut = timeline(project_id, until=until).values_list("sequence", flat=True).last() or 0
    rows = timeline(project_id, event_id=event_id, until=cut)
    current = rows.filter(kind="closure.proposal").last()
    if not current:
        return None
    data = current.data
    release = rows.get(kind="replication.reveal", sequence=data["release"])
    answers = {int(k): v for k, v in data["answers"].items()}
    blocking, missing, basis = _context(project_id, event_id, answers,
                                       version=release.data["target_version"], until=cut)
    eligibility = status(project_id, event_id, release=data["release"], until=cut)
    assessment = None if "assessment_pending" in eligibility["reasons"] else eligibility["assessment"]
    row = rows.filter(kind="closure.verdict", data__proposal=current.sequence, data__basis=basis,
                      data__assessment=assessment).first() if assessment else None
    revision = _revision(rows, data)
    conflict = _synthesis_conflict(rows, release.actor_id)
    withdrawn = _withdrawal(rows, release)
    if revision or conflict or withdrawn or (row and row.actor_id != release.actor_id):
        row = None
    result = data["decision"]
    from .cierre import Dissent
    dissent = tuple(Dissent(**{k: tuple(v) if type(v) is list else v for k, v in item.items()})
                    for item in result["dissent"])
    decision = evaluate(controls=result["controls"], criterion=tuple(result["criterion"]),
                        satisfied=result["satisfied"], conclusion=result["conclusion"], scope=result["scope"],
                        missing=missing, blocking=blocking, dissent=dissent,
                        review=row.data["outcome"] if row else None,
                        independent=eligibility["eligible_external"] and conflict is None)
    if revision or conflict == "incomplete_proposal_history":
        # Sin una síntesis vigente y trazable no cabe publicarla como provisional.
        if decision["state"] == "provisional":
            decision["reasons"].clear()
        decision.update(state="open", open_for_review=True)
        if revision:
            decision["reasons"].append(revision)
    elif decision["state"] == "provisional" and not row and not eligibility["eligible_external"]:
        # La síntesis guardada no conoce la evaluación del corte. Solo se
        # comunica su estado general, sin exponer vínculos ni declaraciones.
        reason = "independence_pending" if assessment is None else "independence_unmet"
        decision["reasons"].insert(0, reason)
    if conflict:
        decision["reasons"].insert(0, conflict)
    if withdrawn:
        decision["reasons"].insert(0, "reviewer_withdrawn")
    return dict(decision, proposal=current.sequence, basis=basis, method_reason=current.reason,
                verdict_sequence=row.sequence if row else None, reason=row.reason if row else None)
