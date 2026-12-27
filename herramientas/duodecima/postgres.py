"""La Horda · Pruebas PostgreSQL en serie, independientes del reloj de trabajo."""
from contextlib import suppress
import json
import math
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

from herramientas import jornada, postgresql, ronda, taller8
from herramientas.duodecima import recursos
from herramientas.undecima import validacion

RUTA = Path("relevos-locales/ronda-12/postgres.json")
TOTAL, LIMITE = 480, 90
CICLO, J20 = "test_server_cycle", "test_queue_concurrent"
_CLUSTER = "pruebas.test_postgresql.ClusterTests"
_STORAGE = "pruebas.test_storage_postgres.StoragePostgresTests"
PRUEBAS = {
    CICLO: _CLUSTER,
    J20: "pruebas.test_storage_postgres.AttemptRaceTests",
    "test_portal_activation_concurrent": _CLUSTER,
    "test_activation_concurrent": _STORAGE,
    "test_agent_schema_concurrent": _STORAGE,
    "test_pending_store_postgresql": _CLUSTER,
    "test_retry_before_release": _CLUSTER,
    "test_release_before_retry": _CLUSTER,
}
RESULTADOS = dict(validacion.RESULTADOS)
for _codigo in (14, 15, 16, 17, 23):
    RESULTADOS[_codigo] = ("bloqueada", RESULTADOS[_codigo][1])
RESULTADOS[25] = ("bloqueada", "Falta superar el ciclo del servidor en esta serie")


def _fuentes(root):
    # Los subprocesos importan los casos auxiliares y el kit lee el catálogo local.
    nombres = {"herramientas/postgresql.py", "docs/protocolo/manual.md",
               "docs/protocolo/catalogo.json", "pruebas/test_storage_postgres.py",
               "pruebas/test_postgresql.py", "pruebas/test_desacuerdo.py",
               "pruebas/test_independencia.py", "pruebas/test_kit_update.py"}
    nombres.update(f"docs/protocolo/{p}.json" for p in ("acceso", "reservas", "entregas"))
    for base in ("kit", "servidor", "pruebas"):
        for path in (root / base).rglob("*"):
            name = str(path.relative_to(root))
            if base == "pruebas" and (path.suffix != ".py" or path.name.startswith("test_")):
                continue
            if taller8.safe_name(name) and not path.is_dir():
                nombres.add(name)
    return {name: taller8.read_bytes(root / name) for name in sorted(nombres)}


def _version(fuentes):
    # Una sola instantánea para toda la serie. Una alta también invalida el resultado.
    huellas = {n: taller8.digest(body) for n, body in fuentes.items()}
    return taller8.digest(json.dumps([PRUEBAS, validacion._EJECUTOR, huellas]).encode())


def _vigilar(python, nombre, copia, tmp, limite, cancelar):
    """Usar el mismo ejecutor local y vigilar la pausa del supervisor cada segundo."""
    from herramientas.duodecima.validacion import _terminar

    fin = time.monotonic() + limite
    env = dict(PATH=os.defpath, HOME=str(tmp), TMPDIR=str(tmp), PGPASSFILE=os.devnull,
               LA_HORDA_SOLO_FICTICIOS="1", LC_ALL="C")
    if cancelar():
        return 24
    with subprocess.Popen([python, "-I", "-B", "-c", validacion._EJECUTOR, nombre], env=env, cwd=copia,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          start_new_session=True) as proc:
        try:
            while proc.poll() is None:
                if cancelar():
                    return 24
                restante = fin - time.monotonic()
                if restante <= 0:
                    return 21
                with suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=min(1, restante))
            return proc.returncode if 10 <= proc.returncode <= 19 else 20
        finally:
            if proc.poll() is None:
                _terminar(proc)


def _probar(root, nombre, fuentes, hasta, cancelar=None):
    if cancelar is not None and cancelar():
        return 24
    recursos.comprobar_ventana(root)
    with TemporaryDirectory(prefix=".pg-", dir=root) as work:
        copia, tmp = Path(work) / "src", Path(work) / "t"
        tmp.mkdir(mode=0o700)
        for name, body in fuentes.items():
            dest = copia / name
            dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            dest.write_bytes(body)
        limite = min(LIMITE, hasta - time.monotonic())
        if limite <= 0:
            return 21
        try:
            if cancelar is not None:
                return _vigilar(root / ".venv/bin/python", nombre, copia, tmp, limite, cancelar)
            return validacion._esperar(root / ".venv/bin/python", nombre, copia, tmp, limite)
        finally:
            # pg_ctl separa el proceso. Nunca buscar clústeres fuera de este temporal.
            for pid in tmp.glob("*/.postgresql-ensayo/datos/postmaster.pid"):
                if pid.resolve() != pid.absolute():
                    raise jornada.Halt("Ruta ajena en la validación PostgreSQL")
                postgresql.Cluster(pid.parents[2]).stop()


def _ruta(root):
    path = root / RUTA
    if path.resolve() != path.absolute() or path.exists() and (
            not path.is_file() or path.stat().st_nlink != 1):
        raise jornada.Halt("Registro PostgreSQL no válido")
    return path


def _resultado(clave, codigo=24, segundos=0):
    estado, detalle = RESULTADOS[codigo]
    return dict(nombre=f"{PRUEBAS[clave]}.{clave}", codigo=codigo, estado=estado,
                detalle=detalle, segundos=segundos)


def ejecutar(root, cancelar=None):
    """El lanzador ya entró en el grupo y comprobó la ventana de recursos."""
    if cancelar is not None and cancelar():
        return 2
    root = Path(root).absolute()
    ruta = _ruta(root)
    taller8.directory(ruta.parent)
    with ronda.coordinator(ruta.with_suffix(".lock")):
        hasta = time.monotonic() + TOTAL
        pruebas = {c: _resultado(c) for c in PRUEBAS}
        informe = dict(id=uuid4().hex, fecha=jornada.stamp(time.time()), pruebas=pruebas)

        def guardar():
            jornada.save(ruta, json.dumps(informe, ensure_ascii=False, indent=2) + "\n")

        guardar()  # Invalida el éxito anterior incluso si falla la preparación.
        fuentes = _fuentes(root)
        informe["version"] = _version(fuentes)
        guardar()
        for clave in PRUEBAS:
            inicio = time.monotonic()
            try:
                if clave != CICLO and pruebas[CICLO]["codigo"] != 10:
                    codigo = 25
                elif inicio >= hasta:
                    codigo = 21
                else:
                    codigo = _probar(root, pruebas[clave]["nombre"], fuentes, hasta, cancelar)
            except recursos.Unsafe:
                codigo = 23
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError, jornada.Halt):
                codigo = 22
            pruebas[clave] = item = _resultado(clave, codigo, round(time.monotonic() - inicio, 2))
            guardar()
            print(f"{clave} · {item['estado']} · {item['detalle']} · {item['segundos']} s", flush=True)
            if codigo in (23, 24):
                return 2
        if any(p["estado"] in ("error", "fallo") for p in pruebas.values()):
            return 1
        if informe["version"] != _version(_fuentes(root)):
            print("Cambió la versión durante la serie. Repetir la validación PostgreSQL.")
            return 2
        return 0 if all(p["codigo"] == 10 for p in pruebas.values()) else 2


def leer(root):
    """El estado y la vigencia se comprueban antes de usar una evidencia."""
    try:
        root = Path(root).absolute()
        info = json.loads(taller8.read_bytes(_ruta(root)))
        pruebas = info["pruebas"]
        if (not re.fullmatch("[a-f0-9]{32}", info["id"]) or pruebas.keys() != PRUEBAS.keys()
                or not re.fullmatch("[a-f0-9]{64}", info["version"])):
            return {}
        vigente = info["version"] == _version(_fuentes(root))
        for clave, item in pruebas.items():
            codigo, segundos = item["codigo"], item["segundos"]
            if (type(codigo) is not int or item != _resultado(clave, codigo, segundos)
                    or not math.isfinite(segundos) or segundos < 0
                    or clave != CICLO and pruebas[CICLO]["codigo"] != 10 and codigo not in (24, 25)):
                return {}
            item["vigente"] = vigente and codigo != 24
        return info
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, jornada.Halt):
        return {}


def evidencias(pruebas):
    """Una serie puede desbloquear J20 aunque D05 siga en revisión."""
    grupos = {"pg-j20": (J20,), "pg-d05": ("test_pending_store_postgresql",),
              "pg-d09": ("test_retry_before_release", "test_release_before_retry")}
    return {k for k, casos in grupos.items()
            if all(pruebas.get(n, {}).get("vigente") and pruebas[n]["estado"] == "ok"
                   for n in (CICLO, *casos))}


def contexto(root):
    informe = leer(root)
    if not informe:
        return ""
    lineas = [f"PostgreSQL local · {RUTA} · versión {informe['version'][:12]}"]
    lineas.append("Pruebas vigentes de integración · " +
                  (", ".join(sorted(evidencias(informe["pruebas"]))) or "ninguna"))
    for clave, p in informe["pruebas"].items():
        estado = f"{p['estado']} · {p['detalle']}" if p["vigente"] else "sin evidencia vigente · repetir"
        lineas.append(f"{clave} · {estado}")
    return "\n".join(lineas)
