"""Traducción de tarjetas antes del recorte y del escape de HTML."""
from django import template
from django.utils.translation import pgettext

register = template.Library()


@register.filter
def finding_text(value):
    return pgettext("hallazgo", value)
