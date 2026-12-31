"""Preferencias de planificación: privadas por titular, separadas del permiso."""
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect
from django.utils.translation import get_language
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from kit.adaptadores.esquema_nan import EFFORTS, EsquemaNaN
from kit.adaptadores.nan_fundadores import PeticionPrivada
from servidor.agentes.presupuesto_real import PERFILES
from servidor.agentes.tarifas_nan import coste, techo
from . import fundadores
from .models import FounderPlan

NAMES = ("Atlas", "Nara", "Vega", "Lira", "Iris")
MODELS = tuple(PERFILES.values())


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
    row = dict(name=name, fixed=PERFILES.get(name), models=MODELS, model=model,
               tokens=tokens, efforts=EFFORTS, effort=effort)
    if model and tokens:
        # Ejemplo no enviable: sin pregunta real, con el plazo ya vencido.
        example = PeticionPrivada(model=model, messages=(('user', '…'),), request_id='preview',
                                  max_tokens=min(1024, tokens), limite=0)
        row['preview'] = EsquemaNaN(effort or None).codificar(example).decode('utf-8')
        row['credits'] = format(techo(model, tokens), '.6f')
        if get_language() == 'es':
            row['credits'] = row['credits'].replace('.', ',')
    return row


def _prices(model):
    def per_million(fresh=0, cached=0, output=0):
        price = coste(model, input_tokens=fresh, cache_tokens=cached, output_tokens=output)
        value = format(price, 'f').rstrip('0').rstrip('.')
        return value.replace('.', ',') if get_language() == 'es' else value

    return dict(model=model, fresh=per_million(fresh=1_000_000),
                cached=per_million(cached=1_000_000), output=per_million(output=1_000_000))


def manage(request, project_id):
    if request.user.is_authenticated:
        request.founder_rates = [_prices(model) for model in MODELS]
        saved = plan_titular(request.user)
        if type(saved) is not dict:
            saved = {}
        request.founder_plan = [_row(n, saved.get(n, {})) for n in NAMES]
        forecasts = [row['tokens'] for row in request.founder_plan if row['name'] in PERFILES]
        if all(forecasts):
            request.founder_forecast = min(forecasts)
    return fundadores.manage(request, project_id)


@never_cache
@require_POST
def save(request, project_id):
    project = fundadores._owned(request, project_id)
    plan = {}
    try:
        fundadores._real_fields(request, {f"{field}_{n}" for field in ("model", "tokens") for n in NAMES},
                               {f'effort_{n}' for n in NAMES})
        for n in NAMES:
            model = request.POST[f"model_{n}"]
            effort = request.POST.get(f'effort_{n}', '')
            if model not in MODELS or (effort and effort not in EFFORTS):
                raise ValueError
            plan[n] = dict(model=model, effort=effort,
                           tokens=fundadores._amount(request.POST[f"tokens_{n}"], minimum=1))
    except ValueError:
        return HttpResponseBadRequest("Invalid plan. Nothing saved." if get_language() == "en"
                                      else "Plan no válido. No se ha guardado.")
    FounderPlan.objects.update_or_create(owner=request.user, defaults={"plan": plan})
    return redirect("project_founders", project.pk)
