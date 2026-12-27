"""T034 y T035 · La recepción, el respaldo y la revisión científica son independientes."""
from dataclasses import replace
import json
import os
from unittest import TestCase, skipIf

from kit.nucleo.paquetes import External, approval, digest, prepare
from pruebas.auditoria_case import changes, exercise, selection
from pruebas.openresearch_case import documentary
from pruebas.paquete_case import tariff
from servidor.integridad.auditoria import report
from servidor.integridad.recepcion import Observation


class ReviewTests(TestCase):
    def test_four_distinct_cases(self):
        base, missing, different, wrong = list(exercise())
        self.assertEqual(base["manifiesto"], missing["manifiesto"])
        self.assertEqual(base["manifiesto"], different["manifiesto"])
        self.assertEqual(len({row["sobre"] for row in (base, missing, different, wrong)}), 4)
        self.assertNotEqual(base["manifiesto"], wrong["manifiesto"])
        self.assertEqual((base["estado"], base["obtenido"]), ("respaldada", "60"))
        for row, availability, integrity, code in (
                (missing, "missing", "unchecked", "recover_file"),
                (different, "available", "mismatch", "clarify_mismatch")):
            self.assertEqual((row["archivo"], row["integridad"]), (availability, integrity))
            self.assertEqual((row["estado"], row["declarado"]), ("no_evaluable", base["declarado"]))
            self.assertEqual(row["pendientes"], [code])
            self.assertIsNone(row["obtenido"])
            self.assertEqual(row["decisivas"]["unevaluated"], 1)
            self.assertEqual(row["decisivas"]["recomputed"], 0)
        self.assertEqual(wrong["pendientes"], [])
        self.assertEqual((wrong["estado"], wrong["obtenido"]), ("discrepante", "60"))
        self.assertEqual(wrong["decisivas"]["recomputed"], 1)
        self.assertEqual(wrong["decisivas"]["discrepant"], 1)

    def test_source_cutoff_and_reappearance(self):
        doc, inputs = tariff()
        data = inputs[1].content
        remote = External("https://datos.example/tarifa", len(data), digest(data), "2030-06-04T09:00:00Z")
        inputs[1] = replace(inputs[1], content=remote)
        approved = frozenset(approval(doc["target"], f) for f in inputs)
        preview = prepare(doc, inputs, approved=approved)
        raw = preview.release(confirmed_sha256=preview.sha256)
        good = Observation(preview.sha256, "TAB", "4", remote.url, "2030-06-04T11:00:00Z", data)
        bad = replace(good, checked_at="2030-06-04T12:00:00Z", content=b"")
        absent = replace(good, checked_at="2030-06-04T13:00:00Z", content=None)
        restored = replace(good, checked_at="2030-06-04T14:00:00Z")
        for history in ((), (bad, good), (absent, good, bad)):
            result = json.loads(report(raw, **selection(preview), observations=history))
            self.assertEqual(result["claims"][0]["estado"], "no_evaluable")
            self.assertEqual(result["claims"][1]["estado"], "respaldada")
        result = json.loads(report(raw, **selection(preview), observations=(restored, absent, good)))
        self.assertEqual(result["coverage"]["supported"], 2)
        with self.assertRaises(ValueError):
            report(raw, **(selection(preview) | dict(as_of="2020-01-01T00:00:00Z")))

    @skipIf(os.environ.get("LA_HORDA_SOLO_FICTICIOS") == "1", "Transcripción documental de T009")
    def test_documentary_coverage_and_unknown_usage(self):
        preview = documentary()
        raw = preview.release(confirmed_sha256=preview.sha256)
        options = selection(preview) | dict(decisive_ids=None)
        result = json.loads(report(raw, **options))
        self.assertIsNone(result["decisive"])
        self.assertIsNone(result["scientific_verdict"])
        self.assertIsNone(result["independent_review"])
        self.assertEqual(len(result["receipt"]["pending"]), 2)
        self.assertEqual(result["coverage"]["supported"], 3)
        self.assertEqual(result["coverage"]["recomputed"], 0)
        self.assertEqual(result["usage"]["tokens"]["state"], "unknown")
        self.assertIsNone(result["usage"]["cost_micros_eur"]["value"])
        with self.assertRaises(ValueError):
            report(raw, **selection(preview))
        tokens = dict(state="measured", value=0, source="environment")
        result = json.loads(report(raw, **options, tokens=tokens))
        self.assertEqual(result["usage"]["tokens"], tokens)
        for invalid in ({"value": False}, {"state": "unknown"}, {"source": "other"}):
            with self.assertRaises(ValueError):
                report(raw, **options, cost_micros_eur=tokens | invalid)
