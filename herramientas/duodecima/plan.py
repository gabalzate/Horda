"""Plan de ocho horas de La Horda. La selección no ejecuta ni acepta propuestas."""
import csv
from dataclasses import dataclass
from math import isfinite
from pathlib import Path

from herramientas import jornada, taller8
from herramientas.duodecima import metricas, recursos

DURACION = 8 * 3600
CIERRE = metricas.DURACION
REASIGNAR = 300
LIMITE = 3
PENDIENTES = ("entregada", "preparada", "revisada", "publicada")
TABLA = Path("docs/equipo/duodecima-tareas.tsv")
INTEGRADORES = {"A": "astra-1a", "B": "astra-1b"}
ASTRA = (*INTEGRADORES.values(), "astra-2", "astra-3")
CORRECCIONES = "opus-correcciones"
OPUS = ("claude-kit", "claude-autonomia", "opus", CORRECCIONES)
MAX = ("qwen4-max", "max-integridad", "max-recorrido")
FLASH = ("deepseek-datos", "deepseek-reproduccion")
NAN = (*MAX, *FLASH, "kimi")
ROLES = (*ASTRA, *OPUS, *NAN)
# Cada fila vincula una especialidad con los talleres que pueden apoyarla.
# La asignación sigue siendo exclusiva y se realiza bajo el bloqueo de admisión.
APOYOS = {
    "claude-kit": ("claude-autonomia", "max-integridad", "deepseek-reproduccion"),
    "claude-autonomia": ("claude-kit", "kimi", "deepseek-datos"),
    "opus": ("qwen4-max", "max-recorrido"),
    "qwen4-max": ("max-recorrido", "opus"),
    "max-recorrido": ("qwen4-max", "opus"),
    "max-integridad": ("claude-kit", "deepseek-datos"),
    "deepseek-datos": ("deepseek-reproduccion", "max-integridad", "claude-autonomia"),
    "deepseek-reproduccion": ("deepseek-datos", "claude-kit"),
    "kimi": ("claude-autonomia", "claude-kit"),
}
COMPARTIDAS = frozenset(f"N{i:02d}" for i in range(1, 13))
PERMISOS = ("permiso-titular", "limite-consumo", "proveedor")
FASES = (
    (0,   "Contratos, copias aisladas y primera prueba PostgreSQL de J20"),
    (20,  "Desarrollo en paralelo y verificación de reservas, acuses y cobros"),
    (120, "Integración continua del motor, el kit, las ofertas y el panel"),
    (240, "Recorrido automático local, relevo externo y recuperación"),
    (330, "Correcciones de bloqueos y dictamen independiente sobre la versión"),
    (390, "Versión congelada, regresión final y repetición de pruebas caducadas"),
    (435, "Recorrido autorizado con modelos y balance de resultados"),
    (465, "Inventario final, bloqueos y cierre"),
)


@dataclass(frozen=True)
class Tarea:
    id: str
    responsable: str
    clase: str
    area: str
    minuto: int
    programar: tuple
    integrar: tuple
    validar: tuple
    archivos: tuple
    resultado: str


def _lista(texto):
    return () if texto == "-" else tuple(texto.split())


def cargar(root=jornada.ROOT, *, iniciada=False):
    tareas = {}
    with (root / TABLA).open(encoding="utf-8", newline="") as archivo:
        filas = csv.DictReader(archivo, delimiter="\t")
        if filas.fieldnames != list(Tarea.__annotations__):
            raise ValueError("Columnas de planificación incorrectas")
        for fila in filas:
            if None in fila or not all(fila.values()):
                raise ValueError(f"Fila incompleta · {filas.line_num}")
            for campo in ("programar", "integrar", "validar", "archivos"):
                fila[campo] = _lista(fila[campo])
            fila["minuto"] = int(fila["minuto"])
            t = Tarea(**fila)
            if (t.id in tareas or t.responsable not in ROLES or t.area not in ("A", "B", "-")
                    or t.clase not in {"contrato", "principal", "reserva", "revision", "uso", "cierre"}
                    or not 0 <= t.minuto < DURACION//60
                    or not set(t.programar + t.integrar) <= tareas.keys()):
                raise ValueError(f"Tarea o dependencia no válida · {t.id}")
            if t.clase in ("principal", "reserva"):
                if (not t.archivos or not t.validar or t.area not in INTEGRADORES or t.responsable in ASTRA
                        or not {"C3", "C" + t.area} <= set(t.programar)):
                    raise ValueError(f"Falta el alcance del taller · {t.id}")
            elif t.archivos or t.responsable not in ASTRA:
                raise ValueError(f"Alcance de coordinación incorrecto · {t.id}")
            total = 0
            for ruta in t.archivos:
                path = root / ruta
                if (not taller8.safe_name(ruta) or path.resolve() != path.absolute()
                        or not path.is_file() or path.suffix not in {".js", ".html", ".py", ".css"}):
                    raise ValueError(f"Ruta no disponible · {t.id} · {ruta}")
                total += path.stat().st_size
            if not iniciada and t.responsable in NAN and total > (115000 if t.responsable == "max-integridad" else 150000):
                raise ValueError(f"Dividir antes de programar · {t.id}")
            tareas[t.id] = t
    if {t.responsable for t in tareas.values()} != set(ROLES) - {CORRECCIONES}:
        raise ValueError("Hay talleres sin reparto o correcciones asignadas sin una incidencia")
    if (not {"J33", "J34", "J37", "Z01"} <= set(tareas["J38"].programar)
            or tareas["J38"].minuto != 435 or tareas["J38"].clase != "uso"):
        raise ValueError("Faltan controles antes del recorrido con modelos")
    return tareas


def crear(inicio):
    if not isfinite(inicio):
        raise ValueError("Hora de inicio no válida")
    return dict(start=inicio, end=inicio+DURACION, cola={}, estado={}, espera={}, pausas=[],
                correcciones={}, vigentes=[], evidencias=[])


def faltan(tarea, fase, vigentes, evidencias):
    """Recibir únicamente dictámenes y pruebas vigentes de la versión bajo examen."""
    if fase not in ("programar", "integrar", "publicar", "validar"):
        raise ValueError("Fase desconocida")
    requisitos = tarea.programar + (() if fase == "programar" else tarea.integrar)
    falta = [k for k in requisitos if k not in vigentes]
    pruebas = tarea.validar if fase == "validar" else ()
    if fase == "publicar":
        # Los resultados de la copia candidata no certifican la principal.
        pruebas = tuple(f"copia/{k}" for k in tarea.validar)
    if tarea.clase == "uso":
        pruebas += PERMISOS
    return falta + [k for k in pruebas if k not in evidencias]


def compatible(t, rol, *, total=None):
    """Autor, corrector o apoyo con acceso a los archivos completos de la tarea."""
    if not t.archivos or rol not in (*OPUS, *NAN):
        return False
    if rol not in (t.responsable, CORRECCIONES, *APOYOS.get(t.responsable, ())):
        return False
    if rol in NAN:
        if total is None:
            total = sum((jornada.ROOT / ruta).stat().st_size for ruta in t.archivos)
        return 0 <= total <= (115000 if rol == "max-integridad" else 150000)
    return True


def _paso(t, estado, encargado, *, optimizado=False):
    if estado == "corregir":
        if not t.archivos or (encargado not in (t.responsable, CORRECCIONES)
                              and not (optimizado and compatible(t, encargado, total=0))):
            raise ValueError("La corrección requiere cesión expresa y un alcance de programación")
        return encargado, "corregir"
    if optimizado and estado == "diagnosticar" and t.archivos:
        return INTEGRADORES[t.area], "diagnosticar"
    if estado == "entregada":
        return INTEGRADORES[t.area], "integrar"
    if estado == "preparada":
        return "astra-2", "revisar"
    if estado == "revisada":
        return "astra-3", "publicar"
    if estado == "publicada":
        return INTEGRADORES[t.area], "validar"
    if estado == "nueva":
        return t.responsable, "programar"
    if estado in ("cerrada", "descartada", "bloqueada"):
        return None, None
    raise ValueError(f"Estado de planificación desconocido · {estado}")


def _ventana(t, paso, segundos):
    if segundos < t.minuto*60:
        return False
    if t.clase == "cierre":
        return segundos < {"Z01": 435, "Z02": 465, "Z03": 480}[t.id]*60
    if t.clase == "uso":
        return segundos < 465*60
    if segundos >= CIERRE:
        return False
    if paso == "programar" and t.clase in ("principal", "reserva"):
        return segundos < 330*60
    return True


def _prioridad(t, paso):
    if t.clase == "cierre":
        return (0, -t.minuto)
    if t.clase == "contrato" or t.id in ("J37", "J38"):
        return (1, 0)
    return ({"corregir": 2, "validar": 3, "publicar": 4, "probar_copia": 4,
             "probar_principal": 3, "integrar": 5,
             "revisar": 5, "programar": 6}[paso], t.clase == "reserva")


def impacto(tareas, m):
    """Contar cada entrega dependiente una vez, aunque haya varias rutas hasta ella."""
    descendientes = {k: set() for k in tareas}
    # cargar() garantiza que toda dependencia precede al encargo en la tabla.
    for t in reversed(tareas.values()):
        if (not t.archivos or t.id in m["vigentes"]
                or m["estado"].get(t.id) in ("cerrada", "descartada", "bloqueada")):
            continue
        for requisito in t.integrar + t.programar:
            descendientes[requisito].add(t.id)
            descendientes[requisito].update(descendientes[t.id])
    return {k: len(ids) for k, ids in descendientes.items()}


def _orden(t, paso, rol, pesos):
    if t.clase == "cierre" or t.clase == "contrato" or t.id in ("J37", "J38"):
        return _prioridad(t, paso)
    if rol == CORRECCIONES and paso == "corregir":
        return (2, t.clase == "reserva", -pesos[t.id])
    fase = 5 if paso == "diagnosticar" else _prioridad(t, paso)[0]
    return (3, t.clase == "reserva", t.id not in ("J28", "J26"), -pesos[t.id],
            fase, t.responsable != rol)


def _repartir(candidatas, m, rol):
    """Un integrador libre por entrega, con preferencia por el titular del área."""
    integradores = (*INTEGRADORES.values(), CORRECCIONES)
    if rol not in integradores:
        return candidatas
    # La tabla de ventanas se renueva en cada reserva bajo el bloqueo común.
    libres = (set(m.get("en_linea", ())) | {rol}) - m["cola"].keys() - set(m["pausas"])
    disponibles = []
    for t, paso in candidatas:
        if paso != "integrar":
            disponibles.append((t, paso))
            continue
        autores = set(m.get("autores", {}).get(t.id, ()))
        autores.add(t.responsable)
        autores.add(m["correcciones"].get(t.id))
        orden = (INTEGRADORES[t.area], *integradores)
        elegido = next((r for r in orden if r in libres and r not in autores), None)
        if elegido is not None:
            libres.remove(elegido)
            if elegido == rol:
                disponibles.append((t, paso))
    return disponibles


def _saturado(tareas, m, reservadas, ahora):
    if sum(tareas[k].clase == "reserva" for k in reservadas) < 2:
        return False
    return sum(t.clase == "principal" and m["estado"].get(t.id) == "entregada"
               and t.id not in m["vigentes"] and m.get("aplazar", {}).get(t.id, 0) <= ahora
               and not faltan(t, "integrar", m["vigentes"], m["evidencias"])
               for t in tareas.values()) >= 4


def elegir(tareas, m, rol, ahora):
    """Evaluar una cola bajo el bloqueo común, sin reservar nada hasta la admisión."""
    if (rol not in ROLES or not isfinite(ahora) or not isfinite(m["start"])
            or m["end"] != m["start"] + DURACION):
        raise ValueError("Cola o plazo de jornada incorrectos")
    segundos = ahora - m["start"]
    if not 0 <= segundos < DURACION or m.get("detener") or rol in m["pausas"]:
        m["espera"].pop(rol, None)
        return None, "pausa"
    if rol in m["cola"]:
        return None, "trabajo"
    optimizado = bool(m.get("optimizado"))
    ocupadas = {v["id"] for v in (*m["cola"].values(), *m.get("pendientes", {}).values())}
    abiertas = {k for k, etapa in m["estado"].items() if etapa in PENDIENTES
                and k not in m["vigentes"]}
    reservadas = ocupadas | abiertas | {k for k, etapa in m["estado"].items()
                                       if (etapa == "corregir" or optimizado and etapa == "diagnosticar")
                                       and k not in m["vigentes"]}
    asignadas = m.get("asignadas", {}) if optimizado else {}
    pendientes = sum(asignadas.get(k, tareas[k].responsable) == rol for k in abiertas)
    saturado = optimizado and _saturado(tareas, m, reservadas, ahora)
    candidatas, alternativas, razones = [], [], []
    for t in tareas.values():
        if t.id in m["vigentes"]:
            continue
        estado = m["estado"].get(t.id, "nueva")
        if not optimizado and estado == "bloqueada" and t.responsable == rol and _ventana(t, "programar", segundos):
            razones.append("dependencia")
        titular, paso = _paso(t, estado, m["correcciones"].get(t.id, t.responsable),
                              optimizado=optimizado)
        if paso is None or t.id in ocupadas or not _ventana(t, paso, segundos):
            continue
        if optimizado and paso == "integrar":
            if rol not in (*INTEGRADORES.values(), CORRECCIONES):
                continue
        elif (optimizado and paso in ("diagnosticar", "validar")
              and titular in m["cola"] and rol in INTEGRADORES.values()):
            # El otro Astra puede descargar al titular de las comprobaciones en lectura.
            # El bloqueo de la reserva impide una segunda ejecución del mismo encargo.
            pass
        elif optimizado and paso == "programar" and t.clase == "reserva" and t.id in COMPARTIDAS:
            if rol == CORRECCIONES or not compatible(t, rol, total=m.get("bytes", {}).get(t.id)):
                continue
        elif titular != rol:
            continue
        elif (optimizado and paso in ("programar", "corregir") and rol in NAN
              and not compatible(t, rol, total=m.get("bytes", {}).get(t.id))):
            razones.append("archivos")
            continue
        if m.get("aplazar", {}).get(t.id, 0) > ahora:
            razones.append("dependencia")
            continue
        nueva = paso == "programar"
        reserva = nueva and t.clase == "reserva"
        fase = {"corregir": "programar", "diagnosticar": "programar", "revisar": "integrar"}.get(paso, paso)
        if paso in ("revisar", "publicar") and "C2" not in m["vigentes"]:
            razones.append("dependencia")
            continue
        if m.get("pruebas_locales") and paso in ("publicar", "validar"):
            if paso == "publicar" and any(q["paso"] == "probar_principal" for q in m["cola"].values()):
                razones.append("integracion")
                continue
            if faltan(t, fase, m["vigentes"], m["evidencias"]):
                if any(q["paso"].startswith("probar_") for q in m["cola"].values()):
                    razones.append("integracion")
                    continue
                paso = "probar_copia" if paso == "publicar" else "probar_principal"
                fase = "integrar"
        if faltan(t, fase, m["vigentes"], m["evidencias"]):
            if not reserva:
                razones.append("dependencia")
            continue
        if t.archivos and any(set(t.archivos).intersection(tareas[k].archivos)
                              for k in reservadas if k != t.id):
            razones.append("archivos")
            continue
        if nueva and t.archivos and (pendientes >= LIMITE or reserva and saturado):
            razones.append("integracion")
            continue
        (alternativas if reserva else candidatas).append((t, paso))
    if optimizado:
        pesos = impacto(tareas, m)
        def orden(item):
            return _orden(*item, rol, pesos)
        candidatas = _repartir(sorted(candidatas, key=orden), m, rol)
        alternativas.sort(key=orden)
    if not candidatas:
        if not razones and pendientes:
            razones.append("integracion")
        desde = m["espera"].setdefault(rol, ahora)
        if alternativas and ahora - desde >= REASIGNAR:
            candidatas = alternativas
        else:
            return None, razones[0] if razones else "sin_tarea"
    t, paso = candidatas[0] if optimizado else min(candidatas, key=lambda item: _prioridad(*item))
    return dict(id=t.id, paso=paso, alternativa=t.clase == "reserva"), ""


def reservar(tareas, m, rol, ahora, muestra, *, coste, reserva, plazas):
    """El supervisor mantiene el bloqueo del registro al elegir, medir y reservar."""
    encargo, motivo = elegir(tareas, m, rol, ahora)
    if encargo:
        razon = recursos.admision(m, muestra, ahora, activas=len(m["cola"]),
                                  nan_activas=sum(r in NAN for r in m["cola"]), es_nan=rol in NAN,
                                  coste=coste, reserva=reserva, plazas=plazas)
        if razon:
            motivo = "recursos"
            encargo = None
        else:
            m["cola"][rol] = encargo
            if m.get("optimizado") and encargo["alternativa"] and encargo["paso"] == "programar":
                # Una misma espera de trabajo principal puede encadenar varias alternativas.
                m.setdefault("asignadas", {})[encargo["id"]] = rol
            else:
                m["espera"].pop(rol, None)
            motivo = "trabajo"
    if rol not in ASTRA and (rol != CORRECCIONES or rol in m["correcciones"].values()
                            or (m.get("optimizado") and encargo)
                            or rol in m.get("metricas", {})):
        if rol == CORRECCIONES and motivo == "sin_tarea" and not m.get("optimizado"):
            motivo = "desconectado"
        metricas.registrar(m, rol, ahora, motivo)
    return encargo, motivo


def hora(minuto):
    return f"{minuto//60:02d}:{minuto%60:02d}"


def mostrar(tareas):
    print("La Horda · Jornada 12 · 8 horas desde el arranque · planificación sin iniciar agentes")
    for (desde, texto), hasta in zip(FASES, [k for k, _ in FASES[1:]] + [DURACION//60]):
        print(f"  {hora(desde)}–{hora(hasta)}  {texto}")
    print(f"\n{len(ROLES)} colas · hasta {recursos.MAX_TOTAL} llamadas · hasta {recursos.MAX_NAN} de NaN")
    funciones = {"astra-1a": "integrar núcleo y datos", "astra-1b": "integrar portal y participación",
                 "astra-2": "revisión independiente", "astra-3": "publicar y cerrar"}
    for rol in ROLES:
        asignados = [t for t in tareas.values() if t.responsable == rol]
        trabajo = " ".join(t.id for t in asignados if t.clase != "reserva")
        extra = " ".join(t.id for t in asignados if t.clase == "reserva")
        print(f"  {rol:<23} {trabajo or 'correcciones bajo demanda'}" +
              (f" · {funciones[rol]}" if rol in funciones else "") +
              (f" · reserva {extra}" if extra else ""))
    print("\nReasignar tras 5 min · objetivo de espera inferior al 20 % · cierre tras 8 horas")
    print("Consulta docs/equipo/duodecima.md para ver contratos, pruebas y criterios.")


def verificar(tareas):
    """Comprobar alcance y que ninguna dependencia se sustituya por una espera."""
    def exigir(condicion, mensaje):
        if not condicion:
            raise ValueError(mensaje)

    for k in ("J26", "J28"):
        exigir("J20" in tareas[k].integrar and "J20" not in tareas[k].programar,
               f"J20 debe bloquear solo la integración de {k}")
    for clave, requiere in {
        "D12": {"D05", "D09"}, "J29": {"J28"}, "J30": {"J28"},
        "J33": {"J26", "J28", "J29", "J30"}, "J34": {"J26", "J29"},
        "J36": {"J31", "J32", "J33"},
    }.items():
        exigir(requiere <= set(tareas[clave].integrar), f"Integración incompleta · {clave}")
    exigir({"C2", "J33", "J36"} <= set(tareas["J37"].programar), "Dictamen incompleto · J37")
    exigir("pg-j20" in tareas["J20"].validar, "Falta la comprobación de concurrencia de J20")
    inicio = crear(0)
    inicio["vigentes"] = [k for k, t in tareas.items() if t.clase == "contrato"]
    ocupados = set()
    talleres = [rol for rol in (*OPUS, *NAN) if rol != CORRECCIONES]
    for rol in talleres:
        m = crear(0)
        m["vigentes"] = inicio["vigentes"].copy()
        ticket, _ = elegir(tareas, m, rol, 0)
        exigir(ticket and not ticket["alternativa"], f"Falta trabajo inicial para {rol}")
        archivos = tareas[ticket["id"]].archivos
        exigir(not ocupados.intersection(archivos), "Dos talleres comparten la primera edición")
        ocupados.update(archivos)
        # Simular solo el bloqueo de la cola. No se persisten resultados ni dictámenes.
        for t in tareas.values():
            if t.responsable == rol and t.clase == "principal":
                m["estado"][t.id] = "bloqueada"
        for ahora in (0, REASIGNAR-1):
            exigir(not elegir(tareas, m, rol, ahora)[0], "Reasignación prematura")
        extra, _ = elegir(tareas, m, rol, REASIGNAR)
        exigir(extra and extra["alternativa"], f"Falta alternativa para {rol}")
    uso = crear(0)
    uso["vigentes"] = list(tareas["J38"].programar)
    uso["evidencias"] = list(PERMISOS)
    exigir(elegir(tareas, uso, "astra-1b", 435*60)[0], "Recorrido de uso inalcanzable")
    for campo in ("vigentes", "evidencias"):
        for requisito in uso[campo].copy():
            uso[campo].remove(requisito)
            exigir(not elegir(tareas, uso, "astra-1b", 435*60)[0],
                   f"Uso real sin verificar · {requisito}")
            uso[campo].append(requisito)
    exigir(all(not elegir(tareas, inicio, r, DURACION)[0] for r in ROLES), "Se excede el cierre")
    return (f"Plan válido · {len(tareas)} encargos · {len(talleres)} talleres con trabajo "
            f"independiente y alternativa a los {REASIGNAR} s · plazo {DURACION//3600} h")
