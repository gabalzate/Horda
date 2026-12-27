"""I12. Resultados separados de la consola, Django interno, bytes HTTP y TCP real."""

import errno
from importlib.util import find_spec
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


@unittest.skipUnless(find_spec("django"), "Falta Django")
class LocalParityTests(unittest.TestCase):
    def run_case(self, mode):
        with TemporaryDirectory(prefix="paridad-salas-") as root:
            result = subprocess.run(
                [sys.executable, "-B", "-W", "error", "-m", "pruebas.paridad_local_case", root, mode],
                cwd=Path(__file__).resolve().parents[1], env={"PATH": os.defpath, "TMPDIR": root},
                capture_output=True, text=True, timeout=45,
            )
        if mode == "http" and result.returncode == 77 and not result.stderr:
            self.assertIn("Permiso de socket TCP denegado en 127.0.0.1", result.stdout)
            self.skipTest(result.stdout.strip())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return result.stdout.strip()

    def test_reservation_cli(self):
        self.assertEqual(self.run_case("cli"), "Consola · P2 · mcp-stdio y rest-django · seguimiento tras el cierre")

    def test_reservation_errors(self):
        self.assertEqual(self.run_case("errors"),
                         "P2 · O05 por MCP y REST interno · 4 rechazos ES/EN · 2 cortes sin reenvío")

    def check_transport(self, mode, label):
        self.assertEqual(self.run_case(mode), f"P2 · MCP por tuberías y {label} · 18 operaciones · "
                         "7 rechazos ES/EN · 3 reintentos · 1 reserva")

    def test_django_client(self):
        self.check_transport("django", "REST interno de Django")

    def test_http_memory(self):
        self.check_transport("memory", "HTTP en memoria")

    @unittest.skipIf(os.environ.get("LA_HORDA_SIN_RED") == "1", "HTTP local desactivado para este ensayo sin red")
    def test_http_loopback(self):
        self.check_transport("http", "HTTP por TCP en 127.0.0.1")

    def test_socket_permissions(self):
        from pruebas.paridad_local_case import listen

        for code in (errno.EACCES, errno.EPERM, errno.EADDRINUSE, errno.EIO):
            with self.subTest(code=code), patch("pruebas.paridad_local_case.LocalServer",
                                               side_effect=OSError(code, "simulado")) as create:
                if code in (errno.EACCES, errno.EPERM):
                    with self.assertRaisesRegex(unittest.SkipTest, "Permiso de socket TCP denegado"):
                        listen()
                else:
                    with self.assertRaises(OSError):
                        listen()
                self.assertEqual(create.call_args.args[0], ("127.0.0.1", 0))
