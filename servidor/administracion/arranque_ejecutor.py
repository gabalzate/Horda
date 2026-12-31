"""Arranque explícito del consumidor; no abre perfiles ni concede permisos."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import stat
import subprocess
import sys
from threading import Thread

from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST

from . import fundadores, solicitud_nan

ENTORNO = ('HOME', 'PATH', 'TMPDIR', 'DJANGO_SETTINGS_MODULE', 'LA_HORDA_NAN_PROJECT',
           'LA_HORDA_NAN_TOKEN_TEST', 'LA_HORDA_DIAGNOSTICOS', 'LA_HORDA_SIN_RED',
           'LA_HORDA_SOLO_FICTICIOS')
RAIZ = Path(__file__).resolve().parents[2]


@contextmanager
def _directorio(user, project, *, crear=False):
    fundadores.require_owner(user, project)
    if not solicitud_nan.token_enabled(project.pk):
        raise PermissionDenied
    path = Path(os.environ.get('LA_HORDA_NAN_DIRECTORIO', ''))
    if not path.is_absolute() or path.resolve(strict=True) != path or path.is_relative_to(RAIZ):
        raise PermissionDenied
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        meta = os.fstat(fd)
        if meta.st_uid != os.geteuid() or stat.S_IMODE(meta.st_mode) != 0o700:
            raise PermissionDenied
        # conexion_real reserva el directorio mismo durante la conexión.
        # Este cerrojo distinto cubre también la espera previa de la solicitud.
        flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
        try:
            lock = os.open('.arranque-portal.lock', flags | (os.O_CREAT if crear else 0),
                           0o600, dir_fd=fd)
        except FileNotFoundError:
            if crear:
                raise
            yield path, None
            return
        try:
            meta = os.fstat(lock)
            if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.geteuid() or
                    stat.S_IMODE(meta.st_mode) != 0o600 or meta.st_nlink != 1):
                raise PermissionDenied
            yield path, lock
        finally:
            os.close(lock)
    finally:
        os.close(fd)


def _reservar(fd):
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def estado(user, project):
    try:
        with _directorio(user, project) as (_, fd):
            if fd is None or _reservar(fd):
                return 'off'
            marca = os.fstat(fd).st_size
            if marca == 0:
                return 'starting'
            if marca == 1:
                return 'waiting'
            if marca == 2 and solicitud_nan.estado_web(user, project) == 'ready':
                return 'ready'
            return 'unavailable'
    except (OSError, PermissionDenied, RuntimeError):
        return 'unavailable'


def _sin_argumentos(request):
    try:
        fundadores._real_fields(request, set())
        if (request.GET or len(request.POST.getlist('csrfmiddlewaretoken')) > 1 or
                request.content_type not in ('multipart/form-data', 'application/x-www-form-urlencoded')):
            raise ValueError
    except ValueError:
        return False
    return True


@never_cache
@require_POST
@csrf_protect
def iniciar(request, project_id):
    project = fundadores._owned(request, project_id)
    if not _sin_argumentos(request):
        return HttpResponseBadRequest()
    try:
        with _directorio(request.user, project, crear=True) as (path, fd):
            if not _reservar(fd):
                return HttpResponse(status=409)
            os.ftruncate(fd, 0)
            proc = subprocess.Popen([
                sys.executable, '-B', '-s', '-c',
                'from servidor.agentes.sesion_portal_nan import portal; raise SystemExit(portal())',
                str(fd), str(os.getpid()),
                '--proyecto', project.pk, '--titular', request.user.get_username(),
                '--directorio', str(path), '--prueba-tokens'], cwd=RAIZ, pass_fds=(fd,),
                env={k: os.environ[k] for k in ENTORNO if k in os.environ},
                start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL)
            Thread(target=proc.wait, daemon=True).start()
    except (OSError, RuntimeError):
        return HttpResponse(status=503)
    return redirect('project_founders', project_id=project.pk)


@never_cache
@require_POST
@csrf_protect
def detener(request, project_id):
    project = fundadores._owned(request, project_id)
    if not _sin_argumentos(request):
        return HttpResponseBadRequest()
    try:
        with _directorio(request.user, project) as (_, fd):
            if fd is not None:
                # Incluso tras una caída: desarmar la recuperación antes de
                # tocar la BD. El supervisor exige el marcador ready intacto.
                _reservar(fd)
                os.pwrite(fd, b'S', 2)
                filas = solicitud_nan.WebLaunchRequest.objects.filter(
                    owner=request.user, project=project, state='ready')
                fecha = filas.values_list('requested_at', flat=True).first()
                if fecha and round(fecha.timestamp() * 1_000_000) * 1000 == os.fstat(fd).st_atime_ns:
                    filas.filter(requested_at=fecha).update(state='stopped')
    except (OSError, RuntimeError):
        return HttpResponse(status=503)
    return redirect('project_founders', project_id=project.pk)


@never_cache
@require_POST
@csrf_protect
def solicitar(request, project_id):
    project = fundadores._owned(request, project_id)
    if (os.environ.get('LA_HORDA_NAN_DIRECTORIO') and solicitud_nan.token_enabled(project.pk)
            and estado(request.user, project) != 'waiting'):
        return HttpResponse(status=409)
    return solicitud_nan.solicitar(request, project_id)
