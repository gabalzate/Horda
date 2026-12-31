from django import template

from servidor.administracion.guia_fundadores import proyectar

register = template.Library()


@register.simple_tag(takes_context=True)
def pasos_lanzamiento(context):
    real = context.get('real') or {}
    state, nan = context.get('executor_state'), context.get('nan_state')
    active = real.get('active')
    if state in ('off', 'starting'):
        current = 1
    elif state == 'waiting':
        current = 2
    elif active:
        current = 5
    elif context.get('real_confirm'):
        current = 4
    elif nan == 'ready' or real.get('ready'):
        current = 3
    else:
        current = 2
    labels = [('ejecutor', 'Arrancar el ejecutor', 'Start the executor'),
              ('conexion', 'Comprobar conexiones', 'Check connections'),
              ('preparar', 'Lanzamiento preparado' if active else 'Preparar lanzamiento',
               'Launch prepared' if active else 'Prepare launch'),
              ('confirmar', 'Gasto autorizado' if active else 'Confirmar el gasto',
               'Spending authorized' if active else 'Confirm spending'),
              ('observar', 'Observar intentos', 'Observe attempts')]
    if state == 'off' and nan == 'ready':
        labels[0] = ('ejecutor', 'Detener la sesión anterior antes de arrancar', 'Stop the previous session before starting')
    elif state == 'starting':
        labels[0] = ('ejecutor', 'Esperar a que termine el arranque', 'Wait for startup')
    if nan in ('pending', 'checking'):
        labels[1] = ('conexion', 'Consultar la solicitud en curso', 'Check the pending request')
    elif state == 'waiting' and nan != 'ready':
        labels[1] = ('conexion', 'Solicitar conexión', 'Request connection')
    following = 5 if active and current == 2 else current + 1
    return [dict(key=key, label=en if context.get('en') else es, current=i == current, next=i == following)
            for i, (key, es, en) in enumerate(labels, 1)]


@register.simple_tag(takes_context=True)
def historial_fundadores(context):
    project = context.get('project')
    if not project or not context.get('owner'):
        return {}
    from servidor.agentes.models import FounderAttempt
    from servidor.agentes.diagnostico_real import resumen
    from servidor.investigacion.acciones import timeline
    rows = FounderAttempt.objects.filter(project_id=project.pk).order_by('-created_at', '-pk').values(
        'holder_id', 'run_id', 'state', 'usage', 'created_at', 'request_id', 'event_id', 'reconciled_at')

    def intentos():
        for index, row in enumerate(rows.iterator()):
            if index < 12:
                row['accepted'] = timeline(project.pk, event_id=row['event_id']).filter(
                    kind='planning.receipt', actor_id=row['holder_id'], data__request_id=row['request_id']).exists()
            yield row

    selected = (context.get('session_summary') or {}).get('agentes', ('Atlas', 'Nara'))
    names = {p['agent_id']: p['name'] for p in context.get('profiles') or ()
             if p.get('agent_id') and p.get('name') in selected}
    return proyectar(intentos(), names, lambda run: resumen(project.pk, run), context.get('en'), selected)
