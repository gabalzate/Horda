"""S1: comparar los enlaces públicos antes y después de clasificar un proyecto."""
from pathlib import Path
import sys

from pruebas.temas_case import (block, check, check_card_topic, client, elements, href,
                               one, setup, topic_row, unclassified_projects, visit)


def exercise():
    from servidor.administracion.proyectos import assign_topic

    admin, *projects = unclassified_projects()
    for mixed in (False, True):
        if mixed:
            assign_topic(user=admin, projects=projects[:1], code="salas", title="Salas", title_en="Rooms")
        expected = projects[int(mixed):]
        for lang, label in (("es", "Sin investigación general asignada"), ("en", "No general research assigned")):
            guest = client()
            guest.defaults["HTTP_ACCEPT_LANGUAGE"] = lang
            listing = visit(guest, "/")
            row = topic_row(listing, "_sin-asignar")
            check.assertEqual(one(row, "h3", lang=lang).children, [label])
            for project in expected:
                check_card_topic(listing, project, label, lang)
            page = visit(guest, href(block(row, "topic-card")))
            check.assertEqual(one(block(page, "active-topic"), "strong", lang=lang).children, [label])
            check.assertIn(f"{len(expected)} " + ("en total" if lang == "es" else "total"), block(page, "research-index"))
            grid = block(page, "project-grid")
            check.assertCountEqual([href(one(one(card, "h3"), "a")) for card in elements(grid, "li", **{"class": "project-entry"})],
                                   [f"/p/{project.pk}/" for project in expected])


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise()
