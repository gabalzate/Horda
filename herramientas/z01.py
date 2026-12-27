"""La Horda · Reparto de una única regresión Z01 en procesos paralelos.

Cada proceso recibe una copia privada (fuentes, HOME y TMPDIR propios) de las
mismas fuentes congeladas y ejecuta el ejecutor oficial de validacion.py sin
modificar su texto. Un prefijo solo filtra el primer descubrimiento a los
módulos asignados y registra los identificadores que llegan a ejecutarse.
Los módulos completos se asignan a un único proceso, de modo que los
fixtures de clase y de módulo se conservan juntos. Los módulos EXCLUSIVOS
se ejecutan primero, cada uno solo; después, el resto con PROCESOS como
máximo de procesos simultáneos. Todo comparte un único plazo global.
"""
from collections import Counter
from contextlib import contextmanager, suppress
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time

from herramientas import postgresql, taller8
from herramientas.duodecima import validacion as v

PROCESOS = 3
# test_octava mide ventanas y aislamiento; falló solo con carga simultánea.
EXCLUSIVOS = frozenset({"test_octava"})
# Segundos aproximados en serie. Los no medidos se estiman como pesados.
PESOS = {"test_portal": 1000, "test_piloto": 340, "test_investigacion_real": 150,
         "test_voluntario_investigacion": 150, "test_postgresql": 150,
         "test_relevo_investigacion": 150}
POR_CASO = 0.5
SOLOS = frozenset({"test_portal"})
IDENTIFICADOR = re.compile(r"[\w.]{1,240}")


class Bloqueo(Exception):
    """Motivo apto para la consola y el resumen."""


# Mismo descubrimiento que el ejecutor; agrupa los casos por módulo descubierto.
INVENTARIO = """
import json, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
def local(evento, args):
    if evento in ("socket.connect", "socket.bind"):
        raise RuntimeError("El inventario no requiere conexiones")
sys.addaudithook(local)
def nombres(suite):
    if not isinstance(suite, unittest.TestSuite):
        yield suite.id()
        return
    for prueba in suite:
        yield from nombres(prueba)
loader = unittest.defaultTestLoader
serie = loader.discover(str(Path.cwd() / "pruebas"))
with Path(sys.argv[1]).open("x") as f:
    json.dump([list(nombres(grupo)) for grupo in serie], f)
raise SystemExit(1 if loader.errors else 0)
"""

# Prefijo del ejecutor oficial. Sale con 3 si el descubrimiento de la copia
# no coincide con el inventario; el supervisor exige 10.
PARTE = """
import json, sys, unittest
from pathlib import Path
_carpeta = Path(sys.argv[2]).parent
_plan = json.loads((_carpeta / "parte.json").read_text())
_descubrir = unittest.TestLoader.discover
def _casos(suite):
    if not isinstance(suite, unittest.TestSuite):
        yield suite.id()
        return
    for prueba in suite:
        yield from _casos(prueba)
def _parte(self, *args, **kwargs):
    # Solo la primera llamada es del ejecutor; las pruebas conservan discover.
    unittest.TestLoader.discover = _descubrir
    hijos = list(_descubrir(self, *args, **kwargs))
    elegidos = [hijos[i] for i in _plan["indices"] if i < len(hijos)]
    if len(hijos) != _plan["grupos"] or [list(_casos(h)) for h in elegidos] != _plan["casos"]:
        raise SystemExit(3)
    return self.suiteClass(elegidos)
unittest.TestLoader.discover = _parte
_avance = _carpeta / "avance"
_registro = (_carpeta / "ejecutados").open("x", buffering=1)
class _Parte(unittest.TestResult):
    def startTest(self, test):
        super().startTest(test)
        if self is globals().get("r"):
            _registro.write(test.id() + "\\n")
            _avance.write_text(str(self.testsRun))
unittest.TestResult = _Parte
"""


def aplanar(grupos):
    return [nombre for grupo in grupos for nombre in grupo]


def leer_inventario(ruta):
    grupos = json.loads(taller8.read_bytes(ruta))
    if (not isinstance(grupos, list) or any(not isinstance(g, list) for g in grupos)
            or not aplanar(grupos) or any(not isinstance(n, str) or not IDENTIFICADOR.fullmatch(n)
                                          for n in aplanar(grupos))):
        raise Bloqueo("Inventario de pruebas inválido")
    return grupos


def modulo(grupo):
    cuenta = Counter(n.removeprefix("pruebas.").split(".")[0] for n in grupo)
    return cuenta.most_common(1)[0][0] if cuenta else ""


def peso(grupo):
    return PESOS.get(modulo(grupo), POR_CASO * len(grupo))


def repartir(grupos, procesos=PROCESOS):
    """Módulos completos: EXCLUSIVOS primero, SOLOS aislados y el resto por peso."""
    exclusivos = [i for i, g in enumerate(grupos) if modulo(g) in EXCLUSIVOS]
    partes = [[] for _ in range(procesos)]
    cargas = [0.0] * procesos
    libres = list(range(procesos))
    for i in sorted(set(range(len(grupos))) - set(exclusivos), key=lambda i: (-peso(grupos[i]), i)):
        if modulo(grupos[i]) in SOLOS and len(libres) > 1:
            k = libres.pop(0)
        else:
            k = min(libres, key=lambda k: (cargas[k], k))
        partes[k].append(i)
        cargas[k] += peso(grupos[i])
    return [[i] for i in exclusivos] + [sorted(p) for p in partes if p]


def aislar(grupos, partes):
    """Partes exclusivas; cada módulo EXCLUSIVO debe ir solo en la suya."""
    exclusivas = {k for k, p in enumerate(partes) if any(modulo(grupos[i]) in EXCLUSIVOS for i in p)}
    if any(len(partes[k]) != 1 for k in exclusivas):
        raise Bloqueo("El reparto debe aislar cada módulo exclusivo en su propio proceso")
    return exclusivas


def _restos(grupo):
    # Miembros vivos del grupo; el número no se reutiliza mientras existan.
    for ruta in Path("/proc").glob("[0-9]*/stat"):
        try:
            campos = ruta.read_bytes().decode(errors="replace").rsplit(")", 1)[1].split()
        except (OSError, IndexError):
            continue
        if campos[0] != "Z" and campos[2] == str(grupo):
            return True
    return False


def _vaciar(proceso, carpeta):
    # Un grupo exclusivo correcto no puede solaparse con el resto de la serie.
    v._limpiar(carpeta / "t")
    for senal in (signal.SIGINT, signal.SIGKILL):
        for intento in range(30):
            if not _restos(proceso.pid):
                return
            if intento == 0:
                with suppress(ProcessLookupError):
                    os.killpg(proceso.pid, senal)
            time.sleep(0.1)
    raise Bloqueo("El grupo exclusivo dejó procesos activos")


def cubrir(grupos, partes):
    indices = [i for parte in partes for i in parte]
    if (sorted(indices) != list(range(len(grupos))) or any(not p or p != sorted(p) for p in partes)
            or Counter(n for i in indices for n in grupos[i]) != Counter(aplanar(grupos))):
        raise Bloqueo("El reparto debe cubrir cada módulo exactamente una vez")


def contrastar(grupos, partes, ejecutados):
    esperados = [[n for i in parte for n in grupos[i]] for parte in partes]
    if ejecutados != esperados or Counter(aplanar(ejecutados)) != Counter(aplanar(grupos)):
        raise Bloqueo("Los casos ejecutados no coinciden con el inventario")


def _ejecutados(ruta):
    texto = taller8.read_bytes(ruta).decode()
    nombres = texto.splitlines()
    if (texto and not texto.endswith("\n")) or any(not IDENTIFICADOR.fullmatch(n) for n in nombres):
        raise Bloqueo("Los casos ejecutados no coinciden con el inventario")
    return nombres


@contextmanager
def senales():
    def interrumpir(numero, marco):
        raise KeyboardInterrupt
    previas = {s: signal.signal(s, interrumpir) for s in (signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for numero, manejador in previas.items():
            signal.signal(numero, manejador)


def _cerrar(procesos, carpetas):
    # Sin señales nuevas hasta terminar grupos y bases; se entregan después.
    mascara = {signal.SIGINT, signal.SIGTERM, signal.SIGHUP}
    anterior = signal.pthread_sigmask(signal.SIG_BLOCK, mascara)
    error = None
    try:
        for proceso in procesos:
            # Un intérprete fallido puede dejar descendientes en su grupo.
            try:
                if proceso.poll() != 10:
                    v._terminar(proceso)
            except OSError as exc:
                error = error or exc
        for carpeta in carpetas:
            try:
                v._limpiar(carpeta / "t")
            except Exception as exc:  # Se limpia el resto antes de informar.
                error = error or exc
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, anterior)
    if error:
        raise error


def _avance(carpetas, total):
    suma = 0
    for carpeta in carpetas:
        ruta = carpeta / "avance"
        numero = taller8.read_bytes(ruta) if ruta.is_file() else b""
        if numero.isdigit() and len(numero) < 8:
            suma += int(numero)
    return min(suma, total)


def serie(python, trabajo, fuentes, grupos, partes, limite, margen, *,
          popen=subprocess.Popen, pausa=1, simultaneos=PROCESOS):
    """Ejecuta la serie oficial repartida con un único plazo global."""
    cubrir(grupos, partes)
    exclusivas = aislar(grupos, partes)
    pendientes = sorted(range(len(partes)), key=lambda k: k not in exclusivas)
    total = len(aplanar(grupos))
    fin = time.monotonic() + limite
    procesos, carpetas, entornos, desde, segundos = {}, [], [], {}, {}
    with senales():
        try:
            for k, indices in enumerate(partes, 1):
                carpeta = trabajo / f"p{k}"
                carpeta.mkdir(mode=0o700)
                carpetas.append(carpeta)
                entornos.append(v._preparar(carpeta, fuentes, True))
                try:
                    postgresql.check_socket(carpeta / "t")
                except (OSError, postgresql.Unavailable) as exc:
                    raise Bloqueo("Revisa los sockets locales y los ejecutables de PostgreSQL en Herdr") from exc
                plan = dict(grupos=len(grupos), indices=indices, casos=[grupos[i] for i in indices])
                (carpeta / "parte.json").write_text(json.dumps(plan))
            inicio = aviso = time.monotonic()
            while pendientes or len(segundos) < len(procesos):
                ahora = time.monotonic()
                if ahora >= fin:
                    raise Bloqueo("Tiempo agotado en la comprobación local")
                for k, proceso in procesos.items():
                    if k not in segundos and proceso.poll() is not None:
                        if proceso.returncode != 10:
                            raise Bloqueo("El ejecutor salió sin confirmar la serie")
                        segundos[k] = round(time.monotonic() - inicio - desde[k], 2)
                        if k in exclusivas:
                            _vaciar(proceso, carpetas[k])
                activos = [k for k in procesos if k not in segundos]
                # Una parte exclusiva arranca y termina sin otra en curso.
                while pendientes and not exclusivas & set(activos) and (
                        len(activos) < simultaneos if pendientes[0] not in exclusivas else not activos):
                    if time.monotonic() >= fin:
                        raise Bloqueo("Tiempo agotado en la comprobación local")
                    k = pendientes.pop(0)
                    copia, env = entornos[k]
                    procesos[k] = popen(
                        [python, "-I", "-B", "-c", PARTE + v._EJECUTOR, "Z01", carpetas[k] / "serie.json",
                         *v.CASOS["Z01"]], cwd=copia, env=env, start_new_session=True,
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    desde[k] = round(time.monotonic() - inicio, 2)
                    activos.append(k)
                if ahora >= aviso:
                    print(f"Z01 · caso {_avance(carpetas, total)}/{total} · {int(ahora - inicio)} s · "
                          f"{len(activos)} procesos activos", flush=True)
                    aviso = ahora + 20
                margen()
                if activos:
                    with suppress(subprocess.TimeoutExpired):
                        procesos[activos[0]].wait(timeout=max(0.01, min(pausa, fin - time.monotonic())))
        finally:
            _cerrar(list(procesos.values()), carpetas)
    informes = [v._leer(c / "serie.json") for c in carpetas]
    ejecutados = [_ejecutados(c / "ejecutados") for c in carpetas]
    if any(i["ejecutadas"] != len(e) for i, e in zip(informes, ejecutados)):
        raise Bloqueo("Los casos ejecutados no coinciden con el inventario")
    contrastar(grupos, partes, ejecutados)
    return dict(ejecutadas=sum(i["ejecutadas"] for i in informes),
                fallidas=[n for i in informes for n in i["fallidas"]],
                omitidas=[n for i in informes for n in i["omitidas"]],
                completa=all(i["completa"] for i in informes),
                partes=[dict(casos=len(e), desde=desde[k], segundos=segundos[k])
                        for k, e in enumerate(ejecutados)])
