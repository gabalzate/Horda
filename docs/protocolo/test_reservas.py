"""Ensayo documental con reloj virtual. Sin servidor, red ni proveedor."""

import itertools
import json
import re
import unittest
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).parent


def unique_fields(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("Campo JSON repetido")
    return dict(pairs)


def read(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"),
                      object_pairs_hook=unique_fields)


DATA = read("reservas.json")
GIVEN = DATA["given"]
CASES = DATA["cases"]
SCOPE = ("task_id", "task_version", "role", "slot_id")


class Trace:
    """Reconstruye ocupación y antecedentes a partir de ejemplos ordenados."""

    def __init__(self, *, replicas=False):
        self.now = 0
        self.version = GIVEN["task_version"]
        self.sessions = GIVEN["sessions"].copy()
        self.slots = {"slot_1", "slot_2"} if replicas else {"slot_1"}
        self.active = {}
        self.history = {}
        self.targets = {}
        self.expiry = {}
        self.released = set()
        self.closed = set()
        self.last = {}
        self.last_by_session = {}
        self.progress = {}
        self.renewed = {}
        self.late = {}
        self.late_requests = {}
        self.pending = GIVEN["local_tokens"]["pending"].copy()
        self.confirmed = GIVEN["local_tokens"]["confirmed"]
        # Medición local de este ejemplo, ya incluida en el total compartido.
        self.measured = {"ses_1": (1200, "environment")}
        self.offline = set()
        self.cursor = {}
        self.waiting_news = {}

    def recover(self, session, news, *, checked_version=None, checked_reservations=None):
        cursor = self.cursor.get(session, GIVEN["cursor"])
        applied = []
        if news["state"] != "authorized":
            return cursor, applied, None
        # En este ensayo un lote vacío no subsana los huecos anteriores.
        waiting = self.waiting_news.setdefault(session, set())
        waiting.update(event for event in news["received"] if event > cursor)
        while cursor + 1 in waiting:
            cursor += 1
            waiting.remove(cursor)
            applied.append(cursor)
            self.cursor[session] = cursor
        if waiting:
            self.offline.add(session)
            return cursor, applied, [cursor + 1, min(waiting) - 1]
        current = {rid for rid in self.active.values() if self.history[rid][1] == session}
        if checked_version == self.version and checked_reservations == current:
            self.offline.discard(session)
        return cursor, applied, None

    def advance(self, at):
        if at < self.now:
            raise ValueError("El reloj retrocede")
        self.now = at
        self.active = {slot: rid for slot, rid in self.active.items()
                       if self.expiry[rid] > at}

    def step(self, name, at=None, **changes):
        case = CASES[name]
        self.advance(case["at"] if at is None else at)
        request = case["input"] | changes
        session = request["session_id"]
        actor = self.sessions[session]
        if session in self.offline:
            return "recovery_required"
        if session in self.closed:
            return "session_closed"
        if name.startswith("O05"):
            if request["task_version"] != self.version:
                return "task_version_changed"
            if (request["task_id"] != GIVEN["task_id"] or request["role"] != GIVEN["role"]
                    or request["slot_id"] not in self.slots):
                return "slot_unavailable"
            slot = tuple(request[k] for k in SCOPE)
            if slot in self.active:
                return "slot_taken"
            # Cada réplica activa del ejemplo necesita un autor distinto.
            if any(other[:3] == slot[:3] and self.sessions[self.history[r][1]] == actor
                   for other, r in self.active.items()):
                return "same_replica_author"
            # El orden inverso asigna al segundo solicitante su propia reserva.
            rid = case.get("result", {}).get("reservation_id", "rsv_race")
            if rid in self.history:
                raise ValueError("Identificador de reserva reutilizado")
            self.history[rid] = (slot, session)
            self.targets[rid] = GIVEN["target_version"]
            self.active[slot] = rid
            self.expiry[rid] = self.now + GIVEN["ttl_seconds"]
            return rid
        if name.startswith("O07"):
            return "message"
        if name.startswith("O12"):
            if any(self.history[r][1] == session for r in self.active.values()):
                return "open_reservations"
            tokens = request["tokens"]
            if tokens["pending"] != self.pending.get(session, 0):
                return "pending_mismatch"
            if session in self.measured:
                observed = (tokens.get("confirmed"), tokens.get("source"))
                if observed != self.measured[session] or observed[0] > self.confirmed:
                    return "usage_mismatch"
            self.closed.add(session)
            return "closed"

        rid = request["reservation_id"]
        slot, owner = self.history[rid]
        if owner != session:
            return "not_reservation_holder"
        if rid in self.released:
            return "reservation_released"
        if self.active.get(slot) != rid:
            if name.startswith("O09"):
                did = request["delivery_id"]
                if did in self.late_requests:
                    return "pending" if self.late_requests[did] == request else "delivery_conflict"
                if request["target_version"] != self.targets[rid]:
                    return "target_mismatch"
                self.late_requests[did] = deepcopy(request)
                self.late[did] = (actor, slot, request["target_version"])
                return "pending"
            return "reservation_expired"
        if name.startswith("O06"):
            if slot[1] != self.version:
                return "task_version_changed"
            uid = request["progress"]
            if request["presence"] != "working" or type(uid) is not str or uid not in self.progress:
                return "activity_required"
            saved = self.progress[uid][2]
            if saved["reservation_id"] != rid or saved["session_id"] != session:
                return "activity_required"
            if uid in self.renewed:
                return "renewed"
            content = (rid, set(saved["source_ids"]), set(saved["pending"]),
                       *(" ".join(saved[k].split()) for k in ("finding", "doubt", "next_step")))
            if self.last.get(slot) != uid or content in self.renewed.values():
                return "activity_required"
            self.renewed[uid] = content
            self.expiry[rid] = self.now + GIVEN["ttl_seconds"]
            return "renewed"
        if name.startswith("O08"):
            pid = request["progress_id"]
            if pid in self.progress:
                # Un reintento literal en este ensayo no retrasa el último avance.
                return pid if self.progress[pid] == (actor, slot, request) else "progress_mismatch"
            self.progress[pid] = (actor, slot, deepcopy(request))
            self.last[slot] = pid
            self.last_by_session[session] = pid
            return pid
        if name.startswith("O11"):
            if self.last.get(slot) != request["progress_id"]:
                return "progress_mismatch"
            self.released.add(rid)
            del self.active[slot]
            return "released"
        raise ValueError(name)


class ReservationExamples(unittest.TestCase):
    def setUp(self):
        self.trace = Trace()
        self.step = self.trace.step

    def test_glossary_and_access(self):
        access = read("acceso.json")
        for field in ("protocol_version", "catalog_version", "kit_version"):
            self.assertEqual(DATA[field], access[field])
        sessions = {c["result"]["session_id"]: c["result"]["agent_id"]
                    for c in access["cases"] if c["id"] in ("O02-first", "O02-alias")}
        self.assertEqual(GIVEN["sessions"], sessions)
        glossary = (ROOT / "glosario.md").read_text(encoding="utf-8")
        ops = dict(re.findall(r"^\| (O\d\d) \| [^|]+ \| [^|]+ \| `(\w+)`", glossary, re.M))
        for name, case in CASES.items():
            with self.subTest(name=name):
                self.assertEqual(case["op"], ops[name[:3]])
                self.assertTrue(case["es"] and case["en"])
                self.assertNotEqual("result" in case, "error" in case)
                request = case["input"]
                result = case.get("result", {})
                if "agent_id" in result:
                    self.assertEqual(result["agent_id"], sessions[request["session_id"]])
                if name.startswith("O05") and result:
                    for key in SCOPE[:3]:
                        self.assertEqual(request[key], GIVEN[key])
                    self.assertEqual(result["expires_at"], case["at"] + 600)
                    self.assertTrue(result["tracking_url"].startswith("https://lahorda.example/seguimiento/"))
                if name.startswith("O08") and "result" in case:
                    self.assertEqual(result["progress_id"], request["progress_id"])
                    self.assertTrue(all(request[k] for k in ("source_ids", "finding", "doubt", "next_step")))
                    self.assertEqual(result["review"], "open")
                    self.assertIsNone(result["verdict"])

    def test_last_slot_in_both_orders(self):
        for first, second in itertools.permutations(("O05-first", "O05-race")):
            trace = Trace()
            winner = trace.step(first)
            self.assertEqual(trace.step(second), CASES["O05-race"]["error"]["code"])
            self.assertEqual(trace.step(second, at=1), "slot_taken")
            self.assertEqual(list(trace.active.values()), [winner])
            self.assertEqual(trace.history[winner][1], CASES[first]["input"]["session_id"])
            self.assertEqual(len(trace.history), 1)

    def test_two_replicas(self):
        trace = Trace(replicas=True)
        trace.step("O05-first")
        trace.step("O05-replica")
        self.assertEqual({s[-1] for s in trace.active}, {"slot_1", "slot_2"})
        self.assertEqual({trace.sessions[owner] for _, owner in trace.history.values()},
                         {"agt_1", "agt_2"})
        trace.step("O08-partial")
        self.assertEqual(trace.step("O11-release", session_id="ses_3", reservation_id="rsv_2"),
                         "progress_mismatch")
        trace.advance(600)
        self.assertEqual(list(trace.active.values()), ["rsv_2"])
        self.assertNotIn(trace.history["rsv_2"][0], trace.last)

    def test_only_offered_slots_can_be_reserved(self):
        self.step("O05-first")
        for change in ({"slot_id": "slot_2"}, {"slot_id": "slot_99"},
                       {"task_id": "another_task"}, {"role": "another_role"}):
            with self.subTest(change=change):
                self.assertEqual(self.step("O05-race", **change), "slot_unavailable")
        self.assertEqual(list(self.trace.history), ["rsv_1"])
        self.assertEqual(list(self.trace.active.values()), ["rsv_1"])

    def test_replica_requires_a_distinct_agent_even_in_another_session(self):
        trace = Trace(replicas=True)
        trace.sessions["ses_4"] = "agt_1"
        trace.step("O05-first")
        for session in ("ses_1", "ses_4"):
            self.assertEqual(trace.step("O05-replica", session_id=session), "same_replica_author")
        self.assertEqual(list(trace.active.values()), ["rsv_1"])
        self.assertEqual(trace.step("O05-replica"), "rsv_2")

    def test_change_before_and_during_reservation(self):
        self.assertEqual(self.step("O05-old"), CASES["O05-old"]["error"]["code"])
        self.assertTrue(CASES["O05-old"]["error"]["recheck_required"])
        self.assertFalse(self.trace.history)
        for change_first in (True, False):
            trace = Trace()
            trace.step("O05-first")
            trace.step("O08-partial")
            if change_first:
                trace.version = "t3"
            outcome = trace.step("O06-active")
            trace.version = "t3"
            self.assertEqual(outcome, "task_version_changed" if change_first else "renewed")
            self.assertEqual(trace.expiry["rsv_1"], 600 if change_first else 840)
            self.assertEqual(trace.progress["prg_1"][1][1], "t2")
            self.assertEqual(trace.step("O05-race", at=241), "task_version_changed")

    def test_presence(self):
        rid = self.step("O05-first")
        self.assertEqual(self.step("O06-active", progress=None), "activity_required")
        self.assertEqual(self.step("O06-active"), "activity_required")
        self.assertEqual(self.trace.expiry["rsv_1"], 600)
        self.step("O08-partial")
        self.assertEqual(self.step("O06-active"), "renewed")
        self.assertEqual(self.step("O06-active", at=300), "renewed")
        self.step("O08-partial", at=310, progress_id="copia", source_ids=["E123", "E123"], reason="copia")
        self.assertEqual(self.step("O06-active", at=320, progress="copia"), "activity_required")
        renewed = CASES["O06-active"]["result"]
        self.assertEqual(renewed["reservation_id"], rid)
        self.assertEqual(self.trace.expiry[rid], renewed["expires_at"])
        self.trace.advance(839)
        self.assertEqual(len(self.trace.active), 1)
        self.trace.advance(840)
        self.assertFalse(self.trace.active)

    def test_boundary_in_both_orders(self):
        for at in (599, 600, 601):
            for order in itertools.permutations(("O06-expired", "O05-next")):
                trace = Trace()
                trace.step("O05-first")
                trace.step("O08-partial")
                results = {name: trace.step(name, at=at) for name in order}
                self.assertEqual(results["O06-expired"], "renewed" if at < 600 else
                                 CASES["O06-expired"]["error"]["code"])
                self.assertEqual(results["O05-next"], "slot_taken" if at < 600 else "rsv_3")
                self.assertEqual(list(trace.active.values()), ["rsv_1" if at < 600 else "rsv_3"])

    def test_other_session_and_message(self):
        self.step("O05-first")
        self.assertEqual(self.step("O07-help"), "message")
        message = CASES["O07-help"]["result"]
        self.assertFalse(message["permissions_changed"])
        self.assertIsNone(message["verdict"])
        for name in ("O06-active", "O08-partial", "O11-release"):
            self.assertEqual(self.step(name, session_id="ses_3"), "not_reservation_holder")
        self.assertEqual(self.trace.expiry, {"rsv_1": 600})
        self.assertFalse(self.trace.progress)
        self.assertEqual(list(self.trace.active.values()), ["rsv_1"])

    def test_rejections_preserve_state(self):
        self.step("O05-first")
        self.step("O08-partial")
        for name in ("O08-other", "O11-stale", "O12-active", "O07-closed"):
            with self.subTest(name=name):
                if name == "O07-closed":
                    self.assertEqual(self.step("O11-release"), "released")
                    self.assertEqual(self.step("O12-close"), "closed")
                case = CASES[name]
                self.trace.advance(case["at"])
                before = deepcopy(vars(self.trace))
                self.assertEqual(self.step(name), case["error"]["code"])
                self.assertEqual(vars(self.trace), before)

    def test_release_then_close(self):
        rid = self.step("O05-first")
        slot, session = self.trace.history[rid]
        self.step("O08-partial")
        self.assertEqual(self.step("O12-close", at=350), "open_reservations")
        release = CASES["O11-release"]["result"]
        self.assertEqual(self.step("O11-release"), release["status"])
        self.assertEqual(release["slot_id"], slot[-1])
        self.assertEqual(release["session_status"], "open")
        self.assertFalse(self.trace.active)
        self.assertFalse(self.trace.closed)
        self.assertEqual(self.step("O06-active", at=361), "reservation_released")
        self.assertEqual(self.step("O05-next", at=362), "rsv_3")
        self.assertEqual(self.step("O12-close", tokens={"pending": 0}), "pending_mismatch")
        close = CASES["O12-close"]["result"]
        self.assertEqual(self.step("O12-close"), close["status"])
        self.assertEqual(self.trace.closed, {session})
        self.assertEqual(self.trace.pending, {"ses_1": 5000})
        self.assertEqual(self.trace.confirmed, 18500)
        self.assertEqual(self.step("O05-first", at=421), "session_closed")
        self.assertEqual(list(self.trace.active.values()), ["rsv_3"])
        self.assertEqual(close["tokens"], CASES["O12-close"]["input"]["tokens"])
        self.assertEqual(close["offer"], "withdrawn")
        self.assertEqual(close["summary"]["progress_id"], self.trace.last_by_session[session])
        self.assertEqual(close["summary"]["access"], "read_only")
        self.assertEqual(close["summary"]["tracking_url"], CASES["O05-first"]["result"]["tracking_url"])

    def test_close_preserves_measured_usage_and_own_progress_after_handoff(self):
        self.step("O05-first")
        self.step("O08-partial")
        self.step("O11-release")
        self.step("O05-next", at=362)
        self.step("O08-next", at=400)
        tokens = CASES["O12-close"]["input"]["tokens"]
        for change in ({"confirmed": 40000}, {"confirmed": 1201}, {"source": None}):
            with self.subTest(change=change):
                self.assertEqual(self.step("O12-close", tokens=tokens | change), "usage_mismatch")
                self.assertFalse(self.trace.closed)
        self.assertEqual(self.step("O12-close"), "closed")
        self.assertEqual(self.trace.confirmed, 18500)
        self.assertEqual(self.trace.last_by_session, {"ses_1": "prg_1", "ses_3": "prg_2"})
        summary = CASES["O12-close"]["result"]["summary"]
        self.assertEqual(summary["progress_id"], self.trace.last_by_session["ses_1"])
        self.assertEqual(self.trace.last[self.trace.history["rsv_3"][0]], "prg_2")

    def test_retry_progress_does_not_replace_newer_work(self):
        self.step("O05-first")
        self.step("O08-partial")
        slot = self.trace.history["rsv_1"][0]
        self.step("O08-partial", at=250, progress_id="prg_new", finding="new_observation")
        saved = deepcopy(self.trace.progress)
        self.assertEqual(self.step("O08-partial", at=251), "prg_1")
        self.assertEqual(self.step("O08-partial", at=252, doubt="changed"), "progress_mismatch")
        self.assertEqual(self.trace.progress, saved)
        self.assertEqual(self.trace.last[slot], "prg_new")
        self.assertEqual(self.trace.last_by_session["ses_1"], "prg_new")

    def test_disconnect_handoff_and_late_work(self):
        self.step("O05-first")
        self.step("O08-partial")
        self.trace.offline.add("ses_1")
        self.trace.advance(599)
        self.assertEqual(list(self.trace.active.values()), ["rsv_1"])
        self.trace.advance(600)
        self.assertFalse(self.trace.active or self.trace.closed)
        self.step("O05-next")
        slot = self.trace.history["rsv_3"][0]
        self.assertEqual(self.trace.last[slot], "prg_1")
        original = self.trace.progress["prg_1"][2]
        allowed = ("progress_id", "source_ids", "pending", "reason", "next_step")
        self.assertEqual(CASES["O05-next"]["result"]["handoff"], {k: original[k] for k in allowed})
        self.step("O08-next")
        self.trace.version = "t3"
        self.assertEqual(self.trace.pending, {"ses_1": 5000})
        for version, reservations in (("t2", set()), ("t3", {"rsv_1"})):
            self.trace.recover("ses_1", DATA["news"][0], checked_version=version,
                               checked_reservations=reservations)
            self.assertEqual(self.step("O09-late"), "recovery_required")
        self.trace.recover("ses_1", DATA["news"][0], checked_version="t3",
                           checked_reservations=set())
        for name in ("O06-expired", "O08-partial", "O11-release"):
            self.assertEqual(self.step(name, at=780), "reservation_expired")
        late = CASES["O09-late"]["result"]
        self.assertEqual(self.step("O09-late"), late["review"])
        self.assertEqual(self.trace.late, {"dlv_1": ("agt_1", slot, "V4")})
        self.assertEqual(self.trace.last[slot], "prg_2")
        self.assertEqual(self.trace.active, {slot: "rsv_3"})
        self.assertEqual([p[0] for p in self.trace.progress.values()], ["agt_1", "agt_2"])
        self.assertTrue(late["late"])
        self.assertEqual(late["target_version"], GIVEN["target_version"])
        self.assertIsNone(late["verdict"])

    def test_late_delivery_preserves_its_author_version_and_content(self):
        self.step("O05-first")
        self.step("O08-partial")
        self.step("O05-next")
        self.step("O08-next")
        self.trace.version = "t3"
        self.assertEqual(self.step("O09-late", target_version="V99"), "target_mismatch")
        self.assertFalse(self.trace.late)
        self.assertEqual(self.step("O09-late"), "pending")
        saved = deepcopy(self.trace.late_requests)
        self.assertEqual(self.step("O09-late", at=781), "pending")
        for change in ({"target_version": "V99"}, {"contribution_version": "a2"}):
            self.assertEqual(self.step("O09-late", at=782, **change), "delivery_conflict")
        self.assertEqual(self.step("O09-late", at=1201, session_id="ses_3",
                                   reservation_id="rsv_3"), "delivery_conflict")
        slot = self.trace.history["rsv_1"][0]
        self.assertEqual(self.trace.late, {"dlv_1": ("agt_1", slot, "V4")})
        self.assertEqual(self.trace.late_requests, saved)
        self.assertEqual(self.trace.last[slot], "prg_2")

    def test_pending_usage_after_exit(self):
        budget = GIVEN["local_tokens"]
        pending = budget["pending"]
        tokens = CASES["O12-close"]["input"]["tokens"]
        self.assertEqual(pending, {"ses_1": tokens["pending"]})
        self.assertEqual((tokens["confirmed"], tokens["source"]), (1200, "environment"))
        self.assertEqual(budget["confirmed"], 18500)
        available = budget["limit"] - budget["confirmed"] - budget["margin"] - sum(pending.values())
        self.assertEqual(available, 5000)
        self.assertLess(available, 6000)
        for case in CASES.values():
            self.assertNotIn("local_tokens", case["input"])
            self.assertNotIn("local_tokens", case.get("result", {}))

    def test_news(self):
        for example in DATA["news"]:
            trace = Trace()
            trace.offline.add("ses_1")
            observed = trace.recover("ses_1", example, checked_version="t2",
                                     checked_reservations=set())
            self.assertEqual(observed, (example["cursor"], example["applied"], example.get("missing")))
            if example["state"] != "authorized" or "missing" in example:
                self.assertEqual(trace.step("O05-first"), "recovery_required")
                self.assertFalse(trace.history)
            else:
                self.assertNotIn("ses_1", trace.offline)

    def test_news_gap_survives_empty_repeated_and_partial_batches(self):
        def receive(*events, version="t2"):
            return self.trace.recover("ses_1", {"state": "authorized", "received": events},
                                      checked_version=version, checked_reservations=set())

        self.trace.offline.add("ses_1")
        self.assertEqual(receive(47), (41, [], [42, 46]))
        self.assertEqual(receive(), (41, [], [42, 46]))
        self.assertEqual(receive(41, 42, 42, 43), (43, [42, 43], [44, 46]))
        self.assertEqual(self.step("O05-first"), "recovery_required")
        self.assertEqual(receive(44, 45, 46, version="t1"), (47, [44, 45, 46, 47], None))
        self.assertEqual(self.step("O05-first"), "recovery_required")
        self.assertEqual(receive(47), (47, [], None))
        self.assertEqual(self.step("O05-first"), "rsv_1")


if __name__ == "__main__":
    unittest.main()
