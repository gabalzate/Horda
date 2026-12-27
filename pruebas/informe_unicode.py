"""Renderizador y lectura local de los PDF de la edición ficticia."""
from html import escape
from pathlib import Path
import re
import subprocess


def renderer():
    for path in (Path("/usr/bin/weasyprint"), Path.home() / ".local/bin/weasyprint"):
        if path.is_file():
            return path
    return None


def reader():
    path = Path("/usr/bin/pdftotext")
    return path if path.is_file() else None


def local_text(binary):
    """Extraer los flujos de texto de las páginas que genera informe.pdf."""
    error = "Lectura imposible del PDF local"
    count = re.search(rb"/Type /Pages /Kids \[[0-9 R]+\] /Count ([0-9]+) >>", binary)
    if not (binary.startswith(b"%PDF-1.4\n") and binary.endswith(b"%%EOF\n") and count):
        raise ValueError(error)
    refs = re.findall(rb"/Type /Page /Parent 2 0 R /MediaBox \[0 0 595 842\] /Contents ([0-9]+) 0 R", binary)
    if not refs or len(set(refs)) != len(refs) or len(refs) != int(count[1]):
        raise ValueError(error)
    pages = []
    for ref in refs:
        stream = re.search(rb"\n" + ref + rb" 0 obj\n<< /Length ([0-9]+) >>\nstream\n", binary)
        if not stream:
            raise ValueError(error)
        content = binary[stream.end():stream.end() + int(stream[1])]
        if not content or not binary.startswith(b"endstream\nendobj\n", stream.end() + len(content)):
            raise ValueError(error)
        pages.append(content)
    lines = []
    for line in b"".join(pages).splitlines():
        if line.endswith(b" re f"):
            continue
        label = re.fullmatch(rb"BT [\d. ]+ rg /F[123] [\d.]+ Tf \d+ \d+ Td "
                             rb"\(((?:[^()\\]|\\[()\\])+)\) Tj ET", line)
        if not label or not label[1].strip():
            raise ValueError(error)
        lines.append(re.sub(rb"\\([()\\])", rb"\1", label[1]))
    if not lines:
        raise ValueError(error)
    try:
        return b" ".join(lines).decode("cp1252").encode()
    except UnicodeDecodeError as exc:
        raise ValueError(error) from exc


def pdf_text(binary):
    """Texto corrido para comparar contenido con cualquiera de los dos lectores."""
    program = reader()
    if not program:
        return b" ".join(local_text(binary).split())
    result = subprocess.run([str(program), "-", "-"], input=binary,
                            capture_output=True, check=True, timeout=10)
    if not result.stdout.strip():
        raise ValueError("Lectura imposible del PDF sin texto")
    return b" ".join(result.stdout.split())


def render_pdf(doc, sections):
    program = renderer()
    if not program:
        raise ValueError("Hace falta WeasyPrint para este crédito. La edición queda pendiente.")
    # Solo HTML de la plantilla con texto escapado. No se incorporan recursos externos.
    html = ["""<!doctype html><html lang="es"><meta charset="utf-8">
    <style>
      @page { size: A4; margin: 16mm 18mm }
      body { font: 10pt "Noto Sans", sans-serif; color: #152e40; overflow-wrap: anywhere }
      h1 { background: #102938; color: white; padding: 16pt; font-size: 19pt }
      h2 { color: #07665b; font-size: 13pt; margin: 13pt 0 6pt; break-after: avoid }
      p { margin: 3pt 0; white-space: pre-wrap }
      small { display: block; margin-top: 16pt; font-size: 7pt }
    </style><body>""", f'<h1>La Horda · Edición {escape(doc["version"])}</h1>']
    for heading, paragraphs in sections:
        html.append(f"<h2>{escape(heading)}</h2>")
        html.extend(f"<p>{escape(paragraph)}</p>" for paragraph in paragraphs)
    html.append(f'<small>{escape(doc["url"])}</small></body></html>')
    process = subprocess.run([str(program), "-", "-"], input="".join(html).encode(),
                             capture_output=True, timeout=20)
    if process.returncode or b"missing glyph" in process.stderr.lower():
        raise ValueError("No se pudo representar el crédito en el PDF de ensayo")
    return process.stdout
