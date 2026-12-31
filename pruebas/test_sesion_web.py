"""El bucle privado no se conecta a proyectos sin solicitud del titular."""
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from servidor.agentes import sesion_web as sesion


class SesionWeb(unittest.TestCase):
    def test_cambia_solo_tras_cerrar_y_no_repite_la_confirmacion(self):
        eventos = []
        peticiones = iter([None, ('viejo', 9), ('a', 11), ('a', 11), ('b', 12), ('b', 12)])
        usuario = SimpleNamespace(get_session_auth_hash=lambda: 'ficticio', refresh_from_db=lambda: None)
        servicios = lambda pid, user: SimpleNamespace(
            project_id=pid, titular=lambda: 'P1', modelos=lambda: dict.fromkeys(('Atlas', 'Nara'), pid))

        @contextmanager
        def abrir(directory, *, user, servicios, fondo, confirmacion, transporte):
            pid = servicios.project_id
            self.assertEqual(fondo['versions'], {pid: 'v1'})
            eventos.append(('abrir', pid, confirmacion))
            try:
                yield SimpleNamespace(paso=lambda: eventos.append(('paso', pid)) or {'state': 'waiting'})
            finally:
                eventos.append(('cerrar', pid))

        with patch.object(sesion.conexion, '_servicios', servicios), patch.object(sesion.conexion, '_conectado', abrir):
            sesion.atender('privado', usuario, {'versions': {'a': 'v1', 'b': 'v1'}, 'period_end': 100},
                           {'nuevas': True}, lambda: len(eventos) == 6, leer=lambda user: next(peticiones),
                           inicio=10, reloj=lambda: 20, esperar=lambda _: None)
        self.assertEqual(eventos, [('abrir', 'a', {'nuevas': True}), ('paso', 'a'), ('paso', 'a'),
                                    ('cerrar', 'a'), ('abrir', 'b', None), ('paso', 'b'), ('cerrar', 'b')])

    def test_cambio_de_acceso_cierra_antes_de_leer(self):
        usuario = SimpleNamespace(get_session_auth_hash=iter(['antes', 'despues']).__next__, refresh_from_db=lambda: None)
        with self.assertRaises(PermissionError):
            sesion.atender('privado', usuario, {'period_end': 100}, None, lambda: False,
                           leer=lambda user: self.fail('Solicitud sin acceso'), inicio=10, reloj=lambda: 20)


class PortalAutomatico(unittest.TestCase):
    def test_desde_solicitud_hasta_propuestas(self):
        self.ejecutar('normal')

    def test_sesion_multiagente(self):
        self.ejecutar('multi')

    def test_turno_adaptativo_tras_cinco_originales(self):
        self.ejecutar('adaptativo')

    def test_recuperar_critica(self):
        self.ejecutar('recuperar')

    def test_rearme_fallido(self):
        self.ejecutar('rearme')

    def test_portal_hasta_chat_privado(self):
        self.ejecutar('chat')

    def test_nan_exige_terminal(self):
        import subprocess
        import sys
        cmd = [sys.executable, '-B', '-m', 'servidor.agentes.sesion_web', '--directorio', 'ficticio', '--nan']
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (2, ''))
        self.assertTrue(r.stderr.endswith('Se necesita la terminal interactiva del titular\n'))

    def test_permiso_antiguo_no_consulta_ni_reserva(self):
        self.ejecutar('antiguo')

    def test_revocacion_antes_de_reservar(self):
        self.ejecutar('antes_reserva')

    def test_revocacion_antes_de_enviar(self):
        self.ejecutar('antes_envio')

    def test_continuar_sin_original(self):
        self.ejecutar('continuar')

    def test_recuperacion_automatica(self):
        self.ejecutar('automatico')

    def test_prueba_tokens_web(self):
        self.ejecutar("tokens")

    def test_transicion_ensayo_web(self):
        self.ejecutar('transicion')

    def test_solicitud_privada_web(self):
        self.ejecutar("privada")

    def test_preflight_rechaza_sin_gasto(self):
        for motivo in ('congelado', 'caducado', 'insuficiente', 'fecha', 'capacidad'):
            with self.subTest(motivo=motivo):
                self.ejecutar('privada:' + motivo)

    def test_reserva_nan(self):
        self.ejecutar('reserva')

    def ejecutar(self, modo):
        import os
        import subprocess
        import sys
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as home:
            result = subprocess.run([sys.executable, '-B', '-m', 'pruebas.test_sesion_web', modo],
                                    cwd=Path(__file__).resolve().parents[1],
                                    env=dict(PATH=os.defpath, HOME=home, TMPDIR=tmp,
                                             LA_HORDA_SOLO_FICTICIOS='1', LA_HORDA_SIN_RED='1'),
                                    capture_output=True, text=True, timeout=180)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('Sesión comprobada', result.stdout)


def canal_local(envios, barrera=None, recuperar=False):
    import json
    from kit.adaptadores.esquema_nan import EsquemaNaN
    from kit.adaptadores.nan_fundadores import AdaptadorPrivado, DESTINO, RespuestaHttp
    from pruebas.test_recorrido_13c import respuesta

    class CanalLocal(AdaptadorPrivado):
        ficticio = local_only = True
        produccion = False

    def abrir(http):
        datos = json.loads(http.cuerpo)
        envios.append(datos)
        if barrera is not None and barrera['activa']:
            from herramientas import https_nan
            numero = len(envios)
            https_nan._notificar_envio()
            if numero == 1:
                barrera['solapado'] = barrera['segundo'].wait(10)
            elif numero == 2:
                barrera['segundo'].set()
        contexto = json.loads(datos['messages'][1]['content'])
        contenido = respuesta(contexto, datos['model'])
        truncada = recuperar and len(envios) == 6 and 'own_sequence' in contexto
        if 'general_objective' in contenido:
            contenido['branches'] = [dict(text='¿Qué salas están libres?', contribution='Comparar salas')]
        mensaje = dict(role='assistant', content=json.dumps(contenido))
        uso = dict(prompt_tokens=11, completion_tokens=60, total_tokens=71,
                   prompt_tokens_details=dict(cached_tokens=1))
        cuerpo = dict(model=datos['model'], choices=[dict(finish_reason='length' if truncada else 'stop', message=mensaje)], usage=uso)
        return RespuestaHttp(200, DESTINO, json.dumps(cuerpo).encode())

    return CanalLocal(credencial=lambda: 'ficticia', abrir=abrir, esquema=EsquemaNaN())


def recorrido():
    import os
    import sys
    from datetime import timedelta
    from time import time
    from pruebas import test_arranque_15 as flujo, test_portal_investigacion as web
    sys.addaudithook(flujo._solo_local)
    raiz = Path(os.environ['HOME'])
    web._configurar(raiz)
    from django.utils.timezone import now
    from kit.nucleo import instalar
    from servidor.administracion.solicitud_conexion import solicitud_vigente
    from servidor.agentes import catalogo
    from servidor.agentes.models import FounderAttempt

    class Portal(web.Casos, unittest.TestCase):
        pass

    c = Portal()
    c.setUpClass()
    c.setUp()
    rearme = sys.argv[1] == 'rearme'
    recuperar = rearme or sys.argv[1] == 'recuperar'
    adaptativo = recuperar or sys.argv[1] == 'adaptativo'
    if adaptativo:
        # El proveedor ficticio divide esta pregunta en Norte y Sur.
        from pruebas.test_recorrido_13c import QUESTION
        from servidor.administracion.models import Project
        campos = c.form(c.html(c.client.get(c.url('new_project'))), 'new_project')
        campos['question'] = QUESTION
        c.assertEqual(c.client.post(c.url('new_project'), campos).status_code, 302)
        proyecto = Project.objects.select_related('root').get(root__text=QUESTION)
    else:
        proyecto = c.create()
    instante = int(time())
    transicion = sys.argv[1] == 'transicion'
    multi = adaptativo or sys.argv[1] == 'multi'
    automatico = multi or sys.argv[1] == 'automatico'
    if automatico:
        os.environ.setdefault('LA_HORDA_DIAGNOSTICOS', str(raiz / 'diagnosticos'))
    continuar = automatico or sys.argv[1] == 'continuar'
    historial = []
    tokens = transicion or continuar or sys.argv[1] == 'tokens'
    if not tokens:
        catalogo.PROVIDER_RATES = flujo._referencias(instante)
    ficha = flujo._fondo(instante)
    if transicion:
        from servidor.agentes import fundadores
        from servidor.agentes.models import FounderEvent
        semilla = instante - 2 * fundadores.DAY
        fundadores.connect(user=c.owner, identities={p: 'ensayo-' + p for p in fundadores.PROFILES},
                           daily_tokens=18000, individual={}, period_start=semilla, period_end=semilla + fundadores.DAY,
                           included_micros=0, included_only=True, now=semilla, reason='Fondo ficticio de la jornada',
                           rates={m: dict(version='ensayo', input=0, cache=0, output=0)
                                  for m in fundadores.PROFILES.values()})
        historico = FounderEvent.objects.values().get(kind='connect')
        ficha['period_start'] = semilla - fundadores.DAY
    del ficha['daily_tokens']
    directorio = instalar.private(raiz / 'perfiles')
    antiguo = sys.argv[1] == 'antiguo'
    revocar = sys.argv[1] in ('antes_reserva', 'antes_envio')
    privada = tokens or sys.argv[1].split(':')[0] == 'privada'
    rechazo = sys.argv[1].partition(':')[2] if privada else ''
    reserva = privada or antiguo or revocar or sys.argv[1] == 'reserva'
    extra = sys.argv[1].removeprefix('catalogo:') if sys.argv[1].startswith('catalogo:') else None
    modelos = dict(web.MODELS)
    if tokens:
        modelos.update(Atlas='deepseek-v4-flash', Nara='qwen4-35b-a3b')
    if extra:
        modelos['Nara'] = extra
        ficha['versions'][extra] = 'ficticia'
        referencias = dict(catalogo.PROVIDER_RATES)
        referencias[extra, 'ficticia'] = next(iter(referencias.values()))
        with_patch = patch.object(catalogo, 'PROVIDER_RATES', referencias)
        with_patch.start()
        c.addCleanup(with_patch.stop)
    chat = reserva or extra or sys.argv[1] == 'chat'
    if chat:
        plan = c.form(c.manage(proyecto), 'founder_preferences', proyecto)
        for name in ('Atlas', 'Nara', 'Vega', 'Lira', 'Iris'):
            if (reserva or extra) and name not in ('Atlas', 'Nara'):
                for prefix in ('model_', 'effort_', 'tokens_'):
                    plan[prefix + name] = ''
                continue
            plan['model_' + name] = modelos.get(name, 'qwen4-max')
            plan['effort_' + name] = 'high' if name == 'Atlas' else 'none'
            plan['tokens_' + name] = '1000'
        c.assertEqual(c.client.post(c.url('founder_preferences', proyecto), plan).status_code, 302)
    inicio = now() - timedelta(seconds=1)
    if privada:
        from django.test import override_settings
        from servidor.administracion.models import WebLaunchRequest
        ajustes = {'LA_HORDA_NAN_PROJECT': proyecto.pk}
        if tokens:
            ajustes['LA_HORDA_NAN_TOKEN_TEST'] = True
        ajuste = override_settings(**ajustes)
        ajuste.enable()
        c.addCleanup(ajuste.disable)
        if tokens:
            limites = c.form(c.manage(proyecto), 'founder_model_limits', proyecto)
            limites[modelos['Nara']] = '500.000'
            c.assertEqual(c.client.post(c.url('founder_model_limits', proyecto), limites).status_code, 302)
        def solicitud(por_sesion=False):
            return next(fields for action, fields in web.Formularios(c.manage(proyecto)).forms
                        if action == c.url('request_nan', proyecto)
                        and ('session_budget' in fields) == por_sesion)

        campos = solicitud()
        if tokens:
            campos['token_test'] = '1'
        campos.update(Atlas='500000', Nara='500000', consent='CONSULTAR', create='1')
        c.assertEqual(c.client.post(c.url('request_nan', proyecto), campos).status_code, 302)
        c.assertIn('Solicitud en curso', c.manage(proyecto))
    else:
        campos = c.form(c.manage(proyecto), 'request_connection', proyecto)
        c.assertEqual(c.client.post(c.url('request_connection', proyecto), campos).status_code, 302)
    from servidor.administracion import activacion_real

    def grant():
        return activacion_real.permiso(proyecto.pk, proyecto.root_id, user=c.owner)

    asignaciones = {n: 1_000_000_000 for n in ('Nara', 'Vega', 'Lira', 'Iris')}
    asignaciones['Atlas'] = 100_000_000
    envios = []
    pasos = []
    previo = None

    def portal(_):
        pasos.append(len(envios))
        if len(pasos) == 1:
            c.assertFalse(envios)
            if privada:
                cuenta_api.assert_called_once_with()
            campos = c.form(c.manage(proyecto), 'connect_real', proyecto)
            c.assertIsNotNone(campos, 'El portal no ofrece conectar las identidades de la solicitud')
            c.assertNotIn('real_daily_tokens', campos)
            nueva = multi and len(historial) == 2
            limites = asignaciones if nueva else ficha['individual']
            if nueva:
                pagina = c.manage(proyecto)
                c.assertTrue('Guardar asignaciones en el proyecto' in pagina)
                c.assertFalse('Conectar a Atlas y Nara' in pagina)
                c.assertTrue('href="#real-conectar"' in pagina)
                c.assertFalse('href="?preparar=1#modo-real"' in pagina)
                c.assertEqual({k: v for k, v in campos.items() if k.startswith('real_limit_')},
                              {'real_limit_' + n: str(limite) for n, limite in limites.items()})
                c.assertIsNone(grant())
            else:
                for nombre, limite in limites.items():
                    campos['real_limit_' + nombre] = str(limite)
            c.assertEqual(c.client.post(c.url('connect_real', proyecto), campos).status_code, 302)
            if chat:
                formulario = c.form(c.manage(proyecto), 'prepare_real', proyecto)
                c.assertEqual(formulario['real_tokens'], '33600')
                c.assertNotIn('real_minutes', formulario)
                c.assertNotIn('real_margin', formulario)
                for invalido in ({'real_tokens': '1'}, {'real_tokens': '30.10'},
                                 {'real_minutes': '30'}, {'real_margin': '1'},
                                 {'real_tokens': ['30000', '30001']}):
                    respuesta = c.client.post(c.url('prepare_real', proyecto), dict(formulario, **invalido))
                    c.assertEqual(respuesta.status_code, 400)
                    c.assertIsNone(grant())
                datos = dict(formulario, real_tokens='32.000' if previo else '30.100')
                html = c.html(c.client.post(c.url('prepare_real', proyecto), datos))
                for texto in (f'Reserva por turno: <strong>{32000 if previo else 30100} tokens', 'Pensamiento: high', 'Pensamiento: none'):
                    c.assertIn(texto, html)
                confirmar = c.form(html, 'start_real', proyecto)
                c.assertEqual(tuple(confirmar[k] for k in ('real_minutes', 'real_tokens', 'real_margin')),
                              ('30', '28800', '3200') if previo else ('30', '27090', '3010'))
                incompleto = {k: v for k, v in confirmar.items() if k not in ('real_minutes', 'real_margin')}
                c.assertEqual(c.client.post(c.url('start_real', proyecto), incompleto).status_code, 400)
                c.assertIsNone(grant())
            else:
                confirmar = flujo._preparar(c, proyecto, real_tokens='30000', real_margin='100')
            c.assertEqual(FounderAttempt.objects.count(), len(historial))
            if antiguo:
                from servidor.administracion import fundadores as portal_real
                confirmar.pop('cost_consent', None)
                request = c.client.post(c.url('start_real', proyecto), confirmar).wsgi_request
                activacion_real.iniciar(proyecto.pk, user=c.owner, request=request,
                    **portal_real._real_scope(request, {'intention_id'}))
                c.assertNotIn('cost_consent', grant())
            else:
                if tokens:
                    c.assertIn('required type="checkbox" name="cost_consent" value="tokens-v2"', html)
                    c.assertNotIn('name="cost_consent" value="launch-v1"', html)
                    confirmar['cost_consent'] = 'tokens-v2'
                    if nueva:
                        confirmar['session_budget'] = '1'
                    c.assertIn('name="open_proposals"', html)
                    if previo:
                        c.assertIn('name="retry_proposal"', html)
                        confirmar.pop('retry_proposal', None)
                        for solicitud in (confirmar, dict(confirmar, retry_proposal=['1', '1']),
                                          dict(confirmar, retry_proposal='0')):
                            c.assertIn(c.client.post(c.url('start_real', proyecto), solicitud).status_code, (400, 409))
                            c.assertIsNone(grant())
                        confirmar['retry_proposal'] = '1'
                    else:
                        c.assertNotIn('name="retry_proposal"', html)
                    if not transicion:
                        confirmar['open_proposals'] = '1'
                    else:
                        confirmar.pop('open_proposals', None)
                    if automatico:
                        c.assertIn('name="auto_retry"', html)
                        confirmar.pop('auto_retry', None)
                        if len(historial) == 2:
                            c.assertIn(c.client.post(c.url('start_real', proyecto), confirmar).status_code, (400, 409))
                            c.assertIsNone(grant())
                            confirmar['auto_retry'] = '1'
                    anterior = dict(confirmar, cost_consent='tokens-v1')
                    c.assertIn(c.client.post(c.url('start_real', proyecto), anterior).status_code, (400, 409))
                    c.assertIsNone(grant())
                    invalido = dict(confirmar, cost_consent='launch-v1')
                    c.assertIn(c.client.post(c.url('start_real', proyecto), invalido).status_code, (400, 409))
                    c.assertIsNone(grant())
                    c.assertEqual(FounderAttempt.objects.count(), len(historial))
                    c.assertFalse(envios)
                c.assertEqual(c.client.post(c.url('start_real', proyecto), confirmar).status_code, 302)
                if tokens:
                    if automatico:
                        permiso = grant()
                        c.assertEqual(bool(permiso.get('auto_retry')), len(historial) == 2)
                        if len(historial) < 2:
                            c.client.post(c.url('start_real', proyecto), dict(confirmar, auto_retry='1'))
                            c.assertEqual(grant(), permiso, 'La repetición no debe ampliar el permiso')
                    if previo:
                        permiso = grant()
                        c.assertEqual(c.client.post(c.url('start_real', proyecto), confirmar).status_code, 302)
                        cambio = dict(confirmar)
                        del cambio['retry_proposal']
                        c.assertIn(c.client.post(c.url('start_real', proyecto), cambio).status_code, (400, 409))
                        c.assertEqual(grant(), permiso)
                    c.assertEqual(grant()['cost_consent'], 'tokens-v2')
                    if not transicion:
                        c.assertIs(grant()['open_proposals'], True)
                    estado = c.manage(proyecto)
                    c.assertIn('sin intentos', estado)
                    c.assertNotIn('Preparar lanzamiento', estado)
            if reserva:
                consulta.reset_mock()
                consulta.side_effect = capacidades
        if len(envios) == 1 and tokens and not transicion and not automatico:
            primera = c.html(c.client.get(c.url('project', proyecto), {'vista': 'arbol'}))
            c.assertIn('¿Qué salas están libres?', primera)
            c.assertNotIn('Las propuestas se publicarán juntas', primera)
        c.assertLessEqual(len(pasos), 12 if automatico else 4)

    from threading import Event
    barrera = dict(activa=False, segundo=Event(), solapado=False) if multi else None
    transporte = canal_local(envios, barrera, recuperar) if chat else flujo._transporte(envios, False)
    if reserva:
        from herramientas import produccion_nan as prod
        from herramientas.saldo_nan import Saldo
        from herramientas.capacidades_nan import Capacidad
        from decimal import Decimal
        saldo = Saldo(ficha['period_start'], ficha['period_end'], 150000000, Decimal(0), False, instante, None)
        caps = {m: Capacidad(m, 'chat', 64000, 64000, 32000, True, ('high',), True, 'total')
                for m in modelos.values()}
        from dataclasses import replace
        if rechazo == 'congelado':
            saldo = replace(saldo, frozen=True)
        elif rechazo == 'caducado':
            saldo = replace(saldo, period_end=instante)
        elif rechazo == 'insuficiente':
            saldo = replace(saldo, remaining_micros=140_099_999)
        elif rechazo == 'capacidad':
            m = modelos['Atlas']
            caps[m] = replace(caps[m], reasoning_effort_levels=())
        panel = {'deepseek-v4-flash': ('10,5', '0,21', '42'), 'qwen4-max': ('70,65', '3,55', '212')}
        c.addCleanup(patch.stopall)
        cuenta_api = patch.object(prod.saldo_nan, 'consultar', return_value=saldo).start()
        if automatico:
            cuenta_api.side_effect = lambda *a, **kw: replace(saldo, observed_at=int(time()))
        consulta = patch.object(prod.capacidades_nan, 'consultar', return_value=caps).start()
        canal = transporte

        def revocar_permiso():
            activacion_real.revocar(proyecto.pk, user=c.owner, execution_id=grant()['execution_id'])

        def crear():
            if sys.argv[1] == 'antes_envio':
                revocar_permiso()
            return canal

        def capacidades(**kwargs):
            if sys.argv[1] == 'antes_reserva':
                revocar_permiso()
            return caps

        if tokens:
            patch('kit.adaptadores.nan_fundadores.solo_ficticios', return_value=False).start()
        if privada:
            # Mantener el ensamblaje privado: sustituir solo la clave y la apertura HTTPS.
            patch('herramientas.credencial_nan.credencial', return_value='ficticia').start()
            revisiones = []

            def abrir_con_revision(*args, **kwargs):
                from servidor.investigacion.rondas import review_progress
                respuesta = canal._abrir(*args, **kwargs)
                revisiones.append(review_progress(proyecto.pk, proyecto.root_id,
                                                   now=now() + timedelta(days=100)))
                return respuesta

            patch('herramientas.https_nan.abrir', side_effect=(
                abrir_con_revision if sys.argv[1] == 'tokens' else canal._abrir)).start()
        else:
            patch.object(prod, 'crear_canal', side_effect=crear).start()
        if not privada:
            transporte = prod.preparar(c.owner, ficha, panel)
    if extra:
        with c.assertRaises(sesion.conexion.FondoSinAcreditar):
            sesion.atender(directorio, c.owner, ficha, dict(vistos={}, nuevas=True),
                           lambda: False, leer=solicitud_vigente, inicio=inicio,
                           esperar=lambda _: c.fail('Se aceptó el modelo sin límite'), transporte=transporte)
        c.assertFalse(envios)
        c.assertFalse(FounderAttempt.objects.exists())
        limites = c.form(c.manage(proyecto), 'founder_model_limits', proyecto)
        limites[extra] = '500.000'
        c.assertEqual(c.client.post(c.url('founder_model_limits', proyecto), limites).status_code, 302)
    if privada:
        import json
        from types import SimpleNamespace
        from servidor.agentes import sesion_portal_nan as worker
        if tokens:
            args = SimpleNamespace(proyecto=proyecto.pk, directorio=directorio, tarifas=None, prueba_tokens=True)
        else:
            archivo = raiz / 'tarifas.json'
            datos = dict(ficha, panel=panel, versions=dict.fromkeys(modelos.values(), worker.VERSION))
            for campo in ('individual', 'period_start', 'period_end', 'included_micros'):
                del datos[campo]
            if rechazo == 'fecha':
                datos.update(period_start=True, period_end=saldo.period_end)
            archivo.write_text(json.dumps(datos))
            archivo.chmod(0o600)
            args = SimpleNamespace(proyecto=proyecto.pk, directorio=directorio, tarifas=archivo)
        if rechazo:
            with c.assertRaises(PermissionError):
                worker.consumir(args, c.owner, WebLaunchRequest.objects, inicio, lambda: False, now)
            c.assertEqual(cuenta_api.call_count, int(rechazo != 'capacidad'))
            c.assertEqual(WebLaunchRequest.objects.get().state, 'error')
            c.assertFalse(FounderAttempt.objects.exists())
            c.assertFalse(envios)
            c.doCleanups()
            print('Sesión comprobada')
            return
        for etapa in range(2 if automatico else int(continuar)):
            # Simular un consumo medido sin depósito, no una respuesta incierta.
            from servidor.investigacion import deliberacion
            from servidor.investigacion.acciones import timeline
            with (patch.object(deliberacion, 'interpretar', side_effect=ValueError('Sin original válido')),
                  patch.object(worker, 'sleep', side_effect=portal)):
                worker.consumir(args, c.owner, WebLaunchRequest.objects, inicio, lambda: len(envios) == 1, now)
            c.assertEqual(FounderAttempt.objects.count(), etapa + 1)
            previo = FounderAttempt.objects.values().latest('pk')
            historial.append(previo)
            if automatico:
                c.assertEqual(previo['task_version'], f't{etapa + 1}')
            c.assertEqual(previo['usage']['state'], 'measured')
            c.assertIsNotNone(previo['reconciled_at'])
            c.assertFalse(timeline(proyecto.pk).filter(kind='round.initial').exists())
            revocar_permiso()
            c.assertIsNone(grant())
            pasos.clear()
            envios.clear()
            cuenta_api.reset_mock()
            inicio = now()
            nueva = multi and etapa == 1
            if nueva:
                modelos.update(Vega='gemma4', Lira=modelos['Nara'], Iris='gemma4')
                plan = c.form(c.manage(proyecto), 'founder_preferences', proyecto)
                for nombre, modelo in modelos.items():
                    plan.update({'model_' + nombre: modelo, 'tokens_' + nombre: str(asignaciones[nombre]),
                                 'effort_' + nombre: 'high' if nombre == 'Atlas' else 'none'})
                c.assertEqual(c.client.post(c.url('founder_preferences', proyecto), plan).status_code, 302)
                caps['gemma4'] = replace(caps[modelos['Nara']], id='gemma4')
            nuevos = solicitud(nueva)
            nuevos.update(Atlas='500000', Nara='500000', consent='CONSULTAR', create='1', token_test='1')
            if nueva:
                nuevos.update({n: str(t) for n, t in asignaciones.items()})
            c.assertEqual(c.client.post(c.url('request_nan', proyecto), nuevos).status_code, 302)
        if multi:
            from servidor.agentes.presupuesto_sesion import resumen
            # La sesión no hereda el máximo histórico de Atlas ni los
            # límites de modelo de la pareja previa; Gemma nunca tuvo uno.
            historico = patch.object(catalogo, 'MODEL_TOKEN_LIMITS', {'deepseek-v4-flash': 1})
            historico.start()
            c.addCleanup(historico.stop)
            barrera['activa'] = True
            verificado = []

            def comprobar_sesion():
                if len(envios) < 5:
                    return False
                if verificado:
                    return True
                c.assertTrue(barrera['solapado'])
                permiso = grant()
                c.assertIs(permiso['session_budget'], True)
                c.assertIs(permiso['retry_proposal'], True)
                fila = WebLaunchRequest.objects.get()
                c.assertEqual((fila.models, fila.observed_period_start, fila.observed_period_end),
                              (modelos, saldo.period_start, saldo.period_end))
                originales = list(timeline(proyecto.pk).filter(kind='round.initial').values_list('actor_id', flat=True))
                c.assertEqual((len(originales), len(set(originales))), (5, 5))
                c.assertCountEqual([e['model'] for e in envios], modelos.values())
                for registro in historial:
                    c.assertEqual(FounderAttempt.objects.values().get(pk=registro['id']), registro)
                actual = resumen(proyecto, user=c.owner)
                c.assertEqual({n: a['modelo'] for n, a in actual['agentes'].items()}, modelos)
                for nombre, a in actual['agentes'].items():
                    c.assertEqual((a['asignado'], a['consumido'], a['reservado']), (asignaciones[nombre], 71, 0))
                c.assertEqual(timeline(proyecto.pk).filter(kind='planning.receipt').count(), 5)
                for accion, estado, limite in [('pausar', 'pausado', asignaciones['Vega']), ('reanudar', 'activo', asignaciones['Vega']),
                                               ('retirar', 'retirado', asignaciones['Vega']), ('incorporar', 'activo', asignaciones['Vega']),
                                               ('ajustar', 'activo', 0), ('ajustar', 'activo', 600000)]:
                    form = c.form(c.manage(proyecto), 'control_sesion', proyecto)
                    campos = {k: form[k] for k in ('csrfmiddlewaretoken', 'ejecucion', 'revision')}
                    campos.update(nombre='Vega', accion=accion)
                    if accion == 'ajustar':
                        campos['tokens'] = str(limite)
                    previo = resumen(proyecto, user=c.owner)
                    url = c.url('control_sesion', proyecto)
                    c.assertEqual(c.client.post(url, campos).status_code, 302, accion)
                    c.assertEqual(c.client.post(url, campos).status_code, 409, accion)
                    previo['revision'] += 1
                    previo['agentes']['Vega'].update(estado=estado, asignado=limite, disponible=max(0, limite-71))
                    actual = resumen(proyecto, user=c.owner)
                    c.assertEqual(actual, previo)
                for accion, estado in [('pausar', 'pausada'), ('reanudar', 'activa'), ('finalizar', 'finalizada')]:
                    form = c.form(c.manage(proyecto), 'control_sesion', proyecto)
                    campos = {k: form[k] for k in ('csrfmiddlewaretoken', 'ejecucion', 'revision')}
                    c.assertEqual(c.client.post(c.url('control_sesion', proyecto), dict(campos, accion=accion)).status_code, 302)
                    siguiente = resumen(proyecto, user=c.owner)
                    c.assertEqual((siguiente['estado'], siguiente['agentes']), (estado, actual['agentes']))
                c.assertIsNone(grant())
                verificado.append(True)
                return True

            from servidor.administracion.arranque_ejecutor import _rearmar
            from servidor.agentes import recuperacion_sesion as rec
            import os as so
            marcador = directorio / '.arranque-portal.lock' if rearme else raiz / 'marcador'
            fd = so.open(marcador, so.O_RDWR|so.O_CREAT|so.O_EXCL|so.O_NOATIME, 0o600)
            try:
                control = worker.ControlPortal(fd, so.getppid())
                control.esperando()
                with patch.object(worker, 'sleep', side_effect=portal):
                    worker.consumir(args, c.owner, WebLaunchRequest.objects, inicio, lambda: len(envios)>=2, now, control=control)
                fila = WebLaunchRequest.objects.get()
                c.assertEqual(fila.state,'stopped')
                so.pwrite(fd,b'S',2)
                c.assertEqual(so.pread(fd,3,0), b"WRS")
                previo = resumen(proyecto, user=c.owner)
                c.assertEqual(c.client.post(c.url('request_nan', proyecto), nuevos).status_code, 409)
                c.assertEqual(WebLaunchRequest.objects.get().requested_at, fila.requested_at)
                formulario = c.manage(proyecto)
                c.assertIn('Reanudar ejecutor con los tokens restantes', formulario)
                _rearmar(fd,c.owner,proyecto,fila.requested_at.isoformat(),previo['ejecucion'])
                c.assertEqual(resumen(proyecto,user=c.owner),previo)
                llamadas=[]
                if adaptativo:
                    from pruebas.ensayo_adaptativo import tras_originales
                    control = None
                    if rearme:
                        from pruebas.ensayo_rearme_fallido import Rearme
                        control = Rearme(c, proyecto, envios, modelos)
                    elif recuperar:
                        from pruebas.ensayo_recuperar_critica import Recuperacion
                        control = Recuperacion(c, proyecto, envios, modelos)
                    comprobar_critica = tras_originales(c, proyecto, grant, envios, modelos, control)
                    fallos = []
                def parada():
                    if len(envios)<5:
                        return False
                    if adaptativo:
                        try:
                            return comprobar_critica()
                        except AssertionError as fallo:
                            fallos.append(fallo)
                            return True
                    comprobar_sesion()
                    so.pwrite(fd,b'S',2)
                    return True
                def paso(_):
                    llamadas.append(1)
                    c.assertLess(len(llamadas), 20 if adaptativo else 6,
                                 'El ejecutor no completó el turno esperado')
                with patch.object(rec,'sleep',side_effect=paso):
                    recuperado=rec.recuperar(c.owner,proyecto,parada,reservado=(directorio,fd))
                    if rearme and not fallos:
                        c.assertFalse(recuperado)
                        recuperado = control.reiniciar(directorio, fd, parada, paso)
                    if adaptativo and fallos:
                        raise fallos[0]
                    c.assertTrue(recuperado, (WebLaunchRequest.objects.get().error_code,len(envios)))
            finally:
                so.close(fd)
            if adaptativo:
                c.assertTrue(comprobar_critica())
                c.doCleanups()
                print('Sesión comprobada')
                return
            c.assertEqual(verificado, [True])
            c.assertEqual(WebLaunchRequest.objects.get().state, 'stopped')
            final = resumen(proyecto,user=c.owner)
            c.assertEqual(final['estado'],'finalizada')
            registros=list(FounderAttempt.objects.order_by('pk').values())
            pasos.clear()
            envios.clear()
            cuenta_api.reset_mock()
            inicio=now()
            c.assertEqual(c.client.post(c.url('request_nan', proyecto), nuevos).status_code,302)
            c.assertEqual(resumen(proyecto,user=c.owner), final)
            def comprobar_nueva():
                actual=resumen(proyecto,user=c.owner)
                if actual['ejecucion']==final['ejecucion']:
                    return False
                c.assertEqual(actual['estado'],'activa')
                c.assertEqual(list(FounderAttempt.objects.order_by('pk').values()),registros)
                c.assertFalse(envios)
                c.assertEqual(timeline(proyecto.pk).filter(kind='planning.receipt').count(),5)
                for nombre, a in actual['agentes'].items():
                    c.assertEqual((a['disponible'],a['reservado'],a['consumido']),(asignaciones[nombre],0,0))
                return True
            def lanzamiento(_):
                c.assertFalse(pasos)
                pasos.append(1)
                c.assertFalse(envios)
                campos=c.form(c.manage(proyecto),'connect_real',proyecto)
                c.assertTrue(all(campos['real_limit_' + n] == str(asignaciones[n]) for n in modelos))
                c.assertEqual(c.client.post(c.url('connect_real',proyecto),campos).status_code,302)
                pagina=c.html(c.client.get(c.url('project_founders',proyecto)+'?preparar=1'))
                formulario=c.form(pagina,'prepare_real',proyecto)
                html=c.html(c.client.post(c.url('prepare_real',proyecto),dict(formulario,real_tokens='32000')))
                confirmar=next(f for u,f in web.Formularios(html).forms if u==c.url('start_real',proyecto))
                confirmar.pop('retry_proposal',None)
                confirmar.pop('auto_retry',None)
                c.assertIn('Conservar las propuestas registradas sin repetirlas', html)
                confirmar.update(cost_consent='tokens-v2',session_budget='1',open_proposals='1')
                for k in ('retry_proposal', 'auto_retry'):
                    c.assertEqual(c.client.post(c.url('start_real',proyecto),dict(confirmar, **{k:'1'})).status_code,409)
                    c.assertIsNone(grant())
                confirmar.update(cost_consent='tokens-v2',session_budget='1',open_proposals='1',auto_retry='1',retry_proposal='1')
                c.assertEqual(c.client.post(c.url('start_real',proyecto),confirmar).status_code,302)
            with patch.object(worker,'sleep',side_effect=lanzamiento):
                worker.consumir(args,c.owner,WebLaunchRequest.objects,inicio,comprobar_nueva,now)
            c.assertTrue(comprobar_nueva())
            c.doCleanups()
            print('Sesión comprobada')
            return
        if automatico:
            interpretar = deliberacion.interpretar
            rechazados = []

            def rechazar_atlas(*args, **kwargs):
                if envios[-1]['model'] == modelos['Atlas'] and not rechazados:
                    rechazados.append(len(envios))
                    raise ValueError('Sin original válido')
                return interpretar(*args, **kwargs)

            with (patch.object(deliberacion, 'interpretar', side_effect=rechazar_atlas),
                  patch.object(worker, 'sleep', side_effect=portal)):
                worker.consumir(args, c.owner, WebLaunchRequest.objects, inicio, lambda: len(envios) >= 3, now)
            c.assertEqual(len(rechazados), 1)
            html = c.manage(proyecto)
            c.assertEqual(html.count('Aporte registrado'), 2)
            c.assertIn('Motivo: Aporte no válido', html)
            c.assertNotIn('El rechazo se repite.', str(envios[0]))
            for envio in envios[1:]:
                c.assertIn('El rechazo se repite.', str(envio))
                c.assertNotIn('Sin original válido', str(envio))
            filas = timeline(proyecto.pk).filter(kind='round.initial')
            c.assertEqual((filas.count(), len(set(filas.values_list('actor_id', flat=True)))), (2, 2))
            c.assertEqual([e['model'] for e in envios], [modelos['Nara'], modelos['Atlas'], modelos['Atlas']])
            c.assertEqual(timeline(proyecto.pk).filter(kind='planning.receipt').count(), 2)
            c.assertEqual([r.data['task_version'] for r in timeline(proyecto.pk).filter(kind='market.publish')],
                          ['t1', 't2', 't3', 't4'])
            actuales = FounderAttempt.objects.filter(execution_id=grant()['execution_id'])
            c.assertEqual(actuales.filter(reconciled_at__isnull=False, usage__state='measured').count(), 3)
            c.assertEqual(FounderAttempt.objects.count(), 5)
            for registro in historial:
                c.assertEqual(FounderAttempt.objects.values().get(pk=registro['id']), registro)
            c.doCleanups()
            print('Sesión comprobada')
            return
        with patch.object(worker, 'sleep', side_effect=portal):
            worker.consumir(args, c.owner, WebLaunchRequest.objects, inicio, lambda: len(envios) == 2 or (sys.argv[1] == 'tokens' and any(revisiones)), now)
        c.assertEqual(WebLaunchRequest.objects.get().state, 'stopped')
        if transicion:
            anterior = FounderEvent.objects.values().get(pk=historico['id'])
            c.assertEqual(anterior, historico)
            c.assertEqual((anterior['data']['daily_tokens'], anterior['data']['individual']), (18000, {}))
            actual = FounderEvent.objects.filter(kind='connect').latest('sequence').data
            identidades = actual['identities']
            c.assertEqual(set(identidades), set(fundadores.PROFILES))
            c.assertFalse(any(i.startswith('ensayo-') for i in identidades.values()))
            c.assertEqual(actual['daily_tokens'], fundadores.POR_IDENTIDAD)
            c.assertEqual(actual['individual'], {identidades[p]: n for p, n in ficha['individual'].items()})
            c.assertEqual((actual['period_start'], actual['period_end']), (saldo.period_start, saldo.period_end))
        if tokens:
            from servidor.administracion.models import ModelRateConfirmation, RateConfirmation
            c.assertFalse(RateConfirmation.objects.exists())
            c.assertFalse(ModelRateConfirmation.objects.exists())
    else:
        vistos = sesion.conexion._perfiles_locales(directorio) if extra else {}
        sesion.atender(directorio, c.owner, ficha, dict(vistos=vistos, nuevas=True),
                       lambda: len(envios) == 2 or (antiguo or revocar) and len(pasos) == 2, leer=solicitud_vigente, inicio=inicio,
                       esperar=portal, transporte=transporte)
    if antiguo or revocar:
        if antiguo:
            consulta.assert_not_called()
        else:
            consulta.assert_called_once()
            c.assertIsNone(grant())
        c.assertEqual(envios, [])
        c.assertEqual(FounderAttempt.objects.count(), int(sys.argv[1] == 'antes_envio'))
        c.doCleanups()
        print('Sesión comprobada')
        return
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.propuestas_abiertas import listar
    pid, eid = proyecto.pk, proyecto.root_id
    rows = timeline(pid, event_id=eid)
    cut = rows.last().sequence
    originals = list(rows.filter(kind='round.initial'))
    expected = [dict(sequence=r.sequence, actor=r.actor_id, proposal=r.data) for r in originals]
    before_requests = cut
    if sys.argv[1] == 'tokens':
        from servidor.investigacion.rondas import review_progress
        c.assertEqual(revisiones, [None, None])
        review = review_progress(pid, eid, now=now() + timedelta(days=100))
        c.assertEqual(review.kind, 'round.review')
        c.assertEqual(review.sequence, cut + 1)
        before_requests = review.sequence
    c.assertEqual(len(expected), 2)
    if tokens and not transicion:
        c.assertEqual(listar(pid, eid, until=cut), expected)
        from django.urls import reverse
        url = c.url('project', proyecto)
        html = c.html(c.client.get(url, {'vista': 'arbol'}))
        seq = originals[0].sequence
        destino = reverse('contribute', args=[pid, eid]) + f'?rama={seq}.1'
        c.assertIn('¿Qué salas están libres?', html)
        c.assertIn(destino, html)
        c.assertIn('<details id="ramas-arbol"', html)
        c.assertIn(f'href="#sugerencia-{seq}-1"', html)
        c.assertIn(f'id="sugerencia-{seq}-1"', html)
        c.assertIn(f'Rama sugerida #{seq}.1', c.html(c.client.get(destino)))
        for mode, label in [('apoyo', 'Evidencia a favor'), ('objecion', 'Objeción'), ('pregunta', 'Pregunta pendiente')]:
            c.assertIn(f'v1): {label}:', c.html(c.client.get(destino + '&enfoque=' + mode)))
        anterior = c.html(c.client.get(url, {'vista': 'arbol', 'corte': seq}))
        c.assertNotIn('ramas-sugeridas', anterior)
        c.assertNotIn('id="ramas-arbol"', anterior)
        c.assertNotIn(f'id="sugerencia-{seq}-1"', anterior)
        c.assertNotIn('¿Qué salas están libres?', anterior)
        c.assertIn('Sin preguntas atómicas', html)
        c.assertEqual(rows.last().sequence, before_requests)
        from django.template.loader import render_to_string
        from django.test import RequestFactory
        from django.utils.translation import override, gettext
        for language, message in [('es', 'La comparación formal'), ('en', 'The formal comparison')]:
            with override(language):
                closed = gettext('Las propuestas iniciales se publicarán juntas cuando se abra el debate.')
                for opened in (False, True):
                    page = render_to_string('portal/seguimiento.html', dict(
                        tracking=dict(author=None, question_id='P1', version=1),
                        question=proyecto.root, open_originals=opened), request=RequestFactory().get('/'))
                    c.assertIn(message if opened else closed, page)
                    c.assertNotIn(closed if opened else message, page)
        c.assertEqual(listar(pid, eid, until=originals[1].sequence), expected[:1])
        c.assertEqual(listar(pid, eid, until=originals[0].sequence), [])
    else:
        c.assertEqual(listar(pid, eid, until=cut), [])
    c.assertFalse(rows.filter(kind__in=('round.reveal', 'tree.decision')).exists())
    c.assertEqual(pasos, [0, 1])
    c.assertEqual(FounderAttempt.objects.filter(reconciled_at__isnull=False).count(), 2 + int(continuar))
    if continuar:
        c.assertEqual(rows.filter(kind='planning.receipt').count(), 2)
        c.assertEqual([r.data['task_version'] for r in rows.filter(kind='market.publish')], ['t1', 't2'])
        c.assertIs(grant()['retry_proposal'], True)
        c.assertEqual(FounderAttempt.objects.values().get(pk=previo['id']), previo)
        atlas = FounderAttempt.objects.get(holder_id=previo['holder_id'], execution_id=grant()['execution_id'])
        for key in ('request_id', 'execution_id', 'run_id', 'reservation_id'):
            c.assertNotEqual(getattr(atlas, key), previo[key])
        c.assertNotEqual((atlas.task_id, atlas.task_version), (previo['task_id'], previo['task_version']))
    c.assertIn('Original cerrado', flujo._panel(c, proyecto))
    if chat:
        c.assertCountEqual([(e['model'], e['reasoning_effort']) for e in envios],
                           [(modelos['Atlas'], 'high'), (modelos['Nara'], 'none')])
    c.doCleanups()
    print('Sesión comprobada')


if __name__ == '__main__':
    recorrido()
