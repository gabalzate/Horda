import unittest

from servidor.agentes.sesion_investigacion import reconstruir


class Ciclo(unittest.TestCase):
    def setUp(self):
        self.primera = 'a' * 32
        self.segunda = 'b' * 32

    def leer(self, *movimientos):
        return reconstruir(movimientos, proyecto='P', titular='T')

    def evento(self, operacion, numero, permiso=None, **cambios):
        datos = dict(proyecto='P', titular='T', ejecucion=permiso or self.primera,
                     accion=operacion, revision=numero)
        return {**datos, **cambios}

    def test_reinicio_no_crea_otra_sesion(self):
        self.assertIsNone(self.leer())
        inicio = self.evento('iniciar', 1)
        sesion = self.leer(inicio)
        self.assertEqual((sesion.estado, sesion.ejecucion, sesion.revision), ('activa', self.primera, 1))
        self.assertEqual(self.leer(inicio.copy()), sesion)
        for accion in ('iniciar', 'reanudar', 'conectar'):
            with self.subTest(accion=accion), self.assertRaises(ValueError):
                self.leer(inicio, self.evento(accion, 2))

    def test_pausa_y_reanudacion_conservan_la_ejecucion(self):
        pasos = [self.evento('iniciar', 1), self.evento('pausar', 2)]
        self.assertEqual(self.leer(*pasos).estado, 'pausada')
        for alteracion in (dict(titular='otro'), dict(proyecto='otro'), dict(ejecucion=self.segunda),
                           dict(revision=2), dict(revision=4), dict(revision=3.0), dict(extra=True)):
            with self.subTest(alteracion=alteracion), self.assertRaises(ValueError):
                self.leer(*pasos, self.evento('reanudar', 3, **alteracion))
        sesion = self.leer(*pasos, self.evento('reanudar', 3))
        self.assertEqual((sesion.estado, sesion.ejecucion, sesion.revision), ('activa', self.primera, 3))

    def test_solo_otro_lanzamiento_abre_un_nuevo_presupuesto(self):
        for cierre in ('finalizar', 'revocar'):
            pasos = [self.evento('iniciar', 1)]
            with self.assertRaises(ValueError):
                self.leer(*pasos, self.evento('iniciar', 1, self.segunda))
            pasos.append(self.evento(cierre, 2))
            self.assertEqual(self.leer(*pasos).estado, 'finalizada' if cierre == 'finalizar' else 'revocada')
            with self.assertRaises(ValueError):
                self.leer(*pasos, self.evento('reanudar', 3))
            pasos.extend([self.evento('iniciar', 1, self.segunda), self.evento('pausar', 2, self.segunda)])
            self.assertEqual(self.leer(*pasos).ejecucion, self.segunda)
            pasos.append(self.evento(cierre, 3, self.segunda))
            with self.assertRaises(ValueError):
                self.leer(*pasos, pasos[0])

    def test_movimiento_sin_vinculo_no_abre_sesion(self):
        for alteracion in (dict(ejecucion='16'), dict(ejecucion=None), dict(revision=True),
                           dict(titular=''), dict(proyecto=''), dict(accion='reanudar')):
            with self.subTest(alteracion=alteracion), self.assertRaises(ValueError):
                self.leer(self.evento('iniciar', 1, **alteracion))
