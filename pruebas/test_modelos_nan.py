import os
import unittest
from unittest.mock import patch

from herramientas import modelos_nan


class Catalogo(unittest.TestCase):
    def setUp(self):
        self.conn = self.enterContext(patch.object(modelos_nan, 'HTTPSConnection'))
        self.key = self.enterContext(patch.object(modelos_nan, 'credencial', return_value='ficticia'))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.client = self.conn.return_value
        self.response = self.client.getresponse.return_value
        self.response.status = 200
        self.response.length = 0

    def test_una_consulta(self):
        self.response.read.return_value = b'{"data":[{"id":"qwen4-max"},{"id":"privado"}]}'
        self.assertEqual(modelos_nan.consultar(), (0, 'HTTP 200 | 2 modelos | qwen4-max'))
        self.assertEqual(self.conn.call_args.args, ('api.nan.builders',))
        self.client.request.assert_called_once_with('GET', '/v1/models', headers={'Authorization':'Bearer ficticia'})
        self.client.close.assert_called_once()

    def test_bloqueo(self):
        with patch.dict(os.environ, LA_HORDA_SIN_RED='1'):
            self.assertEqual(modelos_nan.consultar(), (1, 'Red desactivada'))
        self.conn.assert_not_called()
        self.key.assert_not_called()

    def test_no_redirige_ni_reintenta(self):
        self.response.status = 307
        self.assertEqual(modelos_nan.consultar(), (1, 'HTTP 307'))
        self.client.request.assert_called_once()
        self.response.read.assert_not_called()

    def test_error_sin_detalle(self):
        self.client.request.side_effect = RuntimeError('ficticia')
        self.assertEqual(modelos_nan.consultar(), (1, 'Consulta de modelos fallida'))
        self.client.request.assert_called_once()
        self.client.close.assert_called_once()
