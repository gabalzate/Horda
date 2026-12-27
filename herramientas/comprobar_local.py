"""Tres pruebas de aceptación de T006. La ficha queda a cargo del coordinador."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

PRUEBAS = (
    "pruebas.test_postgresql.ClusterTests.test_server_cycle",
    "pruebas.test_ensayo.EnsayoTests.test_intercambio_postgresql",
    "pruebas.test_piloto.PilotoTests.test_ciclo_http_postgresql",
)
FUENTES = (
    "PLAN.txt", "piloto", "herramientas/tablero.py", "herramientas/entorno.py",
    "herramientas/postgresql.py", "servidor/requirements.txt", "servidor/__init__.py",
    "servidor/ensayo.py", "servidor/urls.py", "servidor/tareas.py", "servidor/comprobacion.py",
    *(f"servidor/{app}/__init__.py" for app in
      ("investigacion", "agentes", "conocimiento", "integridad", "telemetria", "administracion")),
    "pruebas/test_postgresql.py", "pruebas/test_ensayo.py", "pruebas/test_piloto.py",
)
RESULTADOS = {0: "correcta", 1: "fallida", 2: "error", 3: "omitida",
              4: "omitida por sockets"}
# El último caso llama hasta siete veces a piloto con límite de 170 s.
MARGENES = (360, 480, 1320)


def _prueba(nombre):
    import unittest

    sys.path.insert(0, os.getcwd())
    suite = unittest.defaultTestLoader.loadTestsFromName(nombre)
    resultado = suite.run(unittest.TestResult())
    if resultado.testsRun != 1 or resultado.errors:
        return 2
    if resultado.skipped:
        motivo = resultado.skipped[0][1]
        return 4 if "sockets Unix" in motivo or "TCP local" in motivo else 3
    if resultado.expectedFailures or not resultado.wasSuccessful():
        return 1
    print(json.dumps({"nombre": nombre, "ejecutadas": resultado.testsRun,
                      "omitidas": len(resultado.skipped), "fallidas": len(resultado.failures),
                      "errores": len(resultado.errors)}))
    return 0


def _copiar(raiz, destino):
    huellas = {}
    for nombre in FUENTES:
        origen = raiz / nombre
        if origen.resolve(strict=True) != origen or not origen.is_file():
            raise ValueError(f"Fuente no válida · {nombre}")
        datos = origen.read_bytes()
        huellas[nombre] = sha256(datos).hexdigest()
        copia = destino / nombre
        copia.parent.mkdir(parents=True, exist_ok=True)
        copia.write_bytes(datos)
    return huellas


def _ejecutar(python, copia, nombre):
    # El caso iniciado completa su propia parada aunque se solicite el cese.
    resultado = subprocess.run(
        [python, "-IB", __file__, nombre], cwd=copia, start_new_session=True,
        env={"PATH": os.defpath, "HOME": str(copia), "TMPDIR": str(copia)},
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if resultado.returncode == 0:
        try:
            receipt = json.loads(resultado.stdout)
        except ValueError:
            return "sin comprobante"
        if receipt != {"nombre": nombre, "ejecutadas": 1, "omitidas": 0, "fallidas": 0, "errores": 0}:
            return "comprobante incorrecto"
    return RESULTADOS.get(resultado.returncode, "error de ejecución")


def comprobar(end, cutoff):
    from herramientas import jornada as j

    try:
        with j.lock("ensayo-T006"):
            return _comprobar(end, cutoff)
    except BlockingIOError:
        print("La comprobación T006 ya está en curso.", flush=True)
        return 1


def _comprobar(end, cutoff):
    """Devuelve 0 solo con las tres pruebas correctas sobre la misma copia."""
    from herramientas import jornada as j

    informe = j.ROOT / j.BASE / "apoyo/ensayo-T006.json"
    if informe.is_symlink() or informe.resolve() != informe:
        raise ValueError("Ruta de evidencia no válida")
    informe.parent.mkdir(mode=0o700, exist_ok=True)
    pruebas = {nombre: {"estado": "pendiente"} for nombre in PRUEBAS}
    datos = {"inicio": j.stamp(time.time()), "estado": "incompleto", "pruebas": pruebas}
    try:
        j.remaining(end, cutoff)
        python = j.ROOT / ".venv/bin/python"
        cfg = python.parent.parent / "pyvenv.cfg"
        if python.parent.resolve() != python.parent or cfg.is_symlink() or not cfg.is_file():
            raise ValueError("Se requiere el entorno virtual local de La Horda")
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="t6-") as tmp:
            copia = Path(tmp)
            datos["sha256"] = _copiar(j.ROOT, copia)
            for (nombre, registro), margen in zip(pruebas.items(), MARGENES, strict=True):
                if j.remaining(end, cutoff) < margen:
                    raise j.Halt("Margen insuficiente para la prueba y su limpieza")
                registro.update(inicio=j.stamp(time.time()), estado="interrumpida")
                try:
                    registro["estado"] = _ejecutar(python, copia, nombre)
                finally:
                    registro["fin"] = j.stamp(time.time())
                    print(f"T006 · {nombre} · {registro['estado']}", flush=True)
        j.remaining(end, cutoff)
        if all(p["estado"] == "correcta" for p in pruebas.values()):
            datos["estado"] = "correcto"
    except j.Halt as exc:
        datos.update(estado="interrumpido", motivo=str(exc))
    except (OSError, ValueError, RuntimeError) as exc:
        datos.update(estado="error local", motivo=type(exc).__name__)
    finally:
        datos["fin"] = j.stamp(time.time())
        if informe.is_file():
            j.save(informe.with_name(f"ensayo-T006-{time.time_ns()}.json"), informe.read_text())
        j.save(informe, json.dumps(datos, ensure_ascii=False, indent=2) + "\n")
    return int(datos["estado"] != "correcto")


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in PRUEBAS:
        raise SystemExit(2)
    raise SystemExit(_prueba(sys.argv[1]))
