from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from pruebas.portal_case import activation_tab, administrator, setup, submit


class Limites(TestCase):
    def test_editor_privado(self):
        with TemporaryDirectory() as directory:
            setup(Path(directory))
            from django.contrib.auth import get_user_model
            from servidor.administracion.modelos_plan import MODELS
            from servidor.administracion.proyectos import activate

            browser, owner = administrator()
            other = get_user_model().objects.create_superuser(username='otro')

            def page(user):
                p = activate(user=user, question='¿Qué recorrido comparar?', context='Pinos')
                return f'/gestion/p/{p.pk}/fundadores/'

            url, foreign = page(owner), page(other)
            endpoint = url + 'limites-modelos/'
            fields = {m: '' for m in MODELS if m not in ('deepseek-v4-flash', 'qwen4-max')}
            values = fields | {'gemma4': '100.000.000', 'hy4': '1'}
            self.assertEqual(browser.get(endpoint).status_code, 405)
            from servidor.administracion.limites_modelos import limites_titular
            self.assertEqual(browser.post(endpoint, values).status_code, 403)
            self.assertEqual(submit(browser, foreign + 'limites-modelos/', values).status_code, 403)
            self.assertEqual(limites_titular(owner), {})
            self.assertEqual(limites_titular(other), {})
            self.assertEqual(submit(browser, endpoint, values).url, url)
            saved = {'gemma4': 100000000, 'hy4': 1}
            for bad in ('0', '100000001', '１', '12.34', '-1', ['1', '2']):
                self.assertEqual(submit(browser, endpoint, fields | {'hy4': bad}).status_code, 400)
                self.assertEqual(limites_titular(owner), saved)
            for bad in (fields | {'qwen4-max': '1'}, {'hy4': '1'}):
                self.assertEqual(submit(browser, endpoint, bad).status_code, 400)
                self.assertEqual(limites_titular(owner), saved)
            for lang, label in [('es', 'Guardar límites'), ('en', 'Save limits')]:
                html = activation_tab(browser, lang).get(url).content.decode()
                self.assertIn(label, html)
                self.assertIn('name="gemma4" value="100000000"', html)
                self.assertIn('name="model_Atlas"', html)
            self.assertNotIn('name="gemma4"', browser.get(foreign).content.decode())
            self.assertEqual(submit(browser, endpoint, fields).url, url)
            self.assertEqual(limites_titular(owner), {})
            self.assertIn('name="gemma4" value=""', browser.get(url).content.decode())
