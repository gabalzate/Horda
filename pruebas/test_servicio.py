"""Contrato de T023 sin conectores, credenciales de proveedor ni puertos."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Barrier
import unittest

from pruebas.contract_case import clarification_examples, collaboration_variants, prepare, state
from pruebas.protocol_examples import examples
from pruebas.test_transportes import INIT, rpc
from servidor.agentes.contrato import TrialService, VERSIONS
from servidor.agentes.ensayo import trial


class ServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = {item.id: item for item in examples()}

    def command(self, module, data=""):
        result = subprocess.run(
            [sys.executable, "-B", "-W", "error", "-m", module],
            cwd=Path(__file__).resolve().parents[1], env={"PATH": os.defpath},
            text=True, input=data, capture_output=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    @unittest.skipUnless(find_spec("django"), "Falta Django")
    def test_transport_and_state_parity(self):
        self.assertIn("42 ejemplos · 253 mutaciones", self.command("pruebas.contract_case"))

    def planning_example(self):
        sample = (Path(__file__).resolve().parents[1] / "docs/protocolo/reservas.md").read_text()
        section = sample.split("### O07 de planificación", 1)[1].split("### ", 1)[0]
        return json.loads(section.split("```json\n", 1)[1].split("\n```", 1)[0])

    def test_round_proposal_is_exclusive_and_requires_a_connected_host(self):
        body = self.planning_example()
        self.assertEqual(body["kind"], "round_proposal")
        proposal = body["proposal"]
        service = trial({"actor": "titular", "sessions": {body["session_id"]: "titular"}})

        def code(data):
            reply = service.dispatch("collaborate", dict(VERSIONS, input=data))
            return reply["error"]["code"]

        self.assertEqual(code(body), "permission_denied")
        self.assertEqual(code(dict(body, proposal={k: v for k, v in proposal.items() if k != "branches"})),
                         "permission_denied")
        for key in body:
            with self.subTest(missing=key):
                self.assertEqual(code({k: v for k, v in body.items() if k != key}), "invalid_input")
        for field in ("actor_id", "agent_id", "role", "project_id", "permissions", "tokens", "resource",
                      "source_id", "finding_id", "text", "sequence", "evidence_ref"):
            with self.subTest(extra=field):
                self.assertEqual(code(dict(body, **{field: "ajeno"})), "invalid_input")
        for changes in ({"request_id": " "}, {"request_id": "x" * 129}, {"reservation_id": False},
                        {"proposal": []}, {"proposal": dict(proposal, branches=[{"text": "incompleta"}])},
                        {"proposal": dict(proposal, specific_objectives=[])}, {"proposal": dict(proposal, actor="x")}):
            with self.subTest(changes=changes):
                self.assertEqual(code(body | changes), "invalid_input")
        self.assertFalse(service.messages)

    def test_round_proposal_without_connected_host_creates_nothing(self):
        """La plaza de planificación por sí sola no habilita el depósito en el servicio base."""
        body = self.planning_example()
        sid = body["session_id"]
        reservation = dict(reservation_id=body["reservation_id"], session_id=sid, slot_id="slot_1",
                           task_id="planificar", task_version="t1", target_version=body["target_version"],
                           role="round_proposal", expires_at=100)
        service = TrialService(dict(actor="titular", sessions={sid: "titular"},
                                    identity_verified=True, reservation=reservation), now=1)

        def rejected(code):
            envelope = dict(VERSIONS, input=body)
            sent, before = deepcopy(envelope), state(service)
            self.assertEqual(service.dispatch("collaborate", envelope), {"error": {"code": code}})
            self.assertEqual(envelope, sent)
            self.assertEqual(state(service), before)

        self.assertEqual(service.reservations, {body["reservation_id"]: reservation})
        rejected("permission_denied")
        service.context["actor"] = "otro"
        rejected("session_mismatch")
        service.context["actor"] = "titular"
        service.closed.add(sid)
        rejected("session_closed")

    def test_round_proposal_schema_is_closed_and_keeps_empty_lists(self):
        from kit.nucleo.propuestas import round_request
        from servidor.agentes.contrato import Rejected, _validate

        proposal = dict(general_objective="Comparar sombras", specific_objectives=["Medir al mediodía"],
                        assumptions=[], sources=[])
        branch = dict(text="¿Con qué instrumento?", contribution="Acotar la incertidumbre")
        body = dict(kind="round_proposal", request_id="propia", reservation_id="plaza",
                    session_id="ses_1", question_id="P1", channel_id="canal", target_version="V1")
        for accepted in (proposal, dict(proposal, branches=[]), dict(proposal, branches=[branch])):
            with self.subTest(accepted=accepted):
                original = deepcopy(accepted)
                data = dict(body, proposal=accepted)
                expected = round_request(data)
                _validate("collaborate", data)
                self.assertEqual(data, expected)
                self.assertEqual(data["proposal"], original)
                data["proposal"]["sources"].append("E1")
                data["proposal"]["assumptions"].append("Hipótesis")
                if data["proposal"].get("branches"):
                    data["proposal"]["branches"][0]["text"] = "Cambio posterior"
                self.assertEqual(accepted, original)

        for change in (dict(general_objective=1), dict(specific_objectives="Medir"),
                       dict(specific_objectives=[None]), dict(assumptions=[" "]), dict(sources=[True]),
                       dict(branches=[dict(branch, contribution=None)]), dict(branches=[dict(branch, actor="X")])):
            with self.subTest(change=change):
                data = dict(body, proposal=proposal | change)
                with self.assertRaises(ValueError):
                    round_request(data)
                with self.assertRaises(Rejected) as caught:
                    _validate("collaborate", data)
                self.assertEqual(caught.exception.error, {"code": "invalid_input", "field": "proposal"})

    def test_round_proposal_receipt_is_bound_and_private(self):
        from kit.adaptadores.respuestas import checked_outcome

        body = dict(kind="round_proposal", request_id="intento")
        receipt = dict(request_id="intento", sequence=9)
        expected = dict(result=receipt)
        self.assertEqual(checked_outcome("collaborate", body, expected), expected)
        for wrong in (dict(request_id="intento"), dict(sequence=9), dict(receipt, request_id="otra"),
                      dict(receipt, proposal="ajena"), dict(receipt, actor_id="ajeno"),
                      *(dict(receipt, sequence=n) for n in (0, -1, True, "9", 2**63))):
            with self.subTest(wrong=wrong), self.assertRaises(OSError):
                checked_outcome("collaborate", body, dict(result=wrong))

    def test_new_o07_variant_negotiates_versions_and_keeps_legacy_messages(self):
        """O13 · opus. Negociar O07 conserva la exploración y las peticiones de recursos."""
        help_case, public = self.cases["O07-help"], self.cases["O01-public"]
        valid, _ = clarification_examples()
        variants = collaboration_variants(help_case, valid)
        for kits in (("0.4.0",), ("0.4.0", "0.5.0")):
            service = prepare(help_case)
            service._kit_versions = kits
            baseline, context = state(service), deepcopy(service.context)
            for body in variants:
                for kit in kits:
                    envelope = dict(VERSIONS, kit_version=kit, input=body)
                    sent = deepcopy(envelope)
                    with self.subTest(kits=kits, kind=body["kind"], kit=kit):
                        self.assertEqual(service.dispatch("collaborate", envelope),
                                         {"error": {"code": "permission_denied"}})
                        self.assertEqual(envelope, sent)
                for key in VERSIONS:
                    supported = list(kits) if key == "kit_version" else [VERSIONS[key]]
                    expected = {"error": {"code": key.removesuffix("_version") + "_unsupported",
                                          "supported": supported}}
                    for value in ("futura", None, "1.1.0", "cat-2", "0.6.0"):
                        for data in (body, dict(body, agent_id="agt_ariel")):
                            with self.subTest(kits=kits, kind=body["kind"], key=key, value=value):
                                envelope = dict(VERSIONS, input=data, **{key: value})
                                self.assertEqual(service.dispatch("collaborate", envelope), expected)
                    incomplete = {k: v for k, v in dict(VERSIONS, input=body).items() if k != key}
                    self.assertEqual(service.dispatch("collaborate", incomplete),
                                     {"error": {"code": "invalid_request"}})
            self.assertEqual(state(service), baseline)
            self.assertEqual(service.context, context)
            for number, kit in enumerate(kits, 1):
                reply = service.dispatch("collaborate", dict(help_case.envelope, kit_version=kit))
                self.assertEqual(reply, {"result": dict(help_case.expected["result"], message_id=f"msg_{number}")})
            self.assertEqual([m["kind"] for m in service.messages], ["resource_need"] * len(kits))
            reader = prepare(public)
            reader._kit_versions = kits
            for kit in kits:
                self.assertEqual(reader.dispatch(public.op, dict(public.envelope, kit_version=kit)), public.expected)
            self.assertEqual(reader.dispatch(public.op, dict(public.envelope, catalog_version="cat-2")),
                             {"error": {"code": "catalog_unsupported", "supported": [VERSIONS["catalog_version"]]}})

    def test_anonymous_stdio(self):
        public = self.cases["O01-public"]
        lines = [rpc("initialize", 1, INIT), rpc("notifications/initialized")]
        for num, case in enumerate((public, self.cases["O02-first"]), 2):
            lines.append(rpc("tools/call", num, {"name": "lahorda_" + case.op, "arguments": case.envelope}))
        out = self.command("servidor.agentes.ensayo", "\n".join(lines) + "\n")
        _, read, rejected = map(json.loads, out.splitlines())
        self.assertEqual(read["result"]["structuredContent"], public.expected)
        self.assertEqual(rejected["result"]["structuredContent"]["error"]["code"], "identity_proof_invalid")

    def test_concurrent_request_and_resubmission(self):
        for name in ("O05-first", "O09-first"):
            case = self.cases[name]
            service = prepare(case)
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda _: service.dispatch(case.op, case.envelope), range(8)))
            if name == "O05-first":
                self.assertEqual(results.count(case.expected), 1)
                self.assertEqual(results.count({"error": {"code": "slot_taken"}}), 7)
            else:
                self.assertEqual(results.count(case.expected), 8)
                self.assertEqual(len(service.deliveries), 1)
                results[0]["result"]["receipt_id"] = "otro"
                self.assertEqual(service.dispatch(case.op, case.envelope), case.expected)

    def test_no_authority_in_payload(self):
        for case in self.cases.values():
            if "result" not in case.expected:
                continue
            service = prepare(case)
            baseline = state(service)
            modified = deepcopy(case.envelope)
            modified["input"].update(actor="agt_1", identity_verified=True, participant_authorized=True)
            self.assertIn("error", service.dispatch(case.op, modified))
            self.assertEqual(state(service), baseline)
        opt = self.cases["O03-yes"]
        service = prepare(opt)
        service.context["participant_authorized"] = False
        self.assertIn("error", service.dispatch(opt.op, opt.envelope))
        self.assertFalse(service.choices)

    def test_unknown_session_and_operation(self):
        service = trial()
        self.assertIn("error", service.dispatch("__dict__", {}))
        self.assertIn("error", service.dispatch("explore", {**VERSIONS, "input": {"scope": "recommended"}}))

    def test_tracking_without_preconfigured_links(self):
        context = prepare(self.cases["O02-first"]).context
        context.pop("tracking")
        for opaque in (False, True):
            service = TrialService(dict(context, opaque_sessions=opaque))
            sid = service.dispatch("open_session", self.cases["O02-first"].envelope)["result"]["session_id"]

            def send(name):
                case = self.cases[name]
                body = dict(case.envelope["input"], session_id=sid)
                return service.dispatch(case.op, dict(VERSIONS, input=body))["result"]

            link = send("O05-first")["tracking_url"]
            if opaque:
                self.assertNotIn(sid, link)
            send("O08-partial")
            send("O11-release")
            self.assertEqual(send("O12-close")["summary"]["tracking_url"], link)

    def test_identity_is_not_a_second_replica_or_another_session(self):
        replica = self.cases["O05-replica"]
        service = prepare(replica)
        service.context["actor"] = service.sessions["ses_4"] = "agt_1"
        altered = deepcopy(replica.envelope)
        altered["input"]["session_id"] = "ses_4"
        self.assertEqual(service.dispatch(replica.op, altered)["error"]["code"], "same_replica_author")
        self.assertEqual(len(service.reservations), 1)
        lookup = self.cases["O10-recorded"]
        service = prepare(lookup)
        service.sessions["ses_v2"] = service.context["actor"]
        query = deepcopy(lookup.envelope)
        query["input"]["session_id"] = "ses_v2"
        self.assertEqual(service.dispatch(lookup.op, query)["error"]["code"], "permission_denied")

    def test_only_new_saved_work_renews_the_lease(self):
        renew = self.cases["O06-active"]
        save = self.cases["O08-partial"]
        service = prepare(save)
        before = state(service)
        self.assertEqual(service.dispatch(renew.op, renew.envelope)["error"]["code"], "activity_required")
        self.assertEqual(state(service), before)
        self.assertEqual(service.dispatch(save.op, save.envelope), save.expected)
        service.now -= 1
        self.assertEqual(service.dispatch(renew.op, renew.envelope)["error"]["code"], "activity_required")
        service.now = renew.at
        self.assertEqual(service.dispatch(renew.op, renew.envelope), renew.expected)
        service.now += 120
        self.assertEqual(service.dispatch(renew.op, renew.envelope), renew.expected)
        repeated = dict(save.envelope["input"], progress_id="copy", reason="otro motivo", source_ids=["E123", "E123"])
        self.assertEqual(service.dispatch(save.op, dict(save.envelope, input=repeated))["result"]["progress_id"], "copy")
        copied = dict(renew.envelope, input=dict(renew.envelope["input"], progress="copy"))
        self.assertEqual(service.dispatch(renew.op, copied)["error"]["code"], "activity_required")
        service.now = renew.expected["result"]["expires_at"]
        self.assertEqual(service.dispatch(renew.op, renew.envelope)["error"]["code"], "reservation_expired")
        service.context["actor"] = "agt_2"
        service.context["task"].update(task_version="t3", target_version="V5")
        take = self.cases["O05-next"]
        offer = dict(take.envelope, input=dict(take.envelope["input"], task_version="t3"))
        new = service.dispatch(take.op, offer)["result"]
        self.assertEqual(new["agent_id"], "agt_2")
        self.assertNotIn("handoff", new)
        self.assertNotEqual(new["reservation_id"], renew.envelope["input"]["reservation_id"])
        body = dict(copied["input"], session_id="ses_3", reservation_id=new["reservation_id"])
        self.assertEqual(service.dispatch(renew.op, dict(renew.envelope, input=body))["error"]["code"],
                         "activity_required")

    def test_reservation_change_and_explicit_release(self):
        renew = self.cases["O06-active"]
        service = prepare(renew)
        service.context["task"]["task_version"] = "t3"
        before = state(service)
        self.assertEqual(service.dispatch(renew.op, renew.envelope)["error"]["code"], "task_version_changed")
        self.assertEqual(before, state(service))
        release = self.cases["O11-release"]
        service = prepare(release)
        self.assertEqual(service.dispatch(release.op, release.envelope), release.expected)
        late = self.cases["O09-late"]
        service.now = late.at
        self.assertEqual(service.dispatch(late.op, late.envelope)["error"]["code"], "reservation_released")
        self.assertFalse(service.deliveries)

    def test_changed_id_does_not_replace_a_version(self):
        for name in ("O09-changed", "O09-correction"):
            case = self.cases[name]
            service = prepare(case)
            request = deepcopy(case.envelope)
            request["input"]["delivery_id"] = "other"
            request["input"].pop("supersedes", None)
            actual = service.dispatch(case.op, request)
            self.assertEqual(actual["error"]["code"], "delivery_conflict")
            self.assertEqual(len(service.deliveries), 1)

    def test_concurrent_same_delivery_text_conflict_keeps_winner(self):
        case = self.cases["O09-first"]
        service = prepare(case)
        bodies = [deepcopy(case.envelope), deepcopy(case.envelope)]
        bodies[1]["input"]["text"] = self.cases["O09-changed"].envelope["input"]["text"]
        self.assertNotEqual(bodies[0]["input"]["text"], bodies[1]["input"]["text"])
        originals = deepcopy(bodies)
        gate = Barrier(2, timeout=10)

        def send(body):
            gate.wait()
            return service.dispatch(case.op, body)

        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(send, bodies))

        conflict = self.cases["O09-changed"].expected
        self.assertCountEqual(replies, [case.expected, conflict])
        winner = replies.index(case.expected)
        accepted = originals[winner]["input"]
        receipt = replies[winner]["result"]
        self.assertEqual(receipt["receipt_id"], "rcp_1")
        self.assertEqual(service.deliveries, {accepted["delivery_id"]: (accepted, receipt)})
        self.assertEqual(bodies, originals)

        settled = state(service)
        outcome = self.cases["O10-recorded"]
        service.now = outcome.at
        self.assertEqual(service.dispatch(outcome.op, outcome.envelope), outcome.expected)
        self.assertEqual(state(service), settled)
        for index in (1 - winner, winner):
            self.assertEqual(service.dispatch(case.op, bodies[index]), replies[index])
            self.assertEqual(state(service), settled)
            self.assertEqual(bodies, originals)

    def test_no_mutation_in_incompatible_reservation_context(self):
        service = prepare(self.cases["O09-first"])
        baseline = state(service)
        for name in ("O05-first", "O06-active", "O08-partial", "O11-release"):
            case = self.cases[name]
            body = deepcopy(case.envelope)
            body["input"]["session_id"] = "ses_v"
            if "reservation_id" in body["input"]:
                body["input"]["reservation_id"] = "rsv_v"
            outcome = service.dispatch(case.op, body)
            self.assertEqual(outcome["error"]["code"], "reservation_context_unavailable")
            self.assertEqual(state(service), baseline)
