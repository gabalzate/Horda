"""Apertura del ejecutor de La Horda, sin red ni credenciales reales."""
import os
import unittest
from dataclasses import replace
from unittest.mock import patch

from kit.adaptadores.nan_fundadores import DESTINO, RespuestaHttp, SolicitudHttp
from herramientas import https_nan as canal


class Apertura(unittest.TestCase):
    def setUp(self):
        self.s = SolicitudHttp((("Authorization", "Bearer ficticio"),
                                ("Content-Type", "application/json")), b"{}", 20)
        self.fabrica = self.enterContext(patch.object(canal, 'HTTPSConnection'))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.c = self.fabrica.return_value
        self.r = self.c.getresponse.return_value
        self.r.status = 200
        self.r.length = None
        self.r.read1.side_effect = [b'ok', b'']

    def test_bloqueo_local(self):
        for flag in ('LA_HORDA_SIN_RED', 'LA_HORDA_SOLO_FICTICIOS'):
            with self.subTest(flag=flag), patch.dict(os.environ, {flag: '1'}):
                with self.assertRaises(ConnectionError):
                    canal.abrir(self.s)
                self.fabrica.assert_not_called()

    def test_envio_unico(self):
        with patch.object(canal, 'monotonic', side_effect=range(20)):
            respuesta = canal.abrir(self.s)
        self.assertEqual(respuesta, RespuestaHttp(200, DESTINO, b'ok'))
        self.assertEqual(self.fabrica.call_args.args, ('api.nan.builders',))
        self.c.request.assert_called_once_with('POST', '/v1/chat/completions',
                                               body=b'{}', headers=dict(self.s.cabeceras))
        tiempos = [c.args[0] for c in self.c.sock.settimeout.call_args_list]
        self.assertGreaterEqual(len(tiempos), 4)
        self.assertTrue(all(0 < b < a for a, b in zip([20] + tiempos, tiempos)))
        self.r.close.assert_called_once()
        self.c.close.assert_called_once()

    def test_rechazo_antes_de_conectar(self):
        for valor in [0, -1, float('nan'), float('inf'), True]:
            with self.assertRaises(ConnectionError):
                canal.abrir(replace(self.s, plazo=valor))
        for par in [('Host', 'otro'), ('Authorization', 'Bearer otro'),
                    ('Content-Type', 'text/html')]:
            with self.assertRaises(ConnectionError):
                canal.abrir(replace(self.s, cabeceras=self.s.cabeceras + (par,)))
        with self.assertRaises(ConnectionError):
            canal.abrir(replace(self.s, cabeceras=(('Authorization', 'Bearer x\r\ny'),
                                                   self.s.cabeceras[1])))
        self.fabrica.assert_not_called()

    def test_error_privado(self):
        self.c.request.side_effect = RuntimeError('ficticio /privado')
        with self.assertRaises(ConnectionError) as error:
            canal.abrir(self.s)
        self.assertIsNone(error.exception.__context__)
        self.assertEqual(str(error.exception), 'Fallo de apertura HTTPS')
        self.c.request.assert_called_once()
        self.c.close.assert_called_once()

    def test_redirect(self):
        self.r.status = 307
        with self.assertRaises(ConnectionError):
            canal.abrir(self.s)
        self.c.request.assert_called_once()
        self.r.read1.assert_not_called()
        self.r.close.assert_called_once()

    def test_exceso(self):
        with patch.object(canal, '_MAX_RESPUESTA', 1), self.assertRaises(ConnectionError):
            canal.abrir(self.s)
        self.r.read1.assert_called_once_with(2)
        self.r.close.assert_called_once()
        self.c.close.assert_called_once()
