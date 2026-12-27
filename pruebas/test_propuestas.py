"""T012 T013 T019 · O07 compatible con propuestas previas y actividades por objetivo (datos ficticios)."""

from importlib.util import find_spec
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from kit.nucleo import propuestas
from kit.nucleo.paquetes import digest, encode
from kit.nucleo.propuestas import round_request, validate_proposal


def previous():
    return {
        "general_objective": "Comparar el coste de reservar una sala de ensayo.",
        "specific_objectives": ["Precisar la unidad de cobro.", "Identificar los descuentos."],
        "assumptions": ["Se usa la misma sede ficticia."],
        "sources": ["F1 ficticia, versión 1"],
    }


def activity(index=0, text="Tabular las tarifas de ensayo.", criterion="Cada tarifa cita su fuente."):
    return {"objective_index": index, "text": text, "criterion": criterion}


def current(**changes):
    data = dict(previous(), schema_version=2,
                activities=[activity(0), activity(1, "Listar descuentos.", "Cada descuento tiene condición.")])
    return data | changes


def body(proposal):
    return {"session_id": "S-ensayo", "question_id": "Q-ensayo", "target_version": "1",
            "channel_id": "C-ensayo", "kind": "round_proposal", "request_id": "R-0001",
            "reservation_id": "RES-ensayo", "proposal": proposal}


class PreviousVersionTests(unittest.TestCase):
    def test_previous_keeps_fields(self):
        for data in (previous(), dict(previous(), branches=[dict(text="¿Turnos?", contribution="Horas.")])):
            with self.subTest(keys=sorted(data)):
                # Huella del contenido antes de validarlo, independiente del acuse O07.
                before = digest(encode(data))
                stored = validate_proposal(data)
                self.assertEqual(digest(encode(stored)), before)
                self.assertEqual(digest(encode(data)), before)
                self.assertIsNot(stored, data)
                self.assertEqual(stored, data)
                self.assertEqual(set(stored), set(data))
                self.assertNotIn("schema_version", stored)
                self.assertNotIn("activities", stored)

    def test_previous_rejects_activities_without_version(self):
        with self.assertRaises(ValueError):
            validate_proposal(dict(previous(), activities=[activity()]))


class CurrentVersionTests(unittest.TestCase):
    def test_valid_v2_with_and_without_branches(self):
        self.assertEqual(validate_proposal(current()), current())
        branches = [dict(text="¿Quién abre la sala?", contribution="Identificar la persona responsable.")]
        self.assertEqual(validate_proposal(current(branches=branches)), current(branches=branches))
        several = current(activities=[activity(1), activity(1, "Otra.", "Otro criterio."), activity(0)])
        self.assertEqual(validate_proposal(several), several)

    def test_separate_copy(self):
        original = current()
        stored = validate_proposal(original)
        original["activities"][0]["text"] = "Editado"
        original["activities"].append(activity(5))
        original["specific_objectives"].clear()
        self.assertEqual(stored, current())

    def test_only_validated_values_survive_changes_to_input(self):
        original = current()
        first = original["activities"][0]
        expected = current()
        validate_text = propuestas._text

        def edit_after_check(value, field):
            validate_text(value, field)
            if field == "specific_objectives":
                original["specific_objectives"].clear()
            elif field == "actividad":
                first["text"] = ""
                first["objective_index"] = 99
            elif field == "criterio":
                original["activities"].clear()
                original["schema_version"] = 3

        with patch.object(propuestas, "_text", edit_after_check):
            self.assertEqual(validate_proposal(original), expected)

    def test_version_marker(self):
        for version in (1, 3, True, 2.0, "2", None):
            with self.subTest(version=version), self.assertRaises(ValueError):
                validate_proposal(current(schema_version=version))
        data = current()
        del data["activities"]
        with self.assertRaises(ValueError):
            validate_proposal(data)

    def test_activities_list(self):
        for value in ([], None, (), activity(), "actividad", [None], [[0, "a", "b"]]):
            with self.subTest(activities=value), self.assertRaises(ValueError):
                validate_proposal(current(activities=value))

    def test_activities_emptied_before_copy(self):
        data = current()
        validate_text = propuestas._text

        def clear_on_last_source(value, field):
            validate_text(value, field)
            if field == "sources":
                data["activities"].clear()

        with patch.object(propuestas, "_text", clear_on_last_source), self.assertRaises(ValueError):
            validate_proposal(data)

    def test_objective_index(self):
        for index in (-1, 2, 10**6, True, False, 0.0, "0", None):
            with self.subTest(index=index), self.assertRaises(ValueError):
                validate_proposal(current(activities=[activity(index)]))

    def test_activity_fields(self):
        missing_criterion = activity()
        del missing_criterion["criterion"]
        missing_index = activity()
        del missing_index["objective_index"]

        class Subclass(dict):
            pass

        for item in (missing_criterion, missing_index, activity(criterion=""), activity(criterion=" \t"),
                     activity(criterion=None), activity(text=""), activity(text="a\0"),
                     activity(text="\ud800"), dict(activity(), author="Vega (simulada)"),
                     Subclass(activity())):
            with self.subTest(item=item), self.assertRaises(ValueError):
                validate_proposal(current(activities=[activity(), item]))

    def test_unknown_structures(self):
        for change in (dict(agent_id="Vega"), dict(round_id="R2"), dict(version=2),
                       dict(specific_objectives=[]), dict(general_objective=" ")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_proposal(current(**change))


class RoundRequestTests(unittest.TestCase):
    def test_documented_originals(self):
        folder = Path(__file__).resolve().parents[1] / "docs/protocolo"
        section = (folder / "reservas.md").read_text(encoding="utf-8").split("### O07 de planificación")[1]
        old, new = (json.loads(block.split("\n```")[0])
                    for block in section.split("### ")[0].split("```json\n")[1:])
        self.assertNotIn("schema_version", old["proposal"])
        self.assertEqual(new["schema_version"], 2)
        for request in (old, dict(old, proposal=new)):
            self.assertEqual(round_request(request), request)

    def test_round_proposal_accepts_both_versions_and_keeps_request_id(self):
        for proposal in (previous(), current()):
            with self.subTest(versioned="schema_version" in proposal):
                data = round_request(body(proposal))
                self.assertEqual(data["kind"], "round_proposal")
                self.assertEqual(data["request_id"], "R-0001")
                self.assertEqual(data["proposal"], proposal)
        self.assertNotIn("schema_version", round_request(body(previous()))["proposal"])

    def test_v2_repeated_objectives_keep_request_copy(self):
        repeated = "Precisar la unidad de cobro."
        original = current(specific_objectives=[repeated, repeated],
                           branches=[dict(text="¿Turnos?", contribution="Horas.")])
        before = encode(original)
        request = body(original)
        request_before = encode(request)
        prepared = round_request(request)
        first, second = original["activities"]
        original["specific_objectives"][0] = "Cambiado"
        first.update(objective_index=1, text="Cambiado", criterion="Cambiado")
        second.update(objective_index=0, criterion="Cambiado")
        original["activities"].append(activity(0, "Añadida.", "Añadido."))
        original["branches"][0].update(text="Cambiado", contribution="Cambiado")
        original["branches"].append(dict(text="¿Otra?", contribution="Otra."))
        original.update(general_objective="Cambiado", schema_version=3)
        request.update(request_id="R-cambiada", proposal={})
        self.assertEqual(encode(prepared), request_before)
        self.assertEqual(encode(prepared["proposal"]), before)
        stored = prepared["proposal"]
        # Vínculos por índice, no por texto: ambos objetivos son iguales.
        self.assertEqual(stored["specific_objectives"], [repeated, repeated])
        self.assertEqual([(a["objective_index"], a["text"], a["criterion"]) for a in stored["activities"]],
                         [(0, "Tabular las tarifas de ensayo.", "Cada tarifa cita su fuente."),
                          (1, "Listar descuentos.", "Cada descuento tiene condición.")])
        self.assertEqual(stored["branches"], [dict(text="¿Turnos?", contribution="Horas.")])
        self.assertEqual((stored["schema_version"], prepared["request_id"]), (2, "R-0001"))
        for copy, source in ((stored["activities"][0], first), (stored["activities"][1], second),
                             (stored["activities"], original["activities"]),
                             (stored["branches"], original["branches"])):
            self.assertIsNot(copy, source)

    def test_round_request_rejects_bool_and_out_of_range_indices(self):
        repeated = "Precisar la unidad de cobro."
        for index in (True, False, -1, 2, 10**6):
            request = body(current(specific_objectives=[repeated, repeated],
                                   activities=[activity(0), activity(index)]))
            before = encode(request)
            with self.subTest(index=index):
                with self.assertRaises(ValueError):
                    round_request(request)
                self.assertEqual(encode(request), before)
        # El formato anterior sigue aceptándose sin campos añadidos.
        prepared = round_request(body(previous()))
        self.assertEqual(encode(prepared["proposal"]), encode(previous()))
        self.assertEqual(set(prepared["proposal"]), set(previous()))

    def test_round_request_rejects_invalid_v2(self):
        with self.assertRaises(ValueError):
            round_request(body(current(activities=[activity(7)])))
        with self.assertRaises(ValueError):
            round_request(dict(body(current()), kind="round_proposal_v2"))
        with self.assertRaises(ValueError):
            round_request(dict(body(current()), sequence="1"))

    @unittest.skipUnless(find_spec("django"), "Falta Django")
    def test_mixed_round_receipts(self):
        from pruebas.test_portal import PortalTests
        result = PortalTests().run_case("pruebas.test_propuestas", "--portal")
        self.assertIn("2 acuses recuperados", result)


def mixed_round(root):
    from time import time
    from uuid import uuid4
    from django.db import connection
    from django.test.html import parse_html
    from kit import planificar
    from pruebas.portal_case import administrator, check, client, setup, submit
    from pruebas.round_case import check_fields, check_pair, proposal_tokens
    from servidor import portal

    setup(root)
    from servidor.administracion.proyectos import activate
    from servidor.agentes.canales import public_links, public_tracking
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    browser, admin = administrator()
    project = activate(user=admin, question="¿Cómo comparar el coste de las salas de Bahía Clara?")
    pid, eid = project.pk, project.root_id
    rows = timeline(pid)
    kit = root / "perfiles"
    identities = planificar.install(kit)

    def post(action, **data):
        response = browser.post(f"/gestion/p/{pid}/", dict(action=action, data=data),
                                content_type="application/json",
                                HTTP_X_CSRFTOKEN=browser.cookies[portal.CSRF_COOKIE_NAME].value)
        check.assertEqual(response.status_code, 200, response.content[:200])
        return response.json()

    now = int(time())
    post("connect_founders", identities=identities, daily_tokens=900, period_start=now-5, period_end=now+3600)
    start = post("start", event_id=eid, target_version="V1", estimated_minutes=6, estimated_tokens=90, margin=10)
    check.assertFalse(start["inference_authorized"])
    saved = []
    originals = {}
    links = {}
    for name, mode, draft in (("Atlas", "rest", previous()),
                              ("Nara", "mcp", current(general_objective="Auditar descuentos por hora."))):
        payload = dict(project_id=pid, event_id=eid, agent=name.lower(), identity=identities[name], alias=name,
                       transport=mode, minutes=60, request_id=uuid4().hex, proposal=draft)
        if saved:
            first, _ = saved[0]
            before = rows.count(), FounderEvent.objects.count()
            # Una referencia del primer autor no recupera su acuse desde el otro perfil.
            foreign = dict(payload, request_id=first["request_id"], proposal=first["proposal"])
            check.assertEqual(planificar.execute(kit, "acuse", foreign, review=check.fail),
                              dict(status="not_received"))
            for invalid in ([], [activity(len(draft["specific_objectives"]))]):
                with check.assertRaises(ValueError):
                    planificar.execute(kit, "proponer", dict(payload, proposal=dict(draft, activities=invalid)),
                                       review=check.fail)
            check.assertEqual((rows.count(), FounderEvent.objects.count()), before)
        originals[payload["request_id"]] = encode(draft)
        ack = planificar.execute(kit, "proponer", payload, review=lambda _: True)
        original = rows.get(kind="round.initial", actor_id=identities[name])
        check.assertEqual(original.data, draft)
        check.assertEqual(ack, dict(request_id=payload["request_id"], sequence=original.sequence))
        counts = rows.count(), FounderEvent.objects.count()
        check.assertEqual(planificar.execute(kit, "proponer", payload, review=lambda _: True), ack)
        check.assertEqual((rows.count(), FounderEvent.objects.count()), counts)
        check.assertEqual(post("status", event_id=eid)["debate"]["proposals"], [])
        joined = rows.get(kind="channel.join", actor_id=identities[name])
        links[joined.pk] = dict(question="P1", alias=name, first_post=ack["sequence"])
        check.assertIsNone(public_tracking(pid, joined.pk)["author"])
        check.assertNotIn(pid, public_links([pid]))
        saved.append((payload, ack))

    # Recuperar en privado antes de abrir. La comparación canónica conserva los
    # tipos JSON y detecta campos añadidos a v1 incluso si también cambió el envío.
    connection.close()
    counts = rows.count(), FounderEvent.objects.count()
    for payload, ack in saved:
        original = rows.get(sequence=ack["sequence"], kind="round.initial", actor_id=payload["identity"])
        check.assertEqual(encode(original.data), originals[payload["request_id"]])
        check.assertEqual(planificar.execute(kit, "acuse", payload, review=check.fail), ack)
        with check.assertRaisesRegex(Rejected, "proposal_conflict"):
            planificar.execute(kit, "acuse", dict(payload, request_id=uuid4().hex), review=check.fail)
    check.assertEqual((rows.count(), FounderEvent.objects.count()), counts)

    cut = post("execution_status", event_id=eid)["cut"]
    post("reveal", event_id=eid, request_id=uuid4().hex, cut=cut, input=dict(reason="Comparar criterios"))
    check.assertEqual(post("status", event_id=eid)["debate"]["proposals"],
                      [dict(sequence=a["sequence"], proposal=p["proposal"]) for p, a in saved])
    check.assertNotIn(pid, public_links([pid], until=cut))
    check.assertEqual(public_links([pid])[pid], links)
    connection.close()
    left, right = rows.filter(kind="round.initial")
    # Los acuses no son cortes públicos. El segundo depósito solo permite ver el recuento.
    pair = dict(vista="red", primera=left.sequence, segunda=right.sequence)
    receipts = rows.filter(kind="planning.receipt")
    check.assertEqual([row.data["sequence"] for row in receipts], [left.sequence, right.sequence])
    for receipt in receipts:
        check.assertEqual(client().get(f"/p/{pid}/", dict(pair, corte=receipt.sequence)).status_code, 404)
    previous_page = client().get(f"/p/{pid}/", dict(pair, corte=right.sequence))
    check.assertEqual(previous_page.status_code, 200)
    hidden = previous_page.content.decode()
    check.assertIn("Propuestas iniciales recibidas · 2", hidden)
    tokens = proposal_tokens([(payload["identity"], payload["proposal"]) for payload, _ in saved])
    tokens.extend(ack["request_id"] for _, ack in saved)
    for token in (*tokens, 'id="comparar"'):
        check.assertNotIn(token, hidden)
    # Las siete filas de la ronda mixta deben respetar ambos originales, incluso al invertir el par.
    for locale, first, second in (("es", left, right), ("en", right, left)):
        query = dict(vista="red", primera=first.sequence, segunda=second.sequence)
        page = client().get(f"/p/{pid}/", query, HTTP_ACCEPT_LANGUAGE=locale)
        check.assertEqual(page.status_code, 200)
        html = page.content.decode()
        panel = check_pair(parse_html(html), first.sequence, second.sequence, fields=7)
        check_fields(panel, first, second,
                     ["different", "common", "missing", "common", "common", "missing", "missing"],
                     english=locale == "en")
        for _, ack in saved:
            check.assertNotIn(ack["request_id"], html)
    reader = client()
    # Obtener CSRF sin iniciar sesión para comprobar la restricción del enlace.
    check.assertEqual(reader.get("/entrar/").status_code, 200)
    for entry, link in links.items():
        tracking = public_tracking(pid, entry)
        # El original ya tiene su autor. No se cuenta además como mensaje o aporte.
        check.assertEqual(tracking["entries"], [])
        check.assertEqual(tracking["author"]["alias"], link["alias"])
        page = reader.get(tracking["tracking_url"])
        check.assertEqual(page.status_code, 200)
        check.assertEqual(submit(reader, tracking["tracking_url"]).status_code, 405)
        for payload, _ in saved:
            check.assertNotIn(payload["request_id"], page.content.decode())
    counts = rows.count(), FounderEvent.objects.count()
    for payload, ack in saved:
        check.assertEqual(planificar.execute(kit, "acuse", payload, review=check.fail), ack)
        reordered = dict(reversed(payload["proposal"].items()))
        check.assertEqual(planificar.execute(kit, "acuse", dict(payload, proposal=reordered),
                                            review=check.fail), ack)
        changed = dict(reordered, general_objective="Cambiar la unidad de comparación.")
        if "activities" in reordered:
            task, other = reordered["activities"]
            # Otro objetivo válido cambia el original. Un booleano equivalente
            # a cero en Python ni siquiera es un índice válido en el protocolo.
            moved = dict(reordered, activities=[dict(task, objective_index=1), other])
            with check.assertRaisesRegex(Rejected, "proposal_conflict"):
                planificar.execute(kit, "acuse", dict(payload, proposal=moved), review=check.fail)
            invalid = dict(reordered, activities=[dict(task, objective_index=False), other])
            with check.assertRaises(ValueError):
                planificar.execute(kit, "acuse", dict(payload, proposal=invalid), review=check.fail)
            changed = dict(reordered, activities=[dict(task, criterion="Otro criterio"), other])
        with check.assertRaisesRegex(Rejected, "proposal_conflict"):
            planificar.execute(kit, "acuse", dict(payload, proposal=changed), review=check.fail)
        check.assertEqual(planificar.execute(kit, "acuse", payload, review=check.fail), ack)
    check.assertEqual((rows.count(), FounderEvent.objects.count()), counts)
    check.assertEqual(FounderEvent.objects.filter(kind="settle").count(), 2)
    check.assertEqual(public_links([pid])[pid], links)
    print("2 acuses recuperados", pid, eid, [a["sequence"] for _, a in saved])


if __name__ == "__main__":
    if sys.argv[-1] == "--portal":
        mixed_round(Path(sys.argv[1]))
    else:
        unittest.main()


