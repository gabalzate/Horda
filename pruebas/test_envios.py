"""T029. Caídas antes y después de que el servidor registre un aporte."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
import json
from multiprocessing import get_context
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from kit.nucleo.envios import (DeliveryRef, DeliveryScope, Outbox, OutcomeQuery, OutcomeUnavailable,
                               delivery_digest, recover_outbox)
from pruebas.protocol_examples import examples


def never(*args):
    raise AssertionError(f"Llamada inesperada: {args!r}")


def stop_during_recovery(path, scope, delivery_id, reply, cut):
    """Cortar recover_outbox al depositar el recibo (76) o al acusarlo (77)."""
    class Interrupted(Outbox):
        @staticmethod
        def _save(db, record, received):
            if cut == "deposito":
                db.set_trace_callback(lambda sql: os._exit(76) if sql == "COMMIT" else None)
            return Outbox._save(db, record, received)

    recover_outbox([Interrupted(path)], scope=scope, session_id="otra", delivery_id=delivery_id,
                   authorized=lambda op: op == "get_outcome", dispatch=lambda op, data: reply,
                   confirm=lambda receipt: os._exit(77))


def stop_after_server_ack(path, scope, delivery_id, reply):
    """El anfitrión confirma el acuse y el proceso cae al confirmar la marca local (78)."""
    confirmed = []

    class Interrupted(Outbox):
        @contextmanager
        def _open(self, *, read_only=False):
            with Outbox._open(self, read_only=read_only) as db:
                # Solo la escritura posterior a la confirmación del anfitrión se interrumpe.
                db.set_trace_callback(lambda sql: os._exit(78) if confirmed and sql == "COMMIT" else None)
                yield db

    def confirm(receipt):
        confirmed.append(receipt)
        return dict(delivery_id=delivery_id, receipt_id=receipt["receipt_id"])

    recover_outbox([Interrupted(path)], scope=scope, session_id="otra", delivery_id=delivery_id,
                   authorized=lambda op: op == "get_outcome", dispatch=lambda op, data: reply, confirm=confirm)


def stop_during_registration(path, owner):
    def stop(ref):
        os._exit(73)

    Outbox(path).deliver(**owner, authorized=lambda op: True, register=stop, dispatch=lambda *args: None)


def stop_during_ack(path, scope, delivery_id):
    Outbox(path).acknowledge(scope=scope, session_id="otra", delivery_id=delivery_id,
                             authorized=lambda op: True, confirm=lambda receipt: os._exit(74))


def stop_during_save(path, owner, reply):
    class Interrupted(Outbox):
        @staticmethod
        def _save(db, record, received):
            # Interrumpir la escritura real del recibo justo antes de confirmar.
            db.set_trace_callback(lambda sql: os._exit(75) if sql == "COMMIT" else None)
            return Outbox._save(db, record, received)

    Interrupted(path).deliver(**owner, authorized=lambda op: op == "submit_delivery",
                              register=lambda ref: None, dispatch=lambda op, data: reply)


def acknowledge_in_child(path, scope, delivery_id, calls, ready):
    def confirm(receipt):
        with calls.get_lock():
            calls.value += 1
        return dict(delivery_id=delivery_id, receipt_id=receipt["receipt_id"])

    ready.wait(timeout=5)
    Outbox(path).acknowledge(scope=scope, session_id="otra", delivery_id=delivery_id,
                             authorized=lambda op: op == "get_outcome", confirm=confirm)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.file = Path(self.enterContext(TemporaryDirectory())) / "pendientes.db"
        self.box = Outbox.create(self.file)
        self.cases = {row.id: row for row in examples()}
        self.body = self.cases["O09-first"].envelope["input"]
        self.digest = delivery_digest(self.body)
        self.initial = dict(self.cases["O09-first"].expected["result"], delivery_sha256=self.digest)
        self.recorded = dict(self.cases["O10-recorded"].expected["result"], delivery_sha256=self.digest)
        self.who = dict(agent_id=self.initial["agent_id"], session_id=self.body["session_id"])
        self.uid = self.box.stage(agent_id=self.who["agent_id"], delivery=self.body)
        self.steps = []
        self.announcements = []

    def deliver(self, callback, *, authorized=lambda op: True, register=None):
        def dispatch(op, data):
            self.steps.append(op)
            self.assertEqual(data, self.body if op == "submit_delivery" else
                             dict(delivery_id=self.uid, session_id=self.who["session_id"]))
            return callback(op, data)
        return Outbox(self.file).deliver(**self.who, delivery_id=self.uid, authorized=authorized,
                                        register=register or self.announcements.append, dispatch=dispatch)

    def test_interrupted_registration(self):
        owner = dict(self.who, delivery_id=self.uid)
        child = get_context("spawn").Process(target=stop_during_registration, args=(self.file, owner))
        child.start()
        child.join(10)
        if child.is_alive():
            child.kill()
            child.join()
        self.assertEqual(child.exitcode, 73)
        with closing(sqlite3.connect(self.file)) as db:
            row, = db.execute("SELECT delivery_id, delivery_sha256, original, attempted, receipt FROM requests")
        self.assertEqual((row[0], row[1], json.loads(row[2]), row[3], row[4]),
                         (self.uid, self.digest, self.body, 0, None))
        ref = self.box.reference(**owner)
        self.assertEqual(self.box.pending(**self.who), [self.uid])
        self.assertEqual(self.box.awaiting_outcome(scope=ref.scope, session_id="otra", authorized=lambda op: True), [])
        self.assertEqual(self.deliver(lambda *args: self.initial), self.initial)
        self.assertEqual(self.announcements, [ref])
        self.assertEqual(self.steps, ["submit_delivery"])

    def test_confirmation_and_permission_before_dispatch(self):
        for register in (None, lambda ref: False):
            with self.assertRaisesRegex(ValueError, "anuncio privado"):
                self.box.deliver(**self.who, delivery_id=self.uid, authorized=lambda op: True,
                                 register=register, dispatch=self.fail)
        with self.assertRaises(PermissionError):
            self.deliver(self.fail, authorized=lambda op: False, register=self.fail)
        with self.assertRaises(PermissionError):
            self.deliver(self.fail, authorized=lambda op: not self.announcements)
        self.assertEqual(self.steps, [])
        self.lose()
        self.assertEqual(self.deliver(lambda *args: self.recorded, register=self.fail), self.initial)
        self.assertEqual(self.announcements, [DeliveryRef.from_delivery(self.who["agent_id"], self.body)] * 2)
        self.assertEqual(self.steps, ["submit_delivery", "get_outcome"])

    def test_client_waits_for_confirmation_before_delivery_or_usage(self):
        from pruebas import cliente_local

        for fault in ("corte", "delivery_id", "delivery_sha256"):
            frames = []

            def receive():
                if fault == "corte":
                    raise ConnectionAbortedError()
                return {"registered": frames[0] | {fault: "otro"}}

            with (self.subTest(fault=fault), TemporaryDirectory() as folder,
                  patch.object(cliente_local, "_send", frames.append),
                  patch.object(cliente_local, "_receive", receive)):
                with self.assertRaises(ConnectionAbortedError if fault == "corte" else ValueError):
                    cliente_local._deliver(Path(folder), self.body, self.body, self.who,
                                           self.fail, self.fail, lambda op: True)
                announcement, = frames
                uid = announcement["delivery_id"]
                box = Outbox(Path(folder) / "entregas" / f"{uid}.sqlite")
                ref = box.reference(**self.who, delivery_id=uid)
                self.assertEqual(announcement, dict(delivery_id=uid, delivery_sha256=ref.delivery_sha256))
                self.assertEqual(box.pending(**self.who), [uid])
                self.assertEqual(box.awaiting_outcome(scope=ref.scope, session_id="otra", authorized=lambda op: True), [])

    def test_previous_outbox_keeps_attempt_and_receipt(self):
        self.lose()
        with closing(sqlite3.connect(self.file)) as db:
            db.execute("ALTER TABLE requests DROP COLUMN delivery_sha256")
        self.assertEqual(self.deliver(lambda *args: self.recorded, register=self.fail), self.initial)
        self.assertEqual(self.steps, ["submit_delivery", "get_outcome"])
        with closing(sqlite3.connect(self.file)) as db:
            db.execute("ALTER TABLE requests DROP COLUMN delivery_sha256")
        self.assertEqual(self.deliver(self.fail, register=self.fail), self.initial)
        self.assertEqual(self.box.reference(**self.who, delivery_id=self.uid).delivery_sha256, self.digest)

    def test_upgrade_rolls_back_if_receipt_disagrees(self):
        self.deliver(lambda *args: self.initial)
        with closing(sqlite3.connect(self.file)) as db, db:
            db.execute("ALTER TABLE requests DROP COLUMN delivery_sha256")
            db.execute("UPDATE requests SET original=?", (json.dumps(dict(self.body, text="Distinto")),))
        with self.assertRaises(ValueError):
            self.deliver(self.fail, register=self.fail)
        with closing(sqlite3.connect(self.file)) as db:
            self.assertNotIn("delivery_sha256", [col[1] for col in db.execute("PRAGMA table_info(requests)")])

    def test_upgrade_multiple_rows_rolls_back_and_is_repeatable(self):
        agent, session = self.who["agent_id"], self.who["session_id"]
        # La entrega preparada en setUp no salió. Solo las otras tres tienen recibo.
        bodies = [dict(self.body, delivery_id=f"entrega-{n}", text=f"Aporte {n}") for n in range(1, 4)]
        receipts = {}
        for body in bodies:
            uid = self.box.stage(agent_id=agent, delivery=body)
            reply = dict(self.initial, delivery_id=uid, receipt_id=f"recibo-{uid}",
                         delivery_sha256=delivery_digest(body))
            self.assertEqual(self.box.deliver(agent_id=agent, session_id=session, delivery_id=uid,
                                              authorized=lambda op: True, register=self.announcements.append,
                                              dispatch=lambda op, data, reply=reply: reply), reply)
            receipts[uid] = reply
        last_digest = delivery_digest(bodies[-1])
        with closing(sqlite3.connect(self.file)) as db, db:
            db.execute("ALTER TABLE requests DROP COLUMN delivery_sha256")
            db.execute("UPDATE requests SET receipt=replace(receipt, ?, ?) WHERE delivery_id=?",
                       (last_digest, "0" * 64, bodies[-1]["delivery_id"]))

        def snapshot():
            with closing(sqlite3.connect(self.file)) as db:
                columns = [row[1] for row in db.execute("PRAGMA table_info(requests)")]
                rows = db.execute("SELECT * FROM requests ORDER BY rowid").fetchall()
            return columns, rows

        legacy_columns, legacy_rows = snapshot()
        self.assertEqual(len(legacy_rows), 4)
        with self.assertRaises(ValueError):
            Outbox(self.file).pending(agent_id=agent, session_id=session)
        self.assertEqual(snapshot(), (legacy_columns, legacy_rows))
        scope = DeliveryRef.from_delivery(agent, self.body).scope
        with self.assertRaises(ValueError):
            Outbox(self.file).awaiting_ack(scope=scope, session_id="otra", authorized=lambda op: True)
        self.assertEqual(snapshot(), (legacy_columns, legacy_rows))

        with closing(sqlite3.connect(self.file)) as db, db:
            db.execute("UPDATE requests SET receipt=replace(receipt, ?, ?) WHERE delivery_id=?",
                       ("0" * 64, last_digest, bodies[-1]["delivery_id"]))
        corrected_columns, corrected_rows = snapshot()
        self.assertEqual(corrected_columns, legacy_columns)
        self.assertEqual(corrected_rows[:-1], legacy_rows[:-1])
        self.assertNotEqual(corrected_rows[-1], legacy_rows[-1])

        self.assertEqual(Outbox(self.file).pending(**self.who), [self.uid])
        migrated_columns, migrated_rows = snapshot()
        self.assertEqual(migrated_columns, corrected_columns + ["delivery_sha256"])
        self.assertEqual([row[:-1] for row in migrated_rows], corrected_rows)
        self.assertEqual([row[-1] for row in migrated_rows],
                         [delivery_digest(body) for body in [self.body, *bodies]])

        self.assertEqual(Outbox(self.file).pending(**self.who), [self.uid])
        self.assertEqual(snapshot(), (migrated_columns, migrated_rows))

        box = Outbox(self.file)
        self.assertEqual(box.reference(**self.who, delivery_id=self.uid), DeliveryRef.from_delivery(agent, self.body))
        with self.assertRaises(PermissionError):
            box.local_receipt(scope=scope, session_id=session, delivery_id=self.uid)
        for body in bodies:
            uid = body["delivery_id"]
            ref = box.reference(agent_id=agent, session_id=session, delivery_id=uid)
            self.assertEqual(ref, DeliveryRef.from_delivery(agent, body))
            self.assertEqual(box.local_receipt(scope=ref.scope, session_id=session, delivery_id=uid),
                             receipts[uid])

    def test_changed_original_cannot_be_announced(self):
        with closing(sqlite3.connect(self.file)) as db, db:
            db.execute("UPDATE requests SET original=?", (json.dumps(dict(self.body, run_id="otra")),))
        with self.assertRaises(ValueError):
            self.deliver(self.fail, register=self.fail)

    def lose(self):
        def drop(op, data):
            data["text"] = "Cambio local después del corte"
            raise ConnectionError()
        with self.assertRaises(ConnectionError):
            self.deliver(drop)
        self.assertEqual(self.box.pending(**self.who), [self.uid])

    def test_private_reference_uses_the_saved_original(self):
        args = dict(self.who, delivery_id=self.uid)
        scope = DeliveryScope(self.who["agent_id"], self.body["project_id"], self.body["question_id"],
                              self.body["task_id"])
        expected = DeliveryRef(scope, self.uid, self.who["session_id"], self.digest)
        self.body["source_ids"].clear()
        self.body["text"] = "El borrador local cambió"
        self.assertEqual(Outbox(self.file).reference(**args), expected)
        for invalid in (dict(delivery_id="x" * 129), dict(delivery_sha256="x" * 64),
                        dict(session_id=" "), dict(scope=replace(scope, project_id=""))):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                replace(expected, **invalid)
        for key in args:
            with self.subTest(key=key), self.assertRaises(PermissionError):
                self.box.reference(**dict(args, **{key: "otra"}))
        self.assertEqual(self.box.pending(**self.who), [self.uid])

    def test_recover_recorded_after_restart(self):
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.lose()
        for change in (dict(agent_id="otra"), dict(session_id="otra")):
            with self.assertRaises(PermissionError):
                self.box.deliver(**(self.who | change), delivery_id=self.uid, authorized=lambda op: True,
                                 dispatch=self.fail)
        self.assertEqual(self.deliver(lambda *args: self.recorded), self.initial)
        self.assertEqual(self.steps, ["submit_delivery", "get_outcome"])
        self.assertEqual(self.box.pending(**self.who), [])
        self.assertEqual(self.deliver(self.fail), self.initial)

    def test_interrupted_after_valid_reply_before_save(self):
        with patch.object(Outbox, "_save", side_effect=ConnectionError("corte antes de guardar")):
            with self.assertRaises(ConnectionError):
                self.deliver(lambda *_: self.initial)
        self.assertEqual(self.steps, ["submit_delivery"])
        self.assertEqual(self.box.pending(**self.who), [self.uid])
        original = self.file.read_bytes()
        ref = self.box.reference(**self.who, delivery_id=self.uid)
        calls = []

        def fail_query(op, data):
            calls.append((op, data))
            raise ConnectionError("consulta fallida")

        box = Outbox(self.file)
        args = dict(agent_id=self.who["agent_id"], session_id=self.who["session_id"], delivery_id=self.uid,
                    authorized=lambda op: op == "get_outcome", dispatch=fail_query)
        with self.assertRaises(ConnectionError):
            box.deliver(**args)
        expected_query = ("get_outcome", dict(delivery_id=self.uid, session_id=self.who["session_id"]))
        self.assertEqual(calls, [expected_query])
        self.assertEqual(self.file.read_bytes(), original)
        self.assertEqual(box.reference(**self.who, delivery_id=self.uid), ref)
        self.assertEqual(box.pending(**self.who), [self.uid])

        calls.clear()

        def recover(op, data):
            calls.append((op, data))
            return self.initial

        result = box.deliver(**(args | dict(dispatch=recover)))
        self.assertEqual(result, self.initial)
        self.assertEqual(calls, [expected_query])
        self.assertEqual(self.steps, ["submit_delivery"])
        self.assertEqual(box.pending(**self.who), [])

    def test_process_stops_before_receipt_commit(self):
        owner = dict(self.who, delivery_id=self.uid)
        ref = self.box.reference(**owner)
        child = get_context("spawn").Process(target=stop_during_save, args=(self.file, owner, self.initial))
        child.start()
        try:
            child.join(10)
            self.assertEqual(child.exitcode, 75)
        finally:
            if child.is_alive():
                child.kill()
                child.join(5)
            child.close()

        box = Outbox(self.file)
        self.assertEqual(box.reference(**owner), ref)
        self.assertEqual(box.pending(**self.who), [self.uid])
        with self.assertRaises(OutcomeUnavailable):
            box.local_receipt(scope=ref.scope, session_id=ref.session_id, delivery_id=self.uid)
        self.assertEqual(self.deliver(lambda *_: self.initial, authorized=lambda op: op == "get_outcome"),
                         self.initial)
        self.assertEqual(self.steps, ["get_outcome"])
        self.assertFalse(self.announcements)
        self.assertEqual(box.pending(**self.who), [])
        self.assertEqual(box.local_receipt(scope=ref.scope, session_id=ref.session_id,
                                           delivery_id=self.uid), self.initial)

    def test_local_receipt_does_not_recover_or_acknowledge(self):
        ref = self.box.reference(**self.who, delivery_id=self.uid)
        lookup = dict(scope=ref.scope, session_id=ref.session_id, delivery_id=self.uid)
        with self.assertRaises(PermissionError):
            self.box.local_receipt(**lookup)  # Aún no se intentó O09.
        self.lose()
        before = self.file.read_bytes()
        with self.assertRaises(OutcomeUnavailable):
            Outbox(self.file).local_receipt(**lookup)
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(self.deliver(lambda *_: self.recorded), self.initial)
        saved = self.file.read_bytes()
        self.file.chmod(0o400)
        self.assertEqual(Outbox(self.file).local_receipt(**lookup), self.initial)
        self.assertEqual(self.file.read_bytes(), saved)
        self.file.chmod(0o640)
        with self.assertRaises(PermissionError):
            self.box.local_receipt(**lookup)
        self.file.chmod(0o600)
        access = dict(scope=ref.scope, session_id="otra", authorized=lambda op: op == "get_outcome")
        self.assertEqual(self.box.awaiting_ack(**access), [self.uid])
        with self.assertRaises(PermissionError):
            self.box.acknowledge(**dict(access, authorized=lambda op: False), delivery_id=self.uid,
                                 confirm=self.fail)
        self.assertEqual(self.steps, ["submit_delivery", "get_outcome"])

    def test_local_receipt_requires_original_scope_and_intact_delivery(self):
        ref = self.box.reference(**self.who, delivery_id=self.uid)
        lookup = dict(scope=ref.scope, session_id=ref.session_id, delivery_id=self.uid)
        self.deliver(lambda *_: self.initial)
        for field in ("agent_id", "project_id", "question_id", "task_id"):
            other = replace(ref.scope, **{field: "otro"})
            with self.subTest(field=field), self.assertRaises(PermissionError):
                self.box.local_receipt(**dict(lookup, scope=other))
        for field in ("session_id", "delivery_id"):
            with self.subTest(field=field), self.assertRaises(PermissionError):
                self.box.local_receipt(**dict(lookup, **{field: "otro"}))
        for body, receipt in (({}, dict(delivery_sha256="0" * 64)), ({}, dict(task_version="otra")),
                              ({}, dict(received_at=None)), (dict(source_ids=["otra"]), {})):
            with self.subTest(change=body or receipt):
                with closing(sqlite3.connect(self.file)) as db, db:
                    db.execute("UPDATE requests SET original=?, receipt=?",
                               (json.dumps(self.body | body), json.dumps(self.initial | receipt)))
                before = self.file.read_bytes()
                with self.assertRaises(ValueError):
                    Outbox(self.file).local_receipt(**lookup)
                self.assertEqual(self.file.read_bytes(), before)

    def test_local_receipt_does_not_upgrade_previous_outbox(self):
        ref = self.box.reference(**self.who, delivery_id=self.uid)
        lookup = dict(scope=ref.scope, session_id=ref.session_id, delivery_id=self.uid)
        self.deliver(lambda *_: self.initial)
        with closing(sqlite3.connect(self.file)) as db:
            db.execute("ALTER TABLE requests DROP COLUMN delivery_sha256")
        before = self.file.read_bytes()
        self.assertEqual(Outbox(self.file).local_receipt(**lookup), self.initial)
        self.assertEqual(self.file.read_bytes(), before)
        with closing(sqlite3.connect(self.file)) as db, db:
            db.execute("UPDATE requests SET original=?", (json.dumps(dict(self.body, text="Otro")),))
        with self.assertRaises(ValueError):
            self.box.local_receipt(**lookup)

    def test_find_attempts_after_accreditation(self):
        ref = self.box.reference(**self.who, delivery_id=self.uid)
        current = dict(scope=ref.scope, session_id="nueva", authorized=lambda op: op == "get_outcome")
        self.assertEqual(self.box.awaiting_outcome(**current), [])  # Solo preparado.
        self.lose()
        for field in ("project_id", "question_id", "task_id", "agent_id"):
            other = replace(ref.scope, **{field: "otro"})
            with self.subTest(field=field):
                self.assertEqual(self.box.awaiting_outcome(**dict(current, scope=other)), [])
                with self.assertRaises(PermissionError):
                    self.box.recover(**dict(current, scope=other), delivery_id=self.uid,
                                     agent_id=ref.scope.agent_id, dispatch=self.fail)
        self.assertEqual(self.box.awaiting_outcome(**dict(current, session_id=ref.session_id)), [])
        with self.assertRaises(PermissionError):
            self.box.awaiting_outcome(**dict(current, authorized=lambda op: False))
        self.assertEqual(Outbox(self.file).awaiting_outcome(**current), [self.uid])
        with self.assertRaises(PermissionError):
            self.box.recover(**dict(current, authorized=lambda op: False), delivery_id=self.uid,
                             agent_id=ref.scope.agent_id, dispatch=self.fail)
        result = self.box.recover(**current, agent_id=ref.scope.agent_id, delivery_id=self.uid,
                                  dispatch=lambda op, data: self.recorded)
        self.assertEqual(result, self.initial)
        self.assertEqual(Outbox(self.file).awaiting_outcome(**current), [])

    def test_query_after_restart_uses_new_session_and_original_receipt(self):
        self.lose()
        scope = DeliveryRef.from_delivery(self.who["agent_id"], self.body).scope

        def allowed(op):
            return op == "get_outcome"

        def find(current=scope):
            return OutcomeQuery.find([Outbox(self.file)], scope=current, session_id="nueva", authorized=allowed)

        self.assertIsNone(find(replace(scope, agent_id="otra")))
        query = find()
        with self.assertRaises(PermissionError):
            query.recover(authorized=lambda op: False, dispatch=self.fail)

        def consult(op, data):
            self.steps.append(op)
            self.assertEqual(data, dict(session_id="nueva", delivery_id=self.uid))
            return self.recorded

        self.assertEqual(query.recover(authorized=allowed, dispatch=consult), self.initial)
        self.assertIsNone(find())
        # Una selección simultánea ya resuelta tampoco vuelve a consultar.
        with self.assertRaises(ValueError):
            query.recover(authorized=allowed, dispatch=self.fail)
        self.assertEqual(self.deliver(self.fail), self.initial)
        self.assertEqual(self.steps, ["submit_delivery", "get_outcome"])

    def test_ack_after_restart(self):
        ref = self.box.reference(**self.who, delivery_id=self.uid)
        access = dict(scope=ref.scope, session_id="nueva", authorized=lambda op: op == "get_outcome")
        self.deliver(lambda *_: self.initial)
        child = get_context("spawn").Process(target=stop_during_ack, args=(self.file, ref.scope, self.uid))
        child.start()
        child.join(10)
        self.assertEqual(child.exitcode, 74)
        child.close()
        box = Outbox(self.file)
        query = OutcomeQuery.find([box], **access, include_saved=True)
        self.assertTrue(query.saved)
        self.assertEqual(query.attempt, ref)
        self.assertEqual(box.awaiting_ack(**access), [self.uid])
        other = box.stage(agent_id=ref.scope.agent_id, delivery=dict(self.body, delivery_id="otra"))
        with self.assertRaises(ConnectionError):
            box.deliver(**self.who, delivery_id=other, authorized=lambda op: True, register=self.announcements.append,
                        dispatch=unittest.mock.Mock(side_effect=ConnectionError))
        self.assertIsNone(OutcomeQuery.find([box], **access, include_saved=True))
        self.assertEqual(OutcomeQuery.find([box], **access).attempt.delivery_id, other)
        for invalid in (None, dict(delivery_id=other, receipt_id=self.initial["receipt_id"])):
            with self.assertRaises(ValueError):
                box.acknowledge(**access, delivery_id=self.uid, confirm=lambda _: invalid)
        self.assertEqual(box.awaiting_ack(**access), [self.uid])

        def confirm(receipt):
            self.assertEqual(receipt, self.initial)
            return dict(delivery_id=self.uid, receipt_id=receipt["receipt_id"])

        box.acknowledge(**access, delivery_id=self.uid, attempt=ref, confirm=confirm)
        Outbox(self.file).acknowledge(**access, delivery_id=self.uid, confirm=self.fail)
        self.assertEqual(box.awaiting_ack(**access), [])
        self.assertEqual(box.awaiting_outcome(**access), [other])
        self.assertEqual(self.deliver(self.fail), self.initial)

    def test_concurrent_ack_is_single_and_preserves_other_pending(self):
        self.deliver(lambda *_: self.initial)
        ref = self.box.reference(**self.who, delivery_id=self.uid)
        access = dict(scope=ref.scope, session_id="nueva", authorized=lambda op: op == "get_outcome")
        other_body = dict(self.body, delivery_id="otra")
        other = self.box.stage(agent_id=ref.scope.agent_id, delivery=other_body)
        other_reply = dict(self.initial, delivery_id=other, receipt_id="recibo-otra",
                           delivery_sha256=delivery_digest(other_body))
        self.box.deliver(**self.who, delivery_id=other, authorized=lambda op: True,
                         register=self.announcements.append, dispatch=lambda op, data: other_reply)
        self.assertEqual(self.box.awaiting_ack(**access), [self.uid, other])

        ctx = get_context("spawn")
        calls = ctx.Value("i", 0)
        ready = ctx.Barrier(2)
        children = [ctx.Process(target=acknowledge_in_child,
                                args=(self.file, ref.scope, self.uid, calls, ready)) for _ in range(2)]
        try:
            for child in children:
                child.start()
            for child in children:
                child.join(10)
                self.assertEqual(child.exitcode, 0)
        finally:
            for child in children:
                if child.is_alive():
                    child.kill()
                    child.join(5)
                child.close()
        self.assertEqual(calls.value, 1)

        box = Outbox(self.file)
        self.assertEqual(box.awaiting_ack(**access), [other])
        self.assertEqual(box.awaiting_outcome(**access), [])
        before = self.file.read_bytes()
        self.assertEqual(box.local_receipt(scope=ref.scope, session_id=ref.session_id,
                                           delivery_id=self.uid), self.initial)
        self.assertEqual(box.awaiting_ack(**access), [other])
        self.assertEqual(box.awaiting_outcome(**access), [])
        self.assertEqual(self.file.read_bytes(), before)
        with closing(sqlite3.connect(self.file)) as db:
            rows = dict(db.execute("SELECT delivery_id, acknowledged FROM requests"))
        self.assertEqual(rows, {self.uid: 1, other: 0})

    def test_ack_queries_do_not_upgrade_previous_outbox(self):
        self.deliver(lambda *_: self.initial)
        ref = self.box.reference(**self.who, delivery_id=self.uid)
        lookup = dict(scope=ref.scope, session_id=ref.session_id, delivery_id=self.uid)
        access = dict(scope=ref.scope, session_id="nueva", authorized=lambda op: op == "get_outcome")
        with closing(sqlite3.connect(self.file)) as db:
            db.execute("ALTER TABLE requests DROP COLUMN delivery_sha256")
        before = self.file.read_bytes()
        box = Outbox(self.file)
        self.assertEqual(box.awaiting_ack(**access), [self.uid])
        self.assertEqual(box.awaiting_outcome(**access), [])
        self.assertEqual(box.local_receipt(**lookup), self.initial)
        self.assertEqual(self.file.read_bytes(), before)

    def test_ack_rechecks_receipt_and_permission(self):
        self.deliver(lambda *_: self.initial)
        ref = self.box.reference(**self.who, delivery_id=self.uid)
        access = dict(scope=ref.scope, session_id="nueva", authorized=lambda op: op == "get_outcome")
        self.assertEqual(self.box.awaiting_ack(**dict(access, session_id=ref.session_id)), [])
        for field in ("agent_id", "project_id", "question_id", "task_id"):
            foreign = dict(access, scope=replace(ref.scope, **{field: "otro"}))
            self.assertEqual(self.box.awaiting_ack(**foreign), [])
            with self.assertRaises(PermissionError):
                self.box.acknowledge(**foreign, delivery_id=self.uid, confirm=self.fail)
        denied = dict(access, authorized=lambda _: False)
        with self.assertRaises(PermissionError):
            self.box.awaiting_ack(**denied)
        with self.assertRaises(PermissionError):
            self.box.acknowledge(**denied, delivery_id=self.uid, confirm=self.fail)
        with self.assertRaises(PermissionError):
            self.box.acknowledge(**access, delivery_id=self.uid, confirm=self.fail,
                                 attempt=replace(ref, delivery_sha256="0" * 64))
        with closing(sqlite3.connect(self.file)) as db, db:
            db.execute("UPDATE requests SET receipt=replace(receipt, ?, ?)", (self.digest, "0" * 64))
        with self.assertRaises(ValueError):
            self.box.acknowledge(**access, delivery_id=self.uid, confirm=self.fail)
        self.assertEqual(self.box.awaiting_ack(**access), [self.uid])

    def test_ack_legacy_receipt(self):
        self.deliver(lambda *_: self.initial)
        ref = self.box.reference(**self.who, delivery_id=self.uid)
        access = dict(scope=ref.scope, session_id="nueva", authorized=lambda op: op == "get_outcome")
        with closing(sqlite3.connect(self.file)) as db:
            db.execute("ALTER TABLE requests DROP COLUMN acknowledged")
        before = self.file.read_bytes()
        self.assertEqual(self.box.awaiting_ack(**access), [self.uid])
        with self.assertRaises(ConnectionError):
            self.box.acknowledge(**access, delivery_id=self.uid, confirm=unittest.mock.Mock(side_effect=ConnectionError))
        self.assertEqual(self.file.read_bytes(), before)
        self.box.acknowledge(**access, delivery_id=self.uid,
                             confirm=lambda r: dict(delivery_id=r["delivery_id"], receipt_id=r["receipt_id"]))
        self.assertEqual(Outbox(self.file).awaiting_ack(**access), [])
        self.assertEqual(self.deliver(self.fail), self.initial)

    def test_query_does_not_substitute_an_attempt_during_admission(self):
        scope = DeliveryRef.from_delivery(self.who["agent_id"], self.body).scope
        access = dict(scope=scope, session_id="nueva", authorized=lambda op: True)
        other = Outbox.create(self.file.with_name("otra.db"))
        boxes = [other, self.box]
        self.assertIsNone(OutcomeQuery.find(boxes, **access))
        self.lose()
        query = OutcomeQuery.find(boxes, **access)
        uid = other.stage(agent_id=scope.agent_id, delivery=dict(self.body, delivery_id="otra"))

        def disconnect(op, data):
            raise ConnectionError()

        with self.assertRaises(ConnectionError):
            other.deliver(**self.who, delivery_id=uid, authorized=lambda op: True, dispatch=disconnect,
                          register=self.announcements.append)
        self.assertIsNone(OutcomeQuery.find(boxes, **access))
        db = sqlite3.connect(self.file)
        self.addCleanup(db.close)
        with db:
            db.execute("UPDATE requests SET attempted=2")
        with self.assertRaises(PermissionError):
            query.recover(authorized=lambda op: True, dispatch=self.fail)
        replacement = dict(self.body, text="Otra cifra")
        with db:
            db.execute("UPDATE requests SET attempted=1, original=?", (json.dumps(replacement),))
        with self.assertRaises(ValueError):
            query.recover(authorized=lambda op: True, dispatch=self.fail)
        # Incluso otra fila coherente con la misma clave no es el intento seleccionado.
        with db:
            db.execute("UPDATE requests SET delivery_sha256=?", (delivery_digest(replacement),))
        with self.assertRaisesRegex(ValueError, "intento seleccionado"):
            query.recover(authorized=lambda op: True, dispatch=self.fail)
        self.assertEqual(self.box.pending(**self.who), [self.uid])
        self.assertEqual(other.pending(**self.who), [uid])

    def test_find_with_saved_and_unsaved_in_two_boxes(self):
        self.assertEqual(self.deliver(lambda *_: self.initial), self.initial)
        saved_ref = self.box.reference(**self.who, delivery_id=self.uid)
        other = Outbox.create(self.file.with_name("otra.db"))
        body = dict(self.body, delivery_id="sin-recibo")
        uid = other.stage(agent_id=saved_ref.scope.agent_id, delivery=body)

        def disconnect(op, data):
            self.assertEqual(op, "submit_delivery")
            raise ConnectionError()

        with self.assertRaises(ConnectionError):
            other.deliver(**self.who, delivery_id=uid, authorized=lambda op: True,
                          register=lambda ref: None, dispatch=disconnect)
        unsaved_ref = other.reference(**self.who, delivery_id=uid)
        self.assertEqual(unsaved_ref.scope, saved_ref.scope)
        with self.assertRaises(OutcomeUnavailable):
            other.local_receipt(scope=unsaved_ref.scope, session_id=unsaved_ref.session_id,
                                delivery_id=uid)

        access = dict(scope=saved_ref.scope, session_id="nueva",
                      authorized=lambda op: op == "get_outcome")
        before = (self.file.read_bytes(), other.path.read_bytes())
        for boxes in ([self.box, other], [other, self.box]):
            with self.subTest(boxes=[box.path.name for box in boxes]):
                selected = OutcomeQuery.find(boxes, **access, include_saved=False)
                self.assertIsNotNone(selected)
                self.assertEqual((selected.box.path, selected.attempt, selected.saved),
                                 (other.path, unsaved_ref, False))
                self.assertIsNone(OutcomeQuery.find(boxes, **access, include_saved=True))
                self.assertEqual((self.file.read_bytes(), other.path.read_bytes()), before)
        self.assertEqual(self.box.awaiting_ack(**access), [self.uid])
        self.assertEqual(other.awaiting_outcome(**access), [uid])

    def test_same_question_in_two_projects(self):
        self.lose()
        agent = self.who["agent_id"]
        other = dict(self.body, project_id="02", delivery_id="otra-entrega")
        uid = self.box.stage(agent_id=agent, delivery=other)

        def interrupt(operation, data):
            self.assertEqual((operation, data), ("submit_delivery", other))
            raise ConnectionError()

        with self.assertRaises(ConnectionError):
            self.box.deliver(**self.who, delivery_id=uid, register=self.announcements.append,
                             authorized=lambda op: True, dispatch=interrupt)
        first, second = self.announcements
        self.assertEqual(replace(first.scope, project_id="02"), second.scope)

        def access(ref):
            return dict(scope=ref.scope, session_id="nueva-" + ref.scope.project_id,
                        authorized=lambda op: op == "get_outcome")

        box = Outbox(self.file)
        for own, foreign in ((first, second), (second, first)):
            self.assertEqual(box.awaiting_outcome(**access(own)), [own.delivery_id])
            with self.assertRaises(PermissionError):
                box.recover(**access(own), agent_id=agent, delivery_id=foreign.delivery_id, dispatch=self.fail)
        wrong = dict(self.recorded, delivery_sha256=delivery_digest(dict(self.body, project_id="02")))
        with self.assertRaises(ValueError):
            box.recover(**access(first), agent_id=agent, delivery_id=self.uid, dispatch=lambda *_: wrong)
        self.assertEqual(box.pending(**self.who), [self.uid, uid])
        saved = box.recover(**access(first), agent_id=agent, delivery_id=self.uid, dispatch=lambda *_: self.recorded)
        self.assertEqual(saved, self.initial)
        box = Outbox(self.file)
        self.assertFalse(box.awaiting_outcome(**access(first)))
        self.assertEqual(box.awaiting_outcome(**access(second)), [uid])
        self.assertIsNone(box.recover(**access(second), agent_id=agent, delivery_id=uid,
                                      dispatch=lambda *_: dict(delivery_id=uid, reception="pending")))
        self.assertEqual(box.pending(**self.who), [uid])
        self.assertEqual(box.reference(**self.who, delivery_id=uid), second)

    def test_no_query_for_inconsistent_original(self):
        self.lose()
        db = sqlite3.connect(self.file)
        self.addCleanup(db.close)
        for field in ("session_id", "delivery_id"):
            with db:
                db.execute(f"UPDATE requests SET {field}=?", ("distinto",))
            with self.assertRaises(ValueError):
                self.box.recover(agent_id=self.who["agent_id"], session_id="nueva", authorized=lambda op: True,
                                 delivery_id="distinto" if field == "delivery_id" else self.uid, dispatch=self.fail)
            with db:
                db.execute(f"UPDATE requests SET {field}=?", (self.body[field],))

    def test_recover_from_new_session_only_consults_original(self):
        args = dict(self.who, session_id="nueva", delivery_id=self.uid, authorized=lambda op: True)
        with self.assertRaises(PermissionError):
            self.box.recover(**args, dispatch=self.fail)
        self.lose()
        for change in (dict(agent_id="ajena"), dict(session_id=self.who["session_id"]),
                       dict(authorized=lambda op: False)):
            with self.assertRaises(PermissionError):
                self.box.recover(**(args | change), dispatch=self.fail)

        def consult(reply):
            def dispatch(op, body):
                self.assertEqual(op, "get_outcome")
                self.assertEqual(body, dict(session_id="nueva", delivery_id=self.uid))
                return reply
            return Outbox(self.file).recover(**args, dispatch=dispatch)

        for change in (dict(session_id="nueva"), dict(agent_id="ajena"), dict(delivery_sha256="otra"),
                       dict(delivery_id="otra"), dict(task_version="otra"), dict(task_id="otra"),
                       dict(project_id="otro"), dict(question_id="otra"), dict(error={}), dict(result={})):
            with self.assertRaises(ValueError):
                consult(self.recorded | change)
        self.assertEqual(self.box.pending(**self.who), [self.uid])
        self.assertEqual(consult(self.recorded), self.initial)
        with self.assertRaises(ValueError):
            consult(dict(self.recorded, receipt_id="otro"))
        with self.assertRaises(PermissionError):
            self.box.recover(**dict(args, authorized=lambda op: False), dispatch=self.fail)
        self.assertEqual(self.deliver(self.fail), self.initial)

    def test_consultation_never_resends_or_replaces_the_original(self):
        self.lose()
        original = self.file.read_bytes()
        pending = dict(delivery_id=self.uid, reception="pending")
        args = dict(self.who, session_id="nueva", delivery_id=self.uid, authorized=lambda op: True)
        steps = []

        def consult(reply):
            def dispatch(op, data):
                steps.append(op)
                self.assertEqual(data, dict(session_id="nueva", delivery_id=self.uid))
                return reply
            return Outbox(self.file).recover(**args, dispatch=dispatch)

        for reply, failure in ((None, OutcomeUnavailable), ({}, OutcomeUnavailable),
                               ({"error": {"code": "outcome_unavailable"}}, OutcomeUnavailable),
                               ({"error": {"code": "permission_denied"}}, PermissionError),
                               (dict(pending, delivery_id="otra"), ValueError), (dict(pending, late=False), ValueError)):
            with self.assertRaises(failure):
                consult(reply)
            self.assertEqual(self.file.read_bytes(), original)
        self.assertIsNone(consult(pending))
        self.assertEqual(self.file.read_bytes(), original)
        self.assertEqual(consult(self.recorded), self.initial)
        saved = self.file.read_bytes()
        with self.assertRaises(ValueError):
            consult(pending)
        self.assertEqual(consult(self.recorded), self.initial)
        self.assertEqual(self.file.read_bytes(), saved)
        self.assertEqual(steps, ["get_outcome"] * 10)

    def test_recover_without_objection(self):
        body = dict(self.body, delivery_id="sin-objecion")
        body.pop("objection_id")
        uid = self.box.stage(agent_id=self.who["agent_id"], delivery=body)
        reply = dict(self.recorded, delivery_id=uid, delivery_sha256=delivery_digest(body))
        reply.pop("objection_id")
        self.box.deliver(**self.who, delivery_id=uid, authorized=lambda op: True,
                         register=self.announcements.append, dispatch=lambda op, data: reply)

        def recover(value):
            return Outbox(self.file).recover(
                agent_id=self.who["agent_id"], session_id="nueva", delivery_id=uid,
                authorized=lambda op: True, dispatch=lambda op, data: dict(reply, objection_id=value))

        self.assertNotIn("objection_id", recover(None))
        with self.assertRaises(ValueError):
            recover("ajena")

    def test_only_pending_reception_allows_repeat(self):
        self.lose()
        for response in [None, {}, {"reception": "pending", "delivery_id": "other"},
                         {"error": "outcome_unavailable"}, {"review": "pending"},
                         dict(self.recorded, session_id="other"), dict(self.recorded, target_version="V4"),
                         self.cases["O10-recorded"].expected["result"],
                         dict(self.recorded, delivery_sha256=delivery_digest(dict(self.body, text="Distinto"))),
                         dict(self.recorded, reception="pending")]:
            with self.assertRaises(ValueError):
                self.deliver(lambda *args: response)
        self.assertEqual(self.steps.count("submit_delivery"), 1)
        pending = self.cases["O10-pending"].expected["result"]
        with self.assertRaises(PermissionError):
            self.deliver(lambda *args: pending, authorized=lambda op: op == "get_outcome")
        self.assertEqual(self.steps.count("submit_delivery"), 1)
        retry = dict(self.cases["O09-retry"].expected["result"], delivery_sha256=self.digest)
        def send(op, body):
            return pending if op == "get_outcome" else retry
        self.assertEqual(self.deliver(send), retry)
        self.assertEqual(self.steps[-2:], ["get_outcome", "submit_delivery"])

    def test_interleaves_prepared_unanswered_and_unacknowledged(self):
        scope = DeliveryRef.from_delivery(self.who["agent_id"], self.body).scope
        agent, session = self.who["agent_id"], self.who["session_id"]

        def lookup(uid):
            return dict(scope=scope, session_id=session, delivery_id=uid)

        def reopen(expected_pending, expected_outcome, expected_ack):
            box = Outbox(self.file)
            access = dict(scope=scope, session_id="nueva", authorized=lambda op: op == "get_outcome")
            self.assertEqual(box.pending(agent_id=agent, session_id=session), expected_pending)
            self.assertEqual(box.awaiting_outcome(**access), expected_outcome)
            self.assertEqual(box.awaiting_ack(**access), expected_ack)

        reopen([self.uid], [], [])
        with self.assertRaises(PermissionError):
            Outbox(self.file).local_receipt(**lookup(self.uid))

        second = Outbox(self.file).stage(agent_id=agent, delivery=dict(self.body, delivery_id="segunda"))
        reopen([self.uid, second], [], [])
        with self.assertRaises(PermissionError):
            Outbox(self.file).local_receipt(**lookup(second))

        announcements = []

        def disconnect(op, data):
            self.assertEqual(op, "submit_delivery")
            raise ConnectionError("sin respuesta")

        with self.assertRaises(ConnectionError):
            Outbox(self.file).deliver(
                agent_id=agent, session_id=session, delivery_id=second, authorized=lambda op: True,
                register=announcements.append, dispatch=disconnect)
        self.assertEqual(announcements, [Outbox(self.file).reference(
            agent_id=agent, session_id=session, delivery_id=second)])
        reopen([self.uid, second], [second], [])
        with self.assertRaises(PermissionError):
            Outbox(self.file).local_receipt(**lookup(self.uid))
        with self.assertRaises(OutcomeUnavailable):
            Outbox(self.file).local_receipt(**lookup(second))

        self.assertEqual(self.deliver(lambda *_: self.initial), self.initial)
        reopen([second], [second], [self.uid])
        self.assertEqual(Outbox(self.file).local_receipt(**lookup(self.uid)), self.initial)
        with self.assertRaises(OutcomeUnavailable):
            Outbox(self.file).local_receipt(**lookup(second))

        third = Outbox(self.file).stage(agent_id=agent, delivery=dict(self.body, delivery_id="tercera"))
        reopen([second, third], [second], [self.uid])
        self.assertEqual(Outbox(self.file).local_receipt(**lookup(self.uid)), self.initial)
        with self.assertRaises(OutcomeUnavailable):
            Outbox(self.file).local_receipt(**lookup(second))
        with self.assertRaises(PermissionError):
            Outbox(self.file).local_receipt(**lookup(third))
        reopen([second, third], [second], [self.uid])

    def test_exact_body_replay_and_authorization(self):
        stage = lambda data: self.box.stage(agent_id=self.who["agent_id"], delivery=data)
        self.assertEqual(stage(dict(reversed(self.body.items()))), self.uid)
        for changes in (dict(text="Corrección"), dict(debug="Una conversación privada"),
                        dict(task_version="t2"), dict(source_ids=None), dict(source_ids=["otra"]), dict(run_id="otra")):
            with self.assertRaises(ValueError):
                stage(self.body | changes)
        with self.assertRaises(PermissionError):
            self.deliver(self.fail, authorized=lambda op: False)
        self.assertEqual(self.steps, [])
        self.assertEqual(self.deliver(lambda *args: self.initial), self.initial)
        self.assertEqual(self.steps, ["submit_delivery"])

    def test_concurrent_first_attempt(self):
        with ThreadPoolExecutor(max_workers=4) as workers:
            receipts = list(workers.map(lambda n: self.deliver(lambda *args: self.initial), range(4)))
        self.assertEqual(receipts, [self.initial] * 4)
        self.assertEqual(self.steps, ["submit_delivery"])
        self.assertEqual(self.announcements, [DeliveryRef.from_delivery(self.who["agent_id"], self.body)])

    def test_concurrent_recovery(self):
        self.lose()
        with ThreadPoolExecutor(max_workers=4) as workers:
            receipts = list(workers.map(lambda n: self.deliver(lambda *args: self.recorded), range(4)))
        self.assertEqual(receipts, [self.initial] * 4)
        self.assertEqual(self.steps, ["submit_delivery", "get_outcome"])


class OutboxRecoveryByIdTests(unittest.TestCase):
    """T029. recover_outbox por identificador tras cortes de lectura, depósito y acuse."""

    # Reutilizar el montaje sin heredar ni repetir las pruebas de RecoveryTests.
    deliver = RecoveryTests.deliver

    def setUp(self):
        RecoveryTests.setUp(self)
        # Leer desde otra conexión dentro del primer transporte, antes del corte.
        def interrupt(op, data):
            self.assertEqual(op, "submit_delivery")
            with closing(sqlite3.connect(self.file.as_uri() + "?mode=ro", uri=True)) as db:
                original, attempted, receipt = db.execute(
                    "SELECT original, attempted, receipt FROM requests WHERE delivery_id=?", (self.uid,)).fetchone()
            self.assertEqual((json.loads(original), attempted, receipt), (self.body, 1, None))
            self.assertTrue(data["run_id"] and data["reservation_id"])
            raise ConnectionError()

        with self.assertRaises(ConnectionError):
            self.deliver(interrupt)
        self.ref = self.box.reference(**self.who, delivery_id=self.uid)
        self.plain = dict(scope=self.ref.scope, session_id="nueva", authorized=lambda op: op == "get_outcome")
        self.access = dict(self.plain, delivery_id=self.uid)
        self.boxes = [Outbox(self.file)]
        self.queries = []
        self.acks = []
        self.expected_query = ("get_outcome", dict(session_id="nueva", delivery_id=self.uid))

    def consult(self, reply):
        def dispatch(op, data):
            self.queries.append((op, data))
            if isinstance(reply, BaseException):
                raise reply
            return reply
        return dispatch

    def confirm(self, receipt):
        self.acks.append(receipt)
        return dict(delivery_id=self.uid, receipt_id=receipt["receipt_id"])

    def run_child(self, code, reply, cut):
        if cut == "acuse-local":
            target, args = stop_after_server_ack, (self.file, self.ref.scope, self.uid, reply)
        else:
            target, args = stop_during_recovery, (self.file, self.ref.scope, self.uid, reply, cut)
        child = get_context("spawn").Process(target=target, args=args)
        child.start()
        try:
            child.join(10)
            self.assertEqual(child.exitcode, code)
        finally:
            if child.is_alive():
                child.kill()
                child.join(5)
            child.close()

    def assert_guarded(self):
        """Destino y vigencia: nada se consulta, acusa ni escribe fuera del envío autorizado."""
        before = self.file.read_bytes()
        with closing(sqlite3.connect(self.file)) as db:
            stored, = db.execute("SELECT original FROM requests WHERE delivery_id=?", (self.uid,)).fetchone()
        stored = json.loads(stored)
        # Los cortes conservan ambos identificadores originales.
        self.assertEqual((stored["run_id"], stored["reservation_id"]),
                         (self.body["run_id"], self.body["reservation_id"]))
        self.assertEqual(Outbox(self.file).reference(**self.who, delivery_id=self.uid), self.ref)
        for field in ("agent_id", "project_id", "question_id", "task_id"):
            with self.subTest(destino=field):
                foreign = dict(self.access, scope=replace(self.ref.scope, **{field: "otro"}))
                self.assertIsNone(recover_outbox(self.boxes, **foreign, dispatch=never, confirm=never))
        for change in (dict(delivery_id="inexistente"), dict(session_id=self.ref.session_id)):
            with self.subTest(change=change):
                self.assertIsNone(recover_outbox(self.boxes, **(self.access | change), dispatch=never, confirm=never))
        for change in (dict(authorized=lambda op: False), dict(delivery_id=" "),
                       dict(delivery_id="x" * 129), dict(delivery_id=7)):
            with self.subTest(change=change), self.assertRaises(PermissionError):
                recover_outbox(self.boxes, **(self.access | change), dispatch=never, confirm=never)
        self.assertEqual(self.file.read_bytes(), before)

    def assert_recovered(self):
        box = Outbox(self.file)
        self.assertEqual(box.awaiting_outcome(**self.plain), [])
        self.assertEqual(box.awaiting_ack(**self.plain), [])
        self.assertEqual(box.pending(**self.who), [])
        lookup = dict(scope=self.ref.scope, session_id=self.ref.session_id, delivery_id=self.uid)
        self.assertEqual(box.local_receipt(**lookup), self.initial)
        self.assertEqual(box.delivery_run(**lookup), self.body["run_id"])
        self.assert_guarded()
        self.assertIsNone(recover_outbox(self.boxes, **self.access, dispatch=never, confirm=never))
        self.assertIsNone(recover_outbox(self.boxes, **self.plain, dispatch=never, confirm=never))
        self.assertEqual(self.deliver(never), self.initial)
        self.assertEqual(self.steps, ["submit_delivery"])  # O09 nunca se repitió.

    def test_recover_by_id_after_read_cut(self):
        self.assert_guarded()
        before = self.file.read_bytes()
        for reply, failure in ((ConnectionError("corte de lectura"), ConnectionError),
                               ({"error": {"code": "outcome_unavailable"}}, OutcomeUnavailable),
                               (dict(self.recorded, target_version="otra"), ValueError),
                               (dict(self.recorded, project_id="otro"), ValueError)):
            with self.subTest(reply=reply), self.assertRaises(failure):
                recover_outbox(self.boxes, **self.access, dispatch=self.consult(reply), confirm=never)
            self.assertEqual(self.file.read_bytes(), before)
        # Pendiente explícito: no se acusa ni se inventa un recibo.
        pending = dict(delivery_id=self.uid, reception="pending")
        self.assertIsNone(recover_outbox(self.boxes, **self.access, dispatch=self.consult(pending), confirm=never))
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(Outbox(self.file).awaiting_outcome(**self.plain), [self.uid])
        self.assert_guarded()
        self.assertEqual(recover_outbox(self.boxes, **self.access, dispatch=self.consult(self.recorded),
                                        confirm=self.confirm), self.initial)
        self.assertEqual(self.queries, [self.expected_query] * 6)
        self.assertEqual(self.acks, [self.initial])
        self.assert_recovered()

    def test_recover_by_id_after_deposit_cut(self):
        before = self.file.read_bytes()
        with patch.object(Outbox, "_save", side_effect=ConnectionError("corte al depositar")):
            with self.assertRaises(ConnectionError):
                recover_outbox(self.boxes, **self.access, dispatch=self.consult(self.recorded), confirm=never)
        self.assertEqual(self.file.read_bytes(), before)
        self.run_child(76, self.recorded, "deposito")
        box = Outbox(self.file)
        self.assertEqual(box.awaiting_outcome(**self.plain), [self.uid])
        self.assertEqual(box.awaiting_ack(**self.plain), [])
        with self.assertRaises(OutcomeUnavailable):
            box.local_receipt(scope=self.ref.scope, session_id=self.ref.session_id, delivery_id=self.uid)
        self.assert_guarded()
        # Tras el corte solo cabe repetir la consulta O10, nunca el envío.
        self.assertEqual(recover_outbox(self.boxes, **self.access, dispatch=self.consult(self.recorded),
                                        confirm=self.confirm), self.initial)
        self.assertEqual(self.queries, [self.expected_query] * 2)
        self.assertEqual(self.acks, [self.initial])
        self.assert_recovered()

    def test_recover_by_id_after_ack_cut(self):
        def cut(receipt):
            self.acks.append(receipt)
            raise ConnectionError("corte en el acuse")

        def foreign_ack(receipt):
            self.acks.append(receipt)
            return dict(delivery_id="otra", receipt_id=receipt["receipt_id"])

        with self.assertRaises(ConnectionError):
            recover_outbox(self.boxes, **self.access, dispatch=self.consult(self.recorded), confirm=cut)
        box = Outbox(self.file)
        self.assertEqual(box.awaiting_outcome(**self.plain), [])
        self.assertEqual(box.awaiting_ack(**self.plain), [self.uid])
        self.assertEqual(box.local_receipt(scope=self.ref.scope, session_id=self.ref.session_id,
                                           delivery_id=self.uid), self.initial)
        self.assert_guarded()
        saved = self.file.read_bytes()
        with self.assertRaises(ValueError):
            recover_outbox(self.boxes, **self.access, dispatch=never, confirm=foreign_ack)
        self.run_child(77, None, "acuse")
        self.assertEqual(self.file.read_bytes(), saved)
        self.assertEqual(box.awaiting_ack(**self.plain), [self.uid])
        self.assertEqual(recover_outbox(self.boxes, **self.access, dispatch=never, confirm=self.confirm),
                         self.initial)
        # El mismo recibo (delivery_id y receipt_id) se reutiliza en cada acuse y O10 no se repite.
        self.assertEqual(self.acks, [self.initial] * 3)
        self.assertEqual(self.queries, [self.expected_query])
        self.assert_recovered()

    def test_recover_saved_ack_with_two_projects_leaves_other_pending(self):
        def cut(receipt):
            self.acks.append(receipt)
            raise ConnectionError("corte al guardar el acuse")

        with self.assertRaises(ConnectionError):
            recover_outbox(self.boxes, **self.access, dispatch=self.consult(self.recorded), confirm=cut)
        self.assertEqual(self.acks, [self.initial])
        self.assertEqual(self.queries, [self.expected_query])
        box = Outbox(self.file)
        self.assertEqual(box.awaiting_ack(**self.plain), [self.uid])

        other_body = dict(self.body, project_id="otro-proyecto", delivery_id="otra-entrega")
        other = box.stage(agent_id=self.who["agent_id"], delivery=other_body)

        def disconnect(op, data):
            self.assertEqual(op, "submit_delivery")
            raise ConnectionError("sin respuesta")

        with self.assertRaises(ConnectionError):
            box.deliver(**self.who, delivery_id=other, authorized=lambda op: True,
                        register=self.announcements.append, dispatch=disconnect)
        other_ref = box.reference(**self.who, delivery_id=other)
        other_plain = dict(scope=other_ref.scope, session_id=self.plain["session_id"],
                           authorized=self.plain["authorized"])
        self.assertEqual(box.awaiting_outcome(**other_plain), [other])
        self.assertEqual(box.pending(**self.who), [other])

        self.acks.clear()
        reopened = Outbox(self.file)
        self.assertEqual(recover_outbox([reopened], **self.plain, dispatch=never, confirm=self.confirm),
                         self.initial)
        self.assertEqual(self.queries, [self.expected_query])
        self.assertEqual(self.acks, [self.initial])
        self.assertEqual(reopened.awaiting_ack(**self.plain), [])
        self.assertEqual(reopened.awaiting_outcome(**other_plain), [other])
        self.assertEqual(reopened.pending(**self.who), [other])
        self.assertEqual(reopened.local_receipt(scope=self.ref.scope, session_id=self.ref.session_id,
                                                delivery_id=self.uid), self.initial)
        self.assertIsNone(recover_outbox([reopened], **other_plain,
                                         dispatch=lambda op, data: dict(delivery_id=other, reception="pending"),
                                         confirm=never))
        self.assertEqual(reopened.awaiting_outcome(**other_plain), [other])
        self.assertEqual(reopened.pending(**self.who), [other])

    def test_process_stops_saving_ack_after_server_confirms_with_two_projects(self):
        """T029. El servidor registró la entrega y el acuse; el proceso cae al guardar la marca local."""
        def disconnect(op, data):
            self.assertEqual(op, "submit_delivery")
            raise ConnectionError("sin respuesta")

        other_body = dict(self.body, project_id="otro-proyecto", delivery_id="otra-entrega")
        other = self.box.stage(agent_id=self.who["agent_id"], delivery=other_body)
        with self.assertRaises(ConnectionError):
            self.box.deliver(**self.who, delivery_id=other, authorized=lambda op: True,
                             register=self.announcements.append, dispatch=disconnect)
        other_ref = self.box.reference(**self.who, delivery_id=other)
        other_plain = dict(self.plain, scope=other_ref.scope)

        self.run_child(78, self.recorded, "acuse-local")

        # Reabrir primero en escritura para que SQLite revierta la transacción cortada.
        box = Outbox(self.file)
        self.assertEqual(box.pending(**self.who), [other])
        with closing(sqlite3.connect(self.file)) as db:
            rows = dict(db.execute("SELECT delivery_id, acknowledged FROM requests"))
        self.assertEqual(rows, {self.uid: 0, other: 0})
        self.assertEqual(box.awaiting_ack(**self.plain), [self.uid])
        self.assertEqual(box.awaiting_outcome(**self.plain), [])
        self.assertEqual(box.awaiting_outcome(**other_plain), [other])
        self.assertEqual(box.awaiting_ack(**other_plain), [])
        lookup = dict(scope=self.ref.scope, session_id=self.ref.session_id, delivery_id=self.uid)
        self.assertEqual(box.local_receipt(**lookup), self.initial)

        # El comprobante original se recupera sin O09 ni O10 y sin tocar el otro proyecto.
        reopened = Outbox(self.file)
        self.assertEqual(recover_outbox([reopened], **self.plain, dispatch=never, confirm=self.confirm),
                         self.initial)
        self.assertEqual(self.acks, [self.initial])
        self.assertEqual(self.queries, [])
        with closing(sqlite3.connect(self.file)) as db:
            rows = dict(db.execute("SELECT delivery_id, acknowledged FROM requests"))
        self.assertEqual(rows, {self.uid: 1, other: 0})
        self.assertEqual(reopened.awaiting_ack(**self.plain), [])
        self.assertEqual(reopened.awaiting_outcome(**other_plain), [other])
        self.assertEqual(reopened.pending(**self.who), [other])
        with self.assertRaises(OutcomeUnavailable):
            reopened.local_receipt(scope=other_ref.scope, session_id=other_ref.session_id, delivery_id=other)
        # Una repetición no vuelve a acusar ni consultar.
        self.assertIsNone(recover_outbox([reopened], **self.plain, dispatch=never, confirm=never))
        self.assertIsNone(recover_outbox([reopened], **other_plain,
                                         dispatch=lambda op, data: dict(delivery_id=other, reception="pending"),
                                         confirm=never))
        self.assertEqual(reopened.awaiting_outcome(**other_plain), [other])
        self.assertEqual(reopened.pending(**self.who), [other])
        self.assertEqual(self.deliver(never), self.initial)
        self.assertEqual(self.steps, ["submit_delivery"])  # O09 solo una vez para el primer proyecto.

    def test_authorization_expiring_mid_recovery_keeps_receipt_pending_ack(self):
        state = dict(valid=True)

        def authorized(op):
            return state["valid"] and op == "get_outcome"

        def expire(op, data):
            self.queries.append((op, data))
            state["valid"] = False
            return self.recorded

        access = dict(self.access, authorized=authorized)
        with self.assertRaises(PermissionError):
            recover_outbox(self.boxes, **access, dispatch=expire, confirm=never)
        with self.assertRaises(PermissionError):
            recover_outbox(self.boxes, **access, dispatch=never, confirm=never)
        self.assertEqual(Outbox(self.file).awaiting_ack(**self.plain), [self.uid])
        state["valid"] = True
        self.assertEqual(recover_outbox(self.boxes, **access, dispatch=never, confirm=self.confirm), self.initial)
        self.assertEqual(self.queries, [self.expected_query])
        self.assertEqual(self.acks, [self.initial])
        self.assert_recovered()

    def test_recover_selects_only_the_given_id(self):
        def disconnect(op, data):
            raise ConnectionError()

        # El mismo identificador en otra bandeja impide elegir por identificador.
        twin = Outbox.create(self.file.with_name("gemela.db"))
        twin.stage(agent_id=self.who["agent_id"], delivery=self.body)
        with self.assertRaises(ConnectionError):
            twin.deliver(**self.who, delivery_id=self.uid, authorized=lambda op: True,
                         register=self.announcements.append, dispatch=disconnect)
        self.assertIsNone(recover_outbox([twin, *self.boxes], **self.access, dispatch=never, confirm=never))

        other = self.box.stage(agent_id=self.who["agent_id"], delivery=dict(self.body, delivery_id="otra"))
        with self.assertRaises(ConnectionError):
            self.box.deliver(**self.who, delivery_id=other, authorized=lambda op: True,
                             register=self.announcements.append, dispatch=disconnect)
        self.assertEqual(Outbox(self.file).awaiting_outcome(**self.plain), [self.uid, other])
        self.assertIsNone(recover_outbox(self.boxes, **self.plain, dispatch=never, confirm=never))
        self.assert_guarded()
        self.assertEqual(recover_outbox(self.boxes, **self.access, dispatch=self.consult(self.recorded),
                                        confirm=self.confirm), self.initial)
        self.assertEqual(self.queries, [self.expected_query])
        box = Outbox(self.file)
        self.assertEqual(box.awaiting_outcome(**self.plain), [other])
        self.assertEqual(box.awaiting_ack(**self.plain), [])
        self.assertEqual(box.pending(**self.who), [other])
        pending = dict(delivery_id=other, reception="pending")
        self.assertIsNone(recover_outbox(self.boxes, **dict(self.access, delivery_id=other),
                                         dispatch=lambda op, data: pending, confirm=never))
        self.assertEqual(box.awaiting_outcome(**self.plain), [other])
        self.assertEqual(twin.awaiting_outcome(**self.plain), [self.uid])
        self.assertEqual(self.acks, [self.initial])
