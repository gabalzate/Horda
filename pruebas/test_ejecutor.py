"""J07, J18 y J26 · Conexión, originales y recuperación con el kit instalado en un directorio privado."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from importlib.util import find_spec
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from uuid import uuid4

from kit import cliente, ejecutor, planificar
from kit.adaptadores import entrada, modelos
from kit.nucleo import envios, identidad, instalar
from kit.nucleo.propuestas import validate_proposal
from pruebas.protocol_examples import examples
from pruebas.test_propuestas import current as propuesta_v2, previous as propuesta_anterior

# F18B · datos ficticios del encargo O07 y del permiso de ensayo.
ESPECIFICOS = ["Delimitar el caso ficticio", "Comparar dos fuentes ficticias"]
VISTA = dict(status="open", project_id="sala", channel_id="rama", role="round_proposal",
             background="Contexto ficticio del encargo", task_id="tarea", task_version="t3",
             question_id="P1", target_version="V2", criteria="Criterio ficticio verificable",
             text="¿Pregunta ficticia?", estimated_minutes=30, estimated_tokens=2000, margin=10,
             general_objective="Objetivo general ficticio", specific_objectives=ESPECIFICOS)
PERMISO = dict(status="open", inference_authorized=False, origin=dict(kind="administrator", depth=0),
               question_id="P1", project_id="sala", event_id="rama", target_version="V2", task_id="tarea",
               task_version="t3", execution_id="e" * 32,
               limits=dict(estimated_minutes=30, estimated_tokens=2000, margin=10))
USO = dict(input_tokens=120, cache_tokens=0, output_tokens=80)


class Anfitrion:
    """Reclamación de ensayo: persiste el intento y lo entrega una sola vez por solicitud."""

    def __init__(self, holder_id, events):
        self.holder_id, self.events, self.saved = holder_id, events, {}

    def __call__(self, project_id, *, request_id):
        if request_id in self.saved:
            self.events.append(("repetido", request_id))
            return None
        scope = {k: PERMISO[k] for k in modelos._SCOPE}
        attempt = SimpleNamespace(state="enviando", holder_id=self.holder_id, request_id=request_id,
                                  reservation_id=f"reserva-{len(self.saved) + 1}",
                                  run_id=f"corrida-{len(self.saved) + 1}", permission_sequence=1, **scope)
        self.saved[request_id] = attempt
        self.events.append(("persistido", attempt.run_id, attempt.reservation_id))
        return attempt


class Doble:
    """Proveedor local sustituible. Nunca abre conexiones."""
    local_only, provider, model = True, "ensayo", "ensayo-1"

    def __init__(self, events, reply=None, fail=None):
        self.events, self.reply, self.fail, self.requests = events, reply, fail, []

    def complete(self, request):
        self.requests.append(request)
        self.events.append(("inferencia", request["run_id"]))
        if self.fail is not None:
            raise self.fail
        if callable(self.reply):
            return self.reply(request)
        keys = ("request_id", "run_id", "permission_sequence", "model")
        return dict({k: request[k] for k in keys}, provider=self.provider, usage=dict(USO),
                    output=dict(proposal=propuesta_v2()))


class Recuperable(Doble):
    """Doble que además consulta por identificador una respuesta ya emitida."""

    def __init__(self, events, **options):
        super().__init__(events, **options)
        self.stored, self.lookups = None, []

    def retrieve(self, correlation):
        self.lookups.append(correlation)
        self.events.append(("consulta", correlation["run_id"]))
        return self.stored(correlation) if callable(self.stored) else None


def emitida(correlation):
    return dict(correlation, provider="ensayo", usage=dict(USO), output=dict(proposal=propuesta_v2()))


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.issuer = self.directory / "emisor"
        self.web_key = identidad.keypair(self.issuer)
        self.identities = planificar.install(self.directory)
        self.agent = self.identities["Atlas"]
        self.now = datetime(2030, 1, 1, tzinfo=UTC)
        self.runner = self.open(self.agent)

    def clock(self, delta=0):
        return (self.now + timedelta(seconds=delta)).isoformat()

    def open(self, fingerprint):
        return planificar.open_runner(self.directory, "atlas", fingerprint, web_key=self.web_key,
                                      capacity=2, model="ensayo-1", clock=self.clock)

    def connect(self, holder="titular-ana"):
        request = self.runner.reto()
        self.assertEqual(set(request), {"agent_id", "nonce", "public_key", "proof"})
        public = request["public_key"].encode("ascii")
        self.assertEqual(identidad.fingerprint(public), self.agent)
        self.assertTrue(identidad.verify(public, ejecutor.prueba_payload(self.agent, request["nonce"]),
                                        bytes.fromhex(request["proof"])))
        payload = ejecutor.constancia_payload(holder, self.agent, request["nonce"])
        return request, self.runner.conectar(holder, identidad.sign(self.issuer, payload))

    def test_planificador_reabre_solo_el_perfil_acreditado(self):
        self.assertEqual(len(set(self.identities.values())), 5)
        for missing in (None, "", "  "):
            with self.assertRaises(ValueError):
                self.open(missing)
        with self.assertRaises(PermissionError):
            self.open(self.identities["Nara"])
        first, connection = self.connect()
        home = self.directory / "kit/agentes/atlas/identidad"
        link = (home / "vinculo.json").read_bytes()
        key = (home / "agente.pem").stat().st_ino
        with self.assertRaises(PermissionError):
            self.connect("titular-bruno")
        self.assertTrue(connection.disponible())
        op = dict(project_id="sala", event_id="rama", target_version="V2",
                  task_id="tarea", task_version="t3", op="reserve_task")
        grant = dict(type="execution.start", execution_id="a"*32, origin="division")
        proof = identidad.sign(self.issuer, ejecutor.permiso_payload(self.agent, first["nonce"], op, grant))
        signed = connection.firmar(op, grant, proof)
        self.assertEqual({k: signed[k] for k in op}, op)
        second, current = self.connect()
        with self.assertRaises(RuntimeError):
            connection.latido()
        with self.assertRaises(PermissionError):
            current.firmar(op, grant, proof)
        self.assertEqual(ejecutor.disponibles([connection, current]), [current.ficha()])
        self.assertNotEqual(first["nonce"], second["nonce"])
        current.cerrar()
        self.assertFalse(ejecutor.disponibles([connection, current]))
        self.runner = self.open(self.agent)
        third, reopened = self.connect()
        self.assertEqual(first["public_key"], third["public_key"])
        self.assertEqual((home / "agente.pem").stat().st_ino, key)
        self.assertEqual((home / "vinculo.json").read_bytes(), link)
        self.assertEqual(reopened.ficha(), dict(agent_id=self.agent, capacity=2, model="ensayo-1",
                                                last_seen=self.clock()))
        wire = json.dumps([first, second, third, signed, reopened.ficha()])
        for forbidden in ("PRIVATE KEY", "titular-ana", "agente.pem", "vinculo.json", str(self.directory)):
            self.assertNotIn(forbidden, wire)

    def test_fecha_futura_no_oculta_otro_contacto_del_mismo_perfil(self):
        _, connection = self.connect()
        card = connection.ficha()
        for change in (dict(holder="titular-ana"), dict(secret="ficticio"), dict(capacity=True),
                       dict(last_seen="2030-01-01T00:00:00"), dict(model=""), dict(agent_id="")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                cliente.runner_card(card | change)
        valid, future, old, lost = [dict(card, last_seen=self.clock(n)) for n in (-10, 10, -20, -91)]
        lost["agent_id"] = self.identities["Nara"]
        for contacts in ([future, old, valid, lost], [lost, valid, old, future]):
            self.assertEqual(cliente.available_runners(contacts, now=self.clock()), [valid])

    def test_consultar_no_renueva_ni_reabre_el_contacto(self):
        _, connection = self.connect()
        self.now += timedelta(seconds=50)
        card = connection.latido()
        self.assertEqual(card["last_seen"], self.clock())
        self.now += timedelta(seconds=90)
        self.assertEqual(ejecutor.disponibles([connection]), [card])
        self.now += timedelta(seconds=1)
        with self.assertRaises(ConnectionError):
            connection.latido()
        self.assertFalse(connection.disponible())
        self.now -= timedelta(seconds=2)
        self.assertEqual(ejecutor.disponibles([connection]), [])
        _, current = self.connect()
        self.assertTrue(current.disponible())
        link = self.directory / "kit/agentes/atlas/identidad/vinculo.json"
        link.chmod(0o640)
        self.assertFalse(current.disponible())
        link.chmod(0o600)
        self.assertFalse(current.disponible())

    def test_corte_consulta_y_acuse_sin_reenviar(self):
        _, first = self.connect()
        cases = {row.id: row for row in examples()}
        body = cases["O09-first"].envelope["input"]
        ref = envios.DeliveryRef.from_delivery(self.agent, body)
        directory = instalar.private(self.directory / "kit/entregas")
        box = envios.Outbox.create(directory / "primera.sqlite")
        box.stage(agent_id=self.agent, delivery=body)
        calls = []

        def interrupt(op, data):
            calls.append(op)
            self.assertEqual(data, body)
            first.cerrar()
            raise ConnectionResetError

        with self.assertRaises(ConnectionResetError):
            box.deliver(agent_id=self.agent, session_id=ref.session_id, delivery_id=ref.delivery_id,
                        authorized=lambda op: op == "submit_delivery", register=lambda _: None,
                        dispatch=interrupt)
        attempt = box.path.read_bytes()
        self.runner = self.open(self.agent)
        _, current = self.connect()
        self.assertEqual(box.path.read_bytes(), attempt)
        access = dict(scope=ref.scope, session_id="nueva", authorized=lambda op: op == "get_outcome")
        dispatch = Mock(side_effect=AssertionError("Consulta indebida"))
        confirm = Mock(side_effect=AssertionError("Acuse indebido"))

        def recover(connection=current, **changes):
            return connection.recuperar([envios.Outbox(box.path)], dispatch=dispatch, confirm=confirm,
                                         **(access | changes))

        with self.assertRaises(RuntimeError):
            recover(first)
        with self.assertRaises(PermissionError):
            recover(scope=replace(ref.scope, agent_id=self.identities["Nara"]))
        with self.assertRaises(PermissionError):
            recover(authorized=lambda op: op == "submit_delivery")
        self.assertIsNone(recover(session_id=ref.session_id))
        self.assertIsNone(recover(scope=replace(ref.scope, task_id="otra")))
        self.assertIsNone(current.recuperar([box, envios.Outbox(box.path)], dispatch=dispatch,
                                            confirm=confirm, **access))
        dispatch.assert_not_called()
        receipt = dict(cases["O10-recorded"].expected["result"], agent_id=self.agent,
                       delivery_sha256=ref.delivery_sha256)

        def query(op, data):
            calls.append(op)
            self.assertEqual(op, "get_outcome")
            self.assertEqual(data, dict(session_id="nueva", delivery_id=ref.delivery_id))
            if reply is receipt:
                # O10 devuelve el recibo cuando ya venció el contacto.
                self.now += timedelta(seconds=91)
            return reply

        dispatch.side_effect = query
        reply = dict(error=dict(code="outcome_unavailable"))
        with self.assertRaises(envios.OutcomeUnavailable):
            recover()
        reply = dict(delivery_id=ref.delivery_id, reception="pending")
        self.assertIsNone(recover())
        self.assertEqual(box.awaiting_outcome(**access), [ref.delivery_id])
        confirm.assert_not_called()
        reply = receipt
        with self.assertRaises(ConnectionError):
            recover()
        confirm.assert_not_called()
        self.assertFalse(current.disponible())
        self.assertEqual(box.awaiting_outcome(**access), [])
        self.assertEqual(box.awaiting_ack(**access), [ref.delivery_id])
        pending = box.local_receipt(scope=ref.scope, session_id=ref.session_id, delivery_id=ref.delivery_id)
        self.assertEqual((pending["receipt_id"], pending["delivery_sha256"]),
                         (receipt["receipt_id"], ref.delivery_sha256))
        _, renewed = self.connect()
        confirm.side_effect = ConnectionResetError
        with self.assertRaises(ConnectionResetError):
            recover(renewed, session_id="renovada")
        self.assertEqual(box.awaiting_ack(**access), [ref.delivery_id])
        renewed.cerrar()
        _, resumed = self.connect()
        confirm.side_effect = lambda r: dict(receipt_id=r["receipt_id"], delivery_id=r["delivery_id"])
        self.assertIsNone(recover(resumed, session_id="ultima", delivery_id="otro-envio"))
        saved = recover(resumed, session_id="ultima", delivery_id=ref.delivery_id)
        self.assertEqual(saved, pending)
        self.assertEqual(saved, box.local_receipt(scope=ref.scope, session_id=ref.session_id,
                                                  delivery_id=ref.delivery_id))
        self.assertEqual((saved["session_id"], saved["agent_id"]), (ref.session_id, self.agent))
        self.assertIsNone(recover(resumed, session_id="ultima"))
        self.assertEqual(calls, ["submit_delivery"] + ["get_outcome"] * 3)
        self.assertEqual(box.awaiting_ack(**access), [])
        self.assertEqual(confirm.call_count, 2)

    # F18B · adaptador O07 conectado al ejecutor, la identidad, el planificador y la entrada.

    def perfil(self, name, holder):
        fingerprint = self.identities[name]
        runner = planificar.open_runner(self.directory, name.lower(), fingerprint, web_key=self.web_key,
                                        capacity=2, model="ensayo-1", clock=self.clock)
        request = runner.reto()
        payload = ejecutor.constancia_payload(holder, fingerprint, request["nonce"])
        return fingerprint, runner.conectar(holder, identidad.sign(self.issuer, payload))

    def brief(self, **changes):
        return cliente.round_brief("sala", "rama", lambda *_: dict(VISTA, **changes))

    def test_atribucion_y_alcance_de_cada_perfil(self):
        for name, holder in (("Atlas", "titular-ana"), ("Nara", "titular-nara")):
            with self.subTest(perfil=name):
                agent, connection = self.perfil(name, holder)
                events = []
                provider, claim = Doble(events), Anfitrion(agent, events)
                result = connection.proponer(provider, claim, self.brief(), permission=dict(PERMISO),
                                             request_id=f"solicitud-{name}")
                self.assertEqual(result["state"], "completed")
                self.assertEqual(events, [("persistido", "corrida-1", "reserva-1"), ("inferencia", "corrida-1")])
                self.assertEqual(result["attribution"], dict(
                    request_id=f"solicitud-{name}", run_id="corrida-1", permission_sequence=1, model="ensayo-1",
                    provider="ensayo", agent_id=agent, adapter_version=modelos.ADAPTER_VERSION))
                self.assertEqual(result["accounting"], dict(measured=USO, pending=False, measured_origin="provider"))
                self.assertEqual(result["reservation_id"], "reserva-1")
                response = result["response"]
                self.assertEqual((response["request_id"], response["run_id"], response["reservation_id"]),
                                 (f"solicitud-{name}", "corrida-1", "reserva-1"))
                self.assertEqual(response["proposal"]["schema_version"], 2)
                self.assertEqual(response["proposal"]["activities"], propuesta_v2()["activities"])
                sent = provider.requests[0]
                self.assertEqual(sent["output_format"], dict(contract="O07 round_proposal", schema_version=2))
                self.assertEqual(sent["input"]["objective"]["specific"], ESPECIFICOS)
                wire = json.dumps(sent, ensure_ascii=False)
                for forbidden in (holder, agent, "PRIVATE KEY", str(self.directory)):
                    self.assertNotIn(forbidden, wire)
                # Un intento de otro perfil no se infiere con esta identidad.
                other = self.identities["Nara" if name == "Atlas" else "Atlas"]
                stranger = Doble([])
                with self.assertRaises(PermissionError):
                    connection.proponer(stranger, Anfitrion(other, []), self.brief(),
                                        permission=dict(PERMISO), request_id="ajena")
                self.assertEqual(stranger.requests, [])
                self.assertEqual(connection.situacion()["held"], ["reserva-1"])
                connection.cerrar()
                with self.assertRaises(RuntimeError):
                    connection.proponer(Doble([]), Anfitrion(agent, []), self.brief(),
                                        permission=dict(PERMISO), request_id="cerrada")

    def test_incierto_retiene_la_reserva_sin_repetir_ni_inventar_uso(self):
        agent, connection = self.perfil("Atlas", "titular-ana")
        without_usage = lambda r: {k: r[k] for k in ("request_id", "run_id", "permission_sequence", "model")}
        foreign = lambda r: dict(without_usage(r), provider="otro", usage=dict(USO))
        for reply, fail in ((None, ConnectionResetError()), (without_usage, None), (foreign, None)):
            with self.subTest(reply=reply, fail=fail):
                events = []
                provider, claim = Doble(events, reply=reply, fail=fail), Anfitrion(agent, events)
                rid = f"incierta-{uuid4()}"
                result = connection.proponer(provider, claim, self.brief(), permission=dict(PERMISO),
                                             request_id=rid)
                self.assertEqual(result["state"], "uncertain")
                self.assertIsNone(result["response"])
                self.assertEqual(result["reservation_id"], "reserva-1")
                self.assertEqual(result["accounting"], dict(measured=None, pending=True, measured_origin=None))
                self.assertIsNone(connection.proponer(provider, claim, self.brief(), permission=dict(PERMISO),
                                                      request_id=rid))
                self.assertEqual(len(provider.requests), 1)
                self.assertEqual(events.count(("repetido", rid)), 0)
                # Otra sesión del mismo perfil recibe None del anfitrión y tampoco llama.
                _, resumed = self.perfil("Atlas", "titular-ana")
                self.assertIsNone(resumed.proponer(provider, claim, self.brief(), permission=dict(PERMISO),
                                                   request_id=rid))
                self.assertEqual(len(provider.requests), 1)
                self.assertEqual(events[-1], ("repetido", rid))
                connection = resumed

    def test_una_llamada_por_sesion(self):
        agent, connection = self.perfil("Atlas", "titular-ana")
        seen, views = [], []

        def reentrant(request):
            views.append(connection.situacion())
            try:
                connection.proponer(Doble([]), Anfitrion(agent, []), self.brief(), permission=dict(PERMISO),
                                    request_id="segunda")
            except RuntimeError as exc:
                seen.append(str(exc))
            keys = ("request_id", "run_id", "permission_sequence", "model")
            return dict({k: request[k] for k in keys}, usage=dict(USO), output=dict(proposal=propuesta_v2()))

        result = connection.proponer(Doble([], reply=reentrant), Anfitrion(agent, []), self.brief(),
                                     permission=dict(PERMISO), request_id="primera")
        self.assertEqual(result["state"], "completed")
        self.assertEqual(seen, ["La sesión ya tiene una llamada en curso"])
        # Durante la llamada se muestra una espera con la reserva ya persistida.
        self.assertEqual(views[0]["notices"], [dict(code=ejecutor.ESPERAR, reason="inferencia_en_curso",
                                                    request_id="primera", run_id="corrida-1",
                                                    reservation_id="reserva-1")])
        after = connection.situacion()
        self.assertEqual((after["notices"], after["held"]), ([], ["reserva-1"]))

    def test_reinicio_durante_corte_del_proveedor(self):
        """T019 T020 T029 · último contacto, avisos y recuperación sin repetir ni inventar uso."""
        agent, connection = self.perfil("Atlas", "titular-ana")
        events = []
        claim = Anfitrion(agent, events)
        done = connection.proponer(Doble(events), claim, self.brief(), permission=dict(PERMISO),
                                   request_id="acuse-1")
        self.assertEqual(done["state"], "completed")
        caida = Doble(events, fail=ConnectionResetError())
        result = connection.proponer(caida, claim, self.brief(), permission=dict(PERMISO), request_id="corte-1")
        # Intento y reserva persistidos antes de cada inferencia.
        self.assertEqual(events, [("persistido", "corrida-1", "reserva-1"), ("inferencia", "corrida-1"),
                                  ("persistido", "corrida-2", "reserva-2"), ("inferencia", "corrida-2")])
        self.assertEqual((result["state"], result["response"], result["reservation_id"]),
                         ("uncertain", None, "reserva-2"))
        self.assertEqual(result["accounting"], dict(measured=None, pending=True, measured_origin=None))
        manual = dict(code=ejecutor.MANUAL, reason="resultado_incierto", request_id="corte-1",
                      run_id="corrida-2", reservation_id="reserva-2", resubmit=False, measured=None)
        last = self.clock()
        view = connection.situacion()
        self.assertEqual(view, dict(last_seen=last, contact="vigente", notices=[manual],
                                    held=["reserva-1", "reserva-2"]))
        # Pérdida de contacto: aviso con el último contacto; consultar no lo renueva.
        self.now += timedelta(seconds=91)
        for _ in range(2):
            view = connection.situacion()
            self.assertEqual((view["contact"], view["last_seen"]), ("perdido", last))
            self.assertEqual(view["notices"], [dict(code=ejecutor.AVISAR, reason="contacto_perdido"), manual])
        with self.assertRaises(ConnectionError):
            connection.proponer(caida, claim, self.brief(), permission=dict(PERMISO), request_id="corte-1")
        self.assertEqual(connection.situacion()["notices"][0],
                         dict(code=ejecutor.AVISAR, reason="conexion_cerrada"))
        self.assertEqual(len(caida.requests), 1)
        # Reinicio del ejecutor: la memoria de la sesión se pierde y prevalece el anfitrión.
        _, resumed = self.perfil("Atlas", "titular-ana")
        self.assertEqual(resumed.situacion(), dict(last_seen=self.clock(), contact="vigente", notices=[], held=[]))
        host = {rid: dict(request_id=rid, run_id=a.run_id, reservation_id=a.reservation_id, state=a.state)
                for rid, a in claim.saved.items()}
        host["acuse-1"]["state"] = "acuse_pendiente"  # depositado durante el corte, acuse sin recibir
        view = resumed.situacion(host.values())
        self.assertEqual(view["notices"], [
            dict(code=ejecutor.ESPERAR, reason="recuperar_acuse", request_id="acuse-1", run_id="corrida-1",
                 reservation_id="reserva-1", resubmit=False),
            dict(manual, reason="resultado_desconocido")])
        self.assertEqual(view["held"], ["reserva-1", "reserva-2"])
        retry = Doble(events)
        for rid in ("acuse-1", "corte-1"):
            self.assertIsNone(resumed.proponer(retry, claim, self.brief(), permission=dict(PERMISO),
                                               request_id=rid))
            self.assertEqual(events[-1], ("repetido", rid))
        self.assertEqual(retry.requests, [])
        self.assertEqual([e for e in events if e[0] == "inferencia"], [("inferencia", "corrida-1"),
                                                                        ("inferencia", "corrida-2")])
        # El acuse sigue esperando la reconexión si el contacto vuelve a perderse.
        self.now += timedelta(seconds=91)
        view = resumed.situacion(host.values())
        self.assertEqual([(n["code"], n["reason"]) for n in view["notices"]],
                         [(ejecutor.AVISAR, "contacto_perdido"), (ejecutor.ESPERAR, "acuse_tras_reconectar"),
                          (ejecutor.MANUAL, "resultado_desconocido")])
        _, again = self.perfil("Atlas", "titular-ana")
        host["acuse-1"]["state"] = host["corte-1"]["state"] = "conciliado"
        self.assertEqual(again.situacion(host.values()),
                         dict(last_seen=self.clock(), contact="vigente", notices=[], held=[]))
        # Registros ilegibles del anfitrión no se interpretan como uso cero ni se omiten.
        for bad in (dict(host["acuse-1"], state="pendiente"), dict(host["acuse-1"], run_id=True),
                    {k: v for k, v in host["acuse-1"].items() if k != "reservation_id"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                again.situacion([bad])

    def test_conciliacion_contradictoria_no_oculta_una_reserva(self):
        agent, link = self.perfil("Atlas", "titular-ana")
        rid = "sesión de Atlas"
        link.proponer(Doble([], fail=ConnectionResetError()), Anfitrion(agent, []),
                      self.brief(), permission=PERMISO, request_id=rid)
        pending = dict(request_id=rid, run_id="corrida-1", reservation_id="reserva-1", state="uncertain")
        settled = dict(pending, state="conciliado")
        for conflict in (dict(settled, reservation_id="otra"), dict(settled, run_id="otro"),
                         dict(settled, run_id="otro", reservation_id="otra"),
                         dict(settled, request_id="otra")):
            with self.subTest(conflict=conflict):
                with self.assertRaises(ValueError):
                    link.situacion([conflict])
                for records in ([pending, conflict], [conflict, pending]):
                    with self.assertRaises(ValueError):
                        ejecutor.situacion(self.clock(), self.clock(), intentos=records)
                self.assertEqual(link.situacion()["held"], ["reserva-1"])
        with self.assertRaises(ValueError):
            link.situacion([pending, settled])
        self.assertEqual(link.situacion([pending, pending])["held"], ["reserva-1"])
        self.assertEqual(link.situacion([settled])["held"], [])

    def test_contacto_caduca_durante_la_reserva(self):
        agent, link = self.perfil("Atlas", "titular-ana")
        provider = Doble([])

        def late(*args, **kwargs):
            self.now += timedelta(seconds=91)
            return Anfitrion(agent, [])(*args, **kwargs)

        with self.assertRaises(ConnectionError):
            link.proponer(provider, late, self.brief(), permission=PERMISO, request_id="demora")
        self.assertEqual(provider.requests, [])
        view = link.situacion()
        self.assertEqual(view["held"], ["reserva-1"])
        self.assertEqual([note["code"] for note in view["notices"]], [ejecutor.AVISAR, ejecutor.MANUAL])
        self.assertIsNone(view["notices"][1]["measured"])

    def test_adaptador_conserva_la_consulta_al_repetir_una_solicitud_incierta(self):
        events = []
        provider = Recuperable(events)
        adapter = modelos.ModelAdapter(provider, Anfitrion(self.agent, events), agent_id=self.agent)
        provider.stored = emitida

        def corte(request):
            adapter.recover()  # Todavía no terminó la llamada.
            raise ConnectionResetError()

        provider.reply = corte
        options = dict(permission=PERMISO, request_id="solicitud de ensayo")
        uncertain = adapter.propose(self.brief(), **options)
        self.assertEqual(uncertain["state"], "uncertain")
        self.assertIsNone(adapter.propose(self.brief(), **options))
        self.assertEqual(provider.lookups, [])
        recovered = adapter.recover()
        self.assertEqual(recovered["state"], "completed")
        self.assertEqual(recovered["attribution"], uncertain["attribution"])
        self.assertIsNone(adapter.recover())
        self.assertEqual(events, [("persistido", "corrida-1", "reserva-1"),
                                  ("inferencia", "corrida-1"), ("consulta", "corrida-1")])

    def test_adaptador_conserva_cada_consulta_pendiente_por_identificador(self):
        """J26 · Dos solicitudes inciertas en el mismo adaptador: ninguna pierde su consulta ni se repite."""
        events, calls = [], []
        provider = Recuperable(events, fail=ConnectionResetError())
        host, foreign = Anfitrion(self.agent, events), Anfitrion("otro-titular", [])

        def claim(project_id, *, request_id):
            calls.append(request_id)
            return (foreign if request_id == "ajena" else host)(project_id, request_id=request_id)

        adapter = modelos.ModelAdapter(provider, claim, agent_id=self.agent)
        first = adapter.propose(self.brief(), permission=PERMISO, request_id="A")
        second = adapter.propose(self.brief(), permission=PERMISO, request_id="B")
        self.assertEqual([(r["state"], r["reservation_id"]) for r in (first, second)],
                         [("uncertain", "reserva-1"), ("uncertain", "reserva-2")])
        self.assertEqual(adapter.pending["correlation"]["request_id"], "B")
        # Una reclamación rechazada tras otra incierta no borra ninguna consulta.
        with self.assertRaises(PermissionError):
            adapter.propose(self.brief(), permission=PERMISO, request_id="ajena")
        for rid in ("A", "B"):
            self.assertIsNone(adapter.propose(self.brief(), permission=PERMISO, request_id=rid))
        self.assertEqual(calls, ["A", "B", "ajena"])
        self.assertEqual(provider.lookups, [])
        # Sin identificador es ambiguo: no se consulta nada.
        with self.assertRaises(ValueError):
            adapter.recover()
        self.assertIsNone(adapter.recover("desconocida"))
        self.assertEqual(provider.lookups, [])
        # Sin respuesta disponible, A sigue pendiente. Después, recuperación inversa.
        self.assertIsNone(adapter.recover("A"))
        provider.stored = emitida
        recovered = {rid: adapter.recover(rid) for rid in ("B", "A")}
        for rid, original, run, reservation in (("A", first, "corrida-1", "reserva-1"),
                                                ("B", second, "corrida-2", "reserva-2")):
            with self.subTest(solicitud=rid):
                done = recovered[rid]
                self.assertEqual(done["state"], "completed")
                self.assertEqual(done["attribution"], original["attribution"])
                self.assertEqual(done["accounting"], dict(measured=USO, pending=False, measured_origin="provider"))
                self.assertEqual((done["response"]["request_id"], done["response"]["run_id"],
                                  done["response"]["reservation_id"]), (rid, run, reservation))
        # Cada intento se consume una sola vez; repetir no consulta, no reclama dos veces ni llama.
        for rid in ("A", "B", None):
            self.assertIsNone(adapter.recover(rid))
        self.assertIsNone(adapter.pending)
        self.assertEqual([c["run_id"] for c in provider.lookups], ["corrida-1", "corrida-2", "corrida-1"])
        for rid in ("A", "B"):
            self.assertIsNone(adapter.propose(self.brief(), permission=PERMISO, request_id=rid))
        self.assertEqual(len(provider.requests), 2)
        self.assertEqual([e for e in events if e[0] in ("inferencia", "repetido")],
                         [("inferencia", "corrida-1"), ("inferencia", "corrida-2"),
                          ("repetido", "A"), ("repetido", "B")])

    def test_adaptador_no_entrega_dos_veces_una_consulta_en_curso(self):
        events, nested = [], []
        provider = Recuperable(events, fail=ConnectionResetError())
        adapter = modelos.ModelAdapter(provider, Anfitrion(self.agent, events), agent_id=self.agent)
        options = dict(permission=PERMISO, request_id="A")
        adapter.propose(self.brief(), **options)

        def consultar(correlation):
            # Simular el solapamiento sin depender de la planificación de dos hilos.
            provider.stored = emitida
            nested.append(adapter.recover())
            nested.append(adapter.propose(self.brief(), **options))
            return emitida(correlation)

        provider.stored = consultar
        recovered = adapter.recover("A", project_id="sala")
        self.assertEqual(nested, [None, None])
        self.assertEqual(recovered["accounting"]["measured"], USO)
        self.assertIsNone(adapter.recover("A"))
        self.assertEqual(events, [("persistido", "corrida-1", "reserva-1"),
                                  ("inferencia", "corrida-1"), ("consulta", "corrida-1")])

    def test_adaptador_distingue_la_misma_solicitud_en_dos_proyectos(self):
        events = []
        provider = Recuperable(events, fail=ConnectionResetError())

        def claim(project_id, *, request_id):
            scope = {k: PERMISO[k] for k in modelos._SCOPE}
            scope["project_id"] = project_id
            return SimpleNamespace(state="enviando", holder_id=self.agent, request_id=request_id,
                                   reservation_id=f"reserva-{project_id}", run_id=f"corrida-{project_id}",
                                   permission_sequence=1, **scope)

        adapter = modelos.ModelAdapter(provider, claim, agent_id=self.agent)
        for project in ("sala", "otra"):
            adapter.propose(dict(self.brief(), project_id=project), permission=dict(PERMISO, project_id=project),
                            request_id="común")
        # La vista pública no debe permitir sustituir el turno o la reserva.
        view = adapter.pending
        view["correlation"]["run_id"] = "corrida-sala"
        view["result"]["reservation_id"] = "reserva-sala"
        provider.stored = emitida
        with self.assertRaises(ValueError):
            adapter.recover("común")
        self.assertIsNone(adapter.recover("común", project_id="desconocido"))
        self.assertEqual(provider.lookups, [])
        for project in ("otra", "sala"):
            result = adapter.recover("común", project_id=project)
            response = result["response"]
            self.assertEqual((response["project_id"], response["run_id"], response["reservation_id"]),
                             (project, f"corrida-{project}", f"reserva-{project}"))
            self.assertIsNone(adapter.recover("común", project_id=project))
        self.assertEqual([c["run_id"] for c in provider.lookups], ["corrida-otra", "corrida-sala"])
        self.assertEqual(len(provider.requests), 2)

    def test_recupera_la_respuesta_incierta_por_identificador_sin_otra_llamada(self):
        """J26 · Consultar la llamada ya emitida; nunca reenviar ni reclamar otro turno."""
        agent, connection = self.perfil("Atlas", "titular-ana")
        events = []
        provider, claim = Recuperable(events, fail=ConnectionResetError()), Anfitrion(agent, events)
        rid = "incierta-1"
        result = connection.proponer(provider, claim, self.brief(), permission=dict(PERMISO), request_id=rid)
        self.assertEqual((result["state"], result["reservation_id"]), ("uncertain", "reserva-1"))
        correlation = dict(request_id=rid, run_id="corrida-1", permission_sequence=1, model="ensayo-1")
        # Sin respuesta disponible o con otra correlación, sigue incierta y retenida.
        self.assertIsNone(connection.recuperar_incierta(rid))
        provider.stored = lambda c: dict(emitida(c), run_id="otra")
        self.assertIsNone(connection.recuperar_incierta(rid))
        self.assertIsNone(connection.recuperar_incierta("desconocida"))
        self.assertEqual(provider.lookups, [correlation, correlation])
        self.assertEqual(connection.situacion()["notices"][0]["reason"], "resultado_incierto")
        self.now += timedelta(seconds=30)
        connection.latido()
        provider.stored = emitida
        recovered = connection.recuperar_incierta(rid)
        self.assertEqual(recovered["state"], "completed")
        self.assertEqual(recovered["accounting"], dict(measured=USO, pending=False, measured_origin="provider"))
        response = recovered["response"]
        self.assertEqual((response["request_id"], response["run_id"], response["reservation_id"]),
                         (rid, "corrida-1", "reserva-1"))
        self.assertEqual(recovered["attribution"]["agent_id"], agent)
        # Una sola recuperación; repetir no consulta, no reclama y no llama.
        self.assertIsNone(connection.recuperar_incierta(rid))
        self.assertIsNone(connection.proponer(provider, claim, self.brief(), permission=dict(PERMISO),
                                              request_id=rid))
        self.assertEqual(len(provider.lookups), 3)
        self.assertEqual(len(provider.requests), 1)
        self.assertEqual([e for e in events if e[0] != "consulta"],
                         [("persistido", "corrida-1", "reserva-1"), ("inferencia", "corrida-1")])
        view = connection.situacion()
        self.assertEqual((view["notices"], view["held"]), ([], ["reserva-1"]))
        # Otra sesión no hereda la memoria: prevalece el anfitrión y no hay llamada.
        _, resumed = self.perfil("Atlas", "titular-ana")
        self.assertIsNone(resumed.recuperar_incierta(rid))
        self.assertEqual(len(provider.lookups), 3)

    def test_recupera_en_orden_inverso_sin_mezclar_turnos_ni_mediciones(self):
        _, connection = self.connect()
        events = []
        claim = Anfitrion(self.agent, events)
        provider = Recuperable(events, fail=ConnectionResetError())
        for rid in ("primera", "segunda"):
            connection.proponer(provider, claim, self.brief(), permission=PERMISO, request_id=rid)
        provider.stored = lambda c: dict(emitida(c), request_id="primera")
        self.assertIsNone(connection.recuperar_incierta("segunda"))
        provider.stored = lambda c: dict(emitida(c), usage=dict(USO, output_tokens=True))
        self.assertIsNone(connection.recuperar_incierta("segunda"))
        self.assertEqual([n["measured"] for n in connection.situacion()["notices"]], [None, None])

        usage = dict(input_tokens=100, cache_tokens=20, output_tokens=30)
        provider.stored = lambda c: dict(emitida(c), usage=usage, output={})
        second = connection.recuperar_incierta("segunda")
        self.assertEqual((second["state"], second["response"], second["reservation_id"]),
                         ("invalid_output", None, "reserva-2"))
        self.assertEqual(second["accounting"], dict(measured=usage, pending=False, measured_origin="provider"))
        provider.stored = emitida
        self.assertIsNone(connection.recuperar_incierta("segunda"))
        first = connection.recuperar_incierta("primera")
        self.assertEqual(first["response"]["run_id"], "corrida-1")
        self.assertEqual(first["accounting"]["measured"], USO)
        view = connection.situacion()
        self.assertEqual(view["held"], ["reserva-1", "reserva-2"])
        self.assertEqual([(n["request_id"], n["reason"]) for n in view["notices"]],
                         [("segunda", "conciliar_salida_invalida")])
        self.assertEqual([c["run_id"] for c in provider.lookups], ["corrida-2"] * 3 + ["corrida-1"])
        self.assertEqual(len(provider.requests), 2)

    def test_reconexion_con_respuesta_aun_pendiente(self):
        _, original = self.connect()
        events = []
        provider, claim = Recuperable(events, fail=ConnectionResetError()), Anfitrion(self.agent, events)
        options = dict(permission=PERMISO, request_id="pendiente")
        original.proponer(provider, claim, self.brief(), **options)
        provider.stored = emitida
        _, current = self.connect()
        with self.assertRaises(RuntimeError):
            original.recuperar_incierta("pendiente")
        self.assertIsNone(current.recuperar_incierta("pendiente"))
        self.assertIsNone(current.proponer(provider, claim, self.brief(), **options))
        self.assertEqual(provider.lookups, [])
        self.assertEqual(events, [("persistido", "corrida-1", "reserva-1"),
                                  ("inferencia", "corrida-1"), ("repetido", "pendiente")])

    def test_descarta_la_respuesta_incierta_vencida(self):
        """J26 · Renovar el contacto no amplía el plazo ni autoriza otro cargo."""
        manual = dict(code=ejecutor.MANUAL, reason="resultado_incierto", request_id="vencida",
                      run_id="corrida-1", reservation_id="reserva-1", resubmit=False, measured=None)
        for during in (False, True):
            with self.subTest(durante_la_consulta=during):
                agent, connection = self.perfil("Atlas", "titular-ana")
                provider = Recuperable([], fail=ConnectionResetError())
                result = connection.proponer(provider, Anfitrion(agent, []), self.brief(),
                                             permission=dict(PERMISO), request_id="vencida")
                self.assertEqual(result["state"], "uncertain")

                def late(correlation):
                    self.now += timedelta(seconds=91)
                    return emitida(correlation)

                if during:
                    provider.stored = late
                else:
                    provider.stored = emitida
                    self.now += timedelta(seconds=50)
                    connection.latido()
                    self.now += timedelta(seconds=41)
                self.assertIsNone(connection.recuperar_incierta("vencida"))
                self.assertEqual(len(provider.lookups), int(during))
                self.assertEqual(len(provider.requests), 1)
                if during:
                    self.assertEqual(connection.situacion()["notices"],
                                     [dict(code=ejecutor.AVISAR, reason="contacto_perdido"), manual])
                    with self.assertRaises(ConnectionError):
                        connection.recuperar_incierta("vencida")
                else:
                    view = connection.situacion()
                    self.assertEqual((view["contact"], view["notices"], view["held"]),
                                     ("vigente", [manual], ["reserva-1"]))
                    # Descartada: no vuelve a consultarse aunque siga habiendo contacto.
                    self.assertIsNone(connection.recuperar_incierta("vencida"))
                    self.assertEqual(provider.lookups, [])

    def test_vencer_durante_la_consulta_solo_descarta_el_intento_afectado(self):
        _, connection = self.connect()
        events = []
        provider, claim = Recuperable(events, fail=ConnectionResetError()), Anfitrion(self.agent, events)
        connection.proponer(provider, claim, self.brief(), permission=PERMISO, request_id="A")
        self.now += timedelta(seconds=50)
        connection.latido()
        connection.proponer(provider, claim, self.brief(), permission=PERMISO, request_id="B")

        def late(correlation):
            self.now += timedelta(seconds=41)
            return emitida(correlation)

        provider.stored = late
        self.assertIsNone(connection.recuperar_incierta("A"))
        provider.stored = emitida
        self.assertIsNone(connection.recuperar_incierta("A"))
        self.assertIsNone(connection.proponer(provider, claim, self.brief(), permission=PERMISO, request_id="A"))
        recovered = connection.recuperar_incierta("B")
        self.assertEqual(recovered["response"]["run_id"], "corrida-2")
        self.assertEqual(recovered["accounting"]["measured"], USO)
        view = connection.situacion()
        self.assertEqual((view["contact"], view["held"]), ("vigente", ["reserva-1", "reserva-2"]))
        self.assertEqual(view["notices"], [dict(code=ejecutor.MANUAL, reason="resultado_incierto",
                                                request_id="A", run_id="corrida-1", reservation_id="reserva-1",
                                                resubmit=False, measured=None)])
        self.assertEqual(events, [("persistido", "corrida-1", "reserva-1"), ("inferencia", "corrida-1"),
                                  ("persistido", "corrida-2", "reserva-2"), ("inferencia", "corrida-2"),
                                  ("consulta", "corrida-1"), ("consulta", "corrida-2")])

    def test_descarta_consulta_vencida_sin_datos_aunque_retroceda_el_reloj(self):
        _, connection = self.connect()
        events = []
        provider, claim = Recuperable(events, fail=ConnectionResetError()), Anfitrion(self.agent, events)
        options = dict(permission=PERMISO, request_id="sin datos")
        connection.proponer(provider, claim, self.brief(), **options)
        self.now += timedelta(seconds=50)
        last = connection.latido()["last_seen"]

        def timeout(correlation):
            self.now += timedelta(seconds=41)
            raise TimeoutError()

        provider.stored = timeout
        self.assertIsNone(connection.recuperar_incierta("sin datos"))
        self.now -= timedelta(seconds=2)
        provider.stored = emitida
        self.assertIsNone(connection.recuperar_incierta("sin datos"))
        self.assertIsNone(connection.proponer(provider, claim, self.brief(), **options))
        self.assertEqual(events, [("persistido", "corrida-1", "reserva-1"),
                                  ("inferencia", "corrida-1"), ("consulta", "corrida-1")])
        view = connection.situacion()
        self.assertEqual((view["contact"], view["last_seen"], view["held"]), ("vigente", last, ["reserva-1"]))
        self.assertEqual(view["notices"], [dict(code=ejecutor.MANUAL, reason="resultado_incierto",
                                                request_id="sin datos", run_id="corrida-1",
                                                reservation_id="reserva-1", resubmit=False, measured=None)])

    def test_formato_anterior_y_actividades_por_objetivo(self):
        valid = validate_proposal(propuesta_v2())
        self.assertEqual((valid["schema_version"], valid["activities"]), (2, propuesta_v2()["activities"]))
        item = dict(objective_index=0, text="Actividad", criterion="Criterio")
        broken = [propuesta_v2(activities=[]), propuesta_v2(activities="texto"),
                  propuesta_v2(activities=[dict(item, objective_index=2)]),
                  propuesta_v2(activities=[dict(item, objective_index=-1)]),
                  propuesta_v2(activities=[dict(item, objective_index=True)]),
                  propuesta_v2(activities=[dict(item, objective_index="0")]),
                  propuesta_v2(activities=[dict(item, text="  ")]),
                  propuesta_v2(activities=[dict(item, criterion="")]),
                  propuesta_v2(activities=[{k: v for k, v in item.items() if k != "criterion"}]),
                  propuesta_v2(activities=[dict(item, extra="x")]),
                  propuesta_v2(schema_version=3), propuesta_v2(schema_version="2"),
                  {k: v for k, v in propuesta_v2().items() if k != "schema_version"}]
        for proposal in broken:
            with self.subTest(proposal=proposal), self.assertRaises(ValueError):
                validate_proposal(proposal)
        # El formato anterior no lleva versión. Una versión desconocida sin
        # actividades tampoco puede aprovechar los objetivos del encargo.
        agent, connection = self.perfil("Atlas", "titular-ana")
        for rid, invalid in (("indice", propuesta_v2(specific_objectives=["Uno"])),
                             ("version", dict(propuesta_anterior(), schema_version=3))):
            with self.subTest(caso=rid):
                def bad(request):
                    keys = ("request_id", "run_id", "permission_sequence", "model")
                    return dict({k: request[k] for k in keys}, usage=dict(USO), output=dict(proposal=invalid))

                provider = Doble([], reply=bad)
                options = dict(project_id="sala", event_id="rama", read=lambda *_: dict(VISTA),
                               permission=dict(PERMISO), request_id=rid)
                result = planificar.model_proposal(connection, provider, Anfitrion(agent, []), **options)
                self.assertEqual(result["next_action"]["code"], "revisar")
                out = result["result"]
                self.assertEqual((out["state"], out["response"]), ("invalid_output", None))
                self.assertEqual(out["accounting"], dict(measured=USO, pending=False, measured_origin="provider"))
                retry = planificar.model_proposal(connection, provider, self.fail, **options)
                self.assertIsNone(retry["result"])
                self.assertEqual(len(provider.requests), 1)
        # Un modelo que responde en el formato anterior sigue siendo admitido.
        legacy = lambda r: dict({k: r[k] for k in ("request_id", "run_id", "permission_sequence", "model")},
                                usage=dict(USO), output=dict(proposal=propuesta_anterior()))
        result = connection.proponer(Doble([], reply=legacy), Anfitrion(agent, []), self.brief(),
                                     permission=dict(PERMISO), request_id="anterior")
        self.assertEqual(result["state"], "completed")
        self.assertNotIn("activities", result["response"]["proposal"])

    def test_planificador_reutiliza_la_solicitud_al_recuperar_el_acuse(self):
        agent, connection = self.perfil("Atlas", "titular-ana")
        provider, claim = Doble([]), Mock(side_effect=AssertionError("Reclamación indebida"))
        done = planificar.model_proposal(connection, provider, claim, project_id="sala", event_id="rama",
                                         read=lambda *_: dict(status="already_submitted"),
                                         permission=dict(PERMISO), request_id="original-1")
        self.assertIsNone(done["result"])
        self.assertEqual(done["next_action"]["code"], "recuperar_acuse")
        self.assertEqual(done["receipt_recovery"]["request_id"], "original-1")
        self.assertIs(done["receipt_recovery"]["resubmit"], False)
        waiting = planificar.model_proposal(connection, provider, claim, project_id="sala", event_id="rama",
                                            read=lambda *_: dict(status="paused"),
                                            permission=dict(PERMISO), request_id="original-1")
        self.assertEqual((waiting["result"], waiting["next_action"]["code"]), (None, "esperar"))
        claim.assert_not_called()
        self.assertEqual(provider.requests, [])
        events = []
        opened = planificar.model_proposal(connection, Doble(events), Anfitrion(agent, events),
                                           project_id="sala", event_id="rama", read=lambda *_: dict(VISTA),
                                           permission=dict(PERMISO), request_id="original-1")
        self.assertEqual(opened["result"]["state"], "completed")
        self.assertEqual(opened["result"]["attribution"]["agent_id"], agent)
        self.assertEqual(opened["request_id"], "original-1")
        self.assertEqual(opened["next_action"]["code"], "depositar")
        retry = planificar.model_proposal(connection, provider, claim, project_id="sala", event_id="rama",
                                         read=lambda *_: dict(VISTA), permission=PERMISO, request_id="original-1")
        self.assertEqual(retry["next_action"]["code"], "esperar")
        self.assertIsNone(retry["result"])
        claim.assert_not_called()

    def test_entrada_conserva_el_formato_anterior_y_revisa_la_version_2(self):
        profile = SimpleNamespace(agent_id=self.agent, info=dict(agent_id=self.agent, kit_id="universal",
                                                                 kit_version="1.0.0"))
        offer = dict(project_id="sala", role="round_proposal", task_id="tarea", task_version="t3",
                     target_version="V2", slot_ids=["plaza-1"], question_id="P1", channel_id="rama")
        reservation = dict(role="round_proposal", task_id="tarea", task_version="t3", target_version="V2",
                           slot_id="plaza-1", reservation_id=str(uuid4()),
                           tracking_url=f"/p/sala/seguimiento/{uuid4()}/")

        ack = dict(request_id="solicitud-1", sequence=19)
        call = Mock(return_value=ack)

        def send(proposal, **extra):
            return entrada.round_proposal(profile, session_id="sesion-1", offer=offer, reservation=reservation,
                                          request_id=ack["request_id"], proposal=proposal, call=call, **extra)

        for draft in (propuesta_anterior(), propuesta_v2()):
            self.assertEqual(send(draft), ack)
            self.assertEqual(call.call_args.args[1]["proposal"], draft)
            call.reset_mock()
        offer["specific_objectives"] = ["Uno"]
        with self.assertRaises(ValueError):
            send(propuesta_v2(), specific_objectives=ESPECIFICOS)
        for invalid in (propuesta_v2(specific_objectives=["Uno"]), propuesta_v2(schema_version=3),
                        dict(propuesta_anterior(), schema_version=3)):
            with self.assertRaises(ValueError):
                send(invalid)
        call.assert_not_called()
        for bad in (dict(ack, sequence=True), dict(ack, request_id="otro")):
            call.return_value = bad
            with self.assertRaises(OSError):
                send(propuesta_v2())

    def test_modelo_del_perfil_antes_y_despues_de_reclamar(self):
        agent, connection = self.perfil("Atlas", "titular-ana")
        provider = Doble([])
        provider.model = "distinto"
        claim = Mock()
        with self.assertRaises(PermissionError):
            connection.proponer(provider, claim, self.brief(), permission=PERMISO, request_id="ajeno")
        claim.assert_not_called()

        def cambiar(*args, **kwargs):
            provider.model = "distinto"
            return Anfitrion(agent, [])(*args, **kwargs)

        provider.model = "ensayo-1"
        result = connection.proponer(provider, cambiar, self.brief(), permission=PERMISO, request_id="cambio")
        self.assertEqual((result["state"], result["reservation_id"]), ("uncertain", "reserva-1"))
        self.assertEqual(provider.requests, [])


@unittest.skipUnless(find_spec("django"), "Falta Django")
class PortalRunnerTests(unittest.TestCase):
    def test_perfiles_desde_p1_y_recuperacion(self):
        self.run_steps("inicio", "recuperar")

    def test_reinicio_con_un_acuse_y_una_reserva_incierta(self):
        self.run_steps("corte", "reanudar")

    def run_steps(self, *steps):
        import os
        import subprocess

        with TemporaryDirectory(prefix="ejecutor-") as root:
            for step in steps:
                result = subprocess.run([sys.executable, "-B", "-W", "error", "-m", "pruebas.test_ejecutor",
                                         root, step], text=True, capture_output=True, timeout=60,
                                        env=dict(PATH=os.defpath, TMPDIR=root, LA_HORDA_SOLO_FICTICIOS="1"))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("OK " + step, result.stdout)


def recover_outage(root, admin, control):
    """Reabrir las identidades y el registro real del anfitrión sin renovar la presencia."""
    from pruebas.portal_case import check, client
    from pruebas.test_ejecucion import connections
    from pruebas.test_kit_cliente import LocalProvider
    from servidor.agentes import fundadores, intentos, mercado, planificacion
    from servidor.agentes.models import FounderAttempt, FounderEvent
    from servidor.investigacion.acciones import timeline

    grant = control["grant"]
    pid, eid = grant["project_id"], grant["event_id"]
    rows = timeline(pid)
    check.assertEqual((rows.count(), FounderEvent.objects.count()), (control["events"], control["movements"]))
    profiles = {p["name"]: p for p in fundadores.profiles(user=admin)}
    check.assertEqual({k: p["agent_id"] for k, p in profiles.items()}, control["identities"])
    browser = client()
    browser.force_login(admin)
    page = browser.get("/gestion/fundadores/")
    check.assertEqual(page.status_code, 200)
    attempts = {}
    for name in ("Atlas", "Nara"):
        profile = profiles[name]
        check.assertFalse(profile["online"])
        check.assertEqual(profile["last_seen"], control["contacts"][name])
        check.assertIn(profile["last_seen"], page.content.decode())
        attempt = FounderAttempt.objects.get(project_id=pid, holder_id=profile["agent_id"])
        with check.assertRaises(PermissionError):
            ejecutor.intento_guardado(attempt, agent_id=profiles["Iris"]["agent_id"])
        record = ejecutor.intento_guardado(attempt, agent_id=profile["agent_id"])
        attempts[name] = record
        view = ejecutor.situacion(profile["last_seen"], datetime.now(UTC).isoformat(),
                                  conectado=profile["online"], intentos=[record])
        check.assertEqual(view["held"], [attempt.reservation_id])
        check.assertEqual(view["notices"][0]["code"], ejecutor.AVISAR)
        check.assertEqual(view["notices"][1]["reason"],
                          "acuse_tras_reconectar" if name == "Atlas" else "resultado_incierto")
        check.assertFalse(view["notices"][1]["resubmit"])
        message = ejecutor.texto_situacion(view)
        for text in (profile["last_seen"], attempt.request_id, "Vuelve a conectar",
                     "consulta el acuse" if name == "Atlas" else "Uso desconocido"):
            check.assertIn(text, message)
        check.assertNotIn(profile["agent_id"], message)
    links = connections(root, control["identities"], admin, lambda: datetime.now(UTC).isoformat())
    for name, record in attempts.items():
        link = links[name]
        session = mercado.Session(link.agent_id, name, frozenset({"planning"}), 60, 100)
        uid = dict(session=session, request_id=record["request_id"])
        notice, = link.situacion([record])["notices"]
        provider = LocalProvider()
        provider.model = link.ficha()["model"]
        if name == "Nara":
            check.assertEqual((notice["code"], notice["measured"]), (ejecutor.MANUAL, None))
            check.assertEqual(record["reservation_id"], control["held"])
            check.assertIsNone(intentos.recuperar_acuse(pid, **uid))
            check.assertIsNone(link.proponer(provider, lambda p, **kw: intentos.reclamar_intento(
                p, session=session, **kw), control["brief"], permission=grant, request_id=record["request_id"]))
            check.assertIsNone(FounderAttempt.objects.get(request_id=record["request_id"]).usage)
        else:
            check.assertEqual(notice["reason"], "recuperar_acuse")
            result = planificar.model_proposal(
                link, provider, check.fail, project_id=pid, event_id=eid, permission=grant,
                read=lambda p, e: planificacion.assignment(p, e, link.agent_id), request_id=record["request_id"])
            check.assertEqual(result["receipt_recovery"]["request_id"], uid["request_id"])
            for changed in (True, False):
                check.assertEqual(intentos.recuperar_acuse(pid, **uid), control["acks"][name])
                check.assertIs(intentos.conciliar_intento(pid, **uid, **control[name]), changed)
            saved = FounderAttempt.objects.get(request_id=record["request_id"])
            check.assertEqual(link.situacion([ejecutor.intento_guardado(saved, agent_id=link.agent_id)])["held"], [])
            saved.usage = {"source": "adapter", "state": "measured"}
            with check.assertRaises(ValueError):
                ejecutor.intento_guardado(saved, agent_id=link.agent_id)
        check.assertEqual(provider.requests, [])
    settlement = FounderEvent.objects.get(kind="settle")
    check.assertEqual(settlement.data["run_id"], attempts["Atlas"]["run_id"])
    check.assertEqual((rows.count(), FounderEvent.objects.count()), (control["events"] + 1, control["movements"] + 1))
    check.assertEqual((rows.last().kind, rows.last().data["entry"]), ("usage.founder", settlement.pk))
    check.assertEqual((FounderAttempt.objects.count(), rows.filter(kind="round.initial").count()), (2, 1))
    balance = fundadores.summary(user=admin)
    check.assertEqual((balance["confirmed_tokens"], balance["reserved_tokens"]), (12, 100))
    print("OK reanudar", pid, eid, control["acks"], control["held"], control["contacts"]["Nara"])


def portal_runner(root, step):
    """Ejecutar fuera de la petición web con dos perfiles y un doble local que recibe solo el encargo."""
    from time import time
    from django.db import connection
    from pruebas.portal_case import activation_id, administrator, check, reconnect, setup, submit
    from pruebas.test_ejecucion import connections
    from pruebas.test_kit_cliente import LocalProvider
    from servidor import portal

    restart = step in ("recuperar", "reanudar")
    (reconnect if restart else setup)(root)
    from django.contrib.auth import get_user_model
    from servidor.administracion.models import Project
    from servidor.agentes import canales, catalogo, fundadores, intentos, mercado, planificacion
    from servidor.agentes.models import FounderAttempt, FounderEvent
    from servidor.investigacion.acciones import timeline

    state = root / "control.json"
    if restart:
        admin = get_user_model().objects.get(username="admin")
        control = json.loads(state.read_text())
        if step == "reanudar":
            return recover_outage(root, admin, control)
        identities, grant = control["identities"], control["grant"]
    else:
        browser, admin = administrator()
        question = f"¿Cuánto tarda el cruce de la laguna ficticia {uuid4().hex[:8]}?"
        path = submit(browser, "/nueva/", dict(activation_id=activation_id(browser.get("/nueva/")),
                                               question=question)).url
        identities = {}
        for name in catalogo.profiles():
            directory = root / "perfiles" / name.lower()
            directory.mkdir(mode=0o700, parents=True)
            client = planificar.distribution(directory)
            identities[name] = client.open_profile(directory / "kit", name.lower()).agent_id
    project = Project.objects.get()
    pid, eid = project.pk, project.root_id
    rows = timeline(pid)

    def post(action, **data):
        response = browser.post("/gestion" + path, dict(action=action, data=data), content_type="application/json",
                                HTTP_X_CSRFTOKEN=browser.cookies[portal.CSRF_COOKIE_NAME].value)
        check.assertEqual(response.status_code, 200, response.content[:200])
        return response.json()

    if not restart:
        now = int(time())
        post("connect_founders", identities=identities, daily_tokens=900, period_start=now-5, period_end=now+3600)
    links = connections(root, identities, admin, lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    if not restart:
        fundadores.record_connections(links, user=admin)
        fields = dict(event_id=eid, target_version="V1", estimated_minutes=6, estimated_tokens=90, margin=10)
        for _ in range(2):
            check.assertEqual(submit(browser, "/gestion" + path + "iniciar/", fields).url,
                              path + "?vista=red&pregunta=P1")
        grant = post("execution_status", event_id=eid)
        check.assertEqual(grant["status"], "open")
        check.assertFalse(grant["inference_authorized"])
        control = dict(identities=identities, grant=grant, acks={})
    check.assertEqual((grant["project_id"], grant["event_id"]), (pid, eid))
    check.assertEqual(rows.filter(kind="market.publish").count(), 1)
    scope = {k: grant[k] for k in intentos.AMBITO}
    for i, name in enumerate(("Atlas", "Nara"), 1):
        link = links[name]
        session = mercado.Session(link.agent_id, name, frozenset({"planning"}), 60, 100)
        uid = dict(session=session, request_id="original-" + name)
        if not restart:
            tech = dict(model="Ensayo", model_version=None, environment_version="1",
                        instructions_version="2", source="agent")
            canales.join_channel(pid, eid, session=session, profile=dict(
                agent_id=link.agent_id, alias=name, technology=tech, kit_version="0.5.0"))

        def claim(project_id, *, request_id):
            # La consulta cuenta sesiones nuevas. Reservar solo después de recibir el encargo.
            check.assertFalse(restart)
            check.assertEqual((project_id, request_id), (pid, uid["request_id"]))
            intentos.iniciar_intento(**scope, **uid, run_id=f"turno-{i}", slot_id=f"slot_{i}")
            return intentos.reclamar_intento(pid, **uid)

        def answer(request):
            check.assertFalse(connection.in_atomic_block)
            saved = FounderAttempt.objects.get(request_id=request["request_id"])
            lease = rows.get(kind="market.reserve", actor_id=link.agent_id)
            check.assertEqual((saved.state, saved.reservation_id, saved.run_id, saved.holder_id),
                              ("enviando", lease.data["reservation_id"], request["run_id"], link.agent_id))
            check.assertEqual(request["input"]["objective"]["question"], question)
            if step == "corte" and name == "Nara":
                check.assertEqual(link.situacion()["notices"][0]["reason"], "inferencia_en_curso")
                raise ConnectionResetError
            reply = LocalProvider.valid(request)
            # Variar el original según el perfil y la pregunta recibida, sin transporte.
            draft = reply["output"]["proposal"]
            draft["specific_objectives"][0] = name + " · " + draft["general_objective"]
            draft["activities"][0]["text"] = draft["specific_objectives"][0]
            return reply

        provider = LocalProvider(answer)
        provider.model = link.ficha()["model"]
        read = Mock(side_effect=lambda p, e: planificacion.assignment(p, e, link.agent_id))
        if step == "corte" and name == "Nara":
            control["brief"] = cliente.round_brief(pid, eid, read.side_effect)
        result = planificar.model_proposal(link, provider, claim,
                                            project_id=pid, event_id=eid, read=read, permission=grant,
                                            request_id=uid["request_id"])
        read.assert_called_once_with(pid, eid)
        if restart:
            check.assertEqual(provider.requests, [])
            check.assertEqual(result["receipt_recovery"]["request_id"], uid["request_id"])
            check.assertEqual(intentos.recuperar_acuse(pid, **uid), control["acks"][name])
            check.assertFalse(intentos.conciliar_intento(pid, **uid, **control[name]))
        else:
            out = result["result"]
            check.assertEqual(len(provider.requests), 1)
            check.assertEqual(out["attribution"]["agent_id"], link.agent_id)
            if step == "corte" and name == "Nara":
                check.assertEqual((out["state"], out["accounting"]["measured"]), ("uncertain", None))
                control["held"] = intentos.marcar_incierto(pid, **uid).reservation_id
                check.assertEqual(link.situacion()["held"], [control["held"]])
                continue
            check.assertEqual(out["state"], "completed")
            # Si la versión cambia entre el kit y el depósito, el servidor
            # tampoco puede interpretarla como un original anterior.
            altered = dict(out["response"]["proposal"], schema_version=3)
            del altered["activities"]
            before = rows.count(), FounderEvent.objects.count()
            with check.assertRaises(ValueError):
                intentos.depositar_respuesta(pid, **uid, response=dict(out["response"], proposal=altered))
            check.assertIsNone(intentos.recuperar_acuse(pid, **uid))
            check.assertIsNone(intentos.reclamar_intento(pid, **uid))
            check.assertEqual((rows.count(), FounderEvent.objects.count()), before)
            ack = intentos.depositar_respuesta(pid, **uid, response=out["response"])
            original = rows.get(kind="round.initial", actor_id=link.agent_id)
            check.assertEqual(original.data, out["response"]["proposal"])
            check.assertEqual(ack, dict(sequence=original.sequence, request_id=uid["request_id"]))
            control["acks"][name] = ack
            control[name] = out["accounting"]["measured"]
            if step != "corte":
                check.assertTrue(intentos.conciliar_intento(pid, **uid, **control[name]))
            check.assertEqual(post("status", event_id=eid)["debate"]["proposals"], [])
    if step == "corte":
        cards = {name: link.ficha() for name, link in links.items()}
        control["contacts"] = {name: card["last_seen"] for name, card in cards.items()}
        fundadores.record_connections(links, user=admin)
        deadline = int(datetime.fromisoformat(control["contacts"]["Nara"]).timestamp()) + 90
        before = {p["name"]: p for p in fundadores.profiles(user=admin, now=deadline)}
        check.assertTrue(before["Nara"]["online"])
        # Conservar las conexiones cerradas en la colección del titular. La
        # última ficha sigue siendo reciente, pero no acredita una sesión viva.
        for link in links.values():
            link.cerrar()
        check.assertEqual(ejecutor.disponibles(links.values()), [])
        check.assertTrue(fundadores.record_connections(links, user=admin))
        check.assertFalse(fundadores.record_connections(links, user=admin))
        with check.assertRaises(ValueError):
            fundadores.record_connections(cards, user=admin)
        check.assertIn("0 / 5 conectados", browser.get("/gestion/fundadores/").content.decode())
        # Leer en el mismo límite de 90 s para descartar la caducidad como causa.
        for profile in fundadores.profiles(user=admin, now=deadline):
            check.assertEqual((profile["online"], profile["capacity"], profile["last_seen"]),
                              (False, 0, control["contacts"][profile["name"]]))
        balance = fundadores.summary(user=admin)
        check.assertEqual((balance["confirmed_tokens"], balance["reserved_tokens"]), (0, 200))
        control.update(events=rows.count(), movements=FounderEvent.objects.count(), question=question)
        state.write_text(json.dumps(control))
        print("OK corte", question, pid, eid, grant["execution_id"], control["acks"], rows.count())
        return
    if not restart:
        cut = post("execution_status", event_id=eid)["cut"]
        post("reveal", event_id=eid, request_id=uuid4().hex, cut=cut, input=dict(reason="Comparar actividades"))
        revealed = post("status", event_id=eid)["debate"]["proposals"]
        check.assertEqual(revealed, [dict(sequence=r.sequence, proposal=r.data)
                                     for r in rows.filter(kind="round.initial")])
        control.update(events=rows.count(), movements=FounderEvent.objects.count(), question=question)
        state.write_text(json.dumps(control))
    check.assertEqual((rows.count(), FounderEvent.objects.count()), (control["events"], control["movements"]))
    check.assertEqual((FounderAttempt.objects.count(), FounderEvent.objects.filter(kind="settle").count()), (2, 2))
    balance = fundadores.summary(user=admin)
    check.assertEqual((balance["confirmed_tokens"], balance["reserved_tokens"]), (24, 0))
    print("OK", step, control["question"], pid, eid, grant["execution_id"], control["acks"], rows.count())


if __name__ == "__main__":
    if sys.argv[-1] in ("inicio", "recuperar", "corte", "reanudar"):
        portal_runner(Path(sys.argv[1]), sys.argv[2])
    else:
        unittest.main()
