"""T026. Reloj, tarifas, saldo e identidades ficticios. Ningún cliente de inferencia."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
from pathlib import Path
import subprocess
import sys
from threading import Barrier
from unittest.mock import patch

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, connection, transaction

from pruebas.portal_case import administrator, check, client, reconnect, setup
from pruebas.round_case import sample_admin


def check_exhausted_period():
    """Otro proceso reconstruye la autorización sin recibir el saldo del anterior."""
    from servidor.agentes import fundadores
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.mercado import Session
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    events = FounderEvent.objects.order_by("sequence")
    now = events.last().data["at"]
    period = events.filter(kind="connect").last().data
    paid = events.filter(kind="start", data__period_start=period["period_start"],
                         data__reserved_micros__gt=0).last().data
    key = paid["project_id"]
    session = Session(paid["agent_id"], paid["session_id"], frozenset({"cost"}), 60, 900)
    before = events.count(), timeline(key).count()
    with patch.object(fundadores, "CREDIT_CAP", 1000 * fundadores.MICRO):
        view = fundadores.summary(user=sample_admin(), now=now)
        check.assertEqual(view["available_micros"], 0)
        check.assertEqual((view["status"], view["credit_zero_reason"]), ("exhausted", "spent"))
        check.assertEqual((view["max_credits"], view["credit_ceiling_micros"]), (140, view["spent_micros"]))
        check.assertEqual((view["daily_founder_tokens"], view["pending_runs"]), (230, 1))
        check.assertGreater(view["available_tokens"], 2)
        with check.assertRaises(Rejected) as denied:
            fundadores.start(key, session=session, task_id="tarea", task_version="t1", role="check",
                             slot_id="slot_1", run_id="tras-reinicio", maximum_tokens=1, margin=1,
                             reason="Comprobar el periodo agotado.", now=now)
        check.assertEqual(denied.exception.error["code"], "credit_limit")
        check.assertEqual((events.count(), timeline(key).count()), before)
        check.assertEqual(fundadores.summary(user=sample_admin(), now=now), view)

        # En ambos reinicios solo el otro proyecto conserva una ejecución sin medir.
        pending = events.get(kind="start", data__period_start=period["period_start"],
                             data__reserved_micros=0).data
        check.assertNotEqual(pending["project_id"], key)
        check.assertEqual((view["reserved_tokens"], view["reserved_micros"]), (pending["reserved_tokens"], 0))
        other = replace(session, agent_id=pending["agent_id"], session_id=pending["session_id"])
        check.assertEqual(fundadores.require_pending_run(
            pending["project_id"], other, run_id=pending["run_id"],
            reservation_id=pending["reservation_id"], now=now), period["period_end"])
        with check.assertRaises(PermissionDenied):
            fundadores.require_pending_run(key, session, run_id=paid["run_id"],
                                           reservation_id=paid["reservation_id"], now=now)

        # Repetir la medición ya liquidada conserva el único cargo de su periodo.
        receipt = events.get(kind="settle", data__run_id=paid["run_id"]).data
        check.assertEqual(receipt["period_start"], period["period_start"])
        counts = {f"{name}_tokens": value for name, value in receipt["counts"].items()}
        check.assertIs(fundadores.settle(key, session=session, run_id=paid["run_id"], now=now, **counts), False)
        with check.assertRaisesRegex(ValueError, "otros datos"):
            fundadores.settle(key, session=session, run_id=paid["run_id"], now=now,
                              **dict(counts, output_tokens=counts["output_tokens"] + 1))
        check.assertEqual((events.count(), timeline(key).count()), before)
        check.assertEqual(fundadores.summary(user=sample_admin(), now=now), view)


def restart():
    directory = Path(connection.settings_dict["NAME"]).parent
    connection.close()
    subprocess.run([sys.executable, "-B", "-W", "error", "-m", "pruebas.fundadores_case",
                    str(directory), "--reabrir"], check=True, timeout=15,
                   env={"PATH": os.defpath, "TMPDIR": str(directory)})


def planning_limits():
    """La consulta anticipa el rechazo de una sesión nueva sin reservar el máximo."""
    from hashlib import sha256
    from servidor import portal
    from servidor.administracion.proyectos import activate
    from servidor.agentes import catalogo, fundadores, mercado, planificacion
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderEvent, UsageReport
    from servidor.investigacion.acciones import timeline

    browser, admin = administrator()
    project = activate(user=admin, question="¿Cuánto mide la sombra al mediodía?")
    pid, eid = project.pk, project.root_id
    ids = {name: sha256(name.encode()).hexdigest() for name in fundadores.PROFILES}
    work = dict(estimated_tokens=9, margin=1)
    for actor in ids.values():
        check.assertEqual(fundadores.planning_block(actor, now=0, **work), "fund_not_configured")
    check.assertFalse(FounderEvent.objects.exists())
    rates = {model: dict(version="local", input=1, cache=1, output=1) for model in fundadores.PROFILES.values()}
    settings = dict(user=admin, identities=ids, daily_tokens=900, individual={ids["Iris"]: 9},
                    included_only=True, rates=rates, reason="Comparar disponibilidad y reserva")
    fundadores.connect(**settings, now=1, period_start=1, period_end=300, included_micros=0)
    check.assertEqual(timeline(pid).count(), 1)
    check.assertEqual(planificacion.assignment(pid, eid, ids["Atlas"], now=1),
                      dict(status="authorization_required"))
    task = planificacion.enable(pid, eid, user=admin, estimated_minutes=5, now=2, **work)
    check.assertEqual(task["status"], "open")

    def counts():
        return timeline(pid).count(), FounderEvent.objects.count(), UsageReport.objects.count()

    def consult(actor, instant):
        before = counts()
        view = planificacion.assignment(pid, eid, actor, now=instant)
        check.assertEqual(counts(), before)
        return view

    def compare(actor, instant, reason):
        before = counts()
        check.assertEqual(consult(actor, instant), dict(status=reason))
        session = mercado.Session(actor, "ses-" + actor, frozenset({"planning"}), 60, 10)
        with check.assertRaisesRegex(Rejected, reason):
            fundadores.start(pid, session=session, task_id=task["task_id"], task_version=task["task_version"],
                             role="round_proposal", slot_id="slot_1", run_id=actor, maximum_tokens=9, margin=1,
                             reason="Consultar de nuevo", now=instant)
        check.assertEqual(counts(), before)

    with check.assertRaises(PermissionDenied):
        planificacion.assignment(pid, eid, "otra", now=2)
    for name, actor in ids.items():
        compare(actor, 2, "token_limit" if name == "Iris" else "credit_limit")
        compare(actor, 300, "fund_not_configured")
    # El saldo cubre nueve tokens de pago, pero falta el margen. En el
    # mismo periodo un modelo gratuito sí puede recibir la convocatoria.
    mixed = dict(rates)
    mixed[fundadores.PROFILES["Vega"]] = dict(version="local", input=0, cache=0, output=0)
    fundadores.connect(**dict(settings, rates=mixed), now=300, period_start=300, period_end=600,
                       included_micros=9)
    compare(ids["Atlas"], 300, "credit_limit")
    check.assertEqual(consult(ids["Vega"], 300)["status"], "open")
    compare(ids["Vega"], 600, "fund_not_configured")
    # Cambiar el modelo de Atlas entre periodos, con el proceso ya iniciado.
    template = catalogo.effective_settings()
    atlas = next(p for p in template["founders"]["profiles"] if p["name"] == "Atlas")
    model = "atlas-local-v2"
    updated = rates.copy()
    updated[model] = dict(updated.pop(atlas["initial_model"]), version="local-2", input=2, output=3)
    atlas["initial_model"] = model
    renewal = dict(settings, rates=updated, period_start=600, period_end=900, included_micros=80)
    with patch.object(catalogo, "effective_settings", return_value=template):
        check.assertTrue(fundadores.connect(**renewal, now=600))
        check.assertFalse(fundadores.connect(**renewal, now=600))
    connection.close()
    past, current = list(FounderEvent.objects.filter(kind="connect").order_by("sequence"))[-2:]
    check.assertEqual(past.data["models"]["Atlas"], fundadores.PROFILES["Atlas"])
    check.assertEqual(current.data["models"]["Atlas"], model)
    check.assertEqual(current.data["identities"], past.data["identities"])
    check.assertEqual(current.data["rates"], updated)
    with check.assertRaises(ValueError):
        fundadores.connect(**dict(renewal, rates=rates), now=600)
    compare(ids["Iris"], 600, "token_limit")
    for name in ("Atlas", "Nara"):
        actor = ids[name]
        check.assertEqual(consult(actor, 601)["status"], "open")
        session = mercado.Session(actor, "ses-" + actor, frozenset({"planning"}), 60, 10)
        offer = mercado.select_task(pid, session=session, task_id=task["task_id"], event_id=eid, now=601)
        fundadores.start(pid, session=session, task_id=task["task_id"], task_version=task["task_version"],
                         role="round_proposal", slot_id=offer["slot_ids"][0], run_id=actor, maximum_tokens=9,
                         margin=1, reason="Ensayo local sin inferencia", now=601)
    with patch.dict(fundadores.SETTINGS["founders"], max_concurrent_sessions=5):
        compare(ids["Vega"], 602, "session_limit")
        check.assertEqual(fundadores.summary(user=admin, now=602)["max_sessions"], 2)
    saved = FounderEvent.objects.get(kind="start", actor_id=ids["Atlas"]).data
    check.assertEqual((saved["model"], saved["price"]), (model, updated[model]))
    holder = mercado.Session(ids["Atlas"], saved["session_id"], frozenset({"planning"}), 60, 10)
    check.assertEqual((saved["period_start"], saved["reserved_micros"]), (600, 30))
    pending = dict(run_id=saved["run_id"], reservation_id=saved["reservation_id"])
    # Una liberación directa de O05 tampoco deja permiso para depositar.
    nara = FounderEvent.objects.get(kind="start", actor_id=ids["Nara"]).data
    active = dict(run_id=nara["run_id"], reservation_id=nara["reservation_id"])
    peer = replace(holder, agent_id=nara["agent_id"], session_id=nara["session_id"])
    check.assertEqual(fundadores.require_pending_run(pid, peer, **active, now=602), 900)
    mercado.release_task(pid, session=peer, reservation_id=active["reservation_id"],
                         reason="Interrumpir el turno de Nara", now=603)
    before = counts()
    with check.assertRaises(PermissionDenied):
        fundadores.require_pending_run(pid, peer, **active, now=603)
    check.assertEqual(fundadores.require_pending_run(pid, holder, **pending, now=899), 900)
    check.assertEqual(counts(), before)
    check.assertEqual(fundadores.summary(user=admin, now=899)["reserved_tokens"], 20)
    # El panel debe construir sus tarifas manuales con la plantilla vigente.
    atlas["initial_model"] = "atlas-local-v3"
    policy = dict(identities=ids, daily_tokens=900, period_start=900, period_end=1200)
    with (patch.object(catalogo, "effective_settings", return_value=template),
          patch.object(fundadores, "time", return_value=900)):
        for created in (True, False):
            response = browser.post(f"/gestion/p/{pid}/", dict(action="connect_founders", data=policy),
                                    content_type="application/json",
                                    HTTP_X_CSRFTOKEN=browser.cookies[portal.CSRF_COOKIE_NAME].value)
            check.assertEqual(response.status_code, 200)
            check.assertEqual(response.json(), {"connected": created})
    manual = FounderEvent.objects.latest("sequence").data
    check.assertEqual(manual["models"]["Atlas"], "atlas-local-v3")
    check.assertEqual(manual["rates"]["atlas-local-v3"], dict(version="manual", input=0, cache=0, output=0))
    balance = fundadores.summary(user=admin, now=900)
    check.assertEqual((balance["reserved_tokens"], balance["pending_runs"]), (20, 2))
    check.assertFalse(balance["inference_authorized"])

    # El relevo no prolonga el permiso de depósito. La medición pendiente
    # sigue perteneciendo al titular, tarifa y periodo de la reserva original.
    connection.close()
    check.assertEqual(manual["identities"], ids)
    with check.assertRaises(PermissionDenied):
        fundadores.require_pending_run(pid, holder, **pending, now=900)
    usage = dict(session=holder, run_id=saved["run_id"], input_tokens=2, cache_tokens=1, output_tokens=4)
    check.assertTrue(fundadores.settle(pid, **usage, now=901))
    connection.close()
    check.assertFalse(fundadores.settle(pid, **usage, now=902))
    receipt = FounderEvent.objects.get(kind="settle", data__run_id=saved["run_id"])
    check.assertEqual((receipt.actor_id, receipt.data["reservation_id"]), (ids["Atlas"], saved["reservation_id"]))
    check.assertEqual((receipt.data["period_start"], receipt.data["micros"]), (600, 17))
    check.assertEqual(FounderEvent.objects.get(kind="start", actor_id=holder.agent_id).data, saved)
    balance = fundadores.summary(user=admin, now=902)
    check.assertEqual((balance["spent_micros"], balance["confirmed_tokens"],
                       balance["reserved_tokens"], balance["pending_runs"]), (0, 7, 10, 1))

    # Al siguiente periodo falta la tarifa del sustituto. No se puede
    # heredar la tarifa manual ni reutilizar el precio de la reserva anterior.
    missing = {name: rate for name, rate in updated.items() if name != model}
    with patch.object(catalogo, "effective_settings", return_value=template):
        fundadores.connect(**dict(settings, rates=missing), period_start=1200, period_end=1500,
                           included_micros=80, now=1200)
    connection.close()
    before = fundadores.summary(user=admin, now=1200), counts()
    with check.assertRaisesRegex(Rejected, "unverified_rate"):
        fundadores.start(pid, session=holder, task_id=task["task_id"], task_version=task["task_version"],
                         role="round_proposal", slot_id="slot_1", run_id="sin-tarifa", maximum_tokens=9,
                         margin=1, reason="Comprobar el relevo", now=1200)
    check.assertEqual((fundadores.summary(user=admin, now=1200), counts()), before)
    print("5 perfiles · crédito, límite individual, vencimiento y dos sesiones")


def exercise():
    from servidor.administracion.estado import apply_change, preview
    from servidor.administracion.proyectos import activate
    from servidor.agentes.consumo import coverage, report_usage, totals
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.fundadores import (DAY, MICRO, connect, handoff, manual_turn, require_pending_run,
                                             settle, start, summary)
    from servidor.agentes.mercado import (Session, publish_task, recommendations, release_task, renew_reservation,
                                          reserve_task, select_task)
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    browser, admin = administrator()
    projects = [activate(user=admin, question=f"¿Cuánto cuesta usar la sala {n}?") for n in ("A", "B")]
    first, second = [project.pk for project in projects]
    task = dict(role="check", task_version="t1", slot_id="slot_1")
    for project in projects:
        check.assertIsNone(project.settings_snapshot["budget"]["daily_founder_tokens"])
        for uid in ("tarea", "otra", "libre"):
            publish_task(project.pk, project.root_id, actor_id="sistema", task_id=uid,
                         role="check", skill="cost", target_version="V4", priority=1,
                         estimated_minutes=10, estimated_tokens=1, reason="Comprobar la tarifa")

    names = ["Atlas", "Nara", "Vega", "Lira", "Iris"]
    identities = {name: "id-" + name for name in names}
    a, b, c, d, e = [Session(identities[n], "ses-" + n, frozenset({"cost"}), 60, 900)
                      for n in names]
    guest = replace(c, agent_id="voluntaria", session_id="ses-externa")
    # Cada token de salida cuesta aquí un crédito ficticio. La entrada y la caché menos.
    paid = dict(version="ensayo-1", input=MICRO // 5, cache=MICRO // 2, output=MICRO)
    free = dict(version="ensayo-1", input=0, cache=0, output=0)
    rates = {"deepseek-v4-flash": paid, "glm5.3-flash": paid, "qwen4-35b-a3b": free, "gemma4": free}
    policy = dict(user=admin, identities=identities, daily_tokens=230, individual={e.agent_id: 12},
                  period_start=0, period_end=DAY+4000, included_micros=500*MICRO, rates=rates,
                  included_only=True, reason="Saldo de ensayo")

    def balance(now):
        return summary(user=admin, now=now)

    def call(project, session, run, total, now, uid="tarea"):
        return start(project, session=session, run_id=run, task_id=uid, **task, now=now,
                     maximum_tokens=total-1, margin=1, reason="Sin voluntarios disponibles")

    def stopped(code, *args):
        count = FounderEvent.objects.count()
        with check.assertRaises(Rejected) as exc:
            call(*args)
        check.assertEqual(exc.exception.error["code"], code)
        check.assertEqual(FounderEvent.objects.count(), count)

    def measure(project, session, run, output, now, *, input=0, cache=0):
        return settle(project, session=session, run_id=run, input_tokens=input,
                      cache_tokens=cache, output_tokens=output, now=now)

    check.assertIsNone(balance(0)["daily_founder_tokens"])
    check.assertEqual(balance(0)["status"], "unconfigured")
    panel = f"/gestion/p/{first}/"
    check.assertIn("Por definir al conectar los fundadores", browser.get(panel).content.decode())
    check.assertEqual(client().get(panel).status_code, 403)
    stopped("fund_not_configured", first, a, "r0", 4, 1)
    with check.assertRaises(PermissionDenied):
        summary(user=replace_user(admin), now=1)
    with check.assertRaises(PermissionDenied):
        connect(**dict(policy, user=replace_user(admin)), now=1)
    for invalid in (dict(daily_tokens=None), dict(daily_tokens=True), dict(included_micros=-1),
                  dict(identities=dict(identities, Atlas=b.agent_id)),
                  dict(rates={"gemma4": {}}), dict(individual={guest.agent_id: 1}),
                  dict(rates={"gemma4": dict(paid, version="manual")}, included_micros=0),
                  dict(rates={"gemma4": dict(free, version="manual")}),
                  dict(rates={"gemma4": dict(free, version="manual"), "glm5.3-flash": paid}, included_micros=0)):
        with check.assertRaises(ValueError):
            connect(**(policy | invalid), now=1)
    # Una plaza externa ya aceptada debe poder conciliarse tras conectar el fondo.
    external = reserve_task(first, session=guest, task_id="libre", **task, now=1)
    conflict = dict(policy, identities=dict(identities, Atlas=guest.agent_id))
    with check.assertRaisesRegex(ValueError, "reserva externa"):
        connect(**conflict, now=1)
    previous = dict(run_id="previa", revision=1, state="estimated", tokens=9, source="kit",
                    final=False, corrected=False)
    receipt = dict(session=guest, reservation_id=external["reservation_id"])
    check.assertEqual(report_usage(first, **receipt, counters=previous), 0)
    with check.assertRaisesRegex(ValueError, "reserva externa"):
        connect(**conflict, now=1)
    check.assertIsNone(balance(1)["daily_founder_tokens"])
    with patch("servidor.agentes.fundadores.CREDIT_CAP", 200 * MICRO):
        check.assertTrue(connect(**policy, now=1))
        check.assertEqual(balance(1)["max_credits"], 140)
    check.assertEqual(FounderEvent.objects.get(kind="connect").data["credit_cap"], 140 * MICRO)
    opened = balance(1)
    check.assertEqual(opened["mode"], "trial")
    check.assertEqual(opened["provider_balance"], "unknown_balance")
    check.assertFalse(opened["inference_authorized"])
    check.assertEqual((opened["status"], opened["tokens_reset_at"], opened["period_end"]),
                      ("active", DAY, DAY + 4000))
    check.assertEqual(opened["credit_ceiling_micros"], 140 * MICRO)
    check.assertIsNone(opened["closing"])
    final = dict(previous, revision=2, state="measured", tokens=0, source="adapter", final=True)
    for _ in range(2):
        check.assertEqual(report_usage(first, **receipt, counters=final), 0)
    split = coverage(first)
    check.assertEqual(set(split["by_source"]), {"adapter"})
    check.assertEqual(split["volunteers"]["reconciled_runs"], 1)
    check.assertEqual(split["founders"]["runs"], 0)
    check.assertEqual(balance(1)["confirmed_tokens"], 0)
    with patch("servidor.agentes.fundadores.time", return_value=1):
        page = browser.get(panel).content.decode()
        check.assertNotIn("Kit externo", page)
        check.assertIn("Adaptador externo", page)
        check.assertIn("1 ejecución · 0 tokens medidos", page)
        check.assertIn("1970-01-02 00:00:00 UTC", page)
        check.assertIn("1970-01-02 01:06:40 UTC", page)
        check.assertIn("La renovación no es automática", page)
    with transaction.atomic(), check.assertRaises(RuntimeError):
        call(first, a, "sin-confirmar", 2, 1)
    check.assertEqual(balance(1)["available_micros"], 140 * MICRO)
    with check.assertRaises(PermissionDenied):
        call(first, guest, "r0", 4, 1)
    # Una persona aceptó antes de la activación. La plaza y el fondo se conservan.
    check.assertEqual(reserve_task(first, session=guest, task_id="libre", **task, now=2), external)
    stopped("slot_taken", first, c, "cancelar", 2, 2, "libre")
    check.assertEqual(balance(2)["available_tokens"], 230)

    gate = Barrier(2, timeout=5)

    def race(pair):
        try:
            gate.wait()
            return call(*pair, "inicio-" + pair[0], 101, 3)
        except Rejected as exc:
            check.assertEqual(exc.error["code"], "credit_limit")
            return None
        finally:
            connection.close()

    pairs = [(first, a), (second, b)]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(race, pairs))
    check.assertEqual(results.count(None), 1)
    loser = results.index(None)
    p, owner = pairs[1-loser]
    q, waiting = pairs[loser]
    lease = results[1-loser]
    rid = lease["reservation_id"]
    run = "inicio-" + p
    stopped("session_mismatch", q, owner, "fuera", 2, 3)
    stopped("session_mismatch", q, replace(waiting, session_id=owner.session_id), "ajena", 2, 3)
    with check.assertRaises(Rejected) as mismatch:
        reserve_task(q, session=owner, task_id="otra", **task, now=3)
    check.assertEqual(mismatch.exception.error["code"], "fund_mismatch")
    check.assertTrue(lease["founder"])
    check.assertEqual(balance(4)["available_micros"], 39*MICRO)
    check.assertEqual(balance(4)["available_tokens"], 129)
    stopped("run_already_started", p, owner, run, 101, 4)
    stopped("request_in_flight", p, owner, "adicional", 10, 4)
    with check.assertRaises(PermissionDenied):
        measure(p, waiting, run, 5, 4)
    counters = dict(run_id=run, revision=1, state="measured", tokens=8, source="kit",
                    final=True, corrected=False)
    with check.assertRaises(PermissionDenied):
        report_usage(p, session=owner, reservation_id=rid, counters=counters)
    pending = coverage(p)["founders"]
    check.assertEqual((pending["unknown_runs"], pending["pending_runs"], pending["measured"]), (1, 1, 0))
    check.assertEqual(coverage(p)["founder_reserved_tokens"], 101)
    check.assertEqual(coverage(q)["founders"]["runs"], 0)
    # La pausa afecta a la sala que ganó la carrera, aun con una llamada en vuelo.
    from pruebas.panel_case import pause
    held = next(project for project in projects if project.pk == p)
    with (patch("servidor.agentes.fundadores.time", return_value=4),
          patch("servidor.agentes.mercado.time", return_value=4)):
        pause(held, admin, "pause")
        before = balance(4), timeline(p).count()
        stopped("task_no_longer_open", p, c, "durante-pausa", 10, 4, "otra")
        check.assertEqual((balance(4), timeline(p).count()), before)
        check.assertEqual(coverage(p)["founder_reserved_tokens"], 101)
        check.assertIn("otra", {t["task_id"] for t in recommendations(q, session=waiting, now=4)})
    with (patch("servidor.agentes.fundadores.time", return_value=5),
          patch("servidor.agentes.mercado.time", return_value=5)):
        check.assertTrue(measure(p, owner, run, 80, 5, input=10, cache=10))
        check.assertFalse(measure(p, owner, run, 80, 5, input=10, cache=10))
        pause(held, admin, "resume")
    with check.assertRaises(ValueError):
        measure(p, owner, run, 79, 5, input=10, cache=10)
    check.assertEqual(balance(5)["spent_micros"], 87*MICRO)
    check.assertFalse(connect(**policy, now=5))
    with check.assertRaises(ValueError):
        connect(**dict(policy, period_start=4), now=5)
    stopped("credit_limit", p, owner, "demasiado", 54, 6)
    again = call(p, owner, "adicional", 53, 6)
    check.assertEqual(again["reservation_id"], rid)
    check.assertEqual((balance(6)["status"], balance(6)["credit_zero_reason"]), ("active", "reserved"))
    measure(p, owner, "adicional", 53, 7)
    check.assertEqual(balance(7)["spent_micros"], 140*MICRO)
    check.assertEqual((balance(7)["status"], balance(7)["credit_zero_reason"]), ("exhausted", "spent"))
    check.assertEqual(coverage(p)["founder_reserved_tokens"], 0)
    stopped("credit_limit", q, waiting, "pago", 2, 7)
    # Los modelos acreditados de coste cero continúan dentro de los demás topes.
    other = call(q, c, "gratis", 61, 8)
    restart()
    check.assertFalse(connect(**policy, now=8))
    with check.assertRaises(ValueError):
        connect(**dict(policy, included_micros=600 * MICRO), now=8)
    stopped("session_limit", p, d, "tercero", 2, 8, "otra")
    check.assertEqual(balance(8)["active_sessions"], 2)
    measure(q, c, "gratis", 58, 9)
    check.assertEqual(balance(9)["available_tokens"], 19)
    stopped("token_limit", q, c, "sin-margen", 20, 10)

    give = dict(session=owner, reservation_id=rid, progress="Se verificó una fuente.",
                reason="Una voluntaria acepta el relevo", volunteer=guest)
    before = timeline(p).count()
    with check.assertRaises(Rejected):
        handoff(p, **dict(give, volunteer=replace(guest, tokens=0)), now=11)
    check.assertEqual(timeline(p).count(), before)
    with patch("servidor.agentes.mercado.time", return_value=11):
        plan = preview(p, user=admin)
        occupied = plan["expected"]["market"]
        check.assertEqual(occupied, {"participants": int(p == first), "founders": 1})
        check.assertEqual(preview(q, user=admin)["expected"]["market"],
                          {"participants": int(q == first), "founders": 1})
        # Si la pausa gana, el rechazo de la nueva plaza debe revertir
        # también la liberación del fundador y conservar el fondo común.
        paused = apply_change(p, user=admin, action="pause", reason="Revisar la cesión",
                              expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])
        resume = preview(p, user=admin)
        check.assertEqual(resume["reverses"], paused.sequence)
        check.assertEqual(resume["expected"]["market"], occupied)
        funds = balance(11)
        entries = FounderEvent.objects.count()
        with check.assertRaises(Rejected) as denied:
            handoff(p, **give, now=11)
        check.assertEqual(denied.exception.error["code"], "task_no_longer_open")
        check.assertEqual(FounderEvent.objects.count(), entries)
        check.assertEqual(balance(11), funds)
        check.assertEqual(preview(p, user=admin), resume)
        apply_change(p, user=admin, action="resume", reason="Continuar con la cesión",
                     expected_sequence=resume["sequence"], expected_fingerprint=resume["fingerprint"])
        plan = preview(p, user=admin)
        check.assertEqual(plan["expected"]["market"], occupied)
    successor = handoff(p, **give, now=12)
    check.assertEqual(handoff(p, **give, now=13), successor)
    check.assertNotEqual(successor, rid)
    entry = timeline(p).get(kind="market.handoff")
    check.assertEqual(entry.actor_id, owner.agent_id)
    check.assertEqual(entry.data, dict(reservation_id=rid, progress=give["progress"],
                                       successor_id=successor))
    check.assertEqual(balance(13)["active_sessions"], 1)
    with (patch("servidor.agentes.fundadores.time", return_value=13),
          patch("servidor.agentes.mercado.time", return_value=13)):
        after = timeline(p).count()
        with check.assertRaises(ValueError):
            apply_change(p, user=admin, action="pause", reason="Revisar el relevo",
                         expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])
        check.assertEqual(timeline(p).count(), after)
        check.assertEqual(preview(p, user=admin)["expected"]["market"],
                          {"participants": occupied["participants"] + 1, "founders": 0})
        check.assertEqual(report_usage(p, session=guest, reservation_id=successor, counters=counters), 8)
        check.assertEqual(totals(p)["measured"], 8)
        split = coverage(p)
        check.assertEqual(split["by_source"]["kit"]["measured"], 8)
        check.assertEqual(split["founders"]["measured"], 153)
        check.assertEqual(split["founders"]["reconciled_runs"], 2)
        check.assertEqual(balance(13)["confirmed_tokens"], 211)
        page = browser.get(f"/gestion/p/{p}/").content.decode()
        check.assertIn("Plazas de fundadores</dt><dd>0</dd>", page)
        check.assertIn("211 medidos", page)
        check.assertIn("2 ejecuciones · 153 tokens medidos", page)
        check.assertIn("1 ejecución · 8 tokens medidos", page)
        check.assertIn("Total de tokens medidos · 161", page)
        check.assertIn("Tope de gasto agotado. Solo pueden continuar modelos sin coste", page)
        check.assertNotIn("140 consumidos", page)
        check.assertIn("Tokens medidos</dt><dd>8</dd>", page)
        check.assertNotIn("id-Atlas", page)
        public = client().get(f"/p/{p}/").content.decode()
        check.assertNotIn("211 medidos", public)
        check.assertNotIn("Tope de gasto agotado", public)
        check.assertNotIn("140 consumidos", public)
    stopped("token_limit", p, e, "iris", 13, 14, "otra")
    call(p, e, "iris", 12, 14, "otra")
    measure(p, e, "iris", 12, 15)
    stopped("token_limit", p, e, "iris2", 2, 15, "otra")
    call(q, c, "resto", 7, 16)
    check.assertEqual(balance(16)["token_zero_reason"], "reserved")
    measure(q, c, "resto", 7, 16)
    check.assertEqual(balance(16)["token_zero_reason"], "spent")
    check.assertEqual(balance(16)["available_tokens"], 0)
    stopped("token_limit", q, c, "agotado", 2, 16)
    exhausted = balance(16)
    prior_usage = coverage(q)
    for _ in range(2):
        check.assertIsNone(handoff(q, session=c, reservation_id=other["reservation_id"],
                                   progress="Fuente guardada", reason="Tope diario", now=17))
    check.assertEqual(balance(17), dict(exhausted, active_sessions=exhausted["active_sessions"] - 1))
    check.assertEqual(coverage(q), prior_usage)
    check.assertIsNone(timeline(q).get(kind="market.handoff").data["successor_id"])

    # Segundo día de la misma factura. El crédito sigue agotado.
    connection.close()
    check.assertEqual(balance(DAY)["available_tokens"], 230)
    check.assertIsNone(balance(DAY)["tokens_reset_at"])
    stopped("credit_limit", q, waiting, "pago", 2, DAY)
    call(q, d, "tarde", 100, DAY)
    next_period = DAY + 4000
    end = balance(next_period)
    check.assertEqual((end["status"], end["token_zero_reason"], end["credit_zero_reason"]),
                      ("expired", "expired", "expired"))
    check.assertEqual((end["closing"]["available_tokens"], end["available_tokens"]), (130, 0))
    stopped("fund_not_configured", p, a, "factura", 8, next_period, "otra")
    second_policy = dict(policy, period_start=next_period, period_end=next_period+1000,
                         included_micros=10*MICRO)
    connect(**second_policy, now=next_period)
    check.assertEqual(balance(next_period)["status"], "expiring")
    check.assertEqual(balance(next_period)["available_tokens"], 130)
    check.assertEqual(balance(next_period)["available_micros"], 10*MICRO)
    check.assertEqual(balance(next_period)["pending_runs"], 1)
    measure(q, d, "tarde", 75, next_period)
    a = replace(a, session_id="ses-factura")
    stopped("credit_limit", p, a, "factura", 11, next_period, "otra")
    call(p, a, "factura", 10, next_period, "otra")
    third = next_period + 1000
    # El mismo modelo tiene una tarifa nueva al llegar el uso de la factura anterior.
    new_rates = {k: v for k, v in rates.items() if k != "gemma4"}
    new_rates["deepseek-v4-flash"] = dict(paid, version="ensayo-2", output=2 * MICRO)
    connect(**dict(policy, period_start=third, period_end=third+1000, included_only=False,
                   rates=new_rates), now=third)
    check.assertEqual(balance(third)["credit_zero_reason"], "top_up_not_blocked")
    connection.close()
    check.assertTrue(measure(p, a, "factura", 9, third))
    check.assertFalse(measure(p, a, "factura", 9, third))
    receipt = FounderEvent.objects.get(kind="settle", data__run_id="factura").data
    check.assertEqual((receipt["period_start"], receipt["micros"]), (next_period, 9 * MICRO))
    check.assertEqual(balance(third)["spent_micros"], 0)
    check.assertEqual(balance(third)["confirmed_tokens"], 84)
    stopped("cannot_prevent_top_up", p, a, "bloqueo", 10, third, "otra")
    stopped("unverified_rate", p, e, "sin-tarifa", 10, third, "otra")
    d = replace(d, session_id="ses-final")
    call(p, d, "sin-recarga", 10, third, "otra")
    measure(p, d, "sin-recarga", 11, third)
    check.assertEqual(balance(third)["confirmed_tokens"], 95)
    check.assertTrue(balance(third)["suspended"])
    check.assertEqual(balance(third)["status"], "suspended")
    stopped("cap_not_guaranteed", p, d, "exceso", 10, third, "otra")
    # La plaza vence antes de recibir la medición en la siguiente factura.
    fourth = third + 1000
    fifth = fourth + 1000
    connect(**dict(policy, period_start=fourth, period_end=fifth), now=fourth)
    payer = replace(a, session_id="ses-tardia")
    waiting_lease = call(p, payer, "pendiente", 10, fourth, "libre")
    expires = waiting_lease["expires_at"]
    check.assertLess(expires, fifth)
    pending_call = dict(run_id="pendiente", reservation_id=waiting_lease["reservation_id"])
    check.assertEqual(require_pending_run(p, payer, **pending_call, now=expires - 1), fifth)
    connection.close()
    with check.assertRaises(PermissionDenied):
        require_pending_run(p, payer, **pending_call, now=expires)
    check.assertEqual(balance(expires)["reserved_micros"], 10 * MICRO)
    ended = balance(fifth)
    check.assertEqual((ended["status"], ended["available_micros"]), ("expired", 0))
    check.assertEqual((ended["closing"]["reserved_micros"], ended["closing"]["available_micros"]),
                      (10*MICRO, 130*MICRO))
    with patch("servidor.agentes.fundadores.time", return_value=fifth):
        page = browser.get(f"/gestion/p/{p}/").content.decode()
        check.assertIn("Saldo al cierre · Dato histórico", page)
        closing = ended["closing"]
        check.assertIn("<strong>{available_tokens}</strong> / {daily_founder_tokens}".format(**closing), page)
        check.assertNotIn("<strong>130</strong> / 140", page)
        check.assertIn("Pendiente de una nueva autorización.", page)
        check.assertIn("La sesión de origen debe registrar la medición final", page)
    connect(**dict(policy, period_start=fifth, period_end=fifth+1000), now=fifth)
    check.assertEqual(balance(fifth)["available_micros"], 140*MICRO)
    with patch("servidor.agentes.mercado.time", return_value=fifth):
        plan = preview(p, user=admin)
        check.assertEqual(plan["expected"]["market"]["founders"], 0)
        check.assertEqual(balance(fifth)["pending_runs"], 1)
        measure(p, payer, "pendiente", 11, fifth)
        funds = balance(fifth)
        check.assertTrue(funds["suspended"])
        check.assertEqual(funds["spent_micros"], 0)
        check.assertEqual(funds["available_micros"], 0)
        stopped("cap_not_guaranteed", p, payer, "tras-exceso", 10, fifth, "libre")
        check.assertEqual(preview(p, user=admin), plan)

    # Cierre a medianoche exacta. Una medición posterior libera margen en el
    # libro actual sin sustituir el máximo retenido al cierre histórico.
    midnight = 2 * DAY
    connect(**dict(policy, period_start=fifth+1000, period_end=midnight), now=midnight-10)
    late = replace(a, session_id="ses-cierre")
    call(p, late, "cierre", 10, midnight-5, "otra")
    at_end = balance(midnight)["closing"]
    check.assertEqual(at_end["available_micros"], 130 * MICRO)
    check.assertEqual(at_end["reserved_tokens"], 10)
    measure(p, late, "cierre", 2, midnight+2)
    updated = balance(midnight+3)
    check.assertEqual(updated["closing"], at_end)
    check.assertEqual((updated["spent_micros"], updated["pending_runs"]), (2 * MICRO, 0))
    check.assertEqual(coverage(p, now=midnight+3, period="dia")["founders"]["runs"], 0)
    connect(**dict(policy, period_start=midnight, period_end=midnight+DAY, included_micros=0,
                   daily_tokens=0, individual={}), now=midnight+4)
    empty = balance(midnight+4)
    check.assertEqual((empty["credit_zero_reason"], empty["token_zero_reason"]),
                      ("no_allowance", "no_allowance"))
    # T025-T027. Un fundador cede a un externo la tarea que este cubre y retoma
    # otra. Las sesiones propias nunca superan el máximo de dos.
    relay = midnight + DAY
    connect(**dict(policy, period_start=relay, period_end=relay + DAY), now=relay)
    check.assertEqual(balance(relay)["max_sessions"], 2)
    f1 = replace(a, session_id="ses-cesion")
    f1b = replace(a, session_id="ses-cesion-2")
    f2 = replace(c, session_id="ses-vega-relevo")
    f3 = replace(d, session_id="ses-lira-relevo")
    helper = replace(guest, session_id="ses-relevo-externo")
    lease1 = call(first, f1, "relevo-1", 10, relay + 1)
    call(second, f2, "relevo-2", 10, relay + 1)
    check.assertEqual(balance(relay + 1)["active_sessions"], 2)
    stopped("session_limit", first, f3, "tercera", 10, relay + 2, "otra")
    pending_call = dict(run_id="relevo-1", reservation_id=lease1["reservation_id"])
    check.assertEqual(require_pending_run(first, f1, **pending_call, now=relay + 3), relay + DAY)
    cede = dict(session=f1, reservation_id=lease1["reservation_id"],
                progress="Se contrastó la tarifa con una fuente ficticia.",
                reason="Un voluntario externo cubre la tarea", volunteer=helper)
    covered = handoff(first, **cede, now=relay + 4)
    # El relevo retira la plaza sin dar por medida la llamada del fundador.
    connection.close()
    retained = balance(relay + 4)
    check.assertEqual((retained["active_sessions"], retained["pending_runs"], retained["reserved_tokens"]),
                      (2, 2, 20))
    with check.assertRaises(PermissionDenied):
        require_pending_run(first, f1, **pending_call, now=relay + 4)
    stopped("session_limit", first, f3, "durante-relevo", 10, relay + 4, "otra")
    check.assertEqual(balance(relay + 4), retained)
    check.assertTrue(measure(first, f1, "relevo-1", 9, relay + 4))
    check.assertFalse(measure(first, f1, "relevo-1", 9, relay + 4))
    funds = balance(relay + 4)
    movements = list(timeline(first).values_list("sequence", "kind", "data"))
    check.assertEqual(handoff(first, **cede, now=relay + 4), covered)
    check.assertEqual(balance(relay + 4)["active_sessions"], 1)
    cover = timeline(first).get(kind="market.reserve", data__reservation_id=covered).data
    check.assertEqual((cover["agent_id"], cover["founder"], cover["task_id"]),
                      (helper.agent_id, False, "tarea"))
    # La tarea cubierta no vuelve al fundador mientras el externo la conserve.
    def other_project():
        return (list(timeline(second).values_list("sequence", "kind", "data")),
                coverage(second, now=relay + 4))

    untouched = other_project()
    check.assertEqual(untouched[1]["founder_reserved_tokens"], 10)
    stopped("slot_taken", first, f1, "recuperar", 10, relay + 4)
    check.assertEqual(other_project(), untouched)
    with manual_turn(first, f1.agent_id):
        stopped("slot_taken", first, f1, "recuperar-manual", 10, relay + 4)
    connection.close()
    check.assertEqual(other_project(), untouched)
    check.assertEqual(balance(relay + 4), funds)
    check.assertEqual(list(timeline(first).values_list("sequence", "kind", "data")), movements)
    check.assertEqual(timeline(first).filter(kind="market.reserve", data__session_id=helper.session_id).count(), 1)
    retake = call(first, f1, "relevo-3", 10, relay + 5, "otra")
    check.assertTrue(retake["founder"])
    check.assertEqual(retake["task_id"], "otra")
    check.assertNotEqual(retake["reservation_id"], lease1["reservation_id"])
    check.assertEqual(balance(relay + 5)["active_sessions"], 2)
    stopped("session_limit", first, f3, "tercera-bis", 10, relay + 6, "libre")
    stopped("session_limit", second, f1b, "doble", 10, relay + 6, "otra")
    measure(first, f1, "relevo-3", 7, relay + 7)
    measure(second, f2, "relevo-2", 8, relay + 7)
    closed = balance(relay + 7)
    check.assertEqual((closed["confirmed_tokens"], closed["pending_runs"], closed["active_sessions"]),
                      (24, 0, 2))
    check.assertEqual(closed["available_tokens"], 206)
    check.assertFalse(closed["suspended"])

    # Dos plazas fundadoras vencen en el mismo segundo y dos
    # candidatos elegibles rotan sin reescribir el historial de la tarea elegida.
    rotation = relay + DAY
    connect(**dict(policy, period_start=rotation, period_end=rotation + DAY), now=rotation)
    fresh = balance(rotation)
    check.assertEqual((fresh["active_sessions"], fresh["pending_runs"], fresh["available_tokens"]),
                      (0, 0, 230))
    for uid in ("rotacion-a", "rotacion-b"):
        publish_task(first, projects[0].root_id, actor_id="sistema", task_id=uid, role="check",
                     skill="cost", target_version="V4", priority=1, estimated_minutes=10,
                     estimated_tokens=1, reason="Comprobar la rotación de reserva")
    h1 = replace(b, session_id="ses-nara-rotacion")
    h2 = replace(c, session_id="ses-vega-rotacion")
    k1 = replace(d, session_id="ses-lira-rotacion")
    k2 = replace(a, session_id="ses-atlas-rotacion")
    held = rotation + 10
    la = call(first, h1, "rotacion-1", 10, held, "rotacion-a")
    lb = call(first, h2, "rotacion-2", 10, held, "rotacion-b")
    expiry = la["expires_at"]
    check.assertEqual(lb["expires_at"], expiry)
    check.assertGreater(expiry, held + 1)
    measure(first, h1, "rotacion-1", 9, held + 1)
    measure(first, h2, "rotacion-2", 9, held + 1)
    chosen = timeline(first).filter(data__task_id="rotacion-a")
    history = list(chosen.values_list("sequence", "kind", "actor_id", "data"))
    runs = FounderEvent.objects.filter(data__run_id__in=["rotacion-1", "rotacion-2"]).order_by("sequence")
    ledger = list(runs.values_list("sequence", "kind", "data"))
    check.assertEqual(len(ledger), 4)
    # Un segundo antes del vencimiento ambas plazas siguen ocupando el máximo.
    for candidate, run in ((k1, "rotacion-3"), (k2, "rotacion-4")):
        stopped("session_limit", first, candidate, run, 10, expiry - 1, "rotacion-a")
    check.assertEqual(balance(expiry - 1)["active_sessions"], 2)
    # En el instante exacto vencen las dos y ambos candidatos son elegibles.
    vacant = balance(expiry)
    check.assertEqual((vacant["active_sessions"], vacant["pending_runs"], vacant["confirmed_tokens"]),
                      (0, 0, 18))
    for candidate in (k1, k2):
        offered = {o["task_id"]: o for o in recommendations(first, session=candidate, now=expiry)}
        check.assertTrue({"rotacion-a", "rotacion-b"} <= offered.keys())
        for uid in ("rotacion-a", "rotacion-b"):
            check.assertEqual(offered[uid]["slot_ids"], ["slot_1"])
            check.assertIsNone(offered[uid]["previous_reservation_id"])
    ra = call(first, k1, "rotacion-3", 10, expiry, "rotacion-a")
    offered = {o["task_id"] for o in recommendations(first, session=k2, now=expiry)}
    check.assertNotIn("rotacion-a", offered)
    check.assertIn("rotacion-b", offered)
    stopped("slot_taken", first, k2, "rotacion-4", 10, expiry, "rotacion-a")
    rb = call(first, k2, "rotacion-4", 10, expiry, "rotacion-b")
    for current, prior, candidate in ((ra, la, k1), (rb, lb, k2)):
        check.assertEqual((current["agent_id"], current["founder"], current["previous_reservation_id"],
                           current["task_version"], current["task_id"], current["slot_id"]),
                          (candidate.agent_id, True, None, "t1", prior["task_id"], "slot_1"))
        check.assertNotEqual(current["reservation_id"], prior["reservation_id"])
    check.assertEqual(balance(expiry)["active_sessions"], 2)
    stopped("session_limit", first, replace(h1, session_id="ses-nara-vuelta"), "rotacion-5", 10,
            expiry, "libre")
    with check.assertRaises(Rejected) as lapsed:
        renew_reservation(first, session=h1, reservation_id=la["reservation_id"], presence="working",
                          progress="Avance tardío", now=expiry)
    check.assertEqual(lapsed.exception.error["code"], "reservation_expired")
    # El historial de la tarea elegida solo crece: publicación y plaza vencida intactas.
    rows = list(chosen.values_list("sequence", "kind", "actor_id", "data"))
    check.assertEqual(rows[:len(history)], history)
    check.assertEqual([(kind, actor) for _, kind, actor, _ in rows[len(history):]],
                      [("market.reserve", k1.agent_id)])
    check.assertEqual([data["agent_id"] for _, kind, _, data in rows if kind == "market.reserve"],
                      [h1.agent_id, k1.agent_id])
    specialty = [data for _, kind, _, data in rows if kind == "market.publish"]
    check.assertEqual([(s["skill"], s["task_version"], s["role"]) for s in specialty],
                      [("cost", "t1", "check")])
    check.assertEqual(list(runs.values_list("sequence", "kind", "data")), ledger)
    measure(first, k1, "rotacion-3", 9, expiry + 1)
    measure(first, k2, "rotacion-4", 9, expiry + 1)
    rotated = balance(expiry + 1)
    check.assertEqual((rotated["confirmed_tokens"], rotated["pending_runs"], rotated["active_sessions"]),
                      (36, 0, 2))
    check.assertEqual((rotated["available_tokens"], rotated["spent_micros"]), (194, 18 * MICRO))
    check.assertFalse(rotated["suspended"])

    # Conexión histórica de la plantilla 1. El libro original carecía de credit_cap.
    legacy = rotation + DAY
    previous = FounderEvent.objects.filter(kind="connect").latest("sequence")
    data = dict(previous.data, at=legacy, period_start=legacy, period_end=legacy + DAY)
    data.pop("credit_cap", None)
    FounderEvent.objects.create(sequence=FounderEvent.objects.latest("sequence").sequence + 1,
                                kind="connect", actor_id=previous.actor_id, reason=previous.reason, data=data)
    paid = replace(a, session_id="ses-atlas-anterior")
    free = replace(c, session_id="ses-vega-anterior")
    call(first, paid, "agotado", 140, legacy + 1)
    measure(first, paid, "agotado", 140, legacy + 2)
    call(second, free, "gratis-anterior", 10, legacy + 3)
    before = balance(legacy + 3)
    check.assertEqual((before["available_micros"], before["reserved_tokens"]), (0, 10))
    restart()
    check.assertFalse(connect(**dict(policy, period_start=legacy, period_end=legacy + DAY), now=legacy + 3))
    check.assertEqual(balance(legacy + 3), before)
    check.assertTrue(measure(second, free, "gratis-anterior", 9, legacy + 4))
    closed = balance(legacy + 4)
    check.assertEqual((closed["available_tokens"], closed["available_micros"], closed["pending_runs"]),
                      (81, 0, 0))

    # El máximo del periodo puede ser inferior al de la plantilla original.
    reduced = legacy + DAY
    with patch("servidor.agentes.fundadores.CREDIT_CAP", 90 * MICRO):
        connect(**dict(policy, period_start=reduced, period_end=reduced + DAY), now=reduced)
    connection.close()
    check.assertEqual(balance(reduced)["available_micros"], 90 * MICRO)
    candidate = replace(a, session_id="ses-atlas-reducido")
    stopped("credit_limit", first, candidate, "sobre-el-tope", 91, reduced)
    with patch("servidor.agentes.fundadores.CREDIT_CAP", 80 * MICRO):
        check.assertEqual(balance(reduced)["available_micros"], 80 * MICRO)
        stopped("credit_limit", first, candidate, "tope-reducido", 81, reduced)

    # Una intervención que exige instrumentación sigue exigiéndola tras la pausa.
    resumed = reduced + DAY
    connect(**dict(policy, period_start=resumed, period_end=resumed + DAY), now=resumed)
    publish_task(first, projects[0].root_id, actor_id="sistema", task_id="instrumentos",
                 role="check", skill="instrumentation", target_version="V4", priority=1,
                 estimated_minutes=10, estimated_tokens=1, reason="Revisar el instrumento de ensayo")
    lacking = replace(a, session_id="ses-atlas-instrumentos")
    capable = replace(b, session_id="ses-nara-instrumentos", skills=frozenset({"cost", "instrumentation"}))
    outsider = replace(guest, session_id="ses-externa-sin-instrumentos")
    instrumented = replace(guest, session_id="ses-externa-instrumentos", skills=capable.skills)

    def snapshot(instant):
        return (balance(instant), FounderEvent.objects.count(),
                list(timeline(first).values_list("sequence", "kind", "data")))

    def denied(instant, action, code="permission_denied"):
        saved = snapshot(instant)
        with check.assertRaises(Rejected) as exc:
            action()
        check.assertEqual(exc.exception.error["code"], code)
        check.assertEqual(snapshot(instant), saved)

    def offers(person, instant):
        return {item["task_id"] for item in recommendations(first, session=person, now=instant)}

    with (patch("servidor.agentes.fundadores.time", return_value=resumed + 1),
          patch("servidor.agentes.mercado.time", return_value=resumed + 1)):
        pause(projects[0], admin, "pause")
        denied(resumed + 1, lambda: call(first, capable, "pausa", 10, resumed + 1, "instrumentos"),
               "task_no_longer_open")
        check.assertNotIn("instrumentos", offers(capable, resumed + 1))
    with (patch("servidor.agentes.fundadores.time", return_value=resumed + 2),
          patch("servidor.agentes.mercado.time", return_value=resumed + 2)):
        pause(projects[0], admin, "resume")
    instant = resumed + 3
    check.assertNotIn("instrumentos", offers(lacking, instant))
    check.assertIn("instrumentos", offers(capable, instant))
    denied(instant, lambda: call(first, lacking, "sin-instrumentos", 10, instant, "instrumentos"))
    denied(instant, lambda: select_task(first, session=replace(lacking, delegated=True),
                                        task_id="instrumentos", now=instant), "task_no_longer_open")
    check.assertEqual(balance(instant)["active_sessions"], 0)
    # La sesión externa ya tuvo esta plaza. Su referencia previa es distinta
    # de la del fundador que va a cederla.
    prior = reserve_task(first, session=instrumented, task_id="instrumentos", **task, now=instant)
    release_task(first, session=instrumented, reservation_id=prior["reservation_id"],
                 reason="Esperar a que se revise el instrumento", now=instant)
    held = call(first, capable, "con-instrumentos", 10, instant, "instrumentos")
    check.assertEqual((held["agent_id"], held["founder"], held["task_id"]),
                      (capable.agent_id, True, "instrumentos"))

    def reserve(person):
        return reserve_task(first, session=person, task_id="instrumentos", **task, founder=True, now=instant)

    # Mismo titular, sesión y plaza. Retirar solo la competencia antes del reintento.
    denied(instant, lambda: reserve(replace(capable, skills=lacking.skills)))
    check.assertEqual(reserve(capable)["reservation_id"], held["reservation_id"])
    measure(first, capable, "con-instrumentos", 9, resumed + 4)
    done = balance(resumed + 4)
    check.assertEqual((done["confirmed_tokens"], done["spent_micros"], done["available_tokens"]),
                      (9, 9 * MICRO, 221))
    relay = dict(session=capable, reservation_id=held["reservation_id"], progress="Registro del instrumento.",
                 reason="Continuará un voluntario con instrumentación.")
    denied(resumed + 5, lambda: handoff(first, **relay, volunteer=outsider, now=resumed + 5))
    before = snapshot(resumed + 5)
    with check.assertRaisesRegex(PermissionDenied, "voluntario externo"):
        handoff(first, **relay, volunteer=replace(instrumented, agent_id=a.agent_id), now=resumed + 5)
    check.assertEqual(snapshot(resumed + 5), before)
    denied(resumed + 5, lambda: handoff(first, **relay, volunteer=instrumented,
                                         previous_reservation_id=held["reservation_id"], now=resumed + 5),
           "reservation_changed")
    check.assertEqual(balance(resumed + 5)["active_sessions"], 1)
    relay["previous_reservation_id"] = prior["reservation_id"]
    successor = handoff(first, **relay, volunteer=instrumented, now=resumed + 5)
    cover = timeline(first).get(kind="market.reserve", data__reservation_id=successor).data
    check.assertEqual(cover["previous_reservation_id"], prior["reservation_id"])
    check.assertEqual((cover["agent_id"], cover["session_id"], cover["founder"], cover["task_id"]),
                      (instrumented.agent_id, instrumented.session_id, False, "instrumentos"))
    check.assertEqual(handoff(first, **relay, volunteer=instrumented, now=resumed + 6), successor)
    check.assertEqual(balance(resumed + 6)["active_sessions"], 0)

    # A10 · max-integridad. Dos proyectos cruzan la medianoche y el cierre
    # con reservas simultáneas del mismo fondo.
    night = resumed + DAY
    horizon = night + DAY
    check.assertEqual(horizon % DAY, 0)
    span = dict(policy, period_start=night, period_end=horizon + 2,
                included_micros=200 * MICRO, daily_tokens=60, individual={})
    check.assertTrue(span["included_only"])
    check.assertTrue(connect(**span, now=night))
    eve = horizon - 3
    left = replace(a, session_id="ses-atlas-vispera")
    right = replace(b, session_id="ses-nara-vispera")
    la = call(first, left, "vispera-atlas", 10, eve)
    lb = call(second, right, "vispera-nara", 10, eve)
    check.assertNotEqual(la["reservation_id"], lb["reservation_id"])
    check.assertEqual(la["expires_at"], lb["expires_at"])
    for lease in (la, lb):
        check.assertTrue(lease["founder"])
        check.assertGreater(lease["expires_at"], horizon + 4)
    before = balance(eve)
    check.assertEqual(before["tokens_reset_at"], horizon)
    check.assertEqual((before["active_sessions"], before["pending_runs"]), (2, 2))
    check.assertEqual((before["reserved_micros"], before["available_micros"]), (20 * MICRO, 120 * MICRO))
    check.assertEqual((before["reserved_tokens"], before["available_tokens"]), (20, 40))
    with patch("servidor.agentes.fundadores.CREDIT_CAP", 1000 * MICRO):
        check.assertFalse(connect(**span, now=eve))
        raised = balance(eve)
    check.assertEqual((raised["credit_ceiling_micros"], raised["max_credits"]), (140 * MICRO, 140))
    check.assertEqual(raised, before)

    # A medianoche se renueva el cupo diario y siguen retenidos los créditos.
    after = balance(horizon + 1)
    check.assertEqual(after["status"], "expiring")
    check.assertEqual((after["confirmed_tokens"], after["reserved_tokens"], after["available_tokens"]),
                      (0, 0, 60))
    check.assertEqual((after["reserved_micros"], after["available_micros"]), (20 * MICRO, 120 * MICRO))
    check.assertEqual((after["pending_runs"], after["active_sessions"]), (2, 2))
    closed = balance(horizon + 2)
    check.assertEqual((closed["status"], closed["available_micros"], closed["available_tokens"]),
                      ("expired", 0, 0))
    at_end = closed["closing"]
    check.assertEqual((at_end["reserved_micros"], at_end["available_micros"]), (20 * MICRO, 120 * MICRO))
    check.assertEqual((at_end["reserved_tokens"], at_end["available_tokens"]), (0, 60))
    check.assertEqual(at_end["pending_runs"], 2)

    # La medición tardía conserva el cierre histórico de ambos proyectos.
    check.assertTrue(measure(second, right, "vispera-nara", 4, horizon + 3))
    late = balance(horizon + 3)
    check.assertEqual(late["closing"], at_end)
    check.assertEqual((late["spent_micros"], late["reserved_micros"]), (4 * MICRO, 10 * MICRO))
    check.assertEqual((late["confirmed_tokens"], late["pending_runs"]), (0, 1))
    connect(**dict(span, period_start=horizon + 2, period_end=horizon + 2 + DAY,
                   included_micros=30 * MICRO), now=horizon + 3)
    renewed = balance(horizon + 3)
    check.assertEqual((renewed["pending_runs"], renewed["active_sessions"]), (1, 2))
    check.assertEqual((renewed["spent_micros"], renewed["reserved_micros"]), (0, 0))
    check.assertEqual((renewed["available_micros"], renewed["available_tokens"]), (30 * MICRO, 60))
    check.assertFalse(renewed["suspended"])
    stopped("session_limit", first, replace(d, session_id="ses-lira-vispera"), "tercera-vispera",
            2, horizon + 3, "otra")
    check.assertTrue(measure(first, left, "vispera-atlas", 4, horizon + 4))
    settled = balance(horizon + 4)
    check.assertEqual((settled["pending_runs"], settled["confirmed_tokens"]), (0, 0))
    check.assertEqual((settled["spent_micros"], settled["available_tokens"]), (0, 60))
    check.assertFalse(settled["suspended"])
    again = call(first, left, "nuevo-dia", 10, horizon + 4)
    check.assertEqual(again["reservation_id"], la["reservation_id"])
    fresh = balance(horizon + 4)
    check.assertEqual((fresh["reserved_micros"], fresh["available_micros"]), (10 * MICRO, 20 * MICRO))
    check.assertEqual((fresh["reserved_tokens"], fresh["available_tokens"]), (10, 50))
    check.assertEqual((fresh["pending_runs"], fresh["active_sessions"]), (1, 2))

    with check.assertRaises(IntegrityError):
        FounderEvent.objects.update(reason="Reescribir")
    with check.assertRaises(IntegrityError):
        FounderEvent.objects.all().delete()
    print("5 fundadores · 2 proyectos · 140 créditos · 0 recargas")


def replace_user(admin):
    from copy import copy
    guest = copy(admin)
    guest.is_superuser = False
    return guest


if __name__ == "__main__":
    if sys.argv[2:] == ["--reabrir"]:
        reconnect(Path(sys.argv[1]))
        check_exhausted_period()
    else:
        setup(Path(sys.argv[1]))
        if sys.argv[2:] == ["--planificacion"]:
            planning_limits()
        else:
            exercise()
