"""Vista 03. Anotaciones públicas de una versión, separadas del dictamen científico.

El anfitrión acredita la sesión y proporciona la autorización para responder
a una objeción concreta o registrar la síntesis. Ningún lector decide el estado.
"""
from uuid import UUID

from django.core.exceptions import PermissionDenied
from django.utils.translation import gettext_noop

from servidor.administracion.models import PublicSource
from .acciones import append, editing, text, timeline
from .validacion_aportes import document_url


SCOPES = ("calculo", "metodo")
OPEN_STATES = ("pendiente", "en_evaluacion")
FINAL_STATES = ("resuelta", "descartada")
GRADES = ("baja", "parcial", "alta")
CHANNEL_OBJECTIONS = ("channel.objection", "dispute.objection")


def check_scope(scope, *, objection):
    if scope is not None and (not objection or scope not in SCOPES):
        raise ValueError("Solo una objeción puede indicar si cuestiona el cálculo o el método")


def _number(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError("Referencia de debate inválida")
    return value


def _texts(values):
    if type(values) not in (list, tuple):
        raise ValueError("Se necesita una lista de textos")
    return [text(v, "Texto de la síntesis") for v in values]


def cite_evidence(data, source_ids):
    """Cada texto conserva su posición incluso si dos evidencias coinciden."""
    if source_ids is None:
        return
    evidence = data["evidence"]
    count = len(evidence) if isinstance(evidence, list) else 1
    if evidence is None or type(source_ids) not in (list, tuple) or len(source_ids) != count:
        raise ValueError("Indica una fuente o ninguna para cada evidencia")
    if any(uid is not None for uid in source_ids):
        data["evidence_sources"] = [str(UUID(str(uid))) if uid is not None else None for uid in source_ids]


def check_evidence_sources(project_id, event_id, data):
    ids = set(data.get("evidence_sources", ())) - {None}
    if ids and PublicSource.objects.filter(
            event__project_id=project_id, event_id=event_id, pk__in=ids).count() != len(ids):
        raise ValueError("La fuente no pertenece a esta versión de la pregunta")


def link_evidence(project_id, event_id, debate, channel):
    """Resolver solo referencias de intervenciones visibles en este corte del debate."""
    if not debate or "opening" not in debate:
        return
    targets = {item["sequence"]: [item] for item in debate["comments"] if item.get("evidence")}
    for item in (*channel, *debate["comments"]):
        status = item.get("objection_status")
        if status and status["evidence"]:
            targets[status["sequence"]] = [status]
    if record := debate.get("synthesis"):
        record["citations"] = [dict(text=value) for value in record["evidence"]]
        targets[record["sequence"]] = record["citations"]

    # Las referencias no forman parte del paquete de recálculo. Consultarlas
    # en lote por secuencia evita convertir el texto libre en un destino.
    rows = timeline(project_id, event_id=event_id).filter(sequence__in=targets, data__has_key="evidence_sources")
    references = {}
    for number, date, ids in rows.values_list("sequence", "occurred_at", "data__evidence_sources"):
        if not isinstance(ids, list) or len(ids) != len(targets[number]):
            continue
        for value, target in zip(ids, targets[number], strict=True):
            if not isinstance(value, str):
                continue
            try:
                uid = UUID(value)
            except ValueError:
                continue
            references.setdefault(uid, []).append((date, target))
    sources = PublicSource.objects.filter(event__project_id=project_id, event_id=event_id, pk__in=references)
    for uid, received, citation in sources.values_list("pk", "received_at", "citation"):
        document = document_url(citation)
        for date, target in references[uid]:
            if document and received <= date:
                target["document"] = document


def _grounded(project_id, event_id, verdict, actor, until):
    """Contrastar la firma y su vigencia en T038/T039. Una simulación no acredita independencia."""
    from servidor.integridad.dictamen import state

    rows = timeline(project_id, event_id=event_id, until=until)
    signed = rows.filter(kind="closure.verdict", sequence=verdict).first()
    if not signed or signed.actor_id == actor or rows.filter(
            kind="round.initial", actor_id=signed.actor_id).exists():
        return False
    # Una respuesta posterior puede cambiar la conclusión sin alterar el
    # cálculo. El dictamen anterior no pudo examinar ese nuevo fundamento.
    if rows.filter(kind="debate.answer", sequence__gt=verdict).exists():
        return False
    decision = state(project_id, event_id, until=until)
    return bool(decision and decision["independent"] and decision["state"] == "confirmed"
                and decision["verdict_sequence"] == verdict)


def _check_target(rows, opening, data, actor):
    target = rows.filter(sequence=data["objection"], sequence__gt=opening.sequence).first()
    if target and target.kind == "round.comment":
        if (target.data["action"] == "refutar" and type(target.data["target"]) is int
                and target.data["target"] in opening.data["sequences"]):
            return
    elif target and target.kind in CHANNEL_OBJECTIONS:
        if target.kind == "dispute.objection" and data["state"] in FINAL_STATES:
            # Una anotación no puede sustituir el examen autorizado de T037.
            from servidor.integridad.desacuerdo import DISPUTES, proyectar

            groups = proyectar(dict(sequence=r.sequence, kind=r.kind, actor_id=r.actor_id, reason=r.reason,
                                    data=r.data.get("payload") if type(r.data) is dict else None)
                               for r in rows.filter(kind__in=DISPUTES, sequence__gt=opening.sequence))
            group = next(g for g in groups if any(i["sequence"] == target.sequence for i in g["historial"]))
            exam = next((r for r in reversed(group["historial"]) if r["kind"] == "dispute.review"
                         and target.sequence in r["data"]["addresses"]), None)
            if not exam or exam["actor_id"] != actor or exam["data"]["pending_test"]:
                raise ValueError("Hace falta el examen de esta objeción sin pruebas pendientes")
            argument = target.data["payload"]["argument_id"]
            if any(link["argumento"] == argument for link in group["evidencia_decisiva"]):
                raise ValueError("Falta examinar la evidencia decisiva de este argumento")
        return
    raise ValueError("La objeción no pertenece al debate público de esta versión")


def _record(project_id, event_id, session, request_id, authorize, kind, reason, data, language, previous):
    from servidor.agentes.canales import _can_publish, _publication

    text(event_id, "Versión", 128)
    text(request_id, "Solicitud", 128)
    if previous is not None:
        _number(previous)
    if language not in (None, "es", "en"):
        raise ValueError("Idioma no reconocido")
    with editing(project_id) as project:
        rows = timeline(project.pk, event_id=event_id)
        joined, prior = _publication(rows, session, request_id)
        data.update(join_sequence=joined.sequence, request_id=request_id, language=language,
                    alias=joined.data["author"]["alias"], previous=previous)
        if prior:
            if (prior.kind, prior.reason, prior.data) != (kind, reason, data):
                raise ValueError("La solicitud ya identifica otra intervención")
            return prior.sequence
        _can_publish(project, event_id, session, rows)
        if not callable(authorize) or authorize(project.pk, event_id, session, kind, data.get("objection")) is not True:
            raise PermissionDenied("Se necesita autorización para registrar esta intervención")
        opening = rows.get(kind="round.reveal")
        records = rows.filter(kind=kind)
        if kind == "debate.answer":
            _check_target(rows, opening, data, session.agent_id)
            records = records.filter(data__objection=data["objection"])
        else:
            if any(item["proposal"] not in opening.data["sequences"] for item in data["integrated"]):
                raise ValueError("Solo se pueden citar propuestas reveladas de esta ronda")
            if data["verdict"] and not _grounded(project.pk, event_id, data["verdict"], session.agent_id, None):
                raise ValueError("Falta un dictamen independiente vigente de esta versión")
        if records.values_list("sequence", flat=True).last() != previous:
            raise ValueError("El registro cambió. Consulta su última versión")
        check_evidence_sources(project.pk, event_id, data)
        return append(project, event_id, actor_id=session.agent_id, kind=kind, reason=reason, data=data).sequence


def _answer_fields(state, response, evidence, justification, effect):
    if state not in ("en_evaluacion", *FINAL_STATES):
        raise ValueError("Estado de objeción no reconocido")
    text(response, "Falta la respuesta")
    for value in (evidence, justification, effect):
        if value is not None or state in FINAL_STATES:
            text(value, "Para resolver o descartar hacen falta evidencia, justificación y efecto")


def answer_objection(project_id, event_id, *, session, request_id, authorize, objection_sequence,
                     state, response, evidence=None, source_id=None, justification=None, effect=None,
                     language=None, previous=None):
    """Responder a una objeción sobre un aporte, una hipótesis o una propuesta."""
    _answer_fields(state, response, evidence, justification, effect)
    data = dict(state=state, objection=_number(objection_sequence), evidence=evidence,
                justification=justification, effect=effect)
    if source_id is not None:
        cite_evidence(data, [source_id])
    return _record(project_id, event_id, session, request_id, authorize, "debate.answer",
                   response, data, language, previous)


def _assessment(convergence, evidence, verdict, grounds):
    if convergence not in ("sin_evaluar", *GRADES):
        raise ValueError("Grado de convergencia inválido")
    if convergence != "sin_evaluar":
        if not evidence:
            raise ValueError("Falta la evidencia determinante")
        _number(verdict)
        text(grounds, "Explica cómo sustenta la revisión el grado de convergencia")
    elif verdict is not None or grounds is not None:
        raise ValueError("Una convergencia sin evaluar no lleva dictamen ni fundamento")


def record_synthesis(project_id, event_id, *, session, request_id, authorize, next_step, agreements=(),
                     disagreements=(), evidence=(), source_ids=None, integrated=None, convergence="sin_evaluar",
                     verdict=None, grounds=None, language=None, previous=None):
    """Guardar lo declarado, sin convertir coincidencias, correcciones o disensos en acuerdos."""
    evidence = _texts(evidence)
    _assessment(convergence, evidence, verdict, grounds)
    if integrated is None:
        integrated = {}
    if type(integrated) is not dict:
        raise ValueError("Identifica cada propuesta por su número")
    for number in integrated:
        _number(number)
    data = dict(agreements=_texts(agreements), disagreements=_texts(disagreements), evidence=evidence,
                convergence=convergence, verdict=verdict, grounds=grounds,
                integrated=[dict(proposal=k, elements=_texts(integrated[k])) for k in sorted(integrated)])
    cite_evidence(data, source_ids)
    return _record(project_id, event_id, session, request_id, authorize, "debate.synthesis",
                   text(next_step, "Falta el próximo paso recomendado"), data, language, previous)


def pending():
    return dict(state="pendiente", sequence=None, responsible=None, response=None,
                evidence=None, justification=None, effect=None)


def apply_answers(items, rows):
    """Los destinos deben existir en la proyección pública del mismo corte y versión."""
    targets = {item["sequence"]: item for item in items if "objection_status" in item}
    if not targets:
        return
    for row in rows:
        if row.kind != "debate.answer":
            continue
        number = row.data.get("objection")
        if type(number) is not int or number not in targets or number >= row.sequence:
            continue
        item = targets[number]
        data = row.data
        if data.get("previous") != item["objection_status"]["sequence"]:
            continue
        try:
            text(data.get("alias"), "Responsable")
            _answer_fields(data.get("state"), row.reason, data.get("evidence"),
                           data.get("justification"), data.get("effect"))
        except ValueError:
            # Un registro incompleto no sustituye la última respuesta válida.
            continue
        item["objection_status"] = dict(
            sequence=row.sequence, actor=row.actor_id, responsible=data["alias"], response=row.reason,
            **{key: data.get(key) for key in ("state", "evidence", "justification", "effect", "language")})


def _current_grade(row, opening, evidence, until):
    data = row.data
    verdict = data.get("verdict")
    try:
        _assessment(data.get("convergence"), evidence, verdict, data.get("grounds"))
    except ValueError:
        return "sin_evaluar"
    if (verdict and opening < verdict < row.sequence
            and _grounded(row.project_id, row.event_id, verdict, row.actor_id, until)):
        return data["convergence"]
    return "sin_evaluar"


def annotate_round(debate, rows, until):
    """Reservar las anotaciones para la ficha, sin modificar el paquete de recálculo."""
    proposals = {p["sequence"] for p in debate["proposals"]}
    for comment in debate["comments"]:
        if (comment["action"] == "refutar" and type(comment["target"]) is int
                and comment["target"] in proposals):
            comment.update(objection_scope=comment.get("scope"), objection_status=pending())
    apply_answers(debate["comments"], rows)
    row = next((r for r in reversed(rows) if r.kind == "debate.synthesis"
                and r.sequence > debate["opening"]["sequence"]), None)
    if not row:
        return
    data = row.data
    # Revalidar también la lectura. Una lista con una entrada en blanco,
    # una cadena en lugar de lista o un dictamen posterior no son respaldo.
    try:
        evidence = _texts(data.get("evidence"))
    except ValueError:
        evidence = []
    grade = _current_grade(row, debate["opening"]["sequence"], evidence, until)
    debate["synthesis"] = dict(
        sequence=row.sequence, actor=row.actor_id, responsible=data["alias"], next_step=row.reason,
        convergence=grade, evidence=evidence, grounds=data["grounds"] if grade != "sin_evaluar" else None,
        needs_review=grade == "sin_evaluar" and data.get("convergence") in GRADES,
        **{key: data[key] for key in ("agreements", "disagreements", "integrated", "language")})


def _suggestion(pending, decision):
    """Orientación de lectura cuando nadie ha registrado un próximo paso."""
    if any(i["status"]["state"] == "pendiente" for i in pending):
        return gettext_noop("Responder a las objeciones pendientes con evidencia.")
    if pending:
        return gettext_noop("Completar la evaluación y documentar el efecto en la conclusión.")
    if not decision:
        return gettext_noop("Comparar las propuestas y decidir cómo formular la pregunta.")
    if decision["kind"] == "reconsider":
        return gettext_noop("Revisar la propuesta de referencia antes de decidir.")
    if decision["dissent"]:
        return gettext_noop("Contrastar los disensos con los criterios de cierre.")
    if decision["kind"] == "split":
        return gettext_noop("Comprobar las subpreguntas antes de evaluar la respuesta conjunta.")
    return gettext_noop("Contrastar la respuesta con los criterios de cierre y solicitar una revisión independiente.")


def debate_summary(debate, channel):
    """El par elegido solo acota la comparación. Aquí se reúnen todas las objeciones del corte."""
    if not debate or "opening" not in debate:
        return None
    groups = {key: [] for key in (*SCOPES, "sin_clasificar")}
    items = []
    posts = {p["sequence"]: p for p in channel}
    for item in (*channel, *debate["comments"]):
        if "objection_status" not in item:
            continue
        number = item["sequence"]
        if "action" in item:
            anchor, target, kind = "comentario", item["target"], "proposal"
            destination = f"propuesta-{target}"
        else:
            anchor, target = "publicacion", item["target_sequence"]
            original = posts.get(target)
            if (not original or target >= number or item["target_version"] != original["version"]):
                continue
            kind, destination = original["kind"], f"publicacion-{target}"
        scope = item["objection_scope"] if item["objection_scope"] in SCOPES else "sin_clasificar"
        items.append(dict(sequence=number, anchor=f"{anchor}-{number}", target=target, kind=kind,
                          destination=destination, status=item["objection_status"], scope=scope,
                          author=item.get("label") or item.get("actor") or item["author"]["alias"],
                          body=item.get("body", item.get("reason")), language=item.get("language")))
    items.sort(key=lambda i: i["sequence"])
    for item in items:
        groups[item["scope"]].append(item)
    record = debate.get("synthesis", {})
    elements = {v["proposal"]: v["elements"] for v in record.get("integrated", ())}
    decision = debate.get("decision")
    pending = [i for i in items if i["status"]["state"] in OPEN_STATES]
    corrections = debate.get("corrections", {})
    accepted = [(item, corrections[item["sequence"]]) for item in debate["comments"]
                if item["sequence"] in corrections]
    return dict(groups=[(key, group) for key, group in groups.items() if group or key in SCOPES],
                pending=pending,
                decision=decision, accepted=accepted, suggestion=None if record else _suggestion(pending, decision),
                integrated=[(p, elements.get(p["sequence"], [])) for p in debate["proposals"]],
                convergence=record.get("convergence", "sin_evaluar"), record=record)
