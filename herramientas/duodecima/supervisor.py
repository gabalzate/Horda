"""La Horda · Una cola recuperable por terminal. Ningún supervisor inicia otra cola."""
from contextlib import ExitStack
import fcntl
import os
import signal
import subprocess
import time
from uuid import uuid4

from herramientas import jornada, ronda
from herramientas.clientes_tercera import Retry
from herramientas.duodecima import clientes, encargos, flujo, mejoras, metricas, plan, postgres, recursos

ESPERAS = dict(dependencia="esperando requisitos", archivos="archivos reservados",
               integracion="esperando integración", recursos="esperando margen de recursos",
               sin_tarea="sin trabajo compatible", pausa="pausado")


def activos(reg):
    return {r for r in plan.ROLES if reg.activo(r)}


def pausa(reg, rol=None, motivo="Pausa solicitada"):
    if not reg.meta.exists():
        return False
    with reg.control():
        m = reg.leer()
        if rol is None:
            m["detener"] = motivo
        elif rol not in m["pausas"]:
            m["pausas"].append(rol)
        reg.guardar(m)
    return True


def iniciar(reg, tareas, rol, reanudar, stack, identidad, ahora):
    """Abrir una sola vez el reloj y mantener los descriptores hasta cerrar los hijos."""
    with reg.control():
        if reg.activo(rol):
            return None, ()
        primera = not reg.meta.exists()
        otras = activos(reg)
        if primera and (rol != flujo.PRIMERO or reanudar):
            raise jornada.Halt("Abre primero ./duodecima astra-1a para iniciar el plazo compartido")
        if primera and (otras or (reg.base / "turnos").exists() or (reg.base / "objetos").exists()):
            raise jornada.Halt("Falta el registro de la duodécima. Se conservan todas las copias")
        comun = stack.enter_context(ronda.coordinator(reg.comun, fcntl.LOCK_SH if otras else fcntl.LOCK_EX))
        propio = stack.enter_context(ronda.coordinator(reg.bloqueo(rol)))
        if primera:
            plan.verificar(tareas)
            m = flujo.nuevo(reg.root, ahora, identidad)
        else:
            m = reg.leer()
            flujo.revisar(m, identidad, tareas)
        if ahora >= flujo.termina(m, rol):
            raise jornada.Halt("El plazo de esta cola terminó. Se conservan las entregas")
        if m.get("detener"):
            if str(m["detener"]).startswith("Relevo de la jornada 12"):
                raise jornada.Halt("Termina el relevo con ./optimizar-doce --activar --continuar")
            if not reanudar or rol != flujo.PRIMERO or otras:
                raise jornada.Halt("Tras la pausa global espera la salida de las colas y usa ./duodecima astra-1a --reanudar")
            del m["detener"]
        if rol in m["pausas"]:
            if os.environ.get("LA_HORDA_RELEVO_12") == "continuar":
                raise jornada.Halt("Se conserva la pausa individual de " + rol)
            m["pausas"].remove(rol)
        m.get("avisos", {}).pop(rol, None)
        if q := m.get("pendientes", {}).pop(rol, None):
            if rol in m["cola"]:
                raise jornada.Halt("Dos reservas para la misma cola")
            m["cola"][rol] = q
        if rol == flujo.PUBLICADOR and "publicando" in m:
            q = m["cola"][rol]
            if ahora >= m["start"] + plan.CIERRE:
                raise jornada.Halt("Publicación parcial al alcanzar el cierre. Revisar el diario antes de continuar")
            flujo.publicar(reg, m, tareas)
            flujo.anotar(m, rol, q, "publicación recuperada", ahora)
            flujo.soltar(m, rol, ahora)
        if not otras:
            fcntl.flock(comun, fcntl.LOCK_SH)
        flujo.actualizar(m, rol, "conectado", ahora)
        reg.guardar(m)
        return m, (comun, propio)


def registrar_recursos(m, s, rol, ahora):
    maximos = m["maximos"]
    maximos["ram"] = max(maximos.get("ram", 0), s["used_pct"])
    maximos["grupo"] = max(maximos.get("grupo", 0), s["peak"])
    for nombre in ("tmp_free", "disk_free"):
        maximos[nombre] = min(maximos.get(nombre, s[nombre]), s[nombre])
    if rol in m["cola"]:
        m["cola"][rol]["consumo"] = s["scope_current"]
    if s["action"] == "stop":
        m["detener"] = s["reason"]
    orden = sorted(m["cola"], key=lambda r: (r in plan.ASTRA, r == flujo.PUBLICADOR,
                   not m["cola"][r].get("alternativa"), -m["cola"][r]["inicio"]))
    retirables = [r for r in orden if not m["cola"][r].get("retirar")]
    retirar = recursos.observar(m, s, ahora, retirables)
    if retirar:
        m["cola"][retirar]["retirar"] = True


class Vigilancia:
    def __init__(self, reg, rol, q, detener):
        self.reg, self.rol, self.q = reg, rol, q
        self.detener = detener
        self.motivo = ""
        self.anterior = None
        self.ultimo = 0

    def __call__(self):
        ahora = time.time()
        if self.motivo:
            return True
        if self.detener() or ahora >= self.q["hasta"]:
            self.motivo = "pausa" if self.detener() else "plazo"
            return True
        s = recursos.sample(self.reg.root, self.anterior)
        self.anterior = s
        with self.reg.control():
            m = self.reg.leer()
            actual = m["cola"].get(self.rol, {})
            if (actual.get("turno") != self.q["turno"] or m.get("detener")
                    or self.rol in m["pausas"]):
                self.motivo = "pausa"
            elif actual.get("retirar"):
                self.motivo = "recursos"
            elif ahora-self.ultimo >= 15 or s["action"] != "run":
                registrar_recursos(m, s, self.rol, ahora)
                if m.get("detener") or actual.get("retirar"):
                    self.motivo = "recursos"
                if ahora-self.ultimo >= 15 or self.motivo or s["action"] == "reduce":
                    m["presencia"][self.rol]["visto"] = ahora
                    self.reg.guardar(m)
                    self.ultimo = ahora
        return bool(self.motivo)


def disponible_opus(reg, m):
    return (plan.CORRECCIONES not in m["pausas"] and reg.activo(plan.CORRECCIONES)
            and plan.CORRECCIONES not in m["cola"])


def recuperar_turno(reg, tareas, rol):
    with reg.control():
        m = reg.leer()
        q = m["cola"].get(rol)
        if not q:
            return
        t = tareas[q["id"]]
        salida = reg.carpeta(q) / "captura"
        ahora = time.time()
        if q["paso"] not in (*flujo.PRUEBAS, "postgres") and t.id != "Z01":
            try:
                datos = encargos.recuperar(reg, t, rol, q)
                if datos and ahora < q["hasta"]:
                    resultado = flujo.finalizar(reg, m, tareas, rol, q, datos, ahora,
                                                opus=disponible_opus(reg, m))
                    reg.guardar(m)
                    print(f"{t.id} · respuesta recuperada · {resultado}", flush=True)
                    return
            except (Retry, ValueError):
                pass
            except jornada.Halt as exc:
                if not problema_cliente(exc):
                    raise
            finally:
                encargos.limpiar(salida)
        encargos.guardar_avance(reg, m, t, q)
        flujo.error(m, tareas, rol, q, "recuperación", ahora, interrumpida=True)
        reg.guardar(m)
        print(f"{t.id} · intento interrumpido · se conserva el taller", flush=True)


def liberar_huerfanos(m, presentes, ahora):
    """El cerrojo de la cola sigue abierto hasta que sale la guardia de su cliente."""
    cambio = False
    for rol, q in list(m["cola"].items()):
        if rol in presentes or m.get("publicando", {}).get("turno") == q["turno"]:
            continue
        if q["paso"] not in (*flujo.PRUEBAS, "postgres") and q["id"] != "Z01":
            m.setdefault("pendientes", {})[rol] = q
        flujo.soltar(m, rol, ahora, "desconectado")
        flujo.actualizar(m, rol, f"Corte en {q['id']} · repetir el comando", ahora)
        cambio = True
    return cambio


def reservar(reg, tareas, rol, s, identidad):
    with reg.control():
        m = reg.leer()
        flujo.revisar(m, identidad, tareas)
        ahora = time.time()
        if m.get("detener") or rol in m["pausas"] or ahora >= flujo.termina(m, rol):
            return None, m, "fin"
        registrar_recursos(m, s, rol, ahora)
        if m.get("detener"):
            reg.guardar(m)
            return None, m, "fin"
        presentes = activos(reg)
        cambio = liberar_huerfanos(m, presentes, ahora)
        if m.get("optimizado"):
            m["en_linea"] = sorted(presentes)
        for k, encargado in m["correcciones"].copy().items():
            if m.get("optimizado"):
                if (encargado not in presentes and encargado not in m["pausas"]
                        and encargado not in m.get("pendientes", {}) and ahora - m["cambio"] > 90):
                    otro = mejoras.corregir(m, tareas[k], m["devoluciones"].get(k, 1))
                    if otro:
                        m["correcciones"][k] = otro
                        cambio = True
                continue
            if (encargado == plan.CORRECCIONES and encargado not in presentes and encargado not in m["cola"]
                    and encargado not in m.get("pendientes", {})):
                m["correcciones"][k] = tareas[k].responsable
                cambio = True
        q = None
        previo = m["presencia"].get(rol, {})
        if (rol == flujo.PUBLICADOR and "C3" in m["vigentes"] and "postgres" not in m
                and m.get("siguiente_pg", 0) <= ahora < m["start"] + plan.CIERRE and "publicando" not in m):
            # Las demás colas ya pueden avanzar con C3 mientras se prueba el servidor.
            motivo = recursos.admision(m, s, ahora, activas=len(m["cola"]),
                                       nan_activas=sum(k in plan.NAN for k in m["cola"]),
                                       es_nan=False, coste=flujo.coste(rol),
                                       reserva=sum(max(0, flujo.coste(k) - v.get("consumo", 0))
                                                   for k,v in m["cola"].items()))
            if not motivo:
                q = dict(id="C3", paso="postgres", inicio=ahora, turno=uuid4().hex,
                         hasta=min(ahora+510, m["start"]+plan.CIERRE))
                m["cola"][rol] = q
                flujo.actualizar(m, rol, "PostgreSQL · ciclo y concurrencia de J20", ahora)
        else:
            q, motivo = flujo.asignar(tareas, m, rol, ahora, s, presentes)
        if not q:
            texto = ESPERAS.get(motivo, motivo)
            if rol in plan.INTEGRADORES.values() and ahora >= m["start"] + plan.CIERRE:
                texto = ("J38 · falta habilitar el uso de modelos de investigación"
                         if rol == "astra-1b" else "esperando la conciliación del cierre")
            elif rol == flujo.PUBLICADOR and ahora >= m["start"] + plan.CIERRE:
                texto = "esperando el siguiente tramo de cierre"
            elif rol == plan.CORRECCIONES and motivo in ("sin_tarea", "desconectado"):
                texto = ("disponible para correcciones e integración" if m.get("optimizado")
                         else "disponible para correcciones")
            flujo.actualizar(m, rol, texto, ahora)
        if (cambio or q or previo.get("texto") != m["presencia"][rol]["texto"]
                or ahora - previo.get("visto", 0) >= 30 or s["action"] != "run"
                or "estable_desde" in m):
            reg.guardar(m)
        return q, m, motivo


def postgres_inicial(reg, vigilar):
    info = postgres.leer(reg.root)
    if not info or not all(p["vigente"] and p["estado"] == "ok" for p in info["pruebas"].values()):
        try:
            postgres.ejecutar(reg.root, cancelar=vigilar)
        except BlockingIOError:
            raise Retry("Comprobación PostgreSQL en curso") from None
        info = postgres.leer(reg.root)
    return sorted(postgres.evidencias(info.get("pruebas", {})))


def problema_cliente(exc):
    return any(p in str(exc).lower() for p in ("cuota", "autenticación", "saldo", "permisos", "ejecutable"))


def trabajo(reg, tareas, rol, m, q, descriptores, detener):
    vigilar = Vigilancia(reg, rol, q, detener)
    problema = None
    try:
        if q["paso"] == "postgres":
            salida = postgres_inicial(reg, vigilar)
        else:
            salida = encargos.ejecutar(reg, m, tareas, rol, q, descriptores, vigilar)
    except (Retry, ValueError, InterruptedError, subprocess.SubprocessError) as exc:
        problema = str(exc)[:180] if isinstance(exc, Retry) else "Respuesta o proceso incompleto"
    except jornada.Halt as exc:
        if problema_cliente(exc):
            with reg.control():
                actual = reg.leer()
                encargos.guardar_avance(reg, actual, tareas[q["id"]], q)
                flujo.error(actual, tareas, rol, q, str(exc), time.time(), interrumpida=True)
                actual.setdefault("avisos", {})[rol] = str(exc)[:170]
                reg.guardar(actual)
            raise
        problema = str(exc)[:180]
    with reg.control():
        actual = reg.leer()
        ahora = time.time()
        if actual["cola"].get(rol, {}).get("turno") != q["turno"]:
            raise jornada.Halt("Reserva de turno sustituida")
        opus = disponible_opus(reg, actual)
        pausa_local = detener() or actual.get("detener") or rol in actual["pausas"]
        if problema or vigilar.motivo or pausa_local or ahora >= q["hasta"]:
            razon = problema or vigilar.motivo or "plazo"
            interrumpida = bool(pausa_local or vigilar.motivo in ("pausa", "recursos"))
            encargos.guardar_avance(reg, actual, tareas[q["id"]], q)
            flujo.error(actual, tareas, rol, q, razon, ahora, interrumpida=interrumpida, opus=opus)
        elif q["paso"] == "postgres":
            actual["postgres"] = salida
            flujo.anotar(actual, rol, q, "PostgreSQL · " + (", ".join(salida) or "pendiente"), ahora)
            flujo.soltar(actual, rol, ahora)
        else:
            try:
                flujo.finalizar(reg, actual, tareas, rol, q, salida, ahora, opus=opus)
            except ValueError:
                flujo.error(actual, tareas, rol, q, "Falta dictamen válido", ahora, opus=opus)
        reg.guardar(actual)
        if q["id"] == "Z03":
            encargos.cierre(reg, actual, tareas)
        print(actual["presencia"][rol]["texto"], flush=True)


def supervisar(reg, rol, reanudar=False):
    parada = False
    def detener(*_):
        nonlocal parada
        parada = True
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, detener)
    identidad = flujo.firma(reg.root)
    tareas = plan.cargar(reg.root, iniciada=reg.meta.exists())
    if motivo := clientes.comprobar(rol):
        raise jornada.Halt(motivo)
    recursos.comprobar_ventana(reg.root)
    with ExitStack() as stack:
        m, descriptores = iniciar(reg, tareas, rol, reanudar, stack, identidad, time.time())
        if m is None:
            return 0
        if rol == flujo.PRIMERO:
            print("PLAZO COMPARTIDO ACTIVO · abre las otras 13 terminales · "
                  f"cierre técnico {jornada.stamp(m['start']+plan.CIERRE)} · fin {jornada.stamp(m['end'])}", flush=True)
        else:
            print(f"{rol} · {clientes.MODELOS[rol]} · hasta {jornada.stamp(flujo.termina(m, rol))}", flush=True)
        try:
            recuperar_turno(reg, tareas, rol)
            anterior = None
            ultimo, mensaje = 0, ""
            while not parada:
                s = recursos.sample(reg.root, anterior)
                anterior = s
                q, m, motivo = reservar(reg, tareas, rol, s, identidad)
                if motivo == "fin":
                    break
                texto = m["presencia"][rol]["texto"]
                if texto != mensaje or time.monotonic()-ultimo >= 45:
                    desde = int(time.time()-m["presencia"][rol]["desde"])
                    print(f"{jornada.stamp(time.time())} · {rol} · {texto} · {desde} s", flush=True)
                    ultimo, mensaje = time.monotonic(), texto
                if q:
                    trabajo(reg, tareas, rol, m, q, descriptores, lambda: parada)
                    anterior = None
                else:
                    time.sleep(3)
        except recursos.Unsafe as exc:
            pausa(reg, motivo=str(exc))
            raise
        finally:
            with reg.control():
                m = reg.leer()
                ahora = time.time()
                if rol in m.get("metricas", {}):
                    metricas.registrar(m, rol, ahora, "desconectado")
                m["espera"].pop(rol, None)
                mensaje = m.get("detener") or m.get("avisos", {}).get(rol) or ("plazo cumplido" if ahora >= flujo.termina(m, rol)
                                                else "cola detenida")
                flujo.actualizar(m, rol, mensaje, ahora)
                reg.guardar(m)
                print(f"{rol} · {mensaje}", flush=True)
    return 0
