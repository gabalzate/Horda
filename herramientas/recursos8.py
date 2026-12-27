"""Límite agregado de La Horda. Ningún cliente arranca en un grupo sin verificar."""
import fcntl
import hashlib
import math
import os
from pathlib import Path
import shutil
import subprocess
import time
import uuid


GiB = 1 << 30
MiB = 1 << 20
PAGE = os.sysconf("SC_PAGE_SIZE")
MAX_BYTES = 5 * GiB
TMP_MIN, DISK_MIN = 2 * GiB, 20 * GiB
MIN_INODES = 4096
SLICE = "hordaoctava.slice"
ENTRY = "LA_HORDA_OCTAVA_SCOPE"
CG = Path("/sys/fs/cgroup")
PROC = Path("/proc")
TMP = Path("/tmp")


class Unsafe(RuntimeError):
    """Falta una protección. No admitir trabajo ni continuar ejecutando clientes."""


def _number(value):
    if not value.isdecimal():
        raise Unsafe("Lectura de recursos ausente o inválida")
    return int(value)


def _read(path):
    return path.read_text(encoding="utf-8").strip()


def _pressure(path):
    for row in _read(path).splitlines():
        if row.startswith("some "):
            values = dict(pair.split("=") for pair in row.split()[1:])
            rate = float(values["avg10"])
            if math.isfinite(rate) and 0 <= rate <= 100:
                return rate
    raise Unsafe("Presión de memoria no disponible")


def _host(root):
    mem = {}
    for row in _read(PROC / "meminfo").splitlines():
        if row.startswith(("MemTotal:", "MemAvailable:")):
            name, value, unit = row.split()
            if unit != "kB":
                raise Unsafe("Unidad desconocida en meminfo")
            mem[name[:-1]] = _number(value) * 1024
    total, avail = mem["MemTotal"], mem["MemAvailable"]
    if total <= 0 or avail > total:
        raise Unsafe("Memoria disponible incoherente")
    result = dict(total=total, available=avail, used_pct=100 * (total-avail) / total,
                  pressure=_pressure(PROC / "pressure/memory"))
    for key, path in (("tmp", TMP), ("disk", root)):
        fs = os.statvfs(path)
        if fs.f_frsize <= 0 or fs.f_bavail < 0 or fs.f_files < 0 or fs.f_favail < 0:
            raise Unsafe("Medición de espacio o inodos inválida")
        result[key + "_free"] = fs.f_bavail * fs.f_frsize
        result[key + "_inodes"] = fs.f_favail if fs.f_files else None
    return result


def _budget(s):
    free = s["available"] - (s["total"] + 4) // 5
    return max(0, min(free, MAX_BYTES)) // PAGE * PAGE


def _high(limit):
    return (limit * 4 // 5) // PAGE * PAGE


def _space(s):
    if s["tmp_free"] < TMP_MIN:
        return "Menos de 2 GiB libres en /tmp"
    if s["disk_free"] < DISK_MIN:
        return "Menos de 20 GiB libres en el disco de trabajo"
    for key, label in (("tmp_inodes", "/tmp"), ("disk_inodes", "el disco de trabajo")):
        if s[key] is not None and s[key] < MIN_INODES:
            return "Escasez de inodos en " + label
    return ""


def _decision(s):
    problem = _space(s)
    if problem:
        return "stop", problem
    pressure = max(s["pressure"], s["group_pressure"])
    if s.get("oom_kill", 0):
        return "stop", "El núcleo tuvo que interrumpir procesos de la jornada"
    if s.get("parent_pct", 0) >= 90:
        return "stop", "La sesión alcanzó el 90 % de su límite de memoria"
    if s["used_pct"] >= 90:
        return "stop", "RAM del equipo al 90 % o más"
    if s["current"] * 100 >= s["max"] * 95:
        return "stop", "La jornada alcanzó el 95 % de su presupuesto"
    if s["used_pct"] >= 85 or pressure >= 5:
        return "reduce", "RAM del equipo al 85 % o presión alta"
    if s.get("parent_pct", 0) >= 85:
        return "reduce", "La sesión alcanzó el 85 % de su límite de memoria"
    if s["current"] * 100 >= s["max"] * 90:
        return "reduce", "La jornada alcanzó el 90 % de su presupuesto"
    if s["used_pct"] >= 80 or pressure >= 1:
        return "wait", "RAM del equipo al 80 % o presión sostenida"
    if s["current"] >= s["high"]:
        return "wait", "La jornada alcanzó su límite de regulación"
    if s.get("parent_free", 1) <= 0:
        return "wait", "La sesión alcanzó su margen de regulación"
    return "run", ""


def action(s):
    return _decision(s)[0]


def check_descendants(scope):
    """No retirar temporales de procesos separados de la sesión POSIX del cliente."""
    if not scope.startswith("horda08") or not scope.endswith(".scope") or Path(scope).name != scope:
        raise Unsafe("Identificador de grupo no válido")
    group = _current().parent
    if group.name != SLICE:
        raise Unsafe("Se perdió el grupo de trabajo")
    path = group / scope
    for _ in range(8):
        try:
            if not path.is_dir():
                return
            processes = set(_read(path / "cgroup.procs").split())
            if not processes - {str(os.getpid())} and not any(p.is_dir() for p in path.iterdir()):
                return
        except FileNotFoundError:
            if not path.exists():
                return
        time.sleep(.25)
    raise Unsafe("Persisten procesos en la ventana anterior. Temporales conservados · " + scope)


def capacity(s, reserve=0):
    """Bytes de nuevos encargos tras descontar reservas pendientes de materializar."""
    if reserve < 0:
        raise ValueError("La reserva debe ser no negativa")
    if action(s) != "run":
        return 0
    return max(0, min(_budget(s), s["high"] - s["current"], s.get("parent_free", MAX_BYTES)) - reserve)


def _current():
    for line in _read(PROC / "self/cgroup").splitlines():
        if line.startswith("0::/"):
            path = Path(line[3:])
            if ".." not in path.parts and path.root == "/":
                return CG / path.relative_to("/")
    raise Unsafe("No se puede identificar el grupo cgroup v2 de esta terminal")


def _limits(group):
    limit = _number(_read(group / "memory.max"))
    high = _number(_read(group / "memory.high"))
    if not 0 < high < limit <= MAX_BYTES or high != _high(limit):
        raise Unsafe("Límites de memoria de La Horda ausentes o alterados")
    return limit, high


def _parents(group):
    # Un límite más estricto en user.slice o user@UID.service también se aplica
    # a nuestra slice. El uso allí incluye a las demás aplicaciones de la sesión.
    headroom, pct = MAX_BYTES, 0
    for path in group.parents:
        if path == CG:
            break
        hard = _read(path / "memory.max")
        high = _read(path / "memory.high")
        if hard == high == "max":
            continue
        current = _number(_read(path / "memory.current"))
        if hard != "max":
            limit = _number(hard)
            if not limit:
                raise Unsafe("Grupo superior sin presupuesto de memoria")
            pct = max(pct, current * 100 / limit)
            headroom = min(headroom, limit * 4 // 5 - current)
        if high != "max":
            headroom = min(headroom, _number(high) - current)
    return max(headroom, 0), pct


def _name(root, limit):
    tag = hashlib.sha256(os.fsencode(root.resolve(strict=True))).hexdigest()[:16]
    return f"La Horda 08 {tag} {limit}"


def _command(args):
    try:
        result = subprocess.run(args, check=True, timeout=5, text=True, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except subprocess.CalledProcessError as e:
        detail = " ".join((e.stderr or "").split())[:240]
        raise Unsafe(f"{args[0]} · {detail or 'No se pudo activar el control de usuario'}") from e
    except (OSError, subprocess.SubprocessError) as e:
        raise Unsafe(f"No se pudo consultar o activar el control de usuario con {args[0]}") from e
    return result.stdout.strip()


def _show(unit, properties):
    return _command(["systemctl", "--user", "--no-ask-password", "show",
                     "--property=" + properties, "--", unit])


def _group():
    for tool in ("systemctl", "systemd-run", "busctl"):
        if not shutil.which(tool):
            raise Unsafe("Falta " + tool)
    path = _show("-.slice", "ControlGroup").removeprefix("ControlGroup=")
    if not path.startswith("/") or ".." in Path(path).parts or Path(path).name != f"user@{os.getuid()}.service":
        raise Unsafe("No se pudo determinar el grupo del gestor de usuario")
    base = CG / path.lstrip("/")
    if "memory" not in _read(base / "cgroup.controllers").split():
        raise Unsafe("El gestor de usuario no dispone del controlador memory")
    group = base / SLICE
    if _parents(group)[0] < 256 * MiB:
        raise Unsafe("Falta margen en el grupo superior de la sesión")
    return group


def _verify(group, root):
    limit, _ = _limits(group)
    fields = dict(line.split("=", 1) for line in _show(
        SLICE, "Description,ActiveState,Transient,ControlGroup").splitlines())
    if (fields.get("Transient") != "yes" or fields.get("ActiveState") != "active" or
            fields.get("ControlGroup") != "/" + str(group.relative_to(CG)) or
            fields.get("Description") != _name(root, limit)):
        raise Unsafe("El grupo de memoria no corresponde a esta copia de La Horda")
    return limit


def _create(group, root, limit):
    # El scope de arranque mantiene la slice en uso hasta que systemd-run nos muda al
    # definitivo. La misma transacción registra ambos sin instalar unidades ni servicios.
    anchor = "hordainicio" + uuid.uuid4().hex + ".scope"
    _command(["busctl", "--user", "--allow-interactive-authorization=no", "--timeout=4s",
              "call", "org.freedesktop.systemd1", "/org/freedesktop/systemd1",
              "org.freedesktop.systemd1.Manager", "StartTransientUnit", "ssa(sv)a(sa(sv))",
              anchor, "fail", "2", "Slice", "s", SLICE, "PIDs", "au", "1", str(os.getpid()),
              "1", SLICE, "5", "Description", "s", _name(root, limit),
              "MemoryAccounting", "b", "true", "MemoryMax", "t", str(limit),
              "MemoryHigh", "t", str(_high(limit)), "StopWhenUnneeded", "b", "true"])
    deadline = time.monotonic() + 4
    while _current() != group / anchor:
        if time.monotonic() >= deadline:
            raise Unsafe("El gestor no incorporó el proceso al grupo de memoria")
        time.sleep(0.05)


def _marker(group, scope, root, limit):
    return f"{_name(root, limit)}:{group.stat().st_ino}:{scope}"


def sample(root: Path) -> dict:
    """Leer el núcleo de nuevo en cada admisión y durante todo el encargo."""
    try:
        scope = _current()
        group = scope.parent
        if group.name != SLICE or not scope.name.endswith(".scope"):
            raise Unsafe("La ventana está fuera del grupo de memoria de La Horda")
        limit, high = _limits(group)
        if os.environ.get(ENTRY) != _marker(group, scope.name, root, limit):
            raise Unsafe("Se perdió el grupo de memoria original o cambió el presupuesto")
        s = _host(root)
        s["parent_free"], s["parent_pct"] = _parents(group)
        events = dict(row.split() for row in _read(group / "memory.events").splitlines())
        s.update(current=_number(_read(group / "memory.current")),
                 peak=_number(_read(group / "memory.peak")), high=high, max=limit,
                 group_pressure=_pressure(group / "memory.pressure"),
                 scope=scope.name, scope_current=_number(_read(scope / "memory.current")),
                 scope_peak=_number(_read(scope / "memory.peak")),
                 oom_kill=_number(events["oom_kill"]))
        s["action"], s["reason"] = _decision(s)
        s["calm"] = s["action"] == "run" and s["used_pct"] < 75
        return s
    except (OSError, ValueError, KeyError) as e:
        raise Unsafe("No se pudo verificar la memoria, presión o espacio disponible") from e


def _preflight(s):
    problem = _space(s)
    if problem:
        raise Unsafe(problem)
    if _budget(s) < 256 * MiB or s["pressure"] >= 1:
        raise Unsafe("Esperar a que haya margen y ceda la presión de memoria")


def probe(root: Path) -> str:
    """Consulta de lectura. La prueba de entrada es la que verifica el límite real."""
    try:
        s = _host(root)
        text = (f"RAM {s['used_pct']:.1f} % · /tmp {s['tmp_free']/GiB:.2f} GiB libres"
                f" · disco {s['disk_free']/GiB:.2f} GiB libres · ")
        try:
            _preflight(s)
            group = _group()
            if group.exists():
                return text + f"Grupo limitado a {_verify(group, root)/GiB:.2f} GiB"
            return text + f"Presupuesto inicial {_budget(s)/GiB:.2f} GiB por verificar"
        except Unsafe as e:
            return text + "Bloqueado · " + str(e)
    except (OSError, ValueError, KeyError, Unsafe):
        return "Bloqueado · Lecturas de recursos incompletas"


def enter(root: Path, argv: list[str]) -> int | None:
    """Reejecutar esta ventana. El retorno None permite continuar solo bajo el límite."""
    try:
        if ENTRY in os.environ:
            s = sample(root)
            _verify(_current().parent, root)
            if s["action"] == "stop":
                raise Unsafe(s["reason"])
            return None
        if SLICE in _current().parts:
            raise Unsafe("Entrada de La Horda sin identificador de supervisor")
        # Solo los arranques compiten por este bloqueo. El descriptor se cierra al exec.
        with Path(__file__).open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            s = _host(root)
            _preflight(s)
            group = _group()
            if not group.exists():
                _create(group, root, _budget(s))
            limit = _verify(group, root)
            scope = "horda08" + uuid.uuid4().hex + ".scope"
            env = dict(os.environ)
            env[ENTRY] = _marker(group, scope, root, limit)
            cmd = ["systemd-run", "--user", "--scope", "--no-ask-password", "--quiet",
                   "--collect", "--same-dir", "--expand-environment=no", "--unit=" + scope,
                   "--slice=" + SLICE, "--property=MemoryAccounting=yes", "--", *argv]
            os.execvpe(cmd[0], cmd, env)
            raise Unsafe("El gestor no reanudó la ventana")
    except (OSError, ValueError, KeyError) as e:
        raise Unsafe("No se pudo activar el presupuesto de memoria de La Horda") from e
