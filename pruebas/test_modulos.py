"""Carga local de los módulos acordados en la sección 26.1."""

from importlib import import_module
from importlib.util import find_spec
import subprocess
import sys
import unittest


SERVER_APPS = (
    "servidor.investigacion",
    "servidor.agentes",
    "servidor.conocimiento",
    "servidor.integridad",
    "servidor.telemetria",
    "servidor.administracion",
)


class ModuleTests(unittest.TestCase):
    def test_packages(self):
        for name in (*SERVER_APPS, "kit.nucleo", "kit.adaptadores"):
            with self.subTest(package=name):
                self.assertIsNotNone(import_module(name).__path__)

    @unittest.skipUnless(find_spec("django"), "Falta Django en el entorno local")
    def test_django_registry(self):
        # Los modelos requieren el registro global inicializado. Aislarlo
        # evita configurar Django para las demás pruebas de la suite.
        subprocess.run([sys.executable, "-B", "-c", """
import django, sys
from django.conf import settings
from django.apps import apps
settings.configure(INSTALLED_APPS=sys.argv[1:])
django.setup()
assert [app.name for app in apps.get_app_configs()] == sys.argv[1:]
""", *SERVER_APPS], check=True, timeout=15)
