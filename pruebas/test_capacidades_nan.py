import json
import os
import unittest
from unittest.mock import patch
from dataclasses import FrozenInstanceError

from herramientas import capacidades_nan as api


class Capacidades(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.key = self.enterContext(patch.object(api, 'credencial', return_value='ficticia'))
        self.conn = self.enterContext(patch.object(api, 'HTTPSConnection'))
        self.client = self.conn.return_value
        self.r = self.client.getresponse.return_value
        self.r.status, self.r.length = 200, 0
        self.row = dict(id='qwen4-max', mode='chat', context_window=10, max_input_tokens=8,
                        max_output_tokens=4, supports_reasoning=True, reasoning_effort_levels=['high'],
                        supports_none_reasoning_effort=True, max_tokens_semantics='total')

    def consultar(self, *rows):
        self.r.read.return_value = json.dumps({'data': rows}).encode()
        return api.consultar()

    def test_seleccion_explicita(self):
        from servidor.administracion.modelos_plan import MODELS
        filas = [dict(self.row, id=model) for model in MODELS]
        self.r.read.return_value = json.dumps({'data': filas}).encode()
        for model in MODELS:
            caps = api.consultar(models=iter([model]))
            self.assertEqual(list(caps), [model])
            caps[model].exigir('high', 4, 6)
            for args in [('max', 4, 6), ('high', 4, 7), ('high', 5, 0)]:
                with self.assertRaises(PermissionError):
                    caps[model].exigir(*args)
        for filas in [[], [dict(self.row, id='gemma4', mode='audio')],
                      [dict(self.row, id='gemma4', max_tokens_semantics='visible_answer')]]:
            self.r.read.return_value = json.dumps({'data': filas}).encode()
            with self.assertRaises(PermissionError):
                api.consultar(models=['gemma4'])

    def test_exactos_y_limites(self):
        caps = self.consultar(self.row, dict(self.row, id='deepseek-v4-flash'), {'id':'otro'})
        self.assertEqual(set(caps), {'qwen4-max', 'deepseek-v4-flash'})
        self.assertEqual(self.conn.call_args.args, ('api.nan.builders',))
        self.client.request.assert_called_once_with('GET', '/v1/models', headers={'Authorization':'Bearer ficticia'})
        c = caps['qwen4-max']
        with self.assertRaises(FrozenInstanceError):
            c.mode = 'x'
        for effort in (None, 'none', 'high'):
            c.exigir(effort, 4, 6)
        for args in [('low', 1, 1), ('high', 4, 7), (None, 1, 9), (None, 5, 1), (None, True, 1)]:
            with self.assertRaises(PermissionError):
                c.exigir(*args)

    def test_datos_invalidos(self):
        for rows in [(self.row, self.row), ({},), *[(dict(self.row, **{k:v}),) for k,v in
                [('mode','audio'), ('context_window',True), ('max_output_tokens',0),
                 ('supports_reasoning',1), ('reasoning_effort_levels','high'),
                 ('max_tokens_semantics','visible_answer'), ('max_tokens_semantics','privado')]]]:
            with self.assertRaises(PermissionError):
                self.consultar(*rows)
        for k in self.row:
            with self.assertRaises(PermissionError):
                self.consultar({a:b for a,b in self.row.items() if a != k})

    def test_diagnosticos_privados(self):
        secreto = 'contenido-ficticio-no-publicable'
        for motivo in ('Credencial no disponible', 'Fallo HTTPS', 'Rechazo HTTP',
                       'Catálogo no válido', 'Falta mode en qwen4-max',
                       'Semántica de max_tokens no admitida en qwen4-max'):
            with self.subTest(motivo=motivo):
                fila = self.row.copy()
                self.key.side_effect = ValueError(secreto) if motivo.startswith('Credencial') else None
                self.client.request.side_effect = OSError(secreto) if motivo == 'Fallo HTTPS' else None
                self.r.status = 403 if motivo == 'Rechazo HTTP' else 200
                if motivo.startswith('Falta'):
                    del fila['mode']
                if motivo.startswith('Semántica'):
                    fila['max_tokens_semantics'] = secreto
                with self.assertRaises(PermissionError) as error:
                    if motivo == 'Catálogo no válido':
                        self.r.read.return_value = secreto.encode()
                        api.consultar()
                    else:
                        self.consultar(fila)
                self.assertEqual(getattr(error.exception, 'motivo', None), motivo)
                self.assertEqual(str(error.exception), motivo)
                self.assertIsNone(error.exception.__context__)

    def test_esfuerzo_no_admitido(self):
        c = self.consultar(dict(self.row, supports_reasoning=False, supports_none_reasoning_effort=False))['qwen4-max']
        for e in ('high','none'):
            with self.assertRaises(PermissionError):
                c.exigir(e, 1, 1)

    def test_sin_red(self):
        for flag in ('LA_HORDA_SIN_RED','LA_HORDA_SOLO_FICTICIOS'):
            with patch.dict(os.environ, {flag:'1'}), self.assertRaises(PermissionError):
                api.consultar()
        self.conn.assert_not_called()
        self.key.assert_not_called()

    def test_redireccion(self):
        self.r.status = 307
        with self.assertRaises(PermissionError):
            api.consultar()
        self.r.read.assert_not_called()
        self.client.close.assert_called_once()
