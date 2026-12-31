"""Contrato de la selección privada sobre la base aislada de P04."""
import unittest
from unittest.mock import patch
from pruebas import test_activacion_real as base


class PlanPermiso(base.ActivacionRealDjangoTest):
    def test_escenarios_en_hijo_con_base_privada(self):
        import os
        import subprocess
        import sys
        code = ('from pruebas.test_plan_permiso import casos, base; '
                'base._casos = casos; raise SystemExit(base._hijo())')
        env = dict(os.environ, LA_HORDA_SOLO_FICTICIOS='1', PYTHONDONTWRITEBYTECODE='1')
        proc = subprocess.run([sys.executable, '-B', '-c', code], cwd=base.RAIZ, env=env,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr[-4000:])


_fixture = base._casos


def casos():
    from servidor.administracion import activacion_real as real
    from servidor.administracion.models import FounderPlan
    from servidor.administracion.plan_real import modelos_proyecto

    class Seleccion(_fixture()):
        def test_plan(self):
            base_time = self.libro.now
            pair = base.PERFILES
            plan = {n: dict(model=pair.get(n, pair['Atlas']), effort='', tokens=40000)
                    for n in self.identidades}
            row = FounderPlan.objects.create(owner=self.titular, plan=plan)
            self.presencia()
            self.conectar()
            intention = self.preparar()
            plan['Atlas']['tokens'] += 1
            row.save()
            with self.assertRaisesRegex(PermissionError, 'intention_stale'):
                self.iniciar(intention)
            self.assertFalse(self.filas(real.PERMIT))
            self.autorizar()
            expected = {n: plan[n].copy() for n in pair}
            plan['Nara']['model'] = pair['Atlas']
            row.save()
            self.assertEqual(real.permiso(self.pid, self.p1, user=self.titular)['founder_plan'], expected)
            from servidor.agentes.ejecucion import alcance_real
            with patch('time.time', return_value=base_time):
                projected = alcance_real(self.project, real.snapshot(self.pid), self.p1, user=self.titular)
            self.assertEqual(projected['founder_plan'], expected)
            self.assertEqual(modelos_proyecto(self.pid), pair)
            row.plan = {}
            row.save()
            self.assertEqual(modelos_proyecto(self.pid), pair)
            row.plan = plan
            row.save()
            self.libro.project_profiles.clear()
            self.assertEqual(modelos_proyecto(self.pid), dict.fromkeys(pair, pair['Atlas']))
            row.plan = {}
            row.save()
            with self.assertRaises(ValueError):
                modelos_proyecto(self.pid)
    return Seleccion
