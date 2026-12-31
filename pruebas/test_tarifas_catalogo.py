"""Contraste privado con referencias exclusivamente ficticias."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class Catalogo(unittest.TestCase):
    def test_catalogo(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, '-B', '-m', __name__], cwd=Path(__file__).resolve().parents[1],
                env=dict(PATH=os.defpath, HOME=tmp, TMPDIR=tmp, LA_HORDA_SIN_RED='1', LA_HORDA_SOLO_FICTICIOS='1'),
                capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stderr[-2000:])


def caso():
    from types import SimpleNamespace
    from pruebas.portal_case import setup, administrator, check
    setup(Path(os.environ['HOME']))
    from herramientas import acreditacion_nan as ac
    from servidor.agentes import catalogo, precios_nan
    from kit.adaptadores.nan_fundadores import MODELOS
    _, owner = administrator()
    saldo = SimpleNamespace(period_start=100, period_end=900, remaining_micros=900000, frozen=False,
                            pack_credits=0, pack_expires_at=None, observed_at=200)
    refs = {m: ('nan-privada:prueba-v1', (100*i, 2, 300)) for i, m in enumerate(sorted(MODELOS-ac.PRECIOS.keys()), 1)}
    panel = {m: (v, (str(r[0]//100), '0.02', '3')) for m, (v,r) in refs.items()}
    panel.update({m: (ac.VERSION, tuple(f'{n//100}.{n%100:02}' for n in r)) for m,r in ac.PRECIOS.items()})
    def evidencia(tarifas):
        return dict(periodo=(100,900), limite=1000, tarifas=tarifas)
    key = next(iter(refs))
    for bad in [{m:v for m,v in panel.items() if m != key}, panel | {key: ('otra', panel[key][1])},
                panel | {key: ('nan-privada:prueba-v1', ('1','1','1'))}]:
        with check.assertRaises(PermissionError):
            ac.acreditar(owner, saldo, evidencia(bad), 1000, now=201, referencias=refs)
        check.assertIsNone(precios_nan.referencia(key, 100, 900, version='nan-privada:prueba-v1'))
    for change in [dict(periodo=(101,900)), dict(limite=999)]:
        with check.assertRaises(PermissionError):
            ac.acreditar(owner, saldo, evidencia(panel) | change, 1000, now=201, referencias=refs)
    invalidas = refs | {key: ('sin-namespace', refs[key][1])}
    with check.assertRaises(PermissionError):
        ac.acreditar(owner, saldo, evidencia(panel | {key: ('sin-namespace', panel[key][1])}),
                     1000, now=201, referencias=invalidas)
    versions = ac.acreditar(owner, saldo, evidencia(panel), 1000, now=201, referencias=refs)
    check.assertEqual(set(versions), MODELOS)
    for m,v in versions.items():
        rate = precios_nan.referencia(m,100,900,version=v)['rate']
        check.assertEqual(catalogo.verified_prices({m:v}, 201,100,900,models=dict(Atlas=m,Nara=m)), {m:rate})
        check.assertEqual((rate['input'],rate['cache'],rate['output']), (refs[m][1] if m in refs else ac.PRECIOS[m]))
        check.assertIsNone(precios_nan.referencia(m,101,900,version=v))


if __name__ == '__main__':
    caso()
