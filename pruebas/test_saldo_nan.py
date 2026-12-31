import json
import os
import unittest
from dataclasses import FrozenInstanceError
from decimal import Decimal
from unittest.mock import patch

from herramientas import saldo_nan as saldo


class Consulta(unittest.TestCase):
    def setUp(self):
        self.c = dict(period_start='1970-01-01T00:00:10Z', period_end='1970-01-01T00:00:20Z',
                      allowance=2, used=0.8, remaining=1.1, frozen=False, pack_credits=8.2, pack_expires_at=None)
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.key = self.enterContext(patch.object(saldo, 'credencial', return_value='ficticia'))
        self.conn = self.enterContext(patch.object(saldo, 'HTTPSConnection'))
        self.client = self.conn.return_value
        self.r = self.client.getresponse.return_value
        self.r.status, self.r.length = 200, 0
        self.enterContext(patch.object(saldo.time, 'time', return_value=10))

    def body(self, **kw):
        return json.dumps(dict(object='usage.report', credits=self.c | kw, private='secreto')).encode()

    def test_consulta(self):
        self.r.read.return_value = self.body()
        result = saldo.consultar()
        self.assertEqual(result, saldo.Saldo(10, 20, 1100000, Decimal('8.2'), False, 10, None))
        with self.assertRaises(FrozenInstanceError):
            result.frozen = True
        self.assertEqual(self.conn.call_args.args, ('api.nan.builders',))
        self.client.request.assert_called_once_with('GET', '/v1/usage?limit=1', headers={'Authorization': 'Bearer ficticia'})
        self.client.set_debuglevel.assert_called_once_with(0)
        self.client.close.assert_called_once()

    def test_bloqueos(self):
        for flag in ('LA_HORDA_SIN_RED', 'LA_HORDA_SOLO_FICTICIOS'):
            with patch.dict(os.environ, {flag:'1'}), self.assertRaises(ValueError):
                saldo.consultar()
        self.conn.assert_not_called()
        self.key.assert_not_called()

    def test_no_redireccion(self):
        self.r.status = 307
        with self.assertRaises(ValueError):
            saldo.consultar()
        self.client.request.assert_called_once()
        self.r.read.assert_not_called()

    def test_rechazos(self):
        cases = [self.body(**{k:v}) for k,v in [('remaining',1.4), ('used',-1), ('remaining',1.01),
                 ('allowance',1e100), ('pack_credits',float('nan')), ('frozen',1), ('pack_expires_at',2)]]
        cases += [self.body().replace(b'"credits":', b'"credits":{},"credits":')]
        for k in self.c:
            d = self.c.copy(); del d[k]
            cases.append(json.dumps(dict(object='usage.report', credits=d)).encode())
        for body, now in [(b,10) for b in cases] + [(self.body(),9),(self.body(),20)]:
            with self.subTest(body=body, now=now), self.assertRaisesRegex(ValueError,'^Saldo no válido$'):
                saldo.interpretar(body, now)

    def test_fallo_acotado(self):
        self.r.read.return_value = b'x' * (1024*1024+1)
        with self.assertRaisesRegex(ValueError, '^Consulta de saldo fallida$'):
            saldo.consultar()
        self.assertLessEqual(self.r.read.call_args.args[0], len(self.r.read.return_value))
        self.client.request.assert_called_once()
