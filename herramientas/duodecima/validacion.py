"""Pruebas ficticias de La Horda sobre la candidata revisada o la versión publicada.

El supervisor entrega a esta función exclusivamente código ya revisado.
Una serie correcta acredita los casos indicados. Corresponde al integrador
examinar su cobertura y al revisor independiente emitir el dictamen.
"""
from contextlib import suppress
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
from tempfile import TemporaryDirectory
import time

from herramientas import jornada, postgresql, ronda, taller8
from herramientas.duodecima import postgres, recursos, taller
from herramientas.duodecima.casos import CASOS as ADICIONALES


def _pg(clave):
    return postgres.PRUEBAS[clave] + "." + clave


def _portal(*casos):
    return tuple("pruebas.test_portal.PortalTests.test_" + nombre for nombre in casos)


_PLANIFICACION = "pruebas.test_piloto.PilotoTests.test_planificacion_local"
_CICLO = _pg(postgres.CICLO)
CASOS = {
    **ADICIONALES,
    "J20": (_CICLO, _pg(postgres.J20), "pruebas.test_storage_postgres.AttemptRaceTests.test_queue_sqlite"),
    "D05": (_CICLO, _pg("test_pending_store_postgresql"), "pruebas.test_pendientes"),
    "D09": (_CICLO, _pg("test_retry_before_release"), _pg("test_release_before_retry")),
    "D12": _portal("agent_handoff", "two_clients_restart"),
    "J26": ("pruebas.test_ejecutor",),
    "J28": ("pruebas.test_ejecucion", "pruebas.test_piloto.PasadaLocalTests"),
    "J29": _portal("branch_offers", "marketplace", "leaf_catalog_at_adjacent_cuts"),
    "J30": ("pruebas.test_actividad_viva", "pruebas.test_intentos"),
    "J31": _portal("paused_handoff", "founder_fund", "task_usage_after_reconnect"),
    "J32": (_CICLO, _pg(postgres.J20), "pruebas.test_history"),
    "J33": _portal("local_journey", "activate"),
    "J34": (*_portal("local_reservation", "local_delivery"), _PLANIFICACION),
    "J35": (*_portal("network_and_language"), "pruebas.test_revision_octava"),
    "J36": ("pruebas.test_intentos",),
    "R08": ("pruebas.test_revision_octava",),
    "R12": _portal("task_usage_after_reconnect"),
    "R13": ("pruebas.test_kit_reservas",),
    "R14": ("pruebas.test_motor",),
    "R15": (_PLANIFICACION,),
    "R16": ("pruebas.test_actividad_viva",),
    "R17": ("pruebas.test_queue",),
    "R18": ("pruebas.test_dos_clientes",),
    "R19": _portal("trial_start", "expired_leaf_handoff"),
    "Z01": ("pruebas/", "tablero validar"),
}
# El piloto excluye seis transcripciones documentales al trabajar solo con datos ficticios.
_DOCUMENTALES = {
    "test_auditoria.ReviewTests.test_documentary_coverage_and_unknown_usage",
    "test_openresearch.DocumentTests.test_documentary_only",
    "test_openresearch.DocumentTests.test_reviewed_excerpt",
    "test_trazabilidad.ExtractoTests.test_contraste_por_ruta",
    "test_trazabilidad.ExtractoTests.test_exige_fecha_origen_y_valores_del_extracto",
    "test_trazabilidad.ExtractoTests.test_solo_transcripcion_bpb",
}
# Como en la jornada anterior, salida acotada sin trazas, SQL, datos ni texto libre.
# Solo Z01 permite además las conexiones de los casos de HTTP en la interfaz local.
_EJECUTOR = """
import json, socket, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
general = sys.argv[1] == "Z01"
def local(evento, args):
    if evento in ("socket.connect", "socket.bind") and args[0].family != socket.AF_UNIX:
        if not general or args[1][0] not in {"127.0.0.1", "::1"}:
            raise RuntimeError("Solo pruebas locales")
sys.addaudithook(local)
loader = unittest.defaultTestLoader
suite = (loader.discover(str(Path.cwd() / "pruebas")) if general
         else loader.loadTestsFromNames(sys.argv[3:]))
cantidad = suite.countTestCases()
class Resultado(unittest.TestResult):
    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        if not general and test.id() == sys.argv[3] and test.id().endswith(".test_server_cycle"):
            self.stop()
r = Resultado()
suite.run(r)
def identificador(p):
    # Los parámetros de subTest pueden contener información privada.
    return getattr(p, "test_case", p).id()
fallidas = [identificador(p) for p, _ in r.errors + r.failures + r.expectedFailures]
fallidas.extend(p.id() for p in r.unexpectedSuccesses)
omitidas = [identificador(p) for p, _ in r.skipped]
if general:
    from herramientas.tablero import board
    if board(Path.cwd(), "validar"):
        fallidas.append("tablero.validar")
informe = dict(ejecutadas=r.testsRun, fallidas=fallidas, omitidas=omitidas,
               completa=(cantidad == r.testsRun and not loader.errors))
with Path(sys.argv[2]).open("x") as salida:
    json.dump(informe, salida)
raise SystemExit(10)
"""


def _fuentes(root, tarea, propuesta):
    nombres = {n for n in taller8.names(root) if taller8.safe_name(n)
               or n.startswith(("docs/protocolo/", "herramientas/")) or n in {"PLAN.txt", "piloto"}}
    if tarea.id == "Z01":
        nombres.update(taller8.names(root))
        nombres.add("despliegue/capacidad.py")
        nombres.update(str(p.relative_to(root)) for p in (root / "docs/equipo").iterdir()
                       if p.suffix in {".md", ".tsv"} and not p.name.startswith("."))
    fuentes = {n: taller8.read_bytes(root / n) for n in sorted(nombres)}
    if propuesta is not None:
        taller.aplicar(root, tarea, propuesta, comprobar=True)
        for nombre, texto in propuesta["cambios"].items():
            fuentes[nombre] = texto.encode("utf-8")
    return fuentes


def _version(fuentes, clave):
    huellas = {n: taller8.digest(b) for n, b in fuentes.items()}
    return taller8.digest(json.dumps([clave, CASOS[clave], _EJECUTOR, huellas], sort_keys=True).encode())


def version(root, tarea, *, propuesta=None):
    """Una misma versión candidata y publicada tiene la misma huella por tarea."""
    return _version(_fuentes(Path(root).absolute(), tarea, propuesta), tarea.id)


def _preparar(trabajo, fuentes, general):
    copia, casa, temporal = (trabajo / nombre for nombre in ("src", "h", "t"))
    for carpeta in (copia, casa, temporal):
        carpeta.mkdir(mode=0o700)
    for nombre, datos in fuentes.items():
        destino = copia / nombre
        destino.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        destino.write_bytes(datos)
        destino.chmod(0o700 if nombre in {"equipo", "piloto"} else 0o600)
    if general:
        programa = Path.home() / ".local/bin/weasyprint"
        if programa.is_file() and os.access(programa, os.X_OK):
            enlace = casa / ".local/bin/weasyprint"
            enlace.parent.mkdir(mode=0o700, parents=True)
            enlace.symlink_to(programa.resolve())
    env = dict(PATH=os.defpath, LC_ALL="C.UTF-8", TMPDIR=str(temporal), HOME=str(casa),
               PGPASSFILE=os.devnull, LA_HORDA_SOLO_FICTICIOS="1")
    return copia, env


def _limpiar(temporal):
    # pg_ctl y el supervisor del piloto pueden crear sesiones propias.
    for home in temporal.glob("*/.postgresql-ensayo"):
        if home.resolve() != home:
            raise jornada.Halt("Ruta ajena en la base temporal")
        if (home / "supervisor").is_file():
            with suppress(FileExistsError):
                (home / "detener").touch(mode=0o600, exist_ok=False)
            # El piloto conserva el bloqueo hasta cerrar sus hijos y la base.
            for _ in range(30):
                try:
                    with ronda.coordinator(home / "supervisor"):
                        break
                except BlockingIOError:
                    time.sleep(0.1)
        pid = home / "datos/postmaster.pid"
        if pid.exists():
            if pid.resolve() != pid:
                raise jornada.Halt("Identidad ajena en la base temporal")
            postgresql.Cluster(home.parent).stop()


def _terminar(proc):
    # Los nietos de unittest pueden seguir vivos aun si el intérprete salió.
    with suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGINT)
    with suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=3)
    with suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()


def _leer(salida):
    informe = json.loads(taller8.read_bytes(salida))
    n = informe["ejecutadas"]
    if (set(informe) != {"ejecutadas", "fallidas", "omitidas", "completa"}
            or type(n) is not int or n < 1 or type(informe["completa"]) is not bool
            or any(not isinstance(informe[k], list)
                   or any(not isinstance(v, str) or not re.fullmatch(r"[\w.]{1,240}", v)
                          for v in informe[k]) for k in ("fallidas", "omitidas"))):
        raise ValueError("Resultado no válido")
    return informe


def _ejecutar(trabajo, fuentes, clave, fin, cancelar, descriptores=()):
    copia, env = _preparar(trabajo, fuentes, clave == "Z01")
    salida = trabajo / "resultado.json"
    comando = [jornada.ROOT / ".venv/bin/python", "-I", "-B", "-c", _EJECUTOR,
               clave, str(salida), *CASOS[clave]]
    if cancelar():
        return "interrumpida", "La jornada detuvo la comprobación", {}
    if time.monotonic() >= fin:
        return "expirada", "Se agotó el plazo antes de comprobar", {}
    with subprocess.Popen(comando, env=env, cwd=copia, start_new_session=True,
                          pass_fds=descriptores, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
        try:
            while proc.poll() is None:
                if cancelar():
                    return "interrumpida", "La jornada detuvo la comprobación", {}
                restante = fin - time.monotonic()
                if restante <= 0:
                    return "expirada", "Se agotó el plazo de la serie", {}
                with suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=min(1, restante))
            if proc.returncode != 10:
                return "error", "El intérprete salió sin confirmar la serie", {}
        finally:
            if proc.poll() is None:
                _terminar(proc)
            _limpiar(trabajo / "t")
    info = _leer(salida)
    if info["fallidas"]:
        return "fallo", "Falló " + info["fallidas"][0], info
    excluidas = _DOCUMENTALES if clave == "Z01" else set()
    for nombre in info["omitidas"]:
        if nombre not in excluidas:
            return "bloqueada", "Prueba omitida · " + nombre, info
    if not info["completa"] or info["ejecutadas"] <= len(info["omitidas"]):
        return "error", "Serie incompleta o pruebas ausentes", info
    return "ok", f'{info["ejecutadas"]} casos · {len(info["omitidas"])} omisiones documentales', info


def comprobar(root, tarea, hasta, *, propuesta=None, cancelar=None):
    """hasta es tiempo Unix. cancelar() permite que el supervisor vigile el grupo cada segundo."""
    inicio = time.monotonic()
    clave = tarea.id
    root = Path(root).absolute()
    huella = ""

    def resultado(estado, detalle, datos=None):
        return dict(ok=estado == "ok", tarea=clave, estado=estado, detalle=detalle,
                    version=huella, pruebas=list(CASOS.get(clave, ())),
                    segundos=round(time.monotonic() - inicio, 2), **(datos or {}))

    if clave not in CASOS:
        return resultado("bloqueada", "El encargo requiere una revisión o autorización específica")
    if not math.isfinite(hasta) or hasta <= time.time():
        return resultado("expirada", "Plazo agotado")
    fin = inicio + min(2640 if clave == "Z01" else 360, hasta - time.time())
    try:
        recursos.comprobar_ventana(root)
        def vigilar():
            if cancelar is not None:
                return cancelar()
            return recursos.sample(root)["action"] in ("reduce", "stop")
        # El hijo conserva el bloqueo frente a --postgres si se pierde el supervisor.
        registro = root / postgres.RUTA
        taller8.directory(registro.parent)
        with ronda.coordinator(registro.with_suffix(".lock")) as cerrojo:
            with TemporaryDirectory(dir=root, prefix=".v-") as tmp:
                fuentes = _fuentes(root, tarea, propuesta)
                huella = _version(fuentes, clave)
                estado, detalle, datos = _ejecutar(Path(tmp), fuentes, clave, fin, vigilar, (cerrojo,))
            if estado in ("interrumpida", "expirada"):
                return resultado(estado, detalle, datos)
            if time.monotonic() >= fin:
                return resultado("expirada", "Se agotó el plazo de validación", datos)
            if version(root, tarea, propuesta=propuesta) != huella:
                return resultado("caducada", "Cambió el código durante la comprobación", datos)
            return resultado(estado, detalle, datos)
    except BlockingIOError:
        return resultado("ocupada", "Otra serie local está en curso")
    except (recursos.Unsafe, InterruptedError):
        return resultado("interrumpida", "El grupo local no tiene margen para verificar")
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, jornada.Halt, subprocess.SubprocessError):
        return resultado("error", "Revisar la copia, el intérprete y la vigencia del cambio")
