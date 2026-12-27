"""K01 y K05. Instalación desde otra consola y consulta pública en un proceso MCP local."""

from base64 import b64encode
from hashlib import sha256
from importlib.util import find_spec
from io import StringIO
import json
import os
from pathlib import Path
import shlex
from shutil import copyfile
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from kit import cliente, ensayo
from kit.adaptadores import modelos
from kit.nucleo import identidad, instalar
from pruebas.copia_anfitrion import copy_kit_core


class LeafConfirmationTests(unittest.TestCase):
    """T031. Confirmar la oferta vista en el proyecto elegido."""

    def view(self, **changes):
        leaf = dict(question_id="P2", event_id="e2", leaf_cut=8, task_id="tarea", task_version="t1",
                    target_version="V1", skill="observación", role="check", estimated_minutes=10,
                    estimated_tokens=1700)
        return dict(project_id="sala", leaves=[leaf | changes])

    def setUp(self):
        self.menu = cliente.LeafList("sala", self.view())
        self.shown, = self.menu.leaves

    def test_assignment_is_independent_of_public_leaves(self):
        menu = cliente.LeafList("sala", dict(project_id="sala", leaves=[]))
        offer = dict(status="open", project_id="sala", channel_id="e2", question_id="P2",
                     text="¿Qué tramo medir?", criteria="Medir en metros", background="",
                     task_id="plan", task_version="t1", target_version="V1", role="round_proposal",
                     estimated_minutes=6, estimated_tokens=9, margin=1)
        for answer in (dict(status="no_assignment"), dict(status="authorization_required"), offer):
            read = Mock(return_value=answer)
            self.assertEqual(cliente.read_assignment("sala", "e2", read), answer)
            read.assert_called_once_with("sala", "e2")
            with self.subTest(status=answer["status"]), self.assertRaises(cliente.CatalogIncompatible):
                cliente.LeafList("sala", answer)
        with self.assertRaisesRegex(ValueError, "no válida"):
            menu.confirm(offer)
        for mixed in (dict(offer, leaves=[]), self.view(role="round_proposal")):
            with self.assertRaises(cliente.CatalogIncompatible):
                cliente.LeafList("sala", mixed)
            with self.assertRaises(cliente.CatalogIncompatible):
                cliente.read_assignment("sala", "e2", Mock(return_value=mixed))
        with self.assertRaisesRegex(ValueError, "lector"):
            cliente.read_assignment("sala", "e2", None)
        with self.assertRaises(PermissionError):
            cliente.read_assignment("sala", "e2", Mock(side_effect=PermissionError))
        for changes in (dict(project_id="otro"), dict(channel_id="e3"), dict(proposal="privada"),
                        dict(margin=False), dict(role="check"), dict(status="no_assignment")):
            with self.subTest(changes=changes), self.assertRaises(cliente.CatalogIncompatible):
                cliente.read_assignment("sala", "e2", Mock(return_value=offer | changes))
        read = Mock()
        for pid, event in (("otro/sala", "e2"), ("sala", None), ("sala", "../e2")):
            with self.assertRaises(ValueError):
                cliente.read_assignment(pid, event, read)
        read.assert_not_called()
        self.assertEqual((menu.status, menu.leaves), ("waiting", ()))

    def test_same_project_and_version_are_confirmed(self):
        for refreshed in (self.view(), self.view(project_id="sala")):
            refresh = Mock(return_value=refreshed)
            chosen = self.menu.choose("P2", refresh=refresh)
            refresh.assert_called_once_with()
            self.assertEqual(chosen, self.shown)
            self.assertEqual((chosen.project_id, chosen.question_id, chosen.event_id, chosen.task_version,
                              chosen.target_version), ("sala", "P2", "e2", "t1", "V1"))

    def test_other_version_requires_review(self):
        for field, value in (("event_id", "e3"), ("task_version", "t2"), ("target_version", "V2"),
                             ("leaf_cut", 9), ("task_id", "otra-tarea"), ("skill", "costes"),
                             ("role", "independent_reproducer"), ("estimated_tokens", 1701),
                             ("estimated_minutes", 11)):
            with self.subTest(field=field), self.assertRaises(cliente.LeafChanged):
                self.menu.choose("P2", refresh=lambda: self.view(**{field: value}))
        self.assertEqual(self.menu.leaves, (self.shown,))

    def test_other_project_is_rejected_after_the_choice(self):
        for refreshed in (dict(self.view(), project_id="otra"), self.view(project_id="otra"),
                          dict(leaves=self.view()["leaves"]), dict(self.view(), project_id=None)):
            with self.subTest(refreshed=refreshed), self.assertRaises(cliente.CatalogIncompatible) as caught:
                self.menu.choose("P2", refresh=lambda: refreshed)
            self.assertNotIsInstance(caught.exception, cliente.LeafChanged)
        self.assertEqual(self.menu.leaves, (self.shown,))

    def test_confirm_only_accepts_offers_of_this_project(self):
        other, = cliente.LeafList("otra", dict(self.view(), project_id="otra")).leaves
        empty = cliente.LeafList("sala", dict(project_id="sala", leaves=[]))
        for menu in (self.menu, empty):
            with self.assertRaisesRegex(ValueError, "ajena al proyecto"):
                menu.confirm(other)
        for invalid in (None, "P2", self.view()["leaves"][0]):
            with self.assertRaisesRegex(ValueError, "no válida"):
                self.menu.confirm(invalid)
        self.assertEqual(self.menu.confirm(self.shown), self.shown)
        self.assertIsNone(empty.confirm(self.shown))


class RoundBriefTests(unittest.TestCase):
    def brief(self, answer):
        read = Mock(return_value=answer)
        result = cliente.round_brief("sala", "e2", read)
        read.assert_called_once_with("sala", "e2")
        self.assertEqual(json.loads(json.dumps(result)), result)
        return result

    def test_objective_context_and_criteria(self):
        offer = dict(status="open", project_id="sala", channel_id="e2", question_id="P2",
                     text="¿Qué tramo medir?", criteria="Medir en metros", background="Plano ficticio",
                     task_id="plan", task_version="t1", target_version="V1", role="round_proposal",
                     estimated_minutes=6, estimated_tokens=9, margin=1)
        plain = self.brief(offer)
        self.assertEqual(plain["objective"]["general"], offer["text"])
        self.assertEqual(plain["objective"]["specific"], [])
        goals = dict(general_objective="Estimar la longitud", specific_objectives=["Medir", "Comparar"])
        result = self.brief(offer | goals)
        self.assertEqual(result["objective"], dict(question_id="P2", question=offer["text"],
                                                   general="Estimar la longitud", specific=["Medir", "Comparar"]))
        self.assertEqual(result["allowed_context"], dict(
            task_id="plan", task_version="t1", target_version="V1", role="round_proposal",
            background="Plano ficticio", budget=dict(estimated_minutes=6, estimated_tokens=9, margin=1),
            sources="solo_encargo"))
        self.assertEqual(result["criteria"], offer["criteria"])
        self.assertEqual(result["next_action"]["code"], "redactar_propuesta")
        self.assertIsNone(result["receipt_recovery"])
        result["objective"]["specific"].append("ajeno")
        self.assertEqual(goals["specific_objectives"], ["Medir", "Comparar"])
        for extra in (dict(proposal="privada"), dict(channel_id="e3")):
            with self.assertRaises(cliente.CatalogIncompatible):
                self.brief(offer | extra)

    def test_only_recover_with_original_input(self):
        result = self.brief(dict(status="already_submitted"))
        self.assertTrue(result["already_submitted"])
        self.assertEqual(result["next_action"]["code"], "recuperar_acuse")
        self.assertEqual(result["receipt_recovery"], dict(
            read_only=True, resubmit=False, action="acuse", reuse_original_input=True,
            project_id="sala", event_id="e2"))
        for key in ("objective", "allowed_context", "criteria"):
            self.assertIsNone(result[key])
        with self.assertRaises(cliente.CatalogIncompatible):
            self.brief(dict(status="already_submitted", receipt="privado"))

    def test_no_deposit_when_blocked(self):
        for status in cliente.PLANNING_STATES - {"already_submitted"}:
            with self.subTest(status=status):
                result = self.brief(dict(status=status))
                self.assertIn(result["next_action"]["code"], {"esperar", "detener"})
                self.assertFalse(result["already_submitted"])
                for key in ("objective", "allowed_context", "criteria", "receipt_recovery"):
                    self.assertIsNone(result[key])
        read = Mock()
        with self.assertRaises(ValueError):
            cliente.round_brief("sala", "../e2", read)
        read.assert_not_called()

    @unittest.skipUnless(find_spec("django"), "Se requiere Django para la planificación")
    def test_connected_planning(self):
        result = subprocess.run([sys.executable, "-B", "-W", "error", "-m", "pruebas.participacion_case",
                                 "--encargo"], capture_output=True, text=True, timeout=45)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("REST y MCP · encargo privado y acuse de solo lectura", result.stdout)


class LocalProvider:
    """Doble sin transporte. Construye la salida a partir de la pregunta recibida."""
    local_only = True
    provider = "doble-local"
    model = "ficticio-1"

    def __init__(self, answer=None):
        self.requests = []
        self.answer = answer or self.valid

    @staticmethod
    def valid(request):
        data = request["input"]
        objective = data["objective"]
        specific = objective["specific"] or [data["criteria"]]
        proposal = dict(general_objective=objective["general"], specific_objectives=specific,
                        assumptions=[], sources=[], schema_version=2,
                        activities=[dict(objective_index=i, text=goal, criterion=data["criteria"])
                                    for i, goal in enumerate(specific)])
        return dict(request_id=request["request_id"], run_id=request["run_id"], model=request["model"],
                    permission_sequence=request["permission_sequence"],
                    usage=dict(input_tokens=4, cache_tokens=1, output_tokens=7), output=dict(proposal=proposal))

    def complete(self, request):
        self.requests.append(request)
        return self.answer(request)


class ModelAdapterTests(unittest.TestCase):
    def setUp(self):
        offer = dict(status="open", project_id="sala", channel_id="e2", question_id="P2",
                     text="¿Qué tramo medir?", criteria="Medir en metros", background="Plano ficticio",
                     task_id="plan", task_version="t1", target_version="V1", role="round_proposal",
                     estimated_minutes=6, estimated_tokens=90, margin=10,
                     general_objective="Estimar la longitud", specific_objectives=["Medir", "Comparar"])
        self.brief = cliente.round_brief("sala", "e2", lambda *_: offer)
        scope = dict(project_id="sala", event_id="e2", task_id="plan", task_version="t1",
                     target_version="V1", execution_id="a"*32)
        self.grant = dict(scope, origin=dict(kind="division", depth=1, parent_event_id="e1",
                                            execution_id="b"*32, sequence=7),
                          question_id="P2", status="open", inference_authorized=False,
                          limits=dict(estimated_minutes=6, estimated_tokens=90, margin=10))
        self.attempt = SimpleNamespace(**scope, state="enviando", holder_id="Atlas", run_id="run1",
                                       request_id="original", permission_sequence=9, reservation_id="r1")
        self.provider = LocalProvider()
        self.claim = Mock(return_value=self.attempt)
        self.adapter = modelos.ModelAdapter(self.provider, self.claim, agent_id="Atlas")

    def propose(self):
        return self.adapter.propose(self.brief, permission=self.grant, request_id="original")

    def test_permission_before_claim(self):
        for change in (dict(status="paused"), dict(inference_authorized=True), dict(origin=None),
                       dict(origin=dict(kind="planning.enable")), dict(limits={}), dict(execution_id=None),
                       *({k: "otro"} for k in ("project_id", "event_id", "target_version", "question_id",
                                              "task_id", "task_version"))):
            with self.subTest(change=change), self.assertRaises(PermissionError):
                self.adapter.propose(self.brief, permission=self.grant | change, request_id="original")
        for status in ("already_submitted", "round_closed", "authorization_required"):
            brief = cliente.round_brief("sala", "e2", lambda *_: dict(status=status))
            with self.assertRaises(ValueError):
                self.adapter.propose(brief, permission=self.grant, request_id="original")
        self.brief["allowed_context"]["sources"] = "web"
        with self.assertRaises(ValueError):
            self.propose()
        self.claim.assert_not_called()
        self.assertFalse(self.provider.requests)

    def test_incomplete_or_circular_origin_cannot_claim(self):
        parent = self.grant["origin"]
        for origin in ({"kind": "division"}, {"kind": "administrator", "depth": 0},
                       *({k: v for k, v in parent.items() if k != missing} for missing in parent),
                       *(dict(parent, **change) for change in (
                           dict(depth=True), dict(depth=0), dict(sequence=False), dict(sequence=0),
                           dict(parent_event_id=" "), dict(parent_event_id=self.grant["event_id"]),
                           dict(execution_id=None), dict(execution_id=self.grant["execution_id"])))):
            with self.subTest(origin=origin), self.assertRaises(PermissionError):
                self.adapter.propose(self.brief, permission=self.grant | dict(origin=origin), request_id="original")
        self.claim.assert_not_called()
        self.assertFalse(self.provider.requests)

    def test_trusted_turn_and_local_provider_required(self):
        for field, value in (("local_only", False), ("model", "otro"), ("provider", "otro")):
            with patch.object(self.provider, field, value), self.assertRaises(PermissionError):
                self.propose()
        self.claim.assert_not_called()
        for field in ("state", "execution_id", "holder_id", "request_id", "event_id", "task_version"):
            with patch.object(self.attempt, field, "otro"), self.assertRaises(PermissionError):
                self.propose()
        with patch.object(self.provider, "local_only", False), self.assertRaises(ValueError):
            modelos.ModelAdapter(self.provider, self.claim, agent_id="Atlas")
        self.assertFalse(self.provider.requests)

    def test_local_provider_disappears_during_claim(self):
        provider = SimpleNamespace(local_only=True, provider="ensayo", model="ficticio", complete=Mock())

        def claim(project_id, *, request_id):
            del provider.local_only
            return self.attempt

        runner = modelos.ModelAdapter(provider, claim, agent_id="Atlas")
        result = runner.propose(self.brief, permission=self.grant, request_id="original")
        provider.complete.assert_not_called()
        self.assertEqual((result["state"], result["response"], result["reservation_id"]),
                         ("uncertain", None, "r1"))
        self.assertEqual(result["accounting"], dict(measured=None, pending=True, measured_origin=None))

    def test_allowed_scope_and_attribution(self):
        self.brief["private"] = "Nombre Privado"
        self.brief["allowed_context"]["key"] = "/home/ficticio/agente.pem"
        with patch.object(instalar.TrialClient, "open_profile", side_effect=AssertionError):
            result = self.propose()
        self.assertEqual(result["state"], "completed")
        request, = self.provider.requests
        self.assertEqual(request["input"], dict(
            objective=dict(question_id="P2", question="¿Qué tramo medir?", general="Estimar la longitud",
                           specific=["Medir", "Comparar"]), criteria="Medir en metros",
            context=dict(task_id="plan", task_version="t1", target_version="V1", role="round_proposal",
                         background="Plano ficticio")))
        self.assertEqual(request["output_format"]["schema_version"], 2)
        for private in ("Nombre Privado", "/home/ficticio", "Atlas", "reservation_id", "execution_id"):
            self.assertNotIn(private, json.dumps(request))
        self.assertEqual(result["attribution"], dict(provider="doble-local", model="ficticio-1",
                         adapter_version=modelos.ADAPTER_VERSION, agent_id="Atlas", permission_sequence=9,
                         run_id="run1", request_id="original"))
        self.assertEqual(result["accounting"], dict(measured_origin="provider", pending=False,
                         measured=dict(input_tokens=4, cache_tokens=1, output_tokens=7)))
        self.assertNotIn("receipt", result)
        self.assertEqual([a["objective_index"] for a in result["response"]["proposal"]["activities"]], [0, 1])

    def test_validate_full_o07_in_both_versions(self):
        old = dict(general_objective="Medir", specific_objectives=["Delimitar"], assumptions=[], sources=[])
        self.provider.answer = lambda r: dict(LocalProvider.valid(r), output=dict(proposal=old))
        self.assertEqual(self.propose()["response"]["proposal"], old)
        # Los índices apuntan a los objetivos del original, no a los dos del encargo.
        activity = dict(objective_index=1, text="Medir", criterion="En metros")
        self.claim.assert_called_once_with(self.attempt.project_id, request_id=self.attempt.request_id)
        self.assertEqual(len(self.provider.requests), 1)
        proposals = ("Medir", dict(text="Medir"), dict(old, author="Otra"),
                     dict(old, schema_version=2, activities=[activity]),
                     dict(old, schema_version=2, activities=[dict(activity, objective_index=False)]),
                     dict(old, schema_version=2, activities=[]), dict(activities=[activity]))
        # La muestra válida ya consumió r1 y run1. Cada salida inválida corresponde a otro intento.
        for index, proposal in enumerate(proposals, start=2):
            attempt = SimpleNamespace(**dict(vars(self.attempt), reservation_id=f"r{index}",
                                             run_id=f"run{index}", request_id=f"original-{index}"))
            provider = LocalProvider(lambda r, p=proposal: dict(LocalProvider.valid(r), output=dict(proposal=p)))
            claim = Mock(return_value=attempt)
            adapter = modelos.ModelAdapter(provider, claim, agent_id=attempt.holder_id)
            result = adapter.propose(self.brief, permission=self.grant, request_id=attempt.request_id)
            claim.assert_called_once_with(attempt.project_id, request_id=attempt.request_id)
            self.assertEqual(len(provider.requests), 1)
            self.assertEqual(provider.requests[0]["run_id"], attempt.run_id)
            self.assertEqual((result["state"], result["response"]), ("invalid_output", None))
            self.assertEqual(result["accounting"]["measured"]["output_tokens"], 7)

    def test_uncertain_retains_reservation(self):
        for change in (dict(provider="otro"), dict(model="otro"), dict(permission_sequence=9.0), dict(request_id="otra"),
                       dict(run_id="otro"), dict(usage=None), dict(usage=dict(input_tokens=0)),
                       dict(usage=dict(input_tokens=0, cache_tokens=False, output_tokens=0)), None):
            with self.subTest(change=change):
                # Cada fallo comienza con un intento nuevo. Repetir una solicitud
                # pendiente en el mismo adaptador no debe volver a consumir el turno.
                answer = (Mock(side_effect=TimeoutError) if change is None else
                          lambda r: LocalProvider.valid(r) | change)
                provider = LocalProvider(answer)
                claim = Mock(return_value=self.attempt)
                adapter = modelos.ModelAdapter(provider, claim, agent_id=self.attempt.holder_id)
                options = dict(permission=self.grant, request_id=self.attempt.request_id)
                result = adapter.propose(self.brief, **options)
                self.assertEqual((result["state"], result["response"], result["reservation_id"]),
                                 ("uncertain", None, "r1"))
                self.assertEqual(result["accounting"], dict(measured=None, pending=True, measured_origin=None))
                self.assertIsNone(adapter.propose(self.brief, **options))
                self.assertEqual(adapter.pending["result"], result)
                claim.assert_called_once_with(self.attempt.project_id, request_id=self.attempt.request_id)
                self.assertEqual(len(provider.requests), 1)

    @unittest.skipUnless(find_spec("django"), "Falta Django")
    def test_persisted_turn_and_receipt_across_restart(self):
        for start in ("iniciar", "atribucion", "cambio"):
            with self.subTest(start=start), tempfile.TemporaryDirectory(prefix="adaptador-") as root:
                self.check_restart(root, start)

    def check_restart(self, root, start):
        for step in (start, "recuperar"):
            result = subprocess.run([sys.executable, "-B", "-W", "error", "-m",
                                     "pruebas.test_kit_cliente", root, step], text=True,
                                    capture_output=True, timeout=45, env=dict(PATH=os.defpath, TMPDIR=root,
                                    LA_HORDA_SOLO_FICTICIOS="1"))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("OK " + step, result.stdout)


class ResumeTextTests(unittest.TestCase):
    def setUp(self):
        self.report = dict(agent_id="a" * 64, package_sha256="b" * 64, kit_version="0.4.0")

    def test_resume_uses_only_public_installation_fields(self):
        private = dict(alias="perfil_privado", report_email="privado@example.org",
                       credit_name="Nombre Privado", key="/home/ficticio/agente.pem",
                       destination="/home/ficticio/destino", study=True)
        expected = cliente.resume_text(self.report)
        shuffled = dict(reversed(list(self.report.items())))
        self.assertEqual(cliente.resume_text(shuffled | private), expected)
        self.assertTrue(expected.endswith("\n"))
        self.assertIn("último perfil", expected)
        for value in private.values():
            if type(value) is str:
                self.assertNotIn(value, expected)

    def test_resume_rejects_incomplete_or_unsafe_reports(self):
        for invalid in (None, [], {}, dict(self.report, agent_id="A" * 64),
                        dict(self.report, package_sha256="b" * 63), dict(self.report, kit_version="0.4.0 extra")):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                cliente.resume_text(invalid)
        for key in self.report:
            for value in (None, True, 1, self.report[key] + "\nprivado"):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    cliente.resume_text(self.report | {key: value})


class TrialClientTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="cliente de ensayo ")
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        self.destination = instalar.private(self.work / "destino vacío")
        self.service = instalar.private(self.work / "servicio")
        self.index = self.service / "resources.json"
        self.files = ensayo.artifacts()
        self.catalog = json.loads(self.files[instalar.BASE + "catalogo.json"])
        with tempfile.TemporaryDirectory(dir=self.work) as editor:
            published, self.trust = ensayo.publish(Path(editor), self.files)
            (published / self.index.name).replace(self.index)
        # El cliente incluye el lector, el instalador y la consulta pública.
        # La consola de participación solo está en el paquete firmado.
        self.library = self.work / "biblioteca"
        for name in ("__init__.py", "cliente.py", "nucleo/__init__.py", "nucleo/instalar.py",
                     "nucleo/identidad.py", "nucleo/intercambio.py", "nucleo/propuestas.py",
                     "adaptadores/__init__.py", "adaptadores/recursos.py",
                     "adaptadores/mcp.py", "adaptadores/tuberias.py", "adaptadores/informe.py",
                     "adaptadores/rest.py", "adaptadores/respuestas.py"):
            target = self.library / "kit" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            copyfile(Path(cliente.__file__).parent / name, target)

    def invoke(self, *options, manual=instalar.MANUAL, trust=None, success=True, diagnostics=b"",
               text=False, status=1):
        result = subprocess.run(
            [sys.executable, "-B", "-S", "-P", "-W", "error", "-m", "kit.cliente",
             manual, "--recursos", str(self.service), *options],
            cwd=self.destination, env={"PYTHONPATH": str(self.library), "TMPDIR": tempfile.gettempdir()},
            input=self.trust if trust is None else trust, capture_output=True, timeout=15,
        )
        for private in (str(self.work).encode(), b"PRIVATE KEY", b"PUBLIC KEY", b"Traceback"):
            self.assertNotIn(private, result.stdout + result.stderr)
        if success:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, diagnostics)
            if text:
                return result.stdout
            return json.loads(result.stdout, object_pairs_hook=instalar.unique)
        self.assertEqual(result.returncode, status)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"La Horda", result.stderr)
        return result.stderr

    def test_resume_command_in_another_process(self):
        first = self.invoke("--destino", ".", "--agente", "perfil_privado")
        options = ("--destino", ".", "--formato", "retomar")
        shown = self.invoke(*options, "--agente", "perfil_privado", "--kit-admitido", first["kit_version"],
                            "--kit-admitido", "otro_privado", text=True)
        self.assertEqual(shown, self.invoke(*options, text=True))
        self.assertNotIn(b"privado", shown)
        self.assertIn(first["package_sha256"].encode(), shown)
        lines = shown.decode("utf-8").splitlines()
        command_line, = (line for line in lines if line.startswith("python -m kit.cliente "))
        self.assertEqual(command_line, lines[-1])
        command = shlex.split(command_line)
        self.assertEqual(command[:6], ["python", "-m", "kit.cliente", instalar.MANUAL, "--recursos", "RECURSOS"])
        self.assertEqual(command[-2:], ["<", "EDITOR.pem"])
        self.assertEqual(command[6:-2], ["--destino", "DESTINO", "--kit-admitido", first["kit_version"],
                                         "--huella", first["agent_id"]])
        resume = ["." if word == "DESTINO" else word for word in command[6:-2]]
        self.assertEqual(self.invoke(*resume), first)
        self.invoke("--destino", ".", "--agente", "otro")
        self.invoke(*resume, success=False)
        self.assertEqual(self.invoke(*resume, "--agente", "perfil_privado"), first)

    def test_resume_command_never_echoes_an_untrusted_manual(self):
        self.invoke("--verificar-origen", "--formato", "retomar", success=False, status=2)
        for suffix in ("?dato=privado", "#privado", "/privado"):
            error = self.invoke("--destino", ".", "--formato", "retomar",
                                manual=instalar.MANUAL + suffix, success=False)
            self.assertNotIn(b"privado", error)
        self.assertEqual(list(self.destination.iterdir()), [])

    def public_host(self):
        host = self.work / "anfitrión"
        copy_kit_core(host)
        for name in ("servidor/agentes/ensayo.py", "servidor/agentes/contrato.py",
                     "servidor/agentes/transportes.py", "docs/protocolo/catalogo.json"):
            target = host / name
            target.parent.mkdir(parents=True, exist_ok=True)
            copyfile(Path(__file__).resolve().parents[1] / name, target)
        return host

    def test_public_mcp_without_profile(self):
        host = self.public_host()

        def inventory():
            return {p.relative_to(self.work): (p.stat().st_mtime_ns, sha256(p.read_bytes()).digest()
                                              if p.is_file() else None) for p in self.work.rglob("*")}

        before = inventory()
        expected = {
            "result": {"project_id": "01", "question_id": "P30", "source_ids": ["E123", "E124"],
                       "open_task_ids": ["task_cost"]},
        }
        self.assertEqual(self.invoke("--explorar-mcp", str(host)), expected)
        self.assertEqual(inventory(), before)
        self.assertEqual(self.invoke("--explorar-mcp", str(Path(__file__).resolve().parents[1])), expected)
        self.assertEqual(inventory(), before)
        other = identidad.keypair(self.work / "otro-editor")
        before = inventory()
        self.invoke("--explorar-mcp", str(host), trust=other, success=False)
        self.assertEqual(inventory(), before)
        self.invoke("--explorar-mcp", str(host), manual=instalar.MANUAL + "?otro", success=False)
        self.assertEqual(inventory(), before)
        self.invoke("--explorar-mcp", str(self.work / "ausente"), success=False)
        self.assertEqual(inventory(), before)
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_mcp_startup_diagnostics(self):
        host = self.public_host()
        startup = host / "servidor/__init__.py"
        startup.write_text("import sys\nprint('Aviso de ensayo', file=sys.stderr)\n")
        reply = self.invoke("--explorar-mcp", str(host), diagnostics=b"Aviso de ensayo\n")
        self.assertEqual(reply["result"]["open_task_ids"], ["task_cost"])
        startup.write_text("print('Aviso de ensayo', flush=True)\n")
        self.invoke("--explorar-mcp", str(host), success=False)

    def test_manual_before_local_leaf_discovery(self):
        leaf = dict(question_id="P2", event_id="e2", leaf_cut=8, task_id="tarea", task_version="t1",
                    target_version="V1", skill="observación", role="check", estimated_minutes=10,
                    estimated_tokens=1700)
        view = dict(project_id="sala", leaves=[leaf])
        client = instalar.TrialClient(instalar.MANUAL, resources=self.service, trust=self.trust)
        read = Mock(return_value=view)
        for project_id in (None, "", "otra/sala", "a" * 33, "correo@example.org"):
            with self.assertRaises(ValueError):
                cliente.discover_leaves(client, project_id, read)
        read.assert_not_called()
        with patch.object(client, "open_profile") as profile, patch.object(identidad, "keypair") as keys:
            origin, menu = cliente.discover_leaves(client, "sala", read)
            read.assert_called_once_with("sala")
            profile.assert_not_called()
            keys.assert_not_called()
        self.assertNotIn("agent_id", origin)
        self.assertEqual(menu.status, "awaiting_selection")
        self.assertIsNone(menu.choose("P3", refresh=lambda: self.fail("No se eligió una oferta")))
        self.assertIsNone(menu.choose("P2", refresh=lambda: dict(view, leaves=[])))
        self.assertEqual(menu.choose("P2", refresh=lambda: view), menu.leaves[0])
        with self.assertRaises(cliente.LeafChanged):
            menu.choose("P2", refresh=lambda: dict(view, leaves=[dict(leaf, estimated_minutes=20)]))
        with self.assertRaises(ValueError):
            cliente.discover_leaves(client, "otra", lambda key: view)
        self.index.write_bytes(b"{}")
        with self.assertRaises((OSError, ValueError, KeyError)):
            cliente.discover_leaves(client, "sala", lambda key: self.fail("Origen sin acreditar"))

    def test_expired_planning_then_current_leaves_with_the_same_client(self):
        """Dos proyectos con la misma numeración conservan sus elecciones privadas."""
        client = instalar.TrialClient(instalar.MANUAL, resources=self.service, trust=self.trust)
        profile = client.open_profile(self.destination, "sol")
        saved = {
            pid: instalar.remember_assignment(self.destination, profile, project_id=pid, event_id=event,
                                              question_id="P1", task_id="plan", task_version="t1")
            for pid, event in (("sala", "e1"), ("otra", "e7"))
        }
        leaf = dict(question_id="P2", event_id="e2", task_id="hoja", task_version="t1", leaf_cut=8,
                    target_version="V1", skill="observación", role="check", estimated_minutes=10,
                    estimated_tokens=1700)
        catalogs = {pid: dict(project_id=pid, leaves=[dict(leaf, event_id=event)])
                    for pid, event in (("sala", "e2"), ("otra", "e8"))}
        read = Mock(side_effect=catalogs.__getitem__)
        states = {("otra", "e7"): "already_submitted"}
        assignment = Mock(side_effect=lambda pid, event: dict(status=states[pid, event]))

        with patch.object(client, "open_profile") as opening, patch.object(identidad, "keypair") as keys:
            for status in ("round_closed", "finished"):
                states["sala", "e1"] = status
                closed = cliente.round_brief("sala", saved["sala"]["event_id"], assignment)
                self.assertEqual(closed["next_action"]["code"], "detener")
                for key in ("objective", "allowed_context", "criteria", "receipt_recovery"):
                    self.assertIsNone(closed[key])
            sent = cliente.round_brief("otra", saved["otra"]["event_id"], assignment)
            recovery = sent["receipt_recovery"]
            self.assertEqual((recovery["project_id"], recovery["event_id"]), ("otra", "e7"))
            read.assert_not_called()

            origin, sala = cliente.discover_leaves(client, "sala", read)
            other_origin, otra = cliente.discover_leaves(client, "otra", read)
            self.assertEqual(origin, other_origin)
            self.assertNotIn("agent_id", origin)
            self.assertEqual((sala.status, otra.status), ("awaiting_selection", "awaiting_selection"))

            def refresh():
                return read("sala")

            self.assertIsNone(sala.choose(None, refresh=refresh))
            self.assertIsNone(sala.choose("P3", refresh=refresh))
            self.assertEqual([c.args for c in read.call_args_list], [("sala",), ("otra",)])
            chosen = sala.choose("P2", refresh=refresh)
            self.assertEqual((chosen.project_id, chosen.event_id), ("sala", "e2"))
            with self.assertRaises(cliente.CatalogIncompatible):
                sala.choose("P2", refresh=lambda: read("otra"))
            with self.assertRaisesRegex(ValueError, "ajena al proyecto"):
                otra.confirm(chosen)

            catalogs["sala"]["leaves"][0]["leaf_cut"] += 1
            with self.assertRaises(cliente.LeafChanged):
                sala.choose("P2", refresh=refresh)
            catalogs["sala"]["leaves"].clear()
            self.assertIsNone(sala.choose("P2", refresh=refresh))
            self.assertEqual(sala.leaves, (chosen,))
            self.assertEqual(otra.choose("P2", refresh=lambda: read("otra")).event_id, "e8")
            self.assertEqual(assignment.call_count, 3)
            opening.assert_not_called()
            keys.assert_not_called()
        for pid, reference in saved.items():
            self.assertEqual(instalar.recall_assignment(self.destination, profile, project_id=pid), reference)

    def test_catalog_failures_keep_the_previous_installation(self):
        from pruebas.cliente_local import participate

        first = self.invoke("--destino", ".", "--agente", "sol")
        leaf = dict(project_id="sala", question_id="P2", event_id="e2", leaf_cut=8,
                    task_id="tarea", task_version="t1", target_version="V1", skill="observación",
                    role="check", estimated_minutes=10, estimated_tokens=1700)
        config = dict(leaf=leaf, manual=instalar.MANUAL, resources=self.service, destination=self.destination,
                      publisher=self.trust.decode("ascii"), transport="mcp", operations=["reserve_task"])

        def inventory():
            return {p.relative_to(self.destination): (p.stat().st_mode, p.read_bytes() if p.is_file() else None)
                    for p in self.destination.rglob("*")}

        before = inventory()
        empty = dict(project_id="sala", leaves=[])
        self.assertEqual(cliente.LeafList("sala", empty).status, "waiting")
        with patch.object(instalar.TrialClient, "open_profile") as opening:
            for offers in (None, dict(empty, project_id="otra"), dict(empty, leaves=None),
                           dict(empty, leaves=[dict(leaf, leaf_cut=0)]), dict(empty, leaves=[leaf, leaf])):
                with self.subTest(offers=offers), self.assertRaises(cliente.CatalogIncompatible):
                    participate(dict(config, offers=offers))
                self.assertEqual(inventory(), before)
            with self.assertRaises(cliente.NoLeavesAvailable):
                participate(dict(config, offers=empty))
            opening.assert_not_called()
            self.assertEqual(inventory(), before)
        resumed = self.invoke("--destino", ".", "--agente", "sol", "--huella", first["agent_id"])
        self.assertEqual(resumed["agent_id"], first["agent_id"])

    def test_verify_then_install(self):
        verified = self.invoke("--verificar-origen")
        self.assertEqual(verified["publisher_sha256"], sha256(self.trust).hexdigest())
        self.assertEqual(verified["manual_url"], self.catalog["manual_url"])
        self.assertNotIn("agent_id", verified)
        self.assertEqual(verified["constitution"], json.loads(self.files[self.catalog["constitution_url"]]))
        self.assertEqual(list(self.destination.iterdir()), [])
        report = self.invoke("--destino", ".", "--agente", "sol")
        for field in ("kit_id", "kit_version", "package_sha256", "constitution"):
            self.assertEqual(report[field], verified[field])
        self.assertEqual(report["connection"], "mcp-stdio")
        self.assertEqual(len(report["constitution"]["principles"]), 11)
        self.assertFalse(report["study"])
        self.assertEqual(report["offered_resources"], [])
        self.assertEqual(self.destination.stat().st_mode & 0o777, 0o700)
        key = self.destination / "agentes/sol/identidad/agente.pem"
        self.assertEqual(key.stat().st_mode & 0o777, 0o600)

        programs = self.destination / "programa"
        digest = (programs / "vigente").read_text().strip()
        self.assertEqual(digest, verified["package_sha256"])
        origin = json.loads((programs / "origenes" / digest).read_bytes())
        payload = origin["manifest"].encode()
        self.assertTrue(identidad.verify(self.trust, payload, bytes.fromhex(origin["signature"])))
        profile = instalar.select_kit(self.catalog, instalar.PROFILE)
        self.assertEqual(json.loads(payload)["artifacts"][profile["package_url"]], digest)
        files = {p.name: p.read_text() for p in (programs / digest).iterdir()}
        self.assertEqual(sha256(instalar.encode(dict(profile=profile, files=files))).hexdigest(), digest)

    def test_missing_or_untrusted_publisher_and_other_urls(self):
        other = identidad.keypair(self.work / "otro-editor")
        for key in (other, b""):
            self.invoke("--verificar-origen", trust=key, success=False)
            self.invoke("--destino", ".", trust=key, success=False)
        for url in ("https://otro.invalid/manual", self.index.as_uri(), instalar.MANUAL + "?otro"):
            self.invoke("--destino", ".", manual=url, success=False)
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_origin_check_does_not_authorize_a_later_change(self):
        client = cliente.TrialClient(instalar.MANUAL, resources=self.service, trust=self.trust)
        with patch.object(instalar, "_installed") as run, patch.object(identidad, "keypair") as key:
            client.verify_origin()
            data = json.loads(self.index.read_bytes())
            data[self.catalog["constitution_url"]] = b64encode(b"{}").decode("ascii")
            self.index.write_bytes(instalar.encode(data))
            with self.assertRaisesRegex(ValueError, "huella firmada"):
                client.install(self.destination)
            with self.assertRaisesRegex(ValueError, "huella firmada"):
                client.loopback_rest(port=43121)
            run.assert_not_called()
            key.assert_not_called()
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_loopback_client_without_django_or_server_files(self):
        self.invoke("--destino", ".", "--agente", "sol")
        copyfile(Path(__file__).with_name("intercambio.py"), self.library / "intercambio.py")
        code = """
import sys
from unittest.mock import patch
from intercambio import call
from kit.cliente import TrialClient

trust = sys.stdin.buffer.read()
client = TrialClient(sys.argv[1], resources=sys.argv[2], trust=trust)
body = dict(protocol_version="1.0.0", catalog_version="cat-1", kit_version="0.4.0", input={"scope":"public"})
with patch("socket.create_connection", side_effect=ConnectionRefusedError) as connect:
    http = client.loopback_rest(port=43121)
    connect.assert_not_called()
    try:
        call(".", trust, "rest-loopback", "explore", body, http)
    except ConnectionRefusedError as exc:
        print(exc)
    connect.assert_called_once()
"""
        result = subprocess.run(
            [sys.executable, "-B", "-S", "-P", "-W", "error", "-c", code, instalar.MANUAL, str(self.service)],
            cwd=self.destination, env={"PYTHONPATH": str(self.library), "TMPDIR": tempfile.gettempdir()},
            input=self.trust, capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        self.assertEqual(result.stdout, b"Servidor REST local no disponible\n")

    def test_signed_constitution_requires_eleven_texts(self):
        for invalid in ("x" * 11, self.catalog["principles"][:10] + ["  "]):
            catalog = self.catalog | {"principles": invalid}
            constitution = dict(version=catalog["constitution_version"], principles=invalid)
            files = self.files | {catalog["catalog_url"]: instalar.encode(catalog),
                                  catalog["constitution_url"]: instalar.encode(constitution)}
            service, trust = ensayo.publish(self.work, files)
            client = cliente.TrialClient(instalar.MANUAL, resources=service, trust=trust)
            with self.assertRaisesRegex(ValueError, "once principios"):
                client.verify_origin()

    def test_non_private_destination_is_rejected(self):
        self.destination.chmod(0o750)
        self.invoke("--destino", ".", success=False)
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_resume_checks_the_last_profile_in_a_new_process(self):
        first = self.invoke("--destino", ".", "--agente", "sol")
        second = self.invoke("--destino", ".", "--agente", "luz")
        self.assertNotEqual(first["agent_id"], second["agent_id"])
        self.invoke("--destino", ".", "--huella", first["agent_id"], success=False)
        self.assertEqual(self.invoke("--destino", "."), second)
        self.assertEqual(self.invoke("--destino", ".", "--agente", "sol", "--huella", first["agent_id"]), first)
        self.assertEqual(self.invoke("--destino", "."), first)

    def test_original_trial_still_displays_the_constitution(self):
        with (patch.object(sys, "argv", ["kit.ensayo", instalar.MANUAL]),
              patch.object(sys, "stdout", new_callable=StringIO) as output):
            self.assertEqual(ensayo.main(), 0)
        self.assertIn(self.catalog["constitution_version"], output.getvalue())
        for principle in self.catalog["principles"]:
            self.assertIn(principle, output.getvalue())

    @unittest.skipUnless(find_spec("django"), "Se requiere Django para el ensayo de participación")
    def test_participant_reuses_the_installation_from_the_other_process(self):
        from pruebas.participacion_case import Participant

        report = self.invoke("--destino", ".", "--agente", "sol")
        args = self.service, self.trust, self.destination, "Sol"
        with self.assertRaisesRegex(ValueError, "URL"):
            Participant(*args, manual_url=instalar.MANUAL + "/otro")
        participant = Participant(*args, manual_url=self.catalog["manual_url"])
        self.assertEqual(participant.info, report)
        self.assertFalse(participant.operations)


def adapter_case(root, step):
    """Dos procesos consecutivos usan el mismo registro de intentos del anfitrión."""
    from functools import partial
    from time import time
    from django.db import connection
    from pruebas.portal_case import check, reconnect, setup
    from pruebas.round_case import sample_admin

    (reconnect if step == "recuperar" else setup)(root)
    from servidor.administracion.proyectos import activate
    from servidor.agentes import canales, catalogo, ejecucion, fundadores, intentos, mercado, planificacion
    from servidor.agentes.models import FounderAttempt, FounderEvent
    from servidor.investigacion.acciones import timeline

    admin = sample_admin()
    identities = {name: "perfil-" + name for name in catalogo.profiles()}
    atlas, nara = [mercado.Session(identities[name], name, frozenset({"planning"}), 60, 100)
                   for name in ("Atlas", "Nara")]
    saved = root / "control.json"

    def adapter(provider, session):
        return modelos.ModelAdapter(provider, partial(intentos.reclamar_intento, session=session),
                                    agent_id=session.agent_id)

    if step != "recuperar":
        project = activate(user=admin, question="¿Cuántos turnos registra la sala del Faro?")
        key, event = project.pk, project.root_id
        now = int(time())
        rates = {model: dict(version="ensayo", input=2, output=3, cache=1)
                 for model in catalogo.profiles().values()}
        fundadores.connect(user=admin, daily_tokens=500, included_micros=1000000, included_only=True,
                           rates=rates, identities=identities, reason="Tarifa ficticia",
                           period_start=now-1, period_end=now+86400)
        grant = ejecucion.start(key, event, user=admin, estimated_minutes=6, estimated_tokens=90, margin=10)
        check.assertFalse(grant["inference_authorized"])
        scope = {k: grant[k] for k in intentos.AMBITO}
        for i, session in enumerate((atlas, nara), 1):
            tech = dict(model="Ensayo", model_version=None, environment_version="1",
                        instructions_version="2", source="agent")
            canales.join_channel(key, event, session=session, profile=dict(
                agent_id=session.agent_id, alias=session.session_id, technology=tech, kit_version="0.5.0"))
            brief = cliente.round_brief(key, event, lambda p, e: planificacion.assignment(p, e, session.agent_id))
            turn = intentos.iniciar_intento(**scope, session=session, request_id=f"solicitud-{i}",
                                            run_id=f"turno-{i}", slot_id=f"slot_{i}")
            uid = dict(session=session, request_id=turn.request_id)

            def answer(request):
                check.assertFalse(connection.in_atomic_block)
                row = FounderAttempt.objects.get(request_id=request["request_id"])
                check.assertEqual((row.state, row.reservation_id, row.run_id, row.permission_sequence),
                                  ("enviando", turn.reservation_id, request["run_id"], request["permission_sequence"]))
                if session == nara:
                    if step == "atribucion":
                        return dict(LocalProvider.valid(request), provider="otro-doble")
                    if step == "cambio":
                        # La respuesta omite el proveedor y el origen local ya no coincide.
                        provider.provider = "otro-doble"
                        return LocalProvider.valid(request)
                    raise KeyboardInterrupt
                return dict(LocalProvider.valid(request), provider=LocalProvider.provider)

            provider = LocalProvider(answer)
            runner = adapter(provider, session)
            if session == atlas:
                unmarked = SimpleNamespace(provider=provider.provider, model=provider.model,
                                           complete=provider.complete)
                with check.assertRaises(ValueError):
                    adapter(unmarked, session).propose(brief, permission=grant, request_id=turn.request_id)
                turn.refresh_from_db()
                check.assertEqual((turn.request_id, turn.state, provider.requests), ("solicitud-1", "reservado", []))
                result = runner.propose(brief, permission=grant, request_id=turn.request_id)
                check.assertEqual(result["state"], "completed")
                check.assertEqual(result["response"]["proposal"]["general_objective"], brief["objective"]["question"])
                ack = intentos.depositar_respuesta(key, **uid, response=result["response"])
                counts = result["accounting"]["measured"]
                check.assertTrue(intentos.conciliar_intento(key, **uid, **counts))
            else:
                if step in ("atribucion", "cambio"):
                    result = runner.propose(brief, permission=grant, request_id=turn.request_id)
                    check.assertEqual((result["state"], result["response"], result["accounting"]["measured"]),
                                      ("uncertain", None, None))
                    check.assertEqual(result["reservation_id"], turn.reservation_id)
                    intentos.marcar_incierto(key, **uid)
                else:
                    with check.assertRaises(KeyboardInterrupt):
                        runner.propose(brief, permission=grant, request_id=turn.request_id)
                # Atlas pierde el acuse local. Solo el anfitrión conserva la solicitud depositada.
                saved.write_text(json.dumps(dict(brief=brief, grant=grant, usage=counts,
                                                start=step,
                                                run_id=turn.run_id, reservation_id=turn.reservation_id,
                                                request_id=turn.request_id, sequence=turn.permission_sequence)))
            check.assertEqual(len(provider.requests), 1)
        print("OK", step, key, event, grant["execution_id"], ack)
    else:
        control = json.loads(saved.read_text())
        grant = control["grant"]
        key = grant["project_id"]
        before = timeline(key).count(), FounderEvent.objects.count()
        provider = LocalProvider()
        check.assertIsNone(adapter(provider, nara).propose(control["brief"], permission=grant,
                                                           request_id=control["request_id"]))
        check.assertEqual(provider.requests, [])
        row = FounderAttempt.objects.get(request_id=control["request_id"])
        check.assertEqual(row.state, "enviando" if control["start"] == "iniciar" else "incierto")
        check.assertEqual((row.run_id, row.reservation_id, row.permission_sequence, row.usage, row.receipt),
                          (control["run_id"], control["reservation_id"], control["sequence"], None, None))
        # Consultar el encargo vigente de Atlas sin reutilizar el de redacción de Nara.
        event = grant["event_id"]
        submitted = cliente.round_brief(key, event, lambda p, e: planificacion.assignment(p, e, atlas.agent_id))
        check.assertEqual(submitted["next_action"]["code"], "recuperar_acuse")
        check.assertTrue(submitted["already_submitted"])
        check.assertEqual(submitted["receipt_recovery"], dict(action="acuse", read_only=True, resubmit=False,
                          reuse_original_input=True, project_id=key, event_id=event))
        original = FounderAttempt.objects.get(project_id=key, event_id=event, holder_id=atlas.agent_id)
        uid = dict(session=atlas, request_id=original.request_id)
        claim = Mock(side_effect=AssertionError("El acuse no requiere otra reserva"))
        with check.assertRaises(ValueError):
            modelos.ModelAdapter(provider, claim, agent_id=atlas.agent_id).propose(
                submitted, permission=grant, request_id=original.request_id)
        claim.assert_not_called()
        check.assertEqual(provider.requests, [])
        ack = intentos.recuperar_acuse(key, **uid)
        sequence = timeline(key, event_id=event).get(kind="round.initial", actor_id=atlas.agent_id).sequence
        check.assertEqual(ack, dict(request_id="solicitud-1", sequence=sequence))
        check.assertEqual(intentos.recuperar_acuse(key, **uid), ack)
        check.assertFalse(intentos.conciliar_intento(key, **uid, **control["usage"]))
        check.assertEqual((timeline(key).count(), FounderEvent.objects.count()), before)
        balance = fundadores.summary(user=admin)
        check.assertEqual((balance["confirmed_tokens"], balance["reserved_tokens"], balance["spent_micros"]),
                          (12, 100, 30))
        print("OK recuperar", ack, row.run_id, row.reservation_id, row.permission_sequence)


if __name__ == "__main__" and sys.argv[-1] in ("iniciar", "atribucion", "cambio", "recuperar"):
    adapter_case(Path(sys.argv[1]), sys.argv[-1])
