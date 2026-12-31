"""Directorio público de investigaciones. Los temas no crean una nueva pregunta raíz."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import groupby

from django.db.models import Count, F, Max, Q
from django.urls import reverse
from django.utils.text import Truncator
from django.utils.translation import get_language, pgettext

from servidor.investigacion.ayuda import public_calls
from servidor.investigacion.grafo import STRUCTURE_EVENTS, snapshot_at_cut
from servidor.investigacion.models import ResearchEvent
from servidor.investigacion.navegacion import PROGRESS_EVENTS, VIEWS, coverage
from servidor.investigacion.rondas import round_publications
from servidor.telemetria.models import QuestionEvent
from .models import ResearchTopic


def _brief(project):
    scope = getattr(project, "public_scope", project.context)
    text = pgettext("proyecto de ensayo", scope) if scope else ""
    return Truncator(" ".join(text.split())).chars(140)


@dataclass(frozen=True)
class CallLink:
    url: str
    code: str
    question: str
    title: str
    root: QuestionEvent
    brief: str


def _link(project, call):
    code = call.data["request_id"]
    question = call.event.question_id
    url = reverse("project", args=[project.pk])
    title = call.data.get("title") or call.data["need"]
    return CallLink(f"{url}?pregunta={question}#solicitud-{code}", code, question, title,
                    project.root, _brief(project))


@dataclass(frozen=True)
class Indicators:
    solved: int
    total: int
    calls: tuple[CallLink, ...]
    result_or_finish: bool

    @property
    def requests(self):
        return len(self.calls)

    @property
    def percent(self):
        return round(100 * self.solved / self.total, 1) if self.total else None


def _topic_label(topic):
    if get_language() == "en" and topic.title_en:
        return dict(code=topic.code, title=topic.title_en, language="en")
    return dict(code=topic.code, title=topic.title, language="es")


def project_topic(project):
    association = getattr(project, "classification", None)
    return _topic_label(association.topic) if association else None


def topic_choices():
    """El selector usa la misma etiqueta que el filtro de la portada."""
    choices = (_topic_label(topic) for topic in ResearchTopic.objects.all())
    return sorted(choices, key=lambda item: (item["title"].casefold(), item["code"]))


def _indicators(project, cut, has_help, rows):
    project.views = ()
    project.single = False
    try:
        graph = snapshot_at_cut(project, cut, rows=rows)
        solved, total = coverage(graph, rows)
        calls = public_calls(graph) if has_help else ()
        views = ()
        if len(graph.nodes) <= 1:
            # El título abre la ficha, también en altas antiguas sin ronda.
            # Como en el detalle, la red requiere propuestas ya publicadas.
            rounds = [r for r in rows if r.event_id == project.root_id and r.kind.startswith("round.")]
            published = round_publications(rounds, cut)
            if published and published[2]:
                views = (("red", VIEWS["red"]),)
        else:
            views = VIEWS.items()
        project.views = views
        project.single = len(graph.nodes) <= 1
        project.question_count = len(graph.nodes) or 1
        project.public_scope = project.context or graph.nodes.get(graph.root, {}).get("scope", "")
        return Indicators(solved, total, tuple(_link(project, call) for call in calls),
                          any(row.kind == 'trial.result' or
                              (row.kind == 'project.finish' and row.event_id == project.root_id) for row in rows))
    except ValueError:
        # Como en el detalle, un estado ilegible no se puede interpretar como cero.
        return None


def _prepare(projects):
    """Fijar los cortes en conjunto y reconstruir un solo proyecto a la vez."""
    pending = {p.pk: p for p in projects}
    events = ResearchEvent.objects.filter(project_id__in=pending)
    bounds = events.values("project_id").annotate(
        cut=Max("sequence"), requests=Count("sequence", filter=Q(kind="help.request")),
    )
    cuts = {row["project_id"]: (row["cut"], row["requests"]) for row in bounds}
    roots = [project.root_id for project in pending.values()]
    kinds = Q(kind__in=(*STRUCTURE_EVENTS, *PROGRESS_EVENTS)) | Q(kind__in=("round.start", "project.finish"), event_id__in=roots)
    rows = events.filter(kinds).annotate(question_id=F("event__question_id")).values_list(
        "project_id", "sequence", "event_id", "question_id", "kind", "actor_id", "data", named=True,
    ).order_by("project_id", "sequence")
    for pid, group in groupby(rows.iterator(), key=lambda row: row.project_id):
        project = pending.pop(pid)
        cut, requests = cuts.get(pid, (0, 0))
        project.indicators = _indicators(project, cut, requests, [row for row in group if row.sequence <= cut])
    for pid, project in pending.items():
        project.indicators = _indicators(project, *cuts.get(pid, (0, 0)), [])


def distinguish_titles(projects):
    """Comparar los títulos que realmente se leen, después de traducirlos."""
    groups = defaultdict(list)
    for project in projects:
        # Un filtro anterior pudo numerar tarjetas que ahora se distinguen.
        project.homonym = False
        project.variant = None
        title = getattr(project.root, "translation", None) or project.root.text
        groups[" ".join(title.split()).casefold()].append(project)
    for group in groups.values():
        if len(group) < 2:
            continue
        matches = defaultdict(list)
        for project in group:
            project.brief = _brief(project)
            project.homonym = True
            matches[project.brief, getattr(project, "question_count", None)].append(project)
        # Dos altas pueden carecer de contexto o compartir exactamente el mismo.
        for same in matches.values():
            if len(same) > 1:
                for index, project in enumerate(same, 1):
                    project.variant = index


def directory(projects, selected):
    """Sumar hojas únicas y convocatorias públicas, sin promediar porcentajes."""
    topics = {}
    visible = []
    included = []
    # El prefijo "_" no es válido para códigos de temas persistentes.
    english = get_language() == "en"
    unassigned = dict(code="_sin-asignar", language="en" if english else "es",
                      title="No general research assigned" if english else "Sin investigación general asignada")
    for project in projects:
        label = project_topic(project) or unassigned
        topic = topics.setdefault(label["code"], label)
        included.append((project, topic))
        if not selected or topic["code"] == selected:
            project.card_topic = None if selected else topic
            visible.append(project)
    if selected and selected not in topics:
        return topics, []

    # El filtro limita el registro, pero se siguen mostrando todos los temas con sus totales.
    _prepare(project for project, _ in included)
    groups = defaultdict(list)
    for project, topic in included:
        groups[topic["code"]].append(project.indicators)
    for code, counts in groups.items():
        # Cada solicitud pertenece a un proyecto, incluso si se repite su código.
        topics[code]["indicators"] = Indicators(
            sum(c.solved for c in counts), sum(c.total for c in counts),
            tuple(link for c in counts for link in c.calls), any(c.result_or_finish for c in counts),
        ) if all(counts) else None
    return topics, visible
