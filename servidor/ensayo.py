"""Configuración exclusiva del ensayo local de La Horda."""

import os
import secrets

from herramientas.postgresql import Cluster
from servidor.portal import (CSRF_COOKIE_NAME, LANGUAGE_CODE, LANGUAGES, LANGUAGE_COOKIE_NAME,
                             LOGIN_REDIRECT_URL,
                             LOGOUT_REDIRECT_URL, MIDDLEWARE, SESSION_COOKIE_NAME,
                             TEMPLATES, WEB_APPS)


# Estos procesos son exclusivos del ensayo. libpq también interpreta
# PGHOSTADDR, PGSERVICE y otros valores aunque se indique un socket.
for name in tuple(os.environ):
    if name.startswith("PG"):
        del os.environ[name]

SECRET_KEY = secrets.token_urlsafe(48)
DEBUG = False
# Solo muestra el formulario; el ejecutor privado se habilita por separado.
LA_HORDA_NAN_TOKEN_TEST = os.environ.get("LA_HORDA_NAN_TOKEN_TEST") == "1"
LA_HORDA_NAN_OWNER = os.environ.get("LA_HORDA_NAN_OWNER")
LA_HORDA_NAN_PROJECT = os.environ.get("LA_HORDA_NAN_PROJECT")
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "[::1]"]
ROOT_URLCONF = "servidor.urls"
INSTALLED_APPS = [
    *WEB_APPS,
    "servidor.investigacion",
    "servidor.agentes",
    "servidor.conocimiento",
    "servidor.integridad",
    "servidor.telemetria",
    "servidor.administracion",
]

_params = Cluster().connection()
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": _params["dbname"],
        "HOST": _params["host"],
        "PORT": _params["port"],
        "USER": _params["user"],
        "OPTIONS": {"passfile": os.devnull + "/sin-clave", "connect_timeout": 3},
    }
}
