import unittest

from servidor.agentes import continuacion_real as continuidad


class Continuidad(unittest.TestCase):
    def test_alternancia_y_original(self):
        pair = (('a', 'm1'), ('n', 'm2'))
        self.assertEqual(continuidad.siguiente(pair, [], None), pair[0])
        self.assertEqual(continuidad.siguiente(pair, [], 'a'), pair[1])
        self.assertEqual(continuidad.siguiente(pair, [('n', 4)], 'a'), pair[0])

    def test_feedback_sin_texto_privado(self):
        entry = dict(stage='parse', code='secreto', replay='privado')
        self.assertEqual(continuidad.correccion([{}]), '')
        note = continuidad.correccion([entry, entry])
        self.assertIn('repite', note)
        for private in entry.values():
            self.assertNotIn(private, note)

    def test_correccion_del_adaptador(self):
        entry = dict(stage='adaptador', code='json_invalido', replay='rechazado')
        self.assertIn('sin Markdown', continuidad.correccion([entry]))
        self.assertIn('breve', continuidad.correccion([dict(entry, code='truncada')]))
        self.assertEqual(continuidad.correccion([dict(stage='vigencia', code='permiso_vencido')]), '')

    def test_permiso_exacto(self):
        grant = dict(question_id='P1', cost_consent='tokens-v2', auto_retry=True)
        self.assertTrue(continuidad.automatica(grant))
        for change in ({'auto_retry': 1}, {'auto_retry': False}, {'cost_consent': 'tokens-v1'}, {'question_id': 'P2'}):
            self.assertFalse(continuidad.automatica(grant | change))
        self.assertFalse(continuidad.automatica(dict(retry_proposal=True)))
