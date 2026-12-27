"""T042 · Fuentes, seguimiento y formulario en Firefox local, sin cuentas ni red.

Ejecutar con .venv/bin/python -B -W error -m pruebas.fuentes_visual
"""
from html import escape
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.test.html import parse_html

from pruebas.formularios_visual import POLICY, firefox, public_page
from pruebas.idioma_case import check_page, elements, language_destination, switch_language
from pruebas.portal_case import check, client, setup, submit
from pruebas.replica_case import join
from pruebas.round_case import sample_admin
from pruebas.source_case import check_legacy, check_passage, copy_field, draft, summary_box
from pruebas.structure_case import debate
from pruebas.validacion_aportes_case import CASES, open_call
from pruebas.valoracion_case import check_share


URL = "https://campus.example.org/acta?curso=2031&sala=".ljust(1993, "x") + "#fila-7"
WIDTHS = (320, 390, 768, 1366)
BAD = URL.replace("acta", "a ta")
LEGACY = "Acta histórica, anexo 7 · ".ljust(2000, "A")
PASSAGE = ("\n  Fila 7 <literal> & «dos horas».\n\n    Sala   de ensayo.\n".ljust(3997, "P") + "  \n")
BODY = "Anexo 7.\n  Cada turno dura   dos horas."
ALIAS = "Río".ljust(80, "X")
QUESTION = {"es": "¿Cuánto cuesta la sala?", "en": "How much does the room cost?"}


def verified_pair():
    """Dos citas del canal. La duración validada no acredita el precio ni autoriza el cálculo."""
    from pruebas.revision_aportes_case import reserve
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate
    from servidor.agentes.canales import post
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.ayuda import requests, respond, verify

    project = activate(user=sample_admin(), question=QUESTION["es"])
    args = project.pk, project.root_id
    debate(project, project.root_id, "Duración del turno")
    with editing(project.pk) as locked:
        append(locked, project.root_id, kind="trial.translation", actor_id="muestra", reason="Pregunta de ensayo",
               data=dict(original="es", language="en", text=QUESTION["en"]))
    title = "Anexo de turnos de 2029"
    excerpts = ("Oficina del campus · 2029.", "Cada turno de la sala dura dos horas.")
    source = submit_source(project_id=project.pk, event_id=project.root_id, contribution_id=uuid4(),
                           citation="https://campus.example.org/turnos.pdf", document_title=title,
                           passage=" ".join(excerpts))
    legacy = submit_source(project_id=project.pk, event_id=project.root_id, contribution_id=uuid4(),
                           citation="Tarifa de la sala de 2029", passage="Se cobran 12 EUR por turno.")
    nube, _ = join(*args, "Nube")
    rio, _ = join(*args, "Río")
    note = post(*args, session=nube, request_id="m", kind="message", body="¿Cuánto vale una hora?")
    claim = post(*args, session=nube, request_id="a", kind="contribution", language="es",
                 message_sequence=note["sequence"], body="12 EUR por turno.", source_id=str(legacy.pk))
    reply = post(*args, session=rio, request_id="o", kind="objection", language="es",
                 target_sequence=claim["sequence"], target_version=1, body=excerpts[1], source_id=str(source.pk))
    open_call(project, CASES[0])
    row = respond(project.pk, "H04", source_id=source.pk,
                  answers=dict(origin="Oficina del campus", validity="2029", information="2 horas por turno"))
    task = requests(project.pk)["H04"]["validations"][row.sequence]
    verify(project.pk, "H04", response_sequence=row.sequence, accepted=True, consumers=[],
           reason="Se comprobó la duración en 2029.", excerpts=excerpts, **reserve(project.pk, task, "Sol"))
    url = f'/fuentes/{source.pk}/?mensaje={reply["sequence"]}'
    for view, target in (("04-validada", url), ("04-contraste", url + f"&comparar={legacy.pk}")):
        reader = client()
        for lang in ("es", "en"):
            response = reader.get(target)
            html = public_page(response, lang)
            page = parse_html(response.content.decode())
            check.assertEqual(language_destination(page), target)
            heading, = elements(page, "h1")
            check.assertEqual(heading.children, [title])
            summary = summary_box(page)
            for value in ("2 horas por turno", "Oficina del campus", "2029",
                          "Uso pendiente de autorización" if lang == "es" else "Use awaiting authorization"):
                check.assertIn(value, summary)
            check.assertNotIn("12 EUR", summary)
            check.assertNotIn("6 EUR", html)
            yield view, lang, html
            switch_language(reader, page, "en" if lang == "es" else "es")


def samples():
    from django.contrib.auth import get_user_model
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.models import PublicSource
    from servidor.administracion.proyectos import activate
    from servidor.agentes.canales import post
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.ayuda import respond, verify

    project = activate(user=sample_admin(), question=QUESTION["es"])
    args = project.pk, project.root_id
    debate(project, project.root_id, "Comprobar la tarifa")
    with editing(project.pk) as locked:
        append(locked, project.root_id, kind="trial.translation", actor_id="muestra", reason="Pregunta de ensayo",
               data=dict(original="es", language="en", text=QUESTION["en"]))

    author = client()
    form = f"/p/{project.pk}/aportar/{project.root_id}/"
    fields = dict(draft(author.get(form), "es"), citation=URL, passage=PASSAGE)
    check.assertEqual((len(URL), len(BAD), len(LEGACY), len(PASSAGE)), (2000, 2000, 2000, 4000))
    # maxlength impide teclear el carácter sobrante. Probar también la petición directa.
    over = submit(author, form, dict(fields, citation=URL + "x"))
    check.assertEqual(over.status_code, 400)
    check.assertEqual(draft(over, "es")["citation"], URL + "x")
    for field, changes in (("citation", dict(citation=BAD)), ("passage", dict(passage=PASSAGE + "x")),
                           ("public_credit", dict(credit_mode="named"))):
        data = dict(fields, **changes)
        error = submit(author, form, data)
        check.assertEqual(error.status_code, 400)
        for lang in ("es", "en"):
            if lang == "en":
                error = submit(author, form, dict(draft(error, "es"), language=lang))
                check.assertEqual(error.status_code, 200)
            check.assertEqual(draft(error, lang), dict(data, retry="1"))
            yield "06-" + field, lang, public_page(error, lang, form=True)
        fixed = submit(author, form, dict(fields, retry="1", language="es"))
        check.assertEqual(draft(fixed, "es"), fields)
        check.assertFalse(PublicSource.objects.exists())

    saved = submit(author, form, dict(fields, passage=PASSAGE.replace("\n", "\r\n")))
    check.assertEqual((saved.status_code, saved.url), (302, f'/fuentes/{fields["contribution_id"]}/'))
    check.assertEqual(submit(author, form, fields).url, saved.url)
    source = PublicSource.objects.get()
    check.assertEqual((source.citation, source.passage), (URL, PASSAGE))
    old = submit_source(project_id=project.pk, event_id=project.root_id, contribution_id=uuid4(),
                        citation=LEGACY, passage=PASSAGE)
    nube, _ = join(*args, "Nube")
    rio, receipt = join(*args, ALIAS)
    note = post(*args, session=nube, request_id="m", kind="message", body="¿Cuánto dura el turno?")
    claim = post(*args, session=nube, request_id="a", kind="contribution", language="es",
                 message_sequence=note["sequence"], body="Una hora.", source_id=str(old.pk))
    reply = post(*args, session=rio, request_id="o", kind="objection", language="es", body=BODY,
                 target_sequence=claim["sequence"], target_version=1, source_id=str(source.pk))
    with editing(project.pk) as locked:
        append(locked, project.root_id, kind="trial.review", actor_id="Nadir", reason="Falta la tarifa vigente.",
               data=dict(target=claim["sequence"], objection=reply["sequence"]))

    tracking = receipt["tracking_url"]
    cited = saved.url + f'?mensaje={reply["sequence"]}'
    legacy = f'/fuentes/{old.pk}/?mensaje={claim["sequence"]}'
    compared = cited + f"&comparar={old.pk}"
    for view, url in (("05", tracking), ("04", cited), ("04-historica", legacy), ("04-comparar", compared)):
        guest = client()
        for lang in ("es", "en"):
            response = guest.get(url)
            check.assertEqual(response.status_code, 200)
            html = public_page(response, lang)
            # El selector de Django usa el formulario original. La copia visual ya no lleva CSRF.
            page = parse_html(response.content.decode())
            check.assertEqual(language_destination(page), url)
            es = lang == "es"
            if view == "05":
                label = "Seguimiento" if es else "Tracking"
                check_page(page, lang, f"{label} · {ALIAS} · P1 v1",
                           f"Seguimiento del aporte de {ALIAS}" if es else f"Tracking {ALIAS}’s contribution")
                context, = elements(page, "a", href=f"/p/{project.pk}/?pregunta=P1#ficha")
                check.assertEqual(context.children, [QUESTION[lang]])
                check_share(page, tracking, lang)
                link, = elements(page, "a", href=cited)
                check.assertEqual(link.children, ["Consultar fuente" if es else "View source"])
            else:
                entry = claim if view == "04-historica" else reply
                name = entry["author"]["alias"]
                label = "Fuente citada" if es else "Cited source"
                heading = ("Documento enlazado en " if es else "Document linked at ") + "campus.example.org"
                check_page(page, lang, f'{label} · P1 v1 · {entry["sequence"]}',
                           LEGACY[:55] + "…" if view == "04-historica" else heading)
                identity = next(elements(page, "dl", **{"class": "source-identity"}))
                issuer, agent = elements(identity, "dd")
                check.assertIn(name, agent)
                check.assertIn("Sin identificar" if es else "Not identified", issuer)
                if view == "04-historica":
                    check_legacy(page, lang)
                    check.assertIn(LEGACY, next(elements(page, "details", **{"class": "full-reference"})))
                copy_field(page, url.split("?")[0])
                check_passage(html, PASSAGE)
                back, = elements(page, "a", **{"class": "source-back"})
                check.assertEqual(dict(back.attributes)["href"],
                                  f'/p/{project.pk}/?pregunta=P1#publicacion-{entry["sequence"]}')
            yield view, lang, html
            switch_language(guest, page, "en" if es else "es")

    # El enlace de la objeción también abre la corrección para la sesión autora.
    open_call(project, CASES[0])
    row = respond(project.pk, "H04", source_id=source.pk, answers=CASES[0][3])
    request = verify(project.pk, "H04", actor_id="Iris", response_sequence=row.sequence, accepted=False,
                     consumers=[], reason="No se pudo consultar el anexo.", pending_fields=["document"])
    form, = elements(parse_html(author.get(cited).content.decode()), "form", id="clarification")
    endpoint = dict(form.attributes)["action"]
    check.assertEqual(endpoint, saved.url + f'completar/?mensaje={reply["sequence"]}')
    data = dict(review=str(request.pk), answer_document=BAD)
    for lang, extra in (("es", {}), ("en", dict(language="en", retry="1"))):
        error = submit(author, endpoint, dict(data, **extra))
        check.assertEqual(error.status_code, 400 if lang == "es" else 200)
        yield "04-error", lang, public_page(error, lang)
    check.assertFalse(timeline(project.pk).filter(kind="help.clarification").exists())
    source.refresh_from_db()
    check.assertEqual((source.citation, source.passage), (URL, PASSAGE))
    yield from verified_pair()
    check.assertFalse(get_user_model().objects.exists())


def build(path):
    values = dict(url=URL, bad=BAD, legacy=LEGACY, passage=PASSAGE, body=BODY, question=QUESTION)
    output = ["<!doctype html><meta charset=utf-8>", POLICY,
              f'<body data-values="{escape(json.dumps(values))}">']
    tests = {}
    for view, lang, html in samples():
        for width in WIDTHS:
            for enabled in (False, True):
                uid = f"{view}/{lang}/{width}/" + ("JS" if enabled else "sin-JS")
                tests[uid] = dict(js=enabled)
                flags = "" if enabled else 'sandbox="allow-same-origin"'
                output.append(f'<iframe {flags} id="{uid}" width="{width}" height="844" '
                              f'srcdoc="{escape(html)}"></iframe>')
    script = Path(__file__).with_suffix(".js").read_text(encoding="utf-8")
    check.assertNotIn("</script", script.lower())
    output.append("<script>\n" + script + "\n</script>")
    path.write_text("\n".join(output), encoding="utf-8")
    return tests


if __name__ == "__main__":
    with TemporaryDirectory(prefix="la-horda-fuentes-") as directory:
        root = Path(directory)
        setup(root)
        page = root / "fuentes.html"
        tests = build(page)
        check.assertEqual(len(tests), 10 * 2 * len(WIDTHS) * 2)
        print("Django · 04, 05 y 06 · ES y EN · referencias, pasajes y comparación de fuentes", flush=True)
        firefox(root, page, tests)
