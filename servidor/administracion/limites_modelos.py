"""Preferencias privadas; no modifican el fondo ni el consumo."""
import re

from django.http import HttpResponseBadRequest
from django.shortcuts import redirect
from django.utils.translation import get_language
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from servidor.agentes.presupuesto_real import PERFILES
from . import fundadores, preferencias_fundadores
from .modelos_plan import MODELS
from .models import FounderModelLimits

EDITABLE = tuple(model for model in MODELS if model not in PERFILES.values())


def limites_titular(user):
    return FounderModelLimits.objects.filter(owner_id=user.pk).values_list('limits', flat=True).first() or {}


from .solicitud_nan import modo_titular


def manage(request, project_id):
    if request.user.is_authenticated and not modo_titular(request.user):
        saved = limites_titular(request.user)
        request.founder_model_limits = [
            {'model': model, 'tokens': saved.get(model, '')} for model in EDITABLE
        ]
    return preferencias_fundadores.manage(request, project_id)


@never_cache
@require_POST
def save(request, project_id):
    project = fundadores._owned(request, project_id)
    if modo_titular(request.user):
        return HttpResponseBadRequest()
    limits = {}
    try:
        fundadores._real_fields(request, set(EDITABLE))
        for model in EDITABLE:
            raw = request.POST[model]
            if not raw:
                continue
            if re.fullmatch(r'[0-9]{1,3}(?:\.[0-9]{3}){1,6}', raw):
                raw = raw.replace('.', '')
            tokens = fundadores._amount(raw, minimum=1)
            if tokens > 100000000:
                raise ValueError
            limits[model] = tokens
    except ValueError:
        return HttpResponseBadRequest('Invalid limits. Nothing saved.' if get_language() == 'en'
                                      else 'Límites no válidos. No se ha guardado.')
    FounderModelLimits.objects.update_or_create(owner=request.user, defaults={'limits': limits})
    return redirect('project_founders', project.pk)
