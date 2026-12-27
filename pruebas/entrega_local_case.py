"""I12. Pérdida de la respuesta de O09, consumo y autoría en el ensayo de las salas."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
from unittest.mock import patch

from django.core.exceptions import PermissionDenied
from django.db import connection

from kit.nucleo.envios import Outbox, delivery_digest
from pruebas import intercambio, recorrido_local as local
from pruebas.portal_case import check, client
from pruebas.recorrido_local_case import fingerprint, run
from pruebas.reserva_local_case import check_link, client_library


def exchange(folder, kit, leaf, transport):
    """Observar ambos lados del corte, sin sustituir el adaptador ni el servicio."""
    from servidor.agentes.models import DeliveryBinding, UsageReport
    from servidor.agentes.participacion import ConnectedTrial

    steps, reports, answers = [], [], []
    call, record = intercambio.call, ConnectedTrial.report_delivery_usage

    def observe(root, trust, route, op, envelope, dispatch, **options):
        check.assertEqual(route, transport)
        steps.append(op)
        if op == "submit_delivery":
            check.assertTrue(options["disconnect_after_request"])
            try:
                return call(root, trust, route, op, envelope, dispatch, **options)
            except ConnectionAbortedError:
                check.assertFalse(connection.in_atomic_block)
                connection.close()
                binding = DeliveryBinding.objects.get(pk=envelope["input"]["delivery_id"])
                check.assertIsNotNone(binding.receipt_id)
                check.assertFalse(binding.acknowledged)
                check.assertFalse(UsageReport.objects.filter(run_id=envelope["input"]["run_id"]).exists())
                steps.append("corte")
                raise
        reply = call(root, trust, route, op, envelope, dispatch, **options)
        if op == "get_outcome":
            answers.append(reply["result"])
        return reply

    def report(host, session, uid, counters, *, proof):
        steps.append("informe")
        reports.append((session.agent_id, session.session_id, uid, counters))
        delta = record(host, session, uid, counters, proof=proof)
        check.assertEqual(delta, 1234 if len(reports) == 1 else 0)
        # Cada reintento legítimo firma un reto nuevo.
        with check.assertRaises(PermissionDenied):
            record(host, session, uid, counters, proof=proof)
        check.assertEqual(host.public_credit(uid)["agent_id"], session.agent_id)
        return delta

    options = ["recorrido_local", str(folder), "--hoja", leaf["question_id"], "--reservar", str(kit),
               "--transporte", transport, "--entregar", "--json"]
    output = StringIO()
    with (patch.object(sys, "argv", options), redirect_stdout(output),
          patch.object(intercambio, "call", observe),
          patch.object(ConnectedTrial, "report_delivery_usage", report)):
        check.assertEqual(local.main(), 0)
    check.assertEqual(steps, ["explore", "open_session", "select_task", "reserve_task", "save_progress",
                              "submit_delivery", "corte", "informe", "get_outcome", "informe",
                              "release_task", "close_session"])
    check.assertEqual(len(reports), 2)
    check.assertEqual(reports[0], reports[1])
    answer, = answers
    summary = json.loads(output.getvalue())
    check.assertEqual((summary["status"], summary["reservation"], summary["reception"], summary["deliveries"]),
                      ("closed", "released", "recorded", 1))
    check.assertEqual(summary["transport"], "mcp-stdio" if transport == "mcp" else "rest-django")
    check.assertEqual(output.getvalue().count("/seguimiento/"), 1)
    return summary, answer, reports[0]


def persisted(project, kit, leaf, summary, answer, report):
    from servidor.agentes import consumo, relevo
    from servidor.agentes.models import DeliveryBinding, FounderEvent, UsageReport
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery, Task

    agent, sid, uid, counters = report
    link = summary["tracking_url"]
    event = leaf["event_id"]
    check.assertEqual(check_link(project, leaf, link, confirmed=1234, source=counters["source"]), agent)
    rows = timeline(project.pk, event_id=event)
    joined = rows.get(kind="channel.join")
    lease = rows.get(kind="market.reserve")
    entry = rows.get(kind="handoff.delivery")
    original = entry.data["input"]
    check.assertEqual((entry.actor_id, entry.data["join_sequence"]), (agent, joined.sequence))
    check.assertEqual((original["delivery_id"], original["session_id"], original["reservation_id"]),
                      (uid, sid, lease.data["reservation_id"]))
    usage = UsageReport.objects.get(reservation=lease)
    check.assertEqual((usage.agent_id, usage.run_id, usage.tokens, usage.revision, usage.final),
                      (agent, original["run_id"], 1234, 1, True))
    check.assertEqual(counters["run_id"], usage.run_id)
    check.assertEqual(rows.get(kind="usage.received").data["report"], usage.pk)
    check.assertEqual(consumo.totals(project.pk, event_id=event),
                      dict(runs=1, measured=1234, estimated=0, unknown_runs=0, pending_runs=0))
    check.assertFalse(FounderEvent.objects.exists())
    check.assertFalse(rows.filter(kind__in=("usage.founder", "study.decision")).exists())

    receipt = Delivery.objects.get(event_id=event)
    check.assertEqual((receipt.agent_id, receipt.delivery_id, receipt.tokens), (agent, uid, None))
    task = Task.objects.get(receipt__event_id=event)
    check.assertEqual(task.receipt_id, receipt.pk)
    binding = DeliveryBinding.objects.get(event_id=event)
    check.assertTrue(binding.acknowledged)
    check.assertEqual((binding.receipt_id, binding.delivery_sha256), (receipt.pk, delivery_digest(original)))
    check.assertEqual(answer["receipt_id"], str(receipt.pk))
    check.assertEqual(answer["credit"], joined.data["author"])
    check.assertEqual(answer["tracking_url"], link)
    box = Outbox(kit / "entregas" / f"{uid}.sqlite")
    check.assertFalse(box.pending(agent_id=agent, session_id=sid))
    stored = box.deliver(agent_id=agent, session_id=sid, delivery_id=uid, authorized=lambda op: False,
                         dispatch=lambda *_: check.fail("La bandeja ya tenía el comprobante"))
    original_receipt = relevo._receipt(entry)
    check.assertEqual(stored, {k: v for k, v in original_receipt.items() if k != "tracking_url"})
    check.assertEqual({k: answer[k] for k in original_receipt}, original_receipt)

    public, = relevo.public_deliveries(project.pk, joined.pk)
    check.assertTrue(public["own"])
    check.assertEqual((public["author"], public["previous"], public["ordinal"]), (answer["credit"], [], 1))
    check.assertEqual(public["receipt_id"], answer["receipt_id"])
    for lang in ("es", "en"):
        page = client().get(link, HTTP_ACCEPT_LANGUAGE=lang).content.decode()
        check.assertIn(public["receipt_id"], page)
        for private in (sid, uid, original["run_id"], binding.delivery_sha256, original["text"]):
            check.assertNotIn(private, page)
            check.assertNotIn(private, json.dumps(summary))
    return dict(timeline=list(rows.values()), delivery=vars_for_snapshot(receipt),
                usage=vars_for_snapshot(usage), binding=vars_for_snapshot(binding),
                task=vars_for_snapshot(task), public=public, local=stored, local_file=fingerprint(box.path))


def vars_for_snapshot(record):
    """Guardar los valores persistidos sin incluir el estado de conexión de Django."""
    return {field.attname: getattr(record, field.attname) for field in record._meta.concrete_fields}


def read_tracking(folder, leaf, link):
    history = fingerprint(folder / "history.db")
    public = run(folder, "--seguimiento", link, "--json")
    check.assertEqual(fingerprint(folder / "history.db"), history)
    check.assertEqual((public["tracking_url"], public["project_id"], public["question_id"], public["version"]),
                      (link, leaf["project_id"], leaf["question_id"], leaf["version"]))
    check.assertEqual((public["access"], public["deliveries"]), ("read_only", 1))
    return public


def exercise(base):
    folder, kit = base / "salas", base / "kit"
    view = run(folder, "--iniciar", "--json")
    before = fingerprint(folder / "history.db")
    run(folder, "--entregar", "--hoja", "P2", status=2)
    check.assertEqual(fingerprint(folder / "history.db"), before)
    with local.open_trial(folder):
        from pruebas import reserva_local
        from servidor.agentes.consumo import coverage
    library = client_library(base / "cliente-aislado")
    agents, runs = set(), set()
    tracking = []
    for index, (leaf, transport) in enumerate(zip(view["leaves"], ("mcp", "rest"), strict=True), 1):
        with patch.object(reserva_local, "ROOT", library):
            summary, answer, report = exchange(folder, kit, leaf, transport)
        agents.add(report[0])
        runs.add(report[-1]["run_id"])
        with local.open_trial(folder) as project:
            saved = persisted(project, kit, leaf, summary, answer, report)
            tracking.append((leaf, summary, answer, report, saved))
            counts = coverage(project.pk)
            check.assertEqual((counts["volunteers"]["runs"], counts["volunteers"]["measured"]),
                              (index, 1234 * index))
            check.assertEqual((counts["founders"]["runs"], counts["founder_reserved_tokens"],
                               counts["unreported_reservations"]), (0, 0, 0))
        if index == 1:
            first_reading = read_tracking(folder, leaf, summary["tracking_url"])
        print(summary["transport"], "· 1 corte · 2 informes · 1 ejecución · 1 aporte · 1 atribución")
    check.assertEqual((len(agents), len(runs)), (1, 2))

    # Reabrir las dos hojas en orden de entrega, empezando por el enlace anterior a REST.
    check.assertNotEqual(tracking[0][1]["tracking_url"], tracking[1][1]["tracking_url"])
    history = fingerprint(folder / "history.db")
    for index, (leaf, summary, answer, report, saved) in enumerate(tracking):
        public = read_tracking(folder, leaf, summary["tracking_url"])
        if index == 0:
            check.assertEqual(public, first_reading)
        with local.open_trial(folder) as project:
            check.assertEqual(persisted(project, kit, leaf, summary, answer, report), saved)
    check.assertEqual(fingerprint(folder / "history.db"), history)


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
