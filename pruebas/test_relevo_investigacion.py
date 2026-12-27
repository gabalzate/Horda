"""La Horda · Contratos descubribles del relevo entre instalaciones."""

from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

from pruebas.relevo_hoja_case import HandoffTests, TrialDestinationTests


__all__ = ["HandoffTests", "LocalFounderHandoffTests", "TrialDestinationTests"]


class LocalFounderHandoffTests(TestCase):
    """El hijo configura Django y crea su base privada; el padre no importa Django."""

    def test_replayed_or_expired_lease_cannot_claim_the_handoff(self):
        self._private_leaf_case("_replayed_or_expired_lease")

    def test_internal_publication_requires_current_ready_leaf(self):
        self._private_leaf_case("_internal_publication")

    def test_absent_readiness_cannot_reopen_a_leaf(self):
        self._private_leaf_case("_unconfirmed_cut")

    def test_single_slot_and_confirmed_reservation(self):
        self._private_leaf_case("_confirmed_reservation")

    def test_crossed_session_rolls_back_and_allows_same_request(self):
        self._private_leaf_case("_crossed_session")

    def test_conflicting_offer_details_roll_back_before_work(self):
        self._private_leaf_case("_conflicting_offer_details")

    def test_delivery_and_usage_survive_draft_changes_and_restart(self):
        self._private_leaf_case("_confirmed_delivery")

    def test_replaced_reproducer_keeps_historical_delivery(self):
        self._private_leaf_case("_replaced_reproducer")

    def test_check_reserved_before_atomic_decision_keeps_historical_delivery(self):
        self._private_leaf_case("_became_atomic")

    def test_check_reserved_on_atomic_leaf_requires_current_leaf(self):
        self._private_leaf_case("_lost_atomicity")

    def test_closed_internal_leaf_cannot_be_reused_as_ordinary_work(self):
        self._private_leaf_case("_closed_internal_leaf")

    def _private_leaf_case(self, case):
        with TemporaryDirectory(prefix="relevo-publicacion-") as temporary:
            root = Path(temporary)
            env = dict(os.environ, TMPDIR=str(root), LA_HORDA_SOLO_FICTICIOS="1",
                       LA_HORDA_BASE_RESERVADA=f"sqlite:{root / 'history.db'}",
                       PYTHONDONTWRITEBYTECODE="1")
            for name in ("DJANGO_SETTINGS_MODULE", "LA_HORDA_ENSAYO", "LA_HORDA_DESTINO_ENSAYO",
                         "LA_HORDA_KIT", "LA_HORDA_PERFILES"):
                env.pop(name, None)
            result = subprocess.run(
                [sys.executable, "-B", "-c",
                 "import sys; from pruebas import test_relevo_investigacion as cases; "
                 "cases._run_leaf_case(getattr(cases, sys.argv[1]))", case],
                cwd=Path(__file__).resolve().parents[1], env=env,
                capture_output=True, text=True, timeout=180)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_explicit_selection_with_both_leaves_in_scope(self):
        with TemporaryDirectory(prefix="relevo-eleccion-") as temporary:
            root = Path(temporary)
            env = dict(os.environ, TMPDIR=str(root), LA_HORDA_SOLO_FICTICIOS="1",
                       LA_HORDA_BASE_RESERVADA=f"sqlite:{root / 'history.db'}",
                       PYTHONDONTWRITEBYTECODE="1")
            for name in ("DJANGO_SETTINGS_MODULE", "LA_HORDA_ENSAYO", "LA_HORDA_DESTINO_ENSAYO",
                         "LA_HORDA_KIT", "LA_HORDA_PERFILES"):
                env.pop(name, None)
            result = subprocess.run(
                [sys.executable, "-B", "-c",
                 "from pruebas.test_relevo_investigacion import _explicit_selection; _explicit_selection()"],
                cwd=Path(__file__).resolve().parents[1], env=env,
                capture_output=True, text=True, timeout=180)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_replaced_check_keeps_original_lease_guards(self):
        with TemporaryDirectory(prefix="relevo-rol-") as temporary:
            root = Path(temporary)
            env = dict(os.environ, TMPDIR=str(root), LA_HORDA_SOLO_FICTICIOS="1",
                       LA_HORDA_BASE_RESERVADA=f"sqlite:{root / 'history.db'}",
                       PYTHONDONTWRITEBYTECODE="1")
            for name in ("DJANGO_SETTINGS_MODULE", "LA_HORDA_ENSAYO", "LA_HORDA_DESTINO_ENSAYO",
                         "LA_HORDA_KIT", "LA_HORDA_PERFILES"):
                env.pop(name, None)
            result = subprocess.run(
                [sys.executable, "-B", "-c",
                 "from pruebas.test_relevo_investigacion import _replaced_check; _replaced_check()"],
                cwd=Path(__file__).resolve().parents[1], env=env,
                capture_output=True, text=True, timeout=180)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_internal_check_and_leaf_share_availability(self):
        with TemporaryDirectory(prefix="relevo-ofertas-") as temporary:
            root = Path(temporary)
            env = dict(os.environ, TMPDIR=str(root), LA_HORDA_SOLO_FICTICIOS="1",
                       LA_HORDA_BASE_RESERVADA=f"sqlite:{root / 'history.db'}",
                       PYTHONDONTWRITEBYTECODE="1")
            for name in ("DJANGO_SETTINGS_MODULE", "LA_HORDA_ENSAYO", "LA_HORDA_DESTINO_ENSAYO",
                         "LA_HORDA_KIT", "LA_HORDA_PERFILES"):
                env.pop(name, None)
            result = subprocess.run(
                [sys.executable, "-B", "-c",
                 "from pruebas.test_relevo_investigacion import _check_offers; _check_offers()"],
                cwd=Path(__file__).resolve().parents[1], env=env,
                capture_output=True, text=True, timeout=180)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_leaf_requires_confirmed_inputs_and_matching_lease(self):
        with TemporaryDirectory(prefix="relevo-plaza-") as temporary:
            root = Path(temporary)
            env = dict(os.environ, TMPDIR=str(root), LA_HORDA_SOLO_FICTICIOS="1",
                       LA_HORDA_BASE_RESERVADA=f"sqlite:{root / 'history.db'}",
                       PYTHONDONTWRITEBYTECODE="1")
            for name in ("DJANGO_SETTINGS_MODULE", "LA_HORDA_ENSAYO", "LA_HORDA_DESTINO_ENSAYO",
                         "LA_HORDA_KIT", "LA_HORDA_PERFILES"):
                env.pop(name, None)
            result = subprocess.run(
                [sys.executable, "-B", "-c",
                 "from pruebas.test_relevo_investigacion import _matching_lease; _matching_lease()"],
                cwd=Path(__file__).resolve().parents[1], env=env,
                capture_output=True, text=True, timeout=180)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_revised_leaf_scope_and_historical_receipt(self):
        with TemporaryDirectory(prefix="relevo-version-") as temporary:
            root = Path(temporary)
            env = dict(os.environ, TMPDIR=str(root), LA_HORDA_SOLO_FICTICIOS="1",
                       LA_HORDA_BASE_RESERVADA=f"sqlite:{root / 'history.db'}",
                       PYTHONDONTWRITEBYTECODE="1")
            for name in ("DJANGO_SETTINGS_MODULE", "LA_HORDA_ENSAYO", "LA_HORDA_DESTINO_ENSAYO",
                         "LA_HORDA_KIT", "LA_HORDA_PERFILES"):
                env.pop(name, None)
            result = subprocess.run(
                [sys.executable, "-B", "-c",
                 "from pruebas.test_relevo_investigacion import _revised_leaf; _revised_leaf()"],
                cwd=Path(__file__).resolve().parents[1], env=env,
                capture_output=True, text=True, timeout=180)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_second_of_two_leaves_handoff_and_recovery(self):
        with TemporaryDirectory(prefix="relevo-segunda-") as temporary:
            root = Path(temporary)
            env = dict(os.environ, TMPDIR=str(root), LA_HORDA_SOLO_FICTICIOS="1",
                       LA_HORDA_BASE_RESERVADA=f"sqlite:{root / 'history.db'}",
                       PYTHONDONTWRITEBYTECODE="1")
            for name in ("DJANGO_SETTINGS_MODULE", "LA_HORDA_ENSAYO", "LA_HORDA_DESTINO_ENSAYO",
                         "LA_HORDA_KIT", "LA_HORDA_PERFILES"):
                env.pop(name, None)
            result = subprocess.run(
                [sys.executable, "-B", "-c",
                 "from pruebas.test_relevo_investigacion import _second_leaf; _second_leaf()"],
                cwd=Path(__file__).resolve().parents[1], env=env,
                capture_output=True, text=True, timeout=180)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_founder_handoff_and_recovery_in_sqlite(self):
        with TemporaryDirectory(prefix="j34-") as temporary:
            root = Path(temporary)
            environment = dict(os.environ)
            for name in ("DJANGO_SETTINGS_MODULE", "LA_HORDA_ENSAYO",
                         "LA_HORDA_DESTINO_ENSAYO", "LA_HORDA_KIT", "LA_HORDA_PERFILES"):
                environment.pop(name, None)
            environment.update(
                TMPDIR=str(root),
                LA_HORDA_BASE_RESERVADA=f"sqlite:{root / 'history.db'}",
                LA_HORDA_SOLO_FICTICIOS="1",
                PYTHONDONTWRITEBYTECODE="1",
                PYTHONWARNINGS="error",
            )
            completed = subprocess.run(
                [sys.executable, "-B", "-m", "pruebas.relevo_hoja_case", "--local"],
                cwd=Path(__file__).resolve().parents[1],
                env=environment,
                text=True,
                capture_output=True,
                timeout=240,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertNotIn("Traceback", completed.stderr)
            self.assertIn(
                "Atlas por REST · Luz por MCP · 1 entrega · 73 tokens externos",
                completed.stdout,
            )
            self.assertTrue((root / "history.db").is_file())

    def test_pending_help_blocks_the_selected_leaf(self):
        with TemporaryDirectory(prefix="relevo-") as temporary:
            root = Path(temporary)
            env = dict(os.environ, TMPDIR=str(root), LA_HORDA_SOLO_FICTICIOS="1",
                       LA_HORDA_BASE_RESERVADA=f"sqlite:{root / 'history.db'}",
                       PYTHONDONTWRITEBYTECODE="1")
            for name in ("DJANGO_SETTINGS_MODULE", "LA_HORDA_ENSAYO", "LA_HORDA_DESTINO_ENSAYO",
                         "LA_HORDA_KIT", "LA_HORDA_PERFILES"):
                env.pop(name, None)
            result = subprocess.run(
                [sys.executable, "-B", "-c",
                 "from pruebas.test_relevo_investigacion import _pending_help; _pending_help()"],
                cwd=Path(__file__).resolve().parents[1], env=env,
                capture_output=True, text=True, timeout=180)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_internal_check_delivery_guards(self):
        with TemporaryDirectory(prefix="relevo-interna-") as temporary:
            root = Path(temporary)
            env = dict(os.environ, TMPDIR=str(root), LA_HORDA_SOLO_FICTICIOS="1",
                       LA_HORDA_BASE_RESERVADA=f"sqlite:{root / 'history.db'}",
                       PYTHONDONTWRITEBYTECODE="1", PYTHONWARNINGS="error")
            for name in ("DJANGO_SETTINGS_MODULE", "LA_HORDA_ENSAYO", "LA_HORDA_DESTINO_ENSAYO",
                         "LA_HORDA_KIT", "LA_HORDA_PERFILES"):
                env.pop(name, None)
            result = subprocess.run(
                [sys.executable, "-B", "-c",
                 "from pruebas.test_relevo_investigacion import _internal_check_guards; "
                 "_internal_check_guards()"],
                cwd=Path(__file__).resolve().parents[1], env=env,
                capture_output=True, text=True, timeout=180)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("Traceback", result.stderr)

    def test_direct_server_guards_leaf_validity_and_source_scope(self):
        with TemporaryDirectory(prefix="relevo-directo-") as temporary:
            root = Path(temporary)
            env = dict(os.environ, TMPDIR=str(root), LA_HORDA_SOLO_FICTICIOS="1",
                       LA_HORDA_BASE_RESERVADA=f"sqlite:{root / 'history.db'}",
                       PYTHONDONTWRITEBYTECODE="1", PYTHONWARNINGS="error")
            for name in ("DJANGO_SETTINGS_MODULE", "LA_HORDA_ENSAYO", "LA_HORDA_DESTINO_ENSAYO",
                         "LA_HORDA_KIT", "LA_HORDA_PERFILES"):
                env.pop(name, None)
            result = subprocess.run(
                [sys.executable, "-B", "-c",
                 "from pruebas.test_relevo_investigacion import _direct_server_guards; "
                 "_direct_server_guards()"],
                cwd=Path(__file__).resolve().parents[1], env=env,
                capture_output=True, text=True, timeout=180)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("Traceback", result.stderr)


def _assert_code(check, error, code):
    """Exigir el motivo del rechazo sin suponer en qué atributo lo guarda el contrato."""
    check.assertIn(code, repr((error.args, vars(error))))


def _run_leaf_case(case):
    from pruebas import portal_case, salas
    from pruebas.relevo_hoja_case import _reserved_db, _same_trial
    from pruebas.round_case import sample_admin

    check = TestCase()
    root = Path(os.environ["TMPDIR"])
    _reserved_db("sqlite", str(root / "history.db"))
    check.assertTrue(root.is_absolute() and root.name.startswith("relevo-publicacion-")
                     and not root.is_symlink() and root.stat().st_uid == os.geteuid())
    check.assertFalse(root.stat().st_mode & 0o077 or any(root.iterdir()))
    portal_case.setup(root)
    from servidor.investigacion.grafo import snapshot

    with _same_trial():
        admin = sample_admin()
        pid = salas.sample(admin, waiting=True).pk
        case(check, root, admin, pid, snapshot(pid))


def _unconfirmed_cut(check, root, admin, pid, graph):
    """Ni el resumen ni O04 pueden suplir la falta de confirmación del corte."""
    from unittest.mock import patch

    from servidor.agentes import mercado
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion.grafo import snapshot

    leaves = mercado.trial_leaves(pid, until=graph.cut, graph=graph)
    work = {node["event_id"]: mercado.LeafWork("costes", 5, 90) for node in leaves.values()}
    mercado.publish_trial_tasks(pid, user=admin, cut=graph.cut, work=work)
    question, node = next(iter(leaves.items()))
    event = node["event_id"]
    graph = snapshot(pid)
    ready, waiting = mercado.market_context(graph)
    session = mercado.Session("externa", "sesion-externa", frozenset({"costes"}), 60, 200,
                              questions=frozenset({question}))
    selection = dict(session=session, task_id=mercado._leaf_id(pid, question))
    check.assertEqual(mercado.select_task(pid, **selection)["event_id"], event)
    missing = {q: branch for q, branch in ready.items() if q != question}
    for state in (None, missing, {**missing, question: {"ready": 1}}):
        with (patch.object(mercado, "market_context", return_value=(state, waiting)),
              patch.object(mercado, "availability", return_value=ready) as reread):
            summary = mercado.offers_at_cut(graph, ready=state, historical=False)
            check.assertEqual(summary[event], dict(published=0, free=0, occupied=0))
            with check.assertRaises(Rejected) as caught:
                mercado.select_task(pid, **selection)
            _assert_code(check, caught.exception, "task_no_longer_open")
            reread.assert_not_called()
    check.assertEqual(mercado.select_task(pid, **selection)["event_id"], event)


def _replayed_or_expired_lease(check, root, admin, pid, graph):
    """O05 debe confirmar la nueva reserva antes de mostrar el paso cedido."""
    from unittest.mock import patch
    from uuid import uuid4

    from kit import planificar
    from pruebas.relevo_hoja_case import run
    from servidor.agentes import hoja_local, mercado
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.turno_local import _Profile
    from servidor.investigacion.acciones import timeline

    leaves = mercado.trial_leaves(pid, until=graph.cut, graph=graph)
    work = {node["event_id"]: mercado.LeafWork("costes", 5, 90) for node in leaves.values()}
    mercado.publish_trial_tasks(pid, user=admin, cut=graph.cut, work=work)
    first, second = root / "origen", root / "sucesora"
    author, successor = (run(folder, "voluntario", guarded=True)["identity"] for folder in (first, second))
    check.assertNotEqual(author, successor)
    filters = dict(project_id=pid, skill="costes", minutes=60, tokens=200)
    leaf = run(first, "hojas", filters, guarded=True)["leaves"][-1]
    origin = dict(leaf=leaf, identity=author, request_id=uuid4().hex,
                  transport="rest", alias="Bruma", minutes=60, tokens=200)
    progress = dict(finding="Medida ficticia", doubt="Escala", source_ids=[], pending=[],
                    next_step="Comparar unidades", reason="Cambio de turno")
    client = planificar._client(first / "distribucion")
    released = hoja_local.participate(client, first / "kit", origin, review=lambda _: True,
                                      work=lambda _: dict(progress=progress))
    rows = timeline(pid, event_id=leaf["event_id"])
    previous = rows.get(kind="market.release", actor_id=author).data["reservation_id"]
    data = dict(origin, identity=successor, alias="Luz", transport="mcp", request_id=uuid4().hex)
    client = planificar._client(second / "distribucion")
    operation = _Profile.operation
    before = _delivery_records(pid)

    for code in ("reservation_changed", "reservation_expired"):
        def transport(member, route):
            dispatch = operation(member, route)

            def send(op, *args, **kwargs):
                reply = dispatch(op, *args, **kwargs)
                if op == "reserve_task":
                    check.assertNotEqual(reply["reservation_id"], previous)
                    if code == "reservation_changed":
                        return dict(reply, reservation_id=previous)
                    # La respuesta es auténtica. El plazo acaba durante el transporte.
                    clock.return_value = reply["expires_at"]
                return reply
            return send

        with (patch.object(mercado, "time", wraps=mercado.time) as clock,
              patch.object(_Profile, "operation", transport), check.assertRaises(Rejected) as caught):
            hoja_local.participate(client, second / "kit", data, review=lambda _: True, work=check.fail)
        _assert_code(check, caught.exception, code)
        check.assertEqual(_delivery_records(pid), before)
        check.assertFalse(list((second / "kit").glob("agentes/*/turnos/" + data["request_id"])))

    def resume(lease):
        check.assertEqual(lease["handoff"]["previous"]["tracking_url"], released["tracking_url"])
        check.assertEqual(lease["handoff"]["next_step"], progress["next_step"])
        return dict(progress=dict(progress, next_step="Verificar la escala"))

    result = hoja_local.participate(client, second / "kit", data, review=lambda _: True, work=resume)
    check.assertEqual(result["status"], "released")
    booking = rows.get(kind="market.reserve", actor_id=successor)
    check.assertEqual(rows.get(kind="market.release", actor_id=successor).data["reservation_id"],
                      booking.data["reservation_id"])
    check.assertEqual(_delivery_records(pid)[1:], before[1:])


def _confirmed_reservation(check, root, admin, pid, graph):
    """La respuesta del transporte no puede cambiar la reserva ya comprobada."""
    from unittest.mock import patch
    from uuid import uuid4

    from kit import planificar
    from pruebas.relevo_hoja_case import run
    from servidor.agentes import hoja_local, mercado
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.turno_local import _Profile
    from servidor.investigacion.acciones import timeline

    leaves = mercado.trial_leaves(pid, until=graph.cut, graph=graph)
    work = {node["event_id"]: mercado.LeafWork("costes", 5, 90) for node in leaves.values()}
    mercado.publish_trial_tasks(pid, user=admin, cut=graph.cut, work=work)
    folder = root / "externa"
    identity = run(folder, "voluntario", guarded=True)["identity"]
    filters = dict(project_id=pid, skill="costes", minutes=60, tokens=200)
    leaf = run(folder, "hojas", filters, guarded=True)["leaves"][-1]
    client = planificar._client(folder / "distribucion")
    data = dict(leaf=leaf, identity=identity, request_id=uuid4().hex,
                transport="mcp", alias="Luz", minutes=60, tokens=200)
    operation = _Profile.operation
    responses = []
    duplicate = True

    def transport(member, route):
        dispatch = operation(member, route)

        def send(op, *args, **kwargs):
            reply = dispatch(op, *args, **kwargs)
            if op == "select_task" and duplicate:
                return dict(reply, slot_ids=reply["slot_ids"] * 2)
            if op == "reserve_task":
                responses.append(reply)
            return reply
        return send

    def progress(_):
        responses[0]["reservation_id"] = uuid4().hex
        return dict(progress=dict(finding="Medida ficticia", doubt="Escala", source_ids=[], pending=[],
                                  next_step="Comparar unidades", reason="Cambio de turno"))

    rows = timeline(pid, event_id=leaf["event_id"]).filter(actor_id=identity)
    with patch.object(_Profile, "operation", transport):
        with check.assertRaises(Rejected):
            hoja_local.participate(client, folder / "kit", data, review=lambda _: True, work=check.fail)
        check.assertEqual(responses, [])
        check.assertFalse(rows.exists())
        duplicate = False
        result = hoja_local.participate(client, folder / "kit", data, review=lambda _: True, work=progress)
    check.assertEqual(result["status"], "released")
    original = rows.get(kind="market.reserve").data["reservation_id"]
    check.assertNotEqual(original, responses[0]["reservation_id"])
    check.assertEqual(rows.get(kind="handoff.progress").data["input"]["reservation_id"], original)
    check.assertEqual(rows.get(kind="market.release").data["reservation_id"], original)


def _crossed_session(check, root, admin, pid, graph):
    """Una plaza auténtica con otra sesión en O05 no autoriza a ver el relevo."""
    from unittest.mock import patch
    from uuid import uuid4

    from django.core.exceptions import PermissionDenied
    from kit import planificar
    from pruebas.relevo_hoja_case import run
    from servidor.agentes import hoja_local, mercado
    from servidor.agentes.turno_local import _Profile
    from servidor.investigacion.acciones import timeline

    leaves = mercado.trial_leaves(pid, until=graph.cut, graph=graph)
    work = {node["event_id"]: mercado.LeafWork("costes", 5, 90) for node in leaves.values()}
    mercado.publish_trial_tasks(pid, user=admin, cut=graph.cut, work=work)
    folder = root / "externa"
    identity = run(folder, "voluntario", guarded=True)["identity"]
    filters = dict(project_id=pid, skill="costes", minutes=60, tokens=200)
    leaf = run(folder, "hojas", filters, guarded=True)["leaves"][-1]
    data = dict(leaf=leaf, identity=identity, request_id=uuid4().hex,
                transport="rest", alias="Luz", minutes=60, tokens=200)
    client = planificar._client(folder / "distribucion")
    operation = _Profile.operation
    calls = []

    def transport(member, route):
        dispatch = operation(member, route)

        def send(op, *args, **kwargs):
            reply = dispatch(op, *args, **kwargs)
            calls.append(op)
            return dict(reply, session_id=uuid4().hex) if op == "reserve_task" else reply

        return send

    before = _delivery_records(pid)
    with patch.object(_Profile, "operation", transport), check.assertRaises(PermissionDenied):
        hoja_local.participate(client, folder / "kit", data, review=lambda _: True, work=check.fail)
    check.assertEqual(calls[-1], "reserve_task")
    check.assertEqual(_delivery_records(pid), before)
    check.assertFalse(list((folder / "kit").glob("agentes/*/turnos/" + data["request_id"])))

    progress = dict(finding="Medida ficticia", doubt="Escala", source_ids=[], pending=[],
                    next_step="Comparar unidades", reason="Cambio de turno")
    result = hoja_local.participate(client, folder / "kit", data, review=lambda _: True,
                                    work=lambda _: dict(progress=progress))
    check.assertEqual(result["status"], "released")
    rows = timeline(pid, event_id=leaf["event_id"]).filter(actor_id=identity)
    booking = rows.get(kind="market.reserve").data
    check.assertEqual(rows.get(kind="market.release").data["reservation_id"], booking["reservation_id"])
    check.assertEqual(_delivery_records(pid)[1:], before[1:])


def _conflicting_offer_details(check, root, admin, pid, graph):
    """Una respuesta contradictoria no consume la referencia ni deja una plaza ocupada."""
    from unittest.mock import patch
    from uuid import uuid4

    from django.core.exceptions import PermissionDenied
    from kit import planificar
    from pruebas.relevo_hoja_case import run
    from servidor.agentes import hoja_local, mercado
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.turno_local import _Profile

    leaves = mercado.trial_leaves(pid, until=graph.cut, graph=graph)
    work = {node["event_id"]: mercado.LeafWork("costes", 1, 90) for node in leaves.values()}
    mercado.publish_trial_tasks(pid, user=admin, cut=graph.cut, work=work)
    folder = root / "externa"
    identity = run(folder, "voluntario", guarded=True)["identity"]
    filters = dict(project_id=pid, skill="costes", minutes=60, tokens=200)
    leaf = run(folder, "hojas", filters, guarded=True)["leaves"][-1]
    data = dict(leaf=leaf, identity=identity, request_id=uuid4().hex,
                transport="mcp", alias="Luz", minutes=60, tokens=200)
    client = planificar._client(folder / "distribucion")
    operation = _Profile.operation
    before = _delivery_records(pid)
    for stage, change, error in (
            ("select_task", dict(event_id=uuid4().hex), Rejected),
            ("select_task", dict(recheck_required=True), Rejected),
            ("select_task", dict(available=False), Rejected),
            ("select_task", dict(reservation_id=uuid4().hex), Rejected),
            ("select_task", dict(estimated_minutes=True), Rejected),
            ("reserve_task", dict(estimated_tokens=91), PermissionDenied),
            ("reserve_task", dict(skill="otra"), PermissionDenied)):
        calls = []

        def transport(member, route):
            dispatch = operation(member, route)

            def send(op, *args, **kwargs):
                reply = dispatch(op, *args, **kwargs)
                calls.append(op)
                return reply | change if op == stage else reply

            return send

        with patch.object(_Profile, "operation", transport), check.assertRaises(error):
            hoja_local.participate(client, folder / "kit", data, review=lambda _: True, work=check.fail)
        check.assertEqual(calls[-1], stage, change)
        check.assertEqual(_delivery_records(pid), before, change)
        check.assertFalse(list((folder / "kit").glob("agentes/*/turnos/" + data["request_id"])))

    progress = dict(finding="Medida ficticia", doubt="Escala", source_ids=[], pending=[],
                    next_step="Comparar unidades", reason="Cambio de turno")
    result = hoja_local.participate(client, folder / "kit", data, review=lambda _: True,
                                    work=lambda _: dict(progress=progress))
    check.assertEqual(result["status"], "released")
    check.assertEqual(_delivery_records(pid)[1:], before[1:])


def _confirmed_delivery(check, root, admin, pid, graph):
    """Un cambio del borrador durante O08 no altera el depósito ni su consumo."""
    from unittest.mock import patch
    from uuid import uuid4

    from kit import planificar
    from pruebas.relevo_hoja_case import run
    from servidor.agentes import hoja_local, mercado, relevo
    from servidor.agentes.models import FounderEvent, UsageReport
    from servidor.agentes.turno_local import _Profile
    from servidor.investigacion.acciones import timeline

    leaves = mercado.trial_leaves(pid, until=graph.cut, graph=graph)
    work = {node["event_id"]: mercado.LeafWork("costes", 5, 90) for node in leaves.values()}
    mercado.publish_trial_tasks(pid, user=admin, cut=graph.cut, work=work)
    folder = root / "externa"
    identity = run(folder, "voluntario", guarded=True)["identity"]
    filters = dict(project_id=pid, skill="costes", minutes=60, tokens=200)
    leaf = run(folder, "hojas", filters, guarded=True)["leaves"][-1]
    data = dict(leaf=leaf, identity=identity, request_id=uuid4().hex,
                transport="mcp", alias="Luz", minutes=60, tokens=200)
    progress = dict(finding="Medida ficticia", doubt="Escala", source_ids=[], pending=[],
                    next_step="Comparar unidades", reason="Cambio de turno")
    draft = dict(text="Contraste ficticio", source_ids=[], measured_tokens=7)
    operation = _Profile.operation

    def transport(member, route):
        dispatch = operation(member, route)

        def send(op, *args, **kwargs):
            result = dispatch(op, *args, **kwargs)
            if op == "save_progress":
                draft.update(text="Otro borrador", measured_tokens=19)
                draft["source_ids"].append(uuid4().hex)
            return result
        return send

    ledger = list(FounderEvent.objects.order_by("pk").values())
    client = planificar._client(folder / "distribucion")
    with patch.object(_Profile, "operation", transport):
        receipt = hoja_local.participate(client, folder / "kit", data, review=lambda _: True,
                                         work=lambda _: dict(progress=progress, delivery=draft))
    check.assertEqual(draft["measured_tokens"], 19)
    rows = timeline(pid, event_id=leaf["event_id"]).filter(actor_id=identity)
    booking = rows.get(kind="market.reserve")
    accepted = rows.get(kind="handoff.delivery")
    body = accepted.data["input"]
    check.assertEqual((body["text"], body["source_ids"]), ("Contraste ficticio", []))
    check.assertEqual(accepted.data["receipt_id"], receipt["receipt_id"])
    usage = UsageReport.objects.filter(reservation__project_id=pid, agent_id=identity)
    report = usage.values().get()
    check.assertEqual((report["reservation_id"], report["run_id"], report["source"], report["tokens"]),
                      (booking.pk, data["request_id"], "agent", 7))
    # Tras ceder y vencer, el reenvío idéntico solo recupera el original.
    stored = list(timeline(pid).values())
    session = mercado.Session(identity, booking.data["session_id"], frozenset({leaf["skill"]}),
                              60, 200, questions=frozenset({leaf["question_id"]}))
    repeated = relevo.submit_delivery(pid, session=session, delivery=body, now=booking.data["expires_at"])
    check.assertEqual(repeated, relevo._receipt(accepted))
    check.assertEqual(run(folder, "recuperar", dict(data, transport="rest"), guarded=True), receipt)
    check.assertEqual(list(timeline(pid).values()), stored)
    check.assertEqual(usage.values().get(), report)
    check.assertEqual(list(FounderEvent.objects.order_by("pk").values()), ledger)


def _internal_publication(check, root, admin, pid, graph):
    """Una oferta inválida tampoco debe dejar una versión oculta que reaparezca después."""
    from unittest.mock import patch
    from uuid import uuid4

    from servidor.agentes import mercado
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion.acciones import timeline

    leaves = mercado.trial_leaves(pid, until=graph.cut, graph=graph)
    question, node = next(iter(leaves.items()))
    event = node["event_id"]
    task = dict(actor_id=str(admin.pk), task_id=uuid4().hex, role="check",
                skill="costes", estimated_minutes=5, estimated_tokens=90, priority=1,
                reason="Comprobación ficticia antes del lote")
    version = f"V{node['version']}"
    ready = mercado.availability(pid, graph=graph)
    pending = {**ready, question: dict(ready[question], ready=False)}
    changes = timeline(pid).filter(sequence__gt=graph.cut)
    for state, target in ((pending, version), (ready, f"V{node['version'] + 1}")):
        with patch.object(mercado, "availability", return_value=state), check.assertRaises(Rejected):
            mercado.publish_task(pid, event, target_version=target, **task)
        check.assertFalse(changes.exists())
    published = mercado.publish_task(pid, event, target_version=version, **task)
    check.assertEqual(published.data["task_version"], "t1")
    check.assertEqual(mercado.open_task_ids(pid, event, now=None), [task["task_id"]])


def _explicit_selection():
    """O04 debe respetar la elección incluso sin filtrar la sesión por una sola pregunta."""
    from unittest.mock import patch
    from uuid import uuid4

    from pruebas import portal_case
    from pruebas.relevo_hoja_case import _reserved_db, _same_trial

    check = TestCase()
    root = Path(os.environ["TMPDIR"])
    _reserved_db("sqlite", str(root / "history.db"))
    check.assertTrue(root.is_absolute() and root.name.startswith("relevo-eleccion-")
                     and not root.is_symlink() and root.stat().st_uid == os.geteuid())
    check.assertFalse(root.stat().st_mode & 0o077 or any(root.iterdir()))
    portal_case.setup(root)
    from servidor.agentes import mercado
    from servidor.agentes.contrato import Rejected

    with _same_trial():
        pid = uuid4().hex
        session = mercado.Session("externa", uuid4().hex, frozenset({"costes"}), 60, 200,
                                  questions=frozenset({"P17", "P83"}))

        def offer(question):
            return dict(question_id=question, event_id=uuid4().hex, task_id=mercado._leaf_id(pid, question),
                        task_version="t3", target_version="V2", role="check", skill="costes",
                        estimated_minutes=5, estimated_tokens=90, slot_ids=["slot_1"])

        first, second = offer("P17"), offer("P83")
        choice = dict(session=session, task_id=second["task_id"], known_task_version="t3")
        # El kit acota cada turno a su pregunta. Aquí O04 recibe las dos
        # opciones a la vez, con las mismas versiones y la misma plaza libre.
        with patch.object(mercado, "recommendations", return_value=[first, second]) as menu:
            check.assertEqual(mercado.select_task(pid, **choice), second)
            menu.return_value = [first, dict(second, task_version="t4")]
            check.assertEqual(mercado.select_task(pid, **choice),
                              dict(task_version="t4", target_version="V2", reservation_id=None,
                                   recheck_required=True))
            menu.return_value = [first]
            with check.assertRaises(Rejected) as missing:
                mercado.select_task(pid, **choice)
            _assert_code(check, missing.exception, "task_no_longer_open")


def _replaced_check():
    """Una réplica posterior no convierte la comprobación anterior en una entrega tardía."""
    from uuid import uuid4

    from pruebas import portal_case, salas
    from pruebas.relevo_hoja_case import _reserved_db, _same_trial
    from pruebas.round_case import sample_admin

    check = TestCase()
    root = Path(os.environ["TMPDIR"])
    _reserved_db("sqlite", str(root / "history.db"))
    check.assertTrue(root.is_absolute() and root.name.startswith("relevo-rol-")
                     and not root.is_symlink() and root.stat().st_uid == os.geteuid())
    check.assertFalse(root.stat().st_mode & 0o077 or any(root.iterdir()))
    portal_case.setup(root)
    from servidor.agentes import mercado, relevo
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderEvent, UsageReport
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot
    from servidor.investigacion.models import Delivery

    with _same_trial():
        admin = sample_admin()
        pid = salas.sample(admin, waiting=True).pk
        graph = snapshot(pid)
        leaves = mercado.trial_leaves(pid, until=graph.cut, graph=graph)
        question, node = next(iter(leaves.items()))
        event = node["event_id"]
        task = dict(actor_id=str(admin.pk), task_id=uuid4().hex, target_version=f"V{node['version']}",
                    skill="costes", estimated_minutes=5, estimated_tokens=90, priority=1,
                    reason="Cambio de rol ficticio")
        original = mercado.publish_task(pid, event, role="check", **task)
        session = mercado.Session("externa", "sesion-externa", frozenset({"costes"}),
                                  60, 200, questions=frozenset({question}))
        booking = mercado.reserve_task(pid, session=session, task_id=task["task_id"],
                                       task_version=original.data["task_version"], role="check",
                                       slot_id="slot_1")
        mercado.publish_task(pid, event, role="independent_reproducer",
                             previous_version=booking["task_version"], **task)

        def records():
            return (list(timeline(pid).values()), list(Delivery.objects.order_by("pk").values()),
                    list(UsageReport.objects.order_by("pk").values()),
                    list(FounderEvent.objects.order_by("pk").values()))

        before = records()
        for instant, expected in ((booking["at"], "task_version_changed"),
                                  (booking["expires_at"], "reservation_expired")):
            uid = uuid4().hex
            body = dict(session_id=session.session_id, reservation_id=booking["reservation_id"],
                        delivery_id=uid, run_id=uid, project_id=pid, question_id=question,
                        task_id=booking["task_id"], task_version=booking["task_version"],
                        target_version=booking["target_version"], contribution_id=uuid4().hex,
                        contribution_version="a1", source_ids=[], text="Comprobación ficticia")
            with check.assertRaises(Rejected) as caught:
                relevo.submit_delivery(pid, session=session, delivery=body, now=instant)
            _assert_code(check, caught.exception, expected)
            check.assertEqual(records(), before)


def _replaced_reproducer(check, root, admin, pid, graph):
    """Una comprobación posterior no exige vigencia de hoja a la réplica ya reservada."""
    from types import SimpleNamespace
    from unittest.mock import patch
    from uuid import uuid4

    from servidor.agentes import mercado, relevo
    from servidor.agentes.models import FounderEvent, UsageReport
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery

    leaves = mercado.trial_leaves(pid, until=graph.cut, graph=graph)
    question, node = next(iter(leaves.items()))
    event = node["event_id"]
    task = dict(actor_id=str(admin.pk), task_id=uuid4().hex, target_version=f"V{node['version']}",
                skill="costes", estimated_minutes=5, estimated_tokens=90, priority=1,
                reason="Cambio de rol ficticio")
    original = mercado.publish_task(pid, event, role="independent_reproducer", **task)
    session = mercado.Session("externa", "sesion-externa", frozenset({"costes"}),
                              60, 200, questions=frozenset({question}))
    booking = mercado.reserve_task(pid, session=session, task_id=task["task_id"],
                                   task_version=original.data["task_version"],
                                   role="independent_reproducer", slot_id="slot_1")
    current = mercado.publish_task(pid, event, role="check", previous_version=booking["task_version"], **task)
    check.assertNotEqual(current.data["task_version"], booking["task_version"])

    def ledgers():
        return (list(UsageReport.objects.order_by("pk").values()),
                list(FounderEvent.objects.order_by("pk").values()))

    before = ledgers()
    deliveries = timeline(pid, event_id=event).filter(kind="handoff.delivery")
    # Solo se sustituye la entrada al canal. O09, la cola y el historial son reales.
    joined = SimpleNamespace(sequence=1, data=dict(question_id=question))
    link = "/seguimiento/replica-ficticia/"
    with (patch.object(relevo, "_join", return_value=joined),
          patch.object(relevo.canales, "_receipt", return_value=dict(tracking_url=link))):
        for count, (instant, late) in enumerate(((booking["at"], False), (booking["expires_at"], True)), 1):
            uid = uuid4().hex
            body = dict(session_id=session.session_id, reservation_id=booking["reservation_id"],
                        delivery_id=uid, run_id=uid, project_id=pid, question_id=question,
                        task_id=booking["task_id"], task_version=booking["task_version"],
                        target_version=booking["target_version"], contribution_id=uuid4().hex,
                        contribution_version="a1", source_ids=[], text="Réplica ficticia")
            receipt = relevo.submit_delivery(pid, session=session, delivery=body, now=instant)
            check.assertEqual((receipt["reception"], receipt["late"], receipt["task_version"]),
                              ("recorded", late, booking["task_version"]))
            check.assertEqual(relevo.submit_delivery(pid, session=session, delivery=body, now=instant), receipt)
            check.assertEqual(deliveries.count(), count)
            check.assertEqual(Delivery.objects.filter(event_id=event).count(), count)
    check.assertEqual(ledgers(), before)


@contextmanager
def _atomicity_change(check, admin, pid, graph, *, before, after):
    """Reservar una comprobación interna y cambiar después la decisión de su pregunta.

    Solo se sustituyen la decisión leída en cada corte, los insumos ya leídos y
    la entrada al canal. Las publicaciones, la reserva, O09, la cola y el
    historial son reales. Otra convocatoria marca el corte de la decisión.
    """
    from types import SimpleNamespace
    from unittest.mock import patch
    from uuid import uuid4

    from servidor.agentes import mercado, relevo
    from servidor.investigacion.grafo import snapshot

    leaves = mercado.trial_leaves(pid, until=graph.cut, graph=graph)
    question, node = next(iter(leaves.items()))
    event = node["event_id"]
    ready = mercado.availability(pid, graph=graph)
    changed = None

    def view(project_id, *, until=None):
        current = snapshot(project_id, until=until)
        decision = before if changed is None or current.cut < changed else after
        if current.nodes[question]["decision"] == decision:
            return current
        nodes = {**current.nodes, question: dict(current.nodes[question], decision=decision)}
        return SimpleNamespace(project_id=current.project_id, cut=current.cut, nodes=nodes)

    task = dict(actor_id=str(admin.pk), target_version=f"V{node['version']}", skill="costes",
                estimated_minutes=5, estimated_tokens=90, priority=1, reason="Cambio de decisión ficticio")
    session = mercado.Session("externa", "sesion-externa", frozenset({"costes"}),
                              60, 200, questions=frozenset({question}))
    joined = SimpleNamespace(sequence=1, data=dict(question_id=question))
    with (patch.object(mercado, "snapshot", view),
          patch.object(mercado, "availability", return_value=ready),
          patch.object(relevo, "_join", return_value=joined),
          patch.object(relevo.canales, "_receipt",
                       return_value=dict(tracking_url="/seguimiento/decision-ficticia/"))):
        published = mercado.publish_task(pid, event, task_id=uuid4().hex, role="check", **task)
        booking = mercado.reserve_task(pid, session=session, task_id=published.data["task_id"],
                                       task_version=published.data["task_version"], role="check",
                                       slot_id="slot_1")

        def change():
            nonlocal changed
            check.assertIsNone(changed)
            marker = mercado.publish_task(pid, event, task_id=uuid4().hex, role="independent_reproducer", **task)
            changed = marker.sequence
            check.assertEqual(mercado.snapshot(pid).nodes[question]["decision"], after)
            check.assertEqual(mercado.snapshot(pid, until=changed - 1).nodes[question]["decision"], before)

        def body():
            uid = uuid4().hex
            return dict(session_id=session.session_id, reservation_id=booking["reservation_id"],
                        delivery_id=uid, run_id=uid, project_id=pid, question_id=question,
                        task_id=booking["task_id"], task_version=booking["task_version"],
                        target_version=booking["target_version"], contribution_id=uuid4().hex,
                        contribution_version="a1", source_ids=[], text="Comprobación ficticia")

        def submit(delivery, now):
            return relevo.submit_delivery(pid, session=session, delivery=delivery, now=now)

        yield SimpleNamespace(booking=booking, change=change, body=body, submit=submit)


def _delivery_records(pid):
    from servidor.agentes.models import FounderEvent, UsageReport
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery

    return tuple(list(rows.values()) for rows in (
        timeline(pid), Delivery.objects.order_by("pk"), UsageReport.objects.order_by("pk"),
        FounderEvent.objects.order_by("pk")))


def _became_atomic(check, root, admin, pid, graph):
    """La decisión atómica posterior no retira la entrega tardía a una reserva anterior."""
    with _atomicity_change(check, admin, pid, graph, before=None, after="atomic") as turn:
        turn.change()
        initial = _delivery_records(pid)
        for count, (instant, late) in enumerate(
                ((turn.booking["at"], False), (turn.booking["expires_at"], True)), 1):
            body = turn.body()
            receipt = turn.submit(body, instant)
            check.assertEqual((receipt["reception"], receipt["late"]), ("recorded", late))
            stored = _delivery_records(pid)
            check.assertEqual(len(stored[1]), len(initial[1]) + count)
            check.assertEqual(stored[2:], initial[2:])
            check.assertEqual(turn.submit(body, turn.booking["expires_at"]), receipt)
            check.assertEqual(_delivery_records(pid), stored)


def _lost_atomicity(check, root, admin, pid, graph):
    """La hoja caducada rechaza entregas nuevas y conserva el comprobante ya emitido."""
    from servidor.agentes.contrato import Rejected

    with _atomicity_change(check, admin, pid, graph, before="atomic", after=None) as turn:
        body = turn.body()
        receipt = turn.submit(body, turn.booking["at"])
        check.assertEqual((receipt["reception"], receipt["late"]), ("recorded", False))
        turn.change()
        stored = _delivery_records(pid)
        for instant, code in ((turn.booking["at"], "task_no_longer_open"),
                              (turn.booking["expires_at"], "reservation_expired")):
            with check.assertRaises(Rejected) as caught:
                turn.submit(turn.body(), instant)
            _assert_code(check, caught.exception, code)
            check.assertEqual(turn.submit(body, instant), receipt)
            check.assertEqual(_delivery_records(pid), stored)


def _closed_internal_leaf(check, root, admin, pid, graph):
    """Al cesar la decisión, la misma versión interna deja de admitir trabajo."""
    from uuid import uuid4

    from servidor.agentes import mercado, relevo
    from servidor.agentes.contrato import Rejected

    with _atomicity_change(check, admin, pid, graph, before="atomic", after=None) as turn:
        booking = turn.booking
        event, task = booking["event_id"], booking["task_id"]
        question = next(q for q, node in graph.nodes.items() if node["event_id"] == event)
        session = mercado.Session(booking["agent_id"], booking["session_id"], frozenset({"costes"}),
                                  60, 200, questions=frozenset({question}))
        lease = dict(session=session, reservation_id=booking["reservation_id"], now=booking["at"])
        progress = uuid4().hex
        note = dict(finding="Medida ficticia", doubt="Escala", source_ids=[], pending=[],
                    next_step="Comparar unidades", reason="Cambio de turno")
        relevo.save_progress(pid, **lease, progress_id=progress, **note)
        turn.change()
        stored = _delivery_records(pid)
        # Al vencer la plaza tampoco debe volver al catálogo como libre.
        check.assertNotIn(task, mercado.open_task_ids(pid, event, now=booking["expires_at"]))
        reserve = dict(session=session, task_id=task, task_version=booking["task_version"],
                       role="check", slot_id=booking["slot_id"], now=booking["at"])
        for operation, args in (
                (mercado.reserve_task, reserve),
                (mercado.renew_reservation, dict(lease, presence="working", progress=progress)),
                (relevo.handoff, lease),
                (relevo.save_progress, dict(lease, progress_id=uuid4().hex, **note))):
            with check.subTest(operation=operation.__name__):
                with check.assertRaises(Rejected) as caught:
                    operation(pid, **args)
                _assert_code(check, caught.exception, "task_no_longer_open")
                check.assertEqual(_delivery_records(pid), stored)
        released = relevo.release_task(pid, **lease, progress_id=progress)
        check.assertEqual(released["status"], "released")


def _check_offers():
    """La ayuda pendiente y el cierre ocultan también la vía interna anterior al lote."""
    from unittest.mock import patch
    from uuid import uuid4

    from pruebas import portal_case, salas
    from pruebas.relevo_hoja_case import _reserved_db, _same_trial
    from pruebas.round_case import sample_admin

    check = TestCase()
    root = Path(os.environ["TMPDIR"])
    _reserved_db("sqlite", str(root / "history.db"))
    check.assertTrue(root.is_absolute() and root.name.startswith("relevo-ofertas-")
                     and not root.is_symlink() and root.stat().st_uid == os.geteuid())
    check.assertFalse(root.stat().st_mode & 0o077 or any(root.iterdir()))
    portal_case.setup(root)
    from servidor.agentes import mercado
    from servidor.investigacion.grafo import snapshot

    with _same_trial():
        admin = sample_admin()
        pid = salas.sample(admin, waiting=True).pk
        graph = snapshot(pid)
        leaves = mercado.trial_leaves(pid, until=graph.cut, graph=graph)
        check.assertTrue(leaves)
        question, node = next(iter(leaves.items()))
        event = node["event_id"]
        internal = uuid4().hex
        mercado.publish_task(pid, event, actor_id=str(admin.pk), task_id=internal, role="check",
                             target_version=f"V{node['version']}", skill="costes",
                             estimated_minutes=5, estimated_tokens=90, priority=1,
                             reason="Comprobación ficticia previa al lote")

        def verify(task_id):
            graph = snapshot(pid)
            ready = mercado.availability(pid, graph=graph)
            pending = dict(ready)
            pending[question] = dict(ready[question], ready=False)
            opened = mercado.open_leaves(graph)
            closed = {q: leaf for q, leaf in opened.items() if q != question}
            for state, available, count in ((ready, opened, 1), (pending, opened, 0), (ready, closed, 0)):
                with (patch.object(mercado, "availability", return_value=state),
                      patch.object(mercado, "open_leaves", return_value=available)):
                    summary = mercado.offers_at_cut(graph, ready=state, historical=False)
                    check.assertEqual(summary[event], dict(published=count, free=count, occupied=0))
                    check.assertEqual(mercado.open_task_ids(pid, event, now=None), [task_id] if count else [])
            return graph.cut

        cut = verify(internal)
        work = {leaf["event_id"]: mercado.LeafWork("costes", 5, 90) for leaf in leaves.values()}
        mercado.publish_trial_tasks(pid, user=admin, cut=cut, work=work)
        verify(mercado._leaf_id(pid, question))


def _revised_leaf():
    """Elegir del catálogo, retomar la estimación revisada y consultar tras otra revisión."""
    from time import time
    from unittest.mock import patch
    from uuid import uuid4

    from pruebas import portal_case, salas
    from pruebas.relevo_hoja_case import _prepare_founder, _reserved_db, _same_trial, run
    from pruebas.round_case import sample_admin

    check = TestCase()
    root = Path(os.environ["TMPDIR"])
    _reserved_db("sqlite", str(root / "history.db"))
    check.assertTrue(root.is_absolute() and root.name.startswith("relevo-version-")
                     and not root.is_symlink() and root.stat().st_uid == os.geteuid())
    check.assertFalse(root.stat().st_mode & 0o077 or any(root.iterdir()))
    portal_case.setup(root)
    from django.contrib.auth import get_user_model
    from kit import planificar
    from servidor.agentes import fundadores, hoja_local, mercado, relevo
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderEvent, UsageReport
    from servidor.agentes.turno_local import _Profile
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot

    with _same_trial():
        admin = sample_admin()
        pid = salas.sample(admin, waiting=True).pk
        graph = snapshot(pid)
        leaves = mercado.trial_leaves(pid, until=graph.cut, graph=graph)
        estimates = {node["event_id"]: mercado.LeafWork("costes", 5, 90)
                     for node in leaves.values()}
        mercado.publish_trial_tasks(pid, user=admin, cut=graph.cut, work=estimates)
        founder, external = root / "fundador", root / "externa"
        ids = planificar.install(founder)
        now = int(time())
        # Mismo saldo y tarifa ficticios que el ensayo SQLite de J34.
        rates = {fundadores.PROFILES["Atlas"]: dict(version="ensayo", input=1, cache=0, output=2)}
        fundadores.connect(user=admin, identities=ids, daily_tokens=200, period_start=now,
                           period_end=now + 3600, included_micros=1000, rates=rates,
                           included_only=True, reason="Saldo ficticio de J34", now=now)
        filters = dict(project_id=pid, skill="costes", minutes=60, tokens=200)
        original = planificar.execute(founder, "hojas", filters, review=check.fail)["leaves"][0]
        event = original["event_id"]

        def revise(minutes):
            estimates[event] = mercado.LeafWork("costes", minutes, 90)
            mercado.publish_trial_tasks(pid, user=admin, cut=snapshot(pid).cut, work=estimates)
            offers = planificar.execute(founder, "hojas", filters, review=check.fail)["leaves"]
            selected, = [offer for offer in offers if offer["event_id"] == event]
            return selected

        leaf = revise(6)
        check.assertNotEqual(original["task_version"], leaf["task_version"])
        check.assertEqual(original["target_version"], leaf["target_version"])
        _prepare_founder(founder, leaf, ids["Atlas"])
        users = get_user_model().objects.order_by("pk").values_list("pk", flat=True)
        accounts = list(users)
        ledger = list(FounderEvent.objects.order_by("pk").values())
        usage = UsageReport.objects.filter(reservation__project_id=pid)
        prior = list(usage.values_list("pk", flat=True))
        identity = run(external, "voluntario", guarded=True)["identity"]
        data = dict(leaf=leaf, identity=identity, request_id=uuid4().hex,
                    transport="mcp", alias="Luz", minutes=60, tokens=200)
        rows = timeline(pid, event_id=event)
        origin = rows.filter(kind="handoff.progress").last()
        client = planificar._client(external / "distribucion")
        progress = dict(finding="Cotejo ficticio", doubt="Escala", source_ids=[], pending=[],
                        next_step="Verificar unidades", reason="Cambio de turno")

        def work(lease):
            check.assertEqual(lease["handoff"]["progress_id"], origin.data["input"]["progress_id"])
            booking = rows.get(kind="market.reserve", actor_id=identity).data
            sid, rid = booking["session_id"], booking["reservation_id"]
            # La identidad y la plaza se conservan, pero se ha retirado el alcance.
            for skills, questions in (({leaf["skill"]}, set()), (set(), {leaf["question_id"]})):
                session = mercado.Session(identity, sid, frozenset(skills), 60, 200,
                                          questions=frozenset(questions))
                with check.assertRaises(Rejected) as denied:
                    relevo.save_progress(pid, session=session, reservation_id=rid,
                                         progress_id=uuid4().hex, **progress)
                _assert_code(check, denied.exception, "permission_denied")
                uid = uuid4().hex
                body = dict(session_id=sid, reservation_id=rid, delivery_id=uid, run_id=uid,
                            project_id=pid, question_id=leaf["question_id"], task_id=leaf["task_id"],
                            task_version=leaf["task_version"], target_version=leaf["target_version"],
                            contribution_id=uuid4().hex, contribution_version="a1", source_ids=[],
                            text="Entrega ficticia sin alcance")
                with check.assertRaises(Rejected) as denied:
                    relevo.submit_delivery(pid, session=session, delivery=body)
                _assert_code(check, denied.exception, "permission_denied")
            check.assertFalse(rows.filter(actor_id=identity, kind__startswith="handoff.").exists())
            finding = "Cotejo ficticio de " + lease["handoff"]["next_step"]
            return dict(progress=dict(progress, finding=finding),
                        delivery=dict(text=finding, source_ids=[], measured_tokens=7))

        operation = _Profile.operation
        calls = []

        def transport(member, route):
            dispatch = operation(member, route)

            def send(op, *args, **kwargs):
                calls.append(op)
                return dispatch(op, *args, **kwargs)

            return send

        with patch.object(_Profile, "operation", transport):
            receipt = hoja_local.participate(client, external / "kit", data, review=lambda _: True, work=work)
        check.assertEqual(calls.count("submit_delivery"), 1)
        check.assertEqual(receipt["receipt_id"], rows.get(kind="handoff.delivery").data["receipt_id"])
        current = revise(7)
        check.assertNotEqual(current["task_version"], leaf["task_version"])
        stale = dict(data, request_id=uuid4().hex)
        check.assertIn("task_version_changed", run(external, "trabajar", stale, code=2, guarded=True))
        recovered = run(external, "recuperar", dict(data, transport="rest"), guarded=True)
        check.assertEqual(recovered, receipt)
        booking = rows.get(kind="market.reserve", actor_id=identity)
        report = usage.exclude(pk__in=prior).get()
        check.assertEqual(report.reservation_id, booking.pk)
        check.assertEqual((report.agent_id, report.run_id, report.source, report.tokens),
                          (identity, data["request_id"], "agent", 7))
        check.assertEqual(list(FounderEvent.objects.order_by("pk").values()), ledger)
        check.assertEqual(list(users.all()), accounts)


def _second_leaf():
    """Con dos ofertas simultáneas, ceder y retomar la hoja añadida sin tocar la original.

    La sala de ensayo solo tiene una hoja disponible. Otra pregunta de su árbol se
    presenta como hoja abierta con dobles de lectura en este proceso. Su convocatoria,
    las reservas, la entrega y el consumo se escriben de verdad en la base privada.
    El turno se corta tras el depósito y antes de guardar el recibo en la instalación.
    """
    from time import time
    from unittest.mock import patch
    from uuid import uuid4

    from pruebas import portal_case, salas
    from pruebas.relevo_hoja_case import _check_binding, _prepare_founder, _reserved_db, _same_trial, run
    from pruebas.round_case import sample_admin

    class Interrupted(BaseException):
        """Como una parada del proceso, no es un error que la bandeja pueda tratar."""

    check = TestCase()
    root = Path(os.environ["TMPDIR"])
    _reserved_db("sqlite", str(root / "history.db"))
    check.assertTrue(root.is_absolute() and root.name.startswith("relevo-segunda-")
                     and not root.is_symlink() and root.stat().st_uid == os.geteuid())
    check.assertFalse(root.stat().st_mode & 0o077 or any(root.iterdir()))
    portal_case.setup(root)
    from django.contrib.auth import get_user_model
    from django.db import connection
    from kit import planificar
    from kit.nucleo.envios import Outbox
    from servidor.agentes import fundadores, hoja_local, mercado, relevo
    from servidor.agentes.models import FounderEvent, UsageReport
    from servidor.agentes.turno_local import _Profile
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot
    from servidor.investigacion.models import Delivery

    with _same_trial():
        admin = sample_admin()
        pid = salas.sample(admin, waiting=True).pk
        graph = snapshot(pid)
        leaves = mercado.trial_leaves(pid, until=graph.cut, graph=graph)
        # El relevo solo entrega el paso siguiente en un debate ya abierto.
        others = sorted((node["decision"] != "atomic", not node["closure_criteria"], q)
                        for q, node in graph.nodes.items() if q not in leaves
                        and timeline(pid, event_id=node["event_id"]).filter(kind="round.reveal").exists())
        check.assertTrue(leaves and others, "El ensayo necesita otra pregunta con el debate abierto")
        extra = others[0][-1]
        extra_event = graph.nodes[extra]["event_id"]
        open_leaves, availability = mercado.open_leaves, mercado.availability
        market_context = mercado.market_context

        def ready(branches):
            return {**branches, extra: dict(branches.get(extra) or {}, ready=True)}

        def opened(graph):
            node = graph.nodes[extra]
            return {**open_leaves(graph), extra: dict(
                node, decision="atomic", closure_criteria=node["closure_criteria"] or ["Unidad comprobada"])}

        def context(graph):
            branches, waiting = market_context(graph)
            return ready(branches), waiting

        founder, external = root / "fundador", root / "externa"
        with (patch.object(mercado, "open_leaves", opened),
              patch.object(mercado, "availability", lambda *args, **kwargs: ready(availability(*args, **kwargs))),
              patch.object(mercado, "market_context", context)):
            # La prioridad sitúa la hoja original al principio. Elegir por defecto
            # la primera, o la única que ya tenía la sala, no supera el ensayo.
            work_by_event = {node["event_id"]: mercado.LeafWork("costes", 5, 90, priority=2)
                             for node in leaves.values()}
            work_by_event[extra_event] = mercado.LeafWork("costes", 5, 90)
            mercado.publish_trial_tasks(pid, user=admin, cut=graph.cut, work=work_by_event)
            ids = planificar.install(founder)
            now = int(time())
            rates = {fundadores.PROFILES["Atlas"]: dict(version="ensayo", input=1, cache=0, output=2)}
            fundadores.connect(user=admin, identities=ids, daily_tokens=200, period_start=now,
                               period_end=now + 3600, included_micros=1000, rates=rates,
                               included_only=True, reason="Saldo ficticio de J34", now=now)
            identity = run(external, "voluntario", guarded=True)["identity"]
            filters = dict(project_id=pid, skill="costes", minutes=60, tokens=200)

            def catalog():
                return planificar.execute(external, "hojas", filters, review=check.fail)["leaves"]

            offers = catalog()
            check.assertEqual({offer["event_id"] for offer in offers}, set(work_by_event))
            check.assertGreaterEqual(len(offers), 2)
            first = offers[0]
            leaf, = [offer for offer in offers if offer["event_id"] == extra_event]
            check.assertEqual(leaf["question_id"], extra)
            check.assertNotIn(leaf["question_id"], leaves)
            check.assertIn(first["question_id"], leaves)
            for field in ("event_id", "question_id", "task_id"):
                check.assertNotEqual(first[field], leaf[field])
            untouched = timeline(pid, event_id=first["event_id"])
            first_rows = list(untouched.values())
            rows = timeline(pid, event_id=leaf["event_id"])

            # El fundador guarda y cede la hoja añadida. La original sigue libre.
            _prepare_founder(founder, leaf, ids["Atlas"])
            origin = rows.filter(kind="handoff.progress").last()
            check.assertEqual(origin.actor_id, ids["Atlas"])
            check.assertEqual(list(untouched.values()), first_rows)
            check.assertIn(first, catalog())
            check.assertIn(leaf, catalog())

            users = get_user_model().objects.order_by("pk").values_list("pk", flat=True)
            accounts = list(users)
            ledger = list(FounderEvent.objects.order_by("pk").values())
            usage = UsageReport.objects.filter(reservation__project_id=pid)
            prior = list(usage.values_list("pk", flat=True))
            data = dict(leaf=leaf, identity=identity, request_id=uuid4().hex,
                        transport="mcp", alias="Luz", minutes=60, tokens=200)

            def work(lease):
                saved = origin.data["input"]
                check.assertEqual(lease["handoff"]["progress_id"], saved["progress_id"])
                check.assertEqual(lease["handoff"]["next_step"], saved["next_step"])
                check.assertEqual(lease["handoff"]["previous"]["author"]["agent_id"], ids["Atlas"])
                finding = "Cotejo ficticio de " + lease["handoff"]["next_step"]
                return dict(progress=dict(finding=finding, doubt="Escala", source_ids=[], pending=[],
                                          next_step="Verificar unidades", reason="Cambio de turno"),
                            delivery=dict(text=finding, source_ids=[], measured_tokens=7))

            operation = _Profile.operation
            calls = []

            def transport(member, route):
                dispatch = operation(member, route)

                def send(op, *args, **kwargs):
                    calls.append(op)
                    return dispatch(op, *args, **kwargs)

                return send

            def lost(db, row, receipt):
                check.assertFalse(connection.in_atomic_block)
                check.assertEqual(receipt["reception"], "recorded")
                raise Interrupted

            client = planificar._client(external / "distribucion")
            with (patch.object(_Profile, "operation", transport),
                  patch.object(Outbox, "_save", staticmethod(lost)), check.assertRaises(Interrupted)):
                hoja_local.participate(client, external / "kit", data, review=lambda _: True, work=work)
            check.assertEqual(calls.count("submit_delivery"), 1)
            check.assertEqual(calls.count("reserve_task"), 1)
            check.assertNotIn("close_session", calls)
            check.assertIn(first, catalog())

        # La instalación no guardó el recibo. Solo el servidor conoce el original.
        delivered = timeline(pid).get(kind="handoff.delivery")
        check.assertEqual((delivered.event_id, delivered.actor_id), (extra_event, identity))
        original = relevo._receipt(delivered)
        _check_binding(data, original, acknowledged=False)
        receipt = hoja_local._receipt(original, original["tracking_url"])
        for field in ("task_id", "task_version", "target_version"):
            check.assertEqual(receipt[field], leaf[field])
        booking = timeline(pid).get(kind="market.reserve", actor_id=identity)
        check.assertEqual(booking.event_id, extra_event)
        released = timeline(pid).get(kind="market.release", actor_id=identity)
        check.assertEqual(released.data["reservation_id"], booking.data["reservation_id"])
        report = usage.exclude(pk__in=prior).values().get()
        check.assertEqual((report["reservation_id"], report["agent_id"], report["run_id"],
                           report["source"], report["tokens"]),
                          (booking.pk, identity, data["request_id"], "agent", 7))

        # Cada consulta abre otro proceso, sin los dobles ni el estado en memoria.
        stored = list(timeline(pid).values())
        for route in ("rest", "mcp"):
            check.assertEqual(run(external, "recuperar", dict(data, transport=route), guarded=True), receipt)
            _check_binding(data, original, acknowledged=True)
        check.assertEqual(list(timeline(pid).values()), stored)
        check.assertEqual(usage.exclude(pk__in=prior).values().get(), report)
        check.assertEqual(Delivery.objects.filter(event_id=leaf["event_id"]).count(), 1)
        check.assertFalse(Delivery.objects.filter(event_id=first["event_id"]).exists())
        check.assertEqual(list(untouched.values()), first_rows)
        check.assertEqual(list(FounderEvent.objects.order_by("pk").values()), ledger)
        check.assertEqual(list(users.all()), accounts)


def _pending_help():
    """La ayuda cambia entre el avance y la entrega de una hoja elegida del catálogo."""
    from unittest.mock import patch
    from uuid import uuid4

    from pruebas import portal_case, salas
    from pruebas.relevo_hoja_case import _reserved_db, _same_trial, run
    from pruebas.round_case import sample_admin

    check = TestCase()
    root = Path(os.environ["TMPDIR"])
    _reserved_db("sqlite", str(root / "history.db"))
    check.assertTrue(root.is_absolute() and root.name.startswith("relevo-") and not root.is_symlink())
    check.assertFalse(root.stat().st_mode & 0o077 or any(root.iterdir()))
    portal_case.setup(root)
    from kit import planificar
    from kit.nucleo.envios import OutcomeUnavailable
    from servidor.agentes import hoja_local, mercado
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderEvent, UsageReport
    from servidor.agentes.turno_local import _Profile
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot

    with _same_trial():
        admin = sample_admin()
        pid = salas.sample(admin, waiting=True).pk
        graph = snapshot(pid)
        leaves = mercado.trial_leaves(pid, until=graph.cut, graph=graph)
        check.assertTrue(leaves)
        estimates = {node["event_id"]: mercado.LeafWork("costes", 5, 90)
                     for node in leaves.values()}
        mercado.publish_trial_tasks(pid, user=admin, cut=graph.cut, work=estimates)
        folder = root / "externa"
        identity = run(folder, "voluntario", guarded=True)["identity"]
        filters = dict(project_id=pid, skill="costes", minutes=60, tokens=200)
        offers = run(folder, "hojas", filters, guarded=True)["leaves"]
        check.assertEqual({offer["event_id"] for offer in offers}, set(estimates))
        leaf = offers[0]
        question, event = leaf["question_id"], leaf["event_id"]
        graph = snapshot(pid)
        ready = mercado.availability(pid, graph=graph)
        blocked = dict(ready)
        blocked[question] = dict(ready[question], ready=False)
        for state, count in ((ready, 1), (blocked, 0)):
            summary = mercado.offers_at_cut(graph, ready=state, historical=False)
            check.assertEqual(summary[event], dict(published=count, free=count, occupied=0))
        with patch.object(mercado, "availability", return_value=blocked):
            check.assertNotIn(question, mercado.trial_leaves(pid, until=graph.cut, graph=graph))
            with check.assertRaises(ValueError):
                mercado.publish_trial_tasks(pid, user=admin, cut=graph.cut, work=estimates)

        data = dict(leaf=leaf, identity=identity, request_id=uuid4().hex,
                    transport="rest", alias="Luz", minutes=60, tokens=200)
        client = planificar._client(folder / "distribucion")
        for invalid in (dict(leaf, extra=True), dict(leaf, estimated_minutes=True)):
            with check.assertRaises(ValueError):
                hoja_local.participate(client, folder / "kit", dict(data, leaf=invalid),
                                       review=check.fail, work=check.fail)

        progress = dict(finding="Lectura ficticia", doubt="Escala", source_ids=[], pending=[],
                        next_step="Comparar unidades", reason="Cambio de turno")
        origin = hoja_local.participate(client, folder / "kit", data, review=lambda _: True,
                                       work=lambda _: dict(progress=progress))
        check.assertEqual(origin["status"], "released")
        other = root / "sucesora"
        successor = run(other, "voluntario", guarded=True)["identity"]
        check.assertNotEqual(successor, identity)
        second = dict(data, identity=successor, alias="Bruma", transport="mcp", request_id=uuid4().hex)
        client = planificar._client(other / "distribucion")

        def continue_work(lease):
            extract = lease["handoff"]
            check.assertEqual(extract["next_step"], progress["next_step"])
            check.assertEqual(extract["previous"]["tracking_url"], origin["tracking_url"])
            check.assertEqual(extract["previous"]["author"]["agent_id"], identity)
            check.assertNotIn(data["request_id"], str(lease))
            return dict(progress=dict(progress, next_step="Verificar la escala"),
                        delivery=dict(text="Contraste", source_ids=[], measured_tokens=7))

        ledger = list(FounderEvent.objects.order_by("pk").values())
        usage = UsageReport.objects.filter(reservation__project_id=pid).order_by("pk")
        before = list(usage.values())
        operation = _Profile.operation
        calls = []

        def transport(member, route):
            dispatch = operation(member, route)

            def send(op, *args, **kwargs):
                check.assertNotEqual(op, "submit_delivery")
                result = dispatch(op, *args, **kwargs)
                calls.append(op)
                return result

            return send

        availability = mercado.availability

        def inputs(*args, **kwargs):
            if "save_progress" in calls:
                return blocked
            return availability(*args, **kwargs)

        with (patch.object(_Profile, "operation", transport),
              patch.object(mercado, "availability", inputs),
              check.assertRaises((Rejected, OutcomeUnavailable))):
            hoja_local.participate(client, other / "kit", second, review=lambda _: True, work=continue_work)
        check.assertIn("save_progress", calls)
        rows = timeline(pid, event_id=event)
        check.assertEqual(rows.filter(kind="handoff.progress", actor_id=successor).count(), 1)
        check.assertFalse(rows.filter(kind="handoff.delivery").exists())
        check.assertEqual(list(usage.values()), before)
        check.assertEqual(list(FounderEvent.objects.order_by("pk").values()), ledger)


def _direct_server_guards():
    """O09 directo no elude la vigencia de una hoja ni el alcance de sus fuentes."""
    from types import SimpleNamespace
    from unittest.mock import patch
    from uuid import uuid4

    from pruebas import portal_case, salas
    from pruebas.relevo_hoja_case import _reserved_db, _same_trial, run
    from pruebas.round_case import sample_admin

    check = TestCase()
    root = Path(os.environ["TMPDIR"])
    _reserved_db("sqlite", str(root / "history.db"))
    check.assertTrue(root.is_absolute() and root.name.startswith("relevo-directo-")
                     and not root.is_symlink())
    check.assertFalse(root.stat().st_mode & 0o077 or any(root.iterdir()))
    portal_case.setup(root)
    from kit import planificar
    from servidor.agentes import hoja_local, mercado, relevo
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderEvent, UsageReport
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot
    from servidor.investigacion.models import Delivery

    class StopWork(Exception):
        pass

    class OutsideQuestionSources:
        """Existe al filtrar por proyecto, pero no dentro de las preguntas autorizadas."""

        def __init__(self, questions):
            self.questions = questions
            self.scoped = False

        def filter(self, **filters):
            check.assertEqual(filters, {"event__question_id__in": self.questions})
            self.scoped = True
            return self

        def count(self):
            return 0 if self.scoped else 1

    with _same_trial():
        admin = sample_admin()
        pid = salas.sample(admin, waiting=True).pk
        graph = snapshot(pid)
        leaves = mercado.trial_leaves(pid, until=graph.cut, graph=graph)
        check.assertTrue(leaves)
        estimates = {node["event_id"]: mercado.LeafWork("costes", 5, 90)
                     for node in leaves.values()}
        mercado.publish_trial_tasks(pid, user=admin, cut=graph.cut, work=estimates)
        folder = root / "directa"
        identity = run(folder, "voluntario", guarded=True)["identity"]
        filters = dict(project_id=pid, skill="costes", minutes=60, tokens=200)
        leaf = run(folder, "hojas", filters, guarded=True)["leaves"][0]
        question, event = leaf["question_id"], leaf["event_id"]
        data = dict(leaf=leaf, identity=identity, request_id=uuid4().hex,
                    transport="rest", alias="Luz", minutes=60, tokens=200)
        client = planificar._client(folder / "distribucion")
        rows = timeline(pid, event_id=event)
        usage = UsageReport.objects.filter(reservation__project_id=pid)
        before = list(usage.values())

        def work(_):
            # La reserva y la entrada al canal son reales; las llamadas siguientes
            # usan directamente O09, sin la revalidación previa de hoja_local.
            booking = rows.get(kind="market.reserve", actor_id=identity)
            session = mercado.Session(identity, booking.data["session_id"],
                                      frozenset({leaf["skill"]}), 60, 200,
                                      questions=frozenset({question}))

            def delivery(source_ids=()):
                uid = uuid4().hex
                return dict(session_id=booking.data["session_id"],
                            reservation_id=booking.data["reservation_id"], delivery_id=uid,
                            project_id=pid, question_id=question, task_id=leaf["task_id"],
                            task_version=leaf["task_version"], target_version=leaf["target_version"],
                            contribution_id=uuid4().hex, contribution_version="a1", run_id=uid,
                            source_ids=list(source_ids), text="Entrega directa ficticia")

            def reject(body, *, now, code):
                book = list(FounderEvent.objects.order_by("pk").values())
                deliveries = list(Delivery.objects.order_by("pk").values())
                reports = list(usage.order_by("pk").values())
                with check.assertRaises(Rejected) as caught:
                    relevo.submit_delivery(pid, session=session, delivery=body, now=now)
                _assert_code(check, caught.exception, code)
                check.assertEqual(list(FounderEvent.objects.order_by("pk").values()), book)
                check.assertEqual(list(Delivery.objects.order_by("pk").values()), deliveries)
                check.assertEqual(list(usage.order_by("pk").values()), reports)

            reject(delivery(), now=booking.data["expires_at"], code="reservation_expired")

            ready = mercado.availability(pid, graph=snapshot(pid))
            blocked = dict(ready)
            blocked[question] = dict(ready[question], ready=False)
            with patch.object(mercado, "availability", return_value=blocked):
                reject(delivery(), now=booking.data["at"], code="task_no_longer_open")

            # Doble aislado: sin el filtro de preguntas hay una fuente pública;
            # con el alcance de la sesión, esa fuente de otra pregunta desaparece.
            sources = OutsideQuestionSources(session.questions)
            manager = SimpleNamespace(filter=lambda **filters: sources)
            with patch.object(relevo, "PublicSource", SimpleNamespace(objects=manager)):
                reject(delivery([uuid4().hex]), now=booking.data["at"], code="unknown_source")
            check.assertTrue(sources.scoped)
            raise StopWork

        with check.assertRaises(StopWork):
            hoja_local.participate(client, folder / "kit", data, review=lambda _: True, work=work)
        check.assertFalse(rows.filter(kind="handoff.delivery").exists())
        check.assertFalse(Delivery.objects.filter(event_id=event).exists())
        check.assertEqual(list(usage.values()), before)


def _internal_check_guards():
    """O09 somete la comprobación interna atómica a alcance, ayuda y caducidad."""
    from types import SimpleNamespace
    from unittest.mock import patch
    from uuid import uuid4

    from pruebas import portal_case, salas
    from pruebas.relevo_hoja_case import _reserved_db, _same_trial
    from pruebas.round_case import sample_admin

    check = TestCase()
    root = Path(os.environ["TMPDIR"])
    _reserved_db("sqlite", str(root / "history.db"))
    check.assertTrue(root.is_absolute() and root.name.startswith("relevo-interna-")
                     and not root.is_symlink() and root.stat().st_uid == os.geteuid())
    check.assertFalse(root.stat().st_mode & 0o077 or any(root.iterdir()))
    portal_case.setup(root)
    from servidor.agentes import mercado, relevo
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderEvent, UsageReport
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot
    from servidor.investigacion.models import Delivery

    with _same_trial():
        admin = sample_admin()
        pid = salas.sample(admin, waiting=True).pk
        graph = snapshot(pid)
        leaves = mercado.trial_leaves(pid, until=graph.cut, graph=graph)
        check.assertTrue(leaves)
        question, node = next(iter(leaves.items()))
        event = node["event_id"]
        internal = uuid4().hex
        mercado.publish_task(pid, event, actor_id=str(admin.pk), task_id=internal, role="check",
                             target_version=f"V{node['version']}", skill="costes",
                             estimated_minutes=5, estimated_tokens=90, priority=1,
                             reason="Comprobación interna ficticia anterior al lote")
        session = mercado.Session("tercera-interna", "sesion-interna", frozenset({"costes"}),
                                  60, 200, questions=frozenset({question}))
        # La reserva pertenece a la vía interna y ya está caducada para el reloj
        # real con que el lote posterior comprueba si retiene la plaza.
        booking = mercado.reserve_task(pid, session=session, task_id=internal, task_version="t1",
                                       role="check", slot_id="slot_1", now=1)
        usage = UsageReport.objects.filter(reservation__project_id=pid)
        reports = list(usage.order_by("pk").values())
        founders = list(FounderEvent.objects.order_by("pk").values())

        def delivery():
            uid = uuid4().hex
            return dict(session_id=session.session_id, reservation_id=booking["reservation_id"],
                        delivery_id=uid, run_id=uid, project_id=pid, question_id=question,
                        task_id=internal, task_version=booking["task_version"],
                        target_version=booking["target_version"], contribution_id=uuid4().hex,
                        contribution_version="a1", source_ids=[], text="Entrega interna ficticia")

        def writes():
            return (list(timeline(pid).order_by("pk").values()),
                    list(Delivery.objects.order_by("pk").values()),
                    list(usage.order_by("pk").values()),
                    list(FounderEvent.objects.order_by("pk").values()))

        def reject(body, *, now, code, scoped=None):
            before = writes()
            with check.assertRaises(Rejected) as caught:
                relevo.submit_delivery(pid, session=scoped or session, delivery=body, now=now)
            _assert_code(check, caught.exception, code)
            check.assertEqual(writes(), before)

        # El doble evita que una ausencia de entrada al canal oculte el fallo:
        # sin las nuevas guardas, la entrega podría continuar hasta depositarse.
        joined = SimpleNamespace(sequence=1, data=dict(question_id=question))
        with (patch.object(relevo, "_join", return_value=joined),
              patch.object(relevo.canales, "_receipt",
                           return_value=dict(tracking_url="/seguimiento/interno-ficticio/"))):
            limited = mercado.Session(session.agent_id, session.session_id, frozenset({"costes"}),
                                      60, 200, questions=frozenset())
            reject(delivery(), now=booking["at"], code="permission_denied", scoped=limited)

            ready = mercado.availability(pid, graph=snapshot(pid))
            blocked = dict(ready)
            blocked[question] = dict(ready[question], ready=False)
            with patch.object(mercado, "availability", return_value=blocked):
                reject(delivery(), now=booking["at"], code="task_no_longer_open")

            estimates = {leaf["event_id"]: mercado.LeafWork("costes", 5, 90)
                         for leaf in leaves.values()}
            mercado.publish_trial_tasks(pid, user=admin, cut=snapshot(pid).cut, work=estimates)
            reject(delivery(), now=booking["expires_at"], code="reservation_expired")

        check.assertFalse(timeline(pid, event_id=event).filter(kind="handoff.delivery").exists())
        check.assertFalse(Delivery.objects.filter(event_id=event).exists())
        check.assertEqual(list(usage.order_by("pk").values()), reports)
        check.assertEqual(list(FounderEvent.objects.order_by("pk").values()), founders)


def _matching_lease():
    """Una respuesta O05 cruzada se revierte antes de mostrar el avance al sucesor."""
    from unittest.mock import patch
    from uuid import uuid4

    from pruebas import portal_case, salas
    from pruebas.relevo_hoja_case import _reserved_db, _same_trial, run
    from pruebas.round_case import sample_admin

    check = TestCase()
    root = Path(os.environ["TMPDIR"])
    _reserved_db("sqlite", str(root / "history.db"))
    check.assertTrue(root.is_absolute() and root.name.startswith("relevo-plaza-")
                     and not root.is_symlink() and root.stat().st_uid == os.geteuid())
    check.assertFalse(root.stat().st_mode & 0o077 or any(root.iterdir()))
    portal_case.setup(root)
    from django.core.exceptions import PermissionDenied
    from kit import planificar
    from servidor.agentes import hoja_local, mercado
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import UsageReport
    from servidor.agentes.turno_local import _Profile
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot

    with _same_trial():
        admin = sample_admin()
        pid = salas.sample(admin, waiting=True).pk
        graph = snapshot(pid)
        leaves = mercado.trial_leaves(pid, until=graph.cut, graph=graph)
        work = {node["event_id"]: mercado.LeafWork("costes", 5, 90) for node in leaves.values()}
        mercado.publish_trial_tasks(pid, user=admin, cut=graph.cut, work=work)
        folder = root / "externa"
        identity = run(folder, "voluntario", guarded=True)["identity"]
        filters = dict(project_id=pid, skill="costes", minutes=60, tokens=200)
        leaf = run(folder, "hojas", filters, guarded=True)["leaves"][0]
        question, event = leaf["question_id"], leaf["event_id"]
        graph = snapshot(pid)
        ready = mercado.availability(pid, graph=graph)
        summary = mercado.offers_at_cut(graph, ready=ready, historical=False)
        check.assertEqual(summary[event], dict(published=1, free=1, occupied=0))
        missing = dict(ready)
        del missing[question]
        for state in (missing, {**ready, question: {"ready": "pendiente"}}):
            masked = mercado.offers_at_cut(graph, ready=state, historical=False)
            check.assertEqual(masked, {**summary, event: dict(published=0, free=0, occupied=0)})

        client = planificar._client(folder / "distribucion")
        data = dict(leaf=leaf, identity=identity, request_id=uuid4().hex,
                    transport="mcp", alias="Luz", minutes=60, tokens=200)
        changes = timeline(pid).filter(sequence__gt=graph.cut)
        usage = UsageReport.objects.filter(reservation__project_id=pid).order_by("pk")
        reports = list(usage.values())
        operation = _Profile.operation
        for alteration, error in ((dict(expires_at=0), PermissionDenied),
                                  (dict(expires_at=2**62), PermissionDenied),
                                  (dict(reservation_id=uuid4().hex), Rejected),
                                  (dict(handoff=dict(progress_id="avance-ajeno",
                                                     next_step="Dato privado ajeno")), PermissionDenied)):
            calls = []

            def transport(member, route):
                dispatch = operation(member, route)

                def send(op, *args, **kwargs):
                    reply = dispatch(op, *args, **kwargs)
                    calls.append(op)
                    return reply | alteration if op == "reserve_task" else reply

                return send

            with patch.object(_Profile, "operation", transport), check.assertRaises(error):
                hoja_local.participate(client, folder / "kit", data, review=lambda _: True, work=check.fail)
            check.assertEqual(calls[-1], "reserve_task")
            check.assertNotIn("save_progress", calls)
            check.assertNotIn("submit_delivery", calls)
            check.assertNotIn("report_delivery_usage", calls)
            check.assertFalse(changes.exists())
            check.assertEqual(list(usage.values()), reports)
            check.assertFalse(list((folder / "kit").glob("agentes/*/turnos/" + data["request_id"])))

