import unittest
from datetime import datetime, timezone
from types import SimpleNamespace


class PermisoRecuperacion(unittest.TestCase):
    def test_solo_solicitud_y_ejecucion_exactas(self):
        from servidor.agentes.recuperacion_sesion import ejecucion
        r = SimpleNamespace(requested_at=datetime.now(timezone.utc), models={'Atlas': 'm', 'Nara': 'm'},
                            individual={'Atlas': 5, 'Nara': 8}, observed_period_start=1, observed_period_end=4)
        grant = dict(session_budget=True, cost_consent='tokens-v2', execution_id='x',
                     identities={'Atlas': 'a', 'Nara': 'n'}, individual={'a': 5, 'n': 8},
                     requested_at=r.requested_at.isoformat(), models=r.models, period_start=1, period_end=4)
        self.assertEqual(ejecucion(r, grant, 2), 'x')
        for cambio in [dict(session_budget=False), dict(requested_at='otro'), dict(models={}),
                       dict(individual={'n': 5, 'a': 8}), dict(period_end=5), dict(cost_consent='tokens-v1'), dict(execution_id='')]:
            with self.subTest(cambio=cambio), self.assertRaises(PermissionError):
                ejecucion(r, grant | cambio, 2)
        with self.assertRaises(PermissionError):
            ejecucion(r, grant, 4)
