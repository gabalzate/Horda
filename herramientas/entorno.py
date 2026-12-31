"""Ciclo del ensayo privado de La Horda en Linux."""

from contextlib import ExitStack, contextmanager
import fcntl
import os
import re
import select
import signal
import subprocess
import sys
import time

from .postgresql import Cluster, ROOT, private_directory


@contextmanager
def _archivo(path):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        yield fd
    finally:
        os.close(fd)


def _libre(fd):
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def _esperar(condicion, segundos):
    limite = time.monotonic() + segundos
    while not condicion():
        if time.monotonic() >= limite:
            raise RuntimeError("Tiempo agotado · comprueba el registro de ensayo")
        time.sleep(0.1)


def _terminar(proceso):
    proceso.stdin.close()
    if proceso.poll() is None:
        try:
            proceso.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proceso.kill()
            proceso.wait()
    proceso.stdout.close()


def _web():
    from django.core.servers.basehttp import ThreadedWSGIServer, WSGIRequestHandler
    from django.core.wsgi import get_wsgi_application

    app = get_wsgi_application()
    web = ThreadedWSGIServer(("127.0.0.1", 0), WSGIRequestHandler)
    web.set_app(app)
    web.timeout = 0.2
    return web


_NAN = ('LA_HORDA_NAN_PROJECT', 'LA_HORDA_NAN_TOKEN_TEST', 'LA_HORDA_NAN_DIRECTORIO')
_PRIVADAS = (*_NAN, 'LA_HORDA_DIAGNOSTICOS', 'LA_HORDA_SIN_RED', 'LA_HORDA_SOLO_FICTICIOS')


def _recuperador(home):
    project = os.environ.get(_NAN[0])
    if not project and os.environ.get('LA_HORDA_NAN_OWNER'):
        from servidor.administracion.selector_ejecutor import seleccionado
        project = seleccionado()
    if (not project or not os.environ.get(_NAN[2]) or os.environ.get(_NAN[1]) != '1'
            or (home / 'detener').exists()):
        return None
    env = {k: os.environ[k] for k in (*_PRIVADAS, 'HOME', 'PATH', 'DJANGO_SETTINGS_MODULE') if k in os.environ}
    env[_NAN[0]] = project
    return subprocess.Popen([sys.executable, '-B', '-s', '-m', 'herramientas.entorno',
                             '--recuperar', str(os.getpid())], cwd=ROOT, env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True)


def _reanudar(padre):
    import ctypes
    import django
    # Linux: no dejar un consumidor huérfano, ni durante una llamada bloqueante.
    if ctypes.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0) or os.getppid() != padre:
        return
    django.setup()
    from servidor.administracion.models import WebLaunchRequest
    from servidor.agentes.recuperacion_sesion import recuperar
    home = Cluster().home
    filas = WebLaunchRequest.objects.select_related('owner', 'project').filter(
        project_id=os.environ[_NAN[0]], state='ready', session_budget=True, token_test=True)
    candidatos = list(filas[:2])
    if len(candidatos) == 1:
        r = candidatos[0]
        anterior = home / 'ultima-parada'
        if anterior.exists() and anterior.stat().st_mtime_ns >= round(r.requested_at.timestamp()*1_000_000)*1000:
            return
        recuperar(r.owner, r.project, lambda: (home / 'detener').exists() or os.getppid() != padre,
                  solicitud=r)


def _cerrar_recuperador(proc):
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def _servir(cluster, fd):
    from django.core.management import call_command

    home = cluster.home
    listo = home / "puerto"
    parar = home / "detener"
    with ExitStack() as recursos:
        if cluster.start(managed=True):
            recursos.callback(cluster.stop, managed=True)
        web = recursos.enter_context(_web())
        # Tanto la web como las tareas necesitan el mismo esquema antes de
        # anunciar el primer latido. Lo aplica una vez el supervisor.
        call_command("migrate", interactive=False, verbosity=0)
        tareas = subprocess.Popen([sys.executable, "-B", "-m", "servidor.tareas", "--supervisado"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  pass_fds=(fd,))
        recursos.callback(_terminar, tareas)
        # Una marca de la ejecución anterior podría seguir vigente.
        if not select.select([tareas.stdout], [], [], 15)[0]:
            raise RuntimeError("Tiempo agotado al iniciar el proceso de tareas")
        marca = tareas.stdout.readline().strip()
        if not re.fullmatch(rb"[0-9a-f]{32}", marca) or tareas.poll() is not None:
            raise RuntimeError("El proceso de tareas no confirmó la primera escritura")
        from servidor.comprobacion import reciente
        if reciente() != marca.decode():
            raise RuntimeError("Django no recuperó la primera marca de tareas")
        temporal = home / "puerto.tmp"
        temporal.write_text(str(web.server_port))
        recursos.callback(temporal.unlink, missing_ok=True)
        if parar.exists():
            raise RuntimeError("Arranque interrumpido antes de publicar el puerto")
        recursos.callback(listo.unlink, missing_ok=True)
        recuperador = _recuperador(home)
        if recuperador is not None:
            recursos.callback(_cerrar_recuperador, recuperador)
        temporal.replace(listo)
        while not parar.exists():
            if tareas.poll() is not None:
                raise RuntimeError("El proceso de tareas terminó inesperadamente")
            web.handle_request()


def _supervisar():
    cluster = Cluster()
    cluster.connection()
    if len(sys.argv) != 2 or not os.path.samestat(
            os.fstat(int(sys.argv[1])), (cluster.home / "supervisor").lstat()):
        raise RuntimeError("Usa ./piloto iniciar")
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: (cluster.home / "detener").touch())
    try:
        _servir(cluster, int(sys.argv[1]))
    except Exception as exc:
        print(exc, file=sys.stderr)
        (cluster.home / "error").write_text(str(exc))
        return 1
    return 0


def _arrancar(home, fd):
    for nombre in ("puerto", "puerto.tmp", "detener", "error"):
        (home / nombre).unlink(missing_ok=True)
    env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(home),
           "DJANGO_SETTINGS_MODULE": "servidor.ensayo", "PYTHONNOUSERSITE": "1"}
    # El supervisor web conserva el bloqueo hasta terminar la limpieza.
    with _archivo(home / "ensayo.log") as log:
        os.lseek(log, 0, os.SEEK_END)
        proceso = subprocess.Popen(
            [sys.executable, "-B", "-m", "herramientas.entorno", str(fd)], cwd=ROOT,
            stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env,
            pass_fds=(fd,), start_new_session=True)
    try:
        _esperar(lambda: proceso.poll() is not None or (home / "puerto").exists(), 100)
        if proceso.poll() is not None:
            error = home / "error"
            raise RuntimeError(error.read_text() if error.exists() else "Revisa ensayo.log")
        if (home / "detener").exists():
            raise RuntimeError("Arranque interrumpido por una petición de parada")
    except BaseException:
        (home / "detener").touch()
        proceso.wait(timeout=60)
        raise


def gestionar(iniciar):
    cluster = Cluster()
    home = cluster.home
    # Serializar las órdenes incluso durante la primera preparación.
    with ExitStack() as stack:
        directorio = os.open(ROOT, os.O_DIRECTORY)
        stack.callback(os.close, directorio)
        fcntl.flock(directorio, fcntl.LOCK_EX)
        if iniciar:
            cluster.prepare()
        elif not home.exists():
            print("Ensayo detenido")
            return
        else:
            private_directory(home)
            if not (home / "supervisor").exists():
                print("Ensayo detenido")
                return
            # El modo 0700 no demuestra que la carpeta sea de este ensayo.
            cluster.connection()
        fd = stack.enter_context(_archivo(home / "supervisor"))
        libre = _libre(fd)
        # Si se perdió el supervisor, recuperar solo su instancia exacta.
        if libre and (home / "instancia").exists():
            cluster.stop(managed=True)
        if iniciar:
            if libre:
                _arrancar(home, fd)
            puerto = int((home / "puerto").read_text())
            print(f"La Horda · http://127.0.0.1:{puerto}/")
            print(f"Diagnóstico técnico · http://127.0.0.1:{puerto}/comprobar/")
        else:
            # Solo la orden voluntaria inhibe la recuperación posterior.
            (home / 'ultima-parada').touch()
            (home / "detener").touch()
            if not libre:
                _esperar(lambda: _libre(fd), 50)
                if (home / "instancia").exists():
                    cluster.stop(managed=True)
                if (home / "error").exists():
                    raise RuntimeError((home / "error").read_text())
            (home / "puerto").unlink(missing_ok=True)
            print("Ensayo detenido · datos conservados")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == '--recuperar':
        sys.exit(_reanudar(int(sys.argv[2])))
    sys.exit(_supervisar())
