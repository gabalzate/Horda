"""T031. Ensayos del transporte instalado con el cliente Django y cortes de tubería."""

import subprocess
from threading import RLock

from kit.adaptadores.tuberias import Pipes as _Pipes, decode
from kit.nucleo.intercambio import _program as _program, _rest_request, exchange


_ROUTES = RLock()


def _rest(pipe, op, dispatch):
    from django.test import Client, override_settings
    from servidor.agentes.transportes import create_rest_urls

    request = _rest_request(pipe, "/api/v1/" + op)

    class Routes:
        urlpatterns = create_rest_urls(dispatch)

    # URLconfs temporales en un proceso de pruebas sin tráfico de usuarios.
    with _ROUTES, override_settings(ROOT_URLCONF=Routes):
        response = Client(HTTP_HOST="localhost").post(
            request["path"], request["body"], content_type="application/json")
        if response.status_code != 200 or response.get("Content-Type", "").partition(";")[0] != "application/json":
            raise OSError("Error del transporte REST")
        try:
            body = decode(response.content.decode("utf-8"))
        except (ValueError, RecursionError):
            raise OSError("JSON de respuesta REST no válido") from None
        pipe.send(dict(status=response.status_code, body=body))


def call(root, trust, transport, op, envelope, dispatch, *, disconnect_after_request=False):
    return exchange(root, trust, transport, op, envelope, dispatch, rest=_rest,
                    disconnect_after_request=disconnect_after_request, pipes=_Pipes, popen=subprocess.Popen)
