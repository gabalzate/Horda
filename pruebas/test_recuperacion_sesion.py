import unittest
from datetime import datetime, timezone
from types import SimpleNamespace


class PermisoRecuperacion(unittest.TestCase):
    def test_diagnostico_antes_de_presencia(self):
        import subprocess
        import sys
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m', 'pruebas.test_recuperacion_sesion'], check=True)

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


def comprobar(case):
    import os
    from tempfile import TemporaryDirectory, TemporaryFile
    from pathlib import Path
    from servidor.agentes import diagnostico_real as diag
    from unittest.mock import Mock, patch
    from servidor.agentes import conexion_real, recuperacion_sesion as motor
    from servidor.administracion.models import WebLaunchRequest
    fecha = datetime.now(timezone.utc)
    r = SimpleNamespace(pk=1, requested_at=fecha, models={}, individual={}, observed_period_start=1, observed_period_end=2)
    proyecto = SimpleNamespace(pk='proyecto-ficticio')
    with (TemporaryFile() as marker, TemporaryDirectory() as privado,
          patch.dict(os.environ, LA_HORDA_DIAGNOSTICOS=privado), patch.object(WebLaunchRequest.objects, 'filter') as filas):
        os.ftruncate(marker.fileno(), 2)
        os.utime(marker.fileno(), ns=(round(fecha.timestamp()*1_000_000)*1000, 0))
        for exception, code in ((ValueError, 'recovery_failed'), (PermissionError, 'recovery_denied')):
            with (patch.object(conexion_real, '_servicios', side_effect=exception('texto reservado')),
                  case.assertLogs(motor.__name__, level='WARNING') as log):
                case.assertFalse(motor.recuperar(Mock(), proyecto, lambda: False, solicitud=r,
                                                reservado=(None, marker.fileno())))
            case.assertEqual(log.output, [f'WARNING:{motor.__name__}:{code} etapa=servicios'])
            filas.return_value.filter.return_value.update.assert_called_with(state='error', error_code=code)
            clave = 'recuperacion:' + fecha.isoformat()
            case.assertEqual(diag.resumen(proyecto.pk, clave),
                             dict(stage='servicios', code=code, replay='sin_contenido'))
            case.assertEqual(diag.resumen('otro-proyecto', clave), {})
            archivo, = Path(privado).iterdir()
            case.assertNotIn('texto reservado', archivo.read_text())


if __name__ == '__main__':
    from pruebas.test_presupuesto_real import _libro_privado
    _libro_privado(comprobar)
