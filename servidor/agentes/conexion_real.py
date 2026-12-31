"""La Horda · Ejecutor privado de Atlas y Nara para los permisos del portal.

Arranque, en la terminal del titular y con el portal local en marcha::

    python -m servidor.agentes.conexion_real --proyecto ID --directorio RUTA --comprobar
    python -m servidor.agentes.conexion_real --proyecto ID --directorio RUTA

Recorrido:

1. ``--comprobar`` muestra los estados y termina. No crea identidades, no
   registra presencia y no envía nada.
2. Sin esa opción, el proceso identifica a Atlas y Nara. Si el periodo ya está acreditado,
   registra su presencia en el proyecto y la renueva. Si no consta, solo prepara
   y vigila los perfiles locales: no los vincula al libro, no registra presencia
   y no trabaja. Conectar no autoriza ni arranca.
3. El titular fija los límites e inicia P1 en el portal. El proceso espera ese
   permiso, lo relee antes de cada paso y deja de trabajar si se retira.
4. Ctrl+C desconecta al terminar el paso en curso y retira la presencia.

Los límites se acreditan aparte, si el titular elige ``CONECTAR CON LÍMITES``.
Se piden entonces los datos no secretos del periodo y se preparan las cinco
identidades fundadoras. Vega, Lira e Iris solo figuran en el registro del periodo: no se
vinculan ni trabajan. Acreditar los límites no inicia P1 ni repone saldo.
Si Atlas y Nara ya se conectaron sin acreditar el periodo, usa su mismo directorio. Cuando faltan
en el indicado y no constan antecedentes, la terminal exige escribir
``IDENTIDADES NUEVAS`` para crearlos, se acredite o no el periodo.
Esa decisión se contrasta de nuevo con el directorio ya bloqueado. Si los perfiles
cambiaron desde la comprobación, la conexión se rechaza sin crear ninguno.
Un perfil cuenta como presente solo si su selección, su marcador y su clave coinciden
con la huella guardada. Si el contenido no lo acredita, se bloquea sin preguntar,
abrir ni crear perfiles, también con ``--comprobar``.
Tras la última apertura se comprueban juntos los perfiles y se mantienen sus
bloqueos de lectura hasta terminar la preparación local o el alta del periodo.
Antes de anotar la pareja se vuelve a verificar la sesión del titular.
``--comprobar`` solo lee las huellas y no abre ningún perfil.
Una identidad nueva se genera en una carpeta privada aparte y se publica de una vez.
Si entretanto apareció otra en su lugar, se conserva la que apareció y se rechaza la conexión.
La primera conexión sin acreditar el periodo anota las dos huellas en la base compartida antes de
entregarlas, en una transacción que rechaza otra pareja con cualquier motor. Las
siguientes, se acredite o no el periodo, exigen esa misma pareja y se bloquean si constan
varias. En una base en memoria la constancia dura lo mismo que la base. No se conecta
dentro de una transacción ajena: revertirla borraría la constancia ya utilizada. En
SQLite y PostgreSQL se detecta también la que se abrió directamente con SQL.
Además, los procesos se excluyen sobre el propio archivo de SQLite o con un bloqueo
consultivo de PostgreSQL. Solo la primera alta del periodo exige esa exclusión.
Si el motor no puede revertir la creación de tablas, la preparación local sin
acreditar el periodo requiere que la tabla de constancias ya exista. El archivo contiguo con
el sufijo ``.fundadores`` solo se lee, por si una versión anterior anotó allí su
pareja. ``--comprobar`` contrasta los mismos antecedentes, sin escribir.
Un periodo ya acreditado, también por otra vía, no exime de ese contraste: si sus huellas
de Atlas y Nara contradicen un antecedente, ningún directorio conecta. La falta de
antecedentes no impide reconectar una instalación histórica. Si el último alta no
conserva las cinco identidades, válidas y distintas, se bloquea sin preparar perfiles.
Tras confirmar la pareja sin acreditar el periodo, el ejecutor toma el bloqueo del libro que
usa el alta independiente. Contrasta de nuevo las huellas y mantiene el bloqueo
hasta acreditar ambos perfiles locales. Lo libera antes de entregar el trabajador.
Si el periodo se acredita después, hay que volver a conectar: la preparación local
nunca se convierte por sí sola en una conexión.

El directorio privado queda fuera del proyecto. La contraseña local se escribe
oculta. No hay opción para claves y los argumentos rechazados no se repiten en
la salida. Este módulo no lee credenciales de proveedores.

Límite: el transporte real sigue bloqueado mientras
``kit.adaptadores.nan_fundadores.FALTANTES`` tenga requisitos pendientes.
Hasta entonces el proceso solo registra presencia. La línea de órdenes no
admite dobles: solo se inyectan en pruebas aisladas.

``DJANGO_SETTINGS_MODULE`` se respeta si ya está definido. En su ausencia se
usa la configuración local ``servidor.ensayo``.
"""

import argparse
from contextlib import ExitStack, contextmanager, nullcontext
from copy import copy
from datetime import UTC, datetime
import errno
import fcntl
from inspect import getattr_static
import json
import os
from pathlib import Path
import re
import stat
import sys
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread, get_ident
from time import monotonic, sleep, time
from types import MethodType, SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

from kit.adaptadores import nan_fundadores
from . import presupuesto_real
from .presupuesto_real import perfiles

RAIZ = Path(__file__).resolve().parents[2]
LATIDO_SEGUNDOS = 25
ESTADOS_PASO = frozenset({"waiting", "blocked", "proposed", "revealed", "discussed",
                          "split", "atomic", "published", "idle"})
AVANCES = frozenset({"proposed", "revealed", "discussed", "split", "atomic", "published"})
ETIQUETAS = {
    "identidades": "Identidades",
    "presencia": "Presencia",
    "transporte": "Transporte",
    "fondo": "Límites",
    "permiso": "Permiso",
}
TEXTOS = {
    "waiting": "En espera",
    "blocked": "Bloqueado. Revisa los estados y las reservas en el portal",
    "proposed": "Se guardó una propuesta independiente",
    "revealed": "Se abrieron las dos propuestas",
    "discussed": "Se registró la crítica",
    "split": "Se dividió la pregunta",
    "atomic": "Se registró una pregunta atómica",
    "published": "Ya se pueden consultar las ofertas",
    "idle": "Sin turnos disponibles",
}
# Únicos motivos externos que se muestran. Cualquier otro texto se descarta.
MOTIVOS = {
    "uncertain_result": "Resultado incierto. Se conserva la reserva sin reenvío.",
    "fund_not_configured": "Falta configurar los límites o su periodo no está vigente",
    "cannot_prevent_top_up": "No consta que las recargas estén excluidas",
    "unknown_balance": "Falta acreditar el saldo incluido",
    "project_profiles_missing": "Faltan los perfiles del proyecto",
    "daily_limit_missing": "Falta el límite diario",
    "individual_limit_missing": "Falta un límite individual válido",
    "unverified_rate": "Falta verificar la tarifa y su versión",
}
MOTIVO_RESERVADO = "Consulta el detalle en el portal"
DIRECTORIO_ORIGINAL = "Utiliza el directorio original de los fundadores"
PERFILES_CAMBIADOS = "Los perfiles locales cambiaron tras la comprobación. Revisa el directorio y vuelve a conectar"
PERFIL_INDETERMINADO = "No se puede acreditar la identidad de un perfil local. Revisa el directorio antes de conectar"
ANTECEDENTES_AMBIGUOS = "Hay conexiones anteriores contradictorias de Atlas y Nara. Revísalas antes de conectar"
CONSTANCIA_INVALIDA = "La constancia de las conexiones anteriores no es válida. Revísala antes de conectar"
IDENTIDADES_INVALIDAS = "El registro del periodo no conserva cinco identidades válidas y distintas. Revísalo antes de conectar"
BASE_SIN_EXCLUSION = "Esta base no garantiza la exclusión necesaria para acreditar los límites"
EXCLUSION_PERDIDA = "Se perdió la exclusión de la base compartida durante la conexión. Vuelve a conectar"
TRANSACCION_ABIERTA = "Hay una transacción pendiente en la base compartida. Ciérrala antes de conectar"
PREPARACION_LOCAL = "Solo hay preparación local. Acredita los límites y vuelve a conectar"
FONDO_RECIENTE = "El periodo se acreditó durante la preparación local. Vuelve a conectar"
# Tabla auxiliar de la base compartida. Solo guarda titular y huellas, sin claves.
TABLA_CONSTANCIA = "agentes_constancia_fundadores"
# Clave fija del bloqueo consultivo. PostgreSQL ya la delimita a cada base de datos.
CERROJO_POSTGRES = 0x486F7264613135
# pg_locks reparte la clave de 64 bits entre classid y objid, con objsubid 1.
CONSULTA_CERROJO = ("SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted "
                    "AND pid = pg_backend_pid() AND objsubid = 1 "
                    "AND ((classid::bigint << 32) | objid::bigint) = %s)")
# Parámetros de una URI de SQLite que alteran el acceso al archivo o sus bloqueos.
# Sin ellos el libro del fondo no está protegido entre procesos.
URI_SIN_GARANTIA = frozenset({"vfs", "nolock", "immutable"})
# Descriptores de la base usados solo para excluir procesos. No se cierran: cerrar
# cualquiera de ellos liberaría los bloqueos POSIX que SQLite tenga en este proceso.
_BASES = []
_EXCLUSION = Lock()


def _reiniciar_exclusion():
    """Tras ``fork``, el hijo abandona los descriptores y el bloqueo heredados.

    Un descriptor heredado comparte el flock del padre y no excluiría a ninguno de
    los dos. Cerrar la copia no libera ese bloqueo. Tampoco afecta a los POSIX de
    SQLite, que el hijo no hereda y todavía no ha podido adquirir.
    """
    global _EXCLUSION
    _EXCLUSION = Lock()
    while _BASES:
        os.close(_BASES.pop())


os.register_at_fork(after_in_child=_reiniciar_exclusion)


class Impedimento(Exception):
    """Mensaje fijo, apto para la terminal. Nunca incluye datos recibidos."""


class FondoInvalido(Impedimento, ValueError):
    """La ficha del fondo no cumple el formato."""


class FondoSinAcreditar(Impedimento, PermissionError):
    """El fondo no se pudo contrastar o no admite esta conexión."""


def _estado(ready, reason=""):
    return dict(ready=ready, reason="" if ready else reason)


def _motivo(recibido, alternativa):
    """Traducir un código conocido. El texto recibido nunca llega a la salida."""
    return MOTIVOS.get(recibido, alternativa) if type(recibido) is str else alternativa


def _consultar(consulta, motivo):
    """Normalizar {ready, reason}. Una negativa bloquea solo ese estado."""
    try:
        dato = consulta()
    except PermissionError:
        return _estado(False, motivo)
    if type(dato) is not dict or dato.get("ready") is not True:
        reason = dato.get("reason") if type(dato) is dict else None
        return _estado(False, _motivo(reason, motivo))
    return _estado(True)


def estado_transporte(transporte=None):
    """Disponibilidad del transporte, sin invocarlo ni enviar contexto.

    Solo es un diagnóstico: no concede permiso. La reserva y el envío repiten
    por su cuenta comprobaciones más estrictas.
    """
    from herramientas import produccion_nan
    if type(transporte) is produccion_nan.Cuenta:
        return _estado(True)
    if transporte is None:
        if nan_fundadores.solo_ficticios():
            return _estado(False, "Modo solo ficticios")
        return _consultar(nan_fundadores.estado_produccion, "Faltan requisitos del transporte real")
    # El adaptador acredita la función del método y revisa los delegados.
    # El receptor histórico puede carecer de marca. Si la declara, solo vale
    # True literal, sin evaluar propiedades ni consultar __getattr__.
    if (type(transporte) is MethodType
            and getattr_static(transporte.__self__, "ficticio", True) is not True):
        return _estado(False, "Solo se admiten dobles ficticios")
    if nan_fundadores._vinculo_ficticio(transporte) is None:
        return _estado(False, "Solo se admiten dobles ficticios")
    return _estado(True)


def modelos_proyecto(project_id):
    from servidor.administracion.plan_real import modelos_proyecto as consultar

    models = consultar(project_id)
    if not presupuesto_real.modelos_validos(models):
        raise ValueError("Perfiles de proyecto no válidos")
    return models.copy()


def _modelos_servicio(servicios):
    # Los dobles históricos no disponen de proyecto persistido.
    return servicios.modelos() if hasattr(servicios, "modelos") else perfiles()


def estado_presencia(cards, identidades, *, now, models=None, sesion=False):
    """Exigir en el portal una ficha vigente y exacta por fundador."""
    pendiente = _estado(False, "El portal no acredita a Atlas y Nara")
    if type(cards) is not list or any(type(card) is not dict for card in cards):
        return pendiente
    # Una ficha adicional, aunque sea de otro fundador, tampoco es admisible.
    models = models if sesion else perfiles(models)
    if len(cards) != len(models):
        return pendiente
    for name, model in models.items():
        agent_id = identidades.get(name)
        propias = [card for card in cards
                   if card.get("name") == name or card.get("agent_id") == agent_id]
        if (agent_id is None or len(propias) != 1 or propias[0].get("name") != name
                or propias[0].get("agent_id") != agent_id or propias[0].get("model") != model
                or type(propias[0].get("expires_at")) is not int or propias[0]["expires_at"] <= now):
            return pendiente
    return _estado(True)


def estados(servicios, identidades, event_id, *, transporte=None, now=None):
    """Cada condición por separado. El permiso se lee en último lugar."""
    now = int(time()) if now is None else now
    pid = servicios.project_id

    def permiso():
        grant = servicios.permiso(event_id)
        vigente = (type(grant) is dict and grant.get("project_id") == pid
                   and grant.get("event_id") == event_id and grant.get("active", True) is True)
        return _estado(vigente, "Esperando el inicio de P1 en el portal")

    sesion = getattr(servicios, 'session_budget', False) is True
    seleccion = _modelos_servicio(servicios) if sesion else perfiles()
    completas = (identidades.keys() == seleccion.keys()
                 and len(set(identidades.values())) == len(identidades))
    return dict(
        identidades=_estado(completas, "Faltan identidades locales por preparar"),
        presencia=_consultar(lambda: estado_presencia(servicios.presencia(), identidades, now=now, models=_modelos_servicio(servicios),
                                                   sesion=sesion),
                             "El portal no acredita a Atlas y Nara"),
        transporte=estado_transporte(transporte),
        fondo=_consultar(servicios.fondo, "Límites no disponibles"),
        permiso=_consultar(permiso, "Esperando el inicio de P1 en el portal"),
    )


class Trabajador:
    """Un paso por llamada. No conserva permisos entre pasos ni repite envíos."""

    def __init__(self, links, servicios, *, transporte=None, intervalo=LATIDO_SEGUNDOS):
        self.links, self.servicios, self.transporte = links, servicios, transporte
        self.intervalo = intervalo
        # Perfiles preparados sin fondo: no se registran en el portal ni trabajan.
        self.local = False
        self.renovado = None
        self.registrado = False
        self.cerrado = False
        self.estados = {}

    def _latir(self):
        """Renovar el contacto local y la presencia del proyecto. Sin envío."""
        for link in self.links.values():
            link.latido()
        if self.local:
            # Tampoco si el fondo se acredita después: estos enlaces no pasaron por el libro.
            return False
        # Aunque falle la confirmación, al cerrar hay que intentar retirarla.
        self.registrado = True
        try:
            self.servicios.registrar(self.links)
        except PermissionError:
            self.renovado = None
            return False
        self.renovado = monotonic()
        return True

    @contextmanager
    def _manteniendo(self):
        """Una llamada puede durar más que la presencia: renovarla mientras tanto."""
        fin = Event()

        def latir():
            try:
                while not fin.wait(self.intervalo):
                    self._latir()
            except Exception:
                # El paso siguiente vuelve a comprobar el contacto y lo notifica.
                self.renovado = None
            finally:
                self.servicios.cerrar_hilo()

        hilo = Thread(target=latir, name="horda-latido", daemon=True)
        hilo.start()
        try:
            yield
        finally:
            fin.set()
            hilo.join()

    def paso(self):
        if self.cerrado:
            raise Impedimento("El ejecutor está cerrado")
        try:
            for link in self.links.values():
                link.ficha()
            event_id = self.servicios.titular()
            if self.renovado is None or monotonic() - self.renovado >= self.intervalo:
                self._latir()
        except PermissionError:
            raise Impedimento("Cambió el acceso del titular o de un perfil. Vuelve a conectar") from None
        except ConnectionError:
            raise Impedimento("Se perdió el contacto. Vuelve a conectar el mismo directorio") from None
        identidades = {name: link.agent_id for name, link in self.links.items()}
        self.estados = estados(self.servicios, identidades, event_id, transporte=self.transporte)
        if self.renovado is None:
            self.estados["presencia"] = _estado(
                False, PREPARACION_LOCAL if self.local else "El portal todavía no admite la presencia")
        if not self.estados["permiso"]["ready"]:
            return dict(state="waiting", reason=self.estados["permiso"]["reason"])
        for clave in ("identidades", "presencia", "transporte", "fondo"):
            if not self.estados[clave]["ready"]:
                return dict(state="blocked", reason=self.estados[clave]["reason"])
        transporte = self.transporte
        if transporte is None:
            transporte = nan_fundadores.transporte_produccion
        try:
            with self._manteniendo():
                resultado = self.servicios.paso(transporte)
        except PermissionError:
            return dict(state="waiting", reason="El turno ya no está autorizado")
        # Cualquier otro fallo termina el proceso: no se repite un envío incierto.
        if (type(resultado) is not dict or resultado.keys() != {"state", "reason"}
                or type(resultado["state"]) is not str or resultado["state"] not in ESTADOS_PASO
                or type(resultado["reason"]) is not str):
            raise Impedimento("Resultado del turno no válido. Revisa las reservas antes de volver a conectar")
        reason = _motivo(resultado["reason"], MOTIVO_RESERVADO) if resultado["reason"] else ""
        return dict(state=resultado["state"], reason=reason)

    def cerrar(self):
        if self.cerrado:
            return
        self.cerrado = True
        try:
            for link in self.links.values():
                link.cerrar()
        finally:
            if self.registrado:
                try:
                    self.servicios.registrar({})
                except PermissionError:
                    pass  # Sin acceso no se puede retirar. La presencia caduca sola.


def _servicios(project_id, user, *, solicitud=None):
    """Unir los módulos del portal. Las negativas pierden su detalle privado."""
    from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
    from django.db import connection
    from servidor.administracion import activacion_real
    from servidor.administracion.models import Project
    from . import fundadores, investigacion_real, presupuesto_real
    from .contrato import Rejected

    acceso = user.get_session_auth_hash()

    def seguro(operacion):
        def llamar(*args):
            try:
                return operacion(*args)
            except (PermissionDenied, ObjectDoesNotExist, Rejected):
                raise PermissionError("Operación no autorizada") from None
        return llamar

    def titular(cuenta):
        cuenta.refresh_from_db()
        if cuenta.get_session_auth_hash() != acceso:
            raise PermissionError("El acceso del titular ha cambiado")
        project = Project.objects.select_related("root").get(pk=project_id)
        presupuesto_real._titular(project, cuenta)
        return project.root_id

    def modelos():
        if solicitud is None:
            return modelos_proyecto(project_id)
        from servidor.administracion.models import WebLaunchRequest
        from servidor.administracion.solicitud_nan import token_enabled

        titular(copy(user))
        if not token_enabled(project_id) or not WebLaunchRequest.objects.filter(
                pk=solicitud.pk, owner=user, project_id=project_id, requested_at=solicitud.requested_at,
                models=solicitud.models, individual=solicitud.individual, token_test=True,
                session_budget=True, state__in=('checking', 'ready')).exists():
            raise PermissionError('Solicitud no vigente')
        return solicitud.models.copy()

    def registrar(links):
        # También el hilo de latidos y el cierre revalidan al titular.
        cuenta = copy(user)
        titular(cuenta)
        fundadores.record_connections(links, user=cuenta, project_id=project_id, real=True)

    return SimpleNamespace(
        project_id=project_id,
        modelos=seguro(modelos),
        session_budget=solicitud is not None,
        solicitud_sesion_id=solicitud.requested_at if solicitud is not None else None,
        titular=seguro(lambda: titular(user)),
        # Contrasta la cuenta que recibe la conexión, no la que conserva el servicio.
        acreditar=seguro(lambda cuenta: _contrastar_titular(project_id, cuenta)),
        registrar=seguro(registrar),
        presencia=seguro(lambda: activacion_real.presencia(project_id, user=user)),
        permiso=seguro(lambda event_id: activacion_real.permiso(project_id, event_id, user=user)),
        fondo=seguro(lambda: presupuesto_real.comprobar(project_id, user=user)),
        paso=seguro(lambda transporte: investigacion_real.paso(
            project_id, user=user, transporte=transporte)),
        # Resolver la conexión en el hilo que la cierra, no al crear el servicio.
        cerrar_hilo=lambda: connection.close(),
    )


def _contrastar_titular(project_id, user):
    """Exigir una cuenta y que sea la titular del proyecto. Solo lectura."""
    presupuesto_real._validar_usuario(user)
    from servidor.administracion.models import Project

    try:
        project = Project.objects.select_related("root").get(pk=project_id)
    except Project.DoesNotExist:
        raise PermissionError("Proyecto no autorizado") from None
    presupuesto_real._titular(project, user)


def _acreditar_cuenta(servicios, user):
    """Contrastar las dos cuentas con el proyecto y devolver su evento raíz.

    Los servicios conservan la suya. ``user`` llega por separado y sirve para leer
    las huellas, acreditar el fondo y emparejar: ambas han de ser del titular.
    Se llama antes de cualquier escritura o diagnóstico.
    """
    event_id = servicios.titular()
    acreditar = getattr(servicios, "acreditar", None)
    if acreditar is not None:
        # Los servicios reales siempre lo aportan: una cuenta ausente se rechaza aquí.
        acreditar(user)
    elif user is not None:
        # Los dobles históricos carecen de validador. Solo ellos operan sin cuenta y
        # solo en la ruta sin fondo: conectado la exige antes cuando recibe uno.
        _contrastar_titular(servicios.project_id, user)
    return event_id


def _directorio(directory):
    directory = Path(directory).absolute()
    if directory.resolve().is_relative_to(RAIZ):
        raise Impedimento("Conserva las identidades fuera del proyecto")
    return directory


@contextmanager
def _exclusivo(directory):
    """Un solo proceso por directorio privado."""
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Impedimento("Los fundadores ya tienen un ejecutor activo") from None
        yield
    finally:
        os.close(fd)


def _huellas_previas(user):
    """Las identidades ya vinculadas al fondo no se sustituyen al reconectar.

    ``{}`` significa solo que no consta ningún alta. Un asiento sin las cinco
    identidades, distintas y válidas, bloquea: completarlo aquí crearía sustitutas.
    """
    presupuesto_real._validar_usuario(user)
    from servidor.administracion.proyectos import require_administrator
    from .models import FounderEvent

    config = FounderEvent.objects.filter(kind="connect").order_by("sequence").last()
    if config is None:
        return {}
    if config.actor_id != require_administrator(user):
        raise Impedimento("El periodo registrado pertenece a otro titular")
    try:
        return presupuesto_real._validar_identidades(config.data["identities"])
    except (KeyError, TypeError, ValueError):
        raise FondoSinAcreditar(IDENTIDADES_INVALIDAS) from None


def _previas_confirmadas(user, confirmacion):
    if confirmacion and 'retirada' in confirmacion:
        from time import time
        from servidor.administracion.proyectos import require_administrator
        from .transicion_ensayo import candidata
        if (confirmacion['vistos'] or not confirmacion['nuevas']
                or candidata(require_administrator(user), int(time())) != confirmacion['retirada'][0]):
            raise Impedimento(DIRECTORIO_ORIGINAL)
        return {}
    return _huellas_previas(user)


def _presencias_guardadas(user):
    """Perfiles de cada presencia que el titular dejó en la base compartida.

    Solo un diccionario vacío es una retirada. Cualquier otro valor se entrega
    para validarlo, aunque sea falso: un registro ilegible no es una ausencia.
    """
    from servidor.administracion.proyectos import require_administrator
    from .models import FounderEvent

    eventos = FounderEvent.objects.filter(kind="project_presence", actor_id=require_administrator(user))
    perfiles_guardados = [evento.data["profiles"] for evento in eventos.order_by("sequence").iterator()]
    return [guardados for guardados in perfiles_guardados
            if type(guardados) is not dict or guardados]


def _huellas_de_presencia(guardados):
    """Huella de cada perfil presente. Un perfil puede faltar, pero no estar incompleto."""
    from .catalogo import FOUNDERS

    if type(guardados) is not dict or not guardados.keys() <= FOUNDERS:
        raise ValueError("Presencia inválida")
    return {name: presupuesto_real._texto(card["agent_id"]) for name, card in guardados.items()}


def _motor():
    from django.db import connection

    return connection.vendor


def _ruta_base():
    """Archivo que SQLite tiene abierto, o None con otro motor, en memoria o sin archivo.

    Se pregunta a la propia conexión: así una ruta y una URI ``file:`` de la misma
    base conducen al mismo archivo, sin interpretar aquí la URI.
    """
    from django.db import connection

    if _motor() != "sqlite" or connection.is_in_memory_db():
        return None
    with connection.cursor() as cursor:
        cursor.execute("PRAGMA database_list")
        archivo = next((archivo for _, base, archivo in cursor.fetchall() if base == "main"), None)
    ruta = Path(archivo).resolve() if archivo else None
    return ruta if ruta is not None and ruta.is_file() else None


def _exclusion_garantizada():
    """Si _constancia excluye a los demás procesos y la base protege su propio libro.

    Solo lo exige el primer alta del fondo. La ruta sin fondo no depende de ello.
    """
    from django.db import connection

    if _motor() != "sqlite":
        return _motor() == "postgresql"
    if connection.is_in_memory_db():
        return True  # Ningún otro proceso puede abrirla.
    configurado = str(connection.settings_dict["NAME"])
    if configurado.startswith("file:"):
        parametros = parse_qsl(urlsplit(configurado).query, keep_blank_values=True)
        if any(clave in URI_SIN_GARANTIA for clave, _ in parametros):
            return False
    return _ruta_base() is not None


def _ruta_constancia():
    """Archivo contiguo donde una versión anterior anotaba las parejas."""
    base = _ruta_base()
    return None if base is None else base.with_name(base.name + ".fundadores")


def _descriptor_base(base):
    """Un único descriptor por base y proceso, que permanece abierto y no se hereda."""
    dato = os.stat(base)
    for fd in _BASES:
        if os.path.samestat(os.fstat(fd), dato):
            return fd
    fd = os.open(base, os.O_RDONLY | os.O_NOFOLLOW)
    _BASES.append(fd)
    return fd


def _leer_anotaciones(path):
    """Texto de una versión anterior, o vacío si no existe. Nunca crea el archivo."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return ""
    except OSError:
        raise FondoSinAcreditar(CONSTANCIA_INVALIDA) from None
    try:
        with open(fd, "r", encoding="utf-8") as archivo:
            dato = os.fstat(fd)
            if not stat.S_ISREG(dato.st_mode) or dato.st_uid != os.getuid() or dato.st_mode & 0o077:
                raise FondoSinAcreditar(CONSTANCIA_INVALIDA)
            return archivo.read()
    except UnicodeDecodeError:
        raise FondoSinAcreditar(CONSTANCIA_INVALIDA) from None


@contextmanager
def _constancia():
    """Excluir otras altas y primeras conexiones sobre la misma base.

    Con SQLite el bloqueo recae sobre el archivo que ambos procesos comparten.
    Retirar un archivo auxiliar no lo afecta. En Linux y con un disco local,
    flock es independiente de los bloqueos POSIX que emplea SQLite. PostgreSQL
    aporta el suyo. En los demás casos solo se excluyen los hilos del proceso y
    decide la transacción de _anotar_pareja.

    Entrega las anotaciones de una versión anterior, vacías si no hay archivo.
    Las parejas actuales se guardan en la propia base.
    """
    base = _ruta_base()
    if base is not None:
        with _archivo_bloqueado(base):
            yield _leer_anotaciones(_ruta_constancia())
    elif _motor() == "postgresql":
        with _postgres_bloqueado():
            yield ""
    else:
        with _EXCLUSION:
            yield ""


@contextmanager
def _postgres_bloqueado():
    """Bloqueo consultivo de sesión: abarca las transacciones del alta y del vínculo.

    Mientras dura el bloque, este hilo no puede abrir otra sesión de la base. Toda
    escritura ocurre así en la sesión que retiene el bloqueo: si esta se pierde,
    PostgreSQL revierte su transacción y la consulta siguiente se rechaza.
    Un intermediario que reparta las transacciones entre sesiones no conserva
    bloqueos de sesión y no es compatible con este recorrido.
    """
    from django.db import DEFAULT_DB_ALIAS, Error, connection
    from django.db.backends.signals import connection_created

    hilo = get_ident()

    def impedir(sender, connection, **kwargs):
        if connection.alias == DEFAULT_DB_ALIAS and get_ident() == hilo:
            # Cerrarla también: si quedara abierta, la consulta siguiente la usaría.
            connection.close()
            raise Impedimento(EXCLUSION_PERDIDA)

    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_lock(%s)", [CERROJO_POSTGRES])
    connection_created.connect(impedir, weak=False)
    retenido = False
    try:
        try:
            yield
        finally:
            retenido = _liberar_postgres()
    except Error:
        if retenido:
            raise
        # La sesión se cortó durante una consulta. Se notifica con el motivo fijo.
    finally:
        connection_created.disconnect(impedir)
    if not retenido:
        raise Impedimento(EXCLUSION_PERDIDA)


def _liberar_postgres():
    """Soltar el bloqueo e indicar si esta sesión todavía lo retenía."""
    from django.db import Error, connection

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [CERROJO_POSTGRES])
            return cursor.fetchone()[0] is True
    except (Impedimento, Error):
        # Descartar la sesión rota permite reintentar después desde este proceso.
        connection.close()
        return False


def _exigir_exclusion():
    """Comprobar en PostgreSQL que esta sesión retiene el bloqueo, antes de cada efecto.

    Los bloqueos de los demás motores no dependen de la sesión de la base.
    """
    if _motor() != "postgresql":
        return
    from django.db import Error, connection

    try:
        with connection.cursor() as cursor:
            cursor.execute(CONSULTA_CERROJO, [CERROJO_POSTGRES])
            retenido = cursor.fetchone()[0]
    except Error:
        raise Impedimento(EXCLUSION_PERDIDA) from None
    if retenido is not True:
        raise Impedimento(EXCLUSION_PERDIDA)


def _exigir_confirmacion():
    """Rechazar una transacción externa, cuya reversión anularía lo ya anotado.

    Dentro de ella, o sin confirmación automática, terminar un ``atomic`` propio
    no confirma nada. Un ``BEGIN`` enviado como SQL no cambia los indicadores de
    Django: por eso se consulta también el estado que conoce el controlador.
    """
    from django.db import connection

    # get_autocommit abre la conexión si hacía falta.
    if (connection.in_atomic_block or not connection.get_autocommit()
            or _transaccion_efectiva(connection.connection)):
        raise Impedimento(TRANSACCION_ABIERTA)


def _transaccion_efectiva(controlador):
    """Si SQLite o PostgreSQL tienen una transacción abierta, sin enviar consultas.

    De otros motores solo se conocen los indicadores de Django.
    """
    motor = _motor()
    if motor == "sqlite":
        return controlador.in_transaction
    if motor == "postgresql":
        # Cero es IDLE en psycopg y psycopg2. Un estado fallido o desconocido
        # tampoco acredita que lo leído esté confirmado.
        return controlador.info.transaction_status != 0
    return False


@contextmanager
def _archivo_bloqueado(base):
    # El descriptor es común al proceso: entre hilos excluye este otro bloqueo.
    with _EXCLUSION:
        proceso = os.getpid()
        fd = _descriptor_base(base)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            if not os.path.samestat(os.fstat(fd), os.stat(base)):
                raise Impedimento("La base compartida cambió durante la espera. Vuelve a conectar")
            yield
        finally:
            # Un hijo creado con el bloqueo retenido no lo posee: solo lo libera el padre.
            if os.getpid() == proceso:
                fcntl.flock(fd, fcntl.LOCK_UN)


def _anotaciones_actuales():
    """Las mismas anotaciones sin bloquear, solo para el diagnóstico."""
    path = _ruta_constancia()
    return "" if path is None else _leer_anotaciones(path)


def _validar_pareja(pareja):
    if (type(pareja) is not dict or pareja.keys() != perfiles().keys()
            or any(type(uid) is not str or not uid for uid in pareja.values())):
        raise ValueError("Pareja incompleta")
    # La misma exigencia que _identificar: sin directorio, nadie más la comprobaría.
    if len(set(pareja.values())) != len(pareja):
        raise ValueError("Identidad repetida en la pareja")
    return pareja


def _objeto_sin_duplicados(campos):
    """Rechazar claves repetidas en cualquier objeto de la constancia, incluso en la pareja."""
    objeto = dict(campos)
    if len(objeto) != len(campos):
        raise ValueError("Clave repetida en la constancia")
    return objeto


def _validar_actor(actor):
    """Ambas constancias guardan str(pk). Validar antes de descartar otra cuenta."""
    if (type(actor) is not str or not re.fullmatch("[1-9][0-9]{0,18}", actor)
            or int(actor) >= 2**63):
        raise ValueError("Actor inválido")
    return actor


def _actor_constancia(user):
    """Clave del titular en las constancias, tras validar su acceso.

    require_administrator devuelve el actor de los eventos, ``admin-<pk>``. Ese
    formato solo sirve para FounderEvent y el proyecto: aquí se guarda str(pk).
    """
    from servidor.administracion.proyectos import require_administrator

    require_administrator(user)
    return str(user.pk)


def _parejas_anotadas(anotaciones, actor):
    """Parejas de una versión anterior. Una línea ilegible bloquea: no es una ausencia."""
    parejas = []
    try:
        for linea in anotaciones.splitlines():
            dato = json.loads(linea, object_pairs_hook=_objeto_sin_duplicados)
            anotado = _validar_actor(dato["actor"])
            pareja = _validar_pareja(dato["identities"])
            if anotado == actor:
                parejas.append(pareja)
    except (ValueError, KeyError, TypeError):
        raise FondoSinAcreditar(CONSTANCIA_INVALIDA) from None
    return parejas


def _existe_constancia(cursor):
    from django.db import connection

    return TABLA_CONSTANCIA in connection.introspection.table_names(cursor)


def _parejas_guardadas(actor):
    """Parejas del titular en la base compartida. Solo lectura, también sin la tabla."""
    from django.db import connection

    with connection.cursor() as cursor:
        if not _existe_constancia(cursor):
            return []
        # Filtrar en SQL ocultaría un antecedente de "1" registrado como "01".
        cursor.execute(f"SELECT actor, identities FROM {TABLA_CONSTANCIA} ORDER BY identities")
        parejas = []
        try:
            for anotado, texto in cursor:
                _validar_actor(anotado)
                pareja = _validar_pareja(json.loads(texto, object_pairs_hook=_objeto_sin_duplicados))
                if anotado == actor:
                    parejas.append(pareja)
        except (ValueError, TypeError):
            raise FondoSinAcreditar(CONSTANCIA_INVALIDA) from None
    return parejas


def _revalidar_pareja(identidades, *, user, exigir_fondo=False):
    """Comparar los dos perfiles activos con la última alta del titular, y devolverla."""
    fondo = _huellas_previas(user)
    if not fondo and exigir_fondo:
        raise FondoSinAcreditar("No consta el alta del periodo")
    if fondo and any(fondo.get(name) != uid for name, uid in identidades.items()):
        raise Impedimento(DIRECTORIO_ORIGINAL)
    return fondo


def _anotar_pareja(anotaciones, identidades, *, user):
    """Guardar la pareja en la base antes de vincularla, salvo que ya conste otra.

    La transacción toma el turno del titular y repite el contraste. Aunque otra
    conexión se adelantara tras la primera lectura, solo se admite una pareja.
    Una interrupción posterior la conserva y nunca deja una vinculación sin rastro.
    """
    from django.contrib.auth import get_user_model
    from django.db import connection, transaction

    _exigir_confirmacion()
    actor = _actor_constancia(user)
    with transaction.atomic():
        _exigir_exclusion()
        with connection.cursor() as cursor:
            # Si se rechaza la sesión, también debe revertirse la creación de la tabla.
            if not _existe_constancia(cursor):
                if not connection.features.can_rollback_ddl:
                    raise Impedimento("Este motor requiere una tabla de constancias previa")
                cursor.execute(f"CREATE TABLE IF NOT EXISTS {TABLA_CONSTANCIA} "
                               "(actor VARCHAR(64) NOT NULL, identities VARCHAR(512) NOT NULL, "
                               "UNIQUE (actor, identities))")
            # Reservar la escritura en SQLite antes de consultar la cuenta.
            cursor.execute(f"UPDATE {TABLA_CONSTANCIA} SET actor = actor WHERE actor = %s", [actor])
        # El acceso pudo cambiar mientras se esperaba la escritura o la fila.
        # SQLite ya reservó la escritura y omite la cláusula de bloqueo de fila.
        cuenta = get_user_model()._base_manager.select_for_update().get(pk=user.pk)
        if cuenta.get_session_auth_hash() != user.get_session_auth_hash():
            raise PermissionError("El acceso del titular ha cambiado")
        anterior = _pareja_anterior(anotaciones, cuenta)
        if anterior and anterior != identidades:
            raise Impedimento(DIRECTORIO_ORIGINAL)
        # Un alta independiente no toma el bloqueo del ejecutor: pudo llegar entretanto.
        _revalidar_pareja(identidades, user=cuenta)
        if identidades not in _parejas_guardadas(actor):
            with connection.cursor() as cursor:
                cursor.execute(f"INSERT INTO {TABLA_CONSTANCIA} (actor, identities) VALUES (%s, %s)",
                               [actor, json.dumps(identidades, sort_keys=True)])


def _registros_anteriores(anotaciones, user):
    """Huellas de Atlas y Nara en cada antecedente del titular. Solo lectura.

    Solo valen registros de la base o de su archivo contiguo. Una consulta denegada
    o un registro ilegible bloquean la conexión. Un perfil ausente consta como None.
    La presencia del portal no se usa aquí porque, sin fondo, puede denegarse.
    """
    from django.core.exceptions import PermissionDenied

    try:
        actor = _actor_constancia(user)
        registros = _parejas_anotadas(anotaciones, actor) + _parejas_guardadas(actor)
        for guardados in _presencias_guardadas(user):
            huellas = _huellas_de_presencia(guardados)
            if len(set(huellas.values())) != len(huellas):
                raise FondoSinAcreditar(ANTECEDENTES_AMBIGUOS)
            registros.append({name: huellas.get(name) for name in perfiles()})
    except FondoSinAcreditar:
        raise  # La constancia ilegible y la identidad repetida ya tienen su motivo.
    except (PermissionDenied, PermissionError):
        raise FondoSinAcreditar("No se pudieron consultar las conexiones anteriores") from None
    except (AttributeError, KeyError, TypeError, ValueError):
        raise FondoSinAcreditar(CONSTANCIA_INVALIDA) from None
    return registros


def _pareja_anterior(anotaciones, user):
    """La única pareja vinculada antes del fondo, o {} si no consta ninguna.

    Dos parejas distintas bloquean la conexión: nunca se combinan huellas sueltas.
    """
    registros = _registros_anteriores(anotaciones, user)
    if not registros:
        return {}
    completas = [registro for registro in registros if all(registro.values())]
    # Un registro parcial solo se admite si no contradice a la única pareja completa.
    if not completas or any(uid and uid != completas[0][name]
                            for registro in registros for name, uid in registro.items()):
        raise FondoSinAcreditar(ANTECEDENTES_AMBIGUOS)
    return completas[0]


def _contrastar_huellas(huellas, anotaciones, *, user):
    """Exigir que el fondo ya acreditado conserve a Atlas y Nara. No escribe.

    El alta pudo hacerse fuera de este ejecutor, con otra pareja. Un antecedente
    contradictorio bloquea cualquier directorio: aquí no se elige entre las dos.
    Sin antecedentes, o con uno parcial que coincide, valen las huellas del fondo.
    """
    if any(uid and uid != huellas.get(name)
           for registro in _registros_anteriores(anotaciones, user) for name, uid in registro.items()):
        raise FondoSinAcreditar(ANTECEDENTES_AMBIGUOS)


def _contrastar_anteriores(directory, anotaciones, *, user):
    """Mientras no haya fondo, exigir la pareja anterior completa en este directorio.

    Se llama antes de crear perfiles o vincular, con fondo o sin él, y también al
    comprobar. No escribe. Una conexión hecha con una versión que no anotaba la
    pareja, y sin presencia guardada, no es detectable aquí: antes de crear
    perfiles, con fondo o sin él, la terminal pide confirmarlo.
    """
    pareja = _pareja_anterior(anotaciones, user)
    if pareja and _identificar(directory, {}, crear=False) != pareja:
        raise Impedimento(DIRECTORIO_ORIGINAL)
    return pareja


def _kit_preparado(directory, name):
    """Dispositivo, inodo y huella del perfil, o None si falta o es una carpeta vacía.

    No abre el perfil: el kit podría crear la identidad ausente al hacerlo. La
    selección, el marcador y la clave se contrastan con active_profile, que solo lee.
    Su bloqueo compartido se libera al volver, antes de cualquier open_profile. Un
    contenido que no acredite la identidad se rechaza: no es una ausencia y no
    autoriza a crear otra.
    """
    from kit.nucleo import instalar

    kit = directory / name.lower() / "kit"
    try:
        dato = kit.lstat()
        if stat.S_ISDIR(dato.st_mode) and not any(kit.iterdir()):
            return None
    except FileNotFoundError:
        return None
    except OSError:
        raise Impedimento(PERFIL_INDETERMINADO) from None
    try:
        activo, huellas = instalar._profiles(kit / ".perfiles.json")
        if activo == name.lower() and huellas.get(activo):
            with instalar.active_profile(kit, huellas[activo]):
                return dato.st_dev, dato.st_ino, huellas[activo]
    except Exception:
        pass  # El detalle puede contener rutas privadas. Cualquier fallo bloquea.
    raise Impedimento(PERFIL_INDETERMINADO)


def _perfiles_locales(directory):
    """Perfiles fundadores acreditados en el directorio. Solo lectura."""
    from .catalogo import FOUNDERS

    marcas = {name: _kit_preparado(directory, name) for name in sorted(FOUNDERS)}
    return {name: marca for name, marca in marcas.items() if marca is not None}


def _revalidar_perfiles(directory, confirmacion):
    """Contrastar la decisión de la terminal, con el directorio bloqueado.

    Se llama antes de consultar los antecedentes y de nuevo justo antes de abrir o
    crear. Compara cada nombre con su carpeta y su huella. Una decisión solo vale
    para los perfiles que vio el titular. Si no se le preguntó, no autoriza a crear
    a Atlas ni a Nara, aunque ya no conste el antecedente.

    Devuelve los perfiles confirmados, que _identificar exige hasta la apertura. Sin
    ``confirmacion`` llama la API programática: devuelve None y _identificar toma su
    propia referencia antes de abrir el primero.
    """
    if confirmacion is None:
        return None
    actuales = _perfiles_locales(directory)
    if actuales != confirmacion["vistos"]:
        raise Impedimento(PERFILES_CAMBIADOS)
    if not confirmacion["nuevas"] and not perfiles().keys() <= actuales.keys():
        raise Impedimento(DIRECTORIO_ORIGINAL)
    return actuales


def _publicar_kit(origen, kit, *, vacia):
    """Colocar un kit recién creado sin sustituir ningún contenido.

    mkdir reserva el nombre de forma exclusiva. Después, rename solo puede ocupar una
    carpeta vacía: si otro proceso llegó a escribir en ella, el sistema lo rechaza.
    ``vacia`` indica que esa carpeta ya existía, sin contenido, antes de crear el kit.
    """
    if not vacia:
        try:
            os.mkdir(kit, 0o700)
        except FileExistsError:
            raise Impedimento(PERFILES_CAMBIADOS) from None
    try:
        os.rename(origen, kit)
    except OSError as exc:
        if exc.errno in (errno.EEXIST, errno.ENOTEMPTY, errno.ENOTDIR):
            raise Impedimento(PERFILES_CAMBIADOS) from None
        raise


def _crear_perfil(directory, name):
    """Generar una identidad aparte, publicarla en exclusiva y devolver su marca.

    open_profile abre también un perfil existente, sin indicar si lo ha creado. En una
    carpeta privada nueva no puede encontrar ninguno. Una interrupción deja como mucho
    esa carpeta, que ningún recorrido consulta, o un ``kit`` vacío, que consta ausente.
    """
    from kit import planificar
    from kit.nucleo import instalar

    kit = instalar.private(directory / name.lower()) / "kit"
    vacia = os.path.lexists(kit)
    with TemporaryDirectory(prefix=".identidad-", dir=directory) as temporal:
        origen = instalar.private(Path(temporal) / name.lower())
        client = planificar.distribution(origen)
        huella = client.open_profile(origen / "kit", name.lower(), expected_agent_id=None).agent_id
        # El traslado por rename conserva el dispositivo y el inodo del kit generado.
        dato = (origen / "kit").lstat()
        _publicar_kit(origen / "kit", kit, vacia=vacia)
    return dato.st_dev, dato.st_ino, huella


def _abrir_perfil(directory, name, marca):
    """Abrir el perfil acreditado en ``marca``, o crearlo si consta su ausencia.

    El bloqueo de lectura de active_profile no puede mantenerse durante la apertura.
    Por eso se repite el contraste y se exige además la huella a open_profile: un
    cambio entre ambos pasos se rechaza en el kit. También se exige la de un perfil
    recién publicado, que se abre ya en su ubicación definitiva.
    """
    from kit import planificar
    from kit.nucleo import instalar

    if _kit_preparado(directory, name) != marca:
        raise Impedimento(PERFILES_CAMBIADOS)
    if marca is None:
        marca = _crear_perfil(directory, name)
    esperada = marca[2]
    path = directory / name.lower()
    client = planificar.distribution(instalar.private(path))
    local = client.open_profile(path / "kit", name.lower(), expected_agent_id=esperada)
    if local.agent_id != esperada:
        raise Impedimento(PERFILES_CAMBIADOS)
    return marca


def _contrastar_marcas(directory, marcas):
    """Un cambio de carpeta puede dejar el bloqueo sobre el kit anterior."""
    from kit.nucleo import instalar

    try:
        for name, marca in marcas.items():
            kit = directory / name.lower() / "kit"
            activo, huellas = instalar._profiles(kit / ".perfiles.json")
            dato = kit.lstat()
            if activo != name.lower() or (dato.st_dev, dato.st_ino, huellas.get(activo)) != marca:
                raise ValueError("Marca de perfil distinta")
    except Exception:
        raise Impedimento(PERFILES_CAMBIADOS) from None


def _proteger_perfiles(directory, marcas, bloqueos):
    """Retener las lecturas del kit juntas, una vez terminadas todas las aperturas."""
    from kit.nucleo import instalar

    try:
        for name, marca in marcas.items():
            kit = directory / name.lower() / "kit"
            bloqueos.enter_context(instalar.active_profile(kit, marca[2]))
    except Exception:
        # No exponer rutas ni detalles del kit. El llamante libera incluso un grupo parcial.
        raise Impedimento(PERFILES_CAMBIADOS) from None
    _contrastar_marcas(directory, marcas)


def _identificar(directory, previas, *, crear, nombres=None, acreditadas=None, proteccion=None,
                 marcas_abiertas=None):
    """Huellas de los perfiles locales. Solo con ``crear`` los abre o los prepara.

    Todos se contrastan sin efectos antes de abrir o crear el primero. Sin ``crear``
    basta la lectura acreditada por active_profile. ``acreditadas`` son los perfiles
    que confirmó el titular. Los demás constan como ausentes. Al escribir, el
    llamante puede retener los bloqueos en un ExitStack y recoger en
    ``marcas_abiertas`` las marcas originales para comprobar los enlaces locales.
    """
    marcas = {name: _kit_preparado(directory, name) for name in (perfiles() if nombres is None else nombres)}
    if acreditadas is not None and marcas != {name: acreditadas.get(name) for name in marcas}:
        raise Impedimento(PERFILES_CAMBIADOS)
    for name, marca in marcas.items():
        conocida = previas.get(name)
        if not conocida:
            continue
        # Una identidad conocida que falta no se repara creando otra, ni se sustituye.
        if marca is None:
            if crear or not (directory / name.lower()).exists():
                raise Impedimento(DIRECTORIO_ORIGINAL)
        elif marca[2] != conocida:
            raise Impedimento(DIRECTORIO_ORIGINAL)
    if crear:
        marcas = {name: _abrir_perfil(directory, name, marca) for name, marca in marcas.items()}
    identidades = {name: marca[2] for name, marca in marcas.items() if marca is not None}
    if len(set(identidades.values())) != len(identidades):
        raise Impedimento("Los fundadores necesitan identidades distintas")
    if crear:
        with (ExitStack() if proteccion is None else nullcontext(proteccion)) as bloqueos:
            _proteger_perfiles(directory, marcas, bloqueos)
            if marcas_abiertas is not None:
                marcas_abiertas.update(marcas)
    return identidades


def _ficha(fondo, models=None):
    """Validar el formato y copiar la ficha. El contraste corresponde al libro."""
    solicitud = {}
    if type(fondo) is dict and 'solicitud_sesion_id' in fondo:
        fondo = fondo.copy()
        solicitud['solicitud_sesion_id'] = fondo.pop('solicitud_sesion_id')
    copia = presupuesto_real.copiar_campos_fondo(fondo, error=FondoInvalido, models=models)
    copia.update(solicitud)
    if any(type(v) is not str or not 0 < len(v) <= 128 or v.strip() != v or not v.isprintable()
           for v in copia["versions"].values()):
        raise FondoInvalido("Falta una versión de tarifa válida por modelo")
    return copia


def _preparar_fondo(directory, previas, ficha, *, user, servicios, anotaciones, confirmacion=None):
    """Entregar al fondo las cinco identidades. Solo se devuelven Atlas y Nara.

    En el primer alta, sin huellas previas, quien llama mantiene bloqueada la constancia.
    """
    from .catalogo import FOUNDERS

    primera = not previas
    if primera:
        previas = _contrastar_anteriores(directory, anotaciones, user=user)
        if confirmacion and confirmacion.get('retirada') and previas:
            raise Impedimento(DIRECTORIO_ORIGINAL)
        if not _exclusion_garantizada():
            # Otra primera conexión podría vincular una pareja distinta durante el alta.
            raise FondoSinAcreditar(BASE_SIN_EXCLUSION)
    # Revisar todas antes de crear ninguna: una pérdida no se repara sustituyendo.
    if any(_kit_preparado(directory, name) is None for name in previas):
        raise Impedimento(DIRECTORIO_ORIGINAL)
    acreditadas = _revalidar_perfiles(directory, confirmacion)
    with ExitStack() as proteccion:
        identidades = _identificar(directory, previas, crear=True, nombres=sorted(FOUNDERS),
                                   acreditadas=acreditadas, proteccion=proteccion)
        # Preparar perfiles puede tardar. Releer el acceso justo antes del alta.
        servicios.titular()
        if primera:
            _exigir_exclusion()
        try:
            solicitud = {}
            if 'solicitud_sesion_id' in ficha:
                ficha = ficha.copy()
                solicitud['solicitud_sesion_id'] = ficha.pop('solicitud_sesion_id')
            cambio = presupuesto_real.preparar_fondo(
                servicios.project_id, user=user, identidades=identidades.copy(), ficha=ficha, models=_modelos_servicio(servicios), **solicitud,
                **({'retirada': confirmacion['retirada']} if confirmacion and 'retirada' in confirmacion else {}))
        except PermissionError as exc:
            raise FondoSinAcreditar(
                _motivo(str(exc), "El periodo no está acreditado para esta conexión")) from None
        except ValueError:
            raise FondoInvalido("Los datos del periodo no son válidos") from None
    if type(cambio) is not bool:
        raise Impedimento("El alta del periodo no devolvió una confirmación válida")
    seleccion = _modelos_servicio(servicios) if getattr(servicios, 'session_budget', False) is True else perfiles()
    return {name: identidades[name] for name in seleccion}


@contextmanager
def _vinculo_sin_fondo(project_id, user):
    """Serializar la preparación previa al fondo con las altas independientes.

    La constancia ya está confirmada. El bloqueo de sesión solo excluye a otros
    ejecutores. Antes de que el libro fije las identidades, tomar también el
    bloqueo común de fundadores.connect, en el orden fondo, proyecto.
    """
    from django.db import connection
    from . import fundadores

    with fundadores._locked_project(project_id) as (_, project):
        presupuesto_real._titular(project, user)
        if connection.vendor == "sqlite":
            # SQLite omite SELECT FOR UPDATE. En WAL, una lectura tampoco
            # impide que otra conexión confirme un alta. Reservar la escritura
            # en esta transacción sin modificar ninguna fila de la constancia.
            with connection.cursor() as cursor:
                cursor.execute(f"UPDATE {TABLA_CONSTANCIA} SET actor = actor WHERE 0")
        yield


class _EnlaceLocal:
    """Perfil preparado sin fondo. Solo acredita que el kit local no ha cambiado.

    No es un vínculo del libro: Trabajador nunca lo registra como presencia.
    """

    def __init__(self, directory, name, marca):
        self.directory, self.name, self.marca = directory, name, marca
        self.agent_id = marca[2]
        self.cerrado = False

    def ficha(self):
        if self.cerrado:
            raise ConnectionError("Enlace cerrado")
        if _kit_preparado(self.directory, self.name) != self.marca:
            raise PermissionError("El perfil local ha cambiado")
        return dict(agent_id=self.agent_id)

    def latido(self):
        return self.ficha()

    def cerrar(self):
        self.cerrado = True


def _preparar_local(directory, identidades, project_id, user, links):
    """Acreditar ambos perfiles locales mientras el libro no tenga fondo.

    pair_runner exige el fondo y aquí no se elude esa exigencia. Con el libro
    bloqueado se comprueba que sigue sin constar un alta y que selección, marcador
    y clave de cada kit corresponden a la pareja anotada.
    """
    with _vinculo_sin_fondo(project_id, user):
        _exigir_exclusion()
        if _revalidar_pareja(identidades, user=user):
            raise Impedimento(FONDO_RECIENTE)
        for name in perfiles():
            marca = _kit_preparado(directory, name)
            if marca is None or marca[2] != identidades[name]:
                raise Impedimento(PERFILES_CAMBIADOS)
            links[name] = _EnlaceLocal(directory, name, marca)


def _anotar_y_preparar_local(directory, anotaciones, *, user, servicios, confirmacion, links):
    """Conservar la misma pareja protegida desde la apertura hasta el último enlace."""
    previas = _contrastar_anteriores(directory, anotaciones, user=user)
    acreditadas = _revalidar_perfiles(directory, confirmacion)
    marcas = {}
    with ExitStack() as proteccion:
        identidades = _identificar(directory, previas, crear=True, acreditadas=acreditadas,
                                   proteccion=proteccion, marcas_abiertas=marcas)
        # El acceso pudo cambiar durante la apertura. La constancia se confirma
        # por separado para que sobreviva a una interrupción posterior.
        servicios.titular()
        _contrastar_marcas(directory, marcas)
        _anotar_pareja(anotaciones, identidades, user=user)
        _exigir_exclusion()
        _revalidar_pareja(identidades, user=user)
        _preparar_local(directory, identidades, servicios.project_id, user, links)
        # Una sustitución temporal puede dejar su marca solo en el enlace.
        # También hay que revisar las dos rutas tras preparar el último.
        if {name: link.marca for name, link in links.items()} != marcas:
            raise Impedimento(PERFILES_CAMBIADOS)
        _contrastar_marcas(directory, marcas)


def _emparejar(directory, identidades, user, links, models=None, *, sesion=False):
    """Vincular cada perfil al titular con la constancia local del anfitrión.

    El libro exige un fondo registrado. Su rechazo se propaga sin alternativa local.
    """
    from kit import planificar
    from kit.nucleo import identidad
    from . import fundadores

    issuer = directory / "emisor"
    public = identidad.keypair(issuer)

    def clock():
        return datetime.fromtimestamp(int(time()), UTC).isoformat()

    # Preparar ambos antes de vincular. La apertura puede haber dado tiempo a un
    # alta. Contrastar la pareja entera en cada enlace.
    runners = {
        name: planificar.open_runner(directory / name.lower(), name.lower(), identidades[name],
                                     web_key=public, capacity=1, model=model, clock=clock)
        for name, model in (models if sesion else perfiles(models)).items()
    }
    for name, runner in runners.items():
        if user is not None:
            _exigir_exclusion()
            _revalidar_pareja(identidades, user=user, exigir_fondo=True)
        links[name] = fundadores.pair_runner(
            name, runner, user=user, sign=lambda payload: identidad.sign(issuer, payload))


def conectado(directory, *, user, servicios, transporte=None, fondo=None):
    """Identificar y vincular a los fundadores. Conectar no arranca ni autoriza.

    Con ``fondo`` se acredita antes el periodo mediante presupuesto_real. Sin él
    se conserva el recorrido anterior, que no escribe la configuración del fondo.
    Si ya consta un alta, vincula a la pareja con el libro. Si no consta, solo la
    anota y entrega un trabajador ``local``, sin presencia ni posibilidad de trabajar.
    La pareja anotada se exige en las conexiones posteriores.
    Ambos recorridos se rechazan dentro de una transacción externa.
    """
    return _conectado(directory, user=user, servicios=servicios, transporte=transporte, fondo=fondo)


@contextmanager
def _conectado(directory, *, user, servicios, transporte=None, fondo=None, confirmacion=None):
    """Recorrido de conectado. La terminal añade la decisión de _confirmar_identidades."""
    from kit.nucleo import instalar

    if fondo is not None:
        # Con fondo, la cuenta es obligatoria aunque los servicios no sepan acreditarla.
        presupuesto_real._validar_usuario(user)
    _acreditar_cuenta(servicios, user)
    ficha = None
    sesion = getattr(servicios, 'session_budget', False) is True
    if isinstance(fondo, dict):
        if (('solicitud_sesion_id' in fondo) != sesion or
                (sesion and (not isinstance(fondo['solicitud_sesion_id'], datetime) or
                             fondo['solicitud_sesion_id'] != servicios.solicitud_sesion_id))):
            raise FondoSinAcreditar('La ficha no corresponde a la solicitud')
    if fondo is not None:
        if hasattr(servicios, "modelos"):
            # La selección de modelos reconstruye el libro. Diagnosticar primero
            # los antecedentes, sin crear el directorio; se revalidan al vincular.
            _exigir_confirmacion()
            with _constancia() as anotaciones:
                previas = _previas_confirmadas(user, confirmacion)
                if previas:
                    _contrastar_huellas(previas, anotaciones, user=user)
                else:
                    _pareja_anterior(anotaciones, user)
                ficha = _ficha(fondo, _modelos_servicio(servicios))
        else:
            ficha = _ficha(fondo)
    if ficha is not None and not callable(getattr(presupuesto_real, "preparar_fondo", None)):
        raise FondoSinAcreditar("El alta privada del periodo todavía no está disponible")
    if user is not None:
        # También al reconectar: las huellas leídas podrían estar aún sin confirmar.
        _exigir_confirmacion()
    directory = instalar.private(_directorio(directory))
    with _exclusivo(directory):
        links = {}
        trabajador = Trabajador(links, servicios, transporte=transporte)
        try:
            # Un solo proceso consulta los antecedentes, los anota o acredita, y vincula.
            # También al reconectar: otra conexión podría estar anotando su pareja.
            # Solo los dobles históricos carecen de cuenta, y no usan la base.
            con_cuenta = user is not None
            with _constancia() if con_cuenta else nullcontext("") as anotaciones:
                # Tras la espera y antes de consultar los antecedentes.
                _revalidar_perfiles(directory, confirmacion)
                # Otro proceso pudo acreditar el fondo entretanto.
                previas = _previas_confirmadas(user, confirmacion)
                sin_fondo = con_cuenta and not previas and ficha is None
                if con_cuenta and previas:
                    _contrastar_huellas(previas, anotaciones, user=user)
                if sin_fondo:
                    if sesion:
                        raise FondoSinAcreditar('Falta acreditar el periodo de la sesión')
                    trabajador.local = True
                    _anotar_y_preparar_local(directory, anotaciones, user=user, servicios=servicios,
                                             confirmacion=confirmacion, links=links)
                else:
                    if ficha is not None:
                        identidades = _preparar_fondo(directory, previas, ficha, user=user,
                                                      servicios=servicios, anotaciones=anotaciones,
                                                      confirmacion=confirmacion)
                    else:
                        acreditadas = _revalidar_perfiles(directory, confirmacion)
                        identidades = _identificar(directory, previas, crear=True, acreditadas=acreditadas,
                                                  **({'nombres': _modelos_servicio(servicios)} if sesion else {}))
                    if con_cuenta:
                        _exigir_exclusion()
                        _revalidar_pareja(identidades, user=user, exigir_fondo=True)
                    if hasattr(servicios, "modelos"):
                        _emparejar(directory, identidades, user, links, _modelos_servicio(servicios),
                                   **({'sesion': True} if sesion else {}))
                    else:
                        _emparejar(directory, identidades, user, links)
            yield trabajador
        finally:
            trabajador.cerrar()


def comprobar(directory, *, user, servicios):
    """Leer los estados sin crear perfiles, registrar presencia ni enviar.

    Un directorio que la conexión rechazaría por sus antecedentes se rechaza aquí con
    el mismo motivo, en lugar de mostrar sus identidades como preparadas. Si todavía no
    existe, unos antecedentes ilegibles o contradictorios también se rechazan. Cuando son
    válidos se devuelven identidades vacías, sin crear el directorio.
    """
    event_id = _acreditar_cuenta(servicios, user)
    directory = _directorio(directory)
    identidades = {}
    if directory.is_dir():
        with _exclusivo(directory):
            previas = _huellas_previas(user)
            # Solo los dobles históricos carecen de cuenta, y no usan la base.
            if user is not None:
                anotaciones = _anotaciones_actuales()
                if previas:
                    _contrastar_huellas(previas, anotaciones, user=user)
                else:
                    previas = _contrastar_anteriores(directory, anotaciones, user=user)
            identidades = _identificar(directory, previas, crear=False, **(
                {'nombres': _modelos_servicio(servicios)} if getattr(servicios, 'session_budget', False) is True else {}))
    elif user is not None:
        # Los antecedentes son del titular, no del directorio. Sin perfiles que comparar,
        # solo se exige que sean legibles y no se contradigan.
        previas = _huellas_previas(user)
        anotaciones = _anotaciones_actuales()
        if previas:
            _contrastar_huellas(previas, anotaciones, user=user)
        else:
            _pareja_anterior(anotaciones, user)
    return identidades, estados(servicios, identidades, event_id)


def _mostrar_identidades(identidades, models=None):
    for name, model in perfiles(models).items():
        agent_id = identidades.get(name)
        print(name, "·", agent_id[:12] if agent_id else "Sin preparar", "·", model, flush=True)


def _mostrar_estados(actuales, previos=None):
    for clave, estado in actuales.items():
        if previos is None or previos.get(clave) != estado:
            print(ETIQUETAS[clave], "·", "Disponible" if estado["ready"] else estado["reason"],
                  flush=True)


def atender(trabajador, parar, *, dormir=sleep):
    """Esperar el permiso y trabajar solo mientras siga vigente."""
    previos, anterior = {}, None
    while not parar():
        resultado = trabajador.paso()
        _mostrar_estados(trabajador.estados, previos)
        previos = trabajador.estados
        if resultado != anterior or resultado["state"] in AVANCES:
            motivo = resultado["reason"]
            print("La Horda ·", TEXTOS[resultado["state"]] + (" · " + motivo if motivo else ""), flush=True)
        anterior = resultado
        if not parar():
            dormir(0.5 if resultado["state"] in AVANCES else 4)


class _Argumentos(argparse.ArgumentParser):
    def error(self, message):
        # argparse repite el valor rechazado, que podría ser una clave.
        self.exit(2, "Argumentos no válidos. Usa --help. No escribas claves en la línea de órdenes\n")


def _argumentos(argv):
    parser = _Argumentos(prog="python -m servidor.agentes.conexion_real", allow_abbrev=False,
                         description="Ejecutor privado de Atlas y Nara. CONECTAR CON LÍMITES acredita los límites sin conceder permiso")
    parser.add_argument("--proyecto", required=True, help="Identificador del proyecto")
    parser.add_argument("--directorio", required=True, type=Path,
                        help="Directorio privado de identidades, fuera del proyecto")
    parser.add_argument("--comprobar", action="store_true",
                        help="Mostrar los estados y terminar, sin registrar presencia ni enviar")
    return parser.parse_args(argv)


def _pedir_instante(texto):
    valor = input(texto + " (AAAA-MM-DD HH:MM o AAAA-MM-DD HH:MM:SS, UTC) > ").strip()
    for formato in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            fecha = datetime.strptime(valor, formato)
        except ValueError:
            continue
        return int(fecha.replace(tzinfo=UTC).timestamp())
    raise FondoInvalido("La fecha no es válida. Usa AAAA-MM-DD HH:MM o AAAA-MM-DD HH:MM:SS en UTC")


def _pedir_entero(texto):
    valor = input(texto + " > ").strip()
    if not re.fullmatch("[0-9]{1,19}", valor):
        raise FondoInvalido("Escribe un entero positivo, sin separadores")
    return int(valor)


def _pedir_fondo(models=None):
    """Datos no secretos elegidos por el titular. Ninguno tiene valor por defecto."""
    print("Datos del periodo incluido. No escribas claves. Nada se consulta al proveedor.")
    ficha = dict(period_start=_pedir_instante("Inicio del periodo"),
                 period_end=_pedir_instante("Fin del periodo, exclusivo"),
                 included_micros=_pedir_entero("Saldo incluido, en microcréditos"),
                 daily_tokens=presupuesto_real.POR_IDENTIDAD)
    ficha["individual"] = {name: _pedir_entero("Tope diario de " + name + ", en tokens")
                           for name in perfiles()}
    ficha["versions"] = {model: input("Versión de la tarifa de " + model + " > ").strip()
                         for model in dict.fromkeys(perfiles(models).values())}
    ficha["included_only"] = input(
        "Si las recargas están excluidas escribe SIN RECARGAS > ").strip() == "SIN RECARGAS"
    ficha = _ficha(ficha, models)
    if input("Para solicitar el alta con estos datos escribe ACREDITAR > ").strip() != "ACREDITAR":
        raise Impedimento("Alta del periodo cancelada. No se ha conectado")
    return ficha


def _confirmar_conexion(models=None):
    """Opciones de conexión, o None si el titular no confirma."""
    print("Conectar registra la presencia si ya constan los límites. El inicio se autoriza después en el portal.")
    print("Para acreditar además los límites del periodo escribe CONECTAR CON LÍMITES.")
    orden = input("Para acreditar los límites escribe CONECTAR CON LÍMITES. Para conectar este proyecto escribe CONECTAR > ").strip()
    if orden in ("CONECTAR CON LÍMITES", "CONECTAR CON FONDO"):
        return dict(fondo=_pedir_fondo(models))
    return {} if orden == "CONECTAR" else None


def _confirmar_identidades(directory, user):
    """No crear a Atlas o Nara desde la terminal sin que el titular lo confirme.

    Las conexiones de versiones anteriores pueden no haber dejado constancia. Esta
    orden no la sustituye: conectado contrasta después la que exista. Si ya consta
    una pareja no se pregunta, porque ninguna respuesta permitiría crear otra.

    Devuelve los perfiles vistos antes de preguntar y si se autorizó crear los que
    faltan. _revalidar_perfiles lo contrasta después, con el directorio bloqueado.
    """
    directory = _directorio(directory)
    vistos = _perfiles_locales(directory)
    faltan = [name for name in perfiles() if name not in vistos]
    if (_huellas_previas(user) or not faltan
            or _pareja_anterior(_anotaciones_actuales(), user)):
        return dict(vistos=vistos, nuevas=False)
    print("Faltan perfiles en este directorio ·", ", ".join(faltan) + ".",
          "Si ya los conectaste desde otro, usa ese.")
    if input("Para crear los que faltan escribe IDENTIDADES NUEVAS > ").strip() != "IDENTIDADES NUEVAS":
        raise Impedimento("Conexión cancelada. " + DIRECTORIO_ORIGINAL)
    return dict(vistos=vistos, nuevas=True)


def _ejecutar(args):
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "servidor.ensayo")
    import django
    django.setup()
    from .piloto_fundadores import _signin, _stopping

    print("La Horda · Ejecutor privado de Atlas y Nara", flush=True)
    user = _signin()
    servicios = _servicios(args.proyecto, user)
    if args.comprobar:
        identidades, actuales = comprobar(args.directorio, user=user, servicios=servicios)
        _mostrar_identidades(identidades, _modelos_servicio(servicios))
        _mostrar_estados(actuales)
        print("La Horda · Comprobación terminada sin envíos")
        return 0
    # Una sesión válida no acredita la titularidad. Contrastarla antes de preguntar nada.
    try:
        servicios.titular()
    except PermissionError:
        raise Impedimento("Solo el titular del proyecto puede conectar") from None
    opciones = _confirmar_conexion(_modelos_servicio(servicios))
    if opciones is None:
        return 0
    # También sin fondo: la primera pareja anotada será obligatoria en adelante.
    confirmacion = _confirmar_identidades(args.directorio, user)
    with (_stopping() as parar,
          _conectado(args.directorio, user=user, servicios=servicios, confirmacion=confirmacion,
                     **opciones) as trabajador):
        _mostrar_identidades({name: link.agent_id for name, link in trabajador.links.items()}, _modelos_servicio(servicios))
        if trabajador.local:
            print("La Horda ·", PREPARACION_LOCAL, flush=True)
        print("Ctrl+C para desconectar", flush=True)
        atender(trabajador, parar)
    print("La Horda · Fundadores desconectados")
    return 0


def main(argv=None):
    args = _argumentos(argv)
    try:
        if not re.fullmatch("[0-9a-f]{32}", args.proyecto):
            raise Impedimento("Copia el identificador del proyecto desde el portal")
        if not sys.stdin.isatty():
            raise Impedimento("Se necesita la terminal interactiva del titular")
        return _ejecutar(args)
    except (EOFError, KeyboardInterrupt):
        print("\nLa Horda · Fin de la ejecución local")
        return 0
    except Impedimento as exc:
        mensaje = str(exc)
    except Exception as exc:
        # El texto de la excepción puede contener rutas o datos privados.
        mensaje = ("Comprueba el portal local, el acceso del titular y las identidades · "
                   + type(exc).__name__)
    print("La Horda ·", mensaje, file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
