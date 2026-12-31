"""Referencia pública de planificación. No forma parte del libro de reservas."""
from decimal import Context, localcontext

from django import template

from servidor.agentes.presupuesto_real import PERFILES
from servidor.agentes.tarifas_nan import techo

register = template.Library()


@register.simple_tag
def coste_pareja(tokens, margin, en):
    # Los dos autores disponen de la previsión completa más el margen.
    with localcontext(Context(prec=40)):
        try:
            credits = sum(techo(model, tokens + margin) for model in PERFILES.values())
        except ValueError:
            return 'Estimate unavailable' if en else 'Sin estimación'
        value = format(credits, '.6f')
    return value if en else value.replace('.', ',')


@register.simple_tag
def tokens_pareja(tokens, margin):
    return str(len(PERFILES) * (tokens + margin))
