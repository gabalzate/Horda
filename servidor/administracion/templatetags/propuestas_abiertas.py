"""Lectura de originales para la pregunta y el corte visibles."""
from django import template

register = template.Library()


@register.simple_tag
def originales_abiertos(project_id, event_id, cut):
    from servidor.investigacion.propuestas_abiertas import listar

    return listar(project_id, event_id, until=cut)


@register.filter
def comparar_ramas(rows):
    """Comparar texto literal, sin inferir equivalencia ni modificar originales."""
    by_text = {}
    result = []
    for row in rows:
        branches = []
        for index, branch in enumerate(row['proposal'].get('branches', ()), 1):
            ref = f"{row['sequence']}.{index}"
            group = by_text.setdefault(branch['text'], [])
            group.append(ref)
            branches.append(dict(branch, ref=ref, group=group))
        result.append(dict(row, branches=branches))
    return result
