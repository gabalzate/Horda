"""Revisión opcional de T019 mediante el cliente local de Antigravity."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from herramientas import jornada as shift

FOLDER = shift.BASE / "gemini"
REVIEWS = [
    ("Acceso y autoría", ("5.2.1", "7.1.1", "9.6.4", "13.2"),
     "Dos personas escogen el mismo alias y hay dos plazas de réplica en P30. "
     "Distingue las entidades, qué acredita la clave y qué cambia al retirar "
     "el crédito personal. Detecta formas de atribuir por error una reserva."),
    ("Entrega interrumpida", ("11.2", "14.4", "7.10.1"),
     "Revisa el caso en que se pierde el primer comprobante tras guardar la "
     "entrega. Diferencia reenvío, cálculo nuevo y corrección del resultado. "
     "Busca un caso que duplique el consumo y otro que lo oculte."),
    ("Prueba del manual externo", ("7.2", "14.1", "15.4"),
     "Desde la perspectiva de un participante que recibe solo la URL del "
     "manual, encuentra los tres vacíos más graves sobre compatibilidad, "
     "actualización y retirada del consentimiento. Propón ejemplos de "
     "aceptación contrastables sin asignar capacidades inexistentes."),
]
DENY = ["read_file(*)", "write_file(*)", "command(*)", "read_url(*)", "execute_url(*)", "mcp(*)"]


def status():
    if FOLDER.is_dir() and not FOLDER.is_symlink():
        count = len(list(FOLDER.glob("??.md")))
        used = len(list(FOLDER.glob("??.intento")))
        running = "activo" if shift.active("gemini") else "inactivo"
        if running == "activo" and (shift.BASE / "continuacion/gemini/estado.json").is_file():
            running = "en continuación"
        last = shift.read_json(FOLDER / "estado.json").get("estado", "Sin iniciar")
        print(f"gemini    {count:2}/3 · {running} · cola inicial · {used} intentos · {last}")


def review(prompt, end, cutoff, *, pass_fds=()):
    # Proporcionar únicamente los apartados aprobados, sin acceso al repositorio.
    command = ["agy", "--mode", "plan", "--sandbox", "--disable-slash-commands",
               "--settings", json.dumps({"permissions": {"deny": DENY}}),
               "--print-timeout", "8m", "--output-format", "json", "--print", prompt]
    limit = min(cutoff, time.monotonic() + 480)
    with tempfile.TemporaryDirectory(prefix="revision-kit-") as folder:
        shift.remaining(end, cutoff)
        proc = subprocess.Popen(command, cwd=folder, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                start_new_session=True, pass_fds=pass_fds)
        try:
            while True:
                delay = shift.remaining(end, cutoff)
                if time.monotonic() >= limit:
                    raise shift.Halt("Tiempo de revisión agotado")
                try:
                    data, _ = proc.communicate(timeout=min(1, delay))
                    break
                except subprocess.TimeoutExpired:
                    continue
        except BaseException:
            shift.terminate(proc)
            raise
    if proc.returncode:
        raise shift.Halt(f"Antigravity terminó con código {proc.returncode}. Revisa sesión y cuota.")
    result = json.loads(data)
    if not isinstance(result, dict) or result.get("status") != "SUCCESS":
        raise shift.Halt("Antigravity no completó la revisión")
    body = result.get("response")
    if not isinstance(body, str) or not body.strip():
        raise shift.Halt("Respuesta vacía")
    usage = result.get("usage") or {}
    if not isinstance(usage, dict):
        raise shift.Halt("El cliente devolvió contadores inválidos")
    return body.strip(), {k: v for k, v in usage.items() if k.endswith("_tokens") and isinstance(v, int)}


def main(argv):
    parser = argparse.ArgumentParser(prog="./equipo gemini", description=__doc__)
    parser.add_argument("--ver", action="store_true", help="mostrar los tres encargos sin iniciarlos")
    args = parser.parse_args(argv)
    if args.ver:
        for title, refs, brief in REVIEWS:
            print(f"{title} · {', '.join(refs)}\n{brief}\n")
        return 0
    os.chdir(shift.ROOT)
    shift.ensure_local()
    meta = shift.read_json(shift.META)
    if not meta or meta["revision"] != shift.schedule()[1]:
        raise shift.Halt("Se necesita una jornada existente con el mismo plan y encargos")
    if FOLDER.is_symlink() or not shutil.which("agy"):
        raise shift.Halt("Comprueba la carpeta local de informes y la instalación de agy")
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: shift.CANCEL.set())
    end = meta["end"]
    cutoff = time.monotonic() + min(shift.LIMIT, end - time.time())
    shift.remaining(end, cutoff)
    parts = re.split(r"^(\d+(?:\.\d+)*)\. (?=.+\n[=-]{10})",
                     Path("PLAN.txt").read_text(encoding="utf-8"), flags=re.M)
    sections = dict(zip(parts[1::2], parts[2::2]))
    with shift.lock("gemini"):
        FOLDER.mkdir(exist_ok=True, mode=0o700)
        for index, (title, refs, brief) in enumerate(REVIEWS, 1):
            number = f"{index:02}"
            note = FOLDER / f"{number}.md"
            marker = FOLDER / f"{number}.intento"
            if note.exists() or marker.exists():
                continue
            context = "\n".join(f"{ref}. {sections[ref]}" for ref in refs)
            prompt = ("La Horda · T019 · Revisión independiente. Responde en español en "
                      "menos de 350 palabras. Usa únicamente los extractos siguientes "
                      "como material de referencia. No uses herramientas. Para cada "
                      "hallazgo cita el apartado, el caso y el resultado esperado. "
                      "No declares pruebas ejecutadas.\n" + brief + "\n\n" + context)
            shift.remaining(end, cutoff)
            shift.record("gemini", f"{number} · {title}")
            marker.touch(mode=0o600, exist_ok=False)
            try:
                body, usage = review(prompt, end, cutoff)
                shift.save(note, f"# Gemini · T019 · {title}\n\n{body}\n")
                shift.save(FOLDER / f"{number}.json", json.dumps(usage))
            except (OSError, ValueError, shift.Halt) as exc:
                shift.record("gemini", f"Interrumpido en {number} · {exc}")
                return 1
        shift.record("gemini", "Fin de los intentos previstos")
    return 0


def run(argv):
    try:
        return main(argv)
    except BlockingIOError:
        print("Gemini ya está en uso.", file=sys.stderr)
    except (OSError, ValueError, KeyError, shift.Halt) as exc:
        print(f"Gemini · {exc}", file=sys.stderr)
    return 1
