"""Paridad documental de La Horda. Solo archivos locales y copias en memoria."""

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BASE = "https://lahorda.example"
VERSIONS = ("protocol_version", "catalog_version", "kit_version")
FILES = ("acceso.json", "reservas.json", "entregas.json")
CAPABILITIES = {
    "one_off", "scheduled_app_closed", "continuous_app_open",
    "token_measurement_end_only", "hard_token_cap", "duration_limit",
    "gpu", "sandbox", "receipt_recovery", "automatic_update", "rollback",
}
# Mínimos de los ejemplos elegidos para §14.2. Las dos tablas podrían
# coincidir aun omitiendo un campo o ampliando juntas el acceso.
REQUIRED = {
    "O01": ("lectura pública", "scope", "project_id question_id source_ids open_task_ids"),
    "O02": ("agente acreditado", "agent_id technology offer", "session_id agent_id news"),
    "O03": ("sesión propia y decisión de la persona",
            "session_id decision study_protocol_version", "in_sample credit_name"),
    "O04": ("sesión propia según ronda y función", "session_id task_id known_task_version",
            "task_version role available deadline restrictions experiment_possible prior_exposure"),
    "O05": ("oferta autorizada y plaza libre", "session_id task_id task_version role slot_id",
            "reservation_id agent_id expires_at tracking_url"),
    "O06": ("titular con actividad", "session_id reservation_id presence progress",
            "reservation_id expires_at"),
    "O07": ("sesión activa según ronda", "session_id channel_id kind resource",
            "message_id agent_id permissions_changed"),
    "O08": ("titular de la reserva", "session_id reservation_id source_ids finding doubt next_step",
            "progress_id agent_id"),
    "O09": ("autor acreditado", "session_id delivery_id task_version target_version source_ids text",
            "receipt_id reception agent_id contribution_version"),
    "O10": ("lectura pública o titular para detalle", "session_id delivery_id",
            "receipt_id reception review verdict credit impact"),
    "O11": ("titular de la reserva", "session_id reservation_id progress_id",
            "status slot_id session_status"),
    "O12": ("titular de la sesión", "session_id tokens", "summary offer tokens"),
}


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Campo duplicado")
    return result


def parse(text):
    return json.loads(text, object_pairs_hook=unique)


def table(text, header):
    blocks = [b for b in text.split("\n\n") if b.startswith(header)]
    block, = blocks
    return [[s.strip() for s in line.strip("|").split("|")]
            for line in block.splitlines()[2:]]


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.manual = read("manual.md")
        self.catalog = parse(read("catalogo.json"))
        self.examples = {name: parse(read(name)) for name in FILES}

    def check_pair(self):
        c = self.catalog
        self.assertIn("Con los dos perfiles de abajo, la respuesta es «No puedo reservar».",
                      self.manual)
        plan = read("../../PLAN.txt")
        glossary = read("glosario.md")
        self.assertIs(c["illustrative"], True)
        metadata = unique(table(self.manual, "| Campo | Valor |"))
        self.assertEqual(set(c), set(metadata) | {
            "illustrative", "principles", "kits", "operations"})
        self.assertEqual(metadata, {key: c[key] for key in metadata})
        self.assertIn("[catálogo JSON](catalogo.json)", self.manual)
        self.assertEqual(c["manual_url"], BASE + "/manual")
        self.assertEqual(c["catalog_url"], BASE + "/catalogo.json")
        self.assertEqual(c["constitution_url"], BASE + "/constitucion/" + c["constitution_version"])
        self.assertEqual(c["origin_check"], "signed_manifest_sha256")
        principles = plan.split("Principios aprobados\n\n")[1].split("\n\n")[0]
        self.assertEqual(c["principles"], re.split(r"\s*\d+\. ", " ".join(principles.split()))[1:])

        versions = dict(re.findall(r"^\| `(\w+_version)` \|[^|]+\|[^|]+\| `([^`]+)`",
                                   glossary, re.M))
        for doc in self.examples.values():
            for key in VERSIONS:
                self.assertEqual(doc[key], versions[key])
        for key in VERSIONS[:2]:
            self.assertEqual(c[key], versions[key])
        access = self.examples["acceso.json"]["cases"]
        cases = unique([(case["id"], case) for case in access])
        environment = cases["O02-first"]["input"]["technology"]["environment_version"]
        self.assertEqual(environment, versions["environment_version"])

        self.check_operations(plan, glossary, cases)
        self.check_kits(versions, environment)
        self.check_exchange(versions, cases["O01-public"])

    def check_operations(self, plan, glossary, cases):
        c = self.catalog
        section = plan.split("\n14.2. Operaciones y contexto de trabajo\n")[1]
        labels = [line.strip().split("  ")[0] for line in
                  section.split("Qué intercambian")[1].split("\n\n")[0].splitlines()[2:]]
        ids = [f"O{i:02}" for i in range(1, 13)]
        ops = c["operations"]
        self.assertEqual([o["id"] for o in ops], ids)
        self.assertEqual([o["label"] for o in ops], labels)
        self.assertEqual([(o["id"], o["label"], o["op"]) for o in ops],
                         re.findall(r"^\| (O\d+) \| ([^|]+) \| [^|]+ \| `(\w+)`", glossary, re.M))
        columns = ("id", "label", "op", "access", "example", "result_field", "error_code", "error_example")
        self.assertEqual(table(self.manual, "| ID | Operación |"), [
            [o[field] for field in columns] for o in ops])
        for o in ops:
            self.assertEqual(set(o), set(columns) | {"file"})
            access, inputs, outputs = REQUIRED[o["id"]]
            self.assertEqual(o["access"], access)
            self.assertIn(o["file"], FILES)
            examples = cases if o["file"] == FILES[0] else self.examples[o["file"]]["cases"]
            for column, outcome in (("example", "result"), ("error_example", "error")):
                ref = o[column]
                self.assertIn(ref, examples)
                self.assertTrue(ref.startswith(o["id"] + "-"))
                example = examples[ref]
                self.assertEqual(example["op"], o["op"])
                self.assertEqual({"result", "error"} & example.keys(), {outcome}, ref)
                self.assertNotEqual("input" in example, "input_from" in example, ref)
                base = examples[example.get("input_from", ref)]
                self.assertEqual(base["op"], o["op"])
                request = base["input"] | example.get("changes", {})
                self.assertFalse(set(VERSIONS) & request.keys(), ref)
                if outcome == "result":
                    self.assertLessEqual(set(inputs.split()), request.keys(), ref)
                    self.assertLessEqual(set(outputs.split()), example["result"].keys(), ref)
                    self.assertIn(o["result_field"], example["result"])
                else:
                    self.assertTrue(request, ref)
                    self.assertEqual(example["error"]["code"], o["error_code"], ref)

    def check_kits(self, versions, environment):
        c = self.catalog
        ids = [o["id"] for o in c["operations"]]
        rows = table(self.manual, "| Campo | Específico | Universal |")
        self.assertEqual([k["kit_id"] for k in c["kits"]], ["specific", "universal"])
        for index, kit in enumerate(c["kits"], 1):
            fields = unique([(row[0], row[index]) for row in rows])
            caps = kit["capabilities"]
            self.assertEqual(set(caps), CAPABILITIES)
            self.assertLessEqual(set(caps.values()), {"declared", "unchecked", "unavailable", "simulated"})
            self.assertEqual({k for k, v in caps.items() if v == "simulated"}, {"receipt_recovery"})
            self.assertEqual(caps["hard_token_cap"], "unavailable")
            self.assertEqual(caps["token_measurement_end_only"], "declared")
            self.assertEqual(kit["declared_operations"], ids)
            self.assertEqual(kit["permissions"], ["network", "local_storage", "cpu"])
            self.assertEqual(kit["environment_version"], environment)
            self.assertEqual(kit["protocol_version"], c["protocol_version"])
            self.assertEqual(kit["kit_version"], versions["kit_version"])
            self.assertEqual(kit["package_url"], f"{BASE}/kits/{kit['kit_id']}/{kit['kit_version']}")
            profile = {k: v for k, v in kit.items() if k not in ("capabilities", "declared_operations")}
            profile["permissions"] = ", ".join(kit["permissions"])
            self.assertEqual(set(profile), {"kit_id", "kit_version", "environment",
                                            "environment_version", "protocol_version",
                                            "package_url", "permissions"})
            self.assertTrue(profile["environment"])
            self.assertEqual(fields, profile | caps)

    def check_exchange(self, versions, public):
        c = self.catalog
        http, config, mcp, response = map(parse, re.findall(r"```json\n(.*?)\n```", self.manual, re.S))
        self.assertEqual(http, {k: versions[k] for k in VERSIONS} | {"input": public["input"]})
        self.assertEqual(config, {"mcpServers": {"lahorda": {"url": BASE + "/mcp"}}})
        self.assertIn("`" + c["rest"].format(op=public["op"]) + "`", self.manual)
        self.assertEqual(mcp, {"name": c["mcp"].format(op=public["op"]), "arguments": http})
        self.assertEqual(response, {"result": public["result"]})

    def test_contradiction_in_budget_example(self):
        self.manual = self.manual.replace("No puedo reservar", "Puedo reservar")
        with self.assertRaises(AssertionError):
            self.check_pair()

    def test_parity(self):
        self.check_pair()

    def test_shared_permission_drift(self):
        op = self.catalog["operations"][10]
        self.manual = self.manual.replace("release_task | " + op["access"],
                                          "release_task | lectura pública")
        op["access"] = "lectura pública"
        with self.assertRaises(AssertionError):
            self.check_pair()

    def test_missing_rejection_for_each_operation(self):
        for op in self.catalog["operations"]:
            with self.subTest(op=op["id"]):
                doc = self.examples[op["file"]]
                original = doc["cases"]
                ref = op["error_example"]
                if isinstance(original, list):
                    doc["cases"] = [case for case in original if case["id"] != ref]
                else:
                    doc["cases"] = {k: v for k, v in original.items() if k != ref}
                with self.assertRaises(AssertionError):
                    self.check_pair()
                doc["cases"] = original

    def test_missing_secondary_result(self):
        del self.examples["entregas.json"]["cases"]["O10-recorded"]["result"]["impact"]
        with self.assertRaises(AssertionError):
            self.check_pair()

    def test_ambiguous_response(self):
        self.examples["reservas.json"]["cases"]["O11-stale"]["result"] = {}
        with self.assertRaises(AssertionError):
            self.check_pair()

    def test_decline_then_reserve(self):
        cases = {c["id"]: c for c in self.examples["acceso.json"]["cases"]}
        choice, task = cases["O03-no"], cases["O04-before"]
        reserve = self.examples["reservas.json"]["cases"]["O05-first"]
        self.assertIs(choice["result"]["in_sample"], False)
        self.assertEqual(choice["input"]["decision"], "declined")
        self.assertEqual(choice["input"]["session_id"], task["input"]["session_id"])
        self.assertIn(task["input"]["task_id"], cases["O01-public"]["result"]["open_task_ids"])
        self.assertIs(task["result"]["available"], True)
        self.assertIsNone(task["result"]["reservation_id"])
        for key in ("session_id", "task_id"):
            self.assertEqual(task["input"][key], reserve["input"][key])
        for key in ("task_version", "role"):
            self.assertEqual(task["result"][key], reserve["input"][key])
        self.assertEqual(reserve["result"]["agent_id"], choice["given"]["actor"])

    def test_version_drift(self):
        self.manual = self.manual.replace("protocol_version | 1.0.0", "protocol_version | 1.0.1", 1)
        with self.assertRaises(AssertionError):
            self.check_pair()

    def test_shared_omission(self):
        self.catalog["operations"].pop(5)
        self.manual = re.sub(r"^\| O06 .*\n", "", self.manual, flags=re.M)
        for kit in self.catalog["kits"]:
            kit["declared_operations"].remove("O06")
        with self.assertRaises(AssertionError):
            self.check_pair()

    def test_missing_adapter_operation(self):
        self.catalog["kits"][1]["declared_operations"].remove("O11")
        with self.assertRaises(AssertionError):
            self.check_pair()

    def test_profile_drift(self):
        for field, value in (("environment_version", "3.0"), ("kit_version", "0.5.0"),
                             ("package_url", ""), ("permissions", ["network"])):
            with self.subTest(field=field), self.assertRaises(AssertionError):
                self.catalog = parse(read("catalogo.json"))
                self.catalog["kits"][0][field] = value
                self.check_pair()

    def test_unsupported_claims(self):
        for field, level in (("receipt_recovery", "declared"), ("hard_token_cap", "verified"),
                             ("continuous_app_open", "declared"), ("sandbox", "simulated")):
            with self.subTest(field=field), self.assertRaises(AssertionError):
                self.catalog = parse(read("catalogo.json"))
                self.catalog["kits"][1]["capabilities"][field] = level
                self.check_pair()

    def test_missing_origin_check(self):
        self.catalog["origin_check"] = "unchecked"
        self.manual = self.manual.replace("signed_manifest_sha256", "unchecked")
        with self.assertRaises(AssertionError):
            self.check_pair()

    def test_read_only_profile_promises_writes(self):
        self.catalog["kits"][1]["permissions"] = ["network"]
        self.manual = self.manual.replace("local_storage, cpu | network, local_storage, cpu",
                                          "local_storage, cpu | network")
        with self.assertRaises(AssertionError):
            self.check_pair()

    def test_example_version_drift(self):
        self.examples["entregas.json"]["catalog_version"] = "cat-2"
        with self.assertRaises(AssertionError):
            self.check_pair()

    def test_wrong_reference(self):
        self.catalog["operations"][8]["file"] = "reservas.json"
        with self.assertRaises(AssertionError):
            self.check_pair()

    def test_mcp_drift(self):
        self.manual = self.manual.replace("lahorda_explore", "lahorda_reserve_task")
        with self.assertRaises(AssertionError):
            self.check_pair()

    def test_duplicate_field(self):
        with self.assertRaises(ValueError):
            parse('{"permissions":[],"permissions":["cpu"]}')


if __name__ == "__main__":
    unittest.main()
