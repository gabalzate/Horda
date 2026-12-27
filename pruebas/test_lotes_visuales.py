"""Partición de las vistas 01–03 y cierre simulado del navegador."""

from argparse import ArgumentTypeError
from base64 import b64decode
from contextlib import redirect_stdout
from importlib.util import find_spec
from io import StringIO
import json
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pruebas.lotes_visuales import batch, subset


class VisualBatchTests(unittest.TestCase):
    def test_stable_partition(self):
        # El orden de generación y la llegada de otro ejemplo no mueven los existentes.
        names = ("Árbol", "Árbol paginado", "Ramas", "Mapa", "Red", "Lista")
        rows = [(name, lang) for name in names for lang in ("es", "en")]
        parts = [list(subset(rows, (part, 3), [])) for part in (1, 2, 3)]
        self.assertCountEqual([row for part in parts for row in part], rows)
        for index, part in enumerate(parts, 1):
            more = list(subset(reversed(rows + [("Otra", "en")]), (index, 3), []))
            self.assertCountEqual(part, [row for row in more if row[0] != "Otra"])
            for name, _ in part:
                self.assertIn((name, "es"), part)
                self.assertIn((name, "en"), part)
        self.assertIn(("Árbol", "en"), parts[1])

    def test_filters(self):
        views = [("Árbol",), ("Árbol paginado",), ("Red",), ("Ramas",)]
        self.assertEqual(list(subset(views, (1, 1), ["Árbol", "Red"])), views[:3])
        self.assertEqual(list(subset(views, batch("1/3"), ["Árbol"])), [views[1]])
        modes = [("es", "fuente"), ("es", "fuente-cerrada"), ("en", "fuente")]
        self.assertEqual(list(subset(modes, (1, 1), ["fuente"], modes=True)), modes[::2])

    def test_invalid_or_empty(self):
        for invalid in ("", "x/2", "0/3", "4/3", "1/0", "1", "2/3/4"):
            with self.subTest(invalid=invalid), self.assertRaises(ArgumentTypeError):
                batch(invalid)
        with self.assertRaisesRegex(SystemExit, "Inexistente"):
            list(subset([("Mapa",)], (1, 1), ["Mapa", "Inexistente"]))
        with self.assertRaisesRegex(SystemExit, "no contiene casos"):
            list(subset([("Mapa",)], (1, 3), []))


@unittest.skipUnless(find_spec("django"), "Falta Django para el lector de resultados")
class FirefoxClosureTests(unittest.TestCase):
    # PNG de un píxel para representar un fichero terminado por el navegador.
    PNG = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")

    def simulate(self, status, *, capture=PNG, results=2, error=None, inspect=None, parent=None, counts=(3, 3)):
        from pruebas.formularios_visual import MARK, firefox

        tests = {"vista/es": {"js": True}, "vista/en": {"js": False}}
        lines = [MARK + json.dumps(dict(id=name) if count is None else dict(id=name, count=count))
                 for name, count in zip(tests, counts, strict=True)]
        if error:
            lines[-1] = MARK + json.dumps(dict(id="vista/en", error=error))
        output = StringIO()
        with TemporaryDirectory(dir=parent) as directory:
            root = Path(directory)

            def finish(command, **kwargs):
                if inspect:
                    inspect(root, command, kwargs["env"])
                if capture is not None:
                    Path(command[command.index("--screenshot") + 1]).write_bytes(capture)
                return CompletedProcess(command, status, "\n".join(lines[:results]), "")

            with patch("pruebas.formularios_visual.subprocess.run", finish), redirect_stdout(output):
                firefox(root, root / "control.html", tests)
        return output.getvalue()

    def test_bounded_wait_and_profile_cleanup(self):
        roots = []

        def inspect(root, command, env):
            roots.append(root)
            self.assertEqual(command[:4], ["timeout", "--kill-after=2s", "20s", "firefox"])
            self.assertIn("--no-remote", command)
            profile = Path(command[command.index("--profile") + 1])
            self.assertEqual(profile, root / "firefox")
            self.assertTrue((profile / "user.js").is_file())
            for key, expected in (("HOME", root), ("TMPDIR", root), ("XDG_CACHE_HOME", root / "cache")):
                self.assertEqual(Path(env[key]).resolve(), expected.resolve(), key)
            # Un perfil de otra sesión puede compartir el prefijo del nuestro.
            sibling = root.with_name(root.name + "-otra")
            sibling.mkdir()
            (sibling / "lock").write_bytes(b"otra sesion")

        with TemporaryDirectory() as parent:
            self.simulate(124, inspect=inspect, parent=parent)
            root, = roots
            self.assertFalse(root.exists())
            self.assertEqual((root.with_name(root.name + "-otra") / "lock").read_bytes(), b"otra sesion")

    def test_local_policy_precedes_resources(self):
        from pruebas.formularios_visual import POLICY, public_page

        style = "<style>:focus-visible {outline: 2px solid}</style>"
        for head in ("<head>", '<head data-vista="06">', '<HEAD data-valor="a > b">'):
            html = f"<html>{head}<title>Ensayo</title>{style}</head><body></body></html>"
            response = SimpleNamespace(content=html.encode(), headers={"Content-Language": "es"})
            page = public_page(response, "es")
            self.assertEqual(page.count(POLICY), 1)
            self.assertIn(head + POLICY + "<title>", page)
        response.content = f"<html><body>{style}</body></html>".encode()
        with self.assertRaisesRegex(AssertionError, "cabecera"):
            public_page(response, "es")

    def test_timeout_after_complete_capture(self):
        report = self.simulate(124)
        self.assertIn("Se agotó la espera", report)
        for mode in ("JS", "sin JS"):
            self.assertIn(f"Firefox {mode} · 1 escenarios · 3 comprobaciones", report)
        with self.assertRaisesRegex(RuntimeError, "código 1$"):
            self.simulate(1)

    def test_interrupted_capture_contrasts_modes(self):
        for status in (0, 124):
            report = self.simulate(status, counts=(5, 2))
            with self.assertRaisesRegex(AssertionError, "captura local") as caught:
                self.simulate(status, counts=(5, 2), capture=self.PNG[:-1])
            for line in ("Firefox JS · 1 escenarios · 5 comprobaciones",
                         "Firefox sin JS · 1 escenarios · 2 comprobaciones"):
                self.assertIn(line, report)
                self.assertIn(line, str(caught.exception))
            with self.assertRaisesRegex(AssertionError, "captura local") as incomplete:
                self.simulate(status, counts=(5, None), capture=self.PNG[:-1])
            self.assertIn("sin JS · recuento inválido", str(incomplete.exception))
            with self.assertRaisesRegex(AssertionError, "recuento inválido"):
                self.simulate(status, counts=(True, 2))

    def test_timeout_with_incomplete_output_fails(self):
        with self.assertRaisesRegex(RuntimeError, "sin resultados"):
            self.simulate(124, results=0)
        with self.assertRaisesRegex(AssertionError, "falta respuesta"):
            self.simulate(124, results=1)
        with self.assertRaisesRegex(AssertionError, "captura local"):
            self.simulate(124, capture=None)

    def test_incomplete_capture_or_failed_scenario(self):
        for status in (0, 124):
            with self.subTest(status=status):
                for data in (b"", self.PNG[:-1], self.PNG[:-12], self.PNG[:41] + b"!" + self.PNG[42:]):
                    with self.assertRaisesRegex(AssertionError, "captura local"):
                        self.simulate(status, capture=data)
                with self.assertRaisesRegex(AssertionError, "falta respuesta"):
                    self.simulate(status, results=1)
                with self.assertRaisesRegex(AssertionError, "vista/en · error de ensayo"):
                    self.simulate(status, error="error de ensayo")
