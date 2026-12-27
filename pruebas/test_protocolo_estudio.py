"""Validación local del protocolo ficticio del estudio de La Horda."""

import json
import unittest

from servidor.telemetria.protocolo import canonical_protocol, example_protocol, validate_protocol


class ProtocolTests(unittest.TestCase):
    def test_roundtrip_and_independent_snapshot(self):
        original = example_protocol()
        checked = validate_protocol(original)
        raw = canonical_protocol(dict(reversed(list(original.items()))))
        self.assertEqual(json.loads(raw), original)
        self.assertEqual(canonical_protocol(checked), raw)
        self.assertIn("especialización".encode(), raw)
        original["population"]["event_ids"].append("E2")
        self.assertEqual(checked["population"]["event_ids"], ["E1"])
        self.assertNotEqual(canonical_protocol(original), raw)

    def test_nested_key_order_and_multilingual_text(self):
        original = example_protocol()
        original["objectives"] = "Décrire les relèves. 交代と品質を記述する。"
        original["variables"]["consenso"] = "الاتفاقات والاعتراضات المعلّقة."
        snapshot = json.dumps(original, ensure_ascii=False)
        reordered = json.loads(snapshot, object_pairs_hook=lambda pairs: dict(reversed(pairs)))
        for key in ("variables", "population", "secondary_metrics"):
            self.assertNotEqual(list(original[key]), list(reordered[key]))
        raw = canonical_protocol(original)
        self.assertEqual(canonical_protocol(reordered), raw)
        self.assertEqual(validate_protocol(reordered), original)
        self.assertIn("交代".encode(), raw)
        self.assertIn("الاتفاقات".encode(), raw)
        reordered["variables"]["equipos"] = "Otro texto ficticio."
        self.assertNotEqual(canonical_protocol(reordered), raw)
        self.assertEqual(json.dumps(original, ensure_ascii=False), snapshot)

    def test_metric_names_ignore_unicode_case_and_outer_space(self):
        for name, other in (("Straße", "STRASSE"), ("ΤέλοΣ", "τέλος"),
                            ("Duración", "\u00a0DURACIÓN\u2003"), ("Media", " Media\t")):
            for field in ("primary_metrics", "secondary_metrics"):
                with self.subTest(name=name, field=field):
                    document = example_protocol()
                    document[field][other] = "Mediana ficticia."
                    self.assertIn(other, validate_protocol(document)[field])
                    document["primary_metrics"][name] = "Otra fórmula."
                    with self.assertRaisesRegex(ValueError, "Métrica repetida"):
                        validate_protocol(document)

    def test_all_fields_required_and_no_personal_fields(self):
        for name in example_protocol():
            with self.subTest(field=name), self.assertRaises(ValueError):
                doc = example_protocol()
                del doc[name]
                validate_protocol(doc)
        for location in ("root", "population"):
            with self.subTest(location=location), self.assertRaises(ValueError):
                doc = example_protocol()
                item = doc if location == "root" else doc[location]
                item["participant_name"] = None
                validate_protocol(doc)

    def test_period_and_inclusion(self):
        for days in (True, None, 0, -1, 1.5, "7"):
            with self.subTest(days=days), self.assertRaises(ValueError):
                doc = example_protocol()
                doc["period"]["duration_days"] = days
                validate_protocol(doc)
        for ids in ([], "E1", ["E1", "E1"], [None], ["\t"], ["x" * 129]):
            with self.subTest(events=ids), self.assertRaises(ValueError):
                doc = example_protocol()
                doc["population"]["event_ids"] = ids
                validate_protocol(doc)

    def test_observation_and_authorization(self):
        for path, value in (
            ("period.start", "after_first_session"), ("population.inclusion", " "),
            ("population.external_authorization", "credit_requested"),
            ("population.external_authorization", "accepted_for_previous_version"),
            ("assignment", "random"), ("groups", ["fundadores"]),
            ("hypothesis", ""), ("budget", None), ("objectives", True),
            ("analysis", "\n"), ("stopping_rule", ""), ("variables.errores", ""),
        ):
            with self.subTest(path=path, value=value), self.assertRaises(ValueError):
                doc = example_protocol()
                field, _, child = path.partition(".")
                if child:
                    doc[field][child] = value
                else:
                    doc[field] = value
                validate_protocol(doc)

    def test_metrics_have_distinct_names_and_formulas(self):
        for metrics in ({}, [], {"": "cálculo"}, {"Medición": " "},
                        {" Relevos entre especialidades ": "cálculo"}):
            with self.subTest(metrics=metrics), self.assertRaises(ValueError):
                doc = example_protocol()
                doc["secondary_metrics"] = metrics
                validate_protocol(doc)


class StudyTests(unittest.TestCase):
    def test_register_and_revise(self):
        from importlib.util import find_spec
        import os
        from pathlib import Path
        import subprocess
        import sys
        import tempfile

        if not find_spec("django"):
            self.skipTest("Falta Django")
        with tempfile.TemporaryDirectory(prefix="estudio-") as root:
            result = subprocess.run(
                [sys.executable, "-B", "-m", "pruebas.study_case", root],
                cwd=Path(__file__).resolve().parents[1], env={"PATH": os.defpath},
                capture_output=True, text=True, timeout=20,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "obs-1 7 obs-2 14 obs-3 14 obs-4 21")
