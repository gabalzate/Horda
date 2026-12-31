from django import template
from django.db.models import Count, Q

from kit.adaptadores import nan_fundadores
from servidor.agentes.models import FounderAttempt

register = template.Library()


@register.simple_tag
def estado_lanzamiento(project, execution_id, en=False, consent=None):
    counts = FounderAttempt.objects.filter(
        project_id=project.pk, execution_id=execution_id,
    ).aggregate(total=Count('pk'), uncertain=Count('pk', filter=Q(state='incierto')),
                responses=Count('response_at'), reconciled=Count('reconciled_at'))
    if counts['uncertain']:
        return 'At least one attempt has an uncertain outcome.' if en else 'Hay intentos con resultado incierto.'
    if counts['responses']:
        if counts['reconciled'] == counts['total']:
            return 'Responses recorded; usage reconciled.' if en else 'Respuesta registrada; uso conciliado.'
        return 'Response recorded.' if en else 'Respuesta registrada.'
    if counts['reconciled']:
        return 'Usage reconciled for recorded attempts; no response recorded.' if en else 'Hay uso conciliado; sin respuesta registrada.'
    if counts['total']:
        return 'Attempts recorded; no response yet.' if en else 'Intentos registrados; aún sin respuesta.'
    if (consent != 'tokens-v2' and project.settings_snapshot.get('trial', {}).get('simulated_agents') is True
            and not nan_fundadores.solo_ficticios()):
        return 'Nothing sent: this project is configured for simulation.' if en else 'Sin envíos: el proyecto está configurado para simulación.'
    return 'Permission active; no attempts yet.' if en else 'Permiso vigente; sin intentos.'
