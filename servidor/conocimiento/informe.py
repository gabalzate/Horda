"""Páginas PDF de la muestra de La Horda. Sin ejecutables, enlaces activos ni ficheros auxiliares."""
from textwrap import wrap


# Altura mínima de la línea base del cuerpo de texto en la presentación 3.
# Una ficha que cabía antes de T045 conserva sus bytes exactos.
_LOWEST_LINE = 92
_MAX_PAGES = 20


class NeedsRenderer(ValueError):
    """El texto o el formato histórico requieren el generador alternativo."""


def _literal(value):
    return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def pdf(doc, title, sections):
    """Componer la ficha A4 con un apartado por afirmación y el enlace citable.

    Si los respaldos de las afirmaciones no caben en la primera página, el
    texto continúa en páginas siguientes en lugar de recortarse.
    """
    ink, teal, paper = "0.075 0.16 0.23", "0.02 0.38 0.36", "1 1 1"
    pages = [[]]

    def rectangle(x, y, width, height, color):
        pages[-1].append(f"{color} rg {x} {y} {width} {height} re f")

    def label(x, y, value, *, size=11, face="F1", color=ink):
        pages[-1].append(f"BT {color} rg /{face} {size} Tf {x} {y} Td ({_literal(value)}) Tj ET")

    def footer():
        label(42, 51, "RUTA DE LA EDICIÓN EN ESTA INSTANCIA", size=9, face="F2", color=teal)
        label(42, 33, doc["url"], size=7, face="F3")

    def room(y, needed):
        """Abrir otra página si la línea quedaría bajo el margen inferior."""
        if doc.get("presentation") != 3 or y - needed >= _LOWEST_LINE:
            return y
        footer()
        if len(pages) >= _MAX_PAGES:
            raise ValueError("El contenido excede las páginas de ensayo")
        pages.append([])
        label(42, 806, title, face="F2", size=12, color=teal)
        return 771

    rectangle(0, 704, 595, 138, ink)
    rectangle(0, 704, 9, 138, "0.21 0.80 0.65")
    label(42, 806, title, face="F2", size=12, color=paper)
    label(445, 806, "ENSAYO LOCAL", size=10, face="F2", color="0.50 0.91 0.78")
    heading, paragraphs = sections[0]
    label(42, 767, heading, face="F2", size=25, color=paper)
    label(42, 741, paragraphs[0], size=10, color=paper)
    label(42, 721, paragraphs[1], face="F2", size=11, color="0.50 0.91 0.78")
    y = 671
    claims, credits = len(doc["claims"]), len(sections) - 1
    for number, (heading, body) in enumerate(sections[1:], 1):
        # El título no queda separado de su primera línea.
        y = room(y, 23)
        label(42, y, f"{number:02}", size=10, face="F2", color=teal)
        label(73, y, heading, size=14, face="F2")
        y -= 23
        for index, paragraph in enumerate(body):
            formula = number <= claims and index == 0
            for line in wrap(paragraph, width=47 if number == credits else 89, break_on_hyphens=False):
                y = room(y, 0)
                label(73, y, line, size=12 if formula else 10.5,
                      face="F2" if formula else "F1", color=teal if formula else ink)
                y -= 17
        rectangle(42, y + 2, 510, 1, "0.81 0.87 0.87")
        y -= 30
    if y < 45:
        raise NeedsRenderer("El contenido excede la página de ensayo")
    footer()
    # Completar la paginación antes de elegir generador. Un crédito Unicode
    # al principio tampoco puede ocultar que se superó el máximo de páginas.
    if any(not command.isprintable() for page in pages for command in page):
        raise NeedsRenderer("Texto no imprimible")
    try:
        streams = [("\n".join(page) + "\n").encode("cp1252") for page in pages]
    except UnicodeEncodeError as error:
        raise NeedsRenderer("Texto fuera del repertorio del PDF local") from error
    # Una sola página conserva la numeración original: 3 página, 4 contenido, 5-7 fuentes.
    numbers = [3] + [8 + 2 * index for index in range(len(streams) - 1)]
    kids = " ".join(f"{number} 0 R" for number in numbers)
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: f"<< /Type /Pages /Kids [{kids}] /Count {len(streams)} >>".encode(),
    }
    for number, content in zip(numbers, streams):
        objects[number] = (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {number + 1} 0 R "
                           "/Resources << /Font << /F1 5 0 R /F2 6 0 R /F3 7 0 R >> >> >>").encode()
        objects[number + 1] = f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"endstream"
    for number, font in enumerate(("Helvetica", "Helvetica-Bold", "Courier"), 5):
        objects[number] = f"<< /Type /Font /Subtype /Type1 /BaseFont /{font} /Encoding /WinAnsiEncoding >>".encode()
    result = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for index in range(1, len(objects) + 1):
        offsets.append(len(result))
        result.extend(f"{index} 0 obj\n".encode() + objects[index] + b"\nendobj\n")
    start, size = len(result), len(objects) + 1
    result.extend(f"xref\n0 {size}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        result.extend(f"{offset:010d} 00000 n \n".encode())
    result.extend(f"trailer\n<< /Root 1 0 R /Size {size} >>\nstartxref\n{start}\n%%EOF\n".encode())
    return bytes(result)
