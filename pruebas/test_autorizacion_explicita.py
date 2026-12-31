from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch


class AutorizacionExplicita(TestCase):
    def test_envio_privado_sin_mascara(self):
        import subprocess
        import sys
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m', __name__, 'envio'], check=True)

    def test_post_y_alcance_sin_mascara(self):
        import subprocess
        import sys
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m', __name__], check=True)

    def test_permiso_necesita_la_misma_solicitud_lista(self):
        from servidor.agentes import prueba_tokens as p
        fecha = datetime.now(timezone.utc)
        scope = dict(project_id='p', models=p.MODELOS, identities={'Atlas': 'a', 'Nara': 'n'},
                     individual={'a': 10, 'n': 20}, period_start=1, period_end=20,
                     origin=dict(kind='owner', depth=0), cost_consent='tokens-v2',
                     requested_at=fecha.isoformat())
        with patch.object(p, '_solicitudes', return_value=[SimpleNamespace(requested_at=fecha, individual=dict(Atlas=10, Nara=20))]) as rows:
            self.assertTrue(p.permiso_explicito(scope, 'titular', 10))
            self.assertEqual(rows.call_args.kwargs, dict(bloquear=False, owner='titular', state='ready', session_budget=False, individual={'Atlas': 10, 'Nara': 20}))
            hija = dict(scope, allow_children=True, origin=dict(kind='division', depth=1, parent_event_id='p1'))
            self.assertTrue(p.permiso_explicito(hija, 'titular', 10))
            self.assertFalse(p.permiso_explicito(dict(hija, allow_children=False), 'titular', 10))
            for cambio in (dict(cost_consent='tokens-v1'), dict(requested_at='otra'), dict(origin={'kind': 'division', 'depth': 1})):
                self.assertFalse(p.permiso_explicito(dict(scope, **cambio), 'titular', 10))


def envio(raiz):
    import sys
    from decimal import Decimal
    from time import time
    from pruebas import test_arranque_15 as flujo, test_portal_investigacion as web
    from pruebas.test_sesion_web import canal_local
    sys.addaudithook(flujo._solo_local)
    web._configurar(raiz)
    from django.test import override_settings
    from django.utils.timezone import now
    from herramientas import produccion_nan as prod
    from herramientas.capacidades_nan import Capacidad
    from herramientas.saldo_nan import Saldo
    from kit.nucleo import instalar
    from servidor.administracion import activacion_real, fundadores as portal
    from servidor.administracion.models import WebLaunchRequest
    from servidor.agentes import sesion_portal_nan as worker, prueba_tokens as p
    from servidor.agentes.models import FounderAttempt

    class Portal(web.Casos, TestCase):
        pass

    c = Portal()
    c.setUpClass()
    c.setUp()
    pr = c.create()
    t = int(time())
    saldo = Saldo(t-100, t+3600, 150000000, Decimal(0), False, t, None)
    caps = {m: Capacidad(m, 'chat', 64000, 64000, 32000, True, ('high',), True, 'total') for m in p.MODELOS.values()}
    enviados, pasos = [], []

    def confirmar(_):
        pasos.append(len(enviados))
        c.assertLess(len(pasos), 5)
        if len(pasos) != 1:
            return
        campos = c.form(c.manage(pr), 'connect_real', pr)
        campos.update(real_limit_Atlas='500000', real_limit_Nara='500000')
        c.assertEqual(c.client.post(c.url('connect_real', pr), campos).status_code, 302)
        datos = flujo._preparar(c, pr, real_tokens='30000', real_margin='100')
        datos['cost_consent'] = 'tokens-v2'
        # Contrato del servicio; la prueba del adaptador web pertenece al portal.
        from django.middleware.csrf import CsrfViewMiddleware
        from django.test import RequestFactory
        req = RequestFactory().post(c.url('start_real', pr), datos)
        req.COOKIES = {k: v.value for k, v in c.client.cookies.items()}
        req.user = c.owner
        csrf = CsrfViewMiddleware(lambda r: None)
        csrf.process_request(req)
        c.assertIsNone(csrf.process_view(req, lambda r: None, (), {}))
        activacion_real.iniciar(pr.pk, user=c.owner, request=req, cost_consent='tokens-v2',
            **portal._real_scope(req, {'intention_id', 'cost_consent'}))
        c.assertEqual(activacion_real.permiso(pr.pk, pr.root_id, user=c.owner)['cost_consent'], 'tokens-v2')
        from servidor.agentes.investigacion_real import paso
        c.assertEqual(paso(pr.pk, user=c.owner, transporte=canal_local(enviados))['state'], 'blocked')
        c.assertFalse(enviados)
        c.assertFalse(FounderAttempt.objects.exists())

    with (override_settings(LA_HORDA_NAN_PROJECT=pr.pk, LA_HORDA_NAN_TOKEN_TEST=True),
          patch.object(prod.nan, 'solo_ficticios', return_value=False),
          patch.object(prod.saldo_nan, 'consultar', return_value=saldo),
          patch.object(prod.capacidades_nan, 'consultar', return_value=caps),
          patch('herramientas.credencial_nan.credencial', return_value='ficticia'),
          patch('herramientas.https_nan.abrir', side_effect=canal_local(enviados)._abrir),
          patch.object(worker, 'sleep', side_effect=confirmar)):
        plan = c.form(c.manage(pr), 'founder_preferences', pr)
        for name in ('Atlas', 'Nara', 'Vega', 'Lira', 'Iris'):
            plan['model_'+name] = p.MODELOS.get(name, '')
            plan['effort_'+name] = ('high' if name == 'Atlas' else 'none') if name in p.MODELOS else ''
            plan['tokens_'+name] = '1000' if name in p.MODELOS else ''
        c.assertEqual(c.client.post(c.url('founder_preferences', pr), plan).status_code, 302)
        limits = c.form(c.manage(pr), 'founder_model_limits', pr)
        limits[p.MODELOS['Nara']] = '500.000'
        c.assertEqual(c.client.post(c.url('founder_model_limits', pr), limits).status_code, 302)
        start = now()
        campos = c.form(c.manage(pr), 'request_nan', pr)
        campos.update(Atlas='500000', Nara='500000', consent='CONSULTAR', create='1', token_test='1')
        # El formulario actual congela 1.000 por sesión: no debe aceptar 500.000.
        c.assertEqual(campos['session_budget'], '1')
        c.assertEqual(c.client.post(c.url('request_nan', pr), campos).status_code, 400)
        c.assertFalse(WebLaunchRequest.objects.exists())
        c.assertFalse(FounderAttempt.objects.exists())
        c.assertFalse(enviados)
        # El contrato histórico tokens-v2 de este caso no solicita presupuesto de sesión.
        del campos['session_budget']
        c.assertEqual(c.client.post(c.url('request_nan', pr), campos).status_code, 302)
        args = SimpleNamespace(proyecto=pr.pk, directorio=instalar.private(raiz/'perfiles'), prueba_tokens=True)
        worker.consumir(args, c.owner, WebLaunchRequest.objects, start, lambda: len(enviados) == 2, now)
        c.assertEqual(FounderAttempt.objects.filter(reconciled_at__isnull=False).count(), 2)
        c.assertEqual([r['model'] for r in enviados], list(p.MODELOS.values()))
    c.doCleanups()


if __name__ == '__main__':
    import tempfile
    import time
    import unittest
    from pathlib import Path
    from pruebas.portal_case import setup
    from pruebas import test_activacion_real as base
    from servidor.agentes import prueba_tokens as p
    from django.test import override_settings

    with tempfile.TemporaryDirectory() as tmp:
        import sys
        if sys.argv[1:] == ['envio']:
            envio(Path(tmp))
            sys.exit(0)
        setup(Path(tmp))
        from servidor.administracion import activacion_real as real
        from servidor.administracion.models import WebLaunchRequest
        from servidor.agentes.ejecucion import alcance_real

        class Caso(base._casos()):
            def runTest(self):
                now = int(time.time())
                self.libro.now = now
                start, end = now-300, now+600
                self.libro.config.update(period_start=start, period_end=end)
                binding = self.libro.project_profiles[self.pid]
                binding.update(period_start=start, models=p.MODELOS.copy())
                with patch.dict(base.PERFILES, p.MODELOS), patch.object(real, '_modo_perfiles', return_value=p.MODELOS), override_settings(
                        LA_HORDA_NAN_PROJECT=self.pid, LA_HORDA_NAN_TOKEN_TEST=True):
                    self.presencia(now=now)
                    self.conectar(now=now)
                    for model in p.MODELOS.values():
                        binding['rates'][model] = dict(version=p.PREFIJO+self.pid, input=1, cache=1, output=1)
                    row = WebLaunchRequest.objects.create(project=self.project, owner=self.titular,
                        models=p.MODELOS, individual=dict(Atlas=4000, Nara=4000), state='ready', token_test=True,
                        observed_period_start=start, observed_period_end=end)
                    intent = self.preparar(now=now)
                    req = self.solicitud(None, None, {})['request']
                    req.POST = req.POST.copy()
                    req.POST.update(dict(intention_id=intent, cost_consent='tokens-v1'))
                    old = self.iniciar(intent, now=now, request=req, cost_consent='tokens-v1')
                    def scope():
                        return alcance_real(self.project, real.snapshot(self.pid), self.p1, user=self.titular)
                    with patch('kit.adaptadores.nan_fundadores.solo_ficticios', return_value=False):
                        self.assertIsNotNone(real.permiso(self.pid, self.p1, user=self.titular))
                        with self.assertRaises(PermissionError):
                            scope()
                        real.revocar(self.pid, user=self.titular, execution_id=old['execution_id'])
                        intent = self.preparar(now=now)
                        req.POST['intention_id'] = intent
                        with self.assertRaises(PermissionError):
                            self.iniciar(intent, now=now, request=req, cost_consent='tokens-v1')
                        req.POST['cost_consent'] = 'tokens-v2'
                        for cambio, original in ((dict(state='checking'), dict(state='ready')),
                            (dict(individual=dict(Atlas=4000, Nara=4001)), dict(individual=row.individual)),
                            (dict(token_test=False), dict(token_test=True)),
                            (dict(observed_period_end=end+1), dict(observed_period_end=end))):
                            propia = WebLaunchRequest.objects.filter(pk=row.pk)
                            propia.update(**cambio)
                            with self.assertRaises(PermissionError):
                                self.iniciar(intent, now=now, request=req, cost_consent='tokens-v2')
                            propia.update(**original)
                        self.assertEqual(len(self.filas(real.PERMIT)), 1)
                        self.iniciar(intent, now=now, request=req, cost_consent='tokens-v2')
                        self.assertEqual(scope()['cost_consent'], 'tokens-v2')
                        self.assertNotIn('open_proposals', scope())
                        req.POST['open_proposals'] = '1'
                        with self.assertRaises(PermissionError):
                            self.iniciar(intent, now=now, request=req, cost_consent='tokens-v2')
                        self.assertNotIn('open_proposals', scope())
                        self.assertEqual(len(self.filas(real.PERMIT)), 2)
                        row.save()  # otra solicitud incluso con idénticos valores
                        with self.assertRaises(PermissionError):
                            scope()
        raise SystemExit(not unittest.TextTestRunner().run(Caso()).wasSuccessful())
