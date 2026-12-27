"""Reparto de La Horda. Las admisiones y los cambios de estado usan el control común."""
from hashlib import sha256
import json
import math
from pathlib import Path

from herramientas import jornada, recursos8, turnos8
from herramientas.publicacion10 import prioridad, continuidad, publicar
from herramientas.decima import bloques, clientes, taller, revisar, integrar, legado
from herramientas.decima.clientes import LEAD, INTEGRATOR, CLAUDE, EDITORS, READERS, NAN, ROLES

from herramientas.ampliacion10.plazo import DURATION, FINISH, check_time, diferir, limite, pendientes

MAX_TOTAL, MAX_NAN = 6, 5
MIB = recursos8.MiB
LIMIT = {LEAD: 3600, INTEGRATOR: 1400, revisar.ROLE: 900, **dict.fromkeys(CLAUDE, 1350), **dict.fromkeys(EDITORS, 1200),
         **dict.fromkeys(READERS, 900)}
# Los dos clientes del mismo proveedor conservan ventanas de arranque separadas.
PROFILE = {LEAD: LEAD, INTEGRATOR: INTEGRATOR, revisar.ROLE: 'astra-2', **dict.fromkeys(CLAUDE, 'opus'), 'qwen4': 'qwen4',
           'qwen4-max': 'qwen4-max', 'max-integridad': 'qwen4-max', 'kimi': 'qwen4-max',
           'deepseek-datos': 'deepseek', 'deepseek': 'deepseek'}
INTERVAL = {role: turnos8.COOLDOWN[PROFILE[role]] for role in NAN}
CLOSING = [
    ('Z01', 'Integra y resuelve los lotes pendientes. Comprueba la versión y las revisiones '
     'independientes de identidad, permisos, consumo e integridad. Registra los límites de cada prueba.', ()),
    ('Z02', 'Ejecuta ./piloto probar una vez y el recorrido integrado desde una pregunta nueva hasta abrir una tarea. Repite los casos dirigidos '
     'de PostgreSQL, HTTP y las 28 vistas en serie cuando el entorno lo permita. Documenta omisiones.', ()),
    ('Z03', 'Cierra con ./piloto tablero, huellas, ensayos, reproducción y resultados en '
     'docs/tareas/evidencias/ronda-10-cierre.md. Identifica omisiones y distingue cliente externo '
     'independiente, transporte simulado y validación pendiente. No inicies desarrollo nuevo.', ()),
]
CUTOFF = {'Z01': 3600, 'Z02': 1200, 'Z03': 0}


def signature(root):
    plan = [clientes.MODELS, bloques.JOBS, list(ROLES)]
    result = sha256(json.dumps(plan, sort_keys=True).encode())
    files = [root / p for p in ('decima', 'PLAN.txt', 'AGENTS.md', 'docs/equipo/decima.md',
                                'relevos-locales/revision-08/REVISION.md')]
    for folder in ('herramientas', 'herramientas/novena', 'herramientas/decima', 'herramientas/publicacion10',
                   'herramientas/ampliacion10'):
        files.extend(sorted((root / folder).glob('*.py')))
    for path in files:
        result.update(str(path.relative_to(root)).encode() + b'\0' + sha256(taller.read_bytes(path)).digest())
    return result.hexdigest()


def create(root, now):
    bloques.validate(root)
    meta = dict(start=now, end=now+DURATION, signature=signature(root), roles=list(ROLES),
                published=taller.snapshot(root), queue={}, done={}, attempts={}, last={},
                peak={}, next_start=now, cooldown=0, retry_at={}, decisions={}, seen={}, omitted={}, reviews={},
                integrations={}, usage_steps={})
    legado.cargar(root, meta)
    return meta


def validate(root, meta):
    check_time(meta, None)
    if (meta['roles'] != list(ROLES) or not meta['published'] or meta['signature'] != signature(root)):
        raise jornada.Halt('Cambió la configuración de la décima jornada. Se conservan las entregas')


def held(meta):
    result = continuidad.esperando(meta)
    for role, key in ((revisar.ROLE, "review_ids"), (INTEGRATOR, "merge_ids")):
        ticket = meta["queue"].get(role, {})
        if ticket.get("busy"):
            result.update(ticket[key])
            if role == INTEGRATOR:
                # También reservar parches distintos que cambiarían la misma base.
                files = set(ticket["refs"])
                result.update(k for k in turnos8.backlog(meta)
                              if files.intersection(meta["done"][k]["changed"]))
    return result


def batch(root, meta, *, cierre=False):
    """Citar las huellas de base de los parches y avisar si se ha integrado otra versión."""
    reviewed = revisar.current(meta)
    combined = integrar.current(meta)
    occupied = held(meta)
    pinned = meta["queue"].get(LEAD,{}).get("batch_ids")
    pending = [k for k in turnos8.backlog(meta) if k not in occupied]
    if pinned is not None:
        if not set(pinned).issubset(pending):
            raise jornada.Halt("El lote de Astra 1 perdió una reserva")
        pending = pinned
    # Enviar siempre un lote completo a la misma sesión de Astra 1.
    groups = {}
    for key in pending:
        job = combined.get(key)
        if job:
            members = meta["integrations"][job]["merge_ids"]
            if set(members).issubset(pending):
                groups[job] = members
        else:
            groups[key] = [key]
    # Un reintento conserva su lote, incluso si procede del reparto anterior.
    elegidos = list(groups) if pinned is not None else prioridad.seleccionar(
        meta, groups, reviewed, combined, cierre=cierre)
    result, lines = [], []
    for group in elegidos:
        members = groups[group]
        if members[0] in combined:
            integration = meta["integrations"][group]
            if integrar.verify(root,meta,group,integration):
                raise jornada.Halt("Cambió la base del lote de Astra 3")
            path = taller.BASE/INTEGRATOR/group
            c, p = 'C'+group[1:], 'P'+group[1:]
            if c in meta.get('dictamenes', {}):
                lines.append(f"Segunda lectura · {taller.BASE}/{revisar.ROLE}/{c}/informe.md")
            if p in meta.get('publicaciones', {}):
                lines.append(f"Ensayo pendiente de resolver · {taller.BASE}/{INTEGRATOR}/{p}/informe.md")
            lines.append(f"Astra 3 · {group} · {path}/cambios.diff y {path}/informe.md · "
                         f"decidir por separado {', '.join(members)}")
        for k in members:
            entry = meta["done"][k]
            conflict = taller.verify(root,k,entry)
            path = taller.BASE/entry["role"]/k
            stale = [n for n,h in entry["refs"].items() if meta["published"].get(n) != h]
            extra = ' · revisar la base de ' + ', '.join(conflict or stale) if conflict or stale else ''
            if entry.get("anterior"):
                padre = entry["anterior"]
                extra += (f" · continuación de {padre} sobre {entry['consolidado']} · "
                          f"{meta['decisions'][padre]['state']}. Contrasta toda la base y excluye cambios descartados.")
            if k in reviewed:
                version = reviewed[k]
                revisar.verify(root,version,meta["reviews"][version])
                extra += f' · revisión de {k} en {taller.BASE}/{revisar.ROLE}/{version}/informe.md'
            lines.append(f'{k} · {path}/informe.md' +
                         (f' · {path}/cambios.diff y base.json' if entry['changed'] else '') + extra)
            result.append(k)
    return result, '\n'.join(lines)


def reviews(meta, role):
    """Priorizar cambios integrados. Revisar cada pareja de archivos una vez por versión y lector."""
    allowed = {p for tasks in bloques.JOBS.values() for _, _, names in tasks for p in names
               if Path(p).suffix == '.py'}
    order = ((*EDITORS, LEAD, *CLAUDE) if role == 'qwen4' else (*CLAUDE, LEAD, *EDITORS))
    groups = [(k, entry['goal'], entry['published_changes'])
              for k, entry in reversed(meta['done'].items())
              if entry['role'] == LEAD and entry.get('published_changes')]
    groups = [(k, v["goal"], v["published_changes"]) for k,v in reversed(meta.get("publicaciones", {}).items())
              if v["published_changes"]] + groups
    groups.extend(job for owner in order for job in bloques.JOBS[owner])
    for origin, goal, names in groups:
        paths = [p for p in dict.fromkeys(names) if p in allowed and p in meta['published']]
        for pos in range(0, len(paths), 2):
            refs = turnos8.references(meta, paths[pos:pos+2])
            key = sha256(json.dumps(refs, sort_keys=True).encode()).hexdigest()[:16]
            yield f'{role}-{key}', f'{origin} · {goal}', refs


def choose(meta, role, now, active):
    posterior = diferir(meta, role, now)
    if posterior and now >= limite(meta, role):
        return None, 'Nueve horas cumplidas'
    left = (limite(meta, role) + FINISH if posterior else meta['end']) - now
    closing = left <= FINISH
    if left <= 0 or ('Z03' in meta['done'] and not posterior):
        return None, 'Plazo cumplido o cierre registrado'
    if closing and role != LEAD:
        return None, 'Tiempo reservado al cierre de Astra'
    if now >= limite(meta, role):
        return None, 'Plazo original de programación cumplido'
    queue = meta['queue']
    editing = role in CLAUDE or role in EDITORS
    reservations = {n for worker, item in queue.items() if worker != role
                    and worker not in (LEAD, *READERS)
                    and ((worker in active and item.get('busy')) or item.get('etapas'))
                    for n in item['refs']}
    aux = queue.get(INTEGRATOR, {})
    if role == LEAD and aux.get('busy') and aux.get('publicar'):
        return None, 'Esperando el turno exclusivo de publicación de Astra 3'
    if role == INTEGRATOR and aux.get('publicar'):
        if LEAD in queue or any(integrar.current(meta).get(k) != aux['lote'] for k in aux['merge_ids']):
            meta['omitted'][aux['job']] = 'Astra 1 recupera la decisión sobre la nueva versión'
            del queue[role]
    elif role == INTEGRATOR and role in queue and not integrar.valid(meta,queue[role]):
        meta["omitted"][queue[role]["job"]] = "Nueva base o decisión de Astra 1. Se conserva la copia anterior."
        del queue[role]
    if role == revisar.ROLE and role in queue:
        previous = queue[role]
        reserved = set(queue.get(LEAD, {}).get("batch_ids", ()))
        if queue.get(INTEGRATOR, {}).get("busy"):
            reserved.update(queue[INTEGRATOR]["merge_ids"])
        if (reserved.intersection(previous["review_ids"]) or
                'lote' in previous and any(integrar.current(meta).get(i) != previous['lote']
                                            for i in previous['review_ids']) or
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
    used = set(meta['done']) | set(meta.get('diferidas', ())) | {q['job'] for q in queue.values()} | set(meta['omitted'])
    pending = turnos8.backlog(meta)
    # Un solo turno breve de pruebas entre dos entregas del líder.
    if role in (LEAD, INTEGRATOR) and not closing and left > FINISH+100 and (
            INTEGRATOR in active and INTEGRATOR not in queue and meta.get('retry_at', {}).get(INTEGRATOR,0) <= now):
        ultima = max((v.get('time',0) for v in meta.get('publicaciones',{}).values()), default=-1)
        lider = max((v.get('time',0) for v in meta['done'].values() if v['role']==LEAD), default=0)
        if ultima < lider and (candidato := publicar.siguiente(meta)):
            if role == INTEGRATOR:
                return candidato, ''
            return None, 'Esperando la publicación prioritaria de Astra 3'
    if role == INTEGRATOR:
        return integrar.choose(meta)
    if role == revisar.ROLE:
        if candidato := publicar.siguiente(meta, lectura=True):
            return candidato, ''
        return revisar.choose(meta)
    if role != LEAD:
        reviewed = revisar.current(meta)
        own = [k for k in pending if meta["done"][k]["role"] == role and not meta["done"][k].get("heredada")]
        if role in READERS and len(own) >= 4:
            return None, 'Esperando decisiones sobre las revisiones anteriores'
        own = set() if posterior else pendientes(meta, role, own)
        if len(own) >= 12:
            return None, 'Esperando integración de Astra 1 · doce entregas del tramo sin decisión del líder'
        unseen = [k for k in own if k not in reviewed]
        if len(unseen) >= 6:
            return None, 'Esperando que Astra contraste seis entregas'
    if editing:
        anteriores = continuidad.opciones(meta, role)
    if role in READERS:
        candidates = reviews(meta, role)
    else:
        if closing:
            jobs = [j for j in CLOSING if left > CUTOFF[j[0]]]
        else:
            jobs = bloques.JOBS[role]
        # Alternar desarrollo e integración mientras se acumulen propuestas.
        if role == LEAD and not closing:
            free = set(pending) - held(meta)
            unseen = free - set(meta['seen'])
            prepared = {k for k in integrar.current(meta) if k in free and meta['seen'].get(k,0)<2}
            previos = [k for k in meta['done'] if meta['done'][k]['role'] == LEAD]
            en_serie = len(previos) >= 2 and all(k.startswith('X') for k in previos[-2:])
            if (len(unseen) >= 3 or prepared) and not en_serie:
                seq = len(meta['done']) + len(meta['omitted'])
                jobs = [(f'X{seq:04d}', 'Solo integración del lote. Prioriza los archivos que bloquean '
                         'otros talleres y contrasta las revisiones vigentes. Repite las pruebas dirigidas. '
                         'Registra decisiones y deja explícito lo pendiente antes de seguir desarrollando.', ())]
        if not closing and role == LEAD and not any(k not in used for k, *_ in jobs):
            if any(meta['seen'].get(k, 0) < 2 for k in free):
                seq = len(meta['done']) + len(meta['omitted'])
                jobs = [(f'X{seq:04d}', 'Integrar entregas, repetir pruebas y contrastar las bases pendientes.', ())]
        candidates = ((k, goal, turnos8.references(meta, files)) for k, goal, files in jobs)
    blocked = False
    for key, goal, refs in candidates:
        if key in used:
            continue
        if role == LEAD and queue.get(INTEGRATOR,{}).get('busy') and refs.keys() & queue[INTEGRATOR]['refs'].keys():
            blocked = True
            continue
        if editing:
            bases = {anteriores[n] for n in refs if n in anteriores}
            if None in bases or len(bases)>1 or reservations.intersection(refs):
                blocked = True
                continue
            expected = next(files for k, _, files in bloques.JOBS[role] if k == key)
            if not refs or set(refs) != set(expected):
                raise jornada.Halt('Falta un archivo asignado en la versión de trabajo')
        ticket = dict(job=key, goal=goal, refs=refs, tries=0)
        if editing and bases:
            padre, lote = bases.pop()
            ticket.update(anterior=padre, consolidado=lote, lectura=reviewed[padre], role=role)
        return ticket, ''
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
    ticket = meta['queue'][role]
    if ticket.get('etapas') and ticket['tries'] >= 5:
        # Publicar solo las etapas previas que se pudieron reconstruir.
        ticket['parcial'] = 'Reintentos agotados en la etapa siguiente'
        meta['retry_at'][role] = now + 600
        if role in NAN and 'temporal del proveedor' in cause:
            meta['cooldown'] = max(meta['cooldown'], now + 600)
        return 600
    previous = meta['cooldown']
    delay = turnos8.retry(meta, role, now, cause)
    if role in NAN and 'temporal del proveedor' in cause:
        meta['cooldown'] = max(previous, now + delay)
    return delay
