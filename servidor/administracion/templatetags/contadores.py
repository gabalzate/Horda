"""Presentación de recuentos y puntuaciones en español e inglés."""
from django import template
from django.utils.translation import get_language

register = template.Library()


@register.filter
def point_count(value):
    """Gettext exige un entero. En ES y EN solo la magnitud exacta 1 usa el singular."""
    return int(value == 1)


@register.filter
def grouped(value):
    digits = format(value, ",d")
    return digits.replace(",", ".") if get_language() == "es" else digits
