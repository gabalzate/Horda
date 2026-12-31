"""Comprobación local de La Horda."""

from django.db import DatabaseError
from django.contrib.auth.views import LoginView, LogoutView
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import render
from django.urls import path, reverse
from django.utils.cache import add_never_cache_headers
from django.views.defaults import permission_denied
from django.views.i18n import set_language
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from .comprobacion import reciente
from .administracion import fundadores, limites_modelos, manual_agentes, preferencias_fundadores, solicitud_conexion, vistas


def handler403(request, exception):
    """Un rechazo en el portal no debe repetir la acción ni revelar su destino."""
    management = {"new_project", "ontology", "founders", "project_founders", "start_research",
                  "connect_real", "prepare_real", "start_real", "revoke_real", "control", "private_help", "follow_up"}
    if (not request.resolver_match or request.resolver_match.url_name not in management
            or not request.accepts("text/html") or request.content_type == "application/json"):
        return permission_denied(request, exception)
    response = render(request, "portal/denegado.html", {"language_path": reverse("home")}, status=403)
    add_never_cache_headers(response)
    return response


@never_cache
@require_safe
def comprobar(request):
    if request.META.get("REMOTE_ADDR") not in ("127.0.0.1", "::1"):
        return HttpResponseForbidden()
    try:
        marca = reciente()
    except DatabaseError:
        marca = None
    if not marca:
        return JsonResponse({"estado": "sin marca reciente"}, status=503)
    return JsonResponse({"estado": "ok", "marca": marca})


from .administracion import arranque_ejecutor

urlpatterns = [
    path('gestion/p/<slug:project_id>/fundadores/arrancar/', arranque_ejecutor.iniciar, name='start_executor'),
    path('gestion/p/<slug:project_id>/fundadores/detener/', arranque_ejecutor.detener, name='stop_executor'),
    path('gestion/p/<slug:project_id>/fundadores/solicitud-nan/', arranque_ejecutor.solicitar, name='request_nan'),
    path("manual/", manual_agentes.manual, name="agent_manual"),
    path("manual/kit.zip", manual_agentes.kit, name="agent_kit"),
    path("idioma/", set_language, name="language"),
    path("comprobar/", comprobar),
    path("", vistas.home, name="home"),
    path("entrar/", LoginView.as_view(template_name="portal/entrar.html"), name="login"),
    path("salir/", LogoutView.as_view(), name="logout"),
    path("nueva/", vistas.new_project, name="new_project"),
    path("gestion/ontologia/", vistas.ontology, name="ontology"),
    path("gestion/fundadores/", fundadores.manage, name="founders"),
    path("gestion/p/<slug:project_id>/fundadores/", limites_modelos.manage, name="project_founders"),
    path("gestion/p/<slug:project_id>/fundadores/limites-modelos/", limites_modelos.save, name="founder_model_limits"),
    path("gestion/p/<slug:project_id>/fundadores/preferencias/", preferencias_fundadores.save, name="founder_preferences"),
    path("gestion/p/<slug:project_id>/fundadores/solicitud-conexion/", solicitud_conexion.solicitar, name="request_connection"),
    path("gestion/p/<slug:project_id>/iniciar/", fundadores.start, name="start_research"),
    path("gestion/p/<slug:project_id>/real/conectar/", fundadores.connect_real, name="connect_real"),
    path("gestion/p/<slug:project_id>/real/preparar/", fundadores.prepare_real, name="prepare_real"),
    path("gestion/p/<slug:project_id>/fundadores/sesion/", fundadores.control_sesion, name="control_sesion"),
    path("gestion/p/<slug:project_id>/real/iniciar/", fundadores.start_real, name="start_real"),
    path("gestion/p/<slug:project_id>/real/revocar/", fundadores.revoke_real, name="revoke_real"),
    path("p/<slug:project_id>/", vistas.project, name="project"),
    path("p/<slug:project_id>/canal/<slug:question_id>/<int:version>/",
         vistas.channel_updates, name="channel_updates"),
    path("p/<slug:project_id>/biblioteca/", vistas.findings, name="library"),
    path("p/<slug:project_id>/hallazgos/<uuid:finding_id>/", vistas.findings, name="finding"),
    path("p/<slug:project_id>/publicacion/", vistas.edition, name="publication"),
    path("p/<slug:project_id>/borrador/", vistas.edition, {"draft": True}, name="draft"),
    path("p/<slug:project_id>/ediciones/<slug:edition_id>/", vistas.edition, name="edition"),
    path("p/<slug:project_id>/ediciones/<slug:edition_id>/descarga/<slug:fmt>/", vistas.download,
         name="download"),
    path("p/<slug:project_id>/seguimiento/<uuid:tracking_id>/", vistas.tracking, name="tracking"),
    path("p/<slug:project_id>/aportar/<slug:event_id>/", vistas.contribute, name="contribute"),
    path("p/<slug:project_id>/ayuda/<slug:request_id>/<slug:event_id>/", vistas.contribute, name="respond"),
    path("fuentes/<uuid:source_id>/", vistas.source, name="source"),
    path("fuentes/<uuid:source_id>/informe/retirar/", vistas.withdraw_report, name="withdraw_report"),
    path("fuentes/<uuid:source_id>/completar/", vistas.clarify, name="clarify"),
    path("gestion/fuentes/<uuid:source_id>/", vistas.follow_up, name="follow_up"),
    path("gestion/p/<slug:project_id>/", vistas.control, name="control"),
    path("gestion/p/<slug:project_id>/ayuda/<slug:request_id>/", vistas.private_help, name="private_help"),
]
