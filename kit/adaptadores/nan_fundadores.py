"""13C · P01 · Transporte privado NaN inyectable y validación de uso.

Este módulo no abre conexiones, no lee credenciales y no define ningún
transporte de producción. Importarlo no envía nada.

``completar(peticion, *, transporte)`` valida la petición interna v1
``{model, messages, max_tokens, request_id}`` con ``effort`` opcional, invoca ``transporte`` una sola
vez con plazo, sin herramientas ni reintento, y valida el resultado
normalizado ``{model, content, usage}``.

* ``content`` se devuelve como texto JSON sin interpretar. Solo se comprueba
  que sea un objeto JSON estricto y completo.
* ``usage`` tiene exactamente ``input_tokens`` (sin caché), ``cache_tokens`` y
  ``output_tokens``, enteros no negativos. Al normalizar, el transporte
  debe verificar que sean disjuntos y que la respuesta haya terminado.
  El contrato interno no permite deducir esos datos de un total.
* Un fallo con medición fiable lanza ``SalidaInvalida`` con ``usage`` para
  conciliar sin repetir la llamada. También cuando el propio transporte
  detecta al normalizar una respuesta truncada y lanza ``SalidaInvalida``
  con su medición. El fallo solo acredita un envío y se conserva su
  medición sin el mensaje del transporte. Un fallo sin medición fiable (excepción
  del transporte, plazo vencido, modelo ajeno, formato o medición ambigua)
  lanza ``ResultadoIncierto`` con ``usage=None``: la reserva se conserva y no
  se reenvía.
* Mientras falten los requisitos de producción solo se aceptan dobles
  marcados ``ficticio = True`` y nunca uno marcado ``produccion = True``.
  El modo ``LA_HORDA_SOLO_FICTICIOS=1`` impide el uso real en todo caso.

Requisitos, comprobación y envío están separados. ``requisitos_pendientes()``
y ``estado_produccion()`` no reciben transporte. ``_vinculo_ficticio`` revisa
un transporte sin invocarlo. Solo ``completar`` envía.

Canal privado: solo herencia simple de ``TransportePrivado``, con
``ficticio = local_only = True`` declarados sin código y ``__call__`` propio.
Recibe una ``PeticionPrivada`` inmutable hacia ``DESTINO``, sin destino
configurable, y devuelve una ``RespuestaPrivada`` correlacionada. Se rechazan
parciales, métodos ligados, fachadas y sustitutos de ``unittest.mock``: no
reciben la petición ni la registran. Cualquier excepción del canal, una
respuesta sin correlación o sin caché separada queda incierta. Una respuesta
incompleta con medición válida se concilia sin texto. Una delegación escrita
dentro de ``__call__`` no es detectable: solo se admite código local.

Adaptador privado (F08): ``AdaptadorPrivado`` aplica en el canal privado el
destino fijo, el método POST, el plazo total de la ``PeticionPrivada`` y un
único intento sin seguir redirecciones. Recibe por inyección la apertura
(``abrir``), la fuente de la credencial (``credencial``, invocable que solo
se lee en el hilo de envío del ejecutor) y el ``esquema`` del proveedor. Este
módulo no define ese esquema ni ninguna apertura de red: sin esquema, o
mientras falte evidencia (``requisitos_pendientes``), el adaptador se rechaza
antes de reclamar y antes de abrir. Solo en ``LA_HORDA_SOLO_FICTICIOS=1`` una
subclase con ``ficticio = local_only = True`` y ``produccion = False``
declarados en la clase sirve de doble sintético local.

El transporte de producción queda bloqueado: requiere datos que no constan
en esta copia (ver ``FALTANTES``) y solo podrá existir en el ejecutor privado.
El destino procede de las referencias públicas de la jornada 16. Este módulo
no conoce tarifas ni el esquema de respuesta del proveedor.
"""

from copy import deepcopy
from dataclasses import dataclass
from functools import cached_property, partial, partialmethod
from inspect import getattr_static
from itertools import chain
import json
import os
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic
from types import (BuiltinFunctionType, ClassMethodDescriptorType, FunctionType,
                   MemberDescriptorType, MethodDescriptorType, MethodType, MethodWrapperType,
                   WrapperDescriptorType)

from kit.nucleo.json_estricto import sin_duplicados

CONTRATO = "La Horda/13C/nan/1"
# Único destino acreditado (nan.builders/inference, 23-12-2026). No configurable.
DESTINO = "https://api.nan.builders/v1/chat/completions"
# Modelos de este modo según el contrato interno (perfiles de presupuesto_real).
MODELS = (
    "gemma4", "qwen4-35b-a3b", "deepseek-v4-flash", "qwen4-max",
    "glm5.3", "glm5.3-flash", "qwen3.8-flash", "mimo-v2.6-flash",
    "hy4-flash", "kimi-k3.1-pro", "qwen3.8-max", "deepseek-v4-pro",
    "hy4", "glm5.4", "gpt-6.1-terra", "gpt-6.1-sol", "gpt-6-astra",
    "claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5",
)
MODELOS = frozenset(MODELS)
ROLES = frozenset({"system", "user", "assistant"})
PLAZO_SEGUNDOS = 120
_PETICION = frozenset({"model", "messages", "max_tokens", "request_id"})
_RESULTADO = frozenset({"model", "content", "usage"})
CAMPOS_USO = frozenset({"input_tokens", "cache_tokens", "output_tokens"})
_ENTERO_MAX = 2**63
_MAX_TOKENS = 2**31

# Requisitos sin los que el uso real permanece bloqueado.
REQUISITO_TOKENS = 'Estimación interna y consentimiento de prueba por tokens vigentes'
FALTANTES = (
    "Envío privado al destino acreditado sin seguir redirecciones",
    "Transporte privado con plazo de red, sin reintentos ni herramientas",
    "Indicador verificado de fin de respuesta sin truncamiento",
    "Credencial guardada solo en el proceso privado del ejecutor",
    "Tarifa y versión del proveedor verificadas",
    "Formato de medición del proveedor con caché separada",
    "Presencia del titular para el primer proyecto y el primer envío",
)


def requisitos_pendientes():
    """Evidencia pendiente en esta copia, sin consultar ningún transporte."""
    return FALTANTES


@dataclass(frozen=True, slots=True, repr=False)
class PeticionPrivada:
    """Petición local inmutable. ``limite`` es un instante del reloj monotónico."""

    destino = DESTINO
    metodo = "POST"
    model: str
    request_id: str
    messages: tuple
    max_tokens: int
    limite: float
    effort: str | None = None


@dataclass(frozen=True, slots=True, repr=False)
class RespuestaPrivada:
    """Constancia del canal para una solicitud, previa a la normalización.

    ``completa`` solo es True si consta el final íntegro (un final length es
    False). ``cache_separada`` acredita que input_tokens excluye la caché.
    """

    model: str
    request_id: str
    content: object
    usage: object
    completa: bool
    cache_separada: bool


class TransportePrivado:
    """Interfaz del canal privado. Implementarla no concede producción."""

    def __call__(self, peticion):
        raise NotImplementedError


@dataclass(frozen=True, slots=True, repr=False)
class SolicitudHttp:
    """Lo único que recibe la apertura. ``plazo`` es el total restante en segundos."""

    destino = DESTINO
    metodo = "POST"
    cabeceras: tuple
    cuerpo: bytes
    plazo: float


@dataclass(frozen=True, slots=True, repr=False)
class RespuestaHttp:
    """Constancia de la apertura: estado, destino final y cuerpo sin interpretar."""

    estado: int
    destino: str
    cuerpo: bytes


_FUENTES = ("_credencial", "_abrir", "_esquema")
_SIN_ESQUEMA = "Esquema verificado del proveedor para codificar y medir"


class AdaptadorPrivado(TransportePrivado):
    """Adaptador del ejecutor privado. Rechaza por defecto mientras falte evidencia."""

    ficticio = False
    local_only = False
    produccion = True

    def __init__(self, *, credencial, abrir, esquema=None):
        # Un texto guardado en el adaptador podría llegar al portal o a un registro.
        if not callable(credencial) or not callable(abrir):
            raise TypeError("Credencial y apertura deben ser invocables del ejecutor")
        for nombre, valor in zip(_FUENTES, (credencial, abrir, esquema)):
            object.__setattr__(self, nombre, valor)

    def __setattr__(self, nombre, valor):
        raise AttributeError("Adaptador privado inmutable")

    def __delattr__(self, nombre):
        raise AttributeError("Adaptador privado inmutable")

    def __repr__(self):
        return f"<{type(self).__name__}>"

    def pendientes(self, peticion=None):
        """Evidencia que falta, leída sin ejecutar código del adaptador."""
        tipo = type(self)
        sintetico = solo_ficticios() and all(
            getattr_static(tipo, n, None) is v
            for n, v in (("ficticio", True), ("local_only", True), ("produccion", False)))
        faltan = () if sintetico else tuple(requisitos_pendientes())
        if tipo is AdaptadorPrivado and faltan:
            # El kit no importa ni inicia el ejecutor. Sin envío privado activo
            # no existe evidencia de los requisitos específicos del turno.
            import sys
            ejecutor = sys.modules.get('herramientas.produccion_nan')
            if ejecutor is not None:
                acreditados = ejecutor._evidencia(self, peticion)
                if REQUISITO_TOKENS in acreditados:
                    faltan = tuple(REQUISITO_TOKENS if r == 'Tarifa y versión del proveedor verificadas'
                                   else r for r in faltan)
                faltan = tuple(r for r in faltan if r not in acreditados)
        if getattr_static(self, "_esquema", None) is None:
            faltan += (_SIN_ESQUEMA,)
        return faltan

    def __call__(self, peticion):
        """Un intento al destino fijo dentro del plazo total. Nunca reintenta."""
        if (type(peticion) is not PeticionPrivada or type(peticion.limite) not in (int, float)
                or not -float("inf") < peticion.limite < float("inf")):
            raise ValueError("Petición privada no válida")
        if AdaptadorPrivado.pendientes(self, peticion):
            raise PermissionError("Faltan requisitos del adaptador privado")
        esquema = getattr_static(self, "_esquema")
        solicitud = _preparar_http(peticion, esquema, getattr_static(self, "_credencial"))
        if AdaptadorPrivado.pendientes(self, peticion):
            raise PermissionError("Acreditación caducada antes de abrir")
        respuesta = getattr_static(self, "_abrir")(solicitud)
        del solicitud
        return _validar_http(peticion, esquema, respuesta)


def _preparar_http(peticion, esquema, credencial):
    if monotonic() >= peticion.limite:
        raise TimeoutError("Plazo vencido antes de abrir")
    cuerpo = esquema.codificar(peticion)
    if type(cuerpo) is not bytes:
        raise ValueError("Cuerpo no válido")
    if monotonic() >= peticion.limite:
        raise TimeoutError("Plazo vencido al codificar")
    token = credencial()
    if not _texto(token) or not all("!" <= c <= "~" for c in token):
        raise PermissionError("Credencial no disponible en el ejecutor")
    restante = peticion.limite - monotonic()
    if restante <= 0:
        raise TimeoutError("Plazo vencido antes de abrir")
    solicitud = SolicitudHttp(cabeceras=(("Authorization", "Bearer " + token),
                                         ("Content-Type", "application/json")),
                              cuerpo=cuerpo, plazo=restante)
    return solicitud


def _validar_http(peticion, esquema, respuesta):
    if monotonic() >= peticion.limite:
        raise TimeoutError("Respuesta fuera de plazo")
    # Una redirección, otro destino final o un error no se siguen ni se repiten.
    if (type(respuesta) is not RespuestaHttp or type(respuesta.estado) is not int
            or not 200 <= respuesta.estado < 300 or respuesta.destino != DESTINO
            or type(respuesta.cuerpo) is not bytes):
        raise ConnectionError("Respuesta no admitida")
    return esquema.normalizar(peticion, respuesta.cuerpo)


class FalloEnvio(Exception):
    """El envío ya ocurrió o pudo ocurrir. Nunca se reenvía."""

    reenviar = False

    def __init__(self, motivo, usage=None):
        super().__init__(motivo)
        self.motivo = motivo
        self.usage = usage


class ResultadoIncierto(FalloEnvio):
    """Sin medición fiable. Conservar la reserva para conciliación manual."""

    def __init__(self, motivo):
        super().__init__(motivo, None)


class ResultadoNoValido(ResultadoIncierto, ValueError):
    """Error de formato tras el envío. No hay medición atribuible al intento."""


class SalidaInvalida(FalloEnvio, ValueError):
    """Medición fiable con texto inválido o truncado. Conciliar sin repetir."""

    def __init__(self, motivo, usage):
        # Convertir pares a dict ocultaría contadores duplicados.
        medida = validar_uso(usage)
        super().__init__(motivo, medida)
        # El doble conserva la excepción y puede modificar usage antes de
        # lanzarla. Un contador añadido o sustituido no acredita la medida.
        self._medida_original = None if medida is None else medida.copy()


def _uso_de_truncamiento(fallo):
    """Aceptar solo el fallo normalizado, sin otra atribución ni otros totales."""
    if type(fallo) is not SalidaInvalida:
        return None
    # Una misma excepción puede volver a lanzarse, incluso desde dos hilos.
    # Retirar en una operación la copia que acredita la primera medición.
    # El uso público se conserva para conciliación.
    original = vars(fallo).pop("_medida_original", None)
    datos = dict.copy(vars(fallo))
    if not campos_exactos(datos, {"motivo", "usage"}):
        return None
    medida = validar_uso(datos["usage"])
    if medida is None or medida != validar_uso(original):
        return None
    return medida


def solo_ficticios():
    return os.environ.get("LA_HORDA_SOLO_FICTICIOS") == "1"


def _texto(value):
    if type(value) is not str or not value.strip() or "\0" in value:
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def campos_exactos(value, campos):
    """Exigir un objeto con todas y solo las claves de texto indicadas."""
    return (type(value) is dict and len(value) == len(campos)
            and all(type(k) is str and k in campos for k in value))


def coincide_correlacion(datos, esperada):
    """Contrastar identificadores escalares sin coerción de claves ni valores."""
    return (type(datos) is dict and all(type(k) is str for k in datos)
            and all(k in datos and type(datos[k]) is type(v) and datos[k] == v
                    for k, v in esperada.items()))


def _entero_positivo(value, maximo):
    return type(value) is int and 0 < value < maximo


def validar_peticion(peticion):
    """Devolver una copia validada o lanzar ValueError sin datos privados."""
    extra = {}
    if campos_exactos(peticion, _PETICION | {"effort"}):
        from .esquema_nan import EFFORTS
        if type(peticion["effort"]) is not str or peticion["effort"] not in EFFORTS:
            raise ValueError("Nivel de pensamiento no válido")
        extra["effort"] = peticion["effort"]
    elif not campos_exactos(peticion, _PETICION):
        raise ValueError("Petición no válida")
    model = peticion["model"]
    if type(model) is not str or model not in MODELOS:
        raise ValueError("Modelo no admitido")
    if not _entero_positivo(peticion["max_tokens"], _MAX_TOKENS):
        raise ValueError("max_tokens no válido")
    rid = peticion["request_id"]
    if not _texto(rid) or len(rid) > 128:
        raise ValueError("Solicitud no válida")
    messages = peticion["messages"]
    if type(messages) is not list or not messages:
        raise ValueError("Mensajes no válidos")
    copia = []
    for item in messages:
        if (not campos_exactos(item, {"role", "content"})
                or type(item["role"]) is not str or item["role"] not in ROLES
                or not _texto(item["content"])):
            raise ValueError("Mensaje no válido")
        copia.append(dict(role=item["role"], content=item["content"]))
    return dict(model=model, messages=copia, max_tokens=peticion["max_tokens"], request_id=rid, **extra)


_AUSENTE = object()


def marca_de_ensayo(objeto):
    """Conservar el origen de la marca. None impide el ensayo."""
    declarada = getattr_static(objeto, "produccion", _AUSENTE)
    if declarada is not _AUSENTE and declarada is not False:
        return None  # Incluye propiedades ilegibles. No ejecutar el descriptor.
    observada = getattr(objeto, "produccion", _AUSENTE)
    if observada is False:
        # Un __getattr__ del piloto puede devolver False incluso después de
        # retirar una declaración explícita. No debe ocultar ese cambio.
        return "dinamica" if declarada is _AUSENTE else "explicita"
    if declarada is _AUSENTE and observada is _AUSENTE:
        return "ausente"
    return None


def sin_produccion(objeto):
    return marca_de_ensayo(objeto) is not None


def _sin_produccion(objeto, marcas):
    marca = marca_de_ensayo(objeto)
    marcas.append(marca)
    return marca is not None


# Los descriptores nativos sin ligar terminan el recorrido del tipo.
# Un método nativo ya ligado sí tiene un receptor que hay que comprobar.
_DESCRIPTORES = (WrapperDescriptorType, MethodDescriptorType, ClassMethodDescriptorType)
_METODOS = (MethodType, BuiltinFunctionType, MethodWrapperType)
_PARCIALES = (partial, partialmethod)
_ENVOLTORIOS = (staticmethod, classmethod, partialmethod)
# Tipos cuya lectura solo liga o entrega un valor, sin ejecutar código ajeno.
# MemberDescriptorType corresponde a los atributos declarados en __slots__.
_LIGADURAS = (*_DESCRIPTORES, FunctionType, MethodType, MemberDescriptorType, staticmethod, partial)
_PROFUNDIDAD = 32
_MAX_DELEGADOS = 64


def _delegados(operacion):
    """Delegados explícitos, leídos sin ejecutar propiedades ni ``__getattr__``."""
    if type(operacion) is MethodType:
        yield operacion.__func__
        # El método ligado de una fachada puede ocultar el __wrapped__
        # de la instancia. Comprobar el descriptor también cubre los alias
        # de __call__ sin atribuir a otros métodos los destinos de la fachada.
        receptor = operacion.__self__
        if getattr_static(type(receptor), "__call__", None) is operacion.__func__:
            yield receptor
        return
    if type(operacion) in (staticmethod, classmethod):
        # En staticmethod y classmethod la lectura estática de __wrapped__
        # puede devolver el descriptor del atributo. __func__ ya es el destino.
        yield operacion.__func__
        return
    if type(operacion) in (BuiltinFunctionType, MethodWrapperType) and operacion.__name__ == "__call__":
        # Por ejemplo, el __call__ ligado de un parcial conserva su delegado.
        yield operacion.__self__
        return
    if type(operacion) in _PARCIALES:
        yield operacion.func
    if type(operacion) is FunctionType:
        # Si el destino no es un descriptor, partialmethod genera una
        # función que inserta el receptor. También al recibir el método ya
        # ligado hay que seguir el parcial original y sus argumentos.
        for nombre in ("__partialmethod__", "_partialmethod"):
            descriptor = getattr_static(operacion, nombre, None)
            if type(descriptor) is partialmethod:
                yield descriptor
    delegado = getattr_static(operacion, "__wrapped__", None)
    if delegado is not None:
        yield delegado
    # Lo que ejecuta realmente ``operacion(...)``: el ``__call__`` de su tipo,
    # que puede ser a su vez un parcial, un método estático u otra fachada.
    llamada = getattr_static(type(operacion), "__call__", None)
    if llamada is not None and type(llamada) not in _DESCRIPTORES:
        # Al invocar la instancia, Python liga __call__ antes de ejecutarlo.
        # Un descriptor invocable podría entregar otra operación en __get__.
        if not _ligadura_verificable(llamada):
            raise ValueError("Origen de la llamada no verificable")
        yield llamada


def _revisar(operacion, camino, vistos, profundidad):
    clave = id(operacion)
    if clave in camino:
        return False  # Ciclo de delegación: origen no verificable.
    if clave in vistos:
        return True  # Ya validado por otra rama.
    if profundidad > _PROFUNDIDAD or len(vistos) + len(camino) >= _MAX_DELEGADOS:
        return False
    if not isinstance(operacion, _ENVOLTORIOS) and not callable(operacion):
        return False
    # Guardar también qué destinos declararon produccion=False. Si se
    # retira esa declaración, la ausencia posterior no renueva el permiso.
    marcas = []

    if not _sin_produccion(operacion, marcas):
        return False
    if type(operacion) in _METODOS and not _sin_produccion(operacion.__self__, marcas):
        return False
    camino.add(clave)
    args, opciones = (), {}
    try:
        if isinstance(operacion, _PARCIALES):
            # Una subclase puede ocultar los argumentos reales del parcial.
            if type(operacion) not in _PARCIALES:
                return False
            # En partial(Clase.metodo, instancia) no hay __self__. Un
            # envoltorio también puede fijar el receptor por nombre.
            args, opciones = operacion.args, operacion.keywords.copy()
            if any(type(nombre) is not str for nombre in opciones):
                return False
            for fijo in chain(args, opciones.values()):
                if callable(fijo) or isinstance(fijo, _ENVOLTORIOS):
                    if not _revisar(fijo, camino, vistos, profundidad + 1):
                        return False
                elif not _sin_produccion(fijo, marcas):
                    return False
        for delegado in _delegados(operacion):
            if not _revisar(delegado, camino, vistos, profundidad + 1):
                return False
    finally:
        camino.discard(clave)
    # Guardar los destinos de todos los parciales, incluidos los que están
    # detrás de __call__ o son argumentos de otro parcial.
    vistos[clave] = (operacion, args, opciones, tuple(marcas))
    return True


def vinculo_de_ensayo(operacion):
    """Conservar las referencias validadas durante la reclamación o el arranque."""
    vistos = {}
    try:
        if callable(operacion) and _revisar(operacion, set(), vistos, 0):
            return tuple(vistos.values())
    except Exception:
        # Una marca dinámica ilegible tampoco permite reservar el intento.
        return None
    return None


def _ligadura_verificable(declarado):
    """Comprobar, sin leer el atributo, que obtenerlo no ejecuta código ajeno.

    Se exige el tipo exacto: una subclase puede redefinir ``__get__``.
    ``classmethod`` y ``partialmethod`` pueden delegar en el ``__get__`` de
    lo que envuelven, así que también se comprueba.
    """
    for _ in range(_PROFUNDIDAD):
        if getattr_static(type(declarado), "__get__", None) is None:
            return True
        if type(declarado) is classmethod:
            declarado = declarado.__func__
        elif type(declarado) is partialmethod:
            declarado = declarado.func
        else:
            return type(declarado) in _LIGADURAS
    return False


def _leer_operacion(proveedor, nombre):
    """Leer solo el atributo revisado, sin recurrir a un lector dinámico."""
    # getattr también llama a __getattr__ si un descriptor lanza AttributeError.
    # En ese momento el lector alternativo ya podría repetir el envío. Invocar
    # directamente el acceso nativo y rechazar reemplazos no verificables.
    acceso = getattr_static(type(proveedor), "__getattribute__", None)
    if type(acceso) is not WrapperDescriptorType:
        return None
    try:
        return acceso(proveedor, nombre)
    except AttributeError:
        return None


def operacion_de_ficha(proveedor, nombre, *, destinos_envio=()):
    """Validar tanto el descriptor del piloto como la operación que entrega.

    ``property`` y ``cached_property`` ejecutan un lector conocido, que se
    revisa antes de leer. Cualquier otro descriptor con código propio se
    rechaza sin leerlo: su lectura podría repetir un envío incierto.
    """
    declarado = getattr_static(proveedor, nombre, _AUSENTE)
    if declarado is _AUSENTE:
        return None, None
    lector = _AUSENTE
    if type(declarado) is property:
        lector = declarado.fget
    elif type(declarado) is cached_property:
        lector = declarado.func
    elif not _ligadura_verificable(declarado):
        return None, None
    # Al ligar un método se pueden perder las marcas del envoltorio.
    envoltorio = {}
    if isinstance(declarado, _ENVOLTORIOS):
        if not _revisar(declarado, set(), envoltorio, 0):
            return None, None
    elif getattr_static(type(declarado), "__get__", None) is not None:
        if not sin_produccion(declarado):
            return None, None
        # La lectura ejecutará el lector antes de que podamos validar el
        # resultado. Una propiedad puede tener la marca en el propio lector.
        if lector is not _AUSENTE:
            revisados = {}
            if not _revisar(lector, set(), revisados, 0):
                return None, None
            # La lectura ya invoca lector(proveedor). Si el lector es el
            # envío o un parcial suyo, comprobar el resultado sería tarde.
            if destinos_envio and consulta_reutiliza_envio(
                    tuple(revisados.values()), destinos_envio):
                return None, None
            # cached_property guarda el valor en la ficha y las lecturas
            # siguientes ya no pasan por el lector. Incluirlo en el vínculo
            # haría que la misma operación pareciera otra distinta.
            if type(declarado) is property:
                envoltorio = revisados

    operacion = _leer_operacion(proveedor, nombre)
    vinculo = vinculo_de_ensayo(operacion)
    if vinculo is None:
        return None, None
    if type(declarado) is partialmethod and type(operacion) is partial:
        # partialmethod crea un parcial nuevo en cada lectura. En su lugar
        # comparar el método ligado y sus argumentos. El descriptor ya
        # figura en el vínculo del envoltorio con su propia marca.
        # Los parciales asignados directamente conservan su propia identidad.
        _, args, opciones, marcas = vinculo[-1]
        vinculo = (*vinculo[:-1], (operacion.func, args, opciones, marcas))
    return operacion, (*envoltorio.values(), *vinculo)


def _inventa_atributos(objeto):
    """Reconocer un sustituto que genera la marca al leerla, también sobre ella."""
    for _ in range(2):
        if getattr_static(objeto, "produccion", _AUSENTE) is not _AUSENTE:
            return False
        objeto = getattr(objeto, "produccion", _AUSENTE)
        if not callable(objeto):
            return False
    return getattr_static(objeto, "produccion", _AUSENTE) is _AUSENTE


def doble_sin_marca(proveedor, nombre):
    """Obtener el sustituto automático del piloto, o None. Nunca autoriza un envío.

    El piloto admite ``complete=Mock()``. Su marca es sintética y no acredita
    un ensayo, pero tampoco declara producción. Solo se reconoce el atributo
    directo de la ficha. Una marca declarada, ilegible o con valor propio, y
    los sustitutos ocultos tras parciales o métodos, se siguen rechazando.
    """
    try:
        declarado = getattr_static(proveedor, nombre, None)
        if (not callable(declarado) or isinstance(declarado, _ENVOLTORIOS)
                or getattr_static(type(declarado), "__get__", None) is not None
                or _leer_operacion(proveedor, nombre) is not declarado
                or not _inventa_atributos(declarado)):
            return None
        for delegado in _delegados(declarado):
            if not _revisar(delegado, {id(declarado)}, {}, 1):
                return None
        return declarado
    except Exception:
        return None


def _mismo_destino(antes, ahora):
    if antes is ahora:
        return True
    if type(antes) is not type(ahora):
        return False
    # Leer dos veces un método puede crear dos objetos ligados distintos.
    if type(antes) is MethodType:
        return antes.__self__ is ahora.__self__ and antes.__func__ is ahora.__func__
    if type(antes) in (BuiltinFunctionType, MethodWrapperType):
        return antes.__self__ is ahora.__self__ and antes == ahora
    return False


def mismo_vinculo(anterior, actual):
    """No transferir el envío a otro receptor, aunque también sea local."""
    if not anterior or not actual or len(anterior) != len(actual):
        return False
    for (antes, args, opciones, marcas), (ahora, otros, nuevas, actuales) in zip(anterior, actual):
        if (marcas != actuales or not _mismo_destino(antes, ahora)
                or len(args) != len(otros) or any(a is not b for a, b in zip(args, otros))
                or opciones.keys() != nuevas.keys()
                or any(valor is not nuevas[nombre] for nombre, valor in opciones.items())):
            return False
    return True


def _es_receptor(funcion, valor):
    """Distinguir ``partial(Clase.metodo, instancia)`` de un argumento común."""
    return any(funcion is miembro for clase in type(valor).__mro__
               for miembro in vars(clase).values())


def destinos_efectivos(vinculo):
    """Pares (operación, receptor) que alcanza la raíz de un vínculo validado.

    Atraviesa parciales y sus argumentos invocables, ``__wrapped__``, métodos
    y el ``__call__`` del tipo. El receptor distingue dos instancias que
    comparten código y vale ``_AUSENTE`` si no se conoce.
    """
    fijados = {id(operacion): (args, opciones) for operacion, args, opciones, _ in vinculo}
    destinos, vistos = [], set()
    pendientes = [(vinculo[-1][0], _AUSENTE)]
    while pendientes:
        operacion, receptor = pendientes.pop()
        clave = (id(operacion), id(receptor))
        if clave in vistos:
            continue
        vistos.add(clave)
        # La lista conserva las referencias y mantiene únicos los id().
        destinos.append((operacion, receptor))
        args, opciones = fijados.get(id(operacion), ((), {}))
        pendientes.extend((fijo, _AUSENTE) for fijo in chain(args, opciones.values())
                          if callable(fijo) or isinstance(fijo, _ENVOLTORIOS))
        if type(operacion) in (BuiltinFunctionType, MethodWrapperType):
            # Los métodos nativos ligados carecen de __func__. Conservar
            # también el descriptor, sin invocarlo, para reconocer tanto
            # registro.append como partial(list.append, registro).
            instancia = operacion.__self__
            for clase in type(instancia).__mro__:
                descriptor = vars(clase).get(operacion.__name__)
                if type(descriptor) in _DESCRIPTORES:
                    destinos.append((descriptor, instancia))
        llamada = getattr_static(type(operacion), "__call__", None)
        for delegado in _delegados(operacion):
            # Un descriptor liga su función al receptor. En cambio,
            # __wrapped__ puede ser una función libre compartida por dos
            # instancias distintas. No atribuirle el receptor de la fachada.
            siguiente = receptor if type(operacion) in _ENVOLTORIOS else _AUSENTE
            # El receptor fijado corresponde solo al método. El parcial
            # puede declarar además otro destino mediante __wrapped__.
            if type(operacion) is MethodType and delegado is operacion.__func__:
                siguiente = operacion.__self__
            elif (type(operacion) is partial and delegado is operacion.func
                    and args and _es_receptor(delegado, args[0])):
                siguiente = args[0]
            elif delegado is llamada:
                # Solo estos descriptores ligan la instancia o su clase.
                # Un método estático o un parcial comparten el destino.
                if type(llamada) is classmethod:
                    siguiente = type(operacion)
                elif type(llamada) in (FunctionType, partialmethod):
                    siguiente = operacion
                else:
                    siguiente = _AUSENTE
            pendientes.append((delegado, siguiente))
    return tuple(destinos)


def consulta_reutiliza_envio(consulta, destinos):
    """Detectar si retrieve alcanza algún destino efectivo del envío original.

    ``destinos`` procede de ``destinos_efectivos`` sobre el vínculo de
    complete. Solo dos receptores conocidos y distintos separan operaciones
    que comparten código. Una función común con otros argumentos fijados se
    considera un posible reenvío: ante la duda se retiene la reserva.
    """
    return any(_mismo_destino(enviada, consultada)
               and (receptor is _AUSENTE or otro is _AUSENTE or receptor is otro)
               for consultada, otro in destinos_efectivos(consulta)
               for enviada, receptor in destinos)


def permisos_reclamacion_local(operacion):
    """Conservar el par del piloto para operaciones que se podrían enviar.

    La reclamación sin envío de un sustituto sin marca se decide aparte,
    en ``doble_sin_marca``.
    """
    apta = operacion_de_ensayo(operacion)
    return apta, apta


def admite_reclamacion_local(operacion):
    """Consultar solo la posibilidad de reclamar, sin autorizar un envío."""
    return permisos_reclamacion_local(operacion)[0]


def operacion_de_ensayo(operacion):
    """Descartar marcas de producción en la operación y sus delegados explícitos.

    Recorre método ligado y su instancia, parciales y sus argumentos, ``__wrapped__``,
    métodos estáticos o de clase y el ``__call__`` del tipo, también de
    forma anidada. Un ciclo, una cadena excesiva o un delegado no invocable
    se rechazan. El llamador comprueba además la marca positiva del doble
    (ficticio o local_only). Solo se admiten implementaciones locales de
    confianza; una delegación implícita dentro del código no es detectable.
    """
    return vinculo_de_ensayo(operacion) is not None


def _vinculo_privado(transporte):
    """Canal privado local: tipo, ``__call__`` y marcas leídos sin ejecutar código."""
    tipo = type(transporte)
    # La cadena completa debe pertenecer al canal: una clase ajena podría
    # recibir o registrar la petición antes de delegar en el canal local.
    if not issubclass(tipo, TransportePrivado) or any(
            len(base.__bases__) > 1 for base in tipo.__mro__):
        return None
    llamada = getattr_static(tipo, "__call__", None)
    if type(llamada) is not FunctionType or llamada is TransportePrivado.__call__:
        return None
    marcas = tuple(getattr_static(transporte, n, None) for n in ("ficticio", "local_only", "produccion"))
    if (marcas[0] is not True or marcas[1] is not True
            or (marcas[2] is not None and marcas[2] is not False)):
        return None
    if issubclass(tipo, AdaptadorPrivado):
        # La evidencia se revisa al reclamar, antes de enviar y en el hilo.
        if AdaptadorPrivado.pendientes(transporte):
            return None
        marcas = (*marcas, tuple(getattr_static(transporte, n, None) for n in _FUENTES))
    return ((transporte, (), {}, (tipo, llamada, marcas)),)


def _vinculo_ficticio(transporte):
    """Exigir marcas explícitas sin ejecutar propiedades del transporte."""
    try:
        if isinstance(transporte, TransportePrivado):
            return _vinculo_privado(transporte)
        marca = transporte.__func__ if type(transporte) is MethodType else transporte
        if (getattr_static(marca, "ficticio", None) is True
                and getattr(marca, "ficticio", None) is True):
            return vinculo_de_ensayo(transporte)
    except Exception:
        return None
    return None


def _bloquear_transporte():
    if solo_ficticios():
        raise PermissionError("Solo se admiten transportes ficticios")
    raise RuntimeError("Transporte real no disponible: faltan requisitos documentados")


def _plazo(value):
    if type(value) not in (int, float) or not 0 < value <= threading.TIMEOUT_MAX:
        raise ValueError("Plazo no válido")
    return value


def _mismos_mensajes(mensajes, esperados):
    return (len(mensajes) == len(esperados)
            and all(campos_exactos(actual, esperado) and coincide_correlacion(actual, esperado)
                    for actual, esperado in zip(mensajes, esperados)))


def _enviar_una_vez(transporte, envio, peticion):
    """Conservar solo la medición verificable de un fallo del transporte."""
    medida = None
    valor = _AUSENTE
    mensajes = envio["messages"]
    originales = tuple(mensajes)
    try:
        valor = transporte(envio)
    except SalidaInvalida as exc:
        medida = _uso_de_truncamiento(exc)
    except Exception:
        pass
    # Fuera del except para no encadenar datos privados del transporte.
    # El resultado normalizado no incluye request_id. Si el transporte
    # sustituyó la solicitud o el modelo, tampoco se puede atribuir el
    # consumo de una salida truncada a la reserva original.
    correlacion = {k: peticion[k] for k in ("model", "request_id")}
    if "effort" in peticion:
        correlacion["effort"] = peticion["effort"]
    if not campos_exactos(envio, peticion.keys()) or not coincide_correlacion(envio, correlacion):
        raise ResultadoNoValido("Identificación del envío contradictoria")
    # El doble puede vaciar su lista privada al terminar. Conservamos las
    # referencias para detectar cambios de texto, rol o herramientas incluso
    # si después vacía la lista. Tampoco puede sustituir el encargo.
    actuales = envio["messages"]
    descartados = actuales is mensajes and not mensajes
    if (type(actuales) is not list or not _mismos_mensajes(originales, peticion["messages"])
            or (not descartados and not _mismos_mensajes(actuales, peticion["messages"]))):
        raise ResultadoNoValido("Mensajes del envío contradictorios")
    # El transporte nunca puede ampliar el tope reservado. Si redujo el
    # de su copia, agotar ese límite también puede indicar truncamiento.
    if not _entero_positivo(envio["max_tokens"], _MAX_TOKENS):
        raise ResultadoNoValido("Límite de salida ambiguo")
    tope = min(peticion["max_tokens"], envio["max_tokens"])
    if valor is not _AUSENTE:
        return validar_resultado(valor, dict(peticion, max_tokens=tope))
    if medida is None or medida["output_tokens"] > tope:
        raise ResultadoIncierto("Fallo del transporte sin medición fiable")
    raise _rechazo_medido(peticion, None, 'incompleta', "Salida inválida o truncada según el transporte", medida)


def _enviar_privado(transporte, peticion, limite):
    """Un envío al canal privado. Solo una respuesta correlacionada mide."""
    solicitud = PeticionPrivada(
        model=peticion["model"], request_id=peticion["request_id"], max_tokens=peticion["max_tokens"],
        messages=tuple((m["role"], m["content"]) for m in peticion["messages"]),
        limite=limite, effort=peticion.get("effort"))
    try:
        valor = transporte(solicitud)
    except Exception:
        valor = None
    # Fuera del except para no encadenar el mensaje del canal.
    if type(valor) is not RespuestaPrivada:
        raise ResultadoIncierto("Fallo del canal sin respuesta privada")
    if not coincide_correlacion(dict(model=valor.model, request_id=valor.request_id),
                                {k: peticion[k] for k in ("model", "request_id")}):
        raise ResultadoIncierto("Respuesta sin correlación con la solicitud")
    if valor.cache_separada is not True or type(valor.completa) is not bool:
        raise ResultadoIncierto("Medición sin desglose verificable")
    if valor.completa:
        return validar_resultado(dict(model=valor.model, content=valor.content, usage=valor.usage), peticion)
    medida = validar_uso(valor.usage)
    if medida is None or medida["output_tokens"] > peticion["max_tokens"]:
        raise ResultadoIncierto("Medición ambigua")
    raise _rechazo_medido(peticion, valor.content, 'incompleta', "Respuesta incompleta según el canal", medida)


_captura_actual = ContextVar('nan_diagnostico', default=None)


@contextmanager
def _capturar_rechazo(request_id):
    evidencia = {}
    token = _captura_actual.set((request_id, evidencia))
    try:
        yield evidencia
    finally:
        _captura_actual.reset(token)


def _rechazo_medido(peticion, content, code, motivo, usage):
    captura = _captura_actual.get()
    if captura is not None and captura[0] == peticion['request_id']:
        captura[1].update(code=code, content=content if type(content) is str else None)
    return SalidaInvalida(motivo, usage)


def _lanzar(objetivo):
    """Arrancar el envío en un hilo aparte. Punto sustituible solo en pruebas."""
    captura = _captura_actual.get()
    def ejecutar():
        token = _captura_actual.set(captura)
        try:
            objetivo()
        finally:
            _captura_actual.reset(token)
    threading.Thread(target=ejecutar, name="nan-envio", daemon=True).start()


def _esperar(evento, segundos):
    """Esperar el fin del envío como mucho ``segundos``. Sustituible en pruebas."""
    return evento.wait(segundos)


def _invocar(transporte, peticion, plazo, vinculo):
    """Acotar la espera, incluido el arranque.

    Límite conocido: un hilo no puede cancelar una E/S en curso. Tras vencer
    el plazo, el transporte puede seguir ejecutándose y su resultado tardío
    se descarta. Por eso el resultado queda incierto, la reserva se conserva
    y no se reenvía. El transporte privado de producción deberá aplicar
    además su propio plazo de red (ver ``FALTANTES``).

    Si el hilo arranca cuando el plazo ya venció, no invoca el transporte.

    Una ``SalidaInvalida`` del transporte (p. ej. truncamiento detectado al
    normalizar) conserva su medición si es válida y respeta el tope de
    la petición validada, aunque el transporte modifique su copia.
    Cualquier otro fallo queda incierto. El mensaje del transporte se descarta.
    """
    envio = deepcopy(peticion)
    limite = monotonic() + plazo
    caja = {}
    hecho = threading.Event()
    cancelado = threading.Event()

    def enviar():
        try:
            # Las marcas pueden cambiar mientras se inicia el hilo.
            if not mismo_vinculo(vinculo, _vinculo_ficticio(transporte)):
                caja["bloqueado"] = True
                return
            if cancelado.is_set() or monotonic() >= limite:
                return
            # Aislar modelo, texto y contadores antes de señalar el fin.
            if issubclass(type(transporte), TransportePrivado):
                caja["valor"] = _enviar_privado(transporte, peticion, limite)
            else:
                caja["valor"] = _enviar_una_vez(transporte, envio, peticion)
        except FalloEnvio as exc:
            # La salida de completar ya pertenece a esta solicitud. Si un
            # transporte la propaga después, no acredita otra reserva.
            if type(exc) is SalidaInvalida:
                exc._medida_original = None
            caja["fallo"] = exc.with_traceback(None)
        except BaseException:
            # Una cancelación dentro del hilo tampoco debe imprimir el
            # mensaje privado del transporte mediante threading.excepthook.
            caja["fallo"] = ResultadoIncierto("Fallo del transporte")
        finally:
            caja["fin"] = monotonic()
            hecho.set()

    try:
        _lanzar(enviar)
        terminado = _esperar(hecho, max(0, limite - monotonic()))
    except Exception:
        cancelado.set()
        raise ResultadoIncierto("Fallo al iniciar o esperar el envío") from None
    # Solo cuenta un fin registrado antes del límite por el propio hilo.
    if terminado is not True or not hecho.is_set() or caja.get("fin", limite) >= limite:
        cancelado.set()
        raise ResultadoIncierto("Plazo vencido")
    if "bloqueado" in caja:
        _bloquear_transporte()
    if "fallo" in caja:
        raise caja["fallo"]
    if "valor" not in caja:
        raise ResultadoIncierto("Fallo del transporte")
    return caja["valor"]


def validar_uso(value, *, contenido=None):
    """Copiar los tres contadores si son compatibles con la salida recibida.

    Sin salida se puede medir un truncamiento o un rechazo. Con cero
    tokens solo se admite ausencia de contenido o texto en blanco. Un
    objeto, incluso mal formado, tampoco acredita una salida vacía.
    """
    if type(value) is not dict:
        return None
    medida = value.copy()
    if (not campos_exactos(medida, CAMPOS_USO)
            or any(type(n) is not int or not 0 <= n < _ENTERO_MAX for n in medida.values())):
        return None
    if (medida["output_tokens"] == 0 and contenido is not None
            and (type(contenido) is not str or contenido.strip())):
        return None
    return medida


def _constante(_):
    raise ValueError("Constante no admitida")


def _objeto_json(content):
    try:
        data = json.loads(content, object_pairs_hook=sin_duplicados, parse_constant=_constante)
        if type(data) is not dict:
            return False
        # También detectar exponentes desbordados y sustitutos Unicode
        # aislados escritos como escapes, incluso en claves anidadas.
        json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, RecursionError):
        return False
    return True


def validar_resultado(valor, peticion):
    """Validar el resultado normalizado frente a la petición ya validada."""
    if type(valor) is not dict:
        raise ResultadoNoValido("Resultado no normalizado")
    valor = valor.copy()
    if not campos_exactos(valor, _RESULTADO):
        raise ResultadoNoValido("Resultado no normalizado")
    if type(valor["model"]) is not str or valor["model"] != peticion["model"]:
        raise ResultadoNoValido("Modelo ajeno")
    content = valor["content"]
    usage = validar_uso(valor["usage"], contenido=content)
    if usage is None or usage["output_tokens"] > peticion["max_tokens"]:
        raise ResultadoNoValido("Medición ambigua")
    if not _texto(content):
        raise _rechazo_medido(peticion, content, 'texto_invalido', "Contenido no válido", usage)
    if usage["output_tokens"] == peticion["max_tokens"]:
        raise _rechazo_medido(peticion, content, 'truncada', "Posible truncamiento al alcanzar el límite de salida", usage)
    if not _objeto_json(content):
        raise _rechazo_medido(peticion, content, 'json_invalido', "Contenido no es un objeto JSON completo", usage)
    return dict(model=valor["model"], content=content, usage=usage)


def completar(peticion, *, transporte, plazo=PLAZO_SEGUNDOS):
    """Un único envío con plazo, sin herramientas, redirecciones ni reintento."""
    datos = validar_peticion(peticion)
    if not callable(transporte):
        raise ValueError("Transporte no válido")
    vinculo = _vinculo_ficticio(transporte)
    if vinculo is None:
        _bloquear_transporte()
    return _invocar(transporte, datos, _plazo(plazo), vinculo)


def estado_produccion():
    """Disponibilidad del transporte real, sin conectar ni enviar contexto."""
    if solo_ficticios():
        return dict(ready=False, reason="Modo solo ficticios")
    if requisitos_pendientes():
        return dict(ready=False, reason="Faltan requisitos del transporte real")
    # Sin requisitos pendientes seguiría faltando el canal del ejecutor.
    return dict(ready=False, reason="Transporte real no disponible en esta copia")


def transporte_produccion(peticion=None):
    """Bloqueado: el transporte real solo existirá en el ejecutor privado."""
    _bloquear_transporte()


transporte_produccion.ficticio = False
transporte_produccion.produccion = True
