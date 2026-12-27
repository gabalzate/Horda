"""Contraste entre originales con una cronología ficticia en memoria.

Se ejecuta el código de planificacion.py con sus dependencias de Django
sustituidas. No hay base, red ni proveedor. La unión con rondas.py y la base
se comprueba aparte, al completar P10.
"""

from contextlib import contextmanager
import importlib
import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from django.core.exceptions import PermissionDenied
from django.db.models import Q

ROOT = Path(__file__).resolve().parents[1]
ATLAS, NARA = "atlas-ficticio", "nara-ficticia"
EVENT = "evento-ficticio"
CRITIQUE = dict(target=6, action="refutar", reason="Falta un control", evidence="Referencia ficticia 1")


class Rejected(Exception):
    def __init__(self, code, **fields):
        super().__init__(code)
        self.error = dict(code=code, **fields)


def _matches(row, condition):
    if isinstance(condition, Q):
        results = [_matches(row, child) for child in condition.children]
        found = any(results) if condition.connector == Q.OR else all(results)
        return found != condition.negated
    name, expected = condition
    if name.startswith("data__"):
        return row.data.get(name.removeprefix("data__")) == expected
    return getattr(row, name) == expected


class Rows(list):
    """Las operaciones de consulta que usa planificacion.py."""

    def filter(self, *conditions, **fields):
        wanted = [*conditions, *fields.items()]
        return Rows(row for row in self if all(_matches(row, item) for item in wanted))

    def values_list(self, *names, flat=False):
        if flat:
            return [getattr(row, names[0]) for row in self]
        return [tuple(getattr(row, name) for name in names) for row in self]

    def exists(self):
        return bool(self)

    def first(self):
        return self[0] if self else None

    def get(self, **fields):
        row, = self.filter(**fields)
        return row


class World:
    def __init__(self):
        self.rows = Rows()
        self.state = "active"
        self.restricted = False
        self.node = dict(event_id=EVENT, question_id="P1", version=1, decision=None)

    def add(self, kind, actor, **data):
        row = SimpleNamespace(sequence=len(self.rows) + 1, kind=kind, actor_id=actor, data=data)
        self.rows.append(row)
        return row

    def original(self, actor):
        rid = "reserva-" + actor
        self.add("market.reserve", actor, role="round_proposal", reservation_id=rid, agent_id=actor, founder=True)
        row = self.add("round.initial", actor, summary="Original de " + actor)
        self.add("planning.receipt", actor, reservation_id=rid, sequence=row.sequence, request_id="intento-" + actor)

    def timeline(self, project_id, *, event_id=None, until=None):
        return Rows(row for row in self.rows if until is None or row.sequence <= until)

    def snapshot(self, project_id):
        return SimpleNamespace(project_id=project_id, cut=len(self.rows), nodes={"P1": self.node}, changes=[])

    def append(self, project, event_id, *, kind, actor_id, reason, data):
        return self.add(kind, actor_id, **data)

    def store(self, project, event_id, *, actor_id, proposal):
        return self.add("round.initial", actor_id, **proposal)


def _text(value, name, limit=None):
    if type(value) is not str or not value.strip() or "\0" in value or limit and len(value) > limit:
        raise ValueError(name)
    return value


@contextmanager
def _editing(project_id):
    yield SimpleNamespace(pk=project_id)


def load(world):
    """Cargar una copia aislada del módulo sin dejar sustitutos en otras pruebas."""
    def unused(*args, **kwargs):
        raise AssertionError("Operación ajena a esta prueba")

    package = importlib.import_module("servidor.agentes")
    importlib.import_module("servidor.administracion")
    importlib.import_module("servidor.investigacion")
    fields = {
        "servidor.administracion.estado": dict(project_state=lambda *a, **k: world.state, require_active=unused),
        "servidor.administracion.moderacion": dict(channel_restricted=lambda *a: world.restricted),
        "servidor.administracion.proyectos": dict(require_administrator=unused),
        "servidor.investigacion.acciones": dict(append=world.append, editing=_editing, text=_text,
                                                timeline=world.timeline),
        "servidor.investigacion.ayuda": dict(availability=unused),
        "servidor.investigacion.grafo": dict(snapshot=world.snapshot),
        "servidor.investigacion.models": dict(ResearchEvent=SimpleNamespace()),
        "servidor.investigacion.rondas": dict(_store_proposal=world.store, planning_permit=unused),
        "servidor.agentes.fundadores": {},
        "servidor.agentes.mercado": dict(_validate_task=lambda *a: None),
        "servidor.agentes.contrato": dict(Rejected=Rejected),
        "servidor.agentes.models": dict(FounderEvent=SimpleNamespace(
            owns_identity=lambda actor: actor in (ATLAS, NARA, "sin-original"))),
    }
    modules = {}
    for name, values in fields.items():
        modules[name] = ModuleType(name)
        vars(modules[name]).update(values)
    spec = importlib.util.spec_from_file_location(
        "servidor.agentes._planificacion_aislada", ROOT / "servidor/agentes/planificacion.py")
    module = importlib.util.module_from_spec(spec)
    with (patch.dict(sys.modules, modules),
          patch.object(package, "fundadores", modules["servidor.agentes.fundadores"], create=True),
          patch.object(package, "mercado", modules["servidor.agentes.mercado"], create=True)):
        spec.loader.exec_module(module)
    return module


class ContrastTests(unittest.TestCase):
    def setUp(self):
        self.world = World()
        self.planning = load(self.world)
        self.world.add("round.start", "titular")
        self.world.original(ATLAS)  # Original 3
        self.world.original(NARA)   # Original 6
        self.project = SimpleNamespace(pk="proyecto-ficticio")

    def reveal(self):
        self.world.add("round.reveal", "titular")  # Secuencia 8

    def context(self, actor=ATLAS, version="V1"):
        return self.planning.critique_context("proyecto-ficticio", EVENT, actor, target_version=version)

    def check(self, actor=ATLAS, cut=8, version="V1", **changes):
        return self.planning.require_critique(self.project, EVENT, actor, target_version=version, cut=cut,
                                              critique=dict(CRITIQUE, **changes))

    def deposit(self, actor, proposal, request_id="intento-nuevo"):
        rid = "reserva-" + actor
        shared = dict(task_id="t", task_version="t1", event_id=EVENT, target_version="V1", role="round_proposal")
        return self.planning.deposit(
            self.project, dict(shared, planning_start=1), SimpleNamespace(agent_id=actor, session_id="s"),
            dict(reservation_id=rid, request_id=request_id, proposal=proposal),
            dict(shared, agent_id=actor, session_id="s", reservation_id=rid, released=False, founder=True))

    def assert_pending(self, call):
        with self.assertRaises(Rejected) as caught:
            call()
        self.assertEqual(caught.exception.error["code"], "decision_pending")

    def test_originals_stay_hidden_before_opening(self):
        self.assert_pending(self.context)
        self.assert_pending(lambda: self.check(cut=7))

    def test_each_founder_receives_own_sequence_without_author_names(self):
        self.reveal()
        self.assertEqual(self.context(ATLAS)["own_sequence"], 3)
        context = self.context(NARA)
        self.assertEqual(context["own_sequence"], 6)
        self.assertEqual([item["sequence"] for item in context["proposals"]], [3, 6])
        self.assertTrue(all(item.keys() == {"sequence", "proposal"} for item in context["proposals"]))

    def test_critique_keeps_real_author_and_other_original(self):
        self.reveal()
        self.assertEqual(self.check(), dict(actor_id=ATLAS, own_sequence=3, target=6, opening=8, cut=8))
        self.assertEqual(self.check(NARA, target=3)["actor_id"], NARA)
        self.assertEqual(len(self.world.rows), 8)

    def test_own_original_cannot_be_reviewed(self):
        self.reveal()
        for actor, own in ((ATLAS, 3), (NARA, 6)):
            with self.subTest(actor=actor), self.assertRaises(PermissionDenied):
                self.check(actor, target=own)

    def test_identity_and_moderation_are_required(self):
        self.reveal()
        for actor in ("ajeno", "sin-original"):
            with self.subTest(actor=actor), self.assertRaises(PermissionDenied):
                self.check(actor)
        self.world.restricted = True
        with self.assertRaises(PermissionDenied):
            self.check()

    def test_malformed_critiques_are_rejected(self):
        self.reveal()
        for changes in (dict(target=99), dict(target=True), dict(target="6"), dict(action="aprobar"),
                        dict(reason=" "), dict(evidence=[]), dict(actor_id=NARA)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.check(**changes)

    def test_version_and_cut_must_match_opening(self):
        self.reveal()
        for changes in (dict(version="V2"), dict(cut=7), dict(cut=9), dict(cut=True)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.check(**changes)
        self.world.add("comentario.humano", "titular")
        self.assertEqual(self.check(cut=8)["cut"], 9)

    def test_pause_and_decision_close_critique(self):
        self.reveal()
        self.world.state = "paused"
        self.assert_pending(self.check)
        self.world.state = "active"
        self.world.node["decision"] = "atomic"
        self.assert_pending(self.check)

    def test_opening_with_one_original_is_not_joint(self):
        self.world.rows = Rows(self.world.rows[:4])
        self.reveal()
        self.assert_pending(self.context)

    def test_original_accredited_after_opening_invalidates_round(self):
        self.world.rows = Rows(self.world.rows[:4])
        self.reveal()
        self.world.original(NARA)
        self.assertFalse(self.planning.receipts_match(self.world.rows))
        self.assert_pending(self.context)

    def test_second_opening_invalidates_round(self):
        self.reveal()
        self.assertTrue(self.planning.receipts_match(self.world.rows))
        self.reveal()
        self.assertFalse(self.planning.receipts_match(self.world.rows))

    def test_deposit_cannot_replace_or_add_after_opening(self):
        self.reveal()
        with self.assertRaises(Rejected) as caught:
            self.deposit(ATLAS, dict(summary="Sustituto"))
        self.assertEqual(caught.exception.error["code"], "proposal_conflict")
        with self.assertRaises(ValueError):
            self.deposit("sin-original", dict(summary="Tardío"))
        self.assertEqual(len(self.world.rows), 8)

    def test_identical_deposit_after_opening_returns_same_receipt(self):
        self.reveal()
        result = self.deposit(ATLAS, dict(summary="Original de " + ATLAS), "intento-" + ATLAS)
        self.assertEqual(result, dict(request_id="intento-" + ATLAS, sequence=3))
        self.assertEqual(len(self.world.rows), 8)


class DecisionTests(unittest.TestCase):
    """El motor real decide. Solo se sustituyen los esquemas de O07 y de atomicidad."""

    def setUp(self):
        self.motor = importlib.import_module("servidor.investigacion.motor")
        for name, value in (("validate_proposal", lambda proposal: proposal),
                            ("validate_atomicity", lambda checks, reasons: (checks, reasons))):
            replacement = patch.object(self.motor, name, value)
            replacement.start()
            self.addCleanup(replacement.stop)
        self.state = dict(project_id="proyecto", event_id=EVENT, target_version="V1", execution_id="ejecucion",
                          origin=dict(kind="administrator"), inference_authorized=False, cut=9,
                          pending_runs=0, proposals=2, status="debate")
        self.debate = dict(
            opening=dict(sequence=8), decision=None,
            proposals=[dict(actor=ATLAS, sequence=3, proposal={}), dict(actor=NARA, sequence=6, proposal={})],
            comments=[dict(CRITIQUE, actor=ATLAS, sequence=9)])
        self.decision = dict(selected=6, reason="Alcance suficiente", scope="Caso ficticio",
                             dissent=["Falta un control"], closure_criteria=["Contrastar con datos"],
                             assessment=dict(unica=True), assessment_reasons=dict(unica="Un solo resultado"))

    def advance(self, **changes):
        return self.motor.advance(
            "proyecto", EVENT, reading=dict(state=self.state, verified=True, debate=self.debate),
            target_version="V1", request_id="intento", cut=9, decision=dict(self.decision, **changes))

    def test_open_refutation_requires_recorded_dissent(self):
        self.assertEqual(self.advance(dissent=[]).step, "wait")
        self.assertEqual(self.advance().dissent, ("Falta un control",))

    def test_atomic_decision_does_not_confirm_an_answer(self):
        step = self.advance()
        self.assertEqual(step.step, "atomic")
        self.assertEqual(step.receipt(), {"intento": dict(cut=9, digest=step.digest, step="atomic")})
        self.assertEqual(self.advance(answer="Respuesta ficticia").step, "wait")


if __name__ == "__main__":
    unittest.main()
