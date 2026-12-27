"""Propuestas locales de La Horda desde el selector real con reinicio del anfitrión."""

from datetime import UTC, datetime
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import time
import unittest
from unittest.mock import patch


@unittest.skipUnless(find_spec("django"), "Falta Django")
class FounderTurnTests(unittest.TestCase):
    def test_turns_and_restart(self):
        with tempfile.TemporaryDirectory(prefix="fundador-") as root:
            for phase in ("inicio", "reanudar"):
                result = subprocess.run(
                    [sys.executable, "-B", "-W", "error", "-m", "pruebas.test_turno_fundador", root, phase],
                    cwd=Path(__file__).resolve().parents[1], text=True, capture_output=True, timeout=70,
                    env=dict(PATH=os.defpath, TMPDIR=root, LA_HORDA_SOLO_FICTICIOS="1",
                             LA_HORDA_BASE_RESERVADA=f"sqlite:{root}/history.db"))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("OK " + phase, result.stdout)


def exercise(root, phase):
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import AnonymousUser
    from django.core.exceptions import PermissionDenied
    from django.db import connection
    from kit import planificar
    from pruebas.panel_case import pause
    from pruebas.portal_case import administrator, check
    from pruebas.test_ejecucion import connections
    from pruebas.test_kit_cliente import LocalProvider
    from servidor.administracion.configuracion import effective_settings
    from servidor.administracion.proyectos import activate
    from servidor.agentes import ejecucion, fundadores, intentos, planificacion
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderAttempt, FounderEvent
    from servidor.agentes.turno_fundador import propose
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.ayuda import request_help
    from servidor.tareas import run_local_turn

    control = root / "control.json"

    def directory(name):
        return root / "perfiles" / name.lower()

    if phase == "inicio":
        _, admin = administrator()
        identities = {}
        for name in fundadores.PROFILES:
            path = directory(name)
            path.mkdir(mode=0o700, parents=True)
            client = planificar.distribution(path)
            identities[name] = client.open_profile(path / "kit", name.lower()).agent_id
        now = int(time())
        rates = {m: dict(version="ensayo", input=0, cache=0, output=0) for m in fundadores.PROFILES.values()}
        fundadores.connect(user=admin, identities=identities, daily_tokens=900, period_start=now-1,
                            period_end=now+3600, rates=rates, included_micros=0, included_only=True,
                            reason="Turnos de ensayo", require_contact=True)
        saved = dict(identities=identities, turns=[])
    else:
        admin = get_user_model().objects.get(username="admin")
        saved = json.loads(control.read_text())
        identities = saved["identities"]

    links = connections(root, identities, admin, lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    fundadores.record_connections(links, user=admin)

    def provider(name, answer=None):
        model = LocalProvider(answer)
        model.model = links[name].ficha()["model"]
        return model

    def balance():
        book = fundadores.summary(user=admin)
        return tuple(book[k] for k in ("confirmed_tokens", "reserved_tokens", "active_sessions"))

    if phase == "reanudar":
        for assignment, expected in saved["turns"]:
            name, pid = assignment["founder"], assignment["project_id"]
            model = provider(name)
            rows = timeline(pid)
            before = rows.count(), FounderEvent.objects.count()
            check.assertEqual(propose(directory(name), assignment, links[name], model, user=admin), expected)
            check.assertEqual((rows.count(), FounderEvent.objects.count()), before)
            check.assertEqual(model.requests, [])
        check.assertEqual(balance(), (72, 200, 2))
        check.assertEqual(FounderAttempt.objects.filter(reconciled_at__isnull=True).count(), 2)
        return

    def project(owner=admin, starter=admin, *, simulated=True):
        question = "¿Qué sala ficticia ofrece más turnos?"
        if simulated:
            item = activate(user=owner, question=question)
        else:
            config = effective_settings()
            config["trial"]["simulated_agents"] = False
            with patch("servidor.administracion.proyectos.effective_settings", return_value=config):
                item = activate(user=owner, question=question)
        grant = ejecucion.start(item.pk, item.root_id, user=starter, target_version="V1", estimated_minutes=6,
                                estimated_tokens=90, margin=10, require_contact=True)
        check.assertEqual(grant["status"], "open")
        return item

    def turn(item, name, answer=None):
        model = provider(name, answer)

        def call(assignment, link):
            check.assertEqual(assignment["founder"], name)
            result = propose(directory(name), assignment, link, model, user=admin)
            saved["turns"].append([assignment, result])
            return result

        result = run_local_turn(item.pk, [(item.root_id, identities[name])], user=admin, links=links, call=call)
        check.assertEqual(len(model.requests), 1)
        return result

    item = project()
    rows = timeline(item.pk)
    grant = ejecucion.next_assignment(item.pk, [(item.root_id, identities["Atlas"])], user=admin, links=links)
    model = provider("Atlas")
    before = rows.count(), FounderEvent.objects.count()
    with check.assertRaises(PermissionDenied):
        propose(directory("Atlas"), grant, links["Atlas"], model, user=AnonymousUser())
    other_admin = get_user_model().objects.create_superuser(username="otro")
    with check.assertRaises(PermissionDenied):
        propose(directory("Atlas"), grant, links["Atlas"], model, user=other_admin)
    with check.assertRaises(PermissionDenied):
        propose(directory("Atlas"), grant, links["Nara"], model, user=admin)
    with check.assertRaises(PermissionError):
        propose(directory("Nara"), grant, links["Atlas"], model, user=admin)
    with check.assertRaises(Rejected):
        propose(directory("Atlas"), dict(grant, task_version="t2"), links["Atlas"], model, user=admin)
    with patch.object(model, "local_only", False), check.assertRaises(ValueError):
        propose(directory("Atlas"), grant, links["Atlas"], model, user=admin)
    with patch.object(model, "model", "desconocido"), check.assertRaises(PermissionError):
        propose(directory("Atlas"), grant, links["Atlas"], model, user=admin)

    def interrupt(project, attempt, session, now):
        check.assertTrue(connection.in_atomic_block)
        check.assertEqual(FounderAttempt.objects.get(pk=attempt.pk).state, "reservado")
        check.assertEqual(balance(), (0, 100, 1))
        raise ConnectionResetError

    with patch.object(intentos, "_reclamar", side_effect=interrupt), check.assertRaises(ConnectionResetError):
        propose(directory("Atlas"), grant, links["Atlas"], model, user=admin)
    check.assertFalse(FounderAttempt.objects.exists())
    check.assertEqual(balance(), (0, 0, 0))
    check.assertEqual((rows.count(), FounderEvent.objects.count()), before)

    # La raíz, el permiso y la conexión exigen el mismo administrador.
    with check.assertRaises(PermissionDenied):
        project(owner=other_admin)
    with check.assertRaises(PermissionDenied):
        project(starter=other_admin)
    for forbidden, caller in ((project(other_admin, other_admin), other_admin), (project(simulated=False), admin)):
        selection = ejecucion.next_assignment(forbidden.pk, [(forbidden.root_id, identities["Atlas"])],
                                               user=caller, links=links)
        check.assertIsNotNone(selection)
        records = timeline(forbidden.pk)
        before = records.count(), FounderEvent.objects.count()
        with check.assertRaises(PermissionDenied):
            propose(directory("Atlas"), selection, links["Atlas"], model, user=caller)
        check.assertEqual((records.count(), FounderEvent.objects.count()), before)
    check.assertEqual(model.requests, [])

    def verify(request):
        check.assertFalse(connection.in_atomic_block)
        attempt = FounderAttempt.objects.get(request_id=request["request_id"])
        check.assertEqual((attempt.state, attempt.run_id, attempt.permission_sequence),
                          ("enviando", request["run_id"], request["permission_sequence"]))
        check.assertEqual(attempt.reservation_id, rows.get(kind="market.reserve",
                                                          actor_id=attempt.holder_id).data["reservation_id"])
        check.assertNotEqual(request["request_id"], request["run_id"])
        check.assertEqual(set(request["input"]), {"objective", "criteria", "context"})
        return LocalProvider.valid(request)

    for name in ("Atlas", "Nara"):
        result = turn(item, name, verify)
        original = rows.get(kind="round.initial", actor_id=identities[name])
        check.assertEqual(result, dict(state="completed", sequence=original.sequence))
        attempt = FounderAttempt.objects.get(holder_id=identities[name])
        check.assertEqual(attempt.usage, dict(source="adapter", state="measured", input_tokens=4,
                                              cache_tokens=1, output_tokens=7))
        check.assertEqual(attempt.receipt["sequence"], original.sequence)
        check.assertEqual(attempt.run_id, saved["turns"][-1][0]["run_id"])
    check.assertTrue(planificacion.receipts_match(rows))
    check.assertEqual(balance(), (24, 0, 0))
    check.assertEqual(rows.filter(kind="market.release").count(), 2)

    item = project()

    def stop(request):
        pause(item, admin, "pause")
        return LocalProvider.valid(request)

    check.assertEqual(turn(item, "Atlas", stop), dict(state="paused"))
    pause(item, admin, "resume")
    saved["turns"][-1][1] = dict(state="not_deposited")

    def invalid(request):
        return dict(LocalProvider.valid(request), output={})

    check.assertEqual(turn(item, "Nara", invalid), dict(state="invalid_output"))
    saved["turns"][-1][1] = dict(state="not_deposited")
    check.assertFalse(timeline(item.pk).filter(kind="round.initial").exists())
    check.assertEqual(balance(), (48, 0, 0))

    # El último control expira cuando ya se había escrito el original.
    item = project()
    with patch.object(intentos, "time", side_effect=[time(), time(), 2**62]):
        check.assertEqual(turn(item, "Vega"), dict(state="reservation_expired"))
    saved["turns"][-1][1] = dict(state="not_deposited")
    check.assertFalse(timeline(item.pk).filter(kind__in=("round.initial", "planning.receipt")).exists())
    check.assertEqual(balance(), (60, 0, 0))

    item = project()

    def missing_input(request):
        request_help(item.pk, item.root_id, actor_id="equipo", request_id="H7", category="datos",
                     attempts="Lectura del inventario", action="Aportar el registro",
                     need="Horario de cada sala", responsible="Archivo")
        return LocalProvider.valid(request)

    check.assertEqual(turn(item, "Iris", missing_input), dict(state="task_no_longer_open"))
    saved["turns"][-1][1] = dict(state="not_deposited")
    blocked = timeline(item.pk)
    check.assertFalse(blocked.filter(kind__in=("round.initial", "planning.receipt")).exists())
    check.assertEqual(blocked.filter(kind="market.release").count(), 1)
    check.assertEqual(balance(), (72, 0, 0))

    # Un corte tras guardar el original revierte también el acuse y el gasto.
    item = project()
    assignment = ejecucion.next_assignment(item.pk, [(item.root_id, identities["Atlas"])], user=admin, links=links)
    with patch.object(intentos, "_conciliar", side_effect=ConnectionResetError), check.assertRaises(ConnectionResetError):
        propose(directory("Atlas"), assignment, links["Atlas"], model, user=admin)
    check.assertEqual(len(model.requests), 1)
    saved["turns"].append([assignment, dict(state="uncertain")])
    check.assertFalse(timeline(item.pk).filter(kind__in=("round.initial", "planning.receipt", "market.release")).exists())
    check.assertEqual(balance(), (72, 100, 1))

    item = project()

    def outage(request):
        raise ConnectionResetError

    check.assertEqual(turn(item, "Nara", outage), dict(state="uncertain"))
    pending = FounderAttempt.objects.get(project_id=item.pk)
    check.assertEqual((pending.state, pending.usage, pending.receipt), ("incierto", None, None))
    check.assertEqual(balance(), (72, 200, 2))
    check.assertEqual(FounderEvent.objects.filter(kind="start").count(), 8)
    check.assertEqual(FounderEvent.objects.filter(kind="settle").count(), 6)
    check.assertIsNone(run_local_turn(item.pk, [(item.root_id, identities["Iris"])],
                                      user=admin, links=links, call=check.fail))
    control.write_text(json.dumps(saved))


if __name__ == "__main__":
    from pruebas.portal_case import reconnect, setup

    root, phase = Path(sys.argv[1]), sys.argv[2]
    (setup if phase == "inicio" else reconnect)(root)
    exercise(root, phase)
    print("OK " + phase)
