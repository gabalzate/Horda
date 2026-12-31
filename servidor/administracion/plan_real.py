"""Selección del titular y modelos vinculados al proyecto, sin tomar cerrojos."""
from kit.adaptadores.esquema_nan import EFFORTS
from servidor.agentes import fundadores
from servidor.agentes.catalogo import FOUNDERS
from .modelos_plan import MODELS
from .models import FounderPlan, Project


def par_valido(models, defaults):
    return (bool(defaults) and type(models) is dict and models.keys() == defaults.keys() == {'Atlas', 'Nara'}
            and all(value in MODELS for value in models.values()))


ORDEN = ('Atlas', 'Nara', 'Vega', 'Lira', 'Iris')


def modelos_sesion(models):
    return (type(models) is dict and {'Atlas', 'Nara'} <= models.keys() <= set(ORDEN)
            and all(value in MODELS for value in models.values()))


def validar_plan(plan, names, defaults, *, session_budget=False):
    if type(plan) is not dict or not {'Atlas', 'Nara'} <= plan.keys() <= set(names):
        raise ValueError('founder_plan_invalid')
    for row in plan.values():
        if (type(row) is not dict or row.keys() != {'model', 'effort', 'tokens'}
                or row['model'] not in MODELS or type(row['effort']) is not str
                or (row['effort'] and row['effort'] not in EFFORTS)
                or type(row['tokens']) is not int or not 0 < row['tokens'] < 2**63):
            raise ValueError('founder_plan_invalid')
    return {name: plan[name].copy() for name in (ORDEN if session_budget else ORDEN[:2]) if name in plan}


def plan_sesion(project):
    plan = plan_proyecto(project, None, session_budget=True)
    if plan is None:
        raise ValueError('founder_plan_invalid')
    return plan


def plan_proyecto(project, defaults, *, session_budget=False):
    actor = project.root.author_id
    if project.root.project_id != project.pk or not actor.startswith('admin-'):
        raise ValueError('founder_plan_invalid')
    row = FounderPlan.objects.filter(owner_id=actor[6:]).only('plan').first()
    return None if row is None else validar_plan(row.plan, FOUNDERS, defaults, session_budget=session_budget)


def seleccion_proyecto(project_id, defaults, *, book=None) -> dict:
    """Pareja vinculada o planificada, no necesariamente ejecutable."""
    project = Project.objects.select_related('root').get(pk=project_id)
    if book is None:
        book = fundadores._Book(None)
    binding = book.project_profiles.get(project_id)
    if binding is not None and binding != {}:
        if (type(binding) is not dict or binding.get('project_id') != project_id
                or not (modelos_sesion(binding.get('models')) if binding.get('session_budget') is True
                        else par_valido(binding.get('models'), defaults))):
            return {}
        return dict(binding['models'])
    plan = plan_proyecto(project, defaults)
    return defaults if plan is None else {n: row['model'] for n, row in plan.items()}


def modelos_proyecto(project_id, *, book=None) -> dict:
    from .activacion_real import _modo_perfiles
    defaults = _modo_perfiles()
    if not defaults:
        return {}
    selected = seleccion_proyecto(project_id, defaults, book=book)
    return selected if modelos_sesion(selected) else {}
