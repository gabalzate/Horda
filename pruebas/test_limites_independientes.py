"""Dos identidades agotan sus cupos por separado con el mismo libro."""
import subprocess
import sys
import unittest


class LimitesIndependientes(unittest.TestCase):
    def test_reservas_independientes(self):
        subprocess.run([sys.executable, '-B', '-c',
                        'from pruebas.test_limites_independientes import ejercicio; '
                        'from pruebas.test_presupuesto_real import _libro_privado, _con_historial; '
                        '_libro_privado(lambda case: _con_historial(case, ejercicio))'],
                       check=True, timeout=60)


def ejercicio(case, turno, config, tarifas, referencias, reloj):
    from servidor.administracion import activacion_real
    from servidor.agentes import presupuesto_real as pr

    perfiles = pr.perfiles()
    total = turno['estimated_tokens'] + turno['margin']
    ficha = {k: config[k] for k in ('period_start', 'period_end', 'included_only', 'included_micros')}
    ficha.update(versions=dict.fromkeys(perfiles.values(), 'local'),
                 individual=dict.fromkeys(perfiles, total))
    with case.assertRaises(ValueError):
        pr.preparar_fondo(turno['project_id'], user='titular', identidades=config['identities'],
                          ficha=dict(ficha, daily_tokens=total-1))
    case.assertTrue(pr.preparar_fondo(turno['project_id'], user='titular', identidades=config['identities'], ficha=ficha))
    permiso = activacion_real.permiso()['config']
    permiso.update(daily_tokens=pr.POR_IDENTIDAD,
                   individual={config['identities'][n]: total for n in perfiles})
    primera = pr.reservar(turno, user='titular')
    case.assertTrue(pr.conciliar(turno, reservation_id=primera['reservation_id'],
                                usage=dict(input_tokens=total, cache_tokens=0, output_tokens=0)))
    segundo = dict(turno, phase='criticar', cut=3, run_id='U2', request_id='R2')
    del segundo['task_id'], segundo['task_version']
    with case.assertRaisesRegex(PermissionError, 'token_limit'):
        pr.reservar(segundo, user='titular')
    segundo.update(agent_id=config['identities']['Nara'], model=perfiles['Nara'])
    from servidor.agentes import fundadores
    reserva = pr.reservar(segundo, user='titular')
    case.assertTrue(reserva['claimed'])
    case.assertEqual(fundadores.summary(user='titular')['token_zero_reason'], 'reserved')
    case.assertTrue(pr.conciliar(segundo, reservation_id=reserva['reservation_id'],
                                usage=dict(input_tokens=total, cache_tokens=0, output_tokens=0)))
    resumen = fundadores.summary(user='titular')
    case.assertEqual((resumen['available_tokens'], resumen['status']), (0, 'exhausted'))

    # Nuevo periodo local: cinco cupos; ni una omisión ni un tope histórico
    # más estricto pueden acabar abriendo el ensayo.
    local = dict(user='titular', identities=config['identities'], daily_tokens=pr.POR_IDENTIDAD,
                 period_start=config['period_end'], period_end=config['period_end']+86400,
                 included_micros=0, included_only=True, rates={}, reason='Ensayo local')
    reloj.return_value = local['period_start']
    individuales = dict.fromkeys(config['identities'].values(), 3)
    with case.assertRaises(ValueError):
        fundadores.connect(**local, individual={})
    with case.assertRaises(ValueError):
        fundadores.connect(**dict(local, daily_tokens=2), individual=individuales)
    case.assertTrue(fundadores.connect(**local, individual=individuales))
    resumen = fundadores.summary(user='titular')
    case.assertEqual((resumen['daily_founder_tokens'], resumen['available_tokens']), (None, 3))
