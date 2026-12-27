"""La Horda · I32. Dos reinicios del proyecto de tarifas con una solicitud aún abierta."""
from collections import Counter
from dataclasses import asdict
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection
from django.test import override_settings

from kit import ensayo
from kit.nucleo import instalar
from kit.nucleo.envios import DeliveryRef, Outbox
from pruebas.evidencia_relevo_case import deliver_versions, tariff_leaf, tariff_packets
from pruebas.idioma_case import elements
from pruebas.paginacion_case import href, one
from pruebas.participacion_case import Participant
from pruebas.portal_case import check, reconnect, setup
from pruebas.recorrido_case import Journey
from pruebas.reinicio_arbol_case import check_reading
from pruebas.round_case import sample_admin


# Mismo día y periodo del fondo en las tres lecturas.
NOW = 3660


def attach_proof(key, event, admin):
    """La intervención privada ya bloquea P31 antes de la convocatoria pública."""
    from pruebas.revision_aportes_case import reserve
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline

    author = sample_admin()
    author.pk = 2
    call = ayuda.request_help(key, event, actor_id="Equipo", request_id="H997", category="datos",
                              attempts="Cotejar el registro de salas", need="¿Se incluye el lunes festivo?",
                              action="Revisar la excepción", responsible="Archivo",
                              high_impact_reason="Afecta a todos los turnos de diciembre.")
    scope = dict(expected=call.sequence, request_uid=str(call.pk))
    excerpts = ("Registro privado de diciembre.", "Hay dos turnos los lunes.")
    reply = ayuda.respond_private(key, "H997", **scope, user=author, token=str(uuid4()), response=" ".join(excerpts))
    seq = reply.sequence
    task = ayuda.requests(key)["H997"]["validations"][seq]
    for name, reason in (("Vera", "Coinciden los turnos."), ("Luz", "Faltan los festivos."),
                         ("Isa", "El calendario es general.")):
        ayuda.verify(key, "H997", response_sequence=seq, reason=reason, excerpts=excerpts, consumers=[],
                     accepted=name != "Luz", dispute=name == "Luz", **reserve(key, task, name))
    version = dict(response_sequence=seq, evidence_sequence=task.evidence_sequence)
    decision = ayuda.manage(key, "H997", **scope, **version, user=admin, action="intervene",
                            revision=ayuda.requests(key)["H997"]["revision"], reason="Consultar la excepción.",
                            missing_evidence="Calendario de festivos", evidence_owner="Archivo privado")
    fields = dict(**scope, **version, user=author, revision=decision.sequence, intervention_uid=str(decision.pk),
                  response_uid=str(reply.pk), reference="Anexo privado D", evidence="El festivo tiene un turno.")
    proof = ayuda.provide_evidence(key, "H997", **fields)
    before = list(timeline(key).values())
    check.assertEqual(ayuda.provide_evidence(key, "H997", **fields), proof)
    with check.assertRaisesRegex(PermissionDenied, "no resuelve"):
        ayuda.verify(key, "H997", **scope, user=admin, response_sequence=seq, response_uid=str(reply.pk),
                     accepted=True, consumers=[], reason="Recibido el anexo")
    check.assertEqual(list(timeline(key).values()), before)


def pending_intervention(graph):
    """Releer la respuesta, la objeción y el anexo sin tomar H04 como prueba del bloqueo."""
    from servidor.investigacion import asignacion_aportes as reviews, ayuda
    from servidor.investigacion.grafo import snapshot

    key = graph.project_id
    case = ayuda.requests(key, until=graph.cut)["H997"]
    (seq, proof), = case["proofs"].items()
    decision = case["followups"][seq]
    check.assertEqual((proof.data["intervention_id"], proof.data["response_id"]),
                      (str(decision.pk), str(case["responses"][seq].pk)))
    check.assertEqual(case["validations"][seq].evidence_sequence, proof.sequence)
    check.assertEqual([item.data["dispute"] for item in case["opinions"][seq]], [False, True, False])
    check.assertTrue(reviews.needs_person(case, seq))
    check.assertEqual((case["accepted"], case["reviews"], case["grants"]), (None, {}, []))
    check.assertFalse(ayuda.authorized_consumers(graph, case))
    for cut in (decision.sequence, proof.sequence, graph.cut):
        at = snapshot(key, until=cut)
        public, _ = ayuda.work_context(at)
        check.assertFalse(public["P31"]["ready"])
        check.assertTrue(public["P30"]["ready"])
        check.assertNotIn("H997", public["P31"]["requests"])
        if cut < graph.cut:
            check.assertEqual(ayuda.availability(key, graph=at)["P31"]["requests"], ["H997"])
    return dict(response=seq, decision=decision.sequence, proof=proof.sequence, version=proof.data["target_version"])


def block_calendar(key, event, admin):
    from servidor.agentes import mercado
    from servidor.investigacion import ayuda, estructura
    from servidor.investigacion.acciones import timeline

    opening = timeline(key, event_id=event).get(kind="round.reveal")
    choice = estructura.decide(
        key, event, actor_id="equipo", selected=opening.data["sequences"][0],
        scope="Turnos de la sede", closure_criteria=["Cotejar el calendario con la semana elegida."],
        dissent=[], assessment=dict(bounded=True, independent_check=True, little_gain=True),
        reason="Una semana permite contrastar la disponibilidad.")
    tasks = mercado.publish_trial_tasks(key, user=admin, cut=choice.sequence, reuse_published=True,
                                        work={event: mercado.LeafWork("cost", 10, 5000)})
    check.assertEqual(set(tasks), {"P30", "P31"})
    check.assertEqual(mercado.open_task_ids(key, event, now=NOW - 60), [tasks["P31"].data["task_id"]])
    attach_proof(key, event, admin)
    check.assertEqual(mercado.open_task_ids(key, event, now=NOW - 60), [])
    ayuda.request_help(key, event, actor_id="Equipo", request_id="H04", category="datos", public=True,
                       attempts="Revisar el horario publicado", need="Faltan los turnos del lunes.",
                       action="Aportar el calendario de la sede.", responsible="Coordinación")


def refresh_source(admin, person, source, lease):
    """La misma O05 vuelve a consultar la fuente aunque el corte no haya avanzado."""
    from servidor.administracion.fuentes import preview_follow_up, record_follow_up
    from servidor.investigacion.acciones import timeline

    uid = str(source.pk)
    scope = dict(user=admin, session_key=uuid4().hex, source=source)
    budget = dict(task_version=lease["task_version"], research_margin=2000, handoff_margin=1000)
    brief = person.host.brief(person.session, **budget)
    check.assertEqual(brief["status"], "reserved")
    check.assertIn(uid, brief["context"])
    check.assertIn("next_step", lease["handoff"])
    rows = timeline(person.host.project_id)
    cut = rows.last().sequence
    for revision, status, message in ((1, "unavailable", "Falta la tabla"), (2, "referred", "Tabla localizada")):
        draft = preview_follow_up(**scope, status=status, expected_revision=revision - 1, message=message)
        record_follow_up(**scope, ticket=draft["ticket"], private_reason="Comprobación del archivo")
        current = person.action("reserve_task", **person.spot)
        for field in ("reservation_id", "expires_at", "tracking_url"):
            check.assertEqual(current[field], lease[field])
        extract = current["handoff"]
        brief = person.host.brief(person.session, previous=brief["checkpoint"], **budget)
        check.assertEqual(brief["checkpoint"].cut, cut)
        check.assertEqual(rows.last().sequence, cut)
        check.assertNotIn("next_step", extract)
        if status == "unavailable":
            check.assertEqual(extract, dict(source_ids=[], pending=[]))
            check.assertIn("source_unavailable", brief["context"])
            check.assertNotIn(uid, brief["context"])
        else:
            check.assertEqual(extract["source_changes"], [uid])
            document, = (item for item in map(json.loads, brief["context"].splitlines())
                         if item.get("source_id") == uid)
            check.assertEqual((document["kind"], document["revision"]), ("source", revision))
    return extract


def prepare(folder):
    from servidor.agentes import fundadores
    from servidor.agentes.participacion import ConnectedTrial, FounderRun

    admin = sample_admin()
    key, events, task = tariff_leaf(admin)
    block_calendar(key, events["P31"], admin)
    event = events["P30"]
    source, packets, approved = tariff_packets(key, event)
    files = ensayo.artifacts()
    resources, trust = ensayo.publish(folder, files)
    profile = instalar.select_kit(json.loads(files[instalar.BASE + "catalogo.json"]), instalar.PROFILE)
    atlas, sol = [Participant(resources, trust, folder / "equipo", name) for name in ("Atlas", "Sol")]
    identities = {name: "sim-" + name for name in fundadores.PROFILES}
    identities["Atlas"] = atlas.agent_id
    price = dict(version="ensayo", input=2, cache=1, output=4)
    fundadores.connect(user=admin, identities=identities, daily_tokens=18000, period_start=0,
                       period_end=2 * fundadores.DAY, included_micros=100000, included_only=True,
                       rates={fundadores.PROFILES["Atlas"]: price}, reason="Tarifa ficticia", now=0)
    now = NOW - 60

    def clock():
        return now

    host = ConnectedTrial(key, event, clock=clock)
    run = FounderRun(task["task_id"], task["task_version"], task["role"], "slot_1",
                     "avance-atlas", 6000, 500, "Cotejar la fuente de la tarifa")
    lease = atlas.enter(host, "rest", clock, profile, run.task_id, run=run, known_task_version=run.task_version)
    check.assertIsNone(lease["handoff"])
    check.assertEqual(fundadores.summary(user=admin, now=now)["reserved_tokens"], 6500)
    atlas.save("avance-tabla", str(source.pk))
    fundadores.settle(key, session=atlas.session, run_id=run.run_id, input_tokens=240,
                      cache_tokens=10, output_tokens=50, now=now)
    atlas.close(300)
    now = NOW
    host = ConnectedTrial(key, event, clock=clock, approved_evidence=approved)
    lease = sol.enter(host, "mcp", clock, profile, run.task_id, known_task_version=run.task_version)
    check.assertEqual(lease["handoff"]["progress_id"], atlas.progress)
    current = refresh_source(admin, sol, source, lease)
    deliver_versions(folder, sol, current, task, packets, approved, now=now)


def receipts(folder, key, offer, deliveries):
    """Reconstruir cada cita con la confirmación de la bandeja, independiente del sobre."""
    from servidor.agentes.almacen_pendientes import DatabasePendingStore
    from servidor.agentes.relevo import review_tariff_delivery
    from servidor.conocimiento.evidence import read_evidence

    box = Outbox(folder / "envios.sqlite")
    store = DatabasePendingStore()
    event = offer["event_id"]
    # Repetir la inspección al mismo corte en los tres procesos.
    as_of = "2030-06-05T19:00:00Z"
    previous = None
    versions = []
    for number, row in enumerate(deliveries, 1):
        body = row.data["input"]
        attempt = DeliveryRef.from_delivery(row.actor_id, body)
        check.assertEqual(row.event_id, event)
        for field in ("task_id", "task_version", "target_version", "question_id"):
            check.assertEqual(body[field], offer[field])
        check.assertEqual((body["contribution_version"], body.get("supersedes")),
                          (f"a{number}", "a1" if number == 2 else None))
        binding = store.lookup(event, attempt.scope, attempt.delivery_id)
        saved = box.local_receipt(scope=attempt.scope, session_id=attempt.session_id,
                                  delivery_id=attempt.delivery_id)
        check.assertEqual(binding.ref, attempt)
        check.assertEqual(binding.acknowledged_receipt_id, saved["receipt_id"])
        check.assertEqual((saved["receipt_id"], saved["delivery_sha256"], saved["received_at"]),
                          (row.data["receipt_id"], attempt.delivery_sha256, row.data["received_at"]))
        target = dict(project_id=key, event_id=event, question_id="P30", version=number,
                      contribution_id="tarifas", previous_sha256=previous)
        raw = read_evidence(folder / "evidencias", artifact_id="paquete-tarifas", version=number)
        confirmed = saved["evidence_ref"]["manifest_sha256"]
        review = review_tariff_delivery(raw, pending_store=store, attempt=attempt, receipt_id=saved["receipt_id"],
                                        expected_target=target, confirmed_sha256=confirmed,
                                        as_of=as_of)
        receipt = review["receipt"]
        check.assertEqual((receipt.manifest_sha256, receipt.pending), (confirmed, ()))
        item, = receipt.rows
        check.assertEqual((item.version, item.integrity, item.observed_sha256),
                          ("4", "match", saved["evidence_ref"]["sha256"]))
        check.assertEqual((item.last_attempt_at, item.last_match_at), (as_of, as_of))
        claim, = review["claims"]
        check.assertEqual((claim["value"], claim["estado"], claim["obtenido"], review["pending_claims"]),
                          ("60", "respaldada", "60", []) if number == 1 else ("61", "discrepante", "60", ["c1"]))
        versions.append(dict(saved=saved, target=target, packet=receipt.packet_sha256, row=asdict(item), claim=claim,
                             reservation=body["reservation_id"], run=body["run_id"]))
        previous = confirmed
    first, second = versions
    check.assertEqual(first["saved"]["evidence_ref"]["sha256"], second["saved"]["evidence_ref"]["sha256"])
    return versions


def balances(key, event, other, versions):
    from servidor.agentes import consumo, fundadores
    from servidor.agentes.models import FounderEvent, UsageReport

    check.assertEqual(list(FounderEvent.objects.order_by("sequence").values_list("kind", flat=True)),
                      ["connect", "start", "settle"])
    fund = fundadores.summary(user=sample_admin(), now=NOW)
    # 240 entradas a 2, 10 en caché a 1 y 50 salidas a 4 microcréditos.
    check.assertEqual((fund["confirmed_tokens"], fund["spent_micros"]), (300, 690))
    check.assertEqual((fund["available_tokens"], fund["available_micros"]), (17700, 99310))
    check.assertEqual((fund["reserved_tokens"], fund["reserved_micros"], fund["active_sessions"]), (0, 0, 0))
    report = UsageReport.objects.select_related("reservation").get()
    check.assertEqual((report.reservation.event_id, report.run_id, report.tokens), (event, "calculo-01", 120))
    for version in versions:
        check.assertEqual((version["saved"]["agent_id"], version["reservation"], version["run"]),
                          (report.agent_id, report.reservation.data["reservation_id"], report.run_id))
    check.assertEqual(consumo.totals(key, event_id=other)["runs"], 0)
    check.assertEqual(consumo.totals(key), consumo.totals(key, event_id=event))
    coverage = consumo.coverage(key, now=NOW)
    for group, measured in (("founders", 300), ("volunteers", 120)):
        counts = coverage[group]
        check.assertEqual((counts["measured"], counts["runs"], counts["reconciled_runs"]), (measured, 1, 1))
    check.assertEqual(coverage["unreported_reservations"], 0)
    return dict(fund=fund, coverage=coverage, reservation=report.reservation_id, revision=report.revision)


# Abrir el formulario H04 inicia una sesión de visitante. Mantenerla solo
# en la memoria de este proceso permite abrir el proyecto en modo de solo lectura.
@override_settings(SESSION_ENGINE="django.contrib.sessions.backends.cache")
def public_pages(key, other, links, versions, lang):
    journey = Journey(lang)
    alert = f"/p/{key}/?pregunta=P31#solicitud-H04"
    blocked, branch = journey.follow("/", one(journey.pages["/"], "a", href=alert), "solicitud-H04")
    card = one(branch, id="solicitud-H04")
    check.assertFalse(any(elements(branch, id="relevo")))
    support = one(card, "a", **{"class": "button"})
    check.assertEqual(href(support), f"/p/{key}/ayuda/H04/{other}/")
    form_path, form = journey.follow(blocked, support)
    journey.follow(form_path, one(form, "a", href=alert), "solicitud-H04")
    path, active = journey.follow(blocked, one(branch, "a", href="?vista=arbol&pregunta=P30#ficha"), "ficha")
    source_id = versions[0]["saved"]["evidence_ref"]["source_id"]
    source_path, source = journey.follow(path, one(active, "a", href=f"/fuentes/{source_id}/"))
    check.assertIn("tarifas.csv", source)
    back = f"/p/{key}/?pregunta=P30#ficha"
    journey.follow(source_path, one(source, "a", href=back), "ficha")
    chain = one(active, id="relevo")
    follows = list(elements(chain, "a"))
    check.assertEqual([href(link) for link in follows if href(link) != "#ficha"],
                      [link + "#entregas" for link in links])
    for link in links:
        tracking, page = journey.follow(path, one(chain, "a", href=link + "#entregas"), "entregas")
        journey.follow(tracking, one(page, "a", href=back), "ficha")
        items = one(page, id="entregas")
        check.assertEqual(len(list(elements(items, "li"))), len(versions))
        for version in versions:
            saved = version["saved"]
            anchor = "comprobante-" + saved["receipt_id"]
            entry = one(items, "li", id=anchor)
            check.assertIn("tarifas · " + saved["contribution_version"], entry)
            check.assertIn(saved["target_version"], entry)
            one(entry, "time", datetime=saved["received_at"])
            journey.follow(tracking, one(entry, "a", href="#" + anchor), anchor)
            check.assertNotIn(saved["evidence_ref"]["manifest_sha256"], str(page))
    return {url: [href(node) for node in elements(doc, "a")] for url, doc in journey.pages.items()}


def snapshot(folder):
    from servidor.administracion.models import Project
    from servidor.administracion.observatorio import observe
    from servidor.agentes import mercado, relevo
    from servidor.agentes.models import DeliveryBinding
    from servidor.conocimiento.models import Evidence
    from servidor.investigacion import ayuda, grafo
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery, Task

    project = Project.objects.get()
    key = project.pk
    graph = grafo.snapshot(key)
    check.assertEqual(graph.children[graph.root], ["P30", "P31"])
    event, other = (graph.nodes[q]["event_id"] for q in ("P30", "P31"))
    ready = ayuda.availability(key, graph=graph)
    check.assertEqual((ready["P31"]["ready"], ready["P31"]["requests"]), (False, ["H04", "H997"]))
    intervention = pending_intervention(graph)
    check.assertEqual(list(mercado.trial_leaves(key, until=graph.cut, graph=graph)), ["P30"])
    occupancy = mercado.occupancy(key, until=graph.cut, graph=graph, now=NOW)
    check.assertEqual(occupancy, ({"participants": 0, "founders": 0}, []))
    rows = timeline(key)
    records = list(rows.values_list("sequence", "uid", "event_id", "kind"))
    counts = Counter(kind for _, _, _, kind in records)
    for kind, n in (("help.request", 2), ("help.evidence", 1), ("help.opinion", 3), ("help.review", 0),
                    ("market.publish", 2), ("market.reserve", 2), ("market.release", 2),
                    ("channel.join", 2), ("handoff.progress", 2), ("handoff.delivery", 2),
                    ("usage.founder", 2), ("usage.received", 1)):
        check.assertEqual(counts[kind], n, kind)
    offers = {r.data["question_id"]: r.data for r in rows.filter(kind="market.publish")}
    for code, opened in (("P30", True), ("P31", False)):
        offer = offers[code]
        node = graph.nodes[code]
        check.assertEqual((offer["event_id"], offer["task_version"], offer["target_version"]),
                          (node["event_id"], "t1", f"V{node['version']}"))
        check.assertEqual(mercado.open_task_ids(key, node["event_id"], now=NOW),
                          [offer["task_id"]] if opened else [])
    check.assertEqual((DeliveryBinding.objects.count(), Delivery.objects.count(),
                       Task.objects.count(), Evidence.objects.count()), (2, 2, 2, 2))
    versions = receipts(folder, key, offers["P30"], rows.filter(kind="handoff.delivery"))
    tasks = list(Task.objects.order_by("receipt_id").values_list("receipt_id", "pk"))
    check.assertCountEqual([str(uid) for uid, _ in tasks], [v["saved"]["receipt_id"] for v in versions])
    credits = relevo.public_leaf_handoffs(key, [event, other], until=graph.cut)
    check.assertEqual(list(credits), [event])
    check.assertEqual([(p["label"], p["saved"], p["continued"]) for p in credits[event]],
                      [("Atlas", True, False), ("Sol", False, True)])
    links = [person["tracking_url"] for person in credits[event]]
    check.assertEqual(len(set(links)), 2)
    for name, link in zip(("atlas", "sol"), links, strict=True):
        local = folder / "equipo" / "agentes" / name / "recibos"
        saved_link, = local.glob("*.txt")
        check.assertEqual(saved_link.read_text().strip(), link)
    pages = {lang: public_pages(key, other, links, versions, lang) for lang in ("es", "en")}
    check.assertEqual(pages["es"], pages["en"])
    amounts = balances(key, event, other, versions)
    reading = observe(key, cut=graph.cut)
    steps = {s["question_id"]: s for s in reading["steps"]}
    check.assertEqual(steps["P30"]["public_participants"], ["Atlas", "Sol"])
    check.assertEqual(steps["P30"]["action"], "await_reservation")
    activity = steps["P30"]["activity"]
    check.assertEqual((activity["advances"], activity["deliveries"]), (2, 2))
    check.assertIn(steps["P31"]["action"], ("review_request", "complete_requirements"))
    check.assertNotIn("H997", str(reading))
    check.assertNotIn("H04", str(reading))
    check.assertEqual([reading["coverage"][group]["measured"] for group in ("founders", "volunteers")],
                      [300, 120])
    check.assertEqual(rows.last().sequence, graph.cut)
    return dict(project=key, cut=graph.cut, nodes=graph.nodes, ready=ready, records=records, counts=counts,
                offers=offers, tasks=tasks, credits=credits, pages=pages, observation=reading,
                versions=versions, balances=amounts, intervention=intervention)


def exercise(folder):
    """Cada proceso termina antes de abrir el siguiente. Solo se comparte el almacén temporal."""
    print("La Horda · 1 proyecto · 2 reinicios · ES/EN")
    print("Lectura     Eventos  Enlaces/idioma  Recibos  Saldo tokens  Microcréditos")
    for index, mode in enumerate(("--crear", "--leer", "--leer")):
        result = subprocess.run(
            [sys.executable, "-B", "-W", "error", "-m", "pruebas.reinicio_proyecto_case", mode, str(folder)],
            env={"PATH": os.defpath, "TMPDIR": str(folder)}, capture_output=True, text=True, timeout=30)
        check.assertEqual(result.returncode, 0, result.stderr)
        actual = json.loads(result.stdout)
        if index == 0:
            original = actual
        else:
            check_reading(original, actual, f"Reinicio {index}")
        label = f"Reinicio {index}" if index else "Inicial"
        links = sum(map(len, actual["pages"]["es"].values()))
        fund = actual["balances"]["fund"]
        print(f"{label:<10} {len(actual['records']):>8} {links:>15} {len(actual['versions']):>8} "
              f"{fund['available_tokens']:>13} {fund['available_micros']:>14}")
    print("P31 bloqueada por H04 y H997 · P30 con relevo de Atlas a Sol")
    print("H997 · un anexo · intervención pendiente · sin usos autorizados")
    print("2 seguimientos · 2 comprobantes · a1 respaldada · a2 discrepante")
    print("300 tokens propios · 120 externos · sin reservas activas")


if __name__ == "__main__":
    if sys.argv[1:2] in (["--crear"], ["--leer"]):
        root = Path(sys.argv[2])
        if sys.argv[1] == "--crear":
            setup(root)
            prepare(root)
        else:
            reconnect(root, read_only=True)
        print(json.dumps(snapshot(root), cls=DjangoJSONEncoder))
        connection.close()
    else:
        with TemporaryDirectory(dir=sys.argv[1] if len(sys.argv) > 1 else None) as directory:
            exercise(Path(directory))
