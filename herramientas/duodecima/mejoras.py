"""La Horda · Reparto, correcciones y balance de la duodécima jornada."""
from collections import Counter
from statistics import median

from herramientas import jornada, taller8
from herramientas.duodecima import plan


def anotar_autor(m, k, rol):
    lista = m.setdefault("autores", {}).setdefault(k, [])
    if rol not in lista:
        lista.append(rol)


def tamano(reg, m, t):
    p = reg.recuperar(m["propuestas"][t.id]) if t.id in m["propuestas"] else {}
    cambios = p.get("cambios", {})
    return sum(len(cambios[n].encode()) if n in cambios else len(taller8.read_bytes(reg.root / n))
               for n in t.archivos)


def corregir(m, t, n):
    """El alcance sigue siendo el de la tarea. El diagnóstico no es permiso de escritura."""
    original = m.get("asignadas", {}).get(t.id, t.responsable)
    activos = set(m.get("en_linea", plan.ROLES)) - set(m["pausas"])
    editores = [r for r in (*plan.OPUS, *plan.NAN) if r in activos and
                plan.compatible(t, r, total=m.get("bytes", {}).get(t.id))]
    if not editores:
        return None
    def familia(r):
        return next(i for i, grupo in enumerate((plan.OPUS, plan.FLASH, plan.MAX, ("kimi",))) if r in grupo)
    autores = m.get("autores", {}).get(t.id, [])
    if n == 1:
        preferidos = [original]
    elif n == 2:
        preferidos = [r for r in editores if familia(r) != familia(original) and r not in autores]
    else:
        preferidos = [plan.CORRECCIONES, "opus", "claude-autonomia", "claude-kit"]
    opciones = [r for r in preferidos if r in editores] or editores
    return min(opciones, key=lambda r: (r in m["cola"], r in autores if n > 1 else False,
                                        list(m["correcciones"].values()).count(r)))


def actualizar(reg, m, tareas, ahora):
    """Actualizar únicamente al relevar una sesión quieta. Conservar plazo, dictámenes y entregas."""
    if m.get("optimizado") or m["cola"] or m.get("pendientes") or "publicando" in m:
        raise jornada.Halt("El cambio de reparto requiere una sesión sin turnos en curso")
    m.update(optimizado=True, en_linea=[], autores={}, diagnosticos={}, bytes={}, cambio=ahora)
    ultimos = m.setdefault("ultimo_fallo", {})
    ultima = {}
    for h in m["historial"]:
        ultima[h["id"]] = h
        if h["paso"] in ("programar", "corregir") and h.get("propuesta"):
            anotar_autor(m, h["id"], h["rol"])
        if h.get("prueba"):
            prueba = reg.recuperar(h["prueba"])
            if prueba["estado"] in ("fallo", "error"):
                ultimos[h["id"]] = h["prueba"]
            elif prueba["estado"] == "ok":
                ultimos.pop(h["id"], None)
    for k, estado in list(m["estado"].items()):
        t = tareas[k]
        if not t.archivos:
            continue
        m["bytes"][k] = tamano(reg, m, t)
        if estado in ("revisada", "publicada"):
            # El ejecutor y la selección de pruebas forman parte de su versión.
            for evidencia in t.validar:
                nombre = "copia/" + evidencia if estado == "revisada" else evidencia
                m["justificantes"].pop(nombre, None)
                if nombre in m["evidencias"]:
                    m["evidencias"].remove(nombre)
        if (estado != "bloqueada" or m["devoluciones"].get(k, 0) < 4 or k not in m["propuestas"]):
            continue
        # Puede llegar otra devolución mientras termina una llamada del reparto anterior.
        # Un BLOQUEAR deliberado o una prueba omitida no es una devolución corregible.
        turno = ultima.get(k, {})
        if turno.get("respuesta"):
            texto = reg.recuperar(turno["respuesta"])["texto"]
            corregible = texto.strip().splitlines()[-1:] == ["DEVOLVER"]
        elif turno.get("prueba"):
            corregible = ultimos.get(k) == turno["prueba"]
        else:
            corregible = k in ("D05", "R14", "R17", "R18")
        if corregible:
            m["estado"][k] = "diagnosticar"
            m.setdefault("reaperturas", []).append(dict(
                id=k, motivo="Diagnóstico de solo lectura con contexto de los casos fallidos",
                fecha=jornada.stamp(ahora), anterior=m["propuestas"][k]))
    return m


def indicadores(m, tareas, ahora):
    """Medir resultados de producto y tiempo real ocupado, incluyendo los intentos fallidos."""
    primeros, cerrados = {}, {}
    integracion = reserva = 0
    causas = Counter()
    for h in m["historial"]:
        t = tareas[h["id"]]
        if h["paso"] == "integrar":
            segundos = max(0, h["fin"] - h["inicio"])
            integracion += segundos
            if t.clase == "reserva":
                reserva += segundos
        if t.clase != "principal":
            continue
        if h["resultado"] == "entregada":
            primeros.setdefault(t.id, h["fin"])
        if h["resultado"] == "validada" and t.id in m["vigentes"]:
            cerrados[t.id] = h["fin"]
        if h["resultado"].startswith(("corregir", "bloqueada", "diagnosticar")):
            causas[h["paso"]] += 1
    duraciones = [fin - primeros[k] for k, fin in cerrados.items() if k in primeros]
    edad = [max(0, min(ahora, m["end"]) - inicio) for k, inicio in primeros.items() if k not in cerrados]
    total = sum(t.clase == "principal" for t in tareas.values())
    horas = (min(ahora, m["end"]) - m["start"])/3600
    return dict(total=total, cerrados=len(cerrados), pendientes=len(edad),
                mediana=median(duraciones) if duraciones else None,
                mayor=max(edad, default=0), reservas=100*reserva/integracion if integracion else None,
                por_hora=len(cerrados)/horas if horas > 0 else None, causas=dict(causas))
