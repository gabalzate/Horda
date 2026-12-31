"""Cruce local de precios del panel y saldo. Nunca consulta la cuenta."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class Acreditacion(unittest.TestCase):
    def test_contraste(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, '-B', '-m', 'pruebas.test_acreditacion_nan'],
                cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=90,
                env=dict(PATH=os.defpath, HOME=tmp, TMPDIR=tmp, LA_HORDA_SIN_RED='1', LA_HORDA_SOLO_FICTICIOS='1'))
            self.assertEqual(result.returncode, 0, result.stderr[-2000:])


def caso():
    from decimal import Decimal
    from types import SimpleNamespace
    from pruebas.portal_case import setup, administrator, check
    setup(Path(os.environ['HOME']))
    from servidor.agentes import catalogo
    from herramientas import acreditacion_nan as ac
    from servidor.agentes.models import FounderEvent
    _, owner = administrator()
    precios = {'deepseek-v4-flash': ('10.5', '0.21', '42'), 'qwen4-max': ('70.65', '3.55', '212')}
    saldo = dict(period_start=100, period_end=10000, remaining_micros=200_000_000,
                 pack_credits=Decimal('0'), pack_expires_at=None, frozen=False, observed_at=200)
    def preparar(limite=140_000_000, panel=precios, **changes):
        return ac.acreditar(owner, SimpleNamespace(**(saldo | changes)), panel, limite, now=201)
    versiones = dict.fromkeys(precios, ac.VERSION)
    with check.assertRaises(PermissionError):
        catalogo.verified_prices(versiones, 201, 100, 10000)
    for changes in [dict(frozen=True), dict(observed_at=100), dict(observed_at=202),
                    dict(pack_credits=Decimal('1')), dict(pack_expires_at='vigente'),
                    dict(remaining_micros=140_000_000), dict(limite=140_000_001), dict(limite=True),
                    dict(panel=precios | {'qwen4-max': ('70.65', '3.55', '211.99')})]:
        with check.assertRaises(PermissionError):
            preparar(**changes)
        with check.assertRaises(PermissionError):
            catalogo.verified_prices(versiones, 201, 100, 10000)
    check.assertEqual(preparar(), versiones)
    tarifas = catalogo.verified_prices(versiones, 201, 100, 10000)
    check.assertEqual(tarifas['qwen4-max'], dict(version=ac.VERSION, scale=100, input=7065, cache=355, output=21200))
    for instante, inicio, fin in [(200,100,10000),(3801,100,10000),(202,101,10000),(202,100,9999)]:
        with check.assertRaises(PermissionError):
            catalogo.verified_prices(versiones, instante, inicio, fin)
    check.assertFalse(FounderEvent.objects.exists())


if __name__ == '__main__':
    caso()
