"""Del formulario de preferencias a dos propuestas con transporte local."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import time
import unittest
from unittest.mock import patch


class ArranquePlan(unittest.TestCase):
    def test_seleccion_independiente(self):
        for modelo in ('deepseek-v4-flash', 'qwen4-max'):
            with self.subTest(Atlas=modelo), tempfile.TemporaryDirectory() as tmp:
                resultado = subprocess.run(
                    [sys.executable, '-B', '-m', 'pruebas.test_arranque_plan', modelo],
                    env=dict(PATH=os.defpath, HOME=tmp, TMPDIR=tmp, LA_HORDA_SOLO_FICTICIOS='1',
                             LA_HORDA_SIN_RED='1', PYTHONUTF8='1'),
                    capture_output=True, text=True, timeout=180)
                self.assertEqual(resultado.returncode, 0, resultado.stdout + resultado.stderr)
                self.assertIn('Dos propuestas conciliadas', resultado.stdout)


def recorrido(modelo):
    from pruebas import test_arranque_15 as flujo, test_portal_investigacion as web
    sys.addaudithook(flujo._solo_local)
    raiz = Path(os.environ['HOME'])
    web._configurar(raiz)
    from kit.nucleo import instalar
    from servidor.agentes import catalogo
    from servidor.agentes.models import FounderAttempt

    class Portal(web.Casos, unittest.TestCase):
        pass

    c = Portal()
    c.setUpClass()
    c.setUp()
    proyecto = c.create()
    modelos = dict(Atlas=modelo, Nara='deepseek-v4-flash')
    niveles = dict(Atlas='high', Nara='none')

    def guardar(niveles):
        campos = c.form(c.manage(proyecto), 'founder_preferences', proyecto)
        for nombre in ('Atlas', 'Nara', 'Vega', 'Lira', 'Iris'):
            campos['model_' + nombre] = modelos.get(nombre, 'qwen4-max')
            campos['tokens_' + nombre] = '1000'
            campos['effort_' + nombre] = niveles.get(nombre, 'low')
        c.assertEqual(c.client.post(c.url('founder_preferences', proyecto), campos).status_code, 302)

    guardar(niveles)
    c.client = c.login(c.owner)
    ahora = int(time())
    catalogo.PROVIDER_RATES = flujo._referencias(ahora)
    directorio = instalar.private(raiz / 'perfiles')
    envios = []
    original = flujo._transporte

    def registrar(lista, corte):
        doble = original(lista, corte)

        def enviar(peticion):
            resultado = doble(peticion)
            lista[-1]['effort'] = peticion.get('effort')
            return resultado

        enviar.ficticio = enviar.local_only = True
        return enviar

    with patch.object(web, 'MODELS', modelos), patch.object(flujo, '_transporte', registrar):
        ficha = flujo._fondo(ahora)
        with flujo._ejecutor(c, proyecto, directorio, ficha, envios, False) as paso:
            flujo._autorizar(c, proyecto, ficha, paso)
            guardar(dict(Atlas='none', Nara='high'))
            for numero in (1, 2):
                paso('proposed', numero)
            c.assertCountEqual([(e['model'], e['effort']) for e in envios],
                               [(modelos[n], niveles[n]) for n in modelos])
            c.assertEqual(FounderAttempt.objects.filter(reconciled_at__isnull=False).count(), 2)
            c.assertEqual(len(c.rows(proyecto, 'real.permit')), 1)
            c.assertIn('Original cerrado', flujo._panel(c, proyecto))
    print('Dos propuestas conciliadas')


if __name__ == '__main__':
    recorrido(sys.argv[1])
