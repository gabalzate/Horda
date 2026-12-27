"""I28 · Enlaces del recorrido y separación de los visores sin procesos de navegador."""

from importlib.util import find_spec
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


@unittest.skipUnless(find_spec("django"), "Falta Django")
class TourTests(unittest.TestCase):
    def setUp(self):
        from pruebas.visor_octava import Stop

        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

        def stop(number, title, path, body):
            pages = {lang: (f'<!doctype html><html lang="{lang}"><head></head><body>'
                            f'<main id="contenido">{body}</main></body></html>') for lang in ("es", "en")}
            return Stop(number, path, "contenido", (title, title), pages)

        self.stops = {
            "01": stop(1, "Portada", "/", '<a href="/p/sala/?corte=7#contenido">Sala</a>'
                       '<a href="/p/sala/?corte=9">Otra versión</a>'
                       '<a href="/gestion/p/sala/">Control</a><a href="https://campus.example.org/">Documento</a>'),
            "02": stop(2, "Sala", "/p/sala/?corte=7", '<a href="/">Portada</a>'),
            "18": stop(18, "Panel", "/", '<a href="/gestion/p/sala/">Control</a>'),
            "24": stop(24, "Solicitud", "/gestion/p/sala/", '<form action="#contenido" method="post">'
                       '<input type="hidden" name="help_notice" value="aviso-ficticio">'
                       '<button formaction="/gestion/p/sala/#aviso">Confirmar</button></form><p>Detalle reservado</p>'),
        }

    def test_local_links_respect_role_and_cut(self):
        from pruebas.visor_octava import export

        public, private = export(self.root, self.stops, "ambos")
        self.assertEqual([p.parent.name for p in (public, private)], ["lectura", "administracion"])
        for code in ("es", "en"):
            home = (public.parent / f"01-{code}.html").read_text()
            self.assertIn(f'href="02-{code}.html#contenido">Sala</a>', home)
            self.assertNotIn("campus.example.org", home)
            self.assertNotIn("corte=9", home)
            self.assertNotIn('href="24-', home)
            self.assertIn('aria-disabled="true">Otra versión', home)
            case = (private.parent / f"24-{code}.html").read_text()
            self.assertIn("Detalle reservado", case)
            self.assertNotIn("aviso-ficticio", case)
            self.assertNotIn("formaction", case)
            self.assertIn("<button disabled", case)
        for file in public.parent.iterdir():
            self.assertNotIn("Detalle reservado", file.read_text())
        for file in private.parent.iterdir():
            self.assertNotIn('href="01-', file.read_text())

    def test_homonymous_cut_returns_to_correct_synthesis(self):
        from pruebas.visor_octava import Stop, export

        def stop(number, path, anchor, links=""):
            pages = {lang: (f'<!doctype html><html lang="{lang}"><head></head><body>'
                            f'<main id="contenido">{links}<section id="{anchor}">{path}</section></main>'
                            '</body></html>') for lang in ("es", "en")}
            return Stop(number, path, anchor, ("Debate", "Debate"), pages)

        # export ordena por código. Alternar los códigos invierte también el orden efectivo.
        for first, second in ((7, 8), (8, 7)):
            stops = {}
            for code, project in (("a", first), ("b", second)):
                cut = f"/p/{project}/?corte=5"
                stops["03" + code] = stop(3, cut, "canal")
                stops["03" + code + "s"] = stop(3, cut, "sintesis-debate")
                stops["04" + code] = stop(4, f"/p/{project}/fuentes/9/", "original",
                                          f'<a href="{cut}#sintesis-debate">Volver</a>'
                                          '<a href="/p/9/?corte=5#sintesis-debate">Fuera</a>')
            folder = self.root / str(first)
            folder.mkdir()
            public, = export(folder, stops, "lectura")
            for code, project in (("a", first), ("b", second)):
                for lang in ("es", "en"):
                    page = (public.parent / f"04{code}-{lang}.html").read_text()
                    target = f"03{code}s-{lang}.html"
                    self.assertIn(f'href="{target}#sintesis-debate">Volver</a>', page)
                    self.assertIn('aria-disabled="true">Fuera', page)
                    self.assertIn(f'id="sintesis-debate">/p/{project}/?corte=5', (public.parent / target).read_text())

    def test_incomplete_destination_and_short_index(self):
        from pruebas import visor_octava as visor

        original = visor.copy_page

        def empty(stops, key, *args):
            page = original(stops, key, *args)
            if key == "02":
                return page.replace('<a href="01-es.html">Portada</a>', "")
            return page

        with patch.object(visor, "copy_page", empty), self.assertRaisesRegex(AssertionError, "02-es"):
            visor.export(self.root, self.stops, "lectura")
        index = visor.index
        with patch.object(visor, "index", lambda stops, *args: index({"01": stops["01"]}, *args)):
            with self.assertRaisesRegex(AssertionError, "index-en"):
                visor.export(self.root, self.stops, "lectura")
        self.assertFalse((self.root / "lectura").exists())

    def test_partial_write_precedes_both_indices(self):
        from pruebas.visor_octava import export

        original = Path.open

        def opening(path, mode="r", **kwargs):
            handle = original(path, mode, **kwargs)
            if mode == "x" and path.name == "02-es.html":
                write = handle.write
                handle.write = lambda text: write(text[:len(text) // 2])
            return handle

        with patch.object(Path, "open", opening), self.assertRaisesRegex(AssertionError, "Copia incompleta de 02-es"):
            export(self.root, self.stops, "lectura")
        self.assertFalse(list((self.root / "lectura").glob("index*.html")))

    def test_existing_directory_is_untouched(self):
        from pruebas.visor_octava import export

        folder = self.root / "lectura"
        folder.mkdir()
        original = folder / "index.html"
        original.write_text("Séptima jornada")
        with self.assertRaises(FileExistsError):
            export(self.root, self.stops, "lectura")
        self.assertEqual(list(folder.iterdir()), [original])
        self.assertEqual(original.read_text(), "Séptima jornada")

    def test_missing_fragment_and_external_url_are_rejected(self):
        from pruebas.visor_octava import verify

        for target in ("otra.html", "#ausente", "//campus.example.org/"):
            with self.subTest(target=target), self.assertRaises(AssertionError):
                verify({"index.html": f'<html><body><a href="{target}">Destino</a></body></html>'})

    def test_enabled_controls_are_rejected(self):
        from pruebas.visor_octava import verify

        for control in ('<input name="motivo">', '<textarea></textarea>', '<button>Enviar</button>',
                        '<button type="button">Confirmar</button>',
                        '<button popovertarget="aviso">Ver</button>',
                        '<button type="submit" popovertarget="aviso">Confirmar</button>',
                        '<button type="button" popovertarget="aviso" formaction="/">Ver</button>'):
            with self.subTest(control=control), self.assertRaises(AssertionError):
                verify({"index.html": f"<html><body>{control}</body></html>"})
        verify({"index.html": '<html><body><form><button disabled>Confirmar</button>'
                              '<button type="button" popovertarget="aviso">Ver</button></form>'
                              '<div id="aviso" popover>Ensayo</div></body></html>'})

    def test_public_copies_reject_management_fields(self):
        from django.test.html import parse_html
        from pruebas.revision_octava import public_only
        from pruebas.visor_octava import verify

        pages = {"index.html": '<html><body><input name="ticket" disabled></body></html>'}
        with self.assertRaises(AssertionError):
            verify(pages)
        verify(pages, private=True)
        for field, path in (("formaction", "/gestion/p/sala/"), ("href", "/nueva"), ("action", "/gestion")):
            with self.subTest(field=field), self.assertRaises(AssertionError):
                public_only(parse_html(f'<main><button {field}="{path}">Enviar</button></main>'))

    def stage(self, name, role):
        process = subprocess.run(
            [sys.executable, "-B", "-W", "error", "-m", "pruebas.revision_octava",
             "--tramo", name, "--guardar", role],
            cwd=Path(__file__).resolve().parents[1], env={"PATH": os.defpath, "TMPDIR": str(self.root)},
            capture_output=True, text=True, timeout=40,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        folder, = self.root.iterdir()
        self.assertEqual(list(folder.iterdir()), [folder / role])
        index = folder / role / "index.html"
        self.assertIn(index.as_uri(), process.stdout)
        return process.stdout, index.parent

    def test_live_administration(self):
        output, folder = self.stage("gestion", "administracion")
        self.assertIn("12 destinos · 24 lecturas · 40 denegaciones HTTP 403", output)
        self.assertIn('href="26c-en.html#private-error"', (folder / "index-en.html").read_text())
        self.assertIn('href="26c-es.html#private-error"', (folder / "26c-en.html").read_text())
        self.assertNotIn("lectura/", (folder / "18-es.html").read_text())

    def test_live_research(self):
        output, folder = self.stage("investigacion", "lectura")
        self.assertIn("19 destinos · 38 lecturas · 0 denegaciones HTTP 403", output)
        for lang in ("es", "en"):
            for key in ("01b", "01c"):
                self.assertIn(f'href="{key}-{lang}.html#investigaciones"', (folder / f"01-{lang}.html").read_text())
                self.assertIn(f'href="01-{lang}.html#investigaciones"', (folder / f"{key}-{lang}.html").read_text())
        self.assertIn('href="08b-es.html#que-falta"', (folder / "index.html").read_text())
        self.assertIn('href="08b-en.html"', (folder / "07-en.html").read_text())
        self.assertIn('href="05-es.html"', (folder / "03-es.html").read_text())
