"""La Horda · Trabajo independiente sobre archivos reservados y versiones trazables."""
from herramientas import jornada, ronda, turnos8
from herramientas.undecima import bloques, componentes, revisar, taller

LIMITE = 3
PARTES = {key: (goal, files, deps) for parts in componentes.PARTES.values()
          for key, goal, files, deps in parts}


def pendientes(meta, role):
    return [k for k in turnos8.backlog(meta)
            if meta["done"][k]["role"] == role and not meta["done"][k].get("heredada")]


def dependencias(key):
    if key in PARTES:
        return PARTES[key][2]
    if key.startswith("E"):
        from herramientas.undecima import reservas
        return next(deps for jobs in reservas.JOBS.values() for k, _, _, deps in jobs if k == key)
    return tuple(d for d in bloques.TASKS[key]["depende_de"].split() if d != "-")


def cumplida(meta, key):
    """Un padre fraccionado solo cuenta una vez, con todas las partes y requisitos."""
    entry = meta["done"].get(key)
    if entry and (base := entry.get("provisional")) and not cumplida(meta, base["original"]):
        return False
    if key in bloques.PREPARATION or key in meta.get("sustituciones", {}):
        return True
    if entry:
        if entry["role"] in taller.LIMITED or entry.get("recupera"):
            return meta["decisions"].get(key, {}).get("state") == "ACEPTO"
        return True
    if key in PARTES:
        parent = componentes.PLANOS[key]
        return ((parent in meta["done"] or parent in meta.get("sustituciones", {}))
                and cumplida(meta, parent))
    return (key in componentes.PARTES and all(cumplida(meta, p) for p, *_ in componentes.PARTES[key])
            and all(cumplida(meta, dep) for dep in dependencias(key)))


def opciones(meta, role, used):
    """Nunca mezclar una entrega completa con la serie de partes del mismo encargo."""
    for parent, goal, files in bloques.JOBS.get(role, ()):
        if (parent in used and (parent not in meta["omitted"] or parent in meta["done"]
                or parent in meta.get("rescates", {}) or parent in meta.get("sustituciones", {}))):
            continue
        parts = componentes.PARTES.get(parent, ())
        if parent not in used and not any(k in used for k, *_ in parts):
            yield parent, goal, files, dependencias(parent)
        for item in parts:
            if item[0] not in used:
                yield item


def _permiso(meta, key, role, reviews):
    original = meta["done"][key]
    review = reviews.get(key)
    return (review and original["role"] == role and not any(
            original.get(k) for k in ("heredada", "parcial", "provisional", "depende_de"))
            and key in meta["reviews"][review].get("bases_provisionales", ())
            and original["refs"].items() <= meta["published"].items()
            and not any(t.get("provisional", {}).get("original") == key
                        for t in (*meta["queue"].values(), *meta["done"].values()))
            and not any(d.get("dictamen") == "ESCALAR" and key in d.get("review_ids", ())
                        for d in meta.get("dictamenes", {}).values()))


def elegir(meta, role, used):
    libres = LIMITE - len(pendientes(meta, role))
    if libres <= 0:
        return None, f"Esperando integración · {LIMITE}/{LIMITE} entregas por decidir"
    ocupados = {n for owner, t in meta["queue"].items() if owner != role
                and (owner in taller.LIMITED or owner == taller.LEAD or "merge_ids" in t and t.get("busy")
                     or t.get("recupera"))
                for n in t["refs"]}
    pending = turnos8.backlog(meta)
    bloqueos, candidatas = [], []
    for key, goal, files, deps in opciones(meta, role, used):
        if ocupados.intersection(files):
            bloqueos.append(key + " espera archivos reservados")
            continue
        falta = {k for k in deps if not cumplida(meta, k)}
        conflictos = {k for k in pending if set(files).intersection(meta["done"][k]["changed"])}
        origen = None
        if falta or conflictos:
            if len(falta) == 1 and falta == conflictos:
                anterior, = falta
                reviews = revisar.current(meta)
                if _permiso(meta, anterior, role, reviews):
                    origen = dict(original=anterior, revision=reviews[anterior])
            if not origen:
                bloqueos.append(key + " espera " + ", ".join(sorted(falta | conflictos)[:3]))
                continue
        parent = componentes.PLANOS.get(key, key)
        refs = turnos8.references(meta, files)
        if set(files) != refs.keys():
            raise jornada.Halt("Falta una referencia del encargo " + key)
        ticket = dict(job=key, goal=goal, refs=refs, tries=0)
        if key != parent:
            ticket["componente"] = parent
            ticket["goal"] += (f" Parte {key} de {parent}. Limita el cambio a este alcance. "
                               "Se comprobará el conjunto cuando se integren todas las partes.")
        if parent in bloques.LEGACY:
            ticket["goal"] += " Referencias heredadas · " + ", ".join(
                "N10-" + k for k in bloques.LEGACY[parent] if "N10-" + k in meta["done"])
        if origen:
            ticket["provisional"] = origen
            ticket["goal"] += (f" Base provisional de {anterior} revisada en {origen['revision']}. "
                               "Entrega solo el incremento. Astra 1 debe revalidarlo antes de integrar.")
        candidatas.append(((bool(origen), parent.startswith("R")), ticket))
    if candidatas:
        return min(candidatas, key=lambda x: x[0])[1], ""
    # Las reservas adicionales se toman solo con trabajo principal bloqueado.
    from herramientas.undecima import reservas
    ocupados.update(n for k in pending for n in meta["done"][k]["changed"])
    for key, goal, files, deps in reservas.JOBS.get(role, ()):
        if (key in used or ocupados.intersection(files) or any(not cumplida(meta, k) for k in deps)
                or any(meta["published"].get(n) in (None, taller.ABSENT) for n in files)):
            continue
        refs = turnos8.references(meta, files)
        taller._check(role, key, refs)
        return dict(job=key, goal=goal, refs=refs, tries=0), ""
    return None, "Esperando " + (bloqueos[0] if bloqueos else "entregas o cierre")


def comprobar(root, meta, role, job, item, *, fijar=False):
    """Fijar al admitir. En reintentos verificar la misma base, incluso tras un descarte."""
    if item.get("componente") != componentes.PLANOS.get(job):
        raise jornada.Halt("Componente de programación incorrecto")
    if job in PARTES or job.startswith("E"):
        taller._check(role, job, item["refs"])
    if "provisional" not in item:
        return
    taller._check(role, job, item["refs"])
    origen = item["provisional"]
    key, v = origen["original"], origen["revision"]
    original = meta["done"].get(key)
    revision = meta["reviews"].get(v)
    if (role not in taller.LIMITED or key not in dependencias(job) or not original or not revision
            or original["role"] != role or original.get("provisional") or original.get("heredada")
            or original.get("parcial") or original.get("depende_de")
            or key not in revision.get("bases_provisionales", ())
            or revision["review_basis"].get(key) != dict(
                original=revisar._original(original), published=original["refs"])):
        raise jornada.Halt("La continuación carece de una revisión independiente de su base")
    if fijar and (not _permiso(meta, key, role, revisar.current(meta))
                  or revisar.current(meta).get(key) != v):
        raise jornada.Halt("Se perdió la vigencia de la revisión")
    revisar.verify(root, v, revision)
    taller.verify(root, key, original)
    comunes = item["refs"].keys() & original["changed"].keys()
    if not comunes:
        raise jornada.Halt("La continuación no comparte cambios con su base")
    for name in comunes:
        body = taller.read_bytes(root / taller.BASE / role / key / "copia" / name)
        version = taller.digest(body)
        if fijar:
            path = root / taller.BASE / "objetos" / version
            if not path.exists():
                ronda.publish(path, body.decode())
            item["refs"][name] = version
        if item["refs"][name] != version or taller.blob(root, version) != body:
            raise jornada.Halt("La copia provisional difiere del original revisado")
