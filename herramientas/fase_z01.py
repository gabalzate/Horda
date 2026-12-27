"""Inventario, comprobaciones previas y criterios de aceptación de La Horda."""
import socket
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from herramientas import postgresql, recursos8, z01
from herramientas.duodecima import validacion as v

CICLO = "pruebas.test_postgresql.ClusterTests.test_server_cycle"
LIMITE = 2640
# Inventario, reparto y serie paralela están en herramientas/z01.py,
# incluido en la huella de la versión.
Bloqueo = z01.Bloqueo


def margen():
    estado = recursos8._host(Path("/var/tmp"))
    if motivo := recursos8._space(estado):
        raise Bloqueo(motivo)
    if estado["used_pct"] >= 92 or estado["pressure"] >= 5:
        raise Bloqueo("Presión alta de memoria. Repite la serie cuando haya margen")


def ejecutar(python, copia, env, codigo, argumentos, limite):
    inicio = time.monotonic()
    with subprocess.Popen([python, "-I", "-B", "-c", codigo, *argumentos],
                          cwd=copia, env=env, start_new_session=True,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as proceso:
        try:
            while proceso.poll() is None:
                ahora = time.monotonic()
                if ahora - inicio >= limite:
                    raise Bloqueo("Tiempo agotado en la comprobación local")
                margen()
                try:
                    proceso.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
            return proceso.returncode
        finally:
            if proceso.poll() is None:
                v._terminar(proceso)
            v._limpiar(copia.parent / "t")


def previa(python, copia, env):
    print("Comprobando sockets locales y ciclo de PostgreSQL…", flush=True)
    try:
        with socket.socket() as servidor:
            servidor.bind(("127.0.0.1", 0))
            servidor.listen()
        postgresql.require("postgres", "initdb", "pg_ctl", "psql")
        postgresql.check_socket(copia.parent / "t")
    except (OSError, postgresql.Unavailable) as exc:
        raise Bloqueo("Revisa los sockets locales y los ejecutables de PostgreSQL en Herdr") from exc
    ruta = copia.parent / "postgres.json"
    if ejecutar(python, copia, env, v._EJECUTOR, ["previa", ruta, CICLO], 90) != 10:
        raise Bloqueo("Se interrumpió el ciclo local de PostgreSQL")
    if v._leer(ruta) != dict(ejecutadas=1, completa=True, fallidas=[], omitidas=[]):
        raise Bloqueo("Falló o se omitió " + CICLO)


def serie(python, fuentes, resumen, seco, listar):
    # La ruta final incluye el nombre aleatorio de cada ensayo y el socket.
    # /var/tmp mantiene la copia en disco incluso si la raíz del proyecto es larga.
    with TemporaryDirectory(dir=None if seco else "/var/tmp", prefix="z-") as tmp:
        trabajo = Path(tmp).resolve()
        copia, env = v._preparar(trabajo, fuentes, True)
        ruta = trabajo / "casos.json"
        codigo = ejecutar(python, copia, env, z01.INVENTARIO, [ruta], 90)
        grupos = z01.leer_inventario(ruta)
        nombres = z01.aplanar(grupos)
        resumen["disponibles"] = len(nombres)
        print(f"{len(nombres)} pruebas descubiertas · tablero validar", flush=True)
        if listar:
            print("\n".join(nombres))
        if codigo or not (v._DOCUMENTALES | {CICLO.removeprefix("pruebas.")}) <= set(nombres):
            raise Bloqueo("Descubrimiento incompleto o casos obligatorios ausentes")
        partes = z01.repartir(grupos)
        z01.cubrir(grupos, partes)
        if seco:
            print("En seco · sin ejecutar casos, abrir puertos ni iniciar PostgreSQL")
            return
        previa(python, copia, env)
        print("PostgreSQL y sockets disponibles · iniciando serie completa en "
              f"{len(partes)} partes (máximo {z01.PROCESOS} simultáneas)", flush=True)
        info = z01.serie(python, trabajo, fuentes, grupos, partes, LIMITE, margen)
        # Las copias validan un único tablero; conservar cada fallo de prueba.
        if "tablero.validar" in info["fallidas"]:
            info["fallidas"] = [n for n in info["fallidas"] if n != "tablero.validar"]
            info["fallidas"].append("tablero.validar")
        resumen.update(info)
        print(f'{info["ejecutadas"]} casos · {len(info["fallidas"])} fallos · '
              f'{len(info["omitidas"])} omisiones')
        for nombre in info["fallidas"]:
            print("Fallo ·", nombre)
        for nombre in set(info["omitidas"]) - v._DOCUMENTALES:
            print("Omisión inesperada ·", nombre)
        if info["fallidas"] or not info["completa"] or info["ejecutadas"] != len(nombres):
            raise Bloqueo("La serie o el tablero fallaron o quedaron incompletos")
        if sorted(info["omitidas"]) != sorted(v._DOCUMENTALES):
            raise Bloqueo("Las omisiones deben ser exactamente las seis documentales")
