"""Vista 18 de La Horda. Trazabilidad entre proyectos sin editar la biblioteca."""

from pathlib import Path
import sys
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

from django.conf import settings
from django.db import connection, transaction
from django.test.html import parse_html
from django.test.utils import CaptureQueriesContext

from pruebas.hallazgo_case import exercise as finding
from pruebas.idioma_case import check_resources, elements, language_destination, switch_language
from pruebas.paginacion_case import href, one
from pruebas.portal_case import administrator, check, client, setup, submit
from pruebas.replica_case import join, project_sample
from pruebas.structure_case import debate


PATH = "/gestion/ontologia/"


def example(admin):
    from servidor.administracion.models import PublicSource
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.estructura import decide

    project, events = project_sample(admin)
    key = project.pk
    selected = timeline(key, event_id=events["P30"]).filter(kind="round.initial").first()
    decide(key, events["P30"], actor_id="equipo", selected=selected.sequence, scope="Sede de ensayo",
           closure_criteria=["Comprobar la tarifa"], reason="Tarea delimitada y verificable",
           dissent=[], assessment=dict(bounded=True, independent_check=True, little_gain=True))
    url = finding(project, events)
    source = PublicSource.objects.get(event_id=events["P31"])
    return project, events, source, url


def read(browser, path=PATH, lang="es"):
    browser.cookies.pop(settings.LANGUAGE_COOKIE_NAME, None)
    with CaptureQueriesContext(connection) as queries:
        response = browser.get(path, HTTP_ACCEPT_LANGUAGE=lang)
    check.assertEqual(response.status_code, 200, path)
    check.assertEqual(response["Content-Language"], lang)
    check.assertIn("no-store", response.headers["Cache-Control"])
    check.assertTrue(all(q["sql"].lstrip().startswith("SELECT") for q in queries))
    check.assertLessEqual(len(queries), 8)
    page = parse_html(response.content.decode())
    check_resources(page)
    check.assertEqual(href(one(one(page, "main"), "a", **{"class": "back"})), "/")
    check.assertFalse(any(elements(one(page, "main"), "form")))
    return page


def access(browser):
    from django.contrib.auth import get_user_model

    for lang, label in (("es", "Aún no hay conceptos"), ("en", "There are no concepts")):
        check.assertIn(label, read(browser, lang=lang))
    check.assertEqual(browser.head(PATH).status_code, 200)
    check.assertEqual(submit(browser, PATH).status_code, 405)
    for query in ("concepto=ajeno", "concepto=raiz&concepto=prueba", "pagina=1&pagina=2",
                  "pagina=0", "pagina=2", "pagina=1.0", "pagina=" + "9" * 5000):
        check.assertEqual(browser.get(PATH + "?" + query).status_code, 404)
    for role in ("visitor", "user", "staff", "inactive"):
        visitor = client()
        if role != "visitor":
            visitor.force_login(get_user_model().objects.create_user(
                username=role, is_staff=role == "staff", is_superuser=role == "inactive", is_active=role != "inactive"))
        with patch("servidor.conocimiento.ontologia.catalog", side_effect=AssertionError):
            check.assertEqual(visitor.get(PATH + "?concepto=prueba").status_code, 403)
            check.assertEqual(visitor.head(PATH).status_code, 403)
        check.assertNotIn(PATH, visitor.get("/").content.decode())


def reserved(admin):
    """Una ronda sin abrir, un expediente privado y un proyecto fuera del directorio de consulta."""
    from servidor.administracion.configuracion import effective_settings
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate
    from servidor.investigacion import ayuda
    from servidor.investigacion.rondas import propose

    with patch("servidor.administracion.proyectos.effective_settings",
               return_value=dict(effective_settings(), visibility="privada")):
        activate(user=admin, question="Proyecto fuera del catálogo")
    project = activate(user=admin, question="¿Por qué cambia la predicción <b>original</b>?")
    propose(project.pk, project.root_id, actor_id="Vega", proposal=dict(
        general_objective="Propuesta reservada", specific_objectives=["Documentar"], assumptions=[], sources=[]))
    source = submit_source(project_id=project.pk, event_id=project.root_id,
                           contribution_id=uuid4(), citation="Documento sin publicar")
    call = ayuda.request_help(project.pk, project.root_id, actor_id="Vega", request_id="H997", category="datos",
                              attempts="Anexos", need="Material interno", action="Leer", responsible="Gestor")
    ayuda.respond_private(project.pk, "H997", user=admin, expected=call.sequence, request_uid=str(call.pk),
                          token=str(uuid4()), response="Respuesta confidencial")
    return source


def cross_reference(project, events):
    """La cita en otra rama no convierte el documento en una fuente propia de P31."""
    from servidor.administracion.fuentes import submit_source
    from servidor.agentes.canales import post

    source = submit_source(project_id=project.pk, event_id=events["P30"], contribution_id=uuid4(),
                           citation="Referencia exclusiva de P30")
    args = project.pk, events["P31"]
    actor, _ = join(*args, "Sol")
    message = post(*args, session=actor, request_id="aviso", kind="message", body="Texto del debate")
    post(*args, session=actor, request_id="otra", kind="contribution", body="Cita de otra versión",
         message_sequence=message["sequence"], source_id=source.pk)
    return source


def check_links(page, lang):
    visitor = client()
    for link in elements(one(page, id="resultados"), "a"):
        url = urlsplit(href(link))
        check.assertFalse(url.netloc)
        response = visitor.get(url.path + ("?" + url.query if url.query else ""), HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(response.status_code, 200, href(link))
        if url.fragment:
            one(parse_html(response.content.decode()), id=url.fragment)


def inspect(browser, examples, excluded):
    from servidor.conocimiento.ontologia import CONCEPTS

    for code, term in CONCEPTS.items():
        path = PATH + "?concepto=" + code
        spanish = read(browser, path)
        english = parse_html(switch_language(browser, spanish, "en"))
        check.assertEqual(language_destination(english), path)
        switch_language(browser, english, "es")
        for page, lang in ((spanish, "es"), (english, "en")):
            for value in excluded:
                check.assertNotIn(value, str(page))
            nav = one(page, "nav", **{"aria-labelledby": "compartidos"})
            check.assertEqual([href(a) for a in elements(nav, "a")],
                              [f"?concepto={key}#concepto" for key in CONCEPTS])
            current = one(nav, "a", **{"aria-current": "page"})
            check.assertEqual(href(current), f"?concepto={code}#concepto")
            expected = 3 if code == "raiz" else 2
            check.assertEqual(one(current, "span").children, [str(expected)])
            definition = one(page, id="concepto")
            check.assertEqual(term.name in one(definition, "h2"), lang == "es")
            check.assertEqual(term.definition in definition, lang == "es")
            check.assertIn("PLAN.txt §" + term.section, definition)
            check.assertIn("v1", definition)
            check.assertIn("Vigente en el vocabulario local" if lang == "es" else "Current in the local vocabulary",
                           definition)
            check.assertEqual([href(a) for a in elements(definition, "a")],
                              [f"?concepto={key}#concepto" for _, key in term.relations])
            questions = one(page, id="resultados")
            check.assertEqual(len(list(elements(questions, "a", **{"class": "question-link"}))), expected)
            origins = list(elements(questions, "div", **{"class": "origin"}))
            check.assertEqual(len(origins), 0 if code == "raiz" else 2)
            for origin in origins:
                links = one(origin, "div", **{"class": "inline records"})
                check.assertEqual(len(list(elements(links, "a"))), 2 if code == "prediccion" else 1)
            for project, events, source, url in examples:
                check.assertIn(project.pk[:8], questions)
                if code in ("observacion", "prediccion", "prueba"):
                    if lang == "en":
                        check.assertIn("How does the schedule affect the choice?", questions)
                        check.assertIn("¿Cómo influye el calendario en la elección?", questions)
                    one(questions, "a", href=f"/fuentes/{source.pk}/")
                    check.assertIn(url + "?corte=", str(questions))
                    check.assertIn("Vigencia sin comprobar" if lang == "es" else "Current status unverified", questions)
            check_links(page, lang)


def check_history(browser, admin, examples):
    from servidor.administracion.fuentes import NOTICE, preview_follow_up, record_follow_up
    from servidor.administracion.models import SourceReview
    from servidor.investigacion.grafo import merge, reopen
    from servidor.investigacion.history import record_version

    (first, events, source, url), (second, _, other, other_url) = examples
    path = PATH + "?concepto=observacion"
    revised = record_version(event_id=uuid4().hex, project_id=first.pk, question_id="P31", version=2,
                             text="¿Cuál es el nuevo horario?", author_id="Ana", origin="Acta",
                             rule_id="R", rule_version=1, reason="Cambio de periodo")
    check.assertNotIn("Versión archivada", read(browser, path))
    reopen(first.pk, user=admin, previous_event=events["P31"], event_id=revised.pk, reason="Nuevo horario")
    merge(second.pk, duplicate="P31", target="P30", actor_id="equipo", reason="Pregunta común")
    for lang in ("es", "en"):
        page = read(browser, path, lang)
        results = one(page, id="resultados")
        check.assertEqual(results.count("Versión archivada" if lang == "es" else "Archived version"), 2, lang)
        check.assertEqual(results.count("P31 v1"), 2)
        check.assertNotIn(revised.text, results)
        check_links(page, lang)

    def review(status, revision, target=source):
        scope = dict(user=admin, session_key=browser.session.session_key, source=target)
        preview = preview_follow_up(**scope, status=status, expected_revision=revision, message="Texto editorial")
        record_follow_up(**scope, ticket=preview["ticket"], private_reason="Razón reservada")

    review("unavailable", 0)
    SourceReview.objects.create(source=source, revision=2, status=NOTICE, reason="Aviso de ensayo", reviewer_id="Mar")
    for code in ("aporte", "observacion", "prediccion", "prueba"):
        page = str(read(browser, PATH + "?concepto=" + code))
        for value in (first.pk, url, str(source.pk), "Razón reservada", "Aviso de ensayo"):
            check.assertNotIn(value, page)
        check.assertIn(str(other.pk), page)
        if code != "aporte":
            check.assertIn(other_url, page)
    review("referred", 2)
    page = read(browser, path)
    check.assertIn("Revisión editorial #3", page)
    check.assertIn("Enviada a evaluación científica", page)
    check.assertIn(str(source.pk), str(page))
    check.assertNotIn("Razón reservada", page)
    check.assertNotIn("Texto editorial", page)
    debate(first, revised.pk, "Comprobar la nueva versión")
    newer = finding(first, {"P31": revised.pk})
    page = read(browser, path)
    results = one(page, id="resultados")
    check.assertEqual(results.count("P31 v1"), 2)
    check.assertEqual(results.count("P31 v2"), 1)
    for item in elements(results, "li"):
        if first.pk[:8] in item:
            is_new = revised.text in item
            check.assertEqual(newer in str(item), is_new)
            check.assertEqual(url in str(item), not is_new)
            check.assertEqual(str(source.pk) in str(item), not is_new)
            check.assertEqual("Versión archivada" in item, not is_new)
    check_links(page, "es")
    SourceReview.objects.create(source=source, revision=4, status=NOTICE,
                                reason="Aviso posterior", reviewer_id="Mar")
    after = one(read(browser, path), id="resultados")
    check.assertEqual(list(elements(after, "li")), list(elements(results, "li")))
    review("unavailable", 0, other)
    remaining = str(one(read(browser, path), id="resultados"))
    check.assertNotIn(str(other.pk), remaining)
    check.assertNotIn(other_url, remaining)
    check.assertIn(str(source.pk), remaining)
    check.assertIn("Revisión editorial #3", remaining)


def check_catalog_pages(admin):
    """Situar dos P31 con prefijo compartido a ambos lados del salto de página."""
    from servidor.administracion.fuentes import submit_source
    from servidor.agentes.canales import post
    from servidor.conocimiento.ontologia import catalog

    ids = [f"{i:08x}" + "e" * 24 for i in range(1, 10)]
    twins = ["abcd1234" + digit * 24 for digit in "01"]
    ids.extend([*twins, "f" * 32])
    origins = {}
    with transaction.atomic():
        for pid in ids:
            with patch("servidor.administracion.proyectos._activation_keys", return_value=(pid, uuid4().hex)):
                project, events = project_sample(admin)
            event = events["P31"]
            actor, _ = join(project.pk, event, "Sol")
            message = post(pid, event, session=actor, request_id="aviso", kind="message", body="Comparar horarios")
            origins[pid] = []
            for i in range(2 if pid == twins[0] else 1):
                source = submit_source(project_id=pid, event_id=event, contribution_id=uuid4(),
                                       citation="El mismo texto en fuentes distintas")
                entry = post(pid, event, session=actor, request_id=f"aporte-{i}", kind="contribution",
                             body="Segunda lectura", message_sequence=message["sequence"], source_id=source.pk)
                origins[pid].append((source.pk, entry["sequence"]))
        first, second = catalog("aporte", 1), catalog("aporte", 2)
        check.assertEqual(first["index"], second["index"])
        check.assertEqual({code: total for code, _, total in first["index"]}["aporte"], 12)
        check.assertEqual([len(page["questions"]) for page in (first, second)], [10, 2])
        questions = first["questions"] + second["questions"]
        check.assertEqual([item["question"].project_id for item in questions], ids)
        for item in questions:
            pid = item["question"].project_id
            check.assertEqual(item["question"].question_id, "P31")
            check.assertEqual(item["reference"], pid if pid in twins else pid[:8])
            check.assertEqual([(group["source"]["pk"], record["sequence"])
                               for group in item["origins"] for record in group["records"]], origins[pid])
            check.assertEqual(item["cut"], origins[pid][-1][1])
        transaction.set_rollback(True)


def check_repeated_uses(project, events, source):
    from servidor.administracion.fuentes import submit_source
    from servidor.agentes.canales import post
    from servidor.conocimiento.ontologia import _index

    event = events["P31"]
    with transaction.atomic():
        extra = submit_source(project_id=project.pk, event_id=event, contribution_id=uuid4(),
                              citation="Segunda referencia de P31")
        actor, _ = join(project.pk, event, "Sol")
        message = post(project.pk, event, session=actor, request_id="segundo", kind="message", body="Otra fuente")
        post(project.pk, event, session=actor, request_id="segunda", kind="contribution", body="Otra cita",
             message_sequence=message["sequence"], source_id=extra.pk)
        for code, expected in (("aporte", [source.pk, extra.pk]), ("prediccion", [source.pk, source.pk])):
            totals, uses, archived = _index({project.pk: project.root_id}, code)
            check.assertEqual(totals[code], 1)
            check.assertEqual([r["source"]["pk"] for r in uses[event]], expected)
            check.assertLess(uses[event][0]["sequence"], uses[event][1]["sequence"])
            check.assertNotIn(event, archived)
        transaction.set_rollback(True)


def check_trace():
    """El orden, la versión y la fuente determinan el origen de cada predicción."""
    from servidor.conocimiento.ontologia import _origins, _trace

    citation = "Documento de ensayo"
    sources = {("P31-v1", key): dict(pk=key, citation=citation) for key in ("a", "b")}

    def row(sequence, kind, **fields):
        return dict(sequence=sequence, kind=kind, pk=str(sequence), member=1, **fields)

    opening = [row(1, "channel.join"), row(2, "round.reveal"),
               row(3, "channel.contribution", source_id="a"),
               row(4, "channel.contribution", source_id="b"),
               row(5, "finding.observation", origin=3, source_id="a", citation=citation),
               row(6, "finding.observation", origin=4, source_id="b", citation=citation),
               row(7, "finding.prediction", finding_id="5", hypothesis=8),
               row(8, "dispute.hypothesis"),
               row(9, "finding.prediction", finding_id="ajena", hypothesis=8),
               row(10, "finding.prediction", finding_id="5", hypothesis=8)]
    later = [row(12, "finding.prediction", finding_id="6", hypothesis=8),
             row(13, "finding.prediction", finding_id="5", hypothesis=8),
             row(14, "finding.test", finding_id="5", plan=13)]
    live = list(_trace("P31-v1", opening + later, sources, set()))
    check.assertEqual([(key, item["sequence"]) for key, item in live],
                      [("aporte", 3), ("aporte", 4), ("observacion", 5), ("observacion", 6),
                       ("prediccion", 10), ("prediccion", 12), ("prediccion", 13), ("prueba", 14)])
    groups = _origins(item for key, item in live if key == "prediccion")
    check.assertEqual([(group["source"]["pk"], [(r["finding"], r["anchor"]) for r in group["records"]])
                       for group in groups],
                      [("a", [("5", "prediccion-10"), ("5", "prediccion-13")]),
                       ("b", [("6", "prediccion-12")])])
    for kind in ("tree.merge", "tree.revision"):
        archived = set()
        closed = list(_trace("P31-v1", opening + [row(11, kind)] + later, sources, archived))
        check.assertEqual(closed, live[:5])
        check.assertEqual(archived, {"P31-v1"})
        check.assertEqual(list(_trace("P31-v2", opening + later, sources, archived)), [])


def exercise():
    from servidor.administracion.proyectos import activate
    from servidor.conocimiento import hallazgos

    browser, admin = administrator()
    access(browser)
    check_trace()
    check_catalog_pages(admin)
    hidden = reserved(admin)
    page = read(browser, PATH + "?concepto=prediccion")
    check.assertIn("No hay preguntas públicas vinculadas", page)
    check.assertNotIn("original", one(page, id="resultados"))
    examples = [example(admin), example(admin)]
    cross = cross_reference(*examples[0][:2])
    check_repeated_uses(*examples[0][:3])
    before = [hallazgos.library(project.pk) for project, *_ in examples]
    inspect(browser, examples, (str(hidden.pk), "Documento sin publicar", "Proyecto fuera del catálogo",
                                "H997", "Respuesta confidencial", "Propuesta reservada", "sesion-privada-",
                                str(cross.pk), cross.citation, "Texto del debate"))
    for project, *_ in examples:
        library = client().get(f"/p/{project.pk}/biblioteca/").content.decode()
        check.assertNotIn(PATH, library)
        check.assertNotIn("Ontología", library)
    check.assertEqual([hallazgos.library(project.pk) for project, *_ in examples], before)
    check_history(browser, admin, examples)
    for i in range(8):
        activate(user=admin, question=f"Pregunta {i}")
    path = PATH + "?concepto=raiz"
    first = read(browser, path)
    next_url = href(one(first, "a", rel="next"))
    check.assertEqual(next_url, "?concepto=raiz&pagina=2#resultados")
    second = read(browser, PATH + next_url.split("#")[0])
    check.assertEqual(language_destination(second), path + "&pagina=2")
    english = parse_html(switch_language(browser, second, "en"))
    check.assertIn("Page 2 of 2", english)
    check.assertEqual(len(list(elements(english, "a", **{"class": "question-link"}))), 1)
    check.assertEqual(href(one(english, "a", rel="prev")), "?concepto=raiz&pagina=1#resultados")
    print("6 conceptos · 2 proyectos con P31 · 2 idiomas · solo lectura")


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise()
