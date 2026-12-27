"""La Horda · Octava jornada. Una consola recuperable por agente y un presupuesto compartido."""
import argparse
from contextlib import contextmanager, ExitStack
import fcntl
import os
from pathlib import Path
import signal
import shutil
import subprocess
import sys
import tempfile
import time

from herramientas import bloques8, clientes8, cuarta, jornada, recursos8, ronda, taller8, turnos8
from herramientas.clientes_tercera import Retry
from herramientas.publicacion10 import rutas
from herramientas.taller8 import BASE, LEAD, NAN, READERS
from herramientas.turnos8 import ROLES, MIB

ROOT = jornada.ROOT
META = BASE/"registro.json"
STOP = BASE/"detener"
ABORT = False
PULSE = 2
STEP = 8
REST = 10
MAX_OUTPUT = 8*MIB
POLICY = "memoria-75s"
PERIOD = None
LOAD = turnos8.Window()
HANDOFF = "Relevo del supervisor al terminar el encargo"


class Paused(Exception):
    """No perder el identificador ni la copia al interrumpir una llamada."""


def paths():
    rutas.validar(BASE, ROLES, relevo=True)


def live(role):
    path = BASE/role/".activo.lock"
    if not path.exists():
        return False
    try:
        with ronda.coordinator(path):
            return False
    except BlockingIOError:
        return True


def active():
    return {role for role in ROLES if live(role)}


def note(role, message, status="activo", sample=None):
    path = BASE/role
    previous = ronda.read(path/"estado.json")
    when = time.time()
    changed = previous.get("state") != message or previous.get("status") != status
    state = dict(time=when, since=when if changed else previous["since"], state=message, status=status, policy=POLICY,
                 deadline=PERIOD[1] if PERIOD else None,
                 sample=sample or previous.get("sample", {}))
    ronda.save(path/"estado.json", state)
    if changed:
        with (path/"actividad.log").open("a", encoding="utf-8") as log:
            print(f"{jornada.stamp(when)} · {role} · {message}", file=log, flush=True)


def pause(role, why):
    path = BASE/role/"detener" if role else STOP
    jornada.save(path, why+"\n")


def check_stop(role):
    if ABORT or STOP.exists() or (BASE/role/"detener").exists():
        raise Paused("Pausa solicitada")


def health(role, previous=None):
    """Cada supervisor observa el mismo grupo, incluso cuando espera trabajo."""
    try:
        s = recursos8.sample(ROOT)
        if s["action"] == "stop" or s["oom_kill"]:
            raise recursos8.Unsafe(s["reason"] or "El sistema terminó un proceso por memoria")
        if previous:
            # Un margen de cinco segundos protege frente al crecimiento acelerado de temporales.
            for field, floor in (("tmp_free", recursos8.TMP_MIN), ("disk_free", recursos8.DISK_MIN)):
                fall = max(0, previous[field]-s[field])
                if fall and s[field]-5*fall < floor:
                    raise recursos8.Unsafe("Crecimiento rápido de temporales")
        LOAD.observe(s, time.monotonic())
        return s
    except recursos8.Unsafe as e:
        pause(None, str(e))
        raise


def metrics(meta, role, s):
    meta["peak"][role] = max(meta["peak"].get(role,0), s["scope_peak"])
    for field in ("disk_free","tmp_free"):
        meta[field] = min(meta.get(field, s[field]), s[field])
    meta["peak_group"] = max(meta.get("peak_group", 0), s["peak"])
    meta["peak_host"] = max(meta.get("peak_host", 0), s["used_pct"])


def observe(role, s):
    if s["action"] in ("reduce","wait"):
        with ronda.control():
            meta = ronda.read(META)
            meta["cooling"] = time.time()
            metrics(meta, role, s)
            busy = [r for r,q in meta["queue"].items() if q.get("busy") and live(r)]
            ronda.save(META, meta)
        if s["action"] == "reduce" and busy:
            # Dar prioridad a la integración. El siguiente turno se recupera desde su taller.
            last = max(busy, key=ROLES.index)
            if last == role:
                raise Paused("Reduciendo carga · se conserva el trabajo parcial")


def stop_group(proc):
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait()


def run_client(role, prompt, work, tmp, refs, descriptors, deadline, message, job):
    argv, env, data = clientes8.prepare(role, prompt, work, tmp, tuple(refs))
    guard = [sys.executable, "-I", "-B", str(ROOT/"herramientas/guardia_tercera.py"),
             str(os.getpid()), *argv]
    with (tempfile.TemporaryFile(dir=tmp) as stdin, tempfile.TemporaryFile(dir=tmp) as stdout,
          tempfile.TemporaryFile(dir=tmp) as stderr):
        stdin.write(data)
        stdin.seek(0)
        check_stop(role)
        last = health(role)
        if last["action"] != "run":
            observe(role, last)
            raise Paused("Esperando margen para reanudar")
        if time.time() >= deadline:
            raise Retry("Fin del tiempo de la llamada")
        proc = subprocess.Popen(guard, cwd=work, env=env, stdin=stdin, stdout=stdout, stderr=stderr,
                                start_new_session=True, pass_fds=descriptors)
        publish_at = time.monotonic()
        try:
            while proc.poll() is None:
                check_stop(role)
                if time.time() >= deadline:
                    raise Retry("Fin del tiempo de la llamada")
                sample = health(role, last)
                last = sample
                observe(role, sample)
                if any(os.fstat(f.fileno()).st_size > MAX_OUTPUT for f in (stdout,stderr)):
                    raise jornada.Halt("Salida del cliente demasiado grande")
                if time.monotonic() >= publish_at:
                    sample["job"] = job
                    note(role, message, sample=sample)
                    publish_at = time.monotonic()+PULSE
                try:
                    proc.wait(timeout=min(1, max(0, deadline-time.time())))
                except subprocess.TimeoutExpired:
                    continue
        finally:
            stop_group(proc)
        if any(os.fstat(f.fileno()).st_size > MAX_OUTPUT for f in (stdout,stderr)):
            raise jornada.Halt("Salida del cliente demasiado grande")
        stdout.seek(0)
        stderr.seek(0)
        return clientes8.parse(role, stdout.read(), stderr.read(), proc.returncode)


def reserve(role, s):
    with ronda.control():
        check_stop(role)
        meta = ronda.read(META)
        turnos8.check_time(meta, PERIOD)
        now = time.time()
        if now >= meta["end"] or "Z03" in meta["done"]:
            return None, "Plazo cumplido o cierre registrado", 0
        if meta["end"]-now <= turnos8.FINISH and role != LEAD:
            return None, "Tiempo reservado al cierre de Astra 1", 0
        if now < meta["retry_at"].get(role, 0):
            return None, "Recuperación automática en espera", REST
        online = active()
        ticket, why = turnos8.choose(meta, role, now, online)
        if ticket is None:
            return None, why, REST if why.startswith("Esperando") else 0
        busy = {r: ronda.read(BASE/r/"estado.json").get("sample", {})
                for r,q in meta["queue"].items() if r in online and r != role and q.get("busy")}
        lead_ready = 0
        if (role != LEAD and LEAD in online and LEAD not in busy
                and meta["retry_at"].get(LEAD, 0) <= now
                and turnos8.choose(meta, LEAD, now, online)[0] is not None):
            previous = ronda.read(BASE/LEAD/"estado.json").get("sample", {})
            age = time.monotonic() - previous.get("taken", -100)
            peak = previous["recent"] if 0 <= age <= turnos8.WINDOW else 825*MIB
            lead_ready = turnos8.target(LEAD, peak)
        # Tomar la medición del grupo después de esperar el bloqueo de admisión.
        s.update(health(role))
        now = time.time()
        tick = time.monotonic()
        cooling = meta.get("cooling")
        reason = turnos8.admit(meta, role, now, busy, s, tick=tick, lead_ready=lead_ready)
        if reason:
            if meta.get("cooling") != cooling:
                ronda.save(META, meta)
            return None, reason, min(REST, 2) if role == LEAD else REST
        job = ticket["job"]
        until = meta["end"]
        if not job.startswith("Z"):
            until -= turnos8.FINISH
        elif job == "Z01":
            until -= 3600
        elif job == "Z02":
            until -= 1200
        deadline = min(now+turnos8.LIMIT.get(role,3600),until)
        if deadline-now < 80:
            return None, "Esperando el siguiente tramo de cierre", REST
        ticket["tries"] += 1
        ticket.update(busy=True, until=deadline, started=tick, scope=s["scope"])
        meta["attempts"][job] = meta["attempts"].get(job,0)+1
        meta["queue"][role] = ticket
        meta["next_start"] = now+STEP
        meta["last"][role] = now
        metrics(meta, role, s)
        ronda.save(META, meta)
        return (ticket, meta), "", 0


def finish(role, job, record, answer, batch_ids, s):
    published = taller8.snapshot(ROOT) if role == LEAD else None
    with ronda.control():
        meta = ronda.read(META)
        ticket = meta["queue"].pop(role)
        if ticket["job"] != job or job in meta["done"]:
            raise jornada.Halt("Reserva de trabajo incoherente")
        record.update(goal=ticket["goal"], time=time.time())
        if published:
            record["published_changes"] = [k for k in published if meta["published"].get(k) != published[k]]
            meta["published"] = published
            turnos8.decisions(meta, batch_ids, answer, job)
        meta["done"][job] = record
        metrics(meta, role, s)
        ronda.save(META, meta)
        return sum(v["role"] == role for v in meta["done"].values())


def release(role, cause="", retry=False):
    with ronda.control():
        meta = ronda.read(META)
        ticket = meta.get("queue",{}).get(role)
        if not ticket or not ticket.get("busy"):
            return 0
        ticket["busy"] = False
        if retry:
            delay = turnos8.retry(meta, role, time.time(), cause)
        else:
            delay = 0
            ticket["tries"] = max(0, ticket["tries"]-1)
        ronda.save(META, meta)
        return delay


def sleep(role, seconds):
    end = time.monotonic()+seconds
    while time.monotonic() < end:
        check_stop(role)
        time.sleep(min(1, max(0,end-time.monotonic())))


def temp_parent():
    # Mantener cortos los nombres del socket Unix y las evidencias fuera del repositorio.
    parent = taller8.directory(Path.home()/".cache"/".tmp08")
    if parent.stat().st_dev != ROOT.stat().st_dev or parent.is_relative_to(ROOT):
        raise jornada.Halt("Los temporales requieren disco de trabajo fuera de la copia principal")
    return parent


def clean_tmp(role):
    # Solo retirar temporales con marca propia y sin procesos activos.
    parent = temp_parent()
    path = parent/(taller8.digest(os.fsencode(ROOT))[:8]+"-"+role)
    mark = path.with_suffix(".propio")
    if path.is_symlink() or mark.is_symlink() or path.exists() and (
            not mark.is_file() or mark.read_text().partition(" ")[0] != str(path.stat().st_ino)):
        raise jornada.Halt("Directorio temporal sin marca válida")
    if path.exists():
        recursos8.check_descendants(mark.read_text().partition(" ")[2])
        shutil.rmtree(path)
    mark.unlink(missing_ok=True)
    return path


def execute(role, ticket, meta, descriptors):
    job = ticket["job"]
    dest = taller8.folder(ROOT, role, job)
    message = f"{job} · intento {ticket['tries']} · {ticket['goal'][:145]}"
    note(role, message)
    work = taller8.workshop(ROOT, role, job, meta["published"], ticket["refs"])
    batch_ids, pending = turnos8.batch(ROOT, meta) if role == LEAD else ([], "")
    prompt = taller8.instructions(ROOT, role, job, ticket["goal"], ticket["refs"], ticket["until"], pending)
    tmp = taller8.directory(clean_tmp(role))
    jornada.save(tmp.with_suffix(".propio"), f"{tmp.stat().st_ino} {recursos8.sample(ROOT)['scope']}")
    try:
        answer, usage = run_client(role, prompt, work, tmp, ticket["refs"], descriptors,
                                   ticket["until"], message, job)
    finally:
        clean_tmp(role)
    record = taller8.complete(ROOT, role, job, answer, usage, ticket["refs"])
    count = finish(role, job, record, answer, batch_ids, health(role))
    if role not in (*READERS, LEAD):
        shutil.rmtree(dest/"copia")
    note(role, f"Entrega {count} · {job} · {len(record['changed'])} archivos propuestos")


def loop(role, descriptors, end):
    while time.time() < end:
        check_stop(role)
        sample = health(role)
        observe(role, sample)
        assigned, reason, wait = reserve(role, sample)
        if not assigned:
            note(role, reason, "espera" if wait else "terminado", sample)
            if not wait:
                return
            sleep(role, wait)
            continue
        ticket, meta = assigned
        try:
            execute(role, ticket, meta, descriptors)
        except Retry as exc:
            delay = release(role, str(exc), True)
            note(role, f"{ticket['job']} · {exc} · recuperación en {delay} s", "espera")
        except Paused as exc:
            if STOP.exists() or (BASE/role/"detener").exists() or ABORT:
                raise
            release(role)
            note(role, str(exc), "espera")
            sleep(role, REST)
    note(role, "Plazo cumplido", "terminado")


def restore_attempt(meta, role):
    """El supervisor anterior descontaba un intento al salir aun estando en espera."""
    ticket = meta["queue"].get(role)
    if ticket and "handoff" in ticket:
        tries, attempts = ticket.pop("handoff")
        if (not ticket.get("busy") and meta["attempts"].get(ticket["job"]) == attempts
                and ticket["tries"] == tries-1):
            ticket["tries"] = tries
        ronda.save(META, meta)


def up_to_date(state, meta):
    return state.get("policy") == POLICY and state.get("deadline") == meta["end"]


def handoff(role):
    """Pedir el relevo desde la nueva terminal. No cancelar una llamada en curso."""
    folder = BASE/role
    marker = folder/"detener"
    lease = previous = None
    requested = False
    with ronda.coordinator(folder/".relevo.lock"):
        turnos8.validate(ROOT, ronda.read(META))
        try:
            while True:
                with ronda.control():
                    meta = ronda.read(META)
                    now = time.time()
                    state = ronda.read(folder/"estado.json")
                    limit = meta["end"] if requested and role == LEAD else meta["end"]-turnos8.FINISH
                    if STOP.exists() or now >= limit or "Z03" in meta["done"]:
                        raise jornada.Halt("Relevo cancelado por pausa o cierre")
                    if requested:
                        if not marker.exists() or marker.read_text().strip() != HANDOFF:
                            raise jornada.Halt("Relevo cancelado por otra orden")
                        if not live(role):
                            restore_attempt(meta, role)
                            if state.get("status") != "pausa":
                                raise jornada.Halt("El supervisor salió con una incidencia")
                            return True
                    elif marker.exists() or not live(role) or state.get("status") not in ("activo", "espera"):
                        raise jornada.Halt("La cola no está activa. Comprueba ./equipo estado")
                    elif up_to_date(state, meta):
                        return False
                    elif not meta["queue"].get(role, {}).get("busy"):
                        pending = meta["queue"].get(role)
                        # Recuperable también si el usuario cancela durante el relevo.
                        if pending and pending["tries"]:
                            pending["handoff"] = [pending["tries"], meta["attempts"][pending["job"]]]
                            ronda.save(META, meta)
                        ronda.publish(marker, HANDOFF+"\n")
                        requested = True
                    else:
                        # El supervisor anterior consulta retry_at bajo el mismo
                        # bloqueo. Impedir solo la próxima reserva. Si se pierde
                        # la terminal, la espera vence sola en 30 segundos.
                        current = meta["retry_at"].get(role)
                        if current == lease or (current or 0) <= now:
                            if current != lease:
                                previous = current
                            if (current or 0) <= now+8:
                                lease = now+30
                                meta["retry_at"][role] = lease
                                ronda.save(META, meta)
                time.sleep(0.5 if requested else 1)
        finally:
            if lease is not None:
                with ronda.control():
                    meta = ronda.read(META)
                    if meta["retry_at"].get(role) == lease:
                        if previous is None:
                            del meta["retry_at"][role]
                        else:
                            meta["retry_at"][role] = previous
                        ronda.save(META, meta)


def supervise(role, resume, update=False):
    global ABORT, PERIOD
    def cancel(*_):
        global ABORT
        ABORT = True
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, cancel)
    sample = recursos8.sample(ROOT)
    if sample["action"] != "run":
        raise jornada.Halt(sample["reason"])
    with ExitStack() as stack:
        with ronda.control():
            paths()
            if live(role):
                print(f"{role} ya está activo", flush=True)
                return 0
            if update:
                marker = BASE/role/"detener"
                if not META.exists() or not marker.exists() or marker.read_text().strip() != HANDOFF:
                    raise jornada.Halt("Falta la confirmación del relevo o se solicitó una pausa")
            first = not META.exists()
            now = time.time()
            if first and (resume or any((BASE/r/"estado.json").exists() for r in ROLES)):
                raise jornada.Halt("Falta el registro de jornada. Conserva los talleres")
            if STOP.exists() and (not resume or active()):
                raise jornada.Halt("Espera a que terminen las colas y reanuda la primera con --reanudar")
            common = stack.enter_context(ronda.coordinator(mode=fcntl.LOCK_EX if first else fcntl.LOCK_SH))
            own = stack.enter_context(ronda.coordinator(BASE/role/".activo.lock"))
            if first:
                if role != LEAD:
                    raise jornada.Halt("Inicia primero ./equipo octava astra-1 para abrir el plazo compartido")
                clean_tmp(role)
                meta = turnos8.create(ROOT, now)
                ronda.save(META, meta)
                fcntl.flock(common, fcntl.LOCK_SH)
            else:
                meta = ronda.read(META)
                turnos8.validate(ROOT, meta)
            if now >= meta["end"] or "Z03" in meta["done"]:
                raise jornada.Halt("La jornada ha finalizado")
            if update and role != LEAD and now >= meta["end"]-turnos8.FINISH:
                raise jornada.Halt("Ha empezado el cierre")
            PERIOD = (meta["start"], meta["end"])
            restore_attempt(meta, role)
            if resume:
                STOP.unlink(missing_ok=True)
            (BASE/role/"detener").unlink(missing_ok=True)
            note(role, f"{clientes8.MODELS[role]} · plazo {jornada.stamp(meta['end'])}", sample=sample)
        try:
            clean_tmp(role)
            loop(role, (common,own), meta["end"])
            return 0
        except Paused as exc:
            note(role, str(exc), "pausa")
            return 0
        except (jornada.Halt, recursos8.Unsafe, OSError, ValueError, KeyError, TypeError) as exc:
            note(role, "Detenido · " + str(exc)[:300], "detenido")
            return 1
        finally:
            release(role)
            with ronda.control():
                try:
                    if not active()-{role}:
                        balance(ronda.read(META))
                finally:
                    # Liberar dentro del control: el último supervisor debe verlo inactivo.
                    stack.close()


def detail(state):
    message = state.get("state", "Sin iniciar")
    sample = state.get("sample", {})
    if message == "Esperando margen de memoria" and "required" in sample:
        required, free = sample["required"], sample["capacity"]
        missing = (required-free+MIB-1)//MIB
        message += f" · faltan {missing} MiB · margen {free//MIB} MiB · reserva {(required+MIB-1)//MIB} MiB"
    return message


def summary(meta):
    running = active()
    now = time.time()
    status = ("Pausa global" if STOP.exists() else "Plazo cumplido" if now >= meta["end"]
              else "Cierre registrado" if "Z03" in meta["done"] else
              "En curso" if running else "Sin colas activas")
    result = [f"La Horda · Octava jornada · {status}",
              f"Inicio {jornada.stamp(meta['start'])} · fin máximo {jornada.stamp(meta['end'])}"]
    result.append(f"Integración final de Astra 1 desde {jornada.stamp(meta['end']-turnos8.FINISH)}")
    if STOP.exists():
        result.append(STOP.read_text().strip())
    states = {role: ronda.read(BASE/role/"estado.json") for role in ROLES}
    busy = [role for role in running if meta["queue"].get(role, {}).get("busy")]
    legacy = [role for role in ROLES if role in running and not up_to_date(states[role], meta)]
    if running:
        result.append(f"{len(busy)}/6 llamadas en curso · {sum(r in NAN for r in busy)}/2 de NaN"
                      f" · {len(running)-len(legacy)}/{len(running)} supervisores actualizados")
    if legacy:
        result.append("Pendientes de cargar el plazo vigente · " + ", ".join(legacy))
    for role, state in states.items():
        entries = [k for k,v in meta["done"].items() if v["role"] == role]
        accepted = sum(meta["decisions"].get(k,{}).get("state")=="ACEPTO" for k in entries)
        message = detail(state)
        if role in legacy and state.get("policy") != POLICY and state.get("status") == "espera" and role not in busy:
            waiting = sum(meta["done"][k]["role"] == role and not meta["seen"].get(k)
                          and (role in READERS or not taller8.is_review(role, k))
                          for k in turnos8.backlog(meta))
            cap = 6 if role in READERS else 3
            if waiting >= cap and role not in meta["queue"]:
                kind = "informes" if role in READERS else "propuestas"
                message = f"Esperando revisión de Astra 1 · {waiting}/{cap} {kind} sin revisar"
        if role not in running and state.get("status") in ("activo","espera"):
            message = "Interrumpido · repetir orden para recuperar"
        ram = state.get("sample",{}).get("scope_current",0)//MIB if role in running else 0
        tokens = [meta["done"][k]["usage"].get("total_tokens") for k in entries]
        measured = [n for n in tokens if isinstance(n, int)]
        usage = (f"{sum(measured)} tokens en {len(measured)}/{len(entries)}" if measured
                 else "tokens sin medir")
        label = ("activo" if role in busy else "espera") if role in running else "inactivo"
        result.append(f"{role:<10} · {label:<8} · {len(entries)} entregas · {accepted} aceptadas"
                      f" · {ram} MiB · {usage} · {message}")
    result += [f"{sum(meta['attempts'].values())} intentos · {len(meta['omitted'])} omitidos"
               f" · {len(turnos8.backlog(meta))} entregas por contrastar",
               f"Pico observado {meta.get('peak_group',0)//MIB} MiB · RAM {meta.get('peak_host',0):.1f} %"
               f" · mínimo /tmp {meta.get('tmp_free',0)//MIB} MiB · disco {meta.get('disk_free',0)//MIB} MiB"]
    return result


def balance(meta):
    lines = ["# La Horda · Octava jornada", "", f"Fin previsto {jornada.stamp(meta['end'])}.",
             "Las entregas y decisiones de integración no cambian el estado de las fichas.",
             "", "## Entregas", ""]
    for k,v in meta["done"].items():
        path = f"{v['role']}/{k}"
        state = meta["decisions"].get(k,{}).get("state","Por contrastar" if v["role"]!=LEAD else "Integrador")
        lines.append(f"- [{k}]({path}/informe.md) · {state}" +
                     (f" · [Cambios]({path}/cambios.diff)" if v["changed"] else ""))
    lines.extend(["","## Encargos sin terminar",""])
    pending = sorted({k for q in bloques8.JOBS.values() for k,*_ in q} - meta["done"].keys())
    lines.append(", ".join(pending) or "Sin pendientes de desarrollo.")
    lines.extend(f"- {k} · {reason}" for k,reason in meta["omitted"].items())
    jornada.save(BASE/"CIERRE.md","\n".join(lines)+"\n")


def verify(meta):
    turnos8.validate(ROOT, meta)
    missing = []
    for name,key in meta["published"].items():
        taller8.blob(ROOT,key)
        if not Path(name).is_file() or taller8.digest(taller8.read_bytes(ROOT/name)) != key:
            missing.append(name)
    divergent = []
    for job,entry in meta["done"].items():
        if entry["role"] not in ROLES or meta["attempts"].get(job,0) < 1:
            raise jornada.Halt("Entrega sin autor o sin intento")
        if taller8.verify(ROOT, job, entry):
            divergent.append(job)
    if any(k not in meta["done"] or d["job"] not in meta["done"] or
           meta["done"][d["job"]]["role"]!=LEAD for k,d in meta["decisions"].items()):
        raise jornada.Halt("Decisión sin entrega de integración")
    print(f"{len(meta['done'])} entregas comprobadas · {len(meta['decisions'])} decisiones")
    pending = [k for k, *_ in bloques8.JOBS["qwen4-max"] if k not in meta["done"]]
    print("Programación de Qwen 4 Max · sin entregar · " + (", ".join(pending) or "ningún encargo"))
    print(f"{len(missing)} diferencias en la principal desde la última publicación · "
          f"{len(divergent)} propuestas con cambios posteriores en su base")
    if missing:
        print("Comprobar · "+", ".join(missing[:12]))


def follow(role, resume, recoveries=0, update=False):
    if problem := clientes8.available(role):
        raise jornada.Halt(problem)
    if not META.exists() and role != LEAD:
        raise jornada.Halt("Abre primero ./equipo octava astra-1")
    path = taller8.directory(ROOT/BASE/role)
    log,boot = path/"actividad.log", path/"sesion.log"
    observe_only = False
    if update:
        if not META.exists() or not live(role):
            raise jornada.Halt("Sin supervisor activo para actualizar. Comprueba ./equipo estado")
        print(f"{role} · esperando a que termine su encargo para actualizar", flush=True)
        try:
            update = handoff(role)
        except KeyboardInterrupt:
            if (path/"detener").exists():
                print(f"Relevo interrumpido · comprueba ./equipo estado antes de repetir ./equipo octava {role}")
            return 130
        observe_only = not update
    print(f"La Horda · {role} · {clientes8.MODELS[role]} · Ctrl+C pausa esta cola.",flush=True)
    proc = None
    start = time.monotonic()
    position = log.stat().st_size if log.exists() else 0
    watch = live(role)
    if not watch and (observe_only or (path/"detener").exists() and recoveries):
        return 0
    if watch:
        print("Ya está activo · " + detail(ronda.read(path/"estado.json")),flush=True)
    else:
        cmd = [sys.executable, "-B", str(ROOT/"equipo"), "octava", role, "--supervisor"]
        if resume:
            cmd.append("--reanudar")
        if update:
            cmd.append("--actualizar")
        env = dict(os.environ)
        env.pop("NAN_API_KEY", None)
        with boot.open("wb") as trace:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=trace, stderr=trace,
                                    start_new_session=True, env=env)
    try:
        while True:
            running = live(role)
            if log.exists():
                with log.open("rb") as src:
                    src.seek(position)
                    for line in src:
                        print(line.decode(errors="replace"), end="",flush=True)
                        start = time.monotonic()
                    position = src.tell()
            if proc is not None and proc.poll() is not None:
                if proc.returncode and boot.exists():
                    for line in boot.read_text(errors="replace").splitlines()[-3:]:
                        print(line[:300],flush=True)
                    if update and (path/"detener").exists():
                        print(f"Comprueba ./equipo estado antes de reanudar con ./equipo octava {role}", flush=True)
                if (proc.returncode < 0 and recoveries < 3 and META.exists()
                        and not STOP.exists() and not (path/"detener").exists()):
                    delay = (5,20,120)[recoveries]
                    print(f"Interrupción del supervisor · recuperación en {delay} s",flush=True)
                    try:
                        sleep(role, delay)
                    except Paused:
                        return 0
                    return follow(role, False, recoveries+1)
                if proc.returncode == 0 and running:
                    proc = None
                else:
                    return int(proc.returncode != 0)
            elif not running and proc is None:
                return 0
            if time.monotonic()-start > 30:
                info = ronda.read(path/"estado.json")
                print(f"{role} · {detail(info)} · "
                      f"{int(time.time()-info.get('since',time.time()))} s",flush=True)
                start = time.monotonic()
            time.sleep(0.5)
    except KeyboardInterrupt:
        if live(role):
            with ronda.control():
                pause(role, "Pausa desde la terminal")
        elif proc and proc.poll() is None:
            proc.terminate()
        return 130


def renew_active():
    """Orden manual del administrador. Cada relevo conserva su propio seguimiento."""
    if not META.exists():
        raise jornada.Halt("No hay jornada en curso")
    meta = ronda.read(META)
    turnos8.validate(ROOT, meta)
    if STOP.exists() or "Z03" in meta["done"] or time.time() >= meta["end"]-turnos8.FINISH:
        raise jornada.Halt("La jornada está en pausa o en cierre")
    pending = []
    unconfirmed = []
    for role in ROLES:
        folder = BASE/role
        state = ronda.read(folder/"estado.json")
        marker = folder/"detener"
        if marker.exists() and marker.read_text().strip() == HANDOFF:
            unconfirmed.append(role)
            continue
        if (not live(role) or (folder/"detener").exists() or up_to_date(state, meta)
                or state.get("status") not in ("activo", "espera")):
            continue
        try:
            with ronda.coordinator(folder/".relevo.lock"):
                pending.append(role)
        except BlockingIOError:
            unconfirmed.append(role)
    for role in unconfirmed:
        print(f"{role} · relevo en curso sin confirmar · consulta ./equipo estado", flush=True)
    if not pending:
        print("Sin otros supervisores activos por renovar")
        return 0
    cmd = [sys.executable, "-B", str(ROOT/"equipo"), "octava"]
    env = dict(os.environ)
    env.pop("NAN_API_KEY", None)
    # Comprobar el gestor antes de pedir la salida de un solo supervisor.
    subprocess.run([*cmd, "--comprobar"], env=env, check=True, timeout=30)
    workers = {}
    for role in pending:
        # La orden individual vuelve a comprobar la firma, la pausa, el
        # bloqueo y la llamada en curso. Nunca reanuda una cola detenida.
        with (BASE/role/"relevo.log").open("ab") as trace:
            workers[role] = subprocess.Popen([*cmd, role, "--actualizar"], env=env,
                stdin=subprocess.DEVNULL, stdout=trace, stderr=trace, start_new_session=True)
        print(f"{role} · relevo solicitado", flush=True)
    failed = False
    while workers:
        for role, proc in list(workers.items()):
            folder = BASE/role
            if live(role) and up_to_date(ronda.read(folder/"estado.json"), meta):
                print(f"{role} · plazo cargado hasta {jornada.stamp(meta['end'])}", flush=True)
            elif proc.poll() is not None:
                print(f"{role} · comprueba {folder}/relevo.log", flush=True)
                failed = True
            else:
                continue
            del workers[role]
        if workers:
            time.sleep(1)
    return int(failed)


def preview():
    bloques8.validate(ROOT)
    if META.exists():
        meta = ronda.read(META)
        turnos8.check_time(meta)
        print(f"La Horda · Octava jornada · fin máximo {jornada.stamp(meta['end'])} · 2 horas de cierre")
    else:
        print("La Horda · Octava jornada · 15 horas compartidas · 2 de cierre")
    print("Consulta local sin iniciar el reloj ni consumir cuota.")
    print(f"15 vistas con mejoras · 13 sin cambios · plan {turnos8.signature(ROOT)[:12]}")
    for role in ROLES:
        count = len(bloques8.JOBS.get(role,()))
        desc = f"{count} encargos" if count else "revisión por versión"
        if role in ("astra-4","astra-5"):
            desc += " · opcional"
        print(f"./equipo octava {role:<10} · {clientes8.MODELS[role]} · {desc} · "
              f"{clientes8.available(role) or 'instalado'}")
    print(recursos8.probe(ROOT))
    print("Comprueba el grupo con ./equipo octava --comprobar. Pi y OpenCode usan sus sesiones locales.")


def nan_local():
    """Comprobar solo la instalación de los clientes seleccionados."""
    print("NaN · revisión local de programas · sin consultar la cuenta ni el saldo")
    missing = False
    for role in NAN:
        problem = clientes8.available(role)
        missing |= bool(problem)
        print(f"./equipo octava {role} · {clientes8.EXECUTABLES[role]} · "
              f"{clientes8.MODELS[role]} · {problem or 'instalado'}")
    return int(missing)


def main(argv):
    parser = argparse.ArgumentParser(prog="./equipo octava")
    parser.add_argument("role", choices=ROLES, nargs="?")
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--actualizar-activas", action="store_true",
                         help="Renovar solo las ventanas activas con un plazo anterior")
    for name in ("ver","estado","verificar","detener","comprobar","postgres","nan","supervisor"):
        options.add_argument("--"+name, action="store_true",
                             help=argparse.SUPPRESS if name=="supervisor" else None)
    parser.add_argument("--reanudar",action="store_true")
    parser.add_argument("--actualizar",action="store_true")
    args = parser.parse_args(argv)
    if args.actualizar_activas and (args.role or args.actualizar or args.reanudar):
        parser.error("Usa ./equipo octava --actualizar-activas sin otras opciones")
    if args.actualizar and (not args.role or args.reanudar or args.detener):
        parser.error("Usa ./equipo octava AGENTE --actualizar en una ventana nueva")
    if ((args.role and (args.ver or args.estado or args.verificar or args.comprobar or args.postgres or args.nan))
            or (args.supervisor or args.reanudar) and not args.role or args.reanudar and args.detener):
        parser.error("Usa una orden por ventana o consulta ./equipo octava --ver")
    os.chdir(ROOT)
    os.umask(0o077)
    try:
        paths()
        if args.actualizar_activas:
            try:
                return renew_active()
            except KeyboardInterrupt:
                print("Los relevos solicitados siguen en sus ventanas · consulta ./equipo estado")
                return 130
        if args.comprobar or args.supervisor:
            result = recursos8.enter(ROOT,[sys.executable,"-B",str(ROOT/"equipo"),"octava",*argv])
            if result is not None:
                return result
            if args.comprobar:
                s = recursos8.sample(ROOT)
                with tempfile.TemporaryDirectory(dir=temp_parent()) as tmp:
                    subprocess.run([sys.executable, "-B", "-c",
                        "from herramientas import recursos8 as r; from pathlib import Path; r.sample(Path.cwd())"],
                        check=True,timeout=10,env=dict(os.environ,TMPDIR=tmp))
                print(f"Grupo y proceso hijo comprobados · máximo {s['max']//MIB} MiB · "
                      f"regulación {s['high']//MIB} MiB · RAM {s['used_pct']:.1f} % · temporales en disco")
                return 0
            return supervise(args.role,args.reanudar,args.actualizar)
        if args.detener:
            if META.exists():
                if args.role:
                    taller8.directory(BASE/args.role)
                with ronda.control():
                    pause(args.role, "Pausa desde el tablero")
                print("Parada solicitada · "+(args.role or "toda la jornada"))
            else:
                print("Octava jornada sin iniciar")
        elif args.estado or args.verificar:
            if args.verificar:
                bloques8.validate(ROOT)
                print("Reparto y referencias válidos")
            if META.exists():
                meta = ronda.read(META)
                turnos8.check_time(meta)
                if args.verificar:
                    verify(meta)
                print("\n".join(summary(meta)))
            else:
                print("Octava jornada sin iniciar")
        elif args.postgres:
            print(cuarta.probe())
        elif args.nan:
            return nan_local()
        elif args.role:
            return follow(args.role, args.reanudar, update=args.actualizar)
        else:
            preview()
        return 0
    except (OSError, jornada.Halt, Retry, recursos8.Unsafe, ValueError, TypeError, KeyError,
            subprocess.SubprocessError) as e:
        print(f"La Horda · {e}", file=sys.stderr,flush=True)
        return 1
