"""Selección de sesión sin proveedor ni base persistente."""
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch


class SeleccionSesion(unittest.TestCase):
    def test_contrato(self):
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m', 'pruebas.test_activacion_sesion'], check=True)


def comprobar():
    self = unittest.TestCase()
    import django
    from django.conf import settings
    if not settings.configured:
        settings.configure(INSTALLED_APPS=['django.contrib.auth', 'django.contrib.contenttypes',
                                           'servidor.telemetria', 'servidor.conocimiento', 'servidor.integridad',
                                           'servidor.administracion', 'servidor.investigacion', 'servidor.agentes'])
        django.setup()
    from servidor.administracion import plan_real as p
    project = SimpleNamespace(pk='P', root=SimpleNamespace(project_id='P', author_id='admin-1'))
    names = ('Atlas', 'Nara', 'Vega', 'Lira', 'Iris')
    rows = {n: dict(model='deepseek-v4-flash', effort='', tokens=11) for n in reversed(names)}
    with patch.object(p.FounderPlan.objects, 'filter') as query:
        query.return_value.only.return_value.first.return_value = SimpleNamespace(plan=rows)
        self.assertEqual(tuple(p.plan_proyecto(project, {})), names[:2])
        self.assertEqual(tuple(p.plan_sesion(project)), names)
        rows['Iris']['tokens'] = True
        with self.assertRaisesRegex(ValueError, 'founder_plan_invalid'):
            p.plan_sesion(project)

    from django.http import QueryDict
    from servidor.administracion import activacion_real as a
    post = QueryDict('intention_id=' + 'a' * 32 + '&cost_consent=tokens-v2&session_budget=1')
    with patch.object(a, '_solicitud', return_value={}), self.assertRaisesRegex(a.NotAuthorized, 'request_conflict'):
        a.iniciar('P', user=None, event_id='P1', target_version='V1', estimated_tokens=1, margin=0,
                  allow_children=False, estimated_minutes=1, request=SimpleNamespace(POST=post), cost_consent='tokens-v2')


if __name__ == '__main__':
    comprobar()
