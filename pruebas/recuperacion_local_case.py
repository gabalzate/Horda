"""I13. Dos cortes reales del cliente de las salas y consultas en procesos nuevos."""
from collections import Counter
from contextlib import closing, redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from unittest.mock import patch

from django.db import connection

from kit.adaptadores.tuberias import encode
from kit.nucleo.envios import Outbox, delivery_digest
from kit.nucleo.instalar import private, read_private_json
from pruebas import intercambio, recorrido_local as local
from pruebas.portal_case import check
from pruebas.recorrido_local_case import fingerprint, run
from pruebas.reserva_local_case import client_library


def receipt_trace(receipt):
    """Contrastar el recibo completo entre procesos sin exponer el contenido de la entrega."""
    return dict(receipt_id=receipt["receipt_id"], sha256=sha256(encode(receipt)).hexdigest())


def host_process(base, phase, question, transport, client=""):
    """Interrumpir la entrega, el informe, la consulta o la devolución del acuse."""
    folder, kit = base / "salas", base / client / "kit"
    with local.open_trial(folder):
        from pruebas import reserva_local
        from servidor.agentes.participacion import ConnectedTrial

    clients, calls, received = [], [], []
    requests = Counter()
    host_dispatch = ConnectedTrial.dispatch
    exchange = intercambio.call
    admit = ConnectedTrial.admit
    report = ConnectedTrial.report_delivery_usage
    saved = phase in ("revocar-acuse", "tras-acuse", "repetir-acuse")
    querying = saved or phase in ("consultar", "denegada", "incompleta", "corte-consulta", "antes-acuse", "ajeno")
    acknowledge = ConnectedTrial.acknowledge_saved

    def interrupt_ack(host, session, receipt, *, proof):
        requests["acknowledge_saved"] += 1
        if phase == "antes-acuse":
            raise ConnectionResetError("Corte tras guardar el comprobante")
        link = acknowledge(host, session, receipt, proof=proof)
        if phase == "tras-acuse":
            check.assertFalse(connection.in_atomic_block)
            raise ConnectionResetError("Corte al devolver el acuse confirmado")
        return link

    class Observed(reserva_local.Pipes):
        def __init__(self, child, **options):
            super().__init__(child, **options)
            clients.append(child)

    def count(host, op, envelope, **options):
        if op in ("submit_delivery", "get_outcome"):
            requests[op] += 1
        reply = host_dispatch(host, op, envelope, **options)
        if op == "get_outcome" and reply.get("result", {}).get("reception") == "recorded":
            body, receipt = envelope["input"], reply["result"]
            session = host.service.admissions[body["session_id"]].session
            check.assertEqual(body, dict(session_id=session.session_id, delivery_id=receipt["delivery_id"]))
            check.assertEqual(session.agent_id, receipt["agent_id"])
            check.assertNotEqual(session.session_id, receipt["session_id"])
        return reply

    def observe(root, trust, route, op, envelope, dispatch, **options):
        check.assertEqual(route, transport)
        calls.append(op)

        def service(name, request):
            if name == "submit_delivery" and phase == "antes":
                raise ConnectionResetError("Corte antes de llegar al servicio")
            reply = dispatch(name, request)
            if name == "get_outcome" and phase == "incompleta":
                check.assertEqual(reply["result"]["reception"], "recorded")
                return {"result": {"reception": "recorded", "delivery_id": request["input"]["delivery_id"]}}
            if name == "get_outcome" and phase == "corte-consulta":
                # O10 añade el estado de revisión y crédito al comprobante de O09.
                receipt = reply["result"].copy()
                check.assertEqual(receipt["reception"], "recorded")
                check.assertEqual(receipt.pop("target_current"), receipt["target_version"])
                check.assertEqual(receipt.pop("review"), "pending")
                check.assertIsNone(receipt.pop("verdict"))
                check.assertIsNone(receipt.pop("impact"))
                check.assertEqual(receipt.pop("credit")["agent_id"], receipt["agent_id"])
                received.append(receipt_trace(receipt))
                raise ConnectionResetError("Corte antes de devolver el comprobante al cliente")
            if name == "submit_delivery":
                check.assertIn(phase, ("despues", "antes-informe", "medida"))
                check.assertEqual(reply["result"]["reception"], "recorded")
                check.assertFalse(connection.in_atomic_block)
                received.append(receipt_trace(reply["result"]))
                if phase == "despues":
                    raise ConnectionResetError("Corte después de confirmar la transacción")
            return reply

        return exchange(root, trust, route, op, envelope, service, **options)

    def interrupt_usage(host, session, uid, counters, *, proof):
        requests["report_delivery_usage"] += 1
        check.assertFalse(connection.in_atomic_block)
        if phase == "antes-informe":
            raise ConnectionResetError("Corte antes de registrar el informe de consumo")
        check.assertEqual(phase, "medida")
        check.assertEqual(report(host, session, uid, counters, proof=proof), 1234)
        check.assertFalse(connection.in_atomic_block)
        raise ConnectionResetError("Corte después del informe de consumo")

    def limit(host, session, **options):
        if querying:
            check.assertEqual(session.tokens, 0)
            for action in (*reserva_local.DELIVERY_STEPS, "report_delivery_usage", "renew_reservation",
                           "session_brief", "resume", "collaborate", "join_channel"):
                check.assertIs(options["authorize"](action), action in {"join_channel", "get_outcome"})
            if phase in ("denegada", "revocar-acuse"):
                # Revocar la consulta en el anfitrión sin alterar el permiso de entrada.
                options["authorize"] = lambda action, **kw: action == "join_channel"
        return admit(host, session, **options)

    command = ["recorrido_local", str(folder), "--hoja", question, "--transporte", transport, "--json"]
    command.extend(["--recuperar", str(kit)] if querying else ["--reservar", str(kit), "--entregar"])
    output, error = StringIO(), StringIO()
    with (patch.object(reserva_local, "ROOT", base / "cliente-aislado"), patch.object(sys, "argv", command),
          patch.object(reserva_local, "Pipes", Observed), patch.object(ConnectedTrial, "admit", limit),
          patch.object(ConnectedTrial, "dispatch", count),
          patch.object(ConnectedTrial, "acknowledge_saved", interrupt_ack),
          patch.object(ConnectedTrial, "report_delivery_usage", interrupt_usage),
          patch.object(intercambio, "call", observe), redirect_stdout(output), redirect_stderr(error)):
        status = local.main()
    child, = clients
    check.assertIsNotNone(child.returncode)
    check.assertTrue(child.stdin.closed and child.stdout.closed)
    check.assertNotEqual(child.pid, os.getpid())
    check.assertIsNone(connection.connection)
    check.assertEqual(requests.pop("report_delivery_usage", 0), int(phase in ("antes-informe", "medida")))
    if phase == "ajeno":
        check.assertEqual(calls, ["open_session"])
        check.assertEqual(requests, {})
        check.assertEqual(status, 2, error.getvalue())
        check.assertIn("un único intento", error.getvalue())
        check.assertFalse(output.getvalue())
        result = None
    elif querying:
        check.assertEqual(calls, ["open_session"] if saved else ["open_session", "get_outcome"], error.getvalue())
        attempts = int(saved or phase == "antes-acuse" or (phase == "consultar" and status == 0))
        check.assertEqual(requests.pop("acknowledge_saved", 0), attempts)
        check.assertEqual(requests, {} if saved else {"get_outcome": 1})
        if phase in ("consultar", "repetir-acuse"):
            check.assertFalse(error.getvalue())
            check.assertEqual(child.returncode, 0)
            result = json.loads(output.getvalue())
            check.assertEqual(status, 3 if result["reception"] == "pending" else 0)
        else:
            check.assertFalse(output.getvalue())
            denied = phase in ("denegada", "revocar-acuse")
            check.assertEqual(status, 2 if denied else 1, error.getvalue())
            check.assertIn("rechazada" if denied else "sin confirmar", error.getvalue())
            if denied:
                check.assertIn("permisos del perfil y de la sesión", error.getvalue())
                check.assertNotIn("--recuperar", error.getvalue())
            else:
                check.assertIn("--recuperar", error.getvalue())
            # Solo el anfitrión conserva la huella para cotejarla en el proceso de prueba.
            result = received if phase == "corte-consulta" else None
    else:
        check.assertEqual(calls, ["explore", "open_session", "select_task", "reserve_task", "save_progress",
                                  "submit_delivery"], error.getvalue())
        check.assertEqual(requests, {} if phase == "antes" else {"submit_delivery": 1})
        check.assertEqual(len(received), int(phase != "antes"))
        check.assertEqual(status, 1)
        check.assertIn("Ensayo sin confirmar", error.getvalue())
        check.assertIn("mcp-stdio" if transport == "mcp" else "rest-django", error.getvalue())
        check.assertIn("--recuperar antes de reenviar", error.getvalue())
        check.assertFalse(output.getvalue())
        check.assertNotEqual(child.returncode, 0)
        result = received
    print(json.dumps([os.getpid(), child.pid, result]))


def inspect_attempt(base, project, leaf, *, recorded, acknowledged, queries, original_receipt=None, ack_pending=False):
    from servidor.agentes import relevo
    from servidor.agentes.models import DeliveryBinding
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery, Task

    event = leaf["event_id"]
    rows = timeline(project.pk, event_id=event)
    binding = DeliveryBinding.objects.get(event_id=event)
    uid, sid = binding.pk, binding.session_id
    owner = dict(agent_id=binding.agent_id, session_id=sid)
    box = Outbox(base / "kit" / "entregas" / f"{uid}.sqlite")
    check.assertEqual(box.pending(**owner), [] if acknowledged or ack_pending else [uid])
    scope = box.reference(**owner, delivery_id=uid).scope
    check.assertEqual(box.awaiting_ack(scope=scope, session_id="otra", authorized=lambda op: op == "get_outcome"),
                      [uid] if ack_pending else [])
    with closing(sqlite3.connect(box.path.as_uri() + "?mode=ro", uri=True)) as db:
        original, attempted, stored = db.execute("SELECT original, attempted, receipt FROM requests").fetchone()
    body = json.loads(original)
    check.assertEqual((attempted, delivery_digest(body)), (1, binding.delivery_sha256))
    check.assertEqual((body["session_id"], body["delivery_id"], body["task_id"]), (sid, uid, leaf["task_id"]))
    lease = rows.get(kind="market.reserve")
    check.assertEqual(lease.data["reservation_id"], body["reservation_id"])
    check.assertEqual(rows.get(kind="handoff.progress").data["input"]["session_id"], sid)
    check.assertFalse(rows.filter(kind__in=("market.release", "market.renew", "study.decision")).exists())
    joined, *later = rows.filter(kind="channel.join")
    check.assertEqual(joined.data["session_key"], sha256(sid.encode()).hexdigest())
    check.assertEqual(len(later), queries)
    check.assertEqual(len({r.data["session_key"] for r in [joined, *later]}), 1 + queries)
    for row in [joined, *later]:
        check.assertEqual(row.actor_id, binding.agent_id)
        check.assertNotIn("credit_name", row.data["author"])
    check.assertEqual(binding.acknowledged, acknowledged)
    check.assertEqual(stored is not None, acknowledged or ack_pending)
    check.assertEqual(rows.filter(kind="handoff.delivery").count(), int(recorded))
    check.assertEqual(Delivery.objects.filter(event_id=event).count(), int(recorded))
    check.assertEqual(Task.objects.filter(receipt__event_id=event).count(), int(recorded))
    public = relevo.public_deliveries(project.pk, joined.pk)
    if not recorded:
        check.assertIsNone(binding.receipt_id)
        check.assertEqual(public, [])
        return fingerprint(box.path)

    entry = rows.get(kind="handoff.delivery")
    receipt = Delivery.objects.get(event_id=event)
    check.assertEqual((entry.data["input"], entry.data["join_sequence"]), (body, joined.sequence))
    check.assertEqual((binding.receipt_id, receipt.delivery_id), (receipt.pk, uid))
    check.assertEqual(Task.objects.get(receipt=receipt).receipt_id, receipt.pk)
    item, = public
    check.assertTrue(item["own"])
    check.assertEqual(item["author"], joined.data["author"])
    check.assertEqual(item["tracking_url"], lease.data["tracking_url"])
    check.assertEqual((item["receipt_id"], item["received_at"], item["late"]),
                      (str(receipt.pk), receipt.received_at.isoformat(), False))
    if acknowledged or ack_pending:
        saved = json.loads(stored)
        check.assertEqual(saved, {k: v for k, v in relevo._receipt(entry).items() if k != "tracking_url"})
        check.assertEqual(receipt_trace(dict(saved, tracking_url=item["tracking_url"])), original_receipt)
    return {k: item[k] for k in ("reception", "receipt_id", "received_at", "late", "tracking_url",
                                 "task_id", "task_version", "target_version")}


def console_example(base, *, as_json=False):
    """K32. Las dos órdenes del manual usan procesos nuevos y solo comparten las carpetas."""
    folder, kit = private(base / "salas de ensayo"), private(base / "kit")
    check.assertFalse(any(folder.iterdir()) or any(kit.iterdir()))
    send, read = ("rest", "mcp") if as_json else ("mcp", "rest")
    options = ["--json"] if as_json else []
    first = run(folder, "--iniciar", "--hoja", "P2", "--reservar", kit, "--entregar",
                "--cortar-cliente", "--transporte", send, *options)
    profile = kit / ".perfiles.json"
    selection = read_private_json(profile)
    agent = selection["profiles"][selection["active"]]
    with local.open_trial(folder) as project:
        from servidor.agentes import relevo
        from servidor.agentes.models import UsageReport
        from servidor.investigacion.acciones import timeline

        leaf = local._recovery_leaf(project, "P2")
        before = inspect_attempt(base, project, leaf, recorded=True, acknowledged=False, queries=0)
        original = relevo._receipt(timeline(project.pk).get(kind="handoff.delivery"))
        check.assertEqual(original["agent_id"], agent)
        check.assertFalse(UsageReport.objects.exists())

    second = run(folder, "--hoja", "P2", "--recuperar", kit, "--transporte", read, *options)
    check.assertEqual(read_private_json(profile), selection)
    with local.open_trial(folder) as project:
        after = inspect_attempt(base, project, leaf, recorded=True, acknowledged=True, queries=1,
                                original_receipt=receipt_trace(original))
        check.assertEqual(after, before)
        check.assertFalse(UsageReport.objects.exists())

    link = original["tracking_url"]
    if as_json:
        check.assertEqual(first, dict(status="interrupted", question_id="P2", tracking_url=link,
                                      transport="rest-django", next_step="get_outcome"))
        check.assertEqual(second, before)
    else:
        check.assertIn("La Horda · Ensayo local · P2 · mcp-stdio", first)
        check.assertIn("Kit verificado. Avance guardado.", first)
        check.assertIn("Paso pendiente · --hoja P2 --recuperar KIT", first)
        check.assertIn("Consumo sin medir. Saldo desconocido.", first)
        check.assertNotIn("Sesión cerrada", first)
        check.assertNotIn(original["receipt_id"], first)
        check.assertIn("Acuse confirmado sin reenviar el aporte", second)
        check.assertIn(original["receipt_id"], second)
        check.assertIn(original["received_at"], second)
        check.assertIn("--seguimiento", second)
        check.assertEqual(second.splitlines()[-1], link)
        for output in (first, second):
            check.assertEqual(output.count(link), 1)
            for hidden in ("://", str(base), "PRIVATE KEY", original["session_id"], original["delivery_id"],
                           "tokens", "Consumo confirmado"):
                check.assertNotIn(hidden, output)
    print(f"{send} -> {read} · instalación limpia · 1 corte · 1 comprobante · sin informe de consumo")


def run_pair(base, processes, phase, question, transport, *options):
    response = subprocess.run(
        [sys.executable, "-B", "-W", "error", "-m", "pruebas.recuperacion_local_case",
         str(base), phase, question, transport, *options],
        capture_output=True, text=True, timeout=15, env={"PATH": os.defpath, "TMPDIR": str(base)})
    check.assertEqual(response.returncode, 0, response.stderr)
    check.assertFalse(response.stderr)
    host, client, result = json.loads(response.stdout)
    check.assertNotEqual(host, client)
    check.assertTrue(processes.isdisjoint({host, client}))
    processes.update({host, client})
    return result


def exercise(base, *, measured=False, interrupt=False):
    folder = base / "salas"
    first, second = run(folder, "--iniciar", "--json")["leaves"]
    client_library(base / "cliente-aislado")
    processes = set()

    def step(phase, leaf, transport):
        return run_pair(base, processes, phase, leaf["question_id"], transport)

    send, recover = ("rest", "mcp") if measured else ("mcp", "rest")
    phase = "despues" if interrupt else "antes-informe"
    original_receipt, = step("medida" if measured else phase, first, send)
    check.assertEqual(step("antes", second, recover), [])
    with local.open_trial(folder) as project:
        from servidor.agentes.consumo import coverage
        from servidor.agentes.models import FounderEvent, UsageReport
        from servidor.investigacion.acciones import timeline

        expected = inspect_attempt(base, project, first, recorded=True, acknowledged=False, queries=0)
        check.assertEqual(original_receipt["receipt_id"], expected["receipt_id"])
        untouched = inspect_attempt(base, project, second, recorded=False, acknowledged=False, queries=0)
        check.assertEqual(local.available(project, "es")["leaves"], [])
        before = list(timeline(project.pk).values())
        totals = coverage(project.pk)
        check.assertEqual(totals["unreported_reservations"], 1 if measured else 2)
        check.assertEqual(totals["volunteers"]["measured"], 1234 if measured else 0)
        reports = list(UsageReport.objects.values())
        check.assertEqual(len(reports), int(measured))
        if measured:
            data = timeline(project.pk, event_id=first["event_id"]).get(kind="handoff.delivery").data
            check.assertEqual(reports[0]["run_id"], data["input"]["run_id"])

    check.assertIsNone(step("denegada", first, "rest"))
    check.assertIsNone(step("incompleta", first, "mcp"))
    with local.open_trial(folder) as project:
        check.assertEqual(inspect_attempt(base, project, first, recorded=True, acknowledged=False, queries=2), expected)
    check.assertEqual(step("consultar", second, "mcp"), {"reception": "pending"})
    # En el caso combinado hay medición confirmada y se pierde una respuesta de consulta válida.
    repeated = measured and interrupt
    if repeated:
        check.assertEqual(step("corte-consulta", first, recover), [original_receipt])
        with local.open_trial(folder) as project:
            check.assertEqual(inspect_attempt(base, project, first, recorded=True, acknowledged=False,
                                              queries=3), expected)
            check.assertEqual(inspect_attempt(base, project, second, recorded=False, acknowledged=False,
                                              queries=1), untouched)
    if interrupt:
        cuts = [("antes-acuse", recover), ("revocar-acuse", recover), ("tras-acuse", recover)]
        if repeated:
            cuts.append(("tras-acuse", send))
        for number, (phase, transport) in enumerate(cuts, 4 if repeated else 3):
            check.assertIsNone(step(phase, first, transport))
            with local.open_trial(folder) as project:
                check.assertEqual(inspect_attempt(base, project, first, recorded=True, ack_pending=True,
                                                  acknowledged=phase == "tras-acuse", queries=number,
                                                  original_receipt=original_receipt), expected)
        check.assertEqual(step("repetir-acuse", first, recover if repeated else send), expected)
    else:
        check.assertEqual(step("consultar", first, recover), expected)
    check.assertEqual(step("consultar", second, "rest"), {"reception": "pending"})
    # Tras el acuse no se consulta la otra hoja en su lugar ni se crea una entrada de canal.
    message = run(folder, "--hoja", first["question_id"], "--recuperar", str(base / "kit"), status=2)
    check.assertIn("un único intento", message)
    queries = 8 if repeated else (6 if interrupt else 3)
    with local.open_trial(folder) as project:
        check.assertEqual(inspect_attempt(base, project, first, recorded=True, acknowledged=True,
                                          queries=queries,
                                          original_receipt=original_receipt), expected)
        check.assertEqual(inspect_attempt(base, project, second, recorded=False, acknowledged=False, queries=2), untouched)
        records = list(timeline(project.pk).values())
        check.assertEqual(records[:len(before)], before)
        check.assertEqual([r["kind"] for r in records[len(before):]], ["channel.join"] * (queries + 2))
        check.assertEqual(coverage(project.pk), totals)
        check.assertEqual(list(UsageReport.objects.values()), reports)
        check.assertFalse(FounderEvent.objects.exists())
    pairs = queries + 4  # Dos envíos iniciales y dos consultas de la segunda hoja.
    check.assertEqual(len(processes), 2 * pairs)
    if repeated:
        print("1 consulta interrumpida · 2 cortes tras el acuse confirmado · 8 y 2 consultas · 1234 tokens")
    elif interrupt:
        print("2 cortes del acuse · 1 acuse denegado · 1 acuse repetido")
    print(f"{send} -> {recover} · {pairs} pares de procesos · 1 comprobante original · 1 pendiente · 0 reenvíos")


if __name__ == "__main__":
    if sys.argv[2:] == ["--ejemplo"]:
        base = Path(sys.argv[1])
        run(base / "sin ensayo", "--iniciar", "--cortar-cliente", status=2)
        check.assertFalse((base / "sin ensayo").exists())
        console_example(private(base / "texto"))
        console_example(private(base / "json"), as_json=True)
    elif len(sys.argv) == 2 or sys.argv[2:] in (["--medida"], ["--acuse"]):
        base = Path(sys.argv[1])
        exercise(base, measured="--medida" in sys.argv, interrupt="--acuse" in sys.argv)
        if "--acuse" in sys.argv:
            exercise(private(base / "con-medida"), measured=True, interrupt=True)
    elif len(sys.argv) == 7 and sys.argv[5] in ("norte", "sur"):
        with patch.object(local, "CONTEXT", sys.argv[6]):
            host_process(Path(sys.argv[1]), *sys.argv[2:6])
    else:
        host_process(Path(sys.argv[1]), *sys.argv[2:])
