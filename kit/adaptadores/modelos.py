"""Adaptador de ensayo O07 del ejecutor local de La Horda.

El anfitrión enlaza claim a una sesión autenticada de reclamar_intento.
Debe devolver el intento persistido al ganar el turno y None al repetirlo.
Cada muestra de ensayo, incluso un texto inválido, necesita su propio
run_id y reservation_id. Cambiar la salida preparada en el doble no
concede otro intento.
La autoridad sobre la reserva, el depósito, el acuse y la conciliación sigue
en el anfitrión. El adaptador no abre conexiones ni importa el perfil.

La ficha local y sus operaciones deben estar libres de marcas de producción
ambiguas. Los dobles que crean atributos al consultarlos deben declarar
``produccion=False`` antes de construir el adaptador para poder enviar.
Sin esa declaración se conserva la reclamación del piloto, pero el adaptador
nunca envía ni consulta: la reserva queda retenida y la medición pendiente.
"""

from copy import deepcopy
from hashlib import sha256
from inspect import getattr_static
import json
from threading import Lock

from kit.adaptadores.nan_fundadores import (
    CAMPOS_USO, campos_exactos, coincide_correlacion, consulta_reutiliza_envio, destinos_efectivos,
    doble_sin_marca, marca_de_ensayo, mismo_vinculo, operacion_de_ficha, validar_uso,
    vinculo_de_ensayo,
)

ADAPTER_VERSION = "1"
_SCOPE = ("project_id", "event_id", "target_version", "task_id", "task_version", "execution_id")
_LIMITS = ("estimated_minutes", "estimated_tokens", "margin")
_OUTPUT_FORMAT = {"contract": "O07 round_proposal", "schema_version": 2}
_METADATOS_SALIDA = CAMPOS_USO | {
    "total_tokens", "usage_details", "finish_reason", "truncated", "tool_calls", "redirect",
}


def _text(value):
    return type(value) is str and bool(value.strip()) and "\0" not in value


def provider_input(brief):
    """Proyectar solo la pregunta, sus objetivos, criterios y contexto permitido."""
    if (type(brief) is not dict or brief.get("status") != "open"
            or brief.get("already_submitted") is not False or brief.get("receipt_recovery") is not None
            or type(brief.get("next_action")) is not dict
            or brief["next_action"].get("code") != "redactar_propuesta"):
        raise ValueError("El encargo no admite redactar una propuesta")
    objective, context = brief.get("objective"), brief.get("allowed_context")
    if type(objective) is not dict or type(context) is not dict or not _text(brief.get("criteria")):
        raise ValueError("Encargo incompleto")
    if context.get("role") != "round_proposal" or context.get("sources") != "solo_encargo":
        raise ValueError("Alcance de datos no admitido")
    specific = objective.get("specific")
    if type(specific) is not list or not all(_text(item) for item in specific):
        raise ValueError("Objetivos específicos no válidos")
    if (not all(_text(objective.get(k)) for k in ("question_id", "question", "general"))
            or not all(_text(context.get(k)) for k in ("task_id", "task_version", "target_version"))
            or type(context.get("background")) is not str):
        raise ValueError("Encargo incompleto")
    return dict(
        objective=dict(question_id=objective["question_id"], question=objective["question"],
                       general=objective["general"], specific=specific.copy()),
        criteria=brief["criteria"],
        context=dict(task_id=context["task_id"], task_version=context["task_version"],
                     target_version=context["target_version"], role="round_proposal",
                     background=context["background"]),
    )


def _valid_origin(permission):
    """Exigir la procedencia completa. El anfitrión contrasta el permiso persistido."""
    origin = permission.get("origin")
    if type(origin) is not dict or type(origin.get("depth")) is not int:
        return False
    if origin.get("kind") == "administrator":
        return origin == {"kind": "administrator", "depth": 0} and permission.get("question_id") == "P1"
    return (origin.get("kind") == "division" and origin["depth"] > 0
            and permission.get("question_id") != "P1"
            and type(origin.get("sequence")) is int and origin["sequence"] > 0
            and _text(origin.get("parent_event_id")) and origin["parent_event_id"] != permission.get("event_id")
            and _text(origin.get("execution_id")) and origin["execution_id"] != permission.get("execution_id"))


def _scope(brief, data, permission):
    """Contrastar el estado de ejecución local antes de consumir el turno."""
    if (type(permission) is not dict or permission.get("status") != "open"
            or permission.get("inference_authorized") is not False
            or not _valid_origin(permission)
            or not all(_text(permission.get(k)) for k in _SCOPE)):
        raise PermissionError("Falta el inicio explícito de ensayo de la versión")
    limits = permission.get("limits")
    budget = brief["allowed_context"].get("budget")
    if (type(limits) is not dict or type(budget) is not dict or budget != limits
            or any(type(d.get(k)) is not int or d[k] <= 0 for d in (limits, budget)
                   for k in _LIMITS)
            or any(permission[k] != brief.get(k) for k in ("project_id", "event_id"))
            or permission.get("question_id") != data["objective"]["question_id"]
            or any(permission[k] != data["context"][k] for k in ("target_version", "task_id", "task_version"))):
        raise PermissionError("El encargo no corresponde al permiso y a sus límites")
    return {key: permission[key] for key in _SCOPE}


def _input_digest(data):
    """Distinguir encargos sin retener el texto privado tras el envío."""
    encoded = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    try:
        return sha256(encoded.encode("utf-8")).digest()
    except UnicodeEncodeError:
        raise ValueError("Texto del encargo no válido") from None


def _matches_echo(reply, digest):
    """Si el doble devuelve el encargo, debe ser el del intento medido."""
    if "output_format" in reply:
        fmt = reply["output_format"]
        if (not campos_exactos(fmt, _OUTPUT_FORMAT)
                or any(type(fmt[k]) is not type(v) or fmt[k] != v
                       for k, v in _OUTPUT_FORMAT.items())):
            return False
    if "input" not in reply:
        return True
    data = reply["input"]
    # La proyección del piloto solo contiene texto, dos objetos y la
    # lista de objetivos. JSON por sí solo convertiría tuplas en listas.
    if not campos_exactos(data, {"objective", "criteria", "context"}):
        return False
    objective, context = data["objective"], data["context"]
    if (type(data["criteria"]) is not str
            or not campos_exactos(objective, {"question_id", "question", "general", "specific"})
            or not campos_exactos(context, {"task_id", "task_version", "target_version",
                                            "role", "background"})
            or type(objective["specific"]) is not list
            or any(type(v) is not str for v in objective["specific"])
            or any(type(v) is not str for k, v in objective.items() if k != "specific")
            or any(type(v) is not str for v in context.values())):
        return False
    try:
        return _input_digest(data) == digest
    except ValueError:
        return False


def _local_profile(provider):
    # Conservar la marca del piloto y rechazar una declaración contradictoria
    # de producción antes de reclamar, enviar o recuperar un intento.
    # Un error al leer cualquier marca equivale a un origen no admitido.
    try:
        mark = marca_de_ensayo(provider)
        if mark is not None and getattr(provider, "local_only", None) is True:
            source = getattr(provider, "provider", None), getattr(provider, "model", None)
            if all(map(_text, source)):
                # Si complete es una función independiente, su vínculo no
                # incluye al proveedor. Conservar también la marca de la ficha.
                return source, mark
    except Exception:
        return None
    return None


def _attempt_field(attempt, name, default):
    """Compatibilidad con intentos del piloto que omiten campos posteriores."""
    missing = object()
    try:
        if getattr_static(attempt, name, missing) is missing:
            return getattr(attempt, name, default)
        # Un descriptor declarado que falla con AttributeError no debe
        # heredar el valor por defecto ni el de un __getattr__ genérico.
        return type(attempt).__getattribute__(attempt, name)
    except Exception:
        raise PermissionError("No se pudo verificar el intento reservado") from None


class ModelAdapter:
    """Un doble local y una operación de reclamación ligados a la sesión."""

    def __init__(self, provider, claim, *, agent_id):
        self._profile = _local_profile(provider)
        if not _text(agent_id) or not callable(claim) or self._profile is None:
            raise ValueError("Falta el doble local, la identidad o el acceso al intento")
        self.provider = self._original = provider
        self._complete_targets = ()
        _, self._complete_binding = self._local_operation("complete")
        # Un sustituto automático sin marca puede reclamar como en el piloto.
        # Este adaptador no enviará nunca con él, aunque la marca se aclare.
        self._unmarked = None
        if self._complete_binding is None:
            if self._same_provider():
                self._unmarked = doble_sin_marca(provider, "complete")
            if self._unmarked is None:
                raise ValueError("Operación complete no válida para el ensayo")
        # Fijar los destinos ahora. Modificar después una fachada no debe
        # ocultar que retrieve repetiría la operación de envío.
        if self._complete_binding is not None:
            self._complete_targets = destinos_efectivos(self._complete_binding)
        self.claim, self.agent_id = claim, agent_id
        # Llamadas ya emitidas cuyo resultado sigue incierto, por (proyecto, solicitud).
        # Solo admiten consulta. Reclamar otra solicitud nunca borra una anterior.
        self._pendientes = {}
        # Una consulta que solo cierre la medición no libera la solicitud.
        # El anfitrión sigue siendo la autoridad duradera entre sesiones.
        self._en_curso = set()
        self._reclamadas = set()
        # Índices por turno y reserva, independientes del identificador
        # de solicitud. None retiene el intento incluso durante el envío.
        # Al terminar conservamos el alcance y la atribución de ambos
        # identificadores. Solo el rechazo del último intento de cada
        # solicitud es consultable, sin el texto de la propuesta.
        self._intentos = {}
        self._rechazos = {}
        self._consultando = set()
        self._estado = Lock()

    @property
    def source(self):
        """Par público del piloto (proveedor, modelo), sin marcas internas."""
        return self._profile[0]

    def _same_provider(self):
        return (_local_profile(self._original) == self._profile
                and self.provider is self._original)

    def _local_operation(self, name, *, targets=None):
        """Validar la ficha original antes y después de obtener la operación."""
        if not self._same_provider():
            return None, None
        try:
            if targets is None:
                targets = self._complete_targets
            operation, binding = operacion_de_ficha(self._original, name, destinos_envio=targets)
            if binding is not None and self._same_provider():
                return operation, binding
        except Exception:
            return None, None
        return None, None

    @property
    def pending(self):
        """Copia de la última consulta pendiente registrada, o None."""
        with self._estado:
            entry = next(reversed(self._pendientes.values()), None)
            if entry is None:
                return None
            return deepcopy({k: entry[k] for k in ("correlation", "scope", "result")})

    def propose(self, brief, *, permission, request_id):
        """Devolver None si la solicitud está bloqueada o el anfitrión la deniega.

        La respuesta directa con medición y propuesta identificadas termina
        la llamada de ensayo, incluso si O07 rechaza el contenido. Al recuperar
        una respuesta incierta se exige además una propuesta válida.
        Una reclamación idéntica devuelve el rechazo medido del último
        intento o None si se completó o ya hubo otro intento. Otro envío
        exige un turno y una reserva nuevos.
        Si faltó la propuesta o hubo incertidumbre, el bloqueo se conserva.
        """
        data = provider_input(brief)
        scope = _scope(brief, data, permission)
        digest = (_input_digest(data), tuple(permission["limits"][k] for k in _LIMITS))
        binding = None
        if self._unmarked is None:
            _, binding = self._local_operation("complete")
            if binding is None:
                raise PermissionError("Ha cambiado el proveedor de ensayo o el modelo")
        if not _text(request_id) or len(request_id) > 128:
            raise ValueError("Solicitud no válida")
        key = (scope["project_id"], request_id)
        with self._estado:
            if key in self._en_curso or key in self._reclamadas:
                return None
            self._en_curso.add(key)
        try:
            return self._propose_once(key, data, scope, digest, binding)
        finally:
            with self._estado:
                self._en_curso.remove(key)

    def _propose_once(self, key, data, scope, digest, binding):
        """Reclamar y enviar sin mantener el cerrojo durante llamadas externas."""
        project_id, request_id = key
        # La reclamación consume el intento. Deben seguir vigentes la
        # operación y las marcas que se comprobaron al crear el adaptador.
        if self._unmarked is None:
            unchanged = mismo_vinculo(self._complete_binding, binding)
        else:
            unchanged = (self._same_provider()
                         and doble_sin_marca(self._original, "complete") is self._unmarked)
        if not unchanged:
            raise PermissionError("Ha cambiado la operación de ensayo o su marca")
        attempt = self.claim(project_id, request_id=request_id)
        if attempt is None:
            return None
        # El anfitrión del piloto ya devuelve None al repetir. Si además
        # informa del resultado de la reclamación durable, prevalece esa
        # decisión incluso en un adaptador nuevo sin historial en memoria.
        granted = _attempt_field(attempt, "claimed", True)
        if type(granted) is not bool:
            raise ValueError("Indicador de reclamación no válido")
        if not granted:
            return None
        # El piloto entrega un objeto. Usar los mismos valores al validar,
        # retener el intento y atribuir la respuesta, aunque sean propiedades.
        run_id = getattr(attempt, "run_id", None)
        reservation_id = getattr(attempt, "reservation_id", None)
        sequence = getattr(attempt, "permission_sequence", None)
        expected = dict(scope, state="enviando", holder_id=self.agent_id, request_id=request_id)
        claimed = {k: getattr(attempt, k, None) for k in expected}
        if (not coincide_correlacion(claimed, expected) or not _text(reservation_id)
                or not _text(run_id) or type(sequence) is not int or sequence < 1):
            raise PermissionError("El intento no pertenece al titular o a esta ejecución")
        # En el piloto la ficha puede ser la única fuente del modelo.
        # Si la reserva también lo identifica, exigir concordancia antes
        # de enviar o devolver la medición de un rechazo anterior.
        model = _attempt_field(attempt, "model", self.source[1])
        if type(model) is not str or model != self.source[1]:
            raise PermissionError("El modelo no corresponde al intento reservado")
        # La secuencia del permiso identifica la llamada. Solo O07 emite la del acuse.
        correlation = dict(request_id=request_id, run_id=run_id,
                           permission_sequence=sequence, model=self.source[1])
        result = dict(state="uncertain", response=None, reservation_id=reservation_id,
                      attribution=dict(correlation, provider=self.source[0], agent_id=self.agent_id,
                                       adapter_version=ADAPTER_VERSION),
                      accounting=dict(measured=None, pending=True, measured_origin=None))
        run = (project_id, "run", run_id)
        reservation = (project_id, "reservation", reservation_id)
        with self._estado:
            # Otra solicitud puede entrar mientras complete sigue en curso.
            # Comprobar y ocupar ambos identificadores en la misma sección.
            if run in self._intentos or reservation in self._intentos:
                previous = self._intentos.get(run)
                if previous is None or previous is not self._intentos.get(reservation):
                    raise PermissionError("El turno o la reserva ya están retenidos")
                old_scope, attribution, old_digest = previous
                if (old_scope != scope or attribution != result["attribution"]
                        or old_digest != digest):
                    raise PermissionError("El turno o la reserva ya pertenecen a otro intento")
                rejection = self._rechazos.get(key)
                if rejection is None or rejection["reservation_id"] != reservation_id:
                    return None  # Completado o anterior al último intento.
            else:
                rejection = None
                self._rechazos.pop(key, None)
                self._intentos[run] = self._intentos[reservation] = None
            # Una colisión no debe bloquear una futura reclamación válida.
            # Retener la solicitud solo tras comprobar ambos identificadores
            # y antes de volver a consultar la ficha, por si perdió el permiso.
            self._reclamadas.add(key)
        if self._unmarked is not None:
            return result  # Sin marca verificable no hay envío ni consulta.
        # Otra ficha con el mismo modelo y la misma operación tampoco puede
        # sustituir el permiso local de la que inició la reclamación.
        complete, current = self._local_operation("complete")
        if not mismo_vinculo(binding, current):
            return result
        if rejection is not None:
            with self._estado:
                self._reclamadas.discard(key)
            return deepcopy(rejection)
        # La consulta solo se habilita una vez terminada la llamada con resultado incierto.
        pending = dict(correlation=correlation, scope=scope, result=deepcopy(result), digest=digest)
        # La proyección de entrada ya es una copia privada. Mantener aparte
        # la correlación reclamada para contrastarla al regresar del doble.
        request = dict(correlation, input=data, output_format=_OUTPUT_FORMAT.copy())
        try:
            reply = complete(request)
        except Exception:
            final, received_proposal = result, False
        else:
            final, received_proposal = self._interpret(reply, pending, request)
        with self._estado:
            if final["state"] == "uncertain":
                self._pendientes[key] = pending
            elif received_proposal:
                if final["state"] == "invalid_output":
                    self._rechazos[key] = deepcopy(final)
                self._consumir(key, pending)
        return final

    def _consumir(self, key, pending):
        """Con el cerrojo tomado, cerrar el intento sin reutilizar turno ni reserva."""
        run = (key[0], "run", pending["correlation"]["run_id"])
        reservation = (key[0], "reservation", pending["result"]["reservation_id"])
        self._intentos[run] = self._intentos[reservation] = (
            pending["scope"], pending["result"]["attribution"].copy(), pending["digest"])
        # El anfitrión puede reconocer la repetición o conceder un intento nuevo.
        self._reclamadas.discard(key)

    def recover(self, request_id=None, *, project_id=None):
        """Consultar por identificador la respuesta de una llamada incierta.

        Usa ``provider.retrieve(correlación)`` si el doble la ofrece. Nunca
        invoca ``complete`` ni reclama otro turno. Devuelve None mientras el
        resultado siga incierto y consume solo ese intento al obtener una
        medición. Sin identificador, exige que haya una única pendiente.
        """
        if not self._same_provider():
            return None
        with self._estado:
            matches = [key for key in self._pendientes
                       if (request_id is None or key[1] == request_id)
                       and (project_id is None or key[0] == project_id)]
            if not matches:
                return None
            if len(matches) > 1:
                raise ValueError("Hay varias consultas pendientes: indica el proyecto y la solicitud")
            key = matches[0]
            if key in self._consultando:
                return None
            pending = self._pendientes[key]
            self._consultando.add(key)

        # Mantener visible el intento sin bloquear otras consultas durante retrieve.
        result = None
        try:
            result = self._retrieve(pending)
            return result
        finally:
            with self._estado:
                self._consultando.remove(key)
                if result is not None and self._pendientes.get(key) is pending:
                    if result["state"] == "completed":
                        self._consumir(key, pending)
                    del self._pendientes[key]

    def _retrieve(self, pending):
        try:
            # Si la ficha cambió tras el corte, tampoco se puede consultar
            # por la nueva vía de envío. Una consulta independiente sigue
            # pudiendo recuperar la medición del intento original.
            _, current = self._local_operation("complete")
            if current is None:
                return None
            targets = self._complete_targets
            if not mismo_vinculo(self._complete_binding, current):
                targets += destinos_efectivos(current)
            retrieve, binding = self._local_operation("retrieve", targets=targets)
            if retrieve is None or consulta_reutiliza_envio(binding, targets):
                return None
            # Leer retrieve puede sustituir complete. Al comprobarlo de
            # nuevo, su descriptor también podría alterar el parcial que
            # vamos a invocar. Conservar la operación concreta de consulta.
            query = vinculo_de_ensayo(retrieve)
            _, confirmed = self._local_operation("complete", targets=targets)
            if (not mismo_vinculo(current, confirmed)
                    or not mismo_vinculo(query, vinculo_de_ensayo(retrieve))):
                return None
            query_data = pending["correlation"].copy()
            reply = retrieve(query_data)
        except Exception:
            return None
        if reply is None:
            return None
        # Conciliar una medición por sí sola no habilita otro intento.
        result, _ = self._interpret(reply, pending, query_data, query=True)
        return None if result["state"] == "uncertain" else result

    def _interpret(self, reply, pending, sent, *, query=False):
        """Devolver el resultado y si se recibió una propuesta medible para O07."""
        correlation, scope = pending["correlation"], pending["scope"]
        result = deepcopy(pending["result"])
        # Volver a contrastar la instancia al regresar, incluso si la respuesta
        # omite el proveedor como hacen los dobles anteriores.
        if not self._same_provider() or type(reply) is not dict:
            return result, False
        reply = reply.copy()
        # El doble puede devolver un eco intacto tras modificar su copia.
        # La consulta solo lleva la correlación. El envío además debe
        # conservar el encargo y la versión O07 que cubre la reserva.
        fields = correlation.keys() if query else correlation.keys() | {"input", "output_format"}
        if (not campos_exactos(sent, fields)
                or not coincide_correlacion(sent, correlation)
                or not _matches_echo(sent, pending["digest"][0])
                or not coincide_correlacion(reply, correlation)):
            return result, False
        # El piloto no envía la reserva ni el alcance al doble. Si este
        # devuelve identificadores, nunca aceptar los de otro intento,
        # tampoco al recuperar la medición de una llamada incierta.
        expected = dict(scope, reservation_id=result["reservation_id"],
                        provider=self.source[0], agent_id=result["attribution"]["agent_id"],
                        adapter_version=ADAPTER_VERSION)
        # Los dobles del piloto pueden devolver el eco de la petición.
        # Ningún otro campo puede aportar una segunda medición, cambiar
        # el estado de terminación ni pedir una operación adicional.
        allowed = correlation.keys() | expected.keys() | {"input", "output_format", "usage", "output"}
        if not reply.keys() <= allowed or not _matches_echo(reply, pending["digest"][0]):
            return result, False
        if any(k in reply and (type(reply[k]) is not str or reply[k] != v)
               for k, v in expected.items()):
            return result, False
        output = reply.get("output")
        wrapped = campos_exactos(output, {"proposal"})
        # Un error de forma O07 puede seguir siendo medible. En cambio,
        # una segunda atribución o medición en el sobre introduce dudas
        # sobre el intento, incluso si el nivel superior parece correcto.
        # El contenido de proposal se reserva al validador O07.
        if not wrapped and issubclass(type(output), dict):
            if type(output) is not dict:
                return result, False
            # Una subclase de str no valida el sobre, pero tampoco puede
            # ocultar contadores o identificadores al redefinir __str__.
            reservados = allowed | _METADATOS_SALIDA
            if any(not issubclass(type(k), str) or str.__str__(k) in reservados for k in output):
                return result, False
        candidate = output["proposal"] if wrapped else None
        # Un sobre mal formado puede contener datos aunque no se pueda
        # extraer una propuesta. Tampoco acredita una salida de cero tokens.
        usage = validar_uso(reply.get("usage"), contenido=candidate if wrapped else output)
        if usage is None:
            return result, False
        result.update(state="invalid_output", accounting=dict(measured=usage, pending=False,
                                                              measured_origin="provider"))
        if type(candidate) is not dict:
            # El texto explícito no cumple O07, pero sí identifica una
            # propuesta recibida. Registrar su rechazo medido impide repetir
            # el envío con el mismo turno o reserva. Sin texto sigue bloqueada.
            return result, _text(candidate)
        # Solo los objetos pueden satisfacer el contrato O07.
        from kit.nucleo.propuestas import validate_proposal

        # Los índices apuntan al original. P1 puede no traer objetivos previos.
        try:
            proposal = validate_proposal(candidate)
        except ValueError:
            return result, True
        response = dict(scope, request_id=correlation["request_id"], reservation_id=result["reservation_id"],
                        run_id=correlation["run_id"], proposal=proposal)
        return dict(result, state="completed", response=response), True
