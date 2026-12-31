"""Consentimiento por intención, con cuenta y libro ficticios."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class Consentimiento(unittest.TestCase):
    def test_permiso(self):
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m', __name__], check=True)


if __name__ == '__main__':
    from pruebas.portal_case import setup
    from pruebas.test_activacion_real import _casos, PERFILES
    from django.test import override_settings
    with tempfile.TemporaryDirectory() as tmp:
        setup(Path(tmp))
        from servidor.administracion import activacion_real as real

        class Caso(_casos()):
            def runTest(self):
                self.presencia()
                self.conectar()
                rates = self.libro.project_profiles[self.pid]['rates']
                with override_settings(LA_HORDA_NAN_PROJECT=self.pid, LA_HORDA_NAN_TOKEN_TEST=True):
                    for model in PERFILES.values():
                        rates[model] = dict(version='prueba-tokens-v1:' + self.pid, input=1, cache=1, output=1)
                    with override_settings(LA_HORDA_NAN_PROJECT='otro'):
                        with self.assertRaises(PermissionError):
                            self.preparar()
                    with override_settings(LA_HORDA_NAN_TOKEN_TEST=False):
                        with self.assertRaises(PermissionError):
                            self.preparar()
                    intention = self.preparar()
                    request = self.solicitud(None, None, {})['request']
                    request.POST = request.POST.copy()
                    request.POST['intention_id'] = intention
                    for consent in (None, 'launch-v1'):
                        if consent:
                            request.POST['cost_consent'] = consent
                        with self.assertRaises(PermissionError):
                            self.iniciar(intention, request=request, cost_consent=consent)
                        self.assertFalse(self.filas(real.PERMIT))
                    request.POST['cost_consent'] = 'tokens-v1'
                    self.iniciar(intention, request=request, cost_consent='tokens-v1')
                    self.assertEqual(self.filas(real.PERMIT)[0].data['cost_consent'], 'tokens-v1')
                    self.assertTrue(real.estado(self.pid, user=self.titular, now=self.libro.now)['active'])
                    rates.pop(next(iter(rates)))
                    self.assertFalse(real.estado(self.pid, user=self.titular, now=self.libro.now)['active'])

        raise SystemExit(not unittest.TextTestRunner().run(Caso()).wasSuccessful())
