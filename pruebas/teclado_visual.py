"""Vistas 01–03 con teclado de Firefox y respuestas locales de Django.

.venv/bin/python -B -m pruebas.teclado_visual

Requiere Node, playwright-core y su Firefox ya instalados. NODE_PATH y
FIREFOX_BIN permiten indicar instalaciones locales. Sin servidor ni descargas.
"""

from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import urljoin

from django.test.html import parse_html

from pruebas.canal_visual import samples as channel_samples
from pruebas.salas import sample
from pruebas.formularios_visual import POLICY
from pruebas.idioma_case import check_resources, language_destination, switch_language
from pruebas.paginacion_case import href, one, query, switch
from pruebas.portal_case import check, client, setup
from pruebas.round_case import check_pair, sample_admin, three_proposals


def pages(root):
    from pruebas.comunidades_case import connect_groups, network_sample
    from pruebas.objeciones_case import example
    from pruebas.salas import conversation
    from servidor.administracion.proyectos import activate, assign_topic
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.ayuda import request_help
    from servidor.investigacion.estructura import decide
    from servidor.investigacion.rondas import discuss, reveal

    admin = sample_admin()
    project = sample(admin, waiting=True)
    assign_topic(user=admin, projects=[project], code="salas", title="Salas", title_en="Rooms")
    path = f"/p/{project.pk}/"
    cut = timeline(project.pk).get(kind="help.request").sequence
    tree = f"{path}?vista=arbol&pregunta=P17&corte={cut}"
    filtered = tree + "&buscar=p17&estado=working&ayuda=1"
    debate = activate(user=admin, question="¿Cómo calcular el coste?")
    args = debate.pk, debate.root_id
    a, b, c = [item.sequence for item in three_proposals(debate)]
    reveal(*args, actor_id="equipo", reason="Comparar los tres enfoques")
    comment = discuss(*args, actor_id="Vega", target=b, action="ampliar",
                      comment="Indicar el periodo", evidence="Boletín")
    pair = f"/p/{debate.pk}/?pregunta=P1&corte={comment.sequence}"
    choice = decide(*args, actor_id="equipo", selected=c, scope="Un turno de ensayo",
                    closure_criteria=["Comparar la duración del turno."], reason="Comprobar el coste por hora.",
                    dissent=["Falta la duración del turno."],
                    assessment=dict(bounded=True, independent_check=True, little_gain=True))

    def save(name, lang, html):
        document = parse_html(html)
        check_resources(document)
        html = re.sub(r'<input [^>]*name="csrfmiddlewaretoken"[^>]*>', '', html)
        (root / f"{name}-{lang}.html").write_text(html.replace("<head>", "<head>" + POLICY, 1),
                                                  encoding="utf-8")
        return document

    for lang, other in (("es", "en"), ("en", "es")):
        guest = client()

        def read(name, path):
            response = guest.get(path, HTTP_ACCEPT_LANGUAGE=lang)
            check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, lang))
            return save(name, lang, response.content.decode())

        home = read("portada", "/")
        topic = href(one(home, "a", **{"class": "topic-card"}))
        selected = read("tema", topic)
        check.assertEqual(href(one(selected, "a", id=f"project-{project.pk}")), path)
        doc = read("arbol", tree)
        check.assertEqual(query(language_destination(doc)), query(tree))
        matches = read("filtro", filtered)
        check.assertEqual(query(language_destination(matches)), query(filtered))
        check.assertIn("P17", one(matches, id="fila", **{"aria-current": "true"}))
        check.assertIn("P17 · v1", one(matches, id="ficha"))
        diagram = read("mapa", urljoin(path, switch(doc, "mapa")))
        check.assertEqual(query(language_destination(diagram)), dict(query(tree), vista=["mapa"]))
        translated = parse_html(switch_language(guest, matches, other))
        check.assertEqual(query(language_destination(translated)), query(filtered))
        check.assertIn("¿Cuál es la tarifa por hora?", one(translated, id="ficha"))

        guest = client()
        read("debate", pair + f"&primera={a}&segunda={b}")
        read("decision", f"/p/{debate.pk}/?pregunta=P1&corte={choice.sequence}&primera={a}&segunda={b}")
        result = read("par", pair + f"&primera={c}&segunda={a}")
        check_pair(result, c, a)
        translated = parse_html(switch_language(guest, result, other))
        check.assertEqual(language_destination(result), language_destination(translated))
        check_pair(translated, c, a)
        check.assertIn("P1 · v1", one(translated, id="titulo-debate"))

    request_help(project.pk, project.root_id, actor_id="Sol", request_id="H05", category="datos",
                 public=True, attempts="Catálogo anterior", need="una tarifa vigente.",
                 action="Citar el documento.", responsible="Equipo")
    for lang in ("es", "en"):
        response = client().get("/", HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(response.status_code, 200)
        save("solicitudes", lang, response.content.decode())
    conversation(project)
    network_sample(project)
    connected = connect_groups(project)
    start = timeline(project.pk, event_id=project.root_id).get(kind="round.reveal").sequence
    for lang in ("es", "en"):
        response = client().get(path, dict(vista="red", alcance="proyecto", pregunta="P23",
                                          corte=connected, desde=start, buscar="P"), HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(response.status_code, 200)
        save("grupos", lang, response.content.decode())
    for lang, mode, html, _ in channel_samples():
        if mode == "foco":
            save("canal", lang, html)
    combined, ids = example()
    left, right = ids["pair"]
    for lang in ("es", "en"):
        response = client().get(f"/p/{combined.pk}/", dict(pregunta="P1", corte=ids["published"],
                                primera=left, segunda=right), HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(response.status_code, 200)
        save("sintesis", lang, response.content.decode())


if __name__ == "__main__":
    with TemporaryDirectory(prefix="la-horda-teclado-") as directory:
        root = Path(directory)
        setup(root)
        pages(root)
        result = subprocess.run(["node", str(Path(__file__).with_suffix(".js")), str(root)], timeout=100)
        raise SystemExit(result.returncode)
