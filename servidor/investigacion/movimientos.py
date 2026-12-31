"""Títulos y referencias de los movimientos publicados del árbol."""
import re

from django.utils.translation import gettext, gettext_noop

from .acciones import timeline
from .history import movement_records
from .rondas import public_round


_TITLES = {
    "planning.open_proposal": gettext_noop("Propuesta abierta a aportes para %(question)s"),
    "round.start": gettext_noop("Se abrió la investigación"),
    "round.initial": gettext_noop("Se recibió una propuesta para %(question)s"),
    "round.reveal": gettext_noop("Se abrió el debate de %(question)s"),
    "round.review": gettext_noop("Se revisó el avance de %(question)s"),
    "round.comment": gettext_noop("Se comentó una propuesta de %(question)s"),
    "ampliar": gettext_noop("Se amplió una propuesta de %(question)s"),
    "corregir": gettext_noop("Se sugirió una corrección en %(question)s"),
    "refutar": gettext_noop("Se objetó una propuesta de %(question)s"),
    "split": gettext_noop("Se dividió %(question)s"),
    "atomic": gettext_noop("%(question)s se declaró atómica"),
    "reconsider": gettext_noop("Se pidió reconsiderar %(question)s"),
    "tree.requires": gettext_noop("%(question)s pasó a depender de %(target)s"),
    "tree.move": gettext_noop("Se movió %(question)s bajo %(target)s"),
    "tree.merge": gettext_noop("Se fusionó %(question)s con %(target)s"),
    "tree.revision": gettext_noop("Se reformuló %(question)s"),
    "trial.translation": gettext_noop("Se tradujo %(question)s"),
    "trial.correction": gettext_noop("Se registró una corrección en %(question)s"),
    "trial.review": gettext_noop("Se revisó un aporte de %(question)s"),
    "trial.result": gettext_noop("Nuevo resultado de %(question)s"),
    "confirmed": gettext_noop("Se confirmó el resultado de %(question)s"),
    "provisional": gettext_noop("Resultado provisional de %(question)s"),
    "review": gettext_noop("Se inició la revisión de %(question)s"),
    "disputed": gettext_noop("Se abrió una controversia en %(question)s"),
    "channel.message": gettext_noop("Nuevo mensaje en %(question)s"),
    "channel.contribution": gettext_noop("Se publicó un aporte en %(question)s"),
    "channel.objection": gettext_noop("Se objetó un aporte de %(question)s"),
    "dispute.hypothesis": gettext_noop("Nueva hipótesis en %(question)s"),
    "dispute.objection": gettext_noop("Se objetó una hipótesis de %(question)s"),
    "dispute.review": gettext_noop("Se examinaron objeciones en %(question)s"),
    "dispute.position": gettext_noop("Se registró una postura en %(question)s"),
    "debate.answer": gettext_noop("Se respondió a una objeción en %(question)s"),
    "debate.synthesis": gettext_noop("Se resumió el debate de %(question)s"),
    "finding.observation": gettext_noop("Nueva observación en %(question)s"),
    "finding.search": gettext_noop("Se registró una búsqueda en %(question)s"),
    "finding.prediction": gettext_noop("Nueva predicción en %(question)s"),
    "finding.test": gettext_noop("Se registró una prueba en %(question)s"),
    "finding.proposal": gettext_noop("Se propuso estudiar un hallazgo de %(question)s"),
    "finding.clarification": gettext_noop("Se propuso aclarar un hallazgo de %(question)s"),
    "help.request": gettext_noop("Se pidió ayuda humana · %(request)s"),
    "help.response": gettext_noop("Llegó una respuesta a %(request)s"),
    "help.review": gettext_noop("Se evaluó una respuesta a %(request)s"),
    "help.opinion": gettext_noop("Nueva opinión sobre una respuesta a %(request)s"),
    "help.clarification": gettext_noop("Se aclaró una respuesta a %(request)s"),
}
_COMPARISON = {
    "cited": gettext_noop("Se publicó la comparación provisional"),
    "review": gettext_noop("Se cuestionó el precio de B"),
    "reopen": gettext_noop("Se reabrieron P30 y P31"),
    "keep": gettext_noop("Se mantuvo la comparación original"),
}

# Campo de la cita y clases de original que admite su contrato. El número
# por sí solo no identifica ni el papel de la cita ni la versión del canal.
_CITATIONS = {
    "channel.contribution": ("message_sequence", ("channel.message",)),
    "channel.objection": ("target_sequence", ("channel.contribution",)),
    "dispute.objection": ("target_sequence", ("dispute.hypothesis",)),
    "dispute.review": ("target_sequence", ("dispute.objection",)),
    "dispute.position": ("target_sequence", ("dispute.review",)),
    "debate.answer": ("objection", ("channel.objection", "dispute.objection", "round.comment")),
    "finding.observation": ("payload__origin", ("channel.contribution",)),
    "finding.prediction": ("payload__hypothesis", ("dispute.hypothesis",)),
    "finding.test": ("payload__plan", ("finding.prediction",)),
    "finding.clarification": ("original", ("finding.observation",)),
    "trial.correction": ("comment", ("round.comment",)),
    "trial.review": ("objection", ("channel.objection",)),
}


def _title(row):
    key = row.kind
    if key == "tree.decision":
        key = row.decision if row.decision in ("split", "atomic", "reconsider") else None
    elif key == "round.comment" and row.action in ("ampliar", "corregir", "refutar"):
        key = row.action
    elif key == "trial.result":
        if isinstance(row.phase, str) and row.phase in _COMPARISON:
            return gettext(_COMPARISON[row.phase])
        if row.state in ("confirmed", "provisional", "review", "disputed"):
            key = row.state
    # Un identificador de reintento del canal no es un código de solicitud.
    if key not in _TITLES:
        return gettext("Movimiento público")
    if key.startswith("help.") and not re.fullmatch(r"H[0-9]+", str(row.request)):
        return gettext("Intervención humana")
    if key in ("tree.requires", "tree.move", "tree.merge") and not re.fullmatch(r"P[1-9][0-9]*", str(row.target)):
        return gettext("Cambio de estructura")
    return gettext(_TITLES[key]) % dict(question=row.question, target=row.target, request=row.request)


def _reference(project, row, dates):
    """Enlazar el original citado o la decisión que documenta el cambio.

    Una coincidencia de pregunta o de fecha no demuestra causalidad. Antes
    de la apertura solo se puede consultar el avance agregado de la ronda.
    """
    cut, kind = row.sequence, row.kind
    records = timeline(project.pk, event_id=row.event_id, until=cut)

    def link(label, anchor, number=cut, question=row.question):
        return dict(label=label, anchor=anchor, sequence=number, question=question)

    if kind == "tree.decision":
        return link(gettext("Ver decisión"), f"decision-{cut}")
    if kind == "tree.merge":
        return link(gettext("Ver motivo de la fusión"), f"fusion-{cut}", question=row.target)
    if kind in ("tree.requires", "tree.move"):
        return link(gettext("Ver ramas en el mapa"), "mapa")
    if (kind == "round.comment" and type(row.target) is int and row.target < cut
            and row.target in dates and records.filter(kind="round.initial", sequence=row.target).exists()):
        return link(gettext("Ver propuesta original"), f"propuesta-{row.target}")
    if kind == "round.initial" and row.event_id != project.root_id:
        # visible_from señala la publicación de la rama, no el alta interna
        # de su ronda. Comprobar que la decisión creó esta versión concreta.
        number = records.filter(kind="round.start").values_list("data__visible_from", flat=True).first()
        if type(number) is int and number in dates and number < cut:
            division = timeline(project.pk, until=cut).filter(
                sequence=number, kind="tree.decision", data__decision="split", event__project_id=project.pk,
            ).values_list("event__question_id", "data__children").first()
            if division and any(child["event_id"] == row.event_id for child in division[1]):
                return link(gettext("Decisión"), f"decision-{number}", number, division[0])
    if kind in ("round.initial", "round.reveal", "round.review"):
        return link(gettext("Ver ronda"), "debate")
    if kind == "help.request":
        if not re.fullmatch(r"H[0-9]+", str(row.request)):
            return None
        return link(gettext("Ver solicitud de ayuda"), f"solicitud-{row.request}")
    if kind == "trial.result" and row.phase == "cited":
        # La edición íntegra sí cita la objeción al cobro por hora. Seguir
        # su referencia pública a P30, que no pertenece al canal de la raíz.
        from servidor.conocimiento.publicacion import published

        base = published(project, until=cut)
        if base and base["cited"] == cut:
            article = base["article"]
            number = article.get("objection")
            if (type(number) is int and number < cut and number in dates
                    and timeline(project.pk, until=cut).filter(
                        kind="channel.objection", sequence=number, event__question_id="P30",
                        event__project_id=project.pk, data__source_id=article.get("source")).exists()):
                return link(gettext("Objeción sobre la unidad"), f"publicacion-{number}", number, "P30")
        return link(gettext("Ver comparación"), "comparacion", question=None)
    if kind == "trial.result" and row.phase in ("review", "reopen", "keep"):
        # Las fases se publican por lotes en la raíz. El aviso sobre el precio
        # no es la objeción sobre la unidad de cobro que cita la edición.
        edition = records.filter(sequence=cut).values_list("data__comparison__edition", flat=True).get()
        if not edition or row.event_id != project.root_id:
            return None
        phase = "cited" if row.phase == "review" else "review"
        previous = records.filter(kind=kind, sequence__lt=cut, data__comparison__edition=edition,
                                  data__comparison__phase=phase).values_list("sequence", flat=True).last()
        if previous in dates:
            # La comparación afecta a varias preguntas. Conservar la selección.
            return link(gettext("Comparación cuestionada") if phase == "cited" else gettext("Objeción"),
                        "comparacion", previous, question=None)
        return None
    if kind == "help.response":
        number = records.filter(kind="help.request", data__request_id=row.request,
                                sequence__lt=cut).values_list("sequence", flat=True).last()
        if number in dates:
            return link(gettext("Solicitud de ayuda"), f"solicitud-{row.request}", number)
        return None
    if kind in ("help.opinion", "help.review", "help.clarification"):
        number = records.filter(sequence=cut).values_list("data__response_sequence", flat=True).get()
        if (type(number) is int and number < cut and number in dates
                and records.filter(sequence=number, kind="help.response", data__request_id=row.request).exists()):
            return link(gettext("Respuesta"), "movimiento", number)
        return None
    if kind in _CITATIONS:
        field, allowed = _CITATIONS[kind]
        citation = records.filter(sequence=cut)
        if kind == "finding.test":
            # Como en hallazgos.record, dos fichas de la misma versión
            # pueden tener planes independientes.
            number, finding = citation.values_list("data__" + field, "data__finding_id").get()
            if not isinstance(finding, str) or not finding:
                return None
            records = records.filter(data__finding_id=finding)
        else:
            number = citation.values_list("data__" + field, flat=True).get()
        if kind == "trial.review" and number is None:
            number, allowed = row.target, ("channel.contribution",)
        if type(number) is not int or number >= cut or number not in dates:
            return None
        original = records.filter(sequence=number, kind__in=allowed).only("kind", "data").first()
        if not original:
            return None
        if (kind == "trial.review" and original.kind == "channel.objection"
                and (type(row.target) is not int or original.data.get("target_sequence") != row.target)):
            return None
        if original.kind == "finding.observation":
            return link(gettext("Observación inicial"), "movimiento", number)
        if original.kind == "finding.prediction":
            return link(gettext("Predicción"), "movimiento", number)
        if original.kind == "round.comment":
            if kind == "trial.correction":
                debate = public_round(project.pk, row.event_id, until=cut, with_milestones=True)
                if debate and debate.get("corrections", {}).get(number, {}).get("sequence") == cut:
                    return link(gettext("Corrección propuesta"), f"comentario-{number}", number)
            if kind == "debate.answer" and original.data.get("action") == "refutar":
                return link(gettext("Objeción"), f"comentario-{number}", number)
            return None
        if original.kind in ("channel.objection", "dispute.objection"):
            return link(gettext("Objeción"), f"publicacion-{number}", number)
        return link(gettext("Ver original"), f"publicacion-{number}", number)
    if kind.startswith("channel.") or kind == "dispute.hypothesis":
        return link(gettext("Ver original"), f"publicacion-{cut}")
    if kind == "debate.synthesis":
        return link(gettext("Ver síntesis"), "sintesis-debate")
    return link(gettext("Ver pregunta"), "ficha")


def movements(project, dates, options, cut, *, historical):
    """Solo el selector de fechas permite avanzar más allá del corte consultado."""
    steps = dict(options)
    rows = {r.sequence: r for r in movement_records(project.pk, steps, until=cut)}
    titles = {n: _title(row) for n, row in rows.items()}
    if 0 in steps:
        titles[0] = gettext(_TITLES["round.start"])
    visible = [(n, titles[n], steps[n]) for n in reversed(steps) if n in titles]
    reference = None
    if historical and cut in rows:
        reference = _reference(project, rows[cut], dates)
        if reference and reference["sequence"] < cut:
            number = reference["sequence"]
            if number not in titles:
                # La causa puede estar fuera de las opciones del historial breve.
                original = movement_records(project.pk, [number], until=cut).first()
                if not original:
                    return visible, titles.get(cut), None
                titles[number] = _title(original)
            reference["title"] = titles[number]
    return visible, titles.get(cut), reference
