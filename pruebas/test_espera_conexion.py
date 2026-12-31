from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as N
import unittest
from unittest.mock import Mock, patch

from pruebas.test_sesion_portal_nan import Solicitud as _Solicitud
from servidor.agentes import sesion_portal_nan as motor


class Espera(unittest.TestCase):
    def test_modelo_rechazado_espera_otro_post(self):
        t = datetime.now(UTC)
        user = N(is_active=True, is_superuser=True)
        fila = N(owner=user, project_id='p', state='pending', requested_at=t,
                 individual={}, models={}, session_budget=True)
        servicio = N(titular=lambda: 1, modelos=Mock(return_value={'Nara': 'otro'}))
        control = N(parar=lambda: False)
        esperas = []

        def esperar(_):
            esperas.append((fila.state, fila.error_code))
            if len(esperas) == 1:
                fila.requested_at += timedelta(seconds=1)
                fila.state = 'pending'

        with (patch.object(motor.conexion, '_servicios', return_value=servicio),
              patch.object(motor, 'sleep', esperar)):
            motor.consumir(N(proyecto='p'), user, _Solicitud.Filas(fila), t-timedelta(seconds=1),
                           lambda: len(esperas) == 2, lambda: fila.requested_at, control)
        self.assertEqual(esperas, [('error', 'connection_models')]*2)
        self.assertEqual(servicio.modelos.call_count, 2)
