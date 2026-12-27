"""Particiones estables de los informes locales. Cada caso conserva idiomas y tamaños."""

from argparse import ArgumentTypeError
from contextlib import redirect_stdout
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from zlib import crc32


def batch(value):
    try:
        part, total = map(int, value.split("/"))
    except ValueError:
        raise ArgumentTypeError("Usa k/n, por ejemplo 2/4.") from None
    if not 1 <= part <= total:
        raise ArgumentTypeError("El lote debe cumplir 1 ≤ k ≤ n.")
    return part, total


def options(parser, *, modes=False):
    parser.add_argument("--lote", type=batch, default=(1, 1), metavar="k/n",
                        help="Repartir por CRC32 de la etiqueta. Se empieza en 1.")
    parser.add_argument("--modo" if modes else "--vista", action="append", default=[], dest="labels",
                        help="Modo exacto (repetible)" if modes else "Prefijo de la vista (repetible)")
    parser.add_argument("--firefox", action="store_true", help="Comprobar el informe en Firefox local")


def subset(rows, lot, labels, *, modes=False):
    part, total = lot
    found = set()
    included = False
    for row in rows:
        name = row[1 if modes else 0]
        matches = {label for label in labels if (name == label if modes else name.startswith(label))}
        found.update(matches)
        if (labels and not matches) or crc32(name.encode("utf-8")) % total != part - 1:
            continue
        included = True
        yield row
    missing = set(labels) - found
    if missing:
        raise SystemExit("Sin coincidencias para " + ", ".join(sorted(missing)))
    if not included:
        raise SystemExit(f"El lote {part}/{total} no contiene casos con esta selección.")


def write_tools(lot, labels):
    from pruebas.formularios_visual import MARK

    scope = " · ".join([f"Lote {lot[0]}/{lot[1]}", *labels])
    print(f"<p>{escape(scope)}</p>")
    script = Path(__file__).with_name("foco_visual.js").read_text(encoding="utf-8")
    print("<script>", f"const marker = '{MARK}'", script, "</script>", sep="\n")


def run(render, *, automatic):
    if not automatic:
        render()
        return
    from pruebas.formularios_visual import firefox

    with TemporaryDirectory(prefix="la-horda-visual-") as scratch:
        root = Path(scratch)
        path = root / "informe.html"
        with path.open("w", encoding="utf-8") as output, redirect_stdout(output):
            tests = render()
        firefox(root, path, tests)
