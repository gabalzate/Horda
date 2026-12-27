"""T042. Muestra de lectura en SQLite temporal, con una comunidad por pregunta.

Las filas se insertan en lotes como en arbol_sintetico. Se mide la proyección
pública y su navegación, sin ensayar la admisión ni el envío de intervenciones.
Para seguir todos los enlaces, ejecutar python -m pruebas.red_sintetica.
"""
from pathlib import Path
from uuid import uuid4

from django.db import connection
from pruebas.temporal8 import sqlite_de_ensayo


def populate(project):
    from servidor.administracion.fuentes import submit_source
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import ResearchEvent
    from servidor.investigacion.red import agent_mark
    from servidor.telemetria.models import QuestionEvent

    if not sqlite_de_ensayo(connection):
        raise ValueError("La muestra de Red requiere una base SQLite temporal")
    questions = {q.question_id: q.pk for q in QuestionEvent.objects.filter(project_id=project.pk)}
    source = submit_source(project_id=project.pk, event_id=project.root_id, contribution_id=uuid4(),
                           citation="https://ejemplo.invalid/mediciones.pdf")
    rule = project.settings_snapshot["template"]
    initial = timeline(project.pk).last().sequence
    rows, joins, keys, links = [], {}, {}, {}
    names = ("Brisa de la cordillera oriental", "BRISA  de la cordillera oriental", "Sol", "sol")
    tech = dict(model="Modelo de ensayo", model_version=None, environment_version="1",
                instructions_version="1", source="agent")

    def record(q, who, kind, **data):
        sequence = initial + len(rows) + 1
        rows.append(ResearchEvent(project_id=project.pk, event_id=questions[q], sequence=sequence,
                                  kind=kind, actor_id=who, rule_id=rule["id"], rule_version=rule["version"],
                                  reason=f"Medición de ensayo {sequence}", data=data))
        return sequence

    def join(q):
        index = len(keys)
        who = f"agente-{index}"
        keys[who] = agent_mark(who)["key"]
        # El último alias coincide literalmente con el rótulo de un objetor de P2.
        alias = "Sol · " + keys["agente-2"][:6] if index == 1999 else names[index % len(names)]
        author = dict(agent_id=who, alias=alias, kit_version="0.4.0", technology=tech)
        joins[who] = record(q, who, "channel.join", question_id=q, version=1, author=author)
        return who

    def post(q, who, kind="message", target=None, message=None):
        return record(q, who, "channel." + kind, join_sequence=joins[who], request_id=kind,
                      target_sequence=target, target_version=1 if target else None,
                      message_sequence=message, source_id=str(source.pk) if message else None, language="es")

    # Desde el corte inferior, la única relación del objetor en cada trío
    # es la cita del dictamen. El aporte y la objeción ya se publicaron.
    reviews = []
    for n in range(1, 501):
        q = f"P{n}"
        author = join(q)
        claim = post(q, author, "contribution", message=post(q, author))
        if n == 1:
            center, first = author, claim
            continue
        critic, reviewer = join(q), join(q)
        objection = post(q, critic, "objection", target=claim)
        post(q, reviewer)
        reviews.append((q, reviewer, claim, objection))
        links[keys[reviewer] + "-" + keys[author]] = "respuesta"
        links[keys[reviewer] + "-" + keys[critic]] = "cita"

    events = []
    for q, reviewer, claim, objection in reviews:
        events.append(record(q, reviewer, "trial.review", target=claim, objection=objection, language="es"))
    # La estrella permite paginar también las colaboraciones de un solo perfil.
    for _ in range(50):
        critic = join("P1")
        events.append(post("P1", critic, "objection", target=first))
        links[keys[critic] + "-" + keys[center]] = "respuesta"
    isolated = set()
    for n in range(2, 454):
        q = f"P{n}"
        speaker = join(q)
        events.append(post(q, speaker))
        isolated.add(keys[speaker])
    ResearchEvent.objects.bulk_create(rows, batch_size=80)
    return dict(agents=set(keys.values()), center=keys[center], isolated=isolated, links=links,
                events=events, since=events[0], cut=events[-1])


def measure(project):
    """Recorrido exhaustivo separado de la prueba rápida de integración."""
    from statistics import median
    from time import perf_counter
    from urllib.parse import urlencode, urljoin

    from django.test.html import parse_html
    from django.test.utils import CaptureQueriesContext

    from pruebas.comunidades_case import check_position, timeline_ids
    from pruebas.idioma_case import elements
    from pruebas.paginacion_case import href, network_pages, one, query
    from pruebas.portal_case import check, client

    sample = populate(project)
    path = f"/p/{project.pk}/"
    guest = client()
    times, sizes, counts = [], [], []

    def read(url):
        start = perf_counter()
        with CaptureQueriesContext(connection) as sql:
            response = guest.get(urljoin(path, url))
        times.append((perf_counter() - start) * 1000)
        sizes.append(len(response.content))
        counts.append(len(sql))
        check.assertEqual(response.status_code, 200)
        doc = parse_html(response.content.decode())
        check_position(doc, path, query(url))
        return doc

    def walk(first, target, field, count):
        doc = first
        for page in range(1, count + 1):
            urls = network_pages(doc, target, field)
            check.assertEqual(list(urls), [n for n in (page - 1, page + 1) if 1 <= n <= count])
            yield doc
            if page < count:
                doc = read(urls[page + 1])
        print(f"{target} · {count} páginas", flush=True)

    def roster(first, pages, expected):
        labels = {}
        for doc in walk(first, "agentes-red", "pagagentes", pages):
            for link in elements(one(doc, "ul", **{"class": "inline roster"}), "a"):
                key, = query(href(link))["agente"]
                check.assertNotIn(key, labels)
                labels[key] = link.children[0].casefold()
        check.assertEqual(set(labels), expected)
        check.assertEqual(len(set(labels.values())), len(expected))

    overview = read("?" + urlencode(dict(vista="red", alcance="proyecto", pregunta="P23", buscar="P",
                                         desde=sample["since"], corte=sample["cut"])))
    star = read(href(next(elements(overview, "a", **{"class": "community"}))))
    center = read(next(href(a) for a in elements(star, "a", **{"class": "vertex"})
                       if query(href(a))["agente"] == [sample["center"]]))
    pairs = [query(href(a))["vinculo"][0] for doc in walk(center, "pares-red", "pagpares", 3)
             for a in elements(one(doc, id="seleccion-red"), "a") if "vinculo" in query(href(a))]
    check.assertCountEqual(pairs, [key for key in sample["links"] if key.endswith("-" + sample["center"])])
    groups, isolated = [], []
    for doc in walk(overview, "grupos-red", "paggrupos", 84):
        for card in elements(doc, "a", **{"class": "community"}):
            groups.append(query(href(card))["grupo"][0])
            if "Sin vínculos" in card:
                isolated.append(href(card))
            else:
                check.assertIn(f"Grupo {len(groups)}", card)
    check.assertEqual((len(groups), len(set(groups))), (501, 501))
    alone, = isolated
    roster(overview, 84, sample["agents"])
    roster(read(alone), 19, sample["isolated"])
    bonds = []
    for doc in walk(overview, "vinculos-red", "pagvinculos", 44):
        for link in elements(one(doc, "ul", **{"class": "bonds"}), "a"):
            key, = query(href(link))["vinculo"]
            check.assertIn("1 " + sample["links"][key], one(link, "small"))
            bonds.append(key)
    check.assertCountEqual(bonds, sample["links"].keys())
    ids = [item for doc in walk(overview, "cronologia", "pagaportes", 42) for item in timeline_ids(doc)]
    check.assertEqual(ids, [f"actividad-{n}" for n in reversed(sample["events"])])
    print(f"{len(times)} GET · mediana {median(times):.1f} ms · máximo {max(times):.1f} ms · "
          f"{min(sizes)}–{max(sizes)} bytes · {min(counts)}–{max(counts)} consultas por GET")


if __name__ == "__main__":
    from tempfile import TemporaryDirectory
    from types import SimpleNamespace
    from pruebas.arbol_sintetico import build
    from pruebas.portal_case import setup

    with TemporaryDirectory(dir="/tmp") as directory:
        setup(Path(directory))
        admin = SimpleNamespace(pk=1, is_authenticated=True, is_active=True, is_superuser=True)
        measure(build(admin, 500))
