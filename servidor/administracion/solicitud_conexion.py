"""Selección temporal de proyecto; no concede permisos de ejecución."""
from datetime import timedelta

from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST

from . import fundadores
from .models import ConnectionRequest


def solicitud_vigente(user):
    if not getattr(user, "is_authenticated", False):
        return None
    now = timezone.now()
    return ConnectionRequest.objects.filter(
        owner=user, requested_at__range=(now - timedelta(minutes=5), now),
    ).values_list("project_id", "requested_at").first()


@never_cache
@require_POST
@csrf_protect
def solicitar(request, project_id):
    project = fundadores._owned(request, project_id)
    from .selector_ejecutor import titular
    if titular():
        return HttpResponse('Usa Comprobar conexiones. / Use Check connections.', status=409)
    try:
        fundadores._real_fields(request, set())
    except fundadores.MalformedRequest:
        return HttpResponseBadRequest()
    ConnectionRequest.objects.update_or_create(owner=request.user, defaults={"project": project})
    return redirect(reverse("project_founders", args=[project.pk]) + "#sesion-privada")
