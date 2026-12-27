"""T025. Libro local compartido, relojes y capacidades ficticios, sin proveedores."""

from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json
import multiprocessing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from kit.nucleo.envios import DeliveryScope, Outbox, delivery_digest
from kit.nucleo.limites import Amount, Environment, Grant, Session
from kit.nucleo.reservas import SharedBudget
from pruebas.contract_case import prepare
from pruebas.protocol_examples import DOCS, examples


START = datetime(2030, 1, 1, tzinfo=UTC)
END = START + timedelta(minutes=10)
GRANT = Grant(mode="one_off", selection="autonomous", authorized=True, token_limit=30000,
              starts_at=START, ends_at=START + timedelta(hours=1), tasks=frozenset({"task_cost"}))
FULL = Environment(frozenset({"one_off", "duration_limit", "hard_token_cap"}))
VEGA = dict(agent_id="agt_1", session_id="ses_1")
IRIS = dict(agent_id="agt_2", session_id="ses_3")


def reserve(book, run, tokens, who=VEGA, *, session=None, env=FULL, expiry=END, **options):
    if session is None:
        session = Session(GRANT, book.clock)
        session.start(env, trigger="person")
    return book.reserve(run_id=run, **who, task_id="task_cost", session=session, env=env,
                        maximum=Amount(tokens), expires_at=expiry, **options)


def compete(path, who, barrier):
    book = SharedBudget(path, clock=lambda: START)
    agent = who["agent_id"]
    barrier.wait()
    decision = reserve(book, agent, 4000, who)
    (path.parent / agent).write_text(decision.reason, encoding="utf-8")


def compete_for_last_balance(path, run, barrier, *, case_id):
    """Ambos procesos ven la misma sesión. O05 espera al segundo intento local."""
    book = SharedBudget(path, clock=lambda: END)
    session = Session(GRANT, book.clock)
    session.start(FULL, trigger="person")
    case = next(item for item in examples() if item.id == case_id)
    service = prepare(case)

    def dispatch(op, envelope):
        barrier.wait()
        return service.dispatch(op, envelope)

    barrier.wait()
    decision, reply = book.reserve_task(
        run_id=run, agent_id=IRIS["agent_id"], session=session, env=FULL, maximum=Amount(5000),
        expires_at=END + timedelta(minutes=10), envelope=case.envelope, dispatch=dispatch)
    if reply is None:
        # Mientras el ganador espera la respuesta, el otro no tiene ni un token.
        available = book.balance()["available"]
        barrier.wait()
    else:
        available = book.balance()["available"]
    result = [decision.allowed, decision.reason, reply, available]
    (path.parent / run).write_text(json.dumps(result), encoding="utf-8")


def expire_slot_and_resume_task(path, stage, barrier, *, grant):
    """Relevo entre procesos con una respuesta de O05 perdida en el primero."""
    check = unittest.TestCase()
    book = SharedBudget(path, clock=lambda: START if stage == "pause" else END)
    session = Session(grant, book.clock)
    check.assertTrue(session.start(FULL, trigger="person").allowed)
    case = next(item for item in examples() if item.id == "O05-first")
    if stage == "pause":
        service = prepare(case)

        def cut(op, envelope):
            check.assertEqual(service.dispatch(op, envelope), case.expected)
            raise ConnectionAbortedError("Corte tras registrar la plaza")

        with check.assertRaises(ConnectionAbortedError):
            book.reserve_task(run_id="plaza", agent_id=VEGA["agent_id"], session=session, env=FULL,
                              maximum=Amount(23500), expires_at=END, envelope=case.envelope, dispatch=cut)
        check.assertEqual(len(service.reservations), 1)
        check.assertEqual(session.used.tokens, 23500)
        check.assertEqual(book.balance()["pending"], 23500)
        book.control(**VEGA, action="pause")
        barrier.wait()
        return

    barrier.wait()
    later = END + timedelta(minutes=10)

    def attempt(tokens):
        return book.reserve(run_id="otra", task_id="task_other", session=session, env=FULL,
                            maximum=Amount(tokens), expires_at=later, **VEGA)

    check.assertEqual(attempt(5000).reason, "paused")
    book.control(**VEGA, action="resume", authorized=True)
    before = book.balance()
    check.assertEqual((before["pending"], before["reserved"], before["available"]), (23500, 0, 5000))
    check.assertEqual(attempt(5001).reason, "insufficient_shared_tokens")
    check.assertEqual(book.balance(), before)
    check.assertTrue(attempt(5000).allowed)
    check.assertEqual(session.used.tokens, 5000)
    after = book.balance()
    check.assertEqual(after, dict(before, reserved=5000, available=0))
    for expiry in (END, later):
        replay, reply = book.reserve_task(
            run_id="plaza", agent_id=VEGA["agent_id"], session=session, env=FULL,
            maximum=Amount(23500), expires_at=expiry, envelope=case.envelope, dispatch=check.fail)
        check.assertEqual((replay.allowed, replay.reason, reply), (False, "reservation_unconfirmed", None))
        check.assertEqual(book.balance(), after)


class SharedBudgetTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "tokens.db"
        self.now = START
        self.book = SharedBudget.create(self.path, limit=30000, margin=1500,
                                        agents=["agt_1", "agt_2"], clock=lambda: self.now)

    def measured(self, run, revision, tokens, **options):
        return self.book.report(run, **VEGA, state="measured", tokens=tokens, revision=revision,
                                **({"final": True, "source": "environment"} | options))

    def request_slot(self, run, dispatch, *, case="O05-first", session=None, env=FULL,
                     maximum=Amount(5000), expiry=END):
        if session is None:
            session = Session(GRANT, self.book.clock)
            self.assertTrue(session.start(env, trigger="person").allowed)
        envelope = next(item.envelope for item in examples() if item.id == case)
        return self.book.reserve_task(run_id=run, agent_id=VEGA["agent_id"], session=session,
                                      env=env, maximum=maximum, expires_at=expiry,
                                      envelope=envelope, dispatch=dispatch)

    def test_c12_check_before_reserving_a_slot(self):
        case = next(item for item in examples() if item.id == "O05-first")
        service = prepare(case)
        kits = json.loads((DOCS / "catalogo.json").read_bytes())["kits"]
        profile = next(p for p in kits if p["kit_id"] == "specific")
        only_end = Environment.from_profile(profile, FULL.checked | {"token_measurement_end_only"})
        inactive = Session(GRANT, self.book.clock)
        start = inactive.start(only_end, trigger="person")
        self.assertFalse(start.allowed)
        self.assertEqual(start.reason, "tokens_end_only")
        self.assertIn("duración", start.alternative)
        self.assertIn("autorización", start.alternative)
        self.assertFalse(reserve(self.book, "run", 1000, session=inactive, env=only_end).allowed)
        # Una nueva autorización por tiempo tampoco elimina el tope del fondo común.
        timed = Session(replace(GRANT.duration_alternative(), authorized=True), self.book.clock)
        self.assertTrue(timed.start(only_end, trigger="person").allowed)
        denied = reserve(self.book, "run", 1000, session=timed, env=only_end)
        self.assertFalse(denied.allowed)
        self.assertEqual(denied.reason, "tokens_end_only")
        self.assertIn("tope compartido", denied.alternative)
        self.assertEqual(timed.used, Amount())
        self.assertEqual(self.book.balance()["reserved"], 0)
        with_limiter = Environment(only_end.checked | {"hard_token_cap"})
        active = Session(GRANT, self.book.clock)
        self.assertTrue(active.start(with_limiter, trigger="person").allowed)
        for env in (only_end, with_limiter):
            decision, reply = self.request_slot("run", service.dispatch, session=active, env=env,
                                                maximum=Amount(1000))
            if env == only_end:
                self.assertEqual(decision.reason, "tokens_end_only")
                self.assertIsNone(reply)
                self.assertFalse(service.reservations)
                self.assertEqual(self.book.balance()["reserved"], 0)
                self.assertEqual(active.used, Amount())
            else:
                self.assertTrue(decision.allowed)
                self.assertEqual(reply, case.expected)
        self.assertEqual(len(service.reservations), 1)
        self.assertEqual(self.book.balance()["reserved"], 1000)
        self.assertEqual(self.book.balance()["measured"], 0)
        self.assertEqual(self.book.history("run", **VEGA), [])
        self.assertEqual(self.measured("run", 1, 810), 810)
        self.assertEqual(self.measured("run", 1, 810), 0)
        totals = self.book.balance()
        self.assertEqual((totals["reserved"], totals["measured"]), (0, 810))

    def race(self, worker, contenders, **options):
        context = multiprocessing.get_context("fork")
        barrier = context.Barrier(2, timeout=5)
        processes = [context.Process(target=worker, args=(self.path, who, barrier), kwargs=options)
                     for who in contenders]
        try:
            for process in processes:
                process.start()
            for process in processes:
                process.join(timeout=10)
                self.assertEqual(process.exitcode, 0)
        finally:
            for process in processes:
                if process.is_alive():
                    process.kill()
                    process.join(timeout=5)
                process.close()

    def test_two_processes_cannot_spend_the_same_tokens(self):
        self.assertTrue(reserve(self.book, "first", 23500).allowed)
        self.race(compete, (IRIS, VEGA))
        outcomes = [(self.path.parent / name).read_text() for name in ("agt_1", "agt_2")]
        self.assertCountEqual(outcomes, ["ready", "insufficient_shared_tokens"])
        self.assertEqual(self.book.balance()["available"], 1000)

    def test_two_processes_keep_expired_unresolved_hold_when_resuming(self):
        grant = replace(GRANT, tasks=frozenset({"task_cost", "task_other"}))
        self.race(expire_slot_and_resume_task, ("pause", "resume"), grant=grant)
        self.now = END
        self.book = SharedBudget(self.path, clock=lambda: self.now)
        totals = self.book.balance()
        self.assertEqual((totals["pending"], totals["reserved"], totals["available"]), (23500, 5000, 0))
        self.assertEqual(self.book.history("plaza", **VEGA), [])
        with self.assertRaises(PermissionError):
            self.book.history("otra", **IRIS)
        # La medición libera 3500 del saldo común. La sesión conserva sus máximos.
        self.assertEqual(self.measured("plaza", 1, 20000), 20000)
        self.assertEqual(self.measured("plaza", 1, 20000), 0)
        self.assertEqual(self.book.balance(), dict(totals, measured=20000, pending=0, available=3500))
        later = END + timedelta(minutes=10)
        restored = Session(grant, self.book.clock)
        self.assertTrue(restored.start(FULL, trigger="person").allowed)
        self.assertEqual(reserve(self.book, "tope", 1501, session=restored, expiry=later).reason,
                         "insufficient_tokens")
        self.assertTrue(reserve(self.book, "tope", 1500, session=restored, expiry=later).allowed)
        self.assertEqual(self.book.balance(), dict(totals, measured=20000, pending=0, reserved=6500, available=2000))

    def test_two_sessions_share_one_viable_hold_and_keep_the_rest(self):
        earlier = dict(agent_id="agt_2", session_id="ses_4")
        self.assertTrue(reserve(self.book, "first", 23500, earlier).allowed)
        case = next(item for item in examples() if item.id == "O05-first")
        service = prepare(case)
        other = SharedBudget(self.path, clock=lambda: self.now)
        rival = Session(GRANT, other.clock)
        self.assertTrue(rival.start(FULL, trigger="person").allowed)

        def contest(op, envelope):
            # Una conexión distinta ve la retención antes de que llegue la respuesta de O05.
            during = other.balance()
            self.assertEqual((during["pending"], during["reserved"], during["available"]), (4000, 23500, 1000))
            denied = reserve(other, "iris_try", 4000, IRIS, session=rival)
            self.assertEqual((denied.allowed, denied.reason), (False, "insufficient_shared_tokens"))
            return service.dispatch(op, envelope)

        decision, reply = self.request_slot("vega_slot", contest, maximum=Amount(4000))
        self.assertEqual((decision.allowed, decision.reason, reply), (True, "ready", case.expected))
        self.assertEqual(len(service.reservations), 1)
        totals = self.book.balance()
        self.assertEqual((totals["reserved"], totals["pending"], totals["available"]), (27500, 0, 1000))
        self.assertEqual(reserve(other, "iris_retry", 1001, IRIS, session=rival).reason,
                         "insufficient_shared_tokens")
        self.assertEqual(rival.used, Amount())
        self.assertIsNone(rival.stop_reason)
        reopened = SharedBudget(self.path, clock=lambda: self.now)
        self.assertEqual(reopened.balance(), totals)
        with self.assertRaises(PermissionError):
            reopened.control(**IRIS, action="pause")
        for run in ("iris_try", "iris_retry"):
            with self.assertRaises(ValueError):
                reopened.history(run, **IRIS)
        self.assertEqual(reopened.history("vega_slot", **VEGA), [])

    def test_same_session_in_two_connections_keeps_one_hold_within_its_limit(self):
        grant = replace(GRANT, token_limit=5000)
        other = SharedBudget(self.path, clock=lambda: self.now)
        local, peer = Session(grant, self.book.clock), Session(grant, other.clock)
        for session in (local, peer):
            self.assertTrue(session.start(FULL, trigger="person").allowed)
        case = next(item for item in examples() if item.id == "O05-first")
        service = prepare(case)

        def contest(op, envelope):
            denied = reserve(other, "peer_try", 4000, session=peer)
            self.assertEqual((denied.allowed, denied.reason), (False, "insufficient_tokens"))
            self.assertEqual(peer.used, Amount())
            return service.dispatch(op, envelope)

        decision, reply = self.request_slot("local_slot", contest, session=local, maximum=Amount(4000))
        self.assertEqual((decision.allowed, decision.reason, reply), (True, "ready", case.expected))
        self.assertEqual(reserve(other, "peer_retry", 4000, session=peer).reason, "insufficient_tokens")
        for session in (local, peer):
            self.assertEqual(session.used, Amount(4000))
            self.assertEqual(session.remaining, (1000, None))
            self.assertIsNone(session.stop_reason)
        self.assertEqual(len(service.reservations), 1)
        totals = self.book.balance()
        self.assertEqual((totals["reserved"], totals["pending"], totals["available"]), (4000, 0, 24500))
        self.assertEqual(SharedBudget(self.path, clock=lambda: self.now).balance(), totals)
        for run in ("peer_try", "peer_retry"):
            with self.assertRaises(ValueError):
                other.history(run, **VEGA)

    def test_incompatible_offer_refunds_only_the_rejected_hold(self):
        self.assertTrue(reserve(self.book, "held", 4000).allowed)
        before = self.book.balance()
        rejection = {"error": {"code": "task_no_longer_open", "next_op": "explore"}}
        decision, reply = self.request_slot("conflict", lambda *_: rejection)
        self.assertEqual((decision.allowed, decision.reason, reply), (False, "task_no_longer_open", rejection))
        self.assertEqual(self.book.balance(), before)
        self.assertEqual(self.request_slot("conflict", self.fail)[0].reason, "run_closed")
        self.assertEqual(self.book.balance(), before)

    def test_last_balance_released_once_after_definitive_rejection(self):
        self.assertTrue(reserve(self.book, "first", 23500).allowed)
        self.measured("first", 1, 18500, final=False)
        self.now = END
        before = self.book.balance()
        self.assertEqual((before["measured"], before["pending"], before["margin"], before["available"]),
                         (18500, 5000, 1500, 5000))
        runs = ("try_a", "try_b")
        self.race(compete_for_last_balance, runs, case_id="O05-race")
        outcomes = {run: json.loads((self.path.parent / run).read_text()) for run in runs}
        self.assertCountEqual(outcomes.values(), [
            [False, "insufficient_shared_tokens", None, 0],
            [False, "slot_taken", {"error": {"code": "slot_taken"}}, 5000],
        ])
        self.book = SharedBudget(self.path, clock=lambda: self.now)
        self.assertEqual(self.book.balance(), before)
        rejected, = (run for run in runs if outcomes[run][2])
        skipped, = (run for run in runs if not outcomes[run][2])
        # Una negativa de plaza no es una ejecución medida a cero.
        self.assertEqual(self.book.history(rejected, **IRIS), [])
        with self.assertRaises(ValueError):
            self.book.history(skipped, **IRIS)
        with self.assertRaises(PermissionError):
            self.book.history(rejected, **VEGA)
        with self.assertRaises(ValueError):
            self.book.report(rejected, **IRIS, revision=1, state="measured",
                             source="environment", tokens=0, final=True)
        later = END + timedelta(minutes=10)
        self.assertEqual(reserve(self.book, rejected, 5001, IRIS, expiry=later, extend=True).reason,
                         "run_closed")
        # Una nueva elección permite disputar el saldo devuelto por una plaza libre.
        runs = ("retry_a", "retry_b")
        self.race(compete_for_last_balance, runs, case_id="O05-replica")
        accepted = next(item for item in examples() if item.id == "O05-replica")
        outcomes = [json.loads((self.path.parent / run).read_text()) for run in runs]
        self.assertCountEqual(outcomes, [
            [False, "insufficient_shared_tokens", None, 0],
            [True, "ready", accepted.expected, 0],
        ])
        self.assertEqual(self.book.balance(), dict(before, available=0, reserved=5000))

    def test_old_task_refunds_only_its_own_limits_and_cannot_be_replayed(self):
        grant = replace(GRANT, token_limit=5300, cost_limit_micros=60, save=Amount(100, 5))
        env = Environment(FULL.checked | {"hard_cost_cap"})
        session = Session(grant, self.book.clock)
        self.assertTrue(session.start(env, trigger="person").allowed)
        self.assertTrue(reserve(self.book, "earlier", 200, session=session, env=env).allowed)
        before = self.book.balance()
        old = next(item for item in examples() if item.id == "O05-old")
        options = dict(case=old.id, session=session, env=env, maximum=Amount(5000, 55))
        decision, reply = self.request_slot("old", prepare(old).dispatch, **options)
        self.assertFalse(decision.allowed)
        self.assertEqual((decision.reason, reply), ("task_version_changed", old.expected))
        self.assertEqual(self.book.balance(), before)
        self.assertEqual(session.remaining, (5000, 55))
        self.assertIsNone(session.stop_reason)
        self.assertEqual(self.request_slot("old", self.fail, **options)[0].reason, "run_closed")

        self.book = SharedBudget(self.path, clock=lambda: self.now)
        fresh = Session(grant, self.book.clock)
        self.assertTrue(fresh.start(env, trigger="person").allowed)
        first = next(item for item in examples() if item.id == "O05-first")
        decision, reply = self.request_slot("new", prepare(first).dispatch, session=fresh, env=env,
                                            maximum=Amount(5000, 55))
        self.assertTrue(decision.allowed)
        self.assertEqual(reply, first.expected)
        self.assertEqual(fresh.remaining, (0, 0))
        self.assertEqual(fresh.stop_reason, "token_limit")
        self.assertEqual(self.book.balance()["reserved"], 5200)
        self.assertEqual(self.measured("new", 1, 4500), 4500)
        self.assertEqual(self.book.balance()["reserved"], 200)
        self.assertEqual(fresh.remaining, (0, 0))

    def test_peer_does_not_charge_a_refunded_hold_again(self):
        grant = replace(GRANT, token_limit=6000)
        other = SharedBudget(self.path, clock=lambda: self.now)
        local, peer = Session(grant, self.book.clock), Session(grant, other.clock)
        for session in (local, peer):
            self.assertTrue(session.start(FULL, trigger="person").allowed)

        def reject(op, envelope):
            self.assertFalse(reserve(other, "too_much", 1001, session=peer).allowed)
            self.assertTrue(reserve(other, "during", 1000, session=peer).allowed)
            return {"error": {"code": "slot_taken"}}

        decision, _ = self.request_slot("refused", reject, session=local)
        self.assertEqual(decision.reason, "slot_taken")
        self.assertEqual(self.book.balance()["reserved"], 1000)
        self.assertEqual(local.used, Amount(1000))
        # El segundo proceso continúa con el mismo objeto de sesión.
        self.assertTrue(reserve(other, "after", 5000, session=peer).allowed)
        self.assertEqual(peer.used, Amount(6000))
        self.assertEqual(reserve(self.book, "extra", 1, session=local).reason, "token_limit")
        self.assertEqual(self.book.balance()["reserved"], 6000)

    def test_lost_reply_and_session_expiry_do_not_release_uncertain_amounts(self):
        self.assertTrue(reserve(self.book, "other", 23500, IRIS).allowed)
        case = next(item for item in examples() if item.id == "O05-first")
        service = prepare(case)
        grant = replace(GRANT, cost_limit_micros=55, save=Amount(0, 5))
        env = Environment(FULL.checked | {"hard_cost_cap"})
        session = Session(grant, self.book.clock)
        self.assertTrue(session.start(env, trigger="person").allowed)
        options = dict(session=session, env=env, maximum=Amount(5000, 50))

        def lose_reply(op, envelope):
            self.assertEqual(service.dispatch(op, envelope), case.expected)
            raise ConnectionAbortedError("Corte tras registrar la plaza")

        with self.assertRaises(ConnectionAbortedError):
            self.request_slot("lost", lose_reply, **options)
        self.assertEqual(len(service.reservations), 1)
        self.assertEqual(session.used, Amount(5000, 50))
        self.book = SharedBudget(self.path, clock=lambda: self.now)
        self.assertEqual(self.book.history("lost", **VEGA), [])
        totals = self.book.balance()
        self.assertEqual((totals["available"], totals["reserved"], totals["pending"]), (0, 23500, 5000))
        # Un rechazo de un segundo intento no acredita qué ocurrió en el primero.
        fresh = Session(grant, self.book.clock)
        self.assertTrue(fresh.start(env, trigger="person").allowed)
        decision, reply = self.request_slot("lost", self.fail, session=fresh, env=env,
                                            maximum=Amount(5000, 50))
        self.assertEqual((decision.allowed, decision.reason, reply), (False, "reservation_unconfirmed", None))
        decision, _ = self.request_slot("next", self.fail, session=fresh, env=env, maximum=Amount(1, 1))
        self.assertEqual(decision.reason, "insufficient_cost")
        self.assertEqual(reserve(self.book, "lost", 5100, session=fresh, env=env, extend=True).reason,
                         "reservation_unconfirmed")
        self.assertEqual(reserve(self.book, "extra", 1, IRIS).reason, "insufficient_shared_tokens")
        self.book.control(**VEGA, action="close")
        self.now = GRANT.ends_at
        self.book = SharedBudget(self.path, clock=lambda: self.now)
        totals = self.book.balance()
        self.assertEqual((totals["available"], totals["measured"], totals["pending"]), (0, 0, 28500))
        self.book.report("lost", **VEGA, revision=1, state="estimated", tokens=400,
                         source="kit", final=True)
        self.assertEqual(self.book.balance()["available"], 0)
        self.assertEqual(self.measured("lost", 2, 450, reason="Confirmación tardía"), 450)
        self.assertEqual(self.measured("lost", 2, 450, reason="Confirmación tardía"), 0)
        self.assertEqual(self.book.balance()["available"], 4550)
        self.assertEqual(self.book.balance()["pending"], 23500)

    def test_expiry_during_o05_does_not_authorize_or_refund(self):
        grant = replace(GRANT, ends_at=START + timedelta(minutes=1))
        local = Session(grant, self.book.clock)
        self.assertTrue(local.start(FULL, trigger="person").allowed)

        def late(op, envelope):
            self.now = grant.ends_at
            return {"error": {"code": "slot_taken"}}

        decision, _ = self.request_slot("late", late, session=local)
        self.assertFalse(decision.allowed)
        self.assertEqual((decision.reason, local.stop_reason), ("time_limit", "time_limit"))
        self.assertEqual(local.used, Amount(5000))
        self.book = SharedBudget(self.path, clock=lambda: self.now)
        self.assertEqual(self.book.balance()["pending"], 5000)
        self.assertEqual(self.book.balance()["available"], 23500)
        self.assertEqual(reserve(self.book, "next", 23501, IRIS).reason, "insufficient_shared_tokens")

    def test_overrun_during_o05_blocks_use_and_keeps_the_hold(self):
        self.assertTrue(reserve(self.book, "earlier", 1000, IRIS).allowed)
        sample = next(item for item in examples() if item.id == "O05-first")

        def late_report(op, envelope):
            other = SharedBudget(self.path, clock=lambda: self.now)
            other.report("earlier", **IRIS, revision=1, state="measured", tokens=1100,
                         source="environment", final=True)
            return sample.expected

        decision, reply = self.request_slot("late", late_report)
        self.assertEqual(reply, sample.expected)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "budget_exceeded")
        totals = self.book.balance()
        self.assertEqual((totals["pending"], totals["overrun"], totals["available"]), (5000, 100, 0))

    def test_inconsistent_slot_confirmation_keeps_the_hold(self):
        sample = next(item for item in examples() if item.id == "O05-first")
        for index, changes in enumerate((dict(released=True), dict(code="slot_taken"), dict(slot_id="slot_1"))):
            reply = {"result": sample.expected["result"] | changes}
            decision, _ = self.request_slot(f"partial{index}", lambda *_: reply)
            self.assertFalse(decision.allowed)
            self.assertEqual(decision.reason, "reservation_unconfirmed")
        self.assertEqual(self.book.balance()["pending"], 15000)

    def test_only_unambiguous_rejection_without_usage_can_refund(self):
        for index, reply in enumerate((None, {"error": {"code": "slot_taken"},
                                               "result": {"reservation_id": "r1"}})):
            with self.subTest(reply=reply), self.assertRaises(OSError):
                self.request_slot(f"incomplete{index}", lambda *_: reply, maximum=Amount(1000))
        case = next(item for item in examples() if item.id == "O05-first")
        for index, reply in enumerate((
                {"error": {"code": "task_version_changed"}},
                {"error": {"code": "slot_taken", "reservation_id": "r1"}},
                {"error": {"code": "outcome_unavailable"}},
                {"result": dict(case.expected["result"], agent_id=IRIS["agent_id"])},
                {"result": dict(case.expected["result"], task_version="t1")},
        ), 1):
            with self.subTest(reply=reply):
                decision, _ = self.request_slot(f"r{index}", lambda *_: reply)
                self.assertFalse(decision.allowed)
                self.assertEqual(decision.reason, "reservation_unconfirmed")
                self.assertEqual(self.book.balance()["pending"], 2000 + 5000 * index)

        def conflict(op, envelope):
            other = SharedBudget(self.path, clock=lambda: self.now)
            other.report("conflict", **VEGA, revision=1, state="unknown", tokens=None, source=None,
                         final=False)
            return {"error": {"code": "slot_taken"}}

        decision, _ = self.request_slot("conflict", conflict, maximum=Amount(1500))
        self.assertEqual(decision.reason, "reservation_unconfirmed")
        self.assertEqual(self.book.balance()["pending"], 28500)
        self.assertEqual(self.book.balance()["unknown_runs"], 1)
        self.assertEqual(self.book.balance()["available"], 0)

    def test_refund_failure_keeps_both_balances_held(self):
        grant = replace(GRANT, token_limit=5000)
        local = Session(grant, self.book.clock)
        self.assertTrue(local.start(FULL, trigger="person").allowed)
        with self.book._transaction() as db:
            db.execute("""CREATE TRIGGER abort_refund BEFORE UPDATE ON sessions
                          WHEN NEW.tokens < OLD.tokens
                          BEGIN SELECT RAISE(ABORT, 'fallo de ensayo'); END""")
        old = next(item for item in examples() if item.id == "O05-old")
        with self.assertRaises(sqlite3.IntegrityError):
            self.request_slot("failed", prepare(old).dispatch, case=old.id, session=local)
        self.assertEqual(local.used, Amount(5000))
        self.assertEqual(local.stop_reason, "token_limit")
        self.book = SharedBudget(self.path, clock=lambda: self.now)
        self.assertEqual(self.book.balance()["pending"], 5000)
        self.assertEqual(self.book.history("failed", **VEGA), [])
        fresh = Session(grant, self.book.clock)
        self.assertTrue(fresh.start(FULL, trigger="person").allowed)
        self.assertFalse(reserve(self.book, "extra", 1, session=fresh).allowed)

    def test_planning_hold_is_bound_to_task_version_and_slot(self):
        case = next(item for item in examples() if item.id == "O05-first")
        service = prepare(case)
        decision, reply = self.request_slot("plan", service.dispatch)
        self.assertTrue(decision.allowed)
        body = case.envelope["input"]
        self.book = SharedBudget(self.path, clock=lambda: self.now)
        with self.book._transaction() as db:
            scope = db.execute("SELECT * FROM slot_attempts WHERE run_id='plan'").fetchone()
        self.assertEqual(scope["status"], "confirmed")
        self.assertEqual(scope["reservation_id"], reply["result"]["reservation_id"])
        before = self.book.balance()
        self.assertEqual(self.request_slot("plan", self.fail)[0].reason, "already_reserved")
        self.assertEqual(reserve(self.book, "plan", 5100, extend=True).reason, "reservation_unconfirmed")
        for field in ("task_version", "slot_id", "role"):
            with self.subTest(field=field):
                self.assertEqual(scope[field], body[field])
                altered = dict(case.envelope, input={**body, field: body[field] + "_otra"})
                session = Session(GRANT, self.book.clock)
                self.assertTrue(session.start(FULL, trigger="person").allowed)
                decision, reply = self.book.reserve_task(
                    run_id="plan", agent_id=VEGA["agent_id"], session=session, env=FULL,
                    maximum=Amount(5000), expires_at=END, envelope=altered, dispatch=self.fail)
                self.assertEqual((decision.allowed, decision.reason, reply),
                                 (False, "reservation_unconfirmed", None))
        self.assertEqual(len(service.reservations), 1)
        self.assertEqual(self.book.balance(), before)
        self.assertEqual(self.measured("plan", 1, 1200), 1200)
        entry, = self.book.history("plan", **VEGA)
        self.assertEqual(entry["task_id"], body["task_id"])
        self.assertTrue(entry.keys().isdisjoint({"task_version", "role", "slot_id", "reservation_id"}))

    def test_confirmed_slot_retains_maximum_until_measured(self):
        case = next(item for item in examples() if item.id == "O05-first")
        self.assertTrue(self.request_slot("plaza", prepare(case).dispatch, maximum=Amount(100))[0].allowed)
        self.book.report("plaza", **VEGA, revision=1, state="estimated", source="adapter",
                         tokens=60, final=True)
        self.book = SharedBudget(self.path, clock=lambda: self.now)
        balance = self.book.balance()
        self.assertEqual((balance["estimated"], balance["pending"], balance["available"]), (60, 100, 28400))
        self.measured("plaza", 2, 140, reason="Medición definitiva del entorno")
        balance = self.book.balance()
        self.assertEqual((balance["measured"], balance["overrun"], balance["available"]), (140, 40, 0))

    def test_pending_planning_attempt_cannot_switch_version_or_slot(self):
        case = next(item for item in examples() if item.id == "O05-first")
        service = prepare(case)
        session = Session(GRANT, self.book.clock)
        self.assertTrue(session.start(FULL, trigger="person").allowed)

        def cut(op, envelope):
            self.assertEqual(service.dispatch(op, envelope), case.expected)
            raise ConnectionAbortedError("Corte tras registrar la plaza")

        with self.assertRaises(ConnectionAbortedError):
            self.request_slot("corte", cut, session=session)
        body = case.envelope["input"]
        altered = dict(case.envelope, input=dict(body, task_version=body["task_version"] + "_otra"))
        decision, reply = self.book.reserve_task(
            run_id="corte", agent_id=VEGA["agent_id"], session=session, env=FULL,
            maximum=Amount(5000), expires_at=END, envelope=altered, dispatch=self.fail)
        self.assertEqual((decision.allowed, decision.reason, reply), (False, "reservation_unconfirmed", None))
        self.assertEqual(session.used, Amount(5000))
        before = self.book.balance()
        self.assertEqual((before["pending"], before["available"]), (5000, 23500))
        self.book = SharedBudget(self.path, clock=lambda: self.now)
        fresh = Session(GRANT, self.book.clock)
        self.assertTrue(fresh.start(FULL, trigger="person").allowed)
        for field in ("slot_id", "role"):
            with self.subTest(field=field):
                altered = dict(case.envelope, input={**body, field: body[field] + "_otra"})
                decision, reply = self.book.reserve_task(
                    run_id="corte", agent_id=VEGA["agent_id"], session=fresh, env=FULL,
                    maximum=Amount(5000), expires_at=END, envelope=altered, dispatch=self.fail)
                self.assertEqual((decision.allowed, decision.reason, reply),
                                 (False, "reservation_unconfirmed", None))
        # Ni el reintento original ni la negativa de otra ejecución resuelven el corte.
        decision, reply = self.request_slot("corte", self.fail, session=fresh)
        self.assertEqual((decision.reason, reply), ("reservation_unconfirmed", None))
        # O10 solo consulta entregas. El sobre de la plaza no prueba un rechazo.
        self.assertEqual(service.dispatch("get_outcome", case.envelope)["error"]["code"], "invalid_input")
        self.assertEqual(self.book.balance(), before)
        decision, reply = self.request_slot("otra", service.dispatch, session=fresh)
        self.assertEqual((decision.allowed, decision.reason, reply["error"]["code"]),
                         (False, "slot_taken", "slot_taken"))
        self.assertEqual(self.request_slot("otra", self.fail, session=fresh)[0].reason, "run_closed")
        self.assertEqual(len(service.reservations), 1)
        self.assertEqual(self.book.balance(), before)
        with self.book._transaction() as db:
            row = db.execute("SELECT * FROM slot_attempts WHERE run_id='corte'").fetchone()
        self.assertEqual((row["status"], row["reservation_id"]), ("pending", None))
        for field in ("task_version", "role", "slot_id"):
            self.assertEqual(row[field], body[field])

    def test_previous_confirmed_attempt_keeps_balance_without_assuming_scope(self):
        case = next(item for item in examples() if item.id == "O05-first")
        self.assertTrue(self.request_slot("anterior", prepare(case).dispatch)[0].allowed)
        before = self.book.balance()
        with self.book._transaction() as db:
            db.execute("CREATE TABLE legacy AS SELECT run_id, status, rejection FROM slot_attempts")
            db.execute("DROP TABLE slot_attempts")
            db.execute("ALTER TABLE legacy RENAME TO slot_attempts")
        self.book = SharedBudget(self.path, clock=lambda: self.now)
        decision, reply = self.request_slot("anterior", self.fail)
        self.assertEqual((decision.allowed, decision.reason, reply), (False, "reservation_unconfirmed", None))
        self.assertEqual(reserve(self.book, "anterior", 5100, extend=True).reason, "reservation_unconfirmed")
        self.assertEqual(self.book.balance(), before)
        self.assertEqual(self.measured("anterior", 1, 1000), 1000)

    def test_previous_ledger_does_not_turn_old_holds_into_refundable_attempts(self):
        self.assertTrue(reserve(self.book, "legacy", 23500).allowed)
        self.measured("legacy", 1, 18500, final=False)
        before = self.book.balance()
        # Simular el formato del libro previo a la incorporación de O05.
        with self.book._transaction() as db:
            db.execute("DROP TABLE slot_attempts")
        self.book = SharedBudget(self.path, clock=lambda: self.now)
        decision, reply = self.request_slot("legacy", self.fail, maximum=Amount(23500))
        self.assertEqual((decision.reason, reply), ("already_reserved", None))
        self.assertEqual(self.book.balance(), before)
        old = next(item for item in examples() if item.id == "O05-old")
        decision, _ = self.request_slot("new", prepare(old).dispatch, case=old.id)
        self.assertEqual(decision.reason, "task_version_changed")
        self.assertEqual(self.book.balance(), before)
        self.assertEqual(self.measured("legacy", 2, 18500), 0)
        self.assertEqual(self.book.balance()["available"], 10000)

    def test_restart_at_expiry_and_final_confirmation(self):
        self.assertTrue(reserve(self.book, "run_v", 23500).allowed)
        self.measured("run_v", 1, 18500, final=False)
        self.assertEqual(self.book.balance()["reserved"], 5000)
        self.now = END
        self.book = SharedBudget(self.path, clock=lambda: self.now)
        totals = self.book.balance()
        self.assertEqual((totals["measured"], totals["pending"], totals["reserved"],
                          totals["margin"], totals["available"]), (18500, 5000, 0, 1500, 5000))
        self.assertEqual(reserve(self.book, "run_v", 24000, extend=True).reason, "reservation_expired")
        later = END + timedelta(minutes=5)
        self.assertFalse(reserve(self.book, "run_i", 6000, IRIS, expiry=later).allowed)
        self.assertEqual(self.measured("run_v", 2, 18500), 0)
        self.assertEqual(self.book.balance()["available"], 10000)
        self.assertTrue(reserve(self.book, "run_i", 6000, IRIS, expiry=later).allowed)

    def test_restart_settles_iris_zero_then_vega_partial_and_final(self):
        def totals(measured, pending, reserved, available):
            balance = self.book.balance()
            fields = ("measured", "pending", "reserved", "available", "margin")
            self.assertEqual(tuple(balance[key] for key in fields), (measured, pending, reserved, available, 1500))
            self.assertEqual(sum(balance[key] for key in fields), balance["limit"])
            self.assertEqual(balance["limit"], 30000)
            return balance

        self.assertTrue(reserve(self.book, "run_v", 20000).allowed)
        totals(0, 0, 20000, 8500)
        self.assertTrue(reserve(self.book, "run_i", 6000, IRIS).allowed)
        totals(0, 0, 26000, 2500)
        self.now = END
        self.book = SharedBudget(self.path, clock=lambda: self.now)
        totals(0, 26000, 0, 2500)
        zero = dict(**IRIS, revision=1, state="measured", tokens=0, source="environment", final=True)
        self.assertEqual(self.book.report("run_i", **zero), 0)
        totals(0, 20000, 0, 8500)
        iris = self.book.history("run_i", **IRIS)
        self.assertEqual([row["delta"] for row in iris], [0])
        self.assertEqual(self.book.history("run_v", **VEGA), [])

        def replay(balance, deltas):
            vega = self.book.history("run_v", **VEGA)
            self.assertEqual([row["delta"] for row in vega], deltas)
            other = SharedBudget(self.path, clock=lambda: self.now)
            self.assertEqual(other.report("run_i", **zero), 0)
            for book in (other, self.book):
                self.assertEqual(book.balance(), balance)
                self.assertEqual(book.history("run_i", **IRIS), iris)
                self.assertEqual(book.history("run_v", **VEGA), vega)

        # Repetir también con el resto de VEGA aún retenido.
        self.assertEqual(self.measured("run_v", 1, 12000, final=False), 12000)
        replay(totals(12000, 8000, 0, 8500), [12000])
        self.assertEqual(self.measured("run_v", 2, 15000), 3000)
        replay(totals(15000, 0, 0, 13500), [12000, 3000])

    def interrupted_delivery(self, box, body, server=None):
        """Corta la respuesta de O09. Con `server`, el servidor ya registró la entrega."""
        scope = DeliveryScope(VEGA["agent_id"], body["project_id"], body["question_id"], body["task_id"])
        uid = box.stage(agent_id=scope.agent_id, delivery=body)
        lookup = dict(scope=scope, session_id=VEGA["session_id"], delivery_id=uid)
        with self.assertRaises(PermissionError):
            box.delivery_run(**lookup)

        def cut(op, data):
            self.assertEqual(op, "submit_delivery")
            if server is not None:
                server(op, data)
            raise ConnectionAbortedError("Corte antes de recibir el acuse")

        with self.assertRaisesRegex(ConnectionAbortedError, "Corte antes de recibir el acuse"):
            box.deliver(**VEGA, delivery_id=uid, register=lambda ref: None,
                        authorized=lambda op: True, dispatch=cut)
        return lookup

    def test_delivery_counters_require_matching_hold_even_without_measurement(self):
        case = next(item for item in examples() if item.id == "O09-first")
        body = dict(case.envelope["input"], session_id=VEGA["session_id"])
        box = Outbox.create(self.path.with_name("envios.db"))
        self.assertTrue(reserve(self.book, body["run_id"], 20000).allowed)
        wrong = self.interrupted_delivery(box, body)
        current = self.interrupted_delivery(box, dict(body, delivery_id="actual", task_id="task_cost"))
        with self.assertRaisesRegex(PermissionError, "otra tarea"):
            self.book.delivery_counters(box, **wrong)
        self.assertEqual(self.book.delivery_counters(box, **current), [])
        self.assertEqual(self.book.balance()["reserved"], 20000)

    def test_recover_delivery_run_after_restart(self):
        case = next(item for item in examples() if item.id == "O09-first")
        body = dict(case.envelope["input"], session_id=VEGA["session_id"], task_id="task_cost")
        self.assertTrue(reserve(self.book, body["run_id"], 20000).allowed)
        self.assertEqual(self.measured(body["run_id"], 1, 15200, final=False), 15200)
        # Dos llamadas de la misma sesión y tarea. La última no produjo el envío.
        self.assertTrue(reserve(self.book, "otra", 500).allowed)
        box = Outbox.create(self.path.with_name("envios.db"))
        lookup = self.interrupted_delivery(box, body)
        scope, uid = lookup["scope"], lookup["delivery_id"]
        self.book = SharedBudget(self.path, clock=lambda: END)
        box = Outbox(box.path)
        for field in ("agent_id", "project_id", "question_id", "task_id"):
            with self.subTest(field=field), self.assertRaises(PermissionError):
                box.delivery_run(**dict(lookup, scope=replace(scope, **{field: "otro"})))
        for field in ("session_id", "delivery_id"):
            with self.subTest(field=field), self.assertRaises(PermissionError):
                box.delivery_run(**dict(lookup, **{field: "otro"}))
        run = box.delivery_run(**lookup)
        self.assertEqual(run, "run_v")
        self.assertEqual(self.book.balance()["pending"], 5300)
        self.assertEqual(self.measured(run, 2, 18500), 3300)
        self.assertEqual(self.measured(run, 2, 18500), 0)
        self.assertEqual(self.measured(run, 1, 15200, final=False), 0)
        self.assertEqual([r["delta"] for r in self.book.history(run, **VEGA)], [15200, 3300])
        self.assertEqual(self.book.history("otra", **VEGA), [])
        balance = self.book.balance()
        self.assertEqual((balance["measured"], balance["pending"]), (18500, 500))

        reply = dict(case.expected["result"], **VEGA, task_id=scope.task_id,
                     delivery_sha256=delivery_digest(body))
        receipt = box.deliver(**VEGA, delivery_id=uid, authorized=lambda op: op == "get_outcome",
                              dispatch=lambda op, data: reply)
        self.assertNotIn("run_id", receipt)
        self.assertEqual(Outbox(box.path).delivery_run(**lookup), run)
        self.assertEqual(self.book.balance(), balance)
        # Ni siquiera una huella local recalculada debe contradecir al recibo.
        changed = dict(body, run_id="otra")
        for digest in (delivery_digest(body), delivery_digest(changed)):
            with closing(sqlite3.connect(box.path)) as db, db:
                db.execute("UPDATE requests SET original=?, delivery_sha256=?", (json.dumps(changed), digest))
            with self.assertRaises(ValueError):
                self.book.delivery_counters(box, **lookup)
        self.assertEqual(self.book.balance(), balance)

    def test_cut_after_slot_release_recovers_receipt_without_resubmitting(self):
        # R13. El servidor registra la entrega y libera la plaza, pero el acuse se pierde.
        case = next(item for item in examples() if item.id == "O09-first")
        body = dict(case.envelope["input"], session_id=VEGA["session_id"], task_id="task_cost")
        self.assertTrue(reserve(self.book, body["run_id"], 20000).allowed)
        before = self.book.balance()
        self.assertEqual((before["reserved"], before["measured"]), (20000, 0))
        digest = delivery_digest(body)
        occupied = {body["task_id"]: body["run_id"]}
        outcomes = {}
        calls = []

        def remote(op, data):
            calls.append(op)
            request = data.get("input", data)
            uid = request["delivery_id"]
            if op == "submit_delivery":
                self.assertEqual(delivery_digest(request), digest)
                self.assertNotIn(uid, outcomes, "Se volvió a enviar la entrega aceptada")
                self.assertEqual(occupied.pop(request["task_id"]), request["run_id"])
                outcomes[uid] = dict(case.expected["result"], **VEGA, task_id=request["task_id"],
                                     delivery_sha256=digest)
            else:
                self.assertEqual(op, "get_outcome")
                self.assertIn(uid, outcomes, "La consulta debe identificar la entrega aceptada")
            return outcomes[uid].copy()

        box = Outbox.create(self.path.with_name("envios.db"))
        lookup = self.interrupted_delivery(box, body, server=remote)
        uid = lookup["delivery_id"]
        self.assertEqual(calls, ["submit_delivery"])
        self.assertFalse(occupied)
        self.assertEqual(list(outcomes), [uid])
        self.assertEqual(self.book.balance(), before)

        # Reinicio. Un segundo corte durante la consulta tampoco autoriza reenviar.
        box = Outbox(box.path)

        def lost_query(op, data):
            remote(op, data)
            raise ConnectionAbortedError("Corte durante la consulta")

        with self.assertRaisesRegex(ConnectionAbortedError, "Corte durante la consulta"):
            box.deliver(**VEGA, delivery_id=uid, authorized=lambda op: True, dispatch=lost_query)
        self.assertEqual(calls, ["submit_delivery", "get_outcome"])
        self.assertEqual(SharedBudget(self.path, clock=lambda: self.now).balance(), before)

        # Con permiso para cualquier operación, la recuperación solo consulta el resultado.
        box = Outbox(box.path)
        receipt = box.deliver(**VEGA, delivery_id=uid, authorized=lambda op: True, dispatch=remote)
        self.assertEqual(calls, ["submit_delivery", "get_outcome", "get_outcome"])
        self.assertEqual(receipt["delivery_id"], uid)
        self.assertEqual(receipt["delivery_sha256"], digest)
        self.assertNotIn("run_id", receipt)
        self.assertEqual(Outbox(box.path).delivery_run(**lookup), body["run_id"])
        # La recuperación no mide ni libera tokens por su cuenta.
        self.assertEqual(SharedBudget(self.path, clock=lambda: self.now).balance(), before)

    def test_late_report_only_settles_the_original_period(self):
        run = "local-1"
        self.assertTrue(reserve(self.book, run, 800).allowed)
        self.book.control(**VEGA, action="close")
        day = timedelta(days=1)
        self.now += day
        self.book = SharedBudget(self.path, clock=lambda: self.now)
        self.assertEqual(self.book.balance()["pending"], 800)
        # La autorización de Iris reutiliza el nombre de la llamada del día anterior.
        current = SharedBudget.create(self.path.with_name("siguiente.db"), limit=1000, margin=100,
                                      agents=["agt_1", "agt_2"], clock=lambda: self.now)
        session = Session(replace(GRANT, starts_at=self.now, ends_at=GRANT.ends_at + day), current.clock)
        self.assertTrue(session.start(FULL, trigger="person").allowed)
        self.assertTrue(reserve(current, run, 600, IRIS, session=session, expiry=END + day).allowed)
        before = current.balance()
        self.assertEqual((before["reserved"], before["available"]), (600, 300))
        with self.assertRaises(PermissionError):
            current.report(run, **VEGA, revision=1, state="measured", tokens=640, source="environment", final=True)
        self.assertEqual(self.measured(run, 1, 640), 640)
        self.assertEqual(self.measured(run, 1, 640), 0)
        previous = self.book.balance()
        self.assertEqual((previous["pending"], previous["measured"]), (0, 640))
        self.assertEqual(current.history(run, **IRIS), [])
        self.assertEqual(current.balance(), before)

    def test_partial_progress_expiry_and_late_settlement_across_periods(self):
        cases = {item.id: item for item in examples()}
        service = prepare(cases["O05-first"])
        session = Session(GRANT, self.book.clock)
        self.assertTrue(session.start(FULL, trigger="person").allowed)
        decision, reply = self.request_slot("avance", service.dispatch, session=session)
        self.assertTrue(decision.allowed)
        self.assertEqual(reply, cases["O05-first"].expected)
        expiry = reply["result"]["expires_at"]
        self.assertEqual(START + timedelta(seconds=expiry), END)
        self.assertTrue(reserve(self.book, "iris_run", 3000, IRIS).allowed)
        progress = cases["O08-partial"]
        service.now = progress.at
        self.now = START + timedelta(seconds=service.now)
        self.assertEqual(service.dispatch(progress.op, progress.envelope), progress.expected)
        self.assertEqual(self.measured("avance", 1, 1800, final=False), 1800)

        def reopened(path, measured, pending, reserved, available):
            book = SharedBudget(path, clock=lambda: self.now)
            balance = book.balance()
            self.assertEqual((balance["measured"], balance["pending"], balance["reserved"], balance["available"]),
                             (measured, pending, reserved, available))
            # En este ensayo solo hay mediciones, sin estimaciones ni ampliaciones.
            # Sumar los deltas y reconstruir lo pendiente desde cada retención original.
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                ceiling, margin = db.execute("SELECT ceiling, margin FROM budget").fetchone()
                rows = db.execute("""
                    SELECT maximum, expires_at, coalesce(sum(delta), 0), coalesce(max(final), 0)
                    FROM holds LEFT JOIN reports USING(run_id) GROUP BY holds.run_id
                """).fetchall()
            self.assertEqual(sum(used for _, _, used, _ in rows), measured)
            for expired, amount in ((True, pending), (False, reserved)):
                self.assertEqual(sum(cap - used for cap, end, used, final in rows
                                     if not final and (datetime.fromisoformat(end) <= self.now) == expired), amount)
            self.assertEqual(ceiling - margin - measured - pending - reserved, available)
            return book

        reopened(self.path, 1800, 0, 6200, 20500)
        service.now, self.now = expiry, END
        renewal = cases["O06-active"]
        self.assertEqual(service.dispatch(renewal.op, renewal.envelope)["error"]["code"], "reservation_expired")
        self.book = reopened(self.path, 1800, 6200, 0, 20500)
        self.assertEqual(reserve(self.book, "avance", 6000, session=session, extend=True).reason,
                         "reservation_expired")
        decision, reply = self.request_slot("tarde", self.fail, session=session)
        self.assertEqual((decision.reason, reply, session.used), ("reservation_expired", None, Amount(5000)))
        self.assertEqual(len(service.reservations), 1)

        self.now = START + timedelta(days=1)
        billing = replace(GRANT, starts_at=self.now, ends_at=self.now + timedelta(days=30))
        moved = Session(billing, self.book.clock)
        self.assertTrue(moved.start(FULL, trigger="person").allowed)
        self.assertEqual(reserve(self.book, "avance", 6000, session=moved, extend=True).reason,
                         "authorization_changed")
        self.assertEqual(moved.used, Amount())
        following = SharedBudget.create(self.path.with_name("siguiente.db"), limit=30000, margin=1500,
                                        agents=["agt_1", "agt_2"], clock=lambda: self.now)
        self.assertTrue(reserve(following, "avance", 2000, IRIS, session=moved, expiry=billing.ends_at).allowed)
        reopened(following.path, 0, 0, 2000, 26500)
        self.assertEqual(self.measured("avance", 2, 4200), 2400)
        self.assertEqual(self.measured("avance", 2, 4200), 0)
        self.assertEqual(self.measured("avance", 1, 1800, final=False), 0)
        original = reopened(self.path, 4200, 3000, 0, 21300)
        self.assertEqual([r["delta"] for r in original.history("avance", **VEGA)], [1800, 2400])
        current = reopened(following.path, 0, 0, 2000, 26500)
        self.assertEqual(current.history("avance", **IRIS), [])

    def test_examples_accumulate_once_and_replace_estimate(self):
        self.assertTrue(reserve(self.book, "run_v", 20000).allowed)
        self.assertTrue(reserve(self.book, "run_fix", 6000, IRIS).allowed)
        rows = json.loads((DOCS / "entregas.json").read_bytes())["usage"]
        for i, item in enumerate(rows):
            who = VEGA if item["run_id"] == "run_v" else IRIS
            payload = dict(item, **who, revision=(1, 2, 2, 1, 2, 3)[i], final=i in (1, 2, 5))
            expected = payload.pop("delta")
            self.assertEqual(self.book.report(**payload), expected)
            self.book = SharedBudget(self.path, clock=lambda: self.now)
            self.assertEqual(self.book.report(**payload), 0)
            if i in (3, 4):
                totals = self.book.balance()
                self.assertEqual(totals["unknown_runs"], int(i == 3))
                self.assertEqual(totals["estimated"], 6000 if i == 4 else 0)
                self.assertEqual((totals["pending"], totals["measured"]), (6000, 18500))
        # El reenvío tardío del cálculo del kit no restablece la estimación.
        self.assertEqual(self.book.report("run_fix", **IRIS, state="estimated", tokens=6000,
                                          source="kit", revision=2, final=False), 0)
        with self.assertRaises(ValueError):
            self.book.report("run_fix", **IRIS, state="measured", tokens=5400,
                             source="kit", revision=3, final=True)
        totals = self.book.balance()
        self.assertEqual((totals["measured"], totals["estimated"], totals["unknown_runs"],
                          totals["pending"], totals["available"]), (23900, 0, 0, 0, 4600))
        history = self.book.history("run_fix", **IRIS)
        self.assertEqual([r["source"] for r in history], [None, "kit", "environment"])
        self.assertEqual([r["tokens"] for r in history], [None, 6000, 5400])
        self.assertEqual(history[2], dict(**IRIS, run_id="run_fix", revision=3, task_id="task_cost",
                                          state="measured", source="environment", tokens=5400,
                                          final=True, reason="", delta=5400, recorded_at=START.isoformat()))

    def test_restored_budget_does_not_authorize_on_provider_estimate(self):
        # T029. Una cifra estimada no es consumo medido: no libera el máximo retenido.
        self.assertTrue(reserve(self.book, "estimada", 20000).allowed)
        self.assertTrue(reserve(self.book, "medida", 5000, IRIS).allowed)
        self.assertEqual(self.book.report("estimada", **VEGA, revision=1, state="estimated", tokens=4000,
                                          source="adapter", final=True), 0)
        self.assertEqual(self.book.report("medida", **IRIS, revision=1, state="measured", tokens=1000,
                                          source="environment", final=True), 1000)
        before = self.book.balance()
        self.assertEqual((before["measured"], before["estimated"], before["pending"], before["available"]),
                         (1000, 4000, 20000, 7500))

        # Reinicio al vencer la retención: se restaura el libro y la sesión desde disco.
        self.now = END
        self.book = SharedBudget(self.path, clock=lambda: self.now)
        later = END + timedelta(minutes=10)
        totals = self.book.balance()
        self.assertEqual((totals["measured"], totals["estimated"], totals["pending"],
                          totals["reserved"], totals["available"]), (1000, 4000, 20000, 0, 7500))
        restored = Session(GRANT, self.book.clock)
        self.assertTrue(restored.start(FULL, trigger="person").allowed)
        # Con la estimación tomada como consumo habría 23500 libres. Solo hay 7500.
        denied = reserve(self.book, "nueva", 7501, session=restored, expiry=later)
        self.assertEqual((denied.allowed, denied.reason), (False, "insufficient_shared_tokens"))
        self.assertEqual(restored.used, Amount(20000))
        self.assertEqual(reserve(self.book, "iris_nueva", 7501, IRIS, expiry=later).reason,
                         "insufficient_shared_tokens")
        with self.assertRaises(ValueError):
            self.book.history("nueva", **VEGA)

        # Una estimación menor del proveedor tampoco devuelve saldo.
        self.assertEqual(self.book.report("estimada", **VEGA, revision=2, state="estimated", tokens=3000,
                                          source="adapter", final=True, reason="Nueva estimación"), 0)
        totals = self.book.balance()
        self.assertEqual((totals["estimated"], totals["pending"], totals["available"]), (3000, 20000, 7500))
        self.assertEqual(reserve(self.book, "nueva", 7501, session=restored, expiry=later).reason,
                         "insufficient_shared_tokens")
        self.assertEqual([(r["source"], r["tokens"], r["delta"])
                          for r in self.book.history("estimada", **VEGA)],
                         [("adapter", 4000, 0), ("adapter", 3000, 0)])
        self.assertTrue(reserve(self.book, "nueva", 7500, session=restored, expiry=later).allowed)
        self.assertEqual(restored.used, Amount(27500))
        self.assertEqual(restored.remaining, (2500, None))
        self.assertEqual(self.book.balance()["available"], 0)

        # Solo la medición sustituye a la estimación y libera el resto.
        self.assertEqual(self.measured("estimada", 3, 4000, reason="Medición del entorno"), 4000)
        totals = SharedBudget(self.path, clock=lambda: self.now).balance()
        self.assertEqual((totals["measured"], totals["estimated"], totals["pending"],
                          totals["reserved"], totals["available"]), (5000, 0, 0, 7500, 16000))

    def test_estimate_during_o05_neither_refunds_nor_restores_after_restart(self):
        self.assertTrue(reserve(self.book, "previa", 23500, IRIS).allowed)
        session = Session(GRANT, self.book.clock)
        self.assertTrue(session.start(FULL, trigger="person").allowed)
        refusal = {"error": {"code": "slot_taken"}}

        def estimate_then_refuse(op, envelope):
            other = SharedBudget(self.path, clock=lambda: self.now)
            other.report("estimada", **VEGA, revision=1, state="estimated", tokens=900,
                         source="adapter", final=True)
            return refusal

        decision, reply = self.request_slot("estimada", estimate_then_refuse, session=session)
        self.assertEqual((decision.allowed, decision.reason, reply), (False, "reservation_unconfirmed", refusal))
        self.assertEqual(session.used, Amount(5000))
        before = self.book.balance()
        self.assertEqual((before["estimated"], before["pending"], before["reserved"], before["available"]),
                         (900, 5000, 23500, 0))

        self.now = END
        self.book = SharedBudget(self.path, clock=lambda: self.now)
        fresh = Session(GRANT, self.book.clock)
        self.assertTrue(fresh.start(FULL, trigger="person").allowed)
        decision, reply = self.request_slot("estimada", self.fail, session=fresh)
        self.assertEqual((decision.allowed, decision.reason, reply), (False, "reservation_unconfirmed", None))
        # La sesión restaurada conserva el máximo completo, no la cifra estimada.
        self.assertEqual(fresh.used, Amount(5000))
        later = END + timedelta(minutes=10)
        self.assertEqual(reserve(self.book, "extra", 1, IRIS, expiry=later).reason, "insufficient_shared_tokens")
        totals = self.book.balance()
        self.assertEqual((totals["estimated"], totals["pending"], totals["available"]), (900, 28500, 0))
        entry, = self.book.history("estimada", **VEGA)
        self.assertEqual((entry["state"], entry["tokens"], entry["delta"]), ("estimated", 900, 0))
        self.assertEqual(self.measured("estimada", 2, 900, reason="Medición del entorno"), 900)
        self.assertEqual(self.book.balance()["available"], 4100)

    def test_unknown_and_measured_zero_after_restart(self):
        self.assertTrue(reserve(self.book, "sin_dato", 1000).allowed)
        self.assertTrue(reserve(self.book, "cero", 2000).allowed)
        unknown = dict(state="unknown", tokens=None, source=None, revision=1, final=True)
        self.assertEqual(self.book.report("sin_dato", **VEGA, **unknown), 0)
        self.assertEqual(self.measured("cero", 1, 0, source="adapter"), 0)

        self.now = END
        self.book = SharedBudget(self.path, clock=lambda: self.now)
        missing, = self.book.history("sin_dato", **VEGA)
        zero, = self.book.history("cero", **VEGA)
        self.assertEqual((missing["state"], missing["tokens"], missing["source"]), ("unknown", None, None))
        self.assertEqual((zero["state"], zero["tokens"], zero["source"]), ("measured", 0, "adapter"))
        totals = self.book.balance()
        self.assertEqual((totals["measured"], totals["unknown_runs"], totals["pending"],
                          totals["reserved"], totals["available"]), (0, 1, 1000, 0, 27500))
        # Ambos incrementos son cero. Solo una medición libera el máximo pendiente.
        self.assertEqual(self.measured("sin_dato", 2, 0, reason="Medición recibida al volver"), 0)
        self.assertEqual(self.book.report("sin_dato", **VEGA, **unknown), 0)
        totals = SharedBudget(self.path, clock=lambda: self.now).balance()
        self.assertEqual((totals["unknown_runs"], totals["pending"], totals["available"]), (0, 0, 28500))

    def test_correction_after_release_suspends_reservations(self):
        self.assertTrue(reserve(self.book, "v", 20000).allowed)
        self.assertEqual(self.measured("v", 1, 5000), 5000)
        self.assertTrue(reserve(self.book, "i", 23000, IRIS).allowed)
        with self.assertRaises(ValueError):
            self.measured("v", 2, 10000)
        self.assertEqual(self.measured("v", 2, 10000, reason="Caché", source="adapter"), 5000)
        self.assertEqual(self.book.balance()["excess"], 4500)
        self.assertEqual(reserve(self.book, "new", 1).reason, "budget_exceeded")
        self.assertEqual(self.measured("v", 3, 4000, reason="Lectura corregida"), -6000)
        self.assertEqual(self.measured("v", 1, 5000), 0)
        self.assertEqual(self.book.balance()["available"], 1500)
        self.assertTrue(reserve(self.book, "new", 1500).allowed)
        history = self.book.history("v", **VEGA)
        self.assertEqual([row["delta"] for row in history], [5000, 5000, -6000])
        self.assertEqual(history[1]["reason"], "Caché")
        self.assertEqual(history[1]["source"], "adapter")

    def test_extension_and_ownership(self):
        session = Session(GRANT, self.book.clock)
        self.assertTrue(session.start(FULL, trigger="person").allowed)
        self.assertTrue(reserve(self.book, "v", 1000, session=session).allowed)
        self.assertFalse(reserve(self.book, "v", 1000, session=session).allowed)
        with self.assertRaises(ValueError):
            reserve(self.book, "v", 2000, session=session)
        self.assertTrue(reserve(self.book, "v", 2000, session=session, extend=True).allowed)
        self.assertEqual(session.used, Amount(2000))
        self.assertEqual(self.book.balance()["reserved"], 2000)
        for other in (IRIS, dict(VEGA, session_id="otro"), dict(VEGA, agent_id="ajeno")):
            with self.assertRaises(PermissionError):
                reserve(self.book, "v", 2000, other)
            with self.assertRaises(PermissionError):
                self.book.report("v", **other, revision=1, state="measured", source="environment",
                                 tokens=0, final=True)
            with self.assertRaises(PermissionError):
                self.book.history("v", **other)
        with self.assertRaises(PermissionError):
            reserve(self.book, "new", 1, dict(IRIS, agent_id="otro"))
        self.assertEqual(self.measured("v", 1, 0), 0)
        self.assertEqual(reserve(self.book, "v", 3000, extend=True).reason, "run_closed")
        self.assertEqual(self.book.balance()["available"], 28500)

    def test_unknown_revision_preserves_missing_source(self):
        self.assertTrue(reserve(self.book, "sin_dato", 100).allowed)
        unknown = dict(state="unknown", tokens=None, source=None, final=True)
        self.book.report("sin_dato", **VEGA, **unknown, revision=1)
        revision = dict(unknown, revision=2, reason="Sigue sin medición")
        with self.assertRaises(ValueError):
            self.book.report("sin_dato", **VEGA, **dict(revision, source="adapter"))
        self.assertEqual(self.book.report("sin_dato", **VEGA, **revision), 0)
        self.assertEqual(self.book.balance()["pending"], 100)

    def test_invalid_reports_do_not_change_usage(self):
        self.assertTrue(reserve(self.book, "v", 100).allowed)
        self.measured("v", 1, 101)
        self.assertEqual(self.book.balance()["overrun"], 1)
        self.assertEqual(reserve(self.book, "other", 10).reason, "budget_exceeded")
        for rev, tokens in ((1, 100), (3, 102), (True, 0), (2, False), (2, -1), (2, 2.5)):
            with self.assertRaises(ValueError):
                self.measured("v", rev, tokens, reason="Corrección")
        with self.assertRaises(ValueError):
            self.measured("v", 2, 50, reason="Corrección", source=" ")
        with self.assertRaises(ValueError):
            self.book.report("v", **VEGA, revision=2, state="unknown", source=None,
                             tokens=None, final=True, reason="Corrección")
        self.assertEqual(len(self.book.history("v", **VEGA)), 1)
        self.assertEqual(self.book.balance()["measured"], 101)

    def test_session_and_shared_limits_are_both_binding(self):
        session = Session(replace(GRANT, token_limit=500, save=Amount(50)), self.book.clock)
        self.assertTrue(session.start(FULL, trigger="person").allowed)
        with self.assertRaises(ValueError):
            reserve(self.book, "v", 1, session=object())
        self.assertEqual(reserve(self.book, "v", 451, session=session).reason, "insufficient_tokens")
        self.assertFalse(reserve(self.book, "v", 450, session=session, duration=timedelta(hours=1)).allowed)
        self.assertEqual(session.used, Amount())
        self.assertEqual(self.book.balance()["reserved"], 0)
        self.assertTrue(reserve(self.book, "v", 450, session=session).allowed)
        self.assertEqual(reserve(self.book, "new", 1, session=session).reason, "token_limit")
        self.assertEqual(self.book.balance()["reserved"], 450)
        self.now = END
        self.assertEqual(reserve(self.book, "later", 1, session=session).reason, "token_limit")
        self.assertEqual(self.book.balance()["pending"], 450)

    def test_private_ledger_does_not_recreate_or_follow_a_link(self):
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(FileExistsError):
            SharedBudget.create(self.path, limit=1, margin=0, agents=["agt_1"])
        link = self.path.with_name("link")
        with self.assertRaises(FileNotFoundError):
            SharedBudget(link).balance()
        link.symlink_to(self.path)
        with self.assertRaises(PermissionError):
            SharedBudget(link).balance()
        self.path.parent.chmod(0o710)
        with self.assertRaises(PermissionError):
            self.book.balance()

    def test_restore_authorization_after_restart(self):
        grant = replace(GRANT, token_limit=500, cost_limit_micros=50, save=Amount(50, 5))
        env = Environment(FULL.checked | {"hard_cost_cap"})

        def step(uid, amount, *, authorization=grant, extend=False):
            book = SharedBudget(self.path, clock=lambda: self.now)
            local = Session(authorization, book.clock)
            self.assertTrue(local.start(env, trigger="person").allowed)
            return book.reserve(run_id=uid, **VEGA, task_id="task_cost", session=local, env=env,
                                maximum=amount, expires_at=END, extend=extend)

        self.assertTrue(step("r1", Amount(440, 44)).allowed)
        self.assertEqual(step("r2", Amount(5, 2)).reason, "insufficient_cost")
        self.assertEqual(step("r2", Amount(15, 0)).reason, "insufficient_tokens")
        self.assertTrue(step("r1", Amount(450, 45), extend=True).allowed)
        self.assertEqual(step("r1", Amount(900, 90), extend=True).reason, "token_limit")
        self.assertEqual(step("r2", Amount(450, 45)).reason, "token_limit")
        self.assertEqual(step("r2", Amount(450, 0),
                              authorization=replace(grant, token_limit=1000)).reason, "authorization_changed")
        self.assertEqual(self.book.balance()["reserved"], 450)

    def test_failed_transaction_leaves_both_balances_intact(self):
        grant = replace(GRANT, token_limit=500, save=Amount(50))
        local = Session(grant, self.book.clock)
        self.assertTrue(local.start(FULL, trigger="person").allowed)
        with self.book._transaction() as db:
            db.execute("""CREATE TRIGGER abort_hold BEFORE INSERT ON holds
                          BEGIN SELECT RAISE(ABORT, 'fallo de ensayo'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            reserve(self.book, "r1", 450, session=local)
        self.assertEqual(local.used, Amount())
        self.assertEqual(self.book.balance()["reserved"], 0)
        with self.book._transaction() as db:
            db.execute("DROP TRIGGER abort_hold")
        self.assertTrue(reserve(self.book, "r1", 450, session=local).allowed)

    def test_expiry_during_check_and_clock_reversal(self):
        self.assertTrue(reserve(self.book, "r1", 100).allowed)
        before = END - timedelta(seconds=1)
        readings = iter((START, before, END))
        clock = lambda: next(readings, END)
        local = Session(GRANT, clock)
        self.assertTrue(local.start(FULL, trigger="person").allowed)
        book = SharedBudget(self.path, clock=clock)
        self.assertEqual(reserve(book, "r2", 50, session=local).reason, "reservation_expired")
        self.assertEqual(local.used, Amount(100))
        book = SharedBudget(self.path, clock=lambda: before)
        self.assertEqual(reserve(book, "r1", 200, extend=True).reason, "clock_reversed")
        self.assertEqual(book.balance()["pending"], 100)
        self.assertEqual(book.balance()["reserved"], 0)

    def test_first_stop_at_last_budget_check(self):
        # El tope de tiempo se alcanza entre consultar el saldo y apartarlo.
        grant = replace(GRANT, ends_at=END, save_time=timedelta(minutes=2))
        readings = iter((START, START, START, END - grant.save_time))
        book = SharedBudget(self.path, clock=lambda: next(readings, END))
        local = Session(grant, book.clock)
        self.assertTrue(local.start(FULL, trigger="person").allowed)
        self.assertEqual(reserve(book, "a", 1, session=local).reason, "time_limit")
        self.assertEqual(reserve(book, "b", 1, session=local).reason, "time_limit")
        self.assertEqual(local.stop_reason, "time_limit")
        self.assertEqual(local.used, Amount())
        self.assertEqual(book.balance()["available"], 28500)

    def test_time_seen_by_session_is_also_monotonic_across_processes(self):
        self.assertTrue(reserve(self.book, "r1", 100).allowed)
        before = END - timedelta(seconds=1)
        readings = iter((START, before, END, before))
        clock = lambda: next(readings, before)
        book = SharedBudget(self.path, clock=clock)
        self.assertEqual(reserve(book, "r2", 50).reason, "clock_reversed")
        book = SharedBudget(self.path, clock=lambda: before)
        self.assertEqual(reserve(book, "r1", 200, extend=True).reason, "clock_reversed")
        self.assertEqual(book.balance()["pending"], 100)

    def test_lost_reply_and_close_keep_held_apart_from_consumed(self):
        case = next(item for item in examples() if item.id == "O05-first")
        service = prepare(case)
        session = Session(GRANT, self.book.clock)
        self.assertTrue(session.start(FULL, trigger="person").allowed)
        self.assertTrue(reserve(self.book, "held", 2000, session=session).allowed)

        def lose_reply(op, envelope):
            self.assertEqual(service.dispatch(op, envelope), case.expected)
            raise ConnectionAbortedError("Respuesta perdida tras registrar la plaza")

        with self.assertRaises(ConnectionAbortedError):
            self.request_slot("lost", lose_reply, session=session)
        decision, _ = self.request_slot("refused", lambda *_: {"error": {"code": "slot_taken"}},
                                        session=session)
        self.assertEqual((decision.allowed, decision.reason), (False, "slot_taken"))
        self.assertEqual(session.used, Amount(7000))
        before = self.book.balance()
        self.assertEqual((before["measured"], before["pending"], before["reserved"], before["available"]),
                         (0, 5000, 2000, 21500))
        self.assertEqual(self.book.history("lost", **VEGA), [])
        with self.assertRaises(PermissionError):
            self.book.history("lost", **IRIS)
        self.book.control(**VEGA, action="close")
        self.book = SharedBudget(self.path, clock=lambda: self.now)
        for run in ("after", "lost"):
            decision, reply = self.request_slot(run, self.fail, session=session)
            self.assertEqual((decision.allowed, decision.reason, reply), (False, "closed", None))
        self.assertEqual(reserve(self.book, "held", 3000, session=session, extend=True).reason, "closed")
        self.assertEqual(reserve(self.book, "fresh", 1).reason, "closed")
        self.assertEqual(len(service.reservations), 1)
        self.assertEqual(self.book.balance(), before)
        with self.assertRaises(ValueError):
            self.book.history("after", **VEGA)

        self.assertEqual(self.measured("held", 1, 1200), 1200)
        self.book.report("lost", **VEGA, revision=1, state="unknown", tokens=None, source=None, final=True)
        totals = self.book.balance()
        self.assertEqual((totals["measured"], totals["pending"], totals["reserved"], totals["available"],
                          totals["unknown_runs"]), (1200, 5000, 0, 22300, 1))
        self.assertEqual(session.used, Amount(7000))

    def test_close_during_o05_neither_authorizes_nor_refunds(self):
        case = next(item for item in examples() if item.id == "O05-first")
        service = prepare(case)
        other = SharedBudget(self.path, clock=lambda: self.now)
        for who, run, tokens in ((VEGA, "closing", 5000), (IRIS, "iris_closing", 3000)):
            session = Session(GRANT, self.book.clock)
            self.assertTrue(session.start(FULL, trigger="person").allowed)
            envelope = dict(case.envelope, input=dict(case.envelope["input"], session_id=who["session_id"]))
            denied = {"error": {"code": "slot_taken"}}

            def close_first(op, sent):
                other.control(**who, action="close")
                return service.dispatch(op, sent) if who == VEGA else denied

            options = dict(run_id=run, agent_id=who["agent_id"], session=session, env=FULL,
                           maximum=Amount(tokens), expires_at=END, envelope=envelope)
            decision, reply = self.book.reserve_task(**options, dispatch=close_first)
            self.assertEqual(reply, case.expected if who == VEGA else denied)
            self.assertEqual((decision.allowed, decision.reason), (False, "closed"))
            self.assertEqual(session.used, Amount(tokens))
            self.book = SharedBudget(self.path, clock=lambda: self.now)
            decision, reply = self.book.reserve_task(**options, dispatch=self.fail)
            self.assertEqual((decision.allowed, decision.reason, reply), (False, "closed", None))
            self.assertEqual(self.book.history(run, **who), [])
            totals = self.book.balance()
            held = 5000 if who == VEGA else 8000
            self.assertEqual((totals["measured"], totals["pending"], totals["reserved"], totals["available"]),
                             (0, held, 0, 28500 - held))

    def test_pause_and_close_across_sessions(self):
        self.assertTrue(reserve(self.book, "r1", 100).allowed)
        other = SharedBudget(self.path, clock=lambda: self.now)
        with self.assertRaises(PermissionError):
            other.control(**dict(VEGA, agent_id="agt_2"), action="close")
        other.control(**VEGA, action="pause")
        self.assertEqual(reserve(self.book, "r2", 100).reason, "paused")
        with self.assertRaises(PermissionError):
            self.book.control(**VEGA, action="resume")
        self.book.control(**VEGA, action="resume", authorized=True)
        self.assertTrue(reserve(other, "r2", 100).allowed)
        self.book.control(**VEGA, action="close")
        self.assertEqual(reserve(other, "r3", 100).reason, "closed")
        with self.assertRaises(ValueError):
            other.control(**VEGA, action="resume", authorized=True)
        self.assertEqual(self.measured("r1", 1, 90), 90)
        self.assertEqual(other.balance()["measured"], 90)

    def test_report_rejects_unshareable_labels_before_storage(self):
        from kit.nucleo.contadores import counters
        with self.assertRaises(ValueError):
            reserve(self.book, "a" * 129, 100)
        self.assertTrue(reserve(self.book, "r1", 100).allowed)
        with self.assertRaises(ValueError):
            self.measured("r1", 1, 12, source="etiqueta privada")
        self.assertEqual(self.measured("r1", 1, 12), 12)
        entry, = self.book.history("r1", **VEGA)
        for change in ({"run_id": "texto libre"}, {"source": "etiqueta privada"}, {"final": "privado"}):
            with self.assertRaises(ValueError):
                counters(entry | change)
