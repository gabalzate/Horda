"""J07 · Ejecutor local de La Horda (T019 T020 T023 T029).

El ejecutor es local y está separado de la web y de la cola:

* El perfil local (clave Ed25519 de ``kit.nucleo.identidad``) se vincula al
  titular que la web verificó. La web firma una constancia sobre el titular,
  la huella del agente y un reto de un solo uso; el ejecutor la comprueba
  con la clave pública de confianza del anfitrión local.
* Al reconectar se exige la misma huella y el mismo titular. Nunca se crea
  otra clave para un perfil ya vinculado ni se adopta otro titular.
* Reconectar sustituye la conexión previa del ejecutor. Solo una consulta
  explícita con la nueva sesión autorizada permite recuperar la bandeja.
* La ficha pública contiene solo ``agent_id``, ``capacity``, ``model`` y
  ``last_seen``. La clave privada y el vínculo permanecen en el equipo.
* Las operaciones firmadas conservan ``project_id``, ``event_id``,
  ``target_version``, ``task_id`` y ``task_version``, y exigen un permiso
  expreso por proyecto y versión. ``planning.enable`` (incluso manual) no lo
  concede.
* Tras un corte, el anfitrión conserva el último contacto y los intentos.
  Consultar la situación privada no renueva el vínculo ni libera reservas.
"""

from contextlib import contextmanager, ExitStack
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import re
import secrets
import stat
from threading import Lock

from kit import cliente
from kit.nucleo import contadores, identidad, instalar
from kit.nucleo.json_estricto import sin_duplicados

CAMPOS = ("project_id", "event_id", "target_version", "task_id", "task_version")
PUBLICOS = cliente.RUNNER_FIELDS
PLAZO = cliente.MAX_SILENCE

_VINCULO = "vinculo.json"
_MAXIMO = 4096
_HUELLA = re.compile(r"[0-9a-f]{64}")
_TITULAR = re.compile(r"[a-z0-9][a-z0-9._-]{2,63}")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_UID = re.compile(r"[0-9a-f]{32}")


def _ahora():
    return datetime.now(UTC).isoformat(timespec="seconds")


def _canonico(data):
    return json.dumps(data, allow_nan=False, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def prueba_payload(agent_id: str, nonce: str) -> bytes:
    """Lo que firma el agente para demostrar a la web que posee la clave."""
    return _canonico(["La Horda/F07A/prueba/1", agent_id, nonce])


def constancia_payload(holder_id: str, agent_id: str, nonce: str) -> bytes:
    """Lo que firma la web tras verificar al titular y la prueba del agente."""
    return _canonico(["La Horda/F07A/vinculo/1", holder_id, agent_id, nonce])


def _titular(value):
    if not isinstance(value, str) or not _TITULAR.fullmatch(value):
        raise ValueError("Titular no válido")
    return value


def _valor(name, value):
    if name.endswith("_version"):
        if isinstance(value, bool) or not (
                (isinstance(value, int) and value >= 0)
                or (isinstance(value, str) and _ID.fullmatch(value))):
            raise ValueError(f"{name} no válido")
    elif not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError(f"{name} no válido")
    return value


def _campos(source):
    if not isinstance(source, dict):
        raise ValueError("Se requiere un objeto")
    missing = [name for name in CAMPOS if name not in source]
    if missing:
        raise ValueError("Faltan campos: " + ", ".join(missing))
    return {name: _valor(name, source[name]) for name in CAMPOS}


def _proc(fd):
    return f"/proc/self/fd/{fd}"


@contextmanager
def _carpeta(directory):
    """Abre el directorio de identidad sin seguir enlaces y con modo 0700."""
    with ExitStack() as stack:
        def opened(name, parent=None):
            fd = os.open(name, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            stack.callback(os.close, fd)
            return fd

        path = Path(directory)
        if ".." in path.parts or not path.name:
            raise RuntimeError("Directorio de identidad no válido")
        folder = opened(path.anchor or ".")
        for part in path.parts[int(path.is_absolute()):]:
            folder = opened(part, folder)
        info = os.fstat(folder)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise RuntimeError("Se requiere un directorio propio de modo 0700")
        yield folder


def _leer(folder):
    try:
        fd = os.open(_VINCULO, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    except FileNotFoundError:
        return None
    except OSError:
        raise PermissionError("Vínculo local no válido") from None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
            raise PermissionError("Vínculo local no válido")
        raw = stream.read(_MAXIMO + 1)
    try:
        if len(raw) > _MAXIMO:
            raise ValueError
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=sin_duplicados)
        if (not isinstance(data, dict) or set(data) != {"version", "agent_id", "holder_id", "issuer"}
                or type(data["version"]) is not int or data["version"] != 1 or not isinstance(data["agent_id"], str)
                or not _HUELLA.fullmatch(data["agent_id"])
                or not isinstance(data["issuer"], str) or not _HUELLA.fullmatch(data["issuer"])):
            raise ValueError
        _titular(data["holder_id"])
    except (ValueError, UnicodeDecodeError):
        raise ValueError("Vínculo local no válido") from None
    return data


def _guardar(folder, data):
    """Publica el vínculo completo o conserva el que otro proceso guardó antes."""
    raw = _canonico(data)
    fd = os.open(".", os.O_TMPFILE | os.O_RDWR, 0o600, dir_fd=folder)
    try:
        os.fchmod(fd, 0o600)
        view = memoryview(raw)
        while view:
            view = view[os.write(fd, view):]
        os.fsync(fd)
        try:
            os.link(_proc(fd), _VINCULO, dst_dir_fd=folder, follow_symlinks=True)
        except FileExistsError:
            return
        os.fsync(folder)
    finally:
        os.close(fd)


ESPERAR, AVISAR, MANUAL = "esperar", "avisar", "recuperacion_manual"
_ESTADOS = ("reservado", "enviando", "uncertain", "completed", "invalid_output",
            "acuse_pendiente", "conciliado")


def _intento(record):
    if (type(record) is not dict or record.keys() != {"request_id", "run_id", "reservation_id", "state"}
            or record["state"] not in _ESTADOS):
        raise ValueError("Intento no válido")
    rid = record["request_id"]
    # O07 admite texto, incluidos espacios y tildes, como identificador de solicitud.
    if type(rid) is not str or not rid.strip() or len(rid) > 128 or "\0" in rid:
        raise ValueError("Solicitud no válida")
    contadores.execution_id(record["run_id"])
    _valor("reservation_id", record["reservation_id"])
    return record.copy()


def intento_guardado(attempt, *, agent_id):
    """Proyectar un intento ya acreditado por el anfitrión, sin el original ni el acuse."""
    if attempt.holder_id != agent_id:
        raise PermissionError("El intento no pertenece al perfil")
    state = attempt.state
    if state not in ("reservado", "enviando", "incierto", "completado"):
        raise ValueError("Estado de intento no válido")
    if attempt.reconciled_at is not None:
        usage = attempt.usage
        if (state == "reservado" or type(usage) is not dict or usage.get("state") != "measured"
                or usage.get("source") != "adapter"
                or any(type(usage.get(k)) is not int or usage[k] < 0
                       for k in ("input_tokens", "cache_tokens", "output_tokens"))):
            raise ValueError("Conciliación sin medición")
        state = "conciliado"
    elif state == "completado":
        state = "acuse_pendiente"
    elif state == "incierto":
        state = "uncertain"
    return _intento(dict(request_id=attempt.request_id, run_id=attempt.run_id,
                         reservation_id=attempt.reservation_id, state=state))


def _registros(intentos):
    records = {}
    for item in intentos:
        record = _intento(item)
        if records.setdefault(record["request_id"], record) != record:
            raise ValueError("Estados o reservas contradictorios para la misma solicitud")
    return records


def situacion(last_seen, now, *, plazo=PLAZO, intentos=(), en_curso=None, conectado=True):
    """Lectura privada del último contacto y los intentos de un perfil del anfitrión.

    Al reiniciar, usar el contacto guardado antes de renovar la conexión.
    Un aviso de acuse permite consultar la solicitud original, nunca repetirla.
    """
    if type(plazo) is not timedelta or plazo <= timedelta(0) or type(conectado) is not bool:
        raise ValueError("Contacto no válido")
    vigente = last_seen is not None and cliente.recent_contact(last_seen, now, plazo) and conectado
    notices, held = [], []
    if not vigente:
        reason = ("conexion_cerrada" if not conectado
                  else "sin_contacto" if last_seen is None else "contacto_perdido")
        notices.append(dict(code=AVISAR, reason=reason))
    records = _registros(intentos)
    for key in ("run_id", "reservation_id"):
        if len({r[key] for r in records.values()}) != len(records):
            raise ValueError("Turno o reserva asignado a más de una solicitud")
    for rid, record in sorted(records.items()):
        state = record.pop("state")
        if state == "conciliado":
            continue
        held.append(record["reservation_id"])
        if state == "enviando" and rid == en_curso:
            notices.append(dict(record, code=ESPERAR, reason="inferencia_en_curso"))
        elif state in ("enviando", "uncertain"):
            reason = "resultado_incierto" if state == "uncertain" else "resultado_desconocido"
            notices.append(dict(record, code=MANUAL, reason=reason, resubmit=False, measured=None))
        elif state == "acuse_pendiente":
            reason = "recuperar_acuse" if vigente else "acuse_tras_reconectar"
            notices.append(dict(record, code=ESPERAR, reason=reason, resubmit=False))
        elif state == "invalid_output":
            notices.append(dict(record, code=MANUAL, reason="conciliar_salida_invalida", resubmit=False))
        elif state == "reservado":
            notices.append(dict(record, code=ESPERAR, reason="turno_reservado"))
    return dict(last_seen=last_seen, contact="vigente" if vigente else "perdido",
                notices=notices, held=held)


def texto_situacion(view):
    """Explicar la lectura privada del kit sin exponer claves, rutas ni propuestas."""
    messages = {
        "conexion_cerrada": "Conexión cerrada. Vuelve a conectar el mismo perfil.",
        "sin_contacto": "Conecta el perfil para comprobar su disponibilidad.",
        "contacto_perdido": "Se perdió el contacto. Vuelve a conectar el mismo perfil.",
        "inferencia_en_curso": "Espera a que termine la llamada en curso.",
        "turno_reservado": "El anfitrión ya reservó el turno. Espera su confirmación.",
        "acuse_tras_reconectar": "Al reconectar, consulta el acuse con la misma solicitud. No reenvíes.",
        "recuperar_acuse": "Consulta el acuse con la misma solicitud. No reenvíes.",
        "conciliar_salida_invalida": "Revisa la salida inválida y concilia su medición sin repetir la llamada.",
    }
    lines = [f"Último contacto · {view['last_seen'] or 'Sin comprobar'}",
             f"Reservas pendientes de conciliación · {len(view['held'])}"]
    for notice in view["notices"]:
        prefix = ""
        if "request_id" in notice:
            prefix = f"Solicitud {json.dumps(notice['request_id'])} · "
        if notice["reason"] in ("resultado_desconocido", "resultado_incierto"):
            message = "Verifica el resultado manualmente. Conserva la reserva sin repetir la llamada. Uso desconocido."
        else:
            message = messages[notice["reason"]]
        lines.append(prefix + message)
    return "\n".join(lines)


def permiso_payload(agent_id, nonce, operacion, permiso):
    """Constancia local para una operación concreta de esta conexión, sin gasto."""
    return _canonico(["La Horda/F07A/inicio/1", agent_id, nonce, operacion, permiso])


class Ejecutor:
    """Usa la selección del kit instalado. No crea identidades por su cuenta."""

    @classmethod
    def abrir(cls, resources, manual_url, trust, root, profile=None, *, expected_agent_id, **options):
        local = instalar.open_profile(resources, manual_url, trust, root, profile,
                                      expected_agent_id=expected_agent_id)
        return cls(root, local, **options)

    def __init__(self, root, local, *, web_key, capacity, model, clock=_ahora, plazo=PLAZO):
        self._issuer = identidad.fingerprint(web_key)
        cliente.check_runner(capacity, model)
        if type(plazo) is not timedelta or plazo <= timedelta(0):
            raise ValueError("Plazo de contacto no válido")
        self._root, self._local, self._web = Path(root).absolute(), local, web_key
        self._capacity, self._model, self._clock = capacity, model, clock
        self._plazo = plazo
        self._conexion = None
        self._pending = None

    @contextmanager
    def _activo(self):
        with instalar.active_profile(self._root, self._local.agent_id), _carpeta(self._local.key) as folder:
            link = _leer(folder)
            if link and (link["agent_id"] != self._local.agent_id or link["issuer"] != self._issuer):
                raise PermissionError("El perfil pertenece a otra identidad o a otro anfitrión")
            yield folder, link

    def reto(self):
        self._pending = None
        with self._activo():
            agent = self._local.agent_id
            nonce = secrets.token_hex(16)
            proof = self._local.sign(prueba_payload(agent, nonce))
            self._pending = nonce
            return dict(agent_id=agent, public_key=self._local.public.decode("ascii"),
                        nonce=nonce, proof=proof.hex())

    def conectar(self, holder_id, constancia):
        nonce, self._pending = self._pending, None
        if nonce is None:
            raise PermissionError("No hay un reto pendiente")
        agent = self._local.agent_id
        payload = constancia_payload(_titular(holder_id), agent, nonce)
        if not identidad.verify(self._web, payload, constancia):
            raise PermissionError("Constancia del titular no verificada")
        expected = dict(version=1, agent_id=agent, holder_id=holder_id, issuer=self._issuer)
        with self._activo() as (folder, link):
            if link is None:
                _guardar(folder, expected)
                link = _leer(folder)
            if link != expected:
                raise PermissionError("El perfil local pertenece a otro titular")
            current = Conexion(self, nonce, expected)
            if self._conexion is not None:
                self._conexion.cerrar()
            self._conexion = current
            return current


class Conexion:
    """Sesión local con contacto acotado. Una lectura no renueva el plazo."""

    def __init__(self, runner, nonce, link):
        self._runner, self._nonce, self._link = runner, nonce, link
        self._llamada = Lock()
        self._reclamadas = set()
        self._intentos = {}
        self._pendientes = {}
        self._en_curso = None
        self._estado = Lock()
        self._last = runner._clock()
        cliente.contact_time(self._last)

    @property
    def agent_id(self):
        return self._runner._local.agent_id

    def cerrar(self):
        with self._estado:
            self._nonce = None
            self._pendientes.clear()

    def _contacto(self, *, now=None):
        if self._nonce is None or self._runner._conexion is not self:
            raise RuntimeError("Conexión cerrada")
        if now is None:
            now = self._runner._clock()
        if not cliente.recent_contact(self._last, now, self._runner._plazo):
            self.cerrar()
            raise ConnectionError("Se perdió el contacto. Vuelve a conectar el perfil")
        return now

    @contextmanager
    def _vigente(self):
        with ExitStack() as stack:
            try:
                if self._nonce is None:
                    raise RuntimeError("Conexión cerrada")
                _, link = stack.enter_context(self._runner._activo())
                if link != self._link:
                    raise PermissionError("Cambió el vínculo del titular")
                now = self._contacto()
            except (OSError, RuntimeError, ValueError):
                self.cerrar()
                raise
            yield now

    def _ficha(self):
        return cliente.runner_card(dict(agent_id=self.agent_id, capacity=self._runner._capacity,
                                        model=self._runner._model, last_seen=self._last))

    def ficha(self):
        with self._vigente():
            return self._ficha()

    def latido(self):
        with self._vigente() as now:
            self._last = now
            return self._ficha()

    def disponible(self):
        return bool(disponibles([self]))

    def situacion(self, intentos=()):
        """El anfitrión puede actualizar el estado, nunca sustituir el turno o la reserva."""
        records = _registros(intentos)
        with self._estado:
            for rid, local in self._intentos.items():
                saved = records.setdefault(rid, local)
                if any(saved[key] != local[key] for key in ("run_id", "reservation_id")):
                    raise ValueError("La solicitud no corresponde al turno y la reserva locales")
            active = self._en_curso
        return situacion(self._last, self._runner._clock(), plazo=self._runner._plazo,
                         intentos=records.values(), en_curso=active,
                         conectado=self._nonce is not None and self._runner._conexion is self)

    def recuperar(self, boxes, *, scope, session_id, authorized, dispatch, confirm, delivery_id=None):
        """Mantener el perfil durante O10 y el acuse. El permiso de consulta es independiente."""
        from kit.nucleo.envios import DeliveryScope, recover_outbox
        if type(scope) is not DeliveryScope or scope.agent_id != self.agent_id:
            raise PermissionError("La bandeja no pertenece al perfil conectado")

        def allowed(op):
            if op != "get_outcome" or authorized(op) is not True:
                return False
            self._contacto()
            return True

        with self._vigente():
            return recover_outbox(boxes, scope=scope, session_id=session_id, authorized=allowed,
                                  dispatch=dispatch, confirm=confirm, delivery_id=delivery_id)

    def proponer(self, provider, claim, brief, *, permission, request_id):
        """O07 de ensayo. El anfitrión persiste la reserva y reclama una sola vez.

        La memoria de esta sesión evita repetir solicitudes. Al reconectar
        prevalece la reclamación duradera del anfitrión ligado a la sesión.
        """
        from kit.adaptadores.modelos import ModelAdapter

        if type(request_id) is not str or not callable(claim):
            raise ValueError("Solicitud no válida")
        if not self._llamada.acquire(blocking=False):
            raise RuntimeError("La sesión ya tiene una llamada en curso")
        try:
            with self._vigente() as now:
                if request_id in self._reclamadas:
                    return None
                claimed = {}

                def reclamar(project_id, *, request_id):
                    attempt = claim(project_id, request_id=request_id)
                    if attempt is not None:
                        self._reclamadas.add(request_id)
                        if attempt.holder_id != self.agent_id or attempt.request_id != request_id:
                            raise PermissionError("El intento no pertenece al perfil o la solicitud")
                        record = _intento(dict(request_id=request_id, run_id=attempt.run_id,
                                               reservation_id=attempt.reservation_id, state="enviando"))
                        # El anfitrión ya reservó, incluso si el contacto caducó mientras tanto.
                        with self._estado:
                            self._intentos[request_id] = record
                        # El plazo de recuperación cuenta desde la reclamación.
                        claimed["at"] = self._contacto()
                        with self._estado:
                            self._en_curso = request_id
                    return attempt

                adapter = ModelAdapter(provider, reclamar, agent_id=self.agent_id)
                if adapter.source[1] != self._runner._model:
                    raise PermissionError("El modelo no corresponde al perfil conectado")
                result = adapter.propose(brief, permission=permission, request_id=request_id)
                if result is not None:
                    with self._estado:
                        self._intentos[request_id] = dict(self._intentos[request_id], state=result["state"])
                        if self._nonce is not None and adapter.pending is not None:
                            self._pendientes[request_id] = (adapter, claimed["at"])
                self._last = now
                return result
        finally:
            with self._estado:
                self._en_curso = None
            self._llamada.release()

    def recuperar_incierta(self, request_id):
        """Recuperar por identificador la respuesta incierta de esta sesión, sin reenviar.

        Solo consulta la llamada ya emitida para el mismo turno y reserva. El
        plazo cuenta desde la reclamación y renovar el contacto no lo amplía.
        Una respuesta vencida antes o durante la consulta se descarta y la
        reserva queda retenida para la conciliación manual del anfitrión.
        Devuelve None si no hay nada recuperable o si se descartó.
        """
        if type(request_id) is not str:
            raise ValueError("Solicitud no válida")
        if not self._llamada.acquire(blocking=False):
            raise RuntimeError("La sesión ya tiene una llamada en curso")
        try:
            with self._vigente() as now:
                with self._estado:
                    entry = self._pendientes.pop(request_id, None)
                if entry is None:
                    return None
                adapter, started = entry
                if not cliente.recent_contact(started, now, self._runner._plazo):
                    return None
                result = adapter.recover(request_id)
                # El descarte es definitivo incluso si la consulta terminó sin datos.
                now = self._runner._clock()
                if not cliente.recent_contact(started, now, self._runner._plazo):
                    return None
                self._contacto(now=now)
                with self._estado:
                    if self._nonce is None:
                        raise RuntimeError("Conexión cerrada")
                    if result is None:
                        self._pendientes[request_id] = entry
                        return None
                    self._intentos[request_id] = dict(self._intentos[request_id], state=result["state"])
                return result
        finally:
            self._llamada.release()

    def firmar(self, operacion, permiso, constancia=None):
        """Verificar el origen en cada uso. El servidor revalida vigencia al depositar."""
        with self._vigente() as now:
            fields = _campos(operacion)
            if set(operacion) != {*CAMPOS, "op"}:
                raise ValueError("Operación no válida")
            op = _valor("op", operacion["op"])
            if (type(permiso) is not dict or set(permiso) != {"type", "execution_id", "origin"}
                    or permiso["type"] != "execution.start"
                    or not isinstance(permiso["execution_id"], str) or not _UID.fullmatch(permiso["execution_id"])
                    or permiso["origin"] not in ("administrator", "division")):
                raise PermissionError("Se requiere un inicio autorizado")
            grant = dict(permiso)
            payload = permiso_payload(self.agent_id, self._nonce, dict(fields, op=op), grant)
            if not identidad.verify(self._runner._web, payload, constancia):
                raise PermissionError("Permiso de ejecución no verificado")
            signed = dict(fields, op=op, agent_id=self.agent_id, nonce=secrets.token_hex(16), permission=grant)
            signature = self._runner._local.sign(payload_de(signed))
            self._last = now
            return dict(signed, signature=signature.hex())


def disponibles(conexiones):
    """Consultar conexiones vivas, sin reutilizar fichas después del cierre."""
    cards = []
    for conexion in conexiones:
        try:
            cards.append(conexion.ficha())
        except (OSError, RuntimeError, ValueError):
            continue
    return cliente.latest_contacts(cards)


def payload_de(firmada):
    campos = _campos(firmada)
    envelope = dict(agent_id=firmada["agent_id"], target_version=campos["target_version"],
                    task_id=campos["task_id"], task_version=campos["task_version"],
                    permission=firmada["permission"])
    return identidad.operation_payload(campos["project_id"], campos["event_id"],
                                       firmada["nonce"], firmada["op"], envelope)
