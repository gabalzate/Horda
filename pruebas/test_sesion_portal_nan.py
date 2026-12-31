import json
import os
from pathlib import Path
import tempfile
import unittest
from time import time


class Solicitud(unittest.TestCase):
    # Repositorio de una sola fila, con las comparaciones de la reclamación SQL.
    class Filas:
        def __init__(self, fila, filtros=None):
            self.fila = fila
            self.filtros = filtros or []

        def filter(self, **kw):
            return type(self)(self.fila, self.filtros + list(kw.items()))

        def first(self):
            import operator
            for clave, valor in self.filtros:
                campo, _, op = clave.partition('__')
                if not {'': operator.eq, 'gt': operator.gt, 'lte': operator.le}[op](getattr(self.fila, campo), valor):
                    return None
            return self.fila

        def exists(self):
            return self.first() is not None

        def update(self, *, state, **fields):
            if not self.exists():
                return 0
            self.fila.state = state
            vars(self.fila).update(fields)
            return 1

    def test_rechaza_anterior_y_no_repite_modelo_ajeno(self):
        from datetime import datetime, timedelta, UTC
        from types import SimpleNamespace as N
        from unittest.mock import patch
        from servidor.agentes import sesion_portal_nan as s
        t = datetime.now(UTC)
        u = N(is_active=True, is_superuser=True)
        r = N(owner=u, project_id='p', state='pending', requested_at=t, models={}, individual={})
        servicio = N(titular=lambda: 1, modelos=lambda: {'Atlas': 'distinto'})
        def ejecutar():
            parar = iter([False, True])
            s.consumir(N(proyecto='p'), u, self.Filas(r), t, lambda: next(parar), lambda: t+timedelta(seconds=2))
        with (patch.object(s.conexion, '_servicios', return_value=servicio), patch.object(s, 'sleep'),
              patch('herramientas.saldo_nan.consultar') as uso, patch('herramientas.capacidades_nan.consultar') as catalogo):
            self.addCleanup(uso.assert_not_called)
            self.addCleanup(catalogo.assert_not_called)
            ejecutar()
            self.assertEqual(r.state, 'pending')
            r.requested_at += timedelta(seconds=1)
            with self.assertRaises(PermissionError):
                ejecutar()
            self.assertEqual(r.state, 'error')
            ejecutar()
            self.assertEqual(r.state, 'error')


    def test_conecta_hasta_reemplazo_sin_modificar_la_nueva(self):
        from contextlib import ExitStack, nullcontext
        from datetime import datetime, timedelta, UTC
        from types import SimpleNamespace as N
        from unittest.mock import Mock, patch
        from servidor.agentes import sesion_portal_nan as s
        t = datetime.now(UTC)
        u = N(is_active=True, is_superuser=True)
        modelos = dict(zip(('Atlas', 'Nara'), s.PRECIOS))
        r = N(owner=u, project_id='p', state='pending', requested_at=t, models=modelos,
              individual={'Atlas': 1, 'Nara': 2})
        servicio = N(titular=lambda: 1, modelos=lambda: modelos, permiso=lambda _: None)
        cuenta = N(periodo=(int(t.timestamp())-30, int(t.timestamp())+86400))
        def reemplazar():
            self.assertEqual(r.state, 'ready')
            r.requested_at += timedelta(seconds=1)
            r.state = 'pending'
            return {'state': 'waiting'}
        trabajador = N(paso=Mock(side_effect=reemplazar))
        with ExitStack() as ctx:
            def doble(obj, name, valor):
                return ctx.enter_context(patch.object(obj, name, return_value=valor))
            doble(s.conexion, '_servicios', servicio)
            doble(s.conexion, '_perfiles_locales', {})
            doble(s.conexion, '_directorio', 'dir')
            doble(s.conexion, '_huellas_previas', {})
            doble(s.conexion, '_pareja_anterior', {})
            doble(s.conexion, '_anotaciones_actuales', {})
            conectado = doble(s.conexion, '_conectado', nullcontext(trabajador))
            from herramientas import produccion_nan
            doble(s, '_comprobar_catalogo', None)
            doble(produccion_nan, '_preparar_portal', ({}, cuenta))
            doble(s, 'sleep', None)
            doble(s, 'leer', dict(period_start=1, period_end=2, included_micros=1, included_only=True,
                                   versions=dict.fromkeys(s.PRECIOS, s.VERSION),
                                   panel={m:['1','2','3'] for m in modelos.values()}))
            with self.assertRaises(PermissionError):
                s.consumir(N(proyecto='p', tarifas='panel', directorio='dir'), u, self.Filas(r),
                           t-timedelta(seconds=1), lambda: False,
                           lambda: t + timedelta(hours=2) if r.state == 'ready' else t)
            trabajador.paso.assert_called_once()
            self.assertIs(conectado.call_args.kwargs['transporte'], cuenta)
            self.assertEqual(conectado.call_args.kwargs['confirmacion'], dict(vistos={}, nuevas=True))
            self.assertEqual(r.state, 'pending')


class Evidencia(unittest.TestCase):
    def test_archivo_privado_reciente(self):
        from servidor.agentes.sesion_portal_nan import leer
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, 'panel')
            dato = {'included_only': True, 'period_start': 1, 'period_end': 2,
                    'included_micros': 1, 'versions': {}, 'panel': {}}
            p.write_text(json.dumps(dato))
            p.chmod(0o600)
            self.assertEqual(leer(p), dato)
            p.chmod(0o644)
            with self.assertRaises(PermissionError):
                leer(p)
            p.chmod(0o600)
            os.utime(p, (time()-3601, time()-3601))
            with self.assertRaises(PermissionError):
                leer(p)
