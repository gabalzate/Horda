"""Lectura de originales para la pregunta y el corte visibles."""
from django import template

register = template.Library()


@register.simple_tag
def originales_abiertos(project_id, event_id, cut):
    from servidor.investigacion.propuestas_abiertas import listar

    return listar(project_id, event_id, until=cut)
