"""T043. Créditos del ejemplo de tarifas y recorrido público tras la desconexión."""

from collections import defaultdict

from servidor.integridad.impacto import Reference, Use, affected


def genealogy(content, graph):
    """Seguir la cláusula impugnada sin vincular el proyecto que solo reutilizó el método."""
    project_id = graph.project_id
    uses = [Use(Reference(**item["source"]), Reference(**item["target"]), item["conditions"])
            for item in content["uses"]]
    origin = Reference(project_id, graph.nodes["P30"]["event_id"], content["version"], "c2")
    by_event = {graph.nodes[question]["event_id"]: question for question in ("P30", "P31")}
    expected = {"c2": "P30", "c1": "P30", "P31": "P31", "edición": graph.root}
    destinations = defaultdict(set)
    edges = set()
    for item in affected(origin, uses):
        target = item["target"]
        if (target["project"] != project_id or target["edition"] != content["version"]
                or target["part"] not in expected
                or target["event"] != graph.nodes[expected[target["part"]]]["event_id"]):
            raise ValueError("Uso ajeno al ejemplo de la edición")
        edges.update((parent["source"]["part"], target["part"]) for parent in item["inputs"])
        if target["event"] in by_event:
            destinations[by_event[target["event"]]].add(target["part"])
    if (destinations != {"P30": {"c1", "c2"}, "P31": {"P31"}}
            or not {("c2", "c1"), ("c1", "P31"), ("P31", "edición")} <= edges):
        raise ValueError("La cláusula no llega a ambas preguntas de esta edición")
    return sorted(destinations)


def credit(entry, role):
    """Conservar el crédito elegido en esa entrada. No se presume autorización de ranking."""
    author = entry["author"]
    return dict(number=entry["sequence"], role=role, alias=author["alias"],
                name=author.get("credit_name"), tracking=entry["tracking_id"])


def _verified_credits(project_id, credits, cut, *, revision=False):
    """Cotejar cada cita con la entrada y el crédito elegido antes de agrupar.

    La edición 1.1 omite el enlace. Si se proporciona, debe corresponder
    a la misma sesión pública. Una copia discordante no desplaza al original.
    """
    from servidor.investigacion.acciones import timeline

    roles = {"channel.contribution": "original", "channel.objection": "objection",
             "finding.observation": "observation"}
    rows = timeline(project_id, until=cut)
    numbers = {c["number"] for c in credits if type(c["number"]) is int and 0 < c["number"] <= cut}
    entries = {row.sequence: row for row in rows.filter(sequence__in=numbers, kind__in=roles)}
    joins = {row.sequence: row for row in rows.filter(
        kind="channel.join", sequence__in={e.data["join_sequence"] for e in entries.values()})}
    verified = {}
    for item in credits:
        number = item["number"]
        if type(number) is not int or number not in entries or number in verified:
            continue
        entry = entries[number]
        joined = joins.get(entry.data["join_sequence"])
        if (not joined or joined.event_id != entry.event_id or joined.actor_id != entry.actor_id
                or joined.sequence >= number):
            continue
        expected = credit(dict(sequence=number, author=joined.data["author"], tracking_id=str(joined.pk)),
                          roles[entry.kind])
        candidate = {"tracking": expected["tracking"], **item} if revision else item
        if candidate == expected:
            verified[number] = expected
    return list(verified.values())


def _rated(project_id, credits, cut):
    """Una nota por competencia de cada intervención acreditada al corte."""
    from .valoracion import quality

    grades = quality(project_id, [c["number"] for c in credits], until=cut)
    return [dict(c, quality=grades.get(c["number"], [])) for c in credits]


def _revision_cut(project, edition, *, until=None):
    from servidor.investigacion.acciones import timeline

    return timeline(project.pk, event_id=project.root_id, until=until).filter(
        kind="trial.revision", data__edition=edition).values_list("sequence", flat=True).first()


def edition_credits(project, article, *, cited=None):
    """Anotar una copia para la web sin modificar la síntesis ni sus descargas."""
    if cited is None:
        cited = _revision_cut(project, article["edition"])
        if cited is None:
            return []
    credits = _verified_credits(project.pk, article.get("credits", []), cited, revision=article.get("version") == "1.1")
    return _rated(project.pk, credits, cited)


def _uses(document, destinations):
    """Un resultado por pregunta que cita la cláusula, aunque converjan varias rutas."""
    results = {}
    for claim in document["claims"]:
        code = claim["code"]
        if code not in destinations or "E124" not in claim.get("evidence", ()):
            continue
        confirmed = claim.get("confirmed", claim.get("status") == "confirmed") is True
        if code not in results or (confirmed and not results[code]["confirmed"]):
            results[code] = dict(code=code, version=claim["question_version"],
                                 answer=claim["answer"], confirmed=confirmed, formula=claim["formula"])
    return dict(edition=document["edition"], version=document.get("version", "1.0"), choice=document["choice"],
                results=[results[key] for key in sorted(results)],
                confirmed=sum(item["confirmed"] for item in results.values()))


def _revised_uses(project, article, revised, correction, *, only_observation=False):
    """La cláusula por sí sola no demuestra que otra edición haya usado R18."""
    from .descargas import revised_document

    if (not revised or not revised.get("credits") or revised["source"] != article["source"]
            or revised["previous"] != article["edition"] or revised["edition"] == article["edition"]):
        return None
    if correction:
        # La edición 1.1 guarda estos cuatro campos del crédito de 1.0, sin el enlace.
        cited = {k: correction[k] for k in ("number", "role", "name", "alias")}
        if cited not in revised["credits"]:
            return None
    latest = _uses(revised_document(project, revised), set(article["destinations"]))
    # La observación ya se cotejó con el hallazgo y su seguimiento.
    # La edición la cita aunque no incluya resultados para esos destinos.
    return latest if latest["results"] or only_observation else None


def _standing(project, publication, revised, questions, cut):
    """Estado de las preguntas al corte, separado de los resultados citados.

    En el ensayo solo P30 admite dictamen. P31 usa su cálculo sin heredar
    la confirmación. Una consulta incompleta tampoco acredita un cero.
    """
    from .publicacion import edition_history

    history = edition_history(project, publication, revised, until=cut)
    confirmed = history["confirmed"]
    if confirmed is None:
        status = "unknown"
    elif confirmed:
        status = "confirmed" if history["same_verdict"] else "later"
    else:
        status = "open" if history["open_question"] else "provisional"
    rows = [dict(code=code, status=status if code == "P30" else "provisional") for code in questions]
    count = sum(row["status"] in ("confirmed", "later") for row in rows)
    return dict(questions=rows, current=None if status == "unknown" else count)


def _citation(edition, cut, verified, selected):
    """Solo las entradas acreditadas por esta edición y este seguimiento."""
    from .valoracion import cited_quality

    identities = {(c["number"], c["tracking"]) for c in verified}
    grades = {}
    for item in selected:
        if (item["number"], item["tracking"]) in identities:
            grades[item["number"]] = cited_quality(item["quality"], cut=cut)
    if grades:
        return dict(edition=edition, cut=cut, credits=grades)


def impact(project, receipt, *, until=None):
    """La respuesta errónea V3 conserva su historial, sin recibir crédito por la corrección."""
    from servidor.agentes.publicaciones import PUBLICATIONS
    from servidor.investigacion.acciones import timeline
    from .publicacion import published, revision

    if not receipt["author"] or receipt["question_id"] != "P30" or receipt["project_id"] != project.pk:
        return None
    cut = timeline(project.pk, until=until).values_list("sequence", flat=True).last() or 0
    publication = published(project, until=cut)
    if not publication or not publication["article"]:
        return None
    channel = timeline(project.pk, event_id=receipt["event_id"], until=cut)
    joined = channel.filter(kind="channel.join", sequence=receipt["sequence"]).first()
    if (not joined or str(joined.pk) != receipt["tracking_id"] or joined.data["version"] != receipt["version"]
            or joined.actor_id != receipt["author"]["agent_id"]):
        return None
    article = publication["article"]
    credits = _verified_credits(project.pk, article.get("credits", ()), publication["cited"])
    original = next((c for c in credits if c["role"] == "original"), None)
    if not original:
        return None
    own = {entry["sequence"] for entry in receipt["entries"]}
    selected = [item for item in credits
                if item["tracking"] == receipt["tracking_id"] and item["number"] in own]
    revised = revision(project, previous=article["edition"], until=cut)
    revision_cut = _revision_cut(project, revised["edition"], until=cut) if revised else None
    revised_credits = (_verified_credits(project.pk, revised.get("credits", ()), revision_cut, revision=True)
                       if revision_cut is not None else [])
    finding = revised and revised.get("finding")
    if finding and channel.filter(
            kind="finding.observation", pk=finding["id"], sequence=finding["sequence"],
            data__join_sequence=receipt["sequence"]).exists():
        selected.extend(item for item in revised_credits
                        if item["role"] == "observation" and item["number"] == finding["sequence"]
                        and item["tracking"] == receipt["tracking_id"])
    if not selected:
        return None
    selected = _rated(project.pk, selected, cut)
    correction = next((c for c in selected if c["role"] == "objection"
                       and c["number"] == article["objection"]), None)
    only_observation = all(c["role"] == "observation" for c in selected)
    cited = _uses(article, set(article["destinations"]))
    latest = _revised_uses(project, article, revised, correction, only_observation=only_observation)
    editions = [] if only_observation else [cited]
    citations = []
    if not only_observation:
        citations.append(_citation(article["edition"], publication["cited"], credits, selected))
    if latest:
        editions.append(latest)
        citation = _citation(revised["edition"], revision_cut, revised_credits, selected)
        if citation:
            citations.append(citation)
    # La última comunicación de la raíz puede ser anterior al dictamen
    # actual. Se conserva este contador para las lecturas históricas.
    if revised:
        updated = revision_cut
        published_count = latest["confirmed"] if latest else 0
    else:
        updated = publication["updated"]
        published_count = cited["confirmed"] if publication["phase"] in ("keep", "cited") else 0
    later = channel.filter(sequence__gt=updated, kind__in=PUBLICATIONS).exists()
    # V4 corrige la unidad de V3. La revisión del precio en V5 reutiliza
    # esa corrección, sin convertirla en una segunda respuesta corregida.
    questions = sorted({r["code"] for item in editions for r in item["results"]}) if correction else []
    # No atribuir a R18 un dictamen de otra edición si esta no la acredita.
    standing = (_standing(project, publication, revised, questions, cut)
                if questions and (not revised or latest) else None)
    corrected = sorted({r["code"] for item in editions for r in item["results"]
                        if correction and r["code"] == receipt["question_id"] and r["answer"]})
    return dict(only_observation=only_observation,
                revised=revised, edition=article["edition"], cited=publication["cited"], phase=publication["phase"],
                updated=updated, later=later, price_review=not revised and publication["phase"] in ("review", "reopen"),
                selected=selected, questions=questions, corrected=corrected,
                confirmed=cited["confirmed"] if correction else 0,
                published_count=published_count if correction else 0, standing=standing,
                editions=editions, citations=citations, latest=latest, source=article["source"],
                price=publication["original"]["b"],
                change=publication["change"], correction=correction,
                clause=next((e for e in article["evidence"] if e["code"] == "E124"), None),
                objection=article["objection"], original=original["number"])
