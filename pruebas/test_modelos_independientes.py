import subprocess
import sys
import unittest
from itertools import product
from unittest.mock import patch

from servidor.agentes import catalogo


class ModelosIndependientes(unittest.TestCase):
    def test_reservas_retenidas_comparten_tope_no_identidad(self):
        subprocess.run([sys.executable, '-B', '-c',
                        'from pruebas.test_modelos_independientes import ejercicio; '
                        'from pruebas.test_presupuesto_real import _libro_privado, _con_historial; '
                        '_libro_privado(lambda case: _con_historial(case, ejercicio))'],
                       check=True, timeout=60)

    def test_tarifas_por_modelo_no_por_identidad(self):
        disponibles = tuple(catalogo.REAL_PROFILES.values())
        precio = dict(version='v1', input=1, output=2, cache=1)
        referencias = {(m, 'v1'): dict(provider='local', rate=precio, start=1, end=10)
                       for m in disponibles}
        with patch.object(catalogo, 'PROVIDER_RATES', referencias):
            for par in product(disponibles, repeat=2):
                modelos = dict(zip(('Atlas', 'Nara'), par))
                versiones = dict.fromkeys(par, 'v1')
                with self.subTest(modelos=modelos):
                    self.assertEqual(catalogo.verified_prices(versiones, 5, 1, 10, models=modelos),
                                     dict.fromkeys(par, precio))

    def test_rechaza_perfiles_ajenos_o_incompletos(self):
        for modelos in ({}, {'Atlas': 'qwen4-max'}, {'Atlas': 'otro', 'Nara': 'qwen4-max'},
                        {'Atlas': 'qwen4-max', 'Vega': 'qwen4-max'}):
            with self.subTest(modelos=modelos), self.assertRaises(ValueError):
                catalogo.verified_prices({}, 5, 1, 10, models=modelos)


def ejercicio(case, turno, config, tarifas, referencias, reloj):
    from servidor.administracion import activacion_real
    from servidor.agentes import presupuesto_real as pr

    modelo = turno['model']
    modelos = dict.fromkeys(('Atlas', 'Nara'), modelo)
    ficha = {k: config[k] for k in ('daily_tokens', 'period_start', 'period_end',
                                     'included_only', 'included_micros')}
    ficha.update(versions={modelo: 'local'}, individual=dict.fromkeys(modelos, 300))
    alta = dict(user='titular', ficha=ficha, identidades=config['identities'], models=modelos)
    pid = turno['project_id']
    case.assertTrue(pr.preparar_fondo(pid, **alta))
    case.assertFalse(pr.preparar_fondo(pid, **alta))
    with case.assertRaises(PermissionError):  # permiso anterior: mismo agente, otro par
        pr.reservar(turno, user='titular')
    activacion_real.permiso()['models'] = modelos.copy()
    for card in activacion_real.presencia():
        card['model'] = modelo
    reserva = pr.reservar(turno, user='titular')
    case.assertTrue(pr.conciliar(turno, reservation_id=reserva['reservation_id'], usage=None))
    segundo = dict(turno, agent_id=config['identities']['Nara'], phase='criticar',
                   cut=2, run_id='U2', request_id='R2')
    del segundo['task_id'], segundo['task_version']
    with patch.object(catalogo, 'MODEL_TOKEN_LIMITS', {modelo: 219}):
        with case.assertRaisesRegex(PermissionError, 'token_limit'):
            pr.reservar(segundo, user='titular')
    with patch.object(catalogo, 'MODEL_TOKEN_LIMITS', {modelo: 220}):
        case.assertTrue(pr.reservar(segundo, user='titular')['claimed'])
