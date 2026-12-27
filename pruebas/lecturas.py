"""Medición repetible de lecturas del portal en SQLite desechable, sin puertos."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from pruebas.arbol_sintetico import build
from pruebas.portal_case import administrator, client, setup


VIEWS = ("arbol", "mapa", "red", "lista")
SIZES = (31, 255, 2000)


def log(**fields):
    print(json.dumps(dict(at=datetime.now(UTC).isoformat(), **fields), ensure_ascii=False), flush=True)


def version():
    files = [Path("pruebas/lecturas.py"), Path("pruebas/arbol_sintetico.py")]
    files.extend(sorted(Path("servidor").rglob("*.py")))
    files.extend(sorted(Path("servidor/administracion/templates/portal").glob("*.*")))
    files.extend(sorted(Path("servidor/administracion/locale").rglob("*.mo")))
    return sha256(b"".join(sha256(f.read_bytes()).digest() for f in files)).hexdigest()


def measure(admin, count, *, duration, period, stopping, readers=1, pool=None):
    project = build(admin, count)
    route = f"/p/{project.pk}/"
    guests = [client() for _ in range(readers)]
    samples = []
    for view in VIEWS:
        response = guests[0].get(route, {"vista": view, "pregunta": f"P{count}"})
        if response.status_code != 200 or f"P{count} · v1".encode() not in response.content:
            raise RuntimeError("No se puede iniciar la medición")
    def request(reader):
        from django.db import connection

        # Cada cliente alterna idioma y vista. Ambos leen la misma base y proyecto.
        index = i + 5 * reader
        view = VIEWS[index % len(VIEWS)]
        qid = f"P{count - (index * 7) % max(1, count // 2)}"
        query = {"vista": view, "pregunta": qid}
        language = ("es", "en")[index // 4 % 2]
        before = time.monotonic()
        failure = {}
        try:
            response = guests[reader].get(route, query, HTTP_ACCEPT_LANGUAGE=language)
            n = len(response.content)
            valid = (response.status_code == 200 and response.headers["Content-Language"] == language
                     and f"{qid} · v1".encode() in response.content)
            if view in ("lista", "arbol"):
                valid = valid and f'<span class="code">{qid}</span>'.encode() in response.content
        except Exception as error:
            n, valid = 0, False
            failure["failure"] = type(error).__name__
        elapsed = time.monotonic() - before
        if len(guests) > 1:
            connection.close()
        return dict(count=count, i=i, reader=reader + 1, view=view, language=language, question=qid,
                    bytes=n, valid=valid, elapsed=elapsed, latency_ms=round(elapsed * 1000, 2),
                    lag_ms=round(1000 * (before - scheduled), 2), **failure)

    start = time.monotonic()
    failures = 0
    for i in range(ceil(duration / period)):
        scheduled = start + i * period
        while (remaining := scheduled - time.monotonic()) > 0:
            if stopping():
                return False
            time.sleep(min(remaining, 2))
        if stopping():
            return False
        indices = range(len(guests))
        if len(guests) == 1:
            results = [request(0)]
        else:
            results = list(pool.map(request, indices))
        for result in results:
            samples.append(result.pop("elapsed"))
            failures += int(not result["valid"])
            log(**result)
    while (remaining := start + duration - time.monotonic()) > 0:
        if stopping():
            return False
        time.sleep(min(remaining, 2))
    p95 = sorted(samples)[ceil(.95 * len(samples)) - 1]
    log(summary=count, samples=len(samples), errors=failures, p95_ms=round(p95 * 1000, 2),
        time_s=round(time.monotonic() - start, 2), version=version())
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--larga", action="store_true", help="15 minutos por tamaño, una solicitud cada 6 s")
    parser.add_argument("--lectores", type=int, choices=(1, 2), default=1,
                        help="una o dos lecturas simultáneas sobre el mismo proyecto")
    parser.add_argument("--detener", type=Path, help="interrumpir si aparece este fichero")
    args = parser.parse_args()
    duration, period = (900, 6) if args.larga else (4, 1)
    log(engine="SQLite local", readers=args.lectores, duration=duration, period=period, version=version())
    with TemporaryDirectory(dir="/tmp", prefix="lecturas-la-horda-") as directory:
        setup(Path(directory))
        _, admin = administrator()
        with ThreadPoolExecutor(max_workers=args.lectores) as pool:
            for count in SIZES:
                if not measure(admin, count, duration=duration, period=period, readers=args.lectores, pool=pool,
                               stopping=lambda: args.detener is not None and args.detener.exists()):
                    log(stopped=True)
                    break


if __name__ == "__main__":
    main()
