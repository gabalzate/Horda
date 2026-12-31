"""Reconocimiento cerrado del único asiento de la jornada 21."""
import json
from datetime import timedelta


MODELOS = dict(Atlas='deepseek-v4-flash', Nara='glm5.3-flash', Vega='qwen4-35b-a3b',
               Lira='qwen4-35b-a3b', Iris='gemma4')
MOTIVO = 'Retirada de la semilla ficticia y alta del fondo web por tokens'


def es_semilla(evento, actor, ahora):
    if (evento is None or evento.sequence != 1 or evento.kind != 'connect'
            or evento.actor_id != actor or evento.reason != 'Fondo ficticio de la jornada'
            or type(evento.data) is not dict):
        return False
    inicio = evento.data.get('at')
    if type(inicio) is not int or inicio < 0 or ahora < inicio + 86400:
        return False
    esperado = dict(at=inicio, period_start=inicio, period_end=inicio+86400, models=MODELOS,
                    identities={p: 'ensayo-'+p for p in MODELOS}, daily_tokens=18000, individual={},
                    included_micros=0, included_only=True, credit_cap=140000000,
                    rates={m:dict(version='ensayo', input=0, cache=0, output=0) for m in MODELOS.values()})
    # Igualdad JSON estricta: ni False ni 0.0 acreditan un entero cero.
    return json.dumps(evento.data, sort_keys=True) == json.dumps(esperado, sort_keys=True)


def candidata(actor, ahora):
    from .models import FounderEvent, FounderAttempt
    eventos = list(FounderEvent.objects.order_by('sequence')[:2])
    if len(eventos) == 1 and es_semilla(eventos[0], actor, ahora) and not FounderAttempt.objects.exists():
        return eventos[0].pk


def acreditar(retirada, user, actor, proyecto, modelos, inicio, fin, ahora, limites):
    from django.utils.timezone import now
    from servidor.administracion.models import WebLaunchRequest
    from . import prueba_tokens as prueba
    semilla, solicitud = retirada
    instante = now()
    if (not prueba.habilitado(proyecto) or modelos != prueba.MODELOS
            or semilla is None or candidata(actor, ahora) != semilla
            or not instante-timedelta(minutes=5) < solicitud <= instante
            or not WebLaunchRequest.objects.select_for_update().filter(
                owner=user, owner__is_active=True, owner__is_superuser=True, project_id=proyecto,
                requested_at=solicitud, state='checking', individual=limites,
                token_test=True, models=modelos, observed_period_start=inicio,
                observed_period_end=fin).first()):
        raise PermissionError('La solicitud no acredita la retirada del ensayo')
    return dict(seed=semilla, project_id=proyecto, owner=actor, requested_at=solicitud.isoformat())
