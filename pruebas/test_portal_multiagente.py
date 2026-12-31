"""Contrato web S6; solo proyectos y sesiones desechables."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


class Portal(unittest.TestCase):
    def test_control_titular(self):
        import subprocess
        import sys
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m', 'pruebas.test_portal_multiagente'], check=True)

    def exercise(self):
        from pruebas.portal_case import setup, administrator, submit
        with tempfile.TemporaryDirectory() as tmp:
            setup(Path(tmp))
            from servidor.administracion.proyectos import activate
            from django.contrib.auth import get_user_model
            browser, owner = administrator()
            other = get_user_model().objects.create_superuser(username='otra')
            def url(user):
                p = activate(user=user, question='¿Qué comparar?', context='Ensayo')
                return f'/gestion/p/{p.pk}/fundadores/sesion/'
            own, foreign = url(owner), url(other)
            from django.test import override_settings
            from pruebas.portal_case import activation_tab
            page = own.removesuffix('sesion/')
            project_id = own.split('/')[3]
            plan = {n: {'model': 'qwen4-max', 'tokens': 42000, 'effort': 'none'} for n in ('Atlas', 'Nara', 'Vega', 'Iris')}
            with (override_settings(LA_HORDA_NAN_PROJECT=project_id, LA_HORDA_NAN_TOKEN_TEST=True),
                  patch('servidor.administracion.plan_real.plan_sesion', return_value=plan, create=True)):
                for lang, title in [('en', 'Assign tokens per session'), ('es', 'Asignar tokens por sesión')]:
                    html = activation_tab(browser, lang).get(page).content.decode()
                    self.assertIn(title, html)
                    self.assertIn('value="42000"', html)
                    form = html.split('name="session_budget"', 1)[1].split('</form>', 1)[0]
                    for n in plan:
                        self.assertIn(f'name="{n}"', form)
                    self.assertNotIn('name="Lira"', form)
                from types import SimpleNamespace
                fake = SimpleNamespace(session_budget=True, state='error', error_code='private-detail')
                summary = dict(ejecucion='ejemplo', revision=2, estado='activa', agentes={
                    'Vega': dict(modelo='qwen4-max', estado='activo', asignado=71, consumido=10,
                                 reservado=1, disponible=60)})
                with (patch('servidor.administracion.models.WebLaunchRequest.objects.filter') as rows,
                      patch.dict('sys.modules', {'servidor.agentes.presupuesto_sesion': unittest.mock.Mock(resumen=lambda *a, **kw: summary)})):
                    rows.return_value.first.return_value = fake
                    html = browser.get(page).content.decode()
                    self.assertIn('Reanudar sesión', html)
                    self.assertIn('Saldo: 60', html)
                    self.assertIn('Comprueba la conexión y el plan.', html)
                    self.assertNotIn(fake.error_code, html)
                from servidor.administracion import fundadores as views
                launch = f'/gestion/p/{project_id}/real/iniciar/'
                launch_data = dict(event_id='P1', target_version='v1', real_tokens='5', real_minutes='2',
                                   real_margin='1', intention_id='i', cost_consent='tokens-v2')
                with patch.object(views.activacion_real, 'iniciar') as start:
                    for extra in ({}, {'session_budget': '1'}):
                        self.assertEqual(submit(browser, launch, launch_data | extra).status_code, 302)
                        if extra:
                            self.assertIs(start.call_args.kwargs['session_budget'], True)
                        else:
                            self.assertNotIn('session_budget', start.call_args.kwargs)
            data = dict(ejecucion='ejemplo', revision='2', accion='ajustar', nombre='Vega', tokens='50')
            self.assertEqual(browser.get(own).status_code, 405)
            self.assertEqual(browser.post(own, data).status_code, 403)
            self.assertEqual(submit(browser, foreign, data).status_code, 403)
            with patch.dict('sys.modules', {'servidor.agentes.presupuesto_sesion': unittest.mock.Mock()}) as mods:
                change = mods['servidor.agentes.presupuesto_sesion'].cambiar
                self.assertEqual(submit(browser, own, data | {'tokens': '0x1'}).status_code, 400)
                change.assert_not_called()
                self.assertEqual(submit(browser, own, data).status_code, 302)
                self.assertEqual(change.call_args.kwargs, dict(user=owner, ejecucion='ejemplo', revision=2, accion='ajustar', nombre='Vega', tokens=50))


if __name__ == '__main__':
    Portal().exercise()
