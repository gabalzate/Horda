"""Selección congelada por el titular, en un portal desechable."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class ConexionMultiagente(unittest.TestCase):
    def test_seleccion(self):
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m', __name__], check=True)

    def comprobar(self):
        from pruebas.portal_case import setup, administrator, submit
        with tempfile.TemporaryDirectory() as tmp:
            setup(Path(tmp))
            from django.test import override_settings
            from servidor.administracion.models import WebLaunchRequest
            from servidor.administracion.proyectos import activate
            browser, user = administrator()
            project = activate(user=user, question='¿Qué comparar?', context='Sauces')
            url = f'/gestion/p/{project.pk}/fundadores/solicitud-nan/'
            names = ('Atlas', 'Nara', 'Vega', 'Lira', 'Iris')
            plan = {n: dict(model='modelo', effort='', tokens=i+1) for i, n in enumerate(names)}
            data = dict(token_test='1', session_budget='1', consent='CONSULTAR', create='1')
            data.update({n: str(row['tokens']) for n, row in plan.items()})
            with override_settings(LA_HORDA_NAN_PROJECT=project.pk, LA_HORDA_NAN_TOKEN_TEST=True), patch(
                    'servidor.administracion.plan_real.plan_sesion', create=True, return_value=plan):
                browser.get(f'/gestion/p/{project.pk}/fundadores/')
                for bad in (dict(data, Iris='1'), {k:v for k,v in data.items() if k != 'Lira'}):
                    self.assertEqual(submit(browser, url, bad).status_code, 400)
                    self.assertFalse(WebLaunchRequest.objects.exists())
                self.assertEqual(submit(browser, url, data).status_code, 302)
                row = WebLaunchRequest.objects.get()
                self.assertTrue(row.session_budget)
                self.assertEqual(row.models, {n:'modelo' for n in names})
                WebLaunchRequest.objects.update(state='error', error_code='fallo')
                self.assertEqual(submit(browser, url, data).status_code, 302)
                row.refresh_from_db()
                self.assertEqual(row.error_code, '')
                from servidor.agentes import conexion_real
                WebLaunchRequest.objects.update(state='checking')
                servicios = conexion_real._servicios(project.pk, user, solicitud=row)
                self.assertEqual(servicios.modelos(), row.models)
                # Directorio ficticio; el libro externo se sustituye por su contrato.
                from contextlib import ExitStack
                directory = Path(tmp) / 'perfiles'
                directory.mkdir()
                with ExitStack() as stack:
                    for fn, value in (('_contrastar_anteriores', {}), ('_exclusion_garantizada', True),
                                      ('_exigir_exclusion', None)):
                        stack.enter_context(patch.object(conexion_real, fn, return_value=value))
                    preparar = stack.enter_context(patch.object(conexion_real.presupuesto_real, 'preparar_fondo', return_value=True))
                    ficha = {'solicitud_sesion_id': row.requested_at}
                    ids = conexion_real._preparar_fondo(directory, {}, ficha, user=user, servicios=servicios, anotaciones='')
                    self.assertEqual(set(ids), set(names))
                    self.assertEqual(len(set(ids.values())), 5)
                    self.assertEqual(preparar.call_args.kwargs['solicitud_sesion_id'], row.requested_at)
                    self.assertEqual(preparar.call_args.kwargs['ficha'], {})
                    self.assertEqual(conexion_real._identificar(directory, ids, crear=False, nombres=names), ids)
                    stack.enter_context(patch.object(conexion_real, '_huellas_previas', return_value=ids))
                    book = stack.enter_context(patch('servidor.agentes.fundadores._Book'))
                    book.return_value.config = {'identities': ids}
                    links = {}
                    try:
                        conexion_real._emparejar(directory, ids, user, links, row.models, sesion=True)
                        self.assertEqual({n: link.agent_id for n, link in links.items()}, ids)
                    finally:
                        for link in links.values():
                            link.cerrar()
                WebLaunchRequest.objects.update(state='stopped')
                with self.assertRaises(PermissionError):
                    servicios.modelos()
                self.assertEqual(row.individual, {n:i+1 for i,n in enumerate(names)})


if __name__ == '__main__':
    ConexionMultiagente().comprobar()
