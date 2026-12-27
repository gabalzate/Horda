"""La Horda · I05. Corte del cliente, H04 y pausa en la misma hoja de P1."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied

from kit import ensayo
from kit.nucleo import instalar
from pruebas import recorrido_local as local
from pruebas.paginacion_case import one
from pruebas.panel_case import pause
from pruebas.participacion_case import Participant
from pruebas.portal_case import administrator, check, client
from pruebas.recorrido_local_case import fingerprint, run
from pruebas.relevo_portal_case import deliver, page, save
from servidor.agentes.contrato import Rejected


def check_credits(key, event, independent, expected, private):
    """Reconstruir el relevo con y sin conexión previa y desde las dos fichas públicas."""
    from servidor.agentes import relevo
    from servidor.investigacion.acciones import timeline

    rows = timeline(key)
    credits = relevo.public_leaf_handoffs(key, [event, independent], until=rows.last().sequence)
    check.assertEqual(list(credits), [event])
    check.assertEqual([(p["label"], p["tracking_url"], p["saved"], p["continued"])
                       for p in credits[event]], expected)
    deliveries = list(rows.filter(kind="handoff.delivery", event_id=event))
    check.assertEqual([row.data["tracking_url"] for row in deliveries], [item[1] for item in expected])
    for lang in ("es", "en"):
        doc = page(client(), f"/p/{key}/?pregunta=P2", lang, private)
        chain = one(one(doc, id="canal"), id="relevo")
        for label, link, *_ in expected:
            check.assertIn(label, str(chain))
            one(chain, "a", href=link + "#entregas")
            entries = one(page(client(), link, lang, private), id="entregas")
            for delivery in deliveries:
                one(entries, id="comprobante-" + delivery.data["receipt_id"])


def check_pause(project, admin, paused, offers, candidate, now):
    from servidor.agentes import mercado
    from servidor.investigacion.acciones import timeline

    key = project.pk
    rows = timeline(key)
    for offer in offers:
        with check.assertRaises(Rejected) as denied:
            mercado.reserve_task(key, session=candidate, task_id=offer["task_id"], role=offer["role"],
                                 task_version=offer["task_version"], slot_id="slot_1", now=now)
        check.assertEqual(denied.exception.error["code"], "task_no_longer_open")
    check.assertEqual(mercado.recommendations(key, session=candidate, now=now), [])
    pause(project, admin, "resume")
    resumed = rows.get(kind="project.resume")
    check.assertEqual(resumed.data["reverses"], paused.sequence)
    for change in (paused, resumed):
        check.assertEqual((change.actor_id, change.reason), (f"admin-{admin.pk}", "Cambio de turno de ensayo"))
        effects = rows.get(kind="project.effects", data__reference=change.sequence).data["observed"]
        check.assertEqual(effects["new_assignments_allowed"], change == resumed)
        check.assertEqual(effects["market"]["participants"], 1)
    check.assertFalse(rows.filter(kind__in=("market.reserve", "market.renew"), sequence__gt=paused.sequence,
                                  sequence__lt=resumed.sequence).exists())


def exercise(base):
    folder, north = base / "salas", base / "norte"
    view = run(folder, "--iniciar", "--json")
    first, sibling = view["leaves"]
    check.assertEqual((first["question_id"], sibling["question_id"]), ("P2", "P3"))
    interrupted = run(folder, "--hoja", "P2", "--reservar", str(north), "--entregar",
                      "--transporte", "rest", "--cortar-cliente", "--json")
    check.assertEqual((interrupted["status"], interrupted["next_step"]), ("interrupted", "get_outcome"))
    origin = interrupted["tracking_url"]
    files = ensayo.artifacts()
    resources, trust = ensayo.publish(base, files)
    profile = instalar.select_kit(json.loads(files[instalar.BASE + "catalogo.json"]), instalar.PROFILE)
    key, event, other = view["project_id"], first["event_id"], sibling["event_id"]
    margin = dict(research_margin=2000, handoff_margin=1000)

    def clock():
        return now

    def enter(name, offer):
        person = Participant(resources, trust, base / name, alias=name)
        host = ConnectedTrial(key, offer["event_id"], clock=clock)
        lease = person.enter(host, "mcp", clock, profile, offer["task_id"], specialty=offer["skill"],
                             known_task_version=offer["task_version"])
        return person, lease

    def brief(offer, status, previous=None, *, changed=False):
        result = memoria.session_brief(key, session=candidate, task_id=offer["task_id"],
                                       task_version=offer["task_version"], now=now, previous=previous, **margin)
        check.assertEqual((result["event_id"], result["status"]), (offer["event_id"], status))
        check.assertEqual(result["reading_budget"], candidate.tokens - sum(margin.values()))
        check.assertLessEqual(result["estimated_tokens"], result["reading_budget"])
        if previous is not None:
            check.assertEqual(result["changed"], [offer["question_id"]] if changed else [])
            if changed:
                question, = map(json.loads, result["context"].splitlines())
                check.assertEqual((question["event_id"], question["ready"]), (event, status == "available"))
            else:
                check.assertEqual(result["context"], "")
        for term in private:
            check.assertNotIn(term, result["context"])
        return result["checkpoint"]

    with local.open_trial(folder, write=True) as project:
        from servidor.agentes import memoria, mercado
        from servidor.agentes.models import DeliveryBinding, UsageReport
        from servidor.agentes.participacion import ConnectedTrial
        from servidor.investigacion import ayuda
        from servidor.investigacion.acciones import timeline

        _, admin = administrator()
        reviewer = get_user_model().objects.create_superuser(username="revisora")
        rows = timeline(key)
        branch = rows.filter(event_id=event)
        booking = branch.get(kind="market.reserve")
        last = branch.get(kind="handoff.progress").data["input"]
        receipt = branch.get(kind="handoff.delivery")
        check.assertEqual((booking.actor_id, booking.data["tracking_url"], booking.data["task_id"]),
                          (receipt.actor_id, origin, first["task_id"]))
        check.assertEqual(last["reservation_id"], booking.data["reservation_id"])
        check.assertFalse(DeliveryBinding.objects.get().acknowledged)
        deadline = booking.data["expires_at"]
        now = booking.data["at"] + 1
        candidate = mercado.Session("lectura", "consulta", frozenset({"observación", "inventario"}), 60, 16000)
        need, answer = "Falta el horario privado", "Registro semanal. El lunes hay dos turnos."
        private = ["H04", need, answer, last["progress_id"], last["finding"], last["doubt"],
                   last["next_step"], last["reservation_id"], last["session_id"],
                   sha256(last["session_id"].encode()).hexdigest()]
        checkpoint = brief(first, "occupied")
        request = dict(actor_id="Equipo", category="datos", need=need, attempts="Lectura del horario",
                       action="Confirmar los turnos", responsible="Sede")
        call = ayuda.request_help(key, event, request_id="H04", **request)
        check.assertEqual(ayuda.request_help(key, event, request_id="H05", **request), call)
        checkpoint = brief(first, "blocked", checkpoint, changed=True)
        scope = dict(expected=call.sequence, request_uid=str(call.pk))
        response = ayuda.respond_private(key, "H04", user=admin, token=str(uuid4()), response=answer, **scope)
        review = dict(**scope, response_uid=str(response.pk), response_sequence=response.sequence,
                      accepted=True, consumers=[], excerpts=("Registro semanal", "dos turnos"),
                      reason="Horario de la semana cotejado")
        with check.assertRaises(PermissionDenied):
            ayuda.verify(key, "H04", user=admin, **review)
        brief(first, "blocked", checkpoint)
        brief(sibling, "available")
        side, lease = enter("Luz", sibling)
        check.assertIsNone(lease["handoff"])
        check.assertGreater(lease["expires_at"], deadline)
        progress = save(side, 1)
        private.extend([progress["finding"], progress["next_step"], side.rid])
        with patch.object(mercado, "time", clock):
            pause(project, admin, "pause")
        paused = rows.get(kind="project.pause")
        history = list(rows.values())

    # El nuevo proceso solo puede consultar el comprobante. La reserva no se cedió.
    saved = run(folder, "--hoja", "P2", "--recuperar", str(north), "--transporte", "mcp", "--json")
    check.assertEqual((saved["receipt_id"], saved["tracking_url"]), (receipt.data["receipt_id"], origin))
    for field in ("task_id", "task_version", "target_version"):
        check.assertEqual(saved[field], first[field])
    with local.open_trial(folder, write=True) as project, patch.object(mercado, "time", clock):
        check.assertEqual(list(rows.values()), history)
        check.assertTrue(DeliveryBinding.objects.get().acknowledged)
        # Al vencer P2 durante la pausa, P3 conserva un segundo de su propia reserva.
        now = deadline
        for offer in (first, sibling):
            brief(offer, "paused")
        with check.assertRaises(PermissionDenied):
            ayuda.verify(key, "H04", user=reviewer, **review)
        check_pause(project, admin, paused, view["leaves"], candidate, now)
        checkpoint = brief(first, "blocked", checkpoint)
        check.assertEqual(mercado.open_task_ids(key, event, now=now), [])
        check.assertEqual(side.host.brief(side.session, task_version=sibling["task_version"], **margin)["status"],
                          "reserved")
        save(side, 2)
        other_rows = rows.filter(event_id=other)
        check.assertEqual(other_rows.get(kind="market.reserve").data["reservation_id"], side.rid)
        check.assertEqual(list(other_rows.filter(kind="handoff.progress").values_list(
            "data__input__reservation_id", flat=True)), [side.rid, side.rid])
        accepted = ayuda.verify(key, "H04", user=reviewer, **review)
        check.assertEqual(ayuda.verify(key, "H04", user=reviewer, **review), accepted)
        check.assertEqual(branch.filter(kind="help.request").count(), 1)
        check.assertEqual(branch.get(kind="help.review"), accepted)
        brief(first, "available", checkpoint, changed=True)
        check.assertEqual(mercado.open_task_ids(key, event, now=now), [first["task_id"]])
        successor, replacement = enter("Sol", first)
        check.assertNotEqual(successor.agent_id, booking.actor_id)
        check.assertNotEqual(successor.link, origin)
        check.assertEqual(replacement["slot_id"], booking.data["slot_id"])
        check.assertEqual(branch.get(kind="market.reserve", actor_id=successor.agent_id).data["at"], deadline)
        check.assertFalse(branch.filter(kind="market.release").exists())
        handoff = replacement["handoff"]
        check.assertEqual(handoff["previous"]["tracking_url"], origin)
        check.assertEqual(handoff["previous"]["author"]["agent_id"], booking.actor_id)
        for field in ("progress_id", "next_step", "source_ids", "pending"):
            check.assertEqual(handoff[field], last[field])
        for term in (last["finding"], last["doubt"], need, answer, side.link, progress["next_step"]):
            check.assertNotIn(term, str(handoff))
        with check.assertRaises(ValueError):
            successor.host.brief(successor.session, task_version=first["task_version"], previous=checkpoint, **margin)
        continued = save(successor, 3)
        body = deliver(base, successor, first, 1)
        private.extend([continued["finding"], continued["next_step"], successor.rid, body["text"]])
        side.close(0)
        successor.close(0)
        check.assertEqual(list(branch.filter(kind="handoff.delivery").values_list("actor_id", flat=True)),
                          [booking.actor_id, successor.agent_id])
        check.assertEqual(DeliveryBinding.objects.filter(acknowledged=True).count(), 2)
        check.assertFalse(UsageReport.objects.exists())
        expected = [("Nube", origin, True, False), ("Sol", successor.link, False, True)]
        check_credits(key, event, other, expected, private)
        cut = rows.last().sequence

    before = fingerprint(folder / "history.db")
    with local.open_trial(folder):
        check.assertEqual(rows.last().sequence, cut)
        check_credits(key, event, other, expected, private)
    for label, link, *_ in expected:
        result = run(folder, "--seguimiento", link, "--json")
        check.assertEqual((result["project_id"], result["question_id"], result["tracking_url"],
                           result["alias"], result["access"], result["deliveries"]),
                          (key, "P2", link, label, "read_only", 1))
    check.assertEqual(fingerprint(folder / "history.db"), before)
    print("P2 · corte sin cesión · H04 validada · Nube y Sol · 2 comprobantes · ES/EN")
    print("P3 · 2 avances en la misma reserva · 0 reservas nuevas en pausa")


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
