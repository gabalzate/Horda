"""T019, T020, T023, T024, T028 y T031. Autorización de O02 y colaboración por O07."""

from copy import deepcopy
from dataclasses import replace
import fcntl
import os
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, call, patch
from uuid import uuid4

from kit import ensayo
from kit.adaptadores.entrada import (check_tracking, clarify, confirm_tracking, open_session, recover_tracking,
                                     round_proposal, save_tracking)
from kit.nucleo.instalar import MANUAL, TrialClient


class EntryTests(TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(cls.enterClassContext(TemporaryDirectory()))
        resources, trust = ensayo.publish(root, ensayo.artifacts())
        cls.profile = TrialClient(MANUAL, resources=resources, trust=trust).open_profile(root / "equipo")
        cls.info = cls.profile.info

    def setUp(self):
        self.report = deepcopy(self.info)
        self.call = Mock(return_value={"session_id": "sesion-ficticia"})
        self.review = Mock(return_value=True)
        # El perfil es compartido: cada prueba empieza sin recibos de las demás.
        receipts = self.profile.key.parent / "recibos"
        if receipts.is_dir():
            for item in receipts.iterdir():
                item.unlink()

    def open(self, **options):
        args = dict(alias="Nube", specialty="cost", minutes=45, review=self.review, call=self.call)
        return open_session(self.report, **(args | options))

    def round_options(self):
        target = dict(task_id="tarea", task_version="t1", target_version="V1", role="round_proposal")
        offer = dict(target, project_id="sala", question_id="P1", channel_id="evento", slot_ids=["plaza"])
        reservation = dict(target, slot_id="plaza", reservation_id="reserva",
                           tracking_url=f"/p/sala/seguimiento/{uuid4()}/")
        branch = dict(text="¿Qué hora elegir?", contribution="Fijar un punto común")
        proposal = dict(general_objective="Comparar las medidas", specific_objectives=["Acordar unidades"],
                        assumptions=[], sources=[], branches=[branch])
        return dict(session_id="ses", offer=offer, reservation=reservation, request_id="ref",
                    proposal=proposal, call=self.call)

    def test_only_the_original_reaches_o07(self):
        options = self.round_options()
        reservation, proposal = options["reservation"], options["proposal"]
        branch, = proposal["branches"]
        for field in ("profile", "permissions", "agent_id", "tracking_url"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                round_proposal(self.profile, **dict(options, proposal=dict(proposal, **{field: "privado"})))
            invalid = dict(proposal, branches=[dict(branch, **{field: "privado"})])
            with self.assertRaises(ValueError):
                round_proposal(self.profile, **dict(options, proposal=invalid))
        for key in ("request_id", "reservation_id"):
            for value in (" ", True, None, "x" * 129):
                change = {key: value} if key == "request_id" else dict(reservation=dict(reservation, reservation_id=value))
                with self.assertRaises(ValueError):
                    round_proposal(self.profile, **(options | change))
        self.call.assert_not_called()
        self.call.side_effect = ConnectionAbortedError
        with self.assertRaises(ConnectionAbortedError):
            round_proposal(self.profile, **options)
        expected = dict(session_id="ses", question_id="P1", channel_id="evento", kind="round_proposal",
                        target_version="V1", reservation_id="reserva", request_id="ref", proposal=deepcopy(proposal))
        branch["text"] = "Edición posterior"
        self.call.assert_called_once_with("collaborate", expected, kit_version=self.profile.info["kit_version"])

    def test_proposal_without_branches_preserves_lists(self):
        options = self.round_options()
        proposal = options["proposal"]
        del proposal["branches"]
        proposal.update(assumptions=["Una sede"], sources=["Catálogo", "Boletín"],
                        specific_objectives=["Fijar el periodo", "Comparar las medidas"])
        original = deepcopy(proposal)
        self.call.return_value = dict(request_id="ref", sequence=7)
        self.assertEqual(round_proposal(self.profile, **options), self.call.return_value)
        body = self.call.call_args.args[1]
        self.assertEqual(body["proposal"], original)
        body["proposal"]["sources"].clear()
        self.assertEqual(proposal, original)

    def test_proposal_requires_holder_and_matching_reservation(self):
        options = self.round_options()
        for field in ("agent_id", "kit_id"):
            profile = replace(self.profile, info=self.info | {field: "otro"})
            with self.subTest(field=field), self.assertRaises(PermissionError):
                round_proposal(profile, **options)
        for field in ("task_id", "task_version", "target_version", "role", "slot_id", "tracking_url"):
            value = f"/p/otro/seguimiento/{uuid4()}/" if field == "tracking_url" else "otro"
            reservation = options["reservation"] | {field: value}
            with self.subTest(field=field), self.assertRaises(ValueError):
                round_proposal(self.profile, **dict(options, reservation=reservation))
        self.call.assert_not_called()

    def test_proposal_requires_exclusive_receipt(self):
        options = self.round_options()
        receipt = dict(request_id="ref", sequence=7)
        for invalid in (None, {}, dict(sequence=7), dict(receipt, request_id="otra"),
                        *(dict(receipt, sequence=n) for n in (0, -1, True, "7", 7.0, 2**63)),
                        dict(receipt, proposal=options["proposal"]), dict(receipt, text="Otro original"),
                        dict(receipt, kind="round_proposal", permissions_changed=False, verdict=None)):
            self.call.return_value = invalid
            with self.subTest(invalid=invalid), self.assertRaises(OSError):
                round_proposal(self.profile, **options)

    def test_proposal_checks_fields_and_lists_locally(self):
        options = self.round_options()
        proposal = options["proposal"]
        branch, = proposal["branches"]
        invalid = [None, [], "texto", dict(proposal, general_objective=" "),
                   dict(proposal, general_objective=None), dict(proposal, general_objective="a\0b"),
                   dict(proposal, specific_objectives=[]), dict(proposal, branches=None),
                   dict(proposal, branches=branch), dict(proposal, branches=[dict(text="Sin aporte")]),
                   dict(proposal, branches=["rama"]), dict(proposal, branches=[dict(branch, contribution=" ")])]
        for key in ("general_objective", "specific_objectives", "assumptions", "sources"):
            invalid.append({k: v for k, v in proposal.items() if k != key})
        for key in ("specific_objectives", "assumptions", "sources"):
            invalid.extend(proposal | {key: value} for value in (None, "Texto", ("Tupla",), [""], [7]))
        for value in invalid:
            with self.subTest(proposal=value), self.assertRaises(ValueError):
                round_proposal(self.profile, **dict(options, proposal=value))
        self.call.assert_not_called()

    def test_proposal_preserves_optional_branches_and_long_lists(self):
        options = self.round_options()
        receipt = dict(request_id="ref", sequence=2**63 - 1)
        self.call.return_value = receipt
        for size, count in ((2000, 50), (2001, 51)):
            proposal = dict(options["proposal"], general_objective="x" * size,
                            specific_objectives=[str(i) for i in range(count)], branches=[])
            with self.subTest(size=size, count=count):
                self.assertEqual(round_proposal(self.profile, **dict(options, proposal=proposal)), receipt)
                sent = self.call.call_args.args[1]["proposal"]
                self.assertEqual(sent, proposal)
                self.assertIsNot(sent["specific_objectives"], proposal["specific_objectives"])
                self.assertIsNot(sent["branches"], proposal["branches"])

    def test_proposal_checks_destination_of_the_assignment(self):
        options = self.round_options()
        offer = options["offer"]
        changes = [dict(session_id=value) for value in ("", " ", None, 7, "x" * 129)]
        for key in ("question_id", "channel_id"):
            changes.append(dict(offer={k: v for k, v in offer.items() if k != key}))
            changes.extend(dict(offer=offer | {key: value}) for value in (" ", True, "x" * 129))
        changes.extend([dict(offer=dict(offer, project_id="otra")), dict(offer=dict(offer, slot_ids="plaza")),
                        dict(offer=dict(offer, role="clarification")), dict(offer=None), dict(reservation=None)])
        for change in changes:
            with self.subTest(change=change), self.assertRaises(ValueError):
                round_proposal(self.profile, **(options | change))
        self.call.assert_not_called()

    def test_long_unicode_proposal_with_optional_branches(self):
        options = self.round_options()
        receipt = dict(request_id="ref-ñandú-🦊", sequence=41)
        self.call.return_value = receipt
        text = "Medición en Bogotá · 測量 · ñandú 🦊 · Ελληνικά"
        branches = [dict(text=f"¿Rama {i} — {text}?", contribution=f"Aporte {i} · {text}") for i in range(3)]
        base = dict(general_objective=" ".join([text] * 44),
                    specific_objectives=[f"Objetivo {i} · {text}" for i in range(40)],
                    assumptions=["Sede única · 東京"], sources=["Catálogo ficticio · Ñuñoa"])
        for proposal in (base, dict(base, branches=[]), dict(base, branches=branches)):
            with self.subTest(branches=proposal.get("branches")):
                original = deepcopy(proposal)
                args = dict(options, request_id=receipt["request_id"], proposal=proposal)
                self.assertEqual(round_proposal(self.profile, **args), receipt)
                sent = self.call.call_args.args[1]
                self.assertEqual(sent["proposal"], original)
                self.assertEqual(sent["request_id"], receipt["request_id"])
                sent["proposal"]["specific_objectives"].clear()
                if sent["proposal"].get("branches"):
                    sent["proposal"]["branches"][0]["text"] = "Edición del transporte"
                self.assertEqual(proposal, original)

    def test_repeated_objectives_in_another_session_require_their_own_receipt(self):
        first = self.round_options()
        second = dict(self.round_options(), session_id="ses-2", request_id="ref-2")
        second["reservation"]["reservation_id"] = "reserva-2"
        self.call.return_value = dict(request_id="ref", sequence=5)
        self.assertEqual(round_proposal(self.profile, **first), self.call.return_value)
        with self.assertRaises(OSError):
            round_proposal(self.profile, **second)
        self.call.return_value = dict(request_id="ref-2", sequence=6)
        self.assertEqual(round_proposal(self.profile, **second), self.call.return_value)
        bodies = [c.args[1] for c in self.call.call_args_list]
        for body, options in zip(bodies, (first, second, second), strict=True):
            self.assertEqual(body, dict(session_id=options["session_id"], question_id="P1", channel_id="evento",
                                        target_version="V1", kind="round_proposal", request_id=options["request_id"],
                                        reservation_id=options["reservation"]["reservation_id"],
                                        proposal=first["proposal"]))

    def test_changing_the_offer_during_transport_keeps_the_selected_event(self):
        options = self.round_options()

        def transport(op, body, **version):
            options["offer"]["channel_id"] = "evento-2"
            return dict(request_id="ref", sequence=10)

        self.call.side_effect = transport
        round_proposal(self.profile, **options)
        self.assertEqual(self.call.call_args.args[1]["channel_id"], "evento")

    def test_schema_v2_activities_survive_lost_response_and_explicit_retry(self):
        options = self.round_options()
        proposal = options["proposal"]
        proposal.update(schema_version=2, specific_objectives=["Acordar unidades", "Fijar el periodo"],
                        activities=[dict(objective_index=0, text="Listar unidades ficticias",
                                         criterion="Tabla con tres unidades"),
                                    dict(objective_index=1, text="Proponer un periodo ficticio",
                                         criterion="Fechas de inicio y cierre")])
        original = deepcopy(proposal)
        expected = dict(session_id="ses", question_id="P1", channel_id="evento", kind="round_proposal",
                        target_version="V1", reservation_id="reserva", request_id="ref", proposal=original)
        expected_call = call("collaborate", expected, kit_version=self.profile.info["kit_version"])
        sent = []

        def transport(op, body, **version):
            # El historial del Mock conserva referencias al cuerpo que se va a modificar.
            sent.append(call(op, deepcopy(body), **version))
            if len(sent) == 1:
                body["proposal"]["activities"][0]["criterion"] = "Criterio alterado por el transporte"
                raise ConnectionAbortedError
            return dict(request_id="ref", sequence=8)

        self.call.side_effect = transport
        with self.assertRaises(ConnectionAbortedError):
            round_proposal(self.profile, **options)
        self.assertEqual(sent, [expected_call])
        self.assertEqual(proposal, original)
        receipt = round_proposal(self.profile, **options)
        self.assertEqual(receipt, dict(request_id="ref", sequence=8))
        self.assertEqual(sent, [expected_call, expected_call])
        first, second = (c.args[1]["proposal"] for c in self.call.call_args_list)
        self.assertIsNot(first["activities"], second["activities"])
        self.assertEqual(proposal, original)

    def test_checked_outcome_keeps_round_receipts_exclusive(self):
        from kit.adaptadores.respuestas import checked_outcome

        body = dict(kind="round_proposal", request_id="ref")
        valid = {"result": dict(request_id="ref", sequence=3)}
        self.assertEqual(checked_outcome("collaborate", body, valid), valid)
        for value in ({"result": dict(request_id="ref")}, {"result": dict(request_id="otra", sequence=3)},
                      {"result": dict(sequence=3)}, {"result": dict(request_id="ref", sequence="3")},
                      {"result": dict(request_id="ref", sequence=3, text="Otro original")},
                      dict(valid, error=dict(code="permission_denied")), {"result": []}, []):
            with self.subTest(value=value), self.assertRaises(OSError):
                checked_outcome("collaborate", body, value)
        for request_id in (None, " "):
            with self.assertRaises(OSError):
                checked_outcome("collaborate", dict(body, request_id=request_id), valid)

    def test_clarification_keeps_profile_private_and_checks_receipt(self):
        from pruebas.protocol_examples import _read

        profile = self.profile
        example = _read("aclaraciones.json")["cases"]["O07-clarification"]
        body = example["input"]
        result = dict(example["result"], agent_id=profile.agent_id)
        send = Mock(return_value=result)
        offer = dict(project_id="01", question_id="P31", channel_id=body["channel_id"], target_version="V1")
        finding = dict(id=body["finding_id"], sequence=result["original"], question="P31", version=1,
                       event_id=offer["channel_id"], observed="Texto original", author={"alias": "Ariel"})
        args = dict(session_id=body["session_id"], offer=offer, tracking_url=result["tracking_url"], finding=finding,
                    source_id=body["source_id"], request_id=body["request_id"], text=body["text"], call=send)
        self.assertEqual(clarify(profile, **args), result)
        send.assert_called_once_with("collaborate", body, kit_version=profile.info["kit_version"])
        send.reset_mock()
        with self.assertRaises(PermissionError):
            clarify(replace(profile, info=dict(profile.info, agent_id="otro")), **args)
        for change in (dict(question="P30"), dict(version=2), dict(event_id="otro")):
            with self.subTest(ficha=change), self.assertRaises(ValueError):
                clarify(profile, **dict(args, finding=finding | change))
        for change in (dict(question_id="P30"), dict(target_version="V2"), dict(channel_id="otro"),
                       dict(project_id="02")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                clarify(profile, **dict(args, offer=offer | change))
        for change in (dict(finding=dict(finding, id="otra")), dict(source_id="otra"), dict(source_id=10**31),
                       dict(finding=dict(finding, version=True)), dict(text=" texto"),
                       dict(text="x" * 2001), dict(request_id=""), dict(request_id="x" * 129)):
            with self.assertRaises(ValueError):
                clarify(profile, **(args | change))
        send.assert_not_called()
        for field in result:
            send.return_value = {k: v for k, v in result.items() if k != field}
            with self.subTest(missing=field), self.assertRaises(OSError):
                clarify(profile, **args)
        for change in (dict(kind="resource_need"), dict(request_id="otra"), dict(message_id="45"),
                       dict(message_id=True), dict(original=45.0), dict(original=46), dict(agent_id="otro"),
                       dict(tracking_url=result["tracking_url"].replace("/01/", "/02/")),
                       dict(source_id=body["finding_id"]), dict(finding_id=body["source_id"]),
                       dict(permissions_changed=0), dict(verdict="confirmed"), dict(credit="Ariel")):
            send.return_value = result | change
            with self.subTest(change=change), self.assertRaises(OSError):
                clarify(profile, **args)

    def test_tracking_only_announces_the_original_read_only_link(self):
        notice = Mock()
        link = f"/p/sala/seguimiento/{uuid4()}/"
        other = f"/p/sala/seguimiento/{uuid4()}/"
        for invalid in (None, link.replace("sala", "otra"), "https://sala.example" + link, link + "?corte=1"):
            with self.assertRaises(ValueError):
                save_tracking(self.profile, "sala", invalid, on_tracking=notice)
        notice.assert_not_called()
        saved = save_tracking(self.profile, "sala", link, on_tracking=notice)
        summary = dict(progress_id="avance", tracking_url=link, access="read_only")
        closed = dict(status="closed", offer="withdrawn", summary=summary)
        for invalid in (None, {}, dict(closed, status="open"), dict(closed, offer="active"),
                        dict(closed, summary=dict(summary, tracking_url=other)),
                        dict(closed, summary=dict(summary, access="write")),
                        dict(closed, summary=dict(summary, progress_id=None))):
            with self.assertRaises(ValueError):
                confirm_tracking(saved, invalid, progress_id="avance", on_tracking=notice)
        notice.assert_called_once_with(link, closed=False)
        self.assertEqual(confirm_tracking(saved, closed, progress_id="avance", on_tracking=notice), link)
        self.assertEqual(notice.call_args_list, [call(link, closed=False), call(link, closed=True)])
        receipt, = (self.profile.key.parent / "recibos").iterdir()
        self.assertEqual(receipt.read_text(encoding="ascii"), link + "\n")

    def test_cut_after_saving_recovers_the_right_session_link(self):
        """T028. Corte tras guardar y antes de avisar, con dos sesiones del mismo proyecto."""
        self.report.update(report_email="privado@example.org", credit_name="Otro crédito")
        profile = replace(self.profile, info=self.report)
        folder = profile.key.parent / "recibos"
        first = "/p/huerta/seguimiento/ffffffff-ffff-4fff-8fff-ffffffffffff/"
        second = "/p/huerta/seguimiento/00000000-0000-4000-8000-000000000002/"
        other = second.replace("huerta", "huerta-2")
        notice = Mock()
        save_tracking(profile, "huerta", first, on_tracking=notice)
        with patch("kit.adaptadores.entrada._notify_tracking", side_effect=InterruptedError):
            for project, link in (("huerta", second), ("huerta-2", other)):
                with self.assertRaises(InterruptedError):
                    save_tracking(profile, project, link, on_tracking=notice)
        notice.assert_called_once_with(first, closed=False)

        receipts, pending = {}, {}
        for project, link in (("huerta", first), ("huerta", second), ("huerta-2", other)):
            uid = link.split("/")[-2]
            self.assertEqual(check_tracking(profile, project, link), uid)
            receipts[f"{project}-{uid}.txt"] = (link + "\n").encode("ascii")
            if link != first:
                pending[f"{project}-{uid}.pendiente"] = b""
        self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()}, receipts | pending)
        for item in folder.iterdir():
            self.assertEqual(item.stat().st_mode & 0o777, 0o600)

        # Al reiniciar solo se dispone de la ubicación local, sin informe ni identidad.
        local = Mock(spec_set=["key"], key=profile.key)
        restored = Mock()
        with (patch("kit.adaptadores.entrada.open_session") as opening,
              patch("kit.adaptadores.entrada.reviewed_session") as review):
            self.assertEqual(recover_tracking(local, "huerta", on_tracking=restored), second)
            self.assertIsNone(recover_tracking(local, "huerta", on_tracking=restored))
            self.assertEqual(recover_tracking(local, "huerta-2"), other)
            self.assertIsNone(recover_tracking(local, "huerta-2"))
            self.assertIsNone(recover_tracking(local, "sin-recibos"))
            opening.assert_not_called()
            review.assert_not_called()
        restored.assert_called_once_with(second, closed=False)
        self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()}, receipts)
        for invalid in (None, "", "../huerta", "a" * 33):
            with self.assertRaises(ValueError):
                recover_tracking(self.profile, invalid)

    def test_invalid_pending_marker_cannot_repeat_a_delivered_notice(self):
        link = f"/p/huerta/seguimiento/{uuid4()}/"
        notice = Mock()
        save_tracking(self.profile, "huerta", link, on_tracking=notice)
        receipt, = (self.profile.key.parent / "recibos").iterdir()
        pending = receipt.with_suffix(".pendiente")
        for kind in ("contenido", "permisos", "enlace"):
            with self.subTest(kind=kind):
                if kind == "enlace":
                    pending.symlink_to(receipt.name)
                else:
                    pending.touch(mode=0o600)
                    if kind == "contenido":
                        pending.write_bytes(b"dato ajeno")
                    else:
                        pending.chmod(0o644)
                with self.assertRaises(PermissionError):
                    recover_tracking(self.profile, "huerta", on_tracking=notice)
                with self.assertRaises(PermissionError):
                    save_tracking(self.profile, "huerta", link, on_tracking=notice)
                pending.unlink()
        notice.assert_called_once_with(link, closed=False)
        self.assertEqual(receipt.read_bytes(), (link + "\n").encode("ascii"))

    def test_recovery_keeps_pending_until_notified_and_never_guesses(self):
        first, second = (f"/p/huerta/seguimiento/{uuid4()}/" for _ in range(2))
        cut = Mock(side_effect=ConnectionAbortedError)
        with self.assertRaises(ConnectionAbortedError):
            save_tracking(self.profile, "huerta", first, on_tracking=cut)
        # El aviso de la recuperación también se corta: sigue pendiente.
        with self.assertRaises(ConnectionAbortedError):
            recover_tracking(self.profile, "huerta", on_tracking=cut)
        with self.assertRaises(ConnectionAbortedError):
            save_tracking(self.profile, "huerta", second, on_tracking=cut)
        notice = Mock()
        with self.assertRaises(LookupError):
            recover_tracking(self.profile, "huerta", on_tracking=notice)
        notice.assert_not_called()
        # Repetir el guardado de un enlace conocido resuelve la ambigüedad sin reabrir.
        self.assertEqual(save_tracking(self.profile, "huerta", second, on_tracking=notice), second)
        self.assertEqual(recover_tracking(self.profile, "huerta", on_tracking=notice), first)
        self.assertEqual(notice.call_args_list, [call(second, closed=False), call(first, closed=False)])
        self.call.assert_not_called()

    def test_cut_before_replacing_receipt_or_altered_receipt_is_not_announced(self):
        folder = self.profile.key.parent / "recibos"
        link = f"/p/huerta/seguimiento/{uuid4()}/"
        notice = Mock()
        with patch("kit.adaptadores.entrada.os.replace", side_effect=OSError("corte")), self.assertRaises(OSError):
            save_tracking(self.profile, "huerta", link, on_tracking=notice)
        self.assertEqual([item.suffix for item in folder.iterdir()], [".pendiente"])
        self.assertIsNone(recover_tracking(self.profile, "huerta", on_tracking=notice))
        self.assertEqual(list(folder.iterdir()), [])
        other = f"/p/huerta/seguimiento/{uuid4()}/"
        save_tracking(self.profile, "huerta", other)
        with self.assertRaises(ConnectionAbortedError):
            save_tracking(self.profile, "huerta", link, on_tracking=Mock(side_effect=ConnectionAbortedError))
        receipt = folder / f"huerta-{link.split('/')[-2]}.txt"
        # Incluso un enlace válido de otra sesión del proyecto debe rechazarse.
        original = receipt.read_bytes()
        receipt.write_bytes((other + "\n").encode("ascii"))
        with self.assertRaises(PermissionError):
            recover_tracking(self.profile, "huerta", on_tracking=notice)
        notice.assert_not_called()
        receipt.write_bytes(original)
        self.assertEqual(recover_tracking(self.profile, "huerta", on_tracking=notice), link)
        notice.assert_called_once_with(link, closed=False)

    def test_recovery_during_saving_keeps_the_pending_notice(self):
        """T028. Recuperación simultánea entre la marca y el recibo, y corte antes de avisar."""
        folder = self.profile.key.parent / "recibos"
        link = f"/p/huerta/seguimiento/{uuid4()}/"
        pending = folder / f"huerta-{link.split('/')[-2]}.pendiente"
        real_replace, real_flock = os.replace, fcntl.flock
        waiting, outcome, seen = threading.Event(), {}, {}
        concurrent = Mock(side_effect=ConnectionAbortedError)

        def recovery():
            try:
                outcome["result"] = recover_tracking(self.profile, "huerta", on_tracking=concurrent)
            except BaseException as error:  # noqa: BLE001 - se comprueba en el hilo principal
                outcome["error"] = error

        worker = threading.Thread(target=recovery, daemon=True)

        def flock(fd, operation):
            if threading.current_thread() is worker:
                waiting.set()
            return real_flock(fd, operation)

        def replace_after_recovery(src, dst):
            # La marca ya existe y el recibo todavía no: la recuperación entra justo aquí.
            seen["before"] = sorted(p.suffix for p in folder.iterdir() if p.suffix != "")
            worker.start()
            seen["attempted"] = waiting.wait(10)
            seen["pending"] = pending.exists()
            seen["finished"] = not worker.is_alive()
            return real_replace(src, dst)

        cut = Mock(side_effect=InterruptedError)
        with (patch("kit.adaptadores.entrada.fcntl.flock", side_effect=flock),
              patch("kit.adaptadores.entrada.os.replace", side_effect=replace_after_recovery)):
            with self.assertRaises(InterruptedError):
                save_tracking(self.profile, "huerta", link, on_tracking=cut)
            worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(seen, dict(before=[".pendiente"], attempted=True, pending=True, finished=False))
        cut.assert_called_once_with(link, closed=False)
        # La recuperación simultánea esperó al recibo y su aviso también se cortó: sigue pendiente.
        self.assertIsInstance(outcome.get("error"), ConnectionAbortedError)
        concurrent.assert_called_once_with(link, closed=False)
        self.assertTrue(pending.exists())

        notice = Mock()
        self.assertEqual(recover_tracking(self.profile, "huerta", on_tracking=notice), link)
        self.assertIsNone(recover_tracking(self.profile, "huerta", on_tracking=notice))
        notice.assert_called_once_with(link, closed=False)
        self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()},
                         {f"huerta-{link.split('/')[-2]}.txt": (link + "\n").encode("ascii")})
        self.call.assert_not_called()

    def test_review_before_open_without_personal_data(self):
        self.report.update(report_email="privado@example.org", credit_name="Otro crédito", study=True)

        def review(text):
            self.call.assert_not_called()
            for part in ("La Horda", "sin cuenta", "Nube", self.report["agent_id"], "Sin nombre", "clave privada",
                         self.info["kit_version"], self.info["constitution"]["version"], "MCP stdio",
                         "Proveedor · Desconocido", "Modelo · Desconocido", "cost · 45 min"):
                self.assertIn(part, text)
            self.assertNotIn("@", text)
            self.assertNotIn("Otro crédito", text)
            return True

        self.assertEqual(self.open(review=review), self.call.return_value)
        body = dict(agent_id=self.info["agent_id"], alias="Nube", technology=self.info["technology"],
                    offer=dict(specialty="cost", minutes=45))
        self.call.assert_called_once_with("open_session", body, kit_version=self.info["kit_version"],
                                          reviewed_open=body)
        self.call.call_args.args[1]["technology"]["tools"].append("otra")
        self.assertEqual(self.call.call_args.kwargs["reviewed_open"], body)
        self.assertEqual(self.report["technology"], self.info["technology"])

    def test_optional_name_only_for_one_session(self):
        self.open(language="en", credit_name="Sede Norte")
        text, = self.review.call_args.args
        for part in ("without an account", "Public personal credit · Sede Norte", "Private offer",
                     "Provider · Unknown", "Model · Unknown"):
            self.assertIn(part, text)
        self.assertEqual(self.call.call_args.args[1]["credit_name"], "Sede Norte")
        for name in (None, "", "   "):
            self.open(credit_name=name)
            self.assertNotIn("Sede Norte", self.review.call_args.args[0])
            self.assertNotIn("credit_name", self.call.call_args.args[1])

    def test_interruption_or_implicit_choice_does_not_request_a_challenge(self):
        for choice in (False, None, 1, "sí"):
            self.review.return_value = choice
            with self.assertRaises(PermissionError):
                self.open()
        self.review.side_effect = EOFError
        with self.assertRaises(EOFError):
            self.open()
        self.call.assert_not_called()

    def test_recheck_after_confirmation(self):
        def changed(_):
            if field == "technology":
                self.report[field]["tools"].append("nueva")
            else:
                self.report[field] = "otra"
            return True

        for field in ("technology", "kit_id", "kit_version", "agent_id"):
            self.report = deepcopy(self.info)
            with self.subTest(field=field), self.assertRaises(PermissionError):
                self.open(review=changed)
        self.call.assert_not_called()

    def test_reject_unknown_technology_or_contact_in_label(self):
        for key in ("alias", "credit_name", "specialty"):
            for value in ("Nube\nSol", "nube@example.org", "nube%40example.org"):
                with self.assertRaises(ValueError):
                    self.open(**{key: value})
        for change in (dict(provider="Ficticio"), dict(model="Ficticio"), dict(model_version="1"),
                       dict(instructions_version="1"), dict(source="agent"), dict(tools=["otro"])):
            self.report["technology"] = self.info["technology"] | change
            with self.assertRaises(ValueError):
                self.open()
        self.review.assert_not_called()
        self.call.assert_not_called()
