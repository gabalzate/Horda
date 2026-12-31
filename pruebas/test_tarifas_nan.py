import unittest
from decimal import Decimal, Inexact, localcontext

from servidor.agentes.tarifas_nan import FECHA, FUENTE, coste, techo


class TarifasNaN(unittest.TestCase):
    def test_referencia(self):
        self.assertEqual(FECHA, '28-12-2026')
        self.assertEqual(FUENTE, 'https://nan.builders/model-guide')

    def test_precios_y_techo(self):
        for model, precios in [('deepseek-v4-flash', ('10.5', '0.21', '42')),
                               ('qwen4-max', ('70.65', '3.55', '212'))]:
            for i, precio in enumerate(precios):
                cantidades = [1000000 if i == j else 0 for j in range(3)]
                valor = coste(model, input_tokens=cantidades[0], cache_tokens=cantidades[1], output_tokens=cantidades[2])
                self.assertIsInstance(valor, Decimal)
                self.assertEqual(valor, Decimal(precio))
            self.assertEqual(techo(model, 1_000_000), Decimal(precios[2]))
            self.assertEqual(techo(model, 0), Decimal(0))

    def test_contexto_y_limite(self):
        n = 2**63 - 1
        with localcontext() as ctx:
            ctx.prec = 1
            ctx.Emax = 1
            ctx.traps[Inexact] = True
            self.assertEqual(coste('qwen4-max', input_tokens=n, cache_tokens=n, output_tokens=n),
                             Decimal(f'{n * 28620}e-8'))
            self.assertEqual(techo('qwen4-max', n), Decimal(f'{n * 212}e-6'))

    def test_rechazos(self):
        campos = dict(input_tokens=0, cache_tokens=0, output_tokens=0)
        for v, error in [(False, TypeError), (0.0, TypeError), ('0', TypeError),
                         (-1, ValueError), (2**63, ValueError)]:
            for campo in campos:
                with self.assertRaises(error):
                    coste('qwen4-max', **(campos | {campo: v}))
            with self.assertRaises(error):
                techo('qwen4-max', v)
        for model, error in [(1, TypeError), ('otro', ValueError)]:
            with self.assertRaises(error):
                techo(model, 0)
            with self.assertRaises(error):
                coste(model, **campos)
