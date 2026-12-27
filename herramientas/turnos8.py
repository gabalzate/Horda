"""Admisión y reparto de la octava jornada. El llamante mantiene el bloqueo de control."""
from collections import deque
from datetime import datetime
from hashlib import sha256
import json
import math
from pathlib import Path
import re

from herramientas import bloques8, clientes8, jornada, max8, recursos8, ronda, taller8
from herramientas.taller8 import BASE, LEAD, LIMITED, NAN, READERS, is_review

DURATION = 15 * 3600
FINISH = 2 * 3600
# Ampliación única autorizada para la octava jornada ya iniciada en Bogotá.
EXTENDED_START = datetime.fromisoformat("2026-12-18T13:30:06.753053-05:00").timestamp()
EXTENDED_END = datetime.fromisoformat("2026-12-19T09:00:00-05:00").timestamp()
ROLES = (LEAD, "astra-2", "astra-3", "opus", "qwen4", "deepseek", "qwen4-max", "astra-4", "astra-5")
MIB = 1024**2
# MiB al arrancar y tras estabilizarse. El integrador siempre conserva su margen.
RESERVE = {LEAD: 1050, "opus": 600, "deepseek": 350, "qwen4": 450, "qwen4-max": 450}
STEADY = {LEAD: 1050, "opus": 300, "deepseek": 200, "qwen4": 350, "qwen4-max": 375}
WINDOW = 75
FRESH = 6
PENDING = 6
LIMIT = {"opus": 1350, "deepseek": 900, "qwen4": 900, "qwen4-max": 1200}
COOLDOWN = {"qwen4": 60, "deepseek": 30, "qwen4-max": 90}
CLOSING = (
    ("Z01", "Cierre técnico. Integra propuestas pendientes, valida contratos, revisiones sensibles y reintentos. "
            "Detalla qué parches se aceptan y por qué, y qué queda fuera.", ()),
    ("Z02", "Cierre de pruebas. Ejecuta ./piloto probar una vez, con TMPDIR privado en disco. Comprueba las 28 "
            "vistas de pruebas.revision_septima con Firefox en serie y documenta resultados, omisiones y regresiones. "
            "Corrige lo reproducible en tu alcance y repite pruebas dirigidas.", ()),
    ("Z03", "Entrega final. Revisa ./piloto tablero, confirma las pruebas y correcciones, inventario SHA-256, "
            "estado de integración, tareas bloqueadas, recuperación e instrucciones de demostración. Guarda el cierre "
            "en docs/tareas/evidencias/ronda-08-cierre.md. No emprendas nuevos desarrollos.", ()),
)


def signature(root):
    data = sha256()
    data.update(json.dumps([clientes8.MODELS, bloques8.JOBS], sort_keys=True).encode())
    paths = [root/p for p in ("equipo", "PLAN.txt", "AGENTS.md", "docs/equipo/octava.md",
                              taller8.ACUERDOS, taller8.ACUERDOS.with_name("REVISION.md"))]
    paths.extend(sorted((root/"herramientas").glob("*.py")))
    for p in paths:
        data.update(p.name.encode()+b"\0"+taller8.read_bytes(p))
    return data.hexdigest()


def deadline(start):
    if type(start) not in (int, float) or not math.isfinite(start):
        raise jornada.Halt("Inicio de jornada inválido")
    return EXTENDED_END if start == EXTENDED_START else start + DURATION


def check_time(meta, expected=None):
    if (meta["end"] != deadline(meta["start"])
            or meta.get("original_end") != meta["start"] + DURATION
            or expected is not None and (meta["start"], meta["end"]) != expected):
        raise jornada.Halt("El plazo de la jornada cambió. Se conserva el trabajo")


def create(root, now):
    bloques8.validate(root)
    return dict(start=now, original_end=now+DURATION, end=deadline(now), signature=signature(root), roles=list(ROLES),
                published=taller8.snapshot(root), queue={}, done={}, attempts={}, last={},
                peak={}, next_start=now, cooldown=0, retry_at={}, decisions={}, seen={}, omitted={})


def validate(root, meta):
    check_time(meta)
    if (meta["roles"] != list(ROLES)
            or not meta["published"] or meta["signature"] != signature(root)):
        raise jornada.Halt("El plazo, el reparto o el supervisor cambiaron. Se conserva la jornada")


def backlog(meta):
    # Un dictamen pendiente no se confunde con una propuesta integrada.
    return [k for k, v in meta["done"].items() if v["role"] != LEAD and k not in meta["decisions"]]


def batch(root, meta):
    def review(k):
        return is_review(meta["done"][k]["role"], k)
    ids = sorted(backlog(meta), key=lambda k: (meta["seen"].get(k, 0),
                 review(k), meta["done"][k]["time"]))
    patches, reports = [], []
    for k in ids:
        group = reports if review(k) else patches
        if len(group) < (12 if group is reports else 9):
            group.append(k)
    result = []
    for k in patches+reports:
        entry = meta["done"][k]
        conflict = taller8.verify(root, k, entry)
        path = BASE/entry["role"]/k
        stale = [n for n,h in entry["refs"].items() if meta["published"].get(n) != h]
        extra = f" · cambió la base de {', '.join(conflict or stale)}" if conflict or stale else ""
        result.append(f"{k} · {path}/informe.md" +
                      (f" · {path}/cambios.diff y base.json" if entry["changed"] else "") + extra)
    return patches+reports, "\n".join(result)


def decisions(meta, batch_ids, text, job):
    for ident in batch_ids:
        meta["seen"][ident] = meta["seen"].get(ident, 0)+1
    for state, ident, why in re.findall(
            r"(?m)^(ACEPTO|DESCARTO|PENDIENTE)[ \t]+([A-Za-z0-9-]+)[ \t]+([^\n]+)$", text):
        if ident in batch_ids and why.strip() and state != "PENDIENTE":
            meta["decisions"][ident] = dict(state=state, job=job, reason=why[:400])


def references(meta, files):
    return {name: meta["published"][name] for name in files if name in meta["published"]}


def reviews(meta, role):
    """Una sola revisión por enfoque y versión para las dos colas de lectura."""
    if role not in READERS:
        return
    groups = []
    for k, item in reversed(meta["done"].items()):
        if item["role"] == LEAD and item.get("published_changes"):
            groups.append((k, item["goal"], tuple(item["published_changes"])+tuple(item["refs"])))
    order = ("astra-4", "astra-5", "opus") if role == "qwen4" else (LEAD, "astra-2", "astra-3")
    groups.extend(job for owner in order for job in bloques8.JOBS[owner])
    allowed = {p for tasks in bloques8.JOBS.values() for _,_,names in tasks for p in names}
    for origin, goal, names in groups:
        # Las altas de archivos requieren contrastar la lista autorizada antes de compartirlos.
        names = tuple(dict.fromkeys(n for n in names if n in allowed and n in meta["published"]
                                   and Path(n).suffix in {".py", ".html", ".css", ".js", ".po"}))
        width = 2
        for idx in range(0, len(names), width):
            refs = references(meta, names[idx:idx+width])
            key = sha256(json.dumps([goal,refs], sort_keys=True).encode()).hexdigest()[:16]
            yield f"{role}-{key}", f"{origin} · {goal}", refs


def choose(meta, role, now, active):
    """Asignar una unidad libre. Las colas opcionales ausentes ceden tareas sin duplicarlas."""
    left = meta["end"] - now
    queue = meta["queue"]
    if left <= 0 or "Z03" in meta["done"]:
        return None, "Fin del plazo o cierre registrado"
    closing = left <= FINISH
    if closing and role != LEAD:
        return None, "Tiempo reservado al cierre de Astra 1"
    reserved = {n for worker,q in queue.items() if worker not in (role, LEAD, *READERS)
                and worker in active and q.get("busy") for n in q["refs"]}
    if role in queue:
        old = queue[role]
        cutoff = {"Z01": 3600, "Z02": 1200, "Z03": 0}
        if not closing or left > cutoff.get(old["job"], FINISH):
            if role not in (LEAD,*READERS) and reserved.intersection(old["refs"]):
                return None, "Esperando liberación de archivos del taller"
            return old, ""
        meta["omitted"][old["job"]] = "Paso al cierre. Revisar avance parcial."
        del queue[role]
    held = {q["job"] for q in queue.values()}
    used = set(meta["done"]) | held | set(meta["omitted"])
    if role != LEAD:
        waiting = sum(meta["done"][k]["role"] == role and not meta["seen"].get(k)
                      and (role in READERS or not is_review(role, k)) for k in backlog(meta))
        if waiting >= PENDING:
            kind = "informes" if role in READERS else "propuestas"
            return None, f"Esperando revisión de Astra 1 · {waiting}/{PENDING} {kind} sin revisar"
    if role in READERS:
        candidates = reviews(meta, role)
    else:
        jobs = bloques8.JOBS[role]
        if role == max8.ROLE:
            # Evitar bases obsoletas cuando dos encargos de Max comparten una prueba.
            reserved.update(n for k in backlog(meta) if meta["done"][k]["role"] == role
                            and not is_review(role, k) and not meta["seen"].get(k)
                            for n in meta["done"][k].get("changed", {}))
        if closing:
            jobs = CLOSING
            if left < 1200:
                jobs = CLOSING[-1:]
            elif left < 3600:
                jobs = CLOSING[-2:]
        if not closing and role in ("astra-2", "astra-3"):
            other = "astra-4" if role == "astra-2" else "astra-5"
            if other not in active and now-meta["start"] >= 1800:
                # Alternar para que la cola de reserva no quede postergada hasta el cierre.
                secondary = bloques8.JOBS[other]
                jobs = [j for i in range(max(len(jobs),len(secondary)))
                        for a in (jobs,secondary) for j in a[i:i+1]]
        if not closing and role == LEAD and not any(k not in used for k,*_ in jobs):
            if any(meta["seen"].get(k,0) < 2 for k in backlog(meta)):
                jobs = [(f"X{len(meta['done']):04d}", "Resolver propuestas pendientes y regresiones reproducibles.", ())]
        candidates = ((k,g,references(meta,f)) for k,g,f in jobs)
    blocked = False
    for k,goal,refs in candidates:
        if k in used:
            continue
        if role != LEAD and role not in READERS and reserved.intersection(refs):
            blocked = True
            continue
        if role == max8.ROLE:
            max8.check(k, refs)
        if role in LIMITED and not refs:
            raise jornada.Halt("Archivos del taller ausentes en la versión actual")
        ticket = dict(job=k, goal=goal, refs=refs, tries=0)
        return ticket, ""
    if blocked:
        return None, "Esperando liberación de archivos del taller o de una propuesta anterior"
    if role in READERS or role in (LEAD,"astra-2","astra-3"):
        return None, "Esperando una nueva versión para revisar" if role in READERS else "Esperando nuevas entregas"
    return None, "Trabajo disponible completado"


class Window:
    """Muestras de un supervisor, incluso entre dos encargos del mismo grupo."""

    def __init__(self):
        self.values = deque(maxlen=256)
        self.scope = None

    def observe(self, sample, tick):
        if self.scope != sample["scope"]:
            self.values.clear()
            self.scope = sample["scope"]
        while self.values and tick - self.values[0][0] >= WINDOW:
            self.values.popleft()
        self.values.append((tick, sample["scope_current"]))
        sample.update(taken=tick, recent=max(value for _, value in self.values))


def measured(ticket, sample, tick):
    """Solo descontar memoria de la llamada actual, con una medición reciente."""
    return (ticket.get("scope") and ticket["scope"] == sample.get("scope")
            and ticket.get("job") == sample.get("job") and "recent" in sample
            and 0 <= tick - sample.get("taken", -FRESH-1) <= FRESH
            and sample["taken"] >= ticket["started"])


def target(role, recent=0, steady=False):
    floor = STEADY.get(role, 525) if steady else RESERVE.get(role, 650)
    # Las pruebas pesadas solo se autorizan a Astra 1. Mantener la holgura
    # de una ráfaga durante toda la ventana aunque termine el subproceso.
    if role == LEAD and recent >= 825*MIB:
        floor = 1400
    return max(floor*MIB, recent * 6 // 5, recent + 80*MIB)


def projection(meta, role, live, sample, tick, lead_ready=0):
    reserve = target(role, sample.get("recent", 0))
    reserve += lead_ready
    counted = 0
    for name, data in live.items():
        ticket = meta["queue"][name]
        if measured(ticket, data, tick):
            goal = target(name, data["recent"], tick-ticket["started"] >= 25)
            reserve += goal
            counted += min(goal, data["scope_current"])
        else:
            # Sin lectura fiable, no descontar ocupación supuesta. También
            # cubre las ventanas anteriores durante una actualización gradual.
            reserve += max(target(name), meta["peak"].get(name, 0)*11//10)
    # Dos hijos pueden haber terminado desde el último pulso individual.
    return reserve - min(counted, sample.get("current", 0))


def admit(meta, role, now, live, sample, *, tick=0, lead_ready=0):
    """Evaluar el arranque después de comprobar que el rol tiene trabajo."""
    if sample["action"] != "run":
        if sample["action"] in ("reduce", "wait"):
            meta["cooling"] = now
        return sample["reason"] or "Presión de recursos"
    if meta.get("cooling"):
        if not sample["calm"]:
            meta["cooling"] = now
        if now-meta["cooling"] < 120:
            return "Esperando dos minutos de estabilidad"
        del meta["cooling"]
    if role in NAN:
        if meta["cooldown"] > now or meta["last"].get(role, 0)+COOLDOWN[role] > now:
            return "Esperando el intervalo de NaN"
        if sum(r in NAN for r in live) >= 2:
            return "Dos consultas de NaN en curso"
    if len(live) >= 6:
        return "Seis llamadas en curso"
    if lead_ready and len(live) >= 5:
        return "Último cupo reservado a Astra 1"
    if meta["next_start"] > now:
        return "Arranque gradual · separación entre llamadas"
    if role in ("astra-4", "astra-5") and now < meta["start"]+75:
        return "Esperando mediciones de las primeras colas"
    reserve = projection(meta, role, live, sample, tick, lead_ready)
    free = recursos8.capacity(sample)
    if free < reserve:
        sample.update(required=reserve, capacity=free)
        return "Esperando margen de memoria"
    return ""


def retry(meta, role, now, cause):
    ticket = meta["queue"][role]
    n = ticket["tries"]
    if n >= 5:
        # Conservar el taller de una tarea que no puede terminar. No gastar el resto del plazo en ella.
        if ticket["job"] == "Z03":
            raise jornada.Halt("Reintentos de cierre agotados. Revisar el avance")
        meta["omitted"][ticket["job"]] = cause
        del meta["queue"][role]
    delay = (20, 60, 120, 300, 600)[min(max(1,n),5)-1]
    if role in NAN and "temporal del proveedor" in cause:
        meta["cooldown"] = now+delay
    meta["retry_at"][role] = now+delay
    return delay
