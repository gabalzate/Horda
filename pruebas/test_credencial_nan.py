import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


class CredencialTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        entorno = patch.dict(os.environ, {'HOME': tmp.name, 'NAN_API_KEY': 'ignorada'}, clear=True)
        entorno.start()
        self.addCleanup(entorno.stop)
        from herramientas.credencial_nan import credencial
        self.leer = credencial
        self.dir = home / '.local/share/la-horda/privado'
        self.dir.mkdir(parents=True, mode=0o700)
        self.key = self.dir / 'nan.key'
        self.key.write_bytes(b'clave-ficticia')
        self.key.chmod(0o600)

    def rechazo(self):
        with self.assertRaises(PermissionError) as error:
            self.leer()
        self.assertEqual(str(error.exception), 'Credencial no disponible en el ejecutor')
        self.assertIsNone(error.exception.__context__)

    def test_bajo_demanda(self):
        self.assertEqual(self.leer(), 'clave-ficticia')
        self.key.write_bytes(b'!' * 4096)
        self.assertEqual(self.leer(), '!' * 4096)
        self.key.unlink()
        self.rechazo()

    def test_traza_sin_datos(self):
        self.key.write_bytes(b'ficticia\n')
        try:
            self.leer()
        except PermissionError as error:
            frame = error.__traceback__.tb_next.tb_frame
            self.assertNotIn(b'ficticia\n', tuple(frame.f_locals.values()))
        else:
            self.fail('Una clave con salto de línea no es válida')

    def test_contenidos(self):
        for valor in (b'', b'a b', b'a\n', b'\x00', b'\x7f', b'\xff', b'x' * 4097):
            with self.subTest(valor=valor[:2]):
                self.key.write_bytes(valor)
                self.rechazo()

    def test_permisos_y_propiedad(self):
        for ruta, modo, original in ((self.dir, 0o750, 0o700), (self.key, 0o640, 0o600)):
            ruta.chmod(modo)
            self.rechazo()
            ruta.chmod(original)
        with patch('os.geteuid', return_value=os.geteuid() + 1):
            self.rechazo()

    def test_enlaces_y_fifo(self):
        copia = self.dir / 'otra'
        os.link(self.key, copia)
        self.rechazo()
        self.key.unlink()
        self.key.symlink_to(copia)
        self.rechazo()
        self.key.unlink()
        os.mkfifo(self.key, 0o600)
        self.rechazo()

    def test_directorio_enlazado(self):
        padre = self.dir.parent
        destino = padre.with_name('alternativa')
        padre.rename(destino)
        padre.symlink_to(destino)
        self.rechazo()
