"""Céntimos de microcrédito en el libro local de La Horda."""
import subprocess
import sys
import unittest

from pruebas.test_presupuesto_real import _libro_privado, _con_historial


def _ejercicio(case, turno, config, tarifas, referencias, reloj):
    from servidor.agentes import fundadores as fondo, presupuesto_real as pr

    precios = {m: dict(p, scale=100) for m, p in tarifas.items()}
    fondo.connect(rates=precios, **config)
    def saldo():
        return fondo.summary(user="titular")
    inicial = saldo()
    with case.assertRaises(PermissionError):
        pr.reservar(turno, user="titular")
    case.assertEqual(saldo(), inicial)
    for (modelo, _), referencia in referencias.items():
        referencia['rate'] = precios[modelo]
    rid = pr.reservar(turno, user="titular")["reservation_id"]
    case.assertEqual(saldo()['reserved_micros'], 4)  # 110 × 3/100
    pr.conciliar(turno, reservation_id=rid, usage=dict(input_tokens=1, cache_tokens=1, output_tokens=1))
    final = saldo()
    case.assertEqual((final['reserved_micros'], final['spent_micros']), (0, 1))


class TarifaFraccionaria(unittest.TestCase):
    def test_libro(self):
        subprocess.run([sys.executable, '-B', '-c', 'from pruebas.test_tarifa_fraccionaria import '
                        '_libro_privado, _con_historial, _ejercicio; '
                        '_libro_privado(lambda c: _con_historial(c, _ejercicio))'], check=True, timeout=60)
