import unittest
from unittest.mock import patch
from types import SimpleNamespace

from servidor.agentes import prueba_tokens as prueba


class Proveedor(unittest.TestCase):
    def test_gemma_sin_cargo_no_elimina_la_medicion_en_tokens(self):
        modelos = dict(prueba.MODELOS, Vega='gemma4', Lira='qwen4-35b-a3b', Iris='gemma4')
        self.assertTrue(prueba.modelos_validos(modelos))
        from unittest.mock import patch
        with patch.object(prueba, 'solicitud_vigente', return_value=True):
            importes = prueba.importes('p', modelos, 2, 1, 4)
            self.assertEqual(importes['gemma4'], dict(version=prueba.PREFIJO+'p', input=0, cache=0, output=0, scale=100))
            self.assertEqual(set(importes), set(modelos.values()))

    def test_seleccion(self):
        modelos = dict(prueba.MODELOS, Vega='qwen4-max', Lira='qwen4-35b-a3b', Iris='qwen4-max')
        self.assertTrue(prueba.modelos_validos(modelos))
        self.assertTrue(prueba.modelos_validos(prueba.MODELOS))
        for cambio in (dict(modelos, Iris='sin-referencia'), dict(modelos, Otro='qwen4-max'),
                       {'Nara': 'qwen4-max'}):
            self.assertFalse(prueba.modelos_validos(cambio))

    def test_importes_historicos_y_seleccion_compartida(self):
        with patch.object(prueba, 'solicitud_vigente', return_value=True):
            old = prueba.importes('p', prueba.MODELOS, 2, 1, 4)
            self.assertEqual(set(old), set(prueba.MODELOS.values()))
            self.assertEqual(old['qwen4-35b-a3b'], dict(version=prueba.PREFIJO+'p',
                             input=345, cache=17, output=2070, scale=100))
            models = dict.fromkeys(('Atlas', 'Nara', 'Lira'), 'qwen4-max')
            self.assertEqual(prueba.importes('p', models, 2, 1, 4),
                             {'qwen4-max': dict(version=prueba.PREFIJO+'p', input=7065,
                                               cache=355, output=21200, scale=100)})

    def test_marca_congelada(self):
        modelos = dict(prueba.MODELOS, Vega='qwen4-max')
        ids = {k: 'id-'+k for k in modelos}
        scope = dict(identities=ids, individual=dict.fromkeys(ids.values(), 15), models=modelos,
                     project_id='p', period_start=1, period_end=9, session_budget=True)
        row = SimpleNamespace(individual=dict.fromkeys(ids, 15), requested_at=2)
        with patch.object(prueba, '_solicitudes', return_value=(row,)) as consulta:
            self.assertEqual(prueba.fecha_lista(scope, 'u', 3), 2)
            self.assertIs(consulta.call_args.kwargs['session_budget'], True)
            del scope['session_budget']
            self.assertIsNone(prueba.fecha_lista(scope, 'u', 3))
