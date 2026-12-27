"""Solicitudes de ayuda humana durante la deliberación de La Horda."""

import unittest

from pruebas.test_mensajes_15 import BASE, contextos, respuesta
from servidor.investigacion import deliberacion


class SolicitudDeAyuda(unittest.TestCase):
    def test_pedir_ayuda_sin_identificar_la_carencia(self):
        for fase, contexto in contextos(BASE):
            for texto in ("Ayuda", "Necesito ayuda.", "No sé.", "¡AYÚDAME, por favor!",
                          "Necesitamos ayuda humana [F1]", "No se\u0301 qué hacer",
                          "Ayu\u200bda", "Please help me", "I don't know.", "Necesito ayuda urgente.",
                          "Ayuda, por favor, gracias.", "No sabemos qué hacer.",
                          "Necesito intervención humana.", "I need assistance."):
                with self.subTest(fase=fase, texto=texto), self.assertRaisesRegex(ValueError, "human_help"):
                    deliberacion.interpretar(fase, respuesta({"human_help": texto}), contexto=contexto)

    def test_conserva_aclaraciones_breves_y_sus_referencias(self):
        for fase, contexto in contextos(BASE):
            for texto in ("¿Qué sala?", "¿Qué indica [F1]?", "Falta la escala.",
                          "Necesitamos ayuda con la leyenda de [F2].", "Which units?"):
                with self.subTest(fase=fase, texto=texto):
                    pedido = {"human_help": texto}
                    self.assertEqual(deliberacion.interpretar(fase, respuesta(pedido), contexto=contexto), pedido)

    def test_una_peticion_no_autoriza_citas_inventadas_ni_campos_adicionales(self):
        for fase, contexto in contextos(BASE):
            for pedido in ({"human_help": "Confirmar la escala de [F9]."},
                           {"human_help": "Confirmar la escala.", "action": "refutar"},
                           {"human_help": "[F1]"}):
                with self.subTest(fase=fase, pedido=pedido), self.assertRaises(ValueError):
                    deliberacion.interpretar(fase, respuesta(pedido), contexto=contexto)
