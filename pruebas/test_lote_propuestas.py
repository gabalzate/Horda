"""Frontera de envío: solo sockets ficticios, sin tocar el entorno de red."""
from contextlib import ExitStack
from threading import Event, Thread
from unittest import TestCase
from unittest.mock import Mock

from herramientas import https_nan


class Frontera(TestCase):
    def test_ronda_no_acepta_otra_reserva_incierta(self):
        import subprocess
        import sys
        subprocess.run([sys.executable, '-B', '-W', 'error', '-c',
                        'from pruebas.test_lote_propuestas import ronda; ronda()'], check=True)

    def test_segunda_solo_tras_envio_y_conserva_respuesta_primera(self):
        from servidor.agentes.lote_propuestas import solapar
        terminado = Event()
        def primero(enviado):
            enviado.set()
            self.assertTrue(terminado.wait(2))
            return 123
        def segundo():
            terminado.set()
            raise PermissionError
        self.assertEqual(solapar(primero, segundo), 123)

    def test_sin_envio_no_hay_segunda(self):
        from servidor.agentes.lote_propuestas import solapar
        segundo = Mock()
        with self.assertRaises(PermissionError):
            solapar(lambda aviso: (_ for _ in ()).throw(PermissionError()), segundo)
        segundo.assert_not_called()

    def test_contexto_diagnostico_no_se_comparte_entre_autores(self):
        from contextvars import ContextVar
        from servidor.agentes.lote_propuestas import solapar
        diagnostico = ContextVar('diagnostico', default='sin petición')
        diagnostico.set('primera')
        terminado = Event()
        def primero(enviado):
            enviado.set()
            self.assertTrue(terminado.wait(2))
            return diagnostico.get()
        def segundo():
            diagnostico.set('segunda')
            terminado.set()
        self.assertEqual(solapar(primero, segundo), 'primera')
        self.assertEqual(diagnostico.get(), 'segunda')

    def test_respuestas_solapadas_con_cerrojos_independientes(self):
        enviados = [Event(), Event()]
        resultados = []

        def trabajo(i):
            with ExitStack() as locks:
                locks.callback(enviados[i].set)
                with https_nan._al_enviar(locks.close):
                    conexion = Mock()
                    conexion.request.side_effect = lambda *a, **kw: self.assertFalse(enviados[i].is_set())
                    https_nan._enviar_cuerpo(conexion, b'ficticio', {})
                    self.assertTrue(enviados[i].is_set())
                    resultados.append(enviados[1-i].wait(2))

        hilos = [Thread(target=trabajo, args=(i,)) for i in range(2)]
        for hilo in hilos:
            hilo.start()
        for hilo in hilos:
            hilo.join(3)
        self.assertEqual(resultados, [True, True])

    def test_revocacion_antes_del_envio_descarta_el_aviso(self):
        enviados = []
        with self.assertRaises(PermissionError):
            with https_nan._al_enviar(lambda: enviados.append(True)):
                raise PermissionError
        https_nan._enviar_cuerpo(Mock(), b'ficticio', {})
        self.assertEqual(enviados, [])


def ronda():
    from types import SimpleNamespace
    from unittest.mock import patch
    from django.conf import settings
    settings.configure(INSTALLED_APPS=['django.contrib.contenttypes', 'django.contrib.auth', 'servidor.telemetria',
                                       'servidor.administracion', 'servidor.investigacion', 'servidor.agentes'],
                       DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}})
    import django
    django.setup()
    from servidor.agentes import investigacion_real as motor, models, presupuesto_sesion
    from servidor.agentes.lote_propuestas import _Pareja
    scope = dict(session_budget=True, identities={'Atlas': 'a', 'Nara': 'n'}, project_id='p', execution_id='x',
                 task_id='t', task_version='t1', event_id='e', target_version='v', question_id='q',
                 permission_sequence=1, limits=dict(estimated_tokens=10, margin=2))
    perfiles = (('a', 'm'), ('n', 'm'))
    turno = motor._turno(scope, perfiles[0], 'proponer', 5)
    lote = _Pareja(motor._Paso(scope, perfiles, turno, {}), 'reserva', {}, activo=True)
    grafo = SimpleNamespace(project_id='p', cut=7)
    rows = Mock()
    rows.filter.return_value.exists.return_value = False
    with ExitStack() as stack:
        def stub(module, name, **kw):
            return stack.enter_context(patch.object(module, name, **kw))
        stub(motor.ejecucion, '_round', return_value=(None, rows, None))
        stub(motor, '_originales', return_value=[])
        stub(motor.planificacion, '_public_version', return_value={})
        stub(motor.motor, 'contexto_real', return_value={})
        stub(presupuesto_sesion, 'habilitados', return_value=('Atlas', 'Nara'))
        intentos = stub(models.FounderAttempt, 'objects').filter.return_value
        intentos.order_by.return_value.first.return_value = None
        intentos.filter.return_value.exists.return_value = True
        restantes = intentos.exclude.return_value
        restantes.exists.return_value = True
        def elegir():
            return motor._ronda(grafo, {'event_id': 'e'}, scope, perfiles, hermano=lote)
        assert elegir()['state'] == 'waiting'
        restantes.exists.return_value = False
        assert elegir().turn == motor._turno(scope, perfiles[1], 'proponer', 7)
        filtro = intentos.exclude.call_args.kwargs
        assert filtro['run_id'] == turno['run_id'] and filtro['reservation_id'] == 'reserva'
        lote.activo = False
        with TestCase().assertRaises(PermissionError):
            elegir()

        # El segundo transporte falló: se conserva su reserva, pero no se
        # descarta el original recibido del primero durante la misma llamada.
        segundo = motor._turno(scope, perfiles[1], 'proponer', 7)
        uid = segundo['run_id']
        plaza = {'reservation_id': 'plaza-n'}
        lote.segundo = (motor._Paso(scope, perfiles, segundo, {}), 'rid-n', plaza)
        libro = Mock()
        libro.phase_run.return_value = dict(turno=segundo, reservation_id='rid-n', at=1)
        libro.settlement.return_value = None
        libro._phase_entries = {('start', uid): 8}
        lote.movimientos = [(1, 8, 'n', 'e', 'usage.founder', dict(entry=8, at=1)),
                            (2, 9, 'n', 'e', 'market.reserve', plaza)]
        stub(motor.ejecucion, 'coincide_plaza_real', return_value=True)
        stub(presupuesto_sesion, 'exigir')
        lote.acreditar(libro)
        restantes.filter.return_value.exists.return_value = True
        pendientes = restantes.exclude.return_value
        pendientes.exists.return_value = False
        def volver():
            return motor._ronda(grafo, {'event_id': 'e'}, scope, perfiles, reservado=turno, retorno=lote)
        assert volver().turn['agent_id'] == 'a'
        filtro = restantes.exclude.call_args.kwargs
        assert filtro['run_id'] == uid and filtro['state'] == 'incierto' and filtro['reservation_id'] == 'rid-n'
        pendientes.exists.return_value = True
        assert volver()['state'] == 'waiting'
        restantes.filter.return_value.exists.return_value = False
        with TestCase().assertRaises(PermissionError):
            volver()
        lote.movimientos.clear()

    # Ni siquiera otro movimiento de igual longitud y autor sustituye al capturado.
    lote.movimientos.append((12, 8, 'n', 'e', 'market.reserve', {'reservation_id': 'propia'}))
    alterado = [(12, 8, 'n', 'e', 'market.reserve', {'reservation_id': 'ajena'})]
    with (patch.object(motor, '_titular'), patch.object(motor, 'snapshot', return_value=SimpleNamespace(cut=8)),
          patch.object(lote, 'leer', return_value=alterado), patch.object(motor, 'timeline') as prefijo):
        with TestCase().assertRaisesRegex(PermissionError, 'fuera del lote'):
            motor._releer(SimpleNamespace(pk='p'), None, None, lote.primero, lote.rid, lote.plaza, retorno=lote)
        prefijo.assert_not_called()

    # Una revocación en el hilo de envío no entrega el cuerpo ni da paso al hermano.
    from contextlib import nullcontext
    from herramientas import produccion_nan
    from servidor.agentes import fundadores
    aviso = Event()
    with (patch.object(produccion_nan.nan, 'validar_peticion', return_value={}),
          patch.object(produccion_nan, 'crear_canal'),
          patch.object(fundadores, '_locked_project', return_value=nullcontext((None, None))),
          patch.object(motor, '_releer', side_effect=PermissionError) as releer,
          patch.object(produccion_nan.nan, '_enviar_privado') as transmitir):
        cuenta = produccion_nan.Cuenta(1, (1, 2), 100, 1)
        with TestCase().assertRaises(produccion_nan.nan.ResultadoIncierto):
            produccion_nan.enviar(cuenta, {}, user=None, auth=None, step=lote.primero, rid='reserva',
                                  lease={}, vinculo=cuenta, observado=None, enviado=aviso)
        releer.assert_called_once()
        transmitir.assert_not_called()
        assert not aviso.is_set()
