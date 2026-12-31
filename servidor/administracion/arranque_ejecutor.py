"""Arranque explícito del consumidor; no abre perfiles ni concede permisos."""
from contextlib import contextmanager, nullcontext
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

from . import fundadores, solicitud_nan, selector_ejecutor as seleccion

ENTORNO = ('HOME', 'PATH', 'TMPDIR', 'DJANGO_SETTINGS_MODULE', 'LA_HORDA_NAN_PROJECT',
           'LA_HORDA_NAN_TOKEN_TEST', 'LA_HORDA_DIAGNOSTICOS', 'LA_HORDA_SIN_RED',
           'LA_HORDA_SOLO_FICTICIOS')
RAIZ = Path(__file__).resolve().parents[2]


@contextmanager
def _directorio(user, project, *, crear=False):
    actor = fundadores.require_owner(user, project)
    owner = seleccion.titular()
    if (owner and actor != owner) or (not owner and not solicitud_nan.token_enabled(project.pk)):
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
        flags = os.O_NOATIME | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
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
            if seleccion.titular() and seleccion.seleccionado() != project.pk:
                return 'busy'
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


def _sesion_abierta(row):
    from servidor.agentes.presupuesto_sesion import SessionBudget, _ciclo
    budget = SessionBudget.objects.filter(owner_id=row.owner_id, project_id=row.project_id).last()
    return budget and _ciclo(budget) in ('activa', 'pausada')


def _sin_argumentos(request, campos=()):
    try:
        fundadores._real_fields(request, set(campos))
        if (request.GET or len(request.POST.getlist('csrfmiddlewaretoken')) > 1 or
                request.content_type not in ('multipart/form-data', 'application/x-www-form-urlencoded')):
            raise ValueError
    except ValueError:
        return False
    return True


def _comprobar_fallo(fd, r, fecha, identificador):
    from servidor.agentes.models import FounderAttempt
    marca = os.fstat(fd)
    if (r.state != 'error' or r.error_code != 'recovery_failed' or not r.token_test
            or not r.session_budget or r.requested_at.isoformat() != fecha or marca.st_size != 2
            or marca.st_atime_ns != round(r.requested_at.timestamp()*1_000_000)*1000
            or os.pread(fd, 2, 0) != b'WR' or FounderAttempt.objects.filter(
                project_id=r.project_id, execution_id=identificador, reconciled_at=None).exists()):
        raise PermissionError


def ofrece_rearme(user, project, r, identificador):
    try:
        with _directorio(user, project) as (_, fd):
            if fd is None or not _reservar(fd) or (seleccion.titular() and seleccion.seleccionado() != project.pk):
                return False
            _comprobar_fallo(fd, r, r.requested_at.isoformat(), identificador)
            return True
    except (OSError, PermissionDenied, RuntimeError):
        return False


def _rearmar(fd, user, project, fecha, identificador):
    from django.db import transaction
    from time import time
    from servidor.agentes import conexion_real, presupuesto_sesion, prueba_tokens
    from servidor.agentes.recuperacion_sesion import comprobar_parada, ejecucion

    with transaction.atomic():
        saldo = presupuesto_sesion.resumen(project, user=user)
        if not saldo or saldo['ejecucion'] != identificador or saldo['estado'] not in ('activa', 'pausada'):
            raise PermissionError
        filas = solicitud_nan.WebLaunchRequest.objects.select_for_update().filter(
            owner=user, project=project, token_test=True, session_budget=True)
        r = filas.first()
        if r and r.state == 'error':
            _comprobar_fallo(fd, r, fecha, identificador)
        elif r and r.state == 'stopped':
            comprobar_parada(fd, r, fecha)
        else:
            raise PermissionError
        # La comprobación existente exige ready. El cambio no se publica
        # hasta validar todo; una excepción revierte la transacción.
        if filas.filter(pk=r.pk, state=r.state, requested_at=r.requested_at).update(state='ready', error_code='') != 1:
            raise PermissionError
        servicios = conexion_real._servicios(project.pk, user, solicitud=r)
        grant = servicios.permiso(servicios.titular())
        ahora = time()
        if (ejecucion(r, grant, ahora) != identificador or not prueba_tokens.permiso_explicito(grant, user, ahora)
                or not prueba_tokens.modelos_validos(r.models) or servicios.modelos() != r.models):
            raise PermissionError
        if r.state == 'stopped':
            os.ftruncate(fd, 2)
        return r.state, r.error_code


@never_cache
@require_POST
@csrf_protect
def iniciar(request, project_id):
    project = fundadores._owned(request, project_id)
    reanudar = request.POST.get('accion') == 'reanudar'
    campos = ('accion', 'requested_at', 'execution_id') if reanudar else ()
    if not _sin_argumentos(request, campos):
        return HttpResponseBadRequest()
    try:
        guard = seleccion.selector(escribir=True) if seleccion.titular() else nullcontext()
        with _directorio(request.user, project, crear=not reanudar) as (path, fd), guard as selector:
            if fd is None or not _reservar(fd):
                return HttpResponse(status=409)
            if selector is not None:
                chosen = seleccion.seleccionado()
                if reanudar and chosen != project.pk:
                    return HttpResponse(status=409)
                prior = solicitud_nan.WebLaunchRequest.objects.filter(owner=request.user).exclude(project=project).first()
                if prior and (solicitud_nan._vigente(prior) or _sesion_abierta(prior)):
                    return HttpResponse('Finaliza la sesión anterior. / End the previous session.', status=409)
            extra = []
            if reanudar:
                fecha, identificador = request.POST['requested_at'], request.POST['execution_id']
                try:
                    previo = _rearmar(fd, request.user, project, fecha, identificador)
                except PermissionError:
                    return HttpResponse(status=409)
                extra = ['--reanudar', fecha, identificador]
            else:
                solicitudes = solicitud_nan.WebLaunchRequest.objects.filter(
                    owner=request.user, project=project, session_budget=True)
                if (os.fstat(fd).st_size == 2 and os.pread(fd, 2, 0) == b'WR'
                        and solicitudes.filter(state='error', error_code='recovery_failed').exists()
                        or os.fstat(fd).st_size >= 2 and solicitudes.filter(state__in=('ready', 'stopped')).exists()):
                    from servidor.agentes.presupuesto_sesion import resumen
                    saldo = resumen(project, user=request.user)
                    if saldo and saldo['estado'] in ('activa', 'pausada'):
                        return HttpResponse(status=409)
                if selector is not None:
                    seleccion.elegir(selector, project)
                os.ftruncate(fd, 0)
            env = {k: os.environ[k] for k in ENTORNO if k in os.environ}
            if selector is not None:
                env['LA_HORDA_NAN_PROJECT'] = project.pk
                env['LA_HORDA_NAN_SESSION_ONLY'] = '1'
            argv = [
                sys.executable, '-B', '-s', '-c',
                'from servidor.agentes.sesion_portal_nan import portal; raise SystemExit(portal())',
                str(fd), str(os.getpid()),
                '--proyecto', project.pk, '--titular', request.user.get_username(),
                '--directorio', str(path), '--prueba-tokens', *extra]
            try:
                proc = subprocess.Popen(argv, cwd=RAIZ, pass_fds=(fd,),
                    env=env,
                    start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL)
            except OSError:
                if reanudar:
                    if previo[0] == 'stopped':
                        os.pwrite(fd, b'S', 2)
                    solicitud_nan.WebLaunchRequest.objects.filter(owner=request.user, project=project,
                        requested_at=fecha, state='ready').update(state=previo[0], error_code=previo[1])
                raise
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
        guard = seleccion.selector(escribir=True) if seleccion.titular() else nullcontext()
        with _directorio(request.user, project) as (_, fd), guard as selector:
            if selector is not None and seleccion.seleccionado() != project.pk:
                return HttpResponse(status=409)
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
