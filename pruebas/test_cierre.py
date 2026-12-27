"""T039 · Reglas locales del primer cierre."""
import json
import unittest

from pruebas.auditoria_case import changes, selection
from servidor.integridad.auditoria import report
from servidor.integridad.cierre import CONTROLS, Dissent, evaluate, file_checks


def proposal(**changes):
    args = dict(controls={key: "passed" for key in CONTROLS}, criterion=("Precio por hora y cláusula",),
                satisfied=True, conclusion="B cuesta 60 EUR/h en un turno de 4 h.", scope="Un solo día.",
                missing=(), blocking=(), independent=True, review="supported", dissent=(
                    Dissent("Repartir el uso en dos días.", ("Calendario alternativo",), ("Cláusula 2",),
                            "Requiere contrastar el cobro de otro turno.", ("Nube",)),))
    return evaluate(**(args | changes))


class ClosureTests(unittest.TestCase):
    def test_distinguish_missing_changed_and_unsupported(self):
        results = {}
        for name, preview, raw in changes():
            results[name] = file_checks(json.loads(report(raw, **selection(preview))))
        complete, missing = results["original"], results["ausencia"]
        changed, number = results["alteracion"], results["cifra"]
        self.assertEqual(set(complete.values()), {"passed"})
        self.assertEqual(missing["availability"], "failed")
        self.assertEqual(missing["integrity"], "unchecked")
        self.assertEqual(changed["availability"], "passed")
        self.assertEqual(changed["integrity"], "failed")
        self.assertEqual(number["integrity"], "passed")
        self.assertEqual(number["traceability"], "failed")

    def test_five_checks_required_and_evidence_blocks_even_a_favourable_review(self):
        for name in CONTROLS:
            for value in ("failed", "unchecked"):
                controls = {key: ("passed" if key != name else value) for key in CONTROLS}
                for verdict in ("supported", None):
                    result = proposal(controls=controls, review=verdict)
                    self.assertEqual(result["state"], "open")
                    self.assertEqual(result["reasons"], [name])
        for invalid in (dict(missing=("Comprobación de horas",)), dict(satisfied=False),
                        dict(blocking=(21,)), dict(review="controversy"), dict(review="insufficient")):
            self.assertEqual(proposal(**invalid)["state"], "open")

    def test_provisional_only_for_missing_external_review(self):
        for review, independent, reason in ((None, True, "external_verdict_pending"),
                                            (None, False, "external_verdict_pending"),
                                            ("supported", False, "independence_unmet")):
            result = proposal(review=review, independent=independent)
            self.assertEqual(result["state"], "provisional")
            self.assertTrue(result["open_for_review"])
            self.assertEqual(result["reasons"], [reason])

    def test_withdrawn_table_blocks_a_supported_review(self):
        decisions = {}
        for name, preview, raw in changes():
            if name not in ("original", "ausencia"):
                continue
            audit = json.loads(report(raw, **selection(preview)))
            rows = {r["artifact_id"]: r for r in audit["receipt"]["rows"] if r["essential"]}
            self.assertEqual(rows["E124"]["integrity"], "match")
            self.assertEqual(rows["TAB"]["availability"], "available" if name == "original" else "missing")
            controls = dict(file_checks(audit), reproduction="passed", scientific_validity="passed")
            decisions[name] = proposal(controls=controls)
        ready, withdrawn = decisions["original"], decisions["ausencia"]
        self.assertEqual(ready["state"], "confirmed")
        self.assertEqual(withdrawn["review"], "supported")
        self.assertTrue(withdrawn["independent"])
        self.assertTrue(withdrawn["open_for_review"])
        self.assertEqual(withdrawn["state"], "open")
        self.assertEqual(withdrawn["reasons"], ["availability", "integrity", "traceability"])

    def test_decisive_objection_blocks_even_after_reproduction(self):
        completed = proposal()
        blocked = proposal(blocking=(21,))
        self.assertEqual((completed["state"], completed["reasons"]), ("confirmed", []))
        self.assertEqual((blocked["state"], blocked["reasons"]), ("open", ["decisive_objection"]))
        self.assertTrue(blocked["open_for_review"])
        self.assertEqual(blocked["controls"]["reproduction"], "passed")
        self.assertEqual(blocked["dissent"], completed["dissent"])
        self.assertEqual(blocked["dissent"][0]["credits"], ["Nube"])

    def test_essential_evidence_precedes_external_verdict(self):
        for verdict in (None, "supported"):
            result = proposal(missing=("Anexo del turno",), review=verdict)
            self.assertEqual(result["state"], "open")
            self.assertEqual(result["missing"], ["Anexo del turno"])
            self.assertEqual(result["reasons"], ["essential_evidence_missing"])
            self.assertEqual(result["dissent"], proposal()["dissent"])

    def test_negative_or_limited_conclusion_retains_scope_and_dissent(self):
        for outcome in ("negative", "conditioned", "supported"):
            result = proposal(review=outcome)
            self.assertEqual(result["state"], "confirmed")
            self.assertFalse(result["open_for_review"])
            self.assertEqual(result["scope"], "Un solo día.")
            self.assertEqual(result["dissent"][0]["credits"], ["Nube"])

    def test_dissent_with_evidence_and_optional_credits(self):
        fields = ("Otra tarifa", ("Calendario",), ("Cláusula 2",), "Otro turno")
        for item in (Dissent(*fields), Dissent(*fields, ()), Dissent(*fields, ("Nube",))):
            result = proposal(dissent=(item,))
            self.assertEqual(result["dissent"][0]["credits"], list(item.credits))

    def test_missing_and_malformed_fields(self):
        for change in (dict(scope=" "), dict(independent=1), dict(review="majority"),
                       dict(criterion=()), dict(controls={}), dict(blocking=(True,)),
                       dict(missing=None), dict(missing=[]), dict(missing=(" ",)),
                       dict(dissent=(Dissent("Otra", (), (), "Pendiente"),))):
            with self.assertRaises(ValueError):
                proposal(**change)
