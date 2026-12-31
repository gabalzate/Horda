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


def solicitud_vigente(pid, modelos, now, start, end, **filtros):
    from servidor.administracion.models import WebLaunchRequest
    if not habilitado(pid) or modelos != MODELOS or not start <= now < end:
        return False
    instante = datetime.now(timezone.utc)
    if not start <= instante.timestamp() < end:
        return False
    filas = WebLaunchRequest.objects.select_related('project__root').filter(
        project_id=pid, token_test=True, models=MODELOS, state__in=('checking', 'ready'),
        owner__is_active=True, owner__is_superuser=True, observed_period_start=start,
        observed_period_end=end, requested_at__gt=instante-timedelta(hours=1),
        requested_at__lte=instante, **filtros)
    return any(r.project.root.author_id == f'admin-{r.owner_id}' and r.project.root.project_id == pid for r in filas)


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
