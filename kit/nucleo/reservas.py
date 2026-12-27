"""T025. Registro local de tokens por presupuesto compartido y periodo.

El adaptador local identifica al agente y a su sesión. Una ejecución corresponde
a una llamada acotada. El máximo local de T022 y el consumo medido son distintos.
"""

from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import stat

from . import contadores
from .limites import Amount, Decision, Environment, Session


def _text(value):
    if type(value) is not str or not value.strip() or "\0" in value:
        raise ValueError("Identificador o procedencia no válidos")


def _count(value, minimum=0):
    if type(value) is not int or not minimum <= value < 2**63:
        raise ValueError("Cantidad no válida")


def _utc(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Se requiere un instante con zona horaria")
    return value.astimezone(UTC)


def _now():
    return datetime.now(UTC)


def _authorization(grant):
    # Un reinicio no cambia los topes, las tareas ni la ventana autorizada.
    parts = (grant.mode, grant.selection, sorted(grant.tasks), grant.authorized, grant.idle_only,
             sorted(grant.permissions), _utc(grant.starts_at).isoformat(),
             _utc(grant.ends_at).isoformat() if grant.ends_at else None,
             grant.token_limit, grant.cost_limit_micros, grant.save.tokens, grant.save.cost_micros,
             str(grant.save_time))
    return sha256(json.dumps(parts).encode()).hexdigest()


def _observe(db, instant):
    """Las reservas caducadas no se reactivan si retrocede el reloj del equipo."""
    now = _utc(instant)
    last = db.execute("SELECT last_clock FROM budget").fetchone()[0]
    if last and now.isoformat() < last:
        return datetime.fromisoformat(last), False
    db.execute("UPDATE budget SET last_clock=?", (now.isoformat(),))
    return now, True


@contextmanager
def _charge(session):
    # Mantener el cerrojo hasta el COMMIT. Si falla, la operación no se autorizó.
    with session._lock:
        used, end = session.used, session._end
        try:
            yield
        except BaseException:
            session.used, session._end = used, end
            raise


def _check_folder(folder):
    info = folder.stat()
    if folder != folder.resolve() or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise PermissionError("Se requiere una carpeta privada del participante")


def _hold(db, run_id, agent_id, session_id):
    contadores.execution_id(run_id)
    for value in (agent_id, session_id):
        _text(value)
    row = db.execute("""SELECT h.*, a.status AS slot_status, a.task_version, a.role, a.slot_id,
                               a.reservation_id FROM holds h
                        LEFT JOIN slot_attempts a USING(run_id)
                        WHERE h.run_id=? ORDER BY maximum DESC LIMIT 1""", (run_id,)).fetchone()
    if row and (row["agent_id"], row["session_id"]) != (agent_id, session_id):
        raise PermissionError("Ejecución ajena")
    return row


def _definitive_rejection(error, version):
    """Solo las negativas completas de O05 que obligan a elegir de nuevo."""
    if error in ({"code": "slot_taken"}, {"code": "slot_unavailable"},
                 {"code": "task_no_longer_open", "next_op": "explore"}):
        return True
    changed = error.get("task_version")
    return (error.keys() == {"code", "task_version", "recheck_required"}
            and error["code"] == "task_version_changed" and error["recheck_required"] is True
            and type(changed) is str and bool(changed.strip()) and "\0" not in changed and changed != version)


def _slot_request(envelope):
    versions = ("protocol_version", "catalog_version", "kit_version")
    if type(envelope) is not dict or envelope.keys() != {*versions, "input"}:
        raise ValueError("Se requiere el sobre de O05")
    body = envelope["input"]
    if type(body) is not dict or body.keys() != {"session_id", "task_id", "task_version", "role", "slot_id"}:
        raise ValueError("Se requiere la selección completa de O05")
    for key in versions:
        _text(envelope[key])
    for value in body.values():
        _text(value)
    return dict(envelope, input=body.copy())


def _slot_scope(selection):
    return selection["task_version"], selection["role"], selection["slot_id"]


def _slot_confirmed(result, body, agent_id):
    # El ejemplo O05-first identifica al titular. El anfitrión conectado
    # devuelve la plaza con la tarea, su versión y la función elegida.
    fields = ("task_id", "task_version", "role", "slot_id")
    if "error" in result or "code" in result or result.get("released", False) is not False:
        return False
    return (all(type(result.get(k)) is str and result[k].strip() and "\0" not in result[k]
                for k in ("reservation_id", "tracking_url"))
            and type(result.get("expires_at")) is int and result["expires_at"] > 0
            and result.get("agent_id", agent_id) == agent_id
            and all(result.get(k, body[k]) == body[k] for k in ("session_id", *fields))
            and (all(k in result for k in fields)
                 or ("agent_id" in result and result.keys().isdisjoint(fields))))


def _sync_session(db, session, info):
    """Cotejar los topes con todo lo retenido sin copiar cargos revocables de otro proceso."""
    pending, cost = db.execute("""
        SELECT coalesce(sum(h.maximum), 0), coalesce(sum(h.cost_micros), 0)
        FROM slot_attempts a JOIN holds h USING(run_id)
        WHERE h.session_id=? AND a.status='pending'
          AND NOT EXISTS (SELECT 1 FROM reports WHERE run_id=h.run_id)
    """, (info["session_id"],)).fetchone()
    session.used = Amount(max(info["tokens"] - pending, session.used.tokens),
                          max(info["cost_micros"] - cost, session.used.cost_micros))
    return Amount(max(0, info["tokens"] - session.used.tokens),
                  max(0, info["cost_micros"] - session.used.cost_micros))


def _balance(db, now):
    limit, margin = db.execute("SELECT ceiling, margin FROM budget").fetchone()
    measured = estimated = unknown = pending = reserved = overrun = 0
    rows = db.execute("""
        SELECT h.maximum, h.expires_at, r.state, r.tokens, r.final, a.status
        FROM holds h LEFT JOIN slot_attempts a USING(run_id)
        LEFT JOIN reports r ON r.run_id=h.run_id AND r.revision=(
            SELECT max(revision) FROM reports WHERE run_id=h.run_id)
        WHERE h.maximum=(SELECT max(maximum) FROM holds WHERE run_id=h.run_id)
          AND (a.status IS NULL OR a.status != 'rejected')
    """)
    for maximum, expiry, state, tokens, final, slot_status in rows:
        used = tokens if state == "measured" else 0
        measured += used
        estimated += tokens if state == "estimated" else 0
        unknown += state == "unknown"
        overrun += max(0, used - maximum)
        if final and state == "measured":
            continue
        rest = max(0, maximum - used)
        if slot_status == "pending" or expiry <= now or state in ("unknown", "estimated"):
            pending += max(rest, tokens or 0) if state == "estimated" else rest
        else:
            reserved += rest
    left = limit - margin - measured - pending - reserved
    return dict(limit=limit, margin=margin, measured=measured, estimated=estimated,
                unknown_runs=unknown, pending=pending, reserved=reserved,
                excess=max(0, -left), overrun=overrun, available=0 if overrun else max(0, left))


class SharedBudget:
    def __init__(self, path: Path, *, clock=_now):
        self.path = Path(path).absolute()
        self.clock = clock

    @classmethod
    def create(cls, path: Path, *, limit, margin, agents, clock=_now):
        """Crear una oferta una sola vez. Reabrirla con SharedBudget(path)."""
        _count(limit)
        _count(margin)
        if margin > limit or not isinstance(agents, (list, tuple, set, frozenset)) or not agents:
            raise ValueError("Revisa el margen y los agentes autorizados")
        for agent in agents:
            _text(agent)
        budget = cls(path, clock=clock)
        _check_folder(budget.path.parent)
        os.close(os.open(budget.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        with budget._transaction() as db:
            db.execute("CREATE TABLE budget (ceiling INTEGER, margin INTEGER, agents TEXT, last_clock TEXT)")
            db.execute("INSERT INTO budget VALUES (?,?,?,NULL)",
                       (limit, margin, json.dumps(sorted(set(agents)))))
            db.execute("""CREATE TABLE sessions (
                session_id TEXT PRIMARY KEY, agent_id TEXT, authorization TEXT,
                tokens INTEGER, cost_micros INTEGER, status TEXT DEFAULT 'active')""")
            db.execute("""CREATE TABLE holds (
                run_id TEXT, agent_id TEXT, session_id TEXT, task_id TEXT, expires_at TEXT,
                maximum INTEGER, cost_micros INTEGER, reserved_at TEXT, PRIMARY KEY(run_id, maximum))""")
            db.execute("""CREATE TABLE reports (
                run_id TEXT, revision INTEGER, state TEXT, tokens INTEGER, source TEXT,
                final INTEGER, reason TEXT, delta INTEGER, recorded_at TEXT,
                PRIMARY KEY(run_id, revision))""")
        return budget

    @contextmanager
    def _transaction(self):
        _check_folder(self.path.parent)
        info = self.path.lstat()
        if (self.path != self.path.resolve() or not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid() or info.st_nlink != 1 or info.st_mode & 0o077):
            raise PermissionError("Registro local no válido")
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True,
                                     isolation_level=None)) as db, db:
            db.row_factory = sqlite3.Row
            # Reservar la escritura antes de consultar el saldo, incluso entre procesos.
            db.execute("BEGIN IMMEDIATE")
            # También al reabrir un libro anterior. O05 nunca crea un informe de uso.
            db.execute("""CREATE TABLE IF NOT EXISTS slot_attempts (
                run_id TEXT PRIMARY KEY, status TEXT NOT NULL CHECK(status IN ('pending','confirmed','rejected')),
                rejection TEXT, task_version TEXT, role TEXT, slot_id TEXT, reservation_id TEXT,
                CHECK((status='rejected') = (rejection IS NOT NULL)))""")
            # Los intentos anteriores conservan el saldo y el estado sin atribuirles una plaza.
            columns = {row["name"] for row in db.execute("PRAGMA table_info(slot_attempts)")}
            for column in ("task_version", "role", "slot_id", "reservation_id"):
                if column not in columns:
                    db.execute(f"ALTER TABLE slot_attempts ADD COLUMN {column} TEXT")
            yield db

    def balance(self):
        with self._transaction() as db:
            now, _ = _observe(db, self.clock())
            return _balance(db, now.isoformat())

    def control(self, *, agent_id, session_id, action, authorized=False):
        """La interfaz local propaga la pausa y el cierre a todos los procesos."""
        states = {"pause": "paused", "resume": "active", "close": "closed"}
        if action not in states:
            raise ValueError("Acción de sesión no válida")
        if action == "resume" and authorized is not True:
            raise PermissionError("Reanudar requiere autorización expresa")
        with self._transaction() as db:
            row = db.execute("SELECT * FROM sessions WHERE session_id=?", (session_id,)).fetchone()
            if not row or row["agent_id"] != agent_id:
                raise PermissionError("Sesión no registrada para ese agente")
            if row["status"] == "closed" and action != "close":
                raise ValueError("La sesión ya terminó")
            db.execute("UPDATE sessions SET status=? WHERE session_id=?", (states[action], session_id))

    def reserve(self, *, run_id, agent_id, session_id, task_id, session, env,
                maximum: Amount, expires_at, extend=False, needs=frozenset(), duration=timedelta()):
        """Un sí habilita un único paso. Una ampliación indica el nuevo máximo total."""
        return self._reserve(run_id=run_id, agent_id=agent_id, session_id=session_id, task_id=task_id,
                             session=session, env=env, maximum=maximum, expires_at=expires_at,
                             extend=extend, needs=needs, duration=duration)

    def _reserve(self, *, run_id, agent_id, session_id, task_id, session, env,
                 maximum, expires_at, extend, needs, duration, slot_scope=None):
        _text(task_id)
        if type(session) is not Session or type(env) is not Environment:
            raise ValueError("La reserva requiere una sesión y su entorno local")
        if type(maximum) is not Amount or type(extend) is not bool:
            raise ValueError("Máximo o ampliación no válidos")
        _count(maximum.tokens, 1)
        _count(maximum.cost_micros)
        expiry = _utc(expires_at)
        with _charge(session), self._transaction() as db:
            now, forward = _observe(db, self.clock())
            if not forward:
                return Decision(False, "clock_reversed")
            members = json.loads(db.execute("SELECT agents FROM budget").fetchone()[0])
            previous = _hold(db, run_id, agent_id, session_id)
            info = db.execute("SELECT * FROM sessions WHERE session_id=?", (session_id,)).fetchone()
            if agent_id not in members or info and info["agent_id"] != agent_id:
                raise PermissionError("Agente o sesión fuera del presupuesto")
            authorization = _authorization(session.grant)
            provisional = Amount()
            if info:
                if info["status"] != "active":
                    return Decision(False, info["status"])
                if info["authorization"] != authorization:
                    return Decision(False, "authorization_changed")
                provisional = _sync_session(db, session, info)
            amount = maximum
            if previous:
                if previous["slot_status"] == "rejected":
                    return Decision(False, "run_closed")
                if previous["slot_status"] == "pending":
                    return Decision(False, "reservation_unconfirmed")
                if (previous["slot_status"] == "confirmed" and slot_scope is not None
                        and _slot_scope(previous) != slot_scope):
                    return Decision(False, "reservation_unconfirmed")
                if (previous["task_id"], previous["expires_at"]) != (task_id, expiry.isoformat()):
                    raise ValueError("La ejecución ya tiene otro alcance")
                if (previous["maximum"], previous["cost_micros"]) == (maximum.tokens, maximum.cost_micros):
                    return Decision(False, "already_reserved")
                if not extend or maximum.tokens <= previous["maximum"]:
                    raise ValueError("Hace falta una ampliación explícita")
                if db.execute("SELECT 1 FROM reports WHERE run_id=? AND final=1", (run_id,)).fetchone():
                    return Decision(False, "run_closed")
                amount = Amount(maximum.tokens - previous["maximum"],
                                maximum.cost_micros - previous["cost_micros"])
            elif extend:
                raise ValueError("Reserva inexistente")
            required = Amount(amount.tokens + provisional.tokens, amount.cost_micros + provisional.cost_micros)
            status = session.check(env, task_id, maximum=required, needs=needs, duration=duration)
            if session._last is not None:
                _observe(db, session._last)
            if not status.allowed:
                return status
            if expiry <= now or now + duration > expiry:
                return Decision(False, "reservation_expired")
            if previous and previous["slot_status"] == "confirmed" and extend:
                # reserve no acredita una plaza O05. Otro paso necesita su propia ejecución.
                return Decision(False, "reservation_unconfirmed")
            if "hard_token_cap" not in env.checked:
                # Una sesión por duración tampoco puede relajar el tope común.
                if "token_measurement_end_only" in env.checked:
                    return Decision(False, "tokens_end_only",
                                    "Medir al terminar no garantiza el tope compartido. "
                                    "Se requiere un limitador de tokens antes de reservar.")
                return Decision(False, "token_cap_unavailable",
                                "El entorno no garantiza el tope compartido. Solo lectura pública.")
            totals = _balance(db, now.isoformat())
            if totals["excess"] or totals["overrun"]:
                return Decision(False, "budget_exceeded")
            if totals["available"] < amount.tokens:
                return Decision(False, "insufficient_shared_tokens")
            now, forward = _observe(db, self.clock())
            if not forward:
                return Decision(False, "clock_reversed")
            denied = session._window(now, duration)
            if denied:
                return denied
            if expiry <= now or now + duration > expiry:
                return Decision(False, "reservation_expired")
            session.used = Amount(session.used.tokens + amount.tokens,
                                  session.used.cost_micros + amount.cost_micros)
            session._end = session._exhausted()
            db.execute("""INSERT INTO sessions(session_id,agent_id,authorization,tokens,cost_micros)
                          VALUES (?,?,?,?,?)
                          ON CONFLICT(session_id) DO UPDATE SET
                          tokens=excluded.tokens, cost_micros=excluded.cost_micros""",
                       (session_id, agent_id, authorization, session.used.tokens + provisional.tokens,
                        session.used.cost_micros + provisional.cost_micros))
            db.execute("INSERT INTO holds VALUES (?,?,?,?,?,?,?,?)",
                       (run_id, agent_id, session_id, task_id, expiry.isoformat(),
                        maximum.tokens, maximum.cost_micros, now.isoformat()))
            if slot_scope is not None:
                db.execute("""INSERT INTO slot_attempts(run_id,status,task_version,role,slot_id)
                              VALUES (?, 'pending', ?, ?, ?)""", (run_id, *slot_scope))
            return status

    def reserve_task(self, *, run_id, agent_id, session, env, maximum, expires_at, envelope, dispatch,
                     needs=frozenset(), duration=timedelta()):
        """Apartar un máximo antes del primer O05. Devolver (decisión local, respuesta o None).

        El adaptador acreditado envía una sola vez y devuelve el sobre completo.
        Un corte deja el intento pendiente incluso si el proceso no vuelve.
        Solo allowed=True permite usar la plaza. Una selección nueva requiere
        otro run_id. La retención conserva la versión de tarea, la función
        y la plaza elegidas. La conciliación posterior sigue pasando por report.
        """
        if not callable(dispatch):
            raise ValueError("Falta el transporte de O05")
        request = _slot_request(envelope)
        body = request["input"]
        sid = body["session_id"]
        decision = self._reserve(run_id=run_id, agent_id=agent_id, session_id=sid, task_id=body["task_id"],
                                 session=session, env=env, maximum=maximum, expires_at=expires_at,
                                 extend=False, needs=needs, duration=duration, slot_scope=_slot_scope(body))
        if not decision.allowed:
            return decision, None

        # El otro proceso debe poder observar la retención mientras esperamos O05.
        sent = dict(request, input=body.copy())
        reply = dispatch("reserve_task", sent)
        if (sent != request or type(reply) is not dict or reply.keys() not in ({"error"}, {"result"})
                or any(type(value) is not dict for value in reply.values())):
            raise OSError("Respuesta de O05 incompleta o ambigua")
        error = reply.get("error")
        if error is not None:
            if not _definitive_rejection(error, body["task_version"]):
                return Decision(False, "reservation_unconfirmed"), reply
        elif not _slot_confirmed(reply["result"], body, agent_id):
            return Decision(False, "reservation_unconfirmed"), reply
        with _charge(session), self._transaction() as db:
            hold = _hold(db, run_id, agent_id, sid)
            if (not hold or hold["slot_status"] != "pending" or hold["task_id"] != body["task_id"]
                    or _slot_scope(hold) != _slot_scope(body)
                    or (hold["maximum"], hold["cost_micros"]) != (maximum.tokens, maximum.cost_micros)):
                raise ValueError("El intento local de O05 cambió")
            if db.execute("SELECT 1 FROM reports WHERE run_id=?", (run_id,)).fetchone():
                return Decision(False, "reservation_unconfirmed"), reply
            info = db.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone()
            if info["status"] != "active":
                return Decision(False, info["status"]), reply
            if (session._finished or session._paused or info["authorization"] != _authorization(session.grant)
                    or session.grant.selection == "manual" and session._selected != body["task_id"]):
                return Decision(False, "authorization_changed"), reply
            _, local_forward = _observe(db, session.clock())
            now, forward = _observe(db, self.clock())
            if not forward or not local_forward:
                return Decision(False, "clock_reversed"), reply
            denied = session._window(now, duration)
            if denied:
                return denied, reply
            expiry = datetime.fromisoformat(hold["expires_at"])
            if now >= expiry or now + duration > expiry:
                return Decision(False, "reservation_expired"), reply
            if error is None:
                # Mientras se enviaba O05 pudo llegar una medición de otra ejecución.
                totals = _balance(db, now.isoformat())
                if totals["excess"] or totals["overrun"]:
                    return Decision(False, "budget_exceeded"), reply
                db.execute("UPDATE slot_attempts SET status='confirmed', reservation_id=? WHERE run_id=?",
                           (reply["result"]["reservation_id"], run_id))
            else:
                # Restar solo esta operación. No restaurar una foto anterior de la sesión.
                db.execute("UPDATE slot_attempts SET status='rejected', rejection=? WHERE run_id=?",
                           (error["code"], run_id))
                info = db.execute("""UPDATE sessions SET tokens=tokens-?, cost_micros=cost_micros-?
                                     WHERE session_id=? RETURNING *""",
                                  (maximum.tokens, maximum.cost_micros, sid)).fetchone()
                session.used = Amount(session.used.tokens - maximum.tokens,
                                      session.used.cost_micros - maximum.cost_micros)
                decision = Decision(False, error["code"])
            _sync_session(db, session, info)
            session._end = session._exhausted()
            return decision, reply

    def report(self, run_id, *, agent_id, session_id, revision, state, tokens, source,
               final, reason=""):
        """Registrar un acumulado. Devuelve el cambio firmado del consumo medido."""
        contadores.validate(state, tokens, source, revision)
        if type(final) is not bool or type(reason) is not str or "\0" in reason:
            raise ValueError("Cierre o motivo no válidos")
        with self._transaction() as db:
            hold = _hold(db, run_id, agent_id, session_id)
            if not hold or hold["slot_status"] == "rejected":
                raise ValueError("Reserva inexistente")
            previous = db.execute("SELECT * FROM reports WHERE run_id=? ORDER BY revision DESC LIMIT 1",
                                  (run_id,)).fetchone()
            report = (state, tokens, source, final, reason)
            if previous and revision <= previous["revision"]:
                saved = db.execute("""SELECT state,tokens,source,final,reason FROM reports
                                      WHERE run_id=? AND revision=?""", (run_id, revision)).fetchone()
                if tuple(saved) != report:
                    raise ValueError("Revisión reutilizada con otros datos")
                return 0
            if revision != (previous["revision"] if previous else 0) + 1:
                raise ValueError("Falta una revisión anterior")
            measured = 0
            if previous:
                if previous["final"] and not final:
                    raise ValueError("La llamada ya terminó")
                if previous["state"] == "measured":
                    if state != "measured":
                        raise ValueError("Ya existe una medición")
                    measured = previous["tokens"]
                if previous["state"] == "estimated" and state == "unknown":
                    raise ValueError("Ya existe una estimación")
                if previous["final"] or (tokens is not None and tokens < measured):
                    _text(reason)
            delta = (tokens if state == "measured" else 0) - measured
            instant, _ = _observe(db, self.clock())
            db.execute("INSERT INTO reports VALUES (?,?,?,?,?,?,?,?,?)",
                       (run_id, revision, *report, delta, instant.isoformat()))
            return delta

    def history(self, run_id, *, agent_id, session_id, task_id=None):
        with self._transaction() as db:
            hold = _hold(db, run_id, agent_id, session_id)
            if not hold:
                raise ValueError("Reserva inexistente")
            if task_id is not None and hold["task_id"] != task_id:
                raise PermissionError("La ejecución se reservó para otra tarea")
            rows = db.execute("SELECT * FROM reports WHERE run_id=? ORDER BY revision", (run_id,))
            return [dict(row, agent_id=agent_id, session_id=session_id, task_id=hold["task_id"],
                         final=bool(row["final"])) for row in rows]

    def delivery_counters(self, outbox, *, scope, session_id, delivery_id):
        """Reconstruir en orden los informes del envío sin crear revisiones."""
        run = outbox.delivery_run(scope=scope, session_id=session_id, delivery_id=delivery_id)
        entries = self.history(run, agent_id=scope.agent_id, session_id=session_id, task_id=scope.task_id)
        return [contadores.counters(entry) for entry in entries]
