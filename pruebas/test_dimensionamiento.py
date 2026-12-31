import unittest
from unittest.mock import patch

from servidor.agentes import dimensionamiento as d


class Dimensionamiento(unittest.TestCase):
    def test_seleccion_y_diagnostico(self):
        import subprocess
        import sys
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m', 'pruebas.test_dimensionamiento'], check=True)

    def test_limites(self):
        turno = dict(estimated_tokens=30240, margin=3360)
        with patch.object(d, 'entrada', return_value=32487) as medir:
            self.assertEqual(d.limites(turno, {}, None), (30240, 3360))
            self.assertEqual(d.limites(turno, {}, dict(modo='manual', total=40000)), (36000, 4000))
            medir.assert_not_called()
            self.assertEqual(d.limites(turno, {}, dict(modo='automatico', total=None)), (36583, 3659))
            self.assertEqual(d.limites(dict(turno, effort='none'), {}, dict(modo='automatico', total=None)), (36583, 3659))
            self.assertEqual(d.limites(dict(turno, effort='high'), {}, dict(modo='automatico', total=None)), (40679, 4068))


def seleccion():
    from contextlib import nullcontext
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from types import SimpleNamespace
    from pruebas.test_portal_investigacion import _configurar
    from pruebas.test_critica_extensa import contexto
    with TemporaryDirectory() as tmp:
        _configurar(Path(tmp))
        from servidor.agentes import investigacion_real as ir, presupuesto_real, presupuesto_sesion
        p = SimpleNamespace(pk='p', settings_snapshot={'deliberation': {'participation_threshold': 0}})
        graph = SimpleNamespace(cut=188)
        scope = dict(task_id='t', identities={'Nara': 'n'})
        node = dict(event_id='e', decision=None)
        turn = dict(agent_id='n', model='m', phase='criticar', request_id='id', execution_id='x',
                    estimated_tokens=30240, margin=3360)
        branch = ir._Rama(node, scope, (), 999)
        step = ir._Paso(scope, (), turn, contexto())
        with (patch.object(ir, 'project_state', return_value='active'), patch.object(ir, 'availability'),
              patch.object(ir, '_recorrer', return_value=[branch]), patch.object(ir, '_ronda', return_value=step),
              patch.object(ir, '_bloquear', return_value=nullcontext(p)), patch.object(ir, 'snapshot', return_value=graph),
              patch.object(presupuesto_real, '_titular'), patch.object(presupuesto_sesion, 'resumen', return_value=None),
              patch.object(ir, '_politica', return_value=None) as politica):
            check = unittest.TestCase()
            check.assertEqual(ir.diagnostico(p, None), dict(estado='bloqueada', agente='Nara', fase='criticar',
                motivo='entrada', entrada=32487, prevision=30240, margen=3360, salida=0, corte=188))
            politica.return_value = dict(modo='automatico', total=None)
            check.assertEqual(ir._elegir(p, graph, None).turn, dict(turn, estimated_tokens=36583, margin=3659))
            check.assertEqual(ir.diagnostico(p, None)['estado'], 'deliberando')


if __name__ == '__main__':
    seleccion()
