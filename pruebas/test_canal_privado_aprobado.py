"""Recorrido aislado con cuenta y reserva reales sobre datos ficticios."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


class CanalAprobado(unittest.TestCase):
    def test_pendiente_impide_leer_clave_y_abrir(self):
        self.ejecutar('pendiente')

    def test_envio_aprobado(self):
        self.ejecutar('completa')

    def test_cache_ausente_retiene_reserva(self):
        self.ejecutar('sin_cache')

    def ejecutar(self, modo):
        with TemporaryDirectory() as home:
            r = subprocess.run([sys.executable, '-B', '-W', 'error', '-m', __name__, modo],
                env=dict(os.environ, HOME=home, LA_HORDA_SIN_RED='1', LA_HORDA_SOLO_FICTICIOS='1'),
                capture_output=True, text=True, timeout=90)
            self.assertEqual(r.returncode, 0, r.stderr)


def recorrido():
    from decimal import Decimal
    from time import time
    from pruebas import test_arranque_15 as flujo, test_portal_investigacion as web
    from pruebas.test_sesion_web import canal_local
    sys.addaudithook(flujo._solo_local)
    raiz = Path(os.environ['HOME'])
    web._configurar(raiz)
    from herramientas import produccion_nan as prod
    from herramientas.capacidades_nan import Capacidad
    from herramientas.saldo_nan import Saldo
    from kit.nucleo import instalar
    from servidor.agentes import conexion_real as conexion
    from servidor.agentes.models import FounderAttempt
    from servidor.agentes.precios_nan import VERSION

    class Portal(web.Casos, unittest.TestCase):
        pass

    c = Portal()
    c.setUpClass()
    c.setUp()
    proyecto = c.create()
    instante = int(time())
    ficha = flujo._fondo(instante)
    ficha['versions'] = dict.fromkeys(web.MODELS.values(), VERSION)
    saldo = Saldo(ficha['period_start'], ficha['period_end'], 150000000, Decimal(0), False, instante, None)
    caps = {m: Capacidad(m, 'chat', 64000, 64000, 32000, True, ('high',), True, 'total') for m in web.MODELS.values()}
    panel = {'deepseek-v4-flash': ('10,5','0,21','42'), 'qwen4-max': ('70,65','3,55','212')}
    envios = []
    respuesta_local = canal_local(envios)._abrir

    def abrir(http):
        import json
        from dataclasses import replace
        respuesta = respuesta_local(http)
        if sys.argv[1] == 'sin_cache':
            datos = json.loads(respuesta.cuerpo)
            del datos['usage']['prompt_tokens_details']
            return replace(respuesta, cuerpo=json.dumps(datos).encode())
        return respuesta

    with (patch.object(prod.saldo_nan, 'consultar', return_value=saldo),
          patch.object(prod.capacidades_nan, 'consultar', return_value=caps),
          patch('herramientas.credencial_nan.credencial', return_value='ficticia') as clave,
          patch('herramientas.https_nan.abrir', side_effect=abrir)):
        cuenta = prod.preparar(c.owner, ficha, panel)
        servicios = conexion._servicios(proyecto.pk, c.owner)
        with conexion.conectado(instalar.private(raiz/'perfiles'), user=c.owner, servicios=servicios, fondo=ficha, transporte=cuenta) as trabajador:
            trabajador.paso()
            campos = c.form(c.manage(proyecto), 'connect_real', proyecto)
            campos.update(real_daily_tokens=str(ficha['daily_tokens']))
            campos.update({f'real_limit_{n}': str(v) for n, v in ficha['individual'].items()})
            c.assertEqual(c.client.post(c.url('connect_real', proyecto), campos).status_code, 302)
            confirmar = flujo._preparar(c, proyecto, real_tokens='30000', real_margin='100')
            c.assertEqual(c.client.post(c.url('start_real', proyecto), confirmar).status_code, 302)
            if sys.argv[1] == 'pendiente':
                with patch.object(prod.nan, 'requisitos_pendientes', return_value=prod.nan.FALTANTES + ('otro',)):
                    trabajador.paso()
                clave.assert_not_called()
                c.assertEqual(envios, [])
                c.doCleanups()
                return
            trabajador.paso()
            c.assertEqual(len(envios), 1)
            if sys.argv[1] == 'sin_cache':
                from servidor.agentes import fundadores
                intento = FounderAttempt.objects.get()
                c.assertEqual(intento.state, 'incierto')
                c.assertIsNone(intento.reconciled_at)
                c.assertIsNone(intento.usage)
                balance = fundadores._Book(None).balance()[0]
                c.assertEqual(balance['spent_micros'], 0)
                c.assertEqual(balance['reserved_micros'], 30100 * 42)
            else:
                intento = FounderAttempt.objects.get()
                c.assertIsNotNone(intento.reconciled_at)
                c.assertEqual(intento.usage, dict(source='adapter', state='measured', input_tokens=10,
                                                      cache_tokens=1, output_tokens=60))
    c.doCleanups()


if __name__ == '__main__':
    recorrido()
