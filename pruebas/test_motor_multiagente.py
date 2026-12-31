"""Contraste público de dos a cinco originales, sin llamadas a modelos."""
import unittest

from pruebas.test_deliberacion import BASE, original
from servidor.investigacion import motor


class Contraste(unittest.TestCase):
    def contexto(self, cantidad, **opciones):
        versiones = [dict(actor=f'agente-{n}', sequence=n, proposal=original())
                     for n in range(1, cantidad + 1)]
        debate = dict(opening=dict(sequence=10), proposals=versiones, comments=[])
        return motor.contexto_real(dict(BASE, text=BASE['question']), cut=10, debate=debate,
                                   critic='agente-2', **opciones)

    def test_cinco_originales_sin_autocritica(self):
        contexto = self.contexto(5, session_budget=True)
        self.assertEqual([p['sequence'] for p in contexto['proposals']], [1, 2, 3, 4, 5])
        self.assertEqual(contexto['own_sequence'], 2)
        aporte = dict(target=5, action='ampliar', reason='Contrastar zonas', evidence='Mapa ficticio')
        motor.validar_aporte('criticar', aporte, contexto, session_budget=True)
        for objetivo in (2, 6):
            with self.assertRaises(ValueError):
                motor.validar_aporte('criticar', dict(aporte, target=objetivo), contexto, session_budget=True)
        with self.assertRaises(ValueError):
            motor.validar_aporte('criticar', aporte, contexto)
        contexto['proposals'].append(contexto['proposals'][0])
        with self.assertRaises(ValueError):
            motor.validar_aporte('criticar', aporte, contexto, session_budget=True)

    def test_contrato_historico(self):
        self.assertEqual(len(self.contexto(2)['proposals']), 2)
        with self.assertRaises(ValueError):
            self.contexto(3)
        with self.assertRaises(ValueError):
            self.contexto(3, session_budget=1)
        with self.assertRaises(ValueError):
            self.contexto(1, session_budget=True)
