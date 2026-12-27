"""T022. Reloj y consumos ficticios, sin proveedores, red ni reservas reales."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from types import SimpleNamespace
from datetime import UTC, datetime, timedelta, timezone
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import kit
from kit.cliente import LeafChanged, LeafList
from kit.nucleo.limites import Amount, Environment, Grant, Session


START = datetime(2026, 12, 14, 20, tzinfo=timezone(timedelta(hours=-5)))
HOUR = timedelta(hours=1)
SECOND = timedelta(seconds=1)
CATALOG = Path(kit.__file__).resolve().parents[1] / "docs/protocolo/catalogo.json"
# Adaptador ficticio para probar éxitos ausentes en las fichas de T019.
FULL = Environment(frozenset({
    "one_off", "scheduled_app_open", "scheduled_app_closed", "continuous_app_open",
    "hard_token_cap", "hard_cost_cap", "duration_limit", "gpu", "sandbox",
}))


class LimitTests(unittest.TestCase):
    def setUp(self):
        self.now = START
        self.grant = Grant(mode="one_off", selection="autonomous", authorized=True,
                           starts_at=START, ends_at=START + HOUR,
                           tasks=frozenset({"P30", "P31"}), token_limit=1000,
                           cost_limit_micros=310000, save=Amount(100, 10000),
                           save_time=10 * SECOND)

    def session(self, **changes):
        return Session(replace(self.grant, **changes), lambda: self.now)

    def started(self, **changes):
        session = self.session(**changes)
        self.assertTrue(session.start(FULL, trigger="person").allowed)
        return session

    def test_manual_leaf_choice_does_not_follow_list_order(self):
        first = dict(question_id="P2", event_id="ev2", leaf_cut=12, task_id="a", task_version="t1",
                     target_version="V1", skill="observación", role="check", estimated_minutes=10,
                     estimated_tokens=300)
        second = dict(first, question_id="P3", event_id="ev3", task_id="b", target_version="V3",
                      task_version="t2", skill="inventario")
        view = dict(project_id="salas", leaves=[first, second])
        menu = LeafList("salas", view)
        self.assertEqual(menu.status, "awaiting_selection")
        self.assertEqual([row.skill for row in menu.leaves], ["observación", "inventario"])
        session = self.started(selection="manual", tasks=frozenset({"a", "b"}))
        for code in (None, "", "P1", 0):
            self.assertIsNone(menu.choose(code, refresh=lambda: self.fail("Sin elección no hay consulta")))
        # La retirada de la tarea b no permite aceptar a, ni siquiera si queda sola.
        self.assertIsNone(menu.choose("P3", refresh=lambda: dict(view, leaves=[first])))
        for task in ("a", "b"):
            self.assertEqual(session.take(FULL, task, Amount(1)).reason, "awaiting_selection")
        empty = LeafList("salas", dict(view, leaves=[]))
        self.assertEqual(empty.status, "waiting")
        self.assertIsNone(empty.choose("P3", refresh=lambda: self.fail("Esperar no inicia trabajo")))
        picked = menu.choose("P3", refresh=lambda: dict(view, leaves=[second, first]))
        self.assertEqual((picked.task_id, picked.event_id, picked.task_version, picked.target_version),
                         ("b", "ev3", "t2", "V3"))
        session.select(picked.task_id)
        self.assertTrue(session.check(FULL, "b").allowed)
        self.assertFalse(session.check(FULL, "a").allowed)
        self.assertEqual(session.used, Amount())

    def test_leaf_choice_rechecks_project_version_and_conditions(self):
        row = dict(question_id="P8", event_id="evento", leaf_cut=18, task_id="a", task_version="t2",
                   target_version="V3", skill="cálculo", role="check", estimated_minutes=12, estimated_tokens=300)
        view = dict(project_id="recinto", leaves=[row])
        menu = LeafList("recinto", view)
        for change in (dict(event_id="otro"), dict(task_version="t3"), dict(target_version="V4"),
                       dict(leaf_cut=19), dict(skill="archivo"), dict(task_id="otra"), dict(role="review"),
                       dict(estimated_minutes=13), dict(estimated_tokens=310)):
            with self.subTest(change=change), self.assertRaises(LeafChanged):
                menu.choose("P8", refresh=lambda: dict(view, leaves=[row | change]))
        for invalid in (dict(view, project_id="otro"), dict(view, leaves=[row, row]),
                        dict(view, leaves=[dict(row, project_id="otro")]), dict(view, leaves=[{}]),
                        dict(view, leaves=[dict(row, estimated_minutes=True)]), {}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                menu.choose("P8", refresh=lambda: invalid)
        row["skill"] = "otro"
        with self.assertRaises(LeafChanged):
            menu.choose("P8", refresh=lambda: view)
        self.assertEqual(menu.leaves[0].skill, "cálculo")

    def test_catalog_does_not_promise_token_cap_or_schedule(self):
        for profile in json.loads(CATALOG.read_bytes())["kits"]:
            with self.subTest(profile=profile["kit_id"]):
                empty = Environment.from_profile(profile, set())
                self.assertFalse(self.session().start(empty, trigger="person").allowed)
                checks = {"one_off", "token_measurement_end_only", "hard_token_cap",
                          "scheduled_app_closed"}
                env = Environment.from_profile(profile, checks)
                self.assertNotIn("hard_token_cap", env.checked)
                self.assertNotIn("scheduled_app_closed", env.checked)
                session = self.session(token_limit=30000, cost_limit_micros=None, save=Amount())
                decision = session.start(env, trigger="person")
                self.assertFalse(decision.allowed)
                self.assertEqual(decision.reason, "tokens_end_only")
                self.assertIn("lectura pública", decision.alternative)
                self.assertFalse(session.check(env, "P30").allowed)
                self.assertEqual(session.used, Amount())
                closed = replace(env, app_open=False)
                self.assertFalse(self.session(mode="scheduled").start(closed, trigger="schedule").allowed)

    def test_alternative_requires_new_authorization(self):
        profile = next(p for p in json.loads(CATALOG.read_bytes())["kits"] if p["kit_id"] == "specific")
        env = Environment.from_profile(profile, {"one_off", "duration_limit", "token_measurement_end_only"})
        session = self.session(cost_limit_micros=None, save=Amount())
        decision = session.start(env, trigger="person")
        self.assertEqual(decision.reason, "tokens_end_only")
        self.assertIn("al terminar", decision.alternative)
        self.assertIn("autorización", decision.alternative)
        self.assertIn("duración", decision.alternative)
        self.assertFalse(session.take(env, "P30", Amount(1)).allowed)
        self.assertEqual(session.grant.token_limit, 1000)
        alternative = session.grant.duration_alternative()
        self.assertFalse(alternative.authorized)
        self.assertEqual(Session(alternative, lambda: self.now).start(env, trigger="person").reason,
                         "not_authorized")
        self.assertFalse(session.permits(env, "P30", "reserve_task"))
        changed = Session(replace(alternative, authorized=True), lambda: self.now)
        self.assertTrue(changed.start(env, trigger="person").allowed)
        self.assertTrue(changed.take(env, "P30", Amount(1)).allowed)
        self.now += HOUR
        self.assertEqual(changed.check(env, "P30").reason, "time_limit")

    def test_alternative_keeps_cost_scope_and_original_deadline(self):
        proposal = self.grant.duration_alternative()
        self.assertEqual(proposal, replace(self.grant, token_limit=None, authorized=False,
                                           save=Amount(cost_micros=10000)))
        with self.assertRaises(ValueError):
            replace(proposal, authorized=1)
        with self.assertRaises(ValueError):
            replace(self.grant, ends_at=None, save_time=timedelta()).duration_alternative()
        approved = Session(replace(proposal, authorized=True), lambda: self.now)
        env = Environment(frozenset({"one_off", "duration_limit", "token_measurement_end_only"}))
        self.assertEqual(approved.start(env, trigger="person").reason, "cost_cap_unavailable")
        self.now += HOUR - self.grant.save_time
        self.assertEqual(approved.start(FULL, trigger="person").reason, "time_limit")

    def test_duration_offer_requires_a_usable_window_and_cost_cap(self):
        end_only = frozenset({"one_off", "duration_limit", "token_measurement_end_only", "sandbox"})
        for session, capabilities, reason in (
            (self.session(), end_only, "tokens_end_only"),
            (self.session(), end_only | {"hard_token_cap"}, "cost_cap_unavailable"),
            (self.session(ends_at=None, save_time=timedelta()), end_only | {"hard_cost_cap"}, "tokens_end_only"),
        ):
            with self.subTest(reason=reason, end=session.grant.ends_at):
                env = Environment(capabilities)
                decision = session.start(env, trigger="person")
                self.assertEqual(decision.reason, reason)
                self.assertIn("lectura pública", decision.alternative)
                self.assertNotIn("duración", decision.alternative)
                self.assertFalse(session.permits(env, "P30", "reserve_task"))
                self.assertEqual(session.used, Amount())

        env = Environment(end_only | {"hard_cost_cap"})
        original = self.session(permissions=frozenset({"sandbox"}))
        self.assertIn("duración", original.start(env, trigger="person").alternative)
        grant = original.grant.duration_alternative()
        self.assertFalse(Session(grant, lambda: self.now).start(env, trigger="person").allowed)
        changed = Session(replace(grant, authorized=True), lambda: self.now)
        self.assertTrue(changed.start(env, trigger="person").allowed)
        for task, cost, reason in (("P30", 300000, "ready"), ("P31", 300001, "insufficient_cost")):
            status = changed.check(env, task, needs=grant.permissions, maximum=Amount(cost_micros=cost))
            self.assertEqual(status.reason, reason)
        self.assertEqual(changed.used, Amount())

    def test_reservation_checks_current_effort_without_spending_the_estimate(self):
        session = self.started(selection="manual")
        task = "P30"
        session.select(task)
        self.assertTrue(session.take(FULL, task, Amount(100, 7)).allowed)
        for invalid in (-1, True, 20.5):
            with self.assertRaises(ValueError):
                session.permits(FULL, task, "reserve_task", estimated_tokens=invalid)
        params = dict(minutes=10, estimated_tokens=800)
        self.assertFalse(session.permits(FULL, "P31", "reserve_task", **params))
        self.assertFalse(session.permits(FULL, task, "reserve_task", minutes=10, estimated_tokens=801))
        self.now = START + HOUR - self.grant.save_time - timedelta(minutes=10)
        self.assertTrue(session.permits(FULL, task, "reserve_task", **params))
        self.now += SECOND
        self.assertFalse(session.permits(FULL, task, "reserve_task", **params))
        self.assertIsNone(session.stop_reason)
        self.assertEqual(session.used, Amount(100, 7))
        self.now = START + HOUR - self.grant.save_time
        self.assertFalse(session.permits(FULL, task, "renew_reservation"))
        self.assertEqual(session.stop_reason, "time_limit")
        for op in ("save_progress", "release_task", "get_outcome", "close_session"):
            self.assertTrue(session.permits(FULL, task, op))
        session.finish()
        self.assertEqual(session.stop_reason, "time_limit")
        self.assertFalse(session.permits(FULL, task, "close_session"))

    def test_six_combinations_and_triggers(self):
        for mode, trigger in (("one_off", "person"), ("scheduled", "schedule"),
                              ("continuous", "available")):
            for selection in ("manual", "autonomous"):
                with self.subTest(mode=mode, selection=selection):
                    pending = self.session(mode=mode, selection=selection, authorized=False)
                    self.assertFalse(pending.start(FULL, trigger=trigger).allowed)
                    session = self.session(mode=mode, selection=selection)
                    self.assertFalse(session.start(FULL, trigger="notice").allowed)
                    self.assertTrue(session.start(FULL, trigger=trigger).allowed)
                    self.assertFalse(session.check(FULL, "P99").allowed)
                    if selection == "manual":
                        self.assertEqual(session.check(FULL, "P30").reason, "awaiting_selection")
                        session.select("P30")
                        self.assertFalse(session.check(FULL, "P31").allowed)
                    self.assertTrue(session.take(FULL, "P30", Amount(250)).allowed)
                    if selection == "manual":
                        session.select("P31")
                    self.assertTrue(session.take(FULL, "P31", Amount(100)).allowed)
                    self.assertEqual(session.remaining[0], 550)
                    session.finish()
                    self.assertFalse(session.start(FULL, trigger=trigger).allowed)
                    self.assertFalse(session.check(FULL, "P31").allowed)

    def test_denial_at_expiry_prevents_reopening_the_closing_margin(self):
        for first, paused in (("reserve_task", False), ("reserve_task", True), ("get_outcome", True)):
            with self.subTest(first=first, paused=paused):
                self.now = START
                session = self.started(save_time=120 * SECOND)
                self.now = START + HOUR - 120 * SECOND
                self.assertTrue(session.permits(FULL, "P30", "get_outcome"))
                self.assertEqual(session.stop_reason, "time_limit")
                if paused:
                    session.pause()
                self.now = START + HOUR
                self.assertFalse(session.permits(FULL, "P30", first))
                # La reconexión devuelve una lectura atrasada del reloj local.
                self.now -= SECOND
                session.resume(authorized=True)
                for op in ("save_progress", "release_task", "get_outcome", "close_session"):
                    self.assertFalse(session.permits(FULL, "P30", op), op)
                self.assertEqual(session.stop_reason, "time_limit")

    def test_closing_after_pause_keeps_first_limit_and_original_deadline(self):
        task = "P30"
        session = self.started(permissions=frozenset({"sandbox"}))
        spent = Amount(900, 7)
        self.assertTrue(session.take(FULL, task, spent, needs={"sandbox"}).allowed)
        reduced = replace(FULL, checked=FULL.checked - {"sandbox"})
        closing = ("save_progress", "release_task", "get_outcome", "close_session")
        session.pause()
        self.now += SECOND
        for operation in closing:
            self.assertFalse(session.permits(reduced, task, operation))
        session.resume(authorized=True)
        self.now = START + HOUR - SECOND
        for operation in closing:
            self.assertTrue(session.permits(reduced, task, operation))
        self.assertFalse(session.permits(reduced, task, "reserve_task"))
        self.now = START + HOUR
        for operation in closing:
            self.assertFalse(session.permits(reduced, task, operation))
        self.assertEqual((session.stop_reason, session.used), ("token_limit", spent))

    def test_scheduled_window_and_clock(self):
        session = self.session(mode="scheduled")
        self.now = START - SECOND
        self.assertFalse(session.start(FULL, trigger="notice").allowed)
        self.assertEqual(session.start(FULL, trigger="schedule").reason, "outside_schedule")
        self.now = START.astimezone(UTC)
        closed = replace(FULL, app_open=False)
        self.assertTrue(session.start(closed, trigger="schedule").allowed)
        self.now -= SECOND
        self.assertEqual(session.check(closed, "P30").reason, "clock_reversed")
        self.now = START + HOUR - 11 * SECOND
        self.assertTrue(session.check(closed, "P30", duration=SECOND).allowed)
        self.assertEqual(session.check(closed, "P30", duration=SECOND * 2).reason, "insufficient_time")
        self.now += SECOND
        self.assertEqual(session.check(closed, "P30").reason, "time_limit")
        self.now += HOUR
        self.assertFalse(session.start(closed, trigger="notice").allowed)
        self.assertFalse(session.check(closed, "P30").allowed)

    def test_continuous_requires_open_app_and_explicit_resume(self):
        session = self.session(mode="continuous", idle_only=True)
        idle = replace(FULL, idle=True)
        self.assertFalse(session.start(replace(idle, app_open=False), trigger="available").allowed)
        self.assertTrue(session.start(idle, trigger="available").allowed)
        self.assertTrue(session.take(idle, "P30", Amount(5)).allowed)
        self.assertEqual(session.check(FULL, "P30").reason, "device_busy")
        self.assertTrue(session.check(idle, "P30").allowed)
        session.pause()
        self.assertFalse(session.start(idle, trigger="notice").allowed)
        session.resume()
        self.assertEqual(session.check(idle, "P30").reason, "paused")
        session.resume(authorized=True)
        self.assertEqual(session.remaining[0], 895)
        self.assertEqual(session.check(replace(idle, app_open=False), "P30").reason, "app_closed")
        self.assertTrue(session.check(idle, "P30").allowed)

    def test_end_only_measurement_does_not_disable_a_separate_limiter(self):
        limited = Environment(FULL.checked | {"token_measurement_end_only"})
        session = self.session()
        self.assertTrue(session.start(limited, trigger="person").allowed)
        self.assertTrue(session.take(limited, "P30", Amount(899)).allowed)
        end_only = Environment(limited.checked - {"hard_token_cap"})
        self.assertEqual(session.take(end_only, "P30", Amount(1)).reason, "tokens_end_only")
        self.assertEqual(session.remaining[0], 1)
        self.assertTrue(session.take(limited, "P30", Amount(1)).allowed)
        self.assertEqual(session.check(limited, "P30").reason, "token_limit")

    def test_first_limit_and_margin(self):
        for amount, reason in ((Amount(900, 1), "token_limit"), (Amount(1, 300000), "cost_limit")):
            with self.subTest(reason=reason):
                self.now = START
                session = self.started()
                self.assertTrue(session.take(FULL, "P30", amount).allowed)
                self.assertEqual(session.stop_reason, reason)
                self.assertFalse(session.permits(FULL, "P30", "reserve_task"))
                self.assertTrue(session.permits(FULL, "P30", "close_session"))
                session.finish()
                self.assertFalse(session.permits(FULL, "P30", "close_session"))
                self.now += HOUR
                denied = session.take(FULL, "P31", Amount(1, 1))
                self.assertFalse(denied.allowed)
                self.assertEqual(denied.reason, reason)
                self.assertEqual(session.stop_reason, reason)
                self.assertEqual(session.used, amount)
        self.now = START
        session = self.started()
        self.now += HOUR
        self.assertEqual(session.take(FULL, "P31", Amount(900, 300000)).reason, "time_limit")
        self.assertEqual(session.used, Amount())

    def test_millionths_exact_and_oversized_step_does_not_spend(self):
        session = self.started()
        self.assertEqual(session.remaining, (900, 300000))
        self.assertEqual(session.take(FULL, "P30", Amount(901, 1)).reason, "insufficient_tokens")
        self.assertTrue(session.take(FULL, "P30", Amount(1, 100000)).allowed)
        self.assertEqual(session.take(FULL, "P30", Amount(1, 200001)).reason, "insufficient_cost")
        self.assertEqual(session.remaining, (899, 200000))
        self.assertTrue(session.take(FULL, "P30", Amount(1, 200000)).allowed)
        self.assertEqual(session.remaining, (898, 0))
        self.assertEqual(session.check(FULL, "P30").reason, "cost_limit")

    def test_unchecked_profile_requires_local_check_and_permission(self):
        caps = dict.fromkeys(FULL.checked, "verified")
        profile = dict(capabilities=dict(caps, gpu="unchecked"))
        declared = Environment.from_profile(profile, FULL.checked - {"gpu"})
        verified = Environment.from_profile(profile, FULL.checked)
        session = self.started(permissions=frozenset({"gpu"}))
        denied = session.take(declared, "P30", Amount(1), needs={"gpu"})
        self.assertEqual(denied.reason, "capability_unavailable")
        self.assertEqual(session.used, Amount())
        other = self.started()
        self.assertEqual(other.take(verified, "P30", Amount(1), needs={"gpu"}).reason, "permission_denied")
        self.assertEqual(other.used, Amount())
        self.assertTrue(session.take(verified, "P30", Amount(1), needs={"gpu"}).allowed)
        self.assertEqual(session.used, Amount(1))

    def test_missing_capability_pauses_only_affected_work(self):
        session = self.started(permissions=frozenset({"sandbox"}))
        for feature, reason in (("hard_token_cap", "token_cap_unavailable"),
                                ("duration_limit", "duration_unavailable"),
                                ("hard_cost_cap", "cost_cap_unavailable"),
                                ("one_off", "mode_unavailable")):
            with self.subTest(feature=feature):
                reduced = Environment(FULL.checked - {feature})
                denied = session.take(reduced, "P30", Amount(1))
                self.assertFalse(denied.allowed)
                self.assertEqual(denied.reason, reason)
                self.assertEqual(session.used, Amount())
        self.assertEqual(session.check(FULL, "P30", needs={"gpu"}).reason, "permission_denied")
        no_isolation = Environment(FULL.checked - {"sandbox"})
        self.assertEqual(session.check(no_isolation, "P30", needs={"sandbox"}).reason,
                         "capability_unavailable")
        self.assertTrue(session.check(no_isolation, "P30").allowed)
        self.assertTrue(session.check(FULL, "P30", needs={"sandbox"}).allowed)

    def test_malformed_or_exhausted_grant(self):
        for false_amount in (SimpleNamespace(tokens=-500, cost_micros=0),
                             SimpleNamespace(tokens=float("nan"), cost_micros=0)):
            with self.assertRaises(ValueError):
                self.session(save=false_amount)
            with self.assertRaises(ValueError):
                self.started().take(FULL, "P30", false_amount)
        with self.assertRaises(ValueError):
            self.session(tasks=frozenset({None}), selection="manual")
        with self.assertRaises(ValueError):
            self.session(idle_only=None)
        with self.assertRaises(ValueError):
            Environment.from_profile(json.loads(CATALOG.read_bytes())["kits"][0], {"one_off": False})
        for invalid in (-1, 1.1, True):
            with self.assertRaises(ValueError):
                Amount(cost_micros=invalid)
            with self.assertRaises(ValueError):
                self.session(token_limit=invalid)
        with self.assertRaises(ValueError):
            self.session(starts_at=START.replace(tzinfo=None))
        with self.assertRaises(ValueError):
            self.session(ends_at=None, mode="scheduled", save_time=timedelta())
        with self.assertRaises(ValueError):
            Environment("one_off,hard_token_cap")
        self.assertEqual(self.session(token_limit=100).start(FULL, trigger="person").reason, "token_limit")
        self.assertEqual(self.session(cost_limit_micros=10000).start(FULL, trigger="person").reason,
                         "cost_limit")

    def test_local_sessions_keep_separate_balances(self):
        first, second = self.started(), self.started()
        self.assertTrue(first.take(FULL, "P30", Amount(900)).allowed)
        self.assertEqual(first.stop_reason, "token_limit")
        self.assertEqual(second.remaining, (900, 300000))
        self.assertIsNone(second.stop_reason)
        self.assertTrue(second.take(FULL, "P30", Amount(1, 500)).allowed)
        self.assertEqual(first.used, Amount(900))
        self.assertEqual(second.remaining, (899, 299500))

    def test_one_off_and_scheduled_same_profile_expiry_and_resume(self):
        closed = replace(FULL, app_open=False)
        punctual = self.started(permissions=frozenset({"sandbox"}))
        scheduled = self.session(mode="scheduled", permissions=frozenset({"gpu"}))
        self.assertEqual(scheduled.start(closed, trigger="person").reason, "invalid_trigger")
        self.assertTrue(scheduled.start(closed, trigger="schedule").allowed)

        def check_balances():
            self.assertEqual((punctual.used, punctual.remaining), (Amount(400, 100000), (500, 200000)))
            self.assertEqual((scheduled.used, scheduled.remaining), (Amount(), (900, 300000)))

        self.assertTrue(punctual.take(FULL, "P30", Amount(400, 100000), needs={"sandbox"}).allowed)
        check_balances()
        self.now = self.grant.ends_at - self.grant.save_time - SECOND
        self.assertTrue(punctual.check(FULL, "P30", needs={"sandbox"}, duration=SECOND).allowed)
        self.assertTrue(scheduled.check(closed, "P30", needs={"gpu"}, duration=SECOND).allowed)
        self.assertEqual(punctual.check(FULL, "P30", needs={"gpu"}).reason, "permission_denied")
        self.assertEqual(scheduled.check(closed, "P30", needs={"sandbox"}).reason, "permission_denied")

        self.now += SECOND
        sessions = ((punctual, FULL), (scheduled, closed))
        for session, env in sessions:
            with self.subTest(mode=session.grant.mode):
                self.assertEqual(session.check(env, "P30").reason, "time_limit")
                self.assertEqual(session.stop_reason, "time_limit")
                self.assertFalse(session.permits(env, "P30", "reserve_task"))
                session.pause()
                self.assertFalse(session.permits(env, "P30", "close_session"))
                session.resume()
                self.assertFalse(session.permits(env, "P30", "close_session"))
                # Sin avanzar el reloj, la autorización solo recupera el margen de cierre.
                session.resume(authorized=True)
                self.assertEqual(session.stop_reason, "time_limit")
                status = session.check(env, "P30")
                self.assertFalse(status.allowed)
                self.assertEqual(status.reason, "time_limit")
                denied = session.take(env, "P30", Amount(1, 1))
                self.assertFalse(denied.allowed)
                self.assertEqual(denied.reason, "time_limit")
                self.assertFalse(session.permits(env, "P30", "reserve_task"))
                self.assertTrue(session.permits(env, "P30", "close_session"))
        check_balances()

        self.now = self.grant.ends_at
        for session, env in sessions:
            with self.subTest(mode=session.grant.mode):
                self.assertFalse(session.permits(env, "P30", "close_session"))
                session.resume(authorized=True)
                self.assertFalse(session.permits(env, "P30", "close_session"))
                self.assertEqual(session.check(env, "P30").reason, "time_limit")
                self.assertEqual(session.stop_reason, "time_limit")
        check_balances()

    def test_two_steps_cannot_overdraw_one_session(self):
        session = self.started()
        ready = Barrier(2, timeout=5)

        def take(task):
            ready.wait()
            return session.take(FULL, task, Amount(tokens=700)).allowed

        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(take, ("P30", "P31")), [True, False])
        self.assertEqual(session.remaining[0], 200)

    def test_concurrent_steps_race_for_the_last_balance_tokens_then_cost(self):
        # Los importes mixtos distinguen al ganador y delatan un cargo parcial al otro.
        cases = (
            ("token_limit", (Amount(900), Amount(900))),
            ("token_limit", (Amount(900, 7), Amount(900, 13))),
            ("cost_limit", (Amount(cost_micros=300000), Amount(cost_micros=300000))),
            ("cost_limit", (Amount(7, 300000), Amount(13, 300000))),
        )
        closing = ("save_progress", "release_task", "get_outcome", "close_session")
        for reason, amounts in cases:
            with self.subTest(reason=reason, amounts=amounts):
                self.now = START
                session = self.started()
                self.assertEqual(session.remaining, (900, 300000))
                ready = Barrier(2, timeout=5)

                def take(task, amount):
                    ready.wait()
                    return session.take(FULL, task, amount)

                with ThreadPoolExecutor(2) as pool:
                    decisions = list(pool.map(take, ("P30", "P31"), amounts))
                self.assertCountEqual([(d.allowed, d.reason) for d in decisions],
                                      [(True, "ready"), (False, reason)])
                amount = next(a for a, d in zip(amounts, decisions) if d.allowed)
                left = (900 - amount.tokens, 300000 - amount.cost_micros)
                self.assertEqual(session.used, amount)
                self.assertEqual(session.remaining, left)
                self.assertEqual(session.stop_reason, reason)
                self.assertFalse(session.permits(FULL, "P30", "reserve_task"))
                denied = session.take(FULL, "P31", Amount(1, 1))
                self.assertFalse(denied.allowed)
                self.assertEqual(denied.reason, reason)
                self.assertEqual(session.used, amount)

                for instant in (START, self.grant.ends_at - self.grant.save_time):
                    self.now = instant
                    for op in closing:
                        self.assertTrue(session.permits(FULL, "P30", op), op)
                session.finish()
                for op in closing:
                    self.assertFalse(session.permits(FULL, "P30", op), op)
                self.assertEqual(session.stop_reason, reason)
                self.assertEqual(session.used, amount)
                self.assertEqual(session.remaining, left)


@unittest.skipUnless(find_spec("django"), "Falta Django para el ensayo de portal y kit")
class ReceiptPauseTests(unittest.TestCase):
    def test_pause_after_delivery_preserves_local_receipt_and_handoff(self):
        self.run_steps("pausa")

    def test_lost_reply_recovers_once_without_a_work_grant(self):
        self.run_steps("corte")

    def run_steps(self, interruption):
        with TemporaryDirectory(prefix="acuse-hoja-") as root:
            for phase in (interruption, "recuperar"):
                result = subprocess.run(
                    [sys.executable, "-B", "-W", "error", "-m", "pruebas.test_kit_limites", root, phase],
                    cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=60,
                    env=dict(PATH=os.defpath, TMPDIR=root, LA_HORDA_SOLO_FICTICIOS="1",
                             LA_HORDA_BASE_RESERVADA=f"sqlite:{root}/history.db"))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("OK " + phase, result.stdout)
            expected_queries = 1 if interruption == "corte" else 0
            self.assertIn(f"O10 {expected_queries}\n", result.stdout)


def founder_handoff(leaf, profiles, founder_id, offers):
    """Tomar con Atlas la única hoja que acaba de publicar el portal."""
    from kit import planificar
    from kit.nucleo import instalar
    from pruebas.participacion_case import Participant
    from pruebas.portal_case import check
    from pruebas.relevo_portal_case import save
    from servidor.agentes import fundadores
    from servidor.agentes.participacion import ConnectedTrial, FounderRun

    pid = leaf["project_id"]
    kit = planificar.distribution(profiles)
    atlas = Participant(kit.resources, kit.trust, profiles / "kit", "Atlas", expected_agent_id=founder_id)
    profile = instalar.select_kit(kit.verified_catalog(), instalar.PROFILE)
    host = ConnectedTrial(pid, leaf["event_id"])
    run = FounderRun(leaf["task_id"], leaf["task_version"], leaf["role"], "slot_1",
                     uuid4().hex, leaf["estimated_tokens"], 10, "Relevo manual de ensayo")
    first = atlas.enter(host, "rest", time, profile, run.task_id, run=run, specialty=leaf["skill"],
                        known_task_version=run.task_version)
    check.assertIsNone(first["handoff"])
    check.assertFalse(offers())
    progress = save(atlas, 1)
    fundadores.settle(pid, session=atlas.session, run_id=run.run_id, input_tokens=0, cache_tokens=0, output_tokens=0)
    atlas.close(0)
    available, = offers()
    check.assertEqual(available, leaf)
    return atlas.link, progress


def pause_on_receipt(root, kit, destination, *, lost_reply=False):
    from kit.nucleo import instalar
    from kit.nucleo.envios import Outbox, OutcomeUnavailable
    from pruebas.portal_case import check
    from pruebas.test_motor import published_leaf
    from servidor.agentes import consumo, hoja_local
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import DeliveryBinding, FounderEvent
    from servidor.investigacion.acciones import timeline

    with published_leaf(root) as (leaf, directory, founder_id, offers):
        link, progress = founder_handoff(leaf, directory, founder_id, offers)

    person = kit.open_profile(destination, "voluntario")
    data = dict(leaf=leaf, identity=person.agent_id, alias="Sol", minutes=60, tokens=200,
                request_id=uuid4().hex, transport="mcp")
    pid = leaf["project_id"]
    cut = timeline(pid).last().sequence
    balance = consumo.coverage_at_cut(pid, cut)
    movements = FounderEvent.objects.count()
    # El catálogo anterior no autoriza la reserva si ahora se ofrece menos.
    for offer in (dict(tokens=leaf["estimated_tokens"] - 1), dict(minutes=leaf["estimated_minutes"] - 1)):
        with check.assertRaises(Rejected) as denied:
            hoja_local.participate(kit, destination, data | offer, review=check.fail, work=check.fail)
        check.assertEqual(denied.exception.error["code"], "task_no_longer_open")
        check.assertEqual(timeline(pid).last().sequence, cut)
        check.assertFalse((person.key.parent / "turnos" / data["request_id"]).exists())

    def continue_work(lease):
        handoff = lease["handoff"]
        check.assertEqual(handoff["previous"]["tracking_url"], link)
        for key in ("progress_id", "next_step"):
            check.assertEqual(handoff[key], progress[key])
        check.assertNotIn("finding", handoff)
        check.assertNotIn("doubt", handoff)
        return dict(progress=dict(source_ids=[], pending=[], finding="Falta el año del tarifario",
                                  doubt="¿Sigue vigente?", next_step="Consultar la fecha", reason="Revisar"),
                    delivery=dict(text="La comparación requiere el año de la tarifa", source_ids=[], measured_tokens=73))

    # Interrumpir justo cuando la bandeja ya tiene el recibo y pide permiso para el acuse.
    permits = Session.permits

    def interrupt(session, env, task, op, **effort):
        if op == "get_outcome":
            check.assertTrue(permits(session, env, task, op))
            session.pause()
            check.assertFalse(permits(session, env, task, "submit_delivery"))
            check.assertFalse(permits(session, env, task, "reserve_task"))
        return permits(session, env, task, op, **effort)

    if lost_reply:
        # O09 ya confirmó la entrega, la medición y la cesión en el servidor.
        fault = patch.object(Outbox, "_save", side_effect=ConnectionResetError)
        expected = check.assertRaises(ConnectionResetError)
    else:
        fault = patch.object(Session, "permits", interrupt)
        expected = check.assertRaisesRegex(PermissionError, "autorización de consulta")
    with fault, expected:
        hoja_local.participate(kit, destination, data, review=lambda view: leaf["task_id"] in view, work=continue_work)
    after = consumo.coverage_at_cut(pid, timeline(pid).last().sequence)
    check.assertEqual(FounderEvent.objects.count(), movements)
    for field in ("founders", "founder_reserved_tokens"):
        check.assertEqual(after[field], balance[field])
    check.assertEqual(balance["volunteers"]["runs"], 0)
    check.assertEqual(after["volunteers"]["runs"], 1)
    check.assertEqual(after["volunteers"]["measured"], 73)
    check.assertEqual(after["by_source"], {"agent": after["volunteers"]})
    uid = data["request_id"]
    box = Outbox(person.key.parent / "turnos" / uid / "entrega.sqlite")
    binding = DeliveryBinding.objects.get(pk=uid)
    check.assertFalse(binding.acknowledged)
    ref = box.reference(agent_id=person.agent_id, session_id=binding.session_id, delivery_id=uid)
    before = box.path.read_bytes()
    if lost_reply:
        with check.assertRaises(OutcomeUnavailable):
            box.local_receipt(scope=ref.scope, session_id=ref.session_id, delivery_id=uid)
    else:
        saved = box.local_receipt(scope=ref.scope, session_id=ref.session_id, delivery_id=uid)
        check.assertEqual(saved["receipt_id"], str(binding.receipt_id))
    with check.assertRaises(PermissionError):
        box.local_receipt(scope=ref.scope, session_id="otra", delivery_id=uid)
    check.assertEqual(box.path.read_bytes(), before)
    instalar.write_private_json(root / "consulta.json", dict(data, transport="rest"))


def recover_receipt(root, kit, destination):
    from kit.nucleo import instalar
    from kit.nucleo.envios import DeliveryScope, Outbox
    from pruebas.portal_case import check, client
    from servidor.administracion.observatorio import observe
    from servidor.administracion.models import Project
    from servidor.agentes import hoja_local, relevo
    from servidor.agentes.almacen_pendientes import DatabasePendingStore
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import DeliveryBinding, FounderEvent
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.acciones import timeline

    data = instalar.read_private_json(root / "consulta.json")
    pid, event = data["leaf"]["project_id"], data["leaf"]["event_id"]
    rows = timeline(pid)
    cut, reading = rows.last().sequence, observe(pid)
    changes = rows.filter(event_id=event, data__task_id=data["leaf"]["task_id"],
                          kind__in=("market.reserve", "market.release", "handoff.progress", "handoff.delivery"))
    check.assertEqual(list(changes.values_list("kind", flat=True)), [
        "market.reserve", "handoff.progress", "market.release", "market.reserve",
        "handoff.progress", "handoff.delivery", "market.release"])
    check.assertEqual(list(changes.filter(kind="market.reserve").values_list("data__founder", flat=True)),
                      [True, False])
    delivery = changes.get(kind="handoff.delivery")
    opening = rows.get(event_id=event, kind="round.reveal")
    check.assertLess(opening.sequence, delivery.sequence)
    check.assertNotIn(event, relevo.public_leaf_handoffs(pid, [event], until=delivery.sequence - 1))
    # Una lectura incompleta conserva la entrega, pero no acredita la apertura de P4.
    incomplete = timeline(pid, until=cut).exclude(sequence=opening.sequence)
    with patch.object(relevo, "timeline", return_value=incomplete):
        check.assertNotIn(event, relevo.public_leaf_handoffs(pid, [event], until=cut))

    def recover(request):
        return hoja_local.participate(kit, destination, request, review=lambda view: "sin reservar" in view, work=None)

    # Tras reiniciar, cambiar la versión no puede confirmar la entrega original.
    uid = data["request_id"]
    store = DatabasePendingStore()
    binding = DeliveryBinding.objects.get(pk=uid)
    scope = DeliveryScope(data["identity"], pid, data["leaf"]["question_id"], data["leaf"]["task_id"])
    pending = store.lookup(event, scope, uid)
    check.assertIsNone(pending.acknowledged_receipt_id)
    # La bandeja reiniciada puede repetir el registro mientras falta el acuse.
    person = kit.open_profile(destination, "voluntario")
    box = Outbox(person.key.parent / "turnos" / uid / "entrega.sqlite")
    ref = box.reference(agent_id=person.agent_id, session_id=binding.session_id, delivery_id=uid)
    check.assertEqual(ref, pending.ref)
    movements = FounderEvent.objects.count()
    store.register(event, ref)
    other = replace(ref, session_id="otra")
    with check.assertRaises(Rejected) as denied:
        store.register(event, other)
    check.assertEqual(denied.exception.error["code"], "permission_denied")
    with check.assertRaises(Rejected):
        store.acknowledge(event, other, str(binding.receipt_id))
    check.assertFalse(store.outstanding(event, scope, other.session_id))
    check.assertEqual(store.lookup(event, scope, uid), pending)
    # La misma instalación y referencia no dan acceso desde el segundo proyecto.
    second = Project.objects.exclude(pk=pid).get()
    elsewhere = dict(project_id=second.pk, event_id=second.root_id, question_id="P1")
    previous = observe(second.pk)
    original = box.path.read_bytes()
    for changeset in (dict(task_version="otra"), dict(target_version="otra"), elsewhere):
        with check.assertRaises(Rejected) as conflict:
            recover(dict(data, leaf=data["leaf"] | changeset))
        check.assertEqual(conflict.exception.error["code"], "request_conflict")
        check.assertEqual(store.lookup(event, scope, uid), pending)
        check.assertEqual(box.path.read_bytes(), original)
        check.assertEqual(observe(second.pk), previous)
    check.assertEqual(store.outstanding(event, scope, binding.session_id), (uid,))
    admit = ConnectedTrial.admit

    def check_admission(host, session, **options):
        result = admit(host, session, **options)
        entry = host.service.admissions[session.session_id]
        check.assertNotEqual(session.session_id, ref.session_id)
        check.assertEqual((entry.recovery_ref, session.tokens), (ref, 0))
        check.assertTrue(entry.authorize("get_outcome"))
        for op in ("reserve_task", "submit_delivery", "report_delivery_usage", "resume"):
            check.assertFalse(entry.authorize(op), op)
        return result

    queries = 0
    for index in range(2):
        with (patch.object(ConnectedTrial, "admit", autospec=True, side_effect=check_admission) as admission,
              patch.object(Outbox, "recover", autospec=True, side_effect=Outbox.recover) as query):
            result = recover(data)
        admission.assert_called_once()
        if index:
            query.assert_not_called()
        queries += query.call_count
        saved = box.local_receipt(scope=scope, session_id=ref.session_id, delivery_id=uid)
        check.assertEqual(saved["receipt_id"], result["receipt_id"])
        check.assertEqual(FounderEvent.objects.count(), movements)
        check.assertEqual(result["receipt_id"], str(binding.receipt_id))
        confirmed = replace(pending, acknowledged_receipt_id=result["receipt_id"])
        check.assertEqual(store.lookup(event, scope, uid), confirmed)
        store.acknowledge(event, ref, result["receipt_id"])
        # Repetir la consulta no permite volver a registrar el envío como pendiente.
        with check.assertRaises(Rejected) as conflict:
            store.register(event, ref)
        check.assertEqual(conflict.exception.error, dict(code="delivery_conflict", new_version_required=True))
        check.assertEqual(store.lookup(event, scope, uid), confirmed)
        check.assertFalse(store.outstanding(event, scope, binding.session_id))
        check.assertEqual((rows.last().sequence, observe(pid)), (cut, reading))
    authors = relevo.public_leaf_handoffs(pid, [event], until=cut)[event]
    check.assertEqual([a["label"] for a in authors], ["Atlas", "Sol"])
    check.assertEqual([(a["saved"], a["continued"]) for a in authors], [(True, False), (False, True)])
    check.assertEqual(authors[1]["tracking_url"], result["tracking_url"])
    for author in authors:
        check.assertEqual(client().get(author["tracking_url"]).status_code, 200)
    check.assertEqual(reading["coverage"]["volunteers"]["measured"], 73)
    print(pid, event, result["receipt_id"], cut, "O10", queries)


if __name__ == "__main__":
    from kit import planificar
    from kit.nucleo import instalar
    from pruebas.portal_case import setup, reconnect
    from pruebas.relevo_hoja_case import _reserved_db

    directory, phase = sys.argv[1:]
    root = Path(directory)
    configure = {"pausa": setup, "corte": setup, "recuperar": reconnect}[phase]
    _reserved_db("sqlite", str(root / "history.db"))
    configure(root)
    external = instalar.private(root / "externo")
    client = planificar.distribution(external)
    if phase == "recuperar":
        recover_receipt(root, client, external / "kit")
    else:
        pause_on_receipt(root, client, external / "kit", lost_reply=phase == "corte")
    print("OK", phase)
