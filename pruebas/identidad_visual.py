"""Vistas ficticias de La Horda para comprobar en un navegador sin servidor.

.venv/bin/python -B -m pruebas.identidad_visual --portada
Comprueba solo la portada pública en Firefox local, sin cuentas.
Para la vista 02, --navegacion --firefox --lote 1/3 o --navegacion --vista Árbol.
Para la vista 14, --navegacion --firefox --vista Tarifas.
Cada parte mantiene juntos los idiomas y anchos de una etiqueta. Tanto
el explorador público completo como el informe general incluyen los
nueve estados del árbol. No se exige esa cobertura a un lote o filtro.

.venv/bin/python -B -m pruebas.identidad_visual > /tmp/identidad.html
Abrir el archivo local. El informe distingue la prueba de estilos
del recorrido con Tab, que requiere una ventana activa.
"""

from argparse import ArgumentParser
from contextlib import redirect_stdout
from html import escape
from io import StringIO
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.test.html import parse_html

from pruebas import lotes_visuales as batches
from pruebas.arbol_sintetico import build
from pruebas.salas import examples, populate
from pruebas.idioma_case import check_resources
from pruebas.portal_case import administrator, check, client, setup, submit
from pruebas.round_case import sample_admin
from pruebas.structure_case import child, debate
from pruebas.validacion_aportes_case import CASES, open_call


def homepages(manager, label):
    for locale in ("es", "en"):
        for role, browser in (("Pública", client()), ("Con sesión", manager)):
            page = browser.get("/", HTTP_ACCEPT_LANGUAGE=locale)
            check.assertEqual((page.status_code, page.headers["Content-Language"]), (200, locale))
            yield f"{label} · {role}", locale, page.content.decode()


def topic_samples(directory):
    """Portadas de la vista 01, incluidas las variantes sin base de cálculo."""
    from django.db import transaction
    from pruebas.demo import populate as public_demo
    from pruebas.temas_case import check_topics, unclassified_projects
    from servidor.administracion.proyectos import assign_topic
    from servidor.investigacion.acciones import append, editing

    def pages(label, *codes, active=None):
        for lang in ("es", "en"):
            response = client().get("/", {"tema": active} if active else {}, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, lang))
            html = response.content.decode()
            check_topics(parse_html(html), *codes, active=active)
            yield label, lang, html

    yield from pages("Sin proyectos")
    with transaction.atomic():
        public_demo(directory)
        yield from pages("Demo pública", "la-horda", "metabolomica")
        yield from pages("Laboratorio", "la-horda", "metabolomica", active="metabolomica")
        transaction.set_rollback(True)
    admin, full, waiting, first, second, legacy = unclassified_projects()
    yield from pages("Sin tema")
    assign_topic(user=admin, projects=[full, waiting, first], code="salas",
                 title="Salas de ensayo", title_en="Test rooms")
    yield from pages("Un tema", "salas")
    assign_topic(user=admin, projects=[second], code="escala", title="W" * 160)
    assign_topic(user=admin, projects=[legacy], code="archivo", title="Archivo histórico")
    codes = ("salas", "escala", "archivo")
    yield from pages("Varios temas", *codes)
    yield from pages("Tema filtrado", *codes, active="salas")
    yield from pages("Tema sin hojas", *codes, active="archivo")
    with editing(full.pk) as locked:
        append(locked, full.root_id, kind="trial.result", actor_id="muestra",
               reason="Comprobar el directorio", data={"state": "desconocido"})
    yield from pages("Tema sin indicadores", *codes, active="salas")


def navigation_samples(*, public_only=False):
    from pruebas.comunidades_case import network_sample
    from servidor.investigacion.red import agent_mark
    from servidor.administracion.fuentes import preview_follow_up, record_follow_up, submit_source
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.ayuda import respond, verify
    from servidor.investigacion.estructura import decide

    if public_only:
        admin = sample_admin()
    else:
        manager, admin = administrator()
        yield from homepages(manager, "Sin proyectos")
    complete, project = examples(admin=admin)
    before_verdict = timeline(complete.pk).filter(kind="trial.result").order_by("-sequence")[1]
    paginated = build(admin, 120)
    if not public_only:
        build(admin, 121)  # Igual título y prefijo 00000000 que el proyecto anterior.
        yield from homepages(manager, "Referencias completas")
    page_two = f"/p/{paginated.pk}/?vista=lista&pregunta=P34&pagina=2"
    last = timeline(paginated.pk).last().sequence
    by_code = f"/p/{paginated.pk}/?vista=lista&pregunta=P120&buscar=p1&orden=-codigo&corte={last}"
    browsing = f"/p/{paginated.pk}/?vista=arbol&pregunta=P120&pagina=3&corte={last}"
    deep = f"/p/{paginated.pk}/?pregunta=P120&buscar=P120&corte={last}"
    route = f"/p/{project.pk}/"
    call = timeline(project.pk).get(kind="help.request")
    cut = call.sequence
    long = activate(user=admin, question="P" * 2000)
    if not public_only:
        source = submit_source(project_id=long.pk, event_id=long.root_id, contribution_id=uuid4(),
                               citation="F" * 2000, passage="X" * 4000,
                               credit_mode="named", public_credit="Y" * 80)
        scope = dict(user=admin, session_key=manager.session.session_key, source=source)
        draft = preview_follow_up(**scope, status="more_information", expected_revision=0,
                                  message="Hace falta la fecha del anexo.")
        record_follow_up(**scope, ticket=draft["ticket"], private_reason="Falta la fecha en el expediente.")
    # Contrastar en el mismo contador una referencia corta y los tres campos al límite.
    mixed = activate(user=admin, question="¿Qué dos anexos debemos contrastar?")
    decision, *_ = debate(mixed, mixed.root_id, "Comparar los anexos")
    code = "P" + "9" * 127
    split = decide(mixed.pk, mixed.root_id, **decision, children=[
        child("P2", "¿Qué dice el primer anexo?", "Leer el aviso"),
        child(code, "¿Qué dice el segundo anexo?", "Leer la tarifa"),
    ])
    short, wide = split.data["children"]
    submit_source(project_id=mixed.pk, event_id=short["event_id"], contribution_id=uuid4(),
                  citation="Primer anexo")
    submit_source(project_id=mixed.pk, event_id=wide["event_id"], contribution_id=uuid4(),
                  citation="W" * 2000, credit_mode="named", public_credit="Y" * 80)
    decision, *_ = debate(mixed, short["event_id"], "Distinguir las condiciones de uso")
    sub = decide(mixed.pk, short["event_id"], **decision, children=[
        child("P3", "¿Qué horario cubre?", "Precisar el horario"),
        child("P4", "¿Desde cuándo se aplica?", "Revisar la vigencia"),
        child("P5", "¿Cómo se calcula el recargo?", "Comparar recargos"),
    ])
    debate(mixed, sub.data["children"][0]["event_id"], "Precisar el horario")
    with editing(mixed.pk) as locked:
        dispute = append(locked, sub.data["children"][2]["event_id"], kind="trial.result",
                         actor_id="muestra", reason="Dos tarifas incompatibles",
                         data=dict(state="disputed"))
    for locale in ("es", "en"):
        guest = client()
        for label, browser, path in (
            ("Árbol", guest, route), ("Mapa", guest, f"{route}?vista=mapa&pregunta=P17"),
            ("Ramas", guest, f"/p/{mixed.pk}/?pregunta=P3&corte={dispute.sequence}"),
            ("Ruta profunda", guest, deep),
            ("Árbol paginado", guest, browsing),
            ("Árbol provisional", guest, f"/p/{complete.pk}/?pregunta=P31"),
            ("Sin dictamen", guest, f"/p/{complete.pk}/?pregunta=P31&corte={before_verdict.sequence}"),
            ("Síntesis provisional", guest, f"/p/{complete.pk}/?vista=mapa&pregunta=P17"),
            ("Lista", guest, page_two), ("Historial completo", guest, f"{page_two}&historial=todo"),
            ("Lista por código", guest, by_code),
            ("Lista con ayuda", guest, f"{route}?vista=lista&pregunta=P17&ayuda=1&orden=-codigo&corte={cut}"),
            ("Lista sin resultados", guest, f"{route}?vista=lista&pregunta=P23&ayuda=1&estado=confirmed&corte={cut}"),
            ("Historial", guest, f"{route}?pregunta=P23&corte={cut}&estado=help&buscar=Coste"),
            ("Red", guest, f"{route}?vista=red"),
            ("Pregunta larga", guest, f"/p/{long.pk}/?vista=mapa"),
            ("Código largo", guest, f"/p/{mixed.pk}/?vista=lista&pregunta={code}"),
        ):
            page = browser.get(path, HTTP_ACCEPT_LANGUAGE=locale)
            check.assertEqual((page.status_code, page.headers["Content-Language"]), (200, locale))
            yield label, locale, page.content.decode()
        if public_only:
            continue
        for label, browser, path in (
            ("Respuesta a H04", guest, f"{route}ayuda/H04/{call.event_id}/"),
            ("Aporte espontáneo", guest, f"{route}aportar/{project.root_id}/"),
            ("Fuente larga", guest, f"/fuentes/{source.pk}/"),
            ("Fuente con sesión", manager, f"/fuentes/{source.pk}/"),
            ("Acceso", guest, "/entrar/"), ("Acceso con sesión", manager, "/entrar/"),
            ("Nueva investigación", manager, "/nueva/"),
        ):
            page = browser.get(path, HTTP_ACCEPT_LANGUAGE=locale)
            check.assertEqual((page.status_code, page.headers["Content-Language"]), (200, locale))
            yield label, locale, page.content.decode()
        manager.defaults["HTTP_ACCEPT_LANGUAGE"] = locale
        preview = submit(manager, f"/gestion/fuentes/{source.pk}/", dict(
            action="preview", status="unavailable", revision=1, message="Aviso del campus.\n" + "X" * 1900))
        check.assertEqual((preview.status_code, preview.headers["Content-Language"]), (200, locale))
        yield "Vista previa editorial", locale, preview.content.decode()
        submit(guest, "/idioma/", dict(language=locale, next="/entrar/"))
        invalid = submit(guest, f"{route}aportar/{project.root_id}/", dict(
            contribution_id=str(uuid4()), citation="\r\nhttps://campus.example.org/acta.pdf",
            passage="\r\n\r\nFila 17\r\n  Anexo",
            credit_mode="named", public_credit=" "))
        check.assertEqual((invalid.status_code, invalid.headers["Content-Language"]), (400, locale))
        yield "Aporte sin alias", locale, invalid.content.decode()
        invalid = submit(guest, "/entrar/")
        check.assertEqual((invalid.status_code, invalid.headers["Content-Language"]), (200, locale))
        yield "Campos vacíos", locale, invalid.content.decode()

    if public_only:
        return

    # Un turno requiere precisar solo la duración. El enlace de lectura es el mismo.
    url = f"{route}ayuda/H04/{call.event_id}/"
    author = client()
    author.get(url)
    tracking = submit(author, url, dict(
        contribution_id=str(uuid4()), citation="https://campus.example.org/tarifas.pdf#page=17",
        answer_origin="Oficina del campus", answer_issued_on="2030-01-01", answer_validity="2030",
        answer_amount="30", answer_currency="EUR", answer_billing_unit="shift", answer_duration="2",
        answer_billing_rule="Se puede reservar una hora por 15 EUR.", answer_services="Limpieza")).url
    entry = timeline(project.pk).last()
    review = verify(project.pk, "H04", actor_id="Iris", response_sequence=entry.sequence, accepted=False,
                    reason="¿Cuántas horas dura el turno completo?", pending_fields=["duration"], consumers=[])
    for locale in ("es", "en"):
        for label, browser in (("Aclaración de autor", author), ("Aclaración pública", client())):
            page = browser.get(tracking, HTTP_ACCEPT_LANGUAGE=locale)
            check.assertEqual((page.status_code, page.headers["Content-Language"]), (200, locale))
            yield label, locale, page.content.decode()
        author.defaults["HTTP_ACCEPT_LANGUAGE"] = locale
        invalid = submit(author, tracking + "completar/", dict(review=str(review.pk), answer_duration="0"))
        check.assertEqual((invalid.status_code, invalid.headers["Content-Language"]), (400, locale))
        yield "Aclaración inválida", locale, invalid.content.decode()
    data = dict(review=str(review.pk), answer_duration="2,5")
    check.assertEqual(submit(author, tracking + "completar/", data).url, tracking)
    for locale in ("es", "en"):
        yield "Aclaración recibida", locale, author.get(tracking, HTTP_ACCEPT_LANGUAGE=locale).content.decode()

    verify(project.pk, "H04", actor_id="Iris", response_sequence=entry.sequence, accepted=False,
           clarification_sequence=timeline(project.pk).last().sequence, consumers=[],
           reason="Confirma la unidad y, si es por turno, la duración.",
           pending_fields=["billing_unit", "duration"])
    for locale in ("es", "en"):
        for label, browser in (("de autor", author), ("pública", client())):
            page = browser.get(tracking, HTTP_ACCEPT_LANGUAGE=locale)
            check.assertEqual((page.status_code, page.headers["Content-Language"]), (200, locale))
            yield f"Aclaración {label} condicional", locale, page.content.decode()

    # Dos personas abrieron H04. La segunda termina cuando ya se aceptó un aporte.
    quote = submit_source(project_id=project.pk, event_id=call.event_id, contribution_id=uuid4(),
                          citation="https://campus.example.org/cotizacion-2030.pdf",
                          passage="Sala del campus, 01/01/2030. Cotización de ensayo, 15 EUR por hora.")
    values = dict(origin="Oficina del campus", issued_on="2030-01-01", validity="2030",
                  amount="15", currency="EUR", billing_unit="hour", services="Limpieza")
    answer = respond(project.pk, "H04", source_id=quote.pk, answers=values)
    verify(project.pk, "H04", actor_id="Iris", response_sequence=answer.sequence, accepted=True,
           reason="Se comprobó la tarifa por hora.", consumers=["P23", "P31"])
    for locale in ("es", "en"):
        guest = client()
        guest.get("/")
        submit(guest, "/idioma/", dict(language=locale, next="/"))
        late = submit(guest, f"{route}ayuda/H04/{call.event_id}/", dict(
            contribution_id=str(uuid4()), citation="https://campus.example.org/anexos/17.pdf",
            passage="Otra tarifa de ensayo.",
            **{"answer_" + key: value for key, value in values.items()}))
        check.assertEqual((late.status_code, late.headers["Content-Language"]), (400, locale))
        yield "Solicitud cerrada", locale, late.content.decode()

    forms = activate(user=admin, question="¿Cómo organizar las reservas?")
    for case in CASES:
        call = open_call(forms, case)
        uid, _, _, answers, missing, _ = case
        url = f"/p/{forms.pk}/ayuda/{uid}/{call.event_id}/"
        for locale in ("es", "en"):
            guest = client()
            guest.defaults["HTTP_ACCEPT_LANGUAGE"] = locale
            guest.get(url)
            partial = dict(contribution_id=str(uuid4()), citation="https://campus.example.org/registro.pdf",
                           **{"answer_" + name: value for name, value in answers.items() if name != missing})
            invalid = submit(guest, url, partial)
            check.assertEqual((invalid.status_code, invalid.headers["Content-Language"]), (400, locale))
            yield "Corregir " + uid, locale, invalid.content.decode()
            if uid == "H12":
                hourly = dict(partial, citation="", answer_billing_unit="hour", answer_duration="2")
                conflict = submit(guest, url, hourly)
                check.assertEqual((conflict.status_code, conflict.headers["Content-Language"]), (400, locale))
                yield "Corregir tarifa por hora", locale, conflict.content.decode()


    eight, nine = network_sample(project)
    global_view = f"{route}?vista=red&alcance=proyecto&corte={nine}"
    for locale in ("es", "en"):
        for label, path in (("Ocho agentes", f"{route}?vista=red&corte={eight}"),
                            ("Nueve agentes", f"{route}?vista=red&corte={nine}"),
                            ("Red del proyecto", global_view),
                            ("Grupo de Sol", global_view + "&agente=" + agent_mark("demo-A")["key"])):
            page = client().get(path, HTTP_ACCEPT_LANGUAGE=locale)
            check.assertEqual((page.status_code, page.headers["Content-Language"]), (200, locale))
            yield label, locale, page.content.decode()


def samples(directory):
    from django.contrib.auth import get_user_model
    from django.db import transaction
    from servidor.investigacion.acciones import timeline
    from servidor.agentes.canales import public_channel
    from servidor.investigacion.red import agent_mark

    with transaction.atomic():
        yield from navigation_samples()
        transaction.set_rollback(True)
    with redirect_stdout(StringIO()):
        links = dict(populate(directory, participation=True, review=True))
    manager = client()
    manager.force_login(get_user_model().objects.get())
    yield from homepages(manager, "Siete proyectos")
    for locale in ("es", "en"):
        page = client().get("/?tema=espacios", HTTP_ACCEPT_LANGUAGE=locale)
        check.assertEqual((page.status_code, page.headers["Content-Language"]), (200, locale))
        yield "Investigaciones por tema", locale, page.content.decode()
    room = links["mcp"].split("seguimiento/")[0]
    objection = timeline(room.split("/")[2]).get(kind="channel.objection")
    channel = public_channel(objection.project_id, objection.event_id)
    post, = [entry for entry in channel if entry["sequence"] == objection.sequence]
    actor = agent_mark(post["author"]["agent_id"])["key"]
    target, = [entry for entry in channel if entry["sequence"] == post["target_sequence"]]
    pair = actor + "-" + agent_mark(target["author"]["agent_id"])["key"]
    review = agent_mark("Nadir")["key"] + "-" + agent_mark(target["author"]["agent_id"])["key"]
    citation = agent_mark("Nadir")["key"] + "-" + actor
    source = f'/fuentes/{objection.data["source_id"]}/'
    for locale in ("es", "en"):
        for label, path in (("Ficha", room), ("Red de P1", room + "?vista=red"),
                            ("Perfil de Río", room + "?vista=red&agente=" + actor),
                            ("Río y Nube", links["Dictamen simulado · MCP"] + "&vinculo=" + pair),
                            ("Revisión y objeción", links["Dictamen simulado · MCP"] + "&vinculo=" + review),
                            ("Cita de Nadir", links["Dictamen simulado · MCP"] + "&vinculo=" + citation),
                            ("Corrección aceptada", links["P30"]),
                            ("Examen de hipótesis", links["P31 · postura"]),
                            ("Seguimiento de Río", post["tracking_url"]), ("Relevo", links["mcp"]),
                            ("Fuente de Río", source), ("Fuente citada", f"{source}?mensaje={objection.sequence}")):
            page = client().get(path, HTTP_ACCEPT_LANGUAGE=locale)
            check.assertEqual((page.status_code, page.headers["Content-Language"]), (200, locale))
            yield label, locale, page.content.decode()


def public_navigation(directory):
    """Todas las lecturas comparten conexión. Descartar el árbol temporal al terminar."""
    from django.db import transaction
    from pruebas.demo import populate as public_demo
    from servidor.administracion.models import Project

    with transaction.atomic():
        public_demo(directory)
        laboratory = Project.objects.filter(classification__topic_id="metabolomica")
        check.assertEqual(laboratory.count(), 5)
        for index, project in enumerate(laboratory.order_by("-activated_at", "pk"), 1):
            for locale in ("es", "en"):
                page = client().get(f"/p/{project.pk}/", HTTP_ACCEPT_LANGUAGE=locale)
                check.assertEqual((page.status_code, page.headers["Content-Language"]), (200, locale))
                yield f"Ficha del laboratorio {index}", locale, page.content.decode()
        transaction.set_rollback(True)
    with transaction.atomic():
        yield from navigation_samples(public_only=True)
        transaction.set_rollback(True)
    from pruebas.correccion_case import exercise as tariffs
    with redirect_stdout(StringIO()):
        project, _, _ = tariffs(admin=sample_admin(), visible=True)
    for lang in ("es", "en"):
        for step, mode in (("1", "arbol"), ("39", "arbol"), ("43", "arbol"), ("49", "arbol"),
                           ("49", "lista"), ("49", "mapa"), ("49", "red"), ("", "arbol")):
            response = client().get(f"/p/{project.pk}/", dict(pregunta="P31", corte=step, vista=mode),
                                    HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual(response.status_code, 200)
            yield f"Tarifas {step or 'actual'} {mode}", lang, response.content.decode()


def report(directory, *, home_only=False, navigation=False, lot=(1, 1), labels=()):
    all_trees = not home_only and lot == (1, 1) and not labels
    tests = {}
    print("""<!doctype html><html lang="es"><meta charset="utf-8">
<title>La Horda · Prueba de cabecera y controles</title>
<style>
body{background:#101213;color:white;font:16px system-ui}iframe{border:0}
output{display:block;margin:1rem 0}strong{color:#73f5c5}em{color:#ffb3af}
</style>
<h1>La Horda · Cabecera y controles</h1>
<p>Datos ficticios. Usa Tab para inspeccionar el foco. Los envíos están desactivados.</p>
<output>Midiendo…</output>""")
    batches.write_tools(lot, labels)
    if home_only:
        pages = topic_samples(directory)
    elif navigation:
        pages = public_navigation(directory)
    else:
        pages = samples(directory)
    for label, locale, page in batches.subset(pages, lot, labels):
        check_resources(parse_html(page))
        page = re.sub(r'(<input [^>]*name="csrfmiddlewaretoken" value=")[^"]*', r'\1', page)
        page = re.sub(r'(<input [^>]*name="ticket" value=")[^"]*', r'\1muestra', page)
        page = re.sub(r'(<input [^>]*name="activation_id" value=")[^"]*', r'\1muestra', page)
        page = page.replace("<head>", """<head><meta http-equiv="Content-Security-Policy"
            content="default-src 'none'; style-src 'unsafe-inline'; form-action 'none'">""", 1)
        sizes = [(390, 844), (1366, 768)]
        if home_only:
            sizes = [(width, 844) for width in (320, 390, 896, 897, 1366)]
        elif label.startswith("Tarifas "):
            sizes = [(width, 844) for width in (320, 390, 768, 1366)]
        elif label.startswith(("Corregir ", "Aclaración ", "Siete proyectos", "Sin proyectos", "Ficha del laboratorio ",
                               "Referencias completas")) or label in (
                     "Investigaciones por tema", "Lista con ayuda", "Lista sin resultados", "Lista por código",
                     "Árbol", "Mapa", "Lista", "Red", "Historial", "Ramas", "Ruta profunda",
                     "Ocho agentes", "Nueve agentes", "Red del proyecto", "Grupo de Sol",
                     "Ficha", "Red de P1", "Perfil de Río", "Río y Nube", "Seguimiento de Río", "Relevo", "Pregunta larga",
                     "Código largo", "Fuente larga", "Fuente con sesión", "Fuente citada", "Síntesis provisional",
                     "Respuesta a H04", "Solicitud cerrada", "Aporte espontáneo", "Aporte sin alias"):
            sizes.append((320, 768))
        for width, height in sizes:
            title = f"{label} · {locale} · {width} px"
            check.assertNotIn(title, tests)
            tests[title] = dict(js=False)
            print(f'<h2>{title}</h2><iframe sandbox="allow-same-origin" title="{title}" '
                  f'width="{width}" height="{height}" srcdoc="{escape(page)}"></iframe>')
    # Probar el archivo local después de medir la versión sin JS. Los marcos
    # siguen sin ejecutar contenido ni enviar formularios.
    if not home_only and not navigation:
        script = Path(__file__).resolve().parents[1] / "servidor/administracion/templates/portal/aportar.js"
        print("<script>function testContribution(document, window) {", script.read_text(), "}</script>")
    print("""
<script>
addEventListener('load', () => {
  const homeOnly = """ + str(home_only).lower() + """
  const allTrees = """ + str(all_trees).lower() + """
  const result = document.querySelector('output')
  const frames = document.querySelectorAll('iframe')
  const problems = []
  const states = {
    pending: ['[ ]', 'Pendiente', 'Pending', '188, 197, 207', '28, 35, 41'],
    working: ['[~]', 'En investigación', 'Under investigation', '22, 50, 81', '162, 210, 255'],
    debating: ['[*]', 'En deliberación', 'Under discussion', '53, 35, 79', '214, 179, 255'],
    review: ['[?]', 'En revisión', 'Under review', '65, 54, 13', '255, 231, 142'],
    provisional: ['[P]', 'Resultado provisional', 'Provisional result', '59, 41, 31', '255, 189, 136'],
    disputed: ['[!]', 'Controversia científica', 'Scientific dispute', '64, 31, 35', '255, 179, 175'],
    confirmed: ['[+]', 'Resuelta', 'Resolved', '24, 59, 33', '155, 233, 166'],
    blocked: ['[#]', 'Bloqueada', 'Blocked', '65, 73, 80', '244, 247, 246'],
    help: ['[H]', 'Requiere intervención humana', 'Human intervention required', '19, 64, 68', '137, 244, 240']
  }
  const seen = new Set()
  const marks = new Map()
  const agentColors = new Set(), stateColors = new Set()
  let layouts = 0, outlines = 0
  function measure(frame, expect, fail) {
    const doc = frame.contentDocument
    const win = frame.contentWindow
    const root = doc.documentElement
    const style = element => win.getComputedStyle(element)
    const brand = doc.querySelector('header .brand svg')
    const language = doc.querySelector('header .language button')
    const heading = doc.querySelector('h1')
    if (!brand || !language || !heading) throw Error('Falta la cabecera o el título')
    // Sin fragmento de publicación solo se usa el selector general.
    expect(language.checkVisibility() && ![...doc.querySelectorAll('.post-language button')]
      .some(button => button.checkVisibility()), 'Selector de idioma duplicado o ausente')
    if (win.innerWidth !== Number(frame.width)) fail('Ancho incorrecto')
    // Estos marcos no ejecutan los scripts de las fichas. El botón se mide
    // con el portapapeles simulado en pruebas.seguimiento_visual.
    for (const box of doc.querySelectorAll('.copy-link')) {
      const field = box.querySelector('input[type=url]')
      const button = box.querySelector('button')
      const help = box.querySelector('.copy-help')
      if (!field?.readOnly || !field.labels.length || !field.checkVisibility() ||
          !help?.checkVisibility() || field.getAttribute('aria-describedby') !== help.id ||
          !button?.hidden || button.checkVisibility() || box.querySelector('[role=status]')?.textContent !== '')
        fail('Copia manual de la dirección de seguimiento')
    }
    if (win.performance.getEntriesByType('resource').length) fail('Carga de recursos')
    if (style(root).backgroundColor !== 'rgb(9, 11, 12)' ||
        style(language).backgroundColor !== 'rgb(21, 25, 27)' ||
        style(brand).color !== 'rgb(115, 245, 197)') fail('Paleta inesperada')
    const titleSize = parseFloat(style(heading).fontSize)
    const subtitle = doc.querySelector('main h2')
    if (titleSize <= parseFloat(style(root).fontSize) || Number(style(heading).fontWeight) < 700 ||
        (subtitle && titleSize <= parseFloat(style(subtitle).fontSize))) fail('Jerarquía del título')

    const directory = doc.querySelector('.research-index')
    const grid = directory?.querySelector('.project-grid')
    const topics = [...doc.querySelectorAll('.topic-row')]
    if (homeOnly || directory) {
      expect(grid && doc.querySelector('meta[name=viewport]')?.content.includes('width=device-width'),
             'Registro o área visible ausente')
      const emphasis = heading.querySelector('span')
      expect(brand.parentElement.textContent.trim() === 'La Horda' && emphasis &&
             doc.querySelectorAll('.hero .circuit use[href="#agent-node"]').length > 1 &&
             style(emphasis).color === 'rgb(115, 245, 197)', 'Identidad de la portada')
      expect(new Set(topics.map(row => row.querySelector('.topic-card').getAttribute('href'))).size === topics.length &&
             !!topics.length === !!doc.querySelector('.topic-index'), 'Tema repetido o sección vacía')
      const projects = [...doc.querySelectorAll('.project-entry')]
      const names = projects.map(card => card.querySelector('h3 [id^="title-"]').textContent.trim())
      if (/^(Demo pública|Laboratorio) ·/.test(frame.title)) {
        const laboratory = topics[1]
        const label = root.lang === 'es' ? 'Laboratorio de metabolómica no dirigida de bajo costo' :
                                            'Low-cost untargeted metabolomics laboratory'
        expect(laboratory.querySelector('h3').textContent.trim() === label &&
               !doc.querySelector('progress, .directory-help.needed') && !doc.body.textContent.includes('H04'),
               'La demo heredó datos de las salas o perdió el título del laboratorio')
        const scopes = root.lang === 'es' ?
          ['capacidades mínimas', 'instrumentación', 'recursos e infraestructura', 'costos anuales', 'software libre'] :
          ['minimum capabilities', 'instrument options', 'resources and infrastructure', 'annual costs', 'open-source software']
        expect(scopes.every(scope => names.filter(name => name.includes(scope)).length === 1) &&
               names.length === (frame.title.startsWith('Laboratorio') ? 5 : 7), 'Preguntas del laboratorio')
      }
      for (const [index, card] of projects.entries()) {
        const title = card.querySelector('h3 a')
        const ref = card.querySelector('.project-meta [id^="ref-"]')
        const twin = names.some((name, i) => i !== index && name === names[index])
        const scope = card.querySelector('.project-scope')
        expect(!twin || (scope?.checkVisibility() && title.getAttribute('aria-labelledby').includes(scope.id)),
               'Falta el alcance del título repetido')
        expect(ref?.checkVisibility() && ref.parentElement === card.lastElementChild &&
               style(ref).color === 'rgb(176, 188, 188)' &&
               !title.getAttribute('aria-labelledby').includes(ref.id) &&
               title.getAttribute('aria-describedby').includes(ref.id), 'Referencia del proyecto')
      }
      expect(!projects.length === !!doc.querySelector('.empty-projects') &&
             doc.querySelectorAll('.directory-status').length === topics.length + projects.length,
             'Estado vacío o cantidad de indicadores')
      const current = topics.filter(row => row.querySelector('.topic-card[aria-current=true]'))
      const selected = doc.querySelector('.active-topic')
      const labels = grid.querySelectorAll('.project-entry [id^="topic-"]')
      if (selected || !topics.length) expect(!labels.length, 'Etiqueta sin tema o con filtro activo')
      if (/^(Demo pública|Varios temas) ·/.test(frame.title)) {
        expect(labels.length === projects.length, 'Falta el tema en una tarjeta')
      }
      const activeTitle = current[0]?.querySelector('h3')
      expect(current.length === (selected ? 1 : 0) && (!selected ||
             (activeTitle && selected.querySelector('a[href="/#investigaciones"]') &&
              selected.querySelector('strong')?.textContent === activeTitle.textContent &&
              style(activeTitle).textDecorationLine === 'underline')), 'Tema activo o retorno')

      function indicator(card) {
        const box = card.querySelector('.directory-status')
        if (!box) {
          fail('Falta el indicador de una tarjeta')
          return null
        }
        const bar = box.querySelector('progress')
        const help = box.querySelector('.directory-help')
        const title = box.querySelector('strong')?.textContent.trim()
        const unavailable = box.querySelector(':scope>.muted')
        if (unavailable) {
          expect(unavailable.checkVisibility() && !bar && !title && !help &&
                 unavailable.textContent === (root.lang === 'es' ? 'Indicadores no disponibles' : 'Indicators unavailable'),
                 'Aviso ausente o cifras parciales en un estado no disponible')
          return null
        }
        if (bar) {
          const popup = title && box.querySelector('.progress-info').popoverTargetElement
          expect(popup?.textContent.includes(root.lang === 'es' ?
            'Dividimos las preguntas atómicas resueltas entre todas las vigentes y multiplicamos por 100.' :
            'We divide the number of resolved atomic questions by the total number of current atomic questions and multiply by 100.'),
            'Fórmula de avance ausente')
          const percent = Number(title?.replace(' %', '').replace(',', '.'))
          expect(bar.checkVisibility() && bar.hasAttribute('value') && bar.hasAttribute('max') &&
                 bar.getAttribute('aria-label') === (root.lang === 'es' ?
                   'Cobertura de preguntas atómicas' : 'Coverage of atomic questions') &&
                 Math.abs(percent - 100 * bar.value / bar.max) <= 0.050001 &&
                 bar.getAttribute('aria-valuetext') === title &&
                 !title.includes(root.lang === 'es' ? '.' : ','), 'Porcentaje distinto de la cobertura')
        } else {
          expect(title === (root.lang === 'es' ? 'En planificación' : 'In planning'), 'Avance sin hojas')
        }
        const needed = help?.classList.contains('needed')
        const requests = needed ? parseInt(help.textContent.trim(), 10) : 0
        if (requests === 1) expect(help.matches('a[href*="#solicitud-"]'), 'Destino de solicitud única')
        if (requests > 1) expect(help.popoverTargetElement?.querySelectorAll('a').length === requests,
                                 'Listado incompleto de solicitudes')
        expect(help?.checkVisibility() && (needed ? requests > 0 && help.querySelector('svg')?.checkVisibility() &&
               style(help).color === 'rgb(255, 179, 175)' && style(help).backgroundColor === 'rgb(64, 31, 35)' :
               !help.querySelector('svg')), 'Aviso de ayuda o símbolo incorrecto')
        return {solved:bar?.value || 0, total:bar?.max || 0, requests}
      }
      const rows = projects.map(indicator)
      for (const topic of topics) {
        const summary = indicator(topic)
        if (topic === current[0]) {
          expect(rows.length && (rows.includes(null) ? summary === null :
            summary && ['solved', 'total', 'requests'].every(key =>
              summary[key] === rows.reduce((sum, row) => sum + row[key], 0))), 'Agregado del tema activo')
        }
      }
    }

    const modes = doc.querySelector('.modes')
    const mode = doc.querySelector('.project')?.dataset.mode
    function checkMark(alias, group) {
      const circle = group.querySelector('circle')
      const path = group.querySelector('path')
      if (!circle || !path || !path.getTotalLength() || style(circle).fill === 'rgb(115, 245, 197)') {
        fail('Marca ausente o con el color del portal')
        return
      }
      const mark = style(circle).fill + '/' + path.getAttribute('d')
      agentColors.add(style(circle).fill)
      if (marks.has(alias) && marks.get(alias) !== mark) fail('Cambió la marca de ' + alias)
      marks.set(alias, mark)
    }
    if (mode === 'red') {
      const vertices = [...doc.querySelectorAll('.vertex')]
      const arrows = [...doc.querySelectorAll('.bond')]
      const lists = [...doc.querySelectorAll('.roster a, .bonds a')]
      if (frame.title.startsWith('Nueve agentes') || frame.title.startsWith('Red del proyecto')) {
        const cards = [...doc.querySelectorAll('.community')]
        if (cards.length !== 3 || !cards.every(a => a.querySelector('.community-graph circle') &&
            new URLSearchParams(a.search).has('grupo')) || doc.querySelectorAll('.roster a').length !== 9)
          fail('Faltan gráficos de comunidades o agentes')
      } else if (vertices.length + arrows.length !== lists.length || !vertices.length ||
          ![...vertices, ...arrows].every(a => lists.some(b => b.getAttribute('href') === a.getAttribute('href'))))
        fail('Los enlaces del gráfico y las listas difieren')
      if (frame.title.startsWith('Ocho agentes') && vertices.length !== 8) fail('Faltan agentes')
      const labels = vertices.map(a => a.querySelector('text').textContent.trim())
      if (new Set(labels).size !== vertices.length) fail('Rótulos de nodo indistinguibles')
      for (const entry of doc.querySelectorAll('.activity>li')) {
        const proposal = entry.querySelector('a[href^="#propuesta-"]')
        const original = entry.classList.contains('event-accepted') && proposal ?
          doc.querySelector(proposal.hash) : doc.getElementById(entry.id.replace('actividad-', 'publicacion-')) ||
          doc.getElementById(entry.id.replace('actividad-', 'propuesta-')) ||
          doc.getElementById(entry.id.replace('actividad-', 'comentario-'))
        if (!entry.querySelector('time[datetime]')) fail('Falta la fecha de la intervención')
        if (!entry.querySelector('.narrative')?.textContent.trim()) fail('Falta la narración de ' + entry.id)
        for (const link of entry.querySelectorAll('a[href^="#"]')) {
          const targets = doc.querySelectorAll(link.hash)
          if (targets.length !== 1) {
            fail('Destino ausente o duplicado · ' + link.hash)
            continue
          }
          const panel = targets[0].closest('details')
          const open = panel?.open
          if (panel) panel.open = false
          win.location.hash = '#cronologia'
          win.location.hash = link.hash
          if (!targets[0].matches(':target') || !targets[0].checkVisibility())
            fail('El enlace no abre su destino · ' + link.hash)
          if (targets[0].matches('#mensajes > .post')) {
            // Sin JS, el selector de la publicación sustituye al general.
            const visible = [...doc.querySelectorAll('.post-language button')].filter(b => b.checkVisibility())
            expect(!language.checkVisibility() && visible.length === 1, 'Selector de la cita ' + link.hash)
            if (visible.length === 1) {
              const [button] = visible
              const data = new win.FormData(button.form, button)
              expect(data.get('language') === language.value &&
                     data.get('next') === language.form.elements.next.value + link.hash,
                     'Cambio de idioma fuera del corte o de la cita ' + link.hash)
              probeFocus(doc, visible, expect)
            }
          }
          // Volver a la cronología antes de medir los controles generales.
          win.location.hash = '#cronologia'
          if (panel) panel.open = open
        }
        if (entry.classList.contains('event-review')) continue
        const remote = entry.querySelector('.network-question[href^="?"]')
        if (remote) {
          const channel = new URLSearchParams(remote.search)
          if (channel.get('alcance') !== 'proyecto' || !channel.has('corte') ||
              ![...entry.querySelectorAll('a')].some(a => a.search === remote.search &&
                /^#(comentario|propuesta|publicacion)-/.test(a.hash))) fail('Falta el original en otra pregunta')
          continue
        }
        const mark = entry.querySelector('.agent-mark')
        if (!original || !mark || !mark.isEqualNode(original.querySelector('.agent-mark')))
          fail('El original y la cronología difieren · ' + entry.id)
      }
      if (frame.title.startsWith('Corrección aceptada') &&
          (!doc.querySelector('.event-accepted') || !doc.querySelector('.event-corregir') ||
           !doc.querySelector('.round-comments .acceptance'))) fail('Falta la corrección o su aceptación')
      if (frame.title.startsWith('Examen de hipótesis') &&
          doc.querySelectorAll('.activity .argument').length < 4) fail('Falta el recorrido de la hipótesis')
      // Tras recorrer los fragmentos, volver al origen para medir la cabecera.
      win.scrollTo(0, 0)
      for (const vertex of vertices) {
        const name = vertex.getAttribute('aria-label')
        const entry = lists.find(a => a.firstChild.textContent.trim() === name)
        // En proyectos distintos, un mismo alias puede corresponder a otro agente.
        const key = new URLSearchParams(entry.getAttribute('href').split('#')[0]).get('agente')
        checkMark(key, vertex)
        checkMark(key, entry.parentElement.querySelector('.agent-mark'))
      }
      const current = lists.filter(a => a.hasAttribute('aria-current'))
      if (current.length !== Number(!!doc.querySelector('#seleccion-red'))) fail('Selección de red ambigua')
      if (frame.title.startsWith('Revisión y objeción') || frame.title.startsWith('Cita de Nadir')) {
        const review = doc.querySelector('.activity .event-review')
        const objection = doc.querySelector('.activity .event-objection')
        if (!review?.textContent.includes('Nadir') || !objection?.textContent.includes('Río') ||
            !review.querySelector('a[href="#' + objection.id.replace('actividad-', 'publicacion-') + '"]') ||
            !objection.textContent.includes('https://campus.example.org/anexos/turnos-2029.pdf') ||
            doc.querySelector('a[href^="/fuentes/"], a[href*="/seguimiento/"]'))
          fail('Revisión sin objeción citada o con enlaces al presente')
        if (frame.title.startsWith('Cita de Nadir') &&
            (!doc.querySelector('.bond[aria-current] .trace[stroke-dasharray]') ||
             !current[0]?.textContent.includes(root.lang === 'es' ? '1 cita' : '1 citation')))
          fail('La cita parece una respuesta directa')
      }
    }
    if (doc.querySelector('.profile-link')) {
      const key = new URLSearchParams(doc.querySelector('.profile-link').search).get('agente')
      checkMark(key, doc.querySelector('.collaboration aside .agent-mark'))
    }
    if (mode) {
      const present = doc.getElementById('presente')
      const buttons = doc.querySelectorAll('#presente button, .history-note button')
      if (buttons.length !== (doc.querySelector('.history-note') ? 2 : 0))
        fail('Número de retornos incorrecto')
      for (const button of buttons) {
        if (!present || button.form !== present || button.type !== 'submit' || button.disabled ||
            button.textContent !== (root.lang === 'es' ? 'Volver al presente' : 'Return to the present'))
          fail('Botón de retorno incorrecto')
        const fields = new win.FormData(button.form, button)
        if (['corte', 'pagina', 'historial'].some(k => fields.has(k)) ||
            !fields.has('pregunta') || !fields.has('vista')) fail('Destino de retorno incorrecto')
      }
      const browser = doc.querySelector('.browser')
      const badge = doc.querySelector('#ficha .question .history-status')
      const cut = doc.querySelector('#corte').value
      expect(!!badge === !!cut && (!badge || (badge.hash === '#tiempo' &&
             doc.querySelector('#tiempo').matches('.time summary') &&
             badge.textContent.includes(root.lang === 'es' ? 'Historial · Corte '+cut+' · Solo lectura' :
               'History · Snapshot '+cut+' · Read-only'))), 'Corte de la ficha')
      const menu = doc.querySelector('.movements')
      const choices = [...doc.querySelectorAll('#corte option')].map(o => o.value)
        .filter(n => n && (!cut || +n <= +cut)).reverse()
      expect([...menu.querySelectorAll('button')].map(b => b.value).join() === choices.join(),
             'Faltan títulos o se adelanta un cambio')
      for (const button of menu.querySelectorAll('button')) {
        const data = new win.FormData(menu, button)
        expect(data.getAll('corte').join() === button.value && button.firstChild.textContent.startsWith(button.value+' · ') &&
               button.querySelector('time[datetime]') && button.hasAttribute('aria-current') === (button.value === cut),
               'Destino o fecha del movimiento '+button.value)
      }
      expect(!!doc.querySelector('#ficha .question .flag'), 'Falta el estado de la selección')
      for (const item of doc.querySelectorAll('.browser .node, .questions tbody tr'))
        expect(!!item.querySelector('.flag'), 'Pregunta sin estado · ' + item.querySelector('.code').textContent)
      for (const flag of doc.querySelectorAll('.browser .flag, #ficha .flag, .metrics .flag')) {
        const {color, backgroundColor} = style(flag)
        stateColors.add(color)
        stateColors.add(backgroundColor)
        const key = [...flag.classList].find(k => states[k])
        const [symbol, es, en, background, ink] = states[key] || []
        const paired = flag.matches('.browser .flag.review') && flag.parentElement.querySelector('.flag:not(.review,.help)')
        const working = flag.matches('.browser .flag.working') && flag.parentElement.querySelector('.flag.review')
        const label = paired ? (root.lang === 'es' ? 'Resultado en revisión' : 'Result under review') :
          working ? (root.lang === 'es' ? 'Pregunta en investigación' : 'Question under investigation') :
          (root.lang === 'es' ? es : en)
        const icon = flag.querySelector('b')
        expect(icon?.checkVisibility() && icon.textContent === symbol && style(icon).color === color &&
               flag.textContent.trim() === symbol + ' ' + label &&
               backgroundColor === 'rgb(' + background + ')' && color === 'rgb(' + ink + ')',
               'Estado incorrecto · ' + key)
        if (mode === 'arbol' && browser.contains(flag)) seen.add([root.lang, frame.width, key].join(' '))
      }
      const sample = frame.title.split(' · ')[0]
      if (sample.startsWith('Tarifas ')) {
        expect(doc.querySelectorAll('#corte option').length === 22, '21 cortes y el presente')
        if (cut === '49') {
          const link = doc.querySelector('#movimiento a')
          expect(link.hash === '#comparacion' && new URLSearchParams(link.search).get('corte') === '43' &&
                 link.textContent.includes(root.lang === 'es' ? 'Se cuestionó el precio de B' : 'The price of B was challenged'),
                 'Objeción de la reapertura')
          if (mode === 'arbol') {
            const states = [...browser.querySelectorAll('#fila .flag')]
            expect(states.length === 2 && states[0].matches('.working') && states[1].matches('.review'),
                   'P31 debe mostrar los dos estados')
          }
        }
      }
      if (sample.startsWith('Ficha del laboratorio ')) {
        expect(mode === 'ficha' && doc.querySelector('#ficha .indicators').textContent.includes(
                 root.lang === 'es' ? 'En planificación' : 'In planning') &&
               !doc.querySelector('.help-alert, #ayuda, progress') &&
               !/H04|44[.,]4 %|tarifas|campus/i.test(doc.querySelector('main').innerText),
               'La ficha del laboratorio debe seguir en planificación')
      }
      if (sample === 'Árbol' && win.innerWidth <= 390) {
        const top = browser.getBoundingClientRect().top
        const links = [...doc.querySelectorAll('.project-path a, .modes a')]
        expect(top < (win.innerWidth === 390 ? 620 : 750) && links.length === 8 &&
               links.every(a => a.checkVisibility() && a.getBoundingClientRect().bottom <= top) &&
               doc.querySelector('.filters summary').checkVisibility() && doc.querySelector('.time summary').checkVisibility() &&
               doc.querySelector('#corte').value === '', 'Cabecera móvil alta o navegación incompleta')
      }
      if (['Árbol', 'Mapa', 'Lista con ayuda', 'Historial', 'Red'].includes(sample)) {
        const alert = doc.querySelector('.help-alert'), routes = doc.querySelector('.help-routes')
        const affected = alert?.querySelector('strong.help-affected')
        expect(alert?.checkVisibility() && style(alert).color === 'rgb(255, 179, 175)' &&
               affected?.checkVisibility() && style(affected).backgroundColor === 'rgb(255, 144, 139)' &&
               style(affected).color === 'rgb(9, 11, 12)' && routes?.getAttribute('aria-describedby') === affected.id &&
               routes.querySelector('svg')?.checkVisibility() && style(routes).backgroundColor !== style(alert).backgroundColor &&
               routes.hasAttribute('aria-current') === (sample === 'Lista con ayuda') &&
               alert.hash === '#solicitud-H04' && routes?.checkVisibility() && routes.hash === '#explorar' &&
               new URLSearchParams(routes.search).get('estado') === 'help' &&
               alert.textContent.trim() === (root.lang === 'es' ? '1 solicitud de ayuda humana · 4 preguntas afectadas' :
                                               '1 request for human help · 4 affected questions'),
               'Aviso de ayuda, recuento o filtro de rutas incorrecto')
      }
      if (['Mapa', 'Lista con ayuda'].includes(sample)) {
        const ready = doc.querySelector('#ficha .impact-ready'), waiting = doc.querySelector('#ficha .impact-waiting')
        expect(ready?.checkVisibility() && waiting?.checkVisibility() && style(ready).color !== style(waiting).color &&
               ready.nextElementSibling.textContent.includes('P23') && waiting.nextElementSibling.textContent.includes('P31') &&
               waiting.nextElementSibling.querySelector('.still-waiting a')?.textContent.startsWith('P30 ·'),
               'Previsión de P17')
      }
      const provisional = ['Árbol provisional', 'Síntesis provisional'].includes(sample)
      const resolved = provisional || sample === 'Sin dictamen'
      if (resolved || ['Árbol', 'Mapa'].includes(sample)) {
        const progress = doc.querySelector('.metrics progress')
        const parent = [...browser.querySelectorAll('.node')].find(n => n.querySelector('.code').textContent === 'P1')
        expect(progress?.max === 4 && progress.value === (resolved ? 4 : 0), 'Cobertura de P1')
        expect(!!parent && !!parent.querySelector('.flag.provisional') === provisional &&
               !!doc.querySelector('.metrics .flag.provisional') === provisional, 'Dictamen de P1')
      }
      if (mode === 'arbol' || mode === 'lista') {
        const current = browser.querySelectorAll('#fila')
        if (current.length > 1 || (current.length && !current[0].matches('a[aria-current=true]')))
          fail('Destino de la selección ambiguo')
        if (current.length && (!current[0].checkVisibility() ||
            !doc.querySelector('.shortcuts a[href$="#fila"]') ||
            !doc.querySelector('.shortcuts a[href="#explorar"]'))) fail('Falta el regreso a la selección o al selector')
      }
      if (mode === 'lista') {
        const table = browser.querySelector('table')
        const empty = frame.title.startsWith('Lista sin resultados')
        if (empty) {
          if (table || browser.querySelector('.pages') ||
              !browser.textContent.includes(root.lang === 'es' ?
                'No hay preguntas con estos filtros.' : 'No questions match these filters.'))
            fail('Estado vacío incorrecto')
        } else if (!table?.caption || table.tHead?.querySelectorAll('th[scope=col] a').length !== 4 ||
                   table.querySelectorAll('[aria-sort]').length !== 1 || browser.querySelector('.node')) {
          fail('Falta la tabla ordenable')
        }
        if (frame.title.startsWith('Lista con ayuda') &&
            (!table?.querySelector('#fila[aria-current]') || !table.querySelector('th[aria-sort=descending]') ||
             table.querySelectorAll('.flag.help').length !== 1 || !doc.querySelector('.help-filter input').checked ||
             [...table.querySelectorAll('.code')].map(c => c.textContent).join() !== 'P31,P23,P17,P1'))
          fail('Filas, ayuda o selección incorrectas')
        if (frame.title.startsWith('Lista por código')) {
          const jump = doc.querySelector('.explore>.matches a[href$="#fila"]')
          const params = new URLSearchParams(jump?.getAttribute('href').split('#')[0])
          if (!jump?.textContent.includes(root.lang === 'es' ? 'Ir a P1' : 'Go to P1') ||
              params.get('pregunta') !== 'P1' || params.get('buscar') !== 'p1' || !params.has('corte') ||
              params.get('orden') !== '-codigo' || table.querySelector('#fila .code')?.textContent !== 'P120' ||
              table.querySelector('tbody tr:last-child .code')?.textContent !== 'P1')
            fail('Salto por código incorrecto')
        }
      }
      if (mode === 'arbol') {
        const first = browser.querySelector('.node')
        if (first?.querySelector('.code').textContent !== 'P1' ||
            parseFloat(style(first.querySelector('strong')).fontSize) <=
            parseFloat(style(browser.querySelector('.twigs strong')).fontSize))
          fail('Falta jerarquía en la raíz')
        for (const branch of browser.querySelectorAll('details.branch')) {
          const content = branch.querySelector(':scope > .twigs')
          const toggle = branch.querySelector('summary')
          if (!branch.open || !content.checkVisibility()) fail('Ruta de la selección cerrada')
          toggle.click()
          if (branch.open || content.checkVisibility()) fail('La rama no se pliega')
          toggle.click()
          if (!branch.open || !content.checkVisibility()) fail('La rama no se abre')
        }
        const deep = frame.title.startsWith('Ruta profunda')
        const browsing = frame.title.startsWith('Árbol paginado')
        if (deep && [...browser.querySelectorAll('.code')].map(c => c.textContent).join() !== 'P1,P2,P7,P29,P120')
          fail('Ruta de P120 incompleta')
        const expected = deep || browsing ? {P1:[51,91],P2:[15,35],P7:[3,7],P29:[0,4]} :
          frame.title.startsWith('Ramas') ? {} : sample.startsWith('Tarifas ') ?
          {P1:[cut === '39' ? 1 : 0,1]} : {P1:[resolved ? 4 : 0,4]}
        if (browsing) {
          Object.assign(expected, {P6:[0,16],P25:[0,4],P26:[0,4],P27:[0,4],P28:[0,4]})
          const jumps = [...doc.querySelectorAll('.pages a[href$="#fila"],.shortcuts a[href$="#fila"]')]
          const target = jumps[0]?.getAttribute('href')
          const params = new URLSearchParams(target?.split('#')[0])
          if (browser.querySelector('#fila .code')?.textContent !== 'P120' ||
              jumps.length !== 3 || jumps.some(a => a.getAttribute('href') !== target) ||
              params.get('pregunta') !== 'P120' || !params.has('corte') || params.has('pagina'))
            fail('El regreso a P120 no recupera su página')
        }
        const bars = browser.querySelectorAll('progress')
        if (bars.length !== Object.keys(expected).length) fail('Cantidad de barras incorrecta')
        for (const bar of bars) {
          const code = bar.closest('.node').querySelector('.code').textContent
          if (!bar.getAttribute('aria-label').endsWith(code) ||
              bar.value !== expected[code]?.[0] || bar.max !== expected[code]?.[1])
            fail('Cobertura incorrecta · ' + code)
        }
      }
      const channel = doc.getElementById('canal')
      const debate = doc.getElementById('debate')
      if (channel.checkVisibility() !== ['arbol', 'ficha', 'lista'].includes(mode) ||
          (debate && debate.checkVisibility() !== ['arbol', 'ficha'].includes(mode)) ||
          !!doc.querySelector('.network') !== (mode === 'red'))
        fail('Contenido inicial incorrecto en ' + mode)
      for (const link of doc.querySelectorAll('.project a[href^="#"]')) {
        if (!doc.getElementById(link.hash.slice(1))) fail('Destino ausente · ' + link.hash)
      }
    }
    const requests = doc.querySelectorAll('#ayuda article')
    const correction = frame.title.startsWith('Corregir ')
    const response = frame.title.startsWith('Respuesta a H04') || correction
    if (doc.querySelectorAll('.request-message').length !== requests.length + Number(response))
      fail('Cantidad incorrecta de avisos de ayuda')
    for (const message of doc.querySelectorAll('.request-message h3')) {
      const icon = message.querySelector('svg')
      if (!icon?.checkVisibility() || !icon.querySelector('path')?.getTotalLength() ||
          style(message).color !== 'rgb(255, 136, 133)' || style(icon).stroke !== style(message).color ||
          !message.textContent.trim().startsWith(root.lang === 'es' ?
            'Necesitamos que un investigador humano aporte ' : 'We need a human researcher to provide '))
        fail('Falta el aviso rojo con símbolo y texto')
    }
    for (const link of doc.querySelectorAll('.request-link')) {
      if (style(link).color !== 'rgb(255, 144, 139)' || !doc.querySelector(link.hash)?.matches('#ayuda article'))
        fail('Aviso sin color o sin destino propio')
    }
    for (const card of requests) {
      const branches = card.querySelectorAll('.request-impact li')
      if (branches.length !== 2) fail('Faltan ramas de la solicitud compartida')
      for (const row of branches) {
        const flag = row.querySelector('.flag.blocked')
        if (!flag?.checkVisibility() || style(flag).backgroundColor !== 'rgb(65, 73, 80)' ||
            flag.textContent.trim() !== (root.lang === 'es' ? '[#] Bloqueada' : '[#] Blocked') ||
            !row.querySelector('.forecast')?.checkVisibility()) fail('Estado o previsión de rama incorrectos')
      }
      const buttons = card.querySelectorAll('.button')
      if (buttons.length !== (doc.querySelector('.history-note') ? 0 : 1))
        fail('Número incorrecto de acciones de apoyo')
      for (const button of buttons) {
        if (button.textContent !== (root.lang === 'es' ? 'APOYAR' : 'HELP') ||
            style(button).backgroundColor !== 'rgb(115, 245, 197)' || style(button).color !== 'rgb(9, 11, 12)')
          fail('Texto o contraste del botón de apoyo')
      }
    }
    if (frame.title.startsWith('Solicitud cerrada')) {
      const copy = doc.querySelector('.closed-draft')
      if (!copy || language.form !== copy || copy.querySelectorAll('textarea[readonly]').length !== 9 ||
          new win.FormData(copy).get('answer_billing_unit') !== 'hour' ||
          copy.querySelector('button, [name=contribution_id]') || doc.querySelector('.request-message'))
        fail('Se ofrece publicar de nuevo o se pierde la copia del borrador')
    }
    const contribution = doc.querySelector('.contribution form')
    if (contribution) {
      const draft = new win.FormData(contribution, language)
      const publish = new win.FormData(contribution, contribution.querySelector('button[type=submit]'))
      const implicit = [...contribution.elements].find(item => item.type === 'submit')
      if (response) {
        const inputs = [...contribution.querySelectorAll('[name^=answer_]')]
        if (!inputs.length || !doc.querySelector('.answer-example dd')?.checkVisibility() ||
            inputs.some(input => !input.labels.length ||
              draft.get(input.name) !== publish.get(input.name))) fail('Datos o ejemplo de la solicitud')
        if (correction) {
          const fields = contribution.querySelectorAll('[aria-invalid=true]')
          const links = doc.querySelectorAll('#contribution-error a')
          const expected = frame.title.startsWith('Corregir tarifa por hora') ? 3 : 1
          if (fields.length !== expected || links.length !== expected || draft.get('retry') !== '1')
            fail('El aviso no reúne todos los campos pendientes')
          fields.forEach((field, index) => {
            const hints = field.getAttribute('aria-describedby').split(' ').map(id => doc.getElementById(id))
            if (!hints.every(hint => hint?.checkVisibility()) || links[index]?.hash !== '#' + field.id)
              fail('El aviso no identifica el campo pendiente · ' + field.id)
          })
        }
      }
      if (!implicit || implicit.formNoValidate || new win.FormData(contribution, implicit).has('language'))
        fail('Intro en el alias cambiaría de idioma')
      if (language.form !== contribution || !language.formNoValidate ||
          draft.get('language') !== (root.lang === 'es' ? 'en' : 'es') || publish.has('language') ||
          !draft.get('contribution_id') || draft.get('contribution_id') !== publish.get('contribution_id'))
        fail('El selector de idioma no conserva el borrador o se confunde con la publicación')
      const invalid = frame.title.startsWith('Aporte sin alias')
      if (draft.get('credit_mode') !== (invalid ? 'named' : 'anonymous') ||
          (invalid && (!doc.querySelector('#public_credit[aria-invalid=true]') ||
           !doc.querySelector('#contribution-error[role=alert]') || draft.get('retry') !== '1' ||
           draft.get('citation') !== '\\nhttps://campus.example.org/acta.pdf' ||
           draft.get('passage') !== '\\n\\nFila 17\\n  Anexo')))
        fail('Reconocimiento o error del aporte incorrecto')
      const name = contribution.querySelector('#public_credit')
      const namedNote = contribution.querySelector('.publish-named')
      const anonymousNote = contribution.querySelector('.publish-anonymous')
      for (const option of contribution.querySelectorAll('input[name=credit_mode]')) {
        option.labels[0].click()
        const named = option.value === 'named'
        if (name.checkVisibility() !== named || namedNote.checkVisibility() !== named ||
            anonymousNote.checkVisibility() === named) fail('Nombre o aviso de publicación incoherente')
      }
      contribution.reset()
      doc.activeElement.blur()
      win.scrollTo(0, 0)
      if (name.checkVisibility() !== invalid) fail('Visibilidad inicial del alias')
      const consent = contribution.elements.monthly_report
      const email = contribution.elements.report_email
      if (consent.checked || email.checkVisibility()) fail('El informe mensual no es voluntario')
      consent.click()
      if (!email.checkVisibility() || !email.labels[0].checkVisibility()) fail('Falta el correo privado')
      // En el primer paso sin scripts se enfoca Aplicar unidad. Tras aplicarla se mide el importe.
      const unit = contribution.querySelector('[name=answer_billing_unit]')
      if (unit && !draft.has('answer_billing_unit')) {
        for (const field of contribution.querySelectorAll('[data-session-field] textarea')) {
          field.focus()
          if (!field.disabled || field.checkVisibility() || draft.has(field.name) || doc.activeElement === field)
            fail('Hay un campo de turno activo antes de aplicar la unidad')
        }
        unit.labels[0].click()
        if (!contribution.elements.select_unit.checkVisibility() || contribution.elements.answer_amount.checkVisibility())
          fail('El cambio de unidad sin scripts no protege el importe')
      }
      doc.activeElement.blur()
      win.scrollTo(0, 0)
      if (response && doc.querySelector('.form-jump')?.checkVisibility() !== (win.innerWidth <= 850))
        fail('Acceso al formulario en móvil')
      if ([...contribution.querySelectorAll('fieldset label')].some(label =>
          label.checkVisibility() && label.getBoundingClientRect().height < 44))
        fail('Etiqueta de reconocimiento demasiado pequeña')
    }
    if (frame.title.startsWith('Aclaración ')) {
      const form = doc.querySelector('#clarification')
      const invalid = frame.title.startsWith('Aclaración inválida')
      const author = frame.title.startsWith('Aclaración de autor') || invalid
      const answered = frame.title.startsWith('Aclaración recibida')
      const conditional = frame.title.includes(' condicional')
      const progress = doc.querySelectorAll('.source-progress [aria-current=step]')
      if (Boolean(form) !== author || doc.querySelectorAll('#share').length !== 1 || !doc.querySelector('#share')?.readOnly ||
          doc.querySelector('#share').value.includes('completar') ||
          progress.length !== 1 || doc.querySelectorAll('.source-log time').length !== (conditional ? 4 : answered ? 3 : 2))
        fail('Acceso, historial o etapa de aclaración incorrectos')
      if (conditional && !doc.querySelector('.source-next .muted')?.checkVisibility())
        fail('Falta la condición de cobro por turno')
      if (form) {
        const button = form.querySelector('button')
        if (conditional) {
          const choices = [...form.querySelectorAll('input[type=radio][name=answer_billing_unit]')]
          if (choices.map(c => c.value).join() !== 'hour,shift' || choices.some(c => !c.required || c.checked))
            fail('La unidad debe ofrecer hora y turno sin elegir por el autor')
          for (const choice of choices) {
            choice.labels[0].click()
            if (new win.FormData(form).getAll(choice.name).join() !== choice.value)
              fail('Selección de unidad ambigua')
          }
        }
        const draft = new win.FormData(form, language)
        const fields = [...draft.keys()].filter(k => k.startsWith('answer_'))
        const expected = conditional ? 'answer_billing_unit,answer_duration' : 'answer_duration'
        if (language.form !== form || !language.formNoValidate || fields.join() !== expected ||
            form.elements.answer_duration.required === conditional ||
            !draft.get('review') || draft.get('answer_duration') !== (invalid ? '0' : '') ||
            button.textContent !== (root.lang === 'es' ? 'COMPLETAR MI APORTE' : 'COMPLETE MY CONTRIBUTION') ||
            !form.querySelector('label[for=answer_duration]')?.checkVisibility() ||
            invalid !== Boolean(form.querySelector('#error_duration[role=alert]')))
          fail('Campo pendiente, aviso o acción de aclaración incorrectos')
        form.reset()
      }
    }
    const editorial = doc.querySelector('#editorial')
    if (editorial) {
      const states = [...editorial.querySelectorAll('input[name=status]')]
      const expected = ['examining', 'more_information', 'referred', 'unavailable']
      const values = () => new win.FormData(editorial).getAll('status')
      const details = editorial.closest('details')
      if (!details || details.open || values().length || editorial.querySelector('[name=private_reason]') ||
          states.length !== expected.length || new win.FormData(editorial).get('action') !== 'preview' ||
          new win.FormData(editorial).get('revision') !== '1' ||
          states[1].labels[0].textContent.trim() !== (root.lang === 'es' ? 'Hace falta una aclaración' : 'Clarification needed') ||
          doc.querySelector('.source-status h2').textContent !==
            (root.lang === 'es' ? 'Necesitamos una aclaración' : 'We need a clarification'))
        fail('Opciones editoriales o valor inicial incorrectos')
      details.querySelector('summary').click()
      for (const [index, state] of states.entries()) {
        state.labels[0].click()
        if (values().join() !== expected[index]) fail('Estado editorial incorrecto · ' + state.value)
      }
      editorial.reset()
      details.open = false
      // Pulsar la etiqueta lleva el foco y el desplazamiento a la última opción.
      doc.activeElement.blur()
      win.scrollTo(0, 0)
    }
    if (frame.title.startsWith('Vista previa editorial')) {
      const confirmation = doc.querySelector('#confirm-editorial')
      if (editorial || !confirmation?.querySelector('[name=private_reason][required]') ||
          !new win.FormData(confirmation).get('ticket') ||
          doc.querySelector('.source-preview .source-message')?.textContent !== 'Aviso del campus.\\n' + 'X'.repeat(1900) ||
          doc.querySelector('#preview-heading')?.textContent !==
            (root.lang === 'es' ? 'Vista previa del mensaje público' : 'Public message preview'))
        fail('Mensaje o confirmación editorial incorrectos')
    }
    const panels = [...doc.querySelectorAll(
      '.time, .filters, .project-entry details, .project-reference, .sources, .discussion, .original, .profiles details, ' +
      '.source-exception, .answer-example')]
    const wasOpen = panels.map(panel => panel.open)
    const circuit = doc.querySelector('.hero svg')
    const controls = [...doc.querySelectorAll(`header a, header button, .topic-index a, .research-index a, .project-tracking summary,
      .directory-progress .progress-info, button.directory-help,
      .login :is(input:not([type=hidden]), button, a), .project>.tools a, .project-reference summary, .original summary,
      .metrics a, .dependency-impact a, .pages a, .scale a, .tree-info a, .explore>.hint>a, .shortcuts a, .matches a,
      .request-link, .request-card a, .closed-draft textarea, .response-alert a,
      .sources summary, .sources a, .discussion>summary, .event-links a, .source-back,
      .filters summary, .network-return, .network-author, .network-question, .network-pages a, .community,
      .period :is(button,select), .roster a, .bonds a, .network .jump, .reply a, .profiles summary,
      .profiles h3 a, #seleccion-red .link, .activity .instant, .profile-link,
      .contribution :is(input:not([type=hidden]), textarea, button, a),
      .source-record :is(input[type=radio], textarea, select, button), .copy-link input, .source-exception summary, .source-confirm a,
      .explore>.tools :is(summary, button, select, a), .history-note :is(button,a), .history-status,
      .search :is(input[type=search], select, button, input[type=checkbox]), .branch .node, .browser>.node,
      .questions a, .browser>p:not(.tree-info) a, .answer-example summary`)]
      .filter(control => !control.closest('.directory-popup, .post-language') &&
        !control.matches('[data-session-field][hidden] textarea:disabled') &&
        (!control.matches('#public_credit, .form-jump, .copy-link .button, [name=select_unit], #answer_amount') ||
         control.checkVisibility()))
    for (const size of [100, 150, 200]) {
      root.style.fontSize = size + '%'
      for (const open of panels.length ? [false, true] : [false]) {
        layouts++
        const problem = text => fail(size + '% · ' + (open ? 'abierto' : 'cerrado') + ' · ' + text)
        for (const panel of panels) {
          if (panel.open !== open) panel.querySelector('summary').click()
          if (panel.open !== open) problem('No cambia al pulsar el resumen')
        }
        if (grid) {
          for (const button of doc.querySelectorAll('.progress-info, button.directory-help')) {
            button.click()
            const popup = button.popoverTargetElement
            const rect = popup.getBoundingClientRect()
            expect(popup.matches(':popover-open') && popup.scrollWidth <= popup.clientWidth + 1 &&
                   rect.left >= 0 && rect.top >= 0 && rect.right <= root.clientWidth + 1 &&
                   rect.bottom <= win.innerHeight + 1, 'Ayuda emergente recortada')
            const close = popup.querySelector('button')
            expect(close.offsetWidth >= 44 && close.offsetHeight >= 44, 'Botón de cierre demasiado pequeño')
            close.click()
            expect(!popup.matches(':popover-open'), 'No se cierra la ayuda')
          }
          const art = circuit?.getBoundingClientRect()
          const copy = heading.parentElement.getBoundingClientRect()
          if (!art || art.width < 150 || art.height < 80 ||
              (copy.right > art.left && copy.bottom > art.top)) problem('Ilustración ausente o superpuesta')
          const bounds = grid.getBoundingClientRect()
          const question = grid.querySelector('.project-entry')
          if (topics.length && question) {
            const width = question.getBoundingClientRect().width
            expect(parseFloat(style(topics[0].querySelector('h3')).fontSize) >
                   parseFloat(style(question.querySelector('h3')).fontSize), 'Jerarquía de tema y pregunta')
            if (win.innerWidth <= 390) expect(Math.abs(width - bounds.width) <= 1, 'Pregunta estrecha en móvil')
            if (win.innerWidth >= 896 && size === 100) expect(width < bounds.width / 2, 'Pregunta a ancho completo')
          }
          for (const label of grid.querySelectorAll('.project-entry [id^="topic-"]')) {
            const card = label.closest('.project-entry'), title = card.querySelector('h3 a')
            const rect = label.getBoundingClientRect(), area = card.getBoundingClientRect()
            const link = title.getBoundingClientRect(), status = card.querySelector('.directory-status').getBoundingClientRect()
            expect(label.checkVisibility() && rect.height > 0 && rect.height <= 2 * parseFloat(style(label).lineHeight) + 1 &&
                   rect.left >= area.left && rect.right <= area.right && rect.bottom <= link.top + 1 &&
                   title.getAttribute('aria-describedby').split(' ').includes(label.id), 'Tema de la pregunta')
            expect(link.bottom <= status.top + 1 && status.bottom <= area.bottom,
                   'El avance y la ayuda deben quedar debajo de la pregunta y dentro de la tarjeta')
          }
          const compact = win.matchMedia('(max-width:56rem)').matches
          const beside = (a, b) => a.right <= b.left && Math.min(a.bottom, b.bottom) > Math.max(a.top, b.top)
          for (const item of doc.querySelectorAll('.directory-status, .directory-help, .directory-progress')) {
            expect(item.scrollWidth <= item.clientWidth + 1, 'Indicador recortado al ' + size + '%')
          }
          let previous = art?.bottom
          for (const topic of topics) {
            const card = topic.getBoundingClientRect()
            expect(Math.abs(card.left - bounds.left) < 1 && Math.abs(card.right - bounds.right) < 1 &&
                   card.top >= previous && card.bottom <= bounds.top, 'Anchura o posición del tema')
            previous = card.bottom
            const mark = topic.querySelector('.topic-mark')
            const title = topic.querySelector('h3')
            const arrow = topic.querySelector('.arrow')?.getBoundingClientRect()
            const status = topic.querySelector('.directory-status')?.getBoundingClientRect()
            const name = title?.getBoundingClientRect()
            expect(mark && name && arrow && status && name.width > 0 && title.scrollWidth <= title.clientWidth + 1 &&
                   style(mark).color === 'rgb(115, 245, 197)' && beside(mark.getBoundingClientRect(), name) &&
                   (compact ? beside(name, arrow) && status.top >= Math.max(name.bottom, arrow.bottom) &&
                              status.left <= mark.getBoundingClientRect().left + 1 && status.right >= arrow.right - 1 :
                              beside(name, status) && beside(status, arrow)),
                   'Distribución de la tarjeta al ' + size + '%')
          }
          if (frame.title.startsWith('Investigaciones por tema') &&
              (!doc.querySelector('.topic-card[aria-current=true]') ||
               !doc.querySelector('.active-topic a[href="/#investigaciones"]'))) problem('Filtro sin retorno')
        }
        if (root.scrollWidth > root.clientWidth) problem('Desborde horizontal')
        for (const row of doc.querySelectorAll('.questions tr')) {
          if (row.cells.length !== 4 || row.scrollWidth > row.clientWidth + 1)
            problem('Anchura de la fila de preguntas')
          for (const cell of row.cells) {
            if (!cell.checkVisibility() || cell.scrollWidth > cell.clientWidth + 1)
              problem('Celda oculta o recortada · ' + cell.textContent.trim().slice(0, 20))
          }
        }
        for (const summary of doc.querySelectorAll('.branch>summary')) {
          const toggle = win.getComputedStyle(summary, '::before')
          if (parseFloat(toggle.width) < 44 || parseFloat(toggle.height) < 44 ||
              summary.scrollWidth > summary.clientWidth + 1) problem('Control de rama recortado')
          const branch = summary.parentElement
          const child = summary.nextElementSibling.firstElementChild
          if (child.getBoundingClientRect().left - branch.getBoundingClientRect().left < 8) {
            const code = summary.querySelector('.code').textContent
            const parent = child.querySelector('.tree-parent')
            if (!parent?.checkVisibility() ||
                parent.textContent !== (root.lang === 'es' ? 'Forma parte de ' : 'Part of ') + code)
              problem('No se distingue la rama de ' + code)
          }
        }
        if (modes) {
          const rect = modes.getBoundingClientRect()
          if (Math.abs(rect.left + rect.right - root.clientWidth) > 2) problem('Selector descentrado')
          for (const link of modes.querySelectorAll('a')) {
            const range = doc.createRange()
            range.selectNodeContents(link)
            if (range.getClientRects().length > 1) problem('Nombre partido · ' + link.textContent)
          }
        }
        const sources = doc.querySelector('.sources')
        if (sources) {
          const links = [...sources.querySelectorAll('a')]
          if (Number(sources.querySelector('summary .tag').textContent) !== links.length ||
              links.some(a => a.checkVisibility() !== open))
            problem('El contador y los enlaces visibles no coinciden')
          if (open) {
            const citations = links.map(a => a.querySelector('strong').getBoundingClientRect())
            if (citations.some((rect, i) => rect.width < links[i].clientWidth / 2 ||
                Math.abs(rect.left - citations[0].left) > 1 || Math.abs(rect.right - citations[0].right) > 1))
              problem('Referencias estrechas o desalineadas')
          }
        }
        // Cada fila ocupa el ancho disponible y solo deja la separación declarada.
        for (const group of doc.querySelectorAll(
            '.metrics, .research, .context, .indicators, .tracking-data, .tracking-data dl, .sources[open] a, ' +
            '.source-record, .source-field, .source-status, .source-options')) {
          const css = style(group)
          const bounds = group.getBoundingClientRect()
          const left = bounds.left + parseFloat(css.paddingLeft) + parseFloat(css.borderLeftWidth)
          const right = bounds.right - parseFloat(css.paddingRight) - parseFloat(css.borderRightWidth)
          const children = [...group.children]
          const first = children[0].getBoundingClientRect()
          const end = children.at(-1)
          const last = end.getBoundingClientRect()
          // La pregunta de origen conserva el ancho de lectura de los párrafos (66ch).
          const limit = end.matches('#original .source-field > p') ? parseFloat(style(end).maxWidth) : NaN
          const expectedRight = Number.isFinite(limit) ? Math.min(right, last.left + limit) : right
          if (Math.abs(first.left - left) > 1 || Math.abs(last.right - expectedRight) > 1)
            problem('Ancho incompleto · ' + group.className)
          let previous
          for (const child of children) {
            const rect = child.getBoundingClientRect()
            if (child.scrollWidth > child.clientWidth + 1) problem('Desborde interno · ' + group.className)
            if (previous) {
              const stacked = rect.left <= previous.left + 1
              const space = stacked ? rect.top - previous.bottom : rect.left - previous.right
              const gap = parseFloat(stacked ? css.rowGap : css.columnGap) || 0
              if (Math.abs(space - gap) > 1)
                problem('Solapamiento o hueco · ' + group.className)
            }
            previous = rect
          }
        }
        const boxes = []
        for (const control of controls) {
          if (control.matches('.source-exception form *')) {
            if (control.checkVisibility() !== open) problem('Visibilidad de la intervención excepcional')
            if (!open) continue
          }
          if (!open && control.matches('.discussion .reply a, .discussion .network-return')) {
            if (control.checkVisibility()) problem('Enlace visible con el debate cerrado')
            continue
          }
          if (!open && control.matches('.time form *, .filters form *, .project-tracking a, .sources a')) continue
          const target = ['radio', 'checkbox'].includes(control.type) ? control.labels[0] : control
          // Cada movimiento se comprueba en el área visible de su propio desplazamiento.
          const menu = target.closest('.movements')
          if (menu) menu.scrollTop += target.getBoundingClientRect().top - menu.getBoundingClientRect().top - 8
          const rect = target.getBoundingClientRect()
          const name = control.name || control.textContent.trim().slice(0, 24)
          if (rect.width < 44 || rect.height < 44 || rect.left < 6 || rect.right > root.clientWidth - 6)
            problem('Tamaño o espacio de foco de ' + name)
          if (boxes.some(b => Math.min(b.right, rect.right) - Math.max(b.left, rect.left) > 0.01 &&
                              Math.min(b.bottom, rect.bottom) - Math.max(b.top, rect.top) > 0.01))
            problem('Solapamiento de ' + name)
          if (menu) {
            const before = target.previousElementSibling
            if (target.scrollWidth > target.clientWidth + 1 ||
                (before?.matches('button') && before.getBoundingClientRect().bottom > rect.top + .1))
              problem('Título de movimiento recortado o superpuesto')
            if (target === menu.lastElementChild) boxes.push(menu.getBoundingClientRect())
          } else boxes.push(rect)
          // Un contenedor superpuesto también puede interceptar el puntero.
          const x = rect.left + rect.width / 2
          const y = rect.top + rect.height / 2
          win.scrollTo(0, y - win.innerHeight / 2)
          if (!target.contains(doc.elementFromPoint(x, y - win.scrollY))) problem('Control cubierto · ' + name)
          win.scrollTo(0, 0)
          if (control.tagName === 'SELECT') {
            // Cada opción debe caber al seleccionarla, incluso la fecha o el estado más largo.
            const measure = doc.createElement('span')
            const css = style(control)
            measure.style.cssText = 'position:fixed;white-space:nowrap'
            measure.style.font = css.font
            doc.body.append(measure)
            const available = control.clientWidth - parseFloat(css.paddingLeft) - parseFloat(css.paddingRight)
            for (const option of control.options) {
              measure.textContent = option.textContent
              if (measure.getBoundingClientRect().width + 16 > available) {
                problem('Posible recorte de ' + name + ' · ' + option.textContent)
                break
              }
            }
            measure.remove()
          }
        }
      }
    }
    root.style.removeProperty('font-size')

    // Al terminar las mediciones, los paneles siguen abiertos. El resumen
    // de la rama contiene el enlace, pero tiene su propia parada de teclado.
    const focusable = [...controls, ...doc.querySelectorAll('.branch>summary, .pair-selector :is(select,button)')]
    probeFocus(doc, focusable, expect)
    outlines += focusable.length
    panels.forEach((panel, i) => { panel.open = wasOpen[i] })
    if (contribution) {
      contribution.reset()
      testContribution(doc, win)
      const data = () => new win.FormData(contribution)
      for (const mode of ['named', 'anonymous']) {
        contribution.querySelector('[name=credit_mode][value=' + mode + ']').click()
        if (data().has('public_credit') !== (mode === 'named')) fail('Se envía el alias sin elegirlo')
      }
      if (response) {
        const example = doc.querySelector('.answer-example')
        const mobile = win.innerWidth <= 850
        if (contribution.contains(example) !== mobile || example.open === mobile)
          fail('Ubicación o despliegue del ejemplo en móvil')
        if (!example.open) example.querySelector('summary').click()
        if (!example.querySelector('dd').checkVisibility()) fail('El ejemplo no se abre junto al formulario')
        example.open = !mobile
      }
      const price = contribution.querySelector('[data-price]')
      if (price) {
        const select = unit => contribution.querySelector('[name=answer_billing_unit][value=' + unit + ']').click()
        const fields = [...contribution.querySelectorAll('[data-session-field] textarea')]
        const sample = doc.querySelector('.answer-example dd[data-hour]')
        const spanish = root.lang === 'es'
        select('shift')
        if (fields.length !== 2 || fields.some(field => !field.required || !field.checkVisibility()) ||
            price.textContent !== (spanish ? 'Precio por turno' : 'Price per session'))
          fail('Faltan las condiciones del turno o su precio')
        const values = ['2,5', 'Se paga el turno completo.']
        fields.forEach((field, i) => { field.value = values[i] })
        select('hour')
        if (fields.some(field => field.checkVisibility() || data().has(field.name)) ||
            sample.textContent !== (spanish ? 'Hora' : 'Hour') ||
            price.textContent !== (spanish ? 'Precio por hora' : 'Hourly price'))
          fail('El cobro por hora conserva campos o un ejemplo de turno')
        select('shift')
        if (fields.some((field, i) => data().get(field.name) !== values[i]) ||
            sample.textContent !== (spanish ? 'Turno' : 'Session')) fail('Se pierde el borrador del turno')
      }
      contribution.reset()
      contribution.dispatchEvent(new win.Event('change'))
      doc.activeElement.blur()
      win.scrollTo(0, 0)
    }
  }
  const results = []
  for (const frame of frames) {
    const start = problems.length
    let count = 0
    const fail = message => problems.push(frame.title + ' · ' + message)
    const expect = (ok, message) => {
      count++
      if (!ok) fail(message)
    }
    try {
      measure(frame, expect, fail)
    } catch (error) {
      fail(String(error))
    }
    results.push({title:frame.title, count, errors:problems.slice(start)})
  }
  const beforeCoverage = problems.length
  if (allTrees) for (const lang of ['es', 'en']) for (const width of [390, 1366]) for (const key of Object.keys(states)) {
    if (!seen.has([lang, width, key].join(' '))) problems.push('Falta el estado ' + [lang, width, key].join(' '))
  }
  for (const color of agentColors) {
    if (stateColors.has(color)) problems.push('Color de agente idéntico al de un estado · ' + color)
  }
  results.at(-1).errors.push(...problems.slice(beforeCoverage))
  for (const row of results) emit(row.title, row.count, row.errors)
  const status = document.createElement(problems.length ? 'em' : 'strong')
  status.textContent = frames.length + ' vistas · ' + layouts + ' distribuciones · ' +
    outlines + ' contornos simulados · ' + problems.length + ' problemas' +
    (allTrees || homeOnly ? '' : ' · sin comprobación global de estados')
  result.replaceChildren(status)
  for (const problem of problems) result.append(document.createElement('br'), problem)
})
</script></html>""")
    if home_only and lot == (1, 1) and not labels:
        check.assertEqual(len(tests), 9 * 2 * 5)
    return tests


if __name__ == "__main__":
    parser = ArgumentParser()
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--portada", action="store_true", help="Comprobar solo la vista 01 en Firefox local")
    scope.add_argument("--navegacion", action="store_true", help="Solo el explorador público de la vista 02")
    batches.options(parser)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="la-horda-identidad-") as directory:
        root = Path(directory)
        setup(root)
        batches.run(lambda: report(root, home_only=args.portada, navigation=args.navegacion,
                                    lot=args.lote, labels=args.labels),
                    automatic=args.portada or args.firefox)
