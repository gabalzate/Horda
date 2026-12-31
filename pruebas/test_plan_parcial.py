"""Planes guardados y selección ejecutable en una base aislada."""
from pruebas import test_activacion_real as base
from pruebas import test_plan_permiso as permiso
import unittest
import subprocess
import sys


class PlanParcial(unittest.TestCase):
    def test_plan_parcial(self):
        code = ('from pruebas.test_plan_parcial import casos, base; '
                'base._casos = casos; raise SystemExit(base._hijo())')
        proc = subprocess.run([sys.executable, '-B', '-c', code], cwd=base.RAIZ,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr[-4000:])


def casos():
    from servidor.administracion.models import FounderPlan
    from servidor.administracion.plan_real import modelos_proyecto, plan_proyecto

    class Seleccion(permiso._fixture()):
        def test_coste_sin_referencia(self):
            from unittest.mock import patch
            from servidor.administracion.templatetags import coste_nan
            with patch.object(coste_nan, 'PERFILES', dict(Atlas='gemma4', Nara='qwen4-max')):
                self.assertEqual(coste_nan.coste_pareja(100, 1, False), 'Sin estimación')
                self.assertEqual(coste_nan.coste_pareja(100, 1, True), 'Estimate unavailable')

        def test_parcial(self):
            self.libro.project_profiles.clear()
            plan = {n: dict(model=m, effort='', tokens=1) for n, m in base.PERFILES.items()}
            row = FounderPlan.objects.create(owner=self.titular, plan=plan)
            self.assertEqual(modelos_proyecto(self.pid), base.PERFILES)
            plan['Vega'] = dict(plan['Atlas'], model='gemma4')
            row.save()
            self.assertEqual(modelos_proyecto(self.pid), base.PERFILES)
            plan['Atlas']['model'] = 'gemma4'
            row.save()
            self.assertEqual(plan_proyecto(self.project, base.PERFILES), {n: plan[n] for n in base.PERFILES})
            from servidor.administracion.modelos_plan import MODELS
            for atlas, nara in zip(MODELS, reversed(MODELS)):
                plan['Atlas']['model'], plan['Nara']['model'] = atlas, nara
                row.save()
                self.assertEqual(modelos_proyecto(self.pid), dict(Atlas=atlas, Nara=nara))
            self.libro.project_profiles[self.pid] = dict(project_id=self.pid, models=dict(Atlas='invalid', Nara=nara))
            self.assertEqual(modelos_proyecto(self.pid), {})
            self.libro.project_profiles.clear()
            for invalid in ({'Nara': plan['Nara']}, dict(plan, Otro=plan['Atlas']),
                            dict(plan, Vega=dict(plan['Vega'], model='desconocido')),
                            dict(plan, Vega=dict(plan['Vega'], tokens=True))):
                row.plan = invalid
                row.save()
                with self.assertRaisesRegex(ValueError, '^founder_plan_invalid$'):
                    modelos_proyecto(self.pid)
    return Seleccion
