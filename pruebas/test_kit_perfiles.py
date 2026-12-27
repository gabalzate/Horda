"""K02. Elección local de La Horda en un destino de ensayo, sin cuentas ni red."""

from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from kit import ejecutor, ensayo
from kit.nucleo import identidad, instalar


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.work / "equipo"
        self.selection = self.root / ".perfiles.json"
        self.resources, self.trust = ensayo.publish(self.work, ensayo.artifacts())
        self.args = self.resources, instalar.BASE + "manual", self.trust, self.root

    def launch(self, *options, success=True):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "kit.ensayo", "--destino", self.root, *options],
            cwd=ensayo.ROOT, env={"PATH": os.defpath, "TMPDIR": str(self.work)},
            capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)
        for token in ("PRIVATE KEY", "PUBLIC KEY", "agente.pem", str(self.work), "perfil-"):
            self.assertNotIn(token, result.stdout + result.stderr)
        if not success:
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, "")
            self.assertIn("destino privado", result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        ids = re.findall(r"^Agente · ([0-9a-f]{64})$", result.stdout, re.M)
        self.assertEqual(len(ids), 1)
        return ids[0]

    @unittest.skipUnless(find_spec("django"), "Falta Django en el anfitrión de ensayo")
    def test_two_profiles_same_alias_across_processes(self):
        from pruebas.participacion_case import Participant

        def resume():
            return Participant(self.resources, self.trust, self.root, alias="Nube")

        first_id = self.launch("--agente", "perfil-a")
        first = resume()
        second_id = self.launch("--agente", "perfil-b")
        second = resume()
        self.assertEqual((first.name, second.name), ("Nube", "Nube"))
        self.assertEqual((first.agent_id, second.agent_id), (first_id, second_id))
        self.assertNotEqual(first_id, second_id)
        self.assertNotEqual(first.public, second.public)
        proof = first.identity.sign(b"reto local")
        self.assertFalse(identidad.verify(second.public, b"reto local", proof))
        self.assertEqual(self.launch(), second_id)
        self.launch("--huella", first_id, success=False)
        self.assertEqual(self.launch(), second_id)
        self.assertEqual(self.launch("--agente", "perfil-a"), first_id)
        self.assertEqual(self.launch(), first_id)
        again = resume()
        self.assertTrue(identidad.verify(again.public, b"reto local", proof))
        self.assertEqual(self.selection.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(self.selection.read_bytes()), {
            "active": "perfil-a", "profiles": {"perfil-a": first_id, "perfil-b": second_id}})
        for person in (first, second, again):
            view = repr(person.identity) + json.dumps(person.info) + ensayo.preview(person.info)
            for token in ("PRIVATE KEY", "PUBLIC KEY", person.public.decode().splitlines()[1],
                          "perfil-", str(self.work)):
                self.assertNotIn(token, view)

    def test_same_alias_requires_own_approval_and_budget(self):
        from dataclasses import replace
        from datetime import UTC, datetime, timedelta
        from kit.adaptadores.entrada import open_session
        from kit.nucleo.limites import Amount, Environment, Grant, Session
        from kit.nucleo.reservas import SharedBudget

        first = instalar.open_profile(*self.args, "primero")
        second = instalar.open_profile(*self.args, "segundo")
        self.assertNotEqual(first.agent_id, second.agent_id)
        now = datetime(2030, 1, 1, tzinfo=UTC)
        end = now + timedelta(hours=1)
        book = SharedBudget.create(self.work / "saldo.db", limit=100, margin=0,
                                   agents=[first.agent_id, second.agent_id], clock=lambda: now)
        grant = Grant(mode="one_off", selection="autonomous", authorized=True, starts_at=now,
                      ends_at=end, tasks=frozenset({"P30"}), token_limit=10)
        env = Environment(frozenset({"one_off", "hard_token_cap", "duration_limit"}))
        owner = Session(grant, book.clock)
        self.assertTrue(owner.start(env, trigger="person").allowed)
        seen = []

        def approve(preview):
            seen.append(preview)
            return first.agent_id in preview

        def opened(operation, body, **options):
            self.assertEqual((operation, body["agent_id"], body["alias"]), ("open_session", first.agent_id, "Nube"))
            return "sesion-1"

        offer = dict(alias="Nube", specialty="costes", minutes=60, review=approve)
        sid = open_session(first.info, **offer, call=opened)
        request = dict(task_id="P30", session_id=sid, env=env, expires_at=end, maximum=Amount(10))
        self.assertTrue(book.reserve(**request, run_id="original", agent_id=first.agent_id, session=owner).allowed)
        self.assertEqual(owner.stop_reason, "token_limit")
        before = book.balance()
        with self.assertRaisesRegex(PermissionError, "sin autorización"):
            open_session(second.info, **offer, call=self.fail)
        self.assertEqual(len(seen), 2)
        self.assertIn(second.agent_id, seen[-1])
        pending = Session(replace(grant, authorized=False), book.clock)
        self.assertEqual(pending.start(env, trigger="person").reason, "not_authorized")
        self.assertFalse(pending.permits(env, "P30", "reserve_task"))
        # Incluso con los mismos límites, el registro no permite retomar una sesión ajena.
        for candidate in (owner, Session(replace(grant), book.clock)):
            with self.assertRaises(PermissionError):
                book.reserve(**request, run_id="otro", agent_id=second.agent_id, session=candidate)
        self.assertEqual(book.balance(), before)
        self.assertEqual((owner.used, pending.used), (Amount(10), Amount()))

    def test_public_preview_omits_install_folder_without_django(self):
        profile = instalar.open_profile(*self.args, "uno")
        view = ensayo.preview(profile.info) + json.dumps(profile.info)
        for token in ("PRIVATE KEY", "PUBLIC KEY", "agente.pem", "perfil-", str(self.work),
                      str(self.work.resolve()), str(self.root), str(profile.key),
                      "report_email", "monthly_report", "withdraw", "private_reason"):
            self.assertNotIn(token, view)

    def test_expected_owner_never_creates_or_changes_a_foreign_destination(self):
        first = instalar.open_profile(*self.args, "uno")
        other = self.work / "otro-equipo"
        args = *self.args[:3], other
        with self.assertRaises(PermissionError):
            instalar.open_profile(*args, "uno", expected_agent_id=first.agent_id)
        self.assertFalse(other.exists())
        second = instalar.open_profile(*args, "uno")
        before = {p: p.stat().st_ino for p in other.rglob("*")}
        with patch.object(instalar, "_activate") as activate:
            for profile in (None, "uno", "otro"):
                with self.subTest(profile=profile), self.assertRaises(PermissionError):
                    instalar.open_profile(*args, profile, expected_agent_id=first.agent_id)
            activate.assert_not_called()
        self.assertEqual(before, {p: p.stat().st_ino for p in other.rglob("*")})
        self.assertEqual(instalar.open_profile(*args).agent_id, second.agent_id)

    def test_missing_or_replaced_key_does_not_change_owner_or_sign(self):
        first = instalar.open_profile(*self.args, "uno")
        second = instalar.open_profile(*self.args, "dos")
        previous = self.selection.read_bytes()
        first.key.rename(self.work / "retirada")
        with self.assertRaises(RuntimeError):
            instalar.open_profile(*self.args, "uno")
        self.assertFalse(first.key.exists())
        second.key.rename(first.key)
        with self.assertRaises(PermissionError):
            first.sign(b"reto local")
        with self.assertRaises(PermissionError):
            instalar.open_profile(*self.args, "uno")
        with self.assertRaises(PermissionError):
            instalar.install(*self.args, "uno")
        with self.assertRaises(RuntimeError):
            instalar.open_profile(*self.args)
        self.assertFalse(second.key.exists())
        self.assertEqual(self.selection.read_bytes(), previous)

    def test_no_implicit_adoption_of_legacy_profiles(self):
        previous = instalar.install(*self.args, "anterior")
        with self.assertRaises(PermissionError):
            instalar.open_profile(*self.args)
        with self.assertRaises(PermissionError):
            instalar.open_profile(*self.args, "anterior")
        with self.assertRaises(PermissionError):
            instalar.open_profile(*self.args, "anterior", expected_agent_id="0" * 64)
        self.assertFalse(self.selection.exists())
        local = instalar.open_profile(*self.args, "anterior", expected_agent_id=previous["agent_id"])
        self.assertEqual(local.info, previous)
        instalar.install(*self.args, "otro")
        self.assertEqual(instalar.open_profile(*self.args).info, previous)

    def test_concurrent_choices_and_interrupted_switch(self):
        def choose(name):
            return instalar.open_profile(*self.args, name).agent_id

        names = ("uno", "dos")
        with ThreadPoolExecutor(2) as pool:
            ids = dict(zip(names, pool.map(choose, names)))
        before = self.selection.read_bytes()
        state = json.loads(before)
        self.assertEqual(state["profiles"], ids)
        active = state["active"]
        other = next(name for name in names if name != active)
        replace = os.replace

        def interrupt(source, target):
            if target == self.selection:
                raise OSError("Corte al guardar la elección")
            replace(source, target)

        with patch.object(os, "replace", interrupt), self.assertRaisesRegex(OSError, "Corte"):
            choose(other)
        self.assertEqual(self.selection.read_bytes(), before)
        self.assertEqual(choose(None), ids[active])
        self.assertEqual(choose(other), ids[other])

    def test_rejected_origin_and_invalid_selection_never_choose_a_default(self):
        first = instalar.open_profile(*self.args, "uno")
        other = identidad.keypair(self.work / "editor-distinto")
        with self.assertRaisesRegex(ValueError, "firma"):
            instalar.open_profile(self.resources, self.args[1], other, self.root, "dos")
        self.assertEqual(instalar.open_profile(*self.args).agent_id, first.agent_id)
        self.assertFalse((self.root / "agentes/dos").exists())
        saved = self.selection.rename(self.work / "seleccion")
        self.selection.symlink_to(saved)
        with self.assertRaises(OSError):
            instalar.open_profile(*self.args)
        self.selection.unlink()
        self.selection.hardlink_to(saved)
        with self.assertRaises(PermissionError):
            instalar.open_profile(*self.args)
        self.selection.unlink()
        saved.rename(self.selection)
        self.selection.chmod(0o640)
        with self.assertRaises(PermissionError):
            instalar.open_profile(*self.args)
        self.selection.chmod(0o600)
        for raw in (b"{}", b"{", b'{"active":"uno","active":"dos","profiles":{}}',
                    instalar.encode({"active": "../otro", "profiles": {"../otro": first.agent_id}})):
            self.selection.write_bytes(raw)
            with self.assertRaises(ValueError):
                instalar.open_profile(*self.args)
            self.assertEqual(self.selection.read_bytes(), raw)
        self.assertEqual([p.name for p in (self.root / "agentes").iterdir()], ["uno"])


class ExecutorTests(unittest.TestCase):
    """F07A. Ejecutor local vinculado al titular verificado. Datos ficticios."""

    OPERACION = {"project_id": "proyecto-ficticio", "event_id": "evento-7",
                 "target_version": 3, "task_id": "P30", "task_version": 2, "op": "reserve_task"}

    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.web = self.work / "web"
        self.web_key = identidad.keypair(self.web)
        self.root = self.work / "kit"
        resources, trust = ensayo.publish(self.work, ensayo.artifacts())
        self.args = resources, instalar.BASE + "manual", trust, self.root
        local = instalar.open_profile(*self.args, "atlas")
        self.home = local.key
        self.identity = local.agent_id
        self.ticks = iter(f"2030-01-01T00:00:{n:02d}+00:00" for n in range(60))

    def executor(self):
        return ejecutor.Ejecutor.abrir(*self.args, web_key=self.web_key, expected_agent_id=self.identity,
                                        capacity=2, model="modelo-ensayo",
                                        clock=lambda: next(self.ticks))

    def confirm(self, request, holder):
        """Papel de la web: comprueba la prueba del agente y emite la constancia."""
        public = request["public_key"].encode("ascii")
        self.assertEqual(identidad.fingerprint(public), request["agent_id"])
        self.assertTrue(identidad.verify(
            public, ejecutor.prueba_payload(request["agent_id"], request["nonce"]),
            bytes.fromhex(request["proof"])))
        return identidad.sign(self.web, ejecutor.constancia_payload(
            holder, request["agent_id"], request["nonce"]))

    def connect(self, holder="titular-ana", runner=None):
        runner = runner or self.executor()
        return runner.conectar(holder, self.confirm(runner.reto(), holder))

    def test_reconnect_keeps_identity_and_holder(self):
        first = self.connect()
        key = self.home / "agente.pem"
        link = self.home / ejecutor._VINCULO
        inode, saved = key.stat().st_ino, link.read_bytes()
        again = self.connect()
        self.assertEqual(again.agent_id, first.agent_id)
        self.assertEqual(key.stat().st_ino, inode)
        self.assertEqual(link.read_bytes(), saved)
        self.assertEqual(link.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(saved), {"version": 1, "agent_id": first.agent_id,
                                             "holder_id": "titular-ana",
                                             "issuer": identidad.fingerprint(self.web_key)})

    def test_other_holder_forged_or_replayed_proof_is_rejected(self):
        first = self.connect()
        link = self.home / ejecutor._VINCULO
        saved = link.read_bytes()
        with self.assertRaisesRegex(PermissionError, "otro titular"):
            self.connect("titular-bruno")
        forger = self.work / "falsa"
        identidad.keypair(forger)
        runner = self.executor()
        request = runner.reto()
        forged = identidad.sign(forger,
                                ejecutor.constancia_payload("titular-ana", request["agent_id"],
                                                            request["nonce"]))
        with self.assertRaisesRegex(PermissionError, "no verificada"):
            runner.conectar("titular-ana", forged)
        old = runner.reto()
        proof = self.confirm(old, "titular-ana")
        runner.reto()
        with self.assertRaisesRegex(PermissionError, "no verificada"):
            runner.conectar("titular-ana", proof)
        with self.assertRaisesRegex(PermissionError, "reto pendiente"):
            runner.conectar("titular-ana", proof)
        self.assertEqual(link.read_bytes(), saved)
        self.assertEqual(self.connect().agent_id, first.agent_id)

    def test_missing_or_replaced_key_never_creates_another(self):
        self.connect()
        key = self.home / "agente.pem"
        key.rename(self.work / "retirada")
        with self.assertRaises(RuntimeError):
            self.executor().reto()
        self.assertFalse(key.exists())
        identidad.keypair(self.work / "ajena")
        (self.work / "ajena" / "agente.pem").rename(key)
        with self.assertRaises(PermissionError):
            self.executor().reto()

    def test_invalid_attestation_consumes_only_the_pending_challenge(self):
        runner = self.executor()
        current = self.connect(runner=runner)
        link = self.home / ejecutor._VINCULO
        saved, card = link.read_bytes(), current.ficha()
        for invalid in (None, b"", "00" * 64):
            with self.subTest(kind=type(invalid).__name__):
                proof = self.confirm(runner.reto(), "titular-ana")
                with self.assertRaisesRegex(PermissionError, "no verificada"):
                    runner.conectar("titular-ana", invalid)
                with self.assertRaisesRegex(PermissionError, "reto pendiente"):
                    runner.conectar("titular-ana", proof)
                self.assertEqual(current.ficha(), card)
                self.assertEqual(link.read_bytes(), saved)

    def test_key_replaced_after_challenge_invalidates_open_connection(self):
        runner = self.executor()
        current = self.connect(runner=runner)
        proof = self.confirm(runner.reto(), "titular-ana")
        link = self.home / ejecutor._VINCULO
        saved = link.read_bytes()
        key = self.home / "agente.pem"
        original = key.rename(self.work / "original")
        identidad.keypair(self.work / "ajena")
        (self.work / "ajena" / "agente.pem").rename(key)
        with self.assertRaises(PermissionError):
            runner.conectar("titular-ana", proof)
        with self.assertRaises(PermissionError):
            current.latido()
        original.replace(key)
        self.assertFalse(current.disponible())
        with self.assertRaisesRegex(PermissionError, "reto pendiente"):
            runner.conectar("titular-ana", proof)
        self.assertEqual(self.connect(runner=runner).agent_id, self.identity)
        self.assertEqual(link.read_bytes(), saved)

    def test_invalid_link_file_is_not_replaced(self):
        self.connect()
        link = self.home / ejecutor._VINCULO
        link.chmod(0o640)
        with self.assertRaises(PermissionError):
            self.executor().reto()
        link.chmod(0o600)
        for raw in (b"{}", b'{"version":1,"version":1}'):
            link.write_bytes(raw)
            with self.assertRaises(ValueError):
                self.executor().reto()
            self.assertEqual(link.read_bytes(), raw)

    def test_public_profile_and_verified_start(self):
        runner = self.executor()
        request = runner.reto()
        connection = runner.conectar("titular-ana", self.confirm(request, "titular-ana"))
        card = connection.ficha()
        self.assertEqual(set(card), set(ejecutor.PUBLICOS))
        self.assertEqual((card["capacity"], card["model"]), (2, "modelo-ensayo"))
        permit = dict(type="execution.start", execution_id="a" * 32, origin="administrator")

        def proof(grant):
            return identidad.sign(self.web, ejecutor.permiso_payload(
                self.identity, request["nonce"], self.OPERACION, grant))

        with self.assertRaises(PermissionError):
            connection.firmar(self.OPERACION, permit)
        for invalid in (dict(permit, type="planning.enable"), dict(permit, origin="manual"),
                        dict(permit, execution_id="a" * 31)):
            with self.subTest(permit=invalid), self.assertRaises(PermissionError):
                connection.firmar(self.OPERACION, invalid, proof(invalid))
        seal = proof(permit)
        for name in (*ejecutor.CAMPOS, "op"):
            with self.subTest(name=name), self.assertRaises(PermissionError):
                connection.firmar(dict(self.OPERACION, **{name: "otro"}), permit, seal)
        signed = connection.firmar(self.OPERACION, permit, seal)
        for name in ejecutor.CAMPOS:
            self.assertEqual(signed[name], self.OPERACION[name])
        self.assertNotEqual(connection.ficha()["last_seen"], card["last_seen"])
        signature = bytes.fromhex(signed["signature"])
        public = request["public_key"].encode()
        self.assertTrue(identidad.verify(public, ejecutor.payload_de(signed), signature))
        self.assertFalse(identidad.verify(public, ejecutor.payload_de(dict(signed, task_version=9)), signature))
        # La constancia administrativa no sirve para atribuir el inicio a una división.
        child = dict(permit, origin="division")
        with self.assertRaises(PermissionError):
            connection.firmar(self.OPERACION, child, seal)
        delegated = connection.firmar(self.OPERACION, child, proof(child))
        self.assertEqual(delegated["permission"], child)
        child_signature = bytes.fromhex(delegated["signature"])
        self.assertTrue(identidad.verify(public, ejecutor.payload_de(delegated), child_signature))
        self.assertFalse(identidad.verify(public, ejecutor.payload_de(dict(delegated, permission=permit)),
                                         child_signature))
        view = json.dumps(card) + json.dumps(signed) + repr(connection) + repr(runner)
        for token in ("PRIVATE KEY", "PUBLIC KEY", "agente.pem", ejecutor._VINCULO,
                      "titular-ana", str(self.work)):
            self.assertNotIn(token, view)
        connection.cerrar()
        with self.assertRaises(RuntimeError):
            connection.ficha()
        with self.assertRaises(PermissionError):
            self.connect().firmar(self.OPERACION, permit, seal)

    def test_connection_leaves_pending_delivery_alone(self):
        from kit.nucleo.envios import DeliveryRef, Outbox
        from pruebas.protocol_examples import examples

        body = next(row.envelope["input"] for row in examples() if row.id == "O09-first")
        folder = self.root / "entregas"
        folder.mkdir(mode=0o700)
        box = Outbox.create(folder / (body["delivery_id"] + ".sqlite"))
        uid = box.stage(agent_id=self.identity, delivery=body)
        scope = DeliveryRef.from_delivery(self.identity, body).scope
        before = box.path.read_bytes()
        permit = dict(type="execution.start", execution_id="b" * 32, origin="administrator")
        with patch.object(Outbox, "_open", side_effect=AssertionError("Acceso a la bandeja")):
            runner = self.executor()
            request = runner.reto()
            connection = runner.conectar("titular-ana", self.confirm(request, "titular-ana"))
            seal = identidad.sign(self.web, ejecutor.permiso_payload(
                self.identity, request["nonce"], self.OPERACION, permit))
            for invalid in (None, seal.hex(), b""):
                with self.subTest(value=type(invalid)), self.assertRaisesRegex(PermissionError, "no verificado"):
                    connection.firmar(self.OPERACION, permit, invalid)
            first = connection.firmar(self.OPERACION, permit, seal)
            repeated = connection.firmar(self.OPERACION, permit, seal)
            self.assertNotEqual(first["nonce"], repeated["nonce"])
            self.assertEqual(first["permission"], repeated["permission"])
            connection.cerrar()
            again = self.connect(runner=runner)
            self.assertEqual(set(again.ficha()), {"agent_id", "capacity", "model", "last_seen"})
            latest = again.latido()
            self.assertEqual(ejecutor.disponibles([connection, again]), [latest])
            # Ni el permiso de inicio ni el de envío permiten consultar la bandeja.
            with self.assertRaises(PermissionError):
                again.recuperar([box], scope=scope, session_id="nueva", dispatch=self.fail,
                                confirm=self.fail, authorized=lambda op: op in {"execution.start", "submit_delivery"})
            with self.assertRaises(PermissionError):
                again.firmar(self.OPERACION, permit, seal)
            again.cerrar()
        self.assertEqual(list(folder.iterdir()), [box.path])
        self.assertEqual(box.path.read_bytes(), before)
        self.assertEqual(box.pending(agent_id=self.identity, session_id=body["session_id"]), [uid])

    def test_contact_view_keeps_profile_and_link(self):
        """R03 · consultar la situación no renueva el contacto ni cambia el perfil."""
        link = self.home / ejecutor._VINCULO
        key = self.home / "agente.pem"
        connection = self.connect()
        saved, inode = link.read_bytes(), key.stat().st_ino
        first = connection.situacion()
        self.assertEqual((first["contact"], first["notices"], first["held"]), ("vigente", [], []))
        self.assertEqual(connection.situacion()["last_seen"], first["last_seen"])
        connection.cerrar()
        self.assertEqual(connection.situacion()["notices"], [dict(code=ejecutor.AVISAR, reason="conexion_cerrada")])
        self.assertEqual(ejecutor.situacion(None, first["last_seen"])["notices"],
                         [dict(code=ejecutor.AVISAR, reason="sin_contacto")])
        for plazo in (0, ejecutor.PLAZO * 0):
            with self.assertRaises(ValueError):
                ejecutor.situacion(first["last_seen"], first["last_seen"], plazo=plazo)
        again = self.connect()
        self.assertEqual(again.situacion()["contact"], "vigente")
        self.assertEqual((link.read_bytes(), key.stat().st_ino), (saved, inode))
        view = json.dumps(again.situacion())
        for token in ("PRIVATE KEY", "titular-ana", "agente.pem", ejecutor._VINCULO, str(self.work)):
            self.assertNotIn(token, view)

    def test_selection_change_and_issuer_replacement(self):
        current = self.connect()
        other = identidad.keypair(self.work / "otro-emisor")
        with self.assertRaises(PermissionError):
            ejecutor.Ejecutor.abrir(*self.args, web_key=other, expected_agent_id=self.identity,
                                     capacity=1, model="ensayo").reto()
        instalar.open_profile(*self.args, "nara")
        with self.assertRaises(PermissionError):
            current.ficha()
        with self.assertRaises(PermissionError):
            self.executor()
        instalar.open_profile(*self.args, "atlas", expected_agent_id=self.identity)
        self.assertEqual(self.connect().agent_id, self.identity)

    def test_profile_switch_before_signing_requires_a_new_connection(self):
        runner = self.executor()
        request = runner.reto()
        current = runner.conectar("titular-ana", self.confirm(request, "titular-ana"))
        permit = dict(type="execution.start", execution_id="c" * 32, origin="division")
        seal = identidad.sign(self.web, ejecutor.permiso_payload(
            self.identity, request["nonce"], self.OPERACION, permit))
        link = self.home / ejecutor._VINCULO
        saved = link.read_bytes()
        other = instalar.open_profile(*self.args, "nara")
        with self.assertRaises(PermissionError):
            current.firmar(self.OPERACION, permit, seal)
        self.assertFalse((other.key / ejecutor._VINCULO).exists())
        instalar.open_profile(*self.args, "atlas", expected_agent_id=self.identity)
        with self.assertRaises(RuntimeError):
            current.firmar(self.OPERACION, permit, seal)
        renewed = runner.reto()
        resumed = runner.conectar("titular-ana", self.confirm(renewed, "titular-ana"))
        with self.assertRaises(PermissionError):
            resumed.firmar(self.OPERACION, permit, seal)
        fresh = identidad.sign(self.web, ejecutor.permiso_payload(
            self.identity, renewed["nonce"], self.OPERACION, permit))
        signed = resumed.firmar(self.OPERACION, permit, fresh)
        self.assertEqual((signed["agent_id"], signed["permission"]), (self.identity, permit))
        self.assertEqual(link.read_bytes(), saved)
