"""La Horda · Recorrido de regresión de la séptima jornada, sin servidor.

.venv/bin/python -B -m pruebas.revision_septima --firefox > /tmp/la-horda-07.html
"""
from argparse import ArgumentParser
from collections import Counter
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from shutil import copyfile
import sys
from tempfile import TemporaryDirectory

from django.db import connection
from django.test.html import parse_html

from pruebas import (
    consumo_visual, gestion_ayuda_visual, nueva_visual, observatorio_visual, panel_visual,
    pausas_visual, revision_publica_case, salas, segundo_ciclo_case, valoracion_case,
)
from pruebas.aviso_publico_case import editorial_tracking
from pruebas.comunidades_case import connect_groups, network_project, network_sample
from pruebas.idioma_case import elements, language_destination
from pruebas.paginacion_case import href, one
from pruebas.portal_case import check, client, setup
from pruebas.revision_publica import VIEWS, gallery, verify
from pruebas.revision_publica_case import read


def collect(root):
    """Cada ensayo parte de la misma migración vacía, en su propio directorio."""
    setup(root)
    connection.close()
    schema = root / "history.db"
    views, pages = {}, {}

    def isolated(name, generate, *args):
        # Hay casos que reconectan o confirman transacciones duraderas.
        # Una transacción exterior no los aislaría.
        folder = root / name
        folder.mkdir(mode=0o700)
        connection.settings_dict["NAME"] = copyfile(schema, folder / "history.db")
        try:
            return generate(*args)
        finally:
            connection.close()
            connection.settings_dict["NAME"] = schema

    def add(key, title, anchor, samples, phase):
        check.assertNotIn(key, views)
        views[key] = title, anchor
        for lang in ("es", "en"):
            pages[key, lang] = samples[phase, lang]

    def public():
        samples = revision_publica_case.exercise(root / "public")
        for number, (title, anchor) in enumerate(VIEWS, 1):
            add(f"{number:02}", title, anchor, samples, number)
        base = language_destination(parse_html(samples[12, "es"])).split("ediciones/")[0]
        for key, title, anchor, path in (
            ("13", "Borrador tras la reapertura", "", "borrador/"),
            ("14", "Historial de P30 · #49", "movimiento", "?vista=arbol&pregunta=P30&corte=49"),
        ):
            pair = {(key, lang): html for lang, _, html in read(base + path)}
            add(key, title, anchor, pair, key)
        project, _ = network_project()
        network_sample(project)
        cut = connect_groups(project)
        path = f"/p/{project.pk}/?vista=red&pregunta=P1&alcance=proyecto&corte={cut}"
        pair = {("map", lang): html for lang, _, html in read(path)}
        add("02b", "Conexiones entre grupos", "grupos-red", pair, "map")

    def room():
        from django.contrib.auth import get_user_model

        links = dict(salas.populate(root / "room", participation=True, review=True))
        for key, title, anchor, name in (
            ("15", "Relevo de Atlas a Sol", "entregas", "mcp"),
            ("16", "Dictamen simulado de P1", "cronologia", "Dictamen simulado · MCP"),
        ):
            pair = {(key, lang): html for lang, _, html in read(links[name])}
            add(key, title, anchor, pair, key)
        manager, admin = client(), get_user_model().objects.get()
        manager.force_login(admin)
        control = "/gestion" + links["mcp"].split("seguimiento/")[0]
        space = {}
        for lang in ("es", "en"):
            response = manager.get(control, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual(response.status_code, 200)
            space["mcp", lang] = response.content.decode()
        add("21", "Infraestructura de la sala MCP", "infraestructura", space, "mcp")
        _, responses = editorial_tracking(manager, admin)
        for lang in ("es", "en"):
            for phase in ("vacio", "motivo"):
                doc = parse_html(responses[phase, lang].content.decode())
                alert = one(doc, "p", role="alert", id="private-error")
                check.assertTrue(alert.children)
                check.assertFalse(one(doc, "textarea", name="private_reason").children)
            for phase in ("lectura", "caducada"):
                doc = parse_html(responses[phase, lang].content.decode())
                for field in ("private_reason", "reason_error", "ticket"):
                    check.assertFalse(any(elements(doc, name=field)))
        add("26", "Aviso editorial público", "estado",
            {k: response.content.decode() for k, response in responses.items()}, "lectura")

    def publications():
        from pruebas.portal_case import administrator

        _, admin = administrator()

        def capture(phase, path):
            if phase in ("reopen", "skills"):
                # Seguir la evaluación citada, incluso cuando ya existe otra vigente.
                pages_for_grade = {}
                for lang, article, _ in read(path):
                    credits = one(article, id="revisiones")
                    link, = [href(a) for a in elements(credits, "a") if "#evaluacion-" in href(a)]
                    response = client().get(link, HTTP_ACCEPT_LANGUAGE=lang)
                    check.assertEqual(response.status_code, 200)
                    html = response.content.decode()
                    cited = link.split("#")[1]
                    one(parse_html(html), id=cited)
                    pages_for_grade[phase, lang] = html
                if phase == "reopen":
                    add("27", "Impacto de Vega · #49", "impacto", pages_for_grade, phase)
                else:
                    add("27b", "Evaluación citada tras reevaluar", cited, pages_for_grade, phase)
            elif phase in ("previous", "revised", "after"):
                key, title, anchor = {
                    "previous": ("12b", "Edición 1.0 al publicarse la 1.1", "aviso-tarifa"),
                    "revised": ("28", "Edición 1.1 · Dictamen #69 y publicación #74", ""),
                    "after": ("28b", "Edición 1.1 tras perder vigencia", "tras-publicarse"),
                }[phase]
                pair = {(key, lang): html for lang, _, html in read(path)}
                add(key, title, anchor, pair, key)

        valoracion_case.exercise(admin, capture=capture)
        segundo_ciclo_case.exercise(admin, capture=capture)

    isolated("public", public)
    isolated("room", room)
    home = isolated("panel", panel_visual.samples, root / "panel")
    add("17", "Acceso administrativo", "", home, "login")
    add("18", "Inicio de administración", "", home, "decision")
    add("18b", "Ontología compartida", "concepto", home, "ontology-atomic")
    add("19", "Nueva investigación", "", isolated("new", nueva_visual.samples), "empty")
    activity = isolated("activity", observatorio_visual.samples)
    add("20", "Actividad antes de validar H04 · #46", "observatorio", activity, "open")
    add("20b", "Actividad tras validar H04 · #49", "observatorio", activity, "accepted")
    usage = isolated("usage", consumo_visual.samples)
    add("22", "Fondo y participación externa", "fondo", usage, "mixed")
    add("22b", "Fondo vencido", "fondo", usage, "expired")
    add("23", "Reanudación del proyecto", "pauses", isolated("pause", pausas_visual.samples), "reanudada")
    add("24", "Gestión de H04", "ayuda-H04", isolated("help", gestion_ayuda_visual.samples), "aclaracion")
    # La vista 25 revierte siete aclaraciones, un permiso y seis anexos cruzados.
    # Las dos lecturas de cada anexo deben rechazar el mismo movimiento.
    with check.assertLogs("servidor.investigacion.ayuda", level="WARNING") as rejected:
        review = isolated("review", gestion_ayuda_visual.private_samples)
    clarification = "Aclaración sin correspondencia con su revisión (%s)"
    grant = "Ampliación sin correspondencia con su dictamen (%s)"
    proof = "Anexo sin intervención correspondiente (%s)"
    check.assertEqual(Counter(record.msg for record in rejected.records), {clarification: 7, grant: 2, proof: 12})
    corrections = {record.args[0] for record in rejected.records if record.msg == clarification}
    permissions = {record.args[0] for record in rejected.records if record.msg == grant}
    proofs = Counter(record.args[0] for record in rejected.records if record.msg == proof)
    check.assertCountEqual(proofs.values(), [2] * 6)
    check.assertTrue((corrections | permissions).isdisjoint(proofs))
    check.assertEqual((len(corrections), len(permissions)), (7, 1))
    check.assertTrue(corrections.isdisjoint(permissions))
    add("25", "Validación privada", "ayuda-H997", review, "prueba")
    isolated("editions", publications)
    check.assertEqual({key[:2] for key in views}, {f"{n:02}" for n in range(1, 29)})
    return dict(sorted(views.items())), pages


if __name__ == "__main__":
    parser = ArgumentParser(description="La Horda · Séptima jornada · Vistas de lectura 01–28")
    parser.add_argument("--firefox", action="store_true", help="Comprobar la copia local en cuatro anchos")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="la-horda-07-") as directory:
        root = Path(directory)
        with redirect_stdout(StringIO()):
            views, pages = collect(root)
        with redirect_stdout(StringIO()) as output:
            gallery("Séptima jornada", views, pages)
        if args.firefox:
            verify(root, output.getvalue(), len(views))
        sys.stdout.write(output.getvalue())
