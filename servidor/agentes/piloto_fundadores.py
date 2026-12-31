"""Terminal del titular del ensayo local de La Horda."""
from contextlib import contextmanager
import getpass
import os
import re
import signal
import sys
from time import sleep
import warnings


STEPS = {
    "waiting_start": "Esperando el inicio de P1 en el proyecto",
    "waiting_participants": "El proyecto requiere más de dos originales. El titular debe revisar la ronda",
    "waiting_children": "Las subpreguntas necesitan permiso del titular",
    "completed": "Se guardó una propuesta independiente",
    "reveal": "Se abrieron las dos propuestas",
    "discuss": "Se registró la crítica",
    "split": "Se dividió la pregunta",
    "atomic": "Se registró una pregunta atómica",
    "published": "Ya se pueden consultar las ofertas de las hojas",
    "idle": "Sin turnos disponibles. Revisa las ofertas y los permisos de las subpreguntas",
    "manual": "Hace falta revisión del titular. No se repetirán los turnos",
    "paused": "Proyecto en pausa",
    "waiting_inputs": "Una rama necesita datos o ayuda humana",
    "token_limit": "El saldo de tokens no cubre el encargo y su margen",
    "pending_outcome": "Hay una reserva pendiente de conciliación",
    "fund_unavailable": "Fondo no disponible. Comprueba vigencia y límites",
    "stale": "Cambió el proyecto. Actualizando",
}


def _signin():
    from django.contrib.auth import authenticate
    from django.core.exceptions import PermissionDenied
    from servidor.administracion.proyectos import require_administrator

    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        user = authenticate(username=input("Administrador del piloto > "),
                            password=getpass.getpass("Contraseña local (oculta) > "))
    if user is None:
        raise PermissionDenied
    require_administrator(user)
    return user


@contextmanager
def _stopping():
    """Atender la señal entre turnos para conservar la medición y el acuse."""
    stop = False

    def request_stop(signum, frame):
        nonlocal stop
        stop = True

    previous = {sig: signal.signal(sig, request_stop) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        yield lambda: stop
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _run(args):
    from servidor.agentes import catalogo, fundadores
    from .autonomia import connected, _owner

    print("La Horda · Ensayo automático local sin llamadas a proveedores ni recargas", flush=True)
    user = _signin()
    project = _owner(args.proyecto, user)
    print("Proyecto ·", project.pk)
    print("P1 ·", " ".join(project.root.text.split())[:250])
    amount = args.tokens_diarios
    limits = None
    if amount is None and fundadores.summary(user=user)["status"] in {"unconfigured", "expired"}:
        amount = fundadores.POR_IDENTIDAD
        limits = {name: int(input(f"{name} · límite diario de tokens ficticios > "))
                  for name in catalogo.profiles()}
    print("Este proceso hará propuestas de ensayo, deliberará y publicará ofertas en las ramas autorizadas.")
    if input("Para conectar y atender los permisos de este proyecto escribe INICIAR > ").strip() != "INICIAR":
        return 0
    with _stopping() as stopping, connected(args.directorio, project.pk, user=user, daily_tokens=amount,
                                         limits=limits) as worker:
        for name, link in worker.links.items():
            print(name, "·", link.agent_id[:12])
        print("Fundadores conectados · Vuelve a cargar P1 · Ctrl+C para desconectar", flush=True)
        previous = None
        while not stopping():
            state = worker.step()
            if state != previous or state in ("completed", "atomic"):
                print("La Horda ·", STEPS.get(state, "Revisa el estado de la ronda · " + state), flush=True)
            previous = state
            if not stopping():
                sleep(0.5 if state in {"completed", "reveal", "discuss", "split", "atomic"} else 4)
    print("La Horda · Fundadores desconectados")
    return 0


def main(args):
    if not re.fullmatch("[0-9a-f]{32}", args.proyecto):
        raise ValueError("Copia el identificador del proyecto de ensayo")
    if not sys.stdin.isatty():
        raise ValueError("Se necesita la terminal interactiva del administrador")
    os.environ["DJANGO_SETTINGS_MODULE"] = "servidor.ensayo"
    import django
    django.setup()
    from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
    from django.db import DatabaseError
    from .contrato import Rejected

    try:
        return _run(args)
    except (EOFError, KeyboardInterrupt):
        print("\nLa Horda · Fin de la ejecución local")
        return 0
    except (ObjectDoesNotExist, PermissionDenied, getpass.GetPassWarning):
        raise ValueError("Comprueba el acceso del titular, el proyecto y el fondo de ensayo") from None
    except DatabaseError:
        raise RuntimeError("Comprueba que el piloto local esté iniciado y actualizado") from None
    except Rejected as exc:
        raise ValueError("El piloto rechazó el turno · " + exc.error["code"]) from None
