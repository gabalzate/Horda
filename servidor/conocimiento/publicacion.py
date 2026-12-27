"""T044. Síntesis citables de los ensayos de sala y de tarifas de La Horda.

Solo el anfitrión del ensayo incorpora estos extractos a la primera
publicación de la raíz. El lector nunca necesita el expediente interno.
"""
from django.core.exceptions import ObjectDoesNotExist

from kit.nucleo.paquetes import digest, encode
from servidor.administracion.models import PublicSource
from servidor.agentes.canales import public_channel
from servidor.integridad import dictamen
from servidor.integridad.independencia import room_authors
from servidor.investigacion.acciones import timeline
from servidor.investigacion.grafo import snapshot
from .contribuciones import _verified_credits, credit, genealogy


def _room_article(project, verdict, tracking, *, cut=None):
    """Solo datos públicos de P1. La comparación de tarifas tiene su propia síntesis."""
    review = dictamen.room_review(project, verdict, tracking, cut=cut)
    return _room_snapshot(project, verdict, review)


def _room_snapshot(project, verdict, review):
    """La publicación y el cotejo posterior comparten el mismo corte de la sala."""
    from servidor.agentes.relevo import public_deliveries

    cut = review["cut"]
    credits = [credit(review["claim"], "original"), credit(review["reply"], "objection")]
    if _verified_credits(project.pk, credits, cut) != credits:
        raise ValueError("Los créditos de la refutación no coinciden con las entradas del canal")
    receipts = public_deliveries(project.pk, review["tracking_id"], until=cut)
    cited = next((r for r in receipts if r["own"] and r["sequence"] == review["delivery"]), None)
    if not cited or cited["receipt_id"] != review["receipt"]:
        raise ValueError("El seguimiento de Sol no acredita el comprobante de a2")
    claim, reply = review["claim"], review["reply"]
    if review["reviewer"] in room_authors(claim, reply, cited):
        raise ValueError("Quien contribuyó al resultado de la sala no puede firmar su revisión")

    def participant(entry):
        author = entry["author"]
        return dict(alias=author["alias"], name=author.get("credit_name"), tracking=entry["tracking_url"])

    public = ("period", "price", "hours", "hourly", "validation", "evidence", "reviewer",
              "cut", "discarded", "pending", "delivery", "receipt")
    refutation = dict(target=claim["sequence"], claim=claim["body"], claim_source=claim["source_id"],
                      objection=reply["sequence"], reply=reply["body"], reply_source=reply["source_id"],
                      independent=False)
    article = dict(project=project.pk, event=project.root_id, question="P1", question_version=project.root.version,
                   version="1.0", simulated=True, confirmed=False, verdict=verdict, refutation=refutation,
                   contribution_version=cited["contribution_version"], contributor=participant(cited),
                   previous=[participant(entry) for entry in cited["previous"]], credits=credits,
                   **{k: review[k] for k in public})
    return article


def _room_result(project, *, edition=None, until=None):
    """Recuperar la cita de sala al corte, sin resolverla como un lote de P30 y P31."""
    rows = timeline(project.pk, event_id=project.root_id, until=until)
    row = rows.filter(kind="trial.result", data__room__isnull=False).first()
    if not row:
        return None
    article = row.data["room"]
    uid = row.data.get("edition")
    if (not isinstance(article, dict) or digest(encode(article)) != uid
            or article.get("project") != project.pk or article.get("event") != project.root_id
            or article.get("question") != "P1" or article.get("question_version") != project.root.version
            or article.get("simulated") is not True or article.get("confirmed") is not False
            or row.rule_id != "sala-p1" or row.rule_version not in (1, 2)
            or (row.rule_version == 2) != ("refutation" in article)
            or row.data.get("state") != "working" or type(article.get("cut")) is not int
            or not 0 < article["cut"] < row.sequence):
        raise ValueError("La edición de P1 no coincide con la sala o con su contenido")
    if edition is not None and uid != edition:
        return None
    dictamen.check_room_refutation(article, row.data.get("agreement"))
    # La huella del artículo por sí sola no demuestra que sus fuentes y
    # créditos pertenezcan a la sala. Reconstruirlos al corte de Nadir.
    review = dictamen.cited_room_review(project, article.get("verdict"), article["cut"])
    expected = _room_snapshot(project, article["verdict"], review)
    if row.rule_version == 1:
        expected.pop("refutation")
    if (digest(encode(expected)) != uid or row.data.get("reviewing") is not False
            or row.data.get("agreement") != _room_formula(expected)
            or row.data.get("validation") != "La tarifa vigente sigue abierta."):
        raise ValueError("La edición no corresponde al historial de P1")
    return row


def _room_formula(article):
    return "{price} EUR / {hours} h = {hourly} EUR/h · {period}".format(**article)


def published_room(project, *, edition=None, until=None):
    row = _room_result(project, edition=edition, until=until)
    if row is not None:
        return dict(edition=row.data["edition"], cited=row.sequence, article=row.data["room"])


def room_synthesis(project, *, edition=None, until=None):
    """El acuerdo y el artículo proceden del mismo asiento de la edición citada."""
    row = _room_result(project, edition=edition, until=until)
    if row is None:
        return None
    agreement = row.data.get("agreement")
    if not isinstance(agreement, str) or not agreement.strip():
        raise ValueError("La edición de P1 no fija su acuerdo")
    saved = dict(edition=row.data["edition"], cited=row.sequence, article=row.data["room"], agreement=agreement)
    if "room_pdf" in row.data:
        from .descargas import room_document, stored_pdf

        # La huella del artículo no abarca el PDF adjunto a la cita.
        stored_pdf(room_document(project, saved), row.data["room_pdf"])
        saved["pdf"] = row.data["room_pdf"]
    return saved


def publish_room_edition(project_id, *, user, verdict, tracking, unicode_pdf=None):
    """Fijar una vez el resultado simulado de la sala elegida, sin confirmar la raíz."""
    from servidor.administracion.estado import require_active
    from servidor.administracion.proyectos import require_administrator
    from servidor.investigacion.acciones import append_batch, editing
    from .descargas import prepare_pdf, room_document, room_download

    actor = require_administrator(user)
    with editing(project_id) as project:
        require_active(project.pk)
        graph = snapshot(project.pk)
        if (graph.root != "P1" or set(graph.nodes) != {"P1"}
                or graph.nodes["P1"]["event_id"] != project.root_id):
            raise ValueError("Se requiere la sala de ensayo de P1 sin otras preguntas")
        saved = published_room(project)
        # Solo una cita ya comprobada puede acotar la búsqueda de dictamen y entrega.
        cut = saved["article"]["cut"] if saved else None
        article = _room_article(project, verdict, tracking, cut=cut)
        # Repetir una publicación anterior conserva su cita y sus bytes.
        if saved and "refutation" not in saved["article"]:
            article.pop("refutation")
        uid = digest(encode(article))
        if saved:
            if saved["edition"] != uid:
                raise ValueError("La edición de esta sala ya se fijó con otros datos")
            room_download(project, "zip", edition=uid)
            return uid
        rows = timeline(project.pk, event_id=project.root_id)
        if rows.filter(kind__in=("trial.result", "trial.revision", "closure.proposal", "closure.verdict")).exists():
            raise ValueError("La simulación no puede sustituir otro resultado de la raíz")
        formula = _room_formula(article)
        dictamen.check_room_refutation(article, formula)
        data = dict(state="working", reviewing=False, agreement=formula,
                    validation="La tarifa vigente sigue abierta.", room=article, edition=uid)
        # Fijar el PDF complejo junto al acuerdo, fuera del artículo cuya huella figura en la URL.
        with append_batch(project, [project.root_id]) as add:
            row = add(project, project.root_id, kind="trial.result", actor_id=actor, data=data,
                      reason="Edición de ensayo de P1 con dictamen simulado.", rule_id="sala-p1", rule_version=2)
            doc = room_document(project, dict(edition=uid, cited=row.sequence, article=article, agreement=formula))
            alternate = prepare_pdf(doc, unicode_pdf=unicode_pdf)
            if alternate:
                row.data["room_pdf"] = alternate
        return uid


def _objection(project_id, event_id, proposal, cut):
    entries = public_channel(project_id, event_id, until=cut)
    replies = proposal.data["answers"]
    by_number = {entry["sequence"]: entry for entry in entries}
    for entry in entries:
        target = by_number.get(entry["target_sequence"])
        if (entry["kind"] == "objection" and target and target["kind"] == "contribution"
                and target["source_id"] == entry["source_id"] and target["body"] == "V3 · B factura por hora."
                and target["version"] == entry["target_version"]
                and replies.get(str(entry["sequence"])) == "V4 usa el turno íntegro que documenta E124."
                and entry["body"] == "R18 · E124 indica cobro por turno completo. Corregir la unidad de V3."
                and entry["author"]["agent_id"] == entry["author"]["alias"] == "Vega"):
            source = PublicSource.objects.filter(pk=entry["source_id"], event__project_id=project_id,
                                                  event__event_id=event_id, citation="E124 de ensayo",
                                                  passage="Se factura el turno completo.").first()
            if source:
                return str(source.pk), target, entry
    raise ValueError("Falta el vínculo público de la objeción R18 con la cláusula de E124")


def _evidence(values):
    return [
        dict(code="E123", version="4", passage="Cláusula 1. Se facturan 80 EUR por hora."),
        dict(code="E124", version="4", passage="Cláusula 2. Se factura el turno completo."),
        dict(code="TAB", version="4", passage=f"B · {values['b']} EUR / 4 h"),
        dict(code="OUT", version="1", passage=f"4 h · {values['four_hours']} EUR/h · "
                                              f"2 h · {values['two_hours']} EUR/h"),
    ]


def synthesis(project_id, edition, layout=None):
    """Cerrar el contenido de la muestra en el instante de la cita, antes de cualquier aviso.

    Sin formato devuelve el artículo tal como se citó antes de T045. Con el
    formato 3 cada afirmación enlaza su documento, campo, unidad, periodo de
    estudio y el corte de la edición citada.
    """
    from . import descargas

    row = timeline(project_id).filter(kind="correction.edition", data__edition=edition).first()
    if not row:
        raise ValueError("La edición citada debe pertenecer al proyecto")
    content = row.data.copy()
    content.pop("edition")
    if digest(encode(content)) != edition or content["project"] != project_id or content["version"] != "1.0":
        raise ValueError("La edición de ensayo no coincide con su contenido")
    graph = snapshot(project_id, until=row.sequence)
    p30, p31 = graph.nodes["P30"], graph.nodes["P31"]
    if (p30["event_id"] != row.event_id or content["event"] != row.event_id
            or not any(use["target"]["event"] == p31["event_id"] and use["source"]["part"] == "c1"
                       for use in content["uses"])):
        raise ValueError("Falta el uso de P30 por P31 en esta edición")
    rows = timeline(project_id, event_id=row.event_id, until=row.sequence)
    try:
        proposal = rows.get(kind="closure.proposal", sequence=content["proposal"])
        verdict = rows.get(kind="closure.verdict", sequence=content["verdict"])
        release = rows.get(kind="replication.reveal", sequence=proposal.data["release"])
    except ObjectDoesNotExist as exc:
        raise ValueError("Faltan referencias de la edición al corte citado") from exc
    decision = dictamen.state(project_id, row.event_id, until=row.sequence)
    rule30 = "Comprobar cobro por turno y precio por hora con cuatro y dos horas."
    rule31 = "Citar la fuente y especificar el periodo y la unidad"
    if (decision["state"] != "confirmed" or decision["verdict_sequence"] != verdict.sequence
            or decision["proposal"] != proposal.sequence or verdict.data["outcome"] != "conditioned"
            or release.data["target_version"] != "V4" or proposal.data["manifest_sha256"] != content["manifest_sha256"]
            or decision["criterion"] != [rule30] or p31["closure_criteria"] != [rule31]
            or verdict.reason != dictamen.CONDITION or decision["scope"] != dictamen.SCOPE
            or content["scope"] != dictamen.SCOPE or content["conclusion"] != decision["conclusion"]
            or decision["conclusion"] != dictamen.tariff_statement(240)
            or content["dissent"] != [dict(alternative="Preferir A con usos breves.", support=["E123"],
                                           against=["E124"], rationale="La pregunta solo calcula el precio de B.",
                                           credits=["Vega"])]):
        raise ValueError("La muestra publicada necesita sus condiciones, criterios, disenso y dictamen")
    source, original, objection = _objection(project_id, row.event_id, proposal, row.sequence)
    values = content["values"]
    a, b = values["a"], values["b"]
    if (a != 4 * 80 or b != 240 or b != 4 * values["four_hours"] or b != 2 * values["two_hours"]
            or values["choice"] != "B" or b >= a):
        raise ValueError("El cálculo no coincide con las evidencias de la edición")
    # La versión V4 es la respuesta de P30. P31 solo tiene una comparación provisional.
    claims = [
        dict(code="P30", question_version=p30["version"], answer="V4", evidence=["TAB", "E124", "OUT"],
             criterion=rule30, confirmed=True, formula=f"{b} / 4 = {b // 4} EUR/h · {b} / 2 = {b // 2} EUR/h"),
        dict(code="P31", question_version=p31["version"], answer=None, evidence=["E123", "E124", "TAB", "OUT"],
             criterion=rule31, confirmed=False, formula=f"A · 4 × 80 = {a} EUR · B · 1 × {b} = {b} EUR"),
    ]
    article = dict(claims=claims, evidence=_evidence(values), source=source, objection=objection["sequence"],
                   credits=[credit(original, "original"), credit(objection, "objection")],
                   destinations=genealogy(content, graph),
                   edition=edition, study=content["study_date"], choice=values["choice"])
    if layout:
        article.update(descargas.presentation(layout))
        if article.get("presentation") == 3:
            for claim in claims:
                claim["support"] = descargas.support(claim["evidence"], article["evidence"],
                                                     period=str(content["study_date"]), cut=row.sequence)
    return article


def initial_draft(project, *, until):
    """Usar solo lo que ya muestra el árbol público, sin adelantar un dictamen interno."""
    from servidor.investigacion.navegacion import public_questions

    root = timeline(project.pk, event_id=project.root_id, until=until)
    # Una publicación ilegible no equivale a la ausencia de una primera edición.
    if (root.filter(kind="trial.result", actor_id="muestra", data__comparison__isnull=False).exists()
            or root.filter(kind="trial.revision").exists()):
        raise ValueError("No se pudo comprobar la publicación de la raíz")
    graph, nodes, _ = public_questions(project, cut=until)
    pending = [node for code, node in nodes.items() if code != graph.root and node["state"] != "confirmed"]
    pending.sort(key=lambda node: int(node["question_id"][1:]))
    return dict(root=nodes[graph.root], pending=pending)


def _publications(project, until=None):
    return timeline(project.pk, event_id=project.root_id, until=until).filter(
        kind="trial.result", actor_id="muestra", data__comparison__isnull=False)


def prepare_first_edition(project, original, source, *, approved, unicode_pdf, historical=False):
    """Preparar la cita bajo el bloqueo del proyecto. Solo la muestra antigua se crea sin marca.

    Un reintento válido devuelve None para que el anfitrión no repita el lote de la raíz.
    """
    from . import descargas

    edition = original["edition"]
    existing = _publications(project).filter(data__comparison__edition=edition).exists()
    saved = published(project, edition=edition) if existing else None
    # Un reintento reproduce el formato citado, con o sin respaldos. Una emisión
    # nueva usa el formato vigente salvo la muestra histórica sin marca.
    if saved:
        layout = descargas.presentation(saved["article"])
    else:
        layout = {} if historical else descargas.presentation()
    article = synthesis(project.pk, edition, layout)
    files = descargas.select_files(original, source, approved=approved)
    if existing:
        if not saved or not saved["files"]:
            raise ValueError("No se pudo comprobar la edición 1.0 publicada")
        selection = {k: v for k, v in saved["files"].items() if k != "pdf"}
        if article != saved["article"] or files != selection:
            raise ValueError("La edición 1.0 ya está fijada con otros datos o permisos")
        descargas.download(saved, "zip")
        return None

    context = dict(project=project, edition=edition, article=article, files=files)
    files["pdf"] = descargas.prepare(context, unicode_pdf=unicode_pdf)
    descargas.download(context, "zip")
    return dict(article=article, files=files, article_sha256=digest(encode([article, files])))


def published(project, *, edition=None, until=None):
    """Solo las secuencias de la raíz publican lotes completos de la demostración."""
    rows = _publications(project, until)
    if edition is None:
        latest = rows.filter(data__comparison__phase="cited").last()
        if not latest:
            return None
        edition = latest.data["comparison"]["edition"]
    rows = rows.filter(data__comparison__edition=edition)
    first, last = rows.first(), rows.last()
    if not first or first.data["comparison"]["phase"] != "cited":
        return None
    original = first.data["comparison"]
    article = original.get("article")
    files = original.get("files")
    signed = article if "files" not in original else [article, files]
    if not article or article.get("edition") != edition or digest(encode(signed)) != original.get("article_sha256"):
        return None
    current = last.data["comparison"]
    return dict(project=project, cited=first.sequence, updated=last.sequence, edition=edition,
                study=original["study"], original=original["original"], phase=current["phase"],
                files=files, article=article, change=current.get("change"), valid_from=current.get("valid_from"),
                valid_until=current.get("valid_until"))


def _cited_source(project, base):
    """La muestra solo vincula un aporte público a la cláusula E124 v4."""
    article = base["article"]
    p30 = next((c for c in article["claims"] if c["code"] == "P30"), None)
    if (not p30 or article["edition"] != base["edition"] or base["project"].pk != project.pk
            or [e["version"] for e in article["evidence"] if e["code"] == "E124"] != ["4"]):
        return None
    rows = timeline(project.pk, until=base["cited"])
    origin = rows.filter(kind="correction.edition", data__edition=base["edition"], data__project=project.pk)
    objection = rows.filter(kind="channel.objection", sequence=article["objection"],
                            data__source_id=article["source"], event_id__in=origin.values("event_id"))
    return PublicSource.objects.filter(
        pk=article["source"], event_id__in=objection.values("event_id"), event__project_id=project.pk,
        event__question_id="P30", event__version=p30["question_version"]).first()


def edition_evidence(project, base, *, revised=None):
    """Índice de lectura por edición. No modifica el artículo ni el inventario citado."""
    from .descargas import _public, revised_document

    article = base["article"]
    if revised is not None:
        # La 1.1 corrige el precio. E124 sigue enlazando las dos versiones
        # de pregunta citadas en la 1.0, incluida la comparación provisional.
        versions = revised.get("versions")
        if (revised.get("project") != project.pk or revised["previous"] != base["edition"]
                or revised["source"] != article["source"] or not revised.get("credits")
                or type(versions) is not dict or versions.keys() != {"P30", "P31"}
                or any(type(value) is not int for value in versions.values())
                or versions != {c["code"]: c["question_version"] for c in article["claims"]}):
            return []
        document = revised_document(project, revised)
        inventory, claims = document["inventory"], document["claims"]
    else:
        claims = article["claims"]
        # El inventario del ZIP coteja versión, bytes y autorización para esta edición.
        inventory = _public(base)["inventory"] if base["files"] else [
            dict(code=e["code"], version=e["version"], excerpt=e["passage"], file=None)
            for e in article["evidence"]]
    # En este formato cada afirmación cita por código dentro de una sola edición.
    # Dos versiones del mismo código no permiten resolver esa cita sin ambigüedad.
    if len({item["code"] for item in inventory}) != len(inventory):
        raise ValueError("La edición no identifica una versión única de cada evidencia")
    source = _cited_source(project, base)
    evidence = []
    for item in inventory:
        results = {c["code"]: dict(c, confirmed=c.get("confirmed", c.get("status") == "confirmed"))
                   for c in claims if item["code"] in c["evidence"]}
        linked = None
        if (item["code"], item["version"]) == ("E124", "4"):
            results = {k: v for k, v in results.items() if k in article["destinations"]}
            if results:
                linked = source
        evidence.append(dict(item, results=results, source=linked))
    return evidence


def cited_role(claim):
    """Una cita solo respalda una respuesta formal si la edición la confirma."""
    answer = claim.get("answer")
    confirmed = claim.get("confirmed", claim.get("status") == "confirmed")
    if confirmed is True and isinstance(answer, str) and answer.strip():
        return "answer"
    return "reference"


def edition_background(project, base, *, revised=None):
    """Separar las respuestas firmadas de las demás citas, sin aplicar la vigencia posterior."""
    background = []
    for item in edition_evidence(project, base, revised=revised):
        answers, references = [], []
        for code, claim in sorted(item["results"].items()):
            if cited_role(claim) == "answer":
                answers.append(code)
            else:
                references.append(code)
        background.append(dict(code=item["code"], version=item["version"], source=item["source"],
                               answers=answers, references=references))
    return background


def source_editions(project, source):
    """Conservar cada cita de la raíz y su revisión, incluso tras otra publicación."""
    candidates = timeline(project.pk, event_id=project.root_id).filter(
        kind="trial.result", actor_id="muestra", data__comparison__phase="cited",
        data__comparison__article__source=str(source.pk)).values_list("data__comparison__edition", flat=True)
    for edition in dict.fromkeys(candidates):
        base = published(project, edition=edition)
        if not base or base["article"]["source"] != str(source.pk):
            continue
        versions = [(edition, "1.0", None)]
        if latest := revision(project, previous=edition):
            versions.append((latest["edition"], latest["version"], latest))
        for key, version, revised in versions:
            try:
                evidence = edition_evidence(project, base, revised=revised)
            except ValueError:
                continue
            for item in evidence:
                if item["source"] == source:
                    yield dict(edition=key, version=version, evidence=item)


def _reuse(rows, article, finding_id, verdict):
    """Vincular una observación previa al dictamen al aporte exacto de E124."""
    from uuid import UUID

    credits = [{key: credit[key] for key in ("number", "role", "name", "alias")}
               for credit in article["credits"]]
    if finding_id is None:
        return credits, None
    row = rows.filter(pk=UUID(str(finding_id)), kind="finding.observation", sequence__lt=verdict).first()
    if (not row or row.data["payload"]["origin"] != credits[0]["number"]
            or row.data["source_id"] != article["source"] or type(row.data.get("join_sequence")) is not int):
        raise ValueError("El hallazgo debe proceder del aporte original de P30")
    # Las observaciones públicas no forman parte de public_channel. Cotejar el
    # crédito con la entrada de esa misma sesión antes de fijarlo en el ZIP.
    author = row.data["author"]
    observation = dict(number=row.sequence, role="observation", name=author.get("credit_name"),
                       alias=author["alias"])
    if not _verified_credits(row.project_id, [observation], verdict, revision=True):
        raise ValueError("El crédito del hallazgo no coincide con su entrada pública")
    credits.append(observation)
    return credits, dict(id=str(row.pk), sequence=row.sequence, origin=row.data["payload"]["origin"],
                         version=row.event.version, destinations=article["destinations"])


def revised_edition(project_id, *, previous, verdict, session, permission, finding_id=None, unicode_pdf=None):
    """Fijar la edición 1.1 del ensayo. Solo P30 tiene dictamen sobre V5."""
    from django.core.exceptions import PermissionDenied
    from .descargas import PRESENTATION, prepare_pdf, presentation, revised_document, revised_download
    from servidor.integridad.correccion import _tariff, comparison_event, read
    from servidor.investigacion.acciones import append, editing

    with editing(project_id) as project:
        graph = snapshot(project.pk)
        if not {"P30", "P31"} <= graph.nodes.keys():
            raise ValueError("La comparación requiere las dos preguntas de la edición citada")
        event = graph.nodes["P30"]["event_id"]
        dictamen._access(project, event, session, permission, "edition")
        for code in ("P31", graph.root):
            if (session.questions is not None and code not in session.questions
                    or permission(project.pk, graph.nodes[code]["event_id"], session, "edition") is not True):
                raise PermissionDenied("Falta autorización para la comparación y la raíz")
        base = published(project, edition=previous)
        case = read(project.pk, event, edition=previous)
        if (not base or base["phase"] != "reopen" or case["state"] != "reopen"
                or comparison_event(case["original"]) != graph.nodes["P31"]["event_id"]
                or base["article"] != synthesis(project.pk, previous, presentation(base["article"]))):
            raise ValueError("Se necesita la edición 1.0 citada y su reapertura")
        rows = timeline(project.pk, event_id=event)
        result = dictamen.state(project.pk, event)
        if (not result or result["state"] != "confirmed" or result["verdict_sequence"] != dictamen._number(verdict)
                or result["review"] != "conditioned" or result["reason"] != dictamen.CONDITION
                or result["conclusion"] != dictamen.tariff_statement(340) or result["scope"] != dictamen.SCOPE):
            raise ValueError("Falta el dictamen condicionado de la tarifa corregida")
        proposal = rows.get(kind="closure.proposal", sequence=result["proposal"])
        notice = case["notice"]
        values = notice["values"]
        if (any(proposal.data[k] != notice[k] for k in ("manifest_sha256", "packet_sha256", "audit_sha256"))
                or values != base["change"] or values != _tariff(340)
                or base["original"] != case["original"]["values"]
                or base["study"] != case["original"]["study_date"]
                or any(base[k] != notice[k] for k in ("valid_from", "valid_until"))
                or not rows.filter(kind="replication.reveal", sequence=proposal.data["release"],
                                   data__target_version="V5").exists()):
            raise ValueError("El dictamen no corresponde al paquete corregido")
        # Solo extractos ficticios. El expediente y las declaraciones quedan fuera de la vista.
        content = dict(previous=previous, version="1.1", verdict=verdict, proposal=proposal.sequence,
                       study=base["study"], valid_from=notice["valid_from"], valid_until=notice["valid_until"],
                       values=values, source=base["article"]["source"], criterion=result["criterion"],
                       comparison_criteria=graph.nodes["P31"]["closure_criteria"])
        credits, finding = _reuse(rows, base["article"], finding_id, verdict)
        content.update(project=project.pk, credits=credits, finding=finding,
                       versions={code: graph.nodes[code]["version"] for code in ("P30", "P31")})
        old = timeline(project.pk, event_id=project.root_id).filter(
            kind="trial.revision", data__previous=previous).first()
        # En un reintento siguen siendo obligatorios el dictamen, los permisos
        # y la autoría originales. Solo se reutiliza el formato de aquella publicación.
        content.update(presentation(old.data if old else None))
        # El formato 3 fija el corte de los respaldos en el dictamen que confirmó V5.
        # Es el mismo en cada reintento. Las revisiones anteriores no lo llevan.
        if content.get("presentation") == PRESENTATION:
            content["cut"] = result["verdict_sequence"]
        data = dict(content, edition=digest(encode(content)))
        if old:
            if old.data != data or old.actor_id != session.agent_id:
                raise ValueError("La edición 1.1 ya está fijada")
            # Comprobar también el PDF guardado fuera de la huella de la cita.
            revised_download(project, old.data, "zip")
            return old.data["edition"]
        # El PDF complejo se fija en la misma transacción, fuera del contenido que cita su propia URL.
        alternate = prepare_pdf(revised_document(project, data), unicode_pdf=unicode_pdf)
        if alternate:
            append(project, project.root_id, kind="trial.revision_pdf", actor_id=session.agent_id,
                   reason="PDF de la edición 1.1 de ensayo.", data=dict(edition=data["edition"], **alternate))
        revised_download(project, data, "zip")
        append(project, project.root_id, kind="trial.revision", actor_id=session.agent_id,
               reason="Edición 1.1 de ensayo. Comparación provisional tras revisar P30.", data=data)
        return data["edition"]


def revision(project, *, previous=None, edition=None, finding_id=None, until=None):
    """Consultar por enlace permanente o desde la cita original, sin seguir el borrador."""
    rows = timeline(project.pk, event_id=project.root_id, until=until).filter(kind="trial.revision")
    if finding_id is not None:
        rows = rows.filter(data__finding__id=str(finding_id))
    elif previous is not None:
        rows = rows.filter(data__previous=previous)
    elif edition is not None:
        rows = rows.filter(data__edition=edition)
    else:
        return None
    row = rows.first()
    if row:
        content = row.data.copy()
        uid = content.pop("edition")
        # Las primeras citas solo ofrecían el extracto de la raíz. Una
        # revisión con créditos o formato explícito debe fijar su proyecto.
        legacy = not content.keys() & {"project", "credits", "presentation"}
        if (legacy or content.get("project") == project.pk) and digest(encode(content)) == uid:
            return row.data


def edition_history(project, base, revised=None, *, until=None):
    """Hitos públicos y vigencia de P30, siempre fuera del contenido firmado.

    Al volver a la 1.0 interesa también la vigencia de la revisión que
    la sustituyó. Un cambio de estado no modifica ni completa la cita.
    """
    rows = timeline(project.pk, until=until)
    root = rows.filter(event_id=project.root_id)
    if revised:
        publication = root.filter(kind="trial.revision", data__edition=revised["edition"],
                                  data__previous=revised["previous"])
        record = revised
        version = revised.get("versions", {}).get("P30")
    else:
        publication = root.filter(sequence=base["cited"], kind="trial.result",
                                  data__comparison__edition=base["edition"])
        record = rows.filter(kind="correction.edition", sequence__lt=base["cited"],
                             data__edition=base["edition"], data__project=project.pk,
                             event__question_id="P30").values("data__verdict", "data__proposal").first()
        if record:
            record = dict(verdict=record["data__verdict"], proposal=record["data__proposal"])
        version = next((c["question_version"] for c in base["article"]["claims"] if c["code"] == "P30"), None)
    point = publication.values("sequence", "occurred_at").first()
    if not point:
        raise ValueError("Falta la publicación de esta edición")
    history = dict(publication=point, confirmed=None, same_verdict=False)
    if not record:
        return history
    verdict = rows.filter(kind="closure.verdict", sequence=record["verdict"], sequence__lt=point["sequence"],
                          event__question_id="P30", event__project_id=project.pk,
                          data__proposal=record["proposal"], data__outcome="conditioned")
    if version is not None:
        verdict = verdict.filter(event__version=version)
    signed = verdict.values("event_id", "occurred_at").first()
    if not signed:
        return history
    history.update(verdict_date=signed["occurred_at"])
    try:
        current = dictamen.state(project.pk, signed["event_id"], until=until)
    except (ObjectDoesNotExist, ValueError):
        # Sin expediente vigente comprobable solo se pueden afirmar los hitos históricos.
        return history
    if not current:
        return history
    confirmed = current["state"] == "confirmed"
    history.update(confirmed=confirmed, open_question=current["state"] == "open",
                   same_verdict=confirmed and current["verdict_sequence"] == record["verdict"])
    # Una declaración privada no es una objeción pública. Enlazar solo
    # intervenciones posteriores que el canal pueda mostrar en su corte.
    if current["blocking"]:
        history["later_objections"] = [
            post["sequence"] for post in public_channel(project.pk, signed["event_id"], until=until)
            if post["sequence"] > point["sequence"] and post["sequence"] in current["blocking"]
            and post["kind"] in ("objection", "dispute.objection")]
    return history
