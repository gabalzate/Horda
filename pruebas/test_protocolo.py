"""Ejecuta también los ejemplos de contrato con el conjunto local de La Horda."""

from pathlib import Path
import unittest


def load_tests(loader, tests, pattern):
    # Usar otro cargador conserva la raíz de descubrimiento de las demás pruebas.
    folder = Path(__file__).resolve().parents[1] / "docs" / "protocolo"
    suite = unittest.TestLoader().discover(str(folder), pattern="test_*.py")
    if not suite.countTestCases():
        raise RuntimeError("Faltan las pruebas de contrato de La Horda")
    tests.addTests(suite)
    return tests
