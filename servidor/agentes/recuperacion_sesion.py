"""Reconectar sin alta, sin reservar otro presupuesto y sin repetir intentos."""
import logging
import os
from time import sleep, time


def ejecucion(r, grant, instante):
    if (not grant or grant.get('session_budget') is not True or grant.get('cost_consent') != 'tokens-v2'
            or grant.get('requested_at') != r.requested_at.isoformat() or grant.get('models') != r.models
            or grant.get('period_start') != r.observed_period_start or grant.get('period_end') != r.observed_period_end
            or not grant.get('execution_id') or not r.observed_period_start <= instante < r.observed_period_end):
        raise PermissionError
    ids = grant.get('identities')
    if (type(ids) is not dict or ids.keys() != r.models.keys() or r.individual.keys() != ids.keys()
            or len(set(ids.values())) != len(ids)
            or grant.get('individual') != {uid: r.individual[name] for name, uid in ids.items()}):
        raise PermissionError
    return grant['execution_id']


def comprobar_parada(fd, r, fecha):
    marca = os.fstat(fd)
    if (not r or r.requested_at.isoformat() != fecha or marca.st_size != 3
            or round(r.requested_at.timestamp()*1_000_000)*1000 != marca.st_atime_ns
            or os.pread(fd, 3, 0) != b'WRS'):
        raise PermissionError


def recuperar(user, project, parar, *, solicitud=None, reservado=None, esperado=None):
    """Hook síncrono del supervisor privado. Nunca espera una solicitud nueva."""
    from servidor.administracion.arranque_ejecutor import _directorio, _reservar
    from servidor.administracion.models import WebLaunchRequest
    from herramientas.produccion_nan import Cuenta
    from . import conexion_real as conexion, presupuesto_sesion, prueba_tokens

    from contextlib import nullcontext
    with (nullcontext(reservado) if reservado else _directorio(user, project)) as (path, fd):
        if fd is None or (not reservado and not _reservar(fd)) or os.fstat(fd).st_size != 2 or parar():
            return False
        filas = WebLaunchRequest.objects.filter(owner=user, project=project, state='ready',
                                                token_test=True, session_budget=True)
        r = solicitud if solicitud is not None else filas.first()
        if not r or round(r.requested_at.timestamp() * 1_000_000) * 1000 != os.fstat(fd).st_atime_ns:
            return False
        propia = filas.filter(pk=r.pk, requested_at=r.requested_at, models=r.models, individual=r.individual,
                             observed_period_start=r.observed_period_start, observed_period_end=r.observed_period_end)
        error = None
        etapa = 'servicios'
        try:
            servicios = conexion._servicios(project.pk, user, solicitud=r)
            titular = servicios.titular
            def comprobar():
                raiz = titular()
                if (parar() or not propia.exists() or not prueba_tokens.habilitado(project.pk)
                        or not prueba_tokens.modelos_validos(r.models) or servicios.modelos() != r.models
                        or os.fstat(fd).st_size != 2):
                    raise PermissionError
                grant = servicios.permiso(raiz)
                ahora = time()
                identificador = ejecucion(r, grant, ahora)
                if esperado and esperado != (r.requested_at.isoformat(), identificador):
                    raise PermissionError
                if not prueba_tokens.permiso_explicito(grant, user, ahora):
                    raise PermissionError
                return raiz, identificador

            etapa = 'permiso'
            _, identificador = comprobar()
            def vigente():
                raiz, actual = comprobar()
                if actual != identificador:
                    raise PermissionError
                return raiz

            servicios.titular = vigente
            etapa = 'perfiles'
            vistos = conexion._perfiles_locales(path)
            if not r.models.keys() <= vistos.keys() or not conexion._huellas_previas(user):
                raise PermissionError
            etapa = 'cuenta'
            cuenta = Cuenta(user.pk, (r.observed_period_start, r.observed_period_end), 140_000_000,
                            0, (project.pk, r.requested_at))
            etapa = 'conexion'
            with conexion._conectado(path, user=user, servicios=servicios, transporte=cuenta,
                                     confirmacion=dict(vistos=vistos, nuevas=False)) as trabajador:
                while not parar() and os.fstat(fd).st_size == 2:
                    etapa = 'vigencia'
                    vigente()
                    etapa = 'presupuesto'
                    if not presupuesto_sesion.habilitados(project.pk, identificador):
                        sleep(0.5)
                        continue
                    etapa = 'paso'
                    resultado = trabajador.paso()
                    sleep(0.5 if resultado['state'] in conexion.AVANCES else 4)
                etapa = 'cierre'
        except PermissionError:
            error = 'recovery_denied'
        except Exception:
            error = 'recovery_failed'
        if error:
            from . import diagnostico_real
            diagnostico_real.registrar(project.pk, 'recuperacion:' + r.requested_at.isoformat(),
                                      'recuperacion', etapa, None, {}, {}, None, adapter_code=error)
            logging.getLogger(__name__).warning('%s etapa=%s', error, etapa)
        # No leer un marcador ready: su atime vincula la solicitud exacta.
        longitud = os.fstat(fd).st_size
        if longitud == 3 and os.pread(fd, 1, 2) == b'S':
            propia.update(state='stopped')
        elif longitud != 2 or (error and (error != 'recovery_denied' or not parar())):
            propia.update(state='error', error_code=error or 'recovery_denied')
        return error is None
