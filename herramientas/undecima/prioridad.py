"""La Horda · Prioridad de publicación de grupos completos, sin cambiar las reservas."""
from collections import defaultdict

from herramientas import turnos8
from herramientas.undecima import clientes, componentes, paralelo


TOPE_LECTURAS = 3


def secundarios(meta, role=None):
    """Los contrastes automáticos tienen un cupo. Las revisiones del plan siguen disponibles."""
    return {k for k in turnos8.backlog(meta) if meta["done"][k].get("contraste")
            and meta["done"][k]["role"] in clientes.READERS
            and (role is None or role == meta["done"][k]["role"])}


def reabrir(meta):
    """Una nueva comprobación local permite presentar de nuevo solo sus expedientes."""
    pendientes = set(meta.get("upgrade", {}).get("revisar", ()))
    for entry in meta["done"].values():
        if entry["role"] == clientes.LEAD:
            pendientes.difference_update(entry.get("validacion_local", ()))
    return pendientes


def _bloqueos(meta, revisados):
    """Priorizar las decisiones que liberan un taller o completan un requisito."""
    colas = meta["queue"]
    ocupados = set(meta["done"]) | set(meta.get("omitted", ()))
    ocupados.update(t["job"] for t in colas.values() if "job" in t)
    pendientes = set(turnos8.backlog(meta))
    reservas = defaultdict(set)
    for k in pendientes:
        for archivo in meta["done"][k]["changed"]:
            reservas[archivo].add(k)
    for rol in (*clientes.CLAUDE, *clientes.EDITORS):
        if rol in colas:
            continue
        propias = paralelo.pendientes(meta, rol)
        if len(propias) >= paralelo.LIMITE:
            yield [{k} for k in propias]
            continue
        opciones = []
        for key, _, archivos, deps in paralelo.opciones(meta, rol, ocupados):
            if componentes.PLANOS.get(key, key).startswith("R"):
                continue
            requisitos = set()
            for dep in deps:
                if paralelo.cumplida(meta, dep):
                    continue
                if dep in pendientes:
                    requisitos.add(dep)
                elif dep in componentes.PARTES:
                    requisitos.update(p for p, *_ in componentes.PARTES[dep] if p in pendientes)
            requisitos.update(k for n in archivos for k in reservas[n])
            if requisitos and requisitos not in opciones:
                opciones.append(requisitos)
        if opciones:
            yield opciones


def elegibles(meta, libres, ahora):
    """Volver a pendientes que inmovilizan talleres con una espera creciente entre intentos."""
    nuevos = {k for k in libres if meta["seen"].get(k, 0) < (3 if meta["done"][k].get("heredada") else 2)}
    nuevos.update(reabrir(meta).intersection(libres))
    restantes = libres - nuevos
    if not restantes:
        return nuevos
    bloquean = {k for opciones in _bloqueos(meta, {}) for grupo in opciones for k in grupo}
    ultimas = {}
    for entry in meta["done"].values():
        if entry["role"] == clientes.LEAD:
            for k in entry.get("batch_ids", ()):
                ultimas[k] = max(ultimas.get(k, 0), entry["time"])
    for k in restantes & bloquean:
        ultimo = ultimas.get(k, meta["done"][k]["time"])
        espera = min(3600, 900 * max(1, meta["seen"][k] - 1))
        if ahora - ultimo >= espera or any(
                k in v["review_ids"] and v["time"] > ultimo for v in meta["reviews"].values()):
            nuevos.add(k)
    return nuevos


def seleccionar(meta, grupos, revisados, preparados, *, cierre=False):
    """Devuelve nombres de grupos libres. Los lotes ya reservados se conservan aparte."""
    registros = meta["done"]
    consolidados = set(preparados.values())
    bloqueos = [] if cierre else list(_bloqueos(meta, revisados))
    prioridad_local = reabrir(meta)
    secundarios_pendientes = secundarios(meta)
    liberan = {k for opciones in bloqueos for grupo in opciones for k in grupo}
    if not cierre:
        # Una decisión sobre la base o el parche desbloquea el turno siguiente.
        # Los informes secundarios quedan guardados para cuando haya margen.
        if any(not set(ids) <= secundarios_pendientes for ids in grupos.values()):
            grupos = {g:ids for g, ids in grupos.items() if not set(ids) <= secundarios_pendientes}
        if any(prioridad_local.intersection(ids) for ids in grupos.values()):
            grupos = {g:ids for g, ids in grupos.items() if prioridad_local.intersection(ids)}
    # Una de cada cuatro veces empieza la entrega que más lleva sin entrar en
    # un lote. Un PENDIENTE vuelve al final de esa rotación.
    ultima = {}
    turnos = 0
    for entrega in registros.values():
        if entrega["role"] == clientes.LEAD and entrega.get("batch_ids"):
            turnos += 1
            ultima.update(dict.fromkeys(entrega["batch_ids"], turnos))

    resultado = []
    for lector, limite in ((False, 9 if cierre else 3), (True, 6 if cierre else 2)):
        disponibles = {g for g, ids in grupos.items()
                       if (registros[ids[0]]["role"] in clientes.READERS) == lector}
        rotacion = (turnos % 4 == 3 and not cierre
                    and not any(liberan.intersection(grupos[g]) or "Y30A" in grupos[g] for g in disponibles))
        elegidos = set()

        def prioridad(grupo):
            ids = grupos[grupo]
            antiguedad = min((ultima.get(k, 0), registros[k]["time"]) for k in ids)
            if rotacion:
                return (*antiguedad, grupo)
            # Al elegir un grupo se recalcula el efecto del siguiente. Cada
            # cola liberada cuenta una vez aunque vuelva a tener varios encargos.
            despues = elegidos.union(ids)
            libres = sum(any(t <= despues for t in alternativas) for alternativas in bloqueos)
            avances = sum(any(not t.isdisjoint(ids) for t in opciones) for opciones in bloqueos)
            vistas = min(meta["seen"].get(k, 0) for k in ids)
            return (not prioridad_local.intersection(ids), "Y30A" not in ids,
                    -libres / len(ids), -libres, -avances, vistas >= 2,
                    any(k.startswith("E") for k in ids),
                    grupo not in consolidados, not all(k in revisados for k in ids),
                    not any(registros[k]["changed"] for k in ids), vistas, *antiguedad, grupo)

        while candidatos := [g for g in disponibles if len(elegidos) + len(grupos[g]) <= limite]:
            grupo = min(candidatos, key=prioridad)
            resultado.append(grupo)
            disponibles.remove(grupo)
            elegidos.update(grupos[grupo])
            bloqueos = [opciones for opciones in bloqueos if not any(t <= elegidos for t in opciones)]
            rotacion = False
    return resultado
