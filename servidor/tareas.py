"""Proceso local de La Horda. Salud, plazos y convocatorias expresamente habilitadas."""

import argparse
import os
import select
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Thread


LOTE_RONDAS = 8

# Vigencia del contacto de un fundador. Pasados 90 s sin latido figura
# desconectado (pruebas/test_ejecucion.py, comprobación a los 91 s).
VIGENCIA_CONTACTO = 90
# Dejar margen para el siguiente latido tras un corte transitorio.
INTERVALO_MAXIMO = VIGENCIA_CONTACTO / 3


def _check_interval(interval):
    if (isinstance(interval, bool) or not isinstance(interval, (int, float))
            or not 0 < interval <= INTERVALO_MAXIMO):
        raise ValueError("Intervalo de contacto incompatible con la vigencia")
    return interval


def _with_heartbeat(call, renew, interval):
    """Mantener el contacto mientras la operación sigue en el hilo original."""
    _check_interval(interval)
    done = Event()

    def heartbeat():
        from django.db import OperationalError, connections
        warned = False
        try:
            while not done.wait(interval):
                try:
                    renew()
                    warned = False
                except Exception as exc:
                    if not warned:
                        print("Se perdió el contacto con el fundador durante la llamada",
                              file=sys.stderr, flush=True)
                        warned = True
                    # Solo reintentar el contacto tras un fallo de transporte
                    # o de conexión. La operación y su acuse siguen en el kit.
                    if isinstance(exc, PermissionError) or not isinstance(exc, (OSError, OperationalError)):
                        return
                    connections.close_all()
        finally:
            connections.close_all()

    # El contacto previo puede estar a punto de vencer. Si ya se perdió,
    # fallar antes de iniciar la operación.
    renew()
    worker = Thread(target=heartbeat, name="latido-fundador")
    worker.start()
    try:
        return call()
    finally:
        done.set()
        worker.join()


def run_local_turn(project_id, candidates, *, user, links, call, interval=30):
    """Atender como máximo un encargo local con las conexiones del kit.

    El kit conserva el control de la solicitud, la reserva y el acuse.
    No hay reenvío ni cambio de titular una vez iniciada la llamada. El kit
    reserva con assignment["run_id"]. Sin él no se acredita una respuesta
    incierta y el vencimiento se propaga.
    """
    # Rechazar antes de registrar contactos o elegir encargo.
    _check_interval(interval)
    from .agentes import ejecucion, fundadores

    links = dict(links)
    assignment = ejecucion.next_assignment(project_id, candidates, user=user, links=links)
    if assignment is None:
        return None
    link = links[assignment["founder"]]

    def renew():
        link.latido()
        fundadores.record_connections(links, user=user)

    return _with_heartbeat(lambda: call(assignment, link), renew, interval)


def deadline_reporter():
    """Avisar solo al cambiar el diagnóstico de un plazo que se volvió a leer."""
    failures = {}

    def report(key, reason):
        if failures.get(key) == reason:
            return
        if reason is None:
            del failures[key]
            message = "Plazo de revisión recuperado"
        else:
            failures[key] = reason
            message = f"Revisión omitida · {reason}"
        project, event = key
        print(f"{message} · investigación {project} · ronda {event}", file=sys.stderr, flush=True)

    return report


def supervise_rounds(cursor=None, *, review=True, review_cursor=None, report=None):
    """Retomar desde los eventos. Perder los dos cursores solo repite lecturas."""
    from .investigacion.rondas import review_due_rounds
    from .agentes.planificacion import resume_pending
    if review or review_cursor is not None:
        review_cursor = review_due_rounds(local_limit=LOTE_RONDAS, after=review_cursor, report=report)
    return resume_pending(after=cursor), review_cursor


def local_pass(cursor=None, subtotal=0):
    """Un lote por latido. Solo comunicar totales al completar el recorrido."""
    from .agentes.mercado import planning_pass

    free, following = planning_pass(after=cursor, limit=LOTE_RONDAS)
    total = None if free is None or subtotal is None else subtotal + free
    return following, total


_UNCERTAIN = object()


def _reserved(project_id, assignment, *, user):
    """Acreditar la reserva propia del intento seleccionado, no un recuento.

    Otro intento de la misma rama, incluso del mismo fundador, puede haber
    reservado entretanto. Solo cuenta el inicio sin liquidar con el run_id de
    esta selección, en la misma ejecución y con el mismo titular.
    """
    from .agentes import ejecucion
    run_id = assignment.get("run_id")
    fields = ("run_id", "event_id", "execution_id", "agent_id")
    if not isinstance(run_id, str) or not all(assignment.get(field) for field in fields):
        return False
    own = ejecucion.pending_run(project_id, assignment["event_id"], run_id, user=user)
    return (own is not None and bool(own.get("reservation_id"))
            and all(own.get(field) == assignment[field] for field in fields))


def _run_next_turn(next_turn):
    """Obtener y usar las conexiones del kit en el mismo hilo."""
    from django.db import connections
    try:
        turn = next_turn()
        if turn is None:
            return None
        options = dict(turn)
        call = options["call"]
        selected = None

        def supervised_call(assignment, link):
            nonlocal selected
            # El kit puede modificar el diccionario durante la llamada.
            selected = assignment.copy()
            return call(assignment, link)

        options["call"] = supervised_call
        try:
            return run_local_turn(**options)
        except TimeoutError:
            # El hilo de latidos ya terminó. Si venció la selección o el
            # contacto inicial, la llamada ni siquiera llegó a empezar.
            if selected is None or not _reserved(options["project_id"], selected, user=options["user"]):
                raise
            return _UNCERTAIN
    finally:
        connections.close_all()


def _collect_turn(pending):
    """Recoger el turno terminado. Una respuesta incierta no detiene la supervisión.

    Solo se anuncia si _reserved() acreditó la reserva del run_id propio. El
    intento queda iniciado y sin liquidar en el kit. Su rama figura como
    pending_outcome y next_assignment no la vuelve a elegir, por lo que no hay
    reenvío. Un vencimiento previo a la reserva y otros errores (integridad,
    permisos) se siguen propagando.
    """
    result = pending.result()
    if result is _UNCERTAIN:
        print("Respuesta incierta en el turno local · el intento queda pendiente de conciliación",
              file=sys.stderr, flush=True)
        return None
    return result


def main(*, next_turn=None):
    """El kit puede entregar los argumentos de run_local_turn o None por ciclo.

    Solo en modo supervisado y con proveedor explícito. El kit conserva
    la sesión, la reserva y el acuse dentro de su propia llamada.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--una-vez", action="store_true",
                        help="guardar una marca, imprimirla y terminar")
    parser.add_argument("--supervisado", action="store_true",
                        help="avisar al supervisor y terminar al cerrar la entrada")
    args = parser.parse_args()
    os.environ["DJANGO_SETTINGS_MODULE"] = "servidor.ensayo"
    try:
        import django
    except ImportError:
        print("Falta django en el entorno de ensayo", file=sys.stderr)
        return 1

    from django.core.exceptions import ImproperlyConfigured
    try:
        django.setup()
        from django.db import DatabaseError, connections
        from .comprobacion import INTERVALO, preparar_tabla, registrar
    except (ImproperlyConfigured, ImportError, OSError, RuntimeError, ValueError) as exc:
        print(f"No se pudo preparar el ensayo · {exc}", file=sys.stderr)
        return 1

    worker = pending = None
    try:
        preparar_tabla()
        avisar = args.supervisado
        proxima_revision = time.monotonic()
        report = deadline_reporter()
        cursor = plazos = None
        pasada, plazas, anunciado = None, 0, 0
        while True:
            marca = registrar()
            if args.una_vez or avisar:
                print(marca, flush=True)
                avisar = False
            if args.una_vez:
                return 0
            if args.supervisado:
                # Un lote de convocatorias por latido. El diagnóstico de
                # plazos conserva su frecuencia, incluso sin permisos nuevos.
                revisar = time.monotonic() >= proxima_revision
                cursor, plazos = supervise_rounds(cursor, review=revisar, review_cursor=plazos, report=report)
                if revisar:
                    proxima_revision = time.monotonic() + 60
                if revisar or pasada is not None:
                    pasada, plazas = local_pass(pasada, plazas)
                    if pasada is None:
                        if plazas != anunciado:
                            aviso = ("Lectura de planificación incompleta" if plazas is None else
                                     f"Plazas libres de planificación para el kit · {plazas}")
                            print(aviso, file=sys.stderr, flush=True)
                            anunciado = plazas
                        plazas = 0
                # Mantener la marca y los plazos durante una llamada larga.
                # Comprobar el resultado antes de solicitar otro turno. Tras
                # una respuesta incierta se sigue con otra rama autorizada.
                if next_turn is not None and (pending is None or pending.done()):
                    if pending is not None:
                        _collect_turn(pending)
                    if select.select([sys.stdin], [], [], 0)[0]:
                        return 0
                    if worker is None:
                        worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="turno-local")
                    pending = worker.submit(_run_next_turn, next_turn)
                if select.select([sys.stdin], [], [], INTERVALO)[0]:
                    if pending is not None:
                        _collect_turn(pending)
                    return 0
            else:
                time.sleep(INTERVALO)
    except DatabaseError:
        print("No se pudo registrar la marca de ensayo", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        if worker is not None:
            worker.shutdown()
        connections.close_all()


if __name__ == "__main__":
    sys.exit(main())
