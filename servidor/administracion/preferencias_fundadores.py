"""Preferencias de planificación: privadas por titular, separadas del permiso."""
import re

from django.http import HttpResponseBadRequest
from django.shortcuts import redirect
from django.utils.translation import get_language
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from kit.adaptadores.esquema_nan import EFFORTS, EsquemaNaN
from kit.adaptadores.nan_fundadores import PeticionPrivada
from servidor.agentes.presupuesto_real import PERFILES
from . import fundadores
from .modelos_plan import INCLUDED, MODELS
from .models import FounderPlan

NAMES = ("Atlas", "Nara", "Vega", "Lira", "Iris")


def plan_titular(user) -> dict:
    return FounderPlan.objects.filter(owner_id=user.pk).values_list("plan", flat=True).first() or {}


def _row(name, saved):
    if type(saved) is not dict:
        saved = {}
    model = saved.get('model', PERFILES.get(name))
    effort = saved.get('effort', '')
    tokens = saved.get('tokens', '')
    if (model not in MODELS or effort not in ('', *EFFORTS)
            or (saved and (type(tokens) is not int or not 0 < tokens < 2**63))):
        model, effort, tokens = None, '', ''
    row = dict(name=name, fixed=PERFILES.get(name), models=MODELS, included=INCLUDED, model=model,
               tokens=tokens, efforts=EFFORTS, effort=effort)
    if model in PERFILES.values() and tokens:
        # Ejemplo no enviable: sin pregunta real, con el plazo ya vencido.
        example = PeticionPrivada(model=model, messages=(('user', '…'),), request_id='preview',
                                  max_tokens=min(1024, tokens), limite=0)
        row['preview'] = EsquemaNaN(effort or None).codificar(example).decode('utf-8')
    return row


def manage(request, project_id):
    if request.user.is_authenticated:
        saved = plan_titular(request.user)
        if type(saved) is not dict:
            saved = {}
        request.founder_plan = [_row(n, saved.get(n, {})) for n in NAMES]
        forecasts = [row['tokens'] for row in request.founder_plan if row['name'] in PERFILES]
        if all(forecasts):
            request.founder_pair_tokens = sum(forecasts)
            request.founder_forecast = min(forecasts)
    return fundadores.manage(request, project_id)


@never_cache
@require_POST
def save(request, project_id):
    project = fundadores._owned(request, project_id)
    plan = {}
    try:
        required = {f"{field}_{n}" for field in ("model", "tokens") for n in PERFILES}
        allowed = {f"{field}_{n}" for field in ("model", "tokens", "effort") for n in NAMES}
        fundadores._real_fields(request, required, allowed)
        for n in NAMES:
            model = request.POST.get(f"model_{n}", "")
            if not model and n not in PERFILES:
                continue
            effort = request.POST.get(f'effort_{n}', '')
            if model not in MODELS or (effort and effort not in EFFORTS):
                raise ValueError
            tokens = request.POST.get(f"tokens_{n}", "")
            if re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{3}){1,6}", tokens):
                tokens = tokens.replace(".", "")
            plan[n] = dict(model=model, effort=effort,
                           tokens=fundadores._amount(tokens, minimum=1))
    except ValueError:
        return HttpResponseBadRequest("Invalid plan. Nothing saved." if get_language() == "en"
                                      else "Plan no válido. No se ha guardado.")
    FounderPlan.objects.update_or_create(owner=request.user, defaults={"plan": plan})
    return redirect("project_founders", project.pk)
