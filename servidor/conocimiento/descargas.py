"""T045. Descargar las ediciones y solo los CSV autorizados del ensayo."""
from base64 import b64decode, b64encode
from io import BytesIO
import re
from zipfile import ZipFile, ZipInfo

from kit.nucleo.paquetes import digest, encode
from servidor.integridad.recepcion import checked_inputs
from .informe import NeedsRenderer, pdf


TYPES = {"md": "text/markdown; charset=utf-8", "tex": "application/x-tex; charset=utf-8",
         "json": "application/json", "pdf": "application/pdf", "zip": "application/zip"}
# 2 · rótulo «Resultado provisional». 3 · además, cada afirmación enlaza su
# respaldo. Las ediciones ya publicadas conservan su formato y sus bytes.
PRESENTATION = 3
LAYOUTS = (2, PRESENTATION)
PROVISIONAL = "Resultado provisional"
# Campo y unidad públicos de cada documento citado por las afirmaciones de tarifas.
FIELDS = {
    "E123": ("cláusula 1 · precio por hora", "EUR/h"),
    "E124": ("cláusula 2 · unidad de cobro", "turno completo"),
    "E125": ("vigencia e importe del turno", "EUR por turno"),
    "TAB": ("importe y horas", "EUR · h"),
    "OUT": ("EUR_por_hora", "EUR/h"),
}
# Los documentos de oferta solo tienen extractos publicados. Ninguna ruta
# del equipo colaborador ni nombre de archivo del paquete se usa para el ZIP.
_FILES = {
    "TAB": ("4", "datos/tarifas.csv", b"oferta,importe,horas,unidad\nA,80,1,EUR\nB,240,4,EUR\n"),
    "OUT": ("1", "datos/resultado.csv", b"horas,EUR_por_hora\r4,60\r2,120\r"),
}


def presentation(record=None):
    """Fijar el formato al publicar. Una edición anterior conserva incluso la ausencia de marca."""
    if record is None:
        return {"presentation": PRESENTATION}
    if "presentation" not in record:
        return {}
    version = record["presentation"]
    if type(version) is not int or version not in LAYOUTS:
        raise ValueError("Versión de presentación desconocida")
    return {"presentation": version}


def support(evidence, inventory, *, period, cut):
    """Resolver por código en el inventario propio de cada edición de tarifas."""
    versions = {item["code"]: item.get("version") for item in inventory}
    if (not evidence or len(versions) != len(inventory) or len(set(evidence)) != len(evidence)
            or any(type(v) is not str or not v.strip() or not v.isprintable() for v in versions.values())
            or type(cut) is not int or cut <= 0 or type(period) is not str
            or not period.strip() or not period.isprintable()):
        raise ValueError("Respaldo de la afirmación incompleto o ambiguo")
    links = []
    for code in evidence:
        if code not in FIELDS or code not in versions:
            raise ValueError("Respaldo sin documento, campo o unidad")
        field, unit = FIELDS[code]
        links.append(dict(code=code, version=versions[code], field=field, unit=unit, period=period, cut=cut))
    return links


def _supported(doc):
    """Comprobar también los valores, el orden y el tipo exacto de cada referencia."""
    claims = doc["claims"]
    if presentation(doc).get("presentation") != 3:
        if any("support" in item for item in claims):
            raise ValueError("El respaldo no corresponde al formato de la edición")
        return False
    if (not all(type(doc.get(k)) is str and doc[k].strip() for k in ("limit", "dissent"))
            or not any(item["role"] == "objection" for item in doc["credits"])):
        raise ValueError("La edición debe conservar sus límites y objeciones")
    if [item["code"] for item in claims] != ["P30", "P31"]:
        raise ValueError("Faltan afirmaciones con respaldo")
    for item in claims:
        expected = support(item["evidence"], doc["inventory"], period=doc.get("period"), cut=doc.get("cut"))
        links = item.get("support")
        if links != expected or any(type(link["cut"]) is not int for link in links):
            raise ValueError("El respaldo no corresponde a la cita")
    return True


def approval(edition, code, version, data):
    """La autorización del anfitrión distingue redistribución y mera recepción."""
    return digest(encode(dict(operation="redistribute", edition=edition, code=code,
                              version=version, sha256=digest(data))))


def select_files(original, source, *, approved=frozenset()):
    if type(approved) is not frozenset:
        raise ValueError("Lista de permisos no válida")
    receipt, files = checked_inputs(**source)
    if (original["manifest_sha256"] != receipt.manifest_sha256
            or original["original"] != source["expected_target"]):
        raise ValueError("Los datos corresponden a otra edición")
    edition = original["edition"]
    accepted = {}
    versions = {row.artifact_id: row.version for row in receipt.rows}
    for code, (version, _, sample) in _FILES.items():
        if files.get(code) != sample:
            raise ValueError("El archivo no corresponde al caso de tarifas")
        if versions.get(code) != version:
            raise ValueError("La versión recibida no corresponde al caso de tarifas")
        if approval(edition, code, version, sample) in approved:
            accepted[code] = approval(edition, code, version, sample)
    return dict(edition=edition, accepted=accepted)


_ROLES = {"objection": "Corrección de la unidad de cobro", "original": "Aporte inicial V3, corregido por V4",
          "observation": "Observación inicial"}


def _credit_label(item, *, alias_only=False):
    if (not isinstance(item, dict) or not isinstance(item.get("alias"), str)
            or not item["alias"].strip()):
        raise ValueError("Crédito sin alias válido")
    name = None if alias_only else item.get("name")
    if (not alias_only and "name" not in item) or (name is not None and not isinstance(name, str)):
        raise ValueError("Crédito sin nombre válido")
    label = " · ".join(x for x in (name, item["alias"]) if x)
    if len(label) > 2048 or "\x00" in label:
        raise ValueError("Crédito fuera del alcance de la muestra")
    return label


def _credits(items):
    credits = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("role"), str) or item["role"] not in _ROLES:
            raise ValueError("Función desconocida en los créditos")
        credits.append(dict(label=_credit_label(item), role=item["role"]))
    return credits


def revised_document(project, revision):
    """1.1 solo autoriza extractos. Ningún permiso de la edición anterior se transfiere."""
    price = revision["values"]
    edition = revision["edition"]
    content = {k: v for k, v in revision.items() if k != "edition"}
    if (revision["version"] != "1.1" or revision.get("project") != project.pk
            or digest(encode(content)) != edition):
        raise ValueError("Edición revisada incoherente")
    versions = revision["versions"]
    claims = [
        dict(code="P30", question_version=versions["P30"], answer="V5", status="confirmed",
             criterion=revision["criterion"][0], evidence=["E124", "E125", "TAB", "OUT"],
             formula=f"{price['b']} / 4 = {price['four_hours']} EUR/h · {price['b']} / 2 = {price['two_hours']} EUR/h"),
        dict(code="P31", question_version=versions["P31"], answer=None, status="[P]",
             criterion=" ".join(revision["comparison_criteria"]), evidence=["E123", "E124", "E125", "TAB"],
             formula=f"A · 4 × 80 = {price['a']} EUR · B · 1 × {price['b']} = {price['b']} EUR"),
    ]
    excerpts = [("E123", "4", "A · 80 EUR/h"), ("E124", "4", "Turno completo"),
                ("E125", "1", f"{revision['valid_from']} – {revision['valid_until']} · {price['b']} EUR"),
                ("TAB", "5", f"B · {price['b']} EUR / 4 h"),
                ("OUT", "2", f"4 h · {price['four_hours']} EUR/h · 2 h · {price['two_hours']} EUR/h")]
    inventory = [dict(code=k, version=v, excerpt=t, file=None) for k, v, t in excerpts]
    layout = presentation(revision)
    if layout.get("presentation") == 3:
        # El corte es el dictamen que confirmó V5. El periodo es la vigencia del aviso.
        cut = revision.get("cut")
        from servidor.investigacion.acciones import timeline

        if (type(cut) is not int or type(revision["verdict"]) is not int or cut != revision["verdict"]
                or not timeline(project.pk).filter(kind="closure.verdict", sequence=cut,
                                                    data__proposal=revision["proposal"]).exists()):
            raise ValueError("El corte no corresponde al dictamen citado")
        period = f"{revision['valid_from']} – {revision['valid_until']}"
        layout.update(cut=cut, period=period)
        for claim in claims:
            claim["support"] = support(claim["evidence"], inventory, period=period, cut=cut)
    elif "cut" in revision:
        raise ValueError("Edición revisada incoherente")
    doc = dict(project=project.pk, edition=edition, version="1.1", study=revision["study"],
               url=f"/p/{project.pk}/ediciones/{edition}/", trial=True, language="es",
               previous=revision["previous"], finding=revision["finding"], verdict=revision["verdict"],
               claims=claims, credits=_credits(revision["credits"]), choice=price["choice"],
               inventory=inventory,
               method="Coste por turno dividido entre horas utilizadas.",
               limit="Solo extractos públicos.", scope="Una reserva de cuatro horas.",
               review=f"R18 corrigió V3 en V4. V5 revisa el importe. Dictamen condicionado #{revision['verdict']}.",
               dissent="P31 sigue pendiente de revisión independiente.", **layout)
    # El índice de evidencias también consume este documento sin descargarlo.
    _supported(doc)
    return doc


def _public(context):
    article, files = context["article"], context["files"]
    key = context["project"].pk
    edition = context["edition"]
    if (not article or not files or files["edition"] != edition or article["edition"] != edition
            or not re.fullmatch("[a-f0-9]{64}", edition) or not re.fullmatch("[a-f0-9]{32}", key)
            or type(files["accepted"]) is not dict or not files["accepted"].keys() <= _FILES.keys()):
        raise ValueError("La entrega no corresponde a la edición")
    inventory = []
    for item in article["evidence"]:
        code = item["code"]
        entry = dict(code=code, version=item["version"], excerpt=item["passage"], file=None)
        if code in files["accepted"]:
            version, path, data = _FILES[code]
            if (version != item["version"] or
                    approval(edition, code, version, data) != files["accepted"][code]):
                raise ValueError("La autorización no corresponde a la versión")
            entry.update(file=path, sha256=digest(data))
        inventory.append(entry)
    credits = _credits(article["credits"])
    if type(article.get("claims")) is not list or not article["claims"]:
        raise ValueError("Estado de afirmación no válido")
    claims = []
    for c in article["claims"]:
        if type(c) is not dict or type(c.get("confirmed")) is not bool or "answer" not in c:
            raise ValueError("Estado de afirmación no válido")
        claim = dict(code=c["code"], question_version=c["question_version"], answer=c["answer"],
                     status="confirmed" if c["confirmed"] else "[P]", formula=c["formula"],
                     criterion=c["criterion"], evidence=c["evidence"])
        # Solo el formato 3 fija respaldos. _sections rechaza su presencia en otro formato.
        if "support" in c:
            claim["support"] = c["support"]
        claims.append(claim)
    layout = presentation(article)
    if layout.get("presentation") == 3:
        from servidor.investigacion.acciones import timeline

        citation = timeline(key).filter(kind="correction.edition", data__edition=edition).first()
        if not citation or article["study"] != citation.data["study_date"]:
            raise ValueError("Falta la cita del estudio")
        layout.update(cut=citation.sequence, period=citation.data["study_date"])
    return dict(project=key, edition=edition, version="1.0", study=article["study"],
                url=f"/p/{key}/ediciones/{edition}/", trial=True, language="es",
                claims=claims, credits=credits, inventory=inventory, choice=article["choice"],
                method="Dividir el coste del turno completo de B entre las horas utilizadas.",
                limit="Los CSV permiten repetir el cálculo. No acreditan la validez de las ofertas originales.",
                scope="Una reserva de cuatro horas en un solo día, sin descuentos.",
                review="R18 corrigió la unidad de V3. V4 se confirmó para un turno en el ensayo.",
                dissent="Vega prefiere A para usos breves. P31 sigue pendiente de revisión independiente.",
                **layout)


def room_document(project, saved):
    """Proyectar solo el acuerdo, los extractos y los créditos públicos de P1."""
    from servidor.integridad.dictamen import ROOM_VERDICT, check_room_refutation

    article, edition = saved["article"], saved["edition"]
    agreement = saved.get("agreement")
    if (not isinstance(article, dict) or digest(encode(article)) != edition or article.get("project") != project.pk
            or article.get("event") != project.root_id or article.get("question") != "P1"
            or article.get("version") != "1.0" or article.get("simulated") is not True
            or type(article.get("cut")) is not int or type(saved.get("cited")) is not int
            or type(article.get("evidence")) is not list or type(article.get("credits")) is not list
            or article.get("confirmed") is not False or type(article.get("validation")) is not int
            or not 0 < article["validation"] < article["cut"] < saved["cited"]
            or not isinstance(agreement, str) or not agreement.strip()):
        raise ValueError("La síntesis no corresponde a la edición de sala")
    check_room_refutation(article, agreement)
    # Las referencias son las de las fuentes citadas al corte. La sala no
    # concede permisos sobre archivos ni usa el inventario de otra investigación.
    inventory = []
    for index, item in enumerate(article["evidence"], 1):
        if not isinstance(item, dict) or any(
                not isinstance(item.get(k), str) or not item[k].strip() for k in ("source", "citation", "passage")):
            raise ValueError("Falta la fuente pública o su extracto")
        inventory.append(dict(code=f"E{index}", source=item["source"], citation=item["citation"],
                              excerpt=item["passage"], file=None))
    if not inventory or len({i["source"] for i in inventory}) != len(inventory):
        raise ValueError("Las evidencias de la edición deben ser distintas")
    roles = {"original": "Aporte original de la sala", "objection": "Refutación en la sala"}
    credits = _credits(article["credits"])
    if [item["role"] for item in credits] != ["original", "objection"]:
        raise ValueError("Faltan los créditos de la refutación")
    for item in credits:
        item["function"] = roles[item["role"]]
    claim = dict(code="P1", question_version=article["question_version"], answer=None, status="[P]",
                 criterion=f"Validación de la evidencia en el movimiento #{article['validation']}.",
                 evidence=[i["code"] for i in inventory], formula=" ".join(agreement.split()))
    # Las primeras salas se publicaron sin marca con el formato 2. Mantener
    # ese formato para sus citas y validar toda marca explícita del artículo.
    layout = presentation(article) or {"presentation": 2}
    # La sala no fija campo ni unidad por fuente. Sin esos datos no admite el formato 3.
    if layout["presentation"] != 2:
        raise ValueError("Formato de presentación no admitido en la sala")
    contributor = _credit_label(article.get("contributor"), alias_only="refutation" not in article)
    doc = dict(project=project.pk, edition=edition, version=article["version"], question="P1",
               study="ensayo de sala", url=f"/p/{project.pk}/ediciones/{edition}/",
               trial=True, language="es", heading="Síntesis de la sala",
               outcome="P1 sigue abierta tras el dictamen simulado.",
               claims=[claim], credits=credits, inventory=inventory, verdict=article["verdict"],
               method="Acuerdo de la sala al publicar la edición.",
               limit="Solo extractos públicos.", scope="El resultado se limita al periodo estudiado.",
               review=(f"Dictamen simulado de {article['reviewer']} al corte #{article['cut']}. "
                       f"Entrega #{article['delivery']} de {contributor} ({article['contribution_version']})."),
               dissent=f"Se descarta {article['discarded']}. Sigue pendiente la revisión de {article['pending']}.",
               **layout)
    if "refutation" in article:
        ref = article["refutation"]
        doc["independent"] = False
        doc["review"] += " Sin dictamen independiente."
        doc["method"] = f"Aporte #{ref['target']} · E1 · {ref['claim']}"
        doc["dissent"] = f"Refutación #{ref['objection']} · E2 · {ref['reply']} {ROOM_VERDICT}"
        for person in article["previous"]:
            doc["review"] += f" Avance de {_credit_label(person)} antes del relevo."
    return doc


def room_download(project, fmt, *, edition=None, until=None):
    """Servir la síntesis de P1 en cualquier formato. None si la sala no tiene edición."""
    from .publicacion import room_synthesis

    saved = room_synthesis(project, edition=edition, until=until)
    if saved is None:
        return None
    return _download(room_document(project, saved), fmt, saved.get("pdf"))


def _title(doc):
    return "La Horda · Edición " + doc["version"]


def _claim_states(doc, expanded):
    """Estado de cada afirmación tal como figura en sus títulos. Sin códigos fijos."""
    parts = []
    for item in doc["claims"]:
        if item["answer"]:
            parts.append(f"{item['code']} {item['answer']}")
        else:
            parts.append(f"{item['code']} ({PROVISIONAL})" if expanded else f"[P] {item['code']}")
    if not parts:
        raise ValueError("El hallazgo necesita una afirmación")
    if len(parts) == 1:
        return parts[0]
    return ", ".join(parts[:-1]) + " y " + parts[-1]


def _states(doc):
    """El código público y la respuesta deben expresar el mismo estado."""
    claims = doc.get("claims")
    if type(claims) is not list or not claims:
        raise ValueError("Estado de afirmación no válido")
    for item in claims:
        if type(item) is not dict or "answer" not in item:
            raise ValueError("Estado de afirmación incompleto")
        status, answer = item.get("status"), item["answer"]
        if status == "[P]" and answer is None:
            continue
        if status == "confirmed" and type(answer) is str and answer.strip():
            continue
        raise ValueError("Estado de afirmación incoherente con su respuesta")


def _sections(doc):
    # La marca procede del estado. Una cita o un crédito puede contener el literal [P].
    _states(doc)
    expanded = bool(presentation(doc))
    linked = _supported(doc)
    documents = {i["code"]: i["file"] or "solo extracto" for i in doc["inventory"]} if linked else {}
    if "choice" in doc:
        summary = f"{PROVISIONAL} · La comparación" if expanded else "[P] La comparación provisional"
        lead = f"{summary} favorece a {doc['choice']} para este caso."
    else:
        lead = (f"{PROVISIONAL} · " if expanded else "[P] ") + doc["outcome"]
    yield doc.get("heading", "Comparación de tarifas"), [
        f"Datos ficticios del {doc['study']}. {doc['scope']}",
        lead,
    ]
    for item in doc["claims"]:
        question = item["code"]
        title = f"{question} · Pregunta v{item['question_version']}"
        if item["answer"]:
            title += " · Respuesta " + item["answer"]
        elif not expanded:
            title += " · Comparación provisional"
        if item["status"] == "[P]":
            title = (f"{PROVISIONAL} · " if expanded else "[P] ") + title
        paragraphs = [item["formula"], item["criterion"], "Evidencias · " + ", ".join(item["evidence"])]
        paragraphs.extend(
            f"Respaldo · {link['code']} versión {link['version']} · {documents[link['code']]} · campo {link['field']}"
            f" · unidad {link['unit']} · periodo {link['period']} · corte #{link['cut']}"
            for link in item.get("support", ()))
        yield title, paragraphs
    review = [doc["method"], doc["review"], doc["dissent"]]
    if finding := doc.get("finding"):
        review.append(f"Aporte #{finding['origin']} · Hallazgo #{finding['sequence']} · "
                      + _claim_states(doc, expanded))
    yield "Método y revisión", review
    yield "Evidencias y resultados", [
        (f"{i['code']} · {i['citation']}" if "source" in i else f"{i['code']} v{i['version']}")
        + f" · {i['excerpt']} · " + (i["file"] or "solo extracto")
        for i in doc["inventory"]
    ] + [doc["limit"], "Los originales sin permiso de distribución quedan fuera del paquete."]
    yield "Créditos de la edición", [
        " ".join(c["label"].split()) + " · " + (c.get("function") or _ROLES[c["role"]]) for c in doc["credits"]
    ]


def _markdown(text):
    return "".join({"<": "&lt;", ">": "&gt;", "&": "&amp;"}.get(
        char, "\\" + char if char in "\\\x60*_{}[]()#+!~|-.=$" else char) for char in text)


def _paragraph(text, *, legacy):
    # Solo las ediciones anteriores usaban un prefijo [P] sin escapar.
    line = " ".join(text.split())
    marker = "[P] " if legacy and line.startswith("[P] ") else ""
    line = line[len(marker):]
    if re.search(r"^[#=+>-]|^\d+[.)]|[<>&\\`*_{}\[\]~|$]", line):
        return marker + _markdown(line)
    return marker + line


def _latex(text):
    other = {"\\": r"\textbackslash{}", "^": r"\textasciicircum{}", "~": r"\textasciitilde{}",
             "<": r"\textless{}", ">": r"\textgreater{}", "×": r"\ensuremath{\times}"}
    return "".join(other.get(c, "\\" + c if c in "$&#_%{}" else c) for c in text)


def render(doc, fmt):
    title = _title(doc)
    sections = list(_sections(doc))
    if fmt == "pdf":
        return pdf(doc, title, sections)
    if fmt == "json":
        return encode(doc) + b"\n"
    if fmt == "md":
        lines = ["# " + title, doc["url"]]
        for heading, paragraphs in sections:
            lines.append("## " + heading)
            lines.extend(_markdown(p) if heading == "Créditos de la edición"
                         else _paragraph(p, legacy="presentation" not in doc) for p in paragraphs)
        return ("\n\n".join(lines) + "\n").encode()
    if fmt == "tex":
        lines = [r"\documentclass[11pt,a4paper]{article}", r"\usepackage[T1]{fontenc}",
                 r"\usepackage[utf8]{inputenc}", r"\usepackage{url}", r"\begin{document}",
                 r"\section*{" + title + "}", r"\url{" + doc["url"] + "}"]
        for heading, paragraphs in sections:
            lines.append(r"\subsection*{" + _latex(heading) + "}")
            lines.extend(_latex(p) + r"\par" for p in paragraphs)
        return ("\n".join([*lines, r"\end{document}", ""])).encode()
    raise ValueError("Formato desconocido")


def prepare(context, *, unicode_pdf):
    """El anfitrión genera el PDF complejo antes de publicar. La web solo sirve bytes."""
    return prepare_pdf(_public(context), unicode_pdf=unicode_pdf)


def prepare_pdf(doc, *, unicode_pdf):
    # Validar antes de elegir el generador. Ambos reciben el mismo texto.
    sections = list(_sections(doc))
    try:
        pdf(doc, _title(doc), sections)
    except NeedsRenderer:
        if not callable(unicode_pdf):
            raise ValueError("El crédito necesita un generador de PDF compatible") from None
        binary = unicode_pdf(doc, sections)
        if (type(binary) is not bytes or not binary.startswith(b"%PDF-")
                or not binary.rstrip().endswith(b"%%EOF")):
            raise ValueError("El PDF de la edición está incompleto")
        return dict(content=digest(encode(doc)), sha256=digest(binary), data=b64encode(binary).decode("ascii"))
    return None


def download(context, fmt):
    return _download(_public(context), fmt, context["files"].get("pdf"))


def revised_download(project, revision, fmt):
    from servidor.investigacion.acciones import timeline

    doc = revised_document(project, revision)
    alternate = None
    if fmt in ("pdf", "zip"):
        stored = timeline(project.pk, event_id=project.root_id).filter(
            kind="trial.revision_pdf", data__edition=doc["edition"]).values_list("data", flat=True)
        # Los metadatos de un reintento pueden variar. El documento, los bytes
        # y su huella deben coincidir en todas las copias de esta edición.
        for item in stored.iterator(chunk_size=2):
            if alternate is None:
                alternate = item
            elif any(item.get(k) != alternate.get(k) for k in ("content", "sha256", "data")):
                raise ValueError("El PDF almacenado no es único para la edición")
    return _download(doc, fmt, alternate)


def _packaged(doc):
    """Cotejar cada archivo de ensayo antes de servir cualquier formato de la edición."""
    files = {}
    for item in doc["inventory"]:
        path = item["file"]
        if path is None:
            if "sha256" in item:
                raise ValueError("Un extracto no lleva huella de archivo")
            continue
        code = item["code"]
        if doc["version"] != "1.0" or code not in _FILES:
            raise ValueError("El archivo no corresponde a la edición")
        version, expected, data = _FILES[code]
        if (path != expected or item["version"] != version or item.get("sha256") != digest(data)
                or path in files):
            raise ValueError("El archivo no corresponde al inventario")
        files[path] = data
    return files


def stored_pdf(doc, alternate):
    """Cotejar la representación guardada sin volver a generar el PDF."""
    if (type(alternate) is not dict or alternate.get("edition", doc["edition"]) != doc["edition"]
            or alternate.get("content") != digest(encode(doc))
            or type(alternate.get("data")) is not str):
        raise ValueError("El PDF no corresponde a la edición")
    binary = b64decode(alternate["data"], validate=True)
    if (digest(binary) != alternate.get("sha256") or not binary.startswith(b"%PDF-")
            or not binary.rstrip().endswith(b"%%EOF")):
        raise ValueError("El PDF almacenado ha cambiado")
    return binary


def _download(doc, fmt, alternate):
    _states(doc)
    _supported(doc)
    packaged = _packaged(doc)

    def content(ext):
        if ext == "pdf" and alternate is not None:
            return stored_pdf(doc, alternate)
        return render(doc, ext)
    if fmt != "zip":
        return content(fmt)
    entries = {"sintesis." + ext: content(ext) for ext in ("pdf", "json", "md", "tex")}
    entries.update(packaged)
    listing = dict(
        edition=doc["edition"], version=doc["version"], inventory=doc["inventory"],
        sha256={path: digest(data) for path, data in entries.items()},
    )
    # El formato 3 indexa además cada afirmación con su respaldo. Las demás ediciones no cambian.
    if any("support" in item for item in doc["claims"]):
        listing["claims"] = [dict(code=c["code"], status=c["status"], support=c["support"]) for c in doc["claims"]]
    entries["inventario.json"] = encode(listing) + b"\n"
    buf = BytesIO()
    with ZipFile(buf, "w") as archive:
        for path, data in entries.items():
            info = ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    return buf.getvalue()
