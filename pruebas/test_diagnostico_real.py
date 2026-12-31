import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import sys
import unittest
from unittest.mock import patch


def _escenario(caso):
    from django.db import connection
    from kit.adaptadores import nan_fundadores as nan
    from pruebas.test_investigacion_real import escenario
    from servidor.agentes import conexion_real

    lanzar = nan._lanzar
    def con_cierre(objetivo):
        def ejecutar():
            try:
                objetivo()
            finally:
                if connection.connection is not None:
                    connection.connection.close()
        lanzar(ejecutar)

    with patch.object(nan, '_lanzar', con_cierre), patch.object(conexion_real, 'modelos_proyecto',
            return_value={'Atlas': 'deepseek-v4-flash', 'Nara': 'qwen4-max'}):
        try:
            escenario(caso)
        finally:
            if connection.connection is not None:
                connection.connection.close()


class Diagnostico(unittest.TestCase):
    def _registro(self, caso):
        with TemporaryDirectory() as base:
            root = Path(base) / 'evidencia'
            env = {k: os.environ[k] for k in ('HOME', 'TMPDIR') if k in os.environ}
            env.update(LA_HORDA_DIAGNOSTICOS=str(root), LA_HORDA_SIN_RED='1', LA_HORDA_SOLO_FICTICIOS='1')
            subprocess.run([sys.executable, '-B', '-W', 'error', '-c',
                            f'from pruebas.test_diagnostico_real import _escenario; _escenario({caso!r})'],
                           env=env, check=True)
            file, = root.iterdir()
            return json.loads(file.read_text())

    def test_concilia_el_rechazo_medido_una_sola_vez(self):
        row = self._registro('texto')
        self.assertEqual((row['stage'], row['content']), ('interpretacion', '{'))
        self.assertEqual(row['adapter_code'], 'json_invalido')
        self.assertGreaterEqual(row['elapsed_ms'], 0)

    def test_transporte_medido_sin_contenido(self):
        row = self._registro('truncado')
        self.assertEqual((row['adapter_code'], row['content']), ('incompleta', None))
        self.assertNotIn('Truncamiento ficticio', json.dumps(row))

    def test_registro_purga_evidencia_caducada(self):
        from servidor.agentes import diagnostico_real as d
        with TemporaryDirectory() as base, patch.dict(os.environ, LA_HORDA_DIAGNOSTICOS=base):
            root = Path(base)
            d.registrar(1, 'viejo', 'acuse', 'proponer', None, {}, {}, 1)
            viejo, = root.iterdir()
            os.utime(viejo, (1, 1))
            d.registrar(1, 'nuevo', 'acuse', 'proponer', None, {}, {}, 1)
            self.assertFalse(viejo.exists())
            self.assertEqual(d.resumen(1, 'nuevo'), dict(stage='acuse', code='acuse_invalido', replay='sin_contenido'))

    def test_no_sigue_enlaces_ni_acepta_directorio_publico(self):
        from servidor.agentes import diagnostico_real as d
        with TemporaryDirectory() as base:
            root = Path(base) / 'privado'
            root.mkdir(mode=0o700)
            link = Path(base) / 'enlace'
            link.symlink_to(root)
            def registrar():
                d.registrar(2, 'abc', 'interpretacion', 'proponer', 'ficticio', {}, {}, 0)
            with patch.dict(os.environ, LA_HORDA_DIAGNOSTICOS=str(link / 'sub')):
                registrar()
                self.assertFalse((root / 'sub').exists())
            with patch.dict(os.environ, LA_HORDA_DIAGNOSTICOS=str(root)):
                root.chmod(0o755)
                registrar()
                self.assertEqual(list(root.iterdir()), [])
                root.chmod(0o700)
                registrar()
                file, = root.iterdir()
                original = Path(base) / 'original'
                file.rename(original)
                file.symlink_to(original)
                self.assertEqual(d.resumen(2, 'abc'), {})
                before = original.read_bytes()
                registrar()
                d.purgar()
                self.assertEqual(original.read_bytes(), before)
                self.assertTrue(file.is_symlink())

    def test_rechazo_privado_y_caducidad(self):
        from servidor.agentes import diagnostico_real as d
        with TemporaryDirectory() as base:
            root = Path(base) / 'evidencia'
            with patch.dict(os.environ, LA_HORDA_DIAGNOSTICOS=str(root)):
                d.registrar(2, 'abc', 'interpretacion', 'proponer', 'original ficticio', {}, {'output_tokens': 4}, 12)
                with patch('servidor.investigacion.deliberacion.interpretar', side_effect=ValueError('privado')) as check:
                    self.assertEqual(d.resumen(2, 'abc'), dict(stage='interpretacion', code='aporte_invalido', replay='rechazado'))
                    check.assert_called_once_with('proponer', 'original ficticio', contexto={})
                self.assertEqual(d.resumen(3, 'abc'), {})
                file, = root.iterdir()
                self.assertEqual((root.stat().st_mode & 0o777, file.stat().st_mode & 0o777), (0o700, 0o600))
                record = json.loads(file.read_text())
                self.assertEqual((record['usage'], record['elapsed_ms']), ({'output_tokens': 4}, 12))
                os.utime(file, (1, 1))
                self.assertEqual(d.resumen(2, 'abc'), {})
                d.purgar()
                self.assertEqual(list(root.iterdir()), [])
