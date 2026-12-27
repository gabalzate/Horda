"""T034 · Ensayo local con la tarifa ficticia de T032 y lecturas inyectadas."""
from base64 import b64encode
from dataclasses import FrozenInstanceError, replace
from itertools import permutations
import json
from unittest import TestCase
from unittest.mock import patch

from kit.nucleo.paquetes import Artifact, External, approval, digest, encode, prepare
from pruebas.paquete_case import approved_tariff, tariff
from servidor.integridad.recepcion import Observation, checked_inputs, inspect_packet

AS_OF = "2030-06-04T19:00:00Z"
T1, T2, T3 = (f"2030-06-04T{hour}:00:00Z" for hour in (15, 16, 17))


def build(doc, files):
    permitted = frozenset(approval(doc["target"], item) for item in files)
    return prepare(doc, files, approved=permitted)


def packet(preview):
    return preview.release(confirmed_sha256=preview.sha256)


def inspect(preview, raw=None, **options):
    defaults = dict(expected_target=json.loads(preview.manifest)["document"]["target"],
                    confirmed_sha256=preview.sha256, as_of=AS_OF)
    return inspect_packet(packet(preview) if raw is None else raw, **(defaults | options))


def row(receipt, uid):
    return next(item for item in receipt.rows if item.artifact_id == uid)


class ReceiptTests(TestCase):
    def setUp(self):
        self.preview = approved_tariff()
        self.raw = packet(self.preview)

    def test_immutable_and_canonical(self):
        report = inspect(self.preview)
        self.assertEqual(report.pending, ())
        self.assertEqual(report.manifest, self.preview.manifest)
        self.assertEqual(report.manifest_sha256, self.preview.sha256)
        self.assertEqual(report.packet_sha256, digest(self.raw))
        self.assertEqual(len(report.rows), 3)
        self.assertTrue(all(r.integrity == "match" and r.last_match_at == AS_OF for r in report.rows))
        spaced = inspect(self.preview, b"  " + self.raw + b"\n")
        self.assertEqual(spaced.manifest, report.manifest)
        self.assertNotEqual(spaced.packet_sha256, report.packet_sha256)
        with self.assertRaises(FrozenInstanceError):
            report.rows[0].integrity = "inventada"
        with self.assertRaises(FrozenInstanceError):
            report.rows = ()

    def test_missing_and_changed_in_same_packet(self):
        altered = json.loads(self.raw)
        del altered["files"]["E124"]
        original = dict(self.preview.files)["TAB"]
        new = original.replace(b"240", b"241")
        altered["files"]["TAB"] = b64encode(new).decode()
        report = inspect(self.preview, encode(altered))
        absent, changed = row(report, "E124"), row(report, "TAB")
        self.assertEqual(report.manifest, self.preview.manifest)
        for item in json.loads(self.preview.manifest)["inventory"]:
            entry = row(report, item["artifact_id"])
            self.assertEqual((entry.version, entry.expected_size, entry.expected_sha256),
                             (item["version"], item["size"], item["sha256"]))
        self.assertEqual((absent.availability, absent.integrity), ("missing", "unchecked"))
        self.assertIsNone(absent.observed_sha256)
        self.assertEqual((changed.availability, changed.integrity), ("available", "mismatch"))
        self.assertEqual(changed.expected_size, changed.observed_size)
        self.assertEqual(changed.expected_sha256, digest(original))
        self.assertEqual(changed.observed_sha256, digest(new))
        self.assertIsNone(changed.last_match_at)
        self.assertEqual(row(report, "OUT").integrity, "match")
        self.assertCountEqual([(p.artifact_id, p.action) for p in report.pending],
                              [("E124", "recover_file"), ("TAB", "clarify_mismatch")])
        self.assertTrue(all(p.essential for p in report.pending))

    def test_size_and_empty(self):
        doc, files = tariff()
        files[0] = replace(files[0], content=b"")
        preview = build(doc, files)
        item = row(inspect(preview), "E124")
        self.assertEqual((item.integrity, item.observed_size), ("match", 0))
        packet_data = json.loads(packet(preview))
        packet_data["manifest"]["inventory"][0]["size"] = 1
        sha = digest(encode(packet_data["manifest"]))
        packet_data["manifest_sha256"] = sha
        changed = row(inspect(preview, encode(packet_data), confirmed_sha256=sha), "E124")
        self.assertEqual(changed.integrity, "mismatch")
        self.assertEqual(changed.expected_sha256, changed.observed_sha256)

    def test_omissions_are_not_transport_failures(self):
        doc, files = tariff()
        files[0] = replace(files[0], content=None)
        files[1] = replace(files[1], content=None, absent="not_supplied")
        files.append(Artifact("PRIV", "log", "4", "secreto", "declared", False, b"privado"))
        preview = prepare(doc, files)
        report = inspect(preview)
        self.assertEqual({r.omission for r in report.rows},
                         {"excluded", "missing", "not_supplied", "not_authorized"})
        self.assertTrue(all(r.storage == "omitted" and r.integrity == "unchecked" for r in report.rows))
        self.assertEqual(len(report.rows), 4)
        self.assertEqual(row(report, None).omission, "excluded")
        self.assertNotIn(b"PRIV", report.manifest)
        excluded, = [o for o in json.loads(report.manifest)["omissions"] if o["reason"] == "excluded"]
        self.assertEqual(excluded, {"reason": "excluded", "essential": False})
        self.assertEqual({p.action for p in report.pending},
                         {"locate_source", "request_source", "review_permission"})
        altered = json.loads(packet(preview))
        altered["files"]["OUT"] = ""
        with self.assertRaises(ValueError):
            inspect(preview, encode(altered))

    def test_inventory_and_omissions_sort_separately(self):
        doc, files = tariff()
        table, = (item for item in files if item.artifact_id == "TAB")
        preview = prepare(doc, files, approved=frozenset({approval(doc["target"], table)}))
        # E124 y OUT preceden a TAB alfabéticamente, pero pertenecen a la lista de omisiones.
        receipt, checked = checked_inputs(packet(preview), expected_target=doc["target"],
                                          confirmed_sha256=preview.sha256, as_of=AS_OF)
        self.assertEqual(checked, {"TAB": table.content})
        self.assertEqual([(r.artifact_id, r.omission) for r in receipt.rows],
                         [("TAB", None), ("E124", "not_authorized"), ("OUT", "not_authorized")])
        altered = json.loads(packet(preview))
        altered["manifest"]["omissions"].reverse()
        altered["manifest_sha256"] = digest(encode(altered["manifest"]))
        with self.assertRaises(ValueError):
            inspect(preview, encode(altered), confirmed_sha256=altered["manifest_sha256"])

    def test_similar_names_and_order_require_identity_per_file(self):
        doc, files = tariff()
        table, = (f for f in files if f.artifact_id == "TAB")
        twin = replace(table, artifact_id="TAB2", label="tarifas-2.csv",
                       content=table.content.replace(b"240", b"244"))
        self.assertEqual(len(table.content), len(twin.content))
        self.assertNotEqual(table.content, twin.content)
        preview = build(doc, files + [twin])
        for order in permutations(files + [twin]):
            self.assertEqual(build(doc, list(order)), preview)
        inventory = json.loads(preview.manifest)["inventory"]
        self.assertEqual([r["artifact_id"] for r in inventory], ["E124", "OUT", "TAB", "TAB2"])
        self.assertEqual([r["label"] for r in inventory[-2:]], [table.label, twin.label])
        options = dict(expected_target=doc["target"], confirmed_sha256=preview.sha256, as_of=AS_OF)
        receipt, checked = checked_inputs(packet(preview), **options)
        self.assertEqual(receipt.pending, ())
        self.assertEqual(checked, {f.artifact_id: f.content for f in files + [twin]})
        body = json.loads(packet(preview))
        data = body["files"]
        data["TAB"], data["TAB2"] = data["TAB2"], data["TAB"]
        swapped, contents = checked_inputs(encode(body), **options)
        self.assertEqual(set(contents), {"E124", "OUT"})
        for own, other in ((table, twin), (twin, table)):
            item = row(swapped, own.artifact_id)
            self.assertEqual((item.availability, item.integrity), ("available", "mismatch"))
            self.assertEqual((item.expected_sha256, item.observed_sha256),
                             (digest(own.content), digest(other.content)))
            self.assertIsNone(item.last_match_at)
        self.assertCountEqual([(p.artifact_id, p.action) for p in swapped.pending],
                              [("TAB", "clarify_mismatch"), ("TAB2", "clarify_mismatch")])
        reordered = json.loads(packet(preview))
        reordered["manifest"]["inventory"].reverse()
        reordered["manifest_sha256"] = digest(encode(reordered["manifest"]))
        with self.assertRaises(ValueError):
            inspect(preview, encode(reordered), confirmed_sha256=reordered["manifest_sha256"])

        identical = build(doc, files + [replace(twin, content=table.content)])
        missing = json.loads(packet(identical))
        del missing["files"]["TAB2"]
        lost = inspect(identical, encode(missing))
        self.assertEqual(row(lost, "TAB").integrity, "match")
        self.assertEqual((row(lost, "TAB2").availability, row(lost, "TAB2").integrity),
                         ("missing", "unchecked"))
        self.assertEqual([(p.artifact_id, p.action) for p in lost.pending], [("TAB2", "recover_file")])

    def test_unauthorized_omission_versus_lost_approved_file(self):
        doc, files = tariff()
        permitted = frozenset(approval(doc["target"], item) for item in files if item.artifact_id != "E124")
        preview = prepare(doc, files, approved=permitted)
        inventory = {item["artifact_id"]: item for item in json.loads(preview.manifest)["inventory"]}
        self.assertCountEqual(inventory, ["OUT", "TAB"])
        original = packet(preview)
        body = json.loads(original)
        self.assertCountEqual(body["files"], ["OUT", "TAB"])
        # OUT se pierde después de la autorización. E124 nunca se autorizó.
        del body["files"]["OUT"]
        raw = encode(body)
        options = dict(expected_target=doc["target"], confirmed_sha256=preview.sha256, as_of=AS_OF)
        receipt, checked = checked_inputs(raw, **options)
        self.assertEqual(receipt.manifest, preview.manifest)
        self.assertEqual(receipt.manifest_sha256, preview.sha256)
        self.assertEqual(receipt.packet_sha256, digest(raw))
        self.assertNotEqual(receipt.packet_sha256, digest(original))
        lost, omitted = row(receipt, "OUT"), row(receipt, "E124")
        self.assertEqual((lost.storage, lost.availability, lost.integrity, lost.omission),
                         ("inline", "missing", "unchecked", None))
        self.assertEqual((lost.expected_size, lost.expected_sha256),
                         (inventory["OUT"]["size"], inventory["OUT"]["sha256"]))
        self.assertEqual((lost.observed_size, lost.observed_sha256), (None, None))
        self.assertEqual((lost.last_attempt_at, lost.last_match_at), (AS_OF, None))
        self.assertEqual((omitted.storage, omitted.availability, omitted.integrity, omitted.omission),
                         ("omitted", "omitted", "unchecked", "not_authorized"))
        self.assertEqual((omitted.expected_size, omitted.expected_sha256, omitted.observed_size,
                          omitted.observed_sha256, omitted.last_attempt_at, omitted.last_match_at), (None,) * 6)
        self.assertEqual(row(receipt, "TAB").integrity, "match")
        self.assertEqual(checked, {"TAB": dict(preview.files)["TAB"]})
        self.assertCountEqual([(p.artifact_id, p.action, p.essential) for p in receipt.pending],
                              [("OUT", "recover_file", True), ("E124", "review_permission", True)])

        again, contents = checked_inputs(original, **options)
        self.assertEqual(row(again, "OUT").integrity, "match")
        self.assertEqual(row(again, "E124"), omitted)
        self.assertEqual(json.loads(again.manifest)["omissions"], [
            dict(artifact_id="E124", version=omitted.version, essential=True, reason="not_authorized")])
        self.assertNotIn("E124", contents)
        self.assertEqual(contents, dict(preview.files))
        self.assertEqual([(p.artifact_id, p.action) for p in again.pending], [("E124", "review_permission")])
        body = json.loads(original)
        body["files"]["E124"] = b64encode(b"clausula no autorizada").decode("ascii")
        with self.assertRaises(ValueError):
            checked_inputs(encode(body), **options)

    def test_approval_target_and_chain(self):
        doc, _ = tariff()
        for change in (dict(version=True), dict(event_id="E31"), dict(project_id="otro"),
                       dict(previous_sha256="0" * 64)):
            with self.subTest(change=change), self.assertRaises(PermissionError):
                inspect(self.preview, expected_target=doc["target"] | change)
        other = approved_tariff(previous=self.preview.sha256)
        self.assertNotEqual(self.preview.sha256, inspect(other).manifest_sha256)
        with self.assertRaises(PermissionError):
            inspect(other, confirmed_sha256=self.preview.sha256)
        altered = json.loads(self.raw)
        altered["manifest"]["document"]["claims"][0]["value"] = "999"
        with self.assertRaises(ValueError):
            inspect(self.preview, encode(altered))
        # El archivo intacto no demuestra que la afirmación sea correcta.
        altered["manifest_sha256"] = digest(encode(altered["manifest"]))
        with self.assertRaises(PermissionError):
            inspect(self.preview, encode(altered))
        report = inspect(self.preview, encode(altered), confirmed_sha256=altered["manifest_sha256"])
        self.assertTrue(all(r.integrity == "match" for r in report.rows))

    def test_transport_validation(self):
        for raw in (b"null", b"\xff", self.raw.replace(b'"files":', b'"files":{},"files":'),
                    self.raw.replace(b'"TAB":', b'"TAB":"", "TAB":'),
                    self.raw.replace(b'"size":', b'"size":NaN,"size":')):
            with self.assertRaises(ValueError):
                inspect(self.preview, raw)
        for change in (dict(EXTRA=""), dict(TAB=None), dict(TAB="a%%%"), dict(TAB="Zh==")):
            altered = json.loads(self.raw)
            altered["files"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                inspect(self.preview, encode(altered))

    def test_inventory_validation_even_when_reconfirmed(self):
        for change in ("duplicate", "mixed", "missing", "role", "boolean", "private", "order"):
            altered = json.loads(self.raw)
            manifest = altered["manifest"]
            inv = manifest["inventory"]
            if change == "duplicate":
                inv.insert(0, inv[0])
            elif change == "mixed":
                manifest["omissions"] = [dict(artifact_id="TAB", version="4", essential=True, reason="missing")]
            elif change == "missing":
                inv.pop(0)
                del altered["files"]["E124"]
            elif change == "role":
                inv[0]["role"] = "log"
            elif change == "boolean":
                inv[0]["size"] = True
            elif change == "private":
                manifest["omissions"] = [dict(reason="excluded", artifact_id="privado", essential=False)]
            else:
                inv.reverse()
            altered["manifest_sha256"] = digest(encode(manifest))
            with self.subTest(change=change), self.assertRaises(ValueError):
                inspect(self.preview, encode(altered), confirmed_sha256=altered["manifest_sha256"])


class ExternalTests(TestCase):
    def setUp(self):
        doc, files = tariff()
        data = files[0].content
        remote = External("https://datos.example/tarifa", len(data), digest(data),
                          "2030-06-04T13:00:00+01:00")
        files[0] = replace(files[0], content=remote)
        self.preview = build(doc, files)
        self.good = Observation(self.preview.sha256, "E124", "4", remote.url, T1, data)
        self.changed = replace(self.good, checked_at=T2, content=b"otros")
        self.unavailable = replace(self.good, checked_at=T3, content=None)

    def test_recovery_preserves_other_pending_files(self):
        body = json.loads(packet(self.preview))
        del body["files"]["OUT"]
        table = dict(self.preview.files)["TAB"]
        body["files"]["TAB"] = b64encode(table.replace(b"240", b"244")).decode("ascii")
        raw = encode(body)
        options = dict(expected_target=body["manifest"]["document"]["target"],
                       confirmed_sha256=self.preview.sha256, as_of=AS_OF)
        lost = replace(self.good, content=None)
        restored = replace(self.good, checked_at=T2)
        receipt, checked = checked_inputs(raw, **options, observations=(lost, restored))
        self.assertEqual(receipt.manifest, self.preview.manifest)
        self.assertEqual({r.artifact_id: (r.availability, r.integrity) for r in receipt.rows}, {
            "OUT": ("missing", "unchecked"), "TAB": ("available", "mismatch"),
            "E124": ("available", "match")})
        self.assertCountEqual([(p.artifact_id, p.action) for p in receipt.pending],
                              [("OUT", "recover_file"), ("TAB", "clarify_mismatch")])
        self.assertEqual(checked, {"E124": self.good.content})
        self.assertEqual(checked_inputs(raw, **options, observations=(restored, lost, restored)),
                         (receipt, checked))

    def test_no_automatic_read_or_execution(self):
        with patch("socket.socket.connect", side_effect=AssertionError("red")), \
                patch("subprocess.Popen", side_effect=AssertionError("proceso")):
            report = inspect(self.preview)
        item = row(report, "E124")
        self.assertEqual(item.declared_checked_at, "2030-06-04T12:00:00Z")
        self.assertEqual((item.availability, item.integrity), ("unknown", "unchecked"))
        self.assertIsNone(item.last_match_at)
        self.assertIsNone(item.last_attempt_at)
        self.assertEqual(report.pending[0].action, "check_external")
        altered = json.loads(packet(self.preview))
        altered["files"]["E124"] = ""
        with self.assertRaises(ValueError):
            inspect(self.preview, encode(altered))

    def test_inline_inspection_does_not_date_an_unread_reference(self):
        body = json.loads(packet(self.preview))
        del body["files"]["OUT"]
        raw = encode(body)
        first = inspect(self.preview, raw, as_of=T1)
        missing, external = row(first, "OUT"), row(first, "E124")
        self.assertEqual((missing.availability, missing.integrity, missing.last_attempt_at, missing.last_match_at),
                         ("missing", "unchecked", T1, None))
        self.assertEqual((external.availability, external.last_attempt_at, external.last_match_at),
                         ("unknown", None, None))

        # Otra inspección del mismo sobre vuelve a comprobar si llegó OUT.
        later = inspect(self.preview, raw, as_of=T2)
        self.assertEqual(row(later, "OUT"), replace(missing, last_attempt_at=T2))
        self.assertEqual(row(later, "E124"), external)
        self.assertEqual(later.pending, first.pending)
        self.assertEqual(inspect(self.preview, raw, as_of=T1), first)

    def test_local_recovery_with_unread_external_and_voluntary_omission(self):
        doc, files = tariff()
        data = files[0].content
        remote = External(self.good.reference, len(data), digest(data), "2030-06-04T13:00:00+01:00")
        files[0] = replace(files[0], content=remote)
        approved = frozenset(approval(doc["target"], item) for item in files if item.artifact_id != "TAB")
        files.append(Artifact("NOTAS", "log", "1", "notas.txt", "declared", False, b"notas de ensayo"))
        preview = prepare(doc, files, approved=approved)
        original = packet(preview)
        body = json.loads(original)
        self.assertCountEqual(body["files"], ["OUT"])
        del body["files"]["OUT"]
        options = dict(expected_target=doc["target"], confirmed_sha256=preview.sha256, as_of=AS_OF)
        first, checked = checked_inputs(encode(body), **options)
        unread, lost, omitted = (row(first, uid) for uid in ("E124", "OUT", "TAB"))
        self.assertEqual((unread.availability, unread.integrity), ("unknown", "unchecked"))
        self.assertEqual((unread.last_attempt_at, unread.last_match_at), (None, None))
        self.assertEqual((lost.availability, lost.integrity), ("missing", "unchecked"))
        self.assertEqual((lost.last_attempt_at, lost.last_match_at), (AS_OF, None))
        self.assertEqual((omitted.storage, omitted.omission), ("omitted", "not_authorized"))
        excluded = row(first, None)
        self.assertEqual((excluded.omission, excluded.essential), ("excluded", False))
        self.assertNotIn(b"NOTAS", first.manifest)
        self.assertEqual(checked, {})
        self.assertCountEqual([(p.artifact_id, p.action) for p in first.pending],
                              [("E124", "check_external"), ("OUT", "recover_file"),
                               ("TAB", "review_permission")])

        again, contents = checked_inputs(original, **options)
        self.assertEqual(again.manifest, first.manifest)
        self.assertEqual(again.manifest_sha256, first.manifest_sha256)
        self.assertEqual(row(again, "E124"), unread)
        self.assertEqual(row(again, "TAB"), omitted)
        self.assertEqual(row(again, None), excluded)
        restored = row(again, "OUT")
        self.assertEqual((restored.availability, restored.integrity), ("available", "match"))
        self.assertEqual((restored.last_attempt_at, restored.last_match_at), (AS_OF, AS_OF))
        self.assertEqual(contents, {"OUT": dict(preview.files)["OUT"]})
        self.assertEqual(again.pending, tuple(p for p in first.pending if p.artifact_id != "OUT"))

    def test_two_cutoffs_with_different_external_availability(self):
        body = json.loads(packet(self.preview))
        del body["files"]["OUT"]
        raw = encode(body)
        options = dict(expected_target=body["manifest"]["document"]["target"],
                       confirmed_sha256=self.preview.sha256)
        table = dict(self.preview.files)["TAB"]
        lost = replace(self.good, checked_at=T2, content=None)
        first, contents = checked_inputs(raw, **options, as_of=T1, observations=(self.good,))
        available = row(first, "E124")
        self.assertEqual((available.availability, available.integrity), ("available", "match"))
        self.assertEqual((available.last_attempt_at, available.last_match_at), (T1, T1))
        self.assertEqual(contents, {"E124": self.good.content, "TAB": table})
        self.assertEqual([(p.artifact_id, p.action) for p in first.pending], [("OUT", "recover_file")])

        later, checked = checked_inputs(raw, **options, as_of=T2, observations=(self.good, lost))
        self.assertEqual(row(later, "E124"), replace(
            available, availability="unavailable", integrity="unchecked", observed_size=None,
            observed_sha256=None, last_attempt_at=T2))
        self.assertEqual(checked, {"TAB": table})
        self.assertCountEqual([(p.artifact_id, p.action) for p in later.pending],
                              [("OUT", "recover_file"), ("E124", "retry_external")])
        # Ambos archivos internos se vuelven a inspeccionar. Solo TAB vuelve a coincidir.
        self.assertEqual(row(later, "OUT"), replace(row(first, "OUT"), last_attempt_at=T2))
        self.assertEqual(row(later, "TAB"), replace(row(first, "TAB"), last_attempt_at=T2, last_match_at=T2))
        self.assertEqual((first.as_of, later.as_of), (T1, T2))
        for name in ("manifest", "manifest_sha256", "packet_sha256"):
            self.assertEqual(getattr(later, name), getattr(first, name))
        self.assertEqual(checked_inputs(raw, **options, as_of=T1, observations=(self.good,)),
                         (first, contents))
        with self.assertRaises(ValueError):
            checked_inputs(raw, **options, as_of=T1, observations=(self.good, lost))

    def test_last_attempt_and_last_match_are_independent(self):
        for sequence in permutations((self.good, self.changed, self.unavailable)):
            report = inspect(self.preview, observations=sequence)
            item = row(report, "E124")
            self.assertEqual((item.last_match_at, item.last_attempt_at), (T1, T3))
            self.assertEqual((item.availability, item.integrity), ("unavailable", "unchecked"))
            self.assertIsNone(item.observed_sha256)
            self.assertEqual(report.pending[0].action, "retry_external")
        changed = inspect(self.preview, observations=(self.changed, self.good))
        item = row(changed, "E124")
        self.assertEqual((item.last_match_at, item.last_attempt_at), (T1, T2))
        self.assertEqual(item.integrity, "mismatch")
        self.assertEqual(item.observed_sha256, digest(b"otros"))
        self.assertEqual(changed.pending[0].action, "clarify_mismatch")
        again = replace(self.good, checked_at=T3)
        recovered = inspect(self.preview, observations=(self.changed, again, again))
        self.assertEqual(row(recovered, "E124").last_match_at, T3)
        self.assertEqual(recovered.pending, ())

    def test_two_externals_same_expected_content_keep_own_histories(self):
        doc, files = tariff()
        data = files[0].content
        first = External("https://datos.example/tarifa-a", len(data), digest(data),
                         "2030-06-04T13:00:00+01:00")
        second = External("https://datos.example/tarifa-b", len(data), digest(data),
                          "2030-06-04T13:00:00+01:00")
        files[0] = replace(files[0], content=first)
        twin = replace(files[0], artifact_id="E125", label="tarifa-b.csv", content=second)
        preview = build(doc, files + [twin])
        observations = (
            Observation(preview.sha256, "E124", "4", first.url, T1, data),
            Observation(preview.sha256, "E125", "4", second.url, T1, data),
            Observation(preview.sha256, "E124", "4", first.url, T2, None),
            Observation(preview.sha256, "E125", "4", second.url, T2, data),
            Observation(preview.sha256, "E125", "4", second.url, T3, None),
        )
        options = dict(expected_target=doc["target"], confirmed_sha256=preview.sha256, as_of=AS_OF)
        raw = packet(preview)
        receipt, checked = checked_inputs(raw, **options, observations=observations)
        for uid, last_attempt, last_match in (("E124", T2, T1), ("E125", T3, T2)):
            item = row(receipt, uid)
            self.assertEqual((item.availability, item.integrity), ("unavailable", "unchecked"))
            self.assertEqual((item.last_attempt_at, item.last_match_at), (last_attempt, last_match))
            self.assertEqual((item.observed_size, item.observed_sha256), (None, None))
        self.assertCountEqual([(p.artifact_id, p.action) for p in receipt.pending],
                              [("E124", "retry_external"), ("E125", "retry_external")])
        self.assertEqual(checked_inputs(raw, **options, observations=tuple(reversed(observations))),
                         (receipt, checked))
        self.assertEqual(checked, dict(preview.files))

    def test_empty_unavailable_and_incompatible_externals_keep_rows_and_pending(self):
        doc, files = tariff()
        data = files[0].content
        declared = "2030-06-04T13:00:00+01:00"
        refs = [External(f"https://datos.example/tarifa-{name}", len(data), digest(data), declared)
                for name in ("vacia", "inaccesible", "incompatible")]
        files[0] = replace(files[0], content=refs[0])
        files.append(replace(files[0], artifact_id="E125", label="tarifa-inaccesible.csv", content=refs[1]))
        files.append(replace(files[0], artifact_id="E126", label="tarifa-incompatible.csv", content=refs[2]))
        preview = build(doc, files)
        body = json.loads(packet(preview))
        del body["files"]["OUT"]
        raw = encode(body)
        options = dict(expected_target=doc["target"], confirmed_sha256=preview.sha256)
        observations = (
            Observation(preview.sha256, "E124", "4", refs[0].url, T1, b""),
            Observation(preview.sha256, "E125", "4", refs[1].url, T2, None),
            Observation(preview.sha256, "E126", "4", refs[2].url, T3, b"otros"),
        )
        results = (
            ("available", "mismatch", 0, digest(b""), T1, "clarify_mismatch"),
            ("unavailable", "unchecked", None, None, T2, "retry_external"),
            ("available", "mismatch", len(b"otros"), digest(b"otros"), T3, "clarify_mismatch"),
        )
        unread = ("unknown", "unchecked", None, None, None, "check_external")
        expected = {obs.artifact_id: unread for obs in observations}
        for count, (obs, result) in enumerate(zip(observations, results, strict=True), 1):
            cutoff = obs.checked_at
            expected[obs.artifact_id] = result
            receipt, checked = checked_inputs(raw, **options, as_of=cutoff, observations=observations[:count])
            self.assertEqual(receipt.manifest, preview.manifest)
            self.assertEqual(checked, {"TAB": dict(preview.files)["TAB"]})
            lost, table = row(receipt, "OUT"), row(receipt, "TAB")
            self.assertEqual((lost.last_attempt_at, lost.last_match_at), (cutoff, None))
            self.assertEqual((table.last_attempt_at, table.last_match_at), (cutoff, cutoff))
            pending = [("OUT", "recover_file")]
            for uid, (availability, integrity, size, sha, last_attempt, action) in expected.items():
                item = row(receipt, uid)
                self.assertEqual((item.availability, item.integrity, item.observed_size, item.observed_sha256),
                                 (availability, integrity, size, sha))
                self.assertEqual((item.last_attempt_at, item.last_match_at), (last_attempt, None))
                pending.append((uid, action))
            self.assertCountEqual([(p.artifact_id, p.action) for p in receipt.pending], pending)

    def test_corrected_manifest_does_not_reuse_predecessor_observations(self):
        body = json.loads(packet(self.preview))
        body["manifest"]["document"]["claims"][0]["value"] = "999"
        corrected_sha = digest(encode(body["manifest"]))
        body["manifest_sha256"] = corrected_sha
        corrected_raw = encode(body)
        target = body["manifest"]["document"]["target"]
        self.assertNotEqual(corrected_sha, self.preview.sha256)

        historical = inspect(self.preview, observations=(self.good,))
        self.assertEqual((row(historical, "E124").availability,
                          row(historical, "E124").integrity), ("available", "match"))
        inherited = inspect(self.preview, corrected_raw, confirmed_sha256=corrected_sha)
        item = row(inherited, "E124")
        self.assertEqual((item.availability, item.integrity), ("unknown", "unchecked"))
        self.assertEqual((item.reference, item.expected_sha256),
                         (self.good.reference, digest(self.good.content)))
        self.assertEqual((item.last_attempt_at, item.last_match_at), (None, None))
        self.assertEqual([(p.artifact_id, p.action) for p in inherited.pending],
                         [("E124", "check_external")])
        with self.assertRaises(ValueError):
            inspect(self.preview, corrected_raw, confirmed_sha256=corrected_sha, observations=(self.good,))

        own = replace(self.good, manifest_sha256=corrected_sha)
        corrected, checked = checked_inputs(corrected_raw, expected_target=target,
                                            confirmed_sha256=corrected_sha, as_of=AS_OF,
                                            observations=(own,))
        item = row(corrected, "E124")
        self.assertEqual((item.reference, item.expected_size, item.expected_sha256),
                         (self.good.reference, len(self.good.content), digest(self.good.content)))
        self.assertEqual((item.availability, item.integrity), ("available", "match"))
        self.assertEqual((item.last_attempt_at, item.last_match_at), (T1, T1))
        self.assertEqual(checked, dict(self.preview.files) | {"E124": self.good.content})
        self.assertEqual(inspect(self.preview, observations=(self.good,)), historical)

    def test_declared_date_precision(self):
        doc, files = tariff()
        data = files[0].content
        for date, valid in (("2030-06-04T20:00:00+01:00", True),
                            ("2030-06-04T19:00:00.0000001Z", False),
                            ("2030-06-04T19:00:00.000001Z", False)):
            stored = External("https://datos.example/tarifa", len(data), digest(data), date)
            files[0] = replace(files[0], content=stored)
            if valid:
                self.assertEqual(row(inspect(build(doc, files)), "E124").declared_checked_at, AS_OF)
            else:
                with self.assertRaises(ValueError):
                    inspect(build(doc, files))

    def test_same_instant_precisions_and_one_microsecond_gap(self):
        base = replace(self.good, checked_at="2030-06-04T15:00:00.1Z")
        same = replace(base, checked_at="2030-06-04T15:00:00.100000Z")
        baseline = inspect(self.preview, observations=(base,))
        for sequence in ((base, same), (same, base), (base, same, base)):
            self.assertEqual(inspect(self.preview, observations=sequence), baseline)
        conflict = replace(self.changed, checked_at=same.checked_at)
        with self.assertRaises(ValueError):
            inspect(self.preview, observations=(base, conflict))
        later = replace(self.changed, checked_at="2030-06-04T15:00:00.100001Z")
        for sequence in ((base, later), (later, base)):
            report = inspect(self.preview, observations=sequence)
            item = row(report, "E124")
            self.assertEqual((item.availability, item.integrity), ("available", "mismatch"))
            self.assertEqual((item.last_attempt_at, item.last_match_at), (later.checked_at, same.checked_at))
            self.assertEqual([(p.artifact_id, p.action) for p in report.pending],
                             [("E124", "clarify_mismatch")])

    def test_binding_and_order(self):
        for change in (dict(artifact_id="TAB"), dict(artifact_id="OTRO"), dict(version="5"),
                       dict(reference="https://datos.example/otro"), dict(manifest_sha256="0" * 64),
                       dict(content="texto"), dict(checked_at="2030-06-04T20:00:00Z"),
                       dict(checked_at="2030-06-04T19:00:00.0000001Z"),
                       dict(checked_at="2030-06-04T15:00:00"), dict(checked_at="2030-06-04")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                inspect(self.preview, observations=[replace(self.good, **change)])
        same = replace(self.changed, checked_at="2030-06-04T15:00:00+00:00")
        with self.assertRaises(ValueError):
            inspect(self.preview, observations=(same, self.good))
        with self.assertRaises(ValueError):
            inspect(self.preview, as_of="2030-06-04T15:00:00+01:00")
