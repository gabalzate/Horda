"""Contrato documental O09/O10 de La Horda. Todo el estado es ficticio."""

import json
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


DATA = read("entregas.json")
GIVEN = DATA["given"]
CASES = DATA["cases"]
FIRST = CASES["O09-first"]
QUERY = CASES["O10-recorded"]
OWNER = "agt_vega"
DENIED = {"code": "permission_denied"}
CONFLICT = {"code": "delivery_conflict", "new_version_required": True}


def request(case):
    base = CASES[case["input_from"]] if "input_from" in case else case
    return deepcopy(base["input"] | case.get("changes", {}))


class Registry:
    """Una fila representa la versión del aporte y su comprobante."""

    def __init__(self):
        self.rows = {}
        self.reservation = deepcopy(GIVEN["reservation"])
        self.successor = deepcopy(GIVEN["successor"])

    def owns(self, actor, session):
        return (session == self.reservation["session_id"]
                and GIVEN["sessions"].get(session) == actor)

    def submit(self, actor, body, at):
        if not self.owns(actor, body["session_id"]):
            return DENIED
        key = body["delivery_id"]
        if key in self.rows:
            original, receipt = self.rows[key]
            return deepcopy(receipt) if original == body else CONFLICT
        for field in ("reservation_id", "task_id", "task_version", "target_version"):
            if self.reservation[field] != body[field]:
                return {"code": "reservation_mismatch"}
        # Convención de este ensayo. Cada versión conserva su contenido y
        # una corrección enlaza una versión existente del mismo aporte.
        versions = {saved["contribution_version"]: saved for saved, _ in self.rows.values()
                    if saved["contribution_id"] == body["contribution_id"]}
        version = body["contribution_version"]
        if version in versions:
            if versions[version] | {"delivery_id": key} == body:
                # No se propone una respuesta para esta cuestión abierta.
                raise NotImplementedError("Cambio exclusivo de identificador fuera del ensayo")
            return CONFLICT
        if versions or "supersedes" in body:
            if body.get("supersedes") not in versions:
                return CONFLICT
        fields = ("delivery_id", "session_id", "task_id", "task_version",
                  "target_version", "contribution_id", "contribution_version",
                  "objection_id")
        receipt = {field: body[field] for field in fields}
        receipt.update(agent_id=actor, receipt_id=f"rcp_{len(self.rows) + 1}",
                       received_at=at, reception="recorded",
                       late=at > self.reservation["expires_at"])
        self.rows[key] = deepcopy(body), deepcopy(receipt)
        return receipt

    def lookup(self, actor, query):
        if not self.owns(actor, query["session_id"]):
            return DENIED
        key = query["delivery_id"]
        if key not in self.rows:
            return {"code": "not_found"}
        _, receipt = self.rows[key]
        return receipt | dict(target_current=GIVEN["update"]["target_version"],
                              review="pending", verdict=None, impact=None,
                              credit={"agent_id": actor, "credit_name": GIVEN["credit_name"]})


def recover(saved, state, lookup):
    """El kit consulta primero. Solo una respuesta pendiente habilita O09."""
    if state != "authorized":
        return []
    query = {k: saved[k] for k in ("session_id", "delivery_id")}
    calls = [("get_outcome", query)]
    outcome = lookup(query)
    if outcome == {"delivery_id": saved["delivery_id"], "reception": "pending"}:
        calls.append(("submit_delivery", deepcopy(saved)))
    return calls


class Usage:
    """Acumulados por ejecución en una sola sesión del ejemplo."""

    def __init__(self):
        self.measured = {}
        self.unconfirmed = {}

    def report(self, item):
        run, tokens = item["run_id"], item["tokens"]
        if item["state"] != "measured":
            # En este ejemplo los informes son acumulados crecientes.
            # Una estimación no pasa al total medido al repetirse.
            previous = self.unconfirmed.get(run)
            if run not in self.measured and (previous is None or
                                             (tokens is not None and tokens > previous)):
                self.unconfirmed[run] = tokens
            return 0
        self.unconfirmed.pop(run, None)
        previous = self.measured.get(run, 0)
        self.measured[run] = max(tokens, previous)
        return self.measured[run] - previous


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.registry = Registry()
        self.saved = request(FIRST)
        self.query = request(QUERY)

    def first_delivery(self):
        receipt = self.registry.submit(OWNER, self.saved, FIRST["at"])
        self.assertEqual(receipt, FIRST["result"])
        return receipt

    def test_examples(self):
        previous = read("reservas.json")
        for field in ("protocol_version", "catalog_version", "kit_version"):
            self.assertEqual(DATA[field], previous[field])
        glossary = (ROOT / "glosario.md").read_text(encoding="utf-8")
        for name, case in CASES.items():
            expected = {"O09": "submit_delivery", "O10": "get_outcome"}[name[:3]]
            self.assertEqual(case["op"], expected)
            self.assertIn(f"`{expected}`", glossary)
            self.assertTrue(case["es"] and case["en"])
            self.assertNotEqual("result" in case, "error" in case)
        self.assertEqual((self.saved["project_id"], self.saved["question_id"],
                          self.saved["objection_id"], self.saved["source_ids"]),
                         ("01", "P30", "R18", ["E124"]))
        self.assertEqual(self.query, {"delivery_id": "dlv_v", "session_id": "ses_v"})
        self.assertEqual(GIVEN["update"]["agent_id"], "agt_atlas")
        self.assertEqual(GIVEN["sessions"][GIVEN["successor"]["session_id"]], "agt_iris")

    def check_scenario(self, given, cases):
        # Las ramas A y B son alternativas. Todas las horas son del mismo día.
        reservation, update = given["reservation"], given["update"]
        successor = given["successor"]
        self.assertEqual(successor["reservation_id"], "rsv_i")
        self.assertNotEqual(successor["reservation_id"], reservation["reservation_id"])
        self.assertEqual(successor["progress_id"], "prg_i")
        self.assertEqual(successor["task_id"], reservation["task_id"])
        self.assertEqual(successor["task_version"], "t2")
        self.assertEqual(successor["target_version"], update["target_version"])
        expiry = reservation["expires_at"]
        for hour in [expiry, update["at"], *(case["at"] for case in cases.values())]:
            self.assertRegex(hour, r"^(?:[01]\d|2[0-3]):[0-5]\d$")
        self.assertLess(cases["O09-first"]["at"], expiry)
        self.assertLess(expiry, update["at"])
        self.assertLess(update["at"], cases["O10-recorded"]["at"])
        self.assertLess(cases["O10-recorded"]["at"], cases["O09-changed"]["at"])
        self.assertLess(cases["O09-changed"]["at"], cases["O09-correction"]["at"])
        self.assertLess(update["at"], cases["O10-pending"]["at"])
        self.assertLess(cases["O10-pending"]["at"], cases["O09-retry"]["at"])

    def test_scenario(self):
        self.assertEqual(self.saved["text"], "E124 cobra por turno.")
        self.check_scenario(GIVEN, CASES)

    def test_inconsistent_scenarios(self):
        for name, field, value in (
            ("update", "at", "09:59"),
            ("O10-pending", "at", "09:47"),
            ("O10-recorded", "at", "09:41"),
            ("successor", "reservation_id", "rsv_v"),
            ("successor", "progress_id", None),
            ("successor", "task_version", "t1"),
            ("successor", "target_version", "V3"),
        ):
            with self.subTest(name=name, field=field):
                given, cases = deepcopy(GIVEN), deepcopy(CASES)
                record = given[name] if name in given else cases[name]
                record[field] = value
                with self.assertRaises(AssertionError):
                    self.check_scenario(given, cases)

    def test_response_lost_after_recording(self):
        receipt = self.first_delivery()
        result = self.registry.lookup(OWNER, self.query)
        self.assertEqual(result, QUERY["result"])
        self.assertEqual((result["target_version"], result["target_current"]), ("V3", "V4"))
        self.assertEqual(result["credit"], {"agent_id": OWNER, "credit_name": "Luna"})
        self.assertEqual(recover(self.saved, "authorized", lambda q: self.registry.lookup(OWNER, q)),
                         [("get_outcome", self.query)])
        # Duplicado en tránsito después del vencimiento.
        self.assertEqual(self.registry.submit(OWNER, self.saved, "09:46"), receipt)
        self.assertEqual(len(self.registry.rows), 1)
        self.assertFalse(receipt["late"])

    def test_response_lost_before_recording_and_again_after_retry(self):
        pending, retry = CASES["O10-pending"], CASES["O09-retry"]
        self.assertEqual(request(pending), self.query)
        calls = recover(self.saved, "authorized", lambda q: pending["result"])
        self.assertEqual(calls, [("get_outcome", self.query), ("submit_delivery", self.saved)])
        self.assertEqual(request(retry), calls[1][1])
        receipt = self.registry.submit(OWNER, calls[1][1], retry["at"])
        self.assertEqual(receipt, retry["result"])
        self.assertTrue(receipt["late"])
        self.assertEqual((receipt["agent_id"], receipt["task_version"], receipt["target_version"]),
                         (OWNER, "t1", "V3"))
        self.assertEqual(self.registry.successor, GIVEN["successor"])
        self.assertEqual(recover(self.saved, "authorized", lambda q: self.registry.lookup(OWNER, q)),
                         [("get_outcome", self.query)])
        self.assertEqual(self.registry.rows, {"dlv_v": (self.saved, receipt)})

    def test_local_snapshot_survives_draft_edits(self):
        # El borrador puede cambiar mientras se recupera el original.
        draft = request(FIRST)
        stored = json.dumps(draft, ensure_ascii=False)
        draft["source_ids"].append("E123")
        draft["text"] = "Otra unidad"
        restored = json.loads(stored)
        calls = recover(restored, "authorized", lambda q: CASES["O10-pending"]["result"])
        self.assertNotEqual(draft, restored)
        self.assertEqual(calls[-1], ("submit_delivery", self.saved))
        self.assertNotIn("receipt_id", restored)
        self.assertNotIn("tracking_url", restored)

    def test_inconclusive_lookup_or_pause(self):
        case = CASES["O10-unavailable"]
        self.assertEqual(request(case), self.query)
        self.assertEqual(case["error"], {"code": "outcome_unavailable"})
        for result in (None, case["error"], DENIED, {"code": "not_found"},
                       {"delivery_id": "other", "reception": "pending"},
                       {"delivery_id": "dlv_v", "review": "pending"}):
            with self.subTest(result=result):
                self.assertEqual(recover(self.saved, "authorized", lambda q: result),
                                 [("get_outcome", self.query)])
        for state in ("paused", "outside_schedule"):
            self.assertEqual(recover(self.saved, state, self.fail), [])

    def test_alias_and_successor_cannot_claim_or_recover(self):
        self.first_delivery()
        other = CASES["O10-other"]
        self.assertEqual(GIVEN["aliases"][OWNER], GIVEN["aliases"]["agt_other"])
        self.assertEqual(request(other), self.query | {"session_id": "ses_other"})
        self.assertEqual(other["error"], DENIED)
        for actor, session in (("agt_other", "ses_other"), ("agt_iris", "ses_i"),
                               ("agt_other", "ses_v"), (OWNER, "ses_i")):
            with self.subTest(actor=actor, session=session):
                self.assertEqual(self.registry.lookup(actor, self.query | {"session_id": session}), DENIED)
                self.assertEqual(self.registry.submit(actor, self.saved | {"session_id": session}, "09:46"), DENIED)
        self.assertEqual(self.registry.lookup(OWNER, self.query), QUERY["result"])

    def test_conflicts_preserve_original(self):
        self.first_delivery()
        changed = CASES["O09-changed"]
        self.assertEqual(request(changed), self.saved | {"text": "E124 cobra por hora."})
        self.assertNotEqual(self.saved["text"], request(changed)["text"])
        self.assertEqual(changed["error"], CONFLICT)
        snapshot = deepcopy(self.registry.rows)
        for field, value in dict(text=request(changed)["text"], source_ids=["E123"],
                                 target_version="V4", task_version="t2", task_id="other",
                                 contribution_version="a2", contribution_id="other",
                                 reservation_id="rsv_i", run_id="run_fix").items():
            with self.subTest(field=field):
                altered = self.saved | {field: value}
                self.assertEqual(self.registry.submit(OWNER, altered, changed["at"]), changed["error"])
                self.assertEqual(self.registry.rows, snapshot)
                self.assertEqual(self.registry.lookup(OWNER, self.query), QUERY["result"])

    def test_linked_correction(self):
        self.first_delivery()
        case = CASES["O09-correction"]
        body = request(case)
        self.assertEqual(body, request(CASES["O09-changed"]) | dict(
            delivery_id="dlv_fix", contribution_version="a2", supersedes="a1", run_id="run_fix"))
        self.assertEqual(self.registry.submit(OWNER, body, case["at"]), case["result"])
        self.assertEqual(len(self.registry.rows), 2)
        self.assertEqual(self.registry.lookup(OWNER, self.query), QUERY["result"])
        self.assertEqual(self.registry.rows["dlv_v"][0], self.saved)

    def test_version_integrity_across_delivery_ids(self):
        self.first_delivery()
        snapshot = deepcopy(self.registry.rows)
        case = CASES["O09-correction"]
        correction = request(case)
        for body in (
            request(CASES["O09-changed"]) | {"delivery_id": "dlv_var"},
            self.saved | {"delivery_id": "dlv_var", "source_ids": ["E123"]},
            correction | {"supersedes": "a99"},
            correction | {"supersedes": "a2"},
            correction | {"contribution_id": "other"},
            {k: v for k, v in correction.items() if k != "supersedes"},
        ):
            with self.subTest(body=body):
                self.assertEqual(self.registry.submit(OWNER, body, case["at"]), CONFLICT)
                self.assertEqual(self.registry.rows, snapshot)
        self.assertEqual(self.registry.submit(OWNER, correction, case["at"]), case["result"])
        self.assertEqual(self.registry.submit(OWNER, correction, "09:49"), case["result"])
        self.assertEqual(len(self.registry.rows), 2)
        self.assertEqual(self.registry.lookup(OWNER, self.query), QUERY["result"])

    def test_usage_across_retry_and_extra_call(self):
        usage = Usage()
        reports = DATA["usage"]
        original = self.saved["run_id"]
        retry = request(CASES["O09-retry"])["run_id"]
        extra = request(CASES["O09-correction"])["run_id"]
        self.assertEqual([item["run_id"] for item in reports],
                         [original, original, retry, extra, extra, extra])
        self.assertEqual([item["tokens"] for item in reports],
                         [15200, 18500, 18500, None, 6000, 5400])
        self.assertEqual([item["source"] for item in reports],
                         ["environment"] * 3 + [None, "kit", "environment"])
        self.assertEqual([item["state"] for item in reports],
                         ["measured"] * 3 + ["unknown", "estimated", "measured"])
        self.assertEqual([item["delta"] for item in reports], [15200, 3300, 0, 0, 0, 5400])
        for item, total, pending in zip(reports, [15200, 18500, 18500, 18500, 18500, 23900],
                                        [{}, {}, {}, {"run_fix": None}, {"run_fix": 6000}, {}], strict=True):
            self.assertEqual(usage.report(item), item["delta"])
            self.assertEqual(sum(usage.measured.values()), total)
            self.assertEqual(usage.unconfirmed, pending)
        for item in reports:
            self.assertEqual(usage.report(item), 0)
        self.assertEqual(usage.measured, {"run_v": 18500, "run_fix": 5400})
        self.assertEqual(usage.unconfirmed, {})

    def test_replay_before_measurement(self):
        usage = Usage()
        unknown, estimate, measured = DATA["usage"][3:]
        self.assertEqual(usage.report(unknown), 0)
        self.assertEqual(usage.unconfirmed, {"run_fix": None})
        for item in (estimate, unknown, estimate, estimate | {"tokens": 3000}):
            self.assertEqual(usage.report(item), 0)
            self.assertEqual(usage.unconfirmed, {"run_fix": 6000})
            self.assertFalse(usage.measured)
        self.assertEqual(usage.report(measured), 5400)
        for stale in (unknown, estimate, measured):
            self.assertEqual(usage.report(stale), 0)
            self.assertFalse(usage.unconfirmed)
            self.assertEqual(usage.measured, {"run_fix": 5400})

    def test_equal_amounts_on_separate_calls_and_measured_zero(self):
        usage = Usage()
        for run, tokens in (("a", 30), ("b", 30), ("c", 0)):
            self.assertEqual(usage.report(dict(run_id=run, tokens=tokens, state="measured")), tokens)
        self.assertEqual(usage.measured, {"a": 30, "b": 30, "c": 0})


if __name__ == "__main__":
    unittest.main()
