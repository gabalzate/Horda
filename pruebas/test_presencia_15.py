"""La Horda · F12 · Presencia del ejecutor vista desde otro proceso.

Cada consulta del portal arranca con caché vacía y solo comparte la base
SQLite temporal. El libro, el alta, las identidades y los enlaces son los
del producto. Las tarifas, el reloj del kit y el transporte son ficticios.
Los hijos rechazan cualquier socket de red: solo se comunican por la base.
Sus salidas no pueden contener entradas del titular, rutas privadas ni
datos del proveedor, ni siquiera al informar de un transporte bloqueado.
"""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import time
from types import MappingProxyType
import unittest
from unittest.mock import patch
from uuid import uuid4

PREGUNTA = "¿Qué sala tiene el turno"
CLAVE = "sk-ficticia-f12-no-debe-salir"
PROVEEDOR = "proveedor-ficticio"
DESTINO_PRIVADO = "https://api.nan.builders/v1/chat/completions"


def _privados(carpeta):
    """Textos que ninguna salida del ejecutor ni del portal puede mostrar."""
    return (str(carpeta), carpeta.name, PREGUNTA, CLAVE, PROVEEDOR, DESTINO_PRIVADO, "nan.builders")


def _sin_privados(caso, texto, carpeta, *extra):
    for privado in (*_privados(carpeta), *extra):
        caso.assertNotIn(privado, texto)


def _sin_tcp():
    """Rechazar en este proceso cualquier socket que no sea Unix, incluso de bajo nivel."""
    import socket

    intentos = []
    red = {socket.AF_INET, socket.AF_INET6, -1}

    def vigilar(evento, args):
        if ((evento == "socket.__new__" and args[1] in red)
                or evento in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex")
                or (evento in ("socket.connect", "socket.bind", "socket.sendto")
                    and type(args[1]) is tuple)):
            intentos.append(evento)
            raise PermissionError("Red no autorizada en F12")

    sys.addaudithook(vigilar)
    return intentos


def _proceso(caso, carpeta, papel, **datos):
    hijo = subprocess.run(
        [sys.executable, "-B", "-m", "pruebas.test_presencia_15", papel],
        cwd=Path(__file__).resolve().parents[1],
        env=dict(PATH=os.defpath, HOME=str(carpeta), TMPDIR=str(carpeta), LA_HORDA_SOLO_FICTICIOS="1"),
        input=json.dumps(datos), capture_output=True, text=True,
        timeout=90 if papel == "ejecutor" else 15)
    caso.assertEqual(hijo.returncode, 0, hijo.stderr[-3500:])
    caso.assertIn("Comprobación terminada " + papel, hijo.stdout.splitlines())
    # La única salida es la constancia final. Nada privado en stdout ni en stderr.
    caso.assertEqual(hijo.stdout, "Comprobación terminada " + papel + "\n")
    _sin_privados(caso, hijo.stdout + hijo.stderr, carpeta, *datos.get("ids", {}).values())


class PresenciaEntreProcesos(unittest.TestCase):
    def test_alta_latido_caducidad_cierre_reconexion_y_perdida_de_acceso(self):
        with tempfile.TemporaryDirectory() as carpeta:
            _proceso(self, Path(carpeta).resolve(), "ejecutor")

    def test_el_hijo_rechaza_la_red_y_lo_declara(self):
        # Contraprueba del vigilante: un intento TCP falla y el hijo no termina bien.
        with tempfile.TemporaryDirectory() as carpeta:
            hijo = subprocess.run(
                [sys.executable, "-B", "-m", "pruebas.test_presencia_15", "red"],
                cwd=Path(__file__).resolve().parents[1],
                env=dict(PATH=os.defpath, HOME=carpeta, TMPDIR=carpeta, LA_HORDA_SOLO_FICTICIOS="1"),
                capture_output=True, text=True, timeout=15)
        self.assertEqual(hijo.returncode, 0, hijo.stderr[-3500:])
        self.assertEqual(hijo.stdout, "Red rechazada\n")


def _portal(caso, proyecto, otro, contacto=None, retirar=False, ids=None):
    from django.contrib.auth import get_user_model
    from kit import cliente
    from servidor.administracion import activacion_real as portal
    from servidor.administracion.models import Project
    from servidor.agentes.models import FounderAttempt, FounderEvent

    titular = get_user_model().objects.get(username="titular-ficticio")
    raiz = Project.objects.get(pk=proyecto).root_id
    caso.assertIsNone(portal.permiso(proyecto, raiz, user=titular))
    caso.assertFalse(FounderAttempt.objects.exists())
    caso.assertEqual(portal.presencia(otro, user=titular), [])
    fichas = portal.presencia(proyecto, user=titular)
    if contacto is None:
        caso.assertEqual(fichas, [])
        return

    # Las huellas se leen del alta persistida, nunca del proceso ejecutor.
    ids_alta = FounderEvent.objects.get(kind="connect").data["identities"]
    # El portal ve las mismas identidades que el ejecutor conserva entre conexiones.
    caso.assertEqual({nombre: ids_alta[nombre] for nombre in ("Atlas", "Nara")}, ids)
    ids = ids_alta
    limite = contacto + int(cliente.MAX_SILENCE.total_seconds()) + 1
    esperadas = [
        dict(name=nombre, model=modelo, agent_id=ids[nombre], expires_at=limite)
        for nombre, modelo in (("Atlas", "deepseek-v4-flash"), ("Nara", "qwen4-max"))]
    caso.assertCountEqual(fichas, esperadas)
    caso.assertCountEqual(portal.presencia(proyecto, user=titular, now=limite - 1), esperadas)
    caso.assertEqual(portal.presencia(proyecto, user=titular, now=limite), [])
    if retirar:
        # Invalidar el acceso de la sesión existente desde el otro proceso.
        titular.set_unusable_password()
        titular.save(update_fields=["password"])


def _ejecutor(caso, carpeta):
    from django.contrib.auth import get_user_model
    from django.core.management import call_command
    from pruebas.test_identidades_15 import ficha
    from servidor.administracion.proyectos import activate
    from servidor.agentes import catalogo, conexion_real as real
    from servidor.agentes.models import FounderAttempt, FounderEvent

    call_command("migrate", verbosity=0, interactive=False)
    titular = get_user_model().objects.create(username="titular-ficticio", is_active=True, is_superuser=True)
    proyecto, otro = [activate(user=titular, question=f"¿Qué sala tiene el turno {n}?", attempt=uuid4())
                      for n in (1, 2)]
    servicios = real._servicios(proyecto.pk, titular)
    destino = carpeta / "perfiles"
    ahora = int(time())
    fondo = ficha(period_start=ahora - 60, period_end=ahora + 3600)
    tarifas = MappingProxyType({
        (modelo, version): dict(provider="proveedor-ficticio", start=ahora - 120, end=ahora + 7200,
                                rate=dict(version=version, input=1, cache=1, output=1))
        for modelo, version in fondo["versions"].items()})
    envios = []

    def transporte(peticion):
        envios.append(True)
        raise AssertionError("Envío sin autorización de P1")

    transporte.ficticio = transporte.local_only = True

    def comprobar(contacto=None, *, retirar=False):
        _proceso(caso, carpeta, "portal", proyecto=proyecto.pk, otro=otro.pk, contacto=contacto,
                 retirar=retirar, ids=identidades)

    def esperar(trabajador):
        caso.assertEqual(trabajador.paso()["state"], "waiting")
        for clave in ("identidades", "presencia", "transporte", "fondo"):
            caso.assertTrue(trabajador.estados[clave]["ready"], clave)
        caso.assertFalse(trabajador.estados["permiso"]["ready"])
        caso.assertEqual(envios, [])
        return {nombre: enlace.agent_id for nombre, enlace in trabajador.links.items()}

    intentos_bloqueado = []

    def bloqueado(peticion):
        intentos_bloqueado.append(True)
        raise AssertionError("Un transporte sin acreditar nunca se invoca")

    # Datos privados al alcance del doble: el diagnóstico no puede repetirlos.
    bloqueado.destino, bloqueado.clave, bloqueado.proveedor = DESTINO_PRIVADO, CLAVE, PROVEEDOR
    bloqueado.__qualname__ = bloqueado.__name__ = PREGUNTA

    def atender_una_vez(trabajador):
        salida, vueltas = StringIO(), []
        with redirect_stdout(salida):
            real.atender(trabajador, lambda: len(vueltas) > 0, dormir=vueltas.append)
        caso.assertEqual(len(vueltas), 1)
        return salida.getvalue()

    # Fechar los contactos en segundos ya transcurridos. El libro conserva su reloj.
    with (patch.object(catalogo, "PROVIDER_RATES", tarifas),
          patch.object(real, "time", return_value=ahora - 10) as reloj):
        with real.conectado(destino, user=titular, servicios=servicios,
                            fondo=fondo, transporte=transporte) as trabajador:
            identidades = esperar(trabajador)
            comprobar(ahora - 10)
            reloj.return_value = ahora - 5
            with patch.object(real, "monotonic", return_value=trabajador.renovado + trabajador.intervalo):
                caso.assertEqual(esperar(trabajador), identidades)
            comprobar(ahora - 5)
        comprobar()
        # Transporte sin acreditar: bloqueo preciso, mismas identidades, cero envíos.
        reloj.return_value = ahora - 3
        with real.conectado(destino, user=titular, servicios=servicios, transporte=bloqueado) as parado:
            caso.assertEqual(parado.paso(), dict(state="waiting", reason="Esperando el inicio de P1 en el portal"))
            caso.assertEqual(parado.estados["transporte"],
                             dict(ready=False, reason="Solo se admiten dobles ficticios"))
            for clave in ("identidades", "presencia", "fondo"):
                caso.assertTrue(parado.estados[clave]["ready"], clave)
            caso.assertEqual({n: e.agent_id for n, e in parado.links.items()}, identidades)
            comprobar(ahora - 3)
            consola = atender_una_vez(parado)
            caso.assertIn("Transporte · Solo se admiten dobles ficticios", consola.splitlines())
            caso.assertIn("La Horda · En espera · Esperando el inicio de P1 en el portal", consola.splitlines())
            _sin_privados(caso, consola + repr(parado.estados), carpeta, *identidades.values())
        caso.assertEqual(intentos_bloqueado, [])
        # Sin transporte explícito, el modo solo ficticios bloquea el real con su motivo.
        caso.assertEqual(real.estado_transporte(None), dict(ready=False, reason="Modo solo ficticios"))
        comprobar()
        reloj.return_value = ahora
        with real.conectado(destino, user=titular, servicios=servicios, transporte=transporte) as nuevo:
            caso.assertEqual(esperar(nuevo), identidades)
            comprobar(ahora, retirar=True)
            with caso.assertRaisesRegex(real.Impedimento, "acceso del titular") as perdida:
                nuevo.paso()
            _sin_privados(caso, str(perdida.exception), carpeta, *identidades.values())
    caso.assertEqual(FounderEvent.objects.filter(kind="connect").count(), 1)
    caso.assertEqual(FounderEvent.objects.get(kind="connect").data["identities"]["Atlas"], identidades["Atlas"])
    caso.assertFalse(FounderAttempt.objects.exists())
    caso.assertEqual(envios, [])
    caso.assertEqual(intentos_bloqueado, [])


if __name__ == "__main__":
    intentos_red = _sin_tcp()
    if sys.argv[1:] == ["red"]:
        import socket
        try:
            socket.create_connection(("127.0.0.1", 9), timeout=1)
        except PermissionError:
            pass
        if intentos_red:
            print("Red rechazada")
        raise SystemExit(0)

    from pruebas.test_identidades_15 import _base_privada

    raiz = Path(os.environ["TMPDIR"])
    with _base_privada(raiz):
        if sys.argv[1:] == ["ejecutor"]:
            _ejecutor(unittest.TestCase(), raiz)
        elif sys.argv[1:] == ["portal"]:
            _portal(unittest.TestCase(), **json.load(sys.stdin))
        else:
            raise SystemExit("Se requiere el proceso privado de la prueba")
    if intentos_red:
        raise SystemExit("Se intentó abrir la red: " + ", ".join(sorted(set(intentos_red))))
    print("Comprobación terminada " + sys.argv[1])
