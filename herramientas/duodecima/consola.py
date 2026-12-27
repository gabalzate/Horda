"""La Horda · Tablero e inicio independiente con recuperación del supervisor."""
import os
import subprocess
import sys
import time

from herramientas import jornada, ronda, taller8
from herramientas.duodecima import clientes, flujo, mejoras, metricas, plan, supervisor, validacion

RELEVO = "Relevo de la jornada 12"
CONTINUAR = "./optimizar-doce --activar --continuar"


def pendientes(m, tareas):
    optimizado = m.get("optimizado", False)
    asignados = {q["id"]: rol for rol, q in m["cola"].items()}
    for k, estado_actual in m["estado"].items():
        if estado_actual not in (*plan.PENDIENTES, "corregir", "diagnosticar"):
            continue
        t = tareas[k]
        rol, paso = plan._paso(t, estado_actual, m["correcciones"].get(k, t.responsable),
                               optimizado=optimizado)
        if paso in ("integrar", "revisar", "publicar", "validar"):
            requisitos = plan.faltan(t, "integrar", m["vigentes"], m["evidencias"])
            if paso in ("revisar", "publicar") and "C2" not in m["vigentes"]:
                requisitos.append("C2")
            if optimizado and paso == "integrar" and k not in asignados:
                if not requisitos:
                    yield f"  {k} · integración disponible"
                    continue
                rol = "equipo de integración"
            if requisitos:
                paso += " · espera " + ", ".join(requisitos)
            elif paso in ("publicar", "validar") and plan.faltan(t, paso, m["vigentes"], m["evidencias"]):
                paso = "probar la copia" if paso == "publicar" else "repetir pruebas en la principal"
        rol = asignados.get(k, rol)
        yield f"  {k} · {rol} · {paso}"


def indicadores(m, tareas, ahora):
    datos = mejoras.indicadores(m, tareas, min(ahora, m["end"]))
    ritmo = f"{datos['por_hora']:.1f}/h" if datos["por_hora"] is not None else "sin medir"
    mediana = f"{datos['mediana']/60:.1f} min" if datos["mediana"] is not None else "sin medir"
    reservas = f"{datos['reservas']:.1f} %" if datos["reservas"] is not None else "sin medir"
    yield (f"Principales validadas {datos['cerrados']}/{datos['total']} · ritmo {ritmo} · "
           f"entregas pendientes {datos['pendientes']} · más antigua {datos['mayor']/60:.1f} min")
    yield (f"Mediana de entrega a validación {mediana} · "
           f"tiempo de integración dedicado a reservas {reservas}")
    if datos["causas"]:
        yield "Devoluciones por etapa · " + " · ".join(
            f"{paso} {n}" for paso, n in sorted(datos["causas"].items()))
    pesos = plan.impacto(tareas, m)
    candidatas = [k for k, t in tareas.items() if t.clase == "principal"
                  and k not in m["vigentes"] and m["estado"].get(k) in
                  (*plan.PENDIENTES, "corregir", "diagnosticar")]
    candidatas.sort(key=lambda k: (k not in ("J28", "J26"), -pesos[k]))
    if candidatas:
        yield "Prioridades y tareas dependientes · " + " · ".join(
            f"{k} ({pesos[k]})" for k in candidatas[:3])


def estado(reg, m, ahora=None, solo=None):
    if not m:
        return ["La Horda · Jornada 12 sin iniciar · abre primero ./duodecima astra-1a"]
    ahora = time.time() if ahora is None else ahora
    activos = supervisor.activos(reg)
    actividad = ("pausada" if m.get("detener") else "plazo cumplido" if ahora >= m["end"]
                 else "en curso" if activos else "sin ventanas activas")
    lineas = [f"La Horda · Jornada 12 · {actividad}",
              f"Inicio {jornada.stamp(m['start'])} · fin {jornada.stamp(m['end'])}"]
    if m.get("detener"):
        motivo = str(m["detener"])
        comando = CONTINUAR if motivo.startswith(RELEVO) else "./duodecima astra-1a --reanudar"
        lineas.append(f"{motivo} · {comando}")
    if m.get("publicando"):
        lineas.append("Publicación en curso de " + m["publicando"]["id"] + " · Astra 3")
    for rol in ([solo] if solo else plan.ROLES):
        info = m["presencia"].get(rol, {})
        prefijo = "activo" if rol in activos else "en pausa" if rol in m["pausas"] else "inactivo"
        actividad = info.get("texto", "sin iniciar")
        entregas = sum(1 for h in m["historial"] if h["rol"] == rol and h.get("respuesta"))
        segundos = max(0, int(ahora-info.get("desde", ahora))) if rol in activos else 0
        tiempo = f" · {segundos} s" if segundos else ""
        uso = m["usos"].get(rol)
        tokens = f" · {uso} tokens declarados" if uso is not None else ""
        lineas.append(f"{rol:<23} · {prefijo} · {actividad}{tiempo} · {entregas} respuestas{tokens}")
    if solo:
        return lineas
    publicados = sum(h["resultado"] in ("publicada", "publicación recuperada") for h in m["historial"])
    tareas = plan.cargar(reg.root, iniciada=True) if (reg.root / plan.TABLA).is_file() else {}
    lineas.append(f"{len(activos)} ventanas · {len(m['cola'])} reservas · {publicados} publicaciones · "
                  f"{len(m['vigentes'])} encargos validados de {len(tareas) or 33}, incluidas reservas y cierre")
    if tareas:
        if m.get("optimizado"):
            lineas.extend(indicadores(m, tareas, ahora))
        lineas.extend(pendientes(m, tareas))
    for k, causa in m["incidencias"].items():
        seguro = "".join(v if v.isprintable() else " " for v in causa[:130])
        lineas.append(f"  {k} · {m['estado'][k]} · {seguro}")
    medidas = metricas.resumen(m, ahora)["global"]
    if medidas["medidos"]:
        lineas.append(f"Espera {medidas['porcentaje']:.1f} % · ocupación {medidas['ocupacion']:.1f} % · "
                      f"recursos {medidas['recursos']:.0f} s · sin encargo {medidas['sin_tarea']:.0f} s")
    if p := m["maximos"]:
        lineas.append(f"Pico RAM {p['ram']:.1f} % · grupo {p['grupo']//2**20} MiB · "
                      f"mínimo /tmp {p['tmp_free']/2**30:.2f} GiB · disco {p['disk_free']/2**30:.2f} GiB")
    lineas.append("Uso real de La Horda · pendiente de autorización y configuración del titular")
    if (reg.base / "cierre.txt").is_file():
        lineas.append(f"Balance final · {flujo.BASE}/cierre.txt")
    return lineas


def verificar(reg):
    tareas = plan.cargar(reg.root, iniciada=reg.meta.exists())
    print(plan.verificar(tareas))
    if not (reg.root / ".venv/bin/python").is_file():
        raise jornada.Halt("Falta el intérprete local del piloto")
    if set(validacion.CASOS) != {k for k,t in tareas.items() if t.archivos or k == "Z01"}:
        raise jornada.Halt("Encargos sin comprobaciones locales asignadas")
    problemas = {r: aviso for r in plan.ROLES if (aviso := clientes.comprobar(r))}
    for rol, problema in problemas.items():
        print(f"{rol} · {problema}")
    print(f"Clientes locales disponibles · {len(plan.ROLES)-len(problemas)}/{len(plan.ROLES)} · sin consultar cuota")
    identidad = flujo.firma(reg.root)
    print(f"Configuración · {identidad[:12]} · {len(validacion.CASOS)} series de pruebas")
    if reg.meta.exists():
        with reg.control():
            m = reg.leer()
            flujo.revisar(m, identidad, tareas)
            for h in m["historial"]:
                for clave in ("propuesta", "respuesta", "prueba"):
                    if ref := h.get(clave):
                        reg.recuperar(ref)
            if "publicando" in m:
                raise jornada.Halt("Publicación incompleta. Retoma ./duodecima astra-3")
            if flujo.inventario(reg.root) != m["base"]:
                raise jornada.Halt("La principal ha cambiado fuera de la publicación")
            print(f"{len(m['historial'])} registros verificados · principal v{m['numero']} · {flujo.huella(m['base'])[:12]}")
    else:
        print("La Horda · Jornada 12 sin iniciar")
    return int(bool(problemas))


def comandos():
    print("La Horda · Jornada 12 · abre primero Astra 1A")
    print("./duodecima " + flujo.PRIMERO)
    print("\nAl ver PLAZO COMPARTIDO ACTIVO, abre una pestaña por cada orden")
    for rol in plan.ROLES[1:]:
        print("./duodecima " + rol)


def observar(reg, rol=None):
    print("Seguimiento de solo lectura · Ctrl+C cierra esta vista", flush=True)
    while True:
        m = reg.leer()
        if sys.stdout.isatty():
            print("\033[2J\033[H", end="")
        print("\n".join(estado(reg, m, solo=rol)), flush=True)
        if not m or time.time() >= m["end"] or (rol and not reg.activo(rol)):
            return 0
        time.sleep(5)


def seguir(reg, rol, reanudar=False):
    if reg.activo(rol):
        return observar(reg, rol)
    if motivo := clientes.comprobar(rol):
        raise jornada.Halt(motivo)
    m = reg.leer()
    if not m and rol != flujo.PRIMERO:
        raise jornada.Halt("Abre primero ./duodecima astra-1a y espera PLAZO COMPARTIDO ACTIVO")
    if reanudar and not m:
        raise jornada.Halt("Todavía no hay una jornada que reanudar")
    if m and time.time() >= flujo.termina(m, rol):
        raise jornada.Halt("Plazo cumplido. Consulta ./duodecima --estado")
    if str(m.get("detener", "")).startswith(RELEVO):
        raise jornada.Halt(f"Relevo pendiente. Continúa con {CONTINUAR}")
    if m.get("detener") and not (rol == flujo.PRIMERO and reanudar):
        raise jornada.Halt("Jornada en pausa. Reanuda con ./duodecima astra-1a --reanudar")
    print(f"La Horda · {rol} · {clientes.MODELOS[rol]} · Ctrl+C pausa esta cola", flush=True)
    carpeta = taller8.directory(reg.base / "terminales")
    # Una segunda invocación jamás reinicia ni pausa al dueño de esta terminal.
    with ronda.coordinator(carpeta / (rol + ".lock")):
        log = carpeta / (rol + ".log")
        if log.resolve() != log or log.exists() and (not log.is_file() or log.stat().st_nlink != 1):
            raise jornada.Halt("Registro de terminal no válido")
        for intento in range(4):
            argv = [sys.executable, "-B", str(reg.root / "duodecima"), rol, "--supervisor"]
            if reanudar and not intento:
                argv.append("--reanudar")
            env = os.environ.copy()
            env.pop("NAN_API_KEY", None)
            with log.open("ab") as destino:
                posicion = destino.tell()
                proc = subprocess.Popen(argv, cwd=reg.root, env=env, stdin=subprocess.DEVNULL,
                                        stdout=destino, stderr=destino, start_new_session=True)
            try:
                with log.open("rb") as src:
                    src.seek(posicion)
                    while True:
                        codigo = proc.poll()
                        for dato in src:
                            print(dato.decode(errors="replace"), end="", flush=True)
                        if codigo is not None:
                            break
                        time.sleep(.5)
            except KeyboardInterrupt:
                if reg.activo(rol):
                    supervisor.pausa(reg, rol)
                elif proc.poll() is None:
                    proc.terminate()
                return 130
            if codigo == 0:
                return observar(reg, rol) if reg.activo(rol) else 0
            if not (codigo < 0 or codigo in (137, 139, 143)) or intento >= 3:
                return 1
            espera = (5, 20, 120)[intento]
            print(f"Corte del supervisor · recuperación en {espera} s", flush=True)
            for _ in range(espera):
                m = reg.leer()
                if (not m or m.get("detener") or rol in m["pausas"]
                        or time.time() >= flujo.termina(m, rol)):
                    return 1
                time.sleep(1)
    return 1
