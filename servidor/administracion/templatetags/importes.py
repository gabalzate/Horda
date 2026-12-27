"""Conservar el importe y la unidad en una línea sin cambiar el texto citado."""
import re

from django import template
from django.utils.html import format_html, format_html_join

register = template.Library()
_AMOUNT = re.compile(r"(\b\d+(?:[.,]\d+)*\s+(?:EUR(?:/h)?\b|€(?:/h\b)?))")


@register.filter
def amounts(value):
    parts = _AMOUNT.split(value)
    if len(parts) == 1:
        return value
    # split conserva los importes en las posiciones impares. Escapar también
    # el texto libre que los rodea, sin interpretar etiquetas de los autores.
    return format_html_join("", "{}", (
        (format_html('<span class="amount">{}</span>', part) if index % 2 else part,)
        for index, part in enumerate(parts)
    ))
