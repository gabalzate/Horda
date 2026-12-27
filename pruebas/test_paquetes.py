"""Selección por versión exacta, exclusiones y cambios entre vista previa y salida."""
from base64 import b64decode
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from kit.nucleo.envios import Outbox, delivery_digest
from kit.nucleo.paquetes import Artifact, External, approval, digest, prepare
from pruebas.contract_case import prepare as prepare_service
from pruebas.paquete_case import approved_tariff, tariff
from pruebas.protocol_examples import examples


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.doc, self.files = tariff()
        self.target = self.doc["target"]
        self.permissions = frozenset(approval(self.target, row) for row in self.files)

    def build(self):
        return prepare(self.doc, self.files, approved=self.permissions)

    def test_stable_and_explicit(self):
        dry = prepare(self.doc, self.files)
        self.assertEqual(dry.files, ())
        self.assertEqual([row["reason"] for row in json.loads(dry.manifest)["omissions"]],
                         ["not_authorized"] * 3)
        out = self.build()
        self.files.reverse()
        self.assertEqual(self.build(), out)
        self.assertEqual(approved_tariff().sha256, out.sha256)
        packet = json.loads(out.release(confirmed_sha256=out.sha256))
        self.assertEqual(packet["manifest"]["document"], self.doc)
        self.assertEqual(len(packet["manifest"]["inventory"]), 3)
        for item in packet["manifest"]["inventory"]:
            content = b64decode(packet["files"][item["artifact_id"]], validate=True)
            self.assertEqual(item["sha256"], digest(content))
            self.assertEqual(item["size"], len(content))

    def test_order_with_identical_files_external_reference_and_omissions(self):
        twin = replace(self.files[0], artifact_id="COPIA", label="copia.txt")
        external = External("https://datos.example/tarifa-4", 4, digest(b"240\n"), "2030-06-04T12:00:00Z")
        remote = Artifact("REF", "document", "4", "tarifa", "observed", True, external)
        batch = self.files + [twin, remote,
                              Artifact("ANEXO", "result", "4", "omitido.csv", "declared", True, b"sin permiso"),
                              Artifact("FALTA", "method", "4", "ausente", "declared", True, None),
                              Artifact("privado", "log", "1", "/tmp/oculto", "observed", False, b"privado")]
        permissions = self.permissions | {approval(self.target, row) for row in (twin, remote)}
        forward = prepare(self.doc, batch, approved=permissions)
        backward = prepare(self.doc, reversed(batch), approved=permissions)
        self.assertEqual(backward, forward)
        released = forward.release(confirmed_sha256=forward.sha256)
        self.assertEqual(backward.release(confirmed_sha256=forward.sha256), released)
        packet = json.loads(released)
        manifest = packet["manifest"]
        self.assertEqual(packet["manifest_sha256"], forward.sha256)
        self.assertEqual(manifest, json.loads(forward.manifest))
        self.assertEqual([row["artifact_id"] for row in manifest["inventory"]],
                         ["COPIA", "E124", "OUT", "REF", "TAB"])
        self.assertEqual([row for row in manifest["inventory"] if row["storage"] == "external"],
                         [remote.record()])
        self.assertCountEqual(manifest["omissions"], [
            dict(reason="excluded", essential=False),
            dict(artifact_id="ANEXO", version="4", essential=True, reason="not_authorized"),
            dict(artifact_id="FALTA", version="4", essential=True, reason="missing"),
        ])
        decoded = {uid: b64decode(value, validate=True) for uid, value in packet["files"].items()}
        self.assertEqual(decoded, {item.artifact_id: item.content for item in self.files + [twin]})
        for token in (b"privado", b"oculto", b"omitido.csv", b"sin permiso"):
            self.assertNotIn(token, released)

    def test_never_ship_a_private_file_or_its_location(self):
        for role in ("conversation", "credential", "unrelated", "log"):
            self.files.append(Artifact("private-" + role, role, "1", "/tmp/oculto", "observed",
                                       False, b"no se publica"))
        self.files.append(Artifact("ANEXO", "result", "4", "omitido.csv", "declared",
                                   True, b"sin autorizacion"))
        self.files.append(Artifact("FALTA", "method", "4", "no-existe", "declared", True, None))
        out = self.build()
        packet = out.release(confirmed_sha256=out.sha256)
        released = json.loads(packet)
        manifest = released["manifest"]
        omissions = manifest["omissions"]
        self.assertEqual([row for row in omissions if row["reason"] == "excluded"],
                         [dict(reason="excluded", essential=False)] * 4)
        public = [row for row in omissions if row["reason"] != "excluded"]
        self.assertCountEqual([(row["artifact_id"], row["reason"]) for row in public],
                              [("ANEXO", "not_authorized"), ("FALTA", "missing")])
        for token in (b"private-", b"oculto", b"omitido.csv", b"no se publica", b"sin autorizacion",
                      digest(b"no se publica").encode(), digest(b"sin autorizacion").encode()):
            self.assertNotIn(token, packet)
        exported = [row["artifact_id"] for row in manifest["inventory"]]
        self.assertCountEqual(exported, [item.artifact_id for item in self.files[:3]])
        self.assertCountEqual(released["files"], exported)
        self.assertTrue(set(exported).isdisjoint(row["artifact_id"] for row in public))
        with self.assertRaises(ValueError):
            approval(self.target, self.files[3])

    def test_omission_identifies_unapproved_input(self):
        # T032. La omisión pertenece al envío de revisión, antes de T045.
        item, = (row for row in self.files if row.artifact_id == "E124")
        approved = self.build()
        self.assertEqual(dict(approved.files)["E124"], item.content)
        denied = prepare(self.doc, self.files, approved=self.permissions - {approval(self.target, item)})
        packet = json.loads(denied.release(confirmed_sha256=denied.sha256))
        omission, = packet["manifest"]["omissions"]
        self.assertEqual((omission["artifact_id"], omission["version"], omission["reason"]),
                         ("E124", item.version, "not_authorized"))
        self.assertEqual(set(packet["files"]), set(dict(approved.files)) - {"E124"})
        self.assertNotIn(digest(item.content).encode(), denied.manifest)

    def test_collision_with_an_unapproved_version_in_both_orders(self):
        # OUT no figura en inputs ni en claims. Solo la colisión puede invalidar el lote.
        available = self.files[-1]
        omitted = replace(available, version="5", content=b"Resultado sin permiso")
        self.assertNotIn(approval(self.target, omitted), self.permissions)
        expected = self.build()
        for pair in ((available, omitted), (omitted, available)):
            with self.subTest(first=pair[0].version):
                batch = self.files[:-1] + list(pair)
                before = deepcopy((self.doc, batch))
                with self.assertRaises(ValueError):
                    prepare(self.doc, batch, approved=self.permissions)
                self.assertEqual((self.doc, batch), before)
                recovered = self.build()
                self.assertEqual(recovered, expected)
                self.assertEqual(recovered.release(confirmed_sha256=expected.sha256),
                                 expected.release(confirmed_sha256=expected.sha256))

    def test_same_original_name_in_two_projects_keeps_permissions_separate(self):
        # T032/T045. Dos proyectos reciben originales con el mismo nombre y bytes.
        other_doc, other_files = tariff(project_id="02")
        self.assertEqual(other_files, self.files)
        mine = self.permissions
        theirs = frozenset(approval(other_doc["target"], row) for row in other_files)
        self.assertTrue(mine.isdisjoint(theirs))
        self.assertNotEqual(approval(self.target, self.files[0]),
                            approval(other_doc["target"], other_files[0]))
        leak = prepare(other_doc, other_files, approved=mine)
        self.assertEqual(leak.files, ())
        self.assertEqual(prepare(self.doc, self.files, approved=theirs).files, ())
        self.assertEqual([row["reason"] for row in json.loads(leak.manifest)["omissions"]],
                         ["not_authorized"] * 3)
        own = self.build()
        other = prepare(other_doc, other_files, approved=theirs)
        self.assertEqual(dict(other.files), dict(own.files))
        self.assertNotEqual(other.sha256, own.sha256)
        both = mine | theirs
        self.assertEqual(prepare(self.doc, self.files, approved=both), own)
        self.assertEqual(prepare(other_doc, other_files, approved=both), other)
        ref_a = own.source_reference("E124", confirmed_sha256=own.sha256)
        ref_b = other.source_reference("E124", confirmed_sha256=other.sha256)
        self.assertEqual((ref_a["project_id"], ref_b["project_id"]), ("01", "02"))
        self.assertEqual(ref_a["sha256"], ref_b["sha256"])
        self.assertNotEqual(ref_a["manifest_sha256"], ref_b["manifest_sha256"])
        with self.assertRaises(PermissionError):
            other.source_reference("E124", confirmed_sha256=own.sha256)
        with self.assertRaises(PermissionError):
            own.source_reference("E124", confirmed_sha256=other.sha256)

    def test_external_reference(self):
        external = External("https://datos.example/tarifa-4", 4, digest(b"240\n"), "2030-06-04T12:00:00Z")
        item = Artifact("REF", "document", "4", "tarifa", "observed", True, external)
        self.files.append(item)
        self.permissions |= {approval(self.target, item)}
        packet = json.loads(self.build().manifest)
        ref = next(row for row in packet["inventory"] if row["storage"] == "external")
        self.assertEqual(ref["reference"], external.url)
        self.assertEqual(ref["sha256"], external.sha256)
        self.assertNotIn("REF", dict(self.build().files))
        for url in ("file:///tmp/local", "https://datos.example/?secreto=1", "https://user@datos.example/",
                    "https://datos.example:abc/"):
            with self.assertRaises(ValueError):
                replace(external, url=url).record()

    def test_reference_only_for_an_approved_input(self):
        preview = self.build()
        item = self.files[0]
        expected = dict(project_id="01", question_id="P30", event_id="E30", source_id="E124",
                        version="4", sha256=digest(item.content), manifest_sha256=preview.sha256)
        self.assertEqual(preview.source_reference("E124", confirmed_sha256=preview.sha256), expected)
        with self.assertRaises(PermissionError):
            preview.source_reference("E124", confirmed_sha256="0" * 64)
        for uid in ("OUT", "ausente"):
            with self.assertRaises(PermissionError):
                preview.source_reference(uid, confirmed_sha256=preview.sha256)
        for changed in (replace(item, content=None), replace(item, content=b"sin permiso")):
            self.files[0] = changed
            omitted = self.build()
            with self.assertRaises(PermissionError):
                omitted.source_reference("E124", confirmed_sha256=omitted.sha256)

    def test_external_citation_keeps_only_identifiers_version_and_hashes(self):
        remote = External("https://datos.example/anexo", 4, digest(b"240\n"), "2030-06-04T12:00:00Z")
        self.files[0] = replace(self.files[0], content=remote)
        self.permissions = frozenset({approval(self.target, self.files[0])})
        preview = self.build()
        ref = preview.source_reference("E124", confirmed_sha256=preview.sha256)
        self.assertEqual(ref["sha256"], remote.sha256)
        self.assertNotIn(remote.url, json.dumps(ref))
        self.assertNotIn(self.files[0].label, json.dumps(ref))

    def test_reapprove_after_a_change(self):
        original = self.build()
        for change in (dict(content=b"otro"), dict(label="otro.csv"),
                       dict(role="result")):
            with self.subTest(change=change):
                altered = replace(self.files[0], **change)
                result = prepare(self.doc, [altered] + self.files[1:], approved=self.permissions)
                self.assertNotIn(altered.artifact_id, dict(result.files))
                with self.assertRaises(PermissionError):
                    result.release(confirmed_sha256=original.sha256)
        corrupt = replace(original, files=(("E124", b"otro"), *original.files[1:]))
        with self.assertRaises(ValueError):
            corrupt.release(confirmed_sha256=original.sha256)
        self.doc, self.files = tariff(previous=original.sha256)
        self.assertEqual(self.build().files, ())
        self.doc["target"]["previous_sha256"] = None
        with self.assertRaises(ValueError):
            self.build()

    def test_release_checks_inline_files_before_retry(self):
        original = self.files[0]
        twin = replace(original, artifact_id="COPIA", label="copia.txt",
                       content=b"X" + original.content[1:])
        self.files.append(twin)
        self.permissions |= {approval(self.target, twin)}
        preview = self.build()
        baseline = preview.release(confirmed_sha256=preview.sha256)
        first, second, *rest = preview.files
        self.assertEqual((first[0], second[0]), ("COPIA", "E124"))
        self.assertEqual(len(first[1]), len(second[1]))
        self.assertNotEqual(first[1], second[1])
        for case, files in (("omitido", (second, *rest)),
                            ("repetido", (first, first, *rest)),
                            ("reasignado", ((first[0], second[1]), (second[0], first[1]), *rest))):
            with self.subTest(case=case):
                with self.assertRaises(ValueError):
                    replace(preview, files=files).release(confirmed_sha256=preview.sha256)
                self.assertEqual(preview.release(confirmed_sha256=preview.sha256), baseline)

    def test_confirmed_preview_survives_changes_to_its_sources(self):
        confirmed = self.build()
        old_release = confirmed.release(confirmed_sha256=confirmed.sha256)
        old_ref = confirmed.source_reference("E124", confirmed_sha256=confirmed.sha256)
        self.doc["plan"]["question"] = "Pregunta revisada después de confirmar"
        changed = replace(self.files[0], version="5", content=b"Tarifa revisada")
        self.files[0] = changed
        self.doc["inputs"][0]["version"] = changed.version
        fresh = prepare(self.doc, self.files, approved=self.permissions | {approval(self.target, changed)})
        with self.assertRaises(PermissionError):
            fresh.release(confirmed_sha256=confirmed.sha256)
        packet = json.loads(fresh.release(confirmed_sha256=fresh.sha256))
        self.assertEqual(packet["manifest"]["document"], self.doc)
        self.assertEqual(b64decode(packet["files"]["E124"], validate=True), changed.content)
        new_ref = fresh.source_reference("E124", confirmed_sha256=fresh.sha256)
        self.assertEqual(new_ref, dict(old_ref, version="5", sha256=digest(changed.content),
                                       manifest_sha256=fresh.sha256))
        self.assertEqual(confirmed.release(confirmed_sha256=confirmed.sha256), old_release)
        self.assertEqual(confirmed.source_reference("E124", confirmed_sha256=confirmed.sha256), old_ref)

    def test_corrected_missing_entry_keeps_first_edition_reproducible(self):
        missing = Artifact("FALTA", "method", "4", "ausente", "declared", True, None)
        remote = Artifact("REF", "document", "4", "anexo", "observed", True,
                          External("https://datos.example/anexo", 4, digest(b"240\n"), "2030-06-04T12:00:00Z"))
        self.files.extend([missing, remote])
        self.permissions |= {approval(self.target, remote)}
        first = self.build()
        released = first.release(confirmed_sha256=first.sha256)
        before = json.loads(released)["manifest"]
        self.assertEqual(before["omissions"], [
            dict(artifact_id="FALTA", version="4", essential=True, reason="missing")])

        doc = deepcopy(self.doc)
        doc["target"].update(version=2, previous_sha256=first.sha256)
        fixed = replace(missing, version="5", content=b"Metodo corregido")
        files = [fixed if item is missing else item for item in self.files]
        permissions = frozenset(approval(doc["target"], item) for item in files)
        second = prepare(doc, files, approved=permissions)
        self.assertNotEqual(second.sha256, first.sha256)
        packet = json.loads(second.release(confirmed_sha256=second.sha256))
        after = packet["manifest"]
        self.assertEqual(after["document"], doc)
        self.assertEqual(after["omissions"], [])
        self.assertEqual(after["inventory"], sorted(before["inventory"] + [fixed.record()],
                                                   key=lambda row: row["artifact_id"]))
        self.assertEqual(b64decode(packet["files"]["FALTA"], validate=True), fixed.content)
        self.assertEqual(first.release(confirmed_sha256=first.sha256), released)
        self.assertEqual(self.build(), first)

    def test_correction_preserves_other_authorized_entries(self):
        original = self.files[0]
        twin = replace(original, artifact_id="COPIA", label="copia.txt")
        self.files.append(twin)
        self.permissions |= {approval(self.target, twin)}
        base = self.build()
        before = json.loads(base.release(confirmed_sha256=base.sha256))
        for version in (original.version, "5"):
            with self.subTest(version=version):
                fixed = replace(original, version=version, content=b"Tarifa corregida")
                self.files[0] = fixed
                self.doc["inputs"][0]["version"] = version
                self.assertNotIn("E124", dict(self.build().files))
                out = prepare(self.doc, self.files, approved=self.permissions | {approval(self.target, fixed)})
                self.assertNotEqual(out.sha256, base.sha256)
                after = json.loads(out.release(confirmed_sha256=out.sha256))
                old, new = ({row["artifact_id"]: row for row in packet["manifest"]["inventory"]}
                            for packet in (before, after))
                row = new.pop("E124")
                self.assertNotEqual(row, old.pop("E124"))
                self.assertEqual((row["version"], row["sha256"], row["size"]),
                                 (version, digest(fixed.content), len(fixed.content)))
                self.assertEqual(old, new)
                self.assertEqual(new["COPIA"]["sha256"], digest(original.content))
                self.assertEqual(after["manifest"]["omissions"], before["manifest"]["omissions"])
                released = {k: b64decode(v, validate=True) for k, v in after["files"].items()}
                self.assertEqual(released, dict(base.files) | {"E124": fixed.content})

    def test_invalid_record(self):
        for field, key, value in [
                ("plan", "registered_at", "2030-06-05T14:00:00Z"), ("method", "logs", "oculto"),
                ("run", "attempts", False), ("target", "version", 0),
                ("target", "event_id", ""), ("run", "status", "running"),
                ("plan", "deadline", "2030-06-03T12:00:00Z"), ("run", "status", "documentary"),
                ("run", "analysis", "documentary")]:
            doc, items = tariff()
            doc[field][key] = value
            with self.assertRaises(ValueError):
                prepare(doc, items)
        with self.assertRaises(ValueError):
            prepare(self.doc, self.files[1:])
        with self.assertRaises(ValueError):
            prepare(self.doc, self.files * 2)
        self.files[0] = replace(self.files[0], version="5")
        with self.assertRaises(ValueError):
            self.build()
        self.doc["inputs"][0]["version"] = "5"
        self.assertNotIn("E124", dict(self.build().files))


class DeliveryEvidenceTests(unittest.TestCase):
    """El permiso y el contenido del envío proceden de canales distintos."""

    def setUp(self):
        case = next(row for row in examples() if row.id == "O09-first")
        self.service = prepare_service(case)
        self.service.context["task"]["event_id"] = "E30"
        self.envelope = case.envelope
        preview = approved_tariff()
        self.ref = preview.source_reference("E124", confirmed_sha256=preview.sha256)
        self.body = dict(case.envelope["input"], evidence_ref=self.ref)
        self.owner = dict(agent_id=case.expected["result"]["agent_id"], session_id=self.body["session_id"])
        self.box = Outbox.create(Path(self.enterContext(TemporaryDirectory())) / "envios.sqlite")

    def test_no_private_data_or_other_scope_in_the_outbox(self):
        for changes in (dict(path="/privado/archivo"), dict(content="original"), dict(version="../datos"),
                        dict(version=4), dict(sha256="sin huella"), dict(manifest_sha256=None),
                        dict(source_id="E123"), dict(project_id="02"), dict(question_id="P31")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.box.stage(agent_id=self.owner["agent_id"],
                               delivery=dict(self.body, evidence_ref=dict(self.ref, **changes)))
        with self.assertRaises(ValueError):
            self.box.stage(agent_id=self.owner["agent_id"],
                           delivery=dict(self.body, source_ids=["E124", "/privado/archivo"]))
        self.assertEqual(self.box.pending(**self.owner), [])

    def test_old_attempt_can_be_consulted_without_copying_a_private_path(self):
        body = dict(self.envelope["input"], source_ids=["/privado/archivo"])
        uid = body["delivery_id"]
        agent, sid = self.owner["agent_id"], self.owner["session_id"]
        # Representación anterior a la comprobación de identificadores opacos.
        with closing(sqlite3.connect(self.box.path)) as db, db:
            db.execute("INSERT INTO requests(delivery_id, agent_id, session_id, original, attempted, "
                       "delivery_sha256) VALUES(?,?,?,?,1,?)", (uid, agent, sid, json.dumps(body), delivery_digest(body)))

        def consult(op, data):
            self.assertEqual((op, data), ("get_outcome", dict(delivery_id=uid, session_id=sid)))
            return dict(delivery_id=uid, reception="pending")

        with self.assertRaises(ValueError):
            self.box.deliver(**self.owner, delivery_id=uid, authorized=lambda op: True, dispatch=consult)
        self.assertEqual(self.box.pending(**self.owner), [uid])
        reply = next(row for row in examples() if row.id == "O10-recorded").expected["result"]
        receipt = dict(reply, delivery_sha256=delivery_digest(body))
        saved = self.box.deliver(**self.owner, delivery_id=uid, authorized=lambda op: True,
                                 dispatch=lambda op, data: receipt)
        self.assertEqual(saved["receipt_id"], reply["receipt_id"])
        self.assertNotIn("evidence_ref", saved)

    def test_authorization_is_external_and_exact(self):
        def reject(data, code):
            answer = self.service.dispatch("submit_delivery", dict(self.envelope, input=data))
            self.assertEqual(answer["error"]["code"], code)
            self.assertFalse(self.service.deliveries)

        reject(self.body, "permission_denied")
        reject(dict(self.body, approved_evidence=[self.ref]), "invalid_input")
        self.service.context["approved_evidence"] = (self.ref,)
        for changes, code in ((dict(version="5"), "permission_denied"),
                              (dict(sha256="0" * 64), "permission_denied"),
                              (dict(manifest_sha256="1" * 64), "permission_denied"),
                              (dict(event_id="otro"), "unknown_source"),
                              (dict(path="/privado/archivo"), "invalid_input")):
            reject(dict(self.body, evidence_ref=dict(self.ref, **changes)), code)
        reject(dict(self.body, source_ids=["ajena"], evidence_ref=dict(self.ref, source_id="ajena")),
               "unknown_source")

    def test_lost_reply_keeps_the_original_version(self):
        self.service.context["approved_evidence"] = (self.ref,)
        uid = self.box.stage(agent_id=self.owner["agent_id"], delivery=self.body)
        calls = []

        def dispatch(op, data):
            calls.append(op)
            reply = self.service.dispatch(op, dict(self.envelope, input=data))["result"]
            if op == "submit_delivery":
                self.assertEqual(reply["evidence_ref"], self.ref)
                raise ConnectionError("Se perdió el comprobante")
            self.assertEqual(data, dict(delivery_id=uid, session_id=self.owner["session_id"]))
            return reply

        def resume(call):
            return Outbox(self.box.path).deliver(**self.owner, delivery_id=uid, authorized=lambda op: True,
                                                 dispatch=call, register=lambda ref: None)

        with self.assertRaises(ConnectionError):
            resume(dispatch)
        # Se aprueba otra versión después de la primera recepción y antes de O10.
        doc, files = tariff(previous=self.ref["manifest_sha256"])
        files[0] = replace(files[0], version="5", content=b"Tarifa revisada")
        doc["inputs"][0]["version"] = "5"
        preview = prepare(doc, files, approved=frozenset({approval(doc["target"], files[0])}))
        later = preview.source_reference("E124", confirmed_sha256=preview.sha256)
        self.service.now = "09:45"
        self.service.context["approved_evidence"] = (later,)
        changed = dict(self.body, evidence_ref=later)
        self.assertNotEqual(delivery_digest(changed), delivery_digest(self.body))
        with self.assertRaises(ValueError):
            self.box.stage(agent_id=self.owner["agent_id"], delivery=changed)
        conflict = self.service.dispatch("submit_delivery", dict(self.envelope, input=changed))
        self.assertEqual(conflict["error"]["code"], "delivery_conflict")
        for bad in (None, later, dict(self.ref, path="/privado/archivo")):
            def altered(op, data):
                reply = dispatch(op, data)
                if bad is None:
                    del reply["evidence_ref"]
                else:
                    reply["evidence_ref"] = bad
                return reply

            with self.assertRaises(ValueError):
                resume(altered)
            self.assertEqual(self.box.pending(**self.owner), [uid])
        receipt = resume(dispatch)
        self.assertEqual(receipt["evidence_ref"], self.ref)
        self.assertEqual(receipt["received_at"], "09:35")
        self.assertEqual(resume(self.fail), receipt)
        self.assertEqual(calls, ["submit_delivery"] + ["get_outcome"] * 4)
