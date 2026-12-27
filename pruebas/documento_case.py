"""Vista 04 · Metadatos de documentos y corrección de referencias anteriores al enlace obligatorio."""

from uuid import uuid4

from django.db import IntegrityError, transaction
from django.test.html import parse_html

from pruebas.idioma_case import elements
from pruebas.portal_case import check, client, submit
from pruebas.source_case import check_legacy, draft, language_round_trip, summary_box, textarea_value


def document_metadata(admin):
    """El título y el emisor se reciben como datos públicos, sin deducirlos de la URL ni del alias."""
    from pruebas.replica_case import join
    from pruebas.structure_case import debate
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.models import PublicSource
    from servidor.administracion.proyectos import activate
    from servidor.agentes.canales import post

    project = activate(user=admin, question="¿Qué horario indica el anexo?")
    args = project.pk, project.root_id
    debate(project, project.root_id, "Consultar el anexo")
    author = client()
    form = f"/p/{project.pk}/aportar/{project.root_id}/"
    data = dict(draft(author.get(form), "es"), citation="https://archivo.example/documento.pdf",
                document_title="Anexo <7> & horarios", issuer="Secretaría del centro",
                credit_mode="named", public_credit="Brisa")
    check.assertEqual(draft(submit(author, form, dict(data, language="en")), "en"), data)
    path = submit(author, form, data).url
    check.assertEqual(submit(author, form, data).url, path)
    for field in ("issuer", "document_title"):
        check.assertEqual(submit(author, form, dict(data, **{field: "Otro"})).status_code, 400)
        with check.assertRaises(IntegrityError):
            PublicSource.objects.filter(pk=data["contribution_id"]).update(**{field: "Otro"})
    session, _ = join(*args, "Río")
    message = post(*args, session=session, request_id="m", kind="message", body="¿Horario?")

    def cite(key, uid):
        record = post(*args, session=session, request_id=key, kind="contribution", source_id=uid,
                      message_sequence=message["sequence"], body="Horario de prueba.")
        return f'/fuentes/{uid}/?mensaje={record["sequence"]}'

    target = cite("a", data["contribution_id"])
    reader = client()
    for locale, page in language_round_trip(reader, target):
        heading, = elements(page, "h1")
        tab, = elements(page, "title")
        check.assertEqual(heading.children, [data["document_title"]])
        check.assertTrue(tab.children[0].startswith(data["document_title"]))
        identity, = elements(page, "dl", **{"class": "source-identity"})
        issuer, agent = elements(identity, "dd")
        check.assertIn(data["issuer"], issuer)
        check.assertIn("Río", agent)
        check.assertNotIn("Brisa", identity)
        check.assertIn("Brisa", next(elements(page, id="original")))
        check.assertIn("Issuing organisation" if locale == "en" else "Entidad emisora", identity)
    for length in (40, 160, 161):
        text = "Acta histórica ".ljust(length, "x")
        old = submit_source(project_id=project.pk, event_id=project.root_id, contribution_id=uuid4(), citation=text)
        url = cite(str(length), str(old.pk))
        for locale, page in language_round_trip(reader, url):
            check_legacy(page, locale)
            check.assertIn("Descripción" if locale == "es" else "Description", next(elements(page, "p")))
            heading, = elements(page, "h1")
            check.assertEqual(heading.children, [text if length <= 160 else text[:55] + "…"])
            full = list(elements(page, "details", **{"class": "full-reference"}))
            check.assertEqual(bool(full), length > 160)
            if full:
                check.assertIn(text, full[0])
    # Los pares posteriores al primer grupo siguen accesibles, con la cita intacta.
    for i in range(6):
        submit_source(project_id=project.pk, event_id=project.root_id, contribution_id=uuid4(),
                      citation=f"Fondo de prueba {i}")
    first = parse_html(reader.get(target).content.decode())
    check.assertTrue(any(elements(first, "a", href=target + "&pagina=2#comparacion")))
    for _, page in language_round_trip(reader, target + "&pagina=2"):
        choices, = elements(page, "ul", **{"class": "source-choices"})
        link, = elements(choices, "a")
        pair = dict(link.attributes)["href"].split("#")[0]
        check.assertEqual(reader.get(pair).status_code, 200)
    check.assertEqual(reader.get(target + "&pagina=3").status_code, 404)


def legacy_verification(admin):
    """Un enlace recibido exige revisión de esa respuesta. El original sigue siendo textual."""
    from pruebas.revision_aportes_case import receive, reserve
    from pruebas.validacion_aportes_case import CASES
    from servidor.administracion.fuentes import submit_source
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import append, editing, timeline

    key, _, other_author, other_path = receive(admin, CASES[0][1], CASES[0][3], "Otra propuesta")
    event = ayuda.requests(key)["H04"]["request"].event_id
    author, reader = client(), client()
    author.get(f"/p/{key}/aportar/{event}/")
    excerpts = ("Secretaría, curso de 2029.", "Cada turno dura dos horas.")
    legacy = submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                           author_key=author.session["source_author"], citation="Anexo de turnos",
                           passage=" ".join(excerpts))
    answers = dict(origin="Secretaría", validity="Curso de 2029", information="Dos horas por turno.")
    row = ayuda.respond(key, "H04", source_id=legacy.pk, answers=answers)
    receipt = f"/fuentes/{legacy.pk}/"
    compare = "?comparar=" + other_path.split("/")[2]
    path = receipt + compare
    endpoint = receipt + "completar/" + compare
    review = dict(response_sequence=row.sequence, consumers=["P23"], reason="Contraste documental.", accepted=True)
    with check.assertRaisesRegex(ValueError, "Falta el enlace al documento"):
        ayuda.verify(key, "H04", actor_id="Mar", **review)
    # La reconstrucción tampoco toma como válida una aceptación histórica sin vínculo.
    with transaction.atomic():
        with editing(key) as project:
            append(project, event, kind="help.review", actor_id="Mar", reason="Antes del cambio",
                   data=dict(request_id="H04", source_id=str(legacy.pk), response_sequence=row.sequence,
                             accepted=True, uses={}))
        with check.assertLogs("servidor.investigacion.ayuda", level="WARNING"):
            check.assertIsNone(ayuda.requests(key)["H04"]["accepted"])
        transaction.set_rollback(True)
    ask = ayuda.verify(key, "H04", response_sequence=row.sequence, accepted=False, actor_id="Mar",
                       consumers=[], reason="Adjunta el anexo.", pending_fields=["document"])
    answer = dict(review=str(ask.pk), answer_document="https://archivo.example/turnos.pdf")
    for browser in (other_author, reader, author):
        page = parse_html(browser.get(path).content.decode())
        check_legacy(page, "es")
        if browser is author:
            check.assertTrue(any(elements(page, "form", id="clarification", action=endpoint)))
        else:
            check.assertFalse(any(elements(page, "form", id="clarification")))
            check.assertNotIn(str(ask.pk), str(page))
            check.assertEqual(submit(browser, endpoint, answer).status_code, 403)
    # Cambiar de idioma con el formulario de la sesión autora conserva el par y el borrador.
    for locale in ("en", "es"):
        result = submit(author, endpoint, dict(answer, language=locale))
        check.assertEqual(result.status_code, 200)
        page = parse_html(result.content.decode())
        check_legacy(page, locale)
        check.assertTrue(any(elements(page, "form", id="clarification", action=endpoint)))
        check.assertEqual(len(list(elements(page, "article", **{"class": "source-column"}))), 2)
        check.assertEqual(textarea_value(result.content.decode(), "answer_document"), answer["answer_document"])
    check.assertEqual(timeline(key).last(), ask)
    check.assertEqual(submit(author, endpoint, answer).url, path)
    current = ayuda.requests(key)["H04"]["validations"][row.sequence]
    for locale, page in language_round_trip(reader, path):
        summary = summary_box(page)
        check.assertIn("Enlace recibido" if locale == "es" else "Link received", summary)
        check.assertNotIn("Falta el enlace al documento" if locale == "es" else "Document link missing", summary)
        check.assertIn("Sin usos autorizados" if locale == "es" else "No authorized uses", summary)
        check.assertNotIn("P23", summary)
    check.assertFalse(ayuda.availability(key)["P23"]["ready"])
    decision = ayuda.verify(key, "H04", **reserve(key, current, "Sol"), **review,
                            clarification_sequence=current.evidence_sequence, excerpts=excerpts)
    check.assertTrue(ayuda.availability(key)["P23"]["ready"])
    for locale, page in language_round_trip(reader, path):
        summary = summary_box(page)
        original, = elements(page, id="original")
        check.assertIn(legacy.citation, original)
        check.assertFalse(any(elements(original, "a", href=answer["answer_document"])))
        check.assertTrue(any(elements(page, "a", href=answer["answer_document"])))
        own, other = elements(page, "article", **{"class": "source-column"})
        for value in ("Curso de 2029", "Dos horas por turno.", "archivo.example", "P23 v1"):
            check.assertIn(value, summary)
            check.assertIn(value, own)
            check.assertNotIn(value, other)
        for hidden in ("operador-Sol", str(ask.pk), str(decision.pk), current.target_version):
            check.assertNotIn(hidden, str(page))
    # Una segunda solicitud que cite el mismo texto necesita su propia corrección.
    ayuda.request_help(key, event, actor_id="Vega", public=True, request_id="H12", category="datos",
                       need="Duración.", attempts="Catálogo.", action="Comprobar.", responsible="Equipo")
    second = ayuda.respond(key, "H12", source_id=legacy.pk, answers=answers)
    with check.assertRaisesRegex(ValueError, "Falta el enlace al documento"):
        ayuda.verify(key, "H12", actor_id="Luz", **dict(review, response_sequence=second.sequence))
    page = parse_html(reader.get(path).content.decode())
    first, second = elements(summary_box(page), "dl", **{"class": "source-facts"})
    check.assertIn("P23 v1", first)
    check.assertNotIn("P23", second)
    check.assertNotIn("archivo.example", second)
    check.assertNotIn("Falta el enlace al documento", first)
    check.assertIn("Falta el enlace al documento", second)
    check.assertIn("Sin usos autorizados", second)
