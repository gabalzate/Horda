"""T021. Instalación automática y recuperación antes y después del comprobante."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import fcntl
import os
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

from kit import ensayo
from kit.nucleo import avisos, limites
from kit.nucleo.envios import DeliveryScope, Outbox, OutcomeQuery, delivery_digest
from kit.nucleo import instalar as kit
from pruebas.protocol_examples import examples


URL = kit.BASE + "manual"
CATALOG = kit.BASE + "catalogo.json"


def release(version, *, broken=False):
    files = ensayo.artifacts()
    catalog = json.loads(files[CATALOG])
    profile = kit.select_kit(catalog, kit.PROFILE)
    original = profile["kit_version"]
    bundle = json.loads(files.pop(profile["package_url"]))
    profile["package_url"] = profile["package_url"].replace(original, version)
    profile["kit_version"] = version
    profile["capabilities"]["gpu"] = "declared"
    bundle["profile"] = profile
    if broken:
        bundle["files"]["consola.py"] = "raise SystemExit(1)\n"
    files[profile["package_url"]] = kit.encode(bundle)
    files[CATALOG] = kit.encode(catalog)
    manual = files[URL].decode()
    for key in ("kit_version", "package_url", "gpu"):
        row = next(line for line in manual.splitlines() if line.startswith(f"| {key} |"))
        value = "declared" if key == "gpu" else profile[key]
        manual = manual.replace(row, row.rsplit(" | ", 1)[0] + f" | {value} |")
    files[URL] = manual.encode()
    return files


class AutomaticUpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.root = self.work / "cliente"
        self.current = self.root / "programa/vigente"
        self.resources, self.trust = ensayo.publish(self.work, ensayo.artifacts())
        self.initial = self.open_manual()
        self.agent = self.root / "agentes/agente-01"
        self.key = self.agent / "identidad/agente.pem"
        self.data = {
            "preferencias": {"resources": ["cpu"], "allow_study": False, "public_credit": None},
            "limites": {"tokens": 30000, "minutes": 60},
            "sesion": {"paused": True, "cursor": 41, "recurring": False, "schedule": ["20:00", "21:00"]},
            "saldo": {"available": 5000, "pending": 5000},
            "pendientes": {"delivery_id": "dlv_1", "content": "R18", "target_version": "V3",
                           "tokens": 18500, "receipt": None},
        }
        for name, data in self.data.items():
            (self.agent / name).write_bytes(kit.encode(data))
        self.inodes = {p: p.stat().st_ino for p in self.agent.rglob("*")}

    def open_manual(self):
        return kit.install(self.resources, URL, self.trust, self.root)

    def preserved(self, result):
        self.assertEqual(result["agent_id"], self.initial["agent_id"])
        self.assertEqual(self.current.read_text().strip(), result["package_sha256"])
        self.assertFalse(result["offered_resources"])
        self.assertFalse(result["study"])
        self.assertEqual(self.inodes, {p: p.stat().st_ino for p in self.agent.rglob("*")})
        for name, data in self.data.items():
            self.assertEqual(json.loads((self.agent / name).read_bytes()), data)

    def test_update_and_recover_on_startup_failure(self):
        ensayo.publish(self.work, release("0.5.0"))
        updated = self.open_manual()
        self.assertEqual(updated["kit_version"], "0.5.0")
        self.assertFalse(updated["recovered"])
        self.assertNotEqual(updated["package_sha256"], self.initial["package_sha256"])
        self.preserved(updated)
        ensayo.publish(self.work, release("0.6.0", broken=True))
        previous_pointer = self.current.stat().st_ino
        restored = self.open_manual()
        self.assertEqual(restored, updated | {"recovered": True})
        self.assertEqual(previous_pointer, self.current.stat().st_ino)
        self.preserved(restored)
        ensayo.publish(self.work, release("0.6.1"))
        again = self.open_manual()
        self.assertEqual(again["kit_version"], "0.6.1")
        self.preserved(again)

    def test_update_keeps_received_delivery_awaiting_ack(self):
        """La sesión nueva encuentra el comprobante del titular sin volver a entregar."""
        case = next(item for item in examples() if item.id == "O09-first")
        body = case.envelope["input"]
        agent = self.initial["agent_id"]
        receipt = dict(case.expected["result"], agent_id=agent, delivery_sha256=delivery_digest(body))
        path = self.agent / "entregas.sqlite"
        box = Outbox.create(path)
        uid = box.stage(agent_id=agent, delivery=body)
        owner = dict(agent_id=agent, session_id=body["session_id"], delivery_id=uid)
        original = box.reference(**owner)
        sent = []

        def dispatch(op, data):
            sent.append((op, data))
            return receipt

        self.assertEqual(box.deliver(**owner, authorized=lambda op: op == "submit_delivery",
                                     register=lambda ref: self.assertEqual(ref, original), dispatch=dispatch), receipt)
        self.inodes[path] = path.stat().st_ino
        saved = path.read_bytes()

        def check_receipt(result):
            self.preserved(result)
            self.assertEqual(path.read_bytes(), saved)
            reopened = Outbox(path)
            access = dict(scope=original.scope, session_id="nueva", authorized=lambda op: op == "get_outcome")
            query = OutcomeQuery.find([reopened], **access, include_saved=True)
            self.assertTrue(query.saved)
            self.assertEqual(query.attempt, original)
            self.assertEqual(reopened.local_receipt(scope=original.scope, session_id=original.session_id,
                                                    delivery_id=uid), receipt)
            with self.assertRaisesRegex(ValueError, "ya tiene comprobante"):
                query.recover(authorized=access["authorized"], dispatch=self.fail)
            self.assertEqual(reopened.deliver(**owner, authorized=self.fail, register=self.fail,
                                              dispatch=self.fail), receipt)
            self.assertEqual(reopened.awaiting_ack(**access), [uid])
            self.assertEqual(path.read_bytes(), saved)

        selected = kit.open_profile(self.resources, URL, self.trust, self.root, kit.DEFAULT_AGENT,
                                    expected_agent_id=agent)
        choice = kit.remember_assignment(self.root, selected, project_id=original.scope.project_id,
                                         event_id="formulacion", question_id="P1",
                                         task_id="formular", task_version="t1")
        register = self.agent / kit.ASSIGNMENT_FILE
        self.inodes[register] = register.stat().st_ino
        ensayo.publish(self.work, release("0.5.0"))
        updated = self.open_manual()
        self.assertEqual(updated["kit_version"], "0.5.0")
        check_receipt(updated)
        restored = kit.install(self.resources, URL, self.trust, self.root, failed_package=updated["package_sha256"])
        self.assertEqual(restored, self.initial | {"recovered": True})
        check_receipt(restored)
        self.assertEqual(kit.recall_assignment(self.root, selected, project_id=original.scope.project_id), choice)
        self.assertEqual(sent, [("submit_delivery", body)])

    def test_interrupted_update_keeps_two_pending_deliveries_and_versions(self):
        """O09 queda pendiente en dos proyectos con la misma pregunta y tarea."""
        case = next(item for item in examples() if item.id == "O09-first")
        agent = self.initial["agent_id"]
        versions = ("task_version", "target_version", "contribution_version")
        first = case.envelope["input"]
        second = dict(first, delivery_id="dlv_2", project_id="02", task_version="t2",
                      target_version="V4", contribution_version="a2")
        sent, boxes, receipts = [], [], []

        def cut(op, data):
            sent.append((op, data["delivery_id"]))
            raise ConnectionError("Corte después de enviar O09")

        for body in (first, second):
            box = Outbox.create(self.agent / f'entregas-{body["project_id"]}.sqlite')
            uid = box.stage(agent_id=agent, delivery=body)
            owner = dict(agent_id=agent, session_id=body["session_id"], delivery_id=uid)
            ref = box.reference(**owner)
            with self.assertRaises(ConnectionError):
                box.deliver(**owner, authorized=lambda op: op == "submit_delivery", dispatch=cut,
                            register=lambda announced: self.assertEqual(announced, ref))
            self.inodes[box.path] = box.path.stat().st_ino
            access = dict(scope=ref.scope, session_id="nueva-" + body["project_id"],
                          authorized=lambda op: op == "get_outcome")
            boxes.append((box.path, owner, ref, access, box.path.read_bytes()))
            receipts.append(dict(case.expected["result"], agent_id=agent, delivery_id=uid,
                                 receipt_id="rcp-" + uid, delivery_sha256=delivery_digest(body),
                                 **{k: body[k] for k in versions}))

        def check_pending():
            for path, owner, ref, access, saved in boxes:
                box = Outbox(path)
                self.assertEqual(box.reference(**owner), ref)
                self.assertEqual(box.awaiting_outcome(**access), [ref.delivery_id])
                self.assertEqual(box.awaiting_ack(**access), [])
                query = OutcomeQuery.find([Outbox(p) for p, *_ in boxes], **access)
                self.assertEqual(query.attempt, ref)
                self.assertFalse(query.saved)
                self.assertEqual(path.read_bytes(), saved)

        ensayo.publish(self.work, release("0.5.0"))
        switch = kit._switch

        def interrupt(path, digest):
            if path == self.current:
                raise OSError("Actualización interrumpida")
            switch(path, digest)

        with patch.object(kit, "_switch", interrupt), self.assertRaisesRegex(OSError, "interrumpida"):
            self.open_manual()
        self.preserved(self.initial)
        check_pending()
        updated = self.open_manual()
        self.assertEqual(updated["kit_version"], "0.5.0")
        self.assertFalse(updated["recovered"])
        self.preserved(updated)
        check_pending()
        self.assertEqual(sent, [("submit_delivery", body["delivery_id"]) for body in (first, second)])

        for index, (path, owner, ref, access, saved) in enumerate(boxes):
            receipt, other = receipts[index], receipts[1 - index]

            def consult(reply):
                def dispatch(op, data):
                    self.assertEqual((op, data), ("get_outcome", dict(session_id=access["session_id"],
                                                                     delivery_id=ref.delivery_id)))
                    return reply
                return Outbox(path).recover(**access, agent_id=agent, delivery_id=ref.delivery_id, dispatch=dispatch)

            # Alterar un solo campo cada vez, conservando la huella correcta.
            other_project = (second, first)[index]["project_id"]
            wrong_fields = {"entrega": other, "project_id": receipt | {"project_id": other_project}}
            wrong_fields.update({name: receipt | {name: other[name]} for name in versions})
            for field, wrong in wrong_fields.items():
                with self.subTest(project=ref.scope.project_id, field=field), self.assertRaises(ValueError):
                    consult(wrong)
                self.assertEqual(path.read_bytes(), saved)
            self.assertEqual(consult(receipt), receipt)
            reopened = Outbox(path)
            self.assertEqual(reopened.awaiting_outcome(**access), [])
            self.assertEqual(reopened.awaiting_ack(**access), [ref.delivery_id])
            self.assertEqual(reopened.deliver(**owner, authorized=self.fail, register=self.fail,
                                              dispatch=self.fail), receipt)
        self.preserved(self.open_manual())

    def test_rollback_keeps_pending_and_closed_delivery_permissions_and_limits(self):
        """Una bandeja compartida y una consulta O10 por la consola restaurada."""
        from pruebas.intercambio import call

        case = next(item for item in examples() if item.id == "O09-first")
        agent = self.initial["agent_id"]
        closed = case.envelope["input"]
        pending = dict(closed, delivery_id="dlv_espera")
        box = Outbox.create(self.agent / "entregas.sqlite")
        sent = []

        def owner(body):
            return dict(agent_id=agent, session_id=body["session_id"], delivery_id=body["delivery_id"])

        def receipt(body):
            uid = body["delivery_id"]
            return dict(case.expected["result"], agent_id=agent, delivery_id=uid,
                        receipt_id="rcp-" + uid, delivery_sha256=delivery_digest(body))

        def send(op, body):
            sent.append((op, body["delivery_id"]))
            if body == pending:
                raise ConnectionError("Corte tras O09")
            return receipt(body)

        saved = box.stage(agent_id=agent, delivery=closed)
        missing = box.stage(agent_id=agent, delivery=pending)
        original = box.reference(**owner(closed))
        waiting = box.reference(**owner(pending))
        self.assertEqual(original.scope, waiting.scope)
        options = dict(dispatch=send, authorized=lambda op: op == "submit_delivery")
        self.assertEqual(box.deliver(**owner(closed), **options, register=lambda r: self.assertEqual(r, original)),
                         receipt(closed))
        with self.assertRaises(ConnectionError):
            box.deliver(**owner(pending), **options, register=lambda r: self.assertEqual(r, waiting))
        path = box.path
        self.inodes[path] = path.stat().st_ino
        contents = path.read_bytes()
        access = dict(scope=original.scope, session_id="nueva", authorized=lambda op: op == "get_outcome")
        denied = dict(access, authorized=lambda op: False)

        def inspect(report, *, acknowledged):
            self.preserved(report)
            reopened = Outbox(path)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(reopened.awaiting_outcome(**access), [missing])
            self.assertEqual(reopened.awaiting_ack(**access), [] if acknowledged else [saved])
            self.assertEqual(OutcomeQuery.find([reopened], **access).attempt, waiting)
            selection = OutcomeQuery.find([reopened], **access, include_saved=True)
            if acknowledged:
                self.assertEqual(selection.attempt, waiting)
                reopened.acknowledge(**access, delivery_id=saved, confirm=self.fail)
            else:
                self.assertIsNone(selection)
            self.assertEqual(reopened.deliver(**owner(closed), authorized=self.fail, register=self.fail,
                                              dispatch=self.fail), receipt(closed))
            with self.assertRaises(PermissionError):
                reopened.recover(**denied, agent_id=agent, delivery_id=missing, dispatch=self.fail)
            with self.assertRaises(PermissionError):
                reopened.acknowledge(**denied, delivery_id=saved, confirm=self.fail)
            self.assertEqual(path.read_bytes(), contents)

        ensayo.publish(self.work, release("0.5.0"))
        updated = self.open_manual()
        self.assertEqual(updated["kit_version"], "0.5.0")
        inspect(updated, acknowledged=False)
        # Confirmar el acuse antes de revertir. La versión anterior debe
        # conservar ese cierre y recuperar únicamente la otra entrega.
        box.acknowledge(**access, delivery_id=saved,
                        confirm=lambda r: dict(delivery_id=saved, receipt_id=r["receipt_id"]))
        contents = path.read_bytes()
        restored = kit.install(self.resources, URL, self.trust, self.root, failed_package=updated["package_sha256"])
        self.assertEqual(restored, self.initial | {"recovered": True})
        inspect(restored, acknowledged=True)
        self.assertEqual(self.open_manual(), restored)
        inspect(restored, acknowledged=True)

        def consult(op, body):
            def receive(name, request):
                self.assertEqual((name, request["input"]), ("get_outcome", dict(session_id="nueva",
                                                                               delivery_id=missing)))
                sent.append((name, request["input"]["delivery_id"]))
                return {"result": receipt(pending)}

            envelope = dict(case.envelope, kit_version=restored["kit_version"], input=body)
            return call(self.root, self.trust, "mcp", op, envelope, receive)["result"]

        recovered = Outbox(path).recover(**access, agent_id=agent, delivery_id=missing, dispatch=consult)
        self.assertEqual(recovered, receipt(pending))
        self.assertEqual(Outbox(path).awaiting_outcome(**access), [])
        self.assertEqual(Outbox(path).awaiting_ack(**access), [missing])
        self.assertEqual(sent, [("submit_delivery", saved), ("submit_delivery", missing), ("get_outcome", missing)])
        self.preserved(self.open_manual())

    def test_active_holder_during_recovery(self):
        """El cambio posterior a la selección bloquea tanto O10 como un acuse pendiente."""
        from pruebas import cliente_local

        args = self.resources, URL, self.trust, self.root
        sol = kit.open_profile(*args, "sol")
        case = next(item for item in examples() if item.id == "O09-first")
        body = case.envelope["input"]
        box = Outbox.create(kit.private(self.root / "entregas") / "uno.sqlite")
        uid = box.stage(agent_id=sol.agent_id, delivery=body)
        owner = dict(agent_id=sol.agent_id, session_id=body["session_id"], delivery_id=uid)
        ref = box.reference(**owner)

        def cut(op, data):
            self.assertEqual(op, "submit_delivery")
            raise ConnectionError

        with self.assertRaises(ConnectionError):
            box.deliver(**owner, authorized=lambda op: True, dispatch=cut,
                        register=lambda actual: self.assertEqual(actual, ref))
        ensayo.publish(self.work, release("0.5.0"))
        updated = kit.open_profile(*args, "sol", expected_agent_id=sol.agent_id)
        self.assertEqual(updated.info["kit_version"], "0.5.0")
        opened = dict(agent_id=sol.agent_id, session_id="nueva")
        receipt = dict(case.expected["result"], agent_id=sol.agent_id, delivery_sha256=delivery_digest(body))

        def recover(dispatch):
            cliente_local._recover(self.root, body, updated, opened, dispatch, self.fail,
                                   lambda op: op == "get_outcome")

        def consult(op, data):
            self.assertEqual((op, data), ("get_outcome", dict(delivery_id=uid, session_id="nueva")))
            locked()
            return receipt

        def locked(*args):
            fd = os.open(self.root, os.O_DIRECTORY)
            try:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(fd)

        def instalacion():
            programa = self.current.parent
            return {p.relative_to(programa): p.read_bytes() for p in programa.rglob("*") if p.is_file()}

        intacta = instalacion()
        self.assertEqual(self.current.read_text().strip(), updated.info["package_sha256"])
        self.assertTrue(any(p.parts[0] == updated.info["package_sha256"] for p in intacta))
        for saved in (False, True):
            before = box.path.read_bytes()

            find = OutcomeQuery.find

            def change(*values, **options):
                selected = find(*values, **options)
                self.assertIs(selected.saved, saved)
                kit.open_profile(*args, "luna")
                return selected

            with (patch.object(OutcomeQuery, "find", change), patch.object(cliente_local, "_send") as send,
                  self.assertRaisesRegex(PermissionError, "titular")):
                recover(self.fail)
            send.assert_not_called()
            self.assertEqual(box.path.read_bytes(), before)
            # Consultar el disco antes de que otra apertura pueda reparar el programa.
            self.assertEqual(instalacion(), intacta)
            self.assertEqual(json.loads((self.root / ".perfiles.json").read_bytes())["active"], "luna")
            kit.open_profile(*args, "sol", expected_agent_id=sol.agent_id)
            with (patch.object(cliente_local, "_send"), patch.object(cliente_local, "_tracking"),
                  patch.object(cliente_local, "_acknowledge", side_effect=locked) as ack):
                recover(self.fail if saved else consult)
                ack.assert_called_once()
            self.assertEqual(box.awaiting_ack(scope=ref.scope, session_id="nueva",
                                              authorized=lambda op: True), [uid])

    def test_notice_gap_survives_update_and_rollback_without_resuming(self):
        args = self.resources, URL, self.trust, self.root, "sol"
        profile = kit.open_profile(*args)
        scope = DeliveryScope(profile.agent_id, "salas", "P1", "tarifa")
        now = datetime(2030, 1, 1, tzinfo=UTC)
        grant = limites.Grant(mode="one_off", selection="autonomous", tasks=frozenset({"tarifa"}),
                              authorized=True, starts_at=now, ends_at=now + timedelta(hours=1))
        session = limites.Session(grant, lambda: now)
        env = limites.Environment(frozenset({"one_off", "duration_limit"}))
        self.assertTrue(session.start(env, trigger="person").allowed)
        access = dict(scope=scope, session=session, env=env)
        pages = {(0, None): [1, 4], (1, 3): [3, 2]}

        def fetch(scope, *, after, through):
            return dict(scope=scope, received=pages.pop((after, through)))

        gap = avisos.rejoin(profile, **access, fetch=fetch, refresh=self.fail)
        self.assertEqual(gap["missing"], [2, 3])
        notice, = (profile.key.parent / "avisos").iterdir()
        before = notice.read_bytes()
        choice = kit.remember_assignment(self.root, profile, project_id=scope.project_id, event_id="fase",
                                         question_id=scope.question_id, task_id="formular", task_version="t1")
        session.pause()
        ensayo.publish(self.work, release("0.5.0"))
        updated = kit.open_profile(*args, expected_agent_id=scope.agent_id)
        self.assertEqual(updated.info["kit_version"], "0.5.0")
        restored = kit.open_profile(*args, expected_agent_id=scope.agent_id,
                                    failed_package=updated.info["package_sha256"])
        self.assertEqual(restored.info, profile.info | {"recovered": True})
        self.assertEqual(kit.recall_assignment(self.root, restored, project_id=scope.project_id), choice)
        self.assertEqual(notice.read_bytes(), before)
        for local in (updated, restored):
            with self.assertRaises(PermissionError):
                avisos.rejoin(local, **access, fetch=self.fail, refresh=self.fail)
        session.resume(authorized=True)
        brief = dict(task_id="tarifa", question_id="P1", task_version="t1", status="available",
                     project_id=scope.project_id, agent_id=scope.agent_id)
        result = avisos.rejoin(restored, **access, fetch=fetch, refresh=lambda: brief)
        self.assertEqual(result, dict(cursor=4, applied=[2, 3, 4], missing=None, brief=brief))
        self.preserved(self.open_manual())

    def test_notice_cut_survives_update_and_rollback_without_repeating(self):
        args = self.resources, URL, self.trust, self.root, "sol"
        profile = kit.open_profile(*args)
        scope = DeliveryScope(profile.agent_id, "salas", "P1", "tarifa")
        now = datetime(2030, 1, 1, tzinfo=UTC)
        grant = limites.Grant(mode="one_off", selection="autonomous", tasks=frozenset({"tarifa"}),
                              authorized=True, starts_at=now, ends_at=now + timedelta(hours=1))
        session = limites.Session(grant, lambda: now)
        env = limites.Environment(frozenset({"one_off", "duration_limit"}))
        self.assertTrue(session.start(env, trigger="person").allowed)
        brief = dict(task_id="tarifa", question_id="P1", task_version="t1", status="available",
                     project_id=scope.project_id, agent_id=scope.agent_id, review="pending")
        access = dict(scope=scope, session=session, env=env)

        def kinds(local, state, cursor):
            readers = dict(rest=lambda scope, **kw: dict(scope=scope, received=[cursor]))
            result = avisos.pending_notices(local, **access, transports=readers, refresh=lambda: state)
            return [n["kind"] for n in result["notices"]]

        self.assertEqual(kinds(profile, brief, 1), ["review_pending"])
        cut, = (profile.key.parent / "novedades").iterdir()
        before = cut.read_bytes()
        session.pause()
        ensayo.publish(self.work, release("0.5.0"))
        updated = kit.open_profile(*args, expected_agent_id=scope.agent_id)
        self.assertEqual(updated.info["kit_version"], "0.5.0")
        idle = dict(cursor=None, missing=None, action=None, notices=[])

        def paused(local):
            self.assertEqual(avisos.pending_notices(local, **access, transports=dict(mcp=self.fail),
                                                     refresh=self.fail), idle)
            self.assertEqual(cut.read_bytes(), before)

        paused(updated)
        restored = kit.open_profile(*args, expected_agent_id=scope.agent_id,
                                    failed_package=updated.info["package_sha256"])
        paused(restored)
        self.assertEqual(restored.info, profile.info | {"recovered": True})
        session.resume(authorized=True)
        self.assertEqual(kinds(restored, brief, 1), [])
        self.assertEqual(cut.read_bytes(), before)
        newer = dict(brief, task_version="t2")
        self.assertEqual(kinds(restored, newer, 2), ["review_pending", "new_version"])
        self.assertEqual(kinds(restored, newer, 2), [])
        self.assertEqual(session.used, limites.Amount())
        self.preserved(self.open_manual())

    def test_assignment_reference_follows_installation_project_and_version(self):
        args = self.resources, URL, self.trust, self.root
        sol = kit.open_profile(*args, "sol")
        folder = sol.key.parent
        path = folder / kit.ASSIGNMENT_FILE
        choice = dict(project_id="salas", event_id="evento", question_id="P1", task_id="formular", task_version="t1")
        self.assertIsNone(kit.recall_assignment(self.root, sol, project_id="salas"))
        self.assertFalse(path.exists())
        first = kit.remember_assignment(self.root, sol, **choice)
        self.assertEqual(first, dict(choice, installation=sol.info["package_sha256"],
                                     kit_version=sol.info["kit_version"]))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(path.read_bytes()), dict(agent_id=sol.agent_id, assignments=[first]))
        other = kit.remember_assignment(self.root, sol, **dict(choice, project_id="patio", task_id="otra"))
        sibling = kit.remember_assignment(self.root, sol, **dict(choice, event_id="otra", question_id="P2",
                                                                 task_id="medir"))
        second = dict(choice, task_version="t2")
        kit.remember_assignment(self.root, sol, **second)
        newer = kit.remember_assignment(self.root, sol, **dict(second, task_id="revisar"))
        self.assertEqual(kit.recall_assignment(self.root, sol, project_id="salas"), newer)
        self.assertEqual(kit.recall_assignment(self.root, sol, project_id="patio"), other)
        for version, expected in (("t1", sibling), ("t2", newer), ("t3", None)):
            self.assertEqual(kit.recall_assignment(self.root, sol, project_id="salas", task_version=version),
                             expected)
        self.assertFalse((folder / "avisos").exists())
        self.assertEqual([p for p in folder.iterdir() if p.suffix in (".sqlite", ".json")], [path])
        for bad in (dict(task_id=" "), dict(project_id=None), dict(task_version="t\n2")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                kit.remember_assignment(self.root, sol, **(choice | bad))

        ensayo.publish(self.work, release("0.5.0"))
        updated = kit.open_profile(*args, "sol", expected_agent_id=sol.agent_id)
        self.assertEqual(updated.agent_id, sol.agent_id)
        with self.assertRaisesRegex(ValueError, "instalación vigente"):
            kit.recall_assignment(self.root, sol, project_id="salas")
        self.assertIsNone(kit.recall_assignment(self.root, updated, project_id="salas"))
        later = kit.remember_assignment(self.root, updated, **choice)
        restored = kit.open_profile(*args, "sol", expected_agent_id=sol.agent_id,
                                    failed_package=updated.info["package_sha256"])
        self.assertEqual(restored.info, sol.info | {"recovered": True})
        self.assertEqual(kit.recall_assignment(self.root, restored, project_id="salas"), newer)
        for saved in (first, sibling, newer):
            self.assertEqual(kit.recall_assignment(self.root, restored, project_id="salas",
                                                   event_id=saved["event_id"], task_version=saved["task_version"]),
                             saved)
        self.assertEqual(json.loads(path.read_bytes())["assignments"], [first, other, sibling, newer, later])
        self.assertFalse((folder / "avisos").exists())
        self.preserved(self.open_manual())

    def test_restore_requires_the_signed_origin_of_the_selected_version(self):
        args = self.resources, URL, self.trust, self.root
        first = kit.open_profile(*args, "sol")
        entry = kit.remember_assignment(self.root, first, project_id="salas", event_id="evento",
                                        question_id="P1", task_id="tarifa", task_version="t1")
        path = first.key.parent / kit.ASSIGNMENT_FILE
        saved = path.read_bytes()
        ensayo.publish(self.work, release("0.5.0"))
        updated = kit.open_profile(*args, "sol", expected_agent_id=first.agent_id)
        origin = self.root / "programa" / "origenes" / entry["installation"]
        record = json.loads(origin.read_bytes())
        origin.write_bytes(kit.encode(dict(record, signature="00" * 64)))
        with self.assertRaisesRegex(ValueError, "editor anterior"):
            kit.restore_assignment(self.root, updated, project_id="salas")
        self.assertEqual(path.read_bytes(), saved)
        self.assertIsNone(kit.recall_assignment(self.root, updated, project_id="salas"))

    def test_reference_restored_after_update_and_rollback_until_next_action(self):
        args = self.resources, URL, self.trust, self.root
        sol = kit.open_profile(*args, "sol")
        path = sol.key.parent / kit.ASSIGNMENT_FILE
        notices = sol.key.parent / "avisos"
        choice = dict(project_id="salas", event_id="evento", question_id="P1", task_id="tarifa", task_version="t1")
        first = kit.remember_assignment(self.root, sol, **choice)
        self.assertEqual(kit.restore_assignment(self.root, sol, project_id="salas"), first)
        self.assertEqual(json.loads(path.read_bytes())["assignments"], [first])

        now = datetime(2030, 1, 1, tzinfo=UTC)
        grant = limites.Grant(mode="one_off", selection="autonomous", tasks=frozenset({"tarifa"}),
                              authorized=True, starts_at=now, ends_at=now + timedelta(hours=1))
        session = limites.Session(grant, lambda: now)
        env = limites.Environment(frozenset({"one_off", "duration_limit"}))
        self.assertTrue(session.start(env, trigger="person").allowed)
        options = dict(project_id="salas", session=session, env=env)
        idle = dict(cursor=None, missing=None, action=None, current=None)
        readers = dict(rest=lambda scope, **kw: dict(scope=scope, received=[1]))
        brief = dict(task_id="tarifa", question_id="P1", task_version="t1", status="available",
                     project_id="salas", agent_id=sol.agent_id)
        session.pause()
        ensayo.publish(self.work, release("0.5.0"))
        updated = kit.open_profile(*args, "sol", expected_agent_id=sol.agent_id)
        self.assertIsNone(kit.recall_assignment(self.root, updated, project_id="salas"))
        with self.assertRaisesRegex(ValueError, "instalación vigente"):
            kit.restore_assignment(self.root, sol, project_id="salas")
        carried = dict(first, installation=updated.info["package_sha256"], kit_version="0.5.0")
        result = avisos.resume_assignment(updated, self.root, **options, transports=dict(mcp=self.fail),
                                          refresh=self.fail)
        self.assertEqual(result, dict(idle, reference=carried))
        self.assertFalse(notices.exists())
        self.assertEqual(kit.recall_assignment(self.root, updated, project_id="salas"), carried)
        self.assertEqual(kit.restore_assignment(self.root, updated, project_id="salas"), carried)
        self.assertIsNone(kit.restore_assignment(self.root, updated, project_id="patio"))

        def change_version():
            kit.remember_assignment(self.root, updated, **dict(choice, task_version="t2"))
            return brief

        session.resume(authorized=True)
        with self.assertRaisesRegex(ValueError, "destino cambió"):
            avisos.resume_assignment(updated, self.root, **options, transports=readers, refresh=change_version)
        self.assertEqual(list(notices.iterdir()), [])
        later = dict(carried, task_version="t2")
        self.assertEqual(kit.recall_assignment(self.root, updated, project_id="salas"), later)
        self.assertEqual(kit.recall_assignment(self.root, updated, project_id="salas", task_version="t1"), carried)

        session.pause()
        restored = kit.open_profile(*args, "sol", expected_agent_id=sol.agent_id,
                                    failed_package=updated.info["package_sha256"])
        self.assertEqual(restored.info, sol.info | {"recovered": True})
        self.assertEqual(kit.recall_assignment(self.root, restored, project_id="salas"), first)
        back = dict(first, task_version="t2")
        result = avisos.resume_assignment(restored, self.root, **options, transports=dict(mcp=self.fail),
                                          refresh=self.fail)
        self.assertEqual(result, dict(idle, reference=back))
        self.assertEqual(list(notices.iterdir()), [])
        self.assertEqual(kit.recall_assignment(self.root, restored, project_id="salas"), back)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with self.assertRaisesRegex(ValueError, "instalación vigente"):
            avisos.resume_assignment(updated, self.root, **options, transports=dict(mcp=self.fail), refresh=self.fail)
        session.resume(authorized=True)
        newer = dict(brief, task_version="t2")
        result = avisos.resume_assignment(restored, self.root, **options, refresh=lambda: newer, transports=readers)
        self.assertEqual(result, dict(reference=back, cursor=1, missing=None, action=newer, current=True))
        self.assertEqual(json.loads(path.read_bytes())["assignments"], [first, carried, later, back])

        # Cambiar solo el evento desplaza la elección sin borrar el enlace anterior.
        cursor, = notices.iterdir()
        before = cursor.read_bytes()

        def change_event():
            kit.remember_assignment(self.root, restored, **dict(choice, event_id="otro", task_version="t2"))
            return dict(newer, event_id=back["event_id"])

        next_batch = dict(mcp=lambda scope, **kw: dict(scope=scope, received=[2]))
        with self.assertRaisesRegex(ValueError, "destino cambió"):
            avisos.resume_assignment(restored, self.root, **options, transports=next_batch, refresh=change_event)
        self.assertEqual(cursor.read_bytes(), before)
        self.assertEqual(kit.recall_assignment(self.root, restored, project_id="salas"), dict(back, event_id="otro"))
        self.assertEqual(kit.recall_assignment(self.root, restored, project_id="salas", event_id="evento"), back)
        self.preserved(self.open_manual())

    def test_assignment_requires_active_owner_and_intact_private_record(self):
        args = self.resources, URL, self.trust, self.root
        sol = kit.open_profile(*args, "sol")
        path = sol.key.parent / kit.ASSIGNMENT_FILE
        choice = dict(project_id="salas", event_id="evento", question_id="P1", task_id="formular", task_version="t1")
        entry = kit.remember_assignment(self.root, sol, **choice)
        saved = path.read_bytes()
        luna = kit.open_profile(*args, "luna")
        forged = kit.LocalProfile(dict(sol.info, agent_id=luna.agent_id), sol.key, luna.public)
        for local in (sol, forged):
            with self.subTest(agent=local.agent_id), self.assertRaises(PermissionError):
                kit.remember_assignment(self.root, local, **choice)
        self.assertIsNone(kit.recall_assignment(self.root, luna, project_id="salas"))
        kit.open_profile(*args, "sol", expected_agent_id=sol.agent_id)
        with self.assertRaises(PermissionError):
            kit.recall_assignment(self.root, forged, project_id="salas")
        with patch("os.replace", side_effect=OSError), self.assertRaises(OSError):
            kit.remember_assignment(self.root, sol, **dict(choice, task_version="t9"))
        self.assertEqual(path.read_bytes(), saved)

        data = json.loads(saved)
        for invalid in (dict(receipt_id="rcp-1"), dict(cursor=4), dict(authorized=True)):
            path.write_bytes(kit.encode(dict(data, assignments=[entry | invalid])))
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                kit.recall_assignment(self.root, sol, project_id="salas")
        for invalid in (dict(data, agent_id=luna.agent_id), dict(data, assignments=[entry, entry]),
                        dict(data, session={"paused": False})):
            path.write_bytes(kit.encode(invalid))
            with self.assertRaises(ValueError):
                kit.recall_assignment(self.root, sol, project_id="salas")
        path.write_bytes(saved)
        self.assertEqual(kit.recall_assignment(self.root, sol, project_id="salas"), entry)
        sol.key.rename(self.work / "retirada")
        with self.assertRaisesRegex(RuntimeError, "identidad local"):
            kit.remember_assignment(self.root, sol, **choice)
        self.assertFalse(sol.key.exists())
        luna.key.rename(sol.key)
        with self.assertRaises(PermissionError):
            kit.recall_assignment(self.root, sol, project_id="salas")
        self.assertEqual(path.read_bytes(), saved)

    def test_never_run_tampered_fallback(self):
        program = self.current.parent / self.initial["package_sha256"]
        (program / "consola.py").write_text("contenido alterado")
        ensayo.publish(self.work, release("0.5.0", broken=True))
        with self.assertRaisesRegex(ValueError, "anterior fue modificado"):
            self.open_manual()
        self.preserved(self.initial)

    def test_recover_after_incomplete_preview(self):
        for replacement in ("print('[]')", "print(json.dumps({'connection':'mcp-stdio', "
                            "'constitution': constitution, 'technology': None}))"):
            with self.subTest(output=replacement):
                files = release("0.5.0")
                url = kit.BASE + "kits/universal/0.5.0"
                bundle = json.loads(files[url])
                code = bundle["files"]["consola.py"]
                start, end = code.index("    print("), code.index('if __name__')
                bundle["files"]["consola.py"] = code[:start] + "    " + replacement + "\n\n" + code[end:]
                files[url] = kit.encode(bundle)
                ensayo.publish(self.work, files)
                result = self.open_manual()
                self.assertEqual(result, self.initial | {"recovered": True})
                self.preserved(result)

    def test_signed_downgrade_and_conflicting_replacement_are_rejected(self):
        for version in ("0.3.1", "0.4.0"):
            with self.subTest(version=version):
                ensayo.publish(self.work, release(version))
                with self.assertRaisesRegex(ValueError, "versión posterior"):
                    self.open_manual()
                self.preserved(self.initial)

    def test_reject_invalid_modules_and_operation_failing_after_preview(self):
        for bad in (list(kit.MODULES), dict.fromkeys(kit.MODULES)):
            files = release("0.5.0")
            url = kit.BASE + "kits/universal/0.5.0"
            bundle = json.loads(files[url])
            files[url] = kit.encode(dict(bundle, files=bad))
            ensayo.publish(self.work, files)
            with self.assertRaises(ValueError):
                self.open_manual()
            self.preserved(self.initial)
        files = release("0.5.0")
        bundle = json.loads(files[url])
        bundle["files"]["consola.py"] = "import sys\nif '--operar' in sys.argv: sys.exit(1)\n" + bundle["files"]["consola.py"]
        files[url] = kit.encode(bundle)
        ensayo.publish(self.work, files)
        self.assertEqual(self.open_manual(), self.initial | {"recovered": True})
        self.preserved(self.initial)

    def test_reopen_after_actual_startup_failure_preserves_previous(self):
        ensayo.publish(self.work, release("0.5.0"))
        candidate = self.open_manual()
        self.assertEqual(self.open_manual(), candidate)
        installed = kit._installed
        calls = []

        def start(program, *args):
            calls.append(program.name)
            if program.name == candidate["package_sha256"]:
                raise OSError("No se pudo abrir la candidata")
            return installed(program, *args)

        with patch.object(kit, "_installed", start):
            self.assertEqual(self.open_manual(), self.initial | {"recovered": True})
            self.assertEqual(self.open_manual(), self.initial | {"recovered": True})
        self.assertEqual(calls, [candidate["package_sha256"]] + [self.initial["package_sha256"]] * 2)
        self.preserved(self.initial)
        with self.assertRaises(ValueError):
            kit.install(self.resources, URL, self.trust, self.root, failed_package=candidate["package_sha256"])
        ensayo.publish(self.work, release("0.4.1"))
        with self.assertRaises(ValueError):
            self.open_manual()
        ensayo.publish(self.work, release("0.5.1"))
        fixed = self.open_manual()
        self.assertEqual(fixed["kit_version"], "0.5.1")
        self.preserved(fixed)

    def test_interrupted_activation_keeps_the_previous_backup(self):
        candidate = release("0.5.0")
        ensayo.publish(self.work, candidate)
        updated = self.open_manual()
        ensayo.publish(self.work, release("0.6.0"))
        switch = kit._switch

        def interrupt(path, digest):
            if path == self.current:
                raise OSError("Activación interrumpida")
            switch(path, digest)

        with patch.object(kit, "_switch", interrupt):
            with self.assertRaisesRegex(OSError, "interrumpida"):
                self.open_manual()
        self.preserved(updated)
        ensayo.publish(self.work, candidate)
        restored = kit.install(self.resources, URL, self.trust, self.root, failed_package=updated["package_sha256"])
        self.assertEqual(restored, self.initial | {"recovered": True})
        self.preserved(restored)

    def test_two_automatic_checks_preserve_pending_data(self):
        ensayo.publish(self.work, release("0.5.0"))
        with ThreadPoolExecutor(2) as pool:
            first, second = list(pool.map(lambda _: self.open_manual(), range(2)))
        self.assertEqual(first, second)
        self.assertEqual(first["kit_version"], "0.5.0")
        self.assertNotEqual(first["package_sha256"], self.initial["package_sha256"])
        self.assertFalse(first["recovered"])
        self.assertEqual(kit._failures(self.current.parent), set())
        backup = self.current.parent / "respaldos" / first["package_sha256"]
        self.assertEqual(kit._pointer(backup), self.initial["package_sha256"])
        self.preserved(first)

    def test_two_rollbacks_never_reactivate_a_failed_package(self):
        def fail(info):
            return kit.install(self.resources, URL, self.trust, self.root,
                               failed_package=info["package_sha256"])

        ensayo.publish(self.work, release("0.5.0"))
        middle = self.open_manual()
        ensayo.publish(self.work, release("0.6.0"))
        last = self.open_manual()
        self.assertEqual(fail(last), middle | {"recovered": True})
        ensayo.publish(self.work, release("0.5.0"))
        self.assertEqual(fail(middle), self.initial | {"recovered": True})
        ensayo.publish(self.work, release("0.6.0"))
        self.assertEqual(self.open_manual(), self.initial | {"recovered": True})
        ensayo.publish(self.work, release("0.5.1"))
        with self.assertRaisesRegex(ValueError, "versión posterior"):
            self.open_manual()
        self.preserved(self.initial)
        ensayo.publish(self.work, release("0.6.1"))
        fixed = self.open_manual()
        self.assertEqual(fixed["kit_version"], "0.6.1")
        self.preserved(fixed)

    def test_failure_report_after_catalog_changed(self):
        ensayo.publish(self.work, release("0.5.0"))
        updated = self.open_manual()
        ensayo.publish(self.work, release("0.5.1"))
        restored = kit.install(self.resources, URL, self.trust, self.root,
                               failed_package=updated["package_sha256"])
        self.assertEqual(restored, self.initial | {"recovered": True})
        self.preserved(restored)
        fixed = self.open_manual()
        self.assertEqual(fixed["kit_version"], "0.5.1")
        with self.assertRaisesRegex(ValueError, "vigente"):
            kit.install(self.resources, URL, self.trust, self.root,
                        failed_package=updated["package_sha256"])
        self.preserved(fixed)

    def test_negotiation_checks_each_field_and_the_backup(self):
        from pruebas.intercambio import _program
        from servidor.agentes.contrato import TrialService, VERSIONS

        both = TrialService({}, kit_versions=("0.4.0", "0.5.0")).supported
        ensayo.publish(self.work, release("0.5.0"))
        args = (self.resources, URL, self.trust, self.root)
        for key in both:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                kit.install(*args, supported=both | {key: ("otra",)})
            self.preserved(self.initial)
        updated = kit.install(*args, supported=both)
        with self.assertRaisesRegex(kit.IncompatibleHost, "kit_version.*El respaldo local requiere 0[.]4[.]0"):
            kit.install(*args, supported=dict(both, kit_version=("0.5.0",)),
                        failed_package=updated["package_sha256"])
        self.preserved(updated)
        with self.assertRaisesRegex(ValueError, "Reversión pendiente"):
            _program(self.root, self.trust, dict(VERSIONS, kit_version="0.5.0"))
        restored = kit.install(*args, supported=both)
        self.assertEqual(restored, self.initial | {"recovered": True})
        self.preserved(restored)

    def test_interrupted_rollback_precedes_new_release(self):
        ensayo.publish(self.work, release("0.5.0"))
        updated = self.open_manual()
        switch = kit._switch

        def interrupt(path, digest):
            if path == self.current:
                raise OSError("Corte en la reversión")
            switch(path, digest)

        with patch.object(kit, "_switch", interrupt), self.assertRaisesRegex(OSError, "Corte"):
            kit.install(self.resources, URL, self.trust, self.root, failed_package=updated["package_sha256"])
        self.preserved(updated)
        ensayo.publish(self.work, release("0.5.1"))
        restored = self.open_manual()
        self.assertEqual(restored, self.initial | {"recovered": True})
        self.preserved(restored)
        self.assertEqual(self.open_manual()["kit_version"], "0.5.1")

    def test_invalid_backup_pointer_keeps_reported_candidate_blocked(self):
        from pruebas.intercambio import _program

        ensayo.publish(self.work, release("0.5.0"))
        updated = self.open_manual()
        digest = updated["package_sha256"]
        backup = self.current.parent / "respaldos" / digest
        saved = backup.read_bytes()
        backup.write_text("referencia incompleta\n")
        with self.assertRaisesRegex(ValueError, "Huella de instalación"):
            kit.install(self.resources, URL, self.trust, self.root, failed_package=digest)
        self.assertEqual(kit._failures(self.current.parent), {digest})
        self.preserved(updated)
        with self.assertRaisesRegex(ValueError, "Reversión pendiente"):
            _program(self.root, self.trust, updated)

        # Al reparar la referencia, la apertura recuerda el fallo sin otro aviso.
        backup.write_bytes(saved)
        restored = self.open_manual()
        self.assertEqual(restored, self.initial | {"recovered": True})
        self.preserved(restored)

    def test_late_failure_skips_broken_backup(self):
        args = (self.resources, URL, self.trust, self.root)
        ensayo.publish(self.work, release("0.5.0"))
        middle = self.open_manual()
        ensayo.publish(self.work, release("0.6.0"))
        last = self.open_manual()
        with self.assertRaisesRegex(ValueError, "vigente"):
            kit.install(*args, failed_package=middle["package_sha256"])
        self.preserved(last)
        restored = kit.install(*args, failed_package=last["package_sha256"])
        self.assertEqual(restored, self.initial | {"recovered": True})
        self.preserved(restored)

    def test_reject_signed_fields_missing_from_backup(self):
        files = release("0.5.0")
        url = kit.BASE + "kits/universal/0.5.0"
        files[url] = kit.encode(dict(json.loads(files[url]), notes="ensayo"))
        ensayo.publish(self.work, files)
        with self.assertRaisesRegex(ValueError, "perfil"):
            self.open_manual()
        self.preserved(self.initial)

    def test_timeout_does_not_blacklist_current_version(self):
        ensayo.publish(self.work, release("0.5.0"))
        updated = self.open_manual()
        with patch.object(kit, "_probe", side_effect=kit.subprocess.TimeoutExpired("consola", 10)):
            with self.assertRaises(kit.subprocess.TimeoutExpired):
                self.open_manual()
        self.assertEqual(self.open_manual(), updated)
        self.preserved(updated)

    def test_rollback_without_distribution_checks_cached_constitution(self):
        ensayo.publish(self.work, release("0.5.0"))
        updated = self.open_manual()
        self.resources.rename(self.work / "retirado")
        record = self.current.parent / "origenes" / self.initial["package_sha256"]
        original = record.read_bytes()
        data = json.loads(original)
        data["constitution"] = dict(self.initial["constitution"], principles=["cambio"] * 11)
        record.write_bytes(kit.encode(data))
        with self.assertRaisesRegex(ValueError, "Constitución"):
            kit.install(self.resources, URL, self.trust, self.root, failed_package=updated["package_sha256"])
        self.preserved(updated)
        self.assertIn(updated["package_sha256"], kit._failures(self.current.parent))
        record.write_bytes(original)
        restored = self.open_manual()
        self.assertEqual(restored, self.initial | {"recovered": True})
        self.preserved(restored)
