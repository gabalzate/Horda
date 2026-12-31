"""Rearme explícito de una sesión ficticia tras fallar el consumidor."""
import os
from unittest.mock import patch

from pruebas.ensayo_recuperar_critica import Recuperacion
from pruebas.test_portal_investigacion import Formularios
from servidor.administracion.arranque_ejecutor import _rearmar
from servidor.administracion.models import WebLaunchRequest
from servidor.agentes import recuperacion_sesion as rec
from servidor.agentes.presupuesto_sesion import resumen


class Rearme(Recuperacion):
    reiniciado = False
    espera_real = False

    def comprobar(self, nuevos, actual, filas):
        if self.reiniciado and not self.espera_real:
            self.c.assertEqual(len(self.envios), 6)
            return
        super().comprobar(nuevos, actual, filas)
        if not self.reiniciado:
            raise RuntimeError('Caída ficticia tras conciliar la crítica')

    def reiniciar(self, directorio, fd, parada, paso):
        c, proyecto = self.c, self.proyecto
        fila = WebLaunchRequest.objects.get()
        saldo = resumen(proyecto, user=c.owner)
        c.assertEqual((fila.state, fila.error_code, saldo['estado']), ('error', 'recovery_failed', 'activa'))
        c.assertEqual(os.pread(fd, 3, 0), b'WR')
        with patch.dict(os.environ, LA_HORDA_NAN_DIRECTORIO=str(directorio)):
            formas = [f for u, f in Formularios(c.manage(proyecto)).forms
                      if u == c.url('start_executor', proyecto) and f.get('accion') == 'reanudar']
        c.assertEqual(len(formas), 1, 'Fundadores no ofrece el rearme explícito tras recovery_failed')
        fecha, ejecucion = formas[0]['requested_at'], formas[0]['execution_id']
        c.assertEqual((fecha, ejecucion), (fila.requested_at.isoformat(), saldo['ejecucion']))
        _rearmar(fd, c.owner, proyecto, fecha, ejecucion)
        c.assertEqual(resumen(proyecto, user=c.owner), saldo)
        self.reiniciado = True

        def esperar(segundos):
            paso(segundos)
            if not self.espera_real:
                c.assertEqual(len(self.envios), 6)
                self.espera_real = True

        with patch.object(rec, 'sleep', side_effect=esperar):
            return rec.recuperar(c.owner, proyecto, parada, reservado=(directorio, fd), esperado=(fecha, ejecucion))
