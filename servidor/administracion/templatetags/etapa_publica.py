"""Versión citable, independiente del dictamen de la raíz."""
from django import template
from servidor.administracion.estado import project_state
from servidor.administracion.fuentes import source_tracking, tracking_snapshot
from servidor.conocimiento.publicacion import published, published_room, revision
from servidor.investigacion.acciones import timeline

register = template.Library()


@register.simple_tag
def estado_publico(project, history, cut):
    until = cut if history else timeline(project.pk).values_list('sequence', flat=True).last() or 0
    state = project_state(project.pk, until=until)
    if state == 'finished':
        finishes = timeline(project.pk, event_id=project.root_id, until=until).filter(kind='project.finish')
        if finishes.values_list('actor_id', flat=True).last() == 'sistema':
            return 'system_finished'
    return state


@register.simple_tag
def fuente_pendiente(project, sources):
    # La ficha solo ofrece estas fuentes en presente. Su seguimiento público
    # distingue una recepción editorial de una respuesta a solicitud de ayuda.
    if sources:
        projection = tracking_snapshot(project.pk)
        for source in sources:
            info = source_tracking(source, projection=projection)
            if info['stage'] == 'receive' and not info['responses']:
                return True
    return False


@register.simple_tag
def edicion_publica(project, result, history, cut):
    until = cut if history else None
    if result and result.get('comparison'):
        base = published(project, until=until)
        if base:
            corrected = revision(project, previous=base['edition'], until=until)
            if corrected:
                return dict(version=corrected['version'], edition=corrected['edition'], corrected=True)
            return dict(version='1.0', edition=base['edition'],
                        confirmed=[claim['code'] for claim in base['article']['claims'] if claim['confirmed']])
    elif result and result.get('room'):
        room = published_room(project, until=until)
        if room:
            return dict(version=room['article']['version'], edition=room['edition'])
