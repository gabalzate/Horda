"""Ensamblaje privado para el ejecutor, no para el portal ni el kit descargable.

La construcción no lee la clave ni abre conexiones. El adaptador comprueba
los requisitos de producción antes de llamar al lector y a la apertura.
"""
from kit.adaptadores.esquema_nan import EsquemaNaN
from kit.adaptadores.nan_fundadores import AdaptadorPrivado


def crear_canal(*, effort=None):
    from herramientas.credencial_nan import credencial
    from herramientas.https_nan import abrir

    return AdaptadorPrivado(credencial=credencial, abrir=abrir, esquema=EsquemaNaN(effort))
