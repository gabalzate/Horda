import subprocess
import sys
import unittest


class RearmeFallido(unittest.TestCase):
    def test_reanudar_sin_reiniciar_la_sesion(self):
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m',
                        'pruebas.test_reanudar_ejecutor', '--fallo'], check=True)
