"""Contrato de chat con apertura local y medición ficticia."""
import json
import unittest
from unittest.mock import patch

from kit.adaptadores import nan_fundadores as nan
from kit.adaptadores.esquema_nan import EFFORTS, EsquemaNaN


class Sintetico(nan.AdaptadorPrivado):
    ficticio = local_only = True
    produccion = False


class EsquemaTest(unittest.TestCase):
    def setUp(self):
        self.p = nan.PeticionPrivada('qwen4-max', 'local', (('user', 'hola'),), 12, 0)
        self.choice = {'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': '{}'}}
        self.usage = {'prompt_tokens': 6, 'completion_tokens': 4, 'total_tokens': 10,
                      'prompt_tokens_details': {'cached_tokens': 2},
                      'completion_tokens_details': {'reasoning_tokens': 3}}
        self.raw = {'model': self.p.model, 'choices': [self.choice], 'usage': self.usage}
        self.medida = {'input_tokens': 4, 'cache_tokens': 2, 'output_tokens': 4}

    @patch.dict('os.environ', LA_HORDA_SOLO_FICTICIOS='1')
    def test_chat_catalogo_completo(self):
        from servidor.administracion.modelos_plan import MODELS
        self.assertEqual(len(set(MODELS)), 20)
        for model in MODELS:
            with self.subTest(model=model):
                mensajes = [dict(role='user', content='hola')]
                def abrir(http):
                    self.assertEqual(json.loads(http.cuerpo), dict(model=model, messages=mensajes,
                                     max_tokens=12, reasoning_effort='max', stream=False))
                    cuerpo = json.dumps(dict(self.raw, model=model)).encode()
                    return nan.RespuestaHttp(200, nan.DESTINO, cuerpo)
                doble = Sintetico(credencial=lambda: 'ficticia', abrir=abrir, esquema=EsquemaNaN())
                res = nan.completar(dict(model=model, messages=mensajes, max_tokens=12,
                                    effort='max', request_id='local'), transporte=doble)
                self.assertEqual((res['model'], res['usage']), (model, self.medida))

    def test_codificar(self):
        self.assertEqual(EFFORTS, ('none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'))
        for effort in (None, *EFFORTS):
            esperado = dict(model=self.p.model, messages=[dict(role='user', content='hola')],
                            max_tokens=12, stream=False)
            if effort is not None:
                esperado['reasoning_effort'] = effort
            self.assertEqual(json.loads(EsquemaNaN(effort).codificar(self.p)), esperado)
        with self.assertRaises(ValueError):
            EsquemaNaN('auto')

    @patch.dict('os.environ', LA_HORDA_SOLO_FICTICIOS='1')
    def test_adaptador_inyectado(self):
        def abrir(http):
            self.assertEqual(json.loads(http.cuerpo)['messages'], [dict(role='user', content='hola')])
            return nan.RespuestaHttp(200, nan.DESTINO, json.dumps(self.raw).encode())
        doble = Sintetico(credencial=lambda: 'ficticia', abrir=abrir, esquema=EsquemaNaN())
        p = dict(model=self.p.model, messages=[dict(role='user', content='hola')],
                 max_tokens=12, request_id='local')
        self.assertEqual(nan.completar(p, transporte=doble)['usage'], self.medida)
        self.choice['finish_reason'] = 'length'
        with self.assertRaises(nan.SalidaInvalida) as fallo:
            nan.completar(p, transporte=doble)
        self.assertEqual(fallo.exception.usage, self.medida)

    @patch.dict('os.environ', LA_HORDA_SOLO_FICTICIOS='1')
    def test_pensamiento_por_turno(self):
        recibidos = []

        def abrir(http):
            recibidos.append(json.loads(http.cuerpo).get('reasoning_effort'))
            return nan.RespuestaHttp(200, nan.DESTINO, json.dumps(self.raw).encode())

        doble = Sintetico(credencial=lambda: 'ficticia', abrir=abrir, esquema=EsquemaNaN())
        p = dict(model=self.p.model, messages=[dict(role='user', content='hola')],
                 max_tokens=12, request_id='local')
        for nivel in ('high', 'none'):
            self.assertEqual(nan.completar(dict(p, effort=nivel), transporte=doble)['usage'], self.medida)
        nan.completar(p, transporte=doble)
        for nivel in ('auto', '', None, True, []):
            with self.assertRaises(ValueError):
                nan.completar(dict(p, effort=nivel), transporte=doble)
        self.assertEqual(recibidos, ['high', 'none', None])
        from dataclasses import replace
        with self.assertRaises(ValueError):
            EsquemaNaN('none').codificar(replace(self.p, effort='high'))

    def test_rechazos(self):
        for obj, campo, valor in [(self.raw, 'model', 'otro'), (self.raw, 'choices', [self.choice]*2),
                (self.choice, 'finish_reason', 'tool_calls'), (self.choice['message'], 'role', 'user'),
                (self.choice['message'], 'tool_calls', []), (self.choice['message'], 'function_call', {}),
                (self.usage, 'prompt_tokens_details', {}), (self.usage, 'completion_tokens', True),
                (self.usage, 'prompt_tokens_details', {'cached_tokens': 7}),
                (self.usage, 'completion_tokens_details', {'reasoning_tokens': 5}),
                (self.usage, 'total_tokens', 9)]:
            with self.subTest(campo=campo), patch.dict(obj, {campo: valor}), self.assertRaises(ValueError):
                EsquemaNaN().normalizar(self.p, json.dumps(self.raw).encode())
        duplicado = json.dumps(self.raw).replace('"cached_tokens":', '"cached_tokens": 0, "cached_tokens":')
        with self.assertRaises(ValueError):
            EsquemaNaN().normalizar(self.p, duplicado.encode())
