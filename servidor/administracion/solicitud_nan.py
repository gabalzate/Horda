"""Buzón de consulta del titular; no concede permisos ni ejecuta llamadas."""
import hashlib
import json
import re
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST

from . import fundadores, plan_real
from .models import WebLaunchRequest


def modo_titular(user):
    from .selector_ejecutor import titular
    return user.is_authenticated and titular() == f'admin-{user.pk}'


def plan_titular(project):
    from .modelos_plan import MODELS
    from .models import FounderPlan
    saved = FounderPlan.objects.filter(owner_id=project.root.author_id[6:]).values_list('plan', flat=True).first()
    if isinstance(saved, dict) and any(isinstance(row, dict) and (not isinstance(row.get('model'), str) or row['model'] not in MODELS)
                                      for row in saved.values()):
        return {}, 'connection_models'
    try:
        from servidor.agentes.prueba_tokens import modelos_validos
        plan = plan_real.validar_plan(saved, plan_real.ORDEN, None, session_budget=True)
        if not modelos_validos({name: row['model'] for name, row in plan.items()}):
            return {}, 'connection_models'
        return plan, ''
    except ValueError:
        return {}, 'connection_plan'


def revision_plan(plan):
    return hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()


def enabled(project):
    return project and (getattr(settings, 'LA_HORDA_NAN_PROJECT', None) == project.pk or token_enabled(project.pk))


def token_enabled(project_id):
    from servidor.agentes.prueba_tokens import habilitado
    return habilitado(project_id)


def _vigente(row):
    now = timezone.now()
    if row.state == 'ready':
        return (row.requested_at <= now and row.observed_period_end is not None
                and now.timestamp() < row.observed_period_end)
    return row.state in ('pending', 'checking') and now < row.requested_at + timedelta(minutes=5)


def estado_web(user, project):
    if not enabled(project) or project.root.author_id != fundadores.require_administrator(user):
        return None
    row = WebLaunchRequest.objects.filter(owner=user, project=project).first()
    if not row:
        return 'new'
    if row.state in ('pending', 'checking', 'ready') and not _vigente(row):
        return 'expired'
    return row.state if row.state in ('pending','checking','ready','stopped') else 'error'


@never_cache
@require_POST
@csrf_protect
def solicitar(request, project_id):
    project = fundadores._owned(request, project_id)
    if not enabled(project):
        raise PermissionDenied
    data = request.POST
    names = ('Atlas', 'Nara')
    try:
        testing = token_enabled(project.pk)
        session = testing and data.getlist('session_budget') == ['1']
        dynamic = modo_titular(request.user)
        if dynamic:
            from .arranque_ejecutor import estado
            if not session or estado(request.user, project) != 'waiting':
                raise ValueError
            plan, error = plan_titular(project)
            if error == 'connection_models':
                return HttpResponseBadRequest('connection_models: Corrige los modelos. / Correct the models.')
            if error or data.getlist('plan_revision') != [revision_plan(plan)]:
                return HttpResponseBadRequest('connection_plan: Actualiza el plan. / Refresh the plan.')
        if session:
            if not dynamic:
                plan = plan_real.plan_sesion(project)
            if not isinstance(plan, dict) or not {'Atlas', 'Nara'} <= plan.keys() <= {'Atlas', 'Nara', 'Vega', 'Lira', 'Iris'}:
                raise ValueError
            names = tuple(plan)
        fields = {*names, 'consent', 'create'}
        if session:
            fields.add('session_budget')
        if dynamic:
            fields.add('plan_revision')
        if testing:
            fields.add('token_test')
        fundadores._real_fields(request, fields)
        if testing and data.getlist('token_test') != ['1']:
            raise ValueError
        if (request.GET or len(data.getlist('csrfmiddlewaretoken')) > 1
                or data['consent'] != 'CONSULTAR' or data['create'] != '1'
                or not all(re.fullmatch(r'[1-9][0-9]{0,18}', data[n]) for n in names)):
            raise ValueError
        limits = {n: int(data[n]) for n in names}
        if max(limits.values()) >= 2**63 or (session and any(limits[n] != plan[n]['tokens'] for n in names)):
            raise ValueError
    except ValueError:
        return HttpResponseBadRequest()
    try:
        models = {n: plan[n]['model'] for n in names} if session else plan_real.modelos_proyecto(project.pk)
    except ValueError:
        models = {}
    if set(models) != set(names):
        return HttpResponse("Revisa los modelos de Atlas y Nara. / Check the Atlas and Nara models.", status=409)
    with transaction.atomic():
        row, created = WebLaunchRequest.objects.select_for_update().get_or_create(
            owner=request.user, defaults=dict(token_test=testing, session_budget=session, project=project, individual=limits, models=models))
        if not created:
            if _vigente(row):
                return HttpResponse("Solicitud en curso. / Request in progress.", status=409)
            if row.session_budget:
                # Una parada del ejecutor no termina la sesión. La solicitud
                # pertenece al titular, incluso si el POST viene de otro proyecto.
                from servidor.agentes.models import SessionBudget
                from servidor.agentes.presupuesto_sesion import _ciclo
                anterior = SessionBudget.objects.filter(project_id=row.project_id, owner_id=row.owner_id).last()
                if anterior and _ciclo(anterior) in ('activa', 'pausada'):
                    return HttpResponse('Finaliza la sesión anterior. / End the previous session.', status=409)
            row.project, row.individual, row.models, row.state = project, limits, models, 'pending'
            row.token_test = testing
            row.session_budget = session
            row.error_code = ''
            row.observed_period_start = row.observed_period_end = None
            row.save()
    return redirect(reverse('project_founders', args=[project.pk]) + '#consulta-nan')
