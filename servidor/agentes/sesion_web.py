"""Sesión privada de La Horda. La web solicita conexión, no acceso a la clave."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import sys
from time import sleep, time

from . import conexion_real as conexion


def atender(directory, user, fondo, confirmacion, parar, *, leer, inicio, reloj=time, esperar=sleep,
            transporte=None):
    """Mantener una sola pareja conectada. Una nueva solicitud sustituye a la anterior."""
    acceso = user.get_session_auth_hash()
    ultimo = inicio
    activo = trabajador = None
    with ExitStack() as stack:
        while not parar() and reloj() < fondo['period_end']:
            user.refresh_from_db()
            if user.get_session_auth_hash() != acceso or not getattr(user, 'is_active', True):
                raise PermissionError('El acceso del titular ha cambiado')
            solicitud = leer(user)
            if solicitud and solicitud[1] > ultimo:
                pid, ultimo = solicitud
                if pid != activo:
                    servicios = conexion._servicios(pid, user)
                    servicios.titular()
                    modelos = servicios.modelos()
                    versiones = {m: fondo['versions'][m] for m in modelos.values()}
                    if transporte is not None:
                        from herramientas import capacidades_nan, produccion_nan
                        if isinstance(transporte, produccion_nan.Cuenta):
                            capacidades_nan.consultar(models=tuple(versiones))
                    stack.close()
                    trabajador = stack.enter_context(conexion._conectado(
                        directory, user=user, servicios=servicios, transporte=transporte,
                        fondo=dict(fondo, versions=versiones), confirmacion=confirmacion))
                    confirmacion = None
                    activo = pid
            if parar():
                break
            estado = trabajador.paso()['state'] if trabajador is not None else 'waiting'
            if not parar():
                esperar(0.5 if estado in conexion.AVANCES else 4)


def main(argv=None, *, referencias=None):
    parser = argparse.ArgumentParser(description='Atender solicitudes web del titular durante un periodo. '
                                     'No concede permisos de gasto. Ctrl+C desconecta la pareja.')
    parser.add_argument('--directorio', type=Path, required=True, help='Directorio privado de identidades')
    parser.add_argument('--nan', action='store_true', help='Exigir HTTPS NaN. Bloqueado sin garantía de saldo incluido.')
    args = parser.parse_args(argv)
    if args.nan:
        from herramientas import produccion_nan
        try:
            produccion_nan._garantia()
        except PermissionError as error:
            print(str(error), file=sys.stderr)
            return 1
    if not sys.stdin.isatty():
        parser.error('Se necesita la terminal interactiva del titular')
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'servidor.ensayo')
    import django
    django.setup()
    from django.core.exceptions import PermissionDenied
    from django.utils.timezone import now
    from servidor.administracion.solicitud_conexion import solicitud_vigente
    from .piloto_fundadores import _signin, _stopping

    try:
        user = _signin()
        print('Una pareja para tus proyectos. Solicitar otra conexión desconecta la anterior, '
              'sin revocar permisos. El transporte real sigue sujeto a verificación.')
        if input('Para atender solicitudes nuevas del portal escribe ATENDER > ').strip() != 'ATENDER':
            return 0
        fondo = conexion._pedir_fondo()
        transporte = None
        if args.nan:
            from .precios_nan import PRECIOS, VERSION
            if set(fondo['versions'].values()) != {VERSION}:
                raise PermissionError
            panel = {model: tuple(input(f'{model} · créditos por millón ({tipo}) > ').strip()
                                  for tipo in ('entrada nueva', 'caché', 'salida')) for model in PRECIOS}
            if referencias is not None:
                # La fuente independiente llega exclusivamente del llamador privado.
                for model in referencias:
                    fondo['versions'][model] = input(f'{model} · versión del panel > ').strip()
                    panel[model] = tuple(input(f'{model} · créditos por millón ({tipo}) > ').strip()
                                         for tipo in ('entrada nueva', 'caché', 'salida'))
                panel = dict(tarifas={m:(fondo['versions'][m], r) for m,r in panel.items()},
                             periodo=(fondo['period_start'], fondo['period_end']), limite=fondo['included_micros'])
                print('Periodo a contrastar:', panel['periodo'])
            print('Tope del periodo en microcréditos:', fondo['included_micros'])
            if input('Para consultar saldo y catálogo durante esta sesión escribe CONSULTAR > ') != 'CONSULTAR':
                return 0
            transporte = produccion_nan.preparar(user, fondo, panel, referencias=referencias)
        confirmacion = conexion._confirmar_identidades(args.directorio, user)
        inicio = now()
        print('Solicita la conexión desde Fundadores. Ctrl+C para salir.', flush=True)
        with _stopping() as parar:
            atender(args.directorio, user, fondo, confirmacion, parar, leer=solicitud_vigente, inicio=inicio,
                    transporte=transporte)
    except (KeyboardInterrupt, EOFError):
        return 0
    except (PermissionError, PermissionDenied, ValueError, conexion.Impedimento):
        print('Conexión detenida. Revisa el acceso, las identidades, el periodo y las tarifas.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
