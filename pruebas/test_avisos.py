"""T030. Avisos duplicados y huecos con los ejemplos del contrato T019."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from kit.nucleo import avisos, identidad, instalar
from kit.nucleo.avisos import Notices
from kit.nucleo.envios import DeliveryScope
from kit.nucleo.limites import Amount, Environment, Grant, Session
from pruebas.protocol_examples import DOCS


class NoticesTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2030, 1, 1, tzinfo=UTC)
        self.grant = Grant(mode="one_off", selection="autonomous", authorized=True,
                           starts_at=self.now, ends_at=self.now + timedelta(hours=1),
                           tasks=frozenset({"cost"}), token_limit=12000, save=Amount(1000),
                           save_time=timedelta(minutes=3))
        self.env = Environment(frozenset({"one_off", "duration_limit", "hard_token_cap"}))
        self.session = Session(self.grant, lambda: self.now)
        self.assertTrue(self.session.start(self.env, trigger="person").allowed)
        self.stream = Notices("cost", cursor=41)

    def accept(self, batch):
        return self.stream.receive(batch, session=self.session, env=self.env)

    def test_catalog(self):
        catalog = json.loads((DOCS / "reservas.json").read_bytes())
        for example in catalog["news"]:
            with self.subTest(state=example["state"]):
                self.stream = Notices("cost", cursor=catalog["given"]["cursor"])
                if example["state"] == "paused":
                    self.session.pause()
                elif example["state"] == "outside_schedule":
                    self.session.resume(authorized=True)
                    self.now += timedelta(hours=2)
                result = self.accept(example["received"])
                self.assertEqual(result, {key: example.get(key) for key in ("applied", "cursor", "missing")})
        self.assertEqual(self.session.used, Amount())

    def test_resume_after_gap_and_repeated_batches(self):
        self.assertEqual(self.accept([47, 44, 44])["missing"], [42, 43])
        self.assertEqual(self.accept([])["missing"], [42, 43])
        self.assertEqual(self.accept([43])["missing"], [42, 42])
        self.assertEqual(self.accept([42])["applied"], [42, 43, 44])
        self.assertEqual(self.accept([43, 46])["missing"], [45, 45])
        self.assertEqual(self.accept([45]), dict(cursor=47, applied=[45, 46, 47], missing=None))
        with self.assertRaises(ValueError):
            self.accept([48, False])
        self.assertEqual(self.stream.cursor, 47)

    def test_invalid_positions_leave_stream_unchanged(self):
        for task, cursor in (("", 0), (" ", 0), (None, 0), ("cost", -1), ("cost", True),
                             ("cost", 2**63), ("cost", 1.0)):
            with self.subTest(task=task, cursor=cursor), self.assertRaises(ValueError):
                Notices(task, cursor=cursor)
        self.assertEqual(self.accept([44])["missing"], [42, 43])
        for batch in ([0], [2**63], [-1], [42.0], (42,), [True], None, [42, "43"]):
            with self.subTest(batch=batch):
                with self.assertRaises(ValueError):
                    self.accept(batch)
                self.assertEqual((self.stream.cursor, self.stream.waiting), (41, {44}))
        self.assertEqual(self.accept([2**63 - 1, 42])["missing"], [43, 43])
        self.assertEqual(self.stream.waiting, {44, 2**63 - 1})

    def test_refused_batch_is_not_kept_for_later(self):
        self.session.pause()
        self.assertEqual(self.accept([42, 43]), dict(cursor=41, applied=[], missing=None))
        self.session.resume(authorized=True)
        self.assertEqual(self.accept([43]), dict(cursor=41, applied=[], missing=[42, 42]))
        self.assertEqual(self.accept([42])["applied"], [42, 43])
        self.assertEqual(self.session.used, Amount())

    def test_notice_cannot_start_reopen_or_spend(self):
        self.session = Session(self.grant, lambda: self.now)
        self.assertEqual(self.accept([42])["cursor"], 41)
        self.assertTrue(self.session.start(self.env, trigger="person").allowed)
        self.assertTrue(self.session.take(self.env, "cost", Amount(11000)).allowed)
        self.assertEqual(self.accept([42])["cursor"], 41)
        self.assertEqual(self.session.used, Amount(11000))
        self.session = Session(self.grant, lambda: self.now)
        self.assertTrue(self.session.start(self.env, trigger="person").allowed)
        self.now += timedelta(minutes=57)
        self.assertEqual(self.accept([42])["cursor"], 41)
        self.assertEqual(self.session.check(self.env, "cost").reason, "time_limit")


class RejoinTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2030, 1, 1, tzinfo=UTC)
        self.grant = Grant(mode="one_off", selection="manual", authorized=True,
                           starts_at=self.now, ends_at=self.now + timedelta(hours=1),
                           tasks=frozenset({"cost"}), save_time=timedelta(minutes=2))
        self.env = Environment(frozenset({"one_off", "duration_limit"}))
        self.session = Session(self.grant, lambda: self.now)
        self.assertTrue(self.session.start(self.env, trigger="person").allowed)
        self.session.select("cost")
        self.root = Path(self.enterContext(TemporaryDirectory()))
        key = self.root / "identidad"
        self.profile = instalar.LocalProfile({}, key, identidad.keypair(key))
        self.scope = DeliveryScope(self.profile.agent_id, "proyecto", "P1", "cost")
        self.brief = dict(task_id="cost", task_version="t1", question_id="P1", status="reserved",
                          project_id=self.scope.project_id, agent_id=self.scope.agent_id)

    def visit(self, fetch, refresh=None, **options):
        access = dict(scope=self.scope, session=self.session, env=self.env)
        return avisos.rejoin(self.profile, **(access | options), fetch=fetch,
                             refresh=refresh or (lambda: self.brief))

    def test_unrecognized_details_cannot_advance_or_reopen(self):
        # El contrato de reingreso solo admite posiciones para este ámbito.
        stream = Notices("cost")
        self.visit(lambda scope, **kw: dict(scope=scope, received=[1]))
        path, = (self.root / "avisos").iterdir()
        before = path.read_bytes()
        batch = [dict(position=2, kind="source_withdrawn", source_id="ficticia"),
                 dict(position=3, kind="human_required", reason="Comprobar la cita")]
        for item in batch:
            with self.assertRaises(ValueError):
                self.visit(lambda scope, **kw: dict(scope=scope, received=[item]), self.fail)
        self.now = self.grant.ends_at
        for item in batch:
            self.assertEqual(stream.receive([item], session=self.session, env=self.env),
                             dict(cursor=0, applied=[], missing=None))
            fetch = Mock(return_value=dict(scope=self.scope, received=[item]))
            with self.assertRaises(PermissionError):
                self.visit(fetch, self.fail)
            fetch.assert_not_called()
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.session.used, Amount())
        self.assertFalse(self.session.permits(self.env, "cost", "reserve_task"))

    def test_reopen_and_fill_only_the_first_gap(self):
        requests = []
        pages = iter([[1, 1, 7, 4, 4], [], [3, 4, 2, 2], [6, 5], [7, 7]])

        def fetch(scope, *, after, through):
            requests.append((after, through))
            return dict(scope=scope, received=next(pages))

        first = self.visit(fetch, self.fail)
        self.assertEqual(first, dict(cursor=1, applied=[1], missing=[2, 3], brief=None))
        self.assertEqual(self.visit(fetch, self.fail), dict(first, applied=[]))
        self.assertEqual(self.visit(fetch, self.fail),
                         dict(cursor=4, applied=[2, 3, 4], missing=[5, 6], brief=None))
        self.assertEqual(self.visit(fetch), dict(cursor=7, applied=[5, 6, 7], missing=None, brief=self.brief))
        self.assertEqual(self.visit(fetch), dict(cursor=7, applied=[], missing=None, brief=self.brief))
        self.assertEqual(requests, [(0, None), (1, 3), (1, 3), (4, 6), (7, None)])
        self.assertEqual(self.session.used, Amount())

    def test_expiry_during_read_does_not_acknowledge_or_restart(self):
        self.visit(lambda scope, **kw: dict(scope=scope, received=[1, 4]), self.fail)
        path, = (self.root / "avisos").iterdir()
        before = path.read_bytes()

        def delayed(scope, *, after, through):
            self.assertEqual((after, through), (1, 3))
            self.now = self.grant.ends_at
            return dict(scope=scope, received=[3, 2])

        with self.assertRaises(PermissionError):
            self.visit(delayed, self.fail)
        self.session.resume(authorized=True)
        with self.assertRaises(PermissionError):
            self.visit(self.fail, self.fail)
        self.assertEqual(self.session.stop_reason, "time_limit")
        self.assertFalse(self.session.permits(self.env, "cost", "reserve_task"))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.session.used, Amount())
        # Otra ventana con autorización explícita completa el hueco pendiente.
        grant = replace(self.grant, starts_at=self.now, ends_at=self.now + timedelta(hours=1))
        renewed = Session(grant, lambda: self.now)
        self.assertTrue(renewed.start(self.env, trigger="person").allowed)
        renewed.select("cost")
        batch = Mock(return_value=dict(scope=self.scope, received=[3, 2]))
        result = self.visit(batch, session=renewed)
        self.assertEqual(result, dict(cursor=4, applied=[2, 3, 4], missing=None, brief=self.brief))
        self.assertEqual((self.session.used, renewed.used), (Amount(), Amount()))
        batch.assert_called_once_with(self.scope, after=1, through=3)

    def test_overlapping_reads_cannot_retreat_or_repeat_the_cursor(self):
        def slow(scope, **kw):
            first = self.visit(lambda scope, **kw: dict(scope=scope, received=[1, 2]))
            self.assertEqual(first["applied"], [1, 2])
            return dict(scope=scope, received=[1])

        with self.assertRaisesRegex(ValueError, "cursor cambió"):
            self.visit(slow)
        self.assertEqual(self.visit(lambda scope, **kw: dict(scope=scope, received=[2, 3]))["applied"], [3])

    def test_private_state_cannot_skip_a_gap_or_restore_an_authorization(self):
        self.visit(lambda scope, **kw: dict(scope=scope, received=[1, 4]), self.fail)
        path, = (self.root / "avisos").iterdir()
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        data = json.loads(path.read_bytes())
        self.assertEqual(set(data), {"scope", "cursor", "waiting"})
        with self.assertRaises(ValueError):
            self.visit(lambda scope, **kw: dict(scope=scope, received=[2, 3, 5]), self.fail)
        self.assertEqual(data, json.loads(path.read_bytes()))
        for invalid in (dict(cursor=True), dict(waiting=[2]), dict(waiting=[4, 4]),
                        dict(scope=dict(data["scope"], question_id="P2")), dict(authorized=True)):
            path.write_bytes(instalar.encode(data | invalid))
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.visit(self.fail, self.fail)

    def test_no_read_while_inactive_paused_or_closing(self):
        fetch = Mock()
        with self.assertRaises(PermissionError):
            self.visit(fetch, session=Session(self.grant, lambda: self.now))
        self.session.pause()
        with self.assertRaises(PermissionError):
            self.visit(fetch)
        self.session.resume(authorized=True)
        self.now = self.grant.ends_at - self.grant.save_time
        with self.assertRaises(PermissionError):
            self.visit(fetch)
        fetch.assert_not_called()
        self.assertTrue(self.session.permits(self.env, "cost", "get_outcome"))
        self.assertFalse((self.root / "avisos").exists())

    def test_failed_or_foreign_reply_keeps_last_position(self):
        other = replace(self.scope, project_id="otro")
        with self.assertRaises(PermissionError):
            self.visit(self.fail, scope=replace(self.scope, agent_id="ajeno"))
        with self.assertRaises(PermissionError):
            self.visit(self.fail, scope=replace(self.scope, task_id="otra"))
        with self.assertRaises(ValueError):
            self.visit(lambda scope, **kw: dict(scope=other, received=[1]), self.fail)
        with self.assertRaises(ValueError):
            self.visit(lambda scope, **kw: dict(scope=scope, received=[1, True]), self.fail)

        def fetch(scope, *, after, through):
            self.assertEqual((after, through), (0, None))
            return dict(scope=scope, received=[1])

        with self.assertRaises(ConnectionError):
            self.visit(fetch, Mock(side_effect=ConnectionError))
        for change in (dict(question_id="P2"), dict(project_id="otro"), dict(task_version=True),
                       dict(agent_id="otro"), dict(project_id=None)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.visit(fetch, lambda: dict(self.brief, **change))
        with patch("os.replace", side_effect=OSError), self.assertRaises(OSError):
            self.visit(fetch)
        self.assertEqual(self.visit(fetch)["applied"], [1])
        with self.assertRaises(ValueError):
            self.visit(fetch, scope=other)
        result = self.visit(fetch, lambda: dict(self.brief, project_id=other.project_id), scope=other)
        self.assertEqual(result["applied"], [1])

    def test_remembered_assignment_scope_keeps_cursor_and_authorization_apart(self):
        info = dict(package_sha256="a" * 64, kit_version="0.4.0", agent_id=self.profile.agent_id)
        profile = replace(self.profile, info=info)
        reference = dict(installation="a" * 64, kit_version="0.4.0", project_id="proyecto",
                         event_id="evento", question_id="P1", task_id="cost", task_version="t1")
        scope = avisos.assignment_scope(profile, reference)
        self.assertEqual(scope, self.scope)
        for change in (dict(installation="b" * 64), dict(kit_version="0.5.0")):
            with self.subTest(change=change), self.assertRaises(PermissionError):
                avisos.assignment_scope(profile, reference | change)
        for change in (dict(cursor=3), dict(waiting=[2]), dict(authorized=True), dict(receipt_id="rcp-1"),
                       dict(task_id=" "), dict(project_id=None), dict(installation="corta")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                avisos.assignment_scope(profile, reference | change)
        with self.assertRaises(ValueError):
            avisos.assignment_scope(profile, {k: v for k, v in reference.items() if k != "event_id"})
        for invalid in (self.profile, replace(profile, info=dict(info, agent_id="otro"))):
            with self.assertRaises(PermissionError):
                avisos.assignment_scope(invalid, reference)
        self.assertFalse((self.root / "avisos").exists())
        self.profile = profile
        self.session.pause()
        with self.assertRaises(PermissionError):
            self.visit(self.fail, self.fail, scope=scope)
        self.assertFalse((self.root / "avisos").exists())
        self.session.resume(authorized=True)
        result = self.visit(lambda scope, **kw: dict(scope=scope, received=[1]), scope=scope)
        self.assertEqual(result, dict(cursor=1, applied=[1], missing=None, brief=self.brief))
        self.assertEqual(self.session.used, Amount())

    def combined(self, transports, refresh):
        return avisos.pending_action(self.profile, scope=self.scope, session=self.session, env=self.env,
                                     transports=transports, refresh=refresh)

    def test_equivalent_notices_request_one_current_action(self):
        mcp = Mock(return_value=dict(scope=self.scope, received=[1, 2]))
        rest = Mock(return_value=dict(scope=self.scope, received=[2, 1]))
        refresh = Mock(return_value=self.brief)
        expected = dict(cursor=2, missing=None, action=self.brief)
        self.assertEqual(self.combined(dict(mcp=mcp, rest=rest), refresh), expected)
        refresh.assert_called_once_with()
        for read in (mcp, rest):
            read.assert_called_once_with(self.scope, after=0, through=None)
        # Un aviso antiguo por el segundo transporte no puede retrasar el corte.
        rest.return_value["received"] = [3, 4]
        refresh.return_value = dict(self.brief, task_version="t2")
        self.assertEqual(self.combined(dict(rest=rest, mcp=mcp), refresh),
                         dict(expected, cursor=4, action=refresh.return_value))
        self.assertEqual(refresh.call_count, 2)
        self.assertEqual(len(list((self.root / "avisos").iterdir())), 1)
        self.assertEqual(self.session.used, Amount())

    def test_equivalent_notices_keep_one_cut_in_both_orders(self):
        mcp = Mock(return_value=dict(scope=self.scope, received=[1, 2]))
        rest = Mock(return_value=dict(scope=self.scope, received=[2, 1]))
        for readers, after in ((dict(mcp=mcp, rest=rest), 0), (dict(rest=rest, mcp=mcp), 2)):
            with self.subTest(order=list(readers)):
                brief = dict(self.brief, status="released") if after else self.brief
                refresh = Mock(return_value=brief)
                self.assertEqual(self.combined(readers, refresh), dict(cursor=2, missing=None, action=brief))
                refresh.assert_called_once_with()
                for read in readers.values():
                    read.assert_called_with(self.scope, after=after, through=None)
                path, = (self.root / "avisos").iterdir()
                self.assertEqual(json.loads(path.read_bytes())["cursor"], 2)

        # El segundo transporte repite el corte anterior mientras falta una posición.
        mcp.return_value["received"] = [3, 5]
        self.assertEqual(self.combined(dict(mcp=mcp, rest=rest), self.fail),
                         dict(cursor=3, missing=[4, 4], action=None))
        saved = json.loads(path.read_bytes())
        self.assertEqual((saved["cursor"], saved["waiting"]), (3, [5]))
        self.assertEqual(self.session.used, Amount())

    def test_combined_gap_requires_same_scope_even_without_brief(self):
        mcp = Mock(return_value=dict(scope=self.scope, received=[1]))
        other = replace(self.scope, project_id="otro")
        rest = Mock(return_value=dict(scope=other, received=[1, 2, 4]))
        for readers in ({}, {"smtp": rest}, dict(mcp=mcp, rest=rest), dict(rest=rest, mcp=mcp)):
            with self.subTest(readers=list(readers)), self.assertRaises(ValueError):
                self.combined(readers, self.fail)
        self.assertEqual(list((self.root / "avisos").iterdir()), [])
        rest.return_value["scope"] = self.scope
        self.assertEqual(self.combined(dict(mcp=mcp, rest=rest), self.fail),
                         dict(cursor=2, missing=[3, 3], action=None))
        mcp.return_value["received"] = [3]
        rest.return_value["received"] = []
        self.assertEqual(self.combined(dict(rest=rest, mcp=mcp), lambda: self.brief),
                         dict(cursor=4, missing=None, action=self.brief))
        for read in (mcp, rest):
            read.assert_called_with(self.scope, after=2, through=3)

    def resume(self, reference, transports, refresh, *, recalled=None, include_notices=False):
        info = dict(package_sha256="a" * 64, kit_version="0.5.0", agent_id=self.profile.agent_id)
        profile = replace(self.profile, info=info)
        with (patch.object(instalar, "restore_assignment", return_value=reference) as restore,
              patch.object(instalar, "_current_assignment") as current):
            current.return_value.__enter__.return_value = reference if recalled is None else recalled
            result = avisos.resume_assignment(profile, self.root, project_id="proyecto",
                                              session=self.session, env=self.env,
                                              transports=transports, refresh=refresh, include_notices=include_notices)
        restore.assert_called_once_with(self.root, profile, project_id="proyecto",
                                        event_id=None, task_version=None)
        return result

    def test_restored_reference_survives_a_session_that_cannot_work(self):
        reference = dict(installation="a" * 64, kit_version="0.5.0", project_id="proyecto",
                         event_id="evento", question_id="P1", task_id="cost", task_version="t1")
        idle = dict(reference=reference, cursor=None, missing=None, action=None, current=None)
        self.assertIsNone(self.resume(None, dict(mcp=self.fail), self.fail))
        self.session.pause()
        self.assertEqual(self.resume(reference, dict(mcp=self.fail), self.fail), idle)
        self.assertFalse((self.root / "avisos").exists())
        with self.assertRaises(ValueError), patch.object(instalar, "restore_assignment") as restore:
            avisos.resume_assignment(self.profile, self.root, project_id="proyecto", session=None,
                                     env=self.env, transports=dict(mcp=self.fail), refresh=self.fail)
        restore.assert_not_called()
        self.session.resume(authorized=True)

        def expire(scope, **options):
            self.now = self.grant.ends_at
            return dict(scope=scope, received=[1])

        self.assertEqual(self.resume(reference, dict(rest=expire), self.fail), idle)
        self.assertEqual(list((self.root / "avisos").iterdir()), [])
        self.assertEqual(self.session.used, Amount())

    def test_next_action_revalidates_destination_and_version(self):
        reference = dict(installation="a" * 64, kit_version="0.5.0", project_id="proyecto",
                         event_id="evento", question_id="P1", task_id="cost", task_version="t1")
        read = Mock(return_value=dict(scope=self.scope, received=[1]))
        result = self.resume(reference, dict(mcp=read), lambda: self.brief)
        self.assertEqual(result, dict(reference=reference, cursor=1, missing=None, action=self.brief, current=True))
        read.assert_called_once_with(self.scope, after=0, through=None)
        newer = dict(self.brief, task_version="t2")
        self.assertIs(self.resume(reference, dict(mcp=read), lambda: newer)["current"], False)
        path, = (self.root / "avisos").iterdir()
        before = path.read_bytes()
        for batch in ([2], [2, 4]):
            read.return_value = dict(scope=self.scope, received=batch)
            with self.assertRaisesRegex(ValueError, "destino cambió"):
                self.resume(reference, dict(mcp=read), lambda: self.brief,
                            recalled=dict(reference, task_id="otra"))
            self.assertEqual(path.read_bytes(), before)
        read.return_value = dict(scope=self.scope, received=[2])
        with self.assertRaises(ValueError):
            self.resume(reference, dict(mcp=read), lambda: dict(self.brief, question_id="P2"))
        for field in ("event_id", "channel_id"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "evento"):
                self.resume(reference, dict(mcp=read), lambda: dict(self.brief, **{field: "otro"}))
            self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.session.used, Amount())

    def test_combined_notices_do_not_commit_after_expiry(self):
        def expire(scope, **options):
            self.now = self.grant.ends_at
            return dict(scope=scope, received=[1])

        with self.assertRaises(PermissionError):
            self.combined(dict(rest=expire, mcp=self.fail), self.fail)
        self.assertEqual(list((self.root / "avisos").iterdir()), [])

    def notices(self, positions, brief, *, route="rest", session=None):
        def fetch(scope, **options):
            return dict(scope=scope, received=positions)

        return avisos.pending_notices(self.profile, scope=self.scope, session=session or self.session,
                                      env=self.env, transports={route: fetch}, refresh=lambda: brief)

    def test_local_notice_once_per_position_across_transports(self):
        events = []
        for cursor, status in enumerate(("reserved", "available", "reserved", "available"), 1):
            state = dict(self.brief, status=status, review="open")
            route = "rest" if cursor % 2 else "mcp"
            result = self.notices([cursor, cursor], state, route=route)
            self.assertEqual((result["cursor"], result["action"]), (cursor, state))
            if cursor == 1:
                self.assertEqual(result["notices"], [])
            else:
                notice, = result["notices"]
                self.assertEqual(notice, dict(event=notice["event"], kind="phase_changed", task_id="cost",
                                              cursor=cursor, task_version="t1", phase=status, review_pending=False))
                self.assertRegex(notice["event"], "^[0-9a-f]{64}$")
                events.append(notice["event"])
            for reader in ("rest", "mcp"):
                self.assertEqual(self.notices([cursor], state, route=reader)["notices"], [])
        self.assertEqual(len(set(events)), 3)
        path, = (self.root / "novedades").iterdir()
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        saved = path.read_bytes()
        self.assertEqual(self.notices([4], self.brief)["notices"], [])
        self.assertEqual(path.read_bytes(), saved)
        review = dict(state, review="pending")
        first, = self.notices([5], review)["notices"]
        self.assertEqual(first["kind"], "review_pending")
        self.assertEqual(self.notices([6], review)["notices"], [])
        newer = dict(review, task_version="t2")
        changes = self.notices([7], newer)["notices"]
        self.assertEqual([n["kind"] for n in changes], ["review_pending", "new_version"])
        self.assertEqual(len({first["event"], *(n["event"] for n in changes)}), 3)
        self.assertEqual(self.notices([7], newer, route="mcp")["notices"], [])
        self.assertEqual(self.session.used, Amount())

    def test_notices_keep_cut_across_expiration_and_authorized_return(self):
        review = dict(self.brief, review="pending")
        self.assertEqual(self.notices([1], review)["notices"][0]["kind"], "review_pending")
        cut, = (self.root / "novedades").iterdir()
        cursor, = (self.root / "avisos").iterdir()
        before = cut.read_bytes(), cursor.read_bytes()
        idle = dict(cursor=None, missing=None, action=None, notices=[])

        def expire():
            self.now = self.grant.ends_at
            return dict(review, status="available")

        reader = Mock(return_value=dict(scope=self.scope, received=[2]))
        options = dict(scope=self.scope, session=self.session, env=self.env, transports=dict(rest=reader))
        self.assertEqual(avisos.pending_notices(self.profile, **options, refresh=expire), idle)
        self.session.resume(authorized=True)
        self.assertEqual(avisos.pending_notices(self.profile, **options, refresh=self.fail), idle)
        reader.assert_called_once()
        self.assertEqual(self.session.stop_reason, "time_limit")
        self.assertEqual((cut.read_bytes(), cursor.read_bytes()), before)
        grant = replace(self.grant, starts_at=self.now, ends_at=self.now + timedelta(hours=1))
        renewed = Session(grant, lambda: self.now)
        self.assertTrue(renewed.start(self.env, trigger="person").allowed)
        renewed.select("cost")
        state = dict(review, status="available")
        result = self.notices([2], state, session=renewed)
        self.assertEqual([n["kind"] for n in result["notices"]], ["phase_changed"])
        self.assertEqual(self.notices([2], state, session=renewed)["notices"], [])
        self.assertEqual((self.session.used, renewed.used), (Amount(), Amount()))

    def test_gap_or_invalid_notice_does_not_replace_last_cut(self):
        self.assertEqual(self.notices([1, 3], None), dict(cursor=1, missing=[2, 2], action=None, notices=[]))
        self.assertFalse((self.root / "novedades").exists())
        self.assertEqual(self.notices([2], self.brief)["notices"], [])
        cut, = (self.root / "novedades").iterdir()
        cursor, = (self.root / "avisos").iterdir()
        before = cursor.read_bytes()
        saved = json.loads(cut.read_bytes())
        self.assertEqual(saved["cursor"], 3)
        for bad in (dict(review=True), dict(review_pending=True), dict(status=" "), dict(agent_id="otro")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.notices([4], dict(self.brief, **bad))
            self.assertEqual(json.loads(cut.read_bytes()), saved)
            self.assertEqual(cursor.read_bytes(), before)
        for invalid in (None, saved | dict(cursor=True), saved | dict(authorized=True),
                        saved | dict(review_pending=None), saved | dict(scope=dict(saved["scope"], question_id="P2"))):
            instalar.write_private_json(cut, invalid)
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.notices([4], self.brief)
            self.assertEqual(cursor.read_bytes(), before)

    def test_notices_require_the_same_assignment_at_confirmation(self):
        reference = dict(installation="a" * 64, kit_version="0.5.0", project_id="proyecto",
                         event_id="evento", question_id="P1", task_id="cost", task_version="t1")
        read = Mock(return_value=dict(scope=self.scope, received=[1]))
        options = dict(include_notices=True)
        result = self.resume(reference, dict(mcp=read), lambda: self.brief, **options)
        self.assertEqual(result["notices"], [])
        path, = (self.root / "novedades").iterdir()
        before = path.read_bytes()
        read.return_value = dict(scope=self.scope, received=[2])
        newer = dict(self.brief, task_version="t2")
        with self.assertRaisesRegex(ValueError, "destino cambió"):
            self.resume(reference, dict(rest=read), lambda: newer, recalled=dict(reference, event_id="otro"), **options)
        self.assertEqual(path.read_bytes(), before)
        result = self.resume(reference, dict(rest=read), lambda: newer, **options)
        self.assertFalse(result["current"])
        self.assertEqual([n["kind"] for n in result["notices"]], ["new_version"])

    def test_repeated_and_unordered_notices_with_a_changed_assignment(self):
        reference = dict(installation="a" * 64, kit_version="0.5.0", project_id="proyecto",
                         event_id="evento", question_id="P1", task_id="cost", task_version="t1")
        newer = dict(self.brief, task_version="t2")
        rest = Mock(return_value=dict(scope=self.scope, received=[1, 1]))
        mcp = Mock(return_value=dict(scope=self.scope, received=[1]))
        readers = dict(rest=rest, mcp=mcp)
        options = dict(include_notices=True)
        self.assertEqual(self.resume(reference, readers, lambda: self.brief, **options),
                         dict(reference=reference, cursor=1, missing=None, action=self.brief,
                              current=True, notices=[]))
        rest.return_value = dict(scope=self.scope, received=[2, 2, 5])
        mcp.return_value = dict(scope=self.scope, received=[5, 2])
        self.assertEqual(self.resume(reference, readers, self.fail, **options),
                         dict(reference=reference, cursor=2, missing=[3, 4], action=None,
                              current=None, notices=[]))
        path, = (self.root / "avisos").iterdir()
        cut, = (self.root / "novedades").iterdir()
        saved = path.read_bytes(), cut.read_bytes()
        rest.return_value = dict(scope=self.scope, received=[4, 3, 3])
        mcp.return_value = dict(scope=self.scope, received=[3, 4])
        with self.assertRaisesRegex(ValueError, "destino cambió"):
            self.resume(reference, readers, lambda: newer, recalled=dict(reference, event_id="otro"), **options)
        # El hueco rellenado durante la lectura no se da por leído ni se anuncia.
        self.assertEqual((path.read_bytes(), cut.read_bytes()), saved)
        for read in (rest, mcp):
            read.assert_called_with(self.scope, after=2, through=4)
        # Un aviso posterior al tramo pedido, entregado fuera de orden, se rechaza entero.
        mcp.return_value = dict(scope=self.scope, received=[6, 3])
        with self.assertRaisesRegex(ValueError, "excede"):
            self.resume(reference, readers, self.fail, **options)
        self.assertEqual((path.read_bytes(), cut.read_bytes()), saved)
        mcp.return_value = dict(scope=self.scope, received=[3, 4])
        result = self.resume(reference, readers, lambda: newer, **options)
        self.assertEqual((result["cursor"], result["missing"], result["action"], result["current"]),
                         (5, None, newer, False))
        notice, = result["notices"]
        self.assertEqual((notice["kind"], notice["cursor"], notice["task_version"]),
                         ("new_version", 5, "t2"))
        self.assertEqual(self.resume(reference, readers, lambda: newer, **options),
                         dict(reference=reference, cursor=5, missing=None, action=newer,
                              current=False, notices=[]))
        rest.assert_called_with(self.scope, after=5, through=None)
        state = json.loads(path.read_bytes())
        self.assertEqual((state["cursor"], state["waiting"]), (5, []))
        self.assertEqual(self.session.used, Amount())
