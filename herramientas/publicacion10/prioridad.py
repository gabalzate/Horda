"""La Horda · Prioridad de publicación de grupos completos, sin cambiar las reservas."""
from collections import defaultdict

from herramientas import turnos8
from herramientas.ampliacion10 import plazo
from herramientas.decima import bloques, clientes


def _bloqueos(meta, revisados):
    """Cada cola tiene varias formas de volver al trabajo. Basta liberar una."""
    ocupados = set(meta["done"]) | set(meta.get("omitted", ()))
    colas = meta["queue"]
    ocupados.update(v["job"] for v in colas.values() if "job" in v)
    pendientes = defaultdict(set)
    reservas = defaultdict(set)
    for k in turnos8.backlog(meta):
        entrega = meta["done"][k]
        if not entrega.get("heredada"):
            pendientes[entrega["role"]].add(k)
        if not meta["seen"].get(k):
            for archivo in entrega["changed"]:
                reservas[archivo].add(k)

    for rol in (*clientes.CLAUDE, *clientes.EDITORS, *clientes.READERS):
        if rol in colas:
            continue
        propias = plazo.pendientes(meta, rol, pendientes[rol])
        if rol in clientes.READERS:
            if len(propias) >= 4:
                yield [{k} for k in propias]
            continue

        # Un encargo independiente ya disponible evita dar prioridad al taller.
        tareas = {frozenset().union(*(reservas[a] for a in archivos))
                  for key, _, archivos in bloques.JOBS.get(rol, ()) if key not in ocupados}
        if not tareas:
            continue
        sin_revisar = propias.difference(revisados)
        if len(propias) >= 12 or len(sin_revisar) >= 6:
            candidatas = sin_revisar if len(sin_revisar) >= 6 else propias
            tareas = {t | {k} for t in tareas for k in candidatas}
        if frozenset() not in tareas:
            yield tareas


def seleccionar(meta, grupos, revisados, preparados, *, cierre=False):
    """Devuelve nombres de grupos libres. Los lotes ya reservados se conservan aparte."""
    registros = meta["done"]
    consolidados = set(preparados.values())
    bloqueos = [] if cierre else list(_bloqueos(meta, revisados))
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
        rotacion = turnos % 4 == 3 and not cierre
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
            return (vistas >= 2, -libres / len(ids), -libres, -avances,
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
