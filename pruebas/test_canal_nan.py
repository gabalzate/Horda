"""El ensamblaje por sí solo no debe habilitar ningún envío."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import patch

from kit.adaptadores import nan_fundadores as nan
from herramientas.canal_nan import crear_canal


class CanalPrivadoTests(unittest.TestCase):
    def test_ensamblar_no_concede_permiso(self):
        with TemporaryDirectory() as home, patch.dict(os.environ, HOME=home), \
                patch('herramientas.credencial_nan.credencial') as reader, \
                patch('herramientas.https_nan.abrir') as send:
            for mode in ('0', '1'):
                with self.subTest(mode=mode), patch.dict(os.environ, LA_HORDA_SOLO_FICTICIOS=mode):
                    canal = crear_canal(effort='high')
                    self.assertIs(type(canal), nan.AdaptadorPrivado)
                    self.assertEqual(canal.pendientes(), nan.requisitos_pendientes())
                    self.assertTrue(canal.pendientes())
                    self.assertFalse(nan.estado_produccion()['ready'])
                    request = nan.PeticionPrivada('qwen4-max', 'ensayo', (('user', 'Hola'),),
                                                   128, monotonic() + 10)
                    with self.assertRaises(PermissionError):
                        canal(request)
                    reader.assert_not_called()
                    send.assert_not_called()
                    self.assertEqual(list(Path(home).iterdir()), [])
