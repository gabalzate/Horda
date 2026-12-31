import subprocess
import sys
import unittest
from unittest.mock import patch

from kit.adaptadores.nan_fundadores import MODELOS
from servidor.agentes import presupuesto_real as pr


class Topes(unittest.TestCase):
    def test_catalogo_ejecutable(self):
        for modelo in MODELOS:
            par = dict.fromkeys(pr.PERFILES, modelo)
            self.assertEqual(pr.perfiles(par), par)
        with self.assertRaises(ValueError):
            pr.perfiles(dict.fromkeys(pr.PERFILES, 'desconocido'))

    def test_modo_individual_respeta_tope_del_modelo(self):
        subprocess.run([sys.executable, '-B', '-c',
                        'from pruebas.test_topes_catalogo import independiente; '
                        'from pruebas.test_presupuesto_real import _libro_privado, _con_historial; '
                        '_libro_privado(lambda case: _con_historial(case, independiente))'],
                       check=True, timeout=60)

    def test_fondo_compartido(self):
        subprocess.run([sys.executable, '-B', '-c',
                        'from pruebas.test_topes_catalogo import ejercicio; '
                        'from pruebas.test_presupuesto_real import _libro_privado, _con_historial; '
                        '_libro_privado(lambda case: _con_historial(case, ejercicio))'],
                       check=True, timeout=60)


def independiente(case, turno, config, tarifas, referencias, reloj):
    from servidor.administracion import activacion_real
    config['daily_tokens'] = pr.POR_IDENTIDAD
    activacion_real.permiso()['config']['daily_tokens'] = pr.POR_IDENTIDAD
    ejercicio(case, turno, config, tarifas, referencias, reloj)


def ejercicio(case, turno, config, tarifas, referencias, reloj):
    from servidor import administracion
    from servidor.administracion import activacion_real
    from servidor.administracion import limites_modelos
    # La carga de las vistas importa el submódulo real; conserva el doble del libro.
    administracion.activacion_real = activacion_real
    modelo = next(m for m in MODELOS if m not in pr.PERFILES.values())
    modelos = dict.fromkeys(pr.PERFILES, modelo)
    referencias[modelo, 'local'] = next(iter(referencias.values()))
    ficha = {k: config[k] for k in ('daily_tokens', 'period_start', 'period_end',
                                     'included_only', 'included_micros')}
    ficha.update(versions={modelo: 'local'}, individual=dict.fromkeys(modelos, 300))
    alta = dict(user='titular', ficha=ficha, identidades=config['identities'], models=modelos)
    pid = turno['project_id']
    with patch.object(limites_modelos, 'limites_titular') as leer:
        for invalido in ({}, {modelo: False}, {modelo: -1}, {modelo: 0}):
            leer.return_value = invalido
            with case.assertRaises(PermissionError):
                pr.preparar_fondo(pid, **alta)
        leer.return_value = {modelo: 219}
        case.assertTrue(pr.preparar_fondo(pid, **alta))
        leer.return_value = {modelo: 220}
        with case.assertRaises(ValueError):
            pr.preparar_fondo(pid, **alta)
    activacion_real.permiso()['models'] = modelos
    for card in activacion_real.presencia():
        card['model'] = modelo
    turno['model'] = modelo
    reserva = pr.reservar(turno, user='titular')
    segundo = dict(turno, agent_id=config['identities']['Nara'], phase='criticar',
                   cut=2, run_id='U2', request_id='R2')
    del segundo['task_id'], segundo['task_version']
    with case.assertRaisesRegex(PermissionError, 'token_limit'):
        pr.reservar(segundo, user='titular')
    case.assertTrue(pr.conciliar(turno, reservation_id=reserva['reservation_id'],
                                usage=dict(input_tokens=109, cache_tokens=0, output_tokens=0)))
    segundo['cut'] = 3  # La conciliación medida añade un movimiento al proyecto.
    case.assertTrue(pr.reservar(segundo, user='titular')['claimed'])
