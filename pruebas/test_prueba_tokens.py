from unittest import TestCase
from unittest.mock import patch


class PoliticaTokens(TestCase):
    def test_cli_exige_un_solo_modo(self):
        from contextlib import redirect_stdout, redirect_stderr
        from io import StringIO
        from servidor.agentes.sesion_portal_nan import main
        base = ['--proyecto', 'p', '--titular', 'u', '--directorio', 'local']
        for opciones in ([], ['--prueba-tokens', '--tarifas', 'local']):
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit) as fallo:
                main(base + opciones)
            self.assertEqual((fallo.exception.code, out.getvalue(), err.getvalue()),
                             (2, '', 'Argumentos no válidos. Usa --help. No escribas claves en la línea de órdenes\n'))

    def test_modo_tarifas_sigue_exigiendo_documento_privado(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from servidor.agentes.sesion_portal_nan import leer
        import json
        with TemporaryDirectory() as directorio:
            ruta = Path(directorio) / 'ficticio'
            datos = dict(included_only=True, versions={}, panel={})
            ruta.write_text(json.dumps(datos), encoding='utf-8')
            ruta.chmod(0o600)
            self.assertEqual(leer(ruta), datos)
            ruta.chmod(0o644)
            with self.assertRaises(PermissionError):
                leer(ruta)

    def test_kit_no_ofrece_la_excepcion_generica(self):
        from kit.adaptadores import nan_fundadores as nan
        self.assertIn('Tarifa y versión del proveedor verificadas', nan.requisitos_pendientes())
        self.assertNotIn(nan.REQUISITO_TOKENS, nan.requisitos_pendientes())

    def test_proyecto_y_bandera_explicitos(self):
        from types import SimpleNamespace
        from servidor.agentes import prueba_tokens as p
        for bandera, proyecto, esperado in ((True, 'p', True), (True, 'otro', False),
                                            (False, 'p', False), (1, 'p', False)):
            with patch('django.conf.settings', SimpleNamespace(LA_HORDA_NAN_PROJECT=proyecto,
                                                               LA_HORDA_NAN_TOKEN_TEST=bandera)):
                self.assertIs(p.habilitado('p'), esperado)

    def test_solicitud_filtra_periodo_titular_estado_y_caducidad(self):
        from datetime import datetime, timedelta, timezone
        from types import SimpleNamespace
        from unittest.mock import Mock
        from servidor.agentes import prueba_tokens as p
        import sys
        ahora = datetime.now(timezone.utc)
        t = int(ahora.timestamp())
        root = SimpleNamespace(author_id='admin-42', project_id='p')
        fila = SimpleNamespace(project=SimpleNamespace(root=root), owner_id=42,
                               state='ready', requested_at=ahora-timedelta(hours=2))
        model = Mock()
        consulta = model.objects.select_related.return_value.filter
        consulta.return_value = [fila]
        with patch.dict(sys.modules, {'servidor.administracion.models': SimpleNamespace(WebLaunchRequest=model)}), patch.object(p, 'habilitado', return_value=True), patch.object(p, 'datetime') as reloj:
            reloj.now.return_value = ahora
            self.assertTrue(p.solicitud_vigente('p', p.MODELOS, t, t-1, t+60))
            consulta.assert_called_once_with(project_id='p', models=p.MODELOS, token_test=True,
                state__in=('checking', 'ready'), owner__is_active=True, owner__is_superuser=True,
                observed_period_start=t-1, observed_period_end=t+60,
                requested_at__lte=ahora)
            fila.state = 'checking'
            self.assertFalse(p.solicitud_vigente('p', p.MODELOS, t, t-1, t+60))
            fila.requested_at = ahora-timedelta(minutes=4)
            self.assertTrue(p.solicitud_vigente('p', p.MODELOS, t, t-1, t+60))
            root.author_id = 'admin-7'
            self.assertFalse(p.solicitud_vigente('p', p.MODELOS, t, t-1, t+60))
            self.assertFalse(p.solicitud_vigente('p', p.MODELOS, t, t-1, t))
            self.assertFalse(p.solicitud_vigente('p', {'Atlas': 'otro'}, t, t-1, t+60))

    def test_estimaciones_no_se_sustituyen(self):
        from servidor.agentes import prueba_tokens as p
        with patch.object(p, 'solicitud_vigente', return_value=True):
            rates = p.importes('p', p.MODELOS, 12, 10, 20)
            self.assertEqual(rates['qwen4-35b-a3b'], dict(version='prueba-tokens-v1:p', input=345, cache=17, output=2070, scale=100))
            self.assertEqual(rates['deepseek-v4-flash'], dict(version='prueba-tokens-v1:p', input=1050, cache=21, output=4200, scale=100))
            with self.assertRaises(PermissionError):
                p.contrastar('otro', p.MODELOS, rates, 12, 10, 20)
            rates['qwen4-35b-a3b']['input'] = 0
            with self.assertRaises(PermissionError):
                p.contrastar('p', p.MODELOS, rates, 12, 10, 20)
        with patch.object(p, 'solicitud_vigente', return_value=False):
            with self.assertRaises(PermissionError):
                p.importes('p', p.MODELOS, 12, 10, 20)
