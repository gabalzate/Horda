"""T038 · La coincidencia de resultados no sustituye la independencia."""
from dataclasses import replace
import unittest

from servidor.integridad.independencia import Evidence, Observation, compare, review_assessment, statement


def facts(reviewer="Iris", manifest_sha256="1" * 64, **changes):
    links = dict(author_operator=Observation("distinct", "L1"),
                 founder_operator=Observation("distinct", "L2"),
                 primary_source=Observation("shared", "L3"),
                 method=Observation("shared", "L4"),
                 model=Observation("shared", "L5"))
    links.update(changes)
    return Evidence(manifest_sha256, reviewer, frozenset({"Atlas"}), frozenset({"Vega"}), links)


def inspect(*, evidence=None, **kwargs):
    params = dict(reviewer="Iris", manifest_sha256="1" * 64, declaration=[], prior_exposure=False)
    return compare(evidence=evidence or facts(), **(params | kwargs))


class IndependenceTests(unittest.TestCase):
    def test_ambiguous_identity_and_contribution_checks(self):
        for key in ("authors", "founders"):
            proof = replace(facts(), **{key: frozenset({"Iris "})})
            self.assertFalse(inspect(evidence=proof)["eligible_external"])
        self.assertFalse(inspect(reviewer=" Iris", evidence=facts(" Iris"))["eligible_external"])
        options = dict(reviewer="Iris", author="Atlas", requester=None, requester_operator=None,
                       evidence=facts(), manifest_sha256="1" * 64, declaration=[],
                       prior_exposure=False, registered_founder=False)
        for field in ("author", "requester"):
            with self.assertRaises(ValueError):
                review_assessment(**dict(options, **{field: 0}))
        with self.assertRaises(ValueError):
            review_assessment(**dict(options, author=None))
        unchecked = review_assessment(**options)
        self.assertFalse(unchecked["eligible_external"])
        self.assertCountEqual(unchecked["reasons"], ["conflict_unchecked", "exposure_unchecked"])
        options.update(evidence=facts(conflict=Observation("none_found", "L1"),
                                      exposure=Observation("none_found", "L2")))
        self.assertTrue(review_assessment(**options)["eligible_external"])
        self.assertFalse(review_assessment(**options, previously_revealed=True)["eligible_external"])
        self.assertFalse(review_assessment(**dict(options, requester="Iris"))["eligible_external"])

    def test_relay_checks_indirect_authorship_and_requester_operator(self):
        clean = Observation("none_found", "L6")
        options = dict(reviewer="Iris", author="Atlas", requester="Nube",
                       requester_operator=Observation("distinct", "L7"),
                       evidence=facts(conflict=clean, exposure=clean), manifest_sha256="1" * 64,
                       declaration=[], prior_exposure=False, registered_founder=False)
        self.assertTrue(review_assessment(**options)["eligible_external"])
        for actor, reason in (("Iris", "self_check"), ("visitante", "unknown_authorship")):
            with self.subTest(actor=actor):
                evidence = replace(options["evidence"], authors=frozenset({"Atlas", actor}))
                result = review_assessment(**dict(options, evidence=evidence))
                self.assertFalse(result["eligible_external"])
                self.assertEqual(result["reasons"], [reason])
        shared = review_assessment(**dict(options, requester_operator=Observation("shared", "L7")))
        self.assertFalse(shared["eligible_external"])
        self.assertEqual(shared["reasons"], ["requester_operator_shared"])

    def test_relationship_does_not_determine_authorship(self):
        clean = Observation("none_found", "L6")
        options = dict(reviewer="Iris", author="Atlas", requester=None, requester_operator=None,
                       manifest_sha256="1" * 64, prior_exposure=False, registered_founder=False)
        for indirect in (False, True):
            authors = {"Atlas", "Iris"} if indirect else {"Atlas"}
            prefix = ["self_check"] if indirect else []
            for category in ("collaboration", "financial", "authorship", None):
                with self.subTest(indirect=indirect, category=category):
                    conflict = clean if category else Observation("documented", "L44")
                    proof = replace(facts(conflict=conflict, exposure=clean), authors=frozenset(authors))
                    result = review_assessment(**options, evidence=proof,
                                               declaration=[category] if category else [])
                    self.assertIs(result["author"], indirect)
                    self.assertFalse(result["eligible_external"])
                    reasons = ["declared_conflict"] if category else [
                        "documented_conflict", "contradictory_declaration"]
                    self.assertEqual(result["reasons"], prefix + reasons)

    def test_shared_model_method_or_original_do_not_prove_common_operator(self):
        result = inspect()
        self.assertTrue(result["eligible_external"])
        self.assertIsNone(result["verdict"])
        self.assertEqual(result["scope"], "recalculation")
        for k in ("model", "primary_source", "method"):
            self.assertEqual(result["links"][k]["state"], "shared")
        for k in ("instructions", "collaboration"):
            self.assertEqual(result["links"][k], dict(state="unknown", reference=None))

    def test_same_identity_or_founding_team_never_supplies_first_external_review(self):
        for name, reason in (("Atlas", "self_check"), ("Vega", "internal_review")):
            result = inspect(evidence=facts(name), reviewer=name)
            self.assertFalse(result["eligible_external"])
            self.assertIn(reason, result["reasons"])
        self.assertIn("internal_review", inspect(registered_founder=True)["reasons"])
        result = inspect(evidence=replace(facts(), authors=frozenset(), founders=frozenset()))
        self.assertEqual(result["reasons"], ["unknown_authorship", "unknown_founders"])

    def test_generic_visitor_cannot_establish_independence(self):
        for reviewer, proof, reason in (
            ("visitante", facts("visitante"), "unconfirmed_identity"),
            ("Iris", replace(facts(), authors=frozenset({"Atlas", "visitante"})), "unknown_authorship"),
            ("Iris", replace(facts(), founders=frozenset({"visitante"})), "unknown_founders"),
        ):
            with self.subTest(reason=reason):
                result = inspect(reviewer=reviewer, evidence=proof)
                self.assertFalse(result["eligible_external"])
                self.assertIn(reason, result["reasons"])
                self.assertIsNone(result["verdict"])

    def test_operator_comparisons_are_distinct_and_cannot_be_inferred(self):
        for op in ("author_operator", "founder_operator"):
            case = facts(**{op: Observation("shared", "L23")})
            self.assertEqual(inspect(evidence=case)["reasons"], [op + "_shared"])
            del case.links[op]
            self.assertEqual(inspect(evidence=case)["reasons"], [op + "_unknown"])

    def test_conflicts_and_exposure_are_independent(self):
        case = facts(conflict=Observation("documented", "L44"), exposure=Observation("documented", "L45"))
        result = inspect(evidence=case)
        self.assertCountEqual(result["reasons"], ["documented_conflict", "contradictory_declaration",
                                                 "prior_exposure", "contradictory_exposure"])
        self.assertIn("missing_declaration", inspect(declaration=None)["reasons"])
        self.assertIn("declared_conflict", inspect(declaration=["financial"])["reasons"])
        self.assertIn("prior_exposure", inspect(prior_exposure=True)["reasons"])
        self.assertIn("unknown_exposure", inspect(prior_exposure=None)["reasons"])

    def test_wrong_binding_and_free_text_rejected(self):
        for declaration in (["Nube"], ["other", "other"], True, {"name": "Iris"}, [None]):
            with self.assertRaises(ValueError):
                statement(declaration)
        for invalid in (facts(reviewer="Luz"), facts(manifest_sha256="0"*64),
                        facts(operator_id="identificador"), facts(method=Observation("shared", "nombre")),
                        facts(model=Observation("fundador", "L4"))):
            with self.assertRaises(ValueError):
                inspect(evidence=invalid)
