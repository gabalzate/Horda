"""Solicitud del portal sin ejecutor ni fondo, con base desechable."""
from datetime import timedelta
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


class Solicitud(unittest.TestCase):
    def test_seleccion(self):
        with tempfile.TemporaryDirectory() as db:
            subprocess.run([sys.executable, '-B', '-m', 'pruebas.test_solicitud_conexion', db],
                           cwd=Path(__file__).resolve().parents[1], check=True,
                           env={k: v for k, v in os.environ.items() if k in ('PATH', 'LANG', 'LC_ALL')})


def caso(directory):
    from pruebas.portal_case import setup, administrator, submit, activation_tab, check
    setup(directory)
    from django.contrib.auth import get_user_model
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from servidor.administracion.proyectos import activate
    browser, owner = administrator()
    other = get_user_model().objects.create_superuser(username='otro')
    a, b, c = [activate(user=user, question='¿Qué comparar?', context=place).pk
               for user, place in [(owner, 'Sauces'), (owner, 'Pinos'), (other, 'Acacias')]]
    def page(pk):
        return f'/gestion/p/{pk}/fundadores/'
    def url(pk):
        return page(pk) + 'solicitud-conexion/'
    for lang, label in [('en', 'Request connection'), ('es', 'Solicitar conexión')]:
        html = activation_tab(browser, lang).get(page(a)).content.decode()
        check.assertIn(label, html)
        check.assertIn(url(a), html)
    from servidor.administracion.solicitud_conexion import solicitud_vigente
    check.assertIsNone(solicitud_vigente(owner))
    for pk in (a, b):
        with CaptureQueriesContext(connection) as queries:
            response = submit(browser, url(pk))
            check.assertEqual(response.status_code, 302)
            check.assertEqual(response.url, page(pk) + '#sesion-privada')
        marker = 'data-estado="solicitud-vigente"'
        check.assertIn(marker, browser.get(page(pk)).content.decode())
        check.assertNotIn(marker, browser.get(page(b if pk == a else a)).content.decode())
        for q in queries:
            if q['sql'].startswith(('INSERT', 'UPDATE', 'DELETE')):
                check.assertIn('"administracion_connectionrequest"', q['sql'])
        selected, stamp = solicitud_vigente(owner)
        check.assertEqual(selected, pk)
    check.assertEqual(browser.get(url(a)).status_code, 405)
    check.assertEqual(browser.post(url(a)).status_code, 403)
    check.assertEqual(submit(browser, url(c)).status_code, 403)
    check.assertEqual(submit(browser, url(a), {'extra': '1'}).status_code, 400)
    check.assertEqual(solicitud_vigente(owner), (b, stamp))
    check.assertIsNone(solicitud_vigente(other))
    with patch('django.utils.timezone.now', return_value=stamp + timedelta(minutes=5, seconds=1)):
        check.assertIsNone(solicitud_vigente(owner))


if __name__ == '__main__':
    caso(Path(sys.argv[1]))
