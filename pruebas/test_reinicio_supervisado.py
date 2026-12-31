import os
import select
import subprocess
import sys
import tempfile
from contextlib import ExitStack, nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock
import unittest
from pathlib import Path
from unittest.mock import patch

from herramientas import entorno


class Reinicio(unittest.TestCase):
    def test_sin_padre_no_abre_django(self):
        with patch('ctypes.CDLL') as libc, patch('django.setup') as setup:
            libc.return_value.prctl.return_value = 0
            entorno._reanudar(-1)
            setup.assert_not_called()

    def test_arrancar_limpia_senal_no_voluntaria(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(entorno.subprocess, 'Popen') as abrir:
            home = Path(tmp)
            (home / 'detener').touch()
            # SIGTERM también crea detener: no equivale a una orden del titular.
            def anunciar(*args, **kwargs):
                (home / 'puerto').write_text('1234')
                return unittest.mock.Mock(**{'poll.return_value': None})
            abrir.side_effect = anunciar
            entorno._arrancar(home, 5)
            self.assertFalse((home / 'ultima-parada').exists())
            self.assertFalse((home / 'detener').exists())

    def test_muerte_del_padre_durante_el_trabajo(self):
        # El nieto registra la señal de muerte real y se bloquea antes de abrir la BD.
        hijo = "from herramientas.entorno import _reanudar; import django,signal,sys; django.setup=lambda:(print('listo',flush=True),signal.pause()); _reanudar(int(sys.argv[1]))"
        padre = "import subprocess,sys,os; subprocess.Popen([sys.executable,'-B','-c',sys.argv[1],str(os.getpid())]); sys.stdin.read(1)"
        with subprocess.Popen([sys.executable, '-B', '-c', padre, hijo], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE) as proc:
            try:
                self.assertTrue(select.select([proc.stdout], [], [], 5)[0])
                self.assertEqual(proc.stdout.readline(), b'listo\n')
            finally:
                proc.stdin.close()
            proc.wait(timeout=5)
            self.assertTrue(select.select([proc.stdout], [], [], 5)[0])
            self.assertEqual(proc.stdout.read(1), b'')

    def test_reconexion_tras_apagado(self):
        from servidor.agentes import recuperacion_sesion as rec
        import servidor.agentes as agentes
        for fallo in (None, PermissionError, TimeoutError):
            with self.subTest(fallo=fallo), tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
                home = Path(tmp)
                archivo = stack.enter_context((home / 'lock').open('w+b'))
                fd = archivo.fileno()
                os.ftruncate(fd, 2)
                fecha = datetime.now(timezone.utc)
                ns = round(fecha.timestamp()*1_000_000)*1000
                os.utime(fd, ns=(ns, ns))
                r = SimpleNamespace(owner=Mock(pk=1), project=Mock(pk='p'), requested_at=fecha,
                                    models={'Atlas':'m','Nara':'m'}, individual={'Atlas':1,'Nara':1},
                                    observed_period_start=1, observed_period_end=ns, pk=1)
                filas = Mock()
                filas.filter.return_value = filas
                r.state = 'ready'
                filas.update.side_effect = lambda state, **kw: setattr(r, 'state', state)
                filas.select_related.return_value.filter.side_effect = lambda **kw: [r] if kw['state'] == r.state else []
                conexion, presupuesto, prueba = Mock(), Mock(), Mock()
                servicios = lambda *a, **kw: Mock(modelos=lambda:r.models, permiso=lambda raiz:dict(
                    session_budget=True, cost_consent='tokens-v2', requested_at=fecha.isoformat(),
                    models=r.models, period_start=1, period_end=ns, identities={'Atlas':'a','Nara':'n'},
                    individual={'a':1,'n':1}, execution_id='x'))
                conexion._servicios.side_effect = servicios
                conexion._perfiles_locales.return_value = r.models
                conexion.AVANCES = ()
                trabajador = Mock()
                padre = [10]
                def paso():
                    padre[0] = 11
                    if fallo:
                        raise fallo()
                    return {'state':'espera'}
                trabajador.paso.side_effect = paso
                conexion._conectado.side_effect = lambda *a, **kw:nullcontext(trabajador)
                mods = {'servidor.administracion.models': SimpleNamespace(WebLaunchRequest=Mock(objects=filas)),
                        'servidor.administracion.arranque_ejecutor': SimpleNamespace(_directorio=lambda *a:nullcontext((home,fd)), _reservar=lambda fd:True),
                        'herramientas.produccion_nan': Mock()}
                stack.enter_context(patch.dict(sys.modules, mods))
                stack.enter_context(patch.multiple(agentes, create=True, conexion_real=conexion, presupuesto_sesion=presupuesto, prueba_tokens=prueba))
                for destino, valor in [('django.setup', Mock()), ('ctypes.CDLL', Mock()),
                                       ('os.getppid', lambda:padre[0]), ('herramientas.entorno.Cluster',lambda:SimpleNamespace(home=home))]:
                    stack.enter_context(patch(destino, valor))
                sys.modules['ctypes'].CDLL.return_value.prctl.return_value = 0
                stack.enter_context(patch.dict(os.environ, {entorno._NAN[0]:'p'}))
                stack.enter_context(patch.object(rec, 'sleep'))
                entorno._reanudar(10)
                if fallo is TimeoutError:
                    # Envío de resultado incierto: ni el reinicio vuelve a despacharlo.
                    filas.update.assert_called_once_with(state='error', error_code='recovery_failed')
                    entorno._reanudar(11)
                    trabajador.paso.assert_called_once()
                    continue
                filas.update.assert_not_called()
                # Al reiniciar, una sesión sin agentes habilitados no repite el paso.
                def pausa(*args):
                    os.pwrite(fd, b'S', 2)
                    return ()
                presupuesto.habilitados.side_effect = pausa
                entorno._reanudar(11)
                trabajador.paso.assert_called_once()
                filas.update.assert_called_once_with(state='stopped')

    def test_lanzamiento_privado(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=True), patch.object(entorno.subprocess, 'Popen') as abrir:
            home = Path(tmp)
            for clave, valor in [('PROJECT', 'ficticio'), ('TOKEN_TEST', '1'), ('DIRECTORIO', tmp)]:
                self.assertIsNone(entorno._recuperador(home))
                os.environ['LA_HORDA_NAN_' + clave] = valor
            abrir.assert_not_called()
            os.environ['AJENA'] = 'no-heredar'
            self.assertIs(entorno._recuperador(home), abrir.return_value)
            self.assertNotIn('AJENA', abrir.call_args.kwargs['env'])
            (home / 'detener').touch()
            self.assertIsNone(entorno._recuperador(home))
            abrir.assert_called_once()
