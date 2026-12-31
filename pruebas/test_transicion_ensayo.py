from types import SimpleNamespace
import unittest


class Semilla(unittest.TestCase):
    def test_solo_semilla_exacta_y_vencida(self):
        from servidor.agentes.transicion_ensayo import es_semilla
        modelos = dict(Atlas='deepseek-v4-flash', Nara='glm5.3-flash', Vega='qwen4-35b-a3b',
                       Lira='qwen4-35b-a3b', Iris='gemma4')
        data = dict(at=12, period_start=12, period_end=86412, daily_tokens=18000, individual={},
                    identities={p: 'ensayo-'+p for p in modelos}, models=modelos, included_micros=0,
                    included_only=True, credit_cap=140000000,
                    rates={m:dict(version='ensayo', input=0, output=0, cache=0) for m in modelos.values()})
        seed = SimpleNamespace(sequence=1, kind='connect', reason='Fondo ficticio de la jornada',
                               data=data, actor_id='admin-1')
        self.assertTrue(es_semilla(seed, 'admin-1', 86412))
        self.assertFalse(es_semilla(seed, 'admin-1', 86411))
        self.assertFalse(es_semilla(seed, 'admin-2', 86412))
        for key, value in dict(data, included_only=1, included_micros=False, extra=True).items():
            with self.subTest(key=key):
                seed.data = dict(data, **{key: value if key in ('included_only','included_micros','extra') else None})
                self.assertFalse(es_semilla(seed, 'admin-1', 86412))
        seed.data = data
        for key, value in [('sequence', 2), ('kind', 'presence'), ('reason', 'otro')]:
            with self.subTest(key=key):
                self.assertFalse(es_semilla(SimpleNamespace(**(vars(seed) | {key:value})), 'admin-1', 86412))
