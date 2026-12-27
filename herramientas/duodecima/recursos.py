"""La Horda · Control de la duodécima jornada, independiente de los cierres previos."""
import fcntl
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

from herramientas import recursos8 as linux
from herramientas.recursos8 import GiB, MiB, PAGE, TMP_MIN, DISK_MIN, Unsafe

MAX_TOTAL, MAX_NAN = 8, 5
MAX_BYTES = 7 * GiB
PAUSA, REDUCIR, PARAR = 90, 92, 94
REANUDAR, ESTABILIDAD = 85, 120
# Un único grupo físico para todas las jornadas. La descripción y los
# límites verifican el perfil y evitan abrir dos presupuestos a la vez.
SLICE = linux.SLICE
ENTRY = "LA_HORDA_DUODECIMA_SCOPE"


def _margen(s, porcentaje):
    """Bytes hasta el umbral, redondeando la reserva hacia arriba."""
    reserva = (s["total"] * (100 - porcentaje) + 99) // 100
    return max(0, s["available"] - reserva)


def presupuesto(s):
    return min(MAX_BYTES, _margen(s, REDUCIR)) // PAGE * PAGE


def regulacion(limite):
    return (limite * 88 // 100) // PAGE * PAGE


def _arranque(s):
    if motivo := linux._space(s):
        return motivo
    if _margen(s, PAUSA) < 256 * MiB or s["pressure"] >= 1:
        return "Esperando margen y estabilidad antes de arrancar"
    return ""


def decision(s, anterior=None):
    """Primero las condiciones críticas, incluso durante la espera de otra cola."""
    if motivo := linux._space(s):
        return "stop", motivo
    if anterior:
        for campo, minimo in (("tmp_free", TMP_MIN), ("disk_free", DISK_MIN)):
            if s[campo] - 5 * max(0, anterior[campo] - s[campo]) < minimo:
                return "stop", "Crecimiento rápido de temporales"
    if s["oom_kill"]:
        return "stop", "El núcleo interrumpió procesos por memoria"
    ocupacion = s["used_pct"]
    if ocupacion >= PARAR:
        return "stop", f"RAM del equipo al {PARAR} % o más"
    if s["parent_pct"] >= 90:
        return "stop", "La sesión alcanzó el 90 % de su límite"
    if s["current"] * 100 >= s["max"] * 95:
        return "stop", "La jornada alcanzó el 95 % de su presupuesto"
    presion = max(s["pressure"], s["group_pressure"])
    if presion >= 5 or s["parent_pct"] >= 85:
        return "reduce", "Presión alta o sesión al 85 % de su límite"
    if s["current"] * 100 >= s["max"] * 90:
        return "reduce", "La jornada alcanzó el 90 % de su presupuesto"
    if ocupacion >= REDUCIR:
        return "reduce", f"RAM del equipo al {REDUCIR} % o más"
    if anterior:
        # Proyección de un intervalo de muestreo. Evita esperar al pico si
        # otra aplicación acaba de consumir la holgura de la jornada.
        subida = max(0, anterior["available"] - s["available"])
        if subida >= _margen(s, PARAR):
            return "reduce", "Caída rápida de memoria disponible"
    if ocupacion >= PAUSA or presion >= 1:
        return "wait", f"RAM del equipo al {PAUSA} % o presión sostenida"
    if s["current"] >= s["high"] or s["parent_free"] <= 0:
        return "wait", "Sin margen de regulación en el grupo o la sesión"
    return "run", ""


def capacidad(s, reserva=0):
    """Restar una sola vez el crecimiento previsto de los trabajos activos y reservados."""
    if reserva < 0:
        raise ValueError("Reserva negativa")
    if s["action"] != "run" or decision(s)[0] != "run":
        return 0
    libre = min(_margen(s, PAUSA), s["high"] - s["current"], s["parent_free"])
    return max(0, libre - reserva)


def observar(meta, s, ahora, retirables=()):
    """Con el bloqueo compartido, elegir como máximo una retirada cada cinco segundos.

    El supervisor ordena las llamadas de menor a mayor prioridad. Ante stop
    debe pausar toda la jornada y conservar los talleres antes de reanudar.
    """
    if s["action"] != "run":
        meta["estable_desde"] = None
    elif "estable_desde" in meta:
        if s["used_pct"] >= REANUDAR:
            meta["estable_desde"] = None
        elif meta["estable_desde"] is None or ahora < meta["estable_desde"]:
            meta["estable_desde"] = ahora
        elif ahora - meta["estable_desde"] >= ESTABILIDAD:
            del meta["estable_desde"]
    if s["action"] == "reduce" and retirables:
        ultima = meta.get("ultima_reduccion")
        if ultima is None or ahora < ultima or ahora - ultima >= 5:
            meta["ultima_reduccion"] = ahora
            return retirables[0]
    return None


def admision(meta, s, ahora, *, activas, nan_activas, es_nan, coste, reserva=0, plazas=0):
    """Bajo el bloqueo de admisión. El supervisor aporta las reservas de integración."""
    if not (0 <= nan_activas <= activas and coste > 0 and reserva >= 0 and plazas >= 0):
        raise ValueError("Inventario de llamadas o reservas incorrecto")
    accion, razon = decision(s)
    if accion != "run" or s["action"] != "run":
        meta["estable_desde"] = None
        return razon or s["reason"] or "Presión de recursos"
    observar(meta, s, ahora)
    if "estable_desde" in meta:
        return "Esperando dos minutos de estabilidad"
    if es_nan and nan_activas >= MAX_NAN:
        return "Cinco llamadas de NaN en curso"
    if activas + plazas >= MAX_TOTAL:
        return "Cupo reservado para integración" if plazas else "Ocho llamadas en curso"
    if coste > capacidad(s, reserva):
        return "Esperando margen de memoria"
    return ""


def _padres(grupo):
    """Respetar los límites superiores aunque sean menores que el del proyecto."""
    margen, uso = MAX_BYTES, 0
    for padre in grupo.parents:
        if padre == linux.CG:
            break
        limite = linux._read(padre / "memory.max")
        alto = linux._read(padre / "memory.high")
        if limite == alto == "max":
            continue
        actual = linux._number(linux._read(padre / "memory.current"))
        if limite != "max":
            tope = linux._number(limite)
            if not tope:
                raise Unsafe("Sesión sin presupuesto de memoria")
            margen = min(margen, tope * 4 // 5 - actual)
            uso = max(uso, actual * 100 / tope)
        if alto != "max":
            margen = min(margen, linux._number(alto) - actual)
    return max(0, margen), uso


def _nombre(root, limite):
    return f"La Horda 12 {hashlib.sha256(os.fsencode(root.resolve(strict=True))).hexdigest()[:16]} {limite}"


def _limites(grupo):
    limite = linux._number(linux._read(grupo / "memory.max"))
    alto = linux._number(linux._read(grupo / "memory.high"))
    if not 0 < alto < limite <= MAX_BYTES or alto != regulacion(limite):
        raise Unsafe("Cambió el presupuesto de la duodécima jornada")
    return limite, alto


def _verificar(grupo, root):
    limite, _ = _limites(grupo)
    datos = dict(linea.split("=", 1) for linea in linux._show(
        SLICE, "Description,ActiveState,Transient,ControlGroup").splitlines())
    if (datos.get("Transient") != "yes" or datos.get("ActiveState") != "active"
            or datos.get("ControlGroup") != "/" + str(grupo.relative_to(linux.CG))
            or datos.get("Description") != _nombre(root, limite)):
        raise Unsafe("Grupo de memoria ajeno a esta copia de La Horda")
    return limite


def _marca(grupo, scope, root, limite):
    return f"{_nombre(root, limite)}:{grupo.stat().st_ino}:{scope}"


def _crear(grupo, root, limite):
    ancla = "hordainicio12" + uuid.uuid4().hex + ".scope"
    linux._command(["busctl", "--user", "--allow-interactive-authorization=no", "--timeout=4s",
                    "call", "org.freedesktop.systemd1", "/org/freedesktop/systemd1",
                    "org.freedesktop.systemd1.Manager", "StartTransientUnit", "ssa(sv)a(sa(sv))",
                    ancla, "fail", "2", "Slice", "s", SLICE, "PIDs", "au", "1", str(os.getpid()),
                    "1", SLICE, "5", "Description", "s", _nombre(root, limite),
                    "MemoryAccounting", "b", "true", "MemoryMax", "t", str(limite),
                    "MemoryHigh", "t", str(regulacion(limite)), "StopWhenUnneeded", "b", "true"])
    fin = time.monotonic() + 4
    while linux._current() != grupo / ancla:
        if time.monotonic() >= fin:
            raise Unsafe("El gestor no incorporó el proceso al grupo de memoria")
        time.sleep(0.05)


def sample(root, anterior=None):
    """Medir desde el grupo comprobado. El hijo hereda la marca de la ventana."""
    try:
        scope = linux._current()
        grupo = scope.parent
        if grupo.name != SLICE or not scope.name.startswith("horda12") or not scope.name.endswith(".scope"):
            raise Unsafe("La ventana está fuera del grupo de la duodécima jornada")
        limite, alto = _limites(grupo)
        if os.environ.get(ENTRY) != _marca(grupo, scope.name, root, limite):
            raise Unsafe("Cambió el grupo de la jornada o su presupuesto")
        s = linux._host(root)
        s["parent_free"], s["parent_pct"] = _padres(grupo)
        eventos = dict(fila.split() for fila in linux._read(grupo / "memory.events").splitlines())
        s.update(scope=scope.name, high=alto, max=limite,
                 oom_kill=linux._number(eventos["oom_kill"]),
                 group_pressure=linux._pressure(grupo / "memory.pressure"))
        for nombre, ruta in (("", grupo), ("scope_", scope)):
            for campo in ("current", "peak"):
                s[nombre + campo] = linux._number(linux._read(ruta / ("memory." + campo)))
        s["action"], s["reason"] = decision(s, anterior)
        return s
    except (OSError, KeyError, ValueError) as exc:
        raise Unsafe("Lectura de recursos incompleta") from exc


def enter(root, argv):
    """Agrupar todas las ventanas y sus hijos con un solo presupuesto transitorio."""
    if ENTRY in os.environ:
        s = sample(root)
        _verificar(linux._current().parent, root)
        if s["action"] == "stop":
            raise Unsafe(s["reason"])
        return
    if SLICE in linux._current().parts:
        raise Unsafe("Entrada desde un grupo de trabajo en uso")
    with Path(linux.__file__).open("rb") as bloqueo:
        fcntl.flock(bloqueo, fcntl.LOCK_EX)
        grupo = linux._group()
        s = linux._host(root)
        if motivo := _arranque(s):
            raise Unsafe(motivo)
        if not grupo.exists():
            limite = min(presupuesto(s), _padres(grupo)[0] // PAGE * PAGE)
            if limite < 256 * MiB:
                raise Unsafe("La sesión ya no dispone de margen para crear el grupo")
            _crear(grupo, root, limite)
        limite = _verificar(grupo, root)
        scope = "horda12" + uuid.uuid4().hex + ".scope"
        env = dict(os.environ)
        env[ENTRY] = _marca(grupo, scope, root, limite)
        cmd = ["systemd-run", "--user", "--scope", "--no-ask-password", "--quiet",
               "--collect", "--same-dir", "--expand-environment=no", "--unit=" + scope,
               "--slice=" + SLICE, "--property=MemoryAccounting=yes", "--", *argv]
        os.execvpe(cmd[0], cmd, env)
        raise Unsafe("No se reanudó el proceso dentro del grupo")


def comprobar_ventana(root):
    s = sample(root)
    if s["action"] != "run":
        raise Unsafe(s["reason"])
    return s


def diagnostico(root, comprobar=False):
    if comprobar:
        enter(root, [sys.executable, "-B", str(root / "duodecima"), "--comprobar"])
        comprobar_ventana(root)
        subprocess.run([sys.executable, "-B", "-c",
                        "from herramientas.duodecima import recursos as r; "
                        "from pathlib import Path; r.comprobar_ventana(Path.cwd())"],
                       cwd=root, check=True, timeout=10)
        s = comprobar_ventana(root)
        limite, alto = s["max"], s["high"]
        estado = "Grupo y proceso hijo comprobados"
    else:
        s = linux._host(root)
        limite = presupuesto(s)
        alto = regulacion(limite)
        estado = "Estimación de arranque sin crear grupos"
        if motivo := _arranque(s):
            estado += f" · arranque bloqueado · {motivo}"
    print(f"La Horda · {estado} · máximo {limite//MiB} MiB · regulación {alto//MiB} MiB")
    print(f"RAM {s['used_pct']:.1f} % · disponible {s['available']//MiB} MiB · "
          f"/tmp {s['tmp_free']/GiB:.2f} GiB libres · disco {s['disk_free']/GiB:.2f} GiB libres")
    print(f"Hasta {MAX_TOTAL} llamadas, {MAX_NAN} de NaN · suspender admisiones al {PAUSA} % · "
          f"reducir al {REDUCIR} % · detener al {PARAR} %")
