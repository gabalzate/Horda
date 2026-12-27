"""La Horda · Tercera jornada. Una ventana por agente, con recuperación automática."""
import argparse
from contextlib import ExitStack
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

from herramientas import clientes_tercera as clients, encargos_tercera as work, jornada, ronda, tablero
from herramientas.encargos_tercera import BASE


META = BASE / "registro.json"
STOP = BASE / "detener"
MANIFEST = BASE / "reparto.json"
DURATION = 15 * 3600
RESERVE = 25 * 60
BACKOFF = (15, 45, 120, 300, 900)
INTERVAL = {"qwen": 60}
DONE = "Trabajo disponible completado"
ROLES = tuple(clients.MODELS)
STEPS = tuple(work.stages())
WRITER = "astra"
ORDINAL = "tercera"
TITLE = "Tercera jornada"


def configure(module, ordinal, title):
    """La consola y el supervisor seleccionan el mismo reparto antes del arranque."""
    global BASE, META, STOP, MANIFEST, DURATION, STEPS, work, ORDINAL, TITLE
    work, ORDINAL, TITLE = module, ordinal, title
    BASE, DURATION, STEPS = work.BASE, work.DURATION, work.STEPS
    META, STOP, MANIFEST = BASE / "registro.json", BASE / "detener", BASE / "reparto.json"


def configure_fourth():
    from herramientas import cuarta
    configure(cuarta, "cuarta", "Cuarta jornada")


def configure_sixth():
    from herramientas import sexta
    configure(sexta, "sexta", "Sexta jornada")


def configure_seventh():
    global ROLES, RESERVE, INTERVAL
    from herramientas import septima
    configure(septima, "septima", "Séptima jornada")
    clients.MODELS = dict(clients.MODELS, neon=clients.NEON)
    ROLES = tuple(clients.MODELS)
    RESERVE = septima.RESERVE
    INTERVAL = dict(INTERVAL, neon=septima.NEON_INTERVAL)


class Closing(Exception):
    """Se alcanzó la reserva de tiempo para el relevo."""


def check_paths():
    for path in (BASE.parent, BASE, *(BASE / r for r in ROLES)):
        if path.is_symlink() or path.exists() and not path.is_dir():
            raise jornada.Halt(f"Carpeta no válida · {path}")
    for path in (META, MANIFEST, STOP, *(BASE / role / "detener" for role in ROLES)):
        if path.is_symlink() or path.exists() and not path.is_file():
            raise jornada.Halt(f"Registro no válido · {path}")


def revision():
    digest = sha256()
    for name in ("equipo", "PLAN.txt", "AGENTS.md", work.GUIDE,
                 *(Path("herramientas") / (part + ".py") for part in
                   ("tercera", "clientes_tercera", "guardia_tercera", "encargos_tercera", "bloques3",
                    "jornada", "ronda", "qwen", "continuidad", "tablero"))):
        digest.update(Path(name).read_bytes())
    if ORDINAL != "tercera":
        digest.update(Path("herramientas/cuarta.py").read_bytes())
    if ORDINAL in ("sexta", "septima"):
        digest.update(Path("herramientas/sexta.py").read_bytes())
        digest.update(Path("herramientas/bloques6.py").read_bytes())
    if ORDINAL == "septima":
        for path in work.INPUTS:
            digest.update(Path(path).read_bytes())
    return digest.hexdigest()


def active(role):
    lock = BASE / role / ".activo.lock"
    if not lock.exists():
        return False
    try:
        with ronda.coordinator(lock):
            return False
    except BlockingIOError:
        return True


def preview():
    if ORDINAL != "tercera":
        return work.preview()
    files = work.snapshot()
    work.validate(files)
    revision()
    print("La Horda · Tercera jornada · 15 horas compartidas desde el primer arranque")
    print("Solo vista previa. Sin activar modelos, iniciar el reloj ni consultar saldos.")
    for role, model in clients.MODELS.items():
        count = len(STEPS)+1 if role == WRITER else len(list(work.cases(role, dict(files=files, focus=1))))
        print(f"./equipo tercera {role:<8} · {model:<24} · {count} pasos posibles · "
              f"{clients.unavailable(role) or 'cliente disponible'}")
    print(f"Astra · xhigh · único editor · {len(work.BLOCKS)} bloques. "
          "Los revisores reciben también las versiones nuevas.")
    print("Las cuotas del proveedor siguen vigentes. Qwen sin tope de encargos.")
    for index, (keys, views, goal, _) in enumerate(work.BLOCKS, 1):
        print(f"B{index:02} · {keys} · vistas {views or 'técnico'} · {goal}")


def stats(role):
    folder = BASE / role
    done, counts, latest = set(), {}, 0
    for entry in sorted(folder.glob("*.intento")):
        key, _, num = entry.stem.rpartition(".")
        if (not re.fullmatch("[A-Za-z0-9-]+", key) or num != f"{counts.get(key, 0)+1:04}"
                or entry.is_symlink() or not entry.is_file()):
            raise jornada.Halt("Registro de intentos inválido")
        counts[key] = int(num)
        latest = max(latest, work.attempt(entry, role)["time"])
    for path in folder.glob("*.md"):
        if path.is_symlink() or path.stem not in counts or not path.is_file() or not path.stat().st_size:
            raise jornada.Halt("Entrega sin intento válido")
        work.delivered(path, role, counts[path.stem])
        done.add(path.stem)
    return done, counts, latest


def summary(meta):
    state = ("Parada solicitada" if STOP.exists() else "Plazo cumplido" if time.time() >= meta["end"]
             else "En ejecución" if any(active(r) for r in ROLES) else "Sin procesos activos")
    lines = [f"La Horda · {TITLE} · " + state,
             f"Inicio {jornada.stamp(meta['start'])} · fin máximo {jornada.stamp(meta['end'])}"]
    for role in ROLES:
        try:
            done, counts, _ = stats(role)
            info = ronda.read(BASE / role / "estado.json")
            live = active(role)
            msg = info.get("state", "Sin iniciar")
            if not live and info.get("status") == "activo":
                msg = ("Interrumpido · plazo cumplido" if time.time() >= meta["end"]
                       else "Interrumpido · repite la orden para recuperar")
            if live and info.get("status") == "activo":
                msg += f" · {max(0,int(time.time()-info['time']))} s"
            lines.append(f"{role:<9} · {'activo' if live else 'inactivo'} · {len(done)} entregas · "
                         f"{sum(counts.values())} intentos · {sum(counts.values())-len(counts)} reintentos"
                         f" · {len(counts.keys()-done)} sin entrega · {msg}")
        except (jornada.Halt, OSError, ValueError, KeyError, TypeError):
            lines.append(f"{role} · Revisar el registro local")
    if ORDINAL != "tercera":
        lines.extend(work.metrics(meta))
    return lines


def balance(meta):
    lines = [f"# La Horda · {TITLE}", "", "~~~text", *summary(meta), "~~~", "",
             "Las entregas son informes. El tablero de fichas registra el avance verificado.", "",
             "## Pasos de Astra", ""]
    done, counts, _ = stats(WRITER)
    for name, _, _, block in STEPS:
        state = f"[Entrega](astra/{name}.md)" if name in done else (
            "Interrumpido" if name in counts else "Pendiente")
        lines.append(f"- {name} · {block[0]} · {state}")
    if work.CLOSE in done:
        lines += ["", "[Relevo de cierre](astra/cierre.md)"]
    lines += ["", "## Informes de la versión publicada por Astra", ""]
    manifest = ronda.read(MANIFEST)
    for idx in range(1, len(work.BLOCKS)+1):
        reports = work.evidence(idx, manifest)
        links = [f"[{Path(p).parent.name} · {Path(p).stem}]({Path(p).relative_to(BASE)})" for p in reports]
        lines.append(f"- B{idx:02} · " + (" · ".join(links) or "Sin informe coincidente"))
    jornada.save(BASE / "CIERRE.md", "\n".join(lines) + "\n")


def note(role, message, status="activo"):
    now = time.time()
    folder = BASE / role
    ronda.save(folder / "estado.json", dict(time=now, pid=os.getpid(), status=status, state=message))
    with os.fdopen(os.open(folder / "actividad.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW,
                           0o600), "a", encoding="utf-8") as log:
        log.write(f"{jornada.stamp(now)} · {role} · {message}\n")


class Worker:
    def __init__(self, role, meta, descriptors):
        self.role = role
        self.folder = BASE / role
        self.descriptors = descriptors
        self.end = meta["end"]
        self.cutoff = time.monotonic() + min(DURATION, self.end - time.time())
        self.done, self.counts, self.last = stats(role)
        self.failures = 0
        self.defer = {}
        self.tasks, _ = tablero.inventory(Path("PLAN.txt").read_text())
        self.reserve = 0

    def remaining(self):
        if (self.folder / "detener").exists():
            raise jornada.Halt("Pausa solicitada en esta terminal")
        left = jornada.remaining(self.end, self.cutoff) - self.reserve
        if left <= 0:
            raise Closing
        return left

    def wait(self, delay):
        until = time.monotonic() + delay
        while time.monotonic() < until:
            jornada.CANCEL.wait(max(0, min(1, self.remaining(), until - time.monotonic())))
        self.remaining()

    def call(self, name, prompt):
        return clients.invoke(self.role, prompt, self.descriptors, self.remaining)

    def send(self, name, prompt, files):
        n = self.counts.get(name, 0) + 1
        if n > 1 and self.role == WRITER:
            prompt = ("RECUPERACIÓN de una sesión interrumpida. Antes de editar, inspecciona el estado "
                      "actual, avances parciales y pruebas. Conserva lo hecho, evita repetir efectos y "
                      "retoma desde el primer paso pendiente.\n" + prompt)
        self.remaining()
        if name in self.done or (self.folder / (name + ".md")).exists():
            raise jornada.Halt("El encargo ya tiene una entrega")
        self.last = time.time()
        record = dict(time=self.last, sha256=sha256(prompt.encode()).hexdigest(), files=files,
                      model=clients.MODELS[self.role])
        path = self.folder / f"{name}.{n:04}.intento"
        ronda.publish(path, json.dumps(record))
        self.counts[name] = n
        label = (" y ".join(files) or ("Relevo final" if name == work.CLOSE
                 else work.BLOCKS[int(name[1:3])-1][2][:100]))
        note(self.role, f"{name} · intento {n} · {label}")
        try:
            answer, usage = self.call(name, prompt)
        except clients.Retry as error:
            delay = BACKOFF[min(self.failures, len(BACKOFF)-1)]
            if "Límite temporal" in str(error):
                delay = max(60, delay)
            self.failures += 1
            # Un caso con respuestas truncadas no debe bloquear todos los demás.
            if n % 3 == 0 and self.role != WRITER:
                self.defer[name] = time.time() + 1800
            ronda.publish(path.with_suffix(".fallo"), str(error))
            note(self.role, f"{name} · {error} · recuperación automática en {delay} s")
            self.wait(delay)
            return False
        if usage:
            ronda.save(path.with_suffix(".uso"), usage)
        refs = "".join(f"- {p} · {digest}\n" for p, digest in files.items())
        title = f"# La Horda · {self.role} · {name} · intento {n}"
        ronda.publish(self.folder / (name + ".md"), f"{title}\n\n{refs}\n{answer}\n")
        self.done.add(name)
        self.failures = 0
        note(self.role, f"Entrega {len(self.done)} · {name} · {int(time.time()-self.last)} s")
        return True

    def priority_job(self, manifest):
        return False

    def specialist(self):
        waiting = False
        while self.remaining():
            pause = INTERVAL.get(self.role, 0) - (time.time() - self.last)
            if pause > 0:
                note(self.role, "Esperando el intervalo entre consultas")
                self.wait(pause)
            manifest = ronda.read(MANIFEST)
            if self.priority_job(manifest):
                waiting = False
                continue
            deferred = False
            for job in work.cases(self.role, manifest):
                name = job[0]
                if name in self.done:
                    continue
                if self.defer.get(name, 0) > time.time():
                    deferred = True
                    continue
                message = work.specialist(job, self.tasks)
                if message is None:
                    continue
                if manifest != ronda.read(MANIFEST):
                    break
                waiting = False
                self.send(name, message, job[-1])
                break
            else:
                if manifest.get("finished") and not deferred:
                    return
                if not waiting:
                    note(self.role, "Esperando versiones de Astra o revisiones aplazadas")
                    waiting = True
                self.wait(5)

    def blocks(self):
        last = next((step[0] for step in reversed(STEPS) if step[0] in self.done), None)
        manifest = ronda.read(MANIFEST)
        if last and manifest.get("step") != last and not self.counts.keys()-self.done:
            manifest.update(files=work.snapshot(), step=last)
            ronda.save(MANIFEST, manifest)
        for name, index, stage, block in STEPS:
            if name in self.done:
                continue
            self.remaining()
            manifest = ronda.read(MANIFEST)
            if manifest["focus"] != index:
                manifest.update(focus=index)
                ronda.save(MANIFEST, manifest)
            reports = work.evidence(index, manifest)
            if stage == "contraste" and not reports and any(active(r) for r in work.READERS):
                note(self.role, f"{name} · esperando revisión de la versión publicada")
                for _ in range(15):
                    self.wait(3)
                    reports = work.evidence(index, manifest)
                    if reports:
                        break
            while self.remaining():
                prompt = work.instructions(name, index, stage, block, self.end - RESERVE, reports)
                if self.send(name, prompt, {}):
                    manifest.update(files=work.snapshot(), step=name)
                    ronda.save(MANIFEST, manifest)
                    break

    def implement(self):
        if work.CLOSE not in self.counts:
            self.reserve = RESERVE
            try:
                self.blocks()
            except Closing:
                note(self.role, "Cierre reservado · revisar también el último cambio parcial")
            finally:
                self.reserve = 0
        while work.CLOSE not in self.done and self.remaining() > 60:
            if self.send(work.CLOSE, work.instructions(work.CLOSE, 0, "", None, self.end, []), {}):
                break
        if work.CLOSE not in self.done:
            raise jornada.Halt("Sin margen para iniciar el cierre")
        ronda.save(MANIFEST, dict(files=work.snapshot(), focus=len(work.BLOCKS), finished=True))


def supervise(role, common, own):
    """Proceso independiente de la terminal. Los clientes también heredan los bloqueos."""
    jornada.STOP = STOP
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: jornada.CANCEL.set())
    result = 1
    try:
        meta = ronda.read(META)
        note(role, "Iniciando " + clients.MODELS[role])
        worker = (Worker if ORDINAL == "tercera" else work.Pilot)(role, meta, (common, own))
        if role == WRITER:
            worker.implement()
        else:
            worker.specialist()
        note(role, DONE, "terminado")
        result = 0
    except jornada.Halt as exc:
        note(role, f"Detenido · {exc}", "detenido")
    except Exception as exc:
        note(role, f"Detenido · {type(exc).__name__} · revisa el entorno y el registro", "error")
    finally:
        with ronda.control():
            os.close(own)
            if not any(active(r) for r in ROLES):
                balance(ronda.read(META))
            os.close(common)
    return result


def prepare(role, resume, locks):
    meta = ronda.read(META)
    now = time.time()
    first = not META.exists()
    if reason := clients.unavailable(role):
        raise jornada.Halt(reason)
    if ORDINAL == "tercera" and Path("relevos-locales/ronda-04/registro.json").exists():
        raise jornada.Halt("Ya existe la cuarta jornada")
    if first:
        if resume or BASE.exists() and any(BASE.iterdir()):
            raise jornada.Halt("Falta el registro de la jornada. Se conservan los archivos")
        if any(jornada.active(r) for r in (*jornada.CLIENTS, "gemini", "ensayo-T006")):
            raise jornada.Halt("Todavía hay procesos de otra jornada")
        files = work.snapshot()
        work.validate(files)
        meta = dict(start=now, end=now+DURATION, models=clients.MODELS, revision=revision())
    elif (meta.get("models") != clients.MODELS or meta.get("revision") != revision()
          or type(meta.get("start")) not in (int, float) or not 0 < meta["start"] <= now
          or meta.get("end") != meta["start"] + DURATION or now >= meta["end"]):
        raise jornada.Halt("Plazo agotado o configuración distinta. Se mantienen el registro y las entregas")
    elif not ronda.read(MANIFEST).get("files"):
        raise jornada.Halt("Inventario de trabajo incompleto")
    if STOP.exists() and (not resume or any(active(r) for r in ROLES)):
        raise jornada.Halt("Espera al cierre y añade --reanudar al primer comando")
    common = locks.enter_context(ronda.coordinator(mode=fcntl.LOCK_EX if first else fcntl.LOCK_SH))
    for person in ROLES:
        (BASE / person).mkdir(mode=0o700, parents=True, exist_ok=True)
    own = locks.enter_context(ronda.coordinator(BASE / role / ".activo.lock"))
    if first:
        if ORDINAL != "tercera":
            meta["postgres"] = work.probe()
        ronda.save(MANIFEST, dict(files=files, focus=21 if ORDINAL == "cuarta" else 1, finished=False))
        ronda.save(META, meta)
        fcntl.flock(common, fcntl.LOCK_SH)
    STOP.unlink(missing_ok=True)
    (BASE / role / "detener").unlink(missing_ok=True)
    return common, own


def stop(role=None):
    if not META.exists():
        print(TITLE + " sin iniciar")
        return
    with ronda.control():
        path = BASE / role / "detener" if role else STOP
        path.touch(mode=0o600, exist_ok=True)
        print("Cierre solicitado · " + (role or TITLE.lower()), flush=True)


def start(role, resume):
    """Entregar ambos bloqueos al supervisor antes de soltar los de esta ventana."""
    BASE.parent.mkdir(mode=0o700, exist_ok=True)
    with ronda.control(), ExitStack() as locks:
        check_paths()
        if active(role):
            print("Ya está activo. Mostrando su actividad sin iniciar otro cliente.", flush=True)
            return None
        if not META.exists():
            # Los lanzadores históricos conservan este bloqueo compartido durante su ejecución.
            script = locks.enter_context(open("equipo", "rb"))
            fcntl.flock(script, fcntl.LOCK_EX | fcntl.LOCK_NB)
        common, own = prepare(role, resume, locks)
        note(role, "Preparando supervisor local")
        bootstrap = "from herramientas import tercera as supervisor; import sys; "
        if ORDINAL == "septima":
            bootstrap += "supervisor.configure_seventh(); "
        elif ORDINAL == "sexta":
            bootstrap += "supervisor.configure_sixth(); "
        elif ORDINAL == "cuarta":
            bootstrap += "supervisor.configure_fourth(); "
        return subprocess.Popen(
            [sys.executable, "-B", "-c", bootstrap +
             "sys.exit(supervisor.supervise(sys.argv[1], int(sys.argv[2]), int(sys.argv[3])))",
             role, str(common), str(own)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True, pass_fds=(common, own))


def follow(role, resume):
    """La pérdida de la terminal no envía SIGHUP al trabajador ni al modelo."""
    log = BASE / role / "actividad.log"
    if log.is_symlink():
        raise jornada.Halt("Registro de actividad no válido")
    position = log.stat().st_size if log.is_file() else 0
    proc = start(role, resume)
    meta = ronda.read(META)
    print(f"La Horda · {role} · {clients.MODELS[role]} · fin {jornada.stamp(meta['end'])}", flush=True)
    print("Ctrl+C detiene esta cola. Si se pierde la ventana, repite la orden para volver.", flush=True)
    if proc is None:
        print(ronda.read(BASE / role / "estado.json").get("state", "En curso"), flush=True)
    try:
        with log.open(encoding="utf-8") as reader:
            reader.seek(position)
            heartbeat = time.monotonic()
            while True:
                live = active(role)
                for line in reader:
                    print(line, end="", flush=True)
                    heartbeat = time.monotonic()
                if not live:
                    if proc:
                        rc = proc.wait()
                        if rc < 0 and not STOP.exists() and not (BASE / role / "detener").exists():
                            print("Supervisor interrumpido. Recuperando la cola.", flush=True)
                            time.sleep(2)
                            if not STOP.exists() and not (BASE / role / "detener").exists():
                                proc = start(role, False)
                                continue
                        return int(rc != 0)
                    return 0
                if time.monotonic() - heartbeat >= 30:
                    info = ronda.read(BASE / role / "estado.json")
                    print(f"{role} · {info['state']} · {int(time.time()-info['time'])} s", flush=True)
                    heartbeat = time.monotonic()
                time.sleep(0.5)
    except KeyboardInterrupt:
        stop(role)
        return 130


def main(argv):
    ordinal = ORDINAL
    parser = argparse.ArgumentParser(prog="./equipo " + ordinal, description=TITLE, allow_abbrev=False)
    parser.add_argument("agente", nargs="?", choices=ROLES)
    options = parser.add_mutually_exclusive_group()
    for flag, help_text in (("ver", "ver distribución sin iniciar"), ("estado", "consultar la jornada"),
                            ("detener", "detener una cola o toda la jornada"),
                            ("reanudar", "reanudar sin cambiar el plazo tras una parada general")):
        options.add_argument("--"+flag, action="store_true", help=help_text)
    args = parser.parse_args(argv)
    if args.agente and (args.ver or args.estado) or args.reanudar and not args.agente:
        parser.error("Usa un agente para iniciar o reanudar. Consulta --ver o --estado sin agente.")
    os.chdir(jornada.ROOT)
    try:
        check_paths()
        if args.detener:
            stop(args.agente)
        elif args.estado:
            if META.exists():
                print("\n".join(summary(ronda.read(META))))
                print(f"Informes en {BASE}/ · fichas en ./piloto tablero")
            else:
                print(f"{TITLE} sin iniciar. Consulta ./equipo {ordinal} --ver")
        elif args.agente:
            return follow(args.agente, args.reanudar)
        else:
            preview()
        return 0
    except BlockingIOError:
        print("Hay otra jornada en uso. Consulta ./equipo estado.", file=sys.stderr)
    except (jornada.Halt, ValueError, OSError, TypeError, KeyError) as exc:
        print(f"No se pudo continuar la {ordinal} jornada · {exc}", file=sys.stderr)
    return 1
