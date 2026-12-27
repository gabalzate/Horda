"""Vocabulario de lectura del ensayo de La Horda. PLAN §§5.1, 9.9.2 y 24.

La versión es la de estas definiciones locales y sus relaciones. Los usos
proceden de registros públicos tipados, nunca de coincidencias de palabras.
"""
from collections import Counter
from dataclasses import dataclass
from itertools import groupby
from operator import itemgetter

from django.core.paginator import Paginator
from django.db.models import F, OuterRef, Subquery
from django.db.models.fields.json import KT
from django.utils.translation import gettext_noop as _

from servidor.administracion.fuentes import NOTICE, STATES
from servidor.administracion.models import Project, PublicSource, SourceReview
from servidor.investigacion.models import ResearchEvent
from servidor.telemetria.models import QuestionEvent


@dataclass(frozen=True)
class Concept:
    name: str
    definition: str
    section: str
    relations: tuple[tuple[str, str], ...]
    version: int = 1


CONCEPTS = {
    "raiz": Concept(
        _("Pregunta raíz"),
        _("Pregunta que da origen a una investigación y fija el objetivo común de sus ramas."),
        "12.1", ((_("Puede descomponerse en"), "atomica"), (_("Puede recibir"), "aporte"))),
    "atomica": Concept(
        _("Pregunta atómica"),
        _("Una persona o agente puede coordinar la tarea y otro comprobar el resultado. Dividirla aportaría poco."),
        "2", ((_("Contribuye a responder"), "raiz"), (_("Puede recibir"), "aporte"))),
    "aporte": Concept(
        _("Aporte con fuente"),
        _("Intervención en el debate que enlaza un mensaje con una fuente documental para una versión de la pregunta."),
        "12.4", ((_("Puede dar lugar a"), "observacion"), (_("Puede ayudar a responder"), "atomica"))),
    "observacion": Concept(
        _("Observación"),
        _("Registro de la diferencia entre lo que se esperaba y lo que se encontró, junto con su origen."),
        "24.1", ((_("Se documenta con"), "aporte"), (_("Puede motivar una"), "prediccion"))),
    "prediccion": Concept(
        _("Predicción"),
        _("Resultado que se espera si una hipótesis es correcta. Indica cómo comprobarlo y qué lo cuestionaría."),
        "24.4", ((_("Parte de una"), "observacion"), (_("Se contrasta con una"), "prueba"))),
    "prueba": Concept(
        _("Prueba"),
        _("Comprobación de una predicción en un periodo concreto. Registra el resultado y las exclusiones."),
        "24.4", ((_("Contrasta una"), "prediccion"), (_("Pertenece a la ficha de una"), "observacion"))),
}


def _sources(records):
    """Solo referencias del canal. La revisión editorial es actual, independiente del corte científico."""
    latest = SourceReview.objects.filter(source_id=OuterRef("pk")).exclude(status=NOTICE).order_by("-revision")
    sources = PublicSource.objects.filter(
        event_id__in=records.filter(kind="channel.contribution").values("event_id"),
    ).annotate(status=Subquery(latest.values("status")[:1]), revision=Subquery(latest.values("revision")[:1]))
    visible = {None, STATES["examining"], STATES["more_information"], STATES["referred"]}
    return {(row["event_id"], str(row["pk"])): row
            for row in sources.values("pk", "event_id", "citation", "status", "revision")
            if row["status"] in visible and row["citation"].strip()}


def _trace(event, rows, sources, archived):
    """Recorrer una sola versión en orden. Cada eslabón exige su origen anterior en esa versión."""
    opened = False
    members, hypotheses = set(), set()
    contributions, observations, predictions = {}, {}, {}
    for row in rows:
        kind, number = row["kind"], row["sequence"]
        if kind in ("tree.merge", "tree.revision"):
            archived.add(event)
            break
        if kind == "channel.join":
            members.add(number)
        elif kind == "round.reveal":
            opened = True
        elif not opened:
            continue
        elif kind == "tree.decision" and row["decision"] == "atomic":
            yield "atomica", dict(sequence=number)
        elif type(row["member"]) is not int or row["member"] not in members:
            continue
        elif kind == "channel.contribution":
            source = sources.get((event, row["source_id"]))
            if source:
                contributions[number] = source
                yield "aporte", dict(sequence=number, source=source)
        elif kind == "dispute.hypothesis":
            hypotheses.add(number)
        elif kind == "finding.observation":
            origin = row["origin"]
            source = contributions.get(origin) if type(origin) is int else None
            if source and str(source["pk"]) == row["source_id"] and source["citation"] == row["citation"]:
                observations[str(row["pk"])] = source
                yield "observacion", dict(sequence=number, source=source, finding=row["pk"], anchor="observacion")
        elif kind == "finding.prediction":
            finding, hypothesis = row["finding_id"], row["hypothesis"]
            if finding in observations and type(hypothesis) is int and hypothesis in hypotheses:
                predictions[number] = finding
                yield "prediccion", dict(sequence=number, source=observations[finding], finding=finding,
                                         anchor=f"prediccion-{number}")
        elif kind == "finding.test":
            plan = row["plan"]
            finding = predictions.get(plan) if type(plan) is int else None
            if finding and finding == row["finding_id"]:
                yield "prueba", dict(sequence=number, source=observations[finding], finding=finding,
                                     anchor=f"prueba-{number}")


def _index(projects, code):
    """Contar cada versión una vez. Solo la selección necesita el detalle de sus registros."""
    totals = Counter(raiz=len(projects))
    uses = {root: [] for root in projects.values()} if code == "raiz" else {}
    records = ResearchEvent.objects.filter(project_id__in=projects, event__project_id=F("project_id"))
    sources = _sources(records)
    # Lista cerrada de campos. Se excluyen textos de conversación, sesiones,
    # propuestas independientes, expedientes de ayuda y notas editoriales.
    rows = records.filter(kind__in=(
        "tree.decision", "round.reveal", "channel.join", "channel.contribution", "dispute.hypothesis",
        "finding.observation", "finding.prediction", "finding.test", "tree.merge", "tree.revision",
    )).order_by("project_id", "event_id", "sequence").values(
        "pk", "kind", "event_id", "sequence",
        decision=KT("data__decision"), member=F("data__join_sequence"),
        source_id=KT("data__source_id"), citation=KT("data__citation"), finding_id=KT("data__finding_id"),
        origin=F("data__payload__origin"), hypothesis=F("data__payload__hypothesis"), plan=F("data__payload__plan"),
    )
    archived = set()
    for event, group in groupby(rows.iterator(), itemgetter("event_id")):
        seen = set()
        for key, record in _trace(event, group, sources, archived):
            seen.add(key)
            if key == code:
                uses.setdefault(event, []).append(record)
        totals.update(seen)
    return totals, uses, archived


def _origins(evidence):
    """Varias predicciones pueden partir de una sola fuente."""
    groups = {}
    for record in evidence:
        source = record.get("source")
        key = source["pk"] if source else None
        group = groups.setdefault(key, dict(source=source, records=[]))
        group["records"].append(record)
    return groups.values()


def catalog(code, page_number):
    """Una entrada por versión de pregunta. Dos proyectos pueden tener la misma P1."""
    projects = dict(Project.objects.filter(
        settings_snapshot__visibility="pública", root__project_id=F("pk"),
    ).order_by("-activated_at", "pk").values_list("pk", "root_id"))
    totals, uses, archived = _index(projects, code)
    page = Paginator(list(uses), 10).page(page_number)
    versions = QuestionEvent.objects.only("project_id", "question_id", "version", "text").in_bulk(page.object_list)
    prefixes = Counter(pid[:8] for pid in projects)
    questions = []
    for event in page:
        question = versions[event]
        pid = question.project_id
        evidence = uses[event]
        questions.append(dict(question=question, reference=pid[:8] if prefixes[pid[:8]] == 1 else pid,
                              archived=event in archived, origins=_origins(evidence),
                              cut=evidence[-1]["sequence"] if evidence else None))
    concept = CONCEPTS[code]
    return dict(concept=concept, code=code, questions=questions, page=page,
                index=[(key, term.name, totals[key]) for key, term in CONCEPTS.items()] if projects else [],
                relations=[(label, key, CONCEPTS[key].name) for label, key in concept.relations])
