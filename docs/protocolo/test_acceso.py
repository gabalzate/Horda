"""Comprueba ejemplos de lectura. No simula el servidor ni acredita C09."""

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


class AccessExamples(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / "acceso.json").read_text(encoding="utf-8"),
                              object_pairs_hook=unique_fields)
        cls.cases = {c["id"]: c for c in cls.data["cases"]}

    def test_operations(self):
        glossary = (ROOT / "glosario.md").read_text(encoding="utf-8")
        ops = dict(re.findall(r"^\| (O\d\d) \| [^|]+ \| [^|]+ \| `(\w+)`", glossary, re.M))
        self.assertEqual(list(ops), [f"O{i:02}" for i in range(1, 13)])
        self.assertEqual(len(set(ops.values())), 12)
        self.assertEqual(len(self.cases), len(self.data["cases"]))
        for key, case in self.cases.items():
            with self.subTest(key=key):
                self.assertEqual(case["op"], ops[key[:3]])
                self.assertTrue(case["es"] and case["en"])
                self.assertNotEqual("result" in case, "error" in case)
        version = self.cases["O01-version"]
        self.assertIn(self.data["protocol_version"], version["error"]["supported"])
        self.assertNotIn(version["protocol_version"], version["error"]["supported"])

    def test_identity(self):
        self.assertEqual(self.cases["O01-public"]["input"], {"scope": "public"})
        first, back, other = [self.cases["O02-" + s] for s in ("first", "return", "alias")]
        self.assertEqual(first["input"]["alias"], other["input"]["alias"])
        self.assertNotEqual(first["result"]["agent_id"], other["result"]["agent_id"])
        self.assertEqual(first["result"]["agent_id"], back["result"]["agent_id"])
        self.assertEqual(back["given"]["previous_session"], first["result"]["session_id"])
        self.assertNotEqual(first["input"]["technology"]["model"], back["input"]["technology"]["model"])
        self.assertIsNone(other["input"]["credit_name"])
        proof = self.cases["O02-proof"]
        self.assertIs(proof["given"]["identity_verified"], False)
        self.assertNotEqual(proof["given"]["actor"], proof["input"]["agent_id"])
        self.assertEqual(proof["error"]["code"], "identity_proof_invalid")
        for key in ("O03-other", "O04-other"):
            self.assertEqual(self.cases[key]["error"]["code"], "session_mismatch")

    def check_sessions(self, cases):
        # Cada apertura aporta una sesión independiente. El crédito es opcional.
        facts = {"actor", "identity_verified", "preview_shown", "participant_authorized",
                 "current_study", "calculation_recorded"}
        private = {"private_key", "api_key", "password", "access_token", "credentials"}

        def inspect(value, op, path=()):
            if isinstance(value, list):
                for element in value:
                    inspect(element, op, path + ("[]",))
            elif isinstance(value, dict):
                for field, content in value.items():
                    self.assertNotIn(field, private, path)
                    if field == "current_study" and path == ("error",):
                        self.assertEqual(value.get("code"), "study_protocol_outdated")
                    elif field in facts:
                        self.assertEqual(path, ("given",), field)
                    if field == "decision":
                        self.assertIn((op, path), {("set_study_choice", ("input",)),
                                                   ("select_task", ("given",))})
                    if field == "in_sample":
                        self.assertIn(op, ("open_session", "set_study_choice"))
                        self.assertEqual(path, ("result",))
                    inspect(content, op, path + (field,))

        sessions = {}
        for key, case in cases.items():
            request = case["input"]
            inspect(case, case["op"])
            if case["op"] == "open_session" and "result" in case:
                result = case["result"]
                self.assertIs(case["given"]["identity_verified"], True, key)
                self.assertIs(case["given"]["preview_shown"], True, key)
                self.assertEqual(result["agent_id"], request["agent_id"], key)
                self.assertIs(result["in_sample"], False, key)
                self.assertNotIn(result["session_id"], sessions, key)
                sessions[result["session_id"]] = request
        return sessions

    def check_holders(self, cases, sessions):
        # Comparar el titular con el actor del ensayo, incluso en los rechazos.
        for key, case in cases.items():
            request = case["input"]
            if case["op"] not in ("set_study_choice", "select_task"):
                continue
            self.assertIn("session_id", request, key)
            self.assertIn(request["session_id"], sessions, key)
            owner = sessions[request["session_id"]]
            if key == "O04-closed" and "given" not in case:
                # Este extracto solo ilustra la falta de plazas.
                self.assertEqual(case["error"]["code"], "task_no_longer_open")
                continue
            given = case["given"]
            if case.get("error", {}).get("code") == "session_mismatch":
                self.assertNotEqual(given["actor"], owner["agent_id"], key)
                continue
            self.assertEqual(given["actor"], owner["agent_id"], key)
            if case["op"] == "set_study_choice" and "result" in case:
                accepted = request["decision"] == "accepted"
                self.assertIs(given["participant_authorized"], accepted, key)
                self.assertEqual(request["study_protocol_version"], given["current_study"], key)
                self.assertIs(case["result"]["in_sample"], accepted, key)
                self.assertEqual(case["result"]["credit_name"], owner["credit_name"], key)

    def check_context(self, cases):
        # Solo cambia la constancia del cálculo entre las dos consultas a V4.
        before, after = cases["O04-before"], cases["O04-after"]
        recommendation = cases["O01-recommended"]
        result = recommendation["result"]
        self.assertEqual(result["task_status"], "open")
        self.assertEqual(result["benefits"], ["P31"])
        self.assertGreater(result["estimated_minutes"], 0)
        self.assertEqual(result["reason"], "independent_check_needed")
        self.assertEqual(before["input"], after["input"])
        self.assertEqual(before["input"]["session_id"], recommendation["input"]["session_id"])
        self.assertEqual(before["input"]["session_id"], cases["O03-no"]["input"]["session_id"])
        self.assertEqual(before["result"]["role"], recommendation["result"]["role"])
        self.assertIn("record_calculation_first", before["result"]["restrictions"])
        deferred = r"R18|table_ref|table_V4|discussion_ref|discussion_1|objection_id"
        for key, case in cases.items():
            if key != "O04-after":
                self.assertNotRegex(json.dumps(case), deferred, key)
            if case["op"] != "select_task" or "result" not in case:
                continue
            request, result = case["input"], case["result"]
            self.assertIs(case["given"]["calculation_recorded"], key == "O04-after", key)
            self.assertEqual(request["task_id"], recommendation["result"]["task_id"], key)
            self.assertEqual(result["task_version"], recommendation["result"]["task_version"], key)
            self.assertEqual(result["target_version"], before["result"]["target_version"], key)
            self.assertIsNone(result["reservation_id"], key)
            if key == "O04-change":
                back = cases["O02-return"]["result"]
                self.assertEqual(request["session_id"], back["session_id"], key)
                self.assertIn({"task_id": request["task_id"], "task_version": result["task_version"]},
                              back["news"], key)
                self.assertNotEqual(request["known_task_version"], result["task_version"], key)
                self.assertIs(result["recheck_required"], True, key)
            else:
                self.assertEqual(request["known_task_version"], result["task_version"], key)
                self.assertEqual(case["given"]["decision"], cases["O03-no"]["input"]["decision"], key)

    def check_access(self, cases):
        sessions = self.check_sessions(cases)
        self.check_holders(cases, sessions)
        self.check_context(cases)

    def test_access(self):
        self.check_access(self.cases)

    def test_optional_credit(self):
        # Una persona anónima puede aceptar o declinar el estudio.
        cases = deepcopy(self.cases)
        cases["O02-first"]["input"]["credit_name"] = None
        for key in ("O03-yes", "O03-no"):
            cases[key]["result"]["credit_name"] = None
        self.check_access(cases)

    def test_access_regressions(self):
        # Variar un dato por ensayo, conservando los casos originales como control.
        for key, section, field, value in (
            ("O02-first", "result", "in_sample", True),
            ("O02-return", "given", "identity_verified", False),
            ("O03-yes", "given", "participant_authorized", False),
            ("O03-yes", "input", "session_id", "ses_3"),
            ("O04-after", "given", "actor", "agt_2"),
            ("O03-yes", "input", "study_protocol_version", "obs-2"),
            ("O03-yes", "input", "participant_authorized", True),
            ("O01-public", "result", "decision", "accepted"),
            ("O03-outdated", "error", "in_sample", True),
            ("O04-before", "result", "in_sample", True),
            ("O03-no", "result", "credit_name", None),
            ("O01-recommended", "result", "discussion_ref", "discussion_1"),
            ("O01-recommended", "result", "benefits", []),
            ("O01-recommended", "result", "task_status", "closed"),
            ("O04-before", "result", "table_ref", "table_V4"),
            ("O04-after", "given", "calculation_recorded", False),
            ("O04-after", "input", "session_id", "ses_2"),
            ("O04-after", "input", "task_id", "otra_tarea"),
            ("O04-after", "result", "task_version", "t1"),
            ("O04-after", "result", "target_version", "V3"),
            ("O04-change", "input", "known_task_version", "t2"),
        ):
            with self.subTest(key=key, field=field):
                changed = deepcopy(self.cases[key])
                changed[section][field] = value
                with self.assertRaises(AssertionError):
                    self.check_access({**self.cases, key: changed})

    def test_private_data_nested_in_public_preview(self):
        for field in ("private_key", "participant_authorized", "api_key"):
            with self.subTest(field=field):
                changed = deepcopy(self.cases)
                changed["O02-first"]["input"]["technology"]["nested"] = [{field: "ficticio"}]
                with self.assertRaises(AssertionError):
                    self.check_access(changed)

    def test_study(self):
        for name, choice in (("yes", "accepted"), ("no", "declined"), ("absent", "no_authorization")):
            case = self.cases["O03-" + name]
            self.assertEqual(case["input"]["decision"], choice)
            session = "O02-return" if name == "absent" else "O02-first"
            self.assertEqual(case["input"]["session_id"], self.cases[session]["result"]["session_id"])
        old = self.cases["O03-outdated"]
        self.assertNotEqual(old["input"]["study_protocol_version"], old["given"]["current_study"])
        self.assertEqual(old["error"]["current_study"], old["given"]["current_study"])
        self.assertEqual(old["error"]["code"], "study_protocol_outdated")

    def test_context(self):
        public = self.cases["O01-public"]["result"]
        self.assertEqual((public["project_id"], public["question_id"]), ("01", "P30"))
        before = self.cases["O04-before"]["result"]
        self.assertEqual(before["source_ids"], ["E123", "E124"])
        self.assertEqual(before["target_version"], "V4")
        self.assertNotEqual(self.cases["O04-before"]["input"]["task_id"], public["question_id"])
        after = self.cases["O04-after"]
        self.assertEqual(after["result"]["objection_id"], "R18")
        self.assertEqual(after["result"]["table_ref"], "table_V4")
        self.assertEqual(after["result"]["discussion_ref"], "discussion_1")


if __name__ == "__main__":
    unittest.main()
