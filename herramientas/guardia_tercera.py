"""Vigilar el grupo de una llamada aislada si desaparece su supervisor."""
import os
import signal
import subprocess
import sys


def guard(parent, argv):
    """Dentro de una sesión exclusiva, evitar dejar un escritor huérfano."""
    if os.getpid() != os.getpgrp() or os.getppid() != parent:
        return 1
    proc = subprocess.Popen(argv, close_fds=False)
    # La señal de parada va a todo este grupo. Esperar al cliente para
    # que el supervisor pueda forzar el cierre si este ignora SIGTERM.
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    while os.getppid() == parent:
        try:
            status = proc.wait(timeout=0.5)
            return status if status >= 0 else 128 - status
        except subprocess.TimeoutExpired:
            continue
    # Solo afecta al grupo recién creado para esta llamada. No se toma
    # ningún PID de los archivos de estado ni se alcanza a otra terminal.
    os.killpg(os.getpgrp(), signal.SIGKILL)


if __name__ == "__main__":
    raise SystemExit(guard(int(sys.argv[1]), sys.argv[2:]))
