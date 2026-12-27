"""Bandeja privada de entregas de La Horda. Recuperar el recibo antes de repetir O09."""
from contextlib import closing, contextmanager
from dataclasses import dataclass
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import stat

from .contadores import execution_id
from .paquetes import validate_source_ids, validate_source_reference
from .reservas import _check_folder


_REQUIRED = {
    "delivery_id", "session_id", "reservation_id", "project_id", "question_id", "task_id",
    "task_version", "target_version", "contribution_id", "contribution_version", "text", "run_id",
}
_RECEIPT = (
    "delivery_id", "session_id", "task_id", "task_version", "target_version",
    "contribution_id", "contribution_version",
)
_ACK_COLUMN = """acknowledged INTEGER NOT NULL DEFAULT 0
    CHECK (acknowledged = 0 OR (acknowledged = 1 AND attempted = 1 AND receipt IS NOT NULL))"""


def _text(value):
    return type(value) is str and bool(value.strip()) and "\0" not in value


def _encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def validate_delivery_reference(data):
    """El identificador citado debe formar parte de las fuentes de este mismo aporte."""
    ref = data["evidence_ref"]
    validate_source_reference(ref)
    if (type(data.get("source_ids")) is not list or ref["source_id"] not in data["source_ids"]
            or any(ref[key] != data.get(key) for key in ("project_id", "question_id"))):
        raise ValueError("La fuente no corresponde a esta entrega")


def _body(data):
    if (type(data) is not dict or not _REQUIRED <= data.keys()
            or data.keys() - _REQUIRED - {"source_ids", "evidence_ref", "objection_id", "supersedes"}
            or not all(_text(value) for key, value in data.items() if key not in ("source_ids", "evidence_ref"))
            or type(data.get("source_ids")) is not list or not all(map(_text, data["source_ids"]))):
        raise ValueError("Faltan campos de la entrega o hay datos ajenos al encargo")
    if "evidence_ref" in data:
        validate_delivery_reference(data)
    execution_id(data["run_id"])
    return _encode(data)


def delivery_digest(delivery):
    """Huella privada O09/O10. Claves ordenadas y listas en su orden original."""
    return sha256(_body(delivery).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class DeliveryScope:
    """El anfitrión debe contrastar estos datos con su propia admisión."""
    agent_id: str
    project_id: str
    question_id: str
    task_id: str


@dataclass(frozen=True, slots=True)
class DeliveryRef:
    """Vínculo privado de la bandeja. No contiene el aporte ni acredita permisos."""
    scope: DeliveryScope
    delivery_id: str
    session_id: str
    delivery_sha256: str

    def __post_init__(self):
        if (type(self.scope) is not DeliveryScope or type(self.delivery_sha256) is not str
                or not re.fullmatch(r"[0-9a-f]{64}", self.delivery_sha256)
                or not all(_text(v) and len(v) <= 128 for v in (
                    self.scope.agent_id, self.scope.project_id, self.scope.question_id,
                    self.scope.task_id, self.delivery_id, self.session_id))):
            raise ValueError("Referencia de entrega no válida")

    @classmethod
    def from_delivery(cls, agent_id, delivery):
        digest = delivery_digest(delivery)
        scope = DeliveryScope(agent_id, delivery["project_id"], delivery["question_id"], delivery["task_id"])
        return cls(scope, delivery["delivery_id"], delivery["session_id"], digest)


class OutcomeUnavailable(ValueError):
    """La lectura local u O10 no permiten determinar la recepción. Solo cabe consultar."""


def _reception_pending(reply, delivery_id):
    """Únicamente la respuesta explícita para este envío acredita que sigue pendiente."""
    if type(reply) is not dict or not reply:
        raise OutcomeUnavailable("O10 sin respuesta válida")
    if reply.keys() == {"error"} and type(reply["error"]) is dict:
        code = reply["error"].get("code")
        if code == "permission_denied":
            raise PermissionError("El anfitrión denegó la consulta O10")
        if code == "outcome_unavailable":
            raise OutcomeUnavailable("Consulta O10 inconclusa")
    return reply == {"delivery_id": delivery_id, "reception": "pending"}


def _receipt(reply, delivery, agent_id):
    """Una respuesta incompleta o de otra sesión no confirma la recepción."""
    if (type(reply) is not dict or "error" in reply or "result" in reply or reply.get("reception") != "recorded"
            or reply.get("agent_id") != agent_id or type(reply.get("late")) is not bool
            or not _text(reply.get("receipt_id")) or not _text(reply.get("received_at"))
            or reply.get("delivery_sha256") != delivery_digest(delivery)
            or any(reply.get(k) != delivery[k] for k in _RECEIPT)
            or any(k in reply and reply[k] != delivery[k] for k in ("project_id", "question_id"))
            or ("evidence_ref" in reply) != ("evidence_ref" in delivery)
            or reply.get("evidence_ref") != delivery.get("evidence_ref")
            or reply.get("objection_id") != delivery.get("objection_id")):
        raise ValueError("No se pudo confirmar el comprobante de esta entrega")
    fields = (*_RECEIPT, "agent_id", "late", "receipt_id", "received_at", "reception",
              "objection_id", "delivery_sha256", "evidence_ref")
    # La referencia, si existe, debe coincidir entera. Solo objection_id admite null.
    return {k: reply[k] for k in fields if reply.get(k) is not None}


def _upgrade_outbox(db):
    """Completar las bandejas anteriores bajo el mismo bloqueo que protege los envíos."""
    columns = {row["name"] for row in db.execute("PRAGMA table_info(requests)")}
    if not columns or "delivery_sha256" in columns:
        return
    with db:
        # SQLite debe revertir también el cambio de esquema si falla un comprobante.
        db.execute("BEGIN IMMEDIATE")
        db.execute("ALTER TABLE requests ADD COLUMN delivery_sha256 TEXT")
        for row in db.execute("SELECT * FROM requests"):
            body = json.loads(row["original"])
            ref = DeliveryRef.from_delivery(row["agent_id"], body)
            if (ref.delivery_id, ref.session_id) != (row["delivery_id"], row["session_id"]):
                raise ValueError("El original no corresponde a la entrega guardada")
            if row["receipt"] is not None:
                _receipt(json.loads(row["receipt"]), body, row["agent_id"])
            db.execute("UPDATE requests SET delivery_sha256=? WHERE delivery_id=?",
                       (ref.delivery_sha256, ref.delivery_id))


class Outbox:
    """Registro por equipo. El adaptador firma cada llamada y comprueba los permisos actuales."""

    def __init__(self, path):
        self.path = Path(path).absolute()

    @classmethod
    def create(cls, path):
        box = cls(path)
        _check_folder(box.path.parent)
        os.close(os.open(box.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        with box._open() as db:
            db.execute(f"""CREATE TABLE requests (
                delivery_id TEXT PRIMARY KEY, agent_id TEXT, session_id TEXT,
                original TEXT, attempted INTEGER DEFAULT 0, receipt TEXT, delivery_sha256 TEXT NOT NULL, {_ACK_COLUMN})""")
        return box

    @contextmanager
    def _open(self, *, read_only=False):
        _check_folder(self.path.parent)
        flags = (os.O_RDONLY if read_only else os.O_RDWR) | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(self.path, flags), "rb" if read_only else "r+b") as handle:
            info = os.fstat(handle.fileno())
            if (self.path != self.path.resolve() or not stat.S_ISREG(info.st_mode)
                    or info.st_nlink != 1 or info.st_uid != os.geteuid() or info.st_mode & 0o077):
                raise PermissionError("Bandeja de entrega no válida")
            fcntl.flock(handle, fcntl.LOCK_SH if read_only else fcntl.LOCK_EX)
            mode = "ro" if read_only else "rw"
            with closing(sqlite3.connect(self.path.as_uri() + "?mode=" + mode, uri=True)) as db:
                db.row_factory = sqlite3.Row
                if not read_only:
                    _upgrade_outbox(db)
                yield db

    def stage(self, *, agent_id, delivery):
        """Guardar el cuerpo aprobado antes de invocar al transporte. Nunca sobrescribir."""
        original = _body(delivery)
        body = json.loads(original)
        validate_source_ids(body["source_ids"])
        ref = DeliveryRef.from_delivery(agent_id, body)
        uid = ref.delivery_id
        with self._open() as db, db:
            found = db.execute("SELECT * FROM requests WHERE delivery_id=?", (uid,)).fetchone()
            if found and (self._reference(found) != ref or found["original"] != original):
                raise ValueError("El identificador corresponde a otra entrega")
            if not found:
                db.execute("INSERT INTO requests(delivery_id,agent_id,session_id,original,delivery_sha256) "
                           "VALUES(?,?,?,?,?)", (uid, agent_id, ref.session_id, original, ref.delivery_sha256))
        return uid

    def pending(self, *, agent_id, session_id):
        with self._open() as db:
            return [row[0] for row in db.execute(
                "SELECT delivery_id FROM requests WHERE agent_id=? AND session_id=? "
                "AND receipt IS NULL ORDER BY rowid", (agent_id, session_id))]

    @staticmethod
    def _original(row):
        original = json.loads(row["original"])
        ref = DeliveryRef.from_delivery(row["agent_id"], original)
        # En una bandeja anterior, la lectura sin migración coteja la huella con el recibo.
        if ((ref.delivery_id, ref.session_id) != (row["delivery_id"], row["session_id"])
                or "delivery_sha256" in row.keys() and ref.delivery_sha256 != row["delivery_sha256"]):
            raise ValueError("El original no corresponde a la entrega guardada")
        return ref, original

    @classmethod
    def _reference(cls, row):
        return cls._original(row)[0]

    def _request(self, agent_id, session_id, delivery_id, *, read_only=False):
        with self._open(read_only=read_only) as db:
            row = db.execute("SELECT * FROM requests WHERE agent_id=? AND session_id=? AND delivery_id=?",
                             (agent_id, session_id, delivery_id)).fetchone()
        if not row:
            raise PermissionError("Falta el envío original del titular")
        return row

    def reference(self, *, agent_id, session_id, delivery_id):
        """Identificar el original ya guardado, incluso tras reabrir la bandeja."""
        return self._reference(self._request(agent_id, session_id, delivery_id))

    def _local_attempt(self, scope, session_id, delivery_id, *, read_only):
        if type(scope) is not DeliveryScope or not all(map(_text, (
                scope.agent_id, scope.project_id, scope.question_id, scope.task_id, session_id, delivery_id))):
            raise PermissionError("Falta la identificación del envío")
        row = self._request(scope.agent_id, session_id, delivery_id, read_only=read_only)
        ref, original = self._original(row)
        if row["attempted"] != 1 or ref.scope != scope:
            raise PermissionError("Falta un intento de envío en esta tarea")
        receipt = None
        if row["receipt"] is not None:
            receipt = _receipt(json.loads(row["receipt"]), original, scope.agent_id)
        return original, receipt

    def local_receipt(self, *, scope: DeliveryScope, session_id, delivery_id):
        """Leer el comprobante de la sesión original sin abrir otra sesión ni acusar.

        La ausencia de una copia local no confirma que O09 siga pendiente.
        Consultar al anfitrión con recover exige otra autorización.
        """
        _, receipt = self._local_attempt(scope, session_id, delivery_id, read_only=True)
        if receipt is None:
            raise OutcomeUnavailable("No hay comprobante local de esta entrega")
        return receipt

    def delivery_run(self, *, scope: DeliveryScope, session_id, delivery_id):
        """Identificar localmente la ejecución de O09. Informar del consumo exige permiso propio."""
        original, _ = self._local_attempt(scope, session_id, delivery_id, read_only=False)
        return original["run_id"]

    @staticmethod
    def _require_access(scope, session_id, authorized):
        if type(scope) is not DeliveryScope or not _text(session_id) or authorized("get_outcome") is not True:
            raise PermissionError("Falta la autorización de consulta")

    @staticmethod
    def _acknowledged(row):
        # Una bandeja anterior puede tener comprobante sin constancia local de acuse.
        return "acknowledged" in row.keys() and row["acknowledged"] == 1

    def _attempts(self, scope, session_id, authorized, *, saved=None):
        self._require_access(scope, session_id, authorized)
        with self._open(read_only=True) as db:
            rows = db.execute(
                "SELECT * FROM requests WHERE agent_id=? AND session_id<>? "
                "AND attempted=1 ORDER BY rowid", (scope.agent_id, session_id))
            pending = []
            for row in rows:
                stored = row["receipt"] is not None
                if self._acknowledged(row) or (saved is not None and stored != saved):
                    continue
                ref, original = self._original(row)
                if ref.scope == scope:
                    # Sin migración, el recibo antiguo sigue acreditando la huella del original.
                    if stored and "delivery_sha256" not in row.keys():
                        _receipt(json.loads(row["receipt"]), original, scope.agent_id)
                    pending.append((ref, stored))
            return pending

    def awaiting_outcome(self, *, scope: DeliveryScope, session_id, authorized):
        """Encontrar intentos sin recibo en otra sesión sin conocer su identificador de sesión."""
        return [ref.delivery_id for ref, _ in self._attempts(scope, session_id, authorized, saved=False)]

    def awaiting_ack(self, *, scope: DeliveryScope, session_id, authorized):
        """Identificar acuses pendientes aunque O10 ya se haya completado."""
        return [ref.delivery_id for ref, _ in self._attempts(scope, session_id, authorized, saved=True)]

    def acknowledge(self, *, scope: DeliveryScope, session_id, delivery_id, authorized, confirm, attempt=None):
        """Confirmar el recibo guardado bajo bloqueo. Un corte permite repetir el mismo acuse."""
        with self._open() as db:
            self._require_access(scope, session_id, authorized)
            row = db.execute("SELECT * FROM requests WHERE agent_id=? AND delivery_id=? "
                             "AND attempted=1 AND receipt IS NOT NULL", (scope.agent_id, delivery_id)).fetchone()
            if not row or row["delivery_id"] != delivery_id:
                raise PermissionError("Falta el comprobante del titular")
            ref = self._reference(row)
            if ref.scope != scope or attempt is not None and attempt != ref:
                raise PermissionError("El comprobante no corresponde al intento seleccionado")
            receipt = _receipt(json.loads(row["receipt"]), json.loads(row["original"]), scope.agent_id)
            if self._acknowledged(row):
                return
            expected = dict(delivery_id=delivery_id, receipt_id=receipt["receipt_id"])
            reply = confirm(receipt)
            if type(reply) is not dict or reply != expected:
                raise ValueError("El anfitrión no confirmó el acuse de esta entrega")
            with db:
                db.execute("BEGIN IMMEDIATE")
                if "acknowledged" not in row.keys():
                    db.execute(f"ALTER TABLE requests ADD COLUMN {_ACK_COLUMN}")
                changed = db.execute(
                    "UPDATE requests SET acknowledged=1 WHERE delivery_id=? AND agent_id=? AND session_id=? "
                    "AND delivery_sha256=? AND original=? AND receipt=? AND attempted=1",
                    (delivery_id, scope.agent_id, ref.session_id, ref.delivery_sha256, row["original"], row["receipt"]))
                if changed.rowcount != 1:
                    raise ValueError("Cambió el comprobante durante el acuse")

    def recover(self, *, agent_id, session_id, delivery_id, authorized, dispatch,
                scope: DeliveryScope | None = None, attempt: DeliveryRef | None = None):
        """Solo consultar. Una selección automática debe seguir pendiente bajo el bloqueo."""
        with self._open() as db:
            record = db.execute("SELECT * FROM requests WHERE delivery_id=?", (delivery_id,)).fetchone()
            if (not record or record["attempted"] != 1 or record["agent_id"] != agent_id
                    or not _text(session_id) or record["session_id"] == session_id
                    or authorized("get_outcome") is not True):
                raise PermissionError("Se necesita otra sesión autorizada del titular")
            ref = self._reference(record)
            if scope is not None and ref.scope != scope:
                raise PermissionError("El envío no corresponde a la admisión actual")
            if attempt is not None and (ref != attempt or record["receipt"] is not None):
                raise ValueError("El intento seleccionado cambió o ya tiene comprobante")
            reply = dispatch("get_outcome", dict(session_id=session_id, delivery_id=delivery_id))
            if _reception_pending(reply, delivery_id) and record["receipt"] is None:
                return None
            return self._save(db, record, reply)

    @staticmethod
    def _save(db, record, reply):
        original = json.loads(record["original"])
        receipt = _receipt(reply, original, record["agent_id"])
        if record["receipt"] is not None:
            if _receipt(json.loads(record["receipt"]), original, record["agent_id"]) != receipt:
                raise ValueError("El comprobante difiere del guardado")
            return receipt
        with db:
            db.execute("UPDATE requests SET receipt=? WHERE delivery_id=?", (_encode(receipt), record["delivery_id"]))
        return receipt

    def deliver(self, *, agent_id, session_id, delivery_id, authorized, dispatch, register=None):
        """El primer intento exige register(ref) antes de enviar el original.

        register devuelve None al confirmar el registro privado. Tanto register
        como dispatch se ejecutan bajo el bloqueo y no deben reabrir la bandeja.

        El adaptador acota los tiempos del transporte. Tras una desconexión, un
        nuevo intento empieza siempre por consultar, incluso después de reiniciar.
        """
        def call(op, body):
            if authorized(op) is not True:
                raise PermissionError("La sesión debe estar autorizada para esta operación")
            return dispatch(op, body)

        with self._open() as db:
            record = db.execute("SELECT * FROM requests WHERE delivery_id=?", (delivery_id,)).fetchone()
            if not record or (record["agent_id"], record["session_id"]) != (agent_id, session_id):
                raise PermissionError("Se necesita la sesión titular de esta entrega")
            ref, original = self._original(record)
            if record["receipt"] is not None:
                return _receipt(json.loads(record["receipt"]), original, agent_id)
            uid = dict(delivery_id=delivery_id, session_id=session_id)
            if record["attempted"]:
                reply = call("get_outcome", uid)
                if not _reception_pending(reply, delivery_id):
                    return self._save(db, record, reply)
            # Una referencia antigua puede leerse y conciliarse sin volver a transmitirla.
            validate_source_ids(original["source_ids"])
            if record["attempted"]:
                reply = call("submit_delivery", original)
            else:
                if authorized("submit_delivery") is not True:
                    raise PermissionError("Falta la autorización para el envío original")
                # Un corte antes de la marca permite repetir el registro exacto.
                # A partir de la marca, la siguiente operación siempre será O10.
                if not callable(register) or register(ref) is not None:
                    raise ValueError("Falta confirmar el anuncio privado de la entrega")
                if authorized("submit_delivery") is not True:
                    raise PermissionError("La autorización venció durante la preparación")
                with db:
                    db.execute("UPDATE requests SET attempted=1 WHERE delivery_id=?", (delivery_id,))
                reply = dispatch("submit_delivery", original)
            return self._save(db, record, reply)


@dataclass(frozen=True, slots=True)
class OutcomeQuery:
    """Fijar el original antes de la admisión sin conceder permisos de consulta."""
    box: Outbox
    attempt: DeliveryRef
    session_id: str
    saved: bool = False

    @classmethod
    def find(cls, boxes, *, scope: DeliveryScope, session_id, authorized, include_saved=False, delivery_id=None):
        """Un identificador selecciona un envío solo si la bandeja también es inequívoca."""
        if delivery_id is not None and (not _text(delivery_id) or len(delivery_id) > 128):
            raise PermissionError("Identificador de entrega no válido")
        selected = None
        for box in boxes:
            for ref, saved in box._attempts(scope, session_id, authorized, saved=None if include_saved else False):
                if delivery_id is not None and ref.delivery_id != delivery_id:
                    continue
                if selected is not None:
                    return None
                selected = cls(box, ref, session_id, saved)
        return selected

    def recover(self, *, authorized, dispatch):
        return self.box.recover(agent_id=self.attempt.scope.agent_id, session_id=self.session_id,
                                delivery_id=self.attempt.delivery_id, attempt=self.attempt,
                                authorized=authorized, dispatch=dispatch)


def recover_outbox(boxes, *, scope: DeliveryScope, session_id, authorized, dispatch, confirm, delivery_id=None):
    """Recuperar un único intento anterior bajo el perfil activo. Nunca repetir O09.

    Ante ambigüedad o recepción pendiente no se acusa nada. Si se interrumpió
    el acuse después de guardar, se usa el recibo local sin repetir O10.
    """
    access = dict(scope=scope, session_id=session_id, authorized=authorized)
    query = OutcomeQuery.find(boxes, **access, include_saved=True, delivery_id=delivery_id)
    if query is None:
        return None
    ref = query.attempt
    if query.saved:
        receipt = query.box.local_receipt(scope=scope, session_id=ref.session_id, delivery_id=ref.delivery_id)
    else:
        receipt = query.recover(authorized=authorized, dispatch=dispatch)
        if receipt is None:
            return None
    query.box.acknowledge(**access, delivery_id=ref.delivery_id, attempt=ref, confirm=confirm)
    return receipt
