"""T033. Contrato local simulado de listado y una lectura documental independiente de T009."""
from base64 import b64encode
from copy import deepcopy
from dataclasses import replace
import json
import os
import subprocess
import sys
from types import SimpleNamespace
from unittest import TestCase, skipIf
from unittest.mock import patch

from kit.adaptadores.openresearch import (
    Completed, _table, compare, completed, extract_metrics, import_completed,
)
from kit.nucleo.paquetes import Artifact, approval, digest, encode, prepare
from pruebas.comparacion_openresearch import HEADER, ROW, SCOPE, comparison, packet, selection
from pruebas.evidencia_sala import room_selection
from pruebas.openresearch_case import FIELDS, SELECTED, SOURCE, documentary
from pruebas.paquete_case import tariff
from servidor.integridad.auditoria import report
from servidor.integridad.cierre import file_checks
from servidor.integridad.trazabilidad import review_packet


def listing(output):
    with patch("kit.adaptadores.openresearch.subprocess.run") as run:
        run.return_value = subprocess.CompletedProcess([], 0, output)
        try:
            return completed(SCOPE, authorized=True)
        finally:
            run.assert_called_once_with(["orx", "runs", "demo", "--experiment", "exp-7"],
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, check=False, timeout=20)


class ImportTests(TestCase):
    def test_no_compute_and_no_implicit_consent(self):
        with patch("kit.adaptadores.openresearch.subprocess.run") as run:
            for flag in (False, None, 1, "yes"):
                with self.assertRaises(PermissionError):
                    completed(SCOPE, authorized=flag)
            with self.assertRaises(ValueError):
                replace(SCOPE, project="--help")
            run.assert_not_called()
            for failure in (subprocess.TimeoutExpired("orx", 20), FileNotFoundError()):
                run.side_effect = failure
                with self.assertRaises(RuntimeError):
                    completed(SCOPE, authorized=True)
            run.side_effect = None
            run.return_value = subprocess.CompletedProcess([], 1, HEADER + ROW)
            with self.assertRaises(RuntimeError):
                completed(SCOPE, authorized=True)

    def test_ambiguous_unfinished_or_stale(self):
        for data in (ROW, HEADER + ROW.replace(b"r2", b"r22"),
                     HEADER + ROW.replace(b"done", b"started"), HEADER + ROW.replace(b"done", b"failed"),
                     HEADER + ROW.replace(b"1a2b3c4", b"7654321"),
                     HEADER + ROW.replace(b"1a2b3c4", b"---"), HEADER + b"\n" + ROW,
                     HEADER + ROW + b"\n" + ROW, HEADER + ROW + b"r2 started  ...",
                     HEADER + ROW + b"\xff"):
            with self.subTest(case=data), self.assertRaises(ValueError):
                listing(data)

    def test_unusable_listing_stops_before_preparing_a_package(self):
        cases = ((b"", "No se reconoció"), (b"  \t\n", "No se reconoció"), (HEADER, "única ejecución"),
                 (HEADER + b"\n", "única ejecución"), (HEADER + b"r2  done  Sala oeste\n", "incompleta"),
                 (HEADER + ROW * 2, "única ejecución"))
        with patch("kit.adaptadores.openresearch.prepare") as prepare_packet:
            for data, reason in cases:
                with self.subTest(case=data), self.assertRaisesRegex(ValueError, reason):
                    selection(record=listing(data))
            prepare_packet.assert_not_called()

    def test_two_confirmations_same_receipt_checks_and_traces(self):
        with patch("kit.adaptadores.openresearch.subprocess.run") as run:
            report = comparison()
            run.assert_not_called()
        self.assertTrue(report["simulated"])
        self.assertFalse(report["native_query"])
        self.assertEqual(report["observed_prefix"], SCOPE.commit[:7])
        self.assertEqual(report["source"], "table")
        for section in ("inventory", "omissions", "contents", "checks", "pending", "claims", "method"):
            self.assertIs(report["comparison"][section + "_equal"], True)
        original = report["deliveries"]["universal"]
        imported = report["deliveries"]["openresearch_simulated"]
        self.assertEqual(original["run"]["origin"], "kit")
        self.assertEqual(imported["run"], dict(original["run"], origin="OpenResearch"))
        self.assertEqual(imported["run"]["history"], "declared")
        self.assertEqual(imported["method"]["provenance"], "declared")
        self.assertEqual(original["limitations"], [])
        limitation, = imported["limitations"]
        self.assertIn("Tabla aportada", limitation["reason"])
        for key in ("manifest_sha256", "packet_sha256"):
            self.assertNotEqual(original[key], imported[key])
        self.assertEqual([r["artifact_id"] for r in original["inventory"]], ["E124", "OUT", "TAB"])
        for item, check in zip(original["inventory"], original["checks"], strict=True):
            self.assertEqual((check["availability"], check["integrity"]), ("available", "match"))
            self.assertEqual((item["sha256"], item["size"]), (check["observed_sha256"], check["observed_size"]))
        self.assertCountEqual([(p["artifact_id"], p["action"], p["essential"]) for p in original["pending"]],
                              [("E123", "request_source", True), ("AP", "review_permission", False)])
        self.assertIn({"essential": False, "reason": "excluded"}, imported["omissions"])
        self.assertEqual([(c["estado"], c["obtenido"]) for c in original["claims"]],
                         [("respaldada", "60"), ("respaldada", "Se factura el turno completo.")])
        target, left, right = selection()
        for preview, other in ((left, right), (right, left)):
            params = packet(target, preview)
            for marker in (b"BIT", b"personal", b64encode(b"registro privado"), b64encode(b"anexo no autorizado")):
                self.assertNotIn(marker, params["raw"])
            with self.assertRaises(PermissionError):
                review_packet(**dict(params, confirmed_sha256=other.sha256))
            with self.assertRaises(PermissionError):
                review_packet(**dict(params, expected_target=dict(target, event_id="E31")))

    def test_same_table_missing_altered_or_unsupported_on_both_paths(self):
        target, *previews = selection(claim="120")
        for preview in previews:
            params = packet(target, preview)
            original = dict(preview.files)["TAB"]
            for mode, availability, integrity, action, state, obtained in (
                ("intact", "available", "match", None, "discrepante", "60"),
                ("missing", "missing", "unchecked", "recover_file", "no_evaluable", None),
                ("altered", "available", "mismatch", "clarify_mismatch", "no_evaluable", None),
            ):
                with self.subTest(manifest=preview.sha256, mode=mode):
                    envelope = json.loads(params["raw"])
                    if mode == "missing":
                        del envelope["files"]["TAB"]
                    elif mode == "altered":
                        changed = original.replace(b"B,240,4,", b"B,240,2,")
                        envelope["files"]["TAB"] = b64encode(changed).decode("ascii")
                    receipt, (number, quote) = review_packet(**dict(params, raw=encode(envelope)))
                    self.assertEqual(receipt.manifest, preview.manifest)
                    table, = (r for r in receipt.rows if r.artifact_id == "TAB")
                    self.assertEqual((table.availability, table.integrity), (availability, integrity))
                    self.assertEqual(table.expected_sha256, digest(original))
                    self.assertEqual([p.action for p in receipt.pending if p.artifact_id == "TAB"],
                                     [action] if action else [])
                    self.assertEqual((number["estado"], number["obtenido"]), (state, obtained))
                    self.assertEqual(quote["estado"], "respaldada")

    def test_missing_output_changed_source_and_intact_claims_in_one_packet(self):
        target, *previews = selection(supplied=True, claim="61")
        for preview in previews:
            with self.subTest(manifest=preview.sha256):
                params = packet(target, preview)
                original = dict(preview.files)
                envelope = json.loads(params["raw"])
                del envelope["files"]["OUT"]
                altered = original["E123"].replace(b"80", b"81")
                envelope["files"]["E123"] = b64encode(altered).decode("ascii")
                raw = encode(envelope)
                receipt, (number, quote) = review_packet(**dict(params, raw=raw))
                self.assertEqual(receipt.manifest, preview.manifest)
                self.assertEqual(receipt.packet_sha256, digest(raw))
                rows = {row.artifact_id: row for row in receipt.rows if row.storage == "inline"}
                self.assertEqual({uid: row.expected_sha256 for uid, row in rows.items()},
                                 {uid: digest(data) for uid, data in original.items()})
                self.assertEqual([(p.artifact_id, p.action) for p in receipt.pending if p.essential],
                                 [("E123", "clarify_mismatch"), ("OUT", "recover_file")])
                self.assertEqual(rows["E123"].observed_sha256, digest(altered))
                self.assertIsNone(rows["OUT"].observed_sha256)
                self.assertEqual((rows["TAB"].integrity, number["estado"], number["obtenido"]),
                                 ("match", "discrepante", "60"))
                self.assertEqual((rows["E124"].integrity, quote["estado"]), ("match", "respaldada"))
                recovered, claims = review_packet(**params)
                self.assertEqual(recovered.manifest, receipt.manifest)
                self.assertFalse(any(p.essential for p in recovered.pending))
                self.assertEqual(claims, [number, quote])

    def test_room_price_is_per_shift_and_only_the_correct_claim_is_supported(self):
        event = SimpleNamespace(pk="raiz", project_id="sala", question_id="P1", text="Coste de la sala")
        price = SimpleNamespace(pk="tarifa", event=event, passage="12 euros por turno", citation="Tarifa 2029")
        annex = SimpleNamespace(pk="anexo", event_id=event.pk, passage="Cada turno dura dos horas.",
                                citation="H04 de 2029")
        first, target, kit, imported = room_selection(price, annex, "externa-1")
        _, other_target, wrong_kit, wrong_import = room_selection(price, annex, "externa-1", claim="12")
        self.assertEqual(target, other_target)
        self.assertEqual((target["version"], target["previous_sha256"]), (2, first.sha256))
        self.assertNotEqual(kit.sha256, imported.sha256)
        self.assertTrue(compare(kit, imported)["inventory_equal"])
        self.assertEqual(kit.files, imported.files)
        for valid, wrong in ((kit, wrong_kit), (imported, wrong_import)):
            self.assertEqual(valid.files, wrong.files)
            self.assertNotEqual(valid.sha256, wrong.sha256)
            with self.assertRaises(PermissionError):
                review_packet(**dict(packet(target, wrong), confirmed_sha256=valid.sha256))
            for selected, status, trace in ((wrong, "discrepante", "failed"), (valid, "respaldada", "passed")):
                audit = json.loads(report(**packet(target, selected), decisive_ids=frozenset({"coste"})))
                self.assertEqual(audit["receipt"]["pending"], [])
                self.assertEqual(file_checks(audit), dict(availability="passed", integrity="passed",
                                                          traceability=trace))
                claim, = audit["claims"]
                self.assertEqual((claim["estado"], claim["obtenido"], claim["unit"]), (status, "6", "EUR/h"))
                self.assertIsNone(audit["independent_review"])
                self.assertIsNone(audit["scientific_verdict"])
        with self.assertRaises(ValueError):
            room_selection(price, SimpleNamespace(event_id="otra"), "externa-1")

    def test_shared_prefix_does_not_identify_a_run_or_verify_history(self):
        rows = HEADER + ROW + ROW.replace(b"r2", b"r3")
        with self.assertRaises(ValueError):
            _table(replace(SCOPE, run_id="r9"), rows.decode())
        self.assertEqual(listing(rows).selection, SCOPE)
        doc, files = tariff()
        approved = frozenset(approval(doc["target"], item) for item in files)

        def preview(scope):
            record = _table(scope, rows.decode())
            run = dict(doc["run"], project=scope.project, experiment=scope.experiment, run_id=scope.run_id)
            method = dict(doc["method"], code_version=scope.commit)
            package = import_completed(record, dict(doc, run=run, method=method), files, approved=approved)
            saved = json.loads(package.manifest)["document"]
            self.assertEqual((saved["run"]["run_id"], saved["method"]["code_version"]),
                             (scope.run_id, scope.commit))
            self.assertEqual((saved["run"]["history"], saved["method"]["provenance"]), ("declared", "declared"))
            note = saved["incidents"][-1]
            self.assertEqual(note["kind"], "limitation")
            self.assertIn("Tabla aportada", note["reason"])
            self.assertIn(scope.commit[:7], note["reason"])
            self.assertIn("Falta verificar el resto del commit, el historial", note["effect"])
            return package

        first = preview(SCOPE)
        for other in (replace(SCOPE, run_id="r3"), replace(SCOPE, commit=SCOPE.commit[:7] + "b" * 33)):
            with self.subTest(selection=other):
                result = compare(first, preview(other))
                self.assertNotEqual(result["left_manifest"], result["right_manifest"])
                for field in ("inventory_equal", "omissions_equal", "contents_equal"):
                    self.assertIs(result[field], True)

    def test_same_title_runs_with_stage_rows_identify_one_execution(self):
        stages = b"r2  stages: input 1s, output 5s\n"
        other = ROW.replace(b"r2", b"r3")
        rows = HEADER + ROW + stages + other + stages.replace(b"r2", b"r3")
        for run_id in ("r2", "r3"):
            with self.subTest(run_id=run_id):
                scope = replace(SCOPE, run_id=run_id)
                record = _table(scope, rows.decode())
                self.assertEqual((record.selection, record.source), (scope, "table"))
                self.assertEqual(record.observed_prefix, SCOPE.commit[:7])
        consulted = listing(rows)
        self.assertEqual((consulted.selection, consulted.source), (SCOPE, "orx"))
        ambiguous = (rows + ROW, rows + ROW.replace(b"1a2b3c4", b"7654321"),
                     rows + ROW.replace(b"done", b"started"),
                     HEADER + ROW + stages.replace(b"stages:", b"etapas:") + other)
        with patch("kit.adaptadores.openresearch.prepare") as prepare_packet:
            for data in ambiguous:
                with self.subTest(case=data), self.assertRaises(ValueError):
                    selection(record=listing(data))
            prepare_packet.assert_not_called()

    def test_method_correction_preserves_provenance_and_original(self):
        record = _table(SCOPE, (HEADER + ROW).decode())
        for origin in ("declared", "observed"):
            with self.subTest(origin=origin):
                doc, files = tariff()
                doc["method"].update(code_version=SCOPE.commit, provenance=origin)
                doc["run"].update(project=SCOPE.project, experiment=SCOPE.experiment,
                                  run_id=SCOPE.run_id, history=origin)
                approved = frozenset(approval(doc["target"], item) for item in files)
                before = deepcopy((doc, files))
                reference = prepare(*deepcopy(before), approved=approved)
                imported = import_completed(record, doc, files, approved=approved)
                self.assertEqual((doc, files), before)
                self.assertEqual(import_completed(record, doc, files, approved=approved), imported)
                self.assertEqual((doc, files), before)
                expected = json.loads(reference.manifest)
                expected["document"]["method"]["provenance"] = "declared"
                expected["document"]["run"].update(origin="OpenResearch", history="declared")
                saved = json.loads(imported.manifest)
                limitation = saved["document"]["incidents"].pop()
                self.assertEqual(limitation["kind"], "limitation")
                self.assertIn(SCOPE.commit[:7], limitation["reason"])
                self.assertEqual(saved, expected)
                self.assertEqual(imported.files, reference.files)

    def test_discarded_first_preview_keeps_one_limitation_and_intact_input(self):
        record = _table(SCOPE, (HEADER + ROW).decode())
        doc, files = tariff()
        doc["method"]["code_version"] = SCOPE.commit
        doc["run"].update(project=SCOPE.project, experiment=SCOPE.experiment, run_id=SCOPE.run_id)
        approved = frozenset(approval(doc["target"], item) for item in files)
        before = deepcopy((doc, files))
        import_completed(record, doc, files, approved=approved)  # Descartar la primera previsualización.
        self.assertEqual((doc, files), before)
        imported = import_completed(record, doc, files, approved=approved)
        self.assertEqual((doc, files), before)
        incidents = json.loads(imported.manifest)["document"]["incidents"]
        self.assertEqual(incidents[:-1], before[0]["incidents"])
        self.assertEqual(incidents[-1]["kind"], "limitation")
        self.assertIn("Tabla aportada", incidents[-1]["reason"])
        self.assertIn(SCOPE.commit[:7], incidents[-1]["reason"])
        self.assertEqual(import_completed(record, doc, files, approved=approved), imported)
        self.assertEqual((doc, files), before)

    def test_same_receivable_files_and_omissions(self):
        record = _table(SCOPE, (HEADER + ROW + b"r2  stages: input 1s, output 5s\n").decode())
        doc, files = tariff()
        doc["method"]["code_version"] = SCOPE.commit
        doc["run"].update(project=SCOPE.project, experiment=SCOPE.experiment, run_id=SCOPE.run_id)
        files.extend([
            Artifact("FALTA", "method", "1", "entorno", "declared", True, None, "not_supplied"),
            Artifact("AP", "table", "1", "anexo", "observed", False, b"contenido no autorizado"),
            Artifact("BIT", "log", "1", "personal", "declared", False, b"registro privado"),
        ])
        approved = frozenset(approval(doc["target"], f) for f in files[:3])
        original = prepare(doc, files, approved=approved)
        imported = import_completed(record, doc, files, approved=approved)
        declared = import_completed(Completed(SCOPE, SCOPE.commit[:7]), doc, files, approved=approved)
        self.assertNotEqual(imported.sha256, declared.sha256)
        self.assertIn("Tabla aportada", imported.manifest.decode())
        self.assertNotIn("Consulta local de orx", imported.manifest.decode())
        self.assertEqual(listing(HEADER + ROW).source, "orx")  # Solo contrato simulado
        result = compare(original, imported)
        self.assertNotEqual(result["left_manifest"], result["right_manifest"])
        for key in ("inventory_equal", "omissions_equal", "contents_equal"):
            self.assertIs(result[key], True)
        manifest = json.loads(imported.manifest)
        self.assertEqual(manifest["document"]["run"]["origin"], "OpenResearch")
        self.assertEqual(doc["run"]["origin"], "kit")
        self.assertEqual(manifest["document"]["target"], doc["target"])
        self.assertEqual(manifest["document"]["run"]["status"], "completed")
        self.assertEqual(imported.files, original.files)
        self.assertCountEqual([(item.get("artifact_id"), item["reason"]) for item in manifest["omissions"]],
                              [("FALTA", "not_supplied"), ("AP", "not_authorized"), (None, "excluded")])
        self.assertNotIn(b"BIT", imported.manifest)
        with self.assertRaises(ValueError):
            approval(doc["target"], files[-1])  # No se puede autorizar un registro privado.
        # Sin las mismas autorizaciones difieren los archivos aun con el mismo método.
        withheld = compare(prepare(doc, files), imported)
        for key in ("inventory_equal", "omissions_equal", "contents_equal"):
            self.assertIs(withheld[key], False)
        for key in ("project", "experiment", "run_id", "status"):
            altered = doc | {"run": doc["run"] | {key: "otro"}}
            with self.assertRaises(ValueError):
                import_completed(record, altered, files, approved=approved)
        doc["method"]["code_version"] = "0" * 40
        with self.assertRaises(ValueError):
            import_completed(record, doc, files, approved=approved)
        # Cambiar solo el método invalida la importación, no los bytes de las tres entradas.
        changed = compare(prepare(doc, files, approved=approved), imported)
        for key in ("inventory_equal", "omissions_equal", "contents_equal"):
            self.assertIs(changed[key], True)

    def test_compare_same_files_with_different_omitted_authorization(self):
        doc, files = tariff()
        base = frozenset(approval(doc["target"], f) for f in files)
        optional = Artifact("AP", "document", "1", "anexo.txt", "declared", False, b"anexo ficticio")
        extra = base | {approval(doc["target"], optional)}
        # El primero está presente sin permiso. El segundo tiene permiso pero falta.
        left = prepare(doc, files + [optional], approved=base)
        absent = replace(optional, content=None, absent="not_supplied")
        right = prepare(doc, files + [absent], approved=extra)
        # Autorizar el anexo sin recibirlo no cambia los bytes ni el motivo de la omisión.
        self.assertEqual(right, prepare(doc, files + [absent], approved=base))
        self.assertEqual(left.files, right.files)
        result = compare(left, right)
        self.assertEqual(set(result), {"inventory_equal", "omissions_equal", "contents_equal",
                                       "left_manifest", "right_manifest"})
        self.assertIs(result["inventory_equal"], True)
        self.assertIs(result["contents_equal"], True)
        self.assertIs(result["omissions_equal"], False)
        for preview, reason in ((left, "not_authorized"), (right, "not_supplied")):
            omission, = json.loads(preview.manifest)["omissions"]
            self.assertEqual(omission["reason"], reason)
        self.assertEqual(result["left_manifest"], digest(left.manifest))
        self.assertEqual(result["right_manifest"], digest(right.manifest))
        self.assertNotEqual(result["left_manifest"], result["right_manifest"])


class ExcerptTests(TestCase):
    options = dict(source_url="https://datos.example/muestra", consulted_at="2026-12-15", authorized=True)

    def test_same_named_metrics_at_distinct_levels_keep_only_selected_paths(self):
        raw = b'{"a":{"bpb":1.25},"b":{"c":{"bpb":2.5}},"private":9.99}'
        output = extract_metrics(raw, paths=("/a/bpb", "/b/c/bpb"), **self.options)
        data = json.loads(output)
        self.assertEqual(set(data), {"source", "consulted_at", "values"})
        self.assertEqual(data["values"], {"/a/bpb": "1.25", "/b/c/bpb": "2.5"})
        self.assertEqual(data["source"], self.options["source_url"])
        self.assertEqual(data["consulted_at"], self.options["consulted_at"])
        self.assertNotIn(b"9.99", output)
        self.assertNotIn(b"private", output)
        solo = extract_metrics(raw, paths=("/b/c/bpb",), **self.options)
        self.assertEqual(json.loads(solo)["values"], {"/b/c/bpb": "2.5"})

    def test_small_bpb_exponential_excerpt_still_contrasts(self):
        from servidor.integridad.trazabilidad import _evaluar

        path = "/final/sftValidationBpb"
        raw = b'{"final":{"sftValidationBpb":1e-7}}'
        excerpt = extract_metrics(raw, paths=(path,), **self.options)
        self.assertEqual(json.loads(excerpt)["values"], {path: "0.0000001"})
        entrada = {"reference": self.options["source_url"], "version": self.options["consulted_at"], "units": "BPB"}
        afirmacion = {"artifact_id": "extracto", "claim_id": "bpb", "kind": "number", "operation": "lookup",
                      "rounding": "none", "unit": "BPB", "locator": path, "value": "0.0000001"}
        resultado = _evaluar(afirmacion, entrada, {"extracto": excerpt}, "extracto")
        self.assertEqual((resultado["estado"], resultado["obtenido"]), ("respaldada", "0.0000001"))
        limit = sys.get_int_max_str_digits() or sys.int_info.default_max_str_digits
        # Contar el cero inicial. Limitar también el tamaño de los datos de prueba.
        boundary = min(limit, sys.int_info.default_max_str_digits)
        scale = min(boundary - 1, 990)
        positional = "0." + "0" * (scale - 10) + "1234567890"
        cases = [(f"1234567890e-{scale}", positional), (positional, positional)]
        for exponent in (998, boundary - 1, boundary):
            cases.extend([(f"1E-{exponent}", "0." + "0" * (exponent - 1) + "1"),
                          (f"1E+{exponent}", "1" + "0" * exponent)])
        for number, expected in cases:
            with self.subTest(number=number):
                data = extract_metrics(raw.replace(b"1e-7", number.encode()), paths=(path,), **self.options)
                result = _evaluar(dict(afirmacion, value=expected), entrada, {"extracto": data}, "extracto")
                if len(expected.replace(".", "")) <= limit:
                    self.assertEqual((result["estado"], result["obtenido"]), ("respaldada", expected))
                else:
                    self.assertEqual(json.loads(data)["values"], {path: number})
                    self.assertEqual(result["estado"], "no_evaluable")
        for number in ("1E+1000000", "1E-1000000"):
            data = extract_metrics(raw.replace(b"1e-7", number.encode()), paths=(path,), **self.options)
            self.assertEqual(json.loads(data)["values"], {path: number})
            self.assertEqual(_evaluar(afirmacion, entrada, {"extracto": data}, "extracto")["estado"], "no_evaluable")

    def test_repeated_boolean_and_real_zero_reject_whole_selection(self):
        paths = ("/final/baseValidationBpb", "/final/sftValidationBpb")
        raw = b'{"final":{"baseValidationBpb":0,"sftValidationBpb":1.25}}'
        output = extract_metrics(raw, paths=paths, **self.options)
        self.assertEqual(json.loads(output)["values"],
                         {"/final/baseValidationBpb": "0", "/final/sftValidationBpb": "1.25"})
        solo = extract_metrics(b'{"final":{"baseValidationBpb":0.0}}', paths=paths[:1], **self.options)
        self.assertEqual(json.loads(solo)["values"], {"/final/baseValidationBpb": "0.0"})
        cases = ((raw.replace(b'"baseValidationBpb":0', b'"baseValidationBpb":0,"baseValidationBpb":1'),
                  "repetido"),
                 (b'{"final":{"baseValidationBpb":{"a":1,"a":2},"sftValidationBpb":1.25}}', "repetido"),
                 (raw.replace(b'"baseValidationBpb":0', b'"baseValidationBpb":true'), "decimal"),
                 (raw.replace(b'"sftValidationBpb":1.25', b'"sftValidationBpb":false'), "decimal"))
        # El último caso falla tras recoger la primera ruta.
        with patch("kit.adaptadores.openresearch.encode") as publish:
            for bad, reason in cases:
                with self.subTest(case=bad), self.assertRaisesRegex(ValueError, reason):
                    extract_metrics(bad, paths=paths, **self.options)
            publish.assert_not_called()


@skipIf(os.environ.get("LA_HORDA_SOLO_FICTICIOS") == "1", "Transcripción documental de T009")
class DocumentTests(TestCase):
    source, fields, selected = SOURCE, FIELDS, SELECTED

    def test_documentary_only(self):
        preview = documentary()
        manifest = json.loads(preview.manifest)
        self.assertEqual(manifest["document"]["run"]["analysis"], "documentary")
        self.assertIsNone(manifest["document"]["run"]["run_id"])
        self.assertIsNone(manifest["document"]["method"]["code_version"])
        self.assertEqual([m["artifact_id"] for m in manifest["inventory"]], ["extracto"])
        self.assertEqual(len(manifest["omissions"]), 2)
        self.assertEqual(preview.files, (("extracto", self.extract(SELECTED)),))
        self.assertEqual([c["unit"] for c in manifest["document"]["claims"]], ["BPB"] * 3)
        self.assertEqual([c["locator"] for c in manifest["document"]["claims"]], list(FIELDS))

    def extract(self, raw, **changes):
        options = dict(paths=self.fields, source_url=self.source, consulted_at="2026-12-15", authorized=True)
        return extract_metrics(raw, **(options | changes))

    def test_reviewed_excerpt(self):
        values = dict(zip(self.fields, ("1.119301", "1.165758", "0.7389")))
        output = self.extract(self.selected)
        self.assertEqual(json.loads(output)["values"], values)
        self.assertEqual(output, self.extract(self.selected[:-1] + b',"private":"ignore"}'))
        self.assertNotEqual(digest(output), digest(self.selected))
        with self.assertRaises(PermissionError):
            self.extract(self.selected, authorized=False)
        for raw in (self.selected.replace(b"0.7389", b"true"),
                    self.selected[:-1] + b',"other":Infinity}',
                    self.selected.replace(b"0.7389", b"1e999999999999999999999"),
                    self.selected.replace(b"0.7389", b"NaN"),
                    self.selected.replace(b"0.7389", b'2,"sftValidationBpb":0.7389'), b'{}'):
            with self.assertRaises(ValueError):
                self.extract(raw)
        with self.assertRaises(ValueError):
            self.extract(self.selected, source_url=self.source + "?private=x")
        with self.assertRaises(ValueError):
            self.extract(self.selected, source_url="https://datos.example:/muestra")
        for options in (dict(paths=([],)), dict(consulted_at="9999-12-31")):
            with self.assertRaises(ValueError):
                self.extract(self.selected, **options)
