"""Evidencia local de La Horda sobre archivos publicados. Nunca decide una entrega."""
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

from herramientas import jornada, postgresql, recursos8
from herramientas.undecima import taller

RUTA = taller.BASE / "validacion-local.json"
TOTAL, LIMITE = 150, 60
_PORTAL = "test_portal_activation_concurrent"
_STORAGE = "pruebas.test_storage_postgres.StoragePostgresTests"
_CLUSTER = "pruebas.test_postgresql.ClusterTests"
PRUEBAS = {
    _PORTAL: (_CLUSTER, ["N10-D07"]),
    "test_activation_concurrent": (_STORAGE, ["J06", "N10-D07"]),
    "test_agent_schema_concurrent": (_STORAGE, ["J06"]),
    "test_history_postgresql": ("pruebas.test_history.HistoryTests", ["N10-D14"]),
    "test_url_portada_antes_del_diagnostico": ("herramientas.undecima.test_portada.PortadaTests", ["J06"]),
    "test_cambio_de_st_dev_en_la_misma_ruta": (_CLUSTER, ["J06"]),
    "test_marca_anterior_con_otro_dispositivo": (_CLUSTER, ["J06"]),
    "test_misma_ruta_no_autoriza_otra_base": (_CLUSTER, ["J06"]),
}
# Un código positivo distingue una prueba superada de una salida prematura con 0.
RESULTADOS = {
    10: ("ok", "Una prueba superada"),
    11: ("fallo", "Falló una aserción. Reproducir la prueba indicada sobre estas huellas"),
    12: ("error", "Error de preparación, ejecución o limpieza de la prueba"),
    13: ("omitida", "La prueba registró una omisión"),
    14: ("omitida", "El entorno impide usar sockets Unix"),
    15: ("omitida", "Falta Django o psycopg"),
    16: ("omitida", "Falta PostgreSQL local o no se permite preparar la base"),
    17: ("omitida", "La ruta del socket Unix es demasiado larga"),
    18: ("expirada", "Se agotó el plazo de un subproceso de la prueba"),
    19: ("error", "Revisar las dependencias o la disponibilidad de la prueba"),
    20: ("error", "El proceso terminó sin confirmar el resultado de una prueba"),
    21: ("expirada", "Se agotó el plazo del caso o de la serie"),
    22: ("error", "No se pudo preparar la copia publicada o iniciar el intérprete local"),
    23: ("omitida", "Recursos insuficientes para preparar un clúster local"),
    24: ("pendiente", "Sin resultado confirmado. Comprobar si se interrumpió el relevo"),
}
# No trasladar trazas, SQL, rutas privadas ni texto de terceros al informe de Astra.
_EJECUTOR = """
import socket, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
def solo_local(event, args):
    if event in ('socket.connect', 'socket.bind') and args[0].family != socket.AF_UNIX:
        raise RuntimeError('Solo se permiten sockets Unix')
sys.addaudithook(solo_local)
suite = unittest.defaultTestLoader.loadTestsFromName(sys.argv[1])
result = unittest.TestResult()
suite.run(result)
if result.testsRun != 1:
    raise SystemExit(20)
for _, text in result.errors + result.failures:
    if 'TimeoutExpired' in text:
        raise SystemExit(18)
    if 'ImportError' in text or 'ModuleNotFoundError' in text or 'AttributeError' in text:
        raise SystemExit(19)
if result.errors:
    raise SystemExit(12)
if result.failures or not result.wasSuccessful() or result.expectedFailures:
    raise SystemExit(11)
for _, reason in result.skipped:
    for token, code in [('demasiado larga', 17), ('sockets Unix', 14), ('Django', 15),
                        ('psycopg', 15), ('ejecutables', 16), ('privilegios', 16)]:
        if token in reason:
            raise SystemExit(code)
    raise SystemExit(13)
raise SystemExit(10)
"""


def _huellas(publicados, prueba):
    clase = PRUEBAS[prueba][0]
    modulo = clase.rsplit(".", 1)[0].replace(".", "/") + ".py"
    archivos = {modulo, "herramientas/postgresql.py"}
    if clase.startswith("herramientas."):
        archivos.add("herramientas/entorno.py")
    elif clase != _CLUSTER or prueba == _PORTAL:
        archivos.update(("pruebas/history_case.py", "servidor/__init__.py", "servidor/migration_guards.py"))
        apps = ["investigacion", "telemetria"]
        if clase == _STORAGE or prueba == _PORTAL:
            apps += ["administracion", "agentes", "conocimiento"]
        if prueba != "test_agent_schema_concurrent":
            archivos.add("servidor/investigacion/history.py")
        if prueba == _PORTAL:
            # Importaciones de competing_questions, administrator y activation_id.
            archivos.update(f"pruebas/{n}.py" for n in (
                "portal_case", "asignacion_aportes_case", "graph_case", "structure_case",
                "paginacion_case", "arbol_sintetico", "temporal8", "idioma_case", "idioma_selector", "salas"))
            archivos.update(("servidor/portal.py", "servidor/urls.py", "servidor/administracion/vistas.py",
                             "servidor/administracion/temas.py",
                             "servidor/administracion/locale/en/LC_MESSAGES/django.mo"))
            archivos.update(f"servidor/administracion/templates/portal/{n}" for n in
                            ("base.html", "entrar.html", "nueva.html", "estilos.css", "configuracion.css"))
        if prueba in ("test_activation_concurrent", _PORTAL):
            apps.append("integridad")
            archivos.update(f"servidor/{n}.py" for n in (
                "administracion/proyectos", "administracion/configuracion", "administracion/estado",
                "administracion/fuentes", "agentes/publicaciones", "integridad/desacuerdo",
                "integridad/independencia", "investigacion/rondas", "investigacion/ayuda",
                "investigacion/asignacion_aportes", "investigacion/ficha_ayuda",
                "investigacion/acciones", "investigacion/criterios", "investigacion/grafo",
                "investigacion/objeciones", "investigacion/queue", "investigacion/validacion_aportes"))
            archivos.update(("kit/__init__.py", "kit/nucleo/__init__.py", "kit/nucleo/propuestas.py"))
        for app in apps:
            patron = rf"servidor/{app}/(?:__init__|apps|models|migrations/[a-zA-Z_0-9]+)\.py"
            archivos.update(n for n, valor in publicados.items()
                            if valor != taller.ABSENT and re.fullmatch(patron, n))
    return {n: publicados.get(n) for n in sorted(archivos)}


def _esperar(python, nombre, copia, tmp, limite):
    # pg.Cluster desactiva TCP y emplea una base distinta bajo TMPDIR en cada prueba.
    env = dict(PATH=os.defpath, HOME=str(tmp), TMPDIR=str(tmp), PGPASSFILE=os.devnull,
               LA_HORDA_SOLO_FICTICIOS="1", LC_ALL="C")
    with subprocess.Popen([python, "-I", "-B", "-c", _EJECUTOR, nombre], env=env, cwd=copia,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          start_new_session=True) as proc:
        try:
            code = proc.wait(timeout=limite)
            return code if 10 <= code <= 19 else 20
        except subprocess.TimeoutExpired:
            return 21
        finally:
            if proc.poll() is None:
                # Dar oportunidad a unittest de cerrar su clúster y los hijos de la prueba.
                try:
                    os.killpg(proc.pid, signal.SIGINT)
                    proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
                except ProcessLookupError:
                    pass


def _probar(root, nombre, huellas, publicados, hasta):
    if recursos8.sample(root)["action"] != "run":
        return 23
    # Bajo la raíz en disco. Un nombre corto deja espacio al socket Unix de initdb.
    with TemporaryDirectory(prefix=".pg-", dir=root) as work:
        copia, tmp = Path(work)/"src", Path(work)/"t"
        tmp.mkdir(mode=0o700)
        # Django y la ronda importan también servicios al ejecutar cada acción. Aislar
        # todo el producto Python, conservando la vigencia de cada caso por separado.
        fuentes = dict(huellas)
        if "pruebas/history_case.py" in huellas:
            fuentes.update((n, h) for n, h in publicados.items() if h != taller.ABSENT
                           and n.startswith(("servidor/", "kit/")) and n.endswith(".py")
                           and taller.safe_name(n))
        for name, key in fuentes.items():
            if not key or key == taller.ABSENT:
                return 22
            dest = copia/name
            dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            dest.write_bytes(taller.blob(root, key))
        # El caso del portal concede 60 s al subproceso, además del inicio del clúster.
        limite = min(90 if nombre.endswith("."+_PORTAL) else LIMITE, hasta - time.monotonic())
        if limite <= 0:
            return 21
        try:
            return _esperar(root/".venv/bin/python", nombre, copia, tmp, limite)
        finally:
            # pg_ctl inicia postgres en otra sesión. Comprobar solo este temporal,
            # con la misma validación de propietario, identidad y PID del ensayo.
            for pid in tmp.glob("*/.postgresql-ensayo/datos/postmaster.pid"):
                if pid.resolve() != pid.absolute():
                    raise jornada.Halt("Ruta ajena en el temporal de validación")
                postgresql.Cluster(pid.parents[2]).stop()


def _ruta(root):
    path = root / RUTA
    if (path.resolve() != path.absolute() or path.is_symlink() or
            path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
        raise jornada.Halt("Ruta de validación no válida")
    return path


def ejecutar(root, meta):
    """Ejecutar una serie en pausa. El llamante mantiene el bloqueo de la jornada."""
    root = Path(root).absolute()
    hasta = time.monotonic() + TOTAL
    pruebas = {}
    informe = dict(id=uuid4().hex, inicio=meta["start"], firma=meta["signature"],
                   fecha=jornada.stamp(time.time()), pruebas=pruebas)
    try:
        ruta = _ruta(root)
        def guardar():
            jornada.save(ruta, json.dumps(informe, ensure_ascii=False, indent=2) + "\n")
        for clave, (clase, casos) in PRUEBAS.items():
            pruebas[clave] = dict(nombre=f"{clase}.{clave}", casos=casos, segundos=0,
                                  huellas=_huellas(meta["published"], clave),
                                  estado=RESULTADOS[24][0], detalle=RESULTADOS[24][1])
        guardar()
        for item in pruebas.values():
            inicio = time.monotonic()
            try:
                code = 21 if inicio >= hasta else _probar(
                    root, item["nombre"], item["huellas"], meta["published"], hasta)
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError, jornada.Halt):
                code = 22
            item["estado"], item["detalle"] = RESULTADOS[code]
            item["segundos"] = round(time.monotonic() - inicio, 2)
            guardar()
    except (OSError, ValueError, jornada.Halt):
        print("La Horda · No se pudo completar el informe de validación local", flush=True)
        return {}
    return leer(root, meta)


def leer(root, meta):
    """Recalcular la vigencia por prueba sin confiar en campos libres de un informe."""
    try:
        informe = json.loads(taller.read_bytes(_ruta(Path(root))))
        if (not isinstance(informe, dict) or informe["inicio"] != meta["start"]
                or not re.fullmatch("[a-f0-9]{32}", informe["id"])
                or informe["firma"] != meta["signature"] or not taller.HASH.fullmatch(informe["firma"])
                or informe["pruebas"].keys() != PRUEBAS.keys()):
            return {}
        for clave, (clase, casos) in PRUEBAS.items():
            item = informe["pruebas"][clave]
            if (item["nombre"] != f"{clase}.{clave}" or item["casos"] != casos
                    or (item["estado"], item["detalle"]) not in RESULTADOS.values()
                    or not math.isfinite(item["segundos"]) or item["segundos"] < 0
                    or not isinstance(item["huellas"], dict)):
                return {}
            huellas = _huellas(meta["published"], clave)
            item["vigente"] = (huellas == item["huellas"] and
                               all(key and key != taller.ABSENT for key in huellas.values()))
        return informe
    except (OSError, ValueError, KeyError, TypeError, AttributeError, jornada.Halt):
        return {}


def contexto(root, meta):
    info = leer(root, meta)
    if not info:
        return ""
    lineas = [f"Pruebas locales sobre la publicación · {RUTA} · {info['id'][:12]}",
              "Contrasta la propuesta con las huellas antes de decidir. Las pruebas no aceptan entregas."]
    for clave, item in info["pruebas"].items():
        vigencia = "vigente" if item["vigente"] else "repetir sobre la publicación actual"
        detalle = "" if item["estado"] == "ok" else " · " + item["detalle"]
        lineas.append(f"{'/'.join(item['casos'])} · {clave} · {item['estado']} · {vigencia}{detalle}")
    return "\n".join(lineas)
