"""Consumidor privado de una aprobación web nueva. No concede permisos de gasto."""
from datetime import timedelta
import json
import os
from pathlib import Path
import stat
from time import monotonic, sleep, time

from . import conexion_real as conexion
from .precios_nan import PRECIOS, VERSION


def leer(path):
    def unicos(pares):
        if len(dict(pares)) != len(pares):
            raise ValueError
        return dict(pares)

    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        s = os.fstat(fd)
        if (not stat.S_ISREG(s.st_mode) or stat.S_IMODE(s.st_mode) != 0o600
                or s.st_uid != os.geteuid() or not 0 <= time()-s.st_mtime <= 3600):
            raise PermissionError
        raw = f.read(16385)
        if len(raw) > 16384 or os.fstat(fd).st_ctime_ns != s.st_ctime_ns:
            raise ValueError
        data = json.loads(raw, object_pairs_hook=unicos)
    obligatorios = {'included_only', 'versions', 'panel'}
    fechas = {'period_start', 'period_end'}
    if (type(data) is not dict or not obligatorios <= data.keys() <= obligatorios | fechas | {'included_micros'}
            or (data.keys() & fechas not in (set(), fechas)) or data['included_only'] is not True):
        raise ValueError
    return data


class _PlanInvalido(PermissionError):
    pass


def _comprobar_catalogo(proyecto, modelos, *, exigir_plan=False):
    from herramientas import capacidades_nan
    from servidor.administracion.plan_real import Project, plan_proyecto
    proyecto_actual = Project.objects.select_related('root').get(pk=proyecto)
    if exigir_plan and len(modelos) > 2:
        from servidor.administracion.plan_real import plan_sesion
        plan = plan_sesion(proyecto_actual)
    else:
        plan = plan_proyecto(proyecto_actual, modelos)
    if exigir_plan and plan is None:
        raise _PlanInvalido('Falta el plan de la prueba')
    caps = capacidades_nan.consultar(models=tuple(dict.fromkeys(modelos.values())))
    for nombre, modelo in modelos.items():
        fila = plan[nombre] if plan is not None else dict(model=modelo, effort='', tokens=1)
        if fila['model'] != modelo:
            raise PermissionError('Modelo ajeno al plan')
        # La previsión no es un máximo de salida por petición. Los tamaños
        # efectivos se contrastan antes de cada turno.
        caps[modelo].exigir(fila['effort'] or None, 1, 1)


class ControlPortal:
    """El tamaño del cerrojo solo crece durante un arranque: el paro prevalece."""
    def __init__(self, fd, padre):
        self.fd, self.padre = fd, padre

    def esperando(self):
        os.pwrite(self.fd, b'W', 0)

    def conectado(self, solicitud):
        # Vincular una limpieza posterior solo a esta solicitud, no a otra CLI.
        micros = round(solicitud.timestamp() * 1_000_000)
        os.utime(self.fd, ns=(micros * 1000, os.fstat(self.fd).st_mtime_ns))
        os.pwrite(self.fd, b'R', 1)

    def parar(self):
        return os.getppid() != self.padre or os.fstat(self.fd).st_size >= 3


def consumir(args, user, filas, inicio, parar, ahora, control=None):
    while True:
        siguiente = _solicitud(args, user, filas, inicio, parar, ahora, control)
        if siguiente is None:
            return
        inicio = siguiente


def _solicitud(args, user, filas, inicio, parar, ahora, control):
    from herramientas.produccion_nan import _preparar_portal
    servicios = conexion._servicios(args.proyecto, user)
    titular = servicios.titular
    base = filas.filter(owner=user, project_id=args.proyecto, requested_at__gt=inicio)
    siguiente_purga = 0

    def mantenimiento():
        nonlocal siguiente_purga
        if os.environ.get('LA_HORDA_DIAGNOSTICOS') and monotonic() >= siguiente_purga:
            siguiente_purga = monotonic() + 60
            try:
                from . import diagnostico_real
                diagnostico_real.purgar()
            except Exception:
                # El mantenimiento es pasivo: reintentar sin interrumpir turnos.
                pass

    while not parar():
        mantenimiento()
        titular()
        instante = ahora()
        pendientes = base.filter(state='pending', requested_at__lte=instante,
                                 requested_at__gt=instante-timedelta(minutes=5))
        r = pendientes.first()
        if r is not None:
            propia = base.filter(requested_at=r.requested_at, models=r.models, individual=r.individual)
            if propia.filter(state='pending').update(state='checking') == 1:
                break
        sleep(0.5)
    else:
        return

    estado = 'checking'

    etapa = 'connection_plan'
    publicado = False

    def vigente():
        nonlocal etapa
        anterior = etapa
        etapa = 'connection_control'
        if control and (control.parar() or parar()):
            raise PermissionError
        etapa = 'connection_denied'
        raiz = titular()
        # La ventana de solicitud limita el alta, no los turnos ya aprobados.
        instante = ahora()
        caducada = (instante.timestamp() >= fin if estado == 'ready'
                    else instante >= r.requested_at + timedelta(minutes=5))
        if (not user.is_active or not user.is_superuser or not propia.filter(state=estado).exists()):
            raise PermissionError
        etapa = 'connection_expired'
        if instante < r.requested_at or caducada:
            raise PermissionError
        etapa = 'connection_models'
        if servicios.modelos() != r.models:
            raise PermissionError
        etapa = anterior
        return raiz

    def supervisor_perdido():
        return (estado == 'ready' and getattr(r, 'session_budget', False) and control is not None
                and os.getppid() != control.padre and os.fstat(control.fd).st_size == 2)

    try:
        if (control and os.environ.get('LA_HORDA_NAN_SESSION_ONLY') == '1'
                and getattr(r, 'session_budget', False) is not True):
            raise _PlanInvalido
        if getattr(r, 'session_budget', False) is True:
            servicios = conexion._servicios(args.proyecto, user, solicitud=r)
            titular = servicios.titular
        raiz = vigente()
        # Conectar nunca debe reanudar un lanzamiento previo del proyecto.
        etapa = 'connection_permit'
        if servicios.permiso(raiz) is not None:
            raise PermissionError
        servicios.titular = vigente
        from . import prueba_tokens as prueba
        etapa = 'connection_plan'
        tokens = getattr(args, 'prueba_tokens', False)
        if tokens is not getattr(r, 'token_test', False):
            raise PermissionError
        if tokens:
            etapa = 'connection_models'
            modelos_ok = (prueba.modelos_validos(r.models) if getattr(r, 'session_budget', False)
                          else r.models == prueba.MODELOS)
            if not prueba.habilitado(args.proyecto) or not modelos_ok:
                raise PermissionError
            from herramientas.produccion_nan import preparar_prueba
            propia = propia.filter(token_test=True)
            vigente()
            _comprobar_catalogo(args.proyecto, r.models, exigir_plan=True)
            vigente()
            etapa = 'connection_account'
            ficha, cuenta = preparar_prueba(user, args.proyecto, r, propia)
        else:
            etapa = 'connection_account'
            datos = leer(args.tarifas)
            panel = datos.pop('panel')
            if (type(r.models) is not dict or set(r.models) != {'Atlas', 'Nara'}
                    or set(r.models.values()) != PRECIOS.keys() or datos['versions'] != dict.fromkeys(PRECIOS, VERSION)
                    or ('included_micros' in datos and (type(datos['included_micros']) is not int
                        or not 0 < datos['included_micros'] <= 140_000_000))
                    or type(panel) is not dict or panel.keys() != PRECIOS.keys()
                    or any(type(v) is not list or len(v) != 3 for v in panel.values())):
                raise ValueError
            etapa = 'connection_models'
            _comprobar_catalogo(args.proyecto, r.models)
            vigente()
            etapa = 'connection_account'
            ficha, cuenta = _preparar_portal(user, dict(datos, individual=r.individual),
                                            {m: tuple(v) for m, v in panel.items()}, r.models)
        etapa = 'connection_profiles'
        vistos = conexion._perfiles_locales(conexion._directorio(args.directorio))
        retirada = None
        if tokens and not vistos:
            from .transicion_ensayo import candidata
            from servidor.administracion.proyectos import require_administrator
            semilla = candidata(require_administrator(user), int(ahora().timestamp()))
            if semilla is not None:
                retirada = (semilla, r.requested_at)
        nuevas = not ((not retirada and conexion._huellas_previas(user))
                      or vistos.keys() >= conexion.perfiles().keys()
                      or conexion._pareja_anterior(conexion._anotaciones_actuales(), user))
        confirmacion = dict(vistos=vistos, nuevas=nuevas)
        if retirada and nuevas:
            confirmacion['retirada'] = retirada
        vigente()
        with conexion._conectado(args.directorio, user=user, servicios=servicios, transporte=cuenta,
                                 fondo=ficha, confirmacion=confirmacion) as trabajador:
            vigente()
            etapa = 'connection_account'
            inicio_periodo, fin = cuenta.periodo
            if not inicio_periodo <= ahora().timestamp() < fin:
                raise PermissionError
            etapa = 'connection_permit'
            if servicios.permiso(raiz) is not None:
                raise PermissionError
            # La prueba ya registró el periodo durante la consulta. No sustituirlo.
            periodo = dict(observed_period_start=inicio_periodo, observed_period_end=fin)
            alta = propia.filter(state=estado)
            if tokens:
                alta = alta.filter(**periodo)
            publicado = True
            etapa = 'connection_control'
            if control:
                control.conectado(r.requested_at)
            if alta.update(state='ready', **({} if tokens else periodo)) != 1:
                raise PermissionError
            estado = 'ready'
            while not parar():
                mantenimiento()
                vigente()
                resultado = trabajador.paso()
                if not parar():
                    sleep(0.5 if resultado['state'] in conexion.AVANCES else 4)
    except Exception as exc:
        denegada = isinstance(exc, PermissionError)
        conocida = isinstance(exc, (PermissionError, ValueError, FileNotFoundError, conexion.Impedimento))
        codigo = 'connection_denied' if denegada else 'connection_failed'
        if control and estado == 'checking' and conocida:
            codigo = 'connection_plan' if isinstance(exc, _PlanInvalido) else etapa
        if not supervisor_perdido():
            actualizado = propia.filter(state=estado).update(
                state='stopped' if denegada and estado == 'ready' else 'error', error_code=codigo)
            if (actualizado and control and not publicado and not parar() and not control.parar()
                    and codigo in {'connection_plan', 'connection_models', 'connection_account',
                                   'connection_profiles', 'connection_permit'}
                    and r.requested_at <= ahora() < r.requested_at + timedelta(minutes=5)):
                return r.requested_at
        raise
    else:
        if not supervisor_perdido():
            propia.filter(state=estado).update(state='stopped')


def main(argv=None, *, control=None, reanudar=None):
    p = conexion._Argumentos(allow_abbrev=False, description=__doc__)
    for nombre in ('proyecto', 'titular', 'directorio'):
        p.add_argument('--'+nombre, required=True, type=Path if nombre in ('directorio', 'tarifas') else str)
    modo = p.add_mutually_exclusive_group(required=True)
    modo.add_argument('--tarifas', type=Path)
    modo.add_argument('--prueba-tokens', action='store_true',
                      help='Usar estimaciones internas solo para la prueba solicitada en el portal')
    args = p.parse_args(argv)
    try:
        from django.utils.timezone import now
        os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'servidor.ensayo')
        inicio = now()
        import django
        django.setup()
        from django.contrib.auth import get_user_model
        from servidor.administracion.solicitud_nan import WebLaunchRequest
        from .piloto_fundadores import _stopping
        user = get_user_model().objects.get(username=args.titular, is_active=True, is_superuser=True)
        with _stopping() as parar:
            if reanudar:
                from servidor.administracion.models import Project
                from .recuperacion_sesion import recuperar
                if not control or not args.prueba_tokens:
                    return 1
                project = Project.objects.get(pk=args.proyecto)
                return 0 if recuperar(user, project, lambda: parar() or control.parar(),
                                      reservado=(args.directorio, control.fd), esperado=reanudar) else 1
            if control is None:
                consumir(args, user, WebLaunchRequest.objects, inicio, parar, now)
            else:
                if control.parar():
                    return 0
                control.esperando()
                consumir(args, user, WebLaunchRequest.objects, inicio,
                         lambda: parar() or control.parar(), now, control)
        return 0
    except Exception:
        return 1


def portal():
    import select
    import signal
    import sys
    from threading import Thread
    fd, padre = map(int, sys.argv[1:3])
    os.set_inheritable(fd, False)
    # Vigilar el proceso, no el hilo que atendió el POST. Un pidfd sigue
    # identificando al mismo padre aunque Linux reutilice su PID.
    proceso = os.pidfd_open(padre)
    if os.getppid() != padre:
        os.close(proceso)
        return 1

    def vigilar():
        select.select([proceso], [], [])
        signal.raise_signal(signal.SIGTERM)

    Thread(target=vigilar, daemon=True).start()
    argv = sys.argv[3:]
    reanudar = None
    if argv[-3:-2] == ['--reanudar']:
        reanudar = tuple(argv[-2:])
        argv = argv[:-3]
    return main(argv, control=ControlPortal(fd, padre), reanudar=reanudar)


if __name__ == '__main__':
    raise SystemExit(main())
