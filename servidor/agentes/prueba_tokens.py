"""Estimación interna del ensayo. No acredita precios ni excluye cargos externos."""
from datetime import datetime, timedelta, timezone

MODELOS = {'Atlas': 'deepseek-v4-flash', 'Nara': 'qwen4-35b-a3b'}
PREFIJO = 'prueba-tokens-v1:'
# model-guide (DeepSeek) y docs/api (Qwen, referencia de paquete).
_IMPORTES = {'deepseek-v4-flash': (1050, 21, 4200), 'qwen4-35b-a3b': (345, 17, 2070)}


def habilitado(pid):
    from django.conf import settings
    return (getattr(settings, 'LA_HORDA_NAN_TOKEN_TEST', False) is True
            and getattr(settings, 'LA_HORDA_NAN_PROJECT', None) == pid)


def _solicitudes(pid, modelos, now, start, end, *, bloquear=False, **filtros):
    from servidor.administracion.models import WebLaunchRequest
    if not habilitado(pid) or modelos != MODELOS or not start <= now < end:
        return ()
    instante = datetime.now(timezone.utc)
    if not start <= instante.timestamp() < end:
        return ()
    filas = WebLaunchRequest.objects.select_related('project__root').filter(
        project_id=pid, token_test=True, models=MODELOS, state__in=('checking', 'ready'),
        owner__is_active=True, owner__is_superuser=True, observed_period_start=start,
        observed_period_end=end,
        requested_at__lte=instante, **filtros)
    if bloquear:
        filas = filas.select_for_update(of=('self',))
    return tuple(r for r in filas if r.project.root.author_id == f'admin-{r.owner_id}'
                 and r.project.root.project_id == pid
                 and (r.state == 'ready' or r.requested_at > instante - timedelta(minutes=5)))


def solicitud_vigente(pid, modelos, now, start, end, **filtros):
    return bool(_solicitudes(pid, modelos, now, start, end, **filtros))


def fecha_lista(scope, user, now, *, bloquear=False):
    ids = scope['identities']
    if ids.keys() != MODELOS.keys() or set(ids.values()) != scope['individual'].keys():
        return None
    limits = {name: scope['individual'][uid] for name, uid in ids.items()}
    rows = _solicitudes(scope['project_id'], scope['models'], now, scope['period_start'],
                        scope['period_end'], bloquear=bloquear, owner=user, state='ready', individual=limits)
    if len(rows) != 1 or any(type(n) is not int or n <= 0 for n in rows[0].individual.values()):
        return None
    return rows[0].requested_at


def permiso_explicito(scope, user, now):
    # permiso() reconstruye el origen únicamente desde divisiones publicadas tras la autorización.
    origin = scope.get('origin')
    child = (scope.get('allow_children') is True and type(origin) is dict
             and origin.get('kind') == 'division' and type(origin.get('depth')) is int
             and origin['depth'] > 0 and bool(origin.get('parent_event_id')))
    if scope.get('cost_consent') != 'tokens-v2' or not (origin == dict(kind='owner', depth=0) or child):
        return False
    fecha = fecha_lista(scope, user, now)
    return fecha is not None and fecha.isoformat() == scope.get('requested_at')


def importes(pid, modelos, now, start, end):
    if not solicitud_vigente(pid, modelos, now, start, end):
        raise PermissionError('Referencia interna fuera de la solicitud')
    return {m: dict(version=PREFIJO+pid, input=a, cache=b, output=c, scale=100)
            for m, (a,b,c) in _IMPORTES.items()}


def estimadas(versions):
    return any(isinstance(v, str) and v.startswith(PREFIJO) for v in versions.values())


def contrastar(pid, modelos, rates, now, start, end):
    if rates != importes(pid, modelos, now, start, end):
        raise PermissionError('Estimación interna distinta del fondo')
