"""Reparto de La Horda. Las admisiones y los cambios de estado usan el control común."""
from hashlib import sha256
import json
import math
import time
from pathlib import Path

from herramientas import jornada, recursos8, turnos8
from herramientas.novena import bloques, clientes, taller, revisar
from herramientas.novena.clientes import LEAD, CLAUDE, EDITORS, READERS, NAN, ROLES

DURATION, FINISH = 15 * 3600, 2 * 3600
MAX_TOTAL, MAX_NAN = 6, 5
MIB = recursos8.MiB
LIMIT = {LEAD: 3600, revisar.ROLE: 900, **dict.fromkeys(CLAUDE, 1350), **dict.fromkeys(EDITORS, 1200),
         **dict.fromkeys(READERS, 900)}
# Los dos clientes del mismo proveedor conservan ventanas de arranque separadas.
PROFILE = {LEAD: LEAD, revisar.ROLE: 'astra-2', **dict.fromkeys(CLAUDE, 'opus'), 'qwen4': 'qwen4',
           'qwen4-max': 'qwen4-max', 'max-integridad': 'qwen4-max', 'glm54': 'qwen4-max',
           'deepseek-datos': 'deepseek', 'deepseek': 'deepseek'}
INTERVAL = {role: turnos8.COOLDOWN[PROFILE[role]] for role in NAN}
CLOSING = [
    ('Z01', 'Integra y resuelve los lotes pendientes. Comprueba la versión y las revisiones '
     'independientes de identidad, permisos, consumo e integridad. Registra los límites de cada prueba.', ()),
    ('Z02', 'Ejecuta ./piloto probar una vez y el recorrido de P1. Repite los casos dirigidos '
     'de PostgreSQL, HTTP y las 28 vistas en serie cuando el entorno lo permita. Documenta omisiones.', ()),
    ('Z03', 'Cierra con ./piloto tablero, huellas, ensayos, reproducción y resultados en '
     'docs/tareas/evidencias/ronda-09-cierre.md. Identifica omisiones y distingue cliente externo '
     'independiente, transporte simulado y validación pendiente. No inicies desarrollo nuevo.', ()),
]
CUTOFF = {'Z01': 3600, 'Z02': 1200, 'Z03': 0}


def signature(root):
    plan = [clientes.MODELS, bloques.JOBS, list(ROLES)]
    result = sha256(json.dumps(plan, sort_keys=True).encode())
    files = [root / p for p in ('novena', 'PLAN.txt', 'AGENTS.md', 'docs/equipo/novena.md',
                                'relevos-locales/revision-08/REVISION.md')]
    for folder in ('herramientas', 'herramientas/novena'):
        files.extend(sorted((root / folder).glob('*.py')))
    for path in files:
        result.update(str(path.relative_to(root)).encode() + b'\0' + sha256(taller.read_bytes(path)).digest())
    return result.hexdigest()


def create(root, now):
    bloques.validate(root)
    return dict(start=now, end=now+DURATION, signature=signature(root), roles=list(ROLES),
                published=taller.snapshot(root), queue={}, done={}, attempts={}, last={},
                peak={}, next_start=now, cooldown=0, retry_at={}, decisions={}, seen={}, omitted={}, reviews={})


def check_time(meta, period):
    if not math.isfinite(meta['start']) or meta['end'] != meta['start'] + DURATION or (
            period and (meta['start'], meta['end']) != period):
        raise jornada.Halt('El plazo de la novena jornada cambió')


def validate(root, meta):
    check_time(meta, None)
    if (meta['roles'] != list(ROLES) or not meta['published'] or meta['signature'] != signature(root)):
        raise jornada.Halt('Cambió la configuración de la novena jornada. Se conservan las entregas')


def batch(root, meta):
    """Citar las huellas de base de los parches y avisar si se ha integrado otra versión."""
    reviewed = revisar.current(meta)
    aux = meta['queue'].get(revisar.ROLE, {})
    in_progress = set(aux.get('review_ids', ())) if aux.get('busy') else set()
    ids = sorted(turnos8.backlog(meta), key=lambda k: (k in in_progress,
                 meta['seen'].get(k, 0), k not in reviewed, meta['done'][k]['time']))
    if meta['end'] - time.time() > FINISH:
        ids = [k for k in ids if k not in in_progress]
    result, lines, count = [], [], {True: 0, False: 0}
    for k in ids:
        entry = meta['done'][k]
        review = entry['role'] in READERS
        if count[review] >= (12 if review else 9):
            continue
        conflict = taller.verify(root, k, entry)
        path = taller.BASE/entry['role']/k
        stale = [n for n,h in entry['refs'].items() if meta['published'].get(n) != h]
        extra = ' · revisar la base de ' + ', '.join(conflict or stale) if conflict or stale else ''
        if k in reviewed:
            version = reviewed[k]
            revisar.verify(root, version, meta['reviews'][version])
            extra += f' · revisión de {k} en {taller.BASE}/{revisar.ROLE}/{version}/informe.md'
        lines.append(f'{k} · {path}/informe.md' +
                     (f' · {path}/cambios.diff y base.json' if entry['changed'] else '') + extra)
        result.append(k)
        count[review] += 1
    return result, '\n'.join(lines)


def reviews(meta, role):
    """Priorizar cambios integrados. Revisar cada pareja de archivos una vez por versión y lector."""
    allowed = {p for tasks in bloques.JOBS.values() for _, _, names in tasks for p in names
               if Path(p).suffix == '.py'}
    order = ((*EDITORS, LEAD, *CLAUDE) if role == 'qwen4' else (*CLAUDE, LEAD, *EDITORS))
    groups = [(k, entry['goal'], entry['published_changes'])
              for k, entry in reversed(meta['done'].items())
              if entry['role'] == LEAD and entry.get('published_changes')]
    groups.extend(job for owner in order for job in bloques.JOBS[owner])
    for origin, goal, names in groups:
        paths = [p for p in dict.fromkeys(names) if p in allowed and p in meta['published']]
        for pos in range(0, len(paths), 2):
            refs = turnos8.references(meta, paths[pos:pos+2])
            key = sha256(json.dumps(refs, sort_keys=True).encode()).hexdigest()[:16]
            yield f'{role}-{key}', f'{origin} · {goal}', refs


def choose(meta, role, now, active):
    left = meta['end'] - now
    closing = left <= FINISH
    if left <= 0 or 'Z03' in meta['done']:
        return None, 'Plazo cumplido o cierre registrado'
    if closing and role != LEAD:
        return None, 'Tiempo reservado al cierre de Astra'
    queue = meta['queue']
    editing = role in CLAUDE or role in EDITORS
    reservations = {n for worker, item in queue.items() if worker != role and worker in active
                    and worker not in (LEAD, *READERS) and item.get('busy') for n in item['refs']}
    if role == revisar.ROLE and role in queue:
        previous = queue[role]
        held = set(queue.get(LEAD, {}).get("batch_ids", ()))
        if (held.intersection(previous["review_ids"]) or
                any(i in meta["decisions"] for i in previous["review_ids"])):
            meta["omitted"][previous["job"]] = "Reasignar el resto tras la intervención de Astra 1"
            del queue[role]
    if role in queue:
        old = queue[role]
        if left > CUTOFF.get(old['job'], FINISH):
            if editing and reservations.intersection(old['refs']):
                return None, 'Esperando liberación del taller'
            return old, ''
        meta['omitted'][old['job']] = 'Cambio de tramo. Revisar el avance parcial.'
        del queue[role]
    used = set(meta['done']) | {q['job'] for q in queue.values()} | set(meta['omitted'])
    pending = turnos8.backlog(meta)
    if role == revisar.ROLE:
        return revisar.choose(meta)
    if role != LEAD:
        reviewed = revisar.current(meta)
        own = [k for k in pending if meta['done'][k]['role'] == role and not meta['seen'].get(k)]
        if len(own) >= 12:
            return None, 'Esperando integración de Astra 1 · máximo de doce sin decisión del líder'
        unseen = [k for k in own if k not in reviewed]
        if len(unseen) >= 6:
            return None, 'Esperando que Astra contraste seis entregas'
    if editing:
        # Un segundo parche sobre texto sin integrar suele perder su base.
        reservations.update(n for k in pending if not meta['seen'].get(k)
                            for n in meta['done'][k]['changed'])
    if role in READERS:
        candidates = reviews(meta, role)
    else:
        if closing:
            jobs = [j for j in CLOSING if left > CUTOFF[j[0]]]
        else:
            jobs = bloques.JOBS[role]
        # Alternar desarrollo e integración mientras se acumulen propuestas.
        if role == LEAD and not closing:
            last = next((k for k in reversed(meta['done']) if meta['done'][k]['role'] == LEAD), '')
            unseen = set(pending) - set(meta['seen']) - set(queue.get(revisar.ROLE, {}).get('review_ids', ()))
            if len(unseen) >= 12 and not last.startswith('X'):
                seq = len(meta['done']) + len(meta['omitted'])
                jobs = [(f'X{seq:04d}', 'Solo integración del lote. Prioriza los archivos que bloquean '
                         'otros talleres y contrasta las revisiones vigentes. Repite las pruebas dirigidas. '
                         'Registra decisiones y deja explícito lo pendiente antes de seguir desarrollando.', ())]
        if not closing and role == LEAD and not any(k not in used for k, *_ in jobs):
            if any(meta['seen'].get(k, 0) < 2 for k in pending):
                seq = len(meta['done']) + len(meta['omitted'])
                jobs = [(f'X{seq:04d}', 'Integrar entregas, repetir pruebas y contrastar las bases pendientes.', ())]
        candidates = ((k, goal, turnos8.references(meta, files)) for k, goal, files in jobs)
    blocked = False
    for key, goal, refs in candidates:
        if key in used:
            continue
        if editing:
            if reservations.intersection(refs):
                blocked = True
                continue
            expected = next(files for k, _, files in bloques.JOBS[role] if k == key)
            if not refs or set(refs) != set(expected):
                raise jornada.Halt('Falta un archivo asignado en la versión de trabajo')
        return dict(job=key, goal=goal, refs=refs, tries=0), ''
    if blocked:
        return None, 'Esperando revisión o liberación de archivos del taller'
    if role in READERS or role == LEAD:
        return None, 'Esperando nuevas entregas o el cierre'
    return None, 'Trabajo disponible completado'


def projection(meta, role, live, sample, tick, lead_ready):
    # La clave de la reserva es la cola, incluso si comparte modelo con otra.
    reserve = turnos8.target(PROFILE[role], sample.get('recent', 0)) + lead_ready
    counted = 0
    for name, data in live.items():
        ticket = meta['queue'][name]
        if turnos8.measured(ticket, data, tick):
            target = turnos8.target(PROFILE[name], data['recent'], tick-ticket['started'] >= 25)
            reserve += target
            counted += min(target, data['scope_current'])
        else:
            reserve += max(turnos8.target(PROFILE[name]), meta['peak'].get(name, 0)*11//10)
    return reserve - min(counted, sample.get('current', 0))


def admit(meta, role, now, live, sample, *, tick, lead_ready=0):
    if sample['action'] != 'run':
        meta['cooling'] = now
        return sample['reason'] or 'Presión de recursos'
    if meta.get('cooling'):
        if not sample['calm']:
            meta['cooling'] = now
        if now - meta['cooling'] < 120:
            return 'Esperando dos minutos de estabilidad'
        del meta['cooling']
    if role in NAN:
        if sum(r in NAN for r in live) >= MAX_NAN:
            return 'Cinco llamadas de NaN en curso'
        if meta['cooldown'] > now or meta['last'].get(role, -math.inf) + INTERVAL[role] > now:
            return 'Esperando el intervalo de NaN'
    if len(live) >= MAX_TOTAL:
        return 'Seis llamadas en curso'
    if lead_ready and len(live) >= MAX_TOTAL-1:
        return 'Último cupo reservado a Astra'
    if meta['next_start'] > now:
        return 'Arranque gradual entre llamadas'
    reserve = projection(meta, role, live, sample, tick, lead_ready)
    free = recursos8.capacity(sample)
    if free < reserve:
        sample.update(required=reserve, capacity=free)
        return 'Esperando margen de memoria'
    return ''


def retry(meta, role, now, cause):
    previous = meta['cooldown']
    delay = turnos8.retry(meta, role, now, cause)
    if role in NAN and 'temporal del proveedor' in cause:
        meta['cooldown'] = max(previous, now + delay)
    return delay
