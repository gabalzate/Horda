"""Estado público de un permiso, con datos sintéticos aislados."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


class Estado(unittest.TestCase):
    def test_parcial(self):
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m', __name__], check=True)

    def comprobar(self, directory):
        from pruebas.portal_case import setup
        setup(directory)
        from django.template.loader import render_to_string
        from django.utils.timezone import now
        from servidor.agentes.models import FounderAttempt
        project = SimpleNamespace(pk='demo', settings_snapshot={'trial': {'simulated_agents': True}})
        permit = dict(execution_id='privado', estimated_tokens=40, margin=2, allow_children=False)
        ctx = dict(project=project, real=dict(permit=permit, active=True), csrf_token='ficticio')

        def render():
            return render_to_string('portal/estado_lanzamiento.html', ctx)

        def attempt(i, project_id='demo', execution_id='privado'):
            keys = {k: str(i) for k in ('run_id', 'request_id', 'reservation_id', 'task_id')}
            return FounderAttempt.objects.create(project_id=project_id, execution_id=execution_id, permission_sequence=1, **keys)

        attempt(1, project_id='otro'); attempt(2, execution_id='otro')
        with patch('kit.adaptadores.nan_fundadores.solo_ficticios', return_value=False):
            html = render()
            for value in ('Sin envíos: el proyecto está configurado para simulación.', '42 tokens', 'Solo P1', 'csrfmiddlewaretoken', 'name="execution_id" value="privado"', '#observatorio'):
                self.assertIn(value, html)
            self.assertEqual(html.count('privado'), 1)
            permit['cost_consent'] = 'tokens-v2'
            self.assertIn('sin intentos', render())
            del permit['cost_consent']
        self.assertIn('sin intentos', render())
        row = attempt(3)
        self.assertIn('Intentos registrados', render())
        row.state = 'incierto'; row.save()
        self.assertIn('resultado incierto', render())
        row.state = 'completado'; row.response_at = now(); row.save()
        self.assertIn('Respuesta registrada', render())
        row.reconciled_at = now(); row.save()
        self.assertIn('uso conciliado', render())
        permit['allow_children'] = True
        ctx['en'] = True
        self.assertIn('P1 and subquestions', render())
        self.assertIn('usage reconciled', render())


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        Estado().comprobar(Path(tmp))
