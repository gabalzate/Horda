"""Reproducción de la primera crítica con cinco originales ficticios."""
from contextlib import nullcontext
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from pruebas.test_deliberacion import abierto, original, d


def contexto():
    proposals = []
    for i, cantidad in enumerate((2, 4, 5, 2, 2), 1):
        branches = [dict(text=f'¿Cómo cambia el caso {i}.{j}?', contribution='Delimita la zona.')
                    for j in range(cantidad)]
        proposals.append(dict(sequence=i, proposal=original(branches=branches)))
    ctx = abierto(proposals=proposals, own_sequence=2)
    # Ajustar la longitud del sobre sin incluir originales de la instancia.
    size = len(json.dumps(d.criticar(ctx), ensure_ascii=True).encode())
    for j in range((32487 - size) // 465):
        proposals[j % 5]['proposal']['assumptions'].append(str(j) + 'a' * 450)
    for i in range(5):
        n = 32487 - len(json.dumps(d.criticar(ctx), ensure_ascii=True).encode())
        if n == 0:
            return ctx
        assert n > 0
        if n < 500:
            proposals[-1]['proposal']['assumptions'][-1] += 'a' * n
        else:
            proposals[i % 5]['proposal']['assumptions'].append('x' + str(i) + 'a' * 450)
    raise AssertionError('Sobre no ajustado')


class CriticaExtensa(unittest.TestCase):
    def test_sin_reserva_ni_envio(self):
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m', 'pruebas.test_critica_extensa'], check=True)

    def ejecutar(self):
        from pruebas.test_portal_investigacion import _configurar
        with tempfile.TemporaryDirectory() as tmp:
            _configurar(Path(tmp))
            from servidor.agentes import investigacion_real as ir, presupuesto_real as budget
            ctx = contexto()
            self.assertEqual(sum(len(p['proposal']['branches']) for p in ctx['proposals']), 15)
            turn = dict(phase='criticar', estimated_tokens=30240, margin=3360, agent_id='nara',
                        model='qwen4-35b-a3b', request_id='real-' + 'a'*64)
            step = ir._Paso({}, (), turn, ctx)
            with self.assertRaisesRegex(ValueError, 'La previsión no cubre la entrada y la respuesta'):
                ir.turno_fundador.peticion_real(turn, ctx)
            transporte = Mock()
            with (patch.object(ir, '_titular'), patch.object(ir, 'snapshot'),
                  patch.object(ir, '_bloquear', return_value=nullcontext(SimpleNamespace(pk='p'))),
                  patch.object(ir, '_elegir', return_value=step),
                  patch.object(ir.turno_fundador, 'comprobar_transporte'),
                  patch.object(budget, 'comprobar', return_value=dict(ready=True, reason='')),
                  patch.object(budget, '_reservar') as reservar, patch.object(budget, 'conciliar') as cobrar):
                result = ir.paso('p', user=Mock(), transporte=transporte)
                self.assertEqual(result['state'], 'blocked')
                reservar.assert_not_called()
                cobrar.assert_not_called()
                self.assertEqual(transporte.mock_calls, [])


if __name__ == '__main__':
    CriticaExtensa().ejecutar()
