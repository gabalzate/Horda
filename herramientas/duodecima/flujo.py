"""La Horda · Registro de propuestas, pruebas y publicación de la duodécima.

Las operaciones de transición se ejecutan bajo el bloqueo común. El registro
es pequeño. Los contenidos inmutables viven fuera de la copia de cada editor.
"""
from contextlib import contextmanager
import fcntl
import json
from math import isfinite
import os
from pathlib import Path
import re
from uuid import uuid4

from herramientas import jornada, ronda, taller8
from herramientas.duodecima import mejoras, metricas, plan, recursos, taller

BASE = Path("relevos-locales/ronda-12")
PRIMERO = "astra-1a"
PUBLICADOR = "astra-3"
REVISOR = "astra-2"
PRUEBAS = ("probar_copia", "probar_principal")
EDITOR = ("programar", "corregir", "integrar")
LIMITE_CIERRE = {"Z01": 435, "Z02": 465, "J38": 465, "Z03": 480}
HASH = re.compile("[0-9a-f]{64}")
TOKEN = re.compile("[0-9a-f]{32}")


def firma(root):
    fuentes = [root / p for p in ("duodecima", "AGENTS.md", "PLAN.txt", plan.TABLA,
                                  "docs/equipo/duodecima.md")]
    # La guardia y los adaptadores heredados también forman parte del ejecutor.
    fuentes += sorted((root / "herramientas").rglob("*.py"))
    return huella({str(p.relative_to(root)): taller8.digest(taller8.read_bytes(p)) for p in fuentes})


def huella(datos):
    return taller8.digest(json.dumps(datos, sort_keys=True, ensure_ascii=False).encode())


def inventario(root):
    return {str(p.relative_to(root)): taller8.digest(taller8.read_bytes(p))
            for nombre in taller8.CODE for p in sorted((root / nombre).rglob("*"))
            if p.is_file() and taller8.safe_name(str(p.relative_to(root)))}


def nuevo(root, ahora, identidad):
    m = plan.crear(ahora)
    m.update(firma=identidad, plazo=huella([ahora, m["end"], identidad]), pruebas_locales=True,
             base=inventario(root), propuestas={}, dictamen={}, aprobacion={}, justificantes={},
             incidencias={}, respuestas={}, historial=[], presencia={}, aplazar={}, fallos={},
             devoluciones={}, usos={}, maximos={}, numero=0)
    return m


def revisar(m, identidad, tareas):
    if (m.get("firma") != identidad or not isfinite(m["start"])
            or m["end"] != m["start"] + plan.DURACION
            or m["plazo"] != huella([m["start"], m["end"], identidad])):
        raise jornada.Halt("Cambió la versión del supervisor o el plazo. Se conserva la jornada")
    if (not set(m["cola"]) <= set(plan.ROLES) or not set(m["estado"]) <= tareas.keys()
            or not set(m["vigentes"]) <= tareas.keys()
            or set(plan.PERMISOS).intersection(m["evidencias"])):
        raise jornada.Halt("Registro de la jornada no válido")
    for rol, q in (*m["cola"].items(), *m.get("pendientes", {}).items()):
        if rol not in plan.ROLES or q["id"] not in tareas or not TOKEN.fullmatch(q["turno"]):
            raise jornada.Halt("Reserva de turno no válida")


class Registro:
    def __init__(self, root=jornada.ROOT):
        self.root = Path(root).absolute()
        self.base = self.root / BASE
        self.meta = self.base / "registro.json"
        self.comun = self.root / jornada.WORKSPACE_LOCK
        if self.base.resolve() != self.base:
            raise jornada.Halt("Ruta de la duodécima no válida")

    def leer(self):
        return ronda.read(self.meta)

    def guardar(self, m):
        ronda.save(self.meta, m)

    @contextmanager
    def control(self):
        taller8.directory(self.base)
        path = self.base.parent / ".control-ronda.lock"
        with os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), "r+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield

    def bloqueo(self, rol):
        if rol not in plan.ROLES:
            raise jornada.Halt("Agente desconocido")
        return self.base / (rol + ".lock")

    def activo(self, rol):
        lock = self.bloqueo(rol)
        if not lock.exists():
            return False
        try:
            with ronda.coordinator(lock):
                return False
        except BlockingIOError:
            return True

    def carpeta(self, q):
        if not TOKEN.fullmatch(q["turno"]):
            raise jornada.Halt("Identificador de llamada no válido")
        return taller8.directory(self.base / "turnos" / q["turno"])

    def objeto(self, datos):
        clave = huella(datos)
        carpeta = taller8.directory(self.base / "objetos")
        destino = carpeta / clave
        if not destino.exists():
            ronda.save(destino, datos)
        self.recuperar(clave)
        return clave

    def recuperar(self, clave):
        if not HASH.fullmatch(clave):
            raise jornada.Halt("Referencia de entrega no válida")
        path = self.base / "objetos" / clave
        if path.resolve() != path or not path.is_file() or path.stat().st_size > 32*1024**2:
            raise jornada.Halt("Falta una entrega de esta jornada")
        dato = ronda.read(path)
        if huella(dato) != clave:
            raise jornada.Halt("La entrega almacenada cambió")
        return dato


def termina(m, rol):
    return m["start"] + (480*60 if rol in (PUBLICADOR, PRIMERO) else
                         465*60 if rol in plan.INTEGRADORES.values() else plan.CIERRE)


def actualizar(m, rol, texto, ahora):
    anterior = m["presencia"].get(rol, {})
    desde = anterior.get("desde", ahora) if anterior.get("texto") == texto else ahora
    m["presencia"][rol] = dict(texto=texto, desde=desde, visto=ahora)


def anotar(m, rol, q, texto, ahora, **datos):
    m["historial"].append(dict(rol=rol, id=q["id"], paso=q["paso"], turno=q["turno"],
                               inicio=q["inicio"], fin=ahora, resultado=texto, **datos))
    actualizar(m, rol, f"{q['id']} · {q['paso']} · {texto}", ahora)


def soltar(m, rol, ahora, motivo="sin_tarea"):
    m["cola"].pop(rol, None)
    if rol in m.get("metricas", {}):
        metricas.registrar(m, rol, ahora, motivo)


def coste(rol):
    return (550 if rol in plan.ASTRA else 460 if rol in plan.OPUS else
            245 if rol in plan.FLASH else 340) * recursos.MiB


def asignar(tareas, m, rol, ahora, s, activos):
    if "publicando" in m:
        return None, "publicación interrumpida · reanudar astra-3"
    # Reservar espacio solo si hay integración lista en una ventana activa.
    hueco = 0
    if m.get("optimizado"):
        m["en_linea"] = sorted(activos)
    if rol not in plan.ASTRA and not (rol == plan.CORRECCIONES and m.get("optimizado")):
        for otro in plan.ASTRA:
            if otro in activos and otro not in m["cola"] and plan.elegir(tareas, m, otro, ahora)[0]:
                hueco = 1
                break
    margen = sum(max(0, coste(k) - v.get("consumo", 0)) for k, v in m["cola"].items())
    if hueco:
        margen += coste(PUBLICADOR)
    q, motivo = plan.reservar(tareas, m, rol, ahora, s, coste=coste(rol), reserva=margen, plazas=hueco)
    if q:
        tope = LIMITE_CIERRE.get(q["id"], 390)*60 + m["start"]
        duracion = 2700 if q["id"] == "Z01" else 1500 if rol in plan.OPUS else 1200
        q.update(turno=uuid4().hex, inicio=ahora, hasta=min(tope, ahora + duracion),
                 numero=m["numero"], propuesta=m["propuestas"].get(q["id"]))
        actualizar(m, rol, f"{q['id']} · {q['paso']}", ahora)
    return q, motivo


def marca(t, copia):
    return [("copia/" if copia else "") + nombre for nombre in t.validar]


def invalidar(m, t):
    m["dictamen"].pop(t.id, None)
    m["aprobacion"].pop(t.id, None)
    for k in marca(t, True) + marca(t, False):
        m["justificantes"].pop(k, None)
        if k in m["evidencias"]:
            m["evidencias"].remove(k)


def devolver(m, t, causa, opus):
    # La cesión es exclusiva y se anota al decidir la devolución.
    n = m["devoluciones"].get(t.id, 0) + 1
    m["devoluciones"][t.id] = n
    m["incidencias"][t.id] = causa[:3000]
    invalidar(m, t)
    if m.get("optimizado") and t.archivos:
        if n >= 4:
            m["correcciones"].pop(t.id, None)
            if t.id in m.setdefault("diagnosticos", {}) or t.id not in m["propuestas"]:
                return bloquear(m, t, causa)
            m["estado"][t.id] = "diagnosticar"
            return "diagnosticar"
        encargado = mejoras.corregir(m, t, n)
        if not encargado:
            return bloquear(m, t, causa)
        m["estado"][t.id] = "corregir"
        m["correcciones"][t.id] = encargado
        return "corregir · " + encargado
    if not t.archivos or n > 3:
        m["estado"][t.id] = "bloqueada"
        m["correcciones"].pop(t.id, None)
        return "bloqueada"
    responsable = plan.CORRECCIONES if opus and n % 2 else t.responsable
    m["estado"][t.id] = "corregir"
    m["correcciones"][t.id] = responsable
    return "corregir · " + responsable


def bloquear(m, t, causa):
    m["incidencias"][t.id] = causa[:3000]
    m["estado"][t.id] = "bloqueada"
    m["correcciones"].pop(t.id, None)
    return "bloqueada"


def dictaminar(texto):
    # Nunca extraer órdenes del cuerpo de una respuesta.
    final = texto.strip().splitlines()[-1] if texto.strip() else ""
    if final not in ("APROBAR", "DEVOLVER", "BLOQUEAR") or len(texto.strip()) < 25:
        raise ValueError("Falta el dictamen final en la respuesta")
    return final


def cerrar(m, t):
    m["estado"][t.id] = "cerrada"
    m["incidencias"].pop(t.id, None)
    if t.id not in m["vigentes"]:
        m["vigentes"].append(t.id)
    return "validada"


def prueba(reg, m, t, q, resultado, ahora, opus):
    clave = reg.objeto(resultado)
    if resultado["estado"] in ("ocupada", "caducada", "interrumpida") or m["numero"] != q["numero"]:
        m["aplazar"][t.id] = ahora + 10
        return "repetir prueba sobre la versión actual", clave
    if not resultado.get("ok") or resultado["estado"] != "ok":
        detalle = resultado.get("detalle", "Sin evidencia")
        if t.archivos and resultado["estado"] in ("fallo", "error"):
            m.setdefault("ultimo_fallo", {})[t.id] = clave
            return devolver(m, t, detalle, opus), clave
        return bloquear(m, t, detalle), clave
    if inventario(reg.root) != m["base"]:
        raise jornada.Halt("La principal cambió fuera de la jornada durante las pruebas")
    m.get("ultimo_fallo", {}).pop(t.id, None)
    if t.id == "Z01":
        m["regresion"] = clave
        return cerrar(m, t), clave
    copia = q["paso"] == "probar_copia"
    if not q["propuesta"] or m["dictamen"].get(t.id) != q["propuesta"]:
        raise jornada.Halt("La prueba carece de dictamen sobre la propuesta")
    for nombre in marca(t, copia):
        m["justificantes"][nombre] = dict(objeto=clave, propuesta=q["propuesta"], numero=m["numero"])
        if nombre not in m["evidencias"]:
            m["evidencias"].append(nombre)
    return "pruebas correctas", clave


def autorizar(reg, m, t, q):
    ref = m["propuestas"][t.id]
    if (ref != q["propuesta"] or m["dictamen"].get(t.id) != ref
            or m["aprobacion"].get(t.id) != ref or q["numero"] != m["numero"]
            or plan.faltan(t, "publicar", m["vigentes"], m["evidencias"])):
        raise jornada.Halt("Publicación sin revisión o evidencia vigente")
    for k in marca(t, True):
        p = m["justificantes"][k]
        if (p["propuesta"] != ref or p["numero"] != m["numero"]
                or reg.recuperar(p["objeto"]).get("ok") is not True):
            raise jornada.Halt("Pruebas de publicación caducadas")
    propuesta = reg.recuperar(ref)
    taller.aplicar(reg.root, t, propuesta, comprobar=True)
    comprobar_version(reg, m, t, propuesta)
    if inventario(reg.root) != m["base"]:
        raise jornada.Halt("Cambio externo en la principal. Se conserva la propuesta")
    m["publicando"] = dict(id=t.id, propuesta=ref, turno=q["turno"])
    reg.guardar(m)  # Antes de sustituir el primer archivo.


def comprobar_version(reg, m, t, propuesta=None):
    from herramientas.duodecima import validacion
    if t.id in validacion.CASOS:
        actual = validacion.version(reg.root, t, propuesta=propuesta)
        for k in marca(t, propuesta is not None):
            informe = reg.recuperar(m["justificantes"][k]["objeto"])
            if informe.get("version") != actual or informe.get("tarea") != t.id:
                raise jornada.Halt("El conjunto de pruebas o sus entradas ha cambiado")


def publicar(reg, m, tareas):
    """Solo Astra 3 puede ejecutar o reanudar una publicación ya autorizada."""
    diario = m["publicando"]
    k = diario["id"]
    q = m["cola"][PUBLICADOR]
    t = tareas[k]
    if (q["paso"] != "publicar" or q["turno"] != diario["turno"] or q["id"] != k
            or m["dictamen"].get(k) != diario["propuesta"]
            or m["aprobacion"].get(k) != diario["propuesta"]):
        raise jornada.Halt("Diario de publicación incoherente")
    propuesta = reg.recuperar(diario["propuesta"])
    esperado = m["base"] | propuesta["huellas"]
    actuales = inventario(reg.root)
    if (actuales.keys() != esperado.keys() or any(h not in (esperado[n], m["base"][n])
                                                  for n, h in actuales.items())):
        raise jornada.Halt("Cambió la principal durante la publicación")
    taller.aplicar(reg.root, t, propuesta)
    if inventario(reg.root) != esperado:
        raise jornada.Halt("Falta verificar la publicación")
    m["base"] = esperado
    m["estado"][k] = "publicada"
    if propuesta["cambios"]:
        m["numero"] += 1
        for otra in tareas.values():
            if otra.id != k and m["estado"].get(otra.id) in ("revisada", "publicada"):
                for nombre in marca(otra, True) + marca(otra, False):
                    m["justificantes"].pop(nombre, None)
                    if nombre in m["evidencias"]:
                        m["evidencias"].remove(nombre)
        if "J37" in m["vigentes"]:
            m["vigentes"].remove("J37")
            m["estado"]["J37"] = "nueva"
    del m["publicando"]


def finalizar(reg, m, tareas, rol, q, salida, ahora, *, opus=False):
    """Registrar una transición exactamente una vez bajo el bloqueo compartido."""
    if m["cola"].get(rol, {}).get("turno") != q["turno"]:
        raise jornada.Halt("El turno ya no corresponde a esta cola")
    t = tareas[q["id"]]
    paso = q["paso"]
    k = t.id
    ref = q["propuesta"]
    if ref != m["propuestas"].get(k):
        raise jornada.Halt("Se sustituyó la entrega reservada")
    datos = {}
    if ahora >= q["hasta"] or m.get("detener") or rol in m["pausas"]:
        resultado = "fuera de plazo o en pausa · copia conservada"
    elif paso in PRUEBAS or k == "Z01":
        resultado, datos["prueba"] = prueba(reg, m, t, q, salida, ahora, opus)
    else:
        texto = salida["texto"].strip()
        datos["respuesta"] = reg.objeto(dict(texto=texto))
        uso = salida.get("uso", {})
        datos["uso"] = uso
        m["respuestas"][k] = texto[:2800]
        if type(uso.get("total_tokens")) is int:
            m["usos"][rol] = m["usos"].get(rol, 0) + uso["total_tokens"]
        decision = dictaminar(texto) if not (paso in EDITOR and t.archivos) else "APROBAR"
        if (paso in ("validar", "publicar") or k == "J37") and q["numero"] != m["numero"]:
            resultado = "repetir sobre la versión actual"
        elif paso == "diagnosticar" and m.get("optimizado"):
            if (rol not in plan.INTEGRADORES.values() or k in m.setdefault("diagnosticos", {})
                    or m["estado"].get(k) != "diagnosticar"):
                raise jornada.Halt("Diagnóstico repetido o fuera de alcance")
            m["diagnosticos"][k] = datos["respuesta"]
            encargado = mejoras.corregir(m, t, 3)
            previo = m["incidencias"].get(k, "").removesuffix("DEVOLVER").strip()
            motivo = texto.removesuffix("DEVOLVER").strip()
            if (decision == "DEVOLVER" and encargado and len(motivo) >= 90 and motivo != previo):
                invalidar(m, t)
                m["estado"][k] = "corregir"
                m["correcciones"][k] = encargado
                m["incidencias"][k] = texto[:3000]
                resultado = "corregir tras diagnóstico · " + encargado
            else:
                resultado = bloquear(m, t, texto)
        elif decision == "BLOQUEAR":
            resultado = bloquear(m, t, texto)
        elif decision == "DEVOLVER":
            resultado = devolver(m, t, texto, opus)
        elif t.archivos and paso in EDITOR:
            if (paso == "integrar" and m.get("optimizado")
                    and (rol not in (*plan.INTEGRADORES.values(), plan.CORRECCIONES)
                         or rol in (t.responsable, *m.get("autores", {}).get(k, [])))):
                raise jornada.Halt("La integración requiere un responsable independiente")
            propuesta = salida["propuesta"]
            taller.aplicar(reg.root, t, propuesta, comprobar=True)
            invalidar(m, t)
            m.get("avances", {}).pop(k, None)
            m["propuestas"][k] = datos["propuesta"] = reg.objeto(propuesta)
            if m.get("optimizado"):
                if paso != "integrar":
                    mejoras.anotar_autor(m, k, rol)
                m.setdefault("bytes", {})[k] = mejoras.tamano(reg, m, t)
            m["estado"][k] = "preparada" if paso == "integrar" else "entregada"
            m["correcciones"].pop(k, None)
            m["incidencias"].pop(k, None)
            resultado = m["estado"][k]
        elif paso == "revisar" and rol == REVISOR and ref:
            m["dictamen"][k] = ref
            m["estado"][k] = "revisada"
            resultado = "revisada"
        elif paso == "publicar" and rol == PUBLICADOR:
            m["aprobacion"][k] = ref
            autorizar(reg, m, t, q)
            publicar(reg, m, tareas)
            resultado = "publicada"
        elif paso == "validar":
            if plan.faltan(t, "validar", m["vigentes"], m["evidencias"]):
                raise jornada.Halt("Falta la repetición sobre la principal")
            if any(p["propuesta"] != ref or p["numero"] != m["numero"]
                   or reg.recuperar(p["objeto"]).get("ok") is not True
                   for p in (m["justificantes"][n] for n in marca(t, False))):
                raise jornada.Halt("La prueba corresponde a otra propuesta")
            if inventario(reg.root) != m["base"]:
                raise jornada.Halt("La principal cambió desde la prueba de validación")
            comprobar_version(reg, m, t)
            resultado = cerrar(m, t)
        elif t.clase in ("contrato", "revision", "cierre"):
            resultado = cerrar(m, t)
        else:
            raise jornada.Halt("La ejecución real requiere una autorización específica")
    m["fallos"].pop(f"{k}/{paso}", None)
    anotar(m, rol, q, resultado, ahora, **datos)
    soltar(m, rol, ahora)
    return resultado


def error(m, tareas, rol, q, motivo, ahora, *, interrumpida=False, opus=False):
    if (m["cola"].get(rol, {}).get("turno") != q["turno"]
            or m.get("publicando", {}).get("turno") == q["turno"]):
        return
    k = q["id"]
    if q["paso"] == "postgres":
        m["siguiente_pg"] = ahora + 30
        anotar(m, rol, q, "Comprobación aplazada 30 s", ahora)
        soltar(m, rol, ahora)
        return
    clave = f"{k}/{q['paso']}"
    if interrumpida:
        texto = "interrupción · se conserva el avance"
    else:
        n = m["fallos"][clave] = m["fallos"].get(clave, 0) + 1
        if n <= 3:
            espera = (10, 45, 120)[n-1]
            m["aplazar"][k] = ahora + espera
            texto = f"reintento en {espera} s · {motivo[:170]}"
        elif tareas[k].archivos and q["paso"] in EDITOR:
            texto = devolver(m, tareas[k], motivo, opus)
            m["fallos"].pop(clave)
        else:
            texto = bloquear(m, tareas[k], motivo)
    anotar(m, rol, q, texto, ahora)
    soltar(m, rol, ahora, "desconectado" if interrumpida else "sin_tarea")
